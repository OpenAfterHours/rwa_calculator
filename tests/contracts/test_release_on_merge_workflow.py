"""
Contract tests: a merged release pull request publishes, through publish.yml.

Pipeline position:
    scripts/deploy.py --pr -> review and merge into master
        -> .github/workflows/release-on-merge.yml (scripts/release_on_merge.py)
        -> .github/workflows/publish.yml, dispatched on each new tag -> PyPI

Key responsibilities:
- release-on-merge.yml runs on a push to the release base branch (and by hand),
  never on a pull request; may create releases and dispatch workflows; never
  runs two at once or cancels one mid-release; and is not disabled.
- It runs scripts/release_on_merge.py against the pushed commit.
- publish.yml accepts exactly the dispatch release_on_merge.py sends, publishes
  from such a dispatch only on a tag, and routes a release and that dispatch to
  its PyPI job through ONE output, so the two paths cannot drift apart. A
  release created with GITHUB_TOKEN starts no workflow, so without that
  dispatch a merged release would be tagged and never uploaded.
"""

from __future__ import annotations

import re
import sys

from tests.contracts._ci_workflow import (
    JOB_CONDITIONAL,
    REPO_ROOT,
    job_block,
    run_commands,
    without_comments,
)

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import deploy  # noqa: E402  # ty: ignore[unresolved-import]
import release_on_merge  # noqa: E402  # ty: ignore[unresolved-import]

WORKFLOWS = REPO_ROOT / ".github" / "workflows"
RELEASE_ON_MERGE = without_comments((WORKFLOWS / "release-on-merge.yml").read_text())
PUBLISH = without_comments((WORKFLOWS / release_on_merge.PUBLISH_WORKFLOW).read_text())


def _triggers(workflow: str) -> str:
    """The workflow's ``on:`` block."""
    match = re.search(r"^on:\n(?P<body>(?:[ \t]+.*\n|\n)+)", workflow, re.MULTILINE)
    assert match, "the workflow has no `on:` block"
    return match.group("body")


class TestReleaseOnMerge:
    def test_it_runs_on_a_push_to_the_base_branch_and_by_hand_only(self) -> None:
        # Act
        triggers = _triggers(RELEASE_ON_MERGE)

        # Assert
        assert re.findall(r"^  (\w+):", triggers, re.MULTILINE) == ["push", "workflow_dispatch"]
        assert re.search(
            rf"branches:\s*\[\s*{re.escape(deploy.RELEASE_BASE_BRANCH)}\s*\]", triggers
        )

    def test_its_job_may_release_and_dispatch_and_is_not_disabled(self) -> None:
        # Arrange
        job = job_block(RELEASE_ON_MERGE, "release")

        # Assert
        assert job is not None, "release-on-merge.yml has no `release` job"
        assert re.search(r"^\s+contents: write\s*$", job, re.MULTILINE)
        assert re.search(r"^\s+actions: write\s*$", job, re.MULTILINE)
        assert "continue-on-error" not in job
        assert not JOB_CONDITIONAL.search(job)

    def test_it_runs_the_release_script_on_the_pushed_commit(self) -> None:
        # Arrange
        job = job_block(RELEASE_ON_MERGE, "release") or ""

        # Act
        commands = run_commands(job)

        # Assert
        assert any(
            "scripts/release_on_merge.py" in command
            and re.search(r"--sha\s+\S*GITHUB_SHA", command)
            for command in commands
        ), commands

    def test_two_runs_never_overlap_and_none_is_cancelled_mid_release(self) -> None:
        assert re.search(r"^concurrency:", RELEASE_ON_MERGE, re.MULTILINE)
        assert "cancel-in-progress: false" in RELEASE_ON_MERGE


class TestPublishAcceptsTheDispatch:
    def test_the_dispatch_input_the_script_sends_exists(self) -> None:
        # Arrange
        name, _, value = release_on_merge.PUBLISH_INPUT.partition("=")
        inputs = _triggers(PUBLISH).split("workflow_dispatch:", 1)[1]

        # Act
        block = re.search(rf"^ {{6}}{name}:\n(?P<body>(?: {{8,}}.*\n)+)", inputs, re.MULTILINE)

        # Assert
        assert block, f"publish.yml's workflow_dispatch has no `{name}` input"
        assert re.search(rf"^\s+- {value}\s*$", block.group("body"), re.MULTILINE)

    def test_a_pypi_dispatch_publishes_only_from_a_tag(self) -> None:
        # Arrange
        build = job_block(PUBLISH, "build") or ""

        # Act / Assert — the select step refuses any other ref before building.
        assert re.search(r'"\$GITHUB_REF_TYPE"\s*!=\s*"tag"', build)

    def test_release_and_dispatch_reach_pypi_through_one_output(self) -> None:
        # Arrange
        build = job_block(PUBLISH, "build") or ""
        pypi = job_block(PUBLISH, "publish-pypi") or ""
        testpypi = job_block(PUBLISH, "publish-testpypi") or ""

        # Assert
        assert re.search(r"^\s+release: \$\{\{ steps\.select\.outputs\.release \}\}", build, re.M)
        assert re.search(r"^\s+if: needs\.build\.outputs\.release == 'true'\s*$", pypi, re.M)
        assert "needs.build.outputs.release != 'true'" in testpypi
