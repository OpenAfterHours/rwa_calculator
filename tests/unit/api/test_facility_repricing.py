"""Reprice complete facility trees, including other borrowers' commitments and claims."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import polars as pl
from tests.benchmarks.linked_portfolio import CONFIG, linked_book
from tests.fixtures.raw_bundle import seal_raw_table
from tests.unit.api.test_incremental import _assert_parity

from rwa_calc.api import IncrementalCalculator
from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle
from rwa_calc.engine.pipeline import PipelineOrchestrator


def _amount(result: AggregatedResultBundle, reference: str, field: str) -> float:
    return (
        result.results.filter(pl.col("exposure_reference") == reference)
        .select(field)
        .collect()
        .item()
    )


def _nested(draw: float) -> RawDataBundle:
    """B's £800k sub-limit under A includes B's loan and a £100k issued contingent."""
    data = linked_book(2, draw)
    facilities = data.facilities.with_columns(
        limit=pl.col("facility_reference").replace_strict(
            {"FA-0": 1_600_000.0, "FB-0": 800_000.0}, default=pl.col("limit")
        )
    )
    extra = pl.LazyFrame(
        {
            "parent_facility_reference": ["FA-0", "FB-0", "FA-1"],
            "child_reference": ["FB-0", "LC-0", "LC-1"],
            "child_type": ["facility", "contingent", "contingent"],
        }
    )
    issued = pl.DataFrame(
        {
            "contingent_reference": ["LC-0", "LC-1"],
            "counterparty_reference": ["B-0", "A-1"],
            "currency": ["GBP"] * 2,
            "value_date": [date(2025, 3, 31)] * 2,
            "maturity_date": [date(2033, 3, 31)] * 2,
            "nominal_amount": [100_000.0, 50_000.0],
            "obs_product": ["STANDBY_LC_NON_CREDIT_SUBSTITUTE"] * 2,
            "product_type": ["standby_letter_of_credit"] * 2,
            "bs_type": ["OFB"] * 2,
            "is_obs_commitment": [False] * 2,
            "due_diligence_performed": [True] * 2,
        }
    )
    # No lending or collateral links. Only the sub-limit connects A and B.
    return replace(
        data,
        facilities=seal_raw_table(facilities, "facilities"),
        facility_mappings=seal_raw_table(
            pl.concat([data.facility_mappings, extra]), "facility_mappings"
        ),
        contingents=seal_raw_table(issued, "contingents"),
        collateral=None,
        collateral_links=None,
    )


def test_cross_borrower_sub_limit_preserves_contingents_and_removes_exhausted_residual() -> None:
    session = IncrementalCalculator(_nested(300_000.0), CONFIG)
    assert not session.baseline.errors
    assert _amount(session.baseline, "FA-0_UNDRAWN_RESIDUAL", "undrawn_amount") == 300_000.0
    updated = session.reprice_loans({"A1-0": 600_000.0})
    assert updated.mode == "incremental", updated.reason
    assert (updated.repriced_loans, updated.reused_loans) == (3, 4)
    reference = PipelineOrchestrator().run_with_data(_nested(600_000.0), CONFIG)
    _assert_parity(updated.result, reference)
    rows = updated.result.results.collect()["exposure_reference"]
    assert "FA-0_UNDRAWN_RESIDUAL" not in rows
    assert _amount(updated.result, "FA-0_UNDRAWN_FB-0", "undrawn_amount") == 100_000.0
    assert _amount(updated.result, "LC-0", "nominal_amount") == 100_000.0
    assert _amount(updated.result, "LC-1", "nominal_amount") == 50_000.0


def _facility_cash(draw: float) -> RawDataBundle:
    """Each cash item covers loan A1 first, then facility FB, held by another obligor."""
    data = linked_book(2, draw)
    assert data.collateral_links is not None
    links = data.collateral_links.with_columns(
        beneficiary_type=pl.when(pl.col("priority") == 2)
        .then(pl.lit("facility"))
        .otherwise(pl.col("beneficiary_type")),
        beneficiary_reference=pl.col("beneficiary_reference").str.replace("^B1-", "FB-"),
    )
    return replace(data, collateral_links=seal_raw_table(links, "collateral_links"))


def test_cash_only_connection_to_a_second_facility_reprices_its_borrower() -> None:
    session = IncrementalCalculator(_facility_cash(300_000.0), CONFIG)
    assert not session.baseline.errors
    assert _amount(session.baseline, "B1-0", "ead_final") == 300_000.0
    updated = session.reprice_loans({"A1-0": 500_000.0})
    assert updated.mode == "incremental", updated.reason
    assert (updated.repriced_loans, updated.reused_loans) == (3, 4)
    reference = PipelineOrchestrator().run_with_data(_facility_cash(500_000.0), CONFIG)
    _assert_parity(updated.result, reference)
    assert _amount(updated.result, "B1-0", "ead_final") == 500_000.0
    assert _amount(updated.result, "B1-1", "ead_final") == 300_000.0


def test_reopening_a_shared_flat_limit_runs_full_assignment() -> None:
    """The baseline has no undrawn candidate. A partial repayment creates two."""

    def shared(draw: float) -> RawDataBundle:
        data = linked_book(2, draw)
        loans = data.loans.with_columns(
            counterparty_reference=pl.when(pl.col("loan_reference") == "A2-0")
            .then(pl.lit("B-0"))
            .otherwise(pl.col("counterparty_reference"))
        )
        return replace(
            data, loans=seal_raw_table(loans, "loans"), collateral=None, collateral_links=None
        )

    session = IncrementalCalculator(shared(800_000.0), CONFIG)
    assert not session.baseline.errors
    assert "FA-0_UNDRAWN" not in session.baseline.results.collect()["exposure_reference"]
    updated = session.reprice_loans({"A1-0": 500_000.0})
    assert updated.mode == "full" and "facility" in updated.reason
    assert updated.reused_loans == 0
    assert updated.result.facility_share_resolution is not None
    assert updated.result.facility_share_resolution.collect().height == 2
    reference = PipelineOrchestrator().run_with_data(shared(500_000.0), CONFIG)
    _assert_parity(updated.result, reference)
