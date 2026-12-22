"""How ready a return is: the headline of the File page and the steps before a build."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from compare_builders import geographical_csv
from dash_builders import CLEAN_CSV, DOUBTFUL_CSV, HEADER, mistyped_csv
from rwa_filer.dash.readiness import readiness
from rwa_filer.workflow.triage import KIND_CHECK, KIND_CORRECT, KIND_RECHECK

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.dash import Workspace
    from rwa_filer.dash.readiness import Readiness


def _of(workspace: Workspace, tmp_path: Path, facts: str) -> tuple[Readiness, bool]:
    path = tmp_path / "facts.csv"
    path.write_text(facts)
    opened = workspace.open(path, HEADER)
    found = workspace.triage(opened)
    return readiness(opened.validation, found), opened.validation.is_submittable


def test_a_return_with_a_wrong_figure_starts_with_correcting_it(
    workspace: Workspace, tmp_path: Path
) -> None:
    ready, submittable = _of(workspace, tmp_path, mistyped_csv())

    correct = ready.steps[1]
    assert not submittable
    assert ready.headline == "Not ready to file yet"
    assert ready.lead.startswith("There is one figure to correct first.")
    assert (correct.done, correct.kind, correct.text) == (False, KIND_CORRECT, "1 figure left")


def test_a_break_with_no_figure_named_is_still_something_to_do(
    workspace: Workspace, tmp_path: Path
) -> None:
    facts = geographical_csv(overlaid={("FR", "0010"): 7_000.0})

    ready, _ = _of(workspace, tmp_path, facts)

    assert (ready.steps[1].done, ready.steps[1].kind) == (False, KIND_CHECK)


def test_a_figure_that_looks_wrong_is_named_and_does_not_block(
    workspace: Workspace, tmp_path: Path
) -> None:
    ready, submittable = _of(workspace, tmp_path, DOUBTFUL_CSV)

    correct = ready.steps[1]
    assert submittable
    assert ready.headline == "Ready to file"
    assert "One thing looks wrong, so check it first." in ready.lead
    assert (correct.done, correct.kind, correct.text) == (
        False,
        KIND_RECHECK,
        "1 to double-check",
    )


@pytest.mark.parametrize("facts", [CLEAN_CSV, mistyped_csv(), geographical_csv(), DOUBTFUL_CSV])
def test_the_headline_is_the_verdict_and_never_kinder(
    workspace: Workspace, tmp_path: Path, facts: str
) -> None:
    ready, submittable = _of(workspace, tmp_path, facts)

    assert (ready.headline == "Ready to file") is submittable


def test_a_return_that_breaks_nothing_has_every_step_done(
    workspace: Workspace, tmp_path: Path
) -> None:
    ready, _ = _of(workspace, tmp_path, CLEAN_CSV)

    assert all(step.done for step in ready.steps)
    # One figure runs few of the rules, and the page says so rather than calling it clean.
    assert "Some rules did not run" in ready.lead
