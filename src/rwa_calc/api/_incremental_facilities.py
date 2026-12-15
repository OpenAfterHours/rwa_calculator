"""Index the ownership of facility trees for a fixed incremental session.

Keep the ordinary hierarchy stage responsible for headroom, sub-limits, FX and
synthetic exposures. A component contains both sides of each utilisation edge,
including owners without a loan of their own.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.contracts.edges import RAW_TABLE_EDGES, seal
from rwa_calc.data.schemas import FACILITY_UNDRAWN_REFERENCE_INFIX, VALID_CHILD_TYPES

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawDataBundle

FACILITY_TABLES = ("facilities", "facility_mappings", "contingents")
_BORROWER = "counterparty_reference"
_SOURCE = "source_exposure_reference"
_TYPE = "exposure_type"
_FACILITY = "facility_reference"
_PARENT = "parent_facility_reference"
_CHILD = "child_reference"


def connected_members(seeds: set[str], neighbours: dict[str, set[str]]) -> set[str]:
    """Collect whole lending, facility and protection components, once per owner."""
    members = set(seeds)
    pending = list(members)
    while pending:
        for other in neighbours.get(pending.pop(), ()):
            if other not in members:
                members.add(other)
                pending.append(other)
    return members


@dataclass(frozen=True)
class FacilityIndex:
    """Owner lookups in source order, plus cross-borrower edges for complete trees."""

    sources: pl.DataFrame | None = None
    mapping_owners: pl.Series | None = None
    connections: tuple[tuple[str, str], ...] = ()
    shared_owners: tuple[str, ...] = ()

    @property
    def active(self) -> bool:
        """Whether a fixed non-loan population participates in this session."""
        return self.sources is not None

    def select(self, data: RawDataBundle, members: pl.Series) -> RawDataBundle:
        """Keep the affected owners' entire trees, in the original input order."""
        if self.mapping_owners is None:
            return data
        included = members.implode()
        owned = pl.col(_BORROWER).is_in(included)
        contingents = data.contingents
        if contingents is not None:
            contingents = seal(contingents.filter(owned), RAW_TABLE_EDGES["contingents"])
        return replace(
            data,
            facilities=seal(data.facilities.filter(owned), RAW_TABLE_EDGES["facilities"]),
            facility_mappings=seal(
                data.facility_mappings.filter(self.mapping_owners.is_in(included)),
                RAW_TABLE_EDGES["facility_mappings"],
            ),
            contingents=contingents,
        )


def loan_sources(loans: pl.DataFrame) -> pl.DataFrame:
    """Use the hierarchy's source keys to index direct protection beneficiaries."""
    return loans.select(
        pl.col("loan_reference").alias(_SOURCE), _BORROWER, pl.lit("loan").alias(_TYPE)
    )


def _sources(
    loans: pl.DataFrame, facilities: pl.DataFrame, contingents: pl.DataFrame | None
) -> pl.DataFrame:
    """Follow unified exposure order. Each possible undrawn leg keys to its source facility."""
    frames = [loan_sources(loans)]
    if contingents is not None:
        frames.append(
            contingents.select(
                pl.col("contingent_reference").alias(_SOURCE),
                _BORROWER,
                pl.lit("contingent").alias(_TYPE),
            )
        )
    frames.append(
        facilities.select(
            pl.col(_FACILITY).alias(_SOURCE), _BORROWER, pl.lit("facility_undrawn").alias(_TYPE)
        )
    )
    return pl.concat(frames)


def _valid_sources(sources: pl.DataFrame, data: RawDataBundle) -> bool:
    """Reject collisions even if the baseline currently has no unused headroom."""
    refs = sources[_SOURCE]
    owners = data.counterparties.select(_BORROWER).collect()[_BORROWER]
    return (
        not refs.null_count()
        and refs.n_unique() == sources.height
        and not refs.str.contains(FACILITY_UNDRAWN_REFERENCE_INFIX, literal=True).any()
        and not owners.null_count()
        and owners.n_unique() == owners.len()
        and not sources[_BORROWER].null_count()
        and sources[_BORROWER].is_in(owners.implode()).all()
    )


def index_facilities(
    data: RawDataBundle, loans: pl.DataFrame, *, allow_netting: bool = False
) -> FacilityIndex | None:
    """Resolve typed mappings once. Leave ambiguous structures to a full calculation."""
    # An agreement can offset balances held by different borrowers.
    if not allow_netting and loans["netting_agreement_reference"].null_count() != loans.height:
        return None
    facilities = data.facilities.select(_FACILITY, _BORROWER).collect()
    mappings = data.facility_mappings.collect()
    contingents = (
        data.contingents.select("contingent_reference", _BORROWER).collect()
        if data.contingents is not None
        else None
    )
    if not (
        facilities.height or mappings.height or (contingents is not None and contingents.height)
    ):
        return FacilityIndex()

    sources = _sources(loans, facilities, contingents)
    if not _valid_sources(sources, data):
        return None
    kinds = mappings["child_type"].str.to_lowercase()
    if (
        kinds.null_count()
        or not kinds.is_in(sorted(VALID_CHILD_TYPES)).all()
        or mappings[_CHILD].n_unique() != mappings.height
    ):
        return None
    nested = mappings.filter(kinds == "facility")
    if nested.height:
        # Use the hierarchy stage's cycle detector. A repaired graph requires a full run.
        from rwa_calc.engine.hierarchy.graph import collect_facility_graph

        if collect_facility_graph(nested.lazy()).errors:
            return None
    edges = (
        mappings.with_columns(kinds.replace("facility", "facility_undrawn").alias(_TYPE))
        .join(
            facilities.rename({_FACILITY: _PARENT, _BORROWER: "_owner"}),
            on=_PARENT,
            how="left",
            maintain_order="left",
        )
        .join(
            sources.rename({_SOURCE: _CHILD}), on=[_CHILD, _TYPE], how="left", maintain_order="left"
        )
    )
    if edges["_owner"].null_count() or edges[_BORROWER].null_count():
        return None
    others = edges.filter(pl.col("_owner") != pl.col(_BORROWER))
    # A flat line with another obligor is a Facility Share. Its global assignment
    # can change even when the changed loan is elsewhere. Nested limits instead
    # participate in a single root's sub-limit waterfall.
    tree_nodes = pl.concat([nested[_PARENT], nested[_CHILD]])
    # The saved branches contain the winners only. Recreate every candidate,
    # even on an unrelated edit, before rerunning the global assignment.
    shared = others.filter(~pl.col(_PARENT).is_in(tree_nodes.implode()))
    connections = others.select("_owner", _BORROWER).unique(maintain_order=True)
    return FacilityIndex(
        sources,
        edges["_owner"],
        tuple(connections.iter_rows()),
        tuple(shared["_owner"].unique(maintain_order=True)),
    )
