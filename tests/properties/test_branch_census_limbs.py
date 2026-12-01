"""
The branch census's corpus reaches every regulatory limb it once banked dead.

Pipeline position:
    tests/properties/corpus.py::CORPUS -> build_bundle -> PipelineOrchestrator
        -> SA risk weights (engine/sa/sovereign_floor.py, PS1/26 Art. 121(6))
        -> IRB LGD selector (engine/irb/transforms.py::apply_firb_lgd)

What this proves:
``scripts/check_branch_census.py`` walks ``RUNS`` + ``CORPUS`` and nothing else,
and it banked five regulatory limbs as reached by NO row of that matrix (P1.341):
the three PS1/26 Art. 121(6) outcomes ``trade_exempt`` / ``floor_bound`` /
``floor_not_binding``, the Art. 161(1)(e)-(g) ``supervisory_subtype`` dispatch and
the P1.215 ``ccr_modelled`` carrier. Each was reached by a standalone acceptance
fixture, which the census cannot see — so to the ratchet they were dead, and a
regression in any of them would have passed it. This file states the census's
population directly: every one of those limbs is taken by at least one row of
``CORPUS``, per regime, and the legs that take them carry the values the rule
text gives — so a leg that reaches its limb while the limb moves nothing (a
domestic-currency trade item, a senior subtype row priced at the seniority
fallback's own rate) cannot satisfy it.

It runs in the dev loop, unlike the census itself (slow-marked, its own CI job):
the corpus runs are memoised in ``tests/properties/portfolios.py`` and shared
with every other property module.

EXPECTED RED PRE-FIX (measured against the corpus before ``branch_limbs``):
    ``test_the_census_corpus_reaches_the_limb`` is red on all seven cases, each
    regime separately — no corpus portfolio carried an unrated institution with a
    determinate foreign-currency test, a purchased-receivables subtype, or an SFT.
    The value tests are red too (``branch_limbs`` is absent from ``CORPUS``).

    ``test_the_a_irb_ccr_leg_is_reported_on_the_irb_template_only`` and
    ``test_the_a_irb_ccr_leg_is_not_in_the_c09_01_geographical_breakdown`` are the
    two tests here that also failed on the REPORTING side once the corpus leg
    existed (measured with the leg present and ``reporting/`` unfixed, both
    regimes): C 07.00 published the A-IRB repo's 5,000,000 beside the 4,300,000 of
    standardised legs (9,300,000), and C 09.01, which shares the population,
    opened a GB sheet for it (row 0170 col 0010 = 5,000,000) and stated a TOTAL of
    10,500,000 against 5,500,000, because the CCR admission keyed ``risk_type``
    alone. Registering the leg is what surfaced that. The fix is in
    ``c07_population`` (``reporting/corep/c07.py``): its ``risk_type`` limb is
    ANDed with ``~in_origin_approaches(cols, _IRB_ORIGINS)``, the helper in
    ``reporting/kernel/bases.py``; every IRB origin label, not only the A-IRB one
    reached here, is pinned by ``tests/unit/reporting/corep/test_c07_ccr.py``.

    That exclusion keys the ORIGIN approach, so it does not drop the repo from C 07.00
    altogether: when CRM substitutes part of it onto an SA guarantor, the covered part
    is on the guarantor's sheet by the post basis, like any IRB leg's covered part.
    ``test_the_sa_guaranteed_part_of_the_a_irb_repo_is_on_the_guarantors_c07_sheet``
    pins that shape end to end, and it is what fails a "drop IRB-origin CCR rows
    everywhere" variant, which loses 2,500,000 of SA exposure value from C 07.00.

KNOWN GAPS, NOT PINNED HERE (filed as P1.341 residual plan items, with numbers):
    That fix moves the repo's exposure value and RWEA to C 08.01. Its ORIGINAL
    EXPOSURE does not move with them. C 08.01 col 0020 (and C 09.02 col 0010,
    defined as the same figure) binds only the per-side credit-risk gross carriers,
    which are null on a CCR leg. Annex II says that for an SFT or derivative "the
    original exposure shall correspond to the exposure value arising from
    counterparty credit risk". So the 5,000,000 is published as original exposure
    on no template: both state 4,000,000 against 9,000,000, both regimes. And on
    the guaranteed-repo shape the covered part's substitution flows are on no
    template either: no C 08.01 col 0040 outflow, no C 07.00 col 0100 inflow.
    Both gaps are capital-neutral and pre-date P1.341. Neither is a strict xfail
    here: the parked-register census (P5.56) admits one only with an ``OWNER:``
    bullet that is open in the plan, and the residual bullets are filed centrally.

References:
- PRA PS1/26 Art. 121(4), (6)(a)-(b); Art. 114(2) Table 1 — the floor and its value
- PRA PS1/26 Art. 160(2)(b), Art. 161(1)(f), Art. 161(2)(a); CRR Art. 160(2),
  Art. 161(1)(f) — the purchased-receivables PD and LGD
- CRR Art. 143 / PS1/26 Art. 147A — own-estimate LGD on the A-IRB route
- scripts/check_branch_census.py, scripts/branch_census_baseline.json
- `.claude/LESSONS.md` B5 (a registered portfolio, not a standalone fixture),
  C7 (each regime shown to fail separately), C11 (assert the fixture's adequacy)
"""

from __future__ import annotations

import dataclasses
from functools import cache

import polars as pl
import pytest

from rwa_calc.domain.branch_reasons import (
    IRB_LGD_BRANCH_REASON,
    SA_RISK_WEIGHT_BRANCH_REASON,
    UNKNOWN_FALLBACK,
    IrbLgdReason,
    SovereignFloorReason,
)
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.c07 import c07_class_sheets
from rwa_calc.reporting.corep.c08_sheets import c08_class_sheets
from rwa_calc.reporting.corep.generator import COREPGenerator, COREPTemplateBundle
from tests.properties.corpus import CORPUS
from tests.properties.portfolios import (
    REGIMES,
    build_bundle,
    config_for,
    corep_bundle,
    results_df,
)
from tests.robustness.harness import with_columns

#: The regimes the census runs every corpus portfolio under —
#: ``scripts/check_template_cell_coverage.py::CORPUS_REGIMES`` builds its corpus
#: configs from exactly these ``portfolios.config_for`` keys.
CENSUS_REGIMES: tuple[str, ...] = ("CRR", "B31")

#: The portfolio that carries the legs. Named here so a value test fails on a
#: missing key with the portfolio's name, not on an empty filter.
BRANCH_LIMBS = "branch_limbs"

#: Absolute tolerance on a risk weight / LGD / PD read off the results frame.
RATE_TOLERANCE = 1e-9

#: ``(column, limb, regime)`` for every limb the census banked dead as NO_FIXTURE.
#: The three Art. 121(6) outcomes are Basel 3.1 only: UK CRR Art. 121 has no
#: paragraph (6), so every CRR row abstains on ``regime_not_applicable`` and no
#: CRR run can reach them. The two IRB limbs apply in both regimes and are listed
#: per regime so each can be seen to fail on its own.
LIMBS: tuple[tuple[str, str, str], ...] = (
    (SA_RISK_WEIGHT_BRANCH_REASON, SovereignFloorReason.TRADE_EXEMPT.value, "B31"),
    (SA_RISK_WEIGHT_BRANCH_REASON, SovereignFloorReason.FLOOR_BOUND.value, "B31"),
    (SA_RISK_WEIGHT_BRANCH_REASON, SovereignFloorReason.FLOOR_NOT_BINDING.value, "B31"),
    (IRB_LGD_BRANCH_REASON, IrbLgdReason.SUPERVISORY_SUBTYPE.value, "CRR"),
    (IRB_LGD_BRANCH_REASON, IrbLgdReason.SUPERVISORY_SUBTYPE.value, "B31"),
    (IRB_LGD_BRANCH_REASON, IrbLgdReason.CCR_MODELLED.value, "CRR"),
    (IRB_LGD_BRANCH_REASON, IrbLgdReason.CCR_MODELLED.value, "B31"),
)

#: PS1/26 Art. 121(4) Table 5A, Grade A: original maturity of six months or less,
#: arising from the movement of goods.
SCRA_GRADE_A_SHORT_TERM_TRADE_RW = 0.20
#: PS1/26 Art. 121(2) Table 5, Grade A: original maturity of more than three months.
SCRA_GRADE_A_RW = 0.40
#: PS1/26 Art. 114(2) Table 1, CQS 4 — the floor's value for the TR sovereign.
SOVEREIGN_CQS_4_RW = 1.00
#: PS1/26 / CRR Art. 161(1)(f): subordinated purchased corporate receivables.
SUBORDINATED_PURCHASED_RECEIVABLES_LGD = 1.00
#: Art. 160(2)(b): for a subordinated claim PD is the EL estimate itself — the
#: ``el_estimate`` the leg carries in ``tests/properties/corpus.py``.
SUBORDINATED_POOL_EL_ESTIMATE = 0.03
#: The approach the derived-PD subordinated receivable lands on (P1.348). CRR Art.
#: 161(2): an A-IRB firm applies the Art. 161(1)(f) value, so A-IRB. Basel 3.1: PS1/26
#: Art. 147A(1)(e) removes A-IRB from an obligor with no revenue and no total assets
#: (treated as large), so F-IRB.
EXPECTED_SUBTYPE_APPROACH = {"CRR": "advanced_irb", "B31": "foundation_irb"}
#: The repo's own-estimate LGD carried on ``ccr_modelled_lgd``.
SFT_MODELLED_LGD = 0.30

#: Absolute money tolerance on a published template cell, matching the sibling
#: property files (Polars Float64 group-by sums are not ulp-deterministic).
MONEY_TOLERANCE = 0.005
#: C 07.00 column 0200 "Exposure value"; C 08.01 column 0110 "Exposure value".
C07_EXPOSURE_VALUE = "0200"
C08_EXPOSURE_VALUE = "0110"
#: C 09.01 (geographical breakdown of SA exposures, one sheet per obligor country
#: plus a TOTAL sheet): column 0010 "Original exposure pre conversion factors" on
#: row 0170 "Total exposures".
C09_01_TOTAL_SHEET = "TOTAL"
C09_01_TOTAL_ROW = "0170"
C09_01_ORIGINAL_EXPOSURE = "0010"
#: C 07.00 row 0090 "Securities Financing Transactions netting sets".
C07_SFT_ROW = "0090"

#: The ``BRANCH_LIMBS`` leg whose obligor (``CP003``) holds the A-IRB repo, and a
#: counterparty-level guarantee on that obligor from a CQS 1 sovereign. The engine
#: allocates it pro rata over the obligor's 1,000,000 loan and the repo's 5,000,000
#: (``engine/crm/guarantees.py``), so 2,500,000 of the repo is substituted onto the
#: SA guarantor and 2,500,000 stays A-IRB.
REPO_LEG_INDEX = 3
REPO_OBLIGOR_GUARANTEE = 3_000_000.0
#: The origin-approach labels of an IRB-treated leg (``reporting/corep/c07.py``).
IRB_ORIGINS: tuple[str, ...] = ("foundation_irb", "advanced_irb", "slotting")


@pytest.mark.parametrize(("column", "limb", "regime"), LIMBS)
def test_the_census_corpus_reaches_the_limb(column: str, limb: str, regime: str) -> None:
    """At least one row of the census's corpus takes ``limb`` under ``regime``.

    Arrange: every ``CORPUS`` portfolio — the half of the census matrix this
             suite owns.
    Act:     count the rows whose ``column`` names ``limb``.
    Assert:  the count is positive, so the census banks the limb reached and its
             ratchet guards it from then on.
    """
    # Arrange / Act
    hits = {
        name: _rows_on(results_df(portfolio, regime), column, limb).height
        for name, portfolio in CORPUS.items()
    }

    # Assert
    assert sum(hits.values()) > 0, (
        f"no {regime} corpus row takes {column}::{limb} — the branch census walks "
        f"RUNS + CORPUS only, so this limb is dead to its ratchet. Rows per "
        f"portfolio: {hits}"
    )


@pytest.mark.parametrize("regime", CENSUS_REGIMES)
@pytest.mark.parametrize("column", (SA_RISK_WEIGHT_BRANCH_REASON, IRB_LGD_BRANCH_REASON))
def test_no_corpus_row_lands_on_unknown_fallback(column: str, regime: str) -> None:
    """No corpus row is priced on a predicate the engine could not evaluate.

    ``UNKNOWN_FALLBACK`` is banked dead in the census as the DESIRED state. A leg
    built to reach the Art. 121(6) floor with a Kleene-null domesticity test (a GB
    bank lending in USD with no ``local_currency``), or an A-IRB leg whose LGD has
    no source, would light it instead of the limb it was built for.

    Arrange: every ``CORPUS`` portfolio.
    Act:     count the rows on ``UNKNOWN_FALLBACK``.
    Assert:  none, in each portfolio.
    """
    # Arrange / Act
    unjustified = {
        name: _rows_on(results_df(portfolio, regime), column, UNKNOWN_FALLBACK).height
        for name, portfolio in CORPUS.items()
    }

    # Assert
    assert not any(unjustified.values()), (
        f"{regime} corpus rows on {column}::{UNKNOWN_FALLBACK}: {unjustified}"
    )


def test_the_trade_exempt_leg_is_a_contingent_item_the_floor_would_otherwise_bind() -> None:
    """The Art. 121(6)(b) carve-out is taken by a contingent item, and moves its weight.

    Two adequacy conditions, both from the rule text. (b) exempts "a
    self-liquidating, trade-related CONTINGENT item ... with an original maturity of
    less than one year" — so the leg must be an off-balance-sheet item, not a drawn
    loan that inherited the flag. And the exemption must be load-bearing: the same
    obligor's drawn loan, which is not exempt, is floored to the sovereign weight,
    so the 20% on the trade item is the carve-out's doing rather than a floor that
    would not have bound anyway.

    Arrange: the Basel 3.1 ``branch_limbs`` results.
    Act:     select the trade-exempt row and its obligor's floor-bound sibling.
    Assert:  the exempt row is a short-term trade contingent at the Table 5A 20%;
             the sibling is floored at the Art. 114(2) CQS 4 100%.
    """
    # Arrange
    df = results_df(CORPUS[BRANCH_LIMBS], "B31")

    # Act
    exempt = _rows_on(df, SA_RISK_WEIGHT_BRANCH_REASON, SovereignFloorReason.TRADE_EXEMPT.value)
    assert exempt.height == 1, f"expected one trade-exempt row, got {exempt.height}"
    obligor = exempt["counterparty_reference"][0]
    sibling = _rows_on(df, SA_RISK_WEIGHT_BRANCH_REASON, SovereignFloorReason.FLOOR_BOUND.value)
    sibling = sibling.filter(pl.col("counterparty_reference") == obligor)

    # Assert
    row = exempt.row(0, named=True)
    assert row["exposure_type"] == "contingent", "Art. 121(6)(b) exempts a contingent item"
    assert row["is_short_term_trade_lc"] is True
    assert row["original_maturity_years"] < 1.0, "Art. 121(6)(b): original maturity < 1 year"
    assert row["risk_weight"] == pytest.approx(SCRA_GRADE_A_SHORT_TERM_TRADE_RW, abs=RATE_TOLERANCE)
    assert sibling.height == 1, "the exempt item's obligor has no floor-bound drawn leg"
    assert sibling["risk_weight"][0] == pytest.approx(SOVEREIGN_CQS_4_RW, abs=RATE_TOLERANCE)


@pytest.mark.parametrize(
    ("limb", "expected_rw"),
    (
        (SovereignFloorReason.FLOOR_BOUND.value, SOVEREIGN_CQS_4_RW),
        (SovereignFloorReason.FLOOR_NOT_BINDING.value, SCRA_GRADE_A_RW),
    ),
)
def test_the_sovereign_floor_legs_carry_the_weight_their_limb_names(
    limb: str, expected_rw: float
) -> None:
    """A Grade A bank is floored where its sovereign is CQS 4, and not where it is CQS 1.

    Both legs are determinately foreign-currency (sterling against a populated
    ``local_currency``) and both carry SCRA Grade A, whose Table 5 weight is 40%:
    the CQS 4 sovereign's 100% exceeds it and binds, the CQS 1 sovereign's 0% does
    not. A null SCRA grade reads as Grade C (150%), which no Art. 114(2) weight
    exceeds, so a floor-bound leg is only constructible on Grade A or B.

    Arrange: the Basel 3.1 ``branch_limbs`` results.
    Act:     select the rows on ``limb``.
    Assert:  exactly one, an institution drawn loan, at ``expected_rw``.
    """
    # Arrange
    df = results_df(CORPUS[BRANCH_LIMBS], "B31")

    # Act
    rows = _rows_on(df, SA_RISK_WEIGHT_BRANCH_REASON, limb).filter(
        pl.col("exposure_type") == "loan"
    )

    # Assert
    assert rows.height == 1, f"expected one drawn loan on {limb}, got {rows.height}"
    assert rows["exposure_class"][0] == "institution"
    assert rows["risk_weight"][0] == pytest.approx(expected_rw, abs=RATE_TOLERANCE)


@pytest.mark.parametrize("regime", CENSUS_REGIMES)
def test_the_subordinated_purchased_receivable_takes_the_subtype_lgd(regime: str) -> None:
    """Art. 160(2)(b) PD and Art. 161(1)(f) LGD, in both regimes, on the IRB approach
    each regime gives it.

    100% is the subtype's own rate. The seniority fallback for the same
    subordinated row is the Art. 161(1)(b) 75%, so a dispatch that fell through to
    seniority would fail here rather than pass on an equal number.

    The approach differs by regime (P1.348). The corpus grants F-IRB and A-IRB
    (``create_full_irb_model_permissions``) and the row carries no LGD. CRR: an
    A-IRB firm that cannot decompose its EL applies the Art. 161(1)(f) value (CRR
    Art. 161(2)), so the derived-PD row takes the A-IRB rung. Basel 3.1: the obligor
    carries no revenue and no total assets, so it is treated as a large corporate and
    PS1/26 Art. 147A(1)(e) removes A-IRB whatever its LGD, leaving F-IRB. Before
    P1.348 the CRR row sat on F-IRB at the same PD, LGD and maturity (5 years), so
    only its reported approach moved, not its RWA (11,265,420.00, measured).

    Arrange: the ``branch_limbs`` results under ``regime``.
    Act:     select the rows on ``supervisory_subtype``.
    Assert:  exactly one corporate row, on ``EXPECTED_SUBTYPE_APPROACH[regime]``, at
             PD = EL and LGD = 100%.
    """
    # Arrange
    df = results_df(CORPUS[BRANCH_LIMBS], regime)

    # Act
    rows = _rows_on(df, IRB_LGD_BRANCH_REASON, IrbLgdReason.SUPERVISORY_SUBTYPE.value)

    # Assert
    assert rows.height == 1, f"expected one supervisory_subtype row, got {rows.height}"
    row = rows.row(0, named=True)
    assert row["approach_applied"] == EXPECTED_SUBTYPE_APPROACH[regime]
    assert row["exposure_class"] == "corporate"
    assert row["pd"] == pytest.approx(SUBORDINATED_POOL_EL_ESTIMATE, abs=RATE_TOLERANCE)
    assert row["lgd"] == pytest.approx(SUBORDINATED_PURCHASED_RECEIVABLES_LGD, abs=RATE_TOLERANCE)


@pytest.mark.parametrize("regime", CENSUS_REGIMES)
def test_the_sft_leg_reaches_a_irb_on_its_modelled_lgd(regime: str) -> None:
    """The synthetic CCR row is priced A-IRB on the ``ccr_modelled_lgd`` carrier.

    30% differs from every supervisory rate the row could otherwise take (45% /
    40% senior, 75% subordinated), so a row that fell back to F-IRB or to the
    senior-unsecured default cannot pass.

    Arrange: the ``branch_limbs`` results under ``regime``.
    Act:     select the rows on ``ccr_modelled``.
    Assert:  exactly one CCR netting-set row, A-IRB, at the modelled LGD.
    """
    # Arrange
    df = results_df(CORPUS[BRANCH_LIMBS], regime)

    # Act
    rows = _rows_on(df, IRB_LGD_BRANCH_REASON, IrbLgdReason.CCR_MODELLED.value)

    # Assert
    assert rows.height == 1, f"expected one ccr_modelled row, got {rows.height}"
    row = rows.row(0, named=True)
    assert row["exposure_type"] == "ccr_netting_set"
    assert row["approach_applied"] == "advanced_irb"
    assert row["lgd"] == pytest.approx(SFT_MODELLED_LGD, abs=RATE_TOLERANCE)


@pytest.mark.parametrize("regime", CENSUS_REGIMES)
def test_the_a_irb_ccr_leg_is_reported_on_the_irb_template_only(regime: str) -> None:
    """Each leg's exposure value is published on exactly one of C 07.00 and C 08.01.

    Annex II scopes the two by APPROACH, and counterparty credit risk follows its
    exposure: C 07.00 / OF 07.00 holds "each SA exposure" (CRR and PS1/26 Annex II
    para 46, CCR included under para 49), while the IRB templates cover
    "counterparty credit risk in the banking book" and "in the trading book" of the
    IRB book (PS1/26 Annex II para 72). So the A-IRB repo belongs on C 08.01 alone.
    C 07.00 used to admit every CCR row by ``risk_type`` whatever its approach, so
    the first IRB-treated CCR leg in any census portfolio was published on both —
    the latent defect ``docs/plans/c07-ccr-derivatives.md`` recorded as D7, which
    no fixture could reach until this one.

    Arrange: the ``branch_limbs`` results and COREP bundle under ``regime``.
    Act:     total the exposure value of the class sheets of each template.
    Assert:  C 07.00 carries exactly the standardised legs' exposure value and
             C 08.01 exactly the IRB legs', so the two together carry the
             portfolio's exposure value once.
    """
    # Arrange
    portfolio = CORPUS[BRANCH_LIMBS]
    df = results_df(portfolio, regime)
    bundle = corep_bundle(portfolio, regime)
    is_irb = pl.col("approach_applied").is_in(["foundation_irb", "advanced_irb", "slotting"])
    sa_ead = float(df.filter(~is_irb)["ead_final"].sum())
    irb_ead = float(df.filter(is_irb)["ead_final"].sum())
    assert _rows_on(df, IRB_LGD_BRANCH_REASON, IrbLgdReason.CCR_MODELLED.value).height == 1, (
        "the portfolio holds no A-IRB CCR leg, so this test would prove nothing"
    )

    # Act
    c07 = sum(
        _total_cell(sheet, C07_EXPOSURE_VALUE)
        for sheet in c07_class_sheets(bundle.c07_00 or {}).values()
    )
    c08 = sum(
        _total_cell(sheet, C08_EXPOSURE_VALUE)
        for sheet in c08_class_sheets(bundle.c08_01 or {}).values()
    )

    # Assert
    assert c07 == pytest.approx(sa_ead, abs=MONEY_TOLERANCE), (
        f"C 07.00 publishes {c07:,.2f} of exposure value against {sa_ead:,.2f} of "
        f"standardised legs under {regime}"
    )
    assert c08 == pytest.approx(irb_ead, abs=MONEY_TOLERANCE), (
        f"C 08.01 publishes {c08:,.2f} of exposure value against {irb_ead:,.2f} of "
        f"IRB legs under {regime}"
    )


@pytest.mark.parametrize("regime", CENSUS_REGIMES)
def test_the_a_irb_ccr_leg_is_not_in_the_c09_01_geographical_breakdown(regime: str) -> None:
    """C 09.01 breaks down the standardised book only, so the A-IRB repo is on no sheet.

    C 09.01 / OF 09.01 is the geographical breakdown of SA exposures, and it reads
    the same ``c07_population`` union of the origin and post bases as C 07.00
    (``both_bases=True``), so the same IRB-origin exclusion governs it. The repo is
    unguaranteed here, so neither basis carries it. Measured before P1.341: the GB
    corporate's A-IRB repo opened a GB
    sheet carrying 5,000,000 on row 0170 col 0010 and lifted the TOTAL sheet's
    total original exposure from 5,500,000 to 10,500,000, in both regimes.

    Arrange: the ``branch_limbs`` results and COREP bundle under ``regime``.
    Act:     read C 09.01's country sheet keys and its TOTAL row 0170 col 0010.
    Assert:  the country sheets are exactly the standardised legs' obligor
             countries, and the total is exactly their pre-CCF original exposure
             (drawn loans' drawn amount plus the contingent's nominal).
    """
    # Arrange
    portfolio = CORPUS[BRANCH_LIMBS]
    df = results_df(portfolio, regime)
    bundle = corep_bundle(portfolio, regime)
    is_irb = pl.col("approach_applied").is_in(["foundation_irb", "advanced_irb", "slotting"])
    sa_legs = df.filter(~is_irb)
    sa_countries = set(sa_legs["cp_country_code"].to_list())
    irb_ccr_countries = set(
        _rows_on(df, IRB_LGD_BRANCH_REASON, IrbLgdReason.CCR_MODELLED.value)["cp_country_code"]
    )
    assert irb_ccr_countries and not irb_ccr_countries & sa_countries, (
        "the A-IRB repo's obligor country also holds a standardised leg, so its sheet "
        "would exist anyway and this test could not see the repo on it"
    )
    if set(sa_legs["exposure_type"].to_list()) != {"loan", "contingent"}:
        pytest.fail("the standardised legs are not drawn loans and contingents")
    loans = sa_legs.filter(pl.col("exposure_type") == "loan")
    contingents = sa_legs.filter(pl.col("exposure_type") == "contingent")
    expected_total = float(loans["drawn_amount"].sum()) + float(contingents["nominal_amount"].sum())

    # Act
    sheets = bundle.c09_01 or {}
    country_sheets = set(sheets) - {C09_01_TOTAL_SHEET}
    total = (
        _total_cell(sheets[C09_01_TOTAL_SHEET], C09_01_ORIGINAL_EXPOSURE, row_ref=C09_01_TOTAL_ROW)
        if C09_01_TOTAL_SHEET in sheets
        else None
    )

    # Assert
    assert country_sheets == sa_countries, (
        f"C 09.01 country sheets {sorted(country_sheets)} against standardised-leg "
        f"countries {sorted(sa_countries)} under {regime}"
    )
    assert total == pytest.approx(expected_total, abs=MONEY_TOLERANCE), (
        f"C 09.01 TOTAL row {C09_01_TOTAL_ROW} states {total} of original exposure against "
        f"{expected_total:,.2f} of standardised legs under {regime}"
    )


@pytest.mark.parametrize("regime", CENSUS_REGIMES)
def test_the_sa_guaranteed_part_of_the_a_irb_repo_is_on_the_guarantors_c07_sheet(
    regime: str,
) -> None:
    """The SA-substituted part of an IRB-origin repo is reported on C 07.00, and only it.

    C 07.00 excludes an IRB-treated CCR row by its ORIGIN approach (P1.341). Under
    Art. 235 the part of an exposure covered by an SA protection provider is treated
    under SA, so its exposure value belongs on the guarantor's C 07.00 sheet, while
    the uncovered remainder stays an IRB exposure reported on C 08.01. The shape is
    production-reachable: the engine allocates a counterparty-level guarantee over
    every exposure of the counterparty, the synthetic ``ccr__`` row included. A
    "drop IRB-origin CCR rows everywhere" variant passed every other guard while
    losing the covered part's 2,500,000 from row 0090; keying the exclusion on the
    POST approach instead reopened the obligor's corporate sheet with the covered
    part's 2,500,000 as original exposure (row 0010 col 0010, both regimes).

    Arrange: ``branch_limbs`` with ``REPO_OBLIGOR_GUARANTEE`` on the repo's obligor,
             run through ``PipelineOrchestrator`` and the COREP generator; no
             standardised leg of the obligor's class, so that sheet has no reason
             to exist.
    Act:     read C 07.00 row 0090 col 0200 on every sheet, and the sheet keys.
    Assert:  the only SFT exposure value is the covered part's, on the guarantor's
             class sheet, and the obligor's class sheet is not emitted.
    """
    # Arrange
    df, bundle = _guaranteed_repo_run(regime)
    irb_origin_sft = (pl.col("risk_type") == "CCR_SFT") & pl.col("reporting_approach_origin").is_in(
        IRB_ORIGINS
    )
    covered = df.filter(irb_origin_sft & (pl.col("reporting_approach") == "standardised"))
    remainder = df.filter(irb_origin_sft & pl.col("reporting_approach").is_in(IRB_ORIGINS))
    if covered.height != 1 or remainder.height != 1:
        pytest.fail(
            "the guarantee did not split the A-IRB repo into one part substituted onto SA "
            f"and one IRB remainder ({covered.height} / {remainder.height}): nothing to pin"
        )
    guarantor_class = covered["reporting_class"][0]
    obligor_class = covered["reporting_class_origin"][0]
    if guarantor_class == obligor_class:
        pytest.fail(f"guarantor and obligor share the {guarantor_class} sheet: cannot tell")
    standardised_on_obligor_sheet = df.filter(
        (
            (pl.col("reporting_class_origin") == obligor_class)
            & ~pl.col("reporting_approach_origin").is_in(IRB_ORIGINS)
        )
        | (
            (pl.col("reporting_class") == obligor_class)
            & ~pl.col("reporting_approach").is_in(IRB_ORIGINS)
        )
    )
    if standardised_on_obligor_sheet.height:
        pytest.fail(
            f"a standardised leg also sits on the {obligor_class} sheet, so it exists anyway "
            "and this test could not see the repo on it"
        )

    # Act
    sheets = c07_class_sheets(bundle.c07_00 or {})
    sft_exposure_value = {
        key: value
        for key, sheet in sheets.items()
        if (value := _total_cell(sheet, C07_EXPOSURE_VALUE, row_ref=C07_SFT_ROW))
    }

    # Assert
    assert sft_exposure_value == pytest.approx(
        {guarantor_class: float(covered["ead_final"][0])}, abs=MONEY_TOLERANCE
    ), (
        f"C 07.00 row {C07_SFT_ROW} exposure value by sheet is {sft_exposure_value} under "
        f"{regime}; expected the covered part's {covered['ead_final'][0]:,.2f} on "
        f"{guarantor_class} only"
    )
    assert obligor_class not in sheets, (
        f"C 07.00 emits the obligor's {obligor_class} sheet under {regime}, which only the "
        f"IRB-origin repo can have opened: {sorted(sheets)}"
    )


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


@cache
def _guaranteed_repo_run(regime: str) -> tuple[pl.DataFrame, COREPTemplateBundle]:
    """``branch_limbs`` with a counterparty-level guarantee on the A-IRB repo's obligor.

    ``ExposureSpec`` attaches a guarantee to the leg's LOAN; it is retargeted to the
    obligor (``beneficiary_type`` "counterparty") so the engine spreads it over the
    synthetic ``ccr__`` row as well, through ``tests/robustness/harness.with_columns``
    — the re-sealing injection, which carries the SFT book across. Memoised per
    regime, like the corpus runs.
    """
    specs = list(CORPUS[BRANCH_LIMBS])
    repo_leg = specs[REPO_LEG_INDEX]
    if repo_leg.sft_notional <= 0.0:
        pytest.fail(f"BRANCH_LIMBS[{REPO_LEG_INDEX}] holds no repo: nothing to guarantee")
    specs[REPO_LEG_INDEX] = dataclasses.replace(
        repo_leg,
        guarantee_amount=REPO_OBLIGOR_GUARANTEE,
        guarantor_entity_type="sovereign",
        guarantor_cqs=1,
    )
    raw = with_columns(
        build_bundle(tuple(specs)),
        "guarantees",
        pl.lit("counterparty").alias("beneficiary_type"),
        pl.lit(f"CP{REPO_LEG_INDEX:03d}").alias("beneficiary_reference"),
    )
    result = PipelineOrchestrator().run_with_data(raw, config_for(regime))
    framework, _reporting_date = REGIMES[regime]
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework=framework, output_floor_summary=result.output_floor_summary
    )
    return result.results.collect(), corep


def _total_cell(sheet: pl.DataFrame, column: str, *, row_ref: str = "0010") -> float:
    """``row_ref`` (default row 0010, "Total exposures") of one sheet; unpublished reads zero."""
    row = sheet.filter(pl.col("row_ref") == row_ref)
    if row.height == 0 or column not in row.columns:
        return 0.0
    value = row[column][0]
    return float(value) if value is not None else 0.0


def _rows_on(df: pl.DataFrame, column: str, reason: str) -> pl.DataFrame:
    """The rows whose ``column`` names ``reason``; none when the column is absent.

    A portfolio that never reaches an instrumented stage emits no reason column at
    all, which is "no row took the limb", not an error.
    """
    if column not in df.columns:
        return df.clear()
    return df.filter(pl.col(column).cast(pl.String) == reason)
