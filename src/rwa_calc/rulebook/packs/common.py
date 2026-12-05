"""
Common rulebook pack — regime-invariant cited scalars.

Pipeline position:
    Base layer of both regimes (``REGIME_PACKS["crr"]`` and
    ``REGIME_PACKS["b31"]`` both start with ``"common"``); merged first by
    ``rulebook/resolve.py``, then overlaid by the regime amendment pack.

Key responsibilities:
- Hold values that do not differ between CRR and Basel 3.1 (the FX haircut,
  the SA-CCR supervisory alpha, and the Financial Collateral Simple Method
  floors — Art. 222 is retained unchanged under PRA PS1/26).

References:
- CRR Art. 224: FCCM supervisory haircuts (the FX/currency-mismatch
  haircut, 8% base; the conservative fall-through for collateral with no
  Table 1 / Table 3 row).
- CRR Art. 274(2) / BCBS CRE52.1: SA-CCR default supervisory alpha (1.4).
- CRR Art. 222 / PRA PS1/26 Art. 222: Financial Collateral Simple Method
  floors and carve-outs (retained for SA exposures under Basel 3.1).
"""

from __future__ import annotations

from decimal import Decimal

from rwa_calc.domain.enums import ExposureClass
from rwa_calc.rulebook.model import (
    BandedTable,
    CategoryMap,
    Citation,
    IntParam,
    LookupTable,
    RuleEntry,
    ScalarParam,
)

ENTRIES: dict[str, RuleEntry] = {
    "fx_haircut": ScalarParam(
        name="fx_haircut",
        value=Decimal("0.08"),
        citation=Citation("CRR", "224"),
    ),
    # Conservative fall-through for collateral the Art. 224 lookup cannot place:
    # every type ``engine/crm/eligibility.py::normalise_collateral_type_expr`` sends
    # to its ``other_physical`` token that is NOT genuine non-financial collateral
    # (``financial_collateral``, ``covered_bonds``, an issuer-less ``bond``, ``ciu``,
    # an unrecognised string), a Table 1 key with no row (e.g. an unknown maturity
    # band), and the SFT exposure-side fall-through for a type the SFT path cannot
    # identify as a security (engine/sft/fccm.py). NOT a regulatory value: Art. 224
    # gives these rows no haircut, and none lower than this can be identified for
    # them. It was the CRR / Basel 3.1 ``other_physical`` row of
    # ``collateral_haircuts`` until D4.75 separated it from the Art. 229/230 HC of
    # genuine other physical collateral (``fcm_non_financial_collateral_haircuts``).
    # Regime-invariant. The lending-side pipeline scales it by the Art. 226
    # liquidation period like an Art. 224 haircut (engine/crm/haircuts.py).
    "unplaced_collateral_haircut": ScalarParam(
        name="unplaced_collateral_haircut",
        value=Decimal("0.40"),
        citation=Citation(
            "CRR",
            "224",
            "conservative fall-through for collateral with no Table 1 / Table 3 row; "
            "not a regulatory value",
        ),
    ),
    # CDS restructuring-exclusion haircut (CRR Art. 233(2) / PRA PS1/26
    # Art. 233(2)): unfunded protection without restructuring as a credit event
    # is reduced by 40%. Regime-invariant (retained unchanged under Basel 3.1).
    "restructuring_exclusion_haircut": ScalarParam(
        name="restructuring_exclusion_haircut",
        value=Decimal("0.40"),
        citation=Citation("CRR", "233(2)", "credit-derivative restructuring-exclusion 40% haircut"),
    ),
    # CDS restructuring-exclusion exposure cap (CRR Art. 233(2)(b) / PRA PS1/26
    # Art. 233(2)(b)): where such a credit derivative's notional exceeds the
    # exposure value, the protection is valued at no more than 60% of the
    # exposure value. A separate statement from the 40% reduction in point (a),
    # held separately so neither is derived from the other. Regime-invariant.
    "restructuring_exclusion_exposure_cap": ScalarParam(
        name="restructuring_exclusion_exposure_cap",
        value=Decimal("0.60"),
        citation=Citation(
            "CRR", "233(2)(b)", "restructuring-exclusion cap at 60% of the exposure value"
        ),
    ),
    # Art. 232(3) life-insurance funded-protection RW map: insurer SA risk weight
    # -> secured-portion risk weight (banded; a band applies when the insurer RW
    # is <= its upper bound). Regime-invariant (CRR Art. 232 retained unchanged
    # under PS1/26). Consumed by
    # engine/crm/life_insurance.py::_map_insurer_rw_to_secured_rw_expr.
    "life_insurance_secured_rw_map": BandedTable(
        name="life_insurance_secured_rw_map",
        bands=(
            (Decimal("0.20"), Decimal("0.20")),
            (Decimal("0.50"), Decimal("0.35")),
            (Decimal("1.35"), Decimal("0.70")),
            (None, Decimal("1.50")),
        ),
        input="insurer_risk_weight",
        citation=Citation("CRR", "232", "(3) life-insurance secured-portion RW map"),
    ),
    # The α = 1.4 default is regime-invariant. The α = 1 carve-out for
    # non-financial / pension-scheme counterparties is NOT: it is new PS1/26 text
    # (Annex R Art. 274(2)), so ``sa_ccr_alpha_carve_out`` lives in the b31 pack
    # and is gated by the ``sa_ccr_alpha_nfc_carve_out_applicable`` Feature.
    "sa_ccr_alpha": ScalarParam(
        name="sa_ccr_alpha",
        value=Decimal("1.4"),
        citation=Citation("CRR", "274(2)"),
    ),
    # Financial Collateral Simple Method (CRR Art. 222 / PRA PS1/26 Art. 222).
    # Single-regime: PS1/26 retains Art. 222 unchanged for SA exposures.
    # The 20% floor is Art. 222(3) (222(1) is the method's scope rule) and the
    # sovereign-bond discount is Art. 222(6)(b) (222(4) is the SFT rule) — P1.346.
    "fcsm_rw_floor": ScalarParam(
        name="fcsm_rw_floor",
        value=Decimal("0.20"),
        citation=Citation("CRR", "222(3)", "minimum 20% RW floor for the secured portion"),
    ),
    "fcsm_sovereign_bond_discount": ScalarParam(
        name="fcsm_sovereign_bond_discount",
        value=Decimal("0.20"),
        citation=Citation("CRR", "222(6)(b)", "20% market-value discount on 0%-RW sovereign bonds"),
    ),
    "fcsm_sft_cmp_floor": ScalarParam(
        name="fcsm_sft_cmp_floor",
        value=Decimal("0.00"),
        citation=Citation("CRR", "222(4)(a)", "SFT zero-haircut core-market-participant floor"),
    ),
    "fcsm_sft_non_cmp_floor": ScalarParam(
        name="fcsm_sft_non_cmp_floor",
        value=Decimal("0.10"),
        citation=Citation("CRR", "222(4)(b)", "SFT zero-haircut non-CMP 10% floor"),
    ),
    # The five-year cap on the effective maturity of the underlying in a
    # maturity-mismatch comparison (P1.462). UK CRR Art. 238(1), read verbatim
    # from legislation.gov.uk (/eur/2013/575/article/238/data.xml; docs/assets/
    # crr.pdf was empty in the checkout): "Subject to a maximum of five years, the
    # effective maturity of the underlying shall be the longest possible remaining
    # time before the obligor is scheduled to fulfil its obligations". PS1/26 Art.
    # 238(1) keeps the same five years ("subject to a maximum of five years") for
    # the methods its paragraph 1A lists. The VALUE is regime-invariant; whether the
    # Simple-Method Art. 239(1) gate applies it is the regime Feature
    # ``fcsm_maturity_gate_caps_underlying_maturity`` (CRR on, Basel 3.1 off). Read
    # by engine/crm/simple_method.py::compute_fcsm_columns.
    "crm_underlying_maturity_cap_years": ScalarParam(
        name="crm_underlying_maturity_cap_years",
        value=Decimal("5"),
        citation=Citation(
            "CRR", "238(1)", "effective maturity of the underlying, subject to a maximum of 5 years"
        ),
    ),
    # NOTE: ``fcsm_equity_collateral_rw`` is deliberately NOT here. Art. 222(3)
    # derives the collateralised portion's weight from what Chapter 2 would give
    # a direct exposure to the collateral instrument, and Chapter 2's equity
    # weight is regime-divergent (CRR Art. 133(2) 100%; PS1/26 Art. 133 250%),
    # so the scalar lives in packs/crr.py and packs/b31.py.
    # F-IRB overcollateralisation divisors and minimum collateralisation
    # thresholds (CRR Art. 230 Table 5 / CRE32.9-12). The values are
    # regime-INVARIANT; whether CRR applies them is carried by the regime
    # Features ``firb_overcollateralisation_divisor_applies`` /
    # ``firb_min_collateralisation_threshold_applies`` (Basel 3.1 replaces the
    # step-function with the continuous LGD* formula, PS1/26 Art. 230(1)).
    "overcollateralisation_ratios": LookupTable(
        name="overcollateralisation_ratios",
        entries={
            "financial": Decimal("1.0"),
            "receivables": Decimal("1.25"),
            "real_estate": Decimal("1.40"),
            "other_physical": Decimal("1.40"),
            "life_insurance": Decimal("1.0"),
        },
        key="collateral_category",
        citation=Citation("CRR", "230", "Table 5 overcollateralisation divisors"),
        default=Decimal("1.0"),
    ),
    "min_collateralisation_thresholds": LookupTable(
        name="min_collateralisation_thresholds",
        entries={
            "financial": Decimal("0.0"),
            "receivables": Decimal("0.0"),
            "real_estate": Decimal("0.30"),
            "other_physical": Decimal("0.30"),
            "life_insurance": Decimal("0.0"),
        },
        key="collateral_category",
        citation=Citation("CRR", "230", "minimum collateralisation thresholds"),
        default=Decimal("0.0"),
    ),
    # Specialised-lending slotting short-maturity split (2.5y). Regime-invariant:
    # CRR Art. 153(5) and PRA PS1/26 Art. 153(5) both split slotting RW / EL at a
    # 2.5-year remaining maturity. Consumed in engine/slotting/transforms.py.
    "slotting_short_maturity_threshold_years": ScalarParam(
        name="slotting_short_maturity_threshold_years",
        value=Decimal("2.5"),
        citation=Citation("CRR", "153(5)", "specialised-lending <2.5y short-maturity split"),
    ),
    # SA / F-IRB CCF overrides that do not vary by regime: the OC short-maturity
    # override (20%) maps "other commitments" to MLR when original maturity
    # <= 1 year (CRR Art. 111, retained under Basel 3.1). Consumed in
    # engine/ccf.py.
    #
    # NOTE: there is deliberately no ``sa_ccf_default`` here (P1.267). It stated
    # a 50% MR-equivalent residual for unrecognised risk_type values under BOTH
    # regimes, and the two texts do not agree: CRR Annex I 1(k) is the only
    # residual available without supervisory notification (100%), while PS1/26
    # Table A1 splits its unconditional residuals between Row 3 issued items
    # (50%) and Row 5 commitments (40%). The residual now lives in
    # ``engine/ccf.py::_sa_ccf_residual``, keyed off the regime's own table.
    "oc_short_maturity_ccf": ScalarParam(
        name="oc_short_maturity_ccf",
        value=Decimal("0.20"),
        citation=Citation("CRR", "111", "OC mapped to MLR (20%) when remaining maturity <= 1yr"),
    ),
    # Failed-trade settlement-risk multipliers (CRR Art. 378 / 379 / 92(3)(ca);
    # PRA PS1/26 Art. 92 — numerics unchanged). The DvP working-days-past-due
    # band BOUNDS stay as int counts in data/tables/failed_trades_multipliers.py
    # (they feed both the multiplier ladder and the regulatory_band strings in
    # engine/ccr/failed_trades.py); only the multipliers / conversion move here.
    "failed_trade_dvp_mult_5_15": ScalarParam(
        name="failed_trade_dvp_mult_5_15",
        value=Decimal("0.08"),
        citation=Citation("CRR", "378", "Table 1 DvP 5-15 working days past due"),
    ),
    "failed_trade_dvp_mult_16_30": ScalarParam(
        name="failed_trade_dvp_mult_16_30",
        value=Decimal("0.50"),
        citation=Citation("CRR", "378", "Table 1 DvP 16-30 working days past due"),
    ),
    "failed_trade_dvp_mult_31_45": ScalarParam(
        name="failed_trade_dvp_mult_31_45",
        value=Decimal("0.75"),
        citation=Citation("CRR", "378", "Table 1 DvP 31-45 working days past due"),
    ),
    "failed_trade_dvp_mult_46_plus": ScalarParam(
        name="failed_trade_dvp_mult_46_plus",
        value=Decimal("1.00"),
        citation=Citation("CRR", "378", "Table 1 DvP 46+ working days past due"),
    ),
    "failed_trade_non_dvp_col4_rw_multiplier": ScalarParam(
        name="failed_trade_non_dvp_col4_rw_multiplier",
        value=Decimal("12.50"),
        citation=Citation("CRR", "379", "(1) Table 2 Col 4 non-DvP 1250% RW => 12.5"),
    ),
    "securitisation_retained_full_rw": ScalarParam(
        name="securitisation_retained_full_rw",
        value=Decimal("12.5"),
        citation=Citation(
            "CRR", "244(1)(b)", "1,250% risk weight on all retained positions, also Art. 245(1)(b)"
        ),
    ),
    "own_funds_to_rwa_factor": ScalarParam(
        name="own_funds_to_rwa_factor",
        value=Decimal("12.5"),
        citation=Citation("CRR", "92", "(3)(ca) own-funds -> RWA conversion 1/0.08"),
    ),
    # CCP default-fund contributions (CCR (CRR) Part Section 9). Regime-invariant:
    # PS1/26 Annex R re-states only the Art. 308(3) / 309(2) cross-references, so
    # the Art. 308(2) formula and Art. 310 carry into Basel 3.1 unchanged.
    # Art. 308(2): K_i = max{ K_CCP . DF_i / (DF_CCP + DF_CM) , 8% . 2% . DF_i }.
    "ccp_dfc_floor_capital_ratio": ScalarParam(
        name="ccp_dfc_floor_capital_ratio",
        value=Decimal("0.08"),
        citation=Citation("CRR", "308(2)", "QCCP pre-funded DF floor: the 8% in 8% . 2% . DF_i"),
    ),
    "ccp_dfc_floor_risk_weight": ScalarParam(
        name="ccp_dfc_floor_risk_weight",
        value=Decimal("0.02"),
        citation=Citation("CRR", "308(2)", "QCCP pre-funded DF floor: the 2% in 8% . 2% . DF_i"),
    ),
    "ccp_dfc_qccp_unfunded_rw": ScalarParam(
        name="ccp_dfc_qccp_unfunded_rw",
        value=Decimal("0.00"),
        citation=Citation("CRR", "310", "0% RW on unfunded contributions to a QCCP default fund"),
    ),
    # SA-CCR supervisory option volatilities (CRR Art. 279a(2) / BCBS CRE52.47
    # Table 3) for the Black-Scholes Phi(d1) supervisory delta. Regime-invariant.
    # The two commodity volatilities are carried for table completeness; the
    # engine option-delta path does not yet distinguish commodity options.
    "sa_ccr_option_volatility_ir": ScalarParam(
        name="sa_ccr_option_volatility_ir",
        value=Decimal("0.50"),
        citation=Citation("CRR", "279a", "(2) Table 3 interest-rate option volatility"),
    ),
    "sa_ccr_option_volatility_fx": ScalarParam(
        name="sa_ccr_option_volatility_fx",
        value=Decimal("0.15"),
        citation=Citation("CRR", "279a", "(2) Table 3 FX option volatility"),
    ),
    "sa_ccr_option_volatility_credit_sn": ScalarParam(
        name="sa_ccr_option_volatility_credit_sn",
        value=Decimal("1.00"),
        citation=Citation("CRR", "279a", "(2) Table 3 single-name credit option volatility"),
    ),
    "sa_ccr_option_volatility_credit_idx": ScalarParam(
        name="sa_ccr_option_volatility_credit_idx",
        value=Decimal("0.80"),
        citation=Citation("CRR", "279a", "(2) Table 3 index credit option volatility"),
    ),
    "sa_ccr_option_volatility_equity_sn": ScalarParam(
        name="sa_ccr_option_volatility_equity_sn",
        value=Decimal("1.20"),
        citation=Citation("CRR", "279a", "(2) Table 3 single-name equity option volatility"),
    ),
    "sa_ccr_option_volatility_equity_idx": ScalarParam(
        name="sa_ccr_option_volatility_equity_idx",
        value=Decimal("0.75"),
        citation=Citation("CRR", "279a", "(2) Table 3 index equity option volatility"),
    ),
    "sa_ccr_option_volatility_commodity_electricity": ScalarParam(
        name="sa_ccr_option_volatility_commodity_electricity",
        value=Decimal("1.50"),
        citation=Citation("CRR", "279a", "(2) Table 3 electricity commodity option volatility"),
    ),
    "sa_ccr_option_volatility_commodity_other": ScalarParam(
        name="sa_ccr_option_volatility_commodity_other",
        value=Decimal("0.70"),
        citation=Citation("CRR", "279a", "(2) Table 3 other commodity option volatility"),
    ),
    # CCR (CRR) Part Art. 279a(1)(a) Table 1 (unchanged by PS1/26): "Others | All |
    # 150%" — the supervisory volatility of an option mapped to the Art. 277(1)(f)
    # other-risks category, including a trade whose asset_class is missing or
    # unrecognised (CCR021). Without it such an option had a null delta and a
    # zero add-on.
    "sa_ccr_option_volatility_other": ScalarParam(
        name="sa_ccr_option_volatility_other",
        value=Decimal("1.50"),
        citation=Citation("CRR", "279a", "(1)(a) Table 1 other-risks option volatility"),
    ),
    # CDO tranche supervisory-delta closed-form coefficients (CRR Art. 279a(3) /
    # BCBS CRE52.43): |delta| = 15 / ((1 + 14*A) * (1 + 14*D)).
    "sa_ccr_cdo_tranche_numerator": ScalarParam(
        name="sa_ccr_cdo_tranche_numerator",
        value=Decimal("15"),
        citation=Citation("CRR", "279a", "(3) CDO tranche delta numerator"),
    ),
    "sa_ccr_cdo_tranche_coefficient": ScalarParam(
        name="sa_ccr_cdo_tranche_coefficient",
        value=Decimal("14"),
        citation=Citation("CRR", "279a", "(3) CDO tranche delta attachment/detachment coefficient"),
    ),
    # SA-CCR adjusted-notional supervisory duration (CRR Art. 279b(1)(a)):
    # SD(S,E) = (exp(-0.05*S) - exp(-0.05*E))/0.05 with the duration floored at 10 BD =
    # 10/250 = 0.04 year fraction. Regime-invariant.
    "sa_ccr_supervisory_duration_rate": ScalarParam(
        name="sa_ccr_supervisory_duration_rate",
        value=Decimal("0.05"),
        citation=Citation("CRR", "279b", "(1)(a) supervisory duration rate"),
    ),
    "sa_ccr_start_floor_years": ScalarParam(
        name="sa_ccr_start_floor_years",
        value=Decimal("0.04"),
        citation=Citation(
            "CRR", "279b", "(1)(a) supervisory duration floor 10/250 = 0.04 year fraction"
        ),
    ),
    # SA-CCR maturity-factor scalars (CRR Art. 279c): unmargined 1-year cap /
    # denominator and the margined 3/2 (=1.5) scalar. Regime-invariant.
    "mf_unmargined_cap_years": ScalarParam(
        name="mf_unmargined_cap_years",
        value=Decimal("1.0"),
        citation=Citation("CRR", "279c", "(1)(a) unmargined MF cap = 1 year"),
    ),
    "mf_unmargined_denom_years": ScalarParam(
        name="mf_unmargined_denom_years",
        value=Decimal("1.0"),
        citation=Citation("CRR", "279c", "(1)(a) unmargined MF denominator = 1 year"),
    ),
    "mf_margined_scalar": ScalarParam(
        name="mf_margined_scalar",
        value=Decimal("1.5"),
        citation=Citation("CRR", "279c", "(1)(b) margined MF 3/2 scalar"),
    ),
    # SA-CCR PFE multiplier (CRR Art. 278(3)): floor F = 0.05 and the 2 in the
    # 2*(1-F)*AddOn denominator of the multiplier exponent.
    "pfe_multiplier_floor_f": ScalarParam(
        name="pfe_multiplier_floor_f",
        value=Decimal("0.05"),
        citation=Citation("CRR", "278", "(3) PFE multiplier floor F = 5%"),
    ),
    "pfe_aggregate_denom_coeff": ScalarParam(
        name="pfe_aggregate_denom_coeff",
        value=Decimal("2"),
        citation=Citation("CRR", "278", "(3) PFE multiplier exponent denominator coefficient"),
    ),
    # SA-CCR single-value supervisory factors (CRR Art. 280 Table 1).
    "sa_ccr_supervisory_factor_ir": ScalarParam(
        name="sa_ccr_supervisory_factor_ir",
        value=Decimal("0.005"),
        citation=Citation("CRR", "280", "Table 1 interest-rate supervisory factor"),
    ),
    "sa_ccr_supervisory_factor_fx": ScalarParam(
        name="sa_ccr_supervisory_factor_fx",
        value=Decimal("0.04"),
        citation=Citation("CRR", "280", "Table 1 FX supervisory factor"),
    ),
    "sa_ccr_supervisory_factor_equity_sn": ScalarParam(
        name="sa_ccr_supervisory_factor_equity_sn",
        value=Decimal("0.32"),
        citation=Citation("CRR", "280", "Table 1 single-name equity supervisory factor"),
    ),
    "sa_ccr_supervisory_factor_equity_idx": ScalarParam(
        name="sa_ccr_supervisory_factor_equity_idx",
        value=Decimal("0.20"),
        citation=Citation("CRR", "280", "Table 1 index equity supervisory factor"),
    ),
    # SA-CCR asset-class correlations (CRR Art. 280a credit / 280b equity /
    # 280c commodity — cited to parent Art. 280, which is in the index).
    "sa_ccr_correlation_credit_sn": ScalarParam(
        name="sa_ccr_correlation_credit_sn",
        value=Decimal("0.50"),
        citation=Citation("CRR", "280", "280a single-name credit correlation"),
    ),
    "sa_ccr_correlation_credit_idx": ScalarParam(
        name="sa_ccr_correlation_credit_idx",
        value=Decimal("0.80"),
        citation=Citation("CRR", "280", "280a index credit correlation"),
    ),
    "sa_ccr_correlation_equity_sn": ScalarParam(
        name="sa_ccr_correlation_equity_sn",
        value=Decimal("0.50"),
        citation=Citation("CRR", "280", "280b single-name equity correlation"),
    ),
    "sa_ccr_correlation_equity_idx": ScalarParam(
        name="sa_ccr_correlation_equity_idx",
        value=Decimal("0.80"),
        citation=Citation("CRR", "280", "280b index equity correlation"),
    ),
    "sa_ccr_correlation_commodity": ScalarParam(
        name="sa_ccr_correlation_commodity",
        value=Decimal("0.40"),
        citation=Citation("CRR", "280", "280c commodity correlation (0.40, NOT 0.80)"),
    ),
    # SA-CCR IR cross-bucket correlations (CRR Art. 277a(1)(a)): adjacent buckets
    # 0.70, non-adjacent (B1,B3) 0.30.
    "sa_ccr_ir_bucket_correlation_12": ScalarParam(
        name="sa_ccr_ir_bucket_correlation_12",
        value=Decimal("0.7"),
        citation=Citation("CRR", "277a", "(1)(a) IR adjacent-bucket correlation B1-B2"),
    ),
    "sa_ccr_ir_bucket_correlation_23": ScalarParam(
        name="sa_ccr_ir_bucket_correlation_23",
        value=Decimal("0.7"),
        citation=Citation("CRR", "277a", "(1)(a) IR adjacent-bucket correlation B2-B3"),
    ),
    "sa_ccr_ir_bucket_correlation_13": ScalarParam(
        name="sa_ccr_ir_bucket_correlation_13",
        value=Decimal("0.3"),
        citation=Citation("CRR", "277a", "(1)(a) IR non-adjacent-bucket correlation B1-B3"),
    ),
    # SA-CCR sub-class supervisory factors (CRR Art. 280 Table 1). String-keyed
    # by the credit-quality / commodity-bucket label; consumed in engine/ccr/pfe.py
    # via lookup_float_map.
    "sa_ccr_supervisory_factors_credit_sn": LookupTable(
        name="sa_ccr_supervisory_factors_credit_sn",
        entries={
            "IG": Decimal("0.0046"),
            "HY": Decimal("0.013"),
            "NON_RATED": Decimal("0.06"),
        },
        key="credit_quality",
        citation=Citation("CRR", "280", "Table 1 single-name credit SF by quality"),
        default=Decimal("0.06"),
    ),
    "sa_ccr_supervisory_factors_credit_idx": LookupTable(
        name="sa_ccr_supervisory_factors_credit_idx",
        entries={
            "IG": Decimal("0.0038"),
            "HY": Decimal("0.0106"),
        },
        key="credit_quality",
        citation=Citation("CRR", "280", "Table 1 index credit SF by quality"),
        default=Decimal("0.0106"),
    ),
    "sa_ccr_supervisory_factors_commodity": LookupTable(
        name="sa_ccr_supervisory_factors_commodity",
        entries={
            "ELECTRICITY": Decimal("0.40"),
            "OIL_GAS": Decimal("0.18"),
            "METALS": Decimal("0.18"),
            "AGRICULTURAL": Decimal("0.18"),
            "OTHER": Decimal("0.18"),
        },
        key="commodity_type",
        citation=Citation("CRR", "280", "Table 1 commodity SF by bucket"),
        # A commodity trade with a missing / unrecognised commodity_type is
        # assigned to the highest-factor hedging set (ELECTRICITY) by
        # engine/ccr/risk_categories.py — the conservative fallback reported as
        # CCR022 (review CC-06). The default states that applied factor; it was
        # 0.18 (OTHER), which no code path read.
        default=Decimal("0.40"),
    ),
    # CRR Art. 280f(2) (unchanged by PS1/26): "SF Other = the supervisory factor
    # for the other risk category with a value equal to 8%". Applied to trades
    # mapped to the Art. 277(1)(f) other-risks category, including a trade whose
    # asset_class is missing or unrecognised (CCR021).
    "sa_ccr_supervisory_factor_other": ScalarParam(
        name="sa_ccr_supervisory_factor_other",
        value=Decimal("0.08"),
        citation=Citation("CRR", "280", "280f(2) other-risks supervisory factor"),
    ),
    # SA-CCR specific wrong-way-risk LGD override (CRR Art. 291(5)(c)): 100%.
    "ccr_wwr_specific_lgd_override": ScalarParam(
        name="ccr_wwr_specific_lgd_override",
        value=Decimal("1.0"),
        citation=Citation("CRR", "291", "(5)(c) specific WWR LGD = 100% override"),
    ),
    # =========================================================================
    # SA RISK-WEIGHT INVARIANT SCALARS
    # Regime-invariant SA risk weights — identical under CRR and PRA PS1/26.
    # =========================================================================
    # Qualifying CCP trade exposures (CRR Art. 306 / BCBS CRE54.14-15).
    "qccp_proprietary_rw": ScalarParam(
        name="qccp_proprietary_rw",
        value=Decimal("0.02"),
        citation=Citation("CRR", "306", "CRE54.14 clearing-member proprietary trades 2%"),
    ),
    "qccp_client_cleared_rw": ScalarParam(
        name="qccp_client_cleared_rw",
        value=Decimal("0.04"),
        citation=Citation("CRR", "306", "CRE54.15 client-cleared trades 4%"),
    ),
    # Other items (CRR Art. 134 / PRA PS1/26 Art. 134) — retained unchanged.
    "other_items_cash_rw": ScalarParam(
        name="other_items_cash_rw",
        value=Decimal("0.00"),
        citation=Citation("CRR", "134", "(1) cash and cash-equivalent items 0%"),
    ),
    "other_items_gold_rw": ScalarParam(
        name="other_items_gold_rw",
        value=Decimal("0.00"),
        citation=Citation(
            "CRR",
            "134",
            "(4) gold bullion held in own vaults or on an allocated basis, only to the "
            "extent backed by bullion liabilities 0% (unbacked share: Art. 113(5) 100%)",
        ),
    ),
    "other_items_collection_rw": ScalarParam(
        name="other_items_collection_rw",
        value=Decimal("0.20"),
        citation=Citation("CRR", "134", "(3) items in the course of collection 20%"),
    ),
    "other_items_tangible_rw": ScalarParam(
        name="other_items_tangible_rw",
        value=Decimal("1.00"),
        citation=Citation("CRR", "134", "(2) tangible assets / prepayments 100%"),
    ),
    "other_items_default_rw": ScalarParam(
        name="other_items_default_rw",
        value=Decimal("1.00"),
        citation=Citation("CRR", "134", "(2) all other items 100%"),
    ),
    # High-risk items (CRR Art. 128 / PRA PS1/26 Art. 128) — 150% flat, single
    # source for both regimes (was HIGH_RISK_RW + B31_HIGH_RISK_RW).
    "high_risk_rw": ScalarParam(
        name="high_risk_rw",
        value=Decimal("1.50"),
        citation=Citation("CRR", "128", "particularly-high-risk items 150% flat"),
    ),
    # Regulatory retail (CRR Art. 123 / PRA PS1/26 Art. 123) — 75% flat.
    "retail_risk_weight": ScalarParam(
        name="retail_risk_weight",
        value=Decimal("0.75"),
        citation=Citation("CRR", "123", "regulatory retail 75% flat"),
    ),
    # ECA / MEIP direct sovereign risk weights (CRR Art. 137 Table 9). Maps the
    # minimum export-insurance-premium score (0-7) straight to a sovereign RW;
    # the engine indexes scores 0-7 explicitly, so ``default`` is inert (out-of-
    # range / null scores defer to the Art. 114 unrated 100% fallback in-engine).
    "eca_meip_risk_weights": LookupTable(
        name="eca_meip_risk_weights",
        entries={
            0: Decimal("0.00"),
            1: Decimal("0.00"),
            2: Decimal("0.20"),
            3: Decimal("0.50"),
            4: Decimal("1.00"),
            5: Decimal("1.00"),
            6: Decimal("1.00"),
            7: Decimal("1.50"),
        },
        key="eca_meip_score",
        citation=Citation("CRR", "137", "(1)-(2) Table 9 ECA/MEIP score -> sovereign RW"),
        default=Decimal("1.00"),
    ),
    # SA SOVEREIGN/PSE/RGLA/MDB/IO INVARIANT SCALARS (CRR Art. 114-118)
    "pse_short_term_rw": ScalarParam(
        name="pse_short_term_rw",
        value=Decimal("0.20"),
        citation=Citation("CRR", "116", "(3) short-term PSE 20%"),
    ),
    "pse_unrated_default_rw": ScalarParam(
        name="pse_unrated_default_rw",
        value=Decimal("1.00"),
        citation=Citation("CRR", "116", "unrated PSE conservative fallback 100%"),
    ),
    # Art. 116(5) residual for a THIRD-COUNTRY PSE whose jurisdiction has no
    # Treasury equivalence determination: "Otherwise the institutions shall
    # apply a risk weight of 100 %." Distinct from pse_unrated_default_rw
    # (the Art. 116(1) unrated-central-government fallback) — same number,
    # different provision, so it carries its own citation.
    # Regime-invariant: PS1/26 Art. 116(3A) admits third-country PSEs only
    # "for the purpose of Article 116(5) of CRR", and records Art. 116(5)
    # itself as "[Note: Provision not in PRA Rulebook]" because the Treasury
    # equivalence power stays in CRR. No Feature — one gate, both regimes.
    "pse_non_equivalent_jurisdiction_rw": ScalarParam(
        name="pse_non_equivalent_jurisdiction_rw",
        value=Decimal("1.00"),
        citation=Citation("CRR", "116", "(5) third-country PSE without Treasury equivalence 100%"),
    ),
    "rgla_uk_devolved_rw": ScalarParam(
        name="rgla_uk_devolved_rw",
        value=Decimal("0.00"),
        citation=Citation("CRR", "115", "PRA UK devolved administrations 0%"),
    ),
    "rgla_uk_local_auth_rw": ScalarParam(
        name="rgla_uk_local_auth_rw",
        value=Decimal("0.20"),
        citation=Citation("CRR", "115", "PRA UK local authorities 20%"),
    ),
    "rgla_domestic_currency_rw": ScalarParam(
        name="rgla_domestic_currency_rw",
        value=Decimal("0.20"),
        citation=Citation("CRR", "115", "(5) domestic-currency RGLA 20%"),
    ),
    "rgla_unrated_default_rw": ScalarParam(
        name="rgla_unrated_default_rw",
        value=Decimal("1.00"),
        citation=Citation("CRR", "115", "unrated RGLA conservative fallback 100%"),
    ),
    # CRR Art. 114(3) / PS1/26 Art. 114(3): "Exposures to the [European] Central
    # Bank shall be assigned a 0 % risk weight". Regime-INVARIANT — the provision
    # is present, and identically worded, in both frameworks, so it lives in the
    # common pack and is NOT gated by a Feature. Distinct from the Art. 114(4)
    # UK/sterling and Art. 114(7) third-country domestic-currency 0% branches,
    # which are currency-conditional; this one is unconditional.
    "ecb_zero_rw": ScalarParam(
        name="ecb_zero_rw",
        value=Decimal("0.00"),
        citation=Citation("CRR", "114", "(3) exposures to the ECB 0%"),
    ),
    "mdb_named_zero_rw": ScalarParam(
        name="mdb_named_zero_rw",
        value=Decimal("0.00"),
        citation=Citation("CRR", "117", "(2) named MDB 0%"),
    ),
    # The unrated row of PS1/26 Art. 117(1)(a) Table 2B. Cited to PS1/26, not
    # CRR: UK CRR Art. 117 carries no table (para 1 treats a non-named MDB "in
    # the same manner as exposures to institutions"; para 2 lists the named 0%
    # MDBs). Kept in the COMMON pack rather than b31 because
    # engine/sa/guarantor_rw.py reads it off the CRR pack at module import, so a
    # b31-only home is import-time fatal — the same constraint recorded on
    # ``mdb_risk_weights_table_2b`` in packs/crr.py. Under CRR the value is
    # unreachable (Art. 117(1) routes non-named MDBs through the institution
    # ladder), so a shared home costs nothing in behaviour.
    "mdb_unrated_rw": ScalarParam(
        name="mdb_unrated_rw",
        value=Decimal("0.50"),
        citation=Citation("PS1/26", "117", "(1)(a) Table 2B unrated MDB 50%"),
    ),
    "io_zero_rw": ScalarParam(
        name="io_zero_rw",
        value=Decimal("0.00"),
        citation=Citation("CRR", "118", "named international organisation 0%"),
    ),
    # SA-CCR margined maturity-factor integer counts (CRR Art. 285 MPOR cascade +
    # Art. 279c(2) business-day-year basis). Regime-invariant integer counts —
    # kept int end-to-end (the days-per-year divisor is float()-ed at the call site).
    "mf_margined_floor_days_repo_sft": IntParam(
        name="mf_margined_floor_days_repo_sft",
        value=5,
        citation=Citation("CRR", "285", "(2)(a) MPOR floor for all-SFT netting set = 5 BD"),
    ),
    "mf_margined_floor_days_otc": IntParam(
        name="mf_margined_floor_days_otc",
        value=10,
        citation=Citation("CRR", "285", "(2)(b) MPOR floor for OTC derivative netting set = 10 BD"),
    ),
    "mf_margined_floor_days_large_or_illiquid": IntParam(
        name="mf_margined_floor_days_large_or_illiquid",
        value=20,
        citation=Citation("CRR", "285", "(3) MPOR floor for large/illiquid netting set = 20 BD"),
    ),
    "mf_margined_large_netting_set_trade_count": IntParam(
        name="mf_margined_large_netting_set_trade_count",
        value=5000,
        citation=Citation("CRR", "285", "(3)(a) large netting-set trade-count threshold = 5000"),
    ),
    "mf_margined_dispute_threshold": IntParam(
        name="mf_margined_dispute_threshold",
        value=2,
        citation=Citation("CRR", "285", "(4) MPOR dispute-doubling threshold = more than 2"),
    ),
    "mf_margined_dispute_multiplier": IntParam(
        name="mf_margined_dispute_multiplier",
        value=2,
        citation=Citation("CRR", "285", "(4) MPOR dispute-doubling multiplier = 2x"),
    ),
    "sa_ccr_business_days_per_year": IntParam(
        name="sa_ccr_business_days_per_year",
        value=250,
        citation=Citation("CRR", "279c", "(2) business days per year in the MF sqrt divisor"),
    ),
    # Unmargined maturity-factor remaining-maturity floor: M floored at 10 BD, so
    # MF never drops below sqrt(10/250) = 0.20. Distinct from the Art. 279b start-
    # date floor (on S) and the Art. 285 margined MPOR floors — same 10-BD value,
    # different provision applied to the residual maturity M. Regime-invariant.
    "mf_unmargined_floor_days": IntParam(
        name="mf_unmargined_floor_days",
        value=10,
        citation=Citation(
            "CRR",
            "279c",
            "(1) unmargined remaining-maturity M floored at 10 BD (BCBS CRE52.47-52.48 fn.13)",
        ),
    ),
    # Failed-trade settlement-risk band lower bounds in working days past due
    # (CRR Art. 378 DvP Table 1 / Art. 379 non-DvP Column 4). Integer day counts.
    "failed_trade_dvp_band_5_15_lower_days": IntParam(
        name="failed_trade_dvp_band_5_15_lower_days",
        value=5,
        citation=Citation("CRR", "378", "Table 1 DvP 5-15 working-days band lower bound"),
    ),
    "failed_trade_dvp_band_16_30_lower_days": IntParam(
        name="failed_trade_dvp_band_16_30_lower_days",
        value=16,
        citation=Citation("CRR", "378", "Table 1 DvP 16-30 working-days band lower bound"),
    ),
    "failed_trade_dvp_band_31_45_lower_days": IntParam(
        name="failed_trade_dvp_band_31_45_lower_days",
        value=31,
        citation=Citation("CRR", "378", "Table 1 DvP 31-45 working-days band lower bound"),
    ),
    "failed_trade_dvp_band_46_plus_lower_days": IntParam(
        name="failed_trade_dvp_band_46_plus_lower_days",
        value=46,
        citation=Citation("CRR", "378", "Table 1 DvP 46+ working-days band lower bound"),
    ),
    "failed_trade_non_dvp_col4_lower_days": IntParam(
        name="failed_trade_non_dvp_col4_lower_days",
        value=5,
        citation=Citation("CRR", "379", "(1) non-DvP free-delivery Column 4 t+5 lower bound"),
    ),
    # CCF / CRM integer singletons relocated from data/tables (S13-c). Both are
    # regime-invariant — CRR carries them unchanged into PS1/26 — so they live in
    # the common pack and reach both the crr and b31 resolved packs.
    "oc_short_maturity_threshold_days": IntParam(
        name="oc_short_maturity_threshold_days",
        value=365,
        citation=Citation("CRR", "111", "(1) other-commitments <=1yr maturity day boundary"),
    ),
    "zero_haircut_max_sovereign_cqs": IntParam(
        name="zero_haircut_max_sovereign_cqs",
        value=1,
        citation=Citation("CRR", "227", "(2)(a) max sovereign CQS for zero-haircut repo"),
    ),
    # CRM supervisory-haircut liquidation periods in business days (CRR Art.
    # 224(2)), relocated from data/tables (S13-h). Integer day counts feeding the
    # Art. 226(2) sqrt(T_m/10) scaling; kept int end-to-end.
    "liquidation_period_repo": IntParam(
        name="liquidation_period_repo",
        value=5,
        citation=Citation("CRR", "224", "(2) repo-style transaction liquidation period = 5 BD"),
    ),
    "liquidation_period_capital_market": IntParam(
        name="liquidation_period_capital_market",
        value=10,
        citation=Citation("CRR", "224", "(2) other capital-market liquidation period = 10 BD"),
    ),
    "liquidation_period_secured_lending": IntParam(
        name="liquidation_period_secured_lending",
        value=20,
        citation=Citation("CRR", "224", "(2) secured-lending liquidation period = 20 BD"),
    ),
    # IRB effective-maturity (Art. 162) day-counts homed off engine literals. The
    # one-day floor is regime-invariant — CRR Art. 162(3) and PRA PS1/26 Art. 162(3)
    # both retain the daily-re-margin+revaluation one-day (~1/365 y) override — so it
    # lives in the common pack and reaches both resolved packs. The 0.5y F-IRB SFT
    # supervisory M is CRR-only (Basel 3.1 deleted Art. 162(1); its regime gate is the
    # firb_sft_supervisory_maturity Feature, off under B31, so only CRR reads it), but
    # it is value-safe in the common pack. The intermediate MNA floors are dedicated
    # cited scalars below (irb_maturity_floor_repo_sft_years 5/365,
    # irb_maturity_floor_collateralised_deriv_years 10/365). They use the SAME /365
    # CALENDAR day-count as the one-day floor — NOT the SA-CCR 250-business-day-per-
    # year convention: the Art. 162 maturity floors are calendar-day year-fractions
    # (the 90-day receivables floor is 90/365≈0.25y, a quarter; /250 would give a
    # wrong 0.36y). All four floors are MINIMUMS applied to the remaining maturity
    # (M = clip(remaining, floor, 5y)), never fixed values — except the F-IRB 0.5y,
    # which IS a fixed value (Art. 162(1)).
    # Decimal(N)/Decimal(365) round-trips byte-identically to float(N/365.0).
    # Phase 4 homed the former engine literal _ONE_DAY_YEARS in
    # engine/irb/transforms.py onto this one-day scalar.
    "one_day_maturity_floor_years": ScalarParam(
        name="one_day_maturity_floor_years",
        value=Decimal(1) / Decimal(365),
        citation=Citation(
            "CRR", "162(3)", "one-day (~1/365 y) maturity floor (PS1/26 162(3) retains it)"
        ),
    ),
    # CRR Art. 162(2)(d) / PS1/26 162(2A)(d): 5-day FLOOR on the (weighted-average)
    # remaining maturity for repos / securities-or-commodities lending under a master
    # netting agreement. M = clip(remaining, 5/365, 5y) — a minimum, not a fixed
    # value. Same /365 calendar day-count as the one-day floor. Under CRR the floor
    # applies on MNA alone; under B31 it also needs the 162(2A)(d) daily condition
    # (gated by the mna_intermediate_floor_requires_daily_condition Feature).
    "irb_maturity_floor_repo_sft_years": ScalarParam(
        name="irb_maturity_floor_repo_sft_years",
        value=Decimal(5) / Decimal(365),
        citation=Citation("CRR", "162(2)", "(d) 5-day M floor for repo/SFT under an MNA"),
    ),
    # CRR Art. 162(2)(c) / PS1/26 162(2A)(c)+(da): 10-day FLOOR on the remaining
    # maturity for fully/nearly-fully collateralised derivatives + margin lending
    # under an MNA (and the B31 mixed-MNA set, 162(2A)(da)). M = clip(remaining,
    # 10/365, 5y) — a minimum, not a fixed value.
    "irb_maturity_floor_collateralised_deriv_years": ScalarParam(
        name="irb_maturity_floor_collateralised_deriv_years",
        value=Decimal(10) / Decimal(365),
        citation=Citation(
            "CRR", "162(2)", "(c) 10-day M floor for collateralised derivs/margin lending under MNA"
        ),
    ),
    # CRR Art. 162(1): fixed 0.5y supervisory M for repo-style SFTs under F-IRB. A
    # FIXED value, NOT 0.4y and NOT a floor. Deleted under Basel 3.1 — only CRR reads
    # it (gated by the firb_sft_supervisory_maturity Feature). Phase 4 will REPLACE
    # the inline pl.lit(0.5) in engine/irb/transforms.py with this scalar.
    "firb_sft_supervisory_maturity_years": ScalarParam(
        name="firb_sft_supervisory_maturity_years",
        value=Decimal("0.5"),
        citation=Citation("CRR", "162(1)", "F-IRB fixed 0.5y supervisory M for repo-style SFTs"),
    ),
    # CRR Art. 162(1) other limb: the fixed 2.5y supervisory M for "all other
    # exposures" (everything that is not repo-style / securities-or-commodities
    # lending) under F-IRB. Like its 0.5y sibling this is a FIXED value, not a floor
    # and not a clip bound, and it is CRR-only (PS1/26 Art. 162(1) is "Provision left
    # blank"). Whether it applies is a firm-permission fact — Art. 162(1) second
    # sentence lets the Art. 143 permission substitute the per-exposure Art. 162(2)
    # M — so the engine reads it only when the CRR-only Feature
    # firb_fixed_supervisory_maturity AND the CalculationConfig.firb_fixed_maturity
    # election are both set. Value-safe in the common pack (B31 never reads it).
    "firb_fixed_supervisory_maturity_years": ScalarParam(
        name="firb_fixed_supervisory_maturity_years",
        value=Decimal("2.5"),
        citation=Citation(
            "CRR", "162(1)", "F-IRB fixed 2.5y supervisory M for all non-repo-style exposures"
        ),
    ),
    # Entity-type -> exposure-class classification maps (CRR Art. 112 SA / Art.
    # 147 IRB), relocated from data/tables (S13-d). Category labels, not rates —
    # consumed in Python via Expr.replace_strict (engine/entity_class_maps.py
    # rebinds them; each call site keeps its own replace_strict default). The
    # SA/IRB split diverges for RGLA/PSE/MDB/international_org (Art. 147(3)/(4)(b))
    # and specialised_lending (Art. 147(8)). Regime-invariant base — the Basel
    # 3.1 high-risk demotion is a classifier Feature, not a map change.
    "entity_type_to_sa_class": CategoryMap(
        name="entity_type_to_sa_class",
        key="entity_type",
        citation=Citation("CRR", "112", "Table A2 SA exposure-class mapping by entity type"),
        entries={
            "sovereign": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            "central_bank": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            # CRR / PS1/26 Art. 114(3): the ECB is a central bank, so it takes the
            # CGCB class; the unconditional 0% RW is applied in the SA risk-weight
            # ladder, not by a class of its own (there is no ECB exposure class).
            "central_bank_ecb": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            "rgla_sovereign": ExposureClass.RGLA.value,
            "rgla_institution": ExposureClass.RGLA.value,
            "pse_sovereign": ExposureClass.PSE.value,
            "pse_institution": ExposureClass.PSE.value,
            "mdb": ExposureClass.MDB.value,
            "mdb_named": ExposureClass.MDB.value,
            "international_org": ExposureClass.INTERNATIONAL_ORGANISATION.value,
            "institution": ExposureClass.INSTITUTION.value,
            "bank": ExposureClass.INSTITUTION.value,
            "ccp": ExposureClass.INSTITUTION.value,
            "financial_institution": ExposureClass.INSTITUTION.value,
            "corporate": ExposureClass.CORPORATE.value,
            "company": ExposureClass.CORPORATE.value,
            "individual": ExposureClass.RETAIL_OTHER.value,
            "retail": ExposureClass.RETAIL_OTHER.value,
            # Art. 112(1)(h) natural-person non-SME obligors (alias of individual/retail).
            "natural_person": ExposureClass.RETAIL_OTHER.value,
            # Art. 112(1)(g): SL is a corporate sub-type under SA, not a separate class.
            "specialised_lending": ExposureClass.CORPORATE.value,
            "equity": ExposureClass.EQUITY.value,
            "covered_bond": ExposureClass.COVERED_BOND.value,
            "other_cash": ExposureClass.OTHER.value,
            "other_gold": ExposureClass.OTHER.value,
            # Art. 112(1)(q): the unbacked share of a bullion holding is still an
            # other item; it is the Art. 134(4) 0% it misses, not the class.
            "other_gold_unbacked": ExposureClass.OTHER.value,
            "other_items_in_collection": ExposureClass.OTHER.value,
            "other_tangible": ExposureClass.OTHER.value,
            "other_residual_lease": ExposureClass.OTHER.value,
            # High-risk items (Art. 128): 150% unconditional (SA-only).
            "high_risk": ExposureClass.HIGH_RISK.value,
            "high_risk_venture_capital": ExposureClass.HIGH_RISK.value,
            "high_risk_private_equity": ExposureClass.HIGH_RISK.value,
            "high_risk_speculative_re": ExposureClass.HIGH_RISK.value,
        },
    ),
    "entity_type_to_irb_class": CategoryMap(
        name="entity_type_to_irb_class",
        key="entity_type",
        citation=Citation("CRR", "147", "IRB exposure-class mapping by entity type"),
        entries={
            "sovereign": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            "central_bank": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            # Art. 147(3) / PS1/26 Art. 147(3): the ECB is a central bank and takes
            # the CGCB IRB class (PS1/26 Art. 147A(1)(a) then makes it SA-only).
            "central_bank_ecb": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            # Art. 147(3): RGLA/PSE sovereign-equivalence under IRB.
            "rgla_sovereign": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            # Art. 147(4)(b): RGLA/PSE institution treatment under IRB.
            "rgla_institution": ExposureClass.INSTITUTION.value,
            "pse_sovereign": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            "pse_institution": ExposureClass.INSTITUTION.value,
            "mdb": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            "mdb_named": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            "international_org": ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value,
            "institution": ExposureClass.INSTITUTION.value,
            "bank": ExposureClass.INSTITUTION.value,
            "ccp": ExposureClass.INSTITUTION.value,
            "financial_institution": ExposureClass.INSTITUTION.value,
            "corporate": ExposureClass.CORPORATE.value,
            "company": ExposureClass.CORPORATE.value,
            "individual": ExposureClass.RETAIL_OTHER.value,
            "retail": ExposureClass.RETAIL_OTHER.value,
            "natural_person": ExposureClass.RETAIL_OTHER.value,
            # Art. 147(8): SL is a legitimate IRB sub-class (unlike SA).
            "specialised_lending": ExposureClass.SPECIALISED_LENDING.value,
            "equity": ExposureClass.EQUITY.value,
            "covered_bond": ExposureClass.COVERED_BOND.value,
            "other_cash": ExposureClass.OTHER.value,
            "other_gold": ExposureClass.OTHER.value,
            # Art. 147(2)(g) other non-credit obligation assets; Art. 156(1) 100%.
            "other_gold_unbacked": ExposureClass.OTHER.value,
            "other_items_in_collection": ExposureClass.OTHER.value,
            "other_tangible": ExposureClass.OTHER.value,
            "other_residual_lease": ExposureClass.OTHER.value,
            # High-risk items are SA-only — kept as HIGH_RISK label (no IRB treatment).
            "high_risk": ExposureClass.HIGH_RISK.value,
            "high_risk_venture_capital": ExposureClass.HIGH_RISK.value,
            "high_risk_private_equity": ExposureClass.HIGH_RISK.value,
            "high_risk_speculative_re": ExposureClass.HIGH_RISK.value,
        },
    ),
    # EU member-state -> domestic currency (CRR Art. 114(4)/(7) 0% CGCB RW for
    # exposures in a member state's domestic currency), relocated from
    # data/tables (S13-e). Eurozone members map to EUR; non-euro members to their
    # national currency. Consumed in Python via Expr.replace_strict (default=None)
    # in engine/eu_sovereign.py. Regime-invariant (CRE20.9 preserves it).
    "eu_country_domestic_currency": CategoryMap(
        name="eu_country_domestic_currency",
        key="country_code",
        citation=Citation("CRR", "114", "(4)/(7) EU member-state domestic currency 0% CGCB RW"),
        entries={
            # Eurozone members (EUR)
            "AT": "EUR",
            "BE": "EUR",
            "HR": "EUR",
            "CY": "EUR",
            "EE": "EUR",
            "FI": "EUR",
            "FR": "EUR",
            "DE": "EUR",
            "GR": "EUR",
            "IE": "EUR",
            "IT": "EUR",
            "LV": "EUR",
            "LT": "EUR",
            "LU": "EUR",
            "MT": "EUR",
            "NL": "EUR",
            "PT": "EUR",
            "SK": "EUR",
            "SI": "EUR",
            "ES": "EUR",
            # Non-euro EU members
            "BG": "BGN",  # Bulgarian lev
            "CZ": "CZK",  # Czech koruna
            "DK": "DKK",  # Danish krone
            "HU": "HUF",  # Hungarian forint
            "PL": "PLN",  # Polish zloty
            "RO": "RON",  # Romanian leu
            "SE": "SEK",  # Swedish krona
        },
    ),
    # NOTE: ``obs_product_to_risk_type`` is deliberately NOT here. It used to be,
    # documented as "framework-invariant", but CRR Annex I and PS1/26 Table A1
    # classify documentary credits and shipping / customs / tax bonds differently
    # (Annex I 2(a)/2(b)(i) medium risk 50% vs Table A1 row 6(a)/(d) 20%), so each
    # regime pack carries its own cited map (CM-07 / TR-04).
}
