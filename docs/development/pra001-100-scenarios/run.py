"""Replay the 100 PRA001 portfolios. See README.md for commands and assumptions."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

import polars as pl
from scenarios import AS_OF, FAMILIES, Case, Cell
from tests.fixtures.raw_bundle import make_raw_bundle

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from rwa_filer.validate.returns import validate_return
from rwa_filer.xbrl.writer import write_instance

HEADER = ReturnHeader("5493001KJTIIGC8Y1R12", AS_OF, "PRA001")
TOLERANCE_GBP = 0.005


def encoded(value):
    return json.dumps(value, default=str, sort_keys=True, separators=(",", ":"))


def catalogue():
    records = []
    fingerprints = set()
    names = set()
    for family in FAMILIES:
        family_cases = list(family())
        if len(family_cases) != 10:
            raise ValueError(f"{family.__name__} supplied {len(family_cases)} cases")
        for case in family_cases:
            fingerprint = hashlib.sha256(
                encoded([AS_OF, case.scheme, case.book]).encode()
            ).hexdigest()
            if fingerprint in fingerprints or (case.family, case.name) in names:
                raise ValueError(f"Duplicate scenario: {case.family} / {case.name}")
            fingerprints.add(fingerprint)
            names.add((case.family, case.name))
            records.append((f"PRA-{len(records) + 1:03d}", case, fingerprint))
    if len(records) != 100:
        raise ValueError(f"Expected 100 distinct inputs, got {len(records)}")
    return records


def compare_cell(case_id: str, cell: Cell, facts: pl.DataFrame):
    axis = "open_key" if cell.table.startswith("OF09") else "sheet"
    values = facts.filter(
        (pl.col("table") == cell.table)
        & (pl.col(axis) == cell.member)
        & (pl.col("row") == cell.row)
        & (pl.col("column") == cell.column)
    )["value"]
    actual = values.item() if len(values) == 1 else None
    status = "MISSING"
    if len(values) > 1:
        status = "DUPLICATE"
    elif actual is not None:
        status = (
            "PASS"
            if math.isclose(actual, cell.amount, abs_tol=TOLERANCE_GBP, rel_tol=0)
            else "DIFFERENCE"
        )
    elif not len(values) and cell.amount == 0 and cell.allow_absent_zero:
        status = "PASS_ABSENT_ZERO"
    return {
        "id": case_id,
        "table": cell.table,
        "axis": axis,
        "member": cell.member,
        "row": cell.row,
        "column": cell.column,
        "expected_gbp": cell.amount,
        "reported_gbp": actual,
        "difference_gbp": None if actual is None else actual - cell.amount,
        "absent_zero_allowed": cell.allow_absent_zero,
        "result": status,
    }


def run(case_id: str, case: Case, fingerprint: str, instances: Path | None = None, *, raw=None):
    if raw is None:
        frames = {
            name: pl.from_dicts(rows, infer_schema_length=None)
            for name, rows in case.book.items()
            if rows
        }
        raw = make_raw_bundle(**frames)
    config = CalculationConfig.basel_3_1(
        reporting_date=AS_OF,
        permission_mode=PermissionMode.STANDARDISED if case.scheme == "SA" else PermissionMode.IRB,
        enforce_retail_granularity=False,
    )
    result = PipelineOrchestrator().run_with_data(raw, config)
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    mapping = build_canonical_return(corep, HEADER)
    cells = [compare_cell(case_id, cell, mapping.canonical.facts) for cell in case.checks()]
    if instances is not None:
        instance = write_instance(mapping.canonical, taxonomy="4.1.1", today=AS_OF)
        (instances / f"{case_id}.xbrl").write_bytes(instance.content)
    validation = validate_return(mapping.canonical, taxonomy="4.1.1", today=AS_OF)
    counts = Counter(r.status for r in validation.report.results)
    actual_codes = {f.code for f in result.errors}
    unexpected = sorted(actual_codes - case.expected_warnings)
    missing = sorted(case.expected_warnings - actual_codes)
    # A correctly identified negative-control warning is distinct from a
    # calculation error or a regulator rule failure on the generated return.
    severe = sorted(
        {f.code for f in result.errors if str(f.severity.value).upper() in {"ERROR", "CRITICAL"}}
    )
    failed_cells = sum(not row["result"].startswith("PASS") for row in cells)
    return {
        "id": case_id,
        "family": case.family,
        "scenario": case.name,
        "approach": case.scheme,
        "reference_date": AS_OF,
        "inputs": encoded(case.terms),
        "input_sha256": fingerprint,
        "expected_ead_gbp": case.ead,
        "reported_ead_gbp": cells[0]["reported_gbp"],
        "expected_rwa_gbp": case.rwa,
        "reported_rwa_gbp": cells[1]["reported_gbp"],
        "checks": len(cells),
        "failed_checks": failed_cells,
        "amount_result": "FAIL" if failed_cells else "PASS",
        "expected_findings": " ".join(sorted(case.expected_warnings)),
        "calculator_findings": " ".join(sorted(actual_codes)),
        "unexpected_findings": " ".join(unexpected),
        "missing_findings": " ".join(missing),
        "severe_findings": " ".join(severe),
        "mapped_facts": mapping.canonical.facts.height,
        "unplaced_nonzero": mapping.unplaced_figures.height,
        "perimeter_findings": " | ".join(mapping.perimeter_findings),
        "validation": validation.status,
        "rules_pass": counts["PASS"],
        "rules_fail": counts["FAIL"],
        "rules_not_evaluated": counts["NOT_EVALUATED"],
        "blocking_findings": " | ".join(
            sorted({f"{x.code} {x.subject}" for x in validation.blocking})
        ),
        "warnings": " | ".join(
            sorted({f"{x.code} {x.subject}" for x in validation.findings if not x.is_blocking})
        ),
    }, cells


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--only", nargs="+", help="Optional case IDs for a targeted rerun")
    parser.add_argument("--write-inputs", type=Path, help="Save replay inputs as JSON Lines")
    parser.add_argument(
        "--instances",
        type=Path,
        help="Write selected synthetic XBRL instances for independent validation",
    )
    args = parser.parse_args()
    cases = catalogue()
    if args.only:
        ids = set(args.only)
        cases = [r for r in cases if r[0] in ids]
        if len(cases) != len(ids):
            parser.error("Unknown scenario ID")
    if args.write_inputs:
        with args.write_inputs.open("w") as stream:
            for case_id, case, fingerprint in cases:
                stream.write(
                    encoded(
                        {
                            "id": case_id,
                            "reference_date": AS_OF,
                            "approach": case.scheme,
                            "tables": case.book,
                            "input_sha256": fingerprint,
                        }
                    )
                    + "\n"
                )
    if args.instances:
        args.instances.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=True)
    failed = []
    with (
        (args.output / "results.csv").open("w", newline="") as summary,
        (args.output / "cells.csv").open("w", newline="") as detail,
    ):
        result_writer = cell_writer = None
        for case_id, case, fingerprint in cases:
            record, cells = run(case_id, case, fingerprint, args.instances)
            if result_writer is None:
                result_writer = csv.DictWriter(summary, fieldnames=record, lineterminator="\n")
                cell_writer = csv.DictWriter(detail, fieldnames=cells[0], lineterminator="\n")
                result_writer.writeheader()
                cell_writer.writeheader()
            result_writer.writerow(record)
            cell_writer.writerows(cells)
            if (
                record["failed_checks"]
                or record["unexpected_findings"]
                or record["missing_findings"]
                or record["severe_findings"]
            ):
                failed.append(case_id)
            sys.stdout.write(
                f"{case_id} {case.name} {record['amount_result']} {record['validation']}\n"
            )
            sys.stdout.flush()
            summary.flush()
            detail.flush()
    sys.stdout.write(
        f"Completed {len(cases)} scenarios. Monetary or calculation findings: {len(failed)}.\n"
    )
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
