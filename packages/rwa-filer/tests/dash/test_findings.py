"""The breaks in words: entries, comparisons, and what the filter box suggests."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

import pytest

from compare_builders import geographical_csv
from dash_builders import CLEAN_CSV, HEADER, MISTYPED_CELL, mistyped_csv
from rwa_filer.dash.findings import Findings
from rwa_filer.validate import structure
from rwa_filer.workflow.triage import KIND_CHECK, KIND_CORRECT, KIND_RECHECK
from rwa_filer.xbrl import filing_rules, reader

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.dash import OpenedReturn, Workspace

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


# =============================================================================
# One thing to do
# =============================================================================


def test_a_figure_to_correct_says_what_it_is_and_what_the_checks_point_to(
    findings: Findings,
) -> None:
    entry = findings.entry(findings.triage.groups[0])

    assert entry.kind == KIND_CORRECT
    assert entry.title == "Risk-weighted exposure amount, Corporates"
    assert entry.template == "OF 07.00 Credit risk: standardised"
    assert entry.place == "Row 0010, column 0220: Total exposures"
    assert (entry.value, entry.expected) == ("410,000", "500,000")
    assert f"all {entry.breaks} breaks here clear" in entry.advice


def test_a_break_with_no_figure_behind_it_asks_to_be_looked_into(
    workspace: Workspace, tmp_path: Path
) -> None:
    facts = geographical_csv(overlaid={("FR", "0010"): 7_000.0})
    findings = _opened(workspace, tmp_path, facts)

    entry = findings.entry(findings.triage.of_kind(KIND_CHECK)[0])

    assert (entry.value, entry.expected) == ("", "")
    assert "this check alone cannot say which" in entry.advice


def test_a_finding_that_blocks_nothing_asks_to_be_checked_and_says_how_many_cells(
    workspace: Workspace, doubtful: OpenedReturn
) -> None:
    findings = Findings(doubtful, workspace.triage(doubtful))

    entry = findings.entry(findings.triage.of_kind(KIND_RECHECK)[0])

    assert entry.title == "Percentages that may be 100 times too large"
    assert entry.template == "C 34.01 Size of the derivative business"
    assert (entry.extent, entry.status) == ("1 cell", "Warning")
    assert "45% is reported as 0.45" in entry.advice


def test_a_date_outside_the_release_is_not_told_to_be_kept(
    workspace: Workspace, clean_csv: Path
) -> None:
    """It blocks no build, and a file against the wrong release is still refused."""
    early = replace(HEADER, reference_date=date(2020, 3, 31))
    opened = workspace.open(clean_csv, early, taxonomy="4.1.1")
    findings = Findings(opened, workspace.triage(opened))

    entry = findings.entry(findings.triage.of_kind(KIND_RECHECK)[0])

    assert (entry.template, entry.extent) == ("", "")
    assert "the release in force on that date" in entry.advice


@pytest.mark.parametrize(
    "code",
    sorted(
        value
        for module in (structure, reader, filing_rules)
        for name, value in vars(module).items()
        if name.startswith("FINDING_")
    ),
)
def test_every_finding_about_a_return_has_a_title(findings: Findings, code: str) -> None:
    assert findings.rule_name(code) != code


# =============================================================================
# One comparison
# =============================================================================


def test_a_comparison_shows_both_sides_and_how_far_apart_they_are(findings: Findings) -> None:
    item = next(item for item in findings.triage.breaks if item.rule_id == "boe_b0713")

    shown = findings.comparison(item, [RWEA])

    assert shown.relation == "should equal"
    assert [(term.caption, term.value) for term in shown.left.terms] == [
        ("Total (SA exposures)", "500,000")
    ]
    assert [(term.value, term.marked) for term in shown.right.terms] == [("410,000", True)]
    assert shown.off == "Off by 90,000"


def test_cells_with_the_same_name_are_told_apart_by_their_codes(
    workspace: Workspace, tmp_path: Path
) -> None:
    """OF 08.01's shares of the RWEA have names that read the same once cut to fit."""
    facts = (
        "table,sheet,row,column,value\n"
        "OF08.01.01.01,0002,0010,0251,100\n"
        "OF08.01.01.01,0002,0010,0252,100\n"
        "OF08.01.01.01,0002,0010,0253,100\n"
        "OF08.01.01.01,0002,0010,0254,100\n"
        "OF08.01.01.01,0002,0010,0260,999000\n"
    )
    findings = _opened(workspace, tmp_path, facts)
    item = next(item for item in findings.triage.breaks if item.rule_id == "boe_b0751")

    captions = [term.caption for term in findings.comparison(item).right.terms]

    assert len(captions) == 4
    assert len(set(captions)) == len(captions)


def test_every_cell_of_a_break_can_be_told_from_the_others(
    workspace: Workspace, broken: OpenedReturn, findings: Findings
) -> None:
    both = (findings, Findings(broken, workspace.triage(broken)))

    for found in both:
        for item in found.triage.breaks:
            shown = found.comparison(item)
            terms = (*shown.left.terms, *shown.right.terms)
            assert len({(term.caption, term.cell) for term in terms}) == len(
                {term.caption for term in terms}
            )


# =============================================================================
# What the filter box suggests
# =============================================================================


def test_nothing_typed_suggests_the_rules_and_cells_with_the_most_breaks(
    findings: Findings,
) -> None:
    suggested = findings.suggest("", findings.triage)

    assert suggested.rules
    assert suggested.cells[0].selection.cell == RWEA


@pytest.mark.parametrize(
    "words",
    [
        "0010 0220 corporates",
        "row 0010 column 0220 corporates",
        "r0010, c0220 0008",
        "410,000",
        "410000",
        "OF 07.00 corporates 0220",
        "of07.00.01.01 0008 0220",
        "risk-weighted 410",
    ],
)
def test_a_cell_is_found_by_its_address_its_name_or_what_it_holds(
    findings: Findings, words: str
) -> None:
    suggested = findings.suggest(words, findings.triage)

    assert suggested.cells[0].selection.cell == RWEA


@pytest.mark.parametrize("words", ["boe_b0713", "b0713", "BOE_B0713", "class sheets", "OF 07.00"])
def test_a_rule_is_found_by_its_code_its_name_or_its_template(
    findings: Findings, words: str
) -> None:
    suggested = findings.suggest(words, findings.triage)

    assert "boe_b0713" in {item.selection.rule for item in suggested.rules}


def test_a_whole_rule_code_comes_before_the_codes_that_start_with_it(
    workspace: Workspace, tmp_path: Path
) -> None:
    """Enter takes the first suggestion: typing a code in full must go to that rule."""
    findings = _opened(workspace, tmp_path, mistyped_csv({MISTYPED_CELL: -1}))
    codes = {item.rule_id for item in findings.triage.breaks}

    for code in codes:
        first = findings.suggest(code, findings.triage).first
        assert first is not None
        assert first.selection.rule == code


def test_only_what_breaks_is_suggested(
    workspace: Workspace, tmp_path: Path, findings: Findings
) -> None:
    clean = _opened(workspace, tmp_path, CLEAN_CSV)

    assert clean.suggest("", clean.triage).first is None
    assert findings.suggest("no such words", findings.triage).first is None
