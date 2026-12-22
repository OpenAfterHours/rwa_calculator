"""
Art. 201 protection-provider eligibility and guarantor-approach routing.

Pipeline position:
    apply_guarantees (guarantor joins)
        -> assign_guarantor_approach (Art. 107(2) CCP class, routing + Art. 201 gate)
        -> CRMProcessor crm_exit edge
        -> record_ineligible_guarantors (CRM013, then CRM033)

Key responsibilities:
- Book a CCP guarantor in the class Art. 107(2) gives an exposure to it that is
  not a trade exposure: institution for a qualifying CCP, corporate for any other
  (``demote_non_qualifying_ccp_guarantors``)
- Route each guaranteed leg to IRB parameter substitution, SA risk-weight
  substitution, or no substitution (``guarantor_approach``), by the approach the
  run would give a direct exposure to the guarantor, in the classifier's steps:
  its rating model's permission where the run has ``model_permissions``, else
  the class map, keyed on the IRB class the classifier would give that exposure
  (``derive_guarantor_irb_class``), then the classifier's approach restrictions
  (every CCP Standardised; under Basel 3.1 sovereign-likes Standardised and no
  A-IRB for institutions, financial sector entities and large corporates)
- Apply the Art. 201 eligible-provider gate (unrated corporates, non-qualifying
  CCPs among them, and natural persons), clearing the guarantor class and
  approach of a rejected leg so it reverts to the borrower's own basis
- Name every rejected guarantor in one CRM013 warning per leg, and every
  guarantee whose method a model-permission miss decided in a CRM033 roll-up

Kept out of ``guarantees.py``, following ``min_collateralisation.py``: that module
sits at the engine module-size ceiling tracked by ``scripts/arch_check.py``, and
the eligibility gate has no dependency on the split and allocation machinery
there.

References:
    CRR Art. 107(2) / PS1/26 Art. 107(2): an exposure to a CCP that is not a trade
        exposure or a default-fund contribution is an exposure to an institution
        (qualifying CCP) or to a corporate (non-qualifying CCP)
    CRR Art. 201: eligibility of protection providers under all approaches
    CRR Art. 194(5): only an Art. 201 provider is an eligible protection provider
    CRR Art. 108(2): own-LGD (A-IRB) exposures take CRM under Chapter 3 instead
    PS1/26 Credit Risk Mitigation (CRR) Part Art. 201: eligible providers under
        the Risk-Weight Substitution and Parameter Substitution Methods; (2) admits
        internally rated corporates under the Parameter Substitution Method only
    PS1/26 Credit Risk Mitigation (CRR) Part Art. 194(A1)/(6)(c): both substitution
        methods need a provider of a kind listed in Art. 201
    PS1/26 Credit Risk: General Provisions Art. 108(1) and CRM Part Art. 191A(2)(c)
        with Appendix 1 Part 3: no Art. 108(2) route, so an A-IRB exposure's
        unfunded protection is substituted under one of those two methods too; and
        which method an unfunded protection takes (SA / slotting -> Risk-Weight
        Substitution; F-IRB / A-IRB -> by the approach of a comparable direct
        exposure to the provider)
    CRR Art. 143 / 148 / 150: the IRB permission (model-level, with the roll-out and
        permanent-partial-use standardised rows) a direct exposure is routed by
    CRR Art. 147(3)-(4) / PS1/26 Art. 147(3)-(4): the IRB class a direct exposure to
        the provider is keyed on (SME corporate, RGLA / PSE / MDB / international
        organisation re-keying)
    PS1/26 Art. 147A(1)(a): a direct exposure to a sovereign-like entity is Standardised
    CRR Art. 114(4)/(7), Art. 235(3): domestic-currency CGCB guarantor short-circuit
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import (
    ERROR_GUARANTOR_MODEL_PERMISSION_UNMATCHED,
    ERROR_INELIGIBLE_GUARANTOR,
    crm_warning,
)
from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.data.schemas import (
    B31_SOVEREIGN_LIKE_ENTITY_TYPES,
    INSTITUTION_TREATED_RGLA_PSE_ENTITY_TYPES,
    MDB_IO_ENTITY_TYPES,
    NATURAL_PERSON_ENTITY_TYPES,
    RGLA_PSE_ENTITY_TYPES,
)
from rwa_calc.domain.enums import ApproachType, ExposureClass
from rwa_calc.engine.entity_class_maps import entity_type_to_irb_class
from rwa_calc.engine.eu_sovereign import (
    build_domestic_cgcb_guarantor_expr,
    denomination_currency_expr,
    funding_currency_expr,
)
from rwa_calc.engine.materialise import materialise_frame
from rwa_calc.engine.thresholds import regulatory_threshold
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)

#: Scratch column ``apply_guarantees`` joins from rating inheritance: the model id
#: of the guarantor's own internal rating, the key its model-level IRB permission
#: is looked up by (P1.397). Dropped by ``assign_guarantor_approach``.
GUARANTOR_MODEL_ID = "_guarantor_model_id"

#: Scratch columns ``apply_guarantees`` joins from the guarantor's own counterparty
#: row for the classifier's SME and natural-person class tests on a comparable
#: direct exposure to it (P1.397): its consolidated revenue and total assets (the
#: classifier's ``group_size_exprs``) and its ``is_managed_as_retail``. Dropped by
#: ``assign_guarantor_approach``; a frame without them reads as null (not SME,
#: managed as retail).
GUARANTOR_GROUP_REVENUE = "_guarantor_group_revenue"
GUARANTOR_GROUP_ASSETS = "_guarantor_group_assets"
GUARANTOR_MANAGED_AS_RETAIL = "_guarantor_managed_as_retail"

#: Scratch columns ``apply_guarantees`` joins from the guarantor's own counterparty
#: row for the classifier's Basel 3.1 Art. 147A(1)(e) financial-sector test on a
#: comparable direct exposure to it (P1.397): its financial-sector status
#: (``attributes.financial_sector_entity_expr``), its ``apply_fi_scalar`` and, for
#: the large-FSE size test, its OWN total assets (the group figure is
#: ``GUARANTOR_GROUP_ASSETS``), read as the classifier reads an obligor's. Dropped
#: by ``assign_guarantor_approach``, which first settles them into the two
#: carriers ``engine/irb/guarantee.py`` prices the covered part on (P1.503):
#: ``guarantor_is_financial_sector_entity`` and ``guarantor_requires_fi_scalar``.
#: A frame without them reads as not flagged.
GUARANTOR_FSE_FLAG = "_guarantor_fse_flag"
GUARANTOR_APPLY_FI_SCALAR = "_guarantor_apply_fi_scalar"
GUARANTOR_OWN_ASSETS = "_guarantor_own_assets"

#: Every scratch column ``apply_guarantees`` joins for ``assign_guarantor_approach``.
GUARANTOR_DIRECT_EXPOSURE_COLUMNS: tuple[str, ...] = (
    GUARANTOR_MODEL_ID,
    GUARANTOR_GROUP_REVENUE,
    GUARANTOR_GROUP_ASSETS,
    GUARANTOR_MANAGED_AS_RETAIL,
    GUARANTOR_FSE_FLAG,
    GUARANTOR_APPLY_FI_SCALAR,
    GUARANTOR_OWN_ASSETS,
)

#: Scratch column for the processor's CRM033 recorder (stripped by the exit seal):
#: on a guarantee leg whose method a model-permission miss decided, a struct of the
#: classifier's miss cause (``null_model_id`` / ``unmatched_model_id`` /
#: ``filter_rejected``), the guarantor's rating model id and the IRB class the
#: comparable direct exposure was looked up under; null on every other leg.
GUARANTOR_MODEL_PERMISSION_MISS = "_guarantor_model_permission_miss"

#: Scratch column: the IRB class of a comparable direct exposure to the guarantor
#: (:func:`derive_guarantor_irb_class`). Dropped by ``assign_guarantor_approach``.
GUARANTOR_IRB_CLASS = "_guarantor_exposure_class_irb"

#: Scratch columns of the guarantor-permission lookup, dropped before return.
_GUARANTOR_IRB_PERMITTED = "_guarantor_irb_permitted"
_GUARANTOR_AIRB_PERMITTED = "_guarantor_airb_permitted"
_GUARANTOR_FIRB_ROW = "_guarantor_firb_row"
_GUARANTOR_AIRB_ROW = "_guarantor_airb_row"
_GUARANTOR_MISS_CAUSE = "_guarantor_permission_miss_cause"
_LEG_ROW = "_guarantor_leg_row"


@cites("CRR Art. 201")
@cites("CRR Art. 194")
@cites("CRR Art. 108")
@cites("PS1/26, paragraph 201")
@cites("PS1/26, paragraph 194")
@cites("PS1/26, paragraph 191A")
def assign_guarantor_approach(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    *,
    present: list[str] | None = None,
    model_permissions: pl.LazyFrame | None = None,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """
    Determine guarantor approach (IRB / SA) and rating provenance.

    A guarantor is treated under IRB only if:
    1. The beneficiary exposure is itself on FIRB/AIRB (CRR Art. 161 /
       Basel 3.1 CRE22.70-85: parameter substitution applies only to IRB
       beneficiaries; SA beneficiaries always substitute via guarantor's
       SA risk weight regardless of the guarantor's internal rating —
       SLOTTING beneficiaries are deliberately excluded, as PS1/26 Appendix 1
       Part 3 sends them straight to risk-weight substitution, so the
       Art. 201(2) internal-rating eligibility limb does not reach them
       either), AND
    2. The run would treat a direct exposure to the guarantor under F-IRB or
       A-IRB (Appendix 1 Part 3: "Which credit risk approach would the
       institution apply to a comparable direct exposure to the protection
       provider?") — read from the two permission sources the classifier
       routes a direct exposure by: the guarantor's model-level permission
       where the run has ``model_permissions``, else the
       ``config.irb_permissions`` class map (:func:`_join_guarantor_irb_permission`),
       keyed on the IRB class the classifier would give that direct exposure
       (:func:`derive_guarantor_irb_class`: ``corporate_sme`` for an SME-sized
       corporate, the CRR Art. 147(3)-(4) / PS1/26 Art. 147(3) RGLA / PSE /
       MDB / international-organisation classes), then cut back by the
       classifier's own approach restrictions: a CCP is Standardised in both
       regimes, and under Basel 3.1 a sovereign-like entity is Standardised
       (Art. 147A(1)(a)) and an institution, financial sector entity or large
       corporate cannot be A-IRB (Art. 147A(1)(b)/(e)), so an A-IRB-only row
       leaves it Standardised. So the guarantee takes parameter substitution
       where a direct loan to the guarantor in the same run would be
       F-IRB / A-IRB, with two deliberate differences, both tests of the
       exposure rather than of the provider: a direct loan also needs its own
       LGD estimate to be A-IRB (a guarantee does not — either IRB approach
       gives parameter substitution); and the classifier's retail-pool steps
       for an individual (Art. 147(5)) are not rebuilt beyond the
       managed-as-retail test in :func:`derive_guarantor_irb_class`, which is
       moot for eligibility because a natural person is never an eligible
       provider (the NATURAL PERSON limb below), AND
    3. The guarantor has an internal rating (PD) — indicating the firm
       actively rates this counterparty under its IRB model.
    Counterparties with only external ratings (CQS) are treated under SA.

    Where the run has model permissions, a leg on an F-IRB / A-IRB beneficiary
    whose internally rated guarantor no permission row covers (its rating has no
    model id, the model id is in no row, or every row is filtered out) is marked
    for CRM033 (:data:`GUARANTOR_MODEL_PERMISSION_MISS`): the miss, not the rules,
    took parameter substitution away, so the run says so — the classifier's
    CLS006 for the guarantee side.

    CRR/PS1-26 Art. 201 eligibility gate — two limbs, one flag:

    - CORPORATE (Art. 201(1)(g)/(2)): eligible if it has an ECAI credit
      assessment (``guarantor_cqs``), on any route; or if it has an internal
      rating (``guarantor_internal_pd``) AND the leg takes the Parameter
      Substitution Method — the ``irb`` route, conditions 1-3 above (P1.397).
      PS1/26 Art. 201(2) admits internally rated corporates only "for an
      exposure where an institution calculates risk-weighted exposure amounts
      and expected loss amounts using the Parameter Substitution Method", and
      Appendix 1 Part 3 sends an F-IRB / A-IRB exposure whose comparable direct
      exposure to the provider is Standardised to the Risk-Weight Substitution
      Method, where Art. 201(1)(g) asks for an ECAI assessment. CRR
      Art. 201(1)(g)(ii) is read per exposure, as for an SA beneficiary
      (P1.227): a covered part priced at the provider's SA weight is not one
      calculated "under the IRB Approach". So an internal-only corporate is
      declined on an F-IRB or A-IRB beneficiary too, in both regimes, wherever
      the run would not treat a direct exposure to it under IRB: no model
      permission covers its rating's model for the IRB class that direct
      exposure would take (in a run with ``model_permissions``, whatever the
      permission mode), or — in a run without them — that class has no F-IRB /
      A-IRB in the class map.
      Confining the decline to Basel 3.1 would gate
      ``takes_parameter_substitution`` in ``corporate_eligible`` on a cited
      regime ``Feature``.
    - NATURAL PERSON (the guarantor's own ``is_natural_person`` flag, joined as
      ``guarantor_is_natural_person``, OR ``guarantor_entity_type`` in
      ``data.schemas.NATURAL_PERSON_ENTITY_TYPES`` — the classifier's
      ``natural_person_expr`` signal, read on the guarantor rather than the
      obligor): in no limb of Art. 201(1) or (2) in either regime, so never
      eligible — on an SA, slotting or F-IRB beneficiary alike. The flag decides
      whatever the booking: a sole trader booked ``corporate`` / ``company`` /
      ``specialised_lending`` is not one of the "other corporate entities" of
      Art. 201(1)(g)/(2), so neither its CQS nor its internal rating admits it
      (P1.395). A flagged row booked under any other entity type (``sovereign``,
      ``institution``, ``ccp``, ...) is contradictory input and is declined too,
      domestic-CGCB short-circuit included — the conservative reading, surfaced
      by its CRM013. CRR Art. 194(5) and PS1/26 Art. 194(6)(c) make the
      Art. 201 list a precondition for recognising unfunded protection.

      The A-IRB (own-LGD) beneficiary is the pack Feature
      ``airb_ucp_outside_art_201``. Under CRR (on) it is outside the Art. 201
      list: Art. 108(2) routes its CRM to Chapter 3 (Art. 161(3) / 164(2) / 183,
      firm-specified guarantor types), so it keeps parameter substitution, or the
      SA fallback for an unrated guarantor. Under Basel 3.1 (off) it is gated like
      every other beneficiary (P1.394): PS1/26 has no Art. 108(2) route; the
      Appendix 1 Part 3 tree (Art. 191A(2)(c)) gives an A-IRB exposure the
      Risk-Weight or the Parameter Substitution Method, both bound to Art. 201 by
      Art. 194 (A1)/(6)(c). The third branch, the LGD Adjustment Method that admits
      retail guarantors (Art. 183(1)(c)), is open only where the firm would apply
      A-IRB to a comparable direct exposure to the provider (Appendix 1 Part 3; on
      SA it is the Risk-Weight Substitution Method alone, so the guarantee cannot be
      recognised under any Art. 191A method). It acts through the firm's own LGD
      estimate (Art. 161(3) / 164(2)); the engine applies no such adjustment, so a
      firm entitled to and using it reflects the guarantee in its ``lgd`` input.
      Outside Art. 191A, a firm may also reflect the guarantee in an adjusted obligor
      grade (Art. 172(1)(e)(ii), subject to the Art. 160(4)(b) / 163(4)(b) floor of
      a comparable direct exposure to the guarantor) — a PD-side channel the engine
      takes from the firm's own ``pd`` input. The
      leg is flagged ``_guarantor_lgd_adjustment_open`` where the firm would apply
      A-IRB to a comparable direct exposure to the provider, for the CRM013 hint:
      the same lookup as condition 2 above (model-level A-IRB permission where the
      run has ``model_permissions``, else the class map; P1.397).

    A CCP guarantor is first booked in its Art. 107(2) class
    (:func:`demote_non_qualifying_ccp_guarantors`): a qualifying CCP stays
    ``institution`` and is admitted by Art. 201(1)(h); any other CCP becomes
    ``corporate`` and so meets the corporate limb above — eligible with an ECAI
    assessment, and otherwise declined (P1.396). Its internal rating never admits
    it: a direct exposure to a CCP is Standardised, so the guarantee never takes
    parameter substitution (condition 2).

    A rejected guarantor takes guarantor approach ``""`` — on BOTH the SA fallback
    and the IRB branch, since clearing the class alone would leave parameter
    substitution running — and its ``guarantor_exposure_class`` is cleared. Both
    substitution paths price the covered leg with
    ``engine/sa/guarantor_rw.py::build_guarantor_rw_expr``, which prices nothing
    for an empty class (its named-MDB branch, which also reads the entity type,
    requires a class too), so the leg is never beneficially substituted and stays
    on the borrower's own basis: SA risk weight, IRB PD / LGD and the output-floor
    SA-equivalent alike. The leg is flagged on ``_guarantor_ineligible`` for
    :func:`record_ineligible_guarantors` (CRM013). The other listed classes
    (sovereign, RGLA, MDB, international organisation, PSE, institution —
    qualifying CCPs included) are not gated here, except a row flagged a natural
    person (above).
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    irb_beneficiary_approaches = [ApproachType.FIRB.value, ApproachType.AIRB.value]
    schema_names = list(present) if present is not None else exposures.collect_schema().names()
    beneficiary_approach = (
        pl.col("approach").fill_null("") if "approach" in schema_names else pl.lit("")
    )
    beneficiary_is_irb = beneficiary_approach.is_in(irb_beneficiary_approaches)

    exposures = demote_non_qualifying_ccp_guarantors(exposures)
    exposures = derive_guarantor_irb_class(
        exposures, config, pack=resolved_pack, schema_names=schema_names
    )
    exposures = _join_guarantor_irb_permission(
        exposures, config, model_permissions, schema_names=schema_names, pack=resolved_pack
    )
    is_domestic_cgcb_guarantor = _build_domestic_cgcb_flag(schema_names)

    # The Parameter Substitution Method ("irb" route): an IRB beneficiary, a
    # guarantor the run would treat under IRB as a direct exposure, and an
    # internal PD. One predicate for the Art. 201(2) limb and the routing chain,
    # so the two cannot drift (P1.397).
    takes_parameter_substitution = (
        beneficiary_is_irb
        & pl.col(_GUARANTOR_IRB_PERMITTED)
        & pl.col("guarantor_internal_pd").is_not_null()
    )

    # Art. 201 gate. All inputs are non-null booleans (is_not_null / == / is_in
    # on the default-"" class and approach / is_in on the entity type
    # apply_guarantees fills with "" / eq_missing on the nullable natural-person
    # flag and on the permission lookup), so no Kleene-null leaks into the gate. The class column can only
    # ever say "corporate" (never "corporate_sme" — the entity->SA-class map has
    # no such entity_type; SME-ness is derived later). The internal rating
    # counts only where the leg takes parameter substitution (Art. 201(2)).
    is_corporate_guarantor = pl.col("guarantor_exposure_class") == ExposureClass.CORPORATE.value
    corporate_eligible = pl.col("guarantor_cqs").is_not_null() | takes_parameter_substitution
    is_natural_person_guarantor = _is_natural_person_guarantor()
    outside_art_201 = (beneficiary_approach == ApproachType.AIRB.value) & pl.lit(
        resolved_pack.feature("airb_ucp_outside_art_201")
    )
    declined_as_natural_person = is_natural_person_guarantor & outside_art_201.not_()
    guarantor_ineligible = (
        (is_corporate_guarantor & corporate_eligible.not_()) | declined_as_natural_person
    ) & (pl.col("guaranteed_portion") > 0)

    # CRM033: the guarantee's method was decided by a model-permission miss — an
    # IRB beneficiary, an internally rated guarantor a permission row could have
    # put on parameter substitution, and no row covering its rating model. Not on
    # a leg the domestic-CGCB short-circuit or the natural-person decline settles
    # whatever the rows say, nor on an unmapped guarantor (no substitution at all).
    model_permission_miss = (
        beneficiary_is_irb
        & pl.col("guarantor_internal_pd").is_not_null()
        & pl.col(_GUARANTOR_MISS_CAUSE).is_not_null()
        & (pl.col("guarantor_exposure_class") != "")
        & is_domestic_cgcb_guarantor.not_()
        & declined_as_natural_person.not_()
        & (pl.col("guaranteed_portion") > 0)
    )

    return exposures.with_columns(
        # A flagged CGCB is contradictory input; declined like any natural person.
        pl.when(is_domestic_cgcb_guarantor & guarantor_ineligible.not_())
        .then(pl.lit("sa"))
        .when(takes_parameter_substitution & guarantor_ineligible.not_())
        .then(pl.lit("irb"))
        # SA fallback — gated: an ineligible guarantor takes "" (the existing
        # no-substitution value) rather than "sa".
        .when((pl.col("guarantor_exposure_class") != "") & guarantor_ineligible.not_())
        .then(pl.lit("sa"))
        .otherwise(pl.lit(""))
        .alias("guarantor_approach"),
        # Audit: track whether guarantor approach was derived from internal or
        # external rating (spec output field per CRR Art. 153(3) / Art. 233A).
        pl.when(pl.col("guarantor_internal_pd").is_not_null())
        .then(pl.lit("internal"))
        .when(pl.col("guarantor_cqs").is_not_null())
        .then(pl.lit("external"))
        .otherwise(pl.lit(None).cast(pl.String))
        .alias("guarantor_rating_type"),
        # Explicit revert (Art. 201): clear the guarantor class for an ineligible
        # guarantor so ``build_guarantor_rw_expr`` returns null -> non-beneficial
        # -> the covered leg reverts to the borrower's own basis. Mirrors the
        # existing unmapped-guarantor (class "") no-substitution path. This holds
        # only because every branch of that chain requires a non-empty class;
        # pinned per entity type by the P1.395 unit and pipeline tests.
        pl.when(guarantor_ineligible)
        .then(pl.lit(""))
        .otherwise(pl.col("guarantor_exposure_class"))
        .alias("guarantor_exposure_class"),
        # P1.503: what a direct exposure to the guarantor would take — the FSE
        # senior supervisory LGD and the large-FSE correlation multiplier.
        _guarantor_fse_status_expr(resolved_pack).alias("guarantor_is_financial_sector_entity"),
        _guarantor_requires_fi_scalar_expr(config, resolved_pack).alias(
            "guarantor_requires_fi_scalar"
        ),
        # Scratch for the processor's CRM013 recorder (stripped by the exit seal):
        # the decline, and which limb made it, decided here once.
        guarantor_ineligible.alias("_guarantor_ineligible"),
        declined_as_natural_person.alias("_guarantor_declined_as_natural_person"),
        # Appendix 1 Part 3: on an A-IRB exposure the LGD Adjustment Method is a
        # branch only where the firm would apply A-IRB to a comparable direct
        # exposure to the provider — the same permission source the route reads.
        (
            declined_as_natural_person
            & (beneficiary_approach == ApproachType.AIRB.value)
            & pl.col(_GUARANTOR_AIRB_PERMITTED)
        ).alias("_guarantor_lgd_adjustment_open"),
        (guarantor_ineligible & declined_as_natural_person.not_() & _is_ccp_guarantor()).alias(
            "_guarantor_declined_as_non_qualifying_ccp"
        ),
        pl.when(model_permission_miss)
        .then(
            pl.struct(
                pl.col(_GUARANTOR_MISS_CAUSE).alias("cause"),
                pl.col(GUARANTOR_MODEL_ID).alias("model_id"),
                pl.col(GUARANTOR_IRB_CLASS).alias("exposure_class"),
            )
        )
        .alias(GUARANTOR_MODEL_PERMISSION_MISS),
    ).drop(
        _GUARANTOR_IRB_PERMITTED,
        _GUARANTOR_AIRB_PERMITTED,
        _GUARANTOR_MISS_CAUSE,
        GUARANTOR_IRB_CLASS,
        *GUARANTOR_DIRECT_EXPOSURE_COLUMNS,
        strict=False,
    )


@cites("CRR Art. 107")
@cites("PS1/26, paragraph 107")
def demote_non_qualifying_ccp_guarantors(exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Book a CCP guarantor that is not a qualifying CCP in the corporate class.

    A guarantee is not a trade exposure or a default-fund contribution, so the
    Section 9 (Art. 306) weights never reach it. CRR Art. 107(2) = PS1/26
    Art. 107(2): "For all other types of exposures to a central counterparty,
    institutions shall treat those exposures as follows: (a) as exposures to an
    institution for other types of exposures to a qualifying CCP; (b) as exposures
    to a corporate for other types of exposures to a non-qualifying CCP." The
    run pack's entity map books ``ccp`` as ``institution``, which is limb (a);
    this moves every other CCP guarantor to ``corporate`` (limb (b)), so the
    Art. 201 corporate limb, the IRB-permission routing, the Art. 235 covered-part
    weight and the COREP inflow class all read the class Art. 107(2) gives it.

    Qualifying means ``guarantor_is_qccp`` True. False, an explicit null and an
    unmatched guarantor are all non-qualifying (an unreported qualification is not
    shown) — the loader already seals a null or unsupplied ``is_qccp`` to the
    schema default False, and ``apply_guarantees`` joins the column on every run.
    """
    demote = (
        _is_ccp_guarantor()
        & (pl.col("guarantor_exposure_class") == ExposureClass.INSTITUTION.value)
        & pl.col("guarantor_is_qccp").eq_missing(True).not_()
    )
    return exposures.with_columns(
        pl.when(demote)
        .then(pl.lit(ExposureClass.CORPORATE.value))
        .otherwise(pl.col("guarantor_exposure_class"))
        .alias("guarantor_exposure_class"),
    )


def record_ineligible_guarantors(
    exposures: pl.LazyFrame,
    errors: list[CalculationError],
) -> None:
    """Append one CRM013 warning per Art. 201-ineligible guarantor leg, naming the cause.

    Reads the ``_guarantor_ineligible`` flag ``assign_guarantor_approach`` sets.
    The CRM processor calls this on the materialised ``crm_exit`` frame — an
    in-memory scan, where the flag's own site re-executed the guarantee split
    (23 ms of a 150-row run). Nothing is appended to ``errors`` between the two
    points, so CRM013 keeps its place in the list; the exit seal strips the flag.
    The cause is the limb the gate itself recorded on
    ``_guarantor_declined_as_natural_person`` /
    ``_guarantor_declined_as_non_qualifying_ccp`` — never re-derived here, so the
    two cannot drift: a natural person (flagged, or booked under a natural-person
    entity type) is outside the Art. 201 list altogether; a CCP that is not
    qualifying is outside Art. 201(1)(h) and, as the corporate Art. 107(2)(b)
    makes it, lacks the rating Art. 201(1)(g)/(2) requires; otherwise a corporate
    lacks that rating. A natural person declined on an A-IRB beneficiary (only
    where ``airb_ucp_outside_art_201`` is off, i.e. Basel 3.1) where the firm holds
    A-IRB permission for a comparable direct exposure to the provider
    (``_guarantor_lgd_adjustment_open``: its model-level A-IRB permission where the
    run has model permissions, else the class map; P1.397) is told where its
    recognition can belong instead: the firm's own LGD estimate under the LGD
    Adjustment Method (Art. 183), which no substitution here reproduces, where the
    firm would apply A-IRB to that exposure (PS1/26 Appendix 1 Part 3; a permission
    alone does not settle it, as A-IRB also needs the firm's own LGD), or an
    adjusted obligor grade (Art. 172(1)(e)(ii), subject to Art. 160(4)(b)).

    The same in-memory scan then feeds :func:`record_guarantor_model_permission_misses`
    (CRM033, P1.397), so a run's CRM013 warnings come first and no second scan of
    the frame is taken. A CCP is declined only as an unrated corporate: a direct
    exposure to a CCP is Standardised, so the guarantee never takes the Parameter
    Substitution Method under which Art. 201(2) admits an internal rating.
    """
    # One scan serves CRM013 and CRM033 (the legs whose method a model-permission
    # miss decided, P1.397): the second recorder reads the rows it needs from it.
    scanned = (
        exposures.filter(
            pl.col("_guarantor_ineligible") | pl.col(GUARANTOR_MODEL_PERMISSION_MISS).is_not_null()
        )
        .select(
            "parent_exposure_reference",
            "guarantor_reference",
            "guarantor_entity_type",
            "guarantor_is_natural_person",
            "_guarantor_ineligible",
            "_guarantor_lgd_adjustment_open",
            "_guarantor_declined_as_natural_person",
            "_guarantor_declined_as_non_qualifying_ccp",
            GUARANTOR_MODEL_PERMISSION_MISS,
        )
        .collect()
    )
    for row in scanned.filter(pl.col("_guarantor_ineligible")).iter_rows(named=True):
        loan_ref = row.get("parent_exposure_reference")
        guar_ref = row.get("guarantor_reference")
        entity_type = row.get("guarantor_entity_type")
        if row.get("_guarantor_declined_as_natural_person"):
            flagged = (
                ", is_natural_person flag set" if row.get("guarantor_is_natural_person") else ""
            )
            cause = (
                f"a natural person (entity_type '{entity_type}'{flagged}) is not an "
                "eligible provider of unfunded credit protection under Art. 201(1)/(2)"
            )
            if row.get("_guarantor_lgd_adjustment_open"):
                cause += (
                    " (it is not recognised by substitution; on an own-LGD exposure the "
                    "firm may reflect it in its own LGD estimate under the LGD "
                    "Adjustment Method of Art. 183, where the firm would apply A-IRB to "
                    "a comparable direct exposure to the provider, Appendix 1 Part 3, "
                    "or in an adjusted obligor grade, Art. 172(1)(e)(ii), subject to "
                    "Art. 160(4)(b))"
                )
            reference = "CRR Art. 201(1)"
        elif row.get("_guarantor_declined_as_non_qualifying_ccp"):
            cause = (
                "a central counterparty that is not a qualifying central counterparty is "
                "not admitted by Art. 201(1)(h); Art. 107(2)(b) treats it as a corporate, "
                "and without an ECAI credit assessment it is not eligible under "
                "Art. 201(1)(g) (a direct exposure to a central counterparty is "
                "Standardised, so the guarantee cannot take the Parameter Substitution "
                "Method under which Art. 201(2) admits an internal rating)"
            )
            reference = "CRR Art. 201(1)(h)"
        else:
            cause = (
                "a corporate guarantor without an ECAI credit assessment (or, where the "
                "guarantee takes the Parameter Substitution Method, an internal rating) "
                "is not eligible under Art. 201(1)(g)/(2)"
            )
            reference = "CRR Art. 201(1)(g)"
        errors.append(
            crm_warning(
                ERROR_INELIGIBLE_GUARANTOR,
                f"Guarantor '{guar_ref}' is an ineligible protection provider for "
                f"exposure '{loan_ref}': {cause}; the guarantee is not recognised and "
                "the exposure reverts to the borrower's own basis.",
                exposure_reference=loan_ref,
                regulatory_reference=reference,
            )
        )
    record_guarantor_model_permission_misses(scanned, errors)


@cites("CRR Art. 143")
@cites("PS1/26, paragraph 191A")
def record_guarantor_model_permission_misses(
    legs: pl.DataFrame,
    errors: list[CalculationError],
) -> None:
    """Append CRM033 warnings for guarantees whose method a model-permission miss decided.

    Reads the ``GUARANTOR_MODEL_PERMISSION_MISS`` struct ``assign_guarantor_approach``
    sets on a leg where the beneficiary is F-IRB / A-IRB, the guarantor has an
    internal rating, the run has model permissions, and none covers the guarantor's
    rating model for the IRB class a comparable direct exposure to it would take.
    The classifier routes that direct exposure Standardised (and says so with
    CLS006), so PS1/26 Appendix 1 Part 3 gives the guarantee the Risk-Weight
    Substitution Method: an ECAI-rated guarantor is substituted at its SA weight
    instead of by parameter substitution, and one rated only internally is declined
    (Art. 201(1)(g); its own CRM013 says so). Either way the outcome turns on a
    permission row the firm may simply have mis-keyed, so it is never silent (P1.397).

    One warning per (cause, model id, IRB class), in the style of CLS006: the cause
    the classifier's ``resolve_model_permissions`` names (the rating has no model
    id / the model id is in no permission row / every row was filtered out by
    class, geography, book code or a standardised row), the model and class, the
    count, how many of them were declined, and up to five legs by guarantor and
    exposure. ``legs`` is the in-memory scan :func:`record_ineligible_guarantors`
    already took of the materialised ``crm_exit`` frame (it calls this after its
    CRM013 warnings, so a run's CRM013 come first); the exit seal strips the struct.
    """
    misses = legs.filter(pl.col(GUARANTOR_MODEL_PERMISSION_MISS).is_not_null()).select(
        pl.col(GUARANTOR_MODEL_PERMISSION_MISS).struct.unnest(),
        "parent_exposure_reference",
        "guarantor_reference",
        "_guarantor_ineligible",
    )
    if misses.is_empty():
        return
    groups = misses.group_by(["cause", "model_id", "exposure_class"], maintain_order=True).agg(
        pl.len().alias("n"),
        pl.col("_guarantor_ineligible").sum().alias("declined"),
        pl.format(
            "'{}' on '{}'", pl.col("guarantor_reference"), pl.col("parent_exposure_reference")
        )
        .head(5)
        .alias("legs"),
    )
    for row in groups.iter_rows(named=True):
        model_id = row["model_id"]
        exposure_class = row["exposure_class"]
        why = {
            "null_model_id": "its rating has no model_id",
            "unmatched_model_id": (
                f"its rating model '{model_id}' does not appear in the model_permissions table"
            ),
            "filter_rejected": (
                f"no model_permissions row grants its rating model '{model_id}' F-IRB or "
                f"A-IRB for exposure class '{exposure_class}' (every row for the model is "
                "for another class, outside its country_codes or excluded_book_codes, or "
                "a standardised row takes precedence)"
            ),
        }[row["cause"]]
        fix = {
            "null_model_id": "Check the ratings table (model_id column).",
            "unmatched_model_id": "Check for a stale model reference.",
            "filter_rejected": "Check the permission scope.",
        }[row["cause"]]
        errors.append(
            crm_warning(
                ERROR_GUARANTOR_MODEL_PERMISSION_UNMATCHED,
                f"{row['n']} guarantee leg(s) on F-IRB / A-IRB exposures have an internally "
                f"rated guarantor (IRB class '{exposure_class}') whose comparable direct "
                f"exposure the run routes to the Standardised Approach because {why}, so "
                "the guarantee takes the Risk-Weight Substitution Method, not parameter "
                f"substitution (PS1/26 Appendix 1 Part 3); {row['declined']} of them, with "
                "no ECAI credit assessment, are declined as protection providers (CRM013) "
                "and the rest are substituted at the guarantor's SA risk weight. Legs "
                f"(guarantor on exposure): {', '.join(row['legs'])}. {fix}",
                regulatory_reference="PS1/26 Appendix 1 Part 3; CRR Art. 143",
            )
        )


@cites("CRR Art. 147(3)")
@cites("CRR Art. 147(4)")
@cites("PS1/26, paragraph 147")
def derive_guarantor_irb_class(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack,
    schema_names: list[str],
) -> pl.LazyFrame:
    """Add ``GUARANTOR_IRB_CLASS``: the IRB class of a comparable direct exposure to the guarantor.

    PS1/26 Appendix 1 Part 3 asks which approach the firm "would apply to a
    comparable direct exposure to the protection provider", and the classifier
    keys that approach on the IRB exposure class (``exposure_class_irb``), not
    the SA class ``guarantor_exposure_class`` carries. So the class is rebuilt
    here from the classifier's own counterparty-level steps, in its order:

    - The RGLA / PSE / MDB / international-organisation entity types keep the
      class derived from the run pack's ``entity_type_to_irb_class`` map, with
      the classifier's two cited reroutes (``classify/attributes.py``
      ``derive_independent_flags``, kept by ``subtypes.sync_irb_exposure_class``):
      a non-named ``mdb`` is an institution under CRR Art. 147(4)(c)
      (``crr_non_named_mdb_institution_irb_class``); an institution-treated
      RGLA / PSE is central government under PS1/26 Art. 147(3)(c)-(e)
      (``b31_quasi_sovereign_irb_class_central_government``). Under CRR an
      ``rgla_institution`` / ``pse_institution`` is therefore keyed
      ``institution`` and an ``rgla_sovereign`` / ``pse_sovereign`` /
      ``mdb_named`` / ``international_org`` ``central_govt_central_bank``
      (Art. 147(3)-(4)).
    - A corporate (the CCP the Art. 107(2)(b) demotion books as one included) is
      ``corporate_sme`` where the classifier's own SME test
      (``classify.attributes.is_sme_by_size_expr``, the regime's thresholds and
      size Features) passes on the guarantor's consolidated revenue / total
      assets (``GUARANTOR_GROUP_REVENUE`` / ``GUARANTOR_GROUP_ASSETS``, the
      classifier's ``group_size_exprs``) — ``classify_exposure_subtypes``.
    - Otherwise a natural person booked ``corporate`` is IRB retail unless
      managed individually (Art. 147(5)(a)(i) / (c): ``sync_irb_exposure_class``,
      ``is_managed_as_retail`` null read as True).
    - Every other guarantor keeps its SA class.

    Not reproduced, because they are tests of an exposure, not of the
    counterparty, and a comparable direct exposure has no product, amount or
    collateral of its own: the ADC carve-out from ``corporate_sme``, the
    Art. 147(5) / Art. 123 retail-pool reclassification and retail-amount test,
    QRRE, and the specialised-lending override. An unmapped entity type keeps the
    empty class (no permission matches it).
    """
    # Imported here, not at module top: ``engine.classify`` imports ``engine.irb``,
    # which imports this package, so a top-level import is a cycle.
    from rwa_calc.engine.classify.attributes import is_sme_by_size_expr, sme_size_exprs

    exposures = ensure_columns(
        exposures,
        {
            GUARANTOR_GROUP_REVENUE: ColumnSpec(pl.Float64, required=False),
            GUARANTOR_GROUP_ASSETS: ColumnSpec(pl.Float64, required=False),
            GUARANTOR_MANAGED_AS_RETAIL: ColumnSpec(pl.Boolean, required=False),
        },
        present=schema_names,
    )
    entity_type = pl.col("guarantor_entity_type")
    sa_class = pl.col("guarantor_exposure_class")

    derived = entity_type.replace_strict(entity_type_to_irb_class(pack), default="")
    if pack.feature("crr_non_named_mdb_institution_irb_class"):
        derived = (
            pl.when(entity_type == "mdb")
            .then(pl.lit(ExposureClass.INSTITUTION.value))
            .otherwise(derived)
        )
    if pack.feature("b31_quasi_sovereign_irb_class_central_government"):
        derived = (
            pl.when(entity_type.is_in(list(INSTITUTION_TREATED_RGLA_PSE_ENTITY_TYPES)))
            .then(pl.lit(ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value))
            .otherwise(derived)
        )

    metric, source = sme_size_exprs(pl.col(GUARANTOR_GROUP_REVENUE), pl.col(GUARANTOR_GROUP_ASSETS))
    is_sme = is_sme_by_size_expr(config, pack=pack, metric=metric, source=source)
    is_corporate = sa_class == ExposureClass.CORPORATE.value
    is_natural_person = _is_natural_person_guarantor()
    managed_as_retail = pl.col(GUARANTOR_MANAGED_AS_RETAIL).fill_null(True)

    return exposures.with_columns(
        pl.when(entity_type.is_in([*RGLA_PSE_ENTITY_TYPES, *MDB_IO_ENTITY_TYPES]))
        .then(derived)
        .when(is_corporate & is_sme)
        .then(pl.lit(ExposureClass.CORPORATE_SME.value))
        .when(is_corporate & is_natural_person & managed_as_retail)
        .then(pl.lit(ExposureClass.RETAIL_OTHER.value))
        .otherwise(sa_class)
        .alias(GUARANTOR_IRB_CLASS)
    )


def _join_guarantor_irb_permission(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    model_permissions: pl.LazyFrame | None,
    *,
    schema_names: list[str],
    pack: ResolvedRulepack,
) -> pl.LazyFrame:
    """Would a direct exposure to the guarantor be IRB? Adds two never-null flags.

    ``_guarantor_irb_permitted`` (F-IRB or A-IRB) decides the method: PS1/26
    Appendix 1 Part 3 (reached through Art. 191A(2)(c)) routes an F-IRB or A-IRB
    exposure by "Which credit risk approach would the institution apply to a
    comparable direct exposure to the protection provider?": F-IRB or A-IRB ->
    the Parameter Substitution Method; Standardised -> Risk-Weight Substitution.
    ``_guarantor_airb_permitted`` (A-IRB) is the narrower question the
    natural-person LGD Adjustment Method hint asks (P1.394).

    The answer is the classifier's for a direct exposure, in its steps:

    - **The permission row**, keyed on the comparable direct exposure's IRB class
      (:func:`derive_guarantor_irb_class`, as the classifier keys
      ``exposure_class_irb``) and read from the source the classifier reads
      (``permissions.build_permission_exprs``). **Model-level** wherever the run
      has ``model_permissions`` (in either permission mode, as the classifier
      honours them in either): resolved by ``permissions.resolve_model_permissions``
      itself on the guarantor's internal-rating model id (:data:`GUARANTOR_MODEL_ID`),
      that IRB class, its country and the guaranteed exposure's book code — so the
      model-id match, the class / geography / book-code filters and the CRR
      Art. 148 / 150 standardised-row precedence apply as for a direct exposure; a
      rating with no model id, or a model no row covers, is not permitted, and the
      classifier's miss cause is kept for CRM033 (``_guarantor_permission_miss_cause``).
      **Org-wide** otherwise: the ``config.irb_permissions`` class map. (In IRB
      permission mode without model permissions the classifier routes every
      exposure Standardised, so no F-IRB / A-IRB beneficiary exists for the class
      map to decide.)
    - **The approach restrictions** (``approach._apply_b31_approach_restrictions``
      and the CCP rung of ``approach._build_approach_expr``), through
      :func:`_guarantor_standardised_expr` and :func:`_guarantor_airb_blocked_expr`:
      a direct exposure to a CCP is Standardised in both regimes; under Basel 3.1
      one to a sovereign-like entity is Standardised (Art. 147A(1)(a)), and one to
      an institution, a financial sector entity or a large corporate cannot be
      A-IRB (Art. 147A(1)(b)/(e)), so a guarantor whose row grants A-IRB alone is
      not IRB-permitted — the classifier sends a direct loan to it Standardised.

    Neither flag needs an own-LGD estimate: either IRB approach gives parameter
    substitution, and the classifier's own-LGD test is of the exposure, not the
    provider.

    Never null: an unmatched leg reads False (``eq_missing``), so no Kleene null
    reaches the Art. 201 gate.
    """
    exposures = ensure_columns(
        exposures,
        {
            GUARANTOR_MODEL_ID: ColumnSpec(pl.String, required=False),
            GUARANTOR_FSE_FLAG: ColumnSpec(pl.Boolean, required=False),
            GUARANTOR_OWN_ASSETS: ColumnSpec(pl.Float64, required=False),
            GUARANTOR_APPLY_FI_SCALAR: ColumnSpec(pl.Boolean, required=False),
        },
        present=schema_names,
    )
    if model_permissions is None:
        # irb_permissions is derived non-None in CalculationConfig.__post_init__.
        permissions = config.irb_permissions.permissions.items()  # ty: ignore[unresolved-attribute]
        irb_class = pl.col(GUARANTOR_IRB_CLASS)
        exposures = exposures.with_columns(
            irb_class.is_in(
                [ec.value for ec, approaches in permissions if approach in approaches],
                nulls_equal=True,
            ).alias(name)
            for name, approach in (
                (_GUARANTOR_FIRB_ROW, ApproachType.FIRB),
                (_GUARANTOR_AIRB_ROW, ApproachType.AIRB),
            )
        ).with_columns(pl.lit(None, dtype=pl.String).alias(_GUARANTOR_MISS_CAUSE))
    else:
        exposures = _resolve_guarantor_model_rows(exposures, model_permissions, schema_names)

    standardised = _guarantor_standardised_expr(pack)
    airb = (
        pl.col(_GUARANTOR_AIRB_ROW)
        & _guarantor_airb_blocked_expr(config, pack).not_()
        & standardised.not_()
    )
    return exposures.with_columns(
        ((pl.col(_GUARANTOR_FIRB_ROW) & standardised.not_()) | airb).alias(
            _GUARANTOR_IRB_PERMITTED
        ),
        airb.alias(_GUARANTOR_AIRB_PERMITTED),
        # A permission row cannot decide the method of a guarantor the classifier
        # sends to SA whatever its rows say, so there is no miss to report there.
        pl.when(standardised)
        .then(pl.lit(None, dtype=pl.String))
        .otherwise(pl.col(_GUARANTOR_MISS_CAUSE))
        .alias(_GUARANTOR_MISS_CAUSE),
    ).drop(_GUARANTOR_FIRB_ROW, _GUARANTOR_AIRB_ROW)


def _resolve_guarantor_model_rows(
    exposures: pl.LazyFrame, model_permissions: pl.LazyFrame, schema_names: list[str]
) -> pl.LazyFrame:
    """The guarantor's model-level F-IRB / A-IRB rows and the classifier's miss cause.

    Runs ``permissions.resolve_model_permissions`` on a comparable direct exposure
    built from each leg (one row per leg, joined back on its row index), so every
    filter and precedence rule a direct exposure meets applies here unchanged.
    Adds ``_guarantor_firb_row`` / ``_guarantor_airb_row`` (never null) and
    ``_guarantor_permission_miss_cause`` (the classifier's
    ``_model_permission_diagnostic``: null where any row matched).
    """
    # Imported here, not at module top: ``engine.classify`` imports ``engine.irb``,
    # which imports this package, so a top-level import is a cycle.
    from rwa_calc.engine.classify.permissions import resolve_model_permissions

    legs = ensure_columns(
        exposures, {"book_code": ColumnSpec(pl.String, required=False)}, present=schema_names
    ).with_row_index(_LEG_ROW)
    # The row index is a join key, so both readers below must see ONE numbering.
    # Left lazy, each could run the plan again, and a join upstream that promises
    # no row order may number the legs differently the second time: the verdict of
    # one guarantor would then land on another's leg.
    legs = materialise_frame(legs)
    comparable_direct_exposure = legs.select(
        pl.col(_LEG_ROW),
        pl.col(_LEG_ROW).cast(pl.String).alias("exposure_reference"),
        pl.col(GUARANTOR_MODEL_ID).alias("model_id"),
        pl.lit(None, dtype=pl.String).alias("cp_internal_model_id"),
        pl.col(GUARANTOR_IRB_CLASS).alias("exposure_class_irb"),
        pl.col("guarantor_country_code").alias("cp_country_code"),
        pl.col("book_code"),
    )
    model_rows = resolve_model_permissions(comparable_direct_exposure, model_permissions).select(
        pl.col(_LEG_ROW),
        pl.col("model_firb_permitted").eq_missing(True).alias(_GUARANTOR_FIRB_ROW),
        pl.col("model_airb_permitted").eq_missing(True).alias(_GUARANTOR_AIRB_ROW),
        pl.col("_model_permission_diagnostic").alias(_GUARANTOR_MISS_CAUSE),
    )
    return (
        legs.join(model_rows, on=_LEG_ROW, how="left", maintain_order="left")
        .with_columns(
            pl.col(name).eq_missing(True).alias(name)
            for name in (_GUARANTOR_FIRB_ROW, _GUARANTOR_AIRB_ROW)
        )
        .drop(_LEG_ROW)
    )


def _guarantor_standardised_expr(pack: ResolvedRulepack) -> pl.Expr:
    """True where the classifier sends any direct exposure to the guarantor to SA; never null.

    The entity-type rungs of the classifier's approach decision, whatever the
    permission row says:

    - a CCP, in both regimes: ``approach._build_approach_expr`` routes every
      exposure to a ``ccp`` entity Standardised (its CCP rung, CRR Art. 300-311),
      a qualifying CCP and a non-qualifying one alike;
    - under Basel 3.1 a sovereign-like entity type
      (``B31_SOVEREIGN_LIKE_ENTITY_TYPES``): PS1/26 Art. 147A(1)(a), the
      classifier's ``b31_sa_only`` gate, keyed on entity type alone and read from
      the ``approach_restrictions_b31_applicable`` pack Feature.
    """
    standardised = _is_ccp_guarantor()
    if pack.feature("approach_restrictions_b31_applicable"):
        standardised = standardised | pl.col("guarantor_entity_type").is_in(
            list(B31_SOVEREIGN_LIKE_ENTITY_TYPES), nulls_equal=True
        )
    return standardised


@cites("PS1/26, paragraph 147A")
def _guarantor_airb_blocked_expr(config: CalculationConfig, pack: ResolvedRulepack) -> pl.Expr:
    """True where Basel 3.1 bars A-IRB for a direct exposure to the guarantor; never null.

    The guarantor-side twin of ``approach._apply_b31_approach_restrictions``
    (``b31_airb_blocked``), read off the guarantor's own counterparty figures:

    - Art. 147A(1)(b): the comparable direct exposure's IRB class is
      ``institution`` (an institution, a qualifying CCP — Standardised anyway —
      or, under CRR only, an institution-treated RGLA / PSE);
    - Art. 147(4C)(b)(i) with Art. 147A(1)(e): a financial sector entity — the
      raw ``is_financial_sector_entity`` flag, or ``apply_fi_scalar`` on a
      non-natural-person, non-retail provider where the pack Feature
      ``fi_scalar_population_is_fse`` holds (``subtypes.derive_effective_fse_status``);
    - Art. 147(4C)(b)(ii) with Art. 147A(1)(e): a large corporate, on the
      classifier's own predicate (``attributes.is_large_corporate_expr``) over the
      guarantor's consolidated revenue and total assets — null figures read as
      large, as for a direct exposure.

    The classifier's specialised-lending carve-out (Art. 147(4C)(a)) has no
    guarantor-side twin: it is a test of the exposure, and
    :func:`derive_guarantor_irb_class` never keys a comparable direct exposure
    to the provider ``specialised_lending`` (a ``specialised_lending`` entity
    keeps its SA class, ``corporate``).

    False throughout where the ``approach_restrictions_b31_applicable`` pack
    Feature is off (CRR).
    """
    if not pack.feature("approach_restrictions_b31_applicable"):
        return pl.lit(value=False)

    # Imported here, not at module top: ``engine.classify`` imports ``engine.irb``,
    # which imports this package, so a top-level import is a cycle.
    from rwa_calc.engine.classify.attributes import is_large_corporate_expr

    irb_class = pl.col(GUARANTOR_IRB_CLASS)
    is_fse = _guarantor_fse_status_expr(pack)
    is_large = is_large_corporate_expr(
        config,
        pack=pack,
        entity_type_column="guarantor_entity_type",
        group_revenue=pl.col(GUARANTOR_GROUP_REVENUE),
        group_assets=pl.col(GUARANTOR_GROUP_ASSETS),
    )
    return irb_class.eq_missing(ExposureClass.INSTITUTION.value) | is_fse | is_large


def _guarantor_fse_status_expr(pack: ResolvedRulepack) -> pl.Expr:
    """True where the guarantor is a financial sector entity; never null.

    The guarantor-side twin of ``subtypes.derive_effective_fse_status``: its own
    status (the flag, or an entity type that is one by definition), or its
    ``apply_fi_scalar`` election where the pack Feature
    ``fi_scalar_population_is_fse`` holds and a direct exposure to it would not be
    retail.
    """
    is_fse = pl.col(GUARANTOR_FSE_FLAG).eq_missing(True)
    if pack.feature("fi_scalar_population_is_fse"):
        is_fse = is_fse | _guarantor_fi_scalar_elected_expr()
    return is_fse


@cites("CRR Art. 142(1)(4)")
@cites("CRR Art. 153(2)")
@cites("PS1/26, paragraph 153")
def _guarantor_requires_fi_scalar_expr(
    config: CalculationConfig, pack: ResolvedRulepack
) -> pl.Expr:
    """True where a direct exposure to the guarantor takes the 1.25 multiplier; never null.

    The guarantor-side twin of the ``requires_fi_scalar`` derivation in
    ``subtypes.classify_exposure_subtypes``: a financial sector entity whose total
    assets reach the large-FSE threshold, on the regime's own asset basis, or the
    firm's ``apply_fi_scalar`` election. An unknown asset figure is not large, as
    for an obligor; CLS009 counts the guarantor's counterparty row, so the gap is
    reported.

    The covered part is priced as "a comparable direct exposure to the protection
    provider" (PS1/26 Art. 236(1)(a)(i)), and Art. 153(2) multiplies the
    correlation of every exposure to a large financial sector entity, so a
    guarantee from one carries the multiplier the direct exposure would.
    """
    threshold = float(
        regulatory_threshold(pack, "lfse_total_assets_threshold", config.eur_gbp_rate)
    )
    assets = pl.col(
        GUARANTOR_GROUP_ASSETS
        if pack.feature("lfse_assets_at_highest_consolidation")
        else GUARANTOR_OWN_ASSETS
    )
    is_large = pl.col(GUARANTOR_FSE_FLAG).eq_missing(True) & (assets >= threshold).eq_missing(True)
    return is_large | _guarantor_fi_scalar_elected_expr()


def _guarantor_fi_scalar_elected_expr() -> pl.Expr:
    """True where the guarantor carries ``apply_fi_scalar`` and is not retail; never null."""
    retail_classes = [
        ExposureClass.RETAIL_MORTGAGE.value,
        ExposureClass.RETAIL_QRRE.value,
        ExposureClass.RETAIL_OTHER.value,
    ]
    outside_scope = (
        _is_natural_person_guarantor()
        | pl.col("guarantor_exposure_class").is_in(retail_classes, nulls_equal=True)
        | pl.col(GUARANTOR_IRB_CLASS).is_in(retail_classes, nulls_equal=True)
    )
    return pl.col(GUARANTOR_APPLY_FI_SCALAR).eq_missing(True) & outside_scope.not_()


def _is_natural_person_guarantor() -> pl.Expr:
    """True on a guarantor that is a natural person; never null.

    The GUARANTOR's own ``is_natural_person`` flag (joined by ``apply_guarantees``
    as ``guarantor_is_natural_person``, never the obligor's
    ``cp_is_natural_person``) or a natural-person entity type
    (``data.schemas.NATURAL_PERSON_ENTITY_TYPES``) — the classifier's
    ``natural_person_expr`` signal, read on the guarantor. A null flag (an
    unmatched guarantor) is not flagged.
    """
    return pl.col("guarantor_is_natural_person").eq_missing(True) | pl.col(
        "guarantor_entity_type"
    ).is_in(list(NATURAL_PERSON_ENTITY_TYPES), nulls_equal=True)


def _is_ccp_guarantor() -> pl.Expr:
    """True on a guarantor booked ``entity_type='ccp'``; never null.

    ``ccp`` is an input-domain value (``data/schemas.py`` VALID_ENTITY_TYPES), the
    same one ``engine/sa/ccp_exposures.py`` keys the obligor side on.
    """
    return pl.col("guarantor_entity_type").eq_missing("ccp")


def _build_domestic_cgcb_flag(schema_names: list[str]) -> pl.Expr:
    """
    Build the EU/UK domestic-currency CGCB guarantor indicator.

    Art. 114(4)/(7): a domestic-currency CGCB guarantor must receive 0% RW
    via the SA short-circuit, even if the guarantor has an internal PD that
    would otherwise route to IRB parameter substitution. The domestic-currency
    (denomination) test is evaluated against the guarantee currency (the
    currency of the substituted exposure to the sovereign), not the underlying
    loan's currency — Art. 233(3) FX haircut handles any mismatch between
    guarantee and underlying.

    Art. 235(3): the 0% extension additionally requires the exposure to be
    *funded* in the same domestic currency. The funding limb (``funding_currency``,
    null-PERMISSIVE fallback to the exposure denomination — see
    :func:`funding_currency_expr`) is ANDed in, so a loan funded in a
    non-domestic currency (e.g. USD-funded, EUR-guaranteed) no longer receives
    the 0% short-circuit.
    """
    has_exposure_ccy = "original_currency" in schema_names or "currency" in schema_names
    has_guarantee_ccy = "guarantee_currency" in schema_names
    if has_guarantee_ccy and has_exposure_ccy:
        ccy_expr: pl.Expr | None = pl.col("guarantee_currency").fill_null(
            denomination_currency_expr(schema_names)
        )
    elif has_guarantee_ccy:
        ccy_expr = pl.col("guarantee_currency")
    elif has_exposure_ccy:
        ccy_expr = denomination_currency_expr(schema_names)
    else:
        return pl.lit(False)

    cgcb = ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value
    return (pl.col("guarantor_exposure_class") == cgcb) & build_domestic_cgcb_guarantor_expr(
        "guarantor_country_code", ccy_expr, funding_currency_expr(schema_names)
    )
