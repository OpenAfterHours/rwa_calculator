"""Only reuse successful push checks with equivalent code and a retained benchmark artifact."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from scripts import ci_push_evidence


@pytest.fixture
def proof(monkeypatch, tmp_path):
    output = tmp_path / "output"
    output.touch()
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_REPOSITORY", "bank/rwa")
    monkeypatch.setenv("PR_HEAD_SHA", "head")
    monkeypatch.setenv("PR_HEAD_REF", "feature")
    trees = Mock(return_value="tree\ntree\n")
    monkeypatch.setattr(ci_push_evidence.subprocess, "check_output", trees)
    job = {"name": "Tests", "conclusion": "success"}
    artifact = {"name": "benchmark-results", "expired": False}
    run = {
        "id": 123,
        "html_url": "push-run",
        "event": "push",
        "conclusion": "success",
        "head_sha": "head",
        "head_branch": "feature",
        "head_repository": {"full_name": "bank/rwa"},
    }
    api = Mock(
        side_effect=[
            {"workflow_runs": [run]},
            {"jobs": [job, {"name": "Benchmarks", "conclusion": "success"}]},
            {"artifacts": [artifact]},
        ]
    )
    monkeypatch.setattr(ci_push_evidence, "api", api)
    return SimpleNamespace(output=output, trees=trees, api=api, job=job, artifact=artifact, run=run)


def test_successful_push_on_same_tree_reuses_actual_run(proof):
    ci_push_evidence.main()
    assert proof.output.read_text() == "run_id=123\n"


def test_merge_changes_require_an_independent_run(proof):
    proof.trees.return_value = "merge-tree\nhead-tree\n"
    ci_push_evidence.main()
    assert not proof.output.read_text()
    proof.api.assert_not_called()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("event", "pull_request"),
        ("conclusion", "cancelled"),
        ("head_sha", "older"),
        ("head_branch", "other"),
        ("head_repository", {"full_name": "fork/rwa"}),
    ],
)
def test_inexact_push_cannot_satisfy_the_pr(proof, field, value):
    proof.run[field] = value
    ci_push_evidence.main()
    assert not proof.output.read_text()


def test_skipped_test_job_does_not_count_as_success(proof):
    proof.job["conclusion"] = "skipped"
    ci_push_evidence.main()
    assert not proof.output.read_text()


def test_expired_artifact_reruns_benchmarks(proof):
    proof.artifact["expired"] = True
    ci_push_evidence.main()
    assert not proof.output.read_text()


def test_inaccessible_actions_metadata_runs_independently(proof):
    proof.api.side_effect = OSError("unavailable")
    ci_push_evidence.main()
    assert not proof.output.read_text()
