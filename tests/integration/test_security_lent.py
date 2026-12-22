"""
The security an institution lends takes the same volatility adjustment on both input paths.

A securities financing transaction can arrive as an SFT trade or as a loan flagged
``is_sft``. Both state the security lent in ``exposure_collateral_type``. The pipeline
review of 2026-12-21 found that the loan path understood two of the values its own input
check permits: a repo that lent a ``bond``, an ``equity`` or a ``covered_bond`` took
HE = 0, and the names that the lookup did understand (``corp_bond``, ``govt_bond``) were
reported as invalid.

The expected values are the 10-day figures of CRR and PS1/26 Art. 224(1) Tables 1 and 3
for a credit quality step 2 issuer and four years to run, times sqrt(5/10) for the
five-day liquidation period.

References:
- CRR / PS1/26 Art. 223(3): EVA = E x (1 + HE)
- CRR / PS1/26 Art. 224(1), 224(2), 224(4): Tables 1 and 3, and non-eligible securities
- tests/contracts/test_collateral_type_dispatch.py (the same check on collateral received)
"""

from __future__ import annotations

import math
from datetime import date

import pytest

from rwa_calc.contracts.validation import validate_bundle_values
from rwa_calc.data.schemas import VALID_SECURITY_LENT_TYPES
from rwa_calc.engine.sft.fccm import sft_bundle_to_exposures
from rwa_calc.rulebook.resolve import resolve
from tests.fixtures.ccr.sft_fccm_review_builder import build_sft_bundle, sft_trade
from tests.fixtures.one_table import bundle_with_table, input_frame
from tests.fixtures.small_book import (
    BookResult,
    Regime,
    collateral,
    counterparty,
    external_rating,
    loan,
    run_book,
)

EXPOSURE = 1_000_000.0
CASH_RECEIVED = 600_000.0
TERMS = {"exposure_security_cqs": 2, "exposure_security_residual_maturity_years": 4.0}

#: 10-day volatility adjustment by security lent: CRR, then PS1/26.
CASH, GOLD = (0.0, 0.0), (0.15, 0.20)
SOVEREIGN, CORPORATE = (0.03, 0.03), (0.06, 0.06)
OTHER_EQUITY = (0.25, 0.30)
UNPLACED = (0.40, 0.40)
HAIRCUT: dict[str, tuple[float, float]] = {
    "cash": CASH,
    "deposit": CASH,
    "gold": GOLD,
    "govt_bond": SOVEREIGN,
    "sovereign_bond": SOVEREIGN,
    "government_bond": SOVEREIGN,
    "gilt": SOVEREIGN,
    "bond": CORPORATE,
    "corp_bond": CORPORATE,
    "corporate_bond": CORPORATE,
    "covered_bond": CORPORATE,
    "covered_bonds": CORPORATE,
    "equity": OTHER_EQUITY,
    "shares": OTHER_EQUITY,
    "stock": OTHER_EQUITY,
    "securitisation": UNPLACED,
    "other_physical": UNPLACED,
}
REGIMES: tuple[Regime, ...] = ("CRR", "B31")
PACKS = {
    "CRR": (date(2026, 6, 30), resolve("crr", date(2026, 6, 30))),
    "B31": (date(2027, 6, 30), resolve("b31", date(2027, 6, 30))),
}


def _five_day(regime: Regime, security: str) -> float:
    return HAIRCUT[security][REGIMES.index(regime)] * math.sqrt(5 / 10)


def _exposure_value(book: BookResult, reference: str) -> float:
    return float(book.row(reference)["ead_final"])


@pytest.fixture(scope="module", params=REGIMES)
def regime(request: pytest.FixtureRequest) -> Regime:
    """Both rule sets."""
    return request.param


@pytest.fixture(scope="module")
def repos(regime: Regime) -> BookResult:
    """One repo per permitted security, each to its own obligor and against cash."""
    cases = {
        **{name: {"exposure_collateral_type": name, "is_sft": True} for name in HAIRCUT},
        "cash_lent": {"is_sft": True},
        "not_an_sft": {"exposure_collateral_type": "corp_bond", "is_sft": False},
        "unrated": {
            "exposure_collateral_type": "corp_bond",
            "is_sft": True,
            "exposure_security_cqs": None,
        },
    }
    return run_book(
        regime,
        irb=False,
        counterparties=[counterparty(name) for name in cases],
        ratings=[external_rating(name, cqs=5) for name in cases],
        loans=[loan(name, name, EXPOSURE, **{**TERMS, **row}) for name, row in cases.items()],
        collateral=[
            collateral(name, "cash", CASH_RECEIVED, is_eligible_financial_collateral=True)
            for name in cases
        ],
    )


def test_every_permitted_security_has_an_expected_haircut() -> None:
    """A value added to the permitted list needs a figure here before it is accepted."""
    assert set(HAIRCUT) == VALID_SECURITY_LENT_TYPES


@pytest.mark.parametrize("security", sorted(HAIRCUT))
def test_a_loan_that_lends_a_security_carries_its_haircut(
    repos: BookResult, regime: Regime, security: str
) -> None:
    """E* = E x (1 + HE) less the cash received."""
    expected = EXPOSURE * (1 + _five_day(regime, security)) - CASH_RECEIVED

    assert _exposure_value(repos, security) == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("security", sorted(HAIRCUT))
def test_an_sft_trade_carries_the_same_haircut(regime: Regime, security: str) -> None:
    """The trade path gives the figure the loan path gives."""
    reporting_date, pack = PACKS[regime]
    trade = sft_trade("R1", "S1", exposure_collateral_type=security, **TERMS)

    rows, _ = sft_bundle_to_exposures(build_sft_bundle([trade]), reporting_date, rulepack=pack)

    exposure = rows.collect().get_column("ead_ccr").item()
    assert exposure == pytest.approx(trade["notional"] * (1 + _five_day(regime, security)))


def test_an_unrated_bond_lent_takes_the_non_eligible_value(
    repos: BookResult, regime: Regime
) -> None:
    """Art. 224(4): the listed equity value, never nil."""
    expected = EXPOSURE * (1 + _five_day(regime, "equity")) - CASH_RECEIVED

    assert _exposure_value(repos, "unrated") == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("case", ["cash_lent", "not_an_sft"])
def test_cash_lent_has_no_haircut(repos: BookResult, case: str) -> None:
    """A repo that lends cash, and a loan that is not an SFT, have HE = 0."""
    assert _exposure_value(repos, case) == pytest.approx(EXPOSURE - CASH_RECEIVED)


@pytest.mark.parametrize("table", ["loans", "contingents", "sft.trades"])
def test_the_input_check_permits_exactly_the_values_that_are_priced(table: str) -> None:
    """Every priced value passes the check and an unknown one is named."""
    rows = [{"exposure_collateral_type": name} for name in [*sorted(HAIRCUT), "corp bnd"]]

    errors = validate_bundle_values(bundle_with_table(table, input_frame(table, rows)))

    named = [e for e in errors if e.field_name == "exposure_collateral_type"]
    assert [(e.code, "corp bnd" in e.message) for e in named] == [("DQ006", True)]
