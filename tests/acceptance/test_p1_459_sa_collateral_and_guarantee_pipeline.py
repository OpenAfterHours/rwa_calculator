"""
P1.459 — an SA guarantee covers what the financial collateral leaves, end to end.

Pipeline position:
    Loader -> HierarchyResolver -> Classifier -> CRMProcessor (FCCM E*, guarantee
        split) -> SACalculator (substitution) -> OutputAggregator -> COREPGenerator

The rule, both regimes, SA: Art. 193(5) subdivides an exposure covered by more
than one form of CRM into the parts each form covers; Art. 235(1) sizes the
covered part Eg = min(GA, E) on the Art. 111 exposure value, which Art. 111(3) and
Art. 228(1) amend to the FCCM E*. So the guarantee covers the exposure the
collateral leaves (the E*-first reading the owner signed off, also where
collateral + guarantee exceed the loan).

Book (reporting date per regime; every loan GBP 1,000,000 drawn, senior, 5y, to
one unrated large corporate; every guarantee GBP 400,000 from one institution
rated CQS 2; GBP cash collateral, no haircut):

    loan         cash      E*        Eg = min(400k, E*)   uncovered
    L_AT         600,000   400,000   400,000              0          (boundary)
    L_PAST       800,000   200,000   200,000              0          (past the clamp)
    L_SHORT      300,000   700,000   400,000              300,000    (short of it)
    L_NOCOLL     -         1,000,000 400,000              600,000    (control)

Risk weights come from the resolved pack (LESSONS A4): the guarantor g is the
CQS 2 institution weight (CRR Art. 120 Table 3 / PS1/26 Art. 120 Table 3 ECRA),
the obligor r the unrated corporate weight (Art. 122). RWEA = Eg x g + En x r.

Pre-fix the cover fraction GA / E was taken on the gross E and applied to E*:
L_AT 160k / 240k, L_PAST 80k / 120k, L_SHORT 280k / 420k — RWEA CRR 320,000 /
160,000 / 560,000 and B31 288,000 / 144,000 / 504,000 for the three collateralised
loans. L_NOCOLL is unchanged by construction.

Reporting: each leg's collateral now sits on the uncovered leg, so on every
C 07.00 / OF 07.00 sheet col 0150 (E*) equals col 0200 (exposure value).

References:
- CRR Art. 111(3), 193(5), 228(1), 235(1); PS1/26 Art. 111(3), 191A(2)(d),
  193(5), 228(1), 235(1)(a)-(c)
- CRR / PS1/26 Annex II C 07.00 / OF 07.00 cols 0090-0150, 0200
- tests/unit/crm/test_guarantee_post_collateral_split.py (the split itself)
"""

from __future__ import annotations

from datetime import date
from functools import cache
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.bundles import OutputFloorSummary, RawDataBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.domain.enums import CQS
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.rulebook.resolve import resolve
from tests.fixtures.raw_bundle import make_raw_bundle

_REGIMES: tuple[str, ...] = ("crr", "b31")
_FRAMEWORK: dict[str, str] = {"crr": "CRR", "b31": "BASEL_3_1"}
_REPORTING_DATE: dict[str, date] = {"crr": date(2026, 6, 30), "b31": date(2027, 6, 30)}

_DRAWN = 1_000_000.0
_GUARANTEE = 400_000.0
_BORROWER = "CP_P459_CORP"
_BANK = "CP_P459_BANK"

#: loan -> cash collateral pledged against it (None: no collateral).
_LOANS: dict[str, float | None] = {
    "L_AT": 600_000.0,
    "L_PAST": 800_000.0,
    "L_SHORT": 300_000.0,
    "L_NOCOLL": None,
}

#: loan -> (Eg, En): the covered and uncovered EAD under Art. 235(1) on E*.
_EXPECTED_LEGS: dict[str, tuple[float, float]] = {
    "L_AT": (400_000.0, 0.0),
    "L_PAST": (200_000.0, 0.0),
    "L_SHORT": (400_000.0, 300_000.0),
    "L_NOCOLL": (400_000.0, 600_000.0),
}

_PACKS = {regime: resolve(regime, _REPORTING_DATE[regime]) for regime in _REGIMES}

#: g — CQS 2 institution: CRR Art. 120 Table 3 / PS1/26 Art. 120 Table 3 (ECRA).
_GUARANTOR_RW: dict[str, float] = {
    "crr": float(dict(_PACKS["crr"].lookup("institution_rw_crr").entries)[CQS.CQS2]),
    "b31": float(dict(_PACKS["b31"].lookup("institution_rw_b31_ecra").entries)[CQS.CQS2]),
}
#: r — unrated corporate: CRR Art. 122(2) / PS1/26 Art. 122(2).
_OBLIGOR_RW: dict[str, float] = {
    "crr": float(dict(_PACKS["crr"].lookup("corporate_risk_weights").entries)[CQS.UNRATED]),
    "b31": float(dict(_PACKS["b31"].lookup("b31_corporate_risk_weights").entries)[None]),
}


def _bundle() -> RawDataBundle:
    counterparties = pl.DataFrame(
        [
            {
                "counterparty_reference": _BORROWER,
                "counterparty_name": _BORROWER,
                "entity_type": "corporate",
                "country_code": "GB",
                "is_sme": False,
                "annual_revenue": 500_000_000.0,
            },
            {
                "counterparty_reference": _BANK,
                "counterparty_name": _BANK,
                "entity_type": "institution",
                "country_code": "GB",
            },
        ]
    )
    loan_base: dict[str, Any] = {
        "product_type": "TERM_LOAN",
        "book_code": "BANK",
        "counterparty_reference": _BORROWER,
        "value_date": date(2025, 1, 1),
        "maturity_date": date(2031, 1, 1),
        "currency": "GBP",
        "seniority": "senior",
        "risk_type": "FR",
        "interest": 0.0,
        "drawn_amount": _DRAWN,
    }
    loans = pl.DataFrame([{**loan_base, "loan_reference": loan} for loan in _LOANS])
    collateral = pl.DataFrame(
        [
            {
                "collateral_reference": f"C_{loan}",
                "beneficiary_type": "loan",
                "beneficiary_reference": loan,
                "collateral_type": "cash",
                "is_eligible_financial_collateral": True,
                "market_value": cash,
                "currency": "GBP",
                "maturity_date": date(2035, 1, 1),
                "liquidation_period_days": 10,
            }
            for loan, cash in _LOANS.items()
            if cash is not None
        ]
    )
    guarantees = pl.DataFrame(
        [
            {
                "guarantee_reference": f"G_{loan}",
                "guarantee_type": "guarantee",
                "guarantor": _BANK,
                "currency": "GBP",
                "maturity_date": date(2031, 1, 1),
                "amount_covered": _GUARANTEE,
                "beneficiary_type": "loan",
                "beneficiary_reference": loan,
                "protection_type": "guarantee",
                "includes_restructuring": True,
            }
            for loan in _LOANS
        ]
    )
    ratings = pl.DataFrame(
        [
            {
                "rating_reference": "R_BANK",
                "counterparty_reference": _BANK,
                "rating_type": "external",
                "rating_agency": "SP",
                "rating_value": "A",
                "cqs": 2,
                "rating_date": date(2025, 6, 1),
                "is_solicited": True,
            }
        ]
    )
    return make_raw_bundle(
        loans=loans,
        counterparties=counterparties,
        collateral=collateral,
        guarantees=guarantees,
        ratings=ratings,
    )


@cache
def _run(
    regime: str,
) -> tuple[pl.DataFrame, dict[str, pl.DataFrame], OutputFloorSummary | None]:
    """The book through one regime: (results, C 07.00 / OF 07.00 sheets, floor)."""
    factory = CalculationConfig.crr if regime == "crr" else CalculationConfig.basel_3_1
    config = factory(
        reporting_date=_REPORTING_DATE[regime], permission_mode=PermissionMode.STANDARDISED
    )
    result = PipelineOrchestrator().run_with_data(_bundle(), config)
    corep = COREPGenerator().generate_from_lazyframe(
        result.results,
        framework=_FRAMEWORK[regime],
        output_floor_summary=result.output_floor_summary,
    )
    assert corep.c07_00, f"{regime}: no C 07.00 sheet was emitted at all"
    return result.results.collect(), corep.c07_00, result.output_floor_summary


def _legs(results: pl.DataFrame, loan: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """(covered leg, uncovered leg) of one loan."""
    rows = results.filter(pl.col("parent_exposure_reference") == loan)
    covered = rows.filter(pl.col("exposure_reference").str.contains("__G_"))
    uncovered = rows.filter(pl.col("exposure_reference").str.contains("__REM"))
    assert covered.height == 1, f"{loan}: expected one guarantor leg, got {covered.height}"
    assert uncovered.height == 1, f"{loan}: expected one __REM leg, got {uncovered.height}"
    return covered.row(0, named=True), uncovered.row(0, named=True)


@pytest.mark.parametrize("loan", list(_LOANS))
@pytest.mark.parametrize("regime", _REGIMES)
def test_guarantee_covers_the_exposure_the_collateral_leaves(regime: str, loan: str) -> None:
    """Each loan's covered and uncovered EAD, weights and RWEA, absolute.

    Arrange: the four-loan book.
    Act:     PipelineOrchestrator.run_with_data, SA, per regime.
    Assert:  the guarantor leg carries Eg = min(400k, E*) at the guarantor's
             weight, the obligor leg the rest of E* at its own, and the loan's
             RWEA is Eg x g + En x r.
    """
    # Arrange
    covered_ead, uncovered_ead = _EXPECTED_LEGS[loan]
    g, r = _GUARANTOR_RW[regime], _OBLIGOR_RW[regime]
    assert g < r, f"{regime}: the guarantee must be beneficial or nothing is substituted"

    # Act
    covered, uncovered = _legs(_run(regime)[0], loan)

    # Assert
    assert covered["ead_final"] == pytest.approx(covered_ead, abs=1e-6)
    assert uncovered["ead_final"] == pytest.approx(uncovered_ead, abs=1e-6)
    assert covered["risk_weight"] == pytest.approx(g, abs=1e-12)
    assert covered["rwa_final"] + uncovered["rwa_final"] == pytest.approx(
        covered_ead * g + uncovered_ead * r, abs=1e-3
    ), f"{regime} {loan}: RWEA is not Eg x g + En x r"


@pytest.mark.parametrize("regime", _REGIMES)
def test_book_rwea_and_output_floor_inputs(regime: str) -> None:
    """The book's total RWEA, and (Basel 3.1) the floor's S-TREA and U-TREA with it.

    Arrange: the four-loan book, all SA.
    Act:     one run per regime.
    Assert:  total RWEA = sum over loans of Eg x g + En x r; under Basel 3.1 the
             output floor's U-TREA and S-TREA both equal it (an all-SA book).
    Expected: CRR 1,600,000 / B31 1,320,000 (= U-TREA = S-TREA).
    Pre-fix (measured): CRR 1,840,000 / B31 1,656,000, all of the excess on
             the three collateralised loans.
    """
    # Arrange
    g, r = _GUARANTOR_RW[regime], _OBLIGOR_RW[regime]
    expected = sum(eg * g + en * r for eg, en in _EXPECTED_LEGS.values())

    # Act
    results, _sheets, floor = _run(regime)

    # Assert
    book = results.filter(pl.col("parent_exposure_reference").is_in(list(_LOANS)))
    assert book["rwa_final"].sum() == pytest.approx(expected, abs=1e-3)
    if regime == "b31":
        assert floor is not None, "Basel 3.1 run published no output-floor summary"
        assert floor.u_trea == pytest.approx(expected, abs=1e-3)
        assert floor.s_trea == pytest.approx(expected, abs=1e-3)


@pytest.mark.parametrize("regime", _REGIMES)
def test_every_c07_sheet_ties_e_star_to_exposure_value(regime: str) -> None:
    """C 07.00 / OF 07.00 col 0150 (E*) = col 0200 (exposure value) on each sheet.

    Arrange: the four-loan book (on-balance-sheet loans, so no CCF between them).
    Act:     the COREP generator over the run.
    Assert:  the corporate (obligor) and institution (guarantor) sheets both
             report collateral and substitution, and on row 0010 of every sheet
             col 0150 equals col 0200.

    The tie also held pre-fix (smaller legs, pro-rated collateral). What it
    guards is WHERE the fix puts the collateral: with the new leg sizes but the
    collateral still pro-rated across the legs, measured, the corporate sheet
    reports col 0150 1,420,000 against col 0200 900,000.
    """
    # Arrange / Act
    sheets = _run(regime)[1]

    # Assert
    for name in ("corporate", "institution"):
        assert name in sheets, f"{regime}: no {name} sheet - the book did not reach it"
    for name, sheet in sheets.items():
        total = sheet.filter(pl.col("row_ref") == "0010")
        if total.height == 0 or "0150" not in sheet.columns or "0200" not in sheet.columns:
            continue
        e_star, exposure_value = total["0150"][0], total["0200"][0]
        if e_star is None and exposure_value is None:
            continue
        assert e_star == pytest.approx(exposure_value, abs=1e-3), (
            f"{regime} {name}: col 0150 {e_star} != col 0200 {exposure_value}"
        )
