"""
IRB calculation transforms over Polars LazyFrames and expressions.

Plain typed functions implementing the IRB RWA pipeline — approach
classification, F-IRB supervisory LGD, the maturity priority chain, PD/LGD
floors, correlation, capital requirement (K), maturity adjustment, RWA,
expected loss, defaulted treatment, post-model adjustments, EL
shortfall/excess and guarantee substitution. ``IRBCalculator`` composes them
via ``LazyFrame.pipe``; tests call them directly.

Uses pure Polars expressions with polars-normal-stats for statistical
functions, enabling full lazy evaluation, query optimization, and streaming.

Pipeline position:
    CRMProcessor -> IRBCalculator -> Aggregation

Usage:
    import polars as pl
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.engine.irb.transforms import (
        apply_all_formulas,
        apply_firb_lgd,
        classify_approach,
        prepare_columns,
        restore_own_irb_exposure_value,
    )

    config = CalculationConfig.crr(reporting_date=date(2024, 12, 31))
    result = (
        lf.pipe(classify_approach, config)
        .pipe(apply_firb_lgd, config)
        .pipe(prepare_columns, config)
        .pipe(restore_own_irb_exposure_value)  # P1.398: before the formulas
        .pipe(apply_all_formulas, config)
    )

References:
- CRR Art. 153-154: IRB risk weight functions
- CRR Art. 161: F-IRB supervisory LGD
- CRR Art. 162-163: Maturity and PD floors
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.domain.branch_reasons import IRB_LGD_BRANCH_REASON, IrbLgdReason
from rwa_calc.domain.enums import ApproachType, RiskType
from rwa_calc.engine.branch_reason import BranchCase, decide
from rwa_calc.engine.irb.adjustments import (
    apply_defaulted_treatment as _apply_defaulted_treatment,
)
from rwa_calc.engine.irb.adjustments import (
    apply_post_model_adjustments as _apply_post_model_adjustments,
)
from rwa_calc.engine.irb.adjustments import (
    compute_el_shortfall_excess as _compute_el_shortfall_excess,
)
from rwa_calc.engine.irb.formulas import (
    _lgd_floor_blended_expression,
    _lgd_floor_expression,
    _lgd_floor_expression_with_collateral,
    _pd_floor_expression,
    _polars_capital_k_expr,
    ensure_dilution_subtype_column,
    firb_supervisory_lgd_values,
    risk_weight_function_correlation_expr,
    risk_weight_function_maturity_adjustment_expr,
)
from rwa_calc.engine.irb.guarantee import (
    apply_guarantee_substitution as _apply_guarantee_substitution,  # noqa: E501
)
from rwa_calc.engine.irb.guarantee import (
    restore_own_irb_exposure_value as _restore_own_irb_exposure_value,
)
from rwa_calc.engine.thresholds import regulatory_threshold
from rwa_calc.engine.utils import (
    exact_fractional_years_expr as _exact_fractional_years_expr,
)
from rwa_calc.rulebook import RulepackV0
from rwa_calc.rulebook.compile import scalar_value

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


# =============================================================================
# MODULE CONSTANTS
# =============================================================================

# Repeated audit-string fragment (S1192).
_AUDIT_LGD_LABEL = "%, LGD="


# =============================================================================
# SETUP / CLASSIFICATION TRANSFORMS
# =============================================================================


def classify_approach(lf: pl.LazyFrame, config: CalculationConfig) -> pl.LazyFrame:
    """
    Classify exposures as F-IRB or A-IRB.

    Adds columns:
    - approach: The IRB approach (foundation_irb or advanced_irb)
    - is_airb: Boolean flag for A-IRB exposures

    Args:
        lf: IRB exposures frame
        config: Calculation configuration

    Returns:
        LazyFrame with approach classification
    """
    lf = ensure_columns(
        lf,
        {"approach": ColumnSpec(pl.String, default=ApproachType.FIRB.value, required=False)},
    )
    return lf.with_columns(
        [
            (pl.col("approach") == ApproachType.AIRB.value).alias("is_airb"),
        ]
    )


@cites("CRR Art. 161")
@cites("PS1/26, paragraph 161")
def apply_firb_lgd(
    lf: pl.LazyFrame, config: CalculationConfig, *, pack: ResolvedRulepack | None = None
) -> pl.LazyFrame:
    """
    Apply F-IRB supervisory LGD for Foundation IRB exposures.

    CRR Art. 161(1)(a): Senior unsecured 45%, subordinated 75%
    Basel 3.1 Art. 161(1)(a)/(aa): FSE senior 45%, non-FSE senior 40%, sub 75%

    FSE status is ``cp_is_financial_sector_entity`` as the classifier left it —
    the effective status, which under Basel 3.1 includes an obligor flagged for
    the Art. 153(2) multiplier (``classify.subtypes.derive_effective_fse_status``;
    PS1/26 IRB Part rule 1.3).

    For F-IRB exposures with collateral, the CRM processor calculates
    the effective LGD (lgd_post_crm) based on collateral type and coverage.
    This function uses lgd_post_crm as the input LGD for risk weight calculation.

    A-IRB exposures retain their own LGD estimates.

    Args:
        lf: IRB exposures frame
        config: Calculation configuration

    Returns:
        LazyFrame with F-IRB LGD applied
    """
    # Use framework-appropriate supervisory LGD values (rulepack-sourced).
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    lgd_table = firb_supervisory_lgd_values(resolved_pack)
    default_lgd = float(lgd_table["unsecured_senior"])
    sub_lgd = float(lgd_table["subordinated"])

    # PRA PS1/26 / CRR Art. 161(1)(e)/(f)/(g): purchased-receivables sub-type LGDs.
    # Takes precedence over the seniority-based selector when populated.
    pr_senior_lgd = float(lgd_table["purchased_receivables_senior"])
    pr_sub_lgd = float(lgd_table["purchased_receivables_subordinated"])
    pr_dilution_lgd = float(lgd_table["dilution_risk"])

    # Under Basel 3.1, FSE senior unsecured = 45% (Art. 161(1)(a));
    # non-FSE = 40% (Art. 161(1)(aa)). Under CRR, all = 45% (no FSE split).
    if resolved_pack.feature("firb_fse_senior_lgd_split"):
        fse_lgd = float(lgd_table["unsecured_senior_fse"])
        default_lgd_expr = (
            pl.when(pl.col("cp_is_financial_sector_entity").fill_null(False))
            .then(pl.lit(fse_lgd))
            .otherwise(pl.lit(default_lgd))
        )
    else:
        default_lgd_expr = pl.lit(default_lgd)

    # Build the seniority-based supervisory LGD expression (used both as the
    # F-IRB fallback for null lgd and as the override base for purchased
    # receivables routing below).
    seniority_based_lgd_expr = (
        pl.when(pl.col("seniority").fill_null("senior").str.to_lowercase().str.contains("sub"))
        .then(pl.lit(sub_lgd))
        .otherwise(default_lgd_expr)
    )

    # Art. 161(1)(e)/(f)/(g) routing: when purchased_receivables_subtype is set
    # the engine MUST dispatch via the subtype (not via seniority), because
    # subordinated purchased receivables (100%) and dilution risk (100% B3.1
    # / 75% CRR) deviate from the standard subordinated (75%) and senior
    # (40%/45%) supervisory LGDs respectively.
    pr_subtype = pl.col("purchased_receivables_subtype")
    firb_lgd_expr = (
        pl.when(pr_subtype == "senior")
        .then(pl.lit(pr_senior_lgd))
        .when(pr_subtype == "subordinated")
        .then(pl.lit(pr_sub_lgd))
        .when(pr_subtype == "dilution_risk")
        .then(pl.lit(pr_dilution_lgd))
        .otherwise(seniority_based_lgd_expr)
    )

    # Guarantee the P1.215 A-IRB own-estimate LGD carrier exists as a typed null
    # so the coalesce below never errors on lending-only / direct-call frames
    # (it is a CCR_EXIT_EDGE-only column). ensure_columns uses pl.lit().cast() —
    # no fill_null — so the check-11 baseline is untouched.
    lf = ensure_columns(
        lf, {"ccr_modelled_lgd": ColumnSpec(pl.Float64, default=None, required=False)}
    )

    # The Art. 161(1)(e)-(g) subtype LGDs bind on BOTH IRB approaches for the
    # Art. 160(2)/(6) top-down population — they are not a Foundation-only rate:
    #   - CRR Art. 161(1) opens "Institutions shall use the following LGD values"
    #     with no approach qualifier, and Art. 161(2) is its only escape, open
    #     where the institution "can decompose its EL estimates for purchased
    #     corporate receivables into PDs and LGDs" reliably.
    #   - PS1/26 Art. 161(2)(a) is explicit the other way round: an institution
    #     using the Advanced IRB Approach "shall apply" points (e)/(f)/(g) of
    #     paragraph 1 where PD is determined under Art. 160(2)(a)/(b) or the
    #     first sentence of Art. 160(6).
    # A row carrying a subtype with no own AND no modelled LGD is by construction
    # that population: the decomposition escape presupposes an LGD estimate, so a
    # firm holding one supplies it and keeps it (CRR Art. 161(2) / PS1/26
    # Art. 161(2)(b)(i)-(ii)). Gating this on ``approach == FIRB`` let an A-IRB
    # row reach the generic senior-unsecured value — 45%/40% in place of the 100%
    # subordinated and 75%/100% dilution rates, i.e. anti-conservative.
    supervisory_subtype_applies = (
        pr_subtype.is_not_null() & pl.col("lgd").is_null() & pl.col("ccr_modelled_lgd").is_null()
    )

    # FIRB rows with a cleared LGD take the supervisory value (the FIRB
    # branch is checked first, so ``firb_clear_expr`` wins and the
    # coalesce never applies to them). A-IRB rows keep their own LGD;
    # a synthetic CCR/SFT A-IRB row carries it on ``ccr_modelled_lgd``
    # (P1.215) rather than the lending ``lgd``, so coalesce those before
    # the supervisory default-fill (CRR Art. 143 own-estimate LGD).
    #
    # Instrumented (Phase 3). VALUE EQUIVALENCE: the incumbent expression is
    # ``when(A | B).then(firb).otherwise(C)``. The two supervisory cases below
    # are exactly B then A — a partition of the same union, both yielding
    # ``firb`` — and the remaining cases plus ``otherwise`` all yield the same
    # ``C``. So no row changes value; the cases only record WHICH source
    # supplied it. See ``engine/branch_reason.py``.
    #
    # The last case is the point. ``C`` ends in ``fill_null(default_lgd)``, so a
    # row with no own estimate, no modelled LGD and no subtype is priced on the
    # senior-unsecured supervisory rate — a plausible number standing in for
    # absent data, with no signal. That row now lands on UNKNOWN_FALLBACK and
    # the pipeline exit raises BR001 against it.
    own_lgd_expr = pl.coalesce([pl.col("lgd"), pl.col("ccr_modelled_lgd")])
    unsourced_lgd_expr = own_lgd_expr.fill_null(default_lgd)
    is_firb_cleared = (pl.col("approach") == ApproachType.FIRB.value) & pl.col("lgd").is_null()
    lgd_value, lgd_reason = decide(
        (
            BranchCase(
                IrbLgdReason.SUPERVISORY_SUBTYPE, supervisory_subtype_applies, firb_lgd_expr
            ),
            BranchCase(IrbLgdReason.SUPERVISORY_FIRB, is_firb_cleared, firb_lgd_expr),
            BranchCase(IrbLgdReason.OWN_ESTIMATE, pl.col("lgd").is_not_null(), unsourced_lgd_expr),
            BranchCase(
                IrbLgdReason.CCR_MODELLED,
                pl.col("ccr_modelled_lgd").is_not_null(),
                unsourced_lgd_expr,
            ),
        ),
        otherwise=unsourced_lgd_expr,
        otherwise_reason=IrbLgdReason.UNKNOWN_FALLBACK,
        vocabulary=IrbLgdReason,
    )
    lf = lf.with_columns(lgd_value.alias("lgd"), lgd_reason.alias(IRB_LGD_BRANCH_REASON))

    # For lgd_input, use lgd_post_crm (from CRM processor).
    # This ensures collateral-adjusted LGD is used for F-IRB risk weight calculation.
    # Purchased-receivables sub-type LGDs (Art. 161(1)(e)/(f)/(g)) override the
    # CRM-derived lgd_post_crm because they are unsecured supervisory rates that
    # do not benefit from generic seniority/collateral adjustments.
    lgd_input_expr = (
        pl.when((pl.col("approach") == ApproachType.FIRB.value) & pr_subtype.is_not_null())
        .then(pl.col("lgd"))
        .when(pl.col("approach") == ApproachType.FIRB.value)
        .then(pl.col("lgd_post_crm"))
        .otherwise(pl.col("lgd"))
    )
    return lf.with_columns([lgd_input_expr.alias("lgd_input")])


@cites("CRR Art. 162(1)")
def prepare_columns(
    lf: pl.LazyFrame, config: CalculationConfig, *, pack: ResolvedRulepack | None = None
) -> pl.LazyFrame:
    """
    Ensure all required columns exist with defaults.

    Single schema check followed by one with_columns() for all defaults.

    Args:
        lf: IRB exposures frame
        config: Calculation configuration
        pack: Resolved rulepack (falls back to ``config`` when omitted) — supplies
            the maturity-treatment regime Features.

    Returns:
        LazyFrame with all required columns
    """
    # Maturity priority chain (highest wins) — see ``_build_maturity_exprs``:
    #   1. effective_maturity input populated → firm override, clipped [1 day, 5y]
    #   2. has_one_day_maturity_floor flag with a 2/2A value under one year →
    #      that value with a one-day minimum: max(residual, 1 day), or the B31
    #      revolving termination date (Art. 162(3) carve-out: daily-margined
    #      SFTs/derivatives/margin lending, self-liquidating trade). A MINIMUM,
    #      never a fixed 1/365; at >= 1y or no date the chain below wins.
    #   3. Basel 3.1 revolving + facility_termination_date (Art. 162(2A)(k))
    #   4. maturity_date standard derivation, clipped [1y, 5y]
    #   5. Fallback default 2.5y
    # The two CRR Art. 162(1) fixed F-IRB supervisory values are applied to the
    # base chain (4/3) but are superseded by the two explicit overrides above:
    # repo-style M = 0.5y always (regime Feature), and M = 2.5y for all other
    # F-IRB exposures under the Art. 143 election (config.firb_fixed_maturity).
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    # Guarantee the CCR maturity-chain inputs exist as typed nulls so the
    # carrier rung / FIRB-CCR_SFT gate never error on lending-only or
    # direct-call frames (both absent from pad_crm_exit_defaults; the carrier
    # is a CCR_EXIT_EDGE-only column). ensure_columns uses pl.lit().cast() —
    # no fill_null — so the check-11 baseline is untouched. A typed null leaves
    # the carrier rung inert (is_not_null() False) and lending rows untouched
    # (risk_type null → eq_missing("CCR_SFT") False).
    # One resolution feeds both the injection and the expression build. Unlike
    # the CRM sites that thread a set ACROSS steps, this one is exact by
    # construction: it is resolved and consumed inside this function, and the
    # three optional columns are present after ``ensure_columns`` either way,
    # so the union below is the frame's real column set, not an assertion.
    names = set(lf.collect_schema().names())
    lf = ensure_columns(
        lf,
        {
            "approach": ColumnSpec(pl.String, default=ApproachType.FIRB.value, required=False),
            "risk_type": ColumnSpec(pl.String, default=None, required=False),
            "ccr_effective_maturity": ColumnSpec(pl.Float64, default=None, required=False),
        },
        present=names,
    )
    names |= {"approach", "risk_type", "ccr_effective_maturity"}
    exprs = _prepare_columns_exprs(config, names, pack=resolved_pack)
    if exprs:
        return lf.with_columns(exprs)
    return lf


# =============================================================================
# INDIVIDUAL FORMULA STEPS
# =============================================================================


@cites("CRR Art. 163")
@cites("PS1/26, paragraph 163")
def apply_pd_floor(
    lf: pl.LazyFrame, config: CalculationConfig, *, pack: ResolvedRulepack | None = None
) -> pl.LazyFrame:
    """
    Apply PD floor based on configuration.

    CRR (Art. 163): 0.03% for all classes
    Basel 3.1 (CRE30.55): Differentiated by class (values from the ``pd_floors`` pack entry)
        - Corporate/SME: 0.05%
        - Retail mortgage: 0.10% (Art. 163(1)(b)) — except a retail_mortgage secured
          only on commercial property, which takes the (c) other-retail floor (P1.324)
        - QRRE revolvers: 0.10%, transactors: 0.05%
        - Retail other: 0.05%

    Args:
        lf: IRB exposures frame
        config: Calculation configuration
        pack: Resolved rulepack (falls back to ``config`` when omitted)

    Returns:
        LazyFrame with pd_floored column
    """
    pd_floor_expr = _pd_floor_expression(config, pack=pack)
    # fill_nan(None) so a NaN PD is treated as null and raised to the floor
    # (max_horizontal/clip do not scrub NaN); see apply_all_formulas.
    return lf.with_columns(
        pl.max_horizontal(pl.col("pd").fill_nan(None), pd_floor_expr).alias("pd_floored")
    )


@cites("CRR Art. 164")
@cites("PS1/26, paragraph 164")
def apply_lgd_floor(
    lf: pl.LazyFrame, config: CalculationConfig, *, pack: ResolvedRulepack | None = None
) -> pl.LazyFrame:
    """
    Apply LGD floor for Basel 3.1 A-IRB exposures.

    Uses lgd_input (which contains collateral-adjusted LGD for F-IRB)
    as the base for flooring.

    CRR: No LGD floor (A-IRB models LGD freely)
    Basel 3.1: Differentiated floors by collateral type and exposure class:
        - Corporate unsecured (senior & subordinated): 25% (Art. 161(5)(a))
        - Retail QRRE unsecured: 50% (Art. 164(4)(b)(i))
        - Financial: 0%, Receivables: 10%
        - RRE: 10%, CRE: 10%, Other physical: 15%
        - Secured / PARTIALLY secured (all classes bar a residential-secured
          retail_mortgage): the Art. 230/231 LGD* blend of those LGDS values with
          the class LGDU (Art. 161(5)(b) corporates & institutions, Art. 164(4)(c)
          retail). A retail_mortgage secured only on commercial property is "not
          within the scope of point (a)" and blends at the 30% retail LGDU (P1.324)

    LGD floors only apply to A-IRB own-estimate LGDs. F-IRB supervisory
    LGDs are regulatory values and don't need flooring.

    Args:
        lf: IRB exposures frame
        config: Calculation configuration
        pack: Resolved rulepack (falls back to ``config`` when omitted)

    Returns:
        LazyFrame with lgd_floored column
    """
    schema = lf.collect_schema()
    schema_names = schema.names()
    lgd_col = "lgd_input" if "lgd_input" in schema_names else "lgd"
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack

    if resolved_pack.feature("airb_lgd_floor"):
        if "collateral_type" in schema_names:
            lgd_floor_expr = _lgd_floor_expression_with_collateral(
                config,
                has_seniority=True,
                has_exposure_class=True,
                pack=resolved_pack,
            )
        else:
            lgd_floor_expr = _lgd_floor_expression(
                config,
                has_seniority=True,
                has_exposure_class=True,
                pack=resolved_pack,
            )

        # Art. 161(5)(b) / 164(4)(c) LGD* blend: applies to every class except
        # retail_mortgage once recognised collateral is present; falls back to
        # the single-type / flat floor otherwise
        blended_expr = _lgd_floor_blended_expression(config, pack=resolved_pack)
        lgd_floor_expr = (
            pl.when(blended_expr.is_not_null()).then(blended_expr).otherwise(lgd_floor_expr)
        )

        # LGD floors only apply to A-IRB (CRE30.41); F-IRB uses supervisory LGD
        is_airb = pl.col("is_airb").fill_null(False) if "is_airb" in schema_names else pl.lit(False)
        # fill_nan(None): a NaN own-estimate LGD passes through max_horizontal;
        # treat it as null so the A-IRB regulatory LGD floor governs (conservative).
        floored_lgd = pl.max_horizontal(pl.col(lgd_col).fill_nan(None), lgd_floor_expr)
        return lf.with_columns(
            pl.when(is_airb).then(floored_lgd).otherwise(pl.col(lgd_col)).alias("lgd_floored")
        )
    return lf.with_columns(pl.col(lgd_col).alias("lgd_floored"))


@cites("CRR Art. 153(1)")
def calculate_correlation(
    lf: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """
    Calculate asset correlation using pure Polars expressions.

    Supports:
    - Corporate/Institution/Sovereign: PD-dependent (0.12-0.24)
    - Retail mortgage: Fixed 0.15
    - QRRE: Fixed 0.04
    - Other retail: PD-dependent (0.03-0.16)
    - SME adjustment for corporates (turnover converted from GBP to EUR)
    - FI scalar (1.25x) for large/unregulated financial sector entities
    - Retail purchased-receivables dilution risk: the Art. 153(1) corporate
      curve (Art. 157(1); review TR-03)

    Args:
        lf: IRB exposures frame
        config: Calculation configuration

    Returns:
        LazyFrame with correlation column
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    # B31 uses GBP-native thresholds (Art. 153(4)); CRR converts GBP→EUR via rate
    eur_gbp_rate = float(config.eur_gbp_rate)
    sme_turnover_m = (
        float(regulatory_threshold(resolved_pack, "sme_turnover_threshold", config.eur_gbp_rate))
        / 1_000_000
    )
    return ensure_dilution_subtype_column(lf).with_columns(
        risk_weight_function_correlation_expr(
            eur_gbp_rate=eur_gbp_rate,
            is_b31=resolved_pack.feature("irb_correlation_sme_gbp_native"),
            sme_turnover_threshold_m=sme_turnover_m,
        ).alias("correlation")
    )


@cites("CRR Art. 153(1)")
def calculate_k(lf: pl.LazyFrame, config: CalculationConfig) -> pl.LazyFrame:
    """
    Calculate capital requirement (K) using pure Polars with polars-normal-stats.

    K = LGD × N[(1-R)^(-0.5) × G(PD) + (R/(1-R))^(0.5) × G(0.999)] - PD × LGD

    Args:
        lf: IRB exposures frame
        config: Calculation configuration

    Returns:
        LazyFrame with k column
    """
    return lf.with_columns(_polars_capital_k_expr().alias("k"))


@cites("CRR Art. 162")
def calculate_maturity_adjustment(lf: pl.LazyFrame, config: CalculationConfig) -> pl.LazyFrame:
    """
    Calculate maturity adjustment for non-retail exposures.

    MA = (1 + (M - 2.5) × b) / (1 - 1.5 × b)
    where b = (0.11852 - 0.05478 × ln(PD))²

    Retail exposures get MA = 1.0, except retail purchased-receivables dilution
    risk, which Art. 157(1) prices on the Art. 153(1) formula (review TR-03).

    Reads ``has_one_day_maturity_floor`` to gate the 1-year M floor
    (CRR Art. 162(3) carve-out); defaulted to False if absent.

    Args:
        lf: IRB exposures frame
        config: Calculation configuration

    Returns:
        LazyFrame with maturity_adjustment column
    """
    return ensure_dilution_subtype_column(lf).with_columns(
        risk_weight_function_maturity_adjustment_expr().alias("maturity_adjustment")
    )


def calculate_rwa(
    lf: pl.LazyFrame, config: CalculationConfig, *, pack: ResolvedRulepack | None = None
) -> pl.LazyFrame:
    """
    Calculate RWA and related metrics.

    RWA = K × 12.5 × [1.06] × EAD × MA
    Risk weight = K × 12.5 × [1.06] × MA

    The 1.06 scaling factor applies only under CRR (sourced from the rulepack's
    ``irb_scaling_factor``: 1.06 CRR / 1.0 Basel 3.1).

    Args:
        lf: IRB exposures frame
        config: Calculation configuration
        pack: Resolved rulepack (falls back to ``config`` when omitted)

    Returns:
        LazyFrame with rwa, risk_weight, scaling_factor columns
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    scaling_factor = scalar_value(resolved_pack.scalar_param("irb_scaling_factor"))

    return lf.with_columns(
        [
            pl.lit(scaling_factor).alias("scaling_factor"),
            (
                pl.col("k")
                * 12.5
                * scaling_factor
                * pl.col("ead_final")
                * pl.col("maturity_adjustment")
            ).alias("rwa"),
            (pl.col("k") * 12.5 * scaling_factor * pl.col("maturity_adjustment")).alias(
                "risk_weight"
            ),
        ]
    )


def calculate_expected_loss(lf: pl.LazyFrame, config: CalculationConfig) -> pl.LazyFrame:
    """
    Calculate expected loss.

    EL = PD × LGD × EAD

    Args:
        lf: IRB exposures frame
        config: Calculation configuration

    Returns:
        LazyFrame with expected_loss column
    """
    return lf.with_columns(
        (pl.col("pd_floored") * pl.col("lgd_floored") * pl.col("ead_final")).alias("expected_loss")
    )


# =============================================================================
# DEFAULTED EXPOSURE TREATMENT
# =============================================================================


def apply_defaulted_treatment(lf: pl.LazyFrame) -> pl.LazyFrame:
    """Apply regulatory treatment for defaulted exposures (PD=100%).

    Delegates to ``adjustments.apply_defaulted_treatment``.
    """
    return _apply_defaulted_treatment(lf)


# =============================================================================
# POST-MODEL ADJUSTMENTS (Basel 3.1)
# =============================================================================


def apply_post_model_adjustments(
    lf: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """Apply post-model adjustments to IRB RWEA and EL (Basel 3.1 only).

    Delegates to ``adjustments.apply_post_model_adjustments``.
    """
    return _apply_post_model_adjustments(lf, config, pack=pack)


# =============================================================================
# EL SHORTFALL / EXCESS
# =============================================================================


def compute_el_shortfall_excess(
    lf: pl.LazyFrame,
    *,
    errors: list[CalculationError] | None = None,
) -> pl.LazyFrame:
    """Compute EL shortfall and excess for IRB exposures.

    Args:
        lf: IRB exposures frame
        errors: Optional error accumulator. Receives a warning if
            ``expected_loss`` column is absent (EL not yet computed).

    Delegates to ``adjustments.compute_el_shortfall_excess``.
    """
    return _compute_el_shortfall_excess(lf, errors=errors)


# =============================================================================
# GUARANTEE SUBSTITUTION
# =============================================================================


def apply_guarantee_substitution(
    lf: pl.LazyFrame, config: CalculationConfig, *, pack: ResolvedRulepack | None = None
) -> pl.LazyFrame:
    """Apply guarantee substitution for IRB exposures.

    Delegates to ``guarantee.apply_guarantee_substitution``.
    """
    return _apply_guarantee_substitution(lf, config, pack=pack)


def restore_own_irb_exposure_value(lf: pl.LazyFrame) -> pl.LazyFrame:
    """Run a cross-approach CCF leg's IRB formulas on its own exposure value (P1.398).

    Runs before :func:`apply_all_formulas`. :func:`apply_guarantee_substitution`
    settles every swapped leg on its final value (the own one, or the SA-factor
    one where the guarantee ends SA risk-weight substituted) by rescaling from
    whichever value the formulas ran on; this step keeps that value non-zero
    wherever the own one is. Delegates to
    ``guarantee.restore_own_irb_exposure_value``.
    """
    return _restore_own_irb_exposure_value(lf)


# =============================================================================
# CONVENIENCE / PIPELINE TRANSFORMS
# =============================================================================


def apply_all_formulas(
    lf: pl.LazyFrame, config: CalculationConfig, *, pack: ResolvedRulepack | None = None
) -> pl.LazyFrame:
    """
    Apply full IRB formula pipeline in 4 batched with_columns.

    Batch 1: PD floor + LGD floor (read only input cols)
    Batch 2: Correlation + maturity adjustment (read pd_floored from batch 1)
    Batch 3: K (reads correlation from batch 2)
    Batch 4: RWA + risk weight + expected loss (read k, maturity_adjustment)
    Then: defaulted treatment override

    Args:
        lf: IRB exposures frame
        config: Calculation configuration
        pack: Resolved rulepack (falls back to ``config`` when omitted)

    Returns:
        LazyFrame with all IRB calculations
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    schema = lf.collect_schema()
    schema_names = set(schema.names())
    lf = ensure_dilution_subtype_column(lf, present=schema_names)

    # --- Batch 1: PD floor + LGD floor ---
    batch1: list[pl.Expr] = []

    # Per-exposure-class PD floor (CRR: uniform, Basel 3.1: differentiated).
    # fill_nan(None) first: a NaN PD passes straight through max_horizontal/clip
    # (only fill_nan catches it) and would poison K -> rwa -> the portfolio total.
    # Treating NaN as null routes it to the regulatory PD floor — conservative and
    # identical to the existing null-PD handling.
    pd_floor_expr = _pd_floor_expression(config, pack=resolved_pack)
    batch1.append(pl.max_horizontal(pl.col("pd").fill_nan(None), pd_floor_expr).alias("pd_floored"))

    # LGD floor (CRR: none, Basel 3.1: per-collateral-type for A-IRB only)
    # F-IRB supervisory LGDs are regulatory values — don't floor them (CRE30.41)
    lgd_col = "lgd_input" if "lgd_input" in schema_names else "lgd"
    batch1.append(_lgd_floored_expr(config, schema_names, lgd_col, pack=resolved_pack))

    lf = lf.with_columns(batch1)

    # --- Batch 2: Correlation + maturity adjustment (read pd_floored) ---
    # B31 uses GBP-native thresholds (Art. 153(4)); CRR converts GBP→EUR via rate
    eur_gbp_rate = float(config.eur_gbp_rate)
    sme_turnover_m = (
        float(regulatory_threshold(resolved_pack, "sme_turnover_threshold", config.eur_gbp_rate))
        / 1_000_000
    )
    # Class-driven correlation and MA, with retail purchased-receivables dilution
    # risk on the Art. 153(1) corporate formula (CRR / PS1/26 Art. 157(1); TR-03).
    lf = lf.with_columns(
        [
            risk_weight_function_correlation_expr(
                eur_gbp_rate=eur_gbp_rate,
                is_b31=resolved_pack.feature("irb_correlation_sme_gbp_native"),
                sme_turnover_threshold_m=sme_turnover_m,
            ).alias("correlation"),
            risk_weight_function_maturity_adjustment_expr().alias("maturity_adjustment"),
        ]
    )

    # --- Batch 3: K (reads correlation from batch 2) ---
    lf = lf.with_columns(_polars_capital_k_expr().alias("k"))

    # --- Batch 4: RWA + risk weight + expected loss ---
    scaling_factor = scalar_value(resolved_pack.scalar_param("irb_scaling_factor"))
    lf = lf.with_columns(
        [
            pl.lit(scaling_factor).alias("scaling_factor"),
            (
                pl.col("k")
                * 12.5
                * scaling_factor
                * pl.col("ead_final")
                * pl.col("maturity_adjustment")
            ).alias("rwa"),
            (pl.col("k") * 12.5 * scaling_factor * pl.col("maturity_adjustment")).alias(
                "risk_weight"
            ),
            (pl.col("pd_floored") * pl.col("lgd_floored") * pl.col("ead_final")).alias(
                "expected_loss"
            ),
        ]
    )

    # Defaulted treatment (overrides for PD=100% exposures)
    return apply_defaulted_treatment(lf)


def select_expected_loss(lf: pl.LazyFrame) -> pl.LazyFrame:
    """
    Select expected loss columns for provision comparison.

    Returns:
        LazyFrame with EL columns: exposure_reference, pd, lgd, ead, expected_loss
    """
    return lf.select(
        [
            pl.col("exposure_reference"),
            pl.col("pd_floored").alias("pd"),
            pl.col("lgd_floored").alias("lgd"),
            pl.col("ead_final").alias("ead"),
            pl.col("expected_loss"),
        ]
    )


def build_audit(lf: pl.LazyFrame) -> pl.LazyFrame:
    """
    Build IRB calculation audit trail.

    Selects key calculation columns and creates a human-readable
    calculation string.

    Returns:
        LazyFrame with audit columns including irb_calculation string
    """
    schema = lf.collect_schema()
    available_cols = schema.names()

    select_cols = ["exposure_reference"]
    optional_cols = [
        "counterparty_reference",
        "exposure_class",
        "approach",
        "is_airb",
        "is_defaulted",
        "beel",
        "pd_floored",
        "lgd_floored",
        "ead_final",
        "correlation",
        "k",
        "maturity_adjustment",
        "scaling_factor",
        "risk_weight",
        "rwa",
        "expected_loss",
        "expected_loss_irb_original",
    ]

    for col in optional_cols:
        if col in available_cols:
            select_cols.append(col)

    audit = lf.select(select_cols)

    # Build audit string with defaulted treatment indicator
    has_is_defaulted = "is_defaulted" in available_cols
    has_is_airb = "is_airb" in available_cols

    if has_is_defaulted:
        # Defaulted rows get a specific audit string
        defaulted_str = (
            pl.when(
                has_is_airb and pl.col("is_airb").fill_null(False) if has_is_airb else pl.lit(False)
            )
            .then(
                pl.concat_str(
                    [
                        pl.lit("IRB DEFAULTED A-IRB: K=max(0, LGD-BEEL)="),
                        (pl.col("k") * 100).round(3).cast(pl.String),
                        pl.lit(_AUDIT_LGD_LABEL),
                        (pl.col("lgd_floored") * 100).round(1).cast(pl.String),
                        pl.lit("%, BEEL="),
                        (pl.col("beel").fill_null(0.0) * 100).round(1).cast(pl.String)
                        if "beel" in available_cols
                        else pl.lit("0.0"),
                        pl.lit("% → RWA="),
                        pl.col("rwa").round(0).cast(pl.String),
                    ]
                )
            )
            .otherwise(pl.lit("IRB DEFAULTED F-IRB: K=0, RW=0 → RWA=0"))
        )

        standard_str = pl.concat_str(
            [
                pl.lit("IRB: PD="),
                (pl.col("pd_floored") * 100).round(2).cast(pl.String),
                pl.lit(_AUDIT_LGD_LABEL),
                (pl.col("lgd_floored") * 100).round(1).cast(pl.String),
                pl.lit("%, R="),
                (pl.col("correlation") * 100).round(2).cast(pl.String),
                pl.lit("%, K="),
                (pl.col("k") * 100).round(3).cast(pl.String),
                pl.lit("%, MA="),
                pl.col("maturity_adjustment").round(3).cast(pl.String),
                pl.lit(" → RWA="),
                pl.col("rwa").round(0).cast(pl.String),
            ]
        )

        return audit.with_columns(
            [
                pl.when(pl.col("is_defaulted").fill_null(False))
                .then(defaulted_str)
                .otherwise(standard_str)
                .alias("irb_calculation"),
            ]
        )

    return audit.with_columns(
        [
            pl.concat_str(
                [
                    pl.lit("IRB: PD="),
                    (pl.col("pd_floored") * 100).round(2).cast(pl.String),
                    pl.lit(_AUDIT_LGD_LABEL),
                    (pl.col("lgd_floored") * 100).round(1).cast(pl.String),
                    pl.lit("%, R="),
                    (pl.col("correlation") * 100).round(2).cast(pl.String),
                    pl.lit("%, K="),
                    (pl.col("k") * 100).round(3).cast(pl.String),
                    pl.lit("%, MA="),
                    pl.col("maturity_adjustment").round(3).cast(pl.String),
                    pl.lit(" → RWA="),
                    pl.col("rwa").round(0).cast(pl.String),
                ]
            ).alias("irb_calculation"),
        ]
    )


# =============================================================================
# EXPRESSION TRANSFORMS
# =============================================================================


def floor_pd(expr: pl.Expr, floor_value: float) -> pl.Expr:
    """
    Apply PD floor to expression.

    Args:
        expr: PD expression
        floor_value: Minimum PD value (e.g., 0.0003 for 0.03%)

    Returns:
        Expression with floored PD
    """
    return expr.clip(lower_bound=floor_value)


def floor_lgd(expr: pl.Expr, floor_value: float) -> pl.Expr:
    """
    Apply LGD floor to expression.

    Args:
        expr: LGD expression
        floor_value: Minimum LGD value (e.g., 0.25 for 25%)

    Returns:
        Expression with floored LGD
    """
    return expr.clip(lower_bound=floor_value)


def clip_maturity(expr: pl.Expr, floor: float = 1.0, cap: float = 5.0) -> pl.Expr:
    """
    Clip maturity to regulatory bounds.

    Per CRR Art. 162: floor of 1 year, cap of 5 years.

    Args:
        expr: Maturity expression
        floor: Minimum maturity in years (default 1.0)
        cap: Maximum maturity in years (default 5.0)

    Returns:
        Expression with clipped maturity
    """
    return expr.clip(lower_bound=floor, upper_bound=cap)


# =============================================================================
# PRIVATE MATURITY HELPERS (used by prepare_columns)
# =============================================================================


def _maturity_base_expr(
    config: CalculationConfig, *, pack: ResolvedRulepack, lower_bound: float = 1.0
) -> pl.Expr:
    """Build the base maturity expression from maturity_date/termination/default.

    ``lower_bound`` is the Art. 162(2) / 162(2A) one-year minimum; the Art. 162(3)
    rung passes the one-day minimum that replaces it.
    """
    maturity_from_date = (
        pl.when(pl.col("maturity_date").is_not_null())
        .then(
            _exact_fractional_years_expr(config.reporting_date, "maturity_date").clip(
                lower_bound, 5.0
            )
        )
        .otherwise(pl.lit(2.5))
    )

    if pack.feature("revolving_uses_termination_maturity"):
        # B31 Art. 162(2A)(k): revolving + non-null termination date → use termination date
        maturity_from_termination = (
            pl.when(pl.col("facility_termination_date").is_not_null())
            .then(
                _exact_fractional_years_expr(
                    config.reporting_date, "facility_termination_date"
                ).clip(lower_bound, 5.0)
            )
            .otherwise(maturity_from_date)
        )
        return (
            pl.when(pl.col("is_revolving").fill_null(False))
            .then(maturity_from_termination)
            .otherwise(maturity_from_date)
        )

    return maturity_from_date


def _repo_style_expr() -> pl.Expr:
    """CRR Art. 162(1) repo-style predicate: repos / securities-or-commodities lending.

    Covers lending repo-style SFTs (``is_sft=True``) AND synthetic FCCM SFT rows
    (``risk_type == "CCR_SFT"``), which never carry ``is_sft`` (it stays a
    CRM-only input). Derivatives (``CCR_DERIVATIVE``) are NOT repo-style — for
    them Art. 162(1) is the "all other exposures" limb.
    """
    return pl.col("is_sft").fill_null(False) | pl.col("risk_type").eq_missing(
        RiskType.CCR_SFT.value
    )


def _apply_firb_sft_supervisory_maturity(
    maturity_expr: pl.Expr, *, pack: ResolvedRulepack
) -> pl.Expr:
    """CRR Art. 162(1): F-IRB fixed supervisory maturity for repo-style SFTs (0.5y).

    Fires for the ``_repo_style_expr`` population. B31 deleted Art. 162(1); under
    B31 all IRB firms calculate M per Art. 162(2A) and this feature is off.
    """
    if not pack.feature("firb_sft_supervisory_maturity"):
        return maturity_expr
    firb_sft_m = float(pack.scalar_param("firb_sft_supervisory_maturity_years").value)
    return (
        pl.when((pl.col("approach") == ApproachType.FIRB.value) & _repo_style_expr())
        .then(pl.lit(firb_sft_m))
        .otherwise(maturity_expr)
    )


def _apply_firb_fixed_supervisory_maturity(
    maturity_expr: pl.Expr, config: CalculationConfig, *, pack: ResolvedRulepack
) -> pl.Expr:
    """CRR Art. 162(1): F-IRB fixed supervisory maturity for all other exposures (2.5y).

    Art. 162(1) first sentence assigns the repo-style 0.5y (see
    ``_apply_firb_sft_supervisory_maturity``) and M = 2.5y to *all other*
    exposures — derivatives included — for an institution without own-LGD/own-CF
    permission. The second sentence lets the Art. 143 permission substitute the
    per-exposure Art. 162(2) derivation instead, so the applicable limb is a
    firm-permission fact: the regime availability is the CRR-only
    ``firb_fixed_supervisory_maturity`` Feature (PS1/26 Art. 162(1) is left
    blank), and the firm election is ``config.firb_fixed_maturity`` (default
    False → the date-derived Art. 162(2) M is unchanged).

    Repo-style rows are excluded here so the 0.5y limb is unaffected regardless
    of the order in which the two Art. 162(1) rungs are composed. A-IRB rows are
    untouched — Art. 162(1) binds only firms lacking own-LGD/CF permission.
    """
    if not (pack.feature("firb_fixed_supervisory_maturity") and config.firb_fixed_maturity):
        return maturity_expr
    firb_fixed_m = float(pack.scalar_param("firb_fixed_supervisory_maturity_years").value)
    return (
        pl.when((pl.col("approach") == ApproachType.FIRB.value) & ~_repo_style_expr())
        .then(pl.lit(firb_fixed_m))
        .otherwise(maturity_expr)
    )


@cites("CRR Art. 162(3)")
@cites("PS1/26, paragraph 162")
def _effective_one_day_floor_flag(config: CalculationConfig, *, pack: ResolvedRulepack) -> pl.Expr:
    """Compose the Art. 162(3) one-day maturity floor flag.

    Self-liquidating trade-finance transactions are qualifying short-term
    exposures for the one-day M floor: CRR Art. 162(3)(b) "with a residual
    maturity of up to one year" (inclusive) and PS1/26 Art. 162(3)(e) "with a
    residual maturity of less than one year" (strict). The engine derives
    ``has_one_day_maturity_floor=True`` from ``is_short_term_trade_lc=True`` where
    the ``one_day_maturity_floor`` Feature is on (both regimes); the bound's
    strictness is the ``one_day_floor_trade_residual_strict`` Feature. An explicit
    caller-supplied True is preserved by ORing the derived flag onto the input
    column.
    """
    input_floor_flag = pl.col("has_one_day_maturity_floor").fill_null(False)
    if not pack.feature("one_day_maturity_floor"):
        return input_floor_flag

    residual_years = _residual_maturity_years_expr(config)
    within_bound = (
        residual_years < 1.0
        if pack.feature("one_day_floor_trade_residual_strict")
        else residual_years <= 1.0
    )
    derived_floor_flag = (
        pl.col("is_short_term_trade_lc").fill_null(False)
        & residual_years.is_not_null()
        & within_bound
    )
    return input_floor_flag | derived_floor_flag


def _residual_maturity_years_expr(config: CalculationConfig) -> pl.Expr:
    """Residual maturity in years from ``maturity_date``; null where the date is null."""
    return (
        pl.when(pl.col("maturity_date").is_not_null())
        .then(_exact_fractional_years_expr(config.reporting_date, "maturity_date"))
        .otherwise(pl.lit(None, dtype=pl.Float64))
    )


def _build_maturity_exprs(config: CalculationConfig, *, pack: ResolvedRulepack) -> list[pl.Expr]:
    """Build the full maturity priority chain as a list of aliased expressions.

    Returns two expressions: ``maturity`` and ``has_one_day_maturity_floor``.
    See ``prepare_columns`` for the priority chain documentation.

    NOTE: this is the production maturity chain (``prepare_columns`` →
    ``apply_all_formulas`` in ``IRBCalculator.calculate_branch``). The
    ``ccr_effective_maturity`` carrier rung lives ONLY here — the alternate
    ``formulas.apply_irb_formulas`` (which defaults maturity to 2.5) is not the
    production path; a future re-route through it would bypass the carrier.
    """
    one_day = float(pack.scalar_param("one_day_maturity_floor_years").value)

    maturity_expr = _maturity_base_expr(config, pack=pack)
    maturity_expr = _apply_firb_fixed_supervisory_maturity(maturity_expr, config, pack=pack)
    maturity_expr = _apply_firb_sft_supervisory_maturity(maturity_expr, pack=pack)

    # Art. 162(3) (CRR; PS1/26 162(3) "M shall be at least one day, instead of the
    # minimum set in paragraph 2A"): a MINIMUM of one day replacing the one-year
    # minimum, never a fixed M (review TR-11 — M used to be SET to 1/365 whatever
    # the residual, so a 9-month trade LC was priced as a one-day exposure). The
    # rung keeps its place above the CRR fixed-M rungs but now fires only where
    # that replacement can bind — a paragraph 2 / 2A value under one year — and
    # resolves to that value with the one-day minimum: max(residual, one day), or,
    # for a Basel 3.1 revolving exposure, the facility termination date (Art.
    # 162(2A)(k) "shall not use the repayment date of the current drawing"). A
    # value of one year or more, or an unknown one (no date: the 2.5y default),
    # keeps the chain's value: the floor changes nothing there, and the date-free
    # default is the conservative reading. The flag itself still lifts the 1-year
    # floor in the maturity adjustment.
    effective_floor_flag = _effective_one_day_floor_flag(config, pack=pack)
    one_day_minimum_m = _maturity_base_expr(config, pack=pack, lower_bound=one_day)
    maturity_expr = (
        pl.when(effective_floor_flag & (one_day_minimum_m < 1.0))
        .then(one_day_minimum_m)
        .otherwise(maturity_expr)
    )

    # CCR/SFT synthetic carrier (CRR Art. 162(2)/(3); PS1/26 162(2A)/(3)):
    # ``ccr_effective_maturity`` already holds the FULL Art. 162 M (the MNA /
    # one-day floor is a MINIMUM applied at the producer) — do NOT re-clip it.
    # Gated to AIRB (``approach != FIRB``) so it never displaces the CRR FIRB
    # 0.5y from _apply_firb_sft_supervisory_maturity; inserted below the
    # firm-supplied override so a firm-asserted M still wins.
    if pack.feature("ccr_synthetic_maturity"):
        maturity_expr = (
            pl.when(
                (pl.col("approach") != ApproachType.FIRB.value)
                & pl.col("ccr_effective_maturity").is_not_null()
            )
            .then(pl.col("ccr_effective_maturity"))
            .otherwise(maturity_expr)
        )

    # Suppress the maturity-adjustment 1y floor for every sub-1y CCR_SFT M
    # (the FIRB 0.5y AND the AIRB carrier). Computed from the RESOLVED maturity
    # so the persisted flag matches the winning sub-1y rung. eq_missing keeps
    # lending rows (a lending risk_type, never "CCR_SFT") untouched (False),
    # with no new ``fill_null`` site (check-11 ratchet).
    effective_floor_flag = effective_floor_flag | (
        pl.col("risk_type").eq_missing(RiskType.CCR_SFT.value) & (maturity_expr < pl.lit(1.0))
    )

    # Explicit firm-supplied effective_maturity — highest priority.
    # Clipped to [1 day, 5 years]; nulls fall through to the chain above.
    maturity_expr = (
        pl.when(pl.col("effective_maturity").is_not_null())
        .then(pl.col("effective_maturity").clip(one_day, 5.0))
        .otherwise(maturity_expr)
    )

    return [
        maturity_expr.alias("maturity"),
        # Persist the derived flag so downstream consumers (formulas.py
        # _maturity_adjustment_expr_from_pd) see the carve-out.
        effective_floor_flag.alias("has_one_day_maturity_floor"),
    ]


def _prepare_columns_exprs(
    config: CalculationConfig, names: set[str], *, pack: ResolvedRulepack
) -> list[pl.Expr]:
    """Build the default-column expressions for ``prepare_columns``.

    Extracted as a module-level helper to keep the public function's cognitive
    complexity under the project limit. The order of expressions mirrors the
    original inline construction so column-dependency ordering is preserved.
    """
    exprs: list[pl.Expr] = []

    # Maturity priority chain — see ``prepare_columns`` docstring for details.
    if "maturity" not in names:
        exprs.extend(_build_maturity_exprs(config, pack=pack))

    if "turnover_m" not in names:
        # CRR Art. 153(4) third subparagraph: substitute total assets of the
        # consolidated group for total annual sales when sales are not a
        # meaningful indicator of firm size. The classifier derives
        # ``sme_size_metric_gbp = coalesce(cp_group_annual_revenue, cp_group_total_assets)``
        # and sets ``is_sme`` per the size test (turnover < EUR 50m OR
        # balance-sheet total < EUR 43m). The IRB correlation reads
        # turnover_m and re-derives its own SME gate at the EUR 50m / GBP 44m
        # boundary, so we restrict the value carried into the formula to
        # counterparties the classifier already flagged as SME — otherwise a
        # corporate with assets in the band (EUR 43m, EUR 50m equivalent) would
        # receive the IRB SME correlation reduction despite not being SME-classed.
        turnover_expr = (
            pl.when(pl.col("is_sme").cast(pl.Boolean).fill_null(False))
            .then(pl.col("sme_size_metric_gbp") / 1_000_000.0)
            .otherwise(pl.lit(None).cast(pl.Float64))
        )
        exprs.append(turnover_expr.alias("turnover_m"))

    return exprs


# =============================================================================
# PRIVATE LGD-FLOOR HELPER (used by apply_all_formulas)
# =============================================================================


def _lgd_floored_expr(
    config: CalculationConfig,
    schema_names: set[str],
    lgd_col: str,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.Expr:
    """Build the ``lgd_floored`` expression for ``apply_all_formulas``.

    CRR has no LGD floor (the ``airb_lgd_floor`` Feature is off). Basel 3.1
    applies per-collateral-type floors to A-IRB only (F-IRB supervisory LGDs are
    regulatory values — not floored, per CRE30.41), blended across the secured
    and unsecured portions per Art. 161(5)(b) / 164(4)(c) wherever recognised
    collateral is present.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    if not resolved_pack.feature("airb_lgd_floor"):
        return pl.col(lgd_col).alias("lgd_floored")

    if "collateral_type" in schema_names:
        lgd_floor_expr = _lgd_floor_expression_with_collateral(
            config,
            has_seniority=True,
            has_exposure_class=True,
            pack=resolved_pack,
        )
    else:
        lgd_floor_expr = _lgd_floor_expression(
            config,
            has_seniority=True,
            has_exposure_class=True,
            pack=resolved_pack,
        )
    # Art. 161(5)(b) / 164(4)(c) LGD* blend for (partially) secured rows
    blended_expr = _lgd_floor_blended_expression(config, pack=resolved_pack)
    lgd_floor_expr = (
        pl.when(blended_expr.is_not_null()).then(blended_expr).otherwise(lgd_floor_expr)
    )
    is_airb = pl.col("is_airb").fill_null(False) if "is_airb" in schema_names else pl.lit(False)
    # fill_nan(None): a NaN own-estimate LGD passes through max_horizontal; treat it
    # as null so the A-IRB regulatory LGD floor governs (conservative). This is the
    # production path (apply_all_formulas -> _lgd_floored_expr).
    floored_lgd = pl.max_horizontal(pl.col(lgd_col).fill_nan(None), lgd_floor_expr)
    return pl.when(is_airb).then(floored_lgd).otherwise(pl.col(lgd_col)).alias("lgd_floored")
