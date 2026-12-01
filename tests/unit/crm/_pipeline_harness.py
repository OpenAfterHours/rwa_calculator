"""
Run the real pipeline on a tiny in-memory bundle, for CRM end-to-end tests.

Pipeline position:
    RawDataBundle (``make_raw_bundle``, loader-sealed) -> PipelineOrchestrator
    -> results frame + accumulated errors

Key responsibilities:
- One corporate obligor (GB, large, unrated: SA risk weight 100%, or externally
  rated at ``obligor_cqs``), one or more GBP loans and an optional collateral
  table, run through ``PipelineOrchestrator.run_with_data`` under either regime.
- The F-IRB variant adds an internal rating (PD 1%) and a model permission, so
  the same loan routes to the Foundation approach and its collateral reaches
  the LGD* formula.

The collateral review tests (CL-01 / CL-02 / CL-09 / CL-11 / CL-14 / NT-03) use
it so each asserts a hand-calculated number on the production path rather than
on a transform called in isolation (LESSONS C9: reproduce the input shape).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
from tests.fixtures.raw_bundle import make_raw_bundle

from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.contracts.errors import CalculationError
from rwa_calc.domain.enums import CRMCollateralMethod
from rwa_calc.engine.pipeline import PipelineOrchestrator

#: One reporting date per regime, each before the other's effective boundary.
REPORTING_DATES: dict[str, date] = {"crr": date(2026, 6, 30), "b31": date(2027, 6, 30)}


def counterparties(*refs: str) -> pl.DataFrame:
    """Large unrated GB corporates (SA RW 100% in both regimes)."""
    base = {
        "country_of_incorporation": "GB",
        "sector": "CORPORATE",
        "entity_type": "corporate",
        "is_sme": False,
        "apply_fi_scalar": False,
        "is_pse": False,
        "turnover_eur": 500_000_000.0,
    }
    return pl.DataFrame(
        [{**base, "counterparty_reference": r, "counterparty_name": r} for r in refs]
    )


def loans(rows: list[dict[str, Any]]) -> pl.DataFrame:
    """Senior GBP term loans; each row overrides the defaults it names."""
    base = {
        "product_type": "TERM_LOAN",
        "book_code": "BANK",
        "value_date": date(2025, 1, 1),
        "maturity_date": date(2030, 1, 1),
        "currency": "GBP",
        "seniority": "senior",
        "risk_type": "FR",
        "interest": 0.0,
    }
    return pl.DataFrame([{**base, **r} for r in rows])


def collateral(rows: list[dict[str, Any]]) -> pl.DataFrame:
    """GBP collateral at a 10-day liquidation period; rows override the defaults."""
    base = {"currency": "GBP", "maturity_date": date(2035, 1, 1), "liquidation_period_days": 10}
    return pl.DataFrame([{**base, **r} for r in rows])


def run(
    regime: str,
    *,
    firb: bool = False,
    obligor_cqs: int | None = None,
    counterparty_refs: tuple[str, ...] = ("CP1",),
    collateral_method: CRMCollateralMethod = CRMCollateralMethod.COMPREHENSIVE,
    **frames: Any,
) -> tuple[pl.DataFrame, list[CalculationError]]:
    """Run the full pipeline; return the collected results and the error list.

    ``firb=True`` attaches a 1% internal PD and a Foundation IRB permission for
    the corporate class, so the loans take the F-IRB LGD* path.
    ``obligor_cqs`` rates every counterparty externally (see ``run_bundle``).
    ``collateral_method`` elects the Art. 222 Simple Method when ``SIMPLE``.
    """
    result = run_bundle(
        regime,
        firb=firb,
        obligor_cqs=obligor_cqs,
        counterparty_refs=counterparty_refs,
        collateral_method=collateral_method,
        **frames,
    )
    return result.results.collect(), list(result.errors)


def run_bundle(
    regime: str,
    *,
    firb: bool = False,
    obligor_cqs: int | None = None,
    counterparty_refs: tuple[str, ...] = ("CP1",),
    collateral_method: CRMCollateralMethod = CRMCollateralMethod.COMPREHENSIVE,
    **frames: Any,
) -> AggregatedResultBundle:
    """Run the full pipeline as ``run`` does; return the whole result bundle.

    For a test that reads a portfolio-level figure (the Basel 3.1
    ``output_floor_summary``: S-TREA, the floor threshold) as well as rows.
    ``obligor_cqs`` gives every counterparty an external rating at that credit
    quality step (an SA weight below the unrated 100%), beside the internal
    rating ``firb=True`` attaches.
    """
    frames.setdefault("counterparties", counterparties(*counterparty_refs))
    ratings = _ratings(counterparty_refs, firb=firb, obligor_cqs=obligor_cqs)
    if ratings is not None:
        frames["ratings"] = ratings
    if firb:
        frames["model_permissions"] = pl.DataFrame(
            [{"model_id": "M1", "exposure_class": "corporate", "approach": "foundation_irb"}]
        )
    mode = PermissionMode.IRB if firb else PermissionMode.STANDARDISED
    reporting_date = REPORTING_DATES[regime]
    config = (
        CalculationConfig.crr(
            reporting_date=reporting_date,
            permission_mode=mode,
            crm_collateral_method=collateral_method,
        )
        if regime == "crr"
        else CalculationConfig.basel_3_1(
            reporting_date=reporting_date,
            permission_mode=mode,
            crm_collateral_method=collateral_method,
        )
    )
    return PipelineOrchestrator().run_with_data(make_raw_bundle(**frames), config)


def row(results: pl.DataFrame, reference: str) -> dict[str, Any]:
    """The one result row for ``reference``."""
    picked = results.filter(pl.col("exposure_reference") == reference)
    assert picked.height == 1, f"expected one row for {reference}, got {picked.height}"
    return picked.row(0, named=True)


def codes(errors: list[CalculationError]) -> set[str]:
    """The distinct error codes a run raised."""
    return {e.code for e in errors}


def _ratings(
    counterparty_refs: tuple[str, ...], *, firb: bool, obligor_cqs: int | None
) -> pl.DataFrame | None:
    """The ratings ``run_bundle`` attaches: external at ``obligor_cqs``, internal for F-IRB."""
    rows: list[dict[str, Any]] = []
    if obligor_cqs is not None:
        rows += [
            {
                "rating_reference": f"X_{ref}",
                "counterparty_reference": ref,
                "rating_type": "external",
                "cqs": obligor_cqs,
                "pd": None,
                "rating_date": date(2025, 12, 31),
                "model_id": None,
            }
            for ref in counterparty_refs
        ]
    if firb:
        rows += [
            {
                "rating_reference": f"R_{ref}",
                "counterparty_reference": ref,
                "rating_type": "internal",
                "cqs": None,
                "pd": 0.01,
                "rating_date": date(2025, 12, 31),
                "model_id": "M1",
            }
            for ref in counterparty_refs
        ]
    if not rows:
        return None
    return pl.DataFrame(
        rows, schema_overrides={"cqs": pl.Int8, "pd": pl.Float64, "model_id": pl.String}
    )
