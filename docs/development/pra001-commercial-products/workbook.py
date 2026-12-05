"""Build the filterable product index and workbook from the checked-in run ledgers."""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent
STAGES = ("master", "six-fixes", "reviewed")


def rows(file):
    with file.open(newline="") as source:
        return list(csv.DictReader(source))


def main():
    stages = {stage: rows(ROOT / stage / "results.csv") for stage in STAGES}
    final = stages["reviewed"]
    ids = [r["id"] for r in final]
    for stage, values in stages.items():
        if [(r["id"], r["input_sha256"]) for r in values] != [
            (r["id"], r["input_sha256"]) for r in final
        ]:
            raise ValueError(f"Different portfolios in {stage}")
    if len(set(ids)) != len(ids) or len({r["input_sha256"] for r in final}) != len(ids):
        raise ValueError("Repeated scenario")
    grouped = defaultdict(list)
    for case in final:
        grouped[case["product"]].append(case)
    index = []
    for product, cases in grouped.items():
        first = cases[0]
        if len(cases) < 2:
            raise ValueError(product)
        index.append(
            {
                "product": product,
                "category": first["category"],
                "scenarios": len(cases),
                "scenario_ids": " ".join(c["id"] for c in cases),
                "matches": sum(c["scenario_result"] == "PASS" for c in cases),
                "review_ids": " ".join(c["id"] for c in cases if c["scenario_result"] != "PASS"),
                "variants": " | ".join(c["scenario"] for c in cases),
                "basis": first["rule"],
                "market_source_key": first["source"],
                "origin": first["origin"],
            }
        )
    with (ROOT / "products.csv").open("w", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=index[0], lineterminator="\n")
        w.writeheader()
        w.writerows(index)
    wb = Workbook()
    wb.remove(wb.active)

    def sheet(title, records):
        ws = wb.create_sheet(title)
        ws.append(list(records[0]))
        for record in records:
            values = []
            for key, v in record.items():
                if (
                    v is not None
                    and v != ""
                    and (
                        key.endswith("_gbp")
                        or key
                        in {
                            "checks",
                            "failed_checks",
                            "rules_pass",
                            "rules_fail",
                            "rules_not_evaluated",
                            "unplaced_nonzero",
                            "mapped_facts",
                        }
                    )
                ):
                    v = float(v)
                values.append(v)
            ws.append(values)
        for cell in ws[1]:
            cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="204662")
        ws.freeze_panes = "C2"
        ws.auto_filter.ref = ws.dimensions
        for n, key in enumerate(records[0], 1):
            width = min(
                62, max(12, len(key) + 3, max(len(str(r.get(key, ""))) for r in records) + 2)
            )
            ws.column_dimensions[get_column_letter(n)].width = width
            if key.endswith("_gbp"):
                for cells in ws.iter_rows(min_row=2, min_col=n, max_col=n):
                    cells[0].number_format = "#,##0.00;[Red](#,##0.00);0.00"
        return ws

    sheet("Products", index)
    sheet("Service boundaries", rows(ROOT / "services.csv"))
    for stage in STAGES:
        sheet(stage + " runs", stages[stage])
        sheet(stage + " cells", rows(ROOT / stage / "cells.csv"))
    sheet("Independent XBRL checks", rows(ROOT / "referee.csv"))
    sheet("Sources", rows(ROOT / "sources.csv"))
    wb.save(ROOT / "commercial-product-review.xlsx")


if __name__ == "__main__":
    main()
