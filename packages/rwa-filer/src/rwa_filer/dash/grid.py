"""
The template grid — one table of a return, laid out as the taxonomy lays it out.

Pipeline position:
    WorkingReturn (facts as opened + drafts + rule results with them applied)
        ->  template_grid  ->  dash/templates/templates.html

Key responsibilities:
- Lay a table out in the publisher's own rows, columns and sheets, from the
  taxonomy pack — the same layout ``rwa-filer template`` writes as a workbook.
- Show which cells the taxonomy accepts on each sheet, so a figure in a cell
  it does not accept is visible as such, and an empty reportable cell is told
  apart from one that cannot be reported.
- Mark every cell a broken rule read, from the addresses the engine records
  for each failing evaluation — including the empty cells a rule read at its
  default, which are often what the break is about.
- Draw the figures the file holds with each drafted override on top of its
  cell, and take the marks from the return with the overrides applied: a cell
  stays marked only while a rule it feeds is still broken in what a build
  would file now. The page's filter decides which of those breaks mark it.
- Leave out the rows and columns with nothing in them until the whole template
  is asked for, and say how many there are.
- List the return's templates by the part of it they are in, with the breaks
  on each, and the ones its rules read that it does not hold.
- Explain each broken rule that read the picked cell in full — its label, its
  expression and the breaks that read the cell — so the panel beside the grid
  can say what the rule is without sending the reader to another page.

References:
- rwa_filer.taxonomy.pack — ``Table`` (rows, columns, sheets) and ``cells``
- rwa_filer.boe.engine — ``Failure.addresses``
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from itertools import groupby
from typing import TYPE_CHECKING, Final

import polars as pl

from rwa_filer.boe.catalogue import SEVERITY_ERROR
from rwa_filer.boe.engine import STATUS_FAIL
from rwa_filer.dash.views import rule_detail, title_case
from rwa_filer.model import COORDINATE_COLUMNS, FACT_SCHEMA
from rwa_filer.validate.review import SHOW_ALL, ReviewFilter
from rwa_filer.workflow.plain_names import (
    FAMILIES,
    label_parts,
    row_section,
    sentence,
    sheet_name,
    template_code,
    template_family,
    template_name,
    template_order,
)
from rwa_filer.workflow.triage import KINDS

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

    from rwa_filer.boe.engine import CellAddress
    from rwa_filer.dash.views import RuleDetail
    from rwa_filer.dash.workspace import OpenedReturn, WorkingReturn
    from rwa_filer.readers.detail import Cell
    from rwa_filer.taxonomy.pack import Table, TaxonomyPack
    from rwa_filer.validate.returns import ReturnValidation
    from rwa_filer.workflow.adjustments import Adjustment
    from rwa_filer.workflow.triage import Break, CellMark, Sheet, Triage

#: How a row that is a part of one above it begins.
_PART_OF: Final = re.compile(r"(?:\(-\)\s*)?of which\b", re.IGNORECASE)
_PERCENTAGE: Final = "percentage"
_INTEGER: Final = "integer"
_MONETARY: Final = "monetary"


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class Mark:
    """A broken rule that read a cell."""

    rule_id: str
    severity: str
    reported: bool

    @property
    def is_error(self) -> bool:
        return self.severity == SEVERITY_ERROR


@dataclass(frozen=True)
class GridCell:
    """One cell of the grid as drawn.

    ``kind`` is the kind of the breaks shown that read it, and ``breaks`` how
    many; ``figure`` is whether it is a figure to correct.
    """

    column: str
    text: str
    reportable: bool
    kind: str
    breaks: int
    figure: bool
    selected: bool
    override: str | None = None


@dataclass(frozen=True)
class GridRow:
    """One row of the grid.

    ``section`` is the heading it opens, if it opens one; ``name`` its label
    without that heading, and ``part`` whether it is an "of which" of the rows above.
    """

    code: str
    label: str
    name: str
    section: str
    part: bool
    cells: tuple[GridCell, ...]


@dataclass(frozen=True)
class GridColumn:
    """One column: its whole label, and what of it is left under its group's heading."""

    code: str
    label: str
    name: str


@dataclass(frozen=True)
class ColumnGroup:
    """Neighbouring columns under one heading; ``label`` is empty for a column of its own."""

    label: str
    span: int


@dataclass(frozen=True)
class GridPage:
    """One sheet of a table, or one member of its open axis."""

    sheet: str | None
    open_key: str | None
    label: str
    breaks: int


@dataclass(frozen=True)
class TableChoice:
    """One table of the template shown, where the template has several."""

    code: str
    title: str
    label: str
    breaks: int


@dataclass(frozen=True)
class TemplateItem:
    """One template of the return, for the list beside the sheet."""

    code: str
    name: str
    table: str
    breaks: int
    kind: str
    current: bool


@dataclass(frozen=True)
class TemplateFamily:
    """The return's templates in one part of it."""

    name: str
    templates: tuple[TemplateItem, ...]


@dataclass(frozen=True)
class AbsentTemplate:
    """A template the return's rules read that it does not hold."""

    code: str
    name: str
    rules: int


@dataclass(frozen=True)
class CellRule:
    """A broken rule that read the picked cell, as the cell panel explains it.

    ``rule`` is the rule in full, as the rules page details it, except that its
    ``failures`` are only the recorded breaks that read this cell.
    """

    mark: Mark
    rule: RuleDetail


@dataclass(frozen=True)
class CellDetail:
    """The cell the person picked, in full."""

    row: str
    row_label: str
    column: str
    column_label: str
    value: str
    data_type: str
    reportable: bool
    marks: tuple[Mark, ...]
    override: Adjustment | None = None
    rules: tuple[CellRule, ...] = ()

    @property
    def draft_text(self) -> str | None:
        """The drafted value in the same units and format as the worksheet."""
        return _override_text(self.override, self.data_type)


@dataclass(frozen=True)
class TemplateGrid:
    """One table of the return as the template viewer draws it.

    ``hidden_rows`` and ``hidden_columns`` count what is left out for having
    nothing in it; ``whole`` is whether the whole template was asked for.
    """

    table: str
    code: str
    name: str
    title: str
    families: tuple[TemplateFamily, ...]
    absent: tuple[AbsentTemplate, ...]
    choices: tuple[TableChoice, ...]
    pages: tuple[GridPage, ...]
    page: GridPage
    groups: tuple[ColumnGroup, ...]
    columns: tuple[GridColumn, ...]
    rows: tuple[GridRow, ...]
    cell: CellDetail | None
    values: int
    total_rows: int
    row_query: str
    flagged_only: bool
    whole: bool
    hidden_rows: int
    hidden_columns: int

    def holds(self, cells: Iterable[Cell]) -> bool:
        """Whether any of ``cells`` is on the sheet shown."""
        here = (self.table, self.page.sheet, self.page.open_key)
        return any(cell[:3] == here for cell in cells)

    @property
    def grouped(self) -> bool:
        """Whether any columns stand under a heading they share."""
        return any(group.label for group in self.groups)


def template_grid(  # noqa: PLR0913 - one keyword per coordinate the page takes
    working: WorkingReturn,
    shown: Triage,
    *,
    table: str = "",
    sheet: str = "",
    key: str = "",
    row: str = "",
    column: str = "",
    row_query: str = "",
    flagged_only: bool = False,
    whole: bool = False,
    review: ReviewFilter = SHOW_ALL,
) -> TemplateGrid | None:
    """The grid for ``table`` (default: the first with a break shown), or ``None``.

    The figures are the file's own, as opened; each cell a drafted override
    targets shows what it will hold. ``shown`` is the breaks the page's filter
    lets through, of the return with those overrides applied: they mark the
    cells they read, and the sheets those are on. ``None`` only for a return
    with no fact in any table the taxonomy knows.
    """
    opened = working.opened
    drafts: Sequence[Adjustment] = working.drafts
    pack = opened.pack
    marks = shown.marks()
    on_sheets = shown.sheets()
    facts = opened.ret.facts.filter(pl.col("table").is_in(list(pack.tables)))
    codes = sorted(set(facts["table"].to_list()), key=template_order)
    if not codes:
        return None
    requested_table = table
    if table not in codes:
        table = _first_table(shown, codes)
    definition = pack.tables[table]
    table_facts = facts.filter(pl.col("table") == table)
    asked = (table, sheet or None, key or None)
    pages = _pages(
        definition,
        table_facts,
        on_sheets,
        {
            *(cell[:3] for cell in shown.figures),
            *((item.table, item.sheet, item.open_key) for item in drafts),
            *((asked,) if asked in on_sheets else ()),
        },
    )
    page = _pick_page(definition, pages, sheet or None, key or None, shown.figures)
    page_facts = table_facts.filter(_on_page(page))
    here = (table, page.sheet, page.open_key)
    highlighted = {place[3:]: mark for place, mark in marks.items() if place[:3] == here}
    flagged_rows = {code for code, _ in highlighted}
    all_rows = _row_labels(definition, page_facts)
    all_columns = definition.entry_columns if definition.open_rows else definition.columns
    row_query = row_query.strip()
    query = row_query.casefold()
    matching = tuple(
        (code, label)
        for code, label in all_rows
        if (not flagged_only or code in flagged_rows) and query in f"r{code} {label}".casefold()
    )
    types = _data_types(pack, table, page.sheet)
    reportable = (
        {(code, column_code) for code, _ in matching for column_code, _ in all_columns}
        if definition.open_rows
        else set(types)
    )
    values = {
        (fact["row"], fact["column"]): display_value(
            fact["value"], fact["text_value"], types.get((fact["row"], fact["column"]), "")
        )
        for fact in page_facts.iter_rows(named=True)
    }
    overrides = {
        (item.row, item.column): item
        for item in drafts
        if (item.table, item.sheet, item.open_key) == here
    }
    # A direct address can identify a genuine fact outside the taxonomy's axes.
    # Never attach a correction form to a substitute cell when an address was supplied.
    picked = None
    if row or column:
        exact_page = (page.sheet, page.open_key) == (sheet or None, key or None)
        visible_row = row in dict(matching)
        in_grid = visible_row and column in dict(all_columns)
        visible_fact = (row, column) in values and (visible_row or not (row_query or flagged_only))
        if (
            (not requested_table or requested_table == table)
            and exact_page
            and (in_grid or visible_fact)
        ):
            picked = (row, column)
    else:
        picked = _first_flagged(highlighted, matching, all_columns)
        if picked is None and matching and all_columns and row_query:
            picked = (matching[0][0], all_columns[0][0])
    kept = {*values, *highlighted, *overrides, *((picked,) if picked else ())}
    # A search is for a row whether or not it holds anything, so it leaves none out.
    rows = matching if whole or row_query else _in_use(matching, {code for code, _ in kept})
    columns = all_columns if whole else _in_use(all_columns, {code for _, code in kept})
    page_marks = _rule_marks(working.current.validation, review, here)
    picked_rules = (
        _cell_rules(working.current, (*here, *picked), page_marks[picked], review)
        if picked in page_marks
        else ()
    )
    groups, named_columns = _column_groups(columns)
    return TemplateGrid(
        table=table,
        code=template_code(definition.filing_indicator),
        name=template_name(definition.filing_indicator, definition.title),
        title=title_case(definition.title),
        families=_families(pack, codes, shown, definition.filing_indicator),
        absent=_absent(working.current),
        choices=_choices(pack, codes, shown, definition.filing_indicator),
        pages=pages,
        page=page,
        groups=groups,
        columns=named_columns,
        rows=tuple(
            GridRow(
                code=code,
                label=label,
                name=sentence(row_section(label)[1]),
                section=row_section(label)[0],
                part=_PART_OF.match(row_section(label)[1]) is not None,
                cells=tuple(
                    _cell(
                        (code, column_code),
                        highlighted.get((code, column_code)),
                        values,
                        types,
                        reportable,
                        overrides,
                        picked,
                    )
                    for column_code, _ in columns
                ),
            )
            for code, label in rows
        ),
        cell=_detail(
            picked,
            matching,
            all_columns,
            values,
            types,
            reportable,
            page_marks,
            overrides,
            picked_rules,
        ),
        values=page_facts.height,
        total_rows=len(all_rows),
        row_query=row_query,
        flagged_only=flagged_only,
        whole=whole,
        hidden_rows=len(matching) - len(rows),
        hidden_columns=len(all_columns) - len(columns),
    )


def failure_marks(
    validation: ReturnValidation,
    review: ReviewFilter = SHOW_ALL,
) -> dict[tuple[str, str | None, str | None, str, str], tuple[Mark, ...]]:
    """Every cell a broken rule read, with the rules that read it.

    Keyed by ``(table, sheet, open_key, row, column)``. A rule that read a cell
    in several of its failing evaluations marks it once.
    """
    report = validation.report
    found: dict[tuple[str, str | None, str | None, str, str], dict[str, Mark]] = {}
    for result in report.results if report else ():
        if result.status != STATUS_FAIL:
            continue
        for failure in review.visible(result):
            for address in failure.addresses:
                place = (
                    address.table,
                    address.sheet,
                    address.open_key,
                    address.row,
                    address.column,
                )
                marks = found.setdefault(place, {})
                known = marks.get(result.rule_id)
                reported = address.reported or (known is not None and known.reported)
                marks[result.rule_id] = Mark(result.rule_id, result.severity, reported)
    return {place: tuple(marks.values()) for place, marks in found.items()}


@dataclass(frozen=True)
class EvidenceCell:
    """One exact source cell read by a failed evaluation on the working return."""

    address: CellAddress
    label: str
    value: str
    data_type: str


def evidence_cells(opened: OpenedReturn, addresses: Sequence[CellAddress]) -> list[EvidenceCell]:
    """Resolve all recorded addresses together, including cells read at their default."""
    if not addresses:
        return []
    coordinates = pl.DataFrame(
        [_address(address) for address in addresses],
        schema={name: FACT_SCHEMA[name] for name in COORDINATE_COLUMNS},
        orient="row",
    )
    # Keep both joins proportional in memory to this evaluation's short address list.
    facts = opened.ret.facts.join(coordinates, on=COORDINATE_COLUMNS, how="semi", nulls_equal=True)
    type_keys = ["table", "sheet", "row", "column"]
    points = opened.pack.cells.join(
        coordinates.select(type_keys), on=type_keys, how="semi", nulls_equal=True
    )
    types = {}
    for table, sheet, row, column, point in points.select(*type_keys, "datapoint").iter_rows():
        metric = opened.pack.metrics.get(opened.pack.datapoints[point].metric)
        if metric:
            types[(table, sheet, row, column)] = metric.data_type
    values = {
        (table, sheet, key, row, column): display_value(
            value, text, types.get((table, sheet, row, column), "")
        )
        for table, sheet, key, row, column, value, text in facts.select(
            *COORDINATE_COLUMNS, "value", "text_value"
        ).iter_rows()
    }
    labels = {
        code: dict(table.entry_columns)
        for code in {address.table for address in addresses}
        if (table := opened.pack.table(code)) is not None
    }
    return [
        EvidenceCell(
            address,
            labels.get(address.table, {}).get(address.column, ""),
            values.get(_address(address), ""),
            types.get((address.table, address.sheet, address.row, address.column), ""),
        )
        for address in addresses
    ]


def display_value(value: float | None, text: str | None, data_type: str) -> str:
    """A fact as the grid shows it: grouped digits, percentages as percentages."""
    if value is None:
        return text or ""
    if data_type == _PERCENTAGE:
        return f"{value * 100:,.2f}%"
    if data_type in (_INTEGER, _MONETARY) and float(value).is_integer():
        return f"{value:,.0f}"
    if data_type == _MONETARY:
        return f"{value:,.2f}"
    return f"{value:,.6g}" if abs(value) < 1e6 else f"{value:,.0f}"


# =============================================================================
# Private helpers
# =============================================================================


def _cell(  # noqa: PLR0913 - the parts of one cell, each from its own source
    place: tuple[str, str],
    mark: CellMark | None,
    values: Mapping[tuple[str, str], str],
    types: Mapping[tuple[str, str], str],
    reportable: Collection[tuple[str, str]],
    overrides: Mapping[tuple[str, str], Adjustment],
    picked: tuple[str, str] | None,
) -> GridCell:
    return GridCell(
        column=place[1],
        text=values.get(place, ""),
        reportable=place in reportable,
        kind=mark.kind if mark else "",
        breaks=len(mark.breaks) if mark else 0,
        figure=mark is not None and mark.figure,
        selected=picked == place,
        override=_override_text(overrides.get(place), types.get(place, "")),
    )


def _first_table(shown: Triage, codes: Sequence[str]) -> str:
    """The table the page opens on: the first figure to correct's, else the first with a break."""
    flagged = {sheet[0] for sheet in shown.sheets()}
    figure = next((cell[0] for cell in shown.figures if cell[0] in codes), None)
    return figure or next((code for code in codes if code in flagged), codes[0])


def _first_flagged(
    highlighted: Mapping[tuple[str, str], CellMark],
    rows: Sequence[tuple[str, str]],
    columns: Sequence[tuple[str, str]],
) -> tuple[str, str] | None:
    """The cell a sheet opens on: a figure to correct, else the first marked, in sheet order."""
    ordered = [(r, c) for r, _ in rows for c, _ in columns if (r, c) in highlighted]
    figure = next((place for place in ordered if highlighted[place].figure), None)
    return figure or next(iter(ordered), None)


def _in_use(
    axis: tuple[tuple[str, str], ...], used: Collection[str]
) -> tuple[tuple[str, str], ...]:
    """The lines of an axis with something in them; all of them where none has."""
    return tuple(line for line in axis if line[0] in used) or axis


def _column_groups(
    columns: Sequence[tuple[str, str]],
) -> tuple[tuple[ColumnGroup, ...], tuple[GridColumn, ...]]:
    """The columns under the headings neighbours share, each with what is left of its label."""
    parted = [(code, label, label_parts(label) or (f"Column {code}",)) for code, label in columns]
    groups: list[ColumnGroup] = []
    named: list[GridColumn] = []
    for heading, members in groupby(parted, key=lambda item: item[2][0]):
        listed = list(members)
        shared = len(listed) > 1
        groups.append(ColumnGroup(heading if shared else "", len(listed)))
        for code, label, parts in listed:
            rest = parts[1:] or ("Total",)
            named.append(GridColumn(code, label, ", ".join(rest if shared else parts)))
    return tuple(groups), tuple(named)


def _families(
    pack: TaxonomyPack, codes: Sequence[str], shown: Triage, current: str
) -> tuple[TemplateFamily, ...]:
    """The return's templates by the part of it they are in, with the breaks on each."""
    kinds: dict[str, list[str]] = defaultdict(list)
    for group in shown.groups:
        for item in group.breaks:
            for code in _templates_read(pack, item):
                kinds[code].append(group.kind)
    first_tables: dict[str, str] = {}
    for table in codes:
        first_tables.setdefault(pack.tables[table].filing_indicator, table)
    placed: dict[str, list[TemplateItem]] = defaultdict(list)
    for code, table in first_tables.items():
        placed[template_family(code)].append(
            TemplateItem(
                code=template_code(code),
                name=template_name(code, pack.tables[table].title),
                table=table,
                breaks=len(kinds[code]),
                kind=min(kinds[code], key=KINDS.index) if kinds[code] else "",
                current=code == current,
            )
        )
    return tuple(TemplateFamily(name, tuple(placed[name])) for name in FAMILIES if name in placed)


def _templates_read(pack: TaxonomyPack, item: Break) -> set[str]:
    """The templates a break read a cell of."""
    tables = (pack.table(address.table) for address in item.cells)
    return {table.filing_indicator for table in tables if table is not None}


def _choices(
    pack: TaxonomyPack, codes: Sequence[str], shown: Triage, current: str
) -> tuple[TableChoice, ...]:
    """The reported tables of one template."""
    own = [code for code in codes if pack.tables[code].filing_indicator == current]
    reading = Counter(
        code for item in shown.breaks for code in {address.table for address in item.cells}
    )
    return tuple(
        TableChoice(
            code=code,
            title=title_case(pack.tables[code].title),
            label=f"Part {number}",
            breaks=reading[code],
        )
        for number, code in enumerate(own, start=1)
    )


def _absent(opened: OpenedReturn) -> tuple[AbsentTemplate, ...]:
    report = opened.validation.report
    return tuple(
        AbsentTemplate(template_code(item.code), template_name(item.code), len(item.rules))
        for item in (report.templates_missing if report else ())
    )


def _pages(
    definition: Table, facts: pl.DataFrame, breaks: Mapping[Sheet, int], besides: Collection[Sheet]
) -> tuple[GridPage, ...]:
    """The table's sheets (or open-axis members) that carry a fact, and those of ``besides``.

    A rule that adds up every sheet also reads the ones the firm has nothing on.
    Those are not listed: a break on them is found on the sheet that adds them up.
    """
    present = {(sheet, key) for sheet, key in facts.select("sheet", "open_key").iter_rows()}
    present |= {(sheet, key) for table, sheet, key in besides if table == definition.code}
    if not present:
        present = {(None, None)}
    order = {code: index for index, code in enumerate(definition.sheet_codes)}
    pages = [
        GridPage(
            sheet=sheet,
            open_key=key,
            label=sheet_name(definition, sheet, key) or "The whole table",
            breaks=breaks.get((definition.code, sheet, key), 0),
        )
        for sheet, key in present
    ]
    return tuple(
        sorted(
            pages,
            key=lambda page: (
                order.get(page.sheet or "", len(order)),
                page.sheet or "",
                page.open_key or "",
            ),
        )
    )


def _pick_page(
    definition: Table,
    pages: tuple[GridPage, ...],
    sheet: str | None,
    key: str | None,
    figures: Sequence[Cell],
) -> GridPage:
    """The sheet asked for; else one with a figure to correct, one with a break, or the first."""
    chosen = next((page for page in pages if (page.sheet, page.open_key) == (sheet, key)), None)
    if chosen is not None:
        return chosen
    places = {cell[1:3] for cell in figures if cell[0] == definition.code}
    figure = next((page for page in pages if (page.sheet, page.open_key) in places), None)
    return figure or next((page for page in pages if page.breaks), pages[0])


def _on_page(page: GridPage) -> pl.Expr:
    sheet = pl.col("sheet").is_null() if page.sheet is None else pl.col("sheet") == page.sheet
    key = (
        pl.col("open_key").is_null()
        if page.open_key is None
        else pl.col("open_key") == page.open_key
    )
    return sheet & key


def _row_labels(definition: Table, facts: pl.DataFrame) -> tuple[tuple[str, str], ...]:
    """The fixed rows, or for an open-row table the rows the return reports."""
    if not definition.open_rows:
        return definition.rows
    return tuple((code, f"Row {code}") for code in sorted(set(facts["row"].to_list())))


def _data_types(pack: TaxonomyPack, table: str, sheet: str | None) -> dict[tuple[str, str], str]:
    """Each reportable cell of one sheet, with its data type."""
    cells = pack.cells.filter(
        (pl.col("table") == table)
        & (pl.col("sheet").is_null() if sheet is None else pl.col("sheet") == sheet)
    )
    types: dict[tuple[str, str], str] = {}
    for row, column, point in cells.select("row", "column", "datapoint").iter_rows():
        metric = pack.metrics.get(pack.datapoints[point].metric)
        types[(row, column)] = metric.data_type if metric else ""
    return types


def _override_text(adjustment: Adjustment | None, data_type: str) -> str | None:
    """What a drafted override will make a cell show, or ``None`` for no override."""
    if adjustment is None:
        return None
    if adjustment.remove:
        return "removed"
    return display_value(adjustment.value, adjustment.text_value, data_type)


def _rule_marks(
    validation: ReturnValidation, review: ReviewFilter, here: Sheet
) -> dict[tuple[str, str], tuple[Mark, ...]]:
    """The broken rules that read each cell of one sheet, whatever the page is filtered to."""
    return {
        (place[3], place[4]): found
        for place, found in failure_marks(validation, review).items()
        if place[:3] == here
    }


def _cell_rules(
    checked: OpenedReturn, place: Cell, marks: tuple[Mark, ...], review: ReviewFilter
) -> tuple[CellRule, ...]:
    """Each rule marking the cell at ``place``, with only the breaks that read it.

    ``checked`` is the return the marks were taken from — the one with the
    drafted overrides applied — so a rule is explained as it breaks there.
    """
    explained = []
    for mark in marks:
        detail = rule_detail(checked, mark.rule_id, review)
        if detail is None:
            continue
        reading = tuple(
            failure
            for failure in detail.failures
            if any(_address(item) == place for item in failure.addresses)
        )
        explained.append(CellRule(mark=mark, rule=replace(detail, failures=reading)))
    return tuple(explained)


def _address(address: CellAddress) -> Cell:
    return address.table, address.sheet, address.open_key, address.row, address.column


def _detail(  # noqa: PLR0913 - the parts of one cell, each from its own source
    picked: tuple[str, str] | None,
    rows: tuple[tuple[str, str], ...],
    columns: tuple[tuple[str, str], ...],
    values: dict[tuple[str, str], str],
    types: dict[tuple[str, str], str],
    reportable: set[tuple[str, str]],
    marks: dict[tuple[str, str], tuple[Mark, ...]],
    overrides: dict[tuple[str, str], Adjustment],
    rules: tuple[CellRule, ...],
) -> CellDetail | None:
    if picked is None:
        return None
    row_labels = dict(rows)
    column_labels = dict(columns)
    return CellDetail(
        row=picked[0],
        row_label=row_labels.get(picked[0], ""),
        column=picked[1],
        column_label=column_labels.get(picked[1], ""),
        value=values.get(picked, ""),
        data_type=types.get(picked, ""),
        reportable=picked in reportable,
        marks=marks.get(picked, ()),
        override=overrides.get(picked),
        rules=rules,
    )
