"""Art 222(3), (6): a pooled pledge takes each recipient's denomination."""

from datetime import date

import polars as pl
import pytest
from tests.unit.crm.test_simple_method import _make_collateral, _make_exposures

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import CRMCollateralMethod
from rwa_calc.engine.crm.simple_method import compute_fcsm_columns


@pytest.mark.parametrize("level", ["facility", "counterparty"])
@pytest.mark.parametrize("amounts", [(80_000, 120_000), (120_000, 80_000)])
@pytest.mark.parametrize("currencies", [("GBP", "EUR"), ("EUR", "GBP")])
def test_shared_cash_weight_is_specific_to_each_recipient(level, currencies, amounts):
    config = CalculationConfig.basel_3_1(
        date(2027, 3, 31), crm_collateral_method=CRMCollateralMethod.SIMPLE
    )
    exposures = pl.concat(
        [
            _make_exposures(100_000, currency="GBP", exposure_reference=c).with_columns(
                pl.lit(c).alias("original_currency")
            )
            for c in currencies
        ]
    ).with_columns(
        pl.lit("FAC").alias("parent_facility_reference"),
        pl.lit("CP").alias("counterparty_reference"),
    )
    ref = "FAC" if level == "facility" else "CP"
    collateral = pl.concat(
        [
            _make_collateral(market_value=amount, beneficiary_reference=ref).with_columns(
                pl.lit(level).alias("beneficiary_type"),
                pl.lit(f"GBP-{amount}").alias("collateral_reference"),
            )
            for amount in amounts
        ]
    )
    result = (
        compute_fcsm_columns(exposures, collateral, config).sort("exposure_reference").collect()
    )
    assert result.select(
        "exposure_reference", "fcsm_collateral_value", "fcsm_collateral_rw"
    ).rows() == [
        ("EUR", 100_000.0, 0.2),
        ("GBP", 100_000.0, 0.0),
    ]


def test_missing_currency_cannot_qualify_for_the_cash_exception():
    config = CalculationConfig.basel_3_1(
        date(2027, 3, 31), crm_collateral_method=CRMCollateralMethod.SIMPLE
    )
    rows = compute_fcsm_columns(
        _make_exposures().drop("currency"), _make_collateral(), config
    ).collect()
    assert rows["fcsm_collateral_rw"].item() == pytest.approx(0.20)


def test_facility_pledge_only_secures_members_of_the_named_facility():
    config = CalculationConfig.basel_3_1(
        date(2027, 3, 31), crm_collateral_method=CRMCollateralMethod.SIMPLE
    )
    # The unrelated loan has the same identifier as the pledged facility.
    exposures = pl.concat(
        [
            _make_exposures(100_000, exposure_reference=loan).with_columns(
                pl.lit(parent).alias("parent_facility_reference")
            )
            for loan, parent in [("FAC", "OTHER"), ("CHILD", "FAC")]
        ]
    )
    pledge = _make_collateral(market_value=60_000, beneficiary_reference="FAC").with_columns(
        pl.lit("facility").alias("beneficiary_type")
    )
    rows = compute_fcsm_columns(exposures, pledge, config).sort("exposure_reference").collect()
    assert rows.select("exposure_reference", "fcsm_collateral_value").rows() == [
        ("CHILD", 60_000.0),
        ("FAC", 0.0),
    ]
