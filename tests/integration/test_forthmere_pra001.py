"""Forthmere scope reconciliation, written-instance controls and filing guard."""

from dataclasses import replace

import polars as pl
import pytest

from rwa_calc.reporting import lineage
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_filer.xbrl.reader import read_instance
from tests.fixtures.forthmere import (
    GROUP,
    calculate,
    check_instance,
    check_positions,
    export,
    reporting_evidence,
    write_inputs,
)


@pytest.fixture(scope="module")
def group(tmp_path_factory):
    inputs = tmp_path_factory.mktemp("forthmere-sources")
    write_inputs(inputs)
    ledger = inputs / "reporting"
    ledger.mkdir()
    reporting_evidence().write_snapshot(ledger)
    result = calculate(inputs)
    assert result.success and not result.errors
    assert result.reporting_entity == GROUP
    assert result.reporting_basis == "consolidated"
    return inputs, result


def test_group_external_positions_reconcile_to_solo_including_elimination(group, tmp_path):
    _, result = group
    inputs = tmp_path / "solo-inputs"
    write_inputs(inputs)
    external = result.collect_results()
    check_positions(external)
    solo_total = 0.0
    for entity in ("RETAIL", "COMMERCIAL", "TREASURY"):
        solo = calculate(inputs, entity)
        assert solo.success and not solo.errors
        rows = solo.collect_results()
        solo_total += rows["ead_final"].sum()
        if entity == "TREASURY":
            assert rows.filter(exposure_reference="INTERNAL")["ead_final"].item() == 400_000
    assert solo_total == 4_360_000
    assert external["ead_final"].sum() == solo_total - 400_000


def test_only_diagnostic_xbrl_is_written_and_checked(group, tmp_path):
    _, result = group
    strict = export(result, tmp_path / "strict")
    assert not strict.written and not strict.is_submittable
    assert not list((tmp_path / "strict").glob("*.xbrl"))
    assert strict.mapping.missing_sources.is_empty()
    assert any("C01.00.01" in finding for finding in strict.mapping.perimeter_findings)

    diagnostic = export(result, tmp_path / "diagnostic", diagnostic=True)
    assert diagnostic.written and not diagnostic.is_submittable
    assert diagnostic.unplaced_figures.is_empty()
    package = diagnostic.package
    assert package is not None and package.instance_path is not None
    assert package.validation.status == "BLOCKED"
    # The reserved test scheme is a structure finding of its own: the file
    # cannot be filed whatever the figures say.
    assert {f.subject for f in package.validation.blocking} == {
        "boe_b0779",
        "boe_b0793",
        "entity_scheme",
    }
    assert package.left_out == ()
    readback = read_instance(package.instance_path, taxonomy="4.1.1")
    assert check_instance(readback.ret.facts).height == 21

    altered_cell = (
        (pl.col("table") == "OF02.00.01.01")
        & (pl.col("row") == "0010")
        & (pl.col("column") == "0030")
    )
    changed = readback.ret.facts.with_columns(
        pl.when(altered_cell)
        .then(pl.col("value") - 20_000)
        .otherwise(pl.col("value"))
        .alias("value")
    )
    with pytest.raises(ValueError, match="independently expected"):
        check_instance(changed)


def test_mismatched_same_basis_trea_is_rejected(group, tmp_path):
    _, result = group
    evidence = result.reporting_evidence
    assert evidence is not None and evidence.expected_u_trea is not None
    different = replace(evidence, expected_u_trea=evidence.expected_u_trea + 1)
    outcome = export(replace(result, reporting_evidence=different), tmp_path)
    assert not outcome.written and not outcome.is_submittable
    assert any(
        "Approved firm U-TREA does not reconcile" in finding
        for finding in outcome.mapping.perimeter_findings
    )
    assert lineage.sheet_lineage(replace(result, reporting_evidence=different), "of_02_01") is None


def test_firm_comparison_lineage_reconciles_signed_contributions_and_paging(group):
    _, result = group
    evidence = result.reporting_evidence
    resolver = lineage.sheet_lineage(result, "of_02_01")
    assert resolver is not None
    for column, approved in (("0030", evidence.expected_u_trea), ("0040", 3_718_000)):
        cell = resolver.cell("0080", column)
        assert cell.cell_value == pytest.approx(approved)
        assert cell.contribution_total == pytest.approx(approved)
        signed = cell.rows.filter(pl.col("risk").is_not_null())
        assert set(signed["risk"]) == {"operational", "market", "settlement"}
        assert signed["contribution"].sum() == 1_070_000
        page = resolver.cell("0080", column, offset=1, limit=2)
        assert page.total_rows == cell.total_rows
        assert page.rows.equals(cell.rows.slice(1, 2))
        assert page.contribution_total == cell.contribution_total
    for row, amount in (("0050", 150_000), ("0060", 900_000), ("0070", 20_000)):
        for column in ("0010", "0020", "0030", "0040"):
            cell = resolver.cell(row, column)
            assert cell.cell_value == cell.contribution_total == (0 if column == "0010" else amount)
            assert cell.total_rows == 1
            assert cell.rows["approved_by"].item() == evidence.approved_by
            assert cell.rows["entity"].item() == GROUP


def test_lineage_uses_sign_off_from_the_report_revision(group):
    _, result = group
    evidence = result.reporting_evidence
    original = evidence.contributors.clone()
    original[0, "source"] = "Approved restatement"
    signed = replace(evidence, contributors=original)
    bundle = COREPGenerator().generate(result, reporting_evidence=signed)
    original[0, "source"] = "Another revision"
    cell = lineage.drilldown(result, "of_02_01", "0050", "0030", corep_bundle=bundle)
    assert cell.rows["source"].item() == "Approved restatement"


def test_own_funds_includes_signed_risk_rows_and_one_floor_adjustment(group):
    _, result = group
    resolver = lineage.sheet_lineage(result, "c_02_00")
    assert resolver is not None
    for row, col, expected in (
        ("0010", "0010", result.reporting_evidence.expected_u_trea),
        ("0490", "0010", 20_000),
        ("0520", "0010", 150_000),
        ("0520", "0020", 150_000),
        ("0590", "0010", 900_000),
        ("0010", "0030", 0.60 * 3_718_000 + 50_000),
        ("0036", "0030", 50_000),
    ):
        cell = resolver.cell(row, col)
        assert cell is not None, (row, col)
        assert cell.cell_value == pytest.approx(expected)
        assert cell.contribution_total == pytest.approx(expected)


def test_firm_lineage_api_and_viewer_share_the_cached_approval(group, monkeypatch):
    from fastapi.testclient import TestClient

    from rwa_calc.api import create_api_app, rest
    from rwa_calc.ui.views.report_templates import template_page

    _, result = group
    monkeypatch.setitem(rest._RUNS, "firm", result)
    monkeypatch.setattr(rest, "_TEMPLATE_BUNDLES", {})
    bundle = rest.get_template_bundles("firm")
    assert bundle is not None
    page = template_page(
        bundle.corep,
        bundle.pillar3,
        run_id="firm",
        framework=result.framework,
        template_id="c_02_00",
    )
    links = {(r.row_ref, c.ref) for r in page.rows for c in r.cells if c.linkable}
    assert ("0010", "0030") in links and ("0040", "0020") not in links
    with TestClient(create_api_app()) as client:
        response = client.get(
            "/api/lineage",
            params={"run_id": "firm", "template": "of_02_01", "row": "0050", "col": "0030"},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["cell_value"] == body["contribution_total"] == 150_000
    assert body["rows"][0]["source"] == "Synthetic market risk ledger"
    assert body["rows"][0]["reference_date"] == result.reporting_date.isoformat()
