# Interfaces

## Functional Requirements

| ID | Requirement | Priority | Status |
|----|-------------|----------|--------|
| FR-6.1 | Python API: `create_pipeline()` and `CreditRiskCalc` for programmatic access | P0 | Done |
| FR-6.2 | Server-rendered web UI (FastAPI + Jinja) for running calculations, results exploration, and dual-framework comparison | P1 | Done |
| FR-6.3 | CLI entry point (`rwa-ui`) for launching the web interface | P2 | Done |
| FR-6.4 | API input validation with clear error messages | P1 | Done |
| FR-6.5 | REST API over `CreditRiskCalc` (calculate / validate / results / comparison / export) | P1 | Done |
| FR-6.6 | UI can write results to a user-chosen local output folder (calc-time + on-demand save), loopback-guarded | P1 | Done |
| FR-6.7 | Reconciliation can reuse a completed calculation instead of re-running the pipeline (UI: fingerprint-verified reuse checkbox; REST: explicit `run_id`) | P1 | Done |

## Python API

- `create_pipeline()` — primary entry point for programmatic RWA calculation
- `CreditRiskCalc` — higher-level service wrapper
- `IncrementalCalculator` — independent loan scenarios over one in-memory baseline

### Incremental loan scenarios

Use an existing `RawDataBundle` and `CalculationConfig` from the Python pipeline.
Construction materialises the source tables once, prices the full book and
indexes relationships. Only the opt-in session builds these indexes. An
ordinary `PipelineOrchestrator.run_with_data` call does no graph preparation.
Each scenario starts from the original baseline. A balance is an absolute
amount in the loan's input currency.

```python
from rwa_calc.api import IncrementalCalculator

scenarios = IncrementalCalculator(data, config)
original = scenarios.baseline
print(scenarios.graph_seconds, scenarios.index_seconds)
estimate = scenarios.quote_loans({"L1": 700_000.0})
if not estimate.errors:
    print(estimate.mode, estimate.total_rwa, estimate.delta_rwa)

# For the complete ledger and portfolio summaries
quote = scenarios.reprice_loans({"L1": 700_000.0})
decision = (quote.mode, quote.reason, quote.repriced_loans, quote.reused_loans)
portfolio = quote.result  # AggregatedResultBundle, including the usual errors

# Alternatively supply a complete, revised RawDataBundle.
proposal = scenarios.recalculate(revised_data, config=config)
```

Check `result.errors` as for any calculation. An unknown or ambiguous loan ID
in a balance update raises `ValueError`. Create a new calculator to adopt a
revised book as the next baseline. The session retains the original inputs and
branch results in memory. It does not read or update a persistent results cache.

| Mode | Meaning |
|---|---|
| `reused` | The eligible book is unchanged. No pipeline work is needed. |
| `indexed` | Available only via `quote_loans`. Re-evaluate the narrow, reconciled set of inputs for affected loans and facilities and adjust the portfolio total by their RWA changes. |
| `incremental` | Reprice every borrower connected through lending mappings, facility trees, shared cash or a common guarantor. The standard aggregator receives all pre-floor branches and recalculates the portfolio floor, expected loss, summaries and reporting values. |
| `full` | The entire revised book runs through the ordinary pipeline. The reason explains why reuse was unavailable. |

#### Detailed recalculation

The detailed path covers clean, unscoped books with unique IDs, traceable
result legs and unchanged reference data. A revised snapshot can change drawn
amounts and interest. On unprotected loan-only books it can also add loans
to existing customers and remove loans.
Existing loans must retain their other terms and relative input order.
The dependency search follows lending links in both directions, including
through a common parent with no loan. The usual hierarchy stage still
determines which directed groups count for each calculation.

All loan and contingent drawings under affected facilities participate
in the hierarchy calculation. The parent, sub-limits and all participating
borrowers travel together. Standard engine rules regenerate headroom and
its allocation, including rows that appear or disappear. A component-level
checkpoint evaluates the shared SA plan once before the branch split.
It retains a temporary frame proportional to the affected group.

For protected loans, the detailed path includes directly assigned cash, cash
pools shared via `collateral_links`, and plain guarantees. A balance change
can move cash between borrowers. The runner follows every beneficiary of
that item and every borrower sharing a guarantor before invoking the usual
allocation and substitution rules. It replaces all affected legs, including
uncovered residuals. The counts in the execution decision refer to loans.
Compare split results by exposure reference, since engine row order may vary.

Changes to configuration, reference data, facility terms, mappings or
memberships cause a full run. The same applies to changes in protection,
loan IDs on a facility or protected book, flat shared limits with competing
obligors, ambiguous or cyclic links, netting agreements, third-party deposits,
non-cash collateral, two-layer protection, provisions, other exposure types
including CCR and SFT, entity scopes, the
optional portfolio granularity test, audit recording and spill mode. A
partition that would omit an active protection table also needs a full run
to preserve the fields set by that stage. Diagnostics in the baseline or scenario
also require a full run so that portfolio findings and counts are preserved.
Use the full pipeline with audit recording for a submission.

The approach saves work in the hierarchy, classification, credit risk
mitigation and calculator stages on repeated quotes. Input comparison and
portfolio aggregation still scale with the size of the book. Check the
execution decision and measure with representative portfolios before assuming
a latency improvement.

#### Indexed RWA estimates

`quote_loans` returns a `LoanQuote`. Check `mode`, `reason` and `errors`.
It falls back to detailed recalculation when the index cannot price an edit.
If either calculation has diagnostics, the amounts are absent. The portfolio
total uses the output-floor summary when present, including adjustments with
no exposure-level allocation. Estimates are for scenario analysis. Use
`reprice_loans` for the ledger and run the normal submission controls before filing.

Index eligibility is deliberately checked across the whole session. Both
profiles require a clean sterling Basel 3.1 standardised book with fixed terms.
The projection must reproduce the baseline per exposure before use.

- **Corporate** covers performing non-SME GB corporate term loans, straightforward
  committed revolving lines and directly linked eligible sterling cash with
  distinct priorities within each pool. Loans may be unsecured or have one
  claim each. The book must contain facilities and linked cash. The projection
  uses existing loan weights and undrawn conversion factors, reruns the cash
  allocation with the pledge caps and updates headroom. It declines additional
  active tables such as ratings, guarantees, contingents, FX and lending mappings,
  nested limits, interest, other non-default terms and portfolio capital adjustments.
  Reopening a fully drawn line requires the detailed path to establish its CCF.
- **Retail** covers independent unsecured personal loans, one per GB individual
  managed as retail, with GBP income, default configuration for the reporting
  date, no interest and no other populated input tables. Eligibility and risk
  weight are recomputed for each new balance.

The indexed `affected` frame shows the source ID, previous RWA, revised EAD
and revised RWA. A facility may have a zero placeholder for absent headroom.
Fallbacks return the decision and totals without this frame. All timings exclude
exports. The cached projection and borrower lookups use additional memory for
the lifetime of the session.

#### Measuring a quote

Run `uv run python -m scripts.benchmark_linked_repricing --groups 2500 --rounds 5 --quotes 50`
to reproduce the linked corporate comparison. The synthetic case has a £600k
cash pool with first claim by A1 and a second claim by B1 on another facility.
An increase in A1 from £300k to £500k leaves A1 fully covered, raises B1 RWA
by £200k and reduces undrawn RWA by £80k. The script checks the £120k net
change, the unrelated control and all detailed ledger columns against a fresh run.
It reports milliseconds. `graph_seconds` measures dependency validation and
graph construction. `index_seconds` includes that time plus quote preparation
and reconciliation. Both are part of session creation, paid once.

Run `POLARS_MAX_THREADS=2 uv run pytest -n0 -m benchmark --benchmark-enable tests/benchmarks/test_incremental_benchmark.py` in a POSIX shell. In PowerShell,
set `$env:POLARS_MAX_THREADS = "2"` first and run the same `uv run` command.
The test changes one balance in 30,000 independent retail loans, verifies all
exposure columns against a fresh run and checks that 29,999 loans were reused.
A local Windows run with Polars 2.2.0 gave medians of 1.39 seconds for the
scenario and 1.76 seconds for the full run, with one warm-up and three measured
runs each. Those times exclude baseline construction and reporting exports.
They describe this synthetic book only.

## REST API (`ui/app` + `api/rest.py`)

The `rwa-ui` server (`rwa_calc.ui.app.main:main`) is a FastAPI + Jinja app that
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
- `GET /api/filing/status?run_id=…&entity_identifier=…` — whether a Basel 3.1
  run can be written as the PRA001 XBRL return, and if not what stands in the
  way (figures the taxonomy has no cell for, structure findings, rule breaks).
  Always a 200 for a run that exists: a return that cannot be filed is data,
  not a fault in the request. Writes nothing that is kept. With
  `allow_incomplete` / `allow_rule_breaks` it reports what would STILL stand in
  the way under those overrides; a return written with one is never reported as
  submittable
- `GET /api/filing/package?run_id=…&entity_identifier=…` — download the return
  as a zip of the `.xbrl` instance and its manifest (plus
  `unplaced_figures.csv` when the return is incomplete). `409` with the status
  payload when nothing was written; `allow_incomplete` and `allow_rule_breaks`
  override the first and third blockers, never a structure finding. `422` for
  a CRR run or a reference date no packaged taxonomy covers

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

- `rwa-ui` — launches the server-rendered web UI + REST API

## Status
All interface requirements implemented.
