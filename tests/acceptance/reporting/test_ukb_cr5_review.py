"""Annex XX UKB CR4/CR5 amounts traced to exposures and OF 07.00."""

from dataclasses import replace

import polars as pl
import pytest
from scripts.filing_mapping_report import filed_runs
from tests.fixtures.raw_bundle import seal_raw_table

from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.pillar3.generator import Pillar3Generator


def _cell(frame: pl.DataFrame, row: str, column: str) -> float:
    return frame.filter(pl.col("row_ref") == row).item(0, column)


@pytest.mark.parametrize("portfolio", ["rich", "equity-transitional"])
def test_ukb_disclosure_risk_bands_tie_to_of07(portfolio: str) -> None:
    run = next(run for run in filed_runs() if run.portfolio == portfolio)
    results = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config()).results
    corep = COREPGenerator().generate_from_lazyframe(results, framework="BASEL_3_1")
    p3 = Pillar3Generator().generate_from_lazyframe(results, framework="BASEL_3_1")
    assert p3.cr4 is not None and p3.cr5 is not None
    if portfolio == "rich":
        expected = 400_000 * 0.55 / 0.6
        for ukb, of, ead in [("f", "0180", expected), ("p", "0220", 400_000 - expected)]:
            assert _cell(p3.cr5, "9a", ukb) == pytest.approx(ead)
            assert _cell(p3.cr5, "9", ukb) == pytest.approx(
                _cell(corep.c07_00["real_estate"], of, "0200")
            )
        assert _cell(p3.cr5, "9", "g") == 0
        assert _cell(p3.cr4, "9a", "c") == _cell(p3.cr5, "9a", "ad") == 400_000
        assert _cell(p3.cr4, "9d", "c") == _cell(p3.cr5, "9d", "ad") == 10_000_000
    else:
        for ukb, of, ead in [
            ("x", "0240", 200_000),
            ("y", "0250", 2_450_000),
            ("aa", "0261", 850_000),
        ]:
            assert _cell(p3.cr5, "15", ukb) == ead
            assert _cell(corep.c07_00["equity"], of, "0200") == ead
        assert _cell(p3.cr5, "15", "ad") == 3_500_000
        assert _cell(p3.cr5, "17", "ad") == 5_500_000
        assert _cell(p3.cr4, "15", "e") == pytest.approx(
            results.filter(pl.col("approach_applied") == "equity")
            .select(pl.col("rwa_final").sum())
            .collect()
            .item()
        )


def test_ukb_disclosure_retains_lien_priority_rwea_and_reports_unadjusted_bands() -> None:
    run = next(run for run in filed_runs() if run.portfolio == "rich")
    raw = run.build_bundle()
    revised = raw.collateral.with_columns(
        pl.lit(0.125).alias("prior_charge_ltv"),
        pl.lit(0.75).alias("property_ltv"),
        pl.lit(True).alias("is_income_producing"),
    )
    raw = replace(raw, collateral=seal_raw_table(revised, "collateral"))
    result = PipelineOrchestrator().run_with_data(raw, run.build_config())
    p3 = Pillar3Generator().generate_from_lazyframe(result.results, framework="BASEL_3_1")
    assert p3.cr4 is not None and p3.cr5 is not None
    assert _cell(p3.cr5, "9b", "l") == 400_000  # 50% without the 1.25 multiplier
    assert _cell(p3.cr4, "9b", "e") == 250_000  # 62.5% RWA
    assert _cell(p3.cr5, "9d", "s") == 10_000_000  # 100% without junior ranking
    assert _cell(p3.cr4, "9d", "e") == 12_500_000  # 125% RWA


def test_ukb_reports_protection_on_the_assigned_approach_and_class() -> None:
    from tests.fixtures.reporting_crm_substitution_portfolio import (
        AMOUNT_COVERED_S3,
        AMOUNT_COVERED_S4,
        DRAWN_S4,
        LN_S3,
        LN_S4,
    )

    run = next(run for run in filed_runs() if run.portfolio == "crm-substitution")
    result = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config()).results
    ref = pl.col("exposure_reference")
    # The covered amount on S3 moves from the IRB credit book to an SA sovereign.
    # S4 stays SA, moving only its covered portion to the institution class.
    selected = result.filter(ref.str.starts_with(LN_S3 + "__") | ref.str.starts_with(LN_S4 + "__"))
    p3 = Pillar3Generator().generate_from_lazyframe(selected, framework="BASEL_3_1")
    assert p3.cr4 is not None and p3.cr5 is not None
    assert _cell(p3.cr4, "7", "a") == DRAWN_S4
    assert _cell(p3.cr4, "1", "a") == 0
    assert _cell(p3.cr4, "1", "c") == AMOUNT_COVERED_S3
    assert _cell(p3.cr4, "6", "c") == AMOUNT_COVERED_S4
    assert _cell(p3.cr5, "7", "ba") == DRAWN_S4
    assert _cell(p3.cr5, "1", "ad") == AMOUNT_COVERED_S3
    assert _cell(p3.cr5, "6", "ad") == AMOUNT_COVERED_S4
    assert _cell(p3.cr5, "7", "ad") == DRAWN_S4 - AMOUNT_COVERED_S4


def test_ukb_pre_conversion_mortgage_amount_is_net_of_specific_adjustment() -> None:
    run = next(run for run in filed_runs() if run.portfolio == "rich")
    raw = run.build_bundle()
    provisions = pl.DataFrame(
        {
            "provision_reference": ["UKB-RRE-SCRA"],
            "provision_type": ["scra"],
            "currency": ["GBP"],
            "beneficiary_type": ["loan"],
            "beneficiary_reference": ["RP-LN-RRE"],
            "amount": [20_000.0],
        }
    )
    raw = replace(raw, provisions=seal_raw_table(provisions.lazy(), "provisions"))
    loan = (
        PipelineOrchestrator()
        .run_with_data(raw, run.build_config())
        .results.filter(pl.col("exposure_reference") == "RP-LN-RRE")
    )
    p3 = Pillar3Generator().generate_from_lazyframe(loan, framework="BASEL_3_1")
    assert p3.cr4 is not None and p3.cr5 is not None
    assert _cell(p3.cr4, "9a", "a") == 380_000
    assert _cell(p3.cr5, "9a", "ba") == pytest.approx(380_000)
    assert _cell(p3.cr5, "9a", "ad") == pytest.approx(380_000)


def test_ukb_reports_h3_without_junior_uplift_and_preserves_both_mixed_parts() -> None:
    from tests.fixtures.reporting_re_split_portfolio import CP_CORP, CP_SME, LN_CRE_CORP, LN_MIXED

    run = next(run for run in filed_runs() if run.portfolio == "re-split")
    raw = run.build_bundle()
    target = pl.col("beneficiary_reference") == LN_CRE_CORP
    collateral = raw.collateral.with_columns(
        pl.when(target).then(0.25).otherwise(pl.col("prior_charge_ltv")).alias("prior_charge_ltv"),
        pl.when(target).then(0.75).otherwise(pl.col("property_ltv")).alias("property_ltv"),
    )
    ratings = pl.DataFrame(
        {
            "rating_reference": ["UKB-H3-B"],
            "rating_type": ["external"],
            "rating_agency": ["S&P"],
            "counterparty_reference": [CP_CORP],
            "cqs": [6],
        }
    )
    # Article 124H(1) allows a general CRE loan split for an SME; keep the
    # other corporate on its own 124H(3) whole-loan test above.
    loans = raw.loans.with_columns(
        pl.when(pl.col("loan_reference") == LN_MIXED)
        .then(pl.lit(CP_SME))
        .otherwise(pl.col("counterparty_reference"))
        .alias("counterparty_reference")
    )
    raw = replace(
        raw,
        loans=seal_raw_table(loans, "loans"),
        collateral=seal_raw_table(collateral, "collateral"),
        ratings=seal_raw_table(ratings.lazy(), "ratings"),
    )
    results = PipelineOrchestrator().run_with_data(raw, run.build_config()).results
    gen = Pillar3Generator()
    h3 = gen.generate_from_lazyframe(
        results.filter(pl.col("exposure_reference") == LN_CRE_CORP), framework="BASEL_3_1"
    )
    assert h3.cr4 is not None and h3.cr5 is not None
    assert _cell(h3.cr4, "9c", "e") == 1_250_000
    assert _cell(h3.cr5, "9c", "s") == 1_000_000
    mixed = gen.generate_from_lazyframe(
        results.filter(pl.col("split_parent_id") == LN_MIXED), framework="BASEL_3_1"
    )
    assert mixed.cr4 is not None and mixed.cr5 is not None
    assert _cell(mixed.cr5, "9", "ad") == 2_000_000
    # Equal-value properties each carry half of the 2m credit, including their residuals.
    for row, band in [("9a", "f"), ("9c", "m")]:
        assert _cell(mixed.cr4, row, "c") == 1_000_000
        assert _cell(mixed.cr5, row, band) == 550_000
        assert _cell(mixed.cr5, row, "r") == pytest.approx(450_000)
    assert _cell(mixed.cr5, "7", "ad") == 0


@pytest.mark.parametrize(
    ("claim_field", "actual_rwea"),
    [
        ("external_prior_charge_amount", 250_000),
        ("external_pari_passu_amount", 200_000),
        ("own_prior_charge_amount", 200_000),
    ],
)
def test_ukb_mortgage_band_uses_all_claims_but_removes_only_the_rank_adjustment(
    claim_field: str, actual_rwea: int
) -> None:
    run = next(run for run in filed_runs() if run.portfolio == "rich")
    raw = run.build_bundle()
    mortgage = pl.col("beneficiary_reference") == "RP-LN-RRE"
    collateral = raw.collateral.with_columns(
        pl.when(mortgage).then(640_000.0).otherwise(pl.col("market_value")).alias("market_value"),
        pl.when(mortgage).then(None).otherwise(pl.col("property_ltv")).alias("property_ltv"),
        pl.when(mortgage)
        .then(True)
        .otherwise(pl.col("is_income_producing"))
        .alias("is_income_producing"),
        pl.when(mortgage).then(80_000.0).alias(claim_field),
    )
    loans = raw.loans.with_columns(
        pl.when(pl.col("loan_reference") == "RP-LN-RRE")
        .then(None)
        .otherwise(pl.col("ltv"))
        .alias("ltv")
    )
    bundle = replace(
        raw,
        loans=seal_raw_table(loans, "loans"),
        collateral=seal_raw_table(collateral, "collateral"),
    )
    loan = (
        PipelineOrchestrator()
        .run_with_data(bundle, run.build_config())
        .results.filter(pl.col("exposure_reference") == "RP-LN-RRE")
    )
    # Each claim gives (400k + 80k) / 640k = 75% LTV. Only a separate lender's
    # senior claim increases the 50% capital weight, to 62.5%. Annex XX uses the
    # 50% band in every CR5 disclosure while CR4 retains each actual RWEA.
    assert loan.collect().get_column("ltv").item() == pytest.approx(0.75)
    p3 = Pillar3Generator().generate_from_lazyframe(loan, framework="BASEL_3_1")
    assert p3.cr4 is not None and p3.cr5 is not None
    assert _cell(p3.cr5, "9b", "l") == _cell(p3.cr5, "9b", "ad") == 400_000
    assert _cell(p3.cr4, "9b", "e") == actual_rwea
