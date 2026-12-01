"""Every selected pytest node runs exactly once, including new files and parameters."""

import re
from collections import Counter
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from scripts import ci_test_shard
from tests.contracts._ci_workflow import WORKFLOW_PATH, job_block


def test_the_ci_matrix_runs_each_test_once_and_keeps_modules_together():
    workflow = WORKFLOW_PATH.read_text()
    job = job_block(workflow, "test-shards")
    assert job is not None
    ids = re.search(r"^\s*shard: \[([\d, ]+)\]$", job, re.MULTILINE)
    assert ids is not None
    shards = [int(value) for value in ids.group(1).split(",")]
    assert sorted(shards) == list(range(1, len(shards) + 1))
    assert "SHARDS: ${{ strategy.job-total }}" in job
    assert '--ci-shard "$SHARD/$SHARDS"' in job

    nodes = [
        f"tests/new_domain/test_portfolio_{n}.py::test_calculation[{regime}]"
        for n in range(75)
        for regime in ("CRR", "B31")
    ]
    seen = Counter()
    files = set()
    for shard in shards:
        items = [SimpleNamespace(nodeid=node) for node in nodes]
        config = Mock()
        config.getoption.return_value = f"{shard}/{len(shards)}"
        ci_test_shard.pytest_collection_modifyitems(config, items)
        seen.update(item.nodeid for item in items)
        included = {item.nodeid.split("::")[0] for item in items}
        assert included.isdisjoint(files)
        files.update(included)
    assert seen == Counter(nodes)


@pytest.mark.parametrize("selection", ("0/4", "5/4", "1/0", "1", "x/y"))
def test_invalid_shard_selection_fails(selection):
    config = Mock()
    config.getoption.return_value = selection
    with pytest.raises(pytest.UsageError):
        ci_test_shard.pytest_collection_modifyitems(config, [])
