"""Annex II OF07 c0230 and c0235 on eligible counterparty credit exposures."""

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.conformance.test_pra001_complex_groups import REPORTING_DATE, _fact
from tests.fixtures.ccr.p828_alpha_builder import _build_netting_set, _build_raw_ccr_bundle
from tests.fixtures.ccr.sft_fccm_review_builder import build_sft_bundle, sft_collateral, sft_trade
from tests.fixtures.ccr.trade_builder import Trade, create_trades
from tests.fixtures.raw_bundle import make_raw_bundle


@pytest.mark.parametrize("rated_cp", ["DERIVATIVE", "REPO"])
def test_ccr_counterparty_assessment_reconciles_across_instruments(rated_cp: str) -> None:
    counterparties = pl.DataFrame(
        {
            "counterparty_reference": ["DERIVATIVE", "REPO"],
            "entity_type": ["corporate", "corporate"],
            "counterparty_type": ["non_financial", "non_financial"],
            "country_code": ["GB", "GB"],
        }
    )
    ratings = pl.DataFrame(
        [
            {
                "rating_reference": "E",
                "counterparty_reference": rated_cp,
                "rating_type": "external",
                "rating_agency": "NOMINATED_ECAI",
                "rating_date": REPORTING_DATE,
                "cqs": 2,
            }
        ]
    )
    trade = Trade(
        trade_id="FX",
        netting_set_id="FX-SET",
        asset_class="fx",
        transaction_type="derivative",
        notional=1_000_000,
        currency="GBP",
        notional_leg2=1_250_000,
        currency_leg2="USD",
        mtm_value=1_000,
        start_date=REPORTING_DATE,
        maturity_date=date(2029, 3, 31),
    )
    ccr = _build_raw_ccr_bundle(create_trades([trade]), _build_netting_set("FX-SET", "DERIVATIVE"))
    sft = build_sft_bundle(
        [
            sft_trade(
                "RR",
                "REPO-SET",
                counterparty_reference="REPO",
                notional=1_000_000,
                exposure_collateral_type="cash",
            )
        ],
        [sft_collateral("CASH", "REPO-SET", "cash", 750_000)],
    )
    bundle = make_raw_bundle(
        counterparties=counterparties,
        ratings=ratings,
        ccr=ccr,
        sft=sft,
        fx_rates=pl.DataFrame([{"currency_from": "USD", "currency_to": "GBP", "rate": 0.8}]),
    )
    result = PipelineOrchestrator().run_with_data(
        bundle, CalculationConfig.basel_3_1(reporting_date=REPORTING_DATE)
    )
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    facts = build_canonical_return(
        corep, ReturnHeader("5493001KJTIIGC8Y1R12", REPORTING_DATE, "PRA001")
    ).canonical.facts
    # 1.0 alpha times £1k positive MTM plus 4% of £1m. The reverse repo has a £250k cash shortfall.
    rated_ead, unrated_ead = (41_000, 250_000) if rated_cp == "DERIVATIVE" else (250_000, 41_000)
    for sheet in ("0001", "0008"):
        assert _fact(facts, sheet, "0010", "0220") == pytest.approx(rated_ead * 0.5 + unrated_ead)
        assert _fact(facts, sheet, "0010", "0230") == pytest.approx(rated_ead * 0.5)
        assert _fact(facts, sheet, "0010", "0235") == pytest.approx(unrated_ead)
