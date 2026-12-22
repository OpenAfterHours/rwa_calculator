"""
Integration tests: the maturity factor scales no more collateral than the exposure (P1.482).

Pipeline position:
    raw tables -> hierarchy -> CRM (haircuts, maturity mismatch, allocation) ->
    F-IRB LGD* / SA E* -> results

CRR and PS1/26 Art. 239(2): CVAM = CVA x (t - t*) / (T - t*), where CVA is "the
volatility adjusted value of the collateral as specified in paragraph 2 of Article
223 or the amount of the exposure, whichever is lower". The engine scaled the whole
pledge and capped the result at the exposure afterwards, so collateral beyond the
exposure made up for the years it did not cover: 1,500,000 of two-year cash on a
1,000,000 three-year F-IRB loan gave 47,005 of RWA under CRR where 379,946 is due.

Hand calculation of the factor, with every date a whole number of years after the
reporting date and days / 365.25 as the year fraction:
    2 years against 3:   (730 or 731 - 91.3) / (1,096 - 91.3)
    2 years against 10:  T capped at five years
Each test therefore compares two books, or states E* from the factor it derives.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from tests.fixtures.small_book import (
    BookResult,
    Regime,
    collateral,
    counterparty,
    internal_rating,
    loan,
    run_book,
)

_REPORTING_YEAR = {"CRR": 2026, "B31": 2027}
_REPORTING_DATE = {"CRR": date(2026, 6, 30), "B31": date(2027, 6, 30)}


def _in_years(regime: Regime, years: int) -> date:
    return date(_REPORTING_YEAR[regime] + years, 6, 30)


def _factor(regime: Regime, protection_years: int, exposure_years: int) -> float:
    """Art. 239(2): (t - 0.25) / (T - 0.25), T no more than five years."""

    def residual(years: int) -> float:
        return (_in_years(regime, years) - _REPORTING_DATE[regime]).days / 365.25

    return (residual(protection_years) - 0.25) / (min(residual(exposure_years), 5.0) - 0.25)


def _cash(
    regime: Regime, reference: str, value: float, *, years: int, **fields: Any
) -> dict[str, Any]:
    return collateral(
        reference,
        "cash",
        value,
        is_eligible_financial_collateral=True,
        maturity_date=_in_years(regime, years),
        original_maturity_years=4.0,
        **fields,
    )


def _secured_firb_loan(regime: Regime, cash: float, *, cash_years: int = 2) -> BookResult:
    return run_book(
        regime,
        counterparties=[counterparty("C1")],
        ratings=[internal_rating("C1", pd=0.01)],
        loans=[loan("L1", "C1", 1_000_000.0, maturity_date=_in_years(regime, 3))],
        collateral=[_cash(regime, "L1", cash, years=cash_years)],
    )


@pytest.mark.parametrize(("regime", "rwa"), [("CRR", 379_945.9), ("B31", 318_612.9)])
def test_firb_collateral_beyond_the_exposure_gives_no_more_relief(
    regime: Regime, rwa: float
) -> None:
    exactly_covered = _secured_firb_loan(regime, 1_000_000.0)
    over_covered = _secured_firb_loan(regime, 1_500_000.0)

    assert exactly_covered.rwa == pytest.approx(rwa, abs=0.1)
    assert over_covered.rwa == pytest.approx(exactly_covered.rwa)


@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_collateral_below_the_exposure_is_scaled_whole(regime: Regime) -> None:
    row = _secured_firb_loan(regime, 600_000.0).row("L1")

    expected = 600_000.0 * _factor(regime, 2, 3)
    assert row["collateral_adjusted_value"] == pytest.approx(expected)


@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_over_collateralised_loan_with_no_mismatch_is_fully_covered(regime: Regime) -> None:
    assert _secured_firb_loan(regime, 1_500_000.0, cash_years=3).rwa == pytest.approx(0.0)


@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_standardised_exposure_value_keeps_the_uncovered_years(regime: Regime) -> None:
    """100,000 lent for ten years, 500,000 of two-year cash: E* = E x (1 - factor)."""
    book = run_book(
        regime,
        irb=False,
        counterparties=[counterparty("C1")],
        loans=[loan("L1", "C1", 100_000.0, maturity_date=_in_years(regime, 10))],
        collateral=[_cash(regime, "L1", 500_000.0, years=2)],
    )

    expected = 100_000.0 * (1.0 - _factor(regime, 2, 10))
    assert book.row("L1")["ead_final"] == pytest.approx(expected)


@pytest.mark.parametrize("regime", ["CRR", "B31"])
@pytest.mark.parametrize("pledged_to", ["counterparty", "facility"])
def test_a_shared_pledge_is_capped_at_the_exposures_it_is_shared_over(
    regime: Regime, pledged_to: str
) -> None:
    """Two loans of 100,000 and 300,000 share 2,000,000 of two-year cash.

    Each keeps the same uncovered share of its own amount, as if it held a pledge
    of its own.
    """
    maturity = _in_years(regime, 10)
    drawn = {"L1": 100_000.0, "L2": 300_000.0}
    book = run_book(
        regime,
        irb=False,
        counterparties=[counterparty("C1")],
        facilities=[
            {
                "facility_reference": "F1",
                "counterparty_reference": "C1",
                "currency": "GBP",
                "limit": 400_000.0,
                "committed": True,
                "product_type": "term",
                "risk_type": "MR",
                "value_date": date(2025, 1, 1),
                "maturity_date": maturity,
            }
        ],
        facility_mappings=[
            {"parent_facility_reference": "F1", "child_reference": ref, "child_type": "loan"}
            for ref in drawn
        ],
        loans=[loan(ref, "C1", amount, maturity_date=maturity) for ref, amount in drawn.items()],
        collateral=[
            _cash(regime, "C1", 2_000_000.0, years=2)
            | {
                "beneficiary_type": pledged_to,
                "beneficiary_reference": "C1" if pledged_to == "counterparty" else "F1",
            }
        ],
    )

    for reference, amount in drawn.items():
        expected = amount * (1.0 - _factor(regime, 2, 10))
        assert book.row(reference)["ead_final"] == pytest.approx(expected), reference


@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_a_shared_pledge_is_sized_on_the_exposures_that_recognise_it(regime: Regime) -> None:
    """An A-IRB loan keeps its own LGD, so it takes no share of the pledge.

    The pledge is then shared over the Standardised loan alone and capped at that
    loan's 100,000, not at the 1,100,000 the counterparty owes in all.
    """
    maturity = _in_years(regime, 10)
    book = run_book(
        regime,
        permissions=[
            {"model_id": "M1", "exposure_class": "corporate", "approach": "advanced_irb"},
            {"model_id": "M1", "exposure_class": "corporate_sme", "approach": "advanced_irb"},
        ],
        counterparties=[counterparty("C1", annual_revenue=1e8, total_assets=1e8)],
        ratings=[internal_rating("C1", pd=0.01)],
        loans=[
            loan("AIRB", "C1", 1_000_000.0, maturity_date=maturity, lgd=0.35),
            loan("SA", "C1", 100_000.0, maturity_date=maturity),
        ],
        collateral=[
            _cash(regime, "C1", 2_000_000.0, years=2)
            | {"beneficiary_type": "counterparty", "beneficiary_reference": "C1"}
        ],
    )
    own_estimate, standardised = book.row("AIRB"), book.row("SA")

    assert own_estimate["approach_applied"] == "advanced_irb"
    assert standardised["approach_applied"] == "standardised"
    assert standardised["collateral_adjusted_value"] == pytest.approx(
        100_000.0 * _factor(regime, 2, 10)
    )
