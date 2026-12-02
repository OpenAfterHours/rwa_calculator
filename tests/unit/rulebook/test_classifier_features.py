"""
Pins for the S8 classifier regime Features.

Phase 5 S8 moved the classifier stage's regime branches off
``config.is_basel_3_1`` and onto cited pack Features (the FX-derived thresholds
and overridable elections those branches read stay in ``config`` → S11):

- ``approach_restrictions_b31_applicable`` (S8a) gates the Basel 3.1 Art. 147A(1)
  IRB-approach restriction family in ``engine/classify/{approach,audit}.py``
  (FSE/large-corp/institution no A-IRB, sovereign-like + equity SA-only,
  IPRE/HVCRE slotting-only, plus the CLS008 large-corp conservatism warning).
- ``b31_high_risk_class_applicable`` (S8b) gates the Art. 128 150% high-risk class
  (CRR omitted it via SI 2021/1078, rewriting HIGH_RISK→OTHER; B31 retains it).
- ``b31_art_124e_three_property_limit_applies`` (S8b) gates the Art. 124E(1)(b)/(2)
  natural-person RRE three-property income-producing re-route.
- ``b31_exposure_subclass_reporting_applies`` (S8b) gates the Art. 147A(1) COREP
  corporate exposure-subclass split.
- ``b31_quasi_sovereign_irb_class_central_government`` (P1.303) gates the PS1/26
  Art. 147(3)(c)-(e) central-government IRB class of institution-treated RGLAs /
  PSEs.
- ``re_unassessed_material_dependence_is_dependent`` (P1.262) gates the PS1/26
  Art. 124E(1)/(6) default: an unassessed real-estate exposure is materially
  dependent unless an exception can apply.
- ``sa_re_split_income_rre_whole_loan_path_applies`` (P1.262) gates the PS1/26
  Art. 124G(1) whole-loan route for a dependent residential exposure.
- ``sa_re_split_income_untyped_cre_whole_loan_path_applies`` (P1.262 review
  round 9) gates the PS1/26 Art. 124I(1)/(2) whole-loan route for a dependent
  exposure whose property has no ``property_type`` (commercial by value alone).
- ``re_unassessed_income_flag_defers_to_other_sources`` (P1.262, hierarchy
  stage) gates the Basel 3.1 level precedence: an unreported flag on a linked
  property row defers to one reported at a less specific level or on the loan
  row. Off under CRR — the owner's "CRR unchanged" sign-off, NOT a regulatory
  difference: CRR has no route yet for a dependent residential exposure outside
  the mortgage class (a P1.262 residual).
- ``re_commercial_dependence_reads_each_property`` (P1.262 review round 8,
  hierarchy stage) gates the PS1/26 Art. 124E(6) reading of pure commercial
  security: dependent if any linked property row reports True, not assessed if
  any reports nothing, not dependent only where every row reports False. Off
  under CRR, again the "CRR unchanged" sign-off.

Each S8 Feature's value mirrors ``config.is_basel_3_1`` per regime (CRR False /
Basel 3.1 True), so this pin is the byte-identical-parity contract. The two
P1.348 purchased-receivables Features are pinned here too, and one of them is on
in both regimes: CRR Art. 161(2) and PS1/26 Art. 161(2)(a) agree that an A-IRB
institution applies the Art. 161(1)(e)-(g) value (the Feature is the reversal
switch, not a regime branch).

References:
- CRR Art. 147 (no Art. 147A restrictions) / PRA PS1/26 Art. 147A(1).
"""

from __future__ import annotations

from datetime import date

import pytest

from rwa_calc.rulebook.resolve import resolve

_CRR_PACK = resolve("crr", date(2026, 1, 1))
_B31_PACK = resolve("b31", date(2027, 1, 1))

# (feature name, enabled under CRR, enabled under Basel 3.1)
_FEATURE_MATRIX = [
    ("approach_restrictions_b31_applicable", False, True),
    ("b31_high_risk_class_applicable", False, True),
    ("b31_art_124e_three_property_limit_applies", False, True),
    ("b31_exposure_subclass_reporting_applies", False, True),
    ("retail_art_123a_two_path_applicable", False, True),
    # P1.303: PS1/26 Art. 147(3)(c)-(e) institution-treated RGLAs / PSEs are
    # quasi-sovereigns; CRR Art. 147(4)(a)-(b) keeps them institutions.
    ("b31_quasi_sovereign_irb_class_central_government", False, True),
    # P1.348: PS1/26 Art. 161(2)(a) / CRR Art. 161(2) give A-IRB the purchased corporate
    # receivables LGD (own LGD only on a reliable EL decomposition) — both regimes.
    ("airb_purchased_corporate_receivables_supervisory_lgd", True, True),
    # P1.348: PS1/26 Art. 161(1)(g) binds the F-IRB dilution LGD to PD = the dilution EL
    # estimate; CRR Art. 161(1)(g) has no PD condition.
    ("purchased_dilution_supervisory_lgd_requires_el_pd", False, True),
    # P1.262: PS1/26 Art. 124E(1)/(6) unassessed-is-dependent default, and the
    # Art. 124G(1) whole-loan route the RE-split flagging gives a dependent RRE row.
    ("re_unassessed_material_dependence_is_dependent", False, True),
    ("sa_re_split_income_rre_whole_loan_path_applies", False, True),
    # P1.262 review round 9: the Art. 124I whole-loan route for an untyped property.
    ("sa_re_split_income_untyped_cre_whole_loan_path_applies", False, True),
    ("re_unassessed_income_flag_defers_to_other_sources", False, True),
    # P1.262 review round 8: PS1/26 Art. 124E(6) "each property" on commercial security.
    ("re_commercial_dependence_reads_each_property", False, True),
]


@pytest.mark.parametrize(("name", "crr_enabled", "b31_enabled"), _FEATURE_MATRIX)
def test_classifier_feature_values_per_regime(
    name: str, crr_enabled: bool, b31_enabled: bool
) -> None:
    # Arrange / Act / Assert
    assert _CRR_PACK.feature(name) is crr_enabled
    assert _B31_PACK.feature(name) is b31_enabled
