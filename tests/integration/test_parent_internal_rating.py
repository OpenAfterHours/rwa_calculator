"""
A subsidiary with no internal rating takes its parent's; a counterparty outside any
group does not, and goes to the Standardised Approach.

The firm decided this on 2026-12-22 (plan item P1.464). CRR and PS1/26 Art. 172(1)(d)
ask for each legal entity to be rated separately, so the run names every obligor it
priced on a parent's rating. It used to do so without a word.

References:
- CRR Art. 172(1)(d) / PS1/26 Art. 172(1)(d)
- docs/specifications/common/hierarchy-classification.md (rating inheritance)
"""

from __future__ import annotations

import pytest

from rwa_calc.contracts.errors import ERROR_INTERNAL_RATING_INHERITED
from tests.fixtures.small_book import (
    BookResult,
    Regime,
    counterparty,
    internal_rating,
    loan,
    run_book,
)

OBLIGORS = ("SUB", "RATED_SUB", "ALONE", "SUB_OF_UNRATED")


def _book(regime: Regime, *, irb: bool = True) -> BookResult:
    return run_book(
        regime,
        irb=irb,
        counterparties=[counterparty(name) for name in (*OBLIGORS, "PARENT", "UNRATED_PARENT")],
        org_mappings=[
            {"parent_counterparty_reference": parent, "child_counterparty_reference": child}
            for parent, child in (
                ("PARENT", "SUB"),
                ("PARENT", "RATED_SUB"),
                ("UNRATED_PARENT", "SUB_OF_UNRATED"),
            )
        ],
        ratings=[internal_rating("PARENT", pd=0.005), internal_rating("RATED_SUB", pd=0.02)],
        loans=[loan(name, name, 1_000_000.0) for name in OBLIGORS],
    )


@pytest.fixture(scope="module", params=["CRR", "B31"])
def book(request: pytest.FixtureRequest) -> BookResult:
    """One loan to each kind of obligor, with foundation IRB permission."""
    return _book(request.param)


def test_a_subsidiary_takes_its_parents_rating(book: BookResult) -> None:
    """The unrated subsidiary is on IRB at the parent's PD."""
    row = book.row("SUB")
    assert (row["approach_applied"], row["pd"]) == ("foundation_irb", 0.005)


def test_a_subsidiary_with_its_own_rating_keeps_it(book: BookResult) -> None:
    """Group membership does not replace a rating the firm has given."""
    row = book.row("RATED_SUB")
    assert (row["approach_applied"], row["pd"]) == ("foundation_irb", 0.02)


@pytest.mark.parametrize("obligor", ["ALONE", "SUB_OF_UNRATED"])
def test_an_obligor_with_no_rating_to_take_is_standardised(book: BookResult, obligor: str) -> None:
    """No group, or a group with no rating, means the Standardised Approach at 100%."""
    row = book.row(obligor)
    assert (row["approach_applied"], row["rwa_final"]) == (
        "standardised",
        pytest.approx(1_000_000.0),
    )


def test_the_run_names_who_was_priced_on_a_parents_rating(book: BookResult) -> None:
    """One warning, naming the subsidiary and the parent, and nobody else."""
    (error,) = [e for e in book.bundle.errors if e.code == ERROR_INTERNAL_RATING_INHERITED]

    assert "SUB (PARENT)." in error.message
    assert error.actual_value == "1"
    assert error.regulatory_reference == "CRR Art. 172(1)(d); PRA PS1/26 Art. 172(1)(d)"


def test_a_standardised_run_says_nothing() -> None:
    """No internal rating prices anything there, so there is nothing to name."""
    assert ERROR_INTERNAL_RATING_INHERITED not in _book("B31", irb=False).codes
