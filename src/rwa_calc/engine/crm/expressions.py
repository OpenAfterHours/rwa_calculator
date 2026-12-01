"""
Polars expression builders for CRM collateral and beneficiary classification.

Holds the Polars expression builders used across the CRM pipeline to
classify collateral into regulatory categories, derive supervisory LGD,
overcollateralisation ratios, and minimum collateralisation thresholds
per row, plus the waterfall ordering (WATERFALL_ORDER) and allocation
column naming (CRM_ALLOC_COLUMNS) that drive the Art. 231 sequential
fill in collateral.py.

Sibling modules providing the data this module consumes:
- data/schemas.py: input-domain collateral type-set lists and the
  canonical collateral_type -> category mapping
- rulebook/packs/{common,b31}.py: regulatory values (supervisory LGD,
  overcollateralisation ratios, minimum collateralisation thresholds,
  zero-haircut sovereign CQS cap) carrying citations, read per-run via
  rulebook.resolve

References:
    CRR Art. 161, 224, 230, 231: Supervisory LGD, haircuts,
        overcollateralisation, waterfall
    CRE22.52-53, CRE32.9-12: Basel 3.1 equivalents
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.data.schemas import (
    BOND_COLLATERAL_TYPES,
    CCR_ENGINE_RISK_TYPES,
    COVERED_BOND_COLLATERAL_TYPES,
    FINANCIAL_COLLATERAL_TYPES,
    LIFE_INSURANCE_COLLATERAL_TYPES,
    OTHER_PHYSICAL_COLLATERAL_TYPES,
    REAL_ESTATE_COLLATERAL_TYPES,
    RECEIVABLE_COLLATERAL_TYPES,
    RECOGNISED_COLLATERAL_TYPES,
)
from rwa_calc.domain.enums import ApproachType
from rwa_calc.engine.crm.eligibility import normalise_collateral_type_expr
from rwa_calc.engine.kernels.allocation import (
    beneficiary_level_expr as kernel_beneficiary_level_expr,
)
from rwa_calc.rulebook.compile import lookup_float_map

if TYPE_CHECKING:
    from collections.abc import Collection

    from rwa_calc.rulebook.resolve import ResolvedRulepack

#: The loan-table collateral pooling basis / membership columns
#: ``with_crm_pool_basis`` writes (scratch; dropped by the collateral step).
CRM_POOL_BASIS = "_crm_pool_basis"
CRM_POOL_MEMBER = "_crm_pool_member"

# ---------------------------------------------------------------------------
# Polars expression builders
# ---------------------------------------------------------------------------


def _coll_type_lower() -> pl.Expr:
    """Lowercase collateral_type expression."""
    return pl.col("collateral_type").str.to_lowercase()


def supervisory_lgd_values(pack: ResolvedRulepack) -> dict[str, float]:
    """Project the canonical ``firb_supervisory_lgd`` table to CRM simple categories.

    Reproduces the CRM-shape LGD dict (financial / receivables / real_estate /
    other_physical / unsecured / covered_bond / life_insurance, plus
    ``unsecured_fse`` under Basel 3.1 and the CRR Art. 230 Table 5
    ``*_subordinated`` secured-portion LGDS) from the single FIRB-granularity
    DecisionTable — one source of truth across the CRM and IRB-direct shapes.
    """
    rows = {keys: float(value) for keys, value in pack.decision("firb_supervisory_lgd").rows}
    values = {
        "financial": rows[("financial_collateral", "senior", False)],
        "receivables": rows[("receivables", "senior", False)],
        "real_estate": rows[("residential_re", "senior", False)],
        "other_physical": rows[("other_physical", "senior", False)],
        "unsecured": rows[("unsecured", "senior", False)],
        "covered_bond": rows[("covered_bond", "senior", False)],
        "life_insurance": rows[("life_insurance", "senior", False)],
    }
    # FSE senior unsecured exists only where the regime splits FSE (Basel 3.1).
    unsecured_fse = rows.get(("unsecured", "senior", True))
    if unsecured_fse is not None and unsecured_fse != values["unsecured"]:
        values["unsecured_fse"] = unsecured_fse
    # CRR Art. 230 Table 5 subordinated secured-portion LGDS (dropped under B31).
    for crm_key, ct in (
        ("receivables_subordinated", "receivables"),
        ("real_estate_subordinated", "residential_re"),
        ("other_physical_subordinated", "other_physical"),
    ):
        sub = rows.get((ct, "subordinated", False))
        if sub is not None:
            values[crm_key] = sub
    return values


def subordinated_unsecured_lgd(pack: ResolvedRulepack) -> float:
    """The F-IRB subordinated unsecured supervisory LGD (Art. 161(1)(b), 75%).

    Sourced from the canonical ``firb_supervisory_lgd`` table's
    ``(unsecured, subordinated, …)`` row; regime-invariant (75% under both CRR
    and Basel 3.1). Replaces the historical hardcoded ``pl.lit(0.75)``
    subordinated literals in the collateral / no-collateral LGD waterfall.
    """
    rows = {keys: float(value) for keys, value in pack.decision("firb_supervisory_lgd").rows}
    return rows[("unsecured", "subordinated", False)]


@cites("CRR Art. 223(4)")
@cites("PS1/26 Art. 230(1)")
def lgd_star_exposure_basis_expr(
    *, has_volatility_haircut: bool = True, basis: str = "ead_for_crm"
) -> pl.Expr:
    """The Art. 230(1) exposure basis E' = E x (1 + HE) that LGD* divides by.

    ``E`` is ``ead_for_crm``, the CCF=100% exposure value (CRR Art. 223(4) /
    PS1/26 Art. 223(4)) — NOT the post-CCF ``ead_gross``: an off-balance-sheet
    item enters credit risk mitigation at 100% of nominal, so the collateral
    shares that weight the LGD* blend are shares of the pre-CCF basis. ``HE``
    is the exposure's own volatility haircut (Art. 223(5)), non-zero only where
    the row lends out a debt security, so E' == E on every other row.

    The single home for this quantity: the F-IRB / A-IRB LGD* formula and the
    Art. 161(5)(b) / 164(4)(c) A-IRB LGD *input floor* blend must divide by the
    same basis (``engine/crm/collateral.py``, ``engine/irb/formulas.py``).

    The same E' grosses up the Art. 223(5) E* of the Comprehensive Method, so the
    Basel 3.1 S-TREA leg of an IRB row reads it over that row's SA-equivalent
    Art. 223(4) basis (``engine/crm/sa_equivalent.py``) through ``basis``.

    Args:
        has_volatility_haircut: False where the caller's frame predates the
            ``exposure_volatility_haircut`` column (pre-seal CRM inputs built
            by direct unit-test callers), which is equivalent to HE = 0.
        basis: The column holding E — ``ead_for_crm`` unless stated.
    """
    if not has_volatility_haircut:
        return pl.col(basis)
    he_factor = pl.lit(1.0) + pl.col("exposure_volatility_haircut").fill_null(0.0)
    return pl.col(basis) * he_factor


def collateral_lgd_expr(pack: ResolvedRulepack) -> pl.Expr:
    """Build expression mapping collateral_type to supervisory LGD.

    Note: The "otherwise" (unsecured) value uses the non-FSE LGD under Basel 3.1.
    FSE-specific unsecured LGD (45%) is handled at the exposure level in
    collateral.py, not here — this expression is for per-collateral-type LGDS.
    """
    lgd = supervisory_lgd_values(pack)
    ct = _coll_type_lower()
    return (
        pl.when(ct.is_in(LIFE_INSURANCE_COLLATERAL_TYPES))
        .then(pl.lit(lgd["life_insurance"]))
        .when(ct.is_in(FINANCIAL_COLLATERAL_TYPES))
        .then(pl.lit(lgd["financial"]))
        .when(ct.is_in(COVERED_BOND_COLLATERAL_TYPES))
        .then(pl.lit(lgd["covered_bond"]))
        .when(ct.is_in(RECEIVABLE_COLLATERAL_TYPES))
        .then(pl.lit(lgd["receivables"]))
        .when(ct.is_in(REAL_ESTATE_COLLATERAL_TYPES))
        .then(pl.lit(lgd["real_estate"]))
        .when(ct.is_in(OTHER_PHYSICAL_COLLATERAL_TYPES))
        .then(pl.lit(lgd["other_physical"]))
        .otherwise(pl.lit(lgd["unsecured"]))
    )


@cites("PS1/26 Art. 230(1)")
def overcollateralisation_ratio_expr(pack: ResolvedRulepack) -> pl.Expr:
    """Build expression mapping collateral_type to overcollateralisation ratio.

    CRR Art. 230 (Table 5) requires explicit overcollateralisation divisors for
    non-financial collateral (RE/other physical 1.4x, receivables 1.25x).

    PS1/26 Art. 230(1) replaces the CRR step-function with a continuous LGD*
    formula in which the haircut HC is applied multiplicatively at the haircut
    stage; no overcollateralisation divisor is applied for non-financial
    collateral under Basel 3.1. Whether the divisor applies is the regime
    Feature ``firb_overcollateralisation_divisor_applies``; the ratios
    themselves are the regime-invariant ``overcollateralisation_ratios`` lookup.
    """
    if not pack.feature("firb_overcollateralisation_divisor_applies"):
        # PS1/26 Art. 230(1): FCM HC is applied multiplicatively, no
        # overcollateralisation divisor — the ratio is 1.0 for every type.
        return pl.lit(1.0)
    ratios = lookup_float_map(pack.lookup("overcollateralisation_ratios"))
    ct = _coll_type_lower()
    return (
        pl.when(ct.is_in(LIFE_INSURANCE_COLLATERAL_TYPES))
        .then(pl.lit(ratios["life_insurance"]))
        .when(ct.is_in(FINANCIAL_COLLATERAL_TYPES))
        .then(pl.lit(ratios["financial"]))
        .when(ct.is_in(RECEIVABLE_COLLATERAL_TYPES))
        .then(pl.lit(ratios["receivables"]))
        .when(ct.is_in(REAL_ESTATE_COLLATERAL_TYPES))
        .then(pl.lit(ratios["real_estate"]))
        .when(ct.is_in(OTHER_PHYSICAL_COLLATERAL_TYPES))
        .then(pl.lit(ratios["other_physical"]))
        .otherwise(pl.lit(1.0))
    )


@cites("CRR Art. 229")
@cites("PS1/26 Art. 230(2)")
def fcm_non_financial_haircut_expr(pack: ResolvedRulepack) -> pl.Expr:
    """Build expression mapping a non-financial collateral_type to its HC.

    The volatility adjustment on collateral recognised under the F-IRB Foundation
    Collateral Method, from the pack's ``fcm_non_financial_collateral_haircuts``:
    0 under CRR, which values the collateral C itself (Art. 229(1)-(3): property
    at market or mortgage-lending value net of prior claims, receivables at the
    amount receivable, other physical collateral at market value) and reduces it
    only through the Art. 230 Table 5 C* gate and C** divisor; 40% for every type
    under PS1/26 Art. 230(2).

    Keyed on the raw ``collateral_type`` (lower-cased) in the three type sets that
    make up ``NON_FINANCIAL_COLLATERAL_TYPES``, never on the normalised haircut
    lookup token or the CRM category. The lookup token sends every type the
    Art. 224 lookup cannot place (``financial_collateral``, ``covered_bonds``, an
    issuer-less ``bond``, ``ciu``, any unrecognised type) to ``other_physical``;
    the CRM category sends only the issuer-less ``bond`` there. Those rows keep
    the conservative ``unplaced_collateral_haircut``. Null for every other row.
    """
    hc = lookup_float_map(pack.lookup("fcm_non_financial_collateral_haircuts"))
    ct = _coll_type_lower()
    return (
        pl.when(ct.is_in(RECEIVABLE_COLLATERAL_TYPES))
        .then(pl.lit(hc["receivables"]))
        .when(ct.is_in(REAL_ESTATE_COLLATERAL_TYPES))
        .then(pl.lit(hc["real_estate"]))
        .when(ct.is_in(OTHER_PHYSICAL_COLLATERAL_TYPES))
        .then(pl.lit(hc["other_physical"]))
        .otherwise(pl.lit(None, dtype=pl.Float64))
    )


def min_collateralisation_threshold_expr(pack: ResolvedRulepack) -> pl.Expr:
    """Build expression mapping collateral_type to minimum collateralisation threshold.

    Values are the regime-invariant ``min_collateralisation_thresholds`` lookup
    (CRR Art. 230). Whether the 30% C*/C** gate is *applied* is the regime
    Feature ``firb_min_collateralisation_threshold_applies``, checked by the
    caller in ``collateral.py`` (Basel 3.1 skips the gate per PS1/26 Art. 230(1)).
    """
    thresholds = lookup_float_map(pack.lookup("min_collateralisation_thresholds"))
    ct = _coll_type_lower()
    return (
        pl.when(ct.is_in(LIFE_INSURANCE_COLLATERAL_TYPES))
        .then(pl.lit(thresholds["life_insurance"]))
        .when(ct.is_in(FINANCIAL_COLLATERAL_TYPES))
        .then(pl.lit(thresholds["financial"]))
        .when(ct.is_in(RECEIVABLE_COLLATERAL_TYPES))
        .then(pl.lit(thresholds["receivables"]))
        .when(ct.is_in(REAL_ESTATE_COLLATERAL_TYPES))
        .then(pl.lit(thresholds["real_estate"]))
        .when(ct.is_in(OTHER_PHYSICAL_COLLATERAL_TYPES))
        .then(pl.lit(thresholds["other_physical"]))
        .otherwise(pl.lit(0.0))
    )


def is_financial_collateral_type_expr() -> pl.Expr:
    """Build expression returning True for financial collateral types.

    Includes the canonical input type ``bond`` when its ``issuer_type`` resolves
    it to an Art. 197(1)(b)-(d)/(h) debt security (``issued_bond_expr``), so the
    category, the haircut and the SA eligibility read one resolution (review
    CL-11). Reads ``issuer_type``.
    """
    return _coll_type_lower().is_in(FINANCIAL_COLLATERAL_TYPES) | issued_bond_expr()


@cites("CRR Art. 197")
@cites("PS1/26 Art. 197")
def issued_bond_expr() -> pl.Expr:
    """True for a ``bond`` row whose ``issuer_type`` names an Art. 197 issuer class.

    ``bond`` is the canonical input type (``VALID_COLLATERAL_TYPES``); its
    regulatory class is its ISSUER: CRR / PS1/26 Art. 197(1)(b) central
    governments or central banks, (c) institutions, (d) other entities, (h)
    securitisation positions. ``normalise_collateral_type_expr`` already resolves
    ``bond`` + issuer to ``govt_bond`` / ``corp_bond`` / ``securitisation`` for
    the Art. 224 haircut lookup (P1.233); before review CL-11 the CATEGORY ladder
    did not, so a sovereign ``bond`` was "other" on the F-IRB path — gated as
    unattested non-financial collateral (CRM014) or, attested, given the
    other-physical LGDS — while ``government_bond`` took the 0% financial LGDS.
    A ``bond`` with no recognised issuer is not resolved here: it stays what
    the haircut path makes of it, other physical collateral.
    """
    return _coll_type_lower().is_in(BOND_COLLATERAL_TYPES) & normalise_collateral_type_expr().is_in(
        ["govt_bond", "corp_bond", "securitisation"]
    )


def collateral_category_expr() -> pl.Expr:
    """Build expression classifying collateral into COREP categories (C 08.01 cols 0170-0210).

    A ``bond`` is categorised by its issuer (``issued_bond_expr``): financial
    when the issuer resolves it to an Art. 197 debt security, else other
    physical — the class ``normalise_collateral_type_expr`` gives it for the
    haircut. Reads ``issuer_type``.
    """
    ct = _coll_type_lower()
    return (
        pl.when(ct.is_in(LIFE_INSURANCE_COLLATERAL_TYPES))
        .then(pl.lit("life_insurance"))
        .when(ct.is_in(["cash", "deposit"]))
        .then(pl.lit("cash"))
        .when(ct.is_in(COVERED_BOND_COLLATERAL_TYPES))
        .then(pl.lit("covered_bond"))
        .when(ct.is_in(FINANCIAL_COLLATERAL_TYPES) | issued_bond_expr())
        .then(pl.lit("financial"))
        .when(ct.is_in(BOND_COLLATERAL_TYPES))
        .then(pl.lit("other_physical"))
        .when(ct.is_in(RECEIVABLE_COLLATERAL_TYPES))
        .then(pl.lit("receivables"))
        .when(ct.is_in(REAL_ESTATE_COLLATERAL_TYPES))
        .then(pl.lit("real_estate"))
        .when(ct.is_in(OTHER_PHYSICAL_COLLATERAL_TYPES))
        .then(pl.lit("other_physical"))
        .otherwise(pl.lit("other"))
    )


def unrecognised_collateral_type_expr() -> pl.Expr:
    """Build expression flagging a ``collateral_type`` no category set matches.

    The complement of ``collateral_category_expr``'s when-chain: a row this
    returns True for is exactly a row that reaches the ``.otherwise()`` fallback,
    so it is recognised at no LGDS in the Art. 231 waterfall and reports in no
    CRM column. Drives the CRM021 warning (D5).

    Case-insensitive, matching the classification it mirrors. A NULL
    ``collateral_type`` yields NULL rather than True (Kleene ``is_in``), so a
    caller filtering on this expression skips it — nulls are permissive here by
    the project's convention, not flagged as a defect.
    """
    return ~_coll_type_lower().is_in(RECOGNISED_COLLATERAL_TYPES)


@cites("CRR Art. 197")
@cites("PS1/26 Art. 197")
def sa_fccm_type_eligible_expr() -> pl.Expr:
    """True where the collateral TYPE can reduce an SA exposure value (review CL-01).

    The Financial Collateral Comprehensive Method reduces an SA exposure value by
    eligible FINANCIAL collateral only: CRR / PS1/26 Art. 197(1) lists the
    "items [an institution may use] as eligible collateral under all approaches
    and methods" — cash on deposit, debt securities, equities in a main index,
    gold, securitisation positions — and Art. 199(1) admits immovable property,
    receivables and other physical collateral only "in addition ... under the
    IRB Approach" (CRR) / "under the Foundation Collateral Method" (PS1/26).
    Life insurance is other funded protection (Art. 232), weighted rather than
    netted. So ``is_eligible_financial_collateral`` (the firm's Art. 197
    attestation) is honoured only on the cash / financial / covered-bond
    categories of ``collateral_category_expr``; on any other row it is ignored
    and CRM026 says so. An unrecognised type ("other") is not an Art. 197 type
    either. Reads ``issuer_type`` (via the ``bond`` dispatch).
    """
    return collateral_category_expr().is_in(["cash", "financial", "covered_bond"])


@cites("CRR Art. 207")
@cites("PS1/26 Art. 207")
def art207_attested_expr(names: Collection[str]) -> pl.Expr:
    """True where the firm attests a collateral row meets Art. 207(2)-(4).

    CRR Art. 207(1): "Under all approaches and methods, financial collateral and
    gold shall qualify as eligible collateral where all the requirements laid
    down in paragraphs 2 to 4 are met" (correlation, legal certainty, the
    operational requirements). PS1/26 Art. 207(1) names the four methods it
    binds: the Financial Collateral Simple Method, the Comprehensive Method, the
    Foundation Collateral Method and the SFT VaR Method. Paragraph 5 (residual
    maturity) is the Simple Method's alone. ``is_eligible_financial_collateral``
    is that attestation, and this one predicate is what the Comprehensive
    Method's E* (``collateral._apply_collateral_unified``), the Simple Method
    (``simple_method._prepare_eligible_collateral``) and the Foundation
    Collateral Method gate (``art207_unattested_expr``) read.

    A null is unattested. The loader seals an absent or null column to False, so
    on the production path "unset" and "marked as failing" are one population.
    A frame with no flag column at all (a direct caller's) is eligible by type
    alone.
    """
    if "is_eligible_financial_collateral" not in names:
        return pl.lit(True)
    return pl.col("is_eligible_financial_collateral").fill_null(False)


@cites("CRR Art. 207")
@cites("PS1/26 Art. 207")
def art207_unattested_expr(names: Collection[str]) -> pl.Expr:
    """True on a cash / financial row the firm has NOT attested under Art. 207.

    The Foundation Collateral Method's Art. 207 gate (review CL-06, P1.445). The
    cash and financial categories of ``collateral_category_expr`` (the Art. 231
    waterfall's 0% LGDS bucket, ``WATERFALL_ORDER`` suffix ``fin``) are
    recognised only where ``art207_attested_expr`` holds. Covered bonds, life
    insurance and the non-financial categories are outside this gate: they have
    their own routes (Art. 199 via ``is_eligible_irb_collateral``, Art. 232).
    Reads ``collateral_type`` and ``issuer_type``.
    """
    return collateral_category_expr().is_in(["cash", "financial"]) & ~art207_attested_expr(names)


@cites("CRR Art. 223")
@cites("PS1/26, paragraph 191A")
def ccr_engine_row_expr() -> pl.Expr:
    """True on a row the counterparty-credit-risk engines minted (review CL-04 / CC-07).

    SA-CCR derivative netting sets (``CCR_DERIVATIVE``), FCCM SFT netting sets
    (``CCR_SFT``), failed-trade settlement rows (``SETTLEMENT_FAILED_TRADE``)
    and CCP default-fund rows (``CCR_DEFAULT_FUND``) carry an exposure value the
    CCR Part already computed, collateral included. CRR Art. 223(5A): "in the
    case of OTC derivative transactions, institutions using the methods laid
    down in Sections 3, 4 and 5 of Chapter 3 of the Counterparty Credit Risk
    (CRR) Part ... shall take into account the risk-mitigating effects of
    collateral in accordance with the provisions laid down in [those
    Sections]"; PS1/26 Art. 191A(4) applies Arts 192-239 to "funded credit
    protection covering an exposure arising from a derivative instrument listed
    in Annex II of CRR ... solely to the extent provisions elsewhere ...
    cross-refer to such article. Absent such cross-reference, such articles shall
    not apply". So the loan-table collateral pools must not reach these rows.
    A null ``risk_type`` is not a CCR row. Reads ``risk_type``.
    """
    return pl.col("risk_type").cast(pl.String).str.to_uppercase().is_in(CCR_ENGINE_RISK_TYPES)


def with_crm_pool_basis(
    exposures: pl.LazyFrame, *, present: Collection[str] | None = None
) -> pl.LazyFrame:
    """Add the loan-table collateral pooling basis to an exposure frame.

    ``_crm_pool_basis`` is ``ead_for_crm`` (the Art. 223(4) CCF-100% basis every
    collateral pro-rata share is sized on), and 0.0 on a CCR-engine row
    (``ccr_engine_row_expr``); ``_crm_pool_member`` is 1.0 / 0.0 alongside it for
    the direct-level terms. Sharing pools on this basis keeps a CCR row out of
    every denominator, so the lending rows of the same counterparty take the
    whole pledge, and gives the CCR row no share of it. ``risk_type`` is
    injected as a typed null for a direct caller's frame without it.
    """
    exposures = ensure_columns(
        exposures, {"risk_type": ColumnSpec(pl.String, required=False)}, present=present
    )
    is_ccr = ccr_engine_row_expr()
    return exposures.with_columns(
        pl.when(is_ccr).then(pl.lit(0.0)).otherwise(pl.col("ead_for_crm")).alias(CRM_POOL_BASIS),
        pl.when(is_ccr).then(pl.lit(0.0)).otherwise(pl.lit(1.0)).alias(CRM_POOL_MEMBER),
    )


# Waterfall ordering for Art. 231 sequential fill (lowest LGDS first).
# Each tuple: (category_filter_values, lgds_key, aggregate_suffix)
WATERFALL_ORDER: list[tuple[list[str], str, str]] = [
    (["cash", "financial"], "financial", "fin"),
    (["covered_bond"], "covered_bond", "cb"),
    (["receivables"], "receivables", "rec"),
    (["real_estate"], "real_estate", "re"),
    (["other_physical", "other"], "other_physical", "op"),
    (
        ["life_insurance"],
        "life_insurance",
        "li",
    ),  # Art. 232: LGDS = 40% (same as other_physical/CRR)
]

# Per-type allocation column names preserved from the Art. 231 waterfall.
# These encode the dollar amount of EAD absorbed by each collateral category
# in sequential fill order. Used by the A-IRB blended LGD floor (Art. 164(4)(c)).
CRM_ALLOC_COLUMNS: dict[str, str] = {
    "fin": "crm_alloc_financial",
    "cb": "crm_alloc_covered_bond",
    "rec": "crm_alloc_receivables",
    "re": "crm_alloc_real_estate",
    "op": "crm_alloc_other_physical",
    "li": "crm_alloc_life_insurance",
}

# Every per-leg collateral VALUATION carrier, on both reporting bases: the
# adjusted (post-haircut) twins that FIRB / the Foundation Collateral Method
# reports, and the market-value twins that AIRB reports (PS1/26 Annex II cols
# 0180-0210). Currency stocks, so a guarantee row-split must pro-rate every one
# of them (``engine/crm/guarantees.py::_stock_split_cols``) or a split exposure
# publishes N x the collateral it holds. Named ONCE here because the two lists
# drifted the moment the market-value basis was added — the adjusted twins were
# split and the new market twins were not, silently reintroducing the very
# double count they were added alongside. Deliberately EXCLUDES the Art. 231
# waterfall allocations (``CRM_ALLOC_COLUMNS``) and ``total_collateral_for_lgd``:
# those feed the blended LGD input floor, a rate over the unsplit
# ``ead_for_crm``, so splitting them would move capital.
#
# The two ``on_bs_netting_*`` members are the on-balance-sheet netting PART of
# the first two (CRR Art. 219 makes the netted deposit synthetic cash
# collateral): the pre-haircut allocation inside ``collateral_market_value`` and
# its adjusted value inside ``collateral_adjusted_value``. A reader takes one
# from the other to separate the deposit from genuine pledges, so each pair has
# to be divided by the same share. ``on_bs_netting_amount`` was not on this list
# and stayed whole on every leg of a partly guaranteed netted loan.
COLLATERAL_VALUE_CARRIERS: tuple[str, ...] = (
    "slotting_fccm_exposure_increase",
    "slotting_fccm_cvam",
    "slotting_fccm_haircuts",
    "collateral_adjusted_value",
    "collateral_market_value",
    "on_bs_netting_adjusted_value",
    "on_bs_netting_amount",
    "collateral_financial_value",
    "collateral_cash_value",
    "collateral_re_value",
    "collateral_receivables_value",
    "collateral_other_physical_value",
    "collateral_financial_market_value",
    "collateral_cash_market_value",
    "collateral_re_market_value",
    "collateral_receivables_market_value",
    "collateral_other_physical_market_value",
    "collateral_life_insurance_market_value",
)


# Funded protection that SUBSTITUTES a risk weight for the portion it covers
# rather than reducing the exposure value: the Art. 222 Financial Collateral
# Simple Method value and the Art. 232 life-insurance and third-party-deposit
# values (P1.493). Each is a currency stock the SA calculator blends against a
# leg's own exposure value (``secured_pct = value / ead_final``), so on a
# guaranteed exposure it is the OTHER form of credit risk mitigation of CRR /
# PS1/26 Art. 193(5): none of it on a guarantor leg, all of it on ``__REM``
# (``engine/crm/guarantees.py``). Copied whole onto every leg, each leg read the
# whole value against its own exposure value and the collateral was counted once
# per leg.
FUNDED_SUBSTITUTION_CARRIERS: tuple[str, ...] = (
    "fcsm_collateral_value",
    "life_ins_collateral_value",
    "third_party_deposit_value",
)

# The Art. 200(1) routing of the two Art. 232 values above onto the C 08.01
# columns (``engine/crm/ofcp_routing.py``): amounts derived from them, so they
# follow them onto ``__REM`` and off every guarantor leg.
OTHER_FUNDED_PROTECTION_CARRIERS: tuple[str, ...] = (
    "ofcp_lgd_cash_deposit",
    "ofcp_lgd_life_insurance",
    "ofcp_substitution_amount",
)


# Reference prefix of the synthetic cash-collateral rows on-balance-sheet netting
# generates (CRR Art. 219): one row per netted loan, named prefix + that loan.
_ON_BS_NETTING_REFERENCE_PREFIX = "NETTING_"


def beneficiary_level_expr(bt_col: str = "beneficiary_type") -> pl.Expr:
    """Build expression classifying beneficiary_type into direct/facility/counterparty.

    Thin alias of the allocation kernel's classifier with the collateral-copy
    fallback (null / unknown beneficiary types -> direct).
    """
    return kernel_beneficiary_level_expr(bt_col, unknown="direct")


def on_bs_netting_reference_expr(loan_col: str) -> pl.Expr:
    """The ``collateral_reference`` of the synthetic netting row for a loan.

    One definition, read twice: ``generate_netting_collateral`` names each row
    it emits with it, and ``flag_netting_rows`` recognises those rows by it.
    """
    return pl.lit(_ON_BS_NETTING_REFERENCE_PREFIX) + pl.col(loan_col)


@cites("CRR Art. 219")
@cites("PS1/26 Art. 219")
def flag_netting_rows(collateral: pl.LazyFrame, present: Collection[str]) -> pl.LazyFrame:
    """Flag the collateral rows that are netted deposits (``_is_on_bs_netting``).

    CRR Art. 219 turns a netted deposit into synthetic cash collateral, which is
    merged into the ordinary collateral frame and haircut with it (Art. 224
    currency mismatch, Art. 237-239 maturity mismatch). PS1/26 Art. 219(1)
    deducts exactly that — the deposit "adjusted for any currency and maturity
    mismatches" — so the netting part of the collateral value has to stay
    separable after the haircuts: OF 07.00 reports it in column 0035, apart from
    the financial collateral in column 0130.

    A row is a netted deposit when its reference is the netting prefix followed
    by the loan it secures — the whole shape the generator gives it, not the
    prefix alone, so a firm's own collateral reference that merely begins the
    same way is not mistaken for one. (A supplied row carrying exactly that
    reference for that loan cannot be told apart from a generated one.) A null
    reference is never a match.

    Args:
        collateral: The haircut-adjusted collateral frame.
        present: Its column names, as already resolved by the caller.
            ``collateral_reference`` is not among the columns the CRM stage
            requires of a collateral frame, so a direct caller may omit it; it
            is then injected as a typed null.
    """
    reference = {"collateral_reference": ColumnSpec(pl.String, required=False)}
    return ensure_columns(collateral, reference, present=present).with_columns(
        (
            pl.col("collateral_reference") == on_bs_netting_reference_expr("beneficiary_reference")
        ).alias("_is_on_bs_netting")
    )


@cites("PS1/26, paragraph 166C")
def fccm_exposure_exprs(adjusted_exposure: pl.Expr, *, apply_to_slotting: bool) -> list[pl.Expr]:
    """Apply the eligible collateral value before CCF and seal the slotting FCCM breakdown."""
    recognised = pl.col("collateral_adjusted_value")
    netted_deposit = pl.col("on_bs_netting_adjusted_value")
    use_slotting = (
        pl.lit(apply_to_slotting)
        & (pl.col("approach") == ApproachType.SLOTTING.value)
        & (pl.col("collateral_market_value") > 0)
    )
    using_fccm = (pl.col("approach") == ApproachType.SA.value) | use_slotting
    # Art. 219 on-balance-sheet netting is reported separately in OF08.01
    # c0035. Deduct it once from exposure value and exclude it from the
    # collateral submitted in c0102 and the corresponding OF08.06 c0031.
    cvam = (recognised - netted_deposit).clip(lower_bound=0)
    pledged_market = (
        pl.col("collateral_market_value")
        - pl.coalesce(pl.selectors.by_name("on_bs_netting_amount", require_all=False), pl.lit(0.0))
    ).clip(lower_bound=0)
    return [
        pl.when(using_fccm)
        .then((adjusted_exposure - recognised).clip(lower_bound=0) * pl.col("effective_ccf"))
        .otherwise(pl.col("ead_gross"))
        .alias("ead_after_collateral"),
        pl.when(use_slotting)
        .then(adjusted_exposure - pl.col("ead_for_crm"))
        .alias("slotting_fccm_exposure_increase"),
        pl.when(use_slotting)
        .then(pl.min_horizontal(cvam, (adjusted_exposure - netted_deposit).clip(lower_bound=0)))
        .alias("slotting_fccm_cvam"),
        pl.when(use_slotting)
        .then((pledged_market - cvam).clip(lower_bound=0))
        .alias("slotting_fccm_haircuts"),
    ]
