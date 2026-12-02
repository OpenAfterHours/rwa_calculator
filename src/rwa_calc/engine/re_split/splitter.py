"""
Real estate loan-splitter for SA exposures collateralised by property.

Pipeline position:
    CRMProcessor -> RealEstateSplitter -> SA Calculator
    (pass-through for IRB / Slotting / Equity rows)

Scope: loan-splitting is a Standardised Approach mechanism (CRR Art. 125/126,
PRA PS1/26 Art. 124F/H all sit in the Credit Risk: Standardised Approach
Part). For IRB and Slotting exposures the regulatory treatment of real estate
collateral is via LGD (Art. 161(5) FIRB supervisory RRE floor / AIRB
own-estimate LGD / Art. 230-231 funded-credit-protection), handled upstream
by the CRM processor. Rows with ``approach != SA/EQUITY`` therefore pass
through this stage untouched even when the classifier flagged them as
``re_split_mode='split'``.

Key responsibilities (SA-bound rows only):
- Physically partitions a flagged exposure into one or two secured rows
  (reclassified to RESIDENTIAL_MORTGAGE / COMMERCIAL_MORTGAGE) plus a
  single residual row that retains the original counterparty exposure
  class so the standard corporate / retail risk weight applies on the
  uncollateralised remainder.
- Allocates EAD per component using the regime-specific
  ``SplitParameters.secured_ltv_cap`` (less prior charges under B3.1 per
  Art. 124F(2)).
- Sizes each leg of a guaranteed parent (the CRM guarantee split runs first)
  against its share of the parent's property value, in proportion to its
  exposure value, so the property is claimed once per exposure, not once per
  leg (P1.492; ``_leg_property_share_expr``).
- Emits a parent-id audit trail so downstream aggregations can reconcile
  the sum of (secured_rre + secured_cre + residual) EADs back to the parent.

Mixed RRE+CRE collateral (per-regime allocation):

- **CRR Art. 124(1) "any part of an exposure" — RRE-first sequential.**
  The lower-RW residential bucket is consumed first up to 80% × RRE value
  (Art. 125), then the CRE bucket on the remainder up to 50% × CRE value
  if rental coverage is met (Art. 126(2)(d)). Rationale: CRR has no
  explicit "mixed RE" paragraph; the "any part" wording lets the bank
  claim each preferential treatment on its respective pledged portion,
  and prioritising RRE minimises capital. Documented design choice.

- **PRA PS1/26 Art. 124(4) — pro-rata by collateral value (mandatory).**
  Compute ``rre_share = rre_v / (rre_v + cre_v)``; allocate
  ``rre_secured = min(EAD × rre_share, 0.55 × rre_v − prior_rre)`` and
  ``cre_secured = min(EAD × cre_share, 0.55 × cre_v − prior_cre)``;
  residual goes to the original counterparty class via Art. 124L. The
  single ``prior_charge_ltv`` input column is currently applied to both
  caps as a v1 simplification — known limitation, can be split into
  ``prior_charge_residential`` / ``prior_charge_commercial`` later.

Decision logic per regime (driven by ``data/tables/re_split_parameters.py``
constants — engine code declares no regulatory scalars):

| Regime / class                  | Secured LTV cap | Secured RW |
|---------------------------------|-----------------|------------|
| CRR Art. 125 (RRE)              | 80% LTV         | 35%        |
| CRR Art. 126 (CRE, rental met)  | 50% LTV         | 50%        |
| B3.1 Art. 124F (RRE)            | 55% × prop val  | 20%        |
| B3.1 Art. 124H(1)-(2) (CRE)     | 55% × prop val  | 60%        |
| B3.1 Art. 124H(3) (CRE other)   | whole-loan      | n/a        |
| B3.1 Art. 124G (RRE dependent)  | whole-loan      | n/a        |
| B3.1 Art. 124I (untyped, dep.)  | whole-loan      | n/a        |

The actual risk weight is *not* set by the splitter — each secured row
is labelled ``RESIDENTIAL_MORTGAGE`` / ``COMMERCIAL_MORTGAGE`` with its
own ``property_type`` / ``ltv`` and the existing
``b31_residential_rw_expr`` / ``b31_commercial_rw_expr`` /
CRR ``_apply_residential_mortgage_rw`` paths in the SA calculator compute
the correct RW from those columns. The residual row keeps its original
``exposure_class`` so the SA calculator's normal corporate / retail path
prices it as an unsecured exposure to the obligor: under CRR that weight
stands (Art. 124(1)); under Basel 3.1 the SA calculator then re-weights the
row at its PS1/26 Art. 124L counterparty weight
(``engine/sa/b31_risk_weight_tables.py::with_b31_re_split_residual_rw``,
P1.496), reading this stage's ``re_split_role`` and
``re_split_property_type``.

Output ``re_split_role`` semantics (consumed by ``CRMAdjustedBundle``
audit and COREP reconciliation):

- ``secured`` — single-component preferential row (pure RRE or pure CRE)
- ``secured_rre`` / ``secured_cre`` — emitted as a pair for mixed exposures
- ``residual`` — uncollateralised remainder at counterparty RW
- ``whole`` — B3.1 Art. 124H(3) non-NP/SME corporate CRE-only path, and the
  B3.1 Art. 124G(1) path for a materially dependent pure-RRE exposure in a
  non-real-estate class (reclassified to RESIDENTIAL_MORTGAGE, keeping its
  ``has_income_cover = True``; P1.262), and the B3.1 Art. 124I path for a
  materially dependent exposure whose property has no ``property_type``
  (reclassified to COMMERCIAL_MORTGAGE, typed "commercial"; review round 9)

Carrier-allocation contract (``carriers.py``):

The splitter runs AFTER the CRM processor, so every per-exposure money
carrier is already on the parent row when a split emits two or three legs.
A carrier this stage does not rewrite is inherited WHOLE by each leg and
double-counts in every downstream sum. Each carrier therefore falls into
exactly one of three classes, enumerated in ``carriers.py``:

- **Allocated pro-rata** by the leg's share of the parent EAD — the
  extensive money amounts (drawn / interest / undrawn / nominal, the EAD
  waterfall snapshots, the provision and non-RE collateral / guarantee
  amounts). Members of a common ratio are allocated together so the ratio
  is invariant under the split.
- **Real-estate collateral value** — attributed to the secured leg(s) only,
  split by component value on a mixed RRE+CRE parent. The residual leg is
  given NO property value: CRR Art. 124(1), first subparagraph, second
  sentence and PRA PS1/26 Art. 124F(1)(b) with Art. 124L(e) each put it at
  the risk weight for an *unsecured* exposure to the counterparty, precisely
  because it is the uncollateralised remainder — so property value on that
  row would contradict its own risk weight.
- **Inherited unchanged** — intensive quantities (rates, ratios, per-unit
  attributes), counterparty / lending-group aggregates carried per row only
  as threshold comparands, and this stage's own decision provenance.

``whole`` and pass-through rows are 1:1 with their parent and are never
rescaled.

References:
- CRR Art. 124(1): "any part of an exposure" framing for partial security.
- CRR Art. 125: Residential mortgage 35% on portion up to 80% LTV.
- CRR Art. 126(2)(d): Commercial real estate 50% — rental income must
  cover >= 1.5x interest costs.
- PRA PS1/26 Art. 124(4): Mixed RE pro-rata split by collateral value.
- PRA PS1/26 Art. 124F: B3.1 RRE loan-splitting (cap 55% less prior charges).
- PRA PS1/26 Art. 124H(1)-(2): B3.1 CRE loan-splitting for natural person / SME.
- PRA PS1/26 Art. 124H(3): B3.1 CRE max(60%, min(cp_rw, Art. 124I)) for other.
- PRA PS1/26 Art. 124L: Counterparty type residual RW table.

Classes:
    RealEstateSplitter: Implements RealEstateSplitterProtocol.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.bundles import CRMAdjustedBundle
from rwa_calc.contracts.edges import (
    RE_SPLIT_EXIT_CCR_EDGE,
    RE_SPLIT_EXIT_EDGE,
    seal,
    sealed_edge_of,
)
from rwa_calc.contracts.errors import (
    ERROR_RE_CRR_RENTAL_COVERAGE_FAILED,
    ERROR_RE_MIXED_PROPERTY_TYPES,
    ERROR_RE_NON_ELIGIBLE_COLLATERAL,
    ERROR_RE_ZERO_EFFECTIVE_CAP,
    CalculationError,
    re_split_warning,
)
from rwa_calc.domain.enums import ApproachType, ExposureClass
from rwa_calc.engine.re_split.carriers import (
    residual_carrier_exprs,
    scale_provision_expr,
    secured_carrier_exprs,
)
from rwa_calc.engine.re_split.charge_terms import preferential_charge_cap
from rwa_calc.engine.re_split.params import (
    SplitParameters,
    re_split_parameters,
)
from rwa_calc.rulebook import RulepackV0

_SA_BOUND_APPROACHES: tuple[str, ...] = (ApproachType.SA.value, ApproachType.EQUITY.value)


@dataclass(frozen=True)
class _ComponentMeta:
    """Per-component naming + class metadata for the secured-row builder."""

    target_class: str
    prop_type: str
    secured_ead_col: str
    component_value_col: str
    ref_suffix_mixed: str
    role_mixed: str


_COMPONENT_META: dict[str, _ComponentMeta] = {
    "rre": _ComponentMeta(
        target_class=ExposureClass.RESIDENTIAL_MORTGAGE.value,
        prop_type="residential",
        secured_ead_col="_re_rre_secured_ead",
        component_value_col="_re_rre_value",
        ref_suffix_mixed="_rre",
        role_mixed="secured_rre",
    ),
    "cre": _ComponentMeta(
        target_class=ExposureClass.COMMERCIAL_MORTGAGE.value,
        prop_type="commercial",
        secured_ead_col="_re_cre_secured_ead",
        component_value_col="_re_cre_value",
        ref_suffix_mixed="_cre",
        role_mixed="secured_cre",
    ),
}


if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


class RealEstateSplitter:
    """Materialise the RE loan-split into two physical rows per exposure.

    Implements ``RealEstateSplitterProtocol`` from
    ``contracts/protocols.py``.
    """

    @cites("CRR Art. 125")
    @cites("CRR Art. 126")
    @cites("PS1/26, paragraph 124F")
    def split(
        self,
        data: CRMAdjustedBundle,
        config: CalculationConfig,
        *,
        pack: ResolvedRulepack | None = None,
    ) -> CRMAdjustedBundle:
        """Apply RE loan-splitting to candidate rows.

        See module docstring for the regime-specific decision matrix.
        """
        # S9g: the RE-split regime gate reads the cited pack Feature; the split
        # parameter VALUES (LTV caps / RW) stay in data/tables/re_split_parameters.py,
        # and re_split_parameters / _split_unified_frame keep their is_basel_3_1 bool
        # plumbing params (Option B). One read feeds both the params lookup and the
        # allocation control flow.
        resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
        is_b31 = resolved_pack.feature("sa_re_split_revised_parameters")
        params = re_split_parameters(is_basel_3_1=is_b31)
        rrep = params["residential"]
        crep = params["commercial"]

        unified, audit, errors = _split_unified_frame(
            data.exposures,
            rrep=rrep,
            crep=crep,
            is_basel_3_1=is_b31,
        )

        # Producer seal (Phase 3): pure plan-level conform + brand — the
        # orchestrator materialises and re-seals at the re_split_exit stage
        # edge. Contract selected by the input frame's brand (CCR runs carry
        # the SA-CCR provenance columns through the split).
        exit_edge = (
            RE_SPLIT_EXIT_CCR_EDGE
            if sealed_edge_of(data.exposures) == "crm_exit_ccr"
            else RE_SPLIT_EXIT_EDGE
        )

        return CRMAdjustedBundle(
            exposures=seal(unified, exit_edge),
            equity_exposures=data.equity_exposures,
            ciu_holdings=data.ciu_holdings,
            collateral_allocation=data.collateral_allocation,
            collateral_link_allocation=data.collateral_link_allocation,
            re_split_audit=audit,
            securitisation_audit=data.securitisation_audit,
            crm_errors=list(data.crm_errors) + errors,
        )


def _split_unified_frame(
    exposures: pl.LazyFrame,
    *,
    rrep: SplitParameters,
    crep: SplitParameters,
    is_basel_3_1: bool,
) -> tuple[pl.LazyFrame, pl.LazyFrame | None, list[CalculationError]]:
    """Partition the unified frame into untouched + split-emitted rows.

    Per-component allocation: each row is annotated with both an RRE-
    secured EAD and a CRE-secured EAD using the regime-specific rule
    (CRR sequential RRE-first; B3.1 pro-rata by collateral value). Rows
    with both components > 0 are emitted as a triple (secured_rre +
    secured_cre + residual); single-component rows preserve the original
    ``secured + residual`` shape with ``re_split_role = "secured"``.

    Returns:
        Tuple of (new_unified_lazyframe, audit_lazyframe_or_none,
        accumulated_calculation_errors).
    """
    schema_names = set(exposures.collect_schema().names())

    # Short-circuit when the classifier did not flag any candidates
    # (older test fixtures, or no property collateral). The post-splitter
    # columns are added as nulls so downstream ensure_columns() is a no-op.
    required = {
        "re_split_mode",
        "re_split_target_class",
        "re_split_property_value",
        "ead_final",
    }
    if required - schema_names:
        return _annotate_unsplit(exposures), None, []

    ead_col = "ead_final"
    annotated = _annotate_with_components(
        exposures,
        rrep=rrep,
        crep=crep,
        is_basel_3_1=is_basel_3_1,
        schema_names=schema_names,
        ead_col=ead_col,
    )

    is_sa_bound = _sa_bound_mask(schema_names)
    mode = pl.col("re_split_mode").fill_null("none")
    is_split_mode = (mode == "split") & is_sa_bound
    is_whole_mode = (mode == "whole") & is_sa_bound
    has_any_secured = (pl.col("_re_rre_secured_ead") > 0.0) | (pl.col("_re_cre_secured_ead") > 0.0)
    is_actual_split = is_split_mode & has_any_secured

    # Pass-through: rows the splitter does not touch.
    pass_through = (
        annotated.filter(~(is_actual_split | is_whole_mode))
        .pipe(_strip_temp_columns)
        .with_columns(
            [
                pl.lit(None).cast(pl.String).alias("split_parent_id"),
                pl.lit(None).cast(pl.String).alias("re_split_role"),
            ]
        )
    )

    # Whole-loan reclassification (B3.1 CRE Art. 124H(3) corporate path, and the
    # Art. 124G(1) / Art. 124I materially dependent paths). ``has_income_cover`` is
    # NOT overridden: an Art. 124G / 124I row keeps its True, an Art. 124H(3) row
    # its False.
    whole_rows = (
        annotated.filter(is_whole_mode)
        .with_columns(
            [
                pl.col("re_split_target_class").alias("exposure_class"),
                _new_ltv_for_whole_expr(ead_col).alias("ltv"),
                pl.col("re_split_property_type").alias("property_type"),
                pl.col("exposure_reference").alias("split_parent_id"),
                pl.lit("whole").alias("re_split_role"),
            ]
        )
        .pipe(_strip_temp_columns)
    )

    # True split: emit one secured row per non-zero component plus a
    # single residual row per parent.
    split_base = annotated.filter(is_actual_split)

    rre_secured_rows = (
        split_base.filter(pl.col("_re_rre_secured_ead") > 0.0)
        .with_columns(
            _secured_columns(
                component="rre",
                ead_col=ead_col,
                schema_names=schema_names,
            )
        )
        .pipe(_strip_temp_columns)
    )
    cre_secured_rows = (
        split_base.filter(pl.col("_re_cre_secured_ead") > 0.0)
        .with_columns(
            _secured_columns(
                component="cre",
                ead_col=ead_col,
                schema_names=schema_names,
            )
        )
        .pipe(_strip_temp_columns)
    )
    residual_rows = split_base.with_columns(
        _residual_columns(ead_col=ead_col, schema_names=schema_names)
    ).pipe(_strip_temp_columns)

    new_unified = pl.concat(
        [pass_through, whole_rows, rre_secured_rows, cre_secured_rows, residual_rows],
        how="diagonal_relaxed",
    )
    audit = _build_audit_frame(
        annotated.filter(is_actual_split | is_whole_mode),
        is_basel_3_1=is_basel_3_1,
        ead_col=ead_col,
    )
    errors = _accumulate_split_errors(annotated, is_basel_3_1=is_basel_3_1)
    return new_unified, audit, errors


def _annotate_with_components(
    exposures: pl.LazyFrame,
    *,
    rrep: SplitParameters,
    crep: SplitParameters,
    is_basel_3_1: bool,
    schema_names: set[str],
    ead_col: str,
) -> pl.LazyFrame:
    """Add the splitter's `_re_*` per-component temp columns to every row.

    Owns the three-step `.with_columns()` chain that materialises:

    - ``_re_rre_value`` / ``_re_cre_value`` — eligible property values
    - ``_re_rre_eligible`` / ``_re_cre_eligible`` — per-regime gates
    - ``_re_rre_secured_ead`` / ``_re_cre_secured_ead`` — allocated EAD per regime
    - ``_re_residual_ead`` — uncollateralised remainder
    - ``_re_is_mixed`` — both components contributed > 0 secured EAD

    Backward-compat: when the classifier hasn't emitted the per-component
    columns (older unit-test fixtures), the value/eligibility expressions
    derive them from the legacy single-target columns.

    A guarantee leg is sized against its SHARE of the property (P1.492). The
    CRM guarantee split runs before this stage and divides a guaranteed parent
    into legs that each inherit the parent's whole property value; see
    :func:`_leg_property_share_expr`. Eligibility still reads the parent's
    value: a leg's share does not change whether the property qualifies.
    """
    ead_safe = pl.col(ead_col).fill_null(0.0)
    parent_rre_v, parent_cre_v = _component_value_exprs(schema_names)
    rre_eligible_expr, cre_eligible_expr = _component_eligibility_exprs(
        schema_names, is_basel_3_1=is_basel_3_1, rre_v_expr=parent_rre_v, cre_v_expr=parent_cre_v
    )
    leg_share = _leg_property_share_expr(schema_names, ead_expr=ead_safe)
    rre_v_expr = parent_rre_v * leg_share
    cre_v_expr = parent_cre_v * leg_share
    prior_charge = (
        pl.col("prior_charge_ltv").fill_null(0.0)
        if "prior_charge_ltv" in schema_names
        else pl.lit(0.0)
    )

    def optional_ratio(name: str, fallback: pl.Expr) -> pl.Expr:
        return pl.coalesce(pl.col(name), fallback) if name in schema_names else fallback

    external_prior = optional_ratio("external_prior_charge_ltv", prior_charge)
    own_prior = optional_ratio("own_prior_charge_ltv", pl.lit(0.0))
    external_equal = optional_ratio("external_pari_passu_ltv", pl.lit(0.0))
    stacked_ltv = optional_ratio("ltv", pl.lit(0.0))
    # PRA PS1/26 Art. 124(4) all-or-nothing gate: mixed-RE rows whose qualifying
    # test failed take the Art. 124J path. The pro-rata EAD split still applies
    # but WITHOUT the 0.55xV preferential cap — the full apportioned share lands
    # on each secured row so no residual remains at the counterparty class.
    force_other_re = (
        pl.col("re_split_force_other_re").fill_null(False)
        if "re_split_force_other_re" in schema_names
        else pl.lit(False)
    )
    # Secured-row qualifying flag: when the Art. 124(4) gate fires, BOTH secured
    # rows become non-qualifying so the SA calculator routes them to Art. 124J;
    # otherwise the parent's existing is_qualifying_re (or null) is preserved.
    parent_qualifying = (
        pl.col("is_qualifying_re")
        if "is_qualifying_re" in schema_names
        else pl.lit(None, dtype=pl.Boolean)
    )
    secured_qualifying_expr = (
        pl.when(force_other_re).then(pl.lit(False)).otherwise(parent_qualifying)
    )
    # CRR (review CL-07): an explicit is_qualifying_re=False attests that the
    # Art. 125 / 126 conditions are not met. Null is "not reported" (P1.292).
    non_qualifying = parent_qualifying.eq_missing(False)
    rre_secured_expr, cre_secured_expr = _allocation_exprs(
        is_basel_3_1=is_basel_3_1,
        rrep=rrep,
        crep=crep,
        ead_expr=ead_safe,
        rre_v_expr=rre_v_expr,
        cre_v_expr=cre_v_expr,
        rre_eligible_expr=rre_eligible_expr,
        cre_eligible_expr=cre_eligible_expr,
        external_prior=external_prior,
        own_prior=own_prior,
        external_equal=external_equal,
        stacked_ltv=stacked_ltv,
        force_other_re=force_other_re,
        non_qualifying=non_qualifying,
    )
    return (
        exposures.with_columns(
            [
                rre_v_expr.alias("_re_rre_value"),
                cre_v_expr.alias("_re_cre_value"),
                rre_eligible_expr.alias("_re_rre_eligible"),
                cre_eligible_expr.alias("_re_cre_eligible"),
                secured_qualifying_expr.alias("_re_secured_qualifying"),
            ]
        )
        .with_columns(
            [
                rre_secured_expr.alias("_re_rre_secured_ead"),
                cre_secured_expr.alias("_re_cre_secured_ead"),
            ]
        )
        .with_columns(
            [
                (
                    ead_safe
                    - pl.col("_re_rre_secured_ead").fill_null(0.0)
                    - pl.col("_re_cre_secured_ead").fill_null(0.0)
                )
                .clip(lower_bound=0.0)
                .alias("_re_residual_ead"),
                (
                    (pl.col("_re_rre_secured_ead") > 0.0) & (pl.col("_re_cre_secured_ead") > 0.0)
                ).alias("_re_is_mixed"),
            ]
        )
    )


def _build_audit_frame(affected: pl.LazyFrame, *, is_basel_3_1: bool, ead_col: str) -> pl.LazyFrame:
    """Select one audit row per affected parent (split or whole-loan).

    Carries the per-component breakdown so COREP reconciliation can
    decompose mixed-collateral splits back to the parent EAD.
    """
    return affected.select(
        [
            pl.col("exposure_reference").alias("split_parent_id"),
            pl.col(ead_col).alias("parent_ead"),
            (
                pl.col("_re_rre_secured_ead").fill_null(0.0)
                + pl.col("_re_cre_secured_ead").fill_null(0.0)
            ).alias("secured_ead"),
            pl.col("_re_rre_secured_ead").alias("rre_secured_ead"),
            pl.col("_re_cre_secured_ead").alias("cre_secured_ead"),
            pl.col("_re_residual_ead").alias("residual_ead"),
            pl.col("_re_rre_value").alias("rre_property_value"),
            pl.col("_re_cre_value").alias("cre_property_value"),
            (pl.col("_re_rre_value") + pl.col("_re_cre_value")).alias("property_value_eligible"),
            pl.col("re_split_target_class").alias("target_class"),
            pl.col("re_split_property_type").alias("property_type"),
            pl.col("re_split_mode").alias("re_split_mode"),
            pl.col("_re_is_mixed").alias("is_mixed"),
            pl.lit("basel_3_1" if is_basel_3_1 else "crr").alias("regime"),
        ]
    )


def _annotate_unsplit(exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Add post-splitter columns (null) when no candidates are present."""
    return exposures.with_columns(
        [
            pl.lit(None).cast(pl.String).alias("split_parent_id"),
            pl.lit(None).cast(pl.String).alias("re_split_role"),
        ]
    )


def _strip_temp_columns(lf: pl.LazyFrame) -> pl.LazyFrame:
    """Drop the splitter's internal temporary columns.

    All temporaries share the ``_re_`` prefix; using a column selector
    avoids the per-call ``collect_schema()`` walk that would otherwise
    hit the lazy plan four times per pipeline run.
    """
    return lf.select(pl.exclude("^_re_.*$"))


def _sa_bound_mask(schema_names: set[str]) -> pl.Expr:
    """SA-only gate: treat IRB / Slotting rows as out of scope for the splitter."""
    if "approach" in schema_names:
        return pl.col("approach").is_in(list(_SA_BOUND_APPROACHES))
    return pl.lit(True)


def _component_value_exprs(schema_names: set[str]) -> tuple[pl.Expr, pl.Expr]:
    """Return (rre_v_expr, cre_v_expr) with backward-compat fallback.

    Prefers the new per-component classifier columns; falls back to
    deriving values from the legacy single-target ``re_split_property_type``
    + ``re_split_property_value`` columns for older test fixtures that
    bypass the classifier.
    """
    if "re_split_residential_value" in schema_names and "re_split_commercial_value" in schema_names:
        return (
            pl.col("re_split_residential_value").fill_null(0.0),
            pl.col("re_split_commercial_value").fill_null(0.0),
        )
    prop_v = pl.col("re_split_property_value").fill_null(0.0)
    prop_t = pl.col("re_split_property_type").fill_null("none")
    return (
        pl.when(prop_t == "residential").then(prop_v).otherwise(pl.lit(0.0)),
        pl.when(prop_t == "commercial").then(prop_v).otherwise(pl.lit(0.0)),
    )


def _component_eligibility_exprs(
    schema_names: set[str],
    *,
    is_basel_3_1: bool,
    rre_v_expr: pl.Expr,
    cre_v_expr: pl.Expr,
) -> tuple[pl.Expr, pl.Expr]:
    """Return (rre_eligible_expr, cre_eligible_expr) with backward-compat fallback."""
    if (
        "re_split_residential_eligible" in schema_names
        and "re_split_commercial_eligible" in schema_names
    ):
        return (
            pl.col("re_split_residential_eligible").fill_null(False),
            pl.col("re_split_commercial_eligible").fill_null(False),
        )
    is_split = pl.col("re_split_mode").fill_null("none") == "split"
    prop_t = pl.col("re_split_property_type").fill_null("none")
    rre_elig = is_split & (prop_t == "residential") & (rre_v_expr > 0.0)
    if is_basel_3_1:
        cre_elig = is_split & (prop_t == "commercial") & (cre_v_expr > 0.0)
    else:
        rental_met = (
            pl.col("re_split_cre_rental_coverage_met").fill_null(False)
            if "re_split_cre_rental_coverage_met" in schema_names
            else pl.lit(False)
        )
        cre_elig = is_split & (prop_t == "commercial") & (cre_v_expr > 0.0) & rental_met
    return rre_elig, cre_elig


@cites("CRR Art. 124")
@cites("PS1/26, paragraph 124F")
def _leg_property_share_expr(schema_names: set[str], *, ead_expr: pl.Expr) -> pl.Expr:
    """A guarantee leg's share of its parent's property value: its share of the parent EAD.

    The CRM guarantee split (``engine/crm/guarantees.py``) runs before this
    stage and divides a guaranteed parent into one leg per guarantor plus a
    ``__REM`` remainder, each carrying ``parent_exposure_reference`` and the
    parent's WHOLE property value. A leg is a slice of the one exposure the
    property secures (CRR / PS1/26 Art. 235(1) divides the exposure, not the
    property), and the caps bind the exposure: CRR Art. 124(1) "The part of an
    exposure that is treated as fully secured by immovable property shall not
    be greater than the pledged amount of the market value", Art. 125(2)(d)
    "the part of the loan to which the 35 % risk weight is assigned does not
    exceed 80 % of the market value"; PS1/26 Art. 124F(1)(a) / 124H(1)(a) "the
    part of the exposure up to 55% of the value of the property". Sized against
    the whole value, every leg claimed the property again (P1.492): a CRR loan
    of 1,000,000 to a 150% obligor on a 625,000 property with one declined
    400,000 guarantee secured 900,000 at 35%, 465,000 against the 925,000 the
    same loan gives with no guarantee; for an obligor weighted below the secured
    part the same over-count RAISED the RWEA above the unprotected figure: a 0%
    central government (CRR 315,000 against 175,000, Basel 3.1 137,500 against
    68,750), and under CRR any obligor below 100% on a property not meeting
    Art. 125, whose Art. 124(1) part is weighted 100% up to the market value (a
    50% corporate: 1,000,000 against 812,500).

    Every allocation branch (:func:`_allocation_exprs`) is positively
    homogeneous in (EAD, property value) — a min of the EAD and a fraction of
    the value, pro-rata shares that are ratios of values, a prior charge that is
    an LTV — so scaling a leg's value by its share of the parent EAD gives it
    EXACTLY that share of the whole loan's secured parts, at the whole loan's
    LTV, and the legs' values sum to the property value. The parent key is
    ``coalesce(parent_exposure_reference, exposure_reference)``; a row that is
    not a leg is its own parent and keeps the whole value (share 1), as does a
    parent with no exposure value. A leg with no exposure value gets none.
    """
    if "parent_exposure_reference" not in schema_names:
        return pl.lit(1.0)
    parent = pl.coalesce(pl.col("parent_exposure_reference"), pl.col("exposure_reference"))
    parent_ead = ead_expr.sum().over(parent)
    return pl.when(parent_ead > 0.0).then(ead_expr / parent_ead).otherwise(pl.lit(1.0))


def _allocation_exprs(
    *,
    is_basel_3_1: bool,
    rrep: SplitParameters,
    crep: SplitParameters,
    ead_expr: pl.Expr,
    rre_v_expr: pl.Expr,
    cre_v_expr: pl.Expr,
    rre_eligible_expr: pl.Expr,
    cre_eligible_expr: pl.Expr,
    external_prior: pl.Expr,
    own_prior: pl.Expr,
    external_equal: pl.Expr,
    stacked_ltv: pl.Expr,
    force_other_re: pl.Expr,
    non_qualifying: pl.Expr,
) -> tuple[pl.Expr, pl.Expr]:
    """Return (rre_secured_ead_expr, cre_secured_ead_expr) per regime.

    - **CRR**: sequential RRE-first (Art. 124(1) "any part of an
      exposure"). RRE consumes up to its 80% LTV cap on the full EAD,
      then CRE picks up the remainder up to its 50% LTV cap (Art. 126
      with rental coverage gate already enforced via cre_eligible).
      An exposure attested as NOT meeting the Art. 125 / 126 conditions
      (``non_qualifying``, review CL-07) is secured up to the property's
      market value instead — Art. 124(1)'s 100% part — and the SA stage
      weights that row at 100% (``engine/sa/crr_real_estate.py``).
    - **B3.1**: pro-rata by collateral value (PRA PS1/26 Art. 124(4)).
      Each component's secured EAD = min(EAD × component_share, cap_pct
      × component_value), where component_share = component_v / (rre_v +
      cre_v) and cap_pct is reduced by ``prior_charge_ltv`` per
      Art. 124F(2) / 124H(2).
    - **B3.1 Art. 124(4) all-or-nothing gate** (``force_other_re``): a
      mixed-RE exposure with any non-qualifying component drops to Art.
      124J. The pro-rata split still applies, but the 0.55×V preferential
      cap is removed — each component takes its FULL apportioned share
      (EAD × component_share) so the residual is zero.
    """
    rrep_cap_pct = float(rrep.secured_ltv_cap)
    crep_cap_pct = float(crep.secured_ltv_cap)

    rrep_eff_cap = (
        preferential_charge_cap(
            rrep_cap_pct, stacked_ltv, external_prior, own_prior, external_equal
        )
        if rrep.uses_prior_charge_reduction
        else pl.lit(rrep_cap_pct)
    )
    crep_eff_cap = (
        preferential_charge_cap(
            crep_cap_pct, stacked_ltv, external_prior, own_prior, external_equal
        )
        if crep.uses_prior_charge_reduction
        else pl.lit(crep_cap_pct)
    )

    rre_cap_eur = rrep_eff_cap * rre_v_expr
    cre_cap_eur = crep_eff_cap * cre_v_expr

    if is_basel_3_1:
        total_v = rre_v_expr + cre_v_expr
        rre_share = pl.when(total_v > 0.0).then(rre_v_expr / total_v).otherwise(pl.lit(0.0))
        cre_share = pl.when(total_v > 0.0).then(cre_v_expr / total_v).otherwise(pl.lit(0.0))
        rre_alloc = ead_expr * rre_share
        cre_alloc = ead_expr * cre_share
        # Art. 124(4) all-or-nothing: full pro-rata share when the gate fires
        # (Art. 124J path, no preferential cap); capped pro-rata otherwise.
        rre_capped = (
            pl.when(force_other_re)
            .then(rre_alloc)
            .otherwise(pl.min_horizontal(rre_alloc, rre_cap_eur))
        )
        cre_capped = (
            pl.when(force_other_re)
            .then(cre_alloc)
            .otherwise(pl.min_horizontal(cre_alloc, cre_cap_eur))
        )
        rre_secured = pl.when(rre_eligible_expr).then(rre_capped).otherwise(pl.lit(0.0))
        cre_secured = pl.when(cre_eligible_expr).then(cre_capped).otherwise(pl.lit(0.0))
    else:
        # CRR Art. 124(1): no preferential cap without the Art. 125/126 conditions.
        rre_cap_eur = _crr_art_124_1_cap(rre_cap_eur, rrep, rre_v_expr, non_qualifying)
        cre_cap_eur = _crr_art_124_1_cap(cre_cap_eur, crep, cre_v_expr, non_qualifying)
        # CRR sequential RRE-first: RRE first against full EAD, CRE on the remainder.
        rre_secured = (
            pl.when(rre_eligible_expr)
            .then(pl.min_horizontal(ead_expr, rre_cap_eur))
            .otherwise(pl.lit(0.0))
        )
        cre_remaining = pl.max_horizontal(pl.lit(0.0), ead_expr - rre_secured)
        cre_secured = (
            pl.when(cre_eligible_expr)
            .then(pl.min_horizontal(cre_remaining, cre_cap_eur))
            .otherwise(pl.lit(0.0))
        )

    return rre_secured, cre_secured


def _crr_art_124_1_cap(
    preferential_cap_eur: pl.Expr,
    params: SplitParameters,
    component_value: pl.Expr,
    non_qualifying: pl.Expr,
) -> pl.Expr:
    """CRR secured cap: the market value where the Art. 125 / 126 conditions fail.

    CRR Art. 124(1): "The part of an exposure that is treated as fully secured
    by immovable property shall not be greater than the pledged amount of the
    market value". That part takes 100% when the conditions are not met, so the
    80% / 50% preferential limits no longer bound it.
    """
    if params.non_qualifying_secured_ltv_cap is None:
        return preferential_cap_eur
    return (
        pl.when(non_qualifying)
        .then(params.non_qualifying_secured_ltv_cap * component_value)
        .otherwise(preferential_cap_eur)
    )


def _secured_columns(
    *,
    component: str,
    ead_col: str,
    schema_names: set[str],
) -> list[pl.Expr]:
    """Build the with_columns expression list for one secured child row.

    Mixed splits emit ``secured_rre`` + ``secured_cre`` so audit
    consumers can identify mixed-collateral lineage; single-component
    splits keep the legacy ``secured`` role for backward compat.

    The overrides below are the splitter's own decision output; the
    extensive money carriers and the real-estate collateral values are
    allocated by ``carriers.secured_carrier_exprs`` (see the module
    docstring's carrier-allocation contract). The two lists are disjoint.
    """
    meta = _COMPONENT_META[component]
    other = _COMPONENT_META["cre" if component == "rre" else "rre"]
    overrides = [
        pl.lit(meta.target_class).alias("exposure_class"),
        pl.col(meta.secured_ead_col).alias(ead_col),
        pl.col(meta.component_value_col).alias("property_collateral_value"),
        _new_ltv_for_component_expr(component).alias("ltv"),
        pl.lit(meta.prop_type).alias("property_type"),
        # PRA PS1/26 Art. 124(4) all-or-nothing gate: when the mixed-RE
        # qualifying test fails, this secured row is forced non-qualifying
        # (materialised upstream as ``_re_secured_qualifying``) so the SA
        # calculator routes it through Art. 124J (Other RE) instead of the
        # preferential Art. 124F / 124H tables.
        pl.col("_re_secured_qualifying").alias("is_qualifying_re"),
        # Not materially dependent on the property's cash flows: split
        # candidates exclude income-producing rows (re_split/flagging.py), so
        # every secured row takes the preferential path — CRR Art. 126(2)(b)
        # (review RE-17: CRR CRE rows used to be set True, the inverted gate's
        # key to 50%), PS1/26 Art. 124F / 124H rather than 124G / 124I.
        pl.lit(False).alias("has_income_cover"),
        scale_provision_expr(numerator=meta.secured_ead_col, parent_ead_col=ead_col).alias(
            "provision_allocated"
        ),
        pl.col("exposure_reference").alias("split_parent_id"),
        pl.when(pl.col("_re_is_mixed"))
        .then(pl.col("exposure_reference") + pl.lit(meta.ref_suffix_mixed))
        .otherwise(pl.col("exposure_reference") + pl.lit("_sec"))
        .alias("exposure_reference"),
        pl.when(pl.col("_re_is_mixed"))
        .then(pl.lit(meta.role_mixed))
        .otherwise(pl.lit("secured"))
        .alias("re_split_role"),
    ]
    return overrides + secured_carrier_exprs(
        schema_names=schema_names,
        parent_ead_col=ead_col,
        secured_ead_col=meta.secured_ead_col,
        component_value_col=meta.component_value_col,
        other_component_value_col=other.component_value_col,
        is_residential_component=meta.prop_type == "residential",
    )


def _residual_columns(*, ead_col: str, schema_names: set[str]) -> list[pl.Expr]:
    """Build the with_columns list for a residual row.

    The residual carries the uncollateralised EAD and keeps the original
    counterparty exposure class so the SA calculator's standard corporate
    / retail RW path applies (CRR Art. 124(1), first subparagraph, second
    sentence / PS1/26 Art. 124F(1)(b) with Art. 124L).
    Zero-EAD residuals are still emitted so per-parent reconciliation
    (sum_child_ead == parent_ead) holds.

    ``carriers.residual_carrier_exprs`` supplies the pro-rata share of every
    extensive carrier and nulls the remaining real-estate collateral values;
    ``residential_collateral_value`` stays in the list below because it is
    nulled unconditionally (an older fixture that lacks the column still
    receives it as a typed null).
    """
    overrides = [
        pl.col("_re_residual_ead").alias(ead_col),
        pl.lit(None).cast(pl.Float64).alias("property_collateral_value"),
        pl.lit(None).cast(pl.Float64).alias("residential_collateral_value"),
        pl.lit(None).cast(pl.Float64).alias("ltv"),
        pl.lit(None).cast(pl.String).alias("property_type"),
        pl.lit(False).alias("has_income_cover"),
        scale_provision_expr(numerator="_re_residual_ead", parent_ead_col=ead_col).alias(
            "provision_allocated"
        ),
        pl.col("exposure_reference").alias("split_parent_id"),
        (pl.col("exposure_reference") + pl.lit("_res")).alias("exposure_reference"),
        pl.lit("residual").alias("re_split_role"),
    ]
    return overrides + residual_carrier_exprs(
        schema_names=schema_names,
        parent_ead_col=ead_col,
        residual_ead_col="_re_residual_ead",
    )


def _new_ltv_for_whole_expr(ead_col: str) -> pl.Expr:
    """LTV for whole-mode rows: the row's own Art. 124C LTV, else EAD / value.

    Whole mode serves dependent residential security (Art. 124G(1)), general
    commercial security for an obligor that is not a natural person or SME
    (Art. 124H(3)) and materially dependent rows whose property has no
    ``property_type`` (Art. 124I); each has exactly one non-zero component value,
    so the property value is their sum (``re_split_property_value``). The row is
    1:1 with its parent, so the LTV the
    hierarchy supplied (the firm's ``property_ltv``, or the one derived from
    the loan and the property value) still describes it — and only that one
    carries PS1/26 Art. 124C(3): "The amount of the loan which is used for the
    calculation of the LTV shall include all other loans secured with charges
    ranking in priority ahead of or pari passu with the charge that the
    exposure is secured by", and the full undrawn commitment of Art. 124C(2).
    Review CL-10: overwriting it with EAD / value dropped both, so a loan of
    70 behind a prior charge of 20 on a property of 100 was banded at 0.7
    rather than 0.9. EAD / value is the fallback where no LTV exists.
    """
    prop = pl.col("re_split_property_value")
    ead_over_value = (
        pl.when(prop > 0.0)
        .then(pl.col(ead_col).fill_null(0.0) / prop)
        .otherwise(pl.lit(None, dtype=pl.Float64))
    )
    return pl.coalesce(pl.col("ltv"), ead_over_value)


def _new_ltv_for_component_expr(component: str) -> pl.Expr:
    """LTV for a secured component row: secured_ead / component_property_value.

    Capped at the regulatory secured-LTV cap by construction
    (secured_ead = min(allocation, cap_pct × component_value)).
    """
    meta = _COMPONENT_META[component]
    prop = pl.col(meta.component_value_col)
    secured = pl.col(meta.secured_ead_col)
    return pl.when(prop > 0.0).then(secured / prop).otherwise(pl.lit(None, dtype=pl.Float64))


def _accumulate_split_errors(
    annotated: pl.LazyFrame,
    *,
    is_basel_3_1: bool,
) -> list[CalculationError]:
    """Collect informational warnings for diagnostically interesting rows.

    Buckets:

    - ``RE002``: row has re_split_mode='split' and exposure value, but every
      eligible component yielded zero secured EAD (property value zero after
      eligibility filtering, or B3.1 prior charges consumed the full
      55% cap). A row with no exposure value has nothing to secure, so it is
      not counted — the empty ``__REM`` leg a guarantee covering the whole
      exposure leaves is the common case (P1.492).
    - ``RE003``: mixed RRE+CRE exposure split per regime — informational
      count of how many exposures were apportioned across both classes.
    - ``RE004``: row had commercial property collateral but failed CRR
      Art. 126 rental coverage and was left in its original class.

    The diagnostics roll up to per-cause counts so the user sees one
    summary message per cause rather than an error per exposure.
    """
    counts = _collect_diagnostic_counts(annotated)
    candidates = (
        _warning_re002(counts["re002"], is_basel_3_1=is_basel_3_1),
        _warning_re003(counts["re003"], is_basel_3_1=is_basel_3_1),
        _warning_re004(counts["re004"]) if not is_basel_3_1 else None,
    )
    return [w for w in candidates if w is not None]


def _collect_diagnostic_counts(annotated: pl.LazyFrame) -> dict[str, int]:
    """Single-pass collect of the RE002 / RE003 / RE004 row counts."""
    schema_names = set(annotated.collect_schema().names())
    is_sa_bound = _sa_bound_mask(schema_names)
    is_split_mode = (pl.col("re_split_mode") == "split") & is_sa_bound
    has_any_secured = (pl.col("_re_rre_secured_ead") > 0.0) | (pl.col("_re_cre_secured_ead") > 0.0)
    # With nothing secured the residual is the whole (null-safe) exposure value.
    has_exposure = pl.col("_re_residual_ead") > 0.0
    # CRR-only: rows with commercial property collateral whose split was
    # blocked because Art. 126(2)(d) rental coverage failed (re_split_mode
    # is null but the classifier left target_class for diagnostics).
    cre_rental_failed_predicate = (
        (pl.col("re_split_target_class") == ExposureClass.COMMERCIAL_MORTGAGE.value)
        & (pl.col("re_split_mode").is_null())
        & (pl.col("re_split_property_value").fill_null(0.0) > 0.0)
        & is_sa_bound
    )
    df = (
        annotated.with_columns(
            [
                (is_split_mode & ~has_any_secured & has_exposure).alias("_re002"),
                (is_split_mode & pl.col("_re_is_mixed")).alias("_re003"),
                cre_rental_failed_predicate.alias("_re004"),
            ]
        )
        .select(
            [
                pl.col("_re002").sum().alias("re002"),
                pl.col("_re003").sum().alias("re003"),
                pl.col("_re004").sum().alias("re004"),
            ]
        )
        .collect()
    )
    if df.height == 0:
        return {"re002": 0, "re003": 0, "re004": 0}
    row = df.row(0, named=True)
    return {key: int(row[key] or 0) for key in ("re002", "re003", "re004")}


def _warning_re002(count: int, *, is_basel_3_1: bool) -> CalculationError | None:
    """Zero effective secured cap on a flagged split row."""
    if count <= 0:
        return None
    return re_split_warning(
        code=ERROR_RE_ZERO_EFFECTIVE_CAP,
        message=(
            f"{count} exposure(s) flagged for the RE loan-split had "
            "zero effective secured cap (after prior-charge reduction "
            "or with zero eligible property value); rows left in their "
            "original exposure class."
        ),
        regulatory_reference="PRA PS1/26 Art. 124F(2)" if is_basel_3_1 else "CRR Art. 125",
    )


def _warning_re003(count: int, *, is_basel_3_1: bool) -> CalculationError | None:
    """Mixed RRE+CRE exposure apportioned across both classes."""
    if count <= 0:
        return None
    allocation_rule = (
        "pro-rata by collateral value (PRA PS1/26 Art. 124(4))"
        if is_basel_3_1
        else "RRE-first sequential (CRR Art. 124(1) 'any part of an exposure')"
    )
    return re_split_warning(
        code=ERROR_RE_MIXED_PROPERTY_TYPES,
        message=(
            f"{count} exposure(s) carried both residential and "
            f"commercial real-estate collateral; allocated using "
            f"{allocation_rule} and emitted as paired "
            "secured_rre + secured_cre + residual rows."
        ),
        regulatory_reference="PRA PS1/26 Art. 124(4)" if is_basel_3_1 else "CRR Art. 124(1)",
    )


def _warning_re004(count: int) -> CalculationError | None:
    """CRR-only: CRE collateral failed Art. 126(2)(d) rental coverage."""
    if count <= 0:
        return None
    return re_split_warning(
        code=ERROR_RE_CRR_RENTAL_COVERAGE_FAILED,
        message=(
            f"{count} commercial real estate exposure(s) had "
            "qualifying property collateral but failed the CRR "
            "Art. 126(2)(d) rental coverage test (>= 1.5x interest "
            "costs); rows left at counterparty risk weight."
        ),
        regulatory_reference="CRR Art. 126(2)(d)",
    )


# RE001 (non-eligible RE) is emitted earlier in the pipeline by the CRM
# eligibility check; the import is preserved so all RE_* codes stay
# discoverable from one module.
_ = ERROR_RE_NON_ELIGIBLE_COLLATERAL
