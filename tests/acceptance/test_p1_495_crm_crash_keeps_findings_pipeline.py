"""
P1.495 — a run whose CRM stage crashes still reports the findings raised before it.

End to end, the production file path: parquet files on disk -> ``ParquetLoader`` ->
``PipelineOrchestrator.run`` -> ``AggregatedResultBundle``. The feed carries three
data-quality findings that three different channels raise:

- **DQ006 from the loader.** The counterparty's ``entity_type`` is outside the input
  domain; ``engine/loader.py`` validates the frames at load and attaches the finding
  to ``RawDataBundle.errors``.
- **SEC001 from the securitisation stage.** The loan is allocated 70% to one pool and
  50% to another (over 100%); ``engine/stages/securitisation.py`` appends the finding
  to the bundle it republishes on the context. So the finding is on the RUN's bundle,
  not on the one ``run_with_data`` received: an implementation that reads the bundle
  as it was before any stage ran drops it.
- **DQ008 from the classifier stage.** The loan carries ``beel`` on a non-defaulted
  obligor (BEEL is defined for defaulted exposures only; the rule is cited on
  ``contracts/errors.py::beel_on_non_defaulted_exposure_warning``), and
  ``engine/classify/audit.py`` reports it on STAGE_ERRORS.

The CRM processor is then forced to raise. CRM's failure policy is ``"immediate"``,
so the run halts with the error result. Before P1.495 that result held ONLY
``PIPELINE_CRM_PROCESSOR``: both findings were dropped, in both regimes, exactly as
the P1.494 premise audit measured for DQ006. A crashed run is the one whose
diagnostics matter most.

Asserted, per regime (the two can fail separately):

1. the halted run carries the loader's DQ006, the securitisation stage's SEC001 and
   the classifier's DQ008, each IDENTICAL (frozen-dataclass equality) to the one the
   same feed reports on a run that does not crash;
2. in the order the facade merges them on a clean run: bundle findings (the loader's,
   then the securitisation stage's), then stage findings, then the crash error last;
3. the result is otherwise empty (zero rows), as before.

Adequacy: the loader's own bundle carries DQ006 and neither SEC001 nor DQ008, so the
test spans the loader channel, a stage's bundle channel and a stage's STAGE_ERRORS
channel, not one channel twice.

References:
- CLAUDE.md, Error Handling: errors accumulate in ``list[CalculationError]`` and are
  propagated, never dropped. No regulatory article is involved: this is a programming
  defect, with no RWA effect.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.errors import (
    ERROR_BEEL_ON_NON_DEFAULTED_EXPOSURE,
    ERROR_INVALID_COLUMN_VALUE,
    ERROR_SEC_OVER_ALLOCATED,
)
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COUNTERPARTY_SCHEMA,
    FACILITY_MAPPING_SCHEMA,
    FACILITY_SCHEMA,
    LENDING_MAPPING_SCHEMA,
    LOAN_SCHEMA,
    SECURITISATION_ALLOCATION_SCHEMA,
)
from rwa_calc.engine.loader import DataSourceConfig, ParquetLoader
from rwa_calc.engine.pipeline import PipelineOrchestrator

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from rwa_calc.contracts.bundles import AggregatedResultBundle, CRMAdjustedBundle
    from rwa_calc.contracts.errors import CalculationError

COUNTERPARTY_REF = "CP_P1495"
LOAN_REF = "LN_P1495"
OUT_OF_DOMAIN_ENTITY_TYPE = "not_an_entity_type"
CRASH_CODE = "PIPELINE_CRM_PROCESSOR"

CONFIGS: dict[str, Callable[[], CalculationConfig]] = {
    "CRR": lambda: CalculationConfig.crr(reporting_date=date(2026, 6, 30)),
    "B31": lambda: CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30)),
}


class _CrashingCRMProcessor:
    """A CRM processor that fails the way an unexpected engine defect does."""

    def get_crm_unified_bundle(self, data, config, *, pack=None) -> CRMAdjustedBundle:
        raise RuntimeError("forced CRM crash")


def _write_feed(base_dir: Path) -> DataSourceConfig:
    """A one-loan feed: out-of-domain entity_type, over-allocated, BEEL while performing."""
    tables = {
        "counterparties": pl.DataFrame(
            [
                {
                    "counterparty_reference": COUNTERPARTY_REF,
                    "counterparty_name": "P1.495 obligor",
                    "entity_type": OUT_OF_DOMAIN_ENTITY_TYPE,
                    "country_code": "GB",
                    "annual_revenue": 100_000_000.0,
                    "default_status": False,
                }
            ],
            schema=dtypes_of(COUNTERPARTY_SCHEMA),
        ),
        "loans": pl.DataFrame(
            [
                {
                    "loan_reference": LOAN_REF,
                    "product_type": "term_loan",
                    "book_code": "BOOK",
                    "counterparty_reference": COUNTERPARTY_REF,
                    "value_date": date(2025, 1, 2),
                    "maturity_date": date(2030, 1, 2),
                    "currency": "GBP",
                    "drawn_amount": 1_000_000.0,
                    "interest": 0.0,
                    "beel": 10_000.0,
                    "seniority": "senior",
                }
            ],
            schema=dtypes_of(LOAN_SCHEMA),
        ),
        "facilities": pl.DataFrame([], schema=dtypes_of(FACILITY_SCHEMA)),
        "facility_mappings": pl.DataFrame([], schema=dtypes_of(FACILITY_MAPPING_SCHEMA)),
        "lending_mappings": pl.DataFrame([], schema=dtypes_of(LENDING_MAPPING_SCHEMA)),
        "securitisation_allocations": pl.DataFrame(
            [
                {
                    "exposure_reference": LOAN_REF,
                    "exposure_type": "loan",
                    "pool_reference": pool,
                    "allocation_pct": pct,
                }
                for pool, pct in (("POOL_A", 0.7), ("POOL_B", 0.5))
            ],
            schema=dtypes_of(SECURITISATION_ALLOCATION_SCHEMA),
        ),
    }
    paths: dict[str, Path] = {}
    for name, frame in tables.items():
        path = base_dir / f"{name}.parquet"
        frame.write_parquet(path)
        paths[name] = path
    return DataSourceConfig(
        counterparties_file=paths["counterparties"],
        facilities_file=paths["facilities"],
        loans_file=paths["loans"],
        facility_mappings_file=paths["facility_mappings"],
        lending_mappings_file=paths["lending_mappings"],
        securitisation_allocations_file=paths["securitisation_allocations"],
    )


def _loader_finding(errors: list[CalculationError]) -> list[CalculationError]:
    return [
        e
        for e in errors
        if e.code == ERROR_INVALID_COLUMN_VALUE and e.actual_value == OUT_OF_DOMAIN_ENTITY_TYPE
    ]


def _securitisation_finding(errors: list[CalculationError]) -> list[CalculationError]:
    return [e for e in errors if e.code == ERROR_SEC_OVER_ALLOCATED]


def _stage_finding(errors: list[CalculationError]) -> list[CalculationError]:
    return [e for e in errors if e.code == ERROR_BEEL_ON_NON_DEFAULTED_EXPOSURE]


@pytest.fixture(scope="module")
def feed(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, DataSourceConfig]:
    base_dir = tmp_path_factory.mktemp("p1_495_feed")
    return base_dir, _write_feed(base_dir)


@pytest.fixture(scope="module", params=list(CONFIGS))
def runs(
    request: pytest.FixtureRequest, feed: tuple[Path, DataSourceConfig]
) -> tuple[AggregatedResultBundle, AggregatedResultBundle]:
    """(clean run, CRM-crash run) of the same feed under one regime."""
    base_dir, source = feed
    config = CONFIGS[request.param]()
    clean = PipelineOrchestrator(loader=ParquetLoader(base_dir, source)).run(config)
    crashed = PipelineOrchestrator(
        loader=ParquetLoader(base_dir, source),
        crm_processor=_CrashingCRMProcessor(),
    ).run(config)
    return clean, crashed


class TestCrmCrashKeepsFindings:
    """A CRM crash returns the loader's, securitisation's and classifier's findings."""

    def test_feed_raises_one_finding_on_each_channel(self, feed, runs):
        # Arrange
        base_dir, source = feed
        clean, _ = runs

        # Act
        loaded = ParquetLoader(base_dir, source).load()

        # Assert
        assert len(_loader_finding(loaded.errors)) == 1, "the loader must raise the DQ006"
        assert _securitisation_finding(loaded.errors) == [], "SEC001 must come from a stage"
        assert _stage_finding(loaded.errors) == [], "DQ008 must come from a stage, not the load"
        assert len(_securitisation_finding(clean.errors)) == 1, "the stage must raise SEC001"
        assert len(_stage_finding(clean.errors)) == 1, "the classifier must raise the DQ008"
        assert clean.results.collect().height == 1, "the clean run must price the loan"

    def test_crm_crash_keeps_the_loader_finding(self, runs):
        # Arrange
        clean, crashed = runs

        # Act
        kept = _loader_finding(crashed.errors)

        # Assert
        assert kept == _loader_finding(clean.errors), (
            f"CRM crashed and the loader's DQ006 was dropped: {[e.code for e in crashed.errors]}"
        )

    def test_crm_crash_keeps_the_securitisation_stage_finding(self, runs):
        # Arrange
        clean, crashed = runs

        # Act
        kept = _securitisation_finding(crashed.errors)

        # Assert
        assert kept == _securitisation_finding(clean.errors), (
            f"CRM crashed and the securitisation stage's SEC001 was dropped: "
            f"{[e.code for e in crashed.errors]}"
        )

    def test_crm_crash_keeps_the_classifier_finding(self, runs):
        # Arrange
        clean, crashed = runs

        # Act
        kept = _stage_finding(crashed.errors)

        # Assert
        assert kept == _stage_finding(clean.errors), (
            f"CRM crashed and the classifier's DQ008 was dropped: "
            f"{[e.code for e in crashed.errors]}"
        )

    def test_findings_precede_the_crash_error_in_merge_order(self, runs):
        # Arrange
        _, crashed = runs
        codes = [e.code for e in crashed.errors]

        # Act
        positions = [
            crashed.errors.index(_loader_finding(crashed.errors)[0]),
            crashed.errors.index(_securitisation_finding(crashed.errors)[0]),
            crashed.errors.index(_stage_finding(crashed.errors)[0]),
            len(codes) - 1,
        ]

        # Assert
        assert positions == sorted(positions)
        assert codes[-1] == CRASH_CODE
        assert codes.count(CRASH_CODE) == 1

    def test_crashed_result_is_otherwise_empty(self, runs):
        # Arrange
        _, crashed = runs

        # Act
        frame = crashed.results.collect()

        # Assert
        assert frame.height == 0
