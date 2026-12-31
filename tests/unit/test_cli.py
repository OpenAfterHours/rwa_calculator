"""
Unit tests: the ``rwa-calc`` command line.

Pipeline position:
    shell -> rwa_calc.cli.main -> rwa_calc.ui.app.main.main (``ui``)

Key responsibilities:
- ``rwa-calc ui`` starts the web UI, and is the only thing that does
- The declared console scripts are the ones the documentation tells a user to
  run: ``uvx rwa-calc`` works only while a script has the distribution's own
  name, and ``rwa-ui`` stays for those who already use it

References:
- docs/specifications/interfaces.md — CLI
- https://docs.astral.sh/uv/guides/tools/
"""

from __future__ import annotations

import tomllib
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

import rwa_calc
from rwa_calc import cli
from rwa_calc.ui.app import main as ui_main

_PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


@pytest.fixture
def ui_starts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record each start of the UI server in place of starting it."""
    starts: list[str] = []
    monkeypatch.setattr(ui_main, "main", lambda: starts.append("ui"))
    return starts


@pytest.fixture
def project() -> dict:
    """The ``[project]`` table of the distribution's ``pyproject.toml``."""
    return tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))["project"]


def test_ui_command_starts_the_web_ui(ui_starts: list[str]) -> None:
    exit_code = cli.main(["ui"])

    assert exit_code == 0
    assert ui_starts == ["ui"]


def test_no_command_prints_the_commands_and_starts_nothing(
    ui_starts: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = cli.main([])

    assert exit_code == 0
    assert "usage: rwa-calc" in capsys.readouterr().out
    assert ui_starts == []


def test_unknown_command_is_a_usage_error_naming_the_valid_one(
    ui_starts: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["rwa-ui"])

    assert stopped.value.code == 2
    assert "ui" in capsys.readouterr().err.split("choose from")[-1]
    assert ui_starts == []


def test_version_is_the_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--version"])

    assert stopped.value.code == 0
    assert capsys.readouterr().out.strip() == f"rwa-calc {rwa_calc.__version__}"


def test_a_console_script_has_the_distribution_name(project: dict) -> None:
    """``uvx NAME`` runs the script called NAME from the distribution called NAME."""
    target = project["scripts"][project["name"]]

    assert EntryPoint(project["name"], target, "console_scripts").load() is cli.main


def test_rwa_ui_still_starts_the_same_ui(project: dict) -> None:
    target = project["scripts"]["rwa-ui"]

    assert EntryPoint("rwa-ui", target, "console_scripts").load() is ui_main.main
