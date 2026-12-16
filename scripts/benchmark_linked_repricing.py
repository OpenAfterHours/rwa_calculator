"""Measure a single balance edit in a portfolio of linked corporate facilities.

Run from the repository root with
`uv run python -m scripts.benchmark_linked_repricing --groups 1000 --rounds 5`.
Use --full-only on the comparison revision to time ordinary calculations alone.
The input tables are in memory. Ledger times include final collection. Exports,
fixture creation, correctness checks and one warm-up round are excluded.
"""

from __future__ import annotations

import argparse
import json
import platform
from math import ceil
from statistics import median
from time import perf_counter
from typing import TYPE_CHECKING

import polars as pl
from polars.testing import assert_frame_equal
from tests.benchmarks.linked_portfolio import CONFIG, linked_book

from rwa_calc.engine.pipeline import PipelineOrchestrator

if TYPE_CHECKING:
    from rwa_calc.api import IncrementalCalculator
    from rwa_calc.contracts.bundles import RawDataBundle

_EDIT = {"A1-0": 500_000.0}
_DELTA = 120_000.0


def _positive(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return n


def _check_ledger(frame: pl.DataFrame, groups: int, *, revised: bool) -> None:
    """Verify both consequences of the edit and the untouched control."""
    expected = {
        "A1-0": 0.0,
        "A2-0": 200_000.0,
        "B1-0": 500_000.0 if revised else 300_000.0,
        "FA-0_UNDRAWN": 120_000.0 if revised else 200_000.0,
        "C1": 400_000.0,
    }
    rows = frame.select("exposure_reference", "rwa_final")
    if rows.height != 4 * groups + 1 or rows["exposure_reference"].n_unique() != rows.height:
        raise ValueError("Unexpected or duplicated ledger legs")
    selected = rows.filter(pl.col("exposure_reference").is_in(list(expected)))
    if dict(selected.iter_rows()) != expected or rows["rwa_final"].null_count():
        raise ValueError(f"Unexpected RWA on a linked exposure or the control: {selected}")
    if rows["rwa_final"].sum() != 700_000 * groups + 400_000 + (_DELTA if revised else 0):
        raise ValueError("Unexpected portfolio RWA")


def _start_session(book: RawDataBundle) -> IncrementalCalculator:
    # A checkout without the incremental API can run the full-only comparison.
    from rwa_calc.api import IncrementalCalculator

    return IncrementalCalculator(book, CONFIG)


def _time_quotes(session: IncrementalCalculator, groups: int, quotes: int) -> list[float]:
    """Reject any quote that used a fallback or missed a linked borrower."""
    samples = []
    for _ in range(quotes):
        start = perf_counter()
        quote = session.quote_loans(_EDIT)
        samples.append((perf_counter() - start) * 1_000)
        if (
            quote.mode != "indexed"
            or (quote.repriced_loans, quote.reused_loans) != (3, 3 * groups - 2)
            or quote.delta_rwa != _DELTA
            or quote.total_rwa != 700_000 * groups + 400_000 + _DELTA
        ):
            raise ValueError(f"Unexpected indexed quote: {quote}")
    return samples


def _benchmark(groups: int, rounds: int, quotes: int, *, full_only: bool) -> None:
    loans = 3 * groups + 1
    base = linked_book(groups)
    revised = linked_book(groups, draw=_EDIT["A1-0"])
    modes = ["full_base", "full_revised"]
    if not full_only:
        modes.extend(("session", "reprice", "quote"))
    print(
        json.dumps(
            {
                "groups": groups,
                "loans": loans,
                "facilities": 2 * groups,
                "rounds": rounds,
                "python": platform.python_version(),
                "polars": pl.__version__,
                "threads": pl.thread_pool_size(),
                "modes": modes,
            }
        ),
        flush=True,
    )
    session = None
    reference = None
    measurements: list[dict[str, float]] = []
    quotes_all: list[float] = []
    for iteration in range(rounds + 1):
        elapsed: dict[str, float] = {}
        samples: list[float] = []
        # The warm-up creates the baseline before either quote method is called.
        # Rotate measured runs so setup never has a permanently favoured position.
        offset = max(0, iteration - 1) % len(modes)
        for mode in modes[offset:] + modes[:offset]:
            update = None
            if mode == "session":
                session = None  # Release the previous snapshot outside the timer.
                start = perf_counter()
                session = _start_session(base)
                result = session.baseline
                elapsed["index_within_session"] = session.index_seconds * 1_000
                elapsed["graph_within_index"] = session.graph_seconds * 1_000
            elif mode in ("reprice", "quote"):
                if session is None:
                    raise RuntimeError("Missing baseline")
                if mode == "quote":
                    samples = _time_quotes(session, groups, quotes)
                    elapsed[mode] = median(samples)
                    continue
                start = perf_counter()
                update = session.reprice_loans(_EDIT)
                result = update.result
            else:
                book = base if mode == "full_base" else revised
                start = perf_counter()
                result = PipelineOrchestrator().run_with_data(book, CONFIG)
            frame = result.results.collect()
            elapsed[mode] = (perf_counter() - start) * 1_000
            if result.errors:
                raise ValueError(f"{mode} returned diagnostics: {result.errors[:3]}")
            _check_ledger(frame, groups, revised=mode in ("full_revised", "reprice"))
            if mode == "full_revised" and reference is None and not full_only:
                reference = frame.sort("exposure_reference")
            if update is not None:
                if update.mode != "incremental" or (
                    update.repriced_loans,
                    update.reused_loans,
                ) != (3, loans - 3):
                    raise ValueError(
                        f"Expected three repriced loans: {update.mode}, {update.reason}"
                    )
                if reference is None:
                    raise RuntimeError("Missing ordinary calculation")
                assert_frame_equal(frame.sort("exposure_reference"), reference, check_exact=True)
            del frame, result, update
        if iteration:
            measurements.append(elapsed)
            quotes_all.extend(samples)
            print(json.dumps({"round": iteration, "ms": elapsed, "quotes_ms": samples}), flush=True)
    medians = {key: median(row[key] for row in measurements) for key in measurements[0]}
    summary: dict[str, object] = {"median_ms": medians}
    if quotes_all:
        medians["quote"] = median(quotes_all)
        summary["p95_quote_ms"] = sorted(quotes_all)[ceil(0.95 * len(quotes_all)) - 1]
    if reference is not None:
        summary["verified"] = {
            "ledger_rows": reference.height,
            "ledger_columns": reference.width,
            "repriced_loans": 3,
            "reused_loans": loans - 3,
            "total_rwa": reference["rwa_final"].sum(),
            "delta_rwa": _DELTA,
        }
    print(json.dumps(summary))


def main() -> None:
    """Print raw millisecond samples and medians as newline-delimited JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--groups", type=_positive, default=1000)
    parser.add_argument("--rounds", type=_positive, default=5)
    parser.add_argument("--quotes", type=_positive, default=25, help="Indexed quotes per round")
    parser.add_argument("--full-only", action="store_true", help="Time ordinary calculations alone")
    args = parser.parse_args()
    _benchmark(args.groups, args.rounds, args.quotes, full_only=args.full_only)


if __name__ == "__main__":
    main()
