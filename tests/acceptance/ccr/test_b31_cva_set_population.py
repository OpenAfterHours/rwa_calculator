"""BA-CVA covered netting sets and CCR opening valuation at the normal input boundary."""

import math
from dataclasses import replace
from datetime import date

import polars as pl
import pytest

from rwa_calc.engine.ccr.pipeline_adapter import _attach_transitional_add_on
from rwa_calc.engine.cva import compute_ba_cva_rwa
from rwa_calc.engine.cva.ba_cva import CvaNettingSetInputError
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.rulebook.resolve import resolve
from tests.fixtures.ccr.sft_fccm_review_builder import (
    SFT_REVIEW_CP_CQS2,
    build_raw_data_bundle_sft_review,
    build_sft_bundle,
    sft_review_config,
    sft_trade,
)

AS_OF = date(2027, 3, 31)
PACK = resolve("b31", AS_OF)


def _counterparty(ref):
    return pl.LazyFrame(
        {
            "counterparty_reference": [ref],
            "cva_rw_sector": ["OTHER"],
            "cva_rw_rating_band": ["IG"],
            "cva_in_scope": [True],
        }
    )


def _discounted_years(years):
    return -math.expm1(-0.05 * years) / 0.05


@pytest.mark.parametrize(("current", "expected"), [(200.0, 224.0), (50.0, 74.0)])
def test_frozen_opening_independent_of_current_exposure(current, expected):
    frame = pl.LazyFrame(
        {
            "alpha_applied": [1.0],
            "_ns_is_legacy_cva_exempt": [True],
            "ead_ccr": [current],
            "opening_alpha_add_on": [40.0],
        }
    )
    assert _attach_transitional_add_on(frame, AS_OF, True).collect()["ead_ccr"].item() == expected
    stopped = frame.with_columns(pl.lit(AS_OF).alias("cva_transition_cessation_date"))
    assert _attach_transitional_add_on(stopped, AS_OF, True).collect()["ead_ccr"].item() == current


def test_separate_set_maturities_and_missing_multi_set_input():
    sets = pl.LazyFrame(
        {
            "risk_type": ["CCR_DERIVATIVE"] * 2,
            "counterparty_reference": ["CP"] * 2,
            "source_netting_set_id": ["SHORT", "LONG"],
            "alpha_applied": [1.4] * 2,
            "ead_ccr": [1_000_000.0] * 2,
            "cva_effective_maturity_years": [1.0, 5.0],
        }
    )
    cp = _counterparty("CP").with_columns(pl.lit(3.0).alias("cva_effective_maturity_years"))
    for rows in [sets, sets.reverse()]:
        result = compute_ba_cva_rwa(cp, rows, PACK)
        assert result.rwea == pytest.approx(1_566_788.97, abs=0.01)
    with pytest.raises(CvaNettingSetInputError, match="cva_effective_maturity_years"):
        compute_ba_cva_rwa(cp, sets.drop("cva_effective_maturity_years"), PACK)
    imm = compute_ba_cva_rwa(cp, sets, PACK, has_imm_permission=True)
    assert imm.rwea == pytest.approx(0.65 * 12.5 * 0.05 / 1.4 * 6_000_000)


def test_sft_only_covered_subset_reaches_portfolio_once():
    mna = {"under_master_netting_agreement": True, "is_legally_enforceable": True}
    covered = {
        "cva_fair_valued": True,
        "cva_risk_material": True,
        "cva_covered_ead": 1_000_000.0,
        "cva_effective_maturity_years": 2.0,
    }
    trades = [
        sft_trade("included1", "SET", **mna, **covered),
        sft_trade("included2", "SET", **mna, **covered),
        sft_trade(
            "excluded",
            "SET",
            **mna,
            cva_fair_valued=False,
            cva_risk_material=True,
            cva_covered_ead=45e6,
            cva_effective_maturity_years=12.0,
        ),
        sft_trade("immaterial", "OTHER", cva_fair_valued=True, cva_risk_material=False),
    ]
    raw = build_raw_data_bundle_sft_review(build_sft_bundle(trades))
    bundle = replace(raw, ccr=None, cva_counterparties=_counterparty(SFT_REVIEW_CP_CQS2))
    result = PipelineOrchestrator().run_with_data(bundle, sft_review_config("b31"))
    expected = 0.65 * 12.5 * 0.05 / 1.4 * 1_000_000 * _discounted_years(2)
    assert result.cva_rwa == pytest.approx(expected)
    rows = result.results.collect().filter(pl.col("risk_type") == "CCR_SFT")
    assert rows.filter(pl.col("cva_sft_covered"))["cva_covered_ead"].to_list() == [1e6]
    assert all(err.code not in {"CCR039", "CCR040", "CCR041"} for err in result.errors)


def test_covered_sft_missing_regulatory_ead_does_not_publish_partial_cva():
    raw = build_raw_data_bundle_sft_review(
        build_sft_bundle(
            [
                sft_trade(
                    "covered",
                    "SET",
                    cva_fair_valued=True,
                    cva_risk_material=True,
                    cva_effective_maturity_years=2.0,
                )
            ]
        )
    )
    result = PipelineOrchestrator().run_with_data(
        replace(raw, cva_counterparties=_counterparty(SFT_REVIEW_CP_CQS2)), sft_review_config("b31")
    )
    assert result.cva_rwa is None
    assert any(err.code == "CCR040" and err.exposure_reference == "SET" for err in result.errors)


@pytest.mark.parametrize(
    ("booked", "opening", "expected_add_on", "missing"),
    [
        (date(2026, 12, 31), None, None, True),
        (date(2027, 1, 1), 40.0, 0.0, False),
        (date(2026, 12, 31), 0.0, 0.0, False),
    ],
)
def test_transition_trade_date_and_missing_snapshot_through_pipeline(
    booked, opening, expected_add_on, missing
):
    from tests.fixtures.ccr.p829_addon_builder import build_p829_bundle

    raw = build_p829_bundle("non_financial", True)
    trades = raw.ccr.trades.trades.with_columns(pl.lit(booked).alias("trade_date"))
    sets = raw.ccr.netting_sets.netting_sets.with_columns(
        pl.lit(opening, dtype=pl.Float64).alias("opening_alpha_add_on")
    )
    raw = replace(
        raw,
        ccr=replace(
            raw.ccr,
            trades=replace(raw.ccr.trades, trades=trades),
            netting_sets=replace(raw.ccr.netting_sets, netting_sets=sets),
        ),
    )
    result = PipelineOrchestrator().run_with_data(raw, sft_review_config("b31"))
    rows = result.results.collect().filter(pl.col("risk_type") == "CCR_DERIVATIVE")
    assert rows["transitional_add_on"].item() == expected_add_on
    assert any(err.code == "CCR039" for err in result.errors) is missing


def test_sft_coverage_warns_only_when_bank_scope_is_undetermined():
    trades = [
        sft_trade("missing-fair", "A", cva_fair_valued=None, cva_risk_material=True),
        sft_trade("missing-material", "B", cva_fair_valued=True),
        sft_trade("amortised", "C", cva_fair_valued=False),
        sft_trade("immaterial", "D", cva_fair_valued=None, cva_risk_material=False),
    ]
    bundle = build_raw_data_bundle_sft_review(build_sft_bundle(trades))
    result = PipelineOrchestrator().run_with_data(
        replace(bundle, ccr=None, cva_counterparties=_counterparty(SFT_REVIEW_CP_CQS2)),
        sft_review_config("b31"),
    )
    assert result.cva_rwa is None
    assert {(e.exposure_reference, e.field_name) for e in result.errors if e.code == "CCR041"} == {
        ("missing-fair", "cva_fair_valued"),
        ("missing-material", "cva_risk_material"),
    }
