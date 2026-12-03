"""
Art. 127 defaulted-exposure risk weight for the Standardised Approach.

Pipeline position:
    SA risk-weight ladder (``engine/sa/risk_weights.py::apply_risk_weights``)
    -> apply_defaulted_risk_weight -> Simple-Method substitution / guarantee
    substitution (``engine/sa/rw_adjustments.py``)

Key responsibilities:
- Replace the ladder weight of a defaulted SA row (and the SA-equivalent weight
  of a defaulted IRB row, for the Basel 3.1 output floor, its coverage taken on
  the row's SA outstanding amount) with the Art. 127
  weight: 100% / 150% on the unsecured part by specific-CRA coverage, with the
  Basel 3.1 Art. 127(3) residential non-income 100% and the CRR Art. 127(3)/(4)
  secured-share blend.
- Supersede the row's table key, because no limb reads the weight it replaces
  (P5.42).

Moved out of ``engine/sa/risk_weights.py`` unchanged (2026-11-30) to keep that
module under the engine module-size ratchet; it was ``defaulted_rw.py::apply_defaulted_risk_weight``.

References:
- CRR Art. 127(1)-(4)
- PS1/26 Art. 127(1)-(3), Art. 110(1)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.engine.crm.own_funds_lines import own_funds_line_expr
from rwa_calc.engine.crm.sa_equivalent import SA_EQUIVALENT_OUTSTANDING
from rwa_calc.engine.sa.b31_risk_weight_tables import (
    B31_DEFAULTED_PROVISION_THRESHOLD,
    B31_DEFAULTED_RESI_RE_NON_INCOME_RW,
    B31_DEFAULTED_RW_HIGH_PROVISION,
    B31_DEFAULTED_RW_LOW_PROVISION,
    B31_SUBORDINATED_DEBT_RW,
)
from rwa_calc.engine.sa.crr_real_estate import crr_defaulted_re_secured_share_expr
from rwa_calc.engine.sa.crr_risk_weight_tables import (
    CRR_DEFAULTED_PROVISION_THRESHOLD,
    CRR_DEFAULTED_RW_HIGH_PROVISION,
    CRR_DEFAULTED_RW_LOW_PROVISION,
)
from rwa_calc.engine.sa.re_class import is_commercial_re_class, is_residential_re_class
from rwa_calc.engine.sa.subordinated_debt import is_b31_subordinated_debt
from rwa_calc.engine.sa.table_key_provenance import supersede_key
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)

# Pack-bound Art. 127 values, read through the SA table shims.
_CRR: dict[str, float] = {
    "defaulted_threshold": float(CRR_DEFAULTED_PROVISION_THRESHOLD),
    "defaulted_high": float(CRR_DEFAULTED_RW_HIGH_PROVISION),
    "defaulted_low": float(CRR_DEFAULTED_RW_LOW_PROVISION),
}
_B31: dict[str, float] = {
    "sub_debt": float(B31_SUBORDINATED_DEBT_RW),
    "defaulted_threshold": float(B31_DEFAULTED_PROVISION_THRESHOLD),
    "defaulted_high": float(B31_DEFAULTED_RW_HIGH_PROVISION),
    "defaulted_low": float(B31_DEFAULTED_RW_LOW_PROVISION),
    "defaulted_resi_re_non_income": float(B31_DEFAULTED_RESI_RE_NON_INCOME_RW),
}


@cites("CRR Art. 127")
@cites("PS1/26, paragraph 127")
def apply_defaulted_risk_weight(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """Apply Art. 127 defaulted risk weight to the full post-CRM exposure.

    PS1/26 Art. 127(1)-(2) assign 100% or 150% to the part of a defaulted
    exposure that is not secured by recognised collateral or covered by
    recognised unfunded credit protection, where the unsecured part is
    determined by the CRM method the institution applies (Art. 191A(2)).

    Under the Financial Collateral Comprehensive Method (the default for
    SA), eligible financial collateral has already reduced ``ead_final``
    in the CRM stage and eligible residential/commercial real estate has
    been routed via class reclassification — so ``ead_final`` already
    represents the unsecured value and Art. 127(1) applies to it flat.
    FCSM (Simple Method) is handled downstream by
    ``apply_fcsm_rw_substitution``, which blends the defaulted RW with
    the collateral RW per the substitution rule.

    Basel 3.1 Art. 127(3) / CRE20.88 exception: a residential RE default
    that is not materially dependent on cash-flows of the property is
    assigned 100% flat, regardless of provisions. There is no commercial one.

    CRR Art. 127(3) / (4): the share of a defaulted exposure secured in
    accordance with Art. 125 (residential) or Art. 126 (commercial, P1.315)
    takes 100% and the rest keeps the Art. 127(1) provision weight
    (``crr_real_estate.py::crr_defaulted_re_secured_share_expr``).

    The coverage numerator uses the specific provision for the original item: both
    regimes' Art. 127(1) count "specific credit risk adjustments" only, so a
    general CRA (Tier 2 under Art. 110(1)) cannot buy the 100% weight. This
    runs on every row of the unified frame, so it also sets the SA-equivalent
    weight of a defaulted IRB row for the Basel 3.1 output floor — and there
    the Basel 3.1 denominator is that row's SA outstanding amount
    (``sa_equivalent_outstanding``, ``engine/crm/sa_equivalent.py``): S-TREA is
    calculated as if IRB permission had not been granted (Art. 92(3A)(b)(ii)), so
    the coverage test must not read the IRB EAD's own CCF or gross nominal. A row
    without it (unsplit SA, CCR, CRR, or a frame that bypassed the CRM stage)
    keeps its own ``ead_gross + provision_deducted``.

    References:
    - CRR Art. 110(1) / PS1/26 Art. 110(1): SA general CRA are Tier 2
    - PS1/26 Art. 127(1): unsecured part 100%/150% by provision coverage
    - PS1/26 Art. 92(3A)(b)(ii): an IRB row's S-TREA coverage on the SA basis
    - PS1/26 Art. 127(2): unsecured part determined by the CRM method
    - PS1/26 Art. 127(3) / CRE20.88: RESI RE non-income flat 100%
    - CRR Art. 127(1)-(2): CRR predecessor (pre-provision denominator)
    - CRR Art. 127(3)-(4): 100% on the Art. 125 / 126-secured share

    No limb reads the base weight it replaces, so a defaulted row's
    ``sa_rw_table_key`` reads ``not_table_keyed`` from here on: a wrong table cell
    under it cannot move its output, and the table-key census must not count it
    (``engine/sa/table_key_provenance.py``, P5.42).
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    _uc = pl.col("exposure_class").fill_null("").str.to_uppercase()
    ead = pl.col("ead_final")
    # Both regimes test SPECIFIC credit risk adjustments only (general CRA go
    # to Tier 2, Art. 110(1)). Null only on a frame that bypassed the CRM stage
    # (SA_INPUT_CONTRACT injects it), which has no split: its total is used.
    specific_cra = pl.coalesce(
        "specific_provision_before_guarantee", "provision_specific_allocated", "provision_allocated"
    )

    if resolved_pack.feature("sa_revised_defaulted_treatment"):
        # B31 RESI RE non-income-dependent: 100% flat (Art. 127(3) / CRE20.88).
        is_resi_re_non_income = (
            is_residential_re_class(_uc)
            & ~is_commercial_re_class(_uc)
            & ~pl.col("has_income_cover").fill_null(False)
        )

        # PS1/26 Art. 127(1): denominator is "the outstanding amount of the
        # item or facility" — gross outstanding (pre-CRM, pre-provision).
        # Reconstruct from ead_gross (post-CCF, post-provision, pre-CRM) plus
        # provision_deducted. On an IRB / slotting row that is the S-TREA leg's
        # weight, so its outstanding amount is the SA one the CRM stage wrote —
        # the ITEM's Art. 111 value before collateral and the guarantee split,
        # plus the SA split of its specific CRA (Art. 92(3A)(b)(ii), P1.474) — not
        # its IRB ead_gross (an own CCF, or a nominal the IRB measures gross, Art.
        # 166A(2), would buy a different weight), nor its post-CRM
        # ead_sa_equivalent, nor one leg's share of a split item: Art. 127(1)
        # weighs the unsecured part by the item's amount.
        gross_outstanding = pl.coalesce(
            pl.col(SA_EQUIVALENT_OUTSTANDING),
            pl.col("ead_gross") + pl.col("provision_deducted"),
        )
        provision_rw = (
            pl.when(specific_cra >= _B31["defaulted_threshold"] * gross_outstanding)
            .then(pl.lit(_B31["defaulted_high"]))
            .otherwise(pl.lit(_B31["defaulted_low"]))
        )

        # Predicate order IS the Art. 112 Table A2 waterfall:
        # row 3 subordinated > row 7 real estate > row 5 default (P1.256).
        defaulted_rw = (
            pl.when(is_b31_subordinated_debt(_uc))
            .then(pl.lit(_B31["sub_debt"]))
            .when(is_resi_re_non_income)
            .then(pl.lit(_B31["defaulted_resi_re_non_income"]))
            .otherwise(provision_rw)
        )
    else:
        # CRR Art. 127(1): denominator is the pre-provision exposure value
        # (ead_final is post-provision, so add provision_deducted back).
        unsecured_pre_prov = ead + pl.col("provision_deducted")
        provision_rw = (
            pl.when(specific_cra >= _CRR["defaulted_threshold"] * unsecured_pre_prov)
            .then(pl.lit(_CRR["defaulted_high"]))
            .otherwise(pl.lit(_CRR["defaulted_low"]))
        )
        # CRR Art. 127(3)/(4): the part "fully and completely secured by
        # mortgages on residential/commercial property in accordance with
        # Article 125/126" takes a flat 100%; Art. 127(1)'s provision test
        # governs only "the unsecured part". Art. 124(1) caps the secured part
        # at the Art. 125(2)(d) 80% / Art. 126(2)(d) 50% of value, so the two
        # coexist as a blend rather than a flat override — assigning 100% to
        # the WHOLE exposure (as the audit bullet proposed) would under-
        # capitalise the slice above the cap. Gated on a usable LTV: a null
        # LTV must not buy the 100% leg off missing data (P1.257). Each limb
        # needs its own article's conditions; the commercial one reads the
        # same Art. 126 test as the non-defaulted 50% weight (P1.315).
        secured_share = crr_defaulted_re_secured_share_expr(_uc)
        defaulted_rw = (
            pl.when(secured_share.is_not_null())
            .then(
                pl.lit(_CRR["defaulted_high"]) * secured_share
                + provision_rw * (1.0 - secured_share)
            )
            .otherwise(provision_rw)
        )

    # Art. 128 (HIGH_RISK) takes precedence per Table A2 priority 4 > 5. An own-funds
    # line keeps its 12.5 pin: Art. 127 weights a defaulted EXPOSURE (CC-08).
    is_defaulted = (
        pl.col("is_defaulted").fill_null(False) & (_uc != "HIGH_RISK") & ~own_funds_line_expr()
    )

    return exposures.with_columns(
        pl.when(is_defaulted)
        .then(defaulted_rw)
        .otherwise(pl.col("risk_weight"))
        .alias("risk_weight"),
        # No limb above reads the base weight it replaces (P5.42).
        supersede_key(is_defaulted),
    )
