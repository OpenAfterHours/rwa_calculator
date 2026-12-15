"""Measure ordered allocation including Polars, conversion and dispatch."""

from __future__ import annotations

from statistics import median
from time import perf_counter
from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal

from rwa_calc.engine.crm import link_allocation as links


def compare(groups: int) -> None:
    """Build two ranked commercial claims on each cash pool."""
    keys = pl.LazyFrame({"id": pl.int_range(0, groups, eager=True)})
    edges = pl.concat(
        [
            keys.select(
                collateral_reference=pl.concat_str(pl.lit("CASH-"), "id"),
                beneficiary_type=pl.lit("loan"),
                beneficiary_reference=pl.concat_str(pl.lit(name), "id"),
                priority=pl.lit(rank),
                max_pledge_amount=pl.lit(limit),
                _value=pl.lit(1_200_000.0),
                _demand=pl.lit(amount),
                _metric=pl.lit(0.0),
            )
            for name, rank, limit, amount in (
                ("UNRATED-", 1, 500_000.0, 3_000_000.0),
                ("RATED-", 2, 1_000_000.0, 5_000_000.0),
            )
        ]
    )
    native = links._fill_kernel(2 * groups)
    if native is links._residual_fill:
        raise RuntimeError("install the optional native wheel before profiling")
    timings: tuple[list[float], list[float]] = ([], [])
    reference = None
    for index in (0, 1, *([1, 0, 0, 1] * 3)):
        fn = (links._residual_fill, native)[index]
        with patch.object(links, "_fill_kernel", return_value=fn):
            start = perf_counter()
            out, missing = links.CollateralLinkAllocator._allocate_slices(edges)
            frame = out.collect()
            timings[index].append((perf_counter() - start) * 1000)
        assert not missing and frame.height == 2 * groups
        assert frame["_slice"].sum() == 1_200_000 * groups
        if reference is None:
            reference = frame
        assert_frame_equal(reference, frame, check_exact=True)
    python_ms, rust_ms = (median(series[1:]) for series in timings)
    print(f"{groups * 2} links   Python {python_ms:.2f} ms   Rust {rust_ms:.2f} ms")  # noqa: T201


if __name__ == "__main__":
    for size in (2_500, 25_000, 100_000):
        compare(size)
