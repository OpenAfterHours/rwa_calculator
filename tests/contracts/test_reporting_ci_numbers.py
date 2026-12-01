"""The quick monetary verdict must see changes that leave coverage counts untouched."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import polars as pl
import pytest
from scripts import _reporting_ci_measure as ci
from scripts.reporting_ci import check_report
from tests.acceptance.reporting import test_reporting_golden as golden

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "change,expected",
    [
        ("none", ""),
        ("amount", "float cell(s) exceed"),
        ("null", "null positions differ"),
        ("order", "column set/order differs"),
        ("sheet", "MISSING template frames"),
        ("type", "dtypes differ"),
        ("source", "bundle metadata changed"),
    ],
)
def test_quick_verdict_compares_real_frames_and_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str, expected: str
) -> None:
    run = ci.goldens.OWNED_RUNS[0]
    key = "corep__c02_00"
    frozen = pl.DataFrame({"row": ["0010", "0020"], "rwea": [250_000.0, None]})
    frames = {key: frozen}
    meta = {"corep": {"source": "observed"}, "pillar3": {}}
    golden._capture_frames(tmp_path, frames, meta)
    if change == "amount":
        frames[key] = frozen.with_columns(pl.col("rwea") + 1.0)
        assert frames[key]["rwea"].count() == frozen["rwea"].count()
    elif change == "null":
        frames[key] = frozen.with_columns(pl.col("rwea").reverse())
    elif change == "order":
        frames[key] = frozen.select("rwea", "row")
    elif change == "sheet":
        frames = {"corep__other_sheet": frozen}
    elif change == "type":
        frames[key] = frozen.with_columns(pl.col("rwea").cast(pl.Float32))
    elif change == "source":
        meta = {"corep": {"source": "missing"}, "pillar3": {}}
    monkeypatch.setattr(ci.goldens, "RUNS", (run,))
    monkeypatch.setattr(ci.goldens, "golden_dir", lambda _: tmp_path)
    monkeypatch.setattr(ci.goldens, "golden_frames", lambda _: (frames, meta))
    result = ci.measure_numbers(0)
    assert ci.check_numbers([result]) == int(bool(expected))
    if expected:
        assert expected in "\n".join(result["errors"])


def test_quick_verdict_refuses_incomplete_portfolio_roster() -> None:
    with pytest.raises(ValueError, match="every registered portfolio"):
        ci.check_numbers([])


def test_later_ci_job_rejects_another_gates_result_or_another_commit(tmp_path: Path) -> None:
    report = tmp_path / "numbers.json"
    report.write_text(json.dumps({"gate": "numbers", "revision": "A", "result": 0, "log": ""}))
    with pytest.raises(ValueError, match="Invalid numbers result"):
        check_report(tmp_path, "numbers", "B")
    report.write_text(json.dumps({"gate": "filing", "revision": "A", "result": 0, "log": ""}))
    with pytest.raises(ValueError, match="Invalid numbers result"):
        check_report(tmp_path, "numbers", "A")
