"""Check the written synthetic PRA001 instances against the lifecycle case expectations."""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from pathlib import Path

from lifecycle import AS_OF
from replay import catalogue
from run import HEADER, compare_cell

from rwa_filer.xbrl.reader import read_instance


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instances", type=Path, help="directory written by replay.py --instances")
    parser.add_argument("--only", nargs="+", metavar="LIF-ID", help="default: all 100 cases")
    args = parser.parse_args()
    cases = catalogue()
    selected = set(args.only or [code for code, _, _ in cases])
    unknown = selected.difference(code for code, _, _ in cases)
    if unknown:
        parser.error(f"unknown lifecycle case(s): {', '.join(sorted(unknown))}")

    writer = None
    failed = False
    checked = 0
    for code, case, _ in cases:
        if code not in selected:
            continue
        path = args.instances / f"{code}.xbrl"
        content = path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        reading = read_instance(content, taxonomy="4.1.1", today=AS_OF)
        if reading.ret.header != HEADER or reading.findings:
            sys.stderr.write(
                f"{code}: header={reading.ret.header}, reader findings={reading.findings}\n"
            )
            failed = True
        for cell in case.checks():
            row = compare_cell(code, cell, reading.ret.facts)
            row["xbrl_sha256"] = digest
            if writer is None:
                writer = csv.DictWriter(sys.stdout, fieldnames=row.keys(), lineterminator="\n")
                writer.writeheader()
            writer.writerow(row)
            checked += 1
            if row["result"] not in {"PASS", "PASS_ABSENT_ZERO"}:
                failed = True

    sys.stderr.write(f"Checked {checked} cells from {len(selected)} instances.\n")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
