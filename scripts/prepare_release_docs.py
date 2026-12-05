"""Assemble the Pages build from the stable releases available to package users.

The calculator tag supplies its pages, source snippets and site configuration.
The filer supplies its own guides, validation reference and source code. Shared
development pages and the repository changelog come from the releases' common
history. Run `python -m scripts.prepare_release_docs` in a checkout with release
tags and their history to create a detached worktree at `build/released-docs`.
The staging directory must be absent when the build starts.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tomllib
import urllib.request
from pathlib import Path
from typing import Any

import tomlkit
from scripts import deploy

_STABLE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_FILER = deploy.FILER_DISTRIBUTION
_PREFIXES = {deploy.ROOT_PACKAGE: "v", _FILER: deploy.MEMBER_RELEASES[_FILER].tag_prefix}
_FILER_PATHS = ("docs/rwa-filer", "docs/reference/validation-rules", "packages/rwa-filer")
# The calculator's assurance guides link to its generated matrices and dated
# case records. Keep these at the calculator tag even when the filer lags it.
_SHARED_PATHS = (
    "docs/development",
    "docs/plans",
    "docs/appendix",
    ":(exclude)docs/development/citation-matrix.md",
    ":(exclude)docs/development/confidence-matrix.md",
    ":(exclude)docs/development/pra001-*",
)
_SHARED_NAV = {"Development", "Plans", "Appendix"}


def latest_version(releases: dict[str, list[dict[str, Any]]]) -> str:
    """Select the highest stable version with an available distribution on PyPI."""
    available = [
        version
        for version, files in releases.items()
        if _STABLE_VERSION.fullmatch(version)
        and any(not f["yanked"] and f["packagetype"] in {"sdist", "bdist_wheel"} for f in files)
    ]
    if not available:
        raise ValueError("PyPI lists no installable stable release.")
    return max(available, key=lambda v: tuple(map(int, v.split("."))))


def _published_tags(expected_tag: str) -> dict[str, str]:
    if expected_tag:
        for name, prefix in _PREFIXES.items():
            version = expected_tag.removeprefix(prefix)
            if expected_tag.startswith(prefix) and _STABLE_VERSION.fullmatch(version):
                if not deploy.wait_for_pypi(name, version):
                    raise RuntimeError(f"Release {expected_tag} is not visible on PyPI.")
                break
        else:
            raise ValueError(f"Unrecognised stable release tag: {expected_tag}")

    tags = {}
    for name, prefix in _PREFIXES.items():
        with urllib.request.urlopen(deploy.PYPI_JSON_URL.format(name=name), timeout=20) as response:
            tags[name] = prefix + latest_version(json.load(response)["releases"])
    return tags


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def prepare_site(repo: Path, output: Path, calc_tag: str, filer_tag: str) -> None:
    """Create a fresh site from the two exact tags, including removed files and navigation."""
    calc, filer = f"refs/tags/{calc_tag}", f"refs/tags/{filer_tag}"
    shared = _git(repo, "merge-base", calc, filer)
    if output.exists():
        raise FileExistsError(f"The released documentation directory already exists: {output}")
    print(f"Building Pages from {calc_tag}, {filer_tag} and shared commit {shared}.", flush=True)
    _git(repo, "worktree", "add", "--detach", str(output.resolve()), calc)
    for ref, paths in [(shared, _SHARED_PATHS), (filer, _FILER_PATHS)]:
        _git(output, "restore", "--source", ref, "--staged", "--worktree", "--", *paths)

    config = output / "zensical.toml"
    site = tomllib.loads(config.read_text(encoding="utf-8"))
    calc_nav = site["project"]["nav"]
    filer_nav = tomllib.loads(_git(repo, "show", f"{filer}:zensical.toml"))["project"]["nav"]
    shared_nav = tomllib.loads(_git(repo, "show", f"{shared}:zensical.toml"))["project"]["nav"]
    filer_section = next(section for section in filer_nav if _FILER in section)
    site["project"]["nav"] = [
        *(section for section in calc_nav if not (_SHARED_NAV | {_FILER}).intersection(section)),
        filer_section,
        *(section for section in shared_nav if _SHARED_NAV.intersection(section)),
    ]
    config.write_text(tomlkit.dumps(site), encoding="utf-8")


def main() -> None:
    """Resolve public versions, then prepare their source tree for Zensical."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--published-tag", default="")
    args = parser.parse_args()
    tags = _published_tags(args.published_tag)
    repo = deploy.PROJECT_ROOT
    prepare_site(repo, repo / "build" / "released-docs", tags[deploy.ROOT_PACKAGE], tags[_FILER])


if __name__ == "__main__":
    main()
