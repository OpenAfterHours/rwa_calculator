"""
Benchmark tests for the full RWA calculation pipeline.

Tests end-to-end performance at various scales:
- 10K counterparties: Quick validation
- 100K counterparties: Standard benchmark
- 1M counterparties: Large scale

Usage:
    # Run all pipeline benchmarks
    uv run pytest tests/benchmarks/test_pipeline_benchmark.py --benchmark-only

    # Run specific scale
    uv run pytest tests/benchmarks/test_pipeline_benchmark.py -k "100k" --benchmark-only
"""

from __future__ import annotations

from datetime import date
from typing import Literal

import polars as pl
import pytest

from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import ApproachType, ExposureClass, PermissionMode
from rwa_calc.engine.materialise import materialise_raw_inputs
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.benchmarks.portfolio_run import check_results
from tests.fixtures.irb_test_helpers import (
    create_firb_only_model_permissions,
    create_full_irb_model_permissions,
    enrich_ratings_with_model_id,
)
from tests.fixtures.raw_bundle import make_raw_bundle

# Default reporting date for benchmarks
BENCHMARK_REPORTING_DATE = date(2026, 1, 1)


class InMemoryLoader:
    """Simple loader that returns a pre-built RawDataBundle."""

    def __init__(self, raw_data: RawDataBundle):
        self.raw_data = raw_data

    def load(self) -> RawDataBundle:
        return self.raw_data


def create_pipeline(raw_data: RawDataBundle) -> PipelineOrchestrator:
    """Create a pipeline with in-memory data."""
    return PipelineOrchestrator(loader=InMemoryLoader(raw_data))


# =============================================================================
# HELPER FUNCTION
# =============================================================================


def create_raw_data_bundle(
    dataset: dict[str, pl.LazyFrame],
    *,
    irb: Literal["full", "corporate", "slotting"] | None = None,
) -> RawDataBundle:
    """Supply the FX, models and permissions required for the advertised workload."""
    ratings = dataset["ratings"]
    permissions = specialised = None
    if irb:
        ratings = enrich_ratings_with_model_id(ratings)
        permissions = create_full_irb_model_permissions()
    if irb == "corporate":
        permissions = create_firb_only_model_permissions().filter(
            pl.col("exposure_class") == ExposureClass.CORPORATE
        )
    if irb == "slotting":
        # SL borrowers in the original generator have categories embedded in
        # individual loan IDs. Use a single consistent slot per borrower.
        specialised = (
            dataset["counterparties"]
            .filter(pl.col("entity_type") == "specialised_lending")
            .select(
                "counterparty_reference",
                sl_type=pl.lit("project_finance"),
                slotting_category=pl.lit("strong"),
                is_hvcre=pl.lit(False),
            )
        )
        permissions = create_full_irb_model_permissions().filter(
            (pl.col("exposure_class") != ExposureClass.SPECIALISED_LENDING)
            | (pl.col("approach") == ApproachType.SLOTTING)
        )
    return make_raw_bundle(
        counterparties=dataset["counterparties"],
        facilities=dataset["facilities"],
        loans=dataset["loans"],
        contingents=dataset["contingents"],
        collateral=dataset["collateral"],
        guarantees=pl.LazyFrame(
            schema={
                "guarantee_reference": pl.String,
                "guarantee_type": pl.String,
                "guarantor": pl.String,
                "currency": pl.String,
                "maturity_date": pl.Date,
                "amount_covered": pl.Float64,
                "percentage_covered": pl.Float64,
                "beneficiary_type": pl.String,
                "beneficiary_reference": pl.String,
            }
        ),
        provisions=pl.LazyFrame(
            schema={
                "provision_reference": pl.String,
                "provision_type": pl.String,
                "ifrs9_stage": pl.Int8,
                "currency": pl.String,
                "amount": pl.Float64,
                "as_of_date": pl.Date,
                "beneficiary_type": pl.String,
                "beneficiary_reference": pl.String,
            }
        ),
        ratings=ratings,
        model_permissions=permissions,
        specialised_lending=specialised,
        fx_rates=pl.LazyFrame(
            {
                "currency_from": ["EUR", "USD"],
                "currency_to": ["GBP", "GBP"],
                "rate": [0.85, 0.78],
            }
        ),
        facility_mappings=dataset["facility_mappings"],
        org_mappings=dataset["org_mappings"],
        lending_mappings=pl.LazyFrame(
            schema={
                "parent_counterparty_reference": pl.String,
                "child_counterparty_reference": pl.String,
            }
        ),
    )


def _check_pipeline(
    result: AggregatedResultBundle,
    data: RawDataBundle,
    required: ApproachType = ApproachType.SA,
) -> None:
    """Guard against timing a failed pipeline, empty portfolio or silent SA fallback."""
    frame = result.results.select(
        "source_exposure_reference", "ead_final", "rwa_final", "approach_applied"
    ).collect()
    check_results(result, frame)
    assert required.value in frame["approach_applied"].unique().to_list()
    # Count source loans directly. Additional facilities, contingents and
    # split legs must not hide omitted input loans.
    missing = (
        data.loans.select("loan_reference")
        .join(
            frame.lazy().select("source_exposure_reference"),
            left_on="loan_reference",
            right_on="source_exposure_reference",
            how="anti",
        )
        .select(pl.len())
        .collect()
        .item()
    )
    assert missing == 0, f"Missing {missing} input loans"


def create_stage_input_bundle(dataset: dict[str, pl.LazyFrame]) -> RawDataBundle:
    """The bundle a stage receives: the raw tables read once, as the pipeline hands them on.

    ``PipelineOrchestrator.run_with_data`` reads every input table before the
    first stage (``materialise_raw_inputs``), so a benchmark that drives a stage
    directly must do the same. Handed the dataset's parquet scans instead, the
    stage builds plans that reach the files through about a thousand scan
    leaves, which no pipeline run does and which Polars 2.x's in-memory engine
    can fail to return from (docs/architecture/pipeline-collect-barriers.md,
    "Raw inputs").
    """
    return materialise_raw_inputs(create_raw_data_bundle(dataset))


# =============================================================================
# 10K SCALE PIPELINE BENCHMARKS
# =============================================================================


@pytest.mark.benchmark
@pytest.mark.scale_10k
class TestPipelineBenchmark10K:
    """Full pipeline benchmarks at 10K counterparty scale."""

    def test_full_pipeline_sa_10k(
        self,
        benchmark,
        dataset_10k: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark full SA pipeline at 10K scale.

        Target: < 2 seconds
        """
        raw_data = create_raw_data_bundle(dataset_10k)
        config = CalculationConfig.crr(BENCHMARK_REPORTING_DATE)  # SA only

        pipeline = create_pipeline(raw_data)

        result = benchmark(lambda: pipeline.run(config))

        _check_pipeline(result, raw_data, ApproachType.SA)
        assert result.sa_results is not None

    def test_full_pipeline_crr_10k(
        self,
        benchmark,
        dataset_10k: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark full CRR pipeline (SA + IRB) at 10K scale.

        Target: < 3 seconds
        """
        raw_data = create_raw_data_bundle(dataset_10k, irb="full")
        config = CalculationConfig.crr(
            BENCHMARK_REPORTING_DATE,
            permission_mode=PermissionMode.IRB,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark(lambda: pipeline.run(config))

        _check_pipeline(result, raw_data, ApproachType.AIRB)


# =============================================================================
# 100K SCALE PIPELINE BENCHMARKS
# =============================================================================


@pytest.mark.benchmark
@pytest.mark.scale_100k
class TestPipelineBenchmark100K:
    """Full pipeline benchmarks at 100K counterparty scale."""

    def test_full_pipeline_sa_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark full SA pipeline at 100K scale.

        Target: < 3 seconds
        """
        raw_data = create_raw_data_bundle(dataset_100k)
        config = CalculationConfig.crr(BENCHMARK_REPORTING_DATE)

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        _check_pipeline(result, raw_data, ApproachType.SA)
        assert result.sa_results is not None

    def test_full_pipeline_crr_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark full CRR pipeline (SA + IRB) at 100K scale.

        Target: < 3 seconds
        """
        raw_data = create_raw_data_bundle(dataset_100k, irb="full")
        config = CalculationConfig.crr(
            BENCHMARK_REPORTING_DATE,
            permission_mode=PermissionMode.IRB,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        _check_pipeline(result, raw_data, ApproachType.AIRB)

    def test_pipeline_throughput_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
        dataset_100k_stats: dict,
    ):
        """
        Measure throughput: exposures processed per second.
        """
        raw_data = create_raw_data_bundle(dataset_100k)
        config = CalculationConfig.crr(BENCHMARK_REPORTING_DATE)

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        _check_pipeline(result, raw_data, ApproachType.SA)
        # Get timing from benchmark (stats is None when benchmarking is disabled)
        if result.sa_results is not None and benchmark.stats is not None:
            sa_df = result.sa_results.collect()
            mean_time = benchmark.stats.stats.mean
            print(f"\nExposures processed: {len(sa_df)}")
            print(f"Approximate throughput: {len(sa_df) / mean_time:.0f} exposures/second")


# =============================================================================
# 1M SCALE PIPELINE BENCHMARKS (Slow)
# =============================================================================


@pytest.mark.benchmark
@pytest.mark.scale_1m
@pytest.mark.slow
class TestPipelineBenchmark1M:
    """Full pipeline benchmarks at 1M counterparty scale (slow)."""

    def test_full_pipeline_sa_1m(
        self,
        benchmark,
        dataset_1m: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark full SA pipeline at 1M scale.

        Target: < 120 seconds
        """
        raw_data = create_raw_data_bundle(dataset_1m)
        config = CalculationConfig.crr(BENCHMARK_REPORTING_DATE)

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=2,
            warmup_rounds=0,
            iterations=1,
        )

        _check_pipeline(result, raw_data, ApproachType.SA)


# =============================================================================
# INDIVIDUAL COMPONENT BENCHMARKS
# =============================================================================


@pytest.mark.benchmark
@pytest.mark.scale_100k
class TestComponentBenchmarks100K:
    """Benchmark individual pipeline components at 100K scale."""

    def test_classifier_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
    ):
        """Benchmark exposure classifier at 100K scale."""
        from rwa_calc.engine.classify import ExposureClassifier
        from rwa_calc.engine.hierarchy import HierarchyResolver

        raw_data = create_stage_input_bundle(dataset_100k)
        config = CalculationConfig.crr(BENCHMARK_REPORTING_DATE)

        # Setup: resolve hierarchy first
        resolver = HierarchyResolver()
        resolved = resolver.resolve(raw_data, config)

        classifier = ExposureClassifier()

        result = benchmark.pedantic(
            lambda: classifier.classify(resolved, config),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        assert result is not None

    def test_sa_calculator_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
    ):
        """Benchmark SA calculator at 100K scale."""
        from rwa_calc.engine.classify import ExposureClassifier
        from rwa_calc.engine.crm.processor import CRMProcessor
        from rwa_calc.engine.hierarchy import HierarchyResolver
        from rwa_calc.engine.sa.calculator import SACalculator

        raw_data = create_stage_input_bundle(dataset_100k)
        config = CalculationConfig.crr(BENCHMARK_REPORTING_DATE)

        # Setup: resolve hierarchy and classify
        resolver = HierarchyResolver()
        resolved = resolver.resolve(raw_data, config)

        classifier = ExposureClassifier()
        classified = classifier.classify(resolved, config)

        crm = CRMProcessor()
        crm_adjusted = crm.get_crm_unified_bundle(classified, config)
        # Branch entry point (Phase 2 deleted the bundle-based calculate):
        # filter the unified frame to the SA branch, as the orchestrator does.
        sa_exposures = crm_adjusted.exposures.filter(pl.col("approach") == ApproachType.SA.value)

        sa_calc = SACalculator()

        result = benchmark.pedantic(
            lambda: sa_calc.calculate_branch(sa_exposures, config).collect(),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        assert result is not None


# =============================================================================
# APPROACH-SPECIFIC BENCHMARKS (SA, IRB, Slotting)
# =============================================================================


@pytest.mark.benchmark
@pytest.mark.scale_100k
class TestApproachBenchmarks100K:
    """Benchmark different calculation approaches at 100K scale."""

    def test_sa_only_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark SA-only calculation at 100K scale.

        All exposures use Standardised Approach (no IRB).
        """
        raw_data = create_raw_data_bundle(dataset_100k)
        config = CalculationConfig.crr(
            BENCHMARK_REPORTING_DATE,
            permission_mode=PermissionMode.STANDARDISED,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        _check_pipeline(result, raw_data, ApproachType.SA)
        assert result.sa_results is not None

    def test_full_irb_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark full IRB calculation at 100K scale.

        All eligible exposures use IRB approach.
        """
        raw_data = create_raw_data_bundle(dataset_100k, irb="full")
        config = CalculationConfig.crr(
            BENCHMARK_REPORTING_DATE,
            permission_mode=PermissionMode.IRB,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        _check_pipeline(result, raw_data, ApproachType.AIRB)

    def test_irb_with_slotting_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark IRB + slotting calculation at 100K scale.

        Specialised lending uses slotting approach, others use IRB.
        """
        raw_data = create_raw_data_bundle(dataset_100k, irb="slotting")
        config = CalculationConfig.crr(
            BENCHMARK_REPORTING_DATE,
            permission_mode=PermissionMode.IRB,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        _check_pipeline(result, raw_data, ApproachType.SLOTTING)

    def test_partial_irb_corporate_only_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark partial IRB (corporate only) at 100K scale.

        Only corporate exposures use F-IRB, all others use SA.
        """
        raw_data = create_raw_data_bundle(dataset_100k, irb="corporate")
        config = CalculationConfig.crr(
            BENCHMARK_REPORTING_DATE,
            permission_mode=PermissionMode.IRB,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        _check_pipeline(result, raw_data, ApproachType.FIRB)

    def test_basel_3_1_with_output_floor_100k(
        self,
        benchmark,
        dataset_100k: dict[str, pl.LazyFrame],
    ):
        """
        Benchmark Basel 3.1 calculation with output floor at 100K scale.

        Uses Basel 3.1 framework with 72.5% output floor.
        """
        raw_data = create_raw_data_bundle(dataset_100k, irb="full")
        config = CalculationConfig.basel_3_1(
            date(2030, 1, 1),  # Full output floor
            permission_mode=PermissionMode.IRB,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=3,
            warmup_rounds=1,
            iterations=1,
        )

        _check_pipeline(result, raw_data, ApproachType.AIRB)


@pytest.mark.benchmark
@pytest.mark.scale_1m
@pytest.mark.slow
class TestApproachBenchmarks1M:
    """Benchmark different calculation approaches at 1M scale."""

    def test_sa_only_1m(
        self,
        benchmark,
        dataset_1m: dict[str, pl.LazyFrame],
    ):
        """Benchmark SA-only calculation at 1M scale."""
        raw_data = create_raw_data_bundle(dataset_1m)
        config = CalculationConfig.crr(
            BENCHMARK_REPORTING_DATE,
            permission_mode=PermissionMode.STANDARDISED,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=2,
            warmup_rounds=0,
            iterations=1,
        )
        _check_pipeline(result, raw_data, ApproachType.SA)

    def test_full_irb_1m(
        self,
        benchmark,
        dataset_1m: dict[str, pl.LazyFrame],
    ):
        """Benchmark full IRB calculation at 1M scale."""
        raw_data = create_raw_data_bundle(dataset_1m, irb="full")
        config = CalculationConfig.crr(
            BENCHMARK_REPORTING_DATE,
            permission_mode=PermissionMode.IRB,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=2,
            warmup_rounds=0,
            iterations=1,
        )
        _check_pipeline(result, raw_data, ApproachType.AIRB)

    def test_irb_with_slotting_1m(
        self,
        benchmark,
        dataset_1m: dict[str, pl.LazyFrame],
    ):
        """Benchmark IRB + slotting calculation at 1M scale."""
        raw_data = create_raw_data_bundle(dataset_1m, irb="slotting")
        config = CalculationConfig.crr(
            BENCHMARK_REPORTING_DATE,
            permission_mode=PermissionMode.IRB,
        )

        pipeline = create_pipeline(raw_data)

        result = benchmark.pedantic(
            lambda: pipeline.run(config),
            rounds=2,
            warmup_rounds=0,
            iterations=1,
        )
        _check_pipeline(result, raw_data, ApproachType.SLOTTING)


# =============================================================================
# MEMORY BENCHMARKS
# =============================================================================


@pytest.mark.benchmark
class TestPipelineMemoryBenchmark:
    """Memory usage benchmarks for full pipeline."""

    def test_pipeline_memory_100k(
        self,
        dataset_100k: dict[str, pl.LazyFrame],
        memory_tracker,
    ):
        """
        Track memory usage for full pipeline at 100K scale.

        Target: < 2 GB peak
        """
        raw_data = create_raw_data_bundle(dataset_100k)
        config = CalculationConfig.crr(BENCHMARK_REPORTING_DATE)

        pipeline = create_pipeline(raw_data)

        with memory_tracker as tracker:
            result = pipeline.run(config)
        _check_pipeline(result, raw_data, ApproachType.SA)

        print(f"\nPeak memory usage: {tracker.peak_mb:.2f} MB")
        assert tracker.peak_mb < 4000, (
            f"Memory usage {tracker.peak_mb:.2f} MB exceeds 4000 MB limit"
        )


# =============================================================================
# SUMMARY STATISTICS
# =============================================================================


@pytest.mark.benchmark
class TestBenchmarkSummary:
    """Print summary statistics for benchmark datasets."""

    def test_print_dataset_stats_100k(
        self,
        dataset_100k_stats: dict,
    ):
        """Print statistics for 100K dataset."""
        print("\n" + "=" * 60)
        print("100K BENCHMARK DATASET STATISTICS")
        print("=" * 60)

        for name, info in dataset_100k_stats.items():
            _print_stats_section(name, info)

        print("\n" + "=" * 60)


# =============================================================================
# PRIVATE HELPERS
# =============================================================================


def _print_stats_section(name: str, info: object) -> None:
    """Dispatch one dataset-stats section to its printer based on its name/shape."""
    if isinstance(info, dict) and "count" in info:
        print(f"\n{name}:")
        print(f"  Count: {info['count']:,}")  # ty: ignore[invalid-argument-type]
    elif name == "entity_distribution" and isinstance(info, dict):
        _print_entity_distribution(name, info)
    elif name == "org_hierarchy" and isinstance(info, dict):
        _print_scalar_mapping(name, info)
    elif name == "facility_hierarchy" and isinstance(info, dict):
        _print_nested_mapping(name, info)


def _print_entity_distribution(name: str, info: dict) -> None:
    """Print a flat entity -> count mapping."""
    print(f"\n{name}:")
    for entity, count in info.items():
        print(f"  {entity}: {count:,}")


def _print_scalar_mapping(name: str, info: dict) -> None:
    """Print a flat key -> value mapping, formatting floats to 2dp."""
    print(f"\n{name}:")
    for key, value in info.items():
        if isinstance(value, float):
            print(f"  {key}: {value:.2f}")
        else:
            print(f"  {key}: {value:,}")


def _print_nested_mapping(name: str, info: dict) -> None:
    """Print a key -> value mapping where values may themselves be sub-mappings."""
    print(f"\n{name}:")
    for key, value in info.items():
        if isinstance(value, dict):
            print(f"  {key}:")
            for k, v in value.items():
                print(f"    {k}: {v:,}")
        else:
            print(f"  {key}: {value:,}")
