"""
SA-equivalent exposure value of IRB and slotting rows (Basel 3.1 output floor).

Pipeline position:
    CCF -> init EAD -> add_sa_equivalent_basis -> collateral -> guarantees
        -> finalise EAD -> finalise_sa_equivalent -> crm_exit
    (read by ``engine/sa/calculator.py::calculate_unified`` for ``sa_rwa``, and by
    OF 08.01 col 0275)

Key responsibilities:
- PS1/26 Art. 92(3A)(b)(ii): S-TREA is calculated "as if permission to use ... the
  IRB Approach ... has not been granted", so the S-TREA leg of a foundation IRB,
  advanced IRB or slotting row is priced on the Standardised Approach exposure
  value, not on its own IRB ``ead_final``.
- Art. 111(1)(a)/(b): that value is the drawn amount and interest net of specific
  credit risk adjustments (the SA drawn-first split, ``sa_drawn_first_split``) plus
  the nominal net of specific credit risk adjustments times the row's Table A1
  factor (``ccf_sa``). The IRB value differs on both: Art. 166A(2) measures
  on-balance-sheet items gross, and Art. 166D(1)(a)/(3)/(4) give A-IRB revolving
  commitments an own conversion factor or own EAD (Art. 166A(5) fixes a revolving
  purchased-receivables commitment at 40% on the IRB carrier only).
- Art. 108(1) / 111(3) / 191A: SA funded credit protection is recognised in that
  value only where the firm elects it (``OutputFloorConfig.recognise_sa_funded_crm``)
  and then by the firm's own SA method: the Comprehensive Method's E* here (its
  SA-eligible collateral, on-balance-sheet netting included, is
  ``SA_EQUIVALENT_COLLATERAL``); the Simple Method and the Art. 232 mappings
  substitute risk weights instead, in ``engine/sa/rw_adjustments.py``. Loan-book
  rows only: a counterparty-credit-risk row keeps its CCR-Part exposure value.
- Art. 127(1): the defaulted weight of such a row's S-TREA leg tests its specific
  credit risk adjustments against "the outstanding amount of the item or
  facility" on the same SA basis — the ITEM's pre-CRM Art. 111 value with the SA
  split of those adjustments added back (``sa_equivalent_outstanding``), which is
  what ``ead_gross + provision_deducted`` is on an SA row no guarantee splits —
  never the IRB EAD, whose own conversion factor and gross nominal would buy a
  different weight, and never the post-CRM ``ead_sa_equivalent`` or one leg of a
  split item (Art. 127(1) weighs "the part ... which is not secured" by the
  item's amount, not the part's).
- ``ead_final`` — and so U-TREA — is never touched.

The value is ``ead_sa_equivalent``: set on every non-SA-branch row and NULL on an
SA-branch row (standardised / equity), whose SA exposure value is its own
``ead_final``. ``sa_equivalent_outstanding`` is set on the same loan-book rows and
also retained for a guaranteed SA item. Unsplit SA and counterparty-credit-risk
rows reconstruct their own Art. 127(1) denominator. Neither is minted where the ``output_floor`` pack Feature
is off (CRR Art. 92(3) has no S-TREA).

References:
- PRA PS1/26 Art. 92(3A)(b)(ii) (ps126app1.pdf p.15)
- PRA PS1/26 Art. 111(1), 111(3), Table A1 (pp.29-32)
- PRA PS1/26 Art. 166A(2), 166A(5), 166C(1), 166D (pp.117-120)
- PRA PS1/26 Art. 108(1), 191A(1)-(2), 223(4)-(5), 228(1)
- PRA PS1/26 Art. 127(1) (p.59): the defaulted weight's coverage denominator
- PRA PS1/26 Annex II, OF 08.01 col 0275 (p.112)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
import polars.selectors as cs
from watchfire import cites

from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.domain.enums import ApproachType, CRMCollateralMethod
from rwa_calc.engine.branch_split import is_sa_branch_approach
from rwa_calc.engine.ccf import SA_CCF_COLUMN
from rwa_calc.engine.crm.expressions import ccr_engine_row_expr, lgd_star_exposure_basis_expr
from rwa_calc.engine.crm.provisions import sa_drawn_first_split
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from collections.abc import Collection

    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)

#: The Art. 111 SA exposure value of a non-SA-branch row (null on an SA-branch row).
SA_EQUIVALENT_EAD = "ead_sa_equivalent"

#: The Art. 127(1) "outstanding amount of the item or facility" of a non-SA-branch
#: loan-book row on the S-TREA basis: its pre-CRM Art. 111 value plus the SA split
#: of its specific credit risk adjustments. Taken BEFORE collateral and the
#: guarantee split and not divided by the split, so — like the
#: ``specific_provision_before_guarantee`` it is compared with — it is the whole item's on
#: every guarantee leg. Null on an unsplit SA-branch
#: or counterparty-credit-risk row, whose own ``ead_gross + provision_deducted`` the
#: Art. 127 weight reads (``engine/sa/defaulted_rw.py``).
SA_EQUIVALENT_OUTSTANDING = "sa_equivalent_outstanding"

#: Pre-CRM stocks, split with the row by a guarantee split
#: (``engine/crm/guarantees.py::_stock_split_cols``) and stripped by the CRM seal:
#: the Art. 223(4) CCF-100% basis, and the Art. 111(1) exposure value before CRM.
SA_EQUIVALENT_FOR_CRM = "_sa_equivalent_ead_for_crm"
SA_EQUIVALENT_PRE_CRM = "_sa_equivalent_ead_pre_crm"

#: The SA-FCCM-eligible collateral value the S-TREA E* deducts, a stock split and
#: stripped likewise. ``engine/crm/collateral.py`` writes it: the row's own
#: ``collateral_adjusted_value`` plus its share of the unflagged collateral the
#: A-IRB pool gate leaves on no row (pledged at a facility or counterparty whose
#: every member is an A-IRB row whose modelled LGD stands). 0.0 until then.
SA_EQUIVALENT_COLLATERAL = "_sa_equivalent_collateral_value"


@cites("PS1/26, paragraph 92")
@cites("PS1/26, paragraph 111")
@cites("PS1/26, paragraph 127")
def add_sa_equivalent_basis(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """Add the row's pre-CRM Art. 111(1) exposure value, on every row.

    Runs after the CCF stage and ``_initialize_ead`` (``on_bs_for_ead``,
    ``nominal_after_provision``, ``provision_allocated`` and ``ccf_sa`` are on the
    frame) and before collateral, so the guarantee split divides these stocks with
    the rest of the row (all but ``SA_EQUIVALENT_OUTSTANDING``, which stays the
    whole item's, as the provision it is compared with does):

    - on-balance part = ``max(0, drawn - on_drawn) + max(0, interest)``
    - ``SA_EQUIVALENT_FOR_CRM`` = on-balance part + ``nominal - on_nominal``
      (Art. 223(4): an off-balance-sheet item enters CRM at 100% of nominal)
    - ``SA_EQUIVALENT_PRE_CRM`` = on-balance part + ``(nominal - on_nominal) x ccf_sa``
    - ``SA_EQUIVALENT_OUTSTANDING`` = ``SA_EQUIVALENT_PRE_CRM + on_drawn + on_nominal``
      (Art. 127(1)'s denominator; ``finalise_sa_equivalent`` nulls it where it does
      not apply)

    where ``(on_drawn, on_nominal)`` is the SA drawn-first split of the row's
    specific credit risk adjustments (``provisions.sa_drawn_first_split``). The
    CCF stage's ``on_bs_for_ead`` / ``nominal_after_provision`` already carry that
    split on an SA row (``resolve_provisions`` deducts for SA rows only) and are
    gross on any other row (Art. 166A(2)), so the split is taken off non-SA rows
    here. On an SA row the two stocks therefore equal ``ead_for_crm`` and
    ``ead_pre_crm`` by construction. Reads no column the CCF stage does not
    guarantee, so it resolves no schema.

    No-op where the ``output_floor`` pack Feature is off.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    if not resolved_pack.feature("output_floor"):
        return exposures
    on_drawn, on_nominal = sa_drawn_first_split()
    netted = pl.col("approach") == ApproachType.SA.value
    on_balance = pl.col("on_bs_for_ead") - pl.when(netted).then(0.0).otherwise(on_drawn)
    nominal = pl.col("nominal_after_provision") - pl.when(netted).then(0.0).otherwise(on_nominal)
    pre_crm = on_balance + nominal * pl.col(SA_CCF_COLUMN)
    return exposures.with_columns(
        (on_balance + nominal).alias(SA_EQUIVALENT_FOR_CRM),
        pre_crm.alias(SA_EQUIVALENT_PRE_CRM),
        pl.lit(0.0).alias(SA_EQUIVALENT_COLLATERAL),
        (pre_crm + on_drawn + on_nominal).alias(SA_EQUIVALENT_OUTSTANDING),
    )


@cites("PS1/26, paragraph 92")
@cites("PS1/26, paragraph 108")
@cites("PS1/26, paragraph 191A")
def finalise_sa_equivalent(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
    present: Collection[str] | None = None,
) -> pl.LazyFrame:
    """Write ``ead_sa_equivalent``: the row's SA exposure value after the elected CRM.

    Runs after the guarantee split, on the split stocks. Per row:

    - SA-branch row (standardised / equity): null — its SA exposure value is
      ``ead_final``, which the RE split and the facility-share fan-out keep current.
    - Counterparty-credit-risk row (SA-CCR, FCCM SFT, failed trade, default fund):
      ``ead_final``. Its exposure value comes from the CCR Part under either
      approach (PS1/26 Art. 111(2) / 2A), and loan-table collateral never reaches it.
    - Any other row, where the firm recognises SA funded CRM in S-TREA under the
      Comprehensive Method: the Art. 228(1) / 223(5) E* — ``max(0, E(1 + HE) - C)
      x effective CCF``, with E the Art. 223(4) basis and the effective CCF its
      ratio to the pre-CRM value, exactly as an SA row's ``ead_after_collateral``
      is built. C is ``SA_EQUIVALENT_COLLATERAL``: SA-FCCM-eligible collateral
      only (Art. 197 types; netted deposits are cash, Art. 219), never property,
      receivables or other physical collateral — the row's own
      ``collateral_adjusted_value`` plus its share of the unflagged collateral the
      A-IRB pool gate strands, so a modelled A-IRB row recognises a facility- or
      counterparty-level pledge as the same row would in an SA run.
    - Otherwise (not elected, or the Simple Method, which does not reduce the
      exposure value): the pre-CRM Art. 111(1) value.

    Unsplit SA and counterparty-credit-risk rows reconstruct their own
    Art. 127(1) denominator. A guaranteed loan keeps the original item's basis.

    ``present`` is the frame's column names where the caller already holds them
    (``ensure_columns``); the CRM processor passes the set it resolved after the
    collateral step, which is where ``exposure_volatility_haircut`` is written.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    if not resolved_pack.feature("output_floor"):
        return exposures
    exposures = ensure_columns(
        exposures,
        {
            "exposure_volatility_haircut": ColumnSpec(pl.Float64, required=False),
            "risk_type": ColumnSpec(pl.String, required=False),
        },
        present=present,
    )
    pre_crm = pl.col(SA_EQUIVALENT_PRE_CRM)
    if recognises_comprehensive_e_star(config):
        for_crm = pl.col(SA_EQUIVALENT_FOR_CRM)
        effective_ccf = pl.when(for_crm > 0).then(pre_crm / for_crm).otherwise(pl.lit(1.0))
        e_prime = lgd_star_exposure_basis_expr(basis=SA_EQUIVALENT_FOR_CRM)
        value = (e_prime - pl.col(SA_EQUIVALENT_COLLATERAL)).clip(lower_bound=0.0) * effective_ccf
    else:
        value = pre_crm
    # A guarantee divides the provision deducted from each SA leg. Its coverage
    # test still needs the same whole-item amount as its pre-guarantee numerator.
    has_item_provision = pl.any_horizontal(
        cs.by_name("specific_provision_before_guarantee", require_all=False).is_not_null(),
        pl.lit(False),
    )
    own_basis = (is_sa_branch_approach() & ~has_item_provision) | ccr_engine_row_expr()
    return exposures.with_columns(
        pl.when(is_sa_branch_approach())
        .then(pl.lit(None, dtype=pl.Float64))
        .when(ccr_engine_row_expr())
        .then(pl.col("ead_final"))
        .otherwise(value)
        .alias(SA_EQUIVALENT_EAD),
        pl.when(own_basis)
        .then(pl.lit(None, dtype=pl.Float64))
        .otherwise(pl.col(SA_EQUIVALENT_OUTSTANDING))
        .alias(SA_EQUIVALENT_OUTSTANDING),
    )


@cites("PS1/26, paragraph 108")
@cites("PS1/26, paragraph 191A")
def recognises_sa_funded_crm(config: CalculationConfig) -> bool:
    """The firm's S-TREA SA funded-CRM election — the one switch every route reads.

    PS1/26 Art. 108(1) "may take into account credit risk mitigation", Art. 191A(2)
    "chooses to take into account": recognising SA funded credit protection on an
    IRB / slotting row's S-TREA leg is the firm's election, made once for every
    funded route (``OutputFloorConfig.recognise_sa_funded_crm``). The Comprehensive
    Method's E* (``recognises_comprehensive_e_star``) and the Simple-Method,
    life-insurance and third-party-deposit substitutions
    (``engine/sa/calculator.py``) all read it here. Its default, on, is the owner's
    decision (``contracts/config.py::_DEFAULT_FLOOR_RECOGNISES_SA_FUNDED_CRM``).
    """
    return config.output_floor.recognise_sa_funded_crm


def recognises_comprehensive_e_star(config: CalculationConfig) -> bool:
    """True when S-TREA takes the Comprehensive Method's E* on non-SA rows.

    The firm elects SA funded CRM in S-TREA (``recognises_sa_funded_crm``) AND its
    SA method is the Comprehensive one; under the Simple Method the recognition is
    a risk-weight substitution (``engine/sa/rw_adjustments.py``), not an exposure
    value reduction.
    """
    recognised = (
        recognises_sa_funded_crm(config)
        and config.crm_collateral_method == CRMCollateralMethod.COMPREHENSIVE
    )
    logger.debug("S-TREA Comprehensive Method E* on IRB / slotting rows: %s", recognised)
    return recognised
