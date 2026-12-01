"""
Approach assignment for the classification stage.

Pipeline position:
    HierarchyResolver -> ExposureClassifier (engine/classify) -> CRMProcessor
    Sub-module of the classify stage package; consumed by ``classifier``
    after permission resolution (``permissions``). Final classification
    step before the stage-exit materialise + seal.

Key responsibilities:
- ``assign_approach``: the four-step recipe — permission expressions
  (via ``permissions.build_permission_exprs``), Basel 3.1 Art. 147A
  restrictions, the 10-branch ``pl.when`` decision ladder, and the
  post-decision FIRB LGD clearing + Art. 147 exposure-class re-alignment
  (rgla/pse, named MDBs and international organisations, natural persons).
- The A-IRB LGD gate: an own estimate (``lgd`` / ``ccr_modelled_lgd``) or an
  LGD the rule itself supplies on A-IRB — a purchased receivable whose PD the
  Art. 160(2)/(6) or 163(3) method supplied, on an obligor not in default
  (Art. 160(3) sets a defaulted obligor's PD at 100%, so the rule supplies no
  LGD and the row needs an own LGD-in-default) (corporate senior / subordinated /
  dilution risk, a cited pack Feature; retail dilution risk, never derived
  today), both regimes — and the ``_airb_lgd_demoted`` scratch flag that names
  rows the gate demoted (rolled up into CLS017 by ``audit``).
- The managed-as-retail-without-LGD rung holds an obligor managed as retail on
  SA for want of an own LGD, because a retail-eligible exposure needs one. Its
  conditions carry no Art. 147(5)(a) natural-person / SME limb, so it also
  meets non-SME corporates. A rule-set row that stays in its class with an own
  LGD — a purchased corporate receivable of a non-SME obligor (Art. 147(5)(a)(ii)
  fails, so it is corporate: CRR Art. 147(7), PS1/26 Art. 147(4A)) — passes the
  rung where the A-IRB rung takes it (``_retail_rung_exempt_expr``). An SME's
  receivable does not: an own LGD would make it retail, whose default-risk LGD is
  an own estimate (Art. 164(1)), so without one it stays on SA on every map.
  The CLS017 counterfactual runs the same ladder on the row as the classifier
  would have built it with an own LGD (``_with_own_lgd_inputs``) — an SME managed
  as retail is then in the retail class, where no receivables PD is derived — so
  it names exactly the rows an own LGD would have taken to A-IRB.

References:
- CRR Art. 147-153: IRB approach assignment
- CRR Art. 151(7)/(9), PS1/26 Art. 151(7)(b): A-IRB requires own LGD estimates
- PS1/26 Art. 161(2)(a) / 164(1)(b), CRR Art. 161(2) / 164(1): the
  purchased-receivables LGDs an A-IRB institution applies without an own
  estimate (own LGD only on a reliable EL decomposition)
- CRR / PS1/26 Art. 160(6) and 163(3): the dilution PD is the EL estimate for
  dilution risk, so the supervisory dilution LGD is the A-IRB route only on it;
  on F-IRB, CRR Art. 161(1)(g) has no PD condition, PS1/26 Art. 161(1)(g) does
- CRR / PS1/26 Art. 160(3): a PD of 100% for obligors in default, so a defaulted
  receivable's PD is not the derived one and the rule supplies no A-IRB LGD
- CRR / PS1/26 Art. 147(5)(a): retail is natural persons or SMEs only; anything
  else is corporate (CRR Art. 147(7); PS1/26 Art. 147(4A))
- CRR Art. 150(1): PPU election (CRR path keeps IRB routing available)
- PRA PS1/26 Art. 147A(1)(a)-(e): B31 approach restrictions
  (sovereign-like SA-only, institution no-AIRB, FSE / large-corp no-AIRB,
  IPRE / HVCRE slotting-only for a firm whose IRB permission covers them)
- The sovereign-class SA gate keys on counterparty entity type alone: PS1/26
  Art. 147A(1)(a) has no currency, country or funding limb. The domestic-
  currency 0% of CRR Art. 114(4)/(7) is an SA risk weight
  (``engine/sa/risk_weights.py``), never an approach gate — under CRR a firm
  with a central-government IRB permission routes such a row to IRB.
- PRA PS1/26 Art. 107(1): IRB approaches, slotting included, need permission
- CRR Art. 300-311 / CRE54.14-15: CCP trade exposures → SA
- Art. 155 / CRE60: equity SA-only under Basel 3.1
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.data.schemas import (
    B31_SOVEREIGN_LIKE_ENTITY_TYPES,
    RGLA_PSE_ENTITY_TYPES,
    ZERO_RW_MDB_IO_ENTITY_TYPES,
)
from rwa_calc.domain.enums import (
    ApproachType,
    ExposureClass,
    SlottingCategory,
    SpecialisedLendingType,
)
from rwa_calc.engine.classify.attributes import (
    is_large_corporate_expr,
    natural_person_expr,
)
from rwa_calc.engine.classify.permissions import (
    MODEL_AIRB_PERMITTED_WITH_OWN_LGD_COLUMN,
    build_permission_exprs,
    build_sl_irb_permission_expr,
)
from rwa_calc.engine.classify.subtypes import (
    FSE_FROM_FI_SCALAR_COLUMN,
    PURCHASED_RECEIVABLES_PD_DERIVED_COLUMN,
    RETAIL_CLASS_WITH_OWN_LGD_COLUMN,
)
from rwa_calc.engine.crm.own_funds_lines import own_funds_line_expr
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


# SL types restricted to slotting-only under B31 Art. 147A(1)(c)
_B31_SLOTTING_ONLY_SL_TYPES = {
    SpecialisedLendingType.IPRE.value,
    SpecialisedLendingType.HVCRE.value,
}

# Scratch column (stripped by the classifier-exit seal): the row would have taken
# the A-IRB rung had it carried an own LGD, and did not. Read by
# ``audit.collect_classified_frame_warnings`` for the CLS017 roll-up.
AIRB_LGD_DEMOTED_COLUMN = "_airb_lgd_demoted"
SLOTTING_DEFAULT_MISMATCH_COLUMN = "_slotting_default_mismatch"


@cites("PS1/26, paragraph 153")
@cites("PS1/26, paragraph 158")
def reconcile_slotting_default(lf: pl.LazyFrame, pack: ResolvedRulepack) -> pl.LazyFrame:
    """Use one default determination for Tables A/B, Art. 159 and slotting disclosures."""
    lf = lf.with_columns(
        pl.col("slotting_category").alias("_slotting_input_grade"),
        pl.col("is_defaulted").alias("_slotting_input_default"),
    )
    if not pack.feature("slotting_revised_tables"):
        return lf.with_columns(pl.lit(False).alias(SLOTTING_DEFAULT_MISMATCH_COLUMN))
    slotted = pl.col("approach") == ApproachType.SLOTTING.value
    default_grade = (
        pl.col("slotting_category").str.to_lowercase().eq_missing(SlottingCategory.DEFAULT.value)
    )
    default_flag = pl.col("is_defaulted").eq_missing(True)
    in_default = slotted & (default_grade | default_flag)
    return lf.with_columns(
        (slotted & (default_grade != default_flag)).alias(SLOTTING_DEFAULT_MISMATCH_COLUMN),
        pl.when(in_default)
        .then(pl.lit(SlottingCategory.DEFAULT.value))
        .otherwise(pl.col("slotting_category"))
        .alias("slotting_category"),
        pl.when(in_default).then(True).otherwise(pl.col("is_defaulted")).alias("is_defaulted"),
    )


# Scratch column, dropped by ``_flag_airb_lgd_demotion``: the counterfactual ladder.
_COUNTERFACTUAL_APPROACH_COLUMN = "_airb_counterfactual_approach"


# =========================================================================
# Approach assignment (1 .with_columns)
# =========================================================================


def assign_approach(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    *,
    has_model_permissions: bool = False,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """
    Determine calculation approach and finalize classification.

    Reads as a recipe of four named steps:
      1. Build permission expressions (model-level / org-wide / IRB-mode).
      2. Apply Basel 3.1 Art. 147A approach restrictions (FSE, large corp,
         institution AIRB block, sovereign-like SA-only).
      3. Compose the ``pl.when`` decision ladder for ``approach``.
      4. Apply post-decision LGD clearing and the Art. 147 exposure_class
         re-alignment.

    Sets: approach, lgd (cleared for FIRB), exposure_class (re-aligned to the
    IRB class for IRB-routed rgla_* / pse_*, named MDBs, international
    organisations and diverged natural persons).
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack

    # Guarantee the P1.215 A-IRB routing carrier exists as a typed null so the
    # ``has_modelled_lgd`` gate never errors on lending-only frames (the carrier
    # is a CCR_EXIT_EDGE-only column, absent on the hierarchy base). ensure_columns
    # uses pl.lit().cast() — no fill_null — so the check-11 baseline is untouched;
    # a typed null leaves the OR-arm inert on lending rows. Mirrors the
    # ccr_effective_maturity handling in engine/irb/transforms.py::prepare_columns.
    # ``risk_type`` likewise: the own-funds-line branch (CC-08) reads it, and
    # minimal classifier frames built by tests may not carry it.
    exposures = ensure_columns(
        exposures,
        {
            "ccr_modelled_lgd": ColumnSpec(pl.Float64, default=None, required=False),
            "risk_type": ColumnSpec(pl.String, default=None, required=False),
            # Stamped by ``subtypes.derive_purchased_receivables_pd``; a frame that
            # never ran it has no derived PD, so the provenance reads False.
            PURCHASED_RECEIVABLES_PD_DERIVED_COLUMN: ColumnSpec(
                pl.Boolean, default=False, required=False
            ),
            # Set by ``attributes.derive_independent_flags`` (counterparty OR row
            # default) on both permission paths; read by ``_rule_paired_pd_expr``.
            "is_defaulted": ColumnSpec(pl.Boolean, default=False, required=False),
            # Written by ``subtypes.reclassify_corporate_to_retail`` and
            # ``subtypes.derive_effective_fse_status``; a frame that never ran them
            # withheld no reclassification and derived no FSE status.
            RETAIL_CLASS_WITH_OWN_LGD_COLUMN: ColumnSpec(pl.String, default=None, required=False),
            FSE_FROM_FI_SCALAR_COLUMN: ColumnSpec(pl.Boolean, default=False, required=False),
        },
    )

    # IRB requires an internal rating (PD from the firm's IRB model).
    # Counterparties with only external ratings fall through to SA.
    has_internal_rating = pl.col("internal_pd").is_not_null()
    # A synthetic CCR/SFT row carries its A-IRB own-estimate LGD on the dedicated
    # ``ccr_modelled_lgd`` carrier (P1.215), not the lending ``lgd`` column, so the
    # AIRB gate accepts EITHER source.
    has_modelled_lgd = pl.col("lgd").is_not_null() | pl.col("ccr_modelled_lgd").is_not_null()
    # P1.348: an A-IRB row whose LGD the rule supplies needs no own estimate.
    rule_set_lgd = _rule_set_airb_lgd_expr(resolved_pack)

    # Steps 1-3: permission expressions, Art. 147A restrictions, the ladder.
    # The managed-as-retail rung reads the lending ``lgd``; ``_decide_approach`` lets
    # a rule-set row past it only where that row stays in its class with an own LGD
    # (a non-SME's corporate receivable) and the A-IRB rung takes it
    # (``_retail_rung_exempt_expr``). An SME's receivable is held on SA on every map:
    # with an own LGD it is retail (CRR / PS1/26 Art. 147(5)(a)(ii)), whose
    # default-risk LGD is an own estimate (CRR Art. 164(1); PS1/26 Art. 164(1)(a)).
    as_supplied = _LadderInputs(
        has_airb_lgd=has_modelled_lgd | rule_set_lgd,
        retail_lgd_missing=pl.col("lgd").is_null(),
        has_internal_rating=has_internal_rating,
        irb_class=pl.col("exposure_class_irb"),
        model_airb_permitted=pl.col("model_airb_permitted"),
        is_fse=pl.col("cp_is_financial_sector_entity"),
    )
    approach_expr, firb_clear_expr = _decide_approach(
        config, as_supplied, has_model_permissions=has_model_permissions, pack=resolved_pack
    )
    # The same ladder on the row as it would have been with an own LGD: where it
    # reaches A-IRB and the real one does not, the missing LGD alone caused the
    # demotion (CLS017).
    counterfactual_expr, _ = _decide_approach(
        config,
        _with_own_lgd_inputs(),
        has_model_permissions=has_model_permissions,
        pack=resolved_pack,
    )

    # FIRB LGD clearing — clear LGD when FIRB approach is chosen (FIRB uses
    # regulatory supervisory LGD). Must NOT clear for reclassified retail.
    lgd_expr = (
        pl.when(firb_clear_expr & ~pl.col("reclassified_to_retail"))
        .then(pl.lit(None).cast(pl.Float64))
        .otherwise(pl.col("lgd"))
        .alias("lgd")
    )

    # Step 4: align exposure_class with the Art. 147 IRB class on IRB-routed rows. The demotion
    # flag is set first: the counterfactual must read the pre-alignment class.
    # One ``with_columns``, so the counterfactual reads the INPUT ``lgd``, as the
    # real ladder does, not the F-IRB-cleared one.
    decided = _flag_airb_lgd_demotion(
        exposures.with_columns(
            [counterfactual_expr.alias(_COUNTERFACTUAL_APPROACH_COLUMN), approach_expr, lgd_expr]
        ),
        pack=resolved_pack,
    )
    return _align_irb_exposure_class(decided)


@dataclass(frozen=True)
class _LadderInputs:
    """The row inputs the approach ladder reads that an own LGD can change.

    ``assign_approach`` builds the ladder twice from one definition: on the row as
    supplied, and on the row as the classifier would have built it had it carried an
    own LGD — the CLS017 counterfactual (``_with_own_lgd_inputs``). Every input the two
    differ on is one field here; every other input the ladder reads is the same column
    on both sides.

    - ``has_airb_lgd``: the A-IRB and SL A-IRB rungs' LGD requirement.
    - ``retail_lgd_missing``: the managed-as-retail-without-LGD rung's condition.
    - ``has_internal_rating``: the IRB rungs' PD requirement.
    - ``irb_class``: the IRB class the org-wide permission map is keyed on.
    - ``model_airb_permitted``: the row's A-IRB model permission (model path only).
    - ``is_fse``: the obligor FSE status the Basel 3.1 Art. 147A(1)(e) block reads.
    """

    has_airb_lgd: pl.Expr
    retail_lgd_missing: pl.Expr
    has_internal_rating: pl.Expr
    irb_class: pl.Expr
    model_airb_permitted: pl.Expr
    is_fse: pl.Expr


def _decide_approach(
    config: CalculationConfig,
    inputs: _LadderInputs,
    *,
    has_model_permissions: bool,
    pack: ResolvedRulepack,
) -> tuple[pl.Expr, pl.Expr]:
    """Steps 1-3 of ``assign_approach``: returns ``(approach_expr, firb_clear_expr)``.

    Parameterised on the ``_LadderInputs`` an own LGD can change, so
    ``assign_approach`` builds the real ladder and the own-LGD counterfactual from
    one definition.
    """
    # Step 1: permission expressions
    airb_expr, firb_expr, firb_clear_expr, sl_airb, sl_slotting = build_permission_exprs(
        config,
        has_internal_rating=inputs.has_internal_rating,
        has_airb_lgd=inputs.has_airb_lgd,
        has_model_permissions=has_model_permissions,
        irb_class=inputs.irb_class,
        model_airb_permitted=inputs.model_airb_permitted,
    )

    # Art. 147A(1)(c) with Art. 107(1): the IPRE / HVCRE forced slotting binds
    # only where an IRB permission covers the row (and no Art. 148/150 SA row).
    sl_irb_permitted = build_sl_irb_permission_expr(
        config, has_model_permissions=has_model_permissions
    )

    # Step 2: B3.1 Art. 147A restrictions (no-op under CRR)
    airb_expr, firb_expr, firb_clear_expr = _apply_b31_approach_restrictions(
        airb_expr,
        firb_expr,
        firb_clear_expr,
        config,
        fse_status=inputs.is_fse,
        pack=pack,
    )

    # Step 3: approach decision ladder. P1.348: the managed-as-retail rung does not
    # hold a rule-set row that keeps its class with an own LGD where the A-IRB rung
    # (after the Art. 147A restrictions) takes it — so it moves a row only to A-IRB.
    approach_expr = _build_approach_expr(
        config=config,
        airb_expr=airb_expr,
        firb_expr=firb_expr,
        sl_airb=sl_airb,
        sl_slotting=sl_slotting,
        sl_irb_permitted=sl_irb_permitted,
        has_internal_rating=inputs.has_internal_rating,
        has_airb_lgd=inputs.has_airb_lgd,
        retail_lgd_missing=inputs.retail_lgd_missing,
        retail_rung_exempt=_retail_rung_exempt_expr(pack) & airb_expr.eq_missing(True),
        pack=pack,
    )
    return approach_expr, firb_clear_expr


@cites("CRR Art. 147(5)")
@cites("PS1/26, paragraph 147")
def _with_own_lgd_inputs() -> _LadderInputs:
    """The ladder inputs of the row as the classifier would have built it with an own LGD.

    The CLS017 counterfactual. Where it reaches A-IRB and the real ladder does not, the
    missing LGD alone caused the demotion. Field by field:

    - ``has_airb_lgd`` is True: the row carries an own LGD.
    - ``retail_lgd_missing`` holds only where ``lgd`` is null and ``ccr_modelled_lgd``
      is not. The managed-as-retail rung reads the lending ``lgd``, not
      ``ccr_modelled_lgd``, so a CCR row whose own estimate sits on the latter still
      takes it here: that row HAS
      an own LGD, so its SA landing is not this demotion.
    - The rest differ only on a row ``subtypes.reclassify_corporate_to_retail`` kept
      out of retail for want of an ``lgd`` (``_retail_class_with_own_lgd`` set: a
      corporate obligor managed as retail, qualifying as retail and SME-sized — CRR /
      PS1/26 Art. 147(5)(a)(ii)). With an LGD that row is in the retail class, so its A-IRB
      rung is judged there: the org-wide map on that class (``irb_class``), the model
      permission resolved on it (``_model_airb_permitted_with_own_lgd``), no PD from
      the purchased-receivables derivation, which runs for corporate classes only
      (``has_internal_rating``), and the obligor's own FSE flag, because
      ``derive_effective_fse_status`` does not read ``apply_fi_scalar`` as FSE status
      on a retail row (``is_fse``). The other class reads in the ladder — specialised
      lending, equity, institution — are False for both the corporate and the retail
      class, so they need no counterfactual column.

    On every other row each field is the real ladder's input. Never null where the
    real input is not.
    """
    withheld_from_retail = pl.col(RETAIL_CLASS_WITH_OWN_LGD_COLUMN).is_not_null()
    return _LadderInputs(
        has_airb_lgd=pl.lit(True),
        retail_lgd_missing=pl.col("lgd").is_null() & pl.col("ccr_modelled_lgd").is_not_null(),
        has_internal_rating=pl.col("internal_pd").is_not_null()
        & ~(withheld_from_retail & pl.col(PURCHASED_RECEIVABLES_PD_DERIVED_COLUMN)),
        irb_class=pl.coalesce(
            pl.col(RETAIL_CLASS_WITH_OWN_LGD_COLUMN), pl.col("exposure_class_irb")
        ),
        model_airb_permitted=pl.col(MODEL_AIRB_PERMITTED_WITH_OWN_LGD_COLUMN),
        is_fse=pl.col("cp_is_financial_sector_entity")
        & ~(withheld_from_retail & pl.col(FSE_FROM_FI_SCALAR_COLUMN)),
    )


@cites("CRR Art. 161(2)")
@cites("CRR Art. 163(3)")
@cites("CRR Art. 164(1)")
@cites("PS1/26, paragraph 161")
@cites("PS1/26, paragraph 164")
def _rule_set_airb_lgd_expr(pack: ResolvedRulepack) -> pl.Expr:
    """Rows whose A-IRB LGD the rule supplies, so no own estimate is required.

    Both regimes except the purchased-receivables LGDs from the A-IRB own-estimate
    requirement, each on the PD the rule pairs it with:

    - PS1/26 Art. 151(7)(b): own LGDs "except where the institution uses LGD values in
      accordance with Article 161(2) or points (b) or (c) of Article 164(1)". Art.
      161(2)(a): "An institution using the Advanced IRB Approach shall apply" the
      Art. 161(1)(e)/(f)/(g) value where PD is determined under Art. 160(2)(a)/(b) or
      the first sentence of Art. 160(6); Art. 164(1)(b): the retail dilution 100%
      "where PD is determined in accordance with point (a) of Article 163(3)".
    - CRR Art. 161(2), the counterpart: an institution permitted own LGDs for
      corporates may use them for purchased corporate receivables only if it "can
      decompose its EL estimates for purchased corporate receivables into PDs and
      LGDs in a manner the competent authority considers to be reliable"; otherwise
      the Art. 161(1)(e)-(g) value stands, on the Art. 160(2)(a)/(b) or Art. 160(6)
      first-sentence PD. CRR Art. 164(1) does the same for retail dilution risk (75%,
      an own LGD only on a reliable decomposition), on the Art. 163(3) PD ("set equal
      to EL estimates for dilution risk").

    So the population is a purchased receivable whose PD the engine itself derived by
    that method (``_pr_pd_derived``), on an obligor not in default
    (``_rule_paired_pd_expr``): CRR / PS1/26 Art. 160(3) sets a defaulted obligor's PD
    at 100%, which is not a PD "determined in accordance with" Art. 160(2)(a)/(b) or
    160(6), so the rule supplies no A-IRB LGD for it and the A-IRB institution owes an
    own LGD-in-default and ELBE (Art. 181(1)(h)). Without them a defaulted receivable
    keeps its pre-P1.348 route — SA on an A-IRB-only map, F-IRB beside an F-IRB
    permission — and CLS017 names it. (Round 6 of this item omitted the default test:
    the row reached A-IRB at the supervisory LGD with a null BEEL read as 0, K = LGD
    and EL 0, silently — CRR 5,625,000 / EL 0 against SA 1,500,000 or F-IRB 0 / EL
    450,000 on a GBP 1m senior receivable at EL 30%.) The decomposition escape
    presupposes an LGD estimate, which a firm holding one supplies (and keeps).

    It feeds ``has_airb_lgd``, which the model-path A-IRB rung and the SL A-IRB rung
    (both paths) read; an SL row is in neither class named below, so only the
    model-path A-IRB rung is opened. The org-wide A-IRB rung has no LGD term, so that
    path already took these rows to A-IRB (P1.278). The managed-as-retail-without-LGD
    rung sits above both and reads the lending ``lgd``; it lets a row of this
    population past only through ``_retail_rung_exempt_expr`` — where an own LGD would
    leave the row in its class and the A-IRB rung takes it. For a receivable whose
    obligor is managed as retail that splits on the obligor (CRR / PS1/26
    Art. 147(5)(a): retail is "(i) exposures to one or more natural persons; or (ii)
    exposures to an SME"):

    - **Not an SME** — it fails (ii), so the row is a purchased corporate receivable
      (CRR Art. 147(7); PS1/26 Art. 147(4A)) with an own LGD or without
      (``reclassify_corporate_to_retail`` refuses it on ``is_sme_by_size``). It passes
      the rung to A-IRB at the rule's LGD on every map that grants A-IRB, both regimes,
      unnamed — where the same receivable of an obligor not managed as retail lands.
      GBP 100m turnover, EAD 100,000, senior, EL 0.04%, M = 1: CRR 100,000.00 ->
      18,187.68; Basel 3.1 100,000.00 -> 16,595.58 pre-floor, 59,500.00 post-floor.
    - **An SME** — it meets (ii), so ``reclassify_corporate_to_retail`` puts the row in
      retail as soon as it carries an own LGD; retail default risk takes an own estimate
      (CRR Art. 164(1); PS1/26 Art. 164(1)(a)), and Art. 160(2), 161(1)(e)-(g) and
      161(2) govern purchased CORPORATE receivables. So the rung holds it on SA on every
      permission map without an own LGD (an F-IRB permission does not move it either:
      the rung sits above the F-IRB rung). CLS017 names it only where an own LGD would
      have taken it to A-IRB, judged on the retail class that LGD gives it, where no
      receivables PD is derived — so a derived-PD receivable of an SME managed as retail
      is not named (``_with_own_lgd_inputs``). (Letting it past the rung to A-IRB was
      measured and not adopted: GBP 5m SME, EAD 100,000, senior, EL 0.04%, CRR 57,142.50
      -> 10,926.96, Basel 3.1 75,000.00 -> 44,500.00 post-floor.)

    Neither is P1.278's row: that obligor is not managed as retail, so it fails
    Art. 147(5)(b)-(d), is a corporate receivable, and never meets the rung.

    The populations:

    - **Purchased corporate receivables** — CORPORATE / CORPORATE_SME, subtype
      ``senior`` / ``subordinated`` / ``dilution_risk`` — where the
      ``airb_purchased_corporate_receivables_supervisory_lgd`` Feature is on (both
      regimes; it is the one switch that would reverse the route, P1.348).
    - **Retail dilution risk** — a retail class, subtype ``dilution_risk``.
      ``subtypes.derive_purchased_receivables_pd`` derives no retail PD, so the flag is
      never True on a retail row today. In both regimes a retail dilution row without
      an own LGD therefore needs one for the A-IRB rung: on the model-permission path
      it keeps its route (SA, or F-IRB / slotting where those permissions match) and is
      named by CLS017, and on the org-wide path the managed-as-retail-without-LGD rung
      does the same for a counterparty managed as retail. The org-wide A-IRB rung has
      no LGD term, so an org-wide dilution row whose obligor is NOT managed as retail
      never reaches this gate: it stays on A-IRB at the supervisory dilution LGD on its
      rating PD, unnamed (CRR: retail at 75%; Basel 3.1: IRB-classed corporate at
      100%) — P1.348 residual (d). Its ``internal_pd`` can only be the
      obligor's rating PD from the counterparty ratings join (the loan, facility and
      contingent schemas carry no PD) — not the Art. 163(3) PD, whatever
      ``el_dilution_estimate`` reads — and A-IRB at the supervisory dilution LGD on
      that PD is not the rule's route. A retail Art. 163(3) derivation would open
      this limb with no change here.

    A PD already on the row — the firm's, or the obligor's from the ratings join — wins
    the derivation's coalesce, so it is no evidence of the method: such a row needs an
    own LGD for A-IRB, and CLS017 names its demotion. The subtype is matched exactly,
    as ``engine/irb/transforms.py::apply_firb_lgd`` dispatches on it: a respelled value
    would be priced on the generic seniority fallback, so it is not this population. A
    retail ``senior`` / ``subordinated`` subtype has no retail rate (Art. 161(1)(e)/(f)
    are corporate rates; IRB009 names a retail row priced on one), so it still needs an
    own estimate. Never null: ``_pr_pd_derived`` is total and a null subtype or class
    reads False.
    """
    pd_derived = _rule_paired_pd_expr()
    retail_dilution = _purchased_receivable_expr(
        [ExposureClass.RETAIL_MORTGAGE, ExposureClass.RETAIL_QRRE, ExposureClass.RETAIL_OTHER],
        ["dilution_risk"],
    )
    if not pack.feature("airb_purchased_corporate_receivables_supervisory_lgd"):
        return retail_dilution & pd_derived
    corporate = _purchased_receivable_expr(
        [ExposureClass.CORPORATE, ExposureClass.CORPORATE_SME],
        ["senior", "subordinated", "dilution_risk"],
    )
    return (retail_dilution | corporate) & pd_derived


@cites("CRR Art. 147(5)")
@cites("CRR Art. 147(7)")
@cites("PS1/26, paragraph 147")
def _retail_rung_exempt_expr(pack: ResolvedRulepack) -> pl.Expr:
    """Rule-set rows the managed-as-retail-without-LGD rung must not hold for want of an LGD.

    The rung keeps a row whose obligor is managed as retail and that qualifies as retail
    on SA when ``lgd`` is null: a retail-eligible exposure takes an own LGD for default
    risk (CRR Art. 164(1); PS1/26 Art. 164(1)(a)) and has no F-IRB rung to fall to. Its
    conditions carry no Art. 147(5)(a) limb, though. CRR / PS1/26 Art. 147(5)(a) admit
    to retail only "(i) exposures to one or more natural persons; or (ii) exposures to
    an SME", and anything else is corporate (CRR Art. 147(7); PS1/26 Art. 147(4A)); but
    ``qualifies_as_retail`` is the SA regulatory-retail test, which reads the exposure
    threshold alone under CRR and admits a non-SME through ``is_managed_as_retail`` under
    Basel 3.1. So the rung also meets a non-SME's purchased corporate receivable, whose
    A-IRB LGD the rule supplies (CRR Art. 161(2); PS1/26 Art. 161(2)(a), excepted from
    the own-estimate requirement by Art. 151(7)(b)).

    Exempt: the rule supplies the row's A-IRB LGD (``_rule_set_airb_lgd_expr``: a
    derived PD, an obligor not in default) and an own LGD would not change its class
    (``_retail_class_with_own_lgd`` null). ``subtypes.reclassify_corporate_to_retail``
    is the classifier's Art. 147(5) test; it writes that column on a corporate row that
    is managed as retail, qualifies as retail and is SME-sized and has no ``lgd``. So on
    a corporate rule-set row that meets the rung's conditions, null means exactly that
    the obligor fails the (a)(ii) SME limb (``is_sme_by_size``). A natural person managed
    as retail is in the IRB retail class (``sync_irb_exposure_class``), so no corporate
    row of one reaches here. A retail dilution row (never derived today) keeps its class
    with an own LGD and its LGD is the rule's too (PS1/26 Art. 164(1)(b); CRR
    Art. 164(1)), so it would be exempt as well.

    ``_decide_approach`` ANDs the A-IRB rung itself (after the Art. 147A restrictions)
    onto this, so the exemption moves a row only to A-IRB. Where the A-IRB rung does not
    take the row — an F-IRB-only map, a Basel 3.1 Art. 147A(1)(e) large corporate — the
    row keeps its pre-P1.348 SA route whatever F-IRB permission it holds. The rung's
    missing SME limb holds every non-SME row managed as retail on SA there, whatever
    supplied its PD, and P1.348 leaves that general routing as it was (the sign-off
    brief's recommendation; residual (g)).
    Opening the F-IRB-only map too was measured and not adopted: on the receivable in
    ``_rule_set_airb_lgd_expr``, SA -> F-IRB at the Art. 161(1)(e) LGD, CRR 100,000.00 ->
    18,187.68, Basel 3.1 100,000.00 -> 59,500.00 post-floor.

    Never null: ``_rule_set_airb_lgd_expr`` and ``is_null`` are both total.
    """
    return _rule_set_airb_lgd_expr(pack) & pl.col(RETAIL_CLASS_WITH_OWN_LGD_COLUMN).is_null()


@cites("CRR Art. 161(1)")
@cites("PS1/26, paragraph 161")
def _firb_rule_lgd_expr(pack: ResolvedRulepack) -> pl.Expr:
    """Purchased corporate receivables whose F-IRB landing applies the rule's own LGD.

    Read only by ``_flag_airb_lgd_demotion``: a row the A-IRB rung would have taken
    with an LGD that lands on F-IRB at the Art. 161(1)(e)-(g) value the rule gives it
    is missing nothing, so it is not a CLS017 demotion. Two cases:

    - **A derived PD on an obligor not in default, any subtype**
      (``_rule_paired_pd_expr``) — the value on the PD the rule pairs it with. It binds
      only where ``airb_purchased_corporate_receivables_supervisory_lgd`` is off; on
      (both regimes), ``_rule_set_airb_lgd_expr`` takes the row to A-IRB instead. A
      defaulted row is excluded deliberately: its PD is the Art. 160(3) 100%, not the
      paired one, so the rule supplies it no A-IRB LGD and its F-IRB landing beside an
      F-IRB permission is a demotion for want of an own LGD-in-default, named by CLS017
      like any other defaulted row without one (PS1/26 Art. 161(1)(e)-(g) themselves
      bind to the paired PD, so the Basel 3.1 F-IRB LGD is not the (e)-(g) value
      either).
    - **Dilution risk on any PD**, where the
      ``purchased_dilution_supervisory_lgd_requires_el_pd`` Feature is off (CRR): CRR
      Art. 161(1)(g) "for dilution risk of purchased corporate receivables: 75 %"
      carries no PD condition, so the F-IRB rung's 75% is the rule's LGD whatever
      supplied the PD. The PD itself is not: CRR Art. 160(6) sets it equal to the EL
      estimate for dilution risk, which a rated pool counterparty's own PD is not
      (P1.348 residual (a), a PD-side defect). Under Basel 3.1 (on) PS1/26 Art.
      161(1)(g) gives the 100% only "where PD is determined in accordance with the
      first sentence of Article 160(6)", so a non-derived-PD dilution row on F-IRB is
      a named demotion. No PD condition means no default condition either: a CRR
      defaulted dilution row on F-IRB is held here and not named; the Basel 3.1 one is.

    Never null: ``_pr_pd_derived`` is total and a null subtype or class reads False.
    """
    corporate_classes = [ExposureClass.CORPORATE, ExposureClass.CORPORATE_SME]
    rule_lgd = (
        _purchased_receivable_expr(corporate_classes, ["senior", "subordinated", "dilution_risk"])
        & _rule_paired_pd_expr()
    )
    if not pack.feature("purchased_dilution_supervisory_lgd_requires_el_pd"):
        rule_lgd = rule_lgd | _purchased_receivable_expr(corporate_classes, ["dilution_risk"])
    return rule_lgd & (pl.col("approach") == ApproachType.FIRB.value)


@cites("CRR Art. 151(7)")
@cites("CRR Art. 151(9)")
@cites("PS1/26, paragraph 151")
def _flag_airb_lgd_demotion(decided: pl.LazyFrame, *, pack: ResolvedRulepack) -> pl.LazyFrame:
    """Set ``_airb_lgd_demoted``: A-IRB with an LGD, something else without one.

    CRR Art. 151(7)/(9) and PS1/26 Art. 151(7)(b) require own LGD estimates for
    exposures within an A-IRB permission, and no article prescribes a per-row
    fallback when one is missing (Art. 149(1)/(2) govern a firm stopping an
    approach for a class, not a data gap). The ladder therefore demotes such a
    row to the next rung its permissions allow — F-IRB, SA, slotting — and that
    routing is kept (P1.348). What changes is that it is no longer silent.

    A counterfactual, not a predicate: ``_airb_counterfactual_approach`` (set by
    ``assign_approach``) is the same ladder as if the row carried an own LGD, so
    the flag is set only where the missing LGD alone moved the row. Rungs that
    decide whatever the LGD — own-funds lines, CCPs, Art. 147A restrictions and
    the B31 IPRE / HVCRE forced slotting, no internal rating — give the same
    answer on both sides and never flag. Rows whose A-IRB LGD the rule supplies
    (``_rule_set_airb_lgd_expr`` — never a defaulted obligor's) take the A-IRB rung on
    both sides and never flag either; that includes a non-SME's receivable whose obligor
    is managed as retail, which passes the managed-as-retail rung
    (``_retail_rung_exempt_expr``). Otherwise, where the obligor is managed as retail
    and qualifies as retail, that rung stops the real row on SA whatever its PD (it
    reads the lending ``lgd``); the counterfactual row is the one the classifier would
    have built with an own LGD (``_with_own_lgd_inputs``: an SME is then retail, where
    no receivables PD is derived), so the row is flagged only where that one reaches
    A-IRB. Drops the counterfactual column.

    One landing is the rule's own LGD, not a demotion: a purchased corporate
    receivable on F-IRB at its Art. 161(1)(e)-(g) value (``_firb_rule_lgd_expr`` —
    today, a CRR dilution row whose PD is not the Art. 160(6) one: a PD the derivation
    did not supply, or an obligor in default). A row on SA
    whose counterfactual reached A-IRB is always flagged, whatever F-IRB permission
    it also holds (the managed-as-retail rung sits above the F-IRB rung).

    Only a demotion is flagged. The org-wide A-IRB rung carries no LGD term, so on
    that path a row is demoted only by the managed-as-retail-without-LGD rung or by
    the SL A-IRB rung, whose LGD term applies on both paths (a specialised-lending row
    falls to slotting and is flagged there, except a Basel 3.1 IPRE / HVCRE row, which
    Art. 147A(1)(c) slots whatever its LGD); an
    org-wide row with a subtype, no own LGD and a non-derived PD stays on A-IRB at
    the supervisory subtype LGD and is not flagged (P1.348 residual (d)), and so does
    an org-wide defaulted receivable on a derived PD, priced there at K = LGD with its
    null BEEL read as 0, so EL 0 (P1.348 residual (f); unchanged by this item).
    """
    airb = ApproachType.AIRB.value
    return decided.with_columns(
        (
            (pl.col(_COUNTERFACTUAL_APPROACH_COLUMN) == airb)
            & (pl.col("approach") != airb)
            & ~_firb_rule_lgd_expr(pack)
        ).alias(AIRB_LGD_DEMOTED_COLUMN)
    ).drop(_COUNTERFACTUAL_APPROACH_COLUMN)


@cites("CRR Art. 160(3)")
@cites("PS1/26, paragraph 160")
def _rule_paired_pd_expr() -> pl.Expr:
    """The row is priced on the PD the purchased-receivables LGD is paired with.

    Two conditions. ``_pr_pd_derived``: the Art. 160(2)(a)/(b) or Art. 160(6)
    first-sentence method supplied ``internal_pd`` (``subtypes``). And the obligor is
    not in default: that method still fills a defaulted obligor's PD — the F-IRB rung
    needs one — but CRR / PS1/26 Art. 160(3) ("An institution shall use a PD of 100%
    for obligors in default") replaces it, and the IRB stage applies the 100%. So a
    defaulted row's PD is not "determined in accordance with" Art. 160(2)(a)/(b) or
    160(6) (PS1/26 Art. 161(1)(e)-(g), 161(2)(a)(i)-(iii); CRR Art. 161(1)(e)/(f):
    "where an institution is not able to estimate PDs"), the rule supplies no A-IRB
    LGD, and an A-IRB institution owes an own LGD-in-default and ELBE (PS1/26 / CRR
    Art. 181(1)(h)) — without them the row keeps its pre-P1.348 route (SA, or F-IRB
    beside an F-IRB permission), and CLS017 names it.

    ``is_defaulted`` is the classifier's flag (counterparty ``cp_default_status`` OR
    the row's own flag, ``attributes._build_is_defaulted_expr``), set before
    ``assign_approach`` on the model and org-wide paths alike. A null reads as
    performing (``ne_missing``), as ``audit``'s DQ008 reads it. Never null.
    """
    return pl.col(PURCHASED_RECEIVABLES_PD_DERIVED_COLUMN) & pl.col("is_defaulted").ne_missing(True)


def _purchased_receivable_expr(classes: list[ExposureClass], subtypes: list[str]) -> pl.Expr:
    """``exposure_class_irb`` in ``classes`` and the subtype exactly one of ``subtypes``.

    Never null: a null subtype or class reads False (``is_in`` alone would propagate
    the null).
    """
    subtype = pl.col("purchased_receivables_subtype")
    irb_class = pl.col("exposure_class_irb")
    return (
        subtype.is_not_null()
        & irb_class.is_not_null()
        & irb_class.is_in([exposure_class.value for exposure_class in classes])
        & subtype.is_in(subtypes)
    )


def _apply_b31_approach_restrictions(
    airb_expr: pl.Expr,
    firb_expr: pl.Expr,
    firb_clear_expr: pl.Expr,
    config: CalculationConfig,
    *,
    fse_status: pl.Expr,
    pack: ResolvedRulepack | None = None,
) -> tuple[pl.Expr, pl.Expr, pl.Expr]:
    """Apply Basel 3.1 Art. 147A approach restrictions.

    Returns the inputs unchanged when the
    ``approach_restrictions_b31_applicable`` Feature is off (CRR).
    Under Basel 3.1, removes A-IRB eligibility for institution exposures
    (Art. 147A(1)(b)) and for the financial-and-large corporates subclass
    (Art. 147(4C) with Art. 147A(1)(e)(ii)), and removes both A-IRB and F-IRB
    for sovereign-like entity types (Art. 147A(1)(a)). Also widens
    ``firb_clear_expr`` to include rows whose A-IRB was blocked but which
    still receive F-IRB.

    The financial-and-large subclass is Art. 147(4C): a corporate exposure
    that (a) is NOT in the specialised-lending subclass and (b) is to (i) a
    financial sector entity or (ii) a corporate with group revenue above
    GBP 440m. Limb (a) qualifies both (b)(i) and (b)(ii), so a specialised-
    lending row — routed to A-IRB under Art. 147A(1)(d)(iii) — keeps its own
    LGD however large or financial its obligor (P1.321). The (b)(ii) revenue
    test reads the ``LARGE_CORPORATE_TEST_ENTITY_TYPES`` population
    (``corporate`` and its alias ``company``).

    These supplement the permissions-level restrictions in
    ``full_irb_b31()`` with data-dependent checks that cannot be encoded
    in the permission map.

    ``fse_status`` is the obligor's FSE status: ``cp_is_financial_sector_entity`` on
    the real ladder, the status the row would have had with an own LGD on the
    CLS017 counterfactual (``_with_own_lgd_inputs``).
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    if not resolved_pack.feature("approach_restrictions_b31_applicable"):
        return airb_expr, firb_expr, firb_clear_expr

    # Art. 147(4C)(b)(i): FSE (null = not flagged as FSE). Reads the EFFECTIVE
    # status ``subtypes.derive_effective_fse_status`` wrote, so an obligor
    # flagged for the Art. 153(2) multiplier is blocked too (IRB Part rule
    # 1.3); retail and natural-person rows keep the raw flag (P1.400).
    is_fse = (
        (fse_status == True)  # noqa: E712
        .fill_null(False)
    )
    # Art. 147(4C)(b)(ii) w/ Art. 147A(1)(e): the large-corporate revenue
    # test applies ONLY to the ``LARGE_CORPORATE_TEST_ENTITY_TYPES`` population
    # (``corporate`` and its alias ``company``). Other entity types are
    # governed by their own Art. 147A sub-clauses and must never trip this
    # branch. The revenue test reads ``cp_group_annual_revenue`` — the max of
    # the counterparty's own turnover and every org ancestor's
    # (hierarchy/graph.py::with_group_size_figures) — because Art. 147(4C)(b)(ii) prescribes
    # revenue "taken at the highest level of consolidation", so a small
    # subsidiary of a large group is F-IRB-only. Within the corporate slice:
    #   - When the group revenue is non-null, compare to the large-corp
    #     threshold (GBP 440m).
    #   - When group revenue is null but the GROUP's total assets indicate
    #     the counterparty is SME-sized (assets < EUR 43m per Commission
    #     Rec 2003/361/EC Art. 2), it is definitively not large. Group, not
    #     own, assets: a small entity of a large group is not SME-sized.
    #   - Otherwise (both fields null, or null revenue with assets that
    #     don't resolve the question) treat conservatively as large;
    #     CLS008 is emitted to flag the missing data.
    is_large_corp = is_large_corporate_expr(
        config,
        pack=resolved_pack,
        entity_type_column="cp_entity_type",
        group_revenue=pl.col("cp_group_annual_revenue"),
        group_assets=pl.col("cp_group_total_assets"),
    )
    # Art. 147A(1)(b): genuine institution exposures → F-IRB only (no
    # A-IRB). Keys on exposure_class_irb. The institution-typed RGLAs / PSEs
    # (rgla_institution / pse_institution) are NOT institutions under Basel 3.1:
    # PS1/26 Art. 147(3)(c)-(e) put them in the central-government class
    # (``exposure_class_irb`` CGCB, P1.303), and ``b31_sa_only`` below forces
    # them to SA under Art. 147A(1)(a).
    b31_institution_no_airb = pl.col("exposure_class_irb") == ExposureClass.INSTITUTION.value
    # Art. 147(4C)(a): a row in the specialised-lending subclass is never in
    # (c)(ii), whichever (b) limb its obligor meets. ``exposure_class`` is the
    # carrier the decision ladder's SL branches read (``is_sl``), so the two
    # agree on which rows are specialised lending.
    is_sl_subclass = pl.col("exposure_class").eq_missing(ExposureClass.SPECIALISED_LENDING.value)
    b31_financial_or_large = (is_fse | is_large_corp) & ~is_sl_subclass
    b31_airb_blocked = b31_financial_or_large | b31_institution_no_airb

    # Art. 147A(1)(a) read with Art. 147(3)(c)-(e): central governments,
    # central banks and the quasi-sovereign entity types (regional govts,
    # local authorities, PSEs) → SA only. Points (c)-(e) are assigned to
    # the quasi-sovereign class UNCONDITIONALLY — the "0% SA RW" qualifier
    # binds only the Art. 147(3)(g) international-organisations limb — so
    # the institution-typed rgla_institution / pse_institution are in scope
    # (this supersedes the CRR-era Art. 147(4)(b) "treated as institutions"
    # routing). See ``B31_SOVEREIGN_LIKE_ENTITY_TYPES`` for the full list.
    # This is the only sovereign-class SA gate in the classifier (the org-wide
    # ``IRBPermissions.full_irb_b31()`` table separately grants these classes
    # SA only), and it is keyed on entity type alone: Art. 147A(1)(a) has no
    # currency, country or funding limb (P1.357 deleted a currency-keyed
    # duplicate that this gate fully subsumed). It stays complete only while
    # every entity type the rulepack maps to the CGCB / RGLA / PSE / MDB SA
    # class is in the tuple — pinned by
    # tests/contracts/test_sovereign_approach_gate.py.
    b31_sa_only = pl.col("cp_entity_type").is_in(list(B31_SOVEREIGN_LIKE_ENTITY_TYPES))

    # Art. 155 / CRE60 / PRA PS1/26: equity exposures are SA-only under
    # Basel 3.1 (IRB equity approaches withdrawn from 1 Jan 2027). Block
    # both A-IRB and F-IRB so the decision ladder falls through to the
    # equity branch in ``_build_approach_expr``.
    b31_equity_sa_only = pl.col("exposure_class_irb") == ExposureClass.EQUITY.value
    b31_sa_only_combined = b31_sa_only | b31_equity_sa_only

    new_airb = airb_expr & ~b31_airb_blocked & ~b31_sa_only_combined
    new_firb_clear = firb_clear_expr | (firb_expr & b31_airb_blocked)
    new_firb = firb_expr & ~b31_sa_only_combined
    return new_airb, new_firb, new_firb_clear


def _build_approach_expr(
    *,
    config: CalculationConfig,
    airb_expr: pl.Expr,
    firb_expr: pl.Expr,
    sl_airb: pl.Expr,
    sl_slotting: pl.Expr,
    sl_irb_permitted: pl.Expr,
    has_internal_rating: pl.Expr,
    has_airb_lgd: pl.Expr,
    retail_lgd_missing: pl.Expr,
    retail_rung_exempt: pl.Expr,
    pack: ResolvedRulepack | None = None,
) -> pl.Expr:
    """Compose the ``pl.when`` decision ladder for ``approach``.

    ``has_airb_lgd`` is the SL A-IRB rung's LGD requirement (an own estimate,
    or an LGD the rule supplies); ``retail_lgd_missing`` is the managed-as-retail
    rung's (no lending ``lgd``: a retail-eligible exposure needs an own estimate);
    ``retail_rung_exempt`` the rows that rung does not hold — a rule-set row that
    keeps its class with an own LGD (not retail-eligible: a non-SME's corporate
    receivable) where the A-IRB rung takes it (``_retail_rung_exempt_expr``).

    Branch order (top wins):
    1. Own-funds lines (settlement risk, CCP default fund) → SA (CC-08)
    2. Managed-as-retail without LGD → SA (except ``retail_rung_exempt``)
    3. CCP trade exposures → SA (CRE54.14-15)
    4. Basel 3.1 Art. 147A(1)(c) IPRE/HVCRE → slotting, where an IRB
       permission covers the row (``sl_irb_permitted``); otherwise the row
       falls through and, holding no SL permission, lands on SA
    5. SL A-IRB (PD + modelled LGD required, CRR Art. 153(1)-(4))
    6. SL slotting fallback (no internal rating required)
    7. A-IRB (model or org-wide, with B3.1 FSE/large-corp restriction applied)
    8. F-IRB (model or org-wide)
    9. Equity → EQUITY approach
    10. Otherwise → SA

    There is no sovereign-class branch: under Basel 3.1 the Art. 147A(1)(a)
    SA-only restriction has already removed A-IRB and F-IRB from every
    sovereign-like entity type (``_apply_b31_approach_restrictions``), so
    branches 7 and 8 cannot fire for one.

    Branch 1 is first because the row is not a credit exposure at all: its
    ``drawn_amount`` is an own-funds requirement (CRR Art. 378 "own funds
    requirement for settlement risk"; CCR (CRR) Part Art. 308(3) / 309(2) RWEA =
    own funds x 12.5), which only the SA chain's 12.5 pin converts correctly.
    Routed to IRB, FT1's 50,000 own funds became RWEA 45,764 (CRR) / 265,881
    (Basel 3.1) instead of 625,000.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack

    managed_as_retail_without_lgd = (
        (pl.col("cp_is_managed_as_retail") == True)  # noqa: E712
        & (pl.col("qualifies_as_retail") == True)  # noqa: E712
        & retail_lgd_missing
        & ~retail_rung_exempt
    )

    # Art. 147A(1)(c): IPRE/HVCRE → slotting only, overriding an F-IRB / A-IRB
    # permission — but only for a row an IRB permission covers. An SA-only firm
    # (Art. 107(1)) and an Art. 148/150 SA permission (limb (i)) keep SA.
    b31_ipre_hvcre_forced_slotting = pl.lit(False)
    if resolved_pack.feature("approach_restrictions_b31_applicable"):
        b31_ipre_hvcre_forced_slotting = (
            (pl.col("exposure_class") == ExposureClass.SPECIALISED_LENDING.value)
            & pl.col("sl_type").is_in(list(_B31_SLOTTING_ONLY_SL_TYPES))
            & sl_irb_permitted
        )

    # CCP exposures must always use SA (CRR Art. 300-311, CRE54)
    is_ccp = pl.col("cp_entity_type") == "ccp"

    is_sl = pl.col("exposure_class") == ExposureClass.SPECIALISED_LENDING.value

    return (
        pl.when(own_funds_line_expr())
        .then(pl.lit(ApproachType.SA.value))
        .when(managed_as_retail_without_lgd)
        .then(pl.lit(ApproachType.SA.value))
        .when(is_ccp)
        .then(pl.lit(ApproachType.SA.value))
        .when(b31_ipre_hvcre_forced_slotting)
        .then(pl.lit(ApproachType.SLOTTING.value))
        # SL A-IRB takes precedence over slotting (non-IPRE/HVCRE under B31).
        # Requires both PD and modelled LGD — without LGD, fall through to
        # slotting (CRR Art. 153(1)-(4) vs Art. 153(5)).
        .when(is_sl & sl_airb & has_internal_rating & has_airb_lgd)
        .then(pl.lit(ApproachType.AIRB.value))
        # SL slotting fallback (slotting does not require internal rating)
        .when(is_sl & sl_slotting)
        .then(pl.lit(ApproachType.SLOTTING.value))
        .when(airb_expr)
        .then(pl.lit(ApproachType.AIRB.value))
        .when(firb_expr)
        .then(pl.lit(ApproachType.FIRB.value))
        # Equity exposure class → EQUITY approach (routes to SA equity RW
        # logic; full equity treatment requires the dedicated
        # equity_exposures table).
        .when(pl.col("exposure_class") == ExposureClass.EQUITY.value)
        .then(pl.lit(ApproachType.EQUITY.value))
        .otherwise(pl.lit(ApproachType.SA.value))
        .alias("approach")
    )


@cites("CRR Art. 147")
@cites("CRR Art. 147(3)")
@cites("CRR Art. 147(5)")
@cites("PS1/26, paragraph 147")
def _align_irb_exposure_class(exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Align exposure_class with exposure_class_irb for IRB-routed rows.

    The IRB calculator reads ``exposure_class`` (not ``exposure_class_irb``)
    for correlation / LGD / floor selection, and the reporting projection reads
    it (as ``exposure_class_applied``) for the IRB templates' Art. 147(2) class
    key, so an IRB-routed row whose IRB class legitimately differs from its SA
    class must have ``exposure_class`` rewritten to the IRB value. Four entity
    populations diverge after ``sync_irb_exposure_class``; the first three are
    aligned here, the fourth is deliberately not:

    - rgla_* / pse_* rows, whose SA labels RGLA / PSE differ from the IRB
      CGCB / INSTITUTION class (CRR Art. 147(3)/147(4)(b)).
    - Art. 117(2) named MDBs and Art. 118 international organisations
      (``ZERO_RW_MDB_IO_ENTITY_TYPES``), whose SA labels MDB / INTERNATIONAL
      ORGANISATION are not Art. 147(2) classes at all: CRR Art. 147(3)(b)-(c)
      assign them to the central-government class (P1.303). Aligned, the IRB leg
      takes the central-government PD floor (CRR Art. 160(1) sets one only for
      corporates and institutions) and reports on the C 08.01 central-government
      sheet / C 09.02 row 0010. Under Basel 3.1 these rows never reach IRB
      (PS1/26 Art. 147A(1)(a); ``b31_sa_only``), so the limb cannot fire there
      and the SA-equivalent the output floor reads is untouched.
    - natural persons expelled from retail to CORPORATE by the CRR SA
      regulatory-retail monetary cap but kept in the IRB retail class (CRR
      Art. 147(5)(a)(i) / PS1/26 Art. 147(5)(a)(i) — the cap conditions the SME
      limb only). ``sync_irb_exposure_class`` restores their
      ``exposure_class_irb`` to RETAIL_OTHER; this step propagates it to
      ``exposure_class`` so the retail IRB formula applies. Under Basel 3.1 the
      divergence can run the other way (RE-03): a non-regulatory natural person
      stays SA RETAIL_OTHER (PS1/26 Art. 123(1)(a)) while an individually
      managed one is IRB CORPORATE (Art. 147(5)(c)); the same predicate aligns
      it to CORPORATE on the IRB leg.

    - CRR non-named ``mdb`` rows, whose IRB class is INSTITUTION (Art.
      147(4)(c)) while their SA class stays MDB — the
      ``crr_non_named_mdb_institution_irb_class`` pack Feature (P1.276).
      **This population is intentionally NOT aligned**, which is why the MDB limb
      above names the 0%-weighted types only and not ``MDB_IO_ENTITY_TYPES``.
      Under CRR every IRB formula parameter is identical across MDB /
      INSTITUTION — the correlation tuple is the same (``CORRELATION_PARAMS``;
      MDB falls through to CORPORATE), the FI 1.25x scalar reads
      ``requires_fi_scalar`` rather than the class, the F-IRB supervisory LGD
      keys on ``(collateral_type, seniority, is_fse)``, and the corporate floor
      arm an MDB takes equals the institution floor (Art. 160(1)). The IRB
      templates' institutions class is applied on the reporting side instead
      (``engine/aggregator/aggregator.py::_art147_reporting_class``, P1.366). If
      institution-specific IRB treatment is ever introduced, this omission stops
      being a no-op and this row population must be added to ``needs_alignment``.

    The aligned populations are gated on entity type (and, for natural persons,
    on the ``exposure_class_irb != exposure_class`` difference), never on the
    generic inequality, so QRRE / mortgage / SME subtyping is never reverted and
    the non-named MDB divergence stays unpropagated.
    """
    is_rgla_pse = pl.col("cp_entity_type").is_in(list(RGLA_PSE_ENTITY_TYPES))
    is_zero_rw_mdb_io = pl.col("cp_entity_type").is_in(list(ZERO_RW_MDB_IO_ENTITY_TYPES))
    natural_person_diverged = natural_person_expr() & (
        pl.col("exposure_class_irb") != pl.col("exposure_class")
    )
    needs_alignment = is_rgla_pse | is_zero_rw_mdb_io | natural_person_diverged
    return exposures.with_columns(
        pl.when(
            pl.col("approach").is_in([ApproachType.FIRB.value, ApproachType.AIRB.value])
            & needs_alignment
        )
        .then(pl.col("exposure_class_irb"))
        .otherwise(pl.col("exposure_class"))
        .alias("exposure_class")
    )
