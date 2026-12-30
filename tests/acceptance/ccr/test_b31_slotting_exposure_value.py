"""A slotted derivative takes its exposure value from the counterparty credit risk rules.

PRA2026/24 adds Article 166B to the list in PS1/26 Art. 151(5) from 1 January 2027, so
the text now says of a slotted exposure what the engine already did: a specialised
lending derivative is weighted on its SA-CCR exposure value.

Scenario: the CCR-IRB-1 five-year GBP swap, its counterparty given an object-finance
record graded good and a slotting permission.

References:
- PS1/26 Art. 151(5) as amended by PRA2026/24; Art. 166B; Art. 153(5)
- CRR Art. 274(2): SA-CCR exposure value
"""

from __future__ import annotations

import dataclasses
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.ccr.golden_ccr_irb1 import (
    build_raw_data_bundle_ccr_irb1,
    create_ccr_irb1_model_permission,
)
from tests.fixtures.raw_bundle import seal_raw_table


def test_a_slotted_swap_is_weighted_on_its_sa_ccr_exposure_value() -> None:
    # Arrange
    permission = create_ccr_irb1_model_permission().with_columns(
        pl.lit("specialised_lending").alias("exposure_class"),
        pl.lit("slotting").alias("approach"),
    )
    lending = pl.LazyFrame(
        {
            "counterparty_reference": ["CP_IRB_001"],
            "sl_type": ["object_finance"],
            "slotting_category": ["good"],
            "is_hvcre": [False],
        }
    )
    bundle = dataclasses.replace(
        build_raw_data_bundle_ccr_irb1(),
        model_permissions=seal_raw_table(permission.lazy(), "model_permissions"),
        specialised_lending=seal_raw_table(lending, "specialised_lending"),
    )
    config = CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 30), permission_mode=PermissionMode.IRB
    )

    # Act
    results = PipelineOrchestrator().run_with_data(bundle, config).results.collect()
    row = results.row(by_predicate=pl.col("exposure_reference") == "ccr__NS_IRB_001", named=True)

    # Assert
    assert row["approach_applied"] == "slotting"
    assert row["ead_ccr"] > 0.0
    assert row["ead_final"] == pytest.approx(row["ead_ccr"])
    assert row["rwa_final"] == pytest.approx(row["ead_ccr"] * row["risk_weight"])
