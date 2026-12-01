"""Published PRA001 positions on mixed IRB portfolios (Annex II §§3.3–3.4)."""

from __future__ import annotations

import polars as pl
import pytest

from tests.fixtures.recon_ledger import LedgerShimCorepGenerator


def test_geographical_parameters_use_their_own_eligible_exposure() -> None:
    data = pl.LazyFrame(
        {
            "exposure_reference": ["F", "A", "S", "N"],
            "approach_applied": ["foundation_irb", "advanced_irb", "slotting", "foundation_irb"],
            "exposure_class": ["corporate", "corporate", "specialised_lending", "corporate"],
            "cp_country_code": ["GB"] * 4,
            "ead_final": [50.0, 22.0, 75.0, 10.0],
            "rwa_final": [25.0, 11.0, 70.0, 5.0],
            "pd_floored": [0.0075, 0.01, 0.09, None],
            "lgd_post_crm": [0.4, 0.3, 0.45, 0.5],
        }
    )
    sheets = LedgerShimCorepGenerator().generate_from_lazyframe(data, framework="BASEL_3_1").c09_02
    for sheet in ("GB", "TOTAL"):
        row = sheets[sheet].filter(pl.col("row_ref") == "0150").row(0, named=True)
        assert row["0080"] == pytest.approx((50 * 0.0075 + 22 * 0.01) / 72)
        assert row["0090"] == pytest.approx((50 * 0.4 + 22 * 0.3 + 10 * 0.5) / 82)
        assert row["0105"] == 157


def test_slotting_exposures_file_under_published_rows_and_members() -> None:
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.filing.test_canonical import header
    from tests.unit.test_corep_c08_06 import _slotting_results

    source = _slotting_results().with_columns(
        (pl.col("exposure_reference") == "SL001").alias("slotting_stronger_treatment"),
        pl.when(pl.col("exposure_reference") == "SL001")
        .then(pl.lit("CCR_DERIVATIVE"))
        .otherwise(pl.lit("LOAN"))
        .alias("risk_type"),
    )
    bundle = LedgerShimCorepGenerator().generate_from_lazyframe(source, framework="BASEL_3_1")
    mapped = build_canonical_return(bundle, header())
    assert mapped.unplaced_figures.filter(pl.col("template") == "c08_06").is_empty()
    facts = mapped.canonical.facts.filter(pl.col("table") == "OF08.06.01.01")
    amounts = {
        (k, r): v
        for k, r, v in facts.filter(pl.col("column") == "0040")
        .select("open_key", "row", "value")
        .iter_rows()
    }
    for row in ("0005", "0015", "0025"):
        assert amounts["x129", row] == 1_000_000
    assert amounts["x129", "0095"] == 3_000_000
    assert amounts["x10001", "0085"] == 100_000
    assert amounts["x131", "0035"] == 1_500_000
    assert "0070" not in facts["column"]
    ccr = facts.filter(
        (pl.col("open_key") == "x129") & (pl.col("row") == "0095") & (pl.col("column") == "0060")
    )
    assert ccr["value"].to_list() == [1_000_000]


def test_obligor_keys_follow_the_assigned_pd_before_input_floors() -> None:
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.corep.test_c08_02_default_grade import _graded_frame
    from tests.unit.reporting.filing.test_canonical import header

    data = _graded_frame().with_columns(
        pl.Series("cp_internal_rating_grade", ["Z", "A", "A"]),
        pl.Series("pd", [0.0001, 0.0002, 1.0]),
        pl.Series("pd_floored", [0.0005, 0.0005, 1.0]),
    )
    bundle = LedgerShimCorepGenerator().generate_from_lazyframe(data, framework="BASEL_3_1")
    mapped = build_canonical_return(bundle, header())
    facts = mapped.canonical.facts.filter(
        (pl.col("table") == "OF08.02.01.01") & (pl.col("sheet") == "0012")
    )
    assert facts.filter(pl.col("column") == "0005")["value"].sort().to_list() == [1, 2, 3]
    assert facts.filter(pl.col("column") == "0110").sort("row")["value"].to_list() == [
        2000,
        1000,
        500,
    ]


def test_model_grades_are_numbered_independently_on_each_sheet() -> None:
    import json

    from tests.unit.reporting.corep.test_c08_02_default_grade import _graded_frame

    firb = (
        _graded_frame()
        .filter(~pl.col("is_defaulted"))
        .with_columns(
            pl.lit("F").alias("cp_grade_model_id"),
            pl.Series("cp_internal_rating_grade", ["A", "B"]),
            pl.Series("pd", [0.01, 0.02]),
        )
    )
    airb = firb.with_columns(
        pl.lit("advanced_irb").alias("approach_applied"),
        pl.lit("A").alias("cp_grade_model_id"),
        pl.Series("pd", [0.02, 0.01]),
        (pl.col("exposure_reference") + "-A").alias("exposure_reference"),
    )
    sheets = (
        LedgerShimCorepGenerator()
        .generate_from_lazyframe(pl.concat([firb, airb]), framework="BASEL_3_1")
        .c08_02
    )
    for sheet, model, grades in (
        ("corporate_non_sme_firb", "F", ["A", "B"]),
        ("corporate_non_sme_airb", "A", ["B", "A"]),
    ):
        ordered = sheets[sheet].sort("0005")
        assert ordered["0005"].to_list() == [1, 2]
        assert [json.loads(key) for key in ordered["row_ref"]] == [
            {"model": model, "grade": grade} for grade in grades
        ]


def test_provider_default_grade_requires_the_exact_pd_endpoint() -> None:
    from math import nextafter

    from rwa_calc.reporting.corep.c08_grades import DEFAULT_GRADE, assigned_grades
    from rwa_calc.reporting.corep.c08_sheets import BASIS

    data = pl.DataFrame(
        {
            BASIS.basis_origin: [False, False, False],
            BASIS.basis_post: [True, True, True],
            "guarantor_internal_grade": ["G", "G", "G"],
            "guarantor_pd": [nextafter(1.0, 0.0), 1.0, None],
        }
    )
    _, graded = assigned_grades(data)
    assert graded["c08_02_key_post"].to_list() == ["G", DEFAULT_GRADE, "G"]


def test_dated_irb_movements_use_one_filed_grid_and_exclude_ccr() -> None:
    from datetime import date
    from decimal import Decimal

    from rwa_calc.reporting.corep.irb_movements import IRBMovement, IRBMovementBridge
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.corep.test_c08_02_default_grade import _graded_frame
    from tests.unit.reporting.filing.test_canonical import header

    current = _graded_frame().with_columns(
        pl.Series("risk_type", ["LOAN", "LOAN", "CCR_DERIVATIVE"]),
        pl.Series("rwa_final", [100.0, 30.0, 900.0]),
    )
    prior = current.with_columns(pl.Series("rwa_final", [70.0, 50.0, 800.0]))
    bridge = IRBMovementBridge(
        date(2026, 12, 31),
        date(2027, 3, 31),
        "UK_BANK",
        "individual",
        Decimal(120),
        Decimal(130),
        (
            IRBMovement("asset_size", Decimal(20), "Lending ledger A"),
            IRBMovement("model_updates", Decimal(-14), "Approval B"),
            IRBMovement("foreign_exchange", Decimal(4), "FX ledger C"),
        ),
    )
    bundle = LedgerShimCorepGenerator().generate_from_lazyframe(
        current, framework="BASEL_3_1", previous_period_results=prior, movement_bridge=bridge
    )
    facts = build_canonical_return(bundle, header()).canonical.facts.filter(
        pl.col("table") == "C08.04.01.01"
    )
    assert facts["sheet"].null_count() == facts.height
    assert dict(facts.select("row", "value").iter_rows()) == {
        "0010": 120.0,
        "0020": 20.0,
        "0030": 0.0,
        "0040": -14.0,
        "0050": 0.0,
        "0060": 0.0,
        "0070": 4.0,
        "0080": 0.0,
        "0090": 130.0,
    }


def test_sourced_grade_and_provider_survive_the_pipeline_and_xbrl_filing() -> None:
    from xml.etree import ElementTree

    from rwa_calc.engine.pipeline import PipelineOrchestrator
    from rwa_calc.reporting.corep.generator import COREPGenerator
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from rwa_filer.model import CanonicalReturn
    from rwa_filer.xbrl.writer import write_instance
    from tests.acceptance.reporting.test_supervisory_validations import RUNS
    from tests.unit.reporting.filing.test_canonical import header

    run = next(r for r in RUNS if r.portfolio == "crm-substitution" and r.regime == "b31")
    result = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config())
    bundle = COREPGenerator().generate_from_lazyframe(result.results, framework=run.framework)
    rating = bundle.c08_02["institution_firb"]
    # S1's borrower has 0.5% PD; its provider's own G05 grade is at 0.3%.
    provider = rating.filter(pl.col("row_ref").str.contains('"grade":"G05"', literal=True)).row(
        0, named=True
    )
    assert (provider["0080"], provider["0110"]) == (2_000_000.0, 6_000_000.0)
    # S5 transfers within the corporate class, across grades. Its G08 provider receives 5.4m.
    provider = (
        bundle.c08_02["corporate_non_sme_firb"]
        .filter(pl.col("row_ref").str.contains('"grade":"G08"', literal=True))
        .row(0, named=True)
    )
    assert provider["0080"] == 5_400_000.0
    mapping = build_canonical_return(bundle, header())
    assert mapping.unplaced_figures.filter(pl.col("template") == "c08_02").is_empty()
    facts = mapping.canonical.facts.filter(pl.col("table") == "OF08.02.01.01")
    subset = CanonicalReturn.from_frame(header(), facts)
    xml = ElementTree.fromstring(write_instance(subset, taxonomy="4.1.1").content)
    ns = "{http://xbrl.org/2006/xbrldi}typedMember"
    keys = [
        list(member)[0].text for member in xml.iter(ns) if member.get("dimension") == "eba_dim:OGR"
    ]
    assert {str(i) for i in range(1, 4)} <= set(keys)
    assert all(value is not None and value.isdecimal() for value in keys)


def test_missing_assigned_grade_stays_unplaced_without_an_invented_pool() -> None:
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.corep.test_c08_02_default_grade import _graded_frame
    from tests.unit.reporting.filing.test_canonical import header

    frame = _graded_frame().with_columns(
        pl.lit(None, dtype=pl.String).alias("cp_internal_rating_grade")
    )
    bundle = LedgerShimCorepGenerator().generate_from_lazyframe(frame, framework="BASEL_3_1")
    missing = build_canonical_return(bundle, header()).unplaced_figures
    rows = missing.filter((pl.col("template") == "c08_02") & (pl.col("column") == "0110"))
    assert "missing_internal_grade_or_pd" in rows["reason"]
    assert 3000.0 in rows["value"]


def test_stronger_project_election_reaches_the_engine_and_the_filed_grade() -> None:
    from dataclasses import replace

    from rwa_calc.engine.pipeline import PipelineOrchestrator
    from rwa_calc.reporting.corep.generator import COREPGenerator
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.acceptance.reporting.test_supervisory_validations import RUNS
    from tests.fixtures.raw_bundle import seal_raw_table
    from tests.fixtures.reporting_slotting_maturity_portfolio import LN_GOOD_SHORT, LN_STRONG_LONG
    from tests.unit.reporting.filing.test_canonical import header

    run = next(r for r in RUNS if r.portfolio == "slotting-maturity" and r.regime == "b31")
    source = run.build_bundle()
    assert source.loans is not None
    loans = source.loans.with_columns(
        pl.col("loan_reference")
        .is_in([LN_STRONG_LONG, LN_GOOD_SHORT])
        .alias("slotting_stronger_treatment")
    )
    result = PipelineOrchestrator().run_with_data(
        replace(source, loans=seal_raw_table(loans, "loans")), run.build_config()
    )
    rows = result.results.select(
        "exposure_reference", "slotting_stronger_treatment", "risk_weight", "expected_loss"
    ).collect()
    good = rows.filter(pl.col("exposure_reference") == LN_GOOD_SHORT).row(0, named=True)
    assert (good["slotting_stronger_treatment"], good["risk_weight"]) == (False, 0.9)
    strong = rows.filter(pl.col("exposure_reference") == LN_STRONG_LONG).row(0, named=True)
    assert (
        strong["slotting_stronger_treatment"],
        strong["risk_weight"],
        strong["expected_loss"],
    ) == (True, 0.5, 0.0)
    corep = COREPGenerator().generate_from_lazyframe(result.results, framework=run.framework)
    facts = build_canonical_return(corep, header()).canonical.facts
    preferential = facts.filter(
        (pl.col("table") == "OF08.06.01.01")
        & (pl.col("open_key") == "x129")
        & pl.col("row").is_in(["0005", "0015", "0025"])
        & (pl.col("column") == "0080")
    )
    assert dict(preferential.select("row", "value").iter_rows()) == {
        "0005": 4_000_000,
        "0015": 4_000_000,
        "0025": 0.0,
    }


def test_bridge_rejects_wrong_scope_unreconciled_movements_and_unattributed_filing() -> None:
    from dataclasses import replace
    from datetime import date
    from decimal import Decimal

    from rwa_calc.reporting.corep.irb_movements import IRBMovement, IRBMovementBridge
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.corep.test_c08_02_default_grade import _graded_frame
    from tests.unit.reporting.filing.test_canonical import header

    bridge = IRBMovementBridge(
        date(2026, 12, 31),
        date(2027, 3, 31),
        "UK_BANK",
        "individual",
        Decimal(100),
        Decimal(120),
        (IRBMovement("other", Decimal(20), "Documented adjustment #3"),),
    )
    assert bridge.values(120.0, 100.0)["0080"] == 20
    with pytest.raises(ValueError, match="different dates or scopes"):
        bridge.validate_scope(date(2027, 3, 31), "OTHER_ENTITY", "individual")
    with pytest.raises(ValueError, match="prior quarter-end"):
        replace(bridge, previous_date=date(2026, 12, 30)).values(120.0, 100.0)
    with pytest.raises(ValueError, match="opening plus signed movements"):
        replace(bridge, movements=()).values(120.0, 100.0)
    frame = _graded_frame()
    prior = frame.with_columns((pl.col("rwa_final") * 0.9).alias("rwa_final"))
    bundle = LedgerShimCorepGenerator().generate_from_lazyframe(
        frame, framework="BASEL_3_1", previous_period_results=prior
    )
    mapping = build_canonical_return(bundle, header())
    gaps = mapping.unplaced_figures.filter(pl.col("reason") == "unattributed_irb_movement")
    assert gaps["value"].to_list() == [210.0]
    assert bundle.c08_04["TOTAL"].filter(pl.col("row_ref") == "0080")["0010"][0] is None


@pytest.mark.parametrize("difference", [-0.02, -0.005, -7.45e-9, 0.0, 7.45e-9, 0.005, 0.02])
def test_irb_movement_diagnostic_uses_the_filing_reconciliation_precision(
    difference: float,
) -> None:
    from rwa_calc.reporting.corep.irb_movements import flow_statement
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.filing._builders import build_corep
    from tests.unit.reporting.filing.test_canonical import header

    opening = 48_155_302.45679554
    closing = opening + difference
    previous = pl.LazyFrame({"reporting_approach": ["foundation_irb"], "rwa_final": [opening]})
    current = previous.with_columns(pl.lit(closing).alias("rwa_final"))
    errors: list[str] = []
    statement = flow_statement(current, previous, None, errors)
    stocks = dict(statement["TOTAL"].select("row_ref", "0010").iter_rows())
    assert (stocks["0010"], stocks["0090"]) == (opening, closing)
    mapping = build_canonical_return(build_corep("BASEL_3_1", c08_04=statement), header())
    if abs(difference) > 0.01:
        assert errors == [
            "C08.04: supply the dated movement bridge to attribute the change in IRB RWEA."
        ]
        assert mapping.unplaced_figures["reason"].to_list() == ["unattributed_irb_movement"]
    else:
        assert errors == []
        assert mapping.missing_sources["reason"].to_list() == ["missing_irb_movement_ledger"]


def test_other_funded_deposit_can_mitigate_assumed_sa_but_not_own_slotting() -> None:
    from rwa_calc.engine.pipeline import PipelineOrchestrator
    from rwa_calc.reporting.corep.generator import COREPGenerator
    from tests.acceptance.reporting.test_supervisory_validations import RUNS

    run = next(r for r in RUNS if r.portfolio == "s-trea-basis" and r.regime == "b31")
    result = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config())
    bundle = COREPGenerator().generate_from_lazyframe(result.results, framework=run.framework)
    slotting = (
        bundle.c08_06["object_finance"].filter(pl.col("row_ref") == "0095").row(0, named=True)
    )
    total = (
        bundle.c08_01["total_firb_slotting"].filter(pl.col("row_ref") == "0080").row(0, named=True)
    )
    assert (slotting["0010"], total["0070"], slotting["0020"], total["0090"]) == (
        1_000_000,
        0,
        1_000_000,
        1_000_000,
    )
    loan = (
        result.results.filter(pl.col("exposure_reference") == "P1474_LN_T1")
        .collect()
        .row(0, named=True)
    )
    assert loan["third_party_deposit_value"] == 400_000
    assert loan["sa_rwa"] == 720_000


def test_recognised_financial_collateral_reduces_slotting_ead_rwea_and_filed_amounts() -> None:
    from dataclasses import replace
    from datetime import date

    from rwa_calc.engine.pipeline import PipelineOrchestrator
    from rwa_calc.reporting.corep.generator import COREPGenerator
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.acceptance.reporting.test_supervisory_validations import RUNS
    from tests.fixtures.raw_bundle import seal_raw_table
    from tests.fixtures.reporting_slotting_maturity_portfolio import LN_GOOD_SHORT, LN_STRONG_LONG
    from tests.unit.reporting.filing.test_canonical import header

    run = next(r for r in RUNS if r.portfolio == "slotting-maturity" and r.regime == "b31")
    source = run.build_bundle()
    common = {
        "collateral_type": "cash",
        "currency": "GBP",
        "market_value": 2_000_000.0,
        "beneficiary_type": "loan",
        "original_maturity_years": 15.0,
        "residual_maturity_years": 10.0,
        "valuation_date": date(2027, 5, 1),
        "valuation_type": "market",
    }
    collateral = seal_raw_table(
        pl.DataFrame(
            [
                {
                    **common,
                    "collateral_reference": "ELIGIBLE",
                    "beneficiary_reference": LN_STRONG_LONG,
                    "is_eligible_financial_collateral": True,
                },
                {
                    **common,
                    "collateral_reference": "INELIGIBLE",
                    "beneficiary_reference": LN_GOOD_SHORT,
                    "is_eligible_financial_collateral": False,
                },
            ]
        ),
        "collateral",
    )
    result = PipelineOrchestrator().run_with_data(
        replace(source, collateral=collateral), run.build_config()
    )
    ledger = result.results.collect()
    assert ledger.height, "\n".join(error.message for error in result.errors)
    strong = ledger.filter(pl.col("exposure_reference") == LN_STRONG_LONG).row(0, named=True)
    good = ledger.filter(pl.col("exposure_reference") == LN_GOOD_SHORT).row(0, named=True)
    assert (strong["ead_final"], strong["rwa_final"], strong["expected_loss"]) == (
        6_000_000,
        4_200_000,
        24_000,
    )
    assert good["ead_final"] == 6_000_000
    assert strong["reporting_crm_lgd_financial"] is None
    corep = COREPGenerator().generate_from_lazyframe(result.results, framework=run.framework)
    mapped = build_canonical_return(corep, header()).canonical.facts

    def amounts(table: str, sheet: str | None, row: str):
        return dict(
            mapped.filter(
                (pl.col("table") == table)
                & pl.col("sheet").eq_missing(sheet)
                & (pl.col("row") == row)
            )
            .select("column", "value")
            .iter_rows()
        )

    slotting = amounts("OF08.06.01.01", None, "0095")
    assert (slotting["0031"], slotting["0040"]) == (-2_000_000, 26_000_000)
    total = amounts("OF08.01.01.01", "0010", "0010")
    assert total.get("0180", 0) == 0
    summary = amounts("OF08.01.01.01", "0010", "0080")
    assert (summary["0102"], summary["0104"], summary["0110"]) == (
        -2_000_000,
        26_000_000,
        26_000_000,
    )
