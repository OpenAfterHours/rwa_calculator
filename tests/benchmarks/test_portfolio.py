"""CI-sized Basel 3.1 end-to-end timing and negative controls."""

from __future__ import annotations

from dataclasses import replace

import polars as pl
import pytest

from tests.benchmarks.portfolio import PORTFOLIOS, benchmark_config, build_portfolio
from tests.benchmarks.portfolio_run import check_portfolio, check_results, run_portfolio


@pytest.mark.benchmark
@pytest.mark.parametrize("portfolio", PORTFOLIOS)
def test_basel31_through_reporting(benchmark, portfolio: str) -> None:
    """Include real template generation in the timer, keeping inputs and gates outside."""
    groups = 3
    data = build_portfolio(portfolio, groups)
    config = benchmark_config()
    run = benchmark.pedantic(
        run_portfolio,
        args=(data, config),
        rounds=1,
        iterations=1,
    )
    check_portfolio(run, portfolio, groups)
    if portfolio != "mixed":
        return
    # Prove that a fast empty run, a non-finite result, a lost guarantee split
    # or a broken report mapping cannot pass the benchmark.
    with pytest.raises(ValueError, match="no exposures"):
        check_results(run.result, run.frame.clear())
    with pytest.raises(ValueError, match="rwa_final"):
        check_results(run.result, run.frame.with_columns(rwa_final=pl.lit(float("nan"))))
    with pytest.raises(ValueError, match="result legs"):
        check_portfolio(replace(run, frame=run.frame.slice(1)), portfolio, groups)
    with pytest.raises(ValueError, match="OF 02.00"):
        check_portfolio(
            replace(run, reports=replace(run.reports, c_02_00=None)),
            portfolio,
            groups,
        )
