"""Closing EAD-weighted PD for UKB CR9 column f (UK Disclosure Annex XXII).

The closing credit ledger determines the CR6 exposure-weighted PD and its
approach, class and pre-floor PD band. Opening obligor counts, defaults and
annual rates are resolved from dated reporting evidence in reporting.history.
Both paths retain sparse PD-band rows and the total for each reported class.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.reporting.cellspec import (
    CellSpec,
    RowPredicate,
    TemplateSpec,
    WeightedAvg,
    execute,
)
from rwa_calc.reporting.metadata import ReportingContext
from rwa_calc.reporting.pillar3.templates import (
    CR6_PD_RANGES,
    CR9_AIRB_CLASSES,
    CR9_COLUMN_REFS,
    CR9_FIRB_CLASSES,
    P3Row,
)
from rwa_calc.reporting.plans import SheetPlan

if TYPE_CHECKING:
    from rwa_calc.reporting.pillar3.templates import CR9ClassSpec

# The origin-approach blocks, in the retained emission order.
_APPROACH_CLASSES: tuple[tuple[str, tuple[tuple[str, str, CR9ClassSpec], ...]], ...] = (
    ("foundation_irb", tuple(CR9_FIRB_CLASSES)),
    ("advanced_irb", tuple(CR9_AIRB_CLASSES)),
)

# Compound sheet key (``approach - leaf class``) -> its col-`a` class display
# label. The lineage plan/generate split keys sheets by this compound key, so the
# label lookup is recovered from the key (the plan carries no per-sheet display).
_SHEET_DISPLAY: dict[str, str] = {
    f"{approach_val} - {class_key}": class_display
    for approach_val, class_defs in _APPROACH_CLASSES
    for class_key, class_display, _leaf in class_defs
}

# The derived PD-band allocation column (pre-floor PD; defaulted -> 1.0).
_ALLOC_COL = "cr9_alloc_pd"

# The Float64 value columns the executor computes (a/b are String post-steps).
_VALUE_REFS: tuple[str, ...] = tuple(ref for ref in CR9_COLUMN_REFS if ref not in ("a", "b"))

_CR9_ROWS: tuple[P3Row, ...] = tuple(
    P3Row(ref, label) for _lower, _upper, ref, label in CR6_PD_RANGES
) + (P3Row("18", "Total", is_total=True),)

_BAND_BY_REF: dict[str, tuple[float, float]] = {
    ref: (lower, upper) for lower, upper, ref, _label in CR6_PD_RANGES
}


def _leaf_expr(leaf: CR9ClassSpec, cols: set[str]) -> pl.Expr:
    """Resolve a CR9 leaf-class descriptor into a row-filter expression.

    Ports the retired ``_cr9_class_predicate`` verbatim, with the class term
    retargeted onto the obligor ``reporting_class_origin`` (recorded F3
    close-out). Degrades gracefully when a discriminator column is absent:
    the clause is dropped (residual corporate rows collapse onto the non-SME
    leaf), except ``financial_large=True`` which becomes match-nothing.

    References:
        PRA PS1/26 Annex XXII, Art. 147(2)(b)-(d), 147A.
    """
    predicate = pl.col("reporting_class_origin").is_in(list(leaf.exposure_classes))
    if leaf.is_sme is not None and "is_sme" in cols:
        predicate = predicate & (pl.col("is_sme") == leaf.is_sme)
    if leaf.property_type is not None and "property_type" in cols:
        predicate = predicate & (pl.col("property_type") == leaf.property_type)
    if leaf.financial_large is not None:
        if "cp_is_financial_sector_entity" in cols:
            flag = pl.col("cp_is_financial_sector_entity").fill_null(value=False)
            predicate = predicate & (flag == leaf.financial_large)
        elif leaf.financial_large:
            predicate = pl.lit(value=False)
    return predicate


def _prepare(
    data: pl.DataFrame, cols: set[str], report_source: str, alloc_source: str | None
) -> pl.DataFrame:
    """Add the normalized default flag and (for CR9) the allocation column.

    ``is_defaulted`` is normalized to the retired detection ladder — the flag
    when present (nulls as False), else post-floor PD >= 100% — so the strict
    ``RowPredicate.is_defaulted`` field drives the defaulted-obligor count.
    ``cr9_alloc_pd`` allocates on the pre-floor PD with defaulted rows forced
    to the 100% band (the recorded CR6-family fix).
    """
    if "is_defaulted" in cols:
        defaulted = pl.col("is_defaulted").fill_null(value=False)
    elif report_source in cols:
        defaulted = (pl.col(report_source) >= 1.0).fill_null(value=False)
    else:
        defaulted = pl.lit(value=False)
    exprs = [defaulted.alias("is_defaulted")]
    if alloc_source is not None:
        exprs.append(
            pl.when(defaulted).then(pl.lit(1.0)).otherwise(pl.col(alloc_source)).alias(_ALLOC_COL)
        )
    return data.with_columns(exprs)


def _backtest_cells(
    cols: set[str], report_source: str, member: RowPredicate
) -> dict[str, CellSpec]:
    """The c-h value bindings for one back-testing row (CR9 band / CR9.1
    grade / Total), over an already-narrowed membership predicate."""
    if not ({"ead_final", "reporting_ead"} & cols):
        return {}
    return {
        "f": CellSpec(
            WeightedAvg(report_source, weight="reporting_ead", scale=100.0), predicate=member
        )
    }


def _build_cr9_spec(cols: set[str], report_source: str) -> TemplateSpec:
    """The per-sheet CR9 spec (shared across sheets — the class narrowing
    happens before execution; rows carry only the PD-band terms)."""
    cells: dict[tuple[str, str], CellSpec] = {}
    for row in _CR9_ROWS:
        if row.is_total:
            member = RowPredicate()
        else:
            lower, upper = _BAND_BY_REF[row.ref]
            high = upper if not math.isinf(upper) else float("inf")
            member = RowPredicate(between=((_ALLOC_COL, lower, high),))
        for col_ref, cell in _backtest_cells(cols, report_source, member).items():
            cells[(row.ref, col_ref)] = cell
    return TemplateSpec(
        name="cr9",
        rows=_CR9_ROWS,
        column_refs=_VALUE_REFS,
        cells=cells,
        empty_cell="null",
    )


def cr9_plans(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, SheetPlan]:
    """Build the per-(approach x leaf-class) CR9 execution plans for lineage.

    Keys each plan on the COMPOUND sheet key ``f"{approach} - {class_key}"`` (the
    origin approach x the Annex XXII leaf class), preserving ``generate_cr9``'s
    error contract. Basel 3.1 ONLY — like CMS1/CMS2, a CRR run yields ``{}`` so a
    CRR lineage request degrades to a clean no-lineage rather than crashing. Each
    plan's ``frame`` is the class-narrowed slice (the approach x ``_leaf_expr``
    pre-filter that keys the sheet); the shared spec carries only the PD-band terms
    (the c08_02/c08_03 shared-prepared pattern — the class narrowing lives in the
    pre-sliced frame, not the cell predicates). The derived ``cr9_alloc_pd`` column
    forces defaulted legs into the 100% PD band (row 17), so a defaulted leg drills
    in that band. CR9 carries no "(-)"-labelled deduction column, so
    ``negative_cols`` is empty (the obligor basis reports no substitution flow)."""
    if framework != "BASEL_3_1":
        return {}
    if "exposure_class" not in cols or not ({"approach_applied", "approach"} & cols):
        errors.append("CR9: missing required columns (exposure_class, approach)")
        return {}
    alloc_source = "pd" if "pd" in cols else ("pd_floored" if "pd_floored" in cols else None)
    if alloc_source is None:
        errors.append("CR9: no PD column available — skipping PD backtesting")
        return {}
    report_source = "pd_floored" if "pd_floored" in cols else alloc_source

    data = results.collect()
    population = data.filter(
        pl.col("reporting_approach_origin").is_in(["foundation_irb", "advanced_irb"])
    )
    if population.height == 0:
        return {}
    population = _prepare(population, cols, report_source, alloc_source)
    spec = _build_cr9_spec(cols, report_source)

    plans: dict[str, SheetPlan] = {}
    for approach_val, class_defs in _APPROACH_CLASSES:
        approach_data = population.filter(pl.col("reporting_approach_origin") == approach_val)
        if approach_data.height == 0:
            continue
        for class_key, _class_display, leaf in class_defs:
            class_data = approach_data.filter(_leaf_expr(leaf, cols))
            if class_data.height == 0:
                continue
            plans[f"{approach_val} - {class_key}"] = SheetPlan(
                spec=spec,
                frame=class_data,
                ctx=ReportingContext(),
                negative_cols=frozenset(),
            )
    return plans


@cites("PS1/26, paragraph 147.2")
def generate_cr9(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, pl.DataFrame]:
    """Execute CR9 per approach x leaf class over the sealed ledger.

    Iterates ``cr9_plans`` (so a cell's spec and its reported value key
    identically) and applies the two post-execute passes on each reported frame —
    the sparse ``_drop_empty_bands`` filter (keeps only populated PD bands plus the
    Total row) and the String label injection (cols ``a``/``b``, which the tie-out
    sweep skips as String columns). Preserves the imperative generator's contracts:
    Basel 3.1 only; missing class/approach columns record "CR9: missing required
    columns"; a missing PD source records the skip error; an empty IRB population
    yields ``{}`` silently; a leaf with no rows produces no dict entry.
    """
    result: dict[str, pl.DataFrame] = {}
    for sheet_key, plan in cr9_plans(results, cols, framework, errors).items():
        frame = execute(plan.spec, plan.frame)
        frame = _drop_empty_bands(frame, plan.frame)
        result[sheet_key] = _with_labels(frame, _SHEET_DISPLAY[sheet_key])
    return result


def cr9_1_plans(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, SheetPlan]:
    """Build the per-(approach x leaf-class) CR9.1 execution plans for lineage.

    Like CR9, keys on the COMPOUND ``f"{approach} - {class_key}"`` sheet key, but
    each class sheet has its OWN spec — rows are the distinct ECAI grades on that
    class (data-driven, the c08_02 pattern) built by ``_build_cr9_1_spec``. Basel
    3.1 only, scoped to obligors flagged ``ecai_pd_mapping``. The engine produces
    NEITHER ``ecai_pd_mapping`` NOR ``external_rating_equivalent``, so CR9.1 yields
    ``{}`` on the real pipeline (the recorded S1 accept-empty decision) and only
    comes alive on a seeded frame — so it has no acceptance tie-out, only the
    seeded unit pin. Preserves ``generate_cr9_1``'s error contract: a missing scope
    column yields ``{}`` SILENTLY; a missing PD source records the skip error. No
    "(-)"-labelled deduction column, so ``negative_cols`` is empty."""
    if framework != "BASEL_3_1":
        return {}
    if (
        "exposure_class" not in cols
        or not ({"approach_applied", "approach"} & cols)
        or "ecai_pd_mapping" not in cols
        or "external_rating_equivalent" not in cols
    ):
        return {}
    report_source = "pd_floored" if "pd_floored" in cols else ("pd" if "pd" in cols else None)
    if report_source is None:
        errors.append("CR9.1: no PD column available — skipping ECAI backtesting")
        return {}

    data = results.collect()
    population = data.filter(
        pl.col("reporting_approach_origin").is_in(["foundation_irb", "advanced_irb"])
    )
    if population.height == 0:
        return {}
    population = population.filter(pl.col("ecai_pd_mapping"))
    if population.height == 0:
        return {}
    population = _prepare(population, cols, report_source, alloc_source=None)

    plans: dict[str, SheetPlan] = {}
    for approach_val, class_defs in _APPROACH_CLASSES:
        approach_data = population.filter(pl.col("reporting_approach_origin") == approach_val)
        if approach_data.height == 0:
            continue
        for class_key, _class_display, leaf in class_defs:
            class_data = approach_data.filter(_leaf_expr(leaf, cols))
            if class_data.height == 0:
                continue
            plans[f"{approach_val} - {class_key}"] = SheetPlan(
                spec=_build_cr9_1_spec(class_data, cols, report_source),
                frame=class_data,
                ctx=ReportingContext(),
                negative_cols=frozenset(),
            )
    return plans


@cites("PS1/26, paragraph 147.2")
def generate_cr9_1(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, pl.DataFrame]:
    """Execute CR9.1 per approach x leaf class, grouped by ECAI grade.

    Iterates ``cr9_1_plans`` (so a cell's spec and its reported value key
    identically) and injects the String label columns (``a``/``b`` and the dynamic
    ``external_rating_equivalent`` grade column, all skipped by the tie-out sweep).
    Preserves the imperative generator's contracts: Basel 3.1 only; a missing scope
    column (``ecai_pd_mapping`` / ``external_rating_equivalent`` / class / approach)
    yields ``{}`` SILENTLY — the engine produces neither scope column, so CR9.1 is
    empty on the real pipeline (recorded S1 accept-empty decision); a missing PD
    source records the skip error.
    """
    result: dict[str, pl.DataFrame] = {}
    for sheet_key, plan in cr9_1_plans(results, cols, framework, errors).items():
        frame = execute(plan.spec, plan.frame)
        result[sheet_key] = _with_labels(frame, _SHEET_DISPLAY[sheet_key], grade_column=True)
    return result


def _build_cr9_1_spec(class_data: pl.DataFrame, cols: set[str], report_source: str) -> TemplateSpec:
    """Build the per-grade CR9.1 spec (rows discovered from the frame's distinct
    ECAI grades, order-preserving, plus a Total row)."""
    grades = class_data["external_rating_equivalent"].unique(maintain_order=True).to_list()
    rows = tuple(P3Row(str(grade), str(grade)) for grade in grades) + (
        P3Row("Total", "Total", is_total=True),
    )
    cells: dict[tuple[str, str], CellSpec] = {}
    for row in rows:
        member = (
            RowPredicate()
            if row.is_total
            else RowPredicate(equals=(("external_rating_equivalent", row.name),))
        )
        for col_ref, cell in _backtest_cells(cols, report_source, member).items():
            cells[(row.ref, col_ref)] = cell
    return TemplateSpec(
        name="cr9_1",
        rows=rows,
        column_refs=_VALUE_REFS,
        cells=cells,
        empty_cell="null",
    )


def _drop_empty_bands(frame: pl.DataFrame, class_data: pl.DataFrame) -> pl.DataFrame:
    """Keep only populated PD-band rows plus the Total row — the retired
    sparse-emission convention (CR6 by contrast renders empty bands as
    all-null rows)."""
    populated = [
        ref
        for lower, upper, ref, _label in CR6_PD_RANGES
        if class_data.filter(
            (pl.col(_ALLOC_COL) >= lower)
            & ((pl.col(_ALLOC_COL) < upper) if not math.isinf(upper) else pl.lit(value=True))
        ).height
        > 0
    ]
    return frame.filter(pl.col("row_ref").is_in([*populated, "18"]))


def _with_labels(
    frame: pl.DataFrame, class_display: str, *, grade_column: bool = False
) -> pl.DataFrame:
    """Inject the String columns: a = the class display label, b = the row
    name (PD-band label / ECAI grade / "Total"); CR9.1 additionally carries
    the dynamic ``external_rating_equivalent`` String column."""
    frame = frame.with_columns(
        pl.lit(class_display).alias("a"),
        pl.col("row_name").alias("b"),
    )
    ordered = ["row_ref", "row_name", "a", "b", *_VALUE_REFS]
    if grade_column:
        frame = frame.with_columns(pl.col("row_name").alias("external_rating_equivalent"))
        ordered.append("external_rating_equivalent")
    return frame.select(ordered)
