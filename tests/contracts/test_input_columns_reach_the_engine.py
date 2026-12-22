"""
Contract: every column the input schemas declare can reach a result.

``data/schemas.py`` tells a firm what to supply. A column that is accepted,
validated and documented but that no stage reads is worse than one that does not
exist: the firm believes a fact has been taken into account. The 2026-12-21
pipeline review found six such defects, all with one cause. The hierarchy stage
builds the unified exposure frame from an explicit list of columns, an edge
strips anything undeclared, and the engine read the column behind
``if "x" in cols``, so a column missing from the list was silently "not
supplied" for every firm.

Three controls, each two-way (a listed exception that stops being true fails, so
the lists can only shrink or be argued for):

1. **Carry.** Every column of the three lending tables, set to a value other than
   its default, changes the unified exposure frame.
2. **Reader.** Every column of every input table is named somewhere in the engine,
   the rulepack or the reporting layer, or is listed in ``data/schemas.py`` as a
   label (``INFORMATIONAL_COLUMNS``) or as accepted but not applied
   (``NOT_APPLIED_COLUMNS``, which warns the firm that supplies it).
3. **Guard.** Every ``"x" in cols`` presence guard in the engine names a column
   that some stage produces or some edge declares, or that belongs to the raw
   table the reader holds.

They say a column *arrives*. Whether the engine then prices it correctly is for
``tests/integration/test_same_facts_same_capital.py`` and the per-rule tests.

References:
- docs/development/escape-log.md (2026-12-22, input columns that stop short)
- src/rwa_calc/engine/hierarchy/unify.py
"""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from tests.fixtures.raw_bundle import make_raw_bundle
from tests.fixtures.small_book import contingent, counterparty, facility, loan

from rwa_calc.contracts import edges
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.edges import EdgeContract
from rwa_calc.data.schemas import (
    COLUMN_VALUE_CONSTRAINTS,
    INFORMATIONAL_COLUMNS,
    NOT_APPLIED_COLUMNS,
    PROPERTY_CHARGE_AMOUNTS,
    TABLE_SCHEMAS,
)
from rwa_calc.engine.hierarchy import HierarchyResolver

SRC = Path(__file__).resolve().parents[2] / "src" / "rwa_calc"

# ---------------------------------------------------------------------------
# Control 1: the lending tables
# ---------------------------------------------------------------------------

#: The unified row each lending table produces from the one input row below.
_UNIFIED_REFERENCE = {"loans": "X1", "contingents": "X1", "facilities": "X1_UNDRAWN"}

#: Columns the hierarchy stage uses up, or that do not apply to the row, with why.
#: Everything else a firm states about an exposure must be on its unified row.
_NOT_ON_THE_ROW: dict[str, dict[str, str]] = {
    "loans": {
        "qualification_assessment_date": "voids is_qualifying_re when it is in the future",
        "qualification_evidence_reference": "a pointer to the firm's own file; informational",
        "intragroup_entity_reference": "read by the scope resolver, before the hierarchy stage",
    },
    "contingents": {
        "intragroup_entity_reference": "read by the scope resolver, before the hierarchy stage",
    },
    "facilities": {
        "intragroup_entity_reference": "read by the scope resolver, before the hierarchy stage",
    },
}

_SENTINELS: dict[Any, Any] = {
    pl.String: "zz",
    pl.Float64: 0.3711,
    pl.Date: date(2026, 2, 3),
    pl.Int8: 3,
    pl.Int32: 3,
    pl.Int64: 3,
}


def _lending_row(table: str) -> dict[str, Any]:
    build = {"loans": loan, "contingents": contingent, "facilities": facility}[table]
    return build("X1", "C1", 1_000_000.0)


def _unified_row(table: str, row: dict[str, Any]) -> dict[str, Any]:
    """The unified exposure row the hierarchy stage builds from one input row."""
    schema = {name: spec.dtype for name, spec in TABLE_SCHEMAS[table].items()}
    obligor = TABLE_SCHEMAS["counterparties"]
    bundle = make_raw_bundle(
        counterparties=pl.LazyFrame(
            [counterparty("C1")], schema={name: spec.dtype for name, spec in obligor.items()}
        ),
        **{table: pl.LazyFrame([row], schema=schema)},
    )
    config = CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30))
    unified = HierarchyResolver().resolve(bundle, config).exposures.collect()
    return unified.row(
        by_predicate=pl.col("exposure_reference") == _UNIFIED_REFERENCE[table], named=True
    )


def _other_than_default(table: str, column: str) -> Any:
    """A valid value for the column that its default is not."""
    spec = TABLE_SCHEMAS[table][column]
    if spec.dtype == pl.Boolean:
        return spec.default is not True
    allowed = COLUMN_VALUE_CONSTRAINTS.get(table, {}).get(column)
    if allowed:
        return sorted(value for value in allowed if value != spec.default)[0]
    return _SENTINELS[spec.dtype]


@pytest.mark.parametrize("table", sorted(_UNIFIED_REFERENCE))
def test_every_lending_column_changes_the_unified_row(table: str) -> None:
    """A fact stated about an exposure is on the row every later stage reads."""
    base = _lending_row(table)
    before = _unified_row(table, base)
    optional = [column for column in TABLE_SCHEMAS[table] if column not in base]

    lost = {
        column
        for column in optional
        if _unified_row(table, {**base, column: _other_than_default(table, column)}) == before
    }

    assert lost == set(_NOT_ON_THE_ROW[table])


# ---------------------------------------------------------------------------
# Control 2: every table
# ---------------------------------------------------------------------------


def _docstring_ids(tree: ast.Module) -> set[int]:
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }


def _names_in(path: Path) -> set[str]:
    """Every string literal and keyword name in a module, docstrings apart."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = _docstring_ids(tree)
    names = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    }
    return names | {
        node.arg for node in ast.walk(tree) if isinstance(node, ast.keyword) and node.arg
    }


def test_every_input_column_has_a_reader_or_says_it_has_none() -> None:
    """No declared input is accepted, validated and then silently never looked at."""
    readers = [path for name in ("engine", "rulebook") for path in (SRC / name).rglob("*.py")]
    readers += (SRC / "reporting").rglob("*.py")
    # The scoping and reporting-intake contracts compute with their tables themselves.
    readers += (SRC / "contracts").glob("reporting_*.py")
    named = {name for path in readers for name in _names_in(path)}
    named |= set(PROPERTY_CHARGE_AMOUNTS)

    unread = {
        (table, column)
        for table, schema in TABLE_SCHEMAS.items()
        for column in schema
        # The counterparty attributes travel under a ``cp_`` prefix.
        if column not in named and f"cp_{column}" not in named
    }

    listed = {
        (table, column)
        for exceptions in (INFORMATIONAL_COLUMNS, NOT_APPLIED_COLUMNS)
        for table, columns in exceptions.items()
        for column in columns
    }
    assert unread == listed


# ---------------------------------------------------------------------------
# Control 3: presence guards
# ---------------------------------------------------------------------------

#: Guards whose reader holds the raw input table itself, so no edge declares the
#: column: ``{column: table}``. Anything on an exposure frame needs an edge.
_READ_FROM_ITS_OWN_TABLE: dict[str, str] = {
    "business_age_years": "equity_exposures",
    "is_exchange_traded": "equity_exposures",
    "is_explicitly_hedged": "equity_exposures",
    "issuer_reference": "equity_exposures",
    "position_value": "equity_exposures",
    "held_by_counterparty_reference": "collateral",
    "is_airb_model_collateral": "collateral",
    "is_lease_collateral_attested": "collateral",
    "is_main_index": "collateral",
    "is_own_issued_cln": "collateral",
    "look_through_election": "guarantees",
    "is_legacy_cva_exempt": "ccr.trades",
}

#: Guards already known to be dead, by the plan item that will settle them.
_KNOWN_DEAD_GUARDS: dict[str, str] = {
    "rental_to_interest_ratio": "P1.528",
}


def _declared_on_an_edge() -> set[str]:
    contracts = [value for value in vars(edges).values() if isinstance(value, EdgeContract)]
    return {column for contract in contracts for column in contract.columns}


def _produced_and_guarded() -> tuple[set[str], set[str]]:
    """Column names the engine creates, and those it asks after with ``"x" in``."""
    produced: set[str] = set()
    guarded: set[str] = set()
    for path in (SRC / "engine").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        constants = _module_strings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                method = node.func.attr
                if method == "alias" and node.args and isinstance(node.args[0], ast.Constant):
                    produced.add(str(node.args[0].value))
                elif method in ("with_columns", "select", "agg"):
                    produced |= {keyword.arg for keyword in node.keywords if keyword.arg}
            elif isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.In, ast.NotIn)):
                asked = _string(node.left, constants)
                if asked is not None:
                    guarded.add(asked)
    return produced, guarded


def _module_strings(tree: ast.Module) -> dict[str, str]:
    """Module-level names bound to a string: a guard may ask after ``_ISSUER``."""
    return {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name)
    }


def _string(node: ast.expr, constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return constants.get(node.id) if isinstance(node, ast.Name) else None


def test_a_presence_guard_names_a_column_that_can_be_present() -> None:
    """``if "x" in cols`` is not a permanent "no" for a column a firm supplies."""
    declared_inputs = {column for schema in TABLE_SCHEMAS.values() for column in schema}
    produced, guarded = _produced_and_guarded()

    never_present = (guarded & declared_inputs) - produced - _declared_on_an_edge()

    assert never_present == set(_READ_FROM_ITS_OWN_TABLE) | set(_KNOWN_DEAD_GUARDS)


@pytest.mark.parametrize(("column", "table"), sorted(_READ_FROM_ITS_OWN_TABLE.items()))
def test_a_guard_exception_names_the_table_that_declares_the_column(
    column: str, table: str
) -> None:
    """The exception list cannot excuse a column its table does not have."""
    assert column in TABLE_SCHEMAS[table]
