"""
The map — every sheet of a return drawn to its shape, with its breaks marked.

Pipeline position:
    OpenedReturn + the breaks the filter shows  ->  return_map  ->  map.html

Key responsibilities:
- Draw each sheet of the return as the taxonomy lays it out: one small box for
  each cell it accepts, shaded by whether the return reports it, so a template
  is known by its outline.
- Mark the cells the shown breaks read, in the colour of what there is to do,
  and say which cells one break ties together, so a wrong figure can be followed
  into every template it reaches.
- Stay readable, and quick to draw, for a return of hundreds of sheets: a table
  draws a limited number of sheets, the broken ones first, and says how many
  more it has.

References:
- rwa_filer.taxonomy.pack — ``Table`` and ``cells``, the shapes drawn here
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

import polars as pl

from rwa_filer.dash.selection import Selection
from rwa_filer.workflow.figure_search import coordinates
from rwa_filer.workflow.plain_names import (
    FAMILIES,
    sheet_name,
    template_code,
    template_family,
    template_name,
    template_order,
)
from rwa_filer.workflow.triage import KIND_CORRECT

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

    from rwa_filer.dash.findings import Findings
    from rwa_filer.readers.detail import Cell
    from rwa_filer.taxonomy.pack import Table
    from rwa_filer.workflow.triage import Break, CellMark, Sheet, Triage

# =============================================================================
# Constants
# =============================================================================

#: Sheets one table draws; the ones with a break are kept first.
SHEETS_DRAWN: Final = 12
#: Rows one sheet draws, for a table with a row for each grade or each deal.
ROWS_DRAWN: Final = 120
#: Lines drawn between the cells of breaks. Past this they hide the sheets.
LINES_DRAWN: Final = 160
#: Space between two boxes, in the drawing's units.
_GAP: Final = 0.8
#: The width of a box on a sheet with more than so many columns, and its height on one
#: with more than so many rows: smaller where a sheet has many.
_BOX_WIDTHS: Final = ((20, 4.0), (9, 5.5), (3, 8.0))
_WIDEST_BOX: Final = 24.0
_BOX_HEIGHTS: Final = ((90, 3.4), (40, 3.0))
_TALLEST_BOX: Final = 4.0


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class MapMark:
    """A cell some shown break read, as a box that sets the filter to it."""

    key: str
    x: float
    y: float
    width: float
    height: float
    kind: str
    figure: bool
    lit: bool
    title: str
    selection: Selection


@dataclass(frozen=True)
class MapSheet:
    """One sheet, drawn.

    ``empty``, ``zero`` and ``held`` are the sheet's boxes by what they hold, as
    path data: one line for each run of like cells in a row, which the page
    draws dashed, so that a sheet of 3,000 cells is a few hundred short lines.
    """

    table: str
    sheet: str | None
    open_key: str | None
    label: str
    width: float
    height: float
    box: tuple[float, float]
    empty: str
    zero: str
    held: str
    marks: tuple[MapMark, ...]
    breaks: int
    lit: bool
    rows_left_out: int


@dataclass(frozen=True)
class MapTemplate:
    """One template and the sheets of it the return reports."""

    code: str
    name: str
    sheets: tuple[MapSheet, ...]
    left_out: int


@dataclass(frozen=True)
class MapFamily:
    """The templates of one part of the return."""

    name: str
    templates: tuple[MapTemplate, ...]


@dataclass(frozen=True)
class MapLine:
    """Two cells one break read, to be joined; each by its mark's key."""

    start: str
    end: str
    kind: str


@dataclass(frozen=True)
class ReturnMap:
    """The whole return, drawn.

    ``focused`` is whether some breaks are picked out; ``gap`` the space between boxes.
    """

    families: tuple[MapFamily, ...]
    lines: tuple[MapLine, ...]
    focused: bool
    gap: float = _GAP


def return_map(
    findings: Findings, shown: Triage, lit: Collection[Break] | None = None
) -> ReturnMap:
    """The return, with the breaks of ``shown`` marked and ``lit`` picked out.

    Args:
        findings: The return's breaks, for the names of their cells.
        shown: The breaks the page's filter lets through.
        lit: The breaks to pick out and to join up; ``None`` picks out none,
            and joins up the ones with a figure to correct.
    """
    opened = findings.opened
    pack = opened.pack
    marks = shown.marks()
    picked = {id(item) for item in lit or ()}
    values = _values(opened.ret.facts)
    sheets: dict[str, list[Sheet]] = defaultdict(list)
    # A rule that adds up every class also reads the ones the firm has none of. Their sheets
    # hold nothing to see, so they are not drawn.
    for sheet in {*values, *(cell[:3] for cell in shown.figures)}:
        if pack.table(sheet[0]) is not None:
            sheets[sheet[0]].append(sheet)
    accepted = _accepted(pack.cells, list(sheets))
    broken = shown.sheets()
    keys: dict[Cell, str] = {}
    families: dict[str, dict[str, list[tuple[Table, list[MapSheet], int]]]] = {}
    for code in sorted(sheets, key=template_order):
        table = pack.tables[code]
        listed = _listed(table, sheets[code], broken)
        drawn = [
            _draw(
                findings,
                table,
                sheet,
                accepted.get((code, sheet[1]), frozenset()),
                values.get(sheet, {}),
                marks,
                picked,
                broken[sheet],
                keys,
            )
            for sheet in listed
        ]
        family = families.setdefault(template_family(table.filing_indicator), {})
        family.setdefault(table.filing_indicator, []).append(
            (table, drawn, len(sheets[code]) - len(listed))
        )
    return ReturnMap(
        families=tuple(
            MapFamily(name, tuple(_template(code, parts) for code, parts in families[name].items()))
            for name in FAMILIES
            if name in families
        ),
        lines=_lines(shown, lit, keys, values),
        focused=lit is not None,
    )


# =============================================================================
# Private helpers
# =============================================================================


def _values(facts: pl.DataFrame) -> dict[Sheet, dict[tuple[str, str], bool]]:
    """Each sheet's reported cells, and whether each holds something other than zero."""
    held: dict[Sheet, dict[tuple[str, str], bool]] = defaultdict(dict)
    columns = ("table", "sheet", "open_key", "row", "column", "value")
    for table, sheet, open_key, row, column, value in facts.select(columns).iter_rows():
        held[(table, sheet, open_key)][(row, column)] = value != 0
    return held


def _accepted(
    cells: pl.DataFrame, tables: Sequence[str]
) -> dict[tuple[str, str | None], frozenset[tuple[str, str]]]:
    """The cells each sheet accepts, by table and sheet code."""
    grouped: dict[tuple[str, str | None], set[tuple[str, str]]] = defaultdict(set)
    wanted = cells.filter(pl.col("table").is_in(tables))
    for table, sheet, row, column in wanted.select("table", "sheet", "row", "column").iter_rows():
        grouped[(table, sheet)].add((row, column))
    return {place: frozenset(found) for place, found in grouped.items()}


def _listed(table: Table, sheets: list[Sheet], broken: Mapping[Sheet, int]) -> list[Sheet]:
    """The sheets drawn, in the taxonomy's order: the ones with a break before the rest."""
    order = {code: index for index, code in enumerate(table.sheet_codes)}
    ordered = sorted(
        sheets,
        key=lambda item: (order.get(item[1] or "", len(order)), item[1] or "", item[2] or ""),
    )
    if len(ordered) <= SHEETS_DRAWN:
        return ordered
    kept = set(sorted(ordered, key=lambda item: -broken.get(item, 0))[:SHEETS_DRAWN])
    return [sheet for sheet in ordered if sheet in kept]


def _draw(  # noqa: PLR0913 - one sheet, each part from its own source
    findings: Findings,
    table: Table,
    sheet: Sheet,
    accepted: frozenset[tuple[str, str]],
    values: Mapping[tuple[str, str], bool],
    marks: Mapping[Cell, CellMark],
    picked: Collection[int],
    breaks: int,
    keys: dict[Cell, str],
) -> MapSheet:
    columns = [code for code, _ in (table.entry_columns if table.open_rows else table.columns)]
    rows = sorted({row for row, _ in values}) if table.open_rows else list(table.row_codes)
    marked = {cell[3] for cell in marks if cell[:3] == sheet}
    left_out = max(0, len(rows) - ROWS_DRAWN)
    if left_out:
        kept = set(sorted(rows, key=lambda row: row not in marked)[:ROWS_DRAWN])
        rows = [row for row in rows if row in kept]
    box = _box(len(columns), len(rows))
    runs: dict[str, list[str]] = {"empty": [], "zero": [], "held": []}
    found: list[MapMark] = []
    for down, row in enumerate(rows):
        states = [_state(table, accepted, values, (row, column)) for column in columns]
        _add_runs(runs, states, down, box)
        for across, column in enumerate(columns):
            cell = (*sheet, row, column)
            mark = marks.get(cell)
            if mark is None:
                continue
            key = keys.setdefault(cell, f"c{len(keys)}")
            found.append(
                MapMark(
                    key=key,
                    x=across * box[0],
                    y=down * box[1],
                    width=box[0] - _GAP,
                    height=box[1] - _GAP,
                    kind=mark.kind,
                    figure=mark.figure,
                    lit=any(id(item) in picked for item in mark.breaks),
                    title=f"{findings.address_text(cell)}: "
                    f"{findings.held(cell).value or 'not reported'}",
                    selection=Selection(cell=cell),
                )
            )
    # The figures to correct are drawn last, over their neighbours.
    found.sort(key=lambda item: (item.figure, item.lit))
    return MapSheet(
        table=sheet[0],
        sheet=sheet[1],
        open_key=sheet[2],
        label=sheet_name(table, sheet[1], sheet[2]),
        width=round(len(columns) * box[0], 1),
        height=round(max(1, len(rows)) * box[1], 1),
        box=box,
        empty="".join(runs["empty"]),
        zero="".join(runs["zero"]),
        held="".join(runs["held"]),
        marks=tuple(found),
        breaks=breaks,
        lit=any(mark.lit for mark in found),
        rows_left_out=left_out,
    )


def _box(columns: int, rows: int) -> tuple[float, float]:
    """The size of one cell: smaller where a sheet has many."""
    width = next((size for above, size in _BOX_WIDTHS if columns > above), _WIDEST_BOX)
    height = next((size for above, size in _BOX_HEIGHTS if rows > above), _TALLEST_BOX)
    return width, height


def _state(
    table: Table,
    accepted: frozenset[tuple[str, str]],
    values: Mapping[tuple[str, str], bool],
    place: tuple[str, str],
) -> str:
    if place in values:
        return "held" if values[place] else "zero"
    return "empty" if table.open_rows or place in accepted else ""


def _add_runs(
    runs: dict[str, list[str]], states: Sequence[str], down: int, box: tuple[float, float]
) -> None:
    """One row's boxes, as a line for each run of cells in the same state."""
    start = 0
    for across in range(1, len(states) + 1):
        if across < len(states) and states[across] == states[start]:
            continue
        if states[start]:
            length = (across - start) * box[0] - _GAP
            middle = down * box[1] + (box[1] - _GAP) / 2
            runs[states[start]].append(f"M{start * box[0]:g} {middle:.4g}h{length:.4g}")
        start = across


def _template(indicator: str, parts: Sequence[tuple[Table, list[MapSheet], int]]) -> MapTemplate:
    """A template's sheets, table after table. A sheet of a later table says which part it is."""
    sheets: list[MapSheet] = []
    for number, (_, drawn, _) in enumerate(parts, start=1):
        for sheet in drawn:
            if len(parts) > 1 and not sheet.label:
                sheet = replace(sheet, label=f"Part {number}")
            elif number > 1:
                sheet = replace(sheet, label=f"{sheet.label}, part {number}")
            sheets.append(sheet)
    return MapTemplate(
        code=template_code(indicator),
        name=template_name(indicator, parts[0][0].title),
        sheets=tuple(sheets),
        left_out=sum(left_out for _, _, left_out in parts),
    )


def _lines(
    shown: Triage,
    lit: Collection[Break] | None,
    keys: Mapping[Cell, str],
    values: Mapping[Sheet, Mapping[tuple[str, str], bool]],
) -> tuple[MapLine, ...]:
    """A line from each break's own figure to every reported cell it read, each pair once."""
    picked = {id(item) for item in lit} if lit is not None else None
    lines: dict[tuple[str, str], MapLine] = {}
    for group in shown.groups:
        figures = group.figure_cells
        for item in group.breaks:
            if (id(item) not in picked) if picked is not None else (group.kind != KIND_CORRECT):
                continue
            reported = [
                cell
                for cell in map(coordinates, item.cells)
                if cell in keys and (cell in figures or cell[3:] in values.get(cell[:3], ()))
            ]
            for line in _joined(reported, figures, group.kind, keys):
                if len(lines) >= LINES_DRAWN:
                    return tuple(lines.values())
                lines.setdefault((min(line.start, line.end), max(line.start, line.end)), line)
    return tuple(lines.values())


def _joined(
    cells: Sequence[Cell], figures: frozenset[Cell], kind: str, keys: Mapping[Cell, str]
) -> Iterable[MapLine]:
    if not cells:
        return
    start = next((cell for cell in cells if cell in figures), cells[0])
    for cell in cells:
        if cell != start:
            yield MapLine(keys[start], keys[cell], kind)
