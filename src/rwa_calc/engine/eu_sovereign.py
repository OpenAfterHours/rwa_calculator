"""
EU member-state sovereign domestic-currency expression helpers.

Pipeline position:
    Consumed by the SA risk-weight + guarantee-substitution paths
    (``sa/risk_weights.py``, ``sa/rw_adjustments.py``), the IRB guarantee path
    (``irb/guarantee.py``) and the CRM guarantor-eligibility path
    (``crm/guarantor_eligibility.py``) to identify EU domestic-currency
    central-government / central-bank exposures eligible for the Art. 114(4)/(7)
    0% risk weight; ``ccf.py`` and ``crm/life_insurance.py`` use only the pre-FX
    denomination-currency selector. These are SA risk-weight and CRM rules, never
    approach routing: the approach classifier (``engine/classify/approach.py``)
    does not import this module (pinned by
    ``tests/contracts/test_sovereign_approach_gate.py``).

Key responsibilities:
- Rebind the cited ``eu_country_domestic_currency`` rulepack ``CategoryMap``
  (country -> domestic currency, CRR Art. 114(4)/(7)) into a plain ``dict`` for
  ``Expr.replace_strict`` — the rulepack is the value home; this module is the
  consumer-side binding so the engine never imports ``data/tables``.
- Build the domestic-currency-match / domestic-CGCB-guarantor boolean
  expressions and the pre-FX denomination-, guarantee- and funding-currency
  selectors.

References:
- CRR Art. 114(4)/(7): 0% RW for EU CGCB in a member state's domestic currency
- CRR Art. 141: domestic-currency denomination matching
- CRE20.9: Basel 3.1 equivalent domestic sovereign treatment
"""

from __future__ import annotations

import logging
from datetime import date

import polars as pl
from watchfire import cites

from rwa_calc.rulebook.resolve import resolve

logger = logging.getLogger(__name__)

# Country -> domestic currency map, rebound from the common pack once at module
# load (regime-invariant — resolve against "crr"; b31 inherits the same entry).
_PACK = resolve("crr", date(2026, 1, 1))
_EU_COUNTRY_DOMESTIC_CURRENCY: dict[str, str] = dict(
    _PACK.category_map("eu_country_domestic_currency").entries
)


@cites("CRR Art. 114")
@cites("CRR Art. 141")
def build_eu_domestic_currency_expr(
    country_col: str,
    currency_col: str | pl.Expr = "currency",
) -> pl.Expr:
    """
    Build a Polars expression that checks if an exposure is to an EU member
    state's central government/central bank denominated in that state's
    domestic currency.

    Uses replace_strict to map country code → domestic currency, then compares
    with the exposure denomination currency.

    Args:
        country_col: Column name containing the ISO country code
        currency_col: Column name (str) or Polars expression for the
            exposure's denomination currency. A string is wrapped in
            ``pl.col(...)``. Callers operating on a post-FX-conversion
            LazyFrame should pass ``denomination_currency_expr(...)`` so the
            original (pre-conversion) currency is compared — not the reporting
            currency.

    Returns:
        Boolean Polars expression: True when country is EU and currency matches
        that country's domestic currency.
    """
    currency_expr = pl.col(currency_col) if isinstance(currency_col, str) else currency_col
    return (
        pl.col(country_col)
        .fill_null("")
        .replace_strict(_EU_COUNTRY_DOMESTIC_CURRENCY, default=None)
        .eq(currency_expr)
    )


@cites("PS1/26, paragraph 123B")
def country_domestic_currency_expr(country_col: str) -> pl.Expr:
    """
    Return the domestic currency of the country in ``country_col``, or null.

    The UK (``GB`` -> ``GBP``) plus every EU member state in the cited pack map —
    the same two populations ``build_domestic_cgcb_guarantor_expr`` recognises.
    Any other country, and a null country, yields null: the engine does not know
    that country's currency, and callers must treat null as "not shown to be
    domestic" (PS1/26 Art. 123B(3) reads the obligor's "domestic currency of the
    country of residence" this way — RE-05).

    Args:
        country_col: Column name containing the ISO country code.

    Returns:
        String Polars expression: the country's domestic currency, or null.
    """
    # Cast first: an all-null column arrives as dtype Null on a hand-built frame,
    # and replace_strict cannot map string keys onto it.
    country = pl.col(country_col).cast(pl.String)
    return (
        pl.when(country == "GB")
        .then(pl.lit("GBP"))
        .otherwise(
            country.replace_strict(
                _EU_COUNTRY_DOMESTIC_CURRENCY, default=None, return_dtype=pl.String
            )
        )
    )


@cites("CRR Art. 114")
@cites("CRR Art. 235")
@cites("PS1/26, paragraph 235")
def build_domestic_cgcb_guarantor_expr(
    country_col: str,
    currency_col: str | pl.Expr,
    funding_currency_col: str | pl.Expr | None = None,
) -> pl.Expr:
    """
    Build a Polars expression that identifies a domestic-currency CGCB guarantor
    under CRR Art. 114(4) and Art. 114(7) (Basel 3.1 preservation).

    Combines the UK (GB/GBP) and EU (member state / member-state-domestic-currency)
    branches into a single boolean expression.

    Callers pass the guarantor's country code column and the currency column to
    test against. For guarantee substitution (Art. 215-217) the currency column
    should be the **guarantee** currency — the Art. 233(3) 8% FX haircut handles
    any mismatch between the guarantee and the underlying exposure separately.

    Art. 235(3) funding limb: the Art. 114(4)/(7) 0% extension to a centrally-
    guaranteed exposure requires the exposure to be BOTH denominated in the
    guarantor's domestic currency (the ``currency_col`` limb) AND *funded* in
    that same currency. When ``funding_currency_col`` is supplied, the limb
    ``funding == currency`` is ANDed in — because ``currency`` has already passed
    the domestic-currency test, equality with it is equivalent to "funded in the
    domestic currency", and holds uniformly across the UK/GBP and EU branches.
    When it is None (the frame carries no funding source) the funding limb is
    omitted, preserving the pure-denomination behaviour. Callers should pass a
    null-PERMISSIVE funding expression (see :func:`funding_currency_expr`) so an
    unreported funding currency reuses the denomination and keeps the exposure's
    existing 0% treatment.

    Args:
        country_col: Column name containing the guarantor's ISO country code.
        currency_col: Column name (str) or Polars expression for the currency
            to test against the guarantor's domestic currency.
        funding_currency_col: Column name (str) or Polars expression for the
            exposure's funding currency. When None, the Art. 235(3) funding limb
            is not applied.

    Returns:
        Boolean Polars expression: True when the guarantor is UK CGCB in GBP or
        an EU-member CGCB in that member state's domestic currency, and — when a
        funding currency is supplied — the exposure is funded in that currency.
    """
    currency_expr = pl.col(currency_col) if isinstance(currency_col, str) else currency_col
    is_uk_domestic = (pl.col(country_col).fill_null("") == "GB") & (currency_expr == "GBP")
    is_eu_domestic = build_eu_domestic_currency_expr(country_col, currency_expr)
    denominated_domestic = is_uk_domestic | is_eu_domestic
    funding_expr = (
        pl.col(funding_currency_col)
        if isinstance(funding_currency_col, str)
        else funding_currency_col
    )
    return with_funding_limb(denominated_domestic, currency_expr, funding_expr)


@cites("CRR Art. 114")
@cites("CRR Art. 115")
def with_funding_limb(
    denominated_domestic: pl.Expr,
    currency_expr: pl.Expr,
    funding_expr: pl.Expr | None,
) -> pl.Expr:
    """
    AND the "and funded in" limb onto a denomination-only domestic-currency flag.

    CRR Art. 114(4)/(7) and Art. 115(5) — and their PS1/26 counterparts
    Art. 114(4), 115(2) and 115(5) — each require the exposure to be
    "denominated **and funded**" in the relevant domestic currency. The caller
    supplies the denomination limb already evaluated (UK/GBP, EU-domestic, or
    the composite of both); this helper adds the funding limb. Because the
    denomination limb has already established *denomination == the relevant
    domestic currency*, equality of the funding currency with the denomination
    is exactly "funded in the domestic currency", uniformly across both limbs.

    Null-PERMISSIVE by construction: pass a funding expression built by
    :func:`funding_currency_expr`, whose ``fill_null`` makes an unreported
    funding currency reuse the denomination. ``Expr.eq`` is null-propagating, so
    a raw column comparison here would silently invert the convention to strict.

    Args:
        denominated_domestic: Boolean expression for the denomination limb.
        currency_expr: The exposure's denomination (pre-FX) currency expression
            — pass ``denomination_currency_expr(...)``, never ``pl.col("currency")``,
            which the FX converter overwrites with the reporting currency.
        funding_expr: The exposure's funding-currency expression, or None when
            the frame carries no currency source at all, in which case the
            denomination limb is returned unchanged.

    Returns:
        Boolean Polars expression: the denomination limb ANDed with
        ``funding == denomination`` when a funding source exists.
    """
    if funding_expr is None:
        return denominated_domestic
    return denominated_domestic & funding_expr.eq(currency_expr)


def denomination_currency_expr(schema_names: list[str] | set[str]) -> pl.Expr:
    """
    Return the expression for an exposure's denomination (pre-FX) currency.

    The pipeline's FX converter (``engine/fx/``) overwrites
    ``currency`` with the reporting currency and stores the original
    denomination in ``original_currency``. Every check that compares the
    exposure's currency against a regulatory domestic currency (CRR Art. 114(4)
    /(7), Art. 115(5)) must use the pre-conversion denomination — the
    reporting currency is irrelevant to Art. 114(4).

    This helper returns ``pl.col("original_currency")`` if it exists in the
    schema, else falls back to ``pl.col("currency")`` (matches unit tests and
    pipelines where FX conversion is skipped).

    Args:
        schema_names: Column names from ``lf.collect_schema().names()``.

    Returns:
        Polars expression yielding the denomination currency per row.
    """
    names = set(schema_names)
    if "original_currency" in names:
        return pl.col("original_currency")
    return pl.col("currency")


@cites("CRR Art. 235")
@cites("PS1/26, paragraph 235")
def guarantee_currency_expr(schema_names: list[str] | set[str]) -> pl.Expr | None:
    """
    Return the currency of the exposure to a guarantor — the guarantee's own.

    Art. 235(1) prices the covered part as an exposure to the protection
    provider, and that exposure is the claim under the guarantee, so its
    currency is ``guarantee_currency``. A null guarantee currency (a legacy or
    no-guarantee row) falls back to the exposure's pre-FX denomination; the
    Art. 233(3) 8% FX haircut separately handles any mismatch between the two.
    Read by the guarantor's Art. 114(4)/(7) domestic-currency test, its
    Art. 115(5) sterling test and its PS1/26 Art. 121(6) local-currency test, on
    the SA and IRB substitution paths alike.

    Args:
        schema_names: Column names from ``lf.collect_schema().names()``.

    Returns:
        Polars expression yielding the guarantee currency per row, or None when
        the frame carries neither a guarantee nor an exposure currency.
    """
    names = set(schema_names)
    has_exposure_ccy = "original_currency" in names or "currency" in names
    has_guarantee_ccy = "guarantee_currency" in names
    if has_guarantee_ccy and has_exposure_ccy:
        return pl.col("guarantee_currency").fill_null(denomination_currency_expr(names))
    if has_guarantee_ccy:
        return pl.col("guarantee_currency")
    if has_exposure_ccy:
        return denomination_currency_expr(names)
    return None


@cites("CRR Art. 114")
@cites("CRR Art. 235")
def funding_currency_expr(schema_names: list[str] | set[str]) -> pl.Expr | None:
    """
    Return the exposure's funding-currency expression for the Art. 235(3) limb.

    The Art. 114(4)/(7) 0% risk weight — and its Art. 235(3) extension to
    centrally-guaranteed exposures — requires the exposure to be BOTH
    denominated AND *funded* in the relevant domestic currency. This helper
    yields the "funded in" currency: an explicit ``funding_currency`` column when
    present, otherwise the exposure's denomination currency as the proxy the
    audit endorses.

    Null-PERMISSIVE: a null ``funding_currency`` falls back to the denomination
    (``denomination_currency_expr``), so a dataset that does not report a
    separate funding currency keeps the treatment it had before this limb existed
    (mirrors the Art. 237(2)(a) original-maturity null fallback). Returns None
    when the frame carries no currency column at all, signalling the caller to
    omit the funding limb entirely.

    Args:
        schema_names: Column names from ``lf.collect_schema().names()``.

    Returns:
        Polars expression yielding the funding currency per row, or None when no
        currency source is available on the frame.
    """
    names = set(schema_names)
    has_denomination = "original_currency" in names or "currency" in names
    if "funding_currency" in names:
        if has_denomination:
            return pl.col("funding_currency").fill_null(denomination_currency_expr(names))
        return pl.col("funding_currency")
    if has_denomination:
        return denomination_currency_expr(names)
    return None
