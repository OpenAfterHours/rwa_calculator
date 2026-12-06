"""Only production releases can advance the public documentation for each package."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from scripts import prepare_release_docs as release_docs
from tests.contracts._ci_workflow import REPO_ROOT, job_block, without_comments


def test_pages_is_dispatched_after_production_publication() -> None:
    workflows = REPO_ROOT / ".github/workflows"
    docs = without_comments((workflows / "docs.yml").read_text())
    publish = (workflows / "publish.yml").read_text()
    assert re.findall(r"^  (\w+):", docs.split("permissions:", 1)[0], re.M) == ["workflow_dispatch"]
    job = job_block(publish, "release-docs")
    assert job and "needs: publish-pypi" in job and "gh workflow run docs.yml" in job
    assert "cancel-in-progress: false" in docs


def test_only_installable_stable_versions_are_selected() -> None:
    wheel = [{"packagetype": "bdist_wheel", "yanked": False}]
    assert (
        release_docs.latest_version(
            {
                "1.2.9": wheel,
                "1.2.10": wheel,
                "2.0.0rc1": wheel,
                "1.2.11": [],
                "1.2.12": [{"packagetype": "sdist", "yanked": True}],
            }
        )
        == "1.2.10"
    )


def test_retrying_an_older_release_uses_the_current_public_versions(monkeypatch) -> None:
    observed = []
    monkeypatch.setattr(
        release_docs.deploy,
        "wait_for_pypi",
        lambda name, version: observed.append((name, version)) or True,
    )

    def published(url, timeout):
        version = {"rwa-calc": "2.0.0", "rwa-filer": "1.2.3"}[url.split("/")[-2]]
        data = {"releases": {version: [{"packagetype": "sdist", "yanked": False}]}}
        return io.BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(release_docs.urllib.request, "urlopen", published)
    assert release_docs._published_tags("rwa-filer-v1.1.0") == {
        "rwa-calc": "v2.0.0",
        "rwa-filer": "rwa-filer-v1.2.3",
    }
    assert observed == [("rwa-filer", "1.1.0")]


def test_unavailable_publication_stops_the_build(monkeypatch) -> None:
    monkeypatch.setattr(release_docs.deploy, "wait_for_pypi", lambda name, version: False)
    with pytest.raises(RuntimeError, match="not visible on PyPI"):
        release_docs._published_tags("v2.0.0")


def test_independent_releases_compose_one_site(tmp_path: Path, monkeypatch) -> None:

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    def write(name: str, content: str) -> None:
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def snapshot(message: str) -> None:
        git("add", ".")
        git("commit", "-m", message)

    git("init")
    nav = '[project]\nnav = [{Home = "index.md"}, {Development = ["development/index.md"]}]\n'
    write("zensical.toml", nav)
    for path in (
        "docs/index.md",
        "docs/appendix/index.md",
        "docs/development/index.md",
        "docs/plans/index.md",
        "docs/reference/validation-rules/index.md",
        "src/example.py",
    ):
        write(path, "calculator release")
    snapshot("Calculator before the filer existed")
    git("tag", "v1.0.0")

    write("docs/index.md", "upcoming calculator")
    write("src/example.py", "upcoming calculator API")
    write("docs/plans/index.md", "shared plans ahead of the calculator")
    write("docs/rwa-filer/index.md", "released filer")
    write("docs/reference/validation-rules/index.md", "released validation rules")
    write("packages/rwa-filer/src/example.py", "released filer API")
    write("zensical.toml", nav.replace("{Home", '{"rwa-filer"=["rwa-filer/index.md"]}, {Home'))
    snapshot("Filer ships ahead of calculator")
    git("tag", "rwa-filer-v1.1.0")
    write("docs/rwa-filer/index.md", "unreleased filer")
    write("docs/rwa-filer/next.md", "unreleased command")
    write("docs/development/confidence-matrix.md", "calculator evidence")
    write("docs/development/pra001-example/results.csv", "case,amount")
    snapshot("Next calculator ships with pending filer changes on the branch")
    git("tag", "v1.1.0")

    monkeypatch.setattr(release_docs.deploy, "PROJECT_ROOT", repo)
    monkeypatch.setattr(
        release_docs,
        "_published_tags",
        lambda tag: {"rwa-calc": "v1.0.0", "rwa-filer": "rwa-filer-v1.1.0"},
    )
    monkeypatch.setattr(
        sys, "argv", ["prepare_release_docs", "--published-tag", "rwa-filer-v1.1.0"]
    )
    release_docs.main()
    first = repo / "build" / "released-docs"
    assert (first / "docs/index.md").read_text() == "calculator release"
    assert (first / "src/example.py").read_text() == "calculator release"
    assert (first / "docs/plans/index.md").read_text() == "calculator release"
    assert "rwa-filer" in str(
        tomllib.loads((first / "zensical.toml").read_text())["project"]["nav"]
    )

    second = tmp_path / "second"
    release_docs.prepare_site(repo, second, "v1.1.0", "rwa-filer-v1.1.0")
    assert (second / "docs/index.md").read_text() == "upcoming calculator"
    assert (second / "docs/development/confidence-matrix.md").read_text() == "calculator evidence"
    assert (second / "docs/development/pra001-example/results.csv").read_text() == "case,amount"
    assert not (first / "docs/development/pra001-example/results.csv").exists()
    for site in (first, second):
        assert (site / "docs/rwa-filer/index.md").read_text() == "released filer"
        assert (
            site / "docs/reference/validation-rules/index.md"
        ).read_text() == "released validation rules"
        assert (site / "packages/rwa-filer/src/example.py").read_text() == "released filer API"
        assert not (site / "docs/rwa-filer/next.md").exists()
