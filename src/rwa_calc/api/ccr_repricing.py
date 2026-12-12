"""Reprice derivative marks on one fixed book with the normal capital pipeline.

Only the pre-rating synthetic SA-CCR rows are reusable. Run-level validation,
legal and wrong-way risk gates, ratings, credit risk mitigation, CVA, portfolio
aggregation and the output floor all run on each scenario.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, replace
from math import isfinite
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.engine.ccr.repricing import affected_sets, merge_sets, restrict_sets
from rwa_calc.engine.materialise import materialise_raw_inputs
from rwa_calc.engine.pipeline import PipelineOrchestrator

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from rwa_calc.contracts.bundles import AggregatedResultBundle, RawCCRBundle, RawDataBundle
    from rwa_calc.contracts.config import CalculationConfig

    type _Price = Callable[[RawCCRBundle], pl.LazyFrame]


@dataclass(frozen=True, slots=True)
class TradeMark:
    """Replacement mark in the original input currency, keyed within a netting set."""

    netting_set_id: str
    trade_id: str
    mtm_value: float


@dataclass(frozen=True, slots=True)
class CCRRepricingResult:
    result: AggregatedResultBundle
    repriced_sets: tuple[str, ...]
    reused_sets: int
    fallback_reason: str | None


@dataclass(frozen=True, slots=True)
class CCRRepricingSession:
    """Prepare once, then price independent scenarios against this baseline.

    A change in trade population, legal or CSA terms, FX, scope, methodology,
    collateral or reference date requires a new session.
    """

    baseline: AggregatedResultBundle
    _data: RawDataBundle = field(repr=False)
    _config: CalculationConfig = field(repr=False)
    _cached: pl.DataFrame = field(repr=False)

    @classmethod
    def prepare(cls, data: RawDataBundle, config: CalculationConfig) -> CCRRepricingSession:
        """Freeze lazy input scans and capture netting-set results in one ordinary run."""
        if data.ccr is None:
            raise ValueError("A repricing session requires a derivatives book")
        snapshot = materialise_raw_inputs(data)
        frozen = deepcopy(config)
        captured: list[pl.DataFrame] = []

        def capture(book: RawCCRBundle, price: _Price) -> pl.LazyFrame:
            rows = price(book).collect()
            captured.append(rows)
            return rows.lazy()

        baseline = PipelineOrchestrator().run_with_data(snapshot, frozen, _ccr_pricing=capture)
        if not captured or captured[0].is_empty():
            raise ValueError(
                "No priced derivative sets in the selected scope. Check the baseline run."
            )
        return cls(baseline, snapshot, frozen, captured[0])

    def reprice(self, marks: Sequence[TradeMark]) -> CCRRepricingResult:
        """Apply replacement marks and re-run the portfolio with selective SA-CCR pricing."""
        changes = _mark_table(marks)
        data = _apply_marks(self._data, changes)
        planned: list[tuple[tuple[str, ...], int, str | None]] = []

        def dispatch(book: RawCCRBundle, price: _Price) -> pl.LazyFrame:
            # The legal and WWR gates may have split or re-keyed a transaction.
            # Only reuse a row when the actual scoped, gated keys still match.
            sets, traded = pl.collect_all(
                [
                    book.netting_sets.netting_sets.select(
                        "netting_set_id", "counterparty_reference", "margin_agreement_id"
                    ),
                    book.trades.trades.select(_KEYS).join(
                        changes.lazy().select(_KEYS), on=_KEYS, how="semi"
                    ),
                ]
            )
            keys = tuple(sorted(sets["netting_set_id"].drop_nulls()))

            def full(reason: str) -> pl.LazyFrame:
                planned.append((keys, 0, reason))
                return price(book)

            if traded.height != changes.height or traded.is_duplicated().any():
                return full("Scope or legal gates changed the marked trade keys")
            affected = affected_sets(sets, set(changes["netting_set_id"]))
            cached_ids = self._cached["source_netting_set_id"]
            if (
                affected is None
                or self._cached.height != sets.height
                or set(cached_ids) != set(keys)
            ):
                return full("Netting-set population is ambiguous or changed")
            if len(affected) == sets.height:
                return full("All netting sets are connected to the changes")
            priced = price(restrict_sets(book, affected)).collect()
            merged = merge_sets(self._cached, priced, affected)
            if merged is None:
                return full("The priced rows do not match the selected netting sets")
            planned.append((tuple(sorted(affected)), sets.height - len(affected), None))
            return merged

        result = PipelineOrchestrator().run_with_data(data, self._config, _ccr_pricing=dispatch)
        details = (
            planned[0]
            if planned
            else ((), 0, "Run halted before pricing. Check the result errors.")
        )
        return CCRRepricingResult(result, *details)


_KEYS = ("netting_set_id", "trade_id")


def _mark_table(marks: Sequence[TradeMark]) -> pl.DataFrame:
    if not marks or any(
        not m.netting_set_id or not m.trade_id or not isfinite(m.mtm_value) for m in marks
    ):
        raise ValueError("Supply at least one keyed, finite trade mark")
    changes = pl.DataFrame(
        {
            "netting_set_id": [m.netting_set_id for m in marks],
            "trade_id": [m.trade_id for m in marks],
            "_new_mark": [float(m.mtm_value) for m in marks],
        }
    )
    if changes.select(_KEYS).is_duplicated().any():
        raise ValueError("A scenario may mark each trade only once")
    return changes


def _apply_marks(data: RawDataBundle, changes: pl.DataFrame) -> RawDataBundle:
    ccr = data.ccr
    assert ccr is not None
    trades = ccr.trades.trades
    match = trades.select(_KEYS).join(changes.lazy(), on=_KEYS, how="semi").collect()
    if match.height != changes.height or match.is_duplicated().any():
        raise ValueError("Each mark must identify one existing trade by netting set and trade ID")
    marked = (
        trades.join(changes.lazy(), on=_KEYS, how="left", maintain_order="left")
        .with_columns(pl.coalesce("_new_mark", "mtm_value").alias("mtm_value"))
        .drop("_new_mark")
    )
    return replace(data, ccr=replace(ccr, trades=replace(ccr.trades, trades=marked)))
