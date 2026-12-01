"""Check every registered monetary golden and reporting ratchet in one portfolio pass.

Each spawned worker holds one portfolio's actual lazy engine results. Consumers
request the same prior-period and floor inputs used by their standalone gates.
Legacy golden fixtures retain their own independent configuration and calculation.
Only small gate results are exchanged across CI jobs, never executable objects.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATES = ("numbers", "template", "coverage", "filing")


def check_report(output: Path, gate: str, revision: str) -> int:
    report = json.loads((output / f"{gate}.json").read_text(encoding="utf-8"))
    if (
        report["revision"] != revision
        or report["gate"] != gate
        or type(report["result"]) is not int
    ):
        raise ValueError(f"Invalid {gate} result for git revision {revision}")
    print(report["log"], end="")
    return report["result"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--numbers-only", action="store_true", help="compare every monetary golden and exit"
    )
    mode.add_argument(
        "--check", choices=GATES, help="verify the measured verdict for this checkout"
    )
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    if args.check:
        if args.output_dir is None:
            parser.error("--check requires --output-dir")
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
        return check_report(args.output_dir, args.check, revision)
    sys.path.insert(0, str(ROOT))
    from scripts import _reporting_ci_measure as measurement

    if args.numbers_only:
        return measurement.numbers_only(args.workers)
    if args.output_dir is None:
        parser.error("--output-dir is required when measuring all reporting gates")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    return measurement.measure(args.output_dir, args.workers, revision)


if __name__ == "__main__":
    raise SystemExit(main())
