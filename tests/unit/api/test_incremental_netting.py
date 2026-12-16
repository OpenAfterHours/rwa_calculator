"""Fixed netting agreements must retain all siblings and ordinary CRM calculations."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import polars as pl
import pytest
from tests.fixtures.raw_bundle import seal_raw_table
from tests.unit.api.test_incremental import _assert_parity
from tests.unit.api.test_retail_quotes import _CONFIG, _book

from rwa_calc.api import IncrementalCalculator
from rwa_calc.api._incremental_netting import index_netting
from rwa_calc.engine.pipeline import PipelineOrchestrator

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawDataBundle


def _netted(
    first: float = 100_000.0, deposit: float = -60_000.0, control: float = 110_000.0
) -> RawDataBundle:
    """Two drawn siblings sharing a deposit and two independent controls."""
    book = _book([first, 200_000.0, deposit, control, 90_000.0])
    loans = book.loans.with_columns(
        counterparty_reference=pl.Series(["C0", "C0", "C0", "C3", "C4"]),
        netting_agreement_reference=pl.Series(["N", "N", "N", None, None]),
    )
    return replace(book, loans=seal_raw_table(loans, "loans"))


@pytest.mark.parametrize(
    ("reference", "value", "expected", "count"),
    [
        ("L0", 400_000.0, {"first": 400_000.0}, 3),
        ("L2", -90_000.0, {"deposit": -90_000.0}, 3),
        ("L3", 180_000.0, {"control": 180_000.0}, 1),
    ],
)
def test_draw_deposit_and_unrelated_edit_replay_full_ledger(
    reference: str, value: float, expected: dict[str, float], count: int
) -> None:
    session = IncrementalCalculator(_netted(), _CONFIG)
    update = session.reprice_loans({reference: value})
    assert update.mode == "incremental", update.reason
    assert update.repriced_loans == count
    fresh = PipelineOrchestrator().run_with_data(_netted(**expected), _CONFIG)
    _assert_parity(update.result, fresh)
    if reference != "L3":
        sibling = pl.col("exposure_reference") == "L1"
        old = session.baseline.results.filter(sibling).select("on_bs_netting_amount").collect()
        new = update.result.results.filter(sibling).select("on_bs_netting_amount").collect()
        assert old.item() != new.item()


def test_fixed_snapshot_reprices_but_losing_the_pool_rebuilds() -> None:
    session = IncrementalCalculator(_netted(), _CONFIG)
    revised = _netted(deposit=-30_000.0)
    update = session.recalculate(revised)
    assert update.mode == "incremental", update.reason
    _assert_parity(update.result, PipelineOrchestrator().run_with_data(revised, _CONFIG))
    assert session.reprice_loans({"L2": 5_000.0}).mode == "full"


def test_decline_changed_identity_and_unsupported_pools() -> None:
    loans = _netted().loans.collect()
    pools = index_netting(loans)
    assert pools is not None and pools.active
    assert not pools.accepts(loans.with_columns(netting_agreement_reference=pl.lit("changed")))
    assert (
        index_netting(loans.with_columns(counterparty_reference=pl.col("loan_reference"))) is None
    )
    assert index_netting(loans.with_columns(drawn_amount=pl.col("drawn_amount").abs())) is None
    assert index_netting(loans.with_columns(maturity_date=pl.lit(None, pl.Date))) is None
