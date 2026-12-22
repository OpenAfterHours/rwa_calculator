"""
Why an exposure is on the Standardised Approach: permanent partial use or roll-out.

Pipeline position:
    sealed aggregator-exit ledger -> sa_use_reason_expr()
        -> C 07.00 / OF 07.00 (rows 0050, 0060), C 08.07 / OF 08.07, CR6-A

Key responsibilities:
- Read the two input facts that say why a firm with an IRB permission still
  applies the Standardised Approach, ``model_permissions.ppu_reason`` (the legal
  basis of the permission) and ``is_under_irb_rollout`` (the exposure's own
  roll-out flag), and give every template ONE answer
- Report exposures on which the two contradict each other

Why: the two facts name the same thing and each template read a different one.
C 07.00 row 0060 read only ``ppu_reason`` and C 08.07 column 0040 read only
``is_under_irb_rollout``, so one loan under an Art. 148 plan could be a roll-out
exposure on one return and permanent partial use on the other.

Precedence: the permission's stated legal basis wins. The exposure flag answers
only where the permission gives none, so a leg the firm permanently carves out
under Art. 150(1) is never also a roll-out leg.

References:
- CRR Art. 148 (sequential roll-out), Art. 150(1) (permanent partial use)
- PRA PS1/26 Appendix 1, Art. 148(1), Art. 150(1)(e), (k), (l)
- PRA PS1/26 Annex II §3.3.10.2 (OF 08.07 columns 0030-0140)
"""

from __future__ import annotations

import polars as pl
from watchfire import cites

from rwa_calc.domain.enums import PpuReason

#: The ledger columns that carry a reason. A frame with neither has no answer.
SA_USE_REASON_INPUTS: frozenset[str] = frozenset({"ppu_reason", "is_under_irb_rollout"})

#: The reason of a leg under an Art. 148 roll-out plan.
ROLLOUT_REASON: str = PpuReason.ART_148_ROLLOUT.value

#: Every Art. 150(1) permanent-partial-use reason starts with this.
PERMANENT_PARTIAL_USE_PREFIX = "art_150_1_"


@cites("CRR Art. 148")
@cites("CRR Art. 150")
def sa_use_reason_expr(cols: set[str]) -> pl.Expr:
    """The leg's reason for the Standardised Approach: a ``PpuReason`` value or null.

    Says nothing about whether the leg IS on the Standardised Approach: a leg on
    the IRB Approach can carry a roll-out flag too, and the caller restricts to
    its own SA population.
    """
    stated = pl.col("ppu_reason") if "ppu_reason" in cols else pl.lit(None, dtype=pl.String)
    flagged = (
        pl.when(pl.col("is_under_irb_rollout"))
        .then(pl.lit(ROLLOUT_REASON))
        .otherwise(pl.lit(None, dtype=pl.String))
        if "is_under_irb_rollout" in cols
        else pl.lit(None, dtype=pl.String)
    )
    return pl.coalesce(stated, flagged)


def sa_use_reason_conflict_message(results: pl.LazyFrame, cols: set[str]) -> str | None:
    """Say which reading was taken where the two input facts contradict each other.

    An exposure flagged as under a roll-out plan, on a permission whose stated basis is
    permanent partial use, is reported on the basis the permission states. None when no
    exposure is in that position.
    """
    if not cols >= SA_USE_REASON_INPUTS:
        return None
    conflicting = (
        results.filter(
            pl.col("is_under_irb_rollout"),
            pl.col("ppu_reason").str.starts_with(PERMANENT_PARTIAL_USE_PREFIX),
        )
        .select(pl.len())
        .collect()
        .item()
    )
    if not conflicting:
        return None
    return (
        f"C 07.00 rows 0050/0060 and C 08.07: {conflicting} exposure row(s) are flagged "
        "is_under_irb_rollout under a model permission whose ppu_reason is permanent partial "
        "use; they are reported as permanent partial use, so correct whichever input is wrong"
    )
