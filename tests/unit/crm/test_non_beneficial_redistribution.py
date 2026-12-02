"""
Unit tests for redistribute_non_beneficial() — re-sizing a multi-guarantor exposure's legs.

When one exposure carries several guarantees and some are declined (an Art. 201
rejection with no guarantor risk weight, or a weight no lower than the obligor's),
the beneficial guarantors absorb the declined share, lowest ``guarantor_rw`` first,
each up to its UNUSED protection (``original_guarantee_amount - guarantee_amount``,
both on the CCF=100% basis). Every touched leg is re-sized on every money carrier
by ``new share / old share``; the unabsorbed part of a declined share stays on its
own leg; remainder legs are not touched; and a share is only absorbed inside its
own real-estate part (``re_split_role``), never across the secured / residual split.
The SA benefit test that sets ``is_guarantee_beneficial`` is one test per exposure
(``engine/sa/rw_adjustments.py``, P1.458), so every part of a guarantor's leg
carries the same flag; the RE frames below are built that way.

The frames below are built the way ``engine/crm/guarantees.py::_apply_guarantee_splits``
builds legs: a guarantor leg's ``guarantee_amount`` is its pro-rated cover on the
CCF=100% basis, its ``ead_after_collateral`` / ``guaranteed_portion`` / ``ead_final``
the post-CCF covered EAD, and its stock columns the parent's times the cover
fraction. Spare protection exists only when the cover pro-rated to fit E (total
cover above E), and then the remainder is 0 — every frame below respects that.
RE-split legs carry the guarantor leg's ``guarantee_amount`` and
``original_guarantee_amount`` pro-rated by the leg's EAD share, as
``engine/re_split/carriers.py`` allocates them. The previous version of this file
carried no ``ead_final`` and no basis column, so it passed straight through the
defect P1.458 fixed (the covered amount moved, the EAD the RWEA is computed on did
not).

References:
    CRR Art. 193(1): no higher RWEA or EL than the unprotected exposure
    PS1/26 CRM (CRR) Part Art. 193(2A): an institution may disregard any item of
        credit protection
    CRR / PS1/26 Art. 235(1): covered part min(GA, E) at the CCF=100% basis; the
        covered and uncovered parts sum to E
    GitHub issue #239: Multiple guarantors — some not beneficial
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.engine.crm.guarantees import (
    UNAPPLIED_REDISTRIBUTION_SCALE,
    redistribute_non_beneficial,
)

_PARENT = "EXP001"
_BASIS = 1_000.0


def _leg(
    ref: str,
    *,
    cover: float,
    original: float,
    rw: float | None,
    beneficial: bool,
    ead_per_cover: float = 1.0,
    **extra: object,
) -> dict:
    """One guarantor leg: ``cover`` of the CCF=100% basis, ``ead_per_cover`` its post-CCF rate."""
    ead = cover * ead_per_cover
    return {
        "parent_exposure_reference": _PARENT,
        "exposure_reference": f"{_PARENT}__G_{ref}",
        "is_guarantee_beneficial": beneficial,
        "guarantor_rw": rw,
        "guarantee_amount": cover,
        "original_guarantee_amount": original,
        "guaranteed_portion": ead,
        "unguaranteed_portion": 0.0,
        "ead_after_collateral": ead,
        "ead_final": ead,
        "nominal_amount": cover,
        "ead_pre_crm": ead,
        "ead_for_crm": _BASIS,
        **extra,
    }


def _remainder(
    cover: float, *, ead_per_cover: float = 1.0, suffix: str = "__REM", **extra: object
) -> dict:
    """The borrower-retained leg: no cover, ``cover`` of the basis uncovered."""
    ead = cover * ead_per_cover
    return {
        "parent_exposure_reference": _PARENT,
        "exposure_reference": f"{_PARENT}{suffix}",
        "is_guarantee_beneficial": False,
        "guarantor_rw": None,
        "guarantee_amount": 0.0,
        "original_guarantee_amount": 0.0,
        "guaranteed_portion": 0.0,
        "unguaranteed_portion": ead,
        "ead_after_collateral": ead,
        "ead_final": ead,
        "nominal_amount": cover,
        "ead_pre_crm": ead,
        "ead_for_crm": _BASIS,
        **extra,
    }


def _run(
    rows: list[dict],
    *,
    extra_carriers: tuple[str, ...] = (),
    carrier_scope: pl.Expr | None = None,
) -> pl.DataFrame:
    frame = pl.LazyFrame(rows)
    return redistribute_non_beneficial(
        frame, extra_carriers=extra_carriers, carrier_scope=carrier_scope
    ).collect()


def _row(result: pl.DataFrame, suffix: str) -> dict:
    rows = result.filter(pl.col("exposure_reference") == f"{_PARENT}{suffix}")
    assert rows.height == 1, f"no single {suffix} leg in {result['exposure_reference'].to_list()}"
    return rows.row(0, named=True)


def _half_and_whole(
    *, a_rate: float = 1.0, b_rate: float = 1.0, **extra: dict[str, object]
) -> list[dict]:
    """E 1,000; A (50%) covers 500, B (rejected) 1,000 — pro-rated by 2/3 to fit E."""
    return [
        _leg(
            "A", cover=_BASIS / 3, original=500.0, rw=0.5, beneficial=True,
            ead_per_cover=a_rate, **extra.get("A", {}),
        ),
        _leg(
            "B", cover=2 * _BASIS / 3, original=1_000.0, rw=None, beneficial=False,
            ead_per_cover=b_rate, **extra.get("B", {}),
        ),
        _remainder(0.0, ead_per_cover=b_rate, **extra.get("REM", {})),
    ]  # fmt: skip


class TestRedistributeNonBeneficial:
    """The declined share is absorbed on the basis, and every leg is re-sized with its share."""

    def test_absorbing_and_declined_legs_are_resized_on_every_carrier(self) -> None:
        """A absorbs 166.67 of B's share: both legs end at 500 on every carrier."""
        # Arrange
        rows = _half_and_whole()

        # Act
        result = _run(rows)

        # Assert
        a, b, rem = _row(result, "__G_A"), _row(result, "__G_B"), _row(result, "__REM")
        for column in (
            "ead_final",
            "ead_after_collateral",
            "guaranteed_portion",
            "guarantee_amount",
            "nominal_amount",
            "ead_pre_crm",
        ):
            assert (a[column], b[column]) == pytest.approx((500.0, 500.0)), column
        assert rem["ead_final"] == pytest.approx(0.0)
        assert result["ead_final"].sum() == pytest.approx(_BASIS)
        assert result["nominal_amount"].sum() == pytest.approx(_BASIS)

    def test_spare_cover_is_measured_on_the_ccf_100_basis(self) -> None:
        """50% CCF: A's spare is 500 - 333.33 of basis, not 500 - 166.67 of post-CCF EAD."""
        # Arrange
        rows = _half_and_whole(a_rate=0.5, b_rate=0.5)

        # Act
        result = _run(rows)

        # Assert: 500 of basis each -> 250 of EAD each, total EAD still 500.
        a, b = _row(result, "__G_A"), _row(result, "__G_B")
        assert (a["ead_final"], b["ead_final"]) == pytest.approx((250.0, 250.0))
        assert (a["guaranteed_portion"], b["guaranteed_portion"]) == pytest.approx((250.0, 250.0))
        assert result["ead_final"].sum() == pytest.approx(500.0)

    def test_no_spare_cover_moves_nothing(self) -> None:
        """Cover below E: A has used all of its protection, so B's share stays where it is."""
        # Arrange: 50% CCF; A 200 and B 200 both whole; 600 uncovered.
        rows = [
            _leg("A", cover=200.0, original=200.0, rw=0.5, beneficial=True, ead_per_cover=0.5),
            _leg("B", cover=200.0, original=200.0, rw=None, beneficial=False, ead_per_cover=0.5),
            _remainder(600.0, ead_per_cover=0.5),
        ]

        # Act
        result = _run(rows)

        # Assert
        a, b, rem = _row(result, "__G_A"), _row(result, "__G_B"), _row(result, "__REM")
        assert (a["ead_final"], b["ead_final"], rem["ead_final"]) == pytest.approx(
            (100.0, 100.0, 300.0)
        )
        assert a["guaranteed_portion"] == pytest.approx(a["ead_final"])

    def test_greedy_fills_lowest_rw_first(self) -> None:
        """C (20%) absorbs the whole declined share before A (50%); B's leg is emptied."""
        # Arrange: C, A, B each 800, pro-rated by 1/2.4 to 333.33.
        third = _BASIS / 3
        rows = [
            _leg("A", cover=third, original=800.0, rw=0.5, beneficial=True),
            _leg("C", cover=third, original=800.0, rw=0.2, beneficial=True),
            _leg("B", cover=third, original=800.0, rw=None, beneficial=False),
            _remainder(0.0),
        ]

        # Act
        result = _run(rows)

        # Assert
        c, a, b = _row(result, "__G_C"), _row(result, "__G_A"), _row(result, "__G_B")
        assert c["ead_final"] == pytest.approx(2 * third)
        assert a["ead_final"] == pytest.approx(third)
        assert b["ead_final"] == pytest.approx(0.0)
        assert b["nominal_amount"] == pytest.approx(0.0)

    def test_unabsorbed_part_of_the_declined_share_stays_on_its_leg(self) -> None:
        """A has 33.33 spare against B's 833.33: A grows to its full 200, B keeps 800."""
        # Arrange: A 200 (20%) + B 1,000 (no better than the obligor), pro-rated by
        # 1/1.2 to fit E: A 166.67, B 833.33, remainder 0.
        rows = [
            _leg("A", cover=_BASIS / 6, original=200.0, rw=0.2, beneficial=True),
            _leg("B", cover=5 * _BASIS / 6, original=1_000.0, rw=1.0, beneficial=False),
            _remainder(0.0),
        ]

        # Act
        result = _run(rows)

        # Assert
        a, b = _row(result, "__G_A"), _row(result, "__G_B")
        assert a["ead_final"] == pytest.approx(200.0)
        assert b["ead_final"] == pytest.approx(800.0)
        assert b["guaranteed_portion"] == pytest.approx(800.0)
        assert result["ead_final"].sum() == pytest.approx(_BASIS)

    def test_each_leg_keeps_its_own_ead_per_unit_of_cover(self) -> None:
        """IRB commitment: A (SA guarantor) carries the SA CCF 50%, B the IRB CCF 75%."""
        # Arrange
        rows = _half_and_whole(a_rate=0.5, b_rate=0.75)

        # Act
        result = _run(rows)

        # Assert: 500 of basis each, each at its own rate.
        assert _row(result, "__G_A")["ead_final"] == pytest.approx(500.0 * 0.5)
        assert _row(result, "__G_B")["ead_final"] == pytest.approx(500.0 * 0.75)

    def test_re_split_remainder_legs_are_left_alone(self) -> None:
        """Remainders the RE splitter suffixed (``__REM_sec`` / ``__REM_res``) keep their EAD.

        The calculators call this AFTER ``re_splitter``. Cover below E: A 300 (20%)
        and B 300 (declined) are whole, 400 is retained, and every leg is split
        secured 50% / residual 50%. No guarantor has spare protection, so nothing
        moves. The previous version gave EACH remainder row the whole retained EAD
        (1,000 less the beneficial cover, 700), double-counting a split remainder.
        """
        # Arrange
        rows = [
            _leg(
                f"{ref}{suffix}", cover=150.0, original=150.0, rw=rw, beneficial=rw is not None,
                re_split_role=role,
            )
            for ref, rw in (("A", 0.2), ("B", None))
            for suffix, role in (("_sec", "secured"), ("_res", "residual"))
        ] + [
            _remainder(200.0, suffix="__REM_sec", re_split_role="secured"),
            _remainder(200.0, suffix="__REM_res", re_split_role="residual"),
        ]  # fmt: skip

        # Act
        result = _run(rows)

        # Assert
        assert _row(result, "__REM_sec")["ead_final"] == pytest.approx(200.0)
        assert _row(result, "__REM_res")["ead_final"] == pytest.approx(200.0)
        assert _row(result, "__G_B_res")["ead_final"] == pytest.approx(150.0)
        assert result["ead_final"].sum() == pytest.approx(_BASIS)

    def test_absorbed_cover_is_spread_over_the_re_parts_pro_rata(self) -> None:
        """Whole-loan flags, every leg split 40 / 60: each RE part keeps its EAD.

        The SA benefit test is one test per exposure (P1.458), so A (20%) is
        beneficial on both of its parts and B (rejected) declined on both. E 1,000;
        A covers 1,500 and B 500, pro-rated by 1/2 to 750 and 250. A's spare 750
        absorbs all of B's 250, inside each part: secured A 300 + 100, residual
        A 450 + 150. Without the per-part grouping A's residual leg, first in the
        greedy order, would take all 250 (residual 700, secured 300), moving EAD
        out of the secured part.
        """
        # Arrange
        rows = [
            _leg(
                f"{ref}{suffix}", cover=share * frac, original=protection * frac, rw=rw,
                beneficial=rw is not None, re_split_role=role,
            )
            for ref, rw, share, protection in (("A", 0.2, 750.0, 1_500.0), ("B", None, 250.0, 500.0))
            for suffix, role, frac in (("_sec", "secured", 0.4), ("_res", "residual", 0.6))
        ] + [_remainder(0.0, re_split_role=None)]  # fmt: skip

        # Act
        result = _run(rows)

        # Assert
        ead = {
            ref: _row(result, f"__G_{ref}")["ead_final"]
            for ref in ("A_sec", "B_sec", "A_res", "B_res")
        }
        assert ead == pytest.approx({"A_sec": 400.0, "B_sec": 0.0, "A_res": 600.0, "B_res": 0.0})

    def test_short_spare_cover_leaves_each_part_its_declined_remainder(self) -> None:
        """Whole-loan flags, every leg split 40 / 60, spare cover short of the declined share.

        E 1,000; A (20%) and B (rejected) cover 800 each, pro-rated to 500 each. A's
        spare 300 absorbs 300 of B's 500 — 120 in the secured part, 180 in the
        residual — and B keeps 200 (80 + 120) at the obligor's weight in each part.
        """
        # Arrange
        rows = [
            _leg(
                f"{ref}{suffix}", cover=500.0 * frac, original=800.0 * frac, rw=rw,
                beneficial=rw is not None, re_split_role=role,
            )
            for ref, rw in (("A", 0.2), ("B", None))
            for suffix, role, frac in (("_sec", "secured", 0.4), ("_res", "residual", 0.6))
        ] + [_remainder(0.0, re_split_role=None)]  # fmt: skip

        # Act
        result = _run(rows)

        # Assert
        ead = {
            ref: _row(result, f"__G_{ref}")["ead_final"]
            for ref in ("A_sec", "B_sec", "A_res", "B_res")
        }
        assert ead == pytest.approx({"A_sec": 320.0, "B_sec": 80.0, "A_res": 480.0, "B_res": 120.0})

    def test_all_declined_moves_nothing(self) -> None:
        """No beneficial guarantor: no spare protection, so every leg keeps its share."""
        # Arrange
        rows = [
            _leg("A", cover=400.0, original=400.0, rw=1.0, beneficial=False),
            _leg("B", cover=400.0, original=400.0, rw=1.0, beneficial=False),
            _remainder(200.0),
        ]

        # Act
        result = _run(rows)

        # Assert
        assert _row(result, "__G_A")["guaranteed_portion"] == pytest.approx(400.0)
        assert _row(result, "__G_B")["guaranteed_portion"] == pytest.approx(400.0)
        assert _row(result, "__REM")["ead_final"] == pytest.approx(200.0)

    def test_all_beneficial_moves_nothing(self) -> None:
        """No declined guarantor: nothing to free, so every leg keeps its share."""
        # Arrange
        rows = [
            _leg("A", cover=300.0, original=500.0, rw=0.2, beneficial=True),
            _leg("B", cover=300.0, original=500.0, rw=0.5, beneficial=True),
            _remainder(400.0),
        ]

        # Act
        result = _run(rows)

        # Assert
        assert _row(result, "__G_A")["ead_final"] == pytest.approx(300.0)
        assert _row(result, "__G_B")["ead_final"] == pytest.approx(300.0)

    def test_non_split_row_not_affected(self) -> None:
        """A row that is its own parent (no split) passes through unchanged."""
        # Arrange
        lf = pl.LazyFrame(
            {
                "parent_exposure_reference": ["EXP001"],
                "exposure_reference": ["EXP001"],
                "is_guarantee_beneficial": [False],
                "guaranteed_portion": [500.0],
                "ead_after_collateral": [1000.0],
                "ead_final": [1000.0],
                "guarantee_amount": [500.0],
                "original_guarantee_amount": [500.0],
                "guarantor_rw": [1.0],
                "unguaranteed_portion": [500.0],
            }
        )

        # Act
        result = redistribute_non_beneficial(lf).collect()

        # Assert
        assert result["guaranteed_portion"][0] == pytest.approx(500.0)
        assert result["ead_final"][0] == pytest.approx(1000.0)

    def test_missing_columns_returns_unchanged(self) -> None:
        """When required columns are missing, function returns input unchanged."""
        # Arrange
        lf = pl.LazyFrame({"exposure_reference": ["EXP001"], "ead_after_collateral": [1000.0]})

        # Act
        result = redistribute_non_beneficial(lf).collect()

        # Assert
        assert result.columns == ["exposure_reference", "ead_after_collateral"]

    def test_extra_carriers_are_resized_with_the_leg(self) -> None:
        """The IRB branch's RWEA / EL carriers move with the leg's EAD (A x 1.5, B x 0.75)."""
        # Arrange
        irb = {
            "A": {"rwa_irb_original": 400.0, "expected_loss_irb_original": 2.0},
            "B": {"rwa_irb_original": 800.0, "expected_loss_irb_original": 4.0},
            "REM": {"rwa_irb_original": 0.0, "expected_loss_irb_original": 0.0},
        }
        rows = _half_and_whole(**irb)

        # Act
        result = _run(rows, extra_carriers=("rwa_irb_original", "expected_loss_irb_original"))

        # Assert
        a, b = _row(result, "__G_A"), _row(result, "__G_B")
        assert (a["rwa_irb_original"], b["rwa_irb_original"]) == pytest.approx((600.0, 600.0))
        assert (a["expected_loss_irb_original"], b["expected_loss_irb_original"]) == (
            pytest.approx((3.0, 3.0))
        )

    def test_rows_outside_the_carrier_scope_keep_their_carriers(self) -> None:
        """Out of scope: carriers untouched, and the unapplied factor is left for the caller."""
        # Arrange: the A leg is outside the scope.
        scope = {"A": {"in_scope": False}, "B": {"in_scope": True}, "REM": {"in_scope": True}}
        rows = _half_and_whole(**scope)

        # Act
        result = _run(rows, carrier_scope=pl.col("in_scope"))

        # Assert
        a, b = _row(result, "__G_A"), _row(result, "__G_B")
        assert a["ead_final"] == pytest.approx(_BASIS / 3)
        assert a[UNAPPLIED_REDISTRIBUTION_SCALE] == pytest.approx(1.5)
        assert b["ead_final"] == pytest.approx(500.0)
        assert b[UNAPPLIED_REDISTRIBUTION_SCALE] == pytest.approx(1.0)

    def test_without_a_scope_no_scratch_column_is_left(self) -> None:
        """The unapplied-factor column exists only for a scoped call; no scratch leaks."""
        # Arrange
        rows = _half_and_whole()

        # Act
        result = _run(rows)

        # Assert
        assert not [c for c in result.columns if c.startswith("_")], result.columns
