"""Scenario cells must replay to a fresh, complete PRA001 calculation."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from tests.benchmarks.linked_portfolio import CONFIG, linked_book
from tests.fixtures.irb_test_helpers import create_firb_only_model_permissions
from tests.fixtures.raw_bundle import seal_raw_table
from tests.unit.api.test_incremental import _CONFIG, _book

from rwa_calc.api import IncrementalCalculator
from rwa_calc.api.scenario_reporting import ScenarioReporting
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing import FILING_MODULE, build_canonical_return
from rwa_filer.model import COORDINATE_COLUMNS, ReturnHeader

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawDataBundle

_SCOPE = ("OF02.00", "OF07.00", "OF08.01")
_KEY = list(COORDINATE_COLUMNS)


def _fresh(data: RawDataBundle, config: CalculationConfig) -> pl.DataFrame:
    """Run the ordinary pipeline and map every generated template before selecting cells."""
    result = PipelineOrchestrator().run_with_data(data, config)
    report = COREPGenerator().generate_from_lazyframe(
        result.results,
        framework=config.framework.value,
        output_floor_config=config.output_floor,
        output_floor_summary=result.output_floor_summary,
    )
    header = ReturnHeader("scenario", config.reporting_date, FILING_MODULE)
    facts = build_canonical_return(report, header).canonical.facts
    return facts.filter(pl.col("table").str.head(7).is_in(_SCOPE)).sort(_KEY)


def _assert_replay(before: pl.DataFrame, cells: pl.DataFrame, expected: pl.DataFrame) -> None:
    """Check the old figures on each edit and replay it, including deleted cells."""
    assert cells.height > 0
    assert cells.n_unique(_KEY) == cells.height

    def figures(prefix: str) -> pl.DataFrame:
        return cells.filter(
            pl.col("action") != ("added" if prefix == "previous" else "removed")
        ).select(
            *_KEY,
            pl.col(prefix).alias("value"),
            pl.col(f"{prefix}_text").alias("text_value"),
            pl.col(f"{prefix}_decimals").alias("decimals"),
        )

    old = before.join(cells, on=_KEY, how="semi", nulls_equal=True)
    assert_frame_equal(old.sort(_KEY), figures("previous").sort(_KEY))
    untouched = before.join(cells, on=_KEY, how="anti", nulls_equal=True)
    assert_frame_equal(pl.concat([untouched, figures("current")]).sort(_KEY), expected)


def test_shared_collateral_and_facilities_replay_and_reuse_the_fixed_baseline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = IncrementalCalculator(linked_book(2), CONFIG)
    reports = ScenarioReporting(session)
    assert reports.baseline_unplaced.is_empty()
    expected = _fresh(linked_book(2, 500_000), CONFIG)

    def no_full(*args: object, **kwargs: object) -> None:
        pytest.fail("A linked SA change should not regenerate the entire return")

    monkeypatch.setattr(COREPGenerator, "generate_from_lazyframe", no_full)
    update = reports.update(session.reprice_loans({"A1-0": 500_000.0}))
    assert update.mode == "incremental"
    assert update.refreshed == ("OF02.00", "OF07.00")
    assert update.unplaced.is_empty()
    assert "OF02.00.01.01" in update.cells["table"]
    assert "OF07.00.01.01" in update.cells["table"]
    _assert_replay(reports.baseline, update.cells, expected)
    unchanged = reports.update(session.reprice_loans({}))
    assert unchanged.mode == "reused"
    assert not unchanged.refreshed
    assert unchanged.cells.is_empty()
    assert unchanged.cells.schema == update.cells.schema


@pytest.mark.parametrize(
    ("start", "end", "action"),
    [(200_000.0, 700_000.0, "added"), (700_000.0, 200_000.0, "removed")],
)
def test_reclassification_adds_and_removes_published_cells(
    start: float, end: float, action: str
) -> None:
    session = IncrementalCalculator(_book(start), _CONFIG)
    reports = ScenarioReporting(session)
    update = reports.update(session.reprice_loans({"L1": end}))
    assert update.mode == "incremental"
    assert set(update.cells["action"]) == {action, "changed"}
    _assert_replay(reports.baseline, update.cells, _fresh(_book(end), _CONFIG))


def _mixed(amount: float = 150_000.0, sa_amount: float = 200_000.0) -> RawDataBundle:
    """Only the independent borrower C has an internal rating."""
    data = _book(sa_amount, corporate=True)
    assert data.lending_mappings is not None
    return replace(
        data,
        lending_mappings=seal_raw_table(data.lending_mappings.limit(0), "lending_mappings"),
        loans=seal_raw_table(
            data.loans.with_columns(
                drawn_amount=pl.when(pl.col("loan_reference") == "L4")
                .then(amount)
                .otherwise(pl.col("drawn_amount"))
            ),
            "loans",
        ),
        model_permissions=seal_raw_table(create_firb_only_model_permissions(), "model_permissions"),
        ratings=seal_raw_table(
            pl.DataFrame(
                {
                    "rating_reference": ["R1"],
                    "counterparty_reference": ["C"],
                    "rating_type": ["internal"],
                    "pd": [0.0005],
                    "rating_date": [date(2026, 1, 1)],
                    "model_id": ["TEST_FULL_IRB"],
                }
            ),
            "ratings",
        ),
    )


def test_mixed_book_reuses_sa_sheets_on_irb_change(monkeypatch: pytest.MonkeyPatch) -> None:
    config = CalculationConfig.basel_3_1(
        reporting_date=date(2030, 6, 30), permission_mode=PermissionMode.IRB
    )
    session = IncrementalCalculator(_mixed(), config)
    reports = ScenarioReporting(session)

    def no_sa(*args: object, **kwargs: object) -> None:
        pytest.fail("An isolated IRB change must reuse the baseline's SA sheets")

    monkeypatch.setattr("rwa_calc.api.scenario_reporting.generate_c07_with_total", no_sa)
    update = reports.update(session.reprice_loans({"L4": 600_000.0}))
    assert update.mode == "incremental"
    assert update.refreshed == ("OF02.00", "OF08.01")
    assert "OF08.01.01.01" in update.cells["table"]
    assert reports.baseline.filter(pl.col("table").str.starts_with("OF07.00")).height
    _assert_replay(reports.baseline, update.cells, _fresh(_mixed(600_000.0), config))


def test_change_across_credit_families_rebuilds_the_full_report() -> None:
    config = CalculationConfig.basel_3_1(
        reporting_date=date(2030, 6, 30), permission_mode=PermissionMode.IRB
    )
    session = IncrementalCalculator(_mixed(), config)
    reports = ScenarioReporting(session)
    scenario = session.reprice_loans({"L1": 300_000.0, "L4": 600_000.0})
    assert scenario.mode == "incremental", scenario.reason
    update = reports.update(scenario)
    assert update.mode == "full"
    assert update.refreshed == _SCOPE
    _assert_replay(reports.baseline, update.cells, _fresh(_mixed(600_000.0, 300_000.0), config))


def test_topology_change_refreshes_from_full_reporting() -> None:
    session = IncrementalCalculator(linked_book(1), CONFIG)
    reports = ScenarioReporting(session)
    revised = linked_book(2)
    update = reports.update(session.recalculate(revised))
    assert update.mode == "full"
    assert update.refreshed == _SCOPE
    _assert_replay(reports.baseline, update.cells, _fresh(revised, CONFIG))


def test_different_sessions_and_configurations_are_rejected() -> None:
    session = IncrementalCalculator(_book(), _CONFIG)
    reports = ScenarioReporting(session)
    unchanged = session.reprice_loans({})
    with pytest.raises(ValueError, match="baseline"):
        reports.update(replace(unchanged, baseline_id="another-session"))
    with pytest.raises(ValueError, match="configuration"):
        reports.update(replace(unchanged, config_changed=True))
    crr = CalculationConfig.crr(reporting_date=date(2026, 6, 30))
    with pytest.raises(ValueError, match="Basel 3.1"):
        ScenarioReporting(IncrementalCalculator(_book(), crr))


def test_invalid_inputs_cannot_become_baseline_or_scenario_cells() -> None:
    session = IncrementalCalculator(_book(), _CONFIG)
    reports = ScenarioReporting(session)
    for amount, code in ((-1.0, "DQ010"), (float("nan"), "DQ011")):
        scenario = session.reprice_loans({"L1": amount})
        assert scenario.result.errors
        with pytest.raises(ValueError, match=code):
            reports.update(scenario)
    with pytest.raises(ValueError, match="DQ010"):
        ScenarioReporting(IncrementalCalculator(_book(-1.0), _CONFIG))
