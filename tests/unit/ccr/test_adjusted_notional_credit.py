"""Article 279b adjusted notional and duration for credit trades."""

from __future__ import annotations

import math
from datetime import date, timedelta

import polars as pl
import pytest

# ---------------------------------------------------------------------------
# Subject under test — imported inside tests to convert ImportError to
# assertion failure (not collection error), per test-writer convention.
# ---------------------------------------------------------------------------


# ===========================================================================
# Helpers
# ===========================================================================


def _credit_trade_row(
    *,
    trade_id: str = "T_CR_001",
    notional: float = 100_000_000.0,
    start_date: date = date(2026, 1, 15),
    maturity_date: date = date(2031, 1, 15),
    asset_class: str = "credit",
) -> pl.LazyFrame:
    """Return a minimal single-row credit-trade LazyFrame."""
    return pl.LazyFrame(
        {
            "trade_id": [trade_id],
            "asset_class": [asset_class],
            "notional": [notional],
            "start_date": [start_date],
            "maturity_date": [maturity_date],
        }
    )


# ===========================================================================
# 1. Spot-start 5-year credit trade — CCR-A3 load-bearing value
# ===========================================================================


@pytest.mark.parametrize(
    ("start_days", "end_days"),
    [(0, 3652), (-360, 1826), (1, 1096), (0, 1), (360, 363)],
)
def test_duration_applies_ten_day_minimum_to_the_factor(start_days: int, end_days: int) -> None:
    """Cover spot, seasoned, forward-start and short underlying periods under Art. 279b."""
    from rwa_calc.engine.ccr.adjusted_notional import compute_adjusted_notional_credit

    as_of = date(2026, 1, 15)
    notional = 100_000_000
    trade = pl.LazyFrame(
        {
            "asset_class": ["credit"],
            "notional": [notional],
            "start_date": [as_of + timedelta(days=start_days)],
            "maturity_date": [as_of + timedelta(days=end_days)],
        }
    )
    start = max(start_days, 0) / 365.25
    end = end_days / 365.25
    expected = notional * max(0.04, (math.exp(-0.05 * start) - math.exp(-0.05 * end)) / 0.05)

    actual = (
        compute_adjusted_notional_credit(trade, reporting_date=as_of)
        .collect()["adjusted_notional"]
        .item()
    )

    assert actual == pytest.approx(expected, abs=1e-6)


def test_adjusted_notional_credit_forward_start() -> None:
    """2y-fwd 5y CDS: S = 2.0 (above floor), no clamping.

    Arrange:
        start_date = reporting_date + 2 years = 2028-01-15.
        maturity_date = reporting_date + 5 years = 2031-01-15.
        S ≈ 2.0y (well above floor), E ≈ 5.0y.
        SD(2.0, 5.0) = (exp(-0.1) − exp(-0.25)) / 0.05 ≈ (0.904837 − 0.778801) / 0.05
                     ≈ 2.520716.
        d = 100m × 2.520716 ≈ 252,071,600 GBP.

    References: CRR Art. 279b(1)(a).
    """
    import math

    from rwa_calc.engine.ccr.adjusted_notional import compute_adjusted_notional_credit

    reporting = date(2026, 1, 15)
    lf = _credit_trade_row(
        start_date=date(2028, 1, 15),
        maturity_date=date(2031, 1, 15),
    )

    # Act
    result = compute_adjusted_notional_credit(lf, reporting_date=reporting).collect()
    actual = result["adjusted_notional"][0]

    # Compute expected using exact same formula.
    e = (date(2031, 1, 15) - reporting).days / 365.25
    s = (date(2028, 1, 15) - reporting).days / 365.25
    s_used = s  # forward-starting trade
    rate = 0.05
    sd = (math.exp(-rate * s_used) - math.exp(-rate * e)) / rate
    expected = 100_000_000.0 * sd

    assert actual == pytest.approx(expected, rel=1e-6), (
        f"2y-fwd 5y CDS: expected adjusted_notional ≈ {expected:,.0f} GBP, "
        f"got {actual!r}. S ≈ 2.0 (no floor). CRR Art. 279b(1)(a)."
    )


# ===========================================================================
# 4. Non-credit row returns null
# ===========================================================================


def test_adjusted_notional_non_credit_row_returns_null() -> None:
    """Non-credit rows must receive null adjusted_notional from this branch.

    The credit branch, like the IR branch, is gated on asset_class == "credit".
    FX / IR / equity / commodity rows must remain null so callers can coalesce.

    References: CRR Art. 279b (each sub-article covers exactly one asset class).
    """
    from rwa_calc.engine.ccr.adjusted_notional import compute_adjusted_notional_credit

    # Arrange — one IR row, one FX row, one credit row.
    lf = pl.LazyFrame(
        {
            "trade_id": ["T_IR", "T_FX", "T_CR"],
            "asset_class": ["interest_rate", "fx", "credit"],
            "notional": [100_000_000.0, 100_000_000.0, 100_000_000.0],
            "start_date": [date(2026, 1, 15), date(2026, 1, 15), date(2026, 1, 15)],
            "maturity_date": [date(2031, 1, 15), date(2031, 1, 15), date(2031, 1, 15)],
        }
    )

    # Act
    result = compute_adjusted_notional_credit(lf, reporting_date=date(2026, 1, 15)).collect()

    # Assert — non-credit rows stay null.
    ir_row = result.filter(pl.col("asset_class") == "interest_rate")
    assert ir_row["adjusted_notional"][0] is None, (
        f"IR row from compute_adjusted_notional_credit must be null, "
        f"got {ir_row['adjusted_notional'][0]!r}."
    )

    fx_row = result.filter(pl.col("asset_class") == "fx")
    assert fx_row["adjusted_notional"][0] is None, (
        f"FX row from compute_adjusted_notional_credit must be null, "
        f"got {fx_row['adjusted_notional'][0]!r}."
    )

    # Credit row should be populated.
    cr_row = result.filter(pl.col("asset_class") == "credit")
    assert cr_row["adjusted_notional"][0] is not None, (
        "Credit row from compute_adjusted_notional_credit must not be null."
    )


# ===========================================================================
# 5. Return type — LazyFrame, no eager collection
# ===========================================================================


def test_adjusted_notional_credit_returns_lazyframe() -> None:
    """compute_adjusted_notional_credit must return a pl.LazyFrame (no internal .collect)."""
    from rwa_calc.engine.ccr.adjusted_notional import compute_adjusted_notional_credit

    lf = _credit_trade_row()
    result = compute_adjusted_notional_credit(lf, reporting_date=date(2026, 1, 15))
    assert isinstance(result, pl.LazyFrame), (
        f"compute_adjusted_notional_credit must return pl.LazyFrame, got {type(result).__name__!r}."
    )
