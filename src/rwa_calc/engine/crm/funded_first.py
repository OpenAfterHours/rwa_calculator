"""
The per-leg order of an SA exposure's funded protection and its guarantees (P1.493).

Pipeline position:
    CRMProcessor (guarantee split: ``FUNDED_FIRST_COVER_SCALE_COL``)
        -> SACalculator (attach_funded_first_transfer, before the risk weights;
           resize_to_funded_first, from ``apply_protection_order``)

Key responsibilities:
- For each exposure whose risk-weight-substituting funded protection (Art. 222
  Simple-Method collateral, Art. 232 life insurance / third-party deposits) and
  guarantees together exceed it, join onto every leg the totals its order needs:
  its guarantor legs' cover, how much of that cover fits beside the funded
  protection, each carrier summed over those legs, and the exposure's funded
  values — in one group-by and one join
- Shrink the guarantor legs the SA stage places AFTER the funded protection so the
  funded protection covers what they give up, and grow ``__REM`` by it

The CRM split sizes the guarantor legs guarantee-first and keeps the funded value
on ``__REM`` (``engine/crm/guarantees.py``); which guarantees cover after the funded
protection is the owner's RWEA-minimising election, decided per leg where both
weights are known (``engine/sa/rw_adjustments.py::apply_protection_order``).

References:
- CRR / PS1/26 Art. 193(5): an SA exposure is subdivided into the parts each form
  of credit risk mitigation covers
- PS1/26 Art. 191A(2)(d), 193(2): no double counting; 193(2A): disregard
- CRR / PS1/26 Art. 235(1): Eg = min(GA, E)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.edges import FUNDED_FIRST_COVER_SCALE_COL
from rwa_calc.engine.crm.expressions import FUNDED_SUBSTITUTION_CARRIERS
from rwa_calc.engine.crm.guarantees import _redistributed_carriers

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = logging.getLogger(__name__)

#: One of the scratch columns ``attach_funded_first_transfer`` joins onto every leg
#: of an exposure with a funded-first alternative (with the cover totals and the
#: per-carrier ``funded_first_leg_total_column`` / ``funded_first_value_column``
#: ones): whether the real-estate splitter left every leg whole. Null on every
#: other leg, so it also marks the exposures in play. Read by
#: ``resize_to_funded_first`` and dropped by the SA protection-order step
#: (``engine/sa/rw_adjustments.py::apply_protection_order``).
FUNDED_FIRST_UNSPLIT_COL = "_ff_unsplit"

#: The prefix every scratch column of this module carries.
_SCRATCH_PREFIX = "_ff_"
#: S: the cover (``guarantee_amount``, CCF 100% basis) on the exposure's guarantor legs.
_COVER = f"{_SCRATCH_PREFIX}cover"
#: H: how much of S fits beside the funded protection C, min(sum GA, E - C).
_HEADROOM = f"{_SCRATCH_PREFIX}headroom"
#: Per-row scratch of ``resize_to_funded_first``: the factor a moving leg keeps of
#: each carrier, and the share of each guarantor-leg carrier total ``__REM`` gains.
_LEG_SCALE = f"{_SCRATCH_PREFIX}leg_scale"
_REMAINDER_GAIN = f"{_SCRATCH_PREFIX}remainder_gain"


@cites("CRR Art. 193")
@cites("PS1/26, paragraph 193")
def attach_funded_first_transfer(
    exposures: pl.LazyFrame, *, present: Sequence[str]
) -> tuple[pl.LazyFrame, list[str]]:
    """
    Join onto every leg of an exposure with a funded-first alternative what its order needs.

    An exposure has the alternative where some guarantor leg's
    ``FUNDED_FIRST_COVER_SCALE_COL`` (k) is below 1: its Simple-Method / Art. 232
    funded protection C and its guarantees GA together exceed it
    (``engine/crm/guarantees.py::_funded_first_amount_expr``). For each such
    exposure this sums over its guarantor legs, and joins back onto every leg:

    - the cover S (``guarantee_amount``) and the headroom H, the sum of k times
      it: the cover the guarantees keep if all of them cover after the funded
      protection, min(sum GA, E - C);
    - per carrier the split sized per leg (``_redistributed_carriers``), its total
      over the guarantor legs (``funded_first_leg_total_column``). The split gives
      every guarantor leg the same share of each carrier as of the cover, so legs
      giving up cover s give up s / S of each total, which
      ``resize_to_funded_first`` adds to ``__REM``. The covered EAD a leg gives up
      arrives as uncovered, so the ``unguaranteed_portion`` total counts
      ``guaranteed_portion`` too; the cover given up is released, not moved, so
      neither covered carrier has a total of its own;
    - per ``FUNDED_SUBSTITUTION_CARRIERS`` entry, the exposure's funded value,
      which only ``__REM`` holds (``funded_first_value_column``), so the order can
      be weighed on a guarantor leg;
    - whether the real-estate splitter left every leg whole
      (``FUNDED_FIRST_UNSPLIT_COL``), the only exposures the order re-sizes.

    One group-by over the guaranteed exposures' legs and one join, on the frame
    entering the SA stage, before its risk weights: the plan copies the
    materialised input, not the SA chain, and no per-carrier window runs over
    every row. Returns the frame and its column set. No-op on a run without
    guarantees.

    References:
        CRR / PS1/26 Art. 193(5): the parts covered by each form of protection
    """
    cols = list(present)
    parent = "parent_exposure_reference"
    required = (
        parent,
        "exposure_reference",
        "guarantor_entity_type",
        "guarantee_amount",
        FUNDED_FIRST_COVER_SCALE_COL,
    )
    if not all(name in cols for name in required):
        return exposures, cols

    reference = pl.col("exposure_reference")
    is_remainder = reference.str.ends_with("__REM")
    is_guarantor_leg = (pl.col(parent) != reference) & ~reference.str.contains("__REM")
    keep = pl.col(FUNDED_FIRST_COVER_SCALE_COL)
    cover = pl.col("guarantee_amount").fill_null(0.0)
    overlaps = is_guarantor_leg & (keep < 1.0)
    if "re_split_role" in cols:
        role = pl.col("re_split_role")
        unsplit = (role.is_null() | (role == "whole")).all()
    else:
        unsplit = pl.lit(True)

    totals: list[pl.Expr] = [
        _over_guarantor_legs(cover, is_guarantor_leg).alias(_COVER),
        _over_guarantor_legs(cover * keep, is_guarantor_leg).alias(_HEADROOM),
    ]
    for name in _redistributed_carriers():
        if name not in cols or name in ("guaranteed_portion", "guarantee_amount"):
            continue
        given = pl.col(name)
        if name == "unguaranteed_portion" and "guaranteed_portion" in cols:
            given = pl.col("guaranteed_portion") + given
        totals.append(
            _over_guarantor_legs(given, is_guarantor_leg).alias(funded_first_leg_total_column(name))
        )
    funded = [
        pl.when(is_remainder).then(pl.col(name)).sum().alias(funded_first_value_column(name))
        for name in FUNDED_SUBSTITUTION_CARRIERS
        if name in cols
    ]
    per_exposure = (
        exposures.filter(is_guarantor_leg | is_remainder)
        .group_by(parent)
        .agg(
            overlaps.any().alias(f"{_SCRATCH_PREFIX}overlaps"),
            unsplit.alias(FUNDED_FIRST_UNSPLIT_COL),
            *totals,
            *funded,
        )
        .filter(pl.col(f"{_SCRATCH_PREFIX}overlaps"))
        .drop(f"{_SCRATCH_PREFIX}overlaps")
    )
    added = [
        FUNDED_FIRST_UNSPLIT_COL,
        *[expr.meta.output_name() for expr in (*totals, *funded)],
    ]
    joined = exposures.join(per_exposure, on=parent, how="left", maintain_order="left")
    return joined, [*cols, *added]


@cites("CRR Art. 193")
@cites("PS1/26, paragraph 193")
@cites("CRR Art. 235")
@cites("PS1/26, paragraph 235")
def resize_to_funded_first(
    exposures: pl.LazyFrame, after: pl.Expr, *, present: Sequence[str]
) -> pl.LazyFrame:
    """
    Shrink the guarantor legs that cover after the funded protection; grow ``__REM``.

    The CRM split sizes an SA exposure's guarantor legs on E — every guarantee
    covers before the funded protection — and keeps its Simple-Method / Art. 232
    funded protection C whole on ``__REM``
    (``engine/crm/guarantees.py::_build_guarantor_sub_rows``). ``after`` marks the
    guarantor legs the SA stage places after C
    (``engine/sa/rw_adjustments.py::apply_protection_order``). With S the cover on
    the exposure's guarantor legs, S_after the part of it on ``after`` legs and H
    the cover that fits beside C (``attach_funded_first_transfer``), the legs
    before C keep their size and the ``after`` legs share
    clip(H - (S - S_after), 0, S_after) pro-rata to their split cover; ``__REM``,
    where C sits, takes what they give up (CRR / PS1/26 Art. 193(5)). Runs before
    the funded blends, so ``__REM``'s secured share is read on the re-sized leg.

    It only shrinks: where the guarantees together exceed E the split pooled them
    pro rata, and a guarantee before C keeps that pooled cover even when one
    after C gives cover up.

    The carriers are the ones the split sized per leg (``_redistributed_carriers``).
    A moving leg keeps the same factor of each; ``__REM`` gains the share of each
    carrier's guarantor-leg total that the moving legs give up of the cover S —
    exact, because the split gives every guarantor leg the same share of every
    carrier as of the cover — so every parent total is conserved. Two are not
    moved like the others: the covered EAD a leg gives up (``guaranteed_portion``)
    arrives on ``__REM`` as uncovered (``unguaranteed_portion``), and the cover it
    gives up (``guarantee_amount``) is released rather than moved —
    ``original_guarantee_amount`` does not change, so the leg's unused protection
    grows by it, which is what
    ``engine/crm/guarantees.py::redistribute_non_beneficial`` then reads. Every
    guarantor leg of an exposure in play has had its order decided, so its
    ``FUNDED_FIRST_COVER_SCALE_COL`` becomes 1.0.

    Re-sizes only an exposure ``attach_funded_first_transfer`` put in play whose
    legs the real-estate splitter left whole (``FUNDED_FIRST_UNSPLIT_COL`` True):
    a split exposure's remainders are ``__REM_sec`` / ``__REM_res``, which would
    not receive what its legs gave up. ``present`` is the frame's column set (the
    caller's, so the schema is not resolved again); this function's own scratch
    columns are dropped here, the attached ones by the caller.

    References:
        CRR / PS1/26 Art. 193(5): the parts covered by each form of protection
        CRR / PS1/26 Art. 235(1): Eg = min(GA, E) of the part the guarantee covers
    """
    cols = list(present)
    parent = "parent_exposure_reference"
    required = (
        parent,
        "exposure_reference",
        "guarantee_amount",
        FUNDED_FIRST_COVER_SCALE_COL,
        FUNDED_FIRST_UNSPLIT_COL,
        _COVER,
        _HEADROOM,
    )
    if not all(name in cols for name in required):
        return exposures

    reference = pl.col("exposure_reference")
    in_play = pl.col(FUNDED_FIRST_UNSPLIT_COL).fill_null(False)
    is_guarantor_leg = (pl.col(parent) != reference) & ~reference.str.contains("__REM")
    grows = reference.str.ends_with("__REM") & in_play
    moves = (after & is_guarantor_leg & in_play).fill_null(False)
    cover = pl.col(_COVER)
    s_after = (
        pl.when(moves)
        .then(pl.col("guarantee_amount").fill_null(0.0))
        .otherwise(pl.lit(0.0))
        .sum()
        .over("parent_exposure_reference")
    )
    kept = pl.min_horizontal((pl.col(_HEADROOM) - (cover - s_after)).clip(lower_bound=0.0), s_after)
    exposures = exposures.with_columns(
        pl.when(moves & (s_after > 0))
        .then(kept / s_after)
        .otherwise(pl.lit(1.0))
        .alias(_LEG_SCALE),
        pl.when(grows & (cover > 0))
        .then((s_after - kept) / cover)
        .otherwise(pl.lit(0.0))
        .alias(_REMAINDER_GAIN),
    )

    resized: list[pl.Expr] = []
    for name in _redistributed_carriers():
        if name not in cols:
            continue
        carrier = pl.col(name)
        total = funded_first_leg_total_column(name)
        on_remainder = (
            carrier + pl.col(total) * pl.col(_REMAINDER_GAIN) if total in cols else carrier
        )
        resized.append(
            pl.when(grows).then(on_remainder).otherwise(carrier * pl.col(_LEG_SCALE)).alias(name)
        )
    resized.append(
        pl.when(is_guarantor_leg & in_play)
        .then(pl.lit(1.0))
        .otherwise(pl.col(FUNDED_FIRST_COVER_SCALE_COL))
        .alias(FUNDED_FIRST_COVER_SCALE_COL)
    )
    return exposures.with_columns(resized).drop(_LEG_SCALE, _REMAINDER_GAIN)


def funded_first_leg_total_column(carrier: str) -> str:
    """The scratch column holding ``carrier`` summed over the exposure's guarantor legs."""
    return f"{_SCRATCH_PREFIX}legs_{carrier}"


def funded_first_value_column(carrier: str) -> str:
    """The scratch column holding the exposure's funded value of ``carrier`` (from ``__REM``)."""
    return f"{_SCRATCH_PREFIX}funded_{carrier}"


def funded_first_scratch_columns(present: Sequence[str]) -> list[str]:
    """Every scratch column ``attach_funded_first_transfer`` added that ``present`` holds."""
    return [name for name in present if name.startswith(_SCRATCH_PREFIX)]


def _over_guarantor_legs(value: pl.Expr, is_guarantor_leg: pl.Expr) -> pl.Expr:
    """``value`` summed over an exposure's guarantor legs (an aggregation of its group-by)."""
    return pl.when(is_guarantor_leg).then(value).otherwise(pl.lit(0.0)).sum()
