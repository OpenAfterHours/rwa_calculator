"""
Contract: a template cell reads a column the calculation produces.

The COREP and Pillar 3 generators read one frame, the results sealed by
``AGGREGATOR_EXIT_EDGE``, and tolerate a column that is not on it: the cell is empty, or
takes another reading. That tolerance keeps the generators usable on a partial frame, and
it hid cells bound to names nothing seals. C 09.01 columns 0050 and 0055 were empty on
every run because they read ``gcra_provision_amount`` and ``scra_provision_amount``, and
OF 08.01 row 0190 reported every corporate as unrated because it read ``sa_cqs``. The
tests of those cells passed: they built the frame by hand and put the column on it.

So every column name in the reporting layer is either sealed, made by the reporting layer
itself, or listed below with the sealed column that is read when it is absent. The list is
two-way: an entry that is no longer needed fails too.

References:
- docs/development/escape-log.md (2026-12-22, template cells that read an unsealed column)
- src/rwa_calc/contracts/edges.py::AGGREGATOR_EXIT_EDGE
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Iterator
from pathlib import Path

import pytest

from rwa_calc.contracts.edges import AGGREGATOR_EXIT_EDGE

REPORTING = Path(__file__).resolve().parents[2] / "src" / "rwa_calc" / "reporting"

#: Columns only a hand-built frame carries, and the sealed columns a real run reads
#: instead. A cell must never depend on the first alone.
_ONLY_ON_A_HAND_BUILT_FRAME: dict[str, tuple[str, ...]] = {
    "bs_type": ("exposure_type",),
    "default_status": ("is_defaulted",),
    "gcra_provision_amount": ("reporting_general_provision", "provision_deducted"),
    "is_income_producing": ("has_income_cover",),
    "materially_dependent_on_property": ("has_income_cover",),
    "provision_held": ("reporting_specific_provision", "reporting_general_provision"),
    "scra_provision_amount": ("reporting_specific_provision", "provision_deducted"),
    "sme_supporting_factor_eligible": ("is_sme",),
}

#: Columns no run produces, and what the template does without them.
_NOT_PRODUCED: dict[str, str] = {
    "ecai_pd_mapping": "CR9.1 is not produced: no input maps PD grades to ECAI ratings",
    "historical_annual_default_rate": "C 08.05 col 0050 repeats col 0040, and the run says so",
    "own_funds_deduction_amount": "C 07.00 col 0020 is empty: no input states the amount",
    "prior_year_obligor_count": "C 08.05 col 0020 counts today's obligors, and the run says so",
    "sa_cqs": "C 07.00 cols 0230/0235 use the assessments c07_ecai resolves",
}

#: Modules that read another frame than the sealed results: the CCR trade and netting-set
#: detail, whose columns are those of its own tables.
_READS_ANOTHER_FRAME = frozenset({"ccr_detail.py", "ccr_inputs.py", "ccr_returns.py"})

#: ``pl.col("^cva_.*$")`` is a pattern, not a name.
_NAME = re.compile(r"[a-z][a-z0-9_]*")

_BINDINGS = frozenset({"Sum", "Mean", "WeightedAvg", "Ratio", "Count", "SafeSum", "FirstNonNull"})


#: The one module that may ask after ``sa_cqs``: it resolves the assessments itself.
_SA_CQS_READERS = {"c07.py"}


def test_only_the_sa_template_reads_the_assessment_it_resolves() -> None:
    """OF 08.01 row 0190 read ``sa_cqs`` too, where nothing resolves it."""
    readers = {
        path.name for path in REPORTING.rglob("*.py") if "sa_cqs" in _reporting_columns([path])[0]
    }

    assert readers == _SA_CQS_READERS


def test_every_column_a_template_reads_is_sealed_or_explained() -> None:
    """A name nothing seals leaves its cell empty, or wrong, on every real run."""
    read, made = _reporting_columns()

    unsealed = read - made - set(AGGREGATOR_EXIT_EDGE.columns)

    assert unsealed == set(_ONLY_ON_A_HAND_BUILT_FRAME) | set(_NOT_PRODUCED)


@pytest.mark.parametrize(("column", "sealed"), sorted(_ONLY_ON_A_HAND_BUILT_FRAME.items()))
def test_the_column_read_instead_is_sealed(column: str, sealed: tuple[str, ...]) -> None:
    """The list cannot excuse a column by naming another that is absent too."""
    assert set(sealed) <= set(AGGREGATOR_EXIT_EDGE.columns), column


def _reporting_columns(paths: Iterable[Path] | None = None) -> tuple[set[str], set[str]]:
    """Column names the reporting layer reads from a frame, and those it creates."""
    read: set[str] = set()
    made: set[str] = set()
    for path in REPORTING.rglob("*.py") if paths is None else paths:
        if path.name in _READS_ANOTHER_FRAME:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        constants = _module_constants(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                _record_call(node, constants, read, made)
            elif isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.In, ast.NotIn)):
                if isinstance(node.comparators[0], ast.Name) and _is_column_set(
                    node.comparators[0].id
                ):
                    read |= set(_strings(node.left, constants))
            elif isinstance(node, ast.Dict):
                made |= {name for key in node.keys if key for name in _strings(key, constants)}
    return {name for name in read if _NAME.fullmatch(name)}, made


def _record_call(
    node: ast.Call, constants: dict[str, ast.expr], read: set[str], made: set[str]
) -> None:
    called = node.func.attr if isinstance(node.func, ast.Attribute) else None
    called = node.func.id if isinstance(node.func, ast.Name) else called
    if called == "col" or called in _BINDINGS:
        columns = [*node.args, *(k.value for k in node.keywords if k.arg != "scale")]
        read |= {name for argument in columns for name in _strings(argument, constants)}
    elif called == "alias":
        made |= {name for argument in node.args for name in _strings(argument, constants)}
    elif called == "with_own_rwea_as":  # (frame, columns, name of the new column, sources)
        made |= set(_strings(node.args[2], constants))
    elif called in ("with_columns", "select", "agg"):
        made |= {keyword.arg for keyword in node.keywords if keyword.arg}


def _is_column_set(name: str) -> bool:
    return name in ("cols", "present", "columns") or name.endswith(("_cols", "_columns"))


def _module_constants(tree: ast.Module) -> dict[str, ast.expr]:
    """Module-level names and the expression each is bound to."""
    return {
        target.id: node.value
        for node in tree.body
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name)
    }


def _strings(node: ast.expr, constants: dict[str, ast.expr]) -> Iterator[str]:
    """The string, or strings of a tuple or list, that ``node`` stands for."""
    if isinstance(node, ast.Name) and node.id in constants:
        node = constants[node.id]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, (ast.Tuple, ast.List)):
        for element in node.elts:
            yield from _strings(element, constants)
