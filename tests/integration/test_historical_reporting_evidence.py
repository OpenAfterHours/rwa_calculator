"""Annex II 3.3.7–8: head counts and rates come from dated obligations and events."""

from datetime import date

import polars as pl
import pytest

from rwa_calc.reporting.evidence import ReportingEvidence
from rwa_calc.reporting.history import backtesting_tables

END = date(2027, 12, 31)
LEAF = "corporate_non_sme_firb"


def history():
    cohorts, defaults = [], []
    for year in range(2022, 2027):
        for obligor in range(5):
            cohorts.append(
                {
                    "opening_date": date(year, 12, 31),
                    "obligor": str(obligor),
                    "sheet": LEAF,
                    "model": "M",
                    "pd_pre": 0.02,
                    "pd_post": 0.021,
                    "ead": 100.0,
                    "opening_default": False,
                    "grade": "G",
                }
            )
            if obligor < year - 2022:
                defaults.append({"obligor": str(obligor), "event_date": date(year + 1, 3, 1)})
    # A second loan to the same obligor does not create another obligor.
    cohorts.append(dict(cohorts[-1]))
    # A cure followed by a second default and a late entrant cannot add two defaults.
    defaults.extend(
        [
            {"obligor": "0", "event_date": date(2027, 11, 1)},
            {"obligor": "new", "event_date": date(2027, 6, 1)},
        ]
    )
    return ReportingEvidence(
        reference_date=END,
        previous_submission=date(2027, 9, 30),
        entity="BANK",
        basis="solo",
        effective_from=date(2022, 1, 1),
        effective_to=END,
        source="risk committee",
        approved_by="CRO",
        irb_permission=True,
        geography_required=True,
        ecai_mapping=True,
        cohorts=pl.from_dicts(cohorts),
        defaults=pl.from_dicts(defaults),
        observations=pl.from_dicts(
            [
                {
                    "period_start": date(y, 12, 31),
                    "period_end": date(y + 1, 12, 31),
                    "complete": True,
                    "source": f"observed annual defaults {y}",
                    "approved_by": "Model validation",
                }
                for y in range(2022, 2027)
            ]
        ),
        ratings=pl.from_dicts(
            [
                {
                    "model": "M",
                    "grade": "G",
                    "range_id": "1.25–2.75",
                    "pd_lower": 0.0125,
                    "pd_upper": 0.0275,
                    "agency": agency,
                    "rating": rating,
                    "effective_from": date(2021, 1, 1),
                    "effective_to": END,
                }
                for agency, rating in [("x267", "Aa1"), ("x268", "AA+")]
            ]
        ),
    )


def test_opening_cohort_and_default_events_determine_backtesting():
    fixed, graded, agencies = backtesting_tables(history())
    row = fixed[LEAF].filter(pl.col("row_ref") == "0090").row(0, named=True)
    assert [row[col] for col in ("0010", "0020", "0030", "0040", "0050")] == pytest.approx(
        [0.021, 5, 4, 0.8, 0.4]
    )
    row = graded[LEAF].row(0, named=True)
    assert row["0005"] == "1.25–2.75"
    assert row["0050"] == pytest.approx(0.4)
    assert {k: v["0006"].item() for k, v in agencies.items() if k.startswith(LEAF + "|")} == {
        LEAF + "|x267": "Aa1",
        LEAF + "|x268": "AA+",
    }


def _test_book(tmp_path, evidence):
    from dataclasses import replace

    from tests.unit.api.test_export_filing_package import _response

    return replace(
        _response(tmp_path, "BASEL_3_1"),
        reporting_date=END,
        reporting_entity="BANK",
        reporting_basis="solo",
        reporting_evidence=evidence,
    )


def test_typed_ranges_and_two_agencies_round_trip_through_public_filing_export(tmp_path):
    from dataclasses import replace

    from rwa_calc.api.export import ResultExporter
    from rwa_filer.model import CanonicalReturn
    from rwa_filer.xbrl.reader import read_instance
    from rwa_filer.xbrl.writer import write_instance

    response = _test_book(tmp_path, history())
    outcome = ResultExporter().export_filing_package(
        response, tmp_path / "filing", entity_identifier="5493001KJTIIGC8Y1R12", reference_date=END
    )
    canon = outcome.mapping.canonical
    assert outcome.mapping.perimeter_findings and not outcome.written
    codes = ["OF08.05.01.01", "OF08.05.01.02"]
    subset = CanonicalReturn.from_frame(
        canon.header, canon.facts.filter(pl.col("table").is_in(codes))
    )
    assert set(subset.tables) == set(codes)
    assert set(subset.table_facts(codes[1])["open_key"]) == {"x267", "x268"}
    assert set(subset.table_facts(codes[1]).filter(pl.col("column") == "0006")["text_value"]) == {
        "Aa1",
        "AA+",
    }
    assert set(subset.table_facts(codes[0]).filter(pl.col("column") == "0005")["text_value"]) == {
        "1.25–2.75"
    }
    instance = write_instance(replace(subset, indicators=None), taxonomy="4.1.1")
    reading = read_instance(instance.content, taxonomy="4.1.1")
    assert set(
        reading.ret.table_facts(codes[1]).filter(pl.col("column") == "0006")["text_value"]
    ) == {"Aa1", "AA+"}


def test_quarterly_country_totals_original_classes_exits_and_signed_nil():
    from dataclasses import replace

    from rwa_calc.reporting.geographic_movements import apply_geographic_movements

    data = [
        (1, "prior", "2027-09-30", "default", 70.0, "sa"),
        (2, "quarter", "2027-10-01", "default", 100.0, "sa"),
        (3, "quarter", "2027-11-03", "write_off", 17.0, "sa"),
        (4, "unrelated", "2027-11-05", "write_off", 13.0, "sa"),
        (5, "quarter", "2027-10-20", "credit_adjustment", 9.0, "sa"),
        (6, "prior", "2027-12-31", "additional_value_adjustment", 8.0, "sa"),
        (7, "irb", "2027-12-31", "default", 25.0, "irb"),
        (8, "irb", "2028-01-01", "write_off", 99.0, "irb"),
    ]
    movements = pl.from_dicts(
        [
            {
                "event_id": str(i),
                "exposure": exp,
                "event_date": date.fromisoformat(dt),
                "kind": kind,
                "amount": amount,
                "country": "GB" if mode == "sa" else "US",
                "approach": mode,
                "original_class": "corporate_sme",
            }
            for i, exp, dt, kind, amount, mode in data
        ]
    )
    evidence = replace(history(), movements=movements)
    sa, irb = apply_geographic_movements({}, {}, evidence)
    for name in ("TOTAL", "GB"):
        for ref in ("0070", "0075", "0170"):
            assert sa[name].filter(pl.col("row_ref") == ref).select(
                "0040", "0060", "0061", "0070"
            ).row(0) == (100.0, 30.0, 8.0, 26.0)
    for name in ("TOTAL", "US"):
        assert irb[name].filter(pl.col("row_ref") == "0150").select("0040", "0060", "0070").row(
            0
        ) == (25, 0, 0)
    below, _ = apply_geographic_movements({}, {}, replace(evidence, geography_required=False))
    assert set(below) == {"TOTAL"}
    nil, _ = apply_geographic_movements(sa, {}, replace(evidence, movements=movements.head(0)))
    assert nil["TOTAL"]["0040"].sum() == 0


def test_permission_distinguishes_irb_firm_holding_only_sa_from_sa_firm(tmp_path):
    from dataclasses import replace

    from rwa_calc.reporting.corep.generator import COREPGenerator
    from rwa_calc.reporting.pillar3.generator import Pillar3Generator

    response = _test_book(tmp_path, history())
    approved = COREPGenerator().generate(response)
    assert approved.c08_07 is not None
    disclosed = Pillar3Generator().generate(response)
    reported = (
        disclosed.cr9["foundation_irb - corporate_other_non_sme"]
        .filter(pl.col("row_ref") == "18")
        .row(0, named=True)
    )
    assert [reported[c] for c in ("c", "d", "e", "f", "g", "h")] == [5, 4, 40, None, 2.1, 40]
    sa = replace(
        response,
        reporting_evidence=replace(
            history(), irb_permission=False, ecai_mapping=False, geography_required=False
        ),
    )
    g = COREPGenerator().generate(sa)
    assert g.c08_07 is None and not g.c08_05 and not g.c08_05_agencies
    assert set(g.c09_01) <= {"TOTAL"}
    assert not Pillar3Generator().generate(sa).cr9
    missing = COREPGenerator().generate(replace(response, reporting_evidence=None))
    assert not missing.c08_05 and any("opening cohort" in err for err in missing.errors)


def test_missing_historical_series_is_unknown():
    from dataclasses import replace

    evidence = history()
    assert evidence.cohorts is not None
    partial = replace(
        evidence, cohorts=evidence.cohorts.filter(pl.col("opening_date").dt.year() == 2026)
    )
    fixed, _, _ = backtesting_tables(partial)
    assert fixed[LEAF]["0050"].null_count() == fixed[LEAF].height
    fixed, _, _ = backtesting_tables(replace(partial, defaults=None))
    assert all(fixed[LEAF][c].null_count() == fixed[LEAF].height for c in ("0030", "0040", "0050"))


def test_signed_contributors_reconcile_by_entity_basis_and_risk():
    from dataclasses import replace

    from rwa_calc.reporting.corep.generator import COREPGenerator
    from tests.fixtures.recon_ledger import with_reporting_ledger
    from tests.unit.reporting.corep.test_c02_00 import _c02_b31_results_with_floor, _summary

    gen = COREPGenerator()
    input_tank = with_reporting_ledger(_c02_b31_results_with_floor())
    base = gen.generate_from_lazyframe(
        input_tank, framework="BASEL_3_1", output_floor_summary=_summary()
    )

    def cell(frame, ref, col):
        return frame.filter(pl.col("row_ref") == ref)[col].item()

    ledger = pl.from_dicts(
        [
            {
                "risk": risk,
                "reference_date": END,
                "entity": "BANK",
                "basis": "solo",
                "source": "finance close",
                "approved_by": "FC",
                "own_modelled": model,
                "own_standardised": sa,
                "standardised_floor": sta,
            }
            for risk, model, sa, sta in (
                ("market", 10.0, 5.0, 25.0),
                ("operational", 0.0, 3.0, 3.0),
                ("settlement", 0.0, 0.0, 0.0),
            )
        ]
    )
    expected_u = cell(base.c_02_00, "0010", "0010") + 18
    expected_s = cell(base.of_02_01, "0080", "0040") + 28
    ev = replace(
        history(),
        contributors=ledger,
        expected_u_trea=expected_u,
        expected_s_trea=expected_s,
        floor_adjustment=2.0,
    )

    def run(evidence):
        return gen.generate_from_lazyframe(
            input_tank,
            framework="BASEL_3_1",
            output_floor_summary=_summary(),
            reporting_evidence=evidence,
        )

    g = run(ev)
    assert cell(g.c_02_00, "0010", "0010") == expected_u
    assert cell(g.c_02_00, "0520", "0010") == 15
    assert cell(g.c_02_00, "0520", "0020") == 25
    assert cell(g.of_02_01, "0080", "0040") == expected_s
    assert cell(g.c_02_00, "0010", "0030") == expected_s * 0.725 + 2
    from rwa_calc.reporting.pillar3.generator import Pillar3Generator

    disclosed = Pillar3Generator().generate_from_lazyframe(
        input_tank, framework="BASEL_3_1", reporting_evidence=ev
    )
    assert disclosed.cms1 is not None, disclosed.errors
    assert cell(disclosed.cms1, "0080", "c") == expected_u
    assert cell(disclosed.cms1, "0080", "d") == expected_s
    assert cell(disclosed.cms1, "0050", "c") == 15
    assert not any(err.startswith("OF 02:") for err in g.errors)
    for bad, reason in (
        (replace(ev, expected_u_trea=1), "does not reconcile"),
        (replace(ev, contributors=ledger.with_columns(pl.lit("group").alias("basis"))), "basis"),
        (
            replace(ev, contributors=ledger.with_columns(pl.lit("credit").alias("risk"))),
            "unsupported",
        ),
    ):
        withheld = run(bad)
        assert withheld.c_02_00 is None and withheld.of_02_01 is None
        assert any(reason in error for error in withheld.errors)


def test_effective_indicator_decisions_remain_distinct_from_produced_data(tmp_path):
    from dataclasses import replace

    from rwa_calc.api.export import ResultExporter

    register = pl.from_dicts(
        [
            {
                "indicator": i,
                "filed": flag,
                "rule": "Annex II 3.3",
                "decision_basis": "IRB permission 123 and approved Article 180 model policy",
                "source": "FIN-47",
                "approved_by": "Head of reporting",
                "effective_from": date(2027, 1, 1),
                "effective_to": date(2027, 12, 31),
            }
            for i, flag in (("OF08.05.01", True), ("C34.04.01", False), ("OF08.07.01", False))
        ]
    )
    ev = replace(history(), decisions=register)
    output = ResultExporter().export_filing_package(
        _test_book(tmp_path, ev),
        tmp_path / "filing",
        entity_identifier="5493001KJTIIGC8Y1R12",
        reference_date=END,
    )
    assert output.mapping.canonical.indicators == {
        "OF08.05.01": True,
        "C34.04.01": False,
        "OF08.07.01": False,
    }
    assert any(
        "OF08.07.01: approved filing decision False" in reason
        for reason in output.mapping.perimeter_findings
    )
    assert not output.is_submittable
    with pytest.raises(ValueError, match="source and approval"):
        replace(
            ev, decisions=register.with_columns(pl.lit("").alias("approved_by"))
        ).indicator_decisions()


@pytest.mark.parametrize("fmt", ["parquet", "csv"])
def test_dated_file_tanks_are_available_on_calculation_response(tmp_path, fmt):
    import json
    from dataclasses import asdict

    from rwa_calc.api.service import CreditRiskCalc
    from tests.fixtures.api_validation.build_mandatory_only import write_mandatory_minimum

    # Carry exactly the optional source directory the public file-based service reads.
    root = tmp_path / "reporting"
    root.mkdir()
    ev = history()
    fields = asdict(ev)
    for name in (
        "cohorts",
        "nominations",
        "defaults",
        "observations",
        "ratings",
        "movements",
        "decisions",
        "contributors",
    ):
        source = fields.pop(name)
        if source is not None:
            (source.write_parquet if fmt == "parquet" else source.write_csv)(root / f"{name}.{fmt}")
    (root / "perimeter.json").write_text(json.dumps(fields, default=str))
    write_mandatory_minimum(tmp_path)
    if fmt == "csv":
        for path in tmp_path.glob("*/*.parquet"):
            if path.parent != root:
                pl.read_parquet(path).write_csv(path.with_suffix(".csv"))
    service = CreditRiskCalc(
        data_path=tmp_path,
        framework="BASEL_3_1",
        reporting_date=END,
        data_format=fmt,
        cache_dir=tmp_path / "cache",
    )
    response = service.calculate()
    assert response.success, response.errors
    assert response.reporting_evidence is not None
    fixed, _, _ = backtesting_tables(response.reporting_evidence)
    assert fixed[LEAF].filter(pl.col("row_ref") == "0090")["0050"].item() == pytest.approx(0.4)


def test_existing_default_and_uncovered_year_are_not_new_defaults_or_evidence():
    from dataclasses import replace

    ev = history()
    opening_existing = ev.cohorts.filter(pl.col("obligor") == "0").with_columns(
        pl.lit("already").alias("obligor"),
        pl.lit(True).alias("opening_default"),
        pl.lit(1.0).alias("pd_pre"),
        pl.lit(1.0).alias("pd_post"),
    )
    fixed, _, _ = backtesting_tables(
        replace(ev, ecai_mapping=False, cohorts=pl.concat([ev.cohorts, opening_existing]))
    )
    existing = fixed[LEAF].filter(pl.col("row_ref") == "0170").row(0, named=True)
    assert (existing["0020"], existing["0030"], existing["0040"], existing["0050"]) == (
        1,
        0,
        None,
        None,
    )
    uncovered = replace(
        ev, observations=ev.observations.filter(pl.col("period_start").dt.year() != 2023)
    )
    fixed, _, _ = backtesting_tables(uncovered)
    this_year = fixed[LEAF].filter(pl.col("row_ref") == "0090").row(0, named=True)
    assert this_year["0040"] == pytest.approx(0.8) and this_year["0050"] is None


def test_geo_flows_survive_canonical_mapping_and_quarterly_threshold(tmp_path):
    from dataclasses import replace

    from rwa_calc.api.export import ResultExporter
    from rwa_calc.reporting.corep.generator import COREPGenerator

    movement = pl.from_dicts(
        [
            {
                "event_id": "M1",
                "exposure": "exited",
                "event_date": date(2027, 11, 5),
                "kind": "default",
                "amount": 42.0,
                "country": "GB",
                "approach": "sa",
                "original_class": "corporate",
            },
            {
                "event_id": "M2",
                "exposure": "exited",
                "event_date": date(2027, 12, 10),
                "kind": "write_off",
                "amount": 13.0,
                "country": "GB",
                "approach": "sa",
                "original_class": "corporate",
            },
        ]
    )
    evidence = replace(history(), movements=movement, geography_required=False)
    response = _test_book(tmp_path, evidence)
    produced = COREPGenerator().generate(response)
    assert set(produced.c09_01) == {"TOTAL"}
    outcome = ResultExporter().export_filing_package(
        response, tmp_path / "return", entity_identifier="5493001KJTIIGC8Y1R12", reference_date=END
    )
    facts = outcome.mapping.canonical.table_facts("OF09.01.01.01")
    assert set(facts["open_key"].drop_nulls()) == {"x1"}
    for col, amount in [("0040", 42.0), ("0060", 13.0), ("0070", 13.0)]:
        assert facts.filter((pl.col("row") == "0070") & (pl.col("column") == col))[
            "value"
        ].item() == pytest.approx(amount)


def test_signed_nil_positive_filing_indicator_is_distinct_from_unknown_or_negative(tmp_path):
    from dataclasses import replace

    from rwa_calc.api.export import ResultExporter
    from rwa_filer.model import CanonicalReturn
    from rwa_filer.xbrl.reader import read_instance
    from rwa_filer.xbrl.writer import write_instance

    records = pl.from_dicts(
        [
            {
                "indicator": code,
                "filed": filed,
                "nil_return": nil,
                "rule": "BoE Filing Manual 1.7",
                "decision_basis": "Approved annual template decision",
                "source": "Finance return 47",
                "approved_by": "FC",
                "effective_from": date(2027, 1, 1),
                "effective_to": END,
            }
            for code, filed, nil in (
                ("C34.04.01", True, True),
                ("C34.03.01", True, False),
                ("C34.01.01", False, False),
                ("OF08.05.01", True, True),
            )
        ]
    )
    response = _test_book(tmp_path, replace(history(), decisions=records))
    result = ResultExporter().export_filing_package(
        response, tmp_path / "return", reference_date=END, entity_identifier="5493001KJTIIGC8Y1R12"
    )
    findings = result.mapping.perimeter_findings
    assert not any(
        reason.startswith("C34.04.01:") or reason.startswith("C34.01.01:") for reason in findings
    )
    assert any(reason.startswith("C34.03.01: approved filing decision True") for reason in findings)
    assert any(reason.startswith("OF08.05.01: signed nil return conflicts") for reason in findings)
    ret = result.mapping.canonical
    assert "C34.03.01" not in ret.indicators and "OF08.05.01" not in ret.indicators
    assert (
        result.mapping.perimeter_register.filter(pl.col("indicator") == "C34.03.01")["filed"].item()
        is True
    )
    sample = CanonicalReturn.from_frame(
        ret.header,
        ret.table_facts("OF08.05.01.02"),
        indicators={"OF08.05.01": True, "C34.04.01": True, "C34.01.01": False},
    )
    written = write_instance(sample, taxonomy="4.1.1")
    assert read_instance(written.content, taxonomy="4.1.1").ret.indicators == sample.indicators


def test_each_effective_nominated_agency_has_an_equivalent_for_each_internal_range(tmp_path):
    from dataclasses import replace

    from rwa_calc.api.export import ResultExporter
    from rwa_calc.reporting.corep.generator import COREPGenerator

    ev = history()
    higher = ev.cohorts.with_columns(
        (pl.col("obligor") + "-high").alias("obligor"),
        pl.lit("H").alias("grade"),
        pl.lit(0.051).alias("pd_pre"),
        pl.lit(0.052).alias("pd_post"),
    )
    high_maps = ev.ratings.with_columns(
        pl.lit("H").alias("grade"),
        pl.lit("4.25–6.75").alias("range_id"),
        pl.lit(0.0425).alias("pd_lower"),
        pl.lit(0.0675).alias("pd_upper"),
        pl.when(pl.col("agency") == "x267")
        .then(pl.lit("Ba1"))
        .otherwise(pl.lit("BB+"))
        .alias("rating"),
    )
    nominations = ev.ratings.select(
        "model", "agency", "effective_from", "effective_to"
    ).with_columns(pl.lit("IRC").alias("source"), pl.lit("CRO").alias("approved_by"))
    missing = replace(
        ev,
        cohorts=pl.concat([ev.cohorts, higher]),
        ratings=pl.concat([ev.ratings, high_maps.filter(pl.col("agency") == "x267")]),
        nominations=nominations,
    )
    absent = replace(missing, ratings=ev.ratings.head(0))
    missing_all = []
    backtesting_tables(absent, findings=missing_all)
    for grade in ("G", "H"):
        for member in ("x267", "x268"):
            assert any(f"M/{grade}/{member}" in item for item in missing_all)
    broken = _test_book(tmp_path, missing)
    out = ResultExporter().export_filing_package(
        broken, tmp_path / "return", reference_date=END, entity_identifier="5493001KJTIIGC8Y1R12"
    )
    assert any("M/H/x268" in reason for reason in out.mapping.perimeter_findings)
    agency = out.mapping.canonical.table_facts("OF08.05.01.02")
    assert {"Aa1", "AA+", "Ba1"} == set(agency.filter(pl.col("column") == "0006")["text_value"])
    corrected = replace(
        broken, reporting_evidence=replace(missing, ratings=pl.concat([ev.ratings, high_maps]))
    )
    g = COREPGenerator().generate(corrected)
    assert not any("no external equivalent" in reason for reason in g.errors)
    assert set(g.c08_05_agencies[LEAF + "|x268"]["0006"]) == {"AA+", "BB+"}


def test_disclosure_observed_average_uses_the_available_series_while_h_keeps_five_years(tmp_path):
    from dataclasses import replace

    from rwa_calc.reporting.pillar3.generator import Pillar3Generator

    ev = history()
    earlier = ev.cohorts.filter(pl.col("opening_date").dt.year() == 2022).with_columns(
        pl.lit(date(2021, 12, 31)).alias("opening_date")
    )
    events = earlier.select("obligor").with_columns(pl.lit(date(2022, 4, 1)).alias("event_date"))
    coverage = ev.observations.head(1).with_columns(
        pl.lit(date(2021, 12, 31)).alias("period_start"),
        pl.lit(date(2022, 12, 31)).alias("period_end"),
    )
    six = replace(
        ev,
        cohorts=pl.concat([ev.cohorts, earlier]),
        defaults=pl.concat([ev.defaults, events]),
        observations=pl.concat([ev.observations, coverage]),
    )
    g = Pillar3Generator().generate(_test_book(tmp_path, six))
    total = (
        g.cr9["foundation_irb - corporate_other_non_sme"]
        .filter(pl.col("row_ref") == "18")
        .row(0, named=True)
    )
    assert total["e"] == pytest.approx(50) and total["h"] == pytest.approx(40)
    fixed, _, _ = backtesting_tables(six)
    assert fixed[LEAF].filter(pl.col("row_ref") == "0090")["0050"].item() == pytest.approx(0.4)


def test_template_viewer_uses_the_signed_sources_for_both_reports(tmp_path):
    from rwa_calc.api import rest
    from rwa_calc.reporting.corep.generator import COREPGenerator
    from rwa_calc.reporting.pillar3.generator import Pillar3Generator

    response = _test_book(tmp_path, history())
    templates = rest.get_template_bundles(rest.register_run(response))
    default_count = templates.corep.c08_05[LEAF].filter(pl.col("row_ref") == "0090")
    assert default_count.item(0, "0030") == 4
    assert default_count.equals(
        COREPGenerator().generate(response).c08_05[LEAF].filter(pl.col("row_ref") == "0090")
    )
    expected = Pillar3Generator().generate(response).cr9_1
    assert expected and templates.pillar3.cr9_1.keys() == expected.keys()
    for key, frame in expected.items():
        assert templates.pillar3.cr9_1[key].equals(frame)


def test_template_viewer_checks_the_approved_entity(tmp_path):
    from dataclasses import replace

    from rwa_calc.api import rest

    response = replace(_test_book(tmp_path, history()), reporting_entity="DIFFERENT-BANK")
    with pytest.raises(ValueError, match="share reference date, entity and consolidation basis"):
        rest.get_template_bundles(rest.register_run(response))
