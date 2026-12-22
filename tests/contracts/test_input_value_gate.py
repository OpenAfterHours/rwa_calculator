"""
Contract: the input gate names every value it does not use and every one it makes up.

A null is never a domain violation, so before 2026-12-22 a contingent with no amount, a
trade with no maturity date or an internal rating with no PD changed the capital result
and left no finding. ``data/schemas.py`` now lists each empty value the run fills in with
a reading of its own (``UNSTATED_INPUTS``, DQ027) and each column it accepts but does not
apply (``NOT_APPLIED_COLUMNS``, DQ025). These tests visit both lists entry by entry, so a
declaration that names a missing column or that no check reads fails here.

The third list is ``TABLE_UNIQUE_KEYS`` (DQ004): a slotting row, an equity holding or a
trade supplied twice used to double its RWA in silence.

References:
- src/rwa_calc/contracts/input_value_checks.py
- docs/development/escape-log.md (2026-12-22, empty values read as facts)
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest
from tests.fixtures.one_table import bundle_with_table, input_frame
from tests.fixtures.small_book import collateral, contingent, counterparty, loan, run_book

from rwa_calc.contracts.errors import CalculationError
from rwa_calc.contracts.input_value_checks import input_value_check
from rwa_calc.contracts.validation import validate_bundle_values
from rwa_calc.data.column_spec import UnstatedInput
from rwa_calc.data.schemas import (
    NOT_APPLIED_COLUMNS,
    PROPERTY_ROW_COLUMNS,
    TABLE_KEY_COLUMNS,
    TABLE_SCHEMAS,
    TABLE_UNIQUE_KEYS,
    UNSTATED_INPUTS,
)
from rwa_calc.domain.enums import ErrorSeverity

_SAMPLE_VALUES: dict[Any, Any] = {
    pl.Float64: 0.5,
    pl.Int8: 1,
    pl.Int32: 1,
    pl.Date: date(2030, 1, 1),
    pl.String: "X",
    pl.Boolean: True,
}

_UNSTATED = [(table, rule) for table, rules in UNSTATED_INPUTS.items() for rule in rules]
_UNSTATED_IDS = [f"{table}.{rule.column}" for table, rule in _UNSTATED]
_NOT_APPLIED = [(t, column) for t, columns in NOT_APPLIED_COLUMNS.items() for column in columns]


def _findings(table: str, *rows: dict[str, Any], beside: str | None = None) -> list[Any]:
    """The value findings on ``rows``, each keyed in the table's own key column."""
    key = TABLE_KEY_COLUMNS[table]
    frame = input_frame(table, [{key: f"R{i}", **row} for i, row in enumerate(rows, start=1)])
    book = {table: frame} | ({beside: input_frame(beside, [])} if beside else {})
    return _findings_in_book(table, book)


def _findings_in_book(table: str, book: dict[str, pl.DataFrame]) -> list[Any]:
    """The value findings on ``table`` in a book of several input tables."""
    check = input_value_check(
        table,
        {name: frame.lazy() for name, frame in book.items()},
        {name: frame.columns for name, frame in book.items()},
    )
    assert check is not None
    return check.decode(check.plan.collect())


def _not_stated(findings: list[CalculationError], column: str) -> list[CalculationError]:
    return [e for e in findings if e.code == "DQ027" and e.field_name == column]


def _value(table: str, column: str) -> Any:
    return _SAMPLE_VALUES[TABLE_SCHEMAS[table][column].dtype]


def _applies(rule: UnstatedInput) -> dict[str, Any]:
    """The part of a row that makes the rule's fact apply to it."""
    if rule.only_where is None:
        return {}
    column, values = rule.only_where
    return {column: sorted(values)[0]}


@pytest.mark.parametrize(("table", "rule"), _UNSTATED, ids=_UNSTATED_IDS)
def test_an_empty_value_the_run_fills_in_is_named(table: str, rule: UnstatedInput) -> None:
    """The finding carries the row, the column and what the run did instead."""
    found = _not_stated(_findings(table, _applies(rule), beside=rule.only_with_table), rule.column)

    assert len(found) == 1
    assert "1 row (R1)" in found[0].message
    assert rule.treatment in found[0].message
    expected = ErrorSeverity.ERROR if rule.understates else ErrorSeverity.WARNING
    assert found[0].severity == expected


@pytest.mark.parametrize(("table", "rule"), _UNSTATED, ids=_UNSTATED_IDS)
def test_a_value_stated_in_any_of_its_columns_is_not_named(table: str, rule: UnstatedInput) -> None:
    """The column itself, or any other that states the same fact, is enough."""
    for column in (rule.column, *rule.unless):
        row = {**_applies(rule), column: _value(table, column)}

        assert not _not_stated(_findings(table, row, beside=rule.only_with_table), rule.column)


@pytest.mark.parametrize(
    ("table", "rule"),
    [entry for entry in _UNSTATED if entry[1].only_where],
    ids=[name for name, (_, rule) in zip(_UNSTATED_IDS, _UNSTATED, strict=True) if rule.only_where],
)
def test_a_row_the_fact_does_not_apply_to_is_not_named(table: str, rule: UnstatedInput) -> None:
    """Cash needs no maturity, an external rating no PD."""
    assert rule.only_where is not None
    row = {rule.only_where[0]: "something else"}

    assert not _not_stated(_findings(table, row, beside=rule.only_with_table), rule.column)


@pytest.mark.parametrize(
    ("loan_estimates", "facility_estimates", "named"),
    [
        pytest.param([0.02], [0.02], False, id="every exposure states its loss estimate"),
        pytest.param([0.02, None], [], True, id="one loan needs the rating's PD"),
        pytest.param([0.02], [None], True, id="the facility needs the rating's PD"),
        pytest.param([], [], True, id="no exposure at all"),
    ],
)
def test_a_receivables_pool_needs_no_pd_on_its_rating(
    loan_estimates: list[float | None], facility_estimates: list[float | None], named: bool
) -> None:
    """Art. 160(2) and 160(6) read the pool's PD from its loss estimate, not its rating."""

    def exposures(key: str, estimates: list[float | None]) -> list[dict[str, Any]]:
        return [
            {key: f"E{i}", "counterparty_reference": "POOL", "el_estimate": estimate}
            for i, estimate in enumerate(estimates)
        ]

    book = {
        "ratings": input_frame(
            "ratings",
            [
                {
                    "rating_reference": "R1",
                    "counterparty_reference": "POOL",
                    "rating_type": "internal",
                }
            ],
        ),
        "model_permissions": input_frame("model_permissions", []),
        "loans": input_frame("loans", exposures("loan_reference", loan_estimates)),
        "facilities": input_frame(
            "facilities", exposures("facility_reference", facility_estimates)
        ),
    }

    assert bool(_not_stated(_findings_in_book("ratings", book), "pd")) is named


def test_a_slotted_borrower_needs_no_pd_on_its_rating() -> None:
    """Slotting reads a category; the rating row is there for its model alone."""
    ratings = [
        {
            "rating_reference": f"R{i}",
            "counterparty_reference": reference,
            "rating_type": "internal",
        }
        for i, reference in enumerate(("SLOTTED", "ORDINARY"), start=1)
    ]
    book = {
        "ratings": input_frame("ratings", ratings),
        "model_permissions": input_frame("model_permissions", []),
        "specialised_lending": input_frame(
            "specialised_lending", [{"counterparty_reference": "SLOTTED"}]
        ),
    }

    found = _not_stated(_findings_in_book("ratings", book), "pd")

    assert len(found) == 1
    assert "1 row (R2)" in found[0].message


@pytest.mark.parametrize(
    "table", sorted({table for table, rule in _UNSTATED if rule.only_with_table})
)
def test_an_irb_fact_is_not_asked_of_a_firm_without_irb(table: str) -> None:
    """Without a permissions table nothing is on IRB, so the PD and M are never read."""
    irb_only = {rule.column for rule in UNSTATED_INPUTS[table] if rule.only_with_table}

    found = {
        e.field_name
        for e in _findings(table, {"rating_type": "internal"} if table == "ratings" else {})
    }

    assert not found & irb_only


@pytest.mark.parametrize(("table", "column"), _NOT_APPLIED, ids=[".".join(k) for k in _NOT_APPLIED])
def test_a_value_that_is_not_applied_is_named(table: str, column: str) -> None:
    """The finding says what happens instead; the default and an empty cell are silent."""
    default = TABLE_SCHEMAS[table][column].default

    found = _findings(table, {column: _value(table, column)}, {column: default}, {column: None})

    named = [e for e in found if e.code == "DQ025"]
    assert [e.field_name for e in named] == [column]
    assert "1 row (R1)" in named[0].message
    assert NOT_APPLIED_COLUMNS[table][column] in named[0].message


@pytest.mark.parametrize("column", PROPERTY_ROW_COLUMNS)
def test_a_property_fact_is_named_unless_the_row_is_property(column: str) -> None:
    """A loan-to-value on a receivable does nothing (P1.536); on a property it is used."""
    value = _value("collateral", column)

    found = _findings(
        "collateral",
        {"collateral_type": "receivables", column: value},
        {"collateral_type": "real_estate", column: value},
        {"collateral_type": "RRE", column: value},
        {"collateral_type": None, column: value},
    )

    named = [e for e in found if e.code == "DQ025"]
    assert [e.field_name for e in named] == [column]
    assert "2 rows (R1, R4)" in named[0].message


def test_a_finding_counts_every_row_and_names_five() -> None:
    found = _not_stated(_findings("contingents", *[{} for _ in range(7)]), "nominal_amount")

    assert "7 rows (R1, R2, R3, R4, R5, ...)" in found[0].message


@pytest.mark.parametrize("table", sorted(TABLE_UNIQUE_KEYS))
def test_a_row_supplied_twice_is_named(table: str) -> None:
    """Every table whose rows are counted, joined or de-duplicated by key."""
    key = dict.fromkeys(TABLE_UNIQUE_KEYS[table], "R1")
    other = dict.fromkeys(TABLE_UNIQUE_KEYS[table], "R2")
    rows = input_frame(table, [key, key, other])

    errors = validate_bundle_values(bundle_with_table(table, rows))

    repeated = [e for e in errors if e.code == "DQ004"]
    assert len(repeated) == 1
    assert f"[{table}] 2 input rows share" in repeated[0].message
    assert repeated[0].severity == ErrorSeverity.ERROR


def test_two_holdings_of_one_fund_are_not_a_repeat() -> None:
    """The holdings key is the fund and the holding together."""
    rows = input_frame(
        "ciu_holdings",
        [
            {"fund_reference": "F1", "holding_reference": "H1"},
            {"fund_reference": "F1", "holding_reference": "H2"},
            {"fund_reference": "F2", "holding_reference": "H1"},
        ],
    )

    errors = validate_bundle_values(bundle_with_table("ciu_holdings", rows))

    assert "DQ004" not in {e.code for e in errors}


@pytest.mark.parametrize("regime", ["CRR", "B31"])
def test_the_findings_reach_the_result_of_a_run(regime: Any) -> None:
    """Both codes travel from the gate to the bundle the firm reads."""
    book = run_book(
        regime,
        irb=False,
        counterparties=[counterparty("C1")],
        loans=[loan("L1", "C1", 1_000_000.0)],
        contingents=[contingent("K1", "C1", None)],  # ty: ignore[invalid-argument-type]
        collateral=[collateral("L1", "receivables", 1_000.0, property_ltv=0.5)],
    )

    named = {(e.code, e.field_name) for e in book.bundle.errors}
    assert {("DQ027", "nominal_amount"), ("DQ025", "property_ltv")} <= named
