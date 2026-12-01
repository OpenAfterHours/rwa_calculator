"""
Home-sovereign terms of an unrated guarantor's Standardised Approach weight.

Pipeline position:
    CRMProcessor (``engine/crm/guarantees.py`` joins ``guarantor_sovereign_cqs`` and
    ``guarantor_local_currency`` off the guarantor's OWN counterparty row)
        -> SA / IRB guarantee substitution (``engine/sa/rw_adjustments.py``,
           ``engine/irb/guarantee.py``) build :class:`GuarantorSovereignTerms`
        -> ``engine/sa/guarantor_rw.py::build_guarantor_rw_expr`` prices with them

Key responsibilities:
- Name the per-row terms an unrated guarantor's weight depends on beyond its own
  rating: its home central government's CQS, whether the covered exposure is
  Art. 121(4) trade finance, whether it is a UK exposure in sterling (Art. 115(5)),
  and whether the PS1/26 Art. 121(6) sovereign floor reaches it.
- Price the four classes whose unrated weight is read off that CQS — institution
  (CRR Art. 121(1) Table 5), non-named MDB (CRR Art. 117(1) to Table 5), PSE
  (Art. 116(1) Table 2) and RGLA (Art. 115(1)(a) Table 1A, Art. 115(5)) — and the
  Basel 3.1 Art. 121(6) floor on an unrated institution guarantor.

Why the guarantor's own carrier, and never one derived from its country. Art. 235(1)
prices the covered part at the weight of a (comparable) direct exposure to the
protection provider, so the terms are exactly the ones the direct path reads off a
counterparty row (``cp_sovereign_cqs`` / ``cp_local_currency``,
``engine/sa/risk_weights.py`` and ``engine/sa/sovereign_floor.py``), read off the
GUARANTOR's row instead. The engine holds no country-to-rating map: a null sovereign
CQS is an unrated central government, 100% under Art. 121(2) / 116(1)(b) /
115(1)(a)(ii), as on the direct path. That also retires the old guarantor-only
"GB -> 20%" fallback for PSEs and RGLAs, which assumed a UK sovereign CQS the input
never stated (P1.335).

References:
- CRR Art. 235(1) / PRA PS1/26 Art. 235(1)(a): the covered part's weight
- CRR Art. 121(1)-(4): Table 5, unrated sovereign 100%, short-term 20%, trade finance
- CRR Art. 117(1): non-named MDBs treated as institutions, no 121(3) short-term branch
- CRR / PS1/26 Art. 116(1) Table 2, Art. 116(3A), CRR Art. 116(5)
- CRR Art. 115(1) / PS1/26 Art. 115(1)(a) Table 1A, Art. 115(5)
- PRA PS1/26 Art. 121(6), Art. 114(1)-(2): the unrated-institution sovereign floor
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.domain.enums import CQS
from rwa_calc.engine.eu_sovereign import (
    country_domestic_currency_expr,
    funding_currency_expr,
    guarantee_currency_expr,
    with_funding_limb,
)
from rwa_calc.engine.sa.crr_risk_weight_tables import (
    CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS,
    INSTITUTION_RISK_WEIGHTS_CRR,
    INSTITUTION_RISK_WEIGHTS_SOVEREIGN_DERIVED,
    PSE_RISK_WEIGHTS_SOVEREIGN_DERIVED,
    PSE_UNRATED_DEFAULT_RW,
    RGLA_DOMESTIC_CURRENCY_RW,
    RGLA_RISK_WEIGHTS_SOVEREIGN_DERIVED,
    RGLA_UNRATED_DEFAULT_RW,
)
from rwa_calc.engine.sa.jurisdiction import (
    PSE_SHORT_ORIGINAL_MATURITY,
    pse_original_maturity_is_short,
)
from rwa_calc.engine.sa.sovereign_derived import (
    cqs_table_lookup_expr,
    crr_art_121_4_trade_finance_expr,
)

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import date

    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)

#: The guarantor carriers ``engine/crm/guarantees.py`` joins off the guarantor's row.
GUARANTOR_SOVEREIGN_CQS_COL = "guarantor_sovereign_cqs"
GUARANTOR_LOCAL_CURRENCY_COL = "guarantor_local_currency"
_GUARANTOR_COUNTRY_COL = "guarantor_country_code"


@dataclass(frozen=True, eq=False)
class GuarantorSovereignTerms:
    """The per-row terms of an unrated guarantor's weight beyond its own rating.

    Holds Polars expressions, not values, so it is compared by identity
    (``eq=False``): ``==`` on an expression builds another expression.

    Attributes:
        sovereign_cqs: The guarantor's home central government's CQS (Int32; null =
            that government is unrated).
        is_trade_finance: True where the covered exposure is CRR Art. 121(4) trade
            finance, which the direct path holds out of Table 5.
        is_uk_sterling: True where the guarantor is UK and the exposure to it is
            denominated and funded in sterling (Art. 115(5)).
        sovereign_floor: The PS1/26 Art. 121(6) (a)+(b) predicate — not in the
            guarantor's local currency and not an exempt trade item — or None where
            the floor does not apply in the run's regime.
    """

    short_original_maturity: pl.Expr
    sovereign_cqs: pl.Expr
    is_trade_finance: pl.Expr
    is_uk_sterling: pl.Expr
    sovereign_floor: pl.Expr | None


@cites("CRR Art. 115")
@cites("CRR Art. 121")
@cites("PS1/26, paragraph 121")
def guarantor_sovereign_terms(
    schema_names: Collection[str],
    *,
    reporting_date: date,
    pack: ResolvedRulepack,
) -> GuarantorSovereignTerms:
    """Build the home-sovereign terms for a guarantee-substitution frame.

    Read by both substitution paths after ``ensure_guarantor_rw_columns`` has put
    the guarantor carriers on the frame. The covered exposure's own attributes —
    trade-LC flag, maturities, currency — describe the exposure to the guarantor
    too, as the Art. 120(2) / 121(3) short-term flag already assumes: the covered
    part is the same claim with a different obligor.

    Every term is built only from columns the frame carries, so a frame without an
    optional column never fails to resolve. What an absent column means:

    - no ``is_short_term_trade_lc``: nothing is trade finance, so Art. 121(4)
      holds nothing out of Table 5 and Art. 121(6)(b) exempts nothing;
    - no ``maturity_date``: Art. 121(4)'s residual bound cannot be dated, so it is
      not evaluated and Table 5 applies (pipeline frames always carry both
      columns: the hierarchy-exit edge requires them);
    - no ``residual_maturity_years``: the residual comes off ``maturity_date``;
    - no ``original_maturity_years``: no Art. 121(6)(b) exemption is shown;
    - no currency: not shown to be in sterling, and no Art. 121(6) floor (its
      (a)(i) limb cannot be tested).

    Args:
        schema_names: The frame's column names.
        reporting_date: Dates the residual maturity that scopes Art. 121(4).
        pack: The run's resolved rulepack. Its cited Features decide which rules
            exist in the regime: ``sa_revised_risk_weight_tables`` False is the CRR
            Table 5 world in which Art. 121(4) is read, and
            ``sa_unrated_institution_sovereign_floor_applies`` the PS1/26-only
            Art. 121(6) floor.
    """
    names = set(schema_names)
    currency = guarantee_currency_expr(names)
    has_trade_lc = "is_short_term_trade_lc" in names
    trade_lc = pl.col("is_short_term_trade_lc").eq_missing(True) if has_trade_lc else pl.lit(False)

    # Art. 121(4) is read only where the regime prices an unrated institution off
    # CRR Table 5; under Basel 3.1 the SCRA grade does, and the B31 pack carries no
    # trade-finance bound. The predicate dereferences both the trade-LC flag and
    # maturity_date, so it is built only where the frame carries both.
    is_trade_finance = pl.lit(False)
    if (
        has_trade_lc
        and "maturity_date" in names
        and not pack.feature("sa_revised_risk_weight_tables")
    ):
        is_trade_finance = crr_art_121_4_trade_finance_expr(
            reporting_date,
            float(pack.scalar("sa_unrated_institution_trade_finance_max_residual_maturity_years")),
            residual_col="residual_maturity_years" if "residual_maturity_years" in names else None,
        )

    is_uk_sterling = pl.lit(False)
    if currency is not None:
        is_uk_sterling = with_funding_limb(
            pl.col(_GUARANTOR_COUNTRY_COL).eq_missing("GB") & currency.eq_missing("GBP"),
            currency,
            funding_currency_expr(names),
        )

    original = (
        pl.col("original_maturity_years")
        if "original_maturity_years" in names
        else pl.lit(None, dtype=pl.Float64)
    )
    sovereign_floor = None
    if currency is not None and pack.feature("sa_unrated_institution_sovereign_floor_applies"):
        sovereign_floor = _sovereign_floor_predicate(original, currency, trade_lc, pack)

    # SA retains the calendar comparison before imputing years from day count.
    # An IRB or standalone caller can reach substitution before any SA pass.
    short_maturity = (
        pl.col(PSE_SHORT_ORIGINAL_MATURITY)
        if PSE_SHORT_ORIGINAL_MATURITY in names
        else pse_original_maturity_is_short(
            original, dated={"value_date", "maturity_date"} <= names
        )
    )
    return GuarantorSovereignTerms(
        short_original_maturity=short_maturity,
        sovereign_cqs=pl.col(GUARANTOR_SOVEREIGN_CQS_COL),
        is_trade_finance=is_trade_finance,
        is_uk_sterling=is_uk_sterling,
        sovereign_floor=sovereign_floor,
    )


def no_guarantor_sovereign_terms() -> GuarantorSovereignTerms:
    """Terms for a caller with no home-sovereign carrier: an unrated government.

    Every unrated weight then falls to its unrated-central-government residual
    (100%), no sterling relief is shown and no Art. 121(6) floor is evaluated.
    """
    return GuarantorSovereignTerms(
        short_original_maturity=pl.lit(False),
        sovereign_cqs=pl.lit(None, dtype=pl.Int32),
        is_trade_finance=pl.lit(False),
        is_uk_sterling=pl.lit(False),
        sovereign_floor=None,
    )


@cites("CRR Art. 117")
@cites("CRR Art. 121")
def crr_unrated_institution_guarantor_rw_expr(
    terms: GuarantorSovereignTerms, *, hold_trade_finance: bool
) -> pl.Expr:
    """CRR Art. 121(1) Table 5 weight of an unrated institution or non-named MDB.

    Table 5 maps the guarantor's home sovereign CQS 1-6 to 20/50/100/100/100/150%;
    a null CQS is Art. 121(2)'s unrated central government, 100%. The Art. 121(3)
    short-term 20% is NOT here: it leads this weight in
    ``build_institution_guarantor_rw_expr``'s short-term branch, and Art. 117(1)
    denies it to MDBs.

    ``hold_trade_finance`` mirrors the direct institution path
    (``issuer_rating_seniority.crr_unrated_institution_rw_expr``): Art. 121(4) trade
    finance is held out of Table 5 on the 100% residual until P1.326 / P1.338 settle
    its rate. That interim is NOT conservative on the literal reading of Art. 121(4)
    ("Notwithstanding paragraphs 2 and 3", not 1, so Table 5 still governs): at
    sovereign CQS 6 it gives 100% where Table 5 gives 150%. It is unchanged by P1.335
    and pinned as-is so the two paths cannot drift apart; settling the reading is
    P1.338's. The direct MDB path has no such hold-out, so the MDB branch passes
    False.
    """
    unrated_residual = float(INSTITUTION_RISK_WEIGHTS_CRR[CQS.UNRATED])
    table_5 = cqs_table_lookup_expr(
        terms.sovereign_cqs, INSTITUTION_RISK_WEIGHTS_SOVEREIGN_DERIVED, unrated_residual
    )
    if not hold_trade_finance:
        return table_5
    return pl.when(terms.is_trade_finance).then(pl.lit(unrated_residual)).otherwise(table_5)


@cites("CRR Art. 116")
@cites("PS1/26, paragraph 116")
def unrated_pse_guarantor_rw_expr(terms: GuarantorSovereignTerms) -> pl.Expr:
    """Art. 116(1) Table 2 weight of an unrated PSE guarantor.

    Table 2 on the guarantor's home sovereign CQS; 100% where that government is
    unrated (CRR Art. 116(1) last sentence, PS1/26 Art. 116(1)(b)). A third-country
    PSE reaches this only past the Art. 116(5) gate that leads the PSE branch.
    There is no sterling 20%: Art. 115(5) is an RGLA rule.
    """
    return cqs_table_lookup_expr(
        terms.sovereign_cqs, PSE_RISK_WEIGHTS_SOVEREIGN_DERIVED, float(PSE_UNRATED_DEFAULT_RW)
    )


@cites("CRR Art. 115")
@cites("PS1/26, paragraph 115")
def unrated_rgla_guarantor_rw_expr(terms: GuarantorSovereignTerms) -> pl.Expr:
    """Art. 115 weight of an unrated RGLA guarantor.

    Art. 115(5): a UK RGLA denominated and funded in sterling is 20% whatever its
    sovereign's CQS. Otherwise Art. 115(1)(a) Table 1A on the guarantor's home
    sovereign CQS, 100% where that government is unrated (115(1)(a)(ii)); CRR
    Art. 115(1)'s institution treatment gives the same values through Table 5.
    """
    return (
        pl.when(terms.is_uk_sterling)
        .then(pl.lit(float(RGLA_DOMESTIC_CURRENCY_RW)))
        .otherwise(
            cqs_table_lookup_expr(
                terms.sovereign_cqs,
                RGLA_RISK_WEIGHTS_SOVEREIGN_DERIVED,
                float(RGLA_UNRATED_DEFAULT_RW),
            )
        )
    )


@cites("PS1/26, paragraph 121")
@cites("PS1/26, paragraph 114")
def floor_unrated_institution_guarantor_rw_expr(
    institution_rw: pl.Expr, cqs_col: str, terms: GuarantorSovereignTerms
) -> pl.Expr:
    """Apply the PS1/26 Art. 121(6) sovereign floor to an institution guarantor.

    An unrated guarantor (null or non-positive CQS) whose cover meets (a) and (b)
    may not weigh less than its central government under Art. 114(1)/(2): Table 1
    0/20/50/100/100/150% on the guarantor's sovereign CQS, and the Art. 114(1)
    100% where that government is unrated. The value source is Table 1, as on the
    direct path (``engine/sa/sovereign_floor.py``), never the Table 5 / 1A / 2
    sovereign-derived tables: at sovereign CQS 3 the floor is 50%, not 100%.

    "Notwithstanding paragraphs 2 to 5", so the floor also binds over the
    short-term Table 5A weight. Returns ``institution_rw`` unchanged where the
    regime has no floor.
    """
    if terms.sovereign_floor is None:
        return institution_rw
    sovereign_rw = cqs_table_lookup_expr(
        terms.sovereign_cqs,
        CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS,
        float(CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS[CQS.UNRATED]),
    )
    is_unrated = pl.col(cqs_col).is_null() | (pl.col(cqs_col) <= 0)
    return (
        pl.when(is_unrated & terms.sovereign_floor)
        .then(pl.max_horizontal(institution_rw, sovereign_rw))
        .otherwise(institution_rw)
    )


# =============================================================================
# PRIVATE HELPERS
# =============================================================================


def _sovereign_floor_predicate(
    original: pl.Expr, currency: pl.Expr, trade_lc: pl.Expr, pack: ResolvedRulepack
) -> pl.Expr:
    """PS1/26 Art. 121(6)(a) and (b) for the exposure to an institution guarantor.

    (a)(i): the cover is not in the local currency of the guarantor's jurisdiction
    of incorporation — ``guarantor_local_currency``, else the UK / EU member-state
    domestic currency of ``guarantor_country_code``. Where neither is known the
    comparison is null and the floor does not fire, as on the direct path (P1.333).
    (b): not a self-liquidating trade-related contingent item with an ORIGINAL
    maturity of LESS THAN one year (strict ``<``, the pack's
    ``sa_sovereign_floor_trade_exemption_original_maturity_years``). An unknown
    original maturity proves no exemption.
    """
    local_currency = pl.coalesce(
        pl.col(GUARANTOR_LOCAL_CURRENCY_COL),
        country_domestic_currency_expr(_GUARANTOR_COUNTRY_COL),
    )
    is_foreign = currency.ne(local_currency)
    exemption_years = float(
        pack.scalar("sa_sovereign_floor_trade_exemption_original_maturity_years")
    )
    is_exempt = trade_lc & original.is_not_null() & (original < exemption_years)
    return is_foreign & ~is_exempt
