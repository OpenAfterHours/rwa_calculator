"""Partition pytest's collected suite by file, keeping each module's fixtures together."""

from hashlib import sha256

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--ci-shard", help="Run shard INDEX/COUNT (one-based) of the collected suite")


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    shard = config.getoption("--ci-shard")
    if shard is None:
        return
    try:
        index, count = map(int, shard.split("/"))
        if not 1 <= index <= count:
            raise ValueError
    except ValueError as exc:
        raise pytest.UsageError("--ci-shard expects INDEX/COUNT with 1 <= INDEX <= COUNT") from exc

    selected, deselected = [], []
    for item in items:
        # nodeid is relative to pytest's root and has the same path on every runner.
        path = item.nodeid.partition("::")[0]
        bucket = int.from_bytes(sha256(path.encode()).digest()[:8]) % count
        (selected if bucket == index - 1 else deselected).append(item)
    items[:] = selected
    config.hook.pytest_deselected(items=deselected)
