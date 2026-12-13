"""IRB quote projections reconcile to independent, complete pipeline scenarios."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from unittest.mock import patch

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from tests.fixtures.irb_test_helpers import (
    create_firb_only_model_permissions,
    create_full_irb_model_permissions,
)
from tests.fixtures.raw_bundle import seal_raw_table
from tests.unit.api.test_incremental import _book
from tests.unit.api.test_retail_quotes import _book as _personal_loans

from rwa_calc.api import IncrementalCalculator
from rwa_calc.api._incremental_irb import IRBQuoteIndex, prepare_irb
from rwa_calc.api._incremental_quote import LoanQuote
from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.materialise import current_edge_events, materialise_edge
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.engine.stages import calc

_CONFIG = CalculationConfig.basel_3_1(
    reporting_date=date(2030, 6, 30), permission_mode=PermissionMode.IRB
)
_GRAPH = {"A": {"P"}, "B": {"P"}, "P": {"A", "B"}}
_KEY = "source_exposure_reference"


def _portfolio(
    *,
    balance: float = 200_000.0,
    pd: float = 0.0005,
    lgd: float | None = None,
    maturity: date = date(2030, 1, 1),
    mixed: bool = False,
    sa_balance: float = 150_000.0,
) -> RawDataBundle:
    data = _book(balance, corporate=True)
    permissions = create_firb_only_model_permissions()
    rows = data.loans.with_columns(
        pl.when(pl.col("loan_reference") == "L1")
        .then(maturity)
        .otherwise(pl.col("maturity_date"))
        .alias("maturity_date"),
        pl.when(pl.col("loan_reference") == "L4")
        .then(sa_balance)
        .otherwise(pl.col("drawn_amount"))
        .alias("drawn_amount"),
    )
    if lgd is not None:
        permissions = create_full_irb_model_permissions()
        rows = rows.with_columns(
            pl.when(pl.col("loan_reference") == "L1").then(lgd).otherwise(0.36).alias("lgd")
        )
    ratings = pl.DataFrame(
        {
            "rating_reference": ["R1", "R2", "R3"],
            "counterparty_reference": ["A", "B", "C"],
            "rating_type": ["internal"] * 3,
            "pd": [pd, 0.0005, 0.0005],
            "rating_date": [date(2026, 1, 1)] * 3,
            "model_id": ["TEST_FULL_IRB"] * 3,
        }
    )
    return replace(
        data,
        loans=seal_raw_table(rows, "loans"),
        model_permissions=seal_raw_table(permissions, "model_permissions"),
        ratings=seal_raw_table(ratings.head(2) if mixed else ratings, "ratings"),
    )


def _index(data: RawDataBundle) -> IRBQuoteIndex:
    baseline = PipelineOrchestrator().run_with_data(data, _CONFIG)
    assert not baseline.errors
    index = prepare_irb(data, _CONFIG, baseline, _GRAPH)
    assert index is not None
    return index


def _check(
    quote: LoanQuote | None,
    expected: RawDataBundle,
    repriced: int,
    config: CalculationConfig = _CONFIG,
) -> None:
    assert quote is not None and quote.mode == "indexed"
    count = expected.loans.select(pl.len()).collect().item()
    assert quote.repriced_loans == repriced and quote.reused_loans == count - repriced
    fresh = PipelineOrchestrator().run_with_data(expected, config)
    assert not fresh.errors
    assert quote.el_summary == fresh.el_summary
    assert quote.output_floor_summary == fresh.output_floor_summary
    assert fresh.output_floor_summary is not None
    assert quote.total_rwa == pytest.approx(fresh.output_floor_summary.total_rwa_post_floor)
    assert quote.affected is not None
    assert quote.delta_rwa == pytest.approx(
        (quote.affected["rwa_final"] - quote.affected["previous_rwa"]).sum()
    )
    cols = [_KEY, "ead_final", "rwa_final", "expected_loss", "sa_rwa", "rwa_pre_floor"]
    assert_frame_equal(
        quote.affected.select(cols).sort(_KEY),
        fresh.results.filter(pl.col(_KEY).is_in(quote.affected[_KEY].implode()))
        .select(cols)
        .sort(_KEY)
        .collect(),
    )


def test_full_and_component_pricing_share_one_sa_checkpoint_and_match_the_lazy_plan() -> None:
    """The checkpoint includes IRB floor inputs as well as immediately priced SA rows."""
    checkpoint_rows: list[int] = []

    def checkpoint(plan: pl.LazyFrame, config: CalculationConfig, label: str) -> pl.LazyFrame:
        # An extra component-specific checkpoint would appear here before this one.
        assert current_edge_events()[-1].label == "re_split_exit"
        frame = materialise_edge(plan, config, label)
        checkpoint_rows.append(current_edge_events()[-1].rows)
        return frame

    revised = _portfolio(mixed=True, balance=1_000_000.0)
    with patch.object(calc, "materialise_edge", lambda frame, *_: frame):
        reference = PipelineOrchestrator().run_with_data(revised, _CONFIG)
    ledger = reference.results.collect()
    assert not reference.errors
    assert ledger["approach_applied"].n_unique() == 2
    assert reference.output_floor_summary and reference.output_floor_summary.portfolio_floor_binding
    assert reference.el_summary is not None

    with patch.object(calc, "materialise_edge", checkpoint):
        full = PipelineOrchestrator().run_with_data(revised, _CONFIG)
        session = IncrementalCalculator(_portfolio(mixed=True), _CONFIG)
        update = session.reprice_loans({"L1": 1_000_000.0})

    assert update.mode == "incremental", update.reason
    assert checkpoint_rows == [4, 4, 3]
    for result in (full, update.result):
        assert result.errors == reference.errors
        assert result.output_floor_summary == reference.output_floor_summary
        assert result.el_summary == reference.el_summary
        assert_frame_equal(
            result.results.collect().sort("exposure_reference"),
            ledger.sort("exposure_reference"),
            check_exact=True,
        )


def test_firb_rebuilds_floor_and_el_when_a_draw_crosses_the_group_retail_limit() -> None:
    session = IncrementalCalculator(_portfolio(), _CONFIG)
    quote = session.quote_loans({"L1": 1_000_000.0})
    _check(quote, _portfolio(balance=1_000_000.0), 1)
    assert (
        quote and quote.output_floor_summary and quote.output_floor_summary.portfolio_floor_binding
    )
    unchanged = session.quote_loans({"L1": 200_000.0})
    assert unchanged and unchanged.mode == "reused"
    assert unchanged.output_floor_summary == session.baseline.output_floor_summary


def test_airb_pd_reprices_the_obligor_and_lgd_and_maturity_reprice_the_loan() -> None:
    session = IncrementalCalculator(_portfolio(lgd=0.36), _CONFIG)
    maturity = date(2034, 6, 30)
    quote = session.quote_loans(
        {"L1": 2e6}, pds={"A": 0.1}, lgds={"L1": 0.03}, maturity_dates={"L1": maturity}
    )
    _check(quote, _portfolio(balance=2e6, pd=0.1, lgd=0.03, maturity=maturity), 2)
    assert quote and quote.output_floor_summary
    assert not quote.output_floor_summary.portfolio_floor_binding
    assert quote.affected is not None
    # The floor no longer binds, so even other borrowers lose their previous add-on.
    assert set(quote.affected[_KEY]) == {"L1", "L2", "L3", "L4"}


def test_mixed_book_preserves_the_sa_leg_and_accepts_independently_priced_sa_edits() -> None:
    index = _index(_portfolio(mixed=True))
    assert set(index.positions) == {"L1", "L2", "L3"}
    _check(index.price({"L1": 3e5}), _portfolio(mixed=True, balance=3e5), 1)
    expected = _portfolio(mixed=True, balance=3e5, sa_balance=2e5)
    sa = pl.DataFrame(
        {_KEY: ["L4"], "previous_rwa": [127_500.0], "ead_final": [2e5], "rwa_final": [170_000.0]}
    )
    _check(index.price({"L1": 3e5}, sa_changes=sa, sa_repriced=1), expected, 2)


def test_firb_fail_closed_for_default_or_a_change_of_treatment() -> None:
    index = _index(_portfolio())
    assert index.price({}, pds={"A": 1.0}) is None
    assert index.price({}, pds={"Z": 0.04}) is None
    assert index.price({}, lgds={"L2": 0.5}) is None
    assert index.price({}, maturity_dates={"L2": date(2024, 1, 1)}) is None
    assert index.price({"L2": float("inf")}) is None
    assert index.price({"L1": 0.0}) is None


def test_public_mixed_retail_sa_and_irb_quotes_share_portfolio_controls() -> None:
    def book(corporate: float, retail: float) -> RawDataBundle:
        borrowers = _portfolio(balance=corporate)
        personal = _personal_loans([retail])
        return replace(
            borrowers,
            loans=seal_raw_table(pl.concat([borrowers.loans, personal.loans]), "loans"),
            counterparties=seal_raw_table(
                pl.concat([borrowers.counterparties, personal.counterparties]),
                "counterparties",
            ),
        )

    session = IncrementalCalculator(book(200_000.0, 100_000.0), _CONFIG)
    quote = session.quote_loans({"L1": 1_000_000.0, "L0": 950_000.0})
    _check(quote, book(1_000_000.0, 950_000.0), 2)


def test_capital_inputs_and_floor_recalculated_independently_on_repeated_quotes() -> None:
    config = replace(
        _CONFIG,
        output_floor=replace(
            _CONFIG.output_floor, gcra_amount=15_000.0, sa_t2_credit=500.0, art_40_deductions=25.0
        ),
    )
    session = IncrementalCalculator(_portfolio(), config)
    baseline = session.baseline
    original = baseline.results.select("rwa_final").collect().clone()
    first = session.quote_loans({"L1": 1_200_000.0})
    _check(first, _portfolio(balance=1_200_000.0), 1, config)
    assert baseline.output_floor_summary and first.output_floor_summary
    assert first.output_floor_summary.gcra_amount > baseline.output_floor_summary.gcra_amount
    second = session.quote_loans({}, pds={"A": 0.005})
    _check(second, _portfolio(pd=0.005), 2, config)
    assert_frame_equal(session.baseline.results.select("rwa_final").collect(), original)


def test_mixed_group_or_ambiguous_internal_grade_declines_projection() -> None:
    data = _portfolio(mixed=True)
    baseline = PipelineOrchestrator().run_with_data(data, _CONFIG)
    assert not baseline.errors
    cross_book = {**_GRAPH, "C": {"P"}, "P": {"A", "B", "C"}}
    assert prepare_irb(data, _CONFIG, baseline, cross_book) is None
    assert data.ratings is not None
    duplicated = pl.concat([data.ratings, data.ratings.limit(1)])
    ambiguous = replace(data, ratings=seal_raw_table(duplicated, "ratings"))
    assert prepare_irb(ambiguous, _CONFIG, baseline, _GRAPH) is None
