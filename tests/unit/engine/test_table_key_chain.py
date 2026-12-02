"""
Unit tests for the traced SA ladder (``engine/sa/table_key_provenance.py``, P5.42).

The traced chain is an instrument, not a fix: the risk-weight value it builds
must be the expression the ladder had before instrumentation, and its key chain
must name the limb that value actually took — including when a predicate is
NULL and Polars silently falls through to the next limb. Both are pinned here
on a frame built to exercise the null fall-through, against a hand-written
``pl.when`` chain as the reference (not against the code under test).

References:
- src/rwa_calc/engine/sa/table_key_provenance.py
- src/rwa_calc/domain/table_keys.py
- IMPLEMENTATION_PLAN.md P5.42
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.domain.table_keys import (
    CRR_ART_114_CGCB,
    CRR_ART_120_2_INSTITUTION_SHORT_TERM,
    CRR_ART_122_1_CORPORATE,
    NOT_TABLE_KEYED,
)
from rwa_calc.engine.sa.table_key_provenance import (
    KeyedValue,
    TracedChain,
    base_join_key_expr,
    keyed,
    traced_when,
)

#: ``flag_a`` is NULL on row 1: Polars falls through to the ``flag_b`` limb there.
_FRAME = pl.DataFrame(
    {
        "flag_a": [True, None, False, False],
        "flag_b": [False, True, True, False],
        "cqs": [2, 2, None, 7],
    },
    schema={"flag_a": pl.Boolean, "flag_b": pl.Boolean, "cqs": pl.Int8},
)


def _traced() -> KeyedValue:
    """Limb a: flat 0.5. Limb b: a keyed short-term table. Otherwise: 1.0."""
    return (
        traced_when(pl.col("flag_a"))
        .then(pl.lit(0.5))
        .when(pl.col("flag_b"))
        .then(
            keyed(
                CRR_ART_120_2_INSTITUTION_SHORT_TERM,
                pl.when(pl.col("cqs") <= 3).then(pl.lit(0.2)).otherwise(pl.lit(1.5)),
            )
        )
        .otherwise(pl.lit(1.0))
    )


class TestValueEquivalence:
    def test_the_traced_value_is_the_hand_written_chain(self) -> None:
        """Arrange: the same limbs as a plain ``pl.when`` chain. Assert: identical output."""
        # Arrange
        reference = (
            pl.when(pl.col("flag_a"))
            .then(pl.lit(0.5))
            .when(pl.col("flag_b"))
            .then(pl.when(pl.col("cqs") <= 3).then(pl.lit(0.2)).otherwise(pl.lit(1.5)))
            .otherwise(pl.lit(1.0))
        )

        # Act
        out = _FRAME.select(_traced().value.alias("traced"), reference.alias("reference"))

        # Assert
        assert out["traced"].to_list() == out["reference"].to_list()
        assert out["traced"].to_list() == [0.5, 0.2, 1.5, 1.0]


class TestKeyFollowsTheValue:
    def test_the_key_names_the_limb_the_value_took_including_null_fall_through(self) -> None:
        """Row 1's ``flag_a`` is NULL: the value falls to limb b, and so must the key."""
        # Act
        keys = _FRAME.select(_traced().key.cast(pl.String).alias("k"))["k"].to_list()

        # Assert
        assert keys == [
            NOT_TABLE_KEYED,  # limb a: a flat scalar reads no table
            CRR_ART_120_2_INSTITUTION_SHORT_TERM.key_id(2),  # null flag_a fell through
            CRR_ART_120_2_INSTITUTION_SHORT_TERM.default_id,  # null cqs: the residual
            NOT_TABLE_KEYED,  # otherwise
        ]

    def test_a_collapsed_range_still_reports_the_exact_key(self) -> None:
        """Table 4 prices CQS 1-3 off one cell; a CQS 2 row still reads ``CQS2``."""
        # Arrange
        frame = pl.DataFrame({"cqs": [1, 2, 3, 6, 7, None]}, schema={"cqs": pl.Int8})
        site = CRR_ART_120_2_INSTITUTION_SHORT_TERM

        # Act
        keys = frame.select(keyed(site, pl.lit(0.2)).key.cast(pl.String).alias("k"))["k"].to_list()

        # Assert
        assert keys == [
            site.key_id(1),
            site.key_id(2),
            site.key_id(3),
            site.key_id(6),
            site.default_id,  # out of the table's domain
            site.default_id,  # null
        ]


class TestBaseJoinKey:
    def test_the_join_key_reads_the_site_of_the_rows_class(self) -> None:
        """A class with a site reads its key; any other class read no keyed table."""
        # Arrange
        frame = pl.DataFrame(
            {
                "_lookup_class": ["CENTRAL_GOVT_CENTRAL_BANK", "CORPORATE", "RETAIL", "CORPORATE"],
                "cqs": [6, 3, 2, None],
            },
            schema={"_lookup_class": pl.String, "cqs": pl.Int8},
        )

        # Act
        expr = base_join_key_expr((CRR_ART_114_CGCB, CRR_ART_122_1_CORPORATE))
        keys = frame.select(expr.cast(pl.String).alias("k"))["k"].to_list()

        # Assert
        assert keys == [
            CRR_ART_114_CGCB.key_id(6),
            CRR_ART_122_1_CORPORATE.key_id(3),
            NOT_TABLE_KEYED,
            CRR_ART_122_1_CORPORATE.default_id,
        ]


def test_an_empty_ladder_is_a_programming_error() -> None:
    """A chain with no limb cannot be closed."""
    with pytest.raises(ValueError, match="at least one"):
        TracedChain().otherwise(pl.lit(1.0))
