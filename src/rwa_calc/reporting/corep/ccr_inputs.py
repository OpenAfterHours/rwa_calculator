"""Reporting-date controls not present in the credit exposure ledger (PRA Annex II §3.9)."""

from __future__ import annotations

import calendar
import math
from dataclasses import dataclass, fields, replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.reporting.corep import ccr_layouts as layout
from rwa_calc.reporting.corep.ccr_detail import as_date, dated_source
from rwa_calc.reporting.corep.ccr_returns import grid

if TYPE_CHECKING:
    from rwa_calc.reporting.corep.source_plan import SourcePlan


@dataclass(frozen=True)
class CCRReportingInputs:
    """Scoped, reporting-currency source controls for a single financial quarter.

    Monthly controls are gross absolute values and the internal hedge subset.
    Collateral is its unhaircut fair value by actual direction, segregation, margin
    type and asset row. An empty collateral file explicitly confirms a nil population.
    Source identifiers must identify the upstream reconciliation record.
    """

    reference_date: date
    monthly: pl.DataFrame | None = None
    collateral: pl.DataFrame | None = None
    risk_drivers: pl.DataFrame | None = None
    ccp_positions: pl.DataFrame | None = None
    netting_controls: pl.DataFrame | None = None
    sft_cva: pl.DataFrame | None = None

    def snapshot(self) -> CCRReportingInputs:
        """Keep this revision's source references, independent of subsequent edits."""
        return replace(
            self,
            **{
                f.name: frame.clone()
                for f in fields(self)
                if isinstance(frame := getattr(self, f.name), pl.DataFrame)
            },
        )

    @classmethod
    def from_directory(cls, directory: Path, reference_date: date) -> CCRReportingInputs:
        """Read the dated regulatory controls under the selected CSV/Parquet directory."""
        if not directory.is_dir():
            raise ValueError(f"Reporting control directory does not exist: {directory}")

        def read(name: str) -> pl.DataFrame | None:
            present = [
                directory / (name + suffix)
                for suffix in (".csv", ".parquet")
                if (directory / (name + suffix)).is_file()
            ]
            if len(present) > 1:
                raise ValueError(f"Ambiguous duplicate source for {name}: choose one format")
            if not present:
                return None
            return (
                pl.read_parquet(present[0])
                if present[0].suffix == ".parquet"
                else pl.read_csv(present[0], infer_schema=False)
            )

        return cls(
            reference_date,
            read("ccr_monthly_size"),
            read("ccr_collateral_fair_values"),
            read("ccr_trade_risk_drivers"),
            read("ccr_ccp_positions"),
            read("ccr_netting_controls"),
            read("cva_sft_attribution"),
        )

    def sft_cva_amounts(
        self, method: str, *, sft_only: bool, portfolio_rwea: float
    ) -> tuple[float, float] | None:
        """Independent methodology-specific SFT-only RWEA and capital, Annex II §5.9.1."""
        if self.sft_cva is None:
            return None
        frame = dated_source(
            self.sft_cva, self.reference_date, ("method", "calculation_basis", "rwea", "capital")
        ).with_columns(pl.col("rwea", "capital").cast(pl.Float64))
        if frame.height != 1:
            raise ValueError(
                "Exactly one SFT-only CVA reconciliation is required for this BA-CVA method"
            )
        row = frame.row(0, named=True)
        rwea, capital = row["rwea"], row["capital"]
        if (
            row["method"] != method
            or not str(row["calculation_basis"] or "").strip()
            or any(v is None or not math.isfinite(v) or v < 0 for v in (rwea, capital))
            or not math.isclose(rwea, 12.5 * capital, rel_tol=1e-9, abs_tol=1e-6)
        ):
            raise ValueError(
                "Invalid method, basis, or 12.5× capital reconciliation for SFT-only CVA"
            )
        if sft_only and not math.isclose(portfolio_rwea, rwea, rel_tol=1e-9, abs_tol=1e-6):
            raise ValueError(
                "An SFT-only CVA book must reconcile to its entire calculated CVA risk amount"
            )
        return rwea, capital

    def monthly_size(self, *, trace: SourcePlan | None = None) -> pl.DataFrame | None:
        """Form C 34.01 size, deduction, accounting assets and ratio for each month-end."""
        if self.monthly is None:
            return None
        end = self.reference_date
        if end.month % 3 or end.day != calendar.monthrange(end.year, end.month)[1]:
            raise ValueError("C 34.01 requires a calendar quarter-end reference date")
        expected = [
            date(end.year, m, calendar.monthrange(end.year, m)[1])
            for m in range(end.month - 2, end.month + 1)
        ]
        values: dict[str, dict[str, float]] = {row: {} for row in layout.C34_01_ROWS}
        amounts = (
            "long_value",
            "short_value",
            "long_internal_hedges",
            "short_internal_hedges",
            "total_assets",
        )
        frame = self.monthly.select(
            as_date(self.monthly, "month_end"),
            "source_ref",
            *[pl.col(a).cast(pl.Float64) for a in amounts],
        ).sort("month_end")
        if frame["month_end"].to_list() != expected:
            raise ValueError(
                "C 34.01 requires exactly the three month-ends of the reporting quarter"
            )
        for period, row in enumerate(frame.iter_rows(named=True)):
            if not row["source_ref"] or not all(
                row[a] is not None and math.isfinite(row[a]) and row[a] >= 0 for a in amounts
            ):
                raise ValueError("C 34.01 requires sourced finite non-negative controls")
            long, short, lh, sh, assets = (row[a] for a in amounts)
            if lh > long or sh > short or assets <= 0:
                raise ValueError(
                    "C 34.01 internal hedges exceed positions or total assets are nonpositive"
                )
            col = [f"{(period * 3 + k) * 10:04}" for k in (1, 2, 3)]
            for ref, pair in (
                ("0010", (long - lh, short - sh)),
                ("0020", (long, short)),
                ("0030", (-lh, -sh)),
            ):
                values[ref].update(zip(col, (*pair, sum(pair)), strict=True))
            values["0040"][col[2]] = assets
            values["0050"][col[2]] = (long + short - lh - sh) / assets
            if trace is not None:
                month = frame.slice(period, 1)
                gross_long, gross_short, hedge_long, hedge_short, assets_expr = (
                    pl.col(name) for name in amounts
                )
                net_long, net_short = gross_long - hedge_long, gross_short - hedge_short
                for ref, left, right in (
                    ("0010", net_long, net_short),
                    ("0020", gross_long, gross_short),
                    ("0030", -hedge_long, -hedge_short),
                ):
                    for c, expr in zip(col, (left, right, left + right), strict=True):
                        trace.bind(ref, c, month, "month-end control", expr)
                trace.bind("0040", col[2], month, "month-end control", assets_expr)
                trace.bind(
                    "0050",
                    col[2],
                    month,
                    "month-end control",
                    (net_long + net_short) / assets_expr,
                    metric="ratio",
                )
        return grid(layout.C34_01_ROWS, values)

    def margin_composition(self, *, trace: SourcePlan | None = None) -> pl.DataFrame | None:
        """Place collateral at fair value under actual type, direction, segregation and use."""
        if self.collateral is None or self.collateral.is_empty():
            return None
        assets = {
            "domestic_cash": "0010",
            "foreign_cash": "0020",
            "domestic_sovereign_debt": "0030",
            "other_sovereign_debt": "0040",
            "government_agency_debt": "0050",
            "corporate_bonds": "0060",
            "equity": "0070",
            "other": "0080",
        }
        seen = set()
        values: dict[str, dict[str, float]] = {}
        frame = self.collateral.with_columns(
            as_date(self.collateral, "reference_date"), pl.col("fair_value").cast(pl.Float64)
        )
        coordinates: list[tuple[str, str]] = []
        for record in frame.iter_rows(named=True):
            source, amount = record["source_ref"], record["fair_value"]
            if (
                not source
                or source in seen
                or record["reference_date"] != self.reference_date
                or amount is None
                or not math.isfinite(amount)
                or amount < 0
            ):
                raise ValueError(
                    "C 34.08 requires unique dated source records and unsigned reporting-currency fair values"
                )
            seen.add(source)
            book, direction, segregation, role = (
                record[k] for k in ("book", "direction", "segregation", "role")
            )
            if (
                book not in ("derivative", "sft")
                or direction not in ("received", "posted")
                or segregation not in ("segregated", "unsegregated")
                or role not in ("im", "vm", "security")
            ):
                raise ValueError("Unrecognised C 34.08 collateral classification")
            if role == "security" and (book != "sft" or segregation != "unsegregated"):
                raise ValueError("C 34.08 has SFT security cells only for unsegregated securities")
            base = (
                (1 if direction == "received" else 5)
                if book == "derivative"
                else (9 if direction == "received" else 14)
            )
            bucket = (
                4
                if role == "security"
                else (2 if segregation == "unsegregated" else 0) + (role == "vm")
            )
            col = f"{(base + bucket) * 10:04}"
            if record["asset_type"] not in assets:
                raise ValueError(f"Unrecognised C 34.08 asset type: {record['asset_type']}")
            asset = assets[record["asset_type"]]
            if trace is not None:
                coordinates.append((asset, col))
            for ref in (asset, "0090"):
                row = values.setdefault(ref, {})
                row[col] = row.get(col, 0.0) + amount
        if trace is not None:
            positioned = frame.with_columns(
                pl.Series("_asset", [asset for asset, _ in coordinates]),
                pl.Series("_column", [col for _, col in coordinates]),
            )
            for keys in (["_column"], ["_column", "_asset"]):
                for key, group in positioned.group_by(keys):
                    trace.bind(
                        key[1] if len(keys) > 1 else "0090",
                        key[0],
                        group,
                        "collateral record",
                        "fair_value",
                    )
        return grid(layout.C34_08_ROWS, values)
