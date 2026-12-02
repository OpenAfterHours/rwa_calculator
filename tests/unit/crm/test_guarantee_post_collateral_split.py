"""
P1.459 — an SA guarantee covers the exposure LEFT AFTER funded protection.

Pipeline position:
    Collateral (FCCM E*) -> apply_guarantees (_apply_guarantee_splits) -> SA calculator

The rule, both regimes, SA only:

- CRR / PS1/26 Art. 193(5): an SA exposure covered by more than one form of
  credit risk mitigation is subdivided into parts covered by each form, and each
  part's risk-weighted exposure amount is calculated separately.
- CRR / PS1/26 Art. 235(1): the covered part is Eg = min(GA, E), E being the
  exposure value under Art. 111 (off-balance-sheet items at 100%). Art. 111(3)
  lets funded protection amend that value under the CRM Part, and Art. 228(1)
  makes the FCCM E* the exposure value for Art. 113.

So on an SA row the FCCM has reduced, the guarantee is sized against
E*_100 = max(0, E x (1 + HE) - C_VAM), not against the gross E. Before P1.459 the
covered FRACTION was taken on the gross E (``ead_for_crm``) and applied to the
post-collateral EAD, so on loan 100 / cash 60 / guarantee 40 the guaranteed leg
held 16 and the obligor 24, where the rule gives 40 and 0.

The legs must also stay internally consistent so each one's E* equals its exposure
value (C 07.00 / OF 07.00 col 0150 = col 0200 on both sheets): the gross stocks are
divided Eg / E' (E' = E x (1 + HE)) to the guarantor leg, and every collateral
valuation carrier sits on the uncovered ``__REM`` leg.

Out of scope, and pinned unchanged here: IRB and slotting rows (Art. 235(1)(a)(ii)
sizes E on the Art. 166A-166D value, which collateral does not reduce), and SA
rows the FCCM did not reduce (no recognised collateral, or the Simple Method,
which zeroes ``collateral_adjusted_value`` on SA rows).

Owner sign-off (P1.459): where C_VAM + GA > E the guarantee covers the post-
collateral exposure (the E*-first reading), not a template-order reading sizing
it on the gross exposure.

References:
    CRR Art. 111(3), 193(5), 228(1), 235(1)
    PS1/26 Art. 111(3), 191A(2)(d), 193(5), 228(1), 235(1)(a)-(c)
"""

from __future__ import annotations

from typing import Any

import polars as pl
import pytest

from rwa_calc.domain.enums import ApproachType
from rwa_calc.engine.crm.guarantees import _apply_guarantee_splits

_SA = ApproachType.SA.value
_E = 100.0

#: Distinct collateral carriers; ``collateral_adjusted_value`` is overridden per case.
_OTHER_COLLATERAL: dict[str, float] = {
    "collateral_market_value": 70.0,
    "collateral_financial_value": 55.0,
    "collateral_cash_value": 50.0,
    "on_bs_netting_amount": 12.0,
    "on_bs_netting_adjusted_value": 11.0,
}


def _exposure(
    *,
    approach: str = _SA,
    cvam: float,
    drawn: float = _E,
    nominal: float = 0.0,
    ccf: float = 1.0,
    he: float = 0.0,
    ead_after_collateral: float | None = None,
) -> pl.LazyFrame:
    """One exposure, shaped as the CRM stage hands it to the guarantee split.

    ``ead_after_collateral`` defaults to the SA FCCM E* x CCF
    (``collateral.py``); pass it explicitly for an IRB/slotting row, which keeps
    ``ead_gross``.
    """
    ead_for_crm = drawn + nominal
    e_star_100 = max(0.0, ead_for_crm * (1.0 + he) - cvam)
    ead_gross = drawn + nominal * ccf
    eac = e_star_100 * ccf if ead_after_collateral is None else ead_after_collateral
    data: dict[str, Any] = {
        "exposure_reference": ["EXP"],
        "parent_exposure_reference": ["EXP"],
        "counterparty_reference": ["CP"],
        "approach": [approach],
        "drawn_amount": [drawn],
        "nominal_amount": [nominal],
        "ead_pre_crm": [ead_gross],
        "ead_gross": [ead_gross],
        "ead_for_crm": [ead_for_crm],
        "effective_ccf": [ccf],
        "exposure_volatility_haircut": [he],
        "ead_after_collateral": [eac],
        "collateral_adjusted_value": [cvam],
        **{name: [value] for name, value in _OTHER_COLLATERAL.items()},
    }
    return pl.LazyFrame(data)


def _guarantees(*amounts: float) -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "beneficiary_reference": ["EXP"] * len(amounts),
            "amount_covered": list(amounts),
            "guarantor": [f"G{i + 1}" for i in range(len(amounts))],
        }
    )


def _split(exposure: pl.LazyFrame, *amounts: float) -> tuple[pl.DataFrame, dict[str, Any]]:
    """(guarantor legs sorted by guarantor, the __REM leg)."""
    legs = _apply_guarantee_splits(_guarantees(*amounts), exposure).collect()
    rem = legs.filter(pl.col("exposure_reference").str.ends_with("__REM"))
    guarantor_legs = legs.filter(~pl.col("exposure_reference").str.ends_with("__REM")).sort(
        "guarantor_reference"
    )
    assert rem.height == 1, f"expected one __REM leg, got {rem.height}"
    assert guarantor_legs.height == len(amounts), "the split did not emit one leg per guarantor"
    return guarantor_legs, rem.row(0, named=True)


# =============================================================================
# Covered part sized on E*_100 (Art. 235(1)(a) with Art. 111(3) / 228(1))
# =============================================================================


@pytest.mark.parametrize(
    ("cvam", "covered", "uncovered"),
    [
        # cash 60, guarantee 40: E* 40 -> the guarantee covers all of it (boundary).
        pytest.param(60.0, 40.0, 0.0, id="at-the-boundary"),
        # cash 80, guarantee 40: E* 20 -> Eg = min(40, 20) = 20 (past the clamp).
        pytest.param(80.0, 20.0, 0.0, id="past-the-clamp"),
        # cash 30, guarantee 40: E* 70 -> Eg 40, uncovered 30 (short of the clamp).
        pytest.param(30.0, 40.0, 30.0, id="short-of-the-clamp"),
    ],
)
def test_sa_guarantee_covers_the_post_collateral_exposure(
    cvam: float, covered: float, uncovered: float
) -> None:
    """Eg = min(GA, E*_100); the obligor keeps E*_100 - Eg.

    Arrange: an SA loan of 100 whose FCCM collateral C_VAM reduces E* to
             100 - C_VAM, with a 40 guarantee.
    Act:     the guarantee split.
    Assert:  the guarantor leg's EAD and guaranteed_portion are Eg, the
             obligor leg's EAD is the rest of E*, and the guarantee amount the
             leg carries is the capped Eg.
    Pre-fix: the cover fraction 40/100 was applied to E*: 16 / 24 (60),
             8 / 12 (80), 28 / 42 (30).
    """
    # Arrange
    exposure = _exposure(cvam=cvam)

    # Act
    guarantor_legs, rem = _split(exposure, 40.0)

    # Assert
    leg = guarantor_legs.row(0, named=True)
    assert leg["guaranteed_portion"] == pytest.approx(covered, abs=1e-9)
    assert leg["ead_after_collateral"] == pytest.approx(covered, abs=1e-9)
    assert leg["guarantee_amount"] == pytest.approx(covered, abs=1e-9)
    assert leg["original_guarantee_amount"] == pytest.approx(40.0)
    assert rem["ead_after_collateral"] == pytest.approx(uncovered, abs=1e-9)
    assert rem["unguaranteed_portion"] == pytest.approx(uncovered, abs=1e-9)


@pytest.mark.parametrize(
    ("cvam", "guarantor_drawn"),
    [
        pytest.param(60.0, 40.0, id="at-the-boundary"),
        pytest.param(80.0, 20.0, id="past-the-clamp"),
        pytest.param(30.0, 40.0, id="short-of-the-clamp"),
    ],
)
def test_sa_collateral_sits_on_the_uncovered_leg(cvam: float, guarantor_drawn: float) -> None:
    """Each leg's own E* equals its EAD: the stock goes Eg / E to the guarantor leg
    and every collateral valuation carrier goes whole to __REM.

    Arrange: as above.
    Act:     the guarantee split.
    Assert:  guarantor leg drawn = Eg and no collateral; __REM drawn = 100 - Eg
             with all of every collateral carrier; and __REM's drawn less its
             C_VAM is its EAD (the per-leg E* tie C 07.00 col 0150 = col 0200).
    Pre-fix: both legs pro-rated by 40/100 — the guarantor leg carried 40% of the
             collateral against an EAD that already netted none of it.
    """
    # Arrange
    exposure = _exposure(cvam=cvam)

    # Act
    guarantor_legs, rem = _split(exposure, 40.0)

    # Assert
    leg = guarantor_legs.row(0, named=True)
    assert leg["drawn_amount"] == pytest.approx(guarantor_drawn, abs=1e-9)
    assert leg["ead_pre_crm"] == pytest.approx(guarantor_drawn, abs=1e-9)
    assert rem["drawn_amount"] == pytest.approx(_E - guarantor_drawn, abs=1e-9)
    assert leg["collateral_adjusted_value"] == pytest.approx(0.0, abs=1e-12)
    assert rem["collateral_adjusted_value"] == pytest.approx(cvam)
    for name, value in _OTHER_COLLATERAL.items():
        assert leg[name] == pytest.approx(0.0, abs=1e-12), f"{name} left on the guarantor leg"
        assert rem[name] == pytest.approx(value), f"{name} not whole on __REM"
    assert max(0.0, rem["drawn_amount"] - rem["collateral_adjusted_value"]) == pytest.approx(
        rem["ead_after_collateral"], abs=1e-9
    )
    assert leg["drawn_amount"] == pytest.approx(leg["ead_after_collateral"], abs=1e-9)


def test_sa_off_balance_sheet_guaranteed_ead_is_eg_times_ccf() -> None:
    """Off-balance-sheet: Eg is sized pre-CCF, the CCF is applied after.

    Arrange: an SA undrawn commitment, nominal 100 at a 50% CCF, cash 60
             (E*_100 = 40, EAD 20), guarantee 40.
    Act:     the guarantee split.
    Assert:  guaranteed EAD = Eg x CCF = 20; obligor EAD 0; nominal splits 40/60.
    Pre-fix: 0.4 x 20 = 8 guaranteed, 12 with the obligor.
    """
    # Arrange
    exposure = _exposure(cvam=60.0, drawn=0.0, nominal=100.0, ccf=0.5)

    # Act
    guarantor_legs, rem = _split(exposure, 40.0)

    # Assert
    leg = guarantor_legs.row(0, named=True)
    assert leg["guaranteed_portion"] == pytest.approx(20.0, abs=1e-9)
    assert rem["ead_after_collateral"] == pytest.approx(0.0, abs=1e-9)
    assert leg["nominal_amount"] == pytest.approx(40.0, abs=1e-9)
    assert rem["nominal_amount"] == pytest.approx(60.0, abs=1e-9)


def test_sa_two_guarantors_share_the_post_collateral_exposure() -> None:
    """Two guarantors, 30 each, on E* 40: the Art. 235 cap scales both to 20.

    Arrange: SA loan 100, cash 60, guarantees 30 + 30.
    Act:     the guarantee split.
    Assert:  each guarantor leg 20, __REM 0; the gross stock 20/20/60 and the
             collateral wholly on __REM.
    Pre-fix: each leg 0.3 x 40 = 12, __REM 16.
    """
    # Arrange
    exposure = _exposure(cvam=60.0)

    # Act
    guarantor_legs, rem = _split(exposure, 30.0, 30.0)

    # Assert
    assert guarantor_legs["guaranteed_portion"].to_list() == pytest.approx([20.0, 20.0])
    assert guarantor_legs["drawn_amount"].to_list() == pytest.approx([20.0, 20.0])
    assert guarantor_legs["collateral_adjusted_value"].to_list() == pytest.approx([0.0, 0.0])
    assert rem["ead_after_collateral"] == pytest.approx(0.0, abs=1e-9)
    assert rem["drawn_amount"] == pytest.approx(60.0)
    assert rem["collateral_adjusted_value"] == pytest.approx(60.0)


def test_sa_exposure_volatility_haircut_grosses_up_the_split_basis() -> None:
    """HE > 0: E*_100 = E(1 + HE) - C, and the guarantor leg's gross is Eg / (1 + HE).

    Arrange: SA exposure 100 lending a security with HE 10% (E' 110), cash 60
             (E* 50), guarantee 40.
    Act:     the guarantee split.
    Assert:  guaranteed EAD 40, obligor EAD 10; guarantor drawn 40/1.1 so its
             own E' is 40; __REM drawn x 1.1 - 60 = 10.
    """
    # Arrange
    exposure = _exposure(cvam=60.0, he=0.10)

    # Act
    guarantor_legs, rem = _split(exposure, 40.0)

    # Assert
    leg = guarantor_legs.row(0, named=True)
    assert leg["guaranteed_portion"] == pytest.approx(40.0, abs=1e-9)
    assert rem["ead_after_collateral"] == pytest.approx(10.0, abs=1e-9)
    assert leg["drawn_amount"] == pytest.approx(40.0 / 1.1, abs=1e-9)
    assert rem["drawn_amount"] * 1.1 - rem["collateral_adjusted_value"] == pytest.approx(
        10.0, abs=1e-9
    )


# =============================================================================
# Controls — paths the rule does not move
# =============================================================================


def test_sa_without_collateral_keeps_the_gross_split() -> None:
    """No recognised collateral: E* = E, so the split is the P1.218 one.

    Arrange: SA loan 100, no collateral, guarantee 40.
    Act:     the guarantee split.
    Assert:  40 / 60, and the gross stock 40 / 60.
    """
    # Arrange
    exposure = _exposure(cvam=0.0)

    # Act
    guarantor_legs, rem = _split(exposure, 40.0)

    # Assert
    leg = guarantor_legs.row(0, named=True)
    assert leg["guaranteed_portion"] == pytest.approx(40.0)
    assert rem["ead_after_collateral"] == pytest.approx(60.0)
    assert leg["drawn_amount"] == pytest.approx(40.0)


@pytest.mark.parametrize(
    "approach", [ApproachType.FIRB.value, ApproachType.AIRB.value, ApproachType.SLOTTING.value]
)
def test_irb_on_balance_sheet_split_is_unchanged(approach: str) -> None:
    """IRB / slotting: E is the Art. 166A-166D value, which collateral does not reduce.

    Arrange: an on-balance-sheet loan of 100 under ``approach`` (EAD stays 100),
             collateral 60, guarantee 40.
    Act:     the guarantee split.
    Assert:  40 / 60 of the EAD and the collateral pro-rated 24 / 36 as before.
    """
    # Arrange
    exposure = _exposure(approach=approach, cvam=60.0, ead_after_collateral=_E)

    # Act
    guarantor_legs, rem = _split(exposure, 40.0)

    # Assert
    leg = guarantor_legs.row(0, named=True)
    assert leg["guaranteed_portion"] == pytest.approx(40.0)
    assert rem["ead_after_collateral"] == pytest.approx(60.0)
    assert leg["collateral_adjusted_value"] == pytest.approx(24.0)
    assert rem["collateral_adjusted_value"] == pytest.approx(36.0)


@pytest.mark.parametrize("approach", [ApproachType.FIRB.value, ApproachType.SLOTTING.value])
def test_irb_off_balance_sheet_split_is_unchanged(approach: str) -> None:
    """IRB / slotting off-balance-sheet: cover sized on the CCF-100% gross E.

    The guard against building the new basis as ``.otherwise(ead_gross)``: on an
    off-balance-sheet IRB row that would put the post-CCF value in the cap.

    Arrange: nominal 100 at a 50% CCF (EAD 50), collateral 60, guarantee 40.
    Act:     the guarantee split.
    Assert:  guaranteed_portion = (40 / 100) x 50 = 20; collateral pro-rated 24 / 36.
    """
    # Arrange
    exposure = _exposure(
        approach=approach, cvam=60.0, drawn=0.0, nominal=100.0, ccf=0.5, ead_after_collateral=50.0
    )

    # Act
    guarantor_legs, rem = _split(exposure, 40.0)

    # Assert
    leg = guarantor_legs.row(0, named=True)
    assert leg["guaranteed_portion"] == pytest.approx(20.0)
    assert rem["ead_after_collateral"] == pytest.approx(30.0)
    assert leg["collateral_adjusted_value"] == pytest.approx(24.0)
    assert rem["collateral_adjusted_value"] == pytest.approx(36.0)
