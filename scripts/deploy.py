#!/usr/bin/env python3
"""
Deployment script for the workspace's packages (rwa-calc, and rwa-filer).

The repository is a uv workspace that releases its packages on their own
versions. Without ``--package`` this script releases ``rwa-calc``, exactly as it
always has; ``--package rwa-filer`` releases the workspace member instead — its
own version files, its own changelog, tags prefixed ``rwa-filer-v`` and its own
build directory (see ``MEMBER_RELEASES`` and ``run_member_release``).
``--package all`` releases every package, one after another, in dependency order
(see ``main_all`` and ``run_all_release``).

RELEASE ORDER: rwa-calc declares ``rwa-filer>=A,<B`` and resolves it from PyPI
once installed, so an rwa-calc release that needs a new rwa-filer must come
AFTER that rwa-filer version is published. ``--package all`` derives that order
from each package's declared dependencies and waits for each published version
to appear on PyPI before it releases anything that depends on it.

For rwa-calc, automates version updates, the release commit, tag and push, and
PyPI publishing:
1. Checks the remote state the final push needs (fails fast, before the tests)
2. Runs the test suite
3. Updates version in pyproject.toml and __init__.py
4. Updates changelog with new version section
5. Regenerates generated docs pages (citation matrix from @cites; module dependency graph via curfew)
6. Syncs uv.lock
7. Builds the package and checks the distribution metadata
8. Commits the version bump and creates a git tag
9. Pushes the branch and the release tag to origin in one atomic push
10. Creates the GitHub Release from the promoted changelog section (cut to fit a
    release body, with a link to the full changelog, when it is too long). This is what
    publishes: `.github/workflows/publish.yml` runs on a published release and
    uploads the version to PyPI
11. Or, with `--publish`, uploads to PyPI from this machine instead. Both
    production paths queue the Pages rebuild once the package and tag are public.

After it runs, the release is on the remote and publish.yml is uploading it.
The irreversible steps (the GitHub Release, or a local upload) are named up
front and confirmed interactively unless `--yes` is passed.

RELEASE AS A PULL REQUEST (`--pr`): where the default branch takes changes only
through a reviewed pull request, or the session cannot create GitHub Releases (a
Claude Code cloud session can do neither), steps 8-10 become: commit WITHOUT a
tag, push the current branch, and open one pull request into the default branch.
Merging it publishes: `.github/workflows/release-on-merge.yml` runs
`scripts/release_on_merge.py`, which tags the merge commit, creates each GitHub
Release and runs publish.yml on the tag, dependencies first.

Usage:
    python scripts/deploy.py 0.1.4
    python scripts/deploy.py 0.1.4 --yes
    python scripts/deploy.py 0.1.4 --no-github-release
    python scripts/deploy.py 0.1.4 --no-push
    python scripts/deploy.py --bump patch
    python scripts/deploy.py --bump minor --publish
    python scripts/deploy.py --package rwa-filer 0.1.0
    python scripts/deploy.py --package rwa-filer --bump minor --dry-run
    python scripts/deploy.py --package all --set-version rwa-filer=0.1.0 --set-version rwa-calc=0.3.35
    python scripts/deploy.py --package all --bump patch --dry-run
    python scripts/deploy.py --package all --set-version rwa-calc=0.4.0 --pr
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path

# Make the sibling helper importable when this script is invoked directly.
sys.path.insert(0, str(Path(__file__).parent))

from _deploy_changelog import (  # noqa: E402
    extract_version_section,
    fit_release_notes,
    promote_unreleased,
    update_version_table,
)
from _validate import validate_semver  # noqa: E402

# Project root (parent of scripts directory)
PROJECT_ROOT = Path(__file__).parent.parent

# Files that need version updates. publish.yml's version check reads exactly these
# (tests/contracts/test_release_version_stamps.py). The docs carry no stamp: the
# published site takes its version from the release it is built for.
VERSION_FILES = {
    "pyproject.toml": r'version = "(\d+\.\d+\.\d+)"',
    "src/rwa_calc/__init__.py": r'__version__ = "(\d+\.\d+\.\d+)"',
}

CHANGELOG_PATH = PROJECT_ROOT / "docs" / "appendix" / "changelog.md"

# Remote the release commit and tag are pushed to. Every clone has `origin`, and
# on this project it points at OpenAfterHours/rwa_calculator.
RELEASE_REMOTE = "origin"

# The GitHub repository releases are published from: where the full changelog is
# linked from release notes that had to be cut short, and where `--pr` opens the
# release pull request.
REPOSITORY = "OpenAfterHours/rwa_calculator"
REPOSITORY_URL = f"https://github.com/{REPOSITORY}"

# The branch a release lands on. `--pr` refuses to run on it and opens the release
# pull request into it; release-on-merge.yml publishes what is merged into it.
RELEASE_BASE_BRANCH = "master"

# Files to stage in the release commit. Versioned files + changelog + the lockfile
# touched by `uv sync`. Listed explicitly to avoid accidentally sweeping in untracked
# scratch files via `git add -A`.
GIT_STAGE_FILES = [
    *VERSION_FILES.keys(),
    "docs/appendix/changelog.md",
    "docs/development/citation-matrix.md",
    "tests/contracts/data/citation_snapshot.json",
    "docs/development/module-dependencies.md",
    # Version-stamped: these embed `Package version` / `package_version`, so a
    # bump alone makes them stale and their freshness contract tests fail.
    "docs/data-model/regulatory-tables.md",
    "docs/development/confidence-matrix.md",
    "tests/contracts/data/confidence_snapshot.json",
    "uv.lock",
]


@dataclass(frozen=True)
class MemberRelease:
    """Everything that differs when releasing a workspace member instead of rwa-calc.

    A member release is deliberately a SMALLER flow than the root one: there is
    no docs version table and no generated citation/confidence pages, because
    neither describes the member.

    Attributes:
        name: The distribution name, as passed to ``uv build --package``.
        pyproject: The member's own ``pyproject.toml``: where its dependencies
            on other workspace packages are read from.
        tag_prefix: Prepended to the version to form the release tag. It is what
            ``.github/workflows/publish.yml`` reads to decide which package a
            release publishes, so it must stay in step with that file.
        version_files: ``{path: regex}`` — each regex's group 1 is the version.
        changelog: The member's own changelog (``[Unreleased]`` promotion).
        dist_dir: Where the member builds. Never ``dist/`` itself: a local
            ``uv publish`` of rwa-calc globs that directory.
        test_command: The member's suite, run before anything is changed.
        build_command: Builds this member alone into ``dist_dir``.
        check_command: The distribution gate, pointed at ``dist_dir``.
    """

    name: str
    pyproject: str
    tag_prefix: str
    version_files: dict[str, str]
    changelog: str
    dist_dir: str
    test_command: tuple[str, ...]
    build_command: tuple[str, ...]
    check_command: tuple[str, ...]

    def tag(self, version: str) -> str:
        """The release tag for ``version`` (e.g. ``rwa-filer-v0.1.0``)."""
        return f"{self.tag_prefix}{version}"

    @property
    def stage_files(self) -> list[str]:
        """Files the release commit carries: the bump, the changelog, the lockfile."""
        return [*self.version_files, self.changelog, "uv.lock"]


#: Workspace members this script can release, by distribution name. A literal
#: table on purpose: ``--package`` selects from its keys via ``choices=``, so no
#: operator string ever builds a path (arch_check check 19).
MEMBER_RELEASES: dict[str, MemberRelease] = {
    "rwa-filer": MemberRelease(
        name="rwa-filer",
        pyproject="packages/rwa-filer/pyproject.toml",
        tag_prefix="rwa-filer-v",
        version_files={
            "packages/rwa-filer/pyproject.toml": r'(?m)^version = "(\d+\.\d+\.\d+)"',
            "packages/rwa-filer/src/rwa_filer/__init__.py": r'__version__ = "(\d+\.\d+\.\d+)"',
        },
        changelog="packages/rwa-filer/CHANGELOG.md",
        dist_dir="dist/rwa-filer",
        test_command=("uv", "run", "pytest", "packages/rwa-filer", "-q"),
        build_command=("uv", "build", "--package", "rwa-filer", "-o", "dist/rwa-filer"),
        check_command=(
            "uv",
            "run",
            "python",
            "scripts/check_distribution.py",
            "--package",
            "rwa-filer",
        ),
    ),
}

#: The root project's name, and the default for ``--package``.
ROOT_PACKAGE = "rwa-calc"
#: The root project's own ``pyproject.toml``.
ROOT_PYPROJECT = "pyproject.toml"
#: The root project's suite, run before an rwa-calc release changes anything.
ROOT_TEST_COMMAND = ("uv", "run", "pytest", "-x", "-q")
#: The clean-install gate, completed with ``--package <name>`` by
#: ``wheel_install_command``. Every release runs it after its build: no other step
#: installs the wheel, and every rwa-calc release from 0.2.24 to 0.3.34 passed the
#: suite and the metadata gate while unable to import ``rwa_calc.api`` from a clean
#: install (escape log, 2026-11-14).
WHEEL_INSTALL_COMMAND = ("uv", "run", "python", "scripts/check_wheel_install.py", "--package")
#: Every release mode refuses to push from a detached HEAD.
DETACHED_HEAD_ERROR = "\nERROR: HEAD is detached. Check out the release branch and re-run."
#: How much of a failed step's stdout ``run_command`` shows: its last lines, where
#: pytest puts the failures and its short summary. stderr is shown in full.
FAILURE_STDOUT_TAIL_LINES = 40

#: The ``--package`` value that releases every workspace package, in dependency
#: order. Adding a package to ``MEMBER_RELEASES`` adds it to this release.
ALL_PACKAGES = "all"

#: How long ``--package all`` waits for a published version to show on PyPI
#: before it releases the packages that depend on it. publish.yml normally takes
#: a few minutes; the margin covers a queued runner and PyPI's CDN.
PYPI_WAIT_TIMEOUT_SECONDS = 30 * 60
#: How often PyPI is asked while waiting.
PYPI_POLL_INTERVAL_SECONDS = 30


def get_current_version() -> str:
    """Get current version from pyproject.toml."""
    pyproject = PROJECT_ROOT / "pyproject.toml"
    content = pyproject.read_text(encoding="utf-8")
    match = re.search(r'version = "(\d+\.\d+\.\d+)"', content)
    if not match:
        raise ValueError("Could not find version in pyproject.toml")
    return match.group(1)


def bump_version(current: str, bump_type: str) -> str:
    """Bump version based on type (major, minor, patch)."""
    major, minor, patch = map(int, current.split("."))

    if bump_type == "major":
        return f"{major + 1}.0.0"
    elif bump_type == "minor":
        return f"{major}.{minor + 1}.0"
    elif bump_type == "patch":
        return f"{major}.{minor}.{patch + 1}"
    else:
        raise ValueError(f"Unknown bump type: {bump_type}")


def update_version_in_file(file_path: Path, pattern: str, new_version: str) -> bool:
    """Update version in a single file."""
    if not file_path.exists():
        print(f"  WARNING: {file_path} not found, skipping")
        return False

    content = file_path.read_text(encoding="utf-8")

    # Find and replace version
    def replacer(match: re.Match) -> str:
        full_match = match.group(0)
        old_version = match.group(1)
        return full_match.replace(old_version, new_version)

    new_content, count = re.subn(pattern, replacer, content, count=1)

    if count == 0:
        print(f"  WARNING: Pattern not found in {file_path}")
        return False

    file_path.write_text(new_content, encoding="utf-8")
    print(f"  Updated {file_path.relative_to(PROJECT_ROOT)}")
    return True


def update_changelog(new_version: str, old_version: str) -> bool:
    """Promote [Unreleased] bullets into a new version section."""
    if not CHANGELOG_PATH.exists():
        print(f"  WARNING: {CHANGELOG_PATH} not found, skipping")
        return False

    content = CHANGELOG_PATH.read_text(encoding="utf-8")
    today = date.today().strftime("%Y-%m-%d")

    if f"## [{new_version}]" in content:
        print(f"  Changelog already has version {new_version}")
        return True

    new_content = promote_unreleased(content, new_version, today=today)
    new_content = update_version_table(new_content, new_version, old_version, today)

    if new_content == content:
        print("  WARNING: No changelog change made (no [Unreleased] block found)")
        return False

    CHANGELOG_PATH.write_text(new_content, encoding="utf-8")
    print(f"  Updated {CHANGELOG_PATH.relative_to(PROJECT_ROOT)}")
    return True


def git_tag_exists(tag: str) -> bool:
    """Return True if a git tag with this name already exists locally."""
    result = _git("tag", "--list", tag)
    return result.returncode == 0 and result.stdout.strip() == tag


def remote_tag_exists(tag: str) -> bool:
    """Return True if the release remote already carries this tag."""
    result = _git("ls-remote", "--tags", RELEASE_REMOTE, f"refs/tags/{tag}")
    return result.returncode == 0 and bool(result.stdout.strip())


def current_branch() -> str | None:
    """Return the checked-out branch name, or None on a detached HEAD."""
    result = _git("rev-parse", "--abbrev-ref", "HEAD")
    if result.returncode != 0:
        return None
    name = result.stdout.strip()
    return None if name == "HEAD" else name


def check_release_preflight(branch: str, tag: str, *, github_release: bool = False) -> bool:
    """Fail fast on any remote state the final push or release could not land on.

    Runs before the test suite, so a stale local branch, an already-published
    tag or a logged-out `gh` costs seconds rather than a full test run followed
    by a rejected push.
    """
    print(f"\nChecking {RELEASE_REMOTE} before releasing {tag} from {branch}...")

    if _git("remote", "get-url", RELEASE_REMOTE).returncode != 0:
        print(f"  ERROR: no '{RELEASE_REMOTE}' remote is configured.")
        print("  Pass --no-push to release without pushing.")
        return False

    if github_release and _gh("auth", "status").returncode != 0:
        print("  ERROR: `gh` is not installed or not logged in (run `gh auth login`).")
        print("  Pass --no-github-release to push without creating the GitHub release.")
        return False

    fetch = _git("fetch", "--quiet", RELEASE_REMOTE)
    if fetch.returncode != 0:
        print(f"  ERROR: git fetch {RELEASE_REMOTE} failed: {fetch.stderr.strip()}")
        return False

    if remote_tag_exists(tag):
        print(f"  ERROR: tag {tag} already exists on {RELEASE_REMOTE}. Pick a new version.")
        return False

    upstream = f"{RELEASE_REMOTE}/{branch}"
    if _git("rev-parse", "--verify", "--quiet", upstream).returncode != 0:
        print(f"  {upstream} does not exist yet; the push will create it")
        return True

    if _git("merge-base", "--is-ancestor", upstream, "HEAD").returncode != 0:
        print(f"  ERROR: {branch} is behind {upstream}; the push would be rejected.")
        print(f"  Run `git pull --ff-only {RELEASE_REMOTE} {branch}` and re-run.")
        return False

    print(f"  {branch} is up to date with {upstream}; tag {tag} is free")
    return True


# ── Release ordering: rwa-calc may not outrun the rwa-filer it depends on ────
#
# Inside this repository rwa-calc resolves rwa-filer from the workspace, so
# every gate passes whatever is on PyPI. An INSTALLED rwa-calc resolves the
# same requirement from PyPI — and if no published rwa-filer satisfies it, the
# release is uninstallable for everyone, with nothing in this repo to show for
# it. The only place that gap is visible is here, before the publish.

#: The workspace member rwa-calc depends on at runtime.
FILER_DISTRIBUTION = "rwa-filer"
#: PyPI's JSON API for a project: the authoritative list of published versions.
PYPI_JSON_URL = "https://pypi.org/pypi/{name}/json"
_REQUIREMENT_RE = re.compile(r'"(?P<name>[A-Za-z0-9_.-]+)\s*(?P<spec>[<>=!~][^";]*)"')
_CLAUSE_RE = re.compile(r"^(?P<op>>=|<=|==|>|<)\s*(?P<version>\d+(?:\.\d+)*)$")


def required_range(distribution: str) -> str | None:
    """The version range the root project declares for ``distribution``, if any."""
    content = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for match in _REQUIREMENT_RE.finditer(content):
        if match.group("name").lower().replace("_", "-") == distribution:
            return match.group("spec").strip()
    return None


def version_satisfies(version: str, spec: str) -> bool:
    """Whether a plain ``X.Y.Z`` version satisfies a comma-separated range.

    Supports the comparison operators this project's own requirement uses
    (``>=``, ``>``, ``<=``, ``<``, ``==``). A pre-release or otherwise
    non-numeric version never satisfies, and an operator outside that set makes
    the whole range unsatisfiable — failing closed, so an unreadable requirement
    blocks the release rather than waving it through.
    """
    if not re.fullmatch(r"\d+(?:\.\d+)*", version):
        return False
    candidate = _version_key(version)
    for clause in (part.strip() for part in spec.split(",") if part.strip()):
        match = _CLAUSE_RE.match(clause)
        if match is None:
            return False
        bound = _version_key(match.group("version"))
        op = match.group("op")
        holds = {
            ">=": candidate >= bound,
            ">": candidate > bound,
            "<=": candidate <= bound,
            "<": candidate < bound,
            "==": candidate == bound,
        }[op]
        if not holds:
            return False
    return True


def published_versions(distribution: str) -> list[str] | None:
    """Versions of ``distribution`` on PyPI; ``[]`` if the project does not exist.

    Returns None when PyPI could not be asked at all — which the caller must
    treat as "unknown", never as "published".
    """
    return _pypi_versions(distribution)


def check_filer_dependency_published() -> bool:
    """Refuse an rwa-calc publish until a satisfying rwa-filer is on PyPI."""
    spec = required_range(FILER_DISTRIBUTION)
    if spec is None:
        return True  # rwa-calc declares no such dependency: nothing to order

    print(f"\nChecking PyPI for a published {FILER_DISTRIBUTION} satisfying '{spec}'...")
    versions = published_versions(FILER_DISTRIBUTION)
    if versions is None:
        print(f"  ERROR: could not reach PyPI to confirm {FILER_DISTRIBUTION} is published.")
        print("  An rwa-calc release that names an unpublished rwa-filer cannot be installed.")
        print("  Re-run when PyPI is reachable, or pass --skip-filer-check if you have")
        print("  confirmed it by hand.")
        return False

    satisfying = sorted((v for v in versions if version_satisfies(v, spec)), key=_version_key)
    if satisfying:
        print(f"  {FILER_DISTRIBUTION} {satisfying[-1]} is published and satisfies '{spec}'")
        return True

    print(f"  ERROR: no published {FILER_DISTRIBUTION} satisfies '{spec}'.")
    print(
        f"  Published: {', '.join(versions) if versions else '(none - the project is not on PyPI)'}"
    )
    print("  Release rwa-filer first, wait for it to appear on PyPI, then re-run:")
    print("    python scripts/deploy.py --package rwa-filer <version>")
    return False


def _version_key(version: str) -> tuple[int, ...]:
    """A numeric sort/compare key for a plain dotted version.

    Trailing zeros are dropped so ``0.9`` and ``0.9.0`` compare EQUAL — as they
    are — rather than the longer tuple reading as the greater version.
    """
    parts = [int(part) for part in version.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def _pypi_versions(distribution: str) -> list[str] | None:
    """Ask PyPI's JSON API for a project's versions. The single network seam."""
    url = PYPI_JSON_URL.format(name=distribution)
    try:
        with urllib.request.urlopen(url, timeout=20) as response:  # noqa: S310 - fixed https URL
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        return [] if exc.code == 404 else None
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None
    return sorted(payload.get("releases", {}))


# ── The workspace graph: what "every package" is, and in which order ─────────
#
# Read from each package's own pyproject.toml rather than written down here, so
# a new dependency between workspace packages reorders `--package all` without
# anyone remembering to. The set of packages is `MEMBER_RELEASES` plus the root;
# tests/contracts/test_release_coverage.py fails when a workspace member exists
# that the release flow does not know about.

_REQUIREMENT_NAME_RE = re.compile(
    r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(?P<spec>[^;]*)"
)


def workspace_packages() -> list[str]:
    """Every package this script releases: the members, then the root."""
    return [*MEMBER_RELEASES, ROOT_PACKAGE]


def package_tag(name: str, version: str) -> str:
    """The release tag publish.yml reads to publish ``name`` at ``version``."""
    member = MEMBER_RELEASES.get(name)
    return member.tag(version) if member is not None else f"v{version}"


def current_version_of(name: str) -> str:
    """The version ``name`` is at in this checkout."""
    member = MEMBER_RELEASES.get(name)
    return get_member_version(member) if member is not None else get_current_version()


def workspace_dependencies(name: str) -> dict[str, str]:
    """The other workspace packages ``name`` requires once installed, with each range.

    Optional-dependency extras count: an extra that names a workspace package
    resolves it from PyPI exactly as a core dependency does. A package named in
    more than one place gets the ranges joined, which is how pip reads them.
    """
    member = MEMBER_RELEASES.get(name)
    pyproject = PROJECT_ROOT / (member.pyproject if member is not None else ROOT_PYPROJECT)
    project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
    requirements = list(project.get("dependencies", []))
    for extra in project.get("optional-dependencies", {}).values():
        requirements.extend(extra)

    others = set(workspace_packages()) - {name}
    found: dict[str, str] = {}
    for requirement in requirements:
        match = _REQUIREMENT_NAME_RE.match(requirement)
        if match is None:
            continue
        dependency = re.sub(r"[-_.]+", "-", match.group("name")).lower()
        if dependency in others:
            spec = match.group("spec").strip()
            found[dependency] = ",".join(part for part in (found.get(dependency), spec) if part)
    return found


def release_order(packages: list[str]) -> list[str]:
    """Order ``packages`` so each one follows every workspace package it depends on.

    Packages with nothing left to wait for keep their order in ``packages``, so
    the result is deterministic. A dependency cycle cannot be released in any
    order and is a programming error in the workspace, not a release failure.
    """
    pending = list(packages)
    ordered: list[str] = []
    while pending:
        ready = [name for name in pending if not set(workspace_dependencies(name)) & set(pending)]
        if not ready:
            raise ValueError(f"workspace dependency cycle among: {', '.join(pending)}")
        ordered.extend(ready)
        pending = [name for name in pending if name not in ready]
    return ordered


def dependents_rejecting(name: str, new_version: str) -> list[tuple[str, str]]:
    """The workspace packages whose declared range for ``name`` excludes ``new_version``."""
    rejecting: list[tuple[str, str]] = []
    for other in workspace_packages():
        spec = workspace_dependencies(other).get(name)
        if spec is not None and not version_satisfies(new_version, spec):
            rejecting.append((other, spec))
    return rejecting


def check_dependents_admit(name: str, new_version: str) -> bool:
    """Refuse a version the rest of the workspace has not declared it accepts.

    Nothing else catches this. ``uv lock`` takes a workspace member at whatever
    version it is, range or no range, so every test in this repository runs the
    dependent against the NEW version — while an installed copy, resolving the
    unchanged range from PyPI, gets an OLD one. The dependent would ship tested
    against code its users never receive. Widening the range is the explicit,
    reviewed edit that makes the two agree.
    """
    rejecting = dependents_rejecting(name, new_version)
    for other, spec in rejecting:
        print(f"  ERROR: {other} requires '{name}{spec}', which excludes {name} {new_version}.")
        print(f"  Widen that range in {other}'s pyproject.toml first, then re-run.")
    return not rejecting


def wait_for_pypi(
    name: str,
    version: str,
    *,
    timeout: float = PYPI_WAIT_TIMEOUT_SECONDS,
    interval: float = PYPI_POLL_INTERVAL_SECONDS,
) -> bool:
    """Block until ``name`` ``version`` is listed on PyPI, or ``timeout`` seconds pass.

    PyPI being unreachable on one poll is not a verdict; only the deadline is.
    """
    print(f"\nWaiting for {name} {version} on PyPI (up to {timeout / 60:.0f} min)...")
    deadline = _clock() + timeout
    while True:
        versions = _pypi_versions(name)
        if versions is not None and version in versions:
            print(f"  {name} {version} is on PyPI")
            return True
        if _clock() >= deadline:
            print(f"  ERROR: {name} {version} was not on PyPI after {timeout / 60:.0f} min.")
            return False
        _sleep(interval)


def _clock() -> float:
    """Monotonic seconds. A seam, so the PyPI wait can be tested without waiting."""
    return time.monotonic()


def _sleep(seconds: float) -> None:
    """Sleep between PyPI polls. A seam, like ``_clock``."""
    time.sleep(seconds)


def commit_and_tag(new_version: str) -> bool:
    """Stage release files, commit, and create an annotated tag."""
    tag = f"v{new_version}"
    if git_tag_exists(tag):
        print(f"  ERROR: tag {tag} already exists. Aborting before commit.")
        return False

    if not commit_release(GIT_STAGE_FILES, root_commit_message(new_version)):
        return False

    return run_command(
        ["git", "tag", "-a", tag, "-m", f"Release {tag}"],
        f"Creating tag {tag}",
    )


def commit_release(files: list[str], message: str) -> bool:
    """Stage the release files that exist and commit them. Tagging is the caller's call."""
    existing = [f for f in files if (PROJECT_ROOT / f).exists()]
    if not run_command(["git", "add", *existing], "Staging release files"):
        return False
    return run_command(["git", "commit", "-m", message], "Committing release")


def root_commit_message(new_version: str) -> str:
    """The rwa-calc release commit's message."""
    return f"chore(release): bump version to {new_version}"


def push_release(branch: str, tag: str) -> bool:
    """Push the release commit and its tag together: both land, or neither does.

    The tag is named explicitly rather than pushed with `--tags`, which would
    sweep every stray local tag onto the remote with it.
    """
    push_cmd = ["git", "push", "--atomic", RELEASE_REMOTE, branch, f"refs/tags/{tag}"]
    if run_command(push_cmd, f"Pushing {branch} and {tag} to {RELEASE_REMOTE}"):
        return True

    print("\nPush failed. The release commit and tag exist locally and were left alone.")
    print("Resolve the remote state, then push by hand:")
    print(f"  {' '.join(push_cmd)}")
    return False


def release_notes_path(version: str) -> Path:
    """Where the GitHub Release notes for a version are written: beside the build."""
    return PROJECT_ROOT / "dist" / f"release_notes_v{version}.md"


def write_release_notes(new_version: str) -> Path:
    """Write the promoted changelog section for this version as the release notes.

    GitHub appends its own generated notes (the merged-PR list and the compare
    link) below a supplied body, so the release page carries both. A section too
    long to leave room for them is cut short and links to the full changelog.
    """
    section = None
    if CHANGELOG_PATH.exists():
        content = CHANGELOG_PATH.read_text(encoding="utf-8")
        section = extract_version_section(content, new_version)
    if section is None:
        section = f"Version bump to {new_version}. See docs/appendix/changelog.md."
    changelog = CHANGELOG_PATH.relative_to(PROJECT_ROOT).as_posix()
    section = fit_release_notes(section, changelog_url(f"v{new_version}", changelog))

    path = release_notes_path(new_version)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(section + "\n", encoding="utf-8")
    print(f"\nRelease notes written to {path.relative_to(PROJECT_ROOT)}")
    return path


def changelog_url(tag: str, changelog: str) -> str:
    """The web address of a changelog file as it stands at a release tag."""
    return f"{REPOSITORY_URL}/blob/{tag}/{changelog}"


def github_release_command(tag: str, notes_path: Path) -> list[str]:
    """The `gh release create` argv for a tag that is already on the remote."""
    return [
        "gh",
        "release",
        "create",
        tag,
        "--verify-tag",
        "--title",
        tag,
        "--notes-file",
        str(notes_path),
        "--generate-notes",
    ]


def create_github_release(tag: str, notes_path: Path) -> bool:
    """Create the GitHub Release for a pushed tag. This is the PyPI publish.

    `.github/workflows/publish.yml` runs on the `release: published` event, so
    this step, not the tag push, is the point of no return for a version.
    `--verify-tag` refuses if the tag is not on the remote, so a release can
    never be created for a tag the push step did not land.
    """
    cmd = github_release_command(tag, notes_path)
    if run_command(cmd, f"Creating GitHub release {tag}"):
        return True

    print(f"\nGitHub release creation failed. {tag} is pushed; nothing was reset.")
    print("Create the release by hand (this is what triggers the PyPI publish workflow):")
    print(f"  {' '.join(cmd)}")
    return False


def _release_tag_is_valid(tag: str) -> bool:
    return any(
        re.fullmatch(re.escape(prefix) + r"[0-9]+\.[0-9]+\.[0-9]+", tag)
        for prefix in ("v", *(member.tag_prefix for member in MEMBER_RELEASES.values()))
    )


def _release_branch_is_valid(branch: str) -> bool:
    # A local branch name, never a Git option, refspec, or remote.
    return bool(
        re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", branch)
        and ".." not in branch
        and not branch.endswith(".")
        and all(
            part and not part.startswith(".") and not part.endswith(".lock")
            for part in branch.split("/")
        )
    )


def _git_release_argv(args: list[str]) -> tuple[str, ...] | None:
    match args:
        case ["add", *paths]:
            allowed = {p: p for p in GIT_STAGE_FILES}
            for member in MEMBER_RELEASES.values():
                allowed.update({p: p for p in member.stage_files})
            if paths and all(p in allowed for p in paths):
                return ("git", "add", "--", *(allowed[p] for p in paths))
        case ["commit", "-m", message]:
            # Bind the message as a value of a fixed option, never as a CLI token.
            return ("git", "commit", f"--message={message}")
        case ["tag", "-a", tag, "-m", message]:
            if _release_tag_is_valid(tag):
                return ("git", "tag", "-a", f"--message={message}", "--", tag)
        case ["push", "--atomic", remote, branch, tag_ref]:
            tag = tag_ref.removeprefix("refs/tags/")
            if (
                remote == RELEASE_REMOTE
                and _release_branch_is_valid(branch)
                and tag_ref != tag
                and _release_tag_is_valid(tag)
            ):
                return ("git", "push", "--atomic", "--", RELEASE_REMOTE, branch, f"refs/tags/{tag}")
        case ["push", "-u", remote, branch]:
            if remote == RELEASE_REMOTE and _release_branch_is_valid(branch):
                return ("git", "push", "-u", "--", RELEASE_REMOTE, branch)
    return None


def _gh_release_argv(args: list[str]) -> tuple[str, ...] | None:
    match args:
        case ["workflow", "run", "docs.yml", "-f", field]:
            tag = field.removeprefix("published_tag=")
            if field != tag and _release_tag_is_valid(tag):
                return ("gh", "workflow", "run", "docs.yml", "-f", f"published_tag={tag}")
        case ["workflow", "run", "publish.yml", "--ref", tag, "-f", "index=pypi"]:
            if _release_tag_is_valid(tag):
                return ("gh", "workflow", "run", "publish.yml", "--ref", tag, "-f", "index=pypi")
        case ["release", "create", tag, *options]:
            if _release_tag_is_valid(tag):
                return _gh_create_release_argv(tag, options)
    return None


def _gh_create_release_argv(tag: str, options: list[str]) -> tuple[str, ...] | None:
    notes = PROJECT_ROOT / "dist" / f"release_notes_{tag}.md"
    if notes.resolve() != notes.absolute():
        return None
    suffix = ["--title", tag, "--notes-file", str(notes), "--generate-notes"]
    if options == ["--verify-tag", *suffix]:
        return ("gh", "release", "create", tag, "--verify-tag", *suffix)
    if (
        len(options) == len(suffix) + 2
        and options[0] == "--target"
        and re.fullmatch(r"[a-f0-9]{40}", options[1]) is not None
        and options[2:] == suffix
    ):
        return ("gh", "release", "create", tag, "--target", options[1], *suffix)
    return None


def _uv_release_argv(args: list[str]) -> tuple[str, ...] | None:
    fixed = (
        ("uv", "sync"),
        ("uv", "lock"),
        ("uv", "build"),
        ("uv", "publish"),
        ROOT_TEST_COMMAND,
        ("uv", "run", "python", "scripts/generate_citation_matrix.py"),
        ("uv", "run", "python", "scripts/generate_dependency_graph.py"),
        ("uv", "run", "python", "scripts/generate_regulatory_tables.py"),
        ("uv", "run", "python", "scripts/generate_confidence_matrix.py"),
        ("uv", "run", "python", "scripts/check_distribution.py"),
    )
    choices = {command[1:]: command for command in fixed}
    for name, member in MEMBER_RELEASES.items():
        for command in (member.test_command, member.build_command, member.check_command):
            choices[command[1:]] = command
        choices[(*WHEEL_INSTALL_COMMAND[1:], name)] = (*WHEEL_INSTALL_COMMAND, name)
    choices[(*WHEEL_INSTALL_COMMAND[1:], ROOT_PACKAGE)] = (*WHEEL_INSTALL_COMMAND, ROOT_PACKAGE)
    approved = choices.get(tuple(args))
    if approved is not None:
        return approved
    if args[:1] == ["publish"] and len(args) > 1:
        for member in MEMBER_RELEASES.values():
            files = _member_distribution_args(args[1:], member)
            if files is not None:
                return ("uv", "publish", *files)
    return None


def _member_distribution_args(files: list[str], member: MemberRelease) -> tuple[str, ...] | None:
    directory = (PROJECT_ROOT / member.dist_dir).absolute()
    distribution_prefix = member.name.replace("-", "_") + "-"
    approved: list[str] = []
    for file in files:
        path = Path(file)
        canonical = directory / path.name
        if (
            path != canonical
            or canonical.resolve() != canonical
            or not path.name.startswith(distribution_prefix)
            or not path.name.endswith((".whl", ".tar.gz"))
        ):
            return None
        approved.append(str(canonical))
    return tuple(approved)


def _release_argv(cmd: list[str]) -> tuple[str, ...] | None:
    """Rebuild approved commands; never pass through the supplied argv."""
    if not cmd or any("\0" in token for token in cmd):
        return None
    match cmd:
        case ["git", *args]:
            return _git_release_argv(args)
        case ["gh", *args]:
            return _gh_release_argv(args)
        case ["uv", *args]:
            return _uv_release_argv(args)
    return None


def run_command(cmd: list[str], description: str) -> bool:
    """Run an approved release command and return success status."""
    argv = _release_argv(cmd)
    if argv is None:
        print("  ERROR: Refusing a command outside the release command allowlist.")
        return False

    print(f"\n{description}...")
    print(f"  $ {shlex.join(argv)}")

    try:
        result = subprocess.run(
            argv,
            shell=False,
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            _print_failure(result)
            return False
        if result.stdout.strip():
            for line in result.stdout.strip().split("\n")[:5]:
                print(f"  {line}")
        return True
    except FileNotFoundError:
        print(f"  ERROR: Command not found: {argv[0]}")
        return False


def _print_failure(result: subprocess.CompletedProcess[str]) -> None:
    """Print what a failed step said: its exit code, the tail of stdout, all of stderr.

    pytest writes its failure report to stdout and nothing to stderr, so a report
    built from stderr alone printed a blank ``ERROR:`` for a failed test run and
    hid which test had failed.
    """
    print(f"  ERROR: exit code {result.returncode}")
    for line in result.stdout.rstrip().splitlines()[-FAILURE_STDOUT_TAIL_LINES:]:
        print(f"  {line}")
    for line in result.stderr.rstrip().splitlines():
        print(f"  {line}")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    """Run one git query in the project root with its output captured.

    The single subprocess seam for every git question the release asks, so the
    tests can fake it and assert on argv without touching a repository.
    """
    return subprocess.run(["git", *args], cwd=PROJECT_ROOT, capture_output=True, text=True)


def _gh(*args: str) -> subprocess.CompletedProcess[str]:
    """Run one `gh` query with its output captured; a missing binary reads as a failure."""
    try:
        return subprocess.run(["gh", *args], cwd=PROJECT_ROOT, capture_output=True, text=True)
    except FileNotFoundError:
        return subprocess.CompletedProcess(["gh", *args], 127, "", "gh: command not found")


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser for the deploy script."""
    parser = argparse.ArgumentParser(
        description="Release the workspace's packages to PyPI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python scripts/deploy.py 0.1.4           # Set specific version
  python scripts/deploy.py --bump patch    # Bump patch version (0.1.3 -> 0.1.4)
  python scripts/deploy.py --bump minor    # Bump minor version (0.1.3 -> 0.2.0)
  python scripts/deploy.py 0.1.4 --yes     # Same, without the confirmation prompt
  python scripts/deploy.py 0.1.4 --no-github-release  # Push the tag, publish nothing
  python scripts/deploy.py 0.1.4 --no-push # Commit and tag locally; push by hand
  python scripts/deploy.py 0.1.4 --publish # Upload from here instead of via the release
  python scripts/deploy.py --dry-run       # Show what would be done
  python scripts/deploy.py --package rwa-filer 0.1.0  # Release the member alone
  python scripts/deploy.py --package all --bump patch # Every package, dependencies first
  python scripts/deploy.py --package all --set-version rwa-filer=0.1.0  # Pin one, bump the rest
  python scripts/deploy.py --package all --pr  # Release pull request; the merge publishes
        """,
    )
    parser.add_argument(
        "version",
        nargs="?",
        help="New version number (e.g., 0.1.4). Not with --package all: use --set-version",
    )
    parser.add_argument(
        "--package",
        choices=[ROOT_PACKAGE, *MEMBER_RELEASES, ALL_PACKAGES],
        default=ROOT_PACKAGE,
        help=(
            "Which workspace package to release (default: rwa-calc). A member is "
            "versioned, tagged and published on its own; 'all' releases every "
            "package in dependency order, waiting for each on PyPI before its dependents"
        ),
    )
    parser.add_argument(
        "--bump",
        choices=["major", "minor", "patch"],
        help=(
            "Bump version by type instead of setting explicitly. With --package all it "
            "applies to every package --set-version does not name (default: patch)"
        ),
    )
    parser.add_argument(
        "--set-version",
        action="append",
        default=[],
        metavar="PACKAGE=VERSION",
        help=(
            "With --package all: the exact version for one package (repeatable). "
            "Packages not named take --bump"
        ),
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help=(
            "Upload to PyPI from this machine with `uv publish` instead of via the "
            "GitHub Release (which is then skipped)"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without making changes",
    )
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="Skip running tests before deployment",
    )
    parser.add_argument(
        "--no-git",
        action="store_true",
        help="Skip git commit and tag creation (leave changes uncommitted; implies --no-push)",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="Commit and tag locally but do not push to the remote (implies --no-github-release)",
    )
    parser.add_argument(
        "--no-github-release",
        action="store_true",
        help="Push but do not create the GitHub Release, so nothing is published to PyPI",
    )
    parser.add_argument(
        "--pr",
        action="store_true",
        help=(
            "Prepare the release as a pull request: commit without tagging, push the "
            f"current branch and open a pull request into {RELEASE_BASE_BRANCH}. Merging "
            "it publishes (release-on-merge.yml). For a checkout that cannot push "
            f"{RELEASE_BASE_BRANCH} or create GitHub Releases, such as a cloud session"
        ),
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip the interactive confirmation of the irreversible steps (for /release)",
    )
    parser.add_argument(
        "--skip-filer-check",
        action="store_true",
        help=(
            "Publish rwa-calc without confirming that an rwa-filer version satisfying "
            "its requirement is on PyPI (only when confirmed by hand)"
        ),
    )
    return parser


def resolve_new_version(args: argparse.Namespace, current_version: str) -> str | None:
    """Resolve the target version from args, or None if the args are invalid."""
    if args.version and args.bump:
        print("ERROR: Cannot specify both version and --bump")
        return None

    if args.bump:
        return bump_version(current_version, args.bump)
    if args.version:
        return validate_semver(args.version)
    # Default to patch bump
    return bump_version(current_version, "patch")


def print_dry_run(args: argparse.Namespace, new_version: str) -> None:
    """Print the actions a real run would perform, without making changes."""
    print("\n[DRY RUN] Would perform the following:")
    print(f"  - Update version to {new_version} in:")
    for file_path in VERSION_FILES:
        print(f"    - {file_path}")
    print("  - Update changelog")
    print("  - Run: uv run python scripts/generate_citation_matrix.py")
    print("  - Run: uv sync")
    print("  - Run: uv build")
    print("  - Run: uv run python scripts/check_distribution.py")
    print(f"  - Run: {' '.join(wheel_install_command(ROOT_PACKAGE))}")
    _print_git_dry_run(args, f"v{new_version}")
    if args.publish:
        print("  - Run: uv publish")
        if wants_push(args):
            print("  - Queue the released documentation on GitHub Pages")


def wants_push(args: argparse.Namespace) -> bool:
    """Whether a package's flow pushes its commit and tag.

    It needs a commit to push and must not be opted out. A ``--pr`` run never
    does: the branch is pushed once, at the end, by ``open_release_pr``.
    """
    return not args.no_git and not args.no_push and not pr_mode(args)


def pr_mode(args: argparse.Namespace) -> bool:
    """Whether this run prepares the release as a pull request (``--pr``)."""
    return bool(getattr(args, "pr", False))


def pr_flag_conflicts(args: argparse.Namespace) -> list[str]:
    """The flags given with ``--pr`` that contradict it: it commits, pushes and opens a PR."""
    flags = {
        "publish": "--publish",
        "no_git": "--no-git",
        "no_push": "--no-push",
        "no_github_release": "--no-github-release",
    }
    return [flag for key, flag in flags.items() if getattr(args, key, False)]


def wants_github_release(args: argparse.Namespace) -> bool:
    """Whether this run creates the GitHub Release.

    It needs the tag on the remote, and it is the CI publish path, so a local
    `--publish` upload replaces it rather than doubling it: a release created
    after a local upload would run publish.yml onto a version PyPI already has.
    """
    return wants_push(args) and not args.no_github_release and not args.publish


def queue_docs_after_upload(tag: str, *, pushed: bool) -> bool:
    """After a local PyPI upload, queue the same released-site build as CI."""
    command = ["gh", "workflow", "run", "docs.yml", "-f", f"published_tag={tag}"]
    if not pushed:
        print(f"After pushing the matching release tag {tag}, deploy the docs with:")
        print(f"  {' '.join(command)}")
        return True
    if run_command(command, "Queuing the released documentation"):
        return True
    print("The package is already on PyPI. Retry the documentation step with:")
    print(f"  {' '.join(command)}")
    return False


def irreversible_steps(args: argparse.Namespace, tag: str) -> list[str]:
    """Name the steps of this run that cannot be undone, for confirmation."""
    steps: list[str] = []
    if wants_github_release(args):
        steps.append(f"create GitHub Release {tag}, which runs publish.yml and uploads to PyPI")
    if args.publish:
        steps.append("upload the built distributions to PyPI from this machine (uv publish)")
    return steps


def confirm_steps(steps: list[str], *, assume_yes: bool) -> bool:
    """Name the irreversible steps and ask to go on; True straight away if none or ``--yes``."""
    if not steps or assume_yes:
        return True
    print("\nOnce every check has passed, this run will:")
    for step in steps:
        print(f"  - {step}")
    return confirm_irreversible()


def confirm_irreversible() -> bool:
    """Prompt for interactive confirmation of the irreversible steps."""
    response = input("Continue? [y/N]: ").strip().lower()
    if response != "y":
        print("Aborted.")
        return False
    return True


def update_versioned_files(new_version: str, current_version: str) -> None:
    """Apply the version bump and changelog promotion across all tracked files."""
    print("\nUpdating version numbers...")
    for file_path, pattern in VERSION_FILES.items():
        full_path = PROJECT_ROOT / file_path
        update_version_in_file(full_path, pattern, new_version)

    print("\nUpdating changelog...")
    update_changelog(new_version, current_version)


def wheel_install_command(package: str) -> list[str]:
    """The clean-install gate for one workspace package."""
    return [*WHEEL_INSTALL_COMMAND, package]


def build_release(new_version: str) -> bool:
    """Regenerate generated docs, sync the lockfile, and build the package."""
    if not run_command(
        ["uv", "run", "python", "scripts/generate_citation_matrix.py"],
        "Regenerating citation matrix",
    ):
        return False

    if not run_command(
        ["uv", "run", "python", "scripts/generate_dependency_graph.py"],
        "Regenerating dependency graph",
    ):
        return False

    # Both embed the package version in their output, so the bump above has just
    # made them stale. Regenerating here is what keeps their freshness contract
    # tests green — the suite runs before the bump, so it cannot catch this.
    if not run_command(
        ["uv", "run", "python", "scripts/generate_regulatory_tables.py"],
        "Regenerating regulatory tables",
    ):
        return False

    if not run_command(
        ["uv", "run", "python", "scripts/generate_confidence_matrix.py"],
        "Regenerating confidence matrix",
    ):
        return False

    if not run_command(["uv", "sync"], "Syncing uv.lock"):
        return False

    if not run_command(["uv", "build"], "Building package"):
        return False

    # The build backend floats and the publisher is pinned, so a fresh build can
    # outrun the uploader with nothing in this repo having changed. Check that
    # here, while a bad build is still a local failure rather than a failed
    # publish against an already-tagged, already-announced release.
    if not run_command(
        ["uv", "run", "python", "scripts/check_distribution.py"],
        "Checking distribution metadata",
    ):
        return False

    # The suite ran in the dev environment, which holds the dev extra and group.
    # Users get only [project].dependencies, so install the wheel where that is
    # all there is and import it, before anything is tagged.
    if not run_command(
        wheel_install_command(ROOT_PACKAGE), "Checking the wheel works from a clean install"
    ):
        return False

    dist_dir = PROJECT_ROOT / "dist"
    if dist_dir.exists():
        print("\nBuilt packages:")
        for f in sorted(dist_dir.glob(f"*{new_version}*")):
            print(f"  {f.name}")
    return True


def print_next_steps(
    args: argparse.Namespace, new_version: str, branch: str | None, notes_path: Path
) -> None:
    """Print what, if anything, is left for the maintainer to do after the script."""
    tag = f"v{new_version}"
    if pr_mode(args):
        print(f"\nrwa-calc {new_version}: committed for the release pull request ({tag}).")
        return
    push_cmd = f"git push --atomic {RELEASE_REMOTE} {branch or '<branch>'} refs/tags/{tag}"
    release_cmd = " ".join(github_release_command(tag, notes_path))

    if args.no_git:
        print("\nGit step skipped (--no-git). To commit, tag, push and release manually:")
        print(f"  git add {' '.join(GIT_STAGE_FILES)}")
        print(f'  git commit -m "chore(release): bump version to {new_version}"')
        print(f'  git tag -a {tag} -m "Release {tag}"')
        print(f"  {push_cmd}")
        print(f"  {release_cmd}")
        return

    if args.no_push:
        print("\nRelease committed and tagged locally (--no-push). To finish, push and release:")
        print(f"  {push_cmd}")
        print(f"  {release_cmd}")
        return

    print(f"\nRelease {tag} is on {RELEASE_REMOTE} ({branch}).")
    if wants_github_release(args):
        print(f"GitHub Release {tag} created; publish.yml is uploading it to PyPI. Watch with:")
        print("  gh run list --workflow=publish.yml --limit 1")
        print(f"Then: https://pypi.org/project/rwa-calc/{new_version}/")
    elif not args.publish:
        print("No GitHub Release was created (--no-github-release), so nothing is published.")
        print("To publish via CI, create the release (this runs publish.yml):")
        print(f"  {release_cmd}")


def run_release(args: argparse.Namespace, new_version: str, current_version: str) -> int:
    """Execute the full release flow: pre-flight, tests, bump, build, commit/tag, push, release."""
    tag = f"v{new_version}"
    push = wants_push(args)
    github_release = wants_github_release(args)
    branch = current_branch()
    if push and branch is None:
        print(DETACHED_HEAD_ERROR)
        return 1
    push_target = branch if push else None

    # The push and the release are the last steps and the ones most likely to be
    # rejected by state outside this checkout, so check that state first,
    # before the test run.
    if push_target is not None and not check_release_preflight(
        push_target, tag, github_release=github_release
    ):
        return 1

    # A publish that names an unpublished rwa-filer is uninstallable, and nothing
    # inside this workspace can see that — so it is checked here, with the other
    # fail-fast remote checks, before the test run. Only a run that PUBLISHES is
    # gated: a local commit-and-tag publishes nothing.
    publishes = github_release or args.publish
    if (
        publishes
        and not getattr(args, "skip_filer_check", False)
        and not check_filer_dependency_published()
    ):
        return 1

    # Run tests first (unless skipped)
    if not args.skip_tests and not run_command(list(ROOT_TEST_COMMAND), "Running tests"):
        print("\nTests failed. Fix tests before deploying.")
        print("Use --skip-tests to bypass (not recommended).")
        return 1

    update_versioned_files(new_version, current_version)

    if not build_release(new_version):
        return 1

    # The changelog has just been promoted, and dist/ now exists to hold the notes.
    notes_path = write_release_notes(new_version)

    # Commit + tag before publishing so a successful PyPI release always has a
    # matching git tag. A release pull request is committed untagged: the merge is
    # what gets tagged, by release-on-merge.yml.
    if pr_mode(args):
        print("\nCommitting release (merging its pull request tags and publishes it)...")
        if not commit_release(GIT_STAGE_FILES, root_commit_message(new_version)):
            print("\nGit commit failed. Resolve manually before opening the pull request.")
            return 1
    elif not args.no_git:
        print("\nCommitting release and creating tag...")
        if not commit_and_tag(new_version):
            print("\nGit commit/tag failed. Resolve manually before publishing.")
            return 1

    # Push before publishing so a PyPI release always has its tag on the remote.
    if push_target is not None and not push_release(push_target, tag):
        return 1

    # The GitHub Release is the CI publish trigger, so it is the last thing to run.
    if github_release and not create_github_release(tag, notes_path):
        return 1

    # Or upload from here instead, if asked
    if args.publish:
        if not run_command(["uv", "publish"], "Publishing to PyPI"):
            return 1
        print(f"\nSuccessfully published rwa-calc {new_version} to PyPI!")
        print(f"View at: https://pypi.org/project/rwa-calc/{new_version}/")
        return 0 if queue_docs_after_upload(tag, pushed=push) else 1

    print_next_steps(args, new_version, branch, notes_path)
    return 0


# =============================================================================
# Workspace-member release (--package rwa-filer)
# =============================================================================


def get_member_version(member: MemberRelease) -> str:
    """The member's current version, from its own pyproject.toml."""
    path, pattern = next(iter(member.version_files.items()))
    match = re.search(pattern, (PROJECT_ROOT / path).read_text(encoding="utf-8"))
    if not match:
        raise ValueError(f"Could not find the {member.name} version in {path}")
    return match.group(1)


def update_member_files(member: MemberRelease, new_version: str) -> bool:
    """Bump the member's version files and promote its changelog.

    Returns False when any version file did not take the bump — a release whose
    tag disagrees with its own metadata is rejected by publish.yml, so it is
    stopped here, before the build, rather than after the tag is public.
    """
    print(f"\nUpdating {member.name} version numbers...")
    updated = [
        update_version_in_file(PROJECT_ROOT / path, pattern, new_version)
        for path, pattern in member.version_files.items()
    ]

    print(f"\nUpdating {member.changelog}...")
    changelog = PROJECT_ROOT / member.changelog
    content = changelog.read_text(encoding="utf-8")
    promoted = promote_unreleased(content, new_version, today=date.today().strftime("%Y-%m-%d"))
    if promoted != content:
        changelog.write_text(promoted, encoding="utf-8")
        print(f"  Updated {member.changelog}")
    return all(updated)


def member_distributions(member: MemberRelease) -> list[Path]:
    """The member's built wheel and sdist, for an explicit local upload."""
    dist_dir = PROJECT_ROOT / member.dist_dir
    return sorted([*dist_dir.glob("*.whl"), *dist_dir.glob("*.tar.gz")])


def build_member(member: MemberRelease) -> bool:
    """Relock, build the member alone into its own directory, and gate the result.

    The directory is emptied of earlier builds first: a local ``--publish``
    uploads what is there, and a stale distribution from the previous version
    must never ride along.
    """
    for stale in member_distributions(member):
        stale.unlink()

    if not run_command(["uv", "lock"], "Syncing uv.lock"):
        return False
    if not run_command(list(member.build_command), f"Building {member.name}"):
        return False
    if not run_command(list(member.check_command), "Checking distribution metadata"):
        return False
    if not run_command(
        wheel_install_command(member.name), "Checking the wheel works from a clean install"
    ):
        return False

    print("\nBuilt packages:")
    for built in member_distributions(member):
        print(f"  {built.name}")
    return True


def write_member_release_notes(member: MemberRelease, new_version: str) -> Path:
    """Write the member's promoted changelog section as its GitHub Release notes."""
    content = (PROJECT_ROOT / member.changelog).read_text(encoding="utf-8")
    section = extract_version_section(content, new_version) or (
        f"{member.name} {new_version}. See {member.changelog}."
    )
    tag = member.tag(new_version)
    section = fit_release_notes(section, changelog_url(tag, member.changelog))
    path = PROJECT_ROOT / "dist" / f"release_notes_{tag}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(section + "\n", encoding="utf-8")
    print(f"\nRelease notes written to {path.relative_to(PROJECT_ROOT)}")
    return path


def commit_and_tag_member(member: MemberRelease, new_version: str) -> bool:
    """Stage the member's release files, commit, and create its prefixed tag."""
    tag = member.tag(new_version)
    if git_tag_exists(tag):
        print(f"  ERROR: tag {tag} already exists. Aborting before commit.")
        return False

    if not commit_release(member.stage_files, member_commit_message(member, new_version)):
        return False

    return run_command(
        ["git", "tag", "-a", tag, "-m", f"Release {member.name} {new_version}"],
        f"Creating tag {tag}",
    )


def member_commit_message(member: MemberRelease, new_version: str) -> str:
    """A member's release commit message."""
    return f"chore(release): bump {member.name} to {new_version}"


def _print_git_dry_run(args: argparse.Namespace, tag: str) -> None:
    """The commit, tag, push and release lines of a dry run, for one package."""
    if pr_mode(args):
        print(f"  - git commit (untagged: merging the release pull request tags {tag})")
        return
    if args.no_git:
        return
    print(f"  - git commit + git tag {tag}")
    if not args.no_push:
        print(f"  - git push --atomic {RELEASE_REMOTE} <branch> refs/tags/{tag}")
    if wants_github_release(args):
        print(f"  - gh release create {tag} --verify-tag ... (runs publish.yml -> PyPI)")


def _print_pr_dry_run(args: argparse.Namespace) -> None:
    """The closing lines of a ``--pr`` dry run: one push, one pull request."""
    if not pr_mode(args):
        return
    print(f"  - git push -u {RELEASE_REMOTE} <branch>")
    print(f"  - Open a pull request into {RELEASE_BASE_BRANCH} (merging it publishes)")


def print_member_dry_run(args: argparse.Namespace, member: MemberRelease, new_version: str) -> None:
    """Print what a real member release would do, without changing anything."""
    tag = member.tag(new_version)
    print(f"\n[DRY RUN] Would release {member.name} {new_version}:")
    if not args.skip_tests:
        print(f"  - Run: {' '.join(member.test_command)}")
    print(f"  - Update version to {new_version} in:")
    for path in member.version_files:
        print(f"    - {path}")
    print(f"  - Promote [Unreleased] in {member.changelog}")
    print("  - Run: uv lock")
    print(f"  - Run: {' '.join(member.build_command)}")
    print(f"  - Run: {' '.join(member.check_command)}")
    print(f"  - Run: {' '.join(wheel_install_command(member.name))}")
    _print_git_dry_run(args, tag)
    if args.publish:
        print(f"  - Run: uv publish {member.dist_dir}/*")
        if wants_push(args):
            print("  - Queue the released documentation on GitHub Pages")


def run_member_release(args: argparse.Namespace, member: MemberRelease, new_version: str) -> int:
    """Release one workspace member: pre-flight, tests, bump, build, tag, push, release.

    The same ordering guarantees as ``run_release`` — remote state is checked
    before the tests, nothing is published before its tag is on the remote, and
    the GitHub Release (the CI publish trigger) is last.
    """
    tag = member.tag(new_version)
    push = wants_push(args)
    github_release = wants_github_release(args)
    branch = current_branch()
    if push and branch is None:
        print(DETACHED_HEAD_ERROR)
        return 1
    push_target = branch if push else None

    if push_target is not None and not check_release_preflight(
        push_target, tag, github_release=github_release
    ):
        return 1

    if not args.skip_tests and not run_command(
        list(member.test_command), f"Running {member.name} tests"
    ):
        print("\nTests failed. Fix tests before deploying.")
        return 1

    if not update_member_files(member, new_version):
        print(f"\nA {member.name} version file did not take the bump. Nothing was committed.")
        return 1

    if not build_member(member):
        return 1

    notes_path = write_member_release_notes(member, new_version)

    if pr_mode(args):
        print("\nCommitting release (merging its pull request tags and publishes it)...")
        if not commit_release(member.stage_files, member_commit_message(member, new_version)):
            print("\nGit commit failed. Resolve manually before opening the pull request.")
            return 1
        print(f"\n{member.name} {new_version}: committed for the release pull request ({tag}).")
        return 0

    if not args.no_git:
        print("\nCommitting release and creating tag...")
        if not commit_and_tag_member(member, new_version):
            print("\nGit commit/tag failed. Resolve manually before publishing.")
            return 1

    if push_target is not None and not push_release(push_target, tag):
        return 1

    if github_release and not create_github_release(tag, notes_path):
        return 1

    if args.publish:
        files = [str(path) for path in member_distributions(member)]
        if not run_command(["uv", "publish", *files], f"Publishing {member.name} to PyPI"):
            return 1
        print(f"\nSuccessfully published {member.name} {new_version} to PyPI!")
        if not queue_docs_after_upload(tag, pushed=push):
            return 1

    print(f"\n{member.name} {new_version}: release flow finished ({tag}).")
    if github_release:
        print("publish.yml selects the package from the tag prefix. Watch with:")
        print("  gh run list --workflow=publish.yml --limit 1")
    print(f"Then: https://pypi.org/project/{member.name}/{new_version}/")
    return 0


def main_member(args: argparse.Namespace, member: MemberRelease) -> int:
    """The ``--package <member>`` entry point: resolve the version, confirm, release."""
    current_version = get_member_version(member)
    print(f"Current {member.name} version: {current_version}")

    new_version = resolve_new_version(args, current_version)
    if new_version is None:
        return 1
    print(f"New {member.name} version: {new_version}")

    if not check_dependents_admit(member.name, new_version):
        return 1

    if args.dry_run:
        print_member_dry_run(args, member, new_version)
        _print_pr_dry_run(args)
        return 0

    steps = irreversible_steps(args, member.tag(new_version))
    if not confirm_steps(steps, assume_yes=args.yes):
        return 1

    if not pr_mode(args):
        return run_member_release(args, member, new_version)
    plan = [PlannedRelease(name=member.name, current=current_version, new=new_version)]
    if not _start_pr_release(args, plan):
        return 1
    rc = run_member_release(args, member, new_version)
    if rc != 0:
        return rc
    return 0 if open_release_pr(plan, tested=not args.skip_tests) else 1


# =============================================================================
# Release as a pull request (--pr)
# =============================================================================


def check_pr_preflight(branch: str | None, tags: list[str]) -> bool:
    """Fail fast, before the tests, on anything that would stop the release pull request.

    The release is cut on ``branch`` and merged into ``RELEASE_BASE_BRANCH``, so the
    branch must not BE the base, must already contain its latest commit (or the
    pull request would carry a stale tree into the release), and must be pushable;
    no tag the merge will create may exist yet; and ``gh api`` must reach the
    repository, which is how the pull request is opened.
    """
    if branch is None:
        print(DETACHED_HEAD_ERROR)
        return False
    if branch == RELEASE_BASE_BRANCH:
        print(f"\nERROR: --pr opens a pull request into {RELEASE_BASE_BRANCH}; run it from")
        print(
            f"  another branch: git switch -c release/<version> "
            f"{RELEASE_REMOTE}/{RELEASE_BASE_BRANCH}"
        )
        return False

    print(f"\nChecking {RELEASE_REMOTE} before preparing the release on {branch}...")
    if _git("remote", "get-url", RELEASE_REMOTE).returncode != 0:
        print(f"  ERROR: no '{RELEASE_REMOTE}' remote is configured.")
        return False
    fetch = _git("fetch", "--quiet", RELEASE_REMOTE)
    if fetch.returncode != 0:
        print(f"  ERROR: git fetch {RELEASE_REMOTE} failed: {fetch.stderr.strip()}")
        return False

    base = f"{RELEASE_REMOTE}/{RELEASE_BASE_BRANCH}"
    if _git("merge-base", "--is-ancestor", base, "HEAD").returncode != 0:
        print(f"  ERROR: {branch} does not contain {base}; a release is cut from the latest")
        print(f"  {RELEASE_BASE_BRANCH}. Run `git merge --ff-only {base}` (or rebase) and re-run.")
        return False

    for tag in tags:
        if remote_tag_exists(tag):
            print(f"  ERROR: tag {tag} already exists on {RELEASE_REMOTE}. Pick a new version.")
            return False

    upstream = f"{RELEASE_REMOTE}/{branch}"
    if (
        _git("rev-parse", "--verify", "--quiet", upstream).returncode == 0
        and _git("merge-base", "--is-ancestor", upstream, "HEAD").returncode != 0
    ):
        print(f"  ERROR: {branch} is behind {upstream}; the push would be rejected.")
        return False

    if _gh("api", f"repos/{REPOSITORY}", "--jq", ".full_name").returncode != 0:
        print(f"  ERROR: `gh api` cannot reach {REPOSITORY}, so the pull request")
        print("  could not be opened. Check `gh` is installed and has a token.")
        return False

    print(f"  {branch} contains {base}; {', '.join(tags)} free; GitHub API reachable")
    return True


def open_release_pr(plan: list[PlannedRelease], *, tested: bool) -> bool:
    """Push the release branch and open one pull request into the base branch for ``plan``.

    Opened through ``gh api`` (REST), which works where ``gh pr`` does not. The
    body says what the merge does, so a reviewer approving it knows it publishes.
    """
    branch = current_branch()
    if branch is None:
        print(DETACHED_HEAD_ERROR)
        return False
    if not run_command(
        ["git", "push", "-u", RELEASE_REMOTE, branch], f"Pushing {branch} to {RELEASE_REMOTE}"
    ):
        print(f"\nThe release is committed on {branch} but not pushed. Push it, then open the")
        print(f"pull request into {RELEASE_BASE_BRANCH} by hand.")
        return False

    body_path = PROJECT_ROOT / "dist" / "release_pr_body.md"
    body_path.parent.mkdir(parents=True, exist_ok=True)
    body_path.write_text(release_pr_body(plan, tested=tested), encoding="utf-8")
    title = "Release " + " and ".join(f"{release.name} {release.new}" for release in plan)
    result = _gh(
        "api",
        f"repos/{REPOSITORY}/pulls",
        "-X",
        "POST",
        "-f",
        f"title={title}",
        "-f",
        f"head={branch}",
        "-f",
        f"base={RELEASE_BASE_BRANCH}",
        "-F",
        f"body=@{body_path}",
        "--jq",
        ".html_url",
    )
    if result.returncode != 0:
        _print_failure(result)
        print(f"\n{branch} is pushed, but the pull request was not opened. Open it at:")
        print(f"  {REPOSITORY_URL}/compare/{RELEASE_BASE_BRANCH}...{branch}?expand=1")
        print(f"with the body in {body_path.relative_to(PROJECT_ROOT)}.")
        return False

    print(f"\nRelease pull request: {result.stdout.strip()}")
    print("Merging it publishes: release-on-merge.yml tags the merge commit, creates each")
    print("GitHub Release and runs publish.yml on the tag, dependencies first.")
    return True


def release_pr_body(plan: list[PlannedRelease], *, tested: bool) -> str:
    """The release pull request's description: what it releases and what merging does."""
    lines = ["Releases, dependencies first:", ""]
    lines += [f"- {r.name} {r.current} -> {r.new} (`{r.tag}`)" for r in plan]
    lines += [
        "",
        "**Merging this pull request publishes these versions to PyPI.** "
        "`.github/workflows/release-on-merge.yml` tags the merge commit, creates each "
        "GitHub Release from the promoted changelog section and runs `publish.yml` on "
        "the tag, releasing a package only once what it depends on is on PyPI.",
        "",
    ]
    if tested:
        lines.append("Every package's test suite passed before these commits were made.")
    else:
        lines.append(
            "The release suites were not run before this pull request (`--skip-tests`): "
            "CI on this pull request is the test run, so merge only once it is green."
        )
    lines += ["", "Prepared with `scripts/deploy.py --pr`.", ""]
    return "\n".join(lines)


def _start_pr_release(args: argparse.Namespace, plan: list[PlannedRelease]) -> bool:
    """Refuse contradicting flags, then run the PR pre-flight for every tag in ``plan``."""
    conflicts = pr_flag_conflicts(args)
    if conflicts:
        print(f"ERROR: --pr cannot be combined with {', '.join(conflicts)}.")
        return False
    return check_pr_preflight(current_branch(), [release.tag for release in plan])


# =============================================================================
# Every package at once (--package all)
# =============================================================================


@dataclass(frozen=True)
class PlannedRelease:
    """One package's place in a ``--package all`` release.

    Attributes:
        name: The distribution name.
        current: Its version in this checkout.
        new: The version it is released at.
    """

    name: str
    current: str
    new: str

    @property
    def tag(self) -> str:
        """The release tag publish.yml reads to publish this package."""
        return package_tag(self.name, self.new)


def plan_all_releases(args: argparse.Namespace) -> list[PlannedRelease] | None:
    """Resolve every package's new version, in release order; None if the args are invalid.

    A single positional version cannot mean anything across packages that are
    versioned independently, so it is refused rather than applied to all.
    """
    if args.version:
        print("ERROR: --package all takes no positional version; packages are versioned")
        print("  independently. Use --set-version PACKAGE=VERSION and/or --bump.")
        return None

    explicit: dict[str, str] = {}
    for item in args.set_version:
        name, sep, version = item.partition("=")
        if not sep or name not in workspace_packages():
            print(f"ERROR: --set-version '{item}' is not PACKAGE=VERSION for a workspace package.")
            print(f"  Packages: {', '.join(workspace_packages())}")
            return None
        if name in explicit:
            print(f"ERROR: --set-version names {name} twice.")
            return None
        explicit[name] = validate_semver(version)

    plan: list[PlannedRelease] = []
    for name in release_order(workspace_packages()):
        current = current_version_of(name)
        new = explicit.get(name) or bump_version(current, args.bump or "patch")
        plan.append(PlannedRelease(name=name, current=current, new=new))
    return plan


def dependents_later_in(plan: list[PlannedRelease], index: int) -> list[str]:
    """Packages released after ``plan[index]`` that depend on it, so must wait for it."""
    name = plan[index].name
    return [later.name for later in plan[index + 1 :] if name in workspace_dependencies(later.name)]


def suite_command_for(name: str) -> tuple[str, ...]:
    """The suite a release of ``name`` runs before changing anything."""
    member = MEMBER_RELEASES.get(name)
    return member.test_command if member is not None else ROOT_TEST_COMMAND


def print_all_dry_run(args: argparse.Namespace, plan: list[PlannedRelease]) -> None:
    """Print what a real ``--package all`` run would do, without changing anything."""
    publishes = wants_github_release(args) or args.publish
    print("\n[DRY RUN] Would release every workspace package, in this order:")
    if not args.skip_tests:
        print("  - Run every package's tests before changing anything:")
        for release in plan:
            print(f"    - {' '.join(suite_command_for(release.name))}")
    # The suites run once, above; no package's own flow repeats them.
    package_args = argparse.Namespace(**{**vars(args), "skip_tests": True})
    for index, release in enumerate(plan):
        member = MEMBER_RELEASES.get(release.name)
        if member is not None:
            print_member_dry_run(package_args, member, release.new)
        else:
            print_dry_run(package_args, release.new)
        waiting = dependents_later_in(plan, index)
        if publishes and waiting:
            print(
                f"  - Wait for {release.name} {release.new} on PyPI before releasing "
                f"{', '.join(waiting)}"
            )


def run_all_release(args: argparse.Namespace, plan: list[PlannedRelease]) -> int:
    """Release every package in ``plan``, in order, each through its own flow.

    Everything that can refuse is asked before the first package changes: every
    tag's remote state and every package's suite. A failure there publishes
    nothing. After that, each package is released by the same function a
    single-package run uses, and a package that something later in the plan
    depends on must be ON PyPI — the exact version just released, not merely
    one that satisfies the range — before the next package starts.
    """
    push = wants_push(args)
    github_release = wants_github_release(args)
    publishes = github_release or args.publish
    branch = current_branch()
    if push and branch is None:
        print(DETACHED_HEAD_ERROR)
        return 1

    if not _check_before_any_release(args, plan, branch if push else None, github_release):
        return 1

    # The suites have run; each package's own flow must not run them again.
    package_args = argparse.Namespace(**{**vars(args), "skip_tests": True})
    for index, release in enumerate(plan):
        rc = _release_package(package_args, release)
        if rc != 0:
            _report_unfinished(plan, index, partial=True)
            return rc
        if publishes and not _await_on_pypi(plan, index):
            _report_unfinished(plan, index + 1, partial=False)
            return 1

    print("\nEvery workspace package released:")
    for release in plan:
        print(f"  {release.name} {release.new} ({release.tag})")
    return 0


def main_all(args: argparse.Namespace) -> int:
    """The ``--package all`` entry point: plan, check, confirm once, release in order."""
    plan = plan_all_releases(args)
    if plan is None:
        return 1

    print("Releasing every workspace package, dependencies first:")
    for release in plan:
        print(f"  {release.name}: {release.current} -> {release.new} ({release.tag})")

    # Every package is checked, so one run reports every range that needs widening.
    refused = [r.name for r in plan if not check_dependents_admit(r.name, r.new)]
    if refused:
        return 1

    if args.dry_run:
        print_all_dry_run(args, plan)
        _print_pr_dry_run(args)
        return 0

    steps = [step for release in plan for step in irreversible_steps(args, release.tag)]
    if not confirm_steps(steps, assume_yes=args.yes):
        return 1

    if not pr_mode(args):
        return run_all_release(args, plan)
    if not _start_pr_release(args, plan):
        return 1
    rc = run_all_release(args, plan)
    if rc != 0:
        return rc
    return 0 if open_release_pr(plan, tested=not args.skip_tests) else 1


def _check_before_any_release(
    args: argparse.Namespace,
    plan: list[PlannedRelease],
    branch: str | None,
    github_release: bool,
) -> bool:
    """Every tag's remote state (when pushing ``branch``), then every package's suite."""
    if branch is not None:
        for release in plan:
            if not check_release_preflight(branch, release.tag, github_release=github_release):
                return False
    if args.skip_tests:
        return True
    for release in plan:
        if not run_command(list(suite_command_for(release.name)), f"Running {release.name} tests"):
            print(f"\n{release.name} tests failed. Nothing was released.")
            return False
    return True


def _release_package(args: argparse.Namespace, release: PlannedRelease) -> int:
    """Release one planned package through the flow a single-package run uses."""
    print(f"\n=== {release.name} {release.current} -> {release.new} ({release.tag}) ===")
    member = MEMBER_RELEASES.get(release.name)
    if member is not None:
        return run_member_release(args, member, release.new)
    return run_release(args, release.new, release.current)


def _await_on_pypi(plan: list[PlannedRelease], index: int) -> bool:
    """Wait for ``plan[index]`` on PyPI if anything later in the plan depends on it."""
    release = plan[index]
    waiting = dependents_later_in(plan, index)
    if not waiting or wait_for_pypi(release.name, release.new):
        return True
    print(f"  {', '.join(waiting)} depend on it, so the release stops here.")
    print("  Check the publish run: gh run list --workflow=publish.yml --limit 3")
    return False


def _report_unfinished(plan: list[PlannedRelease], stopped_at: int, *, partial: bool) -> None:
    """Say what was released, and how to finish the rest one package at a time.

    ``partial`` means ``plan[stopped_at]`` failed inside its own flow, which may
    already have committed, tagged or pushed it. That flow printed its own
    recovery commands; re-running it from scratch would refuse on the tag, so
    it is pointed at, not repeated.
    """
    released = plan[:stopped_at]
    if released:
        print("\nReleased before the stop:")
        for release in released:
            print(f"  {release.name} {release.new} ({release.tag})")

    rest = plan[stopped_at:]
    if partial:
        stopped = rest[0]
        rest = rest[1:]
        print(f"\n{stopped.name} {stopped.new} did not finish. Follow its output above to")
        print("complete it: it may already be committed, tagged or pushed.")
    if rest:
        print("\nThen release the rest one at a time, in this order:")
        for release in rest:
            print(f"  uv run python scripts/deploy.py --package {release.name} {release.new}")


def main() -> int:
    args = build_parser().parse_args()

    if args.package == ALL_PACKAGES:
        return main_all(args)
    if args.set_version:
        print("ERROR: --set-version is only for --package all; give the version positionally.")
        return 1

    member = MEMBER_RELEASES.get(args.package)
    if member is not None:
        return main_member(args, member)

    current_version = get_current_version()
    print(f"Current version: {current_version}")

    new_version = resolve_new_version(args, current_version)
    if new_version is None:
        return 1

    print(f"New version: {new_version}")

    if args.dry_run:
        print_dry_run(args, new_version)
        _print_pr_dry_run(args)
        return 0

    steps = irreversible_steps(args, f"v{new_version}")
    if not confirm_steps(steps, assume_yes=args.yes):
        return 1

    if not pr_mode(args):
        return run_release(args, new_version, current_version)
    plan = [PlannedRelease(name=ROOT_PACKAGE, current=current_version, new=new_version)]
    # The merge publishes rwa-calc alone, so the rwa-filer it needs must already be
    # on PyPI — the same gate a direct publish runs, asked before anything changes.
    if not getattr(args, "skip_filer_check", False) and not check_filer_dependency_published():
        return 1
    if not _start_pr_release(args, plan):
        return 1
    rc = run_release(args, new_version, current_version)
    if rc != 0:
        return rc
    return 0 if open_release_pr(plan, tested=not args.skip_tests) else 1


if __name__ == "__main__":
    sys.exit(main())
