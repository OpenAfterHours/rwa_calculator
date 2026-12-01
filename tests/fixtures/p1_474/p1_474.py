"""
P1.474 — the S-TREA leg of an IRB / slotting row is priced on its SA exposure value.

Pipeline position:
    fixture-builder output -> PipelineOrchestrator (Basel 3.1, PermissionMode.IRB)
    -> CRM stage (``engine/crm/sa_equivalent.py``) -> SA calculator
    (``calculate_unified``: ``sa_rwa``) -> output floor / OF 08.01 cols 0275-0276

Key responsibilities:
- Provide ONE ``build_p1_474_raw_bundle`` holding every leg below but D4, each on
  its own counterparty so no leg's collateral, provision or netting pool reaches
  another; D4 is ``build_p1_474_guarantee_split_bundle`` (why, below the inventory).
- Give every MOVING leg an SA exposure value that differs from its IRB exposure
  value by construction (LESSONS C2 / C11), and carry one SA control leg whose
  S-TREA basis is its own exposure value before and after the change.

PS1/26 Art. 92(3A)(b)(ii) computes S-TREA "as if permission to use ... the IRB
Approach has not been granted", so each modelled row's SA-equivalent is priced on
the Art. 111(1) exposure value: the accounting value after specific credit risk
adjustments, plus nominal after specific credit risk adjustments x the Table A1
factor — with SA credit risk mitigation where the firm recognises it (Art. 108(1),
111(3), 191A; the ``OutputFloorConfig.recognise_sa_funded_crm`` election).

Leg inventory (every SA risk weight is the unrated corporate 100% of PS1/26
Art. 122(2), or the regulatory retail 75% of Art. 123(3) for the QRRE leg):

    A1  A-IRB revolving commitment, limit 10,000,000, Table A1 Row 5 (40%), own CCF
        10% -> floored at 50% of the SA factor (Art. 166D(5)(a)) = 20%.
        IRB EAD 2,000,000; SA exposure value 4,000,000.          (RWA-increasing)
    Q1  A-IRB QRRE line, limit 50,000, unconditionally cancellable (Row 7, 10%),
        own CCF 60%. IRB EAD 30,000; SA exposure value 5,000.     (RWA-reducing)
    P1  F-IRB loan drawn 1,000,000 with a 100,000 specific provision. IRB EAD is
        gross (Art. 166A(2)): 1,000,000; SA exposure value 900,000. (RWA-reducing)
    C1  F-IRB loan drawn 1,000,000 with 500,000 GBP cash collateral. IRB EAD
        1,000,000; SA E* 500,000 under the Comprehensive Method when the firm
        recognises SA funded CRM in S-TREA, 1,000,000 when it does not.
    N1  F-IRB loan drawn 1,000,000 netted against a 400,000 deposit under one
        on-balance-sheet netting agreement (Art. 195 / 219, cash collateral).
        IRB EAD 1,000,000; SA E* 600,000 when CRM is recognised.
    R1  F-IRB revolving purchased-receivables commitment, limit 1,000,000, Table
        A1 Row 2 (FRC, 100%). The IRB carrier is the Art. 166A(5) 40%: IRB EAD
        400,000; SA exposure value 1,000,000.                       (RWA-increasing)
    S1  SA control: an unrated obligor (no internal rating -> SA), drawn
        1,000,000 with a 100,000 specific provision -> SA EAD 900,000 before and
        after the change.
    O1  F-IRB undrawn commitment, limit 1,000,000, Table A1 Row 5 (OC, 40%), with
        300,000 GBP cash pledged at FACILITY level. IRB EAD 400,000 (Art. 166C(1)
        takes the SA factor; collateral never reduces an F-IRB EAD). Under the
        Comprehensive Method the collateral nets BEFORE the factor (Art. 223(4)(a):
        E is 100% of the nominal; Art. 228(1): the factor applies to E*), so SA E*
        = (1,000,000 - 300,000) x 40% = 280,000 when CRM is recognised — not
        max(0, 400,000 - 300,000) = 100,000, which nets after the factor.
    O2  F-IRB facility, limit 1,000,000 (OC, 40%), one child loan drawn 100,000,
        and a 230,000 specific provision pledged at FACILITY level — more than the
        drawn amount. The facility pro-rata (weight drawn + nominal x SA factor:
        100,000 and 900,000 x 40% = 360,000) gives the loan 50,000 and the undrawn
        row 180,000, so the undrawn row's provision reduces its NOMINAL (Art.
        111(1)(b)(i)): SA exposure values 50,000 and (900,000 - 180,000) x 40% =
        288,000 against IRB EADs 100,000 and 360,000.             (RWA-reducing)
    L1  F-IRB loan drawn 1,000,000 with a life insurance policy of surrender value
        400,000 GBP from an insurer whose senior unsecured SA weight is 50%. Art.
        232(2)(a)/(3)(b) gives the covered part 35% where the firm recognises SA
        funded CRM in S-TREA: 0.4 x 35% + 0.6 x 100% = 74% -> 740,000; unmitigated
        1,000,000. Never an exposure value reduction (it is not Art. 197 collateral).
    L2  A-IRB revolving commitment as A1 (limit 10,000,000, OC 40%, own CCF 10% ->
        IRB EAD 2,000,000; Art. 111 value 4,000,000) with a life policy of surrender
        value 1,000,000 GBP from a 50% insurer, pledged at FACILITY level. Its two
        bases differ, so it is the leg that tells which value an Art. 232 route
        takes its covered share of: of the Art. 111 value, 1,000,000 / 4,000,000 =
        25% at 35% -> 0.25 x 35% + 0.75 x 100% = 83.75% -> 3,350,000 where the firm
        recognises SA funded CRM in S-TREA (an SA-only run gives the same); of the
        IRB EAD, 50% -> 67.5% x 4,000,000 = 2,700,000, understating S-TREA by
        650,000. Unmitigated: 4,000,000.
    T1  Slotting object-finance loan drawn 1,000,000 with a 400,000 GBP cash deposit
        held by a CQS 2 third-party institution (Art. 232(1)). Its SA weight is the
        object-finance 100% of Art. 122B(2)(a); the covered part takes the holder's
        Art. 120 CQS 2 weight of 30% where CRM is recognised: 0.4 x 30% + 0.6 x
        100% = 72% -> 720,000; unmitigated 1,000,000. Slotting only: on an F-IRB /
        A-IRB row ``engine/crm/third_party_deposit.py`` zeroes the deposit value
        upstream, so S-TREA never recognises a third-party deposit there.
    A2  A-IRB revolving commitment as A1 (limit 10,000,000, OC 40%, own CCF 10% ->
        IRB EAD 2,000,000), its modelled LGD standing, with 1,000,000 GBP cash
        pledged UNFLAGGED at FACILITY level. The A-IRB pool gate gives that cash to
        no row (the facility has no non-A-IRB-pool member). An SA run gives it to
        the commitment: Comprehensive E* = (10,000,000 - 1,000,000) x 40% =
        3,600,000; Simple: 4,000,000 with 1,000,000 at 0% -> RWA 3,000,000.
    Q2  A-IRB QRRE line as Q1 (limit 50,000, LR 10%, own CCF 60% -> IRB EAD
        30,000) with 20,000 GBP cash pledged unflagged at FACILITY level.
        Comprehensive E* = (50,000 - 20,000) x 10% = 3,000 -> RWA 2,250 at 75%;
        Simple: the cash exceeds the 5,000 exposure value, so it is all at 0%.
    A3  A-IRB revolving commitment as A1 with 1,000,000 GBP cash pledged unflagged
        at COUNTERPARTY level, its only row the commitment: as A2 under both methods.
    M1  A MIXED pool. A-IRB facility, limit 2,000,000 (OC 40%, own CCF 10%), with
        one child loan drawn 1,000,000 booked in a book the A-IRB permission
        excludes (so the loan is SA) and 400,000 GBP cash pledged unflagged at
        FACILITY level. The IRB run's gated allocation gives all the cash to the
        SA loan (its own E* 600,000) and none to the A-IRB undrawn row, whose
        S-TREA leg is therefore 1,000,000 x 40% = 400,000: the pledge is counted
        once. An SA run shares it pro rata (200,000 each: 800,000 and 320,000), a
        different but equally conserving allocation; topping the undrawn row up
        to its pro-rata share as well would count 200,000 of the cash twice.
    M2  M1's COUNTERPARTY-level twin. A-IRB commitment, limit 2,000,000 (OC 40%,
        own CCF 10% -> IRB EAD 400,000), and a standalone loan drawn 1,000,000 in
        the excluded book (so SA), with 400,000 GBP cash pledged unflagged to the
        COUNTERPARTY. The gated allocation shares counterparty-level cash over the
        pool's non-A-IRB members only, so the SA loan takes all of it (E* 600,000)
        and the A-IRB row's S-TREA leg is unmitigated: 2,000,000 x 40% = 800,000.
        S-TREA for the pool is (1,000,000 + 800,000 - 400,000) x 100% = 1,400,000.
        Giving the A-IRB row its counterparty pro-rata share as well (400,000 x
        2,000,000 / 3,000,000 = 266,667) would count that much of the cash twice
        (pool S-TREA 1,293,333.33).
    C2  F-IRB loan drawn 1,000,000 with 1,500,000 GBP cash: OVER-collateralised.
        IRB EAD 1,000,000 (and LGD* 0, Art. 230). The Comprehensive Method's E* is
        max(0, 1,000,000 - 1,500,000) = 0 (Art. 223(5)), never negative; the
        Simple Method keeps the 1,000,000 exposure value and weights all of it at
        the cash's 0% (Art. 222(4)). Unmitigated: 1,000,000.
    D1  F-IRB DEFAULTED undrawn commitment, limit 1,000,000 (OC, 40%), with an
        85,000 specific provision pledged at FACILITY level, all of it on the
        nominal. IRB EAD 400,000 (Art. 166C(1); gross, Art. 166A(2)); Art. 111
        value (1,000,000 - 85,000) x 40% = 366,000. The Art. 127(1) test reads
        "20% of the outstanding amount of the item", and an SA row's outstanding
        amount is its pre-CRM exposure value with its specific credit risk
        adjustments added back: 366,000 + 85,000 = 451,000 -> 18.8% -> 150% ->
        sa_rwa 549,000, as an SA-only run gives it. Taken on the IRB EAD instead,
        85,000 / 400,000 = 21.25% -> 100% -> 366,000, understating S-TREA by
        183,000.                                                   (RWA-increasing)
    D2  A-IRB DEFAULTED commitment, limit 1,000,000 (OC, 40%), own CCF 10% ->
        floored at 20% (Art. 166D(5)(a)), with a 50,000 facility-level specific
        provision. IRB EAD 200,000; Art. 111 value (1,000,000 - 50,000) x 40% =
        380,000. Art. 127(1) on the SA basis: 50,000 / 430,000 = 11.6% -> 150% ->
        570,000; on the IRB EAD 50,000 / 200,000 = 25% -> 100% -> 380,000, an
        understatement of 190,000.                                  (RWA-increasing)
    D3  F-IRB DEFAULTED loan drawn 1,000,000 with a 120,000 specific provision and
        500,000 GBP cash (Comprehensive Method, the election at its default). IRB
        EAD 1,000,000 (gross, Art. 166A(2)); Art. 111 value 880,000; S-TREA E*
        880,000 - 500,000 = 380,000. Art. 127(1) tests the provision against the
        outstanding amount of the item BEFORE CRM: 120,000 / 1,000,000 = 12% ->
        150% -> sa_rwa 570,000, as an SA-only run gives it. A denominator built on
        the POST-CRM value (E* + provision = 500,000 -> 24% -> 100%) would give
        380,000, understating S-TREA by 190,000.                   (RWA-increasing)
    D4  (its OWN bundle, ``build_p1_474_guarantee_split_bundle``; see below)
        F-IRB DEFAULTED loan drawn 1,000,000 with a 190,000 specific provision and
        a 300,000 guarantee from a CQS 2 corporate (Art. 122(1): 50%). The IRB run
        splits it on the gross 1,000,000 (Art. 166A(2)): a guaranteed leg of 30%
        and a remainder of 70%, whose Art. 111 values are 243,000 and 567,000.
        Art. 127(1) reads "the outstanding amount of the item or facility", so the
        remainder's coverage is the WHOLE item's: 190,000 / 1,000,000 = 19% ->
        150% -> sa_rwa 567,000 x 150% = 850,500; the guaranteed leg takes the
        guarantor's 50% -> 121,500. A denominator taken on the leg alone (567,000
        + 190,000 = 757,000 -> 25.1% -> 100%) would give 567,000. Not an
        as-if-no-IRB leg: an SA-only run splits the item on its net 810,000 and
        tests the remainder on an amount that mixes the unsplit ``ead_gross`` with
        the split ``provision_deducted`` (20.4% -> 100%; "Known residuals" in
        ``docs/specifications/basel31/output-floor.md``).          (RWA-increasing)

D4 is kept out of ``build_p1_474_raw_bundle``, the registered ``s-trea-basis``
book, on purpose. A guarantee split leaves the item's whole specific provision on
EVERY leg (``provision_allocated`` 190,000 on the guaranteed leg and on the
remainder), and the Art. 159 EL comparison (``engine/aggregator/_el_summary.py``)
and C 08.03 col 0110 sum it per row, so the item's provision is counted twice
(measured 2026-12-01 on main and on this change alike). In the registered book that
pre-existing double count would turn its IRB Tier 2 credit (OF-ADJ +919,853.90)
into a figure the defect decides, and bank it into the new goldens and the
register. D4 therefore runs on its own two-leg book, where the floor numbers it is
pinned on (its legs' S-TREA) do not read the EL comparison.

References:
- PRA PS1/26 Art. 92(3A)(b)(ii) (ps126app1.pdf p.15)
- PRA PS1/26 Art. 111(1)(a)-(b), 111(3), Table A1 Rows 2, 5, 7 (pp.29-32)
- PRA PS1/26 Art. 166A(2), 166A(5), 166C(1), 166D(1), 166D(5)(a) (pp.117-120)
- PRA PS1/26 Art. 108(1), 191A(1)-(2) (pp.19, 167)
- PRA PS1/26 Art. 223(4)(a), 223(5), 228(1) (pp.201-202, 208): E*, then the factor
- PRA PS1/26 Art. 232(1)-(3) (pp.211-212); Art. 122B(2)(a) (p.46); Art. 120 Table 3
- PRA PS1/26 Art. 127(1) (p.59): 150% / 100% by specific-CRA coverage of the item
"""

from __future__ import annotations

from datetime import date

import polars as pl

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COLLATERAL_SCHEMA,
    COUNTERPARTY_SCHEMA,
    FACILITY_MAPPING_SCHEMA,
    FACILITY_SCHEMA,
    GUARANTEE_SCHEMA,
    LOAN_SCHEMA,
    MODEL_PERMISSIONS_SCHEMA,
    PROVISION_SCHEMA,
    RATINGS_SCHEMA,
    SPECIALISED_LENDING_SCHEMA,
)
from rwa_calc.domain.enums import CRMCollateralMethod, PermissionMode
from tests.fixtures.raw_bundle import make_raw_bundle

REPORTING_DATE = date(2027, 6, 30)
#: The prior reference date of the registered run's C 08.04 opening balance
#: (``tests/acceptance/reporting/test_supervisory_validations.py``): the first
#: Basel 3.1 reporting date, after every leg's value date.
PRIOR_REPORTING_DATE = date(2027, 1, 1)
#: The CRR run's reference dates (the registered ``crr/s-trea-basis`` run): the
#: last CRR reporting date and its half-year prior, both after every value date.
CRR_REPORTING_DATE = date(2026, 12, 31)
CRR_PRIOR_REPORTING_DATE = date(2026, 6, 30)
VALUE_DATE = date(2026, 1, 1)
MATURITY_DATE = date(2030, 1, 1)

#: Model ids: one F-IRB corporate model, one A-IRB model for corporate and QRRE,
#: one slotting model for specialised lending.
MODEL_FIRB = "P1474_FIRB"
MODEL_AIRB = "P1474_AIRB"
MODEL_SLOTTING = "P1474_SLOTTING"

# --- Leg A1: A-IRB revolving commitment, own CCF below the SA factor ----------
CP_A1 = "P1474_CP_A1"
FAC_A1 = "P1474_FAC_A1"
A1_LIMIT = 10_000_000.0
A1_CCF_MODELLED = 0.10

# --- Leg Q1: A-IRB QRRE line, own CCF above the SA factor --------------------
CP_Q1 = "P1474_CP_Q1"
FAC_Q1 = "P1474_FAC_Q1"
Q1_LIMIT = 50_000.0
Q1_CCF_MODELLED = 0.60

# --- Leg P1: F-IRB drawn loan with a specific provision ----------------------
CP_P1 = "P1474_CP_P1"
LN_P1 = "P1474_LN_P1"
P1_DRAWN = 1_000_000.0
P1_PROVISION = 100_000.0

# --- Leg C1: F-IRB drawn loan with cash collateral ---------------------------
CP_C1 = "P1474_CP_C1"
LN_C1 = "P1474_LN_C1"
C1_DRAWN = 1_000_000.0
C1_CASH = 500_000.0

# --- Leg N1: F-IRB loan netted against a deposit -----------------------------
CP_N1 = "P1474_CP_N1"
LN_N1 = "P1474_LN_N1"
LN_N1_DEPOSIT = "P1474_LN_N1_DEP"
N1_DRAWN = 1_000_000.0
N1_DEPOSIT = 400_000.0
N1_AGREEMENT = "P1474_NETTING_N1"

# --- Leg R1: F-IRB revolving purchased-receivables commitment ----------------
CP_R1 = "P1474_CP_R1"
FAC_R1 = "P1474_FAC_R1"
R1_LIMIT = 1_000_000.0

# --- Leg S1: SA control ------------------------------------------------------
CP_S1 = "P1474_CP_S1"
LN_S1 = "P1474_LN_S1"
S1_DRAWN = 1_000_000.0
S1_PROVISION = 100_000.0

# --- Leg O1: F-IRB undrawn commitment with facility-level cash ---------------
CP_O1 = "P1474_CP_O1"
FAC_O1 = "P1474_FAC_O1"
O1_LIMIT = 1_000_000.0
O1_CASH = 300_000.0

# --- Leg O2: F-IRB facility whose provision exceeds its drawn amount --------
CP_O2 = "P1474_CP_O2"
FAC_O2 = "P1474_FAC_O2"
LN_O2 = "P1474_LN_O2"
O2_LIMIT = 1_000_000.0
O2_DRAWN = 100_000.0
O2_PROVISION = 230_000.0

# --- Leg L1: F-IRB loan with an Art. 232 life insurance policy --------------
CP_L1 = "P1474_CP_L1"
LN_L1 = "P1474_LN_L1"
L1_DRAWN = 1_000_000.0
L1_SURRENDER_VALUE = 400_000.0
L1_INSURER_RW = 0.50

# --- Leg L2: A-IRB commitment (own CCF floored) with a facility-level life policy
CP_L2 = "P1474_CP_L2"
FAC_L2 = "P1474_FAC_L2"
L2_SURRENDER_VALUE = 1_000_000.0
L2_INSURER_RW = 0.50

# --- Leg T1: slotting loan with a third-party deposit ------------------------
CP_T1 = "P1474_CP_T1"
LN_T1 = "P1474_LN_T1"
T1_DRAWN = 1_000_000.0
T1_DEPOSIT = 400_000.0
T1_HOLDER = "P1474_BANK_T1"
T1_HOLDER_CQS = 2

# --- Legs A2 / Q2 / A3: A-IRB rows with unflagged pooled cash ----------------
CP_A2 = "P1474_CP_A2"
FAC_A2 = "P1474_FAC_A2"
A2_CASH = 1_000_000.0
CP_Q2 = "P1474_CP_Q2"
FAC_Q2 = "P1474_FAC_Q2"
Q2_CASH = 20_000.0
CP_A3 = "P1474_CP_A3"
FAC_A3 = "P1474_FAC_A3"
A3_CASH = 1_000_000.0

# --- Leg M1: a pool mixing a modelled A-IRB row with an SA row ---------------
CP_M1 = "P1474_CP_M1"
FAC_M1 = "P1474_FAC_M1"
LN_M1 = "P1474_LN_M1"
M1_LIMIT = 2_000_000.0
M1_DRAWN = 1_000_000.0
M1_CASH = 400_000.0
#: The book the M1 model's A-IRB permission excludes, so LN_M1 routes SA.
M1_SA_BOOK = "P1474_SA_BOOK"
MODEL_AIRB_M1 = "P1474_AIRB_M1"

# --- Leg M2: M1's counterparty-level twin -------------------------------------
CP_M2 = "P1474_CP_M2"
FAC_M2 = "P1474_FAC_M2"
LN_M2 = "P1474_LN_M2"
M2_LIMIT = 2_000_000.0
M2_DRAWN = 1_000_000.0
M2_CASH = 400_000.0

# --- Leg C2: F-IRB loan whose cash exceeds it --------------------------------
CP_C2 = "P1474_CP_C2"
LN_C2 = "P1474_LN_C2"
C2_DRAWN = 1_000_000.0
C2_CASH = 1_500_000.0

# --- Legs D1 / D2: defaulted commitments with a provision on the nominal -----
CP_D1 = "P1474_CP_D1"
FAC_D1 = "P1474_FAC_D1"
D1_LIMIT = 1_000_000.0
D1_PROVISION = 85_000.0
CP_D2 = "P1474_CP_D2"
FAC_D2 = "P1474_FAC_D2"
D2_LIMIT = 1_000_000.0
D2_PROVISION = 50_000.0

# --- Leg D3: defaulted, provisioned F-IRB loan with Comprehensive-Method cash -
CP_D3 = "P1474_CP_D3"
LN_D3 = "P1474_LN_D3"
D3_DRAWN = 1_000_000.0
D3_PROVISION = 120_000.0
D3_CASH = 500_000.0

# --- Leg D4: defaulted, provisioned F-IRB loan split by a guarantee ----------
CP_D4 = "P1474_CP_D4"
LN_D4 = "P1474_LN_D4"
D4_DRAWN = 1_000_000.0
D4_PROVISION = 190_000.0
D4_GUARANTEE = 300_000.0
#: The guarantor: an externally rated CQS 2 corporate (PS1/26 Art. 122(1): 50%).
CP_D4_GUARANTOR = "P1474_CP_D4_GUARANTOR"
D4_GUARANTOR_CQS = 2

#: The obligors in default (PS1/26 Art. 178): Art. 127 weights their S-TREA legs.
_DEFAULTED_OBLIGORS = (CP_D1, CP_D2, CP_D3)

#: Every corporate obligor that should route F-IRB (revenue above the PS1/26
#: Art. 147A large-corporate threshold, so A-IRB is not available to it).
_FIRB_CORPORATES = (
    CP_P1,
    CP_C1,
    CP_N1,
    CP_R1,
    CP_O1,
    CP_O2,
    CP_L1,
    CP_C2,
    CP_D1,
    CP_D3,
)


def build_p1_474_raw_bundle() -> RawDataBundle:
    """Return the P1.474 RawDataBundle carrying every leg of the module docstring.

    Legs A1, Q1, P1, C1, N1, R1, S1, O1, O2, L1, L2, T1, A2, Q2, A3, M1, M2, C2, D1,
    D2 and D3 (D4 is ``build_p1_474_guarantee_split_bundle``);
    see the module docstring for each leg's IRB and SA exposure value.
    """
    return make_raw_bundle(
        counterparties=_counterparties(),
        facilities=_facilities(),
        loans=_loans(),
        facility_mappings=_facility_mappings(),
        collateral=_collateral(),
        provisions=_provisions(),
        ratings=_ratings(),
        model_permissions=_model_permissions(),
        specialised_lending=_specialised_lending(),
    )


def build_p1_474_guarantee_split_bundle() -> RawDataBundle:
    """Return leg D4 alone: a defaulted, provisioned F-IRB loan split by a guarantee.

    Its own book, not ``build_p1_474_raw_bundle``'s (module docstring: the
    guarantee split's per-leg provision would otherwise be counted twice in the
    registered book's EL comparison). Run it on ``p1_474_config``.
    """
    counterparties = [
        _corporate(CP_D4, 1_000_000_000.0),
        _corporate(CP_D4_GUARANTOR, 1_000_000_000.0),
    ]
    provisions = [
        {
            "provision_reference": f"P1474_PRV_{LN_D4}",
            "provision_type": "scra",
            "ifrs9_stage": 3,
            "currency": "GBP",
            "amount": D4_PROVISION,
            "as_of_date": REPORTING_DATE,
            "beneficiary_type": "loan",
            "beneficiary_reference": LN_D4,
        }
    ]
    guarantees = [
        {
            "guarantee_reference": "P1474_GTE_D4",
            "guarantee_type": "corporate_guarantee",
            "guarantor": CP_D4_GUARANTOR,
            "currency": "GBP",
            "maturity_date": MATURITY_DATE,
            "amount_covered": D4_GUARANTEE,
            "beneficiary_type": "loan",
            "beneficiary_reference": LN_D4,
        }
    ]
    ratings = [
        # The obligor: in default, PD 100% (Art. 160(3)), on the F-IRB model.
        {
            "rating_reference": f"P1474_RTG_{CP_D4}",
            "counterparty_reference": CP_D4,
            "rating_type": "internal",
            "rating_agency": "internal",
            "rating_value": "D",
            "pd": 1.0,
            "rating_date": date(2027, 3, 31),
            "is_solicited": True,
            "model_id": MODEL_FIRB,
        },
        # The guarantor: an external CQS 2 rating and no internal one.
        {
            "rating_reference": f"P1474_RTG_{CP_D4_GUARANTOR}",
            "counterparty_reference": CP_D4_GUARANTOR,
            "rating_type": "external",
            "rating_agency": "S&P",
            "rating_value": "A",
            "cqs": D4_GUARANTOR_CQS,
            "rating_date": date(2027, 3, 31),
            "is_solicited": True,
        },
    ]
    return make_raw_bundle(
        counterparties=pl.DataFrame(counterparties, schema=dtypes_of(COUNTERPARTY_SCHEMA)),
        loans=pl.DataFrame([_loan(LN_D4, CP_D4, D4_DRAWN)], schema=dtypes_of(LOAN_SCHEMA)),
        guarantees=pl.DataFrame(guarantees, schema=dtypes_of(GUARANTEE_SCHEMA)),
        provisions=pl.DataFrame(provisions, schema=dtypes_of(PROVISION_SCHEMA)),
        ratings=pl.DataFrame(ratings, schema=dtypes_of(RATINGS_SCHEMA)),
        model_permissions=_model_permissions(),
    )


def p1_474_config(
    crm_collateral_method: CRMCollateralMethod = CRMCollateralMethod.COMPREHENSIVE,
) -> CalculationConfig:
    """Return the Basel 3.1 IRB-permission config every leg above is derived on.

    The one config both the acceptance test and the registered supervisory run
    use (``RUNS``, portfolio ``s-trea-basis``), so the register evaluates the
    ledger the acceptance test pins rather than a clone of it (LESSONS B5, third
    form: registered, wrong config). The firm's SA CRM method is the only knob;
    the S-TREA election keeps its default.
    """
    return CalculationConfig.basel_3_1(
        reporting_date=REPORTING_DATE,
        permission_mode=PermissionMode.IRB,
        crm_collateral_method=crm_collateral_method,
    )


def p1_474_prior_config() -> CalculationConfig:
    """Return ``p1_474_config`` at the prior reference date, for C 08.04's flows."""
    return CalculationConfig.basel_3_1(
        reporting_date=PRIOR_REPORTING_DATE,
        permission_mode=PermissionMode.IRB,
    )


def p1_474_crr_config() -> CalculationConfig:
    """Return the CRR IRB-permission config of the registered ``crr/s-trea-basis`` run.

    CRR Art. 92(3) has no S-TREA, so no leg above is re-priced under it. The run
    exists for the reporting half of P1.474 that applies in both regimes: the
    provisioned IRB legs (P1, O2) are the only registered CRR IRB rows with a
    specific credit risk adjustment, so they are what lights C 08.03 col 0110 on a
    CRR return with the "(-)" sign the EBA rule ``v10306_s`` requires.
    """
    return CalculationConfig.crr(
        reporting_date=CRR_REPORTING_DATE,
        permission_mode=PermissionMode.IRB,
    )


def p1_474_crr_prior_config() -> CalculationConfig:
    """Return ``p1_474_crr_config`` at the prior reference date, for C 08.04's flows."""
    return CalculationConfig.crr(
        reporting_date=CRR_PRIOR_REPORTING_DATE,
        permission_mode=PermissionMode.IRB,
    )


def _corporate(counterparty_reference: str, annual_revenue: float) -> dict[str, object]:
    return {
        "counterparty_reference": counterparty_reference,
        "counterparty_name": counterparty_reference,
        "entity_type": "corporate",
        "country_code": "GB",
        # D1-D4: obligors in default (PS1/26 Art. 178), so Art. 127 weights
        # their S-TREA legs.
        "default_status": counterparty_reference in (*_DEFAULTED_OBLIGORS, CP_D4),
        "apply_fi_scalar": False,
        "is_financial_sector_entity": False,
        "annual_revenue": annual_revenue,
    }


def _counterparties() -> pl.DataFrame:
    rows = [
        # A-IRB corporate: revenue below the Art. 147A large-corporate threshold
        # and above the SME threshold, so the SA weight is the plain 100%.
        *(
            _corporate(cp, 100_000_000.0)
            for cp in (CP_A1, CP_A2, CP_A3, CP_M1, CP_M2, CP_L2, CP_D2)
        ),
        *(_corporate(cp, 1_000_000_000.0) for cp in _FIRB_CORPORATES),
        _corporate(CP_S1, 1_000_000_000.0),
        *(
            {
                "counterparty_reference": cp,
                "counterparty_name": cp,
                "entity_type": "individual",
                "country_code": "GB",
                "default_status": False,
                "apply_fi_scalar": False,
                "is_managed_as_retail": True,
                "is_natural_person": True,
                "annual_revenue": 0.0,
                "total_assets": 0.0,
            }
            for cp in (CP_Q1, CP_Q2)
        ),
        # T1: routed slotting by the specialised-lending row, a slotting permission
        # and the absence of an internal PD (PS1/26 Art. 153(5)).
        {
            "counterparty_reference": CP_T1,
            "counterparty_name": CP_T1,
            "entity_type": "specialised_lending",
            "country_code": "GB",
            "default_status": False,
            "apply_fi_scalar": False,
            "is_financial_sector_entity": False,
        },
    ]
    return pl.DataFrame(rows, schema=dtypes_of(COUNTERPARTY_SCHEMA))


def _facility(
    facility_reference: str,
    counterparty_reference: str,
    *,
    limit: float,
    risk_type: str,
    product_type: str,
    **extra: object,
) -> dict[str, object]:
    return {
        "facility_reference": facility_reference,
        "counterparty_reference": counterparty_reference,
        "product_type": product_type,
        "book_code": "BANKING",
        "currency": "GBP",
        "value_date": VALUE_DATE,
        "maturity_date": MATURITY_DATE,
        "limit": limit,
        "committed": True,
        "is_revolving": True,
        "seniority": "senior",
        "risk_type": risk_type,
        **extra,
    }


def _airb_commitment(
    facility_reference: str, counterparty_reference: str, limit: float
) -> dict[str, object]:
    """An A-IRB revolving commitment (OC) whose modelled LGD stands (Art. 169A)."""
    return _facility(
        facility_reference,
        counterparty_reference,
        limit=limit,
        risk_type="OC",
        product_type="revolving_credit_facility",
        ccf_modelled=A1_CCF_MODELLED,
        lgd=0.40,
        has_sufficient_collateral_data=True,
    )


def _qrre_line(facility_reference: str, counterparty_reference: str) -> dict[str, object]:
    """An A-IRB QRRE revolver whose own CCF (60%) is above the Table A1 10%."""
    return _facility(
        facility_reference,
        counterparty_reference,
        limit=Q1_LIMIT,
        risk_type="LR",
        product_type="credit_card",
        ccf_modelled=Q1_CCF_MODELLED,
        lgd=0.80,
        has_sufficient_collateral_data=True,
        is_qrre_transactor=False,
        is_secured=False,
    )


def _facilities() -> pl.DataFrame:
    rows = [
        _airb_commitment(FAC_A1, CP_A1, A1_LIMIT),
        _qrre_line(FAC_Q1, CP_Q1),
        _airb_commitment(FAC_A2, CP_A2, A1_LIMIT),
        _qrre_line(FAC_Q2, CP_Q2),
        _airb_commitment(FAC_A3, CP_A3, A1_LIMIT),
        _airb_commitment(FAC_M1, CP_M1, M1_LIMIT),
        _airb_commitment(FAC_M2, CP_M2, M2_LIMIT),
        _airb_commitment(FAC_L2, CP_L2, A1_LIMIT),
        _facility(
            FAC_R1,
            CP_R1,
            limit=R1_LIMIT,
            risk_type="FRC",
            product_type="receivables_purchase_facility",
            is_purchased_receivable_commitment=True,
        ),
        _facility(
            FAC_O1,
            CP_O1,
            limit=O1_LIMIT,
            risk_type="OC",
            product_type="revolving_credit_facility",
        ),
        _facility(
            FAC_O2,
            CP_O2,
            limit=O2_LIMIT,
            risk_type="OC",
            product_type="revolving_credit_facility",
        ),
        # D1: F-IRB, so no own CCF (Art. 166C(1) takes the SA factor).
        _facility(
            FAC_D1,
            CP_D1,
            limit=D1_LIMIT,
            risk_type="OC",
            product_type="revolving_credit_facility",
        ),
        # D2: A-IRB, own CCF 10% floored at 20% (Art. 166D(5)(a)).
        _airb_commitment(FAC_D2, CP_D2, D2_LIMIT),
    ]
    return pl.DataFrame(rows, schema=dtypes_of(FACILITY_SCHEMA))


def _facility_mappings() -> pl.DataFrame:
    """O2's and M1's drawn loans sit under their facilities, so the headroom nets them."""
    rows = [
        {"parent_facility_reference": parent, "child_reference": child, "child_type": "loan"}
        for parent, child in ((FAC_O2, LN_O2), (FAC_M1, LN_M1))
    ]
    return pl.DataFrame(rows, schema=dtypes_of(FACILITY_MAPPING_SCHEMA))


def _loan(
    loan_reference: str,
    counterparty_reference: str,
    drawn_amount: float,
    **extra: object,
) -> dict[str, object]:
    return {
        "loan_reference": loan_reference,
        "counterparty_reference": counterparty_reference,
        "product_type": "term_loan",
        "book_code": "BANKING",
        "currency": "GBP",
        "value_date": VALUE_DATE,
        "maturity_date": MATURITY_DATE,
        "drawn_amount": drawn_amount,
        "interest": 0.0,
        "seniority": "senior",
        **extra,
    }


def _loans() -> pl.DataFrame:
    rows = [
        _loan(LN_P1, CP_P1, P1_DRAWN),
        _loan(LN_C1, CP_C1, C1_DRAWN),
        _loan(LN_N1, CP_N1, N1_DRAWN, netting_agreement_reference=N1_AGREEMENT),
        _loan(
            LN_N1_DEPOSIT,
            CP_N1,
            -N1_DEPOSIT,
            product_type="deposit",
            netting_agreement_reference=N1_AGREEMENT,
        ),
        _loan(LN_S1, CP_S1, S1_DRAWN),
        _loan(LN_O2, CP_O2, O2_DRAWN),
        _loan(LN_L1, CP_L1, L1_DRAWN),
        _loan(LN_T1, CP_T1, T1_DRAWN),
        _loan(LN_M1, CP_M1, M1_DRAWN, book_code=M1_SA_BOOK),
        # M2: under the counterparty, NOT the facility (no mapping row).
        _loan(LN_M2, CP_M2, M2_DRAWN, book_code=M1_SA_BOOK),
        _loan(LN_C2, CP_C2, C2_DRAWN),
        _loan(LN_D3, CP_D3, D3_DRAWN),
    ]
    return pl.DataFrame(rows, schema=dtypes_of(LOAN_SCHEMA))


def _collateral() -> pl.DataFrame:
    rows = [
        *(
            {
                "collateral_reference": f"P1474_COLL_{leg}",
                "collateral_type": "cash",
                "currency": "GBP",
                "market_value": amount,
                "beneficiary_type": "loan",
                "beneficiary_reference": loan,
                "is_eligible_financial_collateral": True,
            }
            # C2: more cash than the loan it secures. D3: cash on a defaulted loan.
            for leg, loan, amount in (
                ("C1", LN_C1, C1_CASH),
                ("C2", LN_C2, C2_CASH),
                ("D3", LN_D3, D3_CASH),
            )
        ),
        # O1: cash pledged to the facility, not to a row; the facility's only row
        # is its undrawn commitment.
        {
            "collateral_reference": "P1474_COLL_O1",
            "collateral_type": "cash",
            "currency": "GBP",
            "market_value": O1_CASH,
            "beneficiary_type": "facility",
            "beneficiary_reference": FAC_O1,
            "is_eligible_financial_collateral": True,
        },
        # L1: Art. 212(2) / 232(2) life policy. GBP, matching the loan, so the
        # Art. 233(3) currency-mismatch reduction does not apply.
        {
            "collateral_reference": "P1474_COLL_L1",
            "collateral_type": "life_insurance",
            "currency": "GBP",
            "market_value": L1_SURRENDER_VALUE,
            "insurer_risk_weight": L1_INSURER_RW,
            "is_eligible_irb_collateral": True,
            "beneficiary_type": "loan",
            "beneficiary_reference": LN_L1,
        },
        # L2: a life policy pledged to the A-IRB commitment's facility, whose only
        # row is the undrawn commitment. GBP, so no Art. 233(3) reduction.
        {
            "collateral_reference": "P1474_COLL_L2",
            "collateral_type": "life_insurance",
            "currency": "GBP",
            "market_value": L2_SURRENDER_VALUE,
            "insurer_risk_weight": L2_INSURER_RW,
            "is_eligible_irb_collateral": True,
            "beneficiary_type": "facility",
            "beneficiary_reference": FAC_L2,
        },
        # T1: Art. 232(1) cash on deposit with a third-party institution; the
        # deposit row's issuer_type / issuer_cqs describe the holder.
        {
            "collateral_reference": "P1474_COLL_T1",
            "collateral_type": "cash",
            "currency": "GBP",
            "market_value": T1_DEPOSIT,
            "issuer_type": "institution",
            "issuer_cqs": T1_HOLDER_CQS,
            "held_by_counterparty_reference": T1_HOLDER,
            "is_eligible_financial_collateral": True,
            "beneficiary_type": "loan",
            "beneficiary_reference": LN_T1,
        },
        # A2 / Q2 / A3 / M1 / M2: unflagged cash (``is_airb_model_collateral``
        # unset) pledged to a facility or counterparty, never to a row.
        *(
            {
                "collateral_reference": f"P1474_COLL_{beneficiary}",
                "collateral_type": "cash",
                "currency": "GBP",
                "market_value": amount,
                "beneficiary_type": beneficiary_type,
                "beneficiary_reference": beneficiary,
                "is_eligible_financial_collateral": True,
            }
            for beneficiary_type, beneficiary, amount in (
                ("facility", FAC_A2, A2_CASH),
                ("facility", FAC_Q2, Q2_CASH),
                ("counterparty", CP_A3, A3_CASH),
                ("facility", FAC_M1, M1_CASH),
                ("counterparty", CP_M2, M2_CASH),
            )
        ),
    ]
    return pl.DataFrame(rows, schema=dtypes_of(COLLATERAL_SCHEMA))


def _provisions() -> pl.DataFrame:
    rows = [
        {
            "provision_reference": f"P1474_PRV_{beneficiary}",
            "provision_type": "scra",
            "ifrs9_stage": 2,
            "currency": "GBP",
            "amount": amount,
            # This booked balance is common to the CRR and Basel 3.1 snapshots,
            # including the earliest C 08.04 opening balance.
            "as_of_date": CRR_PRIOR_REPORTING_DATE,
            "beneficiary_type": beneficiary_type,
            "beneficiary_reference": beneficiary,
        }
        for beneficiary_type, beneficiary, amount in (
            ("loan", LN_P1, P1_PROVISION),
            ("loan", LN_S1, S1_PROVISION),
            # O2: pledged to the facility, shared pro-rata with its undrawn row.
            ("facility", FAC_O2, O2_PROVISION),
            # D1 / D2: each facility's only row is its undrawn commitment, so the
            # whole provision reduces the nominal (Art. 111(1)(b)(i)).
            ("facility", FAC_D1, D1_PROVISION),
            ("facility", FAC_D2, D2_PROVISION),
            # D3: on the drawn loan.
            ("loan", LN_D3, D3_PROVISION),
        )
    ]
    return pl.DataFrame(rows, schema=dtypes_of(PROVISION_SCHEMA))


def _ratings() -> pl.DataFrame:
    rated = (
        [(cp, MODEL_AIRB) for cp in (CP_A1, CP_Q1, CP_A2, CP_Q2, CP_A3, CP_L2, CP_D2)]
        + [(cp, MODEL_AIRB_M1) for cp in (CP_M1, CP_M2)]
        + [(cp, MODEL_FIRB) for cp in _FIRB_CORPORATES]
    )
    rows = [
        {
            "rating_reference": f"P1474_RTG_{cp}",
            "counterparty_reference": cp,
            "rating_type": "internal",
            "rating_agency": "internal",
            "rating_value": "BB",
            "cqs": None,
            # D1-D3 are in default: PD 100% (PS1/26 Art. 160(3) / 163(2)).
            "pd": 1.0 if cp in _DEFAULTED_OBLIGORS else 0.01,
            "rating_date": date(2027, 3, 31),
            "is_solicited": True,
            "model_id": model_id,
        }
        for cp, model_id in rated
    ]
    # T1: a model id and no PD, so only the slotting branch is available.
    rows.append(
        {
            "rating_reference": f"P1474_RTG_{CP_T1}",
            "counterparty_reference": CP_T1,
            "rating_type": "internal",
            "rating_agency": "internal",
            "rating_date": date(2027, 3, 31),
            "is_solicited": True,
            "model_id": MODEL_SLOTTING,
        }
    )
    return pl.DataFrame(rows, schema=dtypes_of(RATINGS_SCHEMA))


def _model_permissions() -> pl.DataFrame:
    rows = [
        {"model_id": MODEL_FIRB, "exposure_class": "corporate", "approach": "foundation_irb"},
        {"model_id": MODEL_AIRB, "exposure_class": "corporate", "approach": "advanced_irb"},
        {"model_id": MODEL_AIRB, "exposure_class": "retail_qrre", "approach": "advanced_irb"},
        {
            "model_id": MODEL_AIRB_M1,
            "exposure_class": "corporate",
            "approach": "advanced_irb",
            "excluded_book_codes": M1_SA_BOOK,
        },
        {
            "model_id": MODEL_SLOTTING,
            "exposure_class": "specialised_lending",
            "approach": "slotting",
        },
    ]
    return pl.DataFrame(rows, schema=dtypes_of(MODEL_PERMISSIONS_SCHEMA))


def _specialised_lending() -> pl.DataFrame:
    """T1: object finance, so its SA weight is the flat 100% of Art. 122B(2)(a)."""
    rows = [
        {
            "counterparty_reference": CP_T1,
            "sl_type": "object_finance",
            "slotting_category": "strong",
            "is_hvcre": False,
        }
    ]
    return pl.DataFrame(rows, schema=dtypes_of(SPECIALISED_LENDING_SCHEMA))
