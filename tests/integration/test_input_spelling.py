"""
A coded value means the same thing however its letters are cased or padded.

The input gate tests the constrained columns whatever their case, while about half of
the engine's readers compare exactly. "Subordinated" passed the gate and lost its 150%
weight; "EQUIPMENT" passed and took a currency haircut "equipment" did not; "gb" read as
a foreign country (P1.500). The pipeline now respells every coded value once, at entry,
and these tests visit every permitted value of every constrained column.

References:
- PS1/26 Art. 133(5): subordinated debt; Art. 114(4): domestic-currency sovereigns
- src/rwa_calc/contracts/input_spelling.py
"""

from __future__ import annotations

from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.edges import sealed_edge_of
from rwa_calc.contracts.input_spelling import normalise_input_spelling
from rwa_calc.contracts.validation import bundle_frames, validate_bundle_values
from rwa_calc.data.schemas import COLUMN_VALUE_CONSTRAINTS, ISO_CODE_COLUMNS, TABLE_SCHEMAS
from tests.fixtures.one_table import bundle_with_table, input_frame
from tests.fixtures.small_book import collateral, counterparty, external_rating, loan, run_book

_CODED = [(table, column) for table, cs in COLUMN_VALUE_CONSTRAINTS.items() for column in cs]
_ISO = [(table, column) for table, columns in ISO_CODE_COLUMNS.items() for column in columns]


def _respelled(table: str, column: str, values: list[str]) -> list[str]:
    rows = input_frame(table, [{column: value} for value in values])
    bundle = normalise_input_spelling(bundle_with_table(table, rows))
    frame = bundle_frames(bundle)[table]
    assert frame is not None
    return frame.collect()[column].to_list()


@pytest.mark.parametrize(("table", "column"), _CODED, ids=[".".join(k) for k in _CODED])
def test_every_permitted_value_is_read_in_any_case(table: str, column: str) -> None:
    """Upper case, title case and padding all come back as a permitted spelling."""
    permitted = sorted(COLUMN_VALUE_CONSTRAINTS[table][column])

    for respell in (str.upper, str.title, lambda value: f"  {value.lower()} "):
        read = _respelled(table, column, [respell(value) for value in permitted])

        assert set(read) <= set(permitted)
        assert [value.lower() for value in read] == [value.lower() for value in permitted]


@pytest.mark.parametrize(("table", "column"), _CODED, ids=[".".join(k) for k in _CODED])
def test_a_permitted_value_is_left_as_supplied(table: str, column: str) -> None:
    """Including where two spellings are permitted ("FR" and "fr")."""
    permitted = sorted(COLUMN_VALUE_CONSTRAINTS[table][column])

    assert _respelled(table, column, permitted) == permitted


@pytest.mark.parametrize(("table", "column"), _ISO, ids=[".".join(k) for k in _ISO])
def test_a_currency_or_country_code_is_read_in_upper_case(table: str, column: str) -> None:
    assert _respelled(table, column, ["gb", " Gbp ", "USD"]) == ["GB", "GBP", "USD"]


def test_every_currency_and_country_column_is_listed() -> None:
    """A code column added to a schema is respelled too. A list of codes is not one code."""
    coded = {
        (table, column)
        for table, schema in TABLE_SCHEMAS.items()
        for column, spec in schema.items()
        if spec.dtype == pl.String and ("currency" in column or "country_code" in column)
    }

    assert coded - set(_ISO) == {("model_permissions", "country_codes")}


def test_an_unknown_value_is_reported_as_supplied() -> None:
    rows = input_frame("loans", [{"loan_reference": "L1", "seniority": "Mezzanine"}])

    bundle = normalise_input_spelling(bundle_with_table("loans", rows))

    findings = [e for e in validate_bundle_values(bundle) if e.code == "DQ006"]
    assert [e.actual_value for e in findings] == ["Mezzanine"]


def test_a_respelled_table_keeps_its_seal_and_a_clean_bundle_is_untouched() -> None:
    clean = bundle_with_table("loans", input_frame("loans", [{"seniority": "senior"}]))
    padded = bundle_with_table("loans", input_frame("loans", [{"seniority": "Senior"}]))

    assert normalise_input_spelling(clean) is clean
    assert sealed_edge_of(normalise_input_spelling(padded).loans) == "raw_loans"


def _rwa(regime: Any, seniority: str) -> float:
    book = run_book(
        regime,
        irb=False,
        counterparties=[counterparty("C1", "institution", country_code="GB")],
        loans=[loan("L1", "C1", 1_000_000.0, seniority=seniority)],
        ratings=[external_rating("C1", cqs=1)],
    )
    return book.rwa


@pytest.mark.parametrize("spelling", ["Subordinated", "SUBORDINATED", " subordinated "])
@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_subordinated_debt_is_subordinated_in_any_case(regime: str, spelling: str) -> None:
    assert _rwa(regime, spelling) == pytest.approx(_rwa(regime, "subordinated"))


def test_basel_3_1_subordinated_debt_is_weighted_at_150_percent() -> None:
    """PS1/26 Art. 133(5): 1,000,000 x 150%, against 20% for the senior claim."""
    assert _rwa("B31", "Subordinated") == pytest.approx(1_500_000.0)
    assert _rwa("B31", "senior") == pytest.approx(200_000.0)


@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_a_lower_case_country_code_is_the_same_country(regime: Any) -> None:
    """Art. 114(4): an unrated UK government loan in sterling carries 0%."""
    books = [
        run_book(
            regime,
            irb=False,
            counterparties=[counterparty("G1", "sovereign", country_code=code)],
            loans=[loan("L1", "G1", 1_000_000.0)],
        )
        for code in ("GB", "gb")
    ]

    assert [book.rwa for book in books] == [0.0, 0.0]


def test_the_currency_haircut_does_not_depend_on_letter_case() -> None:
    """CRR Art. 224 gives equipment no currency haircut, however it is spelt."""
    books = [
        run_book(
            "CRR",
            counterparties=[counterparty("C1")],
            loans=[loan("L1", "C1", 1_000_000.0)],
            ratings=[],
            collateral=[collateral("L1", spelling, 500_000.0)],
        )
        for spelling in ("other_physical", "OTHER_PHYSICAL")
    ]

    assert books[0].rwa == pytest.approx(books[1].rwa)
