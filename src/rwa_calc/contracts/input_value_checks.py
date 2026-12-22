"""
Input values that are not applied, and empty values the run fills in itself.

Pipeline position:
    Input gate: ``contracts/validation.py::validate_bundle_values`` runs the plan built
    here, one per table, inside its single ``pl.collect_all``.

Key responsibilities:
- DQ025 (WARNING): a value supplied in a column this version accepts but does not apply
  (``data/schemas.py::NOT_APPLIED_COLUMNS``), or a property fact stated on a collateral
  row that is not real estate (``PROPERTY_ROW_COLUMNS``). An election that is silently
  not honoured reads as one that was.
- DQ027 (ERROR or WARNING): an empty value the run replaces with a reading of its own
  (``UNSTATED_INPUTS``). A null is never a domain violation, so before this each of them
  moved capital with no finding: a contingent with no amount added nothing, a trade with
  no maturity date had no exposure value.

Both report once per (table, column), with a count and up to five row references.

References:
- docs/data-model/data-validation.md (DQ025, DQ027)
- docs/development/escape-log.md (2026-12-22, empty values read as facts)
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from functools import partial

import polars as pl

from rwa_calc.contracts.errors import (
    CalculationError,
    input_not_applied_error,
    input_not_stated_error,
)
from rwa_calc.data.column_spec import UnstatedInput
from rwa_calc.data.schemas import (
    NOT_APPLIED_COLUMNS,
    PROPERTY_ROW_COLUMNS,
    REAL_ESTATE_COLLATERAL_TYPES,
    TABLE_KEY_COLUMNS,
    TABLE_SCHEMAS,
    UNSTATED_INPUTS,
)

#: How many affected rows a finding names.
_SAMPLE_SIZE = 5

_PROPERTY_FACT = "it is read from real-estate collateral only"

#: ``(count, references) -> the finding``.
type _Report = Callable[..., CalculationError]


@dataclass(frozen=True)
class InputValueCheck:
    """One table's checks: a one-row plan and the reader of its result."""

    plan: pl.LazyFrame
    reports: tuple[_Report, ...]

    def decode(self, found: pl.DataFrame) -> list[CalculationError]:
        """One error per check that found a row."""
        row = found.row(0, named=True)
        return [
            report(count=row[f"count_{i}"], references=row[f"rows_{i}"])
            for i, report in enumerate(self.reports)
            if row[f"count_{i}"]
        ]


def input_value_check(
    lf: pl.LazyFrame, table: str, columns: Collection[str], *, supplied: Collection[str]
) -> InputValueCheck | None:
    """The DQ025 and DQ027 checks of one input table, or None when it has none.

    Args:
        lf: The table.
        table: Its ``TABLE_SCHEMAS`` name.
        columns: The columns ``lf`` carries.
        supplied: The names of the input tables the firm supplied. A rule that only
            matters beside another table is skipped without it.
    """
    checks = [*_not_applied(table, columns), *_not_stated(table, columns, supplied)]
    if not checks:
        return None
    key = TABLE_KEY_COLUMNS.get(table)
    named = key is not None and key in columns
    reference = pl.col(key).cast(pl.String) if named else pl.lit(None, dtype=pl.String)
    plan = lf.select(
        expression
        for i, (affected, _) in enumerate(checks)
        for expression in (
            affected.sum().alias(f"count_{i}"),
            reference.filter(affected).drop_nulls().head(_SAMPLE_SIZE).implode().alias(f"rows_{i}"),
        )
    )
    return InputValueCheck(plan=plan, reports=tuple(report for _, report in checks))


def _not_applied(table: str, columns: Collection[str]) -> list[tuple[pl.Expr, _Report]]:
    """DQ025: a value other than the default in a column that is not applied."""
    checks: list[tuple[pl.Expr, _Report]] = [
        (_supplied(table, column), _not_applied_report(table, column, what_happens))
        for column, what_happens in NOT_APPLIED_COLUMNS.get(table, {}).items()
        if column in columns
    ]
    if table == "collateral" and "collateral_type" in columns:
        on_property = _lowered("collateral_type").is_in(REAL_ESTATE_COLLATERAL_TYPES)
        checks += [
            (
                _supplied(table, column) & on_property.fill_null(value=False).not_(),
                _not_applied_report(table, column, _PROPERTY_FACT),
            )
            for column in PROPERTY_ROW_COLUMNS
            if column in columns
        ]
    return checks


def _not_stated(
    table: str, columns: Collection[str], supplied: Collection[str]
) -> list[tuple[pl.Expr, _Report]]:
    """DQ027: an empty value the run replaces with a reading of its own."""
    return [
        (
            _unstated(rule, columns),
            partial(
                input_not_stated_error,
                table=table,
                column=rule.column,
                treatment=rule.treatment,
                understates=rule.understates,
            ),
        )
        for rule in UNSTATED_INPUTS.get(table, ())
        if rule.column in columns
        and (rule.only_with_table is None or rule.only_with_table in supplied)
        and (rule.only_where is None or rule.only_where[0] in columns)
    ]


def _not_applied_report(table: str, column: str, what_happens: str) -> _Report:
    return partial(input_not_applied_error, table=table, column=column, what_happens=what_happens)


def _supplied(table: str, column: str) -> pl.Expr:
    """True where ``column`` holds something other than null or its declared default."""
    default = TABLE_SCHEMAS[table][column].default
    stated = pl.col(column).is_not_null()
    return stated if default is None else stated & pl.col(column).ne_missing(pl.lit(default))


def _unstated(rule: UnstatedInput, columns: Collection[str]) -> pl.Expr:
    """True where the rule's fact applies to the row and nothing on the row states it."""
    affected = pl.all_horizontal(
        pl.col(name).is_null() for name in (rule.column, *rule.unless) if name in columns
    )
    if rule.only_where is not None:
        column, values = rule.only_where
        affected &= _lowered(column).is_in(sorted(values)).fill_null(value=False)
    return affected


def _lowered(column: str) -> pl.Expr:
    return pl.col(column).str.strip_chars().str.to_lowercase()
