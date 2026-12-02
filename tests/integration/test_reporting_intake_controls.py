"""Reporting-date controls on the file, in-memory and filing entry points.

EUR 1m at 0.88 GBP/EUR and the issue's 50% institution weight gives
GBP 880k EAD and GBP 440k RWA. A GBP 100k SCRA reduces these to 780k/390k.
"""

from dataclasses import replace
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from rwa_calc.api.export import ResultExporter
from rwa_calc.api.service import CreditRiskCalc
from rwa_calc.api.validation import validate_data_path
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.loader import CSVLoader, DataSourceConfig, ParquetLoader
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import make_raw_bundle

MARCH = date(2027, 3, 31)
JUNE = date(2027, 6, 30)
CONFIG = CalculationConfig.basel_3_1(MARCH)
LOAN = "L-INST-ST-001"


@pytest.fixture
def book():
    directory = Path(__file__).parents[1] / "fixtures"
    paths = DataSourceConfig.from_registry()

    def read(table):
        return pl.read_parquet(directory / getattr(paths, f"{table}_file"))

    loans = read("loans").filter(pl.col("loan_reference") == LOAN)
    cp = loans["counterparty_reference"].item()
    return {
        "loans": loans,
        "counterparties": read("counterparties").filter(pl.col("counterparty_reference") == cp),
        "ratings": read("ratings").filter(pl.col("counterparty_reference") == cp),
        "fx_rates": pl.DataFrame(
            {"currency_from": ["EUR"], "currency_to": ["GBP"], "rate": [0.88]}
        ),
        **{
            table: read(table).clear()
            for table in ("facilities", "facility_mappings", "lending_mappings")
        },
    }


def write_book(book, directory, fmt):
    config = DataSourceConfig.from_registry(extension=fmt)
    for table, frame in book.items():
        path = directory / getattr(config, f"{table}_file")
        path.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "csv":
            frame.write_csv(path)
        else:
            frame.write_parquet(path)


def run(book, mode, directory):
    if mode == "memory":
        return PipelineOrchestrator().run_with_data(make_raw_bundle(**book), CONFIG)
    write_book(book, directory, mode)
    loader = CSVLoader(directory) if mode == "csv" else ParquetLoader(directory)
    return PipelineOrchestrator(loader=loader).run(CONFIG)


def amounts(result):
    return result.results.select("exposure_reference", "ead_final", "rwa_final").collect().rows()


@pytest.mark.parametrize("mode", ["memory", "parquet", "csv"])
@pytest.mark.parametrize("balance", ["absent", "null", "zero"])
def test_balance_requires_a_sourced_value(book, mode, balance, tmp_path):
    if balance == "absent":
        book["loans"] = book["loans"].drop("drawn_amount")
    else:
        book["loans"] = book["loans"].with_columns(
            pl.lit(None if balance == "null" else 0.0, dtype=pl.Float64).alias("drawn_amount")
        )
    result = run(book, mode, tmp_path)
    if balance == "zero":
        assert amounts(result) == [(LOAN, 0.0, 0.0)]
    else:
        assert amounts(result) == []
        assert any(
            e.field_name == "drawn_amount" and e.exposure_reference == LOAN for e in result.errors
        )
        if mode != "memory" and balance == "absent":
            assert any(
                "missing" in e.message.lower()
                and e.exposure_reference != LOAN
                and e.field_name == "drawn_amount"
                for e in result.errors
            )


@pytest.mark.parametrize("mode", ["memory", "parquet", "csv"])
@pytest.mark.parametrize("rates", [[0.88, 0.88], [0.88, 0.8], [0.8, 0.88]])
def test_fx_quotes_preserve_cardinality_or_fail_closed(book, mode, rates, tmp_path):
    book["fx_rates"] = pl.DataFrame(
        {
            "currency_from": ["EUR", "EUR", "GBP"],
            "currency_to": ["GBP", "GBP", "EUR"],
            "rate": [*rates, 1.14],
        }
    )
    result = run(book, mode, tmp_path)
    assert any(
        e.code == "DQ004" and "EUR" in e.message and "GBP" in e.message for e in result.errors
    )
    assert amounts(result) == ([(LOAN, 880_000.0, 440_000.0)] if rates[0] == rates[1] else [])


def test_duplicate_quotes_reconcile_original_currency_and_book(book, tmp_path):
    eur = book["loans"].with_columns(pl.lit("EUR_BOOK").alias("book_code"))
    gbp = eur.with_columns(
        pl.lit("GBP_BOOK").alias("book_code"),
        pl.lit("GBP").alias("currency"),
        pl.lit("GBP_LOAN").alias("loan_reference"),
        pl.lit(250_000.0).alias("drawn_amount"),
    )
    book["loans"] = pl.concat([eur, gbp])
    book["fx_rates"] = pl.concat([book["fx_rates"], book["fx_rates"]])
    result = run(book, "parquet", tmp_path).results
    assert result.select("book_code", "original_currency", "original_amount", "ead_final").sort(
        "book_code"
    ).collect().rows() == [
        ("EUR_BOOK", "EUR", 1_000_000.0, 880_000.0),
        ("GBP_BOOK", "GBP", 250_000.0, 250_000.0),
    ]


def provision(ref, as_of, amount=100_000.0):
    return {
        "provision_reference": ref,
        "provision_type": "SCRA",
        "ifrs9_stage": 2,
        "currency": "GBP",
        "amount": amount,
        "as_of_date": as_of,
        "beneficiary_type": "loan",
        "beneficiary_reference": LOAN,
    }


@pytest.mark.parametrize("mode", ["memory", "parquet", "csv"])
@pytest.mark.parametrize(
    ("observations", "ead", "excluded"),
    [
        ([provision("Q1", MARCH)], 780_000.0, False),
        ([provision("Q2", JUNE)], 880_000.0, True),
        ([provision("Q1", MARCH), provision("Q2", JUNE)], 780_000.0, True),
        (
            [provision("A", MARCH, 100_000.0), provision("A", date(2027, 1, 1), 50_000.0)],
            780_000.0,
            False,
        ),
        ([provision("A", None)], 780_000.0, False),
    ],
)
def test_reporting_date_selects_provisions(book, mode, observations, ead, excluded, tmp_path):
    book["provisions"] = pl.from_dicts(observations)
    result = run(book, mode, tmp_path)
    assert amounts(result) == [(LOAN, ead, ead * 0.5)]
    assert any("2027-06-30" in e.message and "Q2" in e.message for e in result.errors) is excluded


@pytest.mark.parametrize("other_date", [MARCH, None])
def test_conflicting_versions_of_a_provision_are_blocked(book, other_date, tmp_path):
    book["provisions"] = pl.from_dicts(
        [provision("A", MARCH), provision("A", other_date, 50_000.0)]
    )
    result = run(book, "memory", tmp_path)
    assert amounts(result) == []
    assert any(e.code == "DQ004" and "provision" in e.message.lower() for e in result.errors)


@pytest.mark.parametrize("mode", ["parquet", "csv"])
def test_required_lending_feed_agrees_with_preflight(book, mode, tmp_path):
    book["lending_mappings"] = pl.DataFrame(
        {"parent_counterparty_reference": ["P"], "child_counterparty_reference": ["C"]}
    )
    write_book(book, tmp_path, mode)
    path = tmp_path / DataSourceConfig.from_registry(extension=mode).lending_mappings_file
    path.unlink()
    assert not validate_data_path(tmp_path, mode).valid
    loader = CSVLoader(tmp_path) if mode == "csv" else ParquetLoader(tmp_path)
    result = PipelineOrchestrator(loader=loader).run(CONFIG)
    assert amounts(result) == []
    assert any("lending_mapping" in e.message for e in result.errors)
    book["lending_mappings"] = book["lending_mappings"].clear()
    result = run(book, mode, tmp_path)
    assert validate_data_path(tmp_path, mode).valid
    assert amounts(result) == [(LOAN, 880_000.0, 440_000.0)]


def test_missing_memory_lending_feed_blocks_before_classification(book):
    result = PipelineOrchestrator().run_with_data(
        replace(make_raw_bundle(**book), lending_mappings=None), CONFIG
    )
    assert amounts(result) == []
    assert any(e.field_name == "lending_mappings" for e in result.errors)


def test_incomplete_ledger_cannot_be_filed(book, tmp_path):
    other = book["loans"].with_columns(
        pl.lit("SECOND").alias("loan_reference"),
        pl.lit(None, dtype=pl.Float64).alias("drawn_amount"),
    )
    book["loans"] = pl.concat([book["loans"], other])
    write_book(book, tmp_path, "parquet")
    service = CreditRiskCalc(
        data_path=tmp_path,
        framework="BASEL_3_1",
        reporting_date=MARCH,
        cache_dir=tmp_path / "cache",
    )
    result = service.calculate()
    assert not result.success
    assert result.summary.exposure_count == 0
    with pytest.raises(ValueError, match="successful calculation"):
        ResultExporter().export_filing_package(
            result,
            tmp_path / "filing",
            entity_identifier="TEST",
            reference_date=MARCH,
            allow_incomplete=True,
            allow_rule_breaks=True,
        )
    assert not (tmp_path / "filing").exists()


def test_nil_lending_feed_requires_both_column_headers(book, tmp_path):
    book["lending_mappings"] = book["lending_mappings"].drop("parent_counterparty_reference")
    result = run(book, "parquet", tmp_path)
    assert amounts(result) == []
    assert any(e.field_name == "lending_mappings" for e in result.errors)


@pytest.mark.parametrize("mode", ["memory", "parquet", "csv"])
def test_future_provision_cannot_introduce_a_current_orphan(book, mode, tmp_path):
    book["provisions"] = pl.from_dicts(
        [{**provision("Q2", JUNE), "beneficiary_reference": "NEXT_PERIOD_LOAN"}]
    )
    result = run(book, mode, tmp_path)
    assert amounts(result) == [(LOAN, 880_000.0, 440_000.0)]
    assert any(e.code == "DQ024" for e in result.errors)
    assert not any(e.code == "DQ005" for e in result.errors)
