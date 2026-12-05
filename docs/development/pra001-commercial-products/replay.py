"""Replay product contracts through the calculator, PRA001 mapper and taxonomy validator."""

from __future__ import annotations

import argparse
import csv
import hashlib
from collections import Counter
from pathlib import Path

import polars as pl
from products import AS_OF, catalogue
from run import encoded, run
from tests.fixtures.ccr.p828_alpha_builder import _build_netting_set, _build_raw_ccr_bundle
from tests.fixtures.ccr.sft_fccm_review_builder import build_sft_bundle
from tests.fixtures.ccr.trade_builder import Trade, create_trades
from tests.fixtures.raw_bundle import make_raw_bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--instances", type=Path, help="Write the generated XBRL instances")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.instances:
        args.instances.mkdir(parents=True, exist_ok=True)
    products = Counter()
    seen = set()
    failed = 0
    all_ids = set()
    with (
        (args.output / "results.csv").open("w", newline="") as summary,
        (args.output / "cells.csv").open("w", newline="") as details,
    ):
        summary_writer = cell_writer = None
        for number, (product, case) in enumerate(catalogue(), 1):
            code = f"COM-{number:03d}"
            all_ids.add(code)
            fingerprint = hashlib.sha256(
                encoded([AS_OF, case.scheme, case.book]).encode()
            ).hexdigest()
            if fingerprint in seen:
                raise ValueError(f"Duplicate input {code}")
            seen.add(fingerprint)
            products[product.name] += 1
            if args.only and code not in args.only:
                continue
            raw = None
            if "trades" in case.book:
                trades = create_trades([Trade(**row) for row in case.book["trades"]])
                frames = {k: pl.from_dicts(v) for k, v in case.book.items() if k != "trades"}
                raw = make_raw_bundle(
                    **frames, ccr=_build_raw_ccr_bundle(trades, _build_netting_set("NS", "CP"))
                )
            if "sft_trades" in case.book:
                raw = make_raw_bundle(
                    counterparties=pl.from_dicts(case.book["counterparties"]),
                    sft=build_sft_bundle(case.book["sft_trades"], case.book["sft_collateral"]),
                )
            result, cells = run(code, case, fingerprint, args.instances, raw=raw)
            issues = bool(
                result["failed_checks"]
                or result["unexpected_findings"]
                or result["missing_findings"]
                or result["severe_findings"]
            )
            record = {
                "id": code,
                "product": product.name,
                "category": product.category,
                "source": product.source,
                "rule": product.rule,
                "origin": product.origin,
                "scenario_result": "REVIEW" if issues else "PASS",
            } | result
            if summary_writer is None:
                summary_writer = csv.DictWriter(summary, fieldnames=record, lineterminator="\n")
                cell_writer = csv.DictWriter(details, fieldnames=cells[0], lineterminator="\n")
                summary_writer.writeheader()
                cell_writer.writeheader()
            summary_writer.writerow(record)
            cell_writer.writerows(cells)
            summary.flush()
            details.flush()
            failed += issues
    if min(products.values()) < 2 or (args.only and set(args.only) - all_ids):
        raise ValueError("Insufficient product coverage or unknown ID")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
