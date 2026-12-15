"""Durable scopes keep complete outputs across restarts, corruption and concurrency."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import date
from decimal import Decimal
from importlib.metadata import PackageNotFoundError
from pathlib import Path

import polars as pl
import pytest
from tests.fixtures.api_validation.build_mandatory_only import write_mandatory_minimum

from rwa_calc import _checksums
from rwa_calc.api import batch, durable
from rwa_calc.api.batch import BatchRequest, ScopeSpec
from rwa_calc.api.durable import run_durable_batch
from rwa_calc.api.models import APIError, CalculationResponse, SummaryStatistics


@pytest.fixture
def book(tmp_path: Path) -> BatchRequest:
    source = tmp_path / "data"
    source.mkdir()
    write_mandatory_minimum(source)
    return BatchRequest(
        data_path=source,
        scopes=(ScopeSpec(framework="CRR"), ScopeSpec(framework="BASEL_3_1")),
        reporting_date=date(2027, 1, 1),
        log_level="WARNING",
    )


def _calculate(job: batch._ScopeJob) -> batch._JobOutcome:
    assert job.cache_dir is not None
    result = Path(job.cache_dir) / "last_results.parquet"
    pl.DataFrame({"ead_final": [100.0], "rwa_final": [50.0]}).write_parquet(result)
    return batch._JobOutcome(
        response=CalculationResponse(
            success=True,
            framework=job.framework,
            reporting_date=job.reporting_date,
            results_path=result,
            summary=SummaryStatistics(Decimal(100), Decimal(50), 1, Decimal("0.5")),
        )
    )


def test_real_scopes_restart_without_invoking_a_worker(
    book: BatchRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "out"
    first = run_durable_batch(book, directory)
    assert first.complete, first.results
    assert [r.status for r in first.results] == ["created", "created"]
    assert first.results[0].results_path != first.results[1].results_path
    for scope in first.results:
        assert scope.results_path and scope.receipt_path
        assert pl.read_parquet(scope.results_path)["rwa_final"].sum() > 0
        assert json.loads(scope.receipt_path.read_bytes())["outputs_sha256"]

    monkeypatch.setattr(batch, "_run_scope", lambda job: pytest.fail("Unexpected rerun"))
    again = run_durable_batch(book, directory)
    assert again.complete
    assert [r.status for r in again.results] == ["reused", "reused"]
    assert [r.results_path for r in again.results] == [r.results_path for r in first.results]


def test_repair_only_the_corrupt_scope(
    book: BatchRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(batch, "_run_scope", _calculate)
    directory = tmp_path / "out"
    first = run_durable_batch(book, directory)
    original = first.results[0].results_path
    assert original
    original.write_bytes(b"not parquet")
    repaired = run_durable_batch(book, directory)
    assert [r.status for r in repaired.results] == ["created", "reused"]
    assert repaired.results[0].results_path != original
    assert repaired.results[1].results_path == first.results[1].results_path
    receipt = repaired.results[0].receipt_path
    assert receipt
    receipt.write_text('{"attempt":"../000001"}')
    assert run_durable_batch(book, directory).results[0].status == "created"


def test_corrupt_manifest_or_changed_inputs_cannot_reuse_outputs(
    book: BatchRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(batch, "_run_scope", _calculate)
    directory = tmp_path / "out"
    source = Path(book.data_path) / "perimeter.json"
    source.write_bytes(b"AAA")
    first = run_durable_batch(book, directory)
    with pytest.raises(ValueError, match="manifest"):
        run_durable_batch(replace(book, scopes=book.scopes[::-1]), directory)
    original = source.stat()
    source.write_bytes(b"BBB")
    os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
    with pytest.raises(ValueError, match="manifest"):
        run_durable_batch(book, directory)
    source.write_bytes(b"AAA")
    first.manifest_path.write_bytes(b"{")
    with pytest.raises(ValueError, match="manifest"):
        run_durable_batch(book, directory)
    with pytest.raises(ValueError, match="disjoint"):
        run_durable_batch(book, Path(book.data_path) / "out")


def test_engine_identity_invalidates_when_native_is_installed_or_upgraded(
    book: BatchRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    native = None
    installed_version = _checksums.version

    def version(name: str) -> str:
        if name != "rwa-calc-native":
            return installed_version(name)
        if native is None:
            raise PackageNotFoundError(name)
        return native

    monkeypatch.setattr(_checksums, "version", version)
    monkeypatch.setattr(batch, "_run_scope", _calculate)
    directory = tmp_path / "fallback"
    first = run_durable_batch(book, directory)
    engine = json.loads(first.manifest_path.read_bytes())["engine"]
    assert engine["rwa_calc_native"] is None
    assert engine["python"] and engine["polars"] == pl.__version__
    native = "0.1.0"
    with pytest.raises(ValueError, match="manifest"):
        run_durable_batch(book, directory)
    run_durable_batch(book, tmp_path / "native")
    native = "0.2.0"
    with pytest.raises(ValueError, match="manifest"):
        run_durable_batch(book, tmp_path / "native")


def test_failed_attempt_is_invisible_and_retry_keeps_its_sibling(
    book: BatchRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(job: batch._ScopeJob) -> batch._JobOutcome:
        outcome = _calculate(job)
        if job.framework == "CRR":
            raise RuntimeError("stopped before commit")
        return outcome

    directory = tmp_path / "out"
    monkeypatch.setattr(batch, "_run_scope", failing)
    run = run_durable_batch(book, directory)
    assert not run.complete
    assert [r.status for r in run.results] == ["failed", "created"]
    assert run.results[0].error == "stopped before commit"
    assert len(list(directory.rglob("receipt.json"))) == 1
    monkeypatch.setattr(batch, "_run_scope", _calculate)
    assert [r.status for r in run_durable_batch(book, directory).results] == ["created", "reused"]


def test_blocking_error_on_a_successful_response_prevents_commit(
    book: BatchRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def flagged(job: batch._ScopeJob) -> batch._JobOutcome:
        outcome = _calculate(job)
        assert outcome.response
        error = APIError("DQ020", "Missing currency conversion", "error", "data_quality")
        return replace(outcome, response=replace(outcome.response, errors=[error]))

    monkeypatch.setattr(batch, "_run_scope", flagged)
    run = run_durable_batch(book, tmp_path / "out")
    assert not run.complete
    assert all(r.error and "DQ020" in r.error for r in run.results)
    assert not list((tmp_path / "out").rglob("receipt.json"))


def test_input_change_during_worker_prevents_commit(
    book: BatchRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def changed(job: batch._ScopeJob) -> batch._JobOutcome:
        (Path(book.data_path) / "new.csv").write_text("changed")
        return _calculate(job)

    monkeypatch.setattr(batch, "_run_scope", changed)
    with pytest.raises(ValueError, match="snapshot changed"):
        run_durable_batch(book, tmp_path / "out")
    assert not list((tmp_path / "out").rglob("receipt.json"))


def test_live_claim_is_skipped_and_lock_file_survives_restart(
    book: BatchRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "out"
    lock = directory / "000000" / "worker.lock"
    lock.parent.mkdir(parents=True)
    monkeypatch.setattr(batch, "_run_scope", _calculate)
    with durable._claim(lock) as acquired:
        assert acquired
        run = run_durable_batch(book, directory)
        assert not run.complete
        assert [r.status for r in run.results] == ["busy", "created"]
    assert lock.exists()
    assert [r.status for r in run_durable_batch(book, directory).results] == ["created", "reused"]


def test_process_crash_releases_claim(tmp_path: Path) -> None:
    lock = tmp_path / "worker.lock"
    # Bypass normal context-manager cleanup so this exercises the OS guarantee.
    script = """
import os, sys
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from rwa_calc.api.durable import _claim
with _claim(Path(sys.argv[1])) as acquired:
    os._exit(0 if acquired else 23)
"""
    subprocess.run([sys.executable, "-c", script, str(lock)], timeout=60, check=True)
    assert lock.exists()
    with durable._claim(lock) as acquired:
        assert acquired


def test_duplicate_slots_follow_reuse_setting(
    book: BatchRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(batch, "_run_scope", _calculate)
    repeated = replace(book, scopes=(book.scopes[0], book.scopes[0]))
    once = run_durable_batch(repeated, tmp_path / "once")
    assert once.complete and once.results[0].results_path == once.results[1].results_path
    twice = run_durable_batch(replace(repeated, reuse_runs=False), tmp_path / "twice")
    assert twice.complete and twice.results[0].results_path != twice.results[1].results_path
