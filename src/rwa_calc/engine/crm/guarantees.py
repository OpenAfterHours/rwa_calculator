"""
Guarantee substitution for CRM processing.

Pipeline position:
    Collateral -> apply_guarantees -> Finalise EAD

Key responsibilities:
- Eligibility screen and Art. 233 valuation of the protection (delegated to
  ``protection_screen`` and ``protection_value``)
- Multi-level guarantee resolution (direct / facility / counterparty)
- Multi-guarantor row splitting; on an SA row the FCCM has reduced, the
  covered part is sized on the post-collateral exposure (Art. 193(5)); funded
  protection that substitutes a risk weight stays on the uncovered leg, with the
  funded-first alternative recorded for the SA stage's order choice (P1.493)
- Cross-approach CCF substitution (IRB exposure + SA guarantor)
- Guarantor attribute lookup for risk weight substitution

References:
    CRR Art. 213-217: Unfunded credit protection
    CRR / PS1/26 Art. 193(5): an SA exposure is subdivided by CRM form
    CRR / PS1/26 Art. 233-235: valuation and the risk-weight substitution method
    CRE22.70-85: Basel 3.1 guarantee substitution
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl
import polars.selectors as cs
from watchfire import cites

from rwa_calc.contracts.edges import CROSS_APPROACH_CCF_OWN_EAD_COL, FUNDED_FIRST_COVER_SCALE_COL
from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.data.schemas import COUNTERPARTY_SCHEMA, DIRECT_BENEFICIARY_TYPES
from rwa_calc.domain.enums import ApproachType
from rwa_calc.engine.ccf import (
    drawn_for_ead,
    interest_for_ead,
    on_balance_ead,
    sa_ccf_expression,
)
from rwa_calc.engine.crm.expressions import (
    COLLATERAL_VALUE_CARRIERS,
    FUNDED_SUBSTITUTION_CARRIERS,
    OTHER_FUNDED_PROTECTION_CARRIERS,
    lgd_star_exposure_basis_expr,
)
from rwa_calc.engine.crm.guarantor_eligibility import (
    GUARANTOR_APPLY_FI_SCALAR,
    GUARANTOR_FSE_FLAG,
    GUARANTOR_GROUP_ASSETS,
    GUARANTOR_GROUP_REVENUE,
    GUARANTOR_MANAGED_AS_RETAIL,
    GUARANTOR_MODEL_ID,
    assign_guarantor_approach,
)
from rwa_calc.engine.crm.protection_screen import screen_unfunded_protection
from rwa_calc.engine.crm.protection_value import (
    attach_shared_cap,
    crm_basis_expr,
    value_unfunded_protection,
)
from rwa_calc.engine.crm.sa_equivalent import (
    SA_EQUIVALENT_COLLATERAL,
    SA_EQUIVALENT_FOR_CRM,
    SA_EQUIVALENT_PRE_CRM,
)
from rwa_calc.engine.entity_class_maps import entity_type_to_sa_class
from rwa_calc.engine.kernels.allocation import (
    expand_items_pro_rata,
    explode_facility_membership,
)
from rwa_calc.engine.utils import exact_fractional_years_expr, ieee_quotient
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from collections.abc import Sequence

    from polars._typing import PolarsDataType

    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.rulebook.resolve import ResolvedRulepack

#: The column ``redistribute_non_beneficial`` leaves on the frame when called with
#: a ``carrier_scope``: on a row OUTSIDE the scope, the leg-size factor it computed
#: but did not apply to the row's carriers; 1.0 inside the scope. The Basel 3.1 SA
#: pass multiplies an IRB / slotting row's SA-equivalent RWEA by it, then drops it.
UNAPPLIED_REDISTRIBUTION_SCALE = "_sa_unapplied_redistribution_scale"


def _stock_split_cols() -> tuple[str, ...]:
    """Stock columns that must be split proportionally when guarantee row-splits
    occur, so downstream per-counterparty aggregations (e.g. SME supporting
    factor) and cross-approach CCF recalculations remain correct.

    The collateral VALUATIONS are such a stock; leaving them whole published
    N x the collateral held. Deliberately EXCLUDED are the rates and the
    Art. 231 allocations (``crm_alloc_*``, ``total_collateral_for_lgd``) — the
    latter ARE stocks, but their only post-split consumer divides them by the
    unsplit ``ead_for_crm``, so splitting them alone would move capital. Full
    argument: ``tests/unit/crm/test_guarantee_collateral_split.py``.
    Both consumers skip any entry absent from the frame.
    """
    return (
        "drawn_amount",
        "undrawn_amount",
        "nominal_amount",
        "interest",
        "ead_pre_crm",
        "ead_from_ccf",
        "provision_allocated",
        "provision_specific_allocated",
        "ava_amount",
        "other_own_funds_reductions",
        "provision_deducted",
        "provision_on_drawn",
        "provision_on_nominal",
        "nominal_after_provision",
        # Art. 230/231 funded-protection VALUATIONS (disclosure carriers only),
        # named once in expressions.py so the adjusted and market-value bases
        # cannot drift apart again.
        *COLLATERAL_VALUE_CARRIERS,
        # The Basel 3.1 S-TREA leg's pre-CRM Art. 111 bases and the collateral its
        # E* deducts (PS1/26 Art. 92(3A)), finalised after this split into
        # ``ead_sa_equivalent``.
        SA_EQUIVALENT_FOR_CRM,
        SA_EQUIVALENT_PRE_CRM,
        SA_EQUIVALENT_COLLATERAL,
    )


def _redistributed_carriers() -> tuple[str, ...]:
    """Money carriers ``redistribute_non_beneficial`` re-sizes on a leg.

    Exactly the ones the CRM split sized per leg — its covered / uncovered EAD,
    the covered amount, and the stock columns it divided by the coverage
    fraction (``_stock_split_cols``) — plus ``ead_final`` / ``ead_after_guarantee``,
    which the CRM exit copies from ``ead_after_collateral``. A column the split
    left whole on every leg (``ead_for_crm``, ``original_guarantee_amount``) is
    not re-sized either, nor is the funded protection it keeps on ``__REM``
    alone. ``resize_to_funded_first`` moves the same set. Absent entries are
    skipped.
    """
    return (
        "ead_after_collateral",
        "ead_after_guarantee",
        "ead_final",
        "guaranteed_portion",
        "unguaranteed_portion",
        "guarantee_amount",
        *_stock_split_cols(),
    )


def _cols_to_drop_before_join() -> tuple[str, ...]:
    """Columns initialised to null on exposures that must be dropped before
    joining guarantee data, to avoid suffixed duplicates (e.g.
    protection_type_right) and lost guarantee values."""
    return (
        "protection_type",
        "guarantee_currency",
        "includes_restructuring",
        "guarantor_seniority",
        "guarantee_fx_haircut",
        "guarantee_restructuring_haircut",
        "guarantee_amount",
        "guaranteed_portion",
        "unguaranteed_portion",
        "guarantor_reference",
    )


@cites("CRR Art. 213")
@cites("CRR Art. 217")
def apply_guarantees(
    exposures: pl.LazyFrame,
    guarantees: pl.LazyFrame,
    counterparty_lookup: pl.LazyFrame,
    config: CalculationConfig,
    rating_inheritance: pl.LazyFrame | None = None,
    *,
    pack: ResolvedRulepack | None = None,
    errors: list[CalculationError] | None = None,
    model_permissions: pl.LazyFrame | None = None,
) -> pl.LazyFrame:
    """
    Apply guarantee substitution.

    For guaranteed portion, substitute borrower RW with guarantor RW.

    Args:
        exposures: Exposures with EAD
        guarantees: Guarantee data
        counterparty_lookup: For guarantor risk weights
        config: Calculation configuration
        rating_inheritance: For guarantor CQS lookup
        pack: The run's resolved rulepack (``RulepackV0.from_config(config).pack``
            when ``None``). Its ``entity_type_to_sa_class`` gives
            ``guarantor_exposure_class`` — the same map the classifier reads
            for the obligor's class.
        errors: Optional CRM error channel. When provided, guarantees dropped by
            the Art. 213(1)(c)(i) eligibility gate append a CRM012 warning each.
            CRM013 (Art. 201) is NOT raised here: the processor raises it from the
            materialised ``crm_exit`` frame
            (:func:`~rwa_calc.engine.crm.guarantor_eligibility.record_ineligible_guarantors`).
        model_permissions: The run's per-model IRB permissions, when it has them.
            A guarantee then takes parameter substitution only where the
            guarantor's own rating model holds F-IRB / A-IRB permission, as a
            direct exposure to it would be routed (PS1/26 Appendix 1 Part 3;
            P1.397).

    Returns:
        Exposures with guarantee effects applied
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    guarantees = _prepare_guarantees(
        guarantees, exposures, config, pack=resolved_pack, errors=errors
    )

    exposures = exposures.with_columns(
        pl.col("exposure_reference").alias("parent_exposure_reference"),
    )

    exposures = _apply_guarantee_splits(guarantees, exposures)
    # ``join_cols`` is STALE by 3 untested guarantor_* cols — safe by ASSERTION, not
    # by construction; see ``data.column_spec.ensure_columns``.
    exposures, join_cols = _join_guarantor_counterparty(exposures, counterparty_lookup)
    exposures = _join_guarantor_ratings(exposures, rating_inheritance)

    exposures = exposures.with_columns(
        pl.col("guarantor_entity_type").fill_null("").alias("guarantor_entity_type"),
    )

    # Derive guarantor's exposure class from their entity type. Needed for
    # post-CRM reporting where the guaranteed portion is reported under the
    # guarantor's exposure class, and for the guarantor RW. The map is the
    # RUN's pack's, the one the classifier reads — never the CRR-bound module
    # default — so an overlay reaches the guarantor's class as it reaches the
    # obligor's (P1.370).
    exposures = exposures.with_columns(
        pl.col("guarantor_entity_type")
        .replace_strict(entity_type_to_sa_class(resolved_pack), default="")
        .alias("guarantor_exposure_class"),
    )

    exposures = assign_guarantor_approach(
        exposures,
        config,
        present=[*join_cols, GUARANTOR_MODEL_ID],
        model_permissions=model_permissions,
        pack=resolved_pack,
    )

    # Cross-approach CCF substitution (CRR Art. 111 / COREP C07)
    # When IRB exposure guaranteed by SA counterparty, use SA CCFs for guaranteed
    # portion — the regime's own SA table (CRR Annex I, or PS1/26 Table A1).
    exposures = _apply_cross_approach_ccf(
        exposures,
        present=join_cols,
        revised_table=resolved_pack.feature("sa_revised_ccf_table"),
    )

    # Add post-CRM composite attributes for regulatory reporting. For the
    # guaranteed portion, the post-CRM counterparty is the guarantor.
    exposures = exposures.with_columns(
        # Post-CRM counterparty for guaranteed portion (guarantor or original)
        pl.when(pl.col("guaranteed_portion") > 0)
        .then(pl.col("guarantor_reference"))
        .otherwise(pl.col("counterparty_reference"))
        .alias("post_crm_counterparty_guaranteed"),
        # Post-CRM exposure class for guaranteed portion (guarantor's class or original)
        pl.when((pl.col("guaranteed_portion") > 0) & (pl.col("guarantor_exposure_class") != ""))
        .then(pl.col("guarantor_exposure_class"))
        .otherwise(pl.col("exposure_class"))
        .alias("post_crm_exposure_class_guaranteed"),
        # Flag indicating whether exposure has an effective guarantee
        (pl.col("guaranteed_portion").fill_null(0.0) > 0).alias("is_guaranteed"),
    )

    # Note: Transient columns (guarantor_entity_type, guarantor_cqs, etc.) are kept
    # because downstream SA/IRB calculators need them for risk weight substitution.
    # They can be dropped in the final output aggregation if needed.

    return exposures


def _prepare_guarantees(
    guarantees: pl.LazyFrame,
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
    errors: list[CalculationError] | None = None,
) -> pl.LazyFrame:
    """Screen, expand and value guarantees before the split.

    Order follows the rule text: the eligibility screen runs on the raw rows
    (one message per input row); each contract's shared cap is read before
    multi-level expansion rescales ``amount_covered``; Art. 233(1)-(3)
    valuation needs the exposure-level E, so it runs after expansion; the
    Art. 237-239 maturity adjustment then applies to G* (Art. 235(1)(a): GA is
    G* "further adjusted for any maturity mismatch").
    """
    # Art. 233 H_fx and Art. 233(2) restructuring-exclusion scalars are
    # regime-invariant pack entries. Production threads the run's pack; direct
    # callers resolve an identical one from config.
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack

    # Art. 213(1)(c)(i) unilateral cancel / change, Art. 234 tranched protection,
    # letters of comfort / keepwells, and the guarantee_type -> credit-derivative
    # normalisation. Also defaults a null protection_type to "guarantee".
    guarantees = screen_unfunded_protection(guarantees, resolved_pack, errors)

    # CRR Art. 237(2)(a): the original-maturity >= 1yr eligibility test is NOT an
    # unconditional pre-filter — Art. 237(2) applies "where there is a maturity
    # mismatch". It is applied inside _apply_maturity_mismatch_to_guarantees
    # (mismatch-conditioned, mirroring the collateral twin in haircuts.py) rather
    # than dropping rows here (P1.232). The original_maturity_years column is
    # ensured so the residual-fallback and the relocated gate can read it
    # (null-PERMISSIVE, P1.10).
    guarantees = ensure_columns(
        guarantees,
        {"original_maturity_years": ColumnSpec(pl.Float64, required=False)},
    )

    guarantees = attach_shared_cap(guarantees)
    guarantees = _resolve_guarantees_multi_level(guarantees, exposures)
    guarantees = value_unfunded_protection(
        guarantees, exposures, exposures.collect_schema().names(), pack=resolved_pack
    )

    # CRR Art. 239(3) / PS1/26 Art. 239(3): maturity mismatch adjustment for
    # unfunded credit protection. When the protection's residual maturity t is
    # shorter than the exposure's effective maturity T, the covered amount G is
    # scaled by (t - 0.25) / (T - 0.25), with T capped at 5y. Applied before
    # splitting so the reduced amount_covered propagates through cap-at-EAD.
    # Framework-agnostic (reads only reporting_date + maturity columns; the
    # multiplier is identical under CRR and Basel 3.1), so it runs
    # unconditionally — mirroring the collateral sibling in collateral.py.
    return _apply_maturity_mismatch_to_guarantees(guarantees, exposures, config)


def _join_guarantor_counterparty(
    exposures: pl.LazyFrame, counterparty_lookup: pl.LazyFrame
) -> tuple[pl.LazyFrame, list[str]]:
    """Join guarantor entity/country/equivalence/QCCP/SCRA/sovereign; returns joined names.

    ``guarantor_is_natural_person`` and ``guarantor_is_qccp`` are always joined: the
    Art. 201 gate (``guarantor_eligibility``) declines a guarantor whose own
    counterparty row is flagged a natural person, whatever its ``entity_type``, and
    books a ``ccp`` guarantor not flagged qualifying as a corporate (Art. 107(2)(b)).
    A lookup without either column (a direct caller's) reads as the schema default,
    False; an unmatched guarantor is null, which the gate reads as not flagged.

    The guarantor's consolidated revenue and total assets (the classifier's
    ``group_size_exprs`` over its own and its group figures), its
    ``is_managed_as_retail``, ``is_financial_sector_entity`` and
    ``apply_fi_scalar`` are joined as scratch columns
    (``GUARANTOR_GROUP_REVENUE`` / ``GUARANTOR_GROUP_ASSETS`` /
    ``GUARANTOR_MANAGED_AS_RETAIL`` / ``GUARANTOR_FSE_FLAG`` /
    ``GUARANTOR_APPLY_FI_SCALAR``): the IRB class of a comparable direct exposure
    to the guarantor, and the approach the classifier would give it (the Basel 3.1
    Art. 147A(1)(b)/(e) A-IRB block on institutions, financial sector entities and
    large corporates), are read off them as the classifier reads a direct
    exposure's (``guarantor_eligibility``, P1.397). A lookup without the figures
    reads as null (not SME-sized; large under the Art. 147(4C)(b)(ii) default);
    without the two flags, as the schema default False.

    ``guarantor_is_equivalent_jurisdiction`` is always joined too: it is the
    guarantor's OWN ``is_equivalent_jurisdiction``, which the CRR Art. 116(5)
    gate in the guarantor PSE branch (``engine/sa/guarantor_rw.py``) reads —
    Art. 235(1) prices the covered part at the weight of a comparable direct
    exposure to the protection provider, so the jurisdiction tested is the
    guarantor's, not the obligor's ``cp_is_equivalent_jurisdiction``. The schema
    has no default (null means NOT equivalent), so a lookup without the column
    and an unmatched guarantor both carry a null, never a filled value.

    ``guarantor_sovereign_cqs`` and ``guarantor_local_currency`` are the
    guarantor's OWN ``sovereign_cqs`` and ``local_currency`` (P1.335), joined on
    the same terms: an unrated institution, non-named MDB, PSE or RGLA guarantor
    is weighted off its home central government's CQS (CRR Art. 121(1) Table 5,
    Art. 116(1) Table 2, Art. 115(1)(a) Table 1A), and an unrated Basel 3.1
    institution guarantor is floored at that government's weight when the cover
    is not in its local currency (PS1/26 Art. 121(6)). Both are read off the
    input, never derived from the country — the engine holds no country rating —
    and neither has a default: a null sovereign CQS is an unrated government.
    """
    # Imported here, not at module top: ``engine.classify`` imports ``engine.irb``,
    # which imports this package, so a top-level import is a cycle.
    from rwa_calc.engine.classify.attributes import group_size_exprs

    cp_names = counterparty_lookup.collect_schema().names()
    counterparty_lookup = ensure_columns(
        counterparty_lookup,
        {
            **{
                name: COUNTERPARTY_SCHEMA[name]
                for name in (
                    "is_natural_person",
                    "is_qccp",
                    "is_equivalent_jurisdiction",
                    "sovereign_cqs",
                    "local_currency",
                    "annual_revenue",
                    "total_assets",
                    "is_managed_as_retail",
                    "is_financial_sector_entity",
                    "apply_fi_scalar",
                )
            },
            "group_annual_revenue": ColumnSpec(pl.Float64, required=False),
            "group_total_assets": ColumnSpec(pl.Float64, required=False),
        },
        present=cp_names,
    )
    group_revenue, group_assets = group_size_exprs()
    cp_select_cols = [
        pl.col("counterparty_reference"),
        pl.col("entity_type").str.to_lowercase().alias("guarantor_entity_type"),
        pl.col("is_natural_person").alias("guarantor_is_natural_person"),
        pl.col("is_qccp").alias("guarantor_is_qccp"),
        pl.col("is_equivalent_jurisdiction").alias("guarantor_is_equivalent_jurisdiction"),
        pl.col("sovereign_cqs").cast(pl.Int32).alias("guarantor_sovereign_cqs"),
        pl.col("local_currency").alias("guarantor_local_currency"),
        group_revenue.alias(GUARANTOR_GROUP_REVENUE),
        group_assets.alias(GUARANTOR_GROUP_ASSETS),
        pl.col("is_managed_as_retail").alias(GUARANTOR_MANAGED_AS_RETAIL),
        pl.col("is_financial_sector_entity").alias(GUARANTOR_FSE_FLAG),
        pl.col("apply_fi_scalar").alias(GUARANTOR_APPLY_FI_SCALAR),
    ]
    if "country_code" in cp_names:
        cp_select_cols.append(pl.col("country_code").alias("guarantor_country_code"))
    if "scra_grade" in cp_names:
        cp_select_cols.append(pl.col("scra_grade").alias("guarantor_scra_grade"))

    exposures = exposures.join(
        counterparty_lookup.select(cp_select_cols),
        left_on="guarantor_reference",
        right_on="counterparty_reference",
        how="left",
    )

    # Ensure optional guarantor columns exist (fill null if not in counterparty data)
    post_join_names = exposures.collect_schema().names()
    fillers: dict[str, PolarsDataType] = {
        "guarantor_country_code": pl.String,
        "guarantor_scra_grade": pl.String,
    }
    missing = [n for n in fillers if n not in post_join_names]
    exprs = [pl.lit(None).cast(fillers[n]).alias(n) for n in missing]
    return (exposures.with_columns(exprs) if exprs else exposures), [*post_join_names, *missing]


def _join_guarantor_ratings(
    exposures: pl.LazyFrame, rating_inheritance: pl.LazyFrame | None
) -> pl.LazyFrame:
    """Join guarantor CQS / PD / internal_pd / internal-rating model id from rating inheritance.

    The model id (``GUARANTOR_MODEL_ID``, scratch) is the key the guarantor's
    model-level IRB permission is looked up by (P1.397); always joined, null when
    the rating has none.
    """
    if rating_inheritance is None:
        return exposures.with_columns(
            pl.lit(None).cast(pl.Int8).alias("guarantor_cqs"),
            pl.lit(None).cast(pl.Float64).alias("guarantor_pd"),
            pl.lit(None).cast(pl.Float64).alias("guarantor_internal_pd"),
            pl.lit(None).cast(pl.String).alias(GUARANTOR_MODEL_ID),
        )

    ri_names = rating_inheritance.collect_schema().names()
    rating_inheritance = ensure_columns(
        rating_inheritance,
        {
            name: ColumnSpec(pl.String, required=False)
            for name in ("internal_model_id", "internal_grade", "grade_model_id")
        },
        present=ri_names,
    )
    ri_cols = [
        pl.col("counterparty_reference"),
        pl.col("cqs").alias("guarantor_cqs"),
        pl.col("internal_model_id").alias(GUARANTOR_MODEL_ID),
        pl.col("internal_grade").alias("guarantor_internal_grade"),
        pl.col("grade_model_id").alias("guarantor_grade_model_id"),
    ]
    # Guarantor PD needed for Basel 3.1 parameter substitution (CRE22.70-85)
    if "pd" in ri_names:
        ri_cols.append(pl.col("pd").alias("guarantor_pd"))
    # Internal PD for approach determination (IRB requires internal rating)
    if "internal_pd" in ri_names:
        ri_cols.append(pl.col("internal_pd").alias("guarantor_internal_pd"))

    exposures = exposures.join(
        rating_inheritance.select(ri_cols),
        left_on="guarantor_reference",
        right_on="counterparty_reference",
        how="left",
    )

    missing_rating_cols: list[pl.Expr] = []
    if "pd" not in ri_names:
        missing_rating_cols.append(pl.lit(None).cast(pl.Float64).alias("guarantor_pd"))
    if "internal_pd" not in ri_names:
        missing_rating_cols.append(pl.lit(None).cast(pl.Float64).alias("guarantor_internal_pd"))
    if missing_rating_cols:
        exposures = exposures.with_columns(missing_rating_cols)
    return exposures


def _resolve_guarantees_multi_level(
    guarantees: pl.LazyFrame,
    exposures: pl.LazyFrame,
) -> pl.LazyFrame:
    """
    Expand facility and counterparty-level guarantees to exposure-level.

    Direct (loan/contingent) guarantees pass through unchanged. Facility-level
    guarantees are allocated pro-rata by ``ead_after_collateral`` to all child
    exposures under that facility. Counterparty-level guarantees are allocated
    pro-rata across all exposures of that counterparty.

    For amount-based guarantees (``amount_covered``), the amount is split
    proportionally. For percentage-based guarantees (``percentage_covered``),
    the percentage passes through unchanged since it applies equally to each
    child exposure's EAD.

    References:
        CRR Art. 213-217: Unfunded credit protection
        CRE22.70-85: Basel 3.1 guarantee substitution

    Args:
        guarantees: Guarantee data with beneficiary_type and beneficiary_reference
        exposures: Exposures with ead_after_collateral, parent_facility_reference,
                   counterparty_reference

    Returns:
        Guarantees expanded to exposure-level beneficiary_reference
    """
    guar_schema = guarantees.collect_schema()

    if "beneficiary_type" not in guar_schema.names():  # arch-exempt: early-exit guard
        return guarantees

    bt_lower = pl.col("beneficiary_type").str.to_lowercase()

    # --- 1. Direct guarantees — pass through unchanged ---
    direct_guarantees = guarantees.filter(bt_lower.is_in(DIRECT_BENEFICIARY_TYPES))

    expanded_parts: list[pl.LazyFrame] = [direct_guarantees]

    # --- 2. Facility-level guarantees — cascade pro-rata over the ancestor set ---
    # A guarantee pledged at any ancestor facility (parent, grandparent, ...
    # root) is allocated pro-rata across that facility's whole descendant subtree
    # — mirroring the collateral / provision cascade. The kernel's membership
    # helper explodes ``ancestor_facilities`` (parent + ancestors incl. self,
    # from the HierarchyResolver), falling back to the 1-element [parent] list
    # when absent — identical to the legacy single-level behaviour.
    exp_schema = exposures.collect_schema()
    has_parent_fac = "parent_facility_reference" in exp_schema.names()

    if has_parent_fac:
        facility_guarantees = guarantees.filter(bt_lower == "facility")
        fac_exposures = explode_facility_membership(exposures, exp_schema.names(), alias="_anc_fac")
        expanded_parts.append(
            _allocate_guarantees_pro_rata(facility_guarantees, fac_exposures, "_anc_fac")
        )

    # --- 3. Counterparty-level guarantees — allocate pro-rata ---
    cp_guarantees = guarantees.filter(bt_lower == "counterparty")
    expanded_parts.append(
        _allocate_guarantees_pro_rata(cp_guarantees, exposures, "counterparty_reference")
    )

    return pl.concat(expanded_parts, how="diagonal")


def _apply_guarantee_splits(
    guarantees: pl.LazyFrame,
    exposures: pl.LazyFrame,
) -> pl.LazyFrame:
    """
    Split guaranteed exposures into per-guarantor sub-rows.

    For each exposure with N guarantors (N >= 1), produces N+1 rows:
    - N guarantor sub-rows, each with that guarantor's covered amount
    - 1 remainder sub-row for the uncovered portion

    Non-guaranteed exposures pass through unchanged.

    References:
        CRR Art. 215-217: Each guarantor's portion receives its own risk weight

    Args:
        guarantees: Exposure-level guarantees (after multi-level resolution)
        exposures: Exposures with ead_after_collateral and parent_exposure_reference

    Returns:
        Exposures with guarantee portions set, potentially with additional rows
    """
    guar_cols = guarantees.collect_schema().names()

    # Pre-aggregate by (beneficiary_reference, guarantor) so that multiple
    # protections from the same guarantor (e.g. direct + facility-level) are
    # summed before we decide whether to split.
    guarantees = guarantees.group_by("beneficiary_reference", "guarantor").agg(
        _build_guarantee_agg_exprs(guar_cols),
    )

    # Refresh schema after aggregation
    guar_cols = guarantees.collect_schema().names()
    guar_select = _build_guarantee_select_cols(guar_cols)

    exposures_with_counts = _attach_guarantee_counts(exposures, guarantees)

    # --- Path 1: No guarantees ---
    no_guarantee = _build_no_guarantee_rows(exposures_with_counts)

    # --- Path 2: Guaranteed exposures — row splitting (N >= 1 guarantors) ---
    multi_joined, join_names = _join_multi_guarantees(
        exposures_with_counts, guarantees, guar_select
    )

    guarantor_sub_rows = _build_guarantor_sub_rows(multi_joined, join_names)
    remainder_sub_rows = _build_remainder_sub_rows(multi_joined, join_names)

    # Drop transient columns used during splitting
    transient = [
        "_guar_amount",
        "_guar_ratio",
        "_total_coverage",
        "_scale",
        "_crm_basis",
        "_post_collateral",
        "_split_basis",
        "_stock_basis",
        "_stock_ratio",
        "_total_stock_ratio",
        "_effective_amount",
        "_effective_ead",
        "_total_effective",
        "_funded_first_amount",
        "amount_covered",
    ]

    guarantor_sub_rows = _drop_columns_if_present(guarantor_sub_rows, transient)
    remainder_sub_rows = _drop_columns_if_present(remainder_sub_rows, transient)

    # Concat all paths
    parts = [no_guarantee, guarantor_sub_rows, remainder_sub_rows]
    return pl.concat(parts, how="diagonal_relaxed")


def _build_guarantee_agg_exprs(guar_cols: list[str]) -> list[pl.Expr]:
    """Build aggregation expressions for guarantees, preserving optional columns."""
    agg_exprs: list[pl.Expr] = [pl.col("amount_covered").sum().alias("amount_covered")]
    # (col_name, alias) — alias differs only for currency, where we always
    # rename to guarantee_currency for downstream FX mismatch logic.
    optional_first: list[tuple[str, str]] = [
        ("guarantee_reference", "guarantee_reference"),
        ("protection_type", "protection_type"),
    ]
    for src, alias in optional_first:
        if src in guar_cols:
            agg_exprs.append(pl.col(src).first().alias(alias))

    # Preserve guarantee currency for FX mismatch haircut (Art. 233(3-4)).
    # Use original_currency (pre-FX-conversion) if available, else currency.
    if "original_currency" in guar_cols:
        agg_exprs.append(pl.col("original_currency").first().alias("guarantee_currency"))
    elif "currency" in guar_cols:
        agg_exprs.append(pl.col("currency").first().alias("guarantee_currency"))

    # Remaining optional pass-through columns.
    for col in (
        "includes_restructuring",
        "guarantor_seniority",
        "guarantee_fx_haircut",
        "guarantee_restructuring_haircut",
    ):
        if col in guar_cols:
            agg_exprs.append(pl.col(col).first().alias(col))
    return agg_exprs


def _build_guarantee_select_cols(guar_cols: list[str]) -> list[str]:
    """Build the list of guarantee columns to select for the multi-join."""
    base = ["beneficiary_reference", "amount_covered", "guarantor"]
    optional = (
        "guarantee_reference",
        "protection_type",
        "guarantee_currency",
        "includes_restructuring",
        "guarantor_seniority",
        "guarantee_fx_haircut",
        "guarantee_restructuring_haircut",
    )
    return base + [c for c in optional if c in guar_cols]


def _attach_guarantee_counts(exposures: pl.LazyFrame, guarantees: pl.LazyFrame) -> pl.LazyFrame:
    """Attach a per-exposure guarantee_count and clear conflicting columns."""
    guarantee_counts = guarantees.group_by("beneficiary_reference").agg(
        pl.len().alias("guarantee_count"),
    )

    exposures_with_counts = exposures.join(
        guarantee_counts,
        left_on="exposure_reference",
        right_on="beneficiary_reference",
        how="left",
    ).with_columns(pl.col("guarantee_count").fill_null(0))

    existing = exposures_with_counts.collect_schema().names()
    to_drop = [c for c in _cols_to_drop_before_join() if c in existing]
    if to_drop:
        exposures_with_counts = exposures_with_counts.drop(to_drop)
    return exposures_with_counts


def _build_no_guarantee_rows(exposures_with_counts: pl.LazyFrame) -> pl.LazyFrame:
    """Return the pass-through rows for exposures with no guarantees."""
    return exposures_with_counts.filter(pl.col("guarantee_count") == 0).with_columns(
        pl.lit(0.0).alias("guaranteed_portion"),
        pl.col("ead_after_collateral").alias("unguaranteed_portion"),
        pl.lit(None).cast(pl.String).alias("guarantor_reference"),
        pl.lit(0.0).alias("guarantee_amount"),
        pl.lit(0.0).alias("original_guarantee_amount"),
        pl.lit(None).cast(pl.String).alias("protection_type"),
        pl.lit(None).cast(pl.String).alias("guarantee_currency"),
        pl.lit(None).cast(pl.Boolean).alias("includes_restructuring"),
        pl.lit(None).cast(pl.String).alias("guarantor_seniority"),
        pl.lit(0.0).alias("guarantee_fx_haircut"),
        pl.lit(0.0).alias("guarantee_restructuring_haircut"),
    )


def _join_multi_guarantees(
    exposures_with_counts: pl.LazyFrame,
    guarantees: pl.LazyFrame,
    guar_select: list[str],
) -> tuple[pl.LazyFrame, list[str]]:
    """Join guarantees onto guaranteed exposures and compute effective amounts.

    Returns the joined frame plus its post-join column names (reused by
    ``_build_guarantor_sub_rows`` so the schema is only materialised once).
    """
    multi_guar_exposures = exposures_with_counts.filter(pl.col("guarantee_count") >= 1)
    multi_guarantees = guarantees.select(guar_select)

    multi_joined = multi_guar_exposures.join(
        multi_guarantees,
        left_on="exposure_reference",
        right_on="beneficiary_reference",
        how="inner",
    )

    # CRR Art. 235(1) / 236(3): the covered part Eg = min(GA, E) measures the
    # exposure value E at the CCF=100% basis -- before any credit conversion
    # factor -- with the CCF re-applied to the covered/uncovered split afterwards.
    # Capping and pro-rating coverage against the post-CCF ead_after_collateral
    # would over-recognise cover on undrawn commitments (P1.218). On an SA row the
    # FCCM has reduced, E is the post-collateral E*_100 (Art. 111(3) / 228(1) and
    # the Art. 193(5) subdivision); everywhere else it is the gross ead_for_crm
    # (``_post_collateral_split_exprs``). The two coincide only on an
    # UNCOLLATERALISED on-balance-sheet row: on a collateralised SA loan the gross
    # basis wasted the guarantee (P1.459). ``amount_covered`` already holds the
    # valued protection GA (Art. 233 in protection_value, valued on the gross
    # basis; Art. 237-239 maturity scaling in this module).
    join_names = multi_joined.collect_schema().names()
    # Article 127 compares provisions at the item level. Keep its numerator
    # before allocating the accounting balances across the guarantee legs.
    multi_joined = multi_joined.with_columns(
        pl.coalesce(
            cs.by_name("provision_specific_allocated", require_all=False),
            cs.by_name("provision_allocated", require_all=False),
            pl.lit(None, dtype=pl.Float64),
        ).alias("specific_provision_before_guarantee"),
        crm_basis_expr(join_names),
        pl.col("amount_covered").alias("_guar_amount"),
    ).with_columns(_post_collateral_split_exprs(join_names))

    # Cap total coverage to the split basis using pro-rata scaling, then derive
    # the coverage fraction (Eg / E) and re-apply the CCF to size the covered EAD.
    return (
        multi_joined.with_columns(
            pl.col("_guar_amount").sum().over("parent_exposure_reference").alias("_total_coverage"),
        )
        .with_columns(
            pl.min_horizontal(
                pl.lit(1.0),
                pl.col("_split_basis") / pl.col("_total_coverage"),
            ).alias("_scale"),
        )
        .with_columns(
            (pl.col("_guar_amount") * pl.col("_scale")).alias("_effective_amount"),
        )
        .with_columns(
            _funded_first_amount_expr(join_names),
            # Coverage fraction of the split basis. Guard against a null/zero
            # basis (rows with no exposure value) to avoid division-by-zero.
            # The basis is the exposure side of the join above: a plain ``/``
            # moves the share by an ulp when one exposure is guaranteed.
            pl.when(pl.col("_split_basis") > 0)
            .then(ieee_quotient(pl.col("_effective_amount"), pl.col("_split_basis")))
            .otherwise(pl.lit(0.0))
            .alias("_guar_ratio"),
        )
        .with_columns(
            # Re-apply the CCF (Art. 236(3)): covered EAD = coverage fraction x
            # post-CCF EAD. Total EAD stays invariant; only the RW split moves.
            (pl.col("_guar_ratio") * pl.col("ead_after_collateral")).alias("_effective_ead"),
            # The guarantor leg's share of the GROSS stock: Eg / E' on a
            # post-collateral row (so the leg's own E* is exactly Eg), else the
            # same fraction as the EAD.
            pl.when(pl.col("_post_collateral") & (pl.col("_stock_basis") > 0))
            .then(ieee_quotient(pl.col("_effective_amount"), pl.col("_stock_basis")))
            .when(pl.col("_post_collateral"))
            .then(pl.lit(0.0))
            .otherwise(pl.col("_guar_ratio"))
            .alias("_stock_ratio"),
        )
        .with_columns(
            pl.col("_effective_ead")
            .sum()
            .over("parent_exposure_reference")
            .alias("_total_effective"),
            pl.col("_stock_ratio")
            .sum()
            .over("parent_exposure_reference")
            .alias("_total_stock_ratio"),
        )
    ), join_names


@cites("CRR Art. 193")
@cites("PS1/26, paragraph 193")
@cites("CRR Art. 235")
@cites("PS1/26, paragraph 235")
def _post_collateral_split_exprs(names: list[str]) -> list[pl.Expr]:
    """The exposure value E an SA guarantee is sized on, once collateral has reduced it.

    CRR / PS1/26 Art. 193(5): an SA exposure covered by more than one form of
    credit risk mitigation is subdivided into the parts each form covers, and
    each part is risk-weighted separately. Art. 235(1)(a)(i) sizes the covered
    part Eg = min(GA, E) on the Art. 111 exposure value at 100% of an
    off-balance-sheet item; Art. 111(3) lets funded protection amend that value
    and Art. 228(1) makes the FCCM E* the SA exposure value. So on an SA row
    whose ``collateral_adjusted_value`` is positive (FCCM collateral, Art. 219
    netted deposits included) E is E*_100 = max(0, E' - C_VAM) with
    E' = ``ead_for_crm`` x (1 + HE): the ``ead_after_collateral`` of
    ``collateral.py`` before its CCF. The guarantee covers the exposure LEFT
    AFTER the collateral — the E*-first reading the owner signed off for
    P1.459, also where C_VAM + GA exceeds E.

    Emits ``_post_collateral`` (that row set), ``_split_basis`` (E for the Eg
    cap: E*_100 there, the gross ``_crm_basis`` everywhere else) and
    ``_stock_basis`` (E', what the gross stock is divided over, so a guarantor
    leg holding Eg / E' of it has an E* of exactly Eg). Outside the row set:
    formula-IRB rows, and legacy slotting rows with no FCCM effect; an SA row under the Simple Method, whose
    ``collateral_adjusted_value`` ``undo_sa_ead_reduction`` has zeroed; and a
    direct caller's frame missing an input. Each keeps the gross split.
    """
    gross = pl.col("_crm_basis")
    inputs = ("approach", "collateral_adjusted_value", "ead_for_crm")
    if not all(name in names for name in inputs):
        return [
            pl.lit(False).alias("_post_collateral"),
            gross.alias("_split_basis"),
            gross.alias("_stock_basis"),
        ]
    e_prime = lgd_star_exposure_basis_expr(
        has_volatility_haircut="exposure_volatility_haircut" in names
    )
    slotting_fccm = pl.coalesce(
        pl.selectors.by_name("slotting_fccm_cvam", require_all=False),
        pl.lit(None, dtype=pl.Float64),
    ).is_not_null()
    post_collateral = (
        ((pl.col("approach") == ApproachType.SA.value) | slotting_fccm)
        & (pl.col("collateral_adjusted_value") > 0)
        & pl.col("ead_for_crm").is_not_null()
    )
    return [
        post_collateral.alias("_post_collateral"),
        pl.when(post_collateral)
        .then((e_prime - pl.col("collateral_adjusted_value")).clip(lower_bound=0.0))
        .otherwise(gross)
        .alias("_split_basis"),
        pl.when(post_collateral).then(e_prime).otherwise(gross).alias("_stock_basis"),
    ]


@cites("CRR Art. 193")
@cites("PS1/26, paragraph 193")
def _funded_first_amount_expr(names: list[str]) -> pl.Expr:
    """A guarantor's covered amount if the risk-weight-substituting funded protection covers first.

    CRR / PS1/26 Art. 193(5) subdivides an SA exposure into the parts each form of
    credit risk mitigation covers, and PS1/26 Art. 191A(2)(d) / 193(2) forbid
    counting any protection twice. The Art. 222 Simple-Method and Art. 232 values
    (``FUNDED_SUBSTITUTION_CARRIERS``) do not reduce the exposure value, so the
    split sizes the guarantee on the same E as without them — every guarantee
    covers BEFORE the funded protection. This is the cover if every guarantee
    covered after it instead: the funded protection C first, the guarantees
    sharing min(GA, E - C), pro-rata like the split's own cap. No provision
    orders the two forms; the SA stage, which knows the weights, places each
    guarantee before or after C so the lower weight covers first and sizes the
    ones after C from this (``engine/sa/rw_adjustments.py::apply_protection_order``,
    owner decision 2026-11-30). Equal to ``_effective_amount`` wherever
    C + GA <= E, where the order does not matter, and on every row that is not
    SA or carries no such protection.
    """
    funded = [pl.col(name) for name in FUNDED_SUBSTITUTION_CARRIERS if name in names]
    if not funded or "approach" not in names:
        return pl.col("_effective_amount").alias("_funded_first_amount")
    funded_total = pl.sum_horizontal(funded)
    applies = (pl.col("approach") == ApproachType.SA.value) & (funded_total > 0)
    basis = (pl.col("_split_basis") - funded_total).clip(lower_bound=0.0)
    scale = pl.min_horizontal(pl.lit(1.0), basis / pl.col("_total_coverage"))
    return (
        pl.when(applies)
        .then(pl.col("_guar_amount") * scale)
        .otherwise(pl.col("_effective_amount"))
        .alias("_funded_first_amount")
    )


@cites("CRR Art. 235")
def _build_guarantor_sub_rows(multi_joined: pl.LazyFrame, schema_names: list[str]) -> pl.LazyFrame:
    """Build the per-guarantor sub-rows for guaranteed exposures.

    Each leg takes its ``_stock_ratio`` share of the gross stock columns. On a
    post-collateral SA row (``_post_collateral_split_exprs``) the collateral is
    the OTHER form of CRM the Art. 193(5) subdivision separates from the
    guarantee, so no collateral valuation carrier follows the guarantor leg: it
    stays whole on ``__REM``, and the leg's own E* (gross less collateral) is its
    exposure value — what C 07.00 / OF 07.00 col 0150 and col 0200 report.

    The risk-weight-substituting funded protection (``FUNDED_SUBSTITUTION_CARRIERS``
    and the ``OTHER_FUNDED_PROTECTION_CARRIERS`` routed from it) is that other form
    on EVERY row, whatever the approach or the collateral method: none of it
    follows a guarantor leg, all of it stays on ``__REM`` (P1.493). The leg also
    carries ``FUNDED_FIRST_COVER_SCALE_COL``, its cover under the funded-first
    subdivision as a share of its cover here (``_funded_first_amount_expr``).

    ``schema_names`` is the post-join column set from ``_join_multi_guarantees``
    (reused here so the joined schema is only materialised once).
    """
    guar_stock_splits: list[pl.Expr] = [
        # Covered EAD (post-CCF) = coverage fraction x ead_after_collateral. The
        # nominal credit-protection amount (G*) stays on guarantee_amount /
        # original_guarantee_amount. CRR Art. 235(1) / 236(3).
        pl.col("_effective_ead").alias("guaranteed_portion"),
        pl.lit(0.0).alias("unguaranteed_portion"),
        pl.col("_effective_ead").alias("ead_after_collateral"),
        pl.col("_effective_amount").alias("guarantee_amount"),
        pl.col("_guar_amount").alias("original_guarantee_amount"),
        pl.col("guarantor").alias("guarantor_reference"),
        pl.concat_str(
            [pl.col("parent_exposure_reference"), pl.lit("__G_"), pl.col("guarantor")],
        ).alias("exposure_reference"),
    ]
    guar_stock_splits.extend(
        _leg_stock_expr(c, pl.col("_stock_ratio"), on_post_collateral_row=pl.lit(0.0))
        for c in _stock_split_cols()
        if c in schema_names
    )
    guar_stock_splits.extend(
        (pl.col(c) * 0.0).alias(c)
        for c in (*FUNDED_SUBSTITUTION_CARRIERS, *OTHER_FUNDED_PROTECTION_CARRIERS)
        if c in schema_names
    )
    guar_stock_splits.append(
        pl.when(pl.col("_effective_amount") > 0)
        .then(pl.col("_funded_first_amount") / pl.col("_effective_amount"))
        .otherwise(pl.lit(1.0))
        .alias(FUNDED_FIRST_COVER_SCALE_COL)
    )
    return multi_joined.with_columns(guar_stock_splits)


def _leg_stock_expr(column: str, share: pl.Expr, *, on_post_collateral_row: pl.Expr) -> pl.Expr:
    """One leg's value of a split stock column.

    ``share`` of the column, except a collateral valuation carrier
    (``COLLATERAL_VALUE_CARRIERS``) on a post-collateral SA row, which takes
    ``on_post_collateral_row`` times the column instead: none of it on a
    guarantor leg, all of it on ``__REM``.
    """
    if column not in COLLATERAL_VALUE_CARRIERS:
        return (pl.col(column) * share).alias(column)
    return (
        pl.when(pl.col("_post_collateral"))
        .then(pl.col(column) * on_post_collateral_row)
        .otherwise(pl.col(column) * share)
        .alias(column)
    )


@cites("CRR Art. 235")
def _build_remainder_sub_rows(multi_joined: pl.LazyFrame, schema_names: list[str]) -> pl.LazyFrame:
    """
    Build the borrower-retained remainder sub-row (the uncovered part), one per parent.

    CRR / PS1/26 Art. 235(1)(b): the uncovered part is E less the covered part,
    at the obligor's own risk weight. Emitted as one ``__REM`` row carrying a
    null ``guarantor_reference``. There is no tranched variant: protection that
    covers a band of the loss is screened out before the split
    (``protection_screen``, Art. 234 / 235(2)), so every recognised guarantee is
    an equal-seniority share of the exposure.

    Stock columns are split in proportion to the remainder's share of the parent
    EAD so downstream per-counterparty aggregations stay consistent — on a
    post-collateral SA row, the gross stock the guarantor legs did not take and
    every collateral valuation carrier whole (``_build_guarantor_sub_rows``). On
    every row it keeps the risk-weight-substituting funded protection whole
    (``FUNDED_SUBSTITUTION_CARRIERS``, ``OTHER_FUNDED_PROTECTION_CARRIERS``): the
    guarantor legs hold none of it (P1.493).
    ``schema_names`` is the post-join column set from ``_join_multi_guarantees``.
    """
    remainder = (
        multi_joined.sort("parent_exposure_reference", "guarantor")
        .group_by("parent_exposure_reference", maintain_order=True)
        .first()
    )
    retained = pl.col("ead_after_collateral") - pl.col("_total_effective")
    retained_ratio = (
        pl.when(pl.col("_post_collateral"))
        .then(pl.lit(1.0) - pl.col("_total_stock_ratio"))
        .when(pl.col("ead_after_collateral") > 0)
        .then(retained / pl.col("ead_after_collateral"))
        .otherwise(pl.lit(0.0))
    )
    rem_exprs: list[pl.Expr] = [
        pl.lit(0.0).alias("guaranteed_portion"),
        retained.alias("unguaranteed_portion"),
        retained.alias("ead_after_collateral"),
        pl.lit(0.0).alias("guarantee_amount"),
        pl.lit(0.0).alias("original_guarantee_amount"),
        pl.lit(None).cast(pl.String).alias("guarantor_reference"),
        pl.lit(None).cast(pl.String).alias("protection_type"),
        pl.lit(None).cast(pl.String).alias("guarantee_currency"),
        pl.lit(None).cast(pl.Boolean).alias("includes_restructuring"),
        pl.lit(None).cast(pl.String).alias("guarantor_seniority"),
        pl.lit(0.0).alias("guarantee_fx_haircut"),
        pl.lit(0.0).alias("guarantee_restructuring_haircut"),
        pl.concat_str(
            [pl.col("parent_exposure_reference"), pl.lit("__REM")],
        ).alias("exposure_reference"),
    ]
    rem_exprs.extend(
        _leg_stock_expr(c, retained_ratio, on_post_collateral_row=pl.lit(1.0))
        for c in _stock_split_cols()
        if c in schema_names
    )
    return remainder.with_columns(rem_exprs)


def _apply_cross_approach_ccf(
    exposures: pl.LazyFrame,
    *,
    present: list[str] | None = None,
    revised_table: bool = False,
) -> pl.LazyFrame:
    """
    Apply cross-approach CCF substitution for guaranteed exposures.

    When an IRB exposure (F-IRB or A-IRB) is guaranteed by an SA counterparty,
    the guaranteed portion must use SA CCFs for COREP C07 reporting.
    If the guarantor is also IRB, the original IRB CCF is retained.

    ``revised_table`` is the run's ``sa_revised_ccf_table`` pack Feature: the
    SA factor is the PS1/26 Art. 111(1) Table A1 one under Basel 3.1 (Row 5
    other commitments 40%, Row 7 unconditionally cancellable 10%, the issued /
    commitment residual split on ``is_obs_commitment``) and the CRR Annex I one
    otherwise. Before, the CRR table was used in both regimes, so a Basel 3.1
    F-IRB unconditionally cancellable line took 0% on its guaranteed part.

    THE SWAP IS PROVISIONAL. Whether the guarantee is recognised is decided
    later, in the IRB stage, so the leg's own IRB exposure value before the
    swap is kept on ``CROSS_APPROACH_CCF_OWN_EAD_COL`` (null where no swap
    happened). ``engine/irb/guarantee.py`` settles the leg back on it wherever
    the guarantee is not finally SA risk-weight substituted: a declined guarantee is not
    recognised, so the exposure keeps the IRB exposure value of CRR
    Art. 166(8)-(10) / PS1/26 Art. 166A-166D (CRR Art. 193(1)/(3), PS1/26
    Art. 193(2A)), and double default is priced on that value too (CRR
    Art. 153(3)). The CRM-exit ``ead_final`` keeps the swapped value, which
    is the Art. 111 basis the SA-equivalent for the output floor reads (P1.398).

    Returns:
        Exposures with CCF-adjusted guaranteed/unguaranteed portions
    """
    names = list(present) if present is not None else exposures.collect_schema().names()
    has_interest = "interest" in names
    has_risk_type = "risk_type" in names

    if not has_risk_type:
        return exposures

    # Only IRB exposures with SA guarantors and off-balance-sheet items
    needs_ccf_sub = (
        pl.col("approach").is_in([ApproachType.FIRB.value, ApproachType.AIRB.value])
        & (pl.col("guarantor_approach") == "sa")
        & (pl.col("guaranteed_portion") > 0)
        & (pl.col("nominal_amount") > 0)
    )

    sa_ccf = sa_ccf_expression(
        is_basel_3_1=revised_table,
        commitment_col="is_obs_commitment" if "is_obs_commitment" in names else None,
    )

    exposures = exposures.with_columns(
        [
            pl.when(pl.col("ead_after_collateral") > 0)
            .then(
                (pl.col("guaranteed_portion") / pl.col("ead_after_collateral")).clip(
                    upper_bound=1.0
                )
            )
            .otherwise(pl.lit(0.0))
            .alias("guarantee_ratio"),
            pl.when(needs_ccf_sub)
            .then(pl.col("ead_after_collateral"))
            .otherwise(pl.lit(None, dtype=pl.Float64))
            .alias(CROSS_APPROACH_CCF_OWN_EAD_COL),
            pl.col("ccf").alias("ccf_original"),
            pl.when(needs_ccf_sub).then(sa_ccf).otherwise(pl.col("ccf")).alias("ccf_guaranteed"),
            pl.col("ccf").alias("ccf_unguaranteed"),
        ]
    )

    # Recalculate EAD with split CCFs when cross-approach substitution applies
    # Use provision-adjusted on-balance and nominal when available
    has_provision_cols = "provision_on_drawn" in names

    if has_provision_cols and has_interest:
        on_bal = (drawn_for_ead() - pl.col("provision_on_drawn")).clip(
            lower_bound=0.0
        ) + interest_for_ead()
    elif has_provision_cols:
        on_bal = (drawn_for_ead() - pl.col("provision_on_drawn")).clip(lower_bound=0.0)
    elif has_interest:
        on_bal = on_balance_ead()
    else:
        on_bal = drawn_for_ead()

    # Use nominal_after_provision if available, else nominal_amount
    nominal_col = (
        pl.col("nominal_after_provision")
        if "nominal_after_provision" in names
        else pl.col("nominal_amount")
    )
    ratio = pl.col("guarantee_ratio")

    new_guaranteed = (on_bal * ratio) + (nominal_col * ratio * pl.col("ccf_guaranteed"))
    new_unguaranteed = (on_bal * (pl.lit(1.0) - ratio)) + (
        nominal_col * (pl.lit(1.0) - ratio) * pl.col("ccf_unguaranteed")
    )

    exposures = exposures.with_columns(
        [
            pl.when(needs_ccf_sub)
            .then(new_guaranteed)
            .otherwise(pl.col("guaranteed_portion"))
            .alias("guaranteed_portion"),
            pl.when(needs_ccf_sub)
            .then(new_unguaranteed)
            .otherwise(pl.col("unguaranteed_portion"))
            .alias("unguaranteed_portion"),
        ]
    )

    # Update ead_after_collateral and ead_from_ccf when substitution occurs
    exposures = exposures.with_columns(
        [
            pl.when(needs_ccf_sub)
            .then(pl.col("guaranteed_portion") + pl.col("unguaranteed_portion"))
            .otherwise(pl.col("ead_after_collateral"))
            .alias("ead_after_collateral"),
            pl.when(needs_ccf_sub)
            .then(
                nominal_col * ratio * pl.col("ccf_guaranteed")
                + nominal_col * (pl.lit(1.0) - ratio) * pl.col("ccf_unguaranteed")
            )
            .otherwise(pl.col("ead_from_ccf"))
            .alias("ead_from_ccf"),
        ]
    )

    return exposures


def _allocate_guarantees_pro_rata(
    guarantees: pl.LazyFrame,
    exposures: pl.LazyFrame,
    group_col: str,
) -> pl.LazyFrame:
    """Allocate amount-based guarantees pro-rata by ead_after_collateral within a group.

    Thin parameterisation of the allocation kernel's expand direction
    (:func:`rwa_calc.engine.kernels.allocation.expand_items_pro_rata`),
    preserving the guarantee-copy drift axes: the basis is
    ``ead_after_collateral`` (post-collateral EAD — deliberately different
    from the collateral copy's ``ead_for_crm``); the items -> weights join is
    INNER (facility / counterparty guarantees whose group has no exposures
    vanish silently); expanded rows are re-anchored as direct loan-level
    beneficiaries (``beneficiary_type = "loan"``).
    """
    return expand_items_pro_rata(
        guarantees,
        exposures,
        group_key=group_col,
        basis=pl.col("ead_after_collateral"),
        scale_columns=("amount_covered",),
        rewrite_type="loan",
    )


@cites("CRR Art. 193")
@cites("PS1/26, paragraph 193")
@cites("CRR Art. 235")
@cites("PS1/26, paragraph 235")
def redistribute_non_beneficial(
    exposures: pl.LazyFrame,
    *,
    extra_carriers: Sequence[str] = (),
    carrier_scope: pl.Expr | None = None,
) -> pl.LazyFrame:
    """
    Re-size the legs of a multi-guarantor exposure once some guarantees are declined.

    Runs in the calculators, after the benefit test has set
    ``is_guarantee_beneficial`` on every leg the CRM split produced. Where one
    parent carries a declined guarantor leg (no guarantor risk weight — an
    Art. 201 rejection — or one no lower than the exposure's unprotected weight)
    beside a beneficial one, the beneficial guarantors absorb the declined share, lowest
    ``guarantor_rw`` first (greedy), each up to its UNUSED protection. The
    unabsorbed part of a declined share stays on its own leg, at the obligor's
    risk weight, exactly as a declined single guarantee does.

    Everything is measured on the CCF=100% basis the split used (CRR Art. 235(1)
    "100 % of its value"; PS1/26 Art. 235(1)(a) "prior to the application of any
    applicable conversion factors"): a leg's basis share is its
    ``guarantee_amount`` (the pro-rated cover), its spare protection is
    ``original_guarantee_amount - guarantee_amount``. Each touched leg is then
    re-sized by ``new share / old share`` on EVERY money carrier it holds — the
    EAD waterfall, the covered / uncovered portions, the stock columns the split
    divided, and ``extra_carriers`` (the IRB branch's RWEA / EL carriers) — so a
    leg keeps its own post-CCF EAD per unit of basis. That matters on an IRB
    commitment, where a leg that stays SA-substituted carries the SA CCF and the
    others the IRB one — as settled by
    ``engine/irb/guarantee.py::_settle_cross_approach_ccf``, which the IRB stage
    runs FIRST so that a share a leg absorbs is sized on its settled factor. Its
    risk weight is a rate and does not move.

    Before this, the covered amount was moved but ``ead_final`` was not, so the
    absorbed share was charged on the beneficial leg AND kept on the declined
    one, and the spare protection was nominal cover less POST-CCF covered EAD.
    Measured: an undrawn 50%-CCF commitment to a 100% obligor with a 50%
    guarantor for half and a rejected one for the whole returned 583,333.33
    against 500,000 unprotected (correct 375,000).

    One redistribution runs per parent AND per real-estate part. The RE splitter
    runs before the calculators and splits each leg into a property-secured part
    (``re_split_role`` "secured" / "secured_rre" / "secured_cre") and a residual
    part, each at its own weight. The benefit test is ONE test per exposure, not
    per part (``engine/sa/rw_adjustments.py::apply_guarantee_substitution``,
    owner decision 2026-11-30): PS1/26 Art. 235(1)(b) "rn = the risk weight of
    the exposure calculated as if there were no unfunded credit protection" — the
    whole loan's blended weight — and Art. 235(1)(a) "Eg, shall equal min{GA, E}"
    over the whole exposure, so every part of a guarantor's leg carries the same
    flag, and a guarantor is recognised or disregarded (Art. 193(2A); CRR
    Art. 193(1)) on its covered amount of the whole exposure. The per-part grouping
    then spreads cover a beneficial guarantor absorbs over the RE parts the way
    the splitter spread the shares — in proportion to the parts' sizes, the
    engine's reading of which part the covered amount sits in — so no EAD moves
    between the secured and the residual part. A share is only ever absorbed by a
    leg of the same parent and the same ``re_split_role`` (null on an unsplit leg,
    which is its own group). Before the whole-loan test, a guarantor weighted
    between the parts was declined on the secured part and beneficial on the
    residual one, and without the grouping the declined secured share flowed into
    the residual leg's spare cover. Measured, CRR, a 1,000,000 loan to a 150%
    obligor, residential property 625,000, one 100% guarantor covering 3,000,000
    (whole-loan rn 92.5% < 100%: declined, 925,000 = unprotected): before P1.458
    1,175,000; per-part test, legs re-sized, no grouping 1,000,000; per-part test
    with the grouping 675,000. Against the code before P1.458 the whole-loan test
    moves RWEA BOTH ways: down where cover exceeds E (the double charge above),
    up where one guarantee covers no more than E — there the per-part test
    recognised it on the residual part alone with nothing to double-charge, so the
    same loan with a 1,000,000 guarantee went from 675,000 to 925,000. A split
    remainder (``__REM_sec`` / ``__REM_res``) is never a guarantor leg.

    The parts this function regroups are the whole loan's: the RE splitter gives
    each leg of a guaranteed parent its share of the property value in proportion
    to its exposure value (``engine/re_split/splitter.py::_leg_property_share_expr``,
    P1.492), so every leg carries the parent's secured fraction and the legs'
    secured parts sum to the whole loan's. Before P1.492 each leg was sized against
    the whole property, so a parent with two or more legs (a guarantee below E, or
    two guarantees) claimed the property once per leg. That understated ``rn`` and
    the RWEA below the Art. 235 figure (CRR, 150% obligor, property 625,000, one
    declined 400,000 guarantee: 465,000 against 925,000), and OVERSTATED it above
    the unprotected figure for an obligor weighted below the secured part (CRR 35%,
    or 100% on a property not meeting Art. 125 (Art. 124(1)); Basel 3.1 20%). A 0%
    central government: CRR 315,000 against 175,000, Basel 3.1 137,500 against
    68,750; a CRR 50% corporate on a non-qualifying property: 1,000,000 against
    812,500.

    ``carrier_scope``: rows it marks False keep their carriers, and the factor
    computed for them is left in ``UNAPPLIED_REDISTRIBUTION_SCALE`` (1.0 on rows
    inside the scope). The Basel 3.1 SA pass over the whole frame uses it, so the
    SA benefit test sizes the SA-equivalent of an IRB or slotting leg without
    moving the EAD that leg's own branch then weights. With a scope the column is
    always written — all 1.0 on a frame with nothing to redistribute — so the
    caller reads it without re-resolving the frame's schema.

    Kept elections and readings: the greedy order (a declined guarantee lets the
    best guarantor absorb its share, rather than being treated as absent);
    declining rather than applying a non-beneficial guarantee
    (``engine/sa/rw_adjustments.py::apply_guarantee_substitution``); and, on a
    real-estate-split exposure, covered and absorbed cover spread over the RE
    parts in proportion to their sizes — Art. 235(1)(a) defines the covered part
    as "the portion of the exposure that is in scope of the unfunded credit
    protection" without saying which part, and the proportional reading is the one
    that makes the uncovered parts sum to Art. 235(1)(b)'s ``En x rn``.

    References:
        CRR Art. 193(1): no higher RWEA or EL than the unprotected exposure
        PS1/26 CRM (CRR) Part Art. 193(1) (left blank), 193(2A): an institution
            may choose to disregard any item of credit protection
        CRR / PS1/26 Art. 235(1): the covered and uncovered parts sum to E;
            PS1/26 Art. 235(1)(a)-(b): Eg = min{GA, E} and rn over the whole exposure
        CRR Art. 125(1)(a), (2)(d); PS1/26 Art. 124F(1)(a)-(b): the property-secured
            part and the residual part of an exposure are weighted separately
    """
    cols = exposures.collect_schema().names()

    # Guard: need the columns created by _apply_guarantee_splits and the beneficial check
    required = [
        "parent_exposure_reference",
        "exposure_reference",
        "is_guarantee_beneficial",
        "guarantee_amount",
        "original_guarantee_amount",
        "guarantor_rw",
    ]
    if not all(c in cols for c in required):
        return with_unit_unapplied_scale(exposures, carrier_scope)

    is_sub_row = pl.col("parent_exposure_reference") != pl.col("exposure_reference")
    # The split emits one "<parent>__REM" remainder row per parent, but this runs
    # in the calculators, AFTER re_splitter has renamed a split remainder to
    # "__REM_sec" / "__REM_res" — so match the stem, not the suffix.
    is_guarantor_sub = is_sub_row & ~pl.col("exposure_reference").str.contains("__REM")
    beneficial = is_guarantor_sub & pl.col("is_guarantee_beneficial")
    declined = is_guarantor_sub & ~pl.col("is_guarantee_beneficial")
    share = pl.col("guarantee_amount")
    # A leg with no share has no carriers to grow, so it offers no spare protection.
    can_absorb = beneficial & (share > 0) & pl.col("original_guarantee_amount").is_not_null()

    # A missing split-role carrier means there is one unsplit group per parent.
    # Use the same window for fully sealed and older ledger shapes. Null parents
    # cannot be guarantee sub-legs and contribute zero freed/spare cover.
    exposures = exposures.with_columns(
        pl.coalesce(
            pl.selectors.by_name("re_split_role", require_all=False), pl.lit(None, dtype=pl.String)
        ).alias("_redistribution_part")
    )

    # Per parent and RE part: the declined share to free, and each beneficial
    # leg's spare protection — both on the CCF=100% basis.
    freed = pl.when(declined & share.is_not_null()).then(share.clip(lower_bound=0.0)).otherwise(0.0)
    exposures = exposures.with_columns(
        freed.sum().over("parent_exposure_reference", "_redistribution_part").alias("_freed_share"),
        pl.when(can_absorb)
        .then((pl.col("original_guarantee_amount") - share).clip(lower_bound=0.0))
        .otherwise(pl.lit(0.0))
        .alias("_spare_share"),
    )
    # Greedy fill, lowest guarantor RW first (exposure_reference breaks ties so the
    # allocation is deterministic). Non-beneficial rows carry no spare, so they
    # add nothing to the running total.
    exposures = exposures.with_columns(
        pl.col("_spare_share")
        .cum_sum()
        .over(
            "parent_exposure_reference",
            "_redistribution_part",
            order_by=["guarantor_rw", "exposure_reference"],
        )
        .alias("_cum_spare"),
        pl.col("_spare_share")
        .sum()
        .over("parent_exposure_reference", "_redistribution_part")
        .alias("_total_spare"),
    )
    absorbed = pl.min_horizontal(
        pl.col("_spare_share"),
        (pl.col("_freed_share") - pl.col("_cum_spare") + pl.col("_spare_share")).clip(
            lower_bound=0.0
        ),
    )
    taken = (
        pl.when(pl.col("_freed_share") > 0)
        .then(pl.min_horizontal(pl.col("_freed_share"), pl.col("_total_spare")))
        .otherwise(pl.lit(0.0))
    )
    scale = (
        pl.when(can_absorb)
        .then((share + absorbed) / share)
        .when(declined & (pl.col("_freed_share") > 0))
        .then(pl.lit(1.0) - taken / pl.col("_freed_share"))
        .otherwise(pl.lit(1.0))
    )
    in_scope = carrier_scope if carrier_scope is not None else pl.lit(True)
    exposures = exposures.with_columns(scale.alias("_redistribution_scale"))
    applied = pl.when(in_scope).then(pl.col("_redistribution_scale")).otherwise(pl.lit(1.0))

    carriers = dict.fromkeys((*_redistributed_carriers(), *extra_carriers))
    exposures = exposures.with_columns(
        (pl.col(name) * applied).alias(name) for name in carriers if name in cols
    )
    if carrier_scope is not None:
        exposures = exposures.with_columns(
            pl.when(in_scope)
            .then(pl.lit(1.0))
            .otherwise(pl.col("_redistribution_scale"))
            .alias(UNAPPLIED_REDISTRIBUTION_SCALE),
        )
    return _drop_columns_if_present(
        exposures,
        [
            "_redistribution_part",
            "_freed_share",
            "_spare_share",
            "_cum_spare",
            "_total_spare",
            "_redistribution_scale",
        ],
    )


def with_unit_unapplied_scale(
    exposures: pl.LazyFrame, carrier_scope: pl.Expr | None
) -> pl.LazyFrame:
    """Write a 1.0 ``UNAPPLIED_REDISTRIBUTION_SCALE`` where a scoped pass redistributes nothing.

    ``redistribute_non_beneficial`` with a ``carrier_scope`` always leaves the
    column on the frame; this is its value on a frame it returns early from (no
    guarantee split, or no guarantee machinery at all). Without a scope the frame
    is returned unchanged.
    """
    if carrier_scope is None:
        return exposures
    return exposures.with_columns(pl.lit(1.0).alias(UNAPPLIED_REDISTRIBUTION_SCALE))


@cites("CRR Art. 217")
@cites("CRR Art. 237")
@cites("PS1/26, paragraph 237")
def _apply_maturity_mismatch_to_guarantees(
    guarantees: pl.LazyFrame,
    exposures: pl.LazyFrame,
    config: CalculationConfig,
) -> pl.LazyFrame:
    """
    Apply CRR Art. 237/239(3) maturity mismatch treatment to guarantee amounts.

    When the protection's residual maturity ``t`` is shorter than the
    exposure's effective maturity ``T``, the covered amount ``G`` is scaled:

        GA = G* × (t - 0.25) / (T - 0.25)

    with ``T`` capped at 5.0 years and both ``t`` and ``T`` floored at 0.25.
    Scaling is applied to ``amount_covered`` (G*, already valued under
    Art. 233) before the split, so the reduced protection value propagates
    through cap-at-EAD.

    Three Art. 237 eligibility gates ZERO coverage (rather than merely scaling
    it) before the 239(3) formula, mirroring the collateral sibling in
    ``engine/crm/haircuts.py``. All three bind ONLY WHERE a maturity mismatch
    exists (Art. 237(2) chapeau) — matched / protection-outlives-exposure
    guarantees stay recognised:

    - Art. 237(1): credit protection whose RAW residual maturity is < 3 months
      AND shorter than the exposure is not recognised. The test runs on the
      pre-floor residuals so a short exposure — whose ``T`` also floors to 0.25
      and would mask the mismatch under the scaling formula — no longer retains
      full coverage.
    - Art. 162(3)/237(2)(b): where the exposure is subject to the one-day IRB
      maturity floor (daily-margined repos/SFTs), ANY maturity mismatch makes
      the protection ineligible. The ``has_one_day_maturity_floor`` flag is
      joined from the exposure; null/absent is PERMISSIVE (treated as no floor).
    - Art. 237(2)(a): protection whose ORIGINAL maturity is < 1 year is ineligible
      where a mismatch exists. Relocated here from an unconditional pre-filter
      (P1.232) so matched short-dated (e.g. trade-finance) guarantees are no
      longer discarded. Reads ``original_maturity_years`` (the original term, NOT
      the residual ``t``); null is PERMISSIVE (>= 1y).

    The protection residual maturity ``t`` is derived from the guarantee
    row's ``maturity_date`` if present, otherwise from
    ``original_maturity_years``. The exposure residual ``T`` is derived
    from the exposure's ``maturity_date``.

    References:
        CRR / PS1-26 Art. 237(1): <3-month-and-shorter protection ineligibility.
        CRR / PS1-26 Art. 237(2)(a): <1y-original protection, mismatch-conditioned.
        CRR / PS1-26 Art. 237(2)(b) with Art. 162(3): one-day-floor exposures
            + any mismatch => ineligible.
        CRR Art. 238(1): maturity of credit protection — ``t`` is the RESIDUAL
            maturity (time remaining to protection maturity), not the original
            contract term; the residual from ``maturity_date`` therefore wins
            and ``original_maturity_years`` is only a fallback.
        CRR Art. 239(3): maturity mismatch adjustment formula.
    """
    guar_schema = guarantees.collect_schema()
    guar_cols = guar_schema.names()
    exp_schema = exposures.collect_schema()
    exp_cols = exp_schema.names()

    # Need exposure maturity_date and at least one of guarantee maturity_date
    # / original_maturity_years to compute t and T.
    if "maturity_date" not in exp_cols:
        return guarantees
    has_guar_maturity_date = "maturity_date" in guar_cols
    has_guar_original_maturity = "original_maturity_years" in guar_cols
    if not (has_guar_maturity_date or has_guar_original_maturity):
        return guarantees

    # Bring exposure residual maturity (years) and the Art. 162(3) one-day
    # maturity-floor flag onto each guarantee row.
    exp_t_expr = exact_fractional_years_expr(config.reporting_date, "maturity_date").alias("_exp_T")
    exp_select = [pl.col("exposure_reference"), exp_t_expr]
    has_1d_floor_col = "has_one_day_maturity_floor" in exp_cols
    if has_1d_floor_col:
        exp_select.append(
            pl.col("has_one_day_maturity_floor").fill_null(False).alias("_has_1d_floor")
        )
    exp_lookup = exposures.select(exp_select)

    guarantees = guarantees.join(
        exp_lookup,
        left_on="beneficiary_reference",
        right_on="exposure_reference",
        how="left",
    )
    # Null-PERMISSIVE: an exposure with no flag, an absent column, or a
    # join-miss beneficiary is treated as NOT subject to the one-day floor
    # (mirrors the collateral sibling's default).
    if has_1d_floor_col:
        guarantees = guarantees.with_columns(pl.col("_has_1d_floor").fill_null(False))
    else:
        guarantees = guarantees.with_columns(pl.lit(False).alias("_has_1d_floor"))

    # Compute t = RESIDUAL maturity (Art. 238(1)): the time REMAINING to
    # protection maturity, derived from the guarantee ``maturity_date`` minus
    # the reporting date. ``original_maturity_years`` is the ORIGINAL contract
    # term and must NOT override the residual — otherwise a seasoned guarantee
    # (long original term, short residual) is over-recognised. It is used for
    # ``t`` only as a fallback when ``maturity_date`` is null. The separate
    # Art. 237(2)(a) >=1y eligibility gate upstream still reads
    # ``original_maturity_years`` (the original term). A null PROTECTION maturity
    # t stays PERMISSIVE — no scaling, no gate, full coverage (t-side unknown =>
    # no basis to reduce). This is asymmetric with the EXPOSURE maturity T, which
    # a null defaults CONSERVATIVELY to 5y below (Art. 237 targets short
    # protection on longer exposures, so an unknown exposure horizon must not
    # defeat the gates).
    if has_guar_maturity_date and has_guar_original_maturity:
        t_from_date = exact_fractional_years_expr(config.reporting_date, "maturity_date")
        t_raw = (
            pl.when(pl.col("maturity_date").is_not_null())
            .then(t_from_date)
            .otherwise(pl.col("original_maturity_years"))
        )
    elif has_guar_maturity_date:
        t_raw = exact_fractional_years_expr(config.reporting_date, "maturity_date")
    else:
        t_raw = pl.col("original_maturity_years")

    # Art. 239(3) floors / caps: t and T floored at 0.25, T capped at 5.0.
    # A null / join-miss exposure maturity defaults to a 5y exposure (the most
    # conservative recognised maturity), aligning with the collateral twin
    # (haircuts.py) so a guarantee on a null-maturity exposure is still subject
    # to the mismatch gates and the 239(3) scaling rather than silently keeping
    # full coverage.
    floor = pl.lit(0.25)
    cap = pl.lit(5.0)
    exp_T = pl.col("_exp_T").fill_null(5.0)  # raw exposure residual; null -> 5y
    t_eff_safe = (
        pl.when(t_raw.is_null())
        .then(pl.lit(None, dtype=pl.Float64))
        .otherwise(pl.max_horizontal(t_raw, floor))
    )
    # The 0.25 floor lives ONLY on the scaling denominator (its purpose); the
    # eligibility gates below compare the RAW residuals.
    exp_t_eff = pl.max_horizontal(pl.min_horizontal(exp_T, cap), floor)

    # Mismatch (floored) drives the Art. 239(3) scaling.
    is_mismatch = t_eff_safe.is_not_null() & (t_eff_safe < exp_t_eff)
    scale = (t_eff_safe - floor) / (exp_t_eff - floor)

    # Art. 237(1): a RAW protection residual < 3 months that is also shorter than
    # the exposure is not recognised. Tested pre-floor (audit: "raw t < 0.25 AND
    # t < raw T") so a short exposure — whose T also floors to 0.25 and would
    # mask the mismatch under the scaling formula — no longer retains full
    # coverage, while a protection that OUTLIVES a sub-3-month exposure (t >= T)
    # stays recognised (Art. 238: no adjustment when protection >= exposure).
    # (The collateral twin labels this sub-point 237(2)(a) and floors the
    # exposure maturity at 0.25 for its mismatch test; per the audit we compare
    # the raw T so the outlives case is not spuriously zeroed.)
    raw_mismatch = t_raw.is_not_null() & (t_raw < exp_T)
    short_protection = raw_mismatch & (t_raw < floor)
    # Art. 162(3)/237(2)(b): a one-day-M-floor exposure (daily-margined repo/SFT)
    # with ANY maturity mismatch makes the protection ineligible.
    one_day_floor_gate = pl.col("_has_1d_floor") & raw_mismatch
    # Art. 237(2)(a): unfunded protection whose ORIGINAL maturity is < 1 year is
    # ineligible ONLY where a maturity mismatch exists (Art. 237(2) chapeau) — a
    # matched or protection-outlives-exposure short-dated guarantee stays
    # recognised. Relocated here (P1.232) from the former UNCONDITIONAL pre-filter
    # in _prepare_guarantees, mirroring the collateral twin's conditioning
    # (haircuts.py). Null original maturity is PERMISSIVE (treated as >= 1y => not
    # ineligible), preserving the P1.10 policy. Reads the ORIGINAL term
    # (original_maturity_years), NOT the residual t that feeds the scaling (P1.219).
    orig_maturity = (
        pl.col("original_maturity_years").fill_null(10.0)
        if has_guar_original_maturity
        else pl.lit(10.0)
    )
    short_original_gate = raw_mismatch & (orig_maturity < 1.0)

    # Zero-gates take priority over the scaling; otherwise scale on mismatch,
    # else full coverage. Mirrors the collateral sibling (engine/crm/haircuts.py).
    scale_safe = (
        pl.when(short_protection | one_day_floor_gate | short_original_gate)
        .then(pl.lit(0.0))
        .when(is_mismatch)
        .then(scale)
        .otherwise(pl.lit(1.0))
    )

    guarantees = guarantees.with_columns(
        (pl.col("amount_covered") * scale_safe).alias("amount_covered"),
    )
    return _drop_columns_if_present(guarantees, ["_exp_T", "_has_1d_floor"])


def _drop_columns_if_present(lf: pl.LazyFrame, cols: list[str]) -> pl.LazyFrame:
    """Drop columns, ignoring absent ones (Polars ``strict=False``, no schema walk).

    Always derives, so an edge brand no longer survives a no-op drop. No call site here
    needs one; a future one gets ``EdgeContractViolation`` at bundle build, not a number.
    """
    return lf.drop(cols, strict=False)
