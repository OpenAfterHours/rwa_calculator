#!/usr/bin/env python3
"""
Release on merge: publish the package versions a merged release commit carries.

Pipeline position:
    scripts/deploy.py --pr (release commits on a branch, a pull request)
        -> review and merge into master
        -> .github/workflows/release-on-merge.yml -> THIS SCRIPT
        -> GitHub Release per package -> publish.yml on each new tag -> PyPI

Key responsibilities:
- Find every workspace package whose version at the merged commit is ready to
  release: no release tag on the remote, a promoted changelog section (deploy.py
  writes one for every release, so a stray version bump publishes nothing), and
  not on PyPI already. A release pushed the direct way (deploy.py pushes master
  and the tag together) is already tagged here and is left to the GitHub Release
  deploy.py creates next.
- Release them dependencies first, from the same notes deploy.py writes: create
  the tag and GitHub Release at the merged commit, then run publish.yml on the
  tag, and wait for the version on PyPI before releasing anything that depends
  on it.

A release created with the workflow's GITHUB_TOKEN does not fire
``release: published`` (GitHub starts no workflow from a GITHUB_TOKEN event
other than a dispatch), so publish.yml is dispatched on the tag explicitly. It
is still publish.yml that uploads, so the PyPI trusted publishers are unchanged.

Anything this cannot read (the remote's tags, PyPI) stops the run: unknown must
never read as "not released yet". A failure after a tag is created leaves that
release to be finished by hand; the printed commands say how.

Usage:
    python scripts/release_on_merge.py --sha <commit> [--dry-run]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# Make the sibling modules importable when this script is invoked directly.
sys.path.insert(0, str(Path(__file__).parent))

import deploy  # noqa: E402
from _deploy_changelog import extract_version_section  # noqa: E402

#: The workflow that uploads to PyPI, and the dispatch input that makes it publish
#: the tag it runs on (rather than upload to TestPyPI).
PUBLISH_WORKFLOW = "publish.yml"
PUBLISH_INPUT = "index=pypi"


@dataclass(frozen=True)
class PendingRelease:
    """One package version the merged commit carries and nothing has released yet."""

    name: str
    version: str

    @property
    def tag(self) -> str:
        """The release tag publish.yml reads to publish this package."""
        return deploy.package_tag(self.name, self.version)


def main(argv: list[str] | None = None) -> int:
    """Release every pending package at ``--sha``, dependencies first."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0].strip())
    parser.add_argument(
        "--sha",
        default=os.environ.get("GITHUB_SHA"),
        help="The merged commit to tag (default: $GITHUB_SHA)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Report what would be released")
    args = parser.parse_args(argv)

    pending = pending_releases()
    if pending is None:
        print("\nNothing was released: the release state could not be read.")
        return 1
    if not pending:
        print("Nothing to release: every package's version is already tagged or published.")
        return 0

    print(f"Releasing at {args.sha or '<no commit>'}, dependencies first:")
    for release in pending:
        print(f"  {release.name} {release.version} ({release.tag})")
    if args.dry_run:
        return 0
    if not args.sha:
        print("ERROR: no commit to tag; pass --sha or run inside GitHub Actions.")
        return 1

    for index, release in enumerate(pending):
        if not publish_release(release, args.sha):
            _report_unfinished(pending, index)
            return 1
        waiting = [
            later.name
            for later in pending[index + 1 :]
            if release.name in deploy.workspace_dependencies(later.name)
        ]
        if waiting and not deploy.wait_for_pypi(release.name, release.version):
            print(f"  {', '.join(waiting)} depend on it, so the release stops here.")
            _report_unfinished(pending, index + 1)
            return 1

    print("\nReleased:")
    for release in pending:
        print(f"  {release.name} {release.version}: https://pypi.org/project/{release.name}/")
    return 0


def pending_releases() -> list[PendingRelease] | None:
    """Every package ready to release at this checkout, in release order; None if unknown."""
    pending: list[PendingRelease] = []
    for name in deploy.release_order(deploy.workspace_packages()):
        release = PendingRelease(name=name, version=deploy.current_version_of(name))
        tagged = _remote_tag(release.tag)
        if tagged is None:
            print(f"ERROR: could not read {deploy.RELEASE_REMOTE}'s tags to check {release.tag}.")
            return None
        if tagged:
            continue
        if not _has_changelog_section(name, release.version):
            print(f"{name} {release.version}: untagged, but no changelog section; not a release.")
            continue
        published = deploy.published_versions(name)
        if published is None:
            print(f"ERROR: could not reach PyPI to check {name} {release.version}.")
            return None
        if release.version in published:
            print(f"{name} {release.version}: already on PyPI without a tag; not released again.")
            continue
        pending.append(release)
    return pending


def publish_release(release: PendingRelease, sha: str) -> bool:
    """Create ``release``'s tag and GitHub Release at ``sha``, then publish it from the tag."""
    member = deploy.MEMBER_RELEASES.get(release.name)
    notes = (
        deploy.write_member_release_notes(member, release.version)
        if member is not None
        else deploy.write_release_notes(release.version)
    )
    if not deploy.run_command(
        release_command(release.tag, sha, notes), f"Creating GitHub Release {release.tag}"
    ):
        return False
    return deploy.run_command(
        publish_command(release.tag), f"Running {PUBLISH_WORKFLOW} on {release.tag}"
    )


def release_command(tag: str, sha: str, notes_path: Path) -> list[str]:
    """The ``gh release create`` argv: the tag is created at ``sha`` with the release."""
    return [
        "gh",
        "release",
        "create",
        tag,
        "--target",
        sha,
        "--title",
        tag,
        "--notes-file",
        str(notes_path),
        "--generate-notes",
    ]


def publish_command(tag: str) -> list[str]:
    """The dispatch that makes publish.yml upload ``tag``'s package to PyPI."""
    return ["gh", "workflow", "run", PUBLISH_WORKFLOW, "--ref", tag, "-f", PUBLISH_INPUT]


def _remote_tag(tag: str) -> bool | None:
    """Whether the release remote carries ``tag``; None when the remote cannot be read."""
    result = subprocess.run(
        ["git", "ls-remote", "--tags", deploy.RELEASE_REMOTE, f"refs/tags/{tag}"],
        cwd=deploy.PROJECT_ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def _has_changelog_section(name: str, version: str) -> bool:
    """Whether ``name``'s changelog has the section deploy.py promotes for ``version``."""
    member = deploy.MEMBER_RELEASES.get(name)
    path = deploy.PROJECT_ROOT / member.changelog if member is not None else deploy.CHANGELOG_PATH
    if not path.exists():
        return False
    return extract_version_section(path.read_text(encoding="utf-8"), version) is not None


def _report_unfinished(pending: list[PendingRelease], stopped_at: int) -> None:
    """Name what is left, and the commands that finish it by hand, in order."""
    print("\nNot finished. To complete the release by hand, in this order:")
    for release in pending[stopped_at:]:
        print(f"  {release.name} {release.version}:")
        print(f"    if {release.tag} has no GitHub Release: gh release create {release.tag} ...")
        print(f"    then: {' '.join(publish_command(release.tag))}")


if __name__ == "__main__":
    sys.exit(main())
