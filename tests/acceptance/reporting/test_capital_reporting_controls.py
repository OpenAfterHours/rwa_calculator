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
from tests.fixtures.raw_bundle import seal_raw_table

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

    if raw.lending_mappings is not None:
        source["lending_mappings"] = raw.lending_mappings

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

    from tests.fixtures.ccr.sft_bundle_builder import build_sft_bundle_a11
    from tests.fixtures.reporting_ccr_portfolio import CP_INST, CP_QCCP, build_reporting_ccr_bundle

    from rwa_calc.contracts.edges import RAW_TABLE_EDGES, SFT_TABLE_EDGES, reseal_with, seal
    from rwa_calc.reporting.corep.ccr_inputs import CCRReportingInputs
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from rwa_filer.model import ReturnHeader
    from rwa_filer.release import resolve_release
    from rwa_filer.validate.returns import validate_return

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
    sft = build_sft_bundle_a11()
    sft = replace(
        sft,
        trades=replace(
            sft.trades,
            sft_trades=reseal_with(
                sft.trades.sft_trades,
                {"counterparty_reference": pl.lit(CP_INST)},
                SFT_TABLE_EDGES["sft_trades"],
            ),
        ),
    )
    data = build_reporting_ccr_bundle()
    initial_margin = data.loans.with_columns(
        pl.lit("CCP-IM-BOOKED").alias("loan_reference"),
        pl.lit(CP_QCCP).alias("counterparty_reference"),
        pl.lit(150.0).alias("drawn_amount"),
    )
    data = replace(
        data, sft=sft, loans=seal(pl.concat([data.loans, initial_margin]), RAW_TABLE_EDGES["loans"])
    )
    result = PipelineOrchestrator().run_with_data(
        data, CalculationConfig.basel_3_1(reporting_date=end)
    )
    generator = COREPGenerator()
    unfed = generator.generate_from_lazyframe(result.results, framework="BASEL_3_1")
    assert unfed.c34_01 is None and unfed.c34_08 is None
    assert any("C 34.01" in message for message in unfed.missing_reporting_inputs)
    assert any("signed netting-set CMV" in message for message in unfed.missing_reporting_inputs)
    book = result.results.filter(pl.col("risk_type") == "CCR_DERIVATIVE").collect()
    sfts = result.results.filter(pl.col("risk_type") == "CCR_SFT").collect()
    assert sfts.height == 1
    netting = pl.concat([book, sfts], how="diagonal_relaxed").select(
        pl.lit(end).alias("reference_date"),
        pl.col("source_netting_set_id").alias("source_ref"),
        pl.col("source_netting_set_id").alias("netting_set_id"),
        (pl.col("ead_final") + 3).alias("pre_crm_exposure"),
        (pl.col("ead_final") + 2).alias("post_crm_exposure"),
        pl.lit(False).alias("wrong_way_risk"),
        pl.col("ccr_cmv").fill_null(-157.0).alias("market_value"),
        pl.lit("CSA-3").alias("margin_agreement_id"),
        pl.when(pl.col("risk_type") == "CCR_SFT").then(0.0).otherwise(1.0).alias("vm_signed"),
        pl.lit(-2.0).alias("nica_signed"),
    )
    netting.write_csv(tmp_path / "ccr_netting_controls.csv")
    driver_rows = []
    for row in book.iter_rows(named=True):
        trade = row["ccr_trade_detail"][0]
        net = row["source_netting_set_id"]
        is_ccp = row["cp_entity_type"] == "ccp"
        base = {
            "reference_date": end,
            "source_ref": net,
            "netting_set_id": net,
            "trade_id": trade["trade_id"],
            "risk_category": "interest_rate",
            "hedging_set": trade["hedging_set"],
            "currency": "GBP",
            "second_currency": None,
            "reference_type": None,
            "commodity_group": None,
            "hedging_set_addon": row["addon_aggregate"],
        }
        driver_rows.append(base)
        if is_ccp:
            driver_rows.append(
                {
                    **base,
                    "risk_category": "fx",
                    "currency": "USD",
                    "second_currency": "EUR",
                    "hedging_set": "FX-EUR-USD",
                    "hedging_set_addon": 0.0,
                }
            )
    pl.DataFrame(driver_rows).write_csv(tmp_path / "ccr_trade_risk_drivers.csv")
    cp = book.filter(pl.col("cp_entity_type") == "ccp").row(0, named=True)
    booked_im = (
        result.results.filter(pl.col("exposure_reference") == "CCP-IM-BOOKED")
        .collect()
        .row(0, named=True)
    )
    assert booked_im["rwa_final"] > 0
    venue = {
        "reference_date": end,
        "source_ref": "CCP-TRADE-1",
        "counterparty_reference": cp["counterparty_reference"],
        "netting_set_id": cp["source_netting_set_id"],
        "ccp_kind": "qccp",
        "position": "exchange_traded",
        "exposure": cp["ead_final"],
        "rwea": cp["rwa_final"],
    }
    pl.DataFrame(
        [
            venue,
            {
                **venue,
                "source_ref": "CCP-IM",
                "netting_set_id": None,
                "position": "unsegregated_im",
                "exposure": 150.0,
                "rwea": booked_im["rwa_final"],
                "capital_exposure_reference": "CCP-IM-BOOKED",
            },
        ]
    ).write_parquet(tmp_path / "ccr_ccp_positions.parquet")
    controls = CCRReportingInputs.from_directory(tmp_path, end)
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
    assert reports.missing_reporting_inputs == []
    assert value("C34.03.01.01", "0020", "0030", "0001") == 1
    assert value("C34.03.01.01", "0060", "0030", "0001") == 1

    def currency(row, col):
        return facts.filter(
            (pl.col("table") == "C34.03.01.01") & (pl.col("row") == row) & (pl.col("column") == col)
        ).item(0, "text_value")

    assert (currency("0140", "0010"), currency("0140", "0020")) == ("eba_CU:EUR", "eba_CU:USD")
    assert currency("0070", "0010") == "eba_CU:GBP"
    assert value("C34.02.01.01", "0090", "0170", "0001") == pytest.approx(sfts["ead_final"].sum())
    assert value("C34.02.01.01", "0030", "0150", "0001") == pytest.approx(
        book["ead_final"].sum() + 6.0
    )
    assert value("C34.02.01.01", "0030", "0060", "0001") == pytest.approx(2.0)
    assert value("C34.02.01.01", "0090", "0050", "0001") == 157.0
    assert value("C34.10.01.01", "0040", "0010") == pytest.approx(cp["ead_final"])
    assert value("C34.10.01.01", "0080", "0010") == 150.0
    assert value("C34.10.01.01", "0010", "0020") == pytest.approx(
        cp["rwa_final"] + booked_im["rwa_final"]
    )
    controls.monthly[0, "source_ref"] = "later revision"
    _check_ccr_lineage(result.results, reports)
    assert value("OF25.01.01.03", "0010", "0010") == pytest.approx(result.cva_rwa)
    assert value("OF25.02.01.02", "0040", "0010") == pytest.approx(result.cva_rwa / 12.5)
    assert facts.filter(pl.col("table").str.starts_with("C34.04")).is_empty()
    checked = validate_return(canonical, resolve_release("PRA001", "4.1.1").pack)
    assert not checked.structure
    assert checked.report is not None
    outcomes = {r.rule_id: r.status for r in checked.report.results}
    for rule in ("v09801_m", "v09804_m", "v09808_m", "v09845_m", "v09849_m"):
        assert outcomes[rule] == "PASS", rule
    assert not [
        r.rule_id
        for r in checked.report.results
        if r.status == "FAIL" and any(t.startswith(("C34", "OF25")) for t in r.tables)
    ]
    with pytest.raises(ValueError, match="cover every calculated trade"):
        generator.generate_from_lazyframe(
            result.results,
            framework="BASEL_3_1",
            ccr_reporting_inputs=replace(controls, risk_drivers=controls.risk_drivers.head(1)),
        )
    with pytest.raises(ValueError, match="trade venue breakdown"):
        generator.generate_from_lazyframe(
            result.results,
            framework="BASEL_3_1",
            ccr_reporting_inputs=replace(
                controls,
                ccp_positions=controls.ccp_positions.with_columns(
                    (
                        pl.col("exposure")
                        + (pl.col("position") == "exchange_traded").cast(pl.Float64)
                    ).alias("exposure")
                ),
            ),
        )
    with pytest.raises(ValueError, match="three month-ends"):
        replace(controls, monthly=controls.monthly.head(2)).monthly_size()


@pytest.mark.parametrize("method", ["reduced_ba_cva", "full_ba_cva"])
def test_covered_sft_cva_is_sourced_reconciled_and_filed(tmp_path, method):
    from datetime import date

    from rwa_calc.reporting.corep.ccr_inputs import CCRReportingInputs
    from rwa_calc.reporting.corep.cva import generate_cva

    end = date(2027, 3, 31)
    source = pl.DataFrame(
        {
            "reference_date": [end],
            "source_ref": ["CVA-DESK-Q1"],
            "method": [method],
            "calculation_basis": [
                "Independent SFT-only BA calculation, same reporting date and adjustments"
            ],
            "capital": [1.25],
            "rwea": [15.625],
        }
    )
    source.write_csv(tmp_path / "cva_sft_attribution.csv")
    controls = CCRReportingInputs.from_directory(tmp_path, end)
    summary = pl.DataFrame(
        {
            "risk_type": ["CCR_SFT", "CCR_DERIVATIVE"],
            "cva_sft_covered": [True, False],
            "cva_rwa": [20.0, 20.0],
            "cva_capital": [1.6, 1.6],
            "cva_k_reduced": [3.0, 3.0],
            "cva_systematic": [1.0, 1.0],
            "cva_idiosyncratic": [8.0, 8.0],
        }
    )
    if method == "full_ba_cva":
        summary = summary.with_columns(
            cva_k_full=pl.lit(2.5),
            cva_k_hedged=pl.lit(2.0),
            cva_hedged_systematic=pl.lit(1.0),
            cva_hedged_idiosyncratic=pl.lit(3.0),
            cva_misalignment=pl.lit(0.0),
        )

    def produce(frame, inputs):
        return generate_cva(frame.lazy(), set(frame.columns), "BASEL_3_1", inputs)["of25_summary"]

    incomplete = produce(summary, None)
    assert incomplete.filter(pl.col("row_ref") == "0010").item(0, "0020") is None
    reported = produce(summary, controls)
    active = "0030" if method == "full_ba_cva" else "0040"
    for row in ("0010", active):
        entry = reported.filter(pl.col("row_ref") == row)
        assert entry.item(0, "0020") == 15.625
        assert entry.item(0, "0040") == 1.25
    with pytest.raises(ValueError, match="entire calculated"):
        produce(summary.head(1), controls)
    with pytest.raises(ValueError, match="reconciliation"):
        produce(summary, replace(controls, sft_cva=source.with_columns(rwea=pl.lit(15.0))))


def test_firm_with_non_credit_models_reports_cms1_and_of0201_with_cva_once():
    from datetime import date

    from tests.fixtures.reporting_ccr_portfolio import build_reporting_ccr_bundle

    result = PipelineOrchestrator().run_with_data(
        build_reporting_ccr_bundle(),
        CalculationConfig.basel_3_1(
            reporting_date=date(2027, 3, 31), uses_non_credit_internal_models=True
        ),
    )
    regulatory = COREPGenerator().generate_from_lazyframe(result.results, framework="BASEL_3_1")
    disclosure = Pillar3Generator().generate_from_lazyframe(result.results, framework="BASEL_3_1")
    assert disclosure.cms2 is None and disclosure.cms1 is not None
    assert regulatory.of_02_01 is not None
    assert result.cva_rwa > 0
    assert disclosure.cms1.filter(pl.col("row_ref") == "0030").item(0, "c") == pytest.approx(
        result.cva_rwa
    )
    assert regulatory.of_02_01.filter(pl.col("row_ref") == "0030").item(0, "0030") == pytest.approx(
        result.cva_rwa
    )
    assert disclosure.cms1.filter(pl.col("row_ref") == "0080").item(0, "c") == pytest.approx(
        regulatory.c_02_00.filter(pl.col("row_ref") == "0010").item(0, "0010")
    )


@pytest.mark.parametrize(
    ("register", "expected_permission"), [("populated", True), ("empty", False), ("config", True)]
)
def test_model_permission_never_changes_exposure_count_on_projection(register, expected_permission):
    run = next(r for r in RUNS if r.portfolio == "rich" and r.framework == "BASEL_3_1")
    raw = run.build_bundle()
    if register == "empty":
        raw = replace(
            raw,
            model_permissions=seal_raw_table(raw.model_permissions.limit(0), "model_permissions"),
        )
    elif register == "config":
        raw = replace(raw, model_permissions=None)
    ledger = PipelineOrchestrator().run_with_data(raw, run.build_config()).results
    loan = ledger.filter(pl.col("exposure_reference") == "RP-LN-RRE")
    full = loan.collect()
    assert full.get_column("reporting_credit_model_permission").to_list() == [expected_permission]
    # An investor extracting just the monetary columns must still get one £400k loan.
    amounts = ["exposure_reference", "ead_final"]
    assert full.select(amounts).rows() == [("RP-LN-RRE", 400_000)]
    assert loan.select(amounts).collect().equals(full.select(amounts))


def _check_ccr_lineage(results, reports):
    """Tie every emitted numeric cell to the quarter's reconciled source grain."""
    from types import SimpleNamespace

    from rwa_calc.reporting.lineage import sheet_lineage

    run = SimpleNamespace(framework="BASEL_3_1", scan_results=lambda: results)
    for template, frames in (
        ("c34_01", {None: reports.c34_01}),
        ("c34_02", reports.c34_02),
        ("c34_03", reports.c34_03),
        ("c34_08", {None: reports.c34_08}),
        ("c34_10", {None: reports.c34_10}),
    ):
        assert frames
        for sheet, frame in frames.items():
            resolver = sheet_lineage(run, template, sheet, corep_bundle=reports)
            assert resolver is not None, (template, sheet)
            for row in frame.iter_rows(named=True):
                for col, value in row.items():
                    if not isinstance(value, float):
                        continue
                    cell = resolver.cell(row["row_ref"], col)
                    key = (template, sheet, row["row_ref"], col)
                    assert cell is not None, key
                    assert cell.cell_value == value, key
                    if cell.query.metric != "ratio":
                        assert cell.contribution_total == pytest.approx(value), key
    margin = sheet_lineage(run, "c34_02", "all", corep_bundle=reports).cell("0030", "0060")
    assert margin.total_rows == 1
    assert margin.rows["margin_agreement_id"].item() == "CSA-3"
    assert len(margin.rows["source_ref"][0]) == 2
    initial = sheet_lineage(run, "c34_10", corep_bundle=reports).cell("0080", "0020")
    assert initial.rows["capital_exposure_reference"].item() == "CCP-IM-BOOKED"
    trade = sheet_lineage(run, "c34_03", "sa_ccr", corep_bundle=reports).cell("0020", "0030")
    assert trade.rows["trade_id"].item()
    assert sheet_lineage(run, "c34_01") is None
    assert sheet_lineage(run, "c34_04", corep_bundle=reports) is None
    month = sheet_lineage(run, "c34_01", corep_bundle=reports).cell("0010", "0030")
    assert month.rows["source_ref"].item() == "JAN"
