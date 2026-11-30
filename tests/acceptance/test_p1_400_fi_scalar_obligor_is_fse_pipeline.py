"""
P1.400 — an obligor flagged for the Art. 153(2) 1.25x multiplier is a financial
sector entity, end to end (Basel 3.1).

Pipeline position:
    Loader -> HierarchyResolver -> Classifier (effective FSE status, subclass,
        Art. 147A approach) -> CRMProcessor (Foundation Collateral Method LGDU)
        -> IRB calculator (Art. 161 supervisory LGD) -> OutputAggregator

Why this exists. PS1/26 Art. 153(2) reads "For all exposures to large financial
sector entities and unregulated financial sector entities, the institution shall
multiply the coefficient of correlation (R) ... by 1.25", and the IRB Part
glossary (rule 1.3) defines both populations AS financial sector entities ("large
financial sector entity means any financial sector entity whose total assets ...";
"unregulated financial sector entity means a financial sector entity that is not
prudentially regulated ..."). An obligor flagged ``apply_fi_scalar=True`` is
therefore an FSE, whatever ``is_financial_sector_entity`` says, and:

- Art. 147(4C)(b)(i) puts its corporate exposures in the financial-corporates-and-
  large-corporates subclass;
- Art. 147A(1)(e)(ii) makes that subclass F-IRB only, so an own LGD does not buy
  A-IRB;
- Art. 161(1)(a) gives 45% to "senior exposures ... to financial sector entities",
  where (aa)'s 40% is for "corporates which are not financial sector entities" —
  for the unsecured supervisory LGD and for the Foundation Collateral Method LGDU.

The engine keyed all of them on the raw ``is_financial_sector_entity`` input, so
the flagged obligor was an other-general corporate at 40% that could use A-IRB.

Direction: RWA-increasing on F-IRB legs (40% -> 45%); RWA-REDUCING on an A-IRB leg
whose own LGD is above 45% (``LN_FLAG_AIRB``, own LGD 0.50, is re-routed to F-IRB
at 45%). Both are required by the text. CRR is unchanged: no CRR IRB treatment
keys on FSE status (no Art. 147A restrictions, flat Art. 161(1)(a) 45%), and the
derivation is gated on the cited ``fi_scalar_population_is_fse`` pack Feature.

Hand-calculation of ``LN_FLAG`` (EAD 3,300,000, PD 1.80%, senior unsecured,
GBP 400m revenue so no SME adjustment, maturity 2031-12-31 against the
2027-06-01 reporting date):
    R = [0.12 w + 0.24 (1 - w)] x 1.25 (Art. 153(2)), w = (1 - e^-50PD)/(1 - e^-50)
    K = [LGD N((G(PD) + sqrt(R) G(0.999)) / sqrt(1 - R)) - PD LGD]
        x (1 + (M - 2.5) b) / (1 - 1.5 b), b = (0.11852 - 0.05478 ln PD)^2
    RWEA = 12.5 K EAD, linear in LGD with everything else fixed, so the move from
    40% to 45% is exactly x 1.125: 5,056,289.59 -> 5,688,325.79.

References:
- PS1/26 Art. 153(2); IRB Part rule 1.3; Art. 147(4C)(b)(i); Art. 147A(1)(e);
  Art. 161(1)(a)/(aa)
- CRR Art. 161(1)(a) (flat 45%), Art. 142(1)(5)
- tests/fixtures/p1_400/p1_400.py (the portfolio and its scenario constants)
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.contracts.errors import CalculationError
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.p1_400.p1_400 import (
    DRAWN_FLAG,
    DRAWN_FLAG_COLL,
    FIRB_LGD_FSE,
    FIRB_LGD_NON_FSE,
    LGD_RETAIL,
    LN_CORP,
    LN_FLAG,
    LN_FLAG_AIRB,
    LN_FLAG_COLL,
    LN_FSE,
    LN_RETAIL,
    LN_SME_RTL,
    build_p1_400_bundle,
)

#: ``LN_FLAG``'s RWEA at the 45% FSE LGD (Basel 3.1) and at the CRR flat 45%
#: (with the CRR 1.06 scaling factor). The Basel 3.1 figure is the 40% figure
#: (5,056,289.590534459, measured at HEAD) x 1.125.
_RWEA_FLAG_B31: float = 5_688_325.789351266
_RWEA_FLAG_CRR: float = 6_261_989.750807596

#: Foundation Collateral Method LGD* on ``LN_FLAG_COLL``: half of the leg is
#: covered by GBP cash (Art. 224: no haircut, same currency, LGDS 0%), so LGD* is
#: half the unsecured LGDU — 0.5 x 45%.
_LGD_STAR_FLAG_COLL: float = 0.5 * FIRB_LGD_FSE

#: ``LN_FLAG_COLL``'s Basel 3.1 RWEA: same obligor, PD and maturity as ``LN_FLAG``,
#: so RWEA = 12.5 K EAD scales with EAD and LGD alone — 5,688,325.79 x
#: (2,000,000 / 3,300,000) x 0.5 = 1,723,735.09. At HEAD (40% LGDU) it was 0.20.
_RWEA_FLAG_COLL_B31: float = _RWEA_FLAG_B31 * (DRAWN_FLAG_COLL / DRAWN_FLAG) * 0.5

_FLAGGED_LEGS: tuple[str, ...] = (LN_FLAG, LN_FLAG_COLL, LN_FLAG_AIRB)

_CLS_FLAG_WITHOUT_FSE = "CLS018"
_CLS_FLAG_OUT_OF_SCOPE = "CLS019"


def _config(regime: str) -> CalculationConfig:
    """IRB run at the registered reference dates, one per regime."""
    if regime == "crr":
        return CalculationConfig.crr(
            reporting_date=date(2025, 12, 31), permission_mode=PermissionMode.IRB
        )
    return CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 1),
        permission_mode=PermissionMode.IRB,
        enforce_retail_granularity=False,
    )


@lru_cache(maxsize=2)
def _run(regime: str) -> tuple[pl.DataFrame, tuple[CalculationError, ...]]:
    """One pipeline run per regime, memoised across the tests below."""
    result = PipelineOrchestrator().run_with_data(build_p1_400_bundle(), _config(regime))
    return result.results.collect(), tuple(result.errors)


def _leg(regime: str, reference: str) -> dict[str, object]:
    results, _errors = _run(regime)
    matched = results.filter(pl.col("exposure_reference") == reference)
    assert matched.height == 1, f"expected one row for {reference!r}, got {matched.height}"
    return matched.row(0, named=True)


def _codes(regime: str, code: str) -> list[CalculationError]:
    _results, errors = _run(regime)
    return [error for error in errors if error.code == code]


class TestFlaggedObligorIsAFinancialSectorEntity:
    """The three Basel 3.1 consequences of rule 1.3, one per test."""

    @pytest.mark.parametrize(("regime", "expected"), [("crr", False), ("b31", True)])
    def test_the_ledger_carries_fse_status_for_the_flagged_obligor(
        self, regime: str, expected: bool
    ) -> None:
        """Basel 3.1 derives the status; CRR keeps the raw input.

        The CRR half fails if the derivation leaks out of its Feature gate — CRR
        Art. 142(1)(5) does not frame the unregulated FSE as a subset of the
        Art. 4(1) FSE definition, and no CRR IRB treatment reads the status.
        """
        for reference in _FLAGGED_LEGS:
            assert _leg(regime, reference)["cp_is_financial_sector_entity"] is expected, reference

    def test_flagged_corporate_takes_the_financial_and_large_subclass(self) -> None:
        """Art. 147(4C)(b)(i): exposures to financial sector entities."""
        for reference in _FLAGGED_LEGS:
            assert _leg("b31", reference)["reporting_subclass"] == "corporate_financial_large", (
                reference
            )

    def test_flagged_unsecured_leg_takes_the_45pct_fse_lgd(self) -> None:
        """Art. 161(1)(a): 45% for senior exposures to financial sector entities."""
        leg = _leg("b31", LN_FLAG)

        assert leg["approach_applied"] == "foundation_irb"
        assert float(leg["lgd_post_crm"]) == pytest.approx(FIRB_LGD_FSE)
        assert float(leg["rwa_final"]) == pytest.approx(_RWEA_FLAG_B31, rel=1e-9)

    def test_flagged_collateralised_leg_takes_the_45pct_fse_lgdu(self) -> None:
        """The Foundation Collateral Method reads the same FSE status for LGDU.

        0.225 tells the 45% LGDU apart from both alternatives: 0.20 is the 40%
        non-FSE LGDU, and 0.45 is no collateral relief at all (an unattested
        pledge, Art. 207 / CRM031).
        """
        leg = _leg("b31", LN_FLAG_COLL)

        assert leg["approach_applied"] == "foundation_irb"
        assert float(leg["lgd_post_crm"]) == pytest.approx(_LGD_STAR_FLAG_COLL)
        assert float(leg["rwa_final"]) == pytest.approx(_RWEA_FLAG_COLL_B31, rel=1e-9)

    def test_flagged_leg_with_an_own_lgd_is_restricted_to_firb(self) -> None:
        """Art. 147A(1)(e)(ii): F-IRB for every exposure in the subclass.

        The RWA-reducing limb: the own LGD (0.50) is above the 45% supervisory
        value, so blocking A-IRB lowers this leg — to exactly the unsecured
        flagged leg's figure, since the two are otherwise identical.
        """
        leg = _leg("b31", LN_FLAG_AIRB)

        assert leg["approach_applied"] == "foundation_irb"
        assert float(leg["lgd_post_crm"]) == pytest.approx(FIRB_LGD_FSE)
        assert float(leg["rwa_final"]) == pytest.approx(_RWEA_FLAG_B31, rel=1e-9)


class TestTheImplicationStaysInScope:
    """Guards: who must NOT move, each against a plausible wrong implementation."""

    def test_plain_sub_threshold_fse_stays_financial_and_large_at_45pct(self) -> None:
        """An FSE below the GBP 79bn test is still an FSE.

        Guards the sibling copy: ``requires_fi_scalar`` is ``apply_fi_scalar OR
        (FSE AND large)``, so reusing it as the FSE carrier drops this leg to
        ``corporate_other`` at 40%.
        """
        leg = _leg("b31", LN_FSE)

        assert leg["requires_fi_scalar"] is False
        assert leg["reporting_subclass"] == "corporate_financial_large"
        assert float(leg["lgd_post_crm"]) == pytest.approx(FIRB_LGD_FSE)

    def test_unflagged_corporate_stays_other_general_at_40pct(self) -> None:
        """Art. 161(1)(aa): a corporate that is not an FSE keeps 40%."""
        leg = _leg("b31", LN_CORP)

        assert leg["cp_is_financial_sector_entity"] is False
        assert leg["reporting_subclass"] == "corporate_other"
        assert float(leg["lgd_post_crm"]) == pytest.approx(FIRB_LGD_NON_FSE)

    def test_retail_natural_person_with_the_flag_keeps_airb(self) -> None:
        """A natural person is not an FSE: the flag must not block retail A-IRB.

        The Art. 147A A-IRB block is not class-gated, so an implication applied to
        every flagged row would route this leg off A-IRB.
        """
        leg = _leg("b31", LN_RETAIL)

        assert leg["approach_applied"] == "advanced_irb"
        assert leg["exposure_class"] == "retail_other"
        assert leg["cp_is_financial_sector_entity"] is False
        assert float(leg["lgd_post_crm"]) == pytest.approx(LGD_RETAIL)

    def test_corporate_reclassified_to_retail_with_the_flag_keeps_airb(self) -> None:
        """Scope is read on the FINAL class, after the Art. 147(5) reclassification.

        The obligor is a corporate, not a natural person, so only
        ``reclassify_corporate_to_retail`` takes it out of FSE scope. Pins WHERE
        the derivation runs: placed beside its sibling ``requires_fi_scalar``
        (inside ``classify_exposure_subtypes`` or ``derive_independent_flags``) it
        still sees the corporate class, reads the flag as FSE status, and the
        Art. 147A A-IRB block sends this retail leg to the Standardised Approach.
        """
        leg = _leg("b31", LN_SME_RTL)

        assert leg["exposure_class"] == "retail_other"
        assert leg["approach_applied"] == "advanced_irb"
        assert leg["cp_is_financial_sector_entity"] is False


class TestContradictoryInputIsNamed:
    """The derivation resolves a contradiction, so it says so (never silently)."""

    @pytest.mark.parametrize(("regime", "expected"), [("crr", 0), ("b31", 1)])
    def test_flag_without_fse_status_raises_one_warning(self, regime: str, expected: int) -> None:
        warnings = _codes(regime, _CLS_FLAG_WITHOUT_FSE)

        assert len(warnings) == expected
        if expected:
            assert "3 exposure row(s)" in warnings[0].message

    @pytest.mark.parametrize(("regime", "expected"), [("crr", 0), ("b31", 1)])
    def test_flag_on_a_retail_exposure_raises_one_warning(self, regime: str, expected: int) -> None:
        warnings = _codes(regime, _CLS_FLAG_OUT_OF_SCOPE)

        assert len(warnings) == expected
        if expected:
            # LN_RETAIL (natural person) and LN_SME_RTL (corporate reclassified
            # to retail_other): both withheld, neither derived.
            assert "2 exposure row(s)" in warnings[0].message


class TestCrrIsUnchanged:
    """Regression check, not a detector of this item's mutation: every CRR FSE
    consumer is Feature-off, so only the gate leak above can redden CRR."""

    def test_crr_keeps_a_flat_45pct_and_lets_an_own_lgd_use_airb(self) -> None:
        unsecured = _leg("crr", LN_FLAG)
        own_lgd = _leg("crr", LN_FLAG_AIRB)

        assert float(unsecured["lgd_post_crm"]) == pytest.approx(0.45)
        assert float(unsecured["rwa_final"]) == pytest.approx(_RWEA_FLAG_CRR, rel=1e-9)
        assert own_lgd["approach_applied"] == "advanced_irb"
