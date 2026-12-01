"""Merged-review controls for the dated property evidence and the configured IRB intake."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.edges import RAW_TABLE_EDGES, seal
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.loader import ParquetLoader
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from tests.fixtures.reporting_portfolio import build_reporting_bundle

REPORT_DATE = date(2027, 3, 31)


def test_registered_file_permissions_drive_sanctioned_models_and_filing() -> None:
    calc = PipelineOrchestrator(loader=ParquetLoader(Path(__file__).parents[1] / "fixtures"))
    config = CalculationConfig.basel_3_1(
        reporting_date=REPORT_DATE, permission_mode=PermissionMode.IRB
    )
    result = calc.run(config)
    ledger = result.results.collect()
    row = ledger.filter(pl.col("exposure_reference") == "CONT_COMMIT_001")
    assert row["model_id"].item() == "UK_CORP_PD_01"
    assert row["approach_applied"].item() == "foundation_irb"
    assert row["pd"].item() == pytest.approx(0.01)
    assert row["lgd"].item() == pytest.approx(0.4)
    assert not any(e.code == "DQ005" and "CP_001" in e.message for e in result.errors)
    templates = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    sheet = templates.c08_01["corporate_non_sme_firb"]
    assert sheet.filter(pl.col("row_ref") == "0010")["0010"].item() > 0
    standardised = calc.run(
        CalculationConfig.basel_3_1(
            reporting_date=REPORT_DATE, permission_mode=PermissionMode.STANDARDISED
        )
    )
    assert (
        not standardised.results.filter(pl.col("approach_applied").str.contains("irb"))
        .collect()
        .height
    )


@pytest.mark.parametrize(
    ("attested", "assessment_date", "expected_rwa"),
    [
        (True, REPORT_DATE, 98_333.333333),
        (False, REPORT_DATE, 300_000.0),
        (None, None, 300_000.0),
        (True, date(2027, 4, 1), 300_000.0),
    ],
)
def test_property_qualification_is_evidenced_as_of_the_report(
    attested: bool | None, assessment_date: date | None, expected_rwa: float
) -> None:
    bundle = build_reporting_bundle()
    assert bundle.collateral is not None
    collateral = bundle.collateral.with_columns(
        pl.lit(attested, dtype=pl.Boolean).alias("is_qualifying_re"),
        pl.lit(assessment_date, dtype=pl.Date).alias("qualification_assessment_date"),
        pl.lit("test-assessment").alias("qualification_evidence_reference"),
    )
    result = PipelineOrchestrator().run_with_data(
        replace(bundle, collateral=seal(collateral, RAW_TABLE_EDGES["collateral"])),
        CalculationConfig.basel_3_1(reporting_date=REPORT_DATE),
    )
    row = result.results.filter(pl.col("exposure_reference") == "RP-LN-RRE").collect()
    assert row["ead_final"].item() == pytest.approx(400_000)
    assert row["rwa_final"].item() == pytest.approx(expected_rwa)


@pytest.mark.parametrize("unknown_first", [False, True])
def test_whole_mortgage_requires_all_pledged_properties_to_qualify(unknown_first: bool) -> None:
    bundle = build_reporting_bundle()
    assert bundle.collateral is not None
    pledge = bundle.collateral.filter(pl.col("beneficiary_reference") == "RP-LN-RRE")
    qualified = pledge.with_columns(
        pl.lit("ASSESSED").alias("collateral_reference"),
        pl.lit(True).alias("is_qualifying_re"),
    )
    unknown = pledge.with_columns(
        pl.lit("UNASSESSED").alias("collateral_reference"),
        pl.lit(None, dtype=pl.Boolean).alias("is_qualifying_re"),
    )
    collateral = pl.concat([unknown, qualified] if unknown_first else [qualified, unknown])
    result = PipelineOrchestrator().run_with_data(
        replace(bundle, collateral=seal(collateral, RAW_TABLE_EDGES["collateral"])),
        CalculationConfig.basel_3_1(reporting_date=REPORT_DATE),
    )
    row = result.results.filter(pl.col("exposure_reference") == "RP-LN-RRE").collect()
    assert row["ead_final"].item() == pytest.approx(400_000)
    assert row["rwa_final"].item() == pytest.approx(300_000)


@pytest.mark.parametrize(
    ("assessment", "expected_weight"),
    [(date(2027, 3, 31), 0.20), (date(2027, 4, 1), 0.75), (None, 0.20)],
)
def test_direct_sa_property_assessment_is_effective_on_the_calculation_date(
    assessment: date | None, expected_weight: float
) -> None:
    from rwa_calc.engine.sa import SACalculator

    exposure = pl.LazyFrame(
        {
            "exposure_reference": ["M"],
            "exposure_class": ["retail_mortgage"],
            "ead_final": [100_000.0],
            "cqs": [None],
            "is_sme": [False],
            "is_infrastructure": [False],
            "ltv": [0.50],
            "property_type": ["residential"],
            "cp_is_natural_person": [True],
            "is_qualifying_re": [True],
            "qualification_assessment_date": [assessment],
        },
        schema_overrides={"qualification_assessment_date": pl.Date, "cqs": pl.Int8},
    )
    config = CalculationConfig.basel_3_1(reporting_date=date(2027, 3, 31))
    result = SACalculator().calculate_branch(exposure, config).collect()
    assert result["risk_weight"].item() == pytest.approx(expected_weight)
