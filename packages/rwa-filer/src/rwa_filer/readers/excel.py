"""
Workbook reader and writer — a return as one worksheet per table and sheet.

Pipeline position:
    taxonomy pack  ->  write_workbook  ->  blank or filled .xlsx
    filled .xlsx   ->  read_workbook   ->  CanonicalReturn

Key responsibilities:
- Write a workbook a person can fill in: one worksheet for each table and each
  of its sheets, laid out as the published template is — row codes down the
  side, column codes across the top, labels beside both, and the cells the
  taxonomy does not accept shaded grey.
- Read such a workbook back into a canonical return. The two are a round trip:
  a return written and read again is the same return.
- Read by MARKERS, not by position or worksheet name. A worksheet is a template
  sheet if it carries a ``Table`` marker; its sheet code, open key and header
  row are found by their labels. Renaming a tab, or inserting a note above the
  grid, does not change what is read.
- Drop no figure in silence. A line of figures with no row code, or a figure
  under a column whose code is gone, is read under a name that says where it is
  (``line 12``, ``column F``), so that the structure checks report it. A
  worksheet with some of the markers and not the rest, and a formula whose
  result was never saved, are refused: what they hold cannot be told.

The layout of one worksheet
    A1  Table      B1  <table code>     C1  <title>
    A2  Sheet      B2  <sheet code>     C2  <sheet label>     (B2 empty: no sheet axis)
    A3  Open key   B3  <member>         C3  <what to enter>   (B3 empty: no open axis)
    A5  Row        B5  Row label        C5… <column codes>
                                        C6… <column labels>
    A7… <row code> B7… <row label>      C7… the figures

The ``Return`` worksheet holds the header as label / value pairs.

An open-axis table (one sheet per country, say) is written once with an empty
``Open key``; copy the worksheet for each member reported. An open-row table
has no published rows: enter the row's key values in the key columns. Column A
only tells its rows apart: enter any identifier unique within the worksheet, or
nothing.

Reading and writing a workbook needs ``openpyxl`` (the ``rwa-filer[excel]``
extra). openpyxl leaves reference cycles behind for every worksheet it reads,
so a read runs with the cyclic garbage collector on, also under a command line
that has switched it off for the command (``rwa_filer._gc.collector_running``).

References:
- rwa_filer.model — the canonical fact schema
- Bank of England Banking Taxonomy — the annotated templates this layout follows
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import zipfile
from typing import TYPE_CHECKING, Any, Final
from xml.etree import ElementTree

import polars as pl

from rwa_filer._gc import collector_running
from rwa_filer.extras import import_openpyxl
from rwa_filer.inputs import load_workbook
from rwa_filer.model import CODE_WIDTH, FACT_SCHEMA, CanonicalReturn, ReturnHeader

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence
    from pathlib import Path

    from rwa_filer.taxonomy.pack import Table, TaxonomyPack

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

#: The worksheet holding the return header.
RETURN_SHEET: Final = "Return"

MARKER_TABLE: Final = "Table"
MARKER_SHEET: Final = "Sheet"
MARKER_OPEN_KEY: Final = "Open key"
MARKER_ROW: Final = "Row"
_ROW_LABEL_HEADING: Final = "Row label"

#: How far down a worksheet the markers are looked for.
_MARKER_SCAN_ROWS: Final = 25
#: First column that holds figures (A = row code, B = row label).
_FIRST_DATA_COLUMN: Final = 2

#: A formula, in a worksheet's XML: not looked for further in one that has none.
_FORMULA: Final = re.compile(rb"<(?:\w+:)?f[\s>/]")
#: Uncalculated cells named in one message.
_MAX_NAMED: Final = 5

_GREY_FILL: Final = "FFBBBBBB"
_SHEET_NAME_INVALID: Final = re.compile(r"[\[\]:*?/\\]")
_SHEET_NAME_MAX: Final = 31

#: What reaches openpyxl here, for the message when the ``excel`` extra is missing.
_NEEDED_FOR: Final = "Reading or writing a workbook"
#: validate, build, diff and template all reach a workbook here.
_COMMAND: Final = "<command>"


# =============================================================================
# Public API — read
# =============================================================================


@collector_running()
def read_workbook(path: Path, header: ReturnHeader | None = None) -> CanonicalReturn:
    """Read a workbook in the template layout into a canonical return.

    Runs with the cyclic garbage collector on (``rwa_filer._gc.collector_running``):
    the workbook library leaves cycles behind for every worksheet. Under a
    command line that has switched the collector off, what the read left is
    freed before this returns, instead of being held to the end of the command.

    Args:
        path: The ``.xlsx`` file.
        header: Overrides the header on the ``Return`` worksheet. Required when
            the workbook has no such worksheet.

    Raises:
        ValueError: ``path`` is not a readable .xlsx workbook, or it has no
            ``Return`` worksheet and no ``header`` was given, or its header is
            incomplete, or a worksheet has lost a marker, or a formula in it
            has no saved result. (A usage error.)
    """
    workbook = _load_workbook(path)
    try:
        resolved = header or _read_header(workbook)
        unsaved = _uncalculated_cells(path)
        rows: list[dict[str, Any]] = []
        waiting: list[str] = []
        for worksheet in workbook.worksheets:
            if worksheet.title == RETURN_SHEET:
                continue
            facts = _read_grid(
                _rows(worksheet), worksheet.title, unsaved.get(worksheet.title, ()), waiting
            )
            if facts is None:
                logger.info("worksheet %r has no %r marker; skipped", worksheet.title, MARKER_TABLE)
                continue
            rows.extend(facts)
    finally:
        workbook.close()
    if waiting:
        more = f" (first {_MAX_NAMED} of {len(waiting)})" if len(waiting) > _MAX_NAMED else ""
        raise ValueError(
            f"{path.name} has formulas whose results were never saved, so their figures cannot "
            f"be read: {', '.join(waiting[:_MAX_NAMED])}{more}. The program that wrote the "
            "workbook does not calculate; open it in Excel and save it, or enter the figures."
        )

    frame = pl.DataFrame(rows, schema=FACT_SCHEMA) if rows else pl.DataFrame(schema=FACT_SCHEMA)
    logger.info("read %d facts from %s", frame.height, path.name)
    return CanonicalReturn.from_frame(resolved, frame)


def read_workbook_header(path: Path) -> ReturnHeader | None:
    """The header a workbook states, or ``None`` when it has none that is complete.

    Raises:
        ValueError: ``path`` is not a readable .xlsx workbook.
    """
    workbook = _load_workbook(path)
    try:
        return _read_header(workbook)
    except ValueError:
        return None
    finally:
        workbook.close()


# =============================================================================
# Public API — write
# =============================================================================


def write_workbook(
    pack: TaxonomyPack,
    path: Path,
    *,
    tables: Sequence[str] | None = None,
    ret: CanonicalReturn | None = None,
) -> int:
    """Write a workbook in the template layout: blank, or filled from ``ret``.

    Args:
        pack: The taxonomy whose tables are laid out.
        path: Where to write the ``.xlsx``.
        tables: The table codes to include. Defaults to the tables ``ret``
            reports; with no ``ret`` either, to every table of the module —
            which for a large module is several hundred worksheets.
        ret: A return to fill in. Its header is written to the ``Return``
            worksheet and its facts to their cells. A fact in a table that is
            not laid out, or in a cell the layout does not have, is NOT written
            — check a return's structure before relying on its workbook.

    Returns:
        The number of table worksheets written.

    Raises:
        ValueError: ``tables`` names a table the module does not have.
    """
    wanted = (
        list(tables) if tables is not None else (list(ret.tables) if ret else list(pack.tables))
    )
    unknown = [code for code in wanted if code not in pack.tables]
    if tables is not None and unknown:
        raise ValueError(f"Not a {pack.info.module} table: {', '.join(unknown)}")

    openpyxl = _openpyxl()
    workbook = openpyxl.Workbook()
    front = workbook.active
    front.title = RETURN_SHEET
    _write_header(front, ret.header if ret else None, pack)

    grey = openpyxl.styles.PatternFill("solid", start_color=_GREY_FILL, end_color=_GREY_FILL)
    bold = openpyxl.styles.Font(bold=True)
    names: set[str] = {RETURN_SHEET}
    written = 0
    for code in wanted:
        table = pack.tables.get(code)
        if table is None:
            continue
        facts = ret.table_facts(code) if ret else None
        reportable = _reportable_cells(pack, code)
        for sheet_code, sheet_label, open_key in _worksheets_for(table, facts):
            worksheet = workbook.create_sheet(_worksheet_name(code, sheet_code, open_key, names))
            _write_table_sheet(
                worksheet,
                table,
                sheet_code=sheet_code,
                sheet_label=sheet_label,
                open_key=open_key,
                reportable=reportable,
                facts=_facts_for(facts, sheet_code, open_key),
                grey=grey,
                bold=bold,
            )
            written += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    logger.info("wrote %d worksheet(s) to %s", written, path.name)
    return written


# =============================================================================
# Private helpers — reading
# =============================================================================


def _rows(worksheet: Any) -> list[list[Any]]:
    """Every row of a worksheet, whatever the file says its extent is.

    Some programs write ``A1`` for the extent of any worksheet, and only that
    cell would be read.
    """
    worksheet.reset_dimensions()
    return [list(row) for row in worksheet.iter_rows(values_only=True)]


def _read_header(workbook: Any) -> ReturnHeader:
    """The header from the ``Return`` worksheet's label / value rows."""
    if RETURN_SHEET not in workbook.sheetnames:
        raise ValueError(
            f"The workbook has no {RETURN_SHEET!r} worksheet; supply the return header "
            "(entity identifier, reference date, module)"
        )
    fields: dict[str, str] = {}
    for row in _rows(workbook[RETURN_SHEET]):
        if len(row) >= 2 and row[0] is not None and row[1] is not None:
            fields[str(row[0])] = _cell_text(row[1])
    return ReturnHeader.from_fields(fields)


def _read_grid(
    grid: list[list[Any]],
    title: str,
    unsaved: Collection[tuple[int, int]],
    waiting: list[str],
) -> list[dict[str, Any]] | None:
    """The facts on one worksheet, or ``None`` if it is not a template sheet.

    Args:
        grid: The worksheet's cells, by row and column from 0.
        title: Its name, for messages.
        unsaved: Its cells whose formula has no saved result.
        waiting: Where to add the address of each of those that is read here.

    Raises:
        ValueError: it has some of a template sheet's markers and not the rest.
    """
    markers = _find_markers(grid)
    header_index = markers.get(MARKER_ROW)
    table_code = _marker_value(grid, markers.get(MARKER_TABLE), as_code=False)
    if not _is_template_sheet(markers, table_code, title) or header_index is None:
        return None
    place = {
        "table": table_code,
        "sheet": _marker_value(grid, markers.get(MARKER_SHEET), as_code=True),
        "open_key": _marker_value(grid, markers.get(MARKER_OPEN_KEY), as_code=False),
    }

    columns = {
        index: _code(cell)
        for index, cell in enumerate(grid[header_index])
        if index >= _FIRST_DATA_COLUMN and _cell_text(cell)
    }
    coded = range(min(columns, default=0), max(columns, default=0))
    gaps = [index for index in coded if index not in columns]
    waiting.extend(
        f"{title}!{_column_letters(column)}{row + 1}"
        for row, column in sorted(unsaved)
        if row <= header_index or column == 0 or column in columns or column in gaps
    )

    facts: list[dict[str, Any]] = []
    for line, row in enumerate(grid[header_index + 1 :], start=header_index + 2):
        figures = {columns[index]: _split_value(cell) for index, cell in _cells_at(row, columns)}
        # A figure under a heading that has lost its code. Text there is a note.
        figures |= {
            f"column {_column_letters(index)}": (float(cell), None)
            for index, cell in _cells_at(row, gaps)
            if isinstance(cell, int | float) and not isinstance(cell, bool)
        }
        row_code = _code(row[0]) if row and _cell_text(row[0]) else None
        if row_code is None:
            is_banner = line == header_index + 2 and all(
                value is None for value, _text in figures.values()
            )
            if is_banner:
                continue  # the column labels, under their codes
            row_code = f"line {line}"
        facts.extend(
            {**place, "row": row_code, "column": column, "value": value, "text_value": text}
            for column, (value, text) in figures.items()
            if value is not None or text is not None
        )
    return facts


def _is_template_sheet(markers: dict[str, int], table_code: str | None, title: str) -> bool:
    """Whether a worksheet holds a template: it names a table and has a ``Row`` header.

    Raises:
        ValueError: it has lost one of the two. The rest of its markers say it
            is a template, and its figures would go unread.
    """
    if table_code is not None and MARKER_ROW in markers:
        return True
    is_partly = table_code is not None or (
        MARKER_ROW in markers and markers.keys() & {MARKER_TABLE, MARKER_SHEET, MARKER_OPEN_KEY}
    )
    if is_partly:
        lost = (
            f"no {MARKER_ROW!r} in column A of its first {_MARKER_SCAN_ROWS} lines, where the "
            "column codes are"
            if table_code is not None
            else f"no table code beside {MARKER_TABLE!r}"
        )
        raise ValueError(
            f"Worksheet {title!r} is laid out as a template but has {lost}, so its figures "
            "cannot be placed. Restore it from a blank template, or delete the worksheet."
        )
    return False


def _cells_at(row: list[Any], indexes: Iterable[int]) -> Iterable[tuple[int, Any]]:
    """``(index, cell)`` for each of ``indexes`` that ``row`` has something at."""
    return [(index, row[index]) for index in indexes if index < len(row) and row[index] is not None]


def _column_letters(index: int) -> str:
    """The letters a worksheet shows for the column at ``index`` (from 0)."""
    letters = ""
    number = index + 1
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _uncalculated_cells(path: Path) -> dict[str, set[tuple[int, int]]]:
    """``{worksheet: its cells whose formula has no saved result}``, rows and columns from 0.

    A workbook holds each formula with the result it last gave, and it is the
    result that is read. A program that writes workbooks without calculating
    leaves it out, and the cell reads as blank; or writes 0, and marks the
    workbook to be calculated when it is opened. A formula whose result IS
    blank (``=IF(x="","",x)``) says so: it is saved as an empty string.
    """
    with zipfile.ZipFile(path) as archive:
        book = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        targets = {
            relation.get("Id"): relation.get("Target", "")
            for relation in ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        }
        unopened = any(
            element.get("fullCalcOnLoad") in ("1", "true")
            for element in book.iter()
            if _local_name(element) == "calcPr"
        )
        found: dict[str, set[tuple[int, int]]] = {}
        for sheet in (element for element in book.iter() if _local_name(element) == "sheet"):
            relation = next((v for k, v in sheet.attrib.items() if k.endswith("}id")), None)
            target = targets.get(relation, "")
            part = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
            if part not in archive.namelist():
                continue
            content = archive.read(part)
            if _FORMULA.search(content):
                found[sheet.get("name", "")] = _without_result(content, zero_is_none=unopened)
    return found


def _without_result(content: bytes, *, zero_is_none: bool) -> set[tuple[int, int]]:
    """The cells of one worksheet's XML that have a formula and no result."""
    cells: set[tuple[int, int]] = set()
    for cell in ElementTree.fromstring(content).iter():
        if _local_name(cell) != "c":
            continue
        parts = {_local_name(part): (part.text or "").strip() for part in cell}
        if "f" not in parts:
            continue
        result = parts.get("v", "")
        if result == "" and cell.get("t") == "str":
            continue
        if result == "" or (zero_is_none and result == "0"):
            address = re.fullmatch(r"([A-Z]+)([0-9]+)", cell.get("r", ""))
            if address is not None:
                column = 0
                for letter in address[1]:
                    column = column * 26 + ord(letter) - ord("A") + 1
                cells.add((int(address[2]) - 1, column - 1))
    return cells


def _local_name(element: ElementTree.Element) -> str:
    return element.tag.rpartition("}")[2]


def _find_markers(grid: list[list[Any]]) -> dict[str, int]:
    """Row index of each marker label found in column A near the top."""
    wanted = {
        marker.lower(): marker
        for marker in (MARKER_TABLE, MARKER_SHEET, MARKER_OPEN_KEY, MARKER_ROW)
    }
    found: dict[str, int] = {}
    for index, row in enumerate(grid[:_MARKER_SCAN_ROWS]):
        if not row or not isinstance(row[0], str):
            continue
        marker = wanted.get(row[0].strip().lower())
        if marker is not None and marker not in found:
            found[marker] = index
    return found


def _marker_value(grid: list[list[Any]], index: int | None, *, as_code: bool) -> str | None:
    """The value in column B of a marker row (``None`` when absent or blank)."""
    if index is None or len(grid[index]) < 2 or grid[index][1] is None:
        return None
    text = _code(grid[index][1]) if as_code else _cell_text(grid[index][1])
    return text or None


def _code(cell: Any) -> str:
    """A row / column / sheet code as the publisher writes it.

    A code typed into a spreadsheet is routinely stored as a number, which
    loses its leading zeros; a numeric cell is restored to the padded form.
    """
    if isinstance(cell, bool):
        return _cell_text(cell)
    if isinstance(cell, int):
        return str(cell).zfill(CODE_WIDTH)
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell)).zfill(CODE_WIDTH)
    return _cell_text(cell)


def _split_value(cell: Any) -> tuple[float | None, str | None]:
    """One worksheet cell as ``(value, text_value)`` — exactly one is set.

    A number is a value. Everything else is kept as text, in the form the
    canonical schema uses: ``true`` / ``false`` for a boolean, an ISO date for
    a date. A blank string is nothing at all.
    """
    if isinstance(cell, bool):
        return None, "true" if cell else "false"
    if isinstance(cell, int | float):
        return float(cell), None
    if isinstance(cell, dt.datetime):
        return None, cell.date().isoformat()
    if isinstance(cell, dt.date):
        return None, cell.isoformat()
    text = _cell_text(cell)
    return None, text or None


def _cell_text(cell: Any) -> str:
    """A cell as trimmed text (a date as ISO, ``None`` as the empty string)."""
    if cell is None:
        return ""
    if isinstance(cell, dt.datetime):
        return cell.date().isoformat()
    if isinstance(cell, dt.date):
        return cell.isoformat()
    return str(cell).strip()


# =============================================================================
# Private helpers — writing
# =============================================================================


def _write_header(worksheet: Any, header: ReturnHeader | None, pack: TaxonomyPack) -> None:
    """The ``Return`` worksheet: the header fields, blank for a template."""
    blank = ReturnHeader(entity_identifier="", reference_date=pack.info.valid_from, module="")
    fields = (header or blank).as_fields()
    if header is None:
        fields = {**dict.fromkeys(fields, ""), "Module": pack.info.module, "Currency": "GBP"}
    for label, value in fields.items():
        worksheet.append([label, value])
    worksheet.append([])
    worksheet.append(["Taxonomy", f"{pack.info.taxonomy} {pack.info.version}"])
    worksheet.column_dimensions["A"].width = 28
    worksheet.column_dimensions["B"].width = 40


def _worksheets_for(
    table: Table, facts: pl.DataFrame | None
) -> Iterable[tuple[str | None, str, str | None]]:
    """``(sheet code, sheet label, open key)`` for each worksheet a table needs.

    Blank: every fixed sheet, with one empty open key where the table has an
    open axis. Filled: only the (sheet, open key) pairs the return reports.
    """
    fixed = table.fixed_axis
    labels = {sheet.code: sheet.label for sheet in fixed.sheets} if fixed else {}
    if facts is not None and not facts.is_empty():
        pairs = facts.select("sheet", "open_key").unique().sort("sheet", "open_key")
        for sheet_code, open_key in pairs.iter_rows():
            yield sheet_code, labels.get(sheet_code or "", ""), open_key
        return
    for sheet_code in table.sheet_codes or (None,):
        yield sheet_code, labels.get(sheet_code or "", ""), None


def _facts_for(
    facts: pl.DataFrame | None, sheet_code: str | None, open_key: str | None
) -> pl.DataFrame | None:
    """The facts belonging on one worksheet."""
    if facts is None:
        return None
    return facts.filter(
        pl.col("sheet").eq_missing(pl.lit(sheet_code, pl.String))
        & pl.col("open_key").eq_missing(pl.lit(open_key, pl.String))
    )


def _reportable_cells(pack: TaxonomyPack, table: str) -> dict[str | None, set[tuple[str, str]]]:
    """``{sheet code: {(row, column)}}`` of the cells the taxonomy accepts."""
    cells: dict[str | None, set[tuple[str, str]]] = {}
    for sheet, row, column in (
        pack.cells.filter(pl.col("table") == table).select("sheet", "row", "column").iter_rows()
    ):
        cells.setdefault(sheet, set()).add((row, column))
    return cells


def _write_table_sheet(
    worksheet: Any,
    table: Table,
    *,
    sheet_code: str | None,
    sheet_label: str,
    open_key: str | None,
    reportable: dict[str | None, set[tuple[str, str]]],
    facts: pl.DataFrame | None,
    grey: Any,
    bold: Any,
) -> None:
    """Lay one table sheet out and, where given, fill its facts in."""
    open_axis = table.open_axis
    hint = f"a member of {open_axis.dimension}" if open_axis else ""
    worksheet.append([MARKER_TABLE, table.code, table.title])
    worksheet.append([MARKER_SHEET, sheet_code, sheet_label])
    worksheet.append([MARKER_OPEN_KEY, open_key, hint])
    worksheet.append([])
    columns = table.entry_columns
    worksheet.append([MARKER_ROW, _ROW_LABEL_HEADING, *(code for code, _label in columns)])
    worksheet.append([None, None, *(label for _code, label in columns)])
    for cell in worksheet[5]:
        cell.font = bold
    for marker_row in (1, 2, 3):
        worksheet.cell(row=marker_row, column=1).font = bold

    values = _fact_lookup(facts)
    column_index = {code: 3 + offset for offset, (code, _label) in enumerate(columns)}
    accepted = reportable.get(sheet_code, set())

    if table.open_rows:
        row_ids = sorted({row for row, _column in values}) if values else []
        for offset, row_id in enumerate(row_ids):
            worksheet.cell(row=7 + offset, column=1, value=row_id)
            for code, index in column_index.items():
                if (row_id, code) in values:
                    worksheet.cell(row=7 + offset, column=index, value=values[(row_id, code)])
    else:
        for offset, (row_code, row_label) in enumerate(table.rows):
            excel_row = 7 + offset
            worksheet.cell(row=excel_row, column=1, value=row_code)
            worksheet.cell(row=excel_row, column=2, value=row_label)
            for code, index in column_index.items():
                cell = worksheet.cell(row=excel_row, column=index)
                if (row_code, code) in values:
                    cell.value = values[(row_code, code)]
                if (row_code, code) not in accepted:
                    cell.fill = grey

    worksheet.freeze_panes = "C7"
    worksheet.column_dimensions["A"].width = 12
    worksheet.column_dimensions["B"].width = 48


def _fact_lookup(facts: pl.DataFrame | None) -> dict[tuple[str, str], float | str]:
    """``{(row, column): figure}`` for one worksheet's facts."""
    if facts is None or facts.is_empty():
        return {}
    return {
        (row, column): value if value is not None else text
        for row, column, value, text in facts.select(
            "row", "column", "value", "text_value"
        ).iter_rows()
        if row is not None
    }


def _worksheet_name(table: str, sheet: str | None, open_key: str | None, used: set[str]) -> str:
    """A worksheet name: unique, at most 31 characters, free of forbidden characters.

    The name is for the person reading the workbook. The reader never relies on
    it — the table, sheet and open key are read from the markers.
    """
    parts = [table]
    if sheet:
        parts.append(f"z{sheet}")
    if open_key:
        parts.append(open_key)
    base = _SHEET_NAME_INVALID.sub("_", " ".join(parts))[:_SHEET_NAME_MAX]
    name, suffix = base, 2
    while name in used:
        tail = f" ({suffix})"
        name = base[: _SHEET_NAME_MAX - len(tail)] + tail
        suffix += 1
    used.add(name)
    return name


def _load_workbook(path: Path) -> Any:
    """Open a workbook read-only, values only; ``ValueError`` when it is not one."""
    return load_workbook(path, needed_for=_NEEDED_FOR, command=_COMMAND)


def _openpyxl() -> Any:
    """Import openpyxl; ``MissingExtraError`` when the extra is not installed."""
    return import_openpyxl(needed_for=_NEEDED_FOR, command=_COMMAND)
