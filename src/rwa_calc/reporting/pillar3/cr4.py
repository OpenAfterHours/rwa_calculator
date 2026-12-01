"""
Pillar 3 CR4 — SA exposure and CRM effects, as a declarative TemplateSpec.

Pipeline position:
    sealed aggregator-exit ledger -> build_cr4_spec(framework)
        -> cellspec.execute() -> CR4 DataFrame

UKB CR4 columns a/b use the origin approach and class; columns c–f use the
post-CRM treatment. The pre-conversion exposure is net of specific credit
adjustments. Physical property residuals retain the property class for
disclosure. The actual RWEA, including any lien-priority or currency adjustment,
drives column e. CRR retains the origin-approach population.

References:
- CRR Art. 444(e); PRA PS1/26 Annex XX (UK/UKB CR4 instructions)
- COREP Annex II C 07.00 ¶40-43, ¶56/56A/¶65 (two-step class assignment)
- docs/plans/phase7-declarative-reporting.md §3.2/§6 (S8, decision F3)
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from watchfire import cites

from rwa_calc.reporting.cellspec import (
    CellSpec,
    Formula,
    RowPredicate,
    Sum,
    TemplateSpec,
    execute,
)
from rwa_calc.reporting.metadata import ReportingContext
from rwa_calc.reporting.pillar3.sa_scope import property_membership, sa_credit_risk_population
from rwa_calc.reporting.pillar3.templates import get_cr4_columns, get_cr4_rows
from rwa_calc.reporting.plans import SheetPlan

if TYPE_CHECKING:
    from collections.abc import Mapping

    import polars as pl

    from rwa_calc.reporting.pillar3.templates import P3Row

# Single-frame lineage key: CR4 has no sheet axis, so its one plan keys under a
# canonical name (see reporting.plans / _resolve_sheet_key single_frame path).
_SHEET_KEY = "cr4"


def _density(cells: Mapping[str, float | None], _prior: bool) -> float | None:
    """Column f = e / (c + d) — RWEA density over the post-CRM amounts."""
    denominator = (cells["c"] or 0.0) + (cells["d"] or 0.0)
    if denominator <= 0 or cells["e"] is None:
        return None
    return cells["e"] / denominator


def _row_cells(row: P3Row, framework: str) -> dict[str, CellSpec] | None:
    """The column bindings for one CR4 row (None = row stays unbound/null)."""
    memo = row.ref in {"9a", "9b", "9c", "9d", "9e"}
    if not row.is_total and not row.exposure_classes and not memo:
        return None
    classes = (
        ("retail_mortgage", "residential_mortgage", "commercial_mortgage")
        if memo
        else row.exposure_classes
    )
    terms = (("ukb_re_subrow", row.ref),) if memo else ()
    approaches = ("standardised", "equity") if framework == "BASEL_3_1" else ()
    origin = RowPredicate(classes_origin=classes, approaches_origin=approaches, equals=terms)
    post = RowPredicate(classes=classes, approaches=approaches, equals=terms)
    if framework == "BASEL_3_1" and row.ref == "9":
        origin = replace(property_membership(classes, origin=True), approaches_origin=approaches)
        post = replace(property_membership(classes), approaches=approaches)
    return {
        "a": CellSpec(
            Sum("reporting_gross_on_bs"),
            predicate=origin,
            empty_cell="zero",
        ),
        "b": CellSpec(
            Sum("reporting_gross_off_bs"),
            predicate=origin,
            empty_cell="zero",
        ),
        "c": CellSpec(
            Sum("reporting_ead"),
            predicate=replace(post, on_balance_sheet=True),
            empty_cell="zero",
        ),
        "d": CellSpec(
            Sum("reporting_ead"),
            predicate=replace(post, on_balance_sheet=False),
            empty_cell="zero",
        ),
        "e": CellSpec(
            Sum("rwa_final"),
            predicate=post,
            empty_cell="zero",
        ),
        "f": CellSpec(Formula(refs=("c", "d", "e"), fn=_density)),
    }


@cites("CRR Art. 444")
def build_cr4_spec(framework: str) -> TemplateSpec:
    """Build the CR4 TemplateSpec for one framework's row set.

    Carries the Art. 444(e) citation for the SA exposure-and-CRM-effects
    disclosure, with the class rows keyed per the recorded F3 decision
    (origin class for the pre-CRM columns, post-substitution class for the
    post-CRM columns).
    """
    rows = tuple(get_cr4_rows(framework))
    cells: dict[tuple[str, str], CellSpec] = {}
    for row in rows:
        row_cells = _row_cells(row, framework)
        if row_cells is None:
            continue
        for col_ref, cell in row_cells.items():
            cells[(row.ref, col_ref)] = cell
    return TemplateSpec(
        name="cr4",
        rows=rows,
        column_refs=tuple(col.ref for col in get_cr4_columns(framework)),
        cells=cells,
        predicate=RowPredicate(
            approaches_origin=() if framework == "BASEL_3_1" else ("standardised",)
        ),
        empty_cell="null",
    )


_CR4_SPECS: dict[str, TemplateSpec] = {
    framework: build_cr4_spec(framework) for framework in ("CRR", "BASEL_3_1")
}


def cr4_plans(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, SheetPlan]:
    """Build the single CR4 execution plan (the lineage seam).

    CR4 has no sheet axis, so the one plan keys under the single-frame
    canonical key. The plan's frame is the SA credit-risk population
    (``sa_scope.sa_credit_risk_population``) — the full ledger with the
    counterparty-credit-risk and settlement synthetic legs dropped and the
    ``facility_undrawn`` commitment reclassified off-balance-sheet — so every
    column reports over one population; the spec's origin-standardised
    ``predicate`` narrows it further per cell, exactly as ``execute`` applies it.
    Preserves the imperative generator's error contract: a missing ``ead_final``
    or RWA column records the CR4 error and yields no plan. There is no
    post-execute pass, so ``negative_cols`` is empty.
    """
    if "ead_final" not in cols or not ({"rwa_final", "rwa"} & cols):
        errors.append("CR4: missing EAD or RWA column")
        return {}
    spec = _CR4_SPECS.get(framework) or build_cr4_spec(framework)
    frame = sa_credit_risk_population(results, cols, framework).collect()
    return {
        _SHEET_KEY: SheetPlan(
            spec=spec,
            frame=frame,
            ctx=ReportingContext(),
            negative_cols=frozenset(),
        )
    }


def generate_cr4(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, pl.DataFrame]:
    """Execute CR4 over the SA credit-risk population (keyed like ``cr4_plans``).

    The thin consumer of ``cr4_plans``: it executes each plan under the same
    key, so a cell's reported value and its spec agree. CR4 has no post-execute
    pass, so this is a plain ``execute``. The dispatch router unwraps the
    single-frame dict for the ``Pillar3TemplateBundle.cr4`` field.
    """
    return {
        key: execute(plan.spec, plan.frame, plan.ctx)
        for key, plan in cr4_plans(results, cols, framework, errors).items()
    }
