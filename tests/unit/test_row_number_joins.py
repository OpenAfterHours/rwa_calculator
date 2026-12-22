"""
A row number used as a join key must be assigned once.

Two resolvers number their rows, work out a verdict per row on a narrower or
fanned-out frame, and join the verdict back on the number:

- ``permissions.resolve_model_permissions`` (the exposure's own model row);
- ``guarantor_eligibility._resolve_guarantor_model_rows`` (the guarantor's).

Both sides of that join read the same upstream plan. Left lazy, Polars may run
the plan once per side, and an upstream join that promises no row order may then
number the rows differently each time: the verdict of one row lands on another,
silently, with every row count intact. That happened while the repeated query
plans were being removed (2026-12-22): on a 40,000-row book 84 rows changed RWA.
Collecting the numbered frame is what makes the number a key.

An unordered join only misorders at scale, so these tests stand in for it with an
upstream step that returns its rows in the opposite order every other time it
runs, and switch off the optimisation that lets two readers share one run.

References:
- CRR Art. 143, 148, 150: IRB permission by model
- CRR Art. 201(1)(g): the guarantor's own IRB permission
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl
import pytest

from rwa_calc.engine.classify.permissions import resolve_model_permissions
from rwa_calc.engine.crm.guarantor_eligibility import (
    GUARANTOR_IRB_CLASS,
    GUARANTOR_MODEL_ID,
    _resolve_guarantor_model_rows,
)

if TYPE_CHECKING:
    from collections.abc import Callable

_ROWS = 6
_PERMITTED_MODEL = "MODEL_FIRB"
_UNKNOWN_MODEL = "MODEL_NONE"

#: Each reader of a shared sub-plan runs it for itself. Polars shares a plan this
#: small, and stops doing so without notice on a real one, so correctness may not
#: rest on it.
_UNSHARED = pl.QueryOptFlags(comm_subplan_elim=False)


@pytest.fixture
def model_permissions() -> pl.LazyFrame:
    """One F-IRB row, for one of the two models the rows below carry."""
    return pl.LazyFrame(
        [
            {
                "model_id": _PERMITTED_MODEL,
                "exposure_class": "corporate",
                "approach": "foundation_irb",
                "country_codes": None,
                "excluded_book_codes": None,
                "ppu_reason": None,
            }
        ],
        schema=dict.fromkeys(
            (
                "model_id",
                "exposure_class",
                "approach",
                "country_codes",
                "excluded_book_codes",
                "ppu_reason",
            ),
            pl.String,
        ),
    )


def _model_of(row: int) -> str:
    """The first half of the book is on the permitted model, the rest is not."""
    return _PERMITTED_MODEL if row < _ROWS // 2 else _UNKNOWN_MODEL


def _reordered_on_every_run(frame: pl.DataFrame) -> pl.LazyFrame:
    """``frame`` behind a step that hands its rows back reversed every other run."""
    runs = 0

    def reorder(batch: pl.DataFrame) -> pl.DataFrame:
        nonlocal runs
        runs += 1
        return batch.reverse() if runs % 2 == 0 else batch

    return frame.lazy().map_batches(reorder, schema=frame.schema)


def _permitted_by_reference(
    resolve: Callable[[pl.LazyFrame], pl.LazyFrame], frame: pl.DataFrame, flag: str
) -> dict[str, bool]:
    """Each reference's flag; a row no permission matched is null, read as False."""
    resolved = resolve(_reordered_on_every_run(frame)).collect(optimizations=_UNSHARED)
    return dict(resolved.select("exposure_reference", pl.col(flag).eq_missing(True)).iter_rows())


def test_the_unstable_step_changes_order_between_runs() -> None:
    """The stand-in misorders, so the two tests below can fail."""
    unstable = _reordered_on_every_run(pl.DataFrame({"v": [1, 2, 3]}))

    first, second = unstable.collect(), unstable.collect()

    assert first["v"].to_list() == [1, 2, 3]
    assert second["v"].to_list() == [3, 2, 1]


def test_each_exposure_keeps_its_own_model_permission(model_permissions: pl.LazyFrame) -> None:
    # Arrange
    exposures = pl.DataFrame(
        {
            "exposure_reference": [f"EXP_{i}" for i in range(_ROWS)],
            "model_id": [_model_of(i) for i in range(_ROWS)],
            "cp_internal_model_id": [None] * _ROWS,
            "exposure_class_irb": ["corporate"] * _ROWS,
            "cp_country_code": ["GB"] * _ROWS,
            "book_code": ["BANK"] * _ROWS,
        },
        schema_overrides={"cp_internal_model_id": pl.String},
    )

    # Act
    permitted = _permitted_by_reference(
        lambda lf: resolve_model_permissions(lf, model_permissions),
        exposures,
        "model_firb_permitted",
    )

    # Assert
    assert permitted == {f"EXP_{i}": _model_of(i) == _PERMITTED_MODEL for i in range(_ROWS)}


def test_each_leg_keeps_its_own_guarantors_permission(model_permissions: pl.LazyFrame) -> None:
    # Arrange
    legs = pl.DataFrame(
        {
            "exposure_reference": [f"LEG_{i}" for i in range(_ROWS)],
            GUARANTOR_MODEL_ID: [_model_of(i) for i in range(_ROWS)],
            GUARANTOR_IRB_CLASS: ["corporate"] * _ROWS,
            "guarantor_country_code": ["GB"] * _ROWS,
            "book_code": ["BANK"] * _ROWS,
        }
    )

    # Act
    permitted = _permitted_by_reference(
        lambda lf: _resolve_guarantor_model_rows(lf, model_permissions, legs.columns),
        legs,
        "_guarantor_firb_row",
    )

    # Assert
    assert permitted == {f"LEG_{i}": _model_of(i) == _PERMITTED_MODEL for i in range(_ROWS)}


def test_rows_sharing_a_reference_keep_one_verdict_each(model_permissions: pl.LazyFrame) -> None:
    """The key is the row, not the reference: two rows can share one (DQ019)."""
    # Arrange
    exposures = pl.DataFrame(
        {
            "exposure_reference": ["SHARED", "SHARED"],
            "model_id": [_PERMITTED_MODEL, _UNKNOWN_MODEL],
            "cp_internal_model_id": [None, None],
            "exposure_class_irb": ["corporate", "corporate"],
            "cp_country_code": ["GB", "GB"],
            "book_code": ["BANK", "BANK"],
            "drawn_amount": [100.0, 250.0],
        },
        schema_overrides={"cp_internal_model_id": pl.String},
    )

    # Act
    resolved = resolve_model_permissions(exposures.lazy(), model_permissions).collect()

    # Assert - both rows survive, each with its own amount and its own verdict
    verdicts = resolved.select("drawn_amount", pl.col("model_firb_permitted").eq_missing(True))
    assert dict(verdicts.iter_rows()) == {100.0: True, 250.0: False}


def test_the_match_reads_the_columns_of_the_own_lgd_class(
    model_permissions: pl.LazyFrame,
) -> None:
    """The class an own LGD would have given reaches the match with its inputs.

    The match runs on the key columns alone, so an expression over any other
    column fails unless that column is carried with them.
    """
    # Arrange
    permissions = pl.concat(
        [
            model_permissions,
            model_permissions.with_columns(
                pl.lit("retail_other").alias("exposure_class"),
                pl.lit("advanced_irb").alias("approach"),
            ),
        ]
    )
    exposures = pl.DataFrame(
        {
            "exposure_reference": ["EXP_RETAIL", "EXP_CORPORATE"],
            "model_id": [_PERMITTED_MODEL, _PERMITTED_MODEL],
            "cp_internal_model_id": [None, None],
            "exposure_class_irb": ["corporate", "corporate"],
            "cp_country_code": ["GB", "GB"],
            "book_code": ["BANK", "BANK"],
            "_class_with_own_lgd": ["retail_other", None],
        },
        schema_overrides={"cp_internal_model_id": pl.String},
    )

    # Act
    resolved = resolve_model_permissions(
        exposures.lazy(), permissions, own_lgd_class=pl.col("_class_with_own_lgd")
    ).collect()

    # Assert
    flags = resolved.select("exposure_reference", "_model_airb_permitted_with_own_lgd")
    assert dict(flags.iter_rows()) == {"EXP_RETAIL": True, "EXP_CORPORATE": False}
