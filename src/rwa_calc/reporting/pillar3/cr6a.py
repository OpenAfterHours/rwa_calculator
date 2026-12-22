"""
Pillar 3 CR6-A — Scope of the use of IRB and SA approaches, declarative.

Pipeline position:
    sealed aggregator-exit ledger -> build_cr6a_spec(framework)
        -> cellspec.execute() -> CR6-A DataFrame

Cell semantics (recorded keying decision, this slice):

- Rows key on the ORIGINATION class's Art. 147 reading
  (``kernel.art147.ART147_CLASS_COL``, via tolerant per-value limbs): the
  sealed raw ``exposure_class`` — deliberately NOT the applied Art. 112 basis
  (``reporting_class_origin``): the CR6-A row axis is Art. 147-shaped (central
  governments / institutions / corporates / retail splits / equity) with no
  defaulted sink row, so the applied basis would silently drop defaulted-SA EAD
  out of every class row while the Total row (whole population) kept it. An
  SA-treated defaulted corporate belongs to the "Corporates" scope row —
  Art. 452(b) discloses the extent of IRB use across the obligor population,
  not the Art. 112 treatment assignment. Recorded in the plan §6 alongside F3.
  The one exception is an SA real-estate leg (``residential_mortgage`` /
  ``commercial_mortgage``, classes Art. 147 does not have): it reports in its
  OBLIGOR's Art. 147 class, a corporate's secured loan on row 3 (P1.532; UKB
  CR6-A ¶4 assigns exposures to Art. 147B roll-out classes, column b covers
  the SA exposures). Keyed on the raw class it was claimed by no row while the
  Total kept it.
- Column a = EAD on the IRB-family origin approaches (foundation_irb /
  advanced_irb / slotting); column b = EAD across all approaches; d is the IRB
  share a / b. The SA share is split in two: e (% subject to a roll-out plan,
  Art. 148) is the SA-treated legs ``kernel.sa_use_reason`` puts under a plan,
  and c (% subject to permanent partial use, Art. 150(1)) is the rest, so
  c + d + e = 100 on every row with exposure. The disclosure twin of C 08.07
  columns 0030-0050.
- Empty class rows report a/b = 0.0 with null percentages; the Total row
  spans the whole frame.

Lineage-instrumented (R20): ``cr6a_plans`` exposes the single (no sheet axis)
execution plan so ``reporting.lineage`` can drill into a reported cell.

References:
- CRR Art. 452(b); PRA PS1/26 Annex XXII (UK/UKB CR6-A)
- docs/plans/phase7-declarative-reporting.md §3.2/§6 (S8)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.reporting.cellspec import (
    CellSpec,
    Formula,
    RowPredicate,
    Sum,
    TemplateSpec,
    WeightedAvg,
    execute,
)
from rwa_calc.reporting.kernel.art147 import ART147_CLASS_COL, with_art147_class
from rwa_calc.reporting.kernel.sa_use_reason import ROLLOUT_REASON, sa_use_reason_expr
from rwa_calc.reporting.metadata import ReportingContext
from rwa_calc.reporting.pillar3.templates import CR6A_COLUMNS, get_cr6a_rows
from rwa_calc.reporting.plans import SheetPlan

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_calc.reporting.pillar3.templates import P3Row

# Single-frame lineage key: CR6-A has no sheet axis, so its one plan keys under
# a canonical name (see reporting.plans / _resolve_sheet_key single_frame path).
_SHEET_KEY = "cr6a"

# The origin approaches counted as "IRB" for scope-of-use purposes
# (slotting is an IRB permission — templates and the retired imperative agree).
_IRB_FAMILY: tuple[str, ...] = ("foundation_irb", "advanced_irb", "slotting")

# 1.0 on an SA-treated leg under an Art. 148 roll-out plan, else 0.0; column e is
# its exposure-weighted average.
_ROLLOUT_COL = "cr6a_rollout"


def _permanent_partial_use_percentage(
    cells: Mapping[str, float | None], _prior: bool
) -> float | None:
    """Column c = (b - a) / b x100 less column e: the SA share of the row that no
    roll-out plan covers."""
    total = cells["b"]
    if total is None or total <= 0:
        return None
    return (total - (cells["a"] or 0.0)) / total * 100.0 - (cells["e"] or 0.0)


def _irb_percentage(cells: Mapping[str, float | None], _prior: bool) -> float | None:
    """Column d = a / b x100 — the IRB share of the row."""
    total = cells["b"]
    if total is None or total <= 0:
        return None
    return (cells["a"] or 0.0) / total * 100.0


def _membership(row: P3Row) -> RowPredicate | None:
    """Row membership on the Art. 147 class (tolerant per-value limbs over the
    derived ``ART147_CLASS_COL`` — the raw origination class, save an SA
    real-estate leg's obligor class; see module docstring)."""
    if row.is_total:
        return RowPredicate()
    if not row.exposure_classes:
        return None
    limbs = tuple(
        RowPredicate(equals=((ART147_CLASS_COL, value),)) for value in row.exposure_classes
    )
    return limbs[0] if len(limbs) == 1 else RowPredicate(any_of=limbs)


@cites("CRR Art. 452")
def build_cr6a_spec(framework: str) -> TemplateSpec:
    """Build the CR6-A TemplateSpec for one framework's row set.

    Carries the Art. 452(b) citation for the scope-of-IRB-use disclosure.
    """
    rows = tuple(get_cr6a_rows(framework))
    cells: dict[tuple[str, str], CellSpec] = {}
    for row in rows:
        member = _membership(row)
        if member is None:
            continue
        irb_member = (
            RowPredicate(approaches_origin=_IRB_FAMILY)
            if row.is_total
            else RowPredicate(
                approaches_origin=_IRB_FAMILY, any_of=member.any_of, equals=member.equals
            )
        )
        cells[(row.ref, "a")] = CellSpec(
            Sum("reporting_ead"), predicate=irb_member, empty_cell="zero"
        )
        cells[(row.ref, "b")] = CellSpec(Sum("reporting_ead"), predicate=member, empty_cell="zero")
        cells[(row.ref, "c")] = CellSpec(
            Formula(refs=("a", "b", "e"), fn=_permanent_partial_use_percentage)
        )
        cells[(row.ref, "d")] = CellSpec(Formula(refs=("a", "b"), fn=_irb_percentage))
        cells[(row.ref, "e")] = CellSpec(
            WeightedAvg(_ROLLOUT_COL, weight="reporting_ead", scale=100.0), predicate=member
        )
    return TemplateSpec(
        name="cr6a",
        rows=rows,
        column_refs=tuple(col.ref for col in CR6A_COLUMNS),
        cells=cells,
        empty_cell="null",
    )


_CR6A_SPECS: dict[str, TemplateSpec] = {
    framework: build_cr6a_spec(framework) for framework in ("CRR", "BASEL_3_1")
}


def cr6a_plans(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, SheetPlan]:
    """Build the single CR6-A execution plan (the lineage seam).

    CR6-A has no sheet axis and runs over the FULL sealed ledger plus the one
    derived row key (``with_art147_class``: the raw origination
    ``exposure_class``, save an SA real-estate leg's obligor class), so the one
    plan keys under the single-frame canonical key. Preserves the imperative generator's error
    contract: missing EAD, class or approach columns record the CR6-A error and
    yield no plan. There is no post-execute pass, so ``negative_cols`` is empty.
    """
    if (
        "ead_final" not in cols
        or "exposure_class" not in cols
        or not ({"approach_applied", "approach"} & cols)
    ):
        errors.append("CR6-A: missing required columns")
        return {}
    spec = _CR6A_SPECS.get(framework) or build_cr6a_spec(framework)
    return {
        _SHEET_KEY: SheetPlan(
            spec=spec,
            frame=_with_rollout_flag(with_art147_class(results.collect(), framework)),
            ctx=ReportingContext(),
            negative_cols=frozenset(),
        )
    }


def _with_rollout_flag(data: pl.DataFrame) -> pl.DataFrame:
    """Mark the SA-treated legs under a roll-out plan (``_ROLLOUT_COL``). A frame
    that seals no origin approach marks none, and column a finds none on IRB."""
    cols = set(data.columns)
    if "reporting_approach_origin" not in cols:
        return data.with_columns(pl.lit(0.0).alias(_ROLLOUT_COL))
    on_irb = pl.col("reporting_approach_origin").is_in(list(_IRB_FAMILY)).eq_missing(pl.lit(True))
    under_plan = sa_use_reason_expr(cols).eq_missing(pl.lit(ROLLOUT_REASON))
    return data.with_columns((~on_irb & under_plan).cast(pl.Float64).alias(_ROLLOUT_COL))


def generate_cr6a(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, pl.DataFrame]:
    """Execute CR6-A over the full sealed ledger (keyed like ``cr6a_plans``).

    The thin consumer of ``cr6a_plans``: it executes each plan under the same
    key, so a cell's reported value and its spec agree. CR6-A has no
    post-execute pass, so this is a plain ``execute``. The dispatch router
    unwraps the single-frame dict for the ``Pillar3TemplateBundle.cr6a`` field.
    """
    return {
        key: execute(plan.spec, plan.frame, plan.ctx)
        for key, plan in cr6a_plans(results, cols, framework, errors).items()
    }
