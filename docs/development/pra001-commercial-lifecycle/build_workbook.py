"""Build the commercial lending scenario workbook from the captured ledgers."""

from __future__ import annotations

import csv
import sys
from itertools import groupby
from pathlib import Path

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pra001-100-scenarios"))
from workbook import page

HERE = Path(__file__).resolve().parent


def read(name):
    with (HERE / f"{name}.csv").open(newline="") as stream:
        return list(csv.DictReader(stream))


def ledger(book, title, records, fields, widths):
    """Keep row/column and sheet identifiers as text, and numeric amounts usable in Excel."""
    counts = {
        "checks",
        "failed_checks",
        "mapped_facts",
        "unplaced_nonzero",
        "rules_pass",
        "rules_fail",
        "rules_not_evaluated",
        "satisfied",
        "unsatisfied",
        "xbrl_messages",
        "cells_compared",
        "changed_cell_statuses",
    }
    rows = []
    for record in records:
        values = []
        for field in fields:
            value = record[field]
            if value and field.endswith("_gbp"):
                value = float(value)
            elif field in counts:
                value = int(value)
            values.append(value if value != "" else None)
        rows.append(values)
    money = [i for i, key in enumerate(fields, 1) if key.endswith("_gbp")]
    return page(
        book, title, [k.replace("_", " ").capitalize() for k in fields], rows, widths, money
    )


def main():
    cases, cells, order, referee = [
        read(name) for name in ("results", "cells", "input-order", "referee")
    ]
    baseline = {r["id"]: r for r in read("master/results")}
    before_cells = read("master/cells")
    if [(r["id"], r["input_sha256"]) for r in cases] != [
        (r["id"], r["input_sha256"]) for r in baseline.values()
    ]:
        raise ValueError("The two revisions must use identical contracts")
    book = Workbook()
    book.remove(book.active)
    summary = []
    for name, group in groupby(cases, key=lambda x: x["family"]):
        rows = list(group)
        summary.append(
            [
                name,
                f"{rows[0]['id']} to {rows[-1]['id']}",
                len(rows),
                sum(baseline[r["id"]]["scenario_result"] == "PASS" for r in rows),
                sum(r["scenario_result"] == "PASS" for r in rows),
                sum(int(r["checks"]) for r in rows),
                sum(r["validation"] == "BLOCKED" for r in rows),
                sum(r["validation"] == "INCOMPLETE" for r in rows),
            ]
        )
    summary.append(["All contracts", "", *(sum(r[i] for r in summary) for i in range(2, 8))])
    front = page(
        book,
        "Coverage",
        [
            "Contract family",
            "Scenario range",
            "Portfolios",
            "Master matched",
            "With fixes matched",
            "Reporting cells",
            "Returns blocked",
            "Returns incomplete",
        ],
        summary,
        (50, 25, 16, 17, 18, 17, 18, 19),
    )
    front.auto_filter.ref = f"A1:H{len(summary)}"
    for row, note in enumerate(
        [
            "PRA001 | 31 March 2027 | GBP | Banking Taxonomy 4.1.1 | Master e8407fbd and PRs #609 + #610",
            "Matched means every selected amount and the expected calculator warnings passed. Filing status is shown separately.",
            "A blank reported amount in Cells is accepted only for an explicitly permitted zero. The comparison tolerance is £0.005.",
            "Input order records a second calculation per scenario. The XBRL sheet records independent Arelle rule outcomes.",
        ],
        15,
    ):
        front.merge_cells(start_row=row, start_column=1, end_row=row, end_column=8)
        front.cell(row, 1, note)
    ledger(
        book,
        "Scenarios",
        cases,
        [
            "id",
            "family",
            "scenario",
            "approach",
            "expected_ead_gbp",
            "reported_ead_gbp",
            "expected_rwa_gbp",
            "reported_rwa_gbp",
            "checks",
            "scenario_result",
            "validation",
            "inputs",
            "input_sha256",
        ],
        (13, 42, 50, 12, 22, 22, 22, 22, 12, 18, 18, 95, 66),
    )
    ledger(book, "Cells", cells, list(cells[0]), (13, 22, 14, 12, 10, 10, 22, 22, 25, 22, 23))
    ledger(
        book,
        "Filing",
        cases,
        [
            "id",
            "validation",
            "blocking_findings",
            "unexpected_blockers",
            "calculator_findings",
            "expected_findings",
            "mapped_facts",
            "unplaced_nonzero",
            "rules_pass",
            "rules_fail",
            "rules_not_evaluated",
            "perimeter_findings",
            "warnings",
        ],
        (13, 18, 54, 30, 25, 25, 17, 17, 15, 15, 20, 78, 95),
    )
    missing = [row for row in before_cells if not row["result"].startswith("PASS")]
    ledger(
        book,
        "Master differences",
        missing,
        list(before_cells[0]),
        (13, 22, 14, 12, 10, 10, 22, 22, 25, 22, 23),
    )
    ledger(book, "Input order", order, list(order[0]), (13, 20, 66, 18, 22, 25, 22, 22, 16))
    ledger(
        book, "Independent XBRL", referee, list(referee[0]), (13, 20, 18, 18, 16, 16, 18, 18, 66)
    )
    leases = read("lease-recheck")
    ledger(
        book,
        "Prior lease controls",
        leases,
        list(leases[0]),
        (13, 46, 32, 66, 22, 22, 22, 22, 12, 14, 18),
    )
    ledger(
        book,
        "Prior product replay",
        read("prior-products"),
        [
            "id",
            "product",
            "scenario",
            "approach",
            "checks",
            "failed_checks",
            "scenario_result",
            "expected_ead_gbp",
            "reported_ead_gbp",
            "expected_rwa_gbp",
            "reported_rwa_gbp",
            "validation",
        ],
        (13, 44, 58, 12, 14, 16, 20, 22, 22, 22, 22, 18),
    )
    book.save(HERE / "commercial-lifecycle-review.xlsx")


if __name__ == "__main__":
    main()
