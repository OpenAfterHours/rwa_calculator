"""The map: every reported sheet to its shape, the breaks on it, and what it leaves out."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from compare_builders import country_codes, geographical_csv
from dash_builders import HEADER, MISTYPED_CELL, mistyped_csv
from rwa_filer.dash import return_map as module
from rwa_filer.dash.findings import Findings
from rwa_filer.dash.return_map import SHEETS_DRAWN, return_map
from rwa_filer.dash.selection import Selection

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.dash import OpenedReturn, Workspace
    from rwa_filer.dash.return_map import MapSheet, ReturnMap

_TABLE, _SHEET, _ROW, _COLUMN = MISTYPED_CELL
RWEA = (_TABLE, _SHEET, None, _ROW, _COLUMN)


@pytest.fixture
def findings(workspace: Workspace, mistyped: OpenedReturn) -> Findings:
    return Findings(mistyped, workspace.triage(mistyped))


def _opened(workspace: Workspace, tmp_path: Path, facts: str) -> Findings:
    path = tmp_path / "facts.csv"
    path.write_text(facts)
    opened = workspace.open(path, HEADER)
    return Findings(opened, workspace.triage(opened))


def _sheets(drawn: ReturnMap) -> list[MapSheet]:
    return [
        sheet
        for family in drawn.families
        for template in family.templates
        for sheet in template.sheets
    ]


def test_the_map_draws_the_sheets_the_return_reports_and_no_others(
    workspace: Workspace, broken: OpenedReturn
) -> None:
    """A break reads the total sheet, which this return leaves out: nothing to see there."""
    findings = Findings(broken, workspace.triage(broken))
    read = set(findings.triage.sheets())

    drawn = return_map(findings, findings.triage)

    reported = set(broken.ret.facts.select("table", "sheet", "open_key").iter_rows())
    assert read - reported, "a break must read a sheet the return does not report"
    assert {(item.table, item.sheet, item.open_key) for item in _sheets(drawn)} == reported


def test_a_sheet_left_out_with_a_figure_to_report_is_drawn(
    workspace: Workspace, tmp_path: Path
) -> None:
    """The total sheet has every figure but one, and the class sheet none: its place is shown."""
    lines = mistyped_csv({MISTYPED_CELL: 500_000}).splitlines()
    facts = "\n".join(line for line in lines if not line.startswith(f"{_TABLE},{_SHEET},"))
    findings = _opened(workspace, tmp_path, facts + "\n")
    figures = {cell[:3] for cell in findings.triage.figures}

    drawn = return_map(findings, findings.triage)

    assert figures <= {(item.table, item.sheet, item.open_key) for item in _sheets(drawn)}


def test_a_marked_cell_filters_to_itself(findings: Findings) -> None:
    drawn = return_map(findings, findings.triage)

    marks = [mark for sheet in _sheets(drawn) for mark in sheet.marks]
    figures = [mark for mark in marks if mark.figure]
    assert [mark.selection for mark in figures] == [Selection(cell=RWEA)]
    assert all(mark.x >= 0 and mark.y >= 0 for mark in marks)


def test_every_mark_lies_inside_its_sheet(findings: Findings) -> None:
    for sheet in _sheets(return_map(findings, findings.triage)):
        for mark in sheet.marks:
            assert mark.x + mark.width <= sheet.width
            assert mark.y + mark.height <= sheet.height


def test_a_line_joins_two_cells_that_are_drawn(findings: Findings) -> None:
    drawn = return_map(findings, findings.triage)

    keys = {mark.key for sheet in _sheets(drawn) for mark in sheet.marks}
    assert drawn.lines
    assert {end for line in drawn.lines for end in (line.start, line.end)} <= keys
    assert all(line.start != line.end for line in drawn.lines)


def test_picking_breaks_out_lights_their_cells_alone(findings: Findings) -> None:
    item = next(item for item in findings.triage.breaks if item.rule_id == "boe_b0713")

    drawn = return_map(findings, findings.triage, [item])

    lit = {mark.selection.cell for sheet in _sheets(drawn) for mark in sheet.marks if mark.lit}
    assert drawn.focused
    assert lit == {("OF07.00.01.01", "0001", None, _ROW, _COLUMN), RWEA}


def test_a_filter_leaves_the_other_breaks_off_the_map(findings: Findings) -> None:
    shown = Selection(rule="boe_b0703").apply(findings.triage)

    drawn = return_map(findings, shown)

    assert sum(sheet.breaks for sheet in _sheets(drawn)) == len(shown.breaks)


def test_a_return_of_many_countries_draws_the_broken_sheets_and_counts_the_rest(
    workspace: Workspace, tmp_path: Path
) -> None:
    countries = country_codes(40)
    broken = countries[-1]
    facts = geographical_csv(countries, overlaid={(broken, "0010"): 7_000.0})
    findings = _opened(workspace, tmp_path, facts)

    drawn = return_map(findings, findings.triage)

    template = drawn.families[0].templates[0]
    assert len(template.sheets) == SHEETS_DRAWN
    # The forty countries and the all-countries sheet.
    assert template.left_out == len(countries) + 1 - SHEETS_DRAWN
    assert broken in {sheet.open_key for sheet in template.sheets if sheet.breaks}


def test_a_long_table_says_how_many_of_its_rows_are_not_drawn(
    findings: Findings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "ROWS_DRAWN", 10)

    drawn = return_map(findings, findings.triage)

    corporates = next(sheet for sheet in _sheets(drawn) if sheet.sheet == _SHEET)
    rows = len(findings.opened.pack.tables[_TABLE].rows)
    assert corporates.rows_left_out == rows - 10
    assert any(mark.figure for mark in corporates.marks), "the marked row must be among those kept"
