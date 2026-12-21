"""
Tabular readers — a long-format fact table in Parquet or CSV.

Pipeline position:
    facts.parquet | facts.csv  ->  read_parquet / read_csv  ->  CanonicalReturn

Key responsibilities:
- Read one row per reported cell: ``table``, ``row``, ``column``, ``value``,
  and — where the return needs them — ``sheet``, ``open_key``, ``text_value``.
- Keep every code EXACTLY as written. CSV is read as text throughout, so a
  leading zero cannot be lost to type inference (``0010`` must not become 10).
- Keep a value that is not a number. A ``value`` cell holding ``n/a``, or
  ``1234,56`` with its decimal comma, is moved to ``text_value`` rather than
  nulled or guessed at (``rwa_filer.model.numbers_from_text``), so the
  structure check reports a number-typed cell carrying text instead of the fact
  quietly disappearing or being filed a hundred times over.

The expected columns are the canonical ones (``rwa_filer.model.FACT_SCHEMA``).
Column names are matched case-insensitively and surrounding whitespace is
ignored; extra columns are ignored by ``read_parquet`` / ``read_csv`` and kept
by ``read_table``, for a detail file whose extra columns say where each row
came from (``rwa_filer.readers.detail``).

References:
- rwa_filer.model — the canonical fact schema
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Final

import polars as pl

from rwa_filer.model import FACT_SCHEMA, CanonicalReturn, numbers_from_text

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.model import ReturnHeader

logger = logging.getLogger(__name__)

#: What Polars adds to the second and later columns of one name in a CSV header.
_REPEATED_NAME: Final = re.compile(r"_duplicated_[0-9]+$")


def read_parquet(path: Path, header: ReturnHeader) -> CanonicalReturn:
    """Read a long-format Parquet fact table."""
    return CanonicalReturn.from_frame(header, read_table(path))


def read_csv(path: Path, header: ReturnHeader) -> CanonicalReturn:
    """Read a long-format CSV fact table.

    Every column is read as text: the codes must keep their leading zeros, and
    ``value`` is parsed here, where a cell that will not parse can be kept.
    """
    return CanonicalReturn.from_frame(header, read_table(path))


def read_table(path: Path) -> pl.DataFrame:
    """A Parquet or CSV fact table as read: the canonical columns named as the schema
    names them, a text ``value`` that will not parse moved to ``text_value``, and
    every other column kept as the file has it.

    Raises:
        ValueError: ``path`` is neither ``.parquet`` nor ``.csv``, or gives one
            of the canonical columns twice.
    """
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        raw = pl.read_parquet(path, glob=False)
    elif suffix == ".csv":
        raw = pl.read_csv(path, infer_schema=False, encoding="utf8-lossy", glob=False)
    else:
        raise ValueError(f"{path.name} is not a fact table: expected .parquet or .csv")
    frame = _rename_to_schema(raw, path.name)
    logger.info("read %d rows from %s", frame.height, path.name)
    return numbers_from_text(frame)


def table_columns(path: Path) -> tuple[str, ...]:
    """The column names of a Parquet or CSV fact table, read without its rows.

    Raises:
        ValueError: ``path`` is neither ``.parquet`` nor ``.csv``.
    """
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        return tuple(pl.scan_parquet(path, glob=False).collect_schema().names())
    if suffix == ".csv":
        header = pl.read_csv(path, n_rows=0, infer_schema=False, encoding="utf8-lossy", glob=False)
        return tuple(header.columns)
    raise ValueError(f"{path.name} is not a fact table: expected .parquet or .csv")


# =============================================================================
# Private helpers
# =============================================================================


def _rename_to_schema(frame: pl.DataFrame, file: str) -> pl.DataFrame:
    """Fold the file's column names onto the canonical ones (case and padding).

    Raises:
        ValueError: two of the file's columns are the same canonical one. Which
            of them holds the figures is not something to guess.
    """
    named: dict[str, list[str]] = {}
    for column in frame.columns:
        # Polars reads a CSV header that repeats a name by numbering the repeats.
        folded = _REPEATED_NAME.sub("", column).strip().lower()
        if folded in FACT_SCHEMA:
            named.setdefault(folded, []).append(column)
    repeated = [
        f"{len(given)} columns named {name!r}" for name, given in named.items() if given[1:]
    ]
    if repeated:
        raise ValueError(f"{file} has {' and '.join(repeated)}; keep the one to read")
    return frame.rename({given[0]: name for name, given in named.items() if given[0] != name})
