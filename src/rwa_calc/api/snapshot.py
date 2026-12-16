"""Capture, review and authenticate one calculation and its generated reporting sheets.

Use a read-only source and a new output directory on the same trusted storage
as its parent. The detached approval covers calculation evidence only. It
grants no permission to submit a return.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import tempfile
from copy import copy
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc import __version__
from rwa_calc._checksums import engine_identity, file_sha256, tree_sha256
from rwa_calc.api.results_cache import ResultsCache
from rwa_calc.reporting.corep.generator import COREPGenerator

if TYPE_CHECKING:
    from rwa_calc.api.models import CalculationResponse
    from rwa_calc.api.service import CreditRiskCalc


@dataclass(frozen=True)
class SnapshotApproval:
    """Store separately from the calculation. Verification requires the shared approval key."""

    digest: str
    reviewer: str
    approved_at: str
    signature: str


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, allow_nan=False, default=str).encode("utf-8")


def _reports(response: CalculationResponse, artifacts: Path) -> dict[str, object]:
    if response.reporting_evidence is not None:
        evidence = artifacts / "evidence"
        evidence.mkdir()
        response.reporting_evidence.write_snapshot(evidence)
    reports = COREPGenerator().generate(
        response, output_floor_summary=response.output_floor_summary
    )
    directory = artifacts / "reports"
    directory.mkdir()
    sheets: dict[str, dict[str, str]] = {}
    for field in fields(reports):
        item = getattr(reports, field.name)
        frames = item if isinstance(item, dict) else {"": item}
        for label, frame in frames.items():
            if isinstance(frame, pl.DataFrame):
                # Labels can contain user-supplied references. Never use them as paths.
                table = sheets.setdefault(field.name, {})
                name = f"{field.name}-{len(table)}.parquet"
                frame.write_parquet(directory / name)
                table[str(label)] = name
    if "c_02_00" not in sheets:
        raise ValueError("Missing capital summary")
    return {
        "sheets": sheets,
        "reporting_errors": reports.errors,
        "missing_reporting_inputs": reports.missing_reporting_inputs,
    }


def _calculate(calculator: CreditRiskCalc, artifacts: Path) -> dict[str, object]:
    isolated = copy(calculator)
    isolated._cache = ResultsCache(artifacts / "results")
    audit = artifacts / "audit"
    isolated.audit_cache_dir = audit
    isolated.audit_cache_max_runs = None
    response = isolated.calculate()
    failures = [error for error in response.errors if error.severity != "warning"]
    if not response.success or failures or not response.summary.exposure_count:
        raise ValueError(f"Failed or empty calculation: {failures[:1]}")
    manifests = list(audit.glob("*/manifest.json"))
    if len(manifests) != 1 or not manifests[0].with_name("results.parquet").is_file():
        raise ValueError("Incomplete pipeline audit")
    record = json.loads(manifests[0].read_bytes())
    return {
        "run_id": record["run_id"],
        "framework": record["framework"],
        "effective_config": record["effective_config"],
        "rulepack_hash": record["rulepack"]["content_hash"],
        "data_format": isolated.data_format,
        "summary": asdict(response.summary),
        "warnings": [asdict(error) for error in response.errors],
        **_reports(response, artifacts),
    }


def capture_snapshot(calculator: CreditRiskCalc, directory: Path, *, taxonomy: Path) -> str:
    """Publish a fresh calculation atomically and return its SHA-256 for independent review.

    The supplied taxonomy file identifies the intended release. The template
    generator does not validate the completed filing against that package.
    """
    source = calculator.data_path.resolve(strict=True)
    target = directory.resolve()
    if target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError("Snapshot must be outside the input tree")
    if target.exists():
        raise FileExistsError(target)
    inputs = tree_sha256(source)
    package = file_sha256(taxonomy)
    engine = engine_identity()
    target.parent.mkdir(exist_ok=True, parents=True)
    # Keep the temporary prefix short on Windows. Audit outputs include both
    # a run identifier and descriptive filenames beneath the snapshot.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".") as tmp:
        staged = Path(tmp)
        artifacts = staged / "artifacts"
        artifacts.mkdir()
        details = _calculate(calculator, artifacts)
        if (tree_sha256(source), file_sha256(taxonomy), engine_identity()) != (
            inputs,
            package,
            engine,
        ):
            raise ValueError("Inputs, taxonomy or engine changed during calculation")
        document = {
            "schema": 1,
            "calculator_version": __version__,
            "engine": engine,
            "inputs_sha256": inputs,
            "taxonomy_name": taxonomy.name,
            "taxonomy_sha256": package,
            "artifacts_sha256": tree_sha256(artifacts),
            **details,
        }
        manifest = staged / "snapshot.json"
        manifest.write_bytes(_json(document))
        digest = file_sha256(manifest)
        staged.rename(target)
    return digest


def _checked(directory: Path, expected: str) -> dict:
    payload = (directory / "snapshot.json").read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError("Snapshot digest mismatch")
    record = json.loads(payload)
    if record["schema"] != 1 or tree_sha256(directory / "artifacts") != record["artifacts_sha256"]:
        raise ValueError("Snapshot artifacts mismatch")
    return record


def _sign(digest: str, reviewer: str, approved_at: str, key: bytes) -> str:
    if len(key) < 32 or not reviewer.strip():
        raise ValueError("Supply a reviewer and at least 32 bytes of secret key material")
    data = _json(["rwa-calc-approval-v1", digest, reviewer, approved_at])
    return hmac.digest(key, data, "sha256").hex()


def approve_snapshot(
    directory: Path, *, expected: str, reviewer: str, key: bytes
) -> SnapshotApproval:
    """Authenticate the reviewed digest and its artifacts with a separately managed key."""
    _checked(directory, expected)
    timestamp = datetime.now(UTC).isoformat()
    return SnapshotApproval(
        expected, reviewer, timestamp, _sign(expected, reviewer, timestamp, key)
    )


def verify_snapshot(
    directory: Path, approval: SnapshotApproval, *, key: bytes, inputs: Path, taxonomy: Path
) -> None:
    """Reject changed approval, outputs, source files, engine or taxonomy before replay."""
    signature = _sign(approval.digest, approval.reviewer, approval.approved_at, key)
    if not hmac.compare_digest(signature, approval.signature):
        raise ValueError("Approval signature mismatch")
    record = _checked(directory, approval.digest)
    if tree_sha256(inputs) != record["inputs_sha256"]:
        raise ValueError("Snapshot inputs mismatch")
    if file_sha256(taxonomy) != record["taxonomy_sha256"]:
        raise ValueError("Snapshot taxonomy mismatch")
    if engine_identity() != record["engine"]:
        raise ValueError("Snapshot engine mismatch")
