"""PS1/26 Arts. 153(5)(g), (5A), 158(6), (6A): grade, RWEA and EL through OF08."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest
from tests.acceptance.reporting.test_reporting_golden import _b31_config
from tests.fixtures.reporting_portfolio import LN_SL, build_reporting_bundle

from rwa_calc.contracts.edges import RAW_TABLE_EDGES, reseal_with
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator


@pytest.mark.parametrize(
    ("grade", "default_flag", "effective_grade", "rwa", "el", "report_row"),
    [
        ("strong", False, "strong", 52_500_000, 300_000, "0035"),
        ("strong", True, "default", 0, 37_500_000, "0085"),
        ("default", False, "default", 0, 37_500_000, "0085"),
        ("default", True, "default", 0, 37_500_000, "0085"),
    ],
)
def test_supervisory_default_drives_grade_pool_and_report(
    grade: str,
    default_flag: bool,
    effective_grade: str,
    rwa: int,
    el: int,
    report_row: str,
    tmp_path: Path,
) -> None:
    # Art. 153(5)(g): "for defaulted exposures" use the Default column. Art. 158(6)
    # requires the corresponding Table B cell. The £75m exposure has no provisions.
    raw = build_reporting_bundle()
    loans = reseal_with(
        raw.loans,
        {
            "is_defaulted": pl.when(pl.col("loan_reference") == LN_SL)
            .then(default_flag)
            .otherwise(pl.col("is_defaulted"))
        },
        RAW_TABLE_EDGES["loans"],
    )
    assert raw.specialised_lending is not None
    grading = reseal_with(
        raw.specialised_lending,
        {"slotting_category": pl.lit(grade)},
        RAW_TABLE_EDGES["specialised_lending"],
    )
    result = PipelineOrchestrator().run_with_data(
        replace(raw, loans=loans, specialised_lending=grading),
        replace(_b31_config(), audit_cache_dir=tmp_path),
    )
    leg = result.results.filter(pl.col("exposure_reference") == LN_SL).collect().row(0, named=True)
    assert (leg["slotting_category"], leg["is_defaulted"]) == (
        effective_grade,
        effective_grade == "default",
    )
    (audit_file,) = tmp_path.glob("*/classification_audit.parquet")
    audit = (
        pl.read_parquet(audit_file).filter(pl.col("exposure_reference") == LN_SL).row(0, named=True)
    )
    assert (
        audit["slotting_input_grade"],
        audit["slotting_input_is_defaulted"],
        audit["slotting_category"],
        audit["slotting_default_conflict"],
    ) == (grade, default_flag, effective_grade, (grade == "default") != default_flag)
    assert leg["rwa_pre_floor"] == pytest.approx(rwa)
    assert leg["expected_loss"] == leg["el_shortfall"] == pytest.approx(el)
    assert result.el_summary is not None
    # The other performing loans carry £216,150 EL and the book has no provisions.
    assert result.el_summary.defaulted_el_shortfall == (el if effective_grade == "default" else 0)
    assert result.el_summary.non_defaulted_el_shortfall == 216_150 + (
        el if effective_grade == "strong" else 0
    )
    assert any(err.code == "CLS020" for err in result.errors) == (
        (grade == "default") != default_flag
    )
    reported = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    cell = (
        reported.c08_06["project_finance"]
        .filter(pl.col("row_ref") == report_row)
        .row(0, named=True)
    )
    assert cell["0040"] == pytest.approx(75_000_000)
    assert cell["0080"] == pytest.approx(rwa)
    assert cell["0090"] == pytest.approx(el)


@pytest.mark.parametrize("scope", ["firm", "slotting"])
def test_slotting_adjustments_reach_own_funds_return_and_provision_pool(scope: str) -> None:
    # £75m Strong x 70% / 0.4%, uplifted separately under 153(5A) and 158(6A).
    config = _b31_config()
    if scope == "firm":
        pma = replace(
            config.post_model_adjustments,
            pma_rwa_scalar=Decimal("0.10"),
            pma_el_scalar=Decimal("0.10"),
        )
    else:
        pma = replace(
            config.post_model_adjustments,
            slotting_pma_rwa_scalar=Decimal("0.10"),
            slotting_pma_el_scalar=Decimal("0.10"),
        )
    result = PipelineOrchestrator().run_with_data(
        build_reporting_bundle(), replace(config, post_model_adjustments=pma)
    )
    leg = result.results.filter(pl.col("exposure_reference") == LN_SL).collect().row(0, named=True)
    expected_scope = "general" if scope == "firm" else "slotting"
    assert (leg["slotting_rwa_pma_scope"], leg["slotting_el_pma_scope"]) == (
        expected_scope,
        expected_scope,
    )
    assert (
        leg["rwa_pre_adjustments"],
        leg["post_model_adjustment_rwa"],
        leg["rwa_pre_floor"],
    ) == pytest.approx((52_500_000, 5_250_000, 57_750_000))
    assert (
        leg["expected_loss"],
        leg["post_model_adjustment_el"],
        leg["el_after_adjustment"],
        leg["el_shortfall"],
    ) == pytest.approx((300_000, 30_000, 330_000, 330_000))
    reported = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    cell = (
        reported.c08_01["specialised_lending_firb_slotting"]
        .filter(pl.col("row_ref") == "0010")
        .row(0, named=True)
    )
    assert tuple(
        cell[col] for col in ("0251", "0252", "0260", "0280", "0281", "0282")
    ) == pytest.approx((52_500_000, 5_250_000, 57_750_000, 300_000, 30_000, 330_000))


def test_zero_slotting_assessment_overrides_firmwide_scope() -> None:
    cfg = _b31_config()
    pma = replace(
        cfg.post_model_adjustments,
        pma_rwa_scalar=Decimal("0.1"),
        pma_el_scalar=Decimal("0.1"),
        slotting_pma_rwa_scalar=Decimal(0),
        slotting_pma_el_scalar=Decimal(0),
    )
    result = PipelineOrchestrator().run_with_data(
        build_reporting_bundle(), replace(cfg, post_model_adjustments=pma)
    )
    leg = result.results.filter(pl.col("exposure_reference") == LN_SL).collect().row(0, named=True)
    assert (leg["slotting_rwa_pma_scope"], leg["slotting_el_pma_scope"]) == ("slotting", "slotting")
    assert leg["post_model_adjustment_rwa"] == leg["post_model_adjustment_el"] == 0.0
    assert (leg["rwa_pre_floor"], leg["el_shortfall"]) == pytest.approx((52_500_000, 300_000))
    modelled = (
        result.results.filter(pl.col("approach_applied") == "foundation_irb")
        .select(pl.col("post_model_adjustment_rwa").sum())
        .collect()
        .item()
    )
    assert modelled > 0


def test_recognised_half_sale_reconciles_slotting_pma_components() -> None:
    from rwa_calc.contracts.edges import seal

    cfg = _b31_config()
    pma = replace(
        cfg.post_model_adjustments,
        slotting_pma_rwa_scalar=Decimal("0.1"),
        slotting_pma_el_scalar=Decimal("0.2"),
    )
    allocation = pl.LazyFrame(
        {
            "pool_reference": ["POOL-SL"],
            "exposure_reference": [LN_SL],
            "exposure_type": ["loan"],
            "allocation_pct": [0.5],
            "significant_risk_transfer": [True],
            "no_retained_positions": [True],
        }
    )
    raw = replace(
        build_reporting_bundle(),
        securitisation_allocations=seal(allocation, RAW_TABLE_EDGES["securitisation_allocations"]),
    )
    result = PipelineOrchestrator().run_with_data(raw, replace(cfg, post_model_adjustments=pma))
    leg = result.results.filter(pl.col("exposure_reference") == LN_SL).collect().row(0, named=True)
    assert tuple(
        leg[col]
        for col in (
            "rwa_pre_adjustments",
            "post_model_adjustment_rwa",
            "rwa_pre_floor",
            "expected_loss",
            "post_model_adjustment_el",
            "el_after_adjustment",
            "el_shortfall",
        )
    ) == pytest.approx((26_250_000, 2_625_000, 28_875_000, 150_000, 30_000, 180_000, 180_000))
    report = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    cell = (
        report.c08_01["specialised_lending_firb_slotting"]
        .filter(pl.col("row_ref") == "0010")
        .row(0, named=True)
    )
    assert tuple(
        cell[col] for col in ("0251", "0252", "0260", "0280", "0281", "0282")
    ) == pytest.approx((26_250_000, 2_625_000, 28_875_000, 150_000, 30_000, 180_000))
