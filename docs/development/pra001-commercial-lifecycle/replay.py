"""Replay the lifecycle review against the calculator named by PYTHONPATH."""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from dataclasses import replace
from pathlib import Path

import polars as pl
from lifecycle import AS_OF, FAMILIES
from run import encoded, run
from tests.fixtures.ccr.netting_set_builder import NettingSet, create_netting_sets
from tests.fixtures.ccr.p828_alpha_builder import _build_raw_ccr_bundle
from tests.fixtures.ccr.trade_builder import Trade, create_trades
from tests.fixtures.raw_bundle import make_raw_bundle

HERE = Path(__file__).resolve().parent


def catalogue():
    previous = {}
    for path in [
        HERE.parent / "pra001-100-scenarios/reviewed/results.csv",
        HERE.parent / "pra001-commercial-products/reviewed/results.csv",
    ]:
        with path.open(newline="") as stream:
            previous.update({r["input_sha256"]: r["id"] for r in csv.DictReader(stream)})
    cases = []
    for factory in FAMILIES:
        family = list(factory())
        if len(family) != 10 or len({c.name for c in family}) != 10:
            raise ValueError(f"Expected ten different scenarios in {factory.__name__}")
        for case in family:
            code = f"LIF-{len(cases) + 1:03d}"
            fp = hashlib.sha256(encoded([AS_OF, case.scheme, case.book]).encode()).hexdigest()
            if fp in previous:
                raise ValueError(f"{code} duplicates {previous[fp]}")
            previous[fp] = code
            cases.append((code, case, fp))
    if len(cases) != 100:
        raise ValueError("Expected 100 distinct books")
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--instances", type=Path)
    parser.add_argument(
        "--reverse-rows", action="store_true", help="Reverse each input table before calculating"
    )
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.instances:
        args.instances.mkdir(parents=True, exist_ok=True)
    cases = catalogue()
    if args.only and set(args.only) - {r[0] for r in cases}:
        parser.error("Unknown scenario ID")
    failed = []
    with (
        (args.output / "results.csv").open("w", newline="") as summaries,
        (args.output / "cells.csv").open("w", newline="") as details,
    ):
        summary_writer = detail_writer = None
        for code, case, fp in cases:
            if args.only and code not in args.only:
                continue
            if args.reverse_rows:
                case = replace(case, book={name: rows[::-1] for name, rows in case.book.items()})
            raw = None
            if "trades" in case.book:
                frames = {
                    name: pl.from_dicts(rows)
                    for name, rows in case.book.items()
                    if name not in ("trades", "netting_sets")
                }
                trades = create_trades([Trade(**r) for r in case.book["trades"]])
                sets = create_netting_sets([NettingSet(**r) for r in case.book["netting_sets"]])
                raw = make_raw_bundle(**frames, ccr=_build_raw_ccr_bundle(trades, sets))
            record, cells = run(code, case, fp, args.instances, raw=raw)
            record["submitted_input_sha256"] = hashlib.sha256(
                encoded([AS_OF, case.scheme, case.book]).encode()
            ).hexdigest()
            known_blockers = {
                "SA": set(),
                "F-IRB": {"VAL001 boe_b0742", "VAL001 boe_b0793"},
                "A-IRB": {"VAL001 boe_b0793", "VAL001 boe_b1041"},
            }[case.scheme]
            blockers = set(filter(None, record["blocking_findings"].split(" | ")))
            record["unexpected_blockers"] = " | ".join(sorted(blockers - known_blockers))
            issues = any(
                record[k]
                for k in (
                    "failed_checks",
                    "unexpected_findings",
                    "missing_findings",
                    "severe_findings",
                    "unplaced_nonzero",
                    "unexpected_blockers",
                )
            )
            record["scenario_result"] = "REVIEW" if issues else "PASS"
            if issues:
                failed.append(code)
            if summary_writer is None:
                summary_writer = csv.DictWriter(summaries, fieldnames=record, lineterminator="\n")
                detail_writer = csv.DictWriter(details, fieldnames=cells[0], lineterminator="\n")
                summary_writer.writeheader()
                detail_writer.writeheader()
            summary_writer.writerow(record)
            detail_writer.writerows(cells)
            summaries.flush()
            details.flush()
            sys.stdout.write(f"{code} {record['scenario_result']} {record['validation']}\n")
            sys.stdout.flush()
    sys.stdout.write(f"Cases requiring review: {failed}\n")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
