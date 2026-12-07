"""
Unit tests for ``scripts/deploy.py --pr``: preparing a release as a pull request.

Pipeline position:
    scripts/deploy.py --pr
        -> PR PRE-FLIGHT -> tests -> bump -> build -> COMMIT (no tag)
        -> PUSH THE BRANCH -> OPEN THE PULL REQUEST
    -> merge -> .github/workflows/release-on-merge.yml tags, releases, publishes

Why this exists: a cloud session can push only its own branch and cannot create
a GitHub Release, and master takes changes only through a reviewed pull request.
So such a session prepares the release on its branch and the merge publishes it.

Key responsibilities:
- ``--pr`` never pushes master, never tags, never creates a release and never
  uploads; the flags that would ask it to are refused together with it.
- Its pre-flight refuses, before the tests: master itself, a detached HEAD, a
  branch that does not contain the latest master, a release tag already on the
  remote, and a ``gh`` that cannot reach the API.
- Every package's release is committed without a tag; then the branch is pushed
  once and one pull request into master is opened for the whole plan.

The seams are ``deploy._git``, ``deploy._gh`` and ``deploy.run_command``.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import deploy  # noqa: E402  # ty: ignore[unresolved-import]

BRANCH = "release/0.4.0"
PLAN = [
    deploy.PlannedRelease(name="rwa-filer", current="0.1.12", new="0.1.13"),
    deploy.PlannedRelease(name="rwa-calc", current="0.3.34", new="0.4.0"),
]


def _args(**overrides: object) -> argparse.Namespace:
    base: dict[str, object] = {
        "version": "0.4.0",
        "bump": None,
        "package": "rwa-calc",
        "set_version": [],
        "publish": False,
        "dry_run": False,
        "skip_tests": True,
        "no_git": False,
        "no_push": False,
        "no_github_release": False,
        "yes": True,
        "skip_filer_check": False,
        "pr": True,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def _done(stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, "")


class TestPrFlags:
    def test_the_parser_accepts_pr(self):
        assert deploy.build_parser().parse_args(["--pr", "0.4.0"]).pr is True

    @pytest.mark.parametrize("flag", ["publish", "no_git", "no_push", "no_github_release"])
    def test_a_flag_that_contradicts_pr_is_refused(self, flag):
        assert deploy.pr_flag_conflicts(_args(**{flag: True}))

    def test_pr_alone_conflicts_with_nothing(self):
        assert deploy.pr_flag_conflicts(_args()) == []

    def test_pr_never_pushes_or_releases_from_a_package_flow(self):
        # Act
        args = _args()

        # Assert — the branch is pushed once, at the end, by open_release_pr.
        assert deploy.wants_push(args) is False
        assert deploy.wants_github_release(args) is False
        assert deploy.irreversible_steps(args, "v0.4.0") == []


class TestCommitWithoutTag:
    def test_the_release_is_committed_and_not_tagged(self, monkeypatch, tmp_path):
        # Arrange
        ran: list[list[str]] = []
        monkeypatch.setattr(deploy, "PROJECT_ROOT", tmp_path)
        (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
        monkeypatch.setattr(deploy, "run_command", lambda cmd, desc: ran.append(cmd) or True)

        # Act
        ok = deploy.commit_release(["pyproject.toml", "missing.md"], "chore(release): x")

        # Assert
        assert ok is True
        assert ran == [
            ["git", "add", "pyproject.toml"],
            ["git", "commit", "-m", "chore(release): x"],
        ]


class TestPrPreflight:
    @pytest.fixture
    def remote(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
        """A healthy remote; mutate to break one thing at a time."""
        state: dict[str, object] = {"tags": set(), "contains_master": True, "gh_ok": True}

        def git(*args: str) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("ls-remote", "--tags"):
                tag = args[3].removeprefix("refs/tags/")
                return _done(f"abc\trefs/tags/{tag}\n" if tag in state["tags"] else "")  # type: ignore[operator]
            if args[:2] == ("merge-base", "--is-ancestor"):
                upstream = args[2]
                if upstream == f"{deploy.RELEASE_REMOTE}/{deploy.RELEASE_BASE_BRANCH}":
                    return _done(returncode=0 if state["contains_master"] else 1)
                return _done()
            return _done()

        monkeypatch.setattr(deploy, "_git", git)
        monkeypatch.setattr(deploy, "_gh", lambda *a: _done(returncode=0 if state["gh_ok"] else 1))
        return state

    def test_a_ready_branch_passes(self, remote):
        assert deploy.check_pr_preflight(BRANCH, ["v0.4.0"]) is True

    def test_master_itself_is_refused(self, remote, capsys):
        assert deploy.check_pr_preflight(deploy.RELEASE_BASE_BRANCH, ["v0.4.0"]) is False
        assert "another branch" in capsys.readouterr().out

    def test_a_detached_head_is_refused(self, remote):
        assert deploy.check_pr_preflight(None, ["v0.4.0"]) is False

    def test_a_branch_without_the_latest_master_is_refused(self, remote, capsys):
        # Arrange
        remote["contains_master"] = False

        # Act / Assert
        assert deploy.check_pr_preflight(BRANCH, ["v0.4.0"]) is False
        assert "does not contain" in capsys.readouterr().out

    def test_a_tag_already_on_the_remote_is_refused(self, remote):
        # Arrange
        remote["tags"] = {"v0.4.0"}

        # Act / Assert
        assert deploy.check_pr_preflight(BRANCH, ["rwa-filer-v0.1.13", "v0.4.0"]) is False

    def test_a_gh_that_cannot_reach_the_api_is_refused(self, remote):
        # Arrange
        remote["gh_ok"] = False

        # Act / Assert
        assert deploy.check_pr_preflight(BRANCH, ["v0.4.0"]) is False


class TestOpenReleasePr:
    @pytest.fixture
    def calls(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[list[str]]:
        made: list[list[str]] = []
        monkeypatch.setattr(deploy, "PROJECT_ROOT", tmp_path)
        monkeypatch.setattr(deploy, "current_branch", lambda: BRANCH)
        monkeypatch.setattr(deploy, "run_command", lambda cmd, desc: made.append(cmd) or True)

        def gh(*args: str) -> subprocess.CompletedProcess[str]:
            made.append(["gh", *args])
            return _done("https://github.com/OpenAfterHours/rwa_calculator/pull/999\n")

        monkeypatch.setattr(deploy, "_gh", gh)
        return made

    def test_the_branch_is_pushed_then_one_pull_request_into_master_is_opened(self, calls):
        # Act
        ok = deploy.open_release_pr(PLAN, tested=True)

        # Assert
        assert ok is True
        assert calls[0] == ["git", "push", "-u", deploy.RELEASE_REMOTE, BRANCH]
        request = calls[1]
        assert request[:5] == ["gh", "api", f"repos/{deploy.REPOSITORY}/pulls", "-X", "POST"]
        assert f"head={BRANCH}" in request
        assert f"base={deploy.RELEASE_BASE_BRANCH}" in request
        assert "title=Release rwa-filer 0.1.13 and rwa-calc 0.4.0" in request
        assert len(calls) == 2

    def test_the_body_says_the_merge_publishes_and_names_every_tag(self, calls, tmp_path):
        # Act
        deploy.open_release_pr(PLAN, tested=False)

        # Assert
        body = (tmp_path / "dist" / "release_pr_body.md").read_text(encoding="utf-8")
        assert "Merging this pull request publishes" in body
        assert "`rwa-filer-v0.1.13`" in body and "`v0.4.0`" in body
        assert "--skip-tests" in body, "an untested release must say CI is its test run"

    def test_a_failed_push_opens_no_pull_request(self, monkeypatch, calls):
        # Arrange
        monkeypatch.setattr(deploy, "run_command", lambda cmd, desc: calls.append(cmd) and False)

        # Act / Assert
        assert deploy.open_release_pr(PLAN, tested=True) is False
        assert [call[0] for call in calls] == ["git"]


class TestPrReleaseFlow:
    def test_all_commits_every_package_untagged_then_opens_one_pull_request(self, monkeypatch):
        # Arrange
        events: list[str] = []
        monkeypatch.setattr(deploy, "plan_all_releases", lambda args: PLAN)
        monkeypatch.setattr(deploy, "check_dependents_admit", lambda name, version: True)
        monkeypatch.setattr(deploy, "current_branch", lambda: BRANCH)
        monkeypatch.setattr(
            deploy, "check_pr_preflight", lambda b, tags: events.append("preflight") or True
        )
        monkeypatch.setattr(deploy, "update_member_files", lambda m, v: True)
        monkeypatch.setattr(deploy, "build_member", lambda m: True)
        monkeypatch.setattr(deploy, "write_member_release_notes", lambda m, v: Path("n.md"))
        monkeypatch.setattr(deploy, "update_versioned_files", lambda n, c: None)
        monkeypatch.setattr(deploy, "build_release", lambda n: True)
        monkeypatch.setattr(deploy, "write_release_notes", lambda n: Path("n.md"))
        monkeypatch.setattr(
            deploy, "commit_release", lambda files, message: events.append(message) or True
        )
        monkeypatch.setattr(deploy, "commit_and_tag", lambda n: events.append("TAGGED") or True)
        monkeypatch.setattr(
            deploy, "commit_and_tag_member", lambda m, v: events.append("TAGGED") or True
        )
        monkeypatch.setattr(deploy, "push_release", lambda b, t: events.append("PUSHED") or True)
        monkeypatch.setattr(deploy, "wait_for_pypi", lambda n, v: events.append("WAITED") or True)
        monkeypatch.setattr(
            deploy, "open_release_pr", lambda plan, tested: events.append("pr") or True
        )

        # Act
        rc = deploy.main_all(_args(package="all", version=None))

        # Assert
        assert rc == 0
        assert events == [
            "preflight",
            "chore(release): bump rwa-filer to 0.1.13",
            "chore(release): bump version to 0.4.0",
            "pr",
        ]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
