"""PRA001 OF 25.01/02 BA-CVA methods, summary and decomposition (Annex II §5.9)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

if TYPE_CHECKING:
    from rwa_calc.reporting.corep.ccr_inputs import CCRReportingInputs


@cites("PS1/26, paragraph 4.2")
def generate_cva(
    results: pl.LazyFrame, cols: set[str], framework: str, inputs: CCRReportingInputs | None = None
) -> dict[str, pl.DataFrame]:
    """Read each portfolio scalar once. The full and reduced variants have distinct coordinates."""
    if framework != "BASEL_3_1" or "cva_rwa" not in cols:
        return {}
    values = results.select(pl.col("^cva_.*$").first()).collect()
    if not values.height or values.item(0, "cva_rwa") is None:
        return {}
    data = values.row(0, named=True)
    full = data.get("cva_k_full") is not None
    capital = data.get("cva_capital")
    if capital is None:
        # A legacy cached ledger has no decomposition or method discriminator.
        return {
            "of25_summary": _grid(
                [("0010", "All exposures", data["cva_rwa"], None)], ("0010", "0030")
            )
        }
    methods = _grid(
        [
            ("0010", "Reduced BA-CVA", float(not full)),
            ("0020", "Full BA-CVA", float(full)),
            ("0030", "SA-CVA", 0.0),
            ("0040", "Alternative approach", 0.0),
        ],
        ("0010",),
    )
    # Annex II §5.9.1 requires amounts (including confirmed zeros) by approach.
    # This engine computes BA-CVA only. A covered SFT must have its own verified
    # attribution; a derivative-only calculation establishes a zero SFT subset.
    covered_sfts = "cva_sft_covered" in cols and bool(
        results.select(pl.col("cva_sft_covered").any()).collect().item()
    )
    sft_rwea = sft_capital = None if covered_sfts else 0.0
    if inputs is not None and inputs.sft_cva is not None:
        if not covered_sfts:
            raise ValueError(
                "SFT-only CVA attribution requires a calculated covered SFT population"
            )
        # If any derivative may contribute, retain the independently documented SFT charge.
        derivative = "risk_type" in cols and bool(
            results.select((pl.col("risk_type") == "CCR_DERIVATIVE").any()).collect().item()
        )
        amounts = inputs.sft_cva_amounts(
            "full_ba_cva" if full else "reduced_ba_cva",
            sft_only=not derivative,
            portfolio_rwea=data["cva_rwa"],
        )
        if amounts is not None:
            sft_rwea, sft_capital = amounts
    applied = "0030" if full else "0040"
    summary = _grid(
        [
            (
                row,
                label,
                data["cva_rwa"] if row in ("0010", applied) else 0.0,
                (sft_rwea if row in ("0010", applied) else 0.0) if row != "0050" else None,
                capital if row in ("0010", applied) else 0.0,
                (sft_capital if row in ("0010", applied) else 0.0) if row != "0050" else None,
            )
            for row, label in (
                ("0010", "All exposures"),
                ("0020", "SA-CVA"),
                ("0030", "Full BA-CVA"),
                ("0040", "Reduced BA-CVA"),
                ("0050", "Alternative approach"),
            )
        ],
        ("0010", "0020", "0030", "0040"),
    )
    rows = [
        ("0010", "K-reduced", data["cva_k_reduced"], None),
        ("0020", "Systematic components", None, data["cva_systematic"]),
        ("0030", "Idiosyncratic components", None, data["cva_idiosyncratic"]),
    ]
    if full:
        rows.extend(
            [
                ("0040", "K-hedged", data["cva_k_hedged"], None),
                ("0050", "Hedged systematic components", None, data["cva_hedged_systematic"]),
                ("0060", "Hedged idiosyncratic components", None, data["cva_hedged_idiosyncratic"]),
                ("0070", "Hedge misalignment", None, data["cva_misalignment"]),
                ("0080", "K-full", data["cva_k_full"], None),
            ]
        )
    rows.append(("0090" if full else "0040", "Total capital requirement", capital, None))
    reports = {
        "of25_methods": methods,
        "of25_summary": summary,
        "of25_full" if full else "of25_reduced": _grid(rows, ("0010", "0020")),
    }
    if {
        "risk_type",
        "ccr_gross_notional",
        "cp_entity_type",
        "cp_is_ccp_client_cleared",
        "source_netting_set_id",
    } <= cols:
        derivative_sets = results.filter(pl.col("risk_type") == "CCR_DERIVATIVE").unique(
            "source_netting_set_id"
        )
        uncleared = derivative_sets.filter(
            (pl.col("cp_entity_type") != "ccp")
            & ~pl.col("cp_is_ccp_client_cleared").fill_null(False)
        )
        amount = uncleared.select(pl.col("ccr_gross_notional").sum()).collect().item()
        reports["of25_notional"] = _grid(
            [("0010", "Non-centrally cleared derivatives", amount)], ("0010",)
        )
    return reports


def _grid(rows: list[tuple], columns: tuple[str, ...]) -> pl.DataFrame:
    return pl.DataFrame(
        rows,
        schema={"row_ref": pl.String, "row_name": pl.String, **dict.fromkeys(columns, pl.Float64)},
        orient="row",
    )
