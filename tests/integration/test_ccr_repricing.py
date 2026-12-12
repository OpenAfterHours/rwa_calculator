"""Differential tests for netting-set repricing within the ordinary RWA pipeline."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from rwa_calc.api.ccr_repricing import CCRRepricingSession, TradeMark
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine import ccr as kernels
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from tests.fixtures.ccr.margin_builder import create_margin_agreements, make_margin
from tests.fixtures.reporting_ccr_portfolio import (
    CP_INST,
    NS_BILATERAL,
    NS_CLEARED,
    build_reporting_ccr_bundle,
)

_CONFIG = CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 1))
_MARK = TradeMark(NS_BILATERAL, "T_CCR_BILAT", 2_000_000.0)


def _full(raw):
    ccr = raw.ccr
    marked = ccr.trades.trades.with_columns(
        pl.when(pl.col("trade_id") == "T_CCR_BILAT")
        .then(2_000_000.0)
        .otherwise(pl.col("mtm_value"))
        .alias("mtm_value")
    )
    data = replace(raw, ccr=replace(ccr, trades=replace(ccr.trades, trades=marked)))
    return PipelineOrchestrator().run_with_data(data, _CONFIG)


def _check(actual, full):
    assert full.ead_ccr_total and full.cva_rwa
    assert actual.ead_ccr_total == pytest.approx(full.ead_ccr_total)
    assert actual.cva_rwa == pytest.approx(full.cva_rwa)
    assert actual.output_floor_summary.u_trea == pytest.approx(full.output_floor_summary.u_trea)
    assert actual.output_floor_summary.s_trea == pytest.approx(full.output_floor_summary.s_trea)
    assert [e.code for e in actual.errors] == [e.code for e in full.errors]
    assert_frame_equal(
        actual.results.collect().sort("exposure_reference"),
        full.results.collect().sort("exposure_reference"),
        rel_tol=1e-10,
        abs_tol=1e-8,
    )


def _shared_book():
    raw = build_reporting_ccr_bundle()
    ccr = raw.ccr
    nets = ccr.netting_sets.netting_sets.with_columns(
        pl.lit(3.0).alias("cva_effective_maturity_years"),
        (pl.col("netting_set_id") == NS_BILATERAL).alias("is_margined"),
        pl.when(pl.col("netting_set_id") == NS_BILATERAL)
        .then(pl.lit("CSA"))
        .alias("margin_agreement_id"),
    )
    other = nets.filter(pl.col("netting_set_id") == NS_BILATERAL).with_columns(
        pl.lit("SECOND").alias("netting_set_id")
    )
    trades = ccr.trades.trades
    swap = trades.filter(pl.col("netting_set_id") == NS_BILATERAL).with_columns(
        pl.lit("SECOND").alias("netting_set_id"),
        pl.lit("SWAP").alias("trade_id"),
        pl.lit(3_000_000.0).alias("mtm_value"),
    )
    csa = create_margin_agreements(
        [make_margin(margin_agreement_id="CSA", counterparty_reference=CP_INST, nica=-1_000_000.0)]
    )
    return replace(
        raw,
        ccr=replace(
            ccr,
            trades=replace(ccr.trades, trades=pl.concat([trades, swap])),
            netting_sets=replace(ccr.netting_sets, netting_sets=pl.concat([nets, other])),
            margin_agreements=replace(ccr.margin_agreements, margin_agreements=csa.lazy()),
        ),
    )


def _check_report_cells(actual, expected):
    def report(bundle):
        return COREPGenerator().generate_from_lazyframe(
            bundle.results, framework="BASEL_3_1", output_floor_summary=bundle.output_floor_summary
        )

    scenario, full = report(actual), report(expected)
    assert set(full.c34_02) == set(scenario.c34_02) == {"all", "excluding_ccps"}
    for sheet, frame in full.c34_02.items():
        assert frame.filter(row_ref="0030")["0200"].item() > 0
        assert_frame_equal(scenario.c34_02[sheet], frame, rel_tol=1e-10, abs_tol=1e-8)
    assert full.c_02_00.filter(row_ref="0010")["0010"].item() > 0
    assert_frame_equal(scenario.c_02_00, full.c_02_00, rel_tol=1e-10, abs_tol=1e-8)
    # This entirely standardised case has no OF 02.01 model comparison.
    assert scenario.of_02_01 is full.of_02_01 is None


def test_shared_agreement_reprices_both_sets_and_preserves_the_independent_ccp(monkeypatch):
    raw = _shared_book()
    expected = _full(raw)
    seen = []
    original = kernels.ccr_rows_to_exposures

    def observe(book, *args, **kwargs):
        seen.append(set(book.netting_sets.netting_sets.collect()["netting_set_id"]))
        return original(book, *args, **kwargs)

    monkeypatch.setattr(kernels, "ccr_rows_to_exposures", observe)
    session = CCRRepricingSession.prepare(raw, _CONFIG)
    scenario = session.reprice([_MARK])
    assert seen == [{NS_BILATERAL, NS_CLEARED, "SECOND"}, {NS_BILATERAL, "SECOND"}]
    assert scenario.reused_sets == 1 and scenario.fallback_reason is None
    assert set(scenario.repriced_sets) == {NS_BILATERAL, "SECOND"}
    assert session.baseline.ead_ccr_total != expected.ead_ccr_total
    assert session.baseline.cva_rwa != expected.cva_rwa

    # The second swap's own mark did not change. Its share of the agreement's
    # replacement cost did, so replacing only the marked set would be wrong.
    def second_rc(bundle):
        return (
            bundle.results.filter(pl.col("source_netting_set_id") == "SECOND")
            .select("rc")
            .collect()
            .item()
        )

    assert second_rc(session.baseline) != second_rc(expected)
    _check(scenario.result, expected)
    _check_report_cells(scenario.result, expected)

    # Scenarios start from the same immutable book and never compound.
    reset = session.reprice([replace(_MARK, mtm_value=0)])
    _check(reset.result, session.baseline)


def test_non_enforceable_split_uses_the_full_adapter_and_keeps_its_findings():
    raw = build_reporting_ccr_bundle()
    ccr = raw.ccr
    sets = ccr.netting_sets.netting_sets.with_columns(
        (pl.col("netting_set_id") != NS_BILATERAL).alias("is_legally_enforceable")
    )
    raw = replace(raw, ccr=replace(ccr, netting_sets=replace(ccr.netting_sets, netting_sets=sets)))
    scenario = CCRRepricingSession.prepare(raw, _CONFIG).reprice([_MARK])
    assert scenario.fallback_reason and scenario.reused_sets == 0
    assert "CCR001" in [e.code for e in scenario.result.errors]
    _check(scenario.result, _full(raw))


def test_marks_require_unique_existing_trade_keys_and_finite_amounts():
    session = CCRRepricingSession.prepare(build_reporting_ccr_bundle(), _CONFIG)
    for marks in (
        [],
        [_MARK, _MARK],
        [replace(_MARK, mtm_value=float("nan"))],
        [replace(_MARK, netting_set_id=NS_CLEARED)],
    ):
        with pytest.raises(ValueError):
            session.reprice(marks)
