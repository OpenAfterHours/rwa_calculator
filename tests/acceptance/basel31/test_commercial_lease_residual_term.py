"""Article 134(7) through the loan feed, SA calculator and OF07.

PRA Annex II separates discounted original/exposure value (c0010/c0200)
from the undiscounted estimate divided by whole remaining years (c0220).
"""

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.contracts.errors import ErrorSeverity
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from tests.fixtures.p1_300.p1_300 import SCENARIOS, build_p1_300_bundle
from tests.fixtures.raw_bundle import make_raw_bundle

REPORTING = date(2027, 3, 31)
CONFIG = CalculationConfig.basel_3_1(
    reporting_date=REPORTING, permission_mode=PermissionMode.STANDARDISED
)


def _calculate(
    carrying: float,
    residual: float | None,
    years: float | None,
    *,
    entity_type: str = "other_residual_lease",
    config: CalculationConfig = CONFIG,
    currency: str = "GBP",
) -> AggregatedResultBundle:
    book = make_raw_bundle(
        counterparties=pl.DataFrame(
            [
                {
                    "counterparty_reference": "LESSOR_RV",
                    "entity_type": entity_type,
                    "country_code": "GB",
                }
            ]
        ),
        loans=pl.DataFrame(
            [
                {
                    "loan_reference": "RV",
                    "counterparty_reference": "LESSOR_RV",
                    "currency": currency,
                    "drawn_amount": carrying,
                    "lease_residual_value": residual,
                    "lease_remaining_term_years": years,
                    "value_date": date(2025, 3, 31),
                    # For fractional and missing terms, this cannot stand in for the
                    # explicit lease term. It remains a separate contractual input.
                    "maturity_date": REPORTING.replace(year=REPORTING.year + 5),
                }
            ]
        ),
        fx_rates=(
            pl.DataFrame({"currency_from": ["EUR"], "currency_to": ["GBP"], "rate": [0.8]})
            if currency == "EUR"
            else None
        ),
    )
    return PipelineOrchestrator().run_with_data(book, config)


@pytest.mark.parametrize(
    ("years", "carrying", "residual", "rwea", "band"),
    [
        (1.0, 480_000.0, 480_000.0, 480_000.0, "0230"),
        (5.0, 4_000_000.0, 4_000_000.0, 800_000.0, "0180"),
        # Same valuation/term, different accounting value: 800,000 / 3,200,000 = 25%.
        (5.0, 3_200_000.0, 4_000_000.0, 800_000.0, "0181"),
        (1.6, 1_600_000.0, 2_000_000.0, 1_000_000.0, "0280"),
        (0.25, 480_000.0, 600_000.0, 600_000.0, "0280"),
        (2.5, 2_000_000.0, 2_000_000.0, 1_000_000.0, "0200"),
        (None, 480_000.0, None, 480_000.0, "0230"),
    ],
)
def test_lease_residual_value_in_of07(
    years: float | None, carrying: float, residual: float | None, rwea: float, band: str
) -> None:
    result = _calculate(carrying, residual, years)
    template = COREPGenerator().generate_from_lazyframe(result.results, framework="BASEL_3_1")
    for row in ("0010", band):
        total = template.c07_00["total"].filter(pl.col("row_ref") == row)
        assert total["0200"].item() == carrying
        assert total["0220"].item() == pytest.approx(rwea)
    original = template.c07_00["total"].filter(pl.col("row_ref") == "0010")["0010"].item()
    assert original == carrying


def test_residual_basis_converts_both_amounts_at_the_same_fx_rate() -> None:
    result = _calculate(4_000_000, 5_000_000, 5, currency="EUR")
    # €4m accounting, €5m undiscounted, at GBP 0.80/EUR.
    rows = result.sa_results.select("ead_final", "rwa_final").collect()
    assert rows["ead_final"].item() == pytest.approx(3_200_000)
    assert rows["rwa_final"].item() == pytest.approx(800_000)


def test_article_134_7_also_uses_the_explicit_basis_under_crr() -> None:
    config = CalculationConfig.crr(
        reporting_date=date(2026, 12, 31), permission_mode=PermissionMode.STANDARDISED
    )
    rows = _calculate(3_200_000, 4_000_000, 5, config=config).sa_results.collect()
    assert rows["ead_final"].item() == 3_200_000
    assert rows["rwa_final"].item() == pytest.approx(800_000)


def test_lease_fields_do_not_price_an_ordinary_loan() -> None:
    result = _calculate(3_200_000, 4_000_000, 5, entity_type="other_tangible")
    assert result.sa_results.select("rwa_final").collect().item() == 3_200_000


@pytest.mark.parametrize(
    ("discounted", "residual", "years"),
    [(3_200_000, None, 5), (3_200_000, 4_000_000, None), (0, 4_000_000, 5)],
)
def test_incomplete_or_inconsistent_residual_inputs_block_filing(
    discounted: float, residual: float | None, years: float | None
) -> None:
    result = _calculate(discounted, residual, years)
    assert any(
        error.field_name == "lease_residual_value" and error.severity == ErrorSeverity.CRITICAL
        for error in result.errors
    )


@pytest.mark.parametrize(
    ("years", "protected_rwea", "total_rwea"), [(2, 480_000, 1_480_000), (5, 0, 800_000)]
)
def test_residual_basis_survives_partial_guarantee_without_grossing_up_protection(
    years: int, protected_rwea: float, total_rwea: float
) -> None:
    book = build_p1_300_bundle(REPORTING)
    ref = SCENARIOS["institution_cqs2"].loan_ref
    expiry = REPORTING.replace(year=REPORTING.year + years)
    loans = book.loans.filter(pl.col("loan_reference") == ref).with_columns(
        pl.lit(3_200_000.0).alias("drawn_amount"),
        pl.lit(4_000_000.0).alias("lease_residual_value"),
        pl.lit(float(years)).alias("lease_remaining_term_years"),
        pl.lit(expiry).alias("maturity_date"),
    )
    guarantees = book.guarantees.filter(pl.col("beneficiary_reference") == ref).with_columns(
        pl.lit(1_600_000.0).alias("amount_covered"),
        pl.lit(0.5).alias("percentage_covered"),
        pl.lit(expiry).alias("maturity_date"),
    )
    data = make_raw_bundle(
        loans=loans, guarantees=guarantees, counterparties=book.counterparties, ratings=book.ratings
    )
    result = PipelineOrchestrator().run_with_data(data, CONFIG)
    rows = result.sa_results.collect()
    protected = rows.filter(pl.col("is_guarantee_beneficial"))
    assert protected["rwa_final"].sum() == pytest.approx(protected_rwea)
    assert rows["ead_final"].sum() == pytest.approx(3_200_000)
    # Two years: half of £4m / 2 is retained, and £1.6m is priced at 30%.
    # Five years: the effective unprotected weight is 25%; 30% would increase
    # capital, so Art. 193(1) declines the substitution and keeps £4m / 5.
    assert rows["rwa_final"].sum() == pytest.approx(total_rwea)
