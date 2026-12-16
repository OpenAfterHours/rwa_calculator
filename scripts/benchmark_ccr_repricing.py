"""Compare full and selective SA-CCR pricing on one marked bilateral swap.

Run from the project root with `uv run python -m scripts.benchmark_ccr_repricing`.
The remaining swaps face a qualifying CCP. All timings include downstream
credit weighting, CVA, aggregation and collection of the final ledger.
"""

from __future__ import annotations

import argparse
import time
from dataclasses import replace
from datetime import date
from statistics import median
from typing import TYPE_CHECKING

import polars as pl
from polars.testing import assert_frame_equal
from tests.fixtures.reporting_ccr_portfolio import (
    NS_BILATERAL,
    NS_CLEARED,
    build_reporting_ccr_bundle,
)

from rwa_calc.api.ccr_repricing import CCRRepricingSession, TradeMark
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.materialise import materialise_raw_inputs
from rwa_calc.engine.pipeline import PipelineOrchestrator

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawDataBundle


def portfolio(ccp_sets: int, swaps_per_set: int) -> RawDataBundle:
    """Repeat the fixture's cleared swap on uniquely keyed netting sets."""
    raw = build_reporting_ccr_bundle()
    ccr = raw.ccr
    assert ccr is not None
    bilateral = pl.col("netting_set_id") == NS_BILATERAL
    cleared = pl.col("netting_set_id") == NS_CLEARED
    ids = pl.LazyFrame({"netting_set_id": [f"SET-{n}" for n in range(ccp_sets)]})
    nets = ccr.netting_sets.netting_sets
    extra = nets.filter(cleared).drop("netting_set_id").join(ids, how="cross")
    trades = ccr.trades.trades
    swaps = (
        trades.filter(cleared)
        .drop("netting_set_id", "trade_id")
        .join(ids, how="cross")
        .join(pl.LazyFrame({"n": list(range(swaps_per_set))}), how="cross")
        .with_columns(pl.concat_str("netting_set_id", "n", separator="-").alias("trade_id"))
    )
    return materialise_raw_inputs(
        replace(
            raw,
            ccr=replace(
                ccr,
                trades=replace(
                    ccr.trades,
                    trades=pl.concat(
                        [trades.filter(bilateral), swaps.select(trades.collect_schema().names())]
                    ),
                ),
                netting_sets=replace(
                    ccr.netting_sets,
                    netting_sets=pl.concat(
                        [nets.filter(bilateral), extra.select(nets.collect_schema().names())]
                    ),
                ),
            ),
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ccp-sets", type=int, default=250)
    parser.add_argument("--swaps-per-set", type=int, default=40)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if min(args.ccp_sets, args.swaps_per_set, args.repeats) < 1:
        parser.error("All dimensions must be positive")
    raw = portfolio(args.ccp_sets, args.swaps_per_set)
    cfg = CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 1))
    ccr = raw.ccr
    assert ccr is not None
    mark = TradeMark(NS_BILATERAL, "T_CCR_BILAT", 2_000_000.0)
    marked = ccr.trades.trades.with_columns(
        pl.when(pl.col("trade_id") == mark.trade_id)
        .then(mark.mtm_value)
        .otherwise(pl.col("mtm_value"))
        .alias("mtm_value")
    )
    changed = materialise_raw_inputs(
        replace(raw, ccr=replace(ccr, trades=replace(ccr.trades, trades=marked)))
    )
    start = time.perf_counter()
    session = CCRRepricingSession.prepare(raw, cfg)
    prepare = time.perf_counter() - start
    elapsed: dict[str, list[float]] = {"full": [], "selective": []}
    for i in range(args.repeats + 1):
        results = {}
        for mode in list(elapsed) if i % 2 else list(reversed(elapsed)):
            start = time.perf_counter()
            if mode == "full":
                run = PipelineOrchestrator().run_with_data(changed, cfg)
            else:
                scenario = session.reprice([mark])
                assert scenario.reused_sets == args.ccp_sets, scenario.fallback_reason
                run = scenario.result
            ledger = run.results.collect()
            if i:
                elapsed[mode].append(time.perf_counter() - start)
            assert run.cva_rwa and run.cva_rwa != session.baseline.cva_rwa
            assert ledger.height == args.ccp_sets + 2
            results[mode] = ledger.sort("exposure_reference")
        assert_frame_equal(results["full"], results["selective"], rel_tol=1e-10, abs_tol=1e-8)
    print(
        f"Polars {pl.__version__} with {pl.thread_pool_size()} threads. {args.repeats} timed pairs."
    )
    print(
        f"{args.ccp_sets * args.swaps_per_set + 1} swaps. 1 set repriced and {args.ccp_sets} reused."
    )
    print(f"Baseline preparation {prepare:.3f}s.")
    for mode, times in elapsed.items():
        print(f"{mode} median {median(times):.3f}s. Samples {[round(t, 3) for t in times]}")


if __name__ == "__main__":
    main()
