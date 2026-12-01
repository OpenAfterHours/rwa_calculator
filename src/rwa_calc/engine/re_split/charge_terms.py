"""Preferential capacity of a charged property in the Standardised Approach.

References:
- PS1/26 Art. 124F(2), Art. 124H(2): allocation of senior and equal-ranking charges.
"""

from __future__ import annotations

import logging

import polars as pl

logger = logging.getLogger(__name__)


def preferential_charge_cap(
    cap: float,
    stacked_ltv: pl.Expr,
    external_prior: pl.Expr,
    own_prior: pl.Expr,
    external_equal: pl.Expr,
) -> pl.Expr:
    """Return the eligible share of property value before capping at this exposure.

    External senior claims reduce the first term. All senior claims reduce the
    amount multiplied by the external holders' share of the equal-ranking pool.
    The stacked LTV includes that entire pool and all prior claims.
    """
    available = (pl.lit(cap) - external_prior).clip(lower_bound=0.0)
    all_prior = external_prior + own_prior
    equal_pool = stacked_ltv - all_prior
    outside_share = (
        pl.when((external_equal > 0) & (equal_pool > 0))
        .then((external_equal / equal_pool).clip(0, 1))
        .otherwise(0.0)
    )
    return (available - (pl.lit(cap) - all_prior).clip(lower_bound=0.0) * outside_share).clip(
        lower_bound=0.0
    )
