"""Streaming content identities for immutable calculation inputs and outputs."""

from __future__ import annotations

import hashlib
import json
import platform
from collections.abc import Iterator
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import polars as pl


def file_sha256(path: Path) -> str:
    """Stream a file without retaining its contents in memory."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _raise_walk_error(error: OSError) -> None:
    """An unreadable subtree must not silently disappear from a fingerprint."""
    raise error


def _files(root: Path) -> Iterator[Path]:
    for parent, directories, names in root.walk(on_error=_raise_walk_error):
        for name in (*directories, *names):
            path = parent / name
            if path.is_symlink() or path.is_junction():
                raise ValueError(f"Linked paths are not supported inside a snapshot: {path}")
        for name in names:
            yield parent / name


def tree_sha256(root: Path, *, suffixes: tuple[str, ...] | None = None) -> str:
    """Hash sorted relative filenames and digests. Reject links and empty trees."""
    if root.is_symlink() or root.is_junction():
        raise ValueError(f"Linked snapshot roots are unsupported: {root}")
    files = [
        (path.relative_to(root).as_posix(), file_sha256(path))
        for path in _files(root)
        if suffixes is None or path.suffix in suffixes
    ]
    if not files:
        raise ValueError(f"Empty snapshot: {root}")
    return hashlib.sha256(json.dumps(sorted(files)).encode("utf-8")).hexdigest()


def engine_identity() -> dict[str, str | None]:
    """Bind a run to calculator and rulepack sources and numeric dependencies."""
    try:
        native = version("rwa-calc-native")
    except PackageNotFoundError:
        native = None
    return {
        "calculator_sha256": tree_sha256(
            Path(__file__).resolve().parent, suffixes=(".py", ".json", ".so", ".pyd")
        ),
        "python": platform.python_version(),
        "polars": pl.__version__,
        "polars_normal_stats": version("polars-normal-stats"),
        "rwa_calc_native": native,
    }
