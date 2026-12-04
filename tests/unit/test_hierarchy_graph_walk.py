"""
The parent-child walk behind the ultimate-parent and facility-root lookups.

``engine.hierarchy.graph._resolve_graph_eager`` walks every child of a collected
edge set up to its root and returns one row per child: the root, the depth, the
ancestors passed on the way, and whether the walk was cut off at ``max_depth``.
The org graph reads all of it (``build_ultimate_parent_lazy``); the facility
graph reads the root and the depth.

Two things are pinned here.

The rows themselves, for every shape the walk has a branch for: a chain, shared
parents, a child that is its own parent, a two-node cycle, a chain longer than
``max_depth``, null edges and no edges.

How the ancestor lists are built. Handing Polars a Python list of lists builds
one Series per entity in Python: about 150 ms of a 250 ms walk at 60,000
entities, and dearer on Polars 2, where it made the counterparty lookup the one
benchmark case slower than on 1.x (268 ms against 250 ms). The lists are folded
natively from a flat column instead, so the number of Python-level calls into
Polars does not depend on the number of entities
(docs/architecture/pipeline-collect-barriers.md, "Polars 2").
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.engine.hierarchy.graph import _resolve_graph_eager

if TYPE_CHECKING:
    from types import FrameType

_POLARS_PACKAGE = str(Path(pl.__file__).parent)

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _walk(edges: list[tuple[str | None, str | None]], max_depth: int = 10) -> pl.DataFrame:
    """Resolve ``(child, parent)`` edges."""
    frame = pl.DataFrame(
        {"child": [child for child, _ in edges], "parent": [parent for _, parent in edges]},
        schema={"child": pl.String, "parent": pl.String},
    )
    return _resolve_graph_eager(frame, child_col="child", parent_col="parent", max_depth=max_depth)


def _rows(resolved: pl.DataFrame) -> dict[str, tuple[str, int, list[str], bool]]:
    """``{entity: (root, depth, ancestors, truncated)}``."""
    return {
        row["entity"]: (row["root"], row["depth"], row["ancestors"], row["truncated"])
        for row in resolved.to_dicts()
    }


def _polars_calls_during_walk(entities: int) -> int:
    """Python-level calls into the Polars package while walking ``entities`` two-step chains."""
    edges: list[tuple[str | None, str | None]] = []
    for index in range(entities // 2):
        edges.append((f"LEAF{index}", f"MID{index}"))
        edges.append((f"MID{index}", f"TOP{index}"))
    frame = pl.DataFrame(
        {"child": [child for child, _ in edges], "parent": [parent for _, parent in edges]},
        schema={"child": pl.String, "parent": pl.String},
    )
    calls = 0

    def count(frame_: FrameType, event: str, _arg: object) -> None:
        nonlocal calls
        if event == "call" and frame_.f_code.co_filename.startswith(_POLARS_PACKAGE):
            calls += 1

    previous = sys.getprofile()
    sys.setprofile(count)
    try:
        resolved = _resolve_graph_eager(frame, child_col="child", parent_col="parent")
    finally:
        sys.setprofile(previous)
    assert resolved.height == entities
    return calls


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def test_a_chain_lists_each_ancestor_parent_first_and_root_last() -> None:
    rows = _rows(_walk([("SUB", "MID"), ("MID", "TOP")]))

    assert rows == {
        "SUB": ("TOP", 2, ["MID", "TOP"], False),
        "MID": ("TOP", 1, ["TOP"], False),
    }


def test_children_of_one_parent_each_get_the_whole_chain() -> None:
    rows = _rows(_walk([("A", "P"), ("B", "P"), ("P", "R")]))

    assert rows == {
        "A": ("R", 2, ["P", "R"], False),
        "B": ("R", 2, ["P", "R"], False),
        "P": ("R", 1, ["R"], False),
    }


def test_a_child_that_is_its_own_parent_has_an_empty_ancestor_list() -> None:
    """Empty, not null: the group-size figures join on the exploded list."""
    resolved = _walk([("SELF", "SELF"), ("SUB", "TOP")])

    assert _rows(resolved)["SELF"] == ("SELF", 0, [], False)
    assert resolved["ancestors"].null_count() == 0


def test_a_cycle_stops_before_it_returns_to_the_start() -> None:
    rows = _rows(_walk([("A", "B"), ("B", "A")]))

    assert rows == {"A": ("B", 1, ["B"], False), "B": ("A", 1, ["A"], False)}


def test_a_chain_longer_than_the_limit_is_cut_off_and_flagged() -> None:
    chain = [(f"N{index}", f"N{index + 1}") for index in range(5)]

    rows = _rows(_walk(chain, max_depth=3))

    assert rows["N0"] == ("N3", 3, ["N1", "N2", "N3"], True)
    assert rows["N1"] == ("N4", 3, ["N2", "N3", "N4"], True)
    assert rows["N2"] == ("N5", 3, ["N3", "N4", "N5"], False)
    assert rows["N4"] == ("N5", 1, ["N5"], False)


def test_an_edge_missing_either_end_is_not_walked() -> None:
    rows = _rows(_walk([(None, "TOP"), ("ORPHAN", None), ("SUB", "TOP")]))

    assert rows == {"SUB": ("TOP", 1, ["TOP"], False)}


def test_rows_follow_the_order_the_children_were_first_seen_in() -> None:
    resolved = _walk([("C", "TOP"), ("A", "TOP"), ("B", "A"), ("C", "A")])

    assert resolved["entity"].to_list() == ["C", "A", "B"]
    assert _rows(resolved)["C"] == ("TOP", 2, ["A", "TOP"], False)


def test_no_edges_give_no_rows_and_the_full_schema() -> None:
    resolved = _walk([])

    assert resolved.height == 0
    assert resolved.schema == {
        "entity": pl.String,
        "root": pl.String,
        "depth": pl.Int32,
        "ancestors": pl.List(pl.String),
        "truncated": pl.Boolean,
    }


def test_the_columns_keep_their_order_and_types() -> None:
    resolved = _walk([("SUB", "TOP")])

    assert list(resolved.schema.items()) == [
        ("entity", pl.String),
        ("root", pl.String),
        ("depth", pl.Int32),
        ("ancestors", pl.List(pl.String)),
        ("truncated", pl.Boolean),
    ]


def test_the_caller_names_the_columns_and_gets_only_the_ones_it_names() -> None:
    """What the facility root lookup asks for: no ancestors, no truncation flag."""
    edges = pl.DataFrame(
        {"child": ["SUB", "MID"], "parent": ["MID", "TOP"]},
        schema={"child": pl.String, "parent": pl.String},
    )

    resolved = _resolve_graph_eager(
        edges,
        child_col="child",
        parent_col="parent",
        entity_as="facility",
        root_as="root_facility",
        depth_as="levels",
        ancestors_as=None,
        truncated_as=None,
    )

    assert list(resolved.schema.items()) == [
        ("facility", pl.String),
        ("root_facility", pl.String),
        ("levels", pl.Int32),
    ]
    assert resolved.rows() == [("SUB", "TOP", 2), ("MID", "TOP", 1)]


def test_a_renamed_ancestor_column_carries_the_same_lists() -> None:
    edges = pl.DataFrame(
        {"child": ["SUB", "MID"], "parent": ["MID", "TOP"]},
        schema={"child": pl.String, "parent": pl.String},
    )

    resolved = _resolve_graph_eager(
        edges,
        child_col="child",
        parent_col="parent",
        entity_as="counterparty",
        ancestors_as="ancestor_references",
        truncated_as=None,
    )

    assert resolved.columns == ["counterparty", "root", "depth", "ancestor_references"]
    assert resolved["ancestor_references"].to_list() == [["MID", "TOP"], ["TOP"]]


# ---------------------------------------------------------------------------
# How the lists are built
# ---------------------------------------------------------------------------


def test_python_calls_into_polars_do_not_grow_with_the_number_of_entities() -> None:
    """A count, not a timing: it reads the same on a loaded worker."""
    small = _polars_calls_during_walk(entities=200)

    large = _polars_calls_during_walk(entities=2_000)

    assert large == small, (
        f"walking 2,000 entities made {large} Python calls into Polars against {small} for 200. "
        "Something is built per entity in Python; the usual cause is a Python list of lists "
        "handed to a Polars constructor (one Series per row)."
    )
