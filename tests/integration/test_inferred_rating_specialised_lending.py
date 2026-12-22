"""
An inferred rating never prices a specialised-lending exposure (Basel 3.1).

PS1/26 Art. 122B(1) prices a specialised-lending exposure on "a relevant issue-specific
credit assessment by a nominated ECAI", and Art. 139(2B) says paragraphs 2 and 2A, the routes by which an
issuer's or another issue's assessment is borrowed, "do not apply for the purposes of
Article 122B(1)". Two input flags say an assessment is borrowed. The engine read
``rating_is_issue_specific`` and never ``rating_is_inferred``, so a firm that set only
the flag named after the fact kept the borrowed weight.

References:
- PS1/26 Art. 122B(1)-(2), 139(2)-(2B)
- tests/acceptance/basel31/test_p2_44_sa_sl_inferred_rating_disapplied.py (both flags set)
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.small_book import counterparty, external_rating, loan, run_book

#: Art. 122B(2)(a): an unrated object-finance exposure. Art. 122(2): CQS 1 corporate.
UNRATED_OBJECT_FINANCE = 1.0
CQS_1 = 0.2


def _risk_weight(
    rating: dict[str, Any], *, object_finance: bool = True, regime: str = "B31"
) -> float:
    lending = (
        [{"counterparty_reference": "SPV", "sl_type": "object_finance"}] if object_finance else []
    )
    book = run_book(
        regime,  # ty: ignore[invalid-argument-type]
        irb=False,
        counterparties=[counterparty("SPV")],
        ratings=[external_rating("SPV", cqs=1, **rating)],
        loans=[loan("L", "SPV", 1_000_000.0)],
        **({"specialised_lending": lending} if lending else {}),
    )
    return book.row("L")["risk_weight"]


@pytest.mark.parametrize(
    "borrowed",
    [
        {"rating_is_inferred": True},
        {"rating_is_issue_specific": False},
        {"rating_is_inferred": True, "rating_is_issue_specific": False},
    ],
    ids=["inferred", "not_issue_specific", "both"],
)
def test_a_borrowed_rating_leaves_specialised_lending_unrated(borrowed: dict[str, Any]) -> None:
    """Either flag alone says the assessment is not directly applicable."""
    assert _risk_weight(borrowed) == pytest.approx(UNRATED_OBJECT_FINANCE)


def test_a_directly_applicable_rating_prices_specialised_lending() -> None:
    """Art. 122B(1): the exposure's own assessment is used."""
    assert _risk_weight({}) == pytest.approx(CQS_1)


def test_an_inferred_rating_still_prices_an_ordinary_corporate() -> None:
    """Art. 139(2B) reaches Art. 122B(1) only."""
    assert _risk_weight({"rating_is_inferred": True}, object_finance=False) == pytest.approx(CQS_1)


def test_an_inferred_rating_still_prices_specialised_lending_under_crr() -> None:
    """CRR Art. 139 has no paragraph 2B."""
    assert _risk_weight({"rating_is_inferred": True}, regime="CRR") == pytest.approx(CQS_1)
