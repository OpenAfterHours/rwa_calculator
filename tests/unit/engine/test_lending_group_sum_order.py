"""
Sums over a group of connected clients do not depend on row order.

The retail threshold (CRR Art. 123(c); PS1/26 Art. 123(1)(b)(ii)) and the CRR
SME supporting factor's E* (Art. 501(1)) test "the total amount owed ... by the
obligor client or group of connected clients". ``engine/hierarchy/lending_groups``
computes those totals, and the figure is a property of the set of exposures,
not of the order the rows arrive in.

A floating-point sum is not associative, so summing the same cent-denominated
amounts in a different order can land one ulp apart. Before the fix every group
sum here was taken in row order, so ``spill_edges=True`` (which re-reads a
spilled stage edge from parquet and meets the rows in a different order)
reported a different ``lending_group_total_exposure`` from the in-memory run:
24,564,064.229999997 against 24,564,064.23 on the spill-parity dust bundle
(escape log 2026-12-02). Every test below runs one book in three row orders and
requires bit-identical figures, so a tolerance cannot mask a remaining order
dependence. The book's adequacy, that its sums really are order-sensitive in
binary, is asserted rather than assumed: a book of round amounts sums exactly
in every order, and every test would pass on the defect.
"""

from __future__ import annotations

import random
from datetime import date

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.hierarchy.group_obligor import whole_group_increments
from rwa_calc.engine.hierarchy.lending_groups import (
    enrich_with_lending_group,
    lending_group_totals,
    resolve_lending_groups,
)
from rwa_calc.engine.supporting_factors import compute_e_star_group_drawn
from rwa_calc.engine.utils import order_free_sum

_COUNTERPARTIES = 300
_ORDERS = ("forward", "reversed", "shuffled")
_GROUP_COLUMNS = ["lending_group_total_exposure", "lending_group_adjusted_exposure"]

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _book(seed: int = 7) -> pl.DataFrame:
    """Each counterparty: 2-3 drawn loans and 1-3 undrawn rows, every amount in cents.

    The two kinds interleave as a facility book does (a loan carries
    ``drawn_amount``, an undrawn headroom row ``nominal_amount``), which is what
    a per-row ``drawn + nominal`` summed in row order meets.
    """
    rng = random.Random(seed)
    rows: list[dict[str, object]] = []
    for c in range(_COUNTERPARTIES):
        cp = f"CP{c:03d}"
        kinds = ["loan"] * rng.choice((2, 3)) + ["undrawn"] * rng.choice((1, 2, 3))
        rng.shuffle(kinds)
        for i, kind in enumerate(kinds):
            amount = rng.randint(100, 10**9) / 100
            drawn, nominal = (amount, 0.0) if kind == "loan" else (0.0, amount)
            rows.append(
                {
                    "exposure_reference": f"{cp}_{i}",
                    "counterparty_reference": cp,
                    "lending_group_reference": None,
                    "drawn_amount": drawn,
                    "nominal_amount": nominal,
                    "interest": 0.0,
                    "residential_collateral_value": rng.randint(0, 10**8) / 100,
                    "exposure_for_retail_threshold": rng.randint(100, 10**9) / 100,
                }
            )
    return pl.DataFrame(rows, schema_overrides={"lending_group_reference": pl.String})


def _in_order(book: pl.DataFrame, order: str) -> pl.LazyFrame:
    if order == "forward":
        return book.lazy()
    if order == "reversed":
        return book.reverse().lazy()
    return book.sample(fraction=1.0, shuffle=True, seed=3).lazy()


def _mappings() -> pl.LazyFrame:
    """Chains of three (``CPa -> CPb -> CPc``) and one member shared by two leads.

    Every third counterparty leads a chain, and CP001 is also mapped under CP297.
    """
    edges = [
        (f"CP{c:03d}", f"CP{c + k:03d}") for c in range(0, _COUNTERPARTIES - 2, 3) for k in (1, 2)
    ]
    edges.append(("CP297", "CP001"))
    return pl.LazyFrame(
        {
            "parent_counterparty_reference": [p for p, _ in edges],
            "child_counterparty_reference": [c for _, c in edges],
        }
    )


def _memberships() -> pl.LazyFrame | None:
    """The production resolution of :func:`_mappings`, so the groups are the ones a run holds."""
    return resolve_lending_groups(_mappings()).memberships


def _order_sensitive_counterparties(book: pl.DataFrame) -> int:
    """How many counterparties' ``drawn + nominal`` sum differs, forward vs reversed, in binary."""
    sensitive = 0
    for _, rows in book.group_by("counterparty_reference"):
        amounts = [d + n for d, n in zip(rows["drawn_amount"], rows["nominal_amount"], strict=True)]
        forward = 0.0
        for amount in amounts:
            forward += amount
        backward = 0.0
        for amount in reversed(amounts):
            backward += amount
        sensitive += forward != backward
    return sensitive


@pytest.fixture(scope="module")
def book() -> pl.DataFrame:
    frame = _book()
    assert _order_sensitive_counterparties(frame) >= 10, (
        "the book's sums are exact in every order - an order-dependent sum would "
        "pass every test below"
    )
    return frame


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_order_free_sum_survives_the_lazy_optimiser(book: pl.DataFrame) -> None:
    """The helper, collected lazily, in ``group_by`` and under ``.over``, in three orders.

    The lazy optimiser drops a ``sort`` in front of ``.sum()`` as redundant, so
    ``sort().sum()`` collects to a plain row-order sum. This pins the helper's
    form against that rewrite, and against a Polars upgrade extending it.
    """
    amount = pl.col("drawn_amount") + pl.col("nominal_amount")
    plain = {
        order: _in_order(book, order)
        .group_by("counterparty_reference")
        .agg(amount.sum().alias("s"))
        .collect()
        .sort("counterparty_reference")
        for order in ("forward", "reversed")
    }
    assert not plain["forward"].equals(plain["reversed"]), (
        "a plain lazy sum is order-free on this book - the test cannot see the trap"
    )

    grouped = {
        order: _in_order(book, order)
        .group_by("counterparty_reference")
        .agg(order_free_sum(amount).alias("s"))
        .collect()
        .sort("counterparty_reference")
        for order in _ORDERS
    }
    windowed = {
        order: _in_order(book, order)
        .select("exposure_reference", order_free_sum(amount).over("counterparty_reference"))
        .collect()
        .sort("exposure_reference")
        for order in _ORDERS
    }

    for results in (grouped, windowed):
        assert_frame_equal(results["forward"], results["reversed"], check_exact=True)
        assert_frame_equal(results["forward"], results["shuffled"], check_exact=True)


def test_order_free_sum_keeps_the_null_rule_of_sum() -> None:
    """Nulls are ignored and an all-null group sums to 0, as ``.sum()`` gives.

    A running sum's last value is null for an all-null group. Without the 0, a
    counterparty whose retail-threshold amounts are all null would test a null
    group figure against the threshold where it tested 0 before.
    """
    frame = pl.LazyFrame(
        {"k": ["a", "a", "b", "c", "c"], "v": [None, 1.5, None, 2.0, 3.0]},
        schema={"k": pl.String, "v": pl.Float64},
    )

    grouped = frame.group_by("k").agg(
        order_free_sum(pl.col("v")).alias("free"), pl.col("v").sum().alias("plain")
    )
    windowed = frame.select(
        order_free_sum(pl.col("v")).over("k").alias("free"),
        pl.col("v").sum().over("k").alias("plain"),
    )

    assert grouped.collect().sort("k").select("free", "plain").rows() == [
        (1.5, 1.5),
        (0.0, 0.0),
        (5.0, 5.0),
    ]
    assert windowed.collect()["free"].to_list() == [1.5, 1.5, 0.0, 5.0, 5.0]


@pytest.mark.parametrize("grouped", [False, True], ids=["groups_of_one", "connected_clients"])
def test_lending_group_figures_do_not_depend_on_row_order(
    book: pl.DataFrame, grouped: bool
) -> None:
    """``lending_group_total_exposure`` / ``_adjusted_exposure``, per row, in three orders."""
    memberships = _memberships() if grouped else None

    figures = {
        order: enrich_with_lending_group(
            _in_order(book.drop("lending_group_reference"), order), memberships
        )
        .select("exposure_reference", *_GROUP_COLUMNS)
        .collect()
        .sort("exposure_reference")
        for order in _ORDERS
    }

    assert_frame_equal(figures["forward"], figures["reversed"], check_exact=True)
    assert_frame_equal(figures["forward"], figures["shuffled"], check_exact=True)


def test_lending_group_totals_do_not_depend_on_row_order(book: pl.DataFrame) -> None:
    """The bundle's per-group totals frame, every column, in three orders."""
    memberships = _memberships()

    totals = {
        order: lending_group_totals(_in_order(book, order), memberships)
        .collect()
        .sort("lending_group_reference")
        for order in _ORDERS
    }

    assert totals["forward"].height == _COUNTERPARTIES // 3
    assert_frame_equal(totals["forward"], totals["reversed"], check_exact=True)
    assert_frame_equal(totals["forward"], totals["shuffled"], check_exact=True)


@pytest.mark.parametrize("grouped", [False, True], ids=["groups_of_one", "connected_clients"])
def test_scoped_run_increments_do_not_depend_on_row_order(
    book: pl.DataFrame, grouped: bool
) -> None:
    """``whole_group_increments``: whole group minus own books, per group, in three orders.

    The own books are every other counterparty, so each group's increment is a
    difference of two order-sensitive sums.
    """
    memberships = _memberships() if grouped else None
    own = book.filter(pl.col("counterparty_reference").str.slice(2).cast(pl.Int32) % 2 == 0)

    increments = {
        order: whole_group_increments(
            _in_order(own, order), _in_order(book, order), memberships=memberships
        )
        .collect()
        .sort("obligor_group_key")
        for order in _ORDERS
    }

    assert_frame_equal(increments["forward"], increments["reversed"], check_exact=True)
    assert_frame_equal(increments["forward"], increments["shuffled"], check_exact=True)


@pytest.mark.parametrize("grouped", [False, True], ids=["groups_of_one", "connected_clients"])
def test_e_star_group_drawn_does_not_depend_on_row_order(book: pl.DataFrame, grouped: bool) -> None:
    """CRR Art. 501 E*, the SME supporting factor's group figure, per row, in three orders."""
    config = CalculationConfig.crr(reporting_date=date(2026, 6, 30))
    mappings = _mappings() if grouped else None

    e_star = {
        order: compute_e_star_group_drawn(_in_order(book, order), config, lending_mappings=mappings)
        .select("exposure_reference", "e_star_group_drawn")
        .collect()
        .sort("exposure_reference")
        for order in _ORDERS
    }

    assert_frame_equal(e_star["forward"], e_star["reversed"], check_exact=True)
    assert_frame_equal(e_star["forward"], e_star["shuffled"], check_exact=True)
