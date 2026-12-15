"""Unit tests for the batch driver (rwa_calc.api.batch).

The driver fans N independent scoped calculations out over a
``ProcessPoolExecutor`` and returns one handle per scope, in input order. What
these tests pin:

- **Input-order preservation** — and, more to the point, that each result
  carries *its own* scope's response. Order alone is trivially preserved by
  building the results from the input list; the failure mode worth detecting is
  a slot/outcome misalignment, so every order assertion checks a marker that
  came back from the run. The serial-path order tests cannot tell "assembled by
  run_id" from "assembled by completion order", because on that path the two
  coincide — ``test_input_order_survives_a_reversed_completion_order`` is the
  one that can, over a real pool whose workers finish backwards.
- **Per-scope failure isolation** — a worker that raises, and a worker that
  dies HARD (``os._exit``, standing in for the SIGSEGV ``engine/materialise.py``
  documents), must each cost exactly one scope. The hard case is the one that
  needed work: it breaks the whole pool, so the bystanders have to be recovered
  rather than merely reported.
- **Serial/parallel equivalence** — over a REAL pipeline and a REAL process
  pool, asserting the worker pids differ from this process's. Without that
  check the test would pass just as happily if the parallel path had silently
  degraded to serial, which is the one thing it exists to rule out.
- **The start method** — every worker is SPAWNED, on every platform and
  interpreter, asserted both on the arguments the pool is built with and on what
  a real worker reports. Left to the default, a batch hangs on Linux under
  Python 3.13 (``fork``), and every real-pool test here passed regardless,
  because nothing ran them there; see ``TestWorkerStartMethod``.
- **The worker Polars cap** — asserted inside a real worker against an uncapped
  control measured in the same session, with the cap chosen so that the control's
  value cannot satisfy it. Deliberately independent of this process's
  environment; see ``TestWorkerPolarsCap`` for the CI failure that taught us why.
- **Both sides of the run index** — a successful run is written, a failed one
  and an undispatched one are not.
- **max_workers bounding** — against a monkeypatched ``os.cpu_count`` so the
  assertions pin the intended policy rather than this box's core count.

Six groups spawn real processes: ``TestSerialParallelEquivalence`` (a real
pipeline, two workers), ``TestHardWorkerExit`` (one pool plus one recovery pool
per lost scope, hence the ~20s), ``TestDeadlockedWorkerBound`` (a 3s bound,
then one recovery pool per lost scope), ``TestWorkerStartMethod``,
``TestWorkerPolarsCap``, and the reversed-completion order test. They are
deliberately NOT skipped under xdist — a skipped test of the parallel path is
indistinguishable from a passing one that never ran anything, and the whole
file is ~50s for that reason. Everything else monkeypatches ``_run_scope`` or
replaces the executor.

**Every test here runs under a bound that ENDS a stuck worker** — the autouse
``bounded_pool_wait`` fixture (P5.73). The product contains a worker that DIES
(``BrokenProcessPool`` -> recovery -> ``BATCH005``) but not one that DEADLOCKS:
that one stays alive and silent, and an unbounded test waits on it for ever.
Under xdist ``--dist=loadfile`` that is one worker going quiet and the run
stalling at ~99%, which reads as a slow box, not as a red test (escape log
2026-11-13 — the forked-Polars hang presented exactly so). The bound has to
TERMINATE the worker, not merely raise in this process: ``ProcessPoolExecutor``'s
``with`` exit is ``shutdown(wait=True)``, which waits on that same worker, so a
bound that only raises — pytest-timeout's default ``signal`` method, a bare
``as_completed(timeout=)`` — raises and then hangs again on the way out
(measured, CPython 3.13). ``TestDeadlockedWorkerBound`` proves the bound against
a worker that never returns.
"""

from __future__ import annotations

import contextlib
import dataclasses
import multiprocessing
import os
import pickle
import threading
import time
from concurrent.futures import Future
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

import _batch_probe
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from rwa_calc import worker_bootstrap
from rwa_calc.api import batch, run_index
from rwa_calc.api.batch import (
    DEFAULT_MAX_WORKERS,
    BatchRequest,
    ScopeSpec,
    resolve_max_workers,
    run_batch,
)
from rwa_calc.api.models import CalculationResponse, SummaryStatistics
from rwa_calc.domain.enums import ReportingBasis
from rwa_calc.worker_bootstrap import configure_worker_process

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

# How long one test may keep worker processes before the watchdog ends them.
# About 10x the slowest real-pool test measured on a loaded 4-CPU box
# (TestHardWorkerExit, ~18s): a spurious firing is a red test, so the bound is
# generous; what it buys is that a deadlock fails at all.
POOL_WAIT_BOUND_SECONDS = 180.0

# Once the bound has passed, how often the watchdog sweeps again. It must keep
# sweeping rather than fire once: ending a deadlocked pool sends its scopes to
# ``_recover_lost_scopes``, which starts a fresh one-worker pool per scope — and
# whatever deadlocked the first pool deadlocks those too (measured under
# ``fork``: one hang in the batch's pool, then one in each recovery pool).
WATCHDOG_SWEEP_SECONDS = 0.5

# =============================================================================
# Fixtures and helpers
# =============================================================================


@pytest.fixture(autouse=True)
def clean_index() -> None:
    """Each test starts from an empty in-process run index."""
    run_index.clear()


@pytest.fixture(autouse=True)
def bounded_pool_wait(request: pytest.FixtureRequest) -> Iterator[_PoolWatchdog]:
    """Turn a deadlocked worker into a named failure instead of a stalled run.

    Autouse, so a real-pool test added later is bounded without anyone
    remembering to ask. The watchdog ends the stuck workers, which hands control
    back to the test (its pool wait raises ``BrokenProcessPool``, or
    ``run_batch`` returns with the scopes failed), and then this teardown fails
    the test whatever its own assertions made of that — so a test the watchdog
    had to rescue can never pass.
    """
    with _PoolWatchdog(POOL_WAIT_BOUND_SECONDS) as watchdog:
        yield watchdog
    if watchdog.fired:
        pytest.fail(
            f"{request.node.nodeid} was still running worker processes "
            f"{POOL_WAIT_BOUND_SECONDS:.0f}s after it started: a worker DEADLOCKED "
            "(it stopped making progress without exiting). The watchdog terminated "
            f"{len(watchdog.terminated)} worker process(es), pids {watchdog.terminated}, "
            "to end the wait; unbounded, this test hangs instead of failing "
            "(P5.73; docs/development/escape-log.md, 2026-11-13).",
            pytrace=False,
        )


class _PoolWatchdog:
    """Ends every worker process still alive once *bound_seconds* have passed.

    A bound that only RAISES in this process does not end a deadlocked pool:
    ``ProcessPoolExecutor.__exit__`` is ``shutdown(wait=True)``, which joins a
    manager thread that will not finish while a work item is still running, so
    the exception unwinds straight into a second, identical hang. Abandoning the
    executor does not escape either — ``concurrent.futures.process`` joins every
    live manager thread at interpreter exit. What does work is ending the
    workers: the pool's manager thread sees the sentinel fire, marks the pool
    broken and fails every pending future with ``BrokenProcessPool``, which
    releases whatever was waiting. Python 3.13 has no
    ``ProcessPoolExecutor.terminate_workers`` (3.14+), and a test cannot reach
    the pool ``run_batch`` builds, hence ``multiprocessing.active_children()``.

    That is process-global, which is safe here and would not be in product code:
    under ``--dist=loadfile`` this file runs serially on one xdist worker (and
    under ``-n 0`` the whole session is serial), so every child of this process
    alive during a test is that test's. A child seen a second time is killed
    rather than terminated, for a worker that ignores SIGTERM.

    After the first sweep it keeps sweeping every ``WATCHDOG_SWEEP_SECONDS``
    until disarmed, so the recovery pools a broken batch starts are ended as
    fast as they appear rather than after a fresh bound each. Disarming is
    leaving the ``with`` block; ``fired_at`` (``time.monotonic()`` at the first
    sweep) and ``terminated`` (pids, in the order they were ended) stay readable.
    """

    def __init__(self, bound_seconds: float) -> None:
        self.bound_seconds = bound_seconds
        self.terminated: list[int] = []
        self.fired_at: float | None = None
        self._disarmed = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="pool-watchdog", daemon=True)

    @property
    def fired(self) -> bool:
        """True once the bound passed with the watchdog still armed."""
        return self.fired_at is not None

    def __enter__(self) -> _PoolWatchdog:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._disarmed.set()
        self._thread.join()

    def _watch(self) -> None:
        if self._disarmed.wait(self.bound_seconds):
            return
        self.fired_at = time.monotonic()
        while True:
            self._end_children()
            if self._disarmed.wait(WATCHDOG_SWEEP_SECONDS):
                return

    def _end_children(self) -> None:
        for child in multiprocessing.active_children():
            # The pool's own manager thread may reap or close the process
            # between the listing and the signal; either way it is ending.
            with contextlib.suppress(ValueError, OSError):
                if child.pid in self.terminated:
                    child.kill()
                    continue
                child.terminate()
                if child.pid is not None:
                    self.terminated.append(child.pid)


def _response(marker: str, framework: str = "CRR") -> CalculationResponse:
    """A successful response tagged with *marker* in ``reporting_entity``.

    The marker is what makes an order assertion meaningful: it travels back
    from the (faked) run, so a result holding the wrong scope's response fails.
    """
    return CalculationResponse(
        success=True,
        framework=framework,
        reporting_date=date(2025, 1, 1),
        summary=SummaryStatistics(
            total_ead=Decimal("100"),
            total_rwa=Decimal("50"),
            exposure_count=1,
            average_risk_weight=Decimal("0.5"),
        ),
        # Deliberately absent: run_index.find_reusable drops an entry whose
        # results parquet does not exist, so faked runs cannot leak across tests.
        results_path=Path("no-such-results.parquet"),
        reporting_entity=marker,
    )


def _entity_scopes(*names: str) -> tuple[ScopeSpec, ...]:
    """One scope per entity name, all on the consolidated basis."""
    return tuple(
        ScopeSpec(reporting_entity=name, reporting_basis=ReportingBasis.CONSOLIDATED)
        for name in names
    )


def _request(scopes: Sequence[ScopeSpec], tmp_path: Path, **kwargs: object) -> BatchRequest:
    """A BatchRequest over *scopes* with the shared inputs the fakes ignore."""
    return BatchRequest(
        scopes=tuple(scopes),
        data_path=tmp_path,
        reporting_date=date(2025, 1, 1),
        **kwargs,  # type: ignore[arg-type]
    )


def _fake_run(calls: list[str]) -> object:
    """A ``_run_scope`` stand-in recording each dispatched entity."""

    def run(job: batch._ScopeJob) -> batch._JobOutcome:
        calls.append(job.reporting_entity or "<unscoped>")
        return batch._JobOutcome(
            response=_response(job.reporting_entity or "<unscoped>", job.framework),
            worker_pid=os.getpid(),
        )

    return run


# =============================================================================
# max_workers bounding
# =============================================================================


class TestResolveMaxWorkers:
    """``resolve_max_workers`` is the whole of the bounding policy."""

    @pytest.fixture(autouse=True)
    def sixteen_cores(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Pin the core count so the assertions are about policy, not this box."""
        monkeypatch.setattr(batch.os, "cpu_count", lambda: 16)

    def test_default_is_the_memory_bound_not_the_core_count(self) -> None:
        """16 cores must not mean 16 workers — each holds a full result frame."""
        assert resolve_max_workers(None, 100) == DEFAULT_MAX_WORKERS
        assert DEFAULT_MAX_WORKERS < 16

    def test_never_exceeds_the_number_of_runs(self) -> None:
        """A worker with no job is pure spawn cost."""
        assert resolve_max_workers(8, 2) == 2
        assert resolve_max_workers(None, 3) == 3

    def test_explicit_request_is_capped_at_the_core_count(self) -> None:
        """A caller cannot ask for more resident sets than the box has cores."""
        assert resolve_max_workers(64, 64) == 16

    def test_explicit_request_below_the_default_is_honoured(self) -> None:
        """The default is a default, not a floor."""
        assert resolve_max_workers(2, 10) == 2

    def test_a_single_run_is_serial(self) -> None:
        """One run never justifies a pool, whatever was asked for."""
        assert resolve_max_workers(8, 1) == 1
        assert resolve_max_workers(8, 0) == 1

    def test_below_one_is_a_programming_error(self) -> None:
        """The serial path is max_workers=1; 0 is a mistake, not a mode."""
        with pytest.raises(ValueError, match="must be >= 1"):
            resolve_max_workers(0, 4)
        with pytest.raises(ValueError, match="must be >= 1"):
            resolve_max_workers(-1, 4)


class TestRequestValidation:
    """Construction-time guards, before anything is dispatched."""

    def test_max_workers_below_one_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="must be >= 1"):
            _request(_entity_scopes("E1"), tmp_path, max_workers=0)

    def test_zero_polars_threads_rejected(self, tmp_path: Path) -> None:
        """Polars accepts 0 at import and then panics at compute time."""
        with pytest.raises(ValueError, match="panics at compute time"):
            _request(_entity_scopes("E1"), tmp_path, worker_polars_threads=0)

    def test_entity_without_basis_rejected(self) -> None:
        """Same rule the REST layer enforces as a 422, applied at construction."""
        with pytest.raises(ValueError, match="requires reporting_basis"):
            ScopeSpec(reporting_entity="E1")

    def test_scopes_are_normalised_to_a_tuple(self, tmp_path: Path) -> None:
        request = _request(list(_entity_scopes("E1", "E2")), tmp_path)
        assert isinstance(request.scopes, tuple)

    def test_no_scopes_is_an_empty_batch_not_an_error(self, tmp_path: Path) -> None:
        result = run_batch(_request((), tmp_path))
        assert len(result) == 0
        assert result.parallel is False


# =============================================================================
# Order, isolation and dedup — serial path, faked runs
# =============================================================================


class TestOrderAndIsolation:
    """The two guarantees the batch API makes about its result list."""

    def test_results_carry_their_own_scopes_response_in_input_order(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        monkeypatch.setattr(batch, "_run_scope", _fake_run(calls))

        result = run_batch(
            _request(_entity_scopes("E1", "E2", "E3", "E4"), tmp_path, max_workers=1)
        )

        assert [r.scope.reporting_entity for r in result] == ["E1", "E2", "E3", "E4"]
        # The marker travelled back from the run, so this also rules out a
        # slot/outcome misalignment that a pure order check would miss.
        assert [r.response.reporting_entity for r in result.results] == [  # type: ignore[union-attr]
            "E1",
            "E2",
            "E3",
            "E4",
        ]
        assert calls == ["E1", "E2", "E3", "E4"]

    def test_one_raising_scope_costs_exactly_one_result(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def run(job: batch._ScopeJob) -> batch._JobOutcome:
            if job.reporting_entity == "E2":
                raise RuntimeError("boom")
            return batch._JobOutcome(response=_response(job.reporting_entity or ""))

        monkeypatch.setattr(batch, "_run_scope", run)

        result = run_batch(
            _request(_entity_scopes("E1", "E2", "E3", "E4"), tmp_path, max_workers=1)
        )

        assert [r.success for r in result] == [True, False, True, True]
        failed = result.results[1]
        assert failed.response is None
        assert failed.error is not None
        assert failed.error.code == batch.ERROR_SCOPE_FAILED
        assert "boom" in failed.error.message
        # The surviving three still carry their own results.
        assert [r.response.reporting_entity for r in result.succeeded] == ["E1", "E3", "E4"]  # type: ignore[union-attr]

    def test_a_failed_calculation_is_not_a_dispatch_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """success=False is a run that happened; response=None is one that did not."""
        failed = dataclasses.replace(_response("E1"), success=False)
        monkeypatch.setattr(
            batch, "_run_scope", lambda job: batch._JobOutcome(response=failed, worker_pid=1)
        )

        result = run_batch(_request(_entity_scopes("E1"), tmp_path, max_workers=1))

        assert result.results[0].success is False
        assert result.results[0].response is failed
        assert result.results[0].error is None

    def test_duplicate_scopes_are_run_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        monkeypatch.setattr(batch, "_run_scope", _fake_run(calls))

        result = run_batch(_request(_entity_scopes("E1", "E2", "E1"), tmp_path, max_workers=1))

        assert calls == ["E1", "E2"]
        assert len(result) == 3
        assert result.results[0].run_id == result.results[2].run_id
        assert [r.response.reporting_entity for r in result.results] == ["E1", "E2", "E1"]  # type: ignore[union-attr]

    def test_reuse_runs_false_dispatches_every_scope(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        monkeypatch.setattr(batch, "_run_scope", _fake_run(calls))

        result = run_batch(
            _request(_entity_scopes("E1", "E1"), tmp_path, max_workers=1, reuse_runs=False)
        )

        assert calls == ["E1", "E1"]
        assert result.results[0].run_id != result.results[1].run_id

    def test_input_order_survives_a_reversed_completion_order(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The "in input order" guarantee, over a REAL pool that finishes backwards.

        The three ordering assertions above run the serial path, where
        completion order IS input order — so they cannot distinguish "assembled
        by run_id" from "assembled by completion". This one can: three scopes go
        to three real workers with staggered sleeps, so the last submitted
        finishes first. If ``_assemble`` ever zipped results positionally onto
        completion order, the entities would come back E3, E2, E1.

        ``_batch_probe.staggered_run`` replaces ``_run_scope`` in the batch
        module's globals; ``_run_parallel`` resolves that name at call time and
        pickles it by reference, so the workers really do run the probe. It
        rendezvouses under ``cache_root`` before sleeping — hence both that
        argument and ``max_workers`` matching the scope count, which
        ``_batch_probe.BARRIER_SIZE`` pins.
        """
        monkeypatch.setattr(batch, "_run_scope", _batch_probe.staggered_run)
        scopes = _entity_scopes("E1", "E2", "E3")
        assert len(scopes) == _batch_probe.BARRIER_SIZE

        result = run_batch(
            _request(
                scopes,
                tmp_path,
                max_workers=_batch_probe.BARRIER_SIZE,
                cache_root=tmp_path / "rendezvous",
            )
        )

        assert result.parallel is True
        assert all(r.worker_pid not in (None, os.getpid()) for r in result)
        assert [r.response.reporting_entity for r in result.results] == ["E1", "E2", "E3"]  # type: ignore[union-attr]

        # Proof the stagger did what it claims: had every worker finished in
        # submission order, the assertion above would hold for the wrong reason.
        finished = [r.response.performance.completed_at for r in result.results]  # type: ignore[union-attr]
        assert finished == sorted(finished, reverse=True), finished

    def test_scope_reaches_the_worker_intact(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The entity/basis/framework a caller asked for is what the job carries."""
        jobs: list[batch._ScopeJob] = []

        def run(job: batch._ScopeJob) -> batch._JobOutcome:
            jobs.append(job)
            return batch._JobOutcome(response=_response(job.reporting_entity or ""))

        monkeypatch.setattr(batch, "_run_scope", run)
        scopes = (
            ScopeSpec(
                reporting_entity="SOLO-1",
                reporting_basis=ReportingBasis.INDIVIDUAL,
                framework="BASEL_3_1",
            ),
            ScopeSpec(reporting_entity="GRP", reporting_basis=ReportingBasis.CONSOLIDATED),
        )

        run_batch(_request(scopes, tmp_path, framework="CRR", max_workers=1))

        assert [(j.reporting_entity, j.reporting_basis, j.framework) for j in jobs] == [
            ("SOLO-1", "individual", "BASEL_3_1"),
            ("GRP", "consolidated", "CRR"),
        ]


# =============================================================================
# Run-index reuse
# =============================================================================


class TestRunIndexReuse:
    """Both sides of the index: what the batch reads, and what it writes back."""

    @staticmethod
    def _fingerprint(tmp_path: Path, entity: str) -> run_index.CalculationFingerprint:
        return run_index.compute_fingerprint(
            data_path=tmp_path,
            framework="CRR",
            reporting_date=date(2025, 1, 1),
            permission_mode="standardised",
            data_format="parquet",
            reporting_entity=entity,
            reporting_basis="consolidated",
        )

    @pytest.mark.parametrize("basel_default", [False, True])
    def test_mixed_batch_perimeter_change_invalidates_only_basel(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, basel_default: bool
    ) -> None:
        """A change to the signed perimeter affects Basel evidence under either default."""
        portfolio = tmp_path / "portfolio"
        perimeter = portfolio / "reporting" / "perimeter.json"
        perimeter.parent.mkdir(parents=True)
        perimeter.write_text('{"expected_u_trea":100}', encoding="utf-8")
        results_path = tmp_path / "stub.parquet"
        results_path.touch()  # Only existence is checked on cache lookup.

        def run(job: batch._ScopeJob) -> batch._JobOutcome:
            response = dataclasses.replace(
                _response("E1", job.framework),
                reporting_date=job.reporting_date,
                results_path=results_path,
            )
            return batch._JobOutcome(response=response, worker_pid=1)

        monkeypatch.setattr(batch, "_run_scope", run)
        request = BatchRequest(
            scopes=(ScopeSpec(framework="CRR"), ScopeSpec(framework="BASEL_3_1")),
            framework="BASEL_3_1" if basel_default else "CRR",
            data_path=portfolio,
            reporting_date=date(2027, 3, 31),
            max_workers=1,
        )
        assert [r.reused for r in run_batch(request)] == [False, False]
        assert [r.reused for r in run_batch(request)] == [True, True]

        # Change the size so the test also works with coarse file timestamps.
        perimeter.write_text('{"expected_u_trea":120000}', encoding="utf-8")
        assert [r.reused for r in run_batch(request)] == [True, False]

    def test_a_successful_run_is_written_to_the_index(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The write side — otherwise the read side below could never fire."""
        results_path = tmp_path / "cache" / "last_results.parquet"
        results_path.parent.mkdir(parents=True)
        results_path.write_bytes(b"only existence is checked")
        good = dataclasses.replace(_response("E1"), results_path=results_path)
        monkeypatch.setattr(
            batch, "_run_scope", lambda job: batch._JobOutcome(response=good, worker_pid=1)
        )

        result = run_batch(_request(_entity_scopes("E1"), tmp_path, max_workers=1))

        indexed = run_index.find_reusable(self._fingerprint(tmp_path, "E1"))
        assert indexed is not None
        assert indexed.run_id == result.results[0].run_id

    def test_a_failed_run_is_never_written_to_the_index(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unsuccessful run must never be offered for reuse.

        Indexing one would serve a 0-row error-path parquet to the NEXT caller
        as though it were a completed calculation. Paired with the test above,
        which proves the same code path DOES index a successful run — so a green
        result here cannot be the index simply never being written.
        """
        results_path = tmp_path / "cache" / "last_results.parquet"
        results_path.parent.mkdir(parents=True)
        results_path.write_bytes(b"only existence is checked")
        bad = dataclasses.replace(_response("E1"), success=False, results_path=results_path)
        monkeypatch.setattr(
            batch, "_run_scope", lambda job: batch._JobOutcome(response=bad, worker_pid=1)
        )

        result = run_batch(_request(_entity_scopes("E1"), tmp_path, max_workers=1))

        assert result.results[0].success is False
        assert run_index.find_reusable(self._fingerprint(tmp_path, "E1")) is None
        assert run_index.entries() == []

    def test_a_scope_that_never_ran_is_never_written_to_the_index(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A dispatch failure leaves no response, and so must leave no entry."""

        def boom(job: batch._ScopeJob) -> batch._JobOutcome:
            raise RuntimeError("worker died")

        monkeypatch.setattr(batch, "_run_scope", boom)

        result = run_batch(_request(_entity_scopes("E1"), tmp_path, max_workers=1))

        assert result.results[0].response is None
        assert run_index.entries() == []

    def test_indexed_run_is_reused_without_dispatch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        results_path = tmp_path / "cache" / "last_results.parquet"
        results_path.parent.mkdir(parents=True)
        results_path.write_bytes(b"not really parquet, only its existence is checked")
        cached = dataclasses.replace(_response("E1"), results_path=results_path)
        run_index.register_calculation(self._fingerprint(tmp_path, "E1"), "earlier-run", cached)

        calls: list[str] = []
        monkeypatch.setattr(batch, "_run_scope", _fake_run(calls))
        result = run_batch(_request(_entity_scopes("E1", "E2"), tmp_path, max_workers=1))

        assert calls == ["E2"]
        assert result.results[0].reused is True
        assert result.results[0].run_id == "earlier-run"
        assert result.results[1].reused is False


# =============================================================================
# Execution mode selection
# =============================================================================


class TestExecutionMode:
    """Which of the two paths a batch takes, and why."""

    def test_serial_env_var_forces_the_serial_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The deployment kill-switch beats an explicit max_workers.

        Detector, not decoration: the fake ``_run_scope`` exists only in THIS
        process. If the kill-switch were ignored the batch would spawn real
        workers running the real pipeline, and ``calls`` would come back empty.
        """
        calls: list[str] = []
        monkeypatch.setattr(batch, "_run_scope", _fake_run(calls))
        monkeypatch.setenv(batch.SERIAL_ENV_VAR, "1")

        result = run_batch(_request(_entity_scopes("E1", "E2", "E3"), tmp_path, max_workers=3))

        assert calls == ["E1", "E2", "E3"]
        assert result.parallel is False
        assert result.max_workers == 1

    def test_unstartable_pool_falls_back_to_serial(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A sandbox that forbids spawning still returns every scope's result."""

        def refuse(**_kwargs: object) -> object:
            raise OSError("spawning is not permitted here")

        calls: list[str] = []
        monkeypatch.setattr(batch, "_run_scope", _fake_run(calls))
        monkeypatch.setattr(batch, "ProcessPoolExecutor", refuse)

        result = run_batch(_request(_entity_scopes("E1", "E2", "E3"), tmp_path, max_workers=3))

        assert calls == ["E1", "E2", "E3"]
        assert [r.success for r in result] == [True, True, True]
        assert result.parallel is False
        assert [e.code for e in result.errors] == [batch.ERROR_POOL_UNAVAILABLE]

    def test_a_bystander_of_a_broken_pool_is_recovered(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The other half of the isolation guarantee, at fake-executor speed.

        ``TestHardWorkerExit`` proves this end to end with a real ``os._exit``;
        this pins the same branch deterministically and in milliseconds. E2 is a
        BYSTANDER — somebody else's worker died while E2 was in flight — so on
        its second, solitary attempt it succeeds and must end up with a real
        response, not an error.
        """
        attempts: list[str] = []

        class _FakeExecutor:
            """Breaks the pool under E2 once; every other submission succeeds."""

            def __enter__(self) -> _FakeExecutor:
                return self

            def __exit__(self, *_exc: object) -> None:
                return None

            def submit(self, _fn: object, job: batch._ScopeJob) -> Future[batch._JobOutcome]:
                entity = job.reporting_entity or ""
                attempts.append(entity)
                future: Future[batch._JobOutcome] = Future()
                if entity == "E2" and attempts.count("E2") == 1:
                    future.set_exception(
                        batch.BrokenProcessPool("a process in the pool terminated abruptly")
                    )
                else:
                    future.set_result(batch._JobOutcome(response=_response(entity), worker_pid=999))
                return future

        monkeypatch.setattr(batch, "ProcessPoolExecutor", lambda **_kw: _FakeExecutor())

        result = run_batch(_request(_entity_scopes("E1", "E2", "E3"), tmp_path, max_workers=3))

        assert [r.success for r in result] == [True, True, True]
        assert [r.response.reporting_entity for r in result.results] == ["E1", "E2", "E3"]  # type: ignore[union-attr]
        # Only the bystander was re-run; the two that completed are not touched.
        assert attempts == ["E1", "E2", "E3", "E2"]
        # Not a fallback case: the batch stays "parallel" and reports no
        # batch-level error, because the pool did start and did do the work.
        assert result.parallel is True
        assert result.errors == ()

    def test_a_planned_scope_with_no_outcome_gets_its_own_code(self) -> None:
        """A bookkeeping bug in here is not "the worker pool broke".

        Unreachable through ``run_batch`` today, which is exactly why the
        distinction is worth pinning: if it ever does fire, BATCH002 would send
        whoever reads it looking at the pool.
        """
        slot = batch._Slot(scope=ScopeSpec(), run_id="never-ran", reused_response=None)

        result = batch._assemble(slot, {})

        assert result.error is not None
        assert result.error.code == batch.ERROR_SCOPE_NOT_DISPATCHED
        assert result.error.code != batch.ERROR_POOL_BROKEN
        assert "pool" not in result.error.message


# =============================================================================
# A worker dying HARD
# =============================================================================


class TestHardWorkerExit:
    """The isolation guarantee against a worker that never gets to raise.

    A raised exception fails one future. A hard exit — segfault, OOM kill,
    ``os._exit`` — fails **every pending future in the pool** with
    ``BrokenProcessPool``, so the naive handling loses the bystanders too. That
    is not hypothetical here: ``engine/materialise.py`` documents Polars taking
    the process down with SIGSEGV on deep plans, and a batch of scoped runs is
    precisely where one pathological portfolio meets three healthy ones.
    """

    def test_a_hard_exit_costs_only_the_scope_that_caused_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Three healthy scopes survive a fourth calling ``os._exit`` beside them.

        Timing-robust by construction: whether a healthy scope completes before
        the break or is recovered afterwards, it must end up with a real
        response. Only the crasher may fail, and it must fail with the code that
        names it as the crasher rather than as a bystander.
        """
        monkeypatch.setattr(batch, "_run_scope", _batch_probe.crashing_run)
        scopes = _entity_scopes("E1", _batch_probe.CRASH_ENTITY, "E3", "E4")

        result = run_batch(_request(scopes, tmp_path, max_workers=2))

        survivors = [r for r in result if r.scope.reporting_entity != _batch_probe.CRASH_ENTITY]
        assert [r.success for r in survivors] == [True, True, True], [r.errors for r in survivors]
        assert [r.response.reporting_entity for r in survivors] == ["E1", "E3", "E4"]  # type: ignore[union-attr]

        crasher = result.results[1]
        assert crasher.success is False
        assert crasher.response is None
        assert crasher.error is not None
        assert crasher.error.code == batch.ERROR_WORKER_DIED

    def test_the_crashing_scope_is_retried_once_and_only_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Recovery is bounded: a scope that kills two workers is not tried a third.

        Without a bound this is an infinite loop, because re-running the scope
        that segfaults segfaults again. Counted through a fake executor so the
        assertion is on the number of attempts, not on wall time.
        """
        attempts: list[str] = []

        class _AlwaysBreaks:
            def __enter__(self) -> _AlwaysBreaks:
                return self

            def __exit__(self, *_exc: object) -> None:
                return None

            def submit(self, _fn: object, job: batch._ScopeJob) -> Future[batch._JobOutcome]:
                attempts.append(job.reporting_entity or "")
                future: Future[batch._JobOutcome] = Future()
                future.set_exception(batch.BrokenProcessPool("worker terminated abruptly"))
                return future

        monkeypatch.setattr(batch, "ProcessPoolExecutor", lambda **_kw: _AlwaysBreaks())

        result = run_batch(_request(_entity_scopes("E1", "E2"), tmp_path, max_workers=2))

        # Two in the main pool, then one recovery attempt each — never more.
        assert attempts == ["E1", "E2", "E1", "E2"]
        assert [r.error.code for r in result if r.error is not None] == [  # type: ignore[union-attr]
            batch.ERROR_WORKER_DIED,
            batch.ERROR_WORKER_DIED,
        ]


# =============================================================================
# A worker DEADLOCKING — the bound every test in this file runs under
# =============================================================================


class TestDeadlockedWorkerBound:
    """``bounded_pool_wait`` ends a pool whose workers never return.

    The product does not bound a deadlocked worker (P5.73 half (i), parked on an
    API decision), so this file must: without the bound, the next deadlock
    stalls the run instead of failing it. This class proves the bound itself,
    over a real pool and a probe that genuinely never returns — so it holds on
    every platform and interpreter, not only where ``fork`` reproduces the
    original hang.
    """

    # Short, because this test WANTS the watchdog to fire; long enough that
    # ending both recovery pools inside one further bound is not tight on a
    # loaded box (measured ~1s for both).
    BOUND_SECONDS = 5.0

    def test_a_deadlocked_batch_is_ended_and_returns_its_scopes_failed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
    ) -> None:
        """Every scope blocks for ever; the batch still returns, promptly.

        Both scopes block, so the outcome does not depend on how fast a worker
        spawns: whenever the watchdog fires, both futures are pending, both are
        lost to the broken pool, and both are re-run alone in a recovery pool
        that deadlocks again and has to be ended again. ``BATCH005`` on both
        says the two recovery pools were ended — nothing else can end a worker
        running ``blocking_run``. The time from the first firing to the return
        says they were ended by the SWEEP: a watchdog that waited a fresh bound
        per recovery pool needs two more bounds, and one that fired only once
        leaves them to the file-wide fixture (and the second hangs for good).
        """
        assert "bounded_pool_wait" in request.fixturenames, (
            "the file-wide bound is no longer autouse: every real-pool test here is unbounded"
        )
        assert POOL_WAIT_BOUND_SECONDS > 3 * self.BOUND_SECONDS, (
            "the file-wide bound must not be able to fire before this test's own does"
        )
        monkeypatch.setattr(batch, "_run_scope", _batch_probe.blocking_run)
        scopes = _entity_scopes("E1", "E2")

        with _PoolWatchdog(self.BOUND_SECONDS) as watchdog:
            result = run_batch(_request(scopes, tmp_path, max_workers=2))
            returned_at = time.monotonic()

        assert watchdog.fired_at is not None, "nothing blocked: the probe did not run"
        assert result.parallel is True
        assert [r.success for r in result] == [False, False]
        assert [r.error.code for r in result.results] == [  # type: ignore[union-attr]
            batch.ERROR_WORKER_DIED,
            batch.ERROR_WORKER_DIED,
        ]
        after_firing = returned_at - watchdog.fired_at
        assert after_firing < self.BOUND_SECONDS, (
            f"the batch returned {after_firing:.1f}s after the watchdog first fired: the "
            "two recovery pools were not swept as they appeared"
        )


# =============================================================================
# The start method — spawn, on every platform
# =============================================================================


class TestWorkerStartMethod:
    """Every worker is SPAWNED — chosen here, never left to the platform default.

    **The defect this pins.** ``ProcessPoolExecutor()`` with no ``mp_context``
    takes ``multiprocessing``'s default start method, and that default is a
    function of platform AND interpreter: ``spawn`` on Windows and macOS,
    ``forkserver`` on Linux from Python 3.14, ``fork`` on Linux up to 3.13.
    Under ``fork`` a worker is a copy of a parent whose Polars runtime is
    already running, minus that runtime's threads — so its first ``collect()``
    queues work for a thread pool that does not exist in it, and the batch
    hangs. The same inheritance is why the worker's Polars cap could not land
    there: the pool it was meant to size had been sized in the parent.
    (docs/development/escape-log.md, 2026-11-13.)

    The real-pool tests below this class DO detect that — one hangs and one
    fails under ``fork`` (the hang now ends at ``bounded_pool_wait``'s bound
    and fails by name instead of stalling the run; P5.73) — and they passed for
    the life of the feature, because
    neither CI (Linux, Python 3.14) nor the dev box (Windows) defaults to
    ``fork``. So the pin is asserted two ways, each covering the other's blind
    spot:

    - on the ARGUMENTS the pool is built with — red on every platform,
      including the ones whose default happens to be ``spawn``;
    - on what a REAL worker reports — red wherever the default is not
      ``spawn``, and indifferent to how ``_make_executor`` comes to be written.
    """

    @pytest.mark.parametrize("polars_threads", [None, 1], ids=["uncapped", "capped"])
    def test_the_pool_is_built_on_an_explicit_spawn_context(
        self, monkeypatch: pytest.MonkeyPatch, polars_threads: int | None
    ) -> None:
        """Both construction branches name ``spawn``; neither takes the default.

        Platform-independent on purpose. Where the default IS ``spawn``, no
        observation of a running pool can tell "pinned" from "left to the
        platform" — only the arguments can.
        """
        built: list[dict[str, object]] = []
        monkeypatch.setattr(batch, "ProcessPoolExecutor", lambda **kwargs: built.append(kwargs))

        batch._make_executor(2, polars_threads)

        assert len(built) == 1
        context = built[0].get("mp_context")
        assert context is not None, (
            "no mp_context: the pool would take the platform's default start method"
        )
        assert isinstance(context, multiprocessing.context.BaseContext)
        assert context.get_start_method() == batch.WORKER_START_METHOD == "spawn"

    def test_a_real_worker_runs_as_a_spawned_process(self) -> None:
        """What the worker itself reports, over a real pool.

        ``ForkProcess`` and ``ForkServerProcess`` are what the two Linux
        defaults produce, so this goes red on CI the day the pin is lost, by
        whatever route it is lost.
        """
        with batch._make_executor(1, None) as executor:
            process_class = executor.submit(_batch_probe.worker_process_class).result()

        assert process_class == "SpawnProcess"


# =============================================================================
# The Polars cap inside a real worker
# =============================================================================


@pytest.mark.skipif(
    (os.cpu_count() or 1) < 2,
    reason=(
        "when the uncapped worker already reports 1 (an inherited cap) the test has to "
        "cap UP to 2, which needs a second core to be available"
    ),
)
class TestWorkerPolarsCap:
    """The cap lands in the worker, and this process's environment is untouched.

    **The hazard, and why the obvious defence does not work.** The session
    already has ``POLARS_MAX_THREADS=1`` set by ``tests/conftest.py``, and a
    worker can INHERIT that value with no initializer at all — so an absolute
    assertion ("the worker reports 1") passes whether or not the code under test
    does anything. The first version of these tests neutralised that by clearing
    the variable from THIS process. That is not sufficient, and CI proved it: on
    Python 3.14 the default start method on Linux is ``forkserver``, and the
    forkserver is a separate long-lived process that captured the environment at
    the session's FIRST pool creation. Its children are forked from it, so they
    inherit what it captured and ``monkeypatch.delenv`` in the parent cannot
    reach them. Windows uses ``spawn``, which hands each child the parent's
    *current* environ — which is why the same tests passed locally and failed on
    CI, and why the capped assertion was passing there for the wrong reason.

    **So nothing below reads the parent's environment.** The test CALIBRATES
    instead: it measures what an uncapped worker actually reports on this
    platform, picks a cap that value cannot already be, and asserts the capped
    worker reports the cap. Correct under forkserver and spawn, and incapable of
    passing by inheritance.

    **Not correct under fork — and this docstring used to say it was.** Nobody
    had run it there. Under ``fork`` the test FAILS (``assert 1 == 2``), and
    rightly: a forked worker starts life with its parent's Polars already
    sized, so no initializer can cap it. That was a defect in the product, not
    in the test — ``TestWorkerStartMethod`` pins the pool to ``spawn`` on every
    platform, which is what makes the cap deliverable at all.
    """

    def test_the_initializer_caps_the_worker_before_polars_is_imported(self) -> None:
        """A capped worker reports the cap; an uncapped one in the same session does not.

        ``pl.thread_pool_size`` is the load-bearing assertion. It is fixed when
        Polars is first imported in the child, which happens when the work item
        is unpickled — strictly after ``_process_worker`` has run the
        initializer. The environment variable is corroboration, not proof: the
        thread count is what the engine actually gets.

        Both work items are stdlib / Polars module-level callables pickled by
        reference, so nothing about this test module crosses into the worker and
        the only variable is the initializer.
        """
        with batch._make_executor(1, None) as executor:
            uncapped = executor.submit(pl.thread_pool_size).result()

        # Any value the uncapped worker cannot already be, so the assertion
        # below cannot be satisfied by inheritance. Capping DOWN is always
        # honoured, so prefer it; the only time we must cap UP is when the
        # uncapped worker is already at 1, which is the inherited-environment
        # case the class skipif reserves a second core for.
        cap = 2 if uncapped == 1 else 1

        with batch._make_executor(1, cap) as executor:
            capped = executor.submit(pl.thread_pool_size).result()
            reported = executor.submit(os.getenv, worker_bootstrap.POLARS_THREADS_ENV_VAR).result()

        assert capped == cap
        assert capped != uncapped
        assert reported == str(cap)

    def test_this_process_environment_is_never_mutated(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The regression this design exists to prevent.

        The old implementation held the cap in the PARENT's environ for the
        pool's lifetime, so two batches running concurrently on the UI's
        ``ThreadPoolExecutor`` could steal each other's value and leave a worker
        uncapped with no log and no symptom. Nothing in this process may change.

        This one legitimately reads the parent's environment, because the parent
        is precisely what it is asserting about.
        """
        monkeypatch.delenv(worker_bootstrap.POLARS_THREADS_ENV_VAR, raising=False)

        with batch._make_executor(1, 1) as executor:
            executor.submit(os.getenv, "PATH").result()
            assert worker_bootstrap.POLARS_THREADS_ENV_VAR not in os.environ

        assert worker_bootstrap.POLARS_THREADS_ENV_VAR not in os.environ

    def test_zero_threads_is_refused_where_it_would_bite(self) -> None:
        """Polars accepts 0 at import and panics one stage into the run."""
        with pytest.raises(ValueError, match="must be >= 1"):
            configure_worker_process(0)


# =============================================================================
# The process boundary
# =============================================================================


class TestProcessBoundary:
    """spawn pickles everything that crosses; nothing may hold a frame."""

    def test_the_job_carries_only_plain_values(self, tmp_path: Path) -> None:
        request = _request(
            _entity_scopes("E1"), tmp_path, cache_root=tmp_path / "cache", framework="BASEL_3_1"
        )
        job = batch._build_job(request, request.scopes[0], "run-1")

        assert all(
            isinstance(value, str | date | Decimal | type(None))
            for value in dataclasses.asdict(job).values()
        ), dataclasses.asdict(job)
        assert job.cache_dir == str(tmp_path / "cache" / "run-1")

    def test_the_job_round_trips_through_pickle(self, tmp_path: Path) -> None:
        request = _request(_entity_scopes("E1"), tmp_path)
        job = batch._build_job(request, request.scopes[0], "run-1")

        assert pickle.loads(pickle.dumps(job)) == job

    def test_the_outcome_round_trips_through_pickle(self) -> None:
        """The response comes BACK across the boundary — paths, never frames."""
        outcome = batch._JobOutcome(response=_response("E1"), worker_pid=123)

        restored = pickle.loads(pickle.dumps(outcome))

        assert restored == outcome
        assert restored.response is not None
        assert restored.response.results_path == Path("no-such-results.parquet")


# =============================================================================
# Serial / parallel equivalence — real pipeline, real process pool
# =============================================================================


class TestSerialParallelEquivalence:
    """The only coverage of the true-parallel path.

    Spawns two worker processes over a one-row book (~5s). Not skipped under
    xdist on purpose: a skipped equivalence test looks exactly like a passing
    one, and the whole point of the serial fallback is that it must agree with
    the path it replaces.
    """

    def test_parallel_and_serial_batches_agree(self, tmp_path: Path) -> None:
        from tests.fixtures.api_validation.build_mandatory_only import write_mandatory_minimum

        data_path = tmp_path / "data"
        data_path.mkdir()
        write_mandatory_minimum(data_path)
        scopes = (ScopeSpec(framework="CRR"), ScopeSpec(framework="BASEL_3_1"))

        def request(cache: str, max_workers: int) -> BatchRequest:
            return BatchRequest(
                scopes=scopes,
                data_path=data_path,
                reporting_date=date(2027, 1, 1),
                cache_root=tmp_path / cache,
                max_workers=max_workers,
                # Independent runs on both paths: reuse would serve the second
                # batch from the first and there would be nothing to compare.
                reuse_runs=False,
            )

        serial = run_batch(request("serial", 1))
        parallel = run_batch(request("parallel", 2))

        assert serial.parallel is False
        assert parallel.parallel is True
        assert parallel.max_workers == 2
        assert all(r.success for r in serial), [r.errors for r in serial]
        assert all(r.success for r in parallel), [r.errors for r in parallel]

        # The detector: without this, a silent degradation to serial would let
        # every other assertion in this test pass.
        assert [r.worker_pid for r in serial] == [os.getpid(), os.getpid()]
        assert all(r.worker_pid not in (None, os.getpid()) for r in parallel)

        for index, scope in enumerate(scopes):
            lhs = serial.results[index].response
            rhs = parallel.results[index].response
            assert lhs is not None and rhs is not None
            assert lhs.framework == scope.framework == rhs.framework
            assert lhs.summary == rhs.summary
            assert lhs.output_floor_summary == rhs.output_floor_summary
            assert_frame_equal(lhs.collect_results(), rhs.collect_results())
