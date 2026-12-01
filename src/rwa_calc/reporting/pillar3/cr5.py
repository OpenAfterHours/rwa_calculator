"""
Pillar 3 CR5 — SA risk-weight allocation, as a declarative TemplateSpec.

Pipeline position:
    sealed aggregator-exit ledger -> _with_rw_bucket() -> build_cr5_spec(framework)
        -> cellspec.execute() -> CR5 DataFrame

For UKB CR5, the band and post-CRM amount follow the protected or unprotected
leg's post-CRM approach and class. Pre-conversion columns use its original
approach and class and deduct specific credit adjustments. Dedicated standardised
equity counts on its Article 133 end-state weight. Credit risk excludes CCR,
settlement and securitisation exposures. CRR retains the origin-approach scope.

UKB regulatory mortgage parts disclose at their own weights, including the
counterparty-weighted residual of a physical split. The row on the sealed
ledger retains its actual RWEA. The disclosed band excludes Article 123B's
currency multiplier and the external-senior charges in Articles 124G, 124H(3)
and 124I. Risk weights outside named UKB bands enter Others. Column ae uses
the availability of an own external ECAI assessment.

References:
- CRR Art. 444(e); PRA PS1/26 Annex XX (UK/UKB CR5 instructions, incl. the
  Art. 123B and 55%-LTV two-part reporting overrides)
- COREP Annex II C 07.00 ¶56A/¶65 (substitution reallocation)
- docs/plans/phase7-declarative-reporting.md §3.2/§6 (S8, decision F3)
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.engine.sa.b31_risk_weight_tables import b31_income_property_band_expr
from rwa_calc.reporting.cellspec import (
    CellSpec,
    Formula,
    RowPredicate,
    Sum,
    TemplateSpec,
    WeightedAvg,
    execute,
)
from rwa_calc.reporting.kernel.bases import substituted_leg
from rwa_calc.reporting.kernel.rw_parts import RW_PART_COL, split_risk_weight_parts
from rwa_calc.reporting.metadata import ReportingContext
from rwa_calc.reporting.pillar3.sa_scope import property_membership, sa_credit_risk_population
from rwa_calc.reporting.pillar3.templates import (
    get_cr5_columns,
    get_cr5_risk_weights,
    get_cr5_rows,
)
from rwa_calc.reporting.plans import SheetPlan

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from rwa_calc.reporting.pillar3.templates import P3Row

# Single-frame lineage key: CR5 has no sheet axis, so its one plan keys under a
# canonical name (see reporting.plans / _resolve_sheet_key single_frame path).
_SHEET_KEY = "cr5"

# Band-match tolerance: ±0.5pp half-open window around each disclosed risk
# weight (generator heritage — a blended RW like 0.2458 lands in the 25% band).
_BAND_TOL = 0.005

# The derived banding column added by ``_with_rw_bucket``.
_BUCKET_COL = "cr5_rw_bucket"

# The derived rating-presence discriminator added by ``_with_unrated_flag``
# (True = no own nominated-ECAI assessment → counts in the "of which: unrated"
# column q / ae).
_UNRATED_COL = "cr5_unrated"


def _membership(row: P3Row, framework: str, *, origin: bool = False) -> RowPredicate | None:
    """Membership on the requested side of CRM. Property rows are mutually exclusive."""
    if row.is_total:
        return RowPredicate()
    terms: tuple[tuple[str, str], ...] = ()
    classes = row.exposure_classes
    if row.ref in {"9a", "9b", "9c", "9d", "9e"}:
        classes = ("retail_mortgage", "residential_mortgage", "commercial_mortgage")
        terms = (("ukb_re_subrow", row.ref),)
    if row.ref in {"9f", "9g"}:
        classes = ("retail_mortgage", "residential_mortgage", "commercial_mortgage")
        terms = (("ukb_split_detail", row.ref),)
    if not classes:
        return None
    if framework == "BASEL_3_1" and row.ref in {"9", "9f", "9g"}:
        return replace(property_membership(classes, origin=origin), equals=terms)
    if origin:
        return RowPredicate(classes_origin=classes, equals=terms)
    return RowPredicate(classes=classes, equals=terms)


def _other_deducted_fn(
    band_refs: tuple[str, ...], total_ref: str
) -> Callable[[Mapping[str, float | None], bool], float | None]:
    """Residual Formula: max(0, Total - Σ band allocations)."""

    def fn(cells: Mapping[str, float | None], _prior: bool) -> float | None:
        total = cells[total_ref] or 0.0
        allocated = sum(cells[ref] or 0.0 for ref in band_refs)
        return max(0.0, total - allocated)

    return fn


@cites("CRR Art. 444")
def build_cr5_spec(framework: str) -> TemplateSpec:
    """Build the CR5 TemplateSpec for one framework's band/row layout.

    Carries the Art. 444(e) citation for the SA risk-weight allocation
    disclosure, keyed on the post-substitution class per the recorded F3
    decision.
    """
    # UKB has an Others column for weights that the template does not name.
    # Compare named bands to numerical precision; do not round a blend into one.
    band_tolerance = 1e-10 if framework == "BASEL_3_1" else _BAND_TOL
    rows = tuple(get_cr5_rows(framework))
    bands = get_cr5_risk_weights(framework)
    column_refs = tuple(col.ref for col in get_cr5_columns(framework))
    n = len(bands)
    band_refs = column_refs[:n]
    other_ref, total_ref, unrated_ref = column_refs[n], column_refs[n + 1], column_refs[n + 2]
    is_b31 = framework == "BASEL_3_1"
    residual = _other_deducted_fn(band_refs, total_ref)

    cells: dict[tuple[str, str], CellSpec] = {}
    for row in rows:
        member = _membership(row, framework)
        if member is None:
            continue
        if is_b31:
            member = replace(member, approaches=("standardised", "equity"))
        for i, (rw_value, _label) in enumerate(bands):
            band = replace(
                member,
                between=((_BUCKET_COL, rw_value - band_tolerance, rw_value + band_tolerance),),
            )
            cells[(row.ref, band_refs[i])] = CellSpec(
                Sum("reporting_ead"), predicate=band, empty_cell="zero"
            )
        cells[(row.ref, other_ref)] = CellSpec(Formula(refs=(*band_refs, total_ref), fn=residual))
        cells[(row.ref, total_ref)] = CellSpec(
            Sum("reporting_ead"), predicate=member, empty_cell="zero"
        )
        cells[(row.ref, unrated_ref)] = CellSpec(
            Sum("reporting_ead"),
            predicate=replace(member, equals=(*member.equals, (_UNRATED_COL, True))),
            empty_cell="zero",
        )
        if is_b31:
            before_crm = _membership(row, framework, origin=True)
            assert before_crm is not None
            before_crm = replace(before_crm, approaches_origin=("standardised", "equity"))
            cells[(row.ref, "ba")] = CellSpec(
                Sum("reporting_gross_on_bs"),
                predicate=before_crm,
                empty_cell="zero",
            )
            cells[(row.ref, "bb")] = CellSpec(
                Sum("reporting_gross_off_bs"),
                predicate=before_crm,
                empty_cell="zero",
            )
            cells[(row.ref, "bc")] = CellSpec(
                WeightedAvg("ccf", weight="reporting_gross_off_bs"),
                predicate=replace(before_crm, on_balance_sheet=False),
            )
            cells[(row.ref, "bd")] = CellSpec(
                Sum("reporting_ead"), predicate=member, empty_cell="zero"
            )
    return TemplateSpec(
        name="cr5",
        rows=rows,
        column_refs=column_refs,
        cells=cells,
        predicate=RowPredicate(approaches_origin=() if is_b31 else ("standardised",)),
        empty_cell="null",
    )


_CR5_SPECS: dict[str, TemplateSpec] = {
    framework: build_cr5_spec(framework) for framework in ("CRR", "BASEL_3_1")
}


def cr5_plans(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, SheetPlan]:
    """Build the single CR5 execution plan (the lineage seam).

    CR5 has no sheet axis, so the one plan keys under the single-frame
    canonical key. The plan's frame is the SA credit-risk population
    (``sa_scope.sa_credit_risk_population`` — counterparty-credit-risk and
    settlement legs dropped, the ``facility_undrawn`` commitment reclassified
    off-balance-sheet) carrying the derived ``cr5_rw_bucket`` banding column
    (the Art. 123B pre-multiplier override) and the ``cr5_unrated`` rating-
    presence flag, so the band/unrated cell predicates key off columns the
    frame holds; the spec's origin-standardised ``predicate`` narrows it
    further per cell, exactly as ``execute`` applies it. Preserves the
    imperative generator's error contract: a missing ``ead_final`` or
    ``risk_weight`` column records the CR5 error and yields no plan. There is
    no post-execute pass, so ``negative_cols`` is empty.
    """
    if "ead_final" not in cols or "risk_weight" not in cols:
        errors.append("CR5: missing EAD or risk_weight column")
        return {}
    spec = _CR5_SPECS.get(framework) or build_cr5_spec(framework)
    frame = sa_credit_risk_population(results, cols, framework)
    if framework == "BASEL_3_1":
        narrowed = split_risk_weight_parts(
            frame.collect(),
            exposure_cols=("reporting_ead", "reporting_gross_on_bs", "reporting_gross_off_bs"),
            rwea_cols=(),
        )
        frame = narrowed.lazy()
        cols = set(narrowed.columns)
        roles = [name for name in (RW_PART_COL, "re_split_role") if name in cols]
        if roles:
            # Older ledgers identified physical parts without the newer property
            # metadata. An evidenced Art. 124J part never qualifies for split detail.
            eligible = (
                pl.col("ukb_re_subrow").is_in(["9a", "9c"])
                if "ukb_re_subrow" in cols
                else pl.lit(True)
            )
            if "ukb_re_limb" in cols:
                eligible &= ~pl.col("ukb_re_limb").eq_missing("other")
            role = pl.coalesce(roles)
            frame = frame.with_columns(
                pl.when(eligible & role.is_in(["secured", "secured_rre", "secured_cre"]))
                .then(pl.lit("9f"))
                .when(eligible & (role == "residual"))
                .then(pl.lit("9g"))
                .alias("ukb_split_detail")
            )

    frame = _with_unrated_flag(_with_rw_bucket(frame, cols, framework), cols).collect()
    return {
        _SHEET_KEY: SheetPlan(
            spec=spec,
            frame=frame,
            ctx=ReportingContext(),
            negative_cols=frozenset(),
        )
    }


def generate_cr5(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, pl.DataFrame]:
    """Execute CR5 over the SA credit-risk population (keyed like ``cr5_plans``).

    The thin consumer of ``cr5_plans``: it executes each plan under the same
    key, so a cell's reported value and its spec agree. CR5 has no post-execute
    pass, so this is a plain ``execute``. The dispatch router unwraps the
    single-frame dict for the ``Pillar3TemplateBundle.cr5`` field.
    """
    return {
        key: execute(plan.spec, plan.frame, plan.ctx)
        for key, plan in cr5_plans(results, cols, framework, errors).items()
    }


def _with_rw_bucket(results: pl.LazyFrame, cols: set[str], framework: str) -> pl.LazyFrame:
    """Add the CR5 banding column ``cr5_rw_bucket``.

    PS1/26 Annex XX (UKB CR5): rows that fired the Art. 123B currency-
    mismatch multiplier band on their PRE-multiplier risk weight; everything
    else bands on the sealed per-leg risk weight. Frames without the
    snapshot columns (CRR runs — the stage no-ops) band on it directly.
    """
    base = pl.col("reporting_rw" if "reporting_rw" in cols else "risk_weight")
    if RW_PART_COL in cols:
        base = (
            pl.when(pl.col(RW_PART_COL).is_in(("secured", "residual")))
            .then(pl.col("risk_weight"))
            .otherwise(base)
        )
    if {"risk_weight_pre_currency_mismatch", "currency_mismatch_multiplier_applied"} <= cols:
        bucket = (
            pl.when(pl.col("currency_mismatch_multiplier_applied").fill_null(value=False))
            .then(pl.col("risk_weight_pre_currency_mismatch"))
            .otherwise(base)
        )
    else:
        bucket = base
    if framework == "BASEL_3_1":
        bucket = _before_lien_priority(bucket, cols)
    if framework == "BASEL_3_1" and "risk_weight_pre_equity_transitional" in cols:
        bucket = pl.coalesce("risk_weight_pre_equity_transitional", bucket)
    return results.with_columns(bucket.alias(_BUCKET_COL))


def _with_unrated_flag(results: pl.LazyFrame, cols: set[str]) -> pl.LazyFrame:
    """Add the CR5 ``cr5_unrated`` discriminator (col q / ae).

    CRR Art. 444(e) / PS1/26 Annex XX: "of which: unrated" is the exposure
    value for which no nominated-ECAI credit assessment is available — an INPUT
    availability fact keyed on the sealed own-external-rating carrier
    ``external_cqs`` (null = the leg carries no own ECAI assessment). Frames
    without the carrier (synthetic unit frames) fall back to all-unrated,
    preserving the pre-fix column == Total behaviour there — mirrors the C 08
    unrated-corporate discriminator (``reporting/corep/c08.py``).
    """
    unrated = pl.col("external_cqs").is_null() if "external_cqs" in cols else pl.lit(value=True)
    return results.with_columns(unrated.alias(_UNRATED_COL))


def _before_lien_priority(weight: pl.Expr, cols: set[str]) -> pl.Expr:
    """Annex XX p5: disclose G/I whole-loan weights before the external senior charge.

    For 124H(3) the counterparty weight is already reflected in the applied weight:
    replacing its Art. 124I upper bound by the smaller, senior-position bound gives
    the 124H(3) weight without the junior charge. CR4 retains the actual RWEA.
    """
    required = {
        "ltv",
        "has_income_cover",
        "ukb_re_limb",
        "ukb_re_property",
        "reporting_class",
        "prior_charge_ltv",
        "cp_is_natural_person",
        "is_sme",
    }
    if not required <= cols:
        return weight
    charge = (
        pl.coalesce("external_prior_charge_ltv", "prior_charge_ltv")
        if "external_prior_charge_ltv" in cols
        else pl.col("prior_charge_ltv")
    )
    eligible = (
        (charge > 0)
        & weight.is_not_null()
        & pl.col("ltv").is_not_null()
        & (pl.col("ukb_re_limb") == "regulatory")
        & pl.col("reporting_class").is_in(
            ("retail_mortgage", "residential_mortgage", "commercial_mortgage")
        )
    )
    guaranteed = substituted_leg(cols)
    if guaranteed is not None:
        eligible &= ~guaranteed
    ltv = pl.col("ltv")
    income = pl.col("has_income_cover")
    rre = pl.col("ukb_re_property") == "residential"
    cre = pl.col("ukb_re_property") == "commercial"
    corporate = ~pl.col("cp_is_natural_person").eq_missing(True) & ~pl.col("is_sme").eq_missing(
        True
    )
    rre_base = b31_income_property_band_expr(ltv, "b31_residential_income_ltv_bands")
    cre_base = b31_income_property_band_expr(ltv, "b31_commercial_income_ltv_bands")
    return (
        pl.when(eligible & rre & income)
        .then(pl.min_horizontal(weight, rre_base))
        .when(eligible & cre & (income | corporate))
        .then(pl.min_horizontal(weight, cre_base))
        .otherwise(weight)
    )
