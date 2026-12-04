"""Source-to-return checks for an export performance bond with partial protection.

UK Export Finance Bond Support Scheme (ukexportfinance.gov.uk/products-and-services/
bond-support-scheme) protects issuing banks for up to 80% of contract bonds,
including performance bonds. These are synthetic transaction terms, not an
opinion that a real contract meets the eligibility or legal-review obligations.

Effective PRA2026/1: SA Arts. 111, 114, 120 and 122; CRM Arts. 193, 201, 213,
215, 224, 233, 235, 237 and 239. PRA001 Annex II §§3.2 and 3.4.1 (v4.1.1).
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import cache

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.fixtures.raw_bundle import make_raw_bundle

_DATE = date(2027, 2, 28)
_MATURITY = date(2029, 2, 28)
_OF07 = "OF07.00.01.01"
_OF09 = "OF09.01.01.01"


@cache
def _run(
    *, cancellable: bool, shorter: bool, bank_inception: date | None = None
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Two mutually exclusive claims: GBP 800k Crown plus EUR 200k at par."""
    cps = pl.DataFrame(
        [
            ("exporter", "corporate", "GB", "GBP", 150_000_000.0),
            ("crown", "sovereign", "GB", "GBP", None),
            ("bank", "institution", "FR", "EUR", None),
        ],
        schema=[
            "counterparty_reference",
            "entity_type",
            "country_code",
            "local_currency",
            "annual_revenue",
        ],
        orient="row",
    )
    ratings = pl.DataFrame(
        [
            {
                "rating_reference": f"R-{party}",
                "counterparty_reference": party,
                "rating_type": "external",
                "rating_agency": "NOMINATED_ECAI",
                "rating_date": date(2027, 1, 1),
                "cqs": cqs,
            }
            for party, cqs in [("exporter", 5), ("crown", 1), ("bank", 3)]
        ]
    )
    contingents = pl.DataFrame(
        [
            {
                "contingent_reference": "bond",
                "counterparty_reference": "exporter",
                "product_type": "performance_bond",
                "obs_product": "PERFORMANCE_BOND",
                "due_diligence_performed": True,
                "nominal_amount": 1_000_000.0,
                "currency": "GBP",
                "funding_currency": "GBP",
                "value_date": date(2027, 1, 1),
                "maturity_date": _MATURITY,
            }
        ]
    )
    guarantees = pl.DataFrame(
        [
            {
                "guarantee_reference": f"G-{party}",
                "guarantor": party,
                "currency": currency,
                "maturity_date": date(2028, 2, 28) if party == "bank" and shorter else _MATURITY,
                "original_maturity_years": 2.0,
                "amount_covered": amount,
                "protection_inception_date": bank_inception if party == "bank" else None,
                "protection_type": "guarantee",
                "beneficiary_type": "contingent",
                "beneficiary_reference": "bond",
                "includes_restructuring": True,
                "is_unilaterally_cancellable": can_cancel,
                "is_unilaterally_changeable": False,
            }
            for party, currency, amount, can_cancel in [
                ("crown", "GBP", 800_000.0, False),
                ("bank", "EUR", 200_000.0, cancellable),
            ]
        ]
    )
    fx = pl.DataFrame([{"currency_from": "EUR", "currency_to": "GBP", "rate": 1.0}])
    config = CalculationConfig.basel_3_1(
        reporting_date=_DATE, permission_mode=PermissionMode.STANDARDISED
    )
    raw = make_raw_bundle(
        counterparties=cps,
        ratings=ratings,
        contingents=contingents,
        guarantees=guarantees,
        fx_rates=fx,
    )
    result = PipelineOrchestrator().run_with_data(raw, config)
    future_findings = [
        e.exposure_reference for e in result.errors if e.field_name == "protection_inception_date"
    ]
    assert future_findings == (["bond"] if bank_inception and bank_inception > _DATE else [])
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    header = ReturnHeader("5493001KJTIIGC8Y1R12", _DATE, "PRA001")
    return result.results.collect(), build_canonical_return(corep, header).canonical.facts


def _fact(
    facts: pl.DataFrame, table: str, member: str, row: str, col: str, *, axis: str = "sheet"
) -> float:
    actual = facts.filter(
        (pl.col("table") == table)
        & (pl.col(axis) == member)
        & (pl.col("row") == row)
        & (pl.col("column") == col)
    )
    address = f"{table} {axis}={member} r{row}/c{col}"
    assert actual.height == 1, f"{address}: expected exactly one fact"
    value = actual["value"].item()
    assert value is not None, f"{address}: expected numeric fact"
    return value


@pytest.mark.parametrize(
    ("cancellable", "shorter", "covered"),
    [
        pytest.param(False, False, 184_000.0, id="fx-haircut"),
        pytest.param(False, True, 184_000 * (1 - 0.25) / (2 - 0.25), id="fx-and-maturity"),
        pytest.param(True, False, 0.0, id="ineligible"),
    ],
)
def test_export_bond_partially_guaranteed_by_two_providers(
    cancellable: bool, shorter: bool, covered: float
) -> None:
    """Apply FX and maturity adjustments before CCF; deny cancellable protection."""
    ledger, facts = _run(cancellable=cancellable, shorter=shorter)
    # Arts. 233/224: EUR protection (at GBP parity) adjusted by 8% gives GBP
    # 184k. Art. 239(3): t=1 and T=2 exact anniversary years scale this by
    # (1 - 0.25) / (2 - 0.25). The protection's original maturity is 2y,
    # so it is still eligible under Art. 237. Art. 213 disallows cancellation.
    retained = 200_000 - covered
    # Table A1 (6)(b): 20% bond CCF applies once, after covered/uncovered split
    # under Art. 235. RWs are domestic Crown (Art. 114(4)) 0%, long bank CQS3
    # (Art. 120 Table 3) 50%, corporate CQS5 (Art. 122 Table 6) 150%.
    assert ledger["ead_final"].sum() == pytest.approx(200_000, rel=0, abs=1e-8)
    assert ledger["rwa_pre_floor"].sum() == pytest.approx(
        covered / 10 + retained * 0.3, rel=0, abs=1e-8
    )

    # Inflow/outflow and resulting EAD/RWEA, not just the portfolio total.
    assert _fact(facts, _OF07, "0008", "0080", "0090") == pytest.approx(
        -(800_000 + covered), rel=0, abs=1e-8
    )
    assert _fact(facts, _OF07, "0002", "0080", "0100") == 800_000
    assert _fact(facts, _OF07, "0002", "0080", "0200") == 160_000
    assert _fact(facts, _OF07, "0008", "0080", "0200") == pytest.approx(
        retained / 5, rel=0, abs=1e-8
    )
    assert _fact(facts, _OF07, "0008", "0080", "0220") == pytest.approx(
        retained * 0.3, rel=0, abs=1e-8
    )
    if covered:
        assert _fact(facts, _OF07, "0007", "0080", "0100") == pytest.approx(
            covered, rel=0, abs=1e-8
        )
        assert _fact(facts, _OF07, "0007", "0080", "0220") == pytest.approx(
            covered / 10, rel=0, abs=1e-8
        )
        assert _fact(facts, _OF09, "FR", "0060", "0075", axis="open_key") == pytest.approx(
            covered / 5, rel=0, abs=1e-8
        )
        assert _fact(facts, _OF09, "FR", "0060", "0090", axis="open_key") == pytest.approx(
            covered / 10, rel=0, abs=1e-8
        )


@pytest.mark.parametrize(
    ("days_from_return", "expected_rwa", "covered"),
    [(-1, 23_200.0, 184_000.0), (0, 23_200.0, 184_000.0), (1, 60_000.0, 0.0)],
)
def test_export_bond_recognises_each_guarantee_from_its_own_inception(
    days_from_return: int, expected_rwa: float, covered: float
) -> None:
    """The Crown contract covers GBP 800k throughout; the bank enters separately."""
    ledger, facts = _run(
        cancellable=False, shorter=False, bank_inception=_DATE + timedelta(days=days_from_return)
    )
    assert ledger["rwa_pre_floor"].sum() == pytest.approx(expected_rwa)
    assert _fact(facts, _OF07, "0001", "0080", "0220") == pytest.approx(expected_rwa)
    assert _fact(facts, _OF07, "0008", "0080", "0090") == pytest.approx(-(800_000 + covered))
    assert _fact(facts, _OF07, "0002", "0080", "0100") == 800_000
    assert _fact(facts, _OF09, "GB", "0170", "0075", axis="open_key") == pytest.approx(
        200_000 - covered * 0.20
    )
    assert _fact(facts, _OF09, "x1", "0170", "0090", axis="open_key") == pytest.approx(expected_rwa)
