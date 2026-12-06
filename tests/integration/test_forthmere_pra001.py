"""Forthmere scope reconciliation, written-instance controls and filing guard."""

from dataclasses import replace

import polars as pl
import pytest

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
    assert {f.subject for f in package.validation.blocking} == {"boe_b0779", "boe_b0793"}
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
