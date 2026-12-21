"""
Stage-edge materialisation for the RWA pipeline.

Pipeline position:
    Called at stage exits and at three intra-stage checkpoints in CRM
    (``crm_post_ead`` and ``crm_pre_guarantee_unified``) and the calculator
    fork (``calc_unified_sa``). See docs/architecture/pipeline-collect-barriers.md
    for the measurements behind each checkpoint. ``materialise_frame`` is
    additionally called from ABOVE the engine, by the COREP and Pillar 3
    generators (via ``reporting/kernel/columns.py::materialise_results``),
    reading a finished results parquet.

Key responsibilities:
- ``materialise_raw_inputs``: collect every raw input table once, at the
  pipeline's entry, so that no downstream plan carries a file scan
- ``materialise_frame``: collect a plan once, in memory, with no config and no
  EdgeEvent — it never touches ``_capture``, so it records nothing wherever it
  is called from
- ``materialise_edge``: eager-collect a stage's output plan once at its exit
- ``materialise_branches``: collect the calculator branches to DataFrames
- ``EdgeEvent`` capture: the per-run materialisation map (label, rows, bytes,
  wall time, spill mode, optional plan-node count)
- Optional spill-to-parquet edge mode; a spill failure RAISES ``SpillError``
  — never a silent in-memory fallback

Architecture (migration Phase 1 — docs/plans/target-architecture-migration.md):
stages exchange materialised frames and laziness is strictly intra-stage.
Bundle fields remain ``pl.LazyFrame``-typed (a cheap ``.lazy()`` wrap over the
eager frame) until the Phase 3 producer seal flips them to ``DataFrame``.

Why eager edges: the constraint on the old lazy-first design was recursive
plan-tree DEPTH, not executor capacity. On very deep plans Polars hard-crashes
(SIGSEGV) during plan construction, the optimizer pass inside ``collect()``,
or Rust ``Drop`` teardown of the nested plan nodes — all BEFORE any executor
runs, so the streaming engine does not avoid it. Measured on Polars 1.37: the
crash threshold is ~25,000 plan nodes for trivial ``with_columns`` chains and
far lower for heavy ``when/then`` + join expressions; unbounded depth also
re-walks the full upstream per consumer during plan construction (~100x
slowdown measured on a 150-row fixture). Materialising at every stage exit
makes the inter-stage failure class unrepresentable; the per-edge plan-node
ceiling tests (tests/integration/test_stage_edges.py) bound the residual
intra-stage depth. The node threshold is a property of the installed Polars
version and must be re-measured on every Polars upgrade. Full investigation:
docs/plans/single-lazy-plan-refactor.md (superseded by this design).

References:
- docs/architecture/pipeline-collect-barriers.md (stage-edge inventory)
- docs/plans/target-architecture-migration.md (Phase 1)
"""

from __future__ import annotations

import logging
import os
import tempfile
import time
from contextvars import ContextVar, Token
from dataclasses import dataclass, field, fields, is_dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import polars as pl

from rwa_calc.contracts.edges import brand, sealed_edge_of

if TYPE_CHECKING:
    from collections.abc import Iterator

    from _typeshed import DataclassInstance

    from rwa_calc.contracts.bundles import RawDataBundle
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.edges import EdgeContract

logger = logging.getLogger(__name__)


class SpillError(RuntimeError):
    """A spill-to-parquet edge failed to sink.

    Raised instead of silently falling back to an in-memory collect: the only
    reason to enable spill mode is a memory ceiling, so a silent fallback
    converts an explicit operator choice into an OOM at the worst moment.
    """


@dataclass(frozen=True)
class EdgeEvent:
    """One materialisation event in the per-run materialisation map."""

    label: str
    rows: int
    columns: int
    estimated_bytes: int
    wall_ms: float
    spilled: bool
    plan_nodes: int | None = None

    def as_dict(self) -> dict[str, object]:
        """Manifest-ready representation."""
        payload: dict[str, object] = {
            "label": self.label,
            "rows": self.rows,
            "columns": self.columns,
            "estimated_bytes": self.estimated_bytes,
            "wall_ms": self.wall_ms,
            "spilled": self.spilled,
        }
        if self.plan_nodes is not None:
            payload["plan_nodes"] = self.plan_nodes
        return payload


@dataclass
class _EdgeCapture:
    """Run-scoped mutable capture of edge events and spill-file lifecycle."""

    count_plan_nodes: bool = False
    events: list[EdgeEvent] = field(default_factory=list)
    spill_paths: list[Path] = field(default_factory=list)
    deprecation_warned: bool = False


_capture: ContextVar[_EdgeCapture | None] = ContextVar("rwa_edge_capture", default=None)


def begin_edge_capture(*, count_plan_nodes: bool = False) -> Token[_EdgeCapture | None]:
    """Start a run-scoped edge capture.

    The orchestrator calls this at run start; ``end_edge_capture`` (in the
    run's ``finally``) returns the events and deletes any spill files.
    ``count_plan_nodes=True`` additionally records the unoptimised plan-node
    count of every incoming edge plan — used by the plan-node ceiling tests;
    off by default because rendering the plan costs a full plan walk.
    """
    return _capture.set(_EdgeCapture(count_plan_nodes=count_plan_nodes))


def current_edge_events() -> list[EdgeEvent]:
    """Snapshot the events captured so far in this run (manifest hook)."""
    cap = _capture.get()
    return list(cap.events) if cap is not None else []


def end_edge_capture(token: Token[_EdgeCapture | None]) -> list[EdgeEvent]:
    """Finish the run's capture: delete spill files, return the event list."""
    cap = _capture.get()
    _capture.reset(token)
    if cap is None:
        return []
    for path in cap.spill_paths:
        try:
            if path.exists():
                path.unlink()
                logger.debug("cleaned up spill file %s", path)
        except OSError:
            logger.warning("failed to clean up spill file %s", path)
    return list(cap.events)


def plan_node_count(lf: pl.LazyFrame) -> int:
    """Count non-blank lines of the UNOPTIMISED logical plan rendering.

    This is the depth-ceiling metric used by the per-edge plan-node ceiling
    tests. It is a *consistent proxy* for native plan-tree size, not an exact
    node census; ceilings pinned against it must be re-measured on every
    Polars upgrade (calibration history: a ">500 nodes" comment survived for
    months while the measured SIGSEGV threshold was ~25,000).
    """
    rendered = lf.explain(optimized=False)
    return sum(1 for line in rendered.splitlines() if line.strip())


def materialise_raw_inputs(bundle: RawDataBundle) -> RawDataBundle:
    """Collect every raw input table once, at the pipeline's entry.

    The input-side counterpart of the stage-exit edges below: after this call
    every frame in the bundle — including the leaves of the nested CCR and SFT
    bundles — is an eager frame behind a ``.lazy()`` wrap, so no plan built
    downstream contains a file scan. Called by the file loaders (before they
    validate what they loaded) and by ``PipelineOrchestrator.run_with_data``
    (which is handed bundles the loaders never saw).

    Why the inputs may not stay lazy scans. A raw table is not read by one
    consumer but by hundreds: the hierarchy stage's exit plan referenced the
    input tables 1,299 times and the referential-integrity check 1,048 times on
    the 10k benchmark portfolio, each reference a separate scan leaf of the
    same file.

    - On Polars 2.x's in-memory engine such a plan does not slow down — it
      **never returns**, with nothing but a ``UserWarning``
      (``POLARS_MAX_BLOCKING_THREAD_COUNT reached (512), this may indicate a
      deadlock``) to say why. Measured on 2.2.0: the benchmark portfolio never
      finished. Nor does a standalone plan that reaches one parquet scan
      through 2,048 leaves, which 1.42.1 collects in 0.7 s; over a collected
      frame 2.2.0 collects the same shape at 8,192 leaves in 2.2 s (snippet:
      docs/architecture/pipeline-collect-barriers.md, "Raw Inputs").
    - Polars 1.x survived it and paid for it: on 1.42.1 the same portfolio ran
      in 6.8 s from scans and 4.8 s from memory, and with ``spill_edges`` in
      178 s against 88 s, the difference being a streaming sink planned over
      1,299 scans.

    Collecting each table once makes both unrepresentable rather than tuned
    around. One ``pl.collect_all`` reads the tables together; a bundle that is
    already eager-backed (an in-memory caller, or a second call on a loaded
    bundle) is collected again at near-zero cost — see ``materialise_frame`` —
    so there is no "already done" marker to keep in step.

    Number-neutral: each table keeps its schema, dtypes, values and row order,
    and its loader edge brand is carried over (a brand does not survive a
    collect, and ``RawDataBundle`` refuses unbranded frames).

    What it costs: the input tables are held in memory for the run instead of
    being re-read per consumer — the declared columns only, since the loader
    seal has already stripped the rest. That holds in spill mode too:
    ``spill_edges`` bounds the *stage edges*, not the inputs.

    Records no ``EdgeEvent``: the materialisation map describes stage exits,
    and an input table is not one.
    """
    leaves = list(_lazy_leaves(bundle))
    if not leaves:
        return bundle
    started = time.perf_counter()
    collected = pl.collect_all(leaves)
    logger.debug(
        "materialised %d raw input tables (%d rows) in %.1f ms",
        len(collected),
        sum(df.height for df in collected),
        (time.perf_counter() - started) * 1000.0,
    )
    return _with_eager_leaves(bundle, iter(collected))


def materialise_frame(lf: pl.LazyFrame) -> pl.LazyFrame:
    """Materialise a plan once, in memory, outside the stage-edge machinery.

    ``materialise_edge`` below is the *stage-boundary* form: it needs a
    ``CalculationConfig`` to make the spill decision, and it reads ``_capture``
    to record an ``EdgeEvent`` into the run's materialisation map. Callers that
    have no config and no stage edge — the reporting generators, reading a
    finished results parquet — still need the in-memory half: collect the
    source once so that many downstream population collects read memory instead
    of re-executing the source plan each time.

    **This function never reads or writes ``_capture``.** That, and not where it
    happens to be called from, is why it contributes nothing to the
    materialisation map: it records nothing even with a capture explicitly open.
    ``_capture`` is a ``ContextVar``, so its scope is DYNAMIC — anything running
    between ``begin_edge_capture`` and ``end_edge_capture`` can see it,
    regardless of which module imports which. Do not "restore" observability
    here by adding capture plumbing because a call turned out to sit inside a
    run; the absence is the design, and it is unconditional.

    Number-neutral: the returned frame carries the same schema, dtypes, values
    and row order as *lf*. Re-materialising an already-eager frame is near-free
    (0.099-0.129 ms, 0.0 MB RSS — Polars hands back the existing buffers rather
    than copying them) against 69-84 ms for the parquet scan it replaces.

    **Not a free win — only use it where MANY consumers read the frame.** It
    materialises the whole frame, so it defeats projection and predicate
    pushdown; against a handful of consumers a plain lazy handle measured 3-5x
    faster. Peak RSS was NOT measurably affected at 373,928 rows (+115 MB, well
    inside run-to-run noise), so do not budget memory from a per-byte
    multiplier. See ``reporting/kernel/columns.py::materialise_results`` for the
    worked split and the full measurement record.
    """
    return lf.collect().lazy()


def _edge_engine(label: str) -> str:
    """PROTOTYPE: per-edge engine choice, for measuring streaming against in-memory."""
    chosen = os.environ.get("RWA_STREAM_EDGES", "").split(",")
    return "streaming" if label in chosen or "all" in chosen else "in-memory"


def materialise_shared(*plans: pl.LazyFrame) -> tuple[pl.LazyFrame, ...]:
    """PROTOTYPE: collect sub-plans that several later plans read, once, together."""
    return tuple(df.lazy() for df in pl.collect_all(plans))


def materialise_edge(
    lf: pl.LazyFrame,
    config: CalculationConfig,
    label: str,
) -> pl.LazyFrame:
    """Materialise a stage's output plan once, at its exit.

    In-memory by default (``lf.collect()`` then a cheap ``.lazy()`` wrap).
    With ``config.spill_edges`` (or the deprecated
    ``collect_engine="streaming"``) the frame is sunk to parquet and scanned
    back, capping peak memory at roughly one column batch; a sink failure
    raises :class:`SpillError` — never a silent in-memory fallback.

    Every call records an :class:`EdgeEvent` into the run's capture (when one
    is active) for the per-run materialisation map.
    """
    cap = _capture.get()
    nodes = plan_node_count(lf) if cap is not None and cap.count_plan_nodes else None

    started = time.perf_counter()
    if _spill_requested(config, cap):
        spill_path = _sink_to_parquet(lf, config, label, cap)
        out = pl.scan_parquet(spill_path)
        rows = int(out.select(pl.len()).collect().item())
        columns = len(out.collect_schema().names())
        estimated_bytes = spill_path.stat().st_size
        spilled = True
        result = out
    else:
        df = lf.collect(engine=_edge_engine(label))
        rows = df.height
        columns = df.width
        estimated_bytes = cast("int", df.estimated_size())
        spilled = False
        result = df.lazy()
    wall_ms = round((time.perf_counter() - started) * 1000.0, 2)

    event = EdgeEvent(
        label=label,
        rows=rows,
        columns=columns,
        estimated_bytes=estimated_bytes,
        wall_ms=wall_ms,
        spilled=spilled,
        plan_nodes=nodes,
    )
    if cap is not None:
        cap.events.append(event)
    logger.debug(
        "edge %s materialised %d rows x %d cols in %.1f ms (%s)",
        label,
        rows,
        columns,
        wall_ms,
        "spill" if spilled else "in-memory",
    )
    return result


def materialise_sealed_edge(
    lf: pl.LazyFrame,
    config: CalculationConfig,
    edge: EdgeContract,
    label: str | None = None,
) -> pl.LazyFrame:
    """Conform ``lf`` to its edge contract, materialise, and brand.

    The Phase 3 producer-seal variant of :func:`materialise_edge`: the plan
    is conformed BEFORE the collect — contract violations raise without
    executing the plan, and the materialised frame is already
    contract-shaped (producer-owned defaults injected, undeclared scratch
    stripped, canonical column order). The eager-backed wrap is branded
    with the edge name so bundle ``__post_init__`` validation
    (``contracts.bundles.SEALED_FRAME_FIELDS``) can verify provenance.

    ``label`` overrides the EdgeEvent label when one contract serves more
    than one edge (e.g. the CCR stage re-seals against the hierarchy_exit
    contract under the ``ccr_exit`` event label) — the BRAND always carries
    the contract name.
    """
    conformed = edge.conform(lf)
    out = materialise_edge(conformed, config, label or edge.name)
    return brand(out, edge.name)


def materialise_sealed_branches(
    branches: list[pl.LazyFrame],
    config: CalculationConfig,
    edges: list[EdgeContract],
) -> list[pl.DataFrame]:
    """Conform each calculator branch to its contract, collect, and brand.

    The branch-exit seal (Phase 3): each plan is conformed BEFORE the
    shared ``collect_all`` (violations raise without executing), and each
    collected DataFrame carries its edge brand — ``setattr`` works on
    DataFrames exactly as on LazyFrames, and the brand is likewise lost on
    any transformation.
    """
    conformed = [edge.conform(lf) for lf, edge in zip(branches, edges, strict=True)]
    results = materialise_branches(conformed, config, [edge.name for edge in edges])
    for df, edge in zip(results, edges, strict=True):
        brand(df, edge.name)
    return results


def materialise_branches(
    branches: list[pl.LazyFrame],
    config: CalculationConfig,
    labels: list[str],
) -> list[pl.DataFrame]:
    """Materialise the calculator branches, replacing ``pl.collect_all()``.

    In-memory mode collects all branches in one ``pl.collect_all`` call;
    spill mode sinks each branch sequentially (peak memory = one branch).
    Each branch records an :class:`EdgeEvent`.
    """
    cap = _capture.get()
    node_counts = (
        [plan_node_count(lf) for lf in branches]
        if cap is not None and cap.count_plan_nodes
        else [None] * len(branches)
    )

    started = time.perf_counter()
    if _spill_requested(config, cap):
        results: list[pl.DataFrame] = []
        for lf, label in zip(branches, labels, strict=True):
            spill_path = _sink_to_parquet(lf, config, cap=cap, label=label)
            results.append(pl.read_parquet(spill_path))
        spilled = True
    else:
        results = list(pl.collect_all(branches, engine=_edge_engine("branches")))
        spilled = False
    wall_ms = round((time.perf_counter() - started) * 1000.0, 2)

    if cap is not None:
        for df, label, nodes in zip(results, labels, node_counts, strict=True):
            cap.events.append(
                EdgeEvent(
                    label=label,
                    rows=df.height,
                    columns=df.width,
                    estimated_bytes=cast("int", df.estimated_size()),
                    # collect_all computes branches together; attribute the
                    # shared wall time to each branch rather than inventing
                    # a split.
                    wall_ms=wall_ms,
                    spilled=spilled,
                    plan_nodes=nodes,
                )
            )
    return results


def _lazy_leaves(node: DataclassInstance) -> Iterator[pl.LazyFrame]:
    """Yield every ``LazyFrame`` held by a bundle, depth-first in field order.

    Walks nested bundle dataclasses (``RawDataBundle.ccr`` / ``.sft`` and the
    single-table bundles inside them) so a table added to any of them is
    reached without being named here. ``_with_eager_leaves`` walks in the same
    order — the two must stay in step, which is why both read ``fields()``.
    """
    for spec in fields(node):
        value = getattr(node, spec.name)
        if isinstance(value, pl.LazyFrame):
            yield value
        elif is_dataclass(value) and not isinstance(value, type):
            yield from _lazy_leaves(value)


def _with_eager_leaves[BundleT: DataclassInstance](
    node: BundleT, collected: Iterator[pl.DataFrame]
) -> BundleT:
    """Rebuild a bundle with each ``LazyFrame`` replaced by its collected frame.

    Consumes *collected* in ``_lazy_leaves`` order. Each replacement carries the
    original frame's edge brand, so the rebuilt bundle passes the same
    ``__post_init__`` provenance check the original did.
    """
    changes: dict[str, object] = {}
    for spec in fields(node):
        value = getattr(node, spec.name)
        if isinstance(value, pl.LazyFrame):
            eager = next(collected).lazy()
            edge_name = sealed_edge_of(value)
            changes[spec.name] = eager if edge_name is None else brand(eager, edge_name)
        elif is_dataclass(value) and not isinstance(value, type):
            changes[spec.name] = _with_eager_leaves(value, collected)
    return replace(node, **changes)


def _spill_requested(config: CalculationConfig, cap: _EdgeCapture | None) -> bool:
    """True when the run asked for spill-to-parquet edges.

    ``collect_engine="streaming"`` is the deprecated spelling — accepted with
    a once-per-run warning for one release; use ``spill_edges=True``.
    """
    if getattr(config, "spill_edges", False):
        return True
    if config.collect_engine == "streaming":
        if cap is None or not cap.deprecation_warned:
            logger.warning(
                "config.collect_engine='streaming' is deprecated; "
                "use spill_edges=True (same semantics: spill-to-parquet edges)"
            )
            if cap is not None:
                cap.deprecation_warned = True
        return True
    return False


def _sink_to_parquet(
    lf: pl.LazyFrame,
    config: CalculationConfig,
    label: str,
    cap: _EdgeCapture | None,
) -> Path:
    """Sink a LazyFrame to a temp parquet file; raise ``SpillError`` on failure."""
    spill_dir = config.spill_dir if config.spill_dir is not None else None
    safe_label = label.replace("/", "_").replace(" ", "_")

    fd, tmp_path_str = tempfile.mkstemp(
        suffix=".parquet",
        prefix=f"rwa_{safe_label}_",
        dir=spill_dir,
    )
    os.close(fd)
    tmp_path = Path(tmp_path_str)
    if cap is not None:
        cap.spill_paths.append(tmp_path)

    try:
        lf.sink_parquet(tmp_path)
    except Exception as exc:
        raise SpillError(
            f"spill-to-parquet failed for edge '{label}' at {tmp_path}: {exc}. "
            "Spill mode exists to cap memory, so an in-memory fallback is "
            "never substituted — fix the sink failure or disable spill_edges."
        ) from exc
    logger.debug("spilled edge %s to %s", label, tmp_path)
    return tmp_path
