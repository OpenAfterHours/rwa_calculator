"""
IRB (Internal Ratings-Based) formulas for RWA calculation.

Implements the capital requirement (K) formula and related calculations
for F-IRB and A-IRB approaches.

Key formulas:
- Capital requirement K = LGD × N[(1-R)^(-0.5) × G(PD) + (R/(1-R))^(0.5) × G(0.999)] - PD × LGD
- Maturity adjustment MA = (1 + (M - 2.5) × b) / (1 - 1.5 × b)
- RWA = K × 12.5 × [1.06] × EAD × MA (1.06 for CRR only)

Implementation architecture:
- Vectorized expressions: Pure Polars expressions for bulk processing
- Scalar wrappers: Thin wrappers around vectorized expressions for single-value calculations
- Stats backend: Uses polars-normal-stats for native Polars statistical functions

References:
- CRR Art. 153-154: IRB risk weight functions
- CRR Art. 162: Maturity
- CRR Art. 163: PD floors
- CRE31: Basel 3.1 IRB approach
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import polars as pl
from watchfire import cites

from rwa_calc.contracts.edges import NON_UK_RESIDENTIAL_SECURITY_COL
from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.domain.enums import ExposureClass, PropertyType
from rwa_calc.engine.crm.expressions import lgd_star_exposure_basis_expr
from rwa_calc.engine.irb.stats_backend import normal_cdf, normal_ppf
from rwa_calc.engine.thresholds import regulatory_threshold
from rwa_calc.engine.utils import ieee_quotient
from rwa_calc.rulebook import RulepackV0
from rwa_calc.rulebook.compile import formula_float_map, scalar_value

if TYPE_CHECKING:
    from collections.abc import Collection
    from decimal import Decimal

    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack


# =============================================================================
# CONSTANTS
# =============================================================================

# Pre-calculated G(0.999) ≈ 3.0902323061678132
G_999 = 3.0902323061678132


# =============================================================================
# F-IRB SUPERVISORY LGD PROJECTION (canonical pack table -> FIRB-dict shape)
# =============================================================================


def firb_supervisory_lgd_values(pack: ResolvedRulepack) -> dict[str, Decimal]:
    """Project the canonical ``firb_supervisory_lgd`` table to the FIRB-dict shape.

    The IRB analog of ``engine/crm/expressions.py::supervisory_lgd_values``: it
    reads the per-run ``firb_supervisory_lgd`` DecisionTable — keyed by
    ``(collateral_type, seniority, is_fse)`` — into the flat key shape the IRB
    transforms and guarantee substitution consume, reproducing the canonical
    ``firb_supervisory_lgd`` pack table exactly (pinned). The FSE senior split appears
    only where the regime distinguishes it (Basel 3.1 Art. 161(1)(a) vs (aa));
    the Art. 230 Table 5 subordinated secured-portion LGDS appear only where the
    regime carries them (CRR — dropped under Basel 3.1 Art. 230(2)). Values stay
    ``Decimal``; the ``float()`` boundary stays at the call sites.
    """
    rows = dict(pack.decision("firb_supervisory_lgd").rows)
    values: dict[str, Decimal] = {
        "unsecured_senior": rows[("unsecured", "senior", False)],
        "subordinated": rows[("unsecured", "subordinated", False)],
        "covered_bond": rows[("covered_bond", "senior", False)],
        "financial_collateral": rows[("financial_collateral", "senior", False)],
        "receivables": rows[("receivables", "senior", False)],
        "residential_re": rows[("residential_re", "senior", False)],
        "commercial_re": rows[("commercial_re", "senior", False)],
        "other_physical": rows[("other_physical", "senior", False)],
        "purchased_receivables_senior": rows[("purchased_receivables", "senior", False)],
        "purchased_receivables_subordinated": rows[
            ("purchased_receivables", "subordinated", False)
        ],
        "dilution_risk": rows[("purchased_receivables", "dilution_risk", False)],
    }
    fse = rows.get(("unsecured", "senior", True))
    if fse is not None and fse != values["unsecured_senior"]:
        values["unsecured_senior_fse"] = fse
    for key, collateral_type in (
        ("financial_collateral_subordinated", "financial_collateral"),
        ("receivables_subordinated", "receivables"),
        ("residential_re_subordinated", "residential_re"),
        ("commercial_re_subordinated", "commercial_re"),
        ("other_physical_subordinated", "other_physical"),
    ):
        subordinated = rows.get((collateral_type, "subordinated", False))
        if subordinated is not None:
            values[key] = subordinated
    return values


# =============================================================================
# PD AND LGD FLOOR EXPRESSION HELPERS
# =============================================================================


@cites("PS1/26, paragraph 147")
def commercial_only_property_security_expr() -> pl.Expr:
    """
    True on a row whose property security is commercial with NO residential evidence.

    PS1/26 Art. 147(5B) assigns "retail exposures secured by residential
    immovable property" to the (d)(ii) subclass and Art. 147(5C) sends every
    other retail exposure to (d)(iii) other retail. The classifier still puts a
    retail exposure secured only on commercial property in ``retail_mortgage``
    — correctly, for R = 0.15 (Art. 154(3) covers any immovable property), the
    CRR Art. 164(4) 15% commercial bucket and the Basel 3.1 "secured by
    commercial immovable property" COREP sheets — so the three Basel 3.1
    treatments PS1/26 ties to RESIDENTIAL security read this predicate as well
    as the class: the Art. 154(4A)(b) 10% RWEA floor, the Art. 163(1)(b) PD
    floor and the Art. 164(4)(a) flat LGD floor (P1.324).

    True only on POSITIVE commercial evidence — ``property_type == "commercial"``,
    the linked property's type and the same carrier the COREP CRE sheets read
    (keep-first by input row order, so it is the positive evidence only, never
    the residential test) — and the ABSENCE of residential evidence on each of
    the three carriers that can hold it:

    - ``re_collateral_may_be_residential`` is False — no real estate that is,
      or may be, residential reaches the exposure on any route the CRM
      allocates collateral on: direct, the parent or any ancestor facility,
      the obligor, or a ``collateral_links`` beneficiary; residential
      ``collateral_type`` synonyms and real estate of unreported or ADC type
      count (``engine/hierarchy/enrich.py::enrich_with_residential_security``).
      It sees the house behind an undrawn row and behind a mixed security;
    - ``residential_collateral_value_uncapped`` is not positive;
    - ``is_uk_residential_mortgage_commitment`` is not True — the firm's own
      attestation that the row is a UK residential mortgage commitment, which
      the CCF stage reads; a row it puts there stays residential here.

    In production the flag implies the value; the value is read as well so that
    a frame carrying a residential value without the flag cannot read as
    commercial-only. Any null leaves the result False: an unknown security keeps
    the residential treatment it had before P1.324, so the predicate can only
    move a row it can SHOW to be commercial-only. Reads four columns required on
    every IRB-input edge, with no presence guard.

    Known residual, and NOT a conservative one: the positive evidence is
    ``property_type`` alone, which the hierarchy leaves null for a shop reached
    only through ``collateral_links``, a non-parent ancestor facility, a
    ``contingent`` beneficiary (``add_collateral_ltv`` reads direct pledges to
    ``exposure`` / ``loan`` only) or a commercial ``collateral_type`` synonym. Such
    a commercial-only row stays on the residential limbs, which UNDERSTATES RWEA
    above a PD of about 0.24% (own LGD 3%, 40% cover: 10.00% against 27.57% at
    PD 1%). Recorded for a follow-up item, not fixed here.
    """
    is_commercial = pl.col("property_type").str.to_lowercase() == PropertyType.COMMERCIAL.value
    no_residential_evidence = (
        pl.col("re_collateral_may_be_residential").not_()
        & (pl.col("residential_collateral_value_uncapped") <= 0.0)
        & pl.col("is_uk_residential_mortgage_commitment").eq_missing(True).not_()
    )
    return (is_commercial & no_residential_evidence).eq_missing(True)


@cites("CRR Art. 160")
@cites("CRR Art. 163")
@cites("PS1/26, paragraph 163")
def _pd_floor_expression(
    config: CalculationConfig,
    *,
    has_transactor_col: bool = True,
    exposure_class_col: str = "exposure_class",
    transactor_col: str = "is_qrre_transactor",
    read_property_security: bool = True,
    pack: ResolvedRulepack | None = None,
) -> pl.Expr:
    """
    Build Polars expression for per-exposure-class PD floor.

    Under CRR the 0.03% floor has two separate homes and one gap:
        - Art. 160(1): corporates and institutions ("The PD of an exposure to a
          corporate or an institution shall be at least 0,03 %").
        - Art. 163(1): retail (its own sub-section article).
        - Central governments / central banks: NO floor — neither article reaches
          them, so the pack's ``sovereign`` floor is 0 (P1.277).
    Under Basel 3.1 (CRE30.55): Differentiated floors:
        - Corporate/SME: 0.05%
        - Retail mortgage: 0.10% (Art. 163(1)(b))
        - QRRE transactors: 0.05%, revolvers: 0.10% (Art. 163(1)(c))
        - Retail other: 0.05%

    Art. 163(1)(b) is for "retail exposures secured by residential immovable
    property", so a ``retail_mortgage`` row secured ONLY on commercial property
    (:func:`commercial_only_property_security_expr`) takes the (c) "all other
    retail exposures" floor (P1.324). The predicate is read only where the pack
    gives the two subclasses different floors — under CRR's flat Art. 163(1)
    0.03% it could not change the result, so the CRR expression is unchanged.
    Exclusively non-UK residential security also takes the other-retail floor.
    A mixed or unlocated security set retains the UK treatment.

    Args:
        config: Calculation configuration
        has_transactor_col: Whether the LazyFrame has the transactor column.
            When True (pipeline path), uses per-row transactor/revolver distinction.
            When False (isolated expressions), defaults to conservative revolver floor.
        exposure_class_col: Name of the column to read the exposure class from.
            Defaults to ``exposure_class`` (the borrower's class). For guarantor
            PD substitution (CRR Art. 161(3) / B31 CRE22.70-85, Art. 160(4)),
            pass ``guarantor_exposure_class`` so the floor reads the guarantor's
            own class — the guaranteed portion is treated as a direct exposure
            to the guarantor, so the guarantor's class floor governs.
        transactor_col: Name of the QRRE transactor flag column. For guarantor
            PD floors this is normally not relevant (guarantors are typically
            not QRRE), but the parameter is exposed for symmetry with
            ``exposure_class_col``.
        read_property_security: Whether the row's property-security carriers
            describe the class being floored. True for the borrower's own class
            (the default); the guarantor-class floor passes False, because the
            borrower's collateral says nothing about a comparable direct
            exposure to the guarantor (Art. 163(4)(b)(ii)).

    Required columns (no presence guard — see below):
        - ``exposure_class_col``: always dereferenced.
        - ``transactor_col``: dereferenced only when ``has_transactor_col`` is
          True (the default). Isolated / hand-built frames that do not carry it
          must pass ``has_transactor_col=False``, which selects the conservative
          revolver floor.

    Both columns are declared on every edge contract that feeds this builder —
    ``classifier_exit``, ``crm_exit`` and ``irb_branch`` carry ``exposure_class``,
    ``is_qrre_transactor`` and ``guarantor_exposure_class`` — so safety comes from
    the producer seal rather than from a runtime presence check. A presence guard
    here would be worse than a loud failure: falling back to a scalar floor would
    silently reinstate the pre-P1.277 behaviour of ignoring the exposure class
    (and with it the absent CGCB floor).

    Returns a Polars expression evaluating to the per-row PD floor value.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    floors = formula_float_map(resolved_pack.formula("pd_floors"))

    # Per-exposure-class floors (CRR Art. 160(1) / 163(1); B31 differentiated)
    exp_class = pl.col(exposure_class_col).cast(pl.String).fill_null("CORPORATE").str.to_uppercase()

    # QRRE transactor/revolver distinction (CRE30.55):
    # Transactors (repay in full each period) get 0.03% floor;
    # revolvers (carry balance) get 0.10% floor.
    if has_transactor_col:
        qrre_floor = (
            pl.when(pl.col(transactor_col).fill_null(False))
            .then(pl.lit(floors["retail_qrre_transactor"]))
            .otherwise(pl.lit(floors["retail_qrre_revolver"]))
        )
    else:
        # Conservative default: revolver floor (0.10% under Basel 3.1)
        qrre_floor = pl.lit(floors["retail_qrre_revolver"])

    sovereign_value = ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value.upper()
    institution_value = ExposureClass.INSTITUTION.value.upper()
    retail_mortgage_value = ExposureClass.RETAIL_MORTGAGE.value.upper()

    # Art. 163(1)(b)/(c): exclusively commercial or exclusively overseas
    # residential security takes the other-retail floor. The borrower's security
    # cannot determine the floor for a guarantor.
    other_retail_mortgage = (
        (exp_class == retail_mortgage_value)
        & (
            commercial_only_property_security_expr()
            | pl.col(NON_UK_RESIDENTIAL_SECURITY_COL).eq_missing(True)
        )
        if read_property_security and floors["retail_mortgage"] != floors["retail_other"]
        else pl.lit(False)
    )

    return (
        pl.when(exp_class.str.contains("QRRE"))
        .then(qrre_floor)
        .when(other_retail_mortgage)
        .then(pl.lit(floors["retail_other"]))
        .when(exp_class.str.contains("MORTGAGE") | exp_class.str.contains("RESIDENTIAL"))
        .then(pl.lit(floors["retail_mortgage"]))
        .when(exp_class.str.contains("RETAIL"))
        .then(pl.lit(floors["retail_other"]))
        .when(exp_class == "CORPORATE_SME")
        .then(pl.lit(floors["corporate_sme"]))
        .when(exp_class == sovereign_value)
        .then(pl.lit(floors["sovereign"]))
        .when(exp_class == institution_value)
        .then(pl.lit(floors["institution"]))
        .otherwise(pl.lit(floors["corporate"]))
    )


@cites("CRR Art. 164")
@cites("PS1/26, paragraph 164")
def _lgd_floor_expression(
    config: CalculationConfig,
    *,
    has_seniority: bool = False,
    has_exposure_class: bool = False,
    pack: ResolvedRulepack | None = None,
) -> pl.Expr:
    """
    Build Polars expression for LGD floor (no collateral_type column).

    Under CRR: No LGD floors (returns 0.0).
    Under Basel 3.1: Differentiated floors for A-IRB by exposure class:
        Corporate (Art. 161(5)): 25% unsecured (senior & subordinated alike)
        Retail (Art. 164(4)):
            - retail_mortgage: 5% (Art. 164(4)(a)) — unless secured only on
              commercial property (:func:`commercial_only_property_security_expr`),
              which is "not within the scope of point (a)" and takes the
              other-retail 30% here (P1.324)
            - retail_qrre: 50% (Art. 164(4)(b)(i))
            - retail_other: 30% (Art. 164(4)(b)(ii))

    Without exposure_class, falls back to seniority-based logic (conservative).
    Without either, defaults to 25% unsecured floor.

    Returns a Polars expression evaluating to the per-row LGD floor value.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    if not resolved_pack.feature("airb_lgd_floor"):
        return pl.lit(0.0)

    floors = formula_float_map(resolved_pack.formula("lgd_floors"))

    if has_exposure_class:
        # Route by exposure class — retail gets Art. 164(4) floors
        exp_class = pl.col("exposure_class").cast(pl.String).str.to_lowercase()
        residential_mortgage, commercial_only_mortgage = _retail_mortgage_security_masks(exp_class)
        return (
            pl.when(residential_mortgage)
            .then(pl.lit(floors["retail_rre"]))  # 5% Art. 164(4)(a)
            .when(exp_class.is_in(["retail_qrre"]))
            .then(pl.lit(floors["retail_qrre_unsecured"]))  # 50% Art. 164(4)(b)(i)
            .when(exp_class.is_in(["retail_other"]) | commercial_only_mortgage)
            .then(pl.lit(floors["retail_other_unsecured"]))  # 30% Art. 164(4)(b)(ii)
            .otherwise(pl.lit(floors["unsecured"]))  # 25% Art. 161(5)
        )

    if has_seniority:
        # Fallback without exposure_class: corporate A-IRB applies a single 25%
        # unsecured floor regardless of seniority (Art. 161(5)). The 50%
        # subordinated_unsecured value is the F-IRB supervisory LGD per
        # Art. 161(1)(b), not an A-IRB floor — do not branch on seniority here.
        return pl.lit(floors["unsecured"])

    # Default to unsecured floor (25%) — most conservative for senior
    return pl.lit(floors["unsecured"])


@cites("PS1/26, paragraph 164")
def _lgd_floor_expression_with_collateral(
    config: CalculationConfig,
    *,
    has_seniority: bool = False,
    has_exposure_class: bool = False,
    pack: ResolvedRulepack | None = None,
) -> pl.Expr:
    """
    Build Polars expression for per-collateral-type LGD floor when collateral_type
    column is available.

    When has_exposure_class=True, applies retail-specific floors (Art. 164(4)):
        - retail_mortgage + RRE collateral: 5% (Art. 164(4)(a))
        - retail_qrre unsecured: 50% (Art. 164(4)(b)(i))
        - retail_other unsecured: 30% (Art. 164(4)(b)(ii))
        - retail + other collateral: same LGDS as corporate (0%/10%/10%/15%)
    A retail_mortgage secured only on commercial property is outside point (a)
    and floors as other retail: 30% unsecured, 10% on immovable property
    (Art. 164(4)(b)(ii) / (c)(iv)(3); P1.324).
    Corporate floors use Art. 161(5): 25% unsecured, collateral-type LGDS.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    if not resolved_pack.feature("airb_lgd_floor"):
        return pl.lit(0.0)

    floors = formula_float_map(resolved_pack.formula("lgd_floors"))
    coll = pl.col("collateral_type").fill_null("unsecured").str.to_lowercase()

    # Determine unsecured floor based on exposure class (retail vs corporate)
    if has_exposure_class:
        exp_class = pl.col("exposure_class").cast(pl.String).str.to_lowercase()
        residential_mortgage, commercial_only_mortgage = _retail_mortgage_security_masks(exp_class)
        unsecured_floor = (
            pl.when(residential_mortgage)
            .then(pl.lit(floors["retail_rre"]))  # 5% Art. 164(4)(a)
            .when(exp_class.is_in(["retail_qrre"]))
            .then(pl.lit(floors["retail_qrre_unsecured"]))  # 50% Art. 164(4)(b)(i)
            .when(exp_class.is_in(["retail_other"]) | commercial_only_mortgage)
            .then(pl.lit(floors["retail_other_unsecured"]))  # 30% Art. 164(4)(b)(ii)
            .otherwise(pl.lit(floors["unsecured"]))  # 25% Art. 161(5)
        )
        # RRE collateral floor: 5% for a residential-secured retail_mortgage,
        # 10% (immovable property LGDS) for everything else
        rre_floor = (
            pl.when(residential_mortgage)
            .then(pl.lit(floors["retail_rre"]))  # 5% Art. 164(4)(a)
            .otherwise(pl.lit(floors["residential_real_estate"]))  # 10% Art. 161(5)
        )
    elif has_seniority:
        # Fallback without exposure_class: corporate A-IRB applies a single 25%
        # unsecured floor regardless of seniority (Art. 161(5)). The 50%
        # subordinated_unsecured value is the F-IRB supervisory LGD per
        # Art. 161(1)(b), not an A-IRB floor — do not branch on seniority here.
        unsecured_floor = pl.lit(floors["unsecured"])
        rre_floor = pl.lit(floors["residential_real_estate"])
    else:
        unsecured_floor = pl.lit(floors["unsecured"])
        rre_floor = pl.lit(floors["residential_real_estate"])

    return (
        pl.when(coll.is_in(["financial_collateral", "cash", "deposit", "gold", "financial"]))
        .then(pl.lit(floors["financial_collateral"]))
        .when(coll.is_in(["receivables", "trade_receivables"]))
        .then(pl.lit(floors["receivables"]))
        .when(coll.is_in(["residential_re", "rre", "residential", "residential_property"]))
        .then(rre_floor)
        .when(coll.is_in(["commercial_re", "cre", "commercial", "commercial_property"]))
        .then(pl.lit(floors["commercial_real_estate"]))
        .when(coll.is_in(["real_estate", "property", "immovable"]))
        .then(rre_floor)  # Routes to 5% for retail_mortgage, 10% for corporate (P1.8)
        .when(coll.is_in(["other_physical", "equipment", "inventory"]))
        .then(pl.lit(floors["other_physical"]))
        .otherwise(unsecured_floor)
    )


@cites("PS1/26, paragraph 161")
@cites("PS1/26, paragraph 164")
def _lgd_floor_blended_expression(
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.Expr:
    """
    Build Polars expression for the blended (LGD*) A-IRB LGD input floor.

    Where the institution takes recognised funded credit protection into
    account, the A-IRB LGD input floor is the Art. 230/231 LGD* — a weighted
    average of per-type LGDS floors and the unsecured LGDU, weighted by the
    proportion of the Art. 230(1) exposure basis E' = E × (1 + HE) covered by
    each collateral type:

        LGD_floor = (E_unsecured / E') × LGDU
                  + Σ_i (E_i / E') × LGDS_i

    Where E_i comes from the Art. 231 sequential waterfall (crm_alloc_* columns)
    and E_unsecured = E' - total_collateral_for_lgd. E is ``ead_for_crm``, the
    CCF=100% exposure value (Art. 223(4)) — dividing by the post-CCF
    ``ead_gross`` instead understates the floor on every off-balance-sheet row.

    This is the SAME formula for both limbs of the Basel 3.1 A-IRB floor — only
    LGDU differs by exposure class:
        - corporate / institution (and any other non-retail class): 25%
          (Art. 161(5)(b)(iii)); the article covers "secured and partially
          secured exposures", so a part-covered corporate is floored on the
          blend, not on the flat 25% and not on the bare secured-type LGDS.
        - retail_other: 30% (Art. 164(4)(c))
        - retail_qrre: 50% (Art. 164(4)(b)(i))

    Does NOT apply to:
        - retail_mortgage (flat 5% floor per Art. 164(4)(a)) — EXCEPT one secured
          only on commercial property (:func:`commercial_only_property_security_expr`),
          which is "not within the scope of point (a)" and blends on the
          Art. 164(4)(c) other-retail LGDU of 30% (P1.324). The blend is not
          bounded below by the flat floor it replaces: cover that is mostly
          financial collateral (0% LGDS) floors such a row BELOW 5%
        - exposures with no recognised protection — Art. 161(5)(a) /
          164(4)(b) flat unsecured floors govern, so the expression returns
          null and the caller falls back to the single-type floor
        - CRR (no LGD floors)

    Recorded decision — what counts as the firm's Art. 161(5) election: the
    engine treats the PRESENCE of eligible recognised collateral
    (``total_collateral_for_lgd > 0``, i.e. protection that survived the
    Art. 199/207-210 eligibility gates and the Art. 231 waterfall) as the firm
    "choosing to take into account funded credit protection", and hence as the
    (b) limb. There is currently NO input by which a firm can elect the flat
    limb (a) while still supplying that collateral — to sit on limb (a) it must
    withhold the collateral row (or fail its eligibility flags). This is
    deliberate: the (b) blend is bounded above by LGDU, so the election could
    only ever lower the floor, and an unflagged election would be
    indistinguishable from missing data.

    Deferred: the blend deny-list is the residential-secured ``retail_mortgage`` only, so
    ``residential_mortgage`` / ``commercial_mortgage`` would blend if they ever
    reached an IRB row. Unreachable today — both are SA re-splitter outputs
    (PS1/26 Art. 124C-124K) and never carry an IRB approach.

    Returns null — deferring to whichever single-type / flat floor expression the
    caller built (``_lgd_floor_expression_with_collateral`` when
    ``collateral_type`` is on the frame, else ``_lgd_floor_expression``) — in
    exactly two cases: the exposure is a residential-secured ``retail_mortgage``,
    or it carries no recognised collateral. There is NO third "columns absent"
    case.

    Required columns — NOT runtime-guarded. This expression references fourteen
    columns unconditionally, and a frame missing any of them raises
    ``ColumnNotFoundError`` at collect rather than falling back:

        ead_for_crm, exposure_volatility_haircut, total_collateral_for_lgd,
        exposure_class, crm_alloc_{financial,covered_bond,receivables,
        real_estate,other_physical,life_insurance}, property_type,
        residential_collateral_value_uncapped, re_collateral_may_be_residential,
        is_uk_residential_mortgage_commitment

    (``ead_gross`` is no longer among them — the Art. 230(1) basis replaced it.)

    Production safety comes from the **crm_exit edge contract**, not from a
    guard: all fourteen are declared REQUIRED on ``CRM_EXIT_EDGE`` (the four
    property-security carriers via the inherited hierarchy columns; all inherited
    by ``RE_SPLIT_EXIT_EDGE``), so the sealed IRB branch input always carries them.
    Unlike the sibling single-type expressions — which the callers gate behind
    ``if "collateral_type" in schema_names`` — neither call site
    (``apply_irb_formulas`` here, ``apply_lgd_floor`` / ``_lgd_floored_expr`` in
    ``engine/irb/transforms.py``) guards this set. Direct callers that hand-roll
    a narrow frame must therefore supply all of them themselves; the test helpers
    ``tests/fixtures/contract_columns.py::pad_crm_exit_defaults`` and
    ``tests/fixtures/single_exposure.py`` exist for that and pad the rest;
    ``exposure_class`` is the exception, which ``pad_crm_exit_defaults``
    refuses to invent (P5.69), so the caller states it.

    No fallback is offered deliberately: the only sensible substitute for an
    absent ``ead_for_crm`` is ``ead_gross``, which is precisely the
    anti-conservative denominator Art. 230(1) forbids (see below), so a degraded
    mode would silently reinstate the defect. A ``ColumnNotFoundError`` naming
    the absent column is the better failure. The edge guarantee above is pinned
    by ``tests/contracts/test_edge_contracts.py::
    TestUnguardedBlendedLGDFloorColumns``, which derives this column set from
    the live expression so widening it cannot go unnoticed.

    References:
        PRA PS1/26 Art. 161(5)(b) — corporates and institutions
        PRA PS1/26 Art. 164(4)(c) — retail
        PRA PS1/26 Art. 230(1) / 231(1) — the LGD* formula being floored on
        CRR Art. 223(4) — E is the CCF=100% basis for off-balance-sheet items
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    if not resolved_pack.feature("airb_lgd_floor"):
        return pl.lit(0.0)

    floors = formula_float_map(resolved_pack.formula("lgd_floors"))

    # Art. 230(1) denominator: E' = E × (1 + HE) with E = ead_for_crm, the
    # CCF=100% basis (Art. 223(4)) — NOT the post-CCF ead_gross (G), which is
    # ≤ E' whenever CCF < 100%. Dividing by G was wrong in BOTH directions, the
    # sign turning on whether the collateral C fits inside G:
    #   C ≤ G: pre − post = (N − C·LGDU)(1/G − 1/E') where N = Σ alloc·LGDS.
    #          Every LGDS (0/10/10/15%) is below every LGDU (25/30/50%) and
    #          Σ alloc == C, so N ≤ C·LGDU and the difference is ≤ 0 — the old
    #          floor sat BELOW the article (anti-conservative). This is the
    #          common case and the reason this fix exists.
    #   C > G: the old unsecured weight clipped to 0, leaving N/G — above the
    #          article, and not a convex combination at all (weights summed to
    #          C/G > 1, so a fully collateralised OBS row returned 0.375,
    #          exceeding even the 25% LGDU ceiling).
    # Shared with the F-IRB / A-IRB LGD* itself (engine/crm/collateral.py).
    ead = lgd_star_exposure_basis_expr()
    total_coll = pl.col("total_collateral_for_lgd").fill_null(0.0)
    # Convexity: the Art. 231 waterfall caps its allocations at ead_for_crm, so
    # Σ crm_alloc_* == total_collateral_for_lgd ≤ ead_for_crm ≤ E'. The secured
    # weights and this clipped unsecured weight therefore sum to exactly 1 and
    # each lies in [0, 1] — including the overcollateralised case, where the
    # waterfall has already absorbed the excess collateral.
    unsecured_portion = (ead - total_coll).clip(lower_bound=0.0)

    alloc_fin = pl.col("crm_alloc_financial").fill_null(0.0)
    alloc_cb = pl.col("crm_alloc_covered_bond").fill_null(0.0)
    alloc_rec = pl.col("crm_alloc_receivables").fill_null(0.0)
    alloc_re = pl.col("crm_alloc_real_estate").fill_null(0.0)
    alloc_op = pl.col("crm_alloc_other_physical").fill_null(0.0)
    alloc_li = pl.col("crm_alloc_life_insurance").fill_null(0.0)

    # Per-type LGDS floors. The Art. 161(5)(b)(iv) (corporate / institution) and
    # Art. 164(4)(c) (retail) LGDS tables carry identical values, so one set
    # serves both limbs.
    lgds_fin = floors["financial_collateral"]  # 0%
    lgds_cb = floors["financial_collateral"]  # 0% (treated as financial)
    lgds_rec = floors["receivables"]  # 10%
    lgds_re = floors["commercial_real_estate"]  # 10% (immovable property)
    lgds_op = floors["other_physical"]  # 15%
    lgds_li = floors["financial_collateral"]  # 0% (treated as financial)

    numerator = (
        alloc_fin * lgds_fin
        + alloc_cb * lgds_cb
        + alloc_rec * lgds_rec
        + alloc_re * lgds_re
        + alloc_op * lgds_op
        + alloc_li * lgds_li
    )

    # LGDU depends on exposure class:
    # - retail_qrre: 50% (Art. 164(4)(b)(i))
    # - retail_other: 30% (Art. 164(4)(c))
    # - everything else (corporate, corporate_sme, institution, ...): 25%
    #   substituted for LGDU per Art. 161(5)(b)(iii)
    # A null exposure_class leaves every comparison below null, so the
    # eligibility gate evaluates null and the caller falls back to the flat /
    # single-type floor — the conservative branch. No null fill here.
    exp_class = pl.col("exposure_class").cast(pl.String).str.to_lowercase()
    _, commercial_only_mortgage = _retail_mortgage_security_masks(exp_class)
    lgdu_expr = (
        pl.when(exp_class.is_in(["retail_qrre"]))
        .then(pl.lit(floors["retail_qrre_unsecured"]))  # 50%
        # A commercial-only retail_mortgage is other retail: Art. 164(4)(c)(iii)
        # substitutes 30% for LGDU, not the corporate 25% (P1.324).
        .when(exp_class.is_in(["retail_other"]) | commercial_only_mortgage)
        .then(pl.lit(floors["retail_lgdu"]))  # 30%
        .otherwise(pl.lit(floors["unsecured"]))  # 25% Art. 161(5)(b)(iii)
    )

    numerator_with_unsecured = numerator + unsecured_portion * lgdu_expr

    blended = pl.when(ead > 0).then(numerator_with_unsecured / ead).otherwise(pl.lit(0.0))

    # Art. 161(5)(b) (corporates and institutions) and Art. 164(4)(c) (retail
    # other / QRRE) both mandate the Art. 230/231 LGD* blend for secured AND
    # PARTIALLY secured exposures wherever the firm takes the funded credit
    # protection into account. A ``retail_mortgage`` secured on residential
    # property is the sole carve-out — a flat 5% floor per Art. 164(4)(a),
    # independent of collateral composition. One secured ONLY on commercial
    # property is "not within the scope of point (a)" and blends (P1.324).
    #
    # ``has_collateral`` is exactly the Art. 161(5)(a)/(b) fork: nothing
    # recognised means the firm "chooses not to take into account funded credit
    # protection", so the flat unsecured floor governs and this expression
    # returns null for the caller's single-type fallback.
    is_blended_eligible = ~exp_class.is_in(["retail_mortgage"]) | commercial_only_mortgage
    has_collateral = total_coll > 0

    return pl.when(is_blended_eligible & has_collateral).then(blended).otherwise(pl.lit(None))


# =============================================================================
# MAIN VECTORIZED FUNCTION (pure Polars with polars-normal-stats)
# =============================================================================


@cites("CRR Art. 151")
@cites("CRR Art. 153")
@cites("CRR Art. 154")
def apply_irb_formulas(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """
    Apply IRB formulas to exposures using pure Polars expressions.

    Uses polars-normal-stats for statistical functions (normal_cdf, normal_ppf),
    enabling full lazy evaluation, query optimization, and streaming.

    Expects columns: pd, lgd, ead_final, exposure_class
    Optional: maturity, turnover_m (for SME correlation adjustment)

    Adds columns: pd_floored, lgd_floored, correlation, k, maturity_adjustment,
                  scaling_factor, risk_weight, rwa, expected_loss

    Args:
        exposures: LazyFrame with IRB exposures
        config: Calculation configuration

    Returns:
        LazyFrame with IRB calculations added
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    scaling_factor = scalar_value(resolved_pack.scalar_param("irb_scaling_factor"))

    # Ensure calculator-internal derived columns exist (maturity / turnover_m
    # are produced by ``prepare_columns`` on the namespace path and are not
    # crm_exit contract columns).
    schema = exposures.collect_schema()
    schema_names = schema.names()
    exposures = ensure_dilution_subtype_column(exposures, present=schema_names)
    if "maturity" not in schema_names:
        exposures = exposures.with_columns(pl.lit(2.5).alias("maturity"))
    if "turnover_m" not in schema_names:
        exposures = exposures.with_columns(pl.lit(None).cast(pl.Float64).alias("turnover_m"))

    # Step 1: Apply per-exposure-class PD floor (CRR: uniform, Basel 3.1: differentiated).
    # fill_nan(None) first: a NaN PD passes straight through max_horizontal/clip and
    # would poison K -> rwa; treating it as null routes it to the regulatory floor.
    pd_floor_expr = _pd_floor_expression(config, pack=resolved_pack)
    exposures = exposures.with_columns(
        pl.max_horizontal(pl.col("pd").fill_nan(None), pd_floor_expr).alias("pd_floored")
    )

    # Step 2: Apply LGD floor (Basel 3.1 A-IRB only, CRR has no LGD floors)
    # LGD floors only apply to A-IRB own-estimate LGDs (CRE30.41).
    # F-IRB supervisory LGDs are regulatory values and don't need flooring.
    if resolved_pack.feature("airb_lgd_floor"):
        if "collateral_type" in schema_names:
            lgd_floor_expr = _lgd_floor_expression_with_collateral(
                config,
                has_seniority=True,
                has_exposure_class=True,
                pack=resolved_pack,
            )
        else:
            lgd_floor_expr = _lgd_floor_expression(
                config,
                has_seniority=True,
                has_exposure_class=True,
                pack=resolved_pack,
            )
        # Art. 161(5)(b) / 164(4)(c) LGD* blend for (partially) secured rows
        blended_expr = _lgd_floor_blended_expression(config, pack=resolved_pack)
        lgd_floor_expr = (
            pl.when(blended_expr.is_not_null()).then(blended_expr).otherwise(lgd_floor_expr)
        )
        is_airb = pl.col("is_airb").fill_null(False) if "is_airb" in schema_names else pl.lit(False)
        # fill_nan(None): treat a NaN own-estimate LGD as null so the A-IRB
        # regulatory floor governs (max_horizontal does not scrub NaN).
        floored_lgd = pl.max_horizontal(pl.col("lgd").fill_nan(None), lgd_floor_expr)
        exposures = exposures.with_columns(
            pl.when(is_airb).then(floored_lgd).otherwise(pl.col("lgd")).alias("lgd_floored")
        )
    else:
        exposures = exposures.with_columns(pl.col("lgd").alias("lgd_floored"))

    # Step 3: Calculate correlation using pure Polars expressions
    # B31 uses GBP-native thresholds (Art. 153(4)); CRR converts GBP→EUR via rate
    eur_gbp_rate = float(config.eur_gbp_rate)
    sme_turnover_m = (
        float(regulatory_threshold(resolved_pack, "sme_turnover_threshold", config.eur_gbp_rate))
        / 1_000_000
    )
    exposures = exposures.with_columns(
        risk_weight_function_correlation_expr(
            eur_gbp_rate=eur_gbp_rate,
            is_b31=resolved_pack.feature("irb_correlation_sme_gbp_native"),
            sme_turnover_threshold_m=sme_turnover_m,
        ).alias("correlation")
    )

    # Step 4: Calculate K using pure Polars with polars-normal-stats
    exposures = exposures.with_columns(_polars_capital_k_expr().alias("k"))

    # Step 5: Calculate maturity adjustment (non-retail, and Art. 157(1) retail dilution)
    exposures = exposures.with_columns(
        risk_weight_function_maturity_adjustment_expr().alias("maturity_adjustment")
    )

    # Step 6-9: Final calculations (pure Polars expressions)
    exposures = exposures.with_columns(
        [
            pl.lit(scaling_factor).alias("scaling_factor"),
            (
                pl.col("k")
                * 12.5
                * scaling_factor
                * pl.col("ead_final")
                * pl.col("maturity_adjustment")
            ).alias("rwa"),
            (pl.col("k") * 12.5 * scaling_factor * pl.col("maturity_adjustment")).alias(
                "risk_weight"
            ),
            (pl.col("pd_floored") * pl.col("lgd_floored") * pl.col("ead_final")).alias(
                "expected_loss"
            ),
        ]
    )

    # Step 10: Override for defaulted exposures (CRR Art. 153(1)(ii) / 154(1)(i))
    # Delegates to the single source of truth in adjustments.py to avoid divergence.
    from rwa_calc.engine.irb.adjustments import apply_defaulted_treatment

    exposures = apply_defaulted_treatment(exposures)

    return exposures


# =============================================================================
# PURE POLARS EXPRESSION FUNCTIONS
# =============================================================================


@cites("CRR Art. 153(2)")
def _correlation_expr_from_pd(
    pd_expr: pl.Expr,
    sme_threshold: float = 50.0,
    eur_gbp_rate: float = 0.8732,
    is_b31: bool = False,
    sme_turnover_threshold_m: float = 44.0,
) -> pl.Expr:
    """
    Shared correlation expression accepting an arbitrary PD expression.

    Supports all exposure classes with proper correlation formulas:
    - Corporate/Institution/Sovereign: PD-dependent (decay=50)
    - Retail mortgage: Fixed 0.15
    - QRRE: Fixed 0.04
    - Other retail: PD-dependent (decay=35)

    Includes:
    - SME firm size adjustment for corporates
    - FI scalar (1.25x) for large/unregulated financial sector entities (CRR Art. 153(2))

    Under Basel 3.1 (PRA PS1/26 Art. 153(4)), the SME correlation adjustment uses
    native GBP thresholds (44m/4.4m/39.6) directly on GBP turnover — no FX conversion.
    Under CRR, GBP turnover is converted to EUR via eur_gbp_rate, then clipped to
    EUR 5m-50m with denominator 45.

    Reads exposure_class, turnover_m, requires_fi_scalar columns from the LazyFrame.

    Args:
        pd_expr: Polars expression for the PD value to use
        sme_threshold: SME threshold in EUR millions (default 50.0, CRR only)
        eur_gbp_rate: EUR/GBP exchange rate for converting GBP turnover to EUR (CRR only)
        is_b31: If True, use GBP-native parameters per PRA PS1/26 Art. 153(4)
        sme_turnover_threshold_m: Basel 3.1 SME turnover threshold in GBP millions
            (default 44.0). Floor and range are derived: floor = threshold * 0.1,
            range = threshold - floor.
    """
    # Basel 3.1 SME correlation parameters derived from threshold
    _b31_sme_threshold_m = sme_turnover_threshold_m
    _b31_sme_floor_m = sme_turnover_threshold_m * 0.1
    _b31_sme_range = sme_turnover_threshold_m - _b31_sme_floor_m

    exp_class = pl.col("exposure_class").cast(pl.String).fill_null("CORPORATE").str.to_uppercase()

    # Pre-calculate decay denominator (constant)
    retail_denom = 1.0 - math.exp(-35.0)

    # f(PD) for retail (decay = 35)
    f_pd_retail = (1.0 - (-35.0 * pd_expr).exp()) / retail_denom

    # Corporate correlation: 0.12 × f(PD) + 0.24 × (1 - f(PD))
    r_corporate = _corporate_correlation_expr_from_pd(pd_expr)

    # Retail other correlation: 0.03 × f(PD) + 0.16 × (1 - f(PD))
    r_retail_other = 0.03 * f_pd_retail + 0.16 * (1.0 - f_pd_retail)

    # SME adjustment for corporates: reduce correlation based on turnover
    # Cast to Float64 first to handle null dtype
    turnover_float = pl.col("turnover_m").cast(pl.Float64)

    if is_b31:
        # Basel 3.1: use GBP turnover directly with PRA-mandated thresholds.
        # turnover_m is sourced from sme_size_metric_gbp (the consolidated
        # group's revenue). The Basel 3.1 SME test is turnover-only, so an
        # assets-sized row never reaches here with is_sme set; PS1/26
        # Art. 153(4)'s total-assets substitution ("when total annual revenue
        # is not a meaningful indicator") is not modelled.
        s_clamped = turnover_float.clip(_b31_sme_floor_m, _b31_sme_threshold_m)
        sme_adjustment = 0.04 * (1.0 - (s_clamped - _b31_sme_floor_m) / _b31_sme_range)
        has_valid_turnover = turnover_float.is_not_null() & turnover_float.is_finite()
        is_sme = has_valid_turnover & (turnover_float < _b31_sme_threshold_m)
    else:
        # CRR: convert GBP turnover to EUR, then apply EUR thresholds.
        # turnover_m is sourced from sme_size_metric_gbp (= coalesce(group
        # revenue, group total assets)) so the S value picks up the consolidated
        # group's total assets per CRR Art. 153(4) third subparagraph.
        # turnover_eur = turnover_gbp / eur_gbp_rate
        # s = max(5, min(turnover_eur, 50))
        # adjustment = 0.04 × (1 - (s - 5) / 45)
        turnover_eur = turnover_float / eur_gbp_rate
        s_clamped = turnover_eur.clip(5.0, sme_threshold)
        sme_adjustment = 0.04 * (1.0 - (s_clamped - 5.0) / 45.0)
        has_valid_turnover = turnover_eur.is_not_null() & turnover_eur.is_finite()
        is_sme = has_valid_turnover & (turnover_eur < sme_threshold)

    # Corporate with SME adjustment (when turnover < threshold and is corporate)
    is_corporate = exp_class.str.contains("CORPORATE")

    r_corporate_with_sme = (
        pl.when(is_corporate & is_sme).then(r_corporate - sme_adjustment).otherwise(r_corporate)
    )

    # Build base correlation based on exposure class
    base_correlation = (
        pl.when(exp_class.str.contains("MORTGAGE") | exp_class.str.contains("RESIDENTIAL"))
        .then(pl.lit(0.15))
        .when(exp_class.str.contains("QRRE"))
        .then(pl.lit(0.04))
        .when(exp_class.str.contains("RETAIL"))
        .then(r_retail_other)
        .otherwise(r_corporate_with_sme)
    )

    # Apply FI scalar (1.25x) for large/unregulated financial sector entities
    # Per CRR Article 153(2)
    fi_scalar = (
        pl.when(pl.col("requires_fi_scalar").fill_null(False) == True)  # noqa: E712
        .then(pl.lit(1.25))
        .otherwise(pl.lit(1.0))
    )

    return base_correlation * fi_scalar


def _polars_correlation_expr(
    sme_threshold: float = 50.0,
    eur_gbp_rate: float = 0.8732,
    is_b31: bool = False,
    sme_turnover_threshold_m: float = 44.0,
) -> pl.Expr:
    """
    Pure Polars expression for correlation calculation using pd_floored column.

    Thin wrapper around ``_correlation_expr_from_pd`` that reads ``pl.col("pd_floored")``.

    Args:
        sme_threshold: SME threshold in EUR millions (default 50.0, CRR only)
        eur_gbp_rate: EUR/GBP exchange rate for converting GBP turnover to EUR (CRR only)
        is_b31: If True, use GBP-native parameters per PRA PS1/26 Art. 153(4)
        sme_turnover_threshold_m: Basel 3.1 SME turnover threshold in GBP millions
    """
    return _correlation_expr_from_pd(
        pl.col("pd_floored"),
        sme_threshold,
        eur_gbp_rate,
        is_b31=is_b31,
        sme_turnover_threshold_m=sme_turnover_threshold_m,
    )


@cites("CRR Art. 157")
@cites("PS1/26, paragraph 157")
def risk_weight_function_correlation_expr(
    eur_gbp_rate: float = 0.8732,
    is_b31: bool = False,
    sme_turnover_threshold_m: float = 44.0,
) -> pl.Expr:
    """Correlation for the IRB risk-weight function, on the ``pd_floored`` column.

    The exposure-class curve of ``_polars_correlation_expr``, except that a RETAIL
    purchased-receivables dilution-risk row takes the Art. 153(1) corporate curve:
    CRR / PS1/26 Art. 157(1) — "the risk-weighted exposure amounts for dilution
    risk of purchased corporate and retail receivables" are calculated "in
    accordance with the formula set out in Article 153(1)" (review TR-03). No
    Art. 153(4) SME and no Art. 153(2) large-FSE adjustment applies to those rows:
    a retail pool's dilution risk is neither an exposure to an SME corporate nor
    one to a financial sector entity. CORPORATE dilution rows keep their class
    curve unchanged — whether Art. 153(2)/(4) reach a 157(1) row is an unsigned-off
    reading, and stripping the 1.25 multiplier would reduce RWA.

    Reads ``purchased_receivables_subtype`` (``ensure_dilution_subtype_column``
    guarantees it) on top of ``_polars_correlation_expr``'s columns.
    """
    return (
        pl.when(_is_retail_dilution_expr())
        .then(_corporate_correlation_expr_from_pd(pl.col("pd_floored")))
        .otherwise(
            _polars_correlation_expr(
                eur_gbp_rate=eur_gbp_rate,
                is_b31=is_b31,
                sme_turnover_threshold_m=sme_turnover_threshold_m,
            )
        )
    )


@cites("CRR Art. 154")
@cites("CRR Art. 157")
def risk_weight_function_maturity_adjustment_expr() -> pl.Expr:
    """Maturity adjustment for the IRB risk-weight function, on ``pd_floored``.

    Retail rows take MA = 1 (Art. 154(1) has no maturity adjustment), except a
    retail purchased-receivables dilution-risk row, which Art. 157(1) prices on the
    Art. 153(1) formula — maturity adjustment included (review TR-03).
    """
    return (
        pl.when(_is_retail_class_expr() & ~_is_retail_dilution_expr())
        .then(pl.lit(1.0))
        .otherwise(_polars_maturity_adjustment_expr())
    )


def ensure_dilution_subtype_column(
    lf: pl.LazyFrame, *, present: Collection[str] | None = None
) -> pl.LazyFrame:
    """Guarantee ``purchased_receivables_subtype`` exists (typed null when absent).

    Production frames carry it off the sealed IRB branch edge; hand-built and
    stepwise frames may not. ``ensure_columns`` adds no ``fill_null`` site, and a
    caller that already resolved the frame's names passes them as ``present`` so
    the production fast path costs no extra schema resolution.
    """
    return ensure_columns(
        lf,
        {"purchased_receivables_subtype": ColumnSpec(pl.String, default=None, required=False)},
        present=present,
    )


@cites("CRR Art. 153(1)")
def _capital_k_expr_from_params(
    pd_expr: pl.Expr,
    lgd_expr: pl.Expr,
    correlation_expr: pl.Expr,
) -> pl.Expr:
    """
    Shared K formula accepting arbitrary PD, LGD, and correlation expressions.

    K = LGD × N[(1-R)^(-0.5) × G(PD) + (R/(1-R))^(0.5) × G(0.999)] - PD × LGD

    Uses polars-normal-stats for normal_cdf and normal_ppf functions.

    Args:
        pd_expr: Polars expression for PD (will be clipped to [1e-10, 0.9999])
        lgd_expr: Polars expression for LGD
        correlation_expr: Polars expression for asset correlation
    """
    pd_safe = pd_expr.clip(1e-10, 0.9999)

    # G(PD) = inverse normal CDF of PD
    g_pd = normal_ppf(pd_safe)

    # Calculate conditional default probability terms
    one_minus_r = 1.0 - correlation_expr
    term1 = (1.0 / one_minus_r).sqrt() * g_pd
    term2 = (correlation_expr / one_minus_r).sqrt() * G_999

    # Conditional PD = N(term1 + term2)
    conditional_pd = normal_cdf(term1 + term2)

    # K = LGD × conditional_pd - PD × LGD
    k = lgd_expr * conditional_pd - pd_safe * lgd_expr

    # Floor at 0
    return pl.max_horizontal(k, pl.lit(0.0))


def _polars_capital_k_expr() -> pl.Expr:
    """
    Pure Polars expression for K using pd_floored, lgd_floored, correlation columns.

    Thin wrapper around ``_capital_k_expr_from_params``.
    """
    return _capital_k_expr_from_params(
        pl.col("pd_floored"), pl.col("lgd_floored"), pl.col("correlation")
    )


@cites("CRR Art. 162(2)")
@cites("CRR Art. 162(3)")
def _maturity_adjustment_expr_from_pd(
    pd_expr: pl.Expr,
    maturity_floor: float = 1.0,
    maturity_cap: float = 5.0,
) -> pl.Expr:
    """
    Shared maturity adjustment expression accepting an arbitrary PD expression.

    b = (0.11852 - 0.05478 × ln(PD))²
    MA = (1 + (M - 2.5) × b) / (1 - 1.5 × b)

    Retail exposures should have MA=1.0 applied externally (this function
    does not check exposure class).

    Maturity is clipped to ``[maturity_floor, maturity_cap]`` (default
    [1y, 5y] per CRR Art. 162(2)) except where the input column
    ``has_one_day_maturity_floor`` is True. For carve-out rows the 1-year
    floor is suppressed and the actual maturity (down to 1 day) flows
    through to the formula. The 5-year cap is always applied.

    Callers must ensure ``has_one_day_maturity_floor`` exists on the frame
    (defaulting to False); the expression does no schema introspection.

    References:
        CRR Art. 153(1)(iii) — maturity adjustment formula
        CRR Art. 162(2) — 1y floor / 5y cap
        CRR Art. 162(3) — carve-out from the 1y floor for daily-margined SFTs
            and derivatives, margin lending, and short-term self-liquidating
            trade transactions
        BCBS CRE32.46 / CRE32.50 — equivalent Basel 3.1 references

    Args:
        pd_expr: Polars expression for PD
        maturity_floor: Minimum maturity in years (default 1.0). Suppressed
            for rows with ``has_one_day_maturity_floor=True``.
        maturity_cap: Maximum maturity in years (default 5.0). Always applied.
    """
    has_carve_out = pl.col("has_one_day_maturity_floor").fill_null(False)
    m_capped = pl.col("maturity").clip(upper_bound=maturity_cap)
    m = pl.when(has_carve_out).then(m_capped).otherwise(m_capped.clip(lower_bound=maturity_floor))

    # Safe PD for log calculation
    pd_safe = pd_expr.clip(lower_bound=1e-10)

    # b = (0.11852 - 0.05478 × ln(PD))²
    b = (0.11852 - 0.05478 * pd_safe.log()) ** 2

    # MA = (1 + (M - 2.5) × b) / (1 - 1.5 × b). M is the exposure's and b the obligor's: when
    # every row shares one obligor a plain ``/`` moves the adjustment by an ulp.
    return ieee_quotient(1.0 + (m - 2.5) * b, 1.0 - 1.5 * b)


def _polars_maturity_adjustment_expr(
    maturity_floor: float = 1.0,
    maturity_cap: float = 5.0,
) -> pl.Expr:
    """
    Pure Polars expression for maturity adjustment using pd_floored column.

    Thin wrapper around ``_maturity_adjustment_expr_from_pd``.
    """
    return _maturity_adjustment_expr_from_pd(pl.col("pd_floored"), maturity_floor, maturity_cap)


# =============================================================================
# DOUBLE DEFAULT TREATMENT (CRR Art. 153(3), Basel II para 284-286)
# =============================================================================


@cites("CRR Art. 153(3)")
def _double_default_multiplier_expr(guarantor_pd_expr: pl.Expr) -> pl.Expr:
    """
    Double default multiplier per CRR Art. 153(3) / Basel II para 284.

    K_dd = K_obligor × (0.15 + 160 × PD_g)

    The multiplier (0.15 + 160 × PD_g) reduces the capital charge by accounting
    for the joint probability that both obligor and guarantor default. For a
    high-quality guarantor (PD_g = 0.03%), the multiplier ≈ 0.198, providing
    ~80% capital relief vs standard substitution.

    Args:
        guarantor_pd_expr: Polars expression for the guarantor's PD (floored)

    Returns:
        Expression computing the double default multiplier (0.15 + 160 × PD_g)
    """
    return pl.lit(0.15) + pl.lit(160.0) * guarantor_pd_expr


@cites("CRR Art. 153(3)")
def calculate_double_default_k(
    k_obligor: float,
    guarantor_pd: float,
) -> float:
    """
    Scalar double default K calculation.

    K_dd = K_obligor × (0.15 + 160 × PD_g)

    Args:
        k_obligor: Standard IRB K for the obligor (pre-guarantee)
        guarantor_pd: PD of the protection provider (floored)

    Returns:
        Capital requirement under double default treatment
    """
    multiplier = 0.15 + 160.0 * guarantor_pd
    return k_obligor * multiplier


# =============================================================================
# PARAMETRIC IRB RISK WEIGHT (for guarantee parameter substitution)
# =============================================================================


@cites("CRR Art. 161")
def _parametric_irb_risk_weight_expr(
    pd_expr: pl.Expr,
    lgd: float | pl.Expr,
    scaling_factor: float = 1.0,
    eur_gbp_rate: float = 0.8732,
    is_b31: bool = False,
    sme_turnover_threshold_m: float = 44.0,
) -> pl.Expr:
    """
    Compute IRB risk weight from arbitrary PD expression and LGD.

    Used for Basel 3.1 parameter substitution (CRE22.70-85): when an IRB
    exposure is guaranteed by an F-IRB counterparty, the guaranteed portion
    uses the guarantor's PD and F-IRB supervisory LGD instead of the
    borrower's parameters.

    Reads exposure_class, turnover_m, maturity, requires_fi_scalar columns
    from the LazyFrame. PD and LGD are substituted externally.

    Args:
        pd_expr: Polars expression for the substituted PD (e.g. guarantor PD, floored)
        lgd: F-IRB supervisory LGD — either a fixed scalar (uniform LGD across
            all rows) or a Polars expression (per-row LGD selection, e.g. when
            seniority/FSE drives Art. 161(1)(a)/(aa)/(b) routing).
        scaling_factor: 1.06 for CRR, 1.0 for Basel 3.1
        eur_gbp_rate: EUR/GBP rate for SME turnover conversion (CRR only)
        is_b31: If True, use GBP-native SME parameters per PRA PS1/26 Art. 153(4)
        sme_turnover_threshold_m: Basel 3.1 SME turnover threshold in GBP millions

    Returns:
        Expression computing risk_weight = K × 12.5 × scaling × MA
    """
    correlation = _correlation_expr_from_pd(
        pd_expr,
        eur_gbp_rate=eur_gbp_rate,
        is_b31=is_b31,
        sme_turnover_threshold_m=sme_turnover_threshold_m,
    )
    lgd_expr = lgd if isinstance(lgd, pl.Expr) else pl.lit(lgd)
    k = _capital_k_expr_from_params(pd_expr, lgd_expr, correlation)
    ma = _maturity_adjustment_expr_from_pd(pd_expr)

    # Retail: no maturity adjustment (MA = 1.0)
    exp_class = pl.col("exposure_class").cast(pl.String).fill_null("CORPORATE").str.to_uppercase()
    is_retail = (
        exp_class.str.contains("RETAIL")
        | exp_class.str.contains("MORTGAGE")
        | exp_class.str.contains("QRRE")
    )
    ma = pl.when(is_retail).then(pl.lit(1.0)).otherwise(ma)

    return k * 12.5 * scaling_factor * ma


# =============================================================================
# CORRELATION PARAMETERS (for scalar functions)
# =============================================================================


@dataclass(frozen=True)
class CorrelationParams:
    """Parameters for asset correlation calculation."""

    correlation_type: str  # "fixed" or "pd_dependent"
    r_min: float  # Minimum correlation (at high PD)
    r_max: float  # Maximum correlation (at low PD)
    fixed: float  # Fixed correlation value
    decay_factor: float  # K factor in formula (50 for corp, 35 for retail)


CORRELATION_PARAMS: dict[str, CorrelationParams] = {
    "CORPORATE": CorrelationParams("pd_dependent", 0.12, 0.24, 0.0, 50.0),
    "CORPORATE_SME": CorrelationParams("pd_dependent", 0.12, 0.24, 0.0, 50.0),
    "CENTRAL_GOVT_CENTRAL_BANK": CorrelationParams("pd_dependent", 0.12, 0.24, 0.0, 50.0),
    "INSTITUTION": CorrelationParams("pd_dependent", 0.12, 0.24, 0.0, 50.0),
    "RETAIL_MORTGAGE": CorrelationParams("fixed", 0.15, 0.15, 0.15, 0.0),
    "RETAIL_QRRE": CorrelationParams("fixed", 0.04, 0.04, 0.04, 0.0),
    "RETAIL": CorrelationParams("pd_dependent", 0.03, 0.16, 0.0, 35.0),
    "RETAIL_OTHER": CorrelationParams("pd_dependent", 0.03, 0.16, 0.0, 35.0),
    "RETAIL_SME": CorrelationParams("pd_dependent", 0.03, 0.16, 0.0, 35.0),
}


def get_correlation_params(exposure_class: str) -> CorrelationParams:
    """Get correlation parameters for an exposure class."""
    class_upper = exposure_class.upper().replace(" ", "_")

    if class_upper in CORRELATION_PARAMS:
        return CORRELATION_PARAMS[class_upper]

    if "MORTGAGE" in class_upper or "RESIDENTIAL" in class_upper:
        return CORRELATION_PARAMS["RETAIL_MORTGAGE"]
    if "QRRE" in class_upper:
        return CORRELATION_PARAMS["RETAIL_QRRE"]
    if "RETAIL" in class_upper:
        return CORRELATION_PARAMS["RETAIL"]
    if "CENTRAL_GOVT" in class_upper or "GOVERNMENT" in class_upper:
        return CORRELATION_PARAMS["CENTRAL_GOVT_CENTRAL_BANK"]
    if "INSTITUTION" in class_upper:
        return CORRELATION_PARAMS["INSTITUTION"]

    return CORRELATION_PARAMS["CORPORATE"]


# =============================================================================
# SCALAR WRAPPER HELPER
# =============================================================================


def _run_scalar_via_vectorized(
    inputs: dict[str, float | str | bool | None],
    output_col: str,
) -> float:
    """
    Execute a scalar calculation via vectorized expressions.

    Creates a 1-row LazyFrame, applies the appropriate expression based on
    output_col, and extracts the scalar result. This ensures scalar functions
    use the exact same implementation as vectorized processing.

    Args:
        inputs: Dictionary of input values (column names to values)
        output_col: Name of the output column to extract

    Returns:
        Scalar result from the vectorized expression
    """
    # Build 1-row DataFrame from inputs
    data = {k: [v] for k, v in inputs.items()}
    lf = pl.LazyFrame(data)

    # Apply the appropriate expression based on output column
    if output_col == "correlation":
        eur_gbp_rate = inputs.get("eur_gbp_rate", 0.8732)
        is_b31 = bool(inputs.get("is_b31", False))
        sme_threshold_m = float(cast("float", inputs.get("sme_turnover_threshold_m", 44.0)))
        expr = _polars_correlation_expr(
            eur_gbp_rate=float(cast("float", eur_gbp_rate)),
            is_b31=is_b31,
            sme_turnover_threshold_m=sme_threshold_m,
        )
    elif output_col == "k":
        expr = _polars_capital_k_expr()
    elif output_col == "maturity_adjustment":
        expr = _polars_maturity_adjustment_expr()
    elif output_col == "cdf":
        expr = normal_cdf(pl.col("x"))
    elif output_col == "ppf":
        expr = normal_ppf(pl.col("p"))
    else:
        msg = f"Unknown output column: {output_col}"
        raise ValueError(msg)

    result: pl.DataFrame = lf.with_columns(expr.alias(output_col)).collect()
    return float(result[output_col][0])


# =============================================================================
# SCALAR CALCULATIONS (wrappers around vectorized expressions)
# =============================================================================


@cites("CRR Art. 153(1)")
def calculate_correlation(
    pd: float,
    exposure_class: str,
    turnover_m: float | None = None,
    sme_threshold: float = 50.0,
    apply_fi_scalar: bool = False,
    eur_gbp_rate: float = 0.8732,
    is_b31: bool = False,
) -> float:
    """
    Scalar correlation calculation.

    Wrapper around _polars_correlation_expr() - uses the same implementation
    as vectorized processing.

    Args:
        pd: Probability of default
        exposure_class: Exposure class string
        turnover_m: Turnover in GBP millions (for SME adjustment)
        sme_threshold: SME threshold in EUR millions (default 50.0, CRR only)
        apply_fi_scalar: Whether to apply 1.25x FI scalar (CRR Art. 153(2))
                        for large/unregulated financial sector entities
        eur_gbp_rate: EUR/GBP exchange rate for converting GBP turnover to EUR (CRR only)
        is_b31: If True, use GBP-native parameters per PRA PS1/26 Art. 153(4)

    Returns:
        Asset correlation value
    """
    return _run_scalar_via_vectorized(
        {
            "pd_floored": pd,
            "exposure_class": exposure_class,
            "turnover_m": turnover_m,
            "requires_fi_scalar": apply_fi_scalar,
            "eur_gbp_rate": eur_gbp_rate,
            "is_b31": is_b31,
        },
        "correlation",
    )


@cites("CRR Art. 153(1)")
def calculate_k(pd: float, lgd: float, correlation: float) -> float:
    """Scalar capital requirement calculation.

    Wrapper around _polars_capital_k_expr() - uses the same implementation
    as vectorized processing.

    Args:
        pd: Probability of default (floored)
        lgd: Loss given default (floored)
        correlation: Asset correlation

    Returns:
        Capital requirement K value
    """
    # Handle edge cases that vectorized expression clips
    if pd >= 1.0:
        return lgd
    if pd <= 0:
        return 0.0

    return _run_scalar_via_vectorized(
        {
            "pd_floored": pd,
            "lgd_floored": lgd,
            "correlation": correlation,
        },
        "k",
    )


@cites("CRR Art. 162")
def calculate_maturity_adjustment(
    pd: float,
    maturity: float,
    has_one_day_maturity_floor: bool = False,
    maturity_floor: float = 1.0,
    maturity_cap: float = 5.0,
) -> float:
    """Scalar maturity adjustment calculation.

    Wrapper around _polars_maturity_adjustment_expr() - uses the same
    implementation as vectorized processing.

    Args:
        pd: Probability of default (floored)
        maturity: Effective maturity in years
        has_one_day_maturity_floor: If True, the 1-year M floor is suppressed
            (CRR Art. 162(3) carve-out). The 5-year cap still applies.
        maturity_floor: Minimum maturity (default 1.0). Suppressed when
            ``has_one_day_maturity_floor=True``.
        maturity_cap: Maximum maturity (default 5.0). Always applied.

    Returns:
        Maturity adjustment factor
    """
    pd_safe = max(pd, 1e-10)

    return _run_scalar_via_vectorized(
        {
            "pd_floored": pd_safe,
            "maturity": maturity,
            "has_one_day_maturity_floor": has_one_day_maturity_floor,
        },
        "maturity_adjustment",
    )


def calculate_irb_rwa(
    ead: float,
    pd: float,
    lgd: float,
    correlation: float,
    maturity: float = 2.5,
    apply_maturity_adjustment: bool = True,
    apply_scaling_factor: bool = True,
    pd_floor: float = 0.0003,
    lgd_floor: float | None = None,
) -> dict:
    """Scalar RWA calculation.

    Orchestrates scalar wrappers for K and maturity adjustment.
    Keeps dict return format for backward compatibility.

    Args:
        ead: Exposure at default
        pd: Probability of default (raw)
        lgd: Loss given default (raw)
        correlation: Asset correlation
        maturity: Effective maturity in years
        apply_maturity_adjustment: Whether to apply maturity adjustment
        apply_scaling_factor: Whether to apply CRR 1.06 scaling
        pd_floor: PD floor to apply
        lgd_floor: LGD floor to apply (None = no floor)

    Returns:
        Dictionary with all calculation components
    """
    pd_floored = max(pd, pd_floor)
    lgd_floored = lgd if lgd_floor is None else max(lgd, lgd_floor)

    k = calculate_k(pd_floored, lgd_floored, correlation)

    ma = calculate_maturity_adjustment(pd_floored, maturity) if apply_maturity_adjustment else 1.0

    scaling = 1.06 if apply_scaling_factor else 1.0
    rwa = k * 12.5 * scaling * ead * ma
    risk_weight = (k * 12.5 * scaling * ma) if ead > 0 else 0.0

    return {
        "pd_raw": pd,
        "pd_floored": pd_floored,
        "lgd_raw": lgd,
        "lgd_floored": lgd_floored,
        "correlation": correlation,
        "k": k,
        "maturity_adjustment": ma,
        "scaling_factor": scaling,
        "risk_weight": risk_weight,
        "rwa": rwa,
        "ead": ead,
    }


def calculate_expected_loss(pd: float, lgd: float, ead: float) -> float:
    """Calculate expected loss: EL = PD x LGD x EAD.

    Simple multiplication - no need for vectorized wrapper.
    """
    return pd * lgd * ead


def _corporate_correlation_expr_from_pd(pd_expr: pl.Expr) -> pl.Expr:
    """Art. 153(1)(iii) correlation, before the Art. 153(2) / 153(4) adjustments.

    R = 0.12 × f(PD) + 0.24 × (1 - f(PD)), f(PD) = (1 - e^(-50·PD)) / (1 - e^(-50)).
    """
    f_pd_corp = (1.0 - (-50.0 * pd_expr).exp()) / (1.0 - math.exp(-50.0))
    return 0.12 * f_pd_corp + 0.24 * (1.0 - f_pd_corp)


def _is_retail_class_expr() -> pl.Expr:
    """True on a retail exposure class (a null class reads as corporate)."""
    return (
        pl.col("exposure_class")
        .cast(pl.String)
        .fill_null("CORPORATE")
        .str.to_uppercase()
        .str.contains("RETAIL")
    )


def _retail_mortgage_security_masks(exp_class: pl.Expr) -> tuple[pl.Expr, pl.Expr]:
    """Split ``retail_mortgage`` by its security for the Art. 164(4) LGD floors.

    Returns ``(residential, commercial_only)``: the rows Art. 164(4)(a)'s flat 5%
    reaches, and the rows secured only on commercial property that it does not
    (:func:`commercial_only_property_security_expr`, P1.324). ``exp_class`` is the
    lowercased class string; a null class leaves both masks null, so neither
    branch fires and the caller's fallback governs, as before.
    """
    is_mortgage = exp_class.is_in(["retail_mortgage"])
    commercial_only = commercial_only_property_security_expr()
    return is_mortgage & commercial_only.not_(), is_mortgage & commercial_only


def _is_retail_dilution_expr() -> pl.Expr:
    """True on a retail purchased-receivables dilution-risk row (Art. 157(1))."""
    return _is_retail_class_expr() & pl.col("purchased_receivables_subtype").eq_missing(
        "dilution_risk"
    )
