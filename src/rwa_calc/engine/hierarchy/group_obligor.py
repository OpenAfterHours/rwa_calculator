"""
Group-wide obligor aggregates for solo and sub-consolidated runs.

Pipeline position:
    resolve_scope (GROUP_POPULATION) -> hierarchy_resolver (this module, via the
    stage adapter) -> classifier (retail threshold) / calculators (Art. 501 E*)

Key responsibilities:
- ``whole_group_increments``: from the run's own hierarchy-resolved exposures
  and the same resolution of the WHOLE reporting group's population, publish
  per obligor-group key (each group of connected clients, else the obligor —
  ``lending_groups``) what the rest of the group adds over the run's own
  books — to the retail-threshold aggregate (``exposure_for_retail_threshold``,
  net of residential cover) and to the Art. 501 E* (drawn + interest, net of
  residential cover). Each increment is ``max(whole group - own books, 0)``:
  both sides are measured with the same hierarchy rules (FX, facility and
  counterparty-level collateral allocation), so a pledge whose exposures span
  the scope boundary is allocated as the whole-group run allocates it, and the
  increment can only add.
- ``attach_out_of_scope_threshold``: carry the threshold increment onto the
  run's exposures as ``out_of_scope_group_adjusted_exposure`` — the classifier
  adds it to ``lending_group_adjusted_exposure`` for the threshold test only.
  A counterparty in several groups takes the largest group AFTER each group's
  increment is added, so the carrier is that maximum less the run's own
  maximum — the own-books largest group need not be the group-wide one.

Why: the retail threshold and E* count debt owed to the whole banking group,
not only to the reporting entity (CRR Art. 123(c), 501(1); PS1/26
Art. 123(1)(b)(ii), 123A(1)(b)(ii), 147(5)(a)(ii)). The scope stage filters the
lending frames before the hierarchy sums them, so without this a solo run saw
only its own books and could treat a GBP 1.2m obligor as GBP 600k retail.

The Art. 123A granularity limb keeps reading the run's own
``lending_group_adjusted_exposure``: it measures the reporting entity's retail
portfolio, which the group-wide amount owed does not change.

Limitations:
- Only lending exposures (loans, contingents, facilities) of the OTHER group
  entities are counted — their CCR / SFT exposures are not run through the
  group pass. Under CRR Art. 501, E* of an unscoped run includes the drawn
  amount of any CCR row; a solo run's E* omits other entities' CCR rows.
- Group entities whose books are not in the feed cannot be counted (CRR
  Art. 123(c) "to the knowledge of the institution").

References:
- CRR Art. 123(c): retail threshold, "owed to the institution and parent
  undertakings and its subsidiaries"
- CRR Art. 501(1): E*, "owed to the institution, its subsidiaries, its parent
  undertakings and other subsidiaries of those parent undertakings"
- PRA PS1/26 Art. 123(1)(b)(ii) / 123A(1)(b)(ii) / 147(5)(a)(ii): "owed to the
  institution, its parent undertakings, its subsidiaries and subsidiaries of
  its parent undertakings"
"""

from __future__ import annotations

import logging

import polars as pl
from watchfire import cites

from rwa_calc.contracts.edges import HIERARCHY_RESOLVED_EDGE
from rwa_calc.engine.hierarchy.lending_groups import (
    OBLIGOR_GROUP_KEY,
    attach_group_figures,
    group_key_sums,
)
from rwa_calc.engine.materialise import materialise_frame
from rwa_calc.engine.supporting_factors import e_star_contribution_expr
from rwa_calc.engine.utils import order_free_sum

logger = logging.getLogger(__name__)


# =============================================================================
# Main entry point
# =============================================================================


@cites("CRR Art. 123")
@cites("CRR Art. 501")
@cites("PS1/26, paragraph 123A")
def whole_group_increments(
    own_books: pl.LazyFrame,
    whole_group: pl.LazyFrame,
    *,
    memberships: pl.LazyFrame | None,
) -> pl.LazyFrame:
    """Per obligor-group key, what the rest of the reporting group adds.

    Args:
        own_books: The run's hierarchy-resolved exposures (scoped population).
        whole_group: The same resolution of the whole reporting group's
            population (``GROUP_POPULATION``).
        memberships: The run's groups of connected clients
            (``lending_groups.resolve_lending_groups``). Required, so no caller
            can fall back to one key per row by leaving it out: keyed on the
            rows' representative ``lending_group_reference``, a member of two
            groups would count toward one of them only. None — the run has no
            group — keys each row on ``lending_group_reference``, else
            ``counterparty_reference``.

    Returns:
        A materialised frame, one row per obligor-group key the run holds AND
        the group pass saw: ``obligor_group_key``, ``group_threshold_increment``
        (retail threshold, net of residential cover) and
        ``group_e_star_increment`` (Art. 501 E*), each ``max(whole - own, 0)``.
        Materialised once because two stages read it (the hierarchy's threshold
        column and the calculators' E*) and its plan is a whole hierarchy pass.
    """
    whole = group_key_sums(
        whole_group, _measures("whole"), memberships, single_key=_representative_key()
    )
    own = group_key_sums(own_books, _measures("own"), memberships, single_key=_representative_key())
    increments = whole.join(own, on=OBLIGOR_GROUP_KEY, how="inner").select(
        pl.col(OBLIGOR_GROUP_KEY),
        (pl.col("_threshold_whole") - pl.col("_threshold_own"))
        .clip(lower_bound=0.0)
        .alias("group_threshold_increment"),
        (pl.col("_e_star_whole") - pl.col("_e_star_own"))
        .clip(lower_bound=0.0)
        .alias("group_e_star_increment"),
    )
    logger.debug("hierarchy: whole-group obligor increments computed for a scoped run")
    return materialise_frame(increments)


def attach_out_of_scope_threshold(
    exposures: pl.LazyFrame,
    increments: pl.LazyFrame,
    *,
    memberships: pl.LazyFrame | None,
) -> pl.LazyFrame:
    """Add ``out_of_scope_group_adjusted_exposure`` from the threshold increments.

    The retail-threshold amount (net of residential cover) the obligor or its
    group of connected clients owes to the reporting group's OTHER entities,
    broadcast to every row of the counterparty: the largest of its groups once
    each group's increment is added, less the largest on the run's own books
    (``lending_group_adjusted_exposure``), so the classifier's sum of the two is
    that group-wide maximum. Null where the group pass saw none of the
    counterparty's groups (an intragroup row kept on an individual run): nothing
    is owed elsewhere. Replaces the typed-null column the hierarchy producer
    seal declares.

    Args:
        exposures: The run's hierarchy-resolved exposures.
        increments: :func:`whole_group_increments`.
        memberships: As for :func:`whole_group_increments`.
    """
    threshold = pl.col("exposure_for_retail_threshold")
    figures = attach_group_figures(
        exposures.drop("out_of_scope_group_adjusted_exposure", strict=False),
        {"_own_max": threshold},
        memberships,
        single_key=_representative_key(),
    )
    # ``_seen`` gains 1 on every group the group pass saw, so its maximum says
    # whether ANY of the counterparty's groups is owed something elsewhere; a
    # counterparty none of whose groups it saw keeps a null carrier.
    figures = attach_group_figures(
        figures,
        {"_group_max": threshold, "_seen": pl.lit(0.0)},
        memberships,
        single_key=_representative_key(),
        key_additions=increments.select(
            pl.col(OBLIGOR_GROUP_KEY),
            pl.col("group_threshold_increment").alias("_group_max"),
            pl.lit(1.0).alias("_seen"),
        ),
    )
    return figures.with_columns(
        pl.when(pl.col("_seen") > 0.0)
        .then((pl.col("_group_max") - pl.col("_own_max")).clip(lower_bound=0.0))
        .alias("out_of_scope_group_adjusted_exposure")
    ).drop("_own_max", "_group_max", "_seen")


# =============================================================================
# Private helpers
# =============================================================================


def _representative_key() -> pl.Expr:
    """One key per row when no memberships are passed: its group, else itself."""
    return pl.coalesce(pl.col("lending_group_reference"), pl.col("counterparty_reference"))


def _measures(side: str) -> dict[str, pl.Expr]:
    """Both group measures, summed per counterparty (order-free), for one side of the comparison."""
    return {
        f"_threshold_{side}": order_free_sum(pl.col("exposure_for_retail_threshold")),
        f"_e_star_{side}": order_free_sum(
            e_star_contribution_expr(HIERARCHY_RESOLVED_EDGE.columns)
        ),
    }
