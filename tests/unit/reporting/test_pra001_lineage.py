"""Lineage checks for the PRA001 measurement grains."""

from dataclasses import dataclass
from types import SimpleNamespace

import polars as pl

from rwa_calc.reporting.lineage import sheet_lineage


@dataclass
class _Source:
    framework: str = "BASEL_3_1"

    def scan_results(self) -> pl.LazyFrame:
        return pl.LazyFrame(
            {
                "risk_type": ["CCR_DERIVATIVE", "CCR_DERIVATIVE", "CCR_SFT"],
                "source_netting_set_id": ["SHARED"] * 3,
                "counterparty_reference": ["A"] * 3,
                "cp_entity_type": ["institution"] * 3,
                "exposure_reference": ["covered", "retained", "sft"],
                "reporting_approach": ["standardised", "foundation_irb", "standardised"],
                "ead_final": [50.0, 30.0, 70.0],
                "rwa_final": [50.0, 19.0, 40.0],
                "rwa_pre_floor": [50.0, 15.0, 40.0],
                "ccr_trade_count": [3, 3, 2],
                "ccr_gross_notional": [500.0, 500.0, 200.0],
                "ccr_cmv": [10.0, 10.0, -8.0],
            }
        )


def test_c34_02_netting_sets_count_once_but_capital_legs_stay_distinct():
    resolver = sheet_lineage(_Source(), "c34_02")
    assert resolver is not None and resolver.sheet == "all"
    for col, expected, count in (
        ("0010", 1, 1),
        ("0020", 5, 2),
        ("0030", 700, 2),
        ("0040", 10, 2),
        ("0050", 8, 2),
        ("0170", 150, 3),
        ("0200", 105, 3),
        ("0210", 90, 2),
        ("0220", 15, 1),
    ):
        cell = resolver.cell("0110", col, limit=1)
        assert cell.cell_value == cell.contribution_total == expected
        assert cell.total_rows == count
        assert cell.rows.height == 1
    assert resolver.cell("0110", "0220").rows["exposure_reference"].item() == "retained"
    assert resolver.cell("0030", "0010") is None
    assert resolver.cell("0030", "0060") is None
    assert sheet_lineage(_Source(), "c34_02", "SHARED") is None


def test_irb_ccr_grade_uses_ccr_legs_and_the_published_total_pd_row():
    frame = (
        _Source()
        .scan_results()
        .with_columns(
            pl.col("reporting_approach").alias("reporting_approach_origin"),
            pl.lit("corporate").alias("reporting_class_origin"),
            pl.lit("corporate").alias("reporting_class"),
            pl.lit(0.01).alias("pd_floored"),
        )
    )
    source = SimpleNamespace(framework="BASEL_3_1", scan_results=lambda: frame)
    resolver = sheet_lineage(source, "of34_07")
    assert resolver is not None
    cell = resolver.cell("0180", "0060")
    assert cell.contribution_total == cell.cell_value == 15.0
    assert cell.rows["exposure_reference"].item() == "retained"
    ratio = resolver.cell("0180", "0070")
    assert ratio.cell_value == 0.5
    assert ratio.query.metric == "ratio" and ratio.contribution_total is None
