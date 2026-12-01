"""
P1.262 — PS1/26 Art. 124E: real estate is materially dependent unless an exception is shown.

Pipeline position:
    Loader -> HierarchyResolver -> Classifier -> CRMProcessor -> RealEstateSplitter
    -> SACalculator -> Aggregator (``PipelineOrchestrator.run_with_data``)

What is under test:
    PS1/26 Art. 124E(1) makes a residential real estate exposure materially
    dependent on the property's cash flows "unless it is" one of exceptions
    (a)-(e); Art. 124E(6) makes a commercial one dependent "except where each
    property ... is predominantly used by the borrower for its own business
    purpose". The engine used to read an UNREPORTED dependence flag as "not
    dependent": the loader defaulted ``is_income_producing`` /
    ``has_income_cover`` to False and the hierarchy filled a null to False, so
    a corporate residential loan took the Art. 124F 20% loan-split instead of
    Art. 124G Table 6B. A residential loan to a corporate that WAS flagged
    dependent was never routed to the real-estate class at all and stayed at
    its corporate weight.

    Under Basel 3.1 the engine now treats an unreported flag as dependent
    where no Art. 124E exception can apply — residential lending to an obligor
    that is neither a natural person nor social housing, and all commercial
    lending — and routes a dependent residential exposure whole to Art. 124G.
    Natural persons with an unreported flag keep the not-dependent treatment
    (owner decision pending P1.473's primary-residence field) with an RE008
    warning. CRR has no default rule (non-dependence is a condition of
    Art. 125(2)(b) / 126(2)(b)): an unreported flag on its own still reads as
    not dependent there.

    Under Basel 3.1 an unreported flag no longer masks a flag reported at
    another level (a counterparty-level property row, or the loan row's own
    ``has_income_cover``): the loader's False used to win the most-specific-level
    coalesce over a reported True. CRR is unchanged by P1.262, precedence
    included (the owner's sign-off): its legs here pin the pre-P1.262 figures.
    That is NOT the conservative reading for every CRR obligor — CRR has no route
    yet for a dependent residential exposure outside the mortgage class, which
    keeps its counterparty weight instead of CRR Art. 124(1) 100%, so honouring
    the True would LOWER a CQS 1 corporate's RWA (140,000 -> 80,000). That CRR
    defect is a recorded P1.262 residual; the pins flip when it is fixed.

    The Art. 124G(1) whole-loan route has no counterparty-type limit (unlike its
    Art. 124H(3) sibling, which excludes natural persons and SMEs): the guard
    set pins an SME at an LTV inside and above 100% and a natural person
    outside the mortgage class. It does take pure residential security only:
    a dependent MIXED exposure keeps its pre-P1.262 corporate weight (a recorded
    residual), pinned so a copy of the ``rre_eligible`` sibling (no ``~has_cre``)
    goes red. Non-qualifying residential property to a corporate with the flag
    unreported now takes Art. 124J(1) 150% (increasing, pinned).

    Keeping the loan row's own property data when an unrelated collateral frame
    is present is RWA-REDUCING for obligors weighted above the real-estate
    weight: a CQS 5 corporate (150%) with commercial property on the loan row
    falls to Art. 124I / 124H(3) 100% — 600,000 to 400,000 on an SA row, and the
    same 200,000 off an IRB row's Standardised-equivalent RWA (S-TREA). Both are
    pinned absolutely.

    The residential default itself LOWERS RWA wherever the Art. 124F blend is
    above Art. 124G: a CQS 5 corporate at LTV 0.9 (282,222.22 to 240,000), and
    — because Art. 124F(2) cuts the 20% band by charges held by others that rank
    ahead while Art. 124G(2) only multiplies by 1.25 — an UNRATED corporate behind
    prior charges of 40% / 50% of the property value (280,000 / 346,666.67 to
    250,000). Those junior-charge legs are the only ones with a prior charge, so
    they alone pin Art. 124G(2) on the whole-loan route. Mixed residential +
    commercial security with the flag unreported is pinned as a residual: not
    dependent, 240,000 / 160,000 against about 260,000 under the dependent
    Art. 124(4) split, for want of a per-part dependent route (OWNER: P1.533).
    For the same reason the Basel 3.1 level precedence stops at mixed security: a True
    reported only at a less specific level or on the loan row does not reach it
    (letting it through LOWERED a CQS 1 corporate's 160,000 / 133,333.33 to
    80,000), so those rows keep the pre-P1.262 split too. The ADC and default
    terms of the whole-loan route are pinned by exposure class (dropping either
    leaves RWA unchanged but moves the row into Art. 112(1)(i)).

    A reported flag must also REACH the exposure (review round 7). Round 6 read
    one property row per level and none pledged with ``beneficiary_type =
    "contingent"``, so an explicit False on a contingent's own pledge, or on a
    second property row beside an unreported one, was resolved as unassessed —
    dependent, with an RE007 that said the flag was "not supplied" — 42,222 too
    LOW for a CQS 5 corporate at LTV 0.9 (282,222.22 -> 240,000). Basel 3.1 now
    reads both; mixed security keeps the level's keep-first row (round 6), and
    CRR is unchanged. RE007 says what the engine read, never "not supplied".

    The commercial default — and the round-8 each-property rule, under which a
    True beside a False makes the exposure dependent — LOWERED RWA against the
    pre-P1.262 base for an SME weighted 150% at a high LTV (review round 8). Art.
    124H(3), for obligors other than natural persons and SMEs, is capped at the
    Art. 124I weight; the Art. 124H(1) split for an SME is 60% up to 55% of the
    property value and the counterparty weight "in accordance with Article 124L"
    on the rest. The base gave that rest the SME's own class weight, so for an SME
    weighted 150% (CQS 5 / 6) above LTV 1.2375 its split exceeded the Art. 124I(2)
    110%, and a CQS 5 SME at LTV 1.5 fell from 468,000 to 440,000 (unreported, or
    [False, True]) and a CQS 6 SME at LTV 2.0 from 501,000 to 440,000. Since P1.496
    the rest takes Art. 124L(1)(c) 85% (Art. 124L(1)(a)-(c) do not depend on a
    rating), so the split is at most 85% and below every Art. 124I weight: on the
    current engine the same loans attested not dependent are 303,333.33 / 312,500,
    and the default RAISES them to 440,000. The 440,000 pins are absolute;
    "pre-P1.262" in their comments is that base.

    The output floor (LESSONS D1): the SA risk-weight transforms also price the
    Standardised-equivalent RWA of IRB rows, so the commercial default moves the
    S-TREA of IRB rows with commercial security from Art. 124H to Art. 124I, and
    non-qualifying residential security from Art. 124J(2) to 124J(1). Both moves
    increase S-TREA for the IRB legs pinned here — corporates that are not SMEs,
    under Art. 124H(3), and Art. 124J — and, on the current engine, for an IRB SME
    too: its Standardised-equivalent Art. 124H(1) split takes the same Art. 124L
    weight on the rest (the F-IRB CQS 5 SME at LTV 1.5: ``sa_rwa`` 303,333.33
    attested not dependent, 440,000 unreported; the pre-P1.262 base gave 278,000
    either way, its rest at the Art. 124L(1)(b) 75%). The residential route goes
    through the splitter, which never touches IRB rows, so a corporate's qualifying residential
    exposure's Standardised-equivalent weight stays the counterparty's. The
    loan-row fallback LOWERS S-TREA for a CQS 5 corporate (above).

    A property with no ``property_type`` (review round 9) is commercial by value
    to the hierarchy but invisible to every weight keyed on the type, so round 8
    resolved it dependent and then priced a corporate at its counterparty weight
    (a CQS 1 corporate 80,000, below every Art. 124 weight for a dependent
    exposure) and a natural person by Art. 124G. Basel 3.1 now resolves an
    unreported flag on it dependent only where no Art. 124E exception can apply
    under either paragraph, and routes a dependent row whole to Art. 124I; a
    natural person stays not dependent with RE008. Pinned absolutely in both
    regimes (CRR unchanged). That route LOWERS RWA for an explicit True on
    untyped security of an obligor weighted above the Art. 124I weight, because
    Art. 124I(1)/(2) weight "the entirety" with no counterparty term: a CQS 5
    corporate falls from its 150% (600,000) to 400,000 at LTV 0.5, 440,000 at
    LTV 0.9 and, behind prior charges, 500,000 (Art. 124I(3)(b)). Pinned
    absolutely; the CRR legs stay at 600,000.

    "No property_type" is a NULL type (review round 10). Round 9's test was "not
    typed commercial", so a property typed "adc" (valid, no DQ006) was resolved
    and routed as untyped — a CQS 5 corporate flagged True fell from 600,000 to
    400,000, outside the signed-off slice. An ADC exposure is not regulatory real
    estate (PS1/26 Art. 124A(1)) and takes Art. 124K, so P1.262 now leaves an
    "adc"-typed row exactly where it was, pinned at the pre-P1.262 figures in both
    regimes; that it misses Art. 124K is a pre-existing defect (a residual).

    Review round 11 applies the same reading to an exposure the classifier flags
    ``is_adc``: Art. 124E does not govern it, so an unreported flag reads as not
    dependent and neither RE007 nor RE008 counts it (round 10 resolved it dependent
    and counted it in RE007; Art. 124K(1) priced it at 600,000 either way). It also
    records, OWNER: P1.527, that the "adc" reading needs the type to REACH the
    exposure: the hierarchy reads no property attribute through a ``contingent``
    pledge, so a property typed "adc" pledged to a CQS 1 corporate's contingent is
    resolved and routed as untyped (400,000 with RE007, against 240,000 for its
    loan-pledged twin), and a natural person's property typed "commercial" there
    stays not dependent (80,000 with RE008, where Art. 124E(6) / 124I give 400,000).

    Review round 12 pins the Art. 124E(1)(b) three-property breach for a natural
    person identified by entity type alone (``individual``, ``is_natural_person``
    unset). P1.262 reads a natural person the same way everywhere
    (``natural_person_expr``); before it the breach read the flag alone, so such
    an obligor with four qualifying properties kept the Art. 124F split (165,333.33)
    where its flagged twin took Art. 124G 50% (200,000). Basel 3.1 now gives both
    200,000. The move is mostly UP and DOWN behind charges ranking ahead (review
    round 13): at LTV 0.70 behind prior charges of 0.50 of the value the Art. 124F
    split was 377,142.86, and Art. 124G(2) gives 200,000, the flagged twin's figure
    on both trees. CRR has no three-property limit and is unchanged (140,000).

    Review round 13 also limits the breach to residential security. Art.
    124E(1)(b) / (2) is an exception for residential exposures; commercial ones
    are decided by Art. 124E(6) alone. The breach was OR-ed onto every row, so an
    attested False on a flagged natural person's commercial property was
    overridden: Art. 124I 100% (400,000) instead of Art. 124H(1) 60% (240,000), on
    main too. That leg now falls to 240,000 (DOWN, the rule's result); the
    entity-type legs stay at 400,000, not dependent, because the Art. 124H(1)
    natural-person choice reads the flag alone (a residual, OWNER: P1.534). CRR is
    unchanged.

    Review round 14 pins the output-floor side of rounds 12 and 13 (LESSONS D1). A
    natural person's row is in ``retail_mortgage`` before any splitter, and the SA
    transforms price its Standardised-equivalent weight from the resolved flag, so
    both rounds move the S-TREA of A-IRB rows directly, in both directions: up at
    LTV 0.75 (165,333.33 -> 200,000), down behind prior charges (377,142.86 ->
    200,000) and for the attested commercial leg (400,000 -> 240,000). Over the five
    A-IRB legs S-TREA falls 1,542,476.19 -> 1,240,000 and, the floor binding, the
    post-floor total 875,485.71 -> 694,000. U-TREA does not move.

Each leg's hand calculation is in ``tests/fixtures/p1_262/p1_262.py``.

References:
    - PRA PS1/26 Art. 124E(1)/(6), 124F(1)/(2), 124G(1)/(2), 124H(1)/(3),
      124I(1)/(2)/(3)
    - PRA PS1/26 Art. 124(4): mixed real estate exposures
    - CRR Art. 124(1), 125(2)(b), 126(2)(b), 501 (CRR legs)
    - PRA PS1/26 Art. 92(2A): the output floor (S-TREA)
    - IMPLEMENTATION_PLAN.md: P1.262
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.contracts.errors import CalculationError
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.p1_262.p1_262 import (
    ADC_CRE_NULL_Q1,
    ADC_FLAG_NULL_CASES,
    ADC_RRE_NULL,
    ADC_TYPED_PROPERTY_CASES,
    B31_REPORTING_DATE,
    COLLATERAL_CASES,
    COMMERCIAL_EACH_PROPERTY_CASES,
    COMMERCIAL_HIGH_LTV_SME_CASES,
    CONTINGENT_SUPPLIED_CASES,
    CONTINGENT_TYPED_CASES,
    CORP5_RRE_NULL,
    CORP_RRE_NQ_NULL,
    CORP_RRE_NULL,
    CORP_RRE_PRIOR40_NULL,
    CORP_RRE_PRIOR50_NULL,
    CORP_RRE_TRUE,
    CRE2_Q1_NULL_FALSE,
    CRE2_SME5_FALSE_TRUE_150,
    CRE2_SME_FALSE_FALSE,
    CRE2_SME_FALSE_NULL,
    CRE2_SME_FALSE_TRUE,
    CRE2_SME_NULL_FALSE,
    CRE_SME5_NULL_150,
    CRE_SME6_NULL_200,
    CREF_SME_FALSE_FACNULL,
    CREL_SME_FALSE_CPNULL,
    CREL_SME_FALSE_CPTRUE,
    CREL_SME_NULL_CPFALSE,
    CREX_SME_NULL_LOANFALSE,
    CRR_REPORTING_DATE,
    CT5_RRE_FALSE,
    CT_ADC_NULL_Q1,
    CT_CRE_NULL_NP,
    CT_RRE_FALSE,
    CT_RRE_NULL,
    CT_RRE_TRUE,
    EAD,
    GUARD_CASES,
    GUARD_TERM_CASES,
    IRB_CASES,
    IRB_COMMERCIAL_EACH_PROPERTY_CASES,
    IRB_CORP1_CRE_NULL,
    IRB_CORP5_CRE_NULL,
    IRB_CORP_RRE_NQ_NULL,
    IRB_CORP_RRE_NULL,
    IRB_CORP_RRE_TRUE,
    IRB_CRE2_Q1_FALSE_FALSE,
    IRB_CRE2_Q1_NULL_FALSE,
    IRB_LOAN_ROW_CASES,
    IRB_OWN_LGD,
    IRB_Q1_CRE_LOAN_NULL,
    IRB_Q5_CRE_LOAN_FALSE,
    IRB_Q5_CRE_LOAN_NULL,
    IRB_THREE_PROPERTY_BREACH_CASES,
    L2_MIX_NULL_TRUE,
    L2_NULL_FALSE,
    L2_NULL_FALSE_Q5,
    L2_NULL_TRUE,
    LEVEL_PRECEDENCE_CASES,
    LOAN_ROW_CASES,
    LOAN_ROW_REDUCING_CASES,
    LVL_CP_TRUE,
    LVL_LOAN_TRUE,
    MIX_LOAN_TRUE,
    MIX_RRE_CRE_NULL,
    MIX_RRE_CRE_TRUE,
    MIXED_LEVEL_CASES,
    MIXED_NULL_CASES,
    NP_CRE_C4_F,
    NP_CRE_NULL,
    NP_LVL_LOAN_TRUE,
    NP_RRE_C3,
    NP_RRE_C4,
    NP_RRE_C4_JR,
    NP_RRE_NULL,
    NP_RRE_TRUE_CORP,
    NP_UNT_NULL,
    NPU_CRE_C4_F,
    NPU_CRE_C4_F90,
    NPU_RRE_C4,
    NPU_RRE_C4_JR,
    NPU_RRE_NULL,
    OUTRANKING_CLASS_CASES,
    PRIOR_CHARGE_CASES,
    Q1_ADC_NULL,
    Q1_ADC_TRUE,
    Q1_CRE_LOAN_NULL,
    Q1_MIX_CP_TRUE,
    Q1_MIX_LOAN_TRUE,
    Q1_MIX_RRE_CRE_NULL,
    Q1_RES_CPTRUE,
    Q1_RES_LOANTRUE,
    Q1_UNT_FALSE,
    Q1_UNT_NULL,
    Q1_UNT_TRUE,
    Q5_ADC_TRUE,
    Q5_ADC_TRUE_LTV90,
    Q5_CRE_LOAN_FALSE,
    Q5_CRE_LOAN_NULL,
    Q5_UNT_TRUE,
    Q5_UNT_TRUE_LTV90,
    Q5_UNT_TRUE_PRIOR30,
    RW_124F_LTV_40,
    RW_124F_NP_LTV_75,
    RW_124G_LTV_40,
    RW_124G_LTV_75,
    RW_124G_LTV_90,
    RW_124I_LTV_50,
    RW_CRR_125,
    RW_CRR_126,
    RW_CRR_CORPORATE,
    SAME_LEVEL_CASES,
    SH_LVL_CP_TRUE,
    SH_RRE_NULL,
    SME_ADC_NULL,
    SME_CRE_LOAN_NULL,
    SME_CRE_LOAN_TRUE,
    SME_CRE_NULL,
    SME_RRE_NULL_90,
    SME_RRE_NULL_110,
    SME_RRE_PRIOR40_NULL,
    SME_RRE_PRIOR50_NULL,
    SME_UNT_NULL,
    THREE_PROPERTY_BREACH_CASES,
    THREE_PROPERTY_BREACH_CRE_CASES,
    THREE_PROPERTY_BREACH_RRE_CASES,
    UNTYPED_PROPERTY_CASES,
    Case,
    build_bundle,
    build_irb_bundle,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _config(regime: str) -> CalculationConfig:
    if regime == "b31":
        return CalculationConfig.basel_3_1(
            reporting_date=B31_REPORTING_DATE, permission_mode=PermissionMode.STANDARDISED
        )
    return CalculationConfig.crr(
        reporting_date=CRR_REPORTING_DATE, permission_mode=PermissionMode.STANDARDISED
    )


def _run(
    regime: str, cases: tuple[Case, ...], *, with_unrelated_collateral: bool = False
) -> tuple[pl.DataFrame, list[CalculationError]]:
    bundle = build_bundle(cases, with_unrelated_collateral=with_unrelated_collateral)
    result = PipelineOrchestrator().run_with_data(bundle, _config(regime))
    assert result.sa_results is not None, "SA-only run produced no SA results"
    return result.sa_results.collect(), list(result.errors)


def _legs(df: pl.DataFrame, case: Case) -> pl.DataFrame:
    """Every SA row descended from the case's loan (an RE split gives `_sec` / `_res`)."""
    return df.filter(
        (pl.col("exposure_reference") == case.loan_ref)
        | (pl.col("split_parent_id") == case.loan_ref)
    )


def _priced_leg(df: pl.DataFrame, case: Case) -> dict[str, object]:
    """The one leg carrying the exposure value (a zero-EAD `_res` leg is ignored)."""
    legs = _legs(df, case).filter(pl.col("ead_final") > 0.0)
    assert legs.height == 1, f"{case.ref}: expected one priced leg, got {legs.height}"
    return legs.row(0, named=True)


def _rwa(df: pl.DataFrame, case: Case) -> float:
    return float(_legs(df, case)["rwa_final"].sum())


def _codes(errors: list[CalculationError]) -> set[str]:
    return {error.code for error in errors}


# ---------------------------------------------------------------------------
# Module-scoped pipeline runs (one per regime x bundle)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def b31_run() -> tuple[pl.DataFrame, list[CalculationError]]:
    """Basel 3.1 SA run over the collateral-borne cases."""
    return _run("b31", COLLATERAL_CASES)


@pytest.fixture(scope="module")
def crr_run() -> tuple[pl.DataFrame, list[CalculationError]]:
    """CRR SA run over the same cases (controls)."""
    return _run("crr", COLLATERAL_CASES)


@pytest.fixture(scope="module")
def loan_row_runs() -> dict[str, tuple[pl.DataFrame, pl.DataFrame]]:
    """The loan-row cases per regime, run without and with an unrelated collateral frame."""
    return {
        regime: (
            _run(regime, LOAN_ROW_CASES)[0],
            _run(regime, LOAN_ROW_CASES, with_unrelated_collateral=True)[0],
        )
        for regime in ("b31", "crr")
    }


# ---------------------------------------------------------------------------
# Basel 3.1 — the default flips where no Art. 124E exception can apply
# ---------------------------------------------------------------------------


class TestB31UnreportedFlagIsDependentWithoutAnException:
    """Art. 124E(1)/(6): no exception shown -> materially dependent."""

    def test_corporate_residential_null_flag_takes_124g_whole(self, b31_run) -> None:
        # Arrange
        df, _ = b31_run
        # Act
        leg = _priced_leg(df, CORP_RRE_NULL)
        # Assert — one whole residential leg at Table 6B LTV <= 50%, not a 20% split.
        assert leg["exposure_reference"] == CORP_RRE_NULL.loan_ref
        assert leg["exposure_class"] == "residential_mortgage"
        assert leg["has_income_cover"] is True
        assert leg["risk_weight"] == pytest.approx(RW_124G_LTV_40)
        assert _rwa(df, CORP_RRE_NULL) == pytest.approx(EAD * RW_124G_LTV_40)

    def test_cqs5_corporate_residential_null_flag_takes_124g_not_the_blend(self, b31_run) -> None:
        # Arrange — the RWA-REDUCING slice: 124G 60% < the 124F blend 70.556%.
        df, _ = b31_run
        # Act
        leg = _priced_leg(df, CORP5_RRE_NULL)
        # Assert
        assert leg["risk_weight"] == pytest.approx(RW_124G_LTV_90)
        assert _rwa(df, CORP5_RRE_NULL) == pytest.approx(EAD * RW_124G_LTV_90)

    @pytest.mark.parametrize("case", [SME_CRE_NULL, NP_CRE_NULL], ids=lambda c: c.ref)
    def test_commercial_null_flag_takes_124i_for_every_obligor(self, b31_run, case) -> None:
        # Arrange — Art. 124E(6) has no counterparty-type exception.
        df, _ = b31_run
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert leg["has_income_cover"] is True
        assert leg["risk_weight"] == pytest.approx(RW_124I_LTV_50)
        assert _rwa(df, case) == pytest.approx(EAD * RW_124I_LTV_50)

    def test_defaulted_flags_raise_re007(self, b31_run) -> None:
        # Arrange
        _, errors = b31_run
        # Act
        re007 = [e for e in errors if e.code == "RE007"]
        # Assert — one aggregate warning naming the six defaulted rows: the four
        # no exception can cover, and the two natural persons with no
        # qualifying_property_count and no attested home (NP_RRE_NULL, NPU_RRE_NULL),
        # for whom neither Art. 124E(1)(a) nor (b) is shown.
        assert len(re007) == 1
        assert "6 " in re007[0].message


class TestB31DependentResidentialIsRoutedToRealEstate:
    """Art. 124(1) / 124G(1): a dependent RRE exposure to a corporate is real estate."""

    def test_corporate_residential_flag_true_takes_124g_not_the_corporate_weight(
        self, b31_run
    ) -> None:
        # Arrange — RWA-REDUCING: HEAD priced this at the corporate 100%.
        df, _ = b31_run
        # Act
        leg = _priced_leg(df, CORP_RRE_TRUE)
        # Assert
        assert leg["exposure_class"] == "residential_mortgage"
        assert leg["risk_weight"] == pytest.approx(RW_124G_LTV_40)
        assert _rwa(df, CORP_RRE_TRUE) == pytest.approx(EAD * RW_124G_LTV_40)


# PS1/26 Art. 124G Table 6B, hand-calculated in the fixture docstring (guard set).
_GUARD_EXPECTED = {
    # case ref -> (risk weight, RWA)
    SME_RRE_NULL_90.ref: (0.60, 240_000.0),  # 80-90% band
    SME_RRE_NULL_110.ref: (1.05, 420_000.0),  # > 100% band
    NP_RRE_TRUE_CORP.ref: (0.50, 200_000.0),  # 70-80% band
}


@pytest.fixture(scope="module")
def b31_guard_run() -> tuple[pl.DataFrame, list[CalculationError]]:
    """Basel 3.1 SA run over the guard set."""
    return _run("b31", GUARD_CASES)


class TestB31WholeLoanRouteHasNoCounterpartyLimit:
    """Art. 124(1) / 124G(1): no natural-person or SME carve-out (review round 3).

    Its sibling, the Art. 124H(3) whole-loan path, excludes natural persons and
    SMEs (``is_npsme``); copying that guard onto the Art. 124G route left all
    earlier legs green, so these legs pin the counterparty types it would drop.
    """

    @pytest.mark.parametrize("case", GUARD_CASES, ids=lambda c: c.ref)
    def test_dependent_residential_takes_124g_whole(self, b31_guard_run, case) -> None:
        # Arrange
        df, _ = b31_guard_run
        expected_rw, expected_rwa = _GUARD_EXPECTED[case.ref]
        # Act
        leg = _priced_leg(df, case)
        # Assert — one whole residential leg at its Table 6B band, absolute RWA.
        assert leg["exposure_reference"] == case.loan_ref
        assert leg["exposure_class"] == "residential_mortgage"
        assert leg["risk_weight"] == pytest.approx(expected_rw)
        assert _rwa(df, case) == pytest.approx(expected_rwa)

    @pytest.mark.parametrize("case", GUARD_CASES, ids=lambda c: c.ref)
    def test_each_leg_is_a_type_a_copied_is_npsme_guard_would_drop(
        self, b31_guard_run, case
    ) -> None:
        # Arrange — adequacy (LESSONS C11): each leg must reach the splitter in a
        # non-real-estate class AS a natural person or an SME, or it proves
        # nothing about that half of a copied ``is_npsme`` guard.
        df, _ = b31_guard_run
        # Act
        leg = _priced_leg(df, case)
        # ``is_sme`` is null where the turnover is unknown; the guard reads null as False.
        npsme = (leg["cp_is_natural_person"], leg["is_sme"] is True)
        # Assert
        assert leg["pre_crm_exposure_class"] in {"corporate", "corporate_sme"}
        assert npsme == ((True, False) if case is NP_RRE_TRUE_CORP else (False, True))
        assert leg["re_split_mode"] == "whole"


class TestB31ExceptionsKeepTheLoanSplit:
    """Where an exception is shown, 124F stands; where none is, the exposure is dependent.

    Art. 124E(1) makes residential real estate materially dependent "unless" an
    exception applies. A natural person with no ``qualifying_property_count`` and no
    attested single primary residence shows neither (a) nor (b), so the exposure is
    dependent (RE007) — the strict reading master adopted (2026-12-01).
    """

    def test_natural_person_inside_three_property_limit_keeps_124f(self, b31_run) -> None:
        # Arrange — exception (b) evidenced by the count.
        df, _ = b31_run
        # Act
        rwa = _rwa(df, NP_RRE_C3)
        # Assert
        assert rwa == pytest.approx(EAD * RW_124F_NP_LTV_75)

    def test_natural_person_with_unknown_count_is_dependent_under_124g(self, b31_run) -> None:
        # Arrange — no count and no attested home: no Art. 124E(1) exception is
        # shown, so the flag resolves True and Table 6B weighs the whole loan.
        df, _ = b31_run
        # Act
        leg = _priced_leg(df, NP_RRE_NULL)
        # Assert
        assert leg["has_income_cover"] is True
        assert _rwa(df, NP_RRE_NULL) == pytest.approx(EAD * RW_124G_LTV_75)

    def test_natural_person_by_entity_type_alone_resolves_like_the_flagged_one(
        self, b31_run
    ) -> None:
        # Arrange — ``is_natural_person`` unset, entity type "individual": the same
        # Art. 124E(1) reading as the flagged natural person (an entity-type natural
        # person inside the limit keeps exception (b): the unit truth table).
        df, _ = b31_run
        # Act
        flags = _legs(df, NPU_RRE_NULL)["has_income_cover"].to_list()
        # Assert
        assert flags == [True]
        assert _rwa(df, NPU_RRE_NULL) == pytest.approx(_rwa(df, NP_RRE_NULL))

    def test_social_housing_keeps_124f(self, b31_run) -> None:
        # Arrange — exception (d).
        df, _ = b31_run
        # Act
        rwa = _rwa(df, SH_RRE_NULL)
        # Assert
        assert rwa == pytest.approx(EAD * RW_124F_LTV_40)

    def test_unassessed_natural_person_residential_raises_re007_not_re008(self, b31_run) -> None:
        # Arrange
        _, errors = b31_run
        # Act
        codes = _codes(errors)
        # Assert — the unknown-count natural persons are named by RE007 (dependent),
        # and nothing in this run is kept not dependent without an exception.
        assert "RE007" in codes
        assert "RE008" not in codes


# ---------------------------------------------------------------------------
# CRR — no default rule: an unreported flag on its own still reads as not dependent
# ---------------------------------------------------------------------------


class TestCrrHasNoDependenceDefault:
    """CRR Art. 125(2)(b) / 126(2)(b): non-dependence is a condition, not a default."""

    def test_corporate_residential_null_flag_keeps_art_125_split(self, crr_run) -> None:
        # Arrange
        df, _ = crr_run
        # Act
        leg = _priced_leg(df, CORP_RRE_NULL)
        # Assert
        assert leg["risk_weight"] == pytest.approx(RW_CRR_125)
        assert _rwa(df, CORP_RRE_NULL) == pytest.approx(EAD * RW_CRR_125)

    def test_corporate_residential_flag_true_stays_at_the_corporate_weight(self, crr_run) -> None:
        # Arrange — blocks a property_type limb on is_residential_re_class,
        # which would hand CRR the Art. 125 35% (verify note, attack 8).
        df, _ = crr_run
        # Act
        leg = _priced_leg(df, CORP_RRE_TRUE)
        # Assert
        assert leg["exposure_class"] == "corporate"
        assert leg["risk_weight"] == pytest.approx(RW_CRR_CORPORATE)

    def test_no_material_dependence_warnings(self, crr_run) -> None:
        # Arrange
        _, errors = crr_run
        # Act / Assert
        assert not {"RE007", "RE008"} & _codes(errors)


# ---------------------------------------------------------------------------
# Loan-row property data (the P1.181 shape), both regimes
# ---------------------------------------------------------------------------

_LOAN_ROW_EXPECTED_RW = {
    # (regime, case ref) -> risk weight
    ("b31", SME_CRE_LOAN_NULL.ref): RW_124I_LTV_50,  # null -> dependent -> 124I
    ("b31", SME_CRE_LOAN_TRUE.ref): RW_124I_LTV_50,
    ("crr", SME_CRE_LOAN_NULL.ref): RW_CRR_126,  # CRR: null -> Art. 126 50%
    ("crr", SME_CRE_LOAN_TRUE.ref): RW_CRR_CORPORATE,  # dependent -> Art. 124(1)
}
# CRR with an unrelated collateral frame — unchanged by P1.262 (owner sign-off):
# the frame still nulls the loan row's property_type, so both legs are a plain
# corporate SME at 100% x the Art. 501 factor 0.7619 (a recorded residual).
_CRR_UNRELATED_FRAME_RWA = 304_760.0


class TestLoanRowPropertyData:
    """Property data on the loan row: the loan schema default and the collateral overwrite."""

    @pytest.mark.parametrize("regime", ["b31", "crr"])
    @pytest.mark.parametrize("case", LOAN_ROW_CASES, ids=lambda c: c.ref)
    def test_without_a_collateral_frame(self, loan_row_runs, regime, case) -> None:
        # Arrange
        bare, _ = loan_row_runs[regime]
        # Act
        leg = _priced_leg(bare, case)
        # Assert
        assert leg["risk_weight"] == pytest.approx(_LOAN_ROW_EXPECTED_RW[(regime, case.ref)])

    @pytest.mark.parametrize("case", LOAN_ROW_CASES, ids=lambda c: c.ref)
    def test_b31_an_unrelated_collateral_frame_changes_nothing(self, loan_row_runs, case) -> None:
        # Arrange — a collateral frame for some other loan used to overwrite this
        # loan's property_type (to null) and has_income_cover (to False).
        _, with_frame = loan_row_runs["b31"]
        # Act
        leg = _priced_leg(with_frame, case)
        # Assert
        assert leg["property_type"] == "commercial"
        assert leg["risk_weight"] == pytest.approx(_LOAN_ROW_EXPECTED_RW[("b31", case.ref)])
        assert _rwa(with_frame, case) == pytest.approx(EAD * RW_124I_LTV_50)

    @pytest.mark.parametrize("case", LOAN_ROW_CASES, ids=lambda c: c.ref)
    def test_crr_an_unrelated_collateral_frame_still_overwrites_the_loan_row(
        self, loan_row_runs, case
    ) -> None:
        # Arrange — CRR unchanged by P1.262 (signed off): pins the pre-P1.262
        # figure, residual included; flips when the CRR residual is fixed.
        _, with_frame = loan_row_runs["crr"]
        # Act
        leg = _priced_leg(with_frame, case)
        # Assert
        assert leg["property_type"] is None
        assert _rwa(with_frame, case) == pytest.approx(_CRR_UNRELATED_FRAME_RWA)


# ---------------------------------------------------------------------------
# Loan-row property data with an unrelated collateral frame — the RWA-REDUCING
# slice (review round 4)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (loan-row reducing slice).
_LOAN_ROW_FRAME_EXPECTED_RWA = {
    "b31": {
        # Art. 124I(1) 100% (null -> dependent); pre-fix the frame nulled the loan
        # row's property_type, so the row was a plain CQS 5 corporate at 150%.
        Q5_CRE_LOAN_NULL.ref: 400_000.0,  # pre-fix 600,000 (REDUCING)
        # Art. 124H(3): max(60%, min(150%, 124I 100%)) = 100%.
        Q5_CRE_LOAN_FALSE.ref: 400_000.0,  # pre-fix 600,000 (REDUCING)
        # Art. 124I(1) 100%; pre-fix a plain CQS 1 corporate at 20%.
        Q1_CRE_LOAN_NULL.ref: 400_000.0,  # pre-fix 80,000 (increasing)
    },
    # CRR unchanged by P1.262 (owner sign-off): the frame still nulls the loan
    # row's property_type, so each is a plain corporate at its CQS weight — the
    # recorded CRR loan-row residual.
    "crr": {
        Q5_CRE_LOAN_NULL.ref: 600_000.0,
        Q5_CRE_LOAN_FALSE.ref: 600_000.0,
        Q1_CRE_LOAN_NULL.ref: 80_000.0,
    },
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def loan_row_frame_run(request: pytest.FixtureRequest) -> tuple[str, pl.DataFrame]:
    """The reducing-slice loan-row cases with an unrelated collateral frame, per regime."""
    df, _ = _run(request.param, LOAN_ROW_REDUCING_CASES, with_unrelated_collateral=True)
    return request.param, df


class TestLoanRowPropertyDataSurvivesAnUnrelatedFrame:
    """Basel 3.1 keeps the loan row's property data — RWA-REDUCING above 100%.

    Art. 124(1) applies Articles 124F-124I to every regulatory real estate
    exposure, so a CQS 5 corporate (150%) whose commercial property is described
    on the loan row takes a real-estate weight of at most 100%. Before P1.262 a
    collateral frame describing some OTHER loan erased the loan row's
    ``property_type`` and the row fell back to its corporate 150%. Each regime
    fails on its own: the Basel 3.1 rows pre-fix (600,000 / 600,000 / 80,000),
    the CRR rows on a tree that applies the loan-row fallback to CRR.
    """

    @pytest.mark.parametrize("case", LOAN_ROW_REDUCING_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, loan_row_frame_run, case) -> None:
        # Arrange
        regime, df = loan_row_frame_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_LOAN_ROW_FRAME_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize("case", LOAN_ROW_REDUCING_CASES, ids=lambda c: c.ref)
    def test_the_loan_row_property_type_survives_only_under_basel_3_1(
        self, loan_row_frame_run, case
    ) -> None:
        # Arrange
        regime, df = loan_row_frame_run
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert leg["property_type"] == ("commercial" if regime == "b31" else None)


# ---------------------------------------------------------------------------
# Guard terms of the Art. 124G whole-loan route (review round 4)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (guard terms).
_GUARD_TERM_EXPECTED = {
    # (regime, case ref) -> (exposure class of the priced leg, RWA)
    # Mixed security, dependent: NOT routed whole (``~has_cre``); keeps its
    # pre-P1.262 corporate 100% in both regimes (a recorded residual).
    ("b31", MIX_RRE_CRE_TRUE.ref): ("corporate", 400_000.0),
    ("crr", MIX_RRE_CRE_TRUE.ref): ("corporate", 400_000.0),
    # Non-qualifying residential, flag unreported: Basel 3.1 dependent ->
    # Art. 124J(1) 150% on the whole loan (pre-fix 124J(2) counterparty 100%,
    # 400,000 — increasing); CRR unchanged, the 100% non-qualifying split leg.
    ("b31", CORP_RRE_NQ_NULL.ref): ("residential_mortgage", 600_000.0),
    ("crr", CORP_RRE_NQ_NULL.ref): ("residential_mortgage", 400_000.0),
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def guard_term_run(request: pytest.FixtureRequest) -> tuple[str, pl.DataFrame]:
    """The guard-term cases, once per regime."""
    df, _ = _run(request.param, GUARD_TERM_CASES)
    return request.param, df


class TestWholeLoanRouteGuardTerms:
    """Pins the ``~has_cre`` term and the Art. 124J(1) reach of the 124G route.

    The nearest sibling, ``rre_eligible = is_candidate & has_rre``, carries no
    ``~has_cre``; a copy of it onto the whole-loan route left every earlier leg
    green but sent a dependent MIXED exposure whole to ``residential_mortgage``
    at Table 6B 30% (RWA 120,000 — its commercial part weighted as residential).
    """

    @pytest.mark.parametrize("case", GUARD_TERM_CASES, ids=lambda c: c.ref)
    def test_class_and_absolute_rwa(self, guard_term_run, case) -> None:
        # Arrange
        regime, df = guard_term_run
        expected_class, expected_rwa = _GUARD_TERM_EXPECTED[(regime, case.ref)]
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert leg["exposure_class"] == expected_class
        assert _rwa(df, case) == pytest.approx(expected_rwa)

    def test_the_mixed_leg_is_dependent_and_carries_both_property_types(
        self, guard_term_run
    ) -> None:
        # Arrange — adequacy (LESSONS C11): without both components and a True
        # flag, the leg proves nothing about the ``~has_cre`` term.
        regime, df = guard_term_run
        # Act
        leg = _priced_leg(df, MIX_RRE_CRE_TRUE)
        # Assert
        assert leg["has_income_cover"] is True
        assert leg["residential_collateral_value_uncapped"] > 0.0
        assert leg["commercial_collateral_value_uncapped"] > 0.0
        assert leg["re_split_mode"] is None, f"{regime}: a mixed dependent leg was routed"


# ---------------------------------------------------------------------------
# Art. 124G(2) junior-charge multiplier on the whole-loan route, and the
# RWA-REDUCING slice behind large prior charges (review round 5)
# ---------------------------------------------------------------------------

# PS1/26 Art. 124G(1) Table 6B 70% < LTV <= 80% band, and the Art. 124G(2)
# multiplier for charges not held by the institution ranking ahead (LTV > 50%).
_RW_124G_LTV_80 = 0.50
_RW_124G_JUNIOR_MULTIPLIER = 1.25

# Hand calculations in the fixture docstring (Art. 124G(2) junior-charge legs).
_PRIOR_CHARGE_EXPECTED_RWA = {
    "b31": {
        # 124G 50% x 1.25 = 62.5% on the whole loan, for every leg. Pre-fix the
        # Art. 124F blend with the Art. 124F(2)(a) cut to the 20% part:
        CORP_RRE_PRIOR40_NULL.ref: 250_000.0,  # pre-fix 280,000 (REDUCING)
        CORP_RRE_PRIOR50_NULL.ref: 250_000.0,  # pre-fix 346,666.67 (REDUCING)
        SME_RRE_PRIOR40_NULL.ref: 250_000.0,  # pre-fix 242,500 (increasing)
        SME_RRE_PRIOR50_NULL.ref: 250_000.0,  # pre-fix 296,666.67 (REDUCING)
    },
    # CRR unchanged by P1.262: Art. 125 35% on the whole loan (inside 80% of the
    # value less the prior charges); the SMEs x the Art. 501 factor 0.7619.
    "crr": {
        CORP_RRE_PRIOR40_NULL.ref: 140_000.0,
        CORP_RRE_PRIOR50_NULL.ref: 140_000.0,
        SME_RRE_PRIOR40_NULL.ref: 106_666.0,
        SME_RRE_PRIOR50_NULL.ref: 106_666.0,
    },
}


# The priced leg per regime: (re_split_mode, risk weight).
_PRIOR_CHARGE_EXPECTED_LEG = {
    "b31": ("whole", _RW_124G_LTV_80 * _RW_124G_JUNIOR_MULTIPLIER),  # Art. 124G(1)-(2)
    "crr": ("split", RW_CRR_125),  # Art. 125 secured leg
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def prior_charge_run(request: pytest.FixtureRequest) -> tuple[str, pl.DataFrame]:
    """The junior-charge legs, once per regime."""
    df, _ = _run(request.param, PRIOR_CHARGE_CASES)
    return request.param, df


class TestWholeLoanRouteJuniorChargeMultiplier:
    """Art. 124G(2) on the whole-loan route — RWA-REDUCING for unrated obligors.

    Every earlier leg pledges a property with no prior charge, so none exercised
    Art. 124G(2). Behind charges not held by the institution, Art. 124F(2) cuts
    the 20% part of the not-dependent split while Art. 124G(2) multiplies the
    Table 6B weight by only 1.25, so the default LOWERS RWA for an unrated
    corporate (100%) behind large prior charges, not only for a CQS 5 / 6 obligor
    at a high LTV: 280,000 -> 250,000 and 346,666.67 -> 250,000. An SME (85%) goes
    up behind 40% (242,500 -> 250,000) and down behind 50% (296,666.67 ->
    250,000) — the direction follows the counterparty weight. Each regime fails on
    its own: the Basel 3.1 rows pre-fix (the 124F figures), the CRR rows on a tree
    that sends CRR's unreported flags to the dependent route.
    """

    @pytest.mark.parametrize("case", PRIOR_CHARGE_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, prior_charge_run, case) -> None:
        # Arrange
        regime, df = prior_charge_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_PRIOR_CHARGE_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize("case", PRIOR_CHARGE_CASES, ids=lambda c: c.ref)
    def test_the_priced_leg_carries_the_prior_charge_on_its_route(
        self, prior_charge_run, case
    ) -> None:
        # Arrange — adequacy (LESSONS C11): the Basel 3.1 leg must reach Art. 124G
        # whole with the prior charge on the row and an LTV above 50%, or it proves
        # nothing about Art. 124G(2) on that route. CRR keeps the Art. 125 split.
        regime, df = prior_charge_run
        expected_mode, expected_rw = _PRIOR_CHARGE_EXPECTED_LEG[regime]
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert leg["exposure_class"] == "residential_mortgage"
        assert leg["re_split_mode"] == expected_mode
        assert leg["prior_charge_ltv"] == pytest.approx(case.prior_charge_ltv)
        assert leg["risk_weight"] == pytest.approx(expected_rw)


# ---------------------------------------------------------------------------
# Mixed residential + commercial security with the flag unreported — a recorded
# residual (review round 5)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (mixed security, flag unreported).
_MIXED_NULL_EXPECTED_RWA = {
    # Not dependent: Art. 124(4) value-ratio split, 200,000 at Art. 124F 20% +
    # 200,000 at Art. 124H(3). Both parts dependent would give about 260,000.
    MIX_RRE_CRE_NULL.ref: 240_000.0,  # 124H(3) max(60%, min(100%, 100%)) = 100%
    Q1_MIX_RRE_CRE_NULL.ref: 160_000.0,  # 124H(3) max(60%, min(20%, 100%)) = 60%
}


@pytest.fixture(scope="module")
def b31_mixed_null_run() -> tuple[pl.DataFrame, list[CalculationError]]:
    """Basel 3.1 SA run over the mixed-security, flag-unreported legs."""
    return _run("b31", MIXED_NULL_CASES)


class TestB31MixedSecurityUnreportedFlagResidual:
    """Pins the RE008 residual for mixed security with the flag unreported.

    For an obligor that is neither a natural person nor social housing BOTH parts
    are dependent by default (Art. 124E(1) and 124E(6)), so the null is decidable
    part by part. It stays not dependent because the engine has no per-part
    dependent route: the Art. 124G whole-loan route takes pure residential
    security only, and an explicit True on mixed security already falls back to
    the counterparty weight (``MIX_RRE_CRE_TRUE``). Art. 124(4) with both parts
    dependent gives about 260,000, so these UNDERSTATE (-20,000 / -100,000).
    Unchanged from before P1.262; the pins flip when a per-part route exists.
    OWNER: P1.533 (the per-part dependent route). These loans sit inside 55% of each
    property's value, so they have no ``_res`` leg. Above it P1.496's Art. 124L weight
    on that leg moves the loan, down for a CQS 5 SME (723,000 -> 495,500 against
    720,000) and up for a CQS 1 SME, and a corporate weighted 150% stays OVER the
    rule (811,000 against 720,000), so the per-part route is not capital-raising on
    every obligor (pinned in
    ``tests/integration/test_re_split_residual_art_124l_pipeline.py``,
    ``TestMixedSecurityUnreportedFlagResidualLeg``).
    """

    @pytest.mark.parametrize("case", MIXED_NULL_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, b31_mixed_null_run, case) -> None:
        # Arrange
        df, _ = b31_mixed_null_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_MIXED_NULL_EXPECTED_RWA[case.ref])

    @pytest.mark.parametrize("case", MIXED_NULL_CASES, ids=lambda c: c.ref)
    def test_resolved_not_dependent_and_split_by_value(self, b31_mixed_null_run, case) -> None:
        # Arrange
        df, _ = b31_mixed_null_run
        # Act
        priced = _legs(df, case).filter(pl.col("ead_final") > 0.0)
        # Assert — two priced parts of 200,000 each, both resolved not dependent.
        assert sorted(priced["exposure_class"]) == ["commercial_mortgage", "residential_mortgage"]
        assert priced["ead_final"].to_list() == pytest.approx([EAD / 2, EAD / 2])
        assert set(priced["has_income_cover"]) == {False}

    def test_raises_re008(self, b31_mixed_null_run) -> None:
        # Arrange
        _, errors = b31_mixed_null_run
        # Act
        re008 = [e for e in errors if e.code == "RE008"]
        # Assert — one roll-up naming both mixed rows.
        assert len(re008) == 1
        assert "2 with mixed residential and commercial security" in re008[0].message


# ---------------------------------------------------------------------------
# Level precedence on MIXED security — the most specific level that links a
# property speaks (review round 6)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (mixed security, level precedence).
_MIXED_LEVEL_EXPECTED_RWA = {
    # Basel 3.1: the loan-level null stands (not dependent, RE008), so the Art.
    # 124(4) value-ratio split applies exactly as before P1.262. Letting the
    # less specific True through sends each row whole to its counterparty
    # weight instead (CQS 1 20%: 80,000; unrated 100%: 400,000), further from
    # the dependent per-part split (about 260,000) for the CQS 1 legs.
    "b31": {
        # 200,000 x 124F 20% + 200,000 x 124H(3) max(60%, min(20%, 100%)) = 60%.
        Q1_MIX_LOAN_TRUE.ref: 160_000.0,
        # Residential 2,000,000 : commercial 1,000,000 -> 266,666.67 x 20% +
        # 133,333.33 x 60% = 53,333.33 + 80,000.
        Q1_MIX_CP_TRUE.ref: 133_333.33,
        # 200,000 x 20% + 200,000 x max(60%, min(100%, 100%)) = 100%.
        MIX_LOAN_TRUE.ref: 240_000.0,
    },
    # CRR unchanged by P1.262: the whole loan inside 80% of the residential value
    # at Art. 125 35%.
    "crr": {
        Q1_MIX_LOAN_TRUE.ref: 140_000.0,
        Q1_MIX_CP_TRUE.ref: 140_000.0,
        MIX_LOAN_TRUE.ref: 140_000.0,
    },
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def mixed_level_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """The mixed-security level-precedence cases, once per regime."""
    df, errors = _run(request.param, MIXED_LEVEL_CASES)
    return request.param, df, errors


class TestMixedSecurityIncomeFlagComesFromTheMostSpecificLevel:
    """A True reported elsewhere does not reach mixed security (Basel 3.1 carve-out).

    Under Basel 3.1 a flag the most specific property row does not report defers
    to one reported at a less specific level or on the loan row — for PURE
    security (``TestLevelPrecedenceOfTheIncomeFlag``). On MIXED residential +
    commercial security a True has no dependent route: the Art. 124G whole-loan
    route takes pure residential security only, so the row falls back to its
    counterparty weight (``MIX_RRE_CRE_TRUE``). Letting the True through LOWERED
    RWA for obligors weighted below the not-dependent split (CQS 1: 160,000 ->
    80,000 and 133,333.33 -> 80,000, against about 260,000 under Art. 124(4) with
    both parts dependent) and raised it above (unrated 240,000 -> 400,000). So for
    mixed security the most specific level that links a property speaks, null
    included: the row keeps the pre-P1.262 not-dependent split and RE008 names
    it. Each regime fails on its own: Basel 3.1 on a tree whose precedence reaches
    mixed security (no ``settle_income_flag_by_security``; measured 80,000 /
    80,000 / 400,000), CRR on one that also turns the precedence on for CRR
    (measured the same 80,000 / 80,000 / 400,000 against 140,000 each).
    """

    @pytest.mark.parametrize("case", MIXED_LEVEL_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, mixed_level_run, case) -> None:
        # Arrange
        regime, df, _ = mixed_level_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_MIXED_LEVEL_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize("case", MIXED_LEVEL_CASES, ids=lambda c: c.ref)
    def test_b31_resolved_not_dependent_and_split_by_value(self, mixed_level_run, case) -> None:
        # Arrange
        regime, df, _ = mixed_level_run
        if regime != "b31":
            pytest.skip("Basel 3.1 carve-out; CRR splits the whole loan at Art. 125")
        # Act — a summation-dust residual (5.8e-11 on Q1_MIX_CP_TRUE, the same
        # before P1.262) is not a priced leg.
        priced = _legs(df, case).filter(pl.col("ead_final") > 0.01)
        # Assert — the Art. 124(4) residential and commercial parts, not dependent.
        assert sorted(priced["exposure_class"]) == ["commercial_mortgage", "residential_mortgage"]
        assert set(priced["has_income_cover"]) == {False}
        assert priced["ead_final"].sum() == pytest.approx(EAD)

    def test_b31_raises_re008_for_every_mixed_row(self, mixed_level_run) -> None:
        # Arrange
        regime, _, errors = mixed_level_run
        if regime != "b31":
            pytest.skip("CRR raises no material-dependence warnings")
        # Act
        re008 = [e for e in errors if e.code == "RE008"]
        # Assert — the loan-level null is the row's flag: unassessed mixed security.
        assert len(re008) == 1
        assert "3 with mixed residential and commercial security" in re008[0].message


# ---------------------------------------------------------------------------
# The ADC and default terms of the Art. 124G whole-loan route (review round 6)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def b31_outranking_run() -> pl.DataFrame:
    """Basel 3.1 SA run over the dependent ADC and defaulted residential legs."""
    return _run("b31", OUTRANKING_CLASS_CASES)[0]


class TestWholeLoanRouteLeavesAdcAndDefaultedRowsAlone:
    """Pins ``~is_adc`` and ``~is_defaulted`` on the Art. 124G whole-loan route.

    A dependent pure-residential exposure that is ADC (Art. 124K outranks the
    Art. 124G table) or in default (Art. 127) is not reclassified to
    ``residential_mortgage``. Dropping either term leaves the RWA at 600,000 (the
    ADC 150% and the defaulted 150% still apply) but moves the row's exposure
    class — and its COREP / OF 07.00 placement — into Art. 112(1)(i), so the
    class is what these legs pin.
    """

    @pytest.mark.parametrize("case", OUTRANKING_CLASS_CASES, ids=lambda c: c.ref)
    def test_stays_in_its_counterparty_class_unrouted(self, b31_outranking_run, case) -> None:
        # Arrange
        df = b31_outranking_run
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert leg["exposure_class"] == "corporate"
        assert leg["re_split_mode"] is None
        assert _rwa(df, case) == pytest.approx(EAD * 1.50)

    @pytest.mark.parametrize("case", OUTRANKING_CLASS_CASES, ids=lambda c: c.ref)
    def test_each_leg_is_dependent_pure_residential(self, b31_outranking_run, case) -> None:
        # Arrange — adequacy (LESSONS C11): without a dependent flag and pure
        # residential security the leg proves nothing about either term.
        df = b31_outranking_run
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert leg["has_income_cover"] is True
        assert leg["residential_collateral_value_uncapped"] > 0.0
        assert leg["commercial_collateral_value_uncapped"] == 0.0
        assert leg["is_defaulted"] is case.default_status


# ---------------------------------------------------------------------------
# Property pledged to a contingent (review round 7): its flag reaches the exposure
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (property pledged to a contingent).
#: Basel 3.1: OWNER: P1.527 — no property attribute is read through a contingent pledge,
#: ``is_qualifying_re`` included, and the Basel 3.1 preference needs an affirmative
#: Art. 124A assessment (master, 2026-12-01), so each leg is non-qualifying and takes
#: Art. 124J on the whole exposure. The income flag the leg resolves still decides the
#: limb: not dependent -> Art. 124J(2), the Art. 124L counterparty weight; dependent ->
#: Art. 124J(1) 150%. Before master's qualification rule the False legs took Art. 124F
#: (80,000 / 282,222.22) and the True leg Art. 124G (120,000).
_CONTINGENT_EXPECTED_RWA = {
    "b31": {
        CT_RRE_FALSE.ref: 400_000.0,  # 124J(2): unrated corporate 100%
        CT5_RRE_FALSE.ref: 600_000.0,  # 124J(2): CQS 5 corporate 150%
        CT_RRE_TRUE.ref: 600_000.0,  # 124J(1) 150%
    },
    "crr": {
        # Art. 125 35% inside 80% of value. The flag does not reach a CRR
        # contingent (unchanged by P1.262): CT_RRE_TRUE's loan twin is 400,000.
        CT_RRE_FALSE.ref: 140_000.0,
        CT5_RRE_FALSE.ref: 191_111.111111,  # 0.8/0.9 x 35% + (1/9) x 150%
        CT_RRE_TRUE.ref: 140_000.0,
    },
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def contingent_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """The contingent-pledged cases whose flag is SUPPLIED, once per regime."""
    df, errors = _run(request.param, CONTINGENT_SUPPLIED_CASES)
    return request.param, df, errors


class TestIncomeFlagOnPropertyPledgedToAContingent:
    """A ``beneficiary_type = "contingent"`` property row's flag is not dropped.

    ``contingent`` is a direct beneficiary type (``DIRECT_BENEFICIARY_TYPES``):
    the property-coverage step places such a property at the exposure, so the
    row is real-estate secured. Round 6's attribute lookup read the direct level
    for ``exposure`` / ``loan`` only, so under Basel 3.1 an explicit flag on that
    row was lost, resolved as unassessed (dependent) and named by an RE007 that
    said the flag was "not supplied" — 42,222 too LOW for the CQS 5 False leg.
    Basel 3.1 now reads it (Feature
    ``re_unassessed_income_flag_defers_to_other_sources``); CRR is unchanged and
    its legs pin that. Each regime fails on its own: the Basel 3.1 legs on the
    round-6 tree (120,000 / 240,000 for the False legs, RE007 raised), the CRR
    legs on a tree that reads the contingent flag under CRR too (CT_RRE_TRUE
    400,000).
    """

    @pytest.mark.parametrize("case", CONTINGENT_SUPPLIED_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, contingent_run, case) -> None:
        # Arrange
        regime, df, _ = contingent_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_CONTINGENT_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize("case", CONTINGENT_SUPPLIED_CASES, ids=lambda c: c.ref)
    def test_the_resolved_flag_is_the_supplied_one_under_basel_3_1(
        self, contingent_run, case
    ) -> None:
        # Arrange
        regime, df, _ = contingent_run
        # Act
        flags = set(_legs(df, case).filter(pl.col("ead_final") > 0.0)["has_income_cover"])
        # Assert — Basel 3.1 takes the row's own flag; CRR drops it (not dependent).
        assert flags == {case.income_flag if regime == "b31" else False}

    @pytest.mark.parametrize("case", CONTINGENT_SUPPLIED_CASES, ids=lambda c: c.ref)
    def test_each_leg_is_a_contingent_secured_by_its_contingent_pledge(
        self, contingent_run, case
    ) -> None:
        # Arrange — adequacy (LESSONS C11): each leg must be an off-balance-sheet
        # contingent, fully drawn into EAD, whose property the coverage step placed
        # at the exposure, or the legs say nothing about the ``contingent`` type.
        _, df, _ = contingent_run
        # Act
        legs = _legs(df, case)
        # Assert
        assert set(legs["exposure_type"]) == {"contingent"}
        assert float(legs["ead_final"].sum()) == pytest.approx(EAD)
        assert float(legs["residential_collateral_value_uncapped"].max()) > 0.0

    def test_no_re007_for_a_supplied_flag(self, contingent_run) -> None:
        # Arrange
        _, _, errors = contingent_run
        # Act
        codes = _codes(errors)
        # Assert — every row supplied its flag; none is "unassessed".
        assert "RE007" not in codes

    def test_b31_the_explicit_false_legs_raise_re008_as_their_loan_twins_do(
        self, contingent_run
    ) -> None:
        # Arrange
        regime, _, errors = contingent_run
        if regime != "b31":
            pytest.skip("RE008 is Basel 3.1 only (Feature off under CRR)")
        # Act
        re008 = [e for e in errors if e.code == "RE008"]
        # Assert — read as an explicit "not dependent" a corporate cannot evidence.
        assert len(re008) == 1
        assert "2 flagged not dependent on residential property" in re008[0].message


# Hand calculations in the fixture docstring (two property rows at the same level).
_SAME_LEVEL_EXPECTED_RWA = {
    "b31": {
        L2_NULL_FALSE.ref: 80_000.0,  # 124F 20% (round 6: 124G 120,000)
        L2_NULL_FALSE_Q5.ref: 282_222.222222,  # 124F blend (round 6: 124G 240,000)
        L2_NULL_TRUE.ref: 120_000.0,  # 124G 30%
        L2_MIX_NULL_TRUE.ref: 240_000.0,  # mixed: keep-first null, Art. 124(4) split
    },
    "crr": {
        L2_NULL_FALSE.ref: 140_000.0,
        L2_NULL_FALSE_Q5.ref: 191_111.111111,
        L2_NULL_TRUE.ref: 140_000.0,
        L2_MIX_NULL_TRUE.ref: 140_000.0,
    },
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def same_level_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """Two property rows at the loan level, the keep-first one unreported, per regime."""
    df, errors = _run(request.param, SAME_LEVEL_CASES)
    return request.param, df, errors


class TestIncomeFlagOnASecondPropertyRowAtTheSameLevel:
    """Basel 3.1: an unreported keep-first row does not mask a reported one beside it.

    The level lookup keeps ONE row per level (a row carrying ``property_ltv``
    first). Round 6 took that row's flag, so a flag reported by a second row at
    the same level was lost — an explicit False resolved as unassessed and
    dependent (the CQS 5 leg 42,222 too LOW), the same defect as the contingent
    pledge. Basel 3.1 now takes the level's first REPORTED flag for pure
    residential security (these legs); MIXED security keeps the keep-first row's
    flag (the round-6 carve-out), pinned by L2_MIX_NULL_TRUE; pure COMMERCIAL
    security reads each property (round 8, ``TestCommercialSecurityReadsEachProperty``
    — there a False beside an unreported row does NOT settle it). CRR is unchanged (one row per level,
    its null read as False). Each regime fails on its own: the Basel 3.1 False
    legs on the round-6 tree, the mixed leg on a tree that lets the first
    reported flag reach mixed security, the CRR legs on a tree that applies the
    Basel 3.1 reading to CRR.
    """

    @pytest.mark.parametrize("case", SAME_LEVEL_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, same_level_run, case) -> None:
        # Arrange
        regime, df, _ = same_level_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_SAME_LEVEL_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize(
        "case", [L2_NULL_FALSE, L2_NULL_FALSE_Q5, L2_NULL_TRUE], ids=lambda c: c.ref
    )
    def test_the_resolved_flag_is_the_second_rows_under_basel_3_1(
        self, same_level_run, case
    ) -> None:
        # Arrange
        regime, df, _ = same_level_run
        # Act
        flags = set(_legs(df, case).filter(pl.col("ead_final") > 0.0)["has_income_cover"])
        # Assert
        assert flags == {case.second_row_flag if regime == "b31" else False}

    def test_each_leg_has_two_property_rows_with_the_keep_first_one_unreported(self) -> None:
        # Arrange — adequacy (LESSONS C11): without a keep-first row that reports
        # nothing beside a second row that reports, the legs prove nothing.
        bundle = build_bundle(SAME_LEVEL_CASES)
        assert bundle.collateral is not None
        # Act
        rows = bundle.collateral.collect()
        # Assert
        for case in SAME_LEVEL_CASES:
            own = rows.filter(pl.col("beneficiary_reference") == case.loan_ref)
            assert own.height == 2
            keep_first = own.filter(pl.col("property_ltv").is_not_null())
            second = own.filter(pl.col("property_ltv").is_null())
            assert keep_first["is_income_producing"].to_list() == [None]
            assert second["is_income_producing"].to_list() == [case.second_row_flag]

    def test_no_re007_for_a_flag_reported_beside_an_unreported_row(self, same_level_run) -> None:
        # Arrange
        regime, _, errors = same_level_run
        # Act
        codes = _codes(errors)
        # Assert — every exposure reported a flag on one of its rows; under Basel
        # 3.1 the False legs and the mixed leg raise RE008 instead.
        assert "RE007" not in codes
        assert ("RE008" in codes) is (regime == "b31")


@pytest.fixture(scope="module", params=["b31", "crr"])
def contingent_null_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """The contingent-pledged control whose flag is NOT supplied, once per regime."""
    df, errors = _run(request.param, (CT_RRE_NULL,))
    return request.param, df, errors


class TestUnreportedFlagOnPropertyPledgedToAContingent:
    """The control: a genuinely unreported flag on a contingent pledge still defaults.

    Basel 3.1: dependent by Art. 124E(1) (no exception for a corporate), and RE007 —
    whose wording says the engine read no flag, never that the flag was "not
    supplied". The contingent's ``is_qualifying_re`` is not read (OWNER: P1.527), so
    the leg is non-qualifying and takes Art. 124J(1) 150%, RWA 600,000 (Art. 124G 30%,
    120,000, before master's affirmative-assessment rule). CRR: not dependent, Art.
    125 35%, RWA 140,000, no warning.
    """

    def test_absolute_rwa(self, contingent_null_run) -> None:
        # Arrange
        regime, df, _ = contingent_null_run
        # Act
        rwa = _rwa(df, CT_RRE_NULL)
        # Assert
        assert rwa == pytest.approx({"b31": 600_000.0, "crr": 140_000.0}[regime])

    def test_re007_only_under_basel_3_1_and_it_does_not_claim_not_supplied(
        self, contingent_null_run
    ) -> None:
        # Arrange
        regime, _, errors = contingent_null_run
        # Act
        re007 = [e for e in errors if e.code == "RE007"]
        # Assert
        assert len(re007) == (1 if regime == "b31" else 0)
        for error in re007:
            assert error.message.startswith("1 real estate exposure(s)")
            assert "not supplied" not in error.message


# ---------------------------------------------------------------------------
# Level precedence — Basel 3.1: an unreported flag no longer masks a reported one;
# CRR: unchanged by P1.262 (the owner's sign-off)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (level precedence).
_LEVEL_EXPECTED_RWA = {
    "b31": {
        SH_LVL_CP_TRUE.ref: 120_000.0,  # 124G 30% (pre-fix 124F 80,000)
        NP_LVL_LOAN_TRUE.ref: 200_000.0,  # 124G 50% (pre-fix 124F 138,666.67)
        Q1_RES_CPTRUE.ref: 120_000.0,  # 124G 30% (pre-fix 124F 80,000)
        Q1_RES_LOANTRUE.ref: 120_000.0,
        LVL_CP_TRUE.ref: 400_000.0,  # 124I 100% (pre-fix 124H(1) 240,000)
        LVL_LOAN_TRUE.ref: 400_000.0,
    },
    "crr": {
        # Art. 125 35%. Honouring the True would give the Q1 legs 80,000 (the CQS 1
        # corporate 20%, NOT Art. 124(1) 100%) — the CRR residual this pins against.
        SH_LVL_CP_TRUE.ref: 140_000.0,
        NP_LVL_LOAN_TRUE.ref: 140_000.0,
        Q1_RES_CPTRUE.ref: 140_000.0,
        Q1_RES_LOANTRUE.ref: 140_000.0,
        # Art. 126 50% x the Art. 501 SME factor 0.7619.
        LVL_CP_TRUE.ref: 152_380.0,
        LVL_LOAN_TRUE.ref: 152_380.0,
    },
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def level_run(request: pytest.FixtureRequest) -> tuple[str, pl.DataFrame]:
    """The level-precedence cases, once per regime."""
    df, _ = _run(request.param, LEVEL_PRECEDENCE_CASES)
    return request.param, df


class TestLevelPrecedenceOfTheIncomeFlag:
    """Basel 3.1: a null at the most specific level falls through to a reported flag.

    The LVL_* legs are commercial: since review round 8 they reach True by Art.
    124E(6) "each property" (any linked row's True) rather than by precedence —
    the same figure; a counterparty-level False behind the null would NOT settle
    them (``TestCommercialSecurityReadsEachProperty``).

    CRR keeps the pre-P1.262 precedence (Feature
    ``re_unassessed_income_flag_defers_to_other_sources`` off): its rows pin the
    signed-off "CRR unchanged" scope. Each regime fails on its own — the Basel 3.1
    rows on a tree without the precedence, the CRR rows on one that applies it to
    CRR (measured: Q1 legs 80,000, SME commercial legs 304,760).
    """

    @pytest.mark.parametrize("case", LEVEL_PRECEDENCE_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, level_run, case) -> None:
        # Arrange
        regime, df = level_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_LEVEL_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize("case", LEVEL_PRECEDENCE_CASES, ids=lambda c: c.ref)
    def test_the_resolved_flag(self, level_run, case) -> None:
        # Arrange
        regime, df = level_run
        # Act
        flags = set(_legs(df, case).filter(pl.col("ead_final") > 0.0)["has_income_cover"])
        # Assert — Basel 3.1 takes the reported True; CRR the masking False.
        assert flags == {regime == "b31"}


# ---------------------------------------------------------------------------
# Commercial security — Art. 124E(6) reads EACH property (review round 8)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (commercial security, each property).
_COMMERCIAL_EXPECTED_RWA = {
    "b31": {
        CRE2_SME_NULL_FALSE.ref: 400_000.0,  # 124I 100% (round 7: 124H(1) 240,000)
        CRE2_SME_FALSE_NULL.ref: 400_000.0,  # 124I 100% (round 7: 240,000)
        CRE2_SME_FALSE_TRUE.ref: 400_000.0,  # 124I 100% (round 7: 240,000)
        CRE2_SME_FALSE_FALSE.ref: 240_000.0,  # 124H(1) 60% — every property False
        CRE2_Q1_NULL_FALSE.ref: 400_000.0,  # 124I 100% (round 7: 124H(3) 240,000)
        CREL_SME_NULL_CPFALSE.ref: 400_000.0,  # 124I 100% (round 7: 240,000)
        CREL_SME_FALSE_CPTRUE.ref: 400_000.0,  # 124I 100% (round 7: 240,000)
        CREL_SME_FALSE_CPNULL.ref: 400_000.0,  # 124I 100% (round 7: 240,000)
        CREF_SME_FALSE_FACNULL.ref: 400_000.0,  # 124I 100% (round 7: 240,000)
        # The loan row's own False fills the unassessed property: 124H(1) 60%.
        CREX_SME_NULL_LOANFALSE.ref: 240_000.0,
    },
    "crr": {
        # Art. 126 50%, inside 50% of the value; the SMEs x the Art. 501 0.7619.
        CRE2_SME_NULL_FALSE.ref: 152_380.0,
        CRE2_SME_FALSE_NULL.ref: 152_380.0,
        CRE2_SME_FALSE_TRUE.ref: 152_380.0,
        CRE2_SME_FALSE_FALSE.ref: 152_380.0,
        CRE2_Q1_NULL_FALSE.ref: 200_000.0,
        CREL_SME_NULL_CPFALSE.ref: 152_380.0,
        CREL_SME_FALSE_CPTRUE.ref: 152_380.0,
        CREL_SME_FALSE_CPNULL.ref: 152_380.0,
        CREF_SME_FALSE_FACNULL.ref: 152_380.0,
        CREX_SME_NULL_LOANFALSE.ref: 152_380.0,
    },
}
# The Basel 3.1 legs resolved from an unreported property (RE007), not from a True.
_COMMERCIAL_UNASSESSED = (
    CRE2_SME_NULL_FALSE,
    CRE2_SME_FALSE_NULL,
    CRE2_Q1_NULL_FALSE,
    CREL_SME_NULL_CPFALSE,
    CREL_SME_FALSE_CPNULL,
    CREF_SME_FALSE_FACNULL,
)


@pytest.fixture(scope="module", params=["b31", "crr"])
def commercial_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """The commercial each-property cases, once per regime."""
    df, errors = _run(request.param, COMMERCIAL_EACH_PROPERTY_CASES)
    return request.param, df, errors


class TestCommercialSecurityReadsEachProperty:
    """Basel 3.1: commercial RE is not dependent only where EACH property is shown so.

    PS1/26 Art. 124E(6): a commercial real estate exposure "is materially
    dependent ... except where each property that the exposure is secured by is
    predominantly used by the borrower for its own business purpose". So a
    property row that reports True makes the exposure dependent, and one that
    reports nothing leaves it unassessed — the Art. 124E(6) default, dependent,
    RE007 — whatever the other rows report, at its own level or another. Review
    round 7 took the first REPORTED flag per level and the most specific reported
    level, so one row's False covered another's null or True (measured 240,000
    where 400,000 is due). CRR is unchanged: the keep-first row of the most
    specific level, its null read as False. Each regime fails on its own: the
    Basel 3.1 legs on the round-7 tree, the CRR legs on a tree that applies the
    Basel 3.1 reading to CRR.
    """

    @pytest.mark.parametrize("case", COMMERCIAL_EACH_PROPERTY_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, commercial_run, case) -> None:
        # Arrange
        regime, df, _ = commercial_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_COMMERCIAL_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize("case", COMMERCIAL_EACH_PROPERTY_CASES, ids=lambda c: c.ref)
    def test_the_resolved_flag(self, commercial_run, case) -> None:
        # Arrange
        regime, df, _ = commercial_run
        # Act
        flags = set(_legs(df, case).filter(pl.col("ead_final") > 0.0)["has_income_cover"])
        # Assert — Basel 3.1: dependent unless every property row reports False or
        # the exposure row's own False fills an unassessed one.
        not_dependent = (CRE2_SME_FALSE_FALSE, CREX_SME_NULL_LOANFALSE)
        expected = regime == "b31" and case not in not_dependent
        assert flags == {expected}

    def test_basel_3_1_names_each_unassessed_leg_in_re007(self, commercial_run) -> None:
        # Arrange
        regime, _, errors = commercial_run
        # Act
        re007 = [e for e in errors if e.code == "RE007"]
        # Assert — six legs carry an unreported property; none is residential, so
        # no RE008. CRR: no material-dependence warning (the Feature is off).
        if regime == "crr":
            assert not ({"RE007", "RE008"} & _codes(errors))
            return
        assert len(re007) == 1
        assert re007[0].message.startswith(f"{len(_COMMERCIAL_UNASSESSED)} real estate")
        assert "RE008" not in _codes(errors)

    def test_each_leg_is_pure_commercial_with_two_assessments(self) -> None:
        # Arrange — adequacy (LESSONS C11): every leg pledges two commercial
        # property rows (the second row's flag is the one round 7 lost), except the
        # loan-row leg: one unreported row beside the loan row's own False. The
        # facility leg's loan is its facility's one child, and the facility is
        # fully drawn (no headroom row takes a share of the facility's property).
        bundle = build_bundle(COMMERCIAL_EACH_PROPERTY_CASES)
        assert bundle.collateral is not None
        # Act
        rows = bundle.collateral.collect()
        mappings = bundle.facility_mappings.collect()
        # Assert
        for case in COMMERCIAL_EACH_PROPERTY_CASES:
            refs = [case.loan_ref, f"CP_P1262_{case.ref}", case.facility_ref]
            own = rows.filter(pl.col("beneficiary_reference").is_in(refs))
            assert set(own["property_type"]) == {"commercial"}, case.ref
            if case is CREX_SME_NULL_LOANFALSE:
                assert own["is_income_producing"].to_list() == [None]
                assert case.loan_row_flag is False
            else:
                assert own.height == 2, case.ref
        facility = rows.filter(
            pl.col("beneficiary_reference") == CREF_SME_FALSE_FACNULL.facility_ref
        )
        assert facility["beneficiary_type"].to_list() == ["facility"]
        assert facility["is_income_producing"].to_list() == [None]
        children = mappings.filter(
            pl.col("parent_facility_reference") == CREF_SME_FALSE_FACNULL.facility_ref
        )["child_reference"]
        assert children.to_list() == [CREF_SME_FALSE_FACNULL.loan_ref]


# ---------------------------------------------------------------------------
# Commercial security — a 150% SME at a high LTV (round 8, F3): the Art. 124E(6)
# default LOWERED RWA against the pre-P1.262 base and raises it since P1.496
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (a 150% SME at a high LTV).
_COMMERCIAL_HIGH_LTV_SME_EXPECTED_RWA = {
    CRE_SME5_NULL_150.ref: 440_000.0,  # 124I(2) 110% (pre-P1.262 124H(1) 468,000)
    CRE2_SME5_FALSE_TRUE_150.ref: 440_000.0,  # 124I(2) 110% (pre-P1.262 468,000)
    CRE_SME6_NULL_200.ref: 440_000.0,  # 124I(2) 110% (pre-P1.262 124H(1) 501,000)
}


@pytest.fixture(scope="module")
def b31_commercial_high_ltv_sme_run() -> tuple[pl.DataFrame, list[CalculationError]]:
    """Basel 3.1 SA run over the 150%-SME high-LTV commercial cases."""
    return _run("b31", COMMERCIAL_HIGH_LTV_SME_CASES)


class TestB31CommercialDefaultTakesArt124IForA150PercentSme:
    """Basel 3.1: a 150% SME's commercial loan at a high LTV takes Art. 124I(2) 110%.

    Art. 124H(1) gives a not-dependent exposure to an SME 60% up to 55% of the
    property value and the counterparty's weight "in accordance with Article 124L" on
    the rest; Art. 124H(3) caps every other obligor at the Art. 124I weight. The
    pre-P1.262 base gave that rest the SME's own 150% class weight (CQS 5 / 6), so
    above LTV 1.2375 its split was ABOVE the Art. 124I(2) 110% of a dependent
    exposure, and treating an unreported flag (or a True beside a False) as dependent
    LOWERED RWA against that base: 468,000 / 501,000 -> 440,000. Since P1.496 the rest
    takes Art. 124L(1)(c) 85%, so on the current engine the same loans attested not
    dependent are 303,333.33 / 312,500, and the default RAISES them to 440,000. Art.
    124E(6) is mandatory; the 440,000 is pinned absolutely here.
    """

    @pytest.mark.parametrize("case", COMMERCIAL_HIGH_LTV_SME_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, b31_commercial_high_ltv_sme_run, case) -> None:
        # Arrange
        df, _ = b31_commercial_high_ltv_sme_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_COMMERCIAL_HIGH_LTV_SME_EXPECTED_RWA[case.ref])

    @pytest.mark.parametrize("case", COMMERCIAL_HIGH_LTV_SME_CASES, ids=lambda c: c.ref)
    def test_each_leg_is_a_dependent_sme_weighted_110_percent(
        self, b31_commercial_high_ltv_sme_run, case
    ) -> None:
        # Arrange — adequacy (LESSONS C11): an SME, not split, at the 124I(2) 110%.
        df, _ = b31_commercial_high_ltv_sme_run
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert leg["is_sme"] is True
        assert leg["has_income_cover"] is True
        assert leg["risk_weight"] == pytest.approx(1.10)

    def test_the_unreported_legs_raise_re007(self, b31_commercial_high_ltv_sme_run) -> None:
        # Arrange
        _, errors = b31_commercial_high_ltv_sme_run
        # Act
        re007 = [e for e in errors if e.code == "RE007"]
        # Assert — two legs report nothing; the [False, True] leg reports True.
        assert len(re007) == 1
        assert re007[0].message.startswith("2 real estate")


# ---------------------------------------------------------------------------
# Basel 3.1 output floor — the Standardised-equivalent RWA of IRB rows (D1)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (IRB output floor).
_IRB_EXPECTED_SA_RWA = {
    IRB_CORP_RRE_NULL.loan_ref: 400_000.0,
    IRB_CORP_RRE_TRUE.loan_ref: 400_000.0,
    IRB_CORP1_CRE_NULL.loan_ref: 400_000.0,  # Art. 124I (pre-fix 124H(3): 240,000)
    IRB_CORP5_CRE_NULL.loan_ref: 400_000.0,
    IRB_CORP_RRE_NQ_NULL.loan_ref: 600_000.0,  # Art. 124J(1) (pre-fix 124J(2): 400,000)
}
_IRB_EXPECTED_S_TREA = 2_200_000.0  # pre-fix 1,840,000


@pytest.fixture(scope="module")
def b31_irb_result() -> AggregatedResultBundle:
    """Basel 3.1 IRB-permissioned run over the IRB cases."""
    config = CalculationConfig.basel_3_1(
        reporting_date=B31_REPORTING_DATE, permission_mode=PermissionMode.IRB
    )
    return PipelineOrchestrator().run_with_data(build_irb_bundle(IRB_CASES), config)


class TestB31OutputFloorStandardisedEquivalent:
    """LESSONS D1: the SA transforms price the S-TREA of IRB rows."""

    def test_every_case_is_an_irb_row(self, b31_irb_result) -> None:
        # Arrange
        df = b31_irb_result.results.collect()
        # Act
        approaches = dict(zip(df["exposure_reference"], df["approach"], strict=True))
        # Assert — otherwise the sa_rwa below is not an output-floor input.
        assert approaches == dict.fromkeys(_IRB_EXPECTED_SA_RWA, "foundation_irb")

    def test_standardised_equivalent_rwa_per_row(self, b31_irb_result) -> None:
        # Arrange
        df = b31_irb_result.results.collect()
        # Act
        sa_rwa = dict(zip(df["exposure_reference"], df["sa_rwa"], strict=True))
        # Assert
        assert sa_rwa == pytest.approx(_IRB_EXPECTED_SA_RWA)

    def test_s_trea_and_floor_threshold(self, b31_irb_result) -> None:
        # Arrange
        summary = b31_irb_result.output_floor_summary
        assert summary is not None
        # Act
        threshold = summary.floor_pct * _IRB_EXPECTED_S_TREA + summary.of_adj
        # Assert — S-TREA absolute; threshold = x * S-TREA + OF-ADJ (Art. 92(2A)),
        # and it binds here, so it IS the post-floor total (measured 1,270,000;
        # 1,054,000 before P1.262).
        assert summary.s_trea == pytest.approx(_IRB_EXPECTED_S_TREA)
        assert summary.floor_threshold == pytest.approx(threshold)
        assert summary.portfolio_floor_binding is True
        assert summary.total_rwa_post_floor == pytest.approx(threshold)


# Hand calculations in the fixture docstring (loan-row reducing slice, IRB).
_IRB_LOAN_ROW_EXPECTED_SA_RWA = {
    IRB_Q5_CRE_LOAN_NULL.loan_ref: 400_000.0,  # 124I 100% (pre-fix corporate 150%: 600,000)
    IRB_Q5_CRE_LOAN_FALSE.loan_ref: 400_000.0,  # 124H(3) 100% (pre-fix 600,000)
    IRB_Q1_CRE_LOAN_NULL.loan_ref: 400_000.0,  # 124I 100% (pre-fix corporate 20%: 80,000)
}
_IRB_LOAN_ROW_EXPECTED_S_TREA = 1_200_000.0  # pre-fix 1,280,000 — REDUCING


@pytest.fixture(scope="module")
def b31_irb_loan_row_result() -> AggregatedResultBundle:
    """Basel 3.1 IRB run: loan-row commercial property data, unrelated collateral frame."""
    config = CalculationConfig.basel_3_1(
        reporting_date=B31_REPORTING_DATE, permission_mode=PermissionMode.IRB
    )
    bundle = build_irb_bundle(IRB_LOAN_ROW_CASES, with_unrelated_collateral=True)
    return PipelineOrchestrator().run_with_data(bundle, config)


class TestB31OutputFloorLoanRowReducingSlice:
    """LESSONS D1: the loan-row fallback LOWERS the S-TREA of high-weight obligors.

    The Standardised-equivalent weight of an F-IRB CQS 5 corporate whose
    commercial property is on the loan row falls from the corporate 150% (the
    frame used to erase its property data) to the real-estate 100%.
    """

    def test_every_case_is_an_irb_row(self, b31_irb_loan_row_result) -> None:
        # Arrange
        df = b31_irb_loan_row_result.results.collect()
        # Act
        approaches = dict(zip(df["exposure_reference"], df["approach"], strict=True))
        # Assert
        assert approaches == dict.fromkeys(_IRB_LOAN_ROW_EXPECTED_SA_RWA, "foundation_irb")

    def test_standardised_equivalent_rwa_per_row(self, b31_irb_loan_row_result) -> None:
        # Arrange
        df = b31_irb_loan_row_result.results.collect()
        # Act
        sa_rwa = dict(zip(df["exposure_reference"], df["sa_rwa"], strict=True))
        # Assert
        assert sa_rwa == pytest.approx(_IRB_LOAN_ROW_EXPECTED_SA_RWA)

    def test_s_trea_and_floor_threshold(self, b31_irb_loan_row_result) -> None:
        # Arrange
        summary = b31_irb_loan_row_result.output_floor_summary
        assert summary is not None
        # Act
        threshold = summary.floor_pct * _IRB_LOAN_ROW_EXPECTED_S_TREA + summary.of_adj
        # Assert — S-TREA absolute; the threshold (measured 660,000; 708,000
        # before P1.262) does not bind over this U-TREA, so the post-floor total
        # is the U-TREA — but a book where the floor binds loses capital here.
        assert summary.s_trea == pytest.approx(_IRB_LOAN_ROW_EXPECTED_S_TREA)
        assert summary.floor_threshold == pytest.approx(threshold)
        assert summary.portfolio_floor_binding is False
        assert summary.total_rwa_post_floor == pytest.approx(summary.u_trea)


# Hand calculations in the fixture docstring (commercial security, IRB).
_IRB_COMMERCIAL_EXPECTED_SA_RWA = {
    IRB_CRE2_Q1_NULL_FALSE.loan_ref: 400_000.0,  # 124I 100% (round 7: 124H(3) 240,000)
    IRB_CRE2_Q1_FALSE_FALSE.loan_ref: 240_000.0,  # 124H(3) 60%, every property False
}
_IRB_COMMERCIAL_EXPECTED_S_TREA = 640_000.0  # round 7: 480,000


@pytest.fixture(scope="module")
def b31_irb_commercial_result() -> AggregatedResultBundle:
    """Basel 3.1 IRB run: two loan-level commercial property rows per CQS 1 corporate."""
    config = CalculationConfig.basel_3_1(
        reporting_date=B31_REPORTING_DATE, permission_mode=PermissionMode.IRB
    )
    bundle = build_irb_bundle(IRB_COMMERCIAL_EACH_PROPERTY_CASES)
    return PipelineOrchestrator().run_with_data(bundle, config)


class TestB31OutputFloorCommercialEachProperty:
    """LESSONS D1: an unreported commercial property raises the S-TREA of IRB rows too.

    The Standardised-equivalent weight of an F-IRB CQS 1 corporate whose
    commercial security is two property rows, one unreported and one False, is
    Art. 124I 100% (dependent by Art. 124E(6)), not Art. 124H(3) 60%.
    """

    def test_every_case_is_an_irb_row(self, b31_irb_commercial_result) -> None:
        # Arrange
        df = b31_irb_commercial_result.results.collect()
        # Act
        approaches = dict(zip(df["exposure_reference"], df["approach"], strict=True))
        # Assert
        assert approaches == dict.fromkeys(_IRB_COMMERCIAL_EXPECTED_SA_RWA, "foundation_irb")

    def test_standardised_equivalent_rwa_per_row(self, b31_irb_commercial_result) -> None:
        # Arrange
        df = b31_irb_commercial_result.results.collect()
        # Act
        sa_rwa = dict(zip(df["exposure_reference"], df["sa_rwa"], strict=True))
        # Assert
        assert sa_rwa == pytest.approx(_IRB_COMMERCIAL_EXPECTED_SA_RWA)

    def test_s_trea(self, b31_irb_commercial_result) -> None:
        # Arrange
        summary = b31_irb_commercial_result.output_floor_summary
        assert summary is not None
        # Act
        threshold = summary.floor_pct * _IRB_COMMERCIAL_EXPECTED_S_TREA + summary.of_adj
        # Assert — S-TREA absolute; threshold = x * S-TREA + OF-ADJ (Art. 92(2A)).
        assert summary.s_trea == pytest.approx(_IRB_COMMERCIAL_EXPECTED_S_TREA)
        assert summary.floor_threshold == pytest.approx(threshold)


# ---------------------------------------------------------------------------
# A property with no ``property_type`` (review round 9)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (a property with no property_type).
_UNTYPED_EXPECTED_RWA = {
    "b31": {
        # Dependent (no Art. 124E exception for a corporate under either paragraph),
        # routed whole to Art. 124I(1) 100% (pre-P1.262 124H(3) 60%: 240,000;
        # round 8 the corporate 20%: 80,000).
        Q1_UNT_NULL.ref: 400_000.0,
        # Art. 124I(1) 100% (pre-P1.262 124H(1) 60%: 240,000; round 8 the corporate
        # SME 85%: 340,000).
        SME_UNT_NULL.ref: 400_000.0,
        # Not dependent (RE008): retail_mortgage at Art. 124F 20% (round 8 Art.
        # 124G 30%: 120,000).
        NP_UNT_NULL.ref: 80_000.0,
        # Art. 124I(1) 100% (pre-P1.262 and round 8 the corporate 20%: 80,000).
        Q1_UNT_TRUE.ref: 400_000.0,
        # Not dependent: Art. 124H(3) max(60%, min(20%, 100%)) = 60% (unchanged).
        Q1_UNT_FALSE.ref: 240_000.0,
        # The REDUCING slice — an explicit True for an obligor weighted above the
        # Art. 124I weight: "the entirety" takes Art. 124I, no counterparty term
        # (pre-P1.262 and round 8: the CQS 5 corporate 150%, 600,000).
        Q5_UNT_TRUE.ref: 400_000.0,  # Art. 124I(1) 100%, LTV 0.5
        Q5_UNT_TRUE_LTV90.ref: 440_000.0,  # Art. 124I(2) 110%, LTV 0.9
        Q5_UNT_TRUE_PRIOR30.ref: 500_000.0,  # Art. 124I(3)(b) 125%, LTV 0.7, prior 30%
    },
    # CRR unchanged by P1.262: RE004 (no rental coverage) -> counterparty weight;
    # the natural person's retail mortgage at Art. 125 35%.
    "crr": {
        Q1_UNT_NULL.ref: 80_000.0,
        SME_UNT_NULL.ref: 304_760.0,  # 100% x the Art. 501 SME factor 0.7619
        NP_UNT_NULL.ref: 140_000.0,
        Q1_UNT_TRUE.ref: 80_000.0,
        Q1_UNT_FALSE.ref: 80_000.0,
        Q5_UNT_TRUE.ref: 600_000.0,  # the CQS 5 corporate 150%
        Q5_UNT_TRUE_LTV90.ref: 600_000.0,
        Q5_UNT_TRUE_PRIOR30.ref: 600_000.0,
    },
}
# Basel 3.1: (exposure class, resolved flag) of the one priced leg.
_UNTYPED_EXPECTED_B31_LEG = {
    Q1_UNT_NULL.ref: ("commercial_mortgage", True),
    SME_UNT_NULL.ref: ("commercial_mortgage", True),
    NP_UNT_NULL.ref: ("retail_mortgage", False),
    Q1_UNT_TRUE.ref: ("commercial_mortgage", True),
    Q1_UNT_FALSE.ref: ("commercial_mortgage", False),
    Q5_UNT_TRUE.ref: ("commercial_mortgage", True),
    Q5_UNT_TRUE_LTV90.ref: ("commercial_mortgage", True),
    Q5_UNT_TRUE_PRIOR30.ref: ("commercial_mortgage", True),
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def untyped_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """Each regime's SA run over the untyped-property cases."""
    df, errors = _run(request.param, UNTYPED_PROPERTY_CASES)
    return request.param, df, errors


class TestPropertyWithNoPropertyType:
    """An untyped property: dependent only where no Art. 124E exception can apply.

    The property-value allocation reads an untyped ``real_estate`` row as
    commercial, but the commercial weights see a row's ``property_type`` or its
    class, so round 8 resolved every untyped row dependent (commercial by value)
    and then priced it as neither: a CQS 1 corporate fell to its 20% (80,000,
    below every Art. 124 weight a dependent exposure can take) and a natural
    person was dependent yet weighted by Art. 124G. Basel 3.1 now resolves an
    unreported flag on untyped security dependent only for an obligor that no
    Art. 124E exception can cover under either paragraph, and routes a dependent
    untyped row whole to Art. 124I; a natural person stays not dependent (RE008).
    CRR is unchanged.

    The route LOWERS RWA for an explicit True on untyped security of an obligor
    weighted above the Art. 124I weight: Art. 124I(1)/(2) assign 100% / 110% "to
    the entirety", and 124I(3) 100% / 125% / 137.5% behind prior charges, with no
    counterparty term. The Q5_UNT_TRUE* legs pin that reduction (a CQS 5
    corporate, 600,000 before) at each paragraph.
    """

    @pytest.mark.parametrize("case", UNTYPED_PROPERTY_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, untyped_run, case) -> None:
        # Arrange
        regime, df, _ = untyped_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_UNTYPED_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize("case", UNTYPED_PROPERTY_CASES, ids=lambda c: c.ref)
    def test_b31_priced_leg_class_and_resolved_flag(self, untyped_run, case) -> None:
        # Arrange
        regime, df, _ = untyped_run
        if regime != "b31":
            pytest.skip("the Basel 3.1 resolution and route; CRR is pinned by RWA")
        # Act
        leg = _priced_leg(df, case)
        # Assert — one whole leg; the dependent ones carry the commercial type.
        assert (leg["exposure_class"], leg["has_income_cover"]) == (
            _UNTYPED_EXPECTED_B31_LEG[case.ref]
        )

    def test_b31_re007_names_the_corporates_and_re008_the_natural_person(self, untyped_run) -> None:
        # Arrange
        regime, _, errors = untyped_run
        # Act
        re007 = [e for e in errors if e.code == "RE007"]
        re008 = [e for e in errors if e.code == "RE008"]
        # Assert — CRR: no material-dependence warning (the Feature is off).
        if regime == "crr":
            assert not ({"RE007", "RE008"} & _codes(errors))
            return
        assert len(re007) == 1
        assert re007[0].message.startswith("2 real estate")
        assert len(re008) == 1
        assert re008[0].message.startswith("1 real estate")
        assert "1 with property that has no property_type" in re008[0].message

    def test_each_leg_is_one_untyped_loan_level_property(self) -> None:
        # Arrange — adequacy (LESSONS C11): one real_estate row per leg, type null.
        bundle = build_bundle(UNTYPED_PROPERTY_CASES)
        assert bundle.collateral is not None
        # Act
        rows = bundle.collateral.collect()
        # Assert
        assert rows["beneficiary_reference"].to_list() == [
            case.loan_ref for case in UNTYPED_PROPERTY_CASES
        ]
        assert rows["property_type"].null_count() == rows.height
        assert set(rows["collateral_type"]) == {"real_estate"}
        assert rows["property_ltv"].to_list() == pytest.approx(
            [case.ltv for case in UNTYPED_PROPERTY_CASES]
        )
        # Only the Art. 124I(3) leg ranks behind charges held by others.
        assert rows["prior_charge_ltv"].to_list() == pytest.approx(
            [0.30 if case is Q5_UNT_TRUE_PRIOR30 else 0.0 for case in UNTYPED_PROPERTY_CASES]
        )

    def test_the_reducing_legs_are_150_percent_obligors(self, untyped_run) -> None:
        # Arrange — adequacy (LESSONS C11): the slice is only REDUCING if the
        # obligor's own weight is above every Art. 124I weight (137.5% at most).
        # The CRR run prices these legs at the counterparty weight (RE004).
        regime, df, _ = untyped_run
        if regime != "crr":
            pytest.skip("the counterparty weight is read off the CRR legs")
        reducing = (Q5_UNT_TRUE, Q5_UNT_TRUE_LTV90, Q5_UNT_TRUE_PRIOR30)
        # Act
        weights = [_priced_leg(df, case)["risk_weight"] for case in reducing]
        # Assert
        assert weights == pytest.approx([1.50] * len(reducing))


# ---------------------------------------------------------------------------
# A property typed "adc" without ``is_adc`` (review round 10)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (a property typed "adc"). Every figure is
# the one before P1.262, in both regimes.
_ADC_TYPED_EXPECTED_RWA = {
    "b31": {
        # Read as not dependent and loan-split on the commercial reading, as before
        # P1.262: Art. 124H(3) max(60%, min(20%, 100%)) = 60% (round 9: RE007, 124I
        # 100% -> 400,000).
        Q1_ADC_NULL.ref: 240_000.0,
        # Art. 124H(1): inside 55% of the value -> 60% (round 9: 400,000).
        SME_ADC_NULL.ref: 240_000.0,
        # Not split, the corporate 20% (round 9: whole to Art. 124I -> 400,000).
        Q1_ADC_TRUE.ref: 80_000.0,
        # Not split, the corporate 150% (round 9: 400,000 / 440,000 — the reduction
        # the reviewer measured outside the signed-off untyped slice).
        Q5_ADC_TRUE.ref: 600_000.0,
        Q5_ADC_TRUE_LTV90.ref: 600_000.0,
    },
    # CRR: RE004 (no rental coverage) -> the counterparty weight.
    "crr": {
        Q1_ADC_NULL.ref: 80_000.0,
        SME_ADC_NULL.ref: 304_760.0,  # 100% x the Art. 501 SME factor 0.7619
        Q1_ADC_TRUE.ref: 80_000.0,
        Q5_ADC_TRUE.ref: 600_000.0,
        Q5_ADC_TRUE_LTV90.ref: 600_000.0,
    },
}
# Basel 3.1: (exposure class, property_type, resolved flag) of the one priced leg —
# the flagged legs stay corporate and keep their "adc" type.
_ADC_TYPED_EXPECTED_B31_LEG = {
    Q1_ADC_NULL.ref: ("commercial_mortgage", "commercial", False),
    SME_ADC_NULL.ref: ("commercial_mortgage", "commercial", False),
    Q1_ADC_TRUE.ref: ("corporate", "adc", True),
    Q5_ADC_TRUE.ref: ("corporate", "adc", True),
    Q5_ADC_TRUE_LTV90.ref: ("corporate", "adc", True),
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def adc_typed_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """Each regime's SA run over the "adc"-typed property cases."""
    df, errors = _run(request.param, ADC_TYPED_PROPERTY_CASES)
    return request.param, df, errors


class TestPropertyTypedAdcIsLeftWhereItWas:
    """A property typed "adc" is not "a property with no property_type".

    ``property_type`` "adc" is a valid input (``VALID_PROPERTY_TYPES``, no DQ006),
    and the property-value allocation counts such a row as commercial by value,
    exactly as it counts an untyped row. Round 9's untyped predicate was
    "commercial by value and not typed commercial", so it caught these rows too:
    an unreported flag was resolved dependent (RE007) and a dependent row was
    routed whole to Art. 124I and retyped "commercial" — a CQS 5 corporate flagged
    True fell from 600,000 to 400,000, outside the signed-off untyped slice. Under
    PS1/26 an ADC exposure is not a regulatory real estate exposure (Art. 124A(1)
    "if it is not an ADC exposure") and takes Art. 124K, so neither the Art. 124E
    default nor an Art. 124I route is its treatment. The untyped predicate now
    reads a NULL ``property_type`` only, and P1.262 leaves an "adc"-typed row
    where it was. That the classifier's ``is_adc`` never reads ``property_type``
    "adc" (so these legs miss Art. 124K 150%) is a pre-existing defect recorded
    as a P1.262 residual, not fixed here.
    """

    @pytest.mark.parametrize("case", ADC_TYPED_PROPERTY_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, adc_typed_run, case) -> None:
        # Arrange
        regime, df, _ = adc_typed_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_ADC_TYPED_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize("case", ADC_TYPED_PROPERTY_CASES, ids=lambda c: c.ref)
    def test_b31_priced_leg_is_not_routed_or_retyped(self, adc_typed_run, case) -> None:
        # Arrange
        regime, df, _ = adc_typed_run
        if regime != "b31":
            pytest.skip("the Basel 3.1 route; CRR is pinned by RWA")
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert (leg["exposure_class"], leg["property_type"], leg["has_income_cover"]) == (
            _ADC_TYPED_EXPECTED_B31_LEG[case.ref]
        )

    def test_no_material_dependence_warning(self, adc_typed_run) -> None:
        # Arrange — neither the Art. 124E default (RE007) nor the untyped RE008
        # population reads an "adc"-typed row.
        _, _, errors = adc_typed_run
        # Act
        codes = _codes(errors)
        # Assert
        assert not ({"RE007", "RE008"} & codes)

    def test_each_leg_is_one_adc_typed_property_without_is_adc(self) -> None:
        # Arrange — adequacy (LESSONS C11): the type is "adc", the ADC flag unset.
        bundle = build_bundle(ADC_TYPED_PROPERTY_CASES)
        assert bundle.collateral is not None
        # Act
        rows = bundle.collateral.collect()
        # Assert
        assert rows["beneficiary_reference"].to_list() == [
            case.loan_ref for case in ADC_TYPED_PROPERTY_CASES
        ]
        assert set(rows["property_type"]) == {"adc"}
        assert set(rows["is_adc"]) == {False}
        assert set(rows["collateral_type"]) == {"real_estate"}

    def test_the_flagged_150_percent_legs_are_150_percent_obligors(self, adc_typed_run) -> None:
        # Arrange — adequacy (LESSONS C11): a re-route to any Art. 124I weight (137.5%
        # at most) would LOWER these legs, so the pin can fail in the direction the
        # reviewer measured. The CRR run prices them at the counterparty weight.
        regime, df, _ = adc_typed_run
        if regime != "crr":
            pytest.skip("the counterparty weight is read off the CRR legs")
        legs = (Q5_ADC_TRUE, Q5_ADC_TRUE_LTV90)
        # Act
        weights = [_priced_leg(df, case)["risk_weight"] for case in legs]
        # Assert
        assert weights == pytest.approx([1.50] * len(legs))


# ---------------------------------------------------------------------------
# An exposure flagged ADC (``is_adc``) with the flag unreported (review round 11)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (an exposure flagged ADC).
_ADC_FLAG_EXPECTED_RWA = {
    "b31": {ADC_RRE_NULL.ref: 600_000.0, ADC_CRE_NULL_Q1.ref: 600_000.0},  # 124K(1) 150%
    "crr": {ADC_RRE_NULL.ref: 400_000.0, ADC_CRE_NULL_Q1.ref: 400_000.0},  # unchanged
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def adc_flag_null_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """Each regime's SA run over the ADC-flagged legs whose flag is unreported."""
    df, errors = _run(request.param, ADC_FLAG_NULL_CASES)
    return request.param, df, errors


class TestAdcExposureIsOutsideTheMaterialDependenceDefault:
    """Art. 124E does not govern an ADC exposure, so its null flag is not defaulted.

    PS1/26 Art. 124A(1): a real estate exposure is a regulatory real estate
    exposure "if it is not an ADC exposure"; Art. 124K weights an ADC exposure
    whatever its dependence. Round 10 resolved these rows dependent and counted
    them in RE007 ("3 real estate exposure(s)" in the reviewer's probe), which
    told the firm a default had moved a weight it cannot move. The weight is the
    same either way (Art. 124K(1) 150%), so the resolved flag and the warning are
    what these legs pin. CRR is unchanged by P1.262.
    """

    @pytest.mark.parametrize("case", ADC_FLAG_NULL_CASES, ids=lambda c: c.ref)
    def test_absolute_rwa(self, adc_flag_null_run, case) -> None:
        # Arrange
        regime, df, _ = adc_flag_null_run
        # Act
        rwa = _rwa(df, case)
        # Assert
        assert rwa == pytest.approx(_ADC_FLAG_EXPECTED_RWA[regime][case.ref])

    @pytest.mark.parametrize("case", ADC_FLAG_NULL_CASES, ids=lambda c: c.ref)
    def test_the_unreported_flag_reads_as_not_dependent(self, adc_flag_null_run, case) -> None:
        # Arrange
        _, df, _ = adc_flag_null_run
        # Act
        leg = _priced_leg(df, case)
        # Assert — corporate, ADC, not dependent: the default did not resolve it.
        assert (leg["exposure_class"], leg["is_adc"], leg["has_income_cover"]) == (
            "corporate",
            True,
            False,
        )

    def test_no_material_dependence_warning_counts_an_adc_exposure(self, adc_flag_null_run) -> None:
        # Arrange
        _, _, errors = adc_flag_null_run
        # Act
        codes = _codes(errors)
        # Assert
        assert not ({"RE007", "RE008"} & codes)

    def test_each_leg_is_an_unassessed_property_row_flagged_adc(self) -> None:
        # Arrange — adequacy (LESSONS C11): the flag unreported, the ADC flag set,
        # one residential and one commercial property, so each leg is one the
        # Art. 124E default would otherwise resolve (corporate, pure security).
        bundle = build_bundle(ADC_FLAG_NULL_CASES)
        assert bundle.collateral is not None
        # Act
        rows = bundle.collateral.collect()
        # Assert
        assert rows["is_income_producing"].to_list() == [None, None]
        assert set(rows["is_adc"]) == {True}
        assert sorted(rows["property_type"]) == ["commercial", "residential"]


# ---------------------------------------------------------------------------
# Property typed by the firm but pledged to a contingent (review round 11)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (property typed, pledged to a contingent).
# OWNER: P1.527 — the hierarchy reads no property attribute through a contingent
# pledge, ``property_type`` included, so both legs reach the exposure untyped. These
# are the figures that gives, recorded so the move is a decision. The qualifying flag
# is not read through the pledge either, and the Basel 3.1 preference needs an
# affirmative Art. 124A assessment (master, 2026-12-01), so both legs are non-qualifying
# and take Art. 124J: the "adc" leg dependent, Art. 124J(1) 150% (600,000; 400,000
# before master's rule), the natural person's commercial leg not dependent, Art. 124J(2)
# at the Art. 124L(1)(a) 75% (300,000; 80,000 before). P1.527 settles both.
_CONTINGENT_TYPED_EXPECTED = {
    # case ref -> (RWA, exposure class, property_type, resolved flag) of the priced leg
    "b31": {
        CT_ADC_NULL_Q1.ref: (600_000.0, "commercial_mortgage", "commercial", True),
        CT_CRE_NULL_NP.ref: (300_000.0, "retail_mortgage", None, False),
    },
    "crr": {
        CT_ADC_NULL_Q1.ref: (80_000.0, "corporate", None, False),
        CT_CRE_NULL_NP.ref: (140_000.0, "retail_mortgage", None, False),
    },
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def contingent_typed_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """Each regime's SA run over the typed properties pledged to a contingent."""
    df, errors = _run(request.param, CONTINGENT_TYPED_CASES)
    return request.param, df, errors


class TestTypedPropertyOnAContingentPledgeReachesTheExposureUntyped:
    """Records, OWNER: P1.527, that a contingent pledge drops ``property_type``.

    ``engine/hierarchy/enrich.py::add_collateral_ltv`` reads the property attributes
    from ``exposure`` / ``loan`` pledges only; round 7 taught it the material-
    dependence flag of a ``contingent`` pledge, not the attributes. So under Basel
    3.1 a property the firm typed "adc" is resolved and routed as untyped (RE007,
    Art. 124I 100%: 400,000 where its loan-pledged twin is 240,000), and a natural
    person's property typed "commercial" is left not dependent as untyped (RE008,
    80,000 where Art. 124E(6) / 124I give 400,000). The statements the P1.262 docs
    make about "adc"-typed and commercial property hold for property pledged to an
    exposure or a loan, not to a contingent. CRR is unchanged by P1.262.
    """

    @pytest.mark.parametrize("case", CONTINGENT_TYPED_CASES, ids=lambda c: c.ref)
    def test_the_priced_leg(self, contingent_typed_run, case) -> None:
        # Arrange
        regime, df, _ = contingent_typed_run
        expected_rwa, *expected_leg = _CONTINGENT_TYPED_EXPECTED[regime][case.ref]
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert _rwa(df, case) == pytest.approx(expected_rwa)
        assert [leg["exposure_class"], leg["property_type"], leg["has_income_cover"]] == (
            expected_leg
        )

    def test_b31_counts_the_adc_leg_in_re007_and_the_natural_person_in_re008(
        self, contingent_typed_run
    ) -> None:
        # Arrange
        regime, _, errors = contingent_typed_run
        if regime != "b31":
            pytest.skip("CRR raises no material-dependence warnings")
        # Act
        re007 = [e.message for e in errors if e.code == "RE007"]
        re008 = [e.message for e in errors if e.code == "RE008"]
        # Assert
        assert len(re007) == 1 and re007[0].startswith("1 real estate exposure(s)")
        assert len(re008) == 1
        assert "1 with property that has no property_type" in re008[0]

    def test_each_leg_is_a_typed_property_pledged_to_a_contingent(self) -> None:
        # Arrange — adequacy (LESSONS C11): the firm typed each property, the flag
        # is unreported and the pledge is to the contingent, not a loan.
        bundle = build_bundle(CONTINGENT_TYPED_CASES)
        assert bundle.collateral is not None
        # Act
        rows = bundle.collateral.collect()
        # Assert
        assert rows["property_type"].to_list() == ["adc", "commercial"]
        assert set(rows["beneficiary_type"]) == {"contingent"}
        assert rows["is_income_producing"].to_list() == [None, None]
        assert set(rows["is_adc"]) == {False}


# ---------------------------------------------------------------------------
# The three-property breach: every natural person, residential security only
# (review rounds 12 and 13)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (the three-property breach).
_THREE_PROPERTY_BREACH_EXPECTED = {
    # case ref -> (RWA, exposure class, resolved flag) of the priced leg
    "b31": {
        # Art. 124G Table 6B 70-80% band 50%; pre-P1.262 124F 41.333% -> 165,333.33.
        NPU_RRE_C4.ref: (200_000.0, "retail_mortgage", True),
        NP_RRE_C4.ref: (200_000.0, "retail_mortgage", True),  # the flagged control
        # Table 6B 60-70% band 40% x Art. 124G(2) 1.25 = 50%; pre-P1.262 124F 94.286%
        # -> 377,142.86 (RWA DOWN 47%).
        NPU_RRE_C4_JR.ref: (200_000.0, "retail_mortgage", True),
        NP_RRE_C4_JR.ref: (200_000.0, "retail_mortgage", True),  # the flagged control
        # Commercial, attested not dependent: Art. 124E(6) decides, not the count.
        # Art. 124H(1) 60%; main and round 12 400,000 (the breach overrode it).
        NP_CRE_C4_F.ref: (240_000.0, "retail_mortgage", False),
        # Art. 124H(3) 100%, OWNER: P1.534 (the Art. 124H(1) natural-person choice
        # reads cp_is_natural_person alone; rule 240,000).
        # Main 400,000 not dependent; round 12 400,000 dependent (Art. 124I).
        NPU_CRE_C4_F.ref: (400_000.0, "retail_mortgage", False),
        # Art. 124H(3) 100%, OWNER: P1.534, both halves: the rule's 263,333.33 needs the
        # Art. 124H(1) choice AND the Art. 124L(1)(a) 75% limb to read entity_type
        # (the choice alone would give 302,222.22); round 12 Art. 124I(2) 110% -> 440,000.
        NPU_CRE_C4_F90.ref: (400_000.0, "retail_mortgage", False),
    },
    "crr": {  # no three-property limit: unchanged by P1.262
        NPU_RRE_C4.ref: (140_000.0, "retail_mortgage", False),  # Art. 125 35%
        NP_RRE_C4.ref: (140_000.0, "retail_mortgage", False),
        NPU_RRE_C4_JR.ref: (140_000.0, "retail_mortgage", False),
        NP_RRE_C4_JR.ref: (140_000.0, "retail_mortgage", False),
        NP_CRE_C4_F.ref: (200_000.0, "retail_mortgage", False),  # Art. 126 50%
        NPU_CRE_C4_F.ref: (200_000.0, "retail_mortgage", False),
        NPU_CRE_C4_F90.ref: (288_888.89, "retail_mortgage", False),  # 72.222%
    },
}


@pytest.fixture(scope="module", params=["b31", "crr"])
def three_property_breach_run(
    request: pytest.FixtureRequest,
) -> tuple[str, pl.DataFrame, list[CalculationError]]:
    """Each regime's SA run over the natural persons above the three-property limit."""
    df, errors = _run(request.param, THREE_PROPERTY_BREACH_CASES)
    return request.param, df, errors


class TestThreePropertyBreachReachesANaturalPersonByEntityType:
    """PS1/26 Art. 124E(1)(b): the breach applies to every natural person (round 12).

    Art. 124E(1)(b) / (2) exempt "natural persons" within the three-property limit,
    and an ``individual`` obligor is a natural person whether or not
    ``is_natural_person`` is set (``natural_person_expr`` — the reading P1.262 uses
    for every Art. 124E exception). Above the limit the exposure is dependent, so
    Art. 124G weights it whole. Before P1.262 the breach read the flag alone, so an
    ``individual`` with the flag unset kept the Art. 124F split: 165,333.33 against
    its flagged twin's 200,000 (UP). Behind charges held by others the move is DOWN
    (review round 13): the Art. 124F split there is above the Art. 124G(2) weight,
    377,142.86 against 200,000 at LTV 0.70 behind 0.50 of the value — the result
    Art. 124G(2) prescribes, and the flagged twin's on both trees. So the round-12
    move is mostly up and down behind charges ranking ahead. CRR has no
    three-property limit and is unchanged.
    """

    @pytest.mark.parametrize("case", THREE_PROPERTY_BREACH_RRE_CASES, ids=lambda c: c.ref)
    def test_the_priced_leg(self, three_property_breach_run, case) -> None:
        # Arrange
        regime, df, _ = three_property_breach_run
        expected_rwa, *expected_leg = _THREE_PROPERTY_BREACH_EXPECTED[regime][case.ref]
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert _rwa(df, case) == pytest.approx(expected_rwa)
        assert [leg["exposure_class"], leg["has_income_cover"]] == expected_leg

    def test_a_breach_is_shown_so_no_material_dependence_warning(
        self, three_property_breach_run
    ) -> None:
        # Arrange — the count is a shown fact, not an unassessed flag: neither the
        # RE007 default nor the RE008 "exception not shown" applies (the commercial
        # legs of this run carry an attested False, which no warning names either).
        _, _, errors = three_property_breach_run
        # Act
        codes = _codes(errors)
        # Assert
        assert not ({"RE007", "RE008"} & codes)

    def test_each_leg_is_an_individual_above_the_limit_with_an_unreported_flag(self) -> None:
        # Arrange — adequacy (LESSONS C11): each pair differs ONLY in the
        # natural-person flag, so the first of each is a natural person by entity type
        # alone (left unset, which the sealed bundle carries as the loader's default
        # False); the junior pair sits behind charges of 0.50 of the property value.
        bundle = build_bundle(THREE_PROPERTY_BREACH_RRE_CASES)
        assert bundle.collateral is not None
        # Act
        counterparties = bundle.counterparties.collect()
        collateral = bundle.collateral.collect()
        # Assert
        assert counterparties["entity_type"].to_list() == ["individual"] * 4
        assert counterparties["is_natural_person"].to_list() == [False, True, False, True]
        assert counterparties["qualifying_property_count"].to_list() == [4, 4, 4, 4]
        assert collateral["property_type"].to_list() == ["residential"] * 4
        assert collateral["is_income_producing"].to_list() == [None] * 4
        assert collateral["prior_charge_ltv"].to_list() == [0.0, 0.0, 0.5, 0.5]


class TestThreePropertyBreachIsForResidentialSecurityOnly:
    """PS1/26 Art. 124E(6): commercial security is not re-routed by the count (round 13).

    Art. 124E(1)(b) / (2) is an exception for RESIDENTIAL exposures; a commercial
    exposure is materially dependent "except where each property ... is
    predominantly used by the borrower for its own business purpose" (Art.
    124E(6)), and the number of the borrower's residential properties has no part
    in it. The breach used to be OR-ed onto every row, so it overrode an attested
    False on commercial property: a flagged natural person at LTV 0.5 took Art.
    124I 100% (400,000) instead of Art. 124H(1) 60% (240,000) — on main as well —
    and round 12 extended that to natural persons by entity type (440,000 at LTV
    0.9). The flagged leg's fall is the rule's result. The entity-type legs stay at
    400,000 because the Art. 124H(1) natural-person choice reads the flag alone
    (a P1.262 residual, OWNER: P1.534). CRR has no three-property limit and is
    unchanged.
    """

    @pytest.mark.parametrize("case", THREE_PROPERTY_BREACH_CRE_CASES, ids=lambda c: c.ref)
    def test_the_priced_leg(self, three_property_breach_run, case) -> None:
        # Arrange
        regime, df, _ = three_property_breach_run
        expected_rwa, *expected_leg = _THREE_PROPERTY_BREACH_EXPECTED[regime][case.ref]
        # Act
        leg = _priced_leg(df, case)
        # Assert
        assert _rwa(df, case) == pytest.approx(expected_rwa)
        assert [leg["exposure_class"], leg["has_income_cover"]] == expected_leg

    def test_each_leg_is_commercial_property_attested_not_dependent_above_the_limit(
        self,
    ) -> None:
        # Arrange — adequacy (LESSONS C11): the attestation is an explicit False on a
        # property typed commercial, and every obligor is above the limit of three.
        bundle = build_bundle(THREE_PROPERTY_BREACH_CRE_CASES)
        assert bundle.collateral is not None
        # Act
        counterparties = bundle.counterparties.collect()
        collateral = bundle.collateral.collect()
        # Assert
        assert counterparties["entity_type"].to_list() == ["individual"] * 3
        assert counterparties["is_natural_person"].to_list() == [True, False, False]
        assert counterparties["qualifying_property_count"].to_list() == [4, 4, 4]
        assert collateral["property_type"].to_list() == ["commercial"] * 3
        assert collateral["is_income_producing"].to_list() == [False] * 3


# ---------------------------------------------------------------------------
# The three-property breach on A-IRB rows: the output floor (review round 14)
# ---------------------------------------------------------------------------

# Hand calculations in the fixture docstring (the same breach on A-IRB rows).
_IRB_BREACH_EXPECTED_SA_RWA = {
    # Art. 124G 50% (pre-P1.262 Art. 124F 165,333.33: UP).
    NPU_RRE_C4.loan_ref: 200_000.0,
    # Art. 124G 40% x 1.25 (pre-P1.262 Art. 124F 377,142.86: DOWN).
    NPU_RRE_C4_JR.loan_ref: 200_000.0,
    NP_RRE_C4_JR.loan_ref: 200_000.0,  # the flagged control, both trees
    # Art. 124H(1) 60% (pre-P1.262 Art. 124I 100% 400,000: DOWN).
    NP_CRE_C4_F.loan_ref: 240_000.0,
    # Art. 124H(3) 100% on both trees, OWNER: P1.534 (the Art. 124H(1)
    # natural-person choice reads cp_is_natural_person alone; rule 240,000).
    NPU_CRE_C4_F.loan_ref: 400_000.0,
}
_IRB_BREACH_EXPECTED_S_TREA = 1_240_000.0  # pre-P1.262 1,542,476.19
# 5 x A-IRB retail mortgage RWEA 100,264.76 (R 15%, PD 1%, LGD 20%), both trees.
_IRB_BREACH_EXPECTED_U_TREA = 501_323.78
# 12.5 x -(5 x expected-loss shortfall 800), both trees.
_IRB_BREACH_EXPECTED_OF_ADJ = -50_000.0
# 60% x 1,240,000 - 50,000 (pre-P1.262 875,485.71): binds, so it is the post-floor total.
_IRB_BREACH_EXPECTED_THRESHOLD = 694_000.0


@pytest.fixture(scope="module")
def b31_irb_breach_result() -> AggregatedResultBundle:
    """Basel 3.1 A-IRB run over natural persons above the three-property limit."""
    config = CalculationConfig.basel_3_1(
        reporting_date=B31_REPORTING_DATE, permission_mode=PermissionMode.IRB
    )
    bundle = build_irb_bundle(IRB_THREE_PROPERTY_BREACH_CASES, loan_lgd=IRB_OWN_LGD)
    return PipelineOrchestrator().run_with_data(bundle, config)


class TestB31OutputFloorThreePropertyBreach:
    """LESSONS D1: the round-12 and round-13 breach changes move the S-TREA of IRB rows.

    No splitter is involved. A natural person's real-estate row is already in
    ``retail_mortgage``, and the SA risk-weight transforms price its
    Standardised-equivalent weight from the resolved ``has_income_cover``, so the
    breach reading natural persons by entity type (round 12) and the breach being
    for residential security only (round 13) reach S-TREA directly — in BOTH
    directions. Up at LTV 0.75 (Art. 124F 165,333.33 -> Art. 124G 200,000); down
    behind charges ranking ahead (Art. 124F 377,142.86 -> Art. 124G(2) 200,000) and
    for commercial property attested not dependent (Art. 124I 400,000 -> Art.
    124H(1) 240,000). The two reductions are the results Art. 124G(2) and Art.
    124E(6) prescribe (owner sign-off: either direction). The floor binds over this
    U-TREA, so the post-floor total falls with S-TREA: 875,485.71 -> 694,000.
    """

    def test_every_case_is_an_a_irb_retail_mortgage_row(self, b31_irb_breach_result) -> None:
        # Arrange
        df = b31_irb_breach_result.results.collect()
        # Act
        legs = {
            ref: (approach, exposure_class)
            for ref, approach, exposure_class in df.select(
                "exposure_reference", "approach", "exposure_class"
            ).iter_rows()
        }
        # Assert — otherwise the sa_rwa below is not an output-floor input of a row
        # the splitter leaves alone.
        assert legs == dict.fromkeys(
            _IRB_BREACH_EXPECTED_SA_RWA, ("advanced_irb", "retail_mortgage")
        )

    def test_standardised_equivalent_rwa_per_row(self, b31_irb_breach_result) -> None:
        # Arrange
        df = b31_irb_breach_result.results.collect()
        # Act
        sa_rwa = dict(zip(df["exposure_reference"], df["sa_rwa"], strict=True))
        # Assert
        assert sa_rwa == pytest.approx(_IRB_BREACH_EXPECTED_SA_RWA)

    def test_s_trea_floor_threshold_and_post_floor_total(self, b31_irb_breach_result) -> None:
        # Arrange
        summary = b31_irb_breach_result.output_floor_summary
        assert summary is not None
        # Act
        figures = (
            summary.s_trea,
            summary.u_trea,
            summary.of_adj,
            summary.floor_threshold,
            summary.total_rwa_post_floor,
        )
        # Assert — all absolute (Art. 92(2A): threshold = 60% x S-TREA + OF-ADJ).
        assert figures == pytest.approx(
            (
                _IRB_BREACH_EXPECTED_S_TREA,
                _IRB_BREACH_EXPECTED_U_TREA,
                _IRB_BREACH_EXPECTED_OF_ADJ,
                _IRB_BREACH_EXPECTED_THRESHOLD,
                _IRB_BREACH_EXPECTED_THRESHOLD,
            )
        )
        assert summary.portfolio_floor_binding is True
