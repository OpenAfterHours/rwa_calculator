"""Measure warm loan proposals, mixed-book setup, memory and connected-group size.

Run from the repository root with POLARS_MAX_THREADS set before Python starts.
The synthetic portfolio combines 30,000 personal loans with linked corporate
groups. With --connected, all pools have the same last-priority claimant.
"""

from __future__ import annotations

import argparse
import gc
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from math import ceil
from statistics import median
from time import perf_counter
from typing import TYPE_CHECKING

import polars as pl
import psutil
from tests.benchmarks.linked_portfolio import CONFIG, linked_book
from tests.benchmarks.test_incremental_benchmark import _retail_book
from tests.fixtures.raw_bundle import seal_raw_table

from rwa_calc.api import IncrementalCalculator
from rwa_calc.engine.materialise import materialise_raw_inputs
from rwa_calc.engine.pipeline import PipelineOrchestrator

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawDataBundle


def _book(groups: int, *, revised: bool, connected: bool) -> RawDataBundle:
    personal = _retail_book(revised=False)
    corp = linked_book(groups, 500_000.0 if revised else 300_000.0)
    links = corp.collateral_links
    if connected:
        assert links is not None
        extra = links.filter(pl.col("priority") == 1).with_columns(
            beneficiary_reference=pl.lit("C1"), priority=pl.lit(3).cast(pl.Int64)
        )
        links = seal_raw_table(
            pl.concat([links, extra], how="vertical_relaxed"), "collateral_links"
        )
    return materialise_raw_inputs(
        replace(
            corp,
            loans=seal_raw_table(pl.concat([corp.loans, personal.loans]), "loans"),
            counterparties=seal_raw_table(
                pl.concat([corp.counterparties, personal.counterparties]), "counterparties"
            ),
            collateral_links=links,
        )
    )


def _resident() -> float:
    return round(psutil.Process().memory_info().rss / 2**20, 1)


def _benchmark(groups: int, rounds: int, quotes: int, workers: int, *, connected: bool) -> None:
    base = _book(groups, revised=False, connected=connected)
    revised = _book(groups, revised=True, connected=connected)
    expected_count = 3 * groups + 1 if connected else 3
    print(
        json.dumps(
            {
                "loans": base.loans.collect().height,
                "threads": pl.thread_pool_size(),
                "groups": groups,
                "connected": connected,
                "repriced": expected_count,
                "workers": workers,
                "rss_before_warmup_mib": _resident(),
            }
        ),
        flush=True,
    )
    # Warm up once. Alternate order. No result from a prior call is memoised.
    samples: dict[str, list[float]] = {
        name: []
        for name in ("full", "session", "index", "graph", "linked", "personal", "concurrent")
    }
    rss = []
    session = None
    for trial in range(rounds + 1):
        session = None
        gc.collect()
        for mode in ["session", "full"] if trial % 2 else ["full", "session"]:
            start = perf_counter()
            if mode == "full":
                result = PipelineOrchestrator().run_with_data(revised, CONFIG)
                result.results.collect()
                elapsed = perf_counter() - start
                if result.errors or result.output_floor_summary is None:
                    raise AssertionError(result.errors)
                expected = result.output_floor_summary.total_rwa_post_floor
                del result
            else:
                session = IncrementalCalculator(base, CONFIG)
                elapsed = perf_counter() - start
                if trial:
                    samples["index"].append(session.index_seconds)
                    samples["graph"].append(session.graph_seconds)
            if trial:
                samples[mode].append(elapsed)
        assert session is not None
        for i in range(quotes if trial else 1):
            for label, edit, count, target in (
                ("linked", {f"A1-{i % groups}": 500_000.0}, expected_count, expected),
                ("personal", {f"L{i % 30_000}": 950_000.0}, 1, expected - 120_000.0 + 800_000.0),
            ):
                start = perf_counter()
                quote = session.quote_loans(edit)
                elapsed = perf_counter() - start
                if (quote.mode, quote.repriced_loans, quote.total_rwa) != (
                    "indexed",
                    count,
                    target,
                ):
                    raise AssertionError((label, quote.mode, quote.reason, quote.total_rwa, target))
                if trial:
                    samples[label].append(elapsed)
        rss.append(_resident())
        print(json.dumps({"trial": trial, "rss_after_quotes_mib": rss[-1]}), flush=True)

    assert session is not None
    if workers > 1:
        # Independent session objects, one per worker. Check every result.
        sessions = [session] + [IncrementalCalculator(base, CONFIG) for _ in range(workers - 1)]
        print(json.dumps({"rss_all_sessions_mib": _resident()}), flush=True)

        def run(index: int) -> list[float]:
            observed = []
            for i in range(quotes):
                start = perf_counter()
                q = sessions[index].quote_loans({f"A1-{(index + i) % groups}": 500_000.0})
                observed.append(perf_counter() - start)
                if q.mode != "indexed" or q.total_rwa != expected:
                    raise AssertionError(q.reason)
            return observed

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for times in pool.map(run, range(workers)):
                samples["concurrent"].extend(times)

    for label, values in samples.items():
        if values:
            print(
                json.dumps(
                    {
                        "timing": label,
                        "n": len(values),
                        "median_ms": round(median(values) * 1000, 3),
                        "p95_ms": round(sorted(values)[ceil(0.95 * len(values)) - 1] * 1000, 3),
                    }
                )
            )
    print(json.dumps({"rss_end_mib": _resident()}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--groups", type=int, default=2500)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--quotes", type=int, default=50)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--connected", action="store_true")
    args = parser.parse_args()
    if min(args.groups, args.rounds, args.quotes, args.workers) < 1:
        parser.error("counts must be positive")
    _benchmark(args.groups, args.rounds, args.quotes, args.workers, connected=args.connected)


if __name__ == "__main__":
    main()
