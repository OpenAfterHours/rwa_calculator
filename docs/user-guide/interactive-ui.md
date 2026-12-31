# Interactive UI

The RWA Calculator ships a polished, locally-run web interface for configuring a
run, exploring results, and comparing CRR with Basel 3.1 — backed by a REST API
that the UI itself consumes. It is a server-rendered FastAPI + Jinja app styled
with the same design tokens as this documentation site, so no JavaScript build
step is required and it bundles cleanly for local distribution.

## Prerequisites

```bash
uv add rwa-calc
```

The UI dependencies (FastAPI, Uvicorn, Jinja) ship with the base package — no
extra is required.

---

## Starting the UI server

=== "In your uv project"

    ```bash
    uv run rwa-calc ui
    ```

=== "From source"

    ```bash
    uv run rwa-calc ui
    # or: uv run python -m rwa_calc.ui.app.main
    ```

=== "Without a project"

    ```bash
    uvx rwa-calc ui
    ```

The server starts on [http://localhost:8000](http://localhost:8000) and opens
your browser at the landing page. `rwa-ui` is the earlier name for the same command and
still works.

---

## Pages

| Page | URL | Purpose |
|------|-----|---------|
| **Landing** | `/` | Overview and navigation |
| **Calculator** | `/calculator` | Configure and run an RWA calculation |
| **Results** | `/results/{run_id}` | Headline metrics, charts and an exposure sample for a run |
| **Filing** | `/results/{run_id}/filing` | Whether a Basel 3.1 run can be written as the PRA's XBRL return, what stands in the way, and the download |
| **Comparison** | `/comparison` | CRR vs Basel 3.1 with the capital-impact waterfall |
| **Reconciliation** | `/reconciliation` | Reconcile against a legacy calculator, component by component |
| **Hierarchy** | `/hierarchy` | Browse the reporting-entity registry tree and the scopes each entity can head |

Charts on the results, comparison and reconciliation pages are rendered as inline
SVG themed with the documentation palette.

---

## Calculator

The calculator (`/calculator`) runs the full pipeline through a form.

| Field | Description |
|-------|-------------|
| **Data path** | Directory of Parquet/CSV inputs (see [Input Schemas](../data-model/input-schemas.md)) |
| **Output folder** | *Optional.* An absolute folder to write the results into when the run finishes. Leave blank to skip writing to disk (you can still download or save afterwards). |
| **Output format(s)** | Which formats to write: Parquet, CSV, Excel, COREP, Pillar III. Excel, COREP and Pillar III require `xlsxwriter` (greyed out otherwise). |
| **Framework** | CRR (Basel 3.0) or Basel 3.1 |
| **Permission mode** | Standardised (all SA) or IRB (driven by `model_permissions`) |
| **Data format** | Parquet (recommended) or CSV |
| **Reporting date** | Calculation reference date |
| **Reporting entity** | *Optional.* An `entity_reference` from the [reporting-entity registry](../data-model/input-schemas.md#multi-entity-reporting-schemas) — scopes the run to one entity's submission. Leave blank to run the whole book, unscoped. Requires **Reporting basis** to be set too. See [Multi-Entity Reporting](../features/multi-entity-reporting.md) |
| **Reporting basis** | *Optional, required with Reporting entity.* Individual, Sub-consolidated, or Consolidated — the submission's level of application (CRR Art. 6 / 11-18) |

The **Hierarchy** page (linked from the calculator form) shows the registered entities and
which scope each one can head, so you can find the right `entity_reference` before submitting a
scoped run.

Submitting validates the data path (and the output folder, if set), runs the
calculation, and redirects to the results page for that run. Results show total
RWA/EAD, exposure count and average risk weight; the RWA/IRB/SA/Slotting split and
output-floor impact; charts of RWA and EAD by exposure class and RWA by approach;
and a sample of the exposure-level output. Any data-quality issues are listed
beneath the results.

### Writing results to a folder

Because the app runs locally, it can write outputs straight to a folder on your
machine. There are three ways:

- **At run time** — fill in **Output folder** and tick one or more **Output
  format(s)** on the calculator. When the run finishes, the files are written and
  the results page confirms exactly what was written and where. The folder and
  formats are remembered for next time.
- **From the results page** — the **Save to folder** form re-exports an
  already-computed run to any folder without recomputing it.
- **Download** — the **Download results** buttons stream each format to your
  browser's Downloads folder.

Each save lands in its own `rwa_export_<run_id>` subfolder of the folder you
choose, so a new run never overwrites an earlier one. The output folder must be an
absolute path whose parent already exists. Parquet preserves every column
natively; CSV has no nested types, so the handful of nested columns (e.g.
securitisation pool allocations) are JSON-encoded in the CSV rather than left
blank. If a format genuinely cannot be written — for example Excel, COREP or
Pillar III without `xlsxwriter` — that format alone is reported, and the others
still write.

!!! note "Local-only by design"
    The server binds to `127.0.0.1` and only answers to the `localhost` /
    `127.0.0.1` host names, and the write routes reject cross-origin requests — so
    a folder you name is written by your own process on your own machine, and a
    web page on another site cannot drive a write. Do not expose the app off
    loopback.

---

## Filing

The **Filing status** button on a results page opens the filing page for that
run. Enter the reporting entity's identifier and the page says whether the run
can be written as the XBRL return the Bank of England's gateway accepts
(PRA001).

The identifier is the firm's LEI. A firm with no LEI files under its FCA Firm
Reference Number instead: choose **FRN** under **Identifier scheme**, and the
FRN is checked and filed under `http://www.fca.org.uk/register` in place of the
LEI scheme (`http://standards.iso.org/iso/17442`). These are the two schemes
the Bank of England's XBRL Filing Manual allows a bank (rule 2.8); the page
refuses any other before it checks the run. The scheme chosen is carried into
every download.

The page names the first thing that stands in the way.

- **Missing inputs.** A mandatory source the return is built from is absent,
  for example the opening balance of a movement template.
- **Figures with no cell in the taxonomy.** The run reports a non-zero figure
  in a row, column or sheet the published template does not have. The page
  lists them per template and reason.
- **Structure findings.** Something the taxonomy cannot express: an entity
  identifier that is not a valid LEI under the LEI scheme, or a placed figure
  such as two cells that are one data point and hold different values.
- **Rule breaks.** A validation rule the gateway would reject the return for.

The download offered follows from the verdict. A return nothing blocks is
offered as the filing package: a zip of the `.xbrl` instance and a manifest
recording its checksum and what was validated. A return blocked by missing
figures or rule breaks is offered only as a file **for review**, labelled as
not submittable; its manifest says the same, and the figures left out are
listed in the zip. Where a structure finding remains, no file is offered,
because no valid one can be written.

A CRR run has no such return, and the page says so.

---

## Comparison

The comparison page (`/comparison`) runs the portfolio through **both**
frameworks and shows an executive summary, the additive capital-impact waterfall
(scaling factor, supporting factor, methodology, output floor), and a per-class
breakdown. It takes roughly twice a single-framework run. **Download** buttons
export the comparison — the executive summary, the by-class and by-approach
**delta** summaries, the capital-impact waterfall, and the per-exposure deltas —
as CSV, Parquet (both a zip of one file per dataset) or a single multi-sheet Excel
workbook.

---

## Reconciliation

The reconciliation page (`/reconciliation`) reconciles this calculator's output
against a **legacy** calculator's output, component by component, for migration
confidence. Enter your data path, edit the TOML mapping (which names the legacy
file, the join keys and how each legacy column maps to a canonical component)
directly in the form, and run. The result is shown across four drill-down tiers —
the headline tie-out and per-component summary, the by-bucket / by-class /
by-approach segmentation, the break worklist ranked by materiality, and a
single-loan forensic that lays out the **RWA-driver chain** (exposure class →
approach → CQS → PD → LGD → maturity → CCF → collateral → guarantee → EAD → risk
weight → RWA) with legacy beside ours at each step and our drivers nested beneath
— plus CSV / Excel downloads of the full per-key detail. Map a legacy column for
`pd`, `lgd`, `cqs`, `collateral` or `guarantee` (commented examples ship in the
default mapping) to compare those drivers side-by-side. See the
[Reconciliation guide](../reconciliation/index.md) for the mapping grammar and the
output reference.

**Reusing a calculation you already ran.** A reconciliation normally embeds a full
engine run for our side. When the *identical* calculation has already run (same data
path, framework, reporting date, permission mode and data format — and no input file
has changed since), the form offers a pre-ticked
**"Use results from the calculation completed at …"** checkbox: the engine run is
skipped and the reconciliation starts straight from that run's cached results, so
the stepper ticks every engine stage instantly and parks on the reconcile step.
Untick it to force a recompute. Freshness is verified again at submit time against
the input files' size/mtime signature — if anything changed in between, the run
silently falls back to a full recompute (never a stale reuse). If a matching run
exists but the data has changed, the form says so instead of offering the reuse. It
does the same when another version of rwa-calc made the run, because a release can change
a figure for the same inputs: after an upgrade, the first reconciliation recalculates.

Every run seeds the reuse pool: calculator runs, both halves of a comparison run,
and a full reconciliation's own embedded run — so any calc → compare → reconcile
order pays for each framework's pipeline once. The pool **survives an app
restart**: run caches and the reuse index persist under `~/.rwa_calc/` (or
`$RWA_STATE_DIR`), capped at the ten most recent runs. The calculator page joins
in too — when its pre-filled form matches a fresh run it shows a non-blocking
"already ran — view its results" banner linking straight to the existing results.

---

## REST API

The same server exposes a JSON API (the library-first contract — embeddable by
other tools). Interactive docs are at `/docs` (OpenAPI).

| Method | Endpoint | Purpose |
|--------|----------|---------|
| `GET`  | `/api/frameworks` | List supported frameworks |
| `GET`  | `/api/entities?data_path=…` | List the reporting-entity registry rows for a data directory (empty list when the file is absent) |
| `POST` | `/api/validate` | Validate a data directory |
| `POST` | `/api/calculate` | Run a calculation; returns a `run_id` + summary |
| `GET`  | `/api/results?run_id=…` | Page exposure-level results |
| `GET`  | `/api/results/summary/{class\|approach}?run_id=…` | Portfolio summary |
| `POST` | `/api/comparison` | Run CRR and Basel 3.1 with deltas |
| `GET`  | `/api/comparison/export/{csv\|parquet\|excel}?comparison_id=…` | Download a comparison |
| `POST` | `/api/reconcile` | Reconcile against a legacy output; returns a `recon_id` + tiers. Optional `run_id` reuses a registered calculation instead of re-running the pipeline (404 unknown, 422 mismatch) |
| `GET`  | `/api/reconcile/export/{csv\|excel}?recon_id=…` | Download the reconciliation |
| `GET`  | `/api/export/{parquet\|csv\|excel\|corep\|pillar3}?run_id=…` | Download an export |
| `GET`  | `/api/filing/status?run_id=…&entity_identifier=…` | Whether a Basel 3.1 run can be filed as the PRA001 XBRL return, and what stands in the way. With `allow_incomplete` / `allow_rule_breaks`, what would still stand in the way |
| `GET`  | `/api/filing/package?run_id=…&entity_identifier=…` | Download the instance and its manifest as a zip. `409` with the status payload when nothing was written |

```bash
curl -X POST http://localhost:8000/api/calculate \
  -H 'content-type: application/json' \
  -d '{"data_path": "/path/to/data", "framework": "CRR", "reporting_date": "2025-01-01"}'
```

The API is also importable without the web server:

```python
from rwa_calc.api import create_api_app  # a FastAPI app exposing the router
```

---

## Data requirements

Use the same [required files and folder layout](../data-model/input-schemas.md#required-data-files) as the Python API. To check the setup before using your own data, [run the sample loan](../getting-started/quickstart.md#using-the-interactive-ui).

---

## Packaging for local distribution (moonlit)

Because the UI is pure-Python and server-rendered (templates, CSS and SVG charts
ship as package data — no JS build artifact), it bundles into a single
self-contained zipapp with [moonlit](https://github.com/OpenAfterHours/moonlit):

```bash
moonlit build -e rwa_calc.ui.app.main:main -o rwa-ui.pyz
```

Recipients run `rwa-ui.pyz` with a matching Python; moonlit extracts to a local
cache on first run, so the FastAPI static files (including the brand tokens)
serve normally. No Node toolchain or internet access is required.

---

## Troubleshooting

**Port 8000 already in use** — run the app on another port:
```bash
uv run uvicorn "rwa_calc.ui.app.main:create_app" --factory --port 8080
```

**"saved run(s) from an earlier version of rwa-calc cannot be reused"** — shown once after
an upgrade. The UI keeps recent runs so that a reconciliation can start from one, and a run
saved by an older release can lack what this one needs. Nothing is wrong with your data: run
the calculation again.

**Data path not found** — use an absolute path and confirm the [required files](../data-model/input-schemas.md#required-data-files) exist in the expected layout.

**Calculation errors** — check the issues panel on the results page; see
[Data Validation](../data-model/data-validation.md) for field requirements.

---

## Next steps

- [Configuration Guide](configuration.md)
- [Calculation Methodology](methodology/index.md)
- [Data Model](../data-model/index.md)
- [Multi-Entity Reporting](../features/multi-entity-reporting.md)
