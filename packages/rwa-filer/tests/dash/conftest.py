"""Fixtures for the dashboard tests: a workspace, a client, and the small returns."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from starlette.testclient import TestClient

from dash_builders import (
    BASE_URL,
    BROKEN_CSV,
    CLEAN_CSV,
    DOUBTFUL_CSV,
    HEADER,
    mistyped_csv,
)
from rwa_filer.dash import Workspace, create_app

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.dash import OpenedReturn


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path / "workspace")


#: How long a form waits for the work it starts. Long enough that every test of
#: a page's own behaviour sees the result of a form, never its progress page,
#: however slow the machine: the progress page has tests of its own
#: (test_tasks.py), which set it to zero.
SETTLED_SECONDS = 120.0


@pytest.fixture
def client(workspace: Workspace) -> TestClient:
    return TestClient(create_app(workspace, progress_after=SETTLED_SECONDS), base_url=BASE_URL)


@pytest.fixture
def broken_csv(tmp_path: Path) -> Path:
    path = tmp_path / "broken.csv"
    path.write_text(BROKEN_CSV)
    return path


@pytest.fixture
def clean_csv(tmp_path: Path) -> Path:
    path = tmp_path / "clean.csv"
    path.write_text(CLEAN_CSV)
    return path


@pytest.fixture
def broken(workspace: Workspace, broken_csv: Path) -> OpenedReturn:
    return workspace.open(broken_csv, HEADER)


@pytest.fixture
def mistyped(workspace: Workspace, tmp_path: Path) -> OpenedReturn:
    """A return with one figure typed wrong, which several rules agree on."""
    path = tmp_path / "mistyped.csv"
    path.write_text(mistyped_csv())
    return workspace.open(path, HEADER)


@pytest.fixture
def doubtful(workspace: Workspace, tmp_path: Path) -> OpenedReturn:
    """A return that can be filed, with one percentage that looks multiplied by 100."""
    path = tmp_path / "doubtful.csv"
    path.write_text(DOUBTFUL_CSV)
    return workspace.open(path, HEADER)
