"""Durable loan baselines must behave like pinned in-memory runs."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path
from shutil import copyfile

import pytest
from tests.benchmarks.linked_portfolio import CONFIG, linked_book
from tests.unit.api.test_incremental import _assert_parity, _book

from rwa_calc.api import scenario_store
from rwa_calc.api.scenario_store import ScenarioStore, StaleScenarioError
from rwa_calc.engine.pipeline import PipelineOrchestrator

_KEY = b"a" * 32
_NAME = "desk/portfolio"


@pytest.fixture(scope="module")
def seed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("seed") / "baselines.sqlite"
    store = ScenarioStore(path, key=_KEY)
    assert store.latest(_NAME) == 0
    # Exercise multi-block IPC on a small portfolio.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scenario_store, "_ROWS_PER_BLOCK", 2)
        assert store.publish(_NAME, linked_book(1), CONFIG) == 1
    return path


@pytest.fixture
def published(tmp_path: Path, seed: Path) -> Path:
    # All connections to the seed DB closed and checkpointed before copying.
    return copyfile(seed, tmp_path / "baselines.sqlite")


def test_plain_retail_loan_book_and_unsupported_settings(tmp_path: Path) -> None:
    store = ScenarioStore(tmp_path / "retail.sqlite", key=_KEY)
    with pytest.raises(KeyError):
        store.load(_NAME, CONFIG)
    with pytest.raises(ValueError, match="streaming"):
        store.publish(_NAME, _book(), replace(CONFIG, collect_engine="streaming"))
    assert store.publish(_NAME, _book(), CONFIG) == 1
    updated = store.load(_NAME, CONFIG).reprice_loans({"L1": 700_000.0})
    assert updated.mode == "incremental"
    _assert_parity(updated.result, PipelineOrchestrator().run_with_data(_book(700_000.0), CONFIG))


def test_cold_load_restores_linked_quote_without_full_pricing(
    published: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = PipelineOrchestrator().run_with_data(linked_book(1), CONFIG)

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("load or quote ran a full calculation")

    monkeypatch.setattr(PipelineOrchestrator, "run_with_data", forbidden)
    session = ScenarioStore(published, key=_KEY).load(_NAME, CONFIG)
    _assert_parity(session.baseline, expected)
    quote = session.quote_loans({"A1-0": 500_000.0})
    assert quote.mode == "indexed"
    assert quote.delta_rwa == pytest.approx(120_000.0)


def test_immutable_versions_and_independent_sessions(published: Path) -> None:
    first = ScenarioStore(published, key=_KEY)
    second = ScenarioStore(published, key=_KEY)
    held = first.load(_NAME, CONFIG)
    assert second.promote(_NAME, {"A1-0": 500_000.0}, CONFIG, expected_version=1) == 2
    assert first.latest(_NAME) == 2
    assert first.publish("other", linked_book(1), CONFIG) == 1
    assert first.latest("other") == 1
    old = second.load(_NAME, CONFIG, version=1)
    assert old.baseline_id != held.baseline_id
    _assert_parity(old.baseline, held.baseline)
    _assert_parity(second.load("other", CONFIG).baseline, held.baseline)
    expected = PipelineOrchestrator().run_with_data(linked_book(1, 500_000.0), CONFIG)
    _assert_parity(first.load(_NAME, CONFIG).baseline, expected)
    _assert_parity(held.reprice_loans({"A1-0": 500_000.0}).result, expected)
    with pytest.raises(StaleScenarioError):
        first.promote(_NAME, {"A1-0": 700_000.0}, CONFIG, expected_version=1)
    with pytest.raises(StaleScenarioError):
        second.publish(_NAME, linked_book(1), CONFIG)
    with pytest.raises(KeyError):
        second.load("other", CONFIG, version=2)


def test_competing_promotions_only_one_wins(published: Path) -> None:
    def attempt(amount: float) -> float | None:
        try:
            ScenarioStore(published, key=_KEY).promote(
                _NAME, {"A1-0": amount}, CONFIG, expected_version=1
            )
        except StaleScenarioError:
            return None
        return amount

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [x for x in pool.map(attempt, (350_000.0, 525_000.0)) if x is not None]
    assert len(winners) == 1
    store = ScenarioStore(published, key=_KEY)
    assert store.latest(_NAME) == 2
    _assert_parity(
        store.load(_NAME, CONFIG).baseline,
        PipelineOrchestrator().run_with_data(linked_book(1, winners[0]), CONFIG),
    )


def test_promote_terms_and_balances_together(published: Path) -> None:
    store = ScenarioStore(published, key=_KEY)
    with pytest.raises(ValueError, match="internal ratings"):
        store.promote(_NAME, {}, CONFIG, pds={"missing": 0.01}, expected_version=1)
    amounts = {"A1-0": 475_000.0}
    lgds = {"A1-0": 0.38}
    dates = {"A1-0": date(2035, 6, 30)}
    expected = store.load(_NAME, CONFIG).reprice_loans(amounts, lgds=lgds, maturity_dates=dates)
    assert (
        store.promote(_NAME, amounts, CONFIG, lgds=lgds, maturity_dates=dates, expected_version=1)
        == 2
    )
    _assert_parity(store.load(_NAME, CONFIG).baseline, expected.result)


def test_rejects_wrong_key_config_and_engine(
    published: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="key"):
        ScenarioStore(published, key=b"")
    with pytest.raises(ValueError, match="authentication"):
        ScenarioStore(published, key=b"b" * 32).load(_NAME, CONFIG)
    with pytest.raises(ValueError, match="config"):
        ScenarioStore(published, key=_KEY).load(
            _NAME, replace(CONFIG, apply_fx_conversion=not CONFIG.apply_fx_conversion)
        )
    monkeypatch.setattr(scenario_store, "_engine_fingerprint", lambda: "changed code")
    with pytest.raises(ValueError, match="engine"):
        ScenarioStore(published, key=_KEY).load(_NAME, CONFIG)


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE snapshots SET manifest = x'00'",
        "UPDATE snapshots SET version = 2",
        "UPDATE frames SET body = x'00' WHERE field = 'raw.loans'",
        "DELETE FROM frames WHERE field = 'result.results'",
    ],
)
def test_corrupt_snapshot_fails_closed(published: Path, tamper: str) -> None:
    with closing(sqlite3.connect(published)) as db, db:
        assert db.execute(tamper).rowcount
    with pytest.raises(ValueError, match="authentication"):
        ScenarioStore(published, key=_KEY).load(_NAME, CONFIG)


def test_failed_publication_keeps_current_version(published: Path) -> None:
    store = ScenarioStore(published, key=_KEY)
    with pytest.raises(ValueError, match="unknown"):
        store.promote(_NAME, {"UNKNOWN": 1.0}, CONFIG, expected_version=1)
    with closing(sqlite3.connect(published)) as db, db:
        db.execute(
            "CREATE TRIGGER reject BEFORE INSERT ON snapshots BEGIN "
            "SELECT RAISE(ABORT, 'test publish failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="test publish failure"):
        store.promote(_NAME, {"A1-0": 500_000.0}, CONFIG, expected_version=1)
    assert store.latest(_NAME) == 1
    with closing(sqlite3.connect(published)) as db:
        assert db.execute("SELECT DISTINCT version FROM frames").fetchall() == [(1,)]
    assert store.load(_NAME, CONFIG).quote_loans({"A1-0": 500_000.0}).mode == "indexed"
