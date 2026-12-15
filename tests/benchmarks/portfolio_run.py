"""Time calculation through reporting and independently validate the measured work."""

from __future__ import annotations

from dataclasses import dataclass
from math import isclose
from time import perf_counter

import polars as pl

from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import ApproachType, ErrorSeverity
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator, COREPTemplateBundle
from tests.fixtures import reporting_portfolio as rp


@dataclass(frozen=True)
class PortfolioRun:
    """One materialised run with timings excluding fixture setup and control checks."""

    result: AggregatedResultBundle
    frame: pl.DataFrame
    reports: COREPTemplateBundle
    pipeline_s: float
    reporting_s: float


def run_portfolio(data: RawDataBundle, config: CalculationConfig) -> PortfolioRun:
    """Time the full pipeline including collection, then the COREP template generator."""
    start = perf_counter()
    result = PipelineOrchestrator().run_with_data(data, config)
    frame = result.results.collect()
    calculated = perf_counter()
    reports = COREPGenerator().generate_from_lazyframe(
        result.results,
        framework="BASEL_3_1",
        output_floor_summary=result.output_floor_summary,
    )
    done = perf_counter()
    return PortfolioRun(result, frame, reports, calculated - start, done - calculated)


def check_results(result: AggregatedResultBundle, frame: pl.DataFrame) -> None:
    """Reject failed, empty and financially invalid runs before publishing a sample."""
    failures = [
        e for e in result.errors if e.severity in (ErrorSeverity.ERROR, ErrorSeverity.CRITICAL)
    ]
    if failures:
        raise ValueError(
            f"Benchmark pipeline returned {len(failures)} errors, first: {failures[0]}"
        )
    if frame.is_empty():
        raise ValueError("Benchmark returned no exposures")
    for name in ("ead_final", "rwa_final"):
        values = frame[name]
        if (
            values.null_count()
            or not values.is_finite().all()
            or (values < 0).any()
            or values.sum() <= 0
        ):
            raise ValueError(f"Invalid benchmark {name}")


def _check_amount(label: str, observed: float | None, expected: float) -> None:
    if observed is None or not isclose(observed, expected, rel_tol=1e-9, abs_tol=1e-6):
        raise ValueError(f"{label}: expected {expected}, got {observed}")


def check_portfolio(run: PortfolioRun, portfolio: str, groups: int) -> None:
    """Check each exposure path, the split legs and calculator-to-template totals."""
    frame = run.frame
    check_results(run.result, frame)
    # One row of each kind per group. Each ranked cash link and guarantee must
    # have changed the actual amounts. The independent swap EAD is from CC04.
    expected: list[tuple[str, str, float]] = []
    if portfolio in ("mixed", "retail"):
        expected.extend(
            [
                (rp.LN_RETAIL, ApproachType.SA, 250_000.0),
                (rp.LN_RRE, ApproachType.SA, 400_000.0),
                (rp.LN_AIRB_RET, ApproachType.AIRB, 100_000.0),
            ]
        )
    if portfolio in ("mixed", "commercial"):
        expected.extend(
            [
                (rp.LN_CORP_RATED, ApproachType.SA, 4_300_000.0),
                (rp.LN_CORP_UNRATED, ApproachType.SA, 500_000.0),
                (rp.LN_CORP_UNRATED, ApproachType.SA, 2_000_000.0),
                (rp.LN_FIRB, ApproachType.FIRB, 50_000_000.0),
                (rp.LN_SL, ApproachType.SLOTTING, 75_000_000.0),
            ]
        )
    if portfolio in ("mixed", "ccr"):
        expected.append(("ccr__NS", "standardised_ccr", 6_195_816.8114275765))
        ccr = run.reports.c34_02["all"].filter(pl.col("row_ref") == "0110")
        _check_amount("C 34.02 trade count", ccr.item(0, "0020"), 2 * groups)
        _check_amount("C 34.02 EAD", ccr.item(0, "0170"), expected[-1][2] * groups)
        _check_amount("C 34.02 RWA", run.result.rwa_ccr_default, ccr.item(0, "0200"))
    if frame.height != groups * len(expected):
        raise ValueError(f"Expected {groups * len(expected)} result legs, got {frame.height}")
    narrow = frame.select("source_exposure_reference", "approach_applied", "ead_final")
    for source, approach, amount in expected:
        sources = narrow.filter(
            pl.col("source_exposure_reference").str.starts_with(source + "-"),
            pl.col("approach_applied") == approach,
            (pl.col("ead_final") - amount).abs() < 0.01,
        )["source_exposure_reference"]
        if len(sources) != groups or sources.n_unique() != groups:
            raise ValueError(
                f"Expected {groups} distinct {source} legs at {amount} using {approach}"
            )
    capital = run.reports.c_02_00
    if capital is None:
        raise ValueError("Missing OF 02.00")
    credit = capital.filter(pl.col("row_ref") == "0040").item(0, "0010")
    _check_amount("OF 02.00 credit and CCR", credit, float(frame["rwa_pre_floor"].sum()))
