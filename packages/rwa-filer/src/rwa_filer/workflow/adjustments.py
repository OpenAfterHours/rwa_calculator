"""
Adjustments — cell-level overrides to a return, each with its reason, before and after.

Pipeline position:
    adjustments file (.csv / .parquet)  ->  read_adjustments
    CanonicalReturn + adjustments       ->  apply_adjustments
        ->  (adjusted CanonicalReturn, AppliedAdjustment per override)

Key responsibilities:
- Let a preparer set, change or remove individual cells without touching the
  source system's output, and without the change being invisible afterwards.
- Refuse an adjustment that does not say why, that targets a cell twice, or
  that removes a cell that is not there. A batch is applied whole or not at
  all: a half-applied batch is a return nobody can describe.
- Record, for every override, exactly what the cell held before and holds
  after — the record the manifest and the ledger carry.

An adjustment changes the RETURN, not the rules it is held to: the adjusted
return is validated like any other, and an adjustment that breaks a published
rule is reported as that rule breaking.

References:
- rwa_filer.model — the canonical fact schema an adjustment addresses
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import polars as pl

from rwa_filer.model import COORDINATE_COLUMNS, FACT_SCHEMA, CanonicalReturn, normalise_facts
from rwa_filer.readers.tabular import read_table

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

ACTION_SET: Final = "set"
ACTION_CHANGE: Final = "change"
ACTION_REMOVE: Final = "remove"
ACTION_NONE: Final = "no_change"

#: Columns of an adjustments file beyond the fact schema's own.
COLUMN_REASON: Final = "reason"
COLUMN_REMOVE: Final = "remove"

_TRUE: Final = frozenset({"true", "yes", "y", "1"})


class AdjustmentError(ValueError):
    """A batch of adjustments that cannot be applied. Carries every problem found."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__(
            f"{len(problems)} problem(s) with the adjustments; none was applied: "
            + "; ".join(problems[:5])
            + (" ..." if len(problems) > 5 else "")  # noqa: PLR2004
        )
        self.problems = tuple(problems)


# =============================================================================
# Public API
# =============================================================================


@dataclass(frozen=True)
class Adjustment:
    """One override: the cell, what it should hold, and why.

    ``remove`` takes the cell out of the return — it becomes unreported, which
    is not the same as reporting zero. Otherwise exactly one of ``value`` and
    ``text_value`` is given. ``decimals`` optionally restates the accuracy.
    """

    table: str
    row: str
    column: str
    reason: str
    sheet: str | None = None
    open_key: str | None = None
    value: float | None = None
    text_value: str | None = None
    decimals: int | None = None
    remove: bool = False

    @property
    def cell(self) -> tuple[str, str | None, str | None, str, str]:
        return (self.table, self.sheet, self.open_key, self.row, self.column)

    def describe(self) -> str:
        """The cell's address, e.g. ``OF07.00.01.01[z0008][r0010][c0010]``."""
        sheet = f"[z{self.sheet}]" if self.sheet else ""
        key = f"[{self.open_key}]" if self.open_key else ""
        return f"{self.table}{sheet}{key}[r{self.row}][c{self.column}]"


@dataclass(frozen=True)
class AppliedAdjustment:
    """An adjustment as applied: what the cell held before, and holds after."""

    adjustment: Adjustment
    action: str
    before: float | str | None
    after: float | str | None

    def as_record(self) -> dict[str, Any]:
        """A JSON-ready record, for a manifest or a ledger."""
        adjustment = self.adjustment
        return {
            "cell": adjustment.describe(),
            "table": adjustment.table,
            "sheet": adjustment.sheet,
            "open_key": adjustment.open_key,
            "row": adjustment.row,
            "column": adjustment.column,
            "action": self.action,
            "before": self.before,
            "after": self.after,
            "reason": adjustment.reason,
        }


def read_adjustments(path: Path) -> list[Adjustment]:
    """Read an adjustments file: a fact table with a ``reason`` column.

    The columns are the canonical fact columns (``table``, ``sheet``,
    ``open_key``, ``row``, ``column``, ``value``, ``text_value``, ``decimals``)
    plus ``reason`` (required) and ``remove`` (optional; yes / true to take the
    cell out). CSV or Parquet. The fact columns are read exactly as a return's
    are (``readers.tabular``, ``model.normalise_facts``): a figure that is not a
    number is kept as text, so that it is reported as one, and codes a file
    stores as numbers get their leading zeros back.

    Raises:
        ValueError: the file type is not supported, a required column is
            missing, a column is given twice, or a ``decimals`` cannot be read.
    """
    if path.suffix.lower() not in (".csv", ".parquet"):
        raise ValueError(
            f"Unsupported adjustments file type {path.suffix.lower()!r}; expected .csv or .parquet"
        )
    frame = read_table(path)
    frame = frame.rename(
        {
            name: folded
            for name in frame.columns
            if (folded := name.strip().lower()) in (COLUMN_REASON, COLUMN_REMOVE)
        }
    )
    missing = [
        name for name in ("table", "row", "column", COLUMN_REASON) if name not in frame.columns
    ]
    if missing:
        raise ValueError(f"{path.name} is missing column(s) {', '.join(missing)}")
    absent = [name for name in ("value", COLUMN_REMOVE) if name not in frame.columns]
    facts = normalise_facts(
        frame.with_columns(pl.lit(None, dtype=pl.String).alias(name) for name in absent),
        keep=(COLUMN_REASON, COLUMN_REMOVE),
        blank_rows=True,
    )
    adjustments = [
        Adjustment(
            table=row["table"] or "",
            row=row["row"] or "",
            column=row["column"] or "",
            reason=row[COLUMN_REASON] or "",
            sheet=row["sheet"],
            open_key=row["open_key"],
            value=row["value"],
            text_value=row["text_value"],
            decimals=row["decimals"],
            remove=(row[COLUMN_REMOVE] or "").lower() in _TRUE,
        )
        for row in facts.iter_rows(named=True)
    ]
    logger.info("read %d adjustment(s) from %s", len(adjustments), path.name)
    return adjustments


def apply_adjustments(
    ret: CanonicalReturn, adjustments: Iterable[Adjustment]
) -> tuple[CanonicalReturn, tuple[AppliedAdjustment, ...]]:
    """Apply ``adjustments`` to ``ret``; return the adjusted return and what was done.

    The batch is applied whole or not at all.

    Raises:
        AdjustmentError: an adjustment has no reason, has no cell, gives both
            or neither of a value and a text value, repeats another's cell, or
            removes a cell the return does not report.
    """
    batch = list(adjustments)
    # Every copy of a cell is kept, though a sound return has one: which of two
    # is the return's is for the structure check to ask, not for this to settle.
    current: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in ret.facts.iter_rows(named=True):
        current.setdefault(tuple(row[name] for name in COORDINATE_COLUMNS), []).append(row)
    problems = _problems(batch, set(current))
    if problems:
        raise AdjustmentError(problems)

    applied: list[AppliedAdjustment] = []
    for adjustment in batch:
        existing = current.get(adjustment.cell, [])
        before = _held_before(existing)
        if adjustment.remove:
            del current[adjustment.cell]
            applied.append(AppliedAdjustment(adjustment, ACTION_REMOVE, before, None))
            continue
        after: float | str | None = (
            adjustment.value if adjustment.value is not None else adjustment.text_value
        )
        decimals = adjustment.decimals
        if decimals is None and existing:
            decimals = existing[-1]["decimals"]
        current[adjustment.cell] = [
            {
                **dict(zip(COORDINATE_COLUMNS, adjustment.cell, strict=True)),
                "value": adjustment.value,
                "text_value": adjustment.text_value,
                "decimals": decimals,
            }
        ]
        if not existing:
            action = ACTION_SET
        elif before == after:
            action = ACTION_NONE
        else:
            action = ACTION_CHANGE
        applied.append(AppliedAdjustment(adjustment, action, before, after))

    frame = pl.DataFrame(
        [row for copies in current.values() for row in copies], schema=FACT_SCHEMA, orient="row"
    )
    logger.info("applied %d adjustment(s)", len(applied))
    return CanonicalReturn.from_frame(ret.header, frame, ret.indicators), tuple(applied)


# =============================================================================
# Private helpers
# =============================================================================


def _held(row: dict[str, Any]) -> float | str | None:
    return row["value"] if row["value"] is not None else row["text_value"]


def _held_before(copies: list[dict[str, Any]]) -> float | str | None:
    """What a cell held: its figure or text, or each of them where it was reported twice."""
    held = list(dict.fromkeys(_held(row) for row in copies))
    if len(held) > 1:
        return " and ".join(f"{one:.15g}" if isinstance(one, float) else str(one) for one in held)
    return held[0] if held else None


def _problems(batch: list[Adjustment], reported: set[tuple[Any, ...]]) -> list[str]:
    problems: list[str] = []
    seen: set[tuple[Any, ...]] = set()
    for number, adjustment in enumerate(batch, start=1):
        label = f"adjustment {number} ({adjustment.describe()})"
        if not (adjustment.table and adjustment.row and adjustment.column):
            problems.append(f"adjustment {number} does not name a table, row and column")
            continue
        if not adjustment.reason.strip():
            problems.append(f"{label} gives no reason")
        if adjustment.cell in seen:
            problems.append(f"{label} repeats a cell an earlier adjustment already sets")
        seen.add(adjustment.cell)
        given = (adjustment.value is not None) + (adjustment.text_value is not None)
        if adjustment.remove:
            if given:
                problems.append(f"{label} both removes the cell and gives it a value")
            if adjustment.cell not in reported:
                problems.append(f"{label} removes a cell the return does not report")
        elif given != 1:
            problems.append(f"{label} must give exactly one of a value and a text value")
    return problems
