"""Tests for stage-edge materialisation — eager edges, spill mode, event capture.

Migration Phase 1 (docs/plans/target-architecture-migration.md): stages
exchange materialised frames; spill failure raises (never a silent in-memory
fallback); every edge records an EdgeEvent into the run capture.

Also the input side of the same discipline: ``materialise_raw_inputs`` reads
every raw table once at the pipeline's entry, so no downstream plan carries a
file scan (Polars 2.x's in-memory engine never returns from a plan that reaches
a file through a thousand of them).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from rwa_calc.contracts.bundles import (
    RawDataBundle,
    RawSFTBundle,
    SftCollateralBundle,
    SftTradeBundle,
)
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.edges import (
    SFT_TABLE_EDGES,
    EdgeColumn,
    EdgeContract,
    EdgeContractViolation,
    seal_lenient,
    sealed_edge_of,
)
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import SFT_COLLATERAL_SCHEMA, SFT_TRADE_SCHEMA
from rwa_calc.engine.materialise import (
    SpillError,
    _lazy_leaves,
    begin_edge_capture,
    current_edge_events,
    end_edge_capture,
    materialise_branches,
    materialise_edge,
    materialise_raw_inputs,
    materialise_sealed_edge,
    plan_node_count,
)
from tests.fixtures.ccr.golden_ccr_a6 import build_ccr_a6_bundle
from tests.fixtures.raw_bundle import make_raw_bundle

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def cpu_config() -> CalculationConfig:
    """Default config — in-memory edges."""
    return CalculationConfig.crr(reporting_date=date(2024, 12, 31))


@pytest.fixture()
def spill_config(tmp_path: Path) -> CalculationConfig:
    """Config with spill-to-parquet edges."""
    config = CalculationConfig.crr(reporting_date=date(2024, 12, 31), spill_dir=tmp_path)
    return replace(config, spill_edges=True)


def _sample_lf() -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "id": [1, 2, 3],
            "value": [10.0, 20.0, 30.0],
        }
    )


# ---------------------------------------------------------------------------
# materialise_edge — in-memory
# ---------------------------------------------------------------------------


class TestMaterialiseEdgeInMemory:
    """In-memory edge semantics (the default)."""

    def test_returns_lazyframe_with_same_data(self, cpu_config: CalculationConfig) -> None:
        result = materialise_edge(_sample_lf(), cpu_config, "edge_test")

        assert isinstance(result, pl.LazyFrame)
        assert result.collect().to_dicts() == _sample_lf().collect().to_dicts()

    def test_result_plan_is_shallow(self, cpu_config: CalculationConfig) -> None:
        deep = _sample_lf()
        for i in range(50):
            deep = deep.with_columns((pl.col("value") + i).alias(f"v{i}"))

        result = materialise_edge(deep, cpu_config, "depth_test")

        assert plan_node_count(result) < plan_node_count(deep)

    def test_no_spill_files_created(self, cpu_config: CalculationConfig, tmp_path: Path) -> None:
        token = begin_edge_capture()
        materialise_edge(_sample_lf(), cpu_config, "no_spill")
        end_edge_capture(token)

        assert list(tmp_path.glob("*.parquet")) == []


# ---------------------------------------------------------------------------
# materialise_edge — spill mode
# ---------------------------------------------------------------------------


class TestMaterialiseEdgeSpill:
    """Spill-to-parquet edge semantics (opt-in)."""

    def test_spill_roundtrip_preserves_data(self, spill_config: CalculationConfig) -> None:
        token = begin_edge_capture()
        result = materialise_edge(_sample_lf(), spill_config, "spill_roundtrip")
        rows = result.collect().to_dicts()
        events = end_edge_capture(token)

        assert rows == _sample_lf().collect().to_dicts()
        assert events[0].spilled is True

    def test_spill_files_cleaned_up_at_capture_end(
        self, spill_config: CalculationConfig, tmp_path: Path
    ) -> None:
        token = begin_edge_capture()
        materialise_edge(_sample_lf(), spill_config, "spill_cleanup")
        assert len(list(tmp_path.glob("*.parquet"))) == 1

        end_edge_capture(token)

        assert list(tmp_path.glob("*.parquet")) == []

    def test_spill_failure_raises_never_falls_back(self, spill_config: CalculationConfig) -> None:
        """A sink failure must raise SpillError, not silently collect in-memory."""

        # map_elements with a Python callable cannot be sunk by the streaming
        # engine in all cases; force failure deterministically with a plan
        # that raises during execution.
        def _boom(_: int) -> int:
            raise ValueError("forced sink failure")

        failing = _sample_lf().with_columns(
            pl.col("id").map_elements(_boom, return_dtype=pl.Int64).alias("boom")
        )

        with pytest.raises(SpillError, match="spill-to-parquet failed for edge 'spill_fail'"):
            materialise_edge(failing, spill_config, "spill_fail")

    def test_streaming_collect_engine_is_deprecated_alias(self, tmp_path: Path) -> None:
        """collect_engine='streaming' still spills, with one warning per run.

        Captures via a handler attached directly to the module logger —
        caplog relies on propagation to root, which configure_logging
        disables for the rwa_calc namespace when other tests on the same
        xdist worker have run the pipeline.
        """
        config = CalculationConfig.crr(
            reporting_date=date(2024, 12, 31),
            collect_engine="streaming",
            spill_dir=tmp_path,
        )
        records: list[logging.LogRecord] = []

        class _ListHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        module_logger = logging.getLogger("rwa_calc.engine.materialise")
        handler = _ListHandler(level=logging.WARNING)
        module_logger.addHandler(handler)
        old_level = module_logger.level
        module_logger.setLevel(logging.WARNING)
        try:
            token = begin_edge_capture()
            materialise_edge(_sample_lf(), config, "deprecated_streaming")
            materialise_edge(_sample_lf(), config, "deprecated_streaming_2")
            events = end_edge_capture(token)
        finally:
            module_logger.removeHandler(handler)
            module_logger.setLevel(old_level)

        assert all(e.spilled for e in events)
        deprecations = [r for r in records if "deprecated" in r.getMessage()]
        assert len(deprecations) == 1, "deprecation warning must fire once per run"


# ---------------------------------------------------------------------------
# Edge-event capture
# ---------------------------------------------------------------------------


class TestEdgeCapture:
    """The per-run materialisation map."""

    def test_events_record_label_rows_and_timing(self, cpu_config: CalculationConfig) -> None:
        token = begin_edge_capture()
        materialise_edge(_sample_lf(), cpu_config, "capture_a")
        materialise_edge(_sample_lf().head(2), cpu_config, "capture_b")
        events = end_edge_capture(token)

        assert [e.label for e in events] == ["capture_a", "capture_b"]
        assert [e.rows for e in events] == [3, 2]
        assert all(e.columns == 2 for e in events)
        assert all(e.wall_ms >= 0 for e in events)
        assert all(e.estimated_bytes > 0 for e in events)

    def test_current_edge_events_snapshots_mid_run(self, cpu_config: CalculationConfig) -> None:
        token = begin_edge_capture()
        materialise_edge(_sample_lf(), cpu_config, "mid_run")

        snapshot = current_edge_events()

        assert [e.label for e in snapshot] == ["mid_run"]
        end_edge_capture(token)
        assert current_edge_events() == []

    def test_plan_nodes_recorded_only_when_requested(self, cpu_config: CalculationConfig) -> None:
        token = begin_edge_capture(count_plan_nodes=True)
        materialise_edge(_sample_lf(), cpu_config, "with_nodes")
        events = end_edge_capture(token)
        assert events[0].plan_nodes is not None and events[0].plan_nodes > 0

        token = begin_edge_capture()
        materialise_edge(_sample_lf(), cpu_config, "without_nodes")
        events = end_edge_capture(token)
        assert events[0].plan_nodes is None

    def test_no_capture_active_is_silent(self, cpu_config: CalculationConfig) -> None:
        """Edges outside an orchestrated run (unit tests, notebooks) just work."""
        result = materialise_edge(_sample_lf(), cpu_config, "no_capture")

        assert result.collect().height == 3
        assert current_edge_events() == []

    def test_event_as_dict_is_manifest_ready(self, cpu_config: CalculationConfig) -> None:
        token = begin_edge_capture()
        materialise_edge(_sample_lf(), cpu_config, "manifest")
        events = end_edge_capture(token)

        payload = events[0].as_dict()

        assert payload["label"] == "manifest"
        assert payload["rows"] == 3
        assert payload["spilled"] is False
        assert "plan_nodes" not in payload


# ---------------------------------------------------------------------------
# materialise_branches
# ---------------------------------------------------------------------------


class TestMaterialiseBranches:
    """Calculator-branch collection."""

    def test_collects_all_branches_in_order(self, cpu_config: CalculationConfig) -> None:
        lf = _sample_lf()
        branches = [lf.filter(pl.col("id") == 1), lf.filter(pl.col("id") > 1)]

        first, second = materialise_branches(branches, cpu_config, ["one", "rest"])

        assert isinstance(first, pl.DataFrame)
        assert (first.height, second.height) == (1, 2)

    def test_branch_events_recorded(self, cpu_config: CalculationConfig) -> None:
        lf = _sample_lf()
        token = begin_edge_capture()
        materialise_branches(
            [lf.filter(pl.col("id") == 1), lf.filter(pl.col("id") > 1)],
            cpu_config,
            ["one", "rest"],
        )
        events = end_edge_capture(token)

        assert [(e.label, e.rows) for e in events] == [("one", 1), ("rest", 2)]

    def test_spill_mode_roundtrip(self, spill_config: CalculationConfig) -> None:
        lf = _sample_lf()
        token = begin_edge_capture()
        first, second = materialise_branches(
            [lf.filter(pl.col("id") == 1), lf.filter(pl.col("id") > 1)],
            spill_config,
            ["one", "rest"],
        )
        events = end_edge_capture(token)

        assert (first.height, second.height) == (1, 2)
        assert all(e.spilled for e in events)


# ---------------------------------------------------------------------------
# plan_node_count
# ---------------------------------------------------------------------------


class TestPlanNodeCount:
    """The depth-ceiling metric."""

    def test_grows_with_plan_depth(self) -> None:
        shallow = _sample_lf()
        deep = shallow
        for i in range(20):
            deep = deep.with_columns((pl.col("value") * i).alias(f"d{i}"))

        assert plan_node_count(deep) > plan_node_count(shallow)


# ---------------------------------------------------------------------------
# materialise_sealed_edge (migration Phase 3)
# ---------------------------------------------------------------------------


class TestMaterialiseSealedEdge:
    """Conform + materialise + brand at a sealed stage exit."""

    @staticmethod
    def _edge() -> EdgeContract:
        return EdgeContract(
            name="test_sealed_edge",
            columns={
                "id": EdgeColumn(dtype=pl.Int64),
                "value": EdgeColumn(dtype=pl.Float64),
                "is_flagged": EdgeColumn(
                    dtype=pl.Boolean, required=False, default=False, fill_null_default=True
                ),
            },
        )

    def test_returns_branded_eager_backed_frame(self, cpu_config: CalculationConfig) -> None:
        out = materialise_sealed_edge(_sample_lf(), cpu_config, self._edge())

        assert sealed_edge_of(out) == "test_sealed_edge"
        assert plan_node_count(out) <= 2

    def test_output_is_contract_shaped(self, cpu_config: CalculationConfig) -> None:
        lf = _sample_lf().with_columns(pl.lit(1).alias("_scratch"))

        out = materialise_sealed_edge(lf, cpu_config, self._edge()).collect()

        assert out.columns == ["id", "value", "is_flagged"]
        assert out["is_flagged"].to_list() == [False, False, False]

    def test_violation_raises_before_any_collect(self, cpu_config: CalculationConfig) -> None:
        token = begin_edge_capture()
        with pytest.raises(EdgeContractViolation):
            materialise_sealed_edge(_sample_lf().drop("value"), cpu_config, self._edge())
        events = end_edge_capture(token)

        assert events == []

    def test_edge_event_recorded_under_edge_name(self, cpu_config: CalculationConfig) -> None:
        token = begin_edge_capture()
        materialise_sealed_edge(_sample_lf(), cpu_config, self._edge())
        events = end_edge_capture(token)

        assert [e.label for e in events] == ["test_sealed_edge"]

    def test_spill_mode_output_also_branded(self, spill_config: CalculationConfig) -> None:
        token = begin_edge_capture()
        out = materialise_sealed_edge(_sample_lf(), spill_config, self._edge())
        events = end_edge_capture(token)

        assert sealed_edge_of(out) == "test_sealed_edge"
        assert events[0].spilled is True


# ---------------------------------------------------------------------------
# materialise_raw_inputs (the pipeline's input edge)
# ---------------------------------------------------------------------------

#: How a file scan renders in a Polars plan: ``Parquet SCAN [path]`` /
#: ``Csv SCAN [path]``. A collected frame renders as ``DF [...]``.
_SCAN = " SCAN ["


def _scans(lf: pl.LazyFrame) -> int:
    """Number of file-scan leaves in ``lf``'s unoptimised plan."""
    return lf.explain(optimized=False).count(_SCAN)


def _scan_backed_bundle(directory: Path) -> RawDataBundle:
    """A bundle whose tables are lazy parquet scans, as a caller's own may be.

    Rows are written deliberately out of key order, so "row order survives" is
    a claim about the function and not about data that was sorted anyway.
    """
    tables = {
        "counterparties": pl.DataFrame(
            {
                "counterparty_reference": ["CP_C", "CP_A", "CP_B"],
                "entity_type": ["corporate", "corporate", "institution"],
                "country_code": ["GB", "FR", "GB"],
            }
        ),
        "facilities": pl.DataFrame(
            {
                "facility_reference": ["FAC_2", "FAC_1"],
                "counterparty_reference": ["CP_A", "CP_C"],
            }
        ),
        "loans": pl.DataFrame(
            {
                "loan_reference": ["LN_3", "LN_1", "LN_2"],
                "counterparty_reference": ["CP_B", "CP_C", "CP_A"],
                "drawn_amount": [3.0, 1.0, 2.0],
            }
        ),
        "facility_mappings": pl.DataFrame(
            {
                "parent_facility_reference": ["FAC_2", "FAC_1"],
                "child_reference": ["LN_2", "LN_1"],
            }
        ),
    }
    scans: dict[str, pl.LazyFrame] = {}
    for name, frame in tables.items():
        path = directory / f"{name}.parquet"
        frame.write_parquet(path)
        scans[name] = pl.scan_parquet(path)
    return make_raw_bundle(**scans)


def _sft_bundle() -> RawSFTBundle:
    """A sealed one-trade SFT bundle, for the nested-leaf walk."""
    trades = pl.DataFrame(
        [{"sft_trade_id": "SFT_1", "netting_set_id": "NS_1", "counterparty_reference": "CP_A"}],
        schema=dtypes_of(SFT_TRADE_SCHEMA),
    )
    collateral = pl.DataFrame(
        [{"sft_collateral_reference": "COLL_1", "netting_set_id": "NS_1"}],
        schema=dtypes_of(SFT_COLLATERAL_SCHEMA),
    )
    sealed_trades, *_ = seal_lenient(trades.lazy(), SFT_TABLE_EDGES["sft_trades"])
    sealed_collateral, *_ = seal_lenient(collateral.lazy(), SFT_TABLE_EDGES["sft_collateral"])
    return RawSFTBundle(
        trades=SftTradeBundle(sft_trades=sealed_trades),
        collateral=SftCollateralBundle(sft_collateral=sealed_collateral),
    )


class TestMaterialiseRawInputs:
    """Every raw table is read once at the entry; nothing downstream scans a file."""

    def test_no_frame_carries_a_file_scan_afterwards(self, tmp_path: Path) -> None:
        # Arrange - the four supplied tables really are scans going in
        bundle = _scan_backed_bundle(tmp_path)
        scans_before = sum(_scans(lf) for lf in _lazy_leaves(bundle))

        # Act
        out = materialise_raw_inputs(bundle)

        # Assert
        assert scans_before == 4
        assert [_scans(lf) for lf in _lazy_leaves(out)] == [0] * len(list(_lazy_leaves(out)))

    def test_every_frame_is_a_single_collected_leaf(self, tmp_path: Path) -> None:
        out = materialise_raw_inputs(_scan_backed_bundle(tmp_path))

        assert {plan_node_count(lf) for lf in _lazy_leaves(out)} == {1}

    def test_values_schema_and_row_order_are_unchanged(self, tmp_path: Path) -> None:
        # Arrange
        bundle = _scan_backed_bundle(tmp_path)
        before = [lf.collect() for lf in _lazy_leaves(bundle)]

        # Act
        after = [lf.collect() for lf in _lazy_leaves(materialise_raw_inputs(bundle))]

        # Assert - equals() is order-sensitive; the loan rows went in as 3, 1, 2
        assert len(after) == len(before)
        for was, now in zip(before, after, strict=True):
            assert now.schema == was.schema
            assert now.equals(was, null_equal=True)
        assert materialise_raw_inputs(bundle).loans.collect()["loan_reference"].to_list() == [
            "LN_3",
            "LN_1",
            "LN_2",
        ]

    def test_edge_brands_are_carried_over(self, tmp_path: Path) -> None:
        """A brand does not survive a collect; the rebuilt frames must be re-branded."""
        # Arrange
        bundle = _scan_backed_bundle(tmp_path)
        brands_before = [sealed_edge_of(lf) for lf in _lazy_leaves(bundle)]

        # Act
        out = materialise_raw_inputs(bundle)

        # Assert
        assert [sealed_edge_of(lf) for lf in _lazy_leaves(out)] == brands_before
        assert sealed_edge_of(out.loans) == "raw_loans"
        assert None not in brands_before

    def test_nested_ccr_and_sft_tables_are_reached(self) -> None:
        """The walk follows the composite bundles; it does not stop at the top level."""
        # Arrange - a derivative book and an SFT book, each behind a real plan
        bundle = replace(build_ccr_a6_bundle(), sft=_sft_bundle())
        assert bundle.ccr is not None
        assert bundle.sft is not None
        nested = [
            bundle.ccr.trades.trades,
            bundle.ccr.netting_sets.netting_sets,
            bundle.sft.trades.sft_trades,
            bundle.sft.collateral.sft_collateral,  # type: ignore[union-attr]
        ]
        leaves = list(_lazy_leaves(bundle))
        assert all(any(leaf is lf for leaf in leaves) for lf in nested)
        assert max(plan_node_count(lf) for lf in nested) > 1

        # Act
        out = materialise_raw_inputs(bundle)

        # Assert
        assert out.ccr is not None
        assert out.sft is not None
        assert out.sft.collateral is not None
        rebuilt = [
            out.ccr.trades.trades,
            out.ccr.netting_sets.netting_sets,
            out.sft.trades.sft_trades,
            out.sft.collateral.sft_collateral,
        ]
        assert [plan_node_count(lf) for lf in rebuilt] == [1, 1, 1, 1]
        assert [sealed_edge_of(lf) for lf in rebuilt] == [sealed_edge_of(lf) for lf in nested]
        for was, now in zip(nested, rebuilt, strict=True):
            assert now.collect().equals(was.collect(), null_equal=True)

    def test_absent_optional_tables_stay_absent(self, tmp_path: Path) -> None:
        out = materialise_raw_inputs(_scan_backed_bundle(tmp_path))

        assert out.collateral is None
        assert out.ccr is None
        assert out.sft is None

    def test_errors_already_on_the_bundle_are_kept(self, tmp_path: Path) -> None:
        bundle = _scan_backed_bundle(tmp_path)

        out = materialise_raw_inputs(bundle)

        assert out.errors == bundle.errors

    def test_a_second_call_changes_nothing(self, tmp_path: Path) -> None:
        once = materialise_raw_inputs(_scan_backed_bundle(tmp_path))

        twice = materialise_raw_inputs(once)

        for first, second in zip(_lazy_leaves(once), _lazy_leaves(twice), strict=True):
            assert second.collect().equals(first.collect(), null_equal=True)
            assert sealed_edge_of(second) == sealed_edge_of(first)

    def test_records_no_edge_event(self, tmp_path: Path) -> None:
        """The materialisation map describes stage exits; an input table is not one."""
        token = begin_edge_capture()
        materialise_raw_inputs(_scan_backed_bundle(tmp_path))
        events = end_edge_capture(token)

        assert events == []
