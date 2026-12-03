"""Independent OF 07.00 checks for rated, unrated and defaulted exposures.

PRA2026/1 Annex D (PS1/26), Arts. 112, 120, 121 and 127; Arts. 120(4) and 121(2)/(5)
as amended by PRA2026/24 (effective 1 January 2027). Annex II §§3.2.3–3.2.5
and Banking Taxonomy v4.1.1 identify the class sheets and risk-weight rows.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cache

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.fixtures.raw_bundle import make_raw_bundle

_ORIGIN = date(2027, 3, 1)
_REPORT = date(2027, 3, 31)
_TABLE = "OF07.00.01.01"
_LEI = "5493001KJTIIGC8Y1R12"
# From the published taxonomy's z axis, not the production sheet map.
_INSTITUTIONS, _DEFAULTED = "0007", "0011"
# Annex II §3.2.5 risk-weight row labels independently transcribed.
_WEIGHT_ROW = {20: "0180", 30: "0182", 40: "0191", 50: "0200", 75: "0220", 100: "0230", 150: "0240"}


@dataclass(frozen=True)
class _Case:
    id: str
    percent: int
    nominal: int
    maturity: date
    cqs: int | None = None
    grade: str | None = None
    goods: bool = False
    contingent: bool = False
    defaulted: bool = False
    scra: int = 0
    due_diligence_rw: float | None = None

    @property
    def ead(self) -> Decimal:
        # The contingent rows below are documentary credits. Table A1 row
        # (6)(a) requires 20% of nominal; only loans take the default SCRA here.
        return Decimal(self.nominal - self.scra) * (Decimal("0.20") if self.contingent else 1)

    @property
    def rwea(self) -> Decimal:
        return self.ead * self.percent / 100

    @property
    def sheet(self) -> str:
        return _DEFAULTED if self.defaulted else _INSTITUTIONS


_MAY = date(2027, 5, 1)
_AUGUST = date(2027, 8, 1)
_NOVEMBER = date(2027, 11, 1)
_CASES = (
    _Case("120-1-rated-CQS4-long", 100, 10_000, _AUGUST, cqs=4),
    _Case("120-4-CQS3-due-diligence-control", 50, 15_000, _AUGUST, cqs=3),
    _Case("120-4-CQS3-riskier-due-diligence", 100, 15_000, _AUGUST, cqs=3, due_diligence_rw=1.0),
    _Case("120-2-rated-CQS4-short", 50, 20_000, _MAY, cqs=4),
    _Case(
        "120-2A-rated-goods-five-months", 50, 30_000, _AUGUST, cqs=4, goods=True, contingent=True
    ),
    _Case(
        "121-4-enhanced-A-goods-five-months",
        20,
        40_000,
        _AUGUST,
        grade="A_ENHANCED",
        goods=True,
        contingent=True,
    ),
    _Case(
        "121-5-enhanced-A-no-goods-five-months",
        30,
        40_000,
        _AUGUST,
        grade="A_ENHANCED",
        contingent=True,
    ),
    _Case(
        "121-2-ordinary-A-goods-eight-months",
        40,
        50_000,
        _NOVEMBER,
        grade="A",
        goods=True,
        contingent=True,
    ),
    # PRA Interpretation 2.3 / Interpretation Act 1978 Schedule 1: a month
    # is calendar-based. March to June is 92 days; March to September is
    # 184 days. Neither threshold is correctly represented by 365 fractions.
    _Case("120-2-exact-3-calendar-months", 50, 12_000, date(2027, 6, 1), cqs=4),
    _Case("120-2-over-3-calendar-months", 100, 12_000, date(2027, 6, 2), cqs=4),
    _Case(
        "120-2A-exact-6-calendar-months",
        50,
        20_000,
        date(2027, 9, 1),
        cqs=4,
        goods=True,
        contingent=True,
    ),
    _Case(
        "120-2A-over-6-calendar-months",
        100,
        20_000,
        date(2027, 9, 2),
        cqs=4,
        goods=True,
        contingent=True,
    ),
    _Case("121-3-exact-3-calendar-months", 50, 14_000, date(2027, 6, 1), grade="B"),
    _Case("121-3-over-3-calendar-months", 75, 14_000, date(2027, 6, 2), grade="B"),
    _Case(
        "121-4-exact-6-calendar-months",
        20,
        20_000,
        date(2027, 9, 1),
        grade="A_ENHANCED",
        goods=True,
        contingent=True,
    ),
    _Case(
        "121-4-over-6-calendar-months",
        30,
        20_000,
        date(2027, 9, 2),
        grade="A_ENHANCED",
        goods=True,
        contingent=True,
    ),
    _Case("121-2-grade-B-long", 75, 12_500, _AUGUST, grade="B"),
    _Case("121-3-grade-B-short", 50, 12_500, _MAY, grade="B"),
    _Case("121-2-grade-C-long", 150, 25_000, _AUGUST, grade="C"),
    _Case("121-3-grade-C-short", 150, 25_000, _MAY, grade="C"),
    _Case("127-1a-default-below-20pct", 150, 1_000, _AUGUST, cqs=4, defaulted=True, scra=199),
    _Case("127-1b-default-at-20pct", 100, 1_000, _AUGUST, cqs=4, defaulted=True, scra=200),
)


def _inputs(case: _Case) -> tuple[dict, dict]:
    """Build raw facts; A_ENHANCED is the input attestation, not a derived ratio."""
    counterparty = {
        "counterparty_reference": f"CP-{case.id}",
        "entity_type": "institution",
        "country_code": "GB",
        "local_currency": "GBP",
        "default_status": case.defaulted,
        "scra_grade": case.grade,
    }
    exposure = {
        "counterparty_reference": f"CP-{case.id}",
        "value_date": _ORIGIN,
        "maturity_date": case.maturity,
        "currency": "GBP",
        "is_defaulted": case.defaulted,
        "due_diligence_performed": True,
        "due_diligence_override_rw": case.due_diligence_rw,
    }
    if case.contingent:
        exposure.update(
            {
                "contingent_reference": case.id,
                "product_type": "documentary_credit",
                "obs_product": "DOCUMENTARY_CREDIT",
                "nominal_amount": float(case.nominal),
                "is_short_term_trade_lc": case.goods,
            }
        )
    else:
        exposure.update(
            {
                "loan_reference": case.id,
                "drawn_amount": float(case.nominal),
                "product_type": "term_loan",
                "seniority": "senior",
            }
        )
    return counterparty, exposure


@cache
def _result() -> tuple[pl.DataFrame, pl.DataFrame]:
    cps, loans, contingents, ratings, provisions = [], [], [], [], []
    for case in _CASES:
        cp, exposure = _inputs(case)
        cps.append(cp)
        (contingents if case.contingent else loans).append(exposure)
        if case.cqs is not None:
            ratings.append(
                {
                    "rating_reference": f"RT-{case.id}",
                    "counterparty_reference": cp["counterparty_reference"],
                    "rating_date": _ORIGIN,
                    "rating_type": "external",
                    "rating_agency": "NOMINATED_ECAI",
                    "cqs": case.cqs,
                }
            )
        if case.scra:
            provisions.append(
                {
                    "provision_reference": f"PV-{case.id}",
                    "beneficiary_type": "loan",
                    "beneficiary_reference": case.id,
                    "provision_type": "scra",
                    "ifrs9_stage": 3,
                    "currency": "GBP",
                    "as_of_date": _ORIGIN,
                    "amount": float(case.scra),
                }
            )

    bundle = make_raw_bundle(
        counterparties=pl.DataFrame(cps),
        loans=pl.DataFrame(loans),
        contingents=pl.DataFrame(contingents),
        ratings=pl.DataFrame(ratings),
        provisions=pl.DataFrame(provisions),
    )
    config = CalculationConfig.basel_3_1(
        reporting_date=_REPORT, permission_mode=PermissionMode.STANDARDISED
    )
    result = PipelineOrchestrator().run_with_data(bundle, config)
    assert not result.errors, result.errors
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    canonical = build_canonical_return(corep, ReturnHeader(_LEI, _REPORT, "PRA001"))
    return result.results.collect(), canonical.canonical.facts


def _fact(facts: pl.DataFrame, sheet: str, row: str, column: str) -> float:
    found = facts.filter(
        (pl.col("table") == _TABLE)
        & (pl.col("sheet") == sheet)
        & (pl.col("row") == row)
        & (pl.col("column") == column)
    )
    address = f"{_TABLE}/z{sheet}/r{row}/c{column}"
    assert found.height == 1, f"{address}: expected one fact; found {found.height}"
    value = found["value"].item()
    assert value is not None, f"{address}: expected numeric fact"
    return value


@pytest.mark.parametrize("case", _CASES, ids=lambda case: case.id)
def test_independent_rules_reach_the_standardised_ledger(case: _Case) -> None:
    """Check individual pricing, so an aggregate cannot hide a weight swap."""
    ledger, _ = _result()
    leg = ledger.filter(pl.col("source_exposure_reference") == case.id)
    assert leg.height == 1
    assert leg["reporting_approach"].item() == "standardised"
    assert leg["ead_final"].item() == pytest.approx(float(case.ead), rel=0, abs=1e-8)
    assert leg["risk_weight"].item() == pytest.approx(case.percent / 100, rel=0, abs=1e-12)
    assert leg["rwa_pre_floor"].item() == pytest.approx(float(case.rwea), rel=0, abs=1e-8)


@pytest.mark.parametrize(
    ("sheet", "row"),
    [
        ("0007", "0010"),
        ("0011", "0010"),
        *sorted({(case.sheet, _WEIGHT_ROW[case.percent]) for case in _CASES}),
    ],
)
def test_independent_amounts_reach_the_published_class_and_weight_rows(
    sheet: str, row: str
) -> None:
    """An institution in default belongs on the default sheet, not both sheets."""
    _, facts = _result()
    cases = [
        case
        for case in _CASES
        if case.sheet == sheet and (row == "0010" or row == _WEIGHT_ROW[case.percent])
    ]
    assert cases
    assert _fact(facts, sheet, row, "0200") == pytest.approx(
        float(sum(case.ead for case in cases)), rel=0, abs=1e-8
    )
    assert _fact(facts, sheet, row, "0220") == pytest.approx(
        float(sum(case.rwea for case in cases)), rel=0, abs=1e-8
    )


def test_calendar_threshold_also_prices_comparable_sa_guarantor_exposure() -> None:
    """Art. 235(1)(a) substitutes a comparable direct exposure to the provider.

    Two CQS5 corporates (£1,000 each, 150% own weight) buy £500 protection
    from the same CQS4 bank. Guarantee and loan expire together, so no
    Art. 237/239 residual-maturity mismatch changes eligible protection.
    OF 07.00 splits the protected £500s onto the institution sheet under
    Art. 120(2) at 50% (exactly three months) and 100% (one day longer).
    """
    dates = {"exact": date(2027, 6, 1), "over": date(2027, 6, 2)}
    counterparties = [
        {
            "counterparty_reference": "provider",
            "entity_type": "institution",
            "country_code": "GB",
            "local_currency": "GBP",
            "annual_revenue": None,
        },
        *[
            {
                "counterparty_reference": f"borrower-{ref}",
                "entity_type": "corporate",
                "country_code": "GB",
                "local_currency": "GBP",
                "annual_revenue": 300_000_000.0,
            }
            for ref in dates
        ],
    ]
    loans = [
        {
            "loan_reference": ref,
            "counterparty_reference": f"borrower-{ref}",
            "value_date": _ORIGIN,
            "maturity_date": maturity,
            "drawn_amount": 1000.0,
            "currency": "GBP",
            "product_type": "term_loan",
            "seniority": "senior",
            "due_diligence_performed": True,
        }
        for ref, maturity in dates.items()
    ]
    guarantees = [
        {
            "guarantee_reference": f"guarantee-{ref}",
            "guarantor": "provider",
            "currency": "GBP",
            "maturity_date": maturity,
            "amount_covered": 500.0,
            "beneficiary_type": "loan",
            "beneficiary_reference": ref,
            "protection_type": "guarantee",
            "includes_restructuring": True,
            "guarantor_seniority": "senior",
            "is_unilaterally_cancellable": False,
            "is_unilaterally_changeable": False,
        }
        for ref, maturity in dates.items()
    ]
    ratings = [
        {
            "rating_reference": f"rating-{cp['counterparty_reference']}",
            "counterparty_reference": cp["counterparty_reference"],
            "rating_date": _ORIGIN,
            "rating_type": "external",
            "rating_agency": "NOMINATED_ECAI",
            "cqs": 4 if cp["counterparty_reference"] == "provider" else 5,
        }
        for cp in counterparties
    ]
    inputs = make_raw_bundle(
        counterparties=pl.DataFrame(counterparties),
        loans=pl.DataFrame(loans),
        guarantees=pl.DataFrame(guarantees),
        ratings=pl.DataFrame(ratings),
    )
    config = CalculationConfig.basel_3_1(
        reporting_date=_REPORT, permission_mode=PermissionMode.STANDARDISED
    )
    result = PipelineOrchestrator().run_with_data(inputs, config)
    assert not result.errors, result.errors
    ledger = result.results.collect()
    assert ledger.height == 4  # Each underlying loan has one covered and one uncovered leg.
    legs = (
        ledger.select("source_exposure_reference", "guarantee_status", "ead_final", "rwa_pre_floor")
        .sort("source_exposure_reference", "guarantee_status")
        .rows()
    )
    assert legs == [
        ("exact", "NO_GUARANTEE", 500.0, 750.0),
        ("exact", "SA_RW_SUBSTITUTION", 500.0, 250.0),
        ("over", "NO_GUARANTEE", 500.0, 750.0),
        ("over", "SA_RW_SUBSTITUTION", 500.0, 500.0),
    ]

    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    facts = build_canonical_return(corep, ReturnHeader(_LEI, _REPORT, "PRA001")).canonical.facts
    assert _fact(facts, "0008", "0070", "0090") == -1000.0
    assert _fact(facts, _INSTITUTIONS, "0070", "0100") == 1000.0
    assert _fact(facts, _INSTITUTIONS, "0200", "0200") == 500.0
    assert _fact(facts, _INSTITUTIONS, "0200", "0220") == 250.0
    assert _fact(facts, _INSTITUTIONS, "0230", "0200") == 500.0
    assert _fact(facts, _INSTITUTIONS, "0230", "0220") == 500.0
