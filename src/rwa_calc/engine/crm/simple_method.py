"""
Financial Collateral Simple Method (Art. 222).

Pipeline position:
    CRMProcessor (Step 4 alternative) -> engine/sa/rw_adjustments.py::apply_fcsm_rw_substitution

Key responsibilities:
- Aggregate eligible financial collateral per exposure (raw market value, no haircuts)
- Derive collateral risk weight from issuer type and CQS (Art. 114-134)
- Weight equity collateral as a direct equity exposure: CRR Art. 133(2) 100%;
  PS1/26 Art. 133(3) 250%, modified for 2027-2029 to the PS1/26 General
  Provisions rule 4.2 160% / 190% / 220% for a firm without IRB permission on
  31 December 2026 (rule 4.1)
- Apply the 20% floor per item (Art. 222(3))
- Apply the same-currency 0% RW carve-out per item — CRR and PRA PS1/26
  Art. 222(6) — for cash and 0%-RW sovereign bonds
- Remove whole collateral items whose maturity is shorter than the exposure's
  (Art. 239(1)), both residuals derived from dates against the reporting date;
  CRR caps the exposure's at five years (Art. 238(1)), PS1/26 does not (its Art.
  238(1A) leaves the Simple Method out) - pack Feature
  ``fcsm_maturity_gate_caps_underlying_maturity``
- Basel 3.1: leave on-balance-sheet netting out of the Simple Method for SA rows —
  PS1/26 Art. 222(3A)(a)(i) makes the Art. 219 netted value the exposure value, so
  the netted deposit reduces EAD (pack Feature
  ``on_bs_netting_sets_exposure_value_under_fcsm``), and an IRB row's netted
  deposit, kept in the pool for the output floor (P2.27), is outside the Art.
  239(1) gate (Art. 219(3)); CRR Art. 219 keeps netting as cash, gated
- Set fcsm_* columns on exposure frame for SA calculator RW substitution
- Do NOT reduce EAD by Simple-Method collateral (that is the Comprehensive
  Method's mechanism)
- Keep counterparty-credit-risk rows out of every pool, share and direct pledge
  (CRR Art. 223(5A) / PS1/26 Art. 191A(4)), as the Comprehensive path does

References:
- CRR Art. 222: Financial Collateral Simple Method
- PRA PS1/26 Art. 222: Retained for SA exposures under Basel 3.1; (3A) the
  exposure value it weights
- PRA PS1/26 Art. 133(3) and Credit Risk: General Provisions (CRR) Part rules
  4.1-4.2: the direct equity weight Art. 222(3) takes for equity collateral
- CRR / PRA PS1/26 Art. 219: on-balance-sheet netting
- CRR / PRA PS1/26 Art. 239(1): Simple-Method maturity-mismatch eligibility
- CRR Art. 238(1): five-year cap on the underlying's maturity (unscoped); PRA
  PS1/26 Art. 238(1)/(1A): the same cap, for methods other than the Simple Method
- CRR Art. 191A / PRA PS1/26 Art. 191A: CRM method selection framework
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.domain.enums import CQS, ApproachType, CRMCollateralMethod
from rwa_calc.engine.crm.eligibility import financial_collateral_ineligible_expr
from rwa_calc.engine.crm.expressions import (
    art207_attested_expr,
    ccr_engine_row_expr,
    on_bs_netting_reference_expr,
    sa_fccm_type_eligible_expr,
)
from rwa_calc.engine.crm.haircuts import residual_years_expr, with_derived_residual_maturity
from rwa_calc.engine.equity_transitional import (
    had_irb_permission_at_2026_year_end,
    standardised_transitional_weights,
)
from rwa_calc.engine.sa.b31_risk_weight_tables import B31_CORPORATE_RISK_WEIGHTS
from rwa_calc.engine.sa.crr_risk_weight_tables import (
    CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS,
    CORPORATE_RISK_WEIGHTS,
    INSTITUTION_RISK_WEIGHTS_B31_ECRA,
    INSTITUTION_RISK_WEIGHTS_CRR,
)
from rwa_calc.rulebook import RulepackV0
from rwa_calc.rulebook.compile import scalar_value

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import date

    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack

#: The exposure-side pooling basis / direct-pledge membership the Simple Method
#: shares loan-table collateral on: the exposure's EAD and 1.0, but 0.0 on a
#: counterparty-credit-risk row (``ccr_engine_row_expr``). Scratch columns, dropped
#: with the other ``_fcsm_`` columns.
_FCSM_POOL_BASIS = "_fcsm_pool_basis"
_FCSM_POOL_MEMBER = "_fcsm_pool_member"
#: The exposure's own denomination (pre-FX-conversion ``original_currency``, else
#: ``currency`` per row) the Art. 222(6) same-currency test reads. Scratch.
_FCSM_EXP_DENOMINATION = "_fcsm_exp_denomination"
#: The exposure's residual maturity in years for the Art. 239(1) gate
#: (``_exposure_residual_years_expr``; null on a counterparty-credit-risk row, which
#: no loan-table pledge reaches). Scratch.
_FCSM_EXP_RESIDUAL = "_fcsm_exp_residual_years"
#: The pack Feature selecting the Basel 3.1 netting route (module docstring).
_NETTING_SETS_EXPOSURE_VALUE = "on_bs_netting_sets_exposure_value_under_fcsm"
#: The pack Feature capping the exposure maturity of the Art. 239(1) gate at the
#: Art. 238(1) five years (CRR on; PS1/26 Art. 238(1A) leaves the Simple Method out).
_GATE_CAPS_UNDERLYING_MATURITY = "fcsm_maturity_gate_caps_underlying_maturity"


@dataclass(frozen=True)
class _FcsmFloors:
    """Art. 222 FCSM floors, discount and equity collateral weight, resolved once per call.

    Four regime-invariant Financial Collateral Simple Method scalars (CRR
    Art. 222 / PRA PS1/26 Art. 222 — the common pack) and the equity collateral
    weight (``_fcsm_equity_collateral_rw``: the regime packs' Art. 133 weight,
    modified by PS1/26 rule 4.2 where it applies), threaded into the per-item
    expression builders (superseding the deleted ``data/tables/crr_simple_method``
    module-level constants).
    """

    rw_floor: float
    sovereign_bond_discount: float
    sft_cmp_floor: float
    sft_non_cmp_floor: float
    equity_collateral_rw: float

    @classmethod
    def from_pack(cls, pack: ResolvedRulepack, config: CalculationConfig) -> _FcsmFloors:
        """Read the Art. 222 scalars, and resolve the equity weight for the run's firm and date."""
        return cls(
            rw_floor=scalar_value(pack.scalar_param("fcsm_rw_floor")),
            sovereign_bond_discount=scalar_value(pack.scalar_param("fcsm_sovereign_bond_discount")),
            sft_cmp_floor=scalar_value(pack.scalar_param("fcsm_sft_cmp_floor")),
            sft_non_cmp_floor=scalar_value(pack.scalar_param("fcsm_sft_non_cmp_floor")),
            equity_collateral_rw=_fcsm_equity_collateral_rw(pack, config),
        )


def _derive_collateral_rw_expr(is_basel_3_1: bool = False, *, equity_rw: float = 1.0) -> pl.Expr:
    """Derive the SA risk weight for financial collateral per Art. 222(3).

    "The risk weight that they would assign under Chapter 2 of Title II ...
    where the lending institution had a direct exposure to the collateral
    instrument" — i.e., the SA risk weight that would apply if the collateral
    were itself an exposure. Every weight below is therefore derived from a
    Chapter 2 table, and diverges by regime wherever that table does.

    Args:
        is_basel_3_1: Whether Basel 3.1 tables apply (affects institution CQS 2
            ECRA divergence and corporate CQS 5).
        equity_rw: SA risk weight for equity held as FCSM collateral, resolved
            by ``_fcsm_equity_collateral_rw``: the regime packs'
            ``fcsm_equity_collateral_rw`` (CRR 1.0, B31 2.5), or the PS1/26
            rule 4.2 weight (1.6 / 1.9 / 2.2) in 2027-2029 for a firm without IRB
            permission on 31 December 2026. Defaults to 1.0 (100%) for direct
            callers; production supplies the resolved value.

    Returns:
        Polars expression producing the collateral's own risk weight (float).
    """
    cqs = pl.col("issuer_cqs")
    ctype = pl.col("collateral_type").str.to_lowercase()

    # Cash, deposits, gold → 0% (Art. 134(1)/(4))
    is_cash_or_gold = ctype.is_in(["cash", "deposit", "gold"])

    # Sovereign/central government bonds → Art. 114 Table 1.
    # Values sourced from CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS so that table
    # remains the single source of truth.
    is_sovereign = (
        pl.col("issuer_type")
        .fill_null("")
        .str.to_lowercase()
        .is_in(["sovereign", "central_government", "central_bank"])
    )
    sov_table = CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS
    sovereign_rw = (
        pl.when(cqs == 1)
        .then(float(sov_table[CQS.CQS1]))
        .when(cqs == 2)
        .then(float(sov_table[CQS.CQS2]))
        .when(cqs == 3)
        .then(float(sov_table[CQS.CQS3]))
        .when(cqs == 4)
        .then(float(sov_table[CQS.CQS4]))
        .when(cqs == 5)
        .then(float(sov_table[CQS.CQS5]))
        .when(cqs == 6)
        .then(float(sov_table[CQS.CQS6]))
        .otherwise(float(sov_table[CQS.UNRATED]))  # unrated sovereign → conservative 100%
    )

    # Institution bonds → Art. 120 Table 3 (CRR) / PRA PS1/26 Table 3 ECRA (B31).
    # CQS 2 diverges: 50% under CRR, 30% under B31 ECRA. Risk weights are sourced
    # from INSTITUTION_RISK_WEIGHTS_CRR / _B31_ECRA so the dicts remain the single
    # source of truth.
    is_institution = (
        pl.col("issuer_type")
        .fill_null("")
        .str.to_lowercase()
        .is_in(["institution", "bank", "credit_institution"])
    )
    inst_table = INSTITUTION_RISK_WEIGHTS_B31_ECRA if is_basel_3_1 else INSTITUTION_RISK_WEIGHTS_CRR
    institution_rw = (
        pl.when(cqs == 1)
        .then(float(inst_table[CQS.CQS1]))
        .when(cqs == 2)
        .then(float(inst_table[CQS.CQS2]))
        .when(cqs == 3)
        .then(float(inst_table[CQS.CQS3]))
        .when(cqs == 4)
        .then(float(inst_table[CQS.CQS4]))
        .when(cqs == 5)
        .then(float(inst_table[CQS.CQS5]))
        .when(cqs == 6)
        .then(float(inst_table[CQS.CQS6]))
        .otherwise(float(inst_table[CQS.UNRATED]))
    )

    # Equity → Art. 222(3): the collateralised portion takes "the risk weight
    # that they would assign under Chapter 2 ... where the lending institution
    # had a direct exposure to the collateral instrument". The weight is DERIVED
    # from Chapter 2, not prescribed by Art. 222 — Art. 222(1) is the usage
    # restriction on electing the method and fixes no weight. So equity-exposure
    # character is exactly what governs, and the two regimes diverge: CRR
    # Art. 133(2) 100%, PS1/26 Art. 133(3) 250%, which PS1/26 rule 4.2 modifies
    # to 160% / 190% / 220% in 2027-2029 for a firm without IRB permission on
    # 31 December 2026. The weight is resolved once per call
    # (``_fcsm_equity_collateral_rw``); the keyword default is only for direct
    # callers.
    #
    # The membership test is wider than the Art. 197(1)(f) eligibility gate that
    # runs upstream (P1.330), so only main-index equity actually reaches here.
    is_equity = ctype.is_in(["equity", "equity_main_index", "equity_other"])

    # Corporate bonds → Art. 122 Table 5 (CRR) / Table 6 (B31). B31 diverges at
    # CQS 3 (0.75 vs 1.00 per PRA PS1/26 Art. 122(2)). Risk weights sourced from
    # CORPORATE_RISK_WEIGHTS (CRR) / B31_CORPORATE_RISK_WEIGHTS (B31) so each
    # table remains the single source of truth for its framework. Note: the two
    # dicts use different key types (CQS enum vs raw int), so build a uniform
    # int-keyed map of floats here for the per-CQS lookup.
    if is_basel_3_1:
        corp = {k: float(v) for k, v in B31_CORPORATE_RISK_WEIGHTS.items()}
    else:
        corp = {
            1: float(CORPORATE_RISK_WEIGHTS[CQS.CQS1]),
            2: float(CORPORATE_RISK_WEIGHTS[CQS.CQS2]),
            3: float(CORPORATE_RISK_WEIGHTS[CQS.CQS3]),
            4: float(CORPORATE_RISK_WEIGHTS[CQS.CQS4]),
            5: float(CORPORATE_RISK_WEIGHTS[CQS.CQS5]),
            6: float(CORPORATE_RISK_WEIGHTS[CQS.CQS6]),
            None: float(CORPORATE_RISK_WEIGHTS[CQS.UNRATED]),
        }
    corporate_rw = (
        pl.when(cqs == 1)
        .then(corp[1])
        .when(cqs == 2)
        .then(corp[2])
        .when(cqs == 3)
        .then(corp[3])
        .when(cqs == 4)
        .then(corp[4])
        .when(cqs == 5)
        .then(corp[5])
        .when(cqs == 6)
        .then(corp[6])
        .otherwise(corp[None])  # unrated corporate
    )

    return (
        pl.when(is_cash_or_gold)
        .then(pl.lit(0.0))
        .when(is_sovereign)
        .then(sovereign_rw)
        .when(is_institution)
        .then(institution_rw)
        .when(is_equity)
        .then(pl.lit(equity_rw))
        .otherwise(corporate_rw)  # default: treat as corporate bond
    )


@cites("CRR Art. 222(3)")
@cites("PS1/26, paragraph 222")
@cites("PS1/26, paragraph 4.1")
@cites("PS1/26, paragraph 4.2")
def _fcsm_equity_collateral_rw(pack: ResolvedRulepack, config: CalculationConfig) -> float:
    """The Art. 222(3) weight of equity collateral: the weight of a direct equity exposure.

    Art. 222(3) (ps126app1.pdf p.199) assigns the collateralised portion "the
    risk weight that it would assign [...] where the institution had a direct
    exposure to the collateral instrument". For equity that is Art. 133(3)'s
    250% (``fcsm_equity_collateral_rw``; CRR Art. 133(2): 100%), and rule 4.2
    (p.20) "modifies paragraph 3 of [...] Article 133 for a transitional period
    beginning with 1 January 2027 and ending with 31 December 2029" to 160% /
    190% / 220%, for a firm that "did not have permission to use the Internal
    Ratings Based Approach under Article 143 of CRR on 31 December 2026" (rule
    4.1). The rule 4.2 weight therefore replaces 250% only when all three hold:
    the ``equity_transitional`` Feature is on (Basel 3.1), the reporting date
    is inside the period, and the firm had no IRB permission on 31 December
    2026 (``had_irb_permission_at_2026_year_end``: F-IRB, A-IRB or slotting, or
    the stated fact). This is the treatment ``EquityCalculator`` gives the firm's
    direct equity.

    Only the rule 4.2 (standard) weight is reachable: Simple Method equity must
    be "included in a main index" (Art. 197(1)(f)), so it is listed and never a
    Glossary "higher risk equity exposure" (rule 4.3). Rule 4.2 also excludes an
    exposure "within the scope of paragraph 6" of Art. 133 (a deduction, an
    Art. 89(3) 1,250% item or an Art. 48(4) 250% significant investment). That
    turns on the firm's own holdings in the issuer, which the collateral frame
    does not carry, so it is not modelled here, as it is not for the end-state
    weight either.

    Outside those conditions the collateral keeps 250%. For a firm that HAD IRB
    permission that is the engine's interim treatment of its direct equity too
    (rules 4.5 / 4.6 are not implemented and the run is warned, CFG003); when
    they are, this weight should be revisited with them.
    """
    end_state_rw = scalar_value(pack.scalar_param("fcsm_equity_collateral_rw"))
    if not pack.feature("equity_transitional"):
        return end_state_rw
    weights = standardised_transitional_weights(pack, config.reporting_date)
    if weights is None or had_irb_permission_at_2026_year_end(config):
        return end_state_rw
    standard_rw, _higher_risk_rw = weights
    return standard_rw


def _is_art_222_6_carveout_expr() -> pl.Expr:
    """Non-SFT same-currency cash / 0%-RW sovereign carve-out (Art. 222(6)).

    CRR and PRA PS1/26 Art. 222(6) (the same paragraph number in both): the 20%
    floor from Art. 222(3) does not apply to the following same-currency carve-outs
    when the exposure is NOT an SFT:
    (a) Cash deposit or cash assimilated instrument
    (b) 0%-RW sovereign debt securities (subject to 20% market-value discount)

    SFT-specific 0%/10% under Art. 222(4) is a separate branch handled by the
    secured-floor expression — see ``_secured_floor_expr``.

    The currency match is checked via `_fcsm_same_currency` (set upstream).
    """
    ctype = pl.col("collateral_type").str.to_lowercase()
    is_same_currency = pl.col("_fcsm_same_currency").fill_null(False)
    is_not_sft = ~pl.col("_fcsm_exposure_is_sft").fill_null(False)

    # (a) Cash/deposit in same currency
    is_cash_same_ccy = ctype.is_in(["cash", "deposit"]) & is_same_currency

    # (b) 0%-RW sovereign bond in same currency (CQS 1 sovereign → 0% RW)
    is_zero_rw_sovereign = (
        (pl.col("_fcsm_item_rw").abs() < 1e-10)
        & is_same_currency
        & ~ctype.is_in(["cash", "deposit", "gold", "equity", "equity_main_index", "equity_other"])
    )

    return (is_cash_same_ccy | is_zero_rw_sovereign) & is_not_sft


def _secured_floor_expr(floors: _FcsmFloors) -> pl.Expr:
    """Per-item secured-portion RW for FCSM, encoding Art. 222(3)/(4)/(6).

    Decision tree (per Art. 222 paragraph priority):
      1. SFT + Art. 227 zero-haircut criteria met → Art. 222(4) carve-out
         - Counterparty is core market participant → 0% (Art. 222(4)(a))
         - Otherwise                                → 10% (Art. 222(4)(b))
      2. Non-SFT + same-currency cash / 0%-RW sovereign → Art. 222(6) → 0%
      3. Otherwise → max(item_rw, 20% Art. 222(3) general floor)

    The 20% general floor and the SFT CMP / non-CMP floors come from ``floors``
    (the common-pack Art. 222 scalars resolved by ``compute_fcsm_columns``).
    Reads ``_fcsm_exposure_is_sft``, ``_fcsm_cp_is_cmp``,
    ``_fcsm_qualifies_for_zero_haircut`` propagated by ``compute_fcsm_columns``.
    """
    is_sft = pl.col("_fcsm_exposure_is_sft").fill_null(False)
    is_cmp = pl.col("_fcsm_cp_is_cmp").fill_null(False)
    qualifies_zero_hc = pl.col("_fcsm_qualifies_for_zero_haircut").fill_null(False)
    item_rw = pl.col("_fcsm_item_rw")
    floor = pl.lit(floors.rw_floor)

    sft_carveout_active = is_sft & qualifies_zero_hc
    cmp_floor = pl.lit(floors.sft_cmp_floor)
    non_cmp_floor = pl.lit(floors.sft_non_cmp_floor)

    return (
        pl.when(sft_carveout_active & is_cmp)
        .then(cmp_floor)
        .when(sft_carveout_active & ~is_cmp)
        .then(non_cmp_floor)
        .when(_is_art_222_6_carveout_expr())
        .then(pl.lit(0.0))
        .otherwise(pl.max_horizontal(item_rw, floor))
    )


@cites("CRR Art. 222")
def compute_fcsm_columns(
    exposures: pl.LazyFrame,
    collateral: pl.LazyFrame | None,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """Compute FCSM columns on the exposure frame.

    Aggregates eligible financial collateral per exposure and sets:
    - fcsm_collateral_value: total raw market value of eligible financial collateral
      allocated to this exposure (capped at EAD)
    - fcsm_collateral_rw: weighted-average SA risk weight of the collateral

    Does NOT modify any EAD columns. The SA calculator uses these columns
    for risk weight substitution via ``apply_fcsm_rw_substitution``, which
    also declines a leg whose collateral outweighs the exposure (Art. 193;
    P1.346).

    The columns are computed on every row, but an IRB / slotting row's own
    capital is unaffected — the Simple Method is SA-only per Art. 222. They
    reach such a row only through its Basel 3.1 S-TREA leg (``sa_rwa``, PS1/26
    Art. 92(3A)), and only where the firm recognises SA funded CRM there
    (``OutputFloorConfig.recognise_sa_funded_crm``, Art. 108(1) / 191A; P1.474).

    Basel 3.1 (pack Feature ``on_bs_netting_sets_exposure_value_under_fcsm``): the
    synthetic on-balance-sheet netting rows that secure an SA exposure are left
    out of the pool. PS1/26 Art. 222(3A)(a)(i) weights "the exposure value
    calculated in accordance with" Art. 219, so the netted deposit reduces the
    exposure value (``undo_sa_ead_reduction`` keeps that part of the
    Comprehensive deduction) instead of being Simple-Method cash. Any other
    Simple-Method collateral then weights the netted exposure value. Beside a
    cross-currency deposit (the Art. 219(2) 8% haircut replaces the 20% floor),
    RWA falls in two more cases, both because the deposit's 0% has left the
    Simple-Method blend: (a) where the deposit and a pledge weighted above 0%
    together exceed the gross value, since the deposit is no longer averaged
    against the pledge over the gross value (deposit 4,000 + CQS 2 bond 4,000 on
    6,000: 1,500 -> 1,000); (b) where the pledge is weighted above the obligor's
    own weight, over-collateralised or not, since it then stands alone and the
    Art. 193(2A) decline in ``apply_fcsm_rw_substitution`` disregards it
    (deposit 2,000 + 160% equity 2,000: 5,200 -> 4,000), or - where the blend
    was declined already and the deposit discarded with it - the deposit now
    nets regardless (deposit 500 + equity 3,000: 6,000 -> 5,500). An IRB row
    keeps its netting row here: its output-floor SA-equivalent is weighted on an
    exposure value the floor does not net (P2.27) - and, under Basel 3.1, outside
    the Art. 239(1) gate below, so its relief (0%, or the Art. 222(3) 20% floor
    for a deposit in another currency), and the IRB row's S-TREA, are what they
    were before P1.462. CRR Art. 219 treats netting as cash collateral,
    so under CRR every netting row stays in the pool and meets the gate.

    Art. 239(1) gate: each collateral item whose residual maturity is shorter
    than the exposure's is removed whole (binary — the Art. 239(2) scaling is not
    a Simple-Method mechanism). Both residuals are derived from dates at the
    reporting date: the exposure's from its ``maturity_date``
    (``_exposure_residual_years_expr``: capped at five years under CRR Art.
    238(1), uncapped under PS1/26, whose Art. 238(1) does not reach the Simple
    Method - pack Feature ``fcsm_maturity_gate_caps_underlying_maturity``), the
    pledge's from a supplied ``residual_maturity_years`` or else its
    ``maturity_date`` (``haircuts.with_derived_residual_maturity``). A facility-
    or counterparty-level pledge compares with the longest maturity in that
    pool. Under Basel 3.1 an undated member counts as +infinity (an owner-policy
    reading, P1.462), so it disqualifies a dated pool pledge for every member of
    the pool; under CRR it counts at the five-year cap, as any loan of five years
    or more does. The gate moves RWA BOTH ways. Removing an item weighted below
    the obligor raises it; removing one weighted ABOVE the obligor lowers it, in
    both regimes - Art. 222(3) sets no ceiling on the collateral's weight, so
    such an item was raising its covered part (cash 4,000 + a 3y CQS 3 bond 500
    on a 20% obligor: CRR 800 -> 400), or dragging the whole leg into the Art.
    193 decline (cash 1,000 + the bond 3,000: 1,200 -> 1,000). Unlike the netting
    reroute the gate has no approach filter, so under Basel 3.1 it moves an IRB
    row's output-floor S-TREA (and the floor threshold) the same ways: up
    wherever a lower-weighted pledge matures before the loan; down where a pledge
    weighted above the obligor does. An IRB row's netted deposit is not gated
    under Basel 3.1 (``_apply_maturity_eligibility_gate``: PS1/26 Art. 219(3)
    gives netting the Art. 239(2) scaling, not Art. 239(1)). The IRB row's own
    RWEA is unaffected.

    Args:
        exposures: Exposure frame with ead_gross, exposure_reference, etc.
        collateral: Collateral frame (may be None if no collateral).
        config: Calculation configuration (``reporting_date`` dates both
            residuals of the Art. 239(1) gate).
        pack: Resolved rulepack supplying the Art. 222 floor scalars, the
            netting Feature and the Art. 238(1) maturity cap. Production passes
            the run's pack; direct callers default to ``None``, which resolves a
            pack from ``config`` (same regime/date).

    Returns:
        Exposure frame with fcsm_collateral_value and fcsm_collateral_rw columns.
    """
    if collateral is None:
        return _add_default_fcsm_columns(exposures)

    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    floors = _FcsmFloors.from_pack(resolved_pack, config)

    schema = exposures.collect_schema()
    schema_names = schema.names()
    ead_col = "ead_gross" if "ead_gross" in schema_names else "ead"
    exp_ref_col = "exposure_reference" if "exposure_reference" in schema_names else "loan_reference"
    facility_col = "parent_facility_reference"
    cp_col = "counterparty_reference"

    # Review CL-04 / CC-07 on this path too: an SA-CCR / FCCM SFT / failed-trade /
    # default-fund row already reflects its collateral under the CCR Part (CRR
    # Art. 223(5A); PS1/26 Art. 191A(4) disapplies the CRM articles to it), so no
    # loan-table pool, pro-rata share or direct pledge may substitute its weight.
    # The shares below are sized on this basis, so a pool goes wholly to the
    # counterparty's other rows. A null ``risk_type`` is not a CCR row. Nor is a
    # CCR row's maturity what a pooled pledge is measured against (Art. 239(1)).
    is_ccr = ccr_engine_row_expr()
    exposure_maturity_cap = (
        scalar_value(resolved_pack.scalar_param("crm_underlying_maturity_cap_years"))
        if resolved_pack.feature(_GATE_CAPS_UNDERLYING_MATURITY)
        else None
    )
    exposures = ensure_columns(
        exposures,
        {
            "risk_type": ColumnSpec(pl.String, required=False),
            "maturity_date": ColumnSpec(pl.Date, required=False),
        },
        present=schema_names,
    ).with_columns(
        pl.when(is_ccr).then(pl.lit(0.0)).otherwise(pl.col(ead_col)).alias(_FCSM_POOL_BASIS),
        pl.when(is_ccr).then(pl.lit(0.0)).otherwise(pl.lit(1.0)).alias(_FCSM_POOL_MEMBER),
        pl.when(is_ccr)
        .then(pl.lit(None, dtype=pl.Float64))
        .otherwise(_exposure_residual_years_expr(config.reporting_date, exposure_maturity_cap))
        .alias(_FCSM_EXP_RESIDUAL),
    )
    if "currency" in schema_names:
        exposures = exposures.with_columns(
            _denomination_expr(schema_names).alias(_FCSM_EXP_DENOMINATION)
        )

    schema_flags = _SchemaFlags(
        sft_col=_resolve_sft_column(schema_names),
        has_cmp_col="cp_is_core_market_participant" in schema_names,
        has_currency="currency" in schema_names,
        has_facility=facility_col in schema_names,
        has_counterparty=cp_col in schema_names,
    )

    # 0. Basel 3.1: an SA exposure's netted deposit is not Simple-Method collateral
    #    (PS1/26 Art. 222(3A)(a)(i)); CRR Art. 219 keeps it as cash.
    netting_sets_exposure_value = resolved_pack.feature(_NETTING_SETS_EXPOSURE_VALUE)
    if netting_sets_exposure_value:
        collateral = _without_sa_netting_rows(collateral, exposures, exp_ref_col, schema_names)

    # 1. Filter to eligible financial collateral + ensure zero-haircut flag
    # 2. Derive per-item RW. The institution (Art. 120 ECRA/SCRA) and corporate
    #    (Art. 122 Table 6) SA RW tables selected here are the SAME regime concept
    #    the SA calculator gates — reuse the cited `sa_revised_risk_weight_tables`
    #    Feature (S9b dedupe) rather than reading config.is_basel_3_1. The helper
    #    keeps its `is_b31` bool plumbing param (Option B).
    # 2b. The pledge's residual maturity for the Art. 239(1) gate: a supplied
    #    residual, else its maturity_date (null when it states neither).
    eligible = with_derived_residual_maturity(
        ensure_columns(
            _prepare_eligible_collateral(
                collateral,
                resolved_pack.feature("sa_revised_risk_weight_tables"),
                floors.equity_collateral_rw,
            ),
            {
                "residual_maturity_years": ColumnSpec(pl.Float64, required=False),
                "maturity_date": ColumnSpec(pl.Date, required=False),
            },
        ),
        config.reporting_date,
    )

    # 3. Multi-level join (direct + facility + counterparty) to bring exposure
    # currency, maturity, SFT and CMP flags onto each collateral row.
    coll_with_exp = _join_exposure_levels(
        eligible, exposures, exp_ref_col, facility_col, cp_col, ead_col, schema_flags
    )

    # 4. Resolve coalesced exposure-level columns and Art. 222(4) gating flags.
    coll_with_exp = _resolve_exposure_levels(coll_with_exp)

    # 5. Same-currency check + Art. 222(6)(b) sovereign-bond discount.
    coll_with_exp = _apply_currency_and_sovereign_discount(coll_with_exp, floors)

    # 6. Per-item secured-portion RW (Art. 222(3)/(4)/(6) decision tree).
    coll_with_exp = coll_with_exp.with_columns(
        _secured_floor_expr(floors).alias("_fcsm_effective_rw"),
    )

    # 6b. Art. 239(1) FCSM maturity-mismatch eligibility gate. Under Basel 3.1 the
    #     netting rows still in the pool (an IRB row's floor basis) are outside it:
    #     PS1/26 Art. 219(3) gives netting the Art. 239(2) scaling instead.
    coll_with_exp = _apply_maturity_eligibility_gate(
        coll_with_exp, netting_outside_gate=netting_sets_exposure_value
    )

    # 7. Aggregate per beneficiary_reference.
    agg = _aggregate_per_beneficiary(coll_with_exp)

    # 8-9. Multi-level join back to exposures and combine with pro-rata shares,
    # sized on the CCR-excluding pooling basis.
    result = _join_aggregates_back(
        exposures, agg, exp_ref_col, facility_col, cp_col, _FCSM_POOL_BASIS, schema_flags
    )

    # 10. Cap collateral value at EAD; RW floor was applied per-item in step 6.
    result = _finalise_fcsm_columns(result, ead_col)

    # Drop temporary columns
    temp_cols = [
        c
        for c in result.collect_schema().names()
        if c.startswith("_fcsm_") or c in ("_fac_ead_total", "_cp_ead_total")
    ]
    return result.drop(temp_cols)


@cites("CRR Art. 219")
@cites("PS1/26 Art. 219")
@cites("PS1/26 Art. 222")
def undo_sa_ead_reduction(exposures: pl.LazyFrame, *, pack: ResolvedRulepack) -> pl.LazyFrame:
    """Undo the Comprehensive Method's financial collateral EAD reduction for SA.

    Under the Simple Method, EAD is NOT reduced by financial collateral.
    The Comprehensive Method pipeline (which also runs for IRB LGD adjustment)
    sets ead_after_collateral = ead_gross - collateral_adjusted_value for SA.
    This function restores ead_after_collateral = ead_gross for SA exposures —
    less, under Basel 3.1, the on-balance-sheet netting part of that deduction.

    IRB exposures are unaffected (they already keep ead_gross in the
    Comprehensive pipeline because LGD adjustment handles collateral).

    ``on_bs_netting_adjusted_value`` is the on-balance-sheet netting PART of
    ``collateral_adjusted_value``, and what happens to it is the pack Feature
    ``on_bs_netting_sets_exposure_value_under_fcsm``:

    - Disabled (CRR): Art. 219 makes the netted deposit cash collateral, which the
      Simple Method recognises as Simple-Method cash (``fcsm_collateral_value``),
      so the netting part is undone with the rest. Left standing beside a zeroed
      collateral value it would have a reader that takes one from the other
      report a negative collateral amount.
    - Enabled (Basel 3.1): PS1/26 Art. 222(3A)(a)(i) weights "the exposure value
      calculated in accordance with" Art. 219, so the netting part stays deducted
      — net of the Art. 219(2) currency haircut and the Art. 219(3) / 239(2)
      maturity scaling the Comprehensive step already applied — and
      ``collateral_adjusted_value`` keeps exactly that part. ``compute_fcsm_columns``
      left the netted deposit out of the Simple-Method pool, so it is counted once.

    Either way the Simple-Method collateral of an SA row is then capped at the
    exposure value it is weighting (Art. 222(3) "portions of exposure values that
    are collateralised"): ``compute_fcsm_columns`` capped it at the gross value
    before the netting was valued.

    Args:
        exposures: Exposure frame after Comprehensive Method processing.
        pack: Resolved rulepack supplying the netting Feature. Required: a
            default would pick a regime's netting route for the caller.

    Returns:
        Exposure frame with SA EAD restored to its Simple-Method exposure value.
    """
    schema = exposures.collect_schema()
    if "ead_after_collateral" not in schema.names():
        return exposures

    is_sa = pl.col("approach") == ApproachType.SA.value
    # Production always carries the netting column (``_initialize_ead``); a
    # direct caller's thinner frame gets a typed null, never a fabricated zero.
    netting = "on_bs_netting_adjusted_value"
    exposures = ensure_columns(
        exposures, {netting: ColumnSpec(pl.Float64, required=False)}, present=schema.names()
    )
    if pack.feature(_NETTING_SETS_EXPOSURE_VALUE):
        # A frame that never valued netting has no netting part to keep.
        kept_netting = pl.col(netting)
        netting_part = pl.coalesce(netting, pl.lit(0.0))
        sa_ead = (pl.col("ead_gross") - netting_part).clip(lower_bound=0.0)
    else:
        kept_netting = netting_part = pl.lit(0.0)
        sa_ead = pl.col("ead_gross")

    exposures = exposures.with_columns(
        pl.when(is_sa).then(kept_netting).otherwise(pl.col(netting)).alias(netting),
        pl.when(is_sa)
        .then(sa_ead)
        .otherwise(pl.col("ead_after_collateral"))
        .alias("ead_after_collateral"),
        # collateral_adjusted_value for SA keeps only the netting part kept above
        pl.when(is_sa)
        .then(netting_part)
        .otherwise(
            pl.col("collateral_adjusted_value")
            if "collateral_adjusted_value" in schema.names()
            else pl.lit(0.0)
        )
        .alias("collateral_adjusted_value"),
    )
    if "fcsm_collateral_value" not in schema.names():
        return exposures
    return exposures.with_columns(
        pl.when(is_sa)
        .then(pl.min_horizontal("fcsm_collateral_value", "ead_after_collateral"))
        .otherwise(pl.col("fcsm_collateral_value"))
        .alias("fcsm_collateral_value"),
    )


def _add_default_fcsm_columns(exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Add default (zero) FCSM columns when no collateral is available."""
    return exposures.with_columns(
        pl.lit(0.0).alias("fcsm_collateral_value"),
        pl.lit(0.0).alias("fcsm_collateral_rw"),
    )


@dataclass(frozen=True)
class _SchemaFlags:
    """Bundle of resolved exposure-schema feature flags used to pick join shape.

    Captures which optional columns are present on the exposure frame plus
    the resolved name of the SFT flag — ``exposure_is_sft`` if the CRM
    processor has already normalised, otherwise the raw ``is_sft`` if present,
    otherwise ``None`` so a literal False is substituted. (The exposure maturity
    the Art. 239(1) gate reads is not optional: ``compute_fcsm_columns`` derives
    it on every frame from ``maturity_date``.)
    """

    sft_col: str | None
    has_cmp_col: bool
    has_currency: bool
    has_facility: bool
    has_counterparty: bool


def _resolve_sft_column(schema_names: list[str]) -> str | None:
    """Pick the SFT flag column name (or None if neither is present)."""
    if "exposure_is_sft" in schema_names:
        return "exposure_is_sft"
    if "is_sft" in schema_names:
        return "is_sft"
    return None


@cites("CRR Art. 197")
@cites("CRR Art. 207")
def _prepare_eligible_collateral(
    collateral: pl.LazyFrame, is_b31: bool, equity_rw: float
) -> pl.LazyFrame:
    """Filter to eligible FC, normalise zero-haircut flag, derive per-item RW.

    Art. 197 is headed "Eligibility of collateral under ALL approaches and
    methods", and Art. 222(2) recognises only "the market value of eligible
    collateral". The firm's Art. 207 attestation (``art207_attested_expr``: the
    ``is_eligible_financial_collateral`` predicate the Comprehensive and
    Foundation Collateral Methods read too) is therefore necessary but not on
    its own sufficient here. It is ANDed with the Art. 197 TYPE predicate
    (``sa_fccm_type_eligible_expr``: a flagged property, receivable,
    other-physical, life-insurance or unrecognised row is not financial
    collateral, review CL-01) and with the shared Art. 197 instrument gate
    (``engine/crm/eligibility.py``) — the same predicates the Comprehensive
    Method applies — so the two methods cannot recognise different collateral.

    The equity limb is the one legitimate divergence: Art. 198(1)(a)'s extension
    to non-main-index listed equity is expressly confined to a firm using the
    Comprehensive Method, so the Simple Method reads Art. 197(1)(f) alone
    (main-index membership required).

    The gate is applied to the FCSM input frame only — the shared
    ``is_eligible_financial_collateral`` column is left untouched, because the
    Comprehensive path (which still runs for IRB LGD) reads it as its own
    eligibility signal and, on frames without ``is_main_index``, as the
    equity-haircut main-index proxy.
    """
    eligible_schema_names = collateral.collect_schema().names()
    art_197_ineligible = financial_collateral_ineligible_expr(
        eligible_schema_names, method=CRMCollateralMethod.SIMPLE
    )
    eligible = collateral.filter(
        art207_attested_expr(eligible_schema_names)
        & sa_fccm_type_eligible_expr()
        & art_197_ineligible.not_()
    )

    if "qualifies_for_zero_haircut" not in eligible_schema_names:
        eligible = eligible.with_columns(
            pl.lit(False).alias("qualifies_for_zero_haircut"),
        )
    else:
        eligible = eligible.with_columns(
            pl.col("qualifies_for_zero_haircut").fill_null(False),
        )

    return eligible.with_columns(
        _derive_collateral_rw_expr(is_b31, equity_rw=equity_rw).alias("_fcsm_item_rw")
    )


@cites("PS1/26 Art. 219")
@cites("PS1/26 Art. 222")
def _without_sa_netting_rows(
    collateral: pl.LazyFrame,
    exposures: pl.LazyFrame,
    exp_ref_col: str,
    exposure_columns: Collection[str],
) -> pl.LazyFrame:
    """Drop the synthetic netting rows that secure an SA exposure (PS1/26 Art. 222(3A)).

    PS1/26 Art. 222(3A)(a)(i): for an on-balance-sheet exposure "where Article
    219 applies, use the exposure value calculated in accordance with that
    Article", and Appendix 1 Part Two settles on-balance-sheet netting by Art.
    219 before it asks whether the Simple Method is elected. So the netted
    deposit of an SA exposure reduces that exposure's value and is not
    Simple-Method collateral too. A netting row is the one whose reference is
    ``on_bs_netting_reference_expr`` of the loan it secures — the shape
    ``generate_netting_collateral`` gives it (``flag_netting_rows`` recognises
    the same shape). Rows securing a non-SA exposure stay: the output-floor
    SA-equivalent of an IRB row weights an exposure value that is not netted
    (P2.27). A collateral frame without ``collateral_reference`` holds no
    netting row; a null approach is not SA.
    """
    sa_netting_rows = (
        ensure_columns(
            exposures, {"approach": ColumnSpec(pl.String, required=False)}, present=exposure_columns
        )
        .filter(pl.col("approach") == ApproachType.SA.value)
        .select(
            on_bs_netting_reference_expr(exp_ref_col).alias("collateral_reference"),
            pl.col(exp_ref_col).alias("beneficiary_reference"),
        )
    )
    collateral = ensure_columns(
        collateral, {"collateral_reference": ColumnSpec(pl.String, required=False)}
    )
    return collateral.join(
        sa_netting_rows, on=["collateral_reference", "beneficiary_reference"], how="anti"
    )


def _is_netting_row_expr() -> pl.Expr:
    """True on a synthetic netting row: reference ``on_bs_netting_reference_expr`` of its loan.

    The shape ``flag_netting_rows`` recognises, made definite where the reference
    is null (a row without one is never a netting row) so that negating it
    cannot turn a gate decision null and fail it open.
    """
    reference = pl.col("collateral_reference")
    return reference.is_not_null() & (
        reference == on_bs_netting_reference_expr("beneficiary_reference")
    )


def _currency_expr(present: bool, alias: str) -> pl.Expr:
    """Exposure denomination for the given level, defaulting to GBP if absent.

    Reads ``_FCSM_EXP_DENOMINATION`` (the pre-FX-conversion currency), not the
    reporting-currency ``currency`` the FX converter leaves on every row.
    """
    return pl.col(_FCSM_EXP_DENOMINATION).alias(alias) if present else pl.lit("GBP").alias(alias)


def _denomination_expr(schema_names: Collection[str]) -> pl.Expr:
    """A row's own currency: ``original_currency`` (pre-FX-conversion), else ``currency``.

    ``FXConverter`` overwrites ``currency`` with the reporting currency on the
    exposure and the collateral alike, so comparing ``currency`` makes every pair
    "same currency". The fallback is per row: frames can be concatenated, so a
    row may lack the audit value while the column exists.
    """
    if "original_currency" in schema_names:
        return pl.coalesce("original_currency", "currency")
    return pl.col("currency")


@cites("CRR Art. 238")
@cites("CRR Art. 239")
@cites("PS1/26 Art. 238")
@cites("PS1/26 Art. 239")
def _exposure_residual_years_expr(reporting_date: date, cap_years: float | None) -> pl.Expr:
    """The exposure's residual maturity in years for the Art. 239(1) gate.

    Years from the reporting date to the exposure's ``maturity_date`` on the
    /365.25 day count the Comprehensive Method's maturity-mismatch step uses for
    both sides (``haircuts.residual_years_expr``), so a pledge and a loan sharing
    one maturity date compare equal - to within the one ulp Polars' division can
    leave between two frames, which ``_apply_maturity_eligibility_gate``
    tolerates. Before P1.462 the gate read an exposure
    ``residual_maturity_years`` that no frame reaching the CRM stage carries (it
    first appears on the SA branch edge, after CRM), so it never fired.

    The two regimes compare with a different exposure maturity (``cap_years``,
    from the pack Feature ``fcsm_maturity_gate_caps_underlying_maturity`` and the
    common scalar ``crm_underlying_maturity_cap_years``):

    - CRR (``cap_years`` 5): Art. 238(1) "Subject to a maximum of five years, the
      effective maturity of the underlying shall be the longest possible
      remaining time before the obligor is scheduled to fulfil its obligations"
      is not scoped to any method, so the Art. 239(1) Simple-Method gate reads
      the capped maturity: a 6y pledge qualifies against an 8y loan. A loan with
      NO maturity date has no scheduled end, so its longest possible remaining
      time is unbounded and the cap takes it at five years. That is the text;
      no owner policy is involved.
    - Basel 3.1 (``cap_years`` None): PS1/26 Art. 238(1) binds only "An
      institution using any of the methods set out in paragraph 1A", and Art.
      238(1A) and 237 A1 leave the Simple Method out, so PS1/26 Art. 239(1)
      compares the plain maturities, uncapped: a pledge must outlive the loan.
      For a loan with NO maturity date PS1/26 gives the Simple Method no
      maturity to compare with. It is taken as outliving every dated pledge
      (+infinity), so only a pledge that states no maturity either still
      qualifies. That is an owner-policy reading (P1.462 plan note), NOT the
      text and NOT one-directional: it raises RWA where the rejected pledge is
      weighted below the obligor (a 7y CQS 1 sovereign bond of 4,000 on a 100%
      obligor's 6,000: 2,800 -> 6,000) and LOWERS it where the pledge is weighted
      above the obligor, as every rejection of such a pledge does (cash 4,000 + a
      6y CQS 3 bond 500 on a 20% obligor: 675 -> 400). Through the pool MAX
      (``_build_facility_lookup`` / ``_build_counterparty_lookup``) one undated
      member disqualifies a dated pool pledge for every member of the pool. The
      reading reaches ordinary pledges only: a Basel 3.1 netted deposit is never
      gated (``_apply_maturity_eligibility_gate``), so it cannot strip a term
      deposit's relief from an undated loan while an on-demand one keeps it.
    """
    residual = (
        pl.when(pl.col("maturity_date").is_null())
        .then(pl.lit(math.inf))
        .otherwise(residual_years_expr("maturity_date", reporting_date))
    )
    if cap_years is None:
        return residual
    return residual.clip(upper_bound=cap_years)


def _sft_expr(sft_col: str | None, alias: str, *, aggregated: bool) -> pl.Expr:
    """SFT flag column, taking .max() across the group when aggregated."""
    if sft_col is None:
        return pl.lit(False).alias(alias)
    base = pl.col(sft_col).fill_null(False)
    if aggregated:
        base = base.max()
    return base.alias(alias)


def _cmp_expr(has_cmp_col: bool, alias: str, *, aggregated: bool) -> pl.Expr:
    """Core-market-participant flag column, taking .max() when aggregated."""
    if not has_cmp_col:
        return pl.lit(False).alias(alias)
    base = pl.col("cp_is_core_market_participant").fill_null(False)
    if aggregated:
        base = base.max()
    return base.alias(alias)


def _build_exposure_lookup(
    exposures: pl.LazyFrame, exp_ref_col: str, ead_col: str, sf: _SchemaFlags
) -> pl.LazyFrame:
    """Direct-level lookup carrying currency, EAD, maturity, SFT and CMP flags."""
    return exposures.select(
        pl.col(exp_ref_col).alias("_exp_ref"),
        _currency_expr(sf.has_currency, "_exp_currency"),
        pl.col(ead_col).alias("_exp_ead"),
        pl.col(_FCSM_EXP_RESIDUAL).alias("_exp_residual_maturity_years"),
        _sft_expr(sf.sft_col, "_exp_is_sft", aggregated=False),
        _cmp_expr(sf.has_cmp_col, "_exp_cp_is_cmp", aggregated=False),
    ).unique(subset=["_exp_ref"])


def _build_facility_lookup(
    exposures: pl.LazyFrame, facility_col: str, ead_col: str, sf: _SchemaFlags
) -> pl.LazyFrame:
    """Facility-level aggregate lookup (MAX maturity, ANY SFT, ANY CMP)."""
    fac_aggs = [
        pl.col(_FCSM_EXP_DENOMINATION).first().alias("_fac_currency")
        if sf.has_currency
        else pl.lit("GBP").alias("_fac_currency"),
        pl.col(ead_col).sum().alias("_fac_total_ead"),
        pl.col(_FCSM_EXP_RESIDUAL).max().alias("_fac_residual_maturity_years"),
        _sft_expr(sf.sft_col, "_fac_is_sft", aggregated=True),
        _cmp_expr(sf.has_cmp_col, "_fac_cp_is_cmp", aggregated=True),
    ]
    return exposures.group_by(facility_col).agg(fac_aggs)


def _build_counterparty_lookup(
    exposures: pl.LazyFrame, cp_col: str, ead_col: str, sf: _SchemaFlags
) -> pl.LazyFrame:
    """Counterparty-level aggregate lookup (MAX maturity, ANY SFT, ANY CMP)."""
    cp_aggs = [
        pl.col(_FCSM_EXP_DENOMINATION).first().alias("_cp_currency")
        if sf.has_currency
        else pl.lit("GBP").alias("_cp_currency"),
        pl.col(ead_col).sum().alias("_cp_total_ead"),
        pl.col(_FCSM_EXP_RESIDUAL).max().alias("_cp_residual_maturity_years"),
        _sft_expr(sf.sft_col, "_cp_is_sft", aggregated=True),
        _cmp_expr(sf.has_cmp_col, "_cp_cp_is_cmp", aggregated=True),
    ]
    return exposures.group_by(cp_col).agg(cp_aggs)


def _default_facility_columns() -> list[pl.Expr]:
    """Null-filled facility-level columns when no facility column exists."""
    return [
        pl.lit(None).cast(pl.Utf8).alias("_fac_currency"),
        pl.lit(None).cast(pl.Float64).alias("_fac_total_ead"),
        pl.lit(None).cast(pl.Float64).alias("_fac_residual_maturity_years"),
        pl.lit(None).cast(pl.Boolean).alias("_fac_is_sft"),
        pl.lit(None).cast(pl.Boolean).alias("_fac_cp_is_cmp"),
    ]


def _default_counterparty_columns() -> list[pl.Expr]:
    """Null-filled counterparty-level columns when no CP column exists."""
    return [
        pl.lit(None).cast(pl.Utf8).alias("_cp_currency"),
        pl.lit(None).cast(pl.Float64).alias("_cp_total_ead"),
        pl.lit(None).cast(pl.Float64).alias("_cp_residual_maturity_years"),
        pl.lit(None).cast(pl.Boolean).alias("_cp_is_sft"),
        pl.lit(None).cast(pl.Boolean).alias("_cp_cp_is_cmp"),
    ]


def _join_exposure_levels(
    eligible: pl.LazyFrame,
    exposures: pl.LazyFrame,
    exp_ref_col: str,
    facility_col: str,
    cp_col: str,
    ead_col: str,
    sf: _SchemaFlags,
) -> pl.LazyFrame:
    """Join collateral to direct, facility and counterparty exposure data.

    Each level contributes its own currency / EAD / maturity / SFT / CMP
    columns; downstream code coalesces them in `_resolve_exposure_levels`.
    """
    exp_lookup = _build_exposure_lookup(exposures, exp_ref_col, ead_col, sf)
    coll_with_exp = eligible.join(
        exp_lookup, left_on="beneficiary_reference", right_on="_exp_ref", how="left"
    )

    if sf.has_facility:
        fac_lookup = _build_facility_lookup(exposures, facility_col, ead_col, sf)
        coll_with_exp = coll_with_exp.join(
            fac_lookup,
            left_on="beneficiary_reference",
            right_on=facility_col,
            how="left",
            suffix="_fac",
        )
    else:
        coll_with_exp = coll_with_exp.with_columns(_default_facility_columns())

    if sf.has_counterparty:
        cp_lookup = _build_counterparty_lookup(exposures, cp_col, ead_col, sf)
        coll_with_exp = coll_with_exp.join(
            cp_lookup,
            left_on="beneficiary_reference",
            right_on=cp_col,
            how="left",
            suffix="_cp",
        )
    else:
        coll_with_exp = coll_with_exp.with_columns(_default_counterparty_columns())

    return coll_with_exp


def _resolve_exposure_levels(coll_with_exp: pl.LazyFrame) -> pl.LazyFrame:
    """Coalesce direct/facility/counterparty columns into resolved aliases.

    Resolves Art. 222(4) gating flags through the same direct -> facility ->
    counterparty hierarchy and folds the collateral-frame
    ``qualifies_for_zero_haircut`` into a hidden alias so the secured-floor
    expression has a single set of column names to reason about.
    """
    return coll_with_exp.with_columns(
        pl.coalesce("_exp_currency", "_fac_currency", "_cp_currency").alias(
            "_resolved_exp_currency"
        ),
        pl.coalesce(
            "_exp_residual_maturity_years",
            "_fac_residual_maturity_years",
            "_cp_residual_maturity_years",
        ).alias("_resolved_exp_residual_maturity_years"),
        pl.coalesce("_exp_is_sft", "_fac_is_sft", "_cp_is_sft")
        .fill_null(False)
        .alias("_fcsm_exposure_is_sft"),
        pl.coalesce("_exp_cp_is_cmp", "_fac_cp_is_cmp", "_cp_cp_is_cmp")
        .fill_null(False)
        .alias("_fcsm_cp_is_cmp"),
        pl.col("qualifies_for_zero_haircut")
        .fill_null(False)
        .alias("_fcsm_qualifies_for_zero_haircut"),
    )


def _apply_currency_and_sovereign_discount(
    coll_with_exp: pl.LazyFrame, floors: _FcsmFloors
) -> pl.LazyFrame:
    """Set _fcsm_same_currency and apply the Art. 222(6)(b) 20% discount.

    The discount is waived when the collateral satisfies the Art. 227(2)
    zero-haircut criteria (PRA PS1/26 Art. 222(4) SFT carve-out is a flat
    RW substitution, not a value haircut — so the 20% market-value discount
    must not be applied on top of it).
    """
    coll_schema_names = coll_with_exp.collect_schema().names()
    # Art. 222(6): "where the exposure and the collateral are denominated in the
    # same currency" — the DENOMINATIONS, pre-FX-conversion, on both sides (the
    # exposure side via ``_FCSM_EXP_DENOMINATION``). An unknown collateral
    # currency matches nothing, so the carve-out does not apply.
    coll_currency = (
        _denomination_expr(coll_schema_names).fill_null("").str.to_uppercase()
        if "currency" in coll_schema_names
        else pl.lit("")
    )
    coll_with_exp = coll_with_exp.with_columns(
        (coll_currency == pl.col("_resolved_exp_currency").fill_null("").str.to_uppercase()).alias(
            "_fcsm_same_currency"
        ),
    )

    is_sovereign_bond = (
        pl.col("issuer_type")
        .fill_null("")
        .str.to_lowercase()
        .is_in(["sovereign", "central_government", "central_bank"])
        & (pl.col("_fcsm_item_rw").abs() < 1e-10)
        & ~pl.col("collateral_type").str.to_lowercase().is_in(["cash", "deposit", "gold"])
    )
    apply_sovereign_discount = (
        is_sovereign_bond
        & pl.col("_fcsm_same_currency")
        & ~pl.col("_fcsm_qualifies_for_zero_haircut")
    )
    return coll_with_exp.with_columns(
        pl.when(apply_sovereign_discount)
        .then(pl.col("market_value") * (1.0 - floors.sovereign_bond_discount))
        .otherwise(pl.col("market_value"))
        .alias("_fcsm_effective_value"),
    )


@cites("CRR Art. 239")
@cites("PS1/26 Art. 219")
@cites("PS1/26 Art. 239")
def _apply_maturity_eligibility_gate(
    coll_with_exp: pl.LazyFrame, *, netting_outside_gate: bool
) -> pl.LazyFrame:
    """Zero-suppress collateral whose residual maturity is < exposure's.

    CRR Art. 239(1): "where there is a mismatch between the maturity of the
    exposure and the maturity of the protection, the collateral does not qualify
    as eligible funded credit protection"; PS1/26 Art. 239(1) likewise ("shall
    not use the collateral as eligible funded credit protection"), with Art.
    237(1)'s mismatch: "the residual maturity of the credit protection is less
    than that of the protected exposure". The gate is binary — the Art. 239(2)
    (t-0.25)/(T-0.25) partial adjustment is not a Simple-Method mechanism.

    ``netting_outside_gate`` (pack Feature
    ``on_bs_netting_sets_exposure_value_under_fcsm``, Basel 3.1): the synthetic
    netting rows still in the pool are not gated. ``compute_fcsm_columns`` has
    already taken an SA row's netting out; what remains secures an IRB row, kept
    only as the output floor's stand-in for the Art. 219 reduction the floor does
    not yet apply to an IRB exposure value (P2.27). PS1/26 never puts netting
    through Art. 239(1): Art. 222(3A)(a)(i) makes it an Art. 219 exposure value,
    and Art. 219(3) reflects a netting maturity mismatch "in accordance with
    paragraph 2 of Article 239" - a scaling whose T is capped at five years
    (Art. 239(2), Art. 238(1A)(a)), never the uncapped binary comparison. Gating
    the stand-in inverted the relief: a dated deposit on an undated loan (T =
    +infinity) lost it all while an on-demand one (null t) kept it (S-TREA 6,000
    against 2,000 on a 6,000 F-IRB loan netted against 4,000). Left ungated, an
    IRB row's netted deposit keeps the full 0% relief it had before P1.462 - so
    IRB S-TREA does not rise for it (the P1.462 sign-off condition) - and the
    stand-in stays short of Art. 219 wherever the deposit matures first or is on
    demand (6y loan, 2y deposit: 2,000 against Art. 219's 4,525.16), as it was
    before P1.462 (P2.27). For a deposit in another currency it errs the other
    way: the netting row keeps the Art. 222(3) 20% floor (6,000 loan, 4,000 EUR
    deposit: S-TREA 2,800) where Art. 219 with the Art. 219(2) 8% FX haircut gives
    2,320 - so P2.27 moves S-TREA in either direction. Under CRR (disabled) Art. 219 makes the
    netted deposit "cash collateral", and the gate reaches it like any other.

    Reads the pledge's ``residual_maturity_years`` (a supplied residual, else
    derived from its ``maturity_date`` in ``compute_fcsm_columns``) and the
    exposure's resolved residual (``_exposure_residual_years_expr``: from
    ``maturity_date``; under CRR capped at five years, an undated loan at the
    cap; under Basel 3.1 uncapped, an undated loan +infinity). A pledge that states no
    maturity at all has no date at which the protection terminates and is not
    mismatched; neither is one whose beneficiary matched no exposure.

    Equal maturities are no mismatch ("less than"), and the comparison allows
    1e-9 years (about 0.03 seconds, far below the one-day resolution of a date)
    for float dust. Both sides are days / 365.25, but Polars divides a column by
    a scalar either exactly or as a multiply by its reciprocal depending on the
    frame, so one date can land one ulp apart on the loan frame and the
    collateral frame: 2,192 days gave 6.0013689253935665 on a one-row loan
    frame and 6.001368925393566 on a two-row collateral frame, and an exact
    ``<`` removed a pledge maturing on the loan's own date (P1.462).
    """
    coll_residual = pl.col("residual_maturity_years")
    exp_residual = pl.col("_resolved_exp_residual_maturity_years")
    is_maturity_ineligible = (
        coll_residual.is_not_null()
        & exp_residual.is_not_null()
        & ((exp_residual - coll_residual) > 1e-9)
    )
    if netting_outside_gate:
        coll_with_exp = ensure_columns(
            coll_with_exp, {"collateral_reference": ColumnSpec(pl.String, required=False)}
        )
        is_maturity_ineligible = is_maturity_ineligible & _is_netting_row_expr().not_()
    return coll_with_exp.with_columns(
        pl.when(is_maturity_ineligible)
        .then(pl.lit(0.0))
        .otherwise(pl.col("_fcsm_effective_value"))
        .alias("_fcsm_effective_value"),
        pl.when(is_maturity_ineligible)
        .then(pl.lit(0.0))
        .otherwise(pl.col("_fcsm_effective_rw"))
        .alias("_fcsm_effective_rw"),
    )


def _aggregate_per_beneficiary(coll_with_exp: pl.LazyFrame) -> pl.LazyFrame:
    """Sum collateral value and value-weighted RW per beneficiary_reference."""
    return (
        coll_with_exp.group_by("beneficiary_reference")
        .agg(
            pl.col("_fcsm_effective_value").sum().alias("_fcsm_total_value"),
            (pl.col("_fcsm_effective_value") * pl.col("_fcsm_effective_rw"))
            .sum()
            .alias("_fcsm_weighted_rw_sum"),
        )
        .with_columns(
            pl.when(pl.col("_fcsm_total_value") > 0)
            .then(pl.col("_fcsm_weighted_rw_sum") / pl.col("_fcsm_total_value"))
            .otherwise(0.0)
            .alias("_fcsm_avg_rw"),
        )
    )


def _join_aggregates_back(
    exposures: pl.LazyFrame,
    agg: pl.LazyFrame,
    exp_ref_col: str,
    facility_col: str,
    cp_col: str,
    ead_col: str,
    sf: _SchemaFlags,
) -> pl.LazyFrame:
    """Join direct/facility/counterparty aggregates back to exposures.

    Computes the pro-rata share for facility- and counterparty-level
    collateral on ``ead_col`` (the CCR-excluding pooling basis), then combines
    the three levels into a single raw value and coalesced RW for the
    downstream EAD cap. A direct pledge counts only on a pool member (0 on a
    counterparty-credit-risk row).
    """
    result = exposures.join(
        agg.select(
            pl.col("beneficiary_reference").alias("_agg_ref"),
            pl.col("_fcsm_total_value").alias("_fcsm_val_d"),
            pl.col("_fcsm_avg_rw").alias("_fcsm_rw_d"),
        ),
        left_on=exp_ref_col,
        right_on="_agg_ref",
        how="left",
    )

    result = _join_facility_aggregate(result, exposures, agg, facility_col, ead_col, sf)
    result = _join_counterparty_aggregate(result, exposures, agg, cp_col, ead_col, sf)

    return result.with_columns(
        (
            pl.col("_fcsm_val_d").fill_null(0.0) * pl.col(_FCSM_POOL_MEMBER)
            + pl.col("_fcsm_val_f").fill_null(0.0) * pl.col("_fcsm_fac_share")
            + pl.col("_fcsm_val_c").fill_null(0.0) * pl.col("_fcsm_cp_share")
        ).alias("_fcsm_raw_value"),
        # Weighted-average RW: use the RW from the highest-value level
        pl.coalesce("_fcsm_rw_d", "_fcsm_rw_f", "_fcsm_rw_c").fill_null(0.0).alias("_fcsm_raw_rw"),
    )


def _join_facility_aggregate(
    result: pl.LazyFrame,
    exposures: pl.LazyFrame,
    agg: pl.LazyFrame,
    facility_col: str,
    ead_col: str,
    sf: _SchemaFlags,
) -> pl.LazyFrame:
    """Join the facility-level aggregate with pro-rata share, or default to 0."""
    if not sf.has_facility:
        return result.with_columns(
            pl.lit(None).cast(pl.Float64).alias("_fcsm_val_f"),
            pl.lit(None).cast(pl.Float64).alias("_fcsm_rw_f"),
            pl.lit(0.0).alias("_fcsm_fac_share"),
            pl.lit(None).cast(pl.Float64).alias("_fac_ead_total"),
        )

    fac_ead = exposures.group_by(facility_col).agg(
        pl.col(ead_col).sum().alias("_fac_ead_total"),
    )
    return (
        result.join(
            agg.select(
                pl.col("beneficiary_reference").alias("_agg_ref_f"),
                pl.col("_fcsm_total_value").alias("_fcsm_val_f"),
                pl.col("_fcsm_avg_rw").alias("_fcsm_rw_f"),
            ),
            left_on=facility_col,
            right_on="_agg_ref_f",
            how="left",
        )
        .join(fac_ead, on=facility_col, how="left")
        .with_columns(
            pl.when(pl.col("_fac_ead_total") > 0)
            .then(pl.col(ead_col) / pl.col("_fac_ead_total"))
            .otherwise(0.0)
            .alias("_fcsm_fac_share"),
        )
    )


def _join_counterparty_aggregate(
    result: pl.LazyFrame,
    exposures: pl.LazyFrame,
    agg: pl.LazyFrame,
    cp_col: str,
    ead_col: str,
    sf: _SchemaFlags,
) -> pl.LazyFrame:
    """Join the counterparty-level aggregate with pro-rata share, or default."""
    if not sf.has_counterparty:
        return result.with_columns(
            pl.lit(None).cast(pl.Float64).alias("_fcsm_val_c"),
            pl.lit(None).cast(pl.Float64).alias("_fcsm_rw_c"),
            pl.lit(0.0).alias("_fcsm_cp_share"),
            pl.lit(None).cast(pl.Float64).alias("_cp_ead_total"),
        )

    cp_ead = exposures.group_by(cp_col).agg(
        pl.col(ead_col).sum().alias("_cp_ead_total"),
    )
    return (
        result.join(
            agg.select(
                pl.col("beneficiary_reference").alias("_agg_ref_c"),
                pl.col("_fcsm_total_value").alias("_fcsm_val_c"),
                pl.col("_fcsm_avg_rw").alias("_fcsm_rw_c"),
            ),
            left_on=cp_col,
            right_on="_agg_ref_c",
            how="left",
        )
        .join(cp_ead, on=cp_col, how="left")
        .with_columns(
            pl.when(pl.col("_cp_ead_total") > 0)
            .then(pl.col(ead_col) / pl.col("_cp_ead_total"))
            .otherwise(0.0)
            .alias("_fcsm_cp_share"),
        )
    )


def _finalise_fcsm_columns(result: pl.LazyFrame, ead_col: str) -> pl.LazyFrame:
    """Cap collateral value at EAD and rename internal RW column to public."""
    ead_expr = pl.col(ead_col).fill_null(0.0)
    return result.with_columns(
        pl.min_horizontal("_fcsm_raw_value", ead_expr)
        .clip(lower_bound=0.0)
        .alias("fcsm_collateral_value"),
        pl.col("_fcsm_raw_rw").alias("fcsm_collateral_rw"),
    )
