"""
A ratio is rounded once, whatever form Polars holds its divisor in.

Polars keeps a column whose rows all carry one value as that value and a length,
and a full column divided by it is computed as ``numerator * (1 / value)``. That
rounds twice: 800,000 / 1,000,000 is 0.8, and through the reciprocal it is
0.7999999999999999. Two shapes produce the compact form, and both depend on the
rest of the book, so the same row can report one figure in one book and another
in the next:

- a join, for the columns of a side that has one row (it survives ``collect()``);
- on Polars 2, a ``when/then/otherwise`` whose branches are literals when every
  row takes the same branch, and one whose inputs are themselves compact.

Polars 1.x returned a full column from the second shape, so on 2.2 the Art. 235
covered share, the Art. 153 maturity adjustment and the Art. 230 secured amount
each moved by one ulp in small or uniform books
(docs/architecture/pipeline-collect-barriers.md, "Polars 2").
``engine.utils.ieee_quotient`` divides by a full column instead.

Every test collects through the lazy optimiser and compares bits, not a
tolerance. That plain ``/`` really does round twice on each shape is asserted
rather than assumed: if a Polars release stops doing it, those tests say so and
the helper has become unnecessary there, which is a finding and not a defect.
"""

from __future__ import annotations

import math

import polars as pl
import pytest

from rwa_calc.engine.utils import ieee_quotient

# Pairs whose quotient differs by one ulp from numerator * (1 / divisor).
_ROUNDED_TWICE = [
    (800_000.0, 1_000_000.0),
    (7.0, 10.0),
    (49.0, 49.0),
    (5.0, 3.0),
]
_AMOUNT = pl.col("amount")
_BASIS = pl.col("basis")


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _joined(basis: float | None, amounts: list[float | None], *, other_rows: int) -> pl.LazyFrame:
    """Per-guarantee amounts joined onto their exposure, which carries the divisor.

    With ``other_rows=0`` the exposure side has one row, the shape in which the
    join hands the divisor over in compact form. The subject's rows are keyed
    ``"a"`` and numbered by ``leg``.
    """
    exposures = pl.LazyFrame(
        {
            "key": ["a"] + [f"other{i}" for i in range(other_rows)],
            "basis": [basis] + [7.0] * other_rows,
        },
        schema={"key": pl.String, "basis": pl.Float64},
    )
    guarantees = pl.LazyFrame(
        {
            "guarantee_key": ["a"] * len(amounts) + [f"other{i}" for i in range(other_rows)],
            "leg": list(range(len(amounts) + other_rows)),
            "amount": amounts + [1.0] * other_rows,
        },
        schema={"guarantee_key": pl.String, "leg": pl.Int64, "amount": pl.Float64},
    )
    return exposures.join(guarantees, left_on="key", right_on="guarantee_key", how="inner")


def _ratios(book: pl.LazyFrame, ratio: pl.Expr) -> list[float | None]:
    """The subject's ratios, taken over the whole book and picked out afterwards.

    Filtering lazily would push the filter below the join and leave the subject
    alone on its side of it in every book.
    """
    collected = book.with_columns(ratio.alias("ratio")).collect()
    return collected.filter(pl.col("key") == "a").sort("leg")["ratio"].to_list()


def _one_kind_ratio() -> pl.Expr:
    """A ratio chosen from literals by the row's kind, as Art. 230's divisor is built."""
    return pl.when(pl.col("kind") == "property").then(pl.lit(1.4)).otherwise(pl.lit(1.25))


def _pledges(kinds: list[str]) -> pl.LazyFrame:
    """One pledge of 312,500 per kind; 312,500 / 1.4 is a pair that rounds twice."""
    return pl.LazyFrame({"kind": kinds, "amount": [312_500.0] * len(kinds)})


def _first_ratio(pledges: pl.LazyFrame, ratio: pl.Expr) -> float:
    return pledges.with_columns(ratio.alias("ratio")).collect()["ratio"][0]


# ---------------------------------------------------------------------------
# Tests: a divisor from a one-row join side
# ---------------------------------------------------------------------------


def test_plain_division_by_a_one_row_join_side_rounds_twice() -> None:
    """The defect the helper exists for is present on the installed Polars."""
    amount, basis = _ROUNDED_TWICE[0]
    alone = _joined(basis, [amount, 1.0], other_rows=0)

    (plain, _) = _ratios(alone, _AMOUNT / _BASIS)

    assert plain == amount * (1.0 / basis) != amount / basis, (
        "plain division by a column from a one-row join side is now rounded once: "
        "ieee_quotient may no longer be needed (see its docstring)"
    )


@pytest.mark.parametrize(("amount", "basis"), _ROUNDED_TWICE)
def test_the_quotient_is_rounded_once_beside_a_one_row_join_side(
    amount: float, basis: float
) -> None:
    alone = _joined(basis, [amount, 1.0], other_rows=0)

    (ratio, _) = _ratios(alone, ieee_quotient(_AMOUNT, _BASIS))

    assert ratio == amount / basis
    assert amount / basis != amount * (1.0 / basis), "the pair no longer discriminates"


@pytest.mark.parametrize(("amount", "basis"), _ROUNDED_TWICE)
def test_the_quotient_does_not_depend_on_the_other_rows_in_the_book(
    amount: float, basis: float
) -> None:
    alone = _joined(basis, [amount, 1.0], other_rows=0)
    in_a_book = _joined(basis, [amount, 1.0], other_rows=3)

    ratio_alone = _ratios(alone, ieee_quotient(_AMOUNT, _BASIS))
    ratio_in_a_book = _ratios(in_a_book, ieee_quotient(_AMOUNT, _BASIS))

    assert ratio_alone == ratio_in_a_book


def test_a_divisor_derived_from_the_one_row_side_is_still_divided_once() -> None:
    """``when/then/otherwise`` over compact columns stays compact on Polars 2."""
    amount, basis = _ROUNDED_TWICE[0]
    alone = _joined(basis, [amount, 1.0], other_rows=0)
    derived = pl.when(_BASIS > 0).then(_BASIS).otherwise(pl.lit(1.0))

    (ratio, _) = _ratios(alone, ieee_quotient(_AMOUNT, derived))

    assert ratio == amount / basis


def test_the_quotient_survives_an_eager_edge() -> None:
    """A stage edge collects the join; the compact divisor is still compact after it."""
    amount, basis = _ROUNDED_TWICE[0]
    collected = _joined(basis, [amount, 1.0], other_rows=0).collect().lazy()

    (ratio, _) = _ratios(collected, ieee_quotient(_AMOUNT, _BASIS))

    assert ratio == amount / basis


def test_nulls_zeros_and_non_finite_values_divide_as_plain_division_does() -> None:
    amounts = [1.0, None, 0.0, -2.0, math.inf, math.nan]
    for basis in (4.0, 0.0, None, math.inf):
        book = _joined(basis, amounts, other_rows=3)

        plain = _ratios(book, _AMOUNT / _BASIS)
        quotient = _ratios(book, ieee_quotient(_AMOUNT, _BASIS))

        assert _bits(quotient) == _bits(plain), f"basis={basis}"


# ---------------------------------------------------------------------------
# Tests: a divisor chosen by a conditional every row answers alike
# ---------------------------------------------------------------------------


def test_plain_division_by_a_one_branch_conditional_rounds_twice() -> None:
    """Polars 2 keeps a literal-valued conditional compact when one branch takes every row."""
    all_property = _pledges(["property"] * 3)

    plain = _first_ratio(all_property, _AMOUNT / _one_kind_ratio())

    assert plain == 312_500.0 * (1.0 / 1.4) != 312_500.0 / 1.4, (
        "plain division by a one-branch conditional is now rounded once: "
        "ieee_quotient may no longer be needed there (see its docstring)"
    )


@pytest.mark.parametrize(
    "kinds",
    [["property"], ["property"] * 3, ["property", "property", "receivable"]],
    ids=["one-pledge", "all-property", "mixed"],
)
def test_the_quotient_is_rounded_once_whatever_the_other_rows_answer(kinds: list[str]) -> None:
    ratio = _first_ratio(_pledges(kinds), ieee_quotient(_AMOUNT, _one_kind_ratio()))

    assert ratio == 312_500.0 / 1.4


def test_a_one_branch_conditional_stored_as_a_column_is_still_divided_once() -> None:
    """The site computes the ratio in one step and divides by the column in the next."""
    all_property = _pledges(["property"] * 3).with_columns(_one_kind_ratio().alias("basis"))

    ratio = _first_ratio(all_property, ieee_quotient(_AMOUNT, _BASIS))

    assert ratio == 312_500.0 / 1.4


def _bits(values: list[float | None]) -> list[str | None]:
    """Each value as its exact bit pattern, so NaN and the sign of zero compare."""
    return [None if value is None else float(value).hex() for value in values]
