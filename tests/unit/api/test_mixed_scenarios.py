"""Compare portfolio-sensitive scenarios with the complete pipeline."""

from __future__ import annotations

from dataclasses import replace

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from tests.benchmarks.linked_portfolio import CONFIG, linked_book
from tests.fixtures.raw_bundle import seal_raw_table
from tests.unit.api.test_incremental import _assert_parity
from tests.unit.api.test_retail_quotes import _book

from rwa_calc.api import IncrementalCalculator
from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.engine.pipeline import PipelineOrchestrator


def _mixed(draw: float = 300_000.0, personal: float = 100_000.0) -> RawDataBundle:
    corp = linked_book(2, draw)
    people = _book([personal, 500_000.0])
    assert corp.collateral is not None
    return replace(
        corp,
        loans=seal_raw_table(pl.concat([corp.loans, people.loans]), "loans"),
        counterparties=seal_raw_table(
            pl.concat([corp.counterparties, people.counterparties]), "counterparties"
        ),
        collateral=seal_raw_table(
            corp.collateral.with_columns(
                collateral_type=pl.when(pl.col("collateral_reference") == "Cash-1")
                .then(pl.lit("gold"))
                .otherwise(pl.lit("cash"))
            ),
            "collateral",
        ),
    )


def test_mixed_book_routing_and_whole_proposal_fallback() -> None:
    session = IncrementalCalculator(_mixed(), CONFIG)
    assert not session.baseline.errors
    quote = session.quote_loans({"A1-0": 500_000.0, "L0": 930_000.0})
    assert quote.mode == "indexed", quote.reason
    assert (quote.repriced_loans, quote.reused_loans) == (4, 5)
    expected = PipelineOrchestrator().run_with_data(_mixed(500_000.0, 930_000.0), CONFIG)
    assert quote.total_rwa == pytest.approx(expected.results.collect()["rwa_final"].sum())
    assert session.quote_loans({"L0": 100_000.0}).mode == "reused"
    # Both sides of the second pool must stay off the cash projection.
    update = session.quote_loans({"B1-1": 450_000.0, "L0": 930_000.0})
    assert update.mode == "incremental", update.reason
    revised = _mixed(personal=930_000.0)
    revised = replace(
        revised,
        loans=seal_raw_table(
            revised.loans.with_columns(
                drawn_amount=pl.when(pl.col("loan_reference") == "B1-1")
                .then(450_000.0)
                .otherwise(pl.col("drawn_amount"))
            ),
            "loans",
        ),
    )
    whole = PipelineOrchestrator().run_with_data(revised, CONFIG)
    assert update.total_rwa == pytest.approx(whole.results.collect()["rwa_final"].sum())


def test_multiple_cash_claims_on_one_loan_and_pledge_caps() -> None:
    def book(balance: float) -> RawDataBundle:
        data = linked_book(2, balance)
        assert data.collateral is not None and data.collateral_links is not None
        extra = data.collateral.head(1).with_columns(
            collateral_reference=pl.lit("extra"), market_value=pl.lit(75_000.0)
        )
        claims = data.collateral_links.filter(
            pl.col("collateral_reference") == "Cash-0"
        ).with_columns(collateral_reference=pl.lit("extra"), max_pledge_amount=pl.lit(40_000.0))
        return replace(
            data,
            collateral=seal_raw_table(pl.concat([data.collateral, extra]), "collateral"),
            collateral_links=seal_raw_table(
                pl.concat([data.collateral_links, claims]), "collateral_links"
            ),
        )

    session = IncrementalCalculator(book(300_000.0), CONFIG)
    assert not session.baseline.errors
    quote = session.quote_loans({"A1-0": 635_000.0})
    assert quote.mode == "indexed", quote.reason
    assert quote.affected is not None
    expected = PipelineOrchestrator().run_with_data(book(635_000.0), CONFIG)
    key = "source_exposure_reference"
    fields = [key, "ead_final", "rwa_final"]
    full = expected.results.select(fields).collect()
    assert_frame_equal(
        quote.affected.select(fields).filter(pl.col(key).is_in(full[key].implode())).sort(key),
        full.filter(pl.col(key).is_in(quote.affected[key].implode())).sort(key),
    )
    assert quote.total_rwa == pytest.approx(full["rwa_final"].sum())


def test_repricing_an_unprotected_loan_retains_active_crm_stages() -> None:
    session = IncrementalCalculator(_mixed(), CONFIG)
    updated = session.reprice_loans({"L0": 930_000.0})
    assert updated.mode == "incremental", updated.reason
    assert (updated.repriced_loans, updated.reused_loans) == (4, 5)
    _assert_parity(
        updated.result, PipelineOrchestrator().run_with_data(_mixed(personal=930_000.0), CONFIG)
    )


def test_global_retail_granularity_rechecks_unedited_borrowers() -> None:
    config = replace(CONFIG, enforce_retail_granularity=True)
    session = IncrementalCalculator(_book([200_000.0] * 500), config)
    assert session.baseline.results.collect()["qualifies_as_retail"].all()
    quote = session.quote_loans({"L0": 100_000.0})
    assert quote.mode == "indexed", quote.reason
    assert quote.repriced_loans == 500
    assert quote.affected is not None
    whole = PipelineOrchestrator().run_with_data(_book([100_000.0] + [200_000.0] * 499), config)
    assert quote.affected["qualifies_as_retail"].sum() == 1
    assert quote.total_rwa == pytest.approx(whole.results.collect()["rwa_final"].sum())


def test_shared_non_cash_revaluation_and_facility_limit_change() -> None:
    data = _mixed()
    assert data.collateral is not None
    revised = replace(
        data,
        collateral=seal_raw_table(
            data.collateral.with_columns(
                market_value=pl.when(pl.col("collateral_reference") == "Cash-1")
                .then(250_000.0)
                .otherwise(pl.col("market_value"))
            ),
            "collateral",
        ),
        facilities=seal_raw_table(
            data.facilities.with_columns(
                limit=pl.when(pl.col("facility_reference") == "FA-1")
                .then(900_000.0)
                .otherwise(pl.col("limit"))
            ),
            "facilities",
        ),
    )
    session = IncrementalCalculator(data, CONFIG)
    update = session.recalculate(revised)
    assert update.mode == "incremental", update.reason
    assert (update.repriced_loans, update.reused_loans) == (3, 6)
    _assert_parity(update.result, PipelineOrchestrator().run_with_data(revised, CONFIG))


@pytest.mark.parametrize("product", ["CCR", "SFT"])
def test_independent_retail_quote_next_to_fixed_trading_book(product: str) -> None:
    from tests.fixtures.ccr.golden_ccr_a11_a12 import CCR_A11_A12_COUNTERPARTY_REF
    from tests.fixtures.ccr.sft_bundle_builder import _seal_sft_trades, build_sft_bundle_a11
    from tests.fixtures.reporting_ccr_portfolio import build_reporting_ccr_bundle

    def combined(balance: float) -> RawDataBundle:
        retail = _book([balance, 130_000.0])
        if product == "CCR":
            other = build_reporting_ccr_bundle()
            return replace(
                other,
                loans=seal_raw_table(
                    pl.concat([retail.loans, other.loans]).with_columns(
                        due_diligence_performed=pl.lit(True)
                    ),
                    "loans",
                ),
                counterparties=seal_raw_table(
                    pl.concat([retail.counterparties, other.counterparties]), "counterparties"
                ),
            )
        cp = seal_raw_table(
            pl.DataFrame(
                {
                    "counterparty_reference": [CCR_A11_A12_COUNTERPARTY_REF],
                    "entity_type": ["corporate"],
                    "country_code": ["GB"],
                    "annual_revenue": [100_000_000.0],
                }
            ),
            "counterparties",
        )
        sft = build_sft_bundle_a11()
        trades = sft.trades.sft_trades.collect().with_columns(
            cva_fair_valued=pl.lit(False), cva_risk_material=pl.lit(False)
        )
        sft = replace(sft, trades=replace(sft.trades, sft_trades=_seal_sft_trades(trades)))
        return replace(
            retail,
            sft=sft,
            counterparties=seal_raw_table(pl.concat([retail.counterparties, cp]), "counterparties"),
        )

    session = IncrementalCalculator(combined(200_000.0), CONFIG)
    assert not session.baseline.errors
    assert session.baseline.results.collect().height > 2
    quote = session.quote_loans({"L0": 330_000.0})
    assert quote.mode == "indexed", quote.reason
    assert quote.repriced_loans == 1
    expected = PipelineOrchestrator().run_with_data(combined(330_000.0), CONFIG)
    assert expected.output_floor_summary is not None
    assert quote.total_rwa == pytest.approx(expected.output_floor_summary.total_rwa_post_floor)
    assert session.reprice_loans({"L0": 330_000.0}).mode == "full"


@pytest.mark.parametrize("supplied", [True, False])
def test_revalued_property_preserves_supplied_or_derived_ltv_decision(supplied: bool) -> None:
    from tests.fixtures.raw_bundle import make_raw_bundle
    from tests.fixtures.reporting_portfolio import (
        LN_CRE,
        LN_RETAIL,
        LN_RRE,
        _collateral,
        _counterparties,
        _loans,
    )

    def book(value: float) -> RawDataBundle:
        loans = _loans().filter(pl.col("loan_reference").is_in([LN_RRE, LN_CRE, LN_RETAIL]))
        people = _counterparties().filter(
            pl.col("counterparty_reference").is_in(loans["counterparty_reference"].implode())
        )
        return make_raw_bundle(
            loans=loans.with_columns(
                due_diligence_performed=pl.lit(True), ltv=pl.lit(None, dtype=pl.Float64)
            ),
            counterparties=people.with_columns(borrower_income_currency=pl.lit("GBP")),
            collateral=_collateral().with_columns(
                is_eligible_irb_collateral=pl.lit(True),
                property_ltv=pl.when(pl.col("beneficiary_reference") == LN_RRE)
                .then(pl.lit(400_000.0 / value if supplied else None, dtype=pl.Float64))
                .otherwise(pl.col("property_ltv")),
                currency=pl.lit("GBP"),
                market_value=pl.when(pl.col("beneficiary_reference") == LN_RRE)
                .then(value)
                .otherwise(pl.col("market_value")),
            ),
        )

    session = IncrementalCalculator(book(666_667.0), CONFIG)
    updated = session.recalculate(book(500_000.0))
    if supplied:
        assert not session.baseline.errors
        assert updated.mode == "incremental", updated.reason
        assert updated.repriced_loans == 1
    else:
        assert updated.mode == "full"
        assert "RE006" in {error.code for error in updated.result.errors}
    expected = PipelineOrchestrator().run_with_data(book(500_000.0), CONFIG)
    _assert_parity(updated.result, expected)
    assert updated.result.results.filter(pl.col("source_exposure_reference") == LN_RRE).collect()[
        "ltv"
    ][0] == pytest.approx(0.8)
    assert (
        updated.result.results.collect()["rwa_final"].sum()
        != session.baseline.results.collect()["rwa_final"].sum()
    )


def test_all_shared_facility_candidates_are_regenerated_on_every_assignment() -> None:
    def book(draw: float) -> RawDataBundle:
        data = linked_book(3, draw)
        loans = data.loans.with_columns(
            counterparty_reference=pl.when(pl.col("loan_reference").is_in(["A2-0", "A2-1"]))
            .then(pl.col("counterparty_reference").str.replace("A-", "B-"))
            .otherwise(pl.col("counterparty_reference"))
        )
        return replace(
            data, loans=seal_raw_table(loans, "loans"), collateral=None, collateral_links=None
        )

    session = IncrementalCalculator(book(300_000.0), CONFIG)
    assert not session.baseline.errors
    update = session.reprice_loans({"A1-0": 500_000.0})
    assert update.mode == "incremental", update.reason
    assert (update.repriced_loans, update.reused_loans) == (6, 4)
    expected = PipelineOrchestrator().run_with_data(book(500_000.0), CONFIG)
    _assert_parity(update.result, expected)
    decisions = update.result.facility_share_resolution
    comparison = expected.facility_share_resolution
    assert decisions is not None and comparison is not None
    assert decisions.collect().height == 4
    assert_frame_equal(decisions.collect(), comparison.collect(), check_row_order=False)


def test_unknown_or_ambiguous_model_edits_cannot_silently_disappear() -> None:
    from datetime import date

    from tests.unit.api.test_irb_quotes import _CONFIG, _portfolio

    book = _portfolio(lgd=0.36)
    session = IncrementalCalculator(book, _CONFIG)
    with pytest.raises(ValueError, match="unknown"):
        session.quote_loans({"L1": 300_000.0}, lgds={"missing": 0.3})
    with pytest.raises(ValueError, match="unknown"):
        session.quote_loans({}, pds={"missing": 0.03})
    revised = session.reprice_loans(
        {"L1": 300_000.0},
        pds={"A": 0.01},
        lgds={"L1": 0.4},
        maturity_dates={"L1": date(2033, 1, 1)},
    )
    expected = _portfolio(balance=300_000.0, pd=0.01, lgd=0.4, maturity=date(2033, 1, 1))
    _assert_parity(revised.result, PipelineOrchestrator().run_with_data(expected, _CONFIG))
    assert book.ratings is not None
    duplicate = replace(
        book,
        ratings=seal_raw_table(
            pl.concat(
                [
                    book.ratings,
                    book.ratings.head(1).with_columns(rating_reference=pl.lit("R-extra")),
                ]
            ),
            "ratings",
        ),
    )
    with pytest.raises(ValueError, match="ambiguous"):
        IncrementalCalculator(duplicate, _CONFIG).quote_loans({}, pds={"A": 0.03})


def test_foreign_draw_in_separate_pool_keeps_domestic_index() -> None:
    def book(balance: float) -> RawDataBundle:
        data = linked_book(2)
        foreign = pl.col("loan_reference") == "A1-1"
        loans = data.loans.with_columns(
            currency=pl.when(foreign).then(pl.lit("USD")).otherwise(pl.col("currency")),
            drawn_amount=pl.when(foreign).then(balance).otherwise(pl.col("drawn_amount")),
        )
        return replace(
            data,
            loans=seal_raw_table(loans, "loans"),
            fx_rates=seal_raw_table(
                pl.LazyFrame({"currency_from": ["USD"], "currency_to": ["GBP"], "rate": [0.8]}),
                "fx_rates",
            ),
        )

    session = IncrementalCalculator(book(375_000.0), CONFIG)
    assert not session.baseline.errors
    domestic = session.quote_loans({"A1-0": 500_000.0})
    assert domestic.mode == "indexed", domestic.reason
    assert domestic.delta_rwa == 120_000.0
    foreign = session.reprice_loans({"A1-1": 625_000.0})
    assert foreign.mode == "incremental", foreign.reason
    _assert_parity(foreign.result, PipelineOrchestrator().run_with_data(book(625_000.0), CONFIG))
