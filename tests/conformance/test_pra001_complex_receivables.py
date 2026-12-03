"""One invoice pool can have non-payment risk and a distinct dilution risk.

Commercial motivation: invoice finance can be combined with separately
defined debtor protection (Lloyds Bank Invoice Finance and HSBC Receivables
Finance Credit Protection). These fixtures represent exposures already
determined to be purchased receivables; a product name does not make them so.

Rule oracle: PRA PS1/26 Art. 153(1), 157, 158(5)/(10), 160(6), 161(1)(e)/(g);
Annex II §3.3.3.1 puts dilution in r0180, not the obligor grades in r0070.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from math import exp, log, sqrt
from statistics import NormalDist

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.fixtures.raw_bundle import make_raw_bundle
from tests.properties.portfolios import ExposureSpec, build_bundle

AS_OF = date(2027, 3, 31)
ONE_YEAR = date(2028, 3, 30)  # 365 days; assume dilution is monitored and resolved in a year.
CORPORATE_FIRB = "0012"
IRB = "OF08.01.01.01"
DEFAULT_EAD = 450_000.0
DILUTION_EAD = 100_000.0
ORDINARY_EAD = 300_000.0
DEFAULT_PD = 0.01
DILUTION_EL_RATE = 0.025


def _rwea(ead: float, pd: float, lgd: float) -> float:
    # Non-SME and non-financial sector; remaining maturity of one gives MA=1.
    normal = NormalDist()
    r = 0.12 + 0.12 * (exp(-50 * pd) - exp(-50)) / (1 - exp(-50))
    tail = normal.cdf((normal.inv_cdf(pd) + sqrt(r) * normal.inv_cdf(0.999)) / sqrt(1 - r))
    b = (0.11852 - 0.05478 * log(pd)) ** 2
    maturity_adjustment = (1 + (1 - 2.5) * b) / (1 - 1.5 * b)
    return 12.5 * ead * lgd * (tail - pd) * maturity_adjustment


@pytest.fixture(scope="module")
def result() -> tuple[pl.DataFrame, pl.DataFrame]:
    """Run separately attested credit/default and dilution legs alongside a loan."""
    exposures = (
        ExposureSpec(drawn=DEFAULT_EAD, purchased_receivables_subtype="senior"),
        ExposureSpec(drawn=DILUTION_EAD, purchased_receivables_subtype="dilution_risk"),
        ExposureSpec(drawn=ORDINARY_EAD),
    )
    inputs = build_bundle(
        tuple(
            replace(spec, internal_pd=DEFAULT_PD, annual_revenue=200_000_000) for spec in exposures
        )
    )
    assert inputs.model_permissions is not None
    assert inputs.ratings is not None
    raw = make_raw_bundle(
        counterparties=inputs.counterparties,
        loans=inputs.loans.with_columns(
            pl.lit(ONE_YEAR).alias("maturity_date"),
            pl.when(pl.col("loan_reference") == "LN001")
            .then(pl.lit(DILUTION_EL_RATE))
            .otherwise(pl.lit(None, dtype=pl.Float64))
            .alias("el_dilution_estimate"),
        ),
        ratings=inputs.ratings.with_columns(
            pl.when(pl.col("counterparty_reference") == "CP001")
            .then(pl.lit(None, dtype=pl.Float64))
            .otherwise(pl.col("pd"))
            .alias("pd"),
        ),
        model_permissions=inputs.model_permissions.filter(
            (pl.col("approach") == "foundation_irb") & (pl.col("exposure_class") == "corporate")
        ),
    )
    run = PipelineOrchestrator().run_with_data(
        raw, CalculationConfig.basel_3_1(reporting_date=AS_OF, permission_mode=PermissionMode.IRB)
    )
    assert not run.errors, run.errors
    corep = COREPGenerator().generate_from_lazyframe(
        run.results, framework="BASEL_3_1", output_floor_summary=run.output_floor_summary
    )
    facts = build_canonical_return(corep, ReturnHeader("5493001KJTIIGC8Y1R12", AS_OF, "PRA001"))
    return run.results.collect(), facts.canonical.facts


def _fact(facts: pl.DataFrame, row: str, column: str) -> float | None:
    match = facts.filter(
        (pl.col("table") == IRB)
        & (pl.col("sheet") == CORPORATE_FIRB)
        & (pl.col("row") == row)
        & (pl.col("column") == column)
    )
    assert match.height <= 1, (row, column, match.height)
    return match["value"].item() if match.height else None


@pytest.mark.parametrize(
    ("reference", "ead", "pd", "lgd"),
    [
        ("LN000", DEFAULT_EAD, DEFAULT_PD, 0.40),
        ("LN001", DILUTION_EAD, DILUTION_EL_RATE, 1.00),
        ("LN002", ORDINARY_EAD, DEFAULT_PD, 0.40),
    ],
    ids=("purchased-default", "purchased-dilution", "ordinary-control"),
)
def test_nonpayment_and_dilution_have_independent_parameters(
    result: tuple[pl.DataFrame, pl.DataFrame], reference: str, ead: float, pd: float, lgd: float
) -> None:
    """Art. 160(6) derives dilution PD from its own EL estimate, not borrower PD."""
    ledger, _ = result
    matches = ledger.filter(pl.col("source_exposure_reference") == reference)
    assert matches.height == 1
    row = matches.row(0, named=True)
    assert row["reporting_approach_origin"] == "foundation_irb"
    assert row["ead_final"] == ead
    assert row["pd_floored"] == pd
    assert row["lgd"] == lgd
    assert row["expected_loss"] == pytest.approx(pd * lgd * ead, rel=0, abs=1e-8)
    assert row["rwa_pre_floor"] == pytest.approx(_rwea(ead, pd, lgd), rel=0, abs=0.0002)


class _KnownDilutionGradeMisplacement(AssertionError):
    """The reproduced omission and inclusion, not an arbitrary failure."""


@pytest.mark.xfail(
    strict=True,
    raises=_KnownDilutionGradeMisplacement,
    reason="OWNER: P2.116 | OF 08.01 dilution EAD absent at r0180, included in r0070",
)
def test_pra001_separates_dilution_from_grades_and_purchased_credit(
    result: tuple[pl.DataFrame, pl.DataFrame],
) -> None:
    """Annex II §3.3.3.1: grade pool and dilution are distinct, r0175 is a memo."""
    _, facts = result
    assert _fact(facts, "0175", "0110") == DEFAULT_EAD
    assert _fact(facts, "0010", "0110") == DEFAULT_EAD + DILUTION_EAD + ORDINARY_EAD
    dilution = _fact(facts, "0180", "0110")
    grades = _fact(facts, "0070", "0110")
    if dilution is None and grades == DEFAULT_EAD + DILUTION_EAD + ORDINARY_EAD:
        raise _KnownDilutionGradeMisplacement(
            "GBP 100,000 omitted from r0180 and included in r0070"
        )
    assert dilution == DILUTION_EAD
    assert grades == DEFAULT_EAD + ORDINARY_EAD
    assert _fact(facts, "0180", "0260") == pytest.approx(
        _rwea(DILUTION_EAD, DILUTION_EL_RATE, 1.00), rel=0, abs=0.0002
    )
