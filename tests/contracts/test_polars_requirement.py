"""
Contract tests: the Polars range ``rwa-calc`` declares is the major its suite runs on.

Pipeline position:
    pyproject.toml [project].dependencies -> the published wheel's Requires-Dist
    -> the Polars a fresh ``pip install rwa-calc`` resolves to

Key responsibilities:
- An install can never resolve to a Polars major this repository has not run on.
  ``polars>=1.0.0`` was declared, with no upper bound, when Polars 2.0 was
  released. Every install after that day resolved to Polars 2, which no gate here
  had ever executed: the default engine of ``collect()`` had become the streaming
  engine (3.1x slower on the 10k benchmark), ``String -> Date`` casts had been
  removed (a parquet feed carrying its dates as text stopped the load), and a
  plan that reaches its file scans through about a thousand leaves never returned
  from the in-memory engine. The lock file kept every job here on 1.42, so all of
  it was green (docs/development/escape-log.md, 2026-12-03).
- The range admits the Polars the lock file installs, so the bound is a statement
  about what is tested and not a guess.

A new Polars major is adopted by running the suite on it and then widening the
range - see "Polars upgrades" in docs/architecture/pipeline-collect-barriers.md.

``rwa-filer`` declares its own range in its own ``pyproject.toml`` and is not
covered here: CI's ``rwa-filer (Polars floor)`` job runs its suite on the lowest
Polars it declares, and every other job runs it on the locked one.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import polars as pl
from packaging.requirements import Requirement
from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parents[2]


def _declared_polars() -> Requirement:
    """The one ``polars`` requirement in the root project's runtime dependencies."""
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    requirements = [Requirement(entry) for entry in project["dependencies"]]
    (polars,) = [r for r in requirements if r.name == "polars"]
    return polars


def test_the_installed_polars_is_inside_the_declared_range() -> None:
    declared = _declared_polars()

    assert declared.specifier.contains(pl.__version__), (
        f"the suite is running on Polars {pl.__version__}, which the declared range "
        f"'{declared}' does not admit"
    )


def test_the_next_polars_major_is_outside_the_declared_range() -> None:
    declared = _declared_polars()
    next_major = Version(pl.__version__).major + 1

    admitted = [
        candidate
        for candidate in (f"{next_major}.0.0", f"{next_major}.0.0rc1", f"{next_major}.5.0")
        if declared.specifier.contains(candidate, prereleases=True)
    ]

    assert not admitted, (
        f"'{declared}' admits Polars {admitted}: an install would resolve to a major "
        "this suite has never run on. Cap the range below it."
    )


def test_no_earlier_polars_major_is_inside_the_declared_range() -> None:
    declared = _declared_polars()
    installed_major = Version(pl.__version__).major

    admitted = [
        f"{major}.99.0"
        for major in range(installed_major)
        if declared.specifier.contains(f"{major}.99.0")
    ]

    assert not admitted, (
        f"'{declared}' admits Polars {admitted}: a major the suite no longer runs on."
    )
