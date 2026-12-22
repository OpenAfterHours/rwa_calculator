"""
Row builders for a one-or-two-exposure book, priced through the whole pipeline.

Each builder returns a plain input row holding the few fields a price needs, and
``run_book`` seals the rows against the loader edges and runs every registered
stage. A test states only the field it is about, so the same facts can be booked
as a loan, a contingent and a facility and the three results compared.

Usage:
    from tests.fixtures.small_book import counterparty, internal_rating, loan, run_book

    book = run_book(
        "B31",
        counterparties=[counterparty("C1")],
        ratings=[internal_rating("C1", pd=0.02)],
        loans=[loan("L1", "C1", 1_000_000.0)],
    )
    assert book.rwa == pytest.approx(...)

References:
- rwa_calc/data/schemas.py (TABLE_SCHEMAS)
- tests/fixtures/raw_bundle.py (make_raw_bundle)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

import polars as pl

from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.data.schemas import TABLE_SCHEMAS
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import make_raw_bundle

Regime = Literal["CRR", "B31"]

#: The rating model every ``internal_rating`` names and every permission covers.
MODEL_ID = "M1"

VALUE_DATE = date(2025, 1, 1)
MATURITY_DATE = date(2030, 1, 1)

_REPORTING_DATES: dict[str, date] = {"CRR": date(2026, 6, 30), "B31": date(2027, 6, 30)}


@dataclass(frozen=True)
class BookResult:
    """A priced book: its result rows, its findings and the raw bundle."""

    results: pl.DataFrame
    bundle: AggregatedResultBundle

    @property
    def codes(self) -> set[str]:
        """The codes of every finding the run raised."""
        return {error.code for error in self.bundle.errors}

    @property
    def rwa(self) -> float:
        """Total RWA before the output floor, which on so small a book often binds."""
        column = "rwa_pre_floor" if "rwa_pre_floor" in self.results.columns else "rwa_final"
        return float(self.results[column].sum())

    def rows(self, reference: str) -> list[dict[str, Any]]:
        """Every result row of one input exposure (its legs included)."""
        source = pl.col("source_exposure_reference")
        return self.results.filter(source == reference).to_dicts()

    def row(self, reference: str) -> dict[str, Any]:
        """The one non-zero result row of an input exposure."""
        rows = [r for r in self.rows(reference) if r["ead_final"]]
        assert len(rows) == 1, f"{reference}: {len(rows)} non-zero rows"
        return rows[0]


def run_book(
    regime: Regime,
    *,
    irb: bool = True,
    permissions: list[dict[str, Any]] | None = None,
    config: dict[str, Any] | None = None,
    **tables: list[dict[str, Any]],
) -> BookResult:
    """Price the rows through ``PipelineOrchestrator`` and return the results.

    ``irb=True`` runs in IRB mode with foundation IRB granted to every
    non-retail class for ``MODEL_ID``; an exposure with no internal rating still
    takes the Standardised Approach. ``permissions`` replaces that grant.
    """
    make_config = CalculationConfig.crr if regime == "CRR" else CalculationConfig.basel_3_1
    mode = PermissionMode.IRB if irb else PermissionMode.STANDARDISED
    if irb:
        tables["model_permissions"] = permissions or foundation_permissions()
    bundle = PipelineOrchestrator().run_with_data(
        make_raw_bundle(**{name: _frame(name, rows) for name, rows in tables.items()}),
        make_config(reporting_date=_REPORTING_DATES[regime], permission_mode=mode, **config or {}),
    )
    return BookResult(results=bundle.results.collect(), bundle=bundle)


def counterparty(reference: str, entity_type: str = "corporate", **fields: Any) -> dict[str, Any]:
    """A UK counterparty too large to be an SME; ``individual`` carries no figures."""
    size = {} if entity_type == "individual" else {"annual_revenue": 9e8, "total_assets": 9e8}
    return {
        "counterparty_reference": reference,
        "counterparty_name": reference,
        "entity_type": entity_type,
        "country_code": "GB",
        **size,
        **fields,
    }


def loan(reference: str, obligor: str, drawn: float, **fields: Any) -> dict[str, Any]:
    """A GBP term loan, about three years to run at either reporting date."""
    return {**_exposure("loan", reference, obligor), "drawn_amount": drawn, **fields}


def contingent(reference: str, obligor: str, nominal: float, **fields: Any) -> dict[str, Any]:
    """A full-risk (100% CCF) GBP contingent."""
    return {
        **_exposure("contingent", reference, obligor),
        "nominal_amount": nominal,
        "risk_type": "FR",
        **fields,
    }


def facility(reference: str, obligor: str, limit: float, **fields: Any) -> dict[str, Any]:
    """A committed full-risk (100% CCF) GBP facility."""
    return {
        **_exposure("facility", reference, obligor),
        "limit": limit,
        "committed": True,
        "risk_type": "FRC",
        **fields,
    }


def internal_rating(obligor: str, pd: float | None, **fields: Any) -> dict[str, Any]:
    """The firm's own rating of a counterparty, from ``MODEL_ID``."""
    return {
        "rating_reference": f"INT-{obligor}",
        "counterparty_reference": obligor,
        "rating_type": "internal",
        "rating_agency": "internal",
        "rating_value": "x",
        "pd": pd,
        "rating_date": VALUE_DATE,
        "model_id": MODEL_ID,
        **fields,
    }


def external_rating(obligor: str, cqs: int, **fields: Any) -> dict[str, Any]:
    """An agency rating of a counterparty."""
    return {
        "rating_reference": f"EXT-{obligor}",
        "counterparty_reference": obligor,
        "rating_type": "external",
        "rating_agency": "S&P",
        "rating_value": "x",
        "cqs": cqs,
        "rating_date": VALUE_DATE,
        **fields,
    }


def guarantee(loan_reference: str, guarantor: str, covered: float, **fields: Any) -> dict[str, Any]:
    """A guarantee of one loan, longer than the loan."""
    return {
        "guarantee_reference": f"G-{loan_reference}",
        "guarantor": guarantor,
        "currency": "GBP",
        "amount_covered": covered,
        "beneficiary_type": "loan",
        "beneficiary_reference": loan_reference,
        "maturity_date": date(2032, 1, 1),
        "original_maturity_years": 5.0,
        "protection_type": "guarantee",
        **fields,
    }


def collateral(
    loan_reference: str, collateral_type: str, market_value: float, **fields: Any
) -> dict[str, Any]:
    """Collateral pledged to one loan."""
    return {
        "collateral_reference": f"K-{loan_reference}",
        "collateral_type": collateral_type,
        "currency": "GBP",
        "market_value": market_value,
        "beneficiary_type": "loan",
        "beneficiary_reference": loan_reference,
        **fields,
    }


def foundation_permissions(approach: str = "foundation_irb") -> list[dict[str, Any]]:
    """Permission for ``MODEL_ID`` on every class that is not retail."""
    return [
        {"model_id": MODEL_ID, "exposure_class": exposure_class, "approach": approach}
        for exposure_class in (
            "central_govt_central_bank",
            "institution",
            "corporate",
            "corporate_sme",
            "specialised_lending",
        )
    ]


def _exposure(kind: str, reference: str, obligor: str) -> dict[str, Any]:
    return {
        f"{kind}_reference": reference,
        "counterparty_reference": obligor,
        "currency": "GBP",
        "value_date": VALUE_DATE,
        "maturity_date": MATURITY_DATE,
        "product_type": "term",
        "book_code": "BK",
    }


def _frame(table: str, rows: list[dict[str, Any]]) -> pl.LazyFrame:
    supplied = {name for row in rows for name in row}
    dtypes = {name: s.dtype for name, s in TABLE_SCHEMAS[table].items() if name in supplied}
    return pl.LazyFrame(rows, schema_overrides=dtypes, infer_schema_length=None)
