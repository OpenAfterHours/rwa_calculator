"""Replay the two first runs against the checkout or a composed release site."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from rwa_calc.config.data_sources import DataSourceRegistry

ROOT = Path(__file__).resolve().parents[2]
# On Pages, docs/ contains the selected tags and site/ contains their rendered downloads.
RELEASE = os.environ.get("RWA_RELEASE_DOCS")
DOCS = Path(RELEASE) / "docs" if RELEASE else ROOT / "docs"
ASSETS = Path(RELEASE) / "site" if RELEASE else DOCS


def test_downloaded_calculator_example(tmp_path: Path) -> None:
    guide = (DOCS / "getting-started/quickstart.md").read_text()
    if RELEASE and "sample-portfolio.zip" not in guide:
        pytest.skip("This published calculator predates the downloadable example")

    required = {p.as_posix() for p in DataSourceRegistry().get_mandatory("parquet")}
    directory = ASSETS / "getting-started"
    assert set((directory / "required-files.txt").read_text().splitlines()) == required
    with ZipFile(directory / "sample-portfolio.zip") as archive:
        assert set(archive.namelist()) == {
            f"sample-portfolio/{name}" for name in required | {"run_sample.py"}
        }
        archive.extractall(tmp_path)

    sample = tmp_path / "sample-portfolio/run_sample.py"
    assert sample.read_bytes() == (directory / "run_sample.py").read_bytes()
    run = subprocess.run(
        [sys.executable, str(sample)], cwd=tmp_path, check=True, capture_output=True, text=True
    )
    expected = "1 exposure | Total RWA: GBP 1,000,000.00"
    assert run.stdout.splitlines()[-1] == expected
    assert expected in guide


def test_documented_filing_verdict(tmp_path: Path) -> None:
    guide = (DOCS / "rwa-filer/index.md").read_text()
    if RELEASE and "export-bond.xbrl" not in guide:
        pytest.skip("This published filer predates the bond walkthrough")

    # The download URL pins the synthetic instance to its evidence revision.
    command = re.search(r"^`{3}sh\n(uvx [^\n]+)\n`{3}", guide, re.M)
    assert command
    launcher, package, *arguments = shlex.split(command[1])
    assert (launcher, package) == ("uvx", "rwa-filer@latest")
    instance = ROOT / "docs/development/pra001-review-2026-12-04/export-bond.xbrl"
    (tmp_path / instance.name).write_bytes(instance.read_bytes())
    run = subprocess.run(
        [sys.executable, "-m", "rwa_filer.cli", *arguments],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "status: INCOMPLETE" in run.stdout
    report = json.loads((tmp_path / "review.json").read_text())
    assert report["status"] == "INCOMPLETE"
    assert "C01.00.01" in json.dumps(report["completeness"])
    assert (tmp_path / "evidence.jsonl").stat().st_size > 0


def test_homepage_reaches_each_reader_task() -> None:
    quickstart = (DOCS / "getting-started/quickstart.md").read_text()
    if RELEASE and "sample-portfolio.zip" not in quickstart:
        pytest.skip("This published calculator predates the task-based homepage")

    home = ASSETS / "index.html" if RELEASE else DOCS / "overrides/main.html"
    links = set(re.findall(r'\bhref="([^"]+)"', home.read_text()))
    routes = {
        "getting-started/quickstart/": "getting-started/quickstart.md",
        "rwa-filer/": "rwa-filer/index.md",
        "specifications/regulatory-compliance/": "specifications/regulatory-compliance.md",
        "data-model/": "data-model/index.md",
        "development/": "development/index.md",
    }
    for route, source in routes.items():
        assert route in links
        target = ASSETS / route / "index.html" if RELEASE else DOCS / source
        assert target.is_file(), target
