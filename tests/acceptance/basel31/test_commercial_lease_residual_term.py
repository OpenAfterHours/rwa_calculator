"""Article 134(7) through the loan feed, SA calculator and OF07 generator.

The stipulated residual equals the booked balance. The proposed valuation conventions
in P1.360 therefore give the same answer. All legs are unguaranteed.
"""

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from tests.fixtures.raw_bundle import make_raw_bundle


@pytest.mark.parametrize(
    ("years", "residual_value", "rwea"),
    [
        (1, 480_000.0, 480_000.0),
        pytest.param(
            5,
            4_000_000.0,
            800_000.0,
            marks=pytest.mark.xfail(
                strict=True, raises=AssertionError, reason="P1.360 lease term is lost before SA"
            ),
        ),
    ],
)
def test_lease_residual_value_in_of07(years: int, residual_value: float, rwea: float) -> None:
    reporting = date(2027, 3, 31)
    book = make_raw_bundle(
        counterparties=pl.DataFrame(
            [
                {
                    "counterparty_reference": "LESSOR_RV",
                    "entity_type": "other_residual_lease",
                    "country_code": "GB",
                }
            ]
        ),
        loans=pl.DataFrame(
            [
                {
                    "loan_reference": "RV",
                    "counterparty_reference": "LESSOR_RV",
                    "currency": "GBP",
                    "drawn_amount": residual_value,
                    "value_date": date(2025, 3, 31),
                    "maturity_date": reporting.replace(year=reporting.year + years),
                }
            ]
        ),
    )
    config = CalculationConfig.basel_3_1(
        reporting_date=reporting, permission_mode=PermissionMode.STANDARDISED
    )
    result = PipelineOrchestrator().run_with_data(book, config)
    template = COREPGenerator().generate_from_lazyframe(result.results, framework="BASEL_3_1")
    total = template.c07_00["total"].filter(pl.col("row_ref") == "0010")
    assert total["0200"].item() == residual_value
    assert total["0220"].item() == pytest.approx(rwea)
