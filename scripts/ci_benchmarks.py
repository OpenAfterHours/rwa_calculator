"""Run benchmark cases on dedicated runners and retain their original pytest-benchmark samples."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def run_shard(index: int, count: int, directory: Path) -> int:
    import pytest

    if not 0 <= index < count:
        raise ValueError(f"Invalid benchmark shard index {index} for {count} shards")

    class Partition:
        @pytest.hookimpl(trylast=True)
        def pytest_collection_modifyitems(self, config, items):
            # Apply the ordinary benchmark/slow marker filter before partitioning.
            self.cases = [item.nodeid for item in items]
            selected = items[index::count]
            self.timed = [item.nodeid for item in items if "benchmark" in item.fixturenames]
            config.hook.pytest_deselected(
                items=[item for i, item in enumerate(items) if i % count != index]
            )
            items[:] = selected

    directory.mkdir(parents=True, exist_ok=True)
    file = directory / f"benchmark-{index}.json"
    partition = Partition()
    result = pytest.main(
        [
            "tests/benchmarks",
            "-m",
            "benchmark and not slow",
            "-o",
            "addopts=",
            f"--benchmark-json={file}",
            "-v",
            "--tb=short",
        ],
        plugins=[partition],
    )
    if result:
        return int(result)
    # Assertion-only cases still run and are retained in the complete collection.
    report = json.loads(file.read_text())
    report["ci_shard"] = {
        "index": index,
        "count": count,
        "cases": partition.cases,
        "timed": partition.timed,
    }
    file.write_text(json.dumps(report, indent=2) + "\n")
    return 0


def merge_reports(count: int, directory: Path, destination: Path) -> None:
    reports = [json.loads((directory / f"benchmark-{i}.json").read_text()) for i in range(count)]
    first = reports[0]
    cases = first["ci_shard"]["cases"]
    if not cases or len(set(cases)) != len(cases):
        raise ValueError("Invalid benchmark collection")
    timed = first["ci_shard"]["timed"]
    rows = {}
    runners = {}
    for i, report in enumerate(reports):
        if report["ci_shard"] != {"index": i, "count": count, "cases": cases, "timed": timed}:
            raise ValueError(f"Benchmark shard {i} has a different collection or partition")
        if (
            report["commit_info"]["id"] != first["commit_info"]["id"]
            or report["version"] != first["version"]
        ):
            raise ValueError(f"Benchmark shard {i} has a different commit or plugin version")
        selected = cases[i::count]
        runners[str(i)] = {"machine_info": report["machine_info"], "cases": selected}
        for row in report["benchmarks"]:
            name = row["fullname"]
            if name in rows or name not in selected:
                raise ValueError(f"Benchmark row appears twice or on the wrong shard: {name}")
            rows[name] = row
    if set(rows) != set(timed):
        raise ValueError("Measured benchmark cases differ from the selected timed cases")
    combined = {
        **first,
        "machine_info": {"runners": runners},
        "benchmarks": [rows[name] for name in cases if name in rows],
    }
    del combined["ci_shard"]
    destination.write_text(json.dumps(combined, indent=2) + "\n")
    print(f"Verified {len(cases)} cases, {len(rows)} timing distributions, {count} runners")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--index", type=int)
    group.add_argument("--merge", type=Path, metavar="OUTPUT")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive")
    if args.merge:
        merge_reports(args.count, args.directory, args.merge)
        return 0
    return run_shard(args.index, args.count, args.directory)


if __name__ == "__main__":
    sys.exit(main())
