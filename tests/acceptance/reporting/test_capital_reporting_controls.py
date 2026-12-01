"""Reconcile the published own funds, CCR and disclosure concepts to independent inputs."""

from dataclasses import replace

import polars as pl
import pytest
from tests.acceptance.reporting.test_supervisory_validations import RUNS
from tests.fixtures.p8_60.cva_a1_builder import (
    CVA_A1_START_DATE,
    build_raw_data_bundle_cva_a1,
    create_cva_a1_counterparty_frame,
)

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.loader import DataSourceConfig
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.pillar3.generator import Pillar3Generator


def test_capital_feeds_have_registered_paths():
    cfg = DataSourceConfig.from_registry()
    for name in (
        "cva_counterparties",
        "cva_hedges",
        "ccr_failed_trades",
        "ccr_default_fund_contributions",
    ):
        assert getattr(cfg, name + "_file", None) is not None, name


def test_positive_cva_reconciles_to_own_funds_and_is_not_an_oem_trade_count():
    data = replace(
        build_raw_data_bundle_cva_a1(), cva_counterparties=create_cva_a1_counterparty_frame().lazy()
    )
    result = PipelineOrchestrator().run_with_data(
        data, CalculationConfig.basel_3_1(reporting_date=CVA_A1_START_DATE)
    )
    corep = COREPGenerator().generate_from_lazyframe(result.results, framework="BASEL_3_1")
    assert corep.c34_04 is None
    own = corep.c_02_00
    credit = own.filter(pl.col("row_ref") == "0040").item(0, "0010")
    for row in ("0640", "0642"):
        assert own.filter(pl.col("row_ref") == row).item(0, "0010") == pytest.approx(result.cva_rwa)
    assert own.filter(pl.col("row_ref") == "0010").item(0, "0010") == pytest.approx(
        credit + result.cva_rwa
    )


@pytest.mark.parametrize("portfolio", ["facility-share-binding", "off-bs"])
def test_cms_basis_and_applicability(portfolio):
    run = next(r for r in RUNS if r.portfolio == portfolio and r.framework == "BASEL_3_1")
    result = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config())
    bundle = Pillar3Generator().generate_from_lazyframe(result.results, framework="BASEL_3_1")
    if portfolio == "off-bs":
        assert bundle.cms1 is None and bundle.cms2 is None
        return
    pre = result.output_floor_summary.u_trea
    assert bundle.cms1.filter(pl.col("row_ref") == "0080").item(0, "c") == pytest.approx(pre)
    assert bundle.cms2.filter(pl.col("row_ref") == "0070").item(0, "c") == pytest.approx(pre)


def test_comparison_totals_include_cva_and_retained_securitisation_once():
    from rwa_calc.reporting.corep.of02 import generate_of_02_01
    from rwa_calc.reporting.pillar3.cms1 import generate_cms1

    frame = pl.DataFrame(
        {
            "exposure_reference": ["LOAN", "DERIVATIVE", "RETAINED"],
            "risk_type": ["CREDIT", "CCR_DERIVATIVE", "SECURITISATION"],
            "reporting_approach_origin": [
                "standardised",
                "standardised_ccr",
                "securitisation_irba",
            ],
            "exposure_class": ["corporate", "institution", "securitisation"],
            "rwa_pre_floor": [100.0, 30.0, 60.0],
            "rwa_final": [108.0, 30.0, 63.0],
            "sa_rwa": [100.0, 30.0, 90.0],
            "cva_rwa": [11.0] * 3,
            "reporting_any_model_permission": [True] * 3,
            "reporting_floor_applicable": [True] * 3,
        }
    )
    columns = set(frame.columns)
    errors = []
    floor = generate_of_02_01(frame.lazy(), columns, "BASEL_3_1", errors)
    disclosure = generate_cms1(frame.lazy(), columns, "BASEL_3_1", errors)["cms1"]
    assert not errors
    assert floor is not None
    expected = [
        ("0010", 100.0, 100.0),
        ("0020", 30.0, 30.0),
        ("0030", 11.0, 11.0),
        ("0040", 60.0, 90.0),
        ("0080", 201.0, 231.0),
    ]
    for report, own, standardised in ((floor, "0030", "0040"), (disclosure, "c", "d")):
        populated = report.filter(pl.col("row_ref").is_in([row for row, _, _ in expected]))
        assert populated.select("row_ref", own, standardised).rows() == expected


@pytest.mark.parametrize("extension", ["csv", "parquet"])
def test_capital_file_routes_match_the_in_memory_capital_calculation(tmp_path, extension):
    from tests.fixtures.ccr.p843_failed_trade_builder import make_c_failed_trades_frame
    from tests.fixtures.ccr.p849_default_fund_builder import make_combined_b2_b3_b4_frame
    from tests.fixtures.p8_62.cva_hedge_a1_builder import create_perfect_single_name_hedge_frame

    from rwa_calc.contracts.bundles import FailedTradesBundle
    from rwa_calc.engine.loader import CSVLoader, ParquetLoader

    raw = build_raw_data_bundle_cva_a1()
    failed = make_c_failed_trades_frame()
    dfc = make_combined_b2_b3_b4_frame()
    cva = create_cva_a1_counterparty_frame().lazy()
    hedges = create_perfect_single_name_hedge_frame(1e6).lazy()
    cfg = DataSourceConfig.from_registry(extension)
    source = {
        "counterparties": raw.counterparties,
        "facilities": raw.facilities,
        "loans": raw.loans,
        "facility_mappings": raw.facility_mappings,
        "lending_mappings": raw.lending_mappings,
        "ratings": raw.ratings,
        "ccr_trades": raw.ccr.trades.trades,
        "ccr_netting_sets": raw.ccr.netting_sets.netting_sets,
        "ccr_margin_agreements": raw.ccr.margin_agreements.margin_agreements,
        "ccr_collateral": raw.ccr.ccr_collateral.ccr_collateral,
        "cva_counterparties": cva,
        "cva_hedges": hedges,
        "ccr_failed_trades": failed,
        "ccr_default_fund_contributions": dfc,
    }

    def write(name, df):
        path = tmp_path / getattr(cfg, name + "_file")
        path.parent.mkdir(parents=True, exist_ok=True)
        if extension == "csv":
            df.write_csv(path)
        else:
            df.write_parquet(path)

    for name, lf in source.items():
        write(name, lf.collect())
    loader = (CSVLoader if extension == "csv" else ParquetLoader)(tmp_path)
    file_data = loader.load()
    assert file_data.cva_counterparties.collect().height == cva.collect().height
    assert file_data.ccr.failed_trades.failed_trades.collect().height == failed.collect().height
    assert file_data.ccr.default_fund_contributions.collect().height == dfc.collect().height
    memory = replace(
        raw,
        cva_counterparties=cva,
        cva_hedges=hedges,
        ccr=replace(
            raw.ccr, failed_trades=FailedTradesBundle(failed), default_fund_contributions=dfc
        ),
    )
    config = CalculationConfig.basel_3_1(reporting_date=CVA_A1_START_DATE)
    calc = PipelineOrchestrator()
    expected = calc.run_with_data(memory, config)
    actual = calc.run_with_data(file_data, config)
    assert expected.cva_rwa is not None and actual.cva_hedges_recognised is True
    assert actual.cva_rwa == pytest.approx(expected.cva_rwa)
    assert actual.failed_trades_rwa == pytest.approx(expected.failed_trades_rwa)
    for risk in ("CCR_DEFAULT_FUND", "CCR_DERIVATIVE"):

        def amount(result, risk=risk):
            return (
                result.results.filter(pl.col("risk_type") == risk)
                .select(pl.col("rwa_final").sum())
                .collect()
                .item()
            )

        assert amount(expected) > 0
        assert amount(actual) == pytest.approx(amount(expected))
    # A supplied nil population survives independently from an absent optional source.
    for name in (
        "cva_counterparties",
        "cva_hedges",
        "ccr_failed_trades",
        "ccr_default_fund_contributions",
    ):
        write(name, source[name].collect().clear())
    nil = loader.load()
    assert nil.cva_counterparties.collect().is_empty() and nil.cva_hedges.collect().is_empty()
    assert nil.ccr.failed_trades.failed_trades.collect().is_empty()
    assert nil.ccr.default_fund_contributions.collect().is_empty()
    for name in (
        "cva_counterparties",
        "cva_hedges",
        "ccr_failed_trades",
        "ccr_default_fund_contributions",
    ):
        (tmp_path / getattr(cfg, name + "_file")).unlink()
    absent = loader.load()
    assert absent.cva_counterparties is absent.cva_hedges is None
    assert absent.ccr.failed_trades is absent.ccr.default_fund_contributions is None


def test_quarter_controls_place_derivatives_ccp_and_cva_at_the_published_facts(tmp_path):
    from datetime import date

    from tests.fixtures.reporting_ccr_portfolio import build_reporting_ccr_bundle

    from rwa_calc.reporting.corep.ccr_inputs import CCRReportingInputs
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from rwa_filer.model import ReturnHeader
    from rwa_filer.release import resolve_release
    from rwa_filer.validate.structure import check_structure

    end = date(2027, 3, 31)
    source = CCRReportingInputs(
        end,
        pl.DataFrame(
            {
                "month_end": [date(2027, 1, 31), date(2027, 2, 28), end],
                "source_ref": ["JAN", "FEB", "MAR"],
                "long_value": [200.0, 300.0, 400.0],
                "short_value": [50.0, 60.0, 70.0],
                "long_internal_hedges": [20.0, 30.0, 40.0],
                "short_internal_hedges": [10.0, 0.0, 0.0],
                "total_assets": [1000.0, 2000.0, 4000.0],
            }
        ),
        pl.DataFrame(
            {
                "reference_date": [end, end],
                "source_ref": ["GILT-IM", "USD-VM"],
                "book": ["derivative", "derivative"],
                "direction": ["received", "posted"],
                "segregation": ["segregated", "unsegregated"],
                "role": ["im", "vm"],
                "asset_type": ["domestic_sovereign_debt", "foreign_cash"],
                "fair_value": [137.0, 29.0],
            }
        ),
    )
    source.monthly.write_csv(tmp_path / "ccr_monthly_size.csv")
    source.collateral.write_parquet(tmp_path / "ccr_collateral_fair_values.parquet")
    controls = CCRReportingInputs.from_directory(tmp_path, end)
    data = build_reporting_ccr_bundle()
    result = PipelineOrchestrator().run_with_data(
        data, CalculationConfig.basel_3_1(reporting_date=end)
    )
    generator = COREPGenerator()
    unfed = generator.generate_from_lazyframe(result.results, framework="BASEL_3_1")
    assert unfed.c34_01 is None and unfed.c34_08 is None
    assert any("C 34.01" in message for message in unfed.missing_reporting_inputs)
    reports = generator.generate_from_lazyframe(
        result.results, framework="BASEL_3_1", ccr_reporting_inputs=controls
    )
    canonical = build_canonical_return(
        reports,
        ReturnHeader(entity_identifier="5493001KJTIIGC8Y1R12", reference_date=end, module="PRA001"),
    ).canonical
    facts = canonical.facts

    def value(table, row, col, sheet=None):
        mask = (pl.col("table") == table) & (pl.col("row") == row) & (pl.col("column") == col)
        if sheet is not None:
            mask &= pl.col("sheet") == sheet
        return facts.filter(mask).item(0, "value")

    assert value("C34.01.01.01", "0010", "0010") == 180
    assert value("C34.01.01.01", "0010", "0020") == 40
    assert value("C34.01.01.01", "0050", "0030") == pytest.approx(0.22)
    assert value("C34.08.01.01", "0030", "0010") == 137
    assert value("C34.08.01.02", "0020", "0080") == 29
    book = result.results.filter(pl.col("risk_type") == "CCR_DERIVATIVE").collect()
    for sheet, pop in (("0001", book), ("0002", book.filter(pl.col("cp_entity_type") != "ccp"))):
        assert value("C34.02.01.01", "0030", "0170", sheet) == pytest.approx(pop["ead_final"].sum())
        assert value("C34.02.01.01", "0030", "0200", sheet) == pytest.approx(pop["rwa_final"].sum())
        assert value("C34.02.01.01", "0030", "0020", sheet) == pop["ccr_trade_count"].sum()
    assert value("C34.03.01.01", "0010", "0030", "0001") == book["ccr_trade_count"].sum()
    ccp = book.filter(pl.col("cp_entity_type") == "ccp")
    assert value("C34.10.01.01", "0020", "0010") == pytest.approx(ccp["ead_final"].sum())
    assert value("OF25.01.01.03", "0010", "0010") == pytest.approx(result.cva_rwa)
    assert value("OF25.02.01.02", "0040", "0010") == pytest.approx(result.cva_rwa / 12.5)
    assert facts.filter(pl.col("table").str.starts_with("C34.04")).is_empty()
    structure = check_structure(canonical, resolve_release("PRA001", "4.1.1").pack)
    assert not any(
        finding.code == "STR006" and ("C34" in str(finding) or "OF25" in str(finding))
        for finding in structure
    )
    with pytest.raises(ValueError, match="three month-ends"):
        replace(controls, monthly=controls.monthly.head(2)).monthly_size()
