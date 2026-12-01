"""Reporting checks must consume the current run's portfolio calculations and propagate failure."""

from __future__ import annotations

import re

import pytest
from tests.contracts._ci_workflow import WORKFLOW_PATH, gate_wiring_problems, job_block


@pytest.mark.parametrize(
    ("job", "gate"),
    [
        ("reporting-numbers", "numbers"),
        ("template-coverage", "template"),
        ("filing-mapping", "filing"),
        ("coverage-ratchet", "coverage"),
    ],
)
def test_current_observations_are_required(job: str, gate: str) -> None:
    command = re.compile(rf"scripts/reporting_ci\.py --check {gate} --output-dir ci-reporting")
    assert not gate_wiring_problems(job, command)
    block = job_block(WORKFLOW_PATH.read_text(), job)
    assert block is not None
    for line in (
        "needs: reporting-observations",
        "if: ${{ !cancelled() }}",
        "RESULT: ${{ needs.reporting-observations.result }}",
        'run: test "$RESULT" = success',
        "uses: actions/download-artifact@v4",
        "name: reporting-observations",
        "path: ci-reporting",
    ):
        assert line in {text.strip().removeprefix("- ") for text in block.splitlines()}


def test_current_tree_produces_the_observations() -> None:
    command = re.compile(r"scripts/reporting_ci\.py --output-dir ci-reporting --workers [1-9]")
    assert not gate_wiring_problems("reporting-observations", command)
    block = job_block(WORKFLOW_PATH.read_text(), "reporting-observations")
    assert block is not None
    assert "actions/upload-artifact@v4" in block
    assert "if-no-files-found: error" in block
    assert "actions/download-artifact" not in block
