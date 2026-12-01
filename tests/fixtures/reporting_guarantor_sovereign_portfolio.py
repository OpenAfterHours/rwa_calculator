"""
Unrated guarantors weighted off their OWN home sovereign — the portfolio that
can see a guarantor's ``sovereign_cqs`` and ``local_currency`` at all.

Pipeline position:
    build_reporting_guarantor_sovereign_bundle() -> RawDataBundle
        -> PipelineOrchestrator -> AggregatedResultBundle -> COREPGenerator

Why it exists (P1.335). For an UNRATED institution, non-named MDB (CRR), PSE or
RGLA guarantor, the weight of a direct exposure to the guarantor — which CRR
Art. 235(1) / PS1/26 Art. 235(1)(a) give the covered part — is read off the
guarantor's home central government's CQS (CRR Art. 121(1) Table 5, Art. 117(1),
Art. 116(1) Table 2, Art. 115(1)(a) Table 1A), and under Basel 3.1 an unrated
institution guarantor is floored at that government's Art. 114(1)/(2) weight when
the cover is not in its local currency (PS1/26 Art. 121(6)). Before P1.335 the
guarantor branch read neither carrier, and no registered portfolio populated
``sovereign_cqs`` on a guarantor row (measured over every reporting builder), so
no gate could see the change (LESSONS B5).

Every obligor is a large GB corporate rated CQS 5 (150% in both regimes), with one
drawn GBP loan of a distinct amount, 60% of it covered by one GBP guarantee from an
UNRATED guarantor. A 150% obligor lets a guarantor weight up to (not including)
150% substitute, so a leg can move both ways. Legs on both sides of the move and
one that must not move (the two-leg rule):

    guarantor          class  ctry sov  local  CRR g (pre->post)  B31 g (pre->post)
    GS-GTOR-INST-SOV1  inst   DE   1    EUR    100% -> 20%        40% -> 40% (floor 0%)
    GS-GTOR-INST-SOV6  inst   TR   6    TRY    100% -> 150% *     40% -> 150% *
    GS-GTOR-INST-GB    inst   GB   -    GBP    100% -> 100%       40% -> 40% (local ccy)
    GS-GTOR-INST-SOV3  inst   FR   3    EUR    100% -> 100%       40% -> 50% (floor)
    GS-GTOR-MDB-SOV2   mdb    GR   2    EUR    100% -> 50%        50% -> 50% (Table 2B)
    GS-GTOR-RGLA-SOV1  rgla   DE   1    EUR    100% -> 20%        100% -> 20%
    GS-GTOR-PSE-SOV2   pse    FR   2    EUR    100% -> 50%        100% -> 50% (equivalent)
    GS-GTOR-PSE-GB     pse    GB   -    GBP    20% -> 100%        20% -> 100%

    * 150% is not below the obligor's 150%, so the Art. 193(1) benefit test
      declines the guarantee and the covered part keeps the obligor's 150%.

The institutions carry SCRA Grade A (40% under Basel 3.1).

``build_guarantor_sovereign_irb_twin_bundle`` adds two further obligors with an
internal PD of 2% and an F-IRB model permission, so the IRB consumer
(``engine/irb/guarantee.py``) can be seen pricing the same guarantor weight off
the IRB frame's own columns, on each side of the move:

    obligor          guarantor          drawn      CRR g (pre->post)   B31 g (pre->post)
    GS-CP-FIRB       GS-GTOR-INST-SOV1  1,800,000  100% -> 20%         40% -> 40%
    GS-CP-FIRB-SOV6  GS-GTOR-INST-SOV6  1,900,000  100% -> 150%        40% -> 150% *

    * Under Basel 3.1 the F-IRB obligor's own weight (about 126%, no 1.06 scaling
      and the 40% senior F-IRB LGD) is below the floored 150%, so the benefit test
      declines the guarantee and the covered part keeps the obligor's IRB weight.
      Under CRR the obligor's own weight (about 155%) is above 150%, so the
      guarantee still substitutes, at 150% instead of 100%. The SOV6 leg is the
      one that shows the Art. 121(6) floor on the IRB frame through the pipeline;
      the SOV1 leg's floor is slack (Table 1 CQS 1 = 0%).

They are kept out of the registered bundle: a supplied model permission routes
the leg F-IRB even under a STANDARDISED run, and an IRB leg belongs in an
IRB-config run with a prior frame.

``build_guarantor_fx_cover_bundle(currency)`` is the FX twin: two CQS 5 obligors,
each with one loan AND its guarantee in ``currency``, and a USD -> GBP rate of
``FX_USD_GBP``. The FX converter writes the reporting currency (GBP) over every
row's ``currency`` and keeps the denomination in ``original_currency``, so a USD
claim reads ``currency`` GBP. The guarantor's weight must turn on the currency of
the exposure TO the guarantor — the claim under the guarantee — never on that
post-FX column:

    obligor             guarantor           drawn       USD cover g     GBP cover g
    GS-CP-FX-INST-GB    GS-GTOR-INST-GB     1,000,000   CRR 100%        CRR 100%
                                                        B31 100% (a)    B31 40%
    GS-CP-FX-RGLA-GB    GS-GTOR-RGLA-GB     1,100,000   100% (b)        20% (c)

    (a) PS1/26 Art. 121(6): not in the GB bank's local currency (GBP); its central
        government carries no CQS, so the floor is Art. 114(1)'s 100%.
    (b) not denominated in sterling, so no Art. 115(5); Art. 115(1)(a)(ii) /
        CRR Art. 115(1) with Art. 121(2): an unrated central government -> 100%.
    (c) Art. 115(5): a UK RGLA denominated and funded in sterling -> 20%.

RWEA in GBP = FX x drawn x (40% x 150% + 60% x g): USD legs 960,000 and
1,056,000 in both regimes; GBP legs 1,200,000 (CRR) / 840,000 (B31) and 792,000.

``build_guarantor_fx_cover_irb_bundle(currency)`` is the same FX test on the IRB
consumer: one F-IRB obligor (PD 2%) covered by the GB bank, run with
``PermissionMode.IRB``. Under Basel 3.1 the USD cover is floored at 100% (below the
obligor's own ~126% F-IRB weight, so it still substitutes); the GBP cover stays at
SCRA A 40%.

Hand calculation (STANDARDISED run; RWEA = 40% x 150% x drawn + 60% x g x drawn,
or 150% x drawn where the guarantee is declined):

    obligor          drawn       CRR RWEA pre -> post        B31 RWEA pre -> post
    INST-SOV1    1,000,000   1,200,000 ->   720,000    840,000 ->   840,000
    INST-SOV6    1,100,000   1,320,000 -> 1,650,000    924,000 -> 1,650,000
    INST-GB      1,200,000   1,440,000 -> 1,440,000  1,008,000 -> 1,008,000
    INST-SOV3    1,300,000   1,560,000 -> 1,560,000  1,092,000 -> 1,170,000
    MDB-SOV2     1,400,000   1,680,000 -> 1,260,000  1,260,000 -> 1,260,000
    RGLA-SOV1    1,500,000   1,800,000 -> 1,080,000  1,800,000 -> 1,080,000
    PSE-SOV2     1,600,000   1,920,000 -> 1,440,000  1,920,000 -> 1,440,000
    PSE-GB       1,700,000   1,224,000 -> 2,040,000  1,224,000 -> 2,040,000

    Portfolio    11,800,000  12,144,000 -> 11,190,000  10,068,000 -> 10,488,000

Assembled IN MEMORY (as ``reporting_declined_guarantee_portfolio`` is), so there
is no parquet to register in ``generate_all.py``. Registered in the supervisory
``RUNS`` matrix under both regimes with the STANDARDISED config.

References:
- CRR Art. 115(1), 116(1)/(5), 117(1), 121(1)-(2), 193(1), 235(1)
- PRA PS1/26 Art. 114(1)-(2), 115(1)(a)/(5), 116(1)/(3A), 117(1)(b), 121(2)/(6),
  235(1)(a)
"""

from __future__ import annotations

from datetime import date

import polars as pl

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COUNTERPARTY_SCHEMA,
    FX_RATES_SCHEMA,
    GUARANTEE_SCHEMA,
    LOAN_SCHEMA,
    MODEL_PERMISSIONS_SCHEMA,
    RATINGS_SCHEMA,
)
from tests.fixtures.raw_bundle import make_raw_bundle

# ---------------------------------------------------------------------------
# Scenario constants — the single source of truth for test assertions.
# ---------------------------------------------------------------------------

GTOR_INST_SOV1: str = "GS-GTOR-INST-SOV1"
GTOR_INST_SOV6: str = "GS-GTOR-INST-SOV6"
GTOR_INST_GB: str = "GS-GTOR-INST-GB"
GTOR_INST_SOV3: str = "GS-GTOR-INST-SOV3"
GTOR_MDB_SOV2: str = "GS-GTOR-MDB-SOV2"
GTOR_RGLA_SOV1: str = "GS-GTOR-RGLA-SOV1"
GTOR_PSE_SOV2: str = "GS-GTOR-PSE-SOV2"
GTOR_PSE_GB: str = "GS-GTOR-PSE-GB"

#: A guarantor's row: (entity_type, country, sovereign_cqs, local_currency, scra_grade,
#: is_equivalent_jurisdiction).
GuarantorRow = tuple[str, str, int | None, str, str | None, bool | None]

#: Per guarantor of the registered bundle.
GUARANTORS: dict[str, GuarantorRow] = {
    GTOR_INST_SOV1: ("bank", "DE", 1, "EUR", "A", None),
    GTOR_INST_SOV6: ("bank", "TR", 6, "TRY", "A", None),
    GTOR_INST_GB: ("bank", "GB", None, "GBP", "A", None),
    GTOR_INST_SOV3: ("bank", "FR", 3, "EUR", "A", None),
    GTOR_MDB_SOV2: ("mdb", "GR", 2, "EUR", None, None),
    GTOR_RGLA_SOV1: ("rgla_institution", "DE", 1, "EUR", None, None),
    GTOR_PSE_SOV2: ("pse_institution", "FR", 2, "EUR", None, True),
    GTOR_PSE_GB: ("pse_institution", "GB", None, "GBP", None, None),
}

#: The FX twin's GB RGLA (not in the registered bundle): no sovereign CQS on its row.
GTOR_RGLA_GB: str = "GS-GTOR-RGLA-GB"
FX_GUARANTORS: dict[str, GuarantorRow] = {
    GTOR_INST_GB: GUARANTORS[GTOR_INST_GB],
    GTOR_RGLA_GB: ("rgla_institution", "GB", None, "GBP", None, None),
}
#: The FX twin's obligors: (drawn amount in the leg's own currency, guarantor).
FX_LEGS: dict[str, tuple[float, str]] = {
    "GS-CP-FX-INST-GB": (1_000_000.0, GTOR_INST_GB),
    "GS-CP-FX-RGLA-GB": (1_100_000.0, GTOR_RGLA_GB),
}
#: The FX twin's F-IRB obligor (internal PD + model permission), for the IRB consumer.
FX_FIRB_LEGS: dict[str, tuple[float, str]] = {"GS-CP-FX-FIRB-GB": (1_800_000.0, GTOR_INST_GB)}
#: GBP per USD in the FX twin.
FX_USD_GBP: float = 0.80

#: Per obligor: (drawn amount, guarantor). One SA obligor per guarantor.
LEGS: dict[str, tuple[float, str]] = {
    guarantor.replace("-GTOR-", "-CP-"): (1_000_000.0 + 100_000.0 * i, guarantor)
    for i, guarantor in enumerate(GUARANTORS)
}

#: The IRB twin's F-IRB obligors (internal PD + model permission) and their legs:
#: one whose guarantor weight falls (CRR) and one whose guarantor weight rises past
#: the obligor's own Basel 3.1 IRB weight (the PS1/26 Art. 121(6) floor).
CP_FIRB: str = "GS-CP-FIRB"
CP_FIRB_SOV6: str = "GS-CP-FIRB-SOV6"
FIRB_LEGS: dict[str, tuple[float, str]] = {
    CP_FIRB: (1_800_000.0, GTOR_INST_SOV1),
    CP_FIRB_SOV6: (1_900_000.0, GTOR_INST_SOV6),
}

#: The covered share of every loan (equal seniority, Art. 235(2)).
COVER: float = 0.60
#: Every rated obligor is CQS 5: 150% under CRR Art. 122 and PS1/26 Table 6.
OBLIGOR_CQS: int = 5
FIRB_PD: float = 0.02

#: Guarantor weight per regime, post-fix — hand-derived from the tables above.
EXPECTED_GUARANTOR_RW: dict[str, dict[str, float]] = {
    "crr": {
        GTOR_INST_SOV1: 0.20,
        GTOR_INST_SOV6: 1.50,
        GTOR_INST_GB: 1.00,
        GTOR_INST_SOV3: 1.00,
        GTOR_MDB_SOV2: 0.50,
        GTOR_RGLA_SOV1: 0.20,
        GTOR_PSE_SOV2: 0.50,
        GTOR_PSE_GB: 1.00,
    },
    "b31": {
        GTOR_INST_SOV1: 0.40,
        GTOR_INST_SOV6: 1.50,
        GTOR_INST_GB: 0.40,
        GTOR_INST_SOV3: 0.50,
        GTOR_MDB_SOV2: 0.50,
        GTOR_RGLA_SOV1: 0.20,
        GTOR_PSE_SOV2: 0.50,
        GTOR_PSE_GB: 1.00,
    },
}

_MODEL_FIRB: str = "GS-MODEL-FIRB"
_VALUE_DATE: date = date(2025, 1, 1)
_MATURITY: date = date(2031, 12, 31)
_GUARANTEE_MATURITY: date = date(2032, 12, 31)
_ORIGINAL_MATURITY_YEARS: float = 8.0


def loan_reference(obligor: str) -> str:
    """The obligor's drawn loan reference."""
    return obligor.replace("-CP-", "-LN-")


# ---------------------------------------------------------------------------
# Main public entry point
# ---------------------------------------------------------------------------


def build_reporting_guarantor_sovereign_bundle() -> RawDataBundle:
    """Assemble the registered, all-SA portfolio as a sealed bundle.

    Run it through ``PipelineOrchestrator().run_with_data`` under either regime with
    ``PermissionMode.STANDARDISED``.
    """
    return make_raw_bundle(
        counterparties=_counterparties(LEGS),
        loans=_loans(LEGS),
        ratings=_ratings(LEGS),
        guarantees=_guarantees(LEGS),
    )


def build_guarantor_sovereign_irb_twin_bundle() -> RawDataBundle:
    """The portfolio plus the two F-IRB obligors of ``FIRB_LEGS``.

    Run with ``PermissionMode.IRB``: the model permission routes CP_FIRB and
    CP_FIRB_SOV6 F-IRB, and each guarantor, with no PD, is priced by the IRB stage's
    SA-weight fallback.
    """
    legs = {**LEGS, **FIRB_LEGS}
    return make_raw_bundle(
        counterparties=_counterparties(legs),
        loans=_loans(legs),
        ratings=_ratings(legs),
        model_permissions=_model_permissions(),
        guarantees=_guarantees(legs),
    )


def build_guarantor_fx_cover_bundle(currency: str) -> RawDataBundle:
    """The FX twin of ``FX_LEGS``: every loan and guarantee in ``currency``.

    Carries a USD -> GBP rate, so a USD leg is converted to the GBP reporting
    currency by the pipeline's FX converter. Run with ``PermissionMode.STANDARDISED``.
    """
    return make_raw_bundle(
        counterparties=_counterparties(FX_LEGS, FX_GUARANTORS),
        loans=_loans(FX_LEGS, currency),
        ratings=_ratings(FX_LEGS),
        guarantees=_guarantees(FX_LEGS, currency),
        fx_rates=_fx_rates(),
    )


def build_guarantor_fx_cover_irb_bundle(currency: str) -> RawDataBundle:
    """The FX twin's F-IRB leg (``FX_FIRB_LEGS``), loan and guarantee in ``currency``.

    Run with ``PermissionMode.IRB``: the model permission routes the obligor F-IRB,
    and the GB bank guarantor, with no PD, is priced by the IRB stage's SA-weight
    fallback.
    """
    return make_raw_bundle(
        counterparties=_counterparties(FX_FIRB_LEGS, FX_GUARANTORS),
        loans=_loans(FX_FIRB_LEGS, currency),
        ratings=_ratings(FX_FIRB_LEGS, FX_FIRB_LEGS),
        model_permissions=_model_permissions(),
        guarantees=_guarantees(FX_FIRB_LEGS, currency),
        fx_rates=_fx_rates(),
    )


# ---------------------------------------------------------------------------
# Table builders (private)
# ---------------------------------------------------------------------------


def _counterparties(
    legs: dict[str, tuple[float, str]],
    guarantor_rows: dict[str, GuarantorRow] = GUARANTORS,
) -> pl.DataFrame:
    """The GB corporate obligors and the unrated guarantors (default: all eight)."""
    obligors: list[dict] = [
        {
            "counterparty_reference": ref,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 400_000_000.0,
        }
        for ref in legs
    ]
    guarantors: list[dict] = [
        {
            "counterparty_reference": ref,
            "entity_type": entity_type,
            "country_code": country,
            "sovereign_cqs": sovereign_cqs,
            "local_currency": local_currency,
            "scra_grade": scra_grade,
            "is_equivalent_jurisdiction": equivalent,
        }
        for ref, (
            entity_type,
            country,
            sovereign_cqs,
            local_currency,
            scra_grade,
            equivalent,
        ) in guarantor_rows.items()
    ]
    return pl.DataFrame([*obligors, *guarantors], schema_overrides=dtypes_of(COUNTERPARTY_SCHEMA))


def _ratings(
    legs: dict[str, tuple[float, str]],
    firb_legs: dict[str, tuple[float, str]] = FIRB_LEGS,
) -> pl.DataFrame:
    """CQS 5 external ratings on the SA obligors; an internal PD on the F-IRB ones."""
    external: list[dict] = [
        {
            "rating_reference": f"GS-RTG-{ref}",
            "counterparty_reference": ref,
            "rating_type": "external",
            "rating_agency": "S&P",
            "rating_value": "B",
            "cqs": OBLIGOR_CQS,
            "rating_date": _VALUE_DATE,
        }
        for ref in legs
        if ref not in firb_legs
    ]
    internal: list[dict] = [
        {
            "rating_reference": f"GS-RTG-{ref}",
            "counterparty_reference": ref,
            "rating_type": "internal",
            "pd": FIRB_PD,
            "model_id": _MODEL_FIRB,
            "rating_date": _VALUE_DATE,
        }
        for ref in legs
        if ref in firb_legs
    ]
    return pl.DataFrame([*external, *internal], schema_overrides=dtypes_of(RATINGS_SCHEMA))


def _fx_rates() -> pl.DataFrame:
    """The FX twin's one rate: USD -> GBP at ``FX_USD_GBP``."""
    rows: list[dict] = [{"currency_from": "USD", "currency_to": "GBP", "rate": FX_USD_GBP}]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(FX_RATES_SCHEMA))


def _model_permissions() -> pl.DataFrame:
    """One F-IRB corporate model, for the IRB twin's F-IRB obligors."""
    rows: list[dict] = [
        {"model_id": _MODEL_FIRB, "exposure_class": "corporate", "approach": "foundation_irb"},
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(MODEL_PERMISSIONS_SCHEMA))


def _loans(legs: dict[str, tuple[float, str]], currency: str = "GBP") -> pl.DataFrame:
    """One drawn senior loan per obligor, maturing beyond both reporting dates."""
    rows: list[dict] = [
        {
            "loan_reference": loan_reference(ref),
            "counterparty_reference": ref,
            "product_type": "term_loan",
            "drawn_amount": drawn,
            "interest": 0.0,
            "currency": currency,
            "value_date": _VALUE_DATE,
            "maturity_date": _MATURITY,
            "seniority": "senior",
        }
        for ref, (drawn, _) in legs.items()
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(LOAN_SCHEMA))


def _guarantees(legs: dict[str, tuple[float, str]], currency: str = "GBP") -> pl.DataFrame:
    """One partial guarantee per loan; matched currency, longer maturity."""
    rows: list[dict] = [
        {
            "guarantee_reference": f"GS-GTEE-{ref}",
            "guarantor": guarantor,
            "currency": currency,
            "maturity_date": _GUARANTEE_MATURITY,
            "amount_covered": COVER * drawn,
            "percentage_covered": COVER,
            "beneficiary_type": "loan",
            "beneficiary_reference": loan_reference(ref),
            "protection_type": "guarantee",
            "includes_restructuring": True,
            "original_maturity_years": _ORIGINAL_MATURITY_YEARS,
            "guarantor_seniority": "senior",
            "is_unilaterally_cancellable": False,
            "is_unilaterally_changeable": False,
        }
        for ref, (drawn, guarantor) in legs.items()
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(GUARANTEE_SCHEMA))
