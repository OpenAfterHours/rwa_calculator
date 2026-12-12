"""Scenario reuse must agree with a fresh run through exposure and reporting outputs."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from tests.fixtures.irb_test_helpers import create_firb_only_model_permissions
from tests.fixtures.raw_bundle import make_raw_bundle, seal_raw_table

from rwa_calc.api import IncrementalCalculator
from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator

_CONFIG = CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30))


def _book(amount: float = 200_000.0, *, corporate: bool = False) -> RawDataBundle:
    """A and B borrow through a common parent. C borrows independently."""
    return make_raw_bundle(
        loans=pl.DataFrame(
            {
                "loan_reference": ["L1", "L2", "L3", "L4"],
                "counterparty_reference": ["A", "A", "B", "C"],
                "product_type": ["TERM" if corporate else "PERSONAL"] * 4,
                "book_code": ["COMMERCIAL" if corporate else "RETAIL"] * 4,
                "value_date": [date(2025, 1, 1)] * 4,
                "maturity_date": [date(2030, 1, 1)] * 4,
                "currency": ["GBP"] * 4,
                "drawn_amount": [amount, 100_000.0, 400_000.0, 150_000.0],
                "interest": [0.0] * 4,
                "seniority": ["senior"] * 4,
                "risk_type": ["FR"] * 4,
                "due_diligence_performed": [True] * 4,
            }
        ),
        counterparties=pl.DataFrame(
            {
                "counterparty_reference": ["P", "A", "B", "C"],
                "counterparty_name": ["P", "A", "B", "C"],
                "entity_type": ["corporate" if corporate else "individual"] * 4,
                "country_code": ["GB"] * 4,
                "annual_revenue": [5_000_000.0 if corporate else None] * 4,
                "is_managed_as_retail": [not corporate] * 4,
                "borrower_income_currency": ["GBP"] * 4,
            }
        ),
        lending_mappings=pl.DataFrame(
            {
                "parent_counterparty_reference": ["P", "P"],
                "child_counterparty_reference": ["A", "B"],
            }
        ),
    )


def _assert_parity(actual: AggregatedResultBundle, expected: AggregatedResultBundle) -> None:
    assert actual.errors == expected.errors
    assert actual.output_floor_summary == expected.output_floor_summary
    assert actual.el_summary == expected.el_summary
    assert_frame_equal(
        actual.results.sort("exposure_reference").collect(),
        expected.results.sort("exposure_reference").collect(),
    )
    for name in ("summary_by_class", "summary_by_approach", "summary_by_class_method"):
        if getattr(expected, name) is None:
            assert getattr(actual, name) is None
            continue
        assert_frame_equal(
            getattr(actual, name).collect(),
            getattr(expected, name).collect(),
            check_row_order=False,
        )


def test_connected_retail_loans_reclassify_and_agree_through_reporting_cells() -> None:
    session = IncrementalCalculator(_book(), _CONFIG)
    assert not session.baseline.errors
    update = session.reprice_loans({"L1": 700_000.0})
    assert update.mode == "incremental", update.reason
    assert (update.repriced_loans, update.reused_loans) == (3, 1)
    expected = PipelineOrchestrator().run_with_data(_book(700_000.0), _CONFIG)
    _assert_parity(update.result, expected)

    # The sibling's treatment changes even though its balance did not.
    def sibling_rwa(result: AggregatedResultBundle) -> float:
        return (
            result.results.filter(pl.col("exposure_reference") == "L3")
            .select("rwa_final")
            .collect()
            .item()
        )

    assert sibling_rwa(session.baseline) != sibling_rwa(update.result)
    reports = [
        COREPGenerator().generate_from_lazyframe(
            bundle.results,
            framework=_CONFIG.framework.value,
            output_floor_summary=bundle.output_floor_summary,
            output_floor_config=_CONFIG.output_floor,
        )
        for bundle in (update.result, expected)
    ]
    actual, fresh = reports
    assert actual.c07_00.keys() == fresh.c07_00.keys()
    assert actual.c07_00
    for sheet, frame in fresh.c07_00.items():
        assert_frame_equal(actual.c07_00[sheet], frame)
    assert actual.c_02_00 is not None and fresh.c_02_00 is not None
    assert_frame_equal(actual.c_02_00, fresh.c_02_00)


def test_snapshot_diff_reprices_corporate_group_and_isolates_scenarios() -> None:
    config = CalculationConfig.crr(reporting_date=date(2026, 6, 30))

    def interleaved(amount: float) -> RawDataBundle:
        data = _book(amount, corporate=True)
        loans = data.loans.collect().gather([0, 3, 1, 2])
        return replace(data, loans=seal_raw_table(loans, "loans"))

    session = IncrementalCalculator(interleaved(200_000.0), config)
    revised = interleaved(2_000_000.0)
    update = session.recalculate(revised)
    assert update.mode == "incremental", update.reason
    assert (update.repriced_loans, update.reused_loans) == (3, 1)
    expected = PipelineOrchestrator().run_with_data(revised, config)
    _assert_parity(update.result, expected)
    assert_frame_equal(update.result.results.collect(), expected.results.collect())
    unchanged = session.reprice_loans({"L1": 200_000.0})
    assert unchanged.mode == "reused"
    assert unchanged.reused_loans == 4
    _assert_parity(unchanged.result, session.baseline)


def test_global_change_requires_full_run() -> None:
    session = IncrementalCalculator(_book(), _CONFIG)
    config = replace(_CONFIG, enforce_retail_granularity=True)
    update = session.recalculate(_book(700_000.0), config=config)
    assert update.mode == "full"
    assert update.reused_loans == 0
    _assert_parity(update.result, PipelineOrchestrator().run_with_data(_book(700_000.0), config))


def test_unrecognised_loan_is_rejected() -> None:
    session = IncrementalCalculator(_book(), _CONFIG)
    with pytest.raises(ValueError, match="unknown"):
        session.reprice_loans({"L5": 123.0})


def test_new_deal_and_repayment_invalidate_the_whole_group() -> None:
    before = _book()
    extra = before.loans.head(1).with_columns(
        loan_reference=pl.lit("L5"), drawn_amount=pl.lit(500_000.0)
    )
    after = replace(before, loans=seal_raw_table(pl.concat([before.loans, extra]), "loans"))
    for base, revised, count in ((before, after, 4), (after, before, 3)):
        session = IncrementalCalculator(base, _CONFIG)
        update = session.recalculate(revised)
        assert update.mode == "incremental", update.reason
        assert (update.repriced_loans, update.reused_loans) == (count, 1)
        _assert_parity(update.result, PipelineOrchestrator().run_with_data(revised, _CONFIG))


def test_irb_rebuilds_the_binding_floor_and_expected_loss_on_all_branches() -> None:
    config = CalculationConfig.basel_3_1(
        reporting_date=date(2030, 6, 30), permission_mode=PermissionMode.IRB
    )

    def portfolio(balance: float) -> RawDataBundle:
        corporate = _book(balance, corporate=True)
        return replace(
            corporate,
            model_permissions=seal_raw_table(
                create_firb_only_model_permissions(), "model_permissions"
            ),
            ratings=seal_raw_table(
                pl.DataFrame(
                    {
                        "rating_reference": ["R1", "R2", "R3"],
                        "counterparty_reference": ["A", "B", "C"],
                        "rating_type": ["internal"] * 3,
                        "pd": [0.0005] * 3,
                        "rating_date": [date(2026, 1, 1)] * 3,
                        "model_id": ["TEST_FULL_IRB"] * 3,
                    }
                ),
                "ratings",
            ),
        )

    session = IncrementalCalculator(portfolio(200_000.0), config)
    update = session.reprice_loans({"L1": 1_000_000.0})
    assert update.mode == "incremental", update.reason
    floor = update.result.output_floor_summary
    assert floor is not None and floor.portfolio_floor_binding
    assert floor != session.baseline.output_floor_summary
    assert update.result.el_summary is not None
    _assert_parity(
        update.result, PipelineOrchestrator().run_with_data(portfolio(1_000_000.0), config)
    )


def test_changed_topology_and_shared_protection_force_a_fresh_calculation() -> None:
    session = IncrementalCalculator(_book(), _CONFIG)
    changed = replace(_book(), lending_mappings=make_raw_bundle().lending_mappings)
    update = session.recalculate(changed)
    assert update.mode == "full" and "Reference" in update.reason
    _assert_parity(update.result, PipelineOrchestrator().run_with_data(changed, _CONFIG))
    protected = replace(
        _book(),
        collateral=seal_raw_table(
            pl.DataFrame(
                {
                    "collateral_reference": ["C1"],
                    "collateral_type": ["cash"],
                    "beneficiary_type": ["counterparty"],
                    "beneficiary_reference": ["A"],
                    "market_value": [150_000.0],
                    "currency": ["GBP"],
                }
            ),
            "collateral",
        ),
    )
    update = session.recalculate(protected)
    assert update.mode == "full" and "collateral" in update.reason
    _assert_parity(update.result, PipelineOrchestrator().run_with_data(protected, _CONFIG))


def test_scenario_diagnostics_are_computed_on_the_complete_book() -> None:
    session = IncrementalCalculator(_book(), _CONFIG)
    update = session.reprice_loans({"L1": float("nan")})
    assert update.mode == "full"
    assert "DQ011" in {error.code for error in update.result.errors}
    _assert_parity(
        update.result, PipelineOrchestrator().run_with_data(_book(float("nan")), _CONFIG)
    )
