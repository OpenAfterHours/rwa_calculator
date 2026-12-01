"""
P1.335 end to end: unrated guarantors priced off their OWN home sovereign.

Pipeline position:
    Loader -> HierarchyResolver -> Classifier -> CRMProcessor
        (``_join_guarantor_counterparty`` joins ``guarantor_sovereign_cqs`` /
        ``guarantor_local_currency`` off the guarantor's counterparty row)
    -> SA / IRB calculators (guarantee substitution) -> Aggregator

Key assertions (``tests/fixtures/reporting_guarantor_sovereign_portfolio.py`` holds the
hand calculation): every obligor is a CQS 5 corporate (150%), 60% covered by a GBP
guarantee from an unrated guarantor, so the leg's RWEA is
``40% x 150% x drawn + 60% x g x drawn`` — or ``150% x drawn`` where ``g`` is not below
150% and the Art. 193(1) benefit test declines the guarantee.

    - CRR Art. 121(1) Table 5 / Art. 117(1): an unrated DE bank on a CQS 1 sovereign
      covers at 20% (was 100%); an unrated non-named MDB on a CQS 2 sovereign at 50%.
    - CRR Art. 121(1) Table 5 at sovereign CQS 6 is 150%: the guarantee is declined
      and the leg rises from 1,320,000 to 1,650,000 (both regimes; under Basel 3.1 via
      the PS1/26 Art. 121(6) floor on a TRY bank's GBP cover).
    - Art. 115(1)(a) Table 1A / Art. 116(1) Table 2 (both regimes): an unrated DE RGLA on
      a CQS 1 sovereign covers at 20%, an equivalent FR PSE on a CQS 2 sovereign at 50%
      (both were 100%); a GB PSE with no sovereign CQS on its row covers at 100% (was
      the retired "GB -> 20%" guarantor approximation).
    - PS1/26 Art. 121(6): an unrated SCRA-A FR bank (40%) covering in GBP is floored at
      Table 1 CQS 3 = 50%; a GB bank covering in GBP, its local currency, is not.
    - The IRB consumer prices the same guarantor weight for an F-IRB obligor, on
      each side of the move: the DE bank on a CQS 1 sovereign covers at 20% under CRR
      (was 100%); the TR bank on a CQS 6 sovereign covers at 150% under CRR (was
      100%), and under Basel 3.1 its Art. 121(6)-floored 150% is above the obligor's
      own F-IRB weight, so the guarantee is declined (was substituted at SCRA A 40%).
    - The calculator outputs keep the guarantor's ``guarantor_sovereign_cqs`` /
      ``guarantor_local_currency`` — the carriers that priced the covered part.
    - Under FX conversion (the FX twin, ``build_guarantor_fx_cover_bundle``) the
      guarantor's currency tests read the claim under the guarantee, never the
      post-FX ``currency`` column the converter overwrites with GBP: a GB bank's USD
      cover is floored at 100% under PS1/26 Art. 121(6) (40% when the cover is in
      sterling), and a GB RGLA's USD cover takes no Art. 115(5) sterling 20% (both
      regimes: 100%, against 20% for the sterling twin). The IRB consumer floors the
      GB bank's USD cover of an F-IRB obligor at the same 100% (Basel 3.1).

References:
    - CRR Art. 115(1), 116(1)/(5), 117(1), 121(1)-(2), 193(1), 235(1)
    - PRA PS1/26 Art. 114(1)-(2), 115(1)(a), 116(1)/(3A), 121(6), 235(1)(a)
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.acceptance.conftest import get_guaranteed_row, get_total_rwa
from tests.fixtures.reporting_guarantor_sovereign_portfolio import (
    CP_FIRB,
    CP_FIRB_SOV6,
    EXPECTED_GUARANTOR_RW,
    FIRB_LEGS,
    FX_FIRB_LEGS,
    FX_LEGS,
    FX_USD_GBP,
    GTOR_INST_GB,
    GTOR_INST_SOV1,
    GTOR_INST_SOV3,
    GTOR_INST_SOV6,
    GTOR_MDB_SOV2,
    GTOR_PSE_GB,
    GTOR_PSE_SOV2,
    GTOR_RGLA_GB,
    GTOR_RGLA_SOV1,
    GUARANTORS,
    LEGS,
    build_guarantor_fx_cover_bundle,
    build_guarantor_fx_cover_irb_bundle,
    build_guarantor_sovereign_irb_twin_bundle,
    build_reporting_guarantor_sovereign_bundle,
    loan_reference,
)

_REPORTING_DATE: dict[str, date] = {"crr": date(2025, 12, 31), "b31": date(2027, 6, 1)}

#: Hand-calculated RWEA per guarantor's leg (fixture docstring), post-fix.
_EXPECTED_LEG_RWA: dict[str, dict[str, float]] = {
    "crr": {
        GTOR_INST_SOV1: 720_000.0,
        GTOR_INST_SOV6: 1_650_000.0,
        GTOR_INST_GB: 1_440_000.0,
        GTOR_INST_SOV3: 1_560_000.0,
        GTOR_MDB_SOV2: 1_260_000.0,
        GTOR_RGLA_SOV1: 1_080_000.0,
        GTOR_PSE_SOV2: 1_440_000.0,
        GTOR_PSE_GB: 2_040_000.0,
    },
    "b31": {
        GTOR_INST_SOV1: 840_000.0,
        GTOR_INST_SOV6: 1_650_000.0,
        GTOR_INST_GB: 1_008_000.0,
        GTOR_INST_SOV3: 1_170_000.0,
        GTOR_MDB_SOV2: 1_260_000.0,
        GTOR_RGLA_SOV1: 1_080_000.0,
        GTOR_PSE_SOV2: 1_440_000.0,
        GTOR_PSE_GB: 2_040_000.0,
    },
}
_EXPECTED_PORTFOLIO_RWA: dict[str, float] = {"crr": 11_190_000.0, "b31": 10_488_000.0}

_DECLINED = "GUARANTEE_NOT_APPLIED_NON_BENEFICIAL"
_SUBSTITUTED = "SA_RW_SUBSTITUTION"

# The F-IRB obligors' own weight, Art. 153(1) with PD 2%, hand-derived:
# R = 0.164146, b = 0.110770.
# - Basel 3.1: senior unsecured non-financial corporate F-IRB LGD 40% (PS1/26
#   Art. 161(1)), M = 4 + 213/365 years (2027-06-01 to 2031-12-31), no 1.06
#   scaling factor: K = 0.100524, RW = 12.5 x K = 1.256551. The TR bank's floored
#   150% is not below it, so its cover is declined and the covered EAD of
#   1,140,000 keeps 1.256551: rwa_final 1,432,468.63.
# - CRR: LGD 45%, M capped at 5, x 1.06: RW = 1.554597. The TR bank's Table 5
#   150% is below it, so its cover still substitutes there.
#
#: Per F-IRB obligor, post-fix: (guarantor_rw, guarantee_status, covered rwa_final).
#: Substituted: covered EAD (60% x drawn) x guarantor_rw. Declined: covered EAD x
#: the obligor's own F-IRB weight.
_EXPECTED_FIRB: dict[str, dict[str, tuple[float, str, float]]] = {
    "crr": {
        # Table 5 CQS 1; pre-fix 1.00 SA_RW_SUBSTITUTION, 1,080,000.
        CP_FIRB: (0.20, _SUBSTITUTED, 216_000.0),
        # Table 5 CQS 6 = 150% < 155.46%; pre-fix 1.00 SA_RW_SUBSTITUTION, 1,140,000.
        CP_FIRB_SOV6: (1.50, _SUBSTITUTED, 1_710_000.0),
    },
    "b31": {
        # SCRA A 40%, floor slack at Table 1 CQS 1 = 0%: unchanged by the fix.
        CP_FIRB: (0.40, _SUBSTITUTED, 432_000.0),
        # Art. 121(6) floor at Table 1 CQS 6 = 150%, not below 125.66%: declined.
        # Pre-fix 0.40 SA_RW_SUBSTITUTION, 456,000.
        CP_FIRB_SOV6: (1.50, _DECLINED, 1_432_468.63),
    },
}


#: FX twin, per (regime, leg currency): guarantor weight per guarantor, post-fix.
#: Pre-fix (no Art. 121(6) floor; GB RGLA -> 20% whatever the currency): the USD
#: INST-GB leg was 0.40 under Basel 3.1 and the USD RGLA-GB leg 0.20 in both
#: regimes. A floor or sterling test that read the post-FX ``currency`` (GBP on
#: every row) would give the GBP column's weights on the USD legs.
_EXPECTED_FX_GUARANTOR_RW: dict[tuple[str, str], dict[str, float]] = {
    ("crr", "USD"): {GTOR_INST_GB: 1.00, GTOR_RGLA_GB: 1.00},
    ("crr", "GBP"): {GTOR_INST_GB: 1.00, GTOR_RGLA_GB: 0.20},
    ("b31", "USD"): {GTOR_INST_GB: 1.00, GTOR_RGLA_GB: 1.00},
    ("b31", "GBP"): {GTOR_INST_GB: 0.40, GTOR_RGLA_GB: 0.20},
}


def _config(regime: str, permission_mode: PermissionMode) -> CalculationConfig:
    """The registered run's config (or its IRB twin)."""
    if regime == "crr":
        return CalculationConfig.crr(
            reporting_date=_REPORTING_DATE[regime], permission_mode=permission_mode
        )
    return CalculationConfig.basel_3_1(
        reporting_date=_REPORTING_DATE[regime], permission_mode=permission_mode
    )


def _collect(frame: pl.LazyFrame | pl.DataFrame | None) -> pl.DataFrame | None:
    if frame is None:
        return None
    return frame.collect() if isinstance(frame, pl.LazyFrame) else frame


@pytest.fixture(scope="module", params=["crr", "b31"])
def sa_run(request: pytest.FixtureRequest) -> tuple[str, pl.DataFrame]:
    """The registered portfolio through the pipeline, STANDARDISED, per regime."""
    regime = request.param
    result = PipelineOrchestrator().run_with_data(
        build_reporting_guarantor_sovereign_bundle(),
        _config(regime, PermissionMode.STANDARDISED),
    )
    sa = _collect(result.sa_results)
    assert sa is not None, f"{regime}: no SA results"
    return regime, sa


@pytest.fixture(scope="module", params=["crr", "b31"])
def irb_twin_run(request: pytest.FixtureRequest) -> tuple[str, pl.DataFrame]:
    """The IRB twin (adds the F-IRB obligor), IRB permission, per regime."""
    regime = request.param
    result = PipelineOrchestrator().run_with_data(
        build_guarantor_sovereign_irb_twin_bundle(), _config(regime, PermissionMode.IRB)
    )
    irb = _collect(result.irb_results)
    assert irb is not None, f"{regime}: no IRB results"
    return regime, irb


@pytest.fixture(
    scope="module",
    params=[("crr", "USD"), ("crr", "GBP"), ("b31", "USD"), ("b31", "GBP")],
    ids=["crr-USD", "crr-GBP", "b31-USD", "b31-GBP"],
)
def fx_run(request: pytest.FixtureRequest) -> tuple[str, str, pl.DataFrame]:
    """The FX twin through the pipeline, STANDARDISED, per (regime, leg currency)."""
    regime, currency = request.param
    result = PipelineOrchestrator().run_with_data(
        build_guarantor_fx_cover_bundle(currency),
        _config(regime, PermissionMode.STANDARDISED),
    )
    sa = _collect(result.sa_results)
    assert sa is not None, f"{regime}/{currency}: no SA results"
    return regime, currency, sa


@pytest.fixture(scope="module", params=["USD", "GBP"])
def fx_irb_run(request: pytest.FixtureRequest) -> tuple[str, pl.DataFrame]:
    """The FX twin's F-IRB leg through the pipeline, Basel 3.1, IRB permission."""
    currency = request.param
    result = PipelineOrchestrator().run_with_data(
        build_guarantor_fx_cover_irb_bundle(currency), _config("b31", PermissionMode.IRB)
    )
    irb = _collect(result.irb_results)
    assert irb is not None, f"b31/{currency}: no IRB results"
    return currency, irb


def _obligor(guarantor: str) -> str:
    return next(ref for ref, (_, g) in LEGS.items() if g == guarantor)


class TestGuarantorWeightOffOwnSovereign:
    """Each guaranteed leg carries its guarantor's own-sovereign weight."""

    @pytest.mark.parametrize("guarantor", sorted(EXPECTED_GUARANTOR_RW["crr"]))
    def test_guarantor_rw(self, sa_run: tuple[str, pl.DataFrame], guarantor: str) -> None:
        """
        Arrange: the registered portfolio, STANDARDISED run.
        Act:     read the covered (``__G_``) row of the guarantor's leg.
        Assert:  guarantor_rw is the hand-derived direct weight of the guarantor.
        """
        regime, sa = sa_run

        row = get_guaranteed_row(sa, loan_reference(_obligor(guarantor)))

        expected = EXPECTED_GUARANTOR_RW[regime][guarantor]
        assert row["guarantor_rw"] == pytest.approx(expected, abs=1e-12), (
            f"{regime}/{guarantor}: guarantor_rw {row['guarantor_rw']} != {expected}"
        )

    @pytest.mark.parametrize("guarantor", sorted(EXPECTED_GUARANTOR_RW["crr"]))
    def test_leg_rwa(self, sa_run: tuple[str, pl.DataFrame], guarantor: str) -> None:
        """
        Arrange: the registered portfolio, STANDARDISED run.
        Act:     sum rwa_final over the leg's covered and uncovered rows.
        Assert:  the absolute hand-calculated RWEA of the leg.
        """
        regime, sa = sa_run

        rwa = get_total_rwa(sa, loan_reference(_obligor(guarantor)))

        expected = _EXPECTED_LEG_RWA[regime][guarantor]
        assert rwa == pytest.approx(expected, abs=0.01), (
            f"{regime}/{guarantor}: leg RWEA {rwa:,.2f} != {expected:,.2f}"
        )

    def test_sovereign_cqs6_guarantee_is_declined(self, sa_run: tuple[str, pl.DataFrame]) -> None:
        """
        Arrange: the TR bank guarantor on a CQS 6 sovereign (150%, CRR Table 5 / the
                 PS1/26 Art. 121(6) floor) covering a 150% obligor.
        Act:     read its covered row.
        Assert:  the guarantee is declined (150% is not below 150%); every other leg
                 substitutes.
        """
        regime, sa = sa_run

        statuses = {
            g: get_guaranteed_row(sa, loan_reference(_obligor(g)))["guarantee_status"]
            for g in EXPECTED_GUARANTOR_RW[regime]
        }

        assert statuses[GTOR_INST_SOV6] == _DECLINED, f"{regime}: {statuses}"
        assert {s for g, s in statuses.items() if g != GTOR_INST_SOV6} == {_SUBSTITUTED}

    def test_portfolio_rwa(self, sa_run: tuple[str, pl.DataFrame]) -> None:
        """
        Arrange: the registered portfolio, STANDARDISED run.
        Act:     sum rwa_final over every SA row.
        Assert:  CRR 11,190,000 (pre-fix 12,144,000); Basel 3.1 10,488,000
                 (pre-fix 10,068,000).
        """
        regime, sa = sa_run

        total = float(sa["rwa_final"].sum())

        assert total == pytest.approx(_EXPECTED_PORTFOLIO_RWA[regime], abs=0.01)

    @pytest.mark.parametrize("guarantor", sorted(GUARANTORS))
    def test_covered_row_keeps_the_guarantor_sovereign_carriers(
        self, sa_run: tuple[str, pl.DataFrame], guarantor: str
    ) -> None:
        """
        Arrange: the registered portfolio, STANDARDISED run.
        Act:     read the covered row of the guarantor's leg off the SA output.
        Assert:  it carries the guarantor's own sovereign CQS and local currency (the
                 audit trail of guarantor_rw; an undeclared column is stripped by the
                 calculator seal).
        """
        regime, sa = sa_run
        _, _, sovereign_cqs, local_currency, _, _ = GUARANTORS[guarantor]

        row = get_guaranteed_row(sa, loan_reference(_obligor(guarantor)))

        carried = (row.get("guarantor_sovereign_cqs"), row.get("guarantor_local_currency"))
        assert carried == (sovereign_cqs, local_currency), f"{regime}/{guarantor}: {carried}"


class TestIRBConsumer:
    """The IRB stage's SA-weight fallback prices the same guarantor weight."""

    @pytest.mark.parametrize("obligor", sorted(FIRB_LEGS))
    def test_firb_covered_row_takes_the_guarantor_weight(
        self, irb_twin_run: tuple[str, pl.DataFrame], obligor: str
    ) -> None:
        """
        Arrange: F-IRB obligors 60% covered by an unrated bank (no guarantor PD, so
                 the IRB stage falls back to the SA weight of the guarantor): the DE
                 bank on a CQS 1 sovereign, and the TR bank on a CQS 6 sovereign
                 whose GBP cover is not in its local currency (TRY).
        Act:     read each covered row from the IRB results.
        Assert:  the F-IRB covered row's guarantor_rw, guarantee_status and
                 rwa_final are the absolute hand-derived values of ``_EXPECTED_FIRB``.
                 Each regime fails on the unfixed code on its own: CRR 1.00 on both
                 rows; Basel 3.1 0.40 SA_RW_SUBSTITUTION on the TR bank's row.
        """
        regime, irb = irb_twin_run
        expected_rw, expected_status, expected_rwa = _EXPECTED_FIRB[regime][obligor]

        row = get_guaranteed_row(irb, loan_reference(obligor))

        observed = (row["approach"], row["guarantor_rw"], row["guarantee_status"])
        assert observed == (
            "foundation_irb",
            pytest.approx(expected_rw, abs=1e-12),
            expected_status,
        ), f"{regime}/{obligor}: {observed}"
        assert row["rwa_final"] == pytest.approx(expected_rwa, abs=0.01), (
            f"{regime}/{obligor}: covered rwa_final {row['rwa_final']:,.2f}"
        )

    @pytest.mark.parametrize("obligor", sorted(FIRB_LEGS))
    def test_firb_covered_row_keeps_the_guarantor_sovereign_carriers(
        self, irb_twin_run: tuple[str, pl.DataFrame], obligor: str
    ) -> None:
        """
        Arrange: the IRB twin; each F-IRB obligor's guarantor (DE bank: CQS 1
                 sovereign, EUR; TR bank: CQS 6 sovereign, TRY).
        Act:     read the covered row off the IRB output.
        Assert:  it carries the guarantor's own sovereign CQS and local currency.
        """
        regime, irb = irb_twin_run
        _, guarantor = FIRB_LEGS[obligor]
        _, _, sovereign_cqs, local_currency, _, _ = GUARANTORS[guarantor]

        row = get_guaranteed_row(irb, loan_reference(obligor))

        carried = (row.get("guarantor_sovereign_cqs"), row.get("guarantor_local_currency"))
        assert carried == (sovereign_cqs, local_currency), f"{regime}/{obligor}: {carried}"


class TestCoverCurrencyUnderFXConversion:
    """The guarantor's currency tests read the guarantee, not the post-FX column."""

    @pytest.mark.parametrize("obligor", sorted(FX_LEGS))
    def test_guarantor_rw(self, fx_run: tuple[str, str, pl.DataFrame], obligor: str) -> None:
        """
        Arrange: the FX twin; loan and guarantee both in the run's currency (USD,
                 converted to GBP at 0.80, or GBP), covered by an unrated GB bank
                 (SCRA A, local currency GBP, no sovereign CQS) or an unrated GB
                 RGLA (no sovereign CQS).
        Act:     read the covered row of each leg.
        Assert:  the row shows the FX conversion (``currency`` GBP over the leg's
                 ``original_currency``) and its guarantor_rw is the absolute
                 hand-derived weight of ``_EXPECTED_FX_GUARANTOR_RW``. A USD cover:
                 the GB bank is floored at 100% under PS1/26 Art. 121(6) and the GB
                 RGLA takes Art. 115(1)(a)(ii)'s 100%, not Art. 115(5)'s 20%.
        """
        regime, currency, sa = fx_run
        _, guarantor = FX_LEGS[obligor]

        row = get_guaranteed_row(sa, loan_reference(obligor))

        converted = (row["currency"], row["original_currency"], row["guarantee_currency"])
        assert converted == ("GBP", currency, currency), f"{regime}/{obligor}: {converted}"
        expected = _EXPECTED_FX_GUARANTOR_RW[(regime, currency)][guarantor]
        assert row["guarantor_rw"] == pytest.approx(expected, abs=1e-12), (
            f"{regime}/{currency}/{obligor}: guarantor_rw {row['guarantor_rw']} != {expected}"
        )

    @pytest.mark.parametrize("obligor", sorted(FX_LEGS))
    def test_leg_rwa(self, fx_run: tuple[str, str, pl.DataFrame], obligor: str) -> None:
        """
        Arrange: the FX twin, as above.
        Act:     sum rwa_final over the leg's covered and uncovered rows.
        Assert:  FX x drawn x (40% x 150% + 60% x g), in GBP.
        """
        regime, currency, sa = fx_run
        drawn, guarantor = FX_LEGS[obligor]
        fx = FX_USD_GBP if currency == "USD" else 1.0
        g = _EXPECTED_FX_GUARANTOR_RW[(regime, currency)][guarantor]

        rwa = get_total_rwa(sa, loan_reference(obligor))

        expected = fx * drawn * (0.40 * 1.50 + 0.60 * g)
        assert rwa == pytest.approx(expected, abs=0.01), (
            f"{regime}/{currency}/{obligor}: leg RWEA {rwa:,.2f} != {expected:,.2f}"
        )

    @pytest.mark.parametrize("obligor", sorted(FX_FIRB_LEGS))
    def test_irb_consumer_floors_the_foreign_currency_cover(
        self, fx_irb_run: tuple[str, pl.DataFrame], obligor: str
    ) -> None:
        """
        Arrange: the FX twin's F-IRB obligor (PD 2%), 60% covered by the unrated GB
                 bank (no guarantor PD, so the IRB stage falls back to the SA weight
                 of the guarantor); loan and guarantee in USD (converted) or GBP.
        Act:     Basel 3.1 IRB run; read the covered row from the IRB results.
        Assert:  ``currency`` GBP over the leg's ``original_currency``; guarantor_rw
                 1.00 for the USD cover (PS1/26 Art. 121(6) at Art. 114(1)'s 100%,
                 pre-fix 0.40) and 0.40 for the GBP one; both below the obligor's
                 own ~126% F-IRB weight, so both substitute.
        """
        currency, irb = fx_irb_run
        expected_rw = {"USD": 1.00, "GBP": 0.40}[currency]

        row = get_guaranteed_row(irb, loan_reference(obligor))

        observed = (
            row["approach"],
            row["currency"],
            row["original_currency"],
            row["guarantor_rw"],
            row["guarantee_status"],
        )
        assert observed == (
            "foundation_irb",
            "GBP",
            currency,
            pytest.approx(expected_rw, abs=1e-12),
            _SUBSTITUTED,
        ), f"b31/{currency}/{obligor}: {observed}"
