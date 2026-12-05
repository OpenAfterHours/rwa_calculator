"""A multicurrency shared revolver with cash draws and an issued standby LC.

Product structure: The Middleby Corporation's ninth amended and restated
credit agreement (4 November 2026), definitions of Available Multicurrency
Revolving Commitment and Multicurrency Revolver Sublimit and §§2.1, 2.8 and
2.10 (including foreign-currency utilisation, LC usage and the shared ceiling):
https://www.sec.gov/Archives/edgar/data/769520/000110465926122729/tm2628847d1_ex10-1.htm

The obligors, amounts, currency mix and risk treatments are synthetic. The
borrowing ceiling is shared, drawings and issued LCs consume it, and unused
borrower sublimits are not separate committed limits. In this example the
second borrower reserves unused capacity to issue non-credit-substitute LCs;
its already-issued standby LC has the same 20% category but is a separate
exposure. Worst-factor-first is the stated allocation assumption for
overlapping capacity, not a PRA prescription or a term of the SEC agreement.

Regulatory evidence: PRA2026/1, SA Part Art. 111(1)(b)/(c) and Table A1 (5)
and (6)(c), Art. 122(2) Table 6; IRB Part Arts. 153(1), 158(5), 161(1)(aa),
162(2) and 166C(1); PRA Annex II §§3.2.5, 3.3.3 and 3.4.1–3.4.2.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.conformance.test_pra001_of08_rules import _corporate_risk_weight
from tests.fixtures.raw_bundle import make_raw_bundle

DATE = date(2027, 3, 31)
START = date(2025, 3, 31)
MATURITY = date(2033, 3, 31)
FX = 0.80
LIMIT = 1_000_000.0
CASH_SUBLIMIT_EUR = 750_000.0
ISSUE_SUBLIMIT = 650_000.0
DRAW_A_EUR = 250_000.0
DRAW_B = 100_000.0
LC_EUR = 187_500.0
CASH_CCF = 0.40
LC_CCF = 0.20
SA_CORPORATE_RW = 0.75
FIRB_LGD = 0.40
PD = {"A": 0.015, "B": 0.020}


@dataclass(frozen=True)
class Leg:
    """Hand-derived reporting-basis amounts and origin for one source leg."""

    reference: str
    borrower: str
    country: str
    kind: str
    drawn: float = 0.0
    nominal: float = 0.0
    factor: float = 0.0

    @property
    def gross(self) -> float:
        """Original exposure before conversion."""
        return self.drawn + self.nominal

    @property
    def ead(self) -> float:
        """Article 111 or 166C, before any CRM, of which this case has none."""
        return self.drawn + self.nominal * self.factor

    def rwa(self, irb: bool) -> float:
        """Own RWEA for the non-SME corporate, not the entity-level floor."""
        weight = _corporate_risk_weight(PD[self.borrower], FIRB_LGD) if irb else SA_CORPORATE_RW
        return self.ead * weight

    @property
    def expected_loss(self) -> float:
        """Article 158(5) for the matched F-IRB case."""
        return self.ead * PD[self.borrower] * FIRB_LGD


def _expected(inside_limit: bool) -> tuple[Leg, ...]:
    draw_a = DRAW_A_EUR * FX
    lc = LC_EUR * FX
    lc_utilisation = lc if inside_limit else 0.0
    availability = LIMIT - draw_a - DRAW_B - lc_utilisation
    cash = min(CASH_SUBLIMIT_EUR * FX - draw_a, availability)
    issue = min(ISSUE_SUBLIMIT - DRAW_B - lc_utilisation, availability - cash)
    return (
        Leg("LOAN-A", "A", "GB", "loan", drawn=draw_a),
        Leg("LOAN-B", "B", "FR", "loan", drawn=DRAW_B),
        Leg("LC-B", "B", "FR", "contingent", nominal=lc, factor=LC_CCF),
        Leg("ROOT_UNDRAWN_CASH-A", "A", "GB", "facility_undrawn", nominal=cash, factor=CASH_CCF),
        Leg("ROOT_UNDRAWN_ISSUE-B", "B", "FR", "facility_undrawn", nominal=issue, factor=LC_CCF),
    )


def _run(*, irb: bool, inside_limit: bool) -> tuple[pl.DataFrame, pl.DataFrame]:
    common = {"value_date": START, "maturity_date": MATURITY, "due_diligence_performed": True}
    cps = [
        {
            "counterparty_reference": cp,
            "entity_type": "corporate",
            "country_code": country,
            "annual_revenue": 100_000_000.0,
            "default_status": False,
        }
        for cp, country in (("A", "GB"), ("B", "FR"))
    ]
    facilities = [
        {
            "facility_reference": ref,
            "counterparty_reference": cp,
            "currency": ccy,
            "limit": limit,
            "product_type": "revolving_credit_facility",
            "risk_type": "OC",
            "underlying_risk_type": underlying,
            "is_revolving": True,
            "committed": True,
            **common,
        }
        for ref, cp, ccy, limit, underlying in (
            ("ROOT", "A", "GBP", LIMIT, None),
            ("CASH-A", "A", "EUR", CASH_SUBLIMIT_EUR, None),
            ("ISSUE-B", "B", "GBP", ISSUE_SUBLIMIT, "MLR"),
        )
    ]
    loans = [
        {
            "loan_reference": ref,
            "counterparty_reference": cp,
            "currency": ccy,
            "drawn_amount": amount,
            "product_type": "term_loan",
            "seniority": "senior",
            **common,
        }
        for ref, cp, ccy, amount in (
            ("LOAN-A", "A", "EUR", DRAW_A_EUR),
            ("LOAN-B", "B", "GBP", DRAW_B),
        )
    ]
    lc = {
        "contingent_reference": "LC-B",
        "counterparty_reference": "B",
        "currency": "EUR",
        "nominal_amount": LC_EUR,
        "obs_product": "STANDBY_LC_NON_CREDIT_SUBSTITUTE",
        "product_type": "standby_letter_of_credit",
        "bs_type": "OFB",
        "is_obs_commitment": False,
        **common,
    }
    links = [
        ("ROOT", "CASH-A", "facility"),
        ("ROOT", "ISSUE-B", "facility"),
        ("CASH-A", "LOAN-A", "loan"),
        ("ISSUE-B", "LOAN-B", "loan"),
    ]
    if inside_limit:
        links.append(("ISSUE-B", "LC-B", "contingent"))
    ratings = [
        {
            "rating_reference": f"RT-{cp}",
            "counterparty_reference": cp,
            "rating_type": "internal" if irb else "external",
            "internal_rating_grade": f"G-{cp}" if irb else None,
            "rating_agency": None if irb else "SYNTHETIC-ECAI",
            "pd": pd if irb else None,
            "cqs": None if irb else 3,
            "model_id": "F-IRB" if irb else None,
            "rating_date": START,
        }
        for cp, pd in PD.items()
    ]
    permissions = (
        pl.DataFrame(
            {"model_id": ["F-IRB"], "exposure_class": ["corporate"], "approach": ["foundation_irb"]}
        )
        if irb
        else None
    )
    inputs = make_raw_bundle(
        counterparties=pl.DataFrame(cps),
        facilities=pl.DataFrame(facilities),
        loans=pl.DataFrame(loans),
        contingents=pl.DataFrame([lc]),
        facility_mappings=pl.DataFrame(
            [
                {"parent_facility_reference": parent, "child_reference": child, "child_type": kind}
                for parent, child, kind in links
            ]
        ),
        fx_rates=pl.DataFrame({"currency_from": ["EUR"], "currency_to": ["GBP"], "rate": [FX]}),
        ratings=pl.DataFrame(ratings),
        model_permissions=permissions,
    )
    config = CalculationConfig.basel_3_1(
        reporting_date=DATE,
        permission_mode=PermissionMode.IRB if irb else PermissionMode.STANDARDISED,
    )
    result = PipelineOrchestrator().run_with_data(inputs, config)
    assert not result.errors, result.errors
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    header = ReturnHeader("5493001KJTIIGC8Y1R12", DATE, "PRA001")
    return result.results.collect(), build_canonical_return(corep, header).canonical.facts


def _facts(
    facts: pl.DataFrame,
    table: str,
    axis: str,
    member: str,
    row: str,
    expected: dict[str, float],
) -> None:
    for column, value in expected.items():
        cell = (
            facts.filter(
                (pl.col("table") == table)
                & (pl.col(axis) == member)
                & (pl.col("row") == row)
                & (pl.col("column") == column)
            )
            .get_column("value")
            .to_list()
        )
        assert cell == [pytest.approx(value, rel=3e-10, abs=1e-8)], (
            f"{table} {axis}={member} r{row} c{column}"
        )


def _assert_sa(facts: pl.DataFrame, legs: tuple[Leg, ...]) -> None:
    off_bs = [leg for leg in legs if leg.nominal]
    _facts(
        facts,
        "OF07.00.01.01",
        "sheet",
        "0008",
        "0080",
        {
            "0010": sum(leg.nominal for leg in off_bs),
            "0170": sum(leg.nominal for leg in off_bs if leg.factor == LC_CCF),
            "0171": sum(leg.nominal for leg in off_bs if leg.factor == CASH_CCF),
            "0200": sum(leg.ead for leg in off_bs),
        },
    )
    _facts(
        facts,
        "OF07.00.01.01",
        "sheet",
        "0008",
        "0010",
        {"0200": sum(leg.ead for leg in legs), "0220": sum(leg.rwa(irb=False) for leg in legs)},
    )
    for country in ("GB", "FR", "x1"):
        scope = [leg for leg in legs if country in (leg.country, "x1")]
        _facts(
            facts,
            "OF09.01.01.01",
            "open_key",
            country,
            "0070",
            {
                "0010": sum(leg.gross for leg in scope),
                "0075": sum(leg.ead for leg in scope),
                "0090": sum(leg.rwa(irb=False) for leg in scope),
            },
        )


def _assert_firb(facts: pl.DataFrame, legs: tuple[Leg, ...]) -> None:
    # Only the undrawn cash option gives the borrower a right to obtain a loan.
    cash = next(leg for leg in legs if leg.reference == "ROOT_UNDRAWN_CASH-A")
    _facts(facts, "OF08.01.01.01", "sheet", "0012", "0017", {"0020": cash.gross, "0110": cash.ead})
    for row, factor in (("0032", LC_CCF), ("0001", CASH_CCF)):
        scope = [leg for leg in legs if leg.factor == factor]
        _facts(
            facts,
            "OF08.01.01.01",
            "sheet",
            "0012",
            row,
            {"0020": sum(leg.nominal for leg in scope), "0110": sum(leg.ead for leg in scope)},
        )
    _facts(
        facts,
        "OF08.01.01.01",
        "sheet",
        "0012",
        "0010",
        {
            "0020": sum(leg.gross for leg in legs),
            "0110": sum(leg.ead for leg in legs),
            "0260": sum(leg.rwa(irb=True) for leg in legs),
            "0282": sum(leg.expected_loss for leg in legs),
        },
    )
    for country in ("GB", "FR", "x1"):
        scope = [leg for leg in legs if country in (leg.country, "x1")]
        _facts(
            facts,
            "OF09.02.01.01",
            "open_key",
            country,
            "0055",
            {
                "0010": sum(leg.gross for leg in scope),
                "0105": sum(leg.ead for leg in scope),
                "0110": sum(leg.rwa(irb=True) for leg in scope),
                "0130": sum(leg.expected_loss for leg in scope),
            },
        )


@pytest.mark.parametrize("irb", (False, True), ids=("SA", "FIRB"))
@pytest.mark.parametrize("inside_limit", (True, False), ids=("linked-LC", "standalone-LC-control"))
def test_shared_revolver_preserves_one_limit_and_files_the_lc_once(
    *, irb: bool, inside_limit: bool
) -> None:
    """Loan and issued LC use the stated facility only when actually linked."""
    expected = _expected(inside_limit)
    ledger, facts = _run(irb=irb, inside_limit=inside_limit)
    # No extra shadow commitment on a child, no duplicated issued LC, no lost
    # cash or foreign borrower. Exact one row per independently named leg.
    assert sorted(ledger["exposure_reference"]) == sorted(leg.reference for leg in expected)
    for leg in expected:
        observed = ledger.filter(pl.col("exposure_reference") == leg.reference).row(0, named=True)
        assert observed["reporting_approach"] == ("foundation_irb" if irb else "standardised")
        assert observed["counterparty_reference"] == leg.borrower
        assert observed["reporting_country_origin"] == leg.country
        assert observed["exposure_type"] == leg.kind
        assert observed["drawn_amount"] == leg.drawn
        assert observed["nominal_amount"] == leg.nominal
        assert observed["ccf"] == pytest.approx(leg.factor)
        assert observed["ead_final"] == pytest.approx(leg.ead)
        assert observed["rwa_pre_floor"] == pytest.approx(leg.rwa(irb), rel=3e-10)
    (_assert_firb if irb else _assert_sa)(facts, expected)
