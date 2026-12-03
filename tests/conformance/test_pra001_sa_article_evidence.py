"""Independent, input-to-filed-fact evidence for PRA PS1/26 Art. 111 and Art. 122.

Expected factors are transcribed from Table A1, not imported from the
rulepack. Expected money is worked from the inputs, not the output ledger.
See docs/development/pra001-article-evidence.md for scope and exclusions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cache

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.fixtures.raw_bundle import make_raw_bundle
from tests.properties.portfolios import ExposureSpec, build_bundle

REPORTING_DATE = date(2027, 3, 31)
HEADER = ReturnHeader("5493001KJTIIGC8Y1R12", REPORTING_DATE, "PRA001")
NOMINAL = 2_500
SHEET = "0008"  # OF 07.00 corporates in the BoE taxonomy v4.1.1.
TABLE = "OF07.00.01.01"
ON_BALANCE = "0070"
OFF_BALANCE = "0080"


@dataclass(frozen=True)
class Case:
    """One Table A1 scenario with input facts and a separately authored outcome."""

    id: str
    percent: int
    bucket_column: str
    product: str | None = None
    risk: str | None = None
    commitment: bool = False
    underlying: str | None = None
    scra: int = 0
    cash_collateral: int = 0


CASES = (
    Case("111-1b-A1-1c-acceptance", 100, "0190", product="ACCEPTANCE"),
    Case(
        "111-1b-A1-2a-recourse-factoring",
        100,
        "0190",
        product="FACTORING_FACILITY",
        commitment=True,
    ),
    Case("111-1b-A1-3-other-issued-item", 50, "0180", risk="MR_ISSUED"),
    Case("111-1b-A1-4a-note-issuance-facility", 50, "0180", risk="MR", commitment=True),
    Case("111-1b-A1-5-other-commitment", 40, "0171", risk="OC", commitment=True),
    Case("111-1b-A1-6b-performance-bond", 20, "0170", product="PERFORMANCE_BOND"),
    Case("111-1b-A1-6d-shipping-guarantee", 20, "0170", product="SHIPPING_GUARANTEE"),
    Case("111-1b-A1-7-cancellable-commitment", 10, "0160", risk="LR", commitment=True),
    Case("111-1b-adjust-before-conversion", 20, "0170", product="PERFORMANCE_BOND", scra=125),
    Case("111-3-223-cash-fccm", 20, "0170", product="PERFORMANCE_BOND", cash_collateral=500),
    Case(
        "111-3-223-cash-fccm-and-scra",
        20,
        "0170",
        product="PERFORMANCE_BOND",
        scra=125,
        cash_collateral=500,
    ),
    Case(
        "111-3-223-oversecured-cash-fccm",
        20,
        "0170",
        product="PERFORMANCE_BOND",
        cash_collateral=3_000,
    ),
    Case("111-1c-underlying-is-lower", 20, "0170", risk="OC", commitment=True, underlying="MLR"),
    Case("111-1c-commitment-is-lower", 40, "0171", risk="OC", commitment=True, underlying="FR"),
)


@cache
def _run(case: Case | None, cqs: int | None = 3) -> tuple[pl.DataFrame, pl.DataFrame]:
    # The drawn control is non-zero even on the OBS cases. A side swap or
    # incorrectly applying the CCF to the whole obligor will therefore fail.
    inputs = build_bundle(
        (
            ExposureSpec(
                drawn=1000,
                external_cqs=cqs,
                interest=20,
                provision_amount=120,
                annual_revenue=200_000_000,
                off_bs_nominal=NOMINAL if case else 0,
                financial_collateral_value=case.cash_collateral if case else 0,
            ),
        )
    )
    loans = inputs.loans.with_columns(pl.lit(True).alias("due_diligence_performed"))
    contingents = inputs.contingents
    provisions = inputs.provisions
    collateral = inputs.collateral
    if collateral is not None:
        collateral = collateral.with_columns(
            pl.lit("contingent").alias("beneficiary_type"),
            pl.lit("CT000").alias("beneficiary_reference"),
        )
    if case is not None:
        assert contingents is not None
        contingents = contingents.with_columns(
            pl.lit(case.risk, dtype=pl.String).alias("risk_type"),
            pl.lit(case.product, dtype=pl.String).alias("obs_product"),
            pl.lit(case.commitment).alias("is_obs_commitment"),
            pl.lit(case.underlying, dtype=pl.String).alias("underlying_risk_type"),
            pl.lit(True).alias("due_diligence_performed"),
        )
        if case.scra:
            assert provisions is not None
            provisions = pl.concat(
                [
                    provisions,
                    provisions.with_columns(
                        pl.lit("PV-OBS").alias("provision_reference"),
                        pl.lit("contingent").alias("beneficiary_type"),
                        pl.lit("CT000").alias("beneficiary_reference"),
                        pl.lit(float(case.scra)).alias("amount"),
                    ),
                ]
            )
    run = PipelineOrchestrator().run_with_data(
        make_raw_bundle(
            counterparties=inputs.counterparties,
            loans=loans,
            contingents=contingents,
            ratings=inputs.ratings,
            provisions=provisions,
            collateral=collateral,
        ),
        CalculationConfig.basel_3_1(reporting_date=REPORTING_DATE),
    )
    assert not run.errors, run.errors
    corep = COREPGenerator().generate_from_lazyframe(
        run.results, framework="BASEL_3_1", output_floor_summary=run.output_floor_summary
    )
    facts = build_canonical_return(corep, HEADER).canonical.facts
    return run.results.collect(), facts


def _exposure(ledger: pl.DataFrame, reference: str) -> dict:
    match = ledger.filter(pl.col("source_exposure_reference") == reference)
    assert match.height == 1, f"Expected exactly one ledger leg for {reference}, got {match.height}"
    row = match.row(0, named=True)
    assert row["reporting_approach"] == "standardised"
    return row


def _fact(facts: pl.DataFrame, row: str, column: str) -> float:
    match = facts.filter(
        (pl.col("table") == TABLE)
        & (pl.col("sheet") == SHEET)
        & (pl.col("row") == row)
        & (pl.col("column") == column)
    )
    assert match.height == 1, f"Expected exactly one {TABLE} z{SHEET} r{row} c{column}"
    value = match["value"].item()
    assert value is not None, f"{TABLE} z{SHEET} r{row} c{column} has no numeric fact"
    return value


def test_on_balance_accounting_value_less_specific_adjustment() -> None:
    """111(1)(a): 1,000 drawn + 20 interest - 120 SCRA = 900 exposure value."""
    ledger, facts = _run(None)
    assert _exposure(ledger, "LN000")["ead_final"] == 900
    assert _fact(facts, ON_BALANCE, "0010") == 1020
    assert _fact(facts, ON_BALANCE, "0200") == 900


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_off_balance_conversion_from_input_to_pra001(case: Case) -> None:
    """111(1)(b)/(c): adjust nominal first, then use the applicable factor."""
    adjusted = max(0, NOMINAL - case.scra - case.cash_collateral)
    factor = Decimal(case.percent) / 100
    expected = adjusted * factor
    ledger, facts = _run(case)

    exposure = _exposure(ledger, "CT000")
    assert exposure["ccf"] == pytest.approx(float(factor), rel=0, abs=1e-12)
    assert exposure["ead_final"] == pytest.approx(float(expected), rel=0, abs=1e-8)
    assert _fact(facts, ON_BALANCE, "0200") == 900
    assert _fact(facts, OFF_BALANCE, "0010") == NOMINAL
    assert _fact(facts, OFF_BALANCE, "0150") == adjusted
    assert _fact(facts, OFF_BALANCE, case.bucket_column) == adjusted
    assert _fact(facts, OFF_BALANCE, "0200") == pytest.approx(float(expected), rel=0, abs=1e-8)

    # A second non-zero bucket for this only OBS leg would be double-reporting.
    buckets = facts.filter(
        (pl.col("table") == TABLE)
        & (pl.col("sheet") == SHEET)
        & (pl.col("row") == OFF_BALANCE)
        & pl.col("column").is_in(("0160", "0170", "0171", "0180", "0190"))
        & (pl.col("value") != 0)
    )
    assert buckets["column"].to_list() == ([case.bucket_column] if adjusted else [])


def test_off_balance_ccf_bucket_is_net_of_specific_adjustment() -> None:
    """Art. 111(1)(b)(i) / Annex II §3.2.5: 2,500 - 125 = 2,375 before the CCF."""
    (case,) = (case for case in CASES if case.scra and not case.cash_collateral)
    _, facts = _run(case)
    # c0150 and the CCF bucket must carry the same pre-conversion basis when
    # this bond is the only OBS leg and no other mitigants apply.
    assert _fact(facts, OFF_BALANCE, "0150") == NOMINAL - case.scra
    assert _fact(facts, OFF_BALANCE, case.bucket_column) == NOMINAL - case.scra


@pytest.mark.parametrize(
    ("cqs", "percent"),
    [(1, 20), (2, 50), (3, 75), (4, 100), (5, 150), (6, 150), (None, 100)],
    ids=(
        "122-2-CQS1",
        "122-2-CQS2",
        "122-2-CQS3",
        "122-2-CQS4",
        "122-2-CQS5",
        "122-2-CQS6",
        "122-5-unrated-no-permission",
    ),
)
def test_corporate_risk_weight_and_filed_rwea(cqs: int | None, percent: int) -> None:
    """Table 6 for long-term ECAI assessments; paragraph 5 for unrated corporate."""
    ledger, facts = _run(None, cqs)
    row = _exposure(ledger, "LN000")
    assert row["ead_final"] == 900
    expected = Decimal(900) * percent / 100
    assert row["rwa_pre_floor"] == float(expected)
    assert _fact(facts, ON_BALANCE, "0220") == float(expected)
