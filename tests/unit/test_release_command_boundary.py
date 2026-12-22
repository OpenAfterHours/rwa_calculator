"""Exercise the deployment command boundary without invoking Git, gh or uv."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import deploy  # noqa: E402
import release_on_merge  # noqa: E402


@pytest.fixture
def invoke(monkeypatch):
    runner = Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(deploy.subprocess, "run", runner)
    return runner


def test_release_commands_keep_their_argument_boundaries(monkeypatch, tmp_path, invoke):
    root = tmp_path / "checkout with spaces"
    monkeypatch.setattr(deploy, "PROJECT_ROOT", root)
    tag = "rwa-filer-v1.2.3"
    notes = root / "dist" / f"release_notes_{tag}.md"
    member = deploy.MEMBER_RELEASES["rwa-filer"]
    wheel = root / member.dist_dir / "rwa_filer-1.2.3-py3-none-any.whl"
    commands = [
        ["git", "add", *deploy.GIT_STAGE_FILES],
        ["git", "add", *member.stage_files],
        ["git", "commit", "-m", "Release with spaces and punctuation: v1.2.3"],
        ["git", "tag", "-a", tag, "-m", "Release rwa-filer 1.2.3"],
        ["git", "push", "--atomic", "origin", "release/next-1.2", f"refs/tags/{tag}"],
        ["git", "push", "-u", "origin", "release/next-1.2"],
        deploy.github_release_command(tag, notes),
        release_on_merge.release_command(tag, "a" * 40, notes),
        release_on_merge.publish_command(tag),
        ["gh", "workflow", "run", "docs.yml", "-f", f"published_tag={tag}"],
        list(deploy.ROOT_TEST_COMMAND),
        list(member.test_command),
        list(member.build_command),
        list(member.check_command),
        deploy.wheel_install_command(deploy.ROOT_PACKAGE),
        deploy.wheel_install_command(member.name),
        ["uv", "sync"],
        ["uv", "lock"],
        ["uv", "build"],
        ["uv", "publish"],
        ["uv", "publish", str(wheel)],
    ]
    rebuilt_git_commands = [
        ("git", "add", "--", *deploy.GIT_STAGE_FILES),
        ("git", "add", "--", *member.stage_files),
        ("git", "commit", "--message=Release with spaces and punctuation: v1.2.3"),
        ("git", "tag", "-a", "--message=Release rwa-filer 1.2.3", "--", tag),
        ("git", "push", "--atomic", "--", "origin", "release/next-1.2", f"refs/tags/{tag}"),
        ("git", "push", "-u", "--", "origin", "release/next-1.2"),
    ]
    for index, command in enumerate(commands):
        expected = (
            rebuilt_git_commands[index] if index < len(rebuilt_git_commands) else tuple(command)
        )
        assert deploy.run_command(command, "Test release")
        invoke.assert_called_once_with(
            expected, shell=False, cwd=root, capture_output=True, text=True
        )
        invoke.reset_mock()


@pytest.mark.parametrize(
    "command",
    [
        [],
        ["python", "--version"],
        ["git", "push", "-u", "other-remote", "release/next"],
        ["git", "push", "-u", "origin", "--help"],
        ["git", "tag", "-a", "v1.2.3\n", "-m", "Release"],
        ["git", "add", "README.md"],
        ["gh", "workflow", "run", "other.yml", "--ref", "v1.2.3", "-f", "index=pypi"],
        ["uv", "run", "python", "scripts/other.py"],
        ["uv", "publish", "--help"],
        ["uv", "publish", "dist/other.whl"],
    ],
)
def test_refused_commands_do_not_reach_subprocess(command, invoke):
    assert not deploy.run_command(command, "Test refusal")
    invoke.assert_not_called()


def test_release_requires_exact_target_and_generated_notes(monkeypatch, tmp_path, invoke):
    monkeypatch.setattr(deploy, "PROJECT_ROOT", tmp_path)
    tag = "v1.2.3"
    notes = tmp_path / "dist" / f"release_notes_{tag}.md"
    assert not deploy.run_command(release_on_merge.release_command(tag, "master", notes), "Test")
    assert not deploy.run_command(deploy.github_release_command(tag, tmp_path / "other.md"), "Test")
    invoke.assert_not_called()
