"""
Credit Risk Mitigation (CRM) processor for RWA calculator.

Pipeline position:
    Classifier -> CRMProcessor -> SA/IRB/Slotting Calculators

Key responsibilities:
- Deduct IFRS 9 provisions from EAD
- Apply CCFs to off-balance sheet items
- Apply collateral haircuts and allocation across exposures
- Substitute guarantor risk weight / LGD for the protected portion of
  guaranteed exposures
- Surface cross-approach CCF treatment for COREP C07 reporting

References:
- CRR Art. 110: Treatment of credit risk adjustments (provision deduction)
- CRR Art. 111: Exposure value and CCF for OBS items
- CRR Art. 194: General principles governing the eligibility of CRM
- CRR Art. 213-217: Eligible unfunded credit protection (guarantor types)
- CRR Art. 223-224: Volatility-adjusted collateral values (FCCM haircuts)
- CRR Art. 230: Allocation of collateral across exposures
- COREP C07: Cross-approach CCF reporting

Classes:
    CRMProcessor: Main processor implementing CRMProcessorProtocol

Usage:
    from rwa_calc.engine.crm.processor import CRMProcessor

    processor = CRMProcessor()
    adjusted = processor.get_crm_unified_bundle(classified_data, config)
"""

from __future__ import annotations

import logging
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.bundles import (
    ClassifiedExposuresBundle,
    CRMAdjustedBundle,
)
from rwa_calc.contracts.edges import (
    CRM_EXIT_CCR_EDGE,
    CRM_EXIT_EDGE,
    seal,
    sealed_edge_of,
)
from rwa_calc.contracts.errors import (
    ERROR_AIRB_MODEL_COLLATERAL_MISDIRECTED,
    ERROR_INELIGIBLE_COLLATERAL,
    ERROR_INVALID_GUARANTEE,
    ERROR_OWN_ISSUE_COLLATERAL,
    crm_warning,
)
from rwa_calc.domain.enums import CRMCollateralMethod
from rwa_calc.engine.ccf import CCFCalculator
from rwa_calc.engine.crm import collateral as collateral_mod
from rwa_calc.engine.crm import guarantees as guarantees_mod
from rwa_calc.engine.crm import provisions as provisions_mod
from rwa_calc.engine.crm.collateral_type_check import record_unrecognised_collateral_type
from rwa_calc.engine.crm.expressions import CRM_POOL_BASIS, with_crm_pool_basis
from rwa_calc.engine.crm.guarantor_eligibility import record_ineligible_guarantors
from rwa_calc.engine.crm.haircuts import HaircutCalculator
from rwa_calc.engine.crm.life_insurance import compute_life_insurance_columns
from rwa_calc.engine.crm.link_allocation import RANK_METRIC_COLUMN, CollateralLinkAllocator
from rwa_calc.engine.crm.look_through import apply_funded_only_look_through
from rwa_calc.engine.crm.min_collateralisation import record_below_min_collateralisation
from rwa_calc.engine.crm.netting import generate_netting_collateral
from rwa_calc.engine.crm.ofcp_routing import route_other_funded_protection
from rwa_calc.engine.crm.sa_equivalent import add_sa_equivalent_basis, finalise_sa_equivalent
from rwa_calc.engine.crm.simple_method import compute_fcsm_columns, undo_sa_ead_reduction
from rwa_calc.engine.crm.third_party_deposit import (
    compute_third_party_deposit_columns,
    drop_third_party_deposit_links,
    split_third_party_deposits,
)
from rwa_calc.engine.kernels.allocation import (
    ancestor_membership_expr,
    direct_level_lookup,
    grouped_level_lookup,
    join_items_to_level_lookups,
    switch_by_beneficiary_level,
)
from rwa_calc.engine.materialise import materialise_edge, materialise_frame
from rwa_calc.engine.utils import has_required_columns
from rwa_calc.observability.audit_cache import sink_audit
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from collections.abc import Collection

    from rwa_calc.contracts.bundles import CounterpartyLookup
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)

# Regulatory citation string (not a regulatory scalar — citation only).
_CRR_ART_213_217 = "CRR Art. 213-217"


def _optional_bool_col(
    col_name: str,
    alias: str,
    available: bool,
    *,
    aggregate: str | None = None,
) -> pl.Expr:
    """
    Build a Boolean column expression that falls back to literal False if absent.

    When ``aggregate`` is ``"max"`` (used in group_by aggregations to flag a group
    if any row carries the bit), apply the aggregation; otherwise return the
    raw fill_null(False) expression.
    """
    if not available:
        return pl.lit(False).alias(alias)
    base = pl.col(col_name).fill_null(False)
    if aggregate == "max":
        base = base.max()
    return base.alias(alias)


def _build_direct_lookup(
    exposures: pl.LazyFrame,
    exposure_ccy_col: str,
    *,
    has_floor_col: bool,
    has_sft_col: bool,
) -> pl.LazyFrame:
    """Build the direct (per-exposure) lookup frame via the allocation kernel."""
    return direct_level_lookup(
        exposures,
        key="exposure_reference",
        out_key="_ben_ref_direct",
        values=[
            pl.col("ead_for_crm").alias("_ead_direct"),
            pl.col(exposure_ccy_col).alias("_currency_direct"),
            pl.col("maturity_date").alias("_maturity_direct"),
            _optional_bool_col("has_one_day_maturity_floor", "_floor_direct", has_floor_col),
            _optional_bool_col("is_sft", "_sft_direct", has_sft_col),
        ],
    )


def _build_facility_lookup(
    exposures: pl.LazyFrame,
    exposure_ccy_col: str,
    pool_expr: pl.Expr,
    schema_names: list[str],
    *,
    has_parent_col: bool,
    has_floor_col: bool,
    has_sft_col: bool,
) -> pl.LazyFrame:
    """Build the facility-aggregated lookup frame, keyed by each ancestor facility.

    For nested facility hierarchies (collateral pledged at a grandparent
    facility) the EAD / currency / maturity aggregates for a facility ``F`` cover
    ALL descendant exposures of ``F`` — not only exposures whose immediate
    ``parent_facility_reference`` is ``F``. Subtree membership comes from the
    ``ancestor_facilities`` list column (parent + all ancestors up to root, incl.
    self) built by the HierarchyResolver; when absent it falls back to the
    1-element ``[parent_facility_reference]`` list, identical to the legacy
    single-level behaviour. This makes a ``pledge_percentage`` pledged at any
    ancestor facility resolve against the full subtree EAD.

    ``schema_names`` is ``exposures``' column names, resolved once by
    :func:`_build_exposure_lookups` off the same frame object this reads.
    """
    if not has_parent_col:
        return pl.LazyFrame(
            schema={
                "_ben_ref_facility": pl.String,
                "_ead_facility": pl.Float64,
                "_ead_facility_airb": pl.Float64,
                "_ead_facility_non_airb": pl.Float64,
                "_currency_facility": pl.String,
                "_maturity_facility": pl.Date,
                "_floor_facility": pl.Boolean,
                "_sft_facility": pl.Boolean,
            }
        )
    facility_agg = [
        pl.col("ead_for_crm").sum().alias("_ead_facility"),
        pl.col("ead_for_crm").filter(pool_expr).sum().alias("_ead_facility_airb"),
        pl.col("ead_for_crm").filter(~pool_expr).sum().alias("_ead_facility_non_airb"),
        pl.col(exposure_ccy_col).first().alias("_currency_facility"),
        pl.col("maturity_date").first().alias("_maturity_facility"),
        # Conservative: if ANY descendant exposure has the flag, flag the facility
        _optional_bool_col(
            "has_one_day_maturity_floor", "_floor_facility", has_floor_col, aggregate="max"
        ),
        _optional_bool_col("is_sft", "_sft_facility", has_sft_col, aggregate="max"),
    ]
    return grouped_level_lookup(
        exposures,
        key="parent_facility_reference",
        out_key="_ben_ref_facility",
        values=facility_agg,
        membership=ancestor_membership_expr(schema_names),
    ).with_columns(pl.col("_ben_ref_facility").cast(pl.String))


def _build_cp_lookup(
    exposures: pl.LazyFrame,
    exposure_ccy_col: str,
    pool_expr: pl.Expr,
    *,
    has_floor_col: bool,
    has_sft_col: bool,
) -> pl.LazyFrame:
    """Build the counterparty-aggregated lookup frame."""
    cp_agg = [
        pl.col("ead_for_crm").sum().alias("_ead_cp"),
        pl.col("ead_for_crm").filter(pool_expr).sum().alias("_ead_cp_airb"),
        pl.col("ead_for_crm").filter(~pool_expr).sum().alias("_ead_cp_non_airb"),
        pl.col(exposure_ccy_col).first().alias("_currency_cp"),
        pl.col("maturity_date").first().alias("_maturity_cp"),
        # Conservative: if ANY exposure for counterparty has flag, flag whole group
        _optional_bool_col(
            "has_one_day_maturity_floor", "_floor_cp", has_floor_col, aggregate="max"
        ),
        _optional_bool_col("is_sft", "_sft_cp", has_sft_col, aggregate="max"),
    ]
    return grouped_level_lookup(
        exposures,
        key="counterparty_reference",
        out_key="_ben_ref_cp",
        values=cp_agg,
    )


def _build_exposure_lookups(
    exposures: pl.LazyFrame,
) -> tuple[pl.LazyFrame, pl.LazyFrame, pl.LazyFrame]:
    """
    Pre-compute exposure lookups for collateral processing.

    Builds three lookup LazyFrames (direct, facility, counterparty) with all
    columns needed by _join_collateral_to_lookups and the multi-level allocation
    methods. Computing these once avoids duplicate references to the upstream
    exposures plan.

    Pool-aware EAD aggregates are also computed at facility and counterparty
    level: ``_ead_facility_airb`` / ``_ead_facility_non_airb`` and the cp
    equivalents. These are used by ``_apply_collateral_unified`` to pro-rata
    collateral within the appropriate pool, preventing double-counting against
    AIRB exposures whose modelled LGD already reflects collateral effects
    (CRR Art. 181, CRE36, Basel 3.1 Art. 169A). The caller must add the
    ``_is_airb_pool`` column to ``exposures`` before invoking this function;
    when the column is absent it is treated as all-False (legacy behaviour).

    Returns:
        (direct_lookup, facility_lookup, cp_lookup) where each has a _ben_ref_*
        key column plus _ead_*, _currency_*, and _maturity_* value columns.
        Facility and counterparty lookups additionally carry pool-aware EAD
        aggregates.
    """
    exp_schema = exposures.collect_schema()
    schema_names = exp_schema.names()

    # Determine whether optional columns are available
    has_floor_col = "has_one_day_maturity_floor" in schema_names
    has_sft_col = "is_sft" in schema_names
    has_pool_col = "_is_airb_pool" in schema_names
    has_parent_col = "parent_facility_reference" in schema_names
    pool_expr = pl.col("_is_airb_pool").fill_null(False) if has_pool_col else pl.lit(False)

    # Graceful fallback for direct unit-test callers that hand-build the
    # exposures frame without going through _initialize_ead.  Production
    # always supplies ead_for_crm; test fixtures with pure on-BS rows can
    # fall back to ead_gross with no semantic change.
    if "ead_for_crm" not in schema_names:  # arch-exempt: test-fallback default
        exposures = exposures.with_columns(pl.col("ead_gross").alias("ead_for_crm"))

    # Use pre-FX-conversion currency for downstream Art. 224 H_fx mismatch check.
    # After FX conversion the `currency` column holds the reporting currency, so a
    # raw `currency` join would silently zero the collateral FX haircut (P1.135).
    exposure_ccy_col = "original_currency" if "original_currency" in schema_names else "currency"

    # Direct: one row per exposure.  CRR Art. 223(4) / PS1/26 Art. 223(4):
    # off-BS items must be valued at 100% of nominal for CRM purposes, so
    # all pro-rata bases use ead_for_crm rather than the post-CCF ead_gross.
    direct_lookup = _build_direct_lookup(
        exposures, exposure_ccy_col, has_floor_col=has_floor_col, has_sft_col=has_sft_col
    )
    facility_lookup = _build_facility_lookup(
        exposures,
        exposure_ccy_col,
        pool_expr,
        schema_names,
        has_parent_col=has_parent_col,
        has_floor_col=has_floor_col,
        has_sft_col=has_sft_col,
    )
    cp_lookup = _build_cp_lookup(
        exposures,
        exposure_ccy_col,
        pool_expr,
        has_floor_col=has_floor_col,
        has_sft_col=has_sft_col,
    )

    return direct_lookup, facility_lookup, cp_lookup


def _join_collateral_to_lookups(
    collateral: pl.LazyFrame,
    direct_lookup: pl.LazyFrame,
    facility_lookup: pl.LazyFrame,
    cp_lookup: pl.LazyFrame,
) -> pl.LazyFrame:
    """
    Join all lookup columns (EAD, currency, maturity) onto collateral in one pass.

    Replaces the separate _resolve_pledge_percentages and join_exposure_currency
    join passes — each used 3 left joins, so 6 total. Now we do 3 joins total,
    halving the plan size from lookup subtree duplication.

    When beneficiary_type is absent, falls back to a single direct join.
    """
    coll_schema = collateral.collect_schema()

    if "beneficiary_type" not in coll_schema.names():  # arch-exempt: early-exit guard
        # Direct-only join — single pass with all columns
        return collateral.join(
            direct_lookup.select(
                pl.col("_ben_ref_direct"),
                pl.col("_ead_direct").alias("_beneficiary_ead"),
                pl.col("_currency_direct").alias("exposure_currency"),
                pl.col("_maturity_direct").alias("exposure_maturity"),
                pl.col("_floor_direct").alias("exposure_has_one_day_maturity_floor"),
                pl.col("_sft_direct").alias("exposure_is_sft"),
            ),
            left_on="beneficiary_reference",
            right_on="_ben_ref_direct",
            how="left",
        )

    # 3 left joins — each adds level-specific EAD, currency, maturity columns
    collateral = join_items_to_level_lookups(
        collateral,
        [
            (direct_lookup, "_ben_ref_direct"),
            (facility_lookup, "_ben_ref_facility"),
            (cp_lookup, "_ben_ref_cp"),
        ],
    )

    # Select correct EAD, currency, maturity based on beneficiary_type.
    # Null / unknown beneficiary types fall through to each column's neutral
    # default (collateral-copy behaviour, see switch_by_beneficiary_level).
    collateral = collateral.with_columns(
        [
            switch_by_beneficiary_level(
                pl.col("_ead_direct"),
                pl.col("_ead_facility"),
                pl.col("_ead_cp"),
                pl.lit(0.0),
            ).alias("_beneficiary_ead"),
            switch_by_beneficiary_level(
                pl.col("_currency_direct"),
                pl.col("_currency_facility"),
                pl.col("_currency_cp"),
                pl.lit(None).cast(pl.String),
            ).alias("exposure_currency"),
            switch_by_beneficiary_level(
                pl.col("_maturity_direct"),
                pl.col("_maturity_facility"),
                pl.col("_maturity_cp"),
                pl.lit(None).cast(pl.Date),
            ).alias("exposure_maturity"),
            # Art. 162(3) 1-day maturity floor flag — for Art. 237(2) ineligibility
            switch_by_beneficiary_level(
                pl.col("_floor_direct"),
                pl.col("_floor_facility"),
                pl.col("_floor_cp"),
                pl.lit(False),
            ).alias("exposure_has_one_day_maturity_floor"),
            # Art. 224(2)(c) SFT flag — drives 5-day FX/collateral haircut default
            # (P1.186). Resolved direct -> facility -> cp; defaults False.
            switch_by_beneficiary_level(
                pl.col("_sft_direct"),
                pl.col("_sft_facility"),
                pl.col("_sft_cp"),
                pl.lit(False),
            ).alias("exposure_is_sft"),
        ]
    ).drop(
        [
            "_ead_direct",
            "_ead_facility",
            "_ead_facility_airb",
            "_ead_facility_non_airb",
            "_ead_cp",
            "_ead_cp_airb",
            "_ead_cp_non_airb",
            "_currency_direct",
            "_currency_facility",
            "_currency_cp",
            "_maturity_direct",
            "_maturity_facility",
            "_maturity_cp",
            "_floor_direct",
            "_floor_facility",
            "_floor_cp",
            "_sft_direct",
            "_sft_facility",
            "_sft_cp",
        ]
    )

    return collateral


def _resolve_pledge_from_joined(collateral: pl.LazyFrame) -> pl.LazyFrame:
    """
    Resolve pledge_percentage to market_value using pre-joined _beneficiary_ead.

    Assumes _beneficiary_ead column already exists on collateral (from
    _join_collateral_to_lookups). market_value takes precedence when non-null
    and non-zero.
    """
    coll_schema = collateral.collect_schema()
    if "pledge_percentage" not in coll_schema.names():  # arch-exempt: early-exit guard
        return collateral.drop("_beneficiary_ead")

    needs_resolve = (
        (
            pl.col("market_value").is_null()
            | (pl.col("market_value").cast(pl.Float64, strict=False).abs() < 1e-10)
        )
        & pl.col("pledge_percentage").is_not_null()
        & (pl.col("pledge_percentage") > 0.0)
    )

    collateral = collateral.with_columns(
        pl.col("_beneficiary_ead").fill_null(0.0),
    )

    collateral = collateral.with_columns(
        pl.when(needs_resolve)
        .then(pl.col("pledge_percentage") * pl.col("_beneficiary_ead"))
        .otherwise(pl.col("market_value"))
        .alias("market_value"),
    )

    return collateral.drop("_beneficiary_ead")


def _join_netting_amounts(
    exposures: pl.LazyFrame, netting_collateral: pl.LazyFrame
) -> pl.LazyFrame:
    """
    Join per-exposure on-BS netting amounts from synthetic netting collateral.

    The netting collateral has one row per beneficiary exposure with market_value
    equal to the pro-rata netting pool allocation. Sum by beneficiary_reference
    (an exposure may match multiple pools) and join back as on_bs_netting_amount.
    """
    netting_by_exposure = netting_collateral.group_by("beneficiary_reference").agg(
        pl.col("market_value").sum().alias("on_bs_netting_amount"),
    )
    exposures = exposures.join(
        netting_by_exposure,
        left_on="exposure_reference",
        right_on="beneficiary_reference",
        how="left",
    ).with_columns(
        pl.col("on_bs_netting_amount").fill_null(0.0),
    )
    return exposures


def _build_beneficiary_obligor_map(exposures: pl.LazyFrame, exp_names: list[str]) -> pl.LazyFrame:
    """Map any collateral beneficiary reference to its obligor counterparty.

    A collateral row's ``beneficiary_reference`` may name an exposure, a facility,
    or a counterparty. This builds the union of all three key spaces so a single
    left join resolves the obligor (``_obligor_cp``) regardless of pledge level.
    """
    parts: list[pl.LazyFrame] = [
        exposures.select(
            pl.col("counterparty_reference").alias("_ben_key"),
            pl.col("counterparty_reference").alias("_obligor_cp"),
        )
    ]
    if "exposure_reference" in exp_names:
        parts.append(
            exposures.select(
                pl.col("exposure_reference").alias("_ben_key"),
                pl.col("counterparty_reference").alias("_obligor_cp"),
            )
        )
    if "parent_facility_reference" in exp_names:
        parts.append(
            exposures.filter(pl.col("parent_facility_reference").is_not_null()).select(
                pl.col("parent_facility_reference").alias("_ben_key"),
                pl.col("counterparty_reference").alias("_obligor_cp"),
            )
        )
    return pl.concat(parts, how="vertical").unique(subset="_ben_key")


def _record_own_issue_collateral(
    collateral: pl.LazyFrame,
    names: list[str],
    errors: list[CalculationError],
) -> None:
    """Append one CRM015 warning per Art. 194(4) own-issue collateral row dropped.

    Reads the ``_own_issue`` flag off the materialised collateral frame — an
    in-memory scan of the gated rows only (the accepted DQ-emission idiom, P1.264).
    """
    select_cols: list[pl.Expr] = [
        pl.col(c)
        for c in ("collateral_reference", "beneficiary_reference", "issuer_counterparty_reference")
        if c in names
    ]
    gated = collateral.filter(pl.col("_own_issue")).select(select_cols).collect()
    for row in gated.iter_rows(named=True):
        coll_ref = row.get("collateral_reference")
        ben_ref = row.get("beneficiary_reference")
        issuer_ref = row.get("issuer_counterparty_reference")
        errors.append(
            crm_warning(
                ERROR_OWN_ISSUE_COLLATERAL,
                f"Collateral '{coll_ref}' securing exposure '{ben_ref}' is issued by "
                f"'{issuer_ref}', which is the obligor or a member of the obligor's "
                f"group; its value is materially correlated with the obligor's credit "
                f"quality, so it is ineligible funded protection (Art. 194(4)) and is "
                f"excluded from credit risk mitigation.",
                exposure_reference=ben_ref,
                regulatory_reference="CRR Art. 194(4)",
            )
        )


class CRMProcessor:
    """
    Apply credit risk mitigation to exposures.

    Implements CRMProcessorProtocol for:
    - CCF application for off-balance sheet items (CRR Art. 111)
    - Collateral haircuts and allocation (CRR Art. 223-224)
    - Guarantee substitution (CRR Art. 213-215)
    - Provision deduction (CRR Art. 110)

    The CRM process follows this order:
    1. Apply CCF to calculate base EAD for contingents
    2. Apply collateral (reduce EAD for SA, reduce LGD for IRB)
    3. Apply guarantees (substitution approach)
    4. Deduct provisions from EAD
    """

    # Required columns for each CRM data type
    COLLATERAL_REQUIRED_COLUMNS = {"beneficiary_reference", "market_value"}
    GUARANTEE_REQUIRED_COLUMNS = {"beneficiary_reference", "amount_covered", "guarantor"}
    PROVISION_REQUIRED_COLUMNS = {"beneficiary_reference", "amount"}

    def __init__(self) -> None:
        """Initialize CRM processor with sub-calculators.

        The processor carries no constructor regime-state: the framework
        (CRR vs Basel 3.1) is read per-method from the effective
        ``CalculationConfig`` each public entry point already receives, so a
        single processor instance computes correctly under either framework.
        """
        self._ccf_calculator = CCFCalculator()
        self._haircut_calculator = HaircutCalculator()

    @cites("CRR Art. 194")
    def get_crm_unified_bundle(
        self,
        data: ClassifiedExposuresBundle,
        config: CalculationConfig,
        *,
        pack: ResolvedRulepack | None = None,
    ) -> CRMAdjustedBundle:
        """
        Apply CRM on the unified exposure frame (single-pass pipeline).

        Runs the full CRM chain — look-through, provisions, CCF, collateral
        (Comprehensive, plus FCSM precompute under a Simple Method election),
        life insurance, guarantees — and returns the unified LazyFrame for
        the calculators' approach split. Laziness is strictly intra-stage:
        the two sanctioned checkpoints (``crm_post_ead``,
        ``crm_pre_guarantee_unified``) and the ``crm_exit`` stage edge keep
        the plan shallow. The collateral DIMENSION is additionally
        materialised in memory (``materialise_frame``, outside the edge map)
        once after the Art. 194(4) gate and once after haircuts, so the
        eight data-quality recorders that read it, and the allocation
        aggregates, scan memory instead of each re-executing its plan; the
        CRM013 and CRM017 recorders likewise read materialised frames
        (``crm_exit`` and ``crm_post_ead``) rather than the deep chain.

        Args:
            data: Classified exposures from classifier
            config: Calculation configuration
            pack: Resolved rulepack for the run's regime/date (Phase 5 — the
                source of regulatory values, e.g. the Art. 222 FCSM floors).
                Production passes the orchestrator's pack; direct callers may
                omit it, in which case sub-steps resolve one from ``config``.

        Returns:
            CRMAdjustedBundle with all exposures in the unified frame
        """
        errors: list[CalculationError] = []

        # Step 0: PRA Art. 191A(2)(e)(i) two-layer protection look-through.
        # Re-anchors collateral pledged against a guarantee onto the obligor
        # exposure when the bank elects "funded_only" — and suppresses the
        # guarantee row so RWSM substitution does not also apply. Runs first
        # so the rewritten collateral / guarantee frames feed the rest of
        # the CRM chain normally.
        guarantees_lf, collateral_lf, look_through_errors = apply_funded_only_look_through(
            data.guarantees, data.collateral
        )
        errors.extend(look_through_errors)

        # Steps 1-3: provisions -> CCF -> init EAD -> crm_post_ead checkpoint
        exposures = self._run_ead_pipeline(data, config, pack=pack)
        # The checkpoint frame is also the in-memory basis for the Art. 200(a)
        # CRM017 gate (step 4c): same rows and ``approach`` as the deep frame the
        # gate would otherwise re-execute to find its warning rows.
        post_ead = exposures

        # Generate synthetic collateral from netting (CRR Art. 195). The Art. 195
        # set-off perimeter is a pack Feature with no engine-side default, so a
        # caller-omitted pack is resolved here rather than defaulted downstream.
        netting_pack = pack if pack is not None else RulepackV0.from_config(config).pack
        exposures, collateral = self._merge_netting_collateral(
            exposures, collateral_lf, errors, config.reporting_date, pack=netting_pack
        )

        # Step 3.6: CRR/PS1-26 Art. 194(4) own-issue / connected-issuer gate.
        # Zero collateral whose issuer_counterparty_reference resolves to the
        # obligor or a member of the obligor's group (materially correlated with
        # obligor credit quality -> ineligible funded protection). Runs before the
        # links split / haircut chain so the zeroed value cascades everywhere.
        collateral = self._apply_own_issue_collateral_gate(
            collateral, exposures, data.counterparty_lookup, errors
        )

        # Step 3.65: CRR/PS1-26 Art. 200(a)/232(1) — third-party deposits (cash held at another
        # institution) leave the collateral frame, feeding NO cash-collateral value channel (SA
        # E*, FIRB LGD*); Step 4c re-introduces them as an SA RW substitution at the holder's RW.
        collateral, third_party_deposits = split_third_party_deposits(collateral)

        # Step 3.7: split each finite collateral value across its linked beneficiaries (CRR
        # Art. 230-231); links naming only a third-party deposit are dropped (CRM032, P1.494).
        collateral, link_allocation = self._apply_collateral_links(
            exposures, collateral, data, config, errors, third_party_deposits
        )

        # Step 3.8: Pre-compute FCSM columns if Simple Method is elected
        # (Art. 222). Must run BEFORE the Comprehensive Method (which is
        # still needed for IRB LGD adjustment).
        use_simple_method = config.crm_collateral_method == CRMCollateralMethod.SIMPLE
        if use_simple_method:
            if has_required_columns(collateral, self.COLLATERAL_REQUIRED_COLUMNS):
                exposures = compute_fcsm_columns(exposures, collateral, config, pack=pack)
            else:
                # Add default (zero) FCSM columns when no valid collateral
                from rwa_calc.engine.crm.simple_method import _add_default_fcsm_columns

                exposures = _add_default_fcsm_columns(exposures)

        # Step 4: Apply collateral (if available and valid)
        exposures, collateral_applied = self._apply_collateral_unified_step(
            exposures, collateral, config, errors, pack=pack
        )

        # Step 4b: Under Simple Method, undo SA financial collateral EAD reduction:
        # Art. 222 substitutes risk weights instead. PS1/26 Art. 222(3A) keeps the
        # Art. 219 netting part deducted (pack Feature; CRR Art. 219 undoes it).
        if use_simple_method:
            exposures = undo_sa_ead_reduction(exposures, pack=netting_pack)

        # ONE schema resolution for the whole Art. 200(1) block (steps 4/4c/4d
        # below). ``collect_schema()`` is O(plan NODES), not O(rows), so the three
        # sub-steps each resolving the deep CRM plan for themselves was a fixed
        # per-run tax no book size dilutes.
        #
        # This set is resolved ONCE HERE and therefore goes STALE as the block
        # runs — measured on the 10k book: exact for life insurance (the first
        # consumer), then short by the 2 ``life_ins_*`` columns at the deposit
        # step and by 4 (``life_ins_*`` + ``third_party_deposit_*``) at the
        # routing step. It is sound only because each sub-step writes just its
        # OWN carriers and none of the three tests for a name another writes:
        # safe by ASSERTION about this block's contents, NOT by construction.
        # A sub-step that starts testing for a name written earlier in the block
        # must resolve the schema again at that point rather than reuse this.
        ofcp_block_columns = exposures.collect_schema().names()

        # Pre-compute life insurance method columns (Art. 232) for SA RW mapping
        exposures = self._apply_life_insurance_step(
            exposures, collateral, config, errors, present=ofcp_block_columns
        )

        # Step 4c: Art. 200(a)/232(1) third-party-deposit SA RW substitution columns
        # (holder institution RW on the covered part) + F-IRB deferral warning.
        exposures = self._apply_third_party_deposit_step(
            exposures,
            third_party_deposits,
            config,
            errors,
            pack=pack,
            present=ofcp_block_columns,
            gate_frame=post_ead,
        )

        # Step 4d: split the Art. 200(1) amounts both preceding steps produced
        # between the Art. 232 substitution block (C 08.01/02 col 0060) and the
        # A-IRB LGD Modelling block (cols 0171-0173). PS1/26 Annex II makes the
        # two mutually exclusive per leg and the choice turns on the run-level
        # election, which never reaches the COREP generator — so it is decided
        # here, once, and emitted as exclusive-by-construction carriers (RD-8).
        exposures = route_other_funded_protection(
            exposures, config, pack=pack, present=ofcp_block_columns
        )

        # The second sanctioned INTRA-STAGE checkpoint (with crm_post_ead).
        # Empirically irreducible on Polars 1.37: the guarantee module's
        # 3-path concat (no-guarantee / single / multi-guarantor split)
        # re-evaluates the full collateral plan per branch without it
        # (~4x slowdown at 100K scale), and removing it alone SIGSEGVs on
        # deep plans. Guarded by the plan-node ceiling tests
        # (tests/integration/test_stage_edges.py); re-validate per Polars
        # upgrade before attempting removal.
        guarantees_applied = (
            has_required_columns(guarantees_lf, self.GUARANTEE_REQUIRED_COLUMNS)
            and data.counterparty_lookup is not None
        )
        if guarantees_applied:
            exposures = materialise_edge(exposures, config, "crm_pre_guarantee_unified")
            exposures = self._apply_guarantees_step(
                exposures, guarantees_lf, data, config, errors, pack=pack
            )
        else:
            self._collect_guarantee_skip_errors(guarantees_lf, data, errors)

        exposures = self._finalize_ead(exposures)
        exposures = finalise_sa_equivalent(exposures, config, pack=pack, present=ofcp_block_columns)
        exposures = self._add_crm_audit(exposures)

        # Stage-exit edge (producer-side): materialise before the audit
        # projections below derive from `exposures`, so they read in-memory
        # data instead of re-executing the guarantee plan.
        exposures = materialise_edge(exposures, config, "crm_exit")

        # CRR Art. 201(1)(g)/(2): CRM013 for the corporate guarantors the approach
        # step rejected, read off the materialised frame (an in-memory scan) rather
        # than at the rejection site, where it re-executed the guarantee split. No
        # error is appended between the two points, so the list order is unchanged;
        # the seal below strips the ``_guarantor_ineligible`` flag it reads (and the
        # CRM033 model-permission-miss struct read in the same scan, P1.397).
        if guarantees_applied:
            record_ineligible_guarantors(exposures, errors)

        # CRR Art. 230(2) Table 5 C*: diagnose the collateral the minimum-
        # collateralisation threshold dropped. Emitted here, on the materialised frame,
        # rather than at the threshold site inside ``_apply_collateral_unified`` — the
        # gate reads post-join C_i carriers, so collecting them there re-executed the
        # collateral plan (+45% of this stage, measured, and paid even on an all-SA
        # book). Same placement rationale as the audit projections below. No-op under
        # Basel 3.1, which removes C*/C**.
        if collateral_applied:
            record_below_min_collateralisation(exposures, config, errors, pack=pack)

        collateral_allocation = (
            self._build_collateral_allocation(exposures) if collateral_applied else None
        )
        if collateral_allocation is not None:
            sink_audit(collateral_allocation, config, "collateral_allocation")

        # Surface the per-exposure CRM audit projection when the audit cache is
        # opted in. Unified-path bundles normally leave crm_audit=None to avoid
        # a redundant projection on hot runs; sinking only fires when the user
        # has explicitly requested artifacts via config.audit_cache_dir.
        if config.audit_cache_dir is not None:
            sink_audit(self._build_crm_audit(exposures), config, "crm_audit")

        # Producer seal (Phase 3): contract validated, intra-stage scratch
        # stripped — pure plan ops over the eager-backed frame, after the
        # audit projections above have read it. CCR runs carry the SA-CCR
        # provenance columns through, so the contract is selected by the
        # input frame's brand.
        exit_edge = (
            CRM_EXIT_CCR_EDGE
            if sealed_edge_of(data.all_exposures) == "classifier_exit_ccr"
            else CRM_EXIT_EDGE
        )
        exposures = seal(exposures, exit_edge)

        return CRMAdjustedBundle(
            exposures=exposures,
            equity_exposures=data.equity_exposures,
            ciu_holdings=data.ciu_holdings,
            collateral_allocation=collateral_allocation,
            collateral_link_allocation=link_allocation,
            securitisation_audit=data.securitisation_audit,
            crm_errors=errors,
        )

    # --- Internal step helpers ---

    def _run_ead_pipeline(
        self,
        data: ClassifiedExposuresBundle,
        config: CalculationConfig,
        *,
        pack: ResolvedRulepack | None = None,
    ) -> pl.LazyFrame:
        """Run provisions -> CCF -> init_ead -> SA-equivalent basis and materialise.

        ``crm_post_ead`` is the second sanctioned intra-stage checkpoint (with
        ``crm_pre_guarantee_unified``). The collateral step that follows builds
        several small lookups from this frame; without the checkpoint each lookup
        collect re-executes the provisions -> CCF -> EAD chain. Controlled A/B
        (2026-06-11, Polars 1.37): removing it costs 35-52% on the full-pipeline
        benchmarks at 10k and 100k rows (docs/plans/target-architecture-migration.md
        §6); re-validate per Polars upgrade.
        """
        exposures = data.all_exposures
        # Step 1: Resolve provisions BEFORE CCF (CRR Art. 111(1): an off-balance
        # sheet item is its nominal value after specific CRA, times the CCF)
        # This adds provision_on_drawn, provision_on_nominal, nominal_after_provision
        # so CCF can use the provision-adjusted nominal amount
        if has_required_columns(data.provisions, self.PROVISION_REQUIRED_COLUMNS):
            exposures = self.resolve_provisions(exposures, data.provisions, config, pack=pack)
        # Step 2: Apply CCF to calculate EAD for contingents
        # Uses nominal_after_provision when available
        exposures = self._apply_ccf(exposures, config, pack=pack)
        # Step 3: Initialize EAD columns; the PS1/26 Art. 92(3A) SA-equivalent basis
        exposures = add_sa_equivalent_basis(self._initialize_ead(exposures), config, pack=pack)
        return materialise_edge(exposures, config, "crm_post_ead")

    def _merge_netting_collateral(
        self,
        exposures: pl.LazyFrame,
        collateral_lf: pl.LazyFrame | None,
        errors: list[CalculationError],
        reporting_date: date,
        *,
        pack: ResolvedRulepack,
    ) -> tuple[pl.LazyFrame, pl.LazyFrame | None]:
        """Generate synthetic netting collateral and merge with input collateral.

        Returns the (possibly joined) exposures frame and the merged collateral.
        ``pack`` supplies the Art. 195 set-off perimeter Feature and is required —
        a default would fail open to the wider, RWA-reducing perimeter.

        A supplied collateral table whose column dtypes are incompatible with
        the canonical collateral schema (e.g. a String ``market_value``) is a
        DATA-QUALITY condition: it is reported precisely and dropped — the
        synthetic netting collateral is kept, since it derives from the
        exposures frame alone (CRR Art. 219) and is unaffected by a malformed
        collateral file. Previously this case surfaced as a broken concat plan
        that ``has_required_columns``' bare except misreported as "missing
        required columns" (silent-skip layer, migration Phase 3).
        """
        netting_collateral = generate_netting_collateral(
            exposures, errors, reporting_date=reporting_date, pack=pack
        )
        collateral: pl.LazyFrame | None = collateral_lf
        if netting_collateral is None:
            exposures = exposures.with_columns(pl.lit(0.0).alias("on_bs_netting_amount"))
            return exposures, collateral
        # The pre-haircut allocation; its ADJUSTED twin is written by the collateral step.
        exposures = _join_netting_amounts(exposures, netting_collateral)
        if collateral is not None and has_required_columns(
            collateral, self.COLLATERAL_REQUIRED_COLUMNS
        ):
            user_schema = dict(collateral.collect_schema())
            synth_schema = dict(netting_collateral.collect_schema())
            # An integer-WIDTH difference is not the malformed-table condition
            # below: a direct caller's unsealed Int64 ``liquidation_period_days``
            # against the synthetic rows' canonical Int32 (the loader seals user
            # collateral to Int32, so production never presents it). Align the
            # synthetic side to the user's width rather than drop the user's table.
            # It applies to every integer column the two share — ``issuer_cqs``
            # (always null on synthetic rows) included — and is lossless: the
            # synthetic integers are a null CQS and a 10/20-day period.
            widths = {
                name: user_schema[name]
                for name in user_schema.keys() & synth_schema.keys()
                if user_schema[name] != synth_schema[name]
                and user_schema[name].is_integer()
                and synth_schema[name].is_integer()
            }
            if widths:
                netting_collateral = netting_collateral.with_columns(
                    pl.col(name).cast(dtype) for name, dtype in widths.items()
                )
                synth_schema.update(widths)
            mismatches = {
                name: (user_schema[name], synth_schema[name])
                for name in user_schema.keys() & synth_schema.keys()
                if user_schema[name] != synth_schema[name]
            }
            if mismatches:
                detail = "; ".join(
                    f"{name}: got {got}, expected {expected}"
                    for name, (got, expected) in sorted(mismatches.items())
                )
                errors.append(
                    crm_warning(
                        ERROR_INELIGIBLE_COLLATERAL,
                        "Collateral data provided with incompatible column dtypes "
                        f"({detail}); collateral table dropped — on-balance-sheet "
                        "netting (derived from exposures) still applies",
                        regulatory_reference="CRR Art. 223-224",
                    )
                )
                collateral = netting_collateral
            else:
                collateral = pl.concat([collateral, netting_collateral], how="diagonal")
        else:
            collateral = netting_collateral
        return exposures, collateral

    @cites("CRR Art. 194")
    def _apply_own_issue_collateral_gate(
        self,
        collateral: pl.LazyFrame | None,
        exposures: pl.LazyFrame,
        counterparty_lookup: CounterpartyLookup | None,
        errors: list[CalculationError],
    ) -> pl.LazyFrame | None:
        """CRR/PS1-26 Art. 194(4): drop collateral issued by the obligor or its group.

        Funded protection is ineligible where its value is materially positively
        correlated with the obligor's credit quality — the canonical case (BCBS
        CRE22) being a security issued by the obligor or a group member. Each
        collateral row's ``issuer_counterparty_reference`` is resolved against the
        obligor (the counterparty of the exposure it secures) and, via
        ``ultimate_parent_mappings``, the obligor's group. On a match the row is
        removed before the haircut / allocation chain (so it yields no CRM benefit
        by any path — filtering also side-steps the pledge-percentage re-resolution
        that would revive a merely value-zeroed row) and one CRM015 warning raised.

        Null ``issuer_counterparty_reference`` is PERMISSIVE — the gate never fires,
        so existing data (which does not populate the field) is number-neutral.

        Returns the collateral dimension materialised in memory
        (``materialise_frame``, outside the stage-edge map) on every path. It
        is the frame every later collateral consumer reads — the third-party-
        deposit split, the link allocator, the type check, the AIRB
        misdirection finder, the lookup joins, the life-insurance and deposit
        aggregates — and each of those re-executed the netting concat and the
        joins below for itself (~10 evaluations of the plan per run).
        Materialising once here is what turns the CRM015 / CRM006 / CRM020 /
        CRM021 recorders into in-memory scans.
        """
        if collateral is None:
            return None
        coll_names = collateral.collect_schema().names()
        exp_names = exposures.collect_schema().names()
        if "issuer_counterparty_reference" not in coll_names or "beneficiary_reference" not in (
            coll_names
        ):
            return materialise_frame(collateral)
        if "counterparty_reference" not in exp_names:
            return materialise_frame(collateral)

        # Resolve each collateral's obligor counterparty (any pledge level).
        obligor_map = _build_beneficiary_obligor_map(exposures, exp_names)
        collateral = collateral.join(
            obligor_map, left_on="beneficiary_reference", right_on="_ben_key", how="left"
        )

        # Resolve obligor and issuer ultimate parents for the group limb.
        if counterparty_lookup is not None:
            up = counterparty_lookup.ultimate_parent_mappings.select(
                pl.col("counterparty_reference"),
                pl.col("ultimate_parent_reference"),
            )
            collateral = collateral.join(
                up.rename(
                    {
                        "counterparty_reference": "_obligor_cp",
                        "ultimate_parent_reference": "_obligor_ult",
                    }
                ),
                on="_obligor_cp",
                how="left",
            ).join(
                up.rename(
                    {
                        "counterparty_reference": "issuer_counterparty_reference",
                        "ultimate_parent_reference": "_issuer_ult",
                    }
                ),
                on="issuer_counterparty_reference",
                how="left",
            )
        else:
            collateral = collateral.with_columns(
                pl.lit(None).cast(pl.String).alias("_obligor_ult"),
                pl.lit(None).cast(pl.String).alias("_issuer_ult"),
            )

        issuer = pl.col("issuer_counterparty_reference")
        obligor = pl.col("_obligor_cp")
        obligor_ult = pl.col("_obligor_ult")
        issuer_ult = pl.col("_issuer_ult")
        # fill_null(False): an unresolved obligor (null) must NOT drop the row.
        is_own_issue = (
            issuer.is_not_null()
            & (
                (issuer == obligor)
                | (issuer == obligor_ult)
                | (obligor == issuer_ult)
                | (issuer_ult.is_not_null() & (issuer_ult == obligor_ult))
            )
        ).fill_null(value=False)

        # Materialised with the flag on it, so the CRM015 recorder and every later
        # consumer scan memory (see the docstring); the flag is scratch.
        collateral = materialise_frame(collateral.with_columns(is_own_issue.alias("_own_issue")))
        _record_own_issue_collateral(collateral, coll_names, errors)

        return collateral.filter(~pl.col("_own_issue")).drop(
            "_own_issue", "_obligor_cp", "_obligor_ult", "_issuer_ult", strict=False
        )

    def _apply_collateral_links(
        self,
        exposures: pl.LazyFrame,
        collateral: pl.LazyFrame | None,
        data: ClassifiedExposuresBundle,
        config: CalculationConfig,
        errors: list[CalculationError],
        third_party_deposits: pl.LazyFrame | None,
    ) -> tuple[pl.LazyFrame | None, pl.LazyFrame | None]:
        """Expand the M:N collateral_links table into per-beneficiary slices.

        Returns the (possibly expanded) collateral frame and the per-link audit,
        after dropping links naming only a third-party deposit (CRM032). No-op
        (collateral unchanged, audit None) with no links table or splitting off.
        """
        if (
            collateral is None
            or data.collateral_links is None
            or not config.enable_collateral_link_splitting
        ):
            return collateral, None
        # Demand is sized on the loan-table pooling basis: a CCR-engine row
        # demands nothing, so no finite item is spent on a row it cannot reduce
        # (CRR Art. 223(5A) / PS1/26 Art. 191A(4); review CL-04 / CC-07).
        ranked = with_crm_pool_basis(
            self._annotate_link_rank_metric(exposures, config)
        ).with_columns(pl.col(CRM_POOL_BASIS).alias("ead_for_crm"))
        links = drop_third_party_deposit_links(
            data.collateral_links, third_party_deposits, collateral, errors
        )
        result = CollateralLinkAllocator().allocate_links(ranked, collateral, links, config)
        errors.extend(result.errors)
        return result.collateral, result.audit

    def _annotate_link_rank_metric(
        self, exposures: pl.LazyFrame, config: CalculationConfig
    ) -> pl.LazyFrame:
        """Attach the SA-equivalent risk weight as the link-ranking density.

        Used only to order beneficiaries for the greedy most-beneficial split
        (CRR Art. 230-231) — it never feeds the actual RWA. Falls back to no
        annotation (degenerating to priority + deterministic tie-break) when the
        frame is not classified enough to run the SA risk-weight lookup.
        """
        schema_names = set(exposures.collect_schema().names())
        if "exposure_class" not in schema_names or "exposure_reference" not in schema_names:
            return exposures
        # Deferred import keeps the crm <-> sa coupling lazy in both directions
        # (sa/rw_adjustments lazily imports crm/guarantees for the guarantee
        # redistribution) so neither package pulls the other in at module load.
        from rwa_calc.engine.sa.risk_weights import apply_risk_weights

        ranked = apply_risk_weights(exposures, config).select(
            pl.col("exposure_reference"),
            pl.col("risk_weight").alias(RANK_METRIC_COLUMN),
        )
        return exposures.join(ranked, on="exposure_reference", how="left")

    def _apply_collateral_unified_step(
        self,
        exposures: pl.LazyFrame,
        collateral: pl.LazyFrame | None,
        config: CalculationConfig,
        errors: list[CalculationError],
        *,
        pack: ResolvedRulepack | None = None,
    ) -> tuple[pl.LazyFrame, bool]:
        """Apply collateral with misdirected-AIRB diagnostics."""
        if has_required_columns(collateral, self.COLLATERAL_REQUIRED_COLUMNS):
            assert collateral is not None  # narrowed by has_required_columns
            # Cheap no-op unless the collateral table actually carries the
            # is_airb_model_collateral flag (early-return inside the finder).
            self._record_misdirected_airb_errors(exposures, collateral, config, errors, pack=pack)
            # CRR/PS1-26 Art. 230-231 (D5): a collateral_type matching no category
            # set falls through to "other", losing all CRM recognition silently.
            record_unrecognised_collateral_type(collateral, errors)
            exposures = self.apply_collateral(
                exposures, collateral, config, pack=pack, errors=errors
            )
            return exposures, True
        # No (valid) collateral path
        self._record_missing_collateral_columns(collateral, errors)
        if collateral is not None:
            # A collateral table was supplied but is unusable (missing
            # required columns / unreadable schema): CRM001 was recorded
            # above, and the stage must still emit its full output
            # contract (Phase 3 producer seal). Run the collateral step
            # with an empty, schema-valid table so every collateral-derived
            # column lands at its neutral no-collateral value — identical
            # to the genuine no-collateral path, with no duplicated column
            # inventory to drift.
            from rwa_calc.contracts.edges import RAW_TABLE_EDGES

            exposures = self.apply_collateral(
                exposures, RAW_TABLE_EDGES["collateral"].empty_frame(), config, pack=pack
            )
            return exposures, False
        # No collateral: still need to set F-IRB supervisory LGD based on
        # seniority. Under B31, AIRB Foundation/169B exposures also get
        # formula-based LGD.
        exposures = collateral_mod.apply_firb_supervisory_lgd_no_collateral(
            exposures, config=config, pack=pack
        )
        return exposures, False

    def _record_misdirected_airb_errors(
        self,
        exposures: pl.LazyFrame,
        collateral: pl.LazyFrame,
        config: CalculationConfig,
        errors: list[CalculationError],
        *,
        pack: ResolvedRulepack | None = None,
    ) -> None:
        """Append warnings for AIRB-model-collateral pledged to non-AIRB exposures."""
        misdirected = collateral_mod.find_misdirected_airb_model_collateral(
            exposures, collateral, config, pack=pack
        )
        for coll_ref, exp_ref in misdirected:
            errors.append(
                crm_warning(
                    ERROR_AIRB_MODEL_COLLATERAL_MISDIRECTED,
                    f"Collateral '{coll_ref}' is flagged as is_airb_model_collateral "
                    f"but is pledged directly to non-AIRB exposure '{exp_ref}'. "
                    "The flag asserts the collateral is incorporated in the firm's "
                    "internal LGD model; pledging it to a non-AIRB exposure has no "
                    "LGD effect and is treated as zero allocation.",
                    exposure_reference=exp_ref,
                    regulatory_reference="CRR Art. 181 / Basel 3.1 Art. 169A",
                )
            )

    def _record_missing_collateral_columns(
        self,
        collateral: pl.LazyFrame | None,
        errors: list[CalculationError],
    ) -> None:
        """Append a warning when collateral data is present but lacks required columns."""
        if collateral is None:
            return
        errors.append(
            crm_warning(
                ERROR_INELIGIBLE_COLLATERAL,
                "Collateral data provided but missing required columns "
                f"{self.COLLATERAL_REQUIRED_COLUMNS}; collateral CRM skipped",
                regulatory_reference="CRR Art. 223-224",
            )
        )

    def _apply_life_insurance_step(
        self,
        exposures: pl.LazyFrame,
        collateral: pl.LazyFrame | None,
        config: CalculationConfig,
        errors: list[CalculationError],
        *,
        present: Collection[str] | None = None,
    ) -> pl.LazyFrame:
        """Pre-compute life insurance method columns (Art. 232(3) with Art. 233(3)).

        Life insurance uses mapped risk weight for SA (not EAD reduction), reduced
        by the Art. 233(3) 8% FX volatility haircut on a currency mismatch (CRM020
        surfaces an unknown policy currency). IRB LGD handled via the waterfall
        (LGDS = 40%).  SA EAD is not reduced because life_insurance has
        is_eligible_financial_collateral=False — the Comprehensive Method's
        eligible-only filter already excludes it.
        """
        if has_required_columns(collateral, self.COLLATERAL_REQUIRED_COLUMNS):
            assert collateral is not None
            return compute_life_insurance_columns(
                exposures, collateral, config, errors=errors, present=present
            )
        from rwa_calc.engine.crm.life_insurance import _add_default_life_ins_columns

        return _add_default_life_ins_columns(exposures)

    def _apply_third_party_deposit_step(
        self,
        exposures: pl.LazyFrame,
        third_party_deposits: pl.LazyFrame | None,
        config: CalculationConfig,
        errors: list[CalculationError],
        *,
        pack: ResolvedRulepack | None = None,
        present: Collection[str] | None = None,
        gate_frame: pl.LazyFrame | None = None,
    ) -> pl.LazyFrame:
        """Pre-compute Art. 200(a)/232(1) third-party-deposit SA RW columns.

        The holder institution's SA risk weight (derived from the deposit's
        issuer_cqs via the Art. 120/120A institution tables) substitutes on the
        covered part for SA exposures; F-IRB is a deferred follow-up (no benefit +
        CRM017). The regime is read from the ``sa_revised_risk_weight_tables``
        pack Feature — never ``config.is_basel_3_1`` (arch check 17).
        ``gate_frame`` is the materialised ``crm_post_ead`` checkpoint the CRM017
        gate is evaluated on instead of the deep ``exposures`` plan.
        """
        resolved = pack if pack is not None else RulepackV0.from_config(config).pack
        is_b31 = bool(resolved.feature("sa_revised_risk_weight_tables"))
        return compute_third_party_deposit_columns(
            exposures,
            third_party_deposits,
            is_basel_3_1=is_b31,
            errors=errors,
            present=present,
            gate_frame=gate_frame,
        )

    def _apply_guarantees_step(
        self,
        exposures: pl.LazyFrame,
        guarantees_lf: pl.LazyFrame | None,
        data: ClassifiedExposuresBundle,
        config: CalculationConfig,
        errors: list[CalculationError],
        *,
        pack: ResolvedRulepack | None = None,
    ) -> pl.LazyFrame:
        """Apply guarantees; the caller has checked their inputs are usable (P1.397)."""
        assert guarantees_lf is not None and data.counterparty_lookup is not None
        # Materialise guarantee lookup tables to prevent parquet re-scans.
        guarantees_df, cp_lookup_df, ri_df = pl.collect_all(
            [
                guarantees_lf,
                data.counterparty_lookup.counterparties,
                data.counterparty_lookup.rating_inheritance,
            ]
        )
        return self.apply_guarantees(
            exposures,
            guarantees_df.lazy(),
            cp_lookup_df.lazy(),
            config,
            ri_df.lazy(),
            pack=pack,
            errors=errors,
            model_permissions=data.model_permissions,
        )

    def _collect_guarantee_skip_errors(
        self,
        guarantees_lf: pl.LazyFrame | None,
        data: ClassifiedExposuresBundle,
        errors: list[CalculationError],
    ) -> None:
        """Append warnings when guarantee processing is skipped."""
        if guarantees_lf is None:
            return
        if not has_required_columns(guarantees_lf, self.GUARANTEE_REQUIRED_COLUMNS):
            errors.append(
                crm_warning(
                    ERROR_INVALID_GUARANTEE,
                    "Guarantee data provided but missing required columns "
                    f"{self.GUARANTEE_REQUIRED_COLUMNS}; guarantee CRM skipped",
                    regulatory_reference=_CRR_ART_213_217,
                )
            )
        elif data.counterparty_lookup is None:
            errors.append(
                crm_warning(
                    ERROR_INVALID_GUARANTEE,
                    "Guarantee data provided but counterparty lookup is missing; "
                    "guarantee CRM skipped",
                    regulatory_reference=_CRR_ART_213_217,
                )
            )

    # --- Thin delegation methods ---

    def resolve_provisions(
        self,
        exposures: pl.LazyFrame,
        provisions: pl.LazyFrame,
        config: CalculationConfig,
        *,
        pack: ResolvedRulepack | None = None,
    ) -> pl.LazyFrame:
        """Resolve provisions with multi-level beneficiary and drawn-first deduction."""
        return provisions_mod.resolve_provisions(exposures, provisions, config, pack=pack)

    def _apply_firb_supervisory_lgd_no_collateral(
        self,
        exposures: pl.LazyFrame,
        config: CalculationConfig,
        *,
        pack: ResolvedRulepack | None = None,
    ) -> pl.LazyFrame:
        """Apply F-IRB supervisory LGD when no collateral is available."""
        return collateral_mod.apply_firb_supervisory_lgd_no_collateral(
            exposures, config=config, pack=pack
        )

    def _generate_netting_collateral(
        self,
        exposures: pl.LazyFrame,
        *,
        pack: ResolvedRulepack,
    ) -> pl.LazyFrame | None:
        """Generate synthetic cash collateral from netting-eligible loans.

        ``pack`` is required: the Art. 195 set-off perimeter Feature has no
        engine-side default, since one would fail open to the wider perimeter.
        """
        return generate_netting_collateral(exposures, pack=pack)

    def apply_collateral(
        self,
        exposures: pl.LazyFrame,
        collateral: pl.LazyFrame,
        config: CalculationConfig,
        *,
        pack: ResolvedRulepack | None = None,
        errors: list[CalculationError] | None = None,
    ) -> pl.LazyFrame:
        """Apply collateral to reduce EAD (SA) or LGD (IRB).

        ``errors`` receives Art. 199(2)/(5)/(6) CRM014 warnings when the FIRB
        Foundation Collateral Method zeroes an unattested / >1y-receivable
        non-financial collateral row.
        """
        return collateral_mod.apply_collateral(
            exposures,
            collateral,
            config,
            haircut_calculator=self._haircut_calculator,
            build_exposure_lookups_fn=_build_exposure_lookups,
            join_collateral_to_lookups_fn=_join_collateral_to_lookups,
            resolve_pledge_from_joined_fn=_resolve_pledge_from_joined,
            pack=pack,
            errors=errors,
        )

    def apply_guarantees(
        self,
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
        """Apply guarantee substitution."""
        return guarantees_mod.apply_guarantees(
            exposures,
            guarantees,
            counterparty_lookup,
            config,
            rating_inheritance,
            pack=pack,
            errors=errors,
            model_permissions=model_permissions,
        )

    # --- Internal methods ---

    def _apply_ccf(
        self,
        exposures: pl.LazyFrame,
        config: CalculationConfig,
        *,
        pack: ResolvedRulepack | None = None,
    ) -> pl.LazyFrame:
        """Apply CCF to off-balance sheet exposures."""
        return self._ccf_calculator.apply_ccf(exposures, config, pack=pack)

    def _initialize_ead(
        self,
        exposures: pl.LazyFrame,
    ) -> pl.LazyFrame:
        """
        Initialize EAD columns and preserve pre-CRM attributes.

        Sets up the EAD waterfall:
        - ead_gross: drawn + CCF-adjusted undrawn
        - ead_after_collateral: EAD after collateral
        - ead_after_guarantee: EAD after guarantee substitution
        - ead_after_provision: Final EAD after provision deduction

        Also captures pre-CRM state for regulatory reporting:
        - pre_crm_counterparty_reference: Original borrower reference
        - pre_crm_exposure_class: Original exposure class before substitution
        """
        schema = exposures.collect_schema()
        has_provision_cols = "provision_allocated" in schema.names()

        # Provision columns: preserve if already set by resolve_provisions,
        # otherwise initialize to zero (the specific-CRA carrier included: the
        # SA Art. 127(1) default test reads it, CRR Art. 111(1)).
        provision_cols = [
            pl.col(name) if has_provision_cols else pl.lit(0.0).alias(name)
            for name in (
                "provision_allocated",
                "provision_specific_allocated",
                "provision_deducted",
            )
        ]

        # Art. 159(1) Pool B additional components: AVAs (Art. 34) and other
        # own funds reductions.  Preserve if already on the frame; default 0.0.
        col_names = schema.names()
        pool_b_cols = [
            (
                pl.col("ava_amount").fill_null(0.0)
                if "ava_amount" in col_names
                else pl.lit(0.0).alias("ava_amount")
            ),
            (
                pl.col("other_own_funds_reductions").fill_null(0.0)
                if "other_own_funds_reductions" in col_names
                else pl.lit(0.0).alias("other_own_funds_reductions")
            ),
        ]

        # Exposure value used for CRM (CRR Art. 223(4) / PS1/26 Art. 223(4)):
        # off-balance-sheet items enter CRM at 100% of nominal (CCF override).
        # ead_for_crm composes the on-BS portion with the unconverted nominal,
        # so any row computes correctly whether it's pure on-BS, pure off-BS,
        # or mixed.  effective_ccf re-couples the actual CCF in SA's
        # post-collateral EAD per Art. 228(1).
        ead_for_crm_expr = pl.col("on_bs_for_ead").fill_null(0.0) + pl.col(
            "nominal_after_provision"
        ).fill_null(0.0)
        effective_ccf_expr = (
            pl.when(ead_for_crm_expr > 0)
            .then(pl.col("ead_pre_crm") / ead_for_crm_expr)
            .otherwise(pl.lit(1.0))
        )

        return exposures.with_columns(
            [
                # Pre-CRM attributes for regulatory reporting
                pl.col("counterparty_reference").alias("pre_crm_counterparty_reference"),
                pl.col("exposure_class").alias("pre_crm_exposure_class"),
                # Gross EAD = drawn + CCF-adjusted contingent (post-CCF; actual EAD basis)
                pl.col("ead_pre_crm").alias("ead_gross"),
                # CRR Art. 223(4) / PS1/26 Art. 223(4) override: CCF=100% basis for CRM
                ead_for_crm_expr.alias("ead_for_crm"),
                effective_ccf_expr.alias("effective_ccf"),
                # Initialize subsequent EAD columns (will be adjusted by CRM)
                pl.col("ead_pre_crm").alias("ead_after_collateral"),
                pl.col("ead_pre_crm").alias("ead_after_guarantee"),
                pl.col("ead_pre_crm").alias("ead_final"),
                # Initialize collateral-related columns
                pl.lit(0.0).alias("collateral_allocated"),
                pl.lit(0.0).alias("collateral_adjusted_value"),
                # The on-balance-sheet netting part of the line above (CRR Art. 219);
                # written by the collateral step, zero on a path that never reaches it.
                pl.lit(0.0).alias("on_bs_netting_adjusted_value"),
                # Initialize guarantee-related columns
                pl.lit(0.0).alias("guarantee_amount"),
                pl.lit(None).cast(pl.String).alias("guarantor_reference"),
                # Provision-related columns
                *provision_cols,
                # Art. 159(1) Pool B additional components
                *pool_b_cols,
                # LGD for IRB (may be adjusted by collateral)
                pl.col("lgd").fill_null(0.45).alias("lgd_pre_crm"),
                pl.col("lgd").fill_null(0.45).alias("lgd_post_crm"),
                # Initialize guarantee tracking columns
                pl.lit(False).alias("is_guaranteed"),
                pl.lit(0.0).alias("guaranteed_portion"),
                pl.lit(0.0).alias("unguaranteed_portion"),
                # Initialize post-CRM columns (will be updated by apply_guarantees if called)
                pl.col("counterparty_reference").alias("post_crm_counterparty_guaranteed"),
                pl.col("exposure_class").alias("post_crm_exposure_class_guaranteed"),
                pl.lit("").alias("guarantor_exposure_class"),
                # Cross-approach CCF substitution columns
                pl.col("ccf").alias("ccf_original"),
                pl.col("ccf").alias("ccf_guaranteed"),
                pl.col("ccf").alias("ccf_unguaranteed"),
                pl.lit(0.0).alias("guarantee_ratio"),
                pl.lit("").alias("guarantor_approach"),
                pl.lit(None).cast(pl.String).alias("guarantor_rating_type"),
                # Unfunded protection type (guarantee vs credit_derivative)
                pl.lit(None).cast(pl.String).alias("protection_type"),
                # FX mismatch haircut on guarantees (Art. 233(3-4))
                pl.lit(0.0).alias("guarantee_fx_haircut"),
                # CDS restructuring exclusion haircut (Art. 233(2))
                pl.lit(0.0).alias("guarantee_restructuring_haircut"),
            ]
        )

    def _finalize_ead(
        self,
        exposures: pl.LazyFrame,
    ) -> pl.LazyFrame:
        """Finalize EAD after all CRM adjustments.

        Provisions are already in ead_pre_crm (deducted before CCF): not again.

        Sets ead_final = ead_after_collateral floored at 0.
        """
        return exposures.with_columns(
            [
                pl.col("ead_after_collateral").clip(lower_bound=0).alias("ead_final"),
                pl.col("ead_after_collateral").alias("ead_after_guarantee"),
            ]
        )

    def _add_crm_audit(
        self,
        exposures: pl.LazyFrame,
    ) -> pl.LazyFrame:
        """Add CRM processing audit trail."""
        return exposures.with_columns(
            [
                pl.concat_str(
                    [
                        pl.lit("EAD: gross="),
                        pl.col("ead_gross").round(0).cast(pl.String),
                        pl.lit("; coll="),
                        pl.col("collateral_adjusted_value").round(0).cast(pl.String),
                        pl.lit("; guar="),
                        pl.col("guarantee_amount").round(0).cast(pl.String),
                        pl.lit("; prov="),
                        pl.col("provision_allocated").round(0).cast(pl.String),
                        pl.lit("; final="),
                        pl.col("ead_final").round(0).cast(pl.String),
                    ]
                ).alias("crm_calculation"),
            ]
        )

    def _build_collateral_allocation(
        self,
        exposures: pl.LazyFrame,
    ) -> pl.LazyFrame:
        """Build per-exposure collateral allocation summary.

        Extracts allocation details produced by the Art. 231 sequential
        waterfall.  Each row shows how much EAD each collateral category
        absorbed and the resulting LGD impact for a single exposure.

        Only called when ``apply_collateral`` actually ran (i.e. valid
        collateral data was present).  When no collateral exists the
        bundle field remains ``None``.

        References:
            CRR Art. 230-231, PRA PS1/26 Art. 230-231
        """
        from rwa_calc.engine.crm.expressions import CRM_ALLOC_COLUMNS

        alloc_cols = list(CRM_ALLOC_COLUMNS.values())
        return exposures.select(
            [
                pl.col("exposure_reference"),
                pl.col("counterparty_reference"),
                pl.col("approach"),
                pl.col("ead_gross"),
                # Per-type Art. 231 waterfall allocations (EAD absorbed)
                *[pl.col(c) for c in alloc_cols],
                # Totals and coverage
                pl.col("total_collateral_for_lgd"),
                pl.col("collateral_coverage_pct"),
                # Financial collateral values (post-haircut, for SA EAD reduction)
                pl.col("collateral_adjusted_value"),
                pl.col("collateral_market_value"),
                # Per-type collateral values (post-haircut)
                pl.col("collateral_financial_value"),
                pl.col("collateral_cash_value"),
                pl.col("collateral_re_value"),
                pl.col("collateral_receivables_value"),
                pl.col("collateral_other_physical_value"),
                # LGD impact
                pl.col("lgd_secured"),
                pl.col("lgd_unsecured"),
                pl.col("lgd_post_crm"),
                pl.col("ead_after_collateral"),
            ]
        )

    def _build_crm_audit(
        self,
        exposures: pl.LazyFrame,
    ) -> pl.LazyFrame:
        """Build CRM audit trail for reporting."""
        return exposures.select(
            [
                pl.col("exposure_reference"),
                pl.col("counterparty_reference"),
                pl.col("approach"),
                pl.col("ead_gross"),
                pl.col("ead_from_ccf"),
                pl.col("ccf"),
                pl.col("collateral_adjusted_value"),
                pl.col("guarantee_amount"),
                pl.col("provision_allocated"),
                pl.col("ead_final"),
                pl.col("lgd_pre_crm"),
                pl.col("lgd_post_crm"),
                pl.col("crm_calculation"),
                # Pre/Post CRM tracking columns
                pl.col("pre_crm_counterparty_reference"),
                pl.col("pre_crm_exposure_class"),
                pl.col("post_crm_counterparty_guaranteed"),
                pl.col("post_crm_exposure_class_guaranteed"),
                pl.col("is_guaranteed"),
                pl.col("guaranteed_portion"),
                pl.col("unguaranteed_portion"),
                pl.col("guarantor_reference"),
                # Cross-approach CCF columns
                pl.col("ccf_original"),
                pl.col("ccf_guaranteed"),
                pl.col("ccf_unguaranteed"),
                pl.col("guarantee_ratio"),
                pl.col("guarantor_approach"),
                pl.col("guarantor_rating_type"),
                pl.col("protection_type"),
            ]
        )


def create_crm_processor() -> CRMProcessor:
    """
    Create a CRM processor instance.

    The processor carries no constructor regime-state — the framework is read
    per-method from the effective ``CalculationConfig`` at call time.

    Returns:
        CRMProcessor ready for use
    """
    return CRMProcessor()
