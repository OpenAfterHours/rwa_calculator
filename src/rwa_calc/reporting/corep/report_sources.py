"""Bind the PRA001 generators to the exact source controls held by one report."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.reporting.contributions import signed_risk_sources
from rwa_calc.reporting.corep.ccr_returns import generate_ccr_returns
from rwa_calc.reporting.corep.source_plan import SourceBinding, SourcePlan, source_rows
from rwa_calc.reporting.evidence import ReportingEvidence
from rwa_calc.reporting.kernel import available_columns

if TYPE_CHECKING:
    from rwa_calc.reporting.corep.generator import COREPTemplateBundle
    from rwa_calc.reporting.metadata import ResultsSource
    from rwa_calc.reporting.plans import SheetPlan

CCR_TEMPLATES = frozenset({"c34_01", "c34_02", "c34_03", "c34_08", "c34_10", "of34_07"})


def _nonzero(signed: pl.DataFrame) -> bool:
    return bool(
        signed.select(
            pl.any_horizontal(
                pl.col("own_modelled", "own_standardised", "standardised_floor") > 0
            ).any()
        ).item()
    )


def signed_own_cells(bundle: COREPTemplateBundle) -> set[tuple[str, str]]:
    """Offer links only for the supported signed facts on the own-funds template."""
    evidence = bundle.reporting_evidence
    if bundle.framework != "BASEL_3_1" or evidence is None:
        return set()
    signed = signed_risk_sources(evidence)
    if signed is None:
        return set()
    cells = {(row, "0010") for row in signed["own_row"]}
    if ("0520", "0010") in cells:
        cells.add(("0520", "0020"))
    if bundle.of_02_01 is not None:
        cells.add(("0010", "0010"))
        if evidence.floor_adjustment is not None and _nonzero(signed):
            cells.update({("0036", "0030"), ("0010", "0030")})
    return cells


def ccr_sources(
    source: ResultsSource, template: str, sheet: str | None, bundle: COREPTemplateBundle | None
) -> tuple[SourcePlan, pl.DataFrame] | None:
    """Trace the requested sheet through the same row selection as the renderer."""
    controls = bundle.ccr_reporting_inputs if bundle is not None else None
    if controls is not None and getattr(source, "reporting_date", None) not in (
        None,
        controls.reference_date,
    ):
        return None
    if sheet is None:
        sheet = {"c34_02": "all", "c34_03": "sa_ccr"}.get(template)
    trace = SourcePlan(template, sheet)
    if template in {"c34_01", "c34_08"}:
        if controls is None:
            return None
        generated = (
            controls.monthly_size(trace=trace)
            if template == "c34_01"
            else controls.margin_composition(trace=trace)
        )
    else:
        results = source.scan_results()
        reports = generate_ccr_returns(
            results, available_columns(results), [], controls, [], trace=trace
        )
        if template == "c34_10":
            generated = reports.get("c34_10")
        else:
            frames = (
                reports.get("c34_02")
                if template == "c34_02"
                else reports.get("c34_03")
                if template == "c34_03"
                else reports.get("of34_07")
            )
            if not frames:
                return None
            if sheet is None:
                # The first rendered grade sheet can be an approach subtotal.
                # Its constituents are the class sheets with execution plans.
                sheet = next(iter(trace.grades), None)
                if sheet is None:
                    return None
                trace = replace(trace, sheet=sheet)
            generated = frames.get(sheet)
    if generated is None:
        return None
    if bundle is None:
        return trace, generated
    published = getattr(bundle, template)
    frame = published.get(sheet) if isinstance(published, dict) else published
    if frame is None:
        return None
    return trace, frame


def firm_sources(
    source: ResultsSource, template: str, bundle: COREPTemplateBundle, plan: SheetPlan | None
) -> SourcePlan | None:
    """Expose signed risks separately and alongside ledger legs on the firm totals."""
    if bundle.reporting_evidence is None or bundle.c_02_00 is None:
        return None
    evidence = ReportingEvidence.from_source(source, bundle.reporting_evidence)
    assert evidence is not None
    signed = signed_risk_sources(evidence)
    if signed is None:
        return None
    trace = SourcePlan(template, None)
    own = template == "c_02_00"
    risk_row = "own_row" if own else "floor_row"
    u_trea = pl.col("own_modelled") + pl.col("own_standardised")
    measures = (
        {"0010": u_trea, "0020": pl.col("standardised_floor")}
        if own
        else {
            "0010": pl.col("own_modelled"),
            "0020": pl.col("own_standardised"),
            "0030": u_trea,
            "0040": pl.col("standardised_floor"),
        }
    )
    for key, risk in signed.group_by(risk_row):
        for col, measure in measures.items():
            if own and col == "0020" and key[0] != "0520":
                continue
            trace.bind(key[0], col, risk, "signed external risk", measure)
    if plan is None or bundle.of_02_01 is None:
        return trace

    # OF 02.00 U-TREA and OF 02.01 column 0030 are the same reported fact.
    # The two modelled/standardised populations partition the prepared ledger.
    for col, measure in measures.items():
        if own and col != "0010":
            continue
        row = "0010" if own else "0080"
        floor_col = "0030" if own else col
        pop = plan.frame
        if floor_col in {"0010", "0020"}:
            predicate = plan.spec.cells["0080", floor_col].predicate
            assert predicate is not None
            pop = predicate.apply(pop)
        ledger = "sa_rwa" if floor_col == "0040" else "rwa_pre_floor"
        trace.cells[row, col] = SourceBinding(
            "capital leg or signed external risk",
            pl.concat(
                [source_rows(pop, ledger), source_rows(signed, measure)], how="diagonal_relaxed"
            ),
        )
    if own:
        _signed_floor(trace, bundle.c_02_00, plan.frame, signed, evidence)
    return trace


def _signed_floor(
    trace: SourcePlan,
    own: pl.DataFrame,
    ledger: pl.DataFrame,
    signed: pl.DataFrame,
    evidence: ReportingEvidence,
) -> None:
    """Scale each S-TREA contribution and add the approved adjustment once."""
    multiplier = own.filter(pl.col("row_ref") == "0035")["0030"].item()
    if multiplier is None or evidence.floor_adjustment is None:
        return
    if not _nonzero(signed):
        # A nil schedule leaves the engine's floor adjustment untouched.
        return
    adjustment = pl.DataFrame(
        {
            "source": [evidence.source],
            "approved_by": [evidence.approved_by],
            "entity": [evidence.entity],
            "basis": [evidence.basis],
            "reference_date": [evidence.reference_date],
            "floor_adjustment": [evidence.floor_adjustment],
        }
    )
    trace.bind("0036", "0030", adjustment, "signed floor adjustment", "floor_adjustment")
    components = pl.concat(
        [source_rows(ledger, "sa_rwa"), source_rows(signed, "standardised_floor")],
        how="diagonal_relaxed",
    ).with_columns(
        pl.lit(multiplier).alias("multiplier"),
        (pl.col("contribution") * multiplier).alias("contribution"),
    )
    trace.cells["0010", "0030"] = SourceBinding(
        "scaled S-TREA amount or signed floor adjustment",
        pl.concat([components, trace.cells["0036", "0030"].rows], how="diagonal_relaxed"),
    )
