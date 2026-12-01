"""Generate PRA001 counterparty credit risk returns from trades and their weighted netting sets.

Reporting Annex II §§3.9.3–3.9.11. The regulatory method, credit weighting approach
and CCP population are independent dimensions. Trade counts and SA-CCR components
are measured once per source netting set, even when CRM creates multiple capital legs.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TypedDict

import polars as pl

from rwa_calc.reporting.corep import ccr_layouts as layout
from rwa_calc.reporting.corep.c08 import generate_c08_03
from rwa_calc.reporting.kernel import own_rwea


class CCRReturns(TypedDict, total=False):
    """The PRA and legacy C 34 bundle members, separated by reporting grain."""

    c34_01: pl.DataFrame | None
    c34_02: dict[str, pl.DataFrame]
    c34_03: dict[str, pl.DataFrame]
    c34_04: pl.DataFrame | None
    c34_08: pl.DataFrame | None
    c34_10: pl.DataFrame | None
    of34_07: dict[str, pl.DataFrame]


def grid(labels: dict[str, str], values: Mapping[str, Mapping[str, float | None]]) -> pl.DataFrame:
    """Create one numeric report with sparse, explicitly measured cells."""
    cols = sorted({col for row in values.values() for col in row})
    return pl.DataFrame(
        [{"row_ref": row, "row_name": labels[row], **cells} for row, cells in values.items()],
        schema={"row_ref": pl.String, "row_name": pl.String, **dict.fromkeys(cols, pl.Float64)},
    )


def _sum(frame: pl.DataFrame, name: str) -> float | None:
    if name not in frame or frame[name].null_count() == frame.height:
        return None
    return float(frame[name].sum())


def _ccr2_values(
    frame: pl.DataFrame, allowed: tuple[str, ...], rwa: str
) -> dict[str, float | None]:
    nets = frame.unique("source_netting_set_id", maintain_order=True)
    irb = pl.col("reporting_approach").is_in(["foundation_irb", "advanced_irb", "slotting"])
    sa, model = frame.filter(~irb), frame.filter(irb)
    values = {
        "0010": nets["counterparty_reference"].drop_nulls().n_unique(),
        "0020": _sum(nets, "ccr_trade_count"),
        "0030": _sum(nets, "ccr_gross_notional"),
        "0100": _sum(nets, "rc"),
        "0110": _sum(nets, "pfe_addon"),
        "0170": _sum(frame, "ead_final"),
        "0180": _sum(sa, "ead_final"),
        "0190": _sum(model, "ead_final"),
        "0200": _sum(frame, rwa),
        "0210": _sum(sa, rwa),
        "0220": _sum(model, rwa),
    }
    if "ccr_cmv" in nets and nets["ccr_cmv"].drop_nulls().len():
        cmv = nets["ccr_cmv"]
        values.update(
            {
                "0040": float(cmv.clip(lower_bound=0).sum()),
                "0050": -float(cmv.clip(upper_bound=0).sum()),
            }
        )
    return {col: value for col, value in values.items() if col in allowed and value is not None}


def _approaches(sets: pl.DataFrame, rwa: str) -> dict[str, pl.DataFrame]:
    reports = {}
    for sheet, scope in (
        ("all", sets),
        ("excluding_ccps", sets.filter(pl.col("cp_entity_type") != "ccp")),
    ):
        if scope.is_empty():
            continue
        populations = {
            "0030": scope.filter(pl.col("risk_type") == "CCR_DERIVATIVE"),
            "0090": scope.filter(pl.col("risk_type") == "CCR_SFT"),
            "0110": scope,
        }
        if "ccr_margined" in scope:
            populations["0130"] = scope.filter(pl.col("ccr_margined"))
            populations["0140"] = scope.filter(~pl.col("ccr_margined"))
        values = {
            row: _ccr2_values(frame, layout.C34_02_CELLS[row], rwa)
            for row, frame in populations.items()
            if frame.height
        }
        reports[sheet] = grid(layout.C34_02_ROWS, values)
    return reports


_CATEGORY_ROWS = {
    "interest_rate": ("0050", "0060"),
    "fx": ("0120", "0130"),
    "credit": ("0190", "0200"),
    "equity": ("0230", "0240"),
    "commodity": ("0270", "0280"),
    "other": ("0340",),
}


def _saccr(sets: pl.DataFrame) -> dict[str, pl.DataFrame]:
    if "ccr_trade_detail" not in sets or sets.is_empty():
        return {}
    nets = sets.unique("source_netting_set_id")
    trades = nets.select(pl.col("ccr_trade_detail").explode().struct.unnest()).drop_nulls(
        "trade_id"
    )
    if trades.is_empty():
        return {}

    def measures(pop: pl.DataFrame) -> dict[str, float]:
        mtm = pop.group_by("hedging_set").agg(pl.col("mtm_value").sum())["mtm_value"]
        return {
            "0030": pop["trade_id"].n_unique(),
            "0040": float(pop["notional"].abs().sum()),
            "0050": float(mtm.clip(lower_bound=0).sum()),
            "0060": -float(mtm.clip(upper_bound=0).sum()),
        }

    totals = measures(trades)
    total_addon = _sum(nets, "addon_aggregate")
    if total_addon is not None:
        totals["0070"] = total_addon
    values = {"0010": totals}
    for category, rows in _CATEGORY_ROWS.items():
        subset = trades.filter(pl.col("asset_class") == category)
        if subset.is_empty():
            continue
        cells = measures(subset)
        if (
            "addon_by_asset_class" in nets
            and category in nets["addon_by_asset_class"].struct.fields
        ):
            cells["0070"] = float(nets["addon_by_asset_class"].struct.field(category).sum())
        for row in rows:
            values[row] = {k: v for k, v in cells.items() if k in layout.C34_03_CELLS[row]}
    return {"sa_ccr": grid(layout.C34_03_ROWS, values)}


def _ccps(book: pl.DataFrame, rwa: str) -> pl.DataFrame | None:
    trades = book.filter(
        (pl.col("cp_entity_type") == "ccp")
        & pl.col("risk_type").is_in(["CCR_DERIVATIVE", "CCR_SFT"])
    )
    funds = book.filter(pl.col("risk_type") == "CCR_DEFAULT_FUND")
    values = {}
    for offset, qualifying in ((0, True), (100, False)):
        positions = trades.filter(pl.col("cp_is_qccp") == qualifying)

        def record(row: int, frame: pl.DataFrame, exposure: str, offset: int = offset) -> None:
            if frame.height:
                values[f"{offset + row:04}"] = {
                    "0010": _sum(frame, exposure),
                    "0020": _sum(frame, rwa),
                }

        record(20, positions, "ead_final")
        record(50, positions.filter(pl.col("risk_type") == "CCR_SFT"), "ead_final")
        if "regulatory_band" in funds:
            key = "dfc_qccp_" if qualifying else "dfc_non_qccp_"
            for row, kind in ((90, "prefunded"), (100, "unfunded")):
                record(
                    row, funds.filter(pl.col("regulatory_band") == key + kind), "ccr_df_exposure"
                )
        children = [
            values[f"{offset + k:04}"] for k in (20, 90, 100) if f"{offset + k:04}" in values
        ]
        if children:
            values[f"{offset + 10:04}"] = {
                col: sum(r[col] for r in children)
                if all(r[col] is not None for r in children)
                else None
                for col in ("0020",)
            }
    return grid(layout.C34_10_ROWS, values) if values else None


def generate_ccr_returns(results: pl.LazyFrame, cols: set[str], errors: list[str]) -> CCRReturns:
    """Produce SA-CCR, FCCM and CCP regulatory facts for Basel 3.1 only."""
    required = {
        "risk_type",
        "ead_final",
        "source_netting_set_id",
        "cp_entity_type",
        "reporting_approach",
        "counterparty_reference",
    }
    rwa = own_rwea(cols, "rwa_final")
    if not required.issubset(cols) or rwa is None:
        return {}
    book = results.filter(
        pl.col("risk_type").is_in(["CCR_DERIVATIVE", "CCR_SFT", "CCR_DEFAULT_FUND"])
    ).collect()
    if book.is_empty():
        return {}
    sets = book.filter(pl.col("risk_type") != "CCR_DEFAULT_FUND")
    deriv = sets.filter(pl.col("risk_type") == "CCR_DERIVATIVE")
    irb = sets.filter(pl.col("reporting_approach").is_in(["foundation_irb", "advanced_irb"]))
    by_grade = (
        generate_c08_03(irb.lazy(), cols, "BASEL_3_1", errors, totals=True, total_pd_row=True)
        if irb.height
        else {}
    )
    rename = {
        "0040": "0010",
        "0050": "0020",
        "0060": "0030",
        "0070": "0040",
        "0080": "0050",
        "0090": "0060",
    }
    pd_sheets = {}
    for key, frame in by_grade.items():
        pd_sheets[key] = frame.select(
            "row_ref",
            "row_name",
            *[pl.col(a).alias(b) for a, b in rename.items()],
            pl.when(pl.col("0040") > 0).then(pl.col("0090") / pl.col("0040")).alias("0070"),
        )
    return {
        "c34_02": _approaches(sets, rwa),
        "c34_03": _saccr(deriv),
        "c34_10": _ccps(book, rwa),
        "of34_07": pd_sheets,
    }
