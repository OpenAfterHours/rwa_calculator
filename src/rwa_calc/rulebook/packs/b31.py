"""
Basel 3.1 rulebook pack — PRA PS1/26 cited regime entries.

Pipeline position:
    Amendment layer for the ``"b31"`` regime (``REGIME_PACKS["b31"] =
    ("common", "b31")``); overlaid on the common pack by
    ``rulebook/resolve.py``, overriding any colliding entry names (e.g. the
    IRB scaling factor, which Basel 3.1 removes).

Key responsibilities:
- Hold the Basel-3.1-specific proof-pack values: the removed IRB scaling
  factor (1.0), the A-IRB LGD floor and output-floor feature flags, and the
  output-floor transitional ``Schedule``.

References:
- PRA PS1/26 Art. 153(1): IRB scaling factor removed under Basel 3.1 (1.0).
- PRA PS1/26 Art. 161(5): A-IRB own-estimate LGD floors.
- PRA PS1/26 Art. 92: the aggregate output floor.
- PRA PS1/26 Art. 92(5): output-floor transitional phase-in percentages.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from rwa_calc.domain.enums import CQS, EquityType
from rwa_calc.rulebook.model import (
    BandedTable,
    CategoryMap,
    Citation,
    DateParam,
    DecisionTable,
    Feature,
    FormulaParams,
    IntParam,
    LookupTable,
    ReportingTemplateSet,
    RuleEntry,
    ScalarParam,
    Schedule,
)

ENTRIES: dict[str, RuleEntry] = {
    "irb_scaling_factor": ScalarParam(
        name="irb_scaling_factor",
        value=Decimal("1.0"),
        citation=Citation("PS1/26", "153", "(1)"),
    ),
    # Basel 3.1 removes the CRR Art. 501/501a supporting factors. The Feature is
    # disabled (the engine returns factor=1.0 before reading values); the values
    # bundle is all-1.0 for shape parity with packs/crr.py (mirrors
    # contracts/config.py::SupportingFactors.basel_3_1()). Consumed in
    # engine/supporting_factors.py.
    "supporting_factors": Feature(
        name="supporting_factors",
        enabled=False,
        citation=Citation("PS1/26", "501", "SME/infrastructure supporting factors removed"),
    ),
    "supporting_factors_values": FormulaParams(
        name="supporting_factors_values",
        params={
            "sme_factor_under_threshold": Decimal("1.0"),
            "sme_factor_above_threshold": Decimal("1.0"),
            "infrastructure_factor": Decimal("1.0"),
        },
        citation=Citation("PS1/26", "501", "supporting factors removed (all 1.0)"),
    ),
    "airb_lgd_floor": Feature(
        name="airb_lgd_floor",
        enabled=True,
        citation=Citation("PS1/26", "161", "(5)"),
    ),
    # CRR Art. 164(4)/(5) portfolio-level A-IRB retail-RE LGD floor — see
    # packs/crr.py. Disabled under Basel 3.1: the per-exposure airb_lgd_floor
    # (Art. 164(4)(a), enabled above) clips every retail-RE A-IRB LGD to the 5%
    # floor before it reaches the aggregator, so the portfolio-level backstop is
    # redundant here. Declared in both packs so pack.feature() never KeyErrors.
    "crr_retail_re_portfolio_lgd_floor": Feature(
        name="crr_retail_re_portfolio_lgd_floor",
        enabled=False,
        citation=Citation(
            "PS1/26",
            "164",
            "portfolio-level RE LGD floor superseded by per-exposure Art. 164(4)(a)",
        ),
    ),
    # IRB maturity (M) regime treatments — see packs/crr.py. Basel 3.1 deleted the
    # CRR SFT supervisory M and the short-term-trade one-day-floor derivation, and
    # added the revolving→termination-date rule (Art. 162(2A)(k)).
    "firb_sft_supervisory_maturity": Feature(
        name="firb_sft_supervisory_maturity",
        enabled=False,
        citation=Citation(
            "PS1/26", "162", "Basel 3.1 deleted the CRR Art. 162(1) SFT supervisory M"
        ),
    ),
    # PS1/26 Art. 162(1) reads "[Note: Provision left blank]" and Art. 162(2) puts
    # BOTH the Foundation and the Advanced IRB Approach on the Art. 162(2A) methods,
    # so the CRR fixed 2.5y "all other exposures" M has no successor. Declared here
    # (False) so the engine's pack.feature() read never KeyErrors, and so a firm that
    # sets CalculationConfig.firb_fixed_maturity cannot leak the CRR election into a
    # Basel 3.1 run.
    "firb_fixed_supervisory_maturity": Feature(
        name="firb_fixed_supervisory_maturity",
        enabled=False,
        citation=Citation("PS1/26", "162", "Art. 162(1) left blank — no fixed F-IRB supervisory M"),
    ),
    # PS1/26 Art. 162(3) second subparagraph: "for qualifying short-term exposures
    # which are not part of the institution's ongoing financing of the obligor, M
    # shall be at least one day, instead of the minimum set in paragraph 2A.
    # Qualifying short term exposures shall include the following: ... (e)
    # self-liquidating trade finance transactions, as set out in point (80) of
    # Article 4(1) of CRR, with a residual maturity of less than one year". The
    # one-day value is a MINIMUM on the residual maturity, never a fixed M (review
    # TR-05 / TR-11). RWA-REDUCING against the former disabled state: a qualifying
    # trade item now takes its residual maturity instead of the 1-year floor.
    "one_day_maturity_floor": Feature(
        name="one_day_maturity_floor",
        enabled=True,
        citation=Citation(
            "PS1/26", "162", "(3)(e) one-day M floor for self-liquidating trade finance"
        ),
    ),
    # PS1/26 Art. 162(3)(e) "with a residual maturity of less than one year" —
    # STRICT, against CRR Art. 162(3)(b) "up to one year" (inclusive).
    "one_day_floor_trade_residual_strict": Feature(
        name="one_day_floor_trade_residual_strict",
        enabled=True,
        citation=Citation(
            "PS1/26", "162", "(3)(e) residual maturity of less than one year (strict bound)"
        ),
    ),
    "revolving_uses_termination_maturity": Feature(
        name="revolving_uses_termination_maturity",
        enabled=True,
        citation=Citation(
            "PS1/26", "162", "(2A)(k) revolving facilities use the facility termination date for M"
        ),
    ),
    # CCR/SFT synthetic-row effective-maturity rung (PS1/26 Art. 162) — see
    # packs/crr.py. Enabled under BOTH regimes: Basel 3.1 deleted only the CRR
    # Art. 162(1) fixed 0.5y SFT supervisory M (gated separately by
    # firb_sft_supervisory_maturity, off here); the sub-1y MNA floors (162(2A)(c)/(d))
    # and the daily-re-margin one-day override (162(3)) survive. Declared here so
    # pack.feature("ccr_synthetic_maturity") never KeyErrors under b31.
    "ccr_synthetic_maturity": Feature(
        name="ccr_synthetic_maturity",
        enabled=True,
        citation=Citation("PS1/26", "162", "CCR/SFT synthetic-row MNA & one-day maturity floors"),
    ),
    # PS1/26 Art. 162(2A)(c)/(d): Basel 3.1 gates the 10BD/5BD intermediate maturity
    # floors on a "daily re-margining OR revaluation AND prompt-liquidation/set-off"
    # documentation condition (the OR is distinct from 162(3)'s AND). So the daily
    # condition IS required under B31 (enabled=True); an MNA repo/deriv lacking
    # qualifies_mna_intermediate_floor falls to the 162(2A)(f) 1-year catch-all.
    # CRR (crr.py) sets this False (floors apply on MNA alone).
    "mna_intermediate_floor_requires_daily_condition": Feature(
        name="mna_intermediate_floor_requires_daily_condition",
        enabled=True,
        citation=Citation(
            "PS1/26", "162", "(2A)(c)/(d) B31 gates 5BD/10BD floors on a daily condition"
        ),
    ),
    # Basel 3.1 removed the CRR Art. 153(3) double-default treatment.
    "double_default_treatment": Feature(
        name="double_default_treatment",
        enabled=False,
        citation=Citation("PS1/26", "153", "Basel 3.1 removed CRR double-default treatment"),
    ),
    # PS1/26 has no counterpart of CRR Art. 108(2): Credit Risk: General Provisions
    # Art. 108(1) sends all CRM through CRM Part Art. 191A, whose Appendix 1 Part 3
    # tree (Art. 191A(2)(c)) gives an Advanced IRB exposure the Risk-Weight
    # Substitution Method or the Parameter Substitution Method (or the LGD Adjustment
    # Method, which acts only through the firm's own LGD estimate, Art. 183). Both
    # substitution methods fall under Art. 194 (para A1), whose (6)(c) requires a
    # provider "of a kind that is included in the list ... set out in Article 201",
    # and Art. 201(1)/(2) name no natural person. So the A-IRB carve-out is off: a
    # natural-person guarantor is declined on an A-IRB beneficiary too. The CRR pack
    # sets it True. Gates engine/crm/guarantor_eligibility.py::assign_guarantor_approach.
    "airb_ucp_outside_art_201": Feature(
        name="airb_ucp_outside_art_201",
        enabled=False,
        citation=Citation(
            "PS1/26",
            "194",
            "(A1)/(6)(c) substitution methods need an Art. 201 provider, A-IRB included",
        ),
    ),
    # Art. 213(1)(c)(i) unfunded-credit-protection eligibility: PS1/26 adds an
    # "or change" limb to the CRR unilateral-cancellation test — a guarantee the
    # provider can "unilaterally cancel or change ... in a way that would
    # adversely impact the institution" is ineligible under Basel 3.1 (Art.
    # 183(1A)(b) carries the same words for IRB). Enabled here; the CRR pack sets
    # it False (cancel arm only). Gates the change branch in
    # engine/crm/protection_screen.py::screen_unfunded_protection.
    "ucp_unilateral_change_ineligible": Feature(
        name="ucp_unilateral_change_ineligible",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "213",
            "(1)(c)(i) UCP ineligible if the provider can unilaterally cancel OR "
            "change the protection in a way that would adversely impact the institution",
        ),
    ),
    # PS1/26 Credit Risk: General Provisions (CRR) Part rule 4.11 — Unfunded
    # Credit Protection Transitional: "During the period beginning with 1 January
    # 2027 and ending with 30 June 2028, point (b) of paragraph 1A of ... Article
    # 183 and point (c)(i) of paragraph 1 of ... Article 213 shall apply to
    # unfunded credit protection entered into prior to 1 January 2027 with the
    # words 'or change' wherever they appear omitted." Both window days are
    # included; the inception cut-off is strict ("prior to"). Read only where
    # ucp_unilateral_change_ineligible is on — CRR has no "or change" words to
    # omit, so the CRR pack declares none of the three. Consumed by
    # engine/crm/protection_screen.py::screen_unfunded_protection.
    "ucp_change_limb_transitional_start": DateParam(
        name="ucp_change_limb_transitional_start",
        value=date(2027, 1, 1),
        citation=Citation(
            "PS1/26", "4.11", "UCP 'or change' omitted from 1 Jan 2027 (first day, inclusive)"
        ),
    ),
    "ucp_change_limb_transitional_end": DateParam(
        name="ucp_change_limb_transitional_end",
        value=date(2028, 6, 30),
        citation=Citation(
            "PS1/26", "4.11", "UCP 'or change' omitted to 30 Jun 2028 (last day, inclusive)"
        ),
    ),
    "ucp_change_limb_grandfather_inception_cutoff": DateParam(
        name="ucp_change_limb_grandfather_inception_cutoff",
        value=date(2027, 1, 1),
        citation=Citation(
            "PS1/26", "4.11", "only UCP entered into prior to 1 Jan 2027 (strictly before)"
        ),
    ),
    # Basel 3.1 splits F-IRB senior unsecured supervisory LGD into FSE 45%
    # (Art. 161(1)(a)) vs non-FSE 40% (Art. 161(1)(aa)); CRR has no such split.
    # Gates the per-row FSE selection in engine/irb/formulas.py::apply_firb_lgd.
    "firb_fse_senior_lgd_split": Feature(
        name="firb_fse_senior_lgd_split",
        enabled=True,
        citation=Citation(
            "PS1/26", "161", "(1)(aa) senior unsecured F-IRB LGD FSE 45% / non-FSE 40%"
        ),
    ),
    # IRB PD floors differentiated by exposure class (PRA PS1/26 Art. 160(1)
    # wholesale / Art. 163(1) retail). Overrides the CRR uniform 0.03% bundle.
    # Consumed by engine/irb/formulas.py::_pd_floor_expression.
    "pd_floors": FormulaParams(
        name="pd_floors",
        params={
            "corporate": Decimal("0.0005"),
            "corporate_sme": Decimal("0.0005"),
            "sovereign": Decimal("0.0005"),
            "institution": Decimal("0.0005"),
            "retail_mortgage": Decimal("0.0010"),
            "retail_other": Decimal("0.0005"),
            "retail_qrre_transactor": Decimal("0.0005"),
            "retail_qrre_revolver": Decimal("0.0010"),
        },
        citation=Citation(
            "PS1/26",
            "160",
            "(1) differentiated IRB PD floors (Art. 160(1) wholesale / 163(1) retail)",
        ),
        # The four retail keys derive from Art. 163(1), not Art. 160(1) (P1.302).
        # Under PS1/26 the two articles give DIFFERENT numbers as well as different
        # provenance — 163(1) sets 0.1% for QRRE non-transactor and UK RRE against
        # 0.05% for other retail — so the bundle citation was doubly wrong here.
        key_citations={
            key: Citation(
                "PS1/26",
                "163",
                "(1) differentiated retail IRB PD floors",
            )
            for key in (
                "retail_mortgage",
                "retail_other",
                "retail_qrre_transactor",
                "retail_qrre_revolver",
            )
        },
    ),
    # A-IRB LGD floors (PRA PS1/26 Art. 161(5) corporate / Art. 164(4) retail).
    # Overrides the CRR all-zero bundle; gated on by the airb_lgd_floor Feature.
    # Keyed the same as contracts/config.py::LGDFloors for a 1:1 byte-identical
    # swap. Consumed by the LGD-floor builders in engine/irb.
    "lgd_floors": FormulaParams(
        name="lgd_floors",
        params={
            "unsecured": Decimal("0.25"),
            "subordinated_unsecured": Decimal("0.50"),
            "financial_collateral": Decimal("0.0"),
            "receivables": Decimal("0.10"),
            "commercial_real_estate": Decimal("0.10"),
            "residential_real_estate": Decimal("0.10"),
            "other_physical": Decimal("0.15"),
            "retail_rre": Decimal("0.05"),
            "retail_qrre_unsecured": Decimal("0.50"),
            "retail_other_unsecured": Decimal("0.30"),
            "retail_lgdu": Decimal("0.30"),
        },
        citation=Citation(
            "PS1/26", "161", "(5) A-IRB LGD floors (Art. 161(5) corporate / 164(4) retail)"
        ),
    ),
    # Basel 3.1 revised SA base risk-weight tables (PRA PS1/26 Art. 122(2)
    # corporate Table 6, Art. 120 institution ECRA/SCRA). Overrides the CRR
    # Feature; gates the combined-CQS table selection in
    # engine/sa/risk_weights.py and (S6c) the shared guarantor-RW builder. The
    # table VALUES live in this pack; the pack-bound table builders that read
    # them back live in engine/sa/b31_risk_weight_tables.py.
    "sa_revised_risk_weight_tables": Feature(
        name="sa_revised_risk_weight_tables",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "122",
            "(2) revised SA risk-weight tables; also gates the Art. 117(1)(a)/(b) MDB schedule",
        ),
    ),
    # Basel 3.1 revised SA risk-weight override ladder (PRA PS1/26): the PS1/26
    # institution ECRA/SCRA branches, revised covered-bond/real-estate handling,
    # the currency-mismatch multiplier hook and the Art. 128 high-risk
    # reintroduction. Overrides the CRR Feature; gates the top-level override-ladder
    # dispatch in engine/sa/risk_weights.py::apply_risk_weights.
    "sa_revised_risk_weight_overrides": Feature(
        name="sa_revised_risk_weight_overrides",
        enabled=True,
        citation=Citation("PS1/26", "122", "Basel 3.1 revised SA risk-weight override ladder"),
    ),
    # PRA PS1/26 Art. 139(2B): non-issue-specific ECAI assessments are disapplied
    # for the SA specialised-lending routing — such SL exposures are treated as
    # unrated (routed through the unrated-SL RW branch).
    "sa_sl_inferred_rating_disapplied": Feature(
        name="sa_sl_inferred_rating_disapplied",
        enabled=True,
        citation=Citation("PS1/26", "139", "(2B) non-issue-specific ECAI disapplied for SL"),
    ),
    # PRA PS1/26 Art. 138(1)(g): an assessment that incorporates assumptions of
    # implicit government support is not used to risk-weight an exposure to an
    # institution, unless the institution is government-owned or sponsored. Gates
    # the pre-selection filter in
    # engine/hierarchy/ratings.py::disregard_implicit_support_ratings, which acts
    # before the Art. 138(1)(d)-(f) selection and before the short-term override.
    "sa_implicit_support_ratings_disapplied": Feature(
        name="sa_implicit_support_ratings_disapplied",
        enabled=True,
        citation=Citation(
            "PS1/26", "138", "(1)(g) implicit-government-support assessments not used"
        ),
    ),
    # PRA PS1/26 Art. 122B(3) defines the project-finance operational phase by
    # conditions the firm must show (net cash flow covering the remaining
    # completion obligations; declining long-term debt), so a PF exposure whose
    # project_phase is null or unrecognised has not shown it and is treated as
    # pre-operational (Art. 122B(2)(c) 130% when unrated). Gates the phase
    # resolution in engine/classify/attributes.py::resolve_sl_project_phase and
    # its SA006 roll-up (review IV-01; owner decision: the conservative default).
    "sa_pf_phase_defaults_pre_operational": Feature(
        name="sa_pf_phase_defaults_pre_operational",
        enabled=True,
        citation=Citation("PS1/26", "122B", "(3) operational phase must be demonstrated"),
    ),
    # Basel 3.1 defaulted-exposure treatment (PRA PS1/26 Art. 127 / CRE20.88):
    # gross-outstanding unsecured denominator + the Art. 127(3) residential-RE
    # non-income flat-100% carve-out. Overrides the CRR Feature; gates the regime
    # block in engine/sa/defaulted_rw.py::apply_defaulted_risk_weight.
    "sa_revised_defaulted_treatment": Feature(
        name="sa_revised_defaulted_treatment",
        enabled=True,
        citation=Citation(
            "PS1/26", "127", "gross-outstanding denominator + RESI-RE non-income 100%"
        ),
    ),
    # Basel 3.1 SA post-RW adjustments. Currency-mismatch 1.5x multiplier (PRA
    # PS1/26 Art. 123B / CRE20.93) for retail/RE with an income-currency mismatch;
    # due-diligence RW override (PRA PS1/26 Art. 110A). Each Feature gates its
    # whole function in engine/sa/rw_adjustments.py.
    "sa_currency_mismatch_multiplier": Feature(
        name="sa_currency_mismatch_multiplier",
        enabled=True,
        citation=Citation("PS1/26", "123B", "1.5x retail/RE currency-mismatch multiplier"),
    ),
    "sa_due_diligence_override": Feature(
        name="sa_due_diligence_override",
        enabled=True,
        citation=Citation("PS1/26", "110A", "due-diligence RW override (RW may only increase)"),
    ),
    # PS1/26 Art. 114(2A) (new under Basel 3.1 — see packs/crr.py for the CRR side):
    # "Exposures to a central bank for which a credit assessment by a nominated ECAI
    # is not available shall be treated in accordance with paragraph 2 if a credit
    # assessment by a nominated ECAI is available for the central government of the
    # jurisdiction of the central bank." The central bank's OWN assessment still wins
    # where it exists, and where neither is available the Art. 114(1) 100% stands.
    "central_bank_uses_sovereign_cqs": Feature(
        name="central_bank_uses_sovereign_cqs",
        enabled=True,
        citation=Citation(
            "PS1/26", "114", "(2A) unrated central bank takes its government's ECAI CQS"
        ),
    ),
    # CRR Art. 113(6) core-UK-group 0% RW — retained under Basel 3.1 (PRA PS1/26).
    # Same individual-basis treatment and same 0% value as CRR; enabled so the SA
    # final-RW override fires on eligible solo intragroup rows. See packs/crr.py
    # for the full regime note (the Feature, not is_basel_3_1, carries the story).
    "intragroup_zero_rw": Feature(
        name="intragroup_zero_rw",
        enabled=True,
        citation=Citation("PS1/26", "113", "core-UK-group 0% RW permission retained (Art. 113(6))"),
    ),
    "intragroup_zero_rw_pct": ScalarParam(
        name="intragroup_zero_rw_pct",
        value=Decimal("0.00"),
        citation=Citation("PS1/26", "113", "0% RW for core-UK-group intragroup exposures"),
    ),
    # SA RE loan-split regime gates. Basel 3.1 (PS1/26 Art. 124F/124H) drops the CRE
    # rental-coverage test, adds the Art. 124(4) all-or-nothing mixed-RE gate, and
    # adds the Art. 124H(3) pure-CRE whole-loan path. Override the CRR Features; the
    # split parameter VALUES live in data/tables/re_split_parameters.py (S9g).
    "sa_re_split_cre_rental_coverage_required": Feature(
        name="sa_re_split_cre_rental_coverage_required",
        enabled=False,
        citation=Citation(
            "PS1/26", "124H", "Basel 3.1 removes the CRE rental-coverage requirement"
        ),
    ),
    "sa_re_split_art_124_4_all_or_nothing": Feature(
        name="sa_re_split_art_124_4_all_or_nothing",
        enabled=True,
        citation=Citation(
            "PS1/26", "124", "(4) mixed-RE with any non-qualifying component drops to Art. 124J"
        ),
    ),
    "sa_re_split_whole_loan_path_applies": Feature(
        name="sa_re_split_whole_loan_path_applies",
        enabled=True,
        citation=Citation(
            "PS1/26", "124H", "(3) pure-CRE non-NP/SME corporates route to a whole-loan row"
        ),
    ),
    # PS1/26 Art. 124G(1): "the entirety of a regulatory residential real estate
    # exposure that is materially dependent" takes Table 6B — and Art. 124(1) puts no
    # counterparty limit on it. A dependent pure-RRE exposure in a non-real-estate
    # class (a corporate) is therefore reclassified whole to RESIDENTIAL_MORTGAGE by
    # the splitter (``re_split_mode = "whole"``) instead of staying at its
    # counterparty weight (P1.262). SA rows only: the splitter never touches IRB rows.
    "sa_re_split_income_rre_whole_loan_path_applies": Feature(
        name="sa_re_split_income_rre_whole_loan_path_applies",
        enabled=True,
        citation=Citation(
            "PS1/26", "124G", "(1) a materially dependent RRE exposure is weighted in its entirety"
        ),
    ),
    # PS1/26 Art. 124I(1)/(2): "the entirety of a regulatory commercial real estate
    # exposure that is materially dependent" takes 100% / 110%. A dependent exposure
    # whose property has NO property_type is commercial by value only (the
    # hierarchy counts an untyped real-estate row as commercial), which no weight
    # keyed on property_type sees, so the splitter reclassifies it whole to
    # COMMERCIAL_MORTGAGE instead of leaving it at its counterparty weight (P1.262
    # review round 9). SA rows only: the splitter never touches IRB rows.
    "sa_re_split_income_untyped_cre_whole_loan_path_applies": Feature(
        name="sa_re_split_income_untyped_cre_whole_loan_path_applies",
        enabled=True,
        citation=Citation(
            "PS1/26", "124I", "(1)/(2) a dependent CRE exposure is weighted in its entirety"
        ),
    ),
    # RE loan-split parameter set selection: Basel 3.1 Art. 124F/124H LTV caps / RW
    # (RRE 55%/20%, CRE 55%/60%, prior-charge reduction) override the CRR Art. 125/126
    # values. The VALUES live in data/tables/re_split_parameters.py.
    "sa_re_split_revised_parameters": Feature(
        name="sa_re_split_revised_parameters",
        enabled=True,
        citation=Citation(
            "PS1/26", "124F", "Basel 3.1 Art. 124F/124H RE-split LTV caps and risk weights"
        ),
    ),
    # SA RE loan-split secured-LTV caps. Basel 3.1 (PS1/26 Art. 124F RRE /
    # Art. 124H CRE) revises both caps to 55% of property value (less prior
    # charges per Art. 124F(2)/124H(2)). Override the CRR Art. 125/126 caps.
    "re_split_rre_secured_ltv_cap": ScalarParam(
        name="re_split_rre_secured_ltv_cap",
        value=Decimal("0.55"),
        citation=Citation("PS1/26", "124F", "RRE preferential RW up to 55% of value"),
    ),
    "re_split_cre_secured_ltv_cap": ScalarParam(
        name="re_split_cre_secured_ltv_cap",
        value=Decimal("0.55"),
        citation=Citation("PS1/26", "124H", "CRE preferential RW up to 55% of value"),
    ),
    # PRA PS1/26 Art. 111 Table A1 SA CCFs: OC 40% (Row 5) + LR/UCC 10% (Row 7)
    # override the CRR values; FR/FRC/MR/MLR unchanged. Full table (b31 = common
    # + b31 overlay, so it cannot partially inherit the crr entry).
    "sa_ccf": LookupTable(
        name="sa_ccf",
        entries={
            "FR": Decimal("1.00"),
            "FRC": Decimal("1.00"),
            "MR": Decimal("0.50"),
            "MR_ISSUED": Decimal("0.50"),
            "OC": Decimal("0.40"),
            "MLR": Decimal("0.20"),
            "LR": Decimal("0.10"),
        },
        key="risk_type",
        citation=Citation("PS1/26", "111", "Table A1 SA CCFs (OC 40% Row 5, LR/UCC 10% Row 7)"),
        # No table default — see the CRR pack's ``sa_ccf`` note. Under B31 the
        # residual splits between Table A1 Row 5 (commitment) and Row 3 (issued
        # item), which one shared fallback cannot express (P1.267).
    ),
    # Concrete OBS product -> PS1/26 Art. 111 Table A1 row bucket. Overrides the
    # CRR Annex I map (packs/crr.py), which it differs from: Table A1 row 6 gives
    # 20% to "(a) documentary credits issued or confirmed and other
    # self-liquidating transactions" and "(d) shipping guarantees, customs and
    # tax bonds", which Annex I placed in medium risk (CM-07 / TR-04). Row 1
    # (100%): credit-substitute guarantees, acceptances, endorsements,
    # credit-substitute standby LCs. Row 2(a) (100%): transactions with recourse
    # incl. factoring and invoice discount facilities. Row 6(b)-(c) (20%):
    # warranties, tender / performance bonds, advance payment and retention
    # guarantees, non-credit-substitute standby LCs. An explicit ``risk_type``
    # always wins. Consumed in engine/ccf.py.
    "obs_product_to_risk_type": CategoryMap(
        name="obs_product_to_risk_type",
        key="obs_product",
        citation=Citation("PS1/26", "111", "Table A1 OBS product -> risk_type bucket"),
        entries={
            "ACCEPTANCE": "FR",
            "FINANCIAL_GUARANTEE": "FR",
            "AVAL": "FR",
            "ENDORSEMENT": "FR",
            "STANDBY_LC_CREDIT_SUBSTITUTE": "FR",
            "FACTORING_FACILITY": "FRC",
            "INVOICE_DISCOUNT_FACILITY": "FRC",
            "DOCUMENTARY_CREDIT": "MLR",
            "DOCUMENTARY_CREDIT_SHIPMENT_SECURED": "MLR",
            "TRADE_LC": "MLR",
            "SHIPPING_GUARANTEE": "MLR",
            "CUSTOMS_BOND": "MLR",
            "TAX_BOND": "MLR",
            "PERFORMANCE_BOND": "MLR",
            "WARRANTY": "MLR",
            "TENDER_BOND": "MLR",
            "BID_BOND": "MLR",
            "ADVANCE_PAYMENT_GUARANTEE": "MLR",
            "RETENTION_GUARANTEE": "MLR",
            "STANDBY_LC_NON_CREDIT_SUBSTITUTE": "MLR",
        },
    ),
    # PRA PS1/26 Art. 274(2) (Annex R, new text from 1 Jan 2027): "α = 1.4, unless
    # the counterparty is a non-financial counterparty or a pension scheme
    # arrangement or an entity established to provide compensation to members of a
    # pension scheme arrangement in case of default, in which case, α = 1."
    # Basel 3.1 only — the CCR (CRR) Part in force to 31 Dec 2026 has α = 1.4 for
    # every netting set. Applied only where sa_ccr_alpha_nfc_carve_out_applicable.
    "sa_ccr_alpha_carve_out": ScalarParam(
        name="sa_ccr_alpha_carve_out",
        value=Decimal("1.0"),
        citation=Citation("PS1/26", "274", "(2) α = 1 for NFC / pension-scheme counterparties"),
    ),
    # PRA PS1/26 Art. 274(2A) transitional alpha add-on phase fractions keyed by
    # reporting year (Basel 3.1 only). Years absent from the table (2030+) resolve
    # to 0 via .get(year, 0.0) in engine/ccr/pipeline_adapter.py.
    "sa_ccr_transitional_addon_phase": LookupTable(
        name="sa_ccr_transitional_addon_phase",
        entries={
            2027: Decimal("0.60"),
            2028: Decimal("0.40"),
            2029: Decimal("0.20"),
        },
        key="reporting_year",
        citation=Citation("PS1/26", "274", "(2A) transitional alpha add-on phase-out 2027-2029"),
        default=Decimal("0"),
    ),
    # Basel 3.1 revised slotting tables (PRA PS1/26 Art. 153(5) Table A / CRE33):
    # HVCRE risk-weight + EL splits and the PF pre-operational distinction.
    # Overrides the CRR Feature; selects the B31 table family in
    # engine/slotting/transforms.py.
    "slotting_guarantee_substitution": Feature(
        name="slotting_guarantee_substitution",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "235",
            "Part 3 CRM decision tree mandates the Risk-Weight Substitution "
            "Method for slotting-approach exposures: Art. 235(1) blend "
            "(guarantor SA RW on the covered part); Art. 235(1A) zeroes the "
            "covered part's EL",
        ),
    ),
    "slotting_fccm_adjusts_exposure": Feature(
        name="slotting_fccm_adjusts_exposure",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "166C",
            "Slotting exposure values under paragraph 2 and CRM Part Appendix 1, Part Two",
        ),
    ),
    "slotting_revised_tables": Feature(
        name="slotting_revised_tables",
        enabled=True,
        citation=Citation("PS1/26", "153", "(5) Basel 3.1 slotting tables (HVCRE + PF pre-op)"),
    ),
    # Basel 3.1 specialised-lending slotting risk weights (PS1/26 Art. 153(5)
    # Table A) + EL rates (Art. 158(6) Table B). String-keyed by SlottingCategory
    # value; OVERRIDE the crr slotting_* entries via overlay. slotting_rw_preop is
    # b31-only (PRA keeps pre-op PF at the standard Table A weights — no CRR twin).
    # Consumed by engine/slotting/transforms.py via compile.lookup_float_map.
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
        citation=Citation("PS1/26", "153", "(5) Table A slotting RW (>= 2.5y)"),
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
        citation=Citation("PS1/26", "153", "(5)(d) Table A slotting RW (< 2.5y)"),
        default=Decimal("1.15"),
    ),
    "slotting_rw_preop": LookupTable(
        name="slotting_rw_preop",
        entries={
            "strong": Decimal("0.70"),
            "good": Decimal("0.90"),
            "satisfactory": Decimal("1.15"),
            "weak": Decimal("2.50"),
            "default": Decimal("0.00"),
        },
        key="slotting_category",
        citation=Citation("PS1/26", "153", "(5) Table A pre-operational PF (= operational)"),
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
        citation=Citation("PS1/26", "153", "(5) Table A HVCRE slotting RW (>= 2.5y)"),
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
        citation=Citation("PS1/26", "153", "(5)(d) Table A HVCRE slotting RW (< 2.5y)"),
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
        citation=Citation("PS1/26", "158", "(6) Table B slotting EL rate (>= 2.5y)"),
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
        citation=Citation("PS1/26", "158", "(6) Table B slotting EL rate (< 2.5y)"),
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
        citation=Citation("PS1/26", "158", "(6) Table B HVCRE slotting EL rate (flat)"),
        default=Decimal("0.028"),
    ),
    # Basel 3.1 removed the IRB equity approaches — all equity uses SA
    # (CRE20.58-62 / PRA PS1/26 Art. 133). Overrides the CRR Feature.
    "equity_irb_approaches_available": Feature(
        name="equity_irb_approaches_available",
        enabled=False,
        citation=Citation("PS1/26", "133", "Basel 3.1 removed IRB equity — all equity uses SA"),
    ),
    # Basel 3.1 equity SA risk weights (PRA PS1/26 Art. 133(3)-(5)): 250% / 400%
    # speculative / 150% subordinated. Overrides the CRR Feature.
    "equity_revised_sa_risk_weights": Feature(
        name="equity_revised_sa_risk_weights",
        enabled=True,
        citation=Citation("PS1/26", "133", "Basel 3.1 equity SA RW 250%/400%/150%"),
    ),
    # Basel 3.1 SA equity risk weights (PRA PS1/26 Art. 133(3)-(5)): standard 250%,
    # higher-risk PE/VC/speculative 400%, subordinated 150%, central bank 0%, CIU
    # 1250% (Art. 132(2)). OVERRIDES the crr equity_sa_risk_weights via overlay.
    # Enum (EquityType)-keyed; consumed via compile.lookup_float_map.
    "equity_sa_risk_weights": LookupTable(
        name="equity_sa_risk_weights",
        entries={
            EquityType.CENTRAL_BANK: Decimal("0.00"),
            EquityType.SUBORDINATED_DEBT: Decimal("1.50"),
            EquityType.LISTED: Decimal("2.50"),
            EquityType.EXCHANGE_TRADED: Decimal("2.50"),
            EquityType.GOVERNMENT_SUPPORTED: Decimal("2.50"),
            EquityType.UNLISTED: Decimal("2.50"),
            EquityType.SPECULATIVE: Decimal("4.00"),
            EquityType.PRIVATE_EQUITY: Decimal("4.00"),
            EquityType.PRIVATE_EQUITY_DIVERSIFIED: Decimal("4.00"),
            EquityType.CIU: Decimal("12.50"),
            EquityType.OTHER: Decimal("2.50"),
        },
        key="equity_type",
        citation=Citation("PS1/26", "133", "Art. 133(3)-(5) equity SA RW 250%/400%/150%"),
        default=Decimal("2.50"),
    ),
    # PS1/26 Art. 133(6)(c): "exposures assigned a risk weight of 250% in
    # accordance with paragraph 4 of Own Funds (CRR) Part Article 48" -- the
    # non-deducted amount of a significant investment in a financial sector
    # entity. Art. 133(3) and (4) both give way to paragraph 6, so the weight
    # displaces the 400% higher-risk rung too, and rules 4.2 / 4.3 exclude such
    # exposures by name. Consumed by engine/equity/calculator.py for legs
    # flagged ``is_significant_investment`` (P1.393(b)); the CRR twin is the
    # crr pack entry of the same name (CRR Art. 133(2)).
    "equity_significant_investment_rw": ScalarParam(
        name="equity_significant_investment_rw",
        value=Decimal("2.50"),
        citation=Citation(
            "PS1/26", "133", "(6)(c) 250% for amounts risk weighted under Own Funds Art. 48(4)"
        ),
    ),
    # Basel 3.1 Art. 147A(1) IRB-approach restrictions: FSE/large-corp/institution
    # no A-IRB, sovereign-like + equity SA-only, IPRE/HVCRE slotting-only.
    # Overrides the CRR Feature; gates engine/classify/{approach,audit}.py.
    "approach_restrictions_b31_applicable": Feature(
        name="approach_restrictions_b31_applicable",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "147A",
            "Art. 147A(1) IRB approach restrictions (FSE/large-corp/institution/sovereign/IPRE)",
        ),
    ),
    # PS1/26 Art. 161(2)(a): "An institution using the Advanced IRB Approach shall
    # apply" the Art. 161(1)(e)/(f)/(g) purchased-corporate-receivables LGD where the
    # PD is determined under Art. 160(2)(a)/(b) or the first sentence of Art. 160(6)
    # (never for an obligor in default: Art. 160(3) sets that PD at 100%);
    # Art. 151(7)(b) excepts those values from the own-estimate requirement. So such a
    # row needs no own LGD to take the A-IRB rung, and reports as A-IRB. Gates the
    # corporate limb of engine/classify/approach.py::_rule_set_airb_lgd_expr (P1.348).
    # Where the obligor is managed as retail it opens the managed-as-retail-without-LGD
    # rung only for a non-SME, whose receivable fails Art. 147(5)(a)(ii) and stays
    # corporate (Art. 147(4A)), and only where the A-IRB rung takes it; an SME's receivable
    # is retail-eligible (Art. 147(5)(a)(ii)), and retail default risk takes an own LGD
    # (Art. 164(1)(a)).
    # The CRR pack carries the same value (CRR Art. 161(2)).
    "airb_purchased_corporate_receivables_supervisory_lgd": Feature(
        name="airb_purchased_corporate_receivables_supervisory_lgd",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "161",
            "(2)(a) A-IRB applies the (1)(e)-(g) LGD where PD is from Art. 160(2)(a)/(b)/(6)",
        ),
    ),
    # PS1/26 Art. 161(1)(g): "for dilution risk of purchased corporate receivables where
    # PD is determined in accordance with the first sentence of Article 160(6): 100%".
    # Unlike CRR Art. 161(1)(g), the F-IRB value follows the PD method: a PD the firm
    # (or the obligor's rating) supplied is not PD = the EL estimate for dilution risk,
    # so a corporate dilution row on such a PD landing on F-IRB is a CLS017 demotion
    # (engine/classify/approach.py::_firb_rule_lgd_expr, P1.348).
    "purchased_dilution_supervisory_lgd_requires_el_pd": Feature(
        name="purchased_dilution_supervisory_lgd_requires_el_pd",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "161",
            "(1)(g): the F-IRB dilution LGD only where PD = the dilution EL (160(6))",
        ),
    ),
    # Basel 3.1 re-introduces the 150% high-risk class (PRA PS1/26 Art. 128).
    "b31_high_risk_class_applicable": Feature(
        name="b31_high_risk_class_applicable",
        enabled=True,
        citation=Citation("PS1/26", "128", "Basel 3.1 re-introduces the 150% high-risk class"),
    ),
    # PS1/26 Art. 147(3)(f) assigns exposures to multilateral development banks —
    # ALL of them, with no 0%-risk-weight qualifier (that binds only the (g)
    # international-organisations limb) — to the central-government exposure
    # class, so the CRR Art. 147(4)(c) split of non-named MDBs into the
    # institutions class does NOT survive into Basel 3.1. See also
    # B31_SOVEREIGN_LIKE_ENTITY_TYPES (data/schemas.py), which keeps both mdb and
    # mdb_named quasi-sovereign for the Art. 147A(1)(a) SA-only restriction.
    "crr_non_named_mdb_institution_irb_class": Feature(
        name="crr_non_named_mdb_institution_irb_class",
        enabled=False,
        citation=Citation(
            "PS1/26", "147", "Art. 147(3)(f) assigns all MDBs to the quasi-sovereign class"
        ),
    ),
    # PS1/26 Art. 147(3)(c)-(e) assign regional governments, local authorities and
    # public sector entities to the central-government (quasi-sovereign) class
    # UNCONDITIONALLY, and PS1/26 Art. 147(4) admits only institutions and
    # Art. 119(5) financial institutions to the institutions class — the CRR
    # Art. 147(4)(a)-(b) "not treated as central governments" limbs have no
    # counterpart. So the institution-treated rgla_institution / pse_institution
    # take the central-government IRB class under Basel 3.1 (the base map keeps the
    # CRR institutions value). Gates the step in engine/classify/attributes.py
    # (P1.303); Art. 147A(1)(a) separately makes the class SA-only.
    "b31_quasi_sovereign_irb_class_central_government": Feature(
        name="b31_quasi_sovereign_irb_class_central_government",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "147",
            "Art. 147(3)(c)-(e) all RGLAs and PSEs are assigned to the quasi-sovereign class",
        ),
    ),
    # Basel 3.1 Art. 124E(1)(b)/(2): natural-person RRE re-routed to the
    # materially-dependent track (Art. 124G whole-loan; Art. 124J(1) for other RRE)
    # above the three-property limit, except an exposure secured by the borrower's single primary residence
    # (Art. 124E(1)(a) — an independent limb; P1.473).
    "b31_art_124e_three_property_limit_applies": Feature(
        name="b31_art_124e_three_property_limit_applies",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "124E",
            "natural-person three-property re-route; (1)(a) single primary residence exempt",
        ),
    ),
    # PS1/26 Art. 124E(1): residential RE "is materially dependent on the cash-flows
    # generated by the property unless it is" one of exceptions (a)-(e); Art. 124E(6):
    # commercial RE is dependent "except where each property ... is predominantly used
    # by the borrower for its own business purpose". So an UNASSESSED flag (null
    # ``is_income_producing`` / ``has_income_cover``) resolves to dependent wherever no
    # exception can apply: pure-residential lending to an obligor that is neither a
    # natural person nor social housing ((c) and (e) have no input carrier), and all
    # pure-commercial lending on property typed commercial (property with a null type
    # only for an obligor no exception covers; an exposure flagged ``is_adc``, and
    # property whose type reaches it as "adc", are not regulatory real estate, Art.
    # 124A(1), and are left alone — no type reaches it through a contingent pledge,
    # P1.527). Natural persons stay not
    # dependent (owner decision), with an RE008 warning unless exception (a) or (b)
    # is shown (P1.473's
    # ``is_primary_residence`` or a ``qualifying_property_count``) — see
    # engine/classify/re_dependence.py::_build_has_income_cover_expr (P1.262).
    "re_unassessed_material_dependence_is_dependent": Feature(
        name="re_unassessed_material_dependence_is_dependent",
        enabled=True,
        citation=Citation(
            "PS1/26", "124E", "(1)/(6) RE is materially dependent unless an exception is shown"
        ),
    ),
    # PS1/26 Art. 124E(1): on RESIDENTIAL security an unreported material-dependence
    # flag is "not assessed", not "not dependent", and the Art. 124E(1) exceptions
    # turn on the obligor and the exposure, not on each property — so it must not
    # erase an assessment reported for the same exposure by another property row at
    # the same level, at a less specific collateral level (facility / counterparty)
    # or on the loan row, and a reported assessment must not be dropped (a
    # ``contingent`` pledge's). (Commercial security is the opposite: under Art.
    # 124E(6) an unreported row DOES override a reported False — the Feature below.)
    # The hierarchy takes each level's first reported flag (a ``contingent`` pledge at
    # the exposure's own level) and its most-specific-level coalesce skips a null flag,
    # and the loan
    # row's own ``property_type`` / ``has_income_cover`` survive a collateral frame
    # that does not describe the loan — see engine/hierarchy/enrich.py::
    # add_collateral_ltv and re_income_flag.py::income_flag_level_lookups (P1.262).
    # Off, one row is read per level and a linked property
    # row's null reads as False at its own level (the pre-P1.262 loader default), so
    # the Art. 124E default above could never reach a collateral-borne null: the two
    # Features are on together under Basel 3.1. Not on MIXED residential + commercial
    # security, which has no dependent route (Art. 124(4) residual): there the
    # keep-first row of the most specific level that links a property speaks, null
    # included — engine/hierarchy/re_income_flag.py::settle_income_flag_by_security.
    # Nor on PURE commercial security, which reads each property (the Feature below).
    "re_unassessed_income_flag_defers_to_other_sources": Feature(
        name="re_unassessed_income_flag_defers_to_other_sources",
        enabled=True,
        citation=Citation(
            "PS1/26", "124E", "(1) residential: an unreported flag does not mask a reported one"
        ),
    ),
    # PS1/26 Art. 124E(6): a commercial real estate exposure "is materially dependent
    # ... except where each property that the exposure is secured by is predominantly
    # used by the borrower for its own business purpose". On PURE commercial security
    # (typed commercial, or a null type; a property typed "adc" keeps the pre-P1.262
    # precedence, review round 10)
    # the hierarchy therefore reads every linked property row, at every collateral
    # level: any True -> dependent; else any unreported row -> not assessed (the Art.
    # 124E(6) default above: dependent, RE007); else (every row False) not dependent.
    # The exposure row's own ``has_income_cover`` fills a not-assessed flag. Without
    # it a False on one property row covered an unreported or True row of the same
    # exposure (P1.262 review round 8). Reads the per-level lookups the Feature above
    # writes, so the two are on together —
    # engine/hierarchy/re_income_flag.py::settle_income_flag_by_security.
    "re_commercial_dependence_reads_each_property": Feature(
        name="re_commercial_dependence_reads_each_property",
        enabled=True,
        citation=Citation(
            "PS1/26", "124E", "(6) not dependent only where each property is in owner use"
        ),
    ),
    # Basel 3.1 Art. 123A two-path retail qualification — see packs/crr.py. Gates the
    # B31 SME-auto-qualify + threshold/granularity limbs in
    # engine/classify/attributes.py::_build_qualifies_as_retail_expr.
    "retail_art_123a_two_path_applicable": Feature(
        name="retail_art_123a_two_path_applicable",
        enabled=True,
        citation=Citation("PS1/26", "123A", "two-path regulatory-retail qualification"),
    ),
    # PS1/26 Art. 123(1)(a) categorises "an exposure to one or more natural persons
    # and not an exposure to an SME" as a retail exposure with no further
    # condition; Art. 123A only decides whether it is REGULATORY retail, and
    # Art. 123(3)(c) weights "all other retail exposures that do not qualify as
    # regulatory retail exposures" at 100%. So a natural person failing Art. 123A
    # STAYS in the retail class (where the Art. 123B multiplier can reach it) —
    # the CRR exit to CORPORATE is off. The SME limb is untouched: an SME failing
    # Art. 123(1)(b) is not a retail exposure and still moves to CORPORATE_SME (RE-03).
    "non_qualifying_retail_leaves_retail_class": Feature(
        name="non_qualifying_retail_leaves_retail_class",
        enabled=False,
        citation=Citation(
            "PS1/26", "123", "(1)(a) natural persons are retail; (3)(c) non-regulatory 100%"
        ),
    ),
    # PS1/26 Art. 124K weights an ADC exposure at 150% (100% where pre-sold) whoever the
    # borrower is, so an ADC exposure to an SME keeps the CORPORATE class and never takes
    # the 85% SME weight of Art. 122(11).
    "adc_exposure_leaves_the_sme_class": Feature(
        name="adc_exposure_leaves_the_sme_class",
        enabled=True,
        citation=Citation("PS1/26", "124K", "(1)/(2) an ADC exposure takes the ADC weight"),
    ),
    # Basel 3.1 regulatory monetary thresholds — PRA-native GBP values (Art. 147(5A) /
    # 147(4C)(b)(ii) / 153(4)), EXCEPT sme_balance_sheet which PS1/26 does not restate, so it
    # stays the Commission Rec 2003/361/EC EUR 43m converted at the default 0.8732. B31
    # never FX-syncs (config.py builds B31 thresholds at the fixed 0.8732), so
    # 43m × 0.8732 = 37547600 is frozen byte-identically. The Feature is False (values are
    # final GBP, no × rate). Mirrors RegulatoryThresholds.basel_3_1(0.8732) field-for-field.
    "regulatory_thresholds": FormulaParams(
        name="regulatory_thresholds",
        params={
            "sme_turnover_threshold": Decimal("44000000"),  # GBP 44m (Art. 153(4))
            "sme_balance_sheet_threshold": Decimal("37547600"),  # EUR 43m × 0.8732 (frozen)
            "sme_exposure_threshold": Decimal("0"),  # n/a under Basel 3.1
            "large_corporate_revenue_threshold": Decimal("440000000"),  # GBP 440m (147(4C)(b)(ii))
            "retail_max_exposure": Decimal("880000"),  # GBP 880k (Art. 147(5A))
            "qrre_max_limit": Decimal("90000"),  # GBP 90k (Art. 147(5A)(c))
            "lfse_total_assets_threshold": Decimal("79000000000"),  # GBP 79bn (IRB Part glossary)
        },
        citation=Citation("PS1/26", "147", "PRA-native GBP thresholds (sme_balance_sheet frozen)"),
    ),
    "regulatory_thresholds_fx_derived": Feature(
        name="regulatory_thresholds_fx_derived",
        enabled=False,
        citation=Citation("PS1/26", "147", "Basel 3.1 thresholds are native GBP, no FX conversion"),
    ),
    # Basel 3.1 Art. 147A(1) COREP corporate sub-class split (financial-large /
    # SME / other).
    "b31_exposure_subclass_reporting_applies": Feature(
        name="b31_exposure_subclass_reporting_applies",
        enabled=True,
        citation=Citation("PS1/26", "147A", "three-way corporate COREP exposure-subclass split"),
    ),
    # SME / large-FSE size-test shape (engine/classify/attributes.py
    # ::is_sme_by_size_expr, engine/classify/subtypes.py). Override the CRR Features.
    # The PS1/26 glossary SME is "a micro, small or medium enterprise with an annual
    # turnover of not more than GBP 44 million", the turnover "calculated on the
    # basis of the highest consolidated accounts of the group": turnover only (no
    # balance-sheet limb) and an inclusive bound. The glossary large FSE takes total
    # assets "at the highest level of consolidation at which audited financial
    # statements are available".
    "sme_size_assets_fallback": Feature(
        name="sme_size_assets_fallback",
        enabled=False,
        citation=Citation(
            "PS1/26", "122", "(11) SME per glossary: annual turnover only, no balance-sheet limb"
        ),
    ),
    # Art. 119 institution scope (engine/classify/audit.py, CLS021). PRA2026/19
    # leaves Art. 119(5) blank and limits the class to "Article 119 institutions",
    # which entity_type "financial_institution" does not establish.
    "financial_institution_scope_unproven": Feature(
        name="financial_institution_scope_unproven",
        enabled=True,
        citation=Citation(
            "PS1/26", "119", "(A1) Article 119 institutions; (5) left blank by PRA2026/19"
        ),
    ),
    "sme_turnover_threshold_inclusive": Feature(
        name="sme_turnover_threshold_inclusive",
        enabled=True,
        citation=Citation(
            "PS1/26", "122", "(11) SME per glossary: turnover 'not more than GBP 44 million'"
        ),
    ),
    "lfse_assets_at_highest_consolidation": Feature(
        name="lfse_assets_at_highest_consolidation",
        enabled=True,
        citation=Citation(
            "PS1/26", "153", "(2) large FSE per glossary: assets at highest consolidation"
        ),
    ),
    # Art. 153(2) applies the 1.25 multiplier to "large financial sector entities
    # and unregulated financial sector entities", and the IRB Part glossary (rule
    # 1.3) defines both AS financial sector entities. So a non-retail obligor
    # flagged ``apply_fi_scalar`` is an FSE for Art. 147(4C)(b)(i), 147A(1)(e) and
    # 161(1)(a) (engine/classify/subtypes.py::derive_effective_fse_status).
    "fi_scalar_population_is_fse": Feature(
        name="fi_scalar_population_is_fse",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "153",
            "(2) with IRB Part rule 1.3: large and unregulated FSEs are financial sector entities",
        ),
    ),
    # Basel 3.1 SME correlation uses GBP-native turnover thresholds directly, no
    # EUR FX conversion (PRA PS1/26 Art. 153(4)). Overrides the CRR Feature.
    "irb_correlation_sme_gbp_native": Feature(
        name="irb_correlation_sme_gbp_native",
        enabled=True,
        citation=Citation("PS1/26", "153", "(4) SME correlation uses GBP-native turnover, no FX"),
    ),
    # CCF regime gates (engine/ccf.py). Basel 3.1 Art. 166C: F-IRB CCFs equal SA
    # CCFs (SL slotting → SA). Art. 166D(5): A-IRB EAD floor tests. Override the CRR
    # Features; the CCF tables and the 0.5 floor multiplier stay data-layer constants.
    "firb_uses_sa_ccf": Feature(
        name="firb_uses_sa_ccf",
        enabled=True,
        citation=Citation("PS1/26", "166C", "F-IRB CCFs equal SA CCFs; Art. 147(8) SL uses SA"),
    ),
    "airb_ead_floor_applies": Feature(
        name="airb_ead_floor_applies",
        enabled=True,
        citation=Citation("PS1/26", "166D", "(5) A-IRB EAD floor tests (on-BS + 50% off-BS)"),
    ),
    # A-IRB own-estimate CCF floor (PRA PS1/26 Art. 166D(1) / BCBS CRE32.27):
    # own-estimate CCFs for eligible revolving facilities are floored at 50% of
    # the SA CCF for the same item type. Read in engine/ccf.py::_compute_ccf
    # (Basel-3.1-only; the CRR path uses the raw modelled CCF). Gated by the
    # firb_uses_sa_ccf Feature above.
    "airb_revolving_ccf_floor_multiplier": ScalarParam(
        name="airb_revolving_ccf_floor_multiplier",
        value=Decimal("0.5"),
        citation=Citation("PS1/26", "166D", "(1) own-estimate CCF floor 50% of SA CCF (CRE32.27)"),
    ),
    # A-IRB facility-level EAD floor multiplier (PRA PS1/26 Art. 166D(5)(b)): the
    # Art. 166D(3) single-EAD approach floors EAD at on-BS EAD + 50% of the
    # off-BS EAD measured at the F-IRB CCF. Read in engine/ccf.py::_compute_ead,
    # gated by the airb_ead_floor_applies Feature above.
    "airb_obs_floor_b_multiplier": ScalarParam(
        name="airb_obs_floor_b_multiplier",
        value=Decimal("0.5"),
        citation=Citation("PS1/26", "166D", "(5)(b) facility-level EAD floor — on-BS + 50% off-BS"),
    ),
    # PRA PS1/26 Art. 166A(5), second subparagraph (IRB Part): "An institution
    # shall, for undrawn purchase commitments for revolving purchased
    # receivables, calculate the exposure value using a conversion factor of 40%,
    # except where such commitments meet the criteria set out in point 7 of
    # Column A of Table A1 ... in which case the conversion factor shall be 10%."
    # An IRB rule (Art. 166A governs F-IRB, slotting AND A-IRB), with no
    # own-estimate limb; the SA has no such rule and keeps its Table A1 bucket
    # (TR-02). The 40% / 10% are this article's own values — they coincide with
    # Table A1 rows 5 / 7 today but are cited here, not borrowed from ``sa_ccf``.
    # Read in engine/ccf.py::CCFCalculator._apply_purchased_receivable_ccf.
    "irb_purchased_receivable_commitment_ccf_applies": Feature(
        name="irb_purchased_receivable_commitment_ccf_applies",
        enabled=True,
        citation=Citation(
            "PS1/26", "166A", "(5) IRB revolving purchased-receivables undrawn commitment CCF"
        ),
    ),
    "irb_purchased_receivable_commitment_ccf": ScalarParam(
        name="irb_purchased_receivable_commitment_ccf",
        value=Decimal("0.40"),
        citation=Citation("PS1/26", "166A", "(5) revolving purchase commitment CCF 40%"),
    ),
    "irb_purchased_receivable_commitment_ucc_ccf": ScalarParam(
        name="irb_purchased_receivable_commitment_ucc_ccf",
        value=Decimal("0.10"),
        citation=Citation("PS1/26", "166A", "(5) Table A1 point 7 (UCC) purchase commitment 10%"),
    ),
    # SA CCF table selection: Basel 3.1 Table A1 (OC 40%, LR 10%) vs the CRR Annex I
    # table. Overrides the CRR Feature; gates the provisions pro-rata weighting basis.
    "sa_revised_ccf_table": Feature(
        name="sa_revised_ccf_table",
        enabled=True,
        citation=Citation("PS1/26", "111", "(1) Basel 3.1 revised SA CCF table (Table A1)"),
    ),
    # SA-CCR transitional alpha add-on (PRA PS1/26 Art. 274(2A)): Basel-3.1-only
    # phase-in (2027-2029) of the α=1.4 uplift for legacy CVA-exempt non-financial
    # counterparties carved out to α=1.0. Overrides the CRR Feature; gates the
    # add-on branch in engine/ccr/pipeline_adapter.py.
    "ccr_transitional_alpha_addon_applicable": Feature(
        name="ccr_transitional_alpha_addon_applicable",
        enabled=True,
        citation=Citation(
            "PS1/26", "274", "(2A) transitional alpha add-on for legacy CVA-exempt counterparties"
        ),
    ),
    # SA-CCR α = 1 carve-out (PRA PS1/26 Art. 274(2), new text from 1 Jan 2027):
    # non-financial counterparties and pension scheme arrangements take α = 1
    # (``sa_ccr_alpha_carve_out``). Overrides the CRR Feature; gates the per-NS
    # alpha selection in engine/ccr/pipeline_adapter.py::_attach_alpha_applied.
    "sa_ccr_alpha_nfc_carve_out_applicable": Feature(
        name="sa_ccr_alpha_nfc_carve_out_applicable",
        enabled=True,
        citation=Citation("PS1/26", "274", "(2) α = 1 for NFC / pension-scheme counterparties"),
    ),
    "output_floor": Feature(
        name="output_floor",
        enabled=True,
        citation=Citation("PS1/26", "92"),
    ),
    "output_floor_pct": Schedule(
        name="output_floor_pct",
        steps=(
            (date(2027, 1, 1), Decimal("0.60")),
            (date(2028, 1, 1), Decimal("0.65")),
            (date(2029, 1, 1), Decimal("0.70")),
            (date(2030, 1, 1), Decimal("0.725")),
        ),
        before_first=Decimal("0.0"),
        citation=Citation("PS1/26", "92", "(5)"),
    ),
    # Full (fully-phased-in) output floor — Art. 92 72.5%. Used when a firm
    # voluntarily skips the Art. 92(5) transitional phase-in (the skip_transitional
    # ELECTION on OutputFloorConfig): the floor is the full 72.5% from day one,
    # not the output_floor_pct Schedule value. Consumed in
    # engine/aggregator/aggregator.py::_output_floor_pct.
    "output_floor_pct_full": ScalarParam(
        name="output_floor_pct_full",
        value=Decimal("0.725"),
        citation=Citation("PS1/26", "92", "fully phased-in output floor (72.5%)"),
    ),
    # GCRA cap for OF-ADJ (PRA PS1/26 Art. 92 para 2A): general credit risk
    # adjustments are capped at 1.25% of the risk-weighted exposure amounts
    # calculated under paragraph 3A (the whole book's credit and CCR RWEA at its
    # standardised value — not S-TREA) before entering
    # OF-ADJ = 12.5 * (IRB_T2 - IRB_CET1 - GCRA + SA_T2). Read in
    # engine/aggregator/_floor.py::compute_of_adj, against
    # _floor.py::gcra_cap_base (output floor is Basel-3.1-only).
    "gcra_cap_rate": ScalarParam(
        name="gcra_cap_rate",
        value=Decimal("0.0125"),
        citation=Citation(
            "PS1/26",
            "92",
            "GCRA cap at 1.25% of paragraph-3A risk-weighted exposure amounts (Art. 92 para 2A)",
        ),
    ),
    # Basel-3.1 capital-stack regime GATES (S11d). Mirror the regime-derived
    # `enabled` flags on EquityTransitionalConfig / PostModelAdjustmentConfig
    # (the output_floor gate is the Feature above). The engine sources the on/off
    # gate from these Features; the VALUES (equity transitional RW schedule,
    # mortgage RW floor) and the firm ELECTIONS (opt_out, PMA scalars) stay
    # config-side until the S11e carve.
    "equity_transitional": Feature(
        name="equity_transitional",
        enabled=True,
        citation=Citation("PS1/26", "4.1", "PRA equity transitional regime (Rules 4.1-4.10)"),
    ),
    # PS1/26 Credit Risk: General Provisions rules 4.2/4.3 — the Standardised
    # Transitional Approach weights a firm WITHOUT IRB permission on 31 December
    # 2026 is ASSIGNED (rule 4.1) in place of the Art. 133(3)/(4) 250%/400%, gated
    # by the equity_transitional Feature above. They replace the end-state weights;
    # they are not a floor under them. Two Schedules — standard and higher-risk —
    # mirror EquityTransitionalConfig.basel_3_1()'s {date: (standard_rw,
    # higher_risk_rw)} schedule field-for-field. The FINAL step (1 January 2030) is
    # the Art. 133 end state, not a transitional weight: the transitional period is
    # first step <= date < last step (rule 4.2: "beginning with 1 January 2027 and
    # ending with 31 December 2029"; Annex II: no values in OF 07.00 rows 0371-0374
    # from 1 January 2030). before_first=0.0 marks "before the first step"; the
    # engine never reads it as a weight. Consumed through
    # engine/equity_transitional.py::standardised_transitional_weights (direct
    # equity in engine/equity/calculator.py, and the Art. 222(3) Simple Method
    # equity collateral weight in engine/crm/simple_method.py) and
    # engine/equity/calculator.py::_equity_transitional_rw (the rule 4.8 CIU
    # look-through higher-of).
    "equity_transitional_std_rw": Schedule(
        name="equity_transitional_std_rw",
        steps=(
            (date(2027, 1, 1), Decimal("1.60")),
            (date(2028, 1, 1), Decimal("1.90")),
            (date(2029, 1, 1), Decimal("2.20")),
            (date(2030, 1, 1), Decimal("2.50")),
        ),
        before_first=Decimal("0.0"),
        citation=Citation("PS1/26", "4.2", "transitional standard equity RW (Rules 4.2/4.3)"),
    ),
    "equity_transitional_hr_rw": Schedule(
        name="equity_transitional_hr_rw",
        steps=(
            (date(2027, 1, 1), Decimal("2.20")),
            (date(2028, 1, 1), Decimal("2.80")),
            (date(2029, 1, 1), Decimal("3.40")),
            (date(2030, 1, 1), Decimal("4.00")),
        ),
        before_first=Decimal("0.0"),
        citation=Citation("PS1/26", "4.3", "transitional higher-risk equity RW (Rules 4.2/4.3)"),
    ),
    "post_model_adjustments": Feature(
        name="post_model_adjustments",
        enabled=True,
        citation=Citation(
            "PS1/26", "154", "(4A) IRB post-model adjustments (Art. 153(5A)/154(4A)/158(6A))"
        ),
    ),
    # PRA PS1/26 Art. 154(4A)(b) mortgage RW floor — the 10% minimum risk weight for
    # residential-mortgage IRB exposures, gated by post_model_adjustments above. 0.10
    # is the regulatory DEFAULT; a firm may apply a higher PMA floor by overriding this
    # scalar via ResolvedRulepack.with_overrides. Consumed in
    # engine/irb/adjustments.py::apply_post_model_adjustments (read only when the gate is
    # on, so CRR — Feature off — never resolves it and packs/crr.py omits it).
    "mortgage_rw_floor": ScalarParam(
        name="mortgage_rw_floor",
        value=Decimal("0.10"),
        citation=Citation("PS1/26", "154", "(4A) 10% mortgage RW floor (residential IRB)"),
    ),
    # FCSM equity collateral (Art. 222(3)). The weight is DERIVED from what
    # Chapter 2 would assign a direct exposure to the collateral instrument, so
    # under Basel 3.1 it follows PS1/26 Art. 133(3)'s 250% equity weight rather
    # than CRR Art. 133(2)'s 100%. Overrides the CRR scalar of the same name.
    # This is the END-STATE weight. PS1/26 General Provisions rule 4.2 "modifies
    # paragraph 3 of [...] Article 133" for 2027-2029, so for a firm without IRB
    # permission on 31 December 2026 (rule 4.1) the direct-exposure weight in
    # those years is the ``equity_transitional_std_rw`` Schedule (160% / 190% /
    # 220%); engine/crm/simple_method.py::_fcsm_equity_collateral_rw selects it
    # (P1.392). Rule 4.3 is unreachable: Simple Method equity is main-index
    # (Art. 197(1)(f)), so listed, so never higher risk. Tied to the end-state
    # ``equity_sa_risk_weights`` by
    # tests/unit/crm/test_p1_296_fcsm_equity_collateral_rw.py.
    "fcsm_equity_collateral_rw": ScalarParam(
        name="fcsm_equity_collateral_rw",
        value=Decimal("2.50"),
        citation=Citation(
            "PS1/26",
            "222",
            "Art. 222(3) Chapter 2 weight for a direct equity holding (Art. 133, 250%)",
        ),
    ),
    # The Simple-Method decline (P1.346), on its Basel 3.1 basis. PS1/26 Art. 193
    # (ps126app1.pdf p.169) has no no-worse rule: paragraph 1 is "[Note: Provision
    # left blank]". Paragraph 2A instead lets the firm "choose to disregard any item
    # of credit protection" for the methods paragraph A1 lists, the Financial
    # Collateral Simple Method among them. So under Basel 3.1 the uncapped
    # Art. 222(3) blend is PERMITTED and declining is a FIRM ELECTION. Owner
    # decision (P1.346 sign-off, 2026-11-23): elect it, for the whole Simple-Method
    # leg of an exposure, wherever its collateral weighs more than the exposure
    # itself — the CRR outcome carried forward. Never cite 193(1) for it. Flip
    # enabled=False to apply the uncapped blend.
    "fcsm_decline_non_beneficial": Feature(
        name="fcsm_decline_non_beneficial",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "193",
            "(2A) firm election to disregard Simple-Method collateral that would raise the RWEA",
        ),
    ),
    # PS1/26 Art. 121(6): "Notwithstanding paragraphs 2 to 5, the risk weight
    # assigned to an exposure to an institution for which a credit assessment by
    # a nominated ECAI is not available may not be less than the risk weight
    # applicable to exposures to the central government of the jurisdiction where
    # the institution is incorporated as set out in Article 114(1) and (2)" —
    # where the exposure is not in the local currency and is not a
    # self-liquidating trade item under one year. Overrides the CRR Feature of
    # the same name; CRR has no such paragraph (see packs/crr.py).
    "sa_unrated_institution_sovereign_floor_applies": Feature(
        name="sa_unrated_institution_sovereign_floor_applies",
        enabled=True,
        citation=Citation("PS1/26", "121", "(6) sovereign RW floor for FX unrated institutions"),
    ),
    # PS1/26 Art. 121(6)(b): the floor does not apply where "the exposure is ... a
    # self-liquidating, trade-related contingent item arising from the movement of
    # goods with an original maturity of less than one year". The bound is STRICT
    # (engine/sa/sovereign_floor.py compares with ``<``): a 365-day item derives
    # original_maturity_years == 1.0 and is NOT exempt (review TR-10). Basel 3.1
    # only — read solely behind the Feature above (CRR has no Art. 121(6)).
    "sa_sovereign_floor_trade_exemption_original_maturity_years": ScalarParam(
        name="sa_sovereign_floor_trade_exemption_original_maturity_years",
        value=Decimal(1),
        citation=Citation(
            "PS1/26", "121", "(6)(b) trade contingent original maturity less than one year"
        ),
    ),
    # Basel 3.1 replaces the CRR Art. 230 F-IRB collateral step-functions with
    # the continuous LGD* formula (PS1/26 Art. 230(1)): no overcollateralisation
    # divisor and no minimum collateralisation threshold. Overrides the CRR
    # Features of the same name.
    "firb_overcollateralisation_divisor_applies": Feature(
        name="firb_overcollateralisation_divisor_applies",
        enabled=False,
        citation=Citation("PS1/26", "230", "(1) LGD* formula — no overcollateralisation divisor"),
    ),
    "firb_min_collateralisation_threshold_applies": Feature(
        name="firb_min_collateralisation_threshold_applies",
        enabled=False,
        citation=Citation(
            "PS1/26", "230", "(1) LGD* formula — no minimum collateralisation threshold"
        ),
    ),
    # H_fx on NON-financial collateral under the Foundation Collateral Method
    # (review CL-09, re-opening P1.198 on the verbatim read it was waiting for).
    # ps126app1.pdf page 208-209 of 492, Art. 230(1), read verbatim: "ES = the
    # current value of the collateral received after the application of: (a) the
    # volatility adjustment applicable for the type of collateral (HC), as
    # specified in paragraph 2; (b) a volatility adjustment for any currency
    # mismatch between the exposure and the collateral (Hfx) in accordance with
    # Articles 224, 226, and 227; (c) an adjustment for any maturity mismatch
    # calculated in accordance with Articles 237 to 239." Paragraph 2's table sets
    # HC = 40% for receivables, immovable property and other physical collateral,
    # and nothing limits (b) to financial collateral; Art. 231(1) restates (b) for
    # each Ci of a mixed pool. So a currency-mismatched receivable / property /
    # other-physical pledge takes the Table 4 8% (Art. 226(2) liquidation-period
    # scaling) on top of HC. RWA-INCREASING on such pledges; CRR is unchanged
    # (packs/crr.py). Gates the H_fx expression in engine/crm/haircuts.py.
    "fcm_hfx_applies_to_non_financial": Feature(
        name="fcm_hfx_applies_to_non_financial",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "230",
            "(1)(b) ES after a volatility adjustment for any currency mismatch between "
            "the exposure and the collateral (Hfx), for every FCM collateral type",
        ),
    ),
    # AIRB LGD collateral method (PS1/26 Art. 169A/169B): Basel 3.1 Foundation
    # Collateral Method election + Art. 169B LGD-modelling/insufficient-data fallback
    # route AIRB exposures to the supervisory LGD formula. Overrides the CRR Feature;
    # gates the AIRB-method branches in engine/crm/collateral.py.
    "airb_lgd_collateral_method_applicable": Feature(
        name="airb_lgd_collateral_method_applicable",
        enabled=True,
        citation=Citation(
            "PS1/26", "169A", "AIRB LGD Modelling / Foundation Collateral Method (Art. 169A/169B)"
        ),
    ),
    # Canonical F-IRB supervisory LGD under Basel 3.1 (PRA PS1/26 Art. 161 /
    # CRE32.9-12). Overrides the CRR table of the same name. Key changes:
    # non-FSE senior 45%->40% with a distinct FSE row at 45%; receivables/RE
    # 35%->20%, other physical 40%->25%, dilution risk 75%->100%; Art. 230(2)
    # drops the *_subordinated secured-portion LGDS rows. life_insurance is
    # CRM-only (Art. 232(2)(b), unchanged at 40%).
    "firb_supervisory_lgd": DecisionTable(
        name="firb_supervisory_lgd",
        key_names=("collateral_type", "seniority", "is_fse"),
        rows=(
            (("unsecured", "senior", False), Decimal("0.40")),
            (("unsecured", "senior", True), Decimal("0.45")),
            (("unsecured", "subordinated", False), Decimal("0.75")),
            (("covered_bond", "senior", False), Decimal("0.1125")),
            (("financial_collateral", "senior", False), Decimal("0.00")),
            (("receivables", "senior", False), Decimal("0.20")),
            (("residential_re", "senior", False), Decimal("0.20")),
            (("commercial_re", "senior", False), Decimal("0.20")),
            (("other_physical", "senior", False), Decimal("0.25")),
            (("purchased_receivables", "senior", False), Decimal("0.40")),
            (("purchased_receivables", "subordinated", False), Decimal("1.00")),
            (("purchased_receivables", "dilution_risk", False), Decimal("1.00")),
            (("life_insurance", "senior", False), Decimal("0.40")),
        ),
        citation=Citation("PS1/26", "161", "Basel 3.1 F-IRB supervisory LGD (CRE32.9-12)"),
    ),
    # On-balance-sheet netting perimeter. The PS1/26 text was read and carries
    # both articles forward unchanged: ps126app1.pdf page 171 of 492 states
    # Art. 195(1)-(2) ("mutual claims" / "reciprocal cash balances") and page 180
    # states Art. 205(a) verbatim, each under a "[Note: This rule corresponds to
    # Article NNN of CRR ...]" line. The entry is therefore pinned per regime
    # with the same enabled state as the CRR pack rather than inherited silently.
    "on_bs_netting_perimeter_is_agreement": Feature(
        name="on_bs_netting_perimeter_is_agreement",
        enabled=True,
        citation=Citation(
            "PS1/26",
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
            "deposit and an F-IRB exposure's LGD* falls with it. The IRB row's "
            "Art. 92(3A) S-TREA leg, priced on its Art. 111 SA exposure value, "
            "falls by the netted deposit too where the firm recognises SA funded "
            "CRM in S-TREA (OutputFloorConfig.recognise_sa_funded_crm, P1.474); "
            "with that election off S-TREA is unchanged and only U-TREA falls, "
            "so the floor becomes MORE likely to bind. Flip enabled=False to "
            "restore the single-counterparty (P1.238) keying",
        ),
    ),
    # On-balance-sheet netting currency scope. PS1/26 replaces the CRR same-currency
    # limit (CRR Art. 219: "... which are denominated in the same currency") with an
    # adjustment: Art. 219(1)(b)(ii) nets loans and deposits "adjusted for any
    # currency and maturity mismatches", and Art. 219(2) (ps126app1.pdf page 191 of
    # 492) reflects a currency mismatch "by applying the appropriate volatility
    # adjustment specified in Table 4 in paragraph 1 of Article 224 to the value of
    # the protection". So a deposit protects every loan under the agreement and a
    # mismatched one takes H_fx at on_bs_netting_liquidation_period. Disabled here;
    # enabled in packs/crr.py.
    "on_bs_netting_same_currency_only": Feature(
        name="on_bs_netting_same_currency_only",
        enabled=False,
        citation=Citation(
            "PS1/26",
            "219",
            "(1)(b)(ii)/(2) cross-currency on-B/S netting recognised net of the Table 4 "
            "currency-mismatch volatility adjustment",
        ),
    ),
    # Whether on-balance-sheet netting sets the EXPOSURE VALUE of an SA exposure when
    # the firm elects the Financial Collateral Simple Method (P1.462). ps126app1.pdf
    # page 199-200 of 492, Art. 222(3A), read verbatim: "For the purposes of
    # paragraph 3, the institution shall: (a) for an on-balance sheet exposure: (i)
    # where Article 219 applies, use the exposure value calculated in accordance with
    # that Article". Appendix 1 Part Two (page 221 of 492) asks "Is the funded credit
    # protection on-balance sheet netting?" BEFORE "Has the institution chosen to use
    # the Financial Collateral Simple Method under Article 222(1)?", and on YES:
    # "Institution shall determine the exposure value in accordance with Article
    # 219". So under a Simple Method election the netted deposit reduces the exposure
    # value - net of the Art. 219(2) Table 4 H_fx and the Art. 219(3)/239(2) maturity
    # scaling - and is NOT Simple-Method cash. Enabled here; disabled in
    # packs/crr.py. Applied to SA rows only: an IRB row's output-floor SA-equivalent
    # keeps the deposit in the Simple-Method pool, because the IRB exposure value is
    # not netted for the floor (P2.27) - and, enabled, keeps it outside the Art.
    # 239(1) gate, since Art. 219(3) gives netting the Art. 239(2) scaling instead
    # (so IRB S-TREA does not rise for it). Direction (measured, 6,000 loan / 4,000
    # deposit, SA RW 100%): RWA-increasing for a shorter-dated deposit (2,000 ->
    # 4,525.16) or an on-demand one (2,000 -> 6,000), and for a netted loan that
    # also carries a guarantee (0 -> 2,000). RWA-REDUCING in three limbs: (1) a
    # cross-currency deposit (2,800 -> 2,320, the 8% H_fx replacing the Art.
    # 222(3) 20% floor); (2) a netted deposit beside other Simple-Method
    # collateral weighted above 0% where the two together exceed the gross value
    # (8y GBP deposit + 4,000 CQS 2 corporate bond: 1,500 -> 1,000) - the deposit
    # now comes off the exposure value first, instead of being averaged at 0%
    # against the higher-weighted pledge over the gross value; (3) a netted
    # deposit beside a pledge weighted ABOVE the obligor's own weight, with or
    # without over-collateralisation (main-index equity, 160% in 2027, on the 100%
    # corporate). Without the deposit's 0% in the blend the pledge stands alone
    # and the Art. 193(2A) decline (Feature fcsm_decline_non_beneficial) disregards
    # it: deposit 2,000 + equity 2,000, 5,200 -> 4,000; deposit 4,000 + equity
    # 2,000 (together equal to the loan), 3,200 -> 2,000. Where the blend was
    # declined already, the decline had discarded the deposit with it, and Art.
    # 219 now nets it regardless: deposit 500 + equity 3,000, 6,000 -> 5,500.
    # Unchanged for a same-currency deposit that outlives the loan where nothing
    # else is pledged (2,000), or where the other pledge is weighted at or below
    # the obligor and the two together do not exceed the gross value (1,000 CQS 2
    # bond: 1,500).
    "on_bs_netting_sets_exposure_value_under_fcsm": Feature(
        name="on_bs_netting_sets_exposure_value_under_fcsm",
        enabled=True,
        citation=Citation(
            "PS1/26",
            "222",
            "(3A)(a)(i) where Art. 219 applies the Simple Method uses the Art. 219 "
            "exposure value; Appendix 1 Part Two routes on-B/S netting to Art. 219 first",
        ),
    ),
    # Whether the Simple-Method Art. 239(1) gate compares a pledge with the
    # exposure's maturity CAPPED at five years (P1.462). ps126app1.pdf page 217-218
    # of 492, Art. 238(1), read verbatim: "An institution using any of the methods
    # set out in paragraph 1A shall take the effective maturity of the underlying to
    # be the longest possible remaining time before the obligor is scheduled to
    # fulfil its obligations, subject to a maximum of five years." Art. 238(1A):
    # "The methods are: (a) on-balance sheet netting; (b) the Financial Collateral
    # Comprehensive Method ...; (c) the Foundation Collateral Method; (d) the Other
    # Funded Credit Protection Method; (e) the Risk-Weight Substitution Method; (f)
    # the Parameter Substitution Method." The Simple Method is not on the list (nor
    # in Art. 237 A1), so PS1/26 Art. 239(1) ("an institution using the Financial
    # Collateral Simple Method shall not use the collateral as eligible funded credit
    # protection") compares the plain maturities: a pledge must outlive the loan.
    # Disabled here; enabled in packs/crr.py, whose Art. 238 is unscoped. Measured
    # on a 6,000 loan maturing in 8y, against a capped comparison (which here equals
    # the figure before P1.462): RWA-increasing for a 6y CQS 1 sovereign bond of 4,000
    # (2,800 -> 6,000), RWA-REDUCING for a 6y CQS 3 corporate bond of 500 beside 4,000
    # of cash on a CQS 1 (20%) obligor (675 -> 400) - the rejected bond was weighted
    # above the obligor. Both follow from the text. Read by
    # engine/crm/simple_method.py::compute_fcsm_columns.
    "fcsm_maturity_gate_caps_underlying_maturity": Feature(
        name="fcsm_maturity_gate_caps_underlying_maturity",
        enabled=False,
        citation=Citation(
            "PS1/26",
            "238",
            "(1) caps the underlying's maturity at five years only for the methods in "
            "(1A), which omits the Simple Method, so Art. 239(1) compares plain maturities",
        ),
    ),
    # Liquidation period (business days) carried by every synthetic NETTING_ cash
    # row built in engine/crm/netting.py::generate_netting_collateral, feeding the
    # Art. 226(2) sqrt(T_m/10) scaling of its Table 4 currency-mismatch H_fx.
    # ps126app1.pdf page 191 of 492, Art. 219(2), read verbatim: "Where there is a
    # currency mismatch between the exposure referred to in point (b)(i) of
    # paragraph 1 and the loans and deposits referred to in point (b)(ii) of
    # paragraph 1, the institution shall reflect the mismatch by applying the
    # appropriate volatility adjustment specified in Table 4 in paragraph 1 of
    # Article 224 to the value of the protection. The institution shall apply a 10
    # business day liquidation period. Where marking to market is not conducted
    # daily, the institution shall scale up the volatility adjustment using the
    # formula in paragraph 1 of Article 226." This specific rule governs the netted
    # deposit over the haircut stage's general default (Art. 224(2): 20 days, or 5
    # for an SFT-flagged beneficiary). Direction on a currency-mismatched netted
    # deposit of 300: RWA-REDUCING against the 20-day default (nets 276 instead of
    # 266.06), RWA-increasing against the 5-day SFT default (276 instead of 283.03).
    # The third sentence's Art. 226(1) scale-up is NOT applied to netting rows: no
    # input carries a revaluation frequency for loans or deposits (P1.388).
    "on_bs_netting_liquidation_period": IntParam(
        name="on_bs_netting_liquidation_period",
        value=10,
        citation=Citation(
            "PS1/26",
            "219",
            "(2) on-B/S netting currency mismatch: Table 4 volatility adjustment at a "
            "10 business day liquidation period",
        ),
    ),
    # FCCM collateral-haircut maturity-band structure: Basel 3.1 uses 5 bands
    # (0_1y / 1_3y / 3_5y / 5_10y / 10y_plus) vs the CRR 3 bands. Overrides the CRR
    # Feature; gates _maturity_band_expression in engine/crm/haircuts.py. The
    # haircut VALUES live in the collateral_haircuts DecisionTable below.
    "collateral_haircut_maturity_bands_revised": Feature(
        name="collateral_haircut_maturity_bands_revised",
        enabled=True,
        citation=Citation(
            "PS1/26", "224", "FCCM 5 maturity bands (0_1y / 1_3y / 3_5y / 5_10y / 10y_plus)"
        ),
    ),
    # Basel 3.1 FCCM supervisory haircuts (PRA PS1/26 Art. 224 Tables 1/3 /
    # CRE22.52-53). Overrides the CRR table of the same name. 5 maturity bands
    # (0_1y / 1_3y / 3_5y / 5_10y / 10y_plus); long-dated corporate steps up to
    # 12%/20%, gold 15%->20%, equity 15%/25%->20%/30%. cqs 2 and 3 carry identical
    # values. The non-financial Art. 230(2) HC is ``fcm_non_financial_collateral_haircuts``
    # below, not an Art. 224 row (D4.75).
    "collateral_haircuts": DecisionTable(
        name="collateral_haircuts",
        key_names=("collateral_type", "cqs", "maturity_band", "is_main_index"),
        rows=(
            (("cash", None, None, None), Decimal("0.00")),
            (("gold", None, None, None), Decimal("0.20")),
            (("govt_bond", 1, "0_1y", None), Decimal("0.005")),
            (("govt_bond", 1, "1_3y", None), Decimal("0.02")),
            (("govt_bond", 1, "3_5y", None), Decimal("0.02")),
            (("govt_bond", 1, "5_10y", None), Decimal("0.04")),
            (("govt_bond", 1, "10y_plus", None), Decimal("0.04")),
            (("govt_bond", 2, "0_1y", None), Decimal("0.01")),
            (("govt_bond", 2, "1_3y", None), Decimal("0.03")),
            (("govt_bond", 2, "3_5y", None), Decimal("0.03")),
            (("govt_bond", 2, "5_10y", None), Decimal("0.06")),
            (("govt_bond", 2, "10y_plus", None), Decimal("0.06")),
            (("govt_bond", 3, "0_1y", None), Decimal("0.01")),
            (("govt_bond", 3, "1_3y", None), Decimal("0.03")),
            (("govt_bond", 3, "3_5y", None), Decimal("0.03")),
            (("govt_bond", 3, "5_10y", None), Decimal("0.06")),
            (("govt_bond", 3, "10y_plus", None), Decimal("0.06")),
            (("govt_bond", 4, "0_1y", None), Decimal("0.15")),
            (("govt_bond", 4, "1_3y", None), Decimal("0.15")),
            (("govt_bond", 4, "3_5y", None), Decimal("0.15")),
            (("govt_bond", 4, "5_10y", None), Decimal("0.15")),
            (("govt_bond", 4, "10y_plus", None), Decimal("0.15")),
            (("corp_bond", 1, "0_1y", None), Decimal("0.01")),
            (("corp_bond", 1, "1_3y", None), Decimal("0.03")),
            (("corp_bond", 1, "3_5y", None), Decimal("0.04")),
            (("corp_bond", 1, "5_10y", None), Decimal("0.06")),
            (("corp_bond", 1, "10y_plus", None), Decimal("0.12")),
            (("corp_bond", 2, "0_1y", None), Decimal("0.02")),
            (("corp_bond", 2, "1_3y", None), Decimal("0.04")),
            (("corp_bond", 2, "3_5y", None), Decimal("0.06")),
            (("corp_bond", 2, "5_10y", None), Decimal("0.12")),
            (("corp_bond", 2, "10y_plus", None), Decimal("0.20")),
            (("corp_bond", 3, "0_1y", None), Decimal("0.02")),
            (("corp_bond", 3, "1_3y", None), Decimal("0.04")),
            (("corp_bond", 3, "3_5y", None), Decimal("0.06")),
            (("corp_bond", 3, "5_10y", None), Decimal("0.12")),
            (("corp_bond", 3, "10y_plus", None), Decimal("0.20")),
            # PS1/26 Art. 224 Table 1, "Volatility adjustments for securitisation
            # positions ... point (h) of paragraph 1 of Article 197", 10-day
            # liquidation column (ps126app1.pdf p.203). NOT a clean 2x corporate:
            # these are the PRINTED values. Eligible only for CQS 1-3 non-
            # resecuritisation positions with RW <= 100% (Art. 197(1)(h), gated in
            # haircuts.py).
            (("securitisation", 1, "0_1y", None), Decimal("0.02")),
            (("securitisation", 1, "1_3y", None), Decimal("0.08")),
            (("securitisation", 1, "3_5y", None), Decimal("0.08")),
            (("securitisation", 1, "5_10y", None), Decimal("0.16")),
            (("securitisation", 1, "10y_plus", None), Decimal("0.16")),
            (("securitisation", 2, "0_1y", None), Decimal("0.04")),
            (("securitisation", 2, "1_3y", None), Decimal("0.12")),
            (("securitisation", 2, "3_5y", None), Decimal("0.12")),
            (("securitisation", 2, "5_10y", None), Decimal("0.24")),
            (("securitisation", 2, "10y_plus", None), Decimal("0.24")),
            (("securitisation", 3, "0_1y", None), Decimal("0.04")),
            (("securitisation", 3, "1_3y", None), Decimal("0.12")),
            (("securitisation", 3, "3_5y", None), Decimal("0.12")),
            (("securitisation", 3, "5_10y", None), Decimal("0.24")),
            (("securitisation", 3, "10y_plus", None), Decimal("0.24")),
            (("equity", None, None, True), Decimal("0.20")),
            (("equity", None, None, False), Decimal("0.30")),
        ),
        citation=Citation(
            "PS1/26", "224", "Basel 3.1 FCCM supervisory haircuts (5 maturity bands)"
        ),
    ),
    # PS1/26 Art. 230(2): HC for each non-financial Foundation Collateral Method
    # type ("Receivables 20% 40% / Immovable property 20% 40% / Other physical
    # collateral 25% 40%", the LGDS and HC columns). Art. 230(1) builds ES "after
    # the application of: (a) the volatility adjustment applicable for the type of
    # collateral (HC), as specified in paragraph 2". Overrides the CRR entry of the
    # same name, which is 0 for every type (CRR Art. 229 values C itself; C*/C**
    # do the work, both deleted here). Not scaled by the Art. 226 liquidation
    # period (engine/crm/haircuts.py).
    "fcm_non_financial_collateral_haircuts": LookupTable(
        name="fcm_non_financial_collateral_haircuts",
        entries={
            "receivables": Decimal("0.40"),
            "real_estate": Decimal("0.40"),
            "other_physical": Decimal("0.40"),
        },
        key="collateral_category",
        citation=Citation(
            "PS1/26",
            "230",
            "(2) HC 40% receivables / immovable property / other physical collateral",
        ),
    ),
    # =========================================================================
    # SA INSTITUTION ECRA CQS RISK-WEIGHT TABLES (PRA PS1/26 Art. 120)
    # CQS-enum-keyed; read back into data/tables as dict[CQS, Decimal]. These are
    # the Basel-3.1 ECRA values (CQS2=30%, long-term unrated=40% SCRA Grade A),
    # previously mis-homed as B31 literals inside data/tables/crr_risk_weights.py.
    # =========================================================================
    "institution_rw_b31_ecra": LookupTable(
        name="institution_rw_b31_ecra",
        entries={
            CQS.CQS1: Decimal("0.20"),
            CQS.CQS2: Decimal("0.30"),
            CQS.CQS3: Decimal("0.50"),
            CQS.CQS4: Decimal("1.00"),
            CQS.CQS5: Decimal("1.00"),
            CQS.CQS6: Decimal("1.50"),
            CQS.UNRATED: Decimal("0.40"),
        },
        key="cqs",
        citation=Citation("PS1/26", "120", "Table 3 ECRA institution RW (CQS2 30%, unrated 40%)"),
        default=Decimal("0.40"),
    ),
    "institution_short_term_rw_b31_ecra": LookupTable(
        name="institution_short_term_rw_b31_ecra",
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
        citation=Citation("PS1/26", "120", "(2) Table 4 ECRA short-term institution RW"),
        default=Decimal("0.20"),
    ),
    # =========================================================================
    # SA CORPORATE / COVERED-BOND CQS RISK-WEIGHT TABLES (PRA PS1/26 Art. 122/129)
    # Raw-int-keyed (1-6, None for unrated) to match the data/tables int-keyed
    # dicts read back via _build_int_cqs_rw_df. Corporate CQS3=75% (vs CRR 100%).
    # =========================================================================
    "b31_corporate_risk_weights": LookupTable(
        name="b31_corporate_risk_weights",
        entries={
            1: Decimal("0.20"),
            2: Decimal("0.50"),
            3: Decimal("0.75"),
            4: Decimal("1.00"),
            5: Decimal("1.50"),
            6: Decimal("1.50"),
            None: Decimal("1.00"),
        },
        key="cqs",
        citation=Citation("PS1/26", "122", "(2) Table 6 corporate RW (CQS3 75%, CQS5 150%)"),
        default=Decimal("1.00"),
    ),
    "b31_covered_bond_risk_weights": LookupTable(
        name="b31_covered_bond_risk_weights",
        entries={
            1: Decimal("0.10"),
            2: Decimal("0.20"),
            3: Decimal("0.20"),
            4: Decimal("0.50"),
            5: Decimal("0.50"),
            6: Decimal("1.00"),
        },
        key="cqs",
        citation=Citation("PS1/26", "129", "(4) Table 7 covered-bond RW (= CRR Table 6A)"),
        default=Decimal("1.00"),
    ),
    # Unrated covered-bond RW derived from the issuing institution's own RW
    # (PRA PS1/26 Art. 129(5)): 7-input chain incl. ECRA CQS2 (0.30->0.15),
    # SCRA Grade A (0.40->0.20) / B (0.75->0.35), and (5)(b) 0.50->0.25.
    "covered_bond_unrated_derivation_b31": LookupTable(
        name="covered_bond_unrated_derivation_b31",
        entries={
            Decimal("0.20"): Decimal("0.10"),
            Decimal("0.30"): Decimal("0.15"),
            Decimal("0.40"): Decimal("0.20"),
            Decimal("0.50"): Decimal("0.25"),
            Decimal("0.75"): Decimal("0.35"),
            Decimal("1.00"): Decimal("0.50"),
            Decimal("1.50"): Decimal("1.00"),
        },
        key="issuer_institution_rw",
        citation=Citation("PS1/26", "129", "(5) unrated CB derivation from issuer RW (7-input)"),
        default=Decimal("1.00"),
    ),
    # Unrated covered-bond RW direct from issuer SCRA grade (PRA PS1/26
    # Art. 129(5)): SCRA grade -> institution RW -> CB RW, pre-resolved.
    "b31_covered_bond_unrated_from_scra": LookupTable(
        name="b31_covered_bond_unrated_from_scra",
        entries={
            "A_ENHANCED": Decimal("0.15"),
            "A": Decimal("0.20"),
            "B": Decimal("0.35"),
            "C": Decimal("1.00"),
        },
        key="scra_grade",
        citation=Citation("PS1/26", "129", "(5) unrated CB RW direct from issuer SCRA grade"),
        default=Decimal("1.00"),
    ),
    # =========================================================================
    # SA INSTITUTION SCRA / ECRA SHORT-TERM TABLES (PRA PS1/26 Art. 120 / 121 / 122)
    # SCRA (unrated) tables are str-keyed by grade; ECRA short-term + dedicated
    # short-term-ECAI tables are raw-int-keyed by CQS (1-6).
    # =========================================================================
    "b31_scra_risk_weights": LookupTable(
        name="b31_scra_risk_weights",
        entries={
            "A": Decimal("0.40"),
            "A_ENHANCED": Decimal("0.30"),
            "B": Decimal("0.75"),
            "C": Decimal("1.50"),
        },
        key="scra_grade",
        # PS1/26 Art. 121(2) Table 5 and the Art. 121(5) 30% limb — not Art. 120,
        # which is the ECRA (rated) article (ps126app1.pdf pp.42-43; P5.42).
        citation=Citation(
            "PS1/26", "121", "(2) Table 5 SCRA long-term RW by grade; A_ENHANCED is (5)"
        ),
        default=Decimal("1.50"),
    ),
    "b31_scra_short_term_risk_weights": LookupTable(
        name="b31_scra_short_term_risk_weights",
        entries={
            "A": Decimal("0.20"),
            "A_ENHANCED": Decimal("0.20"),
            "B": Decimal("0.50"),
            "C": Decimal("1.50"),
        },
        key="scra_grade",
        citation=Citation("PS1/26", "121", "(3)/(4) Table 5A SCRA short-term RW by grade"),
        default=Decimal("1.50"),
    ),
    "b31_ecra_short_term_risk_weights": LookupTable(
        name="b31_ecra_short_term_risk_weights",
        entries={
            1: Decimal("0.20"),
            2: Decimal("0.20"),
            3: Decimal("0.20"),
            4: Decimal("0.50"),
            5: Decimal("0.50"),
            6: Decimal("1.50"),
        },
        key="cqs",
        citation=Citation("PS1/26", "120", "(2) Table 4 ECRA short-term (long-term rating, <=3m)"),
        default=Decimal("1.50"),
    ),
    "b31_ecra_short_term_ecai_risk_weights": LookupTable(
        name="b31_ecra_short_term_ecai_risk_weights",
        entries={
            1: Decimal("0.20"),
            2: Decimal("0.50"),
            3: Decimal("1.00"),
            4: Decimal("1.50"),
            5: Decimal("1.50"),
        },
        key="cqs",
        citation=Citation(
            "PS1/26", "120", "(2B) Table 4A dedicated short-term ECAI institution RW"
        ),
        default=Decimal("1.50"),
    ),
    "b31_corporate_short_term_ecai_risk_weights": LookupTable(
        name="b31_corporate_short_term_ecai_risk_weights",
        entries={
            1: Decimal("0.20"),
            2: Decimal("0.50"),
            3: Decimal("1.00"),
            4: Decimal("1.50"),
            5: Decimal("1.50"),
            6: Decimal("1.50"),
        },
        key="cqs",
        citation=Citation("PS1/26", "122", "(3) Table 6A dedicated short-term ECAI corporate RW"),
        default=Decimal("1.50"),
    ),
    # =========================================================================
    # SA B31 CORPORATE / RETAIL / DEFAULTED / CURRENCY-MISMATCH TAIL SCALARS
    # =========================================================================
    "b31_corporate_investment_grade_rw": ScalarParam(
        name="b31_corporate_investment_grade_rw",
        value=Decimal("0.65"),
        citation=Citation("PS1/26", "122", "(6)(a) investment-grade corporate 65%"),
    ),
    "b31_corporate_non_investment_grade_rw": ScalarParam(
        name="b31_corporate_non_investment_grade_rw",
        value=Decimal("1.35"),
        citation=Citation("PS1/26", "122", "(6)(b) non-investment-grade corporate 135%"),
    ),
    "b31_corporate_sme_rw": ScalarParam(
        name="b31_corporate_sme_rw",
        value=Decimal("0.85"),
        citation=Citation("PS1/26", "122", "SME corporate 85% (CRE20.47)"),
    ),
    "b31_subordinated_debt_rw": ScalarParam(
        name="b31_subordinated_debt_rw",
        value=Decimal("1.50"),
        citation=Citation("PS1/26", "133", "subordinated debt 150% flat (CRE20.49)"),
    ),
    "b31_defaulted_rw_high_provision": ScalarParam(
        name="b31_defaulted_rw_high_provision",
        value=Decimal("1.00"),
        citation=Citation("PS1/26", "127", "defaulted, provisions >= 20%"),
    ),
    "b31_defaulted_rw_low_provision": ScalarParam(
        name="b31_defaulted_rw_low_provision",
        value=Decimal("1.50"),
        citation=Citation("PS1/26", "127", "defaulted, provisions < 20%"),
    ),
    "b31_defaulted_provision_threshold": ScalarParam(
        name="b31_defaulted_provision_threshold",
        value=Decimal("0.20"),
        citation=Citation("PS1/26", "127", "20% provision threshold"),
    ),
    "b31_defaulted_resi_re_non_income_rw": ScalarParam(
        name="b31_defaulted_resi_re_non_income_rw",
        value=Decimal("1.00"),
        citation=Citation("PS1/26", "127", "defaulted general RESI RE (non-income) 100% flat"),
    ),
    "b31_retail_transactor_rw": ScalarParam(
        name="b31_retail_transactor_rw",
        value=Decimal("0.45"),
        citation=Citation("PS1/26", "123", "QRRE transactor 45%"),
    ),
    "b31_retail_payroll_loan_rw": ScalarParam(
        name="b31_retail_payroll_loan_rw",
        value=Decimal("0.35"),
        citation=Citation("PS1/26", "123", "(4) payroll/pension loan 35%"),
    ),
    # PS1/26 Art. 123(4)(d): the 35% above needs "the maximum original maturity of
    # the loan is equal to or less than 10 years". INCLUSIVE bound, compared on the
    # calendar (engine/sa/payroll_loan.py). Overrides the CRR entry of the same name
    # (same value, CRR Art. 123 final subparagraph point (d)).
    "retail_payroll_loan_max_original_maturity_years": ScalarParam(
        name="retail_payroll_loan_max_original_maturity_years",
        value=Decimal(10),
        citation=Citation("PS1/26", "123", "(4)(d) payroll/pension loan original maturity <= 10y"),
    ),
    "b31_retail_non_regulatory_rw": ScalarParam(
        name="b31_retail_non_regulatory_rw",
        value=Decimal("1.00"),
        citation=Citation("PS1/26", "123", "(3)(c) non-regulatory retail 100%"),
    ),
    # NOT a PS1/26 limb (RE-04): Art. 123A(1)(b)(ii) is the GBP 880,000 aggregate
    # test alone. The 0.2% is BCBS CRE20.66, read only when a firm elects it
    # (``enforce_retail_granularity``, default False) as its method of evidencing
    # the qualitative Art. 123A(1)(b)(iii) "significant number of exposures".
    "b31_retail_granularity_limit": ScalarParam(
        name="b31_retail_granularity_limit",
        value=Decimal("0.002"),
        citation=Citation(
            "PS1/26",
            "123A",
            "(1)(b)(iii) optional evidencing method: BCBS CRE20.66 0.2% test, no PS1/26 limb",
        ),
    ),
    # PRA PS1/26 commencement date — the Basel 3.1 SA framework (including the
    # Art. 123B currency-mismatch multiplier this date gates) takes effect on
    # 1 January 2027; reporting dates strictly before fall under pre-Basel-3.1
    # treatment. Relocated from data/tables (S13-g) as the first DateParam.
    "b31_effective_date": DateParam(
        name="b31_effective_date",
        value=date(2027, 1, 1),
        citation=Citation("PS1/26", "123B", "Basel 3.1 commencement date (1 Jan 2027)"),
    ),
    "b31_currency_mismatch_multiplier": ScalarParam(
        name="b31_currency_mismatch_multiplier",
        value=Decimal("1.5"),
        citation=Citation("PS1/26", "123B", "currency-mismatch 1.5x RW multiplier"),
    ),
    "b31_currency_mismatch_rw_cap": ScalarParam(
        name="b31_currency_mismatch_rw_cap",
        value=Decimal("1.50"),
        citation=Citation("PS1/26", "123B", "currency-mismatch absolute RW cap 150%"),
    ),
    "b31_currency_mismatch_hedge_coverage_floor": ScalarParam(
        name="b31_currency_mismatch_hedge_coverage_floor",
        value=Decimal("0.90"),
        citation=Citation("PS1/26", "123B", "(2) multiplier waived when hedge coverage >= 90%"),
    ),
    # SA B31 REAL-ESTATE EXPR SCALARS (PRA PS1/26 Art. 124I/124J/124K/124L)
    "b31_cre_income_junior_rw_low": ScalarParam(
        name="b31_cre_income_junior_rw_low",
        value=Decimal("1.00"),
        citation=Citation("PS1/26", "124I", "(3)(a) junior CRE LTV<=60% 100%"),
    ),
    "b31_cre_income_junior_rw_mid": ScalarParam(
        name="b31_cre_income_junior_rw_mid",
        value=Decimal("1.25"),
        citation=Citation("PS1/26", "124I", "(3)(b) junior CRE 60-80% 125%"),
    ),
    "b31_cre_income_junior_rw_high": ScalarParam(
        name="b31_cre_income_junior_rw_high",
        value=Decimal("1.375"),
        citation=Citation("PS1/26", "124I", "(3)(c) junior CRE LTV>80% 137.5%"),
    ),
    "b31_rre_residual_rw_natural_person": ScalarParam(
        name="b31_rre_residual_rw_natural_person",
        value=Decimal("0.75"),
        citation=Citation("PS1/26", "124L", "(a) natural person / retail-SME 75%"),
    ),
    "b31_rre_residual_rw_retail_sme": ScalarParam(
        name="b31_rre_residual_rw_retail_sme",
        value=Decimal("0.75"),
        citation=Citation("PS1/26", "124L", "(a) retail-qualifying SME 75%"),
    ),
    "b31_rre_residual_rw_other_sme": ScalarParam(
        name="b31_rre_residual_rw_other_sme",
        value=Decimal("0.85"),
        citation=Citation("PS1/26", "124L", "(b) other SME 85%"),
    ),
    "b31_rre_residual_rw_social_housing_floor": ScalarParam(
        name="b31_rre_residual_rw_social_housing_floor",
        value=Decimal("0.75"),
        citation=Citation("PS1/26", "124L", "(c) social housing floor 75%"),
    ),
    "b31_adc_risk_weight": ScalarParam(
        name="b31_adc_risk_weight",
        value=Decimal("1.50"),
        citation=Citation("PS1/26", "124K", "(1) ADC 150%"),
    ),
    "b31_adc_presold_risk_weight": ScalarParam(
        name="b31_adc_presold_risk_weight",
        value=Decimal("1.00"),
        citation=Citation("PS1/26", "124K", "(2) qualifying residential pre-sold ADC 100%"),
    ),
    "b31_other_re_income_dependent_rw": ScalarParam(
        name="b31_other_re_income_dependent_rw",
        value=Decimal("1.50"),
        citation=Citation("PS1/26", "124J", "(1) other-RE income-dependent 150%"),
    ),
    "b31_other_re_cre_floor_rw": ScalarParam(
        name="b31_other_re_cre_floor_rw",
        value=Decimal("0.60"),
        citation=Citation("PS1/26", "124J", "(3)(b) other-RE CRE floor 60%"),
    ),
    # Art. 124E(1)(b)/(2) three-property limit: a natural person meets it with "no
    # more than three qualifying properties" — residential properties, other than
    # their primary residence, securing residential RE exposures to them (or to a
    # property SPV they guarantee), across all lenders, each housing unit counted
    # (Art. 124E(4)). A count strictly above this re-routes to the materially-
    # dependent whole-loan track (Art. 124G) unless limb (a) holds (P1.473).
    "b31_rre_three_property_limit": IntParam(
        name="b31_rre_three_property_limit",
        value=3,
        citation=Citation(
            "PS1/26", "124E", "(1)(b)/(2) max qualifying properties, primary residence excluded"
        ),
    ),
    # RE general loan-split secured portion RW + cap (RRE Art. 124F / CRE Art. 124H)
    # and the income-RRE junior-charge multiplier + LTV gate (Art. 124G(2)).
    "b31_residential_general_secured_rw": ScalarParam(
        name="b31_residential_general_secured_rw",
        value=Decimal("0.20"),
        citation=Citation("PS1/26", "124F", "(1) RRE loan-split secured portion 20%"),
    ),
    "b31_residential_general_max_secured_ratio": ScalarParam(
        name="b31_residential_general_max_secured_ratio",
        value=Decimal("0.55"),
        citation=Citation("PS1/26", "124F", "(1) RRE loan-split cap 55% of value"),
    ),
    "b31_residential_income_junior_multiplier": ScalarParam(
        name="b31_residential_income_junior_multiplier",
        value=Decimal("1.25"),
        citation=Citation("PS1/26", "124G", "(2) junior income-RRE 1.25x multiplier"),
    ),
    "b31_residential_income_junior_ltv_threshold": ScalarParam(
        name="b31_residential_income_junior_ltv_threshold",
        value=Decimal("0.50"),
        citation=Citation("PS1/26", "124G", "(2) junior multiplier applies above 50% LTV"),
    ),
    "b31_commercial_general_secured_rw": ScalarParam(
        name="b31_commercial_general_secured_rw",
        value=Decimal("0.60"),
        citation=Citation("PS1/26", "124H", "(1) CRE loan-split secured portion 60%"),
    ),
    "b31_commercial_general_max_secured_ratio": ScalarParam(
        name="b31_commercial_general_max_secured_ratio",
        value=Decimal("0.55"),
        citation=Citation("PS1/26", "124H", "(2) CRE loan-split cap 55% of value"),
    ),
    # Income-producing RE LTV-band tables (whole-loan RW by LTV). The final
    # None-bound band is the catch-all; the data layer renders these to the
    # historical list[dict] (ltv_lower / ltv_upper=999.0 sentinel / risk_weight)
    # and the SA RE expr builders compile them to the cumulative LTV when/then.
    "b31_residential_income_ltv_bands": BandedTable(
        name="b31_residential_income_ltv_bands",
        bands=(
            (Decimal("0.50"), Decimal("0.30")),
            (Decimal("0.60"), Decimal("0.35")),
            (Decimal("0.70"), Decimal("0.40")),
            (Decimal("0.80"), Decimal("0.50")),
            (Decimal("0.90"), Decimal("0.60")),
            (Decimal("1.00"), Decimal("0.75")),
            (None, Decimal("1.05")),
        ),
        input="ltv",
        citation=Citation("PS1/26", "124G", "Table 6B income-producing RRE LTV bands"),
    ),
    "b31_commercial_income_ltv_bands": BandedTable(
        name="b31_commercial_income_ltv_bands",
        bands=(
            (Decimal("0.80"), Decimal("1.00")),
            (None, Decimal("1.10")),
        ),
        input="ltv",
        citation=Citation("PS1/26", "124I", "(1)/(2) income-producing CRE LTV bands"),
    ),
    # SA specialised-lending risk weights by SL type (PRA PS1/26 Art. 122A-122B).
    "b31_sa_sl_risk_weights": LookupTable(
        name="b31_sa_sl_risk_weights",
        entries={
            "object_finance": Decimal("1.00"),
            "commodities_finance": Decimal("1.00"),
            "project_finance_pre_operational": Decimal("1.30"),
            "project_finance_operational": Decimal("1.00"),
            "project_finance_high_quality": Decimal("0.80"),
        },
        key="sl_type",
        citation=Citation("PS1/26", "122A", "SA specialised-lending risk weights"),
    ),
    # ---------------------------------------------------------------------
    # BA-CVA (Basel-3.1-only) — PRA PS1/26 Credit Valuation Adjustment Risk
    # Part, Chapter 4. The CVA risk capital charge has no CRR equivalent
    # (CRR Art. 382 advanced/standardised CVA is replaced wholesale), so the
    # feature is True only here; packs/crr.py declares it False, so the CVA
    # roll-up is a clean no-op under CRR. Consumed by engine/cva/ba_cva.py via
    # engine/stages/aggregate.py.
    # ---------------------------------------------------------------------
    "cva_ba_cva": Feature(
        name="cva_ba_cva",
        enabled=True,
        citation=Citation(
            "PS1/26", "4.1", "BA-CVA in scope (Credit Valuation Adjustment Risk Part)"
        ),
    ),
    # DS_BA-CVA discount scalar applied to K_reduced (PS1/26 CVA Part 4.2,
    # page 399): OFR_CVA = DS_BA-CVA x K_reduced.
    "ds_ba_cva": ScalarParam(
        name="ds_ba_cva",
        value=Decimal("0.65"),
        citation=Citation("PS1/26", "4.2", "DS_BA-CVA = 0.65 (reduced BA-CVA own-funds scalar)"),
    ),
    # Supervisory correlation rho (PS1/26 CVA Part 4.2, page 399): used inside
    # K_reduced = sqrt[(rho.SUM SCVA_c)^2 + (1-rho^2).SUM SCVA_c^2].
    "cva_ba_supervisory_correlation": ScalarParam(
        name="cva_ba_supervisory_correlation",
        value=Decimal("0.50"),
        citation=Citation("PS1/26", "4.2", "rho = 50% supervisory correlation parameter"),
    ),
    # Supervisory discount rate (PS1/26 CVA Part 4.3, page 400): the 0.05 rate
    # inside DF_NS = (1 - e^(-0.05.M_NS)) / (0.05.M_NS).
    "cva_ba_supervisory_discount_rate": ScalarParam(
        name="cva_ba_supervisory_discount_rate",
        value=Decimal("0.05"),
        citation=Citation("PS1/26", "4.3", "supervisory discount rate 0.05 in DF_NS"),
    ),
    # Supervisory CVA risk weights RW_c by (sector x credit quality) per the
    # PS1/26 CVA Part 4.4 table (page 401). Investment grade ("IG") vs high
    # yield / non-rated ("HY_NR"). Consumed by engine/cva/ba_cva.py.
    "cva_ba_supervisory_risk_weights": DecisionTable(
        name="cva_ba_supervisory_risk_weights",
        key_names=("cva_rw_sector", "cva_rw_rating_band"),
        rows=(
            (("SOVEREIGN", "IG"), Decimal("0.005")),
            (("SOVEREIGN", "HY_NR"), Decimal("0.020")),
            (("LOCAL_GOVERNMENT", "IG"), Decimal("0.010")),
            (("LOCAL_GOVERNMENT", "HY_NR"), Decimal("0.040")),
            (("FINANCIAL", "IG"), Decimal("0.050")),
            (("FINANCIAL", "HY_NR"), Decimal("0.120")),
            (("PENSION_FUND", "IG"), Decimal("0.035")),
            (("PENSION_FUND", "HY_NR"), Decimal("0.085")),
            (("BASIC_MATERIALS", "IG"), Decimal("0.030")),
            (("BASIC_MATERIALS", "HY_NR"), Decimal("0.070")),
            (("CONSUMER", "IG"), Decimal("0.030")),
            (("CONSUMER", "HY_NR"), Decimal("0.085")),
            (("TECHNOLOGY", "IG"), Decimal("0.020")),
            (("TECHNOLOGY", "HY_NR"), Decimal("0.055")),
            (("HEALTHCARE", "IG"), Decimal("0.015")),
            (("HEALTHCARE", "HY_NR"), Decimal("0.050")),
            (("OTHER", "IG"), Decimal("0.050")),
            (("OTHER", "HY_NR"), Decimal("0.120")),
        ),
        citation=Citation("PS1/26", "4.4", "supervisory CVA risk weight table (sector x IG/HY-NR)"),
        # Conservative catch-all = Other sector HY/NR (12.0%) for unmapped keys.
        default=Decimal("0.120"),
    ),
    # ---------------------------------------------------------------------
    # Full BA-CVA (eligible CVA hedges) — PRA PS1/26 CVA Part 4.5-4.10.
    # Engaged only when the firm supplies eligible CVA hedges; otherwise the
    # reduced charge above applies. Consumed by engine/cva/ba_cva.py.
    # ---------------------------------------------------------------------
    # beta: hedging-disallowance weight in the K_full blend
    # K_full = beta x K_reduced + (1 - beta) x K_hedged (PS1/26 CVA Part 4.5,
    # page 401).
    "cva_ba_beta": ScalarParam(
        name="cva_ba_beta",
        value=Decimal("0.25"),
        citation=Citation("PS1/26", "4.5", "hedging-disallowance weight beta in K_full blend"),
    ),
    # r_hc supervisory correlation between the credit spread of counterparty c
    # and a single-name hedge h, keyed on the hedge's correlation band
    # (PS1/26 CVA Part 4.10, page 403): references directly = 100%, legally
    # related = 80%, shares sector and region = 50%.
    "cva_ba_single_name_hedge_correlation": DecisionTable(
        name="cva_ba_single_name_hedge_correlation",
        key_names=("cva_hedge_correlation_band",),
        rows=(
            (("IDENTICAL",), Decimal("1.00")),
            (("LEGALLY_RELATED",), Decimal("0.80")),
            (("SAME_SECTOR_REGION",), Decimal("0.50")),
        ),
        citation=Citation("PS1/26", "4.10", "r_hc single-name hedge supervisory correlation"),
        # Most conservative single-name correlation (lowest hedge offset) for
        # unmapped bands.
        default=Decimal("0.50"),
    ),
    # Index-hedge supervisory diversification multiplier applied to RW_i for
    # index eligible BA-CVA hedges (PS1/26 CVA Part 4.8(1)/(2), page 403):
    # RW_i_ind = (table RW) x 0.70.
    "cva_ba_index_diversification_factor": ScalarParam(
        name="cva_ba_index_diversification_factor",
        value=Decimal("0.70"),
        citation=Citation("PS1/26", "4.8", "index-hedge supervisory diversification multiplier"),
    ),
    # ------------------------------------------------------------------
    # Reporting template inventory (Phase 7 S6): the CRR set plus the
    # PS1/26 additions — OF 02.01 (output floor, Art. 92(2A)) and the
    # CMS1/CMS2 capital-plus-buffers disclosures. Ids are the
    # template-bundle field names; ``variant`` selects the Basel 3.1
    # TemplateSpec (147A corporate sub-class split, revised C08 layouts).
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
            "of_02_01",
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
            "cms1",
            "cms2",
        ),
        variant="b31",
        citation=Citation(
            "PS1/26", "430", "adds OF 02.01 (output floor) + CMS1/CMS2 to the CRR reporting set"
        ),
    ),
}
