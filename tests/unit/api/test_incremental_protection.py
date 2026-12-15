"""Whole protection contracts and external deposits stay in their connected component."""

from __future__ import annotations

from dataclasses import replace

import polars as pl
import pytest
from tests.fixtures.raw_bundle import make_raw_bundle, seal_raw_table
from tests.unit.api.test_incremental import _CONFIG, _assert_parity, _book, _protected_book

from rwa_calc.api import IncrementalCalculator
from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.validation import validate_bundle_values, validate_column_values
from rwa_calc.data.schemas import VALID_ISSUER_TYPES
from rwa_calc.engine.pipeline import PipelineOrchestrator


def _guarantees(balance: float, *, attachment: float = 0.0) -> RawDataBundle:
    """A has cash, then shares cover with B from two providers. C has its own contract."""
    book = _protected_book(balance, guaranteed=True)
    assert book.guarantees is not None
    providers = book.counterparties.collect()
    added = providers.filter(pl.col("counterparty_reference") == "P").with_columns(
        counterparty_reference=pl.lit("T"), counterparty_name=pl.lit("T")
    )
    contracts = book.guarantees.collect().with_columns(
        guarantee_reference=pl.Series(["JOINT", "JOINT", "C_ONLY"]),
        guarantor=pl.Series(["P", "T", "S"]),
        attachment_amount=pl.Series([attachment, 0.0, 0.0]),
    )
    return replace(
        book,
        counterparties=seal_raw_table(pl.concat([providers, added]), "counterparties"),
        guarantees=seal_raw_table(contracts, "guarantees"),
        collateral=seal_raw_table(
            pl.DataFrame(
                {
                    "collateral_reference": ["CASH"],
                    "beneficiary_type": ["loan"],
                    "beneficiary_reference": ["L1"],
                    "collateral_type": ["cash"],
                    "market_value": [10_000.0],
                    "currency": ["GBP"],
                    "is_eligible_financial_collateral": [True],
                }
            ),
            "collateral",
        ),
    )


def _deposits(balance: float, value: float) -> RawDataBundle:
    """The holder need not itself borrow from the bank or occur in the counterparty table."""
    book = _book(balance, corporate=True)
    return make_raw_bundle(
        loans=book.loans,
        counterparties=book.counterparties,
        collateral=pl.DataFrame(
            {
                "collateral_reference": ["D1", "D2", "D3"],
                "collateral_type": ["cash"] * 3,
                "beneficiary_type": ["loan"] * 3,
                "beneficiary_reference": ["L1", "L3", "L4"],
                "held_by_counterparty_reference": ["BANK-1", "BANK-1", "BANK-2"],
                "issuer_type": ["institution"] * 3,
                "issuer_cqs": [2] * 3,
                "currency": ["GBP"] * 3,
                "market_value": [value, 70_000.0, 10_000.0],
                "is_eligible_financial_collateral": [True] * 3,
            }
        ),
    )


def test_shared_contract_keeps_provider_groups_together() -> None:
    session = IncrementalCalculator(_guarantees(200_000.0), _CONFIG)
    assert not session.baseline.errors
    update = session.reprice_loans({"L1": 40_000.0})
    assert update.mode == "incremental", update.reason
    assert (update.repriced_loans, update.reused_loans) == (3, 1)
    # The cash and reduced draw leave the other borrower more shared cover.
    sibling = pl.col("exposure_reference") == "L3__G_T"
    assert session.baseline.results.filter(sibling).select("ead_final").collect().item() == 60_000.0
    assert update.result.results.filter(sibling).select("ead_final").collect().item() == 90_000.0
    _assert_parity(
        update.result, PipelineOrchestrator().run_with_data(_guarantees(40_000.0), _CONFIG)
    )


def test_external_deposit_keeps_the_holder_group_and_substitution() -> None:
    session = IncrementalCalculator(_deposits(200_000.0, 90_000.0), _CONFIG)
    assert not session.baseline.errors
    changed = _deposits(40_000.0, 25_000.0)
    update = session.recalculate(changed)
    assert update.mode == "incremental", update.reason
    assert (update.repriced_loans, update.reused_loans) == (3, 1)
    _assert_parity(update.result, PipelineOrchestrator().run_with_data(changed, _CONFIG))


def test_tranched_protection_never_loses_its_full_run_warning() -> None:
    session = IncrementalCalculator(_guarantees(200_000.0, attachment=10_000.0), _CONFIG)
    assert session.baseline.errors
    update = session.reprice_loans({"L1": 40_000.0})
    assert update.mode == "full"
    _assert_parity(
        update.result,
        PipelineOrchestrator().run_with_data(_guarantees(40_000.0, attachment=10_000.0), _CONFIG),
    )


@pytest.mark.parametrize(
    "kind, holder, issuer, valid",
    [
        ("cash", "B1", "institution", True),
        ("cash", "B1", "BANK", True),
        ("cash", "B1", "credit_institution", True),
        ("cash", None, "institution", False),
        ("cash", "  ", "institution", False),
        ("bond", "B1", "institution", False),
        ("cash", "B1", "invalid issuer", False),
    ],
)
def test_institution_issuer_only_for_held_deposits(
    kind: str, holder: str | None, issuer: str, valid: bool
) -> None:
    book = _deposits(200_000.0, 90_000.0)
    assert book.collateral is not None
    items = seal_raw_table(
        book.collateral.with_columns(
            collateral_type=pl.lit(kind),
            held_by_counterparty_reference=pl.lit(holder, dtype=pl.String),
            issuer_type=pl.lit(issuer),
        ),
        "collateral",
    )
    batched = validate_bundle_values(replace(book, collateral=items))
    fallback = validate_column_values(items, "issuer_type", VALID_ISSUER_TYPES, "collateral")
    for findings in (batched, fallback):
        warnings = [e for e in findings if e.code == "DQ006" and e.field_name == "issuer_type"]
        assert len(warnings) == (0 if valid else 1)
