"""The filter every view shares: what an address asks for, and what it lets through."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dash_builders import MISTYPED_CELL
from rwa_filer.dash.selection import Selection, read_cell, write_cell
from rwa_filer.workflow.triage import KIND_CORRECT, KIND_EXPLAIN

if TYPE_CHECKING:
    from rwa_filer.dash import OpenedReturn, Workspace

_TABLE, _SHEET, _ROW, _COLUMN = MISTYPED_CELL
RWEA = (_TABLE, _SHEET, None, _ROW, _COLUMN)


@pytest.mark.parametrize(
    "cell",
    [
        pytest.param(RWEA, id="a sheet"),
        pytest.param(("OF02.00.01.01", None, None, "0010", "0010"), id="no sheet"),
        pytest.param(("OF09.01.01.01", None, "GB", "0170", "0010"), id="an open key"),
        pytest.param(("OF08.02.01.01", "0012", None, "Grade 1, UK & EU", "0010"), id="a grade"),
    ],
)
def test_a_cell_goes_into_an_address_and_comes_back(
    cell: tuple[str, str | None, str | None, str, str],
) -> None:
    assert read_cell(write_cell(cell)) == cell


@pytest.mark.parametrize("text", ["", "OF07.00.01.01", "a~b~c~d", "~0008~~0010~0220", "a~b~c~~e"])
def test_an_address_that_names_no_cell_is_no_filter(text: str) -> None:
    selection = Selection.read({"cell": text, "kind": "made-up"})

    assert not selection.active
    assert selection.params == {}


def test_a_cell_and_a_rule_are_alternatives() -> None:
    selection = Selection.read({"cell": write_cell(RWEA), "rule": "boe_b0713"})

    assert (selection.cell, selection.rule) == (RWEA, "")


def test_a_filter_is_kept_by_the_links_it_writes() -> None:
    given = {"rule": "boe_b0713", "kind": KIND_CORRECT}

    assert Selection.read(given).params == given


def test_no_filter_shows_every_break(workspace: Workspace, mistyped: OpenedReturn) -> None:
    found = workspace.triage(mistyped)

    assert Selection().apply(found) is found


def test_a_rule_lets_only_its_own_breaks_through(
    workspace: Workspace, mistyped: OpenedReturn
) -> None:
    found = workspace.triage(mistyped)

    shown = Selection(rule="boe_b0713").apply(found)

    assert {item.rule_id for item in shown.breaks} == {"boe_b0713"}
    assert len(shown.breaks) == sum(item.rule_id == "boe_b0713" for item in found.breaks)


def test_a_cell_lets_through_the_breaks_that_read_it(
    workspace: Workspace, mistyped: OpenedReturn
) -> None:
    """The exposure is read by some of the breaks; the figure to correct by all of them."""
    found = workspace.triage(mistyped)
    ecai = (_TABLE, _SHEET, None, _ROW, "0230")

    shown = Selection(cell=ecai).apply(found)

    assert 0 < len(shown.breaks) < len(found.breaks)
    assert set(shown.breaks) == {item for item in found.breaks if item.reads(ecai)}
    assert Selection(cell=RWEA).apply(found).breaks == found.breaks


def test_a_kind_lets_through_its_groups(workspace: Workspace, mistyped: OpenedReturn) -> None:
    found = workspace.triage(mistyped)

    assert Selection(kind=KIND_CORRECT).apply(found).breaks == found.breaks
    assert Selection(kind=KIND_EXPLAIN).apply(found).breaks == ()
