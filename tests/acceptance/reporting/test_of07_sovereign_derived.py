"""
Sovereign-derived risk weights through the pipeline and onto C 07.00 / OF 07.00 — the P5.22 book.

Pipeline position:
    build_reporting_sovereign_derived_bundle() -> PipelineOrchestrator
        (``sovereign_derived_config``) -> COREPGenerator -> C 07.00 / OF 07.00
        class sheets and rows 0140-0280

Why: no registered run carried a sovereign credit quality step before this book,
so the branches below could be deleted with nothing in the reporting estate
moving (LESSONS B5). The supervisory register cannot see them either: its rules
hold on a book priced on a flattened ladder just as on a correct one, so the
assertions here, and the run's golden, are what hold the weights.

The text each weight is asserted from (CRR from legislation.gov.uk, PS1/26 from
``ps126app1.pdf`` pp.35-45):

- Art. 114(2) Table 1, both regimes: steps 1-6 -> 0 / 20 / 50 / 100 / 100 / 150%;
  Art. 114(1): a central government or central bank with no assessment, 100%.
- PS1/26 Art. 114(2A): "Exposures to a central bank for which a credit
  assessment by a nominated ECAI is not available shall be treated in accordance
  with paragraph 2 if a credit assessment by a nominated ECAI is available for
  the central government of the jurisdiction of the central bank." CRR Art. 114
  has no paragraph 2A. -> ``CB-CL`` 20% (B31) / 100% (CRR); ``CB-SO`` 100%.
- Art. 115(2)/(4): an RGLA treated as its central government is weighted on
  Table 1. -> ``RGLA-SOV-ES`` 20%, ``RGLA-SOV-AR`` 150%.
- CRR Art. 115(1): other RGLAs are "risk-weighted as exposures to institutions"
  (unrated: Art. 121(1) Table 5, 20 / 50 / 100 / 100 / 100 / 150%; Art. 121(2)
  100% where the central government is unrated). PS1/26 Art. 115(1)(a): Table 1A
  on the central government's step, the same six weights; (ii) 100% where the
  central government is unrated. -> ``RGLA-ES`` 50%, ``RGLA-SO`` 100%.
- Art. 116(1) Table 2 (same six weights) on the step of the PSE's central
  government; a third-country PSE only where the jurisdiction is equivalent
  (CRR Art. 116(5); PS1/26 Art. 116(3A)). -> ``PSE-GB`` 20%, ``PSE-IT`` 100%.
- CRR Art. 121(1) Table 5 for an unrated institution. -> ``INST-GB`` 20%,
  ``INST-AR-*`` 150%. PS1/26 Art. 121(2) Table 5: grade A 40%, and Art. 121(6):
  the weight "may not be less than the risk weight applicable to exposures to the
  central government of the jurisdiction where the institution is incorporated
  as set out in Article 114(1) and (2) if: (a) the exposure: (i) is not in the
  local currency of the jurisdiction of incorporation of the debtor institution".
  -> ``INST-AR-FX`` (GBP) 150%; ``INST-AR-LCY`` (ARS) and ``INST-GB`` (GBP) 40%;
  ``INST-SO`` (GBP, central government unrated) 100% under both: CRR Art.
  121(2), and the PS1/26 floor at the Art. 114(1) 100%; ``INST-GB-USD`` (USD)
  20% (CRR) / 40% (B31: the floor applies at the UK's step-1 0% and does not
  bind).
- CRR Art. 122(2): an unrated corporate takes "a 100 % risk weight or the risk
  weight of exposures to the central government of the jurisdiction in which the
  corporate is incorporated, whichever is the higher". PS1/26 Art. 122(5): 100%
  without the Art. 122(6) permission. -> ``CORP-AR`` 150% (CRR) / 100% (B31);
  ``CORP-CL`` 100%.

ROW. Annex II C 07.00 / OF 07.00 rows 0140-0280 name one weight each; a leg is
reported on the row of its weight, and the row carries col 0200 = the legs'
exposure value and col 0220 = col 0200 x the weight the row's LABEL names. The
row weights below are the labels', not the pack's (LESSONS B3).

Not asserted: col 0240 ("of which: with a credit assessment derived from central
government"), which the repo reports as a constant null; plan item P2.1 owns it.

References:
- CRR Art. 114, 115, 116, 121, 122(2); PS1/26 Art. 114, 115, 116, 121, 122
- CRR Annex II / PS1/26 Annex II C 07.00 / OF 07.00 rows 0140-0280
- tests/fixtures/reporting_sovereign_derived_portfolio.py (the legs and ``LEGS``)
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

import polars as pl
import pytest
from tests.acceptance.reporting.test_supervisory_validations import RUNS
from tests.fixtures.reporting_sovereign_derived_portfolio import (
    LEGS,
    LN_INST_AR_FX,
    LN_INST_AR_LCY,
    LN_INST_GB,
    LN_INST_GB_USD,
    LN_INST_SO,
    SOVEREIGN_CQS,
    build_reporting_sovereign_derived_bundle,
    sovereign_derived_config,
)

from rwa_calc.contracts.errors import ERROR_FX_RATE_MISSING
from rwa_calc.domain.branch_reasons import SA_RISK_WEIGHT_BRANCH_REASON
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.sheet_maps import SHEET_INDEX_MAPS

if TYPE_CHECKING:
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.reporting.corep.generator import COREPTemplateBundle

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_FRAMEWORKS: tuple[str, ...] = ("CRR", "BASEL_3_1")
_REGIME_KEY: dict[str, str] = {"CRR": "crr", "BASEL_3_1": "b31"}
_SHEET_MAP: dict[str, str] = {"CRR": "c07", "BASEL_3_1": "of07"}
_TOTAL_Z = "0001"
_PORTFOLIO = "sovereign-derived"

#: The weight each Annex II row LABEL names, for the rows this book reaches.
_ROW_WEIGHT: dict[str, float] = {
    "0180": 0.20,
    "0191": 0.40,
    "0200": 0.50,
    "0230": 1.00,
    "0240": 1.50,
}

#: PS1/26 Art. 121(6): which limb of the floor each Basel 3.1 institution leg takes.
_FLOOR_LIMB: dict[str, str] = {
    LN_INST_AR_FX: "floor_bound",
    LN_INST_AR_LCY: "domestic_currency",
    LN_INST_GB: "domestic_currency",
    LN_INST_GB_USD: "floor_not_binding",
    LN_INST_SO: "floor_bound",
}

_MONEY_TOLERANCE = 1e-6


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


@lru_cache(maxsize=2)
def _run(framework: str) -> tuple[pl.DataFrame, COREPTemplateBundle, tuple[CalculationError, ...]]:
    """The book through the pipeline, and its C 07.00 / OF 07.00."""
    result = PipelineOrchestrator().run_with_data(
        build_reporting_sovereign_derived_bundle(), sovereign_derived_config(framework)
    )
    corep = COREPGenerator().generate_from_lazyframe(
        result.results,
        framework=framework,
        output_floor_summary=result.output_floor_summary,
    )
    return result.results.collect(), corep, tuple(result.errors)


def _placement(framework: str, reference: str) -> tuple[float, str]:
    """(weight, row) for one leg under one regime."""
    leg = LEGS[reference]
    return leg.crr if framework == "CRR" else leg.b31


def _sheet(framework: str, z_code: str) -> str:
    """The bundle key the publisher's z-code names (LESSONS B3: not spelled here)."""
    keys = SHEET_INDEX_MAPS[_SHEET_MAP[framework]][z_code].bundle_keys
    assert len(keys) == 1, f"{framework} z:{z_code} names {keys}"
    return keys[0]


def _cells(corep: COREPTemplateBundle, sheet: str, row_ref: str) -> dict[str, float | None]:
    """One row's cells on one emitted sheet; empty when the row is absent."""
    assert sheet in corep.c07_00, f"sheet {sheet!r} not emitted; got {sorted(corep.c07_00)}"
    matched = corep.c07_00[sheet].filter(pl.col("row_ref") == row_ref)
    return {} if matched.height == 0 else matched.row(0, named=True)


def _row_cases() -> list[tuple[str, str, str]]:
    """(framework, z-code, row) for every row a leg lands on, on its sheet and the Total."""
    return sorted(
        {
            (framework, z_code, _placement(framework, reference)[1])
            for framework in _FRAMEWORKS
            for reference, leg in LEGS.items()
            for z_code in (leg.z_code, _TOTAL_Z)
        }
    )


def _expected_exposure(framework: str, z_code: str, row: str) -> float:
    """The exposure value the legs put on one (sheet, row): the hand calculation."""
    return sum(
        leg.exposure
        for reference, leg in LEGS.items()
        if _placement(framework, reference)[1] == row and z_code in (leg.z_code, _TOTAL_Z)
    )


# ---------------------------------------------------------------------------
# Registration: the book is in the gate, under its own config
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("framework", _FRAMEWORKS)
def test_the_book_is_registered_in_the_supervisory_gate_with_its_own_config(
    framework: str,
) -> None:
    """LESSONS B5: an unregistered book exercises nothing the gates can see."""
    # Arrange
    registered = [
        run
        for run in RUNS
        if run.framework == framework
        and run.build_bundle is build_reporting_sovereign_derived_bundle
    ]

    # Act
    config = registered[0].build_config() if len(registered) == 1 else None

    # Assert
    assert len(registered) == 1, f"registered {len(registered)} time(s) under {framework}"
    assert registered[0].regime == _REGIME_KEY[framework]
    assert registered[0].portfolio == _PORTFOLIO
    assert registered[0].build_prior_config is None, "SA-only: a prior frame buys nothing"
    assert config is not None
    assert config.permission_mode is PermissionMode.STANDARDISED
    assert config.apply_fx_conversion is False, "conversion on reports the peso leg as DQ020"


@pytest.mark.parametrize("framework", _FRAMEWORKS)
def test_the_run_reports_no_unconverted_amount(framework: str) -> None:
    """With conversion off nothing is converted on purpose, so no DQ020 is owed."""
    # Arrange / Act
    codes = {error.code for error in _run(framework)[2]}

    # Assert
    assert ERROR_FX_RATE_MISSING not in codes


# ---------------------------------------------------------------------------
# Adequacy (LESSONS C11): the sovereign step reaches the engine, unsplit
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("framework", _FRAMEWORKS)
@pytest.mark.parametrize("reference", sorted(LEGS))
def test_each_leg_carries_its_jurisdictions_sovereign_step(framework: str, reference: str) -> None:
    """Without the step on the result row, every weight below is about a different book."""
    # Arrange
    results = _run(framework)[0]

    # Act
    leg = results.filter(pl.col("exposure_reference") == reference)

    # Assert
    assert leg.height == 1, f"{reference}: {leg.height} result rows, expected one unsplit leg"
    assert leg["cp_sovereign_cqs"][0] == SOVEREIGN_CQS[LEGS[reference].country]
    assert leg["ead_final"][0] == pytest.approx(LEGS[reference].exposure)


# ---------------------------------------------------------------------------
# The weights: each leg takes its article's weight, absolutely
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("framework", _FRAMEWORKS)
@pytest.mark.parametrize("reference", sorted(LEGS))
def test_each_leg_takes_the_sovereign_derived_weight_its_article_gives(
    framework: str, reference: str
) -> None:
    """Weight and RWEA, per leg and regime, from the article text in the module docstring."""
    # Arrange
    results = _run(framework)[0]
    weight, _row = _placement(framework, reference)

    # Act
    leg = results.filter(pl.col("exposure_reference") == reference)

    # Assert
    assert leg["risk_weight"][0] == pytest.approx(weight)
    assert leg["rwa_final"][0] == pytest.approx(LEGS[reference].exposure * weight)


@pytest.mark.parametrize("reference", sorted(_FLOOR_LIMB))
def test_each_basel_3_1_institution_leg_takes_its_limb_of_the_art_121_6_floor(
    reference: str,
) -> None:
    """Each limb: binding (AR, SO in GBP), not binding (GB in USD), not applying (local currency)."""
    # Arrange
    results = _run("BASEL_3_1")[0]

    # Act
    leg = results.filter(pl.col("exposure_reference") == reference)

    # Assert
    assert str(leg[SA_RISK_WEIGHT_BRANCH_REASON][0]) == _FLOOR_LIMB[reference]


# ---------------------------------------------------------------------------
# The rows: each weight is reported on the row its label names
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("framework", "z_code", "row"), _row_cases())
def test_each_row_reports_its_legs_exposure_at_the_weight_its_label_names(
    framework: str, z_code: str, row: str
) -> None:
    """Annex II: col 0220 = col 0200 x the row's weight, on a figure, absolute."""
    # Arrange
    corep = _run(framework)[1]
    expected = _expected_exposure(framework, z_code, row)

    # Act
    cells = _cells(corep, _sheet(framework, z_code), row)

    # Assert
    assert expected > 0, "the case names a row no leg reaches"
    assert cells.get("0200") == pytest.approx(expected, abs=_MONEY_TOLERANCE)
    assert cells.get("0220") == pytest.approx(expected * _ROW_WEIGHT[row], abs=_MONEY_TOLERANCE)
