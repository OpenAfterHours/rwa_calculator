"""P1.474: the S-TREA leg of an IRB / slotting row is priced on its SA exposure value.

PS1/26 Art. 92(3A): S-TREA is "the sum of points (a) to (f) of paragraph 3 ...
(b) calculated without using any of the following approaches or as if permission
to use the following approaches has not been granted: ... (ii) the IRB Approach".
Under the Standardised Approach the exposure value is Art. 111(1): "(a) an asset
item shall be its accounting value remaining after specific credit risk
adjustments ...; (b) ... an off-balance sheet item listed in Column A of Table A1
shall be the product of: (i) its nominal value after reduction of specific credit
risk adjustments ...; and (ii) the applicable conversion factor". The IRB
exposure value differs on both counts: Art. 166A(2) keeps on-balance-sheet items
"without taking into account any credit risk adjustments made", and an A-IRB
revolving commitment takes an own conversion factor (Art. 166D(1)(a)) floored at
"50% of the conversion factor that would apply ... if the Standardised Approach
was applied" (166D(5)(a)). Before P1.474 the engine priced ``sa_rwa`` on the IRB
``ead_final`` (``engine/sa/calculator.py``), and OF 08.01 col 0275 summed it.

Funded credit risk mitigation is an election, not an obligation: Art. 108(1) "An
institution MAY take into account credit risk mitigation", Art. 111(3) "the
exposure value ... MAY be amended in accordance with the Credit Risk Mitigation
(CRR) Part", Art. 191A(2) "chooses to take into account". The election is
``OutputFloorConfig.recognise_sa_funded_crm``: True (the default, confirmed by
the owner on 2026-11-30) follows the firm's own SA CRM method — the Comprehensive
Method's E* (which carries on-balance-sheet netting, Art. 219) or the Simple
Method's substitution — plus the
Art. 232 risk-weight routes (life insurance on any modelled row; a third-party
deposit on a slotting row only, because ``engine/crm/third_party_deposit.py``
zeroes the deposit value on F-IRB / A-IRB rows upstream), and False prices
S-TREA unmitigated. It reaches loan-book rows only, Art. 111(3)'s scope: a
derivative or SFT row keeps its CCR-Part exposure value in either state (Art.
111(2) / (2A); ``tests/unit/crm/test_sa_equivalent.py``). Before P1.474 it was
half-made: the Simple Method's substitution and the Art. 232 mappings already
reached IRB rows, the Comprehensive Method's E* did not.

The independent oracle is Art. 92(3A)(b)(ii): with the election on, a modelled
row's S-TREA leg equals what the same portfolio gives that row when no IRB
permission exists at all (``test_..._as_if_irb_permission_had_not_
been_granted``) — on every leg here but the two mixed pools' A-IRB rows (M1, M2;
below). Outside this book there is a second
exception, under the Simple Method only: ``simple_method._finalise_fcsm_columns``
caps a modelled row's collateral at its IRB EAD, so where the Art. 111 value is
higher (an own CCF below the SA factor, Art. 166A(5)) collateral between the two
is not recognised and S-TREA is overstated against the SA-only run
(conservative; "Known residuals" in ``docs/specifications/basel31/output-
floor.md``). No leg here holds collateral above its IRB EAD where its Art. 111
value is higher still (C2's cash exceeds its IRB EAD, but its two values are
equal; its E* is floored at 0, Art. 223(5)), so the identity holds on them under
both methods. The in-book exception is a POOL that mixes a modelled A-IRB row with an SA row (leg M1 at facility level,
M2 at counterparty level): the IRB run's gated allocation has already given the
pooled cash to the SA row for its own capital, and S-TREA keeps that allocation
rather than share the cash again (which would count it twice), so the pledge is
recognised once but not split as an SA-only run splits it.
Unflagged cash pledged to a pool with NO such sibling (legs A2 / Q2 / A3) reaches
no row in the IRB run's gated allocation, and S-TREA recognises it as the SA-only
run does. A second in-book exception is the netted leg N1 under the Simple Method
only, and only in its exposure value: since P1.462 an SA row's on-balance-sheet
netting reduces its exposure value (PS1/26 Art. 222(3A)(a)(i), Art. 219), while a
modelled row's netted deposit stays 0%-weighted Simple-Method cash on its Art. 111
value (P1.462's sign-off condition that IRB S-TREA not rise for it). On N1 (same
currency, the deposit not maturing first) the two give the same ``sa_rwa``
(600,000); ``ead_sa_equivalent``, OF 08.01 col 0275, is 1,000,000 against the
SA-only run's 600,000.

An Art. 232 route re-weights the covered part of the exposure value, so it must
take its covered share of the Art. 111 value, not of the IRB EAD: leg L2 (a life
policy on an A-IRB commitment whose own CCF is floored, IRB EAD 2,000,000 against
an Art. 111 value of 4,000,000) is the one leg whose two bases differ under such a
route, and a share of the IRB EAD would understate its S-TREA leg by 650,000.

The SA exposure value is not the only thing on the SA basis: Art. 127(1) weighs a
defaulted exposure 150% or 100% by whether its specific credit risk adjustments
reach "20% of the outstanding amount of the item or facility", and as if no IRB
permission existed that amount is the SA one — the Art. 111 value before CRM with
the adjustments added back, what ``ead_gross + provision_deducted`` is on an SA
row no guarantee splits. Legs D1 (an F-IRB commitment, no own CCF) and D2 (an A-IRB own-CCF
commitment), each defaulted with a provision on its nominal, are 100% on the IRB
EAD and 150% on the SA amount. Art. 127(1) weighs "the part of any item or
facility which is not secured" by its coverage of "the outstanding amount of the
item or facility", so that amount is taken BEFORE CRM and over the WHOLE item: leg
D3 (a defaulted loan with Comprehensive-Method cash) is 150% on its 1,000,000
outstanding amount and would be 100% on its post-CRM E* plus provision (500,000),
and the remainder leg of D4 (a defaulted loan split by a guarantee, on its own
book: fixture docstring) is 150% on the item's 1,000,000 and would be 100% on the
leg's own 567,000 plus provision.

Each moving leg's SA basis differs from its IRB basis by construction (adequacy
asserted below), so a no-op cannot pass. The IRB basis itself — ``ead_final``,
and so U-TREA — must not move: those assertions are green on both sides and are
the guard rails, not the demonstration.

References:
- PRA PS1/26 Art. 92(3A)(b)(ii) (ps126app1.pdf p.15)
- PRA PS1/26 Art. 111(1), 111(3), Table A1 (pp.29-32)
- PRA PS1/26 Art. 166A(2), 166A(5), 166D(1), 166D(5)(a) (pp.117-120)
- PRA PS1/26 Art. 108(1), 191A(1)-(2) (pp.19, 167)
- PRA PS1/26 Art. 223(4)(a), 223(5), 228(1) (pp.201-202, 208): E*, then the factor
- PRA PS1/26 Art. 232(1)-(3) (pp.211-212); Art. 122B(2)(a) (p.46); Art. 120(1)
- PRA PS1/26 Art. 127(1) (p.59): the defaulted weight's coverage test
- PRA PS1/26 Annex II, OF 08.01 cols 0275 / 0276 (pp.112-113)
- ``tests/fixtures/p1_474/p1_474.py``: the portfolio and each leg's derivation
"""

from __future__ import annotations

import dataclasses
from functools import cache
from typing import NamedTuple

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import CRMCollateralMethod, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.c08_sheets import c08_class_sheets
from rwa_calc.reporting.corep.generator import COREPGenerator
from tests.fixtures.p1_474.p1_474 import (
    A1_CCF_MODELLED,
    A1_LIMIT,
    A2_CASH,
    A3_CASH,
    C1_CASH,
    C1_DRAWN,
    C2_CASH,
    C2_DRAWN,
    CP_D4_GUARANTOR,
    D1_LIMIT,
    D1_PROVISION,
    D2_LIMIT,
    D2_PROVISION,
    D3_CASH,
    D3_DRAWN,
    D3_PROVISION,
    D4_DRAWN,
    D4_GUARANTEE,
    D4_GUARANTOR_CQS,
    D4_PROVISION,
    FAC_A1,
    FAC_A2,
    FAC_A3,
    FAC_D1,
    FAC_D2,
    FAC_L2,
    FAC_M1,
    FAC_M2,
    FAC_O1,
    FAC_O2,
    FAC_Q1,
    FAC_Q2,
    FAC_R1,
    L1_DRAWN,
    L1_INSURER_RW,
    L1_SURRENDER_VALUE,
    L2_INSURER_RW,
    L2_SURRENDER_VALUE,
    LN_C1,
    LN_C2,
    LN_D3,
    LN_D4,
    LN_L1,
    LN_M1,
    LN_M2,
    LN_N1,
    LN_O2,
    LN_P1,
    LN_S1,
    LN_T1,
    M1_CASH,
    M1_DRAWN,
    M1_LIMIT,
    M2_CASH,
    M2_DRAWN,
    M2_LIMIT,
    N1_DEPOSIT,
    N1_DRAWN,
    O1_CASH,
    O1_LIMIT,
    O2_DRAWN,
    O2_LIMIT,
    O2_PROVISION,
    P1_DRAWN,
    P1_PROVISION,
    Q1_CCF_MODELLED,
    Q1_LIMIT,
    Q2_CASH,
    R1_LIMIT,
    REPORTING_DATE,
    S1_DRAWN,
    S1_PROVISION,
    T1_DEPOSIT,
    T1_DRAWN,
    T1_HOLDER_CQS,
    build_p1_474_guarantee_split_bundle,
    build_p1_474_raw_bundle,
    p1_474_config,
)

# ---------------------------------------------------------------------------
# Hand-derived bases. Table A1 factors (PS1/26 Art. 111(1)): Row 2 (FRC) 100%,
# Row 5 (any other commitment, OC) 40%, Row 7 (unconditionally cancellable, LR)
# 10%. SA risk weights: unrated corporate 100% (Art. 122(2)); regulatory retail
# 75% (Art. 123(3)); unrated object finance 100% (Art. 122B(2)(a)). Art. 232(3)(b):
# a life policy from an insurer whose senior unsecured SA weight is 50% covers at
# 35%. Art. 120(1) Table 3: a CQS 2 institution is weighted 30%. Art. 122(1) Table
# 6: a CQS 2 corporate is weighted 50%.
# ---------------------------------------------------------------------------

_ROW_2_FACTOR = 1.00
_ROW_5_FACTOR = 0.40
_ROW_7_FACTOR = 0.10
_CORPORATE_RW = 1.00
_RETAIL_RW = 0.75
_OBJECT_FINANCE_RW = 1.00
_LIFE_POLICY_RW = 0.35
_CQS_2_INSTITUTION_RW = 0.30
_CQS_2_CORPORATE_RW = 0.50


class _Leg(NamedTuple):
    """One modelled row: its IRB exposure value and its SA exposure value."""

    reference: str
    irb_ead: float
    sa_ead: float
    sa_rw: float


#: A1: own CCF 10% floored at 0.5 x 40% = 20% (Art. 166D(5)(a)).
_A1 = _Leg(
    f"{FAC_A1}_UNDRAWN",
    irb_ead=A1_LIMIT * max(A1_CCF_MODELLED, 0.5 * _ROW_5_FACTOR),
    sa_ead=A1_LIMIT * _ROW_5_FACTOR,
    sa_rw=_CORPORATE_RW,
)
#: Q1: own CCF 60% stands (it is above the floor); the SA factor is Row 7's 10%.
_Q1 = _Leg(
    f"{FAC_Q1}_UNDRAWN",
    irb_ead=Q1_LIMIT * Q1_CCF_MODELLED,
    sa_ead=Q1_LIMIT * _ROW_7_FACTOR,
    sa_rw=_RETAIL_RW,
)
#: P1: IRB keeps the gross drawn amount (Art. 166A(2)); SA deducts the provision.
_P1 = _Leg(LN_P1, irb_ead=P1_DRAWN, sa_ead=P1_DRAWN - P1_PROVISION, sa_rw=_CORPORATE_RW)
#: R1: Art. 166A(5) fixes the IRB factor at 40%; the SA bucket is Row 2's 100%.
_R1 = _Leg(
    f"{FAC_R1}_UNDRAWN",
    irb_ead=R1_LIMIT * 0.40,
    sa_ead=R1_LIMIT * _ROW_2_FACTOR,
    sa_rw=_CORPORATE_RW,
)

#: O2: a facility-level provision shared pro-rata by drawn + nominal x SA factor
#: (``provisions._resolve_provisions_multi_level``): weights 100,000 and
#: 900,000 x 40% = 360,000, so the loan carries 50,000 and the undrawn row 180,000.
_O2_UNDRAWN_NOMINAL = O2_LIMIT - O2_DRAWN
_O2_LOAN_WEIGHT = O2_DRAWN
_O2_UNDRAWN_WEIGHT = _O2_UNDRAWN_NOMINAL * _ROW_5_FACTOR
_O2_LOAN_PROVISION = O2_PROVISION * _O2_LOAN_WEIGHT / (_O2_LOAN_WEIGHT + _O2_UNDRAWN_WEIGHT)
_O2_UNDRAWN_PROVISION = O2_PROVISION - _O2_LOAN_PROVISION
_O2_LOAN = _Leg(LN_O2, irb_ead=O2_DRAWN, sa_ead=O2_DRAWN - _O2_LOAN_PROVISION, sa_rw=_CORPORATE_RW)
#: The undrawn row's share reduces its NOMINAL before the factor (Art. 111(1)(b)(i)).
_O2_UNDRAWN = _Leg(
    f"{FAC_O2}_UNDRAWN",
    irb_ead=_O2_UNDRAWN_NOMINAL * _ROW_5_FACTOR,
    sa_ead=(_O2_UNDRAWN_NOMINAL - _O2_UNDRAWN_PROVISION) * _ROW_5_FACTOR,
    sa_rw=_CORPORATE_RW,
)

#: The legs whose SA exposure value is fixed by Art. 111(1) alone (no CRM).
_BASIS_LEGS = (_A1, _Q1, _P1, _R1, _O2_LOAN, _O2_UNDRAWN)

#: S1 (SA control): the row's own SA exposure value, before and after the change.
_S1_EAD = S1_DRAWN - S1_PROVISION

#: The CRM legs' SA E* when the firm recognises SA funded CRM in S-TREA. Cash
#: carries no supervisory haircut (Art. 224 Table 1), so E* = E - C; the netted
#: deposit is cash collateral (Art. 219).
_C1_RECOGNISED = C1_DRAWN - C1_CASH
_N1_RECOGNISED = N1_DRAWN - N1_DEPOSIT

#: The Art. 232 legs never reduce the exposure value; the covered part takes the
#: mapped (life policy) or holder (third-party deposit) weight.
_L1_RECOGNISED_RWA = (
    L1_SURRENDER_VALUE * _LIFE_POLICY_RW + (L1_DRAWN - L1_SURRENDER_VALUE) * _CORPORATE_RW
)
_T1_RECOGNISED_RWA = (
    T1_DEPOSIT * _CQS_2_INSTITUTION_RW + (T1_DRAWN - T1_DEPOSIT) * _OBJECT_FINANCE_RW
)

#: L2: A1's commitment shape (own CCF 10% floored at 20%: IRB EAD 2,000,000; Art.
#: 111 value 4,000,000) with a 1,000,000 life policy at facility level. Art.
#: 232(2)(a) weights "the portion of the exposure" the policy covers, a portion of
#: the SA exposure value: 25% at 35%, 75% at 100% -> 3,350,000. A share taken of
#: the IRB EAD instead (50%) would give 67.5% x 4,000,000 = 2,700,000.
_L2 = _Leg(
    f"{FAC_L2}_UNDRAWN",
    irb_ead=A1_LIMIT * max(A1_CCF_MODELLED, 0.5 * _ROW_5_FACTOR),
    sa_ead=A1_LIMIT * _ROW_5_FACTOR,
    sa_rw=_CORPORATE_RW,
)
_L2_RECOGNISED_RWA = (
    L2_SURRENDER_VALUE * _LIFE_POLICY_RW + (_L2.sa_ead - L2_SURRENDER_VALUE) * _CORPORATE_RW
)
_L2_UNRECOGNISED_RWA = _L2.sa_ead * _CORPORATE_RW
#: What the same policy gives if its covered share is taken of the IRB EAD.
_L2_SHARE_OF_IRB_EAD_RWA = _L2.sa_ead * (
    (L2_SURRENDER_VALUE / _L2.irb_ead) * _LIFE_POLICY_RW
    + (1 - L2_SURRENDER_VALUE / _L2.irb_ead) * _CORPORATE_RW
)

#: O1 under each method. IRB: 1,000,000 x 40% (Art. 166C(1)), never reduced.
#: Comprehensive: E = 100% of the nominal (Art. 223(4)(a)), E* = E - cash (cash
#: carries no haircut), and the factor applies to E* (Art. 228(1)): 280,000.
#: Simple: the collateral covers 300,000 of the 400,000 exposure value at 0%
#: (Art. 222(4)), so the value stays 400,000 and the RWA is 100,000.
_O1_IRB_EAD = O1_LIMIT * _ROW_5_FACTOR
_O1_E_STAR = (O1_LIMIT - O1_CASH) * _ROW_5_FACTOR
_O1_FCSM_RWA = (_O1_IRB_EAD - O1_CASH) * _CORPORATE_RW


class _PooledLeg(NamedTuple):
    """A modelled A-IRB row whose cash is pledged to its facility or counterparty."""

    reference: str
    nominal: float
    factor: float
    cash: float
    sa_rw: float
    irb_ead: float

    @property
    def unmitigated(self) -> float:
        return self.nominal * self.factor

    @property
    def e_star(self) -> float:
        """Comprehensive: E = 100% of the nominal, factor on E* (Art. 223(4)(a), 228(1))."""
        return (self.nominal - self.cash) * self.factor

    @property
    def simple_rwa(self) -> float:
        """Simple: the cash part of the exposure value at 0% (Art. 222(4)), rest at RW."""
        return max(self.unmitigated - self.cash, 0.0) * self.sa_rw


#: A2 / A3: as A1 (IRB EAD at the 20% floored own CCF), cash at facility / counterparty.
#: Q2: as Q1 (IRB EAD at the 60% own CCF), cash above its 5,000 SA exposure value.
_A2 = _PooledLeg(f"{FAC_A2}_UNDRAWN", A1_LIMIT, _ROW_5_FACTOR, A2_CASH, _CORPORATE_RW, _A1.irb_ead)
_Q2 = _PooledLeg(f"{FAC_Q2}_UNDRAWN", Q1_LIMIT, _ROW_7_FACTOR, Q2_CASH, _RETAIL_RW, _Q1.irb_ead)
_A3 = _PooledLeg(f"{FAC_A3}_UNDRAWN", A1_LIMIT, _ROW_5_FACTOR, A3_CASH, _CORPORATE_RW, _A1.irb_ead)
_POOLED_LEGS = (_A2, _Q2, _A3)

#: M1, the mixed pool: the facility's undrawn row is A-IRB, its drawn loan SA. The
#: gated allocation gives the SA loan all the cash: E* = 1,000,000 - 400,000.
_M1_UNDRAWN = f"{FAC_M1}_UNDRAWN"
_M1_UNDRAWN_UNMITIGATED = (M1_LIMIT - M1_DRAWN) * _ROW_5_FACTOR
_M1_LOAN_E_STAR = M1_DRAWN - M1_CASH
#: The pool's S-TREA with its cash counted once, at 0% under either method.
_M1_S_TREA = (M1_DRAWN + _M1_UNDRAWN_UNMITIGATED - M1_CASH) * _CORPORATE_RW

#: M2, M1's counterparty-level twin: the A-IRB commitment and a standalone SA loan
#: share one counterparty, whose cash the gated allocation gives the SA loan alone.
_M2_UNDRAWN = f"{FAC_M2}_UNDRAWN"
_M2_UNDRAWN_UNMITIGATED = M2_LIMIT * _ROW_5_FACTOR
_M2_LOAN_E_STAR = M2_DRAWN - M2_CASH
_M2_S_TREA = (M2_DRAWN + _M2_UNDRAWN_UNMITIGATED - M2_CASH) * _CORPORATE_RW
#: The A-IRB row's counterparty pro-rata share of the cash (on the Art. 223(4) basis,
#: 100% of the nominal): what it would deduct a second time if it took one.
_M2_DOUBLE_COUNTED = M2_CASH * M2_LIMIT / (M2_LIMIT + M2_DRAWN)

#: C2, over-collateralised: E* = max(0, E - C) is 0 (Art. 223(5)), never negative,
#: and the Simple Method weights the whole exposure value at the cash's 0%.
_C2_E_STAR = max(C2_DRAWN - C2_CASH, 0.0)
_C2_FCSM_RWA = max(C2_DRAWN - C2_CASH, 0.0) * _CORPORATE_RW

#: Art. 127(1): "150%, where the amount of specific credit risk adjustments ... is
#: less than 20% of the outstanding amount of the item or facility", else 100%.
_ART_127_COVERAGE = 0.20
_DEFAULTED_UNDER_COVERED_RW = 1.50
_DEFAULTED_COVERED_RW = 1.00


class _DefaultedLeg(NamedTuple):
    """A defaulted modelled commitment whose provision sits wholly on its nominal."""

    reference: str
    nominal: float
    provision: float
    irb_ead: float

    @property
    def sa_ead(self) -> float:
        """Art. 111(1)(b): nominal after the specific provision x the Table A1 factor."""
        return (self.nominal - self.provision) * _ROW_5_FACTOR

    @property
    def sa_outstanding(self) -> float:
        """The Art. 127(1) denominator an SA run takes: the pre-CRM exposure value
        with the provision added back (``ead_gross + provision_deducted``)."""
        return self.sa_ead + self.provision


#: D1: F-IRB, so the IRB factor is the SA 40% (Art. 166C(1)), on the gross nominal.
_D1 = _DefaultedLeg(f"{FAC_D1}_UNDRAWN", D1_LIMIT, D1_PROVISION, D1_LIMIT * _ROW_5_FACTOR)
#: D2: A-IRB, own CCF 10% floored at 0.5 x 40% = 20% (Art. 166D(5)(a)).
_D2 = _DefaultedLeg(
    f"{FAC_D2}_UNDRAWN",
    D2_LIMIT,
    D2_PROVISION,
    D2_LIMIT * max(A1_CCF_MODELLED, 0.5 * _ROW_5_FACTOR),
)
_DEFAULTED_LEGS = (_D1, _D2)

#: D3: a defaulted F-IRB loan with Comprehensive-Method cash. Art. 111 value
#: 1,000,000 - 120,000 = 880,000; E* 880,000 - 500,000 = 380,000 (cash: no haircut).
#: Art. 127(1)'s "outstanding amount of the item" is taken BEFORE CRM: the
#: pre-CRM Art. 111 value with the provision added back, 1,000,000 -> 12% -> 150%.
#: Built on the post-CRM E* instead (E* + provision = 500,000) it is 24% -> 100%.
_D3_SA_EAD = D3_DRAWN - D3_PROVISION
_D3_E_STAR = _D3_SA_EAD - D3_CASH
_D3_OUTSTANDING = _D3_SA_EAD + D3_PROVISION
_D3_POST_CRM_DENOMINATOR = _D3_E_STAR + D3_PROVISION

#: D4 (its own book, ``build_p1_474_guarantee_split_bundle``): a defaulted F-IRB
#: loan split by a 300,000 CQS 2 corporate guarantee. The IRB
#: run splits the item on its IRB basis, the gross 1,000,000 (Art. 166A(2)): 30%
#: guaranteed, 70% remainder, so the legs' Art. 111 values are 30% and 70% of the
#: item's 810,000 (see "Known residuals" in docs/specifications/basel31/
#: output-floor.md: an SA run splits on the net 810,000 instead). The remainder's
#: Art. 127(1) coverage is the WHOLE item's, 190,000 / 1,000,000 = 19% -> 150%.
#: Taken on the leg alone (567,000 + 190,000 = 757,000) it is 25.1% -> 100%.
_D4_GUARANTEED = f"{LN_D4}__G_{CP_D4_GUARANTOR}"
_D4_REMAINDER = f"{LN_D4}__REM"
_D4_SA_EAD = D4_DRAWN - D4_PROVISION
_D4_COVERED_SHARE = D4_GUARANTEE / D4_DRAWN
_D4_GUARANTEED_SA_EAD = _D4_SA_EAD * _D4_COVERED_SHARE
_D4_REMAINDER_SA_EAD = _D4_SA_EAD * (1 - _D4_COVERED_SHARE)
_D4_OUTSTANDING = _D4_SA_EAD + D4_PROVISION
_D4_LEG_ALONE_DENOMINATOR = _D4_REMAINDER_SA_EAD + D4_PROVISION


def _config(
    method: CRMCollateralMethod = CRMCollateralMethod.COMPREHENSIVE,
    *,
    recognise_crm: bool | None = None,
) -> CalculationConfig:
    config = p1_474_config(method)
    if recognise_crm is None:
        return config
    return dataclasses.replace(
        config,
        output_floor=dataclasses.replace(
            config.output_floor, recognise_sa_funded_crm=recognise_crm
        ),
    )


class _Run(NamedTuple):
    ledger: pl.DataFrame
    s_trea: float
    u_trea: float
    of08_01: dict[str, pl.DataFrame]


@cache
def _run(
    method: CRMCollateralMethod = CRMCollateralMethod.COMPREHENSIVE,
    recognise_crm: bool | None = None,
) -> _Run:
    result = PipelineOrchestrator().run_with_data(
        build_p1_474_raw_bundle(), _config(method, recognise_crm=recognise_crm)
    )
    summary = result.output_floor_summary
    assert summary is not None, "the output floor did not run"
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=summary
    )
    return _Run(result.results.collect(), summary.s_trea, summary.u_trea, corep.c08_01)


@cache
def _run_d4() -> _Run:
    """D4's own two-leg book (fixture docstring: why it is not in the main book)."""
    result = PipelineOrchestrator().run_with_data(
        build_p1_474_guarantee_split_bundle(), p1_474_config()
    )
    summary = result.output_floor_summary
    assert summary is not None, "the output floor did not run"
    return _Run(result.results.collect(), summary.s_trea, summary.u_trea, {})


def _row(run: _Run, reference: str) -> dict[str, object]:
    (row,) = run.ledger.filter(pl.col("exposure_reference") == reference).to_dicts()
    return row


# =============================================================================
# The Art. 111(1) basis: conversion factor and specific credit risk adjustments
# =============================================================================


@pytest.mark.parametrize("leg", _BASIS_LEGS, ids=lambda leg: leg.reference)
def test_the_legs_sa_and_irb_bases_differ(leg: _Leg) -> None:
    """Adequacy: on a leg whose two bases agreed this module would prove nothing."""
    # Assert
    assert leg.sa_ead != pytest.approx(leg.irb_ead), "the SA and IRB bases coincide"


@pytest.mark.parametrize("leg", _BASIS_LEGS, ids=lambda leg: leg.reference)
def test_s_trea_prices_the_leg_on_its_art_111_exposure_value(leg: _Leg) -> None:
    """``sa_rwa`` = Art. 111(1) exposure value x SA risk weight, not IRB EAD x RW."""
    # Act
    row = _row(_run(), leg.reference)
    # Assert
    assert row["ead_sa_equivalent"] == pytest.approx(leg.sa_ead)
    assert row["sa_rwa"] == pytest.approx(leg.sa_ead * leg.sa_rw)


@pytest.mark.parametrize("leg", _BASIS_LEGS, ids=lambda leg: leg.reference)
def test_the_irb_exposure_value_does_not_move(leg: _Leg) -> None:
    """Guard rail: U-TREA's own basis is untouched (green before and after)."""
    # Act
    row = _row(_run(), leg.reference)
    # Assert
    assert row["ead_final"] == pytest.approx(leg.irb_ead)


def test_an_sa_row_keeps_its_own_exposure_value() -> None:
    """Control: an SA row's S-TREA leg is its own ``ead_final`` (green before and after)."""
    # Act
    row = _row(_run(), LN_S1)
    # Assert
    assert row["approach_applied"] == "standardised", "the control did not route SA"
    assert row["ead_final"] == pytest.approx(_S1_EAD)
    assert row["sa_rwa"] == pytest.approx(_S1_EAD * _CORPORATE_RW)


# =============================================================================
# The CRM election: one switch over every funded route a modelled loan-book row takes
# =============================================================================

_ELECTION = [
    pytest.param(CRMCollateralMethod.COMPREHENSIVE, None, True, id="fccm-default"),
    pytest.param(CRMCollateralMethod.COMPREHENSIVE, True, True, id="fccm-recognised"),
    pytest.param(CRMCollateralMethod.COMPREHENSIVE, False, False, id="fccm-not-recognised"),
    pytest.param(CRMCollateralMethod.SIMPLE, None, True, id="fcsm-default"),
    pytest.param(CRMCollateralMethod.SIMPLE, True, True, id="fcsm-recognised"),
    pytest.param(CRMCollateralMethod.SIMPLE, False, False, id="fcsm-not-recognised"),
]

#: Every funded route a drawn modelled row can take, with its S-TREA leg in each
#: state of the election: (reference, IRB EAD, recognised sa_rwa, unrecognised).
_FUNDED_ROUTES = [
    pytest.param(
        LN_C1, C1_DRAWN, _C1_RECOGNISED * _CORPORATE_RW, C1_DRAWN * _CORPORATE_RW, id="cash"
    ),
    pytest.param(
        LN_N1, N1_DRAWN, _N1_RECOGNISED * _CORPORATE_RW, N1_DRAWN * _CORPORATE_RW, id="netting"
    ),
    pytest.param(
        LN_L1, L1_DRAWN, _L1_RECOGNISED_RWA, L1_DRAWN * _CORPORATE_RW, id="life-insurance"
    ),
    pytest.param(
        LN_T1,
        T1_DRAWN,
        _T1_RECOGNISED_RWA,
        T1_DRAWN * _OBJECT_FINANCE_RW,
        id="third-party-deposit-slotting",
    ),
]


def test_the_art_232_legs_are_what_they_claim() -> None:
    """Adequacy: a life policy and an institution-held deposit, each covering part.

    A full cover, an insurer weight that maps to the exposure's own weight, or a
    holder weight at or above it would make the recognised and unrecognised legs
    coincide, and the election tests below would prove nothing on these routes.
    """
    # Act
    l1, t1 = _row(_run(), LN_L1), _row(_run(), LN_T1)
    # Assert
    assert L1_INSURER_RW == 0.50, "Art. 232(3)(b) maps a 50% insurer to 35%"
    assert T1_HOLDER_CQS == 2, "Art. 120(1) Table 3 weights a CQS 2 institution 30%"
    assert 0 < L1_SURRENDER_VALUE < L1_DRAWN and 0 < T1_DEPOSIT < T1_DRAWN
    assert l1["approach_applied"] == "foundation_irb"
    assert t1["approach_applied"] == "slotting", "T1 did not route slotting"


@pytest.mark.parametrize(("method", "election", "recognised"), _ELECTION)
@pytest.mark.parametrize(("reference", "irb_ead", "mitigated", "unmitigated"), _FUNDED_ROUTES)
def test_s_trea_recognises_funded_crm_exactly_when_the_firm_elects_it(
    method: CRMCollateralMethod,
    election: bool | None,
    recognised: bool,
    reference: str,
    irb_ead: float,
    mitigated: float,
    unmitigated: float,
) -> None:
    """Both SA methods give the same S-TREA leg on a drawn row in each state.

    The Comprehensive Method reaches financial collateral and netting through E*
    (the exposure value falls), the Simple Method through risk-weight substitution
    (cash at 0%, Art. 222(4)); Art. 232 life insurance and a slotting row's
    third-party deposit are risk-weight routes under either method. The election
    switches all of them together. The IRB ``ead_final`` stays gross throughout.
    """
    # Act
    row = _row(_run(method, election), reference)
    # Assert
    assert row["ead_final"] == pytest.approx(irb_ead)
    assert row["sa_rwa"] == pytest.approx(mitigated if recognised else unmitigated)


@pytest.mark.parametrize(("method", "election", "recognised"), _ELECTION)
@pytest.mark.parametrize(
    ("reference", "drawn"),
    [pytest.param(LN_L1, L1_DRAWN, id="life-insurance"), pytest.param(LN_T1, T1_DRAWN, id="tpd")],
)
def test_an_art_232_route_never_reduces_the_sa_exposure_value(
    method: CRMCollateralMethod,
    election: bool | None,
    recognised: bool,
    reference: str,
    drawn: float,
) -> None:
    """Art. 232(2)(a) / 232(1): the covered part is RE-WEIGHTED, not netted.

    Neither protection is Art. 197 financial collateral, so the Comprehensive
    Method's E* must not take it as well as the risk weight (a double count).
    """
    # Act
    row = _row(_run(method, election), reference)
    # Assert
    assert row["ead_sa_equivalent"] == pytest.approx(drawn)


def test_the_life_policy_on_a_floored_commitment_is_what_it_claims() -> None:
    """Adequacy for L2: an A-IRB row whose IRB EAD is below its Art. 111 value, a
    policy that reaches the row and covers part of it, and a 50% insurer mapping to
    35% — so a covered share taken of the IRB EAD (50%) would price a different
    S-TREA leg from one taken of the Art. 111 value (25%). On L1 and T1 the two
    bases are equal and cannot tell the two apart."""
    # Act
    row = _row(_run(), _L2.reference)
    # Assert
    assert row["approach_applied"] == "advanced_irb", "L2 did not route A-IRB"
    assert row["life_ins_collateral_value"] == pytest.approx(L2_SURRENDER_VALUE)
    assert L2_INSURER_RW == 0.50, "Art. 232(3)(b) maps a 50% insurer to 35%"
    assert _L2.irb_ead < _L2.sa_ead, "the IRB EAD is no longer below the Art. 111 value"
    assert 0 < L2_SURRENDER_VALUE < _L2.irb_ead, "the policy no longer covers part"
    # The hand derivation, pinned: 2,000,000 / 4,000,000; 3,350,000 against 2,700,000.
    assert (_L2.irb_ead, _L2.sa_ead) == pytest.approx((2_000_000, 4_000_000))
    recognised, share_of_irb_ead = _L2_RECOGNISED_RWA, _L2_SHARE_OF_IRB_EAD_RWA
    assert (recognised, share_of_irb_ead) == pytest.approx((3_350_000, 2_700_000))


@pytest.mark.parametrize(("method", "election", "recognised"), _ELECTION)
def test_an_art_232_route_takes_its_share_of_the_art_111_exposure_value(
    method: CRMCollateralMethod, election: bool | None, recognised: bool
) -> None:
    """L2: the life policy covers 1,000,000 of the 4,000,000 Art. 111 value — 25%,
    not the 50% of the 2,000,000 IRB EAD — so the recognised S-TREA leg is
    3,350,000 (not 2,700,000) under either method, and 4,000,000 unrecognised. The
    exposure value is the Art. 111 value in every state: the route re-weights it."""
    # Act
    row = _row(_run(method, election), _L2.reference)
    # Assert
    assert row["ead_final"] == pytest.approx(_L2.irb_ead)
    assert row["ead_sa_equivalent"] == pytest.approx(_L2.sa_ead)
    assert row["sa_rwa"] == pytest.approx(
        _L2_RECOGNISED_RWA if recognised else _L2_UNRECOGNISED_RWA
    )


@pytest.mark.parametrize("leg", _POOLED_LEGS, ids=lambda leg: leg.reference)
def test_the_a_irb_pool_gate_strands_the_pooled_cash(leg: _PooledLeg) -> None:
    """Adequacy for A2 / Q2 / A3: the row is a modelled A-IRB row and the gated
    allocation gives it none of the cash (no non-A-IRB-pool sibling to give it to),
    so without its share of the stranded pledge its S-TREA leg is unmitigated."""
    # Act
    row = _row(_run(), leg.reference)
    # Assert
    assert row["approach_applied"] == "advanced_irb"
    assert row["collateral_adjusted_value"] == pytest.approx(0.0)
    assert leg.cash > 0 and leg.e_star != pytest.approx(leg.unmitigated)


@pytest.mark.parametrize(("method", "election", "recognised"), _ELECTION)
@pytest.mark.parametrize("leg", _POOLED_LEGS, ids=lambda leg: leg.reference)
def test_s_trea_recognises_a_pledge_the_a_irb_pool_gate_strands(
    method: CRMCollateralMethod, election: bool | None, recognised: bool, leg: _PooledLeg
) -> None:
    """Unflagged cash pledged to a facility (A2, Q2) or counterparty (A3) whose only
    row is a modelled A-IRB row: the row's own capital never sees it (Art. 169A), but
    an SA run would, so S-TREA does — under each method, when the firm elects it."""
    # Act
    row = _row(_run(method, election), leg.reference)
    # Assert
    assert row["ead_final"] == pytest.approx(leg.irb_ead)
    if not recognised:
        expected_ead, expected_rwa = leg.unmitigated, leg.unmitigated * leg.sa_rw
    elif method == CRMCollateralMethod.COMPREHENSIVE:
        expected_ead, expected_rwa = leg.e_star, leg.e_star * leg.sa_rw
    else:
        expected_ead, expected_rwa = leg.unmitigated, leg.simple_rwa
    assert row["ead_sa_equivalent"] == pytest.approx(expected_ead)
    assert row["sa_rwa"] == pytest.approx(expected_rwa)


@pytest.mark.parametrize(
    "method",
    [CRMCollateralMethod.COMPREHENSIVE, CRMCollateralMethod.SIMPLE],
    ids=["fccm", "fcsm"],
)
def test_a_mixed_pool_counts_its_pledge_once_in_s_trea(method: CRMCollateralMethod) -> None:
    """M1: the facility's cash already reduces its SA loan's own exposure value (the
    gated allocation), so S-TREA must not also give the A-IRB undrawn row a share.
    Doing so would count part of the pledge twice. Under the Comprehensive Method
    that would be 200,000, the undrawn row's pro-rata share."""
    # Act
    loan, undrawn = _row(_run(method), LN_M1), _row(_run(method), _M1_UNDRAWN)
    # Assert
    assert loan["approach_applied"] == "standardised", "the mixed pool has no SA member"
    assert undrawn["approach_applied"] == "advanced_irb"
    assert loan["sa_rwa"] + undrawn["sa_rwa"] == pytest.approx(_M1_S_TREA)
    if method == CRMCollateralMethod.COMPREHENSIVE:
        assert loan["ead_final"] == pytest.approx(_M1_LOAN_E_STAR)
        assert undrawn["ead_sa_equivalent"] == pytest.approx(_M1_UNDRAWN_UNMITIGATED)


def test_a_counterparty_pledge_in_a_mixed_pool_is_what_it_claims() -> None:
    """Adequacy for M2: the cash is pledged to the counterparty, the loan is SA and
    sits under no facility, the gated allocation gives the SA loan all the cash and
    the A-IRB row none, and the row's pro-rata share is not nil — so a second share
    on the A-IRB row would move S-TREA."""
    # Act
    loan, undrawn = _row(_run(), LN_M2), _row(_run(), _M2_UNDRAWN)
    # Assert
    assert loan["approach_applied"] == "standardised", "M2's loan did not route SA"
    assert loan["parent_facility_reference"] is None, "M2's loan sits under a facility"
    assert undrawn["approach_applied"] == "advanced_irb"
    assert loan["collateral_adjusted_value"] == pytest.approx(M2_CASH)
    assert undrawn["collateral_adjusted_value"] == pytest.approx(0.0)
    assert _M2_DOUBLE_COUNTED > 0


@pytest.mark.parametrize(
    "method",
    [CRMCollateralMethod.COMPREHENSIVE, CRMCollateralMethod.SIMPLE],
    ids=["fccm", "fcsm"],
)
def test_a_counterparty_pledge_in_a_mixed_pool_counts_once_in_s_trea(
    method: CRMCollateralMethod,
) -> None:
    """M2: counterparty-level cash in a pool that holds an SA row reaches that row
    (the gated allocation), so the A-IRB row's S-TREA E* must not also take its
    counterparty pro-rata share. Doing so would count 266,666.67 of the 400,000
    twice under the Comprehensive Method: S-TREA 1,293,333.33, not 1,400,000."""
    # Act
    loan, undrawn = _row(_run(method), LN_M2), _row(_run(method), _M2_UNDRAWN)
    # Assert
    assert loan["sa_rwa"] + undrawn["sa_rwa"] == pytest.approx(_M2_S_TREA)
    if method == CRMCollateralMethod.COMPREHENSIVE:
        assert loan["ead_final"] == pytest.approx(_M2_LOAN_E_STAR)
        assert undrawn["ead_sa_equivalent"] == pytest.approx(_M2_UNDRAWN_UNMITIGATED)


_C2_STATES = [
    pytest.param(
        CRMCollateralMethod.COMPREHENSIVE, None, _C2_E_STAR, _C2_E_STAR, id="fccm-default"
    ),
    pytest.param(
        CRMCollateralMethod.COMPREHENSIVE, True, _C2_E_STAR, _C2_E_STAR, id="fccm-recognised"
    ),
    pytest.param(
        CRMCollateralMethod.COMPREHENSIVE,
        False,
        C2_DRAWN,
        C2_DRAWN * _CORPORATE_RW,
        id="fccm-not-recognised",
    ),
    pytest.param(CRMCollateralMethod.SIMPLE, None, C2_DRAWN, _C2_FCSM_RWA, id="fcsm-default"),
    pytest.param(CRMCollateralMethod.SIMPLE, True, C2_DRAWN, _C2_FCSM_RWA, id="fcsm-recognised"),
    pytest.param(
        CRMCollateralMethod.SIMPLE,
        False,
        C2_DRAWN,
        C2_DRAWN * _CORPORATE_RW,
        id="fcsm-not-recognised",
    ),
]


def test_the_over_collateralised_leg_is_what_it_claims() -> None:
    """Adequacy for C2: an F-IRB row whose cash exceeds it, so E - C is negative."""
    # Act
    row = _row(_run(), LN_C2)
    # Assert
    assert row["approach_applied"] == "foundation_irb"
    assert row["ead_final"] == pytest.approx(C2_DRAWN)
    assert C2_DRAWN - C2_CASH < 0, "the cash no longer exceeds the loan"


@pytest.mark.parametrize(("method", "election", "sa_ead", "sa_rwa"), _C2_STATES)
def test_an_over_collateralised_row_floors_its_s_trea_exposure_value_at_zero(
    method: CRMCollateralMethod, election: bool | None, sa_ead: float, sa_rwa: float
) -> None:
    """C2: Art. 223(5) "E* = max {0, EVA - CVAM}". Without the floor at zero the
    S-TREA leg would be -500,000 and would take 500,000 off the rest of S-TREA."""
    # Act
    row = _row(_run(method, election), LN_C2)
    # Assert
    assert row["ead_final"] == pytest.approx(C2_DRAWN)
    assert row["ead_sa_equivalent"] == pytest.approx(sa_ead)
    assert row["sa_rwa"] == pytest.approx(sa_rwa)


_O1_STATES = [
    pytest.param(
        CRMCollateralMethod.COMPREHENSIVE, None, _O1_E_STAR, _O1_E_STAR, id="fccm-default"
    ),
    pytest.param(
        CRMCollateralMethod.COMPREHENSIVE, True, _O1_E_STAR, _O1_E_STAR, id="fccm-recognised"
    ),
    pytest.param(
        CRMCollateralMethod.COMPREHENSIVE,
        False,
        _O1_IRB_EAD,
        _O1_IRB_EAD * _CORPORATE_RW,
        id="fccm-not-recognised",
    ),
    pytest.param(CRMCollateralMethod.SIMPLE, None, _O1_IRB_EAD, _O1_FCSM_RWA, id="fcsm-default"),
    pytest.param(CRMCollateralMethod.SIMPLE, True, _O1_IRB_EAD, _O1_FCSM_RWA, id="fcsm-recognised"),
    pytest.param(
        CRMCollateralMethod.SIMPLE,
        False,
        _O1_IRB_EAD,
        _O1_IRB_EAD * _CORPORATE_RW,
        id="fcsm-not-recognised",
    ),
]


@pytest.mark.parametrize(("method", "election", "sa_ead", "sa_rwa"), _O1_STATES)
def test_an_off_balance_sheet_commitment_nets_its_collateral_before_the_factor(
    method: CRMCollateralMethod, election: bool | None, sa_ead: float, sa_rwa: float
) -> None:
    """O1: Art. 223(4)(a) takes E at 100% of the nominal; Art. 228(1) applies the
    Table A1 factor to E*. Netting after the factor — max(0, 400,000 - 300,000) =
    100,000 — would understate S-TREA by 180,000. The Simple Method covers the
    post-factor exposure value instead, so the two methods differ on this leg."""
    # Act
    row = _row(_run(method, election), f"{FAC_O1}_UNDRAWN")
    # Assert
    assert row["ead_final"] == pytest.approx(_O1_IRB_EAD)
    assert row["ead_sa_equivalent"] == pytest.approx(sa_ead)
    assert row["sa_rwa"] == pytest.approx(sa_rwa)


def test_a_facility_provision_reaches_the_undrawn_nominal() -> None:
    """Adequacy for O2: the provision exceeds the drawn amount, and the facility
    pro-rata gives the undrawn row its own share, so the Art. 111(1)(b)(i) nominal
    deduction is live on this leg (its S-TREA basis is asserted with the basis legs)."""
    # Act
    loan, undrawn = _row(_run(), LN_O2), _row(_run(), f"{FAC_O2}_UNDRAWN")
    # Assert
    assert O2_PROVISION > O2_DRAWN, "the provision no longer exceeds the drawn amount"
    assert loan["provision_allocated"] == pytest.approx(_O2_LOAN_PROVISION)
    assert undrawn["provision_allocated"] == pytest.approx(_O2_UNDRAWN_PROVISION)
    assert _O2_UNDRAWN_PROVISION > 0, "no provision reaches the nominal"


# =============================================================================
# Art. 127(1): a defaulted leg's coverage test on the S-TREA basis
# =============================================================================


@pytest.mark.parametrize("leg", _DEFAULTED_LEGS, ids=lambda leg: leg.reference)
def test_the_defaulted_legs_tell_the_two_coverage_bases_apart(leg: _DefaultedLeg) -> None:
    """Adequacy: each leg is defaulted, carries its provision, keeps the IRB EAD the
    module says, and its provision clears 20% of the IRB EAD but not 20% of the SA
    outstanding amount — so the two denominators give different Art. 127 weights
    and a coverage test on the wrong one cannot pass."""
    # Act
    row = _row(_run(), leg.reference)
    # Assert
    assert row["is_defaulted"] is True, "the leg is not in default"
    assert row["approach_applied"] != "standardised", "the leg did not route IRB"
    assert row["ead_final"] == pytest.approx(leg.irb_ead)
    assert row["provision_allocated"] == pytest.approx(leg.provision)
    assert leg.provision >= _ART_127_COVERAGE * leg.irb_ead, "100% on the IRB EAD too"
    assert leg.provision < _ART_127_COVERAGE * leg.sa_outstanding, "100% on the SA basis"


@pytest.mark.parametrize("leg", _DEFAULTED_LEGS, ids=lambda leg: leg.reference)
def test_art_127_tests_a_defaulted_leg_on_its_sa_outstanding_amount(leg: _DefaultedLeg) -> None:
    """Art. 127(1) as if IRB permission had not been granted: the provision is under
    20% of the SA outstanding amount (D1 85,000 / 451,000; D2 50,000 / 430,000), so
    the S-TREA leg is 150% of the Art. 111 value — 549,000 and 570,000 — never the
    100% the IRB EAD's coverage (21.25%; 25%) would buy."""
    # Act
    row = _row(_run(), leg.reference)
    # Assert
    assert row["ead_sa_equivalent"] == pytest.approx(leg.sa_ead)
    assert row["sa_rwa"] == pytest.approx(leg.sa_ead * _DEFAULTED_UNDER_COVERED_RW)


def test_the_defaulted_legs_hand_calculation() -> None:
    """The figures the two tests above derive, written out (D1, D2)."""
    # Assert
    assert [leg.sa_ead for leg in _DEFAULTED_LEGS] == pytest.approx([366_000.0, 380_000.0])
    assert [leg.sa_ead * _DEFAULTED_UNDER_COVERED_RW for leg in _DEFAULTED_LEGS] == (
        pytest.approx([549_000.0, 570_000.0])
    )
    assert [leg.sa_ead * _DEFAULTED_COVERED_RW for leg in _DEFAULTED_LEGS] == (
        pytest.approx([366_000.0, 380_000.0])
    )


def test_the_collateralised_defaulted_leg_tells_pre_and_post_crm_apart() -> None:
    """Adequacy for D3: defaulted, F-IRB, its provision and its cash both reach the
    row, and the provision clears 20% of the POST-CRM amount (E* + provision) but
    not 20% of the item's outstanding amount — so a denominator built on the
    exposure value after CRM gives a different Art. 127 weight and cannot pass."""
    # Act
    row = _row(_run(), LN_D3)
    # Assert
    assert row["is_defaulted"] is True, "D3 is not in default"
    assert row["approach_applied"] == "foundation_irb", "D3 did not route F-IRB"
    assert row["ead_final"] == pytest.approx(D3_DRAWN), "the IRB EAD is no longer gross"
    assert row["provision_allocated"] == pytest.approx(D3_PROVISION)
    assert row["collateral_adjusted_value"] == pytest.approx(D3_CASH)
    assert D3_PROVISION >= _ART_127_COVERAGE * _D3_POST_CRM_DENOMINATOR, "100% post-CRM"
    assert D3_PROVISION < _ART_127_COVERAGE * _D3_OUTSTANDING, "150% on the item"


_D3_STATES = [
    pytest.param(CRMCollateralMethod.COMPREHENSIVE, None, _D3_E_STAR, 570_000.0, id="fccm-default"),
    pytest.param(
        CRMCollateralMethod.COMPREHENSIVE, True, _D3_E_STAR, 570_000.0, id="fccm-recognised"
    ),
    pytest.param(
        CRMCollateralMethod.COMPREHENSIVE,
        False,
        _D3_SA_EAD,
        1_320_000.0,
        id="fccm-not-recognised",
    ),
    pytest.param(CRMCollateralMethod.SIMPLE, None, _D3_SA_EAD, 570_000.0, id="fcsm-default"),
    pytest.param(CRMCollateralMethod.SIMPLE, True, _D3_SA_EAD, 570_000.0, id="fcsm-recognised"),
    pytest.param(
        CRMCollateralMethod.SIMPLE, False, _D3_SA_EAD, 1_320_000.0, id="fcsm-not-recognised"
    ),
]


@pytest.mark.parametrize(("method", "election", "sa_ead", "sa_rwa"), _D3_STATES)
def test_art_127_tests_a_collateralised_defaulted_leg_before_crm(
    method: CRMCollateralMethod, election: bool | None, sa_ead: float, sa_rwa: float
) -> None:
    """D3: 120,000 is 12% of the 1,000,000 outstanding amount of the item, so the
    unsecured part is weighted 150% in every state: under the Comprehensive Method
    E* 380,000 x 150% = 570,000; under the Simple Method 500,000 of the 880,000
    Art. 111 value at the cash's 0% and 380,000 at 150% = 570,000; unrecognised,
    880,000 x 150% = 1,320,000. A denominator built after CRM (E* + provision =
    500,000, 24%) would weigh the Comprehensive Method's E* 100%: 380,000."""
    # Act
    row = _row(_run(method, election), LN_D3)
    # Assert
    assert row["ead_final"] == pytest.approx(D3_DRAWN)
    assert row["ead_sa_equivalent"] == pytest.approx(sa_ead)
    assert row["sa_rwa"] == pytest.approx(sa_rwa)


def test_the_guarantee_split_defaulted_leg_tells_item_and_leg_apart() -> None:
    """Adequacy for D4: defaulted and F-IRB, split by the guarantee into a guaranteed
    leg and a remainder; the remainder carries the WHOLE item's specific provision
    (the Art. 127(1) numerator), and that provision clears 20% of the leg's own
    amount but not 20% of the item's — so a denominator taken on the leg alone
    gives the remainder a different Art. 127 weight and cannot pass."""
    # Act
    guaranteed, remainder = _row(_run_d4(), _D4_GUARANTEED), _row(_run_d4(), _D4_REMAINDER)
    # Assert
    assert remainder["is_defaulted"] is True, "D4 is not in default"
    assert remainder["approach_applied"] == "foundation_irb", "D4 did not route F-IRB"
    assert guaranteed["guarantor_reference"] == CP_D4_GUARANTOR, "no guaranteed leg"
    assert D4_GUARANTOR_CQS == 2, "Art. 122(1) Table 6 weights a CQS 2 corporate 50%"
    assert remainder["ead_final"] == pytest.approx(D4_DRAWN - D4_GUARANTEE)
    assert remainder["provision_allocated"] == pytest.approx(D4_PROVISION)
    assert D4_PROVISION >= _ART_127_COVERAGE * _D4_LEG_ALONE_DENOMINATOR, "100% on the leg"
    assert D4_PROVISION < _ART_127_COVERAGE * _D4_OUTSTANDING, "150% on the item"


def test_art_127_tests_a_guarantee_split_defaulted_leg_on_the_whole_item() -> None:
    """D4: Art. 127(1) weighs "the part of any item or facility which is not secured
    ... or covered by recognised unfunded credit protection" by its coverage of "the
    outstanding amount of the item or facility": 190,000 / 1,000,000 = 19%, so the
    uncovered remainder is 150% — 567,000 x 150% = 850,500 — never the 100% (567,000)
    a denominator of the leg alone (757,000, 25.1%) would buy. The covered leg takes
    the guarantor's 50%: 243,000 x 50% = 121,500. D4's book is these two legs, so
    its S-TREA is 972,000 (a leg-alone denominator would give 688,500)."""
    # Act
    run = _run_d4()
    guaranteed, remainder = _row(run, _D4_GUARANTEED), _row(run, _D4_REMAINDER)
    # Assert
    assert remainder["ead_sa_equivalent"] == pytest.approx(_D4_REMAINDER_SA_EAD)
    assert remainder["sa_rwa"] == pytest.approx(850_500.0)
    assert guaranteed["ead_sa_equivalent"] == pytest.approx(_D4_GUARANTEED_SA_EAD)
    assert guaranteed["sa_rwa"] == pytest.approx(121_500.0)
    assert run.s_trea == pytest.approx(972_000.0)


def test_the_d3_and_d4_hand_calculation() -> None:
    """The figures the D3 / D4 tests above pin, derived from the fixture's inputs."""
    # Assert
    assert pytest.approx((880_000.0, 380_000.0, 1_000_000.0)) == (
        _D3_SA_EAD,
        _D3_E_STAR,
        _D3_OUTSTANDING,
    )
    assert pytest.approx(570_000.0) == _D3_E_STAR * _DEFAULTED_UNDER_COVERED_RW
    assert pytest.approx(1_320_000.0) == _D3_SA_EAD * _DEFAULTED_UNDER_COVERED_RW
    assert pytest.approx((243_000.0, 567_000.0)) == (_D4_GUARANTEED_SA_EAD, _D4_REMAINDER_SA_EAD)
    assert pytest.approx(850_500.0) == _D4_REMAINDER_SA_EAD * _DEFAULTED_UNDER_COVERED_RW
    assert pytest.approx(121_500.0) == _D4_GUARANTEED_SA_EAD * _CQS_2_CORPORATE_RW


@pytest.mark.parametrize(
    "method",
    [CRMCollateralMethod.COMPREHENSIVE, CRMCollateralMethod.SIMPLE],
    ids=["fccm", "fcsm"],
)
def test_s_trea_is_priced_as_if_irb_permission_had_not_been_granted(
    method: CRMCollateralMethod,
) -> None:
    """Art. 92(3A)(b)(ii), literally: with the election on, a modelled row's S-TREA
    leg equals what the same portfolio gives that row with no IRB permission at
    all — the row then takes the SA path end to end. Every modelled leg but the
    mixed pools' A-IRB rows (M1, M2), whose pools' cash S-TREA allocates as the IRB
    run did. The over-collateralised leg C2 is in: E* 0 in both runs. The floored
    commitment with a life policy, L2, is in: its policy re-weights 25% of its
    4,000,000 Art. 111 value in both runs. The defaulted commitments D1 / D2 are
    in: their Art. 127(1) coverage is tested on the SA outstanding amount in both
    runs, so both weigh them 150%. The defaulted loan with Comprehensive-Method
    cash, D3, is in, pinned at 570,000 in both runs: its coverage is tested on the
    item's outstanding amount before CRM (12%), not on its E* plus provision (24%).
    The pooled-cash legs A2 / Q2 / A3 are in: their cash reaches the S-TREA E* as
    it reaches an SA run's, under either method. Under the Simple Method the netted
    leg N1 matches on ``sa_rwa`` but not on its exposure value (module docstring):
    that one cell is pinned at its own figures, 1,000,000 against 600,000.

    D4 (its own book) is not an as-if-no-IRB leg. The IRB run splits the guaranteed
    item on its IRB basis (gross of the provision) and an SA run on its net
    exposure value, so the legs' values differ (a residual of the guarantee split,
    "Known residuals" in ``docs/specifications/basel31/output-floor.md``); and an SA
    run tests the remainder's Art. 127(1) coverage on an amount that mixes the
    item's unsplit ``ead_gross`` with the leg's split ``provision_deducted`` (20.4%
    -> 100%), which is the SA engine's own residual, not the Art. 127(1) reading —
    the item's 19% -> 150%. D4 is pinned at its own figures instead
    (``test_art_127_tests_a_guarantee_split_defaulted_leg_on_the_whole_item``)."""
    # Arrange
    bundle = build_p1_474_raw_bundle()
    sa_only = CalculationConfig.basel_3_1(
        reporting_date=REPORTING_DATE,
        permission_mode=PermissionMode.STANDARDISED,
        crm_collateral_method=method,
    )
    # Act — the mixed pools' A-IRB rows are excluded: S-TREA keeps the IRB run's
    # allocation of those pools' cash (test_a_mixed_pool_counts_its_pledge_once and
    # test_a_counterparty_pledge_in_a_mixed_pool_counts_once_in_s_trea).
    modelled = _run(method).ledger.filter(
        (pl.col("approach_applied") != "standardised")
        & ~pl.col("exposure_reference").is_in([_M1_UNDRAWN, _M2_UNDRAWN])
    )
    standardised = (
        PipelineOrchestrator()
        .run_with_data(dataclasses.replace(bundle, model_permissions=None), sa_only)
        .results.collect()
    )
    paired = modelled.join(standardised, on="exposure_reference", suffix="_sa_only")
    # Assert
    assert paired.height == modelled.height >= 20, "a modelled leg has no SA-only twin"
    assert {_L2.reference, _D1.reference, _D2.reference, LN_D3} <= set(paired["exposure_reference"])
    assert set(paired["approach_applied_sa_only"]) == {"standardised"}
    (d3,) = paired.filter(pl.col("exposure_reference") == LN_D3).to_dicts()
    assert (d3["sa_rwa"], d3["sa_rwa_sa_only"]) == pytest.approx((570_000.0, 570_000.0))
    simple = method == CRMCollateralMethod.SIMPLE
    netted_by_fcsm = (pl.col("exposure_reference") == LN_N1) & pl.lit(simple)
    same_basis = paired.filter(~netted_by_fcsm)
    assert same_basis["ead_sa_equivalent"].to_list() == pytest.approx(
        same_basis["ead_final_sa_only"].to_list()
    )
    n1_bases = paired.filter(netted_by_fcsm).select("ead_sa_equivalent", "ead_final_sa_only")
    expected_n1 = [pytest.approx((N1_DRAWN, _N1_RECOGNISED))] if simple else []
    assert n1_bases.rows() == expected_n1
    assert paired["sa_rwa"].to_list() == pytest.approx(paired["sa_rwa_sa_only"].to_list())


# =============================================================================
# The output floor and the template that reports it
# =============================================================================

#: The modelled rows' S-TREA legs on the default run (the netted deposit row has no
#: exposure value): Art. 111 bases + recognised CRM. OF 08.01 col 0276 sums these.
_S_TREA_MODELLED = (
    sum(leg.sa_ead * leg.sa_rw for leg in _BASIS_LEGS)
    + (_C1_RECOGNISED + _N1_RECOGNISED) * _CORPORATE_RW
    + _O1_E_STAR * _CORPORATE_RW
    + _L1_RECOGNISED_RWA
    + _L2_RECOGNISED_RWA
    + _T1_RECOGNISED_RWA
    + sum(leg.e_star * leg.sa_rw for leg in _POOLED_LEGS)
    + (_M1_UNDRAWN_UNMITIGATED + _M2_UNDRAWN_UNMITIGATED) * _CORPORATE_RW
    + _C2_E_STAR * _CORPORATE_RW
    + sum(leg.sa_ead * _DEFAULTED_UNDER_COVERED_RW for leg in _DEFAULTED_LEGS)
    + _D3_E_STAR * _DEFAULTED_UNDER_COVERED_RW
)

#: S-TREA is taken over the whole book (P1.367), so the SA rows' own RWA is in it
#: too: the S1 control and M1's and M2's SA loans.
_S_TREA = _S_TREA_MODELLED + (_S1_EAD + _M1_LOAN_E_STAR + _M2_LOAN_E_STAR) * _CORPORATE_RW

#: OF 08.01 col 0275 over the class sheets (the slotting leg reports on the
#: specialised-lending sheet): the same legs' SA exposure values. The Art. 232
#: legs keep their full value (L2's is its Art. 111 value); only their weight moves.
_C0275 = (
    sum(leg.sa_ead for leg in _BASIS_LEGS)
    + _C1_RECOGNISED
    + _N1_RECOGNISED
    + _O1_E_STAR
    + L1_DRAWN
    + _L2.sa_ead
    + T1_DRAWN
    + sum(leg.e_star for leg in _POOLED_LEGS)
    + _M1_UNDRAWN_UNMITIGATED
    + _M2_UNDRAWN_UNMITIGATED
    + _C2_E_STAR
    + sum(leg.sa_ead for leg in _DEFAULTED_LEGS)
    + _D3_E_STAR
)


def test_s_trea_is_the_sum_of_the_sa_exposure_value_legs() -> None:
    # Act
    run = _run()
    # Assert
    assert run.s_trea == pytest.approx(_S_TREA)


def test_of_08_01_col_0275_reports_the_sa_exposure_value() -> None:
    """Annex II col 0275: "Article 111 ... Exposure value shall be provided after
    taking into account value adjustments, all credit risk mitigants and conversion
    factors" — summed over the class sheets, never the IRB ``ead_final``."""
    # Arrange
    sheets = c08_class_sheets(_run().of08_01)
    assert sheets, "OF 08.01 produced no class sheet"
    # Act
    c0275 = sum(_cell(sheet, "0275") for sheet in sheets.values())
    c0276 = sum(_cell(sheet, "0276") for sheet in sheets.values())
    # Assert
    assert c0275 == pytest.approx(_C0275)
    assert c0276 == pytest.approx(_S_TREA_MODELLED)


def _cell(sheet: pl.DataFrame, col_ref: str) -> float:
    (value,) = sheet.filter(pl.col("row_ref") == "0010")[col_ref].to_list()
    return float(value)


# =============================================================================
# CRR: no output floor, nothing minted
# =============================================================================


def test_crr_mints_no_sa_equivalent_exposure_value() -> None:
    """CRR Art. 92(3) has no S-TREA, so neither carrier exists on a CRR run."""
    # Arrange
    config = CalculationConfig.crr(
        reporting_date=REPORTING_DATE, permission_mode=PermissionMode.IRB
    )
    # Act
    ledger = PipelineOrchestrator().run_with_data(build_p1_474_raw_bundle(), config).results
    # Assert
    names = ledger.collect_schema().names()
    assert "ead_sa_equivalent" not in names
    assert "sa_rwa" not in names
