"""Generate PRA001 counterparty credit risk returns from trades and their weighted netting sets.

Reporting Annex II §§3.9.3–3.9.11. The regulatory method, credit weighting approach
and CCP population are independent dimensions. Trade counts and SA-CCR components
are measured once per source netting set, even when CRM creates multiple capital legs.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, TypedDict

import polars as pl

from rwa_calc.reporting.cellspec import CellSpec, Ratio, Sum
from rwa_calc.reporting.corep import ccr_layouts as layout
from rwa_calc.reporting.corep.c08 import c08_03_plans, generate_c08_03
from rwa_calc.reporting.corep.ccr_detail import approach_controls, ccp_breakdown, saccr_details
from rwa_calc.reporting.kernel import own_rwea

if TYPE_CHECKING:
    from rwa_calc.reporting.corep.ccr_inputs import CCRReportingInputs
    from rwa_calc.reporting.corep.source_plan import SourcePlan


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
    frame: pl.DataFrame, row: str, rwa: str, trace: SourcePlan | None
) -> dict[str, float | None]:
    allowed = layout.C34_02_CELLS[row]
    nets = frame.unique(["risk_type", "source_netting_set_id"], maintain_order=True)
    if trace is not None:
        # A randomly selected CRM leg cannot stand for the netting set.
        nets = nets.drop(
            "exposure_reference",
            "source_exposure_reference",
            "reporting_approach",
            "reporting_leg_role",
            strict=False,
        )
    irb = pl.col("reporting_approach").is_in(["foundation_irb", "advanced_irb", "slotting"])
    sa, model = frame.filter(~irb), frame.filter(irb)
    values: dict[str, float | None] = {
        "0010": nets["counterparty_reference"].drop_nulls().n_unique()
    }
    if trace is not None and "0010" in allowed:
        parties = nets.select("counterparty_reference").drop_nulls().unique()
        trace.bind(row, "0010", parties, "distinct counterparty", pl.lit(1.0))
    for col, pop, measure in (
        ("0020", nets, "ccr_trade_count"),
        ("0030", nets, "ccr_gross_notional"),
        ("0100", nets, "rc"),
        ("0110", nets, "pfe_addon"),
        ("0150", nets, "pre_crm_exposure"),
        ("0160", nets, "post_crm_exposure"),
        ("0170", frame, "ead_final"),
        ("0180", sa, "ead_final"),
        ("0190", model, "ead_final"),
        ("0200", frame, rwa),
        ("0210", sa, rwa),
        ("0220", model, rwa),
    ):
        if col in allowed:
            values[col] = _sum(pop, measure)
            if trace is not None and values[col] is not None:
                trace.bind(row, col, pop, "netting set" if pop is nets else "capital leg", measure)
    if {"vm_signed", "nica_signed", "margin_agreement_id"} <= set(nets.columns):
        agreements = nets.group_by("margin_agreement_id").agg(
            pl.col("vm_signed", "nica_signed").sum(),
            *[
                pl.col(k)
                for k in ("source_ref", "source_netting_set_id", "risk_type")
                if trace is not None and k in nets
            ],
        )
        for measure, received, posted in (
            ("vm_signed", "0060", "0070"),
            ("nica_signed", "0080", "0090"),
        ):
            margin = agreements[measure]
            values[received] = float(margin.clip(lower_bound=0).sum())
            values[posted] = -float(margin.clip(upper_bound=0).sum())
            if trace is not None:
                trace.bind(
                    row,
                    received,
                    agreements,
                    "margin agreement",
                    pl.col(measure).clip(lower_bound=0),
                )
                trace.bind(
                    row,
                    posted,
                    agreements,
                    "margin agreement",
                    -pl.col(measure).clip(upper_bound=0),
                )
    if "ccr_cmv" in nets and nets["ccr_cmv"].null_count() == 0:
        cmv = nets["ccr_cmv"]
        values.update(
            {
                "0040": float(cmv.clip(lower_bound=0).sum()),
                "0050": -float(cmv.clip(upper_bound=0).sum()),
            }
        )
        if trace is not None:
            trace.bind(row, "0040", nets, "netting set", pl.col("ccr_cmv").clip(lower_bound=0))
            trace.bind(row, "0050", nets, "netting set", -pl.col("ccr_cmv").clip(upper_bound=0))
    return {col: value for col, value in values.items() if col in allowed and value is not None}


def _approaches(sets: pl.DataFrame, rwa: str, trace: SourcePlan | None) -> dict[str, pl.DataFrame]:
    reports = {}
    for sheet, scope in (
        ("all", sets),
        ("excluding_ccps", sets.filter(pl.col("cp_entity_type") != "ccp")),
    ):
        if scope.is_empty() or (trace is not None and sheet != trace.sheet):
            continue
        populations = {
            "0030": scope.filter(pl.col("risk_type") == "CCR_DERIVATIVE"),
            "0090": scope.filter(pl.col("risk_type") == "CCR_SFT"),
            "0110": scope,
        }
        if "wrong_way_risk" in scope:
            populations["0120"] = scope.filter(pl.col("wrong_way_risk"))
        if "ccr_margined" in scope:
            populations["0130"] = scope.filter(pl.col("ccr_margined"))
            populations["0140"] = scope.filter(~pl.col("ccr_margined"))
        values = {
            row: _ccr2_values(frame, row, rwa, trace)
            for row, frame in populations.items()
            if frame.height
        }
        reports[sheet] = grid(layout.C34_02_ROWS, values)
    return reports


def _ccps(
    book: pl.DataFrame,
    rwa: str,
    inputs: CCRReportingInputs | None,
    missing: list[str],
    capital: pl.LazyFrame,
    trace: SourcePlan | None,
) -> pl.DataFrame | None:
    trades = book.filter(
        (pl.col("cp_entity_type") == "ccp")
        & pl.col("risk_type").is_in(["CCR_DERIVATIVE", "CCR_SFT"])
    )
    funds = book.filter(pl.col("risk_type") == "CCR_DEFAULT_FUND")
    values = {}
    if inputs is not None and inputs.ccp_positions is not None:
        values.update(
            ccp_breakdown(
                inputs.ccp_positions,
                inputs.reference_date,
                trades,
                rwa,
                capital,
                missing,
                trace=trace,
            )
        )
    elif trades.height or funds.height:
        missing.append("C 34.10: CCP trade venue and initial-margin exposure/RWEA reconciliation")
    for offset, qualifying in ((0, True), (100, False)):
        positions = trades.filter(pl.col("cp_is_qccp") == qualifying)

        def record(row: int, frame: pl.DataFrame, exposure: str, offset: int = offset) -> None:
            if frame.height:
                values[f"{offset + row:04}"] = {
                    "0010": _sum(frame, exposure),
                    "0020": _sum(frame, rwa),
                }
                if trace is not None:
                    for col, measure in (("0010", exposure), ("0020", rwa)):
                        if measure in frame:
                            trace.bind(f"{offset + row:04}", col, frame, "CCP capital leg", measure)

        record(20, positions, "ead_final")
        if inputs is None or inputs.ccp_positions is None:
            record(50, positions.filter(pl.col("risk_type") == "CCR_SFT"), "ead_final")
        if "regulatory_band" in funds:
            key = "dfc_qccp_" if qualifying else "dfc_non_qccp_"
            for row, kind in ((90, "prefunded"), (100, "unfunded")):
                record(
                    row, funds.filter(pl.col("regulatory_band") == key + kind), "ccr_df_exposure"
                )
        refs = [f"{offset + k:04}" for k in (20, 80, 90, 100) if f"{offset + k:04}" in values]
        children = [values[ref] for ref in refs]
        if children:
            values[f"{offset + 10:04}"] = {
                col: sum(r[col] for r in children)
                if all(r[col] is not None for r in children)
                else None
                for col in ("0020",)
            }
            if trace is not None:
                trace.subtotal(f"{offset + 10:04}", "0020", refs)
    return grid(layout.C34_10_ROWS, values) if values else None


def generate_ccr_returns(
    results: pl.LazyFrame,
    cols: set[str],
    errors: list[str],
    inputs: CCRReportingInputs | None,
    missing: list[str],
    *,
    trace: SourcePlan | None = None,
) -> CCRReturns:
    """Produce SA-CCR, FCCM and CCP regulatory facts for Basel 3.1 only."""
    ccp_trace = trace if trace is not None and trace.template == "c34_10" else None
    required = {
        "risk_type",
        "ead_final",
        "source_netting_set_id",
        "cp_entity_type",
        "reporting_approach",
        "counterparty_reference",
    }
    rwa = own_rwea(cols, "rwa_final")
    if required.issubset(cols) and rwa is not None:
        book = results.filter(
            pl.col("risk_type").is_in(["CCR_DERIVATIVE", "CCR_SFT", "CCR_DEFAULT_FUND"])
        ).collect()
    else:
        book = pl.DataFrame()
    if book.is_empty():
        if inputs is None:
            return {}
        if (inputs.risk_drivers is not None and inputs.risk_drivers.height) or (
            inputs.netting_controls is not None and inputs.netting_controls.height
        ):
            raise ValueError(
                "C 34.02/03 source contains netting sets or trades absent from the calculated CCR book"
            )
        if inputs.ccp_positions is None or inputs.ccp_positions.is_empty():
            return {}
        if rwa is None:
            raise ValueError("C 34.10 source requires a credit capital ledger for reconciliation")
        empty = pl.DataFrame(
            schema={
                "cp_entity_type": pl.String,
                "cp_is_qccp": pl.Boolean,
                "risk_type": pl.String,
                "source_netting_set_id": pl.String,
                "counterparty_reference": pl.String,
                "ead_final": pl.Float64,
                rwa: pl.Float64,
            }
        )
        return {"c34_10": _ccps(empty, rwa, inputs, missing, results, ccp_trace)}
    assert rwa is not None
    if "cp_is_qccp" not in book:
        book = book.with_columns(pl.lit(None, pl.Boolean).alias("cp_is_qccp"))
    if book.filter(
        (pl.col("cp_entity_type") == "ccp")
        & pl.col("cp_is_qccp").is_null()
        & pl.col("risk_type").is_in(["CCR_DERIVATIVE", "CCR_SFT"])
    ).height:
        missing.append("C 34.10: establish CCP qualifying status for every trade counterparty")
    if ccp_trace is not None:
        return {"c34_10": _ccps(book, rwa, inputs, missing, results, ccp_trace)}
    sets = book.filter(pl.col("risk_type") != "CCR_DEFAULT_FUND")
    if inputs is not None and inputs.netting_controls is not None:
        sets = approach_controls(
            inputs.netting_controls,
            inputs.reference_date,
            sets,
            include_source=trace is not None and trace.template == "c34_02",
        )
    elif sets.height:
        missing.append(
            "C 34.02: supply signed netting-set CMV, agreement-level VM and NICA, "
            "pre/post-CRM exposure before CVA deductions and specific wrong-way risk controls"
        )
    if sets.height and any(
        name not in sets or sets[name].null_count()
        for name in ("ccr_gross_notional", "ccr_trade_count")
    ):
        missing.append(
            "C 34.02: complete trade count and gross notional for each netting set; rerun the calculation"
        )
    reports: CCRReturns = {}
    if trace is None or trace.template == "c34_02":
        reports["c34_02"] = _approaches(sets, rwa, trace)
        if trace is not None:
            return reports
    deriv = sets.filter(pl.col("risk_type") == "CCR_DERIVATIVE")
    if deriv.height and "ccr_trade_detail" not in cols:
        missing.append(
            "C 34.03: cached ledger lacks the trade identifiers and hedging-set measures; rerun the calculation"
        )
    if trace is None or trace.template == "c34_03":
        reports["c34_03"] = saccr_details(
            deriv,
            inputs.risk_drivers if inputs else None,
            inputs.reference_date if inputs else None,
            missing,
            trace=trace,
        )
        if trace is not None:
            return reports
    if trace is None:
        reports["c34_10"] = _ccps(book, rwa, inputs, missing, results, None)
    reports["of34_07"] = _grades(sets, cols, errors, trace)
    return reports


def _grades(
    sets: pl.DataFrame,
    cols: set[str],
    errors: list[str],
    trace: SourcePlan | None,
) -> dict[str, pl.DataFrame]:
    """Render OF 34.07 with the original C 08.03 population and PD-band predicates."""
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
    if trace is not None and trace.template == "of34_07" and by_grade:
        plans = c08_03_plans(irb.lazy(), cols, "BASEL_3_1", errors, total_pd_row=True)
        for sheet, plan in plans.items():
            # Keep the generator's pre/post-CRM PD-band predicates. The extra
            # ratio uses the same post-substitution population as EAD and RWEA.
            cells = {
                (ref, rename[col]): cell
                for (ref, col), cell in plan.spec.cells.items()
                if col in rename
            }
            for item in plan.spec.rows:
                ead = cells[item.ref, "0010"]
                risk = cells[item.ref, "0060"]
                assert isinstance(ead.binding, Sum) and isinstance(risk.binding, Sum)
                cells[item.ref, "0070"] = CellSpec(
                    Ratio(risk.binding.col, ead.binding.col), predicate=ead.predicate
                )
            spec = replace(
                plan.spec, name="of34_07", column_refs=(*rename.values(), "0070"), cells=cells
            )
            trace.grades[sheet] = replace(plan, spec=spec, negative_cols=frozenset())
    for key, frame in by_grade.items():
        pd_sheets[key] = frame.select(
            "row_ref",
            "row_name",
            *[pl.col(a).alias(b) for a, b in rename.items()],
            pl.when(pl.col("0040") > 0).then(pl.col("0090") / pl.col("0040")).alias("0070"),
        )
    return pd_sheets
