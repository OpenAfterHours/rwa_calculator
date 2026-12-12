"""Identify indivisible cash and guarantee pools for the incremental loan API.

This index describes dependencies only. Allocation, ranking, haircuts,
guarantor substitution and splitting remain in the standard CRM stage.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.contracts.edges import RAW_TABLE_EDGES, seal

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawDataBundle

PROTECTION_TABLES = ("collateral", "collateral_links", "guarantees")
_ITEM = "collateral_reference"
_BENEFICIARY = "beneficiary_reference"
_BORROWER = "counterparty_reference"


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


def _owners(frame: pl.DataFrame, loans: pl.DataFrame) -> pl.Series | None:
    """Resolve direct references against unambiguous raw loan IDs."""
    kind = pl.col("beneficiary_type")
    if not frame.select(
        kind.is_in(["loan", "exposure", "counterparty"]).fill_null(False).all()
    ).item():
        return None
    joined = frame.select("beneficiary_type", _BENEFICIARY).join(
        loans.select("loan_reference", _BORROWER),
        left_on=_BENEFICIARY,
        right_on="loan_reference",
        how="left",
        maintain_order="left",
    )
    owners = joined.select(
        pl.when(kind == "counterparty").then(pl.col(_BENEFICIARY)).otherwise(pl.col(_BORROWER))
    ).to_series()
    if owners.null_count() or not owners.is_in(loans[_BORROWER].implode()).all():
        return None
    return owners


def index_protection(data: RawDataBundle, loans: pl.DataFrame) -> ProtectionIndex | None:
    """Build the fixed protection graph or decline unsupported or ambiguous structures."""
    rows: list[tuple[str, pl.Series]] = []
    connections: list[tuple[str, str]] = []
    pools: dict[str, str] = {}
    for name in PROTECTION_TABLES:
        raw = getattr(data, name)
        if raw is None:
            continue
        frame = raw.collect()
        if frame.is_empty():
            continue
        owners = _owners(frame, loans)
        if owners is None:
            return None
        rows.append((name, owners))
        if name == "collateral":
            # External holder, issuer and posting links can introduce a
            # further provider, including a cash deposit treated as a guarantee.
            external_links = (
                "held_by_counterparty_reference",
                "posted_by_counterparty_reference",
                "issuer_counterparty_reference",
            )
            if (
                not (frame["collateral_type"] == "cash").fill_null(False).all()
                or any(frame[column].null_count() != frame.height for column in external_links)
                or frame[_ITEM].null_count()
                or frame[_ITEM].n_unique() != frame.height
            ):
                return None
            pools = dict(zip(frame[_ITEM], owners, strict=True))
        elif name == "collateral_links":
            for item, borrower in zip(frame[_ITEM], owners, strict=True):
                if item not in pools:
                    return None
                connections.append((pools[item], borrower))
        else:
            providers = frame["guarantor"]
            if (
                frame["guarantee_reference"].null_count()
                or frame["guarantee_reference"].n_unique() != frame.height
                or not (frame["protection_type"] == "guarantee").fill_null(False).all()
                or frame["guarantor_entity_reference"].null_count() != frame.height
                or frame["attachment_amount"].null_count() != frame.height
                or frame["detachment_amount"].null_count() != frame.height
                or providers.null_count()
                or not providers.is_in(data.counterparties.collect()[_BORROWER].implode()).all()
                or frame["is_collateralised_by_guarantor"].any()
                or (frame["look_through_election"] != "none").any()
            ):
                return None
            connections.extend(zip(providers, owners, strict=True))
    return ProtectionIndex(tuple(rows), tuple(connections))
