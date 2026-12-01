"""Price a direct PSE claim and a comparable protected claim on calendar tenors."""

from dataclasses import replace
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import seal_raw_table
from tests.fixtures.reporting_guarantor_sovereign_portfolio import (
    GTOR_PSE_GB,
    build_reporting_guarantor_sovereign_bundle,
)


def test_pse_three_calendar_month_boundary_on_direct_and_guaranteed_claims():
    bundle = build_reporting_guarantor_sovereign_bundle()
    loan = bundle.loans.filter(pl.col("counterparty_reference") == "GS-CP-PSE-GB")
    guarantee = bundle.guarantees.filter(pl.col("guarantor") == GTOR_PSE_GB)
    # The 92-day claim qualifies. The 90-day claim exceeds its three-month anniversary.
    dates = [
        ("EXACT", date(2027, 7, 1), date(2027, 10, 1), 0.20),
        ("AFTER", date(2027, 2, 1), date(2027, 5, 2), 1.00),
    ]
    loans, guarantees = [], []
    for key, start, end, _ in dates:
        common = loan.with_columns(
            pl.lit(1e6).alias("drawn_amount"),
            pl.lit(start).alias("value_date"),
            pl.lit(end).alias("maturity_date"),
        )
        loans.extend(
            [
                common.with_columns(
                    pl.lit(f"D-{key}").alias("loan_reference"),
                    pl.lit(GTOR_PSE_GB).alias("counterparty_reference"),
                ),
                common.with_columns(pl.lit(f"G-{key}").alias("loan_reference")),
            ]
        )
        guarantees.append(
            guarantee.with_columns(
                pl.lit(f"G-{key}").alias("beneficiary_reference"),
                pl.lit(key).alias("guarantee_reference"),
                pl.lit(1e6).alias("amount_covered"),
                pl.lit(1.0).alias("percentage_covered"),
            )
        )
    result = PipelineOrchestrator().run_with_data(
        replace(
            bundle,
            loans=seal_raw_table(pl.concat(loans), "loans"),
            guarantees=seal_raw_table(pl.concat(guarantees), "guarantees"),
        ),
        CalculationConfig.basel_3_1(date(2027, 3, 31)),
    )
    rows = result.results.collect()
    for key, _, _, expected in dates:
        for route in ("D", "G"):
            exposure = rows.filter(pl.col("exposure_reference").str.starts_with(f"{route}-{key}"))
            assert exposure["ead_final"].sum() == pytest.approx(1e6)
            assert exposure["rwa_final"].sum() == pytest.approx(1e6 * expected)


def test_pse_short_term_expression_accepts_the_existing_threshold_argument() -> None:
    from rwa_calc.engine.sa.jurisdiction import pse_short_term_eligible_expr

    exposures = pl.DataFrame(
        {"cp_country_code": ["GB", "GB", "US"], "original_maturity_years": [0.25, 0.26, 0.2]}
    )
    flags = exposures.select(pse_short_term_eligible_expr(short_term_threshold_years=0.25))
    assert flags.to_series().to_list() == [True, False, False]
