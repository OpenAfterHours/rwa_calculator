"""What a file says of itself before it is read as a return: its kind, its header, its units."""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl
import pytest

from dash_builders import CLEAN_CSV, HEADER
from rwa_filer.readers import HeaderFields, open_source
from rwa_filer.readers.excel import write_workbook
from rwa_filer.readers.heading import read_heading
from rwa_filer.release import resolve_release
from rwa_filer.xbrl.writer import write_instance

if TYPE_CHECKING:
    from pathlib import Path

BY_UNIT = """table,sheet,row,column,value,Reporting Unit,line_id
OF07.00.01.01,0008,0010,0010,10,Group,
OF07.00.01.01,0008,0010,0010,6,Asset Finance,a1
OF07.00.01.01,0008,0010,0010,4,Private Banking,b1
"""


def test_an_instance_says_everything_a_return_needs(tmp_path: Path) -> None:
    # Arrange
    table = tmp_path / "clean.csv"
    table.write_text(CLEAN_CSV)
    source = open_source(table, HEADER)
    written = write_instance(source.ret, source.pack)
    path = tmp_path / "return.xbrl"
    path.write_bytes(written.content)

    # Act
    heading = read_heading(path)

    # Assert
    stated = source.ret.header
    assert heading.kind == "XBRL instance"
    assert heading.header == HeaderFields(
        entity=stated.entity_identifier,
        reference_date=stated.reference_date,
        module=stated.module,
        currency=stated.currency,
        entity_scheme=stated.entity_scheme,
    )
    assert heading.header.reference_date == HEADER.reference_date
    assert heading.figures == written.facts
    assert heading.columns == heading.codes == ()


def test_a_fact_table_says_its_rows_and_its_units_and_no_header(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "by-unit.csv"
    path.write_text(BY_UNIT)

    # Act
    heading = read_heading(path)

    # Assert
    assert heading.kind == "CSV fact table"
    assert heading.header == HeaderFields()
    assert heading.figures == 3
    assert heading.columns == ("Reporting Unit", "line_id")
    assert (heading.unit, heading.group) == ("Reporting Unit", "Group")
    assert heading.codes == ("Asset Finance", "Group", "Private Banking")


def test_a_parquet_file_is_read_as_a_csv_one_is(tmp_path: Path) -> None:
    # Arrange
    text, stored = tmp_path / "by-unit.csv", tmp_path / "by-unit.parquet"
    text.write_text(BY_UNIT)
    pl.read_csv(text, infer_schema=False).write_parquet(stored)

    # Act
    heading, same = read_heading(stored), read_heading(text)

    # Assert
    assert heading.kind == "Parquet fact table"
    assert (heading.figures, heading.columns, heading.codes) == (
        same.figures,
        same.columns,
        same.codes,
    )


def test_a_column_that_only_might_be_the_unit_is_offered_and_not_picked(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "by-desk.csv"
    path.write_text(BY_UNIT.replace("Reporting Unit", "desk"))

    # Act
    heading = read_heading(path)

    # Assert
    assert heading.columns == ("desk", "line_id")
    assert heading.unit is heading.group is None
    assert heading.codes == ()


def test_a_blank_workbook_is_known_as_one_that_says_nothing_yet(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "blank.xlsx"
    write_workbook(resolve_release("LVR001").pack, path)

    # Act
    heading = read_heading(path)

    # Assert
    assert heading.kind == "Excel workbook"
    assert heading.header.entity is heading.header.reference_date is None


@pytest.mark.parametrize(
    ("name", "content", "why"),
    [
        ("absent.csv", None, "file not found"),
        ("notes.docx", b"PK", "unsupported file type"),
        ("empty.csv", b"", "not readable as a CSV fact table"),
        ("torn.parquet", b"PAR1", "not readable as a Parquet fact table"),
        ("torn.xbrl", b"<xbrl", "not well-formed XML"),
    ],
)
def test_a_file_that_is_not_what_it_says_is_refused_with_the_reason(
    tmp_path: Path, name: str, content: bytes | None, why: str
) -> None:
    # Arrange
    path = tmp_path / name
    if content is not None:
        path.write_bytes(content)

    # Act / Assert
    with pytest.raises(ValueError, match=f"(?i){why}"):
        read_heading(path)
