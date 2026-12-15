"""Restartable cooperation between processes over independent batch scopes.

Use only on a trusted shared filesystem with coherent cross-host file locks
and atomic same-directory replacement. Each process takes one whole
scope at a time using the same calculator worker as :func:`run_batch`.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

import polars as pl

from rwa_calc._checksums import engine_identity, tree_sha256
from rwa_calc.api import batch
from rwa_calc.api.batch import BatchRequest, ScopeSpec


@dataclass(frozen=True)
class DurableScope:
    """One requested scope. Only created and reused results are committed."""

    scope: ScopeSpec
    status: Literal["created", "reused", "busy", "failed"]
    results_path: Path | None = None
    receipt_path: Path | None = None
    error: str | None = None


@dataclass(frozen=True)
class DurableBatch:
    """Point-in-time status in request order. Busy scopes need a later pass."""

    manifest_path: Path
    results: tuple[DurableScope, ...]

    @property
    def complete(self) -> bool:
        """All requested scopes have a verified committed result."""
        return all(result.status in ("created", "reused") for result in self.results)


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, default=str, allow_nan=False).encode("utf-8")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _publish(path: Path, payload: bytes) -> None:
    """Flush private bytes before making one complete file visible to readers."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staging = Path(temp.name)
        temp.write(payload)
        temp.flush()
        os.fsync(temp.fileno())
    try:
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


@contextmanager
def _claim(path: Path) -> Iterator[bool]:
    """A process crash releases the OS lock. Never delete or steal lock files."""
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            yield False
            return
        yield True


def _bind_manifest(path: Path, payload: bytes) -> None:
    """Publish once under a short lock, comparing the winner on every restart."""
    deadline = time.monotonic() + 10
    while True:
        with _claim(path.with_suffix(".lock")) as acquired:
            if acquired:
                if not path.exists():
                    _publish(path, payload)
                elif path.read_bytes() != payload:
                    raise ValueError("Durable manifest changed or corrupt. Use a new directory.")
                return
        if time.monotonic() >= deadline:
            raise TimeoutError("Durable manifest lock busy")
        time.sleep(0.05)


def _manifest(request: BatchRequest, inputs: str) -> bytes:
    """Exclude machine-local paths, thread budgets and transient cache choices."""
    return _json(
        {
            "schema": 1,
            "engine": engine_identity(),
            "inputs_sha256": inputs,
            "scopes": [asdict(scope) for scope in request.scopes],
            "reuse_runs": request.reuse_runs,
            "framework": request.framework,
            "reporting_date": request.reporting_date,
            "permission_mode": request.permission_mode,
            "data_format": request.data_format,
            "base_currency": request.base_currency,
            "eur_gbp_rate": request.eur_gbp_rate,
        }
    )


def _receipt(attempt: Path, manifest: str) -> bytes:
    return _json(
        {
            "manifest_sha256": manifest,
            "scope": attempt.parent.name,
            "attempt": attempt.name,
            "outputs_sha256": tree_sha256(attempt),
        }
    )


def _verified_result(receipt: Path, manifest: str) -> Path | None:
    """Corruption or an incomplete publication cannot count as a cache hit."""
    if receipt.is_symlink() or not receipt.is_file():
        return None
    try:
        stored = receipt.read_bytes()
        document = json.loads(stored)
        if not isinstance(document, dict):
            return None
        name = document.get("attempt")
        if not isinstance(name, str) or not re.fullmatch("[0-9a-f]{16}", name):
            return None
        attempt = receipt.parent / name
        result = attempt / "last_results.parquet"
        if attempt.is_symlink() or attempt.is_junction() or not result.is_file():
            return None
        if _receipt(attempt, manifest) == stored:
            return result
    except (FileNotFoundError, ValueError):
        return None
    return None


def _calculate(request: BatchRequest, scope: ScopeSpec, attempt: Path) -> Path:
    """Run a fresh worker with an isolated cache independent of the process run index."""
    job = replace(batch._build_job(request, scope, attempt.name), cache_dir=str(attempt))
    outcome = batch._run_scope(job)
    response = outcome.response
    if outcome.error or response is None:
        raise ValueError(str(outcome.error or "Scope returned no response"))
    failures = [error for error in response.errors if error.severity != "warning"]
    if not response.success or failures:
        raise ValueError(str(failures[0]) if failures else "Scope calculation failed")
    if (
        response.framework != job.framework
        or response.reporting_date != job.reporting_date
        or response.reporting_entity != job.reporting_entity
        or response.reporting_basis != job.reporting_basis
    ):
        raise ValueError("Worker response does not match the requested scope")
    path = attempt / "last_results.parquet"
    if response.results_path != path or not path.is_file():
        raise ValueError("Worker did not produce its own result file")
    rows = pl.scan_parquet(path).select(pl.len()).collect().item()
    if rows != response.summary.exposure_count or not rows:
        raise ValueError("Worker exposure count is empty or inconsistent")
    _publish(
        attempt / "diagnostics.json",
        _json(
            {
                "summary": asdict(response.summary),
                "warnings": [asdict(error) for error in response.errors],
                "output_floor": asdict(response.output_floor_summary)
                if response.output_floor_summary
                else None,
            }
        ),
    )
    return path


def _run_one(
    request: BatchRequest, scope: ScopeSpec, directory: Path, inputs: str, manifest: str
) -> DurableScope:
    if directory.is_symlink() or directory.is_junction():
        raise ValueError("Linked scope directories are unsupported")
    directory.mkdir(exist_ok=True)
    with _claim(directory / "worker.lock") as acquired:
        if not acquired:
            return DurableScope(scope, "busy")
        receipt = directory / "receipt.json"
        existing = _verified_result(receipt, manifest)
        if existing:
            return DurableScope(scope, "reused", existing, receipt)
        # Keep Windows cache paths short. Exclusive creation prevents a rare
        # name collision from overwriting any earlier attempt.
        attempt = directory / uuid.uuid4().hex[:16]
        attempt.mkdir()
        try:
            result = _calculate(request, scope, attempt)
        except Exception as exc:
            # An unsuccessful attempt is invisible to readers and retryable.
            return DurableScope(scope, "failed", error=str(exc))
        if tree_sha256(Path(request.data_path)) != inputs:
            raise ValueError("Input snapshot changed while the scope was running")
        _publish(receipt, _receipt(attempt, manifest))
        return DurableScope(scope, "created", result, receipt)


def run_durable_batch(request: BatchRequest, directory: Path) -> DurableBatch:
    """Run one cooperative pass over the requested independent scopes.

    Invoke on each host against the same read-only data and shared output
    directory. Repeat until complete. This runs serially within the invoking
    process, using the process's Polars thread budget. A new directory starts
    a new batch. The shared directory is the only reuse boundary.
    """
    root = Path(request.data_path).expanduser().resolve(strict=True)
    output = directory.expanduser().resolve()
    if not request.scopes or not root.is_dir():
        raise ValueError("A durable batch requires scopes and an input directory")
    if output.is_relative_to(root) or root.is_relative_to(output):
        raise ValueError("Input and durable output directories must be disjoint")
    request = replace(request, data_path=root)
    inputs = tree_sha256(root)
    payload = _manifest(request, inputs)
    manifest = output / "manifest.json"
    output.mkdir(parents=True, exist_ok=True)
    _bind_manifest(manifest, payload)
    done: dict[ScopeSpec, DurableScope] = {}
    results = []
    for index, scope in enumerate(request.scopes):
        if request.reuse_runs and scope in done:
            results.append(done[scope])
            continue
        status = _run_one(request, scope, output / f"{index:06d}", inputs, _digest(payload))
        done[scope] = status
        results.append(status)
    return DurableBatch(manifest, tuple(results))
