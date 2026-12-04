"""
Collateral allocation and LGD calculation for CRM processing.

Pipeline position:
    EAD initialisation -> apply_collateral -> Guarantees

Key responsibilities:
- Haircut application and maturity mismatch
- Multi-level collateral allocation (direct / facility / counterparty), keeping
  counterparty-credit-risk rows out of every loan-table pool (CRR Art. 223(5A) /
  PS1/26 Art. 191A(4))
- SA EAD reduction via eligible financial collateral
- F-IRB LGD calculation with supervisory values, recognising only collateral
  that passes the Foundation Collateral Method eligibility gates: Art. 199 for
  non-financial collateral, Art. 207 for cash and financial collateral
- A-IRB LGD Modelling Collateral Method (Art. 169A/169B)
- Overcollateralisation and minimum threshold checks

References:
    CRR Art. 223-224, 230: Collateral haircuts and allocation
    CRR Art. 161: F-IRB supervisory LGD
    CRR / PRA PS1/26 Art. 199, 207: Foundation Collateral Method eligibility
    PRA PS1/26 Art. 169A/169B: LGD Modelling Collateral Method
    CRE22.52-53, CRE32.9-12: Basel 3.1 equivalents
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import (
    ERROR_CCR_ONLY_COLLATERAL_POOL,
    ERROR_COLLATERAL_CURRENCY_UNKNOWN,
    ERROR_CREDIT_LINKED_NOTE_NOT_OWN_ISSUED,
    ERROR_INELIGIBLE_IRB_COLLATERAL,
    ERROR_NON_ART197_FLAGGED_FINANCIAL,
    ERROR_NON_MAIN_INDEX_EQUITY_INELIGIBLE,
    ERROR_UNATTESTED_FINANCIAL_COLLATERAL,
    crm_warning,
)
from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.data.schemas import DIRECT_BENEFICIARY_TYPES, LIFE_INSURANCE_COLLATERAL_TYPES
from rwa_calc.domain.enums import AIRBCollateralMethod, ApproachType, CRMCollateralMethod
from rwa_calc.engine.crm.eligibility import (
    credit_linked_note_ineligible_expr,
    equity_ineligible_expr,
)
from rwa_calc.engine.crm.expressions import (
    CRM_ALLOC_COLUMNS,
    CRM_POOL_BASIS,
    CRM_POOL_MEMBER,
    WATERFALL_ORDER,
    art207_attested_expr,
    art207_unattested_expr,
    beneficiary_level_expr,
    ccr_engine_row_expr,
    collateral_category_expr,
    collateral_lgd_expr,
    fccm_exposure_exprs,
    flag_netting_rows,
    is_financial_collateral_type_expr,
    lgd_star_exposure_basis_expr,
    overcollateralisation_ratio_expr,
    sa_fccm_type_eligible_expr,
    subordinated_unsecured_lgd,
    supervisory_lgd_values,
    with_crm_pool_basis,
)
from rwa_calc.engine.crm.haircuts import HaircutCalculator, collateral_denomination_expr
from rwa_calc.engine.crm.min_collateralisation import (
    MIN_COLLATERALISATION_CATEGORIES,
    below_min_collateralisation_expr,
)
from rwa_calc.engine.crm.sa_equivalent import SA_EQUIVALENT_COLLATERAL
from rwa_calc.engine.materialise import materialise_frame
from rwa_calc.engine.utils import ieee_quotient
from rwa_calc.observability.audit_cache import sink_audit
from rwa_calc.rulebook import RulepackV0
from rwa_calc.rulebook.compile import lookup_float_map
from rwa_calc.rulebook.resolve import resolve

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.rulebook.resolve import ResolvedRulepack


def airb_lgd_preserved_expr(
    config: CalculationConfig,
    schema_names: set[str],
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.Expr:
    """
    Build a boolean expression marking exposures whose modelled LGD is preserved.

    True iff the row is AIRB and CRM does not overwrite ``lgd_pre_crm`` with the
    supervisory formula. Used both to drive the LGD branch in
    ``_apply_collateral_unified`` and to define the AIRB-eligible pro-rata pool
    for collateral allocation: rows where the modelled LGD is preserved are
    members of the AIRB pool, all others fall in the non-AIRB pool.

    Returns False for FIRB / SA / Slotting and for AIRB rows that fall back to
    the supervisory formula under Art. 169B (insufficient data) or under the
    Foundation Collateral Method election.

    References:
        CRR Art. 181 — AIRB own-LGD framework
        CRE36.34-36 — collateral effects reflected in own LGD estimates
        Basel 3.1 Art. 169A/169B — LGD Modelling Collateral Method
        Basel 3.1 Art. 191A — AIRB collateral method election
    """
    is_airb = pl.col("approach") == ApproachType.AIRB.value
    airb_method = config.airb_collateral_method
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    airb_collateral_method_applies = resolved_pack.feature("airb_lgd_collateral_method_applicable")

    if airb_collateral_method_applies and airb_method == AIRBCollateralMethod.FOUNDATION:
        return pl.lit(False)
    if airb_collateral_method_applies and airb_method == AIRBCollateralMethod.LGD_MODELLING:
        if "has_sufficient_collateral_data" in schema_names:
            return is_airb & pl.col("has_sufficient_collateral_data").fill_null(True)
        return is_airb
    return is_airb


def find_misdirected_airb_model_collateral(
    exposures: pl.LazyFrame,
    collateral: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> list[tuple[str, str]]:
    """
    Identify direct collateral rows flagged as ``is_airb_model_collateral`` but
    pledged to an exposure outside the AIRB-eligible pool.

    The flag asserts that the collateral has been used to construct the firm's
    internal LGD model. Direct allocation onto a non-AIRB-pool exposure
    therefore has no LGD effect (the supervisory formula doesn't reach it via
    this row) and indicates a data-quality issue — typically a mis-tagged row
    or a pledge that should be at facility/counterparty level.

    Returns:
        A list of ``(collateral_reference, exposure_reference)`` tuples for
        each misdirected row. Caller emits CRM006 warnings.
    """
    coll_schema = collateral.collect_schema()
    if "is_airb_model_collateral" not in coll_schema.names():
        return []
    if "beneficiary_type" not in coll_schema.names():
        return []
    if "collateral_reference" not in coll_schema.names():
        return []

    schema_names = set(exposures.collect_schema().names())
    pool_lookup = exposures.select(
        pl.col("exposure_reference"),
        airb_lgd_preserved_expr(config, schema_names, pack=pack).alias("_is_airb_pool"),
    )

    bt_lower = pl.col("beneficiary_type").str.to_lowercase()
    misdirected = (
        collateral.filter(
            pl.col("is_airb_model_collateral").fill_null(False)
            & bt_lower.is_in(DIRECT_BENEFICIARY_TYPES)
        )
        .join(
            pool_lookup,
            left_on="beneficiary_reference",
            right_on="exposure_reference",
            how="left",
        )
        .filter(~pl.col("_is_airb_pool").fill_null(False))
        .select("collateral_reference", "beneficiary_reference")
        .collect()
    )
    return [
        (row["collateral_reference"], row["beneficiary_reference"])
        for row in misdirected.iter_rows(named=True)
    ]


@cites("PS1/26 Art. 230(2)")
@cites("PS1/26 Art. 230(1)")
@cites("CRR Art. 223")
@cites("CRR Art. 230")
def apply_collateral(
    exposures: pl.LazyFrame,
    collateral: pl.LazyFrame,
    config: CalculationConfig,
    haircut_calculator: HaircutCalculator,
    build_exposure_lookups_fn: Callable,
    join_collateral_to_lookups_fn: Callable,
    resolve_pledge_from_joined_fn: Callable,
    *,
    pack: ResolvedRulepack | None = None,
    errors: list[CalculationError] | None = None,
) -> pl.LazyFrame:
    """
    Apply collateral to reduce EAD (SA) or LGD (IRB).

    Pre-computes shared exposure lookups once, then joins ALL lookup columns
    (EAD, currency, maturity) in a single pass of 3 joins. Pledge resolution
    and currency/maturity derivation operate on pre-joined columns — no
    additional joins needed.

    Args:
        exposures: Exposures with ead_gross
        collateral: Collateral data
        config: Calculation configuration
        haircut_calculator: HaircutCalculator instance
        build_exposure_lookups_fn: Function to build exposure lookups
        join_collateral_to_lookups_fn: Function to join collateral to lookups
        resolve_pledge_from_joined_fn: Function to resolve pledge percentages

    Returns:
        Exposures with collateral effects applied
    """
    # Tag each exposure with its AIRB-pool membership so downstream pro-rata
    # bases can be split into AIRB and non-AIRB pools. CRR Art. 181 / Basel 3.1
    # Art. 169A: AIRB own LGD already reflects collateral, so collateral
    # incorporated in the model must not also be allocated to non-AIRB
    # exposures of the same counterparty.
    schema_names = set(exposures.collect_schema().names())

    # Graceful fallback for direct unit-test callers that hand-build the
    # exposures frame without going through _initialize_ead.  In production
    # both columns are always present.  For pure on-BS rows the defaults
    # produce identical behaviour to the explicit columns, so existing
    # tests stay green without modification.
    fallback_cols: list[pl.Expr] = []
    if "ead_for_crm" not in schema_names:
        fallback_cols.append(pl.col("ead_gross").alias("ead_for_crm"))
    if "effective_ccf" not in schema_names:
        fallback_cols.append(pl.lit(1.0).alias("effective_ccf"))
    if fallback_cols:
        exposures = exposures.with_columns(fallback_cols)
        schema_names |= {expr.meta.output_name() for expr in fallback_cols}

    # S9h: resolve the pack once; the collateral-LGD regime branches downstream
    # (haircut maturity bands, AIRB pool membership, FSE split, Art. 230(2) sub-rows)
    # read honest cited Features off it instead of a single config.is_basel_3_1 bool.
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack

    # CRR Art. 223(5) FCCM exposure volatility haircut (HE). Computed once on
    # the exposure frame so the SA branch in ``_apply_collateral_unified`` can
    # gross E by (1 + HE). Non-SFT / cash / standard-loan rows yield HE = 0.
    exposures = haircut_calculator.apply_exposure_haircut(
        exposures,
        resolved_pack.feature("collateral_haircut_maturity_bands_revised"),
        pack=resolved_pack,
    )

    exposures = exposures.with_columns(
        airb_lgd_preserved_expr(config, schema_names, pack=resolved_pack).alias("_is_airb_pool")
    )

    # Pre-compute shared exposure lookups once, on the loan-table pooling basis:
    # a CCR-engine row (SA-CCR / FCCM SFT / failed trade / default fund) sizes
    # into no pool, pledge percentage or pro-rata total (CRR Art. 223(5A) /
    # PS1/26 Art. 191A(4); ``with_crm_pool_basis``, review CL-04 / CC-07).
    direct_lookup, facility_lookup, cp_lookup = build_exposure_lookups_fn(
        with_crm_pool_basis(exposures, present=schema_names).with_columns(
            pl.col(CRM_POOL_BASIS).alias("ead_for_crm")
        )
    )

    # Materialise the small lookup frames in parallel to prevent plan-tree
    # duplication. Each lookup is referenced in multiple downstream joins;
    # without this, Polars re-evaluates the group_by/select at each reference.
    # collect_all runs all 3 concurrently and enables CSE on shared upstream.
    direct_df, facility_df, cp_df = pl.collect_all([direct_lookup, facility_lookup, cp_lookup])
    direct_lookup = direct_df.lazy()
    facility_lookup = facility_df.lazy()
    cp_lookup = cp_df.lazy()

    # Derive pool-aware counterparty EAD totals from the lookups. Unflagged
    # collateral pro-rates over the non-AIRB pool only; flagged collateral
    # (is_airb_model_collateral=True) pro-rates over the AIRB pool only.
    # Facility-level subtree totals are derived per-ancestor inside
    # ``_apply_collateral_unified`` (``_cascade_facility_collateral``) so that
    # collateral pledged at any ancestor facility cascades over its whole
    # descendant subtree for nested facility hierarchies.
    cp_ead_totals = cp_lookup.select(
        pl.col("_ben_ref_cp").alias("counterparty_reference"),
        pl.col("_ead_cp").alias("_cp_ead_total"),
        pl.col("_ead_cp_airb").alias("_cp_ead_total_airb"),
        pl.col("_ead_cp_non_airb").alias("_cp_ead_total_non_airb"),
    )

    # Single pass: join all lookup columns (EAD, currency, maturity)
    collateral = join_collateral_to_lookups_fn(
        collateral, direct_lookup, facility_lookup, cp_lookup
    )

    # Resolve pledge_percentage → market_value (uses pre-joined _beneficiary_ead)
    collateral = resolve_pledge_from_joined_fn(collateral)

    # Apply haircuts to collateral (no longer needs exposures), then materialise
    # the dimension ONCE, in memory: the four eligibility recorders that follow
    # (CRM018/CRM019 here, CRM002 in apply_maturity_mismatch, CRM014 in
    # _apply_collateral_unified) and the allocation aggregates all read this
    # frame, and each collect re-executed the lookup joins and the haircut
    # chain for itself (~10 ms apiece on a 150-row run).
    adjusted_collateral = materialise_frame(
        haircut_calculator.apply_haircuts(collateral, config, pack=pack)
    )

    # The eligibility findings of the haircut stage, from ONE scan of the
    # materialised frame: CRM018 / CRM019 (equity listing, CLN own-issue — the
    # rows apply_haircuts zeroed), CRM023 (unknown collateral currency taken as a
    # mismatch) and CRM026 (a non-Art. 197 type flagged as financial collateral).
    # CRM025: a loan-table pledge whose only beneficiaries are CCR-engine rows.
    if errors is not None:
        _record_haircut_stage_findings(adjusted_collateral, errors)
        _record_ccr_only_pledges(exposures, adjusted_collateral, errors)

    adjusted_collateral = haircut_calculator.apply_maturity_mismatch(
        adjusted_collateral, config, errors=errors
    )

    # Opt-in audit cache: persist the per-collateral haircut frame for inspection.
    # No-op unless config.audit_cache_dir is set. Surfaces fx_haircut /
    # collateral_haircut / value_after_haircut / value_after_maturity_adj — the
    # diagnostic columns users need to confirm whether H_fx is firing on a row.
    sink_audit(adjusted_collateral, config, "collateral_haircuts")

    return _apply_collateral_unified(
        exposures,
        adjusted_collateral,
        config,
        cp_ead_totals,
        pack=resolved_pack,
        errors=errors,
    )


def _resolve_pack_for_lgd(
    pack: ResolvedRulepack | None,
    config: CalculationConfig | None,
    is_basel_3_1: bool,
) -> ResolvedRulepack:
    """Resolve a rulepack for the (date-independent) supervisory-LGD lookup.

    Production always supplies ``pack`` (threaded) or ``config``; the
    ``is_basel_3_1`` fallback (with a placeholder reporting date — the LGD
    tables carry no Schedule, so the date is immaterial to the lookup) keeps the
    direct unit-test callers of ``apply_firb_supervisory_lgd_no_collateral``
    working without a config.
    """
    if pack is not None:
        return pack
    if config is not None:
        return RulepackV0.from_config(config).pack
    return resolve("b31" if is_basel_3_1 else "crr", date(2026, 1, 1))


@cites("CRR Art. 161")
def apply_firb_supervisory_lgd_no_collateral(
    exposures: pl.LazyFrame,
    config: CalculationConfig | None = None,
    *,
    pack: ResolvedRulepack | None = None,
    is_basel_3_1: bool = False,
) -> pl.LazyFrame:
    """
    Apply F-IRB supervisory LGD when no collateral is available.

    For F-IRB exposures without collateral, uses supervisory LGD values:
    - CRR Art. 161(1)(a): Senior unsecured 45%, Subordinated 75%
    - Basel 3.1 Art. 161(1)(a)/(aa): FSE senior 45%, non-FSE senior 40%, Sub 75%

    For A-IRB exposures under Basel 3.1:
    - LGD Modelling + insufficient data (Art. 169B): own lgd_unsecured as LGDU
    - Foundation election: supervisory LGDU (same as F-IRB)
    - LGD Modelling + sufficient data: keep modelled LGD unchanged

    Under CRR, A-IRB exposures always keep their modelled LGD.

    Args:
        exposures: Exposures with lgd_pre_crm
        config: CalculationConfig (optional, for AIRB collateral method)
        pack: Resolved rulepack; production threads the run's pack.
        is_basel_3_1: No-config bootstrap regime hint for _resolve_pack_for_lgd
            (direct unit-test path only). The regime BRANCHES read cited Features
            off the resolved pack, not this flag (S9h).

    Returns:
        Exposures with lgd_post_crm set for F-IRB (and qualifying A-IRB)
    """
    resolved_pack = _resolve_pack_for_lgd(pack, config, is_basel_3_1)
    # S9h: read the regime branches as honest cited Features off the same resolved
    # pack that supplies the LGD values. firb_fse_senior_lgd_split gates the FSE
    # 45/40 split; airb_lgd_collateral_method_applicable gates the B31 Art. 169A/169B
    # AIRB collateral-method branches (CRR AIRB is free-form).
    fse_senior_lgd_split = resolved_pack.feature("firb_fse_senior_lgd_split")
    airb_collateral_method_applies = resolved_pack.feature("airb_lgd_collateral_method_applicable")
    lgd_values = supervisory_lgd_values(resolved_pack)
    lgd_senior = lgd_values["unsecured"]
    lgd_subordinated = subordinated_unsecured_lgd(resolved_pack)

    # Add collateral-related columns with zero values for consistency
    exposures = exposures.with_columns(
        [
            pl.lit(0.0).alias("total_collateral_for_lgd"),
            pl.lit(0.0).alias("collateral_coverage_pct"),
        ]
    )

    # Determine LGD based on seniority for F-IRB
    schema_names = set(exposures.collect_schema().names())
    is_subordinated = (
        pl.col("seniority").fill_null("").str.to_lowercase().is_in(["subordinated", "junior"])
        if "seniority" in schema_names
        else pl.lit(False)
    )

    # Under Basel 3.1, FSE senior unsecured = 45% (Art. 161(1)(a));
    # non-FSE senior unsecured = 40% (Art. 161(1)(aa)).
    # Under CRR, all senior unsecured = 45% (no FSE distinction).
    if fse_senior_lgd_split and "cp_is_financial_sector_entity" in schema_names:
        lgd_senior_fse = lgd_values["unsecured_fse"]
        lgd_senior_expr = (
            pl.when(pl.col("cp_is_financial_sector_entity").fill_null(False))
            .then(pl.lit(lgd_senior_fse))
            .otherwise(pl.lit(lgd_senior))
        )
    else:
        lgd_senior_expr = pl.lit(lgd_senior)

    # --- Determine AIRB treatment (Art. 169A/169B) ---
    airb_method = config.airb_collateral_method if config else None
    is_airb = pl.col("approach") == ApproachType.AIRB.value

    if airb_collateral_method_applies and airb_method == AIRBCollateralMethod.FOUNDATION:
        # AIRB Foundation election: use supervisory LGDU (same as FIRB)
        uses_formula = (pl.col("approach") == ApproachType.FIRB.value) | is_airb
    elif (
        airb_collateral_method_applies
        and airb_method == AIRBCollateralMethod.LGD_MODELLING
        and "has_sufficient_collateral_data" in schema_names
    ):
        # Art. 169B: AIRB with insufficient data → use own lgd_unsecured
        _is_169b = is_airb & (
            pl.col("has_sufficient_collateral_data").fill_null(True) == False  # noqa: E712
        )
        own_lgdu = (
            pl.coalesce(pl.col("lgd_unsecured"), pl.col("lgd_pre_crm"))
            if "lgd_unsecured" in schema_names
            else pl.col("lgd_pre_crm")
        )
        # Build the expression: FIRB uses supervisory, AIRB 169B uses own, AIRB full keeps modelled
        exposures = exposures.with_columns(
            [
                pl.when((pl.col("approach") == ApproachType.FIRB.value) & is_subordinated)
                .then(pl.lit(lgd_subordinated))
                .when(pl.col("approach") == ApproachType.FIRB.value)
                .then(lgd_senior_expr)
                .when(_is_169b & is_subordinated)
                .then(pl.lit(lgd_subordinated))
                .when(_is_169b)
                .then(own_lgdu)
                .otherwise(pl.col("lgd_pre_crm"))
                .alias("lgd_post_crm"),
            ]
        )
        return exposures
    else:
        # CRR or no method: standard FIRB/AIRB split
        uses_formula = pl.col("approach") == ApproachType.FIRB.value

    exposures = exposures.with_columns(
        [
            pl.when(uses_formula & is_subordinated)
            .then(pl.lit(lgd_subordinated))  # Subordinated (same both frameworks)
            .when(uses_formula)
            .then(lgd_senior_expr)  # Senior unsecured (FSE-aware under B31)
            .otherwise(pl.col("lgd_pre_crm"))  # A-IRB or SA: keep existing
            .alias("lgd_post_crm"),
        ]
    )

    return exposures


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _record_ineligible_irb_collateral(
    annotated: pl.LazyFrame,
    not_attested: pl.Expr,
    receivables_too_long: pl.Expr,
    errors: list[CalculationError],
) -> None:
    """Append one CRM014 warning per FIRB FCM non-financial collateral row zeroed
    by the Art. 199(2)/(5)/(6) eligibility gate.

    Reads the materialised post-haircut collateral frame — an in-memory scan.
    """
    names = annotated.collect_schema().names()
    select_cols: list[pl.Expr] = [
        not_attested.alias("_not_attested"),
        receivables_too_long.alias("_recv_long"),
    ]
    select_cols.extend(
        pl.col(c) for c in ("collateral_reference", "beneficiary_reference") if c in names
    )
    gated = annotated.filter(not_attested | receivables_too_long).select(select_cols).collect()
    for row in gated.iter_rows(named=True):
        coll_ref = row.get("collateral_reference")
        ben_ref = row.get("beneficiary_reference")
        reason = (
            "its original maturity exceeds 1 year (Art. 199(5))"
            if row.get("_recv_long")
            else "it is not attested as eligible IRB collateral "
            "(is_eligible_irb_collateral is False/unset; Art. 199(2)/(5)/(6))"
        )
        errors.append(
            crm_warning(
                ERROR_INELIGIBLE_IRB_COLLATERAL,
                f"Non-financial collateral '{coll_ref}' securing exposure "
                f"'{ben_ref}' is ineligible under the FIRB Foundation Collateral "
                f"Method because {reason}; it is zeroed and the secured LGD reverts "
                f"to the unsecured supervisory value.",
                exposure_reference=ben_ref,
                regulatory_reference="CRR Art. 199(2)/(5)/(6)",
            )
        )


def _record_haircut_stage_findings(
    collateral: pl.LazyFrame,
    errors: list[CalculationError],
) -> None:
    """Append the haircut stage's eligibility findings from ONE scan.

    Reads the materialised post-haircut frame once and emits:

    - CRM018 (rolled up): equity collateral ruled ineligible by the CRR/PS1-26
      Art. 197(1)(f)/198(1)(a) listing gate.
    - CRM019 (one per row): credit-linked notes ruled ineligible by the Art. 218
      own-issuance gate.
    - CRM023 (rolled up, review CL-14): collateral with no stated currency, on
      which ``collateral_currency_mismatch_expr`` applied the Art. 224 Table 4
      H_fx. Life insurance is left to CRM020, which already records the same
      conservative reading of an unknown policy currency.
    - CRM026 (rolled up, review CL-01): rows flagged
      ``is_eligible_financial_collateral`` whose type is not an Art. 197 type
      (``sa_fccm_type_eligible_expr``), so the flag reduced no SA exposure value.
    - CRM031 (rolled up, review CL-06): cash / financial rows NOT attested under
      Art. 207 (``art207_unattested_expr``), so they are recognised under no
      method. A row an instrument gate above already zeroed (value_after_haircut
      0, its flag cleared by ``apply_haircuts``) has its own record and is not
      named again.

    Each predicate is the SAME one the haircut / allocation step applied, so a
    record cannot drift from the number it explains. The rolled-up records
    name distinct collateral references (a linked item's slices are one item)
    — per-row emission floods the channel at 100k-exposure scale.
    """
    names = collateral.collect_schema().names()
    # A direct caller's frame may not carry a reference or a post-haircut value
    # (production always does; a null value names no row in CRM031).
    collateral = ensure_columns(
        collateral,
        {
            "collateral_reference": ColumnSpec(pl.String, required=False),
            "value_after_haircut": ColumnSpec(pl.Float64, required=False),
        },
        present=names,
    )
    equity_gate = equity_ineligible_expr(names, method=CRMCollateralMethod.COMPREHENSIVE)
    cln_gate = credit_linked_note_ineligible_expr(names)
    is_life = pl.col("collateral_type").str.to_lowercase().is_in(LIFE_INSURANCE_COLLATERAL_TYPES)
    unknown_ccy = collateral_denomination_expr().is_null() & (pl.col("fx_haircut") > 0.0) & ~is_life
    flagged = (
        pl.col("is_eligible_financial_collateral")
        if "is_eligible_financial_collateral" in names
        else pl.lit(False)
    )
    non_art197 = flagged & ~sa_fccm_type_eligible_expr() & (pl.col("market_value") > 0.0)
    unattested = art207_unattested_expr(names) & (pl.col("value_after_haircut") > 0.0)
    ref = pl.col("collateral_reference").cast(pl.String)
    found = collateral.select(
        equity_gate.cast(pl.UInt32).sum().alias("equity"),
        ref.filter(cln_gate).implode().alias("cln_refs"),
        pl.col("beneficiary_reference")
        .cast(pl.String)
        .filter(cln_gate)
        .implode()
        .alias("cln_bens"),
        ref.filter(unknown_ccy).unique().sort().implode().alias("ccy_refs"),
        ref.filter(non_art197).unique().sort().implode().alias("art197_refs"),
        pl.col("collateral_type")
        .filter(non_art197)
        .unique()
        .sort()
        .implode()
        .alias("art197_types"),
        ref.filter(unattested).unique().sort().implode().alias("art207_refs"),
    ).collect()
    row = found.row(0, named=True)
    _append_equity_listing_record(int(row["equity"] or 0), errors)
    for coll_ref, ben_ref in zip(row["cln_refs"], row["cln_bens"], strict=True):
        _append_cln_record(coll_ref, ben_ref, errors)
    _append_unknown_currency_record(row["ccy_refs"], errors)
    _append_non_art197_record(row["art197_refs"], row["art197_types"], errors)
    _append_unattested_financial_record(row["art207_refs"], errors)


def _record_ccr_only_pledges(
    exposures: pl.LazyFrame,
    collateral: pl.LazyFrame,
    errors: list[CalculationError],
) -> None:
    """Append ONE rolled-up CRM025 for loan-table pledges that reach no exposure.

    Review CL-04 / CC-07: loan-table collateral no longer reduces a CCR-engine
    row (``ccr_engine_row_expr``) — CRR Art. 223(5A) / PS1/26 Art. 191A(4) put
    the collateral of a derivative or SFT netting set in the CCR Part's own
    calculation. A pledge whose ONLY beneficiaries are such rows — a direct
    pledge on a ``ccr__`` / ``ft__`` / ``dfc__`` row, or a counterparty-level
    pledge on a counterparty with CCR rows and no lending — therefore mitigates
    nothing, and this record says so and where the collateral belongs
    (``ccr_collateral`` / ``sft_collateral``). A counterparty with lending as
    well gives the pledge to the lending rows, which is not a finding.
    """
    is_ccr = ccr_engine_row_expr()
    exposures = ensure_columns(exposures, {"risk_type": ColumnSpec(pl.String, required=False)})
    ccr_refs = exposures.filter(is_ccr).select(pl.col("exposure_reference").alias("_ref"))
    ccr_only_cps = (
        exposures.group_by("counterparty_reference")
        .agg(
            is_ccr.any().alias("_any_ccr"),
            pl.when(is_ccr).then(pl.lit(False)).otherwise(pl.lit(True)).any().alias("_any_other"),
        )
        .filter(pl.col("_any_ccr") & ~pl.col("_any_other"))
        .select(pl.col("counterparty_reference").alias("_ref"))
    )
    collateral = ensure_columns(
        collateral,
        {
            "collateral_reference": ColumnSpec(pl.String, required=False),
            "beneficiary_type": ColumnSpec(pl.String, required=False),
        },
    ).with_columns(beneficiary_level_expr().alias("_level"))
    pledges = (
        pl.concat(
            [
                collateral.filter(pl.col("_level") == "direct").join(
                    ccr_refs, left_on="beneficiary_reference", right_on="_ref", how="semi"
                ),
                collateral.filter(pl.col("_level") == "counterparty").join(
                    ccr_only_cps, left_on="beneficiary_reference", right_on="_ref", how="semi"
                ),
            ]
        )
        .select(pl.col("collateral_reference").cast(pl.String).unique().sort())
        .collect()
    )
    if pledges.height == 0:
        return
    refs = pledges["collateral_reference"].to_list()
    errors.append(
        crm_warning(
            ERROR_CCR_ONLY_COLLATERAL_POOL,
            f"{len(refs)} loan-table collateral item(s) ({_name_some(refs)}) are pledged "
            f"only to counterparty-credit-risk netting-set, failed-trade or default-fund "
            f"rows, so they mitigate nothing: the exposure value of a derivative or SFT "
            f"netting set already reflects its collateral under the Counterparty Credit "
            f"Risk Part (CRR Art. 223(5A); PS1/26 Art. 191A(4) disapplies the CRM "
            f"articles to it). Supply such collateral in ccr_collateral / "
            f"sft_collateral instead.",
            regulatory_reference="CRR Art. 223(5A) / PS1/26 Art. 191A(4)",
        )
    )


def _append_equity_listing_record(count: int, errors: list[CalculationError]) -> None:
    """CRM018 — one rolled-up record for the Art. 197(1)(f)/198(1)(a) equity gate."""
    if count <= 0:
        return
    errors.append(
        crm_warning(
            ERROR_NON_MAIN_INDEX_EQUITY_INELIGIBLE,
            f"{count} equity collateral row(s) are neither included in a main "
            f"index (Art. 197(1)(f)) nor attested listed on a recognised "
            f"exchange (Art. 198(1)(a); is_main_index and is_listed both "
            f"False/unset), so they are ineligible financial collateral; their "
            f"values are zeroed and they are excluded from credit risk "
            f"mitigation.",
            regulatory_reference="CRR/PS1-26 Art. 197(1)(f)/198(1)(a)",
        )
    )


def _append_cln_record(
    coll_ref: str | None, ben_ref: str | None, errors: list[CalculationError]
) -> None:
    """CRM019 — one record per credit-linked note the Art. 218 gate zeroed."""
    errors.append(
        crm_warning(
            ERROR_CREDIT_LINKED_NOTE_NOT_OWN_ISSUED,
            f"Credit-linked note '{coll_ref}' securing exposure '{ben_ref}' is "
            f"not attested issued by the lending institution (is_own_issued_cln "
            f"is False/unset), so it does not qualify for Art. 218 cash-collateral "
            f"treatment; a third-party CLN is materially correlated with its "
            f"reference entity (Art. 194(4)). Its value is zeroed and it is "
            f"excluded from credit risk mitigation.",
            exposure_reference=ben_ref,
            regulatory_reference="CRR/PS1-26 Art. 218",
        )
    )


def _append_unknown_currency_record(refs: list[str], errors: list[CalculationError]) -> None:
    """CRM023 — one rolled-up record for collateral with no stated currency."""
    if not refs:
        return
    errors.append(
        crm_warning(
            ERROR_COLLATERAL_CURRENCY_UNKNOWN,
            f"{len(refs)} collateral item(s) ({_name_some(refs)}) state no currency, so "
            f"no match with the exposure's currency can be shown: each is treated as "
            f"currency-mismatched and takes the Art. 224 Table 4 volatility adjustment "
            f"H_fx (scaled for its liquidation period), and its value is left "
            f"unconverted by FX conversion. Populate the collateral currency.",
            regulatory_reference="CRR Art. 223(2)/224 / PS1/26 Art. 230(1)(b)",
        )
    )


def _append_non_art197_record(
    refs: list[str], types: list[str], errors: list[CalculationError]
) -> None:
    """CRM026 — one rolled-up record for non-Art. 197 rows flagged as financial."""
    if not refs:
        return
    errors.append(
        crm_warning(
            ERROR_NON_ART197_FLAGGED_FINANCIAL,
            f"{len(refs)} collateral item(s) ({_name_some(refs)}) are flagged "
            f"is_eligible_financial_collateral but their type ({', '.join(types)}) is not "
            f"eligible financial collateral under Art. 197, so the flag is ignored for the "
            f"Standardised Approach (the Financial Collateral Comprehensive Method's "
            f"exposure-value reduction and the Simple Method's risk-weight substitution). "
            f"Immovable property, receivables and other physical "
            f"collateral are recognised only under the IRB / Foundation Collateral Method "
            f"(Art. 199, is_eligible_irb_collateral); life insurance under Art. 232.",
            regulatory_reference="CRR/PS1-26 Art. 197(1) / 199(1)",
        )
    )


def _append_unattested_financial_record(refs: list[str], errors: list[CalculationError]) -> None:
    """CRM031 — one rolled-up record for financial collateral not attested under Art. 207."""
    if not refs:
        return
    errors.append(
        crm_warning(
            ERROR_UNATTESTED_FINANCIAL_COLLATERAL,
            f"{len(refs)} financial collateral item(s) ({_name_some(refs)}) are not "
            f"attested as meeting the Art. 207(2)-(4) requirements "
            f"(is_eligible_financial_collateral is False/unset), so they are recognised "
            f"under no method: no Standardised exposure-value reduction or Simple Method "
            f"substitution, and no Foundation Collateral Method LGD* (F-IRB, and the "
            f"Basel 3.1 A-IRB LGD input floor). Art. 207(1) applies under all approaches "
            f"and methods.",
            regulatory_reference="CRR/PS1-26 Art. 207(1)",
        )
    )


def _name_some(refs: list[str], limit: int = 5) -> str:
    """The first ``limit`` references, and how many more there are."""
    named = ", ".join(str(r) for r in refs[:limit])
    more = len(refs) - limit
    return f"{named}, and {more} more" if more > 0 else named


@cites("CRR Art. 199")
@cites("CRR Art. 207")
@cites("CRR Art. 211")
@cites("PS1/26 Art. 199")
@cites("PS1/26 Art. 207")
@cites("PS1/26 Art. 211")
def _apply_collateral_unified(
    exposures: pl.LazyFrame,
    adjusted_collateral: pl.LazyFrame,
    config: CalculationConfig,
    cp_ead_totals: pl.LazyFrame,
    *,
    pack: ResolvedRulepack | None = None,
    errors: list[CalculationError] | None = None,
) -> pl.LazyFrame:
    """
    Unified EAD + LGD collateral allocation in a single pass.

    Performs a single group_by over all collateral levels (direct, facility,
    counterparty) and joins back to exposures for both SA EAD reduction and
    F-IRB LGD calculation.

    Art. 231 sequential fill: when multiple collateral types secure an
    exposure, each type absorbs exposure starting from the lowest LGDS.
    The institution receives the most favourable ordering (lowest LGDS first):
    financial (0%) -> covered_bond (11.25%) -> receivables -> real_estate
    -> other_physical.  This replaces the former pro-rata allocation.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    # S9h: regime branches read honest cited Features off the resolved pack.
    # firb_fse_senior_lgd_split → FSE 45/40 split; firb_overcollateralisation_divisor_
    # applies → CRR Art. 230(2) subordinated secured-portion LGDS rows (B31 LGD* drops
    # them); airb_lgd_collateral_method_applicable → B31 Art. 169A/169B AIRB method.
    fse_senior_lgd_split = resolved_pack.feature("firb_fse_senior_lgd_split")
    overcollateralisation_step_function = resolved_pack.feature(
        "firb_overcollateralisation_divisor_applies"
    )
    airb_collateral_method_applies = resolved_pack.feature("airb_lgd_collateral_method_applicable")
    lgd_values = supervisory_lgd_values(resolved_pack)
    lgd_subordinated = subordinated_unsecured_lgd(resolved_pack)
    lgd_unsecured = lgd_values["unsecured"]

    # LGDS values per waterfall category (Art. 230/231)
    lgds = {key: lgd_values[key] for _, key, _ in WATERFALL_ORDER}

    # Under Basel 3.1, FSE senior unsecured LGDU = 45% (Art. 161(1)(a));
    # non-FSE = 40% (Art. 161(1)(aa)). Under CRR, all = 45%.
    # ONE resolution serves the whole function (collect_schema is O(plan NODES), a
    # fixed per-run tax). It is STALE by the later uses — the joins below add scratch
    # — yet exact for the three names tested (lgd_unsecured is written only at the
    # very end, the other two never). Safe by ASSERTION: a fourth name must re-resolve.
    exposure_schema = exposures.collect_schema()
    entry_schema_names = set(exposure_schema.names())
    _has_fse_col = fse_senior_lgd_split and "cp_is_financial_sector_entity" in entry_schema_names
    if _has_fse_col:
        lgd_unsecured_fse = lgd_values["unsecured_fse"]

    # Defensive: fill in pool-aware columns when callers (typically unit tests)
    # construct ead-total frames or exposures without them. Missing pool flag
    # → all exposures treated as non-AIRB pool, which matches legacy behaviour
    # (unflagged collateral pro-rates over the full population).
    if "_is_airb_pool" not in exposure_schema.names():
        exposures = exposures.with_columns(pl.lit(False).alias("_is_airb_pool"))

    # CRR Art. 223(4) override: ead_for_crm is the CCF=100% basis. Production
    # always supplies it via _initialize_ead; direct unit-test callers may
    # not, in which case we fall back to ead_gross (correct for pure on-BS
    # rows where the two are equal by construction).
    if "ead_for_crm" not in exposure_schema.names():
        exposures = exposures.with_columns(pl.col("ead_gross").alias("ead_for_crm"))
    if "effective_ccf" not in exposure_schema.names():
        exposures = exposures.with_columns(pl.lit(1.0).alias("effective_ccf"))

    # Facility-ancestor closure for the multi-level facility collateral cascade.
    # Production supplies ``ancestor_facilities`` (parent + all ancestors up to
    # root, incl. self) from the HierarchyResolver. Direct unit-test callers and
    # single-level inputs fall back to the 1-element [parent] list, which makes
    # the cascade in ``_cascade_facility_collateral`` reduce exactly to the
    # legacy single-level allocation.
    # Review CL-04 / CC-07: the loan-table pooling basis (``with_crm_pool_basis``)
    # every pro-rata share and direct term below is sized on — 0 on a CCR-engine
    # row, so loan-table collateral never reaches one and its lending siblings
    # take the whole pool.
    exposures = with_crm_pool_basis(exposures, present=exposure_schema.names())

    if "ancestor_facilities" not in exposure_schema.names():
        if "parent_facility_reference" in exposure_schema.names():
            exposures = exposures.with_columns(
                pl.concat_list("parent_facility_reference").alias("ancestor_facilities")
            )
        else:
            exposures = exposures.with_columns(
                pl.lit(None, dtype=pl.List(pl.String)).alias("ancestor_facilities")
            )

    cp_totals_schema = cp_ead_totals.collect_schema().names()
    cp_total_fills: list[pl.Expr] = []
    if "_cp_ead_total_non_airb" not in cp_totals_schema:
        cp_total_fills.append(pl.col("_cp_ead_total").alias("_cp_ead_total_non_airb"))
    if "_cp_ead_total_airb" not in cp_totals_schema:
        cp_total_fills.append(pl.lit(0.0).alias("_cp_ead_total_airb"))
    if cp_total_fills:
        cp_ead_totals = cp_ead_totals.with_columns(cp_total_fills)

    collateral_schema = adjusted_collateral.collect_schema()
    # The category ladder reads ``issuer_type`` (the ``bond`` dispatch, review
    # CL-11); apply_haircuts always supplies it, a direct caller may not.
    adjusted_collateral = ensure_columns(
        adjusted_collateral,
        {"issuer_type": ColumnSpec(pl.String, required=False)},
        present=collateral_schema.names(),
    )

    # --- Determine eligible expression for EAD reduction ---
    # Review CL-01: the firm's Art. 197/207 attestation counts only on an Art. 197
    # TYPE (``sa_fccm_type_eligible_expr``); a flagged property, receivable,
    # other-physical, life-insurance or unrecognised row reduces no SA exposure
    # value (CRM026). A frame with no flag at all (a direct caller's) is
    # eligible by type alone (``art207_attested_expr``).
    is_eligible = art207_attested_expr(collateral_schema.names()) & sa_fccm_type_eligible_expr()

    # --- Annotate collateral with LGD categories (using shared expressions) ---
    # Ensure the AIRB-model flag is present (default False) so the pool-aware
    # aggregation below can rely on it. Backward-compatible with collateral
    # frames built before the column existed.
    if "is_airb_model_collateral" in collateral_schema.names():
        airb_flag_expr = pl.col("is_airb_model_collateral").fill_null(False)
    else:
        airb_flag_expr = pl.lit(False)

    annotated = flag_netting_rows(adjusted_collateral, collateral_schema.names()).with_columns(
        [
            collateral_lgd_expr(resolved_pack).alias("collateral_lgd"),
            overcollateralisation_ratio_expr(resolved_pack).alias("overcollateralisation_ratio"),
            is_financial_collateral_type_expr().alias("is_financial_collateral_type"),
            collateral_category_expr().alias("_coll_category"),
            airb_flag_expr.alias("_is_airb_model_collateral"),
            pl.coalesce(
                pl.col("value_after_maturity_adj")
                if "value_after_maturity_adj" in collateral_schema.names()
                else pl.lit(None),
                pl.col("value_after_haircut")
                if "value_after_haircut" in collateral_schema.names()
                else pl.lit(None),
                pl.col("market_value"),
            ).alias("adjusted_value"),
        ]
    )
    # The ratio is the same value on every row of a one-type collateral book: a
    # plain ``/`` then moves the secured amount by an ulp.
    secured = ieee_quotient(pl.col("adjusted_value"), pl.col("overcollateralisation_ratio"))
    annotated = annotated.with_columns(secured.alias("effectively_secured"))

    # CRR/PS1-26 Art. 199(2)/(5)/(6): FIRB Foundation Collateral Method non-
    # financial collateral (real estate, receivables, other physical) is
    # recognised on the LGD*-substitution path only where the institution ATTESTS
    # eligibility via the pre-existing ``is_eligible_irb_collateral`` flag. Default
    # False => ineligible — the flag IS the attestation, so the P1.10 new-field
    # null-permissive precedent does NOT apply. Art. 199(5): a receivable whose
    # ORIGINAL maturity is populated > 1 year is ineligible even if attested
    # (explicit data contradicting the attestation wins conservatively); a NULL
    # original maturity is PERMISSIVE (recorded deviation — the attestation covers
    # the maturity condition, absence doesn't contradict it). Ineligible rows are
    # zeroed on ``effectively_secured`` (the Art. 231 waterfall feed) with one
    # CRM014 warning each. Scope: FIRB FCM non-financial only — financial
    # collateral (Art. 197), SA EAD reduction, and exposure classification are
    # untouched. Art. 199(7)/211 (P1.273): a leased asset attested via
    # ``is_lease_collateral_attested`` is an alternative attestation route (OR-ed
    # below), so a lessor row is recognised without the general IRB flag.
    _non_financial = ~pl.col("is_financial_collateral_type")
    _attested = (
        pl.col("is_eligible_irb_collateral").fill_null(False)
        if "is_eligible_irb_collateral" in collateral_schema.names()
        else pl.lit(False)
    )
    # CRR Art. 199(7) with Art. 211 / PS1/26 Art. 199(7) with Art. 211 (P1.273):
    # a leased asset supplied as a non-financial collateral row is recognised when
    # the lessor attests the lease-specific Art. 211 conditions (b)/(c)/(d). This
    # is an INDEPENDENT eligibility route — Art. 211(a) subsumes the Art. 208/210
    # property-eligibility that is_eligible_irb_collateral otherwise attests — so it
    # is OR-ed into the attestation. Art. 211 concerns leased PROPERTY, so the route
    # is scoped to the real_estate / other_physical categories (Art. 208 immovable
    # property / Art. 210 other physical): a lease attestation on a receivables row
    # confers NO eligibility — it must still carry its own is_eligible_irb_collateral.
    # Null -> False (conservative), leaving all existing non-lease collateral untouched.
    if "is_lease_collateral_attested" in collateral_schema.names():
        _lease_attested = pl.col("is_lease_collateral_attested").fill_null(False) & pl.col(
            "_coll_category"
        ).is_in(["real_estate", "other_physical"])
        _attested = _attested | _lease_attested
    _not_attested = _non_financial & ~_attested
    if "original_maturity_years" in collateral_schema.names():
        # NULL original maturity is PERMISSIVE (recorded deviation — the
        # attestation covers the maturity condition, absence doesn't contradict
        # it), so fill the *Boolean* > 1y test to False rather than the float
        # column to 0.0 (the latter would be an anti-conservative float fill).
        _receivables_too_long = (pl.col("_coll_category") == "receivables") & (
            pl.col("original_maturity_years") > 1.0
        ).fill_null(False)
    else:
        _receivables_too_long = pl.lit(False)
    if errors is not None:
        _record_ineligible_irb_collateral(annotated, _not_attested, _receivables_too_long, errors)
    # Review CL-06 (P1.445) — CRR Art. 207(1): "Under all approaches and methods,
    # financial collateral and gold shall qualify as eligible collateral where all
    # the requirements laid down in paragraphs 2 to 4 are met"; PS1/26 Art. 207(1)
    # names the Foundation Collateral Method beside the Simple and Comprehensive
    # Methods. So the Art. 197/207 attestation that gates the SA E* above gates the
    # waterfall's cash / financial bucket too: an unattested row (False, or null —
    # the loader seals absent to False) gives no LGD*, no crm_alloc_financial (the
    # Basel 3.1 A-IRB Art. 161(5) floor feed) and no col 0180 amount. CRM031 names
    # it, from the haircut-stage scan (``_record_haircut_stage_findings``).
    _art207_unattested = art207_unattested_expr(collateral_schema.names())
    # The gate zeroes the Foundation-limb ``C_i`` carriers (``_adj_fin``/``_cash``/
    # ``_re``/``_rec``/``_oth``) as well as this waterfall feed: their consumers are
    # keyed on eligibility — COREP cols 0180/0190/0200/0210 and the Art. 230 C* test
    # below, whose C must be recognisable collateral. AIRB market-value carriers stay
    # UNGATED. RD-4/RD-5/RD-9, docs/plans/irb-collateral-corep-reporting.md.
    _fcm_zeroed = pl.when(_not_attested | _receivables_too_long | _art207_unattested).then(
        pl.lit(0.0)
    )
    annotated = annotated.with_columns(
        _fcm_zeroed.otherwise(pl.col("effectively_secured")).alias("effectively_secured"),
        _fcm_zeroed.otherwise(pl.col("adjusted_value")).alias("_adjusted_value_fcm"),
    )

    # --- Single group_by: EAD + LGD aggregates in one pass, split by AIRB pool ---
    # Each metric is split into a non-AIRB-pool variant (suffix ``_n``,
    # collateral with is_airb_model_collateral=False) and an AIRB-pool variant
    # (suffix ``_a``, collateral with is_airb_model_collateral=True). The two
    # variants are pro-rata-allocated against disjoint exposure pools so that
    # collateral incorporated in the AIRB internal LGD model never reaches
    # non-AIRB exposures (CRR Art. 181 / Basel 3.1 Art. 169A).
    val_expr = pl.coalesce(
        pl.col("value_after_maturity_adj"),
        pl.col("value_after_haircut"),
    )
    cat = pl.col("_coll_category")
    is_flagged = pl.col("_is_airb_model_collateral")
    is_unflagged = ~is_flagged

    def _split_aggs(base_alias: str, value: pl.Expr, value_filter: pl.Expr) -> list[pl.Expr]:
        return [
            value.filter(value_filter & is_unflagged).sum().alias(f"{base_alias}_n"),
            value.filter(value_filter & is_flagged).sum().alias(f"{base_alias}_a"),
        ]

    # Build per-category effectively_secured aggregates for Art. 231 waterfall
    waterfall_aggs: list[pl.Expr] = []
    for cat_values, _lgds_key, suffix in WATERFALL_ORDER:
        waterfall_aggs.extend(
            _split_aggs(f"_e{suffix}", pl.col("effectively_secured"), cat.is_in(cat_values))
        )

    # Per-category MARKET-value aggregates, metric -> (category, carrier). These
    # mirror the ``_adj_*`` set one-for-one through the same multi-level blend but
    # sum the pre-haircut ``market_value``, and are pure reporting carriers —
    # nothing in engine/ consumes them.
    #
    # PS1/26 Annex II col 0190 (likewise 0180/0200/0210): "Where exposures are
    # subject to the Foundation Collateral Method … the adjusted value of
    # collateral Ci … Where exposures are subject to the AIRB approach, the amount
    # to be reported shall be the estimated market value." CRR Annex II cols
    # 0150-0210 make the same split on whether own LGD estimates are used. The
    # ``_adj_*`` twins serve the Foundation limb; these serve the AIRB limb, which
    # the adjusted basis understates wherever a supervisory haircut applies (40%
    # on real estate under Basel 3.1, 0% under CRR).
    market_value_carriers = {
        "_mv_fin": ("financial", "collateral_financial_market_value"),
        "_mv_cash": ("cash", "collateral_cash_market_value"),
        "_mv_re": ("real_estate", "collateral_re_market_value"),
        "_mv_rec": ("receivables", "collateral_receivables_market_value"),
        "_mv_oth": ("other_physical", "collateral_other_physical_market_value"),
        "_mv_li": ("life_insurance", "collateral_life_insurance_market_value"),
    }
    market_value_aggs: list[pl.Expr] = []
    for metric, (category, _) in market_value_carriers.items():
        market_value_aggs.extend(_split_aggs(metric, pl.col("market_value"), cat == category))

    all_coll = (
        annotated.with_columns(
            beneficiary_level_expr().alias("_level"),
        )
        .group_by(["_level", "beneficiary_reference"])
        .agg(
            _split_aggs("_cv", val_expr, is_eligible)
            # The netted-deposit part of ``_cv`` (CRR Art. 219): same value, same
            # eligibility, same blend below — so it can never exceed ``_cv``.
            + _split_aggs("_cv_net", val_expr, is_eligible & pl.col("_is_on_bs_netting"))
            + _split_aggs("_mv", pl.col("market_value"), is_eligible)
            # The Art. 207 / Art. 199-gated adjusted value (see the gate above).
            + _split_aggs("_adj_fin", pl.col("_adjusted_value_fcm"), cat == "financial")
            + _split_aggs("_adj_cash", pl.col("_adjusted_value_fcm"), cat == "cash")
            + _split_aggs("_adj_re", pl.col("_adjusted_value_fcm"), cat == "real_estate")
            + _split_aggs("_adj_rec", pl.col("_adjusted_value_fcm"), cat == "receivables")
            + _split_aggs("_adj_oth", pl.col("_adjusted_value_fcm"), cat == "other_physical")
            + market_value_aggs
            + waterfall_aggs
        )
    )

    _wf_suffixes = [suffix for _, _, suffix in WATERFALL_ORDER]
    # The market-value metrics allocate on a POOL-AGNOSTIC basis (see
    # ``_pool_agnostic_metrics`` below); every other metric keeps the
    # pool-gated allocation that drives LGD / EAD.
    _pool_agnostic_metrics = list(market_value_carriers)
    _metrics = (
        ["_cv", "_cv_net", "_mv", "_adj_fin", "_adj_cash", "_adj_re", "_adj_rec", "_adj_oth"]
        + _pool_agnostic_metrics
        + [f"_e{s}" for s in _wf_suffixes]
    )
    # Each metric has both _n (non-AIRB pool) and _a (AIRB pool) variants in the
    # aggregated frame; the level suffix (_d/_f/_c) is appended on rename below.
    _agg = [f"{m}_{p}" for m in _metrics for p in ("n", "a")]

    # Split the small aggregated result for per-level joins
    coll_direct = (
        all_coll.filter(pl.col("_level") == "direct")
        .drop("_level")
        .rename({c: f"{c}_d" for c in _agg})
    )
    coll_facility = (
        all_coll.filter(pl.col("_level") == "facility")
        .drop("_level")
        .rename({c: f"{c}_f" for c in _agg})
    )
    coll_counterparty = (
        all_coll.filter(pl.col("_level") == "counterparty")
        .drop("_level")
        .rename({c: f"{c}_c" for c in _agg})
    )

    # --- Join direct + counterparty levels to exposures ---
    exposures = exposures.join(
        coll_direct,
        left_on="exposure_reference",
        right_on="beneficiary_reference",
        how="left",
    )

    # Facility level: cascade collateral over each exposure's full ancestor set
    # so a pledge at any ancestor facility (parent, grandparent, ... root) flows
    # pro-rata to every descendant exposure (CRR Art. 230-231 pooling over the
    # facility subtree). Produces pre-weighted, ancestor-summed ``{m}_{p}_f``
    # columns that ``_sum6`` adds in directly (the pro-rata weight is already
    # baked in, so no further ``_fw`` multiply is needed).
    _stranded = ("_cv",) if resolved_pack.feature("output_floor") else ()  # S-TREA E*, P1.474
    exposures = _cascade_facility_collateral(
        exposures, coll_facility, _metrics, _pool_agnostic_metrics, _stranded
    )

    exposures = exposures.join(
        coll_counterparty,
        left_on="counterparty_reference",
        right_on="beneficiary_reference",
        how="left",
    ).join(
        cp_ead_totals,
        on="counterparty_reference",
        how="left",
    )

    # --- Fill nulls + counterparty pro-rata weights ---
    # Facility ``{c}_f`` columns are already filled + pre-weighted by
    # ``_cascade_facility_collateral``; only the direct (``_d``) and
    # counterparty (``_c``) families plus the CP EAD totals need filling here.
    fill_exprs = []
    for sfx in ["d", "c"]:
        for c in _agg:
            fill_exprs.append(pl.col(f"{c}_{sfx}").fill_null(0.0))
    fill_exprs.extend(
        [
            pl.col("_cp_ead_total").fill_null(0.0),
            pl.col("_cp_ead_total_airb").fill_null(0.0),
            pl.col("_cp_ead_total_non_airb").fill_null(0.0),
        ]
    )
    exposures = exposures.with_columns(fill_exprs)

    # Pool-aware counterparty pro-rata weights. ``_is_airb_pool`` was tagged on
    # exposures in ``apply_collateral`` via ``airb_lgd_preserved_expr``; weights
    # bake in the pool-match gate so non-matching pools always contribute zero.
    in_airb = pl.col("_is_airb_pool").fill_null(False)
    in_non_airb = ~in_airb
    # Pro-rata weights use ead_for_crm (CRR Art. 223(4) / PS1/26 Art. 223(4):
    # off-BS items at CCF=100% for CRM allocation purposes), so the share
    # an exposure receives of a CP collateral pool is proportional to its full
    # pre-CCF basis rather than its post-CCF EAD.
    # ``_cw_n_all`` is the pool-AGNOSTIC counterparty weight used by the
    # market-value reporting carriers only: it drops the ``in_non_airb`` gate and
    # shares over the whole counterparty population (``_cp_ead_total``) rather
    # than the non-AIRB sub-pool. Dropping the gate while keeping the sub-pool
    # denominator would allocate the pledge in full to BOTH pools; sharing on
    # ``_cp_ead_total`` keeps it conserved. See ``_sum6_pool_agnostic``.
    # The shares are sized on ``_crm_pool_basis`` (``ead_for_crm``, 0 on a
    # CCR-engine row) — the basis the totals were built on, so they still sum
    # to one over a counterparty's lending rows.
    pool_basis = pl.col(CRM_POOL_BASIS)
    exposures = exposures.with_columns(
        [
            pl.when(in_non_airb & (pl.col("_cp_ead_total_non_airb") > 0))
            .then(pool_basis / pl.col("_cp_ead_total_non_airb"))
            .otherwise(pl.lit(0.0))
            .alias("_cw_n"),
            pl.when(pl.col("_cp_ead_total") > 0)
            .then(pool_basis / pl.col("_cp_ead_total"))
            .otherwise(pl.lit(0.0))
            .alias("_cw_n_all"),
            pl.when(in_airb & (pl.col("_cp_ead_total_airb") > 0))
            .then(pool_basis / pl.col("_cp_ead_total_airb"))
            .otherwise(pl.lit(0.0))
            .alias("_cw_a"),
            in_airb.cast(pl.Float64).alias("_airb_match"),
        ]
    )

    # --- Combine all levels for EAD + LGD ---
    # Non-AIRB-flagged collateral (``_n`` family) flows to non-AIRB-pool
    # exposures: facility via the ancestor cascade (``_n_f`` pre-weighted) and
    # counterparty via the ``_cw_n`` weight (both gated to that pool); direct
    # unflagged is unconditional (1:1, no pro-rata). AIRB-flagged collateral
    # (``_a`` family) flows only to AIRB-pool exposures — facility via the
    # cascade (``_a_f``), counterparty via ``_cw_a``, and direct gated by
    # ``_airb_match``. Direct flagged collateral on a non-AIRB exposure is a
    # data-quality issue surfaced as CRM006 by the validation pass.
    def _direct_terms(metric: str) -> pl.Expr:
        # A direct pledge reaches its own exposure, unless that exposure is a
        # CCR-engine row (``_crm_pool_member`` 0.0, review CL-04 / CC-07).
        return (pl.col(f"{metric}_n_d") + pl.col(f"{metric}_a_d") * pl.col("_airb_match")) * pl.col(
            CRM_POOL_MEMBER
        )

    def _sum6(metric: str) -> pl.Expr:
        # Facility terms (``_f``) are already pro-rata-weighted and summed over
        # the exposure's ancestor facilities by ``_cascade_facility_collateral``,
        # so they enter the blend without a further weight multiply.
        return (
            _direct_terms(metric)
            + pl.col(f"{metric}_n_f")
            + pl.col(f"{metric}_a_f")
            + pl.col(f"{metric}_n_c") * pl.col("_cw_n")
            + pl.col(f"{metric}_a_c") * pl.col("_cw_a")
        )

    # POOL-AGNOSTIC blend, for the market-value reporting carriers only. Same six
    # terms and the same flagged (``_a``) weights — flagged collateral is in the
    # firm's internal LGD model and still never reaches a non-AIRB exposure — but
    # the two UNFLAGGED indirect terms share over the whole population instead of
    # the non-AIRB sub-pool: ``_cw_n_all`` at counterparty level, and at facility
    # level the ``{m}_n_f`` column, which ``_cascade_facility_collateral`` has
    # already pre-weighted with the all-descendants subtree weight for exactly
    # these metrics. Direct (``_n_d``) is unconditional on both blends.
    # PS1/26 Art. 169A(1)-(2): recognition is an institution-level election, so an
    # A-IRB row reports collateral pledged against it whether or not that pledge
    # moved the modelled LGD. The Foundation election is applied below.
    def _sum6_pool_agnostic(metric: str) -> pl.Expr:
        return (
            _direct_terms(metric)
            + pl.col(f"{metric}_n_f")
            + pl.col(f"{metric}_a_f")
            + pl.col(f"{metric}_n_c") * pl.col("_cw_n_all")
            + pl.col(f"{metric}_a_c") * pl.col("_cw_a")
        )

    combine_exprs = [
        _sum6("_cv").alias("collateral_adjusted_value"),
        _sum6("_cv_net").alias("on_bs_netting_adjusted_value"),
        _sum6("_mv").alias("collateral_market_value"),
        _sum6("_adj_fin").alias("collateral_financial_value"),
        _sum6("_adj_cash").alias("collateral_cash_value"),
        _sum6("_adj_re").alias("collateral_re_value"),
        _sum6("_adj_rec").alias("collateral_receivables_value"),
        _sum6("_adj_oth").alias("collateral_other_physical_value"),
    ]
    # RD-5 / PS1/26 Art. 169A(1)-(2): recognition of collateral in LGD estimates is
    # an institution-level ELECTION, so the AIRB market-value limb of Annex II cols
    # 0180-0210 (RD-1) is only open to an A-IRB row whose modelled LGD actually
    # stands. ``_is_airb_pool`` IS ``airb_lgd_preserved_expr`` materialised on the
    # frame, so reading it here keeps this gate and the pool definition on one
    # expression: an A-IRB row loses the market-value limb exactly when that
    # expression says its modelled LGD does not survive — the firm elected the
    # Foundation Collateral Method, or Art. 169B insufficient-data drops the row
    # back to the supervisory formula. Both cases report through the ``_adj_*``
    # twins instead. Non-A-IRB rows (FIRB / SA / slotting) are unaffected.
    _mv_limb_open = in_airb | (pl.col("approach") != ApproachType.AIRB.value)
    for _mv_metric, (_, _mv_carrier) in market_value_carriers.items():
        combine_exprs.append(
            pl.when(_mv_limb_open)
            .then(_sum6_pool_agnostic(_mv_metric))
            .otherwise(pl.lit(0.0))
            .alias(_mv_carrier)
        )
    # S-TREA as if no IRB permission (P1.474): an SA run shares a no-non-AIRB pool's
    # unflagged pledge over its members, so the S-TREA E* does (else the gated blend does).
    for _m in _stranded:
        _cp_share = pl.col(f"{_m}_n_c") * pl.col("_cw_n_all")
        _cp_stranded = pl.when(pl.col("_cp_ead_total_non_airb") > 0).then(0.0).otherwise(_cp_share)
        combine_exprs.append(
            (_sum6(_m) + pl.col(f"{_m}_s_f") + _cp_stranded).alias(SA_EQUIVALENT_COLLATERAL)
        )
    # Per-category effectively_secured after multi-level combination
    for suffix in _wf_suffixes:
        combine_exprs.append(_sum6(f"_e{suffix}").alias(f"_eff_{suffix}_a"))
    exposures = exposures.with_columns(combine_exprs)

    # Per-type minimum collateralisation thresholds (CRR Art. 230)
    # Art. 230 requires the threshold to apply per collateral type, not across
    # the combined non-financial pool.  Each type (real_estate, other_physical)
    # must independently meet its 30% threshold to be eligible for LGDS
    # reduction.  Financial, covered_bond, and receivables have no threshold.
    #
    # PS1/26 Art. 230(1) replaces the CRR step-function with a continuous LGD*
    # formula and removes the C* / C** thresholds entirely — under Basel 3.1
    # any positive eligible non-financial collateral is recognised at LGDS.
    if resolved_pack.feature("firb_min_collateralisation_threshold_applies"):
        # CRM022 diagnoses the drop, from ``CRMProcessor`` after the crm_exit
        # materialisation — see ``min_collateralisation.py`` for why not here.
        _min_thresholds = lookup_float_map(resolved_pack.lookup("min_collateralisation_thresholds"))
        nf_threshold_exprs = []
        for suffix in _wf_suffixes:
            if suffix not in MIN_COLLATERALISATION_CATEGORIES:
                continue  # No threshold for fin/cb/rec
            threshold_key, raw_col, _label = MIN_COLLATERALISATION_CATEGORIES[suffix]
            threshold = _min_thresholds[threshold_key]
            if threshold <= 0:
                continue
            col_name = f"_eff_{suffix}_a"
            # Art. 230 minimum-collateralisation threshold uses E with CCF=100%
            # per Art. 223(4) — the threshold is a fraction of the pre-CCF basis.
            nf_threshold_exprs.append(
                pl.when(below_min_collateralisation_expr(raw_col, threshold))
                .then(pl.lit(0.0))
                .otherwise(pl.col(col_name))
                .alias(col_name)
            )
        if nf_threshold_exprs:
            exposures = exposures.with_columns(nf_threshold_exprs)

    # --- Art. 231 sequential fill (waterfall) ---
    # Allocate from lowest LGDS to highest. Each category absorbs up to
    # min(category_total, remaining_exposure). Uses the cumulative-cap
    # trick: es_i = min(cum_through_i, EAD) - min(cum_through_i-1, EAD).
    # EAD here is ead_for_crm (CCF=100% basis per Art. 223(4)) — the
    # actual post-CCF EAD is recoupled later for SA via effective_ccf.
    ead = pl.col("ead_for_crm")
    cum = pl.lit(0.0)
    es_exprs: list[pl.Expr] = []
    for suffix in _wf_suffixes:
        prev_cum = cum
        cum = cum + pl.col(f"_eff_{suffix}_a")
        es_i = pl.min_horizontal(cum, ead) - pl.min_horizontal(prev_cum, ead)
        es_exprs.append(es_i.alias(f"_es_{suffix}"))

    total_secured_expr = pl.min_horizontal(cum, ead)

    # Blended lgd_secured = sum(lgds_i * es_i) / total_secured
    # CRR Art. 230 Table 5: subordinated exposures use higher LGDS for the
    # secured portion (receivables 65%, RE 65%, other physical 70%).
    # Basel 3.1 Art. 230(2) removes the subordinated LGDS column entirely.
    _has_seniority = "seniority" in exposure_schema.names()
    _build_sub = overcollateralisation_step_function and _has_seniority

    lgd_num = pl.lit(0.0)
    lgd_num_sub = pl.lit(0.0) if _build_sub else None
    for _, lgds_key, suffix in WATERFALL_ORDER:
        es_col = pl.col(f"_es_{suffix}")
        lgd_num = lgd_num + pl.lit(lgds[lgds_key]) * es_col
        if _build_sub:
            sub_lgds = lgd_values.get(f"{lgds_key}_subordinated", lgd_values[lgds_key])
            lgd_num_sub = lgd_num_sub + pl.lit(sub_lgds) * es_col

    if _build_sub:
        is_sub = (
            pl.col("seniority").fill_null("").str.to_lowercase().is_in(["subordinated", "junior"])
        )
        lgd_num_final = pl.when(is_sub).then(lgd_num_sub).otherwise(lgd_num)
    else:
        lgd_num_final = lgd_num

    # Compute sequential allocations, then total + lgd_secured
    exposures = exposures.with_columns(es_exprs)
    exposures = exposures.with_columns(
        [
            total_secured_expr.alias("total_collateral_for_lgd"),
            pl.when(total_secured_expr > 0)
            .then(lgd_num_final / total_secured_expr)
            .otherwise(pl.lit(lgd_unsecured))
            .alias("lgd_secured"),
        ]
    )

    # --- Drop intermediate allocation columns ---
    # Preserve _es_* columns (renamed to crm_alloc_*) for the A-IRB blended
    # LGD floor (Art. 164(4)(c)).  These encode the dollar amount of EAD
    # absorbed by each collateral category in the Art. 231 waterfall.
    drop_cols = (
        [f"{c}_{sfx}" for sfx in ["d", "f", "c"] for c in _agg]
        + [f"{m}_s_f" for m in _stranded]
        + [
            "_cp_ead_total",
            "_cp_ead_total_airb",
            "_cp_ead_total_non_airb",
            "_cw_n",
            "_cw_n_all",
            "_cw_a",
            "_airb_match",
            "_is_airb_pool",
            CRM_POOL_BASIS,
            CRM_POOL_MEMBER,
        ]
        + [f"_eff_{s}_a" for s in _wf_suffixes]
    )
    exposures = exposures.drop(drop_cols)
    exposures = exposures.rename({f"_es_{s}": CRM_ALLOC_COLUMNS[s] for s in _wf_suffixes})

    # --- Apply EAD reduction + determine seniority-based LGDU ---
    # Supervisory LGDU for unsecured portion: FSE-aware under Basel 3.1
    # (Art. 161(1)(a) vs (aa))
    if _has_fse_col:
        supervisory_lgdu_expr = (
            pl.when(pl.col("cp_is_financial_sector_entity").fill_null(False))
            .then(pl.lit(lgd_unsecured_fse))
            .otherwise(pl.lit(lgd_unsecured))
        )
    else:
        supervisory_lgdu_expr = pl.lit(lgd_unsecured)

    # --- Determine which AIRB exposures use the Foundation formula ---
    # Art. 169A/169B (Basel 3.1 only): AIRB exposures may use the Foundation
    # Collateral Method formula under two scenarios:
    #   (1) Foundation election: firm opts for FCM instead of LGD Modelling
    #   (2) Art. 169B fallback: insufficient data → FCM formula with own LGDU
    # Under CRR, AIRB is free-form — own LGD always kept unchanged.
    _has_lgd_unsecured_col = "lgd_unsecured" in entry_schema_names
    schema_names = entry_schema_names

    airb_method = config.airb_collateral_method
    is_airb = pl.col("approach") == ApproachType.AIRB.value

    # ``_airb_uses_formula`` is the negation of the LGD-preserved condition:
    # AIRB rows that fall back to the supervisory formula under Foundation
    # election or Art. 169B insufficient-data fallback.
    _airb_uses_formula = is_airb & ~airb_lgd_preserved_expr(
        config, schema_names, pack=resolved_pack
    )
    # Art. 169B(2)(c): use firm's own unsecured LGD when LGD-modelling falls back
    _airb_own_lgdu = (
        airb_collateral_method_applies and airb_method == AIRBCollateralMethod.LGD_MODELLING
    )

    # Combined condition: FIRB OR qualifying AIRB exposures use the formula
    _uses_formula = (pl.col("approach") == ApproachType.FIRB.value) | _airb_uses_formula

    # Build per-exposure LGDU expression
    # For AIRB Art. 169B: LGDU = own lgd_unsecured (Art. 169B(2)(c))
    # For FIRB and AIRB Foundation: LGDU = supervisory value
    is_subordinated = pl.col("seniority").str.to_lowercase().is_in(["subordinated", "junior"])

    if _airb_own_lgdu and _has_lgd_unsecured_col:
        # Art. 169B: AIRB exposures with insufficient data use own lgd_unsecured,
        # falling back to lgd_pre_crm if lgd_unsecured not provided.
        own_lgdu = pl.coalesce(pl.col("lgd_unsecured"), pl.col("lgd_pre_crm"))
        lgdu_expr = (
            pl.when(is_subordinated)
            .then(pl.lit(lgd_subordinated))
            .when(_airb_uses_formula)
            .then(own_lgdu)
            .otherwise(supervisory_lgdu_expr)
        )
    else:
        lgdu_expr = (
            pl.when(is_subordinated).then(pl.lit(lgd_subordinated)).otherwise(supervisory_lgdu_expr)
        )

    # SA EAD reduction (CRR Art. 228(1) / PS1/26 Art. 228(1)) with the
    # CRR Art. 223(5) FCCM exposure-side gross-up:
    #   E*  = max(0, ead_for_crm × (1 + HE) − collateral_adjusted_value)
    #   EAD = E* × CCF_actual   (i.e. × effective_ccf for blended rows)
    # The CCF is applied to E*, not to the pre-collateral nominal — this is
    # the regulatorily mandated ordering and reverses the previous
    # implementation (which netted collateral against post-CCF ead_gross).
    # Part Two of the CRM decision tree and Art. 166C(2) require the FCCM for
    # recognised financial collateral on a Basel 3.1 slotting exposure even
    # when the firm's SA book elects the Simple Method. The pool already
    # enforces instrument eligibility, attestation, currency, maturity and
    # allocation. Formula IRB recognises this collateral in LGD instead.
    e_for_lgd_star = lgd_star_exposure_basis_expr(
        has_volatility_haircut="exposure_volatility_haircut" in entry_schema_names
    )
    exposures = exposures.with_columns(
        *fccm_exposure_exprs(
            e_for_lgd_star,
            apply_to_slotting=resolved_pack.feature("slotting_fccm_adjusts_exposure"),
        ),
        lgdu_expr.alias("lgd_unsecured"),
    )

    # --- Calculate LGD post-CRM + audit ---
    # LGD* formula (Art. 230/231) applies to FIRB and qualifying AIRB exposures.
    # Non-qualifying AIRB and SA keep lgd_pre_crm.
    #
    # CRR Art. 223(4) / PS1/26 Art. 223(4): the exposure value E used in the
    # LGD* formula is the CCF=100% basis (ead_for_crm) for off-balance-sheet
    # items, NOT the post-CCF EAD.  For pure on-BS rows ead_for_crm == ead_gross.
    #
    # PS1/26 Art. 230(1) / CRR Art. 228(2) (P1.272): the exposure basis is
    # grossed up by its own volatility haircut HE — E' = E(1 + HE) — so
    #   LGD* = (LGDS · min(C, E') + LGDU · max(0, E' - C)) / E'.
    # HE (exposure_volatility_haircut, Art. 223(5)) is non-zero only for SFT rows
    # lending out a debt security, so the HE factor == 1 for every other row and
    # E' == E; the SFT-FCCM path is unaffected (it emits E* directly).
    # ``e_for_lgd_star`` is built above from ``lgd_star_exposure_basis_expr``.
    lgd_star_expr = (
        (
            pl.col("lgd_secured")
            * pl.col("total_collateral_for_lgd").clip(upper_bound=e_for_lgd_star)
        )
        + (
            pl.col("lgd_unsecured")
            * (e_for_lgd_star - pl.col("total_collateral_for_lgd")).clip(lower_bound=0)
        )
    ) / e_for_lgd_star

    exposures = exposures.with_columns(
        [
            pl.when(
                _uses_formula
                & (pl.col("ead_for_crm") > 0)
                & (pl.col("total_collateral_for_lgd") > 0)
            )
            .then(lgd_star_expr)
            .when(_uses_formula & (pl.col("ead_for_crm") > 0))
            .then(pl.col("lgd_unsecured"))
            .otherwise(pl.col("lgd_pre_crm"))
            .alias("lgd_post_crm"),
            # collateral_coverage_pct is the C/E ratio used for the Art. 230
            # threshold tests, so it also uses ead_for_crm.
            pl.when(pl.col("ead_for_crm") > 0)
            .then(
                pl.col("total_collateral_for_lgd").clip(upper_bound=pl.col("ead_for_crm"))
                / pl.col("ead_for_crm")
                * 100
            )
            .otherwise(pl.lit(0.0))
            .alias("collateral_coverage_pct"),
        ]
    )

    return exposures


def _cascade_facility_collateral(
    exposures: pl.LazyFrame,
    coll_facility: pl.LazyFrame,
    metrics: list[str],
    pool_agnostic_metrics: list[str],
    stranded_metrics: tuple[str, ...] = (),
) -> pl.LazyFrame:
    """Distribute facility-level collateral over each exposure's ancestor set.

    Supports nested facility hierarchies: collateral pledged at *any* ancestor
    facility ``F`` (immediate parent, grandparent, ... root) flows pro-rata to
    every descendant exposure, shared by ``ead_for_crm`` across ``F``'s whole
    subtree (CRR Art. 230-231 pooling). Membership comes from the
    ``ancestor_facilities`` list column (parent + all ancestors incl. self).

    For every (exposure, ancestor facility) pair the exposure receives
    ``ead_for_crm / subtree_ead[F, pool]`` of ``F``'s pooled facility
    collateral; contributions are summed across ancestor levels, so a pledge at
    the grandparent and one at the direct parent stack.

    Three weights, one per (pool, basis) combination:

    - ``_w_a`` — FLAGGED (``is_airb_model_collateral``) collateral, shared over
      the AIRB-pool subtree only, so collateral built into the firm's internal
      LGD model never reaches a non-AIRB exposure (CRR Art. 181 / Basel 3.1
      Art. 169A). Applies to every metric.
    - ``_w_n`` — UNFLAGGED collateral for the metrics that drive LGD / EAD:
      shared over the non-AIRB subtree and zeroed for AIRB-pool members, so
      unflagged collateral never leaks into the AIRB pool. Unchanged.
    - ``_w_n_all`` — UNFLAGGED collateral for ``pool_agnostic_metrics`` (the
      market-value reporting carriers): no pool gate, shared over the WHOLE
      subtree. Sharing on the all-descendants total is what conserves the
      pledge — the shares over a subtree sum to exactly one pledge — whereas
      dropping the gate while keeping the non-AIRB denominator would allocate
      it in full to both pools. PS1/26 Art. 169A(1)-(2): recognition is an
      institution-level election, so the pledge is reported against every
      exposure it secures.

    Returns ``exposures`` with one ``{metric}_n_f`` and ``{metric}_a_f`` column
    per metric, each already pro-rata-weighted and ancestor-summed (so the
    ``_sum6`` family adds them in without a further weight multiply); for a
    ``pool_agnostic_metrics`` entry the ``_n_f`` column carries ``_w_n_all``
    rather than ``_w_n``. Reduces exactly to the legacy single-level allocation
    when every ``ancestor_facilities`` is its ``[parent]``. Each
    ``stranded_metrics`` entry adds ``{metric}_s_f``: its UNFLAGGED collateral at
    the ancestors with no non-AIRB member, which ``_w_n`` gives no one, shared on
    ``_w_n_all`` (the Basel 3.1 S-TREA E*, ``engine/crm/sa_equivalent.py``).
    """
    agg_cols = [f"{m}_{p}_f" for m in metrics for p in ("n", "a")]
    agg_cols += [f"{m}_s_f" for m in stranded_metrics]
    pool_gated = [m for m in metrics if m not in set(pool_agnostic_metrics)]

    # (exposure, ancestor facility) edge list with pool flag + EAD basis.
    edges = (
        exposures.select(
            "exposure_reference",
            # The loan-table pooling basis (0 on a CCR-engine row), named as the
            # EAD basis the weights below are sized on.
            pl.col(CRM_POOL_BASIS).alias("ead_for_crm"),
            pl.col("_is_airb_pool").fill_null(False).alias("_pool"),
            "ancestor_facilities",
        )
        .explode("ancestor_facilities")
        .rename({"ancestor_facilities": "_anc_fac"})
        .filter(pl.col("_anc_fac").is_not_null())
    )

    # Subtree EAD per ancestor facility (over ALL descendant exposures): one
    # total per pool for the gated weights, plus the whole-subtree total for the
    # pool-agnostic weight.
    subtree = edges.group_by("_anc_fac").agg(
        pl.col("ead_for_crm").filter(pl.col("_pool")).sum().alias("_sub_airb"),
        pl.col("ead_for_crm").filter(~pl.col("_pool")).sum().alias("_sub_non_airb"),
        pl.col("ead_for_crm").sum().alias("_sub_all"),
    )

    contrib = (
        edges.join(
            coll_facility,
            left_on="_anc_fac",
            right_on="beneficiary_reference",
            how="inner",
        )
        .join(subtree, on="_anc_fac", how="left")
        .with_columns(
            pl.when(~pl.col("_pool") & (pl.col("_sub_non_airb") > 0))
            .then(pl.col("ead_for_crm") / pl.col("_sub_non_airb"))
            .otherwise(pl.lit(0.0))
            .alias("_w_n"),
            pl.when(pl.col("_sub_all") > 0)
            .then(pl.col("ead_for_crm") / pl.col("_sub_all"))
            .otherwise(pl.lit(0.0))
            .alias("_w_n_all"),
            pl.when(pl.col("_pool") & (pl.col("_sub_airb") > 0))
            .then(pl.col("ead_for_crm") / pl.col("_sub_airb"))
            .otherwise(pl.lit(0.0))
            .alias("_w_a"),
        )
        .with_columns(
            [(pl.col(f"{m}_n_f") * pl.col("_w_n")).alias(f"{m}_n_f") for m in pool_gated]
            + [
                (pl.col(f"{m}_n_f") * pl.col("_w_n_all")).alias(f"{m}_n_f")
                for m in pool_agnostic_metrics
            ]
            + [(pl.col(f"{m}_a_f") * pl.col("_w_a")).alias(f"{m}_a_f") for m in metrics]
            + [
                pl.when(pl.col("_sub_non_airb") > 0)
                .then(0.0)
                .otherwise(pl.col(f"{m}_n_f") * pl.col("_w_n_all"))
                .alias(f"{m}_s_f")
                for m in stranded_metrics
            ]
        )
        .group_by("exposure_reference")
        .agg([pl.col(c).sum() for c in agg_cols])
    )

    return exposures.join(contrib, on="exposure_reference", how="left").with_columns(
        [pl.col(c).fill_null(0.0) for c in agg_cols]
    )
