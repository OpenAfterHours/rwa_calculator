"""Parity and routing for optional Rust expressions and the directed forest shortcut."""

from __future__ import annotations

import struct
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from typing import TYPE_CHECKING

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from rwa_calc.engine.hierarchy import lending_groups as lg
from rwa_calc.engine.kernels import polars_plugins
from rwa_calc.engine.utils import order_free_sum

if TYPE_CHECKING:
    from pathlib import Path


def test_nested_forest_does_not_build_a_python_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object) -> None:
        pytest.fail("The acyclic single-parent case should use column lookups")

    monkeypatch.setattr(lg, "_strongly_connected_components", fail)
    n = 4096
    edges = pl.DataFrame(
        {
            "parent_counterparty_reference": [str(i) for i in range(n)],
            "child_counterparty_reference": [str(i + 1) for i in range(n)],
        }
    )
    groups = lg.resolve_lending_groups(edges.reverse().lazy())
    assert not groups.errors and groups.memberships is not None
    resolved = groups.memberships.collect()
    assert resolved.height == n + 1
    assert resolved[lg.GROUP_REFERENCE].unique().to_list() == ["0"]
    assert resolved[lg.MEMBER_REFERENCE].to_list() == sorted(str(i) for i in range(n + 1))
    assert groups.lead_count == 1


@pytest.mark.parametrize(
    ("extra", "warning"),
    [
        ([("first", "tail"), ("second", "tail")], "first, second"),
        ([("a", "b"), ("b", "a")], "a, b"),
        ([("a", "b"), ("b", "c"), ("c", "d"), ("d", "a")], "a, b, c, d"),
    ],
)
def test_forest_declines_the_entire_graph_for_a_diagnostic(
    extra: list[tuple[str, str]], warning: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    edges = pl.DataFrame(
        [(f"p{i}", f"c{i}") for i in range(300)] + extra + extra,
        schema=["parent_counterparty_reference", "child_counterparty_reference"],
        orient="row",
    )
    actual = lg.resolve_lending_groups(edges.lazy())
    monkeypatch.setattr(lg, "_resolve_forest", lambda *_: None)
    ref = lg.resolve_lending_groups(edges.reverse().lazy())
    assert actual.errors == ref.errors
    assert [(e.code, e.actual_value) for e in actual.errors] == [("HIE007", warning)]
    assert actual.memberships is not None and ref.memberships is not None
    assert_frame_equal(actual.memberships.collect(), ref.memberships.collect(), check_exact=True)


def test_unavailable_wheel_and_incompatible_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    resolve = polars_plugins.plugin_library.__wrapped__

    def missing(name: str) -> None:
        raise ModuleNotFoundError(name=name)

    monkeypatch.setattr(polars_plugins, "import_module", missing)
    assert resolve() is None
    monkeypatch.setattr(polars_plugins, "import_module", lambda _: SimpleNamespace(PLUGIN_API=99))
    monkeypatch.setattr(pl, "__version__", "2.2.0")
    with pytest.raises(ImportError, match="plugin API"):
        resolve()
    monkeypatch.setattr(pl, "__version__", "2.2.1")
    assert resolve() is None


def test_small_pool_does_not_register_an_expression(monkeypatch: pytest.MonkeyPatch) -> None:
    from rwa_calc.engine.crm.link_allocation import CollateralLinkAllocator

    def fail() -> None:
        pytest.fail("Small allocations should skip registration")

    monkeypatch.setattr(polars_plugins, "plugin_library", fail)
    claims = pl.LazyFrame(
        {
            "collateral_reference": ["cash", "cash"],
            "beneficiary_type": ["loan", "loan"],
            "beneficiary_reference": ["a", "b"],
            "_value": [10.0, 10.0],
            "_demand": [8.0, 8.0],
            "max_pledge_amount": [6.0, None],
            "priority": [1, 2],
            "_metric": [0.0, 0.0],
        }
    )
    rows, missing = CollateralLinkAllocator._allocate_slices(claims, claim_count=2)
    assert not missing and rows.collect()["_slice"].to_list() == [6.0, 4.0]


@pytest.fixture
def library() -> Path:
    pytest.importorskip("rwa_calc_polars")
    path = polars_plugins.plugin_library()
    assert path is not None and path.is_file()
    return path


def test_ordered_sum_bits(library: Path) -> None:
    from rwa_calc.engine.kernels.polars_plugins import ordered_window

    f = pl.DataFrame(
        {
            "key": ["a", "a", "b", "b", "a", "a", "a", None, None, "c", "d", "d", "e"],
            "value": [
                0.01,
                1e12,
                None,
                None,
                1e-12,
                -0.01,
                -1e12,
                0.025,
                None,
                -0.0,
                1.0,
                float("inf"),
                float("nan"),
            ],
        }
    )
    for seed in range(5):
        shuffled = f.sample(fraction=1, shuffle=True, seed=seed)
        lf = pl.concat([shuffled[:4], shuffled[4:]], rechunk=False).lazy()
        value = pl.col("value")
        rows = lf.select(
            ref=order_free_sum(value).over("key"), fast=ordered_window(library, "key", value)
        ).collect()
        assert rows.height == f.height
        assert [struct.pack("d", v) for v in rows["ref"]] == [
            struct.pack("d", v) for v in rows["fast"]
        ]


def test_native_allocations_keep_the_audit_and_findings(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rwa_calc.engine.crm import link_allocation as links

    claims = pl.DataFrame(
        {
            "collateral_reference": ["c", "c", "d", "e", None, "absent", "f", "g"],
            "beneficiary_type": ["loan"] * 7 + [None],
            "beneficiary_reference": ["a", "b", "a", "b", "x", "y", None, "z"],
            "_value": [10.0, 10.0, 8.0, 3.0, None, None, 1e-10, 4.0],
            "_demand": [8.0, 22.0, 8.0, 22.0, 1.0, 2.0, 10.0, 4.0],
            "max_pledge_amount": [3.0, None, None, None, None, None, None, 2.2],
            "priority": [1, 2, 3, 4, None, None, 6, 7],
            "_metric": [0.0] * 8,
        }
    )
    frame = pl.concat([claims] * 600, rechunk=False).lazy()
    allocate = links.CollateralLinkAllocator._allocate_slices
    with monkeypatch.context() as patch:
        patch.setattr(polars_plugins, "plugin_library", lambda: None)
        reference, missing = allocate(frame, claim_count=4800)

    def fail(*args: object) -> None:
        pytest.fail("Large claims should stay in Polars with the plugin installed")

    monkeypatch.setattr(links, "_residual_fill", fail)
    actual, findings = allocate(frame, claim_count=4800)
    assert findings == missing == [None, "absent"]
    assert_frame_equal(actual.collect(), reference.collect(), check_exact=True)


def test_claim_counter_uses_links_instead_of_loans(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.benchmarks.linked_portfolio import CONFIG, linked_book
    from tests.fixtures.raw_bundle import seal_raw_table

    from rwa_calc.api import IncrementalCalculator

    # C1 links all 375 pools. As we add one more claim the connected
    # component is unchanged, with just 1,126 distinct loans in both cases.
    data = linked_book(375)
    links = data.collateral_links
    assert links is not None
    first = links.filter(pl.col("priority") == 1)
    extra = first.with_columns(
        beneficiary_reference=pl.col("beneficiary_reference").str.replace("A1-", "A2-"),
        priority=pl.lit(3).cast(pl.Int64),
    )
    common = first.with_columns(
        beneficiary_reference=pl.lit("C1"), priority=pl.lit(4).cast(pl.Int64)
    )
    pool = pl.concat([links, common, extra], how="vertical_relaxed")
    calls: list[Path] = []
    native = polars_plugins.residual_fill

    def observe(path: Path) -> pl.Expr:
        calls.append(path)
        return native(path)

    monkeypatch.setattr(polars_plugins, "residual_fill", observe)
    for count in (1499, 1500):
        calls.clear()
        book = replace(data, collateral_links=seal_raw_table(pool.head(count), "collateral_links"))
        session = IncrementalCalculator(book, CONFIG)
        assert not session.baseline.errors
        assert bool(calls) == (count == 1500)
        calls.clear()
        edit = {"A1-0": 510_000.0}
        quote = session.quote_loans(edit)
        assert quote.mode == "indexed" and quote.repriced_loans == 1126
        assert quote.affected is not None and not quote.errors
        assert bool(calls) == (count == 1500)
        with monkeypatch.context() as patch:
            patch.setattr(polars_plugins, "plugin_library", lambda: None)
            reference = session.quote_loans(edit)
        assert reference.affected is not None
        assert quote.total_rwa == reference.total_rwa
        assert_frame_equal(
            quote.affected.sort("source_exposure_reference"),
            reference.affected.sort("source_exposure_reference"),
            check_exact=True,
        )


def test_pipeline_dispatch_and_floor_parity(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.fixtures.raw_bundle import seal_raw_table
    from tests.unit.api.test_irb_quotes import _CONFIG, _portfolio

    from rwa_calc.engine.pipeline import PipelineOrchestrator

    base = _portfolio(maturity=date(2032, 1, 1))
    replicas = pl.LazyFrame({"i": range(4096)})

    def expand(name: str, *refs: str) -> pl.LazyFrame:
        table = getattr(base, name).join(replicas, how="cross")
        expanded = table.with_columns(
            pl.concat_str(ref, "i", separator="_").alias(ref) for ref in refs
        ).drop("i")
        return seal_raw_table(expanded.collect(), name)

    data = replace(
        base,
        counterparties=expand("counterparties", "counterparty_reference"),
        loans=expand("loans", "loan_reference", "counterparty_reference"),
        ratings=expand("ratings", "rating_reference", "counterparty_reference"),
        lending_mappings=expand(
            "lending_mappings", "parent_counterparty_reference", "child_counterparty_reference"
        ),
    )
    with monkeypatch.context() as patch:
        patch.setattr(polars_plugins, "plugin_library", lambda: None)
        patch.setattr(lg, "_resolve_forest", lambda *_: None)
        reference = PipelineOrchestrator().run_with_data(data, _CONFIG)
    calls = []
    native = polars_plugins.ordered_window

    def observed(path: Path, key: str, amount: pl.Expr) -> pl.Expr:
        calls.append(key)
        return native(path, key, amount)

    monkeypatch.setattr(polars_plugins, "ordered_window", observed)
    actual = PipelineOrchestrator().run_with_data(data, _CONFIG)
    assert not actual.errors and not reference.errors
    assert calls == [lg.OBLIGOR_GROUP_KEY] * 2
    assert actual.output_floor_summary == reference.output_floor_summary
    assert actual.el_summary == reference.el_summary
    ledger = actual.results.collect()
    assert ledger.height == 16384 and ledger["rwa_final"].sum() > 0
    assert_frame_equal(
        ledger.sort("exposure_reference"),
        reference.results.collect().sort("exposure_reference"),
        check_exact=True,
    )
