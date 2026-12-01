"""
P1.458 — a declined guarantor's share is re-sized, not double-charged, end to end.

Pipeline position:
    Loader -> HierarchyResolver -> Classifier -> CRMProcessor (multi-guarantor split)
        -> SA / IRB / slotting guarantee substitution (benefit test + redistribution)
        -> OutputAggregator (Basel 3.1 output floor)

What this pins: when one exposure carries two or more guarantees and some are
declined — the guarantor is rejected under Art. 201 (no risk weight) or its weight
is no better than the obligor's — ``redistribute_non_beneficial`` lets the best
beneficial guarantor absorb the declined guarantor's share, lowest risk weight
first, up to that guarantor's unused protection. Before the fix it moved the
covered amount but never re-sized the exposure that RWEA and EL are computed from
(``ead_final``, the IRB RWEA / EL carriers), so the absorbed amount was charged on
the beneficial leg AND left on the declined leg; and it measured the beneficial
guarantor's spare protection on a mixed basis (nominal protection less post-CCF
covered EAD), over-absorbing on off-balance-sheet rows. Under Basel 3.1 the SA
pass that gives every row its SA-equivalent also ran the redistribution on IRB
rows and moved their covered/uncovered split by the SA benefit test. And on a
real-estate-split exposure the SA benefit test now runs ONCE, against the whole
exposure's unprotected weight, not once per secured / residual part (owner
decision 2026-11-30; ``L_RE`` / ``L_RE5`` below).

The rule (read from the text):
- CRR Art. 193(1): "No exposure in respect of which an institution obtains credit
  risk mitigation shall produce a higher risk-weighted exposure amount or expected
  loss amount than an otherwise identical exposure in respect of which an
  institution has no credit risk mitigation." (legislation.gov.uk article 193.)
- PS1/26 Credit Risk Mitigation (CRR) Part Art. 193(1) is "[Note: Provision left
  blank]"; Art. 193(2A): "an institution may choose to disregard any item of credit
  protection" (ps126app1.pdf p.169-170) — the Basel 3.1 basis of the decline.
- CRR Art. 235(1): ``max{0, E - GA} x r + GA x g`` with E "100 % of its value" for
  an off-balance-sheet item; PS1/26 Art. 235(1)(a)-(c): ``Eg = min{GA, E}`` "prior
  to the application of any applicable conversion factors", ``En = E - Eg`` and the
  blend ``(En rn + Eg rg) / E`` — the parts sum to E, so nothing is charged twice.
  Art. 235(1)(b): "rn = the risk weight of the exposure calculated as if there were
  no unfunded credit protection" — of the exposure, not of one of its RE parts.

Shape (one bundle, one pipeline run per regime, reporting date 2027-02-01, every
exposure GBP 1,000,000, maturity 2030-01-01):
- Borrowers: ``CP_SA`` unrated corporate on the SA (100%, CRR / PS1/26 Art. 122(2));
  ``CP_IRB`` F-IRB corporate, internal PD 1.50%; ``CP_IRB_LO`` F-IRB corporate,
  internal PD 0.05%. Both IRB borrowers are unrated for the SA (SA-equivalent 100%).
  ``CP_SL`` project-finance slotting obligor, category "good" (internal model, no PD).
- Guarantors: ``CP_GC`` corporate CQS 1 (20%), ``CP_GA`` corporate CQS 2 (50%),
  ``CP_GB`` unrated corporate — no Art. 201 eligibility, so no risk weight, always
  declined. (Art. 122 Table 5 / 6 give 20% and 50% in both regimes.)

Hand-calculation. The CRM split pro-rates cover to E on the CCF=100% basis; then
the declined share is absorbed by spare protection (nominal ``original_guarantee_amount``
less the covered ``guarantee_amount``, both on the basis) and every carrier of a
leg is scaled by that leg's new basis share / old basis share, so each leg keeps
its own post-CCF EAD per unit of basis. The unabsorbed part of a declined
guarantor's share stays on its own leg at the obligor's risk weight.

- ``L_SA`` loan, A 500,000 + B 1,000,000: cover 1.5m > E -> scale 2/3, A 333,333.33,
  B 666,666.67, remainder 0. A's spare 166,666.67 absorbs that much of B:
  A 500,000 x 50% + B 500,000 x 100% = 750,000. Before: 916,666.67 (A carried
  500,000 of cover on 333,333.33 of EAD, a 75% blended weight). Unprotected 1,000,000.
- ``F_SA`` undrawn Medium-Risk commitment (50% CCF, CRR Annex I / PS1/26 Table A1),
  same guarantees: A basis 500,000 -> EAD 250,000 x 50% = 125,000; B basis 500,000
  -> EAD 250,000 x 100% = 250,000; total 375,000 against 500,000 unprotected.
  Before: 583,333.33 — ABOVE the unprotected 500,000, an Art. 193(1) breach under CRR.
- ``F_SA_BELOW`` commitment, A 200,000 + B 200,000 (cover below E): A has no spare
  protection, nothing moves: 100,000 x 50% + 100,000 x 100% + 300,000 x 100% =
  450,000. Before: 500,000 (the mixed basis gave A 100,000 of phantom spare).
- ``L_SA_3`` loan, C 800,000 + A 800,000 + B 800,000: scale 1/2.4, each 333,333.33;
  the lowest weight (C) absorbs all of B: C 666,666.67 x 20% + A 333,333.33 x 50% =
  300,000, B leg 0. (Pins the kept greedy allocation: treating B as absent would
  pro-rate C and A 500,000 each, 350,000.) Before: 633,333.33.
- ``L_IRB`` F-IRB loan, A + B as ``L_SA``: A (an SA guarantor, 50% < the obligor's IRB
  weight) absorbs as ``L_SA``. RWEA = 500,000 x 50% + 500,000 x RW_irb; EL = B leg
  only (Art. 161(3) / PS1/26 Art. 235(1A): the SA-covered part carries none) =
  500,000 x PD x LGD. CRR (LGD 45%, scaling 1.06): RW_irb 117.5737%,
  837,868.46, EL 3,375. B31 (LGD 40%): RW_irb 98.5943%, 742,971.45, EL 3,000.
- ``F_IRB`` F-IRB commitment, A + B: the A leg takes the SA CCF (cross-approach,
  50%), the B leg keeps the IRB CCF (CRR 75%; Basel 3.1 F-IRB 50%). Each leg is
  re-sized at its OWN CCF. CRR: A EAD 250,000 x 50% = 125,000; B EAD 375,000 x
  117.5737% = 440,901.34; 565,901.34, EL 2,531.25. B31: A 125,000; B 250,000 x
  98.5943% = 246,485.73; 371,485.73, EL 1,500.
- ``L_IRB_LO`` F-IRB loan (PD 0.05%, IRB weight 23.30% CRR / 19.54% B31), A + B:
  IRB declines A (50% is not lower) and B, so the IRB legs stay as split
  (A 333,333.33, B 666,666.67) and IRB RWEA is the unprotected one. The SA test
  ACCEPTS A, so under Basel 3.1 the SA-equivalent (``sa_rwa``, the S-TREA input) is
  500,000 x 50% + 500,000 x 100% = 750,000 — without moving the IRB legs.
- ``L_SL`` slotting loan, A + B as ``L_SA``: the slotting branch runs the same SA
  substitution (pack Feature ``slotting_guarantee_substitution``, both regimes).
  "good", >= 2.5 years: 90% and EL 0.8% (CRR / PS1/26 Art. 153(5) Table A,
  158(6) Table B). A 500,000 x 50% + B 500,000 x 90% = 700,000 (before 850,000;
  unprotected 900,000); EL on the B leg only (Art. 235(1A)) 500,000 x 0.8% = 4,000.

- ``L_RE`` / ``L_RE5`` loans with residential property (market value 625,000) and
  ONE guarantee from ``CP_G3`` (corporate CQS 3: CRR 100%, Basel 3.1 75%) covering
  3,000,000. The RE splitter runs before the calculators and splits the guarantor
  leg into a property-secured part (CRR Art. 125: 80% x 625,000 = 500,000 at 35%;
  PS1/26 Art. 124F: 55% x 625,000 = 343,750 at 20%) and a residual part at the
  obligor's weight (``L_RE`` borrower ``CP_SA`` 100%; ``L_RE5`` borrower ``CP_RE5``,
  corporate CQS 5, 150%). The guarantor's weight sits between the two parts'
  weights (except CRR ``L_RE``, where 100% equals the residual 100%).
  ONE benefit test covers the whole exposure (owner decision 2026-11-30): PS1/26
  Art. 235(1)(b) "rn = the risk weight of the exposure calculated as if there were
  no unfunded credit protection" — the whole loan's blended weight — and
  Art. 235(1)(a) "Eg, shall equal min{GA, E}" over the whole exposure. Here GA >= E,
  so the guarantee is either recognised on all of E at rg or disregarded
  (Art. 193(2A); under CRR Art. 193(1) makes the decline mandatory when rg is not
  lower):
  - CRR ``L_RE``: rn = (500,000 x 35% + 500,000 x 100%) / E = 67.5% < 100%:
    declined, 675,000 (= unprotected).
  - CRR ``L_RE5``: rn = (500,000 x 35% + 500,000 x 150%) / E = 92.5% < 100%:
    declined, 925,000 (= unprotected). Full recognition would be 1,000,000.
  - Basel 3.1 ``L_RE``: rn = (343,750 x 20% + 656,250 x 100%) / E = 72.5% < 75%:
    declined, 725,000 (= unprotected).
  - Basel 3.1 ``L_RE5``: rn = (343,750 x 20% + 656,250 x 150%) / E = 105.3125% >
    75%: recognised on the whole loan, 1,000,000 x 75% = 750,000 (unprotected
    1,053,125). The secured part takes 75% too: the covered part is the whole
    exposure, not its residual part.
  Two wrong implementations, each killed by a test below. Before P1.458 these
  returned CRR ``L_RE5`` 1,175,000 and Basel 3.1 818,750 on both parents (the
  secured cover moved onto the residual leg, but no ``ead_final`` moved).
  (a) ONE TEST PER RE PART (this item's previous revision): the guarantor declined
  on the secured part and accepted on the residual one gives CRR ``L_RE5``
  675,000, Basel 3.1 560,937.5 on both parents — below the whole-loan figure on
  all three (CRR ``L_RE`` is 675,000 under every reading), killed by ``test_total_rwea_is_the_article_235_blend`` and
  ``test_one_benefit_test_covers_the_whole_re_split_exposure``. (b) THE SAME
  PER-PART TEST WITH THE DECLINED SECURED SHARE ABSORBED BY THE RESIDUAL LEG'S
  SPARE COVER (no per-part grouping): CRR ``L_RE5`` 1,000,000 and Basel 3.1
  750,000 on both — above CRR ``L_RE5``'s and Basel 3.1 ``L_RE``'s unprotected
  amounts, killed by ``test_guaranteed_rwea_never_exceeds_the_unprotected_rwea``
  and by the totals (Basel 3.1 ``L_RE5`` happens to equal the whole-loan 750,000).
- ``L_RE5_EQ``: ``L_RE5`` with the guarantee covering exactly E (1,000,000) — the
  commonest guaranteed-mortgage shape. Same whole-loan figures: CRR declined,
  925,000; Basel 3.1 recognised, 750,000. Here P1.458 RAISES RWEA: before it the
  per-part test declined the secured part and recognised the residual one, and with
  no spare cover nothing was double-charged — CRR 675,000, Basel 3.1 560,937.5,
  the per-part figures of wrong implementation (a). The direction of this item on
  a guaranteed RE-split parent is therefore mixed: up where GA <= E, down where
  GA > E (where the code before it double-charged).
- ``L_RE5_G4``: borrower ``CP_RE5`` (150%), property worth 312,500, one guarantee
  from ``CP_G4`` (corporate CQS 4: 100% in both regimes) covering 1,000,000. The
  parts are unequal. CRR: secured 80% x 312,500 = 250,000 at 35%, residual 750,000
  at 150%, rn = (87,500 + 1,125,000) / E = 121.25% > 100%: recognised, 1,000,000
  (unprotected 1,212,500). Basel 3.1: secured 55% x 312,500 = 171,875 at 20%,
  residual 828,125 at 150%, rn = (34,375 + 1,242,187.5) / E = 127.65625%:
  recognised, 1,000,000 (unprotected 1,276,562.5). (c) AN RN TAKEN AS THE PLAIN
  MEAN of the parts' weights (92.5% / 85%, below the 100% guarantor) declines it:
  1,212,500 / 1,276,562.5, killed by ``test_total_rwea_is_the_article_235_blend``
  and ``test_one_benefit_test_covers_the_whole_re_split_exposure``; on the
  625,000 properties the CRR split is 50 / 50 and the two means coincide.
  Per part (a): CRR 837,500, Basel 3.1 862,500.
  These parents have ONE guarantee, covering at least E, so the guarantor leg is
  the whole exposure and the splitter divides it in the exposure's own
  proportions. A guarantee covering less than E, or two guarantees on one RE
  parent, is pinned by ``test_p1_492_re_split_guarantee_legs_pipeline.py``: the
  RE splitter gives each leg of such a parent its share of the property value
  (P1.492), so its parts are the exposure's.

Basel 3.1 SA-equivalent (``sa_rwa``) of the modelled parents: ``L_IRB`` 750,000,
``F_IRB`` 375,000, ``L_IRB_LO`` 750,000; before: 916,666.67, 583,333.33, 916,666.67.
``L_SL``: project finance, pre-operational by default, 130% (PS1/26 Art. 122A,
``b31_sa_sl_risk_weights``): 500,000 x 50% + 500,000 x 130% = 900,000.

References:
- CRR Art. 193(1), (3); PS1/26 CRM (CRR) Part Art. 193(1) (left blank), (2A), (3)
- CRR Art. 235(1); PS1/26 Art. 235(1)(a)-(c), (1A)
- CRR Art. 111 / Annex I; PS1/26 Art. 111 Table A1 (CCF); CRR Art. 166(8) (F-IRB CCF)
- CRR Art. 201; PS1/26 Art. 201 (eligible protection providers)
- CRR / PS1/26 Art. 122 (corporate risk weights), Art. 153(1), 161(1) (F-IRB)
- CRR / PS1/26 Art. 153(5), 158(6) (slotting); PS1/26 Art. 122A (SA specialised lending)
- CRR Art. 124(1), 125 (residential property, 35%); PS1/26 Art. 124F, 124L (loan-splitting)
- docs/specifications/crr/credit-risk-mitigation.md (multi-guarantor redistribution)
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COLLATERAL_SCHEMA,
    COUNTERPARTY_SCHEMA,
    FACILITY_SCHEMA,
    GUARANTEE_SCHEMA,
    LOAN_SCHEMA,
    MODEL_PERMISSIONS_SCHEMA,
    RATINGS_SCHEMA,
    SPECIALISED_LENDING_SCHEMA,
)
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import make_raw_bundle

_REPORTING_DATE = date(2027, 2, 1)
_VALUE_DATE = date(2027, 1, 1)
_MATURITY_DATE = date(2030, 1, 1)
_AMOUNT = 1_000_000.0
_MODEL_ID = "MOD_P1458"
_REGIMES = ("crr", "b31")

#: (counterparty, rating type, CQS, internal PD). ``CP_GB`` has no rating row.
_RATED: tuple[tuple[str, str, int | None, float | None], ...] = (
    ("CP_IRB", "internal", None, 0.015),
    ("CP_IRB_LO", "internal", None, 0.0005),
    ("CP_SL", "internal", None, None),
    ("CP_GC", "external", 1, None),
    ("CP_GA", "external", 2, None),
    ("CP_G3", "external", 3, None),
    ("CP_G4", "external", 4, None),
    ("CP_RE5", "external", 5, None),
)
_COUNTERPARTIES = (
    "CP_SA", "CP_IRB", "CP_IRB_LO", "CP_SL", "CP_RE5", "CP_GC", "CP_GA", "CP_GB", "CP_G3",
    "CP_G4",
)  # fmt: skip
#: Borrowers routed by the internal model: F-IRB with a PD, slotting without one.
_MODELLED = frozenset({"CP_IRB", "CP_IRB_LO", "CP_SL"})

#: (exposure, kind, borrower). A facility has no loan, so it is one undrawn
#: Medium-Risk commitment, synthesised by the hierarchy as ``<ref>_UNDRAWN``.
_EXPOSURES: tuple[tuple[str, str, str], ...] = (
    ("L_SA", "loan", "CP_SA"),
    ("F_SA", "facility", "CP_SA"),
    ("F_SA_BELOW", "facility", "CP_SA"),
    ("L_SA_3", "loan", "CP_SA"),
    ("L_IRB", "loan", "CP_IRB"),
    ("F_IRB", "facility", "CP_IRB"),
    ("L_IRB_LO", "loan", "CP_IRB_LO"),
    ("L_SL", "loan", "CP_SL"),
    ("L_RE", "loan", "CP_SA"),
    ("L_RE5", "loan", "CP_RE5"),
    ("L_RE5_EQ", "loan", "CP_RE5"),
    ("L_RE5_G4", "loan", "CP_RE5"),
)
#: Loans secured on residential property, so the RE splitter splits their legs.
_RE_PARENTS = ("L_RE", "L_RE5", "L_RE5_EQ", "L_RE5_G4")
#: Market value of each RE parent's residential property.
_PROPERTY_VALUES: dict[str, float] = {
    "L_RE": 625_000.0,
    "L_RE5": 625_000.0,
    "L_RE5_EQ": 625_000.0,
    "L_RE5_G4": 312_500.0,
}
#: The one guarantor of each RE parent.
_RE_GUARANTOR: dict[str, str] = {
    "L_RE": "CP_G3",
    "L_RE5": "CP_G3",
    "L_RE5_EQ": "CP_G3",
    "L_RE5_G4": "CP_G4",
}

#: (beneficiary, guarantor, amount covered).
_GUARANTEES: tuple[tuple[str, str, float], ...] = (
    ("L_SA", "CP_GA", 500_000.0),
    ("L_SA", "CP_GB", 1_000_000.0),
    ("F_SA", "CP_GA", 500_000.0),
    ("F_SA", "CP_GB", 1_000_000.0),
    ("F_SA_BELOW", "CP_GA", 200_000.0),
    ("F_SA_BELOW", "CP_GB", 200_000.0),
    ("L_SA_3", "CP_GC", 800_000.0),
    ("L_SA_3", "CP_GA", 800_000.0),
    ("L_SA_3", "CP_GB", 800_000.0),
    ("L_IRB", "CP_GA", 500_000.0),
    ("L_IRB", "CP_GB", 1_000_000.0),
    ("F_IRB", "CP_GA", 500_000.0),
    ("F_IRB", "CP_GB", 1_000_000.0),
    ("L_IRB_LO", "CP_GA", 500_000.0),
    ("L_IRB_LO", "CP_GB", 1_000_000.0),
    ("L_SL", "CP_GA", 500_000.0),
    ("L_SL", "CP_GB", 1_000_000.0),
    ("L_RE", "CP_G3", 3_000_000.0),
    ("L_RE5", "CP_G3", 3_000_000.0),
    ("L_RE5_EQ", "CP_G3", 1_000_000.0),
    ("L_RE5_G4", "CP_G4", 1_000_000.0),
)

#: The obligor's own F-IRB risk weight (K x 12.5 [x 1.06 CRR] x MA): CRR LGD 45%
#: (Art. 161(1)(a)), PS1/26 LGD 40% (Art. 161(1)(aa)), M = 1064/365 years.
_RW_IRB = {"crr": 1.1757369101095296, "b31": 0.985942901559354}
_RW_IRB_LO = {"crr": 0.23303981751325192, "b31": 0.19542123061907915}
_LGD = {"crr": 0.45, "b31": 0.40}
_PD_IRB = 0.015
#: F-IRB CCF on a Medium-Risk commitment: CRR Art. 166(8) 75%; Basel 3.1 F-IRB
#: uses the SA Table A1 factor, 50%.
_IRB_CCF = {"crr": 0.75, "b31": 0.50}

#: Hand-calculated total RWEA per parent (module docstring).
_EXPECTED_RWEA: dict[str, dict[str, float]] = {
    "L_SA": {"crr": 750_000.0, "b31": 750_000.0},
    "F_SA_UNDRAWN": {"crr": 375_000.0, "b31": 375_000.0},
    "F_SA_BELOW_UNDRAWN": {"crr": 450_000.0, "b31": 450_000.0},
    "L_SA_3": {"crr": 300_000.0, "b31": 300_000.0},
    "L_IRB": {r: 250_000.0 + 500_000.0 * _RW_IRB[r] for r in _REGIMES},
    "F_IRB_UNDRAWN": {r: 250_000.0 * 0.5 + 500_000.0 * _IRB_CCF[r] * _RW_IRB[r] for r in _REGIMES},
    "L_IRB_LO": {r: _AMOUNT * _RW_IRB_LO[r] for r in _REGIMES},
    "L_SL": {"crr": 700_000.0, "b31": 700_000.0},
    "L_RE": {"crr": 675_000.0, "b31": 725_000.0},
    "L_RE5": {"crr": 925_000.0, "b31": 750_000.0},
    "L_RE5_EQ": {"crr": 925_000.0, "b31": 750_000.0},
    "L_RE5_G4": {"crr": 1_000_000.0, "b31": 1_000_000.0},
}
#: EAD of each RE part, unprotected and guaranteed alike: CRR Art. 125 80% of the
#: property value; PS1/26 Art. 124F 55% of it; the residual the rest of E.
_RE_PART_EAD_625K: dict[str, dict[str, float]] = {
    "crr": {"secured": 500_000.0, "residual": 500_000.0},
    "b31": {"secured": 343_750.0, "residual": 656_250.0},
}
_RE_PART_EAD: dict[str, dict[str, dict[str, float]]] = {
    "L_RE": _RE_PART_EAD_625K,
    "L_RE5": _RE_PART_EAD_625K,
    "L_RE5_EQ": _RE_PART_EAD_625K,
    "L_RE5_G4": {
        "crr": {"secured": 250_000.0, "residual": 750_000.0},
        "b31": {"secured": 171_875.0, "residual": 828_125.0},
    },
}

_SA_PARENTS = ("L_SA", "F_SA_UNDRAWN", "F_SA_BELOW_UNDRAWN", "L_SA_3")


def _frame(rows: list[dict], schema: dict) -> pl.LazyFrame:
    return pl.DataFrame(rows, schema=dtypes_of(schema)).lazy()


def _build_bundle(*, with_guarantees: bool = True) -> RawDataBundle:
    """The exposures above, with (or, for the unprotected control, without) guarantees."""
    counterparties = [
        {
            "counterparty_reference": ref,
            "counterparty_name": ref,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 600_000_000.0,
            "total_assets": 500_000_000.0,
            "default_status": False,
            "apply_fi_scalar": False,
        }
        for ref in _COUNTERPARTIES
    ]
    ratings = [
        {
            "rating_reference": f"RTG_{ref}",
            "counterparty_reference": ref,
            "rating_type": kind,
            "rating_agency": "S&P" if kind == "external" else "internal",
            "rating_value": "A" if kind == "external" else "4B",
            "cqs": cqs,
            "pd": pd_,
            "rating_date": date(2027, 1, 2),
            "is_solicited": kind == "external",
            "model_id": _MODEL_ID if ref in _MODELLED else None,
        }
        for ref, kind, cqs, pd_ in _RATED
    ]
    loans = [
        {
            "loan_reference": ref,
            "counterparty_reference": cp,
            "currency": "GBP",
            "value_date": _VALUE_DATE,
            "maturity_date": _MATURITY_DATE,
            "drawn_amount": _AMOUNT,
            "interest": 0.0,
            "seniority": "senior",
        }
        for ref, kind, cp in _EXPOSURES
        if kind == "loan"
    ]
    facilities = [
        {
            "facility_reference": ref,
            "counterparty_reference": cp,
            "currency": "GBP",
            "value_date": _VALUE_DATE,
            "maturity_date": _MATURITY_DATE,
            "limit": _AMOUNT,
            "committed": True,
            "seniority": "senior",
            "risk_type": "MR",
        }
        for ref, kind, cp in _EXPOSURES
        if kind == "facility"
    ]
    kinds = {ref: kind for ref, kind, _ in _EXPOSURES}
    guarantees = [
        {
            "guarantee_reference": f"GTE_{beneficiary}_{guarantor}",
            "guarantee_type": "corporate_guarantee",
            "guarantor": guarantor,
            "currency": "GBP",
            "maturity_date": _MATURITY_DATE,
            "amount_covered": amount,
            "beneficiary_type": kinds[beneficiary],
            "beneficiary_reference": beneficiary,
        }
        for beneficiary, guarantor, amount in _GUARANTEES
    ]
    collateral = [
        {
            "collateral_reference": f"COLL_{ref}",
            "collateral_type": "real_estate",
            "currency": "GBP",
            "market_value": _PROPERTY_VALUES[ref],
            "nominal_value": _PROPERTY_VALUES[ref],
            "beneficiary_type": "loan",
            "beneficiary_reference": ref,
            "property_type": "residential",
            "is_income_producing": False,
            "is_adc": False,
            "is_qualifying_re": True,
            "valuation_date": _VALUE_DATE,
            "is_eligible_irb_collateral": True,
        }
        for ref in _RE_PARENTS
    ]
    optional: dict[str, pl.LazyFrame] = {}
    if with_guarantees:
        optional["guarantees"] = _frame(guarantees, GUARANTEE_SCHEMA)
    return make_raw_bundle(
        facilities=_frame(facilities, FACILITY_SCHEMA),
        loans=_frame(loans, LOAN_SCHEMA),
        counterparties=_frame(counterparties, COUNTERPARTY_SCHEMA),
        facility_mappings=pl.LazyFrame(
            schema={
                "parent_facility_reference": pl.String,
                "child_reference": pl.String,
                "child_type": pl.String,
            }
        ),
        lending_mappings=pl.LazyFrame(
            schema={
                "parent_counterparty_reference": pl.String,
                "child_counterparty_reference": pl.String,
            }
        ),
        ratings=_frame(ratings, RATINGS_SCHEMA),
        collateral=_frame(collateral, COLLATERAL_SCHEMA),
        specialised_lending=_frame(
            [
                {
                    "counterparty_reference": "CP_SL",
                    "sl_type": "project_finance",
                    "slotting_category": "good",
                    "is_hvcre": False,
                }
            ],
            SPECIALISED_LENDING_SCHEMA,
        ),
        model_permissions=_frame(
            [
                {
                    "model_id": _MODEL_ID,
                    "exposure_class": exposure_class,
                    "approach": approach,
                    "country_codes": None,
                    "excluded_book_codes": None,
                }
                for exposure_class, approach in (
                    ("corporate", "foundation_irb"),
                    ("specialised_lending", "slotting"),
                )
            ],
            MODEL_PERMISSIONS_SCHEMA,
        ),
        **optional,
    )


def _config(regime: str) -> CalculationConfig:
    if regime == "crr":
        return CalculationConfig.crr(
            reporting_date=_REPORTING_DATE, permission_mode=PermissionMode.IRB
        )
    return CalculationConfig.basel_3_1(
        reporting_date=_REPORTING_DATE, permission_mode=PermissionMode.IRB
    )


@pytest.fixture(scope="module")
def runs() -> Iterator[dict[str, tuple[pl.DataFrame, pl.DataFrame]]]:
    """Per regime: (guaranteed results, unprotected-control results)."""
    out: dict[str, tuple[pl.DataFrame, pl.DataFrame]] = {}
    for regime in _REGIMES:
        frames = []
        for with_guarantees in (True, False):
            result = PipelineOrchestrator().run_with_data(
                _build_bundle(with_guarantees=with_guarantees), _config(regime)
            )
            assert result.results is not None
            frames.append(result.results.collect())
        out[regime] = (frames[0], frames[1])
    yield out


def _legs(results: pl.DataFrame, parent: str) -> pl.DataFrame:
    legs = results.filter(pl.col("parent_exposure_reference") == parent)
    assert legs.height >= 2, f"{parent}: no multi-guarantor split reached the results"
    return legs


def _leg(results: pl.DataFrame, parent: str, guarantor: str) -> dict:
    rows = _legs(results, parent).filter(pl.col("guarantor_reference") == guarantor)
    assert rows.height == 1, f"{parent}: expected one {guarantor} leg, got {rows.height}"
    return rows.row(0, named=True)


@pytest.mark.parametrize("regime", _REGIMES)
def test_every_scenario_has_a_declined_and_a_beneficial_leg(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str
) -> None:
    """Adequacy: each SA parent mixes a substituted and a declined guarantor leg."""
    results, _ = runs[regime]

    for parent in _SA_PARENTS:
        legs = _legs(results, parent).filter(pl.col("guarantor_reference").is_not_null())
        flags = legs["is_guarantee_beneficial"].to_list()

        assert True in flags and False in flags, f"{regime}/{parent}: {flags}"


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", list(_EXPECTED_RWEA))
def test_total_rwea_is_the_article_235_blend(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str, parent: str
) -> None:
    """Covered and uncovered parts sum to E: the declined share is charged once."""
    results, _ = runs[regime]

    total = _legs(results, parent)["rwa_final"].sum()

    assert total == pytest.approx(_EXPECTED_RWEA[parent][regime], rel=1e-9), (
        f"{regime}/{parent}: total RWEA {total:,.2f}"
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", [*_SA_PARENTS, *_RE_PARENTS])
def test_guaranteed_rwea_never_exceeds_the_unprotected_rwea(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str, parent: str
) -> None:
    """CRR Art. 193(1): no higher RWEA than the identical unprotected exposure.

    Mandatory under CRR. Under Basel 3.1 193(1) is left blank and this is an
    ENGINE property, held by the 193(2A) decline. Scoped to the risk-weight
    substitution parents: an IRB leg with an SA guarantor takes the SA CCF on its
    covered part (cross-approach), so its EAD is not the unprotected one.

    The RE parents fail it separately per regime. Before P1.458: CRR ``L_RE5``
    1,175,000 > 925,000 and Basel 3.1 ``L_RE`` 818,750 > 725,000. With a per-part
    benefit test and the declined secured share free to move into the residual
    leg (wrong implementation (b) in the module docstring): 1,000,000 > 925,000
    and 750,000 > 725,000.
    """
    results, unprotected = runs[regime]

    guaranteed = _legs(results, parent)["rwa_final"].sum()
    # Unprotected, an exposure is its own row — or its RE splitter's two legs.
    alone = unprotected.filter(
        (pl.col("exposure_reference") == parent) | (pl.col("split_parent_id") == parent)
    )["rwa_final"].sum()

    assert alone > 0, f"{parent}: the unprotected control run carried no RWEA"
    assert guaranteed <= alone * (1 + 1e-12), (
        f"{regime}/{parent}: guaranteed {guaranteed:,.2f} > unprotected {alone:,.2f}"
    )


def _re_legs(results: pl.DataFrame, parent: str) -> dict[str, dict]:
    """The guarantor's RE-split legs of ``parent``, keyed by ``re_split_role``."""
    legs = _legs(results, parent).filter(pl.col("guarantor_reference") == _RE_GUARANTOR[parent])
    by_role = {row["re_split_role"]: row for row in legs.iter_rows(named=True)}
    assert set(by_role) == {"secured", "residual"}, f"{parent}: legs {sorted(by_role)}"
    return by_role


#: (regime, parent) -> the whole exposure's unprotected weight rn (PS1/26
#: Art. 235(1)(b)) and whether the one benefit test recognises the guarantee
#: (rg < rn; module docstring).
_RE_WHOLE_LOAN: dict[tuple[str, str], tuple[float, bool]] = {
    ("crr", "L_RE"): (0.675, False),
    ("crr", "L_RE5"): (0.925, False),
    ("crr", "L_RE5_EQ"): (0.925, False),
    ("crr", "L_RE5_G4"): (1.2125, True),
    ("b31", "L_RE"): (0.725, False),
    ("b31", "L_RE5"): (1.053125, True),
    ("b31", "L_RE5_EQ"): (1.053125, True),
    ("b31", "L_RE5_G4"): (1.2765625, True),
}
#: The guarantor's weight (CRR / PS1/26 Art. 122 Table 5 / 6): corporate CQS 3,
#: CRR 100% / Basel 3.1 75%; corporate CQS 4, 100% in both.
_RG: dict[str, dict[str, float]] = {
    "CP_G3": {"crr": 1.00, "b31": 0.75},
    "CP_G4": {"crr": 1.00, "b31": 1.00},
}


def _rg(regime: str, parent: str) -> float:
    return _RG[_RE_GUARANTOR[parent]][regime]


@pytest.mark.parametrize(
    ("regime", "parent"),
    [
        ("crr", "L_RE5"),
        ("crr", "L_RE5_EQ"),
        ("crr", "L_RE5_G4"),
        ("b31", "L_RE"),
        ("b31", "L_RE5"),
        ("b31", "L_RE5_EQ"),
        ("b31", "L_RE5_G4"),
    ],
)
def test_re_split_parts_straddle_the_guarantor_weight(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str, parent: str
) -> None:
    """Adequacy: a test per RE part would decline the secured part and accept the residual.

    Without this, the whole-loan test below could not tell one decision for the
    exposure from one decision per part. (CRR ``L_RE``: 100% equals the residual
    100%, so every reading declines it.)
    """
    results, _ = runs[regime]

    legs = _re_legs(results, parent)

    secured_rw = legs["secured"]["pre_crm_risk_weight"]
    residual_rw = legs["residual"]["pre_crm_risk_weight"]
    assert legs["secured"]["guarantor_rw"] == pytest.approx(_rg(regime, parent))
    assert secured_rw < _rg(regime, parent) < residual_rw, f"{regime}/{parent}"


@pytest.mark.parametrize("regime", _REGIMES)
def test_ead_weighted_and_plain_mean_rn_straddle_the_guarantor_weight(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str
) -> None:
    """Adequacy: ``L_RE5_G4`` tells an EAD-weighted rn from a plain mean of the parts' weights.

    The property is worth 312,500, so the parts are unequal: CRR 250,000 at 35% and
    750,000 at 150% (rn 121.25%); Basel 3.1 171,875 at 20% and 828,125 at 150%
    (rn 127.65625%). The plain mean of the two weights is 92.5% / 85%, below the
    100% guarantor; rn is above it. An rn taken as the plain mean would decline
    the guarantee: 1,212,500 / 1,276,562.5 against the 1,000,000 the totals pin.
    On the 50 / 50 CRR split of ``L_RE5`` the two means coincide.
    """
    results, _ = runs[regime]
    parent = "L_RE5_G4"

    legs = _re_legs(results, parent)
    weights = [leg["pre_crm_risk_weight"] for leg in legs.values()]
    ead = sum(leg["ead_final"] for leg in legs.values())
    rn = sum(leg["ead_final"] * leg["pre_crm_risk_weight"] for leg in legs.values()) / ead

    assert sum(weights) / len(weights) < _rg(regime, parent) < rn, f"{regime}: {weights}, {rn}"


@pytest.mark.parametrize(("regime", "parent"), list(_RE_WHOLE_LOAN))
def test_one_benefit_test_covers_the_whole_re_split_exposure(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str, parent: str
) -> None:
    """Both RE parts of the guarantor's leg take ONE decision, rg against the whole loan's rn.

    PS1/26 Art. 235(1)(b): rn is "the risk weight of the exposure calculated as if
    there were no unfunded credit protection". Recognised, both parts take the
    guarantor's weight (the covered part is the whole exposure, GA >= E);
    declined, both keep their own (Art. 193(2A); CRR Art. 193(1)).
    """
    results, _ = runs[regime]
    rn, recognised = _RE_WHOLE_LOAN[(regime, parent)]

    legs = _re_legs(results, parent)
    ead = sum(leg["ead_final"] for leg in legs.values())
    blended = sum(leg["ead_final"] * leg["pre_crm_risk_weight"] for leg in legs.values()) / ead

    assert blended == pytest.approx(rn, rel=1e-12), f"{regime}/{parent}: rn {blended}"
    for role, leg in legs.items():
        own = leg["pre_crm_risk_weight"]
        expected_rw = _rg(regime, parent) if recognised else own
        assert leg["is_guarantee_beneficial"] is recognised, f"{regime}/{parent}/{role}"
        assert leg["risk_weight"] == pytest.approx(expected_rw, rel=1e-12), (
            f"{regime}/{parent}/{role}"
        )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", _RE_PARENTS)
def test_each_re_part_keeps_the_ead_the_splitter_gave_it(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str, parent: str
) -> None:
    """No EAD moves between the secured and the residual part, recognised or declined.

    Secured 80% (CRR Art. 125) / 55% (PS1/26 Art. 124F) of the property value:
    500,000 / 343,750 on the 625,000 properties, 250,000 / 171,875 on
    ``L_RE5_G4``'s 312,500; the residual the rest of E.
    """
    results, _ = runs[regime]

    legs = _legs(results, parent)
    by_role = {
        role: legs.filter(pl.col("re_split_role") == role)["ead_final"].sum()
        for role in ("secured", "residual")
    }

    expected = _RE_PART_EAD[parent][regime]
    assert by_role == pytest.approx(expected, rel=1e-9), f"{regime}/{parent}"


@pytest.mark.parametrize("regime", _REGIMES)
def test_beneficial_leg_carries_the_guarantor_weight_on_its_own_exposure(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str
) -> None:
    """The absorbing leg's EAD grows with its cover: RW is the guarantor's 50%, not 75%."""
    results, _ = runs[regime]

    leg = _leg(results, "L_SA", "CP_GA")

    assert leg["risk_weight"] == pytest.approx(0.50, rel=1e-12)
    assert leg["ead_final"] == pytest.approx(500_000.0, rel=1e-12)
    assert leg["ead_final"] == pytest.approx(leg["ead_after_collateral"], rel=1e-12)
    assert leg["guaranteed_portion"] == pytest.approx(leg["ead_final"], rel=1e-12)


@pytest.mark.parametrize("regime", _REGIMES)
def test_off_balance_sheet_spare_cover_is_measured_on_the_ccf_100_basis(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str
) -> None:
    """Commitment: each leg's stock carriers move to its new share and still sum to E."""
    results, _ = runs[regime]
    parent = "F_SA_UNDRAWN"

    a = _leg(results, parent, "CP_GA")
    b = _leg(results, parent, "CP_GB")
    legs = _legs(results, parent)

    assert (a["guarantee_amount"], b["guarantee_amount"]) == pytest.approx((500_000.0, 500_000.0))
    assert (a["nominal_amount"], b["nominal_amount"]) == pytest.approx((500_000.0, 500_000.0))
    assert (a["ead_final"], b["ead_final"]) == pytest.approx((250_000.0, 250_000.0))
    assert (a["ead_pre_crm"], b["ead_pre_crm"]) == pytest.approx((250_000.0, 250_000.0))
    assert (a["ead_from_ccf"], b["ead_from_ccf"]) == pytest.approx((250_000.0, 250_000.0))
    assert legs["nominal_amount"].sum() == pytest.approx(_AMOUNT)
    assert legs["ead_final"].sum() == pytest.approx(_AMOUNT * 0.5)


@pytest.mark.parametrize("regime", _REGIMES)
def test_fully_absorbed_declined_leg_is_emptied(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str
) -> None:
    """Three guarantors: the 20% guarantor absorbs all of the declined share first."""
    results, _ = runs[regime]
    parent = "L_SA_3"

    c = _leg(results, parent, "CP_GC")
    a = _leg(results, parent, "CP_GA")
    b = _leg(results, parent, "CP_GB")

    assert c["ead_final"] == pytest.approx(_AMOUNT * 2 / 3, rel=1e-9)
    assert a["ead_final"] == pytest.approx(_AMOUNT / 3, rel=1e-9)
    assert b["ead_final"] == pytest.approx(0.0, abs=1e-6)
    assert b["drawn_amount"] == pytest.approx(0.0, abs=1e-6)
    assert _legs(results, parent)["drawn_amount"].sum() == pytest.approx(_AMOUNT)


@pytest.mark.parametrize("regime", _REGIMES)
def test_irb_declined_leg_rwea_and_el_shrink_with_its_share(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str
) -> None:
    """IRB: the declined leg's RWEA and EL are re-sized with its EAD (Art. 193(1) binds EL)."""
    results, _ = runs[regime]

    b = _leg(results, "L_IRB", "CP_GB")
    el_total = _legs(results, "L_IRB")["expected_loss"].sum()

    assert b["ead_final"] == pytest.approx(500_000.0, rel=1e-9)
    assert b["rwa_final"] == pytest.approx(500_000.0 * _RW_IRB[regime], rel=1e-9)
    assert b["expected_loss"] == pytest.approx(500_000.0 * _PD_IRB * _LGD[regime], rel=1e-9)
    assert el_total == pytest.approx(500_000.0 * _PD_IRB * _LGD[regime], rel=1e-9)


@pytest.mark.parametrize("regime", _REGIMES)
def test_irb_cross_approach_legs_are_resized_at_their_own_ccf(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str
) -> None:
    """An SA-guarantor leg on an IRB commitment keeps the SA CCF; the declined leg the IRB one."""
    results, _ = runs[regime]
    parent = "F_IRB_UNDRAWN"

    a = _leg(results, parent, "CP_GA")
    b = _leg(results, parent, "CP_GB")

    assert a["ead_final"] == pytest.approx(500_000.0 * 0.5, rel=1e-9)
    assert b["ead_final"] == pytest.approx(500_000.0 * _IRB_CCF[regime], rel=1e-9)
    assert b["expected_loss"] == pytest.approx(
        500_000.0 * _IRB_CCF[regime] * _PD_IRB * _LGD[regime], rel=1e-9
    )


@pytest.mark.parametrize(
    ("parent", "expected"),
    [
        ("L_IRB", 750_000.0),
        ("F_IRB_UNDRAWN", 375_000.0),
        ("L_IRB_LO", 750_000.0),
        ("L_SL", 900_000.0),
    ],
)
def test_basel_31_sa_equivalent_of_an_irb_parent_is_the_sa_world_blend(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], parent: str, expected: float
) -> None:
    """S-TREA input: a modelled parent's SA-equivalent redistributes by the SA benefit test."""
    results, _ = runs["b31"]

    sa_rwa = _legs(results, parent)["sa_rwa"].sum()

    assert sa_rwa == pytest.approx(expected, rel=1e-9), f"{parent}: sa_rwa {sa_rwa:,.2f}"


@pytest.mark.parametrize("regime", _REGIMES)
def test_sa_benefit_test_does_not_move_irb_legs(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str
) -> None:
    """IRB declines both guarantors of ``L_IRB_LO``: its legs stay as the CRM split sized them.

    The SA test accepts the 50% guarantor (the SA-equivalent weight is 100%), so a
    redistribution leaking from the Basel 3.1 SA pass would move EAD and cover
    between these IRB legs.
    """
    results, _ = runs[regime]

    a = _leg(results, "L_IRB_LO", "CP_GA")
    b = _leg(results, "L_IRB_LO", "CP_GB")

    assert not a["is_guarantee_beneficial"], "adequacy: the IRB test must decline CP_GA"
    assert (a["ead_final"], b["ead_final"]) == pytest.approx((_AMOUNT / 3, _AMOUNT * 2 / 3))
    assert (a["guaranteed_portion"], b["guaranteed_portion"]) == pytest.approx(
        (_AMOUNT / 3, _AMOUNT * 2 / 3)
    )


@pytest.mark.parametrize("regime", _REGIMES)
def test_slotting_declined_leg_and_its_el_are_resized(
    runs: dict[str, tuple[pl.DataFrame, pl.DataFrame]], regime: str
) -> None:
    """Slotting reuses the SA substitution: the declined leg shrinks, and so does its EL."""
    results, _ = runs[regime]

    a = _leg(results, "L_SL", "CP_GA")
    b = _leg(results, "L_SL", "CP_GB")
    el_total = _legs(results, "L_SL")["expected_loss"].sum()

    assert a["approach_applied"] == "slotting", "adequacy: the parent must reach slotting"
    assert (a["ead_final"], b["ead_final"]) == pytest.approx((500_000.0, 500_000.0))
    assert a["risk_weight"] == pytest.approx(0.50, rel=1e-12)
    assert el_total == pytest.approx(500_000.0 * 0.008, rel=1e-9)
