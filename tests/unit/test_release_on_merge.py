"""
Unit tests for scripts/release_on_merge.py: the CI half of a release prepared as a PR.

Pipeline position:
    deploy.py --pr -> release pull request -> merge into master
        -> .github/workflows/release-on-merge.yml -> RELEASE_ON_MERGE
        -> GitHub Release + publish.yml run on each new tag -> PyPI

Key responsibilities:
- A package is released only when its version at the merged commit has no tag
  on the remote, has a promoted changelog section, and is not on PyPI already.
  A version deploy.py pushed with its tag (the direct release path) is left to
  the GitHub Release deploy.py creates; an accidental bump with no changelog
  section publishes nothing.
- Anything unknown (the remote or PyPI unreadable) stops the run: it must never
  read as "not released yet".
- Packages go dependencies first; a package something later depends on must be
  on PyPI before the next one starts.
- Each release is created at the merged commit with deploy.py's notes, then
  publish.yml is dispatched on the new tag. A failure stops before the next one.

The seams are ``release_on_merge._remote_tag``, ``release_on_merge._has_changelog_section``
and the ``deploy`` functions it calls; every test fakes them.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import deploy  # noqa: E402  # ty: ignore[unresolved-import]
import release_on_merge  # noqa: E402  # ty: ignore[unresolved-import]

SHA = "89383a26abab9b6f960aa28368403d312e8c4dca"
VERSIONS = {"rwa-filer": "0.1.13", "rwa-calc": "0.4.0"}
TAGS = {"rwa-filer": "rwa-filer-v0.1.13", "rwa-calc": "v0.4.0"}


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Both packages bumped and promoted, neither tagged nor on PyPI; mutate to vary."""
    state: dict[str, object] = {
        "tagged": set(),
        "promoted": {"rwa-filer", "rwa-calc"},
        "on_pypi": {"rwa-filer": ["0.1.12"], "rwa-calc": ["0.3.34"]},
        "remote_readable": True,
    }
    monkeypatch.setattr(deploy, "current_version_of", lambda name: VERSIONS[name])

    def remote_tag(tag: str) -> bool | None:
        if not state["remote_readable"]:
            return None
        return tag in state["tagged"]  # type: ignore[operator]

    monkeypatch.setattr(release_on_merge, "_remote_tag", remote_tag)
    monkeypatch.setattr(
        release_on_merge,
        "_has_changelog_section",
        lambda name, version: name in state["promoted"],  # type: ignore[operator]
    )
    monkeypatch.setattr(deploy, "_pypi_versions", lambda name: state["on_pypi"][name])  # type: ignore[index]
    return state


@pytest.fixture
def trace(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every command run and every PyPI wait, in order; each succeeds."""
    events: list[str] = []
    monkeypatch.setattr(
        deploy, "run_command", lambda cmd, desc: events.append(" ".join(cmd)) or True
    )
    monkeypatch.setattr(deploy, "write_release_notes", lambda version: Path("calc-notes.md"))
    monkeypatch.setattr(
        deploy, "write_member_release_notes", lambda member, version: Path("filer-notes.md")
    )
    monkeypatch.setattr(
        deploy, "wait_for_pypi", lambda name, version: events.append(f"wait {name}") or True
    )
    return events


class TestPendingReleases:
    def test_untagged_promoted_versions_are_pending_dependencies_first(self, world):
        # Act
        pending = release_on_merge.pending_releases()

        # Assert
        assert [(p.name, p.version, p.tag) for p in pending or []] == [
            ("rwa-filer", "0.1.13", TAGS["rwa-filer"]),
            ("rwa-calc", "0.4.0", TAGS["rwa-calc"]),
        ]

    def test_nothing_is_pending_when_every_version_is_tagged(self, world):
        # Arrange — the direct path: deploy.py pushed master and the tag together.
        world["tagged"] = set(TAGS.values())

        # Act / Assert
        assert release_on_merge.pending_releases() == []

    def test_a_bump_without_a_changelog_section_is_not_released(self, world):
        # Arrange
        world["promoted"] = {"rwa-filer"}

        # Act
        pending = release_on_merge.pending_releases()

        # Assert
        assert [p.name for p in pending or []] == ["rwa-filer"]

    def test_a_version_already_on_pypi_is_not_released_again(self, world):
        # Arrange
        world["on_pypi"] = {"rwa-filer": ["0.1.13"], "rwa-calc": ["0.3.34"]}

        # Act
        pending = release_on_merge.pending_releases()

        # Assert
        assert [p.name for p in pending or []] == ["rwa-calc"]

    def test_an_unreadable_remote_is_unknown_not_untagged(self, world):
        # Arrange
        world["remote_readable"] = False

        # Act / Assert
        assert release_on_merge.pending_releases() is None

    def test_an_unreachable_pypi_is_unknown_not_unpublished(self, world):
        # Arrange
        world["on_pypi"] = {"rwa-filer": None, "rwa-calc": ["0.3.34"]}

        # Act / Assert
        assert release_on_merge.pending_releases() is None


class TestReleaseRun:
    def test_each_release_is_created_at_the_merge_then_published_on_its_tag(self, world, trace):
        # Act
        rc = release_on_merge.main(["--sha", SHA])

        # Assert — rwa-calc depends on rwa-filer, so it waits for it on PyPI.
        assert rc == 0
        assert trace == [
            f"gh release create {TAGS['rwa-filer']} --target {SHA} --title {TAGS['rwa-filer']}"
            " --notes-file filer-notes.md --generate-notes",
            f"gh workflow run publish.yml --ref {TAGS['rwa-filer']} -f index=pypi",
            "wait rwa-filer",
            f"gh release create {TAGS['rwa-calc']} --target {SHA} --title {TAGS['rwa-calc']}"
            " --notes-file calc-notes.md --generate-notes",
            f"gh workflow run publish.yml --ref {TAGS['rwa-calc']} -f index=pypi",
        ]

    def test_a_package_nothing_later_depends_on_is_not_waited_for(self, world, trace):
        # Arrange
        world["promoted"] = {"rwa-filer"}

        # Act
        release_on_merge.main(["--sha", SHA])

        # Assert
        assert not [event for event in trace if event.startswith("wait")]

    def test_a_failed_release_stops_before_the_next_package(self, world, monkeypatch):
        # Arrange
        ran: list[str] = []
        monkeypatch.setattr(
            deploy, "run_command", lambda cmd, desc: ran.append(" ".join(cmd)) and False
        )
        monkeypatch.setattr(deploy, "write_member_release_notes", lambda m, v: Path("n.md"))

        # Act
        rc = release_on_merge.main(["--sha", SHA])

        # Assert
        assert rc == 1
        assert len(ran) == 1
        assert ran[0].startswith(f"gh release create {TAGS['rwa-filer']}")

    def test_an_unknown_state_releases_nothing(self, world, trace):
        # Arrange
        world["remote_readable"] = False

        # Act
        rc = release_on_merge.main(["--sha", SHA])

        # Assert
        assert rc == 1
        assert trace == []

    def test_nothing_pending_is_success_and_runs_nothing(self, world, trace):
        # Arrange
        world["tagged"] = set(TAGS.values())

        # Act / Assert
        assert release_on_merge.main(["--sha", SHA]) == 0
        assert trace == []

    def test_dry_run_runs_nothing(self, world, trace):
        # Act / Assert
        assert release_on_merge.main(["--sha", SHA, "--dry-run"]) == 0
        assert trace == []


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
