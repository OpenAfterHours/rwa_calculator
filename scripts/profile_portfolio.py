"""Profile deterministic Basel 3.1 books through COREP generation in a fresh process.

Run from the repository root, for example
`uv run python -m scripts.profile_portfolio --portfolio mixed --groups 1000`.
Each run emits a single JSON record after financial controls have passed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from scripts.profile_memory import (
    MODES,
    REPO_ROOT,
    RESULT_SENTINEL,
    _extract_worker_result,
    _sample_peak_rss,
)
from tests.benchmarks.portfolio import PORTFOLIOS, benchmark_config, build_portfolio
from tests.benchmarks.portfolio_run import check_portfolio, run_portfolio


def _worker(portfolio: str, groups: int, mode: str) -> None:
    data = build_portfolio(portfolio, groups)
    config = benchmark_config()
    with tempfile.TemporaryDirectory(prefix="rwa_portfolio_") as tmp:
        if mode == "spill":
            config = replace(config, spill_edges=True, spill_dir=Path(tmp))
        run = run_portfolio(data, config)
        check_portfolio(run, portfolio, groups)
        summary = {
            "portfolio": portfolio,
            "groups": groups,
            "mode": mode,
            "source_exposures": run.frame["source_exposure_reference"].n_unique(),
            "result_rows": run.frame.height,
            "ead_final": run.frame["ead_final"].sum(),
            "rwa_final": run.frame["rwa_final"].sum(),
            "pipeline_s": run.pipeline_s,
            "reporting_s": run.reporting_s,
            "total_s": run.pipeline_s + run.reporting_s,
            "reporting_errors": run.reports.errors,
            "missing_reporting_inputs": run.reports.missing_reporting_inputs,
        }
        print(RESULT_SENTINEL + json.dumps(summary), flush=True)


def main() -> None:
    """Reuse the memory profiler's process-tree RSS sampling and worker protocol."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portfolio", choices=PORTFOLIOS, default="mixed")
    parser.add_argument("--groups", type=int, default=10)
    parser.add_argument("--mode", choices=MODES, default="in-memory")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.groups < 1:
        parser.error("--groups must be positive")
    if args.worker:
        _worker(args.portfolio, args.groups, args.mode)
        return
    cmd = [
        sys.executable,
        "-m",
        "scripts.profile_portfolio",
        "--worker",
        "--portfolio",
        PORTFOLIOS[PORTFOLIOS.index(args.portfolio)],
        "--groups",
        str(int(args.groups)),
        "--mode",
        MODES[MODES.index(args.mode)],
    ]
    with subprocess.Popen(
        cmd,
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONHASHSEED": "0"},
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        peak = _sample_peak_rss(proc)
        if proc.returncode:
            raise SystemExit(proc.returncode)
        assert proc.stdout is not None
        result = _extract_worker_result(proc.stdout.read(), args.mode)
    print(json.dumps({**result, "peak_rss_bytes": peak}))


if __name__ == "__main__":
    main()
