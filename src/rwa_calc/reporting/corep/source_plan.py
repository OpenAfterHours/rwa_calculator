"""On-demand bindings for PRA001 cells measured at different source grains.

An ordinary report run builds none of these plans. A lineage query asks the
renderer for the selected sheet's actual populations. Bindings share the
renderer’s frames and project only the requested cell on demand.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import polars as pl

if TYPE_CHECKING:
    from rwa_calc.reporting.plans import SheetPlan

_IDENTITY = (
    "risk",
    "entity",
    "basis",
    "source",
    "approved_by",
    "multiplier",
    "floor_adjustment",
    "source_ref",
    "reference_date",
    "month_end",
    "long_value",
    "short_value",
    "long_internal_hedges",
    "short_internal_hedges",
    "total_assets",
    "risk_type",
    "counterparty_reference",
    "source_netting_set_id",
    "netting_set_id",
    "exposure_reference",
    "source_exposure_reference",
    "reporting_leg_role",
    "reporting_approach",
    "margin_agreement_id",
    "hedging_set",
    "trade_id",
    "risk_category",
    "currency",
    "second_currency",
    "ccp_kind",
    "position",
    "capital_exposure_reference",
    "asset_type",
    "direction",
    "segregation",
    "book",
    "role",
)


@dataclass(frozen=True)
class SourceBinding:
    grain: str
    rows: pl.LazyFrame
    metric: str = "sum"


def source_rows(frame: pl.DataFrame, amount: str | pl.Expr) -> pl.LazyFrame:
    """Expose a reviewed projection. Never forward arbitrary source-file fields."""
    expr = pl.col(amount) if isinstance(amount, str) else amount
    fields = dict.fromkeys([*_IDENTITY, *expr.meta.root_names()])
    return frame.lazy().select(
        *[name for name in fields if name in frame],
        expr.cast(pl.Float64).alias("contribution"),
    )


@dataclass(frozen=True)
class SourcePlan:
    template: str
    sheet: str | None
    cells: dict[tuple[str, str], SourceBinding] = field(default_factory=dict)
    grades: dict[str, SheetPlan] = field(default_factory=dict)

    def bind(
        self,
        row: str,
        col: str,
        frame: pl.DataFrame,
        grain: str,
        amount: str | pl.Expr,
        *,
        metric: str = "sum",
    ) -> None:
        self.cells[row, col] = SourceBinding(grain, source_rows(frame, amount), metric)

    def subtotal(self, row: str, col: str, children: list[str]) -> None:
        """Only the children used by the reported subtotal contribute."""
        parts = [self.cells[child, col].rows for child in children]
        self.cells[row, col] = SourceBinding(
            "CCP trade, charged initial margin or default fund",
            pl.concat(parts, how="diagonal_relaxed"),
        )
