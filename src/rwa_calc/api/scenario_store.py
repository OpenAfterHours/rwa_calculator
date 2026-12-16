"""Opt-in, local SQLite storage for immutable, fully priced loan scenarios.

Use an access-controlled local directory and keep a random signing key outside
it. HMAC authenticates the pinned inputs and results before decoding their IPC
bytes. It does not encrypt customer data or detect rollback of the whole DB.
Names isolate portfolios logically, not by user permissions.
"""

from __future__ import annotations

import hmac
import json
import sqlite3
import sys
from collections.abc import Mapping
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, fields
from datetime import date
from decimal import Decimal
from functools import cache
from hashlib import sha256
from importlib.metadata import version as package_version
from io import BytesIO
from pathlib import Path
from typing import Any

import polars as pl

from rwa_calc import __version__
from rwa_calc.api.incremental import IncrementalCalculator
from rwa_calc.contracts.bundles import (
    AggregatedResultBundle,
    ELPortfolioSummary,
    OutputFloorSummary,
    RawDataBundle,
)
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.edges import (
    AGGREGATOR_EXIT_EDGE,
    AGGREGATOR_SUMMARY_EDGES,
    RAW_TABLE_EDGES,
    seal,
)

_FORMAT = 1
_ROWS_PER_BLOCK = 65_536
_RESULT_EDGES = {"results": AGGREGATOR_EXIT_EDGE, **AGGREGATOR_SUMMARY_EDGES}
_AUTH_FAILURE = "Scenario authentication failed"


class StaleScenarioError(ValueError):
    """Another writer has advanced the scenario since it was read."""


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


@cache
def _engine_fingerprint() -> str:
    """Pin even uncommitted calculator changes. Restart workers on deployment."""
    root = Path(__file__).resolve().parents[1]
    digest = sha256(
        _json((__version__, sys.version, pl.__version__, package_version("polars-normal-stats")))
    )
    for path in sorted(root.rglob("*.py")):
        digest.update(_json(path.relative_to(root).as_posix()))
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _config_fingerprint(config: CalculationConfig) -> str:
    """Include nested permissions, dated schedules and unordered sets."""

    def canonical(value: object) -> object:
        if isinstance(value, Mapping):
            return {repr(k): canonical(v) for k, v in value.items()}
        if isinstance(value, set | frozenset):
            return sorted((canonical(item) for item in value), key=_json)
        if isinstance(value, tuple | list):
            return [canonical(item) for item in value]
        return repr(value)

    return sha256(_json(canonical(asdict(config)))).hexdigest()


def _write_tables(
    db: sqlite3.Connection,
    name: str,
    version: int,
    data: RawDataBundle,
    result: AggregatedResultBundle,
) -> dict[str, Any]:
    """Bound IPC buffers and SQLite blobs by writing one block at a time."""
    tables: dict[str, list[str]] = {}
    summaries = {}
    for group, bundle in (("raw", data), ("result", result)):
        for field in fields(bundle):
            key = f"{group}.{field.name}"
            value = getattr(bundle, field.name)
            if value is None or field.name == "errors":
                continue
            if isinstance(value, ELPortfolioSummary | OutputFloorSummary):
                summaries[field.name] = {
                    k: str(v) if isinstance(v, Decimal) else v for k, v in asdict(value).items()
                }
                continue
            if not isinstance(value, pl.LazyFrame):
                raise ValueError(f"Unsupported scenario field {key}")
            frame = value.collect()
            tables[key] = []
            blocks = frame.iter_slices(_ROWS_PER_BLOCK) if frame.height else [frame]
            for ordinal, block in enumerate(blocks):
                body = block.write_ipc(None, compression="zstd").getvalue()
                tables[key].append(sha256(body).hexdigest())
                db.execute(
                    "INSERT INTO frames VALUES (?, ?, ?, ?, ?)", (name, version, key, ordinal, body)
                )
    return {"tables": tables, "summaries": summaries}


def _read_tables(
    db: sqlite3.Connection, manifest: dict[str, Any]
) -> tuple[RawDataBundle, AggregatedResultBundle]:
    raw: dict[str, Any] = {}
    result: dict[str, Any] = {}
    for key, digests in manifest["tables"].items():
        group, field = key.split(".")
        rows = db.execute(
            "SELECT ordinal, body FROM frames WHERE name=? AND version=? AND field=? ORDER BY ordinal",
            (manifest["name"], manifest["version"], key),
        )
        blocks = []
        for ordinal, body in rows:
            if (
                ordinal != len(blocks)
                or ordinal >= len(digests)
                or sha256(body).hexdigest() != digests[ordinal]
            ):
                raise ValueError(_AUTH_FAILURE)
            blocks.append(pl.read_ipc(BytesIO(body)))
        if len(blocks) != len(digests):
            raise ValueError(_AUTH_FAILURE)
        lf = pl.concat(blocks, rechunk=False).lazy()
        edges = RAW_TABLE_EDGES if group == "raw" else _RESULT_EDGES
        target = raw if group == "raw" else result
        target[field] = seal(lf, edges[field]) if field in edges else lf

    summaries = manifest["summaries"]
    if "output_floor_summary" in summaries:
        result["output_floor_summary"] = OutputFloorSummary(**summaries["output_floor_summary"])
    if "el_summary" in summaries:
        el: dict[str, Any] = {
            k: Decimal(v) if isinstance(v, str) else v for k, v in summaries["el_summary"].items()
        }
        result["el_summary"] = ELPortfolioSummary(**el)
    return RawDataBundle(**raw), AggregatedResultBundle(**result)


class ScenarioStore:
    """Append complete versions atomically. A failed promotion leaves its predecessor intact.

    Share a database and a 32-byte secret between trusted processes. Load into
    independent sessions, keeping them warm for repeated interactive quotes.
    Cold loads read the pinned tables and rebuild indexes, never the pricing run.
    """

    def __init__(self, path: str | Path, *, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("Scenario signing key must be at least 32 bytes")
        self._key = key
        self._path = Path(path).absolute()
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self._path.is_symlink():
            raise ValueError("Scenario database must not be a symbolic link")
        if not self._path.exists():
            self._path.touch(mode=0o600, exist_ok=True)
        self._engine = _engine_fingerprint()
        with closing(self._connect()) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS snapshots (
                    name TEXT NOT NULL, version INTEGER NOT NULL,
                    manifest BLOB NOT NULL, mac BLOB NOT NULL,
                    PRIMARY KEY (name, version)
                ) STRICT;
                CREATE TABLE IF NOT EXISTS frames (
                    name TEXT NOT NULL, version INTEGER NOT NULL, field TEXT NOT NULL,
                    ordinal INTEGER NOT NULL, body BLOB NOT NULL,
                    PRIMARY KEY (name, version, field, ordinal)
                ) STRICT;
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path, timeout=30)
        db.execute("PRAGMA trusted_schema=OFF")
        return db

    def _manifest(self, db: sqlite3.Connection, name: str, version: int | None) -> dict[str, Any]:
        if not name.strip():
            raise ValueError("Expected a non-empty scenario name")
        row = db.execute(
            "SELECT version, manifest, mac FROM snapshots WHERE name=? "
            "AND (? IS NULL OR version=?) ORDER BY version DESC LIMIT 1",
            (name, version, version),
        ).fetchone()
        if row is None:
            if version is None:
                return {"version": 0}
            raise KeyError((name, version))
        revision, payload, mac = row
        if not hmac.compare_digest(mac, hmac.digest(self._key, payload, "sha256")):
            raise ValueError(_AUTH_FAILURE)
        manifest = json.loads(payload)
        if manifest["name"] != name or manifest["version"] != revision:
            raise ValueError(_AUTH_FAILURE)
        return manifest

    def latest(self, name: str) -> int:
        """Current version, or zero for an unpublished scenario."""
        with closing(self._connect()) as db:
            return self._manifest(db, name, None)["version"]

    def publish(
        self,
        name: str,
        data: RawDataBundle,
        config: CalculationConfig,
        *,
        expected_version: int = 0,
    ) -> int:
        """Fully price and append a clean baseline if the expected version is still current."""
        if self.latest(name) != expected_version:
            raise StaleScenarioError(name)
        if data.ccr is not None or data.sft is not None or data.errors:
            raise ValueError("Scenario storage requires clean inputs without CCR or SFT bundles")
        if (
            config.audit_cache_dir is not None
            or config.spill_edges
            or config.collect_engine == "streaming"
        ):
            raise ValueError("Audit, spill and streaming modes require an ordinary full run")
        session = IncrementalCalculator(data, config)
        result = session.baseline
        if result.errors:
            raise ValueError("Cannot publish a scenario with calculation diagnostics")

        # Do the expensive pricing before locking. Recheck under SQLite's
        # writer lock so two concurrent promotions cannot both commit.
        version = expected_version + 1
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._manifest(db, name, None)["version"] != expected_version:
                raise StaleScenarioError(name)
            payload = _json(
                {
                    "format": _FORMAT,
                    "name": name,
                    "version": version,
                    "engine": self._engine,
                    "config": _config_fingerprint(session.config),
                    **_write_tables(db, name, version, session._data, result),
                }
            )
            mac = hmac.digest(self._key, payload, "sha256")
            db.execute("INSERT INTO snapshots VALUES (?, ?, ?, ?)", (name, version, payload, mac))
        return version

    def load(
        self, name: str, config: CalculationConfig, *, version: int | None = None
    ) -> IncrementalCalculator:
        """Open an independent session for a fixed version, defaulting to the latest."""
        # Nested schedules and permissions can be mutable. Pin the values
        # before validating them, even if a caller changes them during IO.
        settings = deepcopy(config)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            manifest = self._manifest(db, name, version)
            if not manifest["version"]:
                raise KeyError(name)
            if manifest["format"] != _FORMAT or manifest["engine"] != self._engine:
                raise ValueError("Stored engine or format changed. Publish a fresh baseline.")
            if manifest["config"] != _config_fingerprint(settings):
                raise ValueError("Stored configuration differs. Publish a fresh baseline.")
            data, result = _read_tables(db, manifest)
        return IncrementalCalculator._from_verified(data, settings, result)

    def promote(
        self,
        name: str,
        amounts: Mapping[str, float],
        config: CalculationConfig,
        *,
        expected_version: int,
        pds: Mapping[str, float] | None = None,
        lgds: Mapping[str, float] | None = None,
        maturity_dates: Mapping[str, date] | None = None,
    ) -> int:
        """Fully price the edits. PD keys identify borrowers, other keys identify loans."""
        if self.latest(name) != expected_version:
            raise StaleScenarioError(name)
        session = self.load(name, config, version=expected_version)
        revised = session._revised_loans(amounts, pds=pds, lgds=lgds, maturity_dates=maturity_dates)
        return self.publish(name, revised, session.config, expected_version=expected_version)
