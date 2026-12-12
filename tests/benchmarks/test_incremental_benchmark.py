"""Time a one-loan quote on a clean, in-memory Basel retail book.

Use -n0 -m benchmark --benchmark-enable. Compare both paths on the same
machine. Generating inputs, building the session and checking parity are untimed.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from rwa_calc.api import IncrementalCalculator
from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import make_raw_bundle

if TYPE_CHECKING:
    from pytest_benchmark.fixture import BenchmarkFixture

_SIZE = 30_000
_QUOTE = {"L150": 950_000.0}
_CONFIG = CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30))


def _retail_book(*, revised: bool) -> RawDataBundle:
    customers = pl.DataFrame({"counterparty_reference": [f"C{i}" for i in range(_SIZE)]})
    loans = customers.with_columns(
        loan_reference=pl.Series([f"L{i}" for i in range(_SIZE)]),
        product_type=pl.lit("PERSONAL"),
        book_code=pl.lit("RETAIL"),
        value_date=pl.lit(date(2025, 1, 1)),
        maturity_date=pl.lit(date(2030, 1, 1)),
        currency=pl.lit("GBP"),
        drawn_amount=pl.lit(200_000.0),
        interest=pl.lit(0.0),
        seniority=pl.lit("senior"),
        risk_type=pl.lit("FR"),
        due_diligence_performed=pl.lit(True),
    )
    if revised:
        loans = loans.with_columns(
            drawn_amount=pl.col("loan_reference").replace_strict(
                _QUOTE, default=pl.col("drawn_amount")
            )
        )
    return make_raw_bundle(
        loans=loans,
        counterparties=customers.with_columns(
            counterparty_name=pl.col("counterparty_reference"),
            entity_type=pl.lit("individual"),
            country_code=pl.lit("GB"),
            is_managed_as_retail=pl.lit(True),
            borrower_income_currency=pl.lit("GBP"),
        ),
    )


@pytest.mark.benchmark(group="single_loan_quote")
@pytest.mark.parametrize("mode", ["full", "incremental"])
def test_single_loan_quote(benchmark: BenchmarkFixture, mode: str) -> None:
    """Hold the baseline fixed and measure only the repeated scenario."""
    session = IncrementalCalculator(_retail_book(revised=False), _CONFIG)
    revised = _retail_book(revised=True)
    pipeline = PipelineOrchestrator()
    if mode == "full":
        expected = benchmark.pedantic(
            pipeline.run_with_data, args=(revised, _CONFIG), rounds=3, warmup_rounds=1
        )
        update = session.reprice_loans(_QUOTE)
    else:
        update = benchmark.pedantic(
            session.reprice_loans, args=(_QUOTE,), rounds=3, warmup_rounds=1
        )
        expected = pipeline.run_with_data(revised, _CONFIG)
    assert update.mode == "incremental", update.reason
    assert (update.repriced_loans, update.reused_loans) == (1, _SIZE - 1)
    assert not update.result.errors and not expected.errors
    assert_frame_equal(update.result.results.collect(), expected.results.collect())
