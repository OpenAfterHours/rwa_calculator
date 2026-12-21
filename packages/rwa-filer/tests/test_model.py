"""The canonical return: header round trip and fact-table normalisation."""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from pack_builders import VALID_LEI, build_header
from rwa_filer.model import FACT_SCHEMA, LEI_SCHEME, CanonicalReturn, ReturnHeader, normalise_facts

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------


def test_header_defaults_to_the_lei_scheme_and_sterling() -> None:
    # Act
    header = ReturnHeader(VALID_LEI, date(2027, 3, 31), "PRA001")

    # Assert
    assert (header.entity_scheme, header.currency) == (LEI_SCHEME, "GBP")


def test_header_fields_round_trip() -> None:
    # Arrange
    header = build_header(entity_name="Example Bank", consolidation_basis="consolidated")

    # Act
    rebuilt = ReturnHeader.from_fields(header.as_fields())

    # Assert
    assert rebuilt == header


def test_optional_header_fields_are_omitted_when_unset() -> None:
    # Act
    fields = build_header().as_fields()

    # Assert
    assert "Entity name" not in fields and "Consolidation basis" not in fields


def test_header_labels_are_read_case_insensitively_and_dates_may_carry_a_time() -> None:
    # Arrange
    fields = {
        "ENTITY IDENTIFIER": VALID_LEI,
        "reference date": "2027-03-31 00:00:00",
        "Module": " PRA001 ",
    }

    # Act
    header = ReturnHeader.from_fields(fields)

    # Assert
    assert (header.reference_date, header.module) == (date(2027, 3, 31), "PRA001")


@pytest.mark.parametrize("missing", ["Entity identifier", "Reference date", "Module"])
def test_a_missing_required_header_field_is_named(missing: str) -> None:
    # Arrange
    fields = build_header().as_fields()
    del fields[missing]

    # Act / Assert
    with pytest.raises(ValueError, match=missing):
        ReturnHeader.from_fields(fields)


# ---------------------------------------------------------------------------
# Facts
# ---------------------------------------------------------------------------


def _frame(**columns: list[object]) -> pl.DataFrame:
    return pl.DataFrame(columns)


def test_from_frame_yields_exactly_the_fact_schema() -> None:
    # Arrange — only the required columns, in a scrambled order, with an extra.
    frame = _frame(value=[1.0], column=["0010"], extra=["x"], row=["0010"], table=["T01"])

    # Act
    ret = CanonicalReturn.from_frame(build_header(), frame)

    # Assert
    assert ret.facts.schema == FACT_SCHEMA
    assert ret.facts.row(0) == ("T01", None, None, "0010", "0010", 1.0, None, None)


def test_codes_read_as_numbers_get_their_leading_zeros_back() -> None:
    """A CSV or spreadsheet round trip is the usual way ``0010`` becomes ``10``."""
    # Arrange
    frame = _frame(table=["T01"], sheet=[8], row=[10], column=[30], value=[1.0])

    # Act
    facts = CanonicalReturn.from_frame(build_header(), frame).facts

    # Assert
    assert (facts["sheet"][0], facts["row"][0], facts["column"][0]) == ("0008", "0010", "0030")


def test_codes_that_arrive_as_text_are_left_exactly_as_written() -> None:
    """Padding text would hide a filer's wrong code from the structure check."""
    # Arrange
    frame = _frame(table=["T01"], row=["10"], column=[" 0010 "], value=[1.0])

    # Act
    facts = CanonicalReturn.from_frame(build_header(), frame).facts

    # Assert
    assert (facts["row"][0], facts["column"][0]) == ("10", "0010")


def test_an_unreported_cell_is_not_a_fact() -> None:
    # Arrange — a null value with no text, and a blank text value.
    frame = _frame(
        table=["T01", "T01", "T01"],
        row=["0010", "0020", "0030"],
        column=["0010", "0010", "0010"],
        value=[1.0, None, None],
        text_value=[None, None, "   "],
    )

    # Act
    facts = CanonicalReturn.from_frame(build_header(), frame).facts

    # Assert
    assert facts["row"].to_list() == ["0010"]


def test_a_reported_zero_is_a_fact() -> None:
    # Arrange
    frame = _frame(table=["T01"], row=["0010"], column=["0010"], value=[0.0])

    # Act
    facts = CanonicalReturn.from_frame(build_header(), frame).facts

    # Assert
    assert facts.height == 1 and facts["value"][0] == 0.0


def test_a_nan_is_how_a_source_writes_an_unreported_cell() -> None:
    """A data frame library's missing marker, so it is no fact, as a null is none."""
    # Arrange
    frame = _frame(table=["T01"], row=["0010"], column=["0010"], value=[float("nan")])

    # Act
    facts = CanonicalReturn.from_frame(build_header(), frame).facts

    # Assert
    assert facts.is_empty()


@pytest.mark.parametrize(("bad", "kept"), [(float("inf"), "inf"), (float("-inf"), "-inf")])
def test_an_infinite_figure_is_kept_as_text_not_taken_as_unreported(bad: float, kept: str) -> None:
    """It is a figure whose calculation failed: dropped, the cell would read as zero."""
    # Arrange
    frame = _frame(table=["T01"], row=["0010"], column=["0010"], value=[bad])

    # Act
    facts = CanonicalReturn.from_frame(build_header(), frame).facts

    # Assert
    assert facts.select("value", "text_value").rows() == [(None, kept)]


@pytest.mark.parametrize("missing", ["table", "row", "column", "value"])
def test_a_frame_without_a_required_column_is_refused(missing: str) -> None:
    # Arrange
    columns = {"table": ["T01"], "row": ["0010"], "column": ["0010"], "value": [1.0]}
    del columns[missing]

    # Act / Assert
    with pytest.raises(ValueError, match=missing):
        CanonicalReturn.from_frame(build_header(), pl.DataFrame(columns))


def test_tables_lists_the_distinct_table_codes_sorted() -> None:
    # Arrange
    frame = _frame(
        table=["T02", "T01", "T02"],
        row=["0010"] * 3,
        column=["0010", "0010", "0020"],
        value=[1.0, 2.0, 3.0],
    )

    # Act
    ret = CanonicalReturn.from_frame(build_header(), frame)

    # Assert
    assert ret.tables == ("T01", "T02")
    assert ret.table_facts("T02").height == 2


def test_decimals_is_optional_and_kept_as_given() -> None:
    # Arrange
    frame = pl.DataFrame(
        {
            "table": ["T01", "T01"],
            "row": ["0010", "0020"],
            "column": ["0010", "0010"],
            "value": [1000.0, 2.5],
            "decimals": [-3, None],
        }
    )

    # Act
    ret = CanonicalReturn.from_frame(build_header(), frame)

    # Assert
    assert ret.facts["decimals"].to_list() == [-3, None]
    assert ret.facts.schema["decimals"] == pl.Int32


@pytest.mark.parametrize(
    ("given", "read"),
    [
        (["-3", "2.0", " 0 ", "+4", ""], [-3, 2, 0, 4, None]),
        (["INF", "inf", "+INF", None, "99"], [99, 99, 99, None, 99]),
        ([-3.0, 2.0, float("nan"), float("inf"), None], [-3, 2, None, 99, None]),
        ([-3, 2, 0, None, 99], [-3, 2, 0, None, 99]),
    ],
    ids=["text", "exact", "floats", "integers"],
)
def test_decimals_is_read_however_the_source_types_it(
    given: list[object], read: list[int | None]
) -> None:
    """A column with a gap in it comes out of pandas as floats, and of a CSV as text."""
    # Act
    ret = CanonicalReturn.from_frame(build_header(), _with_decimals(given))

    # Assert
    assert ret.facts["decimals"].to_list() == read


@pytest.mark.parametrize("given", ["thousands", "2.5", 2.5, float("-inf")])
def test_decimals_that_cannot_be_read_are_refused_not_ignored(given: object) -> None:
    """Ignored, the file would state the default accuracy as if the filer had chosen it."""
    # Act / Assert
    with pytest.raises(ValueError, match=r"decimals.*T01.*0010") as refusal:
        CanonicalReturn.from_frame(build_header(), _with_decimals([given]))
    assert str(given) in str(refusal.value)


def test_a_fractional_code_is_left_as_written_not_cut_to_another_row() -> None:
    # Arrange
    frame = _frame(table=["T01", "T01"], row=[15.5, 20.0], column=["0010"] * 2, value=[1.0, 2.0])

    # Act
    facts = CanonicalReturn.from_frame(build_header(), frame).facts

    # Assert
    assert facts["row"].to_list() == ["15.5", "0020"]


def _with_decimals(given: list[object]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "table": ["T01"] * len(given),
            "row": [f"{10 * number:04d}" for number in range(1, len(given) + 1)],
            "column": ["0010"] * len(given),
            "value": [1000.0] * len(given),
            "decimals": given,
        }
    )


def test_filing_indicators_default_to_unset_and_are_kept_when_declared() -> None:
    # Arrange
    frame = pl.DataFrame({"table": ["T01"], "row": ["0010"], "column": ["0010"], "value": [1.0]})

    # Act
    derived = CanonicalReturn.from_frame(build_header(), frame)
    declared = CanonicalReturn.from_frame(build_header(), frame, {"T01.00": True, "T02.00": False})

    # Assert
    assert derived.indicators is None
    assert declared.indicators == {"T01.00": True, "T02.00": False}


def test_normalise_facts_carries_kept_columns_beside_the_facts_as_trimmed_text() -> None:
    # Arrange: integer codes, a blank unit, a numeric reference — as a detail file gives them.
    frame = pl.DataFrame(
        {
            "table": ["T01", "T01", "T01"],
            "row": [10, 20, 30],
            "column": [10, 10, 10],
            "value": [1.0, 2.0, None],
            "unit": [" Retail ", "  ", "Corporate"],
            "ref": [7, 8, 9],
        }
    )

    # Act
    facts = normalise_facts(frame, keep=["unit", "ref"])

    # Assert: the facts exactly as from_frame makes them, the kept columns after.
    assert facts.drop("unit", "ref").equals(CanonicalReturn.from_frame(build_header(), frame).facts)
    assert facts.select("row", "unit", "ref").rows() == [
        ("0010", "Retail", "7"),
        ("0020", None, "8"),
    ]


def test_normalise_facts_refuses_to_keep_a_fact_column_or_a_missing_one() -> None:
    # Arrange
    frame = pl.DataFrame({"table": ["T01"], "row": ["0010"], "column": ["0010"], "value": [1.0]})

    # Act / Assert
    with pytest.raises(ValueError, match="cannot keep column"):
        normalise_facts(frame, keep=["row"])
    with pytest.raises(ValueError, match="cannot keep column"):
        normalise_facts(frame, keep=["unit"])
