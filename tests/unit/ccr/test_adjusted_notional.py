"""Article 279b adjusted notional and duration for interest_rate trades."""

from __future__ import annotations

import math
from datetime import date, timedelta

import polars as pl
import pytest

# ---------------------------------------------------------------------------
# Subject under test — will raise NotImplementedError until P8.12 is wired
# ---------------------------------------------------------------------------
try:
    from rwa_calc.engine.ccr.adjusted_notional import compute_adjusted_notional_ir
except (ImportError, ModuleNotFoundError) as _import_err:
    pytest.fail(
        f"Cannot import compute_adjusted_notional_ir from "
        f"rwa_calc.engine.ccr.adjusted_notional: {_import_err}. "
        "Check that the CCR engine scaffold (P8.4) is in place."
    )


# ===========================================================================
# 1. Spot-start 10-year trade — canonical example
# ===========================================================================


@pytest.mark.parametrize(
    ("start_days", "end_days"),
    [(0, 3652), (-360, 1826), (1, 1096), (0, 1), (360, 363)],
)
def test_duration_applies_ten_day_minimum_to_the_factor(start_days: int, end_days: int) -> None:
    """Cover spot, seasoned, forward-start and short underlying periods under Art. 279b."""
    from rwa_calc.engine.ccr.adjusted_notional import compute_adjusted_notional_ir

    as_of = date(2026, 1, 15)
    notional = 100_000_000
    trade = pl.LazyFrame(
        {
            "asset_class": ["interest_rate"],
            "notional": [notional],
            "start_date": [as_of + timedelta(days=start_days)],
            "maturity_date": [as_of + timedelta(days=end_days)],
        }
    )
    start = max(start_days, 0) / 365.25
    end = end_days / 365.25
    expected = notional * max(0.04, (math.exp(-0.05 * start) - math.exp(-0.05 * end)) / 0.05)

    actual = (
        compute_adjusted_notional_ir(trade, reporting_date=as_of)
        .collect()["adjusted_notional"]
        .item()
    )

    assert actual == pytest.approx(expected, abs=1e-6)


def test_adjusted_notional_ir_forward_start() -> None:
    """2y-forward-start 5y trade: S_raw > floor, no S clamping.

    Arrange:
        notional = 10_000_000, start = reporting + 2y, maturity = +7y.
        S_raw = 730/365 = 2.000y > 0.04 → S = 2.000y (no clamp).
        E ≈ 2557 / 365 ≈ 7.005479y.
        Expected adjusted_notional ≈ 4.007e7.

    Act: compute_adjusted_notional_ir(lf, reporting_date=date(2026, 1, 15)).collect()

    Assert: adjusted_notional[0] ≈ 4.007e7 (rel=1e-3).

    References: CRR Art. 279b.
    """
    # Arrange
    lf = pl.LazyFrame(
        {
            "trade_id": ["T-003"],
            "asset_class": ["interest_rate"],
            "notional": [10_000_000.0],
            "start_date": [date(2028, 1, 15)],
            "maturity_date": [date(2033, 1, 15)],
        }
    )

    # Act
    try:
        result = compute_adjusted_notional_ir(lf, reporting_date=date(2026, 1, 15)).collect()
    except NotImplementedError as exc:
        pytest.fail(
            f"compute_adjusted_notional_ir raised NotImplementedError: {exc}. "
            "P8.12 body not yet implemented."
        )

    # Assert
    actual = result["adjusted_notional"][0]
    assert actual == pytest.approx(4.006e7, rel=1e-3), (
        f"2y-forward 5y trade: expected adjusted_notional ≈ 4.006e7 "
        f"(N=1e7, S=2.0y [no floor clamp], E≈7.005y), got {actual!r}. "
        "CRR Art. 279b."
    )


# ===========================================================================
# 4. Non-IR rows — adjusted_notional must be null
# ===========================================================================


def test_adjusted_notional_non_ir_row_returns_null() -> None:
    """Non-IR rows (e.g. FX) must have null adjusted_notional.

    The function only computes the IR branch; other asset classes receive
    a null in the adjusted_notional column.

    Arrange:
        2-row LazyFrame: 1 IR row + 1 FX row.

    Act: compute_adjusted_notional_ir(lf, reporting_date=date(2026, 1, 15)).collect()

    Assert: the FX row's adjusted_notional is null.

    References: CRR Art. 279b(1) — formula applies to IR asset class only.
    """
    # Arrange
    lf = pl.LazyFrame(
        {
            "trade_id": ["T-001", "T-002"],
            "asset_class": ["interest_rate", "fx"],
            "notional": [100_000_000.0, 5_000_000.0],
            "start_date": [date(2026, 1, 15), date(2026, 1, 15)],
            "maturity_date": [date(2036, 1, 15), date(2028, 1, 15)],
        }
    )

    # Act
    try:
        result = compute_adjusted_notional_ir(lf, reporting_date=date(2026, 1, 15)).collect()
    except NotImplementedError as exc:
        pytest.fail(
            f"compute_adjusted_notional_ir raised NotImplementedError: {exc}. "
            "P8.12 body not yet implemented."
        )

    # Assert
    fx_row = result.filter(pl.col("asset_class") == "fx")
    assert fx_row["adjusted_notional"].is_null()[0] is True, (
        f"FX row must have null adjusted_notional (function handles IR branch only). "
        f"Got {fx_row['adjusted_notional'][0]!r}. CRR Art. 279b."
    )


# ===========================================================================
# 5. Return type — must be LazyFrame (no eager collection inside the function)
# ===========================================================================


def test_adjusted_notional_returns_lazyframe() -> None:
    """compute_adjusted_notional_ir must return a pl.LazyFrame.

    The function must NOT call .collect() internally — pipeline materialisation
    is the caller's responsibility per the project's LazyFrame-first convention.

    Arrange: minimal 1-row IR LazyFrame.

    Act: call compute_adjusted_notional_ir without .collect().

    Assert: return value is pl.LazyFrame.
    """
    # Arrange
    lf = pl.LazyFrame(
        {
            "trade_id": ["T-001"],
            "asset_class": ["interest_rate"],
            "notional": [10_000_000.0],
            "start_date": [date(2026, 1, 15)],
            "maturity_date": [date(2031, 1, 15)],
        }
    )

    # Act
    try:
        result = compute_adjusted_notional_ir(lf, reporting_date=date(2026, 1, 15))
    except NotImplementedError as exc:
        pytest.fail(
            f"compute_adjusted_notional_ir raised NotImplementedError: {exc}. "
            "P8.12 body not yet implemented."
        )

    # Assert
    assert isinstance(result, pl.LazyFrame), (
        f"compute_adjusted_notional_ir must return pl.LazyFrame, got {type(result).__name__!r}. "
        "Never call .collect() inside the function."
    )
