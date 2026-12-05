"""Independent OF07/OF09 cases for linked commercial lending structures.

PRA2026/1 SA Arts. 111(1), 120 Table 3, 122, 123/123A; CRM Arts. 193(2),
233(1), 234(1) and 235(1)-(2); Annex II §§3.2.5 and 3.4.1. The loan
figures and legal terms are synthetic. Each raw bundle represents what the
reporting lender actually owns and knows at the reference date.
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.conformance.test_pra001_complex_guarantees import _fact
from tests.fixtures.raw_bundle import make_raw_bundle

_DATE = date(2027, 3, 31)
_START = date(2025, 1, 1)
_END = date(2030, 1, 1)
_SA = "OF07.00.01.01"
_GEO = "OF09.01.01.01"
_TOTAL = "0001"
_CORPORATE = "0008"
_BANK = "0007"


def _party(ref: str, country: str, *, retail: bool = False) -> dict[str, object]:
    return {
        "counterparty_reference": ref,
        "entity_type": "corporate",
        "country_code": country,
        "annual_revenue": 2_000_000.0 if retail else 150_000_000.0,
        "is_managed_as_retail": retail,
    }


def _loan(ref: str, obligor: str, drawn: float) -> dict[str, object]:
    return {
        "loan_reference": ref,
        "counterparty_reference": obligor,
        "currency": "GBP",
        "drawn_amount": drawn,
        "product_type": "term_loan",
        "value_date": _START,
        "maturity_date": _END,
        "due_diligence_performed": True,
    }


def _filing(
    raw: RawDataBundle, *, period: date = _DATE
) -> tuple[pl.DataFrame, pl.DataFrame, set[str]]:
    result = PipelineOrchestrator().run_with_data(
        raw,
        CalculationConfig.basel_3_1(
            reporting_date=period,
            permission_mode=PermissionMode.STANDARDISED,
            enforce_retail_granularity=False,
        ),
    )
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    header = ReturnHeader("5493001KJTIIGC8Y1R12", period, "PRA001")
    facts = build_canonical_return(corep, header).canonical.facts
    return result.results.collect(), facts, {finding.code for finding in result.errors}


def test_approved_group_merger_changes_snapshot_class_not_original_country() -> None:
    """Use an effective snapshot of upstream relationships, not historical union."""
    parties = pl.DataFrame(
        [_party("A", "GB", retail=True), _party("B", "FR", retail=True)]
        + [_party("OLD", "GB"), _party("NEW", "GB"), _party("ACQUIRED", "FR")]
    )
    loans = pl.DataFrame([_loan("L-A", "A", 440_000), _loan("L-B", "B", 460_000)])
    before = [("OLD", "A"), ("ACQUIRED", "B")]
    # A is no longer a child of OLD. After closing, B still has an
    # intermediate parent; both borrowers must roll up to the new group.
    after = [("NEW", "A"), ("NEW", "ACQUIRED"), ("ACQUIRED", "B")]
    # Repeat the original snapshot after running the new one to exclude
    # leaking the latest group into an earlier reference date.
    for links, period, classification, rw, sheet in (
        (before, date(2027, 2, 28), "retail_other", 0.75, "0009"),
        (after, _DATE, "corporate_sme", 0.85, _CORPORATE),
        (before, date(2027, 2, 28), "retail_other", 0.75, "0009"),
    ):
        raw = make_raw_bundle(
            counterparties=parties,
            loans=loans,
            lending_mappings=pl.DataFrame(
                links,
                schema=["parent_counterparty_reference", "child_counterparty_reference"],
                orient="row",
            ),
        )
        ledger, facts, errors = _filing(raw, period=period)
        assert not errors
        assert set(ledger["reporting_class"]) == {classification}
        assert _fact(facts, _SA, sheet, "0010", "0200") == 900_000
        assert _fact(facts, _SA, sheet, "0010", "0220") == 900_000 * rw
        for member, amount in (("GB", 440_000), ("FR", 460_000)):
            assert _fact(facts, _GEO, member, "0170", "0010", axis="open_key") == amount
            assert _fact(facts, _GEO, member, "0170", "0075", axis="open_key") == amount
            assert _fact(facts, _GEO, member, "0170", "0090", axis="open_key") == amount * rw


@pytest.mark.parametrize("tranched", [False, True], ids=["pari-passu-cap", "retained-first-loss"])
def test_one_portfolio_guarantee_cap_is_not_renewed_for_each_beneficiary(tranched: bool) -> None:
    """A single capped, equal-priority undertaking is not two undertakings at full cap."""
    bank = {
        "counterparty_reference": "BANK",
        "entity_type": "institution",
        "country_code": "DE",
        "local_currency": "GBP",
    }
    raw = make_raw_bundle(
        counterparties=pl.DataFrame([_party("A", "GB"), _party("B", "FR"), bank]),
        loans=pl.DataFrame([_loan("L-A", "A", 500_000), _loan("L-B", "B", 600_000)]),
        ratings=pl.DataFrame(
            [
                {
                    "rating_reference": "R-BANK",
                    "counterparty_reference": "BANK",
                    "rating_type": "external",
                    "rating_agency": "SYNTHETIC-ECAI",
                    "rating_date": _START,
                    "cqs": 2,
                }
            ]
        ),
        guarantees=pl.DataFrame(
            [
                {
                    "guarantee_reference": "ONE-PORTFOLIO-CAP",
                    "guarantor": "BANK",
                    "currency": "GBP",
                    "maturity_date": _END,
                    "original_maturity_years": 5.0,
                    "amount_covered": 400_000.0,
                    "beneficiary_type": "loan",
                    "beneficiary_reference": ref,
                    "protection_type": "guarantee",
                    "includes_restructuring": True,
                    "is_unilaterally_cancellable": False,
                    "is_unilaterally_changeable": False,
                    "attachment_amount": 100_000.0 if tranched else None,
                }
                for ref in ("L-A", "L-B")
            ]
        ),
    )
    ledger, facts, errors = _filing(raw)
    # Equal entitled demands share a single £400k cap (£200k each). This
    # pro-rata split is the fixture contract; it isn't a universal priority rule.
    # A retained first-loss band cannot receive ordinary Art. 235 substitution.
    # No securitisation capital calculation is claimed by this negative control.
    relief = 0 if tranched else 400_000
    assert ("CRM027" in errors) == tranched
    assert ledger["ead_final"].sum() == 1_100_000
    assert ledger["rwa_pre_floor"].sum() == 1_100_000 - relief * 0.70
    assert _fact(facts, _SA, _CORPORATE, "0070", "0200") == 1_100_000 - relief
    assert _fact(facts, _SA, _TOTAL, "0070", "0220") == 1_100_000 - relief * 0.70
    for member, amount in (("GB", 500_000), ("FR", 600_000)):
        assert _fact(facts, _GEO, member, "0170", "0075", axis="open_key") == amount - relief / 2
    if not tranched:
        assert _fact(facts, _SA, _CORPORATE, "0070", "0090") == -relief
        assert _fact(facts, _SA, _BANK, "0070", "0100") == relief
        assert _fact(facts, _GEO, "DE", "0170", "0075", axis="open_key") == relief
        assert _fact(facts, _GEO, "DE", "0170", "0090", axis="open_key") == relief * 0.30
    else:
        assert facts.filter(
            (pl.col("table") == _GEO)
            & (pl.col("open_key") == "DE")
            & (pl.col("row") == "0170")
            & (pl.col("column") == "0075")
        )["value"].sum() in (0, None)


@pytest.mark.parametrize(
    "availability_binds",
    [False, True],
    ids=["operating-base-not-regulatory-cap", "legally-binding-cap-supplied"],
)
def test_syndicated_borrowing_base_uses_lender_share_and_stated_legal_commitment(
    availability_binds: bool,
) -> None:
    """Model the lender's legally established share, not syndicate-wide availability."""
    # Syndicate £8m commitment, £3m funded and £1m issued commercial LC.
    # Under the legal-cap variant the contract separately reduces the effective
    # commitment to £6m; in the other case £6m is an operational draw control
    # only. Calculation input is the bank's approved legal commitment, not raw
    # inventory, invoice eligibility, reserves or the syndicate agreement.
    share = 0.25
    total_commitment = 6_000_000 if availability_binds else 8_000_000
    legal_commitment = total_commitment * share
    drawn = 3_000_000 * share
    lc = 1_000_000 * share
    raw = make_raw_bundle(
        counterparties=pl.DataFrame([_party("A", "GB")]),
        facilities=pl.DataFrame(
            [
                {
                    "facility_reference": "OUR-SHARE",
                    "counterparty_reference": "A",
                    "currency": "GBP",
                    "product_type": "revolving_credit_facility",
                    "committed": True,
                    "is_revolving": True,
                    "risk_type": "OC",
                    "limit": legal_commitment,
                    "value_date": _START,
                    "maturity_date": _END,
                    "due_diligence_performed": True,
                }
            ]
        ),
        loans=pl.DataFrame([_loan("OUR-DRAW", "A", drawn)]),
        contingents=pl.DataFrame(
            [
                {
                    "contingent_reference": "OUR-LC",
                    "counterparty_reference": "A",
                    "currency": "GBP",
                    "nominal_amount": lc,
                    "product_type": "standby_letter_of_credit",
                    "obs_product": "STANDBY_LC_NON_CREDIT_SUBSTITUTE",
                    "value_date": _START,
                    "maturity_date": _END,
                    "due_diligence_performed": True,
                }
            ]
        ),
        facility_mappings=pl.DataFrame(
            [
                ("OUR-SHARE", "OUR-DRAW", "loan"),
                ("OUR-SHARE", "OUR-LC", "contingent"),
            ],
            schema=["parent_facility_reference", "child_reference", "child_type"],
            orient="row",
        ),
    )
    ledger, facts, errors = _filing(raw)
    assert not errors
    availability = legal_commitment - drawn - lc
    expected = drawn + lc * 0.20 + availability * 0.40
    assert set(ledger["exposure_reference"]) == {"OUR-DRAW", "OUR-LC", "OUR-SHARE_UNDRAWN"}
    assert _fact(facts, _SA, _TOTAL, "0010", "0010") == legal_commitment
    assert _fact(facts, _SA, _TOTAL, "0080", "0200") == lc * 0.20 + availability * 0.40
    assert _fact(facts, _SA, _TOTAL, "0010", "0200") == expected
    assert _fact(facts, _SA, _TOTAL, "0010", "0220") == expected
    assert _fact(facts, _GEO, "GB", "0170", "0010", axis="open_key") == legal_commitment
    assert _fact(facts, _GEO, "GB", "0170", "0075", axis="open_key") == expected


@pytest.mark.parametrize("bank_first", [True, False], ids=["bank-first", "crown-first"])
def test_agreed_priority_allocates_overlap_once_before_calculation(bank_first: bool) -> None:
    """From approved disjoint pieces of overlapping claims, not a guessed waterfall."""
    # Two eligible equal-seniority undertakings have nominal claims over the
    # same £200k of ordinary (untranched) principal: together their rights cover
    # £800k, not £1m. Selection of the protection for that overlapping slice
    # is an attested contract/recognition input; it is not inferred from rates.
    alloc_bank = 600_000 if bank_first else 400_000
    alloc_crown = 800_000 - alloc_bank
    bank = {
        "counterparty_reference": "BANK",
        "entity_type": "institution",
        "country_code": "DE",
        "local_currency": "GBP",
    }
    crown = {
        "counterparty_reference": "CROWN",
        "entity_type": "sovereign",
        "country_code": "GB",
        "local_currency": "GBP",
    }
    raw = make_raw_bundle(
        counterparties=pl.DataFrame([_party("A", "FR"), bank, crown]),
        loans=pl.DataFrame([_loan("L-A", "A", 1_000_000)]),
        ratings=pl.DataFrame(
            [
                {
                    "rating_reference": "R-BANK",
                    "counterparty_reference": "BANK",
                    "rating_type": "external",
                    "rating_agency": "SYNTHETIC-ECAI",
                    "rating_date": _START,
                    "cqs": 2,
                }
            ]
        ),
        guarantees=pl.DataFrame(
            [
                {
                    "guarantee_reference": "G-" + provider,
                    "guarantor": provider,
                    "currency": "GBP",
                    "maturity_date": _END,
                    "original_maturity_years": 5.0,
                    "amount_covered": float(amount),
                    "beneficiary_type": "loan",
                    "beneficiary_reference": "L-A",
                    "protection_type": "guarantee",
                    "includes_restructuring": True,
                    "is_unilaterally_cancellable": False,
                    "is_unilaterally_changeable": False,
                }
                for provider, amount in (("BANK", alloc_bank), ("CROWN", alloc_crown))
            ]
        ),
    )
    ledger, facts, errors = _filing(raw)
    assert not errors
    expected_rwa = 200_000 + alloc_bank * 0.30
    assert ledger["ead_final"].sum() == 1_000_000
    assert ledger["rwa_pre_floor"].sum() == expected_rwa
    assert _fact(facts, _SA, _CORPORATE, "0070", "0090") == -800_000
    assert _fact(facts, _SA, _CORPORATE, "0070", "0200") == 200_000
    assert _fact(facts, _SA, _BANK, "0070", "0100") == alloc_bank
    assert _fact(facts, _SA, "0002", "0070", "0100") == alloc_crown
    assert _fact(facts, _SA, _TOTAL, "0070", "0220") == expected_rwa
    # The unrated Crown contributes zero RWEA. The bank's RWEA is rated and
    # the borrower's retained RWEA is unrated under Annex II pp. 86–87.
    for sheet in (_TOTAL, _BANK):
        assert _fact(facts, _SA, sheet, "0010", "0230") == alloc_bank * 0.30
    for sheet in (_TOTAL, _CORPORATE):
        assert _fact(facts, _SA, sheet, "0010", "0235") == 200_000
    for member, amount, rwa in (
        ("FR", 200_000, 200_000),
        ("DE", alloc_bank, alloc_bank * 0.30),
        ("GB", alloc_crown, 0),
    ):
        assert _fact(facts, _GEO, member, "0170", "0075", axis="open_key") == amount
        assert _fact(facts, _GEO, member, "0170", "0090", axis="open_key") == rwa
