"""Check every registered monetary golden and reporting ratchet in one portfolio pass.

Each spawned worker holds one portfolio's actual lazy engine results. Consumers
request the same prior-period and floor inputs used by their standalone gates.
Legacy golden fixtures retain their own independent configuration and calculation.
Only small gate results are exchanged across CI jobs, never executable objects.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import multiprocessing
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("POLARS_MAX_THREADS", "1")

from scripts import check_template_cell_coverage as columns  # noqa: E402
from scripts import coverage_report as coverage  # noqa: E402
from scripts import filing_mapping_report as filing  # noqa: E402
from tests.acceptance.reporting import test_reporting_registered_goldens as goldens  # noqa: E402
from tests.fixtures.reporting_outputs import ReportingOutputs  # noqa: E402

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from tests.acceptance.reporting.test_supervisory_validations import GateInput

    from rwa_filer.validate.checker import ValidationReport

from scripts.reporting_ci import GATES  # noqa: E402


class Case(NamedTuple):
    identity: str
    columns: columns.PortfolioScan
    filed: filing.FilingObservation | None = None
    observation: coverage.Observation | None = None
    rules: ValidationReport | None = None
    numbers: dict[str, Any] | None = None


def measure_case(index: int) -> Case:
    spec = columns.run_specs()[index]
    started = time.monotonic()
    outputs = ReportingOutputs(spec)
    # The warning census must see the real engine and both generator invocations.
    scan = columns.scan_portfolio(spec, outputs)
    if spec.source == "corpus":
        return Case(spec.describe(), scan)

    run = next(r for r in goldens.RUNS if (r.regime, r.portfolio) == (spec.regime, spec.portfolio))
    corep = outputs.corep(prior=True)
    pillar3 = outputs.pillar3(prior=False, floor=False)
    rules = coverage.evaluate_all(corep, pillar3, run.framework)
    obs = coverage.Observation()
    coverage._absorb_cells(obs, run.regime, corep, pillar3, run.framework)
    obs.run_summaries.append(coverage.run_summary(run, rules, time.monotonic() - started))
    mapped = (
        filing.observe_filing(outputs.corep(prior=False))
        if run.framework == filing.FRAMEWORK_BASEL_3_1
        else None
    )
    numbers = compare_numbers(run, outputs)
    return Case(spec.describe(), scan, mapped, obs, rules, numbers)


def compare_numbers(run: GateInput, outputs: ReportingOutputs) -> dict[str, Any]:
    legacy = goldens._LEGACY_GOLDEN_DIRS.get(run.portfolio)
    if legacy is not None:
        module = importlib.import_module(f"tests.acceptance.reporting.{Path(legacy[1]).stem}")
        frames, meta = module._generate_frames(run.regime)
    else:
        frames, meta = goldens.golden_frames(outputs)
    directory = goldens.golden_dir(run)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    return {
        "run": goldens.run_key(run),
        "frames": len(frames),
        "errors": goldens._golden_errors(directory, manifest, frames, meta),
    }


def coverage_payload(cases: list[Case]) -> dict[str, Any]:
    combined = coverage.Observation()
    for case in cases:
        obs = case.observation
        if obs is None or case.rules is None:
            continue
        regime = obs.run_summaries[0]["regime"]
        coverage._absorb_rules(combined, regime, case.rules)
        combined.cells_declared.update(obs.cells_declared)
        combined.cells_live.update(obs.cells_live)
        combined.cells_nonzero.update(obs.cells_nonzero)
        combined.run_summaries.extend(obs.run_summaries)
    payload = coverage.summarise(combined)
    payload["checks"] = {
        "portfolios_registered": coverage.check_portfolios_registered(),
        "builders_registered": coverage.check_builders_registered(),
    }
    return payload


def measure_numbers(index: int) -> dict[str, Any]:
    run = goldens.RUNS[index]
    return compare_numbers(run, ReportingOutputs(run))


def check_numbers(results: list[dict[str, Any]]) -> int:
    expected = [goldens.run_key(run) for run in goldens.RUNS]
    if [row["run"] for row in results] != expected:
        raise ValueError(
            "Financial comparison did not evaluate every registered portfolio exactly once"
        )
    failing = [r for r in results if r["errors"]]
    print(
        f"Compared {sum(r['frames'] for r in results):,} COREP and Pillar 3 frames "
        f"across {len(results)} registered portfolio/regime cases; {len(failing)} differed."
    )
    for row in failing:
        print(row["run"], *row["errors"], sep="\n  ")
    return int(bool(failing))


def record(
    path: Path, gate: str, revision: str, check: Callable[[], int], metrics: dict[str, Any]
) -> None:
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        result = check()
    path.write_text(
        json.dumps(
            {
                "revision": revision,
                "gate": gate,
                "result": result,
                "log": stream.getvalue(),
                "metrics": metrics,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"{gate}: {'passed' if result == 0 else 'FAILED'}", flush=True)


def write_reports(output: Path, revision: str, results: Iterable[Case]) -> None:
    cases = list(results)
    expected = [spec.describe() for spec in columns.run_specs()]
    if [case.identity for case in cases] != expected or len(set(expected)) != len(expected):
        raise ValueError("Reporting matrix contains missing or duplicated portfolios")
    template = columns.combine_scans(case.columns for case in cases)
    columns._assert_matrix_complete(template)
    payload = coverage_payload(cases)
    mapped = [case.filed for case in cases if case.filed is not None]
    if len(mapped) != len(filing.filed_runs()):
        raise ValueError("Filing matrix is incomplete")
    filed = filing.combine_filings(mapped)
    numbers = [case.numbers for case in cases if case.numbers is not None]
    record(
        output / "numbers.json",
        "numbers",
        revision,
        lambda: check_numbers(numbers),
        {"portfolios": numbers},
    )
    record(
        output / "template.json",
        "template",
        revision,
        lambda: columns._check_baseline(template, partial=False),
        columns._counts(template),
    )
    record(
        output / "coverage.json",
        "coverage",
        revision,
        lambda: max(
            coverage._check_baseline(payload, partial=False), coverage._check_graduations(payload)
        ),
        payload["metrics"],
    )
    record(
        output / "filing.json", "filing", revision, lambda: filing.check_measurement(filed), filed
    )


def numbers_only(workers: int) -> int:
    with ProcessPoolExecutor(
        max_workers=workers, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        return check_numbers(list(pool.map(measure_numbers, range(len(goldens.RUNS)))))


def measure(output: Path, workers: int, revision: str) -> int:
    output.mkdir(parents=True, exist_ok=True)
    if any((output / f"{gate}.json").exists() for gate in GATES):
        raise ValueError("choose a fresh output directory for each measurement")
    with ProcessPoolExecutor(
        max_workers=workers, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        write_reports(output, revision, pool.map(measure_case, range(len(columns.run_specs()))))
    return 0
