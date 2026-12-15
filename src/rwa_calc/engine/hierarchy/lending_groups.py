"""
Groups of connected clients resolved from ``lending_mappings``.

Pipeline position:
    Loader -> HierarchyResolver (engine/hierarchy) -> Classifier
    Sub-module of the hierarchy stage package. ``resolver`` resolves the groups
    once per run (HIE007 warnings, the retail-threshold aggregates, the
    ``lending_group_totals`` bundle frame); ``group_obligor`` (scoped-run
    increments) and ``engine/supporting_factors.compute_e_star_group_drawn``
    (CRR Art. 501 E*, on the calc stage's unified frame) aggregate over the SAME
    groups through :func:`attach_group_figures` / :func:`group_key_sums`.

Key responsibilities:
- ``resolve_lending_groups``: read each mapping row as a directed
  ``parent -> child`` edge and return every group of connected clients — a lead
  and every counterparty reachable from it, cycle-safe. Only maximal groups are
  groups: a lead reachable from another lead is part of THAT lead's group, a
  cycle of leads is one group keyed by its lowest reference, and a counterparty
  reachable from two leads that do not reach each other belongs to both groups.
  The result is the same whatever the row order. HIE007 names every counterparty
  in more than one group and every cycle.
- ``attach_group_figures``: the one aggregation every row-level consumer shares
  — a measure summed over each group's members, then, per row, the largest group
  containing its counterparty. A counterparty in no group is a group of one (its
  own exposures). One linear plan (rows fanned out to their groups, windowed,
  collapsed back): the frame is never joined back to itself, so the stage
  edge's plan depth does not multiply. ``group_key_sums`` gives the per-group
  totals themselves (the scoped-run increments).
- Every sum over a group is order-free (``engine.utils.order_free_sum``): the
  same rows in any order give the same bits, so a spilled stage edge, re-read in
  a different order, reports the in-memory figures (escape log 2026-12-02).
- ``enrich_with_lending_group`` / ``lending_group_totals``: the hierarchy
  stage's carriers (``lending_group_reference``, ``lending_group_total_exposure``,
  ``lending_group_adjusted_exposure``) and the bundle's per-group totals.

Why directed reachability and the largest group. CRR Art. 4(1)(39)(a) makes
persons one group of connected clients "because one of them, directly or
indirectly, has control over the other or others": a chain ``G -> X -> Y`` is
ONE group {G, X, Y}, and ``A -> B`` with ``B -> A`` is one group {A, B}. Two
leads that share a member are not thereby connected to each other — ``P1 -> Y``
and ``P2 -> Y`` does not make P1's funding difficulties P2's (Art. 4(1)(39)(b))
— so they stay two groups rather than being merged through Y (an undirected
union-find would test P1 against P2's debt). Y counts toward each group's
total, and Y's own figure is the larger of the two, so no figure falls below
what any one of its groups gives. The rows' ``lending_group_reference`` names
ONE group per counterparty (the one whose total it reports); it cannot express
membership of two groups, which is why every consumer aggregates through the
membership pairs here and never windows over that column.

Unioning the org-hierarchy control edges (``org_mappings``) into these groups —
Art. 4(1)(39)(a)'s presumption "unless it is shown otherwise" — is NOT done
here: it is a firm election, a separate plan item.

References:
- CRR Art. 4(1)(39): group of connected clients
- CRR Art. 123(c), Art. 147(5)(a)(ii): retail threshold, "by the obligor client
  or group of connected clients"
- CRR Art. 501(1): E*, "by the SME or the group of connected clients of the SME"
- PRA PS1/26 Art. 123(1)(b)(ii), 123A(1)(b)(ii), 147(5)(a)(ii): GBP 880,000
  owed "by the obligor or group of connected clients"
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import (
    CalculationError,
    lending_group_cycle_warning,
    lending_group_overlap_warning,
    lending_group_warning_summary,
)
from rwa_calc.engine.hierarchy.graph import collect_distinct_edges
from rwa_calc.engine.kernels import polars_plugins
from rwa_calc.engine.utils import order_free_sum, partition_by_nullable

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = logging.getLogger(__name__)

#: Column naming a group in the membership pairs: the group's lowest-referenced
#: lead. Also the name of the representative group on the exposure rows.
GROUP_REFERENCE: Final = "lending_group_reference"
#: Column naming the member counterparty in the membership pairs.
MEMBER_REFERENCE: Final = "member_counterparty_reference"
#: Column carrying the obligor-group key — the group's reference for a member of
#: a lending group, the counterparty's own reference for one in no group. The
#: key the scoped-run ``GROUP_OBLIGOR_INCREMENTS`` frame is published on. A lead
#: is a member of its own group, so the two halves of the key never collide.
OBLIGOR_GROUP_KEY: Final = "obligor_group_key"

_COUNTERPARTY: Final = "counterparty_reference"
_MEMBERSHIP_SCHEMA: Final = {GROUP_REFERENCE: pl.String, MEMBER_REFERENCE: pl.String}
#: Scratch columns of the row expansion in :func:`attach_group_figures`: the
#: original row's index and the group the expanded row stands for.
_ROW: Final = "_lg_row"
_GROUP: Final = "_lg_group"


@dataclass(frozen=True)
class LendingGroups:
    """The run's groups of connected clients, as (group, member) pairs.

    ``memberships`` holds one row per (group, member), sorted, with
    ``lending_group_reference`` (the group's lowest-referenced lead) and
    ``member_counterparty_reference``; every lead is a member of its own group.
    None when there is no group — no ``lending_mappings`` table, or one with no
    usable row — and every counterparty is then a group of one. ``errors`` are
    the HIE007 WARNINGs naming each shared member and each cycle.
    """

    memberships: pl.LazyFrame | None
    errors: tuple[CalculationError, ...] = ()
    # Known without executing another plan. Used only for choosing a window kernel.
    lead_count: int = 0


# =============================================================================
# Main entry point
# =============================================================================


@cites("CRR Art. 4")
def resolve_lending_groups(
    lending_mappings: pl.LazyFrame | None,
    *,
    sample_cap: int = 5,
) -> LendingGroups:
    """Resolve ``lending_mappings`` into groups of connected clients.

    Collects the small edge table once (``graph.collect_distinct_edges``) and
    resolves forests by column lookup. Graphs with cycles or multiple parents
    need full reachability and HIE007 diagnostics. For those graphs, the strongly
    connected components are found first (Tarjan), so a cycle is one node of the
    condensed graph; every component no other component reaches is a lead, and
    its group is everything reachable from it.

    Args:
        lending_mappings: ``parent_counterparty_reference`` /
            ``child_counterparty_reference`` rows, or None.
        sample_cap: Overlaps and cycles named one per HIE007 warning before the
            rest are summarised (the estate's ``sample_cap`` contract).

    Returns:
        :class:`LendingGroups` — the membership pairs and the HIE007 warnings.
    """
    if lending_mappings is None:
        return LendingGroups(memberships=None)
    endpoints = ["parent_counterparty_reference", "child_counterparty_reference"]
    edges = collect_distinct_edges(lending_mappings, endpoints).drop_nulls()
    if edges.is_empty():
        return LendingGroups(memberships=None)
    # Keep small inputs on the cheap walk. Reuse these same distinct edges if
    # the fast path detects a shared member or a cycle anywhere in the graph.
    if edges.height >= 256 and all(dtype == pl.String for dtype in edges.dtypes):
        forest = _resolve_forest(edges, *endpoints)
        if forest is not None:
            return forest
    children: dict[str, list[str]] = {}
    for parent, child in edges.sort(endpoints).iter_rows():
        children.setdefault(parent, []).append(child)
        children.setdefault(child, [])

    components = _strongly_connected_components(children)
    groups = _maximal_groups(children, components)

    rows = [(key, member) for key, members in sorted(groups.items()) for member in members]
    memberships = pl.DataFrame(
        {
            GROUP_REFERENCE: [key for key, _ in rows],
            MEMBER_REFERENCE: [member for _, member in rows],
        },
        schema=_MEMBERSHIP_SCHEMA,
    )
    errors = _membership_warnings(groups, components, sample_cap)
    logger.debug(
        "hierarchy: %d lending group(s) over %d mapped counterparties", len(groups), len(children)
    )
    return LendingGroups(
        memberships=memberships.lazy(), errors=tuple(errors), lead_count=len(groups)
    )


# =============================================================================
# Shared aggregation — every consumer of the groups goes through these
# =============================================================================


def attach_group_figures(
    frame: pl.LazyFrame,
    measures: Mapping[str, pl.Expr],
    memberships: pl.LazyFrame | None,
    *,
    single_key: pl.Expr | None = None,
    key_additions: pl.LazyFrame | None = None,
    rank_by: str | None = None,
    many_groups: bool = False,
) -> pl.LazyFrame:
    """Add, per row, each measure summed over the LARGEST group containing its counterparty.

    Each row is fanned out to one row per group containing its counterparty (a
    join against the small membership table), each measure is summed over the
    group key with a window, ``key_additions`` are added per key, and the rows
    collapse back to one per original row, in the original order. The plan
    stays one linear chain — the frame is never re-read and joined back to
    itself — which keeps the stage edge's plan depth flat.

    Args:
        frame: Rows carrying ``counterparty_reference``.
        measures: Output column -> row-level amount summed over the group.
        memberships: :attr:`LendingGroups.memberships`. None: every row has ONE
            key — ``single_key`` (default the counterparty) — and no expansion
            is needed.
        single_key: The key when ``memberships`` is None.
        many_groups: Use the optional Float64 window on large group rosters.
        key_additions: ``obligor_group_key`` plus one column per measure name,
            added to the group's total before the largest group is taken (a
            scoped run's whole-group increments); a key it does not name adds
            nothing.
        rank_by: Pick ONE group per row — the largest by this measure, ties to
            the lowest key — and report every measure for that group plus its
            reference as ``_lg_group`` (null for a group of one). None: each
            measure is maximised on its own.

    A row whose key is null (no counterparty) is its own group: each measure is
    the row's own amount.
    """
    expanded = (
        frame.with_columns(
            (single_key if single_key is not None else pl.col(_COUNTERPARTY)).alias(
                OBLIGOR_GROUP_KEY
            ),
            pl.lit(None, dtype=pl.String).alias(_GROUP),
        )
        if memberships is None
        else frame.with_row_index(_ROW)
        .join(
            memberships.select(pl.col(GROUP_REFERENCE).alias(_GROUP), pl.col(MEMBER_REFERENCE)),
            left_on=_COUNTERPARTY,
            right_on=MEMBER_REFERENCE,
            how="left",
            maintain_order="left",
        )
        .with_columns(pl.coalesce(_GROUP, _COUNTERPARTY).alias(OBLIGOR_GROUP_KEY))
    )
    # Only the hierarchy supplies the cardinality hint and sealed Float64
    # measures. Other consumers keep the general Polars window.
    library = polars_plugins.plugin_library() if many_groups else None
    expanded = expanded.with_columns(
        [
            partition_by_nullable(
                order_free_sum(expr).over(OBLIGOR_GROUP_KEY)
                if library is None
                else polars_plugins.ordered_window(library, OBLIGOR_GROUP_KEY, expr),
                OBLIGOR_GROUP_KEY,
                expr,
            ).alias(name)
            for name, expr in measures.items()
        ]
    )
    if key_additions is not None:
        expanded = expanded.join(
            key_additions.select(
                pl.col(OBLIGOR_GROUP_KEY), *[pl.col(n).alias(f"_{n}_add") for n in measures]
            ),
            on=OBLIGOR_GROUP_KEY,
            how="left",
            maintain_order="left",
        ).with_columns([pl.sum_horizontal(n, f"_{n}_add").alias(n) for n in measures])
    scratch = [
        OBLIGOR_GROUP_KEY,
        *([] if rank_by is not None else [_GROUP]),
        *([f"_{n}_add" for n in measures] if key_additions is not None else []),
    ]
    if memberships is None:
        return expanded.drop(scratch)
    if rank_by is None:
        picks = [pl.col(name).max().over("_lg_row") for name in measures]
    else:
        ranking = [pl.col(rank_by), pl.col(OBLIGOR_GROUP_KEY)]
        picks = [
            pl.col(name).sort_by(ranking, descending=[True, False]).first().over("_lg_row")
            for name in (*measures, _GROUP)
        ]
    return (
        expanded.with_columns(picks).filter(pl.col(_ROW).is_first_distinct()).drop([_ROW, *scratch])
    )


def group_key_sums(
    frame: pl.LazyFrame,
    aggregations: Mapping[str, pl.Expr],
    memberships: pl.LazyFrame | None,
    *,
    single_key: pl.Expr | None = None,
) -> pl.LazyFrame:
    """Per obligor-group key, each aggregation summed over every member's rows.

    With ``memberships``, ``aggregations`` are evaluated once per counterparty
    and added up per group key, so a member of two groups contributes its whole
    amount to each. Without, each row has one key — ``single_key`` (default the
    counterparty). Rows with a null key form no group and are left out.

    Returns:
        One row per key: ``obligor_group_key`` and one column per aggregation.
    """
    if memberships is None:
        key = single_key if single_key is not None else pl.col(_COUNTERPARTY)
        return (
            frame.with_columns(key.alias(OBLIGOR_GROUP_KEY))
            .filter(pl.col(OBLIGOR_GROUP_KEY).is_not_null())
            .group_by(OBLIGOR_GROUP_KEY)
            .agg([expr.alias(name) for name, expr in aggregations.items()])
        )
    keyed = _keyed_counterparty_sums(frame, aggregations, memberships)
    return keyed.group_by(OBLIGOR_GROUP_KEY).agg(
        [order_free_sum(pl.col(name)) for name in aggregations]
    )


# =============================================================================
# Hierarchy-stage carriers
# =============================================================================


@cites("CRR Art. 4")
@cites("CRR Art. 123")
@cites("PS1/26, paragraph 123A")
def enrich_with_lending_group(
    exposures: pl.LazyFrame,
    memberships: pl.LazyFrame | None,
    *,
    many_groups: bool = False,
) -> pl.LazyFrame:
    """Add each row's group of connected clients and its totals.

    Per counterparty, the group with the largest retail-threshold amount
    (``exposure_for_retail_threshold``, net of residential cover — CRR Art. 123(c))
    among those containing it; ties go to the lowest group reference:

    - ``lending_group_reference``: that group (null for a counterparty in no
      lending group — a group of one);
    - ``lending_group_adjusted_exposure``: its retail-threshold amount, the figure
      the classifier tests against the limit;
    - ``lending_group_total_exposure``: its drawn (floored at zero) plus nominal.

    A counterparty in no group aggregates its own exposures. A row with no
    counterparty is a single-row obligor.

    Args:
        exposures: Exposures with property coverage columns already added.
        memberships: :attr:`LendingGroups.memberships`, or None for none.
        many_groups: Whether the resolved roster justifies the optional native window.

    Returns:
        Exposures with the three lending-group columns added, row order kept.
    """
    return attach_group_figures(
        exposures,
        {
            "lending_group_total_exposure": pl.sum_horizontal(
                pl.col("drawn_amount").clip(lower_bound=0.0), pl.col("nominal_amount")
            ),
            "lending_group_adjusted_exposure": pl.col("exposure_for_retail_threshold"),
        },
        memberships,
        rank_by="lending_group_adjusted_exposure",
        many_groups=many_groups,
    ).rename({_GROUP: GROUP_REFERENCE})


def lending_group_totals(
    exposures: pl.LazyFrame,
    memberships: pl.LazyFrame | None,
) -> pl.LazyFrame:
    """One row per lending group: its members' amounts summed (the bundle frame).

    A member of two groups is counted in both. Counterparties in no group are not
    reported (they are groups of one), so with no groups the frame is empty.
    Columns: ``lending_group_reference``, ``total_drawn``, ``total_nominal``,
    ``total_exposure``, ``adjusted_exposure``, ``total_residential_coverage`` and
    ``exposure_count``.
    """
    drawn = pl.col("drawn_amount").clip(lower_bound=0.0)
    aggregations = {
        "total_drawn": order_free_sum(drawn),
        "total_nominal": order_free_sum(pl.col("nominal_amount")),
        "total_exposure": order_free_sum(drawn + pl.col("nominal_amount")),
        "adjusted_exposure": order_free_sum(pl.col("exposure_for_retail_threshold")),
        "total_residential_coverage": order_free_sum(pl.col("residential_collateral_value")),
        "exposure_count": pl.len(),
    }
    pairs = memberships if memberships is not None else pl.LazyFrame(schema=_MEMBERSHIP_SCHEMA)
    keyed = _keyed_counterparty_sums(exposures, aggregations, pairs)
    return (
        keyed.filter(pl.col(GROUP_REFERENCE).is_not_null())
        .group_by(GROUP_REFERENCE)
        .agg([order_free_sum(pl.col(name)) for name in aggregations])
        .with_columns(pl.col("exposure_count").cast(pl.UInt32))
    )


# =============================================================================
# Private helpers
# =============================================================================


def _resolve_forest(edges: pl.DataFrame, parent: str, child: str) -> LendingGroups | None:
    """Resolve a single-parent forest or decline the entire graph for diagnostics.

    A row points to the edge for its parent. Missing parent edges denote roots.
    Doubling the distance at each gather bounds the walk even for a long chain
    or a cycle. A fixed point alone cannot distinguish a root from a cycle of
    length two, so check terminal nodes against the original parent lookup.
    """
    children = edges[child]
    if children.n_unique() != edges.height:
        return None
    parents = edges[parent]
    if parents.is_in(children.implode()).any():
        indexed = (
            edges.select(parent)
            .with_row_index("_self")
            .join(
                edges.select(child).with_row_index("_up"),
                left_on=parent,
                right_on=child,
                how="left",
                maintain_order="left",
            )
        )
        up = indexed["_up"]
        pointer = up.zip_with(up.is_not_null(), indexed["_self"])
        for _ in range(edges.height.bit_length()):
            previous = pointer
            pointer = previous.gather(previous)
            if pointer.equals(previous):
                break
        if up.gather(pointer).is_not_null().any():
            return None
        parents = parents.gather(pointer)
    members = pl.DataFrame({GROUP_REFERENCE: parents, MEMBER_REFERENCE: children})
    leads = parents.unique()
    roots = pl.DataFrame({GROUP_REFERENCE: leads, MEMBER_REFERENCE: leads})
    pairs = pl.concat([members, roots]).sort(GROUP_REFERENCE, MEMBER_REFERENCE)
    return LendingGroups(memberships=pairs.lazy(), lead_count=len(leads))


def _keyed_counterparty_sums(
    frame: pl.LazyFrame,
    aggregations: Mapping[str, pl.Expr],
    memberships: pl.LazyFrame,
) -> pl.LazyFrame:
    """Per counterparty's sums, once per obligor-group key the counterparty has.

    One row per (counterparty, key): ``counterparty_reference``,
    ``lending_group_reference`` (null for a counterparty in no group),
    ``obligor_group_key`` (the group, else the counterparty itself) and the
    counterparty's own sums. The fan-out is per membership on a frame of
    counterparties, never on the exposure rows.
    """
    per_counterparty = (
        frame.filter(pl.col(_COUNTERPARTY).is_not_null())
        .group_by(_COUNTERPARTY)
        .agg([expr.alias(name) for name, expr in aggregations.items()])
    )
    return per_counterparty.join(
        memberships, left_on=_COUNTERPARTY, right_on=MEMBER_REFERENCE, how="left"
    ).with_columns(pl.coalesce(GROUP_REFERENCE, _COUNTERPARTY).alias(OBLIGOR_GROUP_KEY))


def _strongly_connected_components(children: dict[str, list[str]]) -> list[tuple[str, ...]]:
    """Tarjan's strongly connected components, iteratively, each sorted.

    Nodes are visited in sorted order and each node's children are sorted, so the
    output does not depend on the input row order. A node on no cycle is a
    component of one.
    """
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[tuple[str, ...]] = []
    for root in sorted(children):
        if root in index:
            continue
        work: list[tuple[str, int]] = [(root, 0)]
        while work:
            node, position = work[-1]
            if position == 0:
                index[node] = low[node] = len(index)
                stack.append(node)
                on_stack.add(node)
            successors = children[node]
            if position < len(successors):
                work[-1] = (node, position + 1)
                child = successors[position]
                if child not in index:
                    work.append((child, 0))
                elif child in on_stack:
                    low[node] = min(low[node], index[child])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                members: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    members.append(member)
                    if member == node:
                        break
                components.append(tuple(sorted(members)))
    return components


def _maximal_groups(
    children: dict[str, list[str]], components: list[tuple[str, ...]]
) -> dict[str, list[str]]:
    """Every group of connected clients: the reach of each unreached component.

    A component another component reaches is part of that component's group, so
    only the components nothing else reaches lead a group. The group's key is the
    lowest reference in its leading component; its members are everything
    reachable from that component, the component included, sorted.
    """
    component_of = {node: position for position, nodes in enumerate(components) for node in nodes}
    reached = {
        component_of[child]
        for parent, kids in children.items()
        for child in kids
        if component_of[child] != component_of[parent]
    }
    groups: dict[str, list[str]] = {}
    for position, nodes in enumerate(components):
        if position in reached:
            continue
        reach = set(nodes)
        frontier = list(nodes)
        while frontier:
            for child in children[frontier.pop()]:
                if child not in reach:
                    reach.add(child)
                    frontier.append(child)
        groups[nodes[0]] = sorted(reach)
    return groups


def _membership_warnings(
    groups: dict[str, list[str]],
    components: list[tuple[str, ...]],
    sample_cap: int,
) -> list[CalculationError]:
    """HIE007: one per counterparty in several groups and one per cycle, capped."""
    groups_of: dict[str, list[str]] = {}
    for key, members in sorted(groups.items()):
        for member in members:
            groups_of.setdefault(member, []).append(key)
    overlaps = [
        lending_group_overlap_warning(counterparty_reference=member, groups=keys)
        for member, keys in sorted(groups_of.items())
        if len(keys) > 1
    ]
    cycles = [
        lending_group_cycle_warning(members=nodes) for nodes in sorted(components) if len(nodes) > 1
    ]
    errors = [*overlaps[:sample_cap], *cycles[:sample_cap]]
    omitted = max(len(overlaps) - sample_cap, 0) + max(len(cycles) - sample_cap, 0)
    if omitted:
        errors.append(lending_group_warning_summary(omitted=omitted, sample_cap=sample_cap))
    return errors
