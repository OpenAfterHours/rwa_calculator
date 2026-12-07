"""
Contract tests: the version stamps deploy.py writes are the ones publish.yml checks.

Pipeline position:
    scripts/deploy.py (VERSION_FILES, MemberRelease.version_files) -> release commit
    -> .github/workflows/publish.yml (version-consistency step) -> PyPI

Key responsibilities:
- Every version file deploy.py stamps still carries a stamp its pattern finds.
  deploy.py only warns when a pattern finds nothing, so a stamp removed from a
  page goes unnoticed until publish.yml compares the release tag against it and
  refuses to upload. The 2026-12-05 docs reorganisation removed the
  ``docs/overview.md`` and ``docs/overrides/main.html`` stamps; the 0.4.0
  publish would have failed on both.
- publish.yml checks exactly the files deploy.py stamps, for every package. A
  file it checks that deploy.py does not stamp fails every release; a file
  deploy.py stamps that it does not check can ship with a wrong version.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import deploy  # noqa: E402  # ty: ignore[unresolved-import]

PUBLISH_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "publish.yml"

#: Every package's stamped files: ``{package: {path: pattern}}``.
STAMPS: dict[str, dict[str, str]] = {
    deploy.ROOT_PACKAGE: deploy.VERSION_FILES,
    **{name: member.version_files for name, member in deploy.MEMBER_RELEASES.items()},
}

_READ_PATH = re.compile(r"=\$\(grep\b[^\n]*?\s(?P<path>[\w./-]+\.(?:toml|py|md|html))\s*\|")


@pytest.mark.parametrize(
    ("path", "pattern"),
    [(path, pattern) for stamps in STAMPS.values() for path, pattern in stamps.items()],
)
def test_every_stamped_file_still_carries_its_version(path: str, pattern: str) -> None:
    # Arrange
    text = (REPO_ROOT / path).read_text(encoding="utf-8")

    # Act / Assert
    assert re.search(pattern, text), (
        f"{path} no longer carries a version stamp matching {pattern!r}: deploy.py would "
        "leave it unbumped. Restore the stamp, or drop the file from deploy.py and from "
        "publish.yml's version check together."
    )


@pytest.mark.parametrize("package", sorted(STAMPS))
def test_publish_checks_exactly_the_files_deploy_stamps(package: str) -> None:
    # Arrange
    step = _version_check_step(package)

    # Act
    checked = {match.group("path") for match in _READ_PATH.finditer(step)}

    # Assert
    assert checked == set(STAMPS[package])


def _version_check_step(package: str) -> str:
    """The run script of publish.yml's version-consistency step for ``package``."""
    workflow = PUBLISH_WORKFLOW.read_text(encoding="utf-8")
    header = f"- name: Validate version consistency ({package})"
    start = workflow.find(header)
    assert start != -1, f"publish.yml has no step named {header!r}"
    end = workflow.find("\n      - ", start + len(header))
    return workflow[start : end if end != -1 else len(workflow)]
