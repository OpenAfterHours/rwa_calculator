"""
The same facts attract the same capital, however the exposure is booked.

A drawn loan, an off-balance-sheet item at a 100% conversion factor and an undrawn
commitment at a 100% conversion factor have the same exposure value, so a fact that
all three input tables can state (a default, a receivables pool's loss estimate, a
subordinated ranking) must move all three by the same amount. The tables are three
schemas and three code paths into one unified frame, and the pipeline review of
2026-12-21 found facts that only the loans path carried: a facility flagged as
defaulted was priced as performing, and a purchased-receivables pool booked as a
commitment lost its 100% LGD.

Each fact is priced against a plain exposure of the same obligor type, so a fact
that stopped having any effect at all would fail too.

References:
- CRR Art. 127, 178 / PS1/26 Art. 127, 178: exposures in default
- CRR Art. 160(2), 160(6), 161(1)(e)-(g): purchased corporate receivables
- tests/contracts/test_input_columns_reach_the_engine.py (that the column arrives)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from tests.fixtures.small_book import (
    BookResult,
    Regime,
    contingent,
    counterparty,
    external_rating,
    facility,
    internal_rating,
    loan,
    run_book,
)

EXPOSURE = 1_000_000.0
BOOKINGS = ("loan", "contingent", "facility")


@dataclass(frozen=True)
class Fact:
    """Something a firm states about an exposure, and how the obligor is rated."""

    name: str
    row: dict[str, Any]
    pd: float | None = None
    cqs: int | None = None
    #: A pool the firm's model covers but cannot give a PD for (Art. 160(2)).
    unestimated: bool = False
    #: What the comparison row states instead; nothing, for most facts.
    plain: dict[str, Any] = field(default_factory=dict)


FACTS = (
    Fact("default_sa", {"is_defaulted": True}, cqs=3),
    Fact("default_firb", {"is_defaulted": True}, pd=0.01),
    Fact("subordinated_claim", {"seniority": "subordinated"}, pd=0.01),
    Fact("subordinated_pool", {"purchased_receivables_subtype": "subordinated"}, pd=0.01),
    Fact("dilution_risk", {"purchased_receivables_subtype": "dilution_risk"}, pd=0.01),
    Fact(
        "pool_loss_estimate",
        {"purchased_receivables_subtype": "senior", "el_estimate": 0.0045},
        unestimated=True,
        plain={"purchased_receivables_subtype": "senior"},
    ),
    Fact(
        "dilution_loss_estimate",
        {"purchased_receivables_subtype": "dilution_risk", "el_dilution_estimate": 0.01},
        unestimated=True,
        plain={"purchased_receivables_subtype": "dilution_risk"},
    ),
    Fact("one_day_maturity_floor", {"effective_maturity": 0.25}, pd=0.01),
)


def _book(regime: Regime) -> BookResult:
    """Every fact and its plain twin, each to its own obligor, booked three ways."""
    build = {"loan": loan, "contingent": contingent, "facility": facility}
    tables: dict[str, list[dict[str, Any]]] = {
        "counterparties": [],
        "ratings": [],
        "loans": [],
        "contingents": [],
        "facilities": [],
    }
    table_of = {"loan": "loans", "contingent": "contingents", "facility": "facilities"}
    for fact in FACTS:
        for booking in BOOKINGS:
            for variant, stated in (("fact", fact.row), ("plain", fact.plain)):
                reference = f"{fact.name}-{booking}-{variant}"
                tables["counterparties"].append(counterparty(reference))
                if fact.pd is not None or fact.unestimated:
                    tables["ratings"].append(internal_rating(reference, pd=fact.pd))
                if fact.cqs is not None:
                    tables["ratings"].append(external_rating(reference, cqs=fact.cqs))
                tables[table_of[booking]].append(
                    build[booking](reference, reference, EXPOSURE, **stated)
                )
    return run_book(regime, **tables)


@pytest.fixture(scope="module", params=["CRR", "B31"])
def book(request: pytest.FixtureRequest) -> BookResult:
    """All facts priced in one run of the regime."""
    return _book(request.param)


def _capital(book: BookResult, reference: str) -> tuple[float, float]:
    """RWA and expected loss of one exposure, before the output floor."""
    row = book.row(reference)
    rwa = row["rwa_pre_floor"] if row.get("rwa_pre_floor") is not None else row["rwa_final"]
    return rwa, row.get("expected_loss") or 0.0


@pytest.mark.parametrize("booking", ["contingent", "facility"])
@pytest.mark.parametrize("fact", FACTS, ids=lambda fact: fact.name)
def test_a_fact_costs_the_same_off_balance_sheet_as_on_a_loan(
    book: BookResult, fact: Fact, booking: str
) -> None:
    """A contingent or an undrawn commitment at 100% conversion is priced as the loan."""
    assert _capital(book, f"{fact.name}-{booking}-fact") == pytest.approx(
        _capital(book, f"{fact.name}-loan-fact")
    )


@pytest.mark.parametrize("booking", BOOKINGS)
@pytest.mark.parametrize("fact", FACTS, ids=lambda fact: fact.name)
def test_a_stated_fact_changes_the_capital(book: BookResult, fact: Fact, booking: str) -> None:
    """The comparison above cannot pass because the fact does nothing anywhere."""
    assert _capital(book, f"{fact.name}-{booking}-fact") != pytest.approx(
        _capital(book, f"{fact.name}-{booking}-plain")
    )


@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_a_holding_costs_the_same_whichever_value_column_states_it(regime: Regime) -> None:
    """A holding with only a carrying value had no exposure value at all."""
    capital = [
        run_book(
            regime,
            irb=False,
            counterparties=[counterparty("E1")],
            equity_exposures=[
                {
                    "exposure_reference": "Q1",
                    "counterparty_reference": "E1",
                    "equity_type": "listed",
                    "currency": "GBP",
                    column: EXPOSURE,
                }
            ],
        ).rwa
        for column in ("fair_value", "carrying_value")
    ]

    assert capital[0] > 0.0
    assert capital[1] == pytest.approx(capital[0])
