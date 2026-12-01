"""Reporting checks must consume the current run's portfolio calculations and propagate failure."""

from __future__ import annotations

import re

import pytest
from tests.contracts._ci_workflow import WORKFLOW_PATH, gate_wiring_problems, job_block


@pytest.mark.parametrize(
    ("job", "gate"),
    [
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
        "RESULT: ${{ needs.reporting-observations.outputs.upload }}",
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
    check = "python scripts/reporting_ci.py --check numbers --output-dir ci-reporting"
    assert not gate_wiring_problems("reporting-observations", re.compile(re.escape(check)))
    assert "name: Reporting Numbers" in block
    assert "upload: ${{ steps.observations.outcome }}" in block
    assert block.index("id: observations") < block.index("actions/upload-artifact@v4")
    assert block.index("actions/upload-artifact@v4") < block.index(check)
    assert "if-no-files-found: error" in block
    assert "actions/download-artifact" not in block
