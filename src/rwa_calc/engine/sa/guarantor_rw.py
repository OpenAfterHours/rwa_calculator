"""
Guarantor SA risk-weight expression builders.

Pipeline position:
    Compiled by the guarantee-substitution paths — the IRB branch
    (``engine/irb/guarantee.py::_compute_guarantor_rw_sa``) and the SA
    branch (``engine/sa/rw_adjustments.py::_build_guarantor_rw_expr``). This
    module is the single source for "what SA risk weight does this guarantor
    attract?".

Key responsibilities:
- Reproduce the SA-side guarantor branch chain and order exactly so SA and
  IRB compile the same chain (``build_guarantor_rw_expr``), parameterised on
  column names and caller-owned expressions.
- Drive every regulatory value from the rulepack (CQS risk-weight
  LookupTables + invariant scalars) so the pack is the single source of
  truth and this module declares zero new regulatory literals.
- Delegate institution and corporate pricing to
  ``build_institution_guarantor_rw_expr`` / ``build_corporate_guarantor_rw_expr``.
- Name the optional guarantor carriers the chain reads, and inject them as typed
  nulls for a frame that skipped the CRM guarantee join
  (``ensure_guarantor_rw_columns``).

References:
- CRR Art. 114: central govt / central bank risk weights (incl. 114(4)/(7)
  domestic-currency 0% and the unconditional, regime-invariant 114(3) ECB 0%)
- CRR Art. 115: RGLA risk weights (115(1)(b) Table 1B own-rating; unrated
  115(1)(a) Table 1A / 115(5) on the guarantor's home sovereign, via
  ``engine/sa/guarantor_sovereign.py``)
- CRR Art. 116: PSE risk weights (116(2) Table 2A own-rating; unrated 116(1)
  Table 2 on the guarantor's home sovereign), gated by the 116(5) third-country
  equivalence test on the GUARANTOR's own jurisdiction
- CRR Art. 117: MDB risk weights — 117(1) non-named MDBs take the institution
  treatment (Art. 120/121, no short-term preferential); 117(2) named MDBs 0%.
  The dedicated MDB Table 2B is PRA PS1/26 Art. 117(1)(a)/(b) only.
- CRR Art. 118: international organisations — 0% unconditional
- CRR Art. 119-121: institution risk weights (via
  ``build_institution_guarantor_rw_expr``; the unrated CRR Table 5 weight on the
  guarantor's home sovereign CQS and the PS1/26 Art. 121(6) floor come from
  ``engine/sa/guarantor_sovereign.py``)
- CRR Art. 122: corporate risk weights (via
  ``build_corporate_guarantor_rw_expr``)
- CRR Art. 235 / PRA PS1/26 Art. 235: SA risk-weight substitution method
  (RWSM) for unfunded credit protection — the covered part takes the SA weight
  of a (comparable) direct exposure to the protection provider
- CRR Art. 107(2) / PRA PS1/26 Art. 107(2): a guarantee from a CCP is not a
  trade exposure, so it is priced as an exposure to an institution (qualifying
  CCP) or a corporate (non-qualifying — the class the CRM stage books it in),
  never at the CCR (CRR) Part Art. 306 2% / 4% trade-exposure weights
- PRA PS1/26 Art. 114-122: Basel 3.1 equivalents (PSE / RGLA tables are
  framework-identical; institution ECRA / SCRA, corporate Table 6 and the
  non-named-MDB treatment differ and are selected via ``is_basel_3_1``)
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, cast

import polars as pl
from watchfire import cites

from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.domain.enums import CQS
from rwa_calc.engine.sa.central_bank import ecb_rw_expr, is_ecb_expr
from rwa_calc.engine.sa.guarantor_sovereign import (
    GUARANTOR_LOCAL_CURRENCY_COL,
    GUARANTOR_SOVEREIGN_CQS_COL,
    GuarantorSovereignTerms,
    crr_unrated_institution_guarantor_rw_expr,
    floor_unrated_institution_guarantor_rw_expr,
    no_guarantor_sovereign_terms,
    unrated_pse_guarantor_rw_expr,
    unrated_rgla_guarantor_rw_expr,
)
from rwa_calc.engine.sa.jurisdiction import (
    pse_jurisdiction_not_permitted_expr,
    pse_short_term_eligible_expr,
)
from rwa_calc.rulebook.resolve import resolve

if TYPE_CHECKING:
    from collections.abc import Collection
    from decimal import Decimal

# =============================================================================
# RULEPACK-SOURCED REGULATORY VALUES
#
# The CQS risk-weight LookupTables and invariant SA scalars live in the
# common/CRR/B31 rulepack packs. They are read back here once at module load
# as the canonical Decimal maps / scalars the builders index — keeping the
# pack the single source of truth while the builder bodies stay byte-identical
# (``float(table[key])`` at the same conversion boundary as before).
# =============================================================================

_CRR_PACK = resolve("crr", date(2026, 1, 1))
_B31_PACK = resolve("b31", date(2027, 1, 1))

# CQS-enum-keyed CRR risk-weight tables (Art. 114-122, 129).
_CGCB_RW = cast("dict[CQS, Decimal]", dict(_CRR_PACK.lookup("cgcb_risk_weights").entries))
_MDB_RW = cast("dict[CQS, Decimal]", dict(_CRR_PACK.lookup("mdb_risk_weights_table_2b").entries))
_PSE_OWN_RW = cast(
    "dict[CQS, Decimal]", dict(_CRR_PACK.lookup("pse_risk_weights_own_rating").entries)
)
_RGLA_OWN_RW = cast(
    "dict[CQS, Decimal]", dict(_CRR_PACK.lookup("rgla_risk_weights_own_rating").entries)
)
_CORPORATE_RW = cast("dict[CQS, Decimal]", dict(_CRR_PACK.lookup("corporate_risk_weights").entries))
_INSTITUTION_RW_CRR = cast(
    "dict[CQS, Decimal]", dict(_CRR_PACK.lookup("institution_rw_crr").entries)
)
_INSTITUTION_SHORT_TERM_RW_CRR = cast(
    "dict[CQS, Decimal]", dict(_CRR_PACK.lookup("institution_short_term_rw_crr").entries)
)

# Basel-3.1 institution ECRA tables (PS1/26 Art. 120) — sourced from the B31 overlay.
_INSTITUTION_RW_B31_ECRA = cast(
    "dict[CQS, Decimal]", dict(_B31_PACK.lookup("institution_rw_b31_ecra").entries)
)
_INSTITUTION_SHORT_TERM_RW_B31_ECRA = cast(
    "dict[CQS, Decimal]", dict(_B31_PACK.lookup("institution_short_term_rw_b31_ecra").entries)
)

# Basel-3.1 SCRA grade -> RW (PS1/26 Art. 121, str-keyed) and corporate Table 6
# (PS1/26 Art. 122(2), raw int|None keys).
_B31_SCRA_RW = cast("dict[str, Decimal]", dict(_B31_PACK.lookup("b31_scra_risk_weights").entries))
_B31_SCRA_SHORT_TERM_RW = cast(
    "dict[str, Decimal]", dict(_B31_PACK.lookup("b31_scra_short_term_risk_weights").entries)
)
_B31_CORPORATE_RW = cast(
    "dict[int | None, Decimal]", dict(_B31_PACK.lookup("b31_corporate_risk_weights").entries)
)

# Invariant SA risk-weight scalars (Decimal, float()-ed inline by the builders).
_IO_ZERO_RW: Decimal = _CRR_PACK.scalar_param("io_zero_rw").value
_MDB_NAMED_ZERO_RW: Decimal = _CRR_PACK.scalar_param("mdb_named_zero_rw").value
_MDB_UNRATED_RW: Decimal = _CRR_PACK.scalar_param("mdb_unrated_rw").value
_PSE_NON_EQUIVALENT_JURISDICTION_RW: Decimal = _CRR_PACK.scalar_param(
    "pse_non_equivalent_jurisdiction_rw"
).value

# The optional guarantor carriers the builder reads, injected as typed nulls by
# ``ensure_guarantor_rw_columns`` on a frame that skipped the CRM guarantee join
# (a hand-built unit frame). Null is the conservative reading of each: no country
# cannot prove UK-ness; no equivalence flag is NOT equivalent (CRR Art. 116(5)
# 100% for a non-GB PSE guarantor); no SCRA grade is Grade C; no sovereign CQS is
# an unrated central government (100% under Art. 121(2) / 116(1) / 115(1)(a), and
# the Art. 114(1) 100% for the Art. 121(6) floor); no local currency defers to the
# UK / EU domestic currency of the guarantor's country.
_GUARANTOR_RW_OPTIONAL_COLUMNS: dict[str, ColumnSpec] = {
    "guarantor_country_code": ColumnSpec(pl.String, required=False),
    "guarantor_is_equivalent_jurisdiction": ColumnSpec(pl.Boolean, required=False),
    "guarantor_scra_grade": ColumnSpec(pl.String, required=False),
    GUARANTOR_SOVEREIGN_CQS_COL: ColumnSpec(pl.Int32, required=False),
    GUARANTOR_LOCAL_CURRENCY_COL: ColumnSpec(pl.String, required=False),
}


@cites("CRR Art. 114")
@cites("CRR Art. 114(3)")
@cites("PS1/26, paragraph 114")
@cites("CRR Art. 115")
@cites("CRR Art. 116")
@cites("CRR Art. 116(5)")
@cites("CRR Art. 117")
@cites("PS1/26, paragraph 117")
@cites("CRR Art. 118")
@cites("CRR Art. 121")
@cites("PS1/26, paragraph 121")
@cites("CRR Art. 235")
@cites("PS1/26, paragraph 235")
def build_guarantor_rw_expr(
    *,
    exposure_class_col: str,
    entity_type_col: str,
    cqs_col: str,
    country_code_col: str,
    equivalence_col: str,
    scra_grade_col: str,
    is_basel_3_1: bool,
    domestic_cgcb_expr: pl.Expr | None = None,
    short_term_flag_col: str | None = None,
    no_guarantee_expr: pl.Expr | None = None,
    sovereign: GuarantorSovereignTerms | None = None,
) -> pl.Expr:
    """Build the full when/then chain that maps a guarantor to its SA RW.

    Dispatches on the guarantor's SA exposure class (derived from
    the run pack's ``entity_type_to_sa_class`` by the caller — e.g. the CRM processor)
    rather than regex on entity_type, ensuring all valid entity types are
    covered. Reproduces the SA-side reference chain
    (``engine/sa/rw_adjustments.py::_build_guarantor_rw_expr``) branch-for-branch.

    Branch order (first match wins):
        no guarantee -> null (only when ``no_guarantee_expr`` is supplied)
        ECB (Art. 114(3)) -> 0%, whatever its CQS, country or currency
        domestic CGCB sovereign (Art. 114(4)/(7)) -> 0%
        CGCB CQS table (Art. 114 Table 1)
        International Organisation (Art. 118) -> 0%
        Named MDB (Art. 117(2)) -> 0%
        Non-named MDB (Art. 117(1)) — PS1/26 Table 2B under Basel 3.1;
            institution treatment (Art. 120 Table 3 / Art. 121(1) Table 5 on
            the guarantor's home sovereign CQS, no short-term preferential)
            under CRR
        Institution (ECRA / SCRA via build_institution_guarantor_rw_expr —
            short-term Art. 120(2) Table 4 when ``short_term_flag_col``
            evaluates True, otherwise long-term Table 3; an unrated CRR
            guarantor takes Art. 121(1) Table 5 on its home sovereign CQS, and
            an unrated Basel 3.1 guarantor the PS1/26 Art. 121(6) floor)
        Third-country PSE without equivalence (Art. 116(5)) -> 100%
        PSE (Art. 116(2) Table 2A; Art. 116(1) Table 2 on the guarantor's home
            sovereign CQS for unrated)
        RGLA (Art. 115(1)(b) Table 1B; Art. 115(5) UK sterling 20%, else
            Art. 115(1)(a) Table 1A on the guarantor's home sovereign CQS, for
            unrated)
        Corporate (Art. 122 corporate CQS table)
        else -> null (no substitution)

    The ECB branch leads the CGCB branches because Art. 114(3) carries neither
    a rating limb nor a currency limb, and Art. 235(3) restricts only the
    114(4)/(7) treatments to domestic-currency guarantees funded in that
    currency — so an ECB guarantee is 0% where the domestic test fails and at
    every CQS. It keys on the GUARANTOR entity type (``entity_type_col``), never
    on the obligor's ``cp_entity_type``, and never on country or currency (the
    ECB is supranational).

    An empty (or null) guarantor class prices nothing: every branch requires a
    class, including the two that also read the entity type (ECB, named MDB).
    That is how a guarantor declined by the Art. 201 gate
    (``engine/crm/guarantor_eligibility.py``), which clears the class, and an
    unmapped guarantor both reach null and so no substitution on the SA and
    IRB paths alike.

    There is no CCP branch. Art. 235(1) prices the covered part at "the risk
    weight of a comparable direct exposure to the protection provider" under the
    SA, and a guarantee is not a trade exposure: Art. 107(2)(a) makes it an
    exposure to an institution for a qualifying CCP, (b) to a corporate for any
    other. The CRM stage books a ``ccp`` guarantor in that class
    (``guarantor_eligibility.demote_non_qualifying_ccp_guarantors``), so the
    institution and corporate branches below price it; the Art. 306 2% / 4%
    trade-exposure weights apply to SA-CCR / FCCM trade rows only
    (``engine/sa/ccp_exposures.py``) (P1.396).

    The Art. 116(5) gate leads the PSE branches, as it leads the direct PSE
    chain in ``sa/risk_weights.py``: CRR Art. 235(1) prices the covered part at
    "the risk weight of exposures to the protection provider as specified under
    Chapter 2" and PS1/26 Art. 235(1)(a) at "the risk weight of a comparable
    direct exposure to the protection provider", and a direct exposure to a
    third-country PSE with no equivalence determination is weighted "Otherwise
    ... 100 %" (CRR Art. 116(5), which survives Basel 3.1 — PS1/26 Art. 116(3A)
    cross-refers to it and Art. 116(5) reads "[Note: Provision not in PRA
    Rulebook]"). The flat 100% suppresses Table 2A whatever the rating, so it
    raises a CQS1-3 guarantor to 100% and lowers a CQS6 one from 150%. It tests
    the GUARANTOR's own ``country_code_col`` / ``equivalence_col``, with the
    direct path's null rules: a null country cannot prove UK-ness and a null
    flag is not an assertion. It is PSE-only — Art. 115 has no equivalent
    residual, so the RGLA branch below, which shares Table 2A's values and the
    unrated fallback, is deliberately ungated.

    An unrated institution, non-named MDB (CRR), PSE or RGLA guarantor is priced
    off its OWN home central government's CQS (``guarantor_sovereign_cqs``,
    joined off the guarantor's counterparty row), exactly as the direct path
    prices a counterparty off ``cp_sovereign_cqs``; a null CQS is an unrated
    government, 100%. The terms come in through ``sovereign``
    (``engine/sa/guarantor_sovereign.py``); ``None`` reads as no carrier at all.
    This replaces the earlier guarantor-only approximation — a flat 100% for a
    CRR unrated institution or MDB, and "GB -> 20%, else 100%" for an unrated
    PSE / RGLA, which assumed a UK sovereign CQS the input never stated (P1.335).

    Args:
        exposure_class_col: Name of the guarantor SA exposure-class column
            (e.g. ``guarantor_exposure_class``).
        entity_type_col: Name of the guarantor entity-type column — used for
            the Art. 114(3) ECB (``central_bank_ecb``) branch and the named-MDB
            (``mdb_named``) carve-out.
        cqs_col: Name of the integer guarantor CQS column.
        country_code_col: Name of the guarantor country-code column — drives
            the Art. 116(5) gate.
        equivalence_col: Name of the guarantor's Boolean
            ``is_equivalent_jurisdiction`` carrier (null = not equivalent),
            read by the Art. 116(5) PSE gate only.
        scra_grade_col: Name of the guarantor SCRA-grade column threaded
            into ``build_institution_guarantor_rw_expr`` for the B31 unrated
            institution dispatch.
        is_basel_3_1: Select PS1/26 tables (institution ECRA / corporate
            Table 6 / MDB Table 2B) when True, CRR tables when False — for
            MDBs that means the Art. 117(1) institution treatment, since CRR
            has no MDB table. PSE / RGLA / IO values are
            framework-identical. Threaded by both live call sites from the
            cited ``sa_revised_risk_weight_tables`` pack Feature.
        domestic_cgcb_expr: Caller-supplied Art. 114(4)/(7) domestic-currency
            test (SA and IRB derive domesticity differently). ``None``
            disables the domestic 0% branch (treated as never-domestic).
        short_term_flag_col: Optional Boolean column routing institution
            guarantors to the Art. 120(2) Table 4 short-term dicts. The IRB
            chain passes ``None`` today.
        no_guarantee_expr: Caller-owned leading guard — rows where it
            evaluates True yield null (no substitution priced). ``None``
            omits the guard (the chain prices every row).
        sovereign: The guarantor's home-sovereign terms
            (``guarantor_sovereign.guarantor_sovereign_terms``) — its sovereign
            CQS, the Art. 121(4) trade-finance and Art. 115(5) sterling
            predicates and the PS1/26 Art. 121(6) floor predicate. ``None`` reads
            as an unrated government with no sterling relief and no floor.

    Returns:
        Float64 Polars expression evaluating to the guarantor's SA RW, or
        null where no substitution treatment exists.
    """
    gec = pl.col(exposure_class_col).fill_null("")
    terms = sovereign if sovereign is not None else no_guarantor_sovereign_terms()

    cgcb_unrated = float(_CGCB_RW[CQS.UNRATED])

    is_domestic_guarantor = domestic_cgcb_expr if domestic_cgcb_expr is not None else pl.lit(False)
    skip_substitution = no_guarantee_expr if no_guarantee_expr is not None else pl.lit(False)

    return (
        pl.when(skip_substitution)
        .then(pl.lit(None).cast(pl.Float64))
        # Art. 114(3): the ECB -> 0%, unconditionally (P1.358). Ahead of the
        # domestic and Table 1 branches; keyed on the GUARANTOR entity type —
        # ``is_ecb_expr``'s default column is the obligor's — and gated on the
        # class, so an Art. 201-declined guarantor still prices nothing.
        .when((gec == "central_govt_central_bank") & is_ecb_expr(entity_type_col))
        .then(ecb_rw_expr())
        # Art. 114(4)/(7): Domestic sovereign -> 0% regardless of CQS.
        .when((gec == "central_govt_central_bank") & is_domestic_guarantor)
        .then(pl.lit(0.0))
        # CGCB guarantors via CQS (Table 1 — sovereign weights).
        .when(gec == "central_govt_central_bank")
        .then(
            _cqs_table_lookup_expr(
                cqs_col,
                _CGCB_RW,
                cgcb_unrated,
            )
        )
        # International Organisation (Art. 118): 0% unconditional.
        .when(gec == "international_organisation")
        .then(pl.lit(float(_IO_ZERO_RW)))
        # Named MDB (Art. 117(2)): 0% unconditional.
        .when((gec == "mdb") & (pl.col(entity_type_col).fill_null("") == "mdb_named"))
        .then(pl.lit(float(_MDB_NAMED_ZERO_RW)))
        # Rated / unrated non-named MDB (Art. 117(1)) — framework-divergent:
        #   PS1/26 Art. 117(1)(a)/(b): the dedicated Basel 3.1 MDB Table 2B
        #     (CQS2 30%, unrated 50%).
        #   CRR Art. 117(1): non-named MDBs "shall be treated in the same manner
        #     as exposures to institutions" — Art. 120 Table 3 when rated,
        #     Art. 121(1) Table 5 on the MDB's home sovereign CQS otherwise
        #     (Art. 121(2) 100% when that government is unrated). There is no
        #     MDB table in CRR. The Art. 119(2)/120(2)/121(3) short-term
        #     preferential "shall not be applied", so ``short_term_flag_col`` is
        #     deliberately NOT threaded into this branch (unlike the institution
        #     branch below). Mirrors the direct, non-guarantor CRR MDB path in
        #     ``sa/risk_weights.py::_apply_crr_risk_weight_overrides`` (P1.253).
        .when(gec == "mdb")
        .then(
            _cqs_table_lookup_expr(
                cqs_col,
                _MDB_RW,
                float(_MDB_UNRATED_RW),
            )
            if is_basel_3_1
            else build_institution_guarantor_rw_expr(
                cqs_col,
                is_basel_3_1=False,
                unrated_long_term=crr_unrated_institution_guarantor_rw_expr(
                    terms, hold_trade_finance=False
                ),
            )
        )
        # Institution guarantors — RW driven from institution_rw_crr /
        # institution_rw_b31_ecra so the pack remains the single source of
        # truth. When the short-term flag evaluates True (CRR/PS1/26
        # Art. 120(2)), the short-term Table 4 dicts apply instead. A qualifying
        # CCP guarantor is priced here (Art. 107(2)(a)). Unrated: CRR Art. 121(1)
        # Table 5 on the guarantor's home sovereign CQS behind the Art. 121(3)
        # short-term branch; Basel 3.1 SCRA, floored by PS1/26 Art. 121(6).
        .when(gec == "institution")
        .then(
            floor_unrated_institution_guarantor_rw_expr(
                build_institution_guarantor_rw_expr(
                    cqs_col,
                    is_basel_3_1,
                    short_term_flag_col=short_term_flag_col,
                    scra_grade_col=scra_grade_col,
                    unrated_long_term=None
                    if is_basel_3_1
                    else crr_unrated_institution_guarantor_rw_expr(terms, hold_trade_finance=True),
                ),
                cqs_col,
                terms,
            )
        )
        # Art. 116(5): a third-country PSE guarantor with no equivalence
        # determination is a 100% direct exposure, so it substitutes at 100%
        # whatever its rating. Must precede the Table 2A branch below; keyed on
        # the GUARANTOR's jurisdiction columns, never the obligor's cp_* ones.
        .when(
            (gec == "pse") & pse_jurisdiction_not_permitted_expr(country_code_col, equivalence_col)
        )
        .then(pl.lit(float(_PSE_NON_EQUIVALENT_JURISDICTION_RW)))
        .when(
            (gec == "pse")
            & pse_short_term_eligible_expr(
                terms.short_original_maturity, country_col=country_code_col
            )
        )
        .then(pl.lit(float(_CRR_PACK.scalar("pse_short_term_rw"))))
        # PSE guarantors — Art. 116(2) Table 2A for rated; unrated, Art. 116(1)
        # Table 2 on the guarantor's home sovereign CQS.
        .when(gec == "pse")
        .then(
            _cqs_table_lookup_expr(
                cqs_col,
                _PSE_OWN_RW,
                unrated_pse_guarantor_rw_expr(terms),
            )
        )
        # RGLA guarantors — Art. 115(1)(b) Table 1B for rated; unrated, Art. 115(5)
        # UK sterling 20%, else Art. 115(1)(a) Table 1A on the home sovereign CQS.
        .when(gec == "rgla")
        .then(
            _cqs_table_lookup_expr(
                cqs_col,
                _RGLA_OWN_RW,
                unrated_rgla_guarantor_rw_expr(terms),
            )
        )
        # Corporate guarantors — Art. 122 corporate CQS table (a non-qualifying
        # CCP guarantor too, Art. 107(2)(b)).
        # Basel 3.1 (PRA PS1/26 Art. 122(2) Table 6): CQS3 = 75% (CRR: 100%);
        # PRA retains CQS5 = 150%. Gated on framework so CRR runs are
        # unchanged.
        .when(gec.is_in(["corporate", "corporate_sme"]))
        .then(build_corporate_guarantor_rw_expr(cqs_col, is_basel_3_1))
        .otherwise(pl.lit(None).cast(pl.Float64))
    )


def ensure_guarantor_rw_columns(lf: pl.LazyFrame, present: Collection[str]) -> pl.LazyFrame:
    """Inject, as typed nulls, the optional guarantor carriers the builder reads.

    The CRM guarantee join (``engine/crm/guarantees.py``) emits every one of them
    on a production frame; a frame that skipped it — a unit test's hand-built
    frame, a direct calculator invocation — may lack them. Both callers of
    ``build_guarantor_rw_expr`` (the SA and the IRB substitution paths) call this
    first so the chain never references a missing column, and an ABSENT carrier
    reads exactly like a NULL one. ``present`` is the caller's already-resolved
    column list.
    """
    return ensure_columns(lf, _GUARANTOR_RW_OPTIONAL_COLUMNS, present=present)


@cites("CRR Art. 119")
@cites("CRR Art. 120")
@cites("CRR Art. 121")
def build_institution_guarantor_rw_expr(
    cqs_col: str,
    is_basel_3_1: bool,
    short_term_flag_col: str | None = None,
    scra_grade_col: str | None = None,
    unrated_long_term: pl.Expr | None = None,
) -> pl.Expr:
    """Build a CQS → institution risk weight expression from the canonical tables.

    Used by SA and IRB guarantee substitution to look up the RW to apply to the
    guaranteed portion when the guarantor is an institution. Drives values from
    ``institution_rw_crr`` / ``institution_rw_b31_ecra`` (long-term, Art. 120
    Table 3) or ``institution_short_term_rw_crr`` /
    ``institution_short_term_rw_b31_ecra`` (short-term, Art. 120(2) Table 4) so
    there is a single source of truth.

    Args:
        cqs_col: Name of the integer CQS column on the frame.
        is_basel_3_1: Select PS1/26 ECRA table when True, CRR Art. 120 Table 3
            when False.
        short_term_flag_col: Optional name of a Boolean column. When provided,
            rows where the column evaluates True route to the Art. 120(2)
            Table 4 short-term dict (residual maturity ≤ 3 months); rows where
            the column is False or null use the long-term Table 3 dict.
        scra_grade_col: Optional name of a Utf8 column carrying the guarantor's
            SCRA grade ("A" / "A_ENHANCED" / "B" / "C"). When provided AND
            ``is_basel_3_1`` is True, rows whose CQS column is null (i.e.
            unrated under ECRA) dispatch via PRA PS1/26 Art. 121 Table 5 SCRA
            grades using ``b31_scra_risk_weights`` (long-term) or
            ``b31_scra_short_term_risk_weights`` (short-term branch when the
            ``short_term_flag_col`` evaluates True). A null/missing SCRA grade
            falls back to ``b31_scra_risk_weights["C"]`` per CRE20.21
            conservative-fallback. The CRR path and the rated B31 path
            (CQS 1-6) are entirely unaffected.
        unrated_long_term: Optional weight for a LONG-TERM row whose CQS is not
            1-6 (unrated), in place of the table's ``UNRATED`` entry and ahead
            of nothing else: the short-term branch keeps its own unrated value
            (CRR Art. 121(3) 20%), and an SCRA-dispatched Basel 3.1 row never
            reaches it. The guarantor chain passes CRR Art. 121(1) Table 5 on
            the guarantor's home sovereign CQS; the Art. 232 deposit-holder and
            direct-MDB callers pass nothing and keep the table value.

    Returns:
        Float64 Polars expression evaluating to the institution RW.
    """
    long_term = _INSTITUTION_RW_B31_ECRA if is_basel_3_1 else _INSTITUTION_RW_CRR
    short_term = (
        _INSTITUTION_SHORT_TERM_RW_B31_ECRA if is_basel_3_1 else _INSTITUTION_SHORT_TERM_RW_CRR
    )
    col = pl.col(cqs_col)
    use_scra = is_basel_3_1 and scra_grade_col is not None

    def _scra_branch(table: dict[str, Decimal]) -> pl.Expr:
        scra = pl.col(cast("str", scra_grade_col))
        # CRE20.21 conservative fallback: null/missing SCRA grade -> Grade C.
        return (
            pl.when(scra == "A_ENHANCED")
            .then(pl.lit(float(table["A_ENHANCED"])))
            .when(scra == "A")
            .then(pl.lit(float(table["A"])))
            .when(scra == "B")
            .then(pl.lit(float(table["B"])))
            .otherwise(pl.lit(float(table["C"])))
        )

    def _branch(
        table: dict[CQS, Decimal], scra_table: dict[str, Decimal], unrated: pl.Expr | None
    ) -> pl.Expr:
        rated = (
            pl.when(col == 1)
            .then(pl.lit(float(table[CQS.CQS1])))
            .when(col == 2)
            .then(pl.lit(float(table[CQS.CQS2])))
            .when(col == 3)
            .then(pl.lit(float(table[CQS.CQS3])))
            .when(col.is_in([4, 5]))
            .then(pl.lit(float(table[CQS.CQS4])))
            .when(col == 6)
            .then(pl.lit(float(table[CQS.CQS6])))
            .otherwise(unrated if unrated is not None else pl.lit(float(table[CQS.UNRATED])))
        )
        if not use_scra:
            return rated
        # B31 + SCRA available: route unrated (null CQS) rows via SCRA grades.
        return pl.when(col.is_null()).then(_scra_branch(scra_table)).otherwise(rated)

    long_branch = _branch(long_term, _B31_SCRA_RW, unrated_long_term)
    short_branch = _branch(short_term, _B31_SCRA_SHORT_TERM_RW, None)

    if short_term_flag_col is None:
        return long_branch

    is_short_term = pl.col(short_term_flag_col).fill_null(False)
    return pl.when(is_short_term).then(short_branch).otherwise(long_branch)


@cites("CRR Art. 122")
def build_corporate_guarantor_rw_expr(
    cqs_col: str,
    is_basel_3_1: bool,
) -> pl.Expr:
    """Build a CQS → corporate risk weight expression from the canonical tables.

    Used by SA and IRB guarantee substitution to look up the RW to apply to the
    guaranteed portion when the guarantor is a corporate. Drives values from
    ``corporate_risk_weights`` (CRR Art. 122 Table 5) or
    ``b31_corporate_risk_weights`` (PRA PS1/26 Art. 122(2) Table 6) so there is
    a single source of truth — and B3.1 corporate CQS3 correctly maps to 75%
    (Table 6) instead of CRR Table 5's 100%.

    Args:
        cqs_col: Name of the integer CQS column on the frame.
        is_basel_3_1: Select PS1/26 Art. 122(2) Table 6 when True, CRR Art. 122
            Table 5 when False.

    Returns:
        Float64 Polars expression evaluating to the corporate RW.
    """
    col = pl.col(cqs_col)
    if is_basel_3_1:
        rw_1 = float(_B31_CORPORATE_RW[1])
        rw_2 = float(_B31_CORPORATE_RW[2])
        rw_3 = float(_B31_CORPORATE_RW[3])
        rw_4 = float(_B31_CORPORATE_RW[4])
        rw_5 = float(_B31_CORPORATE_RW[5])
        rw_6 = float(_B31_CORPORATE_RW[6])
        rw_unrated = float(_B31_CORPORATE_RW[None])
    else:
        rw_1 = float(_CORPORATE_RW[CQS.CQS1])
        rw_2 = float(_CORPORATE_RW[CQS.CQS2])
        rw_3 = float(_CORPORATE_RW[CQS.CQS3])
        rw_4 = float(_CORPORATE_RW[CQS.CQS4])
        rw_5 = float(_CORPORATE_RW[CQS.CQS5])
        rw_6 = float(_CORPORATE_RW[CQS.CQS6])
        rw_unrated = float(_CORPORATE_RW[CQS.UNRATED])

    return (
        pl.when(col == 1)
        .then(pl.lit(rw_1))
        .when(col == 2)
        .then(pl.lit(rw_2))
        .when(col == 3)
        .then(pl.lit(rw_3))
        .when(col == 4)
        .then(pl.lit(rw_4))
        .when(col == 5)
        .then(pl.lit(rw_5))
        .when(col == 6)
        .then(pl.lit(rw_6))
        .otherwise(pl.lit(rw_unrated))
    )


# =============================================================================
# PRIVATE HELPERS
# =============================================================================


def _cqs_table_lookup_expr(
    cqs_col: str,
    table: dict[CQS, Decimal],
    unrated_default: pl.Expr | float,
) -> pl.Expr:
    """Build a when/then chain mapping a CQS-bearing column to RW from a CQS table.

    Parameterised on the CQS source column so it can drive any CQS-keyed
    regulatory table (CGCB Art. 114, MDB Table 2B Art. 117(1), PSE Table 2A
    Art. 116(2), RGLA Table 1B Art. 115(1)(b)). Caller controls the unrated
    fallback (constant or Polars expression).
    """
    cqs_order: list[CQS] = [CQS.CQS1, CQS.CQS2, CQS.CQS3, CQS.CQS4, CQS.CQS5, CQS.CQS6]
    expr = pl.when(pl.col(cqs_col) == int(cqs_order[0])).then(pl.lit(float(table[cqs_order[0]])))
    for cqs_val in cqs_order[1:]:
        expr = expr.when(pl.col(cqs_col) == int(cqs_val)).then(pl.lit(float(table[cqs_val])))
    if isinstance(unrated_default, pl.Expr):
        return expr.otherwise(unrated_default)
    return expr.otherwise(pl.lit(unrated_default))
