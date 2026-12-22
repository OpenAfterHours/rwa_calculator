"""
COREP C 07.00 / OF 07.00 — the Financial Collateral Comprehensive Method columns.

Pipeline position:
    ``c07._prepare`` -> the per-row magnitudes of cols 0120, 0130 and 0140

Key responsibilities:
- Col 0130 (Cvam) and col 0140 (Cvam - C) from the collateral valuations the CRM
  stage sealed (``financial_collateral_exprs``)
- Col 0120 (E x HE) from the volatility adjustment to a security the institution
  lends (``exposure_volatility_expr``)
- Which rows the Comprehensive Method values at all (``under_comprehensive_method``)

``c07`` caps col 0130 at the exposure it secures: that needs the row's own share of
cols 0110 and 0120, which are its other columns.

References:
- CRR Art. 219, 223(3)-(5) / PS1/26 Art. 219, 223(3)-(5)
- COREP Annex II C 07.00; PRA PS1/26 Annex II OF 07.00, cols 0120-0140
"""

from __future__ import annotations

import polars as pl
from watchfire import cites

# Col 0070 "(-) Financial collateral: Simple method" (Art. 222(1)-(2)).
FCSM_CARRIER: str = "fcsm_collateral_value"

# The Financial Collateral Comprehensive Method valuations (cols 0130 / 0140)
# and the on-balance-sheet netting PART of each — Art. 219 makes the netted
# deposit synthetic cash collateral, so the collateral columns include it. See
# the ``c07`` module docstring ("ON-BALANCE-SHEET NETTING IS DEDUCTED ONCE").
COLLATERAL_ADJUSTED_COL: str = "collateral_adjusted_value"
COLLATERAL_MARKET_COL: str = "collateral_market_value"
NETTING_ADJUSTED_COL: str = "on_bs_netting_adjusted_value"
NETTING_ALLOCATION_COL: str = "on_bs_netting_amount"
# Derived per row: col 0130's Cvam and col 0140's adjustment.
FIN_COLLATERAL_COL: str = "c07_fin_collateral"
VOL_MAT_ADJ_COL: str = "c07_vol_mat_adj"
# Col 0120: the volatility adjustment to the exposure, E x HE (Art. 223(3)), from the
# haircut the CRM stage applied to a security the institution lends.
HE_COL: str = "exposure_volatility_haircut"
EXPOSURE_VOL_ADJ_COL: str = "c07_exposure_vol_adj"


@cites("PS1/26 Art. 223")
def financial_collateral_exprs(cols: set[str], *, netting_apart: bool) -> list[pl.Expr]:
    """Per-row magnitudes for cols 0130 (Cvam, UNCAPPED) and 0140 (market value - Cvam).

    PS1/26 Annex II: col 0130 is the "Financial collateral adjusted value (Cvam)"
    and col 0140 the "joint impact of volatility and maturity adjustments
    (Cvam-C)" — an "of which" of col 0130. PS1/26 Art. 223(3) starts the
    comprehensive method from E = "where Article 219 applies, the exposure value
    calculated in accordance with that Article", so where col 0035 has already
    taken the netted deposit off the exposure (``netting_apart``) BOTH columns
    are the collateral that is NOT the deposit: each collateral carrier less its
    netting part. Otherwise they are the collateral carriers as sealed.

    BOTH ARE ZERO ON A SIMPLE-METHOD ROW. Annex II: cols 0120-0140 "shall be
    reported for exposures subject to the Financial Collateral Comprehensive
    Method", and EBA Q&A 2015_2010 puts Simple-Method collateral in cols 050-100
    (here col 0070). For an SA row under Art. 222 the engine zeroes
    ``collateral_adjusted_value`` (the method does not reduce the exposure
    value) and KEEPS ``collateral_market_value``, so market less adjusted
    reported the whole collateral as a "volatility and maturity adjustment" under
    a col 0130 of zero (``boe_b0555``). See ``under_comprehensive_method``.

    Col 0130's Cvam is capped at the exposure it secures afterwards, by
    ``_collateral_cap_expr``; col 0140 is not (it is reported as calculated).
    """

    def money(column: str) -> pl.Expr:
        return pl.col(column).fill_null(0.0) if column in cols else pl.lit(0.0)

    adjusted = money(COLLATERAL_ADJUSTED_COL)
    market = money(COLLATERAL_MARKET_COL)
    if netting_apart:
        adjusted = adjusted - money(NETTING_ADJUSTED_COL)
        market = market - money(NETTING_ALLOCATION_COL)

    comprehensive = under_comprehensive_method(cols)
    exprs: list[pl.Expr] = []
    if COLLATERAL_ADJUSTED_COL in cols:
        exprs.append(pl.when(comprehensive).then(adjusted).otherwise(0.0).alias(FIN_COLLATERAL_COL))
    if COLLATERAL_MARKET_COL in cols:
        exprs.append(
            pl.when(comprehensive).then(market - adjusted).otherwise(0.0).alias(VOL_MAT_ADJ_COL)
        )
    return exprs


def under_comprehensive_method(cols: set[str]) -> pl.Expr:
    """True on a row whose collateral the Financial Collateral Comprehensive Method values.

    The Art. 191A election is firm-wide and the ledger states it per row:
    ``engine/crm/simple_method.py::compute_fcsm_columns`` runs only under the
    Simple Method and writes a non-null ``fcsm_collateral_value`` on every
    exposure (``0.0`` where nothing is pledged); under the Comprehensive Method
    the carrier is never produced and the sealed ledger carries it as a typed
    null. A frame without the column (a synthetic or projected extract) has no
    Simple Method on it at all.
    """
    if FCSM_CARRIER not in cols:
        return pl.lit(value=True)
    return pl.col(FCSM_CARRIER).is_null()


@cites("CRR Art. 223")
@cites("PS1/26 Art. 223")
def exposure_volatility_expr(cols: set[str], remaining: pl.Expr) -> pl.Expr:
    """Per-row magnitude for col 0120: "the impact of the volatility adjustment to the
    exposure (Eva-E) = E*He" (Annex II, both regimes).

    HE is non-zero only where the institution lends a security under a securities
    financing transaction, and cols 0120-0140 are reported "for exposures subject to
    the Financial Collateral Comprehensive Method" only.
    """
    if HE_COL not in cols:
        return pl.lit(0.0)
    haircut = pl.col(HE_COL).fill_null(0.0)
    return pl.when(under_comprehensive_method(cols)).then(remaining * haircut).otherwise(0.0)
