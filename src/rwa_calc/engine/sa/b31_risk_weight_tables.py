"""
Basel 3.1 SA risk weight tables (PRA PS1/26 / BCBS CRE20).

Provides LTV-band based risk weight tables for real estate exposures,
ADC treatment, revised CQS-based risk weights, SCRA institution weights,
investment-grade corporate treatment, and subordinated debt treatment
under the Basel 3.1 framework.

Pipeline position:
    Used by SACalculator._apply_risk_weights() when config.is_basel_3_1

Key responsibilities:
- LTV-band risk weight lookup for residential RE (general + income-producing)
- LTV-band risk weight lookup for commercial RE (general + income-producing)
- ADC exposure risk weight (150% / 100% pre-sold)
- Revised CQS-based corporate risk weights (CQS3: 75%, CQS5: 150%)
- SCRA-based institution risk weights for unrated exposures (Grade A/B/C)
- Investment-grade corporate treatment (65%)
- SME corporate treatment (85%)
- Subordinated debt treatment (150% flat)
- Polars expression builders for vectorized lookups
- The real-estate branch predicates (``b31_real_estate_route``) the SA dispatcher
  routes on, and the Art. 124F(1) / 124H(1) loan-split carriers
  (``with_b31_loan_split_parts``) OF 07.00 reports the two parts from
- The Art. 124L counterparty weight on the ``_res`` leg of a physical RE split
  (``with_b31_re_split_residual_rw``), which keeps its obligor's class

References:
    - CRE20.7-15: Sovereign risk weights (unchanged from CRR)
    - CRE20.16-21: Institution risk weights (ECRA rated + SCRA unrated)
    - CRE20.22-26: Corporate risk weights (revised CQS, investment-grade, SME)
    - CRE20.47: Subordinated debt (150% flat)
    - CRE20.73: Residential RE (general) whole-loan approach
    - CRE20.82: Residential RE (income-producing) whole-loan approach
    - CRE20.85: Commercial RE (general) preferential treatment
    - CRE20.86: Commercial RE (income-producing) LTV bands
    - CRE20.87-88: ADC exposures
    - PRA PS1/26 Chapter 4: UK adoption of BCBS SA risk weights
    - PRA PS1/26 Annex II, OF 07.00 rows 0140-0280 (p.94): loan-split exposures
      "shall be reported in two parts"
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import NamedTuple, cast

import polars as pl
import polars.selectors as cs
from watchfire import cites

from rwa_calc.contracts.edges import (
    LOAN_SPLIT_RESIDUAL_RW_COL,
    LOAN_SPLIT_SECURED_RW_COL,
    LOAN_SPLIT_SECURED_SHARE_COL,
)
from rwa_calc.domain.enums import ProjectPhase, PropertyType
from rwa_calc.engine.re_split.charge_terms import preferential_charge_cap
from rwa_calc.engine.sa.guarantor_rw import build_corporate_guarantor_rw_expr
from rwa_calc.engine.sa.re_class import (
    is_commercial_re_class,
    is_residential_property,
    is_residential_re_class,
)
from rwa_calc.engine.sa.re_obligor_rw import RE_OBLIGOR_UNSECURED_RW_COL
from rwa_calc.engine.sa.subordinated_debt import is_b31_subordinated_debt
from rwa_calc.engine.sa.table_key_provenance import supersede_key
from rwa_calc.rulebook.resolve import resolve

# Basel 3.1 SA risk-weight values now live in packs/b31.py; the int-keyed CQS
# dicts below are read back from the pack so it is the single source of truth.
_RW_PACK_B31 = resolve("b31", date(2027, 1, 1))


def _int_cqs_rw_from_pack(name: str) -> dict[int | None, Decimal]:
    """Read a raw-int-keyed (1-6, None=unrated) B31 RW LookupTable from the pack.

    Returns the exact ``dict[int | None, Decimal]`` the former module-level
    literal held, so ``_build_int_cqs_rw_df`` and every other consumer stay
    byte-identical.
    """
    return cast("dict[int | None, Decimal]", dict(_RW_PACK_B31.lookup(name).entries))


def _str_rw_from_pack(name: str) -> dict[str, Decimal]:
    """Read a string-keyed B31 RW LookupTable (e.g. SCRA grade -> RW) from the pack."""
    return cast("dict[str, Decimal]", dict(_RW_PACK_B31.lookup(name).entries))


def _int_rw_from_pack(name: str) -> dict[int, Decimal]:
    """Read a strictly-int-keyed (CQS 1-6, no unrated) B31 RW LookupTable from the pack."""
    return cast("dict[int, Decimal]", dict(_RW_PACK_B31.lookup(name).entries))


def _scalar_dec(name: str) -> Decimal:
    """Read a cited Basel-3.1 SA risk-weight scalar's Decimal value from the pack."""
    return _RW_PACK_B31.scalar_param(name).value


def _ltv_bands_from_pack(name: str) -> list[dict[str, Decimal]]:
    """Render a pack income-RE ``BandedTable`` to the historical list[dict] shape.

    Returns ``[{ltv_lower, ltv_upper, risk_weight}, ...]`` byte-identical to the
    former module-level literal: the first band's lower bound is 0.00, each
    subsequent lower bound is the previous upper bound, and the open-ended
    None-bound catch-all renders its ltv_upper as the 999.0 sentinel. Consumed
    by ``lookup_b31_*_rw`` and the test pins, which stay unchanged.
    """
    # Top-of-table sentinel for the open-ended (None-bound) income-RE band — the
    # historical data-layer list[dict] used 999.0 as the final ltv_upper. Local
    # to this renderer (not a module-level constant): a pure implementation
    # artifact, not a regulatory value.
    ltv_band_top_sentinel = Decimal("999.0")
    bands: list[dict[str, Decimal]] = []
    lower = Decimal("0.00")
    for bound, risk_weight in _RW_PACK_B31.banded(name).bands:
        upper = bound if bound is not None else ltv_band_top_sentinel
        bands.append({"ltv_lower": lower, "ltv_upper": upper, "risk_weight": risk_weight})
        lower = upper
    return bands


def b31_income_property_band_expr(ltv_expr: pl.Expr, name: str) -> pl.Expr:
    """Compile a pack income-RE ``BandedTable`` to a cumulative LTV when/then chain.

    Mirrors ``rulebook.compile.banded_expr`` but operates on a caller-supplied
    (already ``fill_null``-ed) ``ltv`` expression rather than a column name, so
    the null handling is preserved. Byte-identical to the former inline
    ``pl.when(ltv <= ...).then(...)...otherwise(...)`` chain.
    """
    chain: pl.Expr | None = None
    catch_all = 0.0
    for bound, risk_weight in _RW_PACK_B31.banded(name).bands:
        if bound is None:
            catch_all = float(risk_weight)
            continue
        predicate = ltv_expr <= float(bound)
        chain = (
            pl.when(predicate).then(pl.lit(float(risk_weight)))
            if chain is None
            else chain.when(predicate).then(pl.lit(float(risk_weight)))
        )
    if chain is None:
        return pl.lit(catch_all)
    return chain.otherwise(pl.lit(catch_all))


# =============================================================================
# RESIDENTIAL REAL ESTATE — GENERAL (PRA PS1/26 Art. 124F)
# Not materially dependent on cash flows generated by the property
# Loan-splitting approach: 20% on secured portion (up to 55% of property value),
# counterparty risk weight on the residual (per Art. 124L)
#
# NOTE: The PRA adopted loan-splitting, NOT the BCBS CRE20.73 whole-loan table.
# Junior charges (Art. 124F(2)) reduce the 55% threshold by prior charge amount.
# Art. 124L defines counterparty-type-dependent residual risk weights.
# =============================================================================

B31_RESIDENTIAL_GENERAL_SECURED_RW = _scalar_dec("b31_residential_general_secured_rw")
B31_RESIDENTIAL_GENERAL_MAX_SECURED_RATIO = _scalar_dec(
    "b31_residential_general_max_secured_ratio"
)  # 55% of property value

# Art. 124L — Counterparty type table for RRE residual risk weight
B31_RRE_RESIDUAL_RW_NATURAL_PERSON = _scalar_dec(
    "b31_rre_residual_rw_natural_person"
)  # Art. 124L(1)(a): natural person that is not an SME
B31_RRE_RESIDUAL_RW_RETAIL_SME = _scalar_dec(
    "b31_rre_residual_rw_retail_sme"
)  # Art. 124L(1)(b): SME within the Art. 123(1)(b) retail conditions
B31_RRE_RESIDUAL_RW_OTHER_SME = _scalar_dec(
    "b31_rre_residual_rw_other_sme"
)  # Art. 124L(1)(c): other SME, rated or not
B31_RRE_RESIDUAL_RW_SOCIAL_HOUSING_FLOOR = _scalar_dec(
    "b31_rre_residual_rw_social_housing_floor"
)  # Art. 124L(1)(d)(i): floor for social housing

# =============================================================================
# RESIDENTIAL REAL ESTATE — INCOME-PRODUCING (PRA PS1/26 Art. 124G, Table 6B)
# Materially dependent on cash flows generated by the property
# Whole-loan approach — risk weight applies to the entirety of the exposure
# Art. 124G(2): 1.25x multiplier when junior lien AND LTV > 50%
# =============================================================================

B31_RESI_INCOME_JUNIOR_MULTIPLIER = _scalar_dec(
    "b31_residential_income_junior_multiplier"
)  # Art. 124G(2)
B31_RESI_INCOME_JUNIOR_LTV_THRESHOLD = _scalar_dec(
    "b31_residential_income_junior_ltv_threshold"
)  # Multiplier applies only above 50% LTV

B31_RESIDENTIAL_INCOME_LTV_BANDS: list[dict[str, Decimal]] = _ltv_bands_from_pack(
    "b31_residential_income_ltv_bands"
)

# =============================================================================
# COMMERCIAL REAL ESTATE — INCOME-PRODUCING (PRA PS1/26 Art. 124I)
# Materially dependent on cash flows generated by the property
# PRA uses 2 bands (≤80%/100%, >80%/110%), NOT the BCBS CRE20.86 3-band table.
# Art. 124I(3): Junior charge absolute RWs (not multipliers on Art. 124I(1)/(2)):
#   ≤ 60% → 100% (Art. 124I(3)(a))
#   60-80% → 125% (Art. 124I(3)(b))
#   > 80% → 137.5% (Art. 124I(3)(c))
# =============================================================================

# Art. 124I(3) junior-charge risk weights — absolute overrides, NOT multipliers.
# Applying as multipliers on the 110% >80% base would produce 151.25% (= 110% × 1.375),
# a +13.75pp over-capital error. PRA PS1/26 ps126app1.pdf p.57 specifies absolute values.
B31_CRE_INCOME_JUNIOR_RW_LOW = _scalar_dec(
    "b31_cre_income_junior_rw_low"
)  # Art. 124I(3)(a): LTV ≤ 60%
B31_CRE_INCOME_JUNIOR_RW_MID = _scalar_dec(
    "b31_cre_income_junior_rw_mid"
)  # Art. 124I(3)(b): 60% < LTV ≤ 80%
B31_CRE_INCOME_JUNIOR_RW_HIGH = _scalar_dec(
    "b31_cre_income_junior_rw_high"
)  # Art. 124I(3)(c): LTV > 80%

B31_COMMERCIAL_INCOME_LTV_BANDS: list[dict[str, Decimal]] = _ltv_bands_from_pack(
    "b31_commercial_income_ltv_bands"
)

# =============================================================================
# COMMERCIAL REAL ESTATE — GENERAL (PRA PS1/26 Art. 124H)
# Not materially dependent on cash flows.
# Two treatments by counterparty type:
#   (1-2) Natural person / SME: Loan-splitting — 60% on portion up to 55% of
#         property value, counterparty RW on the residual.
#   (3)   Other counterparties: max(60%, min(counterparty RW, Art. 124I RW))
#         where Art. 124I RW is 100% (LTV ≤ 80%) or 110% (LTV > 80%).
#
# NOTE: The PRA adopted loan-splitting for CRE (Art. 124H), NOT the BCBS
# CRE20.85 preferential min(60%, counterparty RW) approach.
# =============================================================================

B31_COMMERCIAL_GENERAL_SECURED_RW = _scalar_dec("b31_commercial_general_secured_rw")
B31_COMMERCIAL_GENERAL_MAX_SECURED_RATIO = _scalar_dec(
    "b31_commercial_general_max_secured_ratio"
)  # 55% of property value

# =============================================================================
# ADC EXPOSURES (CRE20.87-88)
# =============================================================================

B31_ADC_RISK_WEIGHT = _scalar_dec("b31_adc_risk_weight")
B31_ADC_PRESOLD_RISK_WEIGHT = _scalar_dec("b31_adc_presold_risk_weight")

# =============================================================================
# OTHER REAL ESTATE — NON-QUALIFYING RE (PRA PS1/26 Art. 124J)
# RE that doesn't meet Art. 124A qualifying criteria (valuation, lien, etc.)
# Three sub-treatments based on property type and income dependence:
#   - Income-dependent: 150% flat
#   - RESI non-dependent: counterparty RW (no floor)
#   - CRE non-dependent: max(60%, counterparty RW)
# =============================================================================

B31_OTHER_RE_INCOME_DEPENDENT_RW = _scalar_dec("b31_other_re_income_dependent_rw")
B31_OTHER_RE_CRE_FLOOR_RW = _scalar_dec("b31_other_re_cre_floor_rw")

# =============================================================================
# CORPORATE CQS-BASED RISK WEIGHTS — BASEL 3.1 (PRA PS1/26 Art. 122(2) Table 6)
# Differs from CRR: CQS3 = 75% (was 100%). PRA retains CQS5 = 150% (BCBS: 100%).
# =============================================================================

B31_CORPORATE_RISK_WEIGHTS: dict[int | None, Decimal] = _int_cqs_rw_from_pack(
    "b31_corporate_risk_weights"
)

# Investment-grade corporate: 65% (PRA PS1/26 Art. 122(6)(a))
# Qualifying: publicly traded + investment grade external rating
# Only applies when institution has PRA permission to use IG assessment
B31_CORPORATE_INVESTMENT_GRADE_RW = _scalar_dec("b31_corporate_investment_grade_rw")

# Non-investment-grade corporate: 135% (PRA PS1/26 Art. 122(6)(b))
# Applies to unrated corporates that do NOT qualify as investment-grade
# when the institution has elected to use the IG assessment permission.
# Without IG assessment permission, all unrated corporates get 100%.
B31_CORPORATE_NON_INVESTMENT_GRADE_RW = _scalar_dec("b31_corporate_non_investment_grade_rw")

# SME corporate: 85% (CRE20.47)
# Qualifying: turnover <= EUR 50m, unrated
B31_CORPORATE_SME_RW = _scalar_dec("b31_corporate_sme_rw")

# =============================================================================
# SCRA-BASED INSTITUTION RISK WEIGHTS — BASEL 3.1 (CRE20.16-21)
# Standardised Credit Risk Assessment Approach for unrated institutions.
# Replaces CRR due-diligence assessment for unrated.
# Rated institutions use ECRA (same as CRR Art. 120-121).
# =============================================================================

# Long-term (>3m residual maturity) SCRA risk weights
B31_SCRA_RISK_WEIGHTS: dict[str, Decimal] = _str_rw_from_pack("b31_scra_risk_weights")

# Short-term (≤3m residual maturity) SCRA risk weights (PRA PS1/26 Art. 120A)
B31_SCRA_SHORT_TERM_RISK_WEIGHTS: dict[str, Decimal] = _str_rw_from_pack(
    "b31_scra_short_term_risk_weights"
)

# =============================================================================
# ECRA SHORT-TERM INSTITUTION RISK WEIGHTS — BASEL 3.1 (PRA PS1/26 Art. 120)
# For RATED institutions with residual maturity ≤ 3 months (Table 4).
# Long-term ECAI applied to short-term exposure: CQS 1-3 receive 20%;
# CQS 4-5 receive 50%; CQS 6 receives 150%.
# Trade finance ≤ 6 months also qualifies for short-term treatment (Art. 121(5)).
#
# Table 4A (PRA PS1/26 Art. 120(2B)) is the dedicated short-term ECAI
# assessment table — used when the institution carries a short-term-specific
# ECAI rating (signalled by `has_short_term_ecai=True` on the exposure).
# =============================================================================

B31_ECRA_SHORT_TERM_RISK_WEIGHTS: dict[int, Decimal] = _int_rw_from_pack(
    "b31_ecra_short_term_risk_weights"
)

# PRA PS1/26 Art. 120(2B) Table 4A: short-term ECAI assessment risk weights.
# Applies when the institution exposure carries a dedicated short-term ECAI
# rating (`has_short_term_ecai=True`), not a long-term rating mapped onto a
# short-term exposure (Table 4). Mapping has only 5 CQS bands — bands 4-5
# both attract 150%.
B31_ECRA_SHORT_TERM_ECAI_RISK_WEIGHTS: dict[int, Decimal] = _int_rw_from_pack(
    "b31_ecra_short_term_ecai_risk_weights"
)

# PRA PS1/26 Art. 122(3) Table 6A: short-term corporate ECAI assessment risk
# weights. Applies when a corporate exposure carries a dedicated short-term
# ECAI rating (`has_short_term_ecai=True`) AND original maturity ≤ 3 months,
# instead of mapping the long-term Table 6 weights onto the short-term
# exposure. Corporate analogue of Table 4A (institutions). The CRR has no
# short-term corporate ECAI table, so this is Basel-3.1-only. Note: unlike
# Art. 121(5) for institutions, Art. 122(3) does NOT extend the gate to
# trade-finance ≤ 6 months — the short-term gate is original maturity
# ≤ 3 months only. CQS 4-6 / Others all attract 150%.
B31_CORPORATE_SHORT_TERM_ECAI_RISK_WEIGHTS: dict[int, Decimal] = _int_rw_from_pack(
    "b31_corporate_short_term_ecai_risk_weights"
)

# =============================================================================
# RETAIL TRANSACTOR RISK WEIGHT — BASEL 3.1 (PRA PS1/26 Art. 123)
# Qualifying revolving retail exposures where obligor repays in full each period
# =============================================================================

B31_RETAIL_TRANSACTOR_RW = _scalar_dec("b31_retail_transactor_rw")  # 45% for QRRE transactors
B31_RETAIL_PAYROLL_LOAN_RW = _scalar_dec(
    "b31_retail_payroll_loan_rw"
)  # 35% for payroll/pension loans (Art. 123(4))
B31_RETAIL_NON_REGULATORY_RW = _scalar_dec(
    "b31_retail_non_regulatory_rw"
)  # 100% for non-regulatory retail (Art. 123(3)(c))

# =============================================================================
# CURRENCY MISMATCH MULTIPLIER — BASEL 3.1 (PRA PS1/26 Art. 123B / CRE20.93)
# Retail / RE exposures denominated in a different currency to the borrower's
# income source receive a 1.5x RW multiplier, capped at 150% absolute RW.
# =============================================================================

B31_CURRENCY_MISMATCH_MULTIPLIER: Decimal = _scalar_dec("b31_currency_mismatch_multiplier")
B31_CURRENCY_MISMATCH_RW_CAP: Decimal = _scalar_dec("b31_currency_mismatch_rw_cap")
B31_CURRENCY_MISMATCH_HEDGE_COVERAGE_FLOOR: Decimal = _scalar_dec(
    "b31_currency_mismatch_hedge_coverage_floor"
)
"""PRA PS1/26 Art. 123B(2) — currency-mismatch multiplier waived when hedge coverage >= 90%."""

# =============================================================================
# SA SPECIALISED LENDING — BASEL 3.1 (PRA PS1/26 Art. 122A-122B)
# New SA exposure class with risk weights distinct from general corporates.
# Rated SL exposures use the corporate CQS table (Art. 122A(3)).
# =============================================================================

B31_SA_SL_RISK_WEIGHTS: dict[str, Decimal] = _str_rw_from_pack("b31_sa_sl_risk_weights")

# =============================================================================
# SUBORDINATED DEBT RISK WEIGHT — BASEL 3.1 (CRE20.49)
# Flat 150% for all subordinated debt (institution + corporate)
# =============================================================================

B31_SUBORDINATED_DEBT_RW = _scalar_dec("b31_subordinated_debt_rw")

# =============================================================================
# DEFAULTED EXPOSURE RISK WEIGHTS — BASEL 3.1 (CRE20.88-90)
# =============================================================================

# High-risk exposure RW — Basel 3.1 (Art. 128): 150% flat, identical to the CRR
# value, single-sourced into the common rulepack pack (high_risk_rw).

B31_DEFAULTED_RW_HIGH_PROVISION = _scalar_dec(
    "b31_defaulted_rw_high_provision"
)  # Art. 127: provisions >= 20%
B31_DEFAULTED_RW_LOW_PROVISION = _scalar_dec(
    "b31_defaulted_rw_low_provision"
)  # Art. 127: provisions < 20%
B31_DEFAULTED_PROVISION_THRESHOLD = _scalar_dec(
    "b31_defaulted_provision_threshold"
)  # PRA PS1/26 Art. 127: 20% threshold
# Defaulted general RESI RE (non-income-dependent): 100% flat regardless of provisions
# PRA PS1/26 Art. 127 / CRE20.88 — Basel 3.1 simplification for owner-occupied housing
B31_DEFAULTED_RESI_RE_NON_INCOME_RW = _scalar_dec("b31_defaulted_resi_re_non_income_rw")

# =============================================================================
# COVERED BOND RISK WEIGHTS — BASEL 3.1 (PRA PS1/26 Art. 129(4) Table 7)
# PRA retained CRR Table 6A values unchanged (did NOT adopt BCBS CRE20.28
# reductions for CQS 2/4/5/6).
# =============================================================================

B31_COVERED_BOND_RISK_WEIGHTS: dict[int | None, Decimal] = _int_cqs_rw_from_pack(
    "b31_covered_bond_risk_weights"
)

# Unrated covered bond derivation from issuer SCRA grade via institution RW.
# Art. 129(5): unrated CB RW is derived from the issuing institution's own RW.
# Under B31, unrated institutions use SCRA grades which map to institution RWs.
# The derivation chain is: SCRA grade → institution RW → CB RW
# using the COVERED_BOND_UNRATED_DERIVATION_B31 table in crr_risk_weights.py.
#
# SCRA A_ENHANCED → institution 30% → CB 15% (derivation table: 0.30 → 0.15)
# SCRA A          → institution 40% → CB 20% (derivation table: 0.40 → 0.20)
# SCRA B          → institution 75% → CB 35% (derivation table: 0.75 → 0.35)
# SCRA C          → institution 150% → CB 100% (derivation table: 1.50 → 1.00)
B31_COVERED_BOND_UNRATED_FROM_SCRA: dict[str, Decimal] = _str_rw_from_pack(
    "b31_covered_bond_unrated_from_scra"
)


def _build_int_cqs_rw_df(
    weights: Mapping[int | None, Decimal],
    exposure_class: str,
    order: tuple[int | None, ...],
) -> pl.DataFrame:
    """Build a CQS risk-weight lookup DataFrame from an int-keyed dict.

    Used for Basel 3.1 tables whose constant dicts are keyed by the raw
    CQS integer (1..6, or None for unrated) rather than the CQS enum.
    """
    return pl.DataFrame(
        {
            "cqs": list(order),
            "risk_weight": [float(weights[k]) for k in order],
            "exposure_class": [exposure_class] * len(order),
        }
    ).with_columns(
        [
            pl.col("cqs").cast(pl.Int8),
            pl.col("risk_weight").cast(pl.Float64),
        ]
    )


_B31_CQS_RATED_ORDER: tuple[int, ...] = (1, 2, 3, 4, 5, 6)
_B31_CQS_ORDER_WITH_UNRATED: tuple[int | None, ...] = (1, 2, 3, 4, 5, 6, None)


@cites("PS1/26, paragraph 129")
def _create_b31_covered_bond_df() -> pl.DataFrame:
    """Create Basel 3.1 covered bond risk weight lookup DataFrame.

    PRA PS1/26 Art. 129(4) Table 7 — identical to CRR Table 6A.
    """
    return _build_int_cqs_rw_df(
        B31_COVERED_BOND_RISK_WEIGHTS,
        "COVERED_BOND",
        order=_B31_CQS_RATED_ORDER,
    )


def _create_b31_corporate_df() -> pl.DataFrame:
    """Create Basel 3.1 corporate risk weight lookup DataFrame."""
    return _build_int_cqs_rw_df(
        B31_CORPORATE_RISK_WEIGHTS,
        "CORPORATE",
        order=_B31_CQS_ORDER_WITH_UNRATED,
    )


@cites("PS1/26, paragraph 122")
def get_b31_combined_cqs_risk_weights() -> pl.DataFrame:
    """
    Get combined CQS-based risk weight table for Basel 3.1 joins.

    Uses Basel 3.1 corporate weights (CQS3=75%, CQS5=150%) and PRA PS1/26
    Art. 120 ECRA institution weights (CQS 2 = 30%).

    Returns:
        Combined DataFrame with columns: exposure_class, cqs, risk_weight
    """
    from rwa_calc.engine.sa.crr_risk_weight_tables import (
        _create_cgcb_df,
        _create_institution_df,
        _create_mdb_df,
        _create_pse_df,
        _create_rgla_df,
    )

    return pl.concat(
        [
            _create_cgcb_df().select(["exposure_class", "cqs", "risk_weight"]),
            _create_rgla_df().select(["exposure_class", "cqs", "risk_weight"]),
            _create_pse_df().select(["exposure_class", "cqs", "risk_weight"]),
            _create_mdb_df().select(["exposure_class", "cqs", "risk_weight"]),
            _create_institution_df(is_basel_3_1=True).select(
                ["exposure_class", "cqs", "risk_weight"]
            ),
            _create_b31_corporate_df().select(["exposure_class", "cqs", "risk_weight"]),
            _create_b31_covered_bond_df().select(["exposure_class", "cqs", "risk_weight"]),
        ]
    )


# =============================================================================
# POLARS EXPRESSION BUILDERS
# =============================================================================


class B31RealEstateRoute(NamedTuple):
    """The Basel 3.1 real-estate branches of the SA dispatcher, as predicates.

    Read FIRST MATCH WINS, in field order — exactly as
    ``risk_weights.py::_b31_append_real_estate_branches`` chains them. The
    dispatcher and ``with_b31_loan_split_parts`` both take them from
    ``b31_real_estate_route``, so the carrier can never describe a branch the
    weight did not take.
    """

    adc: pl.Expr  # Art. 124K
    other_re: pl.Expr  # Art. 124J: real estate failing Art. 124A
    commercial: pl.Expr  # Art. 124H / 124I
    residential: pl.Expr  # Art. 124F / 124G


def b31_real_estate_route(uc: pl.Expr) -> B31RealEstateRoute:
    """The real-estate branch predicates for the upper-cased class ``uc``.

    Preferential treatment requires an affirmative Art. 124A assessment. A
    secured exposure without that assessment follows Art. 124J.
    Commercial must be tested before residential: ``COMMERCIAL_MORTGAGE``
    contains ``MORTGAGE`` (``is_commercial_re_class``).

    The LTV-driven branches (Art. 124F-124I) need an LTV. The hierarchy stage
    derives one wherever a valued property is linked (``re_ltv.py``), so a null
    ``ltv`` here means one of two things (review CL-08 / RE-10):

    - property data but no value (a ``property_type`` with no market value and
      no LTV): the exposure is secured, but Art. 124A(1)(d) — "the value of the
      property is determined in accordance with Article 124D" — cannot be met,
      so it is an "other real estate exposure" and takes Art. 124J;
    - no property at all (a mortgage product label): not "an exposure secured
      by a charge on immovable property" (PS1/26 glossary, real estate
      exposure), so it falls through to its counterparty-class weight.

    Before, both took the Art. 124F-124I tables at an assumed LTV of 100%.
    """
    is_re_class = (
        is_commercial_re_class(uc)
        | is_residential_re_class(uc)
        | (pl.col("property_type").fill_null("").is_in(["residential", "commercial"]))
    )
    # Article 124(4) applies to every property securing the exposure.
    # Legacy result ledgers carry the exposure-level assessment alone. The newer
    # aggregate can veto it when another property in the pledge does not qualify.
    non_qualifying_pledge = pl.coalesce(
        pl.selectors.by_name("re_collateral_non_qualifying", require_all=False), pl.lit(False)
    )
    is_non_qualifying = ~pl.col("is_qualifying_re").eq_missing(
        True
    ) | non_qualifying_pledge.eq_missing(True)
    has_ltv = pl.col("ltv").is_not_null()
    is_unvalued_property = pl.col("property_type").is_not_null() & ~has_ltv
    return B31RealEstateRoute(
        adc=pl.col("is_adc").fill_null(False),
        other_re=((is_non_qualifying & has_ltv) | is_unvalued_property) & is_re_class,
        commercial=is_commercial_re_class(uc) & has_ltv,
        residential=is_residential_re_class(uc) & has_ltv,
    )


@cites("PS1/26, paragraph 124F")
@cites("PS1/26, paragraph 124H")
def with_b31_loan_split_parts(
    lf: pl.LazyFrame, uc: pl.Expr, counterparty_rw_col: str = "_cqs_risk_weight"
) -> pl.LazyFrame:
    """Record the two parts of every Art. 124F(1) / 124H(1) loan-split weight.

    The dispatcher prices a loan-split exposure at ONE exposure-weighted weight:
    the part "up to 55% of the value of the property" at 20% (60% commercial) and
    "the residual part of the exposure, if any" at the Art. 124L counterparty
    weight (PS1/26 Art. 124F(1), 124H(1)). OF 07.00 must report it "in two parts,
    against the risk weight applied to the portion up to 55% of the value of the
    property, and against the portion above 55%" (PS1/26 Annex II p.94), and only
    this step knows the residual weight, so it writes three carriers:

    - ``sa_loan_split_secured_share``: the share of the exposure at the secured weight
    - ``sa_loan_split_secured_rw``: Art. 124F(1)(a) 20% / Art. 124H(1)(a) 60%
    - ``sa_loan_split_residual_rw``: the Art. 124L counterparty weight

    Non-null ONLY where the weight the dispatcher has just set IS that two-part
    weight: the route's own predicates in its own order (not ADC, not Art. 124J,
    not materially dependent; commercial to a natural person or SME, else
    residential), ``risk_weight`` equal to the blend (so an earlier dispatcher
    branch — sub debt, a domestic sovereign — that also matched is excluded), and
    a share strictly between 0 and 1 (a loan inside the cap has no second part).
    Every input is the one the weight itself was computed from, so the parts
    reproduce the weight exactly. Must run while ``counterparty_rw_col`` is still
    on the frame.

    A record, never a change: no risk weight or RWEA reads the carriers. A later
    step (Art. 127 default, CRM substitution, Art. 123B) may still re-weight a row
    that carries them; they then no longer describe it, which is why a reader
    checks the row's weight against the blend again (``reporting/kernel/rw_parts.py``).

    Args:
        lf: Frame whose ``risk_weight`` the Basel 3.1 dispatcher has just set.
        uc: The upper-cased exposure class the dispatcher routed on.
        counterparty_rw_col: The pre-override counterparty risk weight.

    Returns:
        ``lf`` with the three carriers.
    """
    route = b31_real_estate_route(uc)
    inputs = _b31_re_inputs()
    loan_split = ~(route.adc | route.other_re | inputs.is_income)
    is_cre = loan_split & route.commercial & _b31_cre_person_or_sme()
    is_rre = loan_split & ~route.commercial & route.residential
    cre = _b31_cre_split_terms(inputs, _b31_cre_counterparty_rw(counterparty_rw_col))
    rre = _b31_rre_split_terms(inputs, counterparty_rw_col)

    def per_branch(cre_term: pl.Expr, rre_term: pl.Expr) -> pl.Expr:
        return pl.when(is_cre).then(cre_term).when(is_rre).then(rre_term)

    share = per_branch(cre.share, rre.share)
    is_two_part = (
        (pl.col("risk_weight") == per_branch(cre.weight(), rre.weight()))
        & (share > 0.0)
        & (share < 1.0)
    )
    return lf.with_columns(
        pl.when(is_two_part).then(share).alias(LOAN_SPLIT_SECURED_SHARE_COL),
        pl.when(is_two_part)
        .then(per_branch(cre.secured_rw, rre.secured_rw))
        .alias(LOAN_SPLIT_SECURED_RW_COL),
        pl.when(is_two_part)
        .then(per_branch(cre.residual_rw, rre.residual_rw))
        .alias(LOAN_SPLIT_RESIDUAL_RW_COL),
    )


def b31_residential_rw_expr(
    counterparty_rw_col: str = "_cqs_risk_weight",
) -> pl.Expr:
    """
    Polars expression for Basel 3.1 residential RE risk weights.

    General residential (Art. 124F): Loan-splitting approach — 20% on the
    secured portion (up to 55% of property value minus prior charges),
    counterparty RW on the residual per Art. 124L counterparty type table.
    Art. 124F(2): Junior charges reduce the 55% threshold.

    Income-producing residential (Art. 124G, Table 6B): Whole-loan approach
    with LTV-band risk weights applied to the entire exposure.
    Art. 124G(2): 1.25x multiplier when junior lien AND LTV > 50%.

    Art. 124L counterparty type table for RRE residual risk weight
    (``_b31_art_124l_cp_rw_expr``):
      - Natural person that is not an SME / SME within the retail conditions
        (inside the limit and in a retail pool): 75%
      - Other SME: 85%
      - Social housing: max(75%, unsecured counterparty RW); a social housing
        SME takes its SME limb on this whole-loan route, whose counterparty RW
        column is not the obligor's unsecured weight (see the helper)
      - Other (corporate, institution, etc.): full unsecured counterparty RW

    Requires columns: ltv (Float64), has_income_cover (Boolean),
        prior_charge_ltv (Float64), cp_is_natural_person (Boolean),
        is_sme (Boolean), qualifies_as_retail (Boolean),
        cp_is_managed_as_retail (Boolean), cp_is_social_housing (Boolean),
        and the counterparty RW column

    Args:
        counterparty_rw_col: Column containing the counterparty risk weight

    Returns:
        Expression resolving to the risk weight
    """
    inputs = _b31_re_inputs()
    ltv = inputs.ltv
    is_junior = inputs.prior_charge > 0.0

    # General residential (PRA PS1/26 Art. 124F) — loan-splitting. Art. 124F(2):
    # junior charges reduce the 55% threshold; Art. 124L routes the residual.
    general = _b31_rre_split_terms(inputs, counterparty_rw_col).weight()

    # Income-producing residential (PRA PS1/26 Art. 124G, Table 6B)
    base_income = b31_income_property_band_expr(ltv, "b31_residential_income_ltv_bands")
    # Art. 124G(2): 1.25x multiplier for junior positions when LTV > 50%.
    # The multiplied RW is NOT capped at the 105% table maximum — e.g.
    # LTV > 100% gives 105% × 1.25 = 131.25%. (Contrast with Art. 124I(3)
    # CRE, which uses absolute RWs rather than multipliers.)
    junior_multiplier = (
        pl.when(is_junior & (ltv > float(B31_RESI_INCOME_JUNIOR_LTV_THRESHOLD)))
        .then(pl.lit(float(B31_RESI_INCOME_JUNIOR_MULTIPLIER)))
        .otherwise(pl.lit(1.0))
    )
    income = base_income * junior_multiplier

    return pl.when(inputs.is_income).then(income).otherwise(general)


def b31_commercial_rw_expr(counterparty_rw_col: str = "_cqs_risk_weight") -> pl.Expr:
    """
    Polars expression for Basel 3.1 commercial RE risk weights.

    General CRE routes by counterparty type (PRA Art. 124H):
      - Natural person / SME (Art. 124H(1-2)): Loan-splitting — 60% on portion
        up to 55% of property value (reduced by prior charges per Art. 124F(2)),
        counterparty RW on the residual.
      - Other counterparties (Art. 124H(3)): max(60%, min(counterparty_RW,
        Art. 124I RW)). This prevents large corporates from getting the
        favourable loan-splitting treatment. The Art. 124I RW is the whole
        article's — Art. 124I(3)'s junior-charge weight where a charge not held
        by the institution ranks ahead (review CL-10) — and the counterparty RW
        is the obligor's Art. 122 weight by CQS (``_b31_cre_other_counterparty_rw``).

    Income-producing CRE (PRA Art. 124I): 100% (LTV ≤ 80%), 110% (LTV > 80%).
    Art. 124I(3): Junior-charge absolute RWs (replace base): ≤60%→100%, 60-80%→125%, >80%→137.5%.

    Requires columns: ltv, has_income_cover, cp_is_natural_person, is_sme,
        prior_charge_ltv, and the counterparty RW column

    Args:
        counterparty_rw_col: Column containing the CQS-based counterparty risk weight

    Returns:
        Expression resolving to the risk weight
    """
    inputs = _b31_re_inputs()
    ltv = inputs.ltv
    cp_rw = _b31_cre_counterparty_rw(counterparty_rw_col)
    is_junior = inputs.prior_charge > 0.0

    # Income-producing CRE (PRA Art. 124I): 100% ≤80% LTV, 110% >80% LTV
    base_income_rw = b31_income_property_band_expr(ltv, "b31_commercial_income_ltv_bands")
    # Art. 124I(3): Junior charges replace the base with absolute RWs (not multipliers)
    junior_income_rw = (
        pl.when(ltv <= 0.60)
        .then(pl.lit(float(B31_CRE_INCOME_JUNIOR_RW_LOW)))
        .when(ltv <= 0.80)
        .then(pl.lit(float(B31_CRE_INCOME_JUNIOR_RW_MID)))
        .otherwise(pl.lit(float(B31_CRE_INCOME_JUNIOR_RW_HIGH)))
    )
    income_rw = pl.when(is_junior).then(junior_income_rw).otherwise(base_income_rw)

    # General CRE — natural person/SME (Art. 124H(1-2)): loan-splitting.
    # Art. 124H(2): junior charges reduce the 55% threshold.
    loan_split_rw = _b31_cre_split_terms(inputs, cp_rw).weight()

    # General CRE — other counterparties (Art. 124H(3)): the higher of 60% and
    # the lower of (i) the counterparty's Art. 124L(1)(e) weight and (ii) "the
    # risk weight that would be assigned to the exposure under Article 124I if
    # the exposure was materially dependent on the cash-flows generated by the
    # property". (ii) names the whole of Art. 124I, so a junior charge takes
    # the Art. 124I(3) weight (review CL-10; the cap used to read the
    # Art. 124I(1)/(2) base table only).
    other_cp_rw = pl.max_horizontal(
        pl.lit(float(B31_COMMERCIAL_GENERAL_SECURED_RW)),
        pl.min_horizontal(_b31_cre_other_counterparty_rw(counterparty_rw_col), income_rw),
    )

    # Route general CRE based on counterparty type: natural person or SME ->
    # loan-splitting (Art. 124H(1-2)); other counterparties -> Art. 124H(3).
    general = pl.when(_b31_cre_person_or_sme()).then(loan_split_rw).otherwise(other_cp_rw)

    return pl.when(inputs.is_income).then(income_rw).otherwise(general)


def b31_adc_rw_expr() -> pl.Expr:
    """
    Polars expression for Basel 3.1 ADC risk weights (Art. 124K).

    - 150% for all ADC exposures (Art. 124K(1))
    - 100% for qualifying **residential** ADC only (Art. 124K(2))
    - Commercial ADC always receives 150% — no pre-sold concession

    Requires columns: is_presold (Boolean), property_type (String)

    Returns:
        Expression resolving to 1.50 or 1.00
    """
    is_residential = (
        pl.col("property_type").fill_null("").str.to_lowercase() == PropertyType.RESIDENTIAL
    )
    is_qualifying = is_residential & pl.col("is_presold").fill_null(False)
    return (
        pl.when(is_qualifying)
        .then(pl.lit(float(B31_ADC_PRESOLD_RISK_WEIGHT)))
        .otherwise(pl.lit(float(B31_ADC_RISK_WEIGHT)))
    )


def b31_other_re_rw_expr(counterparty_rw_col: str = "_cqs_risk_weight") -> pl.Expr:
    """
    Polars expression for Basel 3.1 Other RE risk weights (Art. 124J).

    Applies to non-qualifying RE — real estate that fails Art. 124A criteria
    (e.g., incomplete property, no independent valuation, no first charge).

    Three sub-treatments:
    - Income-dependent: 150% flat
    - RESI non-dependent: Art. 124L counterparty-type RW (no floor)
    - CRE non-dependent: max(60%, Art. 124L counterparty-type RW)

    The non-income residual resolves the counterparty RW through the full
    Art. 124L(1) type table via the shared ``_b31_art_124l_cp_rw_expr`` helper —
    Art. 124J has no counterparty gate, so every limb is reachable,
    including social housing and the "other" full unsecured fallback:
      - SME within the retail conditions (incl. a retail pool): 75% (Art. 124L(1)(b))
      - Other SME: 85% (Art. 124L(1)(c))
      - Natural person that is not an SME: 75% (Art. 124L(1)(a))
      - Residential exposure that is a social housing exposure: max(75%,
        unsecured counterparty RW) (Art. 124L(1)(d)); a social housing SME
        takes the higher of that and its SME limb wherever the row holds its
        unsecured weight (a carried RE_OBLIGOR_UNSECURED_RW_COL, or a rated
        corporate-class row's CQS join), and its SME limb on any other row
      - Other (corporate, institution, etc.): full unsecured RW (Art. 124L(1)(e))
    The commercial branch does not pass the property test to the helper, so a
    social housing obligor's commercial property also takes max(75%, cp) where
    limb (e) gives cp - conservative, a filed residual (P1.517; see the helper).

    The unsecured counterparty RW of limbs (d)(ii) and (e) is "the risk weight
    that would be assigned to an unsecured exposure to that counterparty". On a
    leg the RE splitter re-classed to ``commercial_mortgage`` /
    ``residential_mortgage`` that is the carried ``RE_OBLIGOR_UNSECURED_RW_COL``
    (``engine/sa/re_obligor_rw.py``): the leg's own class has no CQS table, so
    ``counterparty_rw_col`` is empty there and used to give 100% whatever the
    obligor's rating (P5.13). Every other row - an unsplit row in its obligor's
    class, an IRB row's SA-equivalent - carries no carrier and reads its own
    ``counterparty_rw_col``, null-filled to the unrated corporate 100%. On a
    corporate-class row that join is Art. 122(2) Table 6 at the obligor's own CQS,
    the obligor's unsecured weight where it is rated and outside the retail
    conditions (``_b31_cqs_join_is_unsecured_rw``), so a social housing SME there
    takes the higher-of too - as the SA split of the same loan does through the
    carrier (P1.496 review F1: a CQS 5 one 1,350,000 on a 900,000 loan where its
    SME limb alone gave 765,000).

    Requires columns: has_income_cover (Boolean), property_type (String),
                      cp_is_natural_person (Boolean), is_sme (Boolean),
                      qualifies_as_retail (Boolean), cp_is_managed_as_retail
                      (Boolean), cp_is_social_housing (Boolean),
                      counterparty_rw_col (Float64); optionally
                      RE_OBLIGOR_UNSECURED_RW_COL (Float64)

    Returns:
        Expression resolving to Art. 124J risk weight
    """
    is_income = pl.col("has_income_cover").fill_null(False)
    carried_rw = pl.coalesce(
        cs.by_name(RE_OBLIGOR_UNSECURED_RW_COL, require_all=False), pl.lit(None, dtype=pl.Float64)
    )
    cp_rw = pl.coalesce(carried_rw, pl.col(counterparty_rw_col)).fill_null(1.0)
    is_resi = is_residential_property()

    # Art. 124L(1) — Counterparty type routing for the Art. 124J non-income
    # residual. Art. 124J has no counterparty gate, so every limb of the shared
    # Art. 124L helper is reachable (incl. social housing and the "other"
    # full-unsecured fallback). The residential weight passes the property test
    # (limb (d)); the commercial one does not (P1.517). A social housing SME
    # takes the higher of its SME limb and limb (d) where cp_rw is the obligor's
    # own unsecured weight: the carried one, or a rated corporate row's CQS join.
    resi_rw = _b31_art_124l_cp_rw_expr(
        cp_rw,
        residential=pl.lit(True),
        obligor_unsecured=carried_rw.is_not_null() | _b31_cqs_join_is_unsecured_rw(),
    )
    cre_rw = _b31_art_124l_cp_rw_expr(cp_rw)

    # Income-dependent: 150% regardless of property type (Art. 124J(1))
    # Non-dependent RESI: Art. 124L counterparty-type RW, no floor (Art. 124J(2))
    # Non-dependent CRE: max(60%, Art. 124L counterparty-type RW) (Art. 124J(3)(b))
    return (
        pl.when(is_income)
        .then(pl.lit(float(B31_OTHER_RE_INCOME_DEPENDENT_RW)))
        .when(is_resi)
        .then(resi_rw)
        .otherwise(pl.max_horizontal(pl.lit(float(B31_OTHER_RE_CRE_FLOOR_RW)), cre_rw))
    )


@cites("PS1/26, paragraph 124F")
@cites("PS1/26, paragraph 124H")
@cites("PS1/26, paragraph 124J")
@cites("PS1/26, paragraph 124L")
def with_b31_re_split_residual_rw(lf: pl.LazyFrame, uc: pl.Expr) -> pl.LazyFrame:
    """Weight the ``_res`` leg of a real-estate split at its Art. 124L counterparty weight.

    The RE splitter cuts a property-secured loan at 55% of the property value. The
    ``_sec`` leg is re-classed to a real-estate class and priced by the branches
    above; the ``_res`` leg (``re_split_role == "residual"``) keeps its obligor's
    class, so the override chain has just priced it at that class's own weight -
    "the risk weight that would be assigned to an unsecured exposure to that
    counterparty", because the leg carries no property. The rule gives the
    residual part the Art. 124L weight instead: Art. 124F(1)(b) and 124H(1)(b)
    for a qualifying exposure ("the risk weight of the counterparty ... in
    accordance with Article 124L"), and Art. 124J(2) / (3) for a non-qualifying
    one, which weigh the WHOLE exposure at Art. 124L (residential) or the higher
    of 60% and Art. 124L (commercial). This step re-weights the leg at
    ``_b31_art_124l_cp_rw_expr`` of its class weight: limbs (a)-(c) (natural
    person 75%, SME 75% / 85%) replace it, limb (d) floors it at 75% for a social
    housing body, and limb (e) keeps it. Before P1.496 the class weight stood, in
    both directions: a CQS 1 social housing body or SME took 20% where 75% / 85%
    is due, while a sole trader booked corporate took 100% where 75% is due and a
    CQS 4-6 SME outside a retail pool 100% / 150% where limb (c) gives 85% - limbs
    (a)-(c) do not depend on a rating. A specialised lending SME's leg moves too:
    Art. 122A(1) makes specialised lending "a corporate exposure that is not a real
    estate exposure", so its Art. 122B weight (130% pre-operational project
    finance, 100% operational / object / commodities finance, 80% high-quality
    operational project finance) gives way to its SME limb. That is limb (c) 85%
    for one outside a retail pool, and limb (b) 75% for one in a retail pool
    inside the GBP 880,000 limit, because ``_b31_sme_predicates`` reads the
    Art. 123(1)(b) conditions whatever the class; the SA ladder's SME retail 75%
    never reached the leg, since it gates on an SME class. So the high-quality
    operational project finance SME rises (80% to 85%) only outside a pool; a
    pooled one falls (80% to 75%), as every pooled one does.

    The parent's property, read from the splitter's provenance
    (``re_split_property_type``), settles two things. Limb (d) applies only to
    "residential real estate exposures", so it is gated on a residential or mixed
    parent; Art. 124J(3)'s 60% floor applies to a non-qualifying commercial or
    mixed parent. A mixed parent's residual covers both kinds, and each is
    applied to all of it. That is a filed residual (P1.539), not an intended reading, and
    conservative on the share the limb does not cover only where the commercial
    property is attested not dependent: Art. 124(4) splits a mixed exposure pro
    rata, and the commercial part of an obligor that is not a natural person or
    SME takes Art. 124H(3). Measured on a CQS 1 social housing body, qualifying,
    900,000 on 600,000 residential + 400,000 commercial, attested not dependent:
    ``_res`` 262,500 (limb (d) on all of it), the loan 460,500 against the 439,500
    the pro-rata reading gives - 21,000 over. With the flag unreported the loan is
    the same 460,500, but its commercial part is then materially dependent (Art.
    124E(6)) and due Art. 124I: 619,500, 159,000 short. The engine has no per-part
    dependent route, so such a loan is kept not dependent and split (``RE008``),
    and this step's Art. 124L weight - right for a loan that is not dependent -
    moves it wherever the limb differs from the class weight it replaces: down
    against the rule where the limb is lower (a CQS 5 SME 723,000 -> 495,500
    against 720,000, from 3,000 over to 224,500 short; an unrated sole trader
    548,000 -> 460,500 against 619,500, or 720,000 on the strict reading of its
    unknown property count), up where it is higher (a CQS 1 SME
    268,000 -> 495,500). Limb (e) leaves the loan on either side of the rule (a
    CQS 1 corporate 268,000, a CQS 5 one 811,000, against 720,000). That residual,
    in either direction, is owned by P1.533 and pinned in
    ``tests/integration/test_re_split_residual_art_124l_pipeline.py``.
    (The split admits a commercial-only parent only for a natural person or SME,
    re_split/flagging.py, whom limbs (a)-(c) catch first at 75% / 85%, so on a
    commercial-only residual from the pipeline limb (d) is not reached and the
    60% floor does not bind.)

    Two kinds of row keep the chain's weight: a leg with no ``residual`` role (every
    unsplit row, every ``_sec`` / ``whole`` leg, every CRR row - this runs on the
    Basel 3.1 chain only), and a subordinated debt instrument, which Art. 112
    Table A2 places in the subordinated debt class above real estate (Art. 133(5)
    150%, ``is_b31_subordinated_debt``). Art. 140(2) and Art. 127 run after this
    step, as they do after the chain. IRB rows are never split, so their
    SA-equivalent is not reached.

    Art. 123B also runs after this step (``apply_currency_mismatch_multiplier``) and
    multiplies "the applicable risk weight, calculated according to Articles 123 and
    124F to 124L" on a residential real estate exposure to a natural person with a
    currency mismatch, but it scopes by exposure class, so a sole trader's leg, still
    ``corporate`` / ``corporate_sme``, misses it while the ``_sec`` leg takes it. That is
    a filed capital-understating residual owned by P7.46 (Art. 123B scope), which this
    step's 75% / 85% widens: on a qualifying 900,000 loan on 1,000,000, 427,500 where
    558,750 is due (515,000 before P1.496), and for a CQS 5 SME sole trader 462,500 where
    611,250 is due (690,000 before); pinned in
    ``tests/integration/test_re_split_residual_art_124l_pipeline.py``.

    Where a fixed limb (a)-(c) weight replaces the class weight (with or without
    the 60% floor) the leg's output no longer depends on the table key the ladder
    read, so ``sa_rw_table_key`` is superseded on the same predicate
    (``table_key_provenance.supersede_key``, P5.42). Limbs (d) and (e) read the
    class weight and keep the key.

    Args:
        lf: Frame whose ``risk_weight`` and ``sa_rw_table_key`` the Basel 3.1
            override chain has just set.
        uc: The upper-cased exposure class the chain routed on.

    Returns:
        ``lf`` with ``risk_weight`` re-weighted on the split ``_res`` legs.
    """
    role = pl.coalesce(
        cs.by_name("re_split_role", require_all=False), pl.lit(None, dtype=pl.String)
    )
    parent_property = pl.coalesce(
        cs.by_name("re_split_property_type", require_all=False), pl.lit(None, dtype=pl.String)
    )
    # Null reads as qualifying, as on the real-estate route (b31_real_estate_route).
    non_qualifying = pl.coalesce(
        cs.by_name("is_qualifying_re", require_all=False), pl.lit(None, dtype=pl.Boolean)
    ).eq_missing(False)
    has_residential = parent_property.is_in([PropertyType.RESIDENTIAL.value, "mixed"])
    has_commercial = parent_property.is_in([PropertyType.COMMERCIAL.value, "mixed"])
    # The leg carries no property, so its chain weight is the obligor's unsecured one.
    limbs = _b31_art_124l_limbs(has_residential, obligor_unsecured=pl.lit(True))
    art_124l_rw = _b31_art_124l_weight(pl.col("risk_weight"), limbs)
    residual_rw = (
        pl.when(non_qualifying & has_commercial)
        .then(pl.max_horizontal(pl.lit(float(B31_OTHER_RE_CRE_FLOOR_RW)), art_124l_rw))
        .otherwise(art_124l_rw)
    )
    is_residual_leg = role.eq_missing("residual") & ~is_b31_subordinated_debt(uc)
    return lf.with_columns(
        pl.when(is_residual_leg)
        .then(residual_rw)
        .otherwise(pl.col("risk_weight"))
        .alias("risk_weight"),
        # A fixed (a)-(c) weight does not read the class weight it replaces (P5.42).
        supersede_key(is_residual_leg & limbs.fixed),
    )


@cites("PS1/26, paragraph 122B")
def b31_sa_sl_rw_expr() -> pl.Expr:
    """
    Polars expression for Basel 3.1 SA specialised lending risk weights.

    PRA PS1/26 Art. 122A-122B. Unrated SL exposures get type-specific risk
    weights rather than falling through to corporate 100%.

    Project finance by phase — Art. 122B(2)(c): "130% during the
    pre-operational phase, and (subject to paragraph 4) 100% during the
    operational phase"; Art. 122B(4): 80% where the exposure "is in the
    operational phase and is considered high quality" (the firm's
    ``high_quality_operational`` attestation of the Art. 122B(5) criteria).
    Art. 122B(3) defines the operational phase by conditions the firm must
    show, so only the two operational values buy the lower weights and every
    other phase — ``pre_operational``, null, unrecognised — takes 130%. The
    classifier already resolves an unevidenced phase to ``pre_operational``
    (``engine/classify/attributes.py::resolve_sl_project_phase``, SA006);
    the ``otherwise`` here keeps a frame that bypasses it conservative too.

    Requires columns: sl_type (String), sl_project_phase (String, optional)

    Returns:
        Expression resolving to the SL-specific risk weight
    """
    sl = pl.col("sl_type").fill_null("").str.to_lowercase()
    # cast: an all-null carrier on a hand-built frame arrives as dtype Null.
    phase = pl.col("sl_project_phase").cast(pl.String).str.to_lowercase()

    return (
        pl.when(sl.str.contains("object"))
        .then(pl.lit(float(B31_SA_SL_RISK_WEIGHTS["object_finance"])))
        .when(sl.str.contains("commodit"))
        .then(pl.lit(float(B31_SA_SL_RISK_WEIGHTS["commodities_finance"])))
        .when(sl.str.contains("project"))
        .then(
            pl.when(phase == ProjectPhase.OPERATIONAL.value)
            .then(pl.lit(float(B31_SA_SL_RISK_WEIGHTS["project_finance_operational"])))
            .when(phase == ProjectPhase.HIGH_QUALITY_OPERATIONAL.value)
            .then(pl.lit(float(B31_SA_SL_RISK_WEIGHTS["project_finance_high_quality"])))
            .otherwise(pl.lit(float(B31_SA_SL_RISK_WEIGHTS["project_finance_pre_operational"])))
        )
        .otherwise(pl.lit(1.00))  # fallback for unknown SL types
    )


def _b31_art_124l_cp_rw_expr(
    cp_rw: pl.Expr,
    *,
    residential: pl.Expr | None = None,
    obligor_unsecured: pl.Expr | None = None,
) -> pl.Expr:
    """
    Art. 124L counterparty-type residual risk weight.

    Shared by the Art. 124F RRE, Art. 124H CRE and Art. 124J Other-RE routers and
    the split ``_res`` leg (``with_b31_re_split_residual_rw``) — resolves the
    unsecured/residual leg RW from the counterparty type:
      - SME within the retail conditions: 75% (Art. 124L(1)(b))
      - Other SME: 85% (Art. 124L(1)(c))
      - Natural person that is not an SME: 75% (Art. 124L(1)(a))
      - Residential exposure that is a social housing exposure: max(75%,
        unsecured counterparty RW) (Art. 124L(1)(d))
      - Other (corporate, institution, etc.): full unsecured RW (Art. 124L(1)(e))

    Limb (b) is "an SME that would meet the qualifying conditions for a retail
    exposure if Article 123(2) was disapplied" - Art. 123(1)(b)(i)-(iii). The
    classifier's ``qualifies_as_retail`` carries only (ii), the GBP 880,000 limit
    (an SME auto-qualifies under Art. 123A(1)(a) once inside it), so limb (b) also
    needs (iii) "one of a significant number of exposures with similar
    characteristics", ``cp_is_managed_as_retail`` - the flag the SA ladder's SME
    retail 75% gates on. An SME outside a retail pool is limb (c), 85% (P1.496
    review; limb (b) used to read the limit alone).

    The SME limbs are tested before the natural-person one because limb (a) is
    "for an exposure to a natural person or persons that is not an exposure to an
    SME": a sole trader who is an SME is limb (b) or (c), so one outside the
    retail conditions takes 85%, not 75% (P1.496; the natural-person flag used to
    be tested first).

    Limb (d) reads "for residential real estate exposures that are social
    housing exposures". ``residential`` is that test where the caller has it (the
    Art. 124F route, Art. 124J(2) and the split ``_res`` leg pass it). Without it
    this helper keys limb (d) on ``cp_is_social_housing`` alone, so on the
    Art. 124J(3) commercial route a social housing obligor takes max(75%, cp)
    where limb (e) gives cp. Conservative wherever cp < 75%; a filed residual
    (P1.517, from the P5.13 review), not fixed here. The commercial Art. 124H routes do not
    reach it: the Art. 124H(1) residual is gated to a natural person or SME and
    passes ``residential`` False, and Art. 124H(3) reads
    ``_b31_cre_other_counterparty_rw`` instead. Limb (d) also covers "residential real
    estate exposures to an association or cooperative of natural persons under point
    (e) of Article 124E(1)"; no input flag marks one, so such an obligor takes limb (e)
    here - a pre-existing residual (the spec's Other Real Estate "Known residuals").

    A social housing body that is also an SME meets limb (b) or (c) and, on a
    residential exposure, limb (d); Art. 124L states no precedence between them.
    It takes the higher of the two, the reading P1.496 takes because no reading of
    the article puts it below the rule (testing (d) first would lower a rated
    CQS 1-3 non-retail one from (c) 85% to (d) 75%; testing (b)/(c) first would
    lower a CQS 4-6 one from (d)(ii) 100% / 150% to (c) 85%). It is one
    ``max_horizontal`` in ``_b31_art_124l_weight``, so the owner can reverse it
    there. The higher of the two reads limb (d)(ii), "the risk weight that would
    be assigned to an unsecured exposure to that counterparty", so it applies only
    where ``residential`` holds AND ``obligor_unsecured`` says ``cp_rw`` is that
    weight, which is everywhere the engine holds it: the split ``_res`` leg, whose
    chain weight it is; on the Art. 124J route, a re-classed leg carrying
    ``RE_OBLIGOR_UNSECURED_RW_COL``; and, also on the Art. 124J route, a rated
    corporate-class row outside the retail conditions, whose CQS join is
    Art. 122(2) Table 6 at the obligor's own CQS (``_b31_cqs_join_is_unsecured_rw``
    - an IRB row's SA-equivalent, or an SA loan the splitter cannot cut because
    its property has no value; P1.496 review F1). Everywhere else the SME limbs
    win, as before, because ``cp_rw`` is not that weight: on a mortgage-class row
    - an Art. 147(5) ``retail_mortgage``, the Art. 124F whole loan - the join is
    empty and null-filled to 100% whatever the obligor is (the higher-of there
    gave a pooled CQS 1 social housing SME 460,000 / 900,000 on a 900,000 loan
    where 372,500 / 675,000 is due); on an unrated corporate row it is the unrated
    corporate 100% where an unrated SME's own weight is 85%; and for an SME within
    the retail conditions it is the corporate table where its own weight is the
    Art. 123 regulatory retail 75%. In the last two cases the SME limb is also the
    higher-of on the real weight (85% / 75%). A non-SME social housing body on
    mortgage-class rows reads the same 100% through limb (d) alone - a filed
    residual (P1.540), unchanged here.

    The type flags are optional pipeline columns (HIERARCHY_OUTPUT_SCHEMA /
    CLASSIFIER_OUTPUT_SCHEMA). They are resolved via coalesce against the schema
    default (False) so the expression is safe to evaluate against a frame that
    omits them — routing then falls back to the "other"/``cp_rw`` limb rather
    than raising ColumnNotFound. Callers that gate on counterparty type before
    using the result (e.g. the Art. 124H(1) loan-split leg, reachable only for
    natural-person/SME rows) get identical values from the unreachable limbs.

    Args:
        cp_rw: Expression for the unsecured counterparty risk weight (already
            ``fill_null``-ed by the caller to its framework default).
        residential: Whether the exposure is a residential real estate exposure,
            for limb (d). None keys limb (d) on the social-housing flag alone (see
            above); a null value reads as not residential.
        obligor_unsecured: Whether ``cp_rw`` is the obligor's own unsecured
            weight (limb (d)(ii)), which a social housing SME's higher-of needs.
            None or a null value reads as not, and the SME limbs win.

    Returns:
        Expression resolving to the Art. 124L counterparty-type risk weight.
    """
    return _b31_art_124l_weight(
        cp_rw, _b31_art_124l_limbs(residential, obligor_unsecured=obligor_unsecured)
    )


def _b31_art_124l_weight(cp_rw: pl.Expr, limbs: _Art124lLimbs) -> pl.Expr:
    """The Art. 124L(1) weight for resolved limb predicates (``_b31_art_124l_cp_rw_expr``)."""
    sme_rw = (
        pl.when(limbs.retail_sme)
        .then(pl.lit(float(B31_RRE_RESIDUAL_RW_RETAIL_SME)))  # Art. 124L(1)(b)
        .otherwise(pl.lit(float(B31_RRE_RESIDUAL_RW_OTHER_SME)))  # Art. 124L(1)(c)
    )
    # Art. 124L(1)(d): the higher of (i) 75% and (ii) the unsecured weight.
    social_housing_rw = pl.max_horizontal(
        pl.lit(float(B31_RRE_RESIDUAL_RW_SOCIAL_HOUSING_FLOOR)), cp_rw
    )
    return (
        pl.when(limbs.sme_social_housing)
        .then(pl.max_horizontal(sme_rw, social_housing_rw))  # (b)/(c) and (d): the higher
        .when(limbs.sme)
        .then(sme_rw)
        .when(limbs.natural_person)
        .then(pl.lit(float(B31_RRE_RESIDUAL_RW_NATURAL_PERSON)))  # (a): not an SME
        .when(limbs.social_housing)
        .then(social_housing_rw)
        .otherwise(cp_rw)  # Art. 124L(1)(e): full unsecured counterparty RW
    )


class _Art124lLimbs(NamedTuple):
    """The Art. 124L(1) limb predicates, shared by the weight and its table-key record."""

    retail_sme: pl.Expr  # (b): an SME within the Art. 123(1)(b) retail conditions
    sme: pl.Expr  # (b) or (c)
    natural_person: pl.Expr  # (a), tested after the SME limbs
    social_housing: pl.Expr  # (d)
    # (b) / (c) and (d) both apply and cp_rw is the obligor's own: the higher of the two
    sme_social_housing: pl.Expr

    @property
    def fixed(self) -> pl.Expr:
        """(a)-(c) alone: a fixed 75% / 85% that does not read the unsecured weight."""
        return (self.sme | self.natural_person) & ~self.sme_social_housing


def _b31_art_124l_limbs(
    residential: pl.Expr | None, *, obligor_unsecured: pl.Expr | None = None
) -> _Art124lLimbs:
    """Resolve the Art. 124L(1) limb predicates (see ``_b31_art_124l_cp_rw_expr``)."""
    is_natural = pl.coalesce(
        cs.by_name("cp_is_natural_person", require_all=False), pl.lit(False)
    ).fill_null(False)
    is_sme, retail_sme = _b31_sme_predicates()
    is_social = pl.coalesce(
        cs.by_name("cp_is_social_housing", require_all=False), pl.lit(False)
    ).fill_null(False)
    if residential is None:
        return _Art124lLimbs(retail_sme, is_sme, is_natural, is_social, pl.lit(False))
    is_residential = residential.eq_missing(True)
    social_housing = is_social & is_residential
    # The higher of (b)/(c) and (d) needs (d)(ii)'s real unsecured weight (F1).
    reads_unsecured = pl.lit(False) if obligor_unsecured is None else obligor_unsecured
    return _Art124lLimbs(
        retail_sme=retail_sme,
        sme=is_sme,
        natural_person=is_natural,
        social_housing=social_housing,
        sme_social_housing=is_sme & social_housing & reads_unsecured.eq_missing(True),
    )


def _b31_sme_predicates() -> tuple[pl.Expr, pl.Expr]:
    """``(is_sme, retail_sme)``: an SME, and one within the Art. 123(1)(b) retail conditions.

    Limb (b) of Art. 124L(1) is an SME that "would meet the qualifying conditions for a
    retail exposure": Art. 123(1)(b)(ii), the limit (``qualifies_as_retail``), and (iii),
    "one of a significant number of exposures" (``cp_is_managed_as_retail``, the flag the
    SA ladder's SME retail 75% reads; a null is not in a pool).
    """
    is_sme = pl.coalesce(cs.by_name("is_sme", require_all=False), pl.lit(False)).fill_null(False)
    qualifies_as_retail = pl.coalesce(
        cs.by_name("qualifies_as_retail", require_all=False), pl.lit(False)
    ).fill_null(False)
    managed_as_retail = pl.coalesce(
        cs.by_name("cp_is_managed_as_retail", require_all=False), pl.lit(False)
    ).eq_missing(True)
    return is_sme, is_sme & managed_as_retail & qualifies_as_retail


def _b31_cqs_join_is_unsecured_rw() -> pl.Expr:
    """Whether the row's own CQS join is its obligor's unsecured weight (Art. 124L(1)(d)(ii)).

    The join (``_cqs_risk_weight``) reads the table of the row's class at its CQS. On a
    corporate-class row that is Art. 122(2) Table 6 at the obligor's own rating, which is
    "the risk weight that would be assigned to an unsecured exposure to that
    counterparty" for a rated obligor outside the Art. 123(1)(b) retail conditions
    (P1.496 review F1). It is not for an unrated one - the join is the unrated corporate
    100% where an unrated SME's own weight is 85% - nor for one within the retail
    conditions, whose own weight is the Art. 123 regulatory retail 75%; and a
    mortgage-class row has no join at all (the 100% null-fill). Null where unknown.
    """
    exposure_class = pl.coalesce(
        cs.by_name("exposure_class", require_all=False), pl.lit(None, dtype=pl.String)
    )
    cqs = pl.coalesce(cs.by_name("cqs", require_all=False), pl.lit(None, dtype=pl.Int8))
    _, retail_sme = _b31_sme_predicates()
    is_corporate = exposure_class.str.to_uppercase().str.contains("CORPORATE", literal=True)
    return is_corporate & (cqs > 0) & ~retail_sme


class _ReInputs(NamedTuple):
    """The inputs every Basel 3.1 real-estate weight reads, null-filled once."""

    ltv: pl.Expr  # null -> 100%, the conservative end of every LTV table
    is_income: pl.Expr  # materially dependent on the property's cash flows
    prior_charge: pl.Expr  # external strictly higher-ranking claims only
    own_prior: pl.Expr
    external_equal: pl.Expr
    stacked_charge: pl.Expr


def _b31_re_inputs() -> _ReInputs:
    """One home for the RE inputs, so the weight and its loan-split record read the same."""
    return _ReInputs(
        ltv=pl.col("ltv").fill_null(1.0),
        is_income=pl.col("has_income_cover").fill_null(False),
        prior_charge=pl.coalesce("external_prior_charge_ltv", "prior_charge_ltv", pl.lit(0.0)),
        own_prior=pl.coalesce("own_prior_charge_ltv", pl.lit(0.0)),
        external_equal=pl.coalesce("external_pari_passu_ltv", pl.lit(0.0)),
        stacked_charge=pl.coalesce("prior_charge_ltv", pl.lit(0.0)),
    )


class _LoanSplitTerms(NamedTuple):
    """The two parts of an Art. 124F(1) / 124H(1) loan-split weight."""

    share: pl.Expr  # the part up to the (prior-charge-reduced) 55% cap
    secured_rw: pl.Expr  # Art. 124F(1)(a) / 124H(1)(a)
    residual_rw: pl.Expr  # Art. 124L

    def weight(self) -> pl.Expr:
        """The one exposure-weighted weight the dispatcher prices the row at."""
        return self.secured_rw * self.share + self.residual_rw * (pl.lit(1.0) - self.share)


def _b31_loan_split_terms(
    inputs: _ReInputs,
    *,
    max_secured_ratio: Decimal,
    secured_rw: Decimal,
    cp_rw: pl.Expr,
    residential: bool,
) -> _LoanSplitTerms:
    """The loan-split terms; Art. 124F(2) / 124H(2): prior charges reduce the 55% cap."""
    effective_threshold = preferential_charge_cap(
        float(max_secured_ratio),
        inputs.ltv,
        inputs.prior_charge,
        inputs.own_prior,
        inputs.external_equal,
    )
    # Art. 124F(1) / 124H(1) compare a money amount with this exposure. Where
    # the property is valued, the stacked LTV is not the loan's own exposure/value.
    value = pl.sum_horizontal(
        "residential_collateral_value_uncapped", "commercial_collateral_value_uncapped"
    )
    own_ltv = (
        pl.when((inputs.stacked_charge > 0) & (value > 0) & (pl.col("ead_final") > 0))
        .then(pl.col("ead_final") / value)
        .otherwise(inputs.ltv)
    )
    # The splitter has already applied the rank adjustment in money to the secured leg.
    share = (
        pl.when(pl.col("re_split_role").is_in(["secured", "secured_rre", "secured_cre"]))
        .then(1.0)
        .otherwise(pl.min_horizontal(pl.lit(1.0), effective_threshold / own_ltv))
    )
    return _LoanSplitTerms(
        share=share,
        secured_rw=pl.lit(float(secured_rw)),
        residual_rw=_b31_art_124l_cp_rw_expr(cp_rw, residential=pl.lit(residential)),
    )


def _b31_rre_split_terms(inputs: _ReInputs, counterparty_rw_col: str) -> _LoanSplitTerms:
    """Art. 124F(1): 20% up to 55% of value, the Art. 124L weight on the rest."""
    return _b31_loan_split_terms(
        inputs,
        max_secured_ratio=B31_RESIDENTIAL_GENERAL_MAX_SECURED_RATIO,
        secured_rw=B31_RESIDENTIAL_GENERAL_SECURED_RW,
        cp_rw=pl.col(counterparty_rw_col).fill_null(0.75),
        residential=True,
    )


def _b31_cre_split_terms(inputs: _ReInputs, cp_rw: pl.Expr) -> _LoanSplitTerms:
    """Art. 124H(1): 60% up to 55% of value, the Art. 124L weight on the rest.

    Reached only for a natural person or SME (``_b31_cre_person_or_sme``), so only
    the 75% / 85% limbs of the shared Art. 124L helper apply; the social-housing
    and "other" limbs are inert here (those counterparties take Art. 124H(3)),
    and limb (d), residential only, is off.
    """
    return _b31_loan_split_terms(
        inputs,
        max_secured_ratio=B31_COMMERCIAL_GENERAL_MAX_SECURED_RATIO,
        secured_rw=B31_COMMERCIAL_GENERAL_SECURED_RW,
        cp_rw=cp_rw,
        residential=False,
    )


def _b31_cre_counterparty_rw(counterparty_rw_col: str) -> pl.Expr:
    """The commercial counterparty weight; null -> 100%, the unrated corporate weight."""
    return pl.col(counterparty_rw_col).fill_null(1.0)


def _b31_cre_other_counterparty_rw(counterparty_rw_col: str) -> pl.Expr:
    """Art. 124H(3)(b)(i): the Art. 124L(1)(e) weight of an "other" counterparty.

    Art. 124L(1)(e): "the risk weight that would be assigned to an unsecured
    exposure to that counterparty". A row the splitter re-classed whole to
    ``commercial_mortgage`` (the Art. 124H(3) path) has no CQS table of its
    own, so its ``counterparty_rw_col`` is the null fill — 100% whatever the
    obligor's rating — and the min() could never bind on a CQS 5-6 obligor nor
    the 60% floor reach a CQS 1-2 one (review CL-10). The re-classed row has
    lost its original class, so the Art. 122(2) Table 6 corporate weight by CQS
    (unrated 100%) is applied to EVERY non-natural-person, non-SME obligor on
    it. That is the obligor's own Art. 124L(1)(e) weight only for an ordinary
    corporate: not unrated specialised lending (Art. 122A-122B) and outside the
    Art. 122(6) investment-grade election (65% / 135%). The splitter also
    whole-loans an institution, sovereign or PSE with commercial security
    (``re_split/flagging.py`` excludes no such class); for those the corporate
    table is an approximation, usually at or above their own weight but not
    always (an unrated SCRA grade C institution, 150%, reads 100% here). Before
    CL-10 every one of these rows read the same 100% null fill. A row whose own
    class has a CQS table (a corporate with commercial property) keeps it.

    Art. 124J reads the obligor's weight from the pipeline itself instead
    (``RE_OBLIGOR_UNSECURED_RW_COL``, P5.13), which prices institutions,
    specialised lending and the Art. 122(6) election correctly; this limb has
    not been moved onto it.
    """
    is_re_class = pl.col("exposure_class").str.to_uppercase().str.contains("MORTGAGE", literal=True)
    return (
        pl.when(is_re_class)
        .then(build_corporate_guarantor_rw_expr("cqs", is_basel_3_1=True))
        .otherwise(_b31_cre_counterparty_rw(counterparty_rw_col))
    )


def _b31_cre_person_or_sme() -> pl.Expr:
    """Art. 124H(1)'s counterparty gate: a natural person or an SME.

    Null reads as "other counterparty" (Art. 124H(3)) — conservative, the higher weight.
    """
    return pl.col("cp_is_natural_person").fill_null(False) | pl.col("is_sme").fill_null(False)


# =============================================================================
# SCALAR LOOKUP FUNCTIONS (for single-exposure convenience)
# =============================================================================


class PropertyChargeRatios(NamedTuple):
    """Other claims on the property as fractions of its value, excluding the subject loan."""

    external_prior: Decimal = Decimal(0)
    own_prior: Decimal = Decimal(0)
    external_equal: Decimal = Decimal(0)
    own_equal: Decimal = Decimal(0)

    def split(self, cap: Decimal, stacked: Decimal) -> tuple[Decimal, Decimal]:
        """Eligible property fraction and this loan's share, Arts. 124F(2) and 124H(2)."""
        zero, one = Decimal(0), Decimal(1)
        all_prior = self.external_prior + self.own_prior
        equal_pool = stacked - all_prior
        outside = min(one, self.external_equal / equal_pool) if equal_pool > zero else zero
        eligible = max(zero, cap - self.external_prior - max(zero, cap - all_prior) * outside)
        subject = equal_pool - self.external_equal - self.own_equal
        return eligible, min(one, eligible / subject) if subject > zero else one


def lookup_b31_residential_rw(
    ltv: Decimal,
    is_income_producing: bool = False,
    counterparty_rw: Decimal = Decimal("0.75"),
    prior_charge_ltv: Decimal = Decimal("0"),
    is_junior: bool = False,
    *,
    ranked_charges: PropertyChargeRatios | None = None,
) -> tuple[Decimal, str]:
    """
    Look up Basel 3.1 residential RE risk weight for a single exposure.

    General residential uses loan-splitting (Art. 124F): 20% on portion up to
    55% of property value (reduced by prior charges per Art. 124F(2)),
    counterparty RW on the residual per Art. 124L.

    Income-producing uses Table 6B LTV bands (Art. 124G).
    Art. 124G(2): 1.25x multiplier when junior lien AND LTV > 50%.

    Args:
        ltv: Loan-to-value ratio
        is_income_producing: Whether materially dependent on property cash flows
        counterparty_rw: Counterparty risk weight for general residential
            loan-splitting per Art. 124L counterparty type table
        prior_charge_ltv: LTV occupied by prior/pari passu charges (Art. 124F(2))
        is_junior: Whether an external charge ranks strictly ahead.
        ranked_charges: Separate ranked shares. Supply stacked LTV with these shares.
            Omit for the legacy scalar convention (own loan LTV for a split).

    Returns:
        Tuple of (risk_weight, description)
    """
    external_prior = (
        ranked_charges.external_prior if ranked_charges is not None else prior_charge_ltv
    )
    _is_junior = is_junior or external_prior > 0

    if is_income_producing:
        for band in B31_RESIDENTIAL_INCOME_LTV_BANDS:
            if ltv <= band["ltv_upper"]:
                base_rw = band["risk_weight"]
                break
        else:
            base_rw = B31_RESIDENTIAL_INCOME_LTV_BANDS[-1]["risk_weight"]

        # Art. 124G(2): 1.25x multiplier for junior when LTV > 50%.
        # Uncapped: 105% × 1.25 = 131.25% at LTV > 100%.
        if _is_junior and ltv > Decimal("0.50"):
            rw = base_rw * B31_RESI_INCOME_JUNIOR_MULTIPLIER
            return rw, (
                f"B31 RRE (income-producing, junior 1.25x): {float(rw):.0%} (LTV {float(ltv):.0%})"
            )
        return base_rw, f"B31 RRE (income-producing): {float(base_rw):.0%} (LTV {float(ltv):.0%})"

    # General residential — loan-splitting (PRA PS1/26 Art. 124F)
    # Art. 124F(2): Junior charges reduce the 55% threshold
    effective_threshold = max(
        Decimal("0"), B31_RESIDENTIAL_GENERAL_MAX_SECURED_RATIO - prior_charge_ltv
    )
    secured_ratio = min(Decimal("1.0"), effective_threshold / ltv) if ltv > 0 else Decimal("1.0")
    if ranked_charges is not None:
        effective_threshold, secured_ratio = ranked_charges.split(
            B31_RESIDENTIAL_GENERAL_MAX_SECURED_RATIO, ltv
        )
    rw = B31_RESIDENTIAL_GENERAL_SECURED_RW * secured_ratio + counterparty_rw * (
        Decimal("1.0") - secured_ratio
    )
    threshold_desc = f"{float(effective_threshold):.0%}"
    return rw, (
        f"B31 RRE (general, loan-split): {float(rw):.1%} "
        f"(LTV {float(ltv):.0%}, threshold {threshold_desc}, "
        f"secured {float(secured_ratio):.0%} @ 20%, "
        f"residual @ {float(counterparty_rw):.0%})"
    )


def lookup_b31_commercial_rw(
    ltv: Decimal,
    counterparty_rw: Decimal = Decimal("1.00"),
    is_income_producing: bool = False,
    is_natural_person_or_sme: bool = True,
    prior_charge_ltv: Decimal = Decimal("0"),
    is_junior: bool = False,
    *,
    ranked_charges: PropertyChargeRatios | None = None,
) -> tuple[Decimal, str]:
    """
    Look up Basel 3.1 commercial RE risk weight for a single exposure.

    General CRE routes by counterparty type (PRA Art. 124H):
      - Natural person / SME (Art. 124H(1-2)): loan-splitting
      - Other counterparties (Art. 124H(3)): max(60%, min(cp_rw, income_rw))

    Art. 124F(2): Junior charges reduce the 55% threshold for loan-splitting.
    Art. 124I(3): Junior-charge absolute RWs for income-producing CRE
        (100% / 125% / 137.5% — replace Art. 124I(1)/(2), not multiplied).

    Args:
        ltv: Loan-to-value ratio
        counterparty_rw: CQS-based risk weight of the counterparty (for general CRE)
        is_income_producing: Whether materially dependent on property cash flows
        is_natural_person_or_sme: Whether the counterparty is a natural person
            or SME. True = loan-splitting (Art. 124H(1-2)); False = max/min
            formula (Art. 124H(3)). Default True for backward compatibility.
        prior_charge_ltv: LTV occupied by prior/pari passu charges (Art. 124F(2))
        is_junior: Whether an external charge ranks strictly ahead.
        ranked_charges: Separate ranked shares. Supply stacked LTV with these shares.
            Omit for the legacy scalar convention (own loan LTV for a split).

    Returns:
        Tuple of (risk_weight, description)
    """
    external_prior = (
        ranked_charges.external_prior if ranked_charges is not None else prior_charge_ltv
    )
    _is_junior = is_junior or external_prior > 0

    if is_income_producing:
        for band in B31_COMMERCIAL_INCOME_LTV_BANDS:
            if ltv <= band["ltv_upper"]:
                base_rw = band["risk_weight"]
                break
        else:
            base_rw = B31_COMMERCIAL_INCOME_LTV_BANDS[-1]["risk_weight"]

        # Art. 124I(3): Junior charges replace base_rw with absolute LTV-band RWs
        if _is_junior:
            if ltv <= Decimal("0.60"):
                rw = B31_CRE_INCOME_JUNIOR_RW_LOW
            elif ltv <= Decimal("0.80"):
                rw = B31_CRE_INCOME_JUNIOR_RW_MID
            else:
                rw = B31_CRE_INCOME_JUNIOR_RW_HIGH
            return rw, (
                f"B31 CRE (income-producing, junior Art. 124I(3)): "
                f"{float(rw):.1%} (LTV {float(ltv):.0%})"
            )
        return base_rw, f"B31 CRE (income-producing): {float(base_rw):.0%} (LTV {float(ltv):.0%})"

    if is_natural_person_or_sme:
        # General CRE — natural person/SME (PRA Art. 124H(1-2)): loan-splitting
        # Art. 124F(2): Junior charges reduce the 55% threshold
        effective_threshold = max(
            Decimal("0"), B31_COMMERCIAL_GENERAL_MAX_SECURED_RATIO - prior_charge_ltv
        )
        secured_ratio = (
            min(Decimal("1.0"), effective_threshold / ltv) if ltv > 0 else Decimal("1.0")
        )
        if ranked_charges is not None:
            effective_threshold, secured_ratio = ranked_charges.split(
                B31_COMMERCIAL_GENERAL_MAX_SECURED_RATIO, ltv
            )
        rw = B31_COMMERCIAL_GENERAL_SECURED_RW * secured_ratio + counterparty_rw * (
            Decimal("1.0") - secured_ratio
        )
        threshold_desc = f"{float(effective_threshold):.0%}"
        return rw, (
            f"B31 CRE (general, loan-split): {float(rw):.1%} "
            f"(LTV {float(ltv):.0%}, threshold {threshold_desc}, "
            f"secured {float(secured_ratio):.0%} @ 60%, "
            f"residual @ {float(counterparty_rw):.0%})"
        )

    # General CRE — other counterparties (PRA Art. 124H(3)):
    # max(60%, min(counterparty_RW, the Art. 124I RW incl. 124I(3) junior)).
    income_rw, _ = lookup_b31_commercial_rw(
        ltv,
        is_income_producing=True,
        prior_charge_ltv=prior_charge_ltv,
        is_junior=is_junior,
        ranked_charges=ranked_charges,
    )
    rw = max(B31_COMMERCIAL_GENERAL_SECURED_RW, min(counterparty_rw, income_rw))
    return rw, (
        f"B31 CRE (general, Art. 124H(3)): {float(rw):.0%} "
        f"(max(60%, min({float(counterparty_rw):.0%}, {float(income_rw):.0%})))"
    )


def lookup_b31_other_re_rw(
    property_type: str = "commercial",
    is_income_producing: bool = False,
    counterparty_rw: Decimal = Decimal("1.00"),
) -> tuple[Decimal, str]:
    """
    Look up Basel 3.1 Other RE risk weight for a single exposure.

    PRA PS1/26 Art. 124J: non-qualifying RE that fails Art. 124A criteria.

    Args:
        property_type: "residential" or "commercial"
        is_income_producing: Whether materially dependent on property cash flows
        counterparty_rw: Counterparty's unsecured risk weight

    Returns:
        Tuple of (risk_weight, description)
    """
    if is_income_producing:
        return (
            B31_OTHER_RE_INCOME_DEPENDENT_RW,
            "B31 Other RE (income-dependent, Art. 124J): 150%",
        )
    if property_type.lower() == "residential":
        return (
            counterparty_rw,
            f"B31 Other RE (RESI non-dependent, Art. 124J): {float(counterparty_rw):.0%}",
        )
    # CRE non-dependent: max(60%, counterparty RW)
    rw = max(B31_OTHER_RE_CRE_FLOOR_RW, counterparty_rw)
    return (
        rw,
        f"B31 Other RE (CRE non-dependent, Art. 124J): {float(rw):.0%} "
        f"(max(60%, {float(counterparty_rw):.0%}))",
    )
