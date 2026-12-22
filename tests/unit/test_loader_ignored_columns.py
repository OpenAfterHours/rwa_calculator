"""
What the file loaders say about a column they cannot use, and how a CSV is typed.

The seal drops a column no schema declares. That is right, but it was silent, so a
misspelt optional column ("property_ltv" as "propertyltv") read as "not supplied" and the
run went on with the default. DQ026 names it.

A CSV file has no types of its own. Polars types an empty column as text, and the seal
then reported about fifty empty optional columns of an ordinary extract as unreadable
(DQ014), burying the ones that were.

References:
- src/rwa_calc/engine/loader.py (_report_ignored_columns, CSVLoader)
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.errors import CalculationError
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import LOAN_SCHEMA
from rwa_calc.engine.loader import CSVLoader, ParquetLoader

_TABLES: dict[str, dict[str, list[Any]]] = {
    "counterparty/counterparties": {
        "counterparty_reference": ["C1"],
        "entity_type": ["corporate"],
    },
    "exposures/facilities": {"facility_reference": ["F1"], "counterparty_reference": ["C1"]},
    "exposures/facility_mapping": {
        "parent_facility_reference": ["F1"],
        "child_reference": ["L1"],
        "child_type": ["loan"],
    },
    "mapping/lending_mapping": {
        "parent_counterparty_reference": ["C1"],
        "child_counterparty_reference": ["C1"],
    },
}
_LOAN: dict[str, list[Any]] = {
    "loan_reference": ["L1"],
    "counterparty_reference": ["C1"],
    "drawn_amount": [1000.0],
}


def _write(folder: Path, extension: str, **tables: dict[str, list[Any]] | pl.DataFrame) -> None:
    for name, columns in {**_TABLES, **tables}.items():
        path = folder / f"{name.replace('__', '/')}.{extension}"
        path.parent.mkdir(exist_ok=True)
        frame = pl.DataFrame(columns)
        frame.write_csv(path) if extension == "csv" else frame.write_parquet(path)


def _ignored(errors: list[CalculationError]) -> list[CalculationError]:
    return [error for error in errors if error.code == "DQ026"]


def test_a_misspelt_column_is_named_with_the_one_it_is_close_to(tmp_path: Path) -> None:
    _write(tmp_path, "parquet", exposures__loans={**_LOAN, "maturitydate": [date(2030, 1, 1)]})

    found = _ignored(ParquetLoader(tmp_path).load().errors)

    assert [(e.actual_value, e.expected_value) for e in found] == [
        ("maturitydate", "maturity_date")
    ]
    assert "did you mean that?" in found[0].message


def test_other_unknown_columns_share_one_warning(tmp_path: Path) -> None:
    extra = {"relationship_manager": ["x"], "branch_postcode": ["y"]}
    _write(tmp_path, "parquet", exposures__loans={**_LOAN, **extra})

    found = _ignored(ParquetLoader(tmp_path).load().errors)

    assert len(found) == 1
    assert "[loans] 2 column(s)" in found[0].message
    assert found[0].actual_value == "relationship_manager, branch_postcode"


def test_a_column_that_was_supplied_is_not_suggested(tmp_path: Path) -> None:
    """An old copy kept beside the real column is unknown, not a misspelling."""
    extra = {"drawn_amount_1": [999.0]}
    _write(tmp_path, "parquet", exposures__loans={**_LOAN, **extra})

    found = _ignored(ParquetLoader(tmp_path).load().errors)

    assert [e.expected_value for e in found] == [None]


def test_a_file_of_declared_columns_raises_nothing(tmp_path: Path) -> None:
    padded = {f" {name.upper()} ": values for name, values in _LOAN.items()}
    _write(tmp_path, "parquet", exposures__loans=padded)

    bundle = ParquetLoader(tmp_path).load()

    assert not _ignored(bundle.errors)
    assert bundle.loans.collect()["drawn_amount"].to_list() == [1000.0]


@pytest.fixture()
def every_column_mostly_empty() -> pl.DataFrame:
    """An ordinary extract: every loan column is there, three hold anything."""
    schema = dtypes_of(LOAN_SCHEMA)
    row = dict.fromkeys(schema) | {name: values[0] for name, values in _LOAN.items()}
    return pl.DataFrame([row], schema=schema)


def test_an_empty_csv_column_is_not_unreadable(
    tmp_path: Path, every_column_mostly_empty: pl.DataFrame
) -> None:
    _write(tmp_path, "csv", exposures__loans=every_column_mostly_empty)

    bundle = CSVLoader(tmp_path).load()

    assert "DQ014" not in {error.code for error in bundle.errors}
    assert bundle.loans.collect_schema() == pl.Schema(dtypes_of(LOAN_SCHEMA))


def test_a_csv_column_is_typed_from_all_of_its_rows(tmp_path: Path) -> None:
    """Whole numbers for two hundred rows, then a decimal, is a column of decimals."""
    amounts = [*range(1, 201), 0.75]
    loans = {
        "loan_reference": [f"L{i}" for i in range(len(amounts))],
        "counterparty_reference": ["C1"] * len(amounts),
        "drawn_amount": [str(amount) for amount in amounts],
    }
    _write(tmp_path, "csv", exposures__loans=loans)

    bundle = CSVLoader(tmp_path).load()

    assert "DQ014" not in {error.code for error in bundle.errors}
    assert bundle.loans.collect()["drawn_amount"].sum() == pytest.approx(sum(amounts))


def test_text_in_a_csv_amount_is_still_unreadable(tmp_path: Path) -> None:
    _write(tmp_path, "csv", exposures__loans={**_LOAN, "drawn_amount": ["1,000.00"]})

    errors = CSVLoader(tmp_path).load().errors

    assert ("DQ014", "drawn_amount") in {(error.code, error.field_name) for error in errors}
