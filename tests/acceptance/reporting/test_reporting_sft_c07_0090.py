"""
SFT/FCCM separation Phase 7b — FCCM SFT reporting reclassification.

Pipeline position:
    raw.sft -> sft_fccm stage -> result.results
        -> COREPGenerator (C 07.00 row 0090 / C 34) + Pillar3Generator (CCR1/CCR8)

The FCCM netting set reports under C 07.00 row 0090 in both regimes. Under
Basel 3.1 the same exposure also reports on C 34.02 row 0090 (FCCM); the
SA-CCR derivative method row stays blank. Both returns reconcile to the
single SFT exposure in the ledger.

The reporting golden oracle (tests/fixtures/reporting_portfolio.py) is loan-only
and carries no CCR/SFT rows, so this focused test supplies its own minimal
SFT-bearing portfolio rather than perturbing the 95 frozen reporting goldens.

References:
    - PS1/26 App. 17: COREP C 07.00 row 0090 — SFT netting sets.
    - CRR Art. 271(2), 220-223: FCCM SFT EAD.
    - PS1/26 Annex II: C 34.02 rows 0030 (SA-CCR) and 0090 (FCCM).
    - tests/fixtures/ccr/golden_ccr_a11_a12.py: shared SFT scenario constants.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

import polars as pl
import pytest
from tests.fixtures.ccr.golden_ccr_a11_a12 import (
    CCR_A11_A12_EXPOSURE_CLASS_SA,
    build_raw_data_bundle_ccr_a11,
)

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator, COREPTemplateBundle
from rwa_calc.reporting.pillar3.generator import Pillar3Generator, Pillar3TemplateBundle

_REL_TOL = 1e-6


def _crr_config() -> CalculationConfig:
    return CalculationConfig.crr(
        reporting_date=date(2025, 12, 31), permission_mode=PermissionMode.STANDARDISED
    )


def _b31_config() -> CalculationConfig:
    return CalculationConfig.basel_3_1(
        reporting_date=date(2030, 1, 1), permission_mode=PermissionMode.STANDARDISED
    )


# regime key -> (framework string, config factory)
_REGIMES: dict[str, tuple[str, Callable[[], CalculationConfig]]] = {
    "crr": ("CRR", _crr_config),
    "b31": ("BASEL_3_1", _b31_config),
}


type _SFTReports = tuple[str, pl.DataFrame, COREPTemplateBundle, Pillar3TemplateBundle]


@pytest.fixture(scope="module", params=tuple(_REGIMES))
def sft_reports(request: pytest.FixtureRequest) -> _SFTReports:
    """Produce each regime's uncollateralised SFT reports once for all eight checks."""
    regime_key: str = request.param
    framework, config_factory = _REGIMES[regime_key]
    result = PipelineOrchestrator().run_with_data(build_raw_data_bundle_ccr_a11(), config_factory())
    results_df = result.results.collect()
    corep = COREPGenerator().generate_from_lazyframe(result.results, framework=framework)
    pillar3 = Pillar3Generator().generate_from_lazyframe(result.results, framework=framework)
    return regime_key, results_df, corep, pillar3


def _sft_ead(results_df: pl.DataFrame) -> float:
    """Total FCCM SFT EAD from the pipeline result frame."""
    return float(results_df.filter(pl.col("risk_type") == "CCR_SFT")["ead_final"].sum())


class TestSFTReportedUnderC07Row0090:
    """FCCM SFT EAD reports under C 07.00 row 0090, not the SA-CCR templates."""

    def test_c07_row_0090_receives_sft_ead(self, sft_reports: _SFTReports) -> None:
        """
        C 07.00 row 0090 ("SFT netting sets") exposure value == the SFT EAD.

        Arrange: a single uncollateralised FCCM SFT (institution counterparty).
        Act:     run pipeline -> COREP generator.
        Assert:  the institution C 07.00 sheet's row 0090 col 0200
                 (exposure value) equals the pipeline SFT EAD.

        References:
            - PS1/26 App. 17: C 07.00 row 0090 — SFT netting sets.
        """
        # Arrange + Act
        _, results_df, corep, _ = sft_reports
        sft_ead = _sft_ead(results_df)

        # Assert
        c07 = corep.c07_00.get(CCR_A11_A12_EXPOSURE_CLASS_SA)
        assert c07 is not None, (
            f"C 07.00 institution sheet must exist for the SFT class "
            f"({CCR_A11_A12_EXPOSURE_CLASS_SA!r})."
        )
        row_0090 = c07.filter(pl.col("row_ref") == "0090")
        assert row_0090.height == 1, "C 07.00 must carry exactly one row 0090."
        assert row_0090["0200"][0] == pytest.approx(sft_ead, rel=_REL_TOL), (
            f"C 07.00 row 0090 col 0200 (exposure value) must equal the FCCM SFT "
            f"EAD (expected ≈{sft_ead:,.2f}, got {row_0090['0200'][0]}). "
            "PS1/26 App. 17 reports SFTs under C 07.00 row 0090."
        )

    def test_sft_ead_uses_the_fccm_method_in_basel_31(self, sft_reports: _SFTReports) -> None:
        """The Basel 3.1 FCCM row reports the SFT, separately from the SA-CCR row."""
        regime_key, results, corep, _ = sft_reports
        assert corep.c34_01 is None
        if regime_key == "crr":
            assert corep.c34_02 == {}
            return
        assert set(corep.c34_02) == {"all", "excluding_ccps"}
        for sheet in corep.c34_02.values():
            derivative_ead = sheet.filter(pl.col("row_ref") == "0030")["0170"]
            assert derivative_ead.drop_nulls().is_empty()
            assert sheet.filter(pl.col("row_ref") == "0090").item(0, "0170") == pytest.approx(
                _sft_ead(results), rel=_REL_TOL
            )

    def test_sft_ead_absent_from_pillar3_ccr(self, sft_reports: _SFTReports) -> None:
        """
        The Pillar 3 CCR disclosure tables (CCR1/CCR8) are empty for an SFT book.

        Arrange: a single FCCM SFT portfolio.
        Act:     run pipeline -> Pillar 3 generator.
        Assert:  ccr1 is None and ccr8 is None (no SA-CCR / CCP rows).

        References:
            - CRR Art. 439: CCR1/CCR8 disclose derivatives / CCP, not FCCM SFTs.
        """
        # Arrange + Act
        _, _, _, pillar3 = sft_reports

        # Assert
        assert pillar3.ccr1 is None, (
            "Pillar 3 CCR1 must be None for an SFT-only portfolio (Phase 7b)."
        )
        assert pillar3.ccr8 is None, (
            "Pillar 3 CCR8 must be None for an SFT-only portfolio (Phase 7b)."
        )

    def test_sft_ead_conserved_c34_to_c07(self, sft_reports: _SFTReports) -> None:
        """One FCCM exposure reconciles across C 07.00 and the Basel CCR method return."""
        # Arrange + Act
        regime_key, results_df, corep, _ = sft_reports
        sft_ead = _sft_ead(results_df)
        assert sft_ead > 0.0, "Precondition: the SFT must carry a positive EAD."

        # Assert — present in C 07.00 row 0090
        c07 = corep.c07_00[CCR_A11_A12_EXPOSURE_CLASS_SA]
        c07_0090_ead = float(c07.filter(pl.col("row_ref") == "0090")["0200"][0])

        assert c07_0090_ead == pytest.approx(sft_ead, rel=_REL_TOL)
        if regime_key == "b31":
            c34 = corep.c34_02["all"]
            total = c34.filter(pl.col("row_ref") == "0110").item(0, "0170")
            assert c07_0090_ead == pytest.approx(total, rel=_REL_TOL)
        else:
            assert corep.c34_01 is None
