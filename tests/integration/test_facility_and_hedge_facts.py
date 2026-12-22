"""
Facts stated about a facility, its limits and a currency hedge reach the result.

- A default flagged on a facility covers everything drawn under it and its unused
  headroom, at any depth of sub-facility (CRR / PS1/26 Art. 178(1): the definition
  may be applied "at the level of an individual credit facility").
- A stated original maturity splits an "other commitment" between the 50% and the
  20% conversion factor (CRR Annex I items 2(b)(ii) and 3(b)(i)), and outranks the
  dates.
- A currency hedge that covers 90% of the instalments takes the exposure out of the
  1.5 times multiplier (PS1/26 Art. 123B(2)(a)(ii)).

All three were accepted, validated and documented, and changed nothing: the unified
exposure frame did not carry them (pipeline review, 2026-12-21).
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.small_book import (
    BookResult,
    Regime,
    contingent,
    counterparty,
    external_rating,
    facility,
    loan,
    run_book,
)

REGIMES: tuple[Regime, ...] = ("CRR", "B31")
DEFAULT_WEIGHT = 1.5
#: CQS 3 corporate: Table 6 of both regimes, less B31's own 75% step.
PERFORMING_WEIGHT = {"CRR": 1.0, "B31": 0.75}


def _mapping(parent: str, child: str, child_type: str) -> dict[str, Any]:
    return {"parent_facility_reference": parent, "child_reference": child, "child_type": child_type}


def _weights(book: BookResult) -> dict[str, float]:
    rows = book.results.filter(book.results["ead_final"] > 0).to_dicts()
    return {row["exposure_reference"]: row["risk_weight"] for row in rows}


def _facility_tree(regime: Regime, defaulted: str | None) -> BookResult:
    """GROUP over LINE over a loan and a contingent, beside SISTER with its own loan."""
    lines = [
        facility(ref, "C1", limit, is_defaulted=ref == defaulted)
        for ref, limit in (("GROUP", 10e6), ("LINE", 3e6), ("SISTER", 3e6))
    ]
    return run_book(
        regime,
        irb=False,
        counterparties=[counterparty("C1")],
        ratings=[external_rating("C1", cqs=3)],
        facilities=lines,
        loans=[loan("DRAWN", "C1", 1e6), loan("OTHER", "C1", 1e6)],
        contingents=[contingent("ISSUED", "C1", 1e6)],
        facility_mappings=[
            _mapping("GROUP", "LINE", "facility"),
            _mapping("GROUP", "SISTER", "facility"),
            _mapping("LINE", "DRAWN", "loan"),
            _mapping("LINE", "ISSUED", "contingent"),
            _mapping("SISTER", "OTHER", "loan"),
        ],
    )


@pytest.mark.parametrize("regime", REGIMES)
def test_a_default_on_a_facility_covers_what_is_drawn_under_it(regime: Regime) -> None:
    """The line in default takes its loan, its contingent and its headroom, no more."""
    weights = _weights(_facility_tree(regime, defaulted="LINE"))

    performing = PERFORMING_WEIGHT[regime]
    assert weights == {
        "DRAWN": DEFAULT_WEIGHT,
        "ISSUED": DEFAULT_WEIGHT,
        "GROUP_UNDRAWN_LINE": DEFAULT_WEIGHT,
        "OTHER": performing,
        "GROUP_UNDRAWN_SISTER": performing,
        "GROUP_UNDRAWN_RESIDUAL": performing,
    }


@pytest.mark.parametrize("regime", REGIMES)
def test_a_default_on_an_umbrella_covers_every_line_below_it(regime: Regime) -> None:
    """Nothing under a facility in default stays performing."""
    weights = _weights(_facility_tree(regime, defaulted="GROUP"))

    assert set(weights.values()) == {DEFAULT_WEIGHT}


@pytest.mark.parametrize("regime", REGIMES)
def test_a_loan_in_default_does_not_reach_up_to_its_facility(regime: Regime) -> None:
    """The flag is read where it is stated: a loan's default is that loan's."""
    book = run_book(
        regime,
        irb=False,
        counterparties=[counterparty("C1")],
        ratings=[external_rating("C1", cqs=3)],
        facilities=[facility("LINE", "C1", 3e6)],
        loans=[loan("DRAWN", "C1", 1e6, is_defaulted=True)],
        facility_mappings=[_mapping("LINE", "DRAWN", "loan")],
    )

    assert _weights(book) == {"DRAWN": 1.5, "LINE_UNDRAWN": PERFORMING_WEIGHT[regime]}


@pytest.mark.parametrize("booking", ["contingents", "facilities"])
@pytest.mark.parametrize(
    ("stated_years", "conversion_factor"),
    [(None, 0.5), (0.5, 0.2), (1.0, 0.2), (3.0, 0.5)],
)
def test_a_stated_original_maturity_splits_other_commitments_under_crr(
    booking: str, stated_years: float | None, conversion_factor: float
) -> None:
    """The dates say five years; the stated figure outranks them."""
    build = {"contingents": contingent, "facilities": facility}[booking]
    row = build("X", "C1", 1e6, risk_type="OC", original_maturity_years=stated_years)

    book = run_book("CRR", irb=False, counterparties=[counterparty("C1")], **{booking: [row]})

    assert book.row("X")["ead_final"] == pytest.approx(conversion_factor * 1e6)


@pytest.mark.parametrize(
    ("hedge", "multiplier"),
    [
        ({}, 1.5),
        ({"is_hedged": True}, 1.0),
        ({"hedge_coverage_ratio": 0.89}, 1.5),
        ({"hedge_coverage_ratio": 0.90}, 1.0),
    ],
    ids=["none", "attested", "covers_89pc", "covers_90pc"],
)
def test_a_currency_hedge_lifts_the_basel_31_multiplier(
    hedge: dict[str, Any], multiplier: float
) -> None:
    """A retail loan in dollars to a borrower paid in sterling."""
    book = run_book(
        "B31",
        irb=False,
        counterparties=[counterparty("P1", "individual", borrower_income_currency="GBP")],
        loans=[
            loan("L", "P1", 50_000.0, currency="USD", **hedge),
            loan("STERLING", "P1", 50_000.0),
        ],
        fx_rates=[{"currency_from": "USD", "currency_to": "GBP", "rate": 1.0}],
    )

    assert book.row("L")["risk_weight"] == pytest.approx(
        multiplier * book.row("STERLING")["risk_weight"]
    )
