"""Parquet and CSV readers: every code as written, and no fact lost silently."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from pack_builders import build_header
from rwa_filer.model import FACT_SCHEMA
from rwa_filer.readers import read_return
from rwa_filer.readers.tabular import read_csv, read_parquet, read_table, table_columns


@pytest.mark.parametrize("suffix", ["csv", "parquet"])
def test_return_filename_is_literal_for_facts_and_columns(tmp_path: Path, suffix: str) -> None:
    selected = tmp_path / f"draft[2].{suffix}"
    other = tmp_path / f"draft2.{suffix}"
    for path, label in [(selected, "selected"), (other, "other")]:
        frame = pl.DataFrame({label: [label]})
        if suffix == "csv":
            frame.write_csv(path)
        else:
            frame.write_parquet(path)

    assert read_table(selected).columns == ["selected"]
    assert table_columns(selected) == ("selected",)


def test_csv_codes_keep_their_leading_zeros(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text("table,sheet,row,column,value\nT02.00.01.01,0001,0010,0010,60\n")

    # Act
    facts = read_csv(path, build_header()).facts

    # Assert
    assert facts.schema == FACT_SCHEMA
    assert facts.row(0) == ("T02.00.01.01", "0001", None, "0010", "0010", 60.0, None, None)


def test_csv_column_names_are_matched_case_insensitively(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text("Table, Row ,COLUMN,Value,Open_Key\nT03.00.01.01,0010,0010,7,GB\n")

    # Act
    facts = read_csv(path, build_header()).facts

    # Assert
    assert (facts["open_key"][0], facts["value"][0]) == ("GB", 7.0)


def test_a_csv_value_with_thousands_separators_is_a_number(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text('table,row,column,value\nT01.00.01.01,0010,0010,"1,234,567.5"\n')

    # Act / Assert
    assert read_csv(path, build_header()).facts["value"][0] == 1234567.5


@pytest.mark.parametrize(
    "written",
    ["1234,56", "0,125", "12,34,567", "1.234,56", "1,2345", ",125", "1_000", "NaN", "inf", "0x10"],
)
def test_a_csv_value_that_is_not_plainly_one_number_is_kept_as_text(
    tmp_path: Path, written: str
) -> None:
    """``1234,56`` is 1,234.56 to whoever wrote it. Read as 123,456 it is filed 100 times over."""
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text(f'table,row,column,value\nT01.00.01.01,0010,0010,"{written}"\n')

    # Act
    facts = read_csv(path, build_header()).facts

    # Assert
    assert facts.select("value", "text_value").rows() == [(None, written)]


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("-1,234", -1234.0),
        ("+12", 12.0),
        ("0.0931", 0.0931),
        (".5", 0.5),
        ("5.", 5.0),
        ("1.5E+06", 1_500_000.0),
        ("1,234,567.", 1_234_567.0),
        (" 42 ", 42.0),
    ],
)
def test_a_csv_value_in_any_ordinary_spelling_of_a_number_is_read(
    tmp_path: Path, written: str, read: float
) -> None:
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text(f'table,row,column,value\nT01.00.01.01,0010,0010,"{written}"\n')

    # Act / Assert
    assert read_csv(path, build_header()).facts["value"].to_list() == [read]


@pytest.mark.parametrize("header", ["table,row,column,value,Value", "table,row,column,value,value"])
def test_a_column_given_twice_is_refused_by_name(tmp_path: Path, header: str) -> None:
    """Which of the two holds the figures is the filer's to say."""
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text(f"{header}\nT01.00.01.01,0010,0010,1,2\n")

    # Act / Assert
    with pytest.raises(ValueError, match=r"facts\.csv.*2 columns named 'value'"):
        read_csv(path, build_header())


def test_an_unparseable_csv_value_is_kept_as_text_not_dropped(tmp_path: Path) -> None:
    """Dropping it would turn a filer's typo into an unreported figure."""
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text("table,row,column,value\nT01.00.01.01,0010,0010,n/a\n")

    # Act
    facts = read_csv(path, build_header()).facts

    # Assert
    assert facts.height == 1
    assert (facts["value"][0], facts["text_value"][0]) == (None, "n/a")


def test_an_explicit_text_value_is_not_overwritten_by_the_rescue(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text("table,row,column,value,text_value\nT01.00.01.01,0010,0030,,a comment\n")

    # Act
    facts = read_csv(path, build_header()).facts

    # Assert
    assert (facts["value"][0], facts["text_value"][0]) == (None, "a comment")


def test_an_empty_csv_cell_is_not_a_fact(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text("table,row,column,value\nT01.00.01.01,0010,0010,\nT01.00.01.01,0020,0010,5\n")

    # Act / Assert
    assert read_csv(path, build_header()).facts["row"].to_list() == ["0020"]


def test_parquet_round_trips_the_canonical_frame(tmp_path: Path) -> None:
    # Arrange
    frame = pl.DataFrame(
        {
            "table": ["T02.00.01.01", "T01.00.01.01"],
            "sheet": ["0001", None],
            "open_key": [None, None],
            "row": ["0010", "0010"],
            "column": ["0010", "0030"],
            "value": [60.0, None],
            "text_value": [None, "a comment"],
            "decimals": [-3, None],
        },
        schema=FACT_SCHEMA,
    )
    path = tmp_path / "facts.parquet"
    frame.write_parquet(path)

    # Act
    facts = read_parquet(path, build_header()).facts

    # Assert
    assert facts.equals(frame)


def test_read_return_dispatches_on_the_suffix(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "facts.CSV"
    path.write_text("table,row,column,value\nT01.00.01.01,0010,0010,1\n")

    # Act / Assert
    assert read_return(path, build_header()).facts.height == 1


def test_a_fact_table_without_a_header_is_a_usage_error(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "facts.csv"
    path.write_text("table,row,column,value\nT01.00.01.01,0010,0010,1\n")

    # Act / Assert
    with pytest.raises(ValueError, match="supply the return header"):
        read_return(path)


def test_an_unsupported_suffix_is_a_usage_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Unsupported file type"):
        read_return(tmp_path / "facts.json", build_header())
