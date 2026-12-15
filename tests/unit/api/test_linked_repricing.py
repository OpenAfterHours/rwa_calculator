"""Differential scenarios for a finite cash pool and changing committed headroom."""

from __future__ import annotations

from dataclasses import replace

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from tests.benchmarks.linked_portfolio import CONFIG, linked_book
from tests.fixtures.raw_bundle import seal_raw_table
from tests.unit.api.test_incremental import _assert_parity

from rwa_calc.api import IncrementalCalculator
from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator


@pytest.fixture(scope="module")
def session() -> IncrementalCalculator:
    return IncrementalCalculator(linked_book(2), CONFIG)


@pytest.mark.parametrize("balance", [500_000.0, 800_000.0])
def test_complete_group_replaces_cash_slices_and_synthetic_rows(
    session: IncrementalCalculator, balance: float
) -> None:
    updated = session.reprice_loans({"A1-0": balance})
    assert updated.mode == "incremental", updated.reason
    assert (updated.repriced_loans, updated.reused_loans) == (3, 4)
    reference = PipelineOrchestrator().run_with_data(linked_book(2, balance), CONFIG)
    assert not reference.errors
    _assert_parity(updated.result, reference)
    rows = updated.result.results.collect()
    assert_frame_equal(
        rows.sort("exposure_reference"),
        reference.results.collect().sort("exposure_reference"),
        check_exact=True,
    )
    changes = dict(rows.select("exposure_reference", "rwa_final").iter_rows())
    assert changes["C1"] == 400_000.0
    assert changes["B1-0"] == min(balance, 600_000.0)
    assert changes.get("FA-0_UNDRAWN") == (120_000.0 if balance == 500_000 else None)
    assert changes["FA-1_UNDRAWN"] == 200_000.0
    reports = [
        COREPGenerator().generate_from_lazyframe(
            r.results,
            framework=CONFIG.framework.value,
            output_floor_summary=r.output_floor_summary,
            output_floor_config=CONFIG.output_floor,
        )
        for r in (updated.result, reference)
    ]
    actual, expected = reports
    assert actual.c_02_00 is not None and expected.c_02_00 is not None
    assert_frame_equal(actual.c_02_00, expected.c_02_00)
    assert actual.c07_00 and actual.c07_00.keys() == expected.c07_00.keys()
    for sheet, table in expected.c07_00.items():
        assert_frame_equal(actual.c07_00[sheet], table)


def test_new_undrawn_leg_and_whole_snapshot() -> None:
    scenario = IncrementalCalculator(linked_book(2, 800_000.0), CONFIG)
    revised = linked_book(2, 450_000.0)
    update = scenario.recalculate(revised)
    assert update.mode == "incremental", update.reason
    _assert_parity(update.result, PipelineOrchestrator().run_with_data(revised, CONFIG))
    quote = scenario.quote_loans({"A1-0": 450_000.0})
    assert quote.mode == "indexed"
    assert quote.delta_rwa == -210_000.0
    assert quote.affected is not None
    assert (
        quote.affected.filter(pl.col("source_exposure_reference") == "FA-0")["ead_final"].item()
        == 140_000.0
    )


def test_baseline_fixed_and_cash_priority_exhaustion(session: IncrementalCalculator) -> None:
    for amount, expected in (
        (100_000.0, -120_000.0),
        (500_000.0, 120_000.0),
        (600_000.0, 180_000.0),
        (750_000.0, 270_000.0),
        (800_000.0, 300_000.0),
    ):
        quote = session.quote_loans({"A1-0": amount})
        assert quote.mode == "indexed", quote.reason
        assert (quote.repriced_loans, quote.reused_loans) == (3, 4)
        assert quote.delta_rwa == expected
        assert quote.total_rwa == 1_800_000.0 + expected
        assert quote.affected is not None
        legs = dict(quote.affected.select("source_exposure_reference", "rwa_final").iter_rows())
        assert legs["B1-0"] == min(amount, 600_000.0)
        assert legs["A1-0"] == max(0.0, amount - 600_000.0)
        assert legs["FA-0"] == (800_000.0 - amount) * 0.4
        assert "C1" not in legs
    assert session.quote_loans({"A1-0": 300_000.0}).mode == "reused"
    with pytest.raises(ValueError, match="unknown"):
        session.quote_loans({"missing": 500_000.0})


def test_quote_recomputes_each_component_once(session: IncrementalCalculator) -> None:
    edits = {"A1-0": 700_000.0, "A2-0": 250_000.0, "A1-1": 200_000.0}
    quote = session.quote_loans(edits)
    assert quote.mode == "indexed", quote.reason
    assert (quote.repriced_loans, quote.reused_loans) == (6, 1)
    assert quote.delta_rwa == 210_000.0
    detailed = session.reprice_loans(edits)
    assert detailed.mode == "incremental", detailed.reason
    assert (
        quote.total_rwa
        == detailed.result.results.select(pl.col("rwa_final").sum()).collect().item()
    )


def test_limit_changes_reprice_all_attached_groups(session: IncrementalCalculator) -> None:
    book = linked_book(2)
    revised = replace(
        book,
        facilities=seal_raw_table(
            book.facilities.with_columns(limit=pl.lit(1_500_000.0)), "facilities"
        ),
    )
    updated = session.recalculate(revised)
    assert updated.mode == "incremental" and updated.reused_loans == 1
    _assert_parity(updated.result, PipelineOrchestrator().run_with_data(revised, CONFIG))


def test_ordinary_pipeline_does_not_prepare_incremental_indexes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from rwa_calc.api import incremental

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("An ordinary run must not build a scenario index")

    for name in (
        "index_facilities",
        "index_protection",
        "index_netting",
        "_neighbours",
        "prepare_quotes",
        "prepare_mixed",
    ):
        monkeypatch.setattr(incremental, name, unexpected)
    result = PipelineOrchestrator().run_with_data(linked_book(1), CONFIG)
    assert not result.errors
    assert result.results.select(pl.col("rwa_final").sum()).collect().item() == 1_100_000.0


def test_pledge_cap_changes_beneficiary_and_saturates() -> None:
    def capped(draw: float) -> RawDataBundle:
        book = linked_book(1, draw)
        assert book.collateral_links is not None
        links = book.collateral_links.with_columns(
            max_pledge_amount=pl.when(pl.col("priority") == 1).then(350_000.0)
        )
        return replace(book, collateral_links=seal_raw_table(links, "collateral_links"))

    quote = IncrementalCalculator(capped(300_000.0), CONFIG).quote_loans({"A1-0": 500_000.0})
    assert quote.mode == "indexed" and quote.affected is not None
    full = PipelineOrchestrator().run_with_data(capped(500_000.0), CONFIG)
    assert not full.errors
    expected = full.results.select("source_exposure_reference", "rwa_final").collect()
    legs = dict(quote.affected.select("source_exposure_reference", "rwa_final").iter_rows())
    assert (legs["A1-0"], legs["B1-0"]) == (150_000.0, 350_000.0)
    for key, rwa in expected.iter_rows():
        if key != "C1":
            assert legs[key] == rwa
    assert quote.total_rwa == expected["rwa_final"].sum()


def test_diagnostic_suppresses_summary_amounts(session: IncrementalCalculator) -> None:
    quote = session.quote_loans({"A1-0": float("nan")})
    assert quote.mode == "full" and quote.errors
    assert quote.total_rwa is None and quote.delta_rwa is None


def test_independent_control_skips_unrelated_pools(session: IncrementalCalculator) -> None:
    quote = session.quote_loans({"C1": 410_000.0})
    assert quote.mode == "indexed" and quote.repriced_loans == 1
    assert quote.delta_rwa == 10_000.0 and quote.total_rwa == 1_810_000.0


def test_independent_pool_scenarios_match_every_source_in_one_revised_book() -> None:
    # Each pool is independent, so one revised run is an oracle for all 15 quotes.
    draws = {f"A1-{i}": float(amount) for i, amount in enumerate(range(100_000, 800_001, 50_000))}
    data = linked_book(len(draws))
    session = IncrementalCalculator(data, CONFIG)
    loans = data.loans.with_columns(
        drawn_amount=pl.col("loan_reference").replace_strict(draws, default=pl.col("drawn_amount"))
    )
    revised = replace(data, loans=seal_raw_table(loans, "loans"))
    fresh = PipelineOrchestrator().run_with_data(revised, CONFIG)
    assert not fresh.errors
    expected = dict(
        fresh.results.select("source_exposure_reference", "rwa_final").collect().iter_rows()
    )
    delta = 0.0
    for i, (key, value) in enumerate(draws.items()):
        result = session.quote_loans({key: value})
        if value == 300_000.0:
            assert result.mode == "reused" and result.delta_rwa == 0
            continue
        assert result.mode == "indexed" and result.affected is not None
        assert result.delta_rwa is not None
        actual = dict(result.affected.select("source_exposure_reference", "rwa_final").iter_rows())
        sources = {f"{prefix}-{i}" for prefix in ("A1", "A2", "B1", "FA", "FB")}
        assert actual == {k: expected.get(k, 0.0) for k in sources}
        delta += result.delta_rwa
    assert session.baseline.output_floor_summary is not None
    assert session.baseline.output_floor_summary.total_rwa_post_floor + delta == sum(
        expected.values()
    )


def test_summary_uses_unallocated_portfolio_floor_when_necessary() -> None:
    cfg = replace(CONFIG, output_floor=replace(CONFIG.output_floor, sa_t2_credit=100_000.0))
    session = IncrementalCalculator(linked_book(1), cfg)
    quote = session.quote_loans({"A1-0": 500_000.0})
    updated = PipelineOrchestrator().run_with_data(linked_book(1, 500_000.0), cfg)
    base = session.baseline.output_floor_summary
    floor = updated.output_floor_summary
    assert base is not None and floor is not None and floor.portfolio_floor_binding
    assert (
        floor.total_rwa_post_floor
        > updated.results.select(pl.col("rwa_final").sum()).collect().item()
    )
    assert quote.mode == "incremental"
    assert quote.total_rwa == floor.total_rwa_post_floor
    assert quote.delta_rwa == floor.total_rwa_post_floor - base.total_rwa_post_floor


def test_quote_rejects_unknown_fields_and_offsetting_errors(session: IncrementalCalculator) -> None:
    from rwa_calc.api._incremental_quote import prepare_quotes
    from rwa_calc.contracts.edges import AGGREGATOR_EXIT_EDGE, seal

    data = linked_book(2)
    original = session.baseline
    for unsupported in (
        data.loans.with_columns(interest=pl.lit(1.0)),
        data.loans.with_columns(is_defaulted=pl.lit(True)),
    ):
        changed = replace(data, loans=seal_raw_table(unsupported, "loans"))
        assert prepare_quotes(changed, CONFIG, original, {}) is None
    # Unchanged book total, but two incorrect allocation results.
    revised = original.results.with_columns(
        rwa_final=pl.col("rwa_final")
        + pl.col("exposure_reference").replace_strict({"A2-0": 10.0, "B1-0": -10.0}, default=0.0)
    )
    altered = replace(original, results=seal(revised, AGGREGATOR_EXIT_EDGE))
    assert prepare_quotes(data, CONFIG, altered, {}) is None
