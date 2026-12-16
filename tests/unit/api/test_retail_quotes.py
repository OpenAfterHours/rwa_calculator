"""Independent retail quotes must re-evaluate qualification for every changed loan."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from tests.fixtures.raw_bundle import make_raw_bundle, seal_raw_table

from rwa_calc.api import IncrementalCalculator
from rwa_calc.api._incremental_retail import prepare_retail
from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.edges import AGGREGATOR_EXIT_EDGE, seal
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.engine.thresholds import regulatory_threshold
from rwa_calc.rulebook import RulepackV0

_CONFIG = CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30))


def _book(balances: list[float]) -> RawDataBundle:
    people = pl.DataFrame({"counterparty_reference": [f"C{i}" for i in range(len(balances))]})
    return make_raw_bundle(
        loans=people.with_columns(
            loan_reference=pl.Series([f"L{i}" for i in range(len(balances))]),
            drawn_amount=pl.Series(balances),
            book_code=pl.lit("RETAIL"),
            product_type=pl.lit("PERSONAL"),
            currency=pl.lit("GBP"),
            value_date=pl.lit(date(2025, 1, 1)),
            maturity_date=pl.lit(date(2030, 1, 1)),
            due_diligence_performed=pl.lit(True),
        ),
        counterparties=people.with_columns(
            entity_type=pl.lit("individual"),
            country_code=pl.lit("GB"),
            is_managed_as_retail=pl.lit(True),
            borrower_income_currency=pl.lit("GBP"),
        ),
    )


def test_retail_quote_rechecks_both_sides_of_the_threshold_and_keeps_baseline() -> None:
    limit = float(
        regulatory_threshold(
            RulepackV0.from_config(_CONFIG).pack, "retail_max_exposure", _CONFIG.eur_gbp_rate
        )
    )
    session = IncrementalCalculator(_book([200_000.0, 950_000.0, 200_000.0, 200_000.0]), _CONFIG)
    amounts = [limit - 0.01, limit, limit + 0.01, 200_000.0]
    expected = PipelineOrchestrator().run_with_data(_book(amounts), _CONFIG)
    assert not expected.errors
    quote = session.quote_loans({f"L{i}": amount for i, amount in enumerate(amounts)})
    assert quote.mode == "indexed", quote.reason
    assert (quote.repriced_loans, quote.reused_loans) == (3, 1)
    assert quote.affected is not None
    key = "source_exposure_reference"
    fields = [key, "qualifies_as_retail", "ead_final", "risk_weight", "rwa_final"]
    legs = quote.affected.select(fields).sort(key)
    assert legs["qualifies_as_retail"].to_list() == [True, True, False]
    full = expected.results.select(fields).sort(key).collect()
    assert_frame_equal(legs, full.head(3), check_exact=True)
    assert quote.total_rwa == pytest.approx(full["rwa_final"].sum(), abs=1e-8)
    single = session.quote_loans({"L0": 950_000.0})
    assert single.mode == "indexed" and single.delta_rwa == 800_000.0
    assert session.quote_loans({"L0": 200_000.0}).mode == "reused"
    with pytest.raises(ValueError, match="unknown"):
        session.quote_loans({"absent": 10.0})


def test_retail_index_declines_other_terms_and_offsetting_ledger_changes() -> None:
    raw = _book([200_000.0, 200_000.0])
    base = PipelineOrchestrator().run_with_data(raw, _CONFIG)
    index = prepare_retail(raw, _CONFIG, base)
    assert index is not None
    for balance in (0.0, -1.0, float("nan"), float("inf")):
        assert index.price({"L0": balance}) is None
    for changed in (
        raw.loans.with_columns(interest=pl.lit(2.0)),
        raw.loans.with_columns(is_payroll_loan=pl.lit(True)),
        raw.loans.with_columns(counterparty_reference=pl.lit("C0")),
        raw.loans.with_columns(netting_agreement_reference=pl.lit("netted")),
    ):
        assert (
            prepare_retail(replace(raw, loans=seal_raw_table(changed, "loans")), _CONFIG, base)
            is None
        )
    assert prepare_retail(raw, replace(_CONFIG, enforce_retail_granularity=True), base) is None
    # Total still agrees, but each leg is wrong.
    changed = base.results.with_columns(
        (pl.col("rwa_final") + pl.Series([10.0, -10.0])).alias("rwa_final")
    )
    inconsistent = replace(base, results=seal(changed, AGGREGATOR_EXIT_EDGE))
    assert prepare_retail(raw, _CONFIG, inconsistent) is None
