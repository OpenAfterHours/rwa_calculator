"""
Data transfer bundles for RWA calculator pipeline.

Defines immutable dataclass containers for passing data between
pipeline components. Each bundle represents the output of one
component and input to the next:

    Loader -> RawDataBundle
                    |
            HierarchyResolver -> ResolvedHierarchyBundle
                                        |
                                  Classifier -> ClassifiedExposuresBundle
                                                        |
                                                  CRMProcessor -> CRMAdjustedBundle
                                                                        |
                                                        SA/IRB Calculators -> results

Each bundle contains LazyFrames to enable deferred execution
and efficient memory usage with Polars.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from rwa_calc.contracts.edges import require_brand
from rwa_calc.domain.enums import EquityApproach

if TYPE_CHECKING:
    import polars as pl

    from rwa_calc.contracts.errors import CalculationError

# Registry of bundle frame fields that must carry a sealed-edge brand,
# keyed "BundleClassName.field_name" -> edge name. Grows edge-by-edge as
# the Phase 3 strangler seals each stage exit; bundle ``__post_init__``
# validates every registered field of its class. While a field is
# unregistered, unbranded frames are accepted (the pre-seal status quo).
#
# RawDataBundle: all 18 frame fields sealed at the loader edge — frames
# must come from a loader (ParquetLoader/CSVLoader) or a contract-derived
# builder (tests/fixtures/raw_bundle.make_raw_bundle / seal_raw_table).
# ResolvedHierarchyBundle.exposures: sealed by the resolver
# (hierarchy_resolved, pure-plan) and re-sealed by the orchestrator after
# the securitisation attach (hierarchy_exit — also the brand the CCR stage
# re-applies); either brand is legitimate on the field.
SEALED_FRAME_FIELDS: Mapping[str, str | tuple[str, ...]] = {
    "ResolvedHierarchyBundle.exposures": ("hierarchy_resolved", "hierarchy_exit", "ccr_exit"),
    "CounterpartyLookup.counterparties": "cp_lookup_counterparties",
    "CounterpartyLookup.parent_mappings": "cp_lookup_parents",
    "CounterpartyLookup.ultimate_parent_mappings": "cp_lookup_ultimate_parents",
    "CounterpartyLookup.rating_inheritance": "cp_lookup_rating_inheritance",
    # SFT (FCCM) raw leaf frames — sealed via the standard seal path
    # (SFT_TABLE_EDGES / seal_lenient) exactly like the 18 traditional
    # tables, NOT enforce_schema. The brands match the raw_<field> edge
    # names; the leaf bundles validate them in __post_init__.
    "SftTradeBundle.sft_trades": "raw_sft_trades",
    "SftCollateralBundle.sft_collateral": "raw_sft_collateral",
    # Untransformed pass-throughs: the resolver forwards the loader-sealed
    # objects unchanged, so the raw_* brands are still attached. (The
    # FX-converted side frames — collateral/guarantees/provisions/
    # equity_exposures — are transformed and get their own contracts with
    # the CRM edge work.)
    "ResolvedHierarchyBundle.collateral_links": "raw_collateral_links",
    "ResolvedHierarchyBundle.ciu_holdings": "raw_ciu_holdings",
    "ResolvedHierarchyBundle.specialised_lending": "raw_specialised_lending",
    "ResolvedHierarchyBundle.model_permissions": "raw_model_permissions",
    # Classifier exit: the unified frame the CRM stage consumes. The CCR
    # variant carries the SA-CCR provenance pass-through columns.
    "ClassifiedExposuresBundle.all_exposures": ("classifier_exit", "classifier_exit_ccr"),
    "ClassifiedExposuresBundle.collateral_links": "raw_collateral_links",
    "ClassifiedExposuresBundle.ciu_holdings": "raw_ciu_holdings",
    "ClassifiedExposuresBundle.model_permissions": "raw_model_permissions",
    # CRM exit / RE-split exit: the unified frame the calculators' branch
    # split consumes. Two producers (CRMProcessor, then the splitter's
    # replace at the orchestrator edge), each with a CCR variant.
    "CRMAdjustedBundle.exposures": (
        "crm_exit",
        "crm_exit_ccr",
        "re_split_exit",
        "re_split_exit_ccr",
    ),
    "CRMAdjustedBundle.ciu_holdings": "raw_ciu_holdings",
    # Aggregator exit: the combined results frame is the reporting input
    # contract (Phase 7 consumes it as such).
    "AggregatedResultBundle.results": "aggregator_exit",
    # Aggregator consumer-read frames: the three summaries plus the floor-impact
    # and supporting-factor-impact views, each sealed at the aggregator producer
    # against its own edge. Registered so the UI cards / results cache / analyses
    # can never receive a reshaped or partially-built summary frame. The two
    # impact frames are optional (None when the floor / supporting-factor path
    # did not run), so __post_init__ skips them then.
    "AggregatedResultBundle.summary_by_class": "summary_by_class",
    "AggregatedResultBundle.summary_by_approach": "summary_by_approach",
    "AggregatedResultBundle.summary_by_class_method": "summary_by_class_method",
    "AggregatedResultBundle.floor_impact": "floor_impact",
    "AggregatedResultBundle.supporting_factor_impact": "supporting_factor_impact",
} | {
    f"RawDataBundle.{_field}": f"raw_{_field}"
    for _field in (
        "facilities",
        "loans",
        "counterparties",
        "facility_mappings",
        "org_mappings",
        "lending_mappings",
        "contingents",
        "collateral",
        "collateral_links",
        "guarantees",
        "provisions",
        "ratings",
        "equity_exposures",
        "ciu_holdings",
        "specialised_lending",
        "fx_rates",
        "model_permissions",
        "securitisation_allocations",
        "securitisation_positions",
    )
}


def _validate_sealed_frames(bundle: object) -> None:
    """Require the registered brand on every sealed frame field of ``bundle``."""
    owner = type(bundle).__name__
    for key, edge_name in SEALED_FRAME_FIELDS.items():
        bundle_name, _, field_name = key.partition(".")
        if bundle_name != owner:
            continue
        frame = getattr(bundle, field_name, None)
        if frame is None:
            continue
        require_brand(frame, edge_name, owner=owner, field_name=field_name)


@dataclass(frozen=True)
class RawDataBundle:
    """
    Output from the data loader component.

    Contains all raw input data as LazyFrames, exactly as loaded
    from source systems. No transformations applied.

    Attributes:
        facilities: Credit facility records
        loans: Drawn loan records
        contingents: Off-balance sheet contingent items
        counterparties: Counterparty/borrower information
        collateral: Security/collateral items
        collateral_links: Optional M:N mapping of one collateral item to
            multiple beneficiaries (many rows per collateral_reference). When
            present, the CRM stage splits each finite collateral value across
            the linked beneficiaries for the most beneficial RWA impact. None
            for the single-beneficiary path. See CRR Art. 193/194/230-231.
        guarantees: Guarantee/credit protection items
        provisions: IFRS 9 provisions (SCRA/GCRA)
        ratings: Internal and external credit ratings
        facility_mappings: Facility hierarchy mappings
        org_mappings: Organisational hierarchy mappings
        lending_mappings: Lending group mappings (for retail aggregation)
        specialised_lending: Specialised lending metadata (slotting)
        equity_exposures: Equity exposure details
        fx_rates: FX rates for currency conversion (optional)
        model_permissions: Per-model IRB permissions (optional, overrides org-wide IRBPermissions)
        securitisation_allocations: Raw user-supplied mapping of exposures to
            securitisation pools (many rows per exposure). Resolved by the
            SecuritisationAllocator stage; see CRR Art. 244-246.
        reporting_entities: Optional reporting-hierarchy registry
            (``REPORTING_ENTITY_SCHEMA``) — one row per legal / reporting
            entity, linked into a single-rooted tree. Consumed by the scope
            resolver to run a per-entity submission (group consolidated,
            sub-consolidated, or solo). None (the default) when no multi-entity
            scope is configured; the pipeline then runs unscoped,
            byte-identically to today. See CRR Art. 6 / 11-18.
        book_entity_mappings: Optional booking-book -> reporting-entity map
            (``BOOK_ENTITY_MAPPING_SCHEMA``) used by the scope resolver to
            attribute each ``book_code`` to a reporting entity. None when no
            multi-entity scope is configured. See CRR Art. 6 / 11-18.
        ccr: Optional Counterparty Credit Risk inputs (trade /
            netting set / margin agreement / CCR collateral). None
            when the firm has no CCR scope; the CCR stage no-ops in
            that case. See CRR Art. 271-272.
        sft: Optional Securities Financing Transaction inputs (FCCM
            trade frame + optional netting-set-keyed collateral). None
            when the firm has no SFT scope; the SFT stage no-ops in
            that case (SFT/FCCM separation Phase 4 — additive, nothing
            consumes it until Phase 5). See CRR Art. 220-223, 271(2).
        cva_counterparties: Optional BA-CVA counterparty inputs
            (``CVA_COUNTERPARTY_SCHEMA``). One row per counterparty in
            scope of the Basic Approach to CVA risk, carrying the
            sector / credit-quality RW keys, the effective maturity
            (M_NS) and the in-scope flag. None when the firm has no CVA
            scope; the CVA stage then no-ops and ``cva_rwa`` stays None.
            Basel-3.1-only (gated on the ``cva_ba_cva`` pack Feature).
            See PRA PS1/26 CVA Part Chapter 4.
        cva_hedges: Optional full BA-CVA hedge inputs
            (``CVA_HEDGE_SCHEMA``). One row per eligible single-name /
            index CDS hedge, carrying the correlation band (r_hc), the
            sector / credit-quality RW keys, the residual maturity
            (M_h), the notional (B_h) and the eligibility flag. None or
            empty when the firm uses no eligible CVA hedges; the CVA
            stage then computes the reduced BA-CVA charge. When eligible
            hedges are present the full BA-CVA path runs (K_full =
            beta.K_reduced + (1-beta).K_hedged). Basel-3.1-only (gated on
            the ``cva_ba_cva`` pack Feature). See PRA PS1/26 CVA Part
            4.5-4.10.
        errors: Validation errors found during loading
    """

    facilities: pl.LazyFrame
    loans: pl.LazyFrame
    counterparties: pl.LazyFrame
    facility_mappings: pl.LazyFrame
    # Optional frames are None when absent — never an empty-LazyFrame
    # sentinel (migration Phase 2; enforced by arch_check check 13).
    lending_mappings: pl.LazyFrame | None = None
    org_mappings: pl.LazyFrame | None = None
    contingents: pl.LazyFrame | None = None
    collateral: pl.LazyFrame | None = None
    collateral_links: pl.LazyFrame | None = None
    guarantees: pl.LazyFrame | None = None
    provisions: pl.LazyFrame | None = None
    ratings: pl.LazyFrame | None = None
    specialised_lending: pl.LazyFrame | None = None
    equity_exposures: pl.LazyFrame | None = None
    ciu_holdings: pl.LazyFrame | None = None
    fx_rates: pl.LazyFrame | None = None
    model_permissions: pl.LazyFrame | None = None
    securitisation_allocations: pl.LazyFrame | None = None
    securitisation_positions: pl.LazyFrame | None = None
    # Multi-entity reporting registries (CRR Art. 6 / 11-18). Optional and
    # additive: None when no reporting scope is configured, in which case the
    # scope-resolver stage no-ops and behaviour is byte-identical to today.
    # Loaded via the shared loader path (RAW_TABLE_EDGES) but intentionally NOT
    # registered in SEALED_FRAME_FIELDS — mirroring cva_counterparties /
    # cva_hedges — since they are consumed by the scope resolver before any
    # sealed downstream edge.
    reporting_entities: pl.LazyFrame | None = None
    book_entity_mappings: pl.LazyFrame | None = None
    ccr: RawCCRBundle | None = None
    # SFT (FCCM) inputs (SFT/FCCM separation Phase 4). Composite optional
    # field like ``ccr`` — None when the firm has no SFT scope. Additive
    # and backward-compatible: every existing construction is unaffected.
    sft: RawSFTBundle | None = None
    # BA-CVA counterparty inputs (P8.60). Not a loader-sealed frame — the
    # firm supplies it alongside the CCR book; the CVA stage reads it after
    # aggregation. None when the firm has no CVA scope.
    cva_counterparties: pl.LazyFrame | None = None
    # Full BA-CVA hedge inputs (P8.62). Like ``cva_counterparties`` it is not a
    # loader-sealed frame — the firm supplies it alongside the CCR/CVA book; the
    # CVA stage reads it after aggregation. None when the firm uses no eligible
    # CVA hedges (the reduced BA-CVA charge then applies). Basel-3.1-only.
    cva_hedges: pl.LazyFrame | None = None
    errors: list[CalculationError] = field(default_factory=list)

    def __post_init__(self) -> None:
        _validate_sealed_frames(self)


@dataclass(frozen=True)
class CounterpartyLookup:
    """
    Resolved counterparty hierarchy information.

    All lookups are LazyFrames for maximum performance.
    Use joins to look up values instead of dict access.

    Attributes:
        counterparties: Counterparty data with resolved hierarchy
        parent_mappings: LazyFrame with child_counterparty_reference -> parent_counterparty_reference
        ultimate_parent_mappings: LazyFrame with counterparty_reference -> ultimate_parent_reference, hierarchy_depth
        rating_inheritance: LazyFrame with counterparty_reference -> rating info with inheritance metadata
    """

    counterparties: pl.LazyFrame
    parent_mappings: pl.LazyFrame
    ultimate_parent_mappings: pl.LazyFrame
    rating_inheritance: pl.LazyFrame

    def __post_init__(self) -> None:
        _validate_sealed_frames(self)


@dataclass(frozen=True)
class ResolvedHierarchyBundle:
    """
    Output from the hierarchy resolver component.

    Contains exposures with fully resolved hierarchies:
    - Counterparty hierarchy (for rating inheritance)
    - Facility hierarchy (for CRM inheritance)
    - Lending group aggregation (for retail threshold)

    Attributes:
        exposures: Unified exposure records (facilities, loans, contingents)
                   with hierarchy metadata added
        counterparty_lookup: Resolved counterparty information
        lending_group_totals: Aggregated exposures by lending group
        collateral: Collateral with beneficiary hierarchy resolved (optional)
        collateral_links: M:N collateral-to-beneficiary linkage, passed through
            unchanged for the CRM stage to consume (optional)
        guarantees: Guarantees with beneficiary hierarchy resolved (optional)
        provisions: Provisions with beneficiary hierarchy resolved (optional)
        model_permissions: Per-model IRB permissions (optional, passed from RawDataBundle)
        specialised_lending: Specialised lending metadata (optional, passed from RawDataBundle)
        hierarchy_errors: Any errors encountered during resolution
    """

    exposures: pl.LazyFrame
    counterparty_lookup: CounterpartyLookup
    lending_group_totals: pl.LazyFrame
    collateral: pl.LazyFrame | None = None
    collateral_links: pl.LazyFrame | None = None
    guarantees: pl.LazyFrame | None = None
    provisions: pl.LazyFrame | None = None
    equity_exposures: pl.LazyFrame | None = None
    ciu_holdings: pl.LazyFrame | None = None
    specialised_lending: pl.LazyFrame | None = None
    model_permissions: pl.LazyFrame | None = None
    # Per-exposure resolved securitisation lookup emitted by the
    # SecuritisationAllocator stage. One row per (exposure_reference,
    # exposure_type) carrying residual_pct, pool_allocations struct list,
    # and audit metadata. Joined onto the unified exposures frame so the
    # columns ride downstream to the aggregator.
    securitisation_audit: pl.LazyFrame | None = None
    hierarchy_errors: list[CalculationError] = field(default_factory=list)

    def __post_init__(self) -> None:
        _validate_sealed_frames(self)


@dataclass(frozen=True)
class ClassifiedExposuresBundle:
    """
    Output from the classifier component.

    Contains all exposures classified by exposure class and approach on a
    single unified frame. Downstream consumers (CRM, the calculators' branch
    split) filter on the ``approach`` column — there are no approach-split
    frame fields.

    Attributes:
        all_exposures: All exposures with classification metadata
        equity_exposures: Equity exposures (SA only under Basel 3.1)
        collateral: Collateral data for CRM processing (passed through)
        collateral_links: M:N collateral-to-beneficiary linkage (passed through)
        guarantees: Guarantee data for CRM processing (passed through)
        provisions: Provision data for CRM processing (passed through)
        counterparty_lookup: Counterparty data for guarantor risk weights
        model_permissions: Per-model IRB permissions, passed through from
            ResolvedHierarchyBundle (optional). The CRM stage reads them to route a
            guarantee as a direct exposure to the guarantor would be routed
            (PS1/26 Appendix 1 Part 3; P1.397)
        classification_audit: Audit trail of classification decisions
        classification_errors: Any errors during classification
    """

    all_exposures: pl.LazyFrame
    equity_exposures: pl.LazyFrame | None = None
    ciu_holdings: pl.LazyFrame | None = None
    collateral: pl.LazyFrame | None = None
    collateral_links: pl.LazyFrame | None = None
    guarantees: pl.LazyFrame | None = None
    provisions: pl.LazyFrame | None = None
    counterparty_lookup: CounterpartyLookup | None = None
    model_permissions: pl.LazyFrame | None = None
    classification_audit: pl.LazyFrame | None = None
    # Pass-through of the resolved securitisation lookup from
    # ResolvedHierarchyBundle. Untouched by the classifier.
    securitisation_audit: pl.LazyFrame | None = None
    classification_errors: list[CalculationError] = field(default_factory=list)

    def __post_init__(self) -> None:
        _validate_sealed_frames(self)


@dataclass(frozen=True)
class CRMAdjustedBundle:
    """
    Output from the CRM processor component.

    Contains exposures with credit risk mitigation applied:
    - Collateral effects (haircuts, allocation)
    - Guarantee effects (substitution)
    - Provision effects (SCRA/GCRA)

    EAD and LGD values are adjusted based on CRM. All exposures travel on
    the single unified frame; the calculators' branch split filters on the
    ``approach`` column. The per-exposure CRM audit projection is sunk to
    the opt-in audit cache (``crm_audit.parquet``), not carried as a field.

    Attributes:
        exposures: Exposures with CRM-adjusted EAD and LGD (unified frame)
        equity_exposures: Equity exposures (passed through, no CRM)
        collateral_allocation: How collateral was allocated to exposures
        collateral_link_allocation: How each finite collateral item was split
            across its linked beneficiaries (one row per resolved
            collateral_reference / beneficiary slice). None when no
            collateral_links table was supplied. See CRR Art. 230-231.
        crm_errors: Any errors during CRM processing
    """

    exposures: pl.LazyFrame
    equity_exposures: pl.LazyFrame | None = None
    ciu_holdings: pl.LazyFrame | None = None
    collateral_allocation: pl.LazyFrame | None = None
    collateral_link_allocation: pl.LazyFrame | None = None
    # Audit trail emitted by the RealEstateSplitter stage. One row per
    # original exposure that was split, with parent EAD, secured/residual
    # split, effective threshold, target class, and triggering regime.
    re_split_audit: pl.LazyFrame | None = None
    # Pass-through of the resolved securitisation lookup originally emitted
    # by the SecuritisationAllocator stage. Carried downstream so the
    # aggregator can derive the per-pool summary and per-parent
    # reconciliation views.
    securitisation_audit: pl.LazyFrame | None = None
    crm_errors: list[CalculationError] = field(default_factory=list)

    def __post_init__(self) -> None:
        _validate_sealed_frames(self)


@dataclass(frozen=True)
class TradeBundle:
    """
    Trade-level input for SA-CCR.

    Holds the per-derivative-trade LazyFrame consumed by the CCR
    calculator stage. One row per OTC derivative or long-settlement
    transaction; SFTs flow through the same bundle with the
    schema-level ``risk_type`` discriminator (P8.5 extends
    ``VALID_RISK_TYPES_INPUT`` with ``CCR_DERIVATIVE`` and
    ``CCR_SFT``).

    The row schema is enforced by ``TRADE_SCHEMA`` in
    ``rwa_calc.data.schemas`` (added in P8.5). Required columns:
    ``trade_id``, ``netting_set_id``, ``asset_class``,
    ``transaction_type``, ``notional``, ``currency``,
    ``maturity_date``, ``start_date``, ``delta``, ``is_long``,
    ``mtm_value``. Optional: ``underlying_reference``,
    ``option_strike``, ``payment_leg_index_id``,
    ``notional_leg2``, ``currency_leg2`` (FX second leg),
    and the P8.33 equity / credit / commodity columns
    ``market_price``, ``number_of_units`` (Art. 279b(1)(c)
    adjusted notional inputs), ``reference_entity``
    (Art. 277(2)(c)-(d) single-name LEI / index ticker),
    ``commodity_type`` (Art. 277(3)(b) 5-bucket partition —
    one of ``ELECTRICITY`` / ``OIL_GAS`` / ``METALS`` /
    ``AGRICULTURAL`` / ``OTHER``), and ``is_index``
    (Art. 280a / 280b single-name vs index discriminator).

    References:
    - CRR Art. 272 (definitions)
    - PRA Rulebook CCR (CRR) Part Art. 277(3), 279a-c, 280
    - BCBS CRE52.30-52.43, CRE52.45, CRE52.60-52.67
    """

    trades: pl.LazyFrame
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class NettingSetBundle:
    """
    Netting-set-level input for SA-CCR.

    Holds the per-netting-set LazyFrame keyed by ``netting_set_id``.
    Carries the legal-enforceability flag (CRR Art. 295-297) and
    the denormalised margin-agreement parameters consumed by the
    Replacement Cost formula (CRR Art. 275). For the first batch
    (CCR-A1) every netting set is single-trade, unmargined, and
    legally enforceable; the threshold / MTA / NICA / MPOR columns
    are null but schema-present so margined Replacement Cost (P8.11)
    and margined Maturity Factor (P8.14) can read them without
    schema change.

    Row schema enforced by ``NETTING_SET_SCHEMA`` in
    ``rwa_calc.data.schemas`` (added in P8.5).

    References:
    - CRR Art. 272(4) (netting set), 272(7) (margin agreement),
      272(9) (margin period of risk)
    - CRR Art. 295, 296, 297 (recognition of contractual netting)
    - PRA Rulebook CCR (CRR) Part Art. 275(1)-(2), 279c
    - BCBS CRE52.10-52.18, CRE52.51-52
    """

    netting_sets: pl.LazyFrame
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class MarginAgreementBundle:
    """
    Margin-agreement-level input for SA-CCR.

    Holds the per-margin-agreement LazyFrame. Separate from
    ``NettingSetBundle`` so a single ISDA CSA covering multiple
    netting sets can be represented without denormalisation.
    For CCR-A1 this bundle's LazyFrame is empty (zero rows,
    schema present) — the four denormalised columns on
    ``NettingSetBundle`` cover the single-netting-set case.

    Row schema enforced by ``MARGIN_AGREEMENT_SCHEMA`` in
    ``rwa_calc.data.schemas`` (added in P8.5).

    References:
    - CRR Art. 272(7) (margin agreement)
    - PRA Rulebook CCR (CRR) Part Art. 275(2), 285(5)
    - BCBS CRE52.17, CRE52.51
    """

    margin_agreements: pl.LazyFrame
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class CCRCollateralBundle:
    """
    CCR-specific collateral input for SA-CCR.

    Holds collateral keyed by ``netting_set_id``, which is
    structurally different from ``RawDataBundle.collateral``
    (which is keyed by ``beneficiary_type`` / ``beneficiary_reference``
    against the SA / IRB exposure model). Kept separate so the
    existing collateral-resolution pipeline is untouched.
    Haircut lookup reuses the supervisory haircut tables in
    ``engine/crm/`` (CRR Art. 224); no duplicate table.

    Row schema enforced by ``CCR_COLLATERAL_SCHEMA`` in
    ``rwa_calc.data.schemas`` (added in P8.5).

    References:
    - CRR Art. 275(1)-(2) (net collateral C in RC formula)
    - CRR Art. 224 (supervisory haircuts)
    - CRR Art. 285(3a)-(c) (segregated initial margin)
    """

    ccr_collateral: pl.LazyFrame
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class FailedTradesBundle:
    """
    Failed-trade (settlement-risk) input for CRR Title V (Art. 378-380).

    Holds the per-failed-settlement LazyFrame consumed by the
    ``engine/ccr/failed_trades.py`` calculator. One row per failed DvP
    settlement or non-DvP free-delivery transaction, discriminated by
    the schema-level ``settlement_type`` field
    (``"dvp"`` vs ``"non_dvp_free_delivery"``).

    Row schema enforced by ``FAILED_TRADE_SCHEMA`` in
    ``rwa_calc.data.schemas`` (added in P8.24).

    References:
    - CRR Art. 378 + Table 1 (DvP multiplier ladder)
    - CRR Art. 379(1) + Table 2 (non-DvP free-delivery exposure)
    - CRR Art. 379(2)-(3), Art. 380 (electives — schema reserves
      the flags; engine currently treats them as no-op false)
    """

    failed_trades: pl.LazyFrame
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class RawCCRBundle:
    """
    Aggregate CCR input bundle — composes the four P8.1 leaf bundles.

    Structurally analogous to ``RawDataBundle``: a frozen composite of
    the per-domain input frames plus a bundle-level ``errors`` list.
    Held as an optional field on ``RawDataBundle`` so firms without
    derivative or SFT books continue to construct valid pipelines —
    the CCR stage (P8.20) no-ops when ``raw.ccr is None``.

    Composition mirrors the CRR Chapter 6 input model:
    - ``trades``: per-derivative-trade rows (CRR Art. 271(1), 272(2))
    - ``netting_sets``: per-netting-set rows (CRR Art. 272(4))
    - ``margin_agreements``: per-CSA rows (CRR Art. 272(7))
    - ``ccr_collateral``: netting-set-keyed collateral (CRR Art. 275(1))
    - ``failed_trades``: optional failed-settlement rows (Art. 378-380)
    - ``default_fund_contributions``: optional CCP default-fund
      contribution rows (Art. 308-309)

    Each leaf bundle's LazyFrame may be empty (zero rows, schema
    present) when the firm has no instances of that domain — e.g.
    unmargined single-trade netting sets in CCR-A1 produce an empty
    ``margin_agreements`` frame. Optionality lives one level up at
    ``RawDataBundle.ccr``, not inside this bundle.

    ``failed_trades`` is itself optional: firms without any failed
    settlements leave it as ``None`` and the failed-trade calculator is
    skipped entirely. Backward-compatible with all existing CCR-bundle
    constructions (P8.5 onwards).

    Attributes:
        trades: Trade-level inputs for SA-CCR
        netting_sets: Netting-set-level inputs for SA-CCR
        margin_agreements: Margin-agreement (CSA) inputs for SA-CCR
        ccr_collateral: Netting-set-keyed collateral inputs
        failed_trades: Optional failed-settlement inputs (Art. 378-380)
        default_fund_contributions: Optional CCP default-fund contribution
            inputs (Art. 308-309). One row per clearing-member contribution
            (``DF_CONTRIBUTION_SCHEMA``); ``None`` when the firm has no
            default-fund contributions and the DFC sub-stage is skipped.
        errors: Bundle-level wiring errors (e.g. missing leaf file,
            cross-leaf consistency failures). Row-level data-quality
            errors live on the individual leaf bundles.

    References:
    - CRR Art. 271 (scope of CCR — derivatives, repos, SFTs,
      long-settlement, margin lending)
    - CRR Art. 272(4) (netting set), 272(7) (margin agreement),
      272(9) (margin period of risk)
    - CRR Art. 378-380 (settlement risk — failed trades)
    - CRR Art. 308-309 (CCP default-fund contributions)
    """

    trades: TradeBundle
    netting_sets: NettingSetBundle
    margin_agreements: MarginAgreementBundle
    ccr_collateral: CCRCollateralBundle
    failed_trades: FailedTradesBundle | None = None
    default_fund_contributions: pl.LazyFrame | None = None
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class SftTradeBundle:
    """
    Trade-level input for the SFT FCCM EAD method.

    Holds the per-SFT-trade LazyFrame consumed by the SFT stage
    (SFT/FCCM separation Phase 5). One row per securities financing
    transaction (repo / reverse repo / securities lending). The
    netting-set counterparty is denormalised onto the trade row —
    FCCM's current scope is single-trade, single-counterparty netting
    sets (CRR Art. 220(1)(a)), so no separate SFT netting-set table is
    needed.

    Row schema enforced by ``SFT_TRADE_SCHEMA`` in
    ``rwa_calc.data.schemas`` (added in SFT/FCCM separation Phase 2).
    The frame is sealed via the standard loader seal path
    (``SFT_TABLE_EDGES`` / ``seal_lenient``) and branded
    ``raw_sft_trades``, validated by ``__post_init__``.

    References:
    - CRR Art. 220(1)(a) (single-counterparty SFT scope)
    - CRR Art. 223(5) (E* = max(0, E·(1+HE) − CVA·(1−HC−HFX)))
    - CRR Art. 271(2) (SFT EAD via FCCM, not SA-CCR Art. 274)
    """

    sft_trades: pl.LazyFrame
    errors: list[CalculationError] = field(default_factory=list)

    def __post_init__(self) -> None:
        _validate_sealed_frames(self)


@dataclass(frozen=True)
class SftCollateralBundle:
    """
    Netting-set-keyed collateral input for the SFT FCCM EAD method.

    Holds collateral received against an SFT, keyed by
    ``netting_set_id`` — a genuinely different grain (0..n securities
    per netting set) from the trade frame, so it stays a separate leaf
    bundle. Feeds the ``CVA·(1−HC−HFX)`` collateral term of the FCCM
    E* formula (CRR Art. 223(5)).

    Row schema enforced by ``SFT_COLLATERAL_SCHEMA`` in
    ``rwa_calc.data.schemas`` (a lean subset of ``CCR_COLLATERAL_SCHEMA``).
    The frame is sealed via the standard loader seal path
    (``SFT_TABLE_EDGES`` / ``seal_lenient``) and branded
    ``raw_sft_collateral``, validated by ``__post_init__``.

    References:
    - CRR Art. 223(5) (collateral CVA term in E*)
    - CRR Art. 224 (supervisory haircuts HC / HFX)
    """

    sft_collateral: pl.LazyFrame
    errors: list[CalculationError] = field(default_factory=list)

    def __post_init__(self) -> None:
        _validate_sealed_frames(self)


@dataclass(frozen=True)
class RawSFTBundle:
    """
    Aggregate SFT (FCCM) input bundle — composes the SFT leaf bundles.

    Structurally analogous to ``RawCCRBundle``: a frozen composite of the
    per-domain SFT input frames plus a bundle-level ``errors`` list. Held
    as an optional field on ``RawDataBundle.sft`` so firms without an SFT
    book continue to construct valid pipelines — the SFT stage no-ops when
    ``raw.sft is None`` (SFT/FCCM separation Phase 5).

    Composition mirrors the FCCM input model (CRR Art. 220-223):
    - ``trades``: per-SFT-trade rows with the denormalised netting-set
      counterparty (CRR Art. 220(1)(a), 223(5))
    - ``collateral``: OPTIONAL netting-set-keyed collateral. An
      uncollateralised SFT (the common case, e.g. CCR-A11) carries no
      collateral, so this is ``None`` — unlike ``RawCCRBundle`` whose four
      leaf bundles are all mandatory frames. Collateral appears only when
      securities are posted (CCR-A12).

    Optionality lives one level up at ``RawDataBundle.sft`` (the whole SFT
    book is absent) AND on ``collateral`` here (the book exists but is
    uncollateralised).

    Attributes:
        trades: Trade-level FCCM inputs (mandatory once an SFT book exists)
        collateral: Optional netting-set-keyed collateral inputs; ``None``
            for an uncollateralised SFT
        errors: Bundle-level wiring errors (e.g. missing leaf file).
            Row-level data-quality errors live on the leaf bundles.

    References:
    - CRR Art. 220(1)(a) (single-counterparty SFT / master-netting-set scope)
    - CRR Art. 223(5) (FCCM E* formula)
    - CRR Art. 271(2) (SFT EAD via FCCM)
    """

    trades: SftTradeBundle
    collateral: SftCollateralBundle | None = None
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class EquityResultBundle:
    """
    Output from the Equity calculator component.

    Contains equity exposure RWA calculations under either:
    - Article 133 (Standardised Approach)
    - Article 155 (IRB Simple Risk Weight)

    Attributes:
        results: Equity calculation results with risk weights and RWA
        calculation_audit: Detailed calculation breakdown
        approach: The equity approach used (EquityApproach.SA or EquityApproach.IRB_SIMPLE)
        errors: Any errors during equity calculation
    """

    results: pl.LazyFrame
    calculation_audit: pl.LazyFrame | None = None
    approach: EquityApproach = EquityApproach.SA
    errors: list[CalculationError] = field(default_factory=list)

    def __post_init__(self) -> None:
        _validate_sealed_frames(self)


@dataclass(frozen=True)
class ELPortfolioSummary:
    """
    Portfolio-level expected loss summary with T2 credit cap.

    Aggregates per-exposure EL shortfall/excess into portfolio totals
    and applies the T2 credit cap per CRR Art. 62(d).

    Key responsibilities:
    - Sum per-exposure EL, provisions, AVAs, other own funds reductions,
      shortfall, and excess
    - Compute T2 credit cap (0.6% of IRB RWA per CRR Art. 62(d))
    - Compute T2 credit (min of total excess and cap)
    - Compute CET1 deduction (100% of shortfall per Art. 36(1)(d), Art. 159)
    - Apply Art. 159(3) two-branch rule: when non-defaulted EL exceeds
      non-defaulted provisions AND defaulted provisions exceed defaulted
      EL simultaneously, shortfall and excess are computed separately
      for each pool — defaulted excess cannot offset non-defaulted shortfall

    Pool B per Art. 159(1) includes:
    (a) General credit risk adjustments (GCRA)
    (b) Specific credit risk adjustments (SCRA) for non-defaulted
    (c) Additional value adjustments (AVAs per Art. 34)
    (d) Other own funds reductions

    References:
    - CRR Art. 62(d): T2 credit cap for EL excess
    - CRR Art. 158: EL shortfall deduction
    - CRR Art. 159(1): Pool B composition
    - CRR Art. 159(3): Two-branch no-cross-offset rule
    - CRR Art. 34, Art. 105: Additional value adjustments

    Attributes:
        total_expected_loss: Art. 159(1) 'A' + 'C' — sum of expected loss across all
            IRB and slotting exposures, after any PS1/26 Art. 158(6A) post-model
            increase (``el_after_adjustment`` where carried)
        total_provisions_allocated: Sum of provisions allocated to IRB exposures
        total_ava_amount: Sum of AVAs (Art. 34) allocated to IRB exposures
        total_other_own_funds_reductions: Sum of other own funds reductions
        total_pool_b: Total Pool B (provisions + AVA + other own funds reductions)
        total_el_shortfall: Effective shortfall after Art. 159(3) rule
        total_el_excess: Effective excess after Art. 159(3) rule
        total_irb_rwa: Total IRB RWA (denominator for T2 cap)
        t2_credit_cap: 0.6% of total IRB RWA
        t2_credit: min(total_el_excess, t2_credit_cap) — addable to T2 capital
        cet1_deduction: 100% of total_el_shortfall — deducted from CET1 (Art. 36(1)(d))
        t2_deduction: Always zero — no T2 deduction for shortfall (kept for API stability)
        non_defaulted_el_shortfall: Shortfall from non-defaulted exposures only
        non_defaulted_el_excess: Excess from non-defaulted exposures only
        defaulted_el_shortfall: Shortfall from defaulted exposures only
        defaulted_el_excess: Excess from defaulted exposures only
        art_159_3_applies: True when two-branch condition is triggered
    """

    total_expected_loss: Decimal
    total_provisions_allocated: Decimal
    total_el_shortfall: Decimal
    total_el_excess: Decimal
    total_irb_rwa: Decimal
    t2_credit_cap: Decimal
    t2_credit: Decimal
    cet1_deduction: Decimal
    t2_deduction: Decimal
    non_defaulted_el_shortfall: Decimal = Decimal("0")
    non_defaulted_el_excess: Decimal = Decimal("0")
    defaulted_el_shortfall: Decimal = Decimal("0")
    defaulted_el_excess: Decimal = Decimal("0")
    art_159_3_applies: bool = False
    total_ava_amount: Decimal = Decimal("0")
    total_other_own_funds_reductions: Decimal = Decimal("0")
    total_pool_b: Decimal = Decimal("0")


@dataclass(frozen=True)
class OutputFloorSummary:
    """
    Portfolio-level output floor summary (Basel 3.1).

    The output floor is applied at portfolio level per PRA PS1/26 Art. 92
    para 2A: TREA = max(U-TREA, x * S-TREA + OF-ADJ). Both legs are taken over
    the whole priced book (paras 3 / 3A, "all the business activities"): every
    row's own RWEA is in U-TREA, every row's standardised RWEA in S-TREA — a
    modelled row's ``sa_rwa``, a standardised or equity row's own RWEA — and the
    BA-CVA RWEA is in both (para 3(d), x 12.5). When the floor binds, the
    shortfall is distributed pro-rata across floor-eligible exposures (IRB +
    slotting + CCR-via-SA) by each one's SA-equivalent RWA; standardised and
    equity rows keep their own RWEA (the recorded allocation choice; the article
    is silent on it).

    Scope: the engine prices the credit-risk book and BA-CVA only, so these are
    Art. 92's aggregates over those components, not the entity's whole TREA
    (market, operational and settlement risk outside the ledger are not priced).

    OF-ADJ = 12.5 * (IRB_T2 - IRB_CET1 - GCRA + SA_T2) reconciles the
    different provision treatments between IRB (EL shortfall/excess) and SA
    (general credit risk adjustments) so the floor comparison is like-for-like.

    Attributes:
        u_trea: U-TREA (Art. 92(3)) — Σ own RWEA over the whole ledger + ``cva_rwa``
        s_trea: S-TREA (Art. 92(3A)) — Σ standardised RWEA over the whole ledger
            + ``cva_rwa``
        floor_pct: Floor percentage applied (e.g. 0.725 for 72.5%)
        floor_threshold: x * s_trea + of_adj — the minimum acceptable TREA
        shortfall: max(0, floor_threshold - u_trea) — add-on when floor binds
        portfolio_floor_binding: True when the portfolio floor binds
        floored_modelled_rwa: the floor-eligible (modelled) rows' own RWEA plus
            the shortfall they carry — modelled-only post-floor RWA. Excludes
            SA and equity rows.
        total_rwa_post_floor: post-floor credit-risk RWEA, Σ ``rwa_final`` over
            the ledger = floored_modelled_rwa + sa_rwa_total + equity_rwa_total.
            Excludes the CVA RWEA, which is a separate scalar; with it,
            ``total_rwa_post_floor + cva_rwa == max(u_trea, floor_threshold)``.
        of_adj: Output Floor Adjustment per Art. 92 para 2A
        irb_t2_credit: Art. 62(d) IRB T2 credit (capped at 0.6% of IRB RWA)
        irb_cet1_deduction: Art. 36(1)(d) + Art. 40 CET1 deductions
        gcra_amount: General credit risk adjustments, capped at 1.25% of the
            paragraph-3A risk-weighted exposure amounts (the whole book's credit
            and CCR RWEA at its standardised value, Art. 378 DvP lines excluded)
        sa_t2_credit: Art. 62(c) SA T2 credit
        sa_rwa_total: Sum of ``rwa_final`` across standardised rows — every row
            that is neither floor-eligible nor equity
        equity_rwa_total: Sum of ``rwa_final`` across equity rows in the portfolio
        cva_rwa: The BA-CVA RWEA that entered both legs of the max (0.0 when the
            firm has no BA-CVA charge)
        facility_share_metric_used: Which assignment decided every facility
            share's allocation — ``"own_approach"`` (assignment A, or the firm
            election) or ``"sa_equivalent"`` (the floored branch). ``None`` when
            the portfolio holds no facility share. Under CRR there is no
            ``OutputFloorSummary`` at all, so the audit frame's per-candidate
            ``metric_used`` is the only place this is observable there.
        facility_share_trea_alternative: ``total_rwa_post_floor`` of the OTHER
            assignment. Under the floor-aware default the allocation can flip
            with the floor state, with the Art. 92(5) phase-in step and between
            reporting scopes; that is a designed consequence, but it may never be
            silent, and this is what the flip is read against. ``None`` when only
            one assignment was evaluated.

    References:
    - PRA PS1/26 Art. 92 para 2A, 3, 3A, 4
    - CRE99.1-8: Output floor (Basel 3.1)
    """

    u_trea: float
    s_trea: float
    floor_pct: float
    floor_threshold: float
    shortfall: float
    portfolio_floor_binding: bool
    floored_modelled_rwa: float
    of_adj: float = 0.0
    irb_t2_credit: float = 0.0
    irb_cet1_deduction: float = 0.0
    gcra_amount: float = 0.0
    sa_t2_credit: float = 0.0
    sa_rwa_total: float = 0.0
    equity_rwa_total: float = 0.0
    total_rwa_post_floor: float = 0.0
    cva_rwa: float = 0.0
    facility_share_metric_used: str | None = None
    facility_share_trea_alternative: float | None = None


@dataclass(frozen=True)
class AggregatedResultBundle:
    """
    Final aggregated output from the output aggregator.

    Combines SA and IRB results with output floor application
    and supporting factor adjustments.

    Attributes:
        results: Final RWA results with all adjustments
        sa_results: Original SA results (for floor comparison)
        irb_results: Original IRB results (before floor)
        slotting_results: Original slotting results
        equity_results: Equity calculation results
        floor_impact: Output floor impact analysis (per-exposure)
        output_floor_summary: Portfolio-level output floor summary
        supporting_factor_impact: Supporting factor impact (CRR only)
        summary_by_class: RWA summarised by exposure class
        summary_by_approach: RWA summarised by approach
        summary_by_class_method: RWA summarised by (exposure class, methodology),
            where methodology is STD / FIRB / AIRB (retail A-IRB folded in) /
            SLOTTING / EQUITY. Reconciles cell-for-cell with summary_by_class when
            summed over methods within a class.
        el_summary: Portfolio-level EL summary with T2 credit cap (IRB only)
        securitisation_summary: Per-pool EAD/RWA summary derived from each
            row's ``securitisation_pool_allocations`` (phase 1: placeholder
            RWA = standard RWA × allocation_pct; SEC-SA/SEC-IRBA out of
            scope). Null when no securitisation allocations were supplied.
        securitisation_audit: Per-exposure reconciliation showing the parent
            EAD, residual portion, sum of pool slices, and any validation
            status flags from the allocator stage (CRR Art. 244-246).
        rwa_ccr_default_fund: Bundle-level roll-up of CCP default-fund
            contribution RWEA (sum of ``rwa_final`` over the synthetic
            ``risk_type == "CCR_DEFAULT_FUND"`` rows; CRR Art. 308/309).
            ``None`` when the portfolio carries no default-fund contributions.
        ead_ccr_total: Portfolio-level roll-up of counterparty-credit-risk
            exposure value (sum of ``ead_final`` over the synthetic
            ``ccr__``-prefixed rows; CRR Art. 274(2) SA-CCR EAD =
            alpha x (RC + PFE)). ``None`` when the portfolio carries no CCR
            derivative / SFT exposures.
        rwa_ccr_default: Portfolio-level roll-up of non-QCCP CCR default-risk
            RWA (sum of ``rwa_final`` over ``ccr__`` rows that are NOT QCCP
            trade-leg rows; CRR Art. 107(2)(a) SA RW on the SA-CCR EAD).
            ``None`` when no non-QCCP CCR exposures are present.
        rwa_ccr_qccp_trade: Portfolio-level roll-up of QCCP trade-leg RWA (sum
            of ``rwa_final`` over ``ccr__`` rows weighted at the 2% / 4% QCCP
            risk weight; CRR Art. 306(1)/(4)). ``None`` when no QCCP trade-leg
            exposures are present.
        failed_trades_rwa: Portfolio-level roll-up of settlement / failed-trade
            RWA (sum of ``rwa_final`` over the synthetic
            ``risk_type == "SETTLEMENT_FAILED_TRADE"`` rows; CRR Art. 378-380,
            Art. 92(3)(ca) own-funds x 12.5). ``None`` when no failed trades
            are present.
        cva_rwa: Portfolio-level BA-CVA risk-weighted exposure amount
            (RWEA_CVA = DS_BA-CVA x K_reduced x 12.5; PS1/26 CVA Part 4.2-4.4).
            ``None`` when no CVA counterparties were supplied or the regime is
            CRR (the CVA stage is a Basel-3.1-only no-op otherwise).
        cva_method: BA-CVA variant label — ``"BA-CVA"`` whenever a non-None
            ``cva_rwa`` is produced (both the reduced and full sub-cases carry
            the same label; the reduced-vs-full distinction lives on
            ``cva_hedges_recognised``). ``None`` when CVA is out of scope
            (PS1/26 CVA Part Ch.4).
        cva_hedges_recognised: ``True`` when at least one eligible CVA hedge fed
            the full-K path (PS1/26 CVA Part 4.5), ``False`` for the reduced
            path. ``None`` when CVA is out of scope.
        facility_share_resolution: Per-candidate audit frame for the
            facility-share allocation — one row per priced member of each shared
            facility, carrying its own-approach RWA, its SA-equivalent, its
            floored-branch contribution, both ranks, the winner flag and the
            metric that decided the group. It is the ONLY place an attribution
            flip under the floor-aware metric is visible, and it doubles as a
            per-facility allocation sensitivity table. ``None`` when the
            portfolio holds no facility share, which is most of them — an empty
            frame would not distinguish "no share in this book" from "a share the
            resolver failed to record".
        errors: All errors accumulated throughout pipeline
    """

    results: pl.LazyFrame
    sa_results: pl.LazyFrame | None = None
    irb_results: pl.LazyFrame | None = None
    slotting_results: pl.LazyFrame | None = None
    equity_results: pl.LazyFrame | None = None
    floor_impact: pl.LazyFrame | None = None
    output_floor_summary: OutputFloorSummary | None = None
    supporting_factor_impact: pl.LazyFrame | None = None
    summary_by_class: pl.LazyFrame | None = None
    summary_by_approach: pl.LazyFrame | None = None
    summary_by_class_method: pl.LazyFrame | None = None
    el_summary: ELPortfolioSummary | None = None
    securitisation_summary: pl.LazyFrame | None = None
    securitisation_audit: pl.LazyFrame | None = None
    rwa_ccr_default_fund: float | Decimal | None = None
    ead_ccr_total: float | None = None
    rwa_ccr_default: float | None = None
    rwa_ccr_qccp_trade: float | None = None
    failed_trades_rwa: float | None = None
    cva_rwa: float | None = None
    cva_method: str | None = None
    cva_hedges_recognised: bool | None = None
    facility_share_resolution: pl.LazyFrame | None = None
    errors: list[CalculationError] = field(default_factory=list)

    def __post_init__(self) -> None:
        _validate_sealed_frames(self)


# =============================================================================
# HELPER FUNCTIONS FOR BUNDLE CREATION
# =============================================================================


@dataclass(frozen=True)
class ComparisonBundle:
    """
    Output from a labelled two-run comparison (M3.1).

    Holds two labelled runs' pipeline results side by side (the classic case is
    CRR vs Basel 3.1, but any two rulepack-identified runs work — e.g.
    election-vs-election or regime-vs-amended), plus pre-computed delta LazyFrames
    for impact analysis.

    Why: During the Basel 3.1 transition period, firms must run frameworks in
    parallel to understand capital impact; the same machinery also compares two
    elections of one regime or a regime against an amended pack. This bundle
    provides the joined results needed for M3.2 capital impact analysis and M3.3
    transitional floor schedule modelling.

    Attributes:
        baseline_results: Full pipeline output for the baseline run
        variant_results: Full pipeline output for the variant run
        exposure_deltas: Per-exposure comparison (variant vs baseline RWA, risk
            weights, EAD); numeric columns carry the run labels as suffixes
        summary_by_class: Delta RWA aggregated by exposure class
        summary_by_approach: Delta RWA aggregated by calculation approach
        baseline_label: Label / column-suffix for the baseline run (e.g. "crr")
        variant_label: Label / column-suffix for the variant run (e.g. "b31")
        errors: Combined errors from both pipeline runs
    """

    baseline_results: AggregatedResultBundle
    variant_results: AggregatedResultBundle
    exposure_deltas: pl.LazyFrame
    summary_by_class: pl.LazyFrame
    summary_by_approach: pl.LazyFrame
    baseline_label: str = "baseline"
    variant_label: str = "variant"
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class TransitionalScheduleBundle:
    """
    Output from transitional floor schedule modelling (M3.3).

    Runs the same portfolio through Basel 3.1 for each transitional year
    (2027-2032) to show how the output floor progressively tightens.

    Why: PRA PS1/26 phases in the output floor from 50% (2027) to 72.5%
    (2032+). Firms need to model the year-by-year capital trajectory to
    plan for the increasing floor bite. This bundle provides the timeline
    data needed for capital planning and M3.4 Marimo visualisation.

    Timeline columns:
        reporting_date: The as-of date for each year
        year: Calendar year (2027-2032)
        floor_percentage: Output floor percentage for that year
        total_rwa_pre_floor: Total IRB RWA before floor application
        total_rwa_post_floor: Total RWA after floor (final regulatory RWA)
        total_floor_impact: Additional RWA from the floor binding
        floor_binding_count: Number of exposures where floor binds
        total_irb_exposure_count: Total IRB exposures in portfolio
        total_ead: Total EAD across all exposures
        total_sa_rwa: Total SA-equivalent RWA (floor benchmark)

    Attributes:
        timeline: Year-by-year floor impact summary
        yearly_results: Full pipeline results for each transitional year
        errors: Combined errors from all pipeline runs
    """

    timeline: pl.LazyFrame
    yearly_results: dict[int, AggregatedResultBundle] = field(default_factory=dict)
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class CapitalImpactBundle:
    """
    Output from capital impact analysis (M3.2).

    Decomposes the RWA delta between CRR and Basel 3.1 into attributable
    regulatory drivers using a sequential waterfall methodology:

    1. Scaling factor removal — CRR applies 1.06x to IRB RWA; Basel 3.1 removes it
    2. Supporting factor removal — CRR applies SME/infrastructure factors; Basel 3.1 removes them
    3. Methodology & parameter changes — residual (PD/LGD floors, SA RW changes, etc.)
    4. Output floor impact — Basel 3.1 floors IRB RWA at X% of SA RWA

    Why: During Basel 3.1 transition, firms need to understand not just
    the total capital impact but WHY RWA changes — which regulatory
    drivers are responsible. This enables targeted capital planning and
    stakeholder communication about transition effects.

    The waterfall is additive: scaling + supporting + floor + methodology = delta_rwa.

    Attributes:
        exposure_attribution: Per-exposure driver attribution
        portfolio_waterfall: Portfolio-level waterfall steps (CRR baseline to B31)
        summary_by_class: Attribution aggregated by exposure class
        summary_by_approach: Attribution aggregated by calculation approach
        errors: Any errors during analysis
    """

    exposure_attribution: pl.LazyFrame
    portfolio_waterfall: pl.LazyFrame
    summary_by_class: pl.LazyFrame
    summary_by_approach: pl.LazyFrame
    errors: list[CalculationError] = field(default_factory=list)


@dataclass(frozen=True)
class ReconciliationBundle:
    """
    Output from parallel-run reconciliation (legacy calculator vs this one).

    Reconciles our per-exposure results against an external legacy calculator's
    output, component by component (EAD, RWA, risk weight, PD, LGD, CCF, exposure
    class, ...). Unlike ``ComparisonBundle`` (CRR vs Basel 3.1, same engine), the
    other side here is an opaque external file mapped onto our canonical
    components via a ``LegacyColumnMapping`` and joined on a composite/custom key.

    Why: firms migrating to this calculator run it in parallel with their existing
    engine and must demonstrate where the two agree and, where they diverge, by how
    much and why — so a break can be triaged to a data fix or an engine fix.

    The frames are layered high-level → forensic:
    - ``totals_tie_out`` / ``summary_by_component``: headline agreement.
    - ``class_allocation`` / ``class_allocation_by_method``: portfolio EAD/RWA by risk
      class (and, when the approach is mapped, by methodology within it), ours vs legacy
      — the asset-class allocation comfort view (independent of the per-key join).
    - ``summary_by_bucket`` / ``summary_by_exposure_class`` / ``summary_by_approach``:
      where breaks concentrate.
    - ``breaks_detail``: long-format worklist of every break, ranked by materiality.
    - ``component_reconciliation``: per-key forensic row carrying legacy vs our value
      per component, the bucket, our explain columns (why) and input columns (drivers).

    Attributes:
        component_reconciliation: Per-key wide frame — legacy_<c>/our_<c>/<c>_bucket
            for each mapped component, plus our explain/input columns and row_bucket.
        summary_by_component: Per component — counts per bucket, summed absolute
            delta, and break rate (the headline "which components agree").
        class_allocation: Per risk class — sum(ours) vs sum(legacy) EAD/RWA and
            deltas, so a class our engine allocates differently to the legacy one
            shows as offsetting deltas. Empty when class/EAD/RWA are unmapped.
        class_allocation_by_method: The same allocation split by methodology
            (STD/FIRB/AIRB/SLOTTING/EQUITY) within each class — COREP reports each
            asset class per method, and a class the two engines allocate to different
            approaches nets to zero at class level. Two-sided (unlike
            ``summary_by_class_method``): both dimensions are post-guarantee, and
            summing a class's methods reproduces its ``class_allocation`` row. Empty
            unless the ``approach`` component is mapped — that mapping is what gives
            the legacy side a method to split on.
        summary_by_bucket: Row-level bucket counts.
        summary_by_exposure_class: Break counts/sums grouped by our exposure class.
        summary_by_approach: Break counts/sums grouped by our approach.
        summary_by_class_method: Break counts/sums grouped by (our exposure class,
            methodology STD/FIRB/AIRB/SLOTTING/EQUITY) — the our-side class×method
            segmentation. Summing ``n_total`` over methods within a class ties to
            ``summary_by_exposure_class`` (method is a pure partition). Our-side
            only: the legacy side carries no approach to split on.
        breaks_detail: Long-format worklist (one row per key×component break),
            sorted by materiality.
        totals_tie_out: Per additive component — sum(legacy) vs sum(ours), delta, pct.
        errors: Accumulated reconciliation data-quality errors/warnings.
    """

    component_reconciliation: pl.LazyFrame
    summary_by_component: pl.LazyFrame
    class_allocation: pl.LazyFrame
    class_allocation_by_method: pl.LazyFrame
    summary_by_bucket: pl.LazyFrame
    summary_by_exposure_class: pl.LazyFrame
    summary_by_approach: pl.LazyFrame
    summary_by_class_method: pl.LazyFrame
    breaks_detail: pl.LazyFrame
    totals_tie_out: pl.LazyFrame
    errors: list[CalculationError] = field(default_factory=list)


# =============================================================================
# HELPER FUNCTIONS FOR BUNDLE CREATION
# =============================================================================


def create_empty_raw_data_bundle() -> RawDataBundle:
    """
    Create an empty RawDataBundle for testing.

    Returns a bundle whose required tables are empty, schema-complete,
    SEALED frames from the loader edge contracts.
    """
    from rwa_calc.contracts.edges import RAW_TABLE_EDGES

    return RawDataBundle(
        facilities=RAW_TABLE_EDGES["facilities"].empty_frame(),
        loans=RAW_TABLE_EDGES["loans"].empty_frame(),
        counterparties=RAW_TABLE_EDGES["counterparties"].empty_frame(),
        facility_mappings=RAW_TABLE_EDGES["facility_mappings"].empty_frame(),
        lending_mappings=RAW_TABLE_EDGES["lending_mappings"].empty_frame(),
        org_mappings=None,
        contingents=None,
        collateral=None,
        collateral_links=None,
        guarantees=None,
        provisions=None,
        ratings=None,
        fx_rates=None,
        securitisation_allocations=None,
    )


def create_empty_counterparty_lookup() -> CounterpartyLookup:
    """Create an empty CounterpartyLookup for testing.

    Every frame is an empty, schema-complete, SEALED frame from its
    cp_lookup_* edge contract.
    """
    from rwa_calc.contracts.edges import CP_LOOKUP_EDGES

    return CounterpartyLookup(
        counterparties=CP_LOOKUP_EDGES["counterparties"].empty_frame(),
        parent_mappings=CP_LOOKUP_EDGES["parent_mappings"].empty_frame(),
        ultimate_parent_mappings=CP_LOOKUP_EDGES["ultimate_parent_mappings"].empty_frame(),
        rating_inheritance=CP_LOOKUP_EDGES["rating_inheritance"].empty_frame(),
    )


def create_empty_resolved_hierarchy_bundle() -> ResolvedHierarchyBundle:
    """Create an empty ResolvedHierarchyBundle for testing.

    The exposures frame is an empty, schema-complete, SEALED frame from
    the hierarchy_exit edge contract.
    """
    import polars as pl

    from rwa_calc.contracts.edges import HIERARCHY_EXIT_EDGE

    return ResolvedHierarchyBundle(
        exposures=HIERARCHY_EXIT_EDGE.empty_frame(),
        counterparty_lookup=create_empty_counterparty_lookup(),
        lending_group_totals=pl.LazyFrame(),
        collateral=None,
        guarantees=None,
        provisions=None,
    )


def create_empty_classified_bundle() -> ClassifiedExposuresBundle:
    """Create an empty ClassifiedExposuresBundle for testing.

    The exposures frame is an empty, schema-complete, SEALED frame from
    the classifier_exit edge contract.
    """
    from rwa_calc.contracts.edges import CLASSIFIER_EXIT_EDGE

    return ClassifiedExposuresBundle(all_exposures=CLASSIFIER_EXIT_EDGE.empty_frame())


def create_empty_crm_adjusted_bundle() -> CRMAdjustedBundle:
    """Create an empty CRMAdjustedBundle for testing.

    The exposures frame is an empty, schema-complete, SEALED frame from
    the crm_exit edge contract.
    """
    from rwa_calc.contracts.edges import CRM_EXIT_EDGE

    return CRMAdjustedBundle(exposures=CRM_EXIT_EDGE.empty_frame())


def create_empty_reconciliation_bundle() -> ReconciliationBundle:
    """Create an empty ReconciliationBundle for testing."""
    import polars as pl

    return ReconciliationBundle(
        component_reconciliation=pl.LazyFrame(),
        summary_by_component=pl.LazyFrame(),
        class_allocation=pl.LazyFrame(),
        class_allocation_by_method=pl.LazyFrame(),
        summary_by_bucket=pl.LazyFrame(),
        summary_by_exposure_class=pl.LazyFrame(),
        summary_by_approach=pl.LazyFrame(),
        summary_by_class_method=pl.LazyFrame(),
        breaks_detail=pl.LazyFrame(),
        totals_tie_out=pl.LazyFrame(),
    )
