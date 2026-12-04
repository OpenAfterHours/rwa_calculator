"""
An exposure's covered share does not depend on what else in the book is guaranteed.

CRR / PS1/26 Art. 235(1) sizes the covered part of an exposure from that
exposure's own value and its own guarantees. ``engine/crm/guarantees`` computes
the share as Eg / E after joining the guarantees onto the guaranteed exposures.
When exactly one exposure in the book is guaranteed, that side of the join has
one row, Polars hands its columns over in compact form, and a plain ``/`` by
one of them is computed through the reciprocal - one ulp away from the quotient
for some values. On Polars 2 the two-guarantor exposure below reported a crown
leg of 799,999.9999999999 when it was the only guaranteed exposure and 800,000.0
as soon as a second exposure had a guarantee
(docs/architecture/pipeline-collect-barriers.md, "Polars 2").

The split divides with ``engine.utils.ieee_quotient``. These tests run one
exposure through the split alone, beside unguaranteed exposures and beside a
second guaranteed exposure, and require bit-identical legs.

References:
    CRR Art. 235(1), PS1/26 Art. 235(1): covered part Eg = min(GA, E)
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.engine.crm.guarantees import _apply_guarantee_splits

_SUBJECT = "EXP001"
_LEG_COLUMNS = [
    "guaranteed_portion",
    "unguaranteed_portion",
    "drawn_amount",
    "ead_after_collateral",
]

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _exposures(other: int) -> pl.LazyFrame:
    """The subject exposure of 1,000,000 and ``other`` unrelated exposures."""
    refs = [_SUBJECT] + [f"OTHER{i}" for i in range(other)]
    return pl.LazyFrame(
        {
            "exposure_reference": refs,
            "parent_exposure_reference": refs,
            "ead_after_collateral": [1_000_000.0] + [250_000.0] * other,
            "drawn_amount": [1_000_000.0] + [250_000.0] * other,
            "nominal_amount": [0.0] * len(refs),
            "counterparty_reference": [f"CP_{ref}" for ref in refs],
        }
    )


def _guarantees(*, also_guaranteed: list[str]) -> pl.LazyFrame:
    """Two guarantors on the subject (800,000 and 184,000), one on each other name given."""
    return pl.LazyFrame(
        {
            "beneficiary_reference": [_SUBJECT, _SUBJECT, *also_guaranteed],
            "amount_covered": [800_000.0, 184_000.0] + [100_000.0] * len(also_guaranteed),
            "guarantor": ["CROWN", "BANK"] + ["BANK"] * len(also_guaranteed),
        }
    )


def _subject_legs(exposures: pl.LazyFrame, guarantees: pl.LazyFrame) -> pl.DataFrame:
    """The subject's guarantor and remainder legs, in a fixed order.

    The whole book is split and collected before the subject is picked out. A
    lazy filter would be pushed below the join and leave the subject alone on its
    side of it in every book, which is the one shape these tests must vary.
    """
    book = _apply_guarantee_splits(guarantees, exposures).collect()
    return (
        book.filter(pl.col("parent_exposure_reference") == _SUBJECT)
        .select("exposure_reference", *_LEG_COLUMNS)
        .sort("exposure_reference")
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_the_only_guaranteed_exposure_is_covered_for_the_guaranteed_amount() -> None:
    """800,000 of cover on 1,000,000 is a share of 0.8, not of 0.7999999999999999."""
    legs = _subject_legs(_exposures(other=0), _guarantees(also_guaranteed=[]))

    crown = legs.filter(pl.col("exposure_reference") == f"{_SUBJECT}__G_CROWN")

    assert crown["guaranteed_portion"].to_list() == [800_000.0]
    assert crown["drawn_amount"].to_list() == [800_000.0]


@pytest.mark.parametrize(
    ("other", "also_guaranteed"),
    [
        (2, []),
        (2, ["OTHER0"]),
        (2, ["OTHER0", "OTHER1"]),
    ],
    ids=["beside-unguaranteed", "beside-one-guaranteed", "beside-two-guaranteed"],
)
def test_the_legs_do_not_depend_on_the_rest_of_the_book(
    other: int, also_guaranteed: list[str]
) -> None:
    alone = _subject_legs(_exposures(other=0), _guarantees(also_guaranteed=[]))

    in_a_book = _subject_legs(_exposures(other=other), _guarantees(also_guaranteed=also_guaranteed))

    assert _bits(in_a_book) == _bits(alone)


def _bits(legs: pl.DataFrame) -> dict[str, list[str]]:
    """Each leg figure as its exact bit pattern, keyed by column."""
    return {
        "exposure_reference": legs["exposure_reference"].to_list(),
        **{column: [value.hex() for value in legs[column].to_list()] for column in _LEG_COLUMNS},
    }
