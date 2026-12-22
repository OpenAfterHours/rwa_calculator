# Stage-Edge Materialisation

## Current State

The pipeline runs on **eager stage edges** (migration Phase 1 —
[Target Architecture & Migration](../plans/target-architecture-migration.md)): every stage's
output plan is collected exactly once at its exit via
`materialise_edge(lf, config, label)` in `src/rwa_calc/engine/materialise.py`, and stages
exchange materialised frames. Laziness is strictly **intra-stage**. Bundle fields remain
`pl.LazyFrame`-typed (a cheap `.lazy()` wrap over the eager frame) until the Phase 3
producer seal flips them to `DataFrame` — so the edge discipline landed with zero bundle or
test churn.

Edge labels (e.g. `crm_exit`) are stable grep anchors; the file references below were
verified against the code as of 2026-06-13 (post the Phase-4 fold: edges fire from the
stage adapter modules under `engine/stages/` or inside producer components — never from
the `engine/pipeline.py` facade) and will drift — prefer the label or function name when
locating a site.

---

## What a Stage Edge Is

A stage edge is the single sanctioned materialisation point at a stage's exit:

```python
exposures = materialise_edge(new_exposures, config, "hierarchy_exit")
```

`materialise_edge` (`engine/materialise.py:203`):

1. collects the incoming plan — in-memory by default (`lf.collect()` then a cheap
   `.lazy()` wrap), or sunk to parquet and scanned back when spill mode is on;
2. records an `EdgeEvent` (`engine/materialise.py:81`) into the run-scoped capture:
   `label`, `rows`, `columns`, `estimated_bytes`, `wall_ms`, `spilled`, and optionally
   `plan_nodes`;
3. returns a lazy handle backed by in-memory data (or a parquet scan in spill mode), so
   the next stage starts from a flat plan.

The calculator branch fork uses the sibling `materialise_branches(branches, config,
labels)` (`engine/materialise.py`), which replaces raw `pl.collect_all()` and records
one `EdgeEvent` per branch; the calc stage invokes it through the sealing wrapper
`materialise_sealed_branches` (`engine/stages/calc.py`).

**Rules** (enforced by `scripts/arch_check.py`):

- Never call `.collect().lazy()` directly (arch_check check 3). Inside the pipeline
  that is `materialise_edge`'s job. **Above** the engine — a caller with no
  `CalculationConfig` and no stage edge, such as the reporting generators reading a
  finished results parquet — the sanctioned form is `materialise_frame`
  (`engine/materialise.py:167`): the in-memory half only, no spill decision and no
  `EdgeEvent`. The same form serves **inside** the engine for a frame that many
  consumers in one stage read: the small collateral frames in the CRM stage, and the
  frames listed under [Shared sub-plans run once](#shared-sub-plans-run-once). Both functions
  live in `materialise.py`, which is the check's sole allowlist entry; neither the
  pattern nor a new allowlist entry belongs anywhere else.
  `materialise_frame` is **not** a free win and is not the default: it materialises the
  whole frame, so it defeats projection pushdown and pays only where MANY consumers read
  it. The reporting split is the worked example — applied to the current results frame
  (~30 template populations), deliberately not to the prior-period frame (2 consumers),
  where a plain lazy handle measured 3–5× faster. Peak RSS was not measurably affected at
  373,928 rows (+115 MB, inside noise); budget from a measurement, not from a per-byte
  multiplier. Numbers and their caveats live in
  `reporting/kernel/columns.py::materialise_results`.
- Never call `pl.collect_all()` for pipeline branches — use `materialise_branches`.
- Never pass `engine=` to any collect call — execution mode is config-driven
  (arch_check check 4), and the engine itself is one process-wide choice (see
  [Execution Engine](#execution-engine)).
- Raw eager collects in `engine/**` outside `materialise.py` are a ratcheted census
  (`engine_eager_collect_sites`, arch_check check 11) — the small-lookup allowlist may
  not grow.

---

## Why Eager Edges (Verified Mechanism, Not Folklore)

The constraint that killed the lazy-first design is recursive plan-tree **depth**, not
executor capacity. On very deep plans Polars hard-crashes (SIGSEGV) during plan
construction, the optimizer pass inside `collect()`, or Rust `Drop` teardown of the nested
plan nodes — all **before any executor runs**, so the streaming engine does not avoid it.
Measured on Polars 1.37: the crash threshold is ≈25,000 plan nodes for trivial
`with_columns` chains, and far lower for heavy `when/then` + join expressions.
Re-measured 2026-12-03 for the Polars 2 upgrade: 1.42.1 still collects a 25,001-node
trivial chain and dies with SIGSEGV at 30,001; 2.2.0 collects 60,001 trivial nodes and a
65,001-node `when/then` + join chain, and past that its first failure is a
`PanicException: Formatting argument out of range` raised by the plan renderer
(`explain`, at 80,001 trivial / 78,001 heavy nodes) — no SIGSEGV was observed on 2.2.
The headroom is larger; the argument for eager edges is unchanged, because it rests on
construction time as much as on the crash. Unbounded
depth also bounds plan-construction **time**: without materialisation, plan construction
and optimizer passes re-walk the full upstream per consumer (~100x slowdown measured on a
150-row fixture, where execution cost is trivial). `.cache()` dedups execution but does
not reduce plan depth — measured as a ~100x construction slowdown, so it is not a
substitute.

Materialising at every stage exit makes the *inter-stage* failure class unrepresentable:
no stage can hand a deep plan across its boundary. The residual *intra-stage* depth is
bounded by the per-edge plan-node ceiling tests (see below). The node threshold is a
property of the installed Polars version and must be re-measured on every Polars upgrade.
Full investigation: [Single-Lazy-Plan Refactor](../plans/single-lazy-plan-refactor.md)
(superseded by this design; its empirical findings remain binding).

The accepted tradeoff: eager edges forfeit cross-stage predicate/projection pushdown —
which the previous architecture never actually achieved (it segfaulted) — and pin one
frame per edge in memory. A measured-memory gate at 10M rows decides eager vs
parquet-handle edge defaults as a dated recorded decision (migration plan, Phase 1).

---

## Execution Engine

Every `collect()` in the process runs on Polars' **in-memory engine**. Polars 2.0 made
the streaming engine the default for `collect()`; importing `rwa_calc` puts the default
back (`rwa_calc/__init__.py::_select_polars_engine`). It sets
`POLARS_ENGINE_AFFINITY=in-memory` and, where Polars is already imported, calls
`pl.Config.set_engine_affinity("in-memory")` as well — Polars reads the variable once, at
its own import, so setting it afterwards changes nothing by itself.
`tests/contracts/test_polars_engine.py` pins both import orders in fresh interpreters,
and pins that the suite itself runs on the in-memory engine.

The choice is measured. A run is about ninety small and medium collects over eager
stage edges (the per-run budget in `tests/contracts/test_pipeline_collect_budget.py`),
not one scan-to-sink query, and the streaming engine's set-up cost is paid on every one
of them (4 cores, minimum of 3 runs after a warm-up, `scan_parquet` inputs, seconds):

| Portfolio | Run | 1.42.1 | 2.2.0, in-memory (pinned) | 2.2.0, streaming |
|---|---|---:|---:|---:|
| 10k benchmark | CRR SA | 6.83 | 3.86 | 8.87 |
| 10k benchmark | CRR IRB | 6.45 | 3.45 | 8.14 |
| 10k benchmark | Basel 3.1 SA | 8.29 | 4.69 | 8.72 |
| 10k benchmark | Basel 3.1 IRB | 8.78 | 5.02 | 8.17 |
| 100k benchmark | CRR SA | 39.25 | 20.75 | 29.66 |
| 100k benchmark | CRR IRB | 38.59 | 21.55 | |
| 100k benchmark | Basel 3.1 SA | 45.70 | 27.02 | |
| 100k benchmark | Basel 3.1 IRB | 44.20 | 23.92 | |

The 1.42.1 column is the commit before the upgrade; both 2.2.0 columns are this code,
which reads its input tables once ([Raw Inputs](#raw-inputs)). The code before the
upgrade, run unchanged on 2.2.0, took 21.0 s for the 10k CRR SA run on the streaming
default and did not finish on the in-memory engine. On the 10k stress portfolio, whose
inputs are built in memory, the four runs went from 1.56 / 1.48 / 2.96 / 2.95 s to
1.22 / 1.35 / 1.80 / 2.14 s. The 100k streaming figure is the minimum of 2 runs.

Absolute times move with the machine and the day; the ratio is what carries. Measured
again on the finished change, both versions back to back in one sitting, the eight
benchmark runs took 4.73 / 4.94 / 6.55 / 6.71 s and 29.4 / 28.5 / 36.4 / 35.0 s on 1.42.1
against 2.91 / 2.75 / 4.06 / 4.13 s and 17.7 / 18.1 / 20.6 / 19.4 s on 2.2.0: 0.55–0.63
of the 1.42.1 time, where the rows of the table are 0.53–0.59. The four stress runs took
0.93 / 1.13 / 1.96 / 2.19 s against 0.80 / 0.99 / 1.53 / 1.74 s.

- **An explicit choice wins.** If `POLARS_ENGINE_AFFINITY` is already set when `rwa_calc`
  is imported — in the environment, or by an earlier `pl.Config.set_engine_affinity` —
  it is left alone. That is how the streaming column above was measured, and how to
  re-measure it after a Polars upgrade.
- **The engine is not a per-call decision.** No collect passes `engine=` (arch_check
  check 4); a stage that needs different execution asks for it through the config
  (`spill_edges`), not at the call site.
- **Spill mode still streams where it must.** Polars 2 runs a `sink_parquet` on the
  streaming engine whatever the affinity; the affinity decides only what a plain
  `collect()` does.
- **Worker processes inherit it.** A spawned worker imports `rwa_calc.worker_bootstrap`,
  which imports `rwa_calc` before Polars, so the variable is in place when Polars reads
  it.

---

## Raw Inputs

The input tables are collected **once, before the first stage**, by
`materialise_raw_inputs(bundle)` (`engine/materialise.py`): one `pl.collect_all` over
every `LazyFrame` in the `RawDataBundle` — the nested CCR, SFT and securitisation
bundles included — after which each table travels as an eager-backed lazy handle that
still carries its loader seal. It is called from two places:

- **the file loaders** (`engine/loader.py::_build_bundle`), before validation. A table
  that passed its schema probe but cannot be read in full raises `DataLoadError` there,
  and not as a raw Polars error from whichever stage first touched it;
- **`PipelineOrchestrator.run_with_data`**, first thing, because a caller may hand over a
  bundle of `scan_parquet` frames it built itself. On a bundle that is already
  eager-backed the call is one `collect_all` over in-memory frames.

It records no `EdgeEvent` — the materialisation map is the stage edges — and it shows in
the per-run collect budget as one `collect_all`.

**Why.** A scan handle is not data: every plan that references it reads the file again,
and every reference is its own scan leaf. On the 10k benchmark the hierarchy-exit plan
reaches the input files through 1,299 scan leaves and the referential-integrity
validation through 1,048. Two things follow, both measured:

- **On Polars 2 the run does not finish.** The in-memory engine prints
  `POLARS_MAX_BLOCKING_THREAD_COUNT reached (512), this may indicate a deadlock` and the
  collect never returns. It reproduces without this codebase — a frame read with
  `scan_parquet`, then eleven levels that each use the level below twice (2,048 scan
  leaves):

    ```python
    lf = pl.scan_parquet(path)  # columns k, v
    for level in range(11):
        left = lf.with_columns((pl.col("v") + level).alias("v"))
        right = lf.group_by("k").agg(pl.col("v").max().alias("m"))
        lf = left.join(right, on="k", how="left").select("k", (pl.col("v") + pl.col("m")).alias("v"))
    lf.collect(engine="in-memory")
    ```

    Polars 1.42.1 collects that in 0.7 s. Polars 2.2.0 does not return within 60 s; with
    ten levels (1,024 leaves) it returns in 0.6 s after the same warning, and with
    `.collect().lazy()` on the first line it collects thirteen levels (8,192 leaves) in
    2.2 s. The streaming engine does finish such a plan, slowly — see the table above.
- **On Polars 1.x the run finished and paid for it.** On 1.42.1 the four 10k benchmark
  runs took 6.5–8.8 s from scans and 4.6–7.4 s with the same tables collected first. With
  `spill_edges=True` the CRR SA run took 178 s from scans and 88 s from memory, because
  each spilled edge was a streaming sink planned over those scans; on 2.2.0 with the
  inputs collected it takes 5.3 s.

**What it costs.** The raw tables are held in memory for the whole run instead of being
re-read on demand. On the 100k benchmark (CRR SA) that raised peak resident memory on
1.42.1 from 5.47 GiB to 5.63 GiB. The upgraded run peaks at 6.04 GiB, so about 0.4 GiB
of the rise is Polars 2 and not this change (one run of each; peak memory varies a
little between runs). A process that runs all twelve benchmark and stress cases one after
another peaks lower on the upgrade: 6.36 GiB against 7.58 GiB on 1.42.1.

---

## Edge Inventory

In registry order (`engine/registry.py`). Every edge fires from a stage adapter module
under `engine/stages/` or from a producer component — the `engine/pipeline.py` facade
fires none itself.

| Label | Location | When it fires | What it bounds |
|---|---|---|---|
| `hierarchy_exit` | `engine/stages/hierarchy.py` (`run`, via `materialise_sealed_edge`) | Every run, after the securitisation lookup is attached | The hierarchy enrichment plan (38 nodes; 1,573 before the unified exposures were [collected once](#shared-sub-plans-run-once)) crossing to the CCR stage / Classifier |
| `ccr_exit` | `engine/stages/ccr.py` (`run`) | Only when `data.ccr` is present (the stage fn no-ops otherwise) | The `diagonal_relaxed` concat of synthetic SA-CCR exposure rows onto the hierarchy output |
| `classifier_exit` | `engine/classify/classifier.py` (producer-side, in `classify`) | Every run | The classification flag/subtype/approach chain; the diagnostic emits below it read in-memory data, and CRM receives an eager-backed frame |
| `crm_post_ead` | `engine/crm/processor.py` (`_run_ead_pipeline`) | Every run | **First sanctioned intra-stage checkpoint** — the provisions → CCF → init-EAD chain; the collateral step builds several small lookups from this frame, and without the checkpoint each lookup collect re-executes that chain (A/B-measured 35–52% full-pipeline cost; see next section) |
| `crm_pre_guarantee_unified` | `engine/crm/processor.py` (`get_crm_unified_bundle`) | Only when valid guarantee inputs **and** a counterparty lookup are present | **Second sanctioned intra-stage checkpoint** — the collateral plan, before the guarantee module's 3-path concat (see next section) |
| `crm_exit` | `engine/crm/processor.py` (producer-side) | Every run | The full CRM plan (guarantees + `_finalize_ead` + audit columns); the collateral-allocation / CRM-audit projections below it read in-memory data instead of re-executing the guarantee plan |
| `re_split_exit` | `engine/stages/re_split.py` (`run`) | Every run (the splitter itself is a no-op when no rows carry `re_split_mode`) | The RE loan-splitter output before the calculators fork the plan three ways — this edge replaces the old `pipeline_pre_branch` barrier one stage later |
| `calc_unified_sa` | `engine/stages/calc.py` (`run`) | Output-floor runs using in-memory CPU execution | The shared SA-equivalent calculation on all approaches, before the three branches inspect its schema |
| `sa_branch` / `irb_branch` / `slotting_branch` | `engine/stages/calc.py` via `materialise_sealed_branches` | Every run | The three per-approach calculator chains; cpu mode collects all three in one `pl.collect_all` (CSE computes the shared upstream once), spill mode sinks each branch sequentially |

**Removed at Phase 1:** the `classifier_output`, `crm_post_ead_fanout`,
`crm_no_guarantee`, and `pipeline_pre_branch` barriers. Their plan-flattening work is now
done by the formal stage edges above (a stage input is always eager-backed, so an extra
intra-stage barrier at the same point was redundant). `crm_post_ead` was also removed in
the first Phase 1 landing and then **restored** as a sanctioned checkpoint after a
controlled A/B showed its removal costs 35–52% on every full-pipeline benchmark
(decision log, migration plan §6).

**Removed at Phase 2:** the `crm_post_audit_fanout` edge, deleted together with the
legacy split path `get_crm_adjusted_bundle`/`apply_crm` it served.
`get_crm_unified_bundle` is the CRM stage's only entry point.

---

## Intra-Stage Checkpoints

The CRM processor has two checkpoints and the calculator has one. The plan-node
ceiling tests cover all three. Recheck their performance on each Polars upgrade.

- **`crm_post_ead`** (`_run_ead_pipeline`): the collateral step that follows builds
  several small lookup frames from the post-EAD frame; without the checkpoint each
  lookup collect re-executes the provisions → CCF → init-EAD chain. Controlled
  single-variable A/B (2026-06-11, quiet machine): removing it costs **35–52%** on the
  full-pipeline benchmarks at 10k and 100k rows (e.g. crr_100k 7.2s → 15.2s).
- **`crm_pre_guarantee_unified`** (`get_crm_unified_bundle`): the guarantee module's
  3-path concat (no-guarantee / single-guarantor / multi-guarantor split) re-evaluates
  the full collateral plan per branch without it (~4x slowdown at 100K scale), and
  removing it **alone** reproduces the deep-plan SIGSEGV — the single-lazy-plan
  investigation's hardest finding. It only fires when guarantee inputs are present and
  valid; on guarantee-free runs the CRM stage runs as one unbroken lazy plan from
  `crm_post_ead` to `crm_exit`.
- **`calc_unified_sa`** (calculator stage): the SA, IRB and slotting branches each
  inspect their input schema before the shared branch collect. The optimizer can
  share execution during that collect but cannot remove the earlier schema walks.
  In-memory CPU runs with the output floor enabled evaluate the SA-equivalent
  plan once before filtering by approach. Full and incremental pricing use the
  same checkpoint, including IRB and slotting rows in the floor inputs. Spill
  and legacy streaming runs retain the sequential branch sinks to avoid another
  full-width parquet file.

  In a local paired comparison on Polars 2.2.0 with two threads, this change
  alone reduced median pricing time from 2.567 s to 2.035 s on 100,000
  synthetic F-IRB loans and from 4.607 s to 4.167 s on 30,001 loans with 20,000
  facilities. The ledger, output floor and expected loss matched exactly.
  The extra in-memory frame can affect peak usage on wider books.

---

## Shared Sub-Plans Run Once

A stage edge stops a plan crossing a stage boundary. Inside a stage, a frame that
several expressions read is still copied into each reader's plan. Polars removes some
of those copies (`comm_subplan_elim`) and gives up on others without saying so, and
`.cache()` keeps the copies in the plan. Four places therefore collect such a frame
once. They record no `EdgeEvent`, and they stay in memory in spill mode.

| Frame | Where | Why |
|---|---|---|
| The unified exposures | `engine/hierarchy/unify.py::unify_exposures`, at its return | The enrichment that follows reads them many times. On the book below the hierarchy-exit plan held 3,402 joins and scanned `facility_mappings` 480 times |
| The numbered exposures | `engine/classify/permissions.py::resolve_model_permissions` | The match against `model_permissions` gives each row one copy per permission of its model. It now runs on the key columns alone, and only the verdict is joined back |
| The numbered guarantee legs | `engine/crm/guarantor_eligibility.py::_resolve_guarantor_model_rows` | The row number is a join key, so both sides must see one numbering |
| The colliding references, the facility-mapping edges, the undrawn rows and the resolved pointers | `contracts/validation.py::_collected_once` (`contracts` may not import `engine`) | The referential gate's plan held 1,028 joins over the same few input tables |

**A row number is a key only if it is assigned once.** `with_row_index` followed by a
join back on that number reads the upstream plan twice. If the plan runs twice, and any
join in it promises no row order, the two numberings can differ, and one row's verdict
lands on another with every row count intact. While this change was being made, 84 of
39,953 rows changed RWA that way. Collect the numbered frame before both reads.
`tests/unit/test_row_number_joins.py` holds both resolvers to that.

Two other places number rows and join back on the number without collecting first:
`engine/crm/simple_method.py` (`_fcsm_row`) and `engine/sa/re_obligor_rw.py`. Neither has
been seen to go wrong.

Measured 2026-12-22 on Polars 2.2.0 (4 cores, 16 GB, a synthetic book of 100,000
counterparties and about 420,000 result rows, input and output included). Every column of
the results is identical before and after, in all four runs.

| Run | Before | After | Peak memory before | After |
|---|---:|---:|---:|---:|
| Basel 3.1 IRB | 38.7 s | 21.1 s | 6.7 GB | 4.7 GB |
| CRR IRB | 33.6 s | 17.8 s | 6.5 GB | 4.6 GB |
| Basel 3.1 SA | 35.7 s | 20.4 s | 3.5 GB | 3.5 GB |
| CRR SA | 32.1 s | 16.0 s | 4.1 GB | 4.1 GB |

The first row is the mean of two runs before and three after; the others are one run each.

What keeps the copies from growing back: the `hierarchy_exit` plan-node ceiling
([below](#plan-node-ceilings-and-recalibration)) and the join ceiling on the referential
gate (`tests/contracts/test_referential_plan_size.py`).

---

## Spill Mode

One execution semantics, two storage strategies:

| Mode | `materialise_edge` | `materialise_branches` |
|---|---|---|
| In-memory (default) | `.collect()` + cheap `.lazy()` wrap | One `pl.collect_all()` with CSE |
| Spill (`spill_edges=True`) | `sink_parquet` → `scan_parquet` (disk spill) | Sink each branch sequentially → `read_parquet` (peak memory = one branch) |

- **Opt-in:** `spill_edges: bool = False` on `CalculationConfig`
  (`contracts/config.py:983`), for out-of-core processing of datasets larger than RAM.
  Spill caps peak memory at roughly one column batch per edge.
- **`spill_dir: Path | None`** (`contracts/config.py:984`) — directory for temp parquet
  files; `None` uses the system temp directory.
- **No silent fallback:** a sink failure raises `SpillError`
  (`engine/materialise.py:71`). The only reason to enable spill mode is a memory
  ceiling, so silently substituting an in-memory collect would convert an explicit
  operator choice into an OOM at the worst moment. Fix the sink failure or disable
  `spill_edges`. (The previous architecture's silent in-memory fallback is gone.)
- **Deprecated alias:** `collect_engine="streaming"` is the legacy spelling of
  `spill_edges=True` — accepted with a once-per-run `WARNING` for one release
  (`_spill_requested`, `engine/materialise.py:357`; `contracts/config.py:974-979`).
  New code must use `spill_edges`.
- **Cleanup:** spill files are registered in the run-scoped capture and deleted by
  `end_edge_capture` in the `finally` block of the facade's `run_with_data`
  (`engine/pipeline.py`). The old module-global spill registry and `atexit` hook were
  removed — spill-file lifetime is now exactly the run's lifetime.
- **Artifact lifetimes.** The production fold drops its references to intermediate
  bundles after their final readers in the registry. Caller-owned data, error
  channels, the result and any buffers still referenced by lazy plans survive.
  A standalone `run_stages` retains the full context for inspection by default.
- **Reporting memory.** `spill_edges` applies inside the pipeline. The final
  ledger still lands in memory. For a persisted, immutable Parquet ledger, call
  `COREPGenerator().generate(response, low_memory=True)` or the equivalent on
  `Pillar3Generator`. Both `generate_from_lazyframe` methods accept the same
  keyword. This skips the up-front full-frame collect and lets templates scan
  independently. Some templates still read every row. Expect more I/O and
  measure peak process memory before sizing a worker. Keep the default for
  speed and for sources that could change between reads.

---

## The Materialisation Map

Every run captures its edge events through a run-scoped lifecycle in
`engine/materialise.py`:

- `begin_edge_capture()` — called at run start (`run_with_data`, `engine/pipeline.py`);
  returns a context-var token. `count_plan_nodes=True` additionally records the
  unoptimised plan-node count of every incoming edge plan (test-only; off by default
  because rendering the plan costs a full plan walk).
- `current_edge_events()` — snapshot hook used by the manifest writer.
- `end_edge_capture(token)` — in the run's `finally` (`run_with_data`): deletes spill
  files and returns the event list.

Two consumers:

1. **INFO log, every run** — the facade logs one summary line on run completion
   (`run_with_data`, `engine/pipeline.py`):

    ```text
    materialisation map: hierarchy_exit=10000r/18MiB/142.7ms; classifier_exit=10000r/24MiB/96.1ms; …
    ```

2. **Run manifest, when the audit cache is enabled** — `manifest.json` carries a
   `materialisation_map` array (`_persist_audit_artifacts`, `engine/pipeline.py`), one
   object per edge event with
   `label` / `rows` / `columns` / `estimated_bytes` / `wall_ms` / `spilled` (and
   `plan_nodes` when captured). Schema and example:
   [Audit cache — `materialisation_map`](../specifications/audit-cache.md#materialisation_map).

---

## Plan-Node Ceilings and Recalibration

`tests/integration/test_stage_edges.py` pins two invariants over the orchestrated
pipeline:

1. **Edge inventory** — a plain run emits exactly the documented edge sequence, in
   pipeline order; a guaranteed run adds `crm_pre_guarantee_unified` between
   `crm_post_ead` and `crm_exit` and nothing else. A missing edge means a stage
   started exchanging lazy plans across its boundary again; an unexpected edge means a
   new materialisation was added without updating this page.
2. **Plan-node ceilings** — the unoptimised plan arriving at each edge stays under a
   pinned per-edge ceiling (`_EDGE_NODE_CEILINGS`), so residual intra-stage depth growth
   is a failing test instead of a Polars SIGSEGV.

The metric is `plan_node_count()` (`engine/materialise.py:154`): non-blank lines of
`lf.explain(optimized=False)` — a *consistent proxy* for native plan-tree size, not an
exact node census.

Measured 2026-06-11 on Polars 1.37 (10k-row fixture, both CRM checkpoints in place):
`hierarchy_exit` 1,586, `classifier_exit` 88, `crm_post_ead` 22,
`crm_pre_guarantee_unified` 1,021, `crm_exit` 1,025 (1,225 with guarantees),
`re_split_exit` 100, branches 28–85. Ceilings are pinned at roughly 2–4x measured; the
SIGSEGV threshold is ≈25,000.

Re-measured 2026-12-03 on Polars 2.2.0, with 1.42.1 alongside on the same commit:
`hierarchy_exit` 1,573 (1,819 on 1.42.1), `classifier_exit` 134 (152), and — identical
on both versions — `crm_post_ead` 26, `crm_pre_guarantee_unified` 583, `crm_exit` 587
(820 with guarantees), `re_split_exit` 131, `sa_branch` 55 (113 guaranteed),
`irb_branch` 51 (100), `slotting_branch` 35 (59). Ceilings re-pinned at roughly 2x; the
crash threshold on 2.2.0 is above 60,000 nodes (see
[Why Eager Edges](#why-eager-edges-verified-mechanism-not-folklore)).

Re-measured 2026-12-22, after the unified exposures were collected once: `hierarchy_exit`
38, ceiling 80. The other edges did not move.

**Recalibration procedure (required on every Polars upgrade):**

1. The version-pin test (`test_pipeline_polars_version_pin_reminder`) fails on a Polars
   minor-version bump — that is the trigger.
2. Run the stage-edge tests with `RWA_PRINT_EDGE_NODES=1` to print the measured per-edge
   node counts.
3. Re-pin `_EDGE_NODE_CEILINGS` at roughly 2x the measured values and update the version
   string in the pin test.
4. Never trust a stale ceiling: the standing warning is the ">500 nodes" comment that
   survived in `materialise.py` for months while the measured threshold was ≈25,000.

---

## Polars Upgrades

`rwa-calc` declares **one Polars major** (`polars>=2.2.0,<3`), and
`tests/contracts/test_polars_requirement.py` fails if the range admits a major the suite
is not running on. The bound exists because of what happened without it: `polars>=1.0.0`
was the declared range on the day Polars 2.0 was released, so every fresh install from
then on ran this code on an engine no gate here had executed (escape log, 2026-12-03).
A new major is adopted on purpose:

1. Move the lock (`uv lock --upgrade-package polars`) and widen the range in
   `pyproject.toml` in the same change.
2. Run the suite. The version-pin test fails by design; follow the recalibration
   procedure above.
3. Run the benchmarks on both versions from the same commit and compare **every output
   frame bit for bit, row order included**, before comparing timings. A faster run that
   moved a number is not an upgrade.
4. Re-measure the engine choice ([Execution Engine](#execution-engine)) by running with
   `POLARS_ENGINE_AFFINITY=streaming`. The in-memory engine is pinned because it
   measured faster here, not on principle; when that stops being true, change the pin.
5. Re-run the scan-leaf snippet under [Raw Inputs](#raw-inputs).

### Polars 2 (1.42.1 → 2.2.0, 2026-12-03)

What changed underneath the pipeline, and what was done about each:

| Polars 2 change | Effect here | Resolution |
|---|---|---|
| `collect()` defaults to the streaming engine | 10k benchmark 6.8 s → 21.0 s on `scan_parquet` inputs | In-memory engine pinned at import ([Execution Engine](#execution-engine)) |
| The in-memory engine does not finish a plan that reaches a file scan through about a thousand leaves | A file-fed run hangs in the loader's validation or at `hierarchy_exit` | Raw inputs collected once at the entry ([Raw Inputs](#raw-inputs)) |
| `String → Date` casts removed (`InvalidOperationError: casting from string to date is not supported`, raised at collect) | A date column supplied as text — a parquet feed written with its dates as strings, a hand-built frame, a reporting evidence file — stopped the load | `data/column_spec.py::cast_to_declared` parses with `str.to_date("%Y -%m -%d ")`, the format that reproduces the removed cast on all 64 strings of `tests/unit/test_cast_to_declared.py`, leading and trailing whitespace included |
| Eager `DataFrame` operations collect through the private `LazyFrame._collect_eager`, not `LazyFrame.collect` | The collect-budget recorder saw 40 collects where 83 happen | The recorder counts both paths (`tests/contracts/test_pipeline_collect_budget.py`) |
| `explode` drops a row whose list is empty, where 1.x emitted a null row; a lazy horizontal concat requires equal heights | None: every `explode` left on the default either filters the null rows afterwards or never sees an empty list, and the one horizontal concat joins two one-row aggregates | Sites reviewed, none changed |
| A `when/then/otherwise` returns a compact column (one value and a length) when its inputs are compact, or when its branches are literals and every row takes the same branch; 1.x returned a full column | A full column divided by a compact one is computed as `x * (1 / value)`, one ulp from the quotient for some pairs. Three ratios therefore moved by one ulp in small or uniform books: the Art. 235 covered share of the only guaranteed exposure, the Art. 153 maturity adjustment of a one-obligor book, the Art. 230 secured amount of an all-property book | `engine/utils.py::ieee_quotient` at those divisions ([Division and compact columns](#division-and-compact-columns)) |
| `with_columns` on a frame that has no columns returns no rows, where 1.x returned one row of the added values | An absent table handed in as `pl.LazyFrame()` used to reach validation as one all-null row and be reported as `DQ001 ... is null`. That finding no longer appears | None needed: the 1.x row was the defect. Pinned by `tests/unit/test_column_spec.py::TestEnsureColumns::test_a_table_with_no_columns_gains_columns_and_no_row` |
| Building a `List` column from a Python list of lists constructs one Series per row in Python, and that path is dearer than in 1.x | `engine/hierarchy/graph.py::_resolve_graph_eager` spent about 150 ms of a 250 ms walk at 60,000 entities on the ancestor lists, and the counterparty lookup was the one benchmark case slower on 2.2.0: 268 ms against 250 ms | The lists are folded from a flat column by a `group_by(..., maintain_order=True)`: 104 ms. `tests/unit/test_hierarchy_graph_walk.py` pins the rows, and that the number of Python calls into Polars does not grow with the number of entities |

**Benchmark suite.** `tests/benchmarks` (`-m "benchmark and not slow"`, 4 cores, best round)
on both versions, end-to-end figures aside ([Execution Engine](#execution-engine)): the ten
pipeline and approach cases take 0.52–0.73 of their 1.42.1 time, the classifier and the SA
calculator at 100k 0.43, and the seven hierarchy cases 0.37–0.90. The 10k full resolve is
level: 351–406 ms against 391–399 ms over three runs each. The two data-generation cases
build test inputs and run no engine code; they are 3–6% slower.

**Outputs.** Compared between 1.42.1 and 2.2.0 on two sets of runs.

- *The 10k and 100k benchmark portfolios and the 10k stress portfolio, CRR and Basel 3.1,
  SA and IRB (12 runs).* Every row-level frame is bit-identical, row order included:
  `results`, the per-approach results, `floor_impact`, `supporting_factor_impact`. The
  three summary frames agree to 8.3e-15 relative, and with them the output-floor totals
  of the Basel 3.1 runs and the totals quoted in a `DQ020` message
  (13,556,128,634,507.72 against …507.73).
- *Every pipeline run of the acceptance, conformance, oracle and integration suites
  (2,394 runs, about 21,500 frames).* After the fixes in the table above, no figure
  differs except ones derived from a sum over rows: the summary totals, the output-floor
  totals and the add-on allocated from them (14 runs), one SA-CCR add-on, and, in two
  comparisons of three, the real-estate split legs of one scenario. The largest
  difference seen is 2.75e-15 relative. Output row order differs in about 860 runs, and
  the order of one scenario's securitisation allocation list in one.

None of what still differs is reproducible on 1.42.1 itself. Two runs of the same commit
on 1.42.1 differ in output row order in 865 of 2,396 runs and in the split legs of that
same scenario; the SA-CCR add-on takes the 2.2.0 value on 1.42.1 when Polars is given two
threads; and the summary and floor totals change with the thread count. A float sum
depends on the order and grouping of its terms, and neither version fixes those for a
plain `.sum()` (escape log, 2026-12-02; `engine.utils.order_free_sum` is the remedy
where a total must be reproducible).

One finding no longer appears: the `DQ001` raised for a table handed in with no columns
(last row of the table above).

#### Division and compact columns

Polars holds a column whose rows all carry one value as that value and a length. `a / b`
is a true division, rounded once, except when a full `a` is divided by a compact `b`: the
in-memory engine computes that as `a * (1 / b)`, which rounds twice and is one ulp from
the quotient for some pairs (800,000 / 1,000,000 gives 0.7999999999999999). The mirror
case exists as well: a compact `a` over a literal is divided once, where a full `a` over
the same literal goes through the reciprocal. The streaming engine divides row by row in
every case.

Which form a column has depends on the rest of the book, not on the row:

- a join hands over the columns of a side that has one row in compact form, on both
  Polars versions, and the form survives `collect()`;
- on Polars 2 a `when/then/otherwise` stays compact when its inputs are compact, and
  when its branches are literals and every row takes the same branch. Polars 1.x
  returned a full column.

So a ratio can differ in its last digit between a uniform book and a mixed one, and
between the default run and `spill_edges=True`, whose edges are written by the streaming
engine. `engine/utils.py::ieee_quotient(numerator, denominator)` removes the dependence
at one division by handing Polars a full divisor (`denominator.shift(0)`, free on a
column that is already full). It is applied at the four divisions the scenario suites
showed moving between 1.42.1 and 2.2.0:

| Division | Compact when | Gate |
|---|---|---|
| Art. 235 covered share, `Eg / E` (two divisions in `engine/crm/guarantees.py`) | one exposure in the book is guaranteed | `tests/unit/crm/test_guarantee_split_book_independence.py` |
| Art. 153(1)(iii) maturity adjustment (`engine/irb/formulas.py`) | every exposure has the same obligor | `tests/unit/irb/test_maturity_adjustment_book_independence.py` |
| Art. 230 secured amount, `C / ratio` (`engine/crm/collateral.py`) | every pledge is of one type | `tests/unit/crm/test_overcollateralisation_book_independence.py` |

`tests/unit/engine/test_ieee_quotient.py` pins the helper on both shapes and asserts
that the plain `/` still rounds twice on them, so a Polars release that changes either
fact is reported there.

**Not swept.** About eighty other divisions in `engine/` have a column as their divisor
and still use `/`. None of them moved in the scenario suites, and the effect is bounded
by one ulp of the quotient, but a book that makes one of those divisors uniform will see
the same last-digit dependence. A new ratio whose divisor comes from the other side of
a join, or from a conditional, should use the helper.

---

## Sanctioned Intra-Stage Eager Work

Small eager passes inside stages are allowed where the data is small and the
materialisation is a lookup, not a pipeline plan. They are direct collects (not edges)
and their census is ratcheted by arch_check check 11:

| Location | What | Why |
|---|---|---|
| `engine/hierarchy/graph.py` | Graph-edge collects (ultimate parent; the facility → facility edges, collected ONCE by `collect_facility_edges` and shared by the facility root lookup and ancestor closure) | Iterative graph walk (cycle detection, depth tracking) that Polars expressions can't express; unique org/facility edges, typically <1,000 rows |
| `engine/hierarchy/facility_warnings.py` | The HIE004 / HIE005 / HIE006 facility-undrawn warnings, one small plan collected once | Warning rows (empty on clean input) must become `CalculationError`s in the stage that made the decisions; paid for by the shared facility-edge collect above, so the per-run `collect` count did not rise |
| `engine/hierarchy/ratings.py` | Best internal/external rating lookups (`pl.collect_all`) | Small per-counterparty frames referenced by multiple downstream joins |
| `engine/crm/collateral.py:363` | 3 collateral lookup collects (`pl.collect_all`) | Each lookup feeds multiple downstream joins; without materialisation the `group_by`/`select` re-evaluates at each reference |
| `engine/crm/processor.py:982` | Guarantee + counterparty + rating-inheritance lookups (`pl.collect_all`) | Prevents parquet re-scans; small frames |
| `engine/crm/own_issue.py` (`apply_own_issue_gate`) | The barred (item, beneficiary) pairs, collected once, and the collateral dimension, materialised once after the Art. 207(2) gate (`materialise_frame`, flag included, on every path) | ~10 later consumers — the third-party-deposit split, the link allocator, the type check, the AIRB misdirection finder, the lookup joins, the life-insurance and deposit aggregates — each re-executed the netting concat and the gate's joins for itself; the CRM015 / CRM006 / CRM020 / CRM021 recorders now scan memory |
| `engine/crm/collateral.py` (`apply_collateral`, after `apply_haircuts`) | The post-haircut collateral frame, materialised once (`materialise_frame`) | The CRM018 / CRM019 / CRM002 / CRM014 recorders and the allocation aggregates each re-executed the lookup joins and the haircut chain (~10 ms apiece on a 150-row run) |
| `engine/crm/protection_screen.py` (`screen_unfunded_protection`) | The raw guarantee rows with their eligibility-screen flags, collected once when an error channel is passed | The CRM012 / CRM027 / CRM028 / CRM029 / CRM030 messages name concrete rows; the guarantee plan then continues from the collected frame instead of re-executing the input scan |
| `contracts/validation.py`, `engine/utils.py` (`has_rows`), `sa/calculator.py` (`_collect_entry_warnings`: SA005 + the SA010 census in one aggregate collect), `irb/formulas.py` (scalar wrapper) | Validation / diagnostics / scalar helpers | Off the hot path or `.head(1)`-sized |

The two `materialise_frame` rows are not in check 11's census (the pattern it counts is a
raw `.collect()` / `collect_all(` line); what bounds them is the per-run collect budget in
`tests/contracts/test_pipeline_collect_budget.py`, which counts every materialisation a
one-row run makes on the thread that calls `run_with_data` and ratchets both ways. Calls
from any other thread while the run is counted are tallied apart and must be zero (P5.74).
The remaining data-quality recorders that still
collect for themselves do so over one of these frames or over a stage edge —
`crm_post_ead` for the CRM016 netting audit and the CRM017 deposit gate, `crm_exit` for
CRM013 — never over the un-materialised stage plan.

---

## History — the Superseded Barrier Architecture

Before Phase 1 the pipeline was nominally "LazyFrame-first" with ~6 ad-hoc hot-path
**collect barriers** (`materialise_barrier` / raw `.collect().lazy()`) placed wherever
deep plans had been observed to crash or slow down: `classifier_output`,
`crm_post_ead_unified`/`crm_post_ead_fanout`, `crm_pre_guarantee_unified` /
`crm_no_guarantee`, and `pipeline_pre_branch`, plus a cpu/streaming dual mode whose spill
path silently fell back to in-memory on sink failure and cleaned up via a module-global
registry with an `atexit` hook.

That design's barrier placement encoded nonlocal invariants no gate could check — removing
one specific barrier alone segfaulted, and only a comment knew it. The single-lazy-plan
investigation ([Single-Lazy-Plan Refactor](../plans/single-lazy-plan-refactor.md),
superseded) proved the full-lazy ideal unreachable on Polars 1.37 and identified
`crm_pre_guarantee` as the irreducible checkpoint. Phase 1 of the
[Target Architecture & Migration plan](../plans/target-architecture-migration.md) replaced
the barriers with the formal stage edges on this page: every stage exit materialises, the
inventory is contract-tested, depth is budgeted per edge, spill is explicit and
fail-loud, and every **stage-edge** collect is observable through the materialisation
map. `materialise_frame` sits deliberately outside that map, and the reason is that it
**never reads or writes `_capture`** — not that its callers sit outside a capture scope.
It records nothing even with a capture explicitly open. `_capture` is a `ContextVar`
(`engine/materialise.py:117`), so its scope is **dynamic, not lexical**: anything running
between `begin_edge_capture` and `end_edge_capture` can see it, whoever imports whom.
Check 12's `engine/ → reporting/` ban constrains the static call graph, not the dynamic
one, and does not imply reporting never runs inside a capture. The map covers stage
edges, not every collect in the process — so if a `materialise_frame` call turns out to
sit inside a run, nothing is broken and no capture plumbing should be added to "restore"
observability.
