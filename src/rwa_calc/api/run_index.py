"""
Calculation run index — "has this exact calculation already been run?"

Pipeline position:
    UI calculation worker -> compute_fingerprint + register_calculation
    UI reconciliation form/submit -> compute_fingerprint + find_reusable
        -> CreditRiskCalc.reconcile(settings, calculation=...)

Key responsibilities:
- Fingerprint a calculation request: the run parameters plus a stat-based
  signature (relative path, size, mtime_ns) of every input file the loader
  would read. The signature makes reuse conservative by construction — any
  input file change, addition or removal produces a different fingerprint.
- Index completed, *successful* runs by fingerprint (latest wins) so callers
  can hand the cached ``CalculationResponse`` to ``reconcile(calculation=...)``
  instead of re-running the pipeline.
- Optionally persist the index (and outlive the process): with
  ``configure_persistence(state_dir)`` every registration is written through to
  ``<state_dir>/run_index.json`` and reloaded at the next startup, and
  ``run_cache_dir`` hands callers a per-run parquet home under
  ``<state_dir>/runs/`` so the cached results survive too.

Design notes:
- Callers compute the fingerprint *before* running the calculation and
  register it after success: if an input file changes mid-run, the stored
  (pre-run) signature no longer matches the on-disk state at lookup time and
  the stale run is never reused.
- The index is capped at ``MAX_INDEXED_RUNS`` (oldest evicted). Eviction only
  drops the index entry — run directories are never deleted mid-session (a
  ``/results/{run_id}`` page may still be serving them); orphaned directories
  under the runs root are swept at the NEXT ``configure_persistence`` call,
  when nothing can reference them.
- A run another version of rwa-calc calculated is never reused: the rules can
  change between releases, so the same inputs need a new calculation. It stays
  indexed, so its results page still opens and the form can say why it is not
  offered. Two source checkouts of the same version are not told apart.
- Freshness verification stays here; ``CreditRiskCalc.reconcile`` deliberately
  trusts the response it is handed (see api/service.py).
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from itertools import chain
from pathlib import Path
from typing import Any

from polars.exceptions import PolarsError

from rwa_calc import __version__
from rwa_calc.api.models import APIError, CalculationResponse, SummaryStatistics
from rwa_calc.contracts.bundles import OutputFloorSummary
from rwa_calc.reporting.evidence import ReportingEvidence

logger = logging.getLogger(__name__)

# File extension the loader reads, per data format.
_FORMAT_EXTENSIONS: dict[str, str] = {"parquet": ".parquet", "csv": ".csv"}

# Most runs kept in the index (and on disk when persistence is on). Oldest
# entries are evicted first; their run directories are reclaimed by the orphan
# sweep at the next startup.
MAX_INDEXED_RUNS = 10

_PERSIST_FILENAME = "run_index.json"
_RUNS_SUBDIR = "runs"


# =============================================================================
# Fingerprint
# =============================================================================


@dataclass(frozen=True, slots=True)
class CalculationFingerprint:
    """Identity of one calculation request over one on-disk data state.

    Attributes:
        data_path: Resolved absolute data directory (string form).
        framework: ``"CRR"`` or ``"BASEL_3_1"``.
        reporting_date: ISO date string.
        permission_mode: ``"standardised"`` or ``"irb"``.
        data_format: ``"parquet"`` or ``"csv"``.
        base_currency: Reporting currency code.
        eur_gbp_rate: Exact string form of the Decimal FX rate.
        data_signature: Sorted ``(relative_path, size, mtime_ns)`` per input
            file — stat-based, never content-hashed (cheap on large books).
        reporting_entity: Reporting-scope entity_reference, or None for an
            un-scoped run. Two scopes over identical data must not collide.
        reporting_basis: Consolidation basis string, or None. Defaults to None
            so a run_index.json written before these fields existed still loads.
    """

    data_path: str
    framework: str
    reporting_date: str
    permission_mode: str
    data_format: str
    base_currency: str
    eur_gbp_rate: str
    data_signature: tuple[tuple[str, int, int], ...]
    reporting_entity: str | None = None
    reporting_basis: str | None = None
    uses_non_credit_internal_models: bool = False


def compute_fingerprint(
    *,
    data_path: str | Path,
    framework: str,
    reporting_date: date,
    permission_mode: str,
    data_format: str,
    base_currency: str = "GBP",
    eur_gbp_rate: Decimal = Decimal("0.8732"),
    reporting_entity: str | None = None,
    reporting_basis: str | None = None,
    uses_non_credit_internal_models: bool = False,
) -> CalculationFingerprint:
    """Fingerprint a calculation request against the current on-disk data.

    Defaults for ``base_currency`` / ``eur_gbp_rate`` mirror ``CreditRiskCalc``
    so callers that never expose those knobs (the UI forms) fingerprint
    identically to the runs they dispatch. ``reporting_entity`` /
    ``reporting_basis`` default to None so an un-scoped request fingerprints
    exactly as it did before multi-entity reporting existed.
    """
    root = Path(data_path).expanduser().resolve()
    return CalculationFingerprint(
        data_path=str(root),
        framework=framework,
        reporting_date=reporting_date.isoformat(),
        permission_mode=permission_mode,
        data_format=data_format,
        base_currency=base_currency,
        eur_gbp_rate=str(eur_gbp_rate),
        data_signature=_data_signature(
            root, data_format, include_perimeter=framework == "BASEL_3_1"
        ),
        reporting_entity=reporting_entity,
        reporting_basis=reporting_basis,
        uses_non_credit_internal_models=uses_non_credit_internal_models,
    )


# =============================================================================
# Index (in-process, latest run wins per fingerprint)
# =============================================================================


@dataclass(frozen=True, slots=True)
class ReusableRun:
    """A cached run that is safe to reuse for the fingerprint it was found by."""

    run_id: str
    response: CalculationResponse
    completed_at: datetime
    evidence_directory: Path | None = None


_INDEX: dict[CalculationFingerprint, ReusableRun] = {}

# When set (configure_persistence), registrations write through to
# <_STATE_DIR>/run_index.json and run_cache_dir() hands out per-run parquet
# homes under <_STATE_DIR>/runs/.
_STATE_DIR: Path | None = None


def register_calculation(
    fingerprint: CalculationFingerprint,
    run_id: str,
    response: CalculationResponse,
) -> None:
    """Index a completed run under its (pre-run) fingerprint; latest wins.

    Failed runs are ignored — an unsuccessful response must never be offered
    for reuse, so callers can register unconditionally. The index is capped at
    ``MAX_INDEXED_RUNS`` (oldest evicted, index entry only — see the module
    docstring for why run directories are reclaimed at startup instead).
    """
    if not response.success:
        return
    completed_at = response.performance.completed_at if response.performance else datetime.now()
    evidence_directory = None
    if _STATE_DIR is not None and response.reporting_evidence is not None:
        try:
            evidence_directory = Path(
                tempfile.mkdtemp(
                    prefix="reporting-evidence-", dir=Path(response.results_path).parent
                )
            )
            response.reporting_evidence.write_snapshot(evidence_directory)
        except (OSError, ValueError, TypeError, PolarsError):
            logger.warning("could not persist reporting evidence for %s", run_id, exc_info=True)
            if evidence_directory is not None:
                shutil.rmtree(evidence_directory, ignore_errors=True)
            evidence_directory = None
    _INDEX[fingerprint] = ReusableRun(run_id, response, completed_at, evidence_directory)
    while len(_INDEX) > MAX_INDEXED_RUNS:
        oldest = min(_INDEX, key=lambda fp: _INDEX[fp].completed_at)
        evicted = _INDEX.pop(oldest)
        logger.debug("run index cap reached; evicted run %s", evicted.run_id)
    _save()
    logger.debug("registered run %s in run index", run_id)


def find_reusable(fingerprint: CalculationFingerprint) -> ReusableRun | None:
    """Return the cached run matching *fingerprint*, or None.

    The caller computes *fingerprint* from the current request parameters and
    the current on-disk data, so a hit means: identical parameters AND no input
    file changed since the indexed run started. This version of rwa-calc must
    have calculated it (see ``other_version``). The cached results parquet must
    also still exist — cache cleanup outside our control must degrade to a
    recompute, never an error.
    """
    entry = _INDEX.get(fingerprint)
    if entry is None:
        return None
    if (version := other_version(entry.response)) is not None:
        logger.debug("run %s was calculated by %s; not reusable", entry.run_id, version)
        return None
    if not Path(entry.response.results_path).exists():
        logger.debug("run %s results parquet vanished; not reusable", entry.run_id)
        return None
    return entry


def find_latest_for_params(fingerprint: CalculationFingerprint) -> ReusableRun | None:
    """Return the latest run matching *fingerprint* on every field EXCEPT the
    data signature, or None.

    A hit here when ``find_reusable`` misses means "you have run this exact
    calculation before, but another version of rwa-calc made it, or the input
    data changed since" (``other_version`` tells which) — the UI shows a
    passive will-recompute note instead of a reuse option. Never reuse a run
    returned by this lookup.
    """
    candidates = [
        entry for fp, entry in _INDEX.items() if _params_key(fp) == _params_key(fingerprint)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda entry: entry.completed_at)


def other_version(response: CalculationResponse) -> str | None:
    """Name the version that calculated *response*, or None when it is this one."""
    if response.calculator_version == __version__:
        return None
    if response.calculator_version is None:
        return "an earlier version of rwa-calc"
    return f"rwa-calc {response.calculator_version}"


def entries() -> list[ReusableRun]:
    """Every indexed run, newest first (e.g. to re-register reloaded runs)."""
    return sorted(_INDEX.values(), key=lambda entry: entry.completed_at, reverse=True)


def clear() -> None:
    """Empty the index and disable persistence (test seam)."""
    global _STATE_DIR
    _INDEX.clear()
    _STATE_DIR = None


# =============================================================================
# Persistence (optional; the UI app configures it at startup)
# =============================================================================


def configure_persistence(state_dir: Path) -> None:
    """Persist the index under *state_dir* and reload previously saved runs.

    Loading is tolerant: a missing, corrupt or partially-valid
    ``run_index.json`` degrades to whatever entries can be reconstructed, and
    entries whose results parquet no longer exists are dropped. After loading,
    run directories under ``<state_dir>/runs/`` referenced by no index entry
    are deleted — they are unreachable (the in-process run registry did not
    survive the restart), so this is where evicted/failed runs are reclaimed.
    """
    global _STATE_DIR
    _STATE_DIR = state_dir
    for fingerprint, entry in _load(state_dir / _PERSIST_FILENAME):
        if not Path(entry.response.results_path).exists():
            logger.debug("dropping persisted run %s (results parquet gone)", entry.run_id)
            continue
        # An entry registered this session is fresher than its persisted twin.
        _INDEX.setdefault(fingerprint, entry)
    _sweep_orphan_run_dirs()
    _save()


def run_cache_dir(run_id: str) -> Path | None:
    """The persistent parquet home for *run_id*, or None when unconfigured.

    Callers pass this as ``CreditRiskCalc(cache_dir=...)`` so the run's cached
    results live under the state home (and survive a restart) instead of a
    per-process temp dir. None means "no persistence" — the caller falls back
    to the temp-dir default.
    """
    if _STATE_DIR is None:
        return None
    return _STATE_DIR / _RUNS_SUBDIR / run_id


# =============================================================================
# Private helpers
# =============================================================================


class _OutdatedEntryError(ValueError):
    """A persisted entry an earlier release wrote, which must be recomputed."""


def _params_key(fp: CalculationFingerprint) -> tuple[str | None, ...]:
    """Every fingerprint field except the data signature, for signature-blind matching."""
    return (
        fp.data_path,
        fp.framework,
        fp.reporting_date,
        fp.permission_mode,
        fp.data_format,
        fp.base_currency,
        fp.eur_gbp_rate,
        fp.reporting_entity,
        fp.reporting_basis,
    )


def _data_signature(
    root: Path, data_format: str, *, include_perimeter: bool
) -> tuple[tuple[str, int, int], ...]:
    """Stat every loader-relevant file under *root*: (relpath, size, mtime_ns).

    Stat-only by design — content-hashing a multi-GB portfolio to save one
    pipeline run defeats the purpose. A touch without a content change merely
    forces a recompute (conservative in the right direction). Files that vanish
    between ``rglob`` and ``stat`` are skipped, matching their imminent absence.
    """
    extension = _FORMAT_EXTENSIONS.get(data_format, ".parquet")
    if not root.is_dir():
        return ()
    entries: list[tuple[str, int, int]] = []
    perimeter = (root / "reporting" / "perimeter.json",) if include_perimeter else ()
    for path in chain(root.rglob(f"*{extension}"), perimeter):
        if not path.is_file():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        entries.append((path.relative_to(root).as_posix(), stat.st_size, stat.st_mtime_ns))
    return tuple(sorted(entries))


def _sweep_orphan_run_dirs() -> None:
    """Delete run directories under the runs root referenced by no index entry.

    Only called from ``configure_persistence`` (startup): the in-process run
    registry is empty then, so an unreferenced directory is unreachable by any
    page or endpoint and safe to reclaim.
    """
    if _STATE_DIR is None:
        return
    runs_root = _STATE_DIR / _RUNS_SUBDIR
    if not runs_root.is_dir():
        return
    referenced = {Path(entry.response.results_path).resolve().parent for entry in _INDEX.values()}
    for child in runs_root.iterdir():
        if child.is_dir() and child.resolve() not in referenced:
            logger.debug("sweeping orphan run dir %s", child)
            shutil.rmtree(child, ignore_errors=True)


def _save() -> None:
    """Write the index atomically to the persist file (no-op when unconfigured).

    Best-effort: persistence must never break the calculation flow it rides on,
    so an IO failure is logged and swallowed — the worst case is that the next
    restart starts from an older (or empty) index.
    """
    if _STATE_DIR is None:
        return
    path = _STATE_DIR / _PERSIST_FILENAME
    raw = {
        "entries": [
            _entry_to_raw(fp, entry)
            for fp, entry in _INDEX.items()
            if entry.response.reporting_evidence is None or entry.evidence_directory is not None
        ],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(json.dumps(raw, indent=2, default=str), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        logger.warning("could not persist the run index", exc_info=True)


def _load(path: Path) -> list[tuple[CalculationFingerprint, ReusableRun]]:
    """Read persisted entries, skipping anything unreadable.

    A missing file is the normal first-run case; a corrupt file or a malformed
    entry is logged and treated as absent — a bad index must only ever cost a
    recompute. An entry an earlier release wrote, which this one deliberately
    recomputes, is expected after an upgrade: it is counted in one INFO line
    and is not a warning.
    """
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("ignoring unreadable run index at %s", path, exc_info=True)
        return []
    loaded: list[tuple[CalculationFingerprint, ReusableRun]] = []
    outdated = 0
    for entry_raw in raw.get("entries", []) if isinstance(raw, dict) else []:
        try:
            loaded.append(_entry_from_raw(entry_raw))
        except _OutdatedEntryError:
            outdated += 1
        except (KeyError, TypeError, ValueError, ArithmeticError, OSError, PolarsError):
            logger.warning("skipping malformed run-index entry", exc_info=True)
    if outdated:
        logger.info(
            "%d saved run(s) from an earlier version of rwa-calc cannot be reused; "
            "run the calculation again to see its results",
            outdated,
        )
    return loaded


def _entry_to_raw(fingerprint: CalculationFingerprint, entry: ReusableRun) -> dict:
    """One JSON-friendly persisted entry (fingerprint + run identity + response)."""
    response = entry.response
    return {
        "fingerprint": dataclasses.asdict(fingerprint),
        "run_id": entry.run_id,
        "completed_at": entry.completed_at.isoformat(),
        "response": {
            "framework": response.framework,
            "reporting_date": response.reporting_date.isoformat(),
            "results_path": str(response.results_path),
            "errors": [dataclasses.asdict(error) for error in response.errors],
            "deposit_reference_control_applied": True,
            "evidence_directory": _opt_str(entry.evidence_directory),
            "summary_by_class_path": _opt_str(response.summary_by_class_path),
            "summary_by_approach_path": _opt_str(response.summary_by_approach_path),
            "summary_by_class_method_path": _opt_str(response.summary_by_class_method_path),
            "summary": {
                key: (str(value) if isinstance(value, Decimal) else value)
                for key, value in dataclasses.asdict(response.summary).items()
            },
            "output_floor_summary": (
                dataclasses.asdict(response.output_floor_summary)
                if response.output_floor_summary is not None
                else None
            ),
            "reporting_entity": response.reporting_entity,
            "reporting_basis": response.reporting_basis,
            "calculator_version": response.calculator_version,
        },
    }


def _entry_from_raw(raw: dict) -> tuple[CalculationFingerprint, ReusableRun]:
    """Reconstruct one persisted entry; raises on any malformed field.

    Recompute old entries lacking an error record (``_OutdatedEntryError``): a
    successful calculation can still have findings that block a filing. The completion time lives on
    the entry itself. All string values in the persisted summary are Decimals by construction
    (``SummaryStatistics`` has no string fields).
    """
    fp_raw = raw["fingerprint"]
    # ``.get`` for reporting_entity / reporting_basis — a run_index.json written
    # before multi-entity reporting existed has no such key; it must load as an
    # un-scoped fingerprint (None), never a KeyError.
    fingerprint = CalculationFingerprint(
        data_path=fp_raw["data_path"],
        framework=fp_raw["framework"],
        reporting_date=fp_raw["reporting_date"],
        permission_mode=fp_raw["permission_mode"],
        data_format=fp_raw["data_format"],
        base_currency=fp_raw["base_currency"],
        eur_gbp_rate=fp_raw["eur_gbp_rate"],
        data_signature=tuple(
            (str(rel), int(size), int(mtime_ns)) for rel, size, mtime_ns in fp_raw["data_signature"]
        ),
        reporting_entity=fp_raw.get("reporting_entity"),
        reporting_basis=fp_raw.get("reporting_basis"),
        uses_non_credit_internal_models=fp_raw.get("uses_non_credit_internal_models", False),
    )
    resp_raw = raw["response"]
    if "errors" not in resp_raw:
        raise _OutdatedEntryError("The run was saved without its findings")
    errors = [APIError(**error) for error in resp_raw["errors"]]
    if not resp_raw.get("deposit_reference_control_applied") and any(
        error.code == "DQ004" and (error.details or {}).get("field_name") == "collateral_reference"
        for error in errors
    ):
        # Older DQ004 records do not say whether a duplicate was a deposit;
        # recompute these runs rather than reuse potentially understated results.
        raise _OutdatedEntryError(
            "Collateral duplicates require recalculation under the deposit control"
        )
    # Decimal fields persist as strings (SummaryStatistics has no string fields,
    # so every string value round-trips back to Decimal); int/bool pass through.
    summary_kwargs: dict[str, Any] = {
        key: (Decimal(value) if isinstance(value, str) else value)
        for key, value in resp_raw["summary"].items()
    }
    summary = SummaryStatistics(**summary_kwargs)
    # ``.get`` (not ``[...]``) — a run_index.json persisted before this field
    # existed has no "output_floor_summary" key at all; that must load as None
    # (not a KeyError), same as a run whose floor never applied.
    floor_raw = resp_raw.get("output_floor_summary")
    output_floor_summary = OutputFloorSummary(**floor_raw) if floor_raw is not None else None
    evidence_directory = _opt_path(resp_raw.get("evidence_directory"))
    evidence = ReportingEvidence.from_directory(evidence_directory) if evidence_directory else None
    response = CalculationResponse(
        errors=errors,
        reporting_evidence=evidence,
        success=True,
        framework=resp_raw["framework"],
        reporting_date=date.fromisoformat(resp_raw["reporting_date"]),
        summary=summary,
        results_path=Path(resp_raw["results_path"]),
        summary_by_class_path=_opt_path(resp_raw["summary_by_class_path"]),
        summary_by_approach_path=_opt_path(resp_raw["summary_by_approach_path"]),
        summary_by_class_method_path=_opt_path(resp_raw["summary_by_class_method_path"]),
        output_floor_summary=output_floor_summary,
        # ``.get`` — same backward-compat reason as the fingerprint fields above.
        reporting_entity=resp_raw.get("reporting_entity"),
        reporting_basis=resp_raw.get("reporting_basis"),
        # ``.get`` — None (unknown) for a run saved before this was recorded, never
        # the field's default, which is the version running now.
        calculator_version=resp_raw.get("calculator_version"),
    )
    entry = ReusableRun(
        run_id=raw["run_id"],
        response=response,
        completed_at=datetime.fromisoformat(raw["completed_at"]),
        evidence_directory=evidence_directory,
    )
    return fingerprint, entry


def _opt_str(path: Path | None) -> str | None:
    """str() for an optional Path."""
    return None if path is None else str(path)


def _opt_path(raw: str | None) -> Path | None:
    """Path() for an optional persisted string."""
    return None if raw is None else Path(raw)
