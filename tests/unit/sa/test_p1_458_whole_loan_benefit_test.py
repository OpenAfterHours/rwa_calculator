"""
P1.458 — one guarantee benefit test per real-estate-split exposure, not one per part.

Pipeline position:
    CRMProcessor (guarantee legs) -> RealEstateSplitter (secured / residual parts)
        -> SA ``apply_guarantee_substitution`` (benefit test, blend)

What this pins. The RE splitter turns every leg of a guaranteed exposure into a
property-secured part and a residual part, each at its own weight. A guarantor
whose weight sits between the two used to be declined on the secured part and
recognised on the residual one. PS1/26 Art. 235(1) prices the WHOLE exposure:

- (a) "The covered part shall be the portion of the exposure that is in scope of
  the unfunded credit protection. The size of this part prior to the application
  of any applicable conversion factors, Eg, shall equal min{GA, E}";
- (b) "The uncovered part shall be the remainder of the exposure ... rn = the risk
  weight of the exposure calculated as if there were no unfunded credit
  protection";
- (c) the weight of the exposure in its entirety is ``(En rn + Eg rg) / E``.

So the guarantee is recognised (rg < rn, rn the whole exposure's blended weight)
or disregarded (PS1/26 Art. 193(2A); CRR Art. 193(1) makes the decline mandatory
when recognition would not lower the RWEA) as a whole. The covered amount is
spread over the RE parts in proportion to their sizes — the engine's reading of
"the portion of the exposure that is in scope" (Art. 235(1)(a) does not say which
part); with that allocation the uncovered parts, each at its own weight, sum to
exactly ``En rn``. The frames below are built that way: every leg split 50 / 50
(CRR Art. 125, 80% x 625 = 500 of E 1,000), each part carrying its leg's share —
except the unequal splits of ``test_rn_weights_each_part_by_its_exposure_value``,
where the EAD-weighted rn and a plain mean of the parts' weights fall on opposite
sides of rg.

Frames are hand-built SA legs (``tests/unit/crm/test_p1_396_ccp_guarantor.py``
shows the minimal column set the substitution step needs).

References:
- PS1/26 Art. 235(1)(a)-(c); CRR Art. 235(1)
- PS1/26 CRM (CRR) Part Art. 193(2A); CRR Art. 193(1)
- CRR Art. 125; PS1/26 Art. 124F (the secured / residual split)
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.sa.rw_adjustments import apply_guarantee_substitution

_PARENT = "L1"
_E = 1_000.0
_SECURED_RW = 0.35
_RESIDUAL_RW = 1.50
#: rn for a 50 / 50 split: (500 x 35% + 500 x 150%) / 1,000.
_RN = 0.925
#: Corporate CQS 3 (CRR / PS1/26 Art. 122 Table 5 / 6): CRR 100% >= rn 92.5%, so
#: declined; Basel 3.1 75% < rn, so recognised.
_RG = {"crr": 1.00, "b31": 0.75}


def _config(regime: str) -> CalculationConfig:
    if regime == "crr":
        return CalculationConfig.crr(
            reporting_date=date(2026, 6, 30), permission_mode=PermissionMode.STANDARDISED
        )
    return CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 30), permission_mode=PermissionMode.STANDARDISED
    )


def _part(leg: str, role: str | None, ead: float, *, covered: bool, cqs: int = 3) -> dict:
    """One RE part of one leg: covered parts carry the corporate guarantor's terms."""
    rw = _SECURED_RW if role == "secured" else _RESIDUAL_RW
    suffix = {"secured": "_sec", "residual": "_res", None: ""}[role]
    return {
        "parent_exposure_reference": _PARENT,
        "exposure_reference": f"{_PARENT}{leg}{suffix}",
        "re_split_role": role,
        "ead_final": ead,
        "risk_weight": rw,
        "guaranteed_portion": ead if covered else 0.0,
        "unguaranteed_portion": 0.0 if covered else ead,
        "guarantor_entity_type": "corporate" if covered else "",
        "guarantor_exposure_class": "corporate" if covered else None,
        "guarantor_cqs": cqs if covered else None,
        "guarantor_country_code": "GB" if covered else None,
        "guarantor_scra_grade": None,
        "currency": "GBP",
    }


def _exposure(covered: float) -> list[dict]:
    """E 1,000 split 50 / 50; ``covered`` of it on the guarantor leg, the rest retained."""
    retained = _E - covered
    return [
        _part("__G_G3", "secured", covered / 2, covered=True),
        _part("__G_G3", "residual", covered / 2, covered=True),
        _part("__REM", "secured", retained / 2, covered=False),
        _part("__REM", "residual", retained / 2, covered=False),
    ]


def _substitute(rows: list[dict], regime: str) -> pl.DataFrame:
    frame = pl.LazyFrame(rows, schema_overrides={"guarantor_cqs": pl.Int8})
    return apply_guarantee_substitution(frame, _config(regime)).collect()


def _rwea(result: pl.DataFrame) -> float:
    return float((result["ead_final"] * result["risk_weight"]).sum())


@pytest.mark.parametrize(
    ("regime", "covered", "expected"),
    [
        # Declined as a whole: every part at its own weight, the unprotected 925.
        pytest.param("crr", _E, 925.0, id="crr-full-declined"),
        pytest.param("crr", 400.0, 925.0, id="crr-partial-declined"),
        # Recognised as a whole: Eg x rg + En x rn.
        pytest.param("b31", _E, _E * 0.75, id="b31-full-recognised"),
        pytest.param("b31", 400.0, 400.0 * 0.75 + 600.0 * _RN, id="b31-partial-recognised"),
    ],
)
def test_rwea_is_the_whole_exposure_article_235_blend(
    regime: str, covered: float, expected: float
) -> None:
    """Art. 235(1)(c) on the whole exposure: ``Eg rg + En rn``, or ``E rn`` when declined.

    A test per part fails each case on its own: it declines the secured parts and
    accepts the residual ones (rg is between 35% and 150% in both regimes). Full
    cover: CRR 500 x 35% + 500 x 100% = 675, Basel 3.1 500 x 35% + 500 x 75% = 550.
    Cover 400: CRR 70 + 200 + 105 + 450 = 825, Basel 3.1 70 + 150 + 105 + 450 = 775.
    """
    # Arrange
    rows = _exposure(covered)

    # Act
    result = _substitute(rows, regime)

    # Assert
    assert result.filter(pl.col("guaranteed_portion") > 0)["guarantor_rw"].to_list() == (
        pytest.approx([_RG[regime]] * 2)
    ), "adequacy: rg must sit between the two parts' weights"
    assert _rwea(result) == pytest.approx(expected, rel=1e-12)


@pytest.mark.parametrize(("regime", "recognised"), [("crr", False), ("b31", True)])
@pytest.mark.parametrize("covered", [_E, 400.0])
def test_every_part_of_the_guarantor_leg_takes_one_decision(
    regime: str, recognised: bool, covered: float
) -> None:
    """Both parts of the covered leg are recognised, or both declined — never one each."""
    # Arrange
    rows = _exposure(covered)

    # Act
    result = _substitute(rows, regime)

    # Assert
    covered_parts = result.filter(pl.col("guaranteed_portion") > 0)
    assert covered_parts.height == 2
    assert covered_parts["is_guarantee_beneficial"].to_list() == [recognised, recognised]
    expected_rw = [_RG[regime]] * 2 if recognised else [_SECURED_RW, _RESIDUAL_RW]
    assert covered_parts["risk_weight"].to_list() == pytest.approx(expected_rw)


@pytest.mark.parametrize(
    ("regime", "secured", "cqs", "rg", "recognised", "expected"),
    [
        # Secured 250 / residual 750: rn = (87.5 + 1,125) / 1,000 = 121.25%; plain
        # mean 92.5%. Corporate CQS 4 is 100% in both regimes: recognised,
        # 1,000 x 100%; a plain-mean rn declines it, 1,212.5.
        pytest.param("crr", 250.0, 4, 1.00, True, 1_000.0, id="crr-low-ltv-recognised"),
        pytest.param("b31", 250.0, 4, 1.00, True, 1_000.0, id="b31-low-ltv-recognised"),
        # Secured 750 / residual 250: rn = (262.5 + 375) / 1,000 = 63.75%; plain mean
        # 92.5%. Basel 3.1 corporate CQS 3 is 75%: declined, the unprotected 637.5; a
        # plain-mean rn recognises it, 750.
        pytest.param("b31", 750.0, 3, 0.75, False, 637.5, id="b31-high-ltv-declined"),
    ],
)
def test_rn_weights_each_part_by_its_exposure_value(
    regime: str, secured: float, cqs: int, rg: float, recognised: bool, expected: float
) -> None:
    """rn is the EAD-weighted weight of the parts, not the plain mean of their weights.

    PS1/26 Art. 235(1)(b): "the risk weight of the exposure", so each part counts
    by its size. Each case is chosen so the plain mean (92.5%) and the weighted rn
    fall on opposite sides of the guarantor's weight. A per-part test fails them
    too: low LTV 250 x 35% + 750 x 100% = 837.5; high LTV 750 x 35% + 250 x 75% =
    450.
    """
    # Arrange
    rows = [
        _part("__G_G4", "secured", secured, covered=True, cqs=cqs),
        _part("__G_G4", "residual", _E - secured, covered=True, cqs=cqs),
    ]

    # Act
    result = _substitute(rows, regime)

    # Assert
    assert result["guarantor_rw"].to_list() == pytest.approx([rg, rg]), "adequacy: rg"
    assert result["is_guarantee_beneficial"].to_list() == [recognised, recognised]
    assert _rwea(result) == pytest.approx(expected, rel=1e-12)


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_an_unsplit_exposure_keeps_the_per_row_test(regime: str) -> None:
    """No ``re_split_role``: each leg is compared with its own pre-CRM weight, as before.

    A 150% obligor, one leg covered by the corporate CQS 3 guarantor: recognised in
    both regimes (100% / 75% < 150%), whatever the retained leg carries.
    """
    # Arrange
    rows = [
        {**_part("__G_G3", None, 400.0, covered=True), "risk_weight": _RESIDUAL_RW},
        {**_part("__REM", None, 600.0, covered=False), "risk_weight": _RESIDUAL_RW},
    ]

    # Act
    result = _substitute(rows, regime)

    # Assert
    leg = result.filter(pl.col("guaranteed_portion") > 0).row(0, named=True)
    assert leg["is_guarantee_beneficial"]
    assert leg["risk_weight"] == pytest.approx(_RG[regime])
    assert _rwea(result) == pytest.approx(400.0 * _RG[regime] + 600.0 * _RESIDUAL_RW)
