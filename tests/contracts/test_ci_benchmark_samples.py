"""The combined benchmark artifact must preserve each pytest-benchmark sample verbatim."""

from __future__ import annotations

import json

import pytest
from scripts.ci_benchmarks import merge_reports


def parts(tmp_path):
    cases = ["test_one", "test_two", "assert_only"]
    reports = []
    for index in range(2):
        report = {
            "machine_info": {"node": f"runner-{index}"},
            "commit_info": {"id": "test"},
            "version": "test",
            "ci_shard": {"index": index, "count": 2, "cases": cases, "timed": cases[:2]},
            "benchmarks": [{"fullname": cases[index], "stats": {"data": [0.31, 0.39, 0.32]}}],
        }
        (tmp_path / f"benchmark-{index}.json").write_text(json.dumps(report))
        reports.append(report)
    return reports


def test_native_sample_rows_and_measurement_hosts_survive_merging(tmp_path):
    reports = parts(tmp_path)
    output = tmp_path / "combined.json"
    merge_reports(2, tmp_path, output)
    merged = json.loads(output.read_text())
    assert merged["benchmarks"] == [r["benchmarks"][0] for r in reports]
    assert merged["machine_info"]["runners"]["0"] == {
        "machine_info": {"node": "runner-0"},
        "cases": ["test_one", "assert_only"],
    }


@pytest.mark.parametrize("defect", ["missing", "duplicate", "other_commit", "other_collection"])
def test_partial_or_mixed_benchmark_reports_fail(tmp_path, defect):
    second = parts(tmp_path)[1]
    if defect == "missing":
        second["benchmarks"] = []
    elif defect == "duplicate":
        second["benchmarks"][0]["fullname"] = "test_one"
    elif defect == "other_commit":
        second["commit_info"]["id"] = "elsewhere"
    elif defect == "other_collection":
        second["ci_shard"]["cases"].append("different")
    (tmp_path / "benchmark-1.json").write_text(json.dumps(second))
    with pytest.raises(ValueError):
        merge_reports(2, tmp_path, tmp_path / "combined.json")
