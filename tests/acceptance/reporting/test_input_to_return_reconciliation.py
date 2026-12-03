"""Trace source balances through guarantee splits and subordinated-debt reporting."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import polars as pl
import pytest
from tests.fixtures.p1_474.p1_474 import (
    D4_PROVISION,
    build_p1_474_guarantee_split_bundle,
    p1_474_config,
    p1_474_crr_config,
)
from tests.fixtures.raw_bundle import seal_raw_table
from tests.fixtures.reporting_sa_classes_portfolio import (
    LN_CORP_ANCHOR,
    build_reporting_sa_classes_bundle,
)

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator


@pytest.mark.parametrize(
    ("framework", "expected_loss", "sheet"),
    [("CRR", 450_000.0, "corporate"), ("BASEL_3_1", 400_000.0, "corporate_financial_large_firb")],
)
def test_guarantee_legs_account_for_one_specific_provision(framework, expected_loss, sheet):
    data = build_p1_474_guarantee_split_bundle()
    config = p1_474_config() if framework == "BASEL_3_1" else p1_474_crr_config()
    if framework == "CRR":
        # Make the same provision and ratings available at the earlier CRR close.
        data = replace(
            data,
            provisions=seal_raw_table(
                data.provisions.with_columns(pl.lit(config.reporting_date).alias("as_of_date")),
                "provisions",
            ),
            ratings=seal_raw_table(
                data.ratings.with_columns(pl.lit(config.reporting_date).alias("rating_date")),
                "ratings",
            ),
        )
    result = PipelineOrchestrator().run_with_data(data, config)
    assert not result.errors
    assert data.provisions.select(pl.col("amount").sum()).collect().item() == D4_PROVISION
    legs = result.results.sort("exposure_reference").collect()
    assert {"specific_provision_before_guarantee", "sa_equivalent_outstanding"}.isdisjoint(
        legs.columns
    )
    assert legs["ead_final"].to_list() == [300_000.0, 700_000.0]
    assert legs["provision_allocated"].to_list() == pytest.approx([57_000.0, 133_000.0])
    assert float(result.el_summary.total_expected_loss) == expected_loss
    assert float(result.el_summary.cet1_deduction) == expected_loss - D4_PROVISION
    if framework == "BASEL_3_1":
        assert result.output_floor_summary.of_adj == -12.5 * (expected_loss - D4_PROVISION)
    report = COREPGenerator().generate_from_lazyframe(
        result.results, framework=framework, output_floor_summary=result.output_floor_summary
    )
    default_band = report.c08_03[sheet].filter(pl.col("row_ref") == "0170")
    assert default_band.item(0, "0110") == -D4_PROVISION


@pytest.mark.parametrize("seniority", ["subordinated", "Subordinated"])
def test_subordinated_loan_prices_and_reports_in_its_instrument_class(seniority):
    raw = build_reporting_sa_classes_bundle()
    loan = raw.loans.filter(pl.col("loan_reference") == LN_CORP_ANCHOR).with_columns(
        pl.lit(seniority).alias("seniority")
    )
    data = replace(raw, loans=seal_raw_table(loan, "loans"))
    config = CalculationConfig.basel_3_1(date(2027, 3, 31))
    result = PipelineOrchestrator().run_with_data(data, config)
    expected = 9_000_000 * 1.5
    assert result.results.select("rwa_final").collect().item() == expected
    report = COREPGenerator().generate_from_lazyframe(result.results, framework="BASEL_3_1")
    assert report.c07_00["equity"].filter(pl.col("row_ref") == "0240").item(0, "0220") == expected
    assert report.c_02_00.filter(pl.col("row_ref") == "0210").item(0, "0010") == expected
    assert report.c_02_00.filter(pl.col("row_ref") == "0050").item(0, "0010") == expected


@pytest.mark.parametrize(("provision", "expected_rw"), [(190_000.0, 1.5), (200_000.0, 1.0)])
def test_defaulted_sa_guarantee_coverage_uses_the_original_loan(provision, expected_rw):
    raw = build_p1_474_guarantee_split_bundle()
    data = replace(
        raw,
        model_permissions=None,
        loans=seal_raw_table(
            raw.loans.with_columns(pl.lit(True).alias("due_diligence_performed")), "loans"
        ),
        provisions=seal_raw_table(
            raw.provisions.with_columns(pl.lit(provision).alias("amount")), "provisions"
        ),
    )
    config = CalculationConfig.basel_3_1(p1_474_config().reporting_date)
    result = PipelineOrchestrator().run_with_data(data, config)
    assert not result.errors
    remainder = result.results.filter(pl.col("exposure_reference").str.ends_with("__REM")).collect()
    assert remainder.item(0, "risk_weight") == expected_rw
    expected = 300_000 * 0.5 + (1_000_000 - provision - 300_000) * expected_rw
    corep = COREPGenerator().generate_from_lazyframe(result.results, framework="BASEL_3_1")
    assert corep.c_02_00.filter(pl.col("row_ref") == "0050").item(0, "0010") == expected
