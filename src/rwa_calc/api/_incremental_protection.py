"""Identify indivisible collateral and guarantee pools for the incremental loan API.

This index describes dependencies only. Allocation, ranking, haircuts,
guarantor substitution and splitting remain in the standard CRM stage.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.api._incremental_facilities import FacilityIndex, loan_sources
from rwa_calc.contracts.edges import RAW_TABLE_EDGES, seal
from rwa_calc.data.schemas import THIRD_PARTY_DEPOSIT_COLLATERAL_TYPES, VALID_COLLATERAL_TYPES

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawDataBundle

PROTECTION_TABLES = ("collateral", "collateral_links", "guarantees")
_ITEM = "collateral_reference"
_BENEFICIARY = "beneficiary_reference"
_BORROWER = "counterparty_reference"
_HOLDER = "held_by_counterparty_reference"
_CONTRACT = "guarantee_reference"


@dataclass(frozen=True)
class ProtectionIndex:
    """Each protection row's borrower and any borrower-to-borrower dependencies."""

    owners: tuple[tuple[str, pl.Series], ...] = ()
    connections: tuple[tuple[str, str], ...] = ()

    def select(self, data: RawDataBundle, members: pl.Series) -> RawDataBundle | None:
        """Filter whole pools. Retain the run-wide presence of each active CRM table."""
        selected = {}
        for name, borrowers in self.owners:
            included = borrowers.is_in(members.implode())
            if not included.any():
                # Some carriers are populated for *all* rows when a CRM stage
                # runs. An empty partition could change their null semantics.
                return None
            frame = getattr(data, name).collect().filter(included)
            selected[name] = seal(frame.lazy(), RAW_TABLE_EDGES[name])
        return replace(data, **selected)


def _owners(frame: pl.DataFrame, sources: pl.DataFrame) -> pl.Series | None:
    """Resolve exact typed beneficiaries. Ambiguous and synthetic IDs require a full run."""
    kind = pl.col("beneficiary_type").str.to_lowercase()
    source_type = pl.col("exposure_type")
    joined = frame.select("beneficiary_type", _BENEFICIARY).join(
        sources,
        left_on=_BENEFICIARY,
        right_on="source_exposure_reference",
        how="left",
        maintain_order="left",
    )
    owners = joined.select(
        pl.when(kind == "counterparty")
        .then(pl.col(_BENEFICIARY))
        .when(
            ((kind == "facility") & (source_type == "facility_undrawn"))
            | (
                source_type.is_in(["loan", "contingent"])
                & ((kind == source_type) | (kind == "exposure"))
            )
        )
        .then(pl.col(_BORROWER))
    ).to_series()
    if owners.null_count() or not owners.is_in(sources[_BORROWER].implode()).all():
        return None
    return owners


def index_protection(
    data: RawDataBundle, loans: pl.DataFrame, facilities: FacilityIndex
) -> ProtectionIndex | None:
    """Build the fixed protection graph or decline unsupported or ambiguous structures."""
    rows: list[tuple[str, pl.Series]] = []
    connections: list[tuple[str, str]] = []
    pools: pl.DataFrame | None = None
    sources = facilities.sources
    for name in PROTECTION_TABLES:
        raw = getattr(data, name)
        if raw is None:
            continue
        frame = raw.collect()
        if frame.is_empty():
            continue
        if sources is None:
            sources = loan_sources(loans)
        owners = _owners(frame, sources)
        if owners is None:
            return None
        rows.append((name, owners))
        if name == "collateral":
            # External holder, issuer and posting links can introduce a
            # further provider, including a cash deposit treated as a guarantee.
            external_links = (
                _HOLDER,
                "posted_by_counterparty_reference",
                "issuer_counterparty_reference",
            )
            if (
                not frame["collateral_type"]
                .is_in(sorted(VALID_COLLATERAL_TYPES))
                .fill_null(False)
                .all()
                or frame[_ITEM].null_count()
                or frame[_ITEM].n_unique() != frame.height
            ):
                return None
            for column in external_links:
                providers = frame[column]
                if providers.null_count() == frame.height:
                    continue
                if column == _HOLDER:
                    # CRM reads the rating and type from the deposit. The
                    # holder may be an external bank absent from the borrower's
                    # directory. Its ID still connects all of its deposits.
                    # The deposit step joins on exposure reference only, so a
                    # group or facility reference would be ambiguous here.
                    direct = (
                        pl.col("collateral_type").is_in(THIRD_PARTY_DEPOSIT_COLLATERAL_TYPES)
                        & pl.col("beneficiary_type").is_in(["loan", "contingent", "exposure"])
                        & (pl.col(_HOLDER).str.strip_chars() != "")
                    )
                    if frame.filter(
                        pl.col(_HOLDER).is_not_null() & ~direct.fill_null(False)
                    ).height:
                        return None
                else:
                    known = data.counterparties.collect()[_BORROWER]
                    if not providers.drop_nulls().is_in(known.implode()).all():
                        return None
                connections.extend(
                    frame.select(column, owners.alias("_owner")).drop_nulls().unique().iter_rows()
                )
            pools = frame.select(_ITEM, owners.alias("_owner"))
        elif name == "collateral_links":
            if pools is None:
                return None
            linked = frame.select(_ITEM, owners.alias(_BORROWER)).join(pools, on=_ITEM, how="left")
            if linked["_owner"].null_count():
                return None
            connections.extend(
                linked.filter(pl.col("_owner") != pl.col(_BORROWER))
                .select("_owner", _BORROWER)
                .unique()
                .iter_rows()
            )
        else:
            providers = frame["guarantor"]
            if (
                frame[_CONTRACT].null_count()
                or (frame[_CONTRACT].str.strip_chars() == "").any()
                or not (frame["protection_type"] == "guarantee").fill_null(False).all()
                or frame["guarantor_entity_reference"].null_count() != frame.height
                or (frame["attachment_amount"] != 0).any()
                or frame["detachment_amount"].null_count() != frame.height
                or providers.null_count()
                or not providers.is_in(data.counterparties.collect()[_BORROWER].implode()).all()
                or frame["is_collateralised_by_guarantor"].any()
                or (frame["look_through_election"] != "none").any()
            ):
                return None
            connections.extend(zip(providers, owners, strict=True))
            # CRM caps a repeated reference across *all* its beneficiaries,
            # even across guarantors. Connect each owner to one representative
            # so a large contract adds at most one edge per beneficiary.
            if frame[_CONTRACT].n_unique() != frame.height:
                connections.extend(
                    frame.select(_CONTRACT, owners.alias("_owner"))
                    .with_columns(pl.col("_owner").first().over(_CONTRACT).alias("_peer"))
                    .filter(pl.col("_owner") != pl.col("_peer"))
                    .select("_owner", "_peer")
                    .unique()
                    .iter_rows()
                )
    return ProtectionIndex(tuple(rows), tuple(connections))
