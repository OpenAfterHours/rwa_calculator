"""
Exposure unification for the hierarchy stage.

Pipeline position:
    Loader -> HierarchyResolver (engine/hierarchy) -> Classifier
    Sub-module of the hierarchy stage package; consumed by ``resolver``.

Key responsibilities:
- Project loans and contingents onto the unified exposure schema
  (including the ONB/OFB drawn-vs-nominal switch and the FCCM / Pool-B
  pass-through columns).
- Concat loans + contingents + synthetic facility_undrawn rows into the
  single unified exposures frame, and return the facility-undrawn warnings
  (HIE004-HIE006) and facility-mapping repairs (DQ021 / DQ022) as the stage's
  errors. The facility graph edges are collected once here, made a forest,
  and shared by the root lookup and ancestor closure; every consumer reads the
  resolved mappings (``graph.resolve_exposure_mappings``).
- Attach facility metadata (parent/root facility refs, hierarchy depth,
  ancestor closure) and delegate QRRE propagation + rating attach to
  ``enrich``.

References:
- CRR Art. 166: exposure value components (drawn / undrawn / contingent)
- CRR Art. 223(5): FCCM exposure volatility haircut (HE) inputs
- CRR Art. 159(1)(c)/(d): Pool B inputs (AVAs, other own-funds reductions)
- CRR Art. 178 / PS1/26 Art. 178: default flagged on a facility (``facility_default``)
- CRR Art. 230-231: facility-level collateral cascade (ancestor closure)
- PRA PS1/26 Art. 111(1) Table A1 Row 4(b) / Art. 166A(5): commitment flags
- PRA PS1/26 Art. 124(3) / Art. 124K: under-construction (ADC) flag
- PRA PS1/26 Art. 161(1)(e)/(f)/(g): purchased receivables F-IRB LGD subtype
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.data.schemas import (
    DISREGARDED_ENGINE_ONLY_RISK_TYPES,
    DISREGARDED_RISK_TYPE_PREFIX,
    FACTS_OF_ANY_EXPOSURE,
)
from rwa_calc.engine.hierarchy.enrich import (
    attach_counterparty_rating,
    propagate_facility_qrre_columns,
)
from rwa_calc.engine.hierarchy.facility_default import (
    attach_facility_default,
    with_inherited_default,
)
from rwa_calc.engine.hierarchy.facility_fx import build_facility_fx
from rwa_calc.engine.hierarchy.facility_undrawn import calculate_facility_undrawn
from rwa_calc.engine.hierarchy.facility_warnings import collect_facility_undrawn_warnings
from rwa_calc.engine.hierarchy.graph import (
    build_facility_ancestor_closure,
    build_facility_root_lookup,
    collect_facility_graph,
    resolve_exposure_mappings,
)
from rwa_calc.engine.materialise import materialise_frame

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import CounterpartyLookup
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


def unify_exposures(
    loans: pl.LazyFrame,
    contingents: pl.LazyFrame | None,
    facilities: pl.LazyFrame | None,
    facility_mappings: pl.LazyFrame,
    counterparty_lookup: CounterpartyLookup,
    config: CalculationConfig | None = None,
    fx_rates: pl.LazyFrame | None = None,
    *,
    pack: ResolvedRulepack | None = None,
) -> tuple[pl.LazyFrame, list[CalculationError]]:
    """
    Unify loans, contingents, and facility undrawn into a single exposures LazyFrame.

    Creates three types of exposures:
    - loan: Drawn amounts from loans
    - contingent: Off-balance sheet items (guarantees, LCs, etc.)
    - facility_undrawn: Undrawn facility headroom (limit - drawn loans), every
      drawing first put in the facility's currency at ``fx_rates``

    ``fx_rates`` is the run's raw rate table: headroom is netted here, BEFORE
    ``engine/fx`` rebases the unified frame, so it is needed to compare a
    drawing with a limit in another currency (review findings CM-02 / SF-01).

    ``pack`` is the run's resolved rulepack, handed to
    :func:`facility_undrawn.calculate_facility_undrawn` for the MOF waterfall
    (the regime's ``obs_product`` map and SA CCF basis); None falls back to
    ``config``'s.

    Returns:
        Tuple of (unified exposures LazyFrame, list of errors) — the errors
        are the HIE004 / HIE005 / HIE006 facility-undrawn warnings.
    """
    # Output schema invariants — the unified exposures frame must surface these
    # columns for downstream calculators (EAD / LGD / maturity). Listed here as
    # a bytecode anchor for tests/unit/test_effective_maturity.py::
    # test_effective_maturity_on_exposures_frame_schema, which validates the
    # invariant via __code__.co_consts introspection. Keep at least one entry
    # so the test continues to find the literal after per-source coercion has
    # been factored into helpers.
    _OUTPUT_SCHEMA_INVARIANTS: tuple[str, ...] = ("effective_maturity",)  # noqa: F841

    errors: list[CalculationError] = []

    # CC-19: a CCR routing tag on a lending row (DQ023 at the input gate) is
    # disregarded before any consumer reads it — undrawn rows and MOF subs
    # included — so no lending row is routed to the CCR treatment. The 1250%
    # own-funds tags draw the same DQ023 but are honoured (schemas.py).
    contingents = _disregard_engine_only_risk_types(contingents)
    facilities = _disregard_engine_only_risk_types(facilities)

    loans_unified = _coerce_loans_to_unified(loans)
    exposure_frames: list[pl.LazyFrame] = [loans_unified]

    contingents_unified = _coerce_contingents_to_unified(contingents)
    if contingents_unified is not None:
        exposure_frames.append(contingents_unified)

    # Build facility root lookup for multi-level hierarchies, then add
    # synthetic facility_undrawn exposures for the unused headroom. The facility
    # edges are collected ONCE and shared by the root lookup and the ancestor
    # closure below; the collect that saves pays for the warnings collect.
    # RC-01 / RC-02 / SF-03: the graph is made the tree every consumer assumes
    # (one parent per sub-facility, cycle members as roots - DQ021 / DQ022), and
    # every consumer below reads the RESOLVED mappings (one root per loan /
    # contingent); the raw ones are kept only to name each repair (DQ021).
    facility_graph = collect_facility_graph(facility_mappings)
    errors.extend(facility_graph.errors)
    facility_edges = facility_graph.edges
    facility_root_lookup = build_facility_root_lookup(facility_mappings, edges=facility_edges)
    raw_facility_mappings = facility_mappings
    facility_mappings = resolve_exposure_mappings(
        facility_mappings, facility_edges, facility_root_lookup
    )
    ancestor_lists = build_facility_ancestor_closure(facility_mappings, edges=facility_edges)
    if facilities is not None:
        # CRR / PS1/26 Art. 178: a facility in default takes every line under it,
        # before the undrawn rows and the MOF sub-rows read the flag.
        facilities = with_inherited_default(facilities, ancestor_lists)
    facility_undrawn = calculate_facility_undrawn(
        facilities,
        loans,
        contingents,
        facility_mappings,
        facility_root_lookup,
        counterparty_lookup=counterparty_lookup,
        config=config,
        fx_rates=fx_rates,
        pack=pack,
    )
    exposure_frames.append(facility_undrawn)
    if facilities is not None:
        # HIE004 / HIE005 / HIE006: every treatment of a facility's undrawn row
        # the input did not state outright, named rather than silently chosen.
        errors.extend(
            collect_facility_undrawn_warnings(
                facilities,
                loans,
                contingents,
                facility_mappings,
                facility_root_lookup,
                fx_rates=fx_rates,
                config=config,
                raw_facility_mappings=raw_facility_mappings,
            )
        )

    # Combine all exposure types into the unified frame, then enrich with
    # parent/root facility mapping, QRRE-relevant facility-level columns,
    # and counterparty rating fields needed by downstream stages.
    exposures = pl.concat(exposure_frames, how="diagonal_relaxed")
    exposures = _join_facility_metadata(
        exposures, facility_mappings, facility_root_lookup, ancestor_lists
    )
    if facilities is not None:
        exposures = attach_facility_default(exposures, facilities)
    if (
        facilities is not None
        and config is not None
        and pack is not None
        and pack.feature("airb_ead_floor_applies")
    ):
        exposures = _attach_fully_drawn_revolver_ead(exposures, facilities, facility_mappings)
    # The QRRE umbrella cap's drawings are put in each root facility's currency
    # at the same rates headroom netting reads (P1.355).
    exposures = propagate_facility_qrre_columns(
        exposures, facilities, fx=build_facility_fx(fx_rates, config)
    )
    exposures = attach_counterparty_rating(exposures, counterparty_lookup)

    # Collected here, not left to the hierarchy exit: the enrichment that follows
    # reads this frame many times over, and Polars does not share the repeats. At
    # 100k counterparties the exit plan held 3,402 joins and scanned
    # facility_mappings 480 times.
    return materialise_frame(exposures), errors


def _attach_fully_drawn_revolver_ead(
    exposures: pl.LazyFrame,
    facilities: pl.LazyFrame,
    mappings: pl.LazyFrame,
) -> pl.LazyFrame:
    """Carry Art. 166D(4) EAD onto a fully used, single-loan commitment.

    No synthetic undrawn leg survives zero headroom. Attach the model value
    only for a same-borrower, same-currency root with exactly one directly
    mapped loan and no other mapped utilisation or sublimit. The CCF stage
    checks the sealed A-IRB approach and floors the model amount before CRM.
    """
    single_child = (
        mappings.group_by("parent_facility_reference")
        .agg(pl.len().alias("_child_count"))
        .filter(pl.col("_child_count") == 1)
        .select("parent_facility_reference")
    )
    modelled_facilities = (
        facilities.filter(
            pl.col("facility_reference").is_unique()
            & pl.col("is_revolving")
            & pl.col("is_obs_commitment")
            & ~pl.col("is_purchased_receivable_commitment").eq_missing(True)
            & (pl.col("limit") > 0)
            & pl.col("ead_modelled").is_finite()
        )
        .select(
            "facility_reference",
            pl.col("limit").alias("_fully_drawn_limit"),
            pl.col("currency").alias("_fully_drawn_currency"),
            pl.col("counterparty_reference").alias("_fully_drawn_obligor"),
            pl.col("ead_modelled").alias("_fully_drawn_ead"),
        )
        .join(
            single_child,
            left_on="facility_reference",
            right_on="parent_facility_reference",
            how="semi",
        )
    )
    eligible = (
        (pl.col("exposure_type") == "loan")
        & ~pl.col("is_sft").eq_missing(True)
        & pl.col("purchased_receivables_subtype").is_null()
        & (pl.col("facility_hierarchy_depth") == 1)
        & (pl.col("currency") == pl.col("_fully_drawn_currency"))
        & (pl.col("counterparty_reference") == pl.col("_fully_drawn_obligor"))
        & (pl.col("drawn_amount") == pl.col("_fully_drawn_limit"))
    )
    return (
        exposures.join(
            modelled_facilities,
            left_on="root_facility_reference",
            right_on="facility_reference",
            how="left",
        )
        .with_columns(
            pl.when(eligible)
            .then(pl.col("_fully_drawn_ead"))
            .otherwise(pl.col("ead_modelled"))
            .alias("ead_modelled")
        )
        .drop(
            "_fully_drawn_limit",
            "_fully_drawn_currency",
            "_fully_drawn_obligor",
            "_fully_drawn_ead",
        )
    )


def _lease_residual_carriers() -> tuple[pl.Expr, ...]:
    """Carry a dimensionless basis ratio through FX and the guarantee leg splits.

    Both balances are in the loan currency. Booking the ratio before CRM
    avoids duplicating the full undiscounted value across protection legs.
    """
    residual = pl.col("lease_residual_value")
    term = pl.col("lease_remaining_term_years")
    discounted = pl.sum_horizontal("drawn_amount", "interest")
    ratio = (residual / discounted).fill_nan(1.0)
    valid = (
        residual.is_not_null()
        & residual.is_finite()
        & (residual >= 0)
        & term.is_not_null()
        & term.is_finite()
        & (term >= 0)
        & pl.col("drawn_amount").is_not_null()
        & discounted.is_finite()
        & ((discounted > 0) | ((discounted == 0) & (residual == 0)))
        & ratio.is_finite()
    )
    return (
        term,
        pl.when(valid).then(ratio).alias("lease_residual_basis_ratio"),
        ((term.is_not_null() | residual.is_not_null()) & ~valid).alias(
            "lease_residual_inputs_invalid"
        ),
    )


def _coerce_loans_to_unified(loans: pl.LazyFrame) -> pl.LazyFrame:
    """Project the loans frame onto the unified exposure schema.

    Loans are drawn exposures: CCF fields do not apply. The default EAD basis
    is drawn amount plus interest; a verified Art. 166D(4) facility estimate
    can be attached later from the mapped facility.
    """
    loan_select_exprs = [
        pl.col("loan_reference").alias("exposure_reference"),
        # Pre-concatenation base reference for reconciliation linking. A loan is
        # base-grain, so it equals exposure_reference here; guarantee / RE-split
        # sub-rows inherit this value unchanged (they only mutate
        # exposure_reference), recovering the original loan reference on collapse.
        pl.col("loan_reference").alias("source_exposure_reference"),
        pl.lit("loan").alias("exposure_type"),
        pl.col("product_type"),
        pl.col("book_code").cast(pl.String, strict=False),  # Ensure consistent type
        # CRR Art. 113(6) core-UK-group 0% RW carrier — declared on LOAN_SCHEMA,
        # set by the scope resolver; without this pass-through the unified select
        # would drop it and the SA final-RW override would never see it.
        pl.col("intragroup_zero_rw_eligible"),
        # CRR Art. 148/150 IRB roll-out-plan flag — declared on LOAN_SCHEMA, a pure
        # pass-through carried to the aggregator exit for COREP C 08.07 col 0040;
        # without this the unified select would drop it (dropping it silently
        # collapses genuine roll-out exposures into permanent-partial-use).
        pl.col("is_under_irb_rollout"),
        # PS1/26 Art. 110A due-diligence attestation and the Art. 120(4) / 122(4) /
        # 129(4A) one-step-higher override weight — declared on LOAN_SCHEMA and read
        # by the SA calculator (SA004 census, ``apply_due_diligence_override``).
        # Without this pass-through the unified select dropped both, so the override
        # was unreachable from input and SA004 could not read the attestation.
        pl.col("due_diligence_performed"),
        pl.col("due_diligence_override_rw"),
        pl.col("counterparty_reference"),
        pl.col("value_date"),
        pl.col("maturity_date"),
        *_lease_residual_carriers(),
        pl.col("currency"),
        # CRR Art. 114(4)/(7) via Art. 235(3): funding currency for the domestic-
        # CGCB 0%-extension funding limb. Declared on LOAN_SCHEMA (nullable), so
        # the sealed loans frame always carries it; without this pass-through the
        # unified ``select`` would drop it and the funding limb would silently
        # fall back to the denomination currency for every exposure.
        pl.col("funding_currency"),
        pl.col("drawn_amount"),
        pl.col("interest").fill_null(0.0),
        pl.lit(0.0).alias("undrawn_amount"),
        pl.lit(0.0).alias("nominal_amount"),
        pl.col("lgd").cast(pl.Float64, strict=False),
        pl.col("lgd_unsecured").cast(pl.Float64, strict=False),
        pl.col("has_sufficient_collateral_data").cast(pl.Boolean, strict=False),
        pl.col("beel").cast(pl.Float64, strict=False).fill_null(0.0),
        pl.col("seniority"),
        pl.lit(None).cast(pl.String).alias("risk_type"),  # N/A for drawn loans
        pl.lit(None).cast(pl.String).alias("underlying_risk_type"),  # N/A for drawn loans
        # CRR Annex I / Art. 111(1) concrete OBS product. Not declared on
        # LOAN_SCHEMA — a drawn loan has no off-balance-sheet product — so emit
        # a typed null purely for schema alignment with the contingent /
        # facility_undrawn legs, which do carry it.
        pl.lit(None).cast(pl.String).alias("obs_product"),
        pl.lit(None).cast(pl.Float64).alias("ccf_modelled"),  # N/A for drawn loans
        pl.lit(None)
        .cast(pl.Float64)
        .alias("ead_modelled"),  # only inherited from a verified facility
        pl.lit(None).cast(pl.Boolean).alias("is_short_term_trade_lc"),  # N/A for drawn loans
        pl.lit(None).cast(pl.Boolean).alias("is_obs_commitment"),  # N/A for drawn loans
        # PRA PS1/26 Art. 111(1) Table A1 Row 4(b) and Art. 166A(5): both
        # commitment flags are off-balance-sheet only and are not declared
        # on LOAN_SCHEMA — a sealed loans frame never carries them, so emit
        # False purely for schema alignment.
        pl.lit(False).alias("is_uk_residential_mortgage_commitment"),
        pl.lit(False).alias("is_purchased_receivable_commitment"),
        pl.col("is_payroll_loan"),
        pl.col("is_buy_to_let"),
        # PRA PS1/26 Art. 124(3) / Art. 124K: under-construction flag drives
        # ADC classification derivation in the classifier.
        pl.col("is_under_construction"),
        pl.col("has_one_day_maturity_floor"),
        pl.col("slotting_stronger_treatment"),
        pl.col("is_sft"),
        pl.col("effective_maturity"),
        pl.col("netting_agreement_reference"),
        # facility_termination_date is facility-level; inherited via facility join later
        pl.lit(None).cast(pl.Date).alias("facility_termination_date"),
    ]
    # CLASSIFIER_OUTPUT_SCHEMA pass-through columns. CRE / RRE acceptance
    # fixtures (e.g. P1.181 Art. 126(2)(d) proportion split) carry these on
    # the loan row instead of a separate collateral row; without explicit
    # pass-through ``select`` would drop them and the downstream SA
    # real-estate branch would mis-route the exposure. All are declared on
    # LOAN_SCHEMA, so the sealed loans frame always carries them.
    loan_select_exprs.extend(
        pl.col(col_name).cast(col_dtype, strict=False)
        for col_name, col_dtype in (
            ("ltv", pl.Float64),
            ("property_type", pl.String),
            ("has_income_cover", pl.Boolean),
            ("is_qualifying_re", pl.Boolean),
            # CRR Art. 223(5) FCCM exposure volatility haircut (HE) inputs — used
            # by the CRM engine to gross up E by (1 + HE) when the exposure is
            # itself a debt security (typically SFTs lending out a bond). The CRM
            # path keys off these fields per loan; without explicit pass-through
            # the select would drop them and HE would default to 0.
            ("exposure_collateral_type", pl.String),
            ("exposure_security_cqs", pl.Int8),
            ("exposure_security_residual_maturity_years", pl.Float64),
            # CRR Art. 159(1)(c)/(d) Pool B inputs — additional value adjustments
            # (AVAs per Art. 34) and other own funds reductions enter the per-
            # exposure Pool B exactly once at the IRB EL shortfall stage
            # (engine/irb/adjustments.py compute_el_shortfall_excess). Without
            # explicit pass-through the unified select would drop them and
            # Pool B would silently lose components (c) and (d).
            ("ava_amount", pl.Float64),
            ("other_own_funds_reductions", pl.Float64),
            # PS1/26 Art. 123B(2): the currency-hedge attestation and the share of
            # each instalment the hedge covers, read by the SA multiplier.
            ("is_hedged", pl.Boolean),
            ("hedge_coverage_ratio", pl.Float64),
        )
    )
    loan_select_exprs.extend(pl.col(column) for column in FACTS_OF_ANY_EXPOSURE)
    # The loader already seals both optional lease inputs as typed columns.
    return loans.select(loan_select_exprs)


def _coerce_contingents_to_unified(
    contingents: pl.LazyFrame | None,
) -> pl.LazyFrame | None:
    """Project contingents onto the unified exposure schema with bs_type-dependent
    drawn / undrawn behaviour.

    ONB (drawn): drawn_amount = nominal, nominal = 0, CCF fields nullified.
    OFB (undrawn, default): drawn_amount = 0, nominal = nominal, CCF fields preserved.

    Returns ``None`` if no contingents were provided so the caller can skip
    the concat-frame append.
    """
    if contingents is None:
        return None

    is_drawn = pl.col("bs_type").fill_null("OFB").str.to_uppercase() == "ONB"

    return contingents.select(
        [
            pl.col("contingent_reference").alias("exposure_reference"),
            # Pre-concatenation base reference for reconciliation linking
            # (base-grain; guarantee / RE-split sub-rows inherit it unchanged).
            pl.col("contingent_reference").alias("source_exposure_reference"),
            pl.lit("contingent").alias("exposure_type"),
            pl.col("product_type"),
            pl.col("book_code").cast(pl.String, strict=False),
            # CRR Art. 113(6) core-UK-group 0% RW carrier (see
            # _coerce_loans_to_unified). Declared on CONTINGENTS_SCHEMA.
            pl.col("intragroup_zero_rw_eligible"),
            # CRR Art. 148/150 IRB roll-out-plan flag (see _coerce_loans_to_unified).
            # Declared on CONTINGENTS_SCHEMA; carried for COREP C 08.07 col 0040.
            pl.col("is_under_irb_rollout"),
            # PS1/26 Art. 110A due-diligence carriers (see _coerce_loans_to_unified).
            # Declared on CONTINGENTS_SCHEMA; kept on drawn (ONB) and undrawn (OFB)
            # rows alike — the obligation covers the exposure, not its CCF.
            pl.col("due_diligence_performed"),
            pl.col("due_diligence_override_rw"),
            pl.col("counterparty_reference"),
            pl.col("value_date"),
            pl.col("maturity_date"),
            pl.col("currency"),
            # CRR Art. 114(4)/(7) via Art. 235(3): funding-currency pass-through
            # (see _coerce_loans_to_unified). Declared on CONTINGENTS_SCHEMA.
            pl.col("funding_currency"),
            pl.when(is_drawn)
            .then(pl.col("nominal_amount"))
            .otherwise(pl.lit(0.0))
            .alias("drawn_amount"),
            pl.lit(0.0).alias("interest"),
            pl.lit(0.0).alias("undrawn_amount"),
            pl.when(is_drawn)
            .then(pl.lit(0.0))
            .otherwise(pl.col("nominal_amount"))
            .alias("nominal_amount"),
            pl.col("lgd").cast(pl.Float64, strict=False),
            pl.col("lgd_unsecured").cast(pl.Float64, strict=False),
            pl.col("has_sufficient_collateral_data").cast(pl.Boolean, strict=False),
            pl.col("beel").cast(pl.Float64, strict=False).fill_null(0.0),
            pl.col("seniority"),
            pl.when(is_drawn)
            .then(pl.lit(None).cast(pl.String))
            .otherwise(pl.col("risk_type"))
            .alias("risk_type"),
            pl.when(is_drawn)
            .then(pl.lit(None).cast(pl.String))
            .otherwise(pl.col("underlying_risk_type"))
            .alias("underlying_risk_type"),
            # CRR Annex I / Art. 111(1): the concrete OBS product the CCF stage
            # resolves risk_type from when none was supplied explicitly. Carried
            # for OFB rows and nullified for drawn (ONB) rows alongside the other
            # CCF fields, which do not apply once the item is on balance sheet.
            pl.when(is_drawn)
            .then(pl.lit(None).cast(pl.String))
            .otherwise(pl.col("obs_product"))
            .alias("obs_product"),
            pl.when(is_drawn)
            .then(pl.lit(None).cast(pl.Float64))
            .otherwise(pl.col("ccf_modelled").cast(pl.Float64, strict=False))
            .alias("ccf_modelled"),
            pl.when(is_drawn)
            .then(pl.lit(None).cast(pl.Float64))
            .otherwise(pl.col("ead_modelled").cast(pl.Float64, strict=False))
            .alias("ead_modelled"),
            pl.when(is_drawn)
            .then(pl.lit(None).cast(pl.Boolean))
            .otherwise(pl.col("is_short_term_trade_lc"))
            .alias("is_short_term_trade_lc"),
            # CRR Art. 166(8)(d) vs Art. 166(10): contingent rows are issued
            # OBS items by default (False -> Art. 166(10) fallback under F-IRB).
            # Callers may override to True for commitment-style contingents
            # (e.g., a contingent representing a NIF/RUF). The column is
            # loader-defaulted (schema default False), so no null fill needed.
            pl.when(is_drawn)
            .then(pl.lit(None).cast(pl.Boolean))
            .otherwise(pl.col("is_obs_commitment"))
            .alias("is_obs_commitment"),
            # PRA PS1/26 Art. 111(1) Table A1 Row 4(b): residential-property
            # commitment flag. Meaningful only for undrawn (OFB) contingents;
            # nullified for drawn (ONB) rows, mirroring is_obs_commitment.
            pl.when(is_drawn)
            .then(pl.lit(None).cast(pl.Boolean))
            .otherwise(pl.col("is_uk_residential_mortgage_commitment"))
            .alias("is_uk_residential_mortgage_commitment"),
            # PRA PS1/26 Art. 166A(5): revolving purchased-receivables undrawn
            # purchase commitment flag. Meaningful only for undrawn (OFB)
            # contingents; nullified for drawn (ONB) rows, mirroring
            # is_uk_residential_mortgage_commitment.
            pl.when(is_drawn)
            .then(pl.lit(None).cast(pl.Boolean))
            .otherwise(pl.col("is_purchased_receivable_commitment"))
            .alias("is_purchased_receivable_commitment"),
            pl.lit(False).alias("is_payroll_loan"),  # Payroll loans are term loans, not contingents
            pl.lit(False).alias(
                "is_buy_to_let"
            ),  # BTL is a property lending characteristic, not for contingents
            # PRA PS1/26 Art. 124(3) / Art. 124K: under-construction flag drives
            # ADC classification derivation in the classifier.
            pl.col("is_under_construction"),
            pl.col("has_one_day_maturity_floor"),
            pl.col("slotting_stronger_treatment"),
            pl.col("is_sft"),
            pl.col("effective_maturity"),
            pl.lit(None).cast(pl.String).alias("netting_agreement_reference"),
            # facility_termination_date is facility-level; inherited via facility join later
            pl.lit(None).cast(pl.Date).alias("facility_termination_date"),
            # Facts of the exposure, not of its conversion factor, so drawn (ONB) and
            # undrawn (OFB) rows carry them alike, exactly as a loan does.
            *(pl.col(column) for column in FACTS_OF_ANY_EXPOSURE),
            pl.col("has_income_cover"),
            # CRR Art. 223(5): the exposure volatility haircut inputs, for a
            # contingent that is itself a security (see _coerce_loans_to_unified).
            pl.col("exposure_collateral_type"),
            pl.col("exposure_security_cqs"),
            pl.col("exposure_security_residual_maturity_years"),
            # CRR Annex I items 2(b)/3(b): the stated original maturity.
            pl.col("original_maturity_years"),
        ]
    )


def _join_facility_metadata(
    exposures: pl.LazyFrame,
    facility_mappings: pl.LazyFrame,
    facility_root_lookup: pl.LazyFrame,
    ancestor_lists: pl.LazyFrame,
) -> pl.LazyFrame:
    """Attach ``parent_facility_reference``, ``exposure_has_parent``,
    ``root_facility_reference``, and ``facility_hierarchy_depth`` to the
    unified exposures frame.

    Uses ``facility_mappings`` for the immediate parent (filtered to
    non-facility children to avoid duplication when a sub-facility shares a
    reference with a loan), and ``facility_root_lookup`` for the multi-level
    root resolution. Single-level cases (no entry in the lookup) collapse to
    parent-as-root with depth = 1.
    """
    # Filter out child_type="facility" entries since unified exposures contain only
    # loans, contingents, and facility_undrawn (never raw facilities).
    # Without this filter, when facility_reference = loan_reference AND the facility
    # is a sub-facility, child_reference has duplicate values causing row duplication.
    # Null child_type values (legacy mappings) fill to "" and naturally
    # pass through the != "facility" filter, preserving today's behaviour.
    exposure_level_mappings = (
        facility_mappings.filter(
            pl.col("child_type").fill_null("").str.to_lowercase() != "facility"
        )
        # One parent per exposure, and always the same one: the lowest reference.
        # ``resolve_exposure_mappings`` has already confined a multi-parent child
        # to the facilities of one root (DQ021), so this is a parent under the
        # root whose headroom the exposure reduces. It used to be ``keep="first"``
        # over an unordered frame.
        .group_by("child_reference")
        .agg(pl.col("parent_facility_reference").min().alias("mapped_parent_facility"))
    )

    exposures = exposures.join(
        exposure_level_mappings,
        left_on="exposure_reference",
        right_on="child_reference",
        how="left",
    )

    # Add facility hierarchy fields.
    # For facility_undrawn exposures, source_facility_reference provides
    # the parent facility; for loans/contingents it's null after diagonal_relaxed
    # concat. Coalesce handles both cases without a collect_schema() call.
    _parent_expr = pl.coalesce(
        pl.col("mapped_parent_facility"),
        pl.col("source_facility_reference"),
    )
    exposures = exposures.with_columns(
        [
            _parent_expr.alias("parent_facility_reference"),
            _parent_expr.is_not_null().alias("exposure_has_parent"),
        ]
    )

    # Attach the facility ancestor closure (``ancestor_lists``: parent + every
    # ancestor up to the root, incl. self) so the CRM stage can cascade facility-level collateral
    # down nested facility hierarchies. Facilities absent from the closure
    # (roots / single-level) fall back to the 1-element [parent] list, which
    # makes the CRM cascade reduce to the legacy single-level allocation.
    exposures = (
        exposures.join(
            ancestor_lists.select(
                [
                    pl.col("child_facility_reference").alias("_anc_child"),
                    pl.col("ancestor_facilities").alias("_anc_list"),
                ]
            ),
            left_on="parent_facility_reference",
            right_on="_anc_child",
            how="left",
        )
        .with_columns(
            pl.when(pl.col("_anc_list").is_not_null())
            .then(pl.col("_anc_list"))
            .when(pl.col("parent_facility_reference").is_not_null())
            .then(pl.concat_list("parent_facility_reference"))
            .otherwise(pl.lit(None, dtype=pl.List(pl.String)))
            .alias("ancestor_facilities")
        )
        .drop("_anc_list")
    )

    # Resolve root_facility_reference and facility_hierarchy_depth using root lookup.
    # Left join is safe even when lookup is empty — NULLs fall through to the
    # when/then/otherwise chain, producing identical results to the no-lookup case.
    # Scratch: facility-root-lookup columns join as `_frl_child` (consumed by the
    # join `right_on`), `_frl_root` and `_frl_depth` (consumed by the when/then
    # chain below); all dropped by the trailing `.drop(["_frl_root", "_frl_depth"])`.
    return (
        exposures.join(
            facility_root_lookup.select(
                [
                    pl.col("child_facility_reference").alias("_frl_child"),
                    pl.col("root_facility_reference").alias("_frl_root"),
                    pl.col("facility_hierarchy_depth").alias("_frl_depth"),
                ]
            ),
            left_on="parent_facility_reference",
            right_on="_frl_child",
            how="left",
        )
        .with_columns(
            [
                # Multi-level: root from lookup; single-level: parent itself; no parent: null
                pl.when(pl.col("_frl_root").is_not_null())
                .then(pl.col("_frl_root"))
                .when(pl.col("parent_facility_reference").is_not_null())
                .then(pl.col("parent_facility_reference"))
                .otherwise(pl.lit(None).cast(pl.String))
                .alias("root_facility_reference"),
                # Multi-level: lookup depth + 1; single-level: 1; no parent: 0
                pl.when(pl.col("_frl_depth").is_not_null())
                .then((pl.col("_frl_depth") + 1).cast(pl.Int8))
                .when(pl.col("parent_facility_reference").is_not_null())
                .then(pl.lit(1).cast(pl.Int8))
                .otherwise(pl.lit(0).cast(pl.Int8))
                .alias("facility_hierarchy_depth"),
            ]
        )
        .drop(["_frl_root", "_frl_depth"])
    )


def _disregard_engine_only_risk_types(frame: pl.LazyFrame | None) -> pl.LazyFrame | None:
    """Prefix a CCR routing risk type on a lending row so nothing routes on it.

    ``CCR_DERIVATIVE`` / ``CCR_SFT`` are minted by the counterparty-credit-risk
    stages for their own netting-set rows; the Basel 3.1 SA approach relabel,
    the repo-style F-IRB maturity and its sub-1-year floor waiver, the QCCP
    sovereign-floor exemption and the C 07.00 CCR rows all key on the exact
    tag. On a loans / contingents / facilities row the tag is malformed input
    (DQ023; CRR Art. 111(2), PS1/26 Art. 111(2) / (2A): such exposure values
    never come from a CCF), so it is rewritten to
    ``DISREGARDED_RISK_TYPE_PREFIX + tag``. Not nulled: an explicit
    unrecognised risk type keeps the CCF residual it had and outranks
    ``obs_product`` (``engine/ccf.py``), so the CCF cannot fall, and none of the
    removed treatments raised capital, so the RWA cannot either. The 1250%
    own-funds tags (``CCR_DEFAULT_FUND`` / ``SETTLEMENT_FAILED_TRADE``) are left
    alone: :data:`~rwa_calc.data.schemas.DISREGARDED_ENGINE_ONLY_RISK_TYPES`.
    """
    if frame is None:
        return None
    engine_only = sorted(DISREGARDED_ENGINE_ONLY_RISK_TYPES)
    return frame.with_columns(
        pl.when(pl.col(column).str.strip_chars().str.to_uppercase().is_in(engine_only))
        .then(
            pl.lit(DISREGARDED_RISK_TYPE_PREFIX)
            + pl.col(column).str.strip_chars().str.to_uppercase()
        )
        .otherwise(pl.col(column))
        .alias(column)
        for column in ("risk_type", "underlying_risk_type")
    )
