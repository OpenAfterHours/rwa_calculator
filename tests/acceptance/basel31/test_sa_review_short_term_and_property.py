"""Reproduce the short-term ECAI and residential property findings in the Basel review."""

from dataclasses import replace
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from tests.fixtures.p1_103.p1_103 import (
    FACILITY_REF,
    LOAN_REF,
    create_p1103_counterparty,
    create_p1103_facility,
    create_p1103_loan,
    create_p1103_rating,
)
from tests.fixtures.raw_bundle import make_raw_bundle, seal_raw_table
from tests.fixtures.reporting_re_split_portfolio import (
    LN_RRE_EXACT,
    build_reporting_re_split_bundle,
)

_AS_OF = date(2027, 2, 28)
_CONFIG = CalculationConfig.basel_3_1(_AS_OF, permission_mode=PermissionMode.STANDARDISED)


def _rating(agency: str, step: int, day: date, *, short: bool = True) -> pl.DataFrame:
    return create_p1103_rating().with_columns(
        pl.lit(agency).alias("rating_agency"),
        pl.lit(step, dtype=pl.Int8).alias("cqs"),
        pl.lit(day).alias("rating_date"),
        pl.lit(f"{agency}-{day}-{step}").alias("rating_reference"),
        pl.lit(short).alias("is_short_term"),
        pl.lit("facility" if short else None, dtype=pl.String).alias("scope_type"),
        pl.lit(FACILITY_REF if short else None, dtype=pl.String).alias("scope_id"),
    )


def _rated_loan(
    turnover: float, ratings: pl.DataFrame, *, entity: str = "corporate"
) -> pl.DataFrame:
    data = make_raw_bundle(
        loans=create_p1103_loan(),
        facilities=create_p1103_facility(),
        counterparties=create_p1103_counterparty().with_columns(
            pl.lit(entity).alias("entity_type"),
            pl.lit(turnover).alias("annual_revenue"),
            pl.lit(False).alias("is_managed_as_retail"),
        ),
        ratings=ratings,
        facility_mappings=pl.DataFrame(
            {
                "parent_facility_reference": [FACILITY_REF],
                "child_reference": [LOAN_REF],
                "child_type": ["loan"],
            }
        ),
    )
    result = PipelineOrchestrator().run_with_data(data, _CONFIG).results
    return result.filter(pl.col("exposure_reference") == LOAN_REF).collect()


@pytest.mark.parametrize("turnover", [20_000_000.0, 60_000_000.0])
@pytest.mark.parametrize(("step", "weight"), [(3, 1.0), (4, 1.5)])
def test_short_term_corporate_table_includes_rated_smes(
    turnover: float, step: int, weight: float
) -> None:
    row = _rated_loan(turnover, _rating("S&P", step, _AS_OF))
    assert row.item(0, "risk_weight") == weight
    assert row.item(0, "rwa_final") == 1_000_000 * weight
    report = COREPGenerator().generate_from_lazyframe(row.lazy(), framework="BASEL_3_1")
    band = "0230" if step == 3 else "0240"
    corporate = report.c07_00["corporate"].filter(pl.col("row_ref") == band)
    assert corporate.item(0, "0200") == 1_000_000
    assert corporate.item(0, "0220") == 1_000_000 * weight
    assert report.c_02_00.filter(pl.col("row_ref") == "0050").item(0, "0010") == 1_000_000 * weight


def test_sme_long_term_and_unrated_weights() -> None:
    rating = _rating("S&P", 3, _AS_OF, short=False)
    assert _rated_loan(20_000_000.0, rating).item(0, "risk_weight") == 0.75
    assert _rated_loan(20_000_000.0, rating.clear()).item(0, "risk_weight") == 0.85


@pytest.mark.parametrize("entity", ["corporate", "institution"])
def test_short_term_selection_uses_distinct_agencies_effective_on_the_report_date(
    entity: str,
) -> None:
    old = date(2027, 1, 1)
    current = date(2027, 2, 1)
    later = date(2027, 3, 1)
    rows = [_rating("S&P", 4, old), _rating("S&P", 1, current), _rating("Fitch", 4, current)]
    # An obsolete assessment of one issue and a future assessment cannot vote.
    rows += [_rating("Moody's", 2, later), _rating("Other", 2, current, short=False)]
    assert _rated_loan(60_000_000.0, pl.concat(rows), entity=entity).item(0, "risk_weight") == 1.5
    # The second-lowest weight of the three active agencies is the 50% step.
    rows.append(_rating("Moody's", 2, current))
    assert _rated_loan(60_000_000.0, pl.concat(rows), entity=entity).item(0, "risk_weight") == 0.5
    assert (
        _rated_loan(60_000_000.0, pl.concat(rows[:2]), entity=entity).item(0, "risk_weight") == 0.2
    )


@pytest.mark.parametrize(
    ("dependent", "expected"), [(True, 750_000.0), (None, 750_000.0), (False, 560_000.0)]
)
def test_corporate_residential_property_prices_and_reports_on_its_own_terms(
    dependent: bool | None, expected: float
) -> None:
    bundle = build_reporting_re_split_bundle()
    collateral = bundle.collateral.with_columns(
        pl.when(pl.col("beneficiary_reference") == LN_RRE_EXACT)
        .then(pl.lit(dependent, dtype=pl.Boolean))
        .otherwise(pl.col("is_income_producing"))
        .alias("is_income_producing")
    )
    data = replace(bundle, collateral=seal_raw_table(collateral, "collateral"))
    result = PipelineOrchestrator().run_with_data(data, _CONFIG)
    loan = result.results.filter(pl.col("exposure_reference").str.starts_with(LN_RRE_EXACT))
    assert loan.select(pl.col("rwa_final").sum()).collect().item() == pytest.approx(expected)
    if dependent is None:
        assert any(issue.code == "RE007" for issue in result.errors)
    if dependent is not False:
        assert loan.collect().get_column("exposure_class_applied").to_list() == [
            "residential_mortgage"
        ]
        report = COREPGenerator().generate_from_lazyframe(loan, framework="BASEL_3_1")
        band = report.c07_00["real_estate"].filter(pl.col("row_ref") == "0220")
        assert band.item(0, "0200") == pytest.approx(1_000_000.0)


@pytest.mark.parametrize(
    ("external_ahead", "external_equal", "own_ahead", "own_equal", "income_rw", "secured"),
    [
        (0.0, 40_000.0, 0.0, 0.0, 0.50, 176_000 * 200 / 240),
        (40_000.0, 0.0, 0.0, 0.0, 0.625, 136_000.0),
        (0.0, 0.0, 40_000.0, 0.0, 0.50, 176_000.0),
        (0.0, 0.0, 0.0, 40_000.0, 0.50, 176_000.0),
        (10_000.0, 10_000.0, 15_000.0, 5_000.0, 0.625, 166_000 - 151_000 * 10 / 215),
    ],
)
@pytest.mark.parametrize("dependent", [True, False])
def test_property_charges_held_by_the_bank_and_other_lenders(
    external_ahead: float,
    external_equal: float,
    own_ahead: float,
    own_equal: float,
    income_rw: float,
    secured: float,
    dependent: bool,
) -> None:
    # Art. 124C counts all four claims. Only external charges reduce the 55% band
    # under 124F(2), and only external loans ranking ahead trigger 124G(2).
    data = build_reporting_re_split_bundle()
    loans = data.loans.with_columns(
        pl.when(pl.col("loan_reference") == LN_RRE_EXACT)
        .then(200_000.0)
        .otherwise(pl.col("drawn_amount"))
        .alias("drawn_amount")
    )
    selected = pl.col("beneficiary_reference") == LN_RRE_EXACT
    collateral = data.collateral.with_columns(
        pl.when(selected).then(320_000.0).otherwise(pl.col("market_value")).alias("market_value"),
        pl.when(selected).then(None).otherwise(pl.col("property_ltv")).alias("property_ltv"),
        pl.when(selected)
        .then(dependent)
        .otherwise(pl.col("is_income_producing"))
        .alias("is_income_producing"),
        *[
            pl.when(selected).then(value).alias(name)
            for name, value in {
                "external_prior_charge_amount": external_ahead,
                "external_pari_passu_amount": external_equal,
                "own_prior_charge_amount": own_ahead,
                "own_pari_passu_amount": own_equal,
            }.items()
        ],
    )
    raw = replace(
        data,
        loans=seal_raw_table(loans, "loans"),
        collateral=seal_raw_table(collateral, "collateral"),
    )
    result = (
        PipelineOrchestrator()
        .run_with_data(raw, _CONFIG)
        .results.filter(pl.col("exposure_reference").str.starts_with(LN_RRE_EXACT))
        .collect()
    )
    if dependent:
        assert result.item(0, "ltv") == pytest.approx(0.75)
        assert result.item(0, "risk_weight") == pytest.approx(income_rw)
        assert result.item(0, "rwa_final") == pytest.approx(200_000 * income_rw)
    else:
        assert result.filter(pl.col("re_split_role") == "secured").item(
            0, "ead_final"
        ) == pytest.approx(secured)
        assert result.get_column("rwa_final").sum() == pytest.approx(
            0.2 * secured + 200_000 - secured
        )
