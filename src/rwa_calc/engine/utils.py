"""
Shared utility functions for the RWA calculation engine.

Provides common LazyFrame validation helpers and date utilities used across
loader, pipeline, hierarchy, CRM, IRB, and slotting modules.
"""

from __future__ import annotations

from datetime import date
from typing import TypeGuard

import polars as pl

# Partition keys that can carry null values in the engine's frames. A naked
# ``.over(key)`` on any of these will collapse all null-keyed rows into one
# bucket, silently pooling unrelated rows in pro-rata aggregates. Use
# ``partition_by_nullable`` to guard window aggregates over these keys.
#
# This set is the single source of truth for the AST contract test at
# ``tests/contracts/test_no_raw_over_on_nullable_keys.py`` — keep both in sync.
# Membership includes optional source columns and derived engine keys that
# remain nullable for unlinked rows.
NULLABLE_PARTITION_KEYS: frozenset[str] = frozenset(
    {
        "parent_facility_reference",
        "root_facility_reference",
        "lending_group_reference",
        "counterparty_reference",
        "guarantee_reference",
    }
)


def partition_by_nullable(
    agg_expr: pl.Expr,
    key: str,
    else_expr: pl.Expr,
) -> pl.Expr:
    """Guard a window aggregate against null-partition collapse.

    Polars ``.over(key)`` collapses ALL null-keyed rows into a single
    partition, so an unguarded ``.sum()`` over a nullable key silently
    aggregates unrelated rows together — typically producing wrong pro-rata
    weights downstream. This helper wraps an ``agg_expr`` (which already
    contains ``.over(key)``) in a ``pl.when(key.is_not_null())`` conditional,
    falling back to ``else_expr`` for null-keyed rows. For example,
    ``root_facility_reference`` is null for unlinked exposures.

    The shape is intentionally a thin ``pl.when`` shim, not an ``.over``
    injector: call sites with compound additive aggregates (e.g.
    ``drawn.over(K) + nominal.over(K)``) or multi-key partitions can
    construct ``agg_expr`` themselves and pass it in fully formed.

    Args:
        agg_expr: The window aggregate expression. Must contain ``.over(key)``.
        key: The partition column name; must match ``agg_expr``'s ``.over`` arg.
        else_expr: Expression evaluated for rows where ``key`` is null. Accepts
            any ``pl.Expr`` — column references, literals (wrap scalars in
            ``pl.lit``), or other ``.over()`` expressions (e.g. a fallback
            aggregation over a different key).

    Returns:
        A conditional Polars expression safe against null-partition collapse.
    """
    return pl.when(pl.col(key).is_not_null()).then(agg_expr).otherwise(else_expr)


def order_free_sum(expr: pl.Expr) -> pl.Expr:
    """Sum ``expr`` over its group in an order set by the values, not by the rows.

    A floating-point sum is not associative: the same cent-denominated amounts
    added in a different order can land one ulp apart. A plain ``.sum()`` adds a
    group's values in row order, so its result depends on how the rows reached
    it. ``spill_edges=True``, which re-reads a stage edge from parquet, then
    reports a figure one ulp off the in-memory run's, and a group-by's output
    order can differ between runs. Sorting the group's values first fixes the
    order to the set of values itself, so any arrangement of the same rows gives
    the same bits (escape log 2026-12-02). The result is the same sum to within
    rounding, not a different measure.

    Why ``cum_sum().last()`` and not ``sort().sum()``: the lazy optimiser drops a
    ``sort`` (or ``sort_by``) in front of an order-insensitive aggregation as
    redundant, so ``sort().sum()`` collects to a plain row-order sum - measured
    on Polars 1.42, order-dependent in both ``group_by`` and ``.over``. A running
    sum is order-sensitive, so the sort must stay in the plan, and its last value
    is the sum taken in ascending order. It costs about 3x a plain ``.sum()``
    under ``.over`` (0.5 s against 0.15 s on 2M rows in 600k groups).
    ``tests/unit/engine/test_lending_group_sum_order.py`` collects through the
    optimiser, so a Polars upgrade that rewrites this back to a plain sum fails
    there.

    Works wherever ``.sum()`` does: in ``group_by().agg()`` and under
    ``.over(key)``. Nulls are ignored and an all-null group sums to 0, as with
    ``.sum()``.

    Args:
        expr: The row-level amount to sum.

    Returns:
        The group's sum of ``expr``, independent of row order.
    """
    return expr.sort().cum_sum().last().fill_null(0)


def ieee_quotient(numerator: pl.Expr, denominator: pl.Expr) -> pl.Expr:
    """``numerator / denominator`` rounded once, whatever form Polars holds the divisor in.

    Polars keeps a column whose rows all carry one value as that value and a
    length, and the in-memory engine divides a full column by it as
    ``numerator * (1 / value)``. That rounds twice and can land one ulp from the
    quotient: 800,000 / 1,000,000 is 0.8, and through the reciprocal it is
    0.7999999999999999. The streaming engine, which ``spill_edges`` sinks
    through, divides row by row and reports the quotient.

    Two things produce the compact form. Both depend on the rest of the book, so
    a row reports one figure in one book and another in the next:

    - A join, for the columns of a side that has one row. The form survives
      ``collect()``.
    - On Polars 2, a ``when/then/otherwise`` whose branches are literals when
      every row takes the same branch, and one whose inputs are themselves
      compact. Polars 1.x returned a full column from both.

    On 2.2 that moved, each by one ulp, the Art. 235 covered share of the only
    guaranteed exposure in a book, the Art. 153 maturity adjustment of a book
    with one obligor and the Art. 230 secured amount of an all-property book
    (docs/architecture/pipeline-collect-barriers.md, "Polars 2").

    ``shift(0)`` returns the same values as a full column, nulls, NaN and the sign
    of zero included, so the division is taken row by row. It costs nothing on a
    column that is already full (10M rows: 16.9 ms against 16.8 ms for the plain
    division) and the streaming engine runs it natively. Masking the divisor on
    the numerator (``when(numerator.is_not_null()).then(denominator)``) does not
    work: Polars answers ``is_not_null`` on a column without nulls in compact
    form too. ``tests/unit/engine/test_ieee_quotient.py`` collects through the
    optimiser on both shapes, so a Polars upgrade that folds the shift away
    fails there.

    Use it where a per-row amount is divided by a column that can carry one
    value for every row of a small or uniform book: an attribute of the other
    side of a join, or a ratio chosen by a conditional. It does not cover the
    mirror case, a compact numerator over a literal, which Polars 2 divides once
    where a full numerator goes through the reciprocal.

    Args:
        numerator: The per-row amount.
        denominator: The divisor, in whatever form the plan delivers it.

    Returns:
        The correctly rounded quotient; null, zero and non-finite operands divide
        as they do under ``/``.
    """
    return numerator / denominator.shift(0)


def effective_property_qualification(reporting_date: date) -> pl.Expr:
    """An affirmative undated snapshot or dated assessment by the reporting date is effective."""
    return (
        pl.when(pl.col("qualification_assessment_date") > reporting_date)
        .then(pl.lit(None, dtype=pl.Boolean))
        .otherwise(pl.col("is_qualifying_re"))
        .alias("is_qualifying_re")
    )


def exact_fractional_years_expr(
    start_date: date,
    end_col: str,
) -> pl.Expr:
    """
    Calculate fractional years between a fixed start date and an end date column.

    Uses the year fraction method where each day represents 1/365 of a year,
    regardless of leap years. This provides consistent treatment across all
    periods and is standard for regulatory maturity calculations (CRR Article 162).

    Formula:
        years = (end_year - start_year) + (end_ordinal/365) - (start_ordinal/365)

    Works with LazyFrames and streaming (pure expression-based).

    Args:
        start_date: The fixed start date (e.g., reporting_date from config)
        end_col: Name of the end date column

    Returns:
        Polars expression calculating fractional years
    """
    end = pl.col(end_col)

    start_year = start_date.year
    start_ordinal = start_date.timetuple().tm_yday
    start_frac = start_ordinal / 365.0

    end_year = end.dt.year()
    end_ordinal = end.dt.ordinal_day()
    end_frac = end_ordinal.cast(pl.Float64) / 365.0

    return (end_year - start_year).cast(pl.Float64) + (end_frac - pl.lit(start_frac))


def has_rows(lf: pl.LazyFrame) -> bool:
    """
    Check if a LazyFrame has any rows.

    Note: This triggers a `.head(1).collect()` — prefer schema-only checks
    in the pipeline. Retained for loader use where file-scan limit pushdown
    makes this efficient.

    Args:
        lf: LazyFrame to check

    Returns:
        True if LazyFrame has at least one row, False otherwise
    """
    # No exception swallowing (migration Phase 3): a plan that cannot
    # resolve its schema or collect one row is a programming error and
    # must surface — the loader's optional-file paths catch around their
    # own calls and own the lenient behaviour.
    schema = lf.collect_schema()
    if len(schema) == 0:
        return False
    return lf.head(1).collect().height > 0


def has_required_columns(
    data: pl.LazyFrame | None,
    required_columns: set[str] | None = None,
) -> TypeGuard[pl.LazyFrame]:
    """
    Check if a LazyFrame is not None and has the required columns.

    Schema-only check — does not materialise any data. Preferred in
    pipeline stages where premature ``.collect()`` calls should be avoided.

    Args:
        data: Optional LazyFrame to validate
        required_columns: Column names that must be present (optional)

    Returns:
        True if data is not None and contains all required columns
    """
    if data is None:
        return False
    if required_columns is None:
        return True
    # No exception swallowing (migration Phase 3): the bare except here
    # made "firm has no guarantees" and "refactor broke the plan"
    # indistinguishable — a schema-resolution failure now raises. Boundary
    # leniency (e.g. malformed direct-API collateral) is owned by the
    # calling stage with a precise data-quality message.
    schema = data.collect_schema()
    return required_columns.issubset(set(schema.names()))
