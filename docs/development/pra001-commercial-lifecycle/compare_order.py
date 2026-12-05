"""Compare emitted facts and validation findings from the two input orders."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path


def records(directory, filename):
    with (directory / filename).open(newline="") as stream:
        return list(csv.DictReader(stream))


def cell_index(directory):
    index = defaultdict(dict)
    for row in records(directory, "cells.csv"):
        key = tuple(row[k] for k in ("table", "axis", "member", "row", "column"))
        if key in index[row["id"]]:
            raise ValueError(f"Duplicate address in {row['id']}: {key}")
        index[row["id"]][key] = row
    return index


def compare(original, reversed_dir):
    books = {r["id"]: r for r in records(original, "results.csv")}
    reversed_books = {r["id"]: r for r in records(reversed_dir, "results.csv")}
    cells, other_cells = cell_index(original), cell_index(reversed_dir)
    if len(books) != 100 or not (
        books.keys() == reversed_books.keys() == cells.keys() == other_cells.keys()
    ):
        raise ValueError("Both runs must contain the same 100 portfolios")
    for code, book in books.items():
        other = reversed_books[code]
        if (
            book["input_sha256"] != other["input_sha256"]
            or cells[code].keys() != other_cells[code].keys()
        ):
            raise ValueError(f"Portfolio or checked addresses differ in {code}")
        changed_status = 0
        differences = []
        for key, row in cells[code].items():
            reverse = other_cells[code][key]
            changed_status += row["result"] != reverse["result"]
            if row["reported_gbp"] and reverse["reported_gbp"]:
                differences.append(abs(float(row["reported_gbp"]) - float(reverse["reported_gbp"])))
        largest = max(differences, default=0.0)
        validation_fields = (
            "calculator_findings",
            "unexpected_findings",
            "missing_findings",
            "severe_findings",
            "mapped_facts",
            "unplaced_nonzero",
            "perimeter_findings",
            "validation",
            "rules_pass",
            "rules_fail",
            "rules_not_evaluated",
            "blocking_findings",
            "warnings",
        )
        same_validation = all(book[k] == other[k] for k in validation_fields)
        passes = book["scenario_result"] == other["scenario_result"] == "PASS"
        yield {
            "id": code,
            "input_order_changed": book["submitted_input_sha256"]
            != other["submitted_input_sha256"],
            "reversed_input_sha256": other["submitted_input_sha256"],
            "cells_compared": len(cells[code]),
            "changed_cell_statuses": changed_status,
            "max_amount_change_gbp": largest,
            "validation_matches": same_validation,
            "reverse_calculation": other["scenario_result"],
            "result": "PASS"
            if passes and same_validation and not changed_status and largest <= 0.005
            else "REVIEW",
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("reversed_dir", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = list(compare(args.original, args.reversed_dir))
    with args.output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return int(any(r["result"] != "PASS" for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
