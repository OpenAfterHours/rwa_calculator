"""
CRR rulebook pack — pre-Basel-3.1 cited regime entries.

Pipeline position:
    Amendment layer for the ``"crr"`` regime (``REGIME_PACKS["crr"] =
    ("common", "crr")``); overlaid on the common pack by
    ``rulebook/resolve.py``, overriding any colliding entry names.

Key responsibilities:
- Hold the CRR-specific proof-pack values: the IRB K scaling factor, the
  SME/infrastructure supporting-factor feature flag, and a small CQS->RW
  lookup demonstrating the ``LookupTable`` shape.

References:
- CRR Art. 153(1): IRB risk-weight scaling factor (1.06).
- CRR Art. 501: SME supporting factor (and Art. 501a infrastructure).
- CRR Art. 122: standardised corporate risk weights by credit-quality step.
"""

from __future__ import annotations

from decimal import Decimal

from rwa_calc.domain.enums import CQS, EquityType
from rwa_calc.rulebook.model import (
    CategoryMap,
    Citation,
    DecisionTable,
    Feature,
    FormulaParams,
    IntParam,
    LookupTable,
    ReportingTemplateSet,
    RuleEntry,
    ScalarParam,
)

ENTRIES: dict[str, RuleEntry] = {
    "irb_scaling_factor": ScalarParam(
        name="irb_scaling_factor",
        value=Decimal("1.06"),
        citation=Citation("CRR", "153(1)"),
    ),
    "supporting_factors": Feature(
        name="supporting_factors",
        enabled=True,
        citation=Citation("CRR", "501"),
    ),
    # CRR Art. 501/501a supporting-factor multipliers — the VALUES gated by the
    # `supporting_factors` Feature above. SME 0.7619 (<= threshold) / 0.85 (> threshold)
    # + infrastructure 0.75. Consumed in engine/supporting_factors.py (Decimal via
    # pack.formula(...).params for the scalar helpers, float via compile.formula_float_map
    # in apply_factors). The FX-derived SME exposure THRESHOLD stays config
    # (RegulatoryThresholds → S11c). Basel 3.1 removes these (all 1.0 — packs/b31.py).
    "supporting_factors_values": FormulaParams(
        name="supporting_factors_values",
        params={
            "sme_factor_under_threshold": Decimal("0.7619"),
            "sme_factor_above_threshold": Decimal("0.85"),
            "infrastructure_factor": Decimal("0.75"),
        },
        citation=Citation("CRR", "501", "SME 0.7619/0.85 + infrastructure 0.75 multipliers"),
    ),
    # CRR imposes no A-IRB own-estimate LGD floor (Art. 164 lets A-IRB firms model
    # LGD freely). The Feature gates the LGD-floor branch in engine/irb; Basel 3.1
    # overrides it to True (packs/b31.py). The lgd_floors bundle below is all-zero
    # under CRR so the gate and the values agree.
    "airb_lgd_floor": Feature(
        name="airb_lgd_floor",
        enabled=False,
        citation=Citation("CRR", "164", "no A-IRB own-estimate LGD floor under CRR"),
    ),
    # CRR Art. 164(4)/(5): portfolio-level minimum EAD-weighted-average LGD for
    # A-IRB retail exposures secured by real estate (residential 10% / commercial
    # 15%), excluding central-government-guaranteed exposures (164(4)). CRR has no
    # per-exposure A-IRB LGD floor (airb_lgd_floor off above), so this
    # portfolio-level backstop is the live CRR check; the aggregator emits a
    # monitoring WARNING on breach (never an RWA/LGD mutation). Basel 3.1's own
    # per-exposure airb_lgd_floor supersedes it, so b31.py disables this Feature.
    "crr_retail_re_portfolio_lgd_floor": Feature(
        name="crr_retail_re_portfolio_lgd_floor",
        enabled=True,
        citation=Citation(
            "CRR", "164", "(4)/(5) portfolio-level EW-avg LGD floor for A-IRB retail RE"
        ),
    ),
    "retail_residential_re_portfolio_lgd_floor": ScalarParam(
        name="retail_residential_re_portfolio_lgd_floor",
        value=Decimal("0.10"),
        citation=Citation("CRR", "164", "(4) residential-RE portfolio EW-avg LGD floor 10%"),
    ),
    "retail_commercial_re_portfolio_lgd_floor": ScalarParam(
        name="retail_commercial_re_portfolio_lgd_floor",
        value=Decimal("0.15"),
        citation=Citation("CRR", "164", "(4) commercial-RE portfolio EW-avg LGD floor 15%"),
    ),
    # IRB maturity (M) regime treatments — Features gate only the on/off regime
    # branch; the numeric constants they gate (0.5y SFT supervisory M, the 1/365
    # one-day floor) stay engine literals. Consumed in engine/irb/transforms.py.
    "firb_sft_supervisory_maturity": Feature(
        name="firb_sft_supervisory_maturity",
        enabled=True,
        citation=Citation("CRR", "162(1)", "F-IRB fixed 0.5y supervisory M for repo-style SFTs"),
    ),
    # Art. 162(1) exists under CRR, so its fixed 2.5y "all other exposures" M is
    # AVAILABLE here — but Art. 162(1) second sentence makes the choice between it
    # and the per-exposure Art. 162(2) M an Art. 143 permission matter. This Feature
    # therefore only says "the regime has the provision"; the firm-level election is
    # CalculationConfig.firb_fixed_maturity (default off, so the engine keeps the
    # date-derived Art. 162(2) M unless a firm opts in). B31 sets it False.
    "firb_fixed_supervisory_maturity": Feature(
        name="firb_fixed_supervisory_maturity",
        enabled=True,
        citation=Citation(
            "CRR", "162(1)", "fixed F-IRB supervisory M available (2.5y non-repo-style)"
        ),
    ),
    "one_day_maturity_floor": Feature(
        name="one_day_maturity_floor",
        enabled=True,
        citation=Citation(
            "CRR", "162(3)", "one-day M floor derivation for short-term trade finance"
        ),
    ),
    # CRR Art. 162(3)(b) "with a residual maturity of up to one year" — INCLUSIVE,
    # against PS1/26 Art. 162(3)(e) "less than one year" (strict).
    "one_day_floor_trade_residual_strict": Feature(
        name="one_day_floor_trade_residual_strict",
        enabled=False,
        citation=Citation("CRR", "162(3)", "(b) residual maturity of up to one year (inclusive)"),
    ),
    "revolving_uses_termination_maturity": Feature(
        name="revolving_uses_termination_maturity",
        enabled=False,
        citation=Citation(
            "CRR", "162", "revolving facilities use the standard M derivation under CRR"
        ),
    ),
    # CCR/SFT synthetic-row effective-maturity rung (Art. 162). Gates the new
    # ccr_effective_maturity carrier rung in engine/irb/transforms.py (the MNA &
    # one-day maturity floors for FCCM-SFT / SA-CCR synthetic IRB rows). Enabled
    # under BOTH regimes — only the CRR Art. 162(1) fixed 0.5y is regime-specific
    # (gated by firb_sft_supervisory_maturity); the sub-1y MNA floors and the
    # one-day override survive under Basel 3.1 (only Art. 162(1)/162(4) were deleted).
    # Declared in both packs (crr.py + b31.py) so pack.feature() never KeyErrors.
    "ccr_synthetic_maturity": Feature(
        name="ccr_synthetic_maturity",
        enabled=True,
        citation=Citation("CRR", "162", "CCR/SFT synthetic-row MNA & one-day maturity floors"),
    ),
    # CRR Art. 162(2)(c)/(d): the 10BD/5BD intermediate maturity floors apply to
    # collateralised derivs / repos merely "subject to a master netting agreement"
    # — NO daily-re-margining condition under CRR. So the daily condition is NOT
    # required here (enabled=False). Basel 3.1 162(2A)(c)/(d) ADDED a "daily
    # re-margin OR revaluation + prompt-liquidation" condition (b31.py = True).
    # Declared in both packs (KeyError-safety).
    "mna_intermediate_floor_requires_daily_condition": Feature(
        name="mna_intermediate_floor_requires_daily_condition",
        enabled=False,
        citation=Citation("CRR", "162(2)", "5BD/10BD MNA floors need no daily-re-margin condition"),
    ),
    # CRR Art. 153(3)/202-203 double-default treatment for guaranteed exposures —
    # removed under Basel 3.1. The election (config.enable_double_default) and the
    # 0.15+160xPD multiplier constant stay engine-side; only the regime gate moves.
    "double_default_treatment": Feature(
        name="double_default_treatment",
        enabled=True,
        citation=Citation("CRR", "153(3)", "double-default treatment (Art. 153(3), 202-203)"),
    ),
    # Own-LGD (A-IRB) beneficiaries are outside the Art. 201 eligible-provider list:
    # CRR Art. 108(2) routes CRM on an exposure with own LGD and conversion factor
    # estimates to Chapter 3 (Art. 161(3) / 164(2) recognise unfunded protection by
    # adjusting PD or LGD, subject to Art. 183's firm-specified guarantor types), and
    # the Art. 201 list (via Art. 194(5)) governs Chapter 4 only. So a natural-person
    # guarantor of an A-IRB exposure keeps parameter substitution. Basel 3.1
    # (packs/b31.py) has no Art. 108(2) route and sets it False. Gates the natural-
    # person limb in engine/crm/guarantor_eligibility.py::assign_guarantor_approach.
    "airb_ucp_outside_art_201": Feature(
        name="airb_ucp_outside_art_201",
        enabled=True,
        citation=Citation(
            "CRR", "108(2)", "own-LGD exposures take CRM under Chapter 3, outside Art. 201"
        ),
    ),
    # Art. 213(1)(c)(i) unfunded-credit-protection eligibility: CRR gates only the
    # unilateral-CANCELLATION arm (a guarantee the provider can unilaterally
    # cancel is ineligible). The "or change" limb is a PS1/26 addition, so this
    # Feature is disabled under CRR; Basel 3.1 (packs/b31.py) overrides it True.
    # Gates the change branch in engine/crm/protection_screen.py (screen_unfunded_protection).
    "ucp_unilateral_change_ineligible": Feature(
        name="ucp_unilateral_change_ineligible",
        enabled=False,
        citation=Citation(
            "CRR", "213", "(1)(c)(i) UCP ineligible if the provider can unilaterally cancel"
        ),
    ),
    # F-IRB senior unsecured supervisory LGD: CRR applies a flat 45% (Art. 161(1)(a))
    # with no financial-sector-entity split, so this is disabled. Basel 3.1 splits
    # senior unsecured into FSE 45% (Art. 161(1)(a)) vs non-FSE 40% (Art. 161(1)(aa)).
    # Gates the per-row FSE selection in engine/irb/formulas.py::apply_firb_lgd.
    "firb_fse_senior_lgd_split": Feature(
        name="firb_fse_senior_lgd_split",
        enabled=False,
        citation=Citation("CRR", "161(1)(a)", "flat 45% senior unsecured F-IRB LGD, no FSE split"),
    ),
    # IRB PD floors. CRR Art. 160(1) is exhaustive about its scope: "The PD of an
    # exposure to a corporate or an institution shall be at least 0,03 %" — there
    # is no central-government / central-bank limb, so ``sovereign`` is 0 (P1.277).
    # Retail is floored at the same 0.03% by a SEPARATE article, Art. 163(1) ("The
    # PD of an exposure shall be at least 0,03 %", retail sub-section). Basel 3.1
    # differentiates all of these (packs/b31.py). Consumed by
    # engine/irb/formulas.py::_pd_floor_expression via compile.formula_float_map.
    # (The values ARE all-equal under CRR; the "all-equal scalar shortcut" this
    # comment used to warn about was deleted by P1.277 — formulas.py:191-205 is
    # now an unconditional ladder, so uniformity is no longer load-bearing.)
    "pd_floors": FormulaParams(
        name="pd_floors",
        params={
            "corporate": Decimal("0.0003"),
            "corporate_sme": Decimal("0.0003"),
            # Art. 160(1) does not reach central governments or central banks.
            "sovereign": Decimal("0"),
            "institution": Decimal("0.0003"),
            "retail_mortgage": Decimal("0.0003"),
            "retail_other": Decimal("0.0003"),
            "retail_qrre_transactor": Decimal("0.0003"),
            "retail_qrre_revolver": Decimal("0.0003"),
        },
        citation=Citation(
            "CRR",
            "160(1)",
            "0.03% IRB PD floor for corporates and institutions only "
            "(retail floored separately by Art. 163(1); no CGCB floor)",
        ),
        # The four retail keys derive from Art. 163(1), not Art. 160(1) (P1.302).
        # Same numeric floor under CRR, different article — so this is provenance,
        # not a value change. ``sovereign`` is deliberately NOT overridden: its
        # Decimal("0") derives from Art. 160(1) NOT reaching central governments,
        # so 160(1) is its correct provenance.
        key_citations={
            key: Citation(
                "CRR",
                "163(1)",
                "0.03% IRB PD floor for retail exposures",
            )
            for key in (
                "retail_mortgage",
                "retail_other",
                "retail_qrre_transactor",
                "retail_qrre_revolver",
            )
        },
    ),
    # A-IRB LGD floors: all zero under CRR (no A-IRB LGD floor — see airb_lgd_floor
    # Feature). Basel 3.1 sets the Art. 161(5)/164(4) floors (packs/b31.py). Keyed
    # the same as contracts/config.py::LGDFloors so the engine projection is a
    # 1:1 byte-identical swap. Consumed by the LGD-floor builders in engine/irb.
    "lgd_floors": FormulaParams(
        name="lgd_floors",
        params={
            "unsecured": Decimal("0.0"),
            "subordinated_unsecured": Decimal("0.0"),
            "financial_collateral": Decimal("0.0"),
            "receivables": Decimal("0.0"),
            "commercial_real_estate": Decimal("0.0"),
            "residential_real_estate": Decimal("0.0"),
            "other_physical": Decimal("0.0"),
            "retail_rre": Decimal("0.0"),
            "retail_qrre_unsecured": Decimal("0.0"),
            "retail_other_unsecured": Decimal("0.0"),
            "retail_lgdu": Decimal("0.0"),
        },
        citation=Citation("CRR", "164", "no A-IRB own-estimate LGD floor under CRR (all zero)"),
    ),
    "corporate_cqs_rw": LookupTable(
        name="corporate_cqs_rw",
        entries={1: Decimal("0.20"), 2: Decimal("0.50")},
        key="cqs",
        citation=Citation("CRR", "122"),
        default=Decimal("1.00"),
    ),
    # SA base risk-weight tables: Basel 3.1 replaces the CRR Art. 112-134 tables
    # with the PS1/26 revised set (corporate Table 6 CQS3 100%->75%, institution
    # ECRA/SCRA, etc.) — see packs/b31.py. The Feature gates the combined-CQS
    # table selection in engine/sa/risk_weights.py::_prepare_risk_weight_lookup
    # and (S6c) the shared guarantor-RW builder; the table VALUES stay in
    # data/tables/{crr,b31}_risk_weights.py. CRR uses the original tables.
    "sa_revised_risk_weight_tables": Feature(
        name="sa_revised_risk_weight_tables",
        enabled=False,
        citation=Citation(
            "CRR",
            "122",
            "original SA risk-weight tables (Art. 112-134); ALSO gates the Art. 117(1) "
            "MDB schedule — CRR routes non-named MDBs to institution treatment",
        ),
    ),
    # SA risk-weight override LADDER dispatch (distinct from the base-table
    # Feature above): selects the whole when/then override sequence applied on
    # top of the base CQS join — institution ECRA/SCRA branches, covered-bond
    # derivation, real-estate handling, currency-mismatch hook and the Art. 128
    # high-risk reintroduction. CRR runs the original Art. 112-134 ladder
    # (_apply_crr_risk_weight_overrides); Basel 3.1 runs the PS1/26 revised ladder
    # (_apply_b31_risk_weight_overrides). Gates the top-level dispatch in
    # engine/sa/risk_weights.py::apply_risk_weights; the branch VALUES stay in the
    # helper functions / data/tables.
    "sa_revised_risk_weight_overrides": Feature(
        name="sa_revised_risk_weight_overrides",
        enabled=False,
        citation=Citation("CRR", "112", "original SA risk-weight override ladder (Art. 112-134)"),
    ),
    # PRA PS1/26 Art. 139(2B) disapplies inferred / issuer-level (non-issue-
    # specific) ECAI assessments for the SA specialised-lending routing — CRR has
    # no such disapplication. Gates the SL CQS-nulling in
    # engine/sa/risk_weights.py::_prepare_risk_weight_lookup.
    "sa_sl_inferred_rating_disapplied": Feature(
        name="sa_sl_inferred_rating_disapplied",
        enabled=False,
        citation=Citation("CRR", "139", "inferred/issuer-level ECAI assessments apply to SL"),
    ),
    # UK CRR Art. 138(1) has limbs (a)-(f) only: no implicit-government-support
    # prohibition (PRA PS1/26 adds (g) — see packs/b31.py). Gates
    # engine/hierarchy/ratings.py::disregard_implicit_support_ratings.
    "sa_implicit_support_ratings_disapplied": Feature(
        name="sa_implicit_support_ratings_disapplied",
        enabled=False,
        citation=Citation("CRR", "138", "(1)(a)-(f) only: no implicit-support limb"),
    ),
    # CRR has no SA project-finance phase weights (Art. 122B is Basel 3.1 only):
    # an unrated SL exposure is an Art. 122 corporate, so the supplied
    # project_phase is carried as-is and never defaulted. Gates
    # engine/classify/attributes.py::resolve_sl_project_phase.
    "sa_pf_phase_defaults_pre_operational": Feature(
        name="sa_pf_phase_defaults_pre_operational",
        enabled=False,
        citation=Citation("CRR", "122", "no SA project-finance phase weights"),
    ),
    # SA defaulted-exposure treatment (Art. 127): Basel 3.1 revises the unsecured
    # denominator basis (gross outstanding vs the CRR pre-provision ead_final) and
    # replaces CRR Art. 127(3)/(4) (100% on the Art. 125 / 126-secured share,
    # engine/sa/crr_real_estate.py::crr_defaulted_re_secured_share_expr) with a
    # residential-only non-income flat 100% — see packs/b31.py. The Feature gates
    # the whole regime block in
    # engine/sa/defaulted_rw.py::apply_defaulted_risk_weight.
    "sa_revised_defaulted_treatment": Feature(
        name="sa_revised_defaulted_treatment",
        enabled=False,
        citation=Citation(
            "CRR",
            "127",
            "CRR defaulted RW: pre-provision denominator; 100% on the Art. 125/126-secured share",
        ),
    ),
    # Basel-3.1-only SA post-RW adjustments — absent under CRR. The currency-
    # mismatch 1.5x multiplier (PS1/26 Art. 123B) and the due-diligence RW
    # override (PS1/26 Art. 110A) gate their whole functions in
    # engine/sa/rw_adjustments.py; the multiplier/cap/hedge-floor scalars and the
    # PS1/26 commencement-date check stay engine-side.
    "sa_currency_mismatch_multiplier": Feature(
        name="sa_currency_mismatch_multiplier",
        enabled=False,
        citation=Citation("CRR", "123", "no currency-mismatch multiplier under CRR"),
    ),
    "sa_due_diligence_override": Feature(
        name="sa_due_diligence_override",
        enabled=False,
        citation=Citation("CRR", "110", "no Art. 110A due-diligence RW override under CRR"),
    ),
    # PS1/26 Art. 114(2A): an unrated central bank is weighted on the ECAI
    # assessment of the central government of its jurisdiction. CRR Art. 114 has
    # NO paragraph 2A — it runs 1, 2, 3, 4 (5/6 deleted) and 7 — so an unrated
    # central bank stays on the Art. 114(1) 100% fallback here. Only this limb is
    # regime-specific: the Art. 114(3) ECB 0% exists in both frameworks and is
    # deliberately NOT Feature-gated (see ecb_zero_rw in packs/common.py).
    "central_bank_uses_sovereign_cqs": Feature(
        name="central_bank_uses_sovereign_cqs",
        enabled=False,
        citation=Citation("CRR", "114", "no Art. 114(2A) central-bank/sovereign CQS read-across"),
    ),
    # CRR Art. 113(6) core-UK-group 0% risk weight. With PRA permission an
    # institution may assign a 0% risk weight to exposures to counterparties in
    # the same "core UK group" (same prudential consolidation, established in the
    # UK, no impediment to the prompt transfer of own funds). It is an
    # individual-basis treatment: on a consolidated / sub-consolidated run the
    # intragroup rows are eliminated before weighting, so the 0% only bites solo.
    # The Feature carries the regime story (enabled under BOTH regimes — PS1/26
    # retains the permission, so check 17 gates on the Feature, never on is_crr);
    # the scope resolver computes the per-row eligibility carrier
    # (intragroup_zero_rw_eligible) and the SA final-RW override in
    # engine/sa/rw_adjustments.py::apply_intragroup_zero_rw reads the 0% value
    # below. SA-routed rows only — lending, SA-CCR netting sets and SFTs (no
    # regime excludes counterparty credit risk), never a subordinated row (the
    # article's CET1 / AT1 / T2 carve-out) nor the equity frame. IRB rows reach
    # SA via the Art. 150(1)(e) PPU route, so they are out of scope here.
    "intragroup_zero_rw": Feature(
        name="intragroup_zero_rw",
        enabled=True,
        citation=Citation("CRR", "113", "(6) core-UK-group 0% RW permission (individual basis)"),
    ),
    "intragroup_zero_rw_pct": ScalarParam(
        name="intragroup_zero_rw_pct",
        value=Decimal("0.00"),
        citation=Citation("CRR", "113", "(6) 0% RW for core-UK-group intragroup exposures"),
    ),
    # SA RE loan-split regime gates (engine/re_split/flagging.py, run inside
    # the classifier stage). CRR Art. 125/126 vs PS1/26 Art. 124F/124H. Each gates one
    # regulatory limb of the split decision; the split LTV/RW parameter VALUES live in
    # data/tables/re_split_parameters.py (the splitter call-site migration is S9g).
    "sa_re_split_cre_rental_coverage_required": Feature(
        name="sa_re_split_cre_rental_coverage_required",
        enabled=True,
        citation=Citation("CRR", "126", "CRE split requires the rental-coverage test (>=1.5x)"),
    ),
    "sa_re_split_art_124_4_all_or_nothing": Feature(
        name="sa_re_split_art_124_4_all_or_nothing",
        enabled=False,
        citation=Citation("CRR", "124", "no Art. 124(4) all-or-nothing mixed-RE rule under CRR"),
    ),
    "sa_re_split_whole_loan_path_applies": Feature(
        name="sa_re_split_whole_loan_path_applies",
        enabled=False,
        citation=Citation("CRR", "126", "no Art. 124H(3) whole-loan CRE path; all eligible split"),
    ),
    # No CRR equivalent of the PS1/26 Art. 124G whole-loan Table 6B: a residential
    # exposure failing Art. 125(2)(b) gets no Art. 125 35% part (Art. 124(1)), so a
    # dependent RRE exposure is not reclassified into the real-estate class (P1.262).
    "sa_re_split_income_rre_whole_loan_path_applies": Feature(
        name="sa_re_split_income_rre_whole_loan_path_applies",
        enabled=False,
        citation=Citation("CRR", "125", "no materially-dependent residential whole-loan table"),
    ),
    # No CRR equivalent of the PS1/26 Art. 124I whole-loan weight either: a commercial
    # exposure failing Art. 126(2)(b) gets no Art. 126 50% part (Art. 124(1)), so a
    # dependent exposure on untyped property is not reclassified (P1.262 round 9).
    "sa_re_split_income_untyped_cre_whole_loan_path_applies": Feature(
        name="sa_re_split_income_untyped_cre_whole_loan_path_applies",
        enabled=False,
        citation=Citation("CRR", "126", "no materially-dependent commercial whole-loan table"),
    ),
    # RE loan-split parameter set selection (splitter, engine/re_split/
    # splitter.py): CRR Art. 125/126 LTV caps / RW (RRE 80%/35%, CRE 50%/50%,
    # rental-coverage flag) vs PS1/26 Art. 124F/124H (RRE 55%/20%, CRE 55%/60%,
    # prior-charge reduction). The VALUES live in data/tables/re_split_parameters.py;
    # re_split_parameters / _split_unified_frame keep their is_basel_3_1 bool param.
    "sa_re_split_revised_parameters": Feature(
        name="sa_re_split_revised_parameters",
        enabled=False,
        citation=Citation("CRR", "125", "CRR Art. 125/126 RE-split LTV caps and risk weights"),
    ),
    # SA RE loan-split secured-LTV caps — the preferential-RW LTV ceiling per
    # property type. CRR Art. 125 RRE 80% / Art. 126 CRE 50%. Consumed by
    # engine/re_split/params.py via compile.scalar_value; b31.py overrides
    # both with the PS1/26 Art. 124F/124H 55% values.
    "re_split_rre_secured_ltv_cap": ScalarParam(
        name="re_split_rre_secured_ltv_cap",
        value=Decimal("0.80"),
        citation=Citation("CRR", "125", "RRE preferential RW up to 80% LTV"),
    ),
    "re_split_cre_secured_ltv_cap": ScalarParam(
        name="re_split_cre_secured_ltv_cap",
        value=Decimal("0.50"),
        citation=Citation("CRR", "126", "CRE preferential RW up to 50% LTV"),
    ),
    # SA CCF schedule (CRR Art. 111 / Annex I categories). String-keyed by the
    # uppercase risk_type bucket; consumed in engine/ccf.py via lookup_float_map.
    # b31.py overrides this with the PS1/26 Table A1 values (OC 40% / LR 10%).
    "sa_ccf": LookupTable(
        name="sa_ccf",
        entries={
            "FR": Decimal("1.00"),
            "FRC": Decimal("1.00"),
            "MR": Decimal("0.50"),
            "MR_ISSUED": Decimal("0.50"),
            "OC": Decimal("0.50"),
            "MLR": Decimal("0.20"),
            "LR": Decimal("0.00"),
        },
        key="risk_type",
        citation=Citation(
            "CRR", "111", "SA CCFs (Annex I): FR/FRC 100%, MR/OC 50%, MLR 20%, LR 0%"
        ),
        # No table default. It was never read (engine/ccf.py compiles this via
        # lookup_float_map, which takes ``entries`` only), and the 0.50 it
        # carried restated the retired ``sa_ccf_default`` — a regime-invariant
        # residual that P1.267 refuted. The residual is Annex I item 1(k) under
        # CRR and Table A1 Row 3/5 under B31; it lives in
        # engine/ccf.py::_sa_ccf_residual, not in a shared table fallback.
    ),
    # Concrete OBS product -> CRR Annex I risk_type bucket (given effect by
    # Art. 111(1)). Category labels, not rates. NOT framework-invariant: Annex I
    # puts "documentary credits issued or confirmed" (2(a)) and "shipping
    # guarantees, customs and tax bonds" (2(b)(i)) in MEDIUM risk (50%), where
    # PS1/26 Table A1 row 6 gives both 20% — b31.py carries that map (CM-07 /
    # TR-04). Medium-risk ISSUED items take ``MR_ISSUED`` (the issued-item twin
    # of MR, numerically identical in every CRR carrier; ``MR`` is the NIF/RUF
    # commitment bucket). Only a documentary credit "in which underlying shipment
    # acts as collateral" or another self-liquidating transaction is medium/low
    # (3(a)(i), 20%): ``DOCUMENTARY_CREDIT_SHIPMENT_SECURED`` / ``TRADE_LC``.
    # An explicit ``risk_type`` always wins. Consumed in engine/ccf.py.
    "obs_product_to_risk_type": CategoryMap(
        name="obs_product_to_risk_type",
        key="obs_product",
        citation=Citation("CRR", "111", "Annex I OBS product -> risk_type bucket"),
        entries={
            # Full risk (Annex I 1): (a) credit-substitute guarantees, (c)
            # acceptances, (d) endorsements, (f) credit-substitute standby LCs.
            "ACCEPTANCE": "FR",
            "FINANCIAL_GUARANTEE": "FR",
            "AVAL": "FR",
            "ENDORSEMENT": "FR",
            "STANDBY_LC_CREDIT_SUBSTITUTE": "FR",
            # Full risk (Annex I 1(e)): transactions with recourse — a commitment.
            "FACTORING_FACILITY": "FRC",
            "INVOICE_DISCOUNT_FACILITY": "FRC",
            # Medium risk (Annex I 2(a), 2(b)(i)): issued items, 50%.
            "DOCUMENTARY_CREDIT": "MR_ISSUED",
            "SHIPPING_GUARANTEE": "MR_ISSUED",
            "CUSTOMS_BOND": "MR_ISSUED",
            "TAX_BOND": "MR_ISSUED",
            # Medium/low risk (Annex I 3(a)(i)): shipment-collateralised documentary
            # credits and other self-liquidating trade transactions, 20%.
            "DOCUMENTARY_CREDIT_SHIPMENT_SECURED": "MLR",
            "TRADE_LC": "MLR",
            # Medium/low risk (Annex I 3(a)(ii)-(iii)): warranties incl. tender and
            # performance bonds and associated advance payment / retention
            # guarantees; non-credit-substitute standby LCs, 20%.
            "PERFORMANCE_BOND": "MLR",
            "WARRANTY": "MLR",
            "TENDER_BOND": "MLR",
            "BID_BOND": "MLR",
            "ADVANCE_PAYMENT_GUARANTEE": "MLR",
            "RETENTION_GUARANTEE": "MLR",
            "STANDBY_LC_NON_CREDIT_SUBSTITUTE": "MLR",
        },
    ),
    # CRR Art. 166(10) F-IRB residual fallback for issued OBS items not in scope
    # of Art. 166(8). Selected by the engine when is_obs_commitment=False.
    "firb_obs_fallback_ccf": LookupTable(
        name="firb_obs_fallback_ccf",
        entries={
            "FR": Decimal("1.00"),
            "FRC": Decimal("1.00"),
            "MR": Decimal("0.50"),
            "MR_ISSUED": Decimal("0.50"),
            "OC": Decimal("0.50"),
            "MLR": Decimal("0.20"),
            "LR": Decimal("0.00"),
        },
        key="risk_type",
        citation=Citation("CRR", "166", "(10) F-IRB fallback: FR 100%, MR/OC 50%, MLR 20%, LR 0%"),
        default=Decimal("0.50"),
    ),
    # CRR Art. 166(8) bespoke F-IRB CCFs.
    "firb_trade_lc_ccf": ScalarParam(
        name="firb_trade_lc_ccf",
        value=Decimal("0.20"),
        citation=Citation("CRR", "166", "(8)(b) short-term trade LC from movement of goods"),
    ),
    "firb_credit_line_ccf": ScalarParam(
        name="firb_credit_line_ccf",
        value=Decimal("0.75"),
        citation=Citation("CRR", "166", "(8)(d) credit lines / NIFs / RUFs"),
    ),
    # Slotting (supervisory specialised-lending) risk-weight + EL-rate tables:
    # Basel 3.1 (PRA PS1/26 Art. 153(5) Table A / CRE33) revises them with HVCRE
    # and PF pre-operational splits — see packs/b31.py. The Feature selects the
    # CRR vs B31 table family in engine/slotting/transforms.py (apply_slotting_
    # weights / apply_el_rates); the VALUES stay in data/tables/{crr,b31}_slotting.
    "slotting_guarantee_substitution": Feature(
        name="slotting_guarantee_substitution",
        enabled=True,
        citation=Citation(
            "CRR",
            "235",
            "RW substitution applied to slotting by analogy (operator "
            "decision 2026-07-12): the CRR black-letter scoping is UNSETTLED "
            "(Art. 235 textually SA-scoped; Art. 236 needs a guarantor PD; "
            "Art. 161(3) A-IRB-only) but COREP Annex II para 43 expects "
            "substitution flows on slotting rows and zero relief mis-states "
            "the risk; covered-part EL zeroing mirrors the IRB SA-guarantor "
            "precedent. Flip enabled=False to restore zero relief",
        ),
    ),
    "slotting_fccm_adjusts_exposure": Feature(
        name="slotting_fccm_adjusts_exposure",
        enabled=False,
        citation=Citation("CRR", "166", "Legacy IRB exposure value"),
    ),
    "slotting_revised_tables": Feature(
        name="slotting_revised_tables",
        enabled=False,
        citation=Citation(
            "CRR", "153(5)", "UK CRR single slotting table (HVCRE Table 2 not onshored)"
        ),
    ),
    # CRR specialised-lending slotting risk weights (Art. 153(5)) + EL rates
    # (Art. 158(6) Table B). String-keyed by SlottingCategory value; consumed by
    # engine/slotting/transforms.py via compile.lookup_float_map for Polars
    # replace_strict. UK CRR onshored a single weight table (HVCRE Table 2 not
    # onshored); the engine keeps HVCRE keys for audit symmetry. b31.py overrides
    # these with the PS1/26 Table A / Table B values. (Art. 158 was omitted from
    # UK CRR by SI 2021/1078 — the EL citation is soft-allowlisted in arch_check.)
    "slotting_rw_base": LookupTable(
        name="slotting_rw_base",
        entries={
            "strong": Decimal("0.70"),
            "good": Decimal("0.90"),
            "satisfactory": Decimal("1.15"),
            "weak": Decimal("2.50"),
            "default": Decimal("0.00"),
        },
        key="slotting_category",
        citation=Citation("CRR", "153(5)", "slotting RW, remaining maturity >= 2.5y"),
        default=Decimal("1.15"),
    ),
    "slotting_rw_short": LookupTable(
        name="slotting_rw_short",
        entries={
            "strong": Decimal("0.50"),
            "good": Decimal("0.70"),
            "satisfactory": Decimal("1.15"),
            "weak": Decimal("2.50"),
            "default": Decimal("0.00"),
        },
        key="slotting_category",
        citation=Citation("CRR", "153(5)", "slotting RW, remaining maturity < 2.5y"),
        default=Decimal("1.15"),
    ),
    "slotting_rw_hvcre": LookupTable(
        name="slotting_rw_hvcre",
        entries={
            "strong": Decimal("0.95"),
            "good": Decimal("1.20"),
            "satisfactory": Decimal("1.40"),
            "weak": Decimal("2.50"),
            "default": Decimal("0.00"),
        },
        key="slotting_category",
        citation=Citation("CRR", "153(5)", "HVCRE slotting RW, remaining maturity >= 2.5y"),
        default=Decimal("1.15"),
    ),
    "slotting_rw_hvcre_short": LookupTable(
        name="slotting_rw_hvcre_short",
        entries={
            "strong": Decimal("0.70"),
            "good": Decimal("0.95"),
            "satisfactory": Decimal("1.40"),
            "weak": Decimal("2.50"),
            "default": Decimal("0.00"),
        },
        key="slotting_category",
        citation=Citation("CRR", "153(5)", "HVCRE slotting RW, remaining maturity < 2.5y"),
        default=Decimal("1.15"),
    ),
    "slotting_el_base": LookupTable(
        name="slotting_el_base",
        entries={
            "strong": Decimal("0.004"),
            "good": Decimal("0.008"),
            "satisfactory": Decimal("0.028"),
            "weak": Decimal("0.08"),
            "default": Decimal("0.50"),
        },
        key="slotting_category",
        citation=Citation("CRR", "158(6)", "slotting EL rate, remaining maturity >= 2.5y"),
        default=Decimal("0.028"),
    ),
    "slotting_el_short": LookupTable(
        name="slotting_el_short",
        entries={
            "strong": Decimal("0.0"),
            "good": Decimal("0.004"),
            "satisfactory": Decimal("0.028"),
            "weak": Decimal("0.08"),
            "default": Decimal("0.50"),
        },
        key="slotting_category",
        citation=Citation("CRR", "158(6)", "slotting EL rate, remaining maturity < 2.5y"),
        default=Decimal("0.028"),
    ),
    "slotting_el_hvcre": LookupTable(
        name="slotting_el_hvcre",
        entries={
            "strong": Decimal("0.004"),
            "good": Decimal("0.004"),
            "satisfactory": Decimal("0.028"),
            "weak": Decimal("0.08"),
            "default": Decimal("0.50"),
        },
        key="slotting_category",
        citation=Citation("CRR", "158(6)", "HVCRE slotting EL rate (flat, no maturity split)"),
        default=Decimal("0.028"),
    ),
    # Equity: under Basel 3.1 the IRB equity approaches (Art. 155(2) IRB Simple /
    # Art. 155(3) PD-LGD) are removed — all equity uses SA (CRE20.58-62). The
    # Feature gates the approach selection + the COREP transitional-approach label
    # in engine/equity/calculator.py.
    "equity_irb_approaches_available": Feature(
        name="equity_irb_approaches_available",
        enabled=True,
        citation=Citation("CRR", "155", "IRB equity approaches (Simple / PD-LGD) available"),
    ),
    # Equity SA risk weights: CRR Art. 133(2) 100% flat (250% Art. 48(4), CIU
    # 1250% Art. 132) vs Basel 3.1 Art. 133(3)-(5) 250%/400%/150%. The Feature
    # selects the CRR vs B31 SA-equity RW method; the VALUES stay in
    # data/tables/{crr,b31}_equity_rw.py.
    "equity_revised_sa_risk_weights": Feature(
        name="equity_revised_sa_risk_weights",
        enabled=False,
        citation=Citation("CRR", "133", "CRR Art. 133(2) 100% flat equity SA RW"),
    ),
    # CRR Art. 165 supervisory parameters for the Art. 155(3) PD/LGD equity
    # approach, consumed by engine/equity/calculator.py. CRR-only: Basel 3.1
    # removes the IRB equity approaches (equity_irb_approaches_available is False
    # under b31), so these have no b31 counterpart and are read only on the CRR
    # path. Decimals expressed as fractions (Decimal("0.0040") = 0.40%).
    "equity_pd_floors": FormulaParams(
        name="equity_pd_floors",
        params={
            "exchange_traded_long_term": Decimal("0.0009"),  # 0.09% Art. 165(1)(a)
            "non_exchange_regular_cashflow": Decimal("0.0009"),  # 0.09% Art. 165(1)(b)
            "exchange_traded": Decimal("0.0040"),  # 0.40% Art. 165(1)(c)
            "other": Decimal("0.0125"),  # 1.25% Art. 165(1)(d)
        },
        citation=Citation("CRR", "165", "(1) minimum PDs by equity sub-type"),
    ),
    "equity_pd_lgd_lgd": FormulaParams(
        name="equity_pd_lgd_lgd",
        params={
            "private_equity_diversified": Decimal("0.65"),  # 65% Art. 165(2)
            "other": Decimal("0.90"),  # 90% Art. 165(2)
        },
        citation=Citation("CRR", "165", "(2) supervisory LGD 65% diversified PE / 90% other"),
    ),
    "equity_pd_lgd_maturity": ScalarParam(
        name="equity_pd_lgd_maturity",
        value=Decimal("5.0"),
        citation=Citation("CRR", "165", "(3) fixed maturity M = 5 years"),
    ),
    "equity_pd_lgd_no_default_info_scaling": ScalarParam(
        name="equity_pd_lgd_no_default_info_scaling",
        value=Decimal("1.5"),
        citation=Citation("CRR", "155(3)", "1.5x RW scaling absent Art. 178 default data"),
    ),
    # Equity SA risk weights (CRR Art. 133(2) 100% flat / Art. 132(2) CIU 1250% /
    # central bank 0%). The equity_revised_sa_risk_weights Feature selects CRR vs
    # B31; packs/b31.py OVERRIDES this entry with the Art. 133(3)-(5) table. Enum
    # (EquityType)-keyed; consumed by engine/equity/calculator.py and
    # engine/sa/risk_weights.py via compile.lookup_float_map.
    "equity_sa_risk_weights": LookupTable(
        name="equity_sa_risk_weights",
        entries={
            EquityType.CENTRAL_BANK: Decimal("0.00"),
            EquityType.SUBORDINATED_DEBT: Decimal("1.00"),
            EquityType.LISTED: Decimal("1.00"),
            EquityType.EXCHANGE_TRADED: Decimal("1.00"),
            EquityType.GOVERNMENT_SUPPORTED: Decimal("1.00"),
            EquityType.UNLISTED: Decimal("1.00"),
            EquityType.SPECULATIVE: Decimal("1.00"),
            EquityType.PRIVATE_EQUITY: Decimal("1.00"),
            EquityType.PRIVATE_EQUITY_DIVERSIFIED: Decimal("1.00"),
            EquityType.CIU: Decimal("12.50"),
            EquityType.OTHER: Decimal("1.00"),
        },
        key="equity_type",
        citation=Citation("CRR", "133", "Art. 133(2) 100% flat / Art. 132(2) CIU 1250%"),
        default=Decimal("1.00"),
    ),
    # CRR Art. 133(2): equity "assigned a 250 % risk weight in accordance with
    # Article 48(4)" -- the non-deducted amount of a significant investment in a
    # financial sector entity (Art. 48 now sits in the PRA Rulebook Own Funds
    # (CRR) Part). Art. 155(1) excludes such amounts from the IRB equity
    # approaches, so the weight applies on the SA, IRB-simple and PD/LGD paths
    # alike; consumed by engine/equity/calculator.py for legs flagged
    # ``is_significant_investment``. The Basel 3.1 pack carries its own entry of
    # the same name, cited to PS1/26 Art. 133(6)(c) (P1.393(b)).
    "equity_significant_investment_rw": ScalarParam(
        name="equity_significant_investment_rw",
        value=Decimal("2.50"),
        citation=Citation(
            "CRR", "133", "(2) 250% for amounts risk weighted under Art. 48(4) (sig. investments)"
        ),
    ),
    # IRB Simple equity risk weights (CRR Art. 155(2)): PE-diversified 190%,
    # exchange-traded 290%, all other 370%. CRR-only (Basel 3.1 removes IRB equity).
    "equity_irb_simple_risk_weights": LookupTable(
        name="equity_irb_simple_risk_weights",
        entries={
            EquityType.CENTRAL_BANK: Decimal("0.00"),
            EquityType.SUBORDINATED_DEBT: Decimal("3.70"),
            EquityType.PRIVATE_EQUITY_DIVERSIFIED: Decimal("1.90"),
            EquityType.PRIVATE_EQUITY: Decimal("3.70"),
            EquityType.EXCHANGE_TRADED: Decimal("2.90"),
            EquityType.LISTED: Decimal("2.90"),
            EquityType.GOVERNMENT_SUPPORTED: Decimal("3.70"),
            EquityType.UNLISTED: Decimal("3.70"),
            EquityType.SPECULATIVE: Decimal("3.70"),
            EquityType.CIU: Decimal("3.70"),
            EquityType.OTHER: Decimal("3.70"),
        },
        key="equity_type",
        citation=Citation("CRR", "155", "(2) IRB simple PE-div 190%/exch 290%/other 370%"),
        default=Decimal("3.70"),
    ),
    # IRB Simple equity expected-loss rates (Art. 158(7)): the EL amount is
    # EL rate x exposure value, paired with the Art. 155(2) simple RW bucket —
    # 0.8% for diversified PE (190%) and exchange-traded/listed (290%), 2.4% for
    # all other equity (370%). Central-bank equity (0% RW) carries no EL. Art. 158
    # was omitted from onshored UK CRR by SI 2021/1078 (soft-allowlisted in
    # arch_check); the live text is PRA Rulebook (CRR Firms) IRB Approach Part,
    # mirroring EU CRR Art. 158(7) / Annex VII Part I point 32. These EL amounts
    # are a disclosure quantity (COREP C08 / Pillar 3 IRB EL) and do NOT feed the
    # Art. 159 EL-vs-provisions comparison, which is limited to Art. 158(5),(6),(10).
    # CRR-only (Basel 3.1 removes IRB equity). Enum (EquityType)-keyed; consumed
    # by engine/equity/calculator.py via compile.lookup_float_map.
    "equity_irb_simple_el": LookupTable(
        name="equity_irb_simple_el",
        entries={
            EquityType.CENTRAL_BANK: Decimal("0.0"),
            EquityType.SUBORDINATED_DEBT: Decimal("0.024"),
            EquityType.PRIVATE_EQUITY_DIVERSIFIED: Decimal("0.008"),
            EquityType.PRIVATE_EQUITY: Decimal("0.024"),
            EquityType.EXCHANGE_TRADED: Decimal("0.008"),
            EquityType.LISTED: Decimal("0.008"),
            EquityType.GOVERNMENT_SUPPORTED: Decimal("0.024"),
            EquityType.UNLISTED: Decimal("0.024"),
            EquityType.SPECULATIVE: Decimal("0.024"),
            EquityType.CIU: Decimal("0.024"),
            EquityType.OTHER: Decimal("0.024"),
        },
        key="equity_type",
        citation=Citation("CRR", "158(7)", "IRB simple equity EL 0.8% div-PE/exch, 2.4% other"),
        default=Decimal("0.024"),
    ),
    # CRR Art. 155(2): non-trading-book short positions may net long positions in
    # the same stock only if the explicit hedge covers >= 1 year. Documentary
    # value-home (the netting logic lives in engine/equity/calculator.py).
    "equity_netting_min_hedge_years": ScalarParam(
        name="equity_netting_min_hedge_years",
        value=Decimal("1.0"),
        citation=Citation("CRR", "155(2)", "min 1y hedge tenor for short-position netting"),
    ),
    # Basel-3.1 capital-stack regime GATES, all absent under CRR (S11d). These
    # mirror the regime-derived `enabled` flags on contracts/config.py's
    # OutputFloorConfig / EquityTransitionalConfig / PostModelAdjustmentConfig —
    # the engine sources the on/off gate from these Features; the VALUES
    # (floor pct + transitional schedule, equity transitional RW schedule,
    # mortgage RW floor) and the firm ELECTIONS (institution_type/reporting_basis,
    # opt_out, PMA scalars) stay config-side. The aggregate output floor
    # (engine/aggregator), the PRA equity transitional (engine/equity), and
    # the IRB post-model adjustments (engine/irb/adjustments) are all Basel-3.1-only.
    "output_floor": Feature(
        name="output_floor",
        enabled=False,
        citation=Citation("CRR", "92", "no aggregate output floor under CRR"),
    ),
    "equity_transitional": Feature(
        name="equity_transitional",
        enabled=False,
        citation=Citation("CRR", "133", "no PRA equity transitional regime under CRR"),
    ),
    "post_model_adjustments": Feature(
        name="post_model_adjustments",
        enabled=False,
        citation=Citation("CRR", "153", "no post-model adjustment framework under CRR"),
    ),
    # Classifier Art. 147A IRB-approach restrictions: Basel 3.1 removes A-IRB for
    # FSE/large-corp/institution, forces sovereign-like + equity to SA, and routes
    # IPRE/HVCRE to slotting (PRA PS1/26 Art. 147A(1)) — none of which exist under
    # CRR. The Feature gates the whole Art. 147A restriction family in
    # engine/classify/{approach,audit}.py; the FX-derived thresholds those
    # branches read (sme_balance_sheet, large_corporate_revenue) stay config.
    "approach_restrictions_b31_applicable": Feature(
        name="approach_restrictions_b31_applicable",
        enabled=False,
        citation=Citation("CRR", "147", "no Art. 147A IRB approach restrictions under CRR"),
    ),
    # CRR Art. 161(2): "For dilution and default risk if an institution has received
    # permission from the competent authority to use own LGD estimates for corporate
    # exposures pursuant to Article 143 and it can decompose its EL estimates for
    # purchased corporate receivables into PDs and LGDs in a manner the competent
    # authority considers to be reliable, the LGD estimate for purchased corporate
    # receivables may be used." The counterpart of PS1/26 Art. 151(7)(b)'s exception:
    # an own-LGD (A-IRB) institution that cannot decompose applies the Art. 161(1)(e)-(g)
    # value, on the Art. 160(2)(a)/(b) or Art. 160(6) first-sentence PD. So a purchased
    # corporate receivable on a PD the engine derived needs no own LGD to take the A-IRB
    # rung (P1.348) — the route the org-wide path (P1.278) already gave it — unless the
    # obligor is in default: Art. 160(3) then sets the PD at 100%, which is not that PD
    # (Art. 161(1)(e)/(f): "not able to estimate PDs"), so it needs an own LGD. Where the
    # obligor is managed as retail it opens the managed-as-retail-without-LGD rung only for
    # a non-SME, whose receivable fails Art. 147(5)(a)(ii) and stays corporate (Art.
    # 147(7)), and only where the A-IRB rung takes it; an SME's receivable is retail-eligible
    # (Art. 147(5)(a)(ii)), and retail default risk takes an own LGD (Art. 164(1)).
    # On in both regimes; turning it off is the whole reversal.
    "airb_purchased_corporate_receivables_supervisory_lgd": Feature(
        name="airb_purchased_corporate_receivables_supervisory_lgd",
        enabled=True,
        citation=Citation(
            "CRR",
            "161(2)",
            "own LGD only on a reliable EL decomposition; otherwise 161(1)(e)-(g) on A-IRB",
        ),
    ),
    # CRR Art. 161(1)(g): "for dilution risk of purchased corporate receivables: 75 %" —
    # no PD condition, unlike Art. 161(1)(e)/(f) ("where an institution is not able to
    # estimate PDs ..."). So an F-IRB corporate dilution row holds the 75% whatever
    # supplied its PD, and that F-IRB landing is not a CLS017 demotion (P1.348). The PD
    # side is separate: Art. 160(6) sets the dilution PD equal to the EL estimate, so the
    # A-IRB rung supplies the 75% only on a derived PD in both regimes (not this Feature).
    "purchased_dilution_supervisory_lgd_requires_el_pd": Feature(
        name="purchased_dilution_supervisory_lgd_requires_el_pd",
        enabled=False,
        citation=Citation(
            "CRR",
            "161(1)(g)",
            "dilution LGD 75% with no PD condition",
        ),
    ),
    # CRR Art. 128 (150% high-risk class) was omitted from UK onshored CRR by
    # SI 2021/1078, so HIGH_RISK falls through to OTHER; Basel 3.1 re-introduces it.
    "b31_high_risk_class_applicable": Feature(
        name="b31_high_risk_class_applicable",
        enabled=False,
        citation=Citation(
            "CRR", "128", "Art. 128 high-risk class omitted from UK CRR (SI 2021/1078)"
        ),
    ),
    # CRR Art. 147(3)(b) admits only the Art. 117(2) named (0% RW) MDBs to the
    # central-government IRB class; Art. 147(4)(c) puts "exposures to multilateral
    # development banks which are not assigned a 0 % risk weight under Article 117"
    # in the INSTITUTIONS class. PS1/26 Art. 147(3)(f) drops that split (all MDBs
    # are quasi-sovereign there), so the reroute is CRR-only. Gates the
    # non-named-MDB IRB-class step in engine/classify/attributes.py
    # (entity_type_to_irb_class itself stays the framework-invariant base map).
    "crr_non_named_mdb_institution_irb_class": Feature(
        name="crr_non_named_mdb_institution_irb_class",
        enabled=True,
        citation=Citation(
            "CRR", "147", "Art. 147(4)(c) non-0% MDBs assigned to the institutions IRB class"
        ),
    ),
    # CRR Art. 147(4)(a)-(b) assign regional governments, local authorities and
    # PSEs "not treated as exposures to central governments" to the INSTITUTIONS
    # IRB class — the base map's value for rgla_institution / pse_institution — so
    # the Basel 3.1 reroute to the central-government class is off under CRR.
    # Gates the RGLA / PSE IRB-class step in engine/classify/attributes.py (P1.303).
    "b31_quasi_sovereign_irb_class_central_government": Feature(
        name="b31_quasi_sovereign_irb_class_central_government",
        enabled=False,
        citation=Citation(
            "CRR",
            "147",
            "Art. 147(4)(a)-(b) institution-treated RGLAs and PSEs are institutions",
        ),
    ),
    # Basel 3.1 Art. 124E(1)(b)/(2): natural-person RRE re-routed to income-
    # producing whole-loan above the three-property limit; no CRR equivalent.
    "b31_art_124e_three_property_limit_applies": Feature(
        name="b31_art_124e_three_property_limit_applies",
        enabled=False,
        citation=Citation("CRR", "124", "no natural-person three-property re-route under CRR"),
    ),
    # CRR has no "dependent unless an exception is shown" rule: non-dependence is a
    # condition the firm attests (Art. 125(2)(b) / 126(2)(b), through
    # ``is_qualifying_re`` and the income flag), so an unassessed income flag keeps
    # reading as not dependent.
    "re_unassessed_material_dependence_is_dependent": Feature(
        name="re_unassessed_material_dependence_is_dependent",
        enabled=False,
        citation=Citation("CRR", "126", "(2)(b) non-dependence is an attested condition"),
    ),
    # CRR keeps the loader-era precedence (P1.262 owner sign-off: CRR unchanged). One
    # property row is read per level (none pledged with beneficiary_type "contingent"),
    # an unreported flag on it still reads as "not dependent" AT THAT LEVEL and masks
    # a flag reported beside it, at a less specific level or on the loan row, and
    # a collateral frame still overwrites the loan row's ``property_type`` /
    # ``has_income_cover``. Not adopted here because CRR has no route for a dependent
    # RESIDENTIAL exposure outside the mortgage class: it would keep its counterparty
    # weight (CQS1 corporate 20%) instead of the Art. 124(1) 100% that applies where
    # Art. 125(2)(b) is not met, so surfacing more True flags would LOWER RWA for
    # obligors weighted below 35% (residual filed with P1.262).
    "re_unassessed_income_flag_defers_to_other_sources": Feature(
        name="re_unassessed_income_flag_defers_to_other_sources",
        enabled=False,
        citation=Citation("CRR", "125", "(2)(b) dependent RRE has no Art. 124(1) route yet"),
    ),
    # CRR keeps the loader-era reading of commercial security too (P1.262 owner
    # sign-off: CRR unchanged): the keep-first row of the most specific level, its
    # null read as not dependent. Non-dependence is an attested condition of Art.
    # 126(2)(b) ("the repayment of the facility shall not materially depend on any
    # cash flow generated by the underlying property"), with no default to apply.
    "re_commercial_dependence_reads_each_property": Feature(
        name="re_commercial_dependence_reads_each_property",
        enabled=False,
        citation=Citation("CRR", "126", "(2)(b) non-dependence is an attested condition"),
    ),
    # Basel 3.1 Art. 123A two-path retail qualification (SME auto-qualify + the
    # threshold/granularity limbs); CRR uses the single aggregate-exposure threshold
    # check only. Gates engine/classify/attributes.py::_build_qualifies_as_retail_expr.
    # The retail-exposure THRESHOLD it compares against is FX-derived and stays config
    # (RegulatoryThresholds → S11c); the enforce_retail_granularity election stays config.
    "retail_art_123a_two_path_applicable": Feature(
        name="retail_art_123a_two_path_applicable",
        enabled=False,
        citation=Citation("CRR", "123", "single aggregate-exposure retail threshold check"),
    ),
    # CRR Art. 123, last sub-paragraph: "Exposures that do not comply with the
    # criteria referred to in points (a) to (c) of the first subparagraph shall not
    # be eligible for the retail exposures class." So a RETAIL_OTHER row that fails
    # ``qualifies_as_retail`` LEAVES the retail class (-> CORPORATE). PS1/26 has no
    # such exit for natural persons (see packs/b31.py). Gates the branch in
    # engine/classify/subtypes.py::classify_exposure_subtypes (RE-03).
    "non_qualifying_retail_leaves_retail_class": Feature(
        name="non_qualifying_retail_leaves_retail_class",
        enabled=True,
        citation=Citation(
            "CRR", "123", "non-compliant exposures not eligible for the retail exposure class"
        ),
    ),
    # The CRR has no ADC weight, so a development loan to an SME is an ordinary SME
    # corporate exposure and Art. 501(2)(a) admits it to the SME supporting factor.
    # Gates engine/classify/subtypes.py::classify_exposure_subtypes (see packs/b31.py).
    "adc_exposure_leaves_the_sme_class": Feature(
        name="adc_exposure_leaves_the_sme_class",
        enabled=False,
        citation=Citation("CRR", "501", "(2)(a) SME exposures in the corporate class qualify"),
    ),
    # CRR regulatory monetary thresholds: the EUR source amounts (CRR Art. 123/123A/
    # 501/142(1)(4)) converted to GBP at the run's EUR/GBP rate. The pack holds the
    # FX-INVARIANT EUR bases; the engine applies × eur_gbp_rate (a market input that
    # stays on config/RunConfig, NOT a regulatory value) at the read site via
    # engine/thresholds.py::regulatory_threshold. The `regulatory_thresholds_fx_derived`
    # Feature (True under CRR) gates the ×rate. Mirrors
    # contracts/config.py::RegulatoryThresholds.crr field-for-field.
    "regulatory_thresholds": FormulaParams(
        name="regulatory_thresholds",
        params={
            "sme_turnover_threshold": Decimal("50000000"),  # EUR 50m (Art. 501 / 4(1)(128D))
            "sme_balance_sheet_threshold": Decimal("43000000"),  # EUR 43m (Rec 2003/361/EC)
            "sme_exposure_threshold": Decimal("2500000"),  # EUR 2.5m (Art. 501)
            "large_corporate_revenue_threshold": Decimal("0"),  # n/a under CRR
            "retail_max_exposure": Decimal("1000000"),  # EUR 1m (Art. 123(c))
            "qrre_max_limit": Decimal("100000"),  # EUR 100k (Art. 123)
            "lfse_total_assets_threshold": Decimal("70000000000"),  # EUR 70bn (Art. 142(1)(4))
        },
        citation=Citation("CRR", "123", "EUR monetary thresholds (× EUR/GBP rate → GBP)"),
    ),
    "regulatory_thresholds_fx_derived": Feature(
        name="regulatory_thresholds_fx_derived",
        enabled=True,
        citation=Citation("CRR", "123", "CRR thresholds are EUR amounts converted at the FX rate"),
    ),
    # Basel 3.1 Art. 147A(1) COREP corporate sub-class split (financial-large /
    # SME / other); CRR has no exposure_subclass reporting column.
    "b31_exposure_subclass_reporting_applies": Feature(
        name="b31_exposure_subclass_reporting_applies",
        enabled=False,
        citation=Citation("CRR", "147", "no COREP corporate exposure-subclass split under CRR"),
    ),
    # SME / large-FSE size-test shape (engine/classify/attributes.py
    # ::is_sme_by_size_expr, engine/classify/subtypes.py); Basel 3.1 overrides all
    # three. CRR Art. 4(1)(128D) defines SME by Commission Rec 2003/361/EC, whose
    # Annex Art. 2 admits a turnover OR a balance-sheet limb; the engine keeps its
    # strict turnover test (Art. 153(4) "less than EUR 50 million"). CRR
    # Art. 142(1)(4)(a) sizes a large FSE on total assets "calculated on an
    # individual or consolidated basis", so the entity's own assets stay the basis.
    "sme_size_assets_fallback": Feature(
        name="sme_size_assets_fallback",
        enabled=True,
        citation=Citation("CRR", "4(1)(128D)", "SME per Rec 2003/361/EC: turnover or assets"),
    ),
    # Art. 119(5) weights a comparably supervised financial institution as an
    # institution, so the entity type is enough and nothing is reported (CLS021).
    "financial_institution_scope_unproven": Feature(
        name="financial_institution_scope_unproven",
        enabled=False,
        citation=Citation("CRR", "119(5)", "financial institutions treated as institutions"),
    ),
    "sme_turnover_threshold_inclusive": Feature(
        name="sme_turnover_threshold_inclusive",
        enabled=False,
        citation=Citation("CRR", "153(4)", "SME turnover 'less than EUR 50 million' (strict)"),
    ),
    "lfse_assets_at_highest_consolidation": Feature(
        name="lfse_assets_at_highest_consolidation",
        enabled=False,
        citation=Citation("CRR", "142(1)(4)", "(a) assets on an individual or consolidated basis"),
    ),
    # Basel 3.1 derives FSE status from the Art. 153(2) multiplier flag (IRB Part
    # rule 1.3). CRR keeps the raw input: Art. 142(1)(5) defines the unregulated
    # FSE as "an entity that is not a regulated financial sector entity", not as a
    # subset of the Art. 4(1) FSE, and no CRR IRB treatment reads FSE status.
    "fi_scalar_population_is_fse": Feature(
        name="fi_scalar_population_is_fse",
        enabled=False,
        citation=Citation(
            "CRR", "142(1)(5)", "unregulated FSE not defined as a subset of the Art. 4(1) FSE"
        ),
    ),
    # IRB SME-correlation turnover basis (Art. 153(4)): CRR converts GBP turnover
    # to EUR via eur_gbp_rate then clips EUR 5-50m; Basel 3.1 uses GBP-native
    # thresholds directly (no FX conversion). The Feature selects the branch in
    # engine/irb/formulas.py::_correlation_expr_from_pd; the turnover threshold
    # VALUES (EUR 50m / GBP 44m / eur_gbp_rate) stay config-threaded (FX-derived,
    # → S11).
    "irb_correlation_sme_gbp_native": Feature(
        name="irb_correlation_sme_gbp_native",
        enabled=False,
        citation=Citation("CRR", "153(4)", "SME correlation converts GBP turnover to EUR"),
    ),
    # CCF regime gates (engine/ccf.py). firb_uses_sa_ccf: Basel 3.1 Art. 166C makes
    # F-IRB CCFs equal the SA CCFs (and routes SL slotting to SA); CRR uses the
    # Art. 166(8)+(10) bespoke/fallback CCFs. airb_ead_floor_applies: Basel 3.1
    # Art. 166D(5) adds the A-IRB EAD floor tests (on-BS EAD + 50% off-BS at F-IRB
    # CCF); CRR has none. Both gate only the branch — the SA/F-IRB CCF tables and the
    # 0.5 floor multiplier stay static data-layer constants.
    "firb_uses_sa_ccf": Feature(
        name="firb_uses_sa_ccf",
        enabled=False,
        citation=Citation("CRR", "166", "F-IRB uses Art. 166(8)+(10) bespoke/fallback CCFs"),
    ),
    "airb_ead_floor_applies": Feature(
        name="airb_ead_floor_applies",
        enabled=False,
        citation=Citation("CRR", "166", "no A-IRB EAD floor tests under CRR"),
    ),
    # PS1/26 Art. 166A(5) fixed 40% / 10% purchased-receivables commitment CCF has
    # no CRR counterpart: CRR Art. 166(8)(c) gives a revolving purchased-
    # receivables commitment that is unconditionally cancellable 0% (the LR
    # bucket) and otherwise the ordinary Art. 166(8)(d) / Annex I treatment.
    # Declared so pack.feature() never KeyErrors (see packs/b31.py).
    "irb_purchased_receivable_commitment_ccf_applies": Feature(
        name="irb_purchased_receivable_commitment_ccf_applies",
        enabled=False,
        citation=Citation(
            "CRR", "166", "(8)(c) no fixed purchased-receivables commitment CCF under CRR"
        ),
    ),
    # SA CCF table selection (CRR Annex I vs PS1/26 Table A1: OC 50→40%, LR 0→10%).
    # Distinct from firb_uses_sa_ccf (which decides WHETHER F-IRB uses SA CCFs); this
    # selects WHICH SA CCF table. Gates the pro-rata weighting basis in
    # engine/crm/provisions.py; sa_ccf_expression keeps its is_basel_3_1 bool param.
    "sa_revised_ccf_table": Feature(
        name="sa_revised_ccf_table",
        enabled=False,
        citation=Citation("CRR", "111", "CRR Annex I SA CCF table"),
    ),
    # SA-CCR transitional alpha add-on (PRA PS1/26 Art. 274(2A)): a Basel-3.1-only
    # phase-in (2027-2029) of the α=1.4 uplift for legacy CVA-exempt non-financial
    # counterparties carved out to α=1.0. CRR has no such add-on. The Feature gates
    # the whole add-on branch in engine/ccr/pipeline_adapter.py::_attach_transitional_
    # add_on (fed via the stage adapter); the phase fractions and the 0.4 alpha
    # uplift stay engine/data constants.
    "ccr_transitional_alpha_addon_applicable": Feature(
        name="ccr_transitional_alpha_addon_applicable",
        enabled=False,
        citation=Citation("CRR", "274", "no SA-CCR transitional alpha add-on under CRR"),
    ),
    # SA-CCR alpha (CCR (CRR) Part Art. 274(2), version in force to 31 Dec 2026):
    # "Exposure value = α · (RC + PFE) ... α = 1.4." — one alpha for every netting
    # set. The α = 1 non-financial / pension-scheme carve-out is new PS1/26 text
    # (Annex R Art. 274(2)), so it is off under CRR: alpha_applied is 1.4 whatever
    # the counterparty_type. Gates engine/ccr/pipeline_adapter.py::_attach_alpha_applied.
    "sa_ccr_alpha_nfc_carve_out_applicable": Feature(
        name="sa_ccr_alpha_nfc_carve_out_applicable",
        enabled=False,
        citation=Citation("CRR", "274(2)", "α = 1.4 for every counterparty; no NFC carve-out"),
    ),
    # BA-CVA (PS1/26 Credit Valuation Adjustment Risk Part Ch.4) is not in force
    # under CRR, whose CVA own funds are Title VI (Art. 381-386; the Art. 384
    # standardised method is not implemented). Declared explicitly so the
    # aggregation stage's regime gate reads a cited False instead of raising on
    # an absent entry — which it did for a CRR run carrying CVA inputs.
    "cva_ba_cva": Feature(
        name="cva_ba_cva",
        enabled=False,
        citation=Citation("CRR", "382", "CRR CVA risk is Title VI, not the PS1/26 BA-CVA"),
    ),
    # FCSM equity collateral (Art. 222(3)). The collateralised portion takes "the
    # risk weight that they would assign under Chapter 2 ... where the lending
    # institution had a direct exposure to the collateral instrument" — a DERIVED
    # weight, not a prescribed one, so it follows the regime's Chapter 2 equity
    # weight. Under CRR that is Art. 133(2)'s 100%. Art. 222(1) is the usage
    # restriction on electing the method and prescribes no weight at all.
    # Kept in step with ``equity_sa_risk_weights`` by
    # tests/unit/crm/test_p1_296_fcsm_equity_collateral_rw.py.
    "fcsm_equity_collateral_rw": ScalarParam(
        name="fcsm_equity_collateral_rw",
        value=Decimal("1.00"),
        citation=Citation(
            "CRR", "222(3)", "Chapter 2 weight for a direct equity holding (Art. 133(2), 100%)"
        ),
    ),
    # The Simple Method may not RAISE an exposure's RWEA (P1.346). Art. 222(3)
    # floors the collateralised portion at 20% and sets no ceiling, so collateral
    # weighted above the obligor (cross-currency cash against a 0% sovereign, a
    # 100% bond against a 20% institution) would lift the blend. CRR Art. 193(1),
    # read verbatim from legislation.gov.uk (current text), is MANDATORY and per
    # exposure: "No exposure in respect of which an institution obtains credit risk
    # mitigation shall produce a higher risk-weighted exposure amount ... than an
    # otherwise identical exposure in respect of which an institution has no credit
    # risk mitigation." Gates the whole-leg decline in
    # engine/sa/rw_adjustments.py::apply_fcsm_rw_substitution. Not an election
    # under CRR: switching it off would breach 193(1).
    "fcsm_decline_non_beneficial": Feature(
        name="fcsm_decline_non_beneficial",
        enabled=True,
        citation=Citation(
            "CRR", "193(1)", "mandatory: CRM may not raise an exposure's risk-weighted amount"
        ),
    ),
    # The unrated-institution sovereign RW floor does NOT exist under CRR.
    # Verified verbatim (crr.pdf PAGE_INDEX 119): UK CRR Art. 121 runs
    # (1) Table 5, (2) unrated-sovereign 100%, (3) <=3-month 20%, (4) trade
    # finance — then Art. 122. There is no (5) or (6). The floor is PS1/26
    # Art. 121(6) ("Notwithstanding paragraphs 2 to 5"), which modifies the
    # SCRA Grade A/B/C ladder that CRR does not have. CRR addresses the same
    # concern structurally instead: Art. 121(1) already DERIVES the weight from
    # the credit quality step of the institution's central government, so a
    # further floor on the sovereign weight has nothing to bite on.
    # Gates engine/sa/sovereign_floor.py (arch_check check 17).
    "sa_unrated_institution_sovereign_floor_applies": Feature(
        name="sa_unrated_institution_sovereign_floor_applies",
        enabled=False,
        citation=Citation("CRR", "121", "four paragraphs; no sovereign floor limb"),
    ),
    # CRR Art. 121(4) reaches only "trade finance exposures referred to in point
    # (b) of the second subparagraph of Article 162(3)", and point (b) is
    # "self-liquidating short-term trade finance transactions ... with a residual
    # maturity of up to one year" — INCLUSIVE, and RESIDUAL (not original). A
    # trade LC to an unrated institution with longer to run is an ordinary
    # Art. 121(1) Table 5 exposure. Read by
    # engine/sa/sovereign_derived.py::crr_art_121_4_trade_finance_expr on the
    # CRR override path only (PS1/26 replaced Art. 121 with SCRA).
    "sa_unrated_institution_trade_finance_max_residual_maturity_years": ScalarParam(
        name="sa_unrated_institution_trade_finance_max_residual_maturity_years",
        value=Decimal(1),
        citation=Citation(
            "CRR",
            "162(3)",
            "second subparagraph (b) trade finance residual maturity up to one year",
        ),
    ),
    # F-IRB collateral step-functions apply under CRR (Art. 230 Table 5): the
    # overcollateralisation divisor and the 30% C*/C** minimum threshold. Basel
    # 3.1 removes both (see packs/b31.py); the divisor/threshold values
    # themselves live regime-invariantly in packs/common.py.
    "firb_overcollateralisation_divisor_applies": Feature(
        name="firb_overcollateralisation_divisor_applies",
        enabled=True,
        citation=Citation("CRR", "230", "Table 5 overcollateralisation divisor applies"),
    ),
    "firb_min_collateralisation_threshold_applies": Feature(
        name="firb_min_collateralisation_threshold_applies",
        enabled=True,
        citation=Citation("CRR", "230", "30% C*/C** minimum collateralisation threshold applies"),
    ),
    # Currency-mismatch volatility adjustment (H_fx) on NON-financial collateral
    # (receivables, immovable property, other physical) under the F-IRB collateral
    # path. CRR Art. 230(1) tests "the ratio of the value of the collateral (C) to
    # the exposure value (E)" against the Table 5 C*/C** levels and names no
    # currency adjustment, and Art. 223(1)'s "adjustment reflecting currency
    # volatility" is scoped to "financial collateral for the purposes of the
    # Financial Collateral Comprehensive Method". So CRR keeps H_fx on financial
    # collateral only. Basel 3.1 enables it (packs/b31.py, PS1/26 Art. 230(1)(b)).
    # Gates the H_fx expression in engine/crm/haircuts.py (review CL-09).
    "fcm_hfx_applies_to_non_financial": Feature(
        name="fcm_hfx_applies_to_non_financial",
        enabled=False,
        citation=Citation(
            "CRR",
            "230",
            "(1) C compared with C*/C** with no currency-mismatch adjustment; Art. 223(1) "
            "currency volatility adjustment applies to financial collateral only",
        ),
    ),
    # AIRB LGD collateral method (PS1/26 Art. 169A/169B): Basel 3.1 introduces the
    # Foundation Collateral Method election and the Art. 169B LGD-modelling /
    # insufficient-data fallback that route AIRB exposures to the supervisory LGD
    # formula. CRR AIRB is free-form (own LGD always kept), so this is disabled.
    # Gates the AIRB-method branches in engine/crm/collateral.py.
    "airb_lgd_collateral_method_applicable": Feature(
        name="airb_lgd_collateral_method_applicable",
        enabled=False,
        citation=Citation("CRR", "181", "CRR AIRB own-LGD is free-form (no collateral method)"),
    ),
    # Canonical F-IRB supervisory LGD (CRR Art. 161 / Art. 230 Table 5). One
    # table at FIRB granularity (collateral_type, seniority, is_fse) — the
    # single source for both the IRB-direct lookups (S5) and the CRM-shape
    # simple-category projection (engine/crm/expressions.py::supervisory_lgd_values).
    # CRR has no FSE split, so is_fse True == False for unsecured senior; the
    # life_insurance row is CRM-only (Art. 232(2)(b)).
    "firb_supervisory_lgd": DecisionTable(
        name="firb_supervisory_lgd",
        key_names=("collateral_type", "seniority", "is_fse"),
        rows=(
            (("unsecured", "senior", False), Decimal("0.45")),
            (("unsecured", "senior", True), Decimal("0.45")),
            (("unsecured", "subordinated", False), Decimal("0.75")),
            (("covered_bond", "senior", False), Decimal("0.1125")),
            (("financial_collateral", "senior", False), Decimal("0.00")),
            (("financial_collateral", "subordinated", False), Decimal("0.00")),
            (("receivables", "senior", False), Decimal("0.35")),
            (("receivables", "subordinated", False), Decimal("0.65")),
            (("residential_re", "senior", False), Decimal("0.35")),
            (("residential_re", "subordinated", False), Decimal("0.65")),
            (("commercial_re", "senior", False), Decimal("0.35")),
            (("commercial_re", "subordinated", False), Decimal("0.65")),
            (("other_physical", "senior", False), Decimal("0.40")),
            (("other_physical", "subordinated", False), Decimal("0.70")),
            (("purchased_receivables", "senior", False), Decimal("0.45")),
            (("purchased_receivables", "subordinated", False), Decimal("1.00")),
            (("purchased_receivables", "dilution_risk", False), Decimal("0.75")),
            (("life_insurance", "senior", False), Decimal("0.40")),
        ),
        citation=Citation("CRR", "161", "F-IRB supervisory LGD (Art. 161 / Art. 230 Table 5)"),
    ),
    # On-balance-sheet netting perimeter (CRR Art. 195/205(a)/219). Selects the
    # pool / sibling-join / pro-rata-denominator keying in
    # engine/crm/netting.py::generate_netting_collateral.
    "on_bs_netting_perimeter_is_agreement": Feature(
        name="on_bs_netting_perimeter_is_agreement",
        enabled=True,
        citation=Citation(
            "CRR",
            "195",
            "Operator decision 2026-09-04: the netting agreement reference is "
            "the legal set-off boundary and defines the mutual-claims perimeter "
            "of Art. 195 where one agreement binds several entities jointly and "
            "severally, so a deposit offsets every positive-drawn loan under the "
            "same agreement whichever party to it holds the leg. Art. 205(a) "
            "enforceability 'in the event of the insolvency or bankruptcy of a "
            "counterparty' is the firm's attestation for every party under the "
            "reference, and a spanning agreement raises a CRM016 audit record "
            "so that attestation is evidenced. Direction (measured): enabling "
            "this is RWA-reducing — an SA exposure's E* falls by the netted "
            "deposit and an F-IRB exposure's LGD* falls with it. CRR Art. 92(3) "
            "has no output floor, so no S-TREA leg moves (the Basel 3.1 pack "
            "records how its S-TREA follows the SA funded-CRM election, P1.474). "
            "Flip enabled=False to restore the single-counterparty (P1.238) keying",
        ),
    ),
    # On-balance-sheet netting currency scope. UK CRR Art. 219 (legislation.gov.uk,
    # onshored text, read verbatim): "Loans to and deposits with the lending
    # institution subject to on-balance sheet netting are to be treated by that
    # institution as cash collateral for the purpose of calculating the effect of
    # funded credit protection for those loans and deposits of the lending
    # institution subject to on-balance sheet netting which are denominated in the
    # same currency." A deposit therefore protects only loans in its own
    # denomination; one in another currency is not cash collateral for them at all
    # (no H_fx route — Art. 223(1) applies to what is already collateral). Gates the
    # sibling match and pro-rata denominator in
    # engine/crm/netting.py::generate_netting_collateral. Direction, against the
    # previous cross-currency match-plus-H_fx: RWA-increasing where a deposit has no
    # same-currency loan under its perimeter (it now nets nothing); RWA-REDUCING in
    # a mixed-currency agreement, where the same-currency slice now lands whole and
    # un-haircut (EUR 200 deposit against EUR 600 + GBP 400 loans: total SA EAD
    # 809.05 -> 800).
    "on_bs_netting_same_currency_only": Feature(
        name="on_bs_netting_same_currency_only",
        enabled=True,
        citation=Citation(
            "CRR",
            "219",
            "on-B/S netting recognised as cash collateral only for loans and deposits "
            "denominated in the same currency",
        ),
    ),
    # Whether on-balance-sheet netting sets the EXPOSURE VALUE of an SA exposure when
    # the firm elects the Financial Collateral Simple Method (P1.462). UK CRR Art. 219
    # (legislation.gov.uk onshored text, read verbatim from the watchfire snapshot of
    # that page; docs/assets/crr.pdf was empty in the checkout): netted loans and deposits
    # "are to be treated by that institution as cash collateral for the purpose of
    # calculating the effect of funded credit protection". Under the Simple Method a
    # netted deposit is therefore Simple-Method cash collateral (Art. 222: 0% on the
    # covered part under the Art. 222(6) same-currency carve-out, subject to the
    # Art. 239(1) maturity gate), not a reduction in the exposure value. Disabled
    # here; enabled in packs/b31.py. Read by
    # engine/crm/simple_method.py::compute_fcsm_columns / undo_sa_ead_reduction.
    "on_bs_netting_sets_exposure_value_under_fcsm": Feature(
        name="on_bs_netting_sets_exposure_value_under_fcsm",
        enabled=False,
        citation=Citation(
            "CRR",
            "219",
            "netted loans and deposits are treated as cash collateral, so under the "
            "Financial Collateral Simple Method a netted deposit is Simple-Method cash",
        ),
    ),
    # Whether the Simple-Method Art. 239(1) gate compares a pledge with the
    # exposure's maturity CAPPED at five years (common scalar
    # ``crm_underlying_maturity_cap_years``) (P1.462). UK CRR Art. 238(1), read
    # verbatim from legislation.gov.uk: "Subject to a maximum of five years, the
    # effective maturity of the underlying shall be the longest possible remaining
    # time before the obligor is scheduled to fulfil its obligations". CRR Art. 238
    # is not scoped to any method, and Art. 239(1) - "under the Financial Collateral
    # Simple Method, where there is a mismatch between the maturity of the exposure
    # and the maturity of the protection, the collateral does not qualify" - reads
    # the exposure maturity it defines. So a 6y pledge qualifies against an 8y loan,
    # and a loan with no maturity date (no scheduled end: an unbounded longest
    # remaining time) is taken at the five-year cap. Enabled here; disabled in
    # packs/b31.py. Read by engine/crm/simple_method.py::compute_fcsm_columns.
    "fcsm_maturity_gate_caps_underlying_maturity": Feature(
        name="fcsm_maturity_gate_caps_underlying_maturity",
        enabled=True,
        citation=Citation(
            "CRR",
            "238",
            "(1) the effective maturity of the underlying is subject to a maximum of five "
            "years; Art. 238 is unscoped, so the Art. 239(1) Simple-Method gate reads it",
        ),
    ),
    # Liquidation period (business days) carried by every synthetic NETTING_ cash
    # row built in engine/crm/netting.py::generate_netting_collateral, feeding the
    # Art. 226(2) sqrt(T_m/10) scaling of its Table 4 currency-mismatch H_fx. CRR
    # Art. 219 prescribes no netting-specific period, so this is the Art. 224(2)(a)
    # secured-lending period. Before the row carried one, the haircut stage defaulted
    # to 20 days, or to the 5-day repo period when the beneficiary loan was flagged
    # is_sft; this entry replaces both. It scales only a currency-mismatch H_fx (a
    # netted deposit is cash, Table 3 0%), and CRR Art. 219 recognises netting only
    # between loans and deposits "denominated in the same currency".
    "on_bs_netting_liquidation_period": IntParam(
        name="on_bs_netting_liquidation_period",
        value=20,
        citation=Citation(
            "CRR",
            "224",
            "(2)(a) secured-lending liquidation period = 20 BD; CRR Art. 219 sets no "
            "netting-specific period",
        ),
    ),
    # FCCM collateral-haircut maturity-band structure (CRR Art. 224 Table 1): CRR
    # uses 3 bands (0_1y / 1_5y / 5y_plus); Basel 3.1 uses 5 (0_1y / 1_3y / 3_5y /
    # 5_10y / 10y_plus) — see packs/b31.py. The Feature gates the band-classification
    # expression in engine/crm/haircuts.py::_maturity_band_expression; the haircut
    # VALUES live in the collateral_haircuts DecisionTable below (already pack-backed).
    "collateral_haircut_maturity_bands_revised": Feature(
        name="collateral_haircut_maturity_bands_revised",
        enabled=False,
        citation=Citation("CRR", "224", "FCCM 3 maturity bands (0_1y / 1_5y / 5y_plus)"),
    ),
    # FCCM supervisory haircuts (CRR Art. 224 Table 1) — 10-business-day base
    # values keyed by (collateral_type, cqs, maturity_band, is_main_index). CRR
    # uses 3 maturity bands (0_1y / 1_5y / 5y_plus). Rendered to the join lookup
    # frame by compile.decision_table_df and consumed in engine/crm/haircuts.py;
    # ``None`` key entries are the non-bond / non-equity rows (cqs / band /
    # is_main_index do not apply). cqs 2 and 3 carry identical values (Art. 224
    # Table 1 groups CQS 2-3). Non-financial collateral (receivables, immovable
    # property, other physical) has no Art. 224 row: its Art. 229/230 HC is
    # ``fcm_non_financial_collateral_haircuts`` below (D4.75).
    "collateral_haircuts": DecisionTable(
        name="collateral_haircuts",
        key_names=("collateral_type", "cqs", "maturity_band", "is_main_index"),
        rows=(
            (("cash", None, None, None), Decimal("0.00")),
            (("gold", None, None, None), Decimal("0.15")),
            (("govt_bond", 1, "0_1y", None), Decimal("0.005")),
            (("govt_bond", 1, "1_5y", None), Decimal("0.02")),
            (("govt_bond", 1, "5y_plus", None), Decimal("0.04")),
            (("govt_bond", 2, "0_1y", None), Decimal("0.01")),
            (("govt_bond", 2, "1_5y", None), Decimal("0.03")),
            (("govt_bond", 2, "5y_plus", None), Decimal("0.06")),
            (("govt_bond", 3, "0_1y", None), Decimal("0.01")),
            (("govt_bond", 3, "1_5y", None), Decimal("0.03")),
            (("govt_bond", 3, "5y_plus", None), Decimal("0.06")),
            (("govt_bond", 4, "0_1y", None), Decimal("0.15")),
            (("govt_bond", 4, "1_5y", None), Decimal("0.15")),
            (("govt_bond", 4, "5y_plus", None), Decimal("0.15")),
            (("corp_bond", 1, "0_1y", None), Decimal("0.01")),
            (("corp_bond", 1, "1_5y", None), Decimal("0.04")),
            (("corp_bond", 1, "5y_plus", None), Decimal("0.08")),
            (("corp_bond", 2, "0_1y", None), Decimal("0.02")),
            (("corp_bond", 2, "1_5y", None), Decimal("0.06")),
            (("corp_bond", 2, "5y_plus", None), Decimal("0.12")),
            (("corp_bond", 3, "0_1y", None), Decimal("0.02")),
            (("corp_bond", 3, "1_5y", None), Decimal("0.06")),
            (("corp_bond", 3, "5y_plus", None), Decimal("0.12")),
            # CRR Art. 224 Table 1, "Volatility adjustments for securitisation
            # positions and meeting the criteria in Article 197(1)(h)", 10-day
            # liquidation column (crr.pdf p.221, printed values). Eligible only for
            # CQS 1-3 non-resecuritisation positions with RW <= 100% (Art. 197(1)(h)
            # / Art. 261-264, gated in haircuts.py).
            (("securitisation", 1, "0_1y", None), Decimal("0.02")),
            (("securitisation", 1, "1_5y", None), Decimal("0.08")),
            (("securitisation", 1, "5y_plus", None), Decimal("0.16")),
            (("securitisation", 2, "0_1y", None), Decimal("0.04")),
            (("securitisation", 2, "1_5y", None), Decimal("0.12")),
            (("securitisation", 2, "5y_plus", None), Decimal("0.24")),
            (("securitisation", 3, "0_1y", None), Decimal("0.04")),
            (("securitisation", 3, "1_5y", None), Decimal("0.12")),
            (("securitisation", 3, "5y_plus", None), Decimal("0.24")),
            (("equity", None, None, True), Decimal("0.15")),
            (("equity", None, None, False), Decimal("0.25")),
        ),
        citation=Citation("CRR", "224", "FCCM supervisory haircuts Table 1 (3 maturity bands)"),
    ),
    # The volatility adjustment (HC) on non-financial collateral recognised under
    # the F-IRB Foundation Collateral Method, keyed by FCM collateral category and
    # read for a row whose raw collateral_type is in
    # data/schemas.py::NON_FINANCIAL_COLLATERAL_TYPES. CRR has none: Art. 229 values
    # the collateral C itself ("the market value or mortgage lending value ...
    # reduced ... to take account of any prior claims" (1); "the amount receivable"
    # (2); "Institutions shall value physical collateral other than immovable
    # property at its market value" (3)), and Art. 230(2) Table 5 carries only the
    # LGD*, C* and C** columns. The only reductions are the C* gate and the C**
    # divisor (``min_collateralisation_thresholds`` / ``overcollateralisation_ratios``).
    # Until D4.75 other physical collateral took the PS1/26 Art. 230(2) 40% here
    # as well, before the 1.40 C** divisor, counting the haircut twice.
    "fcm_non_financial_collateral_haircuts": LookupTable(
        name="fcm_non_financial_collateral_haircuts",
        entries={
            "receivables": Decimal("0"),
            "real_estate": Decimal("0"),
            "other_physical": Decimal("0"),
        },
        key="collateral_category",
        citation=Citation(
            "CRR",
            "229",
            "C at market value / MLV net of prior claims / amount receivable; "
            "Art. 230(2) Table 5 has no HC column",
        ),
    ),
    # =========================================================================
    # SA EXPOSURE-CLASS CQS RISK-WEIGHT TABLES (CRR Art. 114-117)
    # CQS-enum-keyed so data/tables builders read them back as dict[CQS, Decimal]
    # (byte-identical to the former module-level literals). Sovereign-derived vs
    # own-rating variants are kept separate per the regulation's table split.
    # =========================================================================
    "cgcb_risk_weights": LookupTable(
        name="cgcb_risk_weights",
        entries={
            CQS.CQS1: Decimal("0.00"),
            CQS.CQS2: Decimal("0.20"),
            CQS.CQS3: Decimal("0.50"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.00"),
            CQS.CQS6: Decimal("1.50"),
            CQS.UNRATED: Decimal("1.00"),
        },
        key="cqs",
        citation=Citation("CRR", "114", "central govt / central bank RW by CQS"),
        default=Decimal("1.00"),
    ),
    "pse_risk_weights_sovereign_derived": LookupTable(
        name="pse_risk_weights_sovereign_derived",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.50"),
            CQS.CQS3: Decimal("1.00"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.00"),
            CQS.CQS6: Decimal("1.50"),
        },
        key="cqs",
        citation=Citation("CRR", "116", "(1) Table 2 PSE sovereign-derived RW"),
        default=Decimal("1.00"),
    ),
    "pse_risk_weights_own_rating": LookupTable(
        name="pse_risk_weights_own_rating",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.50"),
            CQS.CQS3: Decimal("0.50"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.00"),
            CQS.CQS6: Decimal("1.50"),
        },
        key="cqs",
        citation=Citation("CRR", "116", "(2) Table 2A PSE own-rating RW"),
        default=Decimal("1.00"),
    ),
    "rgla_risk_weights_sovereign_derived": LookupTable(
        name="rgla_risk_weights_sovereign_derived",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.50"),
            CQS.CQS3: Decimal("1.00"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.00"),
            CQS.CQS6: Decimal("1.50"),
        },
        key="cqs",
        citation=Citation("CRR", "115", "(1)(a) Table 1A RGLA sovereign-derived RW"),
        default=Decimal("1.00"),
    ),
    "rgla_risk_weights_own_rating": LookupTable(
        name="rgla_risk_weights_own_rating",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.50"),
            CQS.CQS3: Decimal("0.50"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.00"),
            CQS.CQS6: Decimal("1.50"),
        },
        key="cqs",
        citation=Citation("CRR", "115", "(1)(b) Table 1B RGLA own-rating RW"),
        default=Decimal("1.00"),
    ),
    # ⚠ CITATION FROZEN, and the pack home is deliberate (P1.310). Table 2B is a
    # PS1/26 construct — CRR Art. 117(1) has no table and instead routes non-named
    # MDBs to institution treatment (verbatim, crr.pdf p.idx 115) — so both "move
    # it to packs/b31.py" and "re-cite it to PS1/26" look like tidy-ups. Neither is
    # buildable:
    #   * MOVE: engine/sa/guarantor_rw.py:82 and engine/sa/crr_risk_weight_tables.py:319
    #     bind this off the CRR pack at MODULE IMPORT, so the move raises
    #     KeyError("rulepack 'crr@…' has no entry 'mdb_risk_weights_table_2b'") and
    #     the engine will not import. Measured.
    #   * RE-CITE: this is a LookupTable, a structured shape whose citation NOTE
    #     renders as its own line into a read-only .claude/skills/ region — so even
    #     a note-only edit restages a file that cannot be written here. (Simple
    #     shapes render only "framework, paragraph N", which is why the sibling
    #     ScalarParam mdb_unrated_rw COULD take a note edit and this cannot.)
    # Which schedule applies is selected by the sa_revised_risk_weight_tables
    # Feature — see engine/sa/guarantor_rw.py:227-260, framework-divergent since P1.253.
    "mdb_risk_weights_table_2b": LookupTable(
        name="mdb_risk_weights_table_2b",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.30"),
            CQS.CQS3: Decimal("0.50"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.00"),
            CQS.CQS6: Decimal("1.50"),
            CQS.UNRATED: Decimal("0.50"),
        },
        key="cqs",
        # PS1/26, not CRR. UK CRR Art. 117 has no table at all (verified verbatim,
        # crr.pdf PAGE_INDEX 115): para 1 says a non-named MDB "shall be treated
        # in the same manner as exposures to institutions", para 2 lists the
        # named 0% MDBs. Table 2B is PS1/26 Art. 117(1)(a).
        #
        # The ENTRY nonetheless stays in this CRR pack, deliberately. It is read
        # at MODULE IMPORT off the CRR pack by engine/sa/guarantor_rw.py and
        # engine/sa/crr_risk_weight_tables.py, so moving it to packs/b31.py is
        # import-time fatal (measured: KeyError "rulepack 'crr@2026-01-01' has no
        # entry 'mdb_risk_weights_table_2b'"). Under CRR the table is unreachable
        # anyway — the Art. 117(1) institution-routing fix sends non-named MDBs
        # through the institution ladder — so only the citation was ever wrong.
        citation=Citation("PS1/26", "117", "(1)(a) Table 2B non-named MDB RW by CQS"),
        default=Decimal("0.50"),
    ),
    # Institution RW tables (CRR Art. 120 Table 3 ECRA / Art. 120(2) Table 4
    # short-term / Art. 121 Table 5 sovereign-derived). CQS-enum-keyed.
    "institution_rw_crr": LookupTable(
        name="institution_rw_crr",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.50"),
            CQS.CQS3: Decimal("0.50"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.00"),
            CQS.CQS6: Decimal("1.50"),
            CQS.UNRATED: Decimal("1.00"),
        },
        key="cqs",
        citation=Citation("CRR", "120", "Table 3 institution RW by CQS (CQS2 50%)"),
        default=Decimal("1.00"),
    ),
    "institution_short_term_rw_crr": LookupTable(
        name="institution_short_term_rw_crr",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.20"),
            CQS.CQS3: Decimal("0.20"),
            CQS.CQS4: Decimal("0.50"),
            CQS.CQS5: Decimal("0.50"),
            CQS.CQS6: Decimal("1.50"),
            CQS.UNRATED: Decimal("0.20"),
        },
        key="cqs",
        citation=Citation("CRR", "120", "(2) Table 4 short-term institution RW (<=3m)"),
        default=Decimal("0.20"),
    ),
    # CRR Art. 131 Table 7: dedicated short-term ECAI assessment risk weights,
    # shared by rated institutions and corporates. CQS 1 = 20%, CQS 2 = 50%,
    # CQS 3 = 100%, CQS 4-6/Others = 150%. Numerically identical to PRA PS1/26
    # Table 4A / Table 6A (packs/b31.py).
    "crr_short_term_ecai_risk_weights": LookupTable(
        name="crr_short_term_ecai_risk_weights",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.50"),
            CQS.CQS3: Decimal("1.00"),
            CQS.CQS4: Decimal("1.50"),
            CQS.CQS5: Decimal("1.50"),
            CQS.CQS6: Decimal("1.50"),
        },
        key="cqs",
        citation=Citation("CRR", "131", "Table 7 short-term ECAI RW"),
        default=Decimal("1.50"),
    ),
    "institution_rw_sovereign_derived": LookupTable(
        name="institution_rw_sovereign_derived",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.50"),
            CQS.CQS3: Decimal("1.00"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.00"),
            CQS.CQS6: Decimal("1.50"),
        },
        key="cqs",
        citation=Citation("CRR", "121", "Table 5 sovereign-derived institution RW (unrated)"),
        default=Decimal("1.00"),
    ),
    "corporate_risk_weights": LookupTable(
        name="corporate_risk_weights",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.50"),
            CQS.CQS3: Decimal("1.00"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.50"),
            CQS.CQS6: Decimal("1.50"),
            CQS.UNRATED: Decimal("1.00"),
        },
        key="cqs",
        citation=Citation("CRR", "122", "Table 6 corporate RW by CQS"),
        default=Decimal("1.00"),
    ),
    "covered_bond_risk_weights": LookupTable(
        name="covered_bond_risk_weights",
        entries={
            CQS.CQS1: Decimal("0.10"),
            CQS.CQS2: Decimal("0.20"),
            CQS.CQS3: Decimal("0.20"),
            CQS.CQS4: Decimal("0.50"),
            CQS.CQS5: Decimal("0.50"),
            CQS.CQS6: Decimal("1.00"),
        },
        key="cqs",
        citation=Citation("CRR", "129", "Table 6A covered-bond RW by CQS (rated)"),
        default=Decimal("1.00"),
    ),
    # Unrated covered-bond RW derived from the issuing institution's own RW
    # (CRR Art. 129(5)(a)-(d)). Decimal-keyed: issuer-institution RW -> CB RW.
    # NB Art. 129(5)(b) maps 0.50 -> 0.20 (NOT 0.25, the PS1/26 value).
    "covered_bond_unrated_derivation_crr": LookupTable(
        name="covered_bond_unrated_derivation_crr",
        entries={
            Decimal("0.20"): Decimal("0.10"),
            Decimal("0.50"): Decimal("0.20"),
            Decimal("1.00"): Decimal("0.50"),
            Decimal("1.50"): Decimal("1.00"),
        },
        key="issuer_institution_rw",
        citation=Citation("CRR", "129", "(5)(a)-(d) unrated CB derivation from issuer RW"),
        default=Decimal("1.00"),
    ),
    # SA INSTITUTION/CORPORATE/RETAIL/DEFAULTED TAIL SCALARS (CRR Art. 121-127)
    "institution_short_term_unrated_rw_crr": ScalarParam(
        name="institution_short_term_unrated_rw_crr",
        value=Decimal("0.20"),
        citation=Citation("CRR", "121", "(3) unrated short-term institution 20%"),
    ),
    "crr_corporate_sme_rw": ScalarParam(
        name="crr_corporate_sme_rw",
        value=Decimal("1.00"),
        citation=Citation("CRR", "122", "corporate SME flat 100% (Basel 3.1 reduces to 85%)"),
    ),
    "crr_non_regulatory_retail_rw": ScalarParam(
        name="crr_non_regulatory_retail_rw",
        value=Decimal("1.00"),
        citation=Citation("CRR", "123", "non-regulatory retail 100%"),
    ),
    # CRR Art. 123 final subparagraph (inserted by Reg. (EU) 2019/876), point (d):
    # the payroll / pension loan 35% needs "the maximum original maturity of the
    # loan is equal to or less than ten years". INCLUSIVE bound, compared on the
    # calendar (engine/sa/payroll_loan.py), never on a days/365 year fraction.
    # Overridden in packs/b31.py by the same value cited to PS1/26 Art. 123(4)(d).
    "retail_payroll_loan_max_original_maturity_years": ScalarParam(
        name="retail_payroll_loan_max_original_maturity_years",
        value=Decimal(10),
        citation=Citation(
            "CRR", "123", "final subparagraph (d) payroll/pension loan original maturity <= 10y"
        ),
    ),
    "crr_defaulted_rw_high_provision": ScalarParam(
        name="crr_defaulted_rw_high_provision",
        value=Decimal("1.00"),
        citation=Citation("CRR", "127", "defaulted, provisions >= 20% of unsecured EAD"),
    ),
    "crr_defaulted_rw_low_provision": ScalarParam(
        name="crr_defaulted_rw_low_provision",
        value=Decimal("1.50"),
        citation=Citation("CRR", "127", "defaulted, provisions < 20%"),
    ),
    "crr_defaulted_provision_threshold": ScalarParam(
        name="crr_defaulted_provision_threshold",
        value=Decimal("0.20"),
        citation=Citation("CRR", "127", "20% provision threshold"),
    ),
    # SA REAL-ESTATE RW PARAMETERS (CRR Art. 125/126)
    "residential_mortgage_params": FormulaParams(
        name="residential_mortgage_params",
        params={
            "ltv_threshold": Decimal("0.80"),
            "rw_low_ltv": Decimal("0.35"),
            "rw_high_ltv": Decimal("0.75"),
        },
        # ``rw_high_ltv`` is NOT an Art. 125 weight — Art. 125 states no weight
        # for the excess at all. It is Art. 124(1)'s referral ("the risk weight
        # applicable to the unsecured exposures of the counterparty involved")
        # resolved at Art. 123's regulatory-retail 75%, retained here as the
        # retail limb of the P1.294 obligor ladder in
        # ``engine/sa/re_residual_rw.py``. Kept as a source comment rather than
        # in the ``Citation`` description because that description renders into
        # ``docs/data-model/regulatory-tables.md`` and the generated skill
        # fragments, where a sentence of commentary does not belong.
        citation=Citation("CRR", "125", "residential mortgage LTV<=80% 35% / excess 75%"),
    ),
    "commercial_re_params": FormulaParams(
        name="commercial_re_params",
        params={
            "ltv_threshold": Decimal("0.50"),
            "rw_low_ltv": Decimal("0.50"),
            "rw_standard": Decimal("1.00"),
        },
        # ``rw_low_ltv`` 50% needs Art. 126(2)(b): the risk must NOT materially
        # depend on the property's cash flows (review RE-17 / P1.263 — the gate
        # was inverted). ``rw_standard`` is Art. 124(1)'s 100% for any immovable
        # property whose Art. 125 / 126 conditions are not met, residential
        # included (engine/sa/crr_real_estate.py).
        citation=Citation(
            "CRR", "126", "commercial RE LTV<=50% not property-dependent 50% / else 100%"
        ),
    ),
    # CRR Art. 124(1) third sentence: "The part of an exposure that is treated as
    # fully secured by immovable property shall not be greater than the pledged
    # amount of the market value" — the secured part of an exposure whose
    # Art. 125 / 126 conditions are not met (an explicit is_qualifying_re=False,
    # review CL-07) is sized up to 100% of the property value, both in the SA
    # weight (engine/sa/crr_real_estate.py) and the loan-split secured row
    # (engine/re_split/splitter.py), in place of the 80% / 50% preferential caps.
    "re_art_124_1_secured_value_cap": ScalarParam(
        name="re_art_124_1_secured_value_cap",
        value=Decimal("1.00"),
        citation=Citation("CRR", "124", "(1) secured part capped at the property market value"),
    ),
    # ------------------------------------------------------------------
    # Reporting template inventory (Phase 7 S6). The COREP credit-risk +
    # CCR set per Reg (EU) 2021/451 Annex I as onshored (CRR Art. 430
    # reporting obligation) and the Pillar 3 disclosure set per Part Eight;
    # ids are the template-bundle field names. The declarative reporting
    # layer selects each template's regime TemplateSpec by ``variant``.
    "reporting_template_set": ReportingTemplateSet(
        name="reporting_template_set",
        corep=(
            "c_02_00",
            "c07_00",
            "c08_01",
            "c08_02",
            "c08_03",
            "c08_04",
            "c08_05",
            "c08_06",
            "c08_07",
            "c09_01",
            "c09_02",
            "c34_01",
            "c34_02",
            "c34_04",
            "c34_08",
        ),
        pillar3=(
            "ov1",
            "cr4",
            "cr5",
            "cr6",
            "cr6a",
            "cr7",
            "cr7a",
            "cr8",
            "cr9",
            "cr9_1",
            "cr10",
            "ccr1",
            "ccr2",
            "ccr3",
            "ccr8",
        ),
        variant="crr",
        citation=Citation(
            "CRR", "430", "COREP CR/CCR set per Reg (EU) 2021/451 Annex I; Pillar 3 per Part Eight"
        ),
    ),
}
