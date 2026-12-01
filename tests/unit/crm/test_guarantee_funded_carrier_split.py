"""
P1.493 — the guarantee split keeps risk-weight-substituting funded protection off the guarantor legs.

Pipeline position:
    CRM (Simple-Method / Art. 232 values) -> apply_guarantees (_apply_guarantee_splits)
        -> SACalculator (apply_protection_order -> resize_to_funded_first)

The rule, both regimes: CRR / PS1/26 Art. 193(5) subdivides an SA exposure covered
by more than one form of credit risk mitigation into the parts each form covers,
and PS1/26 Art. 191A(2)(d) / 193(2) forbid double counting. The Art. 222
Simple-Method value and the Art. 232 life-insurance and third-party-deposit values
(and the Art. 200(1) ``ofcp_*`` amounts routed from them) are the OTHER form beside
a guarantee: none of them on a guarantor leg, all of them on ``__REM``. Before the
fix every leg carried the whole value, and the SA blend read it against that leg's
own exposure value.

Each guarantor leg also carries its cover under the funded-first subdivision as a
share of the cover the split gave it (``FUNDED_FIRST_COVER_SCALE_COL``): the
guarantees share min(GA, E - C) instead of min(GA, E). The SA stage decides per
guarantee whether it covers before or after the funded protection
(``engine/sa/rw_adjustments.py::_covers_after_funded_protection``);
``resize_to_funded_first`` shrinks the legs after it and moves what they give up to
``__REM``, conserving every carrier.

References:
    CRR Art. 193(5), 222(3), 232, 235(1)
    PS1/26 Art. 191A(2)(d), 193(2), (5), 222(3), 232, 235(1)
"""

from __future__ import annotations

from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.edges import FUNDED_FIRST_COVER_SCALE_COL
from rwa_calc.domain.enums import ApproachType
from rwa_calc.engine.crm.expressions import (
    FUNDED_SUBSTITUTION_CARRIERS,
    OTHER_FUNDED_PROTECTION_CARRIERS,
)
from rwa_calc.engine.crm.funded_first import (
    FUNDED_FIRST_UNSPLIT_COL,
    attach_funded_first_transfer,
    funded_first_value_column,
    resize_to_funded_first,
)
from rwa_calc.engine.crm.guarantees import _apply_guarantee_splits, _redistributed_carriers
from rwa_calc.engine.sa.rw_adjustments import _ORDER_GUARANTOR_RW, _covers_after_funded_protection

_E = 100.0

#: Distinct funded values per carrier (the ofcp amounts are routed from the Art. 232 pair).
_FUNDED: dict[str, float] = {
    "fcsm_collateral_value": 50.0,
    "life_ins_collateral_value": 20.0,
    "third_party_deposit_value": 10.0,
    "ofcp_lgd_cash_deposit": 0.0,
    "ofcp_lgd_life_insurance": 0.0,
    "ofcp_substitution_amount": 30.0,
}


def _exposure(*, approach: str = ApproachType.SA.value, funded: dict[str, float]) -> pl.LazyFrame:
    """One drawn exposure of 100, as the CRM stage hands it to the guarantee split."""
    data: dict[str, Any] = {
        "exposure_reference": ["EXP"],
        "parent_exposure_reference": ["EXP"],
        "counterparty_reference": ["CP"],
        "approach": [approach],
        "drawn_amount": [_E],
        "nominal_amount": [0.0],
        "ead_pre_crm": [_E],
        "ead_gross": [_E],
        "ead_for_crm": [_E],
        "ead_after_collateral": [_E],
        "collateral_adjusted_value": [0.0],
        **{name: [value] for name, value in funded.items()},
    }
    return pl.LazyFrame(data)


def _split(exposure: pl.LazyFrame, *amounts: float) -> tuple[pl.DataFrame, dict[str, Any]]:
    """(guarantor legs sorted by guarantor, the __REM leg)."""
    guarantees = pl.LazyFrame(
        {
            "beneficiary_reference": ["EXP"] * len(amounts),
            "amount_covered": list(amounts),
            "guarantor": [f"G{i + 1}" for i in range(len(amounts))],
        }
    )
    legs = _apply_guarantee_splits(guarantees, exposure).collect()
    rem = legs.filter(pl.col("exposure_reference").str.ends_with("__REM"))
    guarantor_legs = legs.filter(~pl.col("exposure_reference").str.ends_with("__REM")).sort(
        "guarantor_reference"
    )
    assert rem.height == 1, f"expected one __REM leg, got {rem.height}"
    assert guarantor_legs.height == len(amounts), "the split did not emit one leg per guarantor"
    return guarantor_legs, rem.row(0, named=True)


# =============================================================================
# The funded carriers: none on a guarantor leg, all on __REM, whatever the approach
# =============================================================================


@pytest.mark.parametrize(
    "approach", [ApproachType.SA.value, ApproachType.FIRB.value, ApproachType.AIRB.value]
)
@pytest.mark.parametrize("guarantees", [(40.0,), (30.0, 30.0)], ids=["one", "two"])
def test_every_funded_carrier_sits_on_the_remainder_only(
    approach: str, guarantees: tuple[float, ...]
) -> None:
    """Each funded carrier is conserved: zero on every guarantor leg, whole on __REM.

    Arrange: a 100 exposure carrying every funded carrier, under ``approach``.
    Act:     split it on one or two guarantees.
    Assert:  per carrier, the guarantor legs hold 0 and __REM the parent value.
             Pre-fix every leg held the parent value (fcsm 50 -> 100 / 150).
    """
    # Arrange
    exposure = _exposure(approach=approach, funded=_FUNDED)
    assert set(_FUNDED) == {*FUNDED_SUBSTITUTION_CARRIERS, *OTHER_FUNDED_PROTECTION_CARRIERS}

    # Act
    guarantor_legs, rem = _split(exposure, *guarantees)

    # Assert
    for carrier, value in _FUNDED.items():
        assert guarantor_legs[carrier].to_list() == pytest.approx([0.0] * len(guarantees))
        assert rem[carrier] == pytest.approx(value), f"{carrier}: __REM does not hold it whole"


def test_a_null_funded_carrier_stays_null_on_every_leg() -> None:
    """An absent valuation (null, e.g. the Simple-Method value on a Comprehensive run)
    is not turned into a zero: the split leaves null as null.
    """
    # Arrange
    exposure = _exposure(funded={"fcsm_collateral_value": 0.0}).with_columns(
        pl.lit(None, dtype=pl.Float64).alias("fcsm_collateral_value")
    )

    # Act
    guarantor_legs, rem = _split(exposure, 40.0)

    # Assert
    assert guarantor_legs["fcsm_collateral_value"].to_list() == [None]
    assert rem["fcsm_collateral_value"] is None


# =============================================================================
# The funded-first cover share each guarantor leg carries
# =============================================================================


@pytest.mark.parametrize(
    ("funded", "guarantees", "covered", "scales"),
    [
        # C 60 + GA 40 = E: the order does not matter.
        pytest.param(60.0, (40.0,), [40.0], [1.0], id="at-the-boundary"),
        # C 80 + GA 40 > E: funded-first cover min(40, 20) = 20 of the split's 40.
        pytest.param(80.0, (40.0,), [40.0], [0.5], id="past-the-clamp"),
        # C 30 + GA 40 < E: no overlap.
        pytest.param(30.0, (40.0,), [40.0], [1.0], id="short-of-the-clamp"),
        # C 100: the funded protection covers it all; the guarantee covers nothing.
        pytest.param(100.0, (40.0,), [40.0], [0.0], id="fully-funded"),
        # Two guarantees of 60 (capped pro-rata to 50 each); funded-first E - C = 40
        # shared 20 / 20.
        pytest.param(60.0, (60.0, 60.0), [50.0, 50.0], [0.4, 0.4], id="two-capped"),
    ],
)
def test_the_split_sizes_guarantee_first_and_records_the_funded_first_share(
    funded: float, guarantees: tuple[float, ...], covered: list[float], scales: list[float]
) -> None:
    """The guarantor legs keep the guarantee-first size; the scale gives the other.

    Arrange: a 100 SA exposure with ``funded`` Simple-Method value.
    Act:     split it on ``guarantees``.
    Assert:  each guarantor leg's EAD is min(GA, E) pro-rata (unchanged by the
             funded value), and its funded-first share is min(GA, E - C) pro-rata
             over that.
    """
    # Arrange
    exposure = _exposure(funded={"fcsm_collateral_value": funded})

    # Act
    guarantor_legs, rem = _split(exposure, *guarantees)

    # Assert
    assert guarantor_legs["ead_after_collateral"].to_list() == pytest.approx(covered)
    assert guarantor_legs[FUNDED_FIRST_COVER_SCALE_COL].to_list() == pytest.approx(scales)
    assert rem[FUNDED_FIRST_COVER_SCALE_COL] is None


@pytest.mark.parametrize("approach", [ApproachType.FIRB.value, ApproachType.AIRB.value])
def test_an_irb_row_has_no_funded_first_alternative(approach: str) -> None:
    """An IRB leg is sized on the IRB exposure value (Art. 235(1)(a)(ii)): scale 1.0.

    Arrange: a 100 IRB exposure with 80 of Simple-Method value and a 40 guarantee.
    Act:     split it.
    Assert:  the guarantor leg's funded-first share is 1.0.
    """
    # Arrange
    exposure = _exposure(approach=approach, funded={"fcsm_collateral_value": 80.0})

    # Act
    guarantor_legs, _rem = _split(exposure, 40.0)

    # Assert
    assert guarantor_legs[FUNDED_FIRST_COVER_SCALE_COL].to_list() == pytest.approx([1.0])


# =============================================================================
# resize_to_funded_first: the legs after the funded protection give cover to __REM
# =============================================================================


def _legs_for_resize() -> pl.LazyFrame:
    """Two parents split guarantee-first: P (two guarantor legs, k = 0.4) and Q (k = 0.5)."""
    rows: list[dict[str, Any]] = [
        # P: E 100, C 60, two guarantees of 60 -> legs 50 / 50, __REM 0; H = 40.
        _leg("P", "P__G_G1", 50.0, guaranteed=50.0, cover=50.0, scale=0.4, drawn=50.0),
        _leg("P", "P__G_G2", 50.0, guaranteed=50.0, cover=50.0, scale=0.4, drawn=50.0),
        _leg("P", "P__REM", 0.0, guaranteed=0.0, cover=0.0, scale=None, drawn=0.0, fcsm=60.0),
        # Q: E 100, C 80, one guarantee of 40 -> leg 40, __REM 60; H = 20.
        _leg("Q", "Q__G_G1", 40.0, guaranteed=40.0, cover=40.0, scale=0.5, drawn=40.0),
        _leg("Q", "Q__REM", 60.0, guaranteed=0.0, cover=0.0, scale=None, drawn=60.0, fcsm=80.0),
    ]
    return pl.LazyFrame(rows)


def _leg(
    parent: str,
    reference: str,
    ead: float,
    *,
    guaranteed: float,
    cover: float,
    scale: float | None,
    drawn: float,
    fcsm: float = 0.0,
    role: str | None = None,
) -> dict[str, Any]:
    return {
        "parent_exposure_reference": parent,
        "exposure_reference": reference,
        "ead_after_collateral": ead,
        "ead_final": ead,
        "guaranteed_portion": guaranteed,
        "unguaranteed_portion": ead - guaranteed,
        "guarantee_amount": cover,
        "original_guarantee_amount": 60.0 if parent == "P" and cover else 40.0 if cover else 0.0,
        "drawn_amount": drawn,
        "fcsm_collateral_value": fcsm,
        "guarantor_entity_type": "institution" if scale is not None else None,
        "re_split_role": role,
        FUNDED_FIRST_COVER_SCALE_COL: scale,
    }


def _resize(frame: pl.LazyFrame, after: pl.Expr) -> pl.DataFrame:
    attached, present = attach_funded_first_transfer(frame, present=frame.collect_schema().names())
    return resize_to_funded_first(attached, after, present=present).collect()


def _by_reference(frame: pl.DataFrame) -> dict[str, dict[str, Any]]:
    return {row["exposure_reference"]: row for row in frame.iter_rows(named=True)}


def _assert_parent_totals_conserved(before: pl.DataFrame, after: pl.DataFrame) -> None:
    """Every carrier the split sized per leg sums to the same per parent; and covered +
    uncovered EAD too (a leg's covered EAD arrives on __REM as uncovered)."""
    carriers = [
        name
        for name in _redistributed_carriers()
        if name in before.columns
        and name not in ("guaranteed_portion", "unguaranteed_portion", "guarantee_amount")
    ]
    for parent in before["parent_exposure_reference"].unique().to_list():
        old = before.filter(pl.col("parent_exposure_reference") == parent)
        new = after.filter(pl.col("parent_exposure_reference") == parent)
        for name in carriers:
            assert new[name].sum() == pytest.approx(old[name].sum()), f"{parent} {name}"
        portions = ("guaranteed_portion", "unguaranteed_portion")
        old_split = sum(old[name].sum() for name in portions)
        assert sum(new[name].sum() for name in portions) == pytest.approx(old_split), parent


def test_resize_moves_what_the_guarantor_legs_give_up_onto_the_remainder() -> None:
    """Every leg after the funded protection: they share H; __REM takes the rest as uncovered.

    Arrange: two parents split guarantee-first (P: legs 50 / 50, H 40; Q: 40, H 20).
    Act:     place both of P's legs after its funded protection, none of Q's.
    Assert:  P's legs hold 20 / 20 and its __REM 60 (all uncovered); the released
             cover is not moved; the funded value and every total are unchanged;
             Q is untouched; the resize's own scratch is dropped.
    """
    # Arrange
    legs = _legs_for_resize()
    before = legs.collect()

    # Act
    after = _resize(legs, pl.col("parent_exposure_reference") == "P")

    # Assert
    by_ref = _by_reference(after)
    for leg in ("P__G_G1", "P__G_G2"):
        assert by_ref[leg]["ead_final"] == pytest.approx(20.0)
        assert by_ref[leg]["guaranteed_portion"] == pytest.approx(20.0)
        assert by_ref[leg]["guarantee_amount"] == pytest.approx(20.0)
        assert by_ref[leg]["drawn_amount"] == pytest.approx(20.0)
        assert by_ref[leg][FUNDED_FIRST_COVER_SCALE_COL] == pytest.approx(1.0)
    assert by_ref["P__REM"]["ead_final"] == pytest.approx(60.0)
    assert by_ref["P__REM"]["unguaranteed_portion"] == pytest.approx(60.0)
    assert by_ref["P__REM"]["guaranteed_portion"] == pytest.approx(0.0)
    assert by_ref["P__REM"]["guarantee_amount"] == pytest.approx(0.0)
    assert by_ref["P__REM"]["fcsm_collateral_value"] == pytest.approx(60.0)
    _assert_parent_totals_conserved(before, after)
    assert by_ref["Q__G_G1"]["ead_final"] == pytest.approx(40.0)
    assert by_ref["Q__REM"]["ead_final"] == pytest.approx(60.0)
    assert not [name for name in after.columns if name in ("_ff_leg_scale", "_ff_remainder_gain")]


def test_a_guarantee_before_the_funded_protection_keeps_its_cover() -> None:
    """Per leg: G1 covers before the funded protection, G2 after it.

    Arrange: P (E 100, C 60, legs 50 / 50, H 40).
    Act:     place only G2 after the funded protection.
    Assert:  G1 keeps 50; the funded value covers the other 50 on __REM, so G2
             keeps clip(H - 50, 0, 50) = 0. An every-leg order would leave 20 / 20
             (the multi-guarantor stranding the per-leg order removes).
    """
    # Arrange
    legs = _legs_for_resize()
    before = legs.collect()

    # Act
    after = _resize(legs, pl.col("exposure_reference") == "P__G_G2")

    # Assert
    by_ref = _by_reference(after)
    assert by_ref["P__G_G1"]["ead_final"] == pytest.approx(50.0)
    assert by_ref["P__G_G1"]["guarantee_amount"] == pytest.approx(50.0)
    assert by_ref["P__G_G2"]["ead_final"] == pytest.approx(0.0)
    assert by_ref["P__G_G2"]["guarantee_amount"] == pytest.approx(0.0)
    assert by_ref["P__REM"]["ead_final"] == pytest.approx(50.0)
    assert by_ref["P__REM"]["unguaranteed_portion"] == pytest.approx(50.0)
    _assert_parent_totals_conserved(before, after)


def test_the_split_and_the_resize_conserve_every_carrier_on_a_commitment() -> None:
    """Unequal legs of an off-balance-sheet item: every carrier is conserved per parent.

    Arrange: a commitment, drawn 60 and undrawn 40 (E 100 at CCF 100%, EAD 80 after
             the CCF), with 50 of Simple-Method value and guarantees of 30 and 70
             (legs 24 / 56 of EAD; H = 50).
    Act:     split it, then place only the 70 guarantee after the funded protection.
    Assert:  the 30 leg keeps its cover; the 70 leg keeps clip(50 - 30, 0, 70) = 20
             of cover and 20 / 70 of every carrier; __REM gains the 50 given up as
             50 / 100 of each carrier's guarantor-leg total; every total conserved.
    """
    # Arrange
    exposure = _exposure(funded={"fcsm_collateral_value": 50.0}).with_columns(
        pl.lit(60.0).alias("drawn_amount"),
        pl.lit(40.0).alias("undrawn_amount"),
        pl.lit(40.0).alias("nominal_amount"),
        pl.lit(80.0).alias("ead_after_collateral"),
    )
    guarantor_legs, rem = _split(exposure, 30.0, 70.0)
    # The CRM exit copies each leg's ead_after_collateral into ead_final.
    split = pl.concat(
        [guarantor_legs, pl.DataFrame([rem], schema=guarantor_legs.schema)], how="vertical"
    ).with_columns(
        pl.lit("institution").alias("guarantor_entity_type"),
        pl.col("ead_after_collateral").alias("ead_final"),
    )
    before = split

    # Act
    after = _resize(split.lazy(), pl.col("guarantor_reference") == "G2")

    # Assert
    by_ref = _by_reference(after)
    assert by_ref["EXP__G_G1"]["guarantee_amount"] == pytest.approx(30.0)
    assert by_ref["EXP__G_G1"]["ead_final"] == pytest.approx(24.0)
    assert by_ref["EXP__G_G2"]["guarantee_amount"] == pytest.approx(20.0)
    assert by_ref["EXP__G_G2"]["ead_final"] == pytest.approx(56.0 * 20.0 / 70.0)
    assert by_ref["EXP__G_G2"]["drawn_amount"] == pytest.approx(42.0 * 20.0 / 70.0)
    assert by_ref["EXP__REM"]["ead_final"] == pytest.approx(80.0 * 50.0 / 100.0)
    assert by_ref["EXP__REM"]["drawn_amount"] == pytest.approx(60.0 * 50.0 / 100.0)
    _assert_parent_totals_conserved(before, after)


def test_an_exposure_the_re_splitter_divided_is_not_resized() -> None:
    """A split exposure's remainders are __REM_sec / __REM_res: nothing may move.

    Arrange: P split by the real-estate splitter into secured / residual parts
             (each leg halved; k 0.4).
    Act:     place every guarantor leg after the funded protection.
    Assert:  no carrier moves on any leg — were the legs shrunk, __REM_sec /
             __REM_res would receive nothing and the exposure would lose EAD.
    """
    # Arrange
    rows = [
        _leg(
            "P",
            f"P__G_G{i}_{part}",
            25.0,
            guaranteed=25.0,
            cover=25.0,
            scale=0.4,
            drawn=25.0,
            role=role,
        )
        for i in (1, 2)
        for part, role in (("sec", "secured"), ("res", "residual"))
    ] + [
        _leg(
            "P",
            f"P__REM_{part}",
            0.0,
            guaranteed=0.0,
            cover=0.0,
            scale=None,
            drawn=0.0,
            fcsm=30.0,
            role=role,
        )
        for part, role in (("sec", "secured"), ("res", "residual"))
    ]
    frame = pl.LazyFrame(rows)
    before = frame.collect().sort("exposure_reference")

    # Act
    after = _resize(frame, pl.lit(True)).sort("exposure_reference")

    # Assert
    for name in ("ead_final", "guarantee_amount", "drawn_amount", "unguaranteed_portion"):
        assert after[name].to_list() == pytest.approx(before[name].to_list()), name
    assert after[FUNDED_FIRST_UNSPLIT_COL].to_list() == [False] * len(rows)


def test_the_transfer_reaches_only_exposures_with_an_overlap() -> None:
    """Only an exposure with a guarantor leg below k = 1 gets the scratch columns.

    Arrange: P (k 0.4) and Q (k 0.5) overlap; R is a guaranteed exposure with k 1.
    Act:     attach the totals the order needs.
    Assert:  P's and Q's legs carry the exposure's funded value, its cover and
             headroom and each carrier's guarantor-leg total; R's carry nulls.
    """
    # Arrange
    rows = [
        *_legs_for_resize().collect().iter_rows(named=True),
        _leg("R", "R__G_G1", 40.0, guaranteed=40.0, cover=40.0, scale=1.0, drawn=40.0),
        _leg("R", "R__REM", 60.0, guaranteed=0.0, cover=0.0, scale=None, drawn=60.0, fcsm=30.0),
    ]
    frame = pl.LazyFrame(rows)

    # Act
    attached, present = attach_funded_first_transfer(frame, present=frame.collect_schema().names())
    result = attached.collect()

    # Assert
    by_ref = _by_reference(result)
    assert by_ref["P__G_G1"]["_ff_funded_fcsm_collateral_value"] == pytest.approx(60.0)
    assert by_ref["P__REM"]["_ff_cover"] == pytest.approx(100.0)
    assert by_ref["P__REM"]["_ff_headroom"] == pytest.approx(40.0)
    assert by_ref["Q__REM"]["_ff_legs_ead_final"] == pytest.approx(40.0)
    assert by_ref["P__REM"]["_ff_legs_unguaranteed_portion"] == pytest.approx(100.0)
    assert by_ref["R__G_G1"]["_ff_funded_fcsm_collateral_value"] is None
    assert by_ref["R__G_G1"][FUNDED_FIRST_UNSPLIT_COL] is None
    assert "_ff_legs_ead_final" in present


# =============================================================================
# The order choice: which guarantor legs cover after the funded protection
# =============================================================================


def _order_rows(funded: float | None, guarantor_rw: float | None) -> pl.DataFrame:
    """P: one guarantor leg and __REM; obligor 100%, Simple-Method collateral at 0%."""

    def row(reference: str, rw: float | None) -> dict[str, Any]:
        return {
            "parent_exposure_reference": "P",
            "exposure_reference": reference,
            "risk_weight": 1.0,
            _ORDER_GUARANTOR_RW: rw,
            "fcsm_collateral_rw": 0.0,
            funded_first_value_column("fcsm_collateral_value"): funded,
        }

    return pl.DataFrame(
        [row("P__G_G1", guarantor_rw), row("P__REM", None)],
        schema_overrides={
            _ORDER_GUARANTOR_RW: pl.Float64,
            funded_first_value_column("fcsm_collateral_value"): pl.Float64,
        },
    )


@pytest.mark.parametrize(
    ("funded", "guarantor_rw", "expected"),
    [
        # c 0% below g 50%: the guarantee covers after the cash.
        pytest.param(60.0, 0.5, [True, False], id="g-above-c"),
        # A declined guarantee (g >= r) at the obligor's 100%: after the cash.
        pytest.param(60.0, 1.5, [True, False], id="declined-guarantee"),
        # A tie covers before.
        pytest.param(60.0, 0.0, [False, False], id="tie"),
        # No funded value to weigh (0 or not joined): nothing covers after it. The
        # window sum alone would read 0 <= 0 as "funded first" on such an exposure.
        pytest.param(0.0, 0.5, [False, False], id="zero-funded"),
        pytest.param(None, 0.5, [False, False], id="not-in-play"),
    ],
)
def test_a_guarantee_covers_after_the_funded_protection_only_above_its_weight(
    funded: float | None, guarantor_rw: float | None, expected: list[bool]
) -> None:
    """The choice is never null and is True only on a guarantor leg weighted above c.

    Arrange: a guarantor leg and __REM, obligor 100%, funded value ``funded`` at 0%.
    Act:     evaluate the order predicate.
    Assert:  ``expected`` per row (guarantor leg, __REM), with no null.
    """
    # Arrange
    frame = _order_rows(funded, guarantor_rw)

    # Act
    chosen = frame.select(
        _covers_after_funded_protection(
            frame.columns,
            simple_method=True,
            decline_simple_method=True,
            funded_value=funded_first_value_column,
        ).alias("after")
    )["after"]

    # Assert
    assert chosen.null_count() == 0
    assert chosen.to_list() == expected
