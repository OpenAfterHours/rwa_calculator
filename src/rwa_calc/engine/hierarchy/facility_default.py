"""
A default flagged on a facility, carried to everything booked under it.

Pipeline position:
    Loader -> HierarchyResolver (engine/hierarchy) -> Classifier
    Sub-module of the hierarchy stage package; consumed by ``unify``.

Key responsibilities:
- ``with_inherited_default``: a sub-facility of a facility in default is in default.
- ``attach_facility_default``: a loan or contingent drawn under a facility in default
  is in default, whatever its own flag says.

The flag travels down the tree and never up. Art. 178(1) lets the definition of
default be applied to a retail exposure "at the level of an individual credit
facility", and the drawings under that facility are the facility. The reverse does
not follow from the inputs: one loan flagged under a line says nothing about its
other loans. Where the whole obligor is in default the counterparty's
``default_status`` says so, and reaches every exposure of that obligor.

References:
- CRR Art. 178(1) / PRA PS1/26 Art. 178(1): default at the level of a facility
- CRR Art. 127, 153(1)(ii) / PRA PS1/26 Art. 127, 153(1)(ii): what the flag changes
"""

from __future__ import annotations

import logging

import polars as pl
from watchfire import cites

logger = logging.getLogger(__name__)


@cites("CRR Art. 178")
@cites("PS1/26, paragraph 178")
def with_inherited_default(facilities: pl.LazyFrame, ancestor_lists: pl.LazyFrame) -> pl.LazyFrame:
    """Set ``is_defaulted`` on every facility that sits under one in default.

    Args:
        facilities: The sealed facilities frame.
        ancestor_lists: :func:`graph.build_facility_ancestor_closure` - each
            sub-facility with itself and every facility above it.
    """
    under_default = (
        ancestor_lists.explode("ancestor_facilities")
        .join(
            _references_in_default(facilities),
            left_on="ancestor_facilities",
            right_on="facility_reference",
            how="semi",
        )
        .select(pl.col("child_facility_reference").alias("facility_reference"))
        .unique()
    )
    return _flag_where_matched(facilities, under_default, on="facility_reference")


@cites("CRR Art. 178")
@cites("PS1/26, paragraph 178")
def attach_facility_default(exposures: pl.LazyFrame, facilities: pl.LazyFrame) -> pl.LazyFrame:
    """Set ``is_defaulted`` on every exposure whose facility is in default.

    Args:
        exposures: The unified frame, with ``parent_facility_reference`` attached.
        facilities: The facilities frame after :func:`with_inherited_default`, so the
            immediate parent answers for every facility above it.
    """
    return _flag_where_matched(
        exposures, _references_in_default(facilities), on="parent_facility_reference"
    )


def _references_in_default(facilities: pl.LazyFrame) -> pl.LazyFrame:
    """The distinct references of the facilities flagged as defaulted."""
    return (
        facilities.filter(pl.col("is_defaulted").eq_missing(True))
        .select("facility_reference")
        .unique()
    )


def _flag_where_matched(frame: pl.LazyFrame, in_default: pl.LazyFrame, *, on: str) -> pl.LazyFrame:
    """OR ``is_defaulted`` with "``on`` is one of the references in default"."""
    matched = in_default.with_columns(_facility_in_default=pl.lit(True))
    return (
        frame.join(matched, left_on=on, right_on="facility_reference", how="left")
        .with_columns(
            is_defaulted=pl.col("is_defaulted").eq_missing(True)
            | pl.col("_facility_in_default").eq_missing(True)
        )
        .drop("_facility_in_default")
    )
