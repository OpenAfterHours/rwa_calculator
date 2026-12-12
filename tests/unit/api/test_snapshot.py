"""Approval covers the effective calculation, evidence and immutable outputs."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

import pytest
from tests.fixtures.api_validation.build_mandatory_only import write_mandatory_minimum

from rwa_calc.api.service import CreditRiskCalc
from rwa_calc.api.snapshot import approve_snapshot, capture_snapshot, verify_snapshot

if TYPE_CHECKING:
    from pathlib import Path

_KEY = b"test-key" * 4


@pytest.fixture
def case(tmp_path: Path) -> tuple[CreditRiskCalc, Path, Path]:
    source = tmp_path / "inputs"
    source.mkdir()
    write_mandatory_minimum(source)
    taxonomy = tmp_path / "taxonomy.zip"
    taxonomy.write_bytes(b"version1")
    return (
        CreditRiskCalc(source, "BASEL_3_1", date(2027, 3, 31), cache_dir=tmp_path / "usual"),
        tmp_path / "run",
        taxonomy,
    )


def test_approved_snapshot_detects_replacement(case) -> None:
    calc, dest, taxonomy = case
    digest = capture_snapshot(calc, dest, taxonomy=taxonomy)
    manifest = json.loads((dest / "snapshot.json").read_text(encoding="utf-8"))
    assert manifest["rulepack_hash"] and manifest["engine"]["calculator_sha256"]
    assert manifest["effective_config"]["reporting_date"] == "2027-03-31"
    assert "enable_collateral_link_splitting" in manifest["effective_config"]
    assert manifest["sheets"] and "c_02_00" in manifest["sheets"]
    assert not list((dest.parent / "usual").iterdir())
    with pytest.raises(FileExistsError):
        capture_snapshot(calc, dest, taxonomy=taxonomy)
    with pytest.raises(ValueError, match="digest"):
        approve_snapshot(dest, expected="0" * 64, reviewer="ops", key=_KEY)
    approval = approve_snapshot(dest, expected=digest, reviewer="ops", key=_KEY)
    verify_snapshot(dest, approval, key=_KEY, inputs=calc.data_path, taxonomy=taxonomy)
    with pytest.raises(ValueError, match="signature"):
        verify_snapshot(
            dest,
            replace(approval, reviewer="substitute"),
            key=_KEY,
            inputs=calc.data_path,
            taxonomy=taxonomy,
        )
    with pytest.raises(ValueError, match="signature"):
        verify_snapshot(dest, approval, key=b"x" * 32, inputs=calc.data_path, taxonomy=taxonomy)
    taxonomy.write_bytes(b"version2")
    with pytest.raises(ValueError, match="taxonomy"):
        verify_snapshot(dest, approval, key=_KEY, inputs=calc.data_path, taxonomy=taxonomy)
    taxonomy.write_bytes(b"version1")
    evidence = calc.data_path / "reporting"
    evidence.mkdir(exist_ok=True)
    (evidence / "perimeter.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="inputs"):
        verify_snapshot(dest, approval, key=_KEY, inputs=calc.data_path, taxonomy=taxonomy)
    (dest / "artifacts" / "unexpected").write_bytes(b"extra")
    with pytest.raises(ValueError, match="artifacts"):
        approve_snapshot(dest, expected=digest, reviewer="ops", key=_KEY)


def test_failed_or_changing_run_never_publishes(case, monkeypatch) -> None:
    calc, dest, taxonomy = case
    original = CreditRiskCalc.calculate

    def changed(self):
        result = original(self)
        taxonomy.write_bytes(b"version2")
        return result

    monkeypatch.setattr(CreditRiskCalc, "calculate", changed)
    with pytest.raises(ValueError, match="changed"):
        capture_snapshot(calc, dest, taxonomy=taxonomy)
    assert not dest.exists()
    with pytest.raises(ValueError, match="outside"):
        capture_snapshot(calc, calc.data_path / "nested", taxonomy=taxonomy)


def test_failure_never_creates_an_approvable_directory(case) -> None:
    calc, dest, taxonomy = case
    calc.permission_mode = "irb"  # The fixture has no model permissions.
    with pytest.raises(ValueError, match="Failed or empty"):
        capture_snapshot(calc, dest, taxonomy=taxonomy)
    assert not dest.exists()
