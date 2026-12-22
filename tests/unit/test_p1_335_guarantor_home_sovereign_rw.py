"""
P1.335: unrated institution, MDB, PSE and RGLA guarantors are weighted off their
OWN home sovereign's credit quality step, and the Basel 3.1 Art. 121(6) floor
reaches an unrated institution guarantor.

Pipeline position:
    CRMProcessor (engine/crm/guarantees.py joins ``guarantor_sovereign_cqs`` /
    ``guarantor_local_currency`` from the guarantor's counterparty row)
        -> SACalculator (engine/sa/rw_adjustments.py::apply_guarantee_substitution)
        -> IRBCalculator (engine/irb/guarantee.py::_compute_guarantor_rw_sa)
    Both compile ``engine/sa/guarantor_rw.py::build_guarantor_rw_expr``.

Why this exists. Both regimes price the covered part at the weight of a direct
exposure to the protection provider, and for an UNRATED guarantor of four classes
that weight is read off the guarantor's home central government's CQS. Before the
fix the guarantor branch never read that CQS: a CRR unrated institution or
non-named MDB guarantor took a flat 100%, and an unrated PSE / RGLA guarantor took
20% when its country was GB and 100% otherwise. Under Basel 3.1 an unrated
institution guarantor took its SCRA weight with no Art. 121(6) sovereign floor.

Regulatory basis (quoted verbatim; the CRR text is the legislation.gov.uk text,
docs/assets/crr.pdf being empty in this checkout — LESSONS A2):
    CRR Art. 235(1): "g the risk weight of exposures to the protection provider as
    specified under Chapter 2 of this Regulation".
    PS1/26 Art. 235(1)(a): "rg = the risk weight of a comparable direct exposure to
    the protection provider as specified under the Credit Risk: Standardised
    Approach (CRR) Part and Chapter 2 of Title II of Part Three of CRR."
    CRR Art. 121(1): "Exposures to institutions for which a credit assessment by a
    nominated ECAI is not available shall be assigned a risk weight in accordance
    with the credit quality step to which exposures to the central government of
    the jurisdiction in which the institution is incorporated are assigned in
    accordance with Table 5." Table 5: 20 % 50 % 100 % 100 % 100 % 150 %.
    CRR Art. 121(2): "For exposures to unrated institutions incorporated in
    countries where the central government is unrated, the risk weight shall be
    100 %."
    CRR Art. 121(3): "For exposures to unrated institutions with an original
    effective maturity of three months or less, the risk weight shall be 20 %."
    CRR Art. 117(1): non-named MDBs "shall be treated in the same manner as
    exposures to institutions. The preferential treatment for short-term exposures
    as specified in Articles 119(2), 120(2) and 121(3) shall not be applied."
    CRR Art. 116(1) Table 2 / PS1/26 Art. 116(1) Table 2 (UK PSEs; third-country
    PSEs via Art. 116(3A) only "For the purpose of Article 116(5) of CRR"):
    20% 50% 100% 100% 100% 150%; 100% "where a credit assessment by a nominated
    ECAI is not available for the central government".
    PS1/26 Art. 115(1)(a) Table 1A: 20% 50% 100% 100% 100% 150%, (ii) 100% where
    the central government is unrated; Art. 115(5): "Exposures to regional
    governments or local authorities of the UK ... denominated and funded in
    sterling shall be assigned a risk weight of 20%."
    PS1/26 Art. 121(6): "the risk weight assigned to an exposure to an institution
    for which a credit assessment by a nominated ECAI is not available may not be
    less than the risk weight applicable to exposures to the central government of
    the jurisdiction where the institution is incorporated as set out in Article
    114(1) and (2) if: (a) the exposure: (i) is not in the local currency of the
    jurisdiction of incorporation of the debtor institution ... and (b) the
    exposure is not a self-liquidating, trade-related contingent item arising from
    the movement of goods with an original maturity of less than one year."
    PS1/26 Art. 114(2) Table 1: 0% 20% 50% 100% 100% 150%; Art. 114(1): 100%.

Every expected weight below is an absolute value from those tables; a case whose
weight the fix moves carries its pre-fix weight too, so each regime's legs can be
seen to fail on the unfixed code on their own.

Both maturity-scoped limbs are pinned on each side of their bound, because a
maturity-blind limb is the under-capitalising mistake (LESSONS attack 8): the CRR
Art. 121(4) hold-out only within Art. 162(3)(b)'s one-year RESIDUAL maturity (a
trade LC with five years to run takes Table 5: 150% / 20% at sovereign CQS 6 / 1),
and the PS1/26 Art. 121(6)(b) exemption only for a trade item of ORIGINAL maturity
strictly under one year (at 1y, 2y, unknown, or for a non-trade cover, the floor
binds).

Three further guards each pin a capital-under-stating mistake the repo itself
suggests (review of P1.335):

- Sovereign CQS 3 is the one step where the sovereign-derived Tables 5 / 2 / 1A
  (100%) and the own-rating Tables 3 / 2A / 1B (50%) part, so the institution, MDB,
  PSE and RGLA rows there fail a lookup of the own-rating table on the sovereign's
  CQS.
- Art. 121(6) applies "Notwithstanding paragraphs 2 to 5", so a short-dated cover
  (Table 5A, SCRA A 20%) is floored too: 50% at sovereign CQS 3.
- The currency of the exposure to the guarantor is the guarantee's
  (``guarantee_currency``, else the pre-FX ``original_currency``), never the
  post-FX ``currency`` the FX converter writes the reporting currency into: the
  ``_currencies`` rows give ``currency`` GBP over a USD claim. The pipeline twin
  with a real FX rate is in
  ``tests/acceptance/test_p1_335_guarantor_home_sovereign_pipeline.py``.

References:
    - CRR Art. 115, 116(1)/(5), 117(1), 121(1)-(4), 235(1)
    - PRA PS1/26 Art. 114(1)-(2), 115(1)(a)/(5), 116(1)/(3A), 121(6), 235(1)(a)
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import ExposureClass
from rwa_calc.engine.irb.transforms import (
    apply_guarantee_substitution as irb_apply_guarantee_substitution,
)
from rwa_calc.engine.sa.rw_adjustments import apply_guarantee_substitution

_CRR_DATE = date(2026, 6, 30)
_B31_DATE = date(2027, 6, 30)


def _config(regime: str) -> CalculationConfig:
    """CRR (2026) or Basel 3.1 (2027) configuration."""
    if regime == "b31":
        return CalculationConfig.basel_3_1(reporting_date=_B31_DATE)
    return CalculationConfig.crr(reporting_date=_CRR_DATE)


def _guarantee_frame(
    *,
    entity_type: str,
    sovereign_cqs: int | None,
    country: str = "DE",
    cqs: int | None = None,
    currency: str = "EUR",
    local_currency: str | None = None,
    equivalent: bool | None = None,
    scra_grade: str | None = None,
    obligor_rw: float = 1.50,
    extra: dict[str, tuple[Any, pl.DataType]] | None = None,
    irb: bool = False,
) -> pl.LazyFrame:
    """One fully guaranteed row; ``extra`` adds optional (value, dtype) columns."""
    data: dict[str, list[Any]] = {
        "exposure_reference": ["EXP001"],
        "ead_final": [1_000_000.0],
        "risk_weight": [obligor_rw],
        "guaranteed_portion": [1_000_000.0],
        "unguaranteed_portion": [0.0],
        "guarantor_entity_type": [entity_type],
        "guarantor_cqs": [cqs],
        "guarantor_country_code": [country],
        "guarantor_is_equivalent_jurisdiction": [equivalent],
        "guarantor_scra_grade": [scra_grade],
        "guarantor_sovereign_cqs": [sovereign_cqs],
        "guarantor_local_currency": [local_currency],
        "cp_country_code": ["GB"],
        "currency": [currency],
    }
    schema: dict[str, pl.DataType] = {
        "guarantor_cqs": pl.Int8(),
        "guarantor_country_code": pl.String(),
        "guarantor_is_equivalent_jurisdiction": pl.Boolean(),
        "guarantor_scra_grade": pl.String(),
        "guarantor_sovereign_cqs": pl.Int32(),
        "guarantor_local_currency": pl.String(),
    }
    for name, (value, dtype) in (extra or {}).items():
        data[name] = [value]
        schema[name] = dtype
    if irb:
        data.update(
            {
                "pd": [0.02],
                "lgd": [0.45],
                "maturity": [5.0],
                "exposure_class": [ExposureClass.CORPORATE.value],
                "rwa": [1_000_000.0 * obligor_rw],
            }
        )
    return pl.LazyFrame(data, schema_overrides=schema)


def _sa_guarantor_rw(regime: str, **frame: Any) -> float:
    """SA substitution path: the ``guarantor_rw`` priced for the covered part."""
    result = apply_guarantee_substitution(_guarantee_frame(**frame), _config(regime)).collect()
    return float(result["guarantor_rw"][0])


def _irb_guarantor_rw(regime: str, **frame: Any) -> float:
    """IRB path: no guarantor PD, so ``guarantor_rw`` is the SA ``guarantor_rw_sa``."""
    lf = _guarantee_frame(irb=True, **frame)
    result = lf.pipe(irb_apply_guarantee_substitution, _config(regime)).collect()
    return float(result["guarantor_rw"][0])


_SHORT_DATED = {"original_maturity_years": (0.2, pl.Float64())}


def _trade_lc_crr(maturity: date, *, residual_col: bool = True) -> dict[str, tuple[Any, Any]]:
    """A CRR trade LC; the residual is derived from ``maturity`` (the column is null).

    ``residual_col=False`` drops ``residual_maturity_years`` altogether — the IRB
    guarantee frame's shape, which reads the residual off ``maturity_date`` alone.
    """
    extra: dict[str, tuple[Any, Any]] = {
        "is_short_term_trade_lc": (True, pl.Boolean()),
        "maturity_date": (maturity, pl.Date()),
    }
    if residual_col:
        extra["residual_maturity_years"] = (None, pl.Float64())
    return extra


def _trade_lc_b31(
    original_years: float | None, *, trade_lc: bool = True, nominal: float = 1_000_000.0
) -> dict[str, Any]:
    """A Basel 3.1 cover with the given trade-LC flag and ORIGINAL maturity."""
    return {
        "is_short_term_trade_lc": (trade_lc, pl.Boolean()),
        # An off-balance-sheet amount makes the covered exposure a contingent item.
        "nominal_amount": (nominal, pl.Float64()),
        "original_maturity_years": (original_years, pl.Float64()),
    }


def _currencies(original: str, guarantee: str) -> dict[str, tuple[Any, Any]]:
    """The pre-FX denomination and the guarantee's own currency.

    With them the frame's ``currency`` column plays the post-FX REPORTING currency
    the FX converter writes over every row (GBP here) — the column the direct-path
    sibling ``engine/sa/sovereign_floor.py`` reads, and the one the exposure to the
    guarantor must NOT be read off: Art. 235(1) prices the covered part as the claim
    under the guarantee, denominated in ``guarantee_currency``.
    """
    return {
        "original_currency": (original, pl.String()),
        "guarantee_currency": (guarantee, pl.String()),
    }


# Residual 0.5y from _CRR_DATE: inside Art. 162(3)(b)'s one year. 5y: outside it.
_TRADE_LC_CRR = _trade_lc_crr(date(2026, 12, 31))
_TRADE_LC_CRR_LONG = _trade_lc_crr(date(2031, 6, 30))
_TRADE_LC_CRR_LONG_NO_RESIDUAL = _trade_lc_crr(date(2031, 6, 30), residual_col=False)
# Original 0.75y: past PS1/26 Art. 121(4)'s six-month Table 5A window (which the
# guarantor path does not model), inside Art. 121(6)(b)'s "less than one year".
_TRADE_LC_B31 = _trade_lc_b31(0.75)

# label -> (frame kwargs, expected guarantor RW, pre-fix RW or None when unchanged)
_Case = tuple[dict[str, Any], float, float | None]

_CRR_CASES: dict[str, _Case] = {
    # --- Art. 121(1) Table 5 on the guarantor's own sovereign CQS ---
    "institution-sov1": ({"entity_type": "bank", "sovereign_cqs": 1}, 0.20, 1.00),
    "institution-sov2": ({"entity_type": "bank", "sovereign_cqs": 2}, 0.50, 1.00),
    "institution-sov3": ({"entity_type": "bank", "sovereign_cqs": 3}, 1.00, None),
    "institution-sov6": ({"entity_type": "bank", "sovereign_cqs": 6}, 1.50, 1.00),
    # Art. 121(2): an unrated central government -> 100% (the regression guard).
    "institution-sov-null": ({"entity_type": "bank", "sovereign_cqs": None}, 1.00, None),
    # A rated guarantor keeps Art. 120 Table 3 on its own CQS; the sovereign is unread.
    "institution-rated-cqs2-sov6": (
        {"entity_type": "bank", "cqs": 2, "sovereign_cqs": 6},
        0.50,
        None,
    ),
    # Art. 121(3) leads Table 5: a short-dated cover stays at 20% even at sovereign CQS 6.
    "institution-short-dated-sov6": (
        {"entity_type": "bank", "sovereign_cqs": 6, "extra": _SHORT_DATED},
        0.20,
        None,
    ),
    # Art. 121(4) trade finance is held on the 100% residual, as on the direct path.
    # An interim mirror, not a conservative one: on the literal reading Table 5 still
    # governs (150% at sovereign CQS 6, where the fx row below pins 100%) — P1.338.
    "institution-trade-lc-sov1": (
        {"entity_type": "bank", "sovereign_cqs": 1, "extra": _TRADE_LC_CRR},
        1.00,
        None,
    ),
    # ... but only within Art. 162(3)(b)'s one-year RESIDUAL bound: a trade LC with
    # five years to run is an ordinary unrated-institution exposure, Table 5 both
    # ways (a residual-blind hold-out would give 100% on both rows).
    "institution-trade-lc-residual-5y-sov6": (
        {"entity_type": "bank", "sovereign_cqs": 6, "extra": _TRADE_LC_CRR_LONG},
        1.50,
        1.00,
    ),
    "institution-trade-lc-residual-5y-sov1": (
        {"entity_type": "bank", "sovereign_cqs": 1, "extra": _TRADE_LC_CRR_LONG},
        0.20,
        1.00,
    ),
    # The same with no residual_maturity_years column: the residual comes off
    # maturity_date alone (the IRB guarantee frame's shape).
    "institution-trade-lc-residual-5y-no-residual-col-sov6": (
        {"entity_type": "bank", "sovereign_cqs": 6, "extra": _TRADE_LC_CRR_LONG_NO_RESIDUAL},
        1.50,
        1.00,
    ),
    # A frame with a maturity_date but no trade-LC flag holds nothing out: Table 5.
    "institution-maturity-date-no-trade-flag-sov6": (
        {
            "entity_type": "bank",
            "sovereign_cqs": 6,
            "extra": {"maturity_date": (date(2026, 12, 31), pl.Date())},
        },
        1.50,
        1.00,
    ),
    # --- Art. 117(1): a non-named MDB is an institution, with no 121(3) branch ---
    "mdb-sov1": ({"entity_type": "mdb", "sovereign_cqs": 1}, 0.20, 1.00),
    "mdb-sov6": ({"entity_type": "mdb", "sovereign_cqs": 6}, 1.50, 1.00),
    # Sovereign CQS 3 is where Table 5 (100%) and the own-rating Table 3 (50%)
    # part: a lookup of the wrong table on the sovereign's CQS gives 50%.
    "mdb-sov3": ({"entity_type": "mdb", "sovereign_cqs": 3}, 1.00, None),
    "mdb-sov-null": ({"entity_type": "mdb", "sovereign_cqs": None}, 1.00, None),
    "mdb-short-dated-sov6": (
        {"entity_type": "mdb", "sovereign_cqs": 6, "extra": _SHORT_DATED},
        1.50,
        1.00,
    ),
    # --- CRR has no Art. 121(6): a non-local-currency cover is not floored ---
    # Only a case whose CRR weight sits BELOW the sovereign's Art. 114(2) Table 1
    # weight can tell "no floor" from "floored": Table 5 is never below Table 1, so an
    # ordinary Table 5 row floored at Table 1 is unchanged. These two are: a floor
    # leaking into CRR (the regime gate dropped) would lift both to Table 1 CQS 6 =
    # 150% — over the Art. 121(3) short-term 20% (Art. 121(6) applies
    # "notwithstanding" the short-term weights) and over the Art. 121(4) trade-finance
    # hold-out at 100% (no Art. 121(6)(b) exemption without an original maturity).
    "institution-fx-short-dated-sov6-no-floor": (
        {
            "entity_type": "bank",
            "sovereign_cqs": 6,
            "currency": "USD",
            "local_currency": "EUR",
            "extra": _SHORT_DATED,
        },
        0.20,
        None,
    ),
    "institution-fx-trade-lc-sov6-no-floor": (
        {
            "entity_type": "bank",
            "sovereign_cqs": 6,
            "currency": "USD",
            "local_currency": "EUR",
            "extra": _TRADE_LC_CRR,
        },
        1.00,
        None,
    ),
}

# Framework-identical PSE / RGLA tables: these run under BOTH regimes.
_PSE_RGLA_CASES: dict[str, _Case] = {
    # --- RGLA: Art. 115(1)(a) Table 1A on the guarantor's own sovereign CQS ---
    "rgla-de-sov1": ({"entity_type": "rgla_institution", "sovereign_cqs": 1}, 0.20, 1.00),
    "rgla-de-sov2": ({"entity_type": "rgla_institution", "sovereign_cqs": 2}, 0.50, 1.00),
    "rgla-de-sov6": ({"entity_type": "rgla_institution", "sovereign_cqs": 6}, 1.50, 1.00),
    # Sovereign CQS 3 is the one step where Table 1A (100%) and the own-rating
    # Table 1B (50%) part: the unrated limb must read the sovereign-derived table.
    "rgla-de-sov3": ({"entity_type": "rgla_institution", "sovereign_cqs": 3}, 1.00, None),
    "rgla-de-sov-null": ({"entity_type": "rgla_institution", "sovereign_cqs": None}, 1.00, None),
    # Art. 115(5): a UK RGLA in sterling is 20% whatever the sovereign CQS says.
    "rgla-gb-gbp-sov-null": (
        {
            "entity_type": "rgla_institution",
            "country": "GB",
            "currency": "GBP",
            "sovereign_cqs": None,
        },
        0.20,
        None,
    ),
    # ... but only in sterling: outside it the UK RGLA is a Table 1A exposure.
    "rgla-gb-usd-sov-null": (
        {
            "entity_type": "rgla_institution",
            "country": "GB",
            "currency": "USD",
            "sovereign_cqs": None,
        },
        1.00,
        0.20,
    ),
    # The sterling test reads the GUARANTEE's currency, never the post-FX
    # ``currency``: a USD loan under a USD guarantee is not in sterling although the
    # FX converter has written GBP over ``currency``.
    "rgla-gb-post-fx-gbp-guarantee-usd-sov-null": (
        {
            "entity_type": "rgla_institution",
            "country": "GB",
            "currency": "GBP",
            "sovereign_cqs": None,
            "extra": _currencies("USD", "USD"),
        },
        1.00,
        0.20,
    ),
    "rgla-gb-usd-sov1": (
        {"entity_type": "rgla_institution", "country": "GB", "currency": "USD", "sovereign_cqs": 1},
        0.20,
        None,
    ),
    # --- PSE: Art. 116(1) Table 2 on the guarantor's own sovereign CQS ---
    "pse-fr-equivalent-sov1": (
        {"entity_type": "pse_institution", "country": "FR", "equivalent": True, "sovereign_cqs": 1},
        0.20,
        1.00,
    ),
    "pse-fr-equivalent-sov2": (
        {"entity_type": "pse_institution", "country": "FR", "equivalent": True, "sovereign_cqs": 2},
        0.50,
        1.00,
    ),
    # Sovereign CQS 3: Table 2 (100%) against the own-rating Table 2A (50%).
    "pse-fr-equivalent-sov3": (
        {"entity_type": "pse_institution", "country": "FR", "equivalent": True, "sovereign_cqs": 3},
        1.00,
        None,
    ),
    # Art. 116(5) still leads: a non-equivalent third-country PSE is 100% at any CQS.
    "pse-fr-not-equivalent-sov1": (
        {"entity_type": "pse_institution", "country": "FR", "equivalent": None, "sovereign_cqs": 1},
        1.00,
        None,
    ),
    "pse-gb-sov1": (
        {"entity_type": "pse_institution", "country": "GB", "currency": "GBP", "sovereign_cqs": 1},
        0.20,
        None,
    ),
    # Art. 116(1)(b): no ECAI assessment for the central government -> 100%. No
    # sterling 20% exists for a PSE (Art. 115(5) is an RGLA rule).
    "pse-gb-sov-null": (
        {
            "entity_type": "pse_institution",
            "country": "GB",
            "currency": "GBP",
            "sovereign_cqs": None,
        },
        1.00,
        0.20,
    ),
    "pse-gb-sov6": (
        {"entity_type": "pse_institution", "country": "GB", "currency": "GBP", "sovereign_cqs": 6},
        1.50,
        0.20,
    ),
}

_SCRA_A_FX = {
    "entity_type": "bank",
    "scra_grade": "A",
    "currency": "USD",
    "local_currency": "EUR",
}

_B31_CASES: dict[str, _Case] = {
    # --- PS1/26 Art. 121(6): an unrated institution, cover not in its local currency,
    #     floored at the Art. 114(1)/(2) Table 1 weight of its own central government ---
    # Table 1 CQS 3 = 50% binds over SCRA A 40% (a Table 5 floor would wrongly give 100%).
    "scra-a-fx-sov3-floor-binds": ({**_SCRA_A_FX, "sovereign_cqs": 3}, 0.50, 0.40),
    # Table 1 CQS 2 = 20% does not bind (a Table 5 floor would wrongly give 50%).
    "scra-a-fx-sov2-floor-slack": ({**_SCRA_A_FX, "sovereign_cqs": 2}, 0.40, None),
    "scra-a-fx-sov6": ({**_SCRA_A_FX, "sovereign_cqs": 6}, 1.50, 0.40),
    # Art. 114(1): an unrated central government floors at 100%, not at nothing.
    "scra-a-fx-sov-null": ({**_SCRA_A_FX, "sovereign_cqs": None}, 1.00, 0.40),
    # (a)(i) not met: the cover is in the guarantor's local currency -> no floor.
    "scra-a-local-sov6": (
        {**_SCRA_A_FX, "currency": "EUR", "sovereign_cqs": 6},
        0.40,
        None,
    ),
    # "Notwithstanding paragraphs 2 to 5": the floor binds over the Art. 121(3)
    # Table 5A short-term weight (SCRA A 20%) too — Table 1 CQS 3 = 50%.
    "scra-a-fx-short-dated-sov3": (
        {**_SCRA_A_FX, "sovereign_cqs": 3, "extra": _SHORT_DATED},
        0.50,
        0.20,
    ),
    # (a)(i) tests the exposure to the guarantor — the claim under the guarantee —
    # so it reads ``guarantee_currency``. A USD loan under a USD guarantee from a GB
    # bank is foreign although the FX converter wrote GBP over ``currency``; its
    # central government is unrated, so the floor is Art. 114(1)'s 100%.
    "scra-a-gb-post-fx-gbp-guarantee-usd-sov-null": (
        {
            **_SCRA_A_FX,
            "country": "GB",
            "currency": "GBP",
            "local_currency": "GBP",
            "sovereign_cqs": None,
            "extra": _currencies("USD", "USD"),
        },
        1.00,
        0.40,
    ),
    # ... the guarantee's currency, not the loan's: a GBP loan under a USD guarantee
    # is a foreign-currency exposure to the GB bank.
    "scra-a-gb-loan-gbp-guarantee-usd-sov-null": (
        {
            **_SCRA_A_FX,
            "country": "GB",
            "currency": "GBP",
            "local_currency": "GBP",
            "sovereign_cqs": None,
            "extra": _currencies("GBP", "USD"),
        },
        1.00,
        0.40,
    ),
    # ... and a USD loan under a GBP guarantee is a local-currency one: no floor.
    "scra-a-gb-loan-usd-guarantee-gbp-sov-null": (
        {
            **_SCRA_A_FX,
            "country": "GB",
            "currency": "GBP",
            "local_currency": "GBP",
            "sovereign_cqs": None,
            "extra": _currencies("USD", "GBP"),
        },
        0.40,
        None,
    ),
    # Local currency not supplied: a GB guarantor's is sterling, so USD is foreign.
    "scra-a-gb-usd-no-local-sov6": (
        {**_SCRA_A_FX, "country": "GB", "local_currency": None, "sovereign_cqs": 6},
        1.50,
        0.40,
    ),
    # (b): a trade-related contingent item with an original maturity under a year.
    "scra-a-fx-trade-lc-sov6": (
        {**_SCRA_A_FX, "sovereign_cqs": 6, "extra": _TRADE_LC_B31},
        0.40,
        None,
    ),
    # ... a drawn loan that inherits the trade flag is not a contingent item (P1.505).
    "scra-a-fx-trade-lc-drawn-sov6": (
        {**_SCRA_A_FX, "sovereign_cqs": 6, "extra": _trade_lc_b31(0.75, nominal=0.0)},
        1.50,
        0.40,
    ),
    # ... strictly LESS than one year: at exactly one year, and beyond, the floor binds.
    "scra-a-fx-trade-lc-original-1y-sov6": (
        {**_SCRA_A_FX, "sovereign_cqs": 6, "extra": _trade_lc_b31(1.0)},
        1.50,
        0.40,
    ),
    "scra-a-fx-trade-lc-original-2y-sov6": (
        {**_SCRA_A_FX, "sovereign_cqs": 6, "extra": _trade_lc_b31(2.0)},
        1.50,
        0.40,
    ),
    # An unknown original maturity proves no exemption.
    "scra-a-fx-trade-lc-original-unknown-sov6": (
        {**_SCRA_A_FX, "sovereign_cqs": 6, "extra": _trade_lc_b31(None)},
        1.50,
        0.40,
    ),
    # A short cover that is not a trade item is not exempt: (b) needs both limbs.
    "scra-a-fx-not-trade-original-0.75y-sov6": (
        {**_SCRA_A_FX, "sovereign_cqs": 6, "extra": _trade_lc_b31(0.75, trade_lc=False)},
        1.50,
        0.40,
    ),
    # A rated (ECRA) guarantor is outside Art. 121(6).
    "ecra-cqs2-fx-sov6": ({**_SCRA_A_FX, "cqs": 2, "sovereign_cqs": 6}, 0.30, None),
    # A Basel 3.1 non-named MDB takes Table 2B (unrated 50%); its sovereign is unread.
    "mdb-unrated-sov6": ({"entity_type": "mdb", "sovereign_cqs": 6}, 0.50, None),
}

_ALL: dict[str, tuple[str, _Case]] = {
    **{f"crr/{k}": ("crr", v) for k, v in _CRR_CASES.items()},
    **{f"crr/{k}": ("crr", v) for k, v in _PSE_RGLA_CASES.items()},
    **{f"b31/{k}": ("b31", v) for k, v in _PSE_RGLA_CASES.items()},
    **{f"b31/{k}": ("b31", v) for k, v in _B31_CASES.items()},
}
_MOVED = sorted(label for label, (_, (_, _, pre)) in _ALL.items() if pre is not None)
# The IRB substitution passes no short-term flag (engine/irb/guarantee.py,
# ``short_term_flag_col=None``), so the Art. 120(2) / 121(3) short-dated rows are
# SA-only; every other row, the maturity-scoped ones included, runs on both paths.
_IRB_LABELS = sorted(
    label for label, (_, (frame, _, _)) in _ALL.items() if frame.get("extra") is not _SHORT_DATED
)


class TestSAGuarantorHomeSovereign:
    """SA guarantee substitution prices an unrated guarantor off its own sovereign."""

    @pytest.mark.parametrize("label", sorted(_ALL))
    def test_guarantor_rw(self, label: str) -> None:
        """
        Arrange: one fully guaranteed SA row; the guarantor's class, ratings, sovereign
                 CQS, country and currencies vary per case.
        Act:     apply_guarantee_substitution under the case's regime.
        Assert:  guarantor_rw is the direct weight of the guarantor from the tables above.
        """
        regime, (frame, expected, _pre_fix) = _ALL[label]

        rw = _sa_guarantor_rw(regime, **frame)

        assert rw == pytest.approx(expected, abs=1e-12), (
            f"{label}: guarantor_rw {rw} != {expected} (Art. 235(1) direct weight)"
        )

    @pytest.mark.parametrize("label", _MOVED)
    def test_moved_rows_left_the_pre_fix_weight(self, label: str) -> None:
        """
        Anti-confound: every moved row is off the weight it took before the fix.

        Arrange: the cases the fix moves (each with a pre-fix weight).
        Act:     apply_guarantee_substitution.
        Assert:  the result is not the pre-fix weight.
        """
        regime, (frame, _expected, pre_fix) = _ALL[label]

        rw = _sa_guarantor_rw(regime, **frame)

        assert rw != pytest.approx(pre_fix, abs=1e-12)


class TestIRBGuarantorHomeSovereign:
    """IRB guarantee substitution: guarantor_rw_sa carries the same weights."""

    @pytest.mark.parametrize("label", _IRB_LABELS)
    def test_guarantor_rw_sa(self, label: str) -> None:
        """
        Arrange: one fully guaranteed IRB row, no guarantor PD (RWSM fallback).
        Act:     the IRB apply_guarantee_substitution.
        Assert:  guarantor_rw (= guarantor_rw_sa) equals the SA path's weight.
        """
        regime, (frame, expected, _pre_fix) = _ALL[label]

        rw = _irb_guarantor_rw(regime, **frame)

        assert rw == pytest.approx(expected, abs=1e-12), (
            f"{label}: IRB guarantor_rw {rw} != {expected}"
        )


class TestBenefitTestSeesTheSovereignWeight:
    """The strict-< Art. 193(1) benefit test turns on the new weight."""

    def test_crr_sov1_institution_guarantee_now_substitutes_over_100pct_obligor(self) -> None:
        """
        Arrange: obligor at 100%, unrated DE bank guarantor whose sovereign is CQS 1.
        Act:     CRR SA guarantee substitution.
        Assert:  guarantor_rw 0.20 < 1.00, so the guarantee is beneficial
                 (pre-fix: 1.00 is not < 1.00, declined).
        """
        frame = _guarantee_frame(entity_type="bank", sovereign_cqs=1, obligor_rw=1.0)

        result = apply_guarantee_substitution(frame, _config("crr")).collect()

        assert result["is_guarantee_beneficial"][0] is True

    def test_crr_sov6_institution_guarantee_now_declined_at_150pct_obligor(self) -> None:
        """
        Arrange: obligor at 150%, unrated TR bank guarantor whose sovereign is CQS 6.
        Act:     CRR SA guarantee substitution.
        Assert:  guarantor_rw 1.50 is not < 1.50, so the guarantee is declined
                 (pre-fix: 1.00 < 1.50, substituted) — the RWA-increasing leg.
        """
        frame = _guarantee_frame(entity_type="bank", country="TR", sovereign_cqs=6, obligor_rw=1.5)

        result = apply_guarantee_substitution(frame, _config("crr")).collect()

        assert result["is_guarantee_beneficial"][0] is False
