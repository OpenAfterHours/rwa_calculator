# Interfaces

## Functional Requirements

| ID | Requirement | Priority | Status |
|----|-------------|----------|--------|
| FR-6.1 | Python API: `create_pipeline()` and `CreditRiskCalc` for programmatic access | P0 | Done |
| FR-6.2 | Server-rendered web UI (FastAPI + Jinja) for running calculations, results exploration, and dual-framework comparison | P1 | Done |
| FR-6.3 | CLI entry point (`rwa-calc ui`) for launching the web interface | P2 | Done |
| FR-6.4 | API input validation with clear error messages | P1 | Done |
| FR-6.5 | REST API over `CreditRiskCalc` (calculate / validate / results / comparison / export) | P1 | Done |
| FR-6.6 | UI can write results to a user-chosen local output folder (calc-time + on-demand save), loopback-guarded | P1 | Done |
| FR-6.7 | Reconciliation can reuse a completed calculation instead of re-running the pipeline (UI: fingerprint-verified reuse checkbox; REST: explicit `run_id`) | P1 | Done |

## Python API

- `create_pipeline()` — primary entry point for programmatic RWA calculation
- `CreditRiskCalc` — higher-level service wrapper
- `IncrementalCalculator` — independent loan scenarios over one in-memory baseline

### Incremental loan scenarios

Use `IncrementalCalculator` to price independent proposals against a fixed
`RawDataBundle`. The constructor pins the inputs, prices the full book and builds
the borrower graph and quote indexes. Ordinary pipeline runs skip these indexes.
`graph_seconds` measures graph construction and validation. `index_seconds` includes
that time, quote preparation and reconciliation against the full result.

```python
from datetime import date

from rwa_calc.api import IncrementalCalculator

session = IncrementalCalculator(data, config)
quote = session.quote_loans({"A1-0": 500_000.0})
if not quote.errors:
    print(quote.mode, quote.total_rwa, quote.delta_rwa)

# Optional model inputs. Use borrower IDs for PD and loan IDs for the rest.
model_quote = session.quote_loans(
    {"L1": 300_000.0},
    pds={"A": 0.01},
    lgds={"L1": 0.40},
    maturity_dates={"L1": date(2033, 1, 1)},
)

# Detailed results include the complete reconstructed portfolio.
change = session.reprice_loans({"A1-0": 500_000.0})
print(change.mode, change.reason, change.repriced_loans, change.reused_loans)
portfolio = change.result
proposal = session.recalculate(revised_data, config=config)
```

The examples assume the indicated loans and ratings exist. Amounts are absolute
balances in input currency. All calls start at the original baseline. Unknown or
ambiguous references raise `ValueError`. A PD edit needs one internal rating for
the named borrower. Every proposal is applied as a unit. If one edit is outside
the index, the complete proposal goes through detailed pricing. Always check
`portfolio.errors`. Pricing diagnostics suppress the numeric quote.

| Mode | Work performed |
|---|---|
| `reused` | No effective edits on an eligible book. |
| `indexed` | Summary estimate from `quote_loans`. The session checks baseline agreement for each eligible projection. |
| `incremental` | Replace affected pre-aggregation branches, then recompute global controls and reporting fields over the whole portfolio. |
| `full` | Run the ordinary pipeline with every edit applied. The decision explains why. |

#### Indexed RWA estimates

- **Mixed books.** A connected group is either included in a compatible
  projection or excluded together. An unrelated group can remain eligible.
  Preparation runs in batches per supported profile. A failed reconciliation
  disables the affected profile. Changes that span profiles are combined only
  when their effects are independent or the portfolio controls are rebuilt.
- **Standardised corporate.** Performing, non-SME GB corporate sterling term
  loans can have ordinary committed revolving facilities and multiple eligible
  sterling cash claims. The allocator uses finite demand and supply, unique
  priorities within each pool and pledge caps. Facility utilisation counts each
  loan once. On eligible fully drawn lines the engine's OC conversion factor
  and the same borrower's weight price reopened headroom. Shared obligor
  assignment, nested facilities, non-cash security and guarantees use detailed pricing.
- **Retail.** One unsecured sterling personal loan per GB individual, managed as
  retail, with GBP income and otherwise default settings. Qualification and
  weights are recalculated. When `enforce_retail_granularity` is enabled, the
  shortcut requires an entirely independent personal book and rechecks the
  whole narrow population. Even an unchanged borrower can cross the threshold.
- **Corporate IRB.** Plain performing unsecured GBP term loans with a single
  internal model rating per borrower and no links to other product types can
  use the engine's F-IRB and A-IRB expressions. In a qualifying IRB book,
  `pds` reprices the borrower's loans. `lgds` applies to A-IRB inputs and
  `maturity_dates` changes loan maturity. The session recomputes expected loss,
  capital adjustments and the output floor across a narrow portfolio view,
  including reallocations to unedited exposures. A modelled book with
  ineligible IRB rows or non-unique result sources needs ordinary pricing.
- **Fixed trading positions.** An independent SA loan can be quoted beside
  unchanged CCR or SFT positions. Trading counterparties and connected
  borrowers are excluded. Failed trades, default fund contributions and CVA
  hedges are outside this shortcut. Detailed requests run the complete book.

For an indexed edit, `affected` shows source ID, previous RWA, revised EAD and
revised RWA. Absent headroom may have a zero placeholder. The count
`repriced_loans` covers inputs re-evaluated, including any extra groups needed
for stage consistency. Floor reallocation can change more rows. The total uses
the portfolio floor summary when available, including any amount unallocated to
individual legs. Inspect `output_floor_summary` and `el_summary` when supplied.
An indexed estimate alone is insufficient for filing.

#### Detailed recalculation

`reprice_loans` accepts the same edits. Model input edits request a fresh ledger.
`recalculate` compares a complete proposed snapshot. With unchanged identities
and input order it can reprice balances, interest, loan LTV, facility limits,
collateral market value and property LTV, and guarantee amounts together.
Supply revised LTVs where those were entered explicitly. The engine preserves
supplied values and reports diagnostics when deriving missing ones. Unprotected,
unnetted loan-only books also allow additions and removals for existing customers.

The graph follows lending mappings in both directions, facility trees, contingent
drawings, collateral links, issuers, deposit holders, guarantors and shared
guarantee references. The hierarchy and CRM engines still determine direction,
haircuts, allocation, substitution and splits. Where a partition would omit
an active CRM table, one complete additional group keeps the stage active.
Shared flat limits recreate every competing assignment before aggregation,
including previously exhausted lines. These extra participants can eliminate
reuse. Fixed on-balance-sheet netting is supported for dated single-borrower,
single-currency agreements with zero or absent interest, both drawn loans and
deposits and unchanged roles.

Changes to configurations, topology, other reference data or agreement roles,
unsupported products, ambiguous or cyclic links, tranched guarantees, look-through
elections, scoped reporting entities, audit, spill, streaming and pricing
diagnostics require full processing. Detailed pricing with global granularity
also runs in full. Full processing preserves any engine warnings and unsupported
treatments. It cannot supply a missing regulatory calculation.

#### Changes to PRA001 credit cells

```python
from rwa_calc.api.scenario_reporting import ScenarioReporting

reports = ScenarioReporting(session)
update = reports.update(change)
print(update.mode, update.refreshed, update.diagnostics)
print(update.cells, update.unplaced)
```

Build the reporting baseline once. Supply a detailed result from that session.
For a single-family change, regenerate OF02.00 and the affected credit family,
reusing the other family's sheets. Rebuild both when contributions cross families,
the unchanged family cannot be verified, or pricing ran in full. Map the three
views together to preserve shared coordinates and rounding. The output contains
additions, changes and removals in OF02.00, OF07.00 and OF08.01 only. Examine
unplaced amounts and generator findings. A different session, changed configuration
or pricing diagnostics blocks comparison. For a return, run the normal reporting,
evidence, validation and submission process.

#### Durable baselines

```python
from rwa_calc.api import ScenarioStore

# Provision a persistent random signing key outside the protected database directory.
store = ScenarioStore(db_path, key=signing_key)
version = store.publish("base", data, config)
saved = store.load("base", config, version=version)
next_version = store.promote("base", {"A1-0": 500_000.0}, config, expected_version=version)
```

The optional local SQLite store writes versioned, compressed IPC blocks.
Publishing and promoting price the full book. Promotion accepts the same optional
model inputs and leaves the earlier version intact. Writers use the expected
version and a transaction. A competing update raises `StaleScenarioError`.
Read the intended version before retrying. Loading checks configuration and
engine fingerprints, authenticates the manifest and verifies the block hashes
before decoding. It rebuilds transient indexes without rerunning the pricing pipeline.
Restart workers and publish a new version after engine or configuration changes.

Use a protected local directory and an externally managed secret of at least
32 random bytes. Data is **unencrypted**. File access, backup protection, rollback
detection and version retention are operational responsibilities. Versions
contain full copies and names do not provide tenant isolation. The store
rejects CCR/SFT bundles, audit, streaming, spill and diagnostic-bearing results.
Sessions retain source tables, branch results and indexes in memory.

#### Measuring a quote

Run `uv run python -m scripts.benchmark_linked_repricing --groups 2500 --rounds 5 --quotes 50`
to compare detailed and indexed updates with a fresh run. With £600k of shared
cash, increasing A1 from £300k to £500k leaves it fully covered, increases B1
RWA by £200k and reduces undrawn RWA by £80k. The script checks all detailed
ledger columns, the unrelated control and the £120k net change.

For the mixed benchmark, set `POLARS_MAX_THREADS=2` before launching Python.
Run both commands with the development dependencies installed.

```text
uv run python -m scripts.benchmark_scenario_extensions --groups 2500 --rounds 3 --quotes 50 --workers 2
uv run python -m scripts.benchmark_scenario_extensions --groups 2500 --rounds 3 --quotes 15 --connected
```

The second command adds a common last-priority beneficiary to every corporate
pool. Both runs time graph construction, total indexing and fresh pricing,
rotate edits across groups, check totals and sample process resident memory.
Worker mode keeps independent sessions in the same process. Results exclude
exports and fixture creation. Timings and memory depend on group sizes,
portfolio composition, allocator behaviour and the number of concurrent sessions.

## REST API (`ui/app` + `api/rest.py`)

The `rwa-calc ui` server (`rwa_calc.ui.app.main:main`) is a FastAPI + Jinja app that
serves the read-only surface and mounts the REST API in the same process
(`create_api_app` / `api_router`, also importable standalone):

- `POST /api/calculate` — run a calculation; returns a `run_id` + summary
- `POST /api/validate` — validate a data directory
- `GET /api/results` — page exposure-level results for a run
- `GET /api/results/summary/{class|approach}` — portfolio summaries
- `POST /api/comparison` — dual-framework run with deltas (uses
  `DualFrameworkRunner` + `CapitalImpactAnalyzer`, transformed by
  `ui/views/comparison.py`)
- `POST /api/reconcile` — reconcile against a mapped legacy output; an optional
  `run_id` reuses a registered calculation instead of re-running the pipeline
  (an explicit run_id is an instruction: unknown → 404, mismatched
  framework/date, failed run or vanished results → 422 — never a silent
  recompute)
- `GET /api/export/{parquet|csv|excel|corep}` — download an export
- `GET /api/filing/status?run_id=…&entity_identifier=…` — whether a run can
  be written as its XBRL return (PRA001 for Basel 3.1; `COREP_OF_IND` or
  `COREP_OF_CON` on EBA 3.0 for CRR, chosen by the run's reporting basis or a
  `consolidation_basis` parameter; with neither, a 422), and if not what
  stands in the way (figures the taxonomy has no cell for, structure findings, rule breaks).
  Always a 200 for a run that exists: a return that cannot be filed is data,
  not a fault in the request. Writes nothing that is kept. With
  `allow_incomplete` / `allow_rule_breaks` it reports what would STILL stand in
  the way under those overrides; a return written with one is never reported as
  submittable. `entity_identifier` is the LEI, or the FRN where the firm has
  none, with `entity_scheme=http://www.fca.org.uk/register` (default: the LEI
  scheme). Any scheme but those two is a structure finding — BoE XBRL Filing
  Manual rule 2.8
- `GET /api/filing/package?run_id=…&entity_identifier=…` — download the return
  (the entity named under `entity_scheme`, as for `/filing/status`)
  as a zip of the `.xbrl` instance and its manifest (plus
  `unplaced_figures.csv` when the return is incomplete). `409` with the status
  payload when nothing was written; `allow_incomplete` and `allow_rule_breaks`
  override the first and third blockers, never a structure finding. `422` for
  a CRR run with no consolidation basis, a basis that contradicts the run's, or
  a reference date no packaged taxonomy covers. No EBA rule is run on a CRR
  return, so it is written only with `allow_rule_breaks`

### Calculation reuse for reconciliation (FR-6.7)

A reconciliation embeds a full pipeline run for our side
(`CreditRiskCalc.reconcile`). When the identical calculation has already run,
that run is reused instead:

- `CreditRiskCalc.reconcile(settings, calculation=...)` accepts an
  already-completed `CalculationResponse`; the embedded pipeline run is skipped
  and the supplied response's cached results parquet is reconciled. The caller
  owns freshness verification. The response also carries the our-side run back
  (`ReconciliationResponse.calculation`) so callers can index it.
- `rwa_calc.api.run_index` is that verification: it fingerprints each
  calculation request (parameters **plus** a stat-based `(relpath, size,
  mtime_ns)` signature of every input file the loader would read, captured
  *before* the run) and indexes successful runs. `find_reusable` recomputes the
  signature at lookup time, so any input-file change, addition or removal —
  or a vanished results parquet — misses and forces a recompute.
- **A run made by another version of rwa-calc is not reused.** Each run carries the
  version that calculated it (`CalculationResponse.calculator_version`), because a
  release can change a figure for the same inputs. `find_reusable` misses, the form
  names the version, and `POST /api/reconcile` with that `run_id` is a 422. The run
  stays indexed, so its results page still opens. A run saved before the version was
  recorded counts as another version. Source checkouts are compared by version number
  only: after changing the code, untick the reuse box.
- **Every run seeds the index**: the UI calculator, the UI comparison page
  (both embedded framework runs are formatted and registered; the comparison
  itself still computes from the rich bundle — its capital-impact attribution
  needs floor-impact/pre-factor frames a cached response does not persist), a
  full UI reconciliation's embedded run, `POST /api/calculate` and
  `POST /api/comparison`.
- **Persistence**: the UI app calls `run_index.configure_persistence(state
  home)` at startup — registrations write through to
  `$RWA_STATE_DIR/run_index.json` (default `~/.rwa_calc/`), each UI run's
  parquet cache lives under `<state>/runs/<run_id>/` (`run_cache_dir`), and the
  index (capped at `MAX_INDEXED_RUNS`, oldest evicted) is reloaded at the next
  startup with reloaded runs re-registered so `/results/{run_id}` resolves
  again. Run directories are never deleted mid-session; unreferenced ones are
  swept at the next startup. The standalone REST app stays in-process only.
- The UI reconciliation form offers a pre-ticked reuse checkbox when a fresh
  matching run exists (a passive "input data has changed" note when only the
  data moved), re-verifies at submit time, and degrades silently to a full run
  on any miss; on reuse the stepper ticks every engine stage instantly and
  parks on the reconcile tail. The calculator page shows a non-blocking
  "already ran — view its results" banner on a fresh match.

### UI page routes that write to disk (FR-6.6)

The UI can write a run's results to a folder on the local machine (the server is
the user's own process, so a server-side write is a write to the user's disk):

- `POST /calculate` — accepts an optional `output_folder` + `output_formats`; when
  set, the background worker writes the selected formats *after* the run, into a
  run-stamped `rwa_export_<run_id>` subfolder of the chosen folder.
- `POST /results/{run_id}/save` — re-exports an already-computed run (looked up by
  `run_id`) to a chosen folder without recomputing.

**Security posture (deliberate reversal).** The REST export endpoints keep user
input out of the filesystem path (temp dir + literal filenames). FR-6.6 instead
lets a user-supplied `output_folder` become a real write target — acceptable only
because the app is loopback single-user. It is guarded by
`TrustedHostMiddleware(["localhost", "127.0.0.1"])` (DNS-rebinding) and a
same-origin check (`require_same_origin`) on the write routes; `output_folder` is
validated by `validate_output_path` (absolute, parent exists, no reserved names),
and `run_id` never becomes a path component.

## CLI

- `rwa-calc ui` — launches the server-rendered web UI + REST API. `rwa-ui` is the
  earlier name for the same command and still works.
- `rwa-calc --version` — prints the installed version

The console script has the distribution's own name (`rwa_calc.cli:main`), which is what
lets `uvx rwa-calc ui` run it without `--from`.

## Status
All interface requirements implemented.
