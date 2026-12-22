"""
What the input states about a loan reaches the template cell that reports it.

Each test here prices a small book from input rows and reads one group of regulatory
template cells. The pipeline review of 2026-12-21 found cells that were empty, or held a
figure that belonged elsewhere, while every template test passed: those tests hand the
generator a frame that carries the column the cell reads, and the pipeline never seals
that column. Only a run that starts from input rows can see the difference.

References:
- CRR Annex II / PS1/26 Annex II: C 07.00, C 08.01, C 08.07, C 09.01, C 09.02
- PS1/26 Annex XXII: UKB CR6, UKB CR6-A
- docs/development/escape-log.md (2026-12-22)
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.validation import validate_bundle_values
from rwa_calc.reporting import COREPGenerator, Pillar3Generator
from rwa_calc.reporting.evidence import ReportingEvidence
from tests.fixtures.one_table import bundle_with_table, input_frame
from tests.fixtures.small_book import (
    BookResult,
    Regime,
    collateral,
    counterparty,
    external_rating,
    foundation_permissions,
    internal_rating,
    loan,
    run_book,
)

FRAMEWORK: dict[str, str] = {"CRR": "CRR", "B31": "BASEL_3_1"}
REGIMES: tuple[Regime, ...] = ("CRR", "B31")
MILLION = 1_000_000.0


# =============================================================================
# The rating a corporate has
# =============================================================================


def test_only_a_corporate_with_no_rating_is_reported_as_unrated() -> None:
    """OF 08.01 row 0190: "where a credit assessment by a nominated ECAI is not available"."""
    book = run_book(
        "B31",
        counterparties=[counterparty("RATED"), counterparty("UNRATED")],
        ratings=[
            internal_rating("RATED", pd=0.01),
            external_rating("RATED", cqs=3),
            internal_rating("UNRATED", pd=0.01),
        ],
        loans=[loan("R", "RATED", MILLION), loan("U", "UNRATED", 3 * MILLION)],
    )

    corporates = _irb_corporates(_corep("B31", book))

    assert _row(corporates, "0010")["0110"] == pytest.approx(4 * MILLION)
    assert _row(corporates, "0190")["0110"] == pytest.approx(3 * MILLION)


# =============================================================================
# Provisions and other value adjustments
# =============================================================================

SPECIFIC, GENERAL = 30_000.0, 10_000.0
AVA, OTHER_REDUCTION = 700.0, 300.0


@pytest.fixture(scope="module", params=REGIMES)
def provisioned(request: pytest.FixtureRequest) -> tuple[Regime, BookResult]:
    """One SA loan and one F-IRB loan, each with a specific and a general provision."""
    reductions = {"ava_amount": AVA, "other_own_funds_reductions": OTHER_REDUCTION}
    book = run_book(
        request.param,
        counterparties=[counterparty("S"), counterparty("I")],
        ratings=[external_rating("S", cqs=3), internal_rating("I", pd=0.01)],
        loans=[loan(name, name, MILLION, **reductions) for name in ("S", "I")],
        provisions=[
            _provision(name, kind, amount)
            for name in ("S", "I")
            for kind, amount in (("scra", SPECIFIC), ("gcra", GENERAL))
        ],
    )
    return request.param, book


def test_provisions_split_into_general_and_specific_by_country(
    provisioned: tuple[Regime, BookResult],
) -> None:
    """C 09.01 and C 09.02 show the provisions the input states, by type."""
    regime, book = provisioned
    corep = _corep(regime, book)
    for template in (corep.c09_01, corep.c09_02):
        total = _total(template["GB"])
        assert (total["0050"], total["0055"]) == pytest.approx((GENERAL, SPECIFIC))


def test_other_own_funds_reductions_have_their_own_column(
    provisioned: tuple[Regime, BookResult],
) -> None:
    """C 09.01 column 0061 shows the additional value adjustments of the SA loan."""
    regime, book = provisioned
    total = _total(_corep(regime, book).c09_01["GB"])
    assert total["0061"] == pytest.approx(AVA + OTHER_REDUCTION)


def test_irb_value_adjustments_include_the_own_funds_reductions(
    provisioned: tuple[Regime, BookResult],
) -> None:
    """C 08.01 column 0290 (a deduction) and CR6 column m report the same amount."""
    regime, book = provisioned
    expected = SPECIFIC + GENERAL + AVA + OTHER_REDUCTION
    corep = _corep(regime, book)
    pillar3 = Pillar3Generator().generate_from_lazyframe(
        book.results.lazy(), framework=FRAMEWORK[regime]
    )

    assert _row(_irb_corporates(corep), "0010")["0290"] == pytest.approx(-expected)
    assert _total(pillar3.cr6["corporate"])["m"] == pytest.approx(expected)


# =============================================================================
# The volatility adjustment on the security lent
# =============================================================================


@pytest.mark.parametrize("regime", REGIMES)
@pytest.mark.parametrize("cash_received", [0.0, 600_000.0, 1_020_000.0, 2_000_000.0])
def test_the_haircut_on_a_security_lent_is_in_the_fully_adjusted_value(
    regime: Regime, cash_received: float
) -> None:
    """C 07.00 column 0120 is E x HE, and 0150 ties to the exposure value.

    A step 2 corporate bond with four years to run takes 6% at ten days (CRR and
    PS1/26 Art. 224(1) Table 1), and sqrt(5/10) of it over the five days of a repo.
    """
    terms = {
        "is_sft": True,
        "exposure_collateral_type": "corp_bond",
        "exposure_security_cqs": 2,
        "exposure_security_residual_maturity_years": 4.0,
    }
    pledged = (
        [collateral("L", "cash", cash_received, is_eligible_financial_collateral=True)]
        if cash_received
        else []
    )
    book = run_book(
        regime,
        irb=False,
        counterparties=[counterparty("O")],
        ratings=[external_rating("O", cqs=3)],
        loans=[loan("L", "O", MILLION, **terms)],
        **({"collateral": pledged} if pledged else {}),
    )
    cells = _row(_corep(regime, book).c07_00["corporate"], "0010")
    haircut = MILLION * 0.06 * math.sqrt(5 / 10)

    assert cells["0120"] == pytest.approx(haircut)
    assert cells["0150"] == pytest.approx(max(MILLION + haircut - cash_received, 0.0))
    assert cells["0200"] == pytest.approx(cells["0150"])


# =============================================================================
# Life insurance pledged to a foundation IRB loan
# =============================================================================

POLICY = 400_000.0


@pytest.mark.parametrize("regime", REGIMES)
def test_life_insurance_on_a_foundation_irb_loan_is_other_funded_protection(
    regime: Regime,
) -> None:
    """The policy moves the LGD and is reported in C 08.01 column 0172 alone.

    Art. 232(2)(b) gives the covered part an LGD of 40%, so nothing leaves for the
    insurer: column 0060 is for protection that substitutes the obligor.
    """
    book = run_book(
        regime,
        counterparties=[counterparty("O"), counterparty("P")],
        ratings=[internal_rating("O", pd=0.01), internal_rating("P", pd=0.01)],
        loans=[loan("L", "O", MILLION), loan("PLAIN", "P", MILLION)],
        collateral=[collateral("L", "life_insurance", POLICY)],
    )
    senior = book.row("PLAIN")["lgd_floored"]
    blended = (0.40 * POLICY + senior * (MILLION - POLICY)) / MILLION
    cells = _row(_irb_corporates(_corep(regime, book)), "0010")

    assert book.row("L")["lgd_floored"] == pytest.approx(blended)
    assert "CRM014" not in book.codes
    assert cells["0172"] == pytest.approx(POLICY)
    assert not cells["0060"]


@pytest.mark.parametrize("regime", REGIMES)
@pytest.mark.parametrize(
    ("protection", "arrives_in"),
    [
        (
            {"collateral_type": "life_insurance", "insurer_risk_weight": 0.5},
            "corporate",
        ),
        (
            {
                "collateral_type": "cash",
                "is_eligible_financial_collateral": True,
                "issuer_type": "institution",
                "issuer_cqs": 2,
                "held_by_counterparty_reference": "BANK",
            },
            "institution",
        ),
    ],
    ids=["life_insurance", "deposit_with_another_bank"],
)
@pytest.mark.parametrize("obligor", ["corporate", "institution"])
def test_other_funded_protection_leaves_one_class_and_arrives_in_another(
    regime: Regime, protection: dict[str, Any], arrives_in: str, obligor: str
) -> None:
    """C 07.00: the covered part leaves the obligor's class (column 0090) and arrives in
    the class of the insurer, or of the bank that holds the deposit (column 0100)."""
    terms = dict(protection)
    book = run_book(
        regime,
        irb=False,
        counterparties=[counterparty("O", obligor), counterparty("BANK", "institution")],
        ratings=[external_rating("O", cqs=4), external_rating("BANK", cqs=2)],
        loans=[loan("L", "O", MILLION)],
        collateral=[collateral("L", terms.pop("collateral_type"), POLICY, **terms)],
    )
    sheets = _corep(regime, book).c07_00

    assert _row(sheets[obligor], "0010")["0080"] == pytest.approx(-POLICY)
    assert _row(sheets[obligor], "0010")["0090"] == pytest.approx(-POLICY)
    for row in ("0010", "0070"):  # the class total, and its on-balance-sheet part
        assert _row(sheets[arrives_in], row)["0100"] == pytest.approx(POLICY)
    whole = _row(sheets["total"], "0010")
    assert whole["0110"] == pytest.approx(MILLION)


# =============================================================================
# Why a firm with an IRB permission still uses the Standardised Approach
# =============================================================================

#: Legal basis on the permission -> (exposure, OF 08.07 RWEA column).
REASONS: dict[str, tuple[float, str]] = {
    "art_150_1_e": (110_000.0, "0070"),
    "art_150_1_k_i": (120_000.0, "0080"),
    "art_150_1_k_ii": (130_000.0, "0090"),
    "art_150_1_k_iii": (140_000.0, "0100"),
    "art_150_1_l_i": (150_000.0, "0110"),
    "art_150_1_l_ii": (160_000.0, "0120"),
    "art_148_rollout": (170_000.0, "0130"),
}
#: A loan whose own flag puts it under the roll-out plan, and one with no reason.
FLAGGED, UNEXPLAINED, ON_IRB = 180_000.0, 190_000.0, 500_000.0
PERMANENT = sum(amount for reason, (amount, _) in REASONS.items() if "150" in reason)
ROLLOUT = REASONS["art_148_rollout"][0] + FLAGGED


@pytest.fixture(scope="module")
def mixed_scope() -> dict[Regime, BookResult]:
    """One unrated corporate per reason for using the Standardised Approach."""
    return {regime: _mixed_scope_book(regime) for regime in REGIMES}


def _mixed_scope_book(regime: Regime) -> BookResult:
    names = [*REASONS, "flagged", "unexplained", "irb"]
    return run_book(
        regime,
        counterparties=[counterparty(name) for name in names],
        ratings=[
            *(internal_rating(reason, pd=0.01, model_id=reason) for reason in REASONS),
            internal_rating("irb", pd=0.01),
        ],
        loans=[
            *(loan(reason, reason, amount) for reason, (amount, _) in REASONS.items()),
            loan("flagged", "flagged", FLAGGED, is_under_irb_rollout=True),
            loan("unexplained", "unexplained", UNEXPLAINED),
            loan("irb", "irb", ON_IRB),
        ],
        permissions=[
            *foundation_permissions(),
            *(
                {
                    "model_id": reason,
                    "exposure_class": "corporate",
                    "approach": "standardised",
                    "ppu_reason": reason,
                }
                for reason in REASONS
            ),
        ],
    )


def test_the_reasons_are_accepted_as_input() -> None:
    """The input check knows every reason the templates have a column for."""
    rows = [
        {
            "model_id": reason,
            "exposure_class": "corporate",
            "approach": "standardised",
            "ppu_reason": reason,
        }
        for reason in REASONS
    ]
    bundle = bundle_with_table("model_permissions", input_frame("model_permissions", rows))
    assert not [e.message for e in validate_bundle_values(bundle) if e.field_name == "ppu_reason"]


@pytest.mark.parametrize("regime", REGIMES)
def test_a_loan_under_a_roll_out_plan_is_one_on_both_templates(
    mixed_scope: dict[Regime, BookResult], regime: Regime
) -> None:
    """C 07.00 rows 0050 / 0060 and C 08.07 columns 0030 / 0040 agree, whichever
    input column put the loan under the plan."""
    corep = _corep(regime, mixed_scope[regime], irb_permission=True)
    whole = PERMANENT + ROLLOUT + UNEXPLAINED + ON_IRB
    scope = _total(corep.c08_07)

    sheet = corep.c07_00["corporate"]
    assert _row(sheet, "0050")["0010"] == pytest.approx(PERMANENT)
    assert _row(sheet, "0060")["0010"] == pytest.approx(ROLLOUT)
    assert scope["0020"] == pytest.approx(whole)
    assert scope["0040"] == pytest.approx(ROLLOUT / whole)
    assert scope["0030"] == pytest.approx((PERMANENT + UNEXPLAINED) / whole)


@pytest.mark.parametrize("regime", REGIMES)
def test_the_disclosure_splits_the_same_way(
    mixed_scope: dict[Regime, BookResult], regime: Regime
) -> None:
    """CR6-A columns c, d and e are C 08.07 columns 0030, 0050 and 0040 in percent."""
    book = mixed_scope[regime]
    scope = _total(_corep(regime, book, irb_permission=True).c08_07)
    cr6a = (
        Pillar3Generator()
        .generate_from_lazyframe(book.results.lazy(), framework=FRAMEWORK[regime])
        .cr6a
    )
    total = _total(cr6a)

    assert (total["c"], total["d"], total["e"]) == pytest.approx(
        (scope["0030"] * 100, scope["0050"] * 100, scope["0040"] * 100)
    )
    assert total["e"] > 0


def test_the_sa_capital_is_split_by_the_permission_that_allows_it(
    mixed_scope: dict[Regime, BookResult],
) -> None:
    """OF 08.07 columns 0070-0130 each hold the loans of one legal basis, and only a
    loan with no stated basis is left in 0140."""
    book = mixed_scope["B31"]
    scope = _total(_corep("B31", book, irb_permission=True).c08_07)

    for reason, (_, column) in REASONS.items():
        flagged = book.row("flagged")["rwa_pre_floor"] if column == "0130" else 0.0
        assert scope[column] == pytest.approx(book.row(reason)["rwa_pre_floor"] + flagged)
    assert scope["0140"] == pytest.approx(book.row("unexplained")["rwa_pre_floor"])
    split = sum(scope[f"{ref:04d}"] for ref in range(70, 151, 10))
    assert split == pytest.approx(scope["0060"])


def test_two_inputs_that_contradict_each_other_are_reported() -> None:
    """A roll-out flag under a permanent-partial-use permission: the return says which
    of the two it followed."""
    book = run_book(
        "B31",
        counterparties=[counterparty("O")],
        ratings=[internal_rating("O", pd=0.01, model_id="PPU")],
        loans=[loan("L", "O", MILLION, is_under_irb_rollout=True)],
        permissions=[
            {
                "model_id": "PPU",
                "exposure_class": "corporate",
                "approach": "standardised",
                "ppu_reason": "art_150_1_e",
            }
        ],
    )
    corep = _corep("B31", book, irb_permission=True)

    (message,) = [e for e in corep.errors if "is_under_irb_rollout" in e]
    assert "1 exposure row(s)" in message
    assert _row(corep.c07_00["corporate"], "0050")["0010"] == pytest.approx(MILLION)


def test_a_missing_scope_of_use_template_is_explained(
    mixed_scope: dict[Regime, BookResult],
) -> None:
    """OF 08.07 needs the firm's statement that it has an IRB permission; without one
    the return says what to supply. A firm that states it has none is left alone."""
    book = mixed_scope["B31"]
    unstated = _corep("B31", book)
    without = _corep("B31", book, irb_permission=False)

    assert unstated.c08_07 is None
    assert [e for e in unstated.errors if e.startswith("OF 08.07") and "irb_permission" in e]
    assert without.c08_07 is None
    assert not [e for e in without.errors if e.startswith("OF 08.07")]


# =============================================================================
# Helpers
# =============================================================================


def _corep(regime: Regime, book: BookResult, *, irb_permission: bool | None = None) -> Any:
    evidence = None
    if irb_permission is not None:
        evidence = ReportingEvidence(
            reference_date=date(2027, 6, 30),
            previous_submission=date(2027, 3, 31),
            entity="E",
            basis="individual",
            effective_from=date(2027, 1, 1),
            effective_to=date(2027, 12, 31),
            source="test",
            approved_by="test",
            irb_permission=irb_permission,
            geography_required=False,
            ecai_mapping=False,
            annual_backtest_due=False,
        )
    return COREPGenerator().generate_from_lazyframe(
        book.results.lazy(), framework=FRAMEWORK[regime], reporting_evidence=evidence
    )


def _provision(loan_reference: str, kind: str, amount: float) -> dict[str, Any]:
    return {
        "provision_reference": f"P-{loan_reference}-{kind}",
        "beneficiary_type": "loan",
        "beneficiary_reference": loan_reference,
        "amount": amount,
        "currency": "GBP",
        "provision_type": kind,
    }


def _irb_corporates(corep: Any) -> pl.DataFrame:
    """The one C 08.01 sheet that is not a total: Basel 3.1 splits large corporates."""
    (sheet,) = (key for key in corep.c08_01 if not key.startswith("total"))
    return corep.c08_01[sheet]


def _row(frame: pl.DataFrame, ref: str) -> dict[str, Any]:
    return frame.row(by_predicate=pl.col("row_ref") == ref, named=True)


def _total(frame: pl.DataFrame) -> dict[str, Any]:
    (row,) = frame.filter(pl.col("row_name").str.to_lowercase().str.contains("^total")).to_dicts()
    return row
