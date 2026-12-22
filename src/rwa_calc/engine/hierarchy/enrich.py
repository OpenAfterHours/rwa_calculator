"""
Unified-exposure-frame enrichment for the hierarchy stage.

Pipeline position:
    Loader -> HierarchyResolver (engine/hierarchy) -> Classifier
    Sub-module of the hierarchy stage package; consumed by ``unify``
    (QRRE propagation + rating attach) and ``resolver`` (short-term
    override, property coverage, LTV). The lending-group aggregates live in
    ``lending_groups``.

Key responsibilities:
- Coalesce QRRE-relevant facility-level columns onto every exposure row
  (Site B of the ``_FACILITY_QRRE_COUPLED_COLUMNS`` coupling), and attach each
  row's root (umbrella) facility limit, and what the row draws against it in
  the root's currency, for the QRRE aggregate cap.
- Attach counterparty rating fields (cqs / pd / internal_pd / model_id).
- Apply the per-exposure short-term ECAI rating override.
- Add property-collateral coverage and LTV metadata to the unified frame via
  ``.over()`` window allocation (``exposure_for_retail_threshold`` is the
  per-row amount ``lending_groups`` aggregates for the retail threshold).
- Flag every exposure residential real estate may secure, along every route
  the CRM allocates collateral on (``re_collateral_may_be_residential``).
- Carry the counterparty's country onto the equity exposures, which travel
  beside the unified frame and miss the classifier's attribute join.

References:
- CRR Art. 131: Short-term rating override for institutional exposures
- CRR Art. 135 / 136 / 138 / 139 / 140: ECAI rating use and mapping
- CRR Art. 123(c): retail threshold exclusion (residential property)
- CRR Art. 126: income-producing CRE risk-weight gate
- CRR Art. 154(4)(c) / PS1/26 Art. 147(5A)(c): the root facility limit that
  caps the QRRE per-individual aggregate under a multi-option facility
- PRA PS1/26 Art. 120(2B) Table 4A / Art. 122(3) Table 6A: short-term tables
- PRA PS1/26 Art. 121(4): SCRA short-term trade-finance LC window (the
  trade-LC flag is inherited from the loan's parent facility only)
- PRA PS1/26 Art. 124(4) / Art. 124A / Art. 124J: non-qualifying RE gate
- PRA PS1/26 Art. 124C: LTV for a property supplied without one (``re_ltv``)
- PRA PS1/26 Art. 124K: collateral-level ADC / pre-sold flags
- PRA PS1/26 Art. 124E(1)(a) / (4): the single primary-residence property flag
- PRA PS1/26 Art. 147(5B)/(5C): residential-security flag for the Basel 3.1
  retail IRB floors (``enrich_with_residential_security``)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import (
    misscoped_short_term_rating_warning,
    unsolicited_rating_not_filtered_warning,
)
from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.data.schemas import (
    REAL_ESTATE_COLLATERAL_TYPES,
    RESIDENTIAL_REAL_ESTATE_COLLATERAL_TYPES,
)
from rwa_calc.domain.enums import ExposureClass, PropertyType
from rwa_calc.engine.entity_class_maps import entity_types_by_sa_class
from rwa_calc.engine.hierarchy.facility_fx import build_facility_fx, with_facility_currency_factor
from rwa_calc.engine.hierarchy.ratings import applicable_external_assessments
from rwa_calc.engine.hierarchy.re_income_flag import (
    REPORTED_INCOME_FLAG,
    add_income_flag_scratch,
    add_unlinked_income_flag_scratch,
    income_flag_level_lookups,
)
from rwa_calc.engine.hierarchy.re_ltv import derive_missing_ltv
from rwa_calc.engine.kernels.allocation import (
    NO_DEFAULT,
    LevelSpec,
    allocate_multi_level,
    beneficiary_level_expr,
    coalesce_attribute_levels,
    level_attribute_lookup,
)
from rwa_calc.engine.utils import (
    has_required_columns,
    partition_by_nullable,
)

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import CounterpartyLookup
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.engine.hierarchy.facility_fx import FacilityFx
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


#: Scratch on the real-estate collateral rows: the allocation level each row is
#: linked at. The allocation kernel ORs a flag across the direct / facility /
#: counterparty levels, which alone cannot tell one linked property from two at
#: different levels; the PS1/26 Art. 124E(1)(a) single-property test counts the
#: levels a property is linked at from this column.
_RE_LINK_LEVEL = "_re_link_level"
#: Prefix of the per-level "a property is linked here" scratch flags.
_RE_PR_AT_PREFIX = "_re_pr_at_"


def propagate_facility_qrre_columns(
    exposures: pl.LazyFrame,
    facilities: pl.LazyFrame | None,
    *,
    fx: FacilityFx | None = None,
) -> pl.LazyFrame:
    """Coalesce QRRE-relevant facility-level columns onto every exposure row.

    ``facility_undrawn`` exposures already carry ``is_revolving``,
    ``is_qrre_transactor``, ``facility_limit`` (set in the facility-undrawn
    select); loans / contingents have NULLs from the diagonal_relaxed concat.
    This join fills them in from the parent facility.

    Always returns a frame where ``is_revolving``, ``is_qrre_transactor``,
    and ``facility_limit`` exist with safe defaults. When facilities are
    present, ``is_short_term_trade_lc`` is also inherited from the parent
    facility (and only from it — PS1/26 Art. 121(4) / CRR Art. 162(3)(b) are
    transaction-level conditions; review TR-01).

    Also attaches the two inputs of the umbrella cap on the Art. 154(4)(c) /
    Art. 147(5A)(c) QRRE per-individual aggregate (P1.355), both keyed on the
    row's ROOT facility (``root_facility_reference``):

    - ``root_facility_limit`` — the root's ``limit``. ``facility_limit`` cannot
      serve: a drawn leg under a multi-option facility carries its immediate
      sub-facility's limit, and a fully drawn umbrella emits no root-keyed leg.
    - ``root_facility_utilisation`` — what the row draws against that limit, in
      the root's currency (see ``_join_root_facility_limit``).

    Runs inside ``unify``, before ``engine/fx`` rebases the frame, so every
    amount is still in its own currency. ``fx`` is the run's
    :func:`facility_fx.build_facility_fx`; without it amounts are compared as
    stated, as when the run's conversion is off.
    """
    # Site B of the two-site QRRE coupling pinned by
    # `_FACILITY_QRRE_COUPLED_COLUMNS` (engine/hierarchy/__init__.py). Site A
    # lives in `facility_undrawn._undrawn_select_expressions` and projects the
    # same column set when synthesising facility_undrawn rows; here we
    # join+coalesce the parent facility's values onto loan / contingent
    # exposure rows. The two sites use deliberately different shapes (project
    # vs. join+coalesce) and must not be merged — only their column set is
    # shared.
    if facilities is not None:
        exposures, qrre_schema = _join_facility_qrre_columns(exposures, facilities)
    else:
        qrre_schema = set(exposures.collect_schema().names())

    # Ensure QRRE columns always exist with safe defaults.
    # After the facility join branch above, these columns may or may not exist
    # depending on the facility data. Reuse exp_schema from the join branch
    # (or check fresh if we skipped the branch entirely).
    exposures = _apply_qrre_defaults(exposures, qrre_schema)

    return _join_root_facility_limit(
        exposures, facilities, fx if fx is not None else build_facility_fx(None, None)
    )


@cites("CRR Art. 135")
@cites("CRR Art. 136")
@cites("CRR Art. 138")
@cites("CRR Art. 139")
def attach_counterparty_rating(
    exposures: pl.LazyFrame,
    counterparty_lookup: CounterpartyLookup,
) -> pl.LazyFrame:
    """Join counterparty rating fields onto every exposure row.

    ``cqs`` and ``pd`` are used by SA / IRB calculators; ``internal_pd`` is
    used by the classifier to gate IRB approach on internal-rating
    availability; ``external_cqs`` is carried for audit trail; ``model_id``
    (sourced from ``internal_model_id`` via the rating inheritance pipeline)
    links to model_permissions for per-model approach gating.
    """
    cp_schema = set(counterparty_lookup.counterparties.collect_schema().names())
    cp_select = [pl.col("counterparty_reference"), pl.col("cqs"), pl.col("pd")]
    if "internal_pd" in cp_schema:
        cp_select.append(pl.col("internal_pd"))
    if "external_cqs" in cp_schema:
        cp_select.append(pl.col("external_cqs"))
    if "external_rating_is_issue_specific" in cp_schema:
        cp_select.append(pl.col("external_rating_is_issue_specific"))
    if "internal_model_id" in cp_schema:
        cp_select.append(pl.col("internal_model_id"))

    exposures = exposures.join(
        counterparty_lookup.counterparties.select(cp_select),
        on="counterparty_reference",
        how="left",
    )

    # Ensure internal_pd, external_cqs, and model_id always exist for classifier
    rating_defaults = []
    if "internal_pd" not in cp_schema:
        rating_defaults.append(pl.lit(None).cast(pl.Float64).alias("internal_pd"))
    if "external_cqs" not in cp_schema:
        rating_defaults.append(pl.lit(None).cast(pl.Int8).alias("external_cqs"))
    # PRA PS1/26 Art. 139(2B): default provenance flag when no external rating
    # resolved — treat as issue-specific (legacy behaviour, no disapplication).
    if "external_rating_is_issue_specific" not in cp_schema:
        rating_defaults.append(
            pl.lit(True).cast(pl.Boolean).alias("external_rating_is_issue_specific")
        )
    if rating_defaults:
        exposures = exposures.with_columns(rating_defaults)

    # model_id: sourced from internal_model_id (rating inheritance pipeline).
    # We know internal_model_id was joined from cp_schema above.
    if "internal_model_id" in cp_schema:
        return exposures.with_columns(pl.col("internal_model_id").alias("model_id")).drop(
            "internal_model_id"
        )
    return exposures.with_columns(pl.lit(None).cast(pl.String).alias("model_id"))


@cites("CRR Art. 131")
@cites("CRR Art. 140")
def apply_short_term_rating_override(
    exposures: pl.LazyFrame,
    ratings: pl.LazyFrame | None,
    counterparty_lookup: CounterpartyLookup | None = None,
    errors: list[CalculationError] | None = None,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """Apply per-exposure short-term rating override.

    Short-term ECAI assessments under PRA PS1/26 Art. 120(2B) Table 4A and
    Art. 122(3) Table 6A are issue-specific — each rating row attaches to a
    single exposure via ``(scope_type, scope_id)``. When a short-term rating
    row matches an exposure, its ``cqs`` overrides the counterparty-level
    rating attached by ``attach_counterparty_rating`` and the derived
    ``has_short_term_ecai`` flag is set to True, signalling the SA engine to
    route via Table 4A / Table 6A.

    Scope matching:

    - ``scope_type='facility'``  -> matches the source facility's drawn loans,
      its synthetic ``facility_undrawn`` row, and any descendant exposure via
      ``parent_facility_reference`` / ``root_facility_reference``.
    - ``scope_type='loan'``      -> matches the loan exposure with the same
      ``exposure_reference`` and ``exposure_type='loan'``.
    - ``scope_type='contingent'`` -> matches the contingent exposure with the
      same ``exposure_reference`` and ``exposure_type='contingent'``.

    Each agency contributes its most recent assessment of the same item.
    Article 138 selects the worse of the two lowest risk weights across agencies.

    Art. 140(1) obligor-class gate (only when ``counterparty_lookup`` is
    given): a match is used only where the obligor's ``entity_type`` maps to the
    ``institution`` or ``corporate`` SA class under ``pack``'s
    ``entity_type_to_sa_class`` — the run's resolved pack, so the gate reads the
    same map the classifier later reads (P1.370).
    ``pack=None`` falls back to the module default binding in
    ``engine/entity_class_maps.py``; pipeline runs always pass the run's pack.

    Always returns ``exposures`` augmented with a ``has_short_term_ecai``
    boolean column (False when no override matched).
    """
    st_ratings = _prepare_short_term_lookup(ratings, errors)
    if st_ratings is None:
        return exposures.with_columns(pl.lit(False).alias("has_short_term_ecai"))

    exp_schema = set(exposures.collect_schema().names())
    match_branches = _build_short_term_match_branches(exp_schema)

    # Track which scope branches actually produce a match so we can
    # coalesce the resulting cqs in priority order: loan > contingent >
    # facility (most specific wins).
    joined_scopes: list[str] = []
    for scope, key_expr in match_branches:
        scope_lookup = st_ratings.filter(pl.col("_st_scope_type") == scope).select(
            [
                pl.col("_st_cp"),
                pl.col("_st_scope_id"),
                pl.col("_st_cqs").alias(f"_st_{scope}_cqs"),
            ]
        )
        exposures = exposures.with_columns(key_expr.alias(f"_match_key_{scope}"))
        exposures = exposures.join(
            scope_lookup,
            left_on=["counterparty_reference", f"_match_key_{scope}"],
            right_on=["_st_cp", "_st_scope_id"],
            how="left",
        ).drop(f"_match_key_{scope}")
        joined_scopes.append(scope)

    if not joined_scopes:
        return exposures.with_columns(pl.lit(False).alias("has_short_term_ecai"))

    # Coalesce in priority order: loan > contingent > facility (most
    # specific scope wins).
    priority = ["loan", "contingent", "facility"]
    ordered = [s for s in priority if s in joined_scopes]
    st_cqs_expr = pl.coalesce([pl.col(f"_st_{s}_cqs") for s in ordered])

    # Art. 140(1) / CRE21.16 obligor-class gate: short-term ECAI assessments may
    # be used ONLY for institution / corporate obligors. Join the raw entity_type
    # (from the counterparty lookup — no class column exists on the frame yet;
    # the classifier derives it later) and disqualify a match on any other class.
    # The class is read through the RUN's pack (P1.370), so the gate reads the
    # same entity_type_to_sa_class map the classifier reads.
    # A mis-scoped match is ignored: has_short_term_ecai stays False, cqs keeps
    # its counterparty-level value and _st_assessment_cqs stays null, so the row
    # AND the Art. 120(3)(c) spillover / Art. 140(2) contamination helpers that
    # run AFTER the gate all inherit the rejection for free.
    #   Ordering: (1) scope-match [above] -> (2) THIS GATE -> (3) spillover ->
    #   (4) contamination flags.
    has_gate = counterparty_lookup is not None
    if has_gate:
        by_class = entity_types_by_sa_class(pack)
        eligible = [
            *by_class.get(ExposureClass.INSTITUTION.value, ()),
            *by_class.get(ExposureClass.CORPORATE.value, ()),
        ]
        gate_lookup = counterparty_lookup.counterparties.select(
            pl.col("counterparty_reference"),
            pl.col("entity_type").str.to_lowercase().alias("_st_gate_entity_type"),
        )
        exposures = exposures.join(gate_lookup, on="counterparty_reference", how="left")
        # fill_null("") before is_in: Polars propagates null through is_in, so a
        # null/unknown entity_type (or a join-miss) would otherwise yield a NULL
        # eligibility -> a null has_short_term_ecai flag AND a null-dropped DQ009
        # filter (warning silently lost). "" resolves to ineligible -> clean
        # rejection + DQ009 emitted. Mirrors the entity_type null-guard idiom in
        # engine/sa/risk_weights.py.
        st_class_eligible = pl.col("_st_gate_entity_type").fill_null("").is_in(eligible)
    else:
        st_class_eligible = pl.lit(True)  # noqa: FBT003

    # Override: when a short-term cqs matched AND the obligor class is eligible,
    # replace the cqs column and set has_short_term_ecai=True. SA Tables 4A / 6A
    # are keyed off cqs only — rating_agency / rating_value are audit columns
    # added later by the classifier and intentionally not overridden here.
    #
    # Two scratch columns are carried into the obligor-level Art. 120(3)(c)
    # spillover step below: ``_st_assessment_cqs`` (the matched short-term ECAI
    # cqs, non-null only on the directly-rated ELIGIBLE exposure) and
    # ``_general_cqs`` (the obligor's pre-override counterparty cqs).
    has_st = st_cqs_expr.is_not_null() & st_class_eligible

    # Art. 140(1) DQ warning: a match rejected purely by the class gate (matched
    # but ineligible) is a mis-scoped rating — record one DQ009 per such
    # exposure before the scratch entity_type is dropped.
    if errors is not None and has_gate:
        _record_misscoped_st_ratings(
            exposures, st_cqs_expr.is_not_null() & st_class_eligible.not_(), errors
        )

    exposures = exposures.with_columns(
        [
            has_st.alias("has_short_term_ecai"),
            pl.when(has_st)
            .then(st_cqs_expr)
            .otherwise(pl.lit(None, dtype=pl.Int8))
            .cast(pl.Int8)
            .alias("_st_assessment_cqs"),
            pl.col("cqs").cast(pl.Int8).alias("_general_cqs"),
            pl.when(has_st).then(st_cqs_expr).otherwise(pl.col("cqs")).cast(pl.Int8).alias("cqs"),
        ]
    )
    exposures = _apply_obligor_short_term_spillover(exposures)
    # Art. 140(2) obligor-level contamination flags — reads the pristine
    # ``_st_assessment_cqs`` scratch here, BEFORE the drop below. The two flag
    # columns it emits are not ``_st_*`` scratch, so they survive the drop.
    exposures = _apply_obligor_st_contamination_flags(exposures)
    scratch = [f"_st_{s}_cqs" for s in joined_scopes] + ["_st_assessment_cqs", "_general_cqs"]
    if has_gate:
        scratch.append("_st_gate_entity_type")
    return exposures.drop(scratch)


def _record_unsolicited_ratings(
    counts: pl.DataFrame,
    errors: list[CalculationError],
) -> None:
    """Append one DQ015 warning per run if any assessment is flagged unsolicited.

    CRR / PS1-26 Art. 138 permits an unsolicited assessment only where the
    competent authority has confirmed the ECAI's unsolicited assessments do not
    differ in quality from its solicited ones. That confirmation is per-ECAI and
    supervisor-granted — not derivable from the rating row and carried by no
    input — so the engine cannot decide eligibility and does not filter.

    Surfacing it is what makes ``is_solicited`` a read column rather than a
    declared-and-ignored one (P1.291). One warning per run rather than per row:
    the condition is a portfolio-level governance fact about which ECAI
    permissions the firm holds, not a defect in any individual rating.

    ``counts`` gives eligible external rows and their supplied agencies. Only
    rows carrying an explicit ``False`` count — the
    column is nullable with a ``True`` default — taken by
    :func:`_prepare_short_term_lookup` in the same ``collect_all`` as the
    short-term lookup, so the count never pays a materialisation of its own.
    """
    count, agencies = counts.row(0)
    if count:
        errors.append(unsolicited_rating_not_filtered_warning(n=count, agencies=agencies))


def _record_misscoped_st_ratings(
    exposures: pl.LazyFrame,
    mis_scoped: pl.Expr,
    errors: list[CalculationError],
) -> None:
    """Append one DQ009 warning per Art. 140(1)-mis-scoped short-term rating.

    Targeted mid-pipeline collect of the mis-scoped rows' ``exposure_reference``
    and scratch ``_st_gate_entity_type`` only — the ratings/mis-scope set is a
    small dimension (empty on a well-scoped portfolio), so materialising just
    those two columns to build the per-exposure DQ messages is cheap.
    """
    dropped = (
        exposures.filter(mis_scoped).select("exposure_reference", "_st_gate_entity_type").collect()
    )
    for row in dropped.iter_rows(named=True):
        errors.append(
            misscoped_short_term_rating_warning(
                exposure_reference=row["exposure_reference"],
                obligor_entity_type=row["_st_gate_entity_type"],
            )
        )


def enrich_with_property_coverage(
    exposures: pl.LazyFrame,
    collateral: pl.LazyFrame | None,
) -> pl.LazyFrame:
    """
    Add property collateral coverage columns to exposures inline.

    Calculates two separate values per exposure:
    1. residential_collateral_value: For CRR Art. 123(c) retail threshold exclusion
       (only residential property counts for threshold exclusion)
    2. property_collateral_value: For retail_mortgage classification
       (both residential AND commercial property qualify for mortgage treatment)

    Uses .over() window functions for facility/counterparty allocation weights
    instead of group_by + join-back, avoiding plan tree branching.

    Args:
        exposures: Unified exposures with hierarchy metadata
        collateral: Collateral data with property_type and market_value

    Returns:
        Exposures with columns added: residential_collateral_value,
        property_collateral_value, has_facility_property_collateral,
        re_collateral_is_adc, re_collateral_is_presold,
        re_collateral_is_primary_residence, exposure_for_retail_threshold
    """
    # Per CRR Article 147, "total amount owed" = drawn amount only (not undrawn)
    exposures = exposures.with_columns(
        pl.col("drawn_amount").clip(lower_bound=0.0).alias("total_exposure_amount"),
    )

    required_cols = {
        "beneficiary_reference",
        "collateral_type",
        "market_value",
        "property_type",
    }
    if not has_required_columns(collateral, required_cols):
        return exposures.with_columns(
            [
                pl.lit(0.0).alias("residential_collateral_value"),
                pl.lit(0.0).alias("property_collateral_value"),
                pl.lit(0.0).alias("residential_collateral_value_uncapped"),
                pl.lit(0.0).alias("commercial_collateral_value_uncapped"),
                pl.lit(False).alias("has_facility_property_collateral"),
                pl.lit(False).alias("re_collateral_non_qualifying"),
                pl.lit(False).alias("re_collateral_is_adc"),
                pl.lit(False).alias("re_collateral_is_presold"),
                pl.lit(False).alias("re_collateral_is_primary_residence"),
                pl.col("total_exposure_amount").alias("exposure_for_retail_threshold"),
            ]
        )

    # Single filter for all property collateral; split residential inline
    all_property_collateral = collateral.filter(
        pl.col("collateral_type").str.to_lowercase() == "real_estate"
    )
    # PRA PS1/26 Art. 124(4): a single non-qualifying RE component (Art. 124A
    # failure, e.g. valuation-independence breach) forces the WHOLE mixed-RE
    # exposure to Art. 124J. Track per-beneficiary whether any RE collateral
    # row fails the qualifying test so the classifier can fire the gate.
    # ``is_qualifying_re`` has no schema default — null means "unreported"
    # and cannot establish the PRA qualifying conditions for a mixed pledge.
    is_non_qualifying_re = ~pl.col("is_qualifying_re").eq_missing(True)

    # Multi-level linking with .over() allocation weights
    exposures = _join_property_collateral_multi_level(
        exposures,
        all_property_collateral,
        is_non_qualifying_re=is_non_qualifying_re,
    )

    # Fill nulls, then cap at exposure amount and derive threshold.
    # Preserve the UNCAPPED residential / commercial RE collateral values
    # for the loan-splitter: the PRA PS1/26 Art. 124(4) pro-rata split is by
    # raw collateral value (and the 0.55xV cap is also on raw property value),
    # so the per-exposure cap applied below — which exists for the CRR retail
    # threshold — must not distort the split shares.
    exposures = (
        exposures.with_columns(
            [
                pl.col("residential_collateral_value").fill_null(0.0),
                pl.col("property_collateral_value").fill_null(0.0),
                pl.col("re_collateral_non_qualifying").fill_null(False),
            ]
        )
        .with_columns(
            [
                pl.col("residential_collateral_value").alias(
                    "residential_collateral_value_uncapped"
                ),
                (pl.col("property_collateral_value") - pl.col("residential_collateral_value"))
                .clip(lower_bound=0.0)
                .alias("commercial_collateral_value_uncapped"),
            ]
        )
        .with_columns(
            [
                pl.min_horizontal("residential_collateral_value", "total_exposure_amount").alias(
                    "residential_collateral_value"
                ),
                pl.min_horizontal("property_collateral_value", "total_exposure_amount").alias(
                    "property_collateral_value"
                ),
                (
                    pl.col("total_exposure_amount")
                    - pl.min_horizontal("residential_collateral_value", "total_exposure_amount")
                ).alias("exposure_for_retail_threshold"),
            ]
        )
    )

    return exposures


@cites("PS1/26, paragraph 147")
def enrich_with_residential_security(
    exposures: pl.LazyFrame,
    collateral: pl.LazyFrame | None,
    collateral_links: pl.LazyFrame | None,
) -> pl.LazyFrame:
    """
    Flag every exposure that residential real estate may secure.

    PS1/26 Art. 147(5B) assigns "retail exposures secured by residential
    immovable property" to the (d)(ii) subclass and Art. 147(5C) sends every
    other retail exposure to (d)(iii) other retail; the Basel 3.1 IRB floors
    PS1/26 ties to residential security (Art. 154(4A)(b), 163(1)(b),
    164(4)(a)) read this flag, through
    ``engine/irb/formulas.py::commercial_only_property_security_expr``, to keep
    a ``retail_mortgage`` row on them unless it is secured on commercial
    property ALONE (P1.324).

    ``re_collateral_may_be_residential`` is True where a collateral row that is,
    or may be, residential property reaches the exposure:

    - a row is residential when ``property_type`` is ``residential``, or its
      ``collateral_type`` is a residential synonym
      (``RESIDENTIAL_REAL_ESTATE_COLLATERAL_TYPES``); and it MAY be residential
      when it is real estate of any recognised spelling
      (``REAL_ESTATE_COLLATERAL_TYPES``) not reported as ``commercial`` — an
      ADC or unreported property type is not evidence that it is not a house;
    - it reaches the exposure along every route the CRM allocates collateral
      on: pledged directly (exposure / loan / contingent, or an unrecognised
      beneficiary type, as the CRM reads it), at the parent facility or ANY
      ancestor facility (the CRM's Art. 230-231 cascade over the facility
      tree), at the obligor, and at each ``collateral_links`` beneficiary at
      its own level. The collateral row's own beneficiary counts too, even
      where the links table re-routes the item.

    It records presence, not recognition: a house that the CRM does not credit
    (ineligible, or a zero link slice) still counts, because the floors ask
    what secures the exposure, and a wrongly residential row only keeps the
    treatment it had before P1.324. It is never weighted and never depends on
    input row order, unlike ``residential_collateral_value`` (drawn-basis, 0
    on an undrawn row) and ``property_type`` (keep-first).

    It reads only the ``collateral`` and ``collateral_links`` tables; with no
    usable collateral table it is False everywhere.

    Args:
        exposures: Unified exposures with ``exposure_reference``,
            ``parent_facility_reference``, ``counterparty_reference`` and the
            ``ancestor_facilities`` closure (parent + every ancestor to root;
            absent -> the immediate parent only)
        collateral: Collateral with beneficiary, ``collateral_type`` and
            ``property_type`` columns
        collateral_links: The optional M:N collateral -> beneficiary table

    Returns:
        Exposures with ``re_collateral_may_be_residential`` added (Boolean,
        never null)
    """
    items = _residential_security_items(collateral, collateral_links)
    if items is None:
        return exposures.with_columns(pl.lit(False).alias("re_collateral_may_be_residential"))

    return allocate_multi_level(
        exposures,
        items,
        values={},
        basis=pl.lit(0.0),
        level_of=beneficiary_level_expr(unknown="direct"),
        levels=(
            LevelSpec("direct", "exposure_reference", pro_rata=False),
            LevelSpec("facility", "parent_facility_reference", cascade=True),
            LevelSpec("counterparty", "counterparty_reference", pro_rata=False),
        ),
        flag_values={"re_collateral_may_be_residential": pl.col("_rs_present").any()},
    )


def attach_obligor_country_to_equity(
    equity_exposures: pl.LazyFrame | None,
    counterparties: pl.LazyFrame,
) -> pl.LazyFrame | None:
    """Carry each equity holding's counterparty country onto it as ``cp_country_code``.

    Equity exposures travel beside the unified frame and never pass through the
    classifier, which is where every other exposure picks up its counterparty's
    attributes. So an equity or CIU holding reached the results ledger with NO
    country even though the input names one — and the geographical breakdown
    (C 09.01 / OF 09.01, by "residence of the obligor", PS1/26 Annex II §3.4
    ¶86) counted it on the all-countries sheet and on no country sheet.
    Measured on the off-balance-sheet reporting portfolio: country sheets
    25,000,000 against a total of 33,000,000, the difference one CIU holding
    whose counterparty is in GB (``boe_b0904``, ERROR).

    Only the country is carried. The other counterparty attributes
    (``cp_entity_type`` and the rest) are deliberately NOT joined here: several
    reporting predicates read them, and an equity holding acquiring an entity
    type is a behaviour change with its own evidence to bring.

    ``counterparties`` is the sealed counterparty lookup, so ``country_code`` is
    guaranteed present (``CP_LOOKUP_COUNTERPARTIES_EDGE``) — the same guarantee
    the classifier's attribute join relies on. The lookup is reduced to one row
    per counterparty so the join cannot fan a holding out.
    """
    if equity_exposures is None:
        return None
    countries = counterparties.select(
        "counterparty_reference", pl.col("country_code").alias("cp_country_code")
    ).unique(subset=["counterparty_reference"], keep="first")
    return equity_exposures.join(countries, on="counterparty_reference", how="left")


def add_collateral_ltv(
    exposures: pl.LazyFrame,
    collateral: pl.LazyFrame | None,
    *,
    pack: ResolvedRulepack,
) -> pl.LazyFrame:
    """
    Add LTV and property metadata from collateral for real estate risk weights.

    Joins collateral property_ltv, property_type, is_income_producing, and
    is_qualifying_re to exposures where collateral is linked via
    beneficiary_reference. For mortgages and commercial RE, LTV determines risk
    weight. For CRE (CRR Art. 126), income cover status determines 50% vs 100%
    risk weight. Non-qualifying RE (Art. 124J) gets separate treatment under B31.

    Supports three levels of collateral linking based on beneficiary_type:
    1. Direct (exposure/loan): beneficiary_reference matches exposure_reference.
       Under Basel 3.1 the material-dependence flag is also read from a property
       pledged with ``beneficiary_type = "contingent"`` (the full
       ``DIRECT_BENEFICIARY_TYPES`` set the property-coverage step places at the
       exposure); its other attributes are not (the preserved LTV-copy drift).
    2. Facility: beneficiary_reference matches parent_facility_reference
    3. Counterparty: beneficiary_reference matches counterparty_reference

    A real-estate row supplied WITHOUT a ``property_ltv`` still contributes its
    property attributes (type, Art. 124A qualifying flag, income dependence,
    prior charges); within a level a row that carries an LTV is preferred. The
    loan row's own ``ltv`` and ``is_qualifying_re`` are the last fallback, and
    where no LTV is supplied at all it is derived from the linked property value
    (:func:`re_ltv.derive_missing_ltv`, PS1/26 Art. 124C). Before this, a
    null-LTV row was dropped whole — its ``is_qualifying_re=False`` or
    commercial type with it — and any collateral file at all discarded the
    loan-level ``ltv`` (review RE-10 / CL-08).

    Material dependence (``has_income_cover``) — the collateral loader no longer
    defaults ``is_income_producing`` to False (P1.262), so a null reaches here as
    "not assessed". What happens to it is regime-specific, through the
    ``re_unassessed_income_flag_defers_to_other_sources`` Feature:

    - **Basel 3.1 (on).** A property row that does not report the flag does not
      mask one reported by another row at the same level or at a less specific
      level (facility / counterparty), a ``contingent`` pledge's flag is read
      (``re_income_flag.income_flag_level_lookups``), and
      the loan row's own ``has_income_cover`` and ``property_type`` are the last
      fallback — a collateral frame that does not describe the loan no longer
      overwrites them. Where no row it reads reports the flag (a row pledged
      under an unrecognised ``beneficiary_type`` is not read) it stays NULL,
      for the classifier to resolve by PS1/26 Art. 124E
      (``engine/classify/re_dependence.py``). A less specific explicit False is
      taken the same way (not dependent; RE008 names it where no exception can
      apply). That reading stands for PURE residential security. PURE
      commercial security reads each property (Art. 124E(6)): any linked row's
      True makes it dependent and any unreported one leaves it unassessed,
      whatever the others report. MIXED security takes the keep-first row of the
      most specific level that links a property, null included. Both need the
      property coverage this function runs before, so they are carried in
      scratch columns to ``re_income_flag.settle_income_flag_by_security``.
    - **CRR (off) — unchanged by P1.262 (owner sign-off).** One row is read per
      level (the keep-first row; ``exposure`` / ``loan`` pledges only at the
      direct level), and its null reads as False at its own level, so it masks
      a less specific level's flag as the loader default did; the coalesced flag defaults to
      False; and a collateral frame still replaces the loan row's
      ``has_income_cover`` and ``property_type``. Adopting the Basel 3.1
      precedence here would surface True flags that CRR cannot price yet: a
      dependent residential exposure outside the mortgage class keeps its
      counterparty weight (CQS1 corporate 20%) rather than the CRR Art. 124(1)
      100%, so the change would lower RWA for obligors weighted below the
      Art. 125 35% and raise it for the rest (P1.262 residual).

    ``property_type`` leaves here lowercased on both paths (collateral or
    loan-level) — the same normalisation the input contract's DQ006 check
    applies — so a downstream reader may compare it exactly to ``"commercial"``
    / ``"residential"`` (:func:`_lowercase_property_type`, P1.362). Lowercasing
    is all it does: a value DQ006 rejects (``"Comercial"``, ``" commercial"``)
    comes out lowercased but still matches no limb, and loan-level
    ``property_type`` is not value-checked at all.

    Args:
        exposures: Unified exposures with exposure_reference
        collateral: Collateral data with beneficiary_reference and property_ltv (optional)
        pack: The run's resolved rulepack (the precedence Feature above).

    Returns:
        Exposures with ltv, ltv_derived, property_type, has_income_cover, and
        is_qualifying_re columns added
    """
    defers = pack.feature("re_unassessed_income_flag_defers_to_other_sources")
    # Check if collateral is valid for LTV processing
    # Requires beneficiary_reference and property_ltv columns
    required_cols = {"beneficiary_reference", "property_ltv"}
    if not has_required_columns(collateral, required_cols):
        exposures = _add_ltv_defaults_for_missing_collateral(exposures).with_columns(
            _lowercase_property_type()
        )
        return add_unlinked_income_flag_scratch(exposures) if defers else exposures

    # Real-estate rows only, the test the property-coverage, linked-property and
    # LTV-derivation steps apply: a ``property_ltv`` on a machine or a receivable
    # describes no property, and read here it priced the loan as a mortgage
    # (P1.502). A row without an LTV counts, because its other attributes still
    # describe the security. A stable sort puts LTV-bearing rows first, so the
    # per-level keep-first lookup below picks one whenever a beneficiary has any.
    ltv_collateral = collateral.filter(
        pl.col("collateral_type").str.to_lowercase() == "real_estate"
    ).sort(pl.col("property_ltv").is_null(), maintain_order=True)
    # The loan row's own property data, kept as the last fallback. Its
    # ``property_type`` / ``has_income_cover`` survive only under Basel 3.1.
    loan_fallbacks: tuple[tuple[str, str], ...] = (
        ("ltv", "_loan_ltv"),
        ("is_qualifying_re", "_loan_qualifying_re"),
    )
    if defers:
        loan_fallbacks += (
            ("property_type", "_loan_property_type"),
            ("has_income_cover", "_loan_has_income_cover"),
        )
    exposures = exposures.with_columns(
        pl.col(col).alias(loan_col) for col, loan_col in loan_fallbacks
    )

    # Multi-level linking: separate collateral by beneficiary_type, then
    # coalesce direct -> facility -> counterparty so the most specific
    # collateral wins (the allocation kernel's attribute-precedence sibling).
    # The collateral frame is sealed at the loader edge, so the four property
    # columns always exist. NOTE the preserved LTV-copy drift: the direct filter
    # of the PROPERTY attributes is ``["exposure", "loan"]`` with no otherwise —
    # a property pledged with ``beneficiary_type = "contingent"`` gives its
    # contingent no LTV / type / qualifying flag / prior charge here (unlike the
    # property-coverage copy, which places it at the exposure).
    # ``is_income_producing`` has no loader default (null = not assessed,
    # P1.262). CRR reads it as False on the one row taken per level, as the
    # loader default did. Basel 3.1 reads it through its own per-level lookups
    # (``re_income_flag.income_flag_level_lookups``): a reported flag is not
    # masked by an unreported row, and a ``contingent`` pledge's flag is read;
    # commercial security reads each property (``settle_income_flag_by_security``).
    # The ranked-charge shares (Art. 124C(3) / 124F(2) / 124H(2)) travel with the
    # other property attributes.
    charge_columns = (
        "external_prior_charge_ltv",
        "own_prior_charge_ltv",
        "external_pari_passu_ltv",
    )
    ltv_collateral = ensure_columns(
        ltv_collateral, {name: ColumnSpec(pl.Float64, required=False) for name in charge_columns}
    )
    property_attributes: tuple[tuple[str, pl.Expr], ...] = (
        *((name, pl.col(name)) for name in charge_columns),
        ("ltv", pl.col("property_ltv")),
        ("property_type", pl.col("property_type")),
        ("qualifying_re", pl.col("is_qualifying_re")),
        ("prior_charge_ltv", pl.col("prior_charge_ltv")),
    )
    if not defers:
        crr_flag = pl.coalesce(pl.col("is_income_producing"), pl.lit(False))
        property_attributes += (("income_cover", crr_flag),)
    beneficiary_type = pl.col("beneficiary_type").str.to_lowercase()
    lookups: list[tuple[pl.LazyFrame, str, str]] = [
        (
            level_attribute_lookup(
                ltv_collateral, filter_expr=level, prefix=prefix, attributes=property_attributes
            ),
            key,
            f"{prefix}_ref",
        )
        for prefix, level, key in (
            ("direct", beneficiary_type.is_in(["exposure", "loan"]), "exposure_reference"),
            ("facility", beneficiary_type == "facility", "parent_facility_reference"),
            ("cp", beneficiary_type == "counterparty", "counterparty_reference"),
        )
    ]
    if defers:
        lookups += income_flag_level_lookups(ltv_collateral)
    for lookup, key, ref in lookups:
        exposures = exposures.join(lookup, left_on=key, right_on=ref, how="left")

    prefixes = ("direct", "facility", "cp")
    if defers:
        exposures = add_income_flag_scratch(
            exposures, prefixes=prefixes, exposure_flag=pl.col("_loan_has_income_cover")
        )

    # Earliest-prefix non-null wins. Basel 3.1: has_income_cover stays null
    # when no level (nor, below, the loan row) provided a value — the
    # classifier resolves it (P1.262). CRR: False, as before P1.262.
    income_flag_spec = (
        (REPORTED_INCOME_FLAG, "has_income_cover", NO_DEFAULT)
        if defers
        else ("income_cover", "has_income_cover", False)
    )
    exposures = coalesce_attribute_levels(
        exposures,
        prefixes=prefixes,
        specs=(
            ("ltv", "ltv", NO_DEFAULT),
            ("property_type", "property_type", NO_DEFAULT),
            income_flag_spec,
            ("qualifying_re", "is_qualifying_re", NO_DEFAULT),
            ("prior_charge_ltv", "prior_charge_ltv", NO_DEFAULT),
            *((name, name, NO_DEFAULT) for name in charge_columns),
        ),
    )
    # The value read from a linked collateral row (above) wins; the loan row's
    # own is the fallback.
    exposures = (
        exposures.with_columns(
            pl.coalesce(col, loan_col).alias(col) for col, loan_col in loan_fallbacks
        )
        .drop([loan_col for _, loan_col in loan_fallbacks])
        # After the loan fallback, so a loan-level ``property_type`` is
        # canonicalised too (P1.362).
        .with_columns(_lowercase_property_type())
    )
    return derive_missing_ltv(exposures, collateral)


def _join_facility_qrre_columns(
    exposures: pl.LazyFrame,
    facilities: pl.LazyFrame,
) -> tuple[pl.LazyFrame, set[str]]:
    """Join facility-side QRRE / limit / termination / trade-LC columns onto exposures.

    Scratch: facility-side QRRE / limit / termination / trade-LC columns join
    as ``_fac_*`` on ``parent_facility_reference`` (the IMMEDIATE parent),
    get coalesced into their unprefixed exposure-level counterparts
    (``is_revolving``, ``is_qrre_transactor``, ``facility_limit``,
    ``facility_termination_date``, ``is_short_term_trade_lc``), then dropped
    via the scratch aliases.
    The facilities frame is sealed at the loader edge, so every source
    column exists and the Boolean ones are non-null.
    """
    # (facility column, scratch alias, exposure-level column, fill-null bool default)
    fac_specs: tuple[tuple[str, str, str, bool], ...] = (
        ("is_revolving", "_fac_revolving", "is_revolving", True),
        ("is_qrre_transactor", "_fac_transactor", "is_qrre_transactor", True),
        # PRA PS1/26 Art. 147(5A)(b): facility "secured" attestation, fill_null
        # False (a facility with no attested collateral is unsecured).
        ("is_secured", "_fac_secured", "is_secured", True),
        ("limit", "_fac_limit", "facility_limit", False),
        (
            "facility_termination_date",
            "_fac_termination_date",
            "facility_termination_date",
            False,
        ),
        # PS1/26 Art. 120(2A) / 121(4) ("the exposure arose from the movement of
        # goods") and CRR Art. 162(3)(b) / PS1/26 Art. 162(3)(e) (self-liquidating
        # trade finance) are properties of the TRANSACTION, so a drawn loan takes
        # the trade-LC flag from its OWN parent facility only, never from a
        # sibling facility of the same counterparty (review TR-01: the former
        # counterparty-level OR broadcast flagged every loan of any counterparty
        # holding one trade-LC facility). Rows that carry their own sealed value
        # (contingents, facility_undrawn) keep it — coalesce reads the row first.
        ("is_short_term_trade_lc", "_fac_trade_lc", "is_short_term_trade_lc", True),
    )

    fac_select: list[pl.Expr] = [pl.col("facility_reference").alias("_fac_ref")]
    fac_select.extend(pl.col(src_col).alias(alias) for src_col, alias, _, _ in fac_specs)

    exposures = exposures.join(
        facilities.select(fac_select),
        left_on="parent_facility_reference",
        right_on="_fac_ref",
        how="left",
    )

    # Single schema check covers both QRRE coalesce and default columns
    exp_schema = set(exposures.collect_schema().names())
    exposures = exposures.with_columns(
        [
            _build_qrre_coalesce_expr(alias, exp_col, exp_schema, fill_false)
            for _src_col, alias, exp_col, fill_false in fac_specs
        ]
    )

    # Drop temporary join columns
    exposures = exposures.drop([alias for _src_col, alias, _exp_col, _fill in fac_specs])
    return exposures, exp_schema


@cites("CRR Art. 154(4)")
@cites("PS1/26, paragraph 147")
def _join_root_facility_limit(
    exposures: pl.LazyFrame,
    facilities: pl.LazyFrame | None,
    fx: FacilityFx,
) -> pl.LazyFrame:
    """Attach ``root_facility_limit`` and ``root_facility_utilisation``.

    Both are keyed on ``root_facility_reference`` (set by
    ``unify._join_facility_metadata`` for every leg — the multi-level root, the
    parent itself for a single-level facility, null for a row with no facility),
    so a loan drawn under a sub-facility and the root's own waterfall / residual
    legs carry the SAME umbrella terms.

    - ``root_facility_limit``: the root's limit as supplied, in the root's
      currency, never fabricated — null when the root has no limit, and a typed
      null with no facilities frame. The facilities table may repeat a
      reference (DQ004; the run continues), so the join reads ONE row per
      reference (``_root_facility_terms``) and can never copy a leg.
    - ``root_facility_utilisation``: what the row draws against the root's
      limit, in the ROOT's currency — the amounts headroom netting reads
      (``facility_undrawn.facility_utilisation_rows``): a loan's drawn balance
      and a contingent's amount, which the unified frame holds in
      ``drawn_amount`` when on-balance-sheet and ``nominal_amount`` when off.
      Each is floored at zero, so a credit balance never understates the
      drawings. A headroom row (undrawn, waterfall, residual, facility share)
      draws nothing. Null where the run holds no rate to put a non-zero drawing
      in the root's currency: unmeasurable, never zero.
    """
    if facilities is None:
        return exposures.with_columns(
            pl.lit(None, dtype=pl.Float64).alias("root_facility_limit"),
            pl.lit(None, dtype=pl.Float64).alias("root_facility_utilisation"),
        )
    with_root = with_facility_currency_factor(
        exposures.join(
            _root_facility_terms(facilities),
            left_on="root_facility_reference",
            right_on="_root_fac_ref",
            how="left",
            maintain_order="left",
        ),
        fx,
        amount_currency="currency",
        facility_currency="_root_currency",
        factor="_root_fx_factor",
    )
    drawing = (
        pl.when(pl.col("exposure_type").is_in(["loan", "contingent"]))
        .then(
            pl.max_horizontal(pl.col("drawn_amount"), pl.lit(0.0))
            + pl.max_horizontal(pl.col("nominal_amount"), pl.lit(0.0))
        )
        .otherwise(pl.lit(0.0))
    )
    return with_root.with_columns(
        pl.when(drawing.eq(0.0))
        .then(pl.lit(0.0))
        .otherwise(drawing * pl.col("_root_fx_factor"))
        .alias("root_facility_utilisation")
    ).drop("_root_currency", "_root_fx_factor")


def _root_facility_terms(facilities: pl.LazyFrame) -> pl.LazyFrame:
    """One ``(_root_fac_ref, root_facility_limit, _root_currency)`` row per facility.

    Where the facilities table repeats a reference and the copies disagree, the
    limit is the one that caps LEAST: null (no cap) if any copy's limit is null
    or the copies disagree on currency, else the largest limit. Identical copies
    give their common limit.
    """
    limit = pl.col("limit")
    return (
        facilities.group_by("facility_reference")
        .agg(
            pl.when((limit.null_count() > 0) | (pl.col("currency").n_unique() > 1))
            .then(pl.lit(None, dtype=pl.Float64))
            .otherwise(limit.max())
            .alias("root_facility_limit"),
            pl.col("currency").first().alias("_root_currency"),
        )
        .rename({"facility_reference": "_root_fac_ref"})
    )


def _join_property_collateral_multi_level(
    exposures: pl.LazyFrame,
    all_property_collateral: pl.LazyFrame,
    *,
    is_non_qualifying_re: pl.Expr,
) -> pl.LazyFrame:
    """
    Join property collateral at direct/facility/counterparty levels.

    Thin parameterisation of the allocation kernel
    (:func:`rwa_calc.engine.kernels.allocation.allocate_multi_level`),
    preserving the property-coverage copy's drift axes:

    - Basis is drawn-only ``total_exposure_amount`` (CRR Art. 147 "total
      amount owed"), deliberately NOT an EAD basis.
    - Facility / counterparty levels use the IMMEDIATE parent key only — no
      ancestor cascade — with ``.over()`` window weights (guarded by
      ``partition_by_nullable`` inside the kernel against null-partition
      collapse; both keys are nullable in this frame).
    - Null / unknown ``beneficiary_type`` falls back to direct
      (``unknown="direct"``). The kernel classifier routes ``contingent``
      through its explicit direct branch where the legacy hand-rolled chain
      routed it through the ``otherwise`` — same label for every input.

    Args:
        exposures: Exposures with total_exposure_amount column
        all_property_collateral: All property collateral (residential + commercial);
            residential rows are filtered inline via ``filter(is_residential)``
            within the conditional ``group_by`` aggregate.
        is_non_qualifying_re: Per-collateral-row predicate flagging RE that
            lacks an effective affirmative Art. 124A assessment under Basel 3.1; aggregated to a
            per-beneficiary ``re_collateral_non_qualifying`` flag for the
            PRA PS1/26 Art. 124(4) all-or-nothing gate.

    Returns:
        Exposures with residential_collateral_value, property_collateral_value,
        has_facility_property_collateral, re_collateral_non_qualifying, the
        collateral ADC flags re_collateral_is_adc / re_collateral_is_presold
        (PS1/26 Art. 124K) and re_collateral_is_primary_residence (PS1/26
        Art. 124E(1)(a), see :func:`_single_primary_residence_expr`) added
    """
    is_residential = pl.col("property_type").str.to_lowercase() == "residential"
    level_of = beneficiary_level_expr(unknown="direct")
    levels = (
        LevelSpec("direct", "exposure_reference", pro_rata=False),
        LevelSpec("facility", "parent_facility_reference", weights="window"),
        LevelSpec("counterparty", "counterparty_reference", weights="window"),
    )
    primary_residence_flags = _primary_residence_flag_values(
        is_residential, [lv.name for lv in levels]
    )

    allocated = allocate_multi_level(
        exposures,
        all_property_collateral.with_columns(level_of.alias(_RE_LINK_LEVEL)),
        values={
            "residential_collateral_value": pl.col("market_value").filter(is_residential).sum(),
            "property_collateral_value": pl.col("market_value").sum(),
        },
        basis=pl.col("total_exposure_amount"),
        level_of=level_of,
        levels=levels,
        any_positive={"has_facility_property_collateral": "property_collateral_value"},
        # Review RE-01 / RE-02: the collateral-level ADC flags, any-True per
        # beneficiary and OR-ed across levels (``is_adc`` / ``is_presold`` are
        # loader-defaulted False, so ``any`` needs no fill). A property typed
        # "adc" states the same fact as the flag (P1.536), so either one counts.
        flag_values={
            "re_collateral_non_qualifying": is_non_qualifying_re.any(),
            "re_collateral_is_adc": (
                pl.col("is_adc")
                | pl.col("property_type").str.to_lowercase().eq_missing(PropertyType.ADC.value)
            ).any(),
            "re_collateral_is_presold": pl.col("is_presold").any(),
            "_re_collateral_non_residential": (~is_residential.fill_null(False)).any(),
            **primary_residence_flags,
        },
    )
    # Art. 124K(2)'s 100% is for ADC financing residential development only, so
    # the pre-sale flag holds only when every linked property is residential. A
    # mixed residential / commercial security takes the 124K(1) 150% whatever
    # the input row order (``property_type`` itself is keep-first by row order).
    return allocated.with_columns(
        (pl.col("re_collateral_is_presold") & ~pl.col("_re_collateral_non_residential")).alias(
            "re_collateral_is_presold"
        ),
        _single_primary_residence_expr(),
    ).drop("_re_collateral_non_residential", *primary_residence_flags)


def _primary_residence_flag_values(
    is_residential: pl.Expr, level_names: list[str]
) -> dict[str, pl.Expr]:
    """Per-beneficiary scratch flags for the Art. 124E(1)(a) single-property test.

    Evaluated by the allocation kernel per (level, beneficiary) and OR-ed across
    levels: whether any linked property is NOT an attested residential primary
    residence, whether one beneficiary carries two or more properties, and, per
    allocation level in ``level_names``, whether a property is linked at that
    level.

    A row attests limb (a) only when ``is_primary_residence`` is True AND its
    ``property_type`` is residential (``is_residential``): Art. 124E(1)(a) is a
    limb of the RESIDENTIAL materiality test, while a commercial property is
    decided by Art. 124E(6) (materially dependent unless "predominantly used by
    the borrower for its own business purpose" — a home is not). Null in either
    column is not an attestation. This is the same residential gate the sibling
    ``re_collateral_is_presold`` applies for Art. 124K(2).
    """
    attested = pl.col("is_primary_residence").eq_missing(True) & is_residential.eq_missing(True)
    flags: dict[str, pl.Expr] = {
        "_re_pr_unattested": (~attested).any(),
        "_re_pr_several": pl.len() > 1,
    }
    flags |= {
        f"{_RE_PR_AT_PREFIX}{name}": (pl.col(_RE_LINK_LEVEL) == name).any() for name in level_names
    }
    return flags


@cites("PS1/26, paragraph 124E")
def _single_primary_residence_expr() -> pl.Expr:
    """``re_collateral_is_primary_residence``: the PS1/26 Art. 124E(1)(a) security test.

    Art. 124E(1)(a): an exposure "to one or more natural persons ... secured by a
    single property that is the obligor's primary residence" is not materially
    dependent on the property's cash flows; Art. 124E(4): "each separate housing
    unit shall count as an individual property". True only where the exposure's
    real-estate security is exactly ONE linked collateral row — one level, one row
    there — and that row is a residential property whose ``is_primary_residence``
    is True (the collateral flag attests the single housing unit; a commercial row
    is Art. 124E(6)'s to decide, never limb (a)'s). A home pledged beside a buy-to-let, two
    flagged properties, or a property at the loan level plus one at the
    counterparty level is not "a single property". Never null. The natural-person
    half of the limb is the classifier's to test.
    """
    levels_linked = pl.sum_horizontal(pl.col(f"^{_RE_PR_AT_PREFIX}.*$").cast(pl.Int8))
    return (~pl.col("_re_pr_unattested") & ~pl.col("_re_pr_several") & (levels_linked == 1)).alias(
        "re_collateral_is_primary_residence"
    )


def _residential_security_items(
    collateral: pl.LazyFrame | None,
    collateral_links: pl.LazyFrame | None,
) -> pl.LazyFrame | None:
    """The (beneficiary_type, beneficiary_reference) pairs residential RE may secure.

    One item per collateral row that is, or may be, residential property (see
    :func:`enrich_with_residential_security`) at its own beneficiary, plus one
    per ``collateral_links`` row naming such an item at the link's beneficiary.
    Returns ``None`` when the collateral table cannot be read, so the caller
    writes a definite False.
    """
    required = {"beneficiary_reference", "beneficiary_type", "collateral_type", "property_type"}
    if not has_required_columns(collateral, required):
        return None

    kind = pl.col("property_type").str.to_lowercase()
    coll_type = pl.col("collateral_type").str.to_lowercase()
    # A null term (no collateral_type) drops out of the filter, so no null fill.
    may_be_residential = (
        kind.eq_missing(PropertyType.RESIDENTIAL.value)
        | coll_type.is_in(RESIDENTIAL_REAL_ESTATE_COLLATERAL_TYPES)
        | (
            coll_type.is_in(REAL_ESTATE_COLLATERAL_TYPES)
            & kind.eq_missing(PropertyType.COMMERCIAL.value).not_()
        )
    )
    residential = collateral.filter(may_be_residential)
    pair = (
        pl.col("beneficiary_type").cast(pl.String),
        pl.col("beneficiary_reference").cast(pl.String),
    )
    items = residential.select(*pair)

    link_columns = {"collateral_reference", "beneficiary_type", "beneficiary_reference"}
    if has_required_columns(collateral_links, link_columns) and has_required_columns(
        collateral, {"collateral_reference"}
    ):
        linked = collateral_links.join(
            residential.select(pl.col("collateral_reference").cast(pl.String)).unique(),
            left_on=pl.col("collateral_reference").cast(pl.String),
            right_on="collateral_reference",
            how="semi",
        ).select(*pair)
        items = pl.concat([items, linked], how="vertical")

    return items.with_columns(pl.lit(True).alias("_rs_present"))


def _add_ltv_defaults_for_missing_collateral(exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Append null/default LTV columns the caller has not already populated.

    Loan / contingent fixtures may carry exposure-level ``ltv`` /
    ``property_type`` / ``has_income_cover`` / ``is_qualifying_re`` /
    ``prior_charge_ltv`` values (e.g. CRE Art. 126(2)(d) scenarios where the
    LTV and income-cover flags live on the loan rather than a collateral row);
    overwriting them here would silently break the SA real-estate branch
    downstream. An absent ``has_income_cover`` is a typed null ("not
    assessed", P1.262), never False.
    """
    existing = set(exposures.collect_schema().names())
    # (output column, default expression)
    default_specs: tuple[tuple[str, pl.Expr], ...] = (
        ("ltv", pl.lit(None).cast(pl.Float64).alias("ltv")),
        ("property_type", pl.lit(None).cast(pl.Utf8).alias("property_type")),
        ("has_income_cover", pl.lit(None, dtype=pl.Boolean).alias("has_income_cover")),
        ("is_qualifying_re", pl.lit(None).cast(pl.Boolean).alias("is_qualifying_re")),
        ("prior_charge_ltv", pl.lit(None).cast(pl.Float64).alias("prior_charge_ltv")),
    )
    defaults = [expr for col, expr in default_specs if col not in existing]
    return exposures.with_columns(defaults) if defaults else exposures


def _lowercase_property_type() -> pl.Expr:
    """``property_type`` lowercased (P1.362).

    The input contract validates ``property_type`` case-insensitively
    (``contracts/validation.py`` lowercases before its DQ006 membership test), so
    ``"Commercial"`` is a valid input, while the readers downstream — the SA
    real-estate routing (``sa/re_class.is_commercial_re_class``, the Basel 3.1
    ``b31_real_estate_route``), the CRR Art. 164(4) LGD-floor bucket and the
    COREP / Pillar 3 property-kind rows — compare it to the lowercase value.
    This applies exactly the contract's normalisation and nothing more: it does
    not strip whitespace or map a misspelling onto a ``PropertyType`` member.
    Before this, a retail-mortgage row secured on commercial property spelt
    ``"Commercial"`` missed the commercial limb and was priced on the residential
    ladder through its class string (CRR Art. 125 instead of Art. 126; PS1/26
    Art. 124F instead of Art. 124H), with no error raised. Null stays null.
    """
    return pl.col("property_type").str.to_lowercase().alias("property_type")


def _prepare_short_term_lookup(
    ratings: pl.LazyFrame | None,
    errors: list[CalculationError] | None,
) -> pl.LazyFrame | None:
    """Filter, sort and materialise the short-term rating lookup.

    Returns ``None`` if no short-term rows are available (i.e. ``ratings`` is
    ``None`` or the filtered set is empty). The caller treats ``None`` as "no
    override applies — set ``has_short_term_ecai=False``".

    When ``errors`` is given, the Art. 138 unsolicited-rating count for DQ015
    (:func:`_record_unsolicited_ratings`) rides in the same ``pl.collect_all``
    as the lookup — one pass over the ratings table serves both, and the
    warning is appended before any short-term join is built, exactly where the
    count's own collect used to sit.
    """
    if ratings is None:
        return None

    # Filter to candidate short-term rows. Drop rows missing the required
    # scope tuple — loader-side DQ flags those as DQ-RT-ST1 / DQ-RT-ST2
    # errors; here we silently ignore them so the pipeline keeps running.
    # ``is_short_term`` is loader-defaulted to False (Boolean schema default),
    # so no null fill is needed.
    scoped = ratings.filter(
        pl.col("is_short_term")
        & pl.col("scope_type").is_not_null()
        & pl.col("scope_id").is_not_null()
    )
    st_ratings = applicable_external_assessments(
        scoped, ["counterparty_reference", "scope_type", "scope_id"]
    ).select(
        pl.col("counterparty_reference").alias("_st_cp"),
        pl.col("scope_type").alias("_st_scope_type"),
        pl.col("scope_id").alias("_st_scope_id"),
        pl.col("cqs").alias("_st_cqs"),
    )

    # Materialise the small short-term lookup eagerly so the three scope-
    # specific joins below can re-use it without re-evaluating the sort. No
    # presence guard on ``is_solicited``: it is declared on RATINGS_SCHEMA with
    # a ``True`` default, so the loader supplies it on every production frame,
    # and the filter would raise loudly rather than silently skip if that ever
    # stopped being true (arch_check ``engine_presence_guard_sites``).
    plans = [st_ratings]
    if errors is not None:
        # Standalone callers can supply a thin rating view without an agency.
        # An optional selector resolves from the same plan as the warning count.
        agency = pl.coalesce(
            pl.selectors.by_name("rating_agency", require_all=False), pl.lit(None, pl.String)
        )
        plans.append(
            ratings.filter(
                (pl.col("rating_type") == "external") & pl.col("is_solicited").eq_missing(False)
            ).select(pl.len(), agency.drop_nulls().unique().sort().str.join(", ").alias("agencies"))
        )
    frames = pl.collect_all(plans)
    if errors is not None:
        _record_unsolicited_ratings(frames[1], errors)
    st_ratings_df = frames[0]
    if st_ratings_df.height == 0:
        return None
    return st_ratings_df.lazy()


def _build_short_term_match_branches(exp_schema: set[str]) -> list[tuple[str, pl.Expr]]:
    """Build ``(scope_type, key_expression)`` pairs for each available scope.

    An exposure can satisfy multiple scope_types simultaneously (e.g. a loan
    exposure also inherits its parent facility's short-term rating); the
    caller left-joins each branch and coalesces in priority order so the most
    specific scope wins (loan > contingent > facility).
    """
    match_branches: list[tuple[str, pl.Expr]] = []
    # facility scope: any exposure whose parent or root facility id matches
    has_parent = "parent_facility_reference" in exp_schema
    has_root = "root_facility_reference" in exp_schema
    if has_parent or has_root:
        facility_key_expr = pl.coalesce(
            [
                pl.col("parent_facility_reference")
                if has_parent
                else pl.lit(None, dtype=pl.String),
                pl.col("root_facility_reference") if has_root else pl.lit(None, dtype=pl.String),
            ]
        )
        match_branches.append(("facility", facility_key_expr))
    # loan / contingent scope: match by exposure_reference + exposure_type
    if "exposure_type" in exp_schema and "exposure_reference" in exp_schema:
        match_branches.append(
            (
                "loan",
                pl.when(pl.col("exposure_type") == "loan")
                .then(pl.col("exposure_reference"))
                .otherwise(pl.lit(None, dtype=pl.String)),
            )
        )
        match_branches.append(
            (
                "contingent",
                pl.when(pl.col("exposure_type") == "contingent")
                .then(pl.col("exposure_reference"))
                .otherwise(pl.lit(None, dtype=pl.String)),
            )
        )
    return match_branches


@cites("CRR Art. 131")
def _apply_obligor_short_term_spillover(exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Spill a less-favourable short-term ECAI assessment across the obligor.

    CRR Art. 131(2) / PRA PS1/26 Art. 120(3)(c): when an obligor carries a
    short-term issue-specific ECAI assessment (Table 4A / Table 7) that maps to
    a LESS favourable (higher) risk weight than that obligor's general
    preferential short-term treatment (Table 4), the general preferential
    treatment is disapplied and ALL of that obligor's unrated SHORT-TERM claims
    take the short-term assessment's cqs — not just the directly-rated
    exposure. The spillover is bounded to the short-term maturity window;
    long-term claims on the same obligor are unaffected.

    Reads two scratch columns produced by ``apply_short_term_rating_override``:
    ``_st_assessment_cqs`` (the matched short-term cqs, non-null only on the
    directly-rated exposure) and ``_general_cqs`` (the obligor's pre-override
    counterparty cqs).

    The "less favourable" test is a CQS-band comparison mirroring the Table 4
    vs Table 4A / Table 7 structure, so no risk-weight scalars are duplicated in
    the hierarchy stage. Table 4 (general preferential) assigns 20% to CQS 1-3,
    50% to CQS 4-5 and 150% to CQS 6; Table 4A / Table 7 (short-term assessment)
    assign 20%/50%/100%/150% to CQS 1/2/3/4+. Hence the assessment is worse iff:

    - general cqs 1-3 (Table 4 20%):  assessment cqs >= 2
    - general cqs 4-5 (Table 4 50%):  assessment cqs >= 3
    - general cqs 6   (Table 4 150%): never

    Both short-term tables are identical across CRR and Basel 3.1 over this cqs
    range, so the gate is regime-independent.
    """
    schema = set(exposures.collect_schema().names())
    required = {
        "counterparty_reference",
        "has_short_term_ecai",
        "_st_assessment_cqs",
        "_general_cqs",
        "value_date",
        "maturity_date",
        "cqs",
    }
    if not required <= schema:
        return exposures

    # Short-term maturity window: original maturity <= 3m (<= 6m for self-
    # liquidating trade-finance LCs). Derived from (maturity - value) dates,
    # mirroring the SA-stage derivation of ``original_maturity_years``. Missing
    # dates fall back to "not short-term" (conservative — no contamination of
    # long-term or unknown-maturity claims).
    original_mty = (
        pl.col("maturity_date").cast(pl.Int32) - pl.col("value_date").cast(pl.Int32)
    ).cast(pl.Float64) / 365.0
    is_trade_lc = (
        pl.col("is_short_term_trade_lc").fill_null(False)
        if "is_short_term_trade_lc" in schema
        else pl.lit(False)  # noqa: FBT003
    )
    in_st_window = ((original_mty <= 0.25) | (is_trade_lc & (original_mty <= 0.5))).fill_null(False)

    # Obligor-level aggregates (guarded against null-key partition collapse).
    # ``obligor_st_cqs``: worst (highest) short-term-assessment cqs among the
    # obligor's short-term-window exposures. ``obligor_general_cqs``: the
    # obligor's general preferential cqs.
    st_assessment_cqs = pl.when(pl.col("has_short_term_ecai") & in_st_window).then(
        pl.col("_st_assessment_cqs")
    )
    obligor_st_cqs = partition_by_nullable(
        st_assessment_cqs.max().over("counterparty_reference"),
        "counterparty_reference",
        pl.lit(None, dtype=pl.Int8),
    )
    obligor_general_cqs = partition_by_nullable(
        pl.col("_general_cqs").min().over("counterparty_reference"),
        "counterparty_reference",
        pl.col("_general_cqs"),
    )

    # Art. 120(3)(c) "less favourable" test — see docstring for the band map.
    less_favourable = ((obligor_general_cqs <= 3) & (obligor_st_cqs >= 2)) | (
        (obligor_general_cqs >= 4) & (obligor_general_cqs <= 5) & (obligor_st_cqs >= 3)
    )
    fires = obligor_st_cqs.is_not_null() & less_favourable.fill_null(False)

    # Spill onto the obligor's unrated short-term claims only. Directly-rated
    # exposures already carry has_short_term_ecai=True and their own cqs, so are
    # excluded via ``~has_short_term_ecai``.
    spill = fires & in_st_window & ~pl.col("has_short_term_ecai")
    return exposures.with_columns(
        [
            (pl.col("has_short_term_ecai") | spill).alias("has_short_term_ecai"),
            pl.when(spill).then(obligor_st_cqs).otherwise(pl.col("cqs")).cast(pl.Int8).alias("cqs"),
        ]
    )


@cites("CRR Art. 140")
@cites("PS1/26, paragraph 140")
def _apply_obligor_st_contamination_flags(exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Flag obligor-level short-term rating contamination (Art. 140(2)).

    CRR Art. 140(2) / PRA PS1/26 Art. 140(2) (CRE21.17-18): a short-term ECAI
    assessment on ANY of an obligor's facilities contaminates that obligor's
    unrated UNSECURED exposures:

    - (a) an assessment attracting 150% (Table 7 CQS 4+) broadcasts 150% to ALL
      the obligor's unrated unsecured claims — short- OR long-term;
    - (b) an assessment attracting 50% (Table 7 CQS 2) floors the obligor's
      unrated SHORT-TERM unsecured claims at 100%.

    Emits two obligor-broadcast Boolean flags plus one per-exposure flag, all
    read by the SA risk-weight override (engine/sa/risk_weights.py). Reads the
    pristine ``_st_assessment_cqs`` scratch (non-null only on the directly-rated
    exposure) BEFORE it is dropped — a spilled row carries a null assessment cqs
    and so never contributes. This is a DISTINCT mechanism from the
    Art. 120(3)(c) short-term spillover above, which modifies
    ``has_short_term_ecai`` / ``cqs``; this helper touches neither. Regime-
    independent (Table 7 is identical across CRR and Basel 3.1), mirroring
    ``_apply_obligor_short_term_spillover``. Called immediately after that
    spillover in ``apply_short_term_rating_override``, where the three inputs
    (``counterparty_reference`` / ``has_short_term_ecai`` / ``_st_assessment_cqs``)
    are already materialised, so no presence guard is needed.

    ``has_own_short_term_ecai`` (per-exposure, non-broadcast) records whether
    THIS leg carries its OWN issue-specific short-term assessment. It is the
    discriminator the SA Art. 140(2) override needs to tell a directly-rated
    trigger (contamination SOURCE — keeps its own weight) from a leg that only
    INHERITED a short-term cqs via the Art. 120(3)(c) spillover. The spillover
    overwrites ``has_short_term_ecai`` / ``cqs`` on a spilled leg, so without
    this pristine flag the floor / 150% broadcast would evade the spilled leg
    (P1.225 co-fire defect).
    """
    # The directly-rated ST facility's assessment cqs drives the obligor flags;
    # ``_st_assessment_cqs`` is non-null only there (a spilled row's is null and
    # drops out of the ``.max()``). Table 7: CQS 4+ -> 150%, CQS 2 -> 50%.
    st_150 = pl.col("has_short_term_ecai") & (pl.col("_st_assessment_cqs") >= 4)
    st_50 = pl.col("has_short_term_ecai") & (pl.col("_st_assessment_cqs") == 2)
    return exposures.with_columns(
        [
            partition_by_nullable(
                st_150.max().over("counterparty_reference"),
                "counterparty_reference",
                pl.lit(False),  # noqa: FBT003
            ).alias("obligor_st_150_contamination"),
            partition_by_nullable(
                st_50.max().over("counterparty_reference"),
                "counterparty_reference",
                pl.lit(False),  # noqa: FBT003
            ).alias("obligor_st_50_floor"),
            pl.col("_st_assessment_cqs").is_not_null().alias("has_own_short_term_ecai"),
        ]
    )


def _build_qrre_coalesce_expr(
    alias: str,
    exp_col: str,
    exp_schema: set[str],
    fill_false: bool,
) -> pl.Expr:
    """Build the coalesce / fallback expression for one QRRE column.

    When ``exp_col`` already exists on the exposures frame, coalesce its value
    with the joined ``alias`` scratch column; otherwise project the scratch
    column directly. ``fill_false=True`` applies ``fill_null(False)`` so the
    output column is non-null boolean.
    """
    expr = pl.coalesce(pl.col(exp_col), pl.col(alias)) if exp_col in exp_schema else pl.col(alias)
    if fill_false:
        expr = expr.fill_null(False)
    return expr.alias(exp_col)


def _apply_qrre_defaults(exposures: pl.LazyFrame, qrre_schema: set[str]) -> pl.LazyFrame:
    """Ensure ``is_revolving``, ``is_qrre_transactor`` and ``facility_limit`` exist."""
    default_specs: tuple[tuple[str, pl.Expr], ...] = (
        ("is_revolving", pl.lit(False).alias("is_revolving")),
        ("is_qrre_transactor", pl.lit(False).alias("is_qrre_transactor")),
        ("is_secured", pl.lit(False).alias("is_secured")),
        ("facility_limit", pl.lit(None).cast(pl.Float64).alias("facility_limit")),
    )
    default_cols = [expr for col, expr in default_specs if col not in qrre_schema]
    if default_cols:
        exposures = exposures.with_columns(default_cols)
    return exposures
