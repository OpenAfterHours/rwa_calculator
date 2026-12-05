"""Build a filterable review workbook from the three captured CSV runs."""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent
STAGES = {"master": "Master", "prior": "Four earlier fixes", "reviewed": "All six fixes"}
MONEY = '"£"#,##0.00;[Red]("£"#,##0.00);"£"0.00'
FILLS = {"FAIL": "FFDFD9", "BLOCKED": "FFDFD9", "INCOMPLETE": "FFF0CA", "PASS": "DFF0E9"}


def read(stage, name):
    """Read a captured run in the deterministic catalogue order."""
    with (ROOT / stage / f"{name}.csv").open() as stream:
        return list(csv.DictReader(stream))


def amount(value):
    return float(value) if value else None


def page(book, title, headers, rows, widths, money=()):
    """Set up a filterable table while preserving the taxonomy codes as text."""
    ws = book.create_sheet(title)
    ws.append(headers)
    for row in rows:
        ws.append(row)
    ws.freeze_panes = "B2"
    ws.sheet_view.showGridLines = False
    ws.auto_filter.ref = ws.dimensions
    ws.row_dimensions[1].height = 42
    for header, width in zip(ws[1], widths, strict=True):
        ws.column_dimensions[get_column_letter(header.column)].width = width
        header.font = Font(name="Calibri", bold=True, color="FFFFFF")
        header.fill = PatternFill("solid", fgColor="174C59")
        header.alignment = Alignment(vertical="center", wrap_text=True)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if cell.value in FILLS:
                cell.fill = PatternFill("solid", fgColor=FILLS[cell.value])
            if cell.column in money and cell.value is not None:
                cell.number_format = MONEY
    return ws


def build():
    """Join each stage to the same scenario ID and fully qualified cell address."""
    books = {stage: {r["id"]: r for r in read(stage, "results")} for stage in STAGES}
    cells = {
        stage: {
            tuple(r[k] for k in ("id", "table", "axis", "member", "row", "column")): r
            for r in read(stage, "cells")
        }
        for stage in STAGES
    }
    reviewed = books["reviewed"]
    assert all(set(book) == set(reviewed) and len(book) == 100 for book in books.values())
    assert all(set(records) == set(cells["reviewed"]) for records in cells.values())
    wb = Workbook()
    wb.remove(wb.active)
    counts = []
    for family in dict.fromkeys(r["family"] for r in reviewed.values()):
        ids = [k for k, r in reviewed.items() if r["family"] == family]
        passes = [
            sum(records[k]["amount_result"] == "PASS" for k in ids) for records in books.values()
        ]
        filing = Counter(reviewed[k]["validation"] for k in ids)
        counts.append(
            [
                family,
                len(ids),
                *passes,
                sum(int(reviewed[k]["checks"]) for k in ids),
                filing["BLOCKED"],
                filing["INCOMPLETE"],
            ]
        )
    counts.append(["All families", *(sum(row[i] for row in counts) for i in range(1, 8))])
    summary = page(
        wb,
        "Summary",
        [
            "Product family",
            "Scenarios",
            *[f"{n} · amounts matched" for n in STAGES.values()],
            "Cells checked per revision",
            "Blocked after fixes",
            "Incomplete after fixes",
        ],
        counts,
        (49, 14, 20, 20, 20, 19, 18, 18),
    )
    summary.auto_filter.ref = "A1:H11"
    for pos, value in enumerate(
        (
            "PRA001 · 31 March 2027 · Banking Taxonomy 4.1.1 · GBP",
            "A scenario passes when every specified reporting cell matches to within half a penny.",
            "Validation covers each synthetic credit return. Missing institution-wide templates are recorded on the Filing sheet.",
            "Inputs contains the actual source tables. The Scenarios sheet compares EAD, RWEA and monetary outcomes across all three revisions.",
        ),
        start=15,
    ):
        summary.merge_cells(start_row=pos, start_column=1, end_row=pos, end_column=8)
        summary.cell(pos, 1, value)
    scenario_rows = []
    for key, r in reviewed.items():
        history = [records[key] for records in books.values()]
        scenario_rows.append(
            [
                key,
                r["family"],
                r["scenario"],
                r["approach"],
                amount(r["expected_ead_gbp"]),
                *(amount(s["reported_ead_gbp"]) for s in history),
                amount(r["expected_rwa_gbp"]),
                *(amount(s["reported_rwa_gbp"]) for s in history),
                *(s["amount_result"] for s in history),
                int(r["checks"]),
                r["validation"],
                r["inputs"],
            ]
        )
    page(
        wb,
        "Scenarios",
        [
            "ID",
            "Family",
            "Scenario",
            "Approach",
            "Expected EAD",
            *[f"{s} · EAD" for s in STAGES.values()],
            "Expected RWEA",
            *[f"{s} · RWEA" for s in STAGES.values()],
            *[f"{s} · amounts" for s in STAGES.values()],
            "Cell checks",
            "Final filing status",
            "Contract terms",
        ],
        scenario_rows,
        (13, 43, 54, 13, 20, 20, 20, 20, 20, 20, 20, 20, 20, 20, 20, 13, 20, 80),
        range(5, 13),
    )
    detail = []
    for key, r in cells["reviewed"].items():
        history = [records[key] for records in cells.values()]
        assert all(record["expected_gbp"] == r["expected_gbp"] for record in history)
        detail.append(
            [
                *key,
                amount(r["expected_gbp"]),
                *(amount(s["reported_gbp"]) for s in history),
                *(s["result"] for s in history),
                r["absent_zero_allowed"] == "True",
            ]
        )
    page(
        wb,
        "Taxonomy cells",
        [
            "ID",
            "Table",
            "Axis",
            "Member",
            "Row",
            "Column",
            "Expected amount",
            *[f"{s} · reported" for s in STAGES.values()],
            *[f"{s} · result" for s in STAGES.values()],
            "Absent zero allowed",
        ],
        detail,
        (13, 22, 14, 13, 11, 11, 21, 21, 21, 21, 21, 21, 21, 19),
        range(7, 11),
    )
    filing_rows = []
    for stage, records in books.items():
        for key, r in records.items():
            filing_rows.append(
                [
                    key,
                    STAGES[stage],
                    r["validation"],
                    *(
                        int(r[k])
                        for k in (
                            "rules_pass",
                            "rules_fail",
                            "rules_not_evaluated",
                            "mapped_facts",
                            "unplaced_nonzero",
                        )
                    ),
                    *(
                        r[k]
                        for k in (
                            "blocking_findings",
                            "warnings",
                            "expected_findings",
                            "calculator_findings",
                            "unexpected_findings",
                            "missing_findings",
                            "perimeter_findings",
                        )
                    ),
                ]
            )
    page(
        wb,
        "Filing",
        [
            "ID",
            "Revision",
            "Filing status",
            "Rules passed",
            "Rules failed",
            "Rules unevaluated",
            "Mapped facts",
            "Unplaced nonzero amounts",
            "Blocking rule IDs",
            "Other rule and template findings",
            "Expected calculator codes",
            "Actual calculator codes",
            "Unexpected codes",
            "Missing codes",
            "Perimeter findings",
        ],
        filing_rows,
        (13, 23, 18, 14, 14, 17, 15, 18, 62, 75, 21, 21, 18, 18, 35),
    )
    raw = [json.loads(line) for line in (ROOT / "inputs.jsonl").read_text().splitlines()]
    input_rows = [
        [r["id"], table, i, json.dumps(item, sort_keys=True), r["input_sha256"]]
        for r in raw
        for table, rows in r["tables"].items()
        for i, item in enumerate(rows, 1)
    ]
    page(
        wb,
        "Inputs",
        ["ID", "Input table", "Record number", "Raw input record", "Scenario SHA-256"],
        input_rows,
        (13, 27, 18, 110, 70),
    )
    wb.save(ROOT / "scenario-review.xlsx")


if __name__ == "__main__":
    build()
