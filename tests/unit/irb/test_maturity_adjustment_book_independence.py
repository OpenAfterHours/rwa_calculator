"""
An exposure's maturity adjustment does not depend on the other obligors in the book.

CRR Art. 153(1)(iii) sets MA = (1 + (M - 2.5) * b) / (1 - 1.5 * b), with M the
exposure's own maturity and b a function of its obligor's PD alone. The PD
reaches the exposure from the obligor side of a join. When every exposure in
the book has the same obligor that side has one row, Polars hands its columns
over in compact form, and a plain ``/`` by ``1 - 1.5 * b`` is computed through
the reciprocal: one ulp away from the quotient for some (PD, M) pairs. On
Polars 2 a 182-day trade item at a PD of 0.4% reported an adjustment of
0.8789669354060643 when its obligor was the only one in the book and
0.8789669354060642 beside a second obligor
(docs/architecture/pipeline-collect-barriers.md, "Polars 2").

The formula divides with ``engine.utils.ieee_quotient``. These tests evaluate
it on one obligor's exposures alone and beside other obligors, collect through
the lazy optimiser, and compare bits.

References:
    CRR Art. 153(1)(iii): maturity adjustment
    CRR Art. 162(3): carve-out from the one-year maturity floor
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.engine.irb.formulas import _polars_maturity_adjustment_expr

_PD = 0.004
_SHORT_MATURITY = 182 / 365
# (1 + (M - 2.5) * b) / (1 - 1.5 * b) at PD 0.4% and M 182/365, rounded once.
_SHORT_ADJUSTMENT = float.fromhex("0x1.c207f443ab353p-1")

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _book(other_obligors: int) -> pl.LazyFrame:
    """Two exposures of one obligor, joined to it, beside ``other_obligors`` others.

    The subject's first exposure is a trade item below the one-year floor
    (Art. 162(3)); its second sits at one year.
    """
    obligors = pl.LazyFrame(
        {
            "obligor": ["SUBJECT"] + [f"OTHER{i}" for i in range(other_obligors)],
            "pd_floored": [_PD] + [0.02 + 0.01 * i for i in range(other_obligors)],
        },
        schema={"obligor": pl.String, "pd_floored": pl.Float64},
    )
    exposures = pl.LazyFrame(
        {
            "exposure_reference": ["SUBJECT_182D", "SUBJECT_1Y"]
            + [f"OTHER{i}_LOAN" for i in range(other_obligors)],
            "exposure_obligor": ["SUBJECT", "SUBJECT"]
            + [f"OTHER{i}" for i in range(other_obligors)],
            "maturity": [_SHORT_MATURITY, 1.0] + [3.0] * other_obligors,
            "has_one_day_maturity_floor": [True, False] + [False] * other_obligors,
        },
        schema={
            "exposure_reference": pl.String,
            "exposure_obligor": pl.String,
            "maturity": pl.Float64,
            "has_one_day_maturity_floor": pl.Boolean,
        },
    )
    return obligors.join(exposures, left_on="obligor", right_on="exposure_obligor", how="inner")


def _subject_adjustments(book: pl.LazyFrame) -> dict[str, str]:
    """The subject's adjustments as bit patterns, taken over the whole book.

    The book is collected before the subject is picked out: a lazy filter would
    be pushed below the join and leave the subject alone on its side of it.
    """
    collected = book.with_columns(
        _polars_maturity_adjustment_expr().alias("maturity_adjustment")
    ).collect()
    subject = collected.filter(pl.col("obligor") == "SUBJECT")
    return {
        reference: adjustment.hex()
        for reference, adjustment in zip(
            subject["exposure_reference"].to_list(),
            subject["maturity_adjustment"].to_list(),
            strict=True,
        )
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_the_only_obligor_in_the_book_gets_the_quotient_rounded_once() -> None:
    adjustments = _subject_adjustments(_book(other_obligors=0))

    assert adjustments["SUBJECT_182D"] == _SHORT_ADJUSTMENT.hex()
    assert adjustments["SUBJECT_1Y"] == (1.0).hex()


@pytest.mark.parametrize("other_obligors", [1, 4])
def test_the_adjustment_does_not_depend_on_the_other_obligors(other_obligors: int) -> None:
    alone = _subject_adjustments(_book(other_obligors=0))

    in_a_book = _subject_adjustments(_book(other_obligors=other_obligors))

    assert in_a_book == alone
