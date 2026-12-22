"""
Integration tests: a bank is a financial sector entity without a second input.

Pipeline position:
    raw tables -> classifier (FSE status, large-FSE multiplier) -> CRM (guarantor
    status) -> F-IRB (supervisory LGD, correlation) -> results

CRR Art. 4(1)(27) lists "(a) an institution; (b) a financial institution" among
financial sector entities, and PS1/26 Art. 161(1)(a) gives senior exposures to a
financial sector entity the 45% supervisory LGD, against 40% in (aa) for other
corporates. The engine read only the firm's ``is_financial_sector_entity`` flag,
whose default is False, so a book that named its obligor ``bank`` and set nothing
else was priced at 40% under Basel 3.1, and at the unmultiplied correlation in
both regimes however large the bank (Art. 153(2)). No finding was raised.

The guarantee tests cover the same status on the protection provider (P1.503):
PS1/26 Art. 236(1)(a)(i) prices the covered part with "the correlation coefficient
that would be assigned to a comparable direct exposure to the protection provider".

Hand calculation, 1,000,000 senior, PD 2%, M = date(2030, 1, 1) less the reporting
date, by the Art. 153(1) function with R x 1.25 where the entity is large.
"""

from __future__ import annotations

from typing import Any

import pytest

from rwa_calc.contracts.errors import ERROR_LFSE_ASSETS_NULL
from tests.fixtures.small_book import (
    BookResult,
    Regime,
    counterparty,
    guarantee,
    internal_rating,
    loan,
    run_book,
)

_LARGE = 90_000_000_000.0
_SMALL = 900_000_000.0

_AMOUNT = 1_000_000.0


def _direct(regime: Regime, entity_type: str, pd: float = 0.02, **fields: Any) -> BookResult:
    return run_book(
        regime,
        counterparties=[counterparty("C1", entity_type, **fields)],
        ratings=[internal_rating("C1", pd=pd)],
        loans=[loan("L1", "C1", _AMOUNT)],
    )


def _guaranteed(regime: Regime, entity_type: str, **fields: Any) -> BookResult:
    return run_book(
        regime,
        counterparties=[counterparty("C1"), counterparty("B1", entity_type, **fields)],
        ratings=[internal_rating("C1", pd=0.05), internal_rating("B1", pd=0.005)],
        loans=[loan("L1", "C1", _AMOUNT)],
        guarantees=[guarantee("L1", "B1", _AMOUNT)],
    )


# =============================================================================
# The obligor
# =============================================================================


@pytest.mark.parametrize("entity_type", ["institution", "bank", "financial_institution"])
@pytest.mark.parametrize(
    ("regime", "total_assets", "lgd", "rwa"),
    [
        ("CRR", _SMALL, 0.45, 1_353_235.0),
        ("CRR", _LARGE, 0.45, 1_681_943.0),
        ("B31", _SMALL, 0.45, 1_149_414.0),
        ("B31", _LARGE, 0.45, 1_428_612.0),
    ],
)
def test_bank_is_priced_as_financial_sector_entity_without_the_flag(
    regime: Regime, total_assets: float, lgd: float, rwa: float, entity_type: str
) -> None:
    book = _direct(regime, entity_type, total_assets=total_assets)

    assert book.row("L1")["approach_applied"] == "foundation_irb"
    assert book.row("L1")["lgd_floored"] == pytest.approx(lgd)
    assert book.rwa == pytest.approx(rwa, abs=1.0)


@pytest.mark.parametrize("regime", ["CRR", "B31"])
@pytest.mark.parametrize("total_assets", [_SMALL, _LARGE])
def test_the_flag_changes_nothing_on_a_bank(regime: Regime, total_assets: float) -> None:
    unflagged = _direct(regime, "bank", total_assets=total_assets)
    flagged = _direct(regime, "bank", total_assets=total_assets, is_financial_sector_entity=True)

    assert unflagged.rwa == pytest.approx(flagged.rwa)


def test_an_unflagged_corporate_keeps_the_non_financial_lgd() -> None:
    row = _direct("B31", "corporate", total_assets=_LARGE).row("L1")

    assert row["lgd_floored"] == pytest.approx(0.40)


# =============================================================================
# The missing-size finding
# =============================================================================


@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_a_bank_of_unknown_size_is_reported_in_an_irb_run(regime: Regime) -> None:
    assert ERROR_LFSE_ASSETS_NULL in _direct(regime, "bank", total_assets=None).codes


@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_a_bank_of_unknown_size_is_not_reported_in_a_standardised_run(regime: Regime) -> None:
    book = run_book(
        regime,
        irb=False,
        counterparties=[counterparty("C1", "bank", total_assets=None)],
        loans=[loan("L1", "C1", _AMOUNT)],
    )

    assert ERROR_LFSE_ASSETS_NULL not in book.codes


# =============================================================================
# The guarantor (P1.503)
# =============================================================================


@pytest.mark.parametrize("regime", ["CRR", "B31"])
@pytest.mark.parametrize("total_assets", [_SMALL, _LARGE])
@pytest.mark.parametrize("entity_type", ["bank", "institution"])
def test_bank_guarantee_is_priced_as_a_direct_exposure_to_the_bank(
    regime: Regime, total_assets: float, entity_type: str
) -> None:
    guaranteed = _guaranteed(regime, entity_type, total_assets=total_assets)
    direct = _direct(regime, entity_type, pd=0.005, total_assets=total_assets)

    assert guaranteed.rwa == pytest.approx(direct.rwa)


def test_flagged_corporate_guarantor_takes_the_financial_sector_lgd() -> None:
    fields = {"total_assets": _LARGE, "is_financial_sector_entity": True}

    guaranteed = _guaranteed("B31", "corporate", **fields)
    direct = _direct("B31", "corporate", pd=0.005, **fields)

    assert guaranteed.rwa == pytest.approx(direct.rwa)


def test_the_borrowers_own_multiplier_does_not_pass_to_the_guarantor() -> None:
    """A large financial borrower, guaranteed by a small non-financial corporate."""

    def book(borrower: dict[str, Any]) -> BookResult:
        return run_book(
            "B31",
            counterparties=[counterparty("C1", **borrower), counterparty("B1")],
            ratings=[internal_rating("C1", pd=0.05), internal_rating("B1", pd=0.005)],
            loans=[loan("L1", "C1", _AMOUNT)],
            guarantees=[guarantee("L1", "B1", _AMOUNT)],
        )

    plain = book({})
    large_fse = book({"total_assets": _LARGE, "is_financial_sector_entity": True})

    assert large_fse.rwa == pytest.approx(plain.rwa)
