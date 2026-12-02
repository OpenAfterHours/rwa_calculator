"""
Sovereign-derived risk weights — the registered book that carries a sovereign CQS at all.

Pipeline position:
    build_reporting_sovereign_derived_bundle() -> RawDataBundle
        -> PipelineOrchestrator (PermissionMode.STANDARDISED, both regimes)
        -> AggregatedResultBundle -> COREPGenerator (C 07.00 / OF 07.00 class sheets)

Why this portfolio exists (P5.22, LESSONS B5)
---------------------------------------------
``cp_sovereign_cqs`` is a pure alias of the counterparty input ``sovereign_cqs``
(``engine/classify/attributes.py``), and before this book no registered run set
it: measured over every ``RUNS`` bundle, 0 of 59 carried a non-null value. So
every branch that prices an exposure off its central government's credit quality
step was unexercised in the reporting estate, and a change to any of them moved
no golden, no register entry and no ratchet. The branches, by the text that
creates them:

    branch                                         | rule                          | regimes
    -----------------------------------------------|-------------------------------|--------
    unrated institution on its sovereign's step    | CRR Art. 121(1) Table 5       | CRR
    unrated corporate: max(100%, sovereign RW)     | CRR Art. 122(2)               | CRR
    RGLA treated as its central government         | Art. 115(2)/(4) -> 114(2)     | both
    unrated RGLA on its sovereign's step           | CRR 115(1)->121(1); PS1/26    | both
                                                   |   Art. 115(1)(a) Table 1A     |
    unrated PSE on its sovereign's step            | Art. 116(1) Table 2           | both
    unrated central bank takes its government's    | PS1/26 Art. 114(2A)           | B31
      assessment                                   |                               |
    unrated institution floored at its sovereign   | PS1/26 Art. 121(6)            | B31
      when the exposure is not in local currency   |                               |

One counterparty per leg, because ``sovereign_cqs`` is a counterparty column.
Every country carries ONE sovereign step throughout (``SOVEREIGN_CQS``), so no
two obligors of one jurisdiction disagree about their government's assessment:

    GB 1 | ES 2 | CL 2 | IT 3 | AR 6 | SO unrated (null)

The legs. Weights are each article's own (quoted in the acceptance test's
docstring); row is the C 07.00 / OF 07.00 risk-weight row whose label names the
weight. Every leg is unrated, drawn, senior and long-dated (value 2024-12-31,
maturity 2031-12-31), so no short-term carve-out (CRR Art. 116(3), 119(2),
120(2), 121(3); PS1/26 Art. 116(3), 121(3)) can reach it:

    leg                 | obligor            | sov | CRR          | Basel 3.1    | role
    --------------------|--------------------|-----|--------------|--------------|---------------
    SVD-LN-RGLA-SOV-ES  | rgla_sovereign ES  |  2  |  20% r0180   |  20% r0180   | MOVES
    SVD-LN-RGLA-SOV-AR  | rgla_sovereign AR  |  6  | 150% r0240   | 150% r0240   | SURVIVES
    SVD-LN-RGLA-ES      | rgla_institution ES|  2  |  50% r0200   |  50% r0200   | MOVES
    SVD-LN-RGLA-SO      | rgla_institution SO|  -  | 100% r0230   | 100% r0230   | SURVIVES
    SVD-LN-PSE-GB       | pse_institution GB |  1  |  20% r0180   |  20% r0180   | MOVES
    SVD-LN-PSE-IT       | pse_institution IT |  3  | 100% r0230   | 100% r0230   | SURVIVES
    SVD-LN-INST-GB      | institution GB, A  |  1  |  20% r0180   |  40% r0191   | MOVES (CRR)
    SVD-LN-INST-GB-USD  | institution GB, A  |  1  |  20% r0180   |  40% r0191   | SURVIVES (B31)
    SVD-LN-INST-AR-FX   | institution AR, A  |  6  | 150% r0240   | 150% r0240   | MOVES (both)
    SVD-LN-INST-AR-LCY  | institution AR, A  |  6  | 150% r0240   |  40% r0191   | SURVIVES (B31)
    SVD-LN-INST-SO      | institution SO, A  |  -  | 100% r0230   | 100% r0230   | SURVIVES (CRR)
    SVD-LN-CORP-AR      | corporate AR       |  6  | 150% r0240   | 100% r0230   | MOVES (CRR)
    SVD-LN-CORP-CL      | corporate CL       |  2  | 100% r0230   | 100% r0230   | SURVIVES
    SVD-LN-CB-CL        | central_bank CL    |  2  | 100% r0230   |  20% r0180   | MOVES (B31)
    SVD-LN-CB-SO        | central_bank SO    |  -  | 100% r0230   | 100% r0230   | SURVIVES

"MOVES" means: delete or flatten the branch the leg exists for and the leg
changes row. "SURVIVES" is its twin, which keeps its row under that change, so a
change that emptied the whole branch is told apart from one that worked
(LESSONS B5, the two-leg shape). The pairs, and what each discriminates:

- RGLA treated as its central government. ``RGLA-SOV-ES`` is at a step where the
  Art. 114(2) Table 1 weight (20%) differs from the Art. 115(1) Table 1A weight
  the row would fall to (50%). Table 1 and Table 1A agree at steps 4-6, so a leg
  there could not see the branch dropped; ``RGLA-SOV-AR`` (step 6, 150% on both
  tables) is that twin. Steps 1-3 are the only ones that discriminate.
- Unrated RGLA and PSE. ``RGLA-ES`` and ``PSE-GB`` take their table's weight
  (50%, 20%) where a dropped lookup would give the 100% fallback; ``RGLA-SO``
  (no sovereign assessment: Art. 115(1)(a)(ii) / CRR Art. 121(2)) and
  ``PSE-IT`` (step 3, where Table 2 is itself 100%) keep 100% either way.
  ``PSE-IT`` is a third-country PSE, so it states ``is_equivalent_jurisdiction``
  (CRR Art. 116(5); PS1/26 Art. 116(3A)); without it Art. 116(5) gives 100%
  without consulting Table 2.
- CRR Table 5 and the PS1/26 Art. 121(6) floor share five institutions.
  ``INST-GB`` takes Table 5 step 1 (20%) under CRR and SCRA grade A (40%) under
  Basel 3.1, in sterling, its local currency, so the floor abstains.
  ``INST-GB-USD`` is the same bank in dollars: under Basel 3.1 the floor
  applies but the UK's step-1 weight (Table 1: 0%) is below grade A's 40%, so
  it does not bind. It is the leg that sees a floor which stopped reading the
  sovereign's step (a flat Art. 114(1) 100% would lift it to 100%).
  ``INST-SO`` is Table 5's twin: its central government is unrated, so CRR
  Art. 121(2) gives 100% with or without Table 5 (P1.316's ``LN-SOVNULL``
  role). Under Basel 3.1 its sterling loan is not in Somalia's currency and the
  floor binds at the Art. 114(1) 100% an unrated government takes, the limb
  P1.254 established ("as set out in Article 114(1) and (2)").
  ``INST-AR-FX`` and ``INST-AR-LCY`` differ in ONE input, the loan currency:
  under Basel 3.1 the sterling loan is not in the Argentine bank's local currency
  and the floor lifts grade A's 40% to Argentina's Art. 114(2) step-6 150%,
  while the peso loan is left at 40%. Under CRR both take Table 5 step 6, 150%,
  and the currency is irrelevant (UK CRR Art. 121 has no paragraph 6).
- CRR Art. 122(2). ``CORP-AR`` binds the "whichever is the higher" at 150%;
  ``CORP-CL`` (step 2, 20% < 100%) does not. Under Basel 3.1 both are 100%
  (PS1/26 Art. 122(5): no sovereign term).
- PS1/26 Art. 114(2A). ``CB-CL`` takes Chile's step 2 (Table 1: 20%) under Basel
  3.1 and the Art. 114(1) 100% under CRR, which has no paragraph 2A. ``CB-SO``
  has no sovereign assessment and stays at 100% in both. Neither is in its
  domestic currency, so the Art. 114(4) sterling 0% cannot mask the lift.

Fixture shape is load-bearing
-----------------------------
- **Amounts are one unit of account; conversion is off.** ``SVD-LN-INST-AR-LCY``
  is denominated in ARS and its pair in GBP (``SVD-LN-INST-GB-USD`` in USD), and
  the difference must reach the floor as stated. ``sovereign_derived_config`` therefore sets
  ``apply_fx_conversion=False``: each amount is its reporting-currency value and
  ``currency`` keeps the denomination. Neither alternative serves. Under the
  gate's plain ``_sa_config`` the run reports the peso loan as DQ020 (an ERROR:
  "amounts were not converted"). With rates in an FX table the converter
  rewrites every ``currency`` to GBP, and the floor, which compares that rebased
  ``currency`` with ``cp_local_currency``, then errs on BOTH floor legs that
  turn on the currency. Measured 2026-11-30 with USD and ARS rates:
  ``SVD-LN-INST-AR-LCY`` is floored to 150%, although it IS in the Argentine
  bank's local currency and Art. 121(6)(a)(i) leaves it at 40% (overstated);
  ``SVD-LN-INST-GB-USD`` reads as domestic (reason ``domestic_currency``, not
  ``floor_not_binding``), so the floor no longer applies to a dollar loan to a
  sterling bank. Its weight stays 40% here only because the UK's step-1 weight
  (0%) is below grade A's; with an unrated sovereign the same mistake gives 40%
  where the rule gives 100% (understated). That is one engine defect with a
  mixed direction (the floor should read ``original_currency``, as
  ``denomination_currency_expr`` does for Art. 114(4)), recorded for the plan
  and not fixed or pinned here.
- **Every institution states ``local_currency``.** Without it the floor falls
  back to the UK/EU domestic-currency test, which is a Kleene null for a
  non-EU country (open item P1.333 / P1.323b), and the row lands on
  ``unknown_fallback`` rather than on a limb of the rule.
- **Every institution states ``scra_grade`` "A"**, so its Basel 3.1 base weight
  is the Table 5 grade A 40% and the floor's effect is visible against it.
- **Large corporates.** Annual revenue far above the SME thresholds, so neither
  the CRR Art. 501 supporting factor nor PS1/26 Art. 122(11) touches a corporate
  leg's figure.

Deliberately NOT here
---------------------
- CRR Art. 117(1) unrated non-named MDBs (institution treatment, so Table 5 on
  the MDB's home sovereign). Recorded as a residual for the plan rather than
  added: the brief this book was built to (P5.22) names the branches above.
- C 07.00 / OF 07.00 col 0240 "of which: with a credit assessment derived from
  central government". The repo reports it as a constant null
  (``reporting/corep/c07.py``), so these legs activate no published rule over it
  (``v4754_m``, ``boe_b0558``). Populating it is plan item P2.1's.

References:
- CRR Art. 114(1)-(2), 115(1)/(2)/(4), 116(1)/(5), 121(1)/(2), 122(2)
- PRA PS1/26 Art. 114(1)/(2)/(2A)/(4), 115(1)(a), 116(1)/(3A), 121(2)/(6), 122(5)
- CRR Annex II / PS1/26 Annex II C 07.00 / OF 07.00 rows 0140-0280
- tests/acceptance/reporting/test_of07_sovereign_derived.py (the assertions)
- tests/contracts/test_runs_sovereign_cqs_coverage.py (the coverage gate)
"""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import NamedTuple

import polars as pl

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import COUNTERPARTY_SCHEMA, LOAN_SCHEMA
from rwa_calc.domain.enums import PermissionMode
from tests.fixtures.raw_bundle import make_raw_bundle

# ---------------------------------------------------------------------------
# Constants — the single source of truth for the test assertions
# ---------------------------------------------------------------------------

#: Each regime's reporting date: the supervisory gate's STANDARDISED dates.
REPORTING_DATE: dict[str, date] = {"CRR": date(2025, 12, 31), "BASEL_3_1": date(2027, 6, 1)}

_VALUE_DATE = date(2024, 12, 31)
_MATURITY = date(2031, 12, 31)  # beyond both SA reporting dates: long-dated in both

#: Far above every SME threshold (CRR Art. 501, PS1/26 Art. 122(11)).
_LARGE_REVENUE = 400_000_000.0

#: The one credit quality step each jurisdiction's central government carries.
#: ``None`` is a central government with no ECAI assessment.
SOVEREIGN_CQS: dict[str, int | None] = {
    "GB": 1,
    "ES": 2,
    "CL": 2,
    "IT": 3,
    "AR": 6,
    "SO": None,
}

LN_RGLA_SOV_ES = "SVD-LN-RGLA-SOV-ES"
LN_RGLA_SOV_AR = "SVD-LN-RGLA-SOV-AR"
LN_RGLA_ES = "SVD-LN-RGLA-ES"
LN_RGLA_SO = "SVD-LN-RGLA-SO"
LN_PSE_GB = "SVD-LN-PSE-GB"
LN_PSE_IT = "SVD-LN-PSE-IT"
LN_INST_GB = "SVD-LN-INST-GB"
LN_INST_GB_USD = "SVD-LN-INST-GB-USD"
LN_INST_AR_FX = "SVD-LN-INST-AR-FX"
LN_INST_AR_LCY = "SVD-LN-INST-AR-LCY"
LN_INST_SO = "SVD-LN-INST-SO"
LN_CORP_AR = "SVD-LN-CORP-AR"
LN_CORP_CL = "SVD-LN-CORP-CL"
LN_CB_CL = "SVD-LN-CB-CL"
LN_CB_SO = "SVD-LN-CB-SO"


class SovereignLeg(NamedTuple):
    """One leg: its obligor, the loan's currency and amount, and where it must land.

    ``crr`` / ``b31`` are (weight, C 07.00 / OF 07.00 risk-weight row). ``z_code``
    is the publisher's sheet code; the tests resolve it to a bundle key through
    ``filing/sheet_maps.py`` rather than restating the class-to-sheet map here.
    """

    entity_type: str
    country: str
    currency: str
    exposure: float
    z_code: str
    crr: tuple[float, str]
    b31: tuple[float, str]


#: Every leg. Exposure values are distinct per leg, and distinct once multiplied
#: by each weight the leg takes, so no cell of one leg can be mistaken for another's.
LEGS: dict[str, SovereignLeg] = {
    LN_RGLA_SOV_ES: SovereignLeg(
        "rgla_sovereign", "ES", "GBP", 3_100_000.0, "0003", (0.20, "0180"), (0.20, "0180")
    ),
    LN_RGLA_SOV_AR: SovereignLeg(
        "rgla_sovereign", "AR", "GBP", 1_300_000.0, "0003", (1.50, "0240"), (1.50, "0240")
    ),
    LN_RGLA_ES: SovereignLeg(
        "rgla_institution", "ES", "GBP", 2_700_000.0, "0003", (0.50, "0200"), (0.50, "0200")
    ),
    LN_RGLA_SO: SovereignLeg(
        "rgla_institution", "SO", "GBP", 900_000.0, "0003", (1.00, "0230"), (1.00, "0230")
    ),
    LN_PSE_GB: SovereignLeg(
        "pse_institution", "GB", "GBP", 4_200_000.0, "0004", (0.20, "0180"), (0.20, "0180")
    ),
    LN_PSE_IT: SovereignLeg(
        "pse_institution", "IT", "GBP", 1_100_000.0, "0004", (1.00, "0230"), (1.00, "0230")
    ),
    LN_INST_GB: SovereignLeg(
        "institution", "GB", "GBP", 5_300_000.0, "0007", (0.20, "0180"), (0.40, "0191")
    ),
    LN_INST_GB_USD: SovereignLeg(
        "institution", "GB", "USD", 2_600_000.0, "0007", (0.20, "0180"), (0.40, "0191")
    ),
    LN_INST_AR_FX: SovereignLeg(
        "institution", "AR", "GBP", 1_700_000.0, "0007", (1.50, "0240"), (1.50, "0240")
    ),
    LN_INST_AR_LCY: SovereignLeg(
        "institution", "AR", "ARS", 2_300_000.0, "0007", (1.50, "0240"), (0.40, "0191")
    ),
    LN_INST_SO: SovereignLeg(
        "institution", "SO", "GBP", 1_450_000.0, "0007", (1.00, "0230"), (1.00, "0230")
    ),
    LN_CORP_AR: SovereignLeg(
        "corporate", "AR", "GBP", 1_900_000.0, "0008", (1.50, "0240"), (1.00, "0230")
    ),
    LN_CORP_CL: SovereignLeg(
        "corporate", "CL", "GBP", 3_700_000.0, "0008", (1.00, "0230"), (1.00, "0230")
    ),
    LN_CB_CL: SovereignLeg(
        "central_bank", "CL", "GBP", 2_900_000.0, "0002", (1.00, "0230"), (0.20, "0180")
    ),
    LN_CB_SO: SovereignLeg(
        "central_bank", "SO", "GBP", 700_000.0, "0002", (1.00, "0230"), (1.00, "0230")
    ),
}

#: Each institution's local currency: Art. 121(6)(a)(i)'s "local currency of the
#: jurisdiction of incorporation".
_LOCAL_CURRENCY: dict[str, str] = {"GB": "GBP", "AR": "ARS", "SO": "SOS"}


# ---------------------------------------------------------------------------
# Main public entry point
# ---------------------------------------------------------------------------


def build_reporting_sovereign_derived_bundle() -> RawDataBundle:
    """Assemble the sovereign-derived book as a sealed ``RawDataBundle``.

    No model permission, no FX table, no rating: every leg is an unrated
    standardised exposure priced off its central government's step (or the
    residual where that government is unrated). Run it under
    ``sovereign_derived_config(framework)``.
    """
    return make_raw_bundle(counterparties=_counterparties(), loans=_loans())


def sovereign_derived_config(framework: str) -> CalculationConfig:
    """The book's run config: STANDARDISED, with FX conversion off.

    The gate's ``_sa_config`` plus one change. With conversion on and no rate,
    the peso leg's amount is reported as DQ020; with rates, the converter
    rebases every ``currency`` to GBP and the Art. 121(6) floor misreads both
    currency legs: it binds on the peso loan, which is in the institution's
    local currency, and stops applying to the dollar loan to the sterling bank
    (see "Fixture shape is load-bearing").
    Off, every amount is one unit of account and ``currency`` is the
    denomination the floor's test is about. No leg's weight depends on it
    otherwise: the book has no collateral, no facility and no CCR.

    Args:
        framework: ``"CRR"`` or ``"BASEL_3_1"``.

    Returns:
        The config the portfolio is registered with in the supervisory gate.
    """
    if framework == "CRR":
        base = CalculationConfig.crr(
            reporting_date=REPORTING_DATE[framework],
            permission_mode=PermissionMode.STANDARDISED,
        )
    else:
        base = CalculationConfig.basel_3_1(
            reporting_date=REPORTING_DATE[framework],
            permission_mode=PermissionMode.STANDARDISED,
        )
    return dataclasses.replace(base, apply_fx_conversion=False)


def counterparty_reference(loan_reference: str) -> str:
    """The leg's own obligor: ``SVD-LN-...`` -> ``SVD-CP-...``."""
    return loan_reference.replace("-LN-", "-CP-", 1)


# ---------------------------------------------------------------------------
# Table builders (private)
# ---------------------------------------------------------------------------


def _counterparties() -> pl.DataFrame:
    """One unrated obligor per leg, carrying its jurisdiction's sovereign step."""
    rows = [_counterparty(reference, leg) for reference, leg in LEGS.items()]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(COUNTERPARTY_SCHEMA))


def _loans() -> pl.DataFrame:
    """One fully drawn senior term loan per leg, in the leg's currency."""
    rows: list[dict[str, object]] = [
        {
            "loan_reference": reference,
            "counterparty_reference": counterparty_reference(reference),
            "product_type": "term_loan",
            "drawn_amount": leg.exposure,
            "currency": leg.currency,
            "value_date": _VALUE_DATE,
            "maturity_date": _MATURITY,
            "seniority": "senior",
        }
        for reference, leg in LEGS.items()
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(LOAN_SCHEMA))


# ---------------------------------------------------------------------------
# Row helpers (private)
# ---------------------------------------------------------------------------


def _counterparty(reference: str, leg: SovereignLeg) -> dict[str, object]:
    """The obligor row: entity type, country, sovereign step and the type's own inputs."""
    row: dict[str, object] = {
        "counterparty_reference": counterparty_reference(reference),
        "entity_type": leg.entity_type,
        "country_code": leg.country,
        "sovereign_cqs": SOVEREIGN_CQS[leg.country],
    }
    if leg.entity_type == "institution":
        row |= {"scra_grade": "A", "local_currency": _LOCAL_CURRENCY[leg.country]}
    if leg.entity_type == "corporate":
        row["annual_revenue"] = _LARGE_REVENUE
    if leg.entity_type == "pse_institution" and leg.country != "GB":
        row["is_equivalent_jurisdiction"] = True
    return row
