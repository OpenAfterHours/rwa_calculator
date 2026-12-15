"""
The EBA's validation-rule workbook — each rule's cells, lists and dates.

Pipeline position:
    the EBA validation-rule workbook (sheet ``v3.0(3.0.1)``)
        ->  read_workbook_rules  ->  WorkbookRule
        ->  eba.rulebook (the cells each variable of a rule reads)
        ->  eba.deactivations (the dates a rule was switched off and back on)

The formula file of a rule says what the rule computes, in dimensions. The
workbook says the same rule in table terms — ``{C 07.00.a, r0090, c0200}`` —
which is how the rule engine addresses a cell. This module reads the table
terms; it does not read the arithmetic, which ``eba.xpath`` takes from the
formula.

Key responsibilities:
- Read a rule's row by position, as ``rwa_filer.rules.importer`` lays the
  sheet out: tables, the row / column / sheet lists the rule is repeated over,
  the formula text, severity, and the deactivation and reactivation dates.
- Find every cell reference of the formula text, in reading order: that order
  is the order of the formula file's variables.
- Read each reference's parts: a table, one code or a list or a range per
  axis, ``rNNN`` / ``sNNN`` ("every row", "every sheet"), a dimension member
  (``[CEG=eba_GA:x1]``), and whether an axis is listed in parentheses (a sum
  takes those cells together).

References:
- EBA validation rules workbook, sheet ``v3.0(3.0.1)`` — and its "Notes" sheet
  on the formula syntax
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Final

from rwa_filer.inputs import load_workbook
from rwa_filer.rules.importer import (
    EBA_COL_COLUMNS,
    EBA_COL_DEACTIVATED,
    EBA_COL_DELETED,
    EBA_COL_FORMULA,
    EBA_COL_ID,
    EBA_COL_NARRATIVE,
    EBA_COL_NOT_IN_XBRL,
    EBA_COL_REACTIVATED,
    EBA_COL_ROWS,
    EBA_COL_SEVERITY,
    EBA_COL_SHEETS,
    EBA_COL_TABLES,
    EBA_COL_TYPE,
    EBA_SHEET,
    EBA_WIDTH,
)

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path

# =============================================================================
# Constants
# =============================================================================

AXIS_ROW: Final = "r"
AXIS_COLUMN: Final = "c"
AXIS_SHEET: Final = "s"

#: A cell reference in braces (not a set of members, which opens ``{[``), a bare
#: range inside ``sum(...)``, or a metric in brackets (``[ei555]``).
_REFERENCE: Final = re.compile(
    r"\{(?!\s*\[)(?P<cell>[^{}]*)\}"
    r"|(?<=sum\()\s*(?P<range>[rcs]\d{3,4}-[rcs]?\d{3,4})\s*(?=\))"
    r"|\[(?P<metric>[a-z]i\d+)\]"
)
_TABLE: Final = re.compile(r"^[A-Z] \d{2,3}\.\d{2}(?:\.\w+)*$")
_CODE: Final = re.compile(r"^([rcs])(\d{3,4})$")
_RANGE: Final = re.compile(r"^([rcs])(\d{3,4})-[rcs]?(\d{3,4})$")
_EVERY: Final = re.compile(r"^([rs])NNN$")
_MEMBER: Final = re.compile(r"^\[\s*(\w+)\s*=\s*([\w:]+)\s*\]$")
_LIST_ITEM: Final = re.compile(r"^(\d{3,4})(?:-(\d{3,4}))?$")
_ALL: Final = "(all)"


# =============================================================================
# Records
# =============================================================================


class WorkbookError(ValueError):
    """A row or a reference of the workbook that is not in the syntax this module reads."""


@dataclass(frozen=True)
class AxisList:
    """The rows, columns or sheets a rule is repeated over.

    Attributes:
        every: ``(All)`` — every row, column or sheet of the table.
        codes: The codes listed; a range is kept as ``"0010-0050"``.
    """

    every: bool = False
    codes: tuple[str, ...] = ()

    @property
    def stated(self) -> bool:
        """Whether the workbook gives the rule a list on this axis at all."""
        return self.every or bool(self.codes)


@dataclass(frozen=True)
class CellReference:
    """One reference of a rule's formula text.

    Attributes:
        table: The table named, or ``None`` when the rule's own table is meant.
        codes: Axis -> the codes named on it; a range is kept as
            ``"0010-0050"``. An axis the reference does not name is absent.
        every: The axes named ``rNNN`` / ``sNNN``: every row, every sheet.
        grouped: The axes named inside parentheses: the cells along them are
            taken together, as the operand of a sum.
        members: ``(dimension code, member)`` restrictions (``("CEG", "eba_GA:x1")``).
        metric: For a metric-level rule, the metric (``ei555``) in place of cells.
    """

    table: str | None = None
    codes: tuple[tuple[str, tuple[str, ...]], ...] = ()
    every: frozenset[str] = frozenset()
    grouped: frozenset[str] = frozenset()
    members: tuple[tuple[str, str], ...] = ()
    metric: str | None = None

    def on(self, axis: str) -> tuple[str, ...]:
        """The codes the reference names on ``axis``; empty when it names none."""
        return next((codes for name, codes in self.codes if name == axis), ())


@dataclass(frozen=True)
class WorkbookRule:
    """One rule as the workbook states it."""

    rule_id: str
    kind: str
    severity: str
    tables: tuple[str, ...]
    rows: AxisList
    columns: AxisList
    sheets: AxisList
    formula: str
    references: tuple[CellReference, ...]
    narrative: str
    deactivated: date | None
    reactivated: date | None
    deleted: bool
    not_in_xbrl: bool


# =============================================================================
# Public entry points
# =============================================================================


def read_workbook_rules(workbook: Path, rule_ids: Collection[str]) -> dict[str, WorkbookRule]:
    """Read the rows of ``rule_ids`` from the EBA's validation-rule workbook.

    A rule the sheet does not list is absent from the result. A rule whose
    formula text this module cannot read has no references; the build then
    leaves it unevaluated.

    Raises:
        ValueError: the file is not the EBA rule workbook.
    """
    wanted = set(rule_ids)
    book = load_workbook(workbook, needed_for="Reading the EBA rule workbook", command="rules")
    try:
        if EBA_SHEET not in book.sheetnames:
            raise ValueError(f"{workbook.name} has no sheet {EBA_SHEET!r}: not the EBA workbook")
        rows = book[EBA_SHEET].iter_rows(values_only=True)
        header = next(rows, None)
        if header is None or len(header) < EBA_WIDTH:
            raise ValueError(f"{workbook.name}: sheet {EBA_SHEET!r} is not laid out as EBA rules")
        return {
            rule.rule_id: rule
            for row in rows
            if row and _text(row[EBA_COL_ID]) in wanted and (rule := _rule(row)) is not None
        }
    finally:
        book.close()


def parse_references(formula: str) -> tuple[CellReference, ...]:
    """Every cell reference of a formula text, in reading order.

    Raises:
        WorkbookError: a reference has a part this module does not read.
    """
    found: list[CellReference] = []
    for match in _REFERENCE.finditer(formula):
        if (metric := match.group("metric")) is not None:
            found.append(CellReference(metric=metric))
        elif (bare := match.group("range")) is not None:
            found.append(_reference(f"({bare})"))
        else:
            found.append(_reference(match.group("cell")))
    return tuple(found)


def parse_axis_list(value: object) -> AxisList:
    """``(0010;0020)``, ``(0010-0050)`` or ``(All)`` — an empty cell is no list.

    Raises:
        WorkbookError: the cell is none of those.
    """
    text = _text(value)
    if not text or text.lower() == "none":
        return AxisList()
    if text.lower() == _ALL:
        return AxisList(every=True)
    codes: list[str] = []
    for item in text.strip("()").split(";"):
        match = _LIST_ITEM.match(item.strip())
        if match is None:
            raise WorkbookError(f"{text!r} is not a list of codes")
        codes.append(item.strip())
    return AxisList(codes=tuple(codes))


# =============================================================================
# Private helpers
# =============================================================================


def _rule(row: tuple[Any, ...]) -> WorkbookRule | None:
    formula = _text(row[EBA_COL_FORMULA])
    try:
        references = parse_references(formula)
    except WorkbookError:
        references = ()
    return WorkbookRule(
        rule_id=_text(row[EBA_COL_ID]),
        kind=_text(row[EBA_COL_TYPE]),
        severity=_text(row[EBA_COL_SEVERITY]),
        tables=tuple(
            code for position in EBA_COL_TABLES if (code := _text(row[position]).strip("()[]"))
        ),
        rows=_axis_list(row[EBA_COL_ROWS]),
        columns=_axis_list(row[EBA_COL_COLUMNS]),
        sheets=_axis_list(row[EBA_COL_SHEETS]),
        formula=formula,
        references=references,
        narrative=_text(row[EBA_COL_NARRATIVE]),
        deactivated=_date(row[EBA_COL_DEACTIVATED]),
        reactivated=_date(row[EBA_COL_REACTIVATED]),
        deleted=bool(_text(row[EBA_COL_DELETED])),
        not_in_xbrl=bool(_text(row[EBA_COL_NOT_IN_XBRL])),
    )


def _axis_list(value: object) -> AxisList:
    try:
        return parse_axis_list(value)
    except WorkbookError:
        return AxisList()


def _reference(inner: str) -> CellReference:
    table: str | None = None
    codes: dict[str, list[str]] = {}
    every: set[str] = set()
    grouped: set[str] = set()
    members: list[tuple[str, str]] = []
    for part, in_group in _parts(inner):
        if (code := _CODE.match(part)) is not None:
            codes.setdefault(code.group(1), []).append(code.group(2))
        elif (span := _RANGE.match(part)) is not None:
            codes.setdefault(span.group(1), []).append(f"{span.group(2)}-{span.group(3)}")
        elif (whole := _EVERY.match(part)) is not None:
            every.add(whole.group(1))
        elif (member := _MEMBER.match(part)) is not None:
            members.append((member.group(1), member.group(2)))
            continue
        elif _TABLE.match(part) is not None and table is None and not in_group:
            table = part
            continue
        else:
            raise WorkbookError(f"{part!r} is not a part of a cell reference")
        if in_group:
            grouped.add(part[0])
    return CellReference(
        table=table,
        codes=tuple((axis, tuple(listed)) for axis, listed in sorted(codes.items())),
        every=frozenset(every),
        grouped=frozenset(grouped),
        members=tuple(members),
    )


def _parts(inner: str) -> list[tuple[str, bool]]:
    """The comma-separated parts of a reference, each with whether it sits in parentheses."""
    parts: list[tuple[str, bool]] = []
    depth = 0
    current = ""
    for character in inner:
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif character == ",":
            if current.strip():
                parts.append((current.strip(), depth > 0))
            current = ""
        else:
            current += character
            continue
        if character in "()" and current.strip():
            parts.append((current.strip(), character == ")"))
            current = ""
    if current.strip():
        parts.append((current.strip(), False))
    return parts


def _date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()
