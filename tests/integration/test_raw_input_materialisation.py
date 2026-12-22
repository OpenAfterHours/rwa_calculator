"""
Integration tests: the raw input tables are read once, at the pipeline's entry.

Pipeline position:
    RawDataBundle -> [materialise_raw_inputs] -> every stage

Key responsibilities:
- Hold the invariant that fixed the Polars 2 upgrade: after the entry, **no
  plan the pipeline collects carries a file scan**. The hierarchy and
  referential-integrity plans reference the input tables over a thousand times
  each; left as scans those are a thousand scan leaves, and Polars 2.x's
  in-memory engine never returns from such a plan. The
  unit tests in ``tests/unit/test_materialise.py`` show the function collects
  a bundle; this file shows the pipeline and the loaders actually call it, on
  every plan, which is the part a later refactor can quietly undo.
- Bound what spill mode puts back. With ``spill_edges`` a stage edge is a parquet
  file, so the plans downstream of it reach that file through scans again, by
  design. They must stay a long way below the count the engine stops returning
  from.
- Show the change is number-neutral: the same data handed over as lazy parquet
  scans and as in-memory frames produces the same ledger, row order included.
- Pin the loader boundary's two behaviours on a table it cannot read: date
  text loads (Polars 2 removed the cast that used to read it), and a file that
  passes its schema probe but cannot be read in full is a load error.

Why a recorder and not a timeout
--------------------------------
The failure being guarded is a hang. A test that waits for one is slow when it
passes and says nothing useful when it fails. Counting scan leaves in each plan
as it is collected fails immediately, on a three-row portfolio, and names the
plan.

References:
- src/rwa_calc/engine/materialise.py::materialise_raw_inputs
- docs/architecture/pipeline-collect-barriers.md ("Raw inputs")
"""

from __future__ import annotations

import threading
from dataclasses import fields, replace
from datetime import date
from typing import TYPE_CHECKING, Any

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.edges import brand, sealed_edge_of
from rwa_calc.domain.enums import ErrorSeverity
from rwa_calc.engine.loader import CSVLoader, DataLoadError, DataSourceConfig, ParquetLoader
from rwa_calc.engine.materialise import _lazy_leaves
from rwa_calc.engine.pipeline import PipelineOrchestrator

from .conftest import make_counterparty, make_loan, make_raw_data_bundle

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from rwa_calc.contracts.bundles import RawDataBundle

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: How a file scan renders in a Polars plan (``Parquet SCAN [path]``).
_SCAN = " SCAN ["

_REPORTING_DATE = date(2025, 12, 31)

#: The most file scans any one plan of a spill-mode run may carry. Measured on the
#: 10k benchmark portfolio, CRR and Basel 3.1: 19 in any collect and 33 in any
#: sink. Polars 2.2's in-memory engine returns from 1,024 and not from 2,048.
_SPILL_SCAN_LEAF_CEILING = 100


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _in_memory_bundle() -> RawDataBundle:
    """Three corporates, three loans - deliberately not in reference order."""
    counterparties = [
        make_counterparty(counterparty_reference=ref) for ref in ("CP_C", "CP_A", "CP_B")
    ]
    loans = [
        make_loan(loan_reference=f"LN_{ref}", counterparty_reference=f"CP_{ref}", drawn_amount=amt)
        for ref, amt in (("B", 2_000_000.0), ("C", 3_000_000.0), ("A", 1_000_000.0))
    ]
    return make_raw_data_bundle(counterparties=counterparties, loans=loans)


def _as_parquet_scans(bundle: RawDataBundle, directory: Path) -> RawDataBundle:
    """The same bundle with every top-level table behind a lazy parquet scan.

    The tables are already sealed, so writing one out and scanning it back gives
    a frame of exactly the declared shape; the brand is carried over because a
    caller who builds a bundle from scans seals the scans.
    """
    scans: dict[str, pl.LazyFrame] = {}
    for spec in fields(bundle):
        frame = getattr(bundle, spec.name)
        if not isinstance(frame, pl.LazyFrame):
            continue
        path = directory / f"{spec.name}.parquet"
        frame.collect().write_parquet(path)
        edge_name = sealed_edge_of(frame)
        assert edge_name is not None, f"{spec.name} is not a sealed table"
        scans[spec.name] = brand(pl.scan_parquet(path), edge_name)
    return replace(bundle, **scans)


def _record_scan_leaves(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    """Record, for every plan the calling thread collects, how many scans it carries.

    Patches ``LazyFrame.collect``, ``LazyFrame.sink_parquet`` and
    ``pl.collect_all`` on the class / module, so every call site is seen however
    it is spelt. Each record is ``(kind, scan_leaves)`` in call order. Eager
    ``DataFrame`` operations are not recorded: they run on a frame that is
    already in memory.
    """
    owner = threading.get_ident()
    records: list[tuple[str, int]] = []
    original_collect = pl.LazyFrame.collect
    original_sink = pl.LazyFrame.sink_parquet
    original_collect_all = pl.collect_all

    def scans(lf: pl.LazyFrame) -> int:
        return lf.explain(optimized=False).count(_SCAN)

    def recording_collect(self: pl.LazyFrame, *args: Any, **kwargs: Any) -> Any:
        if threading.get_ident() == owner:
            records.append(("collect", scans(self)))
        return original_collect(self, *args, **kwargs)

    def recording_sink(self: pl.LazyFrame, *args: Any, **kwargs: Any) -> Any:
        if threading.get_ident() == owner:
            records.append(("sink", scans(self)))
        return original_sink(self, *args, **kwargs)

    def recording_collect_all(lazy_frames: Any, *args: Any, **kwargs: Any) -> Any:
        plans = list(lazy_frames)
        if threading.get_ident() == owner:
            records.append(("collect_all", sum(scans(lf) for lf in plans)))
        return original_collect_all(plans, *args, **kwargs)

    monkeypatch.setattr(pl.LazyFrame, "collect", recording_collect)
    monkeypatch.setattr(pl.LazyFrame, "sink_parquet", recording_sink)
    monkeypatch.setattr(pl, "collect_all", recording_collect_all)
    assert pl.LazyFrame.collect is recording_collect, "collect patch did not apply"
    assert pl.LazyFrame.sink_parquet is recording_sink, "sink_parquet patch did not apply"
    assert pl.collect_all is recording_collect_all, "collect_all patch did not apply"
    return records


# ---------------------------------------------------------------------------
# The pipeline entry
# ---------------------------------------------------------------------------


class TestPipelineEntry:
    """``run_with_data`` reads a caller's scan-backed bundle once, then never again."""

    def test_no_plan_after_the_entry_carries_a_file_scan(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Arrange
        bundle = _as_parquet_scans(_in_memory_bundle(), tmp_path)
        tables = sum(1 for _ in _lazy_leaves(bundle))
        config = CalculationConfig.crr(reporting_date=_REPORTING_DATE)
        records = _record_scan_leaves(monkeypatch)

        # Act
        result = PipelineOrchestrator().run_with_data(bundle, config)
        seen = list(records)
        monkeypatch.undo()

        # Assert - the run was a real one, and the recorder saw it
        assert result.results.collect().height == 3
        assert len(seen) > 20, f"only {len(seen)} collects recorded - the patch saw no run"
        # the first thing the run does is read every table, in one batch
        assert seen[0] == ("collect_all", tables), seen[:3]
        # ... and nothing it collects afterwards reaches back to a file
        later = [(index, kind, n) for index, (kind, n) in enumerate(seen[1:], start=1) if n]
        assert not later, (
            f"{len(later)} plan(s) collected after the entry still carry a file scan "
            f"(call index, kind, scan leaves): {later[:10]}. A raw input table has "
            "reached a stage as a lazy scan; Polars 2.x's in-memory engine never "
            "returns from a plan with a thousand of them. Read it through "
            "materialise_raw_inputs."
        )

    def test_spill_mode_plans_stay_far_below_the_scan_count_that_hangs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Arrange
        inputs, spill_dir = tmp_path / "inputs", tmp_path / "spill"
        inputs.mkdir()
        spill_dir.mkdir()
        bundle = _as_parquet_scans(_in_memory_bundle(), inputs)
        tables = sum(1 for _ in _lazy_leaves(bundle))
        config = replace(
            CalculationConfig.crr(reporting_date=_REPORTING_DATE),
            spill_edges=True,
            spill_dir=spill_dir,
        )
        records = _record_scan_leaves(monkeypatch)

        # Act
        result = PipelineOrchestrator().run_with_data(bundle, config)
        seen = list(records)
        monkeypatch.undo()

        # Assert - a real spill run: the inputs read once, then edges sunk to disk
        assert result.results.collect().height == 3
        assert seen[0] == ("collect_all", tables), seen[:3]
        assert any(kind == "sink" for kind, _ in seen), "no stage edge was spilled"
        # ... whose plans do read spilled edges back, and only a few at a time
        worst = max(n for _, n in seen[1:])
        assert worst > 0, "no plan read a spilled edge back - the recorder saw no spill run"
        assert worst <= _SPILL_SCAN_LEAF_CEILING, (
            f"a spill-mode plan carries {worst} file scans (ceiling "
            f"{_SPILL_SCAN_LEAF_CEILING}); Polars 2.x's in-memory engine never returns "
            "from a plan with a thousand of them. A stage is fanning a spilled edge out: "
            "read it once at the stage's entry."
        )

    def test_scan_backed_and_in_memory_bundles_give_the_same_ledger(self, tmp_path: Path) -> None:
        # Arrange
        in_memory = _in_memory_bundle()
        scanned = _as_parquet_scans(_in_memory_bundle(), tmp_path)
        config = CalculationConfig.crr(reporting_date=_REPORTING_DATE)

        # Act
        from_memory = PipelineOrchestrator().run_with_data(in_memory, config)
        from_scans = PipelineOrchestrator().run_with_data(scanned, config)

        # Assert - equals() is order-sensitive
        expected = from_memory.results.collect()
        actual = from_scans.results.collect()
        assert expected.height == 3
        assert actual.schema == expected.schema
        assert actual.equals(expected, null_equal=True)
        assert [e.code for e in from_scans.errors] == [e.code for e in from_memory.errors]

    def test_the_callers_bundle_is_not_modified(self, tmp_path: Path) -> None:
        """Bundles are immutable: the caller's own frames are still their scans."""
        # Arrange
        bundle = _as_parquet_scans(_in_memory_bundle(), tmp_path)
        config = CalculationConfig.crr(reporting_date=_REPORTING_DATE)

        # Act
        PipelineOrchestrator().run_with_data(bundle, config)

        # Assert
        assert all(lf.explain(optimized=False).count(_SCAN) == 1 for lf in _lazy_leaves(bundle))


# ---------------------------------------------------------------------------
# The file loaders
# ---------------------------------------------------------------------------


class TestFileLoaders:
    """A loader hands back tables it has already read."""

    def test_parquet_loader_returns_collected_tables(
        self, tmp_path: Path, write_minimal_crr_dataset: Callable[[Path], DataSourceConfig]
    ) -> None:
        # Arrange
        source = write_minimal_crr_dataset(tmp_path)

        # Act
        bundle = ParquetLoader(tmp_path, config=source, enforce_schemas=True).load()

        # Assert
        leaves = list(_lazy_leaves(bundle))
        assert len(leaves) >= 5
        assert [lf.explain(optimized=False).count(_SCAN) for lf in leaves] == [0] * len(leaves)
        assert bundle.loans.collect()["loan_reference"].to_list() == ["LN_001"]
        assert sealed_edge_of(bundle.loans) == "raw_loans"

    def test_date_text_in_a_parquet_feed_is_read(
        self, tmp_path: Path, write_minimal_crr_dataset: Callable[[Path], DataSourceConfig]
    ) -> None:
        """A feed that stores dates as strings loads; Polars 2 removed the cast that read it.

        The unreadable one is nulled and the dtype drift reported (DQ014), as
        before - the load does not fail.
        """
        # Arrange
        source = write_minimal_crr_dataset(tmp_path)
        pl.DataFrame(
            {
                "loan_reference": ["LN_001", "LN_002", "LN_003"],
                "counterparty_reference": ["CP_001"] * 3,
                "drawn_amount": [1.0, 2.0, 3.0],
                "maturity_date": ["2030-06-30", "30/06/2030", None],
            }
        ).write_parquet(tmp_path / "loans.parquet")

        # Act
        bundle = ParquetLoader(tmp_path, config=source, enforce_schemas=True).load()

        # Assert
        loans = bundle.loans.collect()
        assert loans.schema["maturity_date"] == pl.Date
        assert loans["maturity_date"].to_list() == [date(2030, 6, 30), None, None]
        drift = [e for e in bundle.errors if e.code == "DQ014" and "maturity_date" in e.message]
        assert len(drift) == 1

    def test_an_all_empty_csv_date_column_loads(self, tmp_path: Path) -> None:
        """An all-empty CSV column is read as String, whatever it was declared as."""
        # Arrange
        source = _write_minimal_csv_dataset(tmp_path, loan_rows=3)

        # Act
        bundle = CSVLoader(tmp_path, config=source, enforce_schemas=True).load()

        # Assert
        loans = bundle.loans.collect()
        assert loans.height == 3
        assert loans.schema["maturity_date"] == pl.Date
        assert loans["maturity_date"].null_count() == 3

    def test_one_bad_csv_amount_is_reported_wherever_it_is(self, tmp_path: Path) -> None:
        """A CSV column is typed from all of its values, so a bad one far down is the
        same finding as a bad one at the top: the column is named and the rest is kept.

        Typed from the first rows only, row 451 stopped the load with a parse error.
        """
        # Arrange
        source = _write_minimal_csv_dataset(tmp_path, loan_rows=500, bad_amount_at=450)

        # Act
        bundle = CSVLoader(tmp_path, config=source, enforce_schemas=True).load()

        # Assert
        (finding,) = [e for e in bundle.errors if e.code == "DQ014"]
        assert (finding.field_name, finding.severity) == ("drawn_amount", ErrorSeverity.ERROR)
        assert bundle.loans.collect()["drawn_amount"].null_count() == 1

    def test_a_table_unreadable_in_full_is_a_load_error(self, tmp_path: Path) -> None:
        """A file that passes its schema probe but cannot be read fails at the load.

        The footer of a Parquet file states its schema, so damaged data pages pass the
        probe. Lazily that surfaced wherever the table was first read in full - a raw
        Polars error from inside a stage. The loader reads every table once, so it is a
        ``DataLoadError`` at the boundary that owns loading.
        """
        # Arrange
        source = _write_minimal_csv_dataset(tmp_path, loan_rows=500)
        files = {}
        for field in _MINIMAL_TABLES:
            frame = pl.read_csv(tmp_path / f"{field}.csv")
            frame.write_parquet(tmp_path / f"{field}.parquet")
            files[f"{field}_file"] = tmp_path / f"{field}.parquet"
        damaged = bytearray((tmp_path / "loans.parquet").read_bytes())
        damaged[4:200] = bytes(196)
        (tmp_path / "loans.parquet").write_bytes(damaged)

        # Act / Assert
        with pytest.raises(DataLoadError, match="Failed to read input tables"):
            ParquetLoader(tmp_path, config=replace(source, **files), enforce_schemas=True).load()


_MINIMAL_TABLES = (
    "counterparties",
    "facilities",
    "loans",
    "facility_mappings",
    "lending_mappings",
)


def _write_minimal_csv_dataset(
    directory: Path, *, loan_rows: int, bad_amount_at: int | None = None
) -> DataSourceConfig:
    """The mandatory tables as CSV, with an all-empty ``maturity_date`` on loans."""
    amounts = [str(float(i + 1)) for i in range(loan_rows)]
    if bad_amount_at is not None:
        amounts[bad_amount_at] = "not-a-number"
    frames = {
        "counterparties": pl.DataFrame(
            {
                "counterparty_reference": ["CP_001"],
                "entity_type": ["corporate"],
                "country_code": ["GB"],
            }
        ),
        "facilities": pl.DataFrame(
            {"facility_reference": ["FAC_001"], "counterparty_reference": ["CP_001"]}
        ),
        "loans": pl.DataFrame(
            {
                "loan_reference": [f"LN_{i:04}" for i in range(loan_rows)],
                "counterparty_reference": ["CP_001"] * loan_rows,
                "drawn_amount": amounts,
                "maturity_date": pl.Series([None] * loan_rows, dtype=pl.String),
            }
        ),
        "facility_mappings": pl.DataFrame(
            {"parent_facility_reference": ["FAC_001"], "child_reference": ["LN_0000"]}
        ),
        "lending_mappings": pl.DataFrame(
            {
                "parent_counterparty_reference": pl.Series([], dtype=pl.String),
                "child_counterparty_reference": pl.Series([], dtype=pl.String),
            }
        ),
    }
    for name, frame in frames.items():
        frame.write_csv(directory / f"{name}.csv")
    return DataSourceConfig(
        counterparties_file=directory / "counterparties.csv",
        facilities_file=directory / "facilities.csv",
        loans_file=directory / "loans.csv",
        facility_mappings_file=directory / "facility_mappings.csv",
        lending_mappings_file=directory / "lending_mappings.csv",
    )
