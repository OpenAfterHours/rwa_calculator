"""
Unit tests: ``cast_to_declared`` - a supplied column into its declared dtype.

Pipeline position:
    (no pipeline stage - ``data/column_spec.py::cast_to_declared`` is the cast
    the loader seal, the standalone-table loader and the reporting control
    readers all share)

Key responsibilities:
- Pin the date text the calculator reads. Polars 2.0 removed the String -> Date
  cast; ``cast_to_declared`` replaces it with a parser, and the claim is that
  it reads exactly what the cast read. The expected values below were measured
  on Polars 1.42.1's cast, so a parser that drifts from it fails here.
- Pin the two strictness modes: the loader's lenient boundary nulls an
  unreadable value, the reporting readers raise on one.
- Keep the scope honest: ``Date`` is the only temporal dtype an input contract
  declares, so it is the only one the function knows how to read from text. A
  schema that starts declaring a Datetime or Time input column fails here and
  points at the function.

References:
- docs/architecture/pipeline-collect-barriers.md ("Polars 2 upgrade")
- https://docs.pola.rs/releases/upgrade/2/ (String -> temporal casts removed)
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.data.column_spec import DATE_TEXT_FORMAT, cast_to_declared
from rwa_calc.data.schemas import TABLE_SCHEMAS

# ---------------------------------------------------------------------------
# The corpus - measured on Polars 1.42.1, ``pl.col(c).cast(pl.Date, strict=False)``
# ---------------------------------------------------------------------------

_JAN_5 = date(2026, 1, 5)

#: Text the removed cast READ, with the date it produced.
_READ: dict[str, date] = {
    "2026-01-05": _JAN_5,
    # unpadded fields
    "2026-1-5": _JAN_5,
    "2026-01-5": _JAN_5,
    "2026-1-05": _JAN_5,
    # whitespace at either end - a fixed-width or newline-terminated field
    " 2026-01-05": _JAN_5,
    "2026-01-05 ": _JAN_5,
    "  2026-01-05  ": _JAN_5,
    "2026-01-05\n": _JAN_5,
    "2026-01-05\r\n": _JAN_5,
    "2026-01-05\t": _JAN_5,
    "\t2026-01-05": _JAN_5,
    "\n2026-01-05": _JAN_5,
    "2026-01-05 ": _JAN_5,
    " 2026-01-05": _JAN_5,
    # whitespace before a separator or a field
    "2026 -01-05": _JAN_5,
    "2026- 01-05": _JAN_5,
    "2026-01- 05": _JAN_5,
    "2026 - 01 - 05": _JAN_5,
    # the calendar, not just the shape
    "2024-02-29": date(2024, 2, 29),
    "1900-01-01": date(1900, 1, 1),
    "1899-12-31": date(1899, 12, 31),
    "0001-01-01": date(1, 1, 1),
    "9999-12-31": date(9999, 12, 31),
    "+2026-01-05": _JAN_5,
    "26-01-05": date(26, 1, 5),
}

#: Text the removed cast turned into null. Every one of these is a date a person
#: can read, or looks like one - which is why each is listed: a parser that
#: starts accepting "05/01/2026" has to choose between 5 January and 1 May.
_NULLED: tuple[str, ...] = (
    "",
    " ",
    "05/01/2026",
    "2026/01/05",
    "2026.01.05",
    "20260105",
    "2026 01 05",
    "2026-01-05T00:00:00",
    "2026-01-05 00:00:00",
    "2026-01-05 12:30",
    "2026-01-05Z",
    "2026-01-05+00:00",
    "2026-01-05abc",
    "2026-01-05 x",
    "2026-01-0 5",
    "2026-0 1-05",
    "20 26-01-05",
    "2026--01-05",
    "2026-13-01",
    "2026-02-30",
    "2023-02-29",
    "2026-00-10",
    "2026-10-00",
    "2026-010-05",
    "2026-01-005",
    "02026-01-05",
    "10000-01-01",
    "2026-W01-1",
    "2026-001",
    "2026-01",
    "2026",
    "Jan 5 2026",
    "5 Jan 2026",
    "45000",
    "0",
    "abc",
    "NaN",
    "null",
    "None",
)


def _cast(values: list[str | None], *, strict: bool) -> list[date | None]:
    frame = pl.DataFrame({"d": values}, schema={"d": pl.String})
    return frame.select(cast_to_declared("d", pl.String, pl.Date, strict=strict))["d"].to_list()


# ---------------------------------------------------------------------------
# Date text
# ---------------------------------------------------------------------------


class TestDateText:
    """A String column into a declared Date reads what the removed cast read."""

    @pytest.mark.parametrize(("text", "expected"), list(_READ.items()))
    def test_reads_every_form_the_cast_read(self, text: str, expected: date) -> None:
        assert _cast([text], strict=False) == [expected]

    @pytest.mark.parametrize("text", _NULLED)
    def test_nulls_every_form_the_cast_nulled(self, text: str) -> None:
        assert _cast([text], strict=False) == [None]

    def test_null_stays_null(self) -> None:
        assert _cast([None, "2026-01-05", None], strict=False) == [None, _JAN_5, None]

    def test_an_all_null_text_column_is_a_null_date_column(self) -> None:
        """An all-empty CSV date column is read as String; it must load, not fail."""
        out = pl.DataFrame({"d": [None, None]}, schema={"d": pl.String}).select(
            cast_to_declared("d", pl.String, pl.Date)
        )

        assert out.schema == {"d": pl.Date}
        assert out["d"].to_list() == [None, None]

    def test_a_mixed_column_keeps_what_reads_and_nulls_the_rest(self) -> None:
        assert _cast(["2026-01-05", "05/01/2026", " 2026-1-5 "], strict=False) == [
            _JAN_5,
            None,
            _JAN_5,
        ]

    def test_strict_raises_on_text_it_cannot_read(self) -> None:
        with pytest.raises(pl.exceptions.InvalidOperationError):
            _cast(["2026-01-05", "05/01/2026"], strict=True)

    def test_strict_reads_clean_text(self) -> None:
        assert _cast(["2026-01-05", None], strict=True) == [_JAN_5, None]

    def test_lenient_is_the_default(self) -> None:
        out = pl.DataFrame({"d": ["nope"]}).select(cast_to_declared("d", pl.String, pl.Date))

        assert out["d"].to_list() == [None]

    def test_works_in_a_lazy_plan(self) -> None:
        """The loader seal applies it inside a LazyFrame, before any collect."""
        lf = pl.LazyFrame({"d": ["2026-01-05", "x"]}).with_columns(
            cast_to_declared("d", pl.String, pl.Date)
        )

        assert lf.collect_schema() == {"d": pl.Date}
        assert lf.collect()["d"].to_list() == [_JAN_5, None]

    def test_the_format_is_the_documented_one(self) -> None:
        """A space in a chrono format matches any run of whitespace, including none."""
        assert DATE_TEXT_FORMAT == "%Y -%m -%d "


# ---------------------------------------------------------------------------
# Everything else is a plain cast
# ---------------------------------------------------------------------------


class TestOtherDtypes:
    """Only date text is special; every other conversion is ``Expr.cast``."""

    def test_text_into_a_number_nulls_what_does_not_parse(self) -> None:
        out = pl.DataFrame({"x": ["1.5", "1,000.00", None]}).select(
            cast_to_declared("x", pl.String, pl.Float64)
        )

        assert out["x"].to_list() == [1.5, None, None]

    def test_integer_into_a_float_is_exact(self) -> None:
        out = pl.DataFrame({"x": [1, 2]}).select(cast_to_declared("x", pl.Int64, pl.Float64))

        assert out.schema == {"x": pl.Float64}
        assert out["x"].to_list() == [1.0, 2.0]

    def test_datetime_into_a_date_drops_the_time(self) -> None:
        out = pl.DataFrame({"d": ["2026-01-05T23:59:00"]}).select(pl.col("d").str.to_datetime())

        out = out.select(cast_to_declared("d", out.schema["d"], pl.Date))

        assert out["d"].to_list() == [_JAN_5]

    def test_a_date_column_is_left_as_it_is(self) -> None:
        out = pl.DataFrame({"d": [_JAN_5, None]}).select(cast_to_declared("d", pl.Date, pl.Date))

        assert out["d"].to_list() == [_JAN_5, None]

    def test_an_untyped_null_column_takes_the_declared_dtype(self) -> None:
        out = pl.DataFrame({"d": [None, None]}).select(cast_to_declared("d", pl.Null, pl.Date))

        assert out.schema == {"d": pl.Date}

    def test_the_column_keeps_its_name(self) -> None:
        for supplied, declared in ((pl.String, pl.Date), (pl.String, pl.Float64)):
            out = pl.DataFrame({"col": ["1"]}).select(cast_to_declared("col", supplied, declared))

            assert out.columns == ["col"]


# ---------------------------------------------------------------------------
# Scope - what the function is NOT asked to read
# ---------------------------------------------------------------------------


def test_date_is_the_only_temporal_dtype_an_input_table_declares() -> None:
    """Polars 2 refuses text into Datetime / Time too, and nothing here parses them.

    ``cast_to_declared`` reads date text because every temporal input column is
    a ``Date``. Declare a Datetime, Time or Duration input column and a feed
    that supplies it as text fails the whole load on Polars 2 - add its parser
    to ``cast_to_declared`` (and its forms to this file) in the same change.
    """
    # Arrange
    temporal = {
        f"{table}.{column}": spec.dtype
        for table, schema in TABLE_SCHEMAS.items()
        for column, spec in schema.items()
        if spec.dtype.is_temporal()
    }

    # Act
    not_date = {name: dtype for name, dtype in temporal.items() if dtype != pl.Date}

    # Assert - and prove the scan found the date columns it is reasoning about
    assert len(temporal) >= 10, f"only {len(temporal)} temporal input columns found"
    assert not not_date, f"temporal input columns that are not Date: {not_date}"
