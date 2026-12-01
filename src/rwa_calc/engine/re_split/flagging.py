"""
Real-estate loan-split candidate flagging (the splitter's decision brain).

Pipeline position:
    HierarchyResolver -> ExposureClassifier (engine/classify) -> CRMProcessor
    Sub-module of the re_split stage package (co-located in Slice 4);
    invoked by ``engine/classify/classifier.py`` after subtype
    classification. The ``re_split_*`` candidate columns it emits are
    consumed only by the downstream ``RealEstateSplitter`` stage
    (``splitter`` in this package).

Key responsibilities:
- Flag SA-bound exposures eligible for the RE loan-split
  (``flag_property_reclassification_candidates``) — 10 ``re_split_*``
  candidate columns; no row duplication (physical splitting happens in the
  splitter, after CRM has run).
- Property-value primitives, candidate gates, per-component eligibility,
  legacy single-target outputs, and per-component values (the 5
  ``_re_split_*`` expression-block helpers).

References:
- CRR Art. 125 / Art. 126: RRE / CRE preferential treatment (split candidacy)
- CRR Art. 124(1): "any part of an exposure" wording (mixed collateral)
- PS1/26, paragraph 124.4: mixed-RE per-component eligibility gate
- PRA PS1/26 Art. 124F / Art. 124H / Art. 124I / Art. 124J: B3.1 RE tables
- PRA PS1/26 Art. 124G(1) / Art. 124I(1)-(2): whole-loan routes for a
  materially dependent exposure (P1.262)
- PRA PS1/26 Art. 124(3) / Art. 124K: ADC exclusion from the split
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.domain.enums import ExposureClass
from rwa_calc.engine.hierarchy.re_income_flag import untyped_commercial_security_expr
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


# Target exposure-class labels used by the RE loan-splitter. Sourced from
# ``ExposureClass`` so the lowercase enum convention (e.g. ``"retail_mortgage"``)
# extends consistently to the loan-splitter outputs. The SA calculator's RE
# branch in ``engine/sa/namespace.py`` uppercases ``exposure_class`` before
# substring-matching, so either case routes correctly.
_SECURED_TARGET_RESIDENTIAL = ExposureClass.RESIDENTIAL_MORTGAGE.value
_SECURED_TARGET_COMMERCIAL = ExposureClass.COMMERCIAL_MORTGAGE.value


# =========================================================================
# Real estate loan-split candidate flagging
# =========================================================================


def flag_property_reclassification_candidates(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    schema_names: set[str],
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """
    Flag SA-bound exposures eligible for the RE loan-split.

    Adds the candidate columns consumed by the downstream
    ``RealEstateSplitter`` stage (re_split_target_class,
    re_split_mode, re_split_property_value, re_split_property_type,
    re_split_cre_rental_coverage_met). Does NOT duplicate rows —
    physical splitting happens in the splitter, after CRM has run.

    Decision logic per regime:

    - **CRR Art. 125 (RRE):** any non-mortgage SA exposure with
      residential property collateral becomes a split candidate.
      Secured cap = 80% LTV, secured RW = 35%.
    - **CRR Art. 126 (CRE):** commercial property collateral is a
      candidate only when the rental-income coverage test
      (>= 1.5x interest costs) is met. The flag
      re_split_cre_rental_coverage_met carries the test outcome;
      the splitter emits ``RE004`` when False.
    - **B3.1 Art. 124F (RRE):** loan-split with cap = 55% × property
      value (less prior charges per Art. 124F(2)), secured RW = 20%.
    - **B3.1 Art. 124H(1)-(2) (CRE NP/SME):** loan-split with cap
      55%, secured RW = 60%.
    - **B3.1 Art. 124H(3) (CRE other):** ``re_split_mode = "whole"``
      — single ``COMMERCIAL_MORTGAGE`` row so the existing
      ``b31_commercial_rw_expr`` Art. 124H(3) branch
      (max(60%, min(cp_rw, Art. 124I RW))) handles it.
    - **B3.1 Art. 124G (RRE materially dependent):** ``re_split_mode =
      "whole"`` — a pure-residential row whose ``has_income_cover`` is True
      becomes a single ``RESIDENTIAL_MORTGAGE`` row, so
      ``b31_residential_rw_expr`` weights "the entirety" of it by Table 6B
      (Art. 124G(1)) whatever its counterparty class: Art. 124(1) puts no
      counterparty limit on the real-estate weights (P1.262). Before, such a
      row was excluded from the split and stayed at its corporate weight.
      CRR has no such table, so the route is off there
      (``sa_re_split_income_rre_whole_loan_path_applies``).
    - **B3.1 Art. 124I (dependent, property of unknown type):** ``re_split_mode
      = "whole"`` — a row whose security is pure commercial by value only (a
      ``real_estate`` row with no ``property_type``,
      ``untyped_commercial_security_expr``) and whose ``has_income_cover`` is
      True becomes a single ``COMMERCIAL_MORTGAGE`` row typed "commercial", so
      ``b31_commercial_rw_expr`` gives "the entirety" of it the Art. 124I weight
      — the engine's commercial reading of an untyped property, as for the
      not-dependent split. Before, no weight saw the commercial type and the row
      stayed at its counterparty weight (a CQS 1 corporate's 20%; P1.262 review
      round 9). A property a ``property_type`` names commercial already reaches
      Art. 124I through ``sa/re_class.is_commercial_re_class`` and is not routed;
      nor is one typed anything else ("adc": not regulatory real estate, PS1/26
      Art. 124A(1) — review round 10), which keeps its counterparty weight as
      before P1.262. The type must reach the row: the hierarchy reads no property
      attribute through a ``contingent`` pledge, so a typed property pledged to a
      contingent arrives with a null type and is routed as untyped (P1.527).
      Off under CRR (``sa_re_split_income_untyped_cre_whole_loan_path_applies``).

    **Mixed RRE+CRE collateral (PRA PS1/26 Art. 124(4) and CRR Art.
    124(1) "any part" wording):** when an exposure carries both
    residential and commercial property collateral, the per-component
    columns ``re_split_residential_value`` /
    ``re_split_commercial_value`` and the per-component eligibility
    flags ``re_split_residential_eligible`` /
    ``re_split_commercial_eligible`` are emitted so the splitter can
    materialise a secured row per property type plus a single residual.
    The legacy ``re_split_target_class`` /
    ``re_split_property_type`` / ``re_split_property_value`` columns
    are kept populated for audit and warning consumers — for mixed
    rows ``re_split_property_type = "mixed"`` and
    ``re_split_property_value = rre_v + cre_v``.

    Exclusions (higher-priority Art. 112 classes must not be
    downgraded): defaulted, securitisation, covered bond, equity,
    CIU, subordinated, high-risk, and exposures already classified
    as RESIDENTIAL_MORTGAGE / RETAIL_MORTGAGE / COMMERCIAL_MORTGAGE.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    primitives = _re_split_property_primitives(schema_names)
    gates = _re_split_candidate_gates(primitives, pack=resolved_pack)
    eligibility = _re_split_per_component_eligibility(primitives, gates, config, pack=resolved_pack)
    legacy_outputs = _re_split_legacy_outputs(
        primitives, gates, eligibility, config, pack=resolved_pack
    )
    per_component_values = _re_split_per_component_values(primitives, gates, eligibility)

    return exposures.with_columns(
        [
            legacy_outputs["re_split_target_class"].alias("re_split_target_class"),
            legacy_outputs["re_split_mode"].alias("re_split_mode"),
            legacy_outputs["re_split_property_type"].alias("re_split_property_type"),
            legacy_outputs["re_split_property_value"].alias("re_split_property_value"),
            per_component_values["re_split_residential_value"].alias("re_split_residential_value"),
            per_component_values["re_split_commercial_value"].alias("re_split_commercial_value"),
            eligibility["rre_eligible"].alias("re_split_residential_eligible"),
            eligibility["cre_eligible"].alias("re_split_commercial_eligible"),
            primitives["cre_rental_coverage_met"].alias("re_split_cre_rental_coverage_met"),
            eligibility["force_other_re"].alias("re_split_force_other_re"),
        ]
    )


def _re_split_property_primitives(schema_names: set[str]) -> dict[str, pl.Expr]:
    """Build the property-value primitives consumed by every later block.

    Returns expressions for residential / commercial / total property
    value, the corresponding ``has_*`` predicates, residential-dominance,
    and the CRR CRE rental-coverage test (≥ 1.5× interest costs;
    conservative default of False when ``rental_to_interest_ratio`` is
    absent).
    """
    # Loan-split component values use the UNCAPPED RE collateral values
    # (PRA PS1/26 Art. 124(4) pro-rata is by raw collateral value, and the
    # 0.55xV cap is on raw property value). Both are hierarchy_exit
    # contract columns — always present, null = no RE collateral.
    residential_value = pl.col("residential_collateral_value_uncapped").fill_null(0.0)
    commercial_value = pl.col("commercial_collateral_value_uncapped").fill_null(0.0)
    property_value = residential_value + commercial_value

    # KEEP (presence guard on a non-contract column): the CRR Art. 126
    # rental-coverage input is not declared on hierarchy_exit, so a sealed
    # frame never carries it and the conservative False branch applies.
    if "rental_to_interest_ratio" in schema_names:
        cre_rental_coverage_met = pl.col("rental_to_interest_ratio").fill_null(0.0) >= 1.5
    else:
        cre_rental_coverage_met = pl.lit(False)

    # PRA PS1/26 Art. 124(4): per-beneficiary flag (set by the hierarchy
    # resolver) marking that at least one RE collateral component fails
    # Art. 124A. Drives the all-or-nothing gate for mixed-RE exposures.
    re_collateral_non_qualifying = pl.col("re_collateral_non_qualifying").fill_null(False)

    return {
        "residential_value": residential_value,
        "property_value": property_value,
        "commercial_value": commercial_value,
        "has_property": property_value > 0.0,
        "has_rre": residential_value > 0.0,
        "has_cre": commercial_value > 0.0,
        "is_residential_dominant": residential_value >= commercial_value,
        "cre_rental_coverage_met": cre_rental_coverage_met,
        "re_collateral_non_qualifying": re_collateral_non_qualifying,
    }


def _re_split_candidate_gates(
    primitives: dict[str, pl.Expr],
    *,
    pack: ResolvedRulepack,
) -> dict[str, pl.Expr]:
    """Build the row-level eligibility predicates that gate the split.

    - ``is_candidate``: row may be considered for splitting (eligible class,
      has property collateral, not income-producing).
    - ``is_npsme``: counterparty is natural-person OR SME — drives the
      B3.1 Art. 124H(3) whole-loan path for pure-CRE non-NP/SME corporates.
    - ``is_income_rre_whole``: B3.1 Art. 124G(1) — an eligible-class row
      with pure residential security that is materially dependent; it is
      never a split candidate (they exclude income rows) and is reclassified
      whole to ``RESIDENTIAL_MORTGAGE`` instead. Always False under CRR.
    - ``is_income_untyped_cre_whole``: B3.1 Art. 124I(1)/(2) — the same for
      pure commercial security whose ``property_type`` is null, reclassified
      whole to ``COMMERCIAL_MORTGAGE``. Always False under CRR.

    Already-classified RE rows are excluded because they're handled by the
    existing whole-loan path (CRR ``_apply_residential_mortgage_rw`` /
    B3.1 ``b31_residential_rw_expr``). Higher-priority Art. 112 classes
    (defaulted, CIU, equity, covered bond, high-risk) are also excluded — they
    must never be downgraded. ADC-flagged rows (PRA PS1/26 Art. 124(3)) are
    also excluded so the 150% Art. 124K(1) ADC RW applies to the whole
    exposure rather than a loan-split residential / corporate residual.
    """
    existing_re_classes = [
        _SECURED_TARGET_RESIDENTIAL,
        _SECURED_TARGET_COMMERCIAL,
        ExposureClass.RETAIL_MORTGAGE.value,
    ]
    excluded_classes = existing_re_classes + [
        ExposureClass.DEFAULTED.value,
        # Art. 112(1)(o). CIU outranks real estate in both rankings (PS1/26
        # Table A2 row (2) vs row (7); COREP Annex II ¶62 rank 5 vs rank 6).
        ExposureClass.CIU.value,
        ExposureClass.EQUITY.value,
        ExposureClass.COVERED_BOND.value,
        ExposureClass.HIGH_RISK.value,
    ]
    is_eligible_class = ~pl.col("exposure_class").is_in(excluded_classes) & ~pl.col("is_defaulted")

    # Income-producing RE goes through the existing whole-loan path
    # (Art. 124G / Art. 124I bands), not the split mechanism.
    is_income_producing = pl.col("has_income_cover").fill_null(False)

    # PRA PS1/26 Art. 124(3) / Art. 124K: ADC exposures route to the 150%
    # ADC path on the whole exposure — they must not be loan-split.
    is_adc = pl.col("is_adc").fill_null(False)

    is_candidate = is_eligible_class & primitives["has_property"] & ~is_income_producing & ~is_adc

    # PS1/26 Art. 124G(1): "the entirety of" a materially dependent residential
    # exposure takes Table 6B. Pure residential security only — a mixed
    # dependent exposure keeps its pre-P1.262 treatment (Art. 124(4) residual).
    is_income_rre_whole = (
        is_eligible_class
        & primitives["has_rre"]
        & ~primitives["has_cre"]
        & is_income_producing
        & ~is_adc
        if pack.feature("sa_re_split_income_rre_whole_loan_path_applies")
        else pl.lit(False)
    )

    # PS1/26 Art. 124I(1)/(2): "the entirety of" a materially dependent commercial
    # exposure. Only for security whose ``property_type`` is null (review round 9):
    # the weights see a named commercial property through its type already, and a
    # property typed "adc" is not regulatory real estate (round 10).
    is_income_untyped_cre_whole = (
        is_eligible_class & untyped_commercial_security_expr() & is_income_producing & ~is_adc
        if pack.feature("sa_re_split_income_untyped_cre_whole_loan_path_applies")
        else pl.lit(False)
    )

    is_natural_person = pl.col("cp_is_natural_person").fill_null(False)
    is_sme_flag = pl.col("is_sme").fill_null(False)

    return {
        "is_candidate": is_candidate,
        "is_npsme": is_natural_person | is_sme_flag,
        "is_income_rre_whole": is_income_rre_whole,
        "is_income_untyped_cre_whole": is_income_untyped_cre_whole,
    }


@cites("PS1/26, paragraph 124.4")
def _re_split_per_component_eligibility(
    primitives: dict[str, pl.Expr],
    gates: dict[str, pl.Expr],
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> dict[str, pl.Expr]:
    """Build per-component eligibility flags for the RE loan splitter.

    Implements the PRA PS1/26 Art. 124(4) mixed-RE rule (and CRR Art.
    124(1) "any part of an exposure" wording): each property component
    is evaluated against its own regime gate. Under CRR, CRE additionally
    requires the rental-coverage test. ``is_mixed`` flags rows where
    both components are eligible — the splitter materialises one secured
    row per eligible component plus a single residual.

    Art. 124(4) all-or-nothing qualifying gate (Basel 3.1 only): the
    preferential Art. 124F-124I tables apply to a mixed-RE exposure only
    when BOTH components separately qualify under Art. 124A. If either
    component fails (``re_collateral_non_qualifying``), ``force_other_re``
    fires and the splitter routes BOTH secured rows through Art. 124J
    (Other RE) — no partial preference. CRR has no Art. 124(4) limb, so
    the gate is suppressed on the CRR path.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    rre_eligible = gates["is_candidate"] & primitives["has_rre"]
    if resolved_pack.feature("sa_re_split_cre_rental_coverage_required"):
        # CRR Art. 126(2)(d): CRE eligibility additionally requires the
        # rental-coverage test (>= 1.5x interest).
        cre_eligible = (
            gates["is_candidate"] & primitives["has_cre"] & primitives["cre_rental_coverage_met"]
        )
    else:
        # PS1/26 Art. 124H: Basel 3.1 removes the CRE rental-coverage requirement.
        cre_eligible = gates["is_candidate"] & primitives["has_cre"]
    is_mixed = rre_eligible & cre_eligible
    # PS1/26 Art. 124(4) all-or-nothing mixed-RE gate — no CRR equivalent.
    force_other_re = (
        (rre_eligible | cre_eligible) & primitives["re_collateral_non_qualifying"]
        if resolved_pack.feature("sa_re_split_art_124_4_all_or_nothing")
        else pl.lit(False)
    )
    return {
        "rre_eligible": rre_eligible,
        "cre_eligible": cre_eligible,
        "is_mixed": is_mixed,
        "force_other_re": force_other_re,
    }


def _re_split_legacy_outputs(
    primitives: dict[str, pl.Expr],
    gates: dict[str, pl.Expr],
    eligibility: dict[str, pl.Expr],
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> dict[str, pl.Expr]:
    """Build the legacy single-target output expressions.

    These columns predate the per-component split and are kept populated
    for audit and warning consumers. For mixed rows
    ``re_split_property_type = "mixed"`` and
    ``re_split_property_value = rre_v + cre_v``.

    ``re_split_mode`` is regime-gated:
    - **B3.1**: ``"whole"`` for the Art. 124H(3) pure-CRE non-NP/SME
      corporate path (existing behaviour preserved) and for the Art. 124G(1)
      materially dependent pure-RRE path (``is_income_rre_whole``, which
      targets ``RESIDENTIAL_MORTGAGE``); ``"split"`` for NP/SME or any
      RRE-eligible row.
    - **CRR**: ``"split"`` whenever any component is eligible (Art. 125
      RRE / Art. 126 CRE).
    """
    is_candidate = gates["is_candidate"]
    income_rre_whole = gates["is_income_rre_whole"]
    income_cre_whole = gates["is_income_untyped_cre_whole"]
    is_mixed = eligibility["is_mixed"]
    is_residential_dominant = primitives["is_residential_dominant"]
    rre_eligible = eligibility["rre_eligible"]
    cre_eligible = eligibility["cre_eligible"]

    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    if resolved_pack.feature("sa_re_split_whole_loan_path_applies"):
        cre_only_whole = (~rre_eligible) & cre_eligible & (~gates["is_npsme"])
        # Art. 124G(1) / 124I: a materially dependent row is weighted whole
        # (``is_income_rre_whole`` / ``is_income_untyped_cre_whole``, resolved below
        # ahead of this ladder), whatever its obligor's original class.
        mode_expr = (
            pl.when(~is_candidate)
            .then(pl.lit(None, dtype=pl.String))
            .when(cre_only_whole)
            .then(pl.lit("whole"))  # B3.1 CRE Art. 124H(3) pure-CRE non-NP/SME
            .when(rre_eligible | cre_eligible)
            .then(pl.lit("split"))
            .otherwise(pl.lit(None, dtype=pl.String))
        )
    else:
        mode_expr = (
            pl.when(~is_candidate)
            .then(pl.lit(None, dtype=pl.String))
            .when(rre_eligible | cre_eligible)
            .then(pl.lit("split"))  # CRR Art. 125 / Art. 126 (per-component)
            .otherwise(pl.lit(None, dtype=pl.String))
        )

    # B3.1 Art. 124G(1) dependent pure-RRE and Art. 124I dependent untyped CRE:
    # never candidates, so they are resolved ahead of the candidate ladder (False
    # throughout under CRR).
    mode_expr = (
        pl.when(income_rre_whole | income_cre_whole).then(pl.lit("whole")).otherwise(mode_expr)
    )

    target_class_expr = (
        pl.when(income_rre_whole)
        .then(pl.lit(_SECURED_TARGET_RESIDENTIAL))
        .when(income_cre_whole)
        .then(pl.lit(_SECURED_TARGET_COMMERCIAL))
        .when(~is_candidate)
        .then(pl.lit(None, dtype=pl.String))
        .when(is_mixed)
        .then(pl.lit(None, dtype=pl.String))
        .when(is_residential_dominant)
        .then(pl.lit(_SECURED_TARGET_RESIDENTIAL))
        .otherwise(pl.lit(_SECURED_TARGET_COMMERCIAL))
    )

    property_type_expr = (
        pl.when(income_rre_whole)
        .then(pl.lit("residential"))
        .when(income_cre_whole)
        .then(pl.lit("commercial"))
        .when(~is_candidate)
        .then(pl.lit(None, dtype=pl.String))
        .when(is_mixed)
        .then(pl.lit("mixed"))
        .when(is_residential_dominant)
        .then(pl.lit("residential"))
        .otherwise(pl.lit("commercial"))
    )

    property_value_expr = (
        pl.when(is_mixed)
        .then(primitives["residential_value"] + primitives["commercial_value"])
        .when(is_residential_dominant)
        .then(primitives["residential_value"])
        .otherwise(primitives["commercial_value"])
    )

    return {
        "re_split_target_class": target_class_expr,
        "re_split_mode": mode_expr,
        "re_split_property_type": property_type_expr,
        "re_split_property_value": property_value_expr,
    }


def _re_split_per_component_values(
    primitives: dict[str, pl.Expr],
    gates: dict[str, pl.Expr],
    eligibility: dict[str, pl.Expr],
) -> dict[str, pl.Expr]:
    """Build per-component property value expressions.

    Always emitted so the splitter can rely on their presence;
    ineligible components carry zero so allocation expressions
    naturally short-circuit. An Art. 124G whole-loan row carries its
    residential value too, and an Art. 124I untyped whole-loan row its
    commercial value (the whole-mode LTV fallback reads them), while their
    eligibility stays False, so no secured EAD is ever allocated to them.
    """
    return {
        "re_split_residential_value": (
            pl.when(eligibility["rre_eligible"] | gates["is_income_rre_whole"])
            .then(primitives["residential_value"])
            .otherwise(pl.lit(0.0))
        ),
        "re_split_commercial_value": (
            pl.when(eligibility["cre_eligible"] | gates["is_income_untyped_cre_whole"])
            .then(primitives["commercial_value"])
            .otherwise(pl.lit(0.0))
        ),
    }
