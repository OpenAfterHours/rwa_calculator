"""
The EBA's validation rules, written as a rule book the rule engine runs.

Pipeline position:
    eba.assertions (what each rule computes)  +  eba.workbook (which cells)
        +  the module's taxonomy pack (what each cell is)
        ->  build_rulebook  ->  ``boe/data/<module>-<release>.json``
        ->  rwa_filer.boe (the same engine that runs the Bank of England's rules)

The EBA does not publish its rules in the language ``rwa_filer.boe`` reads.
It publishes each rule twice: as an XBRL formula — exact about the arithmetic,
silent about table cells — and as a workbook row — table cells, loose about
the arithmetic. A rule here takes its expression from the formula's test and
its cell addresses from the workbook row, the two joined by the order of the
references, and is then held to the taxonomy: every cell the workbook names
must be a data point the formula's own filters admit.

Key responsibilities:
- Write one rule per assertion of the module, in the engine's syntax, the way
  the Bank of England's rule books write the rules they share with the EBA.
- Record, per rule, what the engine needs beyond the text: whether it runs on
  an empty return, the dimensions its formula closes and the ones each summed
  variable spans (``boe.formulas``), the templates that must be reported for
  it to run where those are not all it reads (its ``gate``, from the
  taxonomy's filing-indicator preconditions), and the condition a sum puts on
  its rows (``rows_where``).
- Leave a rule UNEVALUATED, with the reason, wherever the translation cannot
  be shown to be the rule: the formula uses something the engine has no
  counterpart for, the workbook and the formula disagree about the cells, or a
  cell is not in the module. An unevaluated rule is reported as such on every
  return the gateway would run it on; it is never reported as passed.
- Build one rule book per module. Two rules read the module's reporting level
  (individual or consolidated), so a rule book is not shared between modules.

References:
- EBA Reporting Framework 3.0 — validation rules workbook and the ``val``
  layer of the framework taxonomy
- Bank of England Banking Taxonomy v4.1.1 rule books — 510 of these rules in
  the engine's syntax, the model for every pattern written here
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from itertools import product
from typing import TYPE_CHECKING, Any, Final

from rwa_filer.boe.catalogue import (
    KEY_GATE,
    KEY_ROWS_WHERE,
    KEY_UNSUPPORTED,
    RULEBOOK_FORMAT,
    SEVERITY_ERROR,
    SEVERITY_WARNING,
)
from rwa_filer.boe.formulas import (
    DEFAULT_MEMBER,
    KEY_CLOSED,
    KEY_DIMENSIONS,
    KEY_FORMULAS,
    KEY_OPEN,
    KEY_SPANS,
    formula_reach,
)
from rwa_filer.eba import EBA_PUBLISHER
from rwa_filer.eba.assertions import (
    FILTER_AND,
    FILTER_CONCEPT,
    FILTER_COVER,
    FILTER_EXPLICIT,
    FILTER_MATCH,
    FILTER_OR,
    FILTER_OTHER,
    FILTER_TYPED,
    FILTER_VALUE,
    KIND_EXISTENCE,
)
from rwa_filer.eba.workbook import AXIS_COLUMN, AXIS_ROW, AXIS_SHEET
from rwa_filer.eba.xpath import XPathError, parse_test, rule_expression, variables_in

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from rwa_filer.eba.assertions import Assertion, FactVariable, Filter, ModuleAssertions
    from rwa_filer.eba.workbook import CellReference, WorkbookRule
    from rwa_filer.taxonomy.pack import Table, TaxonomyPack

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

#: The module parameter two rules read, and its value per module-code suffix.
REPORTING_LEVEL: Final = "ReportingLevel"
_REPORTING_LEVELS: Final = {"_ind": "ind", "_con": "con"}

#: A fallback value of a fact variable -> the engine's ``dv``.
_DEFAULTS: Final = {
    "0": "0",
    "()": "emptySequence()",
    "xs:QName('Default')": "[Default]",
    "''": '""',
    "false()": "false()",
}
_SEVERITIES: Final = {"error": SEVERITY_ERROR, "warning": SEVERITY_WARNING}
#: How a data point of the pack marks an open dimension.
_OPEN: Final = "*open"
_TYPED: Final = "*typed"
_DIMENSION_PREFIX: Final = "eba_dim:"
_LABEL_LIMIT: Final = 240
_RANGE: Final = re.compile(r"^(\d{3,4})-(\d{3,4})$")


# =============================================================================
# Public entry points
# =============================================================================


class Untranslatable(ValueError):  # noqa: N818 - a finding, not a failure
    """Why one rule is left unevaluated. The message is what a report shows."""


@dataclass(frozen=True)
class RulebookBuild:
    """One module's rule book, and how much of it is evaluated.

    Attributes:
        rulebook: The rule book, as ``boe.catalogue.rulebook_from`` reads it.
        unsupported: Rule code -> why it is left unevaluated.
    """

    rulebook: dict[str, Any]
    unsupported: Mapping[str, str] = field(default_factory=dict)


def build_rulebook(
    assertions: ModuleAssertions,
    workbook_rules: Mapping[str, WorkbookRule],
    pack: TaxonomyPack,
    *,
    source: Mapping[str, Any],
) -> RulebookBuild:
    """Write every assertion of one module as a rule of the rule engine.

    Args:
        assertions: The module's assertions (``eba.assertions``).
        workbook_rules: The same rules' workbook rows (``eba.workbook``).
        pack: The module's taxonomy pack: the tables and cells a rule may name.
        source: Where the rules came from, recorded in the rule book as given;
            must name the ``taxonomy`` release.

    Returns:
        The rule book and the rules left unevaluated, each with its reason.
    """
    module = pack.info.module
    level = next(
        (
            value
            for suffix, value in _REPORTING_LEVELS.items()
            if assertions.module.endswith(suffix)
        ),
        None,
    )
    parameters = {REPORTING_LEVEL: level} if level is not None else {}
    cells = _CellIndex(pack)
    rules: list[dict[str, Any]] = []
    unsupported: dict[str, str] = {}
    dimensions: set[str] = set()
    reaches = {}
    for rule_id, assertion in sorted(assertions.assertions.items()):
        row = workbook_rules.get(rule_id)
        record: dict[str, Any] = {
            "id": rule_id,
            "severity": {module: _severity(row, assertions.severities.get(rule_id))},
            "in_xbrl": True,
            "deactivated": False,
            "always_execute": assertion.always_run,
        }
        if row is not None and row.narrative:
            record["label"] = row.narrative[:_LABEL_LIMIT]
        try:
            record.update(_translate(assertion, row, pack, cells, parameters))
        except (Untranslatable, XPathError) as reason:
            unsupported[rule_id] = str(reason)
            record["expression"] = row.formula if row is not None else (assertion.test or "")
            record["tables"] = [t for t in (row.tables if row else ()) if t in pack.tables]
            record[KEY_UNSUPPORTED] = str(reason)
        else:
            reaches[rule_id] = formula_reach(assertion.content, f"vr-{rule_id}.xml")
            dimensions |= reaches[rule_id].closed
        gate = _gate(assertions.gates.get(rule_id, (frozenset(),)), record["tables"], pack)
        if gate is not None:
            record[KEY_GATE] = gate
        rules.append(record)
    for record in rules:
        if (reach := reaches.get(record["id"])) is None:
            continue
        if reach.closed:
            record[KEY_OPEN] = sorted(dimensions - reach.closed)
        if reach.closed_by_variable:
            record[KEY_CLOSED] = {
                name: sorted(closed) for name, closed in reach.closed_by_variable.items()
            }
        spans = {name: set(found) for name, found in reach.spans_by_variable.items()}
        for name in record.get(KEY_ROWS_WHERE, {}):
            # A sum that takes the rows another variable's facts are on covers
            # the rows' dimension, though no dimension filter of its own says so.
            spans.setdefault(name, set()).update(
                one.dimension
                for one in assertions.assertions[record["id"]].variables[name].filters
                if one.kind == FILTER_MATCH and one.dimension
            )
        if spans:
            record[KEY_SPANS] = {name: sorted(found) for name, found in sorted(spans.items())}
    digest = hashlib.sha256()
    for rule_id, assertion in sorted(assertions.assertions.items()):
        digest.update(rule_id.encode("utf-8"))
        digest.update(assertion.content)
    logger.info("%s: %d rule(s) written, %d left unevaluated", module, len(rules), len(unsupported))
    rulebook = {
        "format": RULEBOOK_FORMAT,
        "framework_version": assertions.module,
        "modules": [module],
        "source": {
            "publisher": EBA_PUBLISHER,
            **source,
            KEY_FORMULAS: {"folder": assertions.folder, "assertions_sha256": digest.hexdigest()},
        },
        KEY_DIMENSIONS: sorted(dimensions),
        "rules": rules,
    }
    return RulebookBuild(rulebook=rulebook, unsupported=unsupported)


# =============================================================================
# Private helpers
# =============================================================================


@dataclass(frozen=True)
class _Address:
    """The cells one variable reads, in the engine's terms.

    ``rows`` / ``columns`` / ``sheets`` hold the codes written into the
    reference; an empty tuple leaves the axis open, to be iterated with the
    rest of the rule. ``shared`` holds, for an axis left open, the codes the
    rule is repeated over when the workbook lists them.
    """

    table: Table
    rows: tuple[str, ...]
    columns: tuple[str, ...]
    sheets: tuple[str, ...]
    shared: Mapping[str, tuple[str, ...]]
    member: tuple[str, str] | None


class _CellIndex:
    """``(table, row, column, sheet)`` -> data point, for one pack."""

    def __init__(self, pack: TaxonomyPack) -> None:
        self._pack = pack
        self._by_table: dict[str, dict[tuple[str | None, str, str | None], int]] = {}
        self.by_metric: dict[str, list[tuple[str, str | None, str, str | None]]] = {}
        for table, row, column, sheet, point in pack.cells.select(
            "table", "row", "column", "sheet", "datapoint"
        ).iter_rows():
            self._by_table.setdefault(table, {})[(row, column, sheet)] = point
            metric = pack.datapoint(point).metric
            self.by_metric.setdefault(metric, []).append((table, row, column, sheet))

    def point(self, table: str, row: str | None, column: str, sheet: str | None) -> int | None:
        return self._by_table.get(table, {}).get((row, column, sheet))


def _translate(
    assertion: Assertion,
    row: WorkbookRule | None,
    pack: TaxonomyPack,
    cells: _CellIndex,
    parameters: Mapping[str, str],
) -> dict[str, Any]:
    """The expression, tables and scope of one rule.

    Raises:
        Untranslatable, XPathError: the rule cannot be written, and why.
    """
    if row is None:
        raise Untranslatable("the EBA's rule workbook does not list this rule")
    conditions = _row_conditions(assertion)
    _refuse_unknown_filters(assertion, conditions)
    if assertion.kind == KIND_EXISTENCE:
        tested: tuple[str, ...] = tuple(assertion.variables)
        tree = None
    else:
        tree = parse_test(assertion.test or "")
        tested = tuple(name for name in variables_in(tree) if name in assertion.variables)
    # The workbook writes a sum's condition just before the cells it sums:
    # ``sum(where({.., c0010} < 1){.., c0020})``.
    names = tuple(name for one in tested for name in ((*_conditions_of(one, conditions), one)))
    if len(names) != len(assertion.variables) or len(set(names)) != len(names):
        raise Untranslatable("the formula does not use each of its variables exactly once")
    if len(row.references) != len(names):
        raise Untranslatable(
            f"the workbook formula names {len(row.references)} cell reference(s) and the "
            f"formula file has {len(names)} variable(s)"
        )
    addresses: dict[str, _Address] = {}
    for name, reference in zip(names, row.references, strict=True):
        variable = assertion.variables[name]
        address = _address(reference, row, variable, pack, cells)
        _hold_to_taxonomy(address, variable, assertion, pack, cells)
        addresses[name] = address
    references = {
        name: _written(addresses[name], assertion.variables[name], existence=tree is None)
        for name in tested
    }
    if tree is None:
        expression = f"not(isnull({references[tested[0]]}))"
    else:
        expression = rule_expression(
            tree,
            references,
            sequences={name for name in tested if assertion.variables[name].sequence},
            parameters=parameters,
        )
    result: dict[str, Any] = {
        "expression": expression,
        "tables": sorted({address.table.code for address in addresses.values()}),
    }
    if tree is None:
        result["always_execute"] = True
    if scope := _scope(addresses[name] for name in tested):
        result["scope"] = scope
    if conditions:
        result[KEY_ROWS_WHERE] = {
            name: _row_condition(addresses[name], addresses[condition], operator, number)
            for name, (condition, operator, number) in sorted(conditions.items())
        }
    return result


def _row_conditions(assertion: Assertion) -> dict[str, tuple[str, str, str]]:
    """Summed variable -> (the variable that conditions its rows, operator, number).

    The EBA writes "the sum over the rows where another column is below 1" as
    two sequences: one binds the other column's facts whose value passes
    (a value filter), and the summed one takes the rows those facts are on (a
    match filter on the row's dimension). Nothing else uses either filter.

    Raises:
        Untranslatable: the two filters are used in any other arrangement.
    """
    found: dict[str, tuple[str, str, str]] = {}
    for variable in assertion.variables.values():
        matches = [one for one in variable.filters if one.kind == FILTER_MATCH]
        if not matches:
            continue
        condition = assertion.variables.get(matches[0].names[0])
        values = [one for one in condition.filters if one.kind == FILTER_VALUE] if condition else []
        if (
            len(matches) != 1
            or len(values) != 1
            or condition is None
            or not (variable.sequence and condition.sequence)
            or matches[0].complement
            or values[0].complement
        ):
            raise Untranslatable(
                f"${variable.name} takes the rows of another variable's facts in a way the "
                "rule engine has no counterpart for"
            )
        operator, number = values[0].names
        found[variable.name] = (condition.name, operator, number)
    conditioning = [condition for condition, _operator, _number in found.values()]
    if len(set(conditioning)) != len(conditioning) or set(conditioning) & set(found):
        raise Untranslatable("a variable conditions the rows of more than one sum")
    return found


def _conditions_of(name: str, conditions: Mapping[str, tuple[str, str, str]]) -> tuple[str, ...]:
    return (conditions[name][0],) if name in conditions else ()


def _row_condition(
    summed: _Address, condition: _Address, operator: str, number: str
) -> dict[str, str]:
    """The engine's row condition: the summed rows' own cell in the condition's column."""
    same = (summed.table.code, summed.sheets, summed.member) == (
        condition.table.code,
        condition.sheets,
        condition.member,
    )
    if not same or not summed.table.open_rows or len(condition.columns) != 1 or condition.shared:
        raise Untranslatable("a sum's row condition is not one column of the rows the sum takes")
    return {"column": condition.columns[0], "operator": operator, "value": number}


def _gate(
    declared: tuple[frozenset[str], ...], tables: list[str], pack: TaxonomyPack
) -> list[list[str]] | None:
    """The rule's gate as the rule book states it; ``None`` when it is every table it reads.

    Raises:
        ValueError: the precondition names a table the module does not hold —
            the pack and the validation layer are then not of one release.
    """
    unknown = sorted(
        {table for alternative in declared for table in alternative} - set(pack.tables)
    )
    if unknown:
        raise ValueError(f"a precondition names {', '.join(unknown)}, which the pack lacks")
    if declared == (frozenset(tables),):
        return None
    return sorted(sorted(alternative) for alternative in declared)


def _refuse_unknown_filters(
    assertion: Assertion, conditions: Mapping[str, tuple[str, str, str]]
) -> None:
    """Refuse a formula with a filter the engine cannot honour.

    A value filter is honoured only on a variable that conditions a sum's
    rows, and a match filter only on the sum it conditions (``conditions``).
    """
    conditioning = {condition for condition, _operator, _number in conditions.values()}

    def walk(filters: Iterable[Filter], *, value: bool, match: bool, nested: bool) -> None:
        for one in filters:
            allowed = (one.kind == FILTER_VALUE and value and not nested) or (
                one.kind == FILTER_MATCH and match and not nested
            )
            if one.kind in (FILTER_OTHER, FILTER_VALUE, FILTER_MATCH) and not allowed:
                raise Untranslatable(
                    f"the formula uses a filter the rule engine has no counterpart for "
                    f"({one.detail.strip() or one.kind})"
                )
            walk(one.children, value=value, match=match, nested=True)

    walk(assertion.group_filters, value=False, match=False, nested=False)
    for variable in assertion.variables.values():
        walk(
            variable.filters,
            value=variable.name in conditioning,
            match=variable.name in conditions,
            nested=False,
        )


def _address(
    reference: CellReference,
    row: WorkbookRule,
    variable: FactVariable,
    pack: TaxonomyPack,
    cells: _CellIndex,
) -> _Address:
    """Where in the module's tables one reference of the workbook formula points."""
    if reference.metric is not None:
        return _metric_address(reference.metric, pack, cells)
    # A reference that names no table is on the rule's first one. Where that is
    # not what the formula means, the cells fail the check against its filters.
    name = reference.table or (row.tables[0] if row.tables else None)
    if name is None:
        raise Untranslatable("the rule names no table")
    table = pack.table(name)
    if table is None:
        raise Untranslatable(f"the rule reads {name}, which the module does not hold")
    written: dict[str, tuple[str, ...]] = {}
    shared: dict[str, tuple[str, ...]] = {}
    for axis, listed, codes in (
        (AXIS_ROW, row.rows, () if table.open_rows else table.row_codes),
        (AXIS_COLUMN, row.columns, table.column_codes),
        (AXIS_SHEET, row.sheets, table.sheet_codes if table.fixed_axis else ()),
    ):
        named = _expanded(reference.on(axis), codes)
        if named:
            written[axis] = named
        elif axis in reference.every:
            # "Every row" / "every sheet", taken together by a sum: a fixed
            # axis is listed in full; an open one is left to what is reported.
            written[axis] = codes if axis in reference.grouped and variable.sequence else ()
        else:
            repeated = _expanded(listed.codes, codes)
            written[axis] = repeated if len(repeated) == 1 else ()
            if len(repeated) > 1:
                shared[axis] = repeated
    member = None
    if reference.members:
        if len(reference.members) > 1:
            raise Untranslatable("a reference restricts more than one dimension")
        dimension, value = reference.members[0]
        member = (f"{_DIMENSION_PREFIX}{dimension}", value)
        axis_dimension = table.open_axis.dimension if table.open_axis else None
        if axis_dimension != member[0]:
            raise Untranslatable(
                f"a reference restricts {member[0]}, which is not the open axis of {table.code}"
            )
    return _Address(
        table=table,
        rows=written[AXIS_ROW],
        columns=written[AXIS_COLUMN],
        sheets=written[AXIS_SHEET],
        shared=shared,
        member=member,
    )


def _metric_address(metric: str, pack: TaxonomyPack, cells: _CellIndex) -> _Address:
    """The cells that carry a metric: one table, and a full rectangle of it."""
    found = cells.by_metric.get(f"eba_met:{metric}", [])
    tables = sorted({cell[0] for cell in found})
    if len(tables) != 1:
        raise Untranslatable(
            f"the rule is on metric {metric}, which {len(tables)} table(s) of the module carry"
        )
    table = pack.tables[tables[0]]
    rows = tuple(sorted({cell[1] for cell in found if cell[1] is not None}))
    columns = tuple(sorted({cell[2] for cell in found}))
    sheets = tuple(sorted({cell[3] for cell in found if cell[3] is not None}))
    if len(found) != max(len(rows), 1) * len(columns) * max(len(sheets), 1):
        raise Untranslatable(f"the cells that carry metric {metric} are not a rectangle")
    return _Address(table=table, rows=rows, columns=columns, sheets=sheets, shared={}, member=None)


def _expanded(listed: tuple[str, ...], codes: tuple[str, ...]) -> tuple[str, ...]:
    """``listed`` with each range replaced by the table's codes inside it."""
    expanded: list[str] = []
    for item in listed:
        span = _RANGE.match(item)
        if span is None:
            expanded.append(item)
            continue
        low, high = span.group(1), span.group(2)
        inside = [code for code in codes if low <= code <= high]
        if not inside:
            raise Untranslatable(f"the range {item} holds no code of the table")
        expanded.extend(inside)
    return tuple(expanded)


def _hold_to_taxonomy(
    address: _Address,
    variable: FactVariable,
    assertion: Assertion,
    pack: TaxonomyPack,
    cells: _CellIndex,
) -> None:
    """Refuse an address whose cells the formula's own filters do not admit.

    Every cell the address names that the table holds must be a data point
    that passes the variable's filters and the variable set's. A cell the
    table does not hold (a greyed-out one) is skipped: no fact can be reported
    there. An address none of whose cells exists reads nothing.
    """
    table = address.table
    rows = address.rows or address.shared.get(AXIS_ROW) or table.row_codes
    columns = address.columns or address.shared.get(AXIS_COLUMN) or table.column_codes
    sheets = address.sheets or address.shared.get(AXIS_SHEET) or table.sheet_codes
    row_keys: tuple[str | None, ...] = (None,) if table.open_rows else rows
    sheet_keys: tuple[str | None, ...] = sheets if table.fixed_axis else (None,)
    filters = (*assertion.group_filters, *variable.filters)
    found = 0
    for row, column, sheet in product(row_keys, columns, sheet_keys):
        point = cells.point(table.code, row, column, sheet)
        if point is None:
            continue
        found += 1
        data_point = pack.datapoint(point)
        values = dict(data_point.dimensions)
        if address.member is not None:
            values[address.member[0]] = address.member[1]
        if not all(_admits(one, data_point.metric, values, table, pack) for one in filters):
            where = " ".join(
                f"{axis}{code}" for axis, code in (("r", row), ("c", column), ("s", sheet)) if code
            )
            raise Untranslatable(
                f"the workbook names {table.code} {where}, which the filters of the formula's "
                f"variable ${variable.name} do not admit"
            )
    if not found:
        raise Untranslatable(f"the reference to {table.code} names no cell the table holds")


def _admits(  # noqa: PLR0911 - one answer per filter kind
    one: Filter, metric: str, values: Mapping[str, str], table: Table, pack: TaxonomyPack
) -> bool:
    """Whether a data point can pass ``one``. An open dimension passes if any member can."""
    if one.kind == FILTER_COVER:
        return True
    if one.kind in (FILTER_AND, FILTER_OR):
        answers = [_admits(child, metric, values, table, pack) for child in one.children]
        passed = all(answers) if one.kind == FILTER_AND else any(answers)
        return passed != one.complement
    if one.kind == FILTER_CONCEPT:
        return (metric in one.names) != one.complement
    dimension = one.dimension or ""
    value = values.get(dimension)
    if one.kind == FILTER_TYPED:
        return (value is not None and value.startswith(_TYPED)) != one.complement
    if one.kind != FILTER_EXPLICIT:
        return True
    declared = pack.dimensions.get(dimension)
    default = declared.default if declared is not None else None
    if value == _OPEN:
        possible = _open_members(dimension, table)
        if not possible:
            return True
        return any(
            ((member in one.names) if one.names else not _is_default(member, default))
            != one.complement
            for member in possible
        )
    if value is not None and value.startswith(_TYPED):
        return one.complement
    if value is None:
        # A fact that does not carry the dimension has its default member.
        return any(_is_default(member, default) for member in one.names) != one.complement
    if one.names:
        return (value in one.names) != one.complement
    return (not _is_default(value, default)) != one.complement


def _is_default(member: str, default: str | None) -> bool:
    """Whether ``member`` is a dimension's default: the one declared, else the DPM's ``x0``."""
    return member == default or member.rpartition(":")[2] == DEFAULT_MEMBER


def _open_members(dimension: str, table: Table) -> tuple[str, ...]:
    """The members a fact of ``table`` may carry on an open dimension; empty if unknown."""
    axis = table.open_axis
    if axis is not None and axis.dimension == dimension:
        return axis.members
    for key in table.open_keys:
        if key.dimension == dimension:
            return key.members
    return ()


def _written(address: _Address, variable: FactVariable, *, existence: bool) -> str:
    """One reference, as the engine reads it."""
    parts = [f"t: {address.table.code}"]
    for key, codes in (("r", address.rows), ("c", address.columns), ("z", address.sheets)):
        if codes:
            parts.append(f"{key}: {'; '.join(codes)}")
    fallback = "()" if existence else variable.fallback
    if fallback is not None:
        if fallback not in _DEFAULTS:
            raise Untranslatable(f"the fallback value {fallback} has no counterpart")
        parts.append(f"dv: {_DEFAULTS[fallback]}")
    if address.member is not None:
        parts.append(f"filter: dim(this(), [{address.member[0]}]) = [{address.member[1]}]")
    parts.append(f"seq: {variable.sequence}")
    parts.append(f"id: {variable.name}")
    return "{" + ", ".join(parts) + "}"


def _scope(addresses: Iterable[_Address]) -> str | None:
    """``scope({t: .., r: ..}, ..)`` — the lists the rule is repeated over, per table."""
    by_table: dict[str, dict[str, tuple[str, ...]]] = {}
    for address in addresses:
        for axis, codes in address.shared.items():
            by_table.setdefault(address.table.code, {})[axis] = codes
    if not by_table:
        return None
    groups = []
    for table, lists in sorted(by_table.items()):
        parts = [f"t: {table}"]
        for axis, key in ((AXIS_ROW, "r"), (AXIS_COLUMN, "c"), (AXIS_SHEET, "z")):
            if axis in lists:
                parts.append(f"{key}: {'; '.join(lists[axis])}")
        groups.append("{" + ", ".join(parts) + "}")
    return f"scope({', '.join(groups)})"


def _severity(row: WorkbookRule | None, declared: str | None) -> str:
    """The workbook's severity — the later statement — else the taxonomy's, else an error."""
    if row is not None and row.severity.lower() in _SEVERITIES:
        return _SEVERITIES[row.severity.lower()]
    return declared if declared in (SEVERITY_ERROR, SEVERITY_WARNING) else SEVERITY_ERROR
