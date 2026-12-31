"""Unit tests for the calculation run index (rwa_calc.api.run_index).

The index answers "has this exact calculation already been run on this exact
data?" so the reconciliation flow can reuse a cached run instead of re-running
the pipeline. Reuse must be *conservative*: any parameter difference, any input
file change (mtime, size, added, removed), a failed run, or a vanished results
parquet must all miss.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

import rwa_calc
from rwa_calc.api import run_index
from rwa_calc.api.models import CalculationResponse, PerformanceMetrics, SummaryStatistics
from rwa_calc.contracts.bundles import OutputFloorSummary

# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture(autouse=True)
def clean_index() -> None:
    """Each test starts from an empty in-process index."""
    run_index.clear()


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A data directory with two parquet inputs (one nested, like config/)."""
    root = tmp_path / "data"
    (root / "config").mkdir(parents=True)
    pl.DataFrame({"id": ["1"]}).write_parquet(root / "exposures.parquet")
    pl.DataFrame({"id": ["1"]}).write_parquet(root / "config" / "model_permissions.parquet")
    return root


@pytest.fixture
def response(tmp_path: Path) -> CalculationResponse:
    """A successful CalculationResponse backed by a real results parquet."""
    results = tmp_path / "cache" / "last_results.parquet"
    results.parent.mkdir(parents=True)
    pl.DataFrame({"exposure_reference": ["LN-1"], "rwa_final": [1.0]}).write_parquet(results)
    return CalculationResponse(
        success=True,
        framework="CRR",
        reporting_date=date(2025, 1, 1),
        summary=SummaryStatistics(
            total_ead=Decimal("100"),
            total_rwa=Decimal("50"),
            exposure_count=1,
            average_risk_weight=Decimal("0.5"),
        ),
        results_path=results,
    )


def _fingerprint(data_dir: Path, **overrides: object) -> run_index.CalculationFingerprint:
    params: dict = {
        "data_path": data_dir,
        "framework": "CRR",
        "reporting_date": date(2025, 1, 1),
        "permission_mode": "standardised",
        "data_format": "parquet",
    }
    params.update(overrides)
    return run_index.compute_fingerprint(**params)


# =============================================================================
# Fingerprint behaviour
# =============================================================================


class TestComputeFingerprint:
    def test_stable_for_unchanged_inputs(self, data_dir: Path) -> None:
        # Two SEPARATE computations over the same untouched directory — the
        # determinism of the fingerprint is the property under test.
        first = _fingerprint(data_dir)
        second = _fingerprint(data_dir)

        assert first == second

    def test_signature_covers_nested_files(self, data_dir: Path) -> None:
        rels = {rel for rel, _, _ in _fingerprint(data_dir).data_signature}
        assert rels == {"exposures.parquet", "config/model_permissions.parquet"}

    def test_csv_format_signs_csv_files_only(self, data_dir: Path) -> None:
        (data_dir / "loans.csv").write_text("id\n1\n")
        rels = {rel for rel, _, _ in _fingerprint(data_dir, data_format="csv").data_signature}
        assert rels == {"loans.csv"}


# =============================================================================
# Register / find
# =============================================================================


class TestFindReusable:
    def test_roundtrip_hit(self, data_dir: Path, response: CalculationResponse) -> None:
        fp = _fingerprint(data_dir)
        run_index.register_calculation(fp, "run-1", response)

        hit = run_index.find_reusable(_fingerprint(data_dir))

        assert hit is not None
        assert hit.run_id == "run-1"
        assert hit.response is response
        assert isinstance(hit.completed_at, datetime)

    def test_param_mismatch_misses(self, data_dir: Path, response: CalculationResponse) -> None:
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        assert run_index.find_reusable(_fingerprint(data_dir, framework="BASEL_3_1")) is None
        assert run_index.find_reusable(_fingerprint(data_dir, permission_mode="irb")) is None
        assert (
            run_index.find_reusable(_fingerprint(data_dir, reporting_date=date(2025, 6, 30)))
            is None
        )

    def test_data_file_touch_misses(self, data_dir: Path, response: CalculationResponse) -> None:
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        target = data_dir / "exposures.parquet"
        stat = target.stat()
        os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

        assert run_index.find_reusable(_fingerprint(data_dir)) is None

    def test_data_file_content_change_misses(
        self, data_dir: Path, response: CalculationResponse
    ) -> None:
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        pl.DataFrame({"id": ["1", "2"]}).write_parquet(data_dir / "exposures.parquet")

        assert run_index.find_reusable(_fingerprint(data_dir)) is None

    def test_data_file_added_misses(self, data_dir: Path, response: CalculationResponse) -> None:
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        pl.DataFrame({"id": ["9"]}).write_parquet(data_dir / "collateral.parquet")

        assert run_index.find_reusable(_fingerprint(data_dir)) is None

    def test_data_file_removed_misses(self, data_dir: Path, response: CalculationResponse) -> None:
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        (data_dir / "config" / "model_permissions.parquet").unlink()

        assert run_index.find_reusable(_fingerprint(data_dir)) is None

    def test_failed_run_never_registered(
        self, data_dir: Path, response: CalculationResponse
    ) -> None:
        failed = CalculationResponse(
            success=False,
            framework=response.framework,
            reporting_date=response.reporting_date,
            summary=response.summary,
            results_path=response.results_path,
        )
        run_index.register_calculation(_fingerprint(data_dir), "run-1", failed)

        assert run_index.find_reusable(_fingerprint(data_dir)) is None

    def test_deleted_results_parquet_misses(
        self, data_dir: Path, response: CalculationResponse
    ) -> None:
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        Path(response.results_path).unlink()

        assert run_index.find_reusable(_fingerprint(data_dir)) is None

    def test_latest_registration_wins(self, data_dir: Path, response: CalculationResponse) -> None:
        fp = _fingerprint(data_dir)
        run_index.register_calculation(fp, "run-1", response)
        run_index.register_calculation(fp, "run-2", response)

        hit = run_index.find_reusable(fp)

        assert hit is not None
        assert hit.run_id == "run-2"


class TestFindLatestForParams:
    """Signature-blind lookup backing the UI's 'input data changed' note."""

    def test_hit_when_only_data_changed(
        self, data_dir: Path, response: CalculationResponse
    ) -> None:
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        pl.DataFrame({"id": ["1", "2"]}).write_parquet(data_dir / "exposures.parquet")
        stale_fp = _fingerprint(data_dir)

        assert run_index.find_reusable(stale_fp) is None  # the fresh lookup misses...
        hit = run_index.find_latest_for_params(stale_fp)  # ...but the params still match

        assert hit is not None
        assert hit.run_id == "run-1"

    def test_miss_when_params_differ(self, data_dir: Path, response: CalculationResponse) -> None:
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)

        stale_fp = _fingerprint(data_dir, framework="BASEL_3_1")

        assert run_index.find_latest_for_params(stale_fp) is None


# =============================================================================
# Persistence — the index survives a restart
# =============================================================================


def _response_at(
    tmp_path: Path,
    run_id: str,
    completed_at: datetime,
    *,
    output_floor_summary: OutputFloorSummary | None = None,
) -> CalculationResponse:
    """A successful response with a real results parquet and a pinned timestamp."""
    results = tmp_path / "state" / "runs" / run_id / "last_results.parquet"
    results.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({"exposure_reference": [run_id], "rwa_final": [1.0]}).write_parquet(results)
    return CalculationResponse(
        success=True,
        framework="CRR",
        reporting_date=date(2025, 1, 1),
        summary=SummaryStatistics(
            total_ead=Decimal("100"),
            total_rwa=Decimal("50"),
            exposure_count=1,
            average_risk_weight=Decimal("0.5"),
        ),
        results_path=results,
        performance=PerformanceMetrics(
            started_at=completed_at,
            completed_at=completed_at,
            duration_seconds=1.0,
            exposure_count=1,
        ),
        output_floor_summary=output_floor_summary,
    )


class TestPersistence:
    def test_roundtrip_across_restart(
        self, tmp_path: Path, data_dir: Path, response: CalculationResponse
    ) -> None:
        # Arrange — persistence on; one indexed run.
        state = tmp_path / "state"
        run_index.configure_persistence(state)
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)

        # Act — simulate a process restart: memory gone, then reload from disk.
        run_index.clear()
        assert run_index.find_reusable(_fingerprint(data_dir)) is None  # really gone
        run_index.configure_persistence(state)

        # Assert — the run is reusable again, with Decimal fidelity preserved.
        hit = run_index.find_reusable(_fingerprint(data_dir))
        assert hit is not None
        assert hit.run_id == "run-1"
        assert hit.response.success is True
        assert hit.response.summary.total_rwa == Decimal("50")
        assert hit.response.framework == "CRR"
        assert hit.response.reporting_date == date(2025, 1, 1)

    def test_corrupt_persist_file_is_ignored(self, tmp_path: Path, data_dir: Path) -> None:
        state = tmp_path / "state"
        state.mkdir()
        (state / "run_index.json").write_text("{not json", encoding="utf-8")

        run_index.configure_persistence(state)  # must not raise

        assert run_index.find_reusable(_fingerprint(data_dir)) is None

    def test_dead_results_are_dropped_on_load(
        self, tmp_path: Path, data_dir: Path, response: CalculationResponse
    ) -> None:
        state = tmp_path / "state"
        run_index.configure_persistence(state)
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        Path(response.results_path).unlink()

        run_index.clear()
        run_index.configure_persistence(state)

        assert run_index.find_reusable(_fingerprint(data_dir)) is None

    def test_cap_evicts_oldest_entry(self, tmp_path: Path, data_dir: Path) -> None:
        # Arrange — one more distinct fingerprint than the cap, oldest first.
        state = tmp_path / "state"
        run_index.configure_persistence(state)
        base = datetime(2026, 7, 10, 12, 0, 0)
        dates = [date(2025, 1, d) for d in range(1, run_index.MAX_INDEXED_RUNS + 2)]
        for i, d in enumerate(dates):
            run_index.register_calculation(
                _fingerprint(data_dir, reporting_date=d),
                f"run-{i}",
                _response_at(tmp_path, f"run-{i}", base.replace(minute=i)),
            )

        # Assert — the oldest fell out; the newest survive (in memory and on disk).
        assert run_index.find_reusable(_fingerprint(data_dir, reporting_date=dates[0])) is None
        assert run_index.find_reusable(_fingerprint(data_dir, reporting_date=dates[-1])) is not None
        run_index.clear()
        run_index.configure_persistence(state)
        assert run_index.find_reusable(_fingerprint(data_dir, reporting_date=dates[0])) is None
        assert run_index.find_reusable(_fingerprint(data_dir, reporting_date=dates[-1])) is not None

    def test_startup_sweep_removes_orphan_run_dirs(self, tmp_path: Path, data_dir: Path) -> None:
        # Arrange — one referenced run dir and one orphan under the runs root.
        state = tmp_path / "state"
        run_index.configure_persistence(state)
        response = _response_at(tmp_path, "run-1", datetime(2026, 7, 10, 12, 0, 0))
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        orphan = state / "runs" / "dead-run"
        orphan.mkdir(parents=True)
        (orphan / "last_results.parquet").write_bytes(b"junk")

        # Act — restart: the sweep runs at configure time.
        run_index.clear()
        run_index.configure_persistence(state)

        # Assert — the orphan is gone; the referenced run dir survives.
        assert not orphan.exists()
        assert Path(response.results_path).exists()
        assert run_index.find_reusable(_fingerprint(data_dir)) is not None

    def test_entries_lists_loaded_runs(
        self, tmp_path: Path, data_dir: Path, response: CalculationResponse
    ) -> None:
        state = tmp_path / "state"
        run_index.configure_persistence(state)
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)

        run_index.clear()
        run_index.configure_persistence(state)

        assert [e.run_id for e in run_index.entries()] == ["run-1"]

    def test_run_cache_dir_under_configured_root(self, tmp_path: Path) -> None:
        state = tmp_path / "state"
        run_index.configure_persistence(state)
        assert run_index.run_cache_dir("abc") == state / "runs" / "abc"

    def test_roundtrip_preserves_output_floor_summary(self, tmp_path: Path, data_dir: Path) -> None:
        """A Basel 3.1 run's output_floor_summary must survive a restart —
        otherwise the same run's Pillar 3 export has populated OV1/CMS1 floor
        rows before a restart and silently-null ones after."""
        # Arrange — configure_persistence FIRST: the startup orphan sweep runs
        # at that call and would otherwise delete a results dir pre-created
        # under state/runs/ before the state dir is configured (see
        # _sweep_orphan_run_dirs — it only protects dirs already in the loaded
        # index, so _response_at must run after configure_persistence, same
        # ordering as test_startup_sweep_removes_orphan_run_dirs).
        state = tmp_path / "state"
        run_index.configure_persistence(state)
        floor_summary = OutputFloorSummary(
            u_trea=900_000.0,
            s_trea=1_000_000.0,
            floor_pct=0.725,
            floor_threshold=725_000.0,
            shortfall=0.0,
            portfolio_floor_binding=False,
            floored_modelled_rwa=900_000.0,
            of_adj=12_345.0,
            sa_rwa_total=1_000_000.0,
            total_rwa_post_floor=900_000.0,
        )
        response = _response_at(
            tmp_path,
            "run-floor",
            datetime(2026, 7, 10, 12, 0, 0),
            output_floor_summary=floor_summary,
        )
        run_index.register_calculation(_fingerprint(data_dir), "run-floor", response)

        # Act — simulate a restart.
        run_index.clear()
        run_index.configure_persistence(state)

        # Assert — the reloaded entry carries an equal OutputFloorSummary.
        hit = run_index.find_reusable(_fingerprint(data_dir))
        assert hit is not None
        assert hit.response.output_floor_summary == floor_summary

    def test_roundtrip_without_output_floor_summary_stays_none(
        self, tmp_path: Path, data_dir: Path, response: CalculationResponse
    ) -> None:
        """A CRR run (no floor) must reload with output_floor_summary still None."""
        # Arrange
        assert response.output_floor_summary is None
        state = tmp_path / "state"
        run_index.configure_persistence(state)
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)

        # Act
        run_index.clear()
        run_index.configure_persistence(state)

        # Assert
        hit = run_index.find_reusable(_fingerprint(data_dir))
        assert hit is not None
        assert hit.response.output_floor_summary is None

    def test_old_persisted_file_without_output_floor_summary_key_still_loads(
        self, tmp_path: Path, data_dir: Path, response: CalculationResponse
    ) -> None:
        """Backward compat: a run_index.json written before this field existed
        has no "output_floor_summary" key in the response block at all — that
        must load as None (never a KeyError), not just an explicit null."""
        # Arrange — persist normally, then strip the key to mimic an old file.
        state = tmp_path / "state"
        run_index.configure_persistence(state)
        run_index.register_calculation(_fingerprint(data_dir), "run-1", response)
        persist_path = state / "run_index.json"
        raw = json.loads(persist_path.read_text(encoding="utf-8"))
        for entry in raw["entries"]:
            del entry["response"]["output_floor_summary"]
        persist_path.write_text(json.dumps(raw), encoding="utf-8")

        # Act — simulate a restart against the old-shaped file.
        run_index.clear()
        run_index.configure_persistence(state)

        # Assert — loads fine, floor summary is None.
        hit = run_index.find_reusable(_fingerprint(data_dir))
        assert hit is not None
        assert hit.response.output_floor_summary is None
        run_index.clear()
        assert run_index.run_cache_dir("abc") is None  # unconfigured -> caller falls back


def test_perimeter_manifest_changes_the_basel_run_fingerprint(data_dir):
    first = _fingerprint(data_dir, framework="BASEL_3_1")
    directory = data_dir / "reporting"
    directory.mkdir()
    manifest = directory / "perimeter.json"
    manifest.write_text('{"irb_permission":true}')
    second = _fingerprint(data_dir, framework="BASEL_3_1")
    assert second != first
    manifest.write_text('{"irb_permission":false}')
    assert _fingerprint(data_dir, framework="BASEL_3_1") != second


def test_restart_preserves_the_original_reporting_evidence_and_findings(tmp_path, data_dir):
    from dataclasses import replace

    from tests.integration.test_historical_reporting_evidence import _test_book, history

    from rwa_calc.api.models import APIError

    state = tmp_path / "state"
    run_index.configure_persistence(state)
    approved = history()
    approved = replace(approved, defaults=approved.defaults.clear())
    response = replace(
        _test_book(tmp_path, approved),
        errors=[APIError("DQ005", "Unresolved obligor", "error", "data_quality")],
    )
    fp = _fingerprint(data_dir, framework="BASEL_3_1", reporting_date=response.reporting_date)
    run_index.register_calculation(fp, "signed-run", response)
    run_index.clear()
    run_index.configure_persistence(state)
    restored = run_index.find_reusable(fp).response
    assert restored.errors == response.errors
    evidence = restored.reporting_evidence
    assert evidence is not None
    assert evidence.reference_date == response.reporting_date
    assert evidence.cohorts.equals(response.reporting_evidence.cohorts)
    assert evidence.defaults.equals(response.reporting_evidence.defaults)
    assert evidence.movements is None
    # A signed zero-event ledger must never become an unknown ledger on reload.
    snapshot = run_index.find_reusable(fp).evidence_directory
    assert snapshot is not None
    (snapshot / "defaults.parquet").unlink()
    run_index.clear()
    run_index.configure_persistence(state)
    assert run_index.find_reusable(fp) is None


@pytest.mark.parametrize(
    ("field_name", "legacy", "can_reuse"),
    [
        ("collateral_reference", True, False),
        ("exposure_reference", True, True),
        ("collateral_reference", False, True),
    ],
)
def test_restart_recalculates_legacy_collateral_duplicates_only(
    tmp_path, data_dir, response, field_name, legacy, can_reuse
):
    from dataclasses import replace

    from rwa_calc.api.models import APIError

    state = tmp_path / "state"
    run_index.configure_persistence(state)
    errors = [
        APIError("DQ004", "Duplicate key", "error", "data_quality", {"field_name": field_name})
    ]
    if not legacy:
        errors.append(APIError("CRM034", "Repeated deposit", "error", "crm"))
    fingerprint = _fingerprint(data_dir)
    run_index.register_calculation(fingerprint, "run-duplicate", replace(response, errors=errors))
    if legacy:
        index = state / "run_index.json"
        payload = json.loads(index.read_text(encoding="utf-8"))
        del payload["entries"][0]["response"]["deposit_reference_control_applied"]
        index.write_text(json.dumps(payload), encoding="utf-8")

    run_index.clear()
    run_index.configure_persistence(state)
    reused = run_index.find_reusable(fingerprint)
    if can_reuse:
        assert reused is not None
        assert reused.response.errors == errors
    else:
        assert reused is None


def _persist_then_edit(state, fingerprint, response, edit) -> None:
    """Save one run under *state*, then apply *edit* to its stored entry."""
    run_index.configure_persistence(state)
    run_index.register_calculation(fingerprint, "run-old", response)
    index = state / "run_index.json"
    payload = json.loads(index.read_text(encoding="utf-8"))
    edit(payload["entries"][0])
    index.write_text(json.dumps(payload), encoding="utf-8")
    run_index.clear()


def _as_release_0_3_34_wrote_it(entry: dict) -> None:
    for key in ("errors", "deposit_reference_control_applied", "evidence_directory"):
        del entry["response"][key]


def _with_unattributed_duplicate(entry: dict) -> None:
    entry["response"]["errors"] = [
        {
            "code": "DQ004",
            "message": "Duplicate key",
            "severity": "error",
            "category": "data_quality",
            "details": {"field_name": "collateral_reference"},
        }
    ]
    del entry["response"]["deposit_reference_control_applied"]


@pytest.mark.parametrize("edit", [_as_release_0_3_34_wrote_it, _with_unattributed_duplicate])
def test_a_run_saved_by_an_earlier_release_is_dropped_without_a_warning(
    tmp_path, data_dir, response, caplog, edit
):
    fingerprint = _fingerprint(data_dir)
    _persist_then_edit(tmp_path / "state", fingerprint, response, edit)

    with caplog.at_level(logging.INFO, logger=run_index.logger.name):
        run_index.configure_persistence(tmp_path / "state")

    assert run_index.find_reusable(fingerprint) is None
    (record,) = caplog.records
    assert record.levelno == logging.INFO
    assert record.exc_info is None
    assert "1 saved run(s) from an earlier version" in record.getMessage()


def test_a_damaged_entry_is_still_a_warning(tmp_path, data_dir, response, caplog):
    fingerprint = _fingerprint(data_dir)
    _persist_then_edit(
        tmp_path / "state", fingerprint, response, lambda entry: entry["response"].pop("summary")
    )

    with caplog.at_level(logging.INFO, logger=run_index.logger.name):
        run_index.configure_persistence(tmp_path / "state")

    assert run_index.find_reusable(fingerprint) is None
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert "skipping malformed run-index entry" in record.getMessage()


@pytest.mark.parametrize("saved_version", ["0.4.0", None])
def test_a_run_another_version_calculated_is_kept_but_not_reused(
    tmp_path, data_dir, response, saved_version
):
    """The rules can change between releases: the same inputs need a new calculation."""

    def calculated_by_another_version(entry: dict) -> None:
        if saved_version is None:  # Saved before the version was recorded.
            del entry["response"]["calculator_version"]
        else:
            entry["response"]["calculator_version"] = saved_version

    fingerprint = _fingerprint(data_dir)
    _persist_then_edit(tmp_path / "state", fingerprint, response, calculated_by_another_version)

    run_index.configure_persistence(tmp_path / "state")

    assert run_index.find_reusable(fingerprint) is None
    # Its results page still opens, and the form can say why it is not offered.
    (kept,) = run_index.entries()
    assert kept.run_id == "run-old"
    assert kept.response.calculator_version == saved_version
    assert run_index.find_latest_for_params(fingerprint) == kept


def test_calculating_again_replaces_a_run_another_version_calculated(data_dir, response):
    fingerprint = _fingerprint(data_dir)
    older = dataclasses.replace(response, calculator_version="0.4.0")
    run_index.register_calculation(fingerprint, "run-old", older)

    run_index.register_calculation(fingerprint, "run-new", response)

    hit = run_index.find_reusable(fingerprint)
    assert hit is not None
    assert hit.run_id == "run-new"
    assert hit.response.calculator_version == rwa_calc.__version__
