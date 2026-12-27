# Scripts & Automation

The project includes several scripts for setup, deployment, test data generation, and development automation. This page is a quick reference — each section links to detailed documentation where it exists.

## Quick Reference

| Script | Purpose | When to Use |
|--------|---------|-------------|
| `scripts/download_docs.py` | Download regulatory PDFs, templates and validation-rule workbooks | After cloning the repo |
| `scripts/extract_validation_rules.py` | Re-extract the committed validation-rule JSON from those workbooks | After refreshing the workbooks |
| `scripts/check_bank_publications.py` | Fetch the Bank's current deny list and known-issues log, and check every shipped rwa-filer release's deny list against them | Weekly in CI (Bank Publications); by hand when the Bank publishes |
| `scripts/deploy.py` | Version bump + PyPI publish | Cutting a release |
| `scripts/generate_dependency_graph.py` | Regenerate the module dependency graph docs page | After structural refactors |
| `scripts/generate_regulatory_tables.py` | Regenerate the regulatory-tables page and the skill value fragments from the rulepacks | After any rulepack change |
| `scripts/arch_check.py` | The numbered architectural invariants — the project's main structural gate | Every commit (pre-commit hook) and in CI |
| `scripts/validator_reachability.py` | Census of which contracts-layer guards production can actually reach | When draining an `arch_check` check 20 failure |
| `scripts/check_table_key_census.py` | Two-way ratchet on which key of which keyed SA risk-weight table the registered portfolios reach, at the site that read it | In CI (Table-Key Census); by hand when registering a portfolio or adding a table site |
| `scripts/check_parked_registers.py` | Shrink-only ratchet over the declared registers of parked findings, including the literal-reason strict xfails and unconditional skips in the test trees (limits listed below) | Runs in-suite on every pytest run; by hand when adding or draining a known disagreement |
| `tests/fixtures/generate_all.py` | Regenerate test fixture parquet files | After modifying fixture definitions |
| `workbooks/crr_expected_outputs/generate_outputs.py` | Generate CRR acceptance test golden files | After adding/changing CRR scenarios |
| `loop.sh` | Iterative Claude agent development loop | Hands-off agent-driven development |

---

## Setup Scripts

### `scripts/download_docs.py` — Download regulatory documents

Downloads the regulatory reference material to `docs/assets/`: the PRA PS1/26 and CRR PDFs, the reporting templates, and the two supervisory **validation-rule** sources. New collaborators should run this after cloning and installing dependencies. Files with known direct URLs are fetched automatically; remaining files are listed with manual download instructions.

Everything it fetches is gitignored (`docs/assets/*.pdf`, `*.PDF`, `*.zip` and the repo-wide `*.xlsx`), so this script — not the repository — is how `docs/assets/` gets populated and repopulated.

```bash
# Download all available documents
uv run python scripts/download_docs.py

# Force re-download existing files
uv run python scripts/download_docs.py --force

# List all documents in the manifest
uv run python scripts/download_docs.py --list

# Dry run
uv run python scripts/download_docs.py --dry-run
```

#### Validation-rule sources

Two manifest entries carry the published supervisory validation rules — the checks the regulators run against submitted COREP/OF returns — and two more carry the BoE provenance that goes with them:

| File | Framework | Contents |
|------|-----------|----------|
| `eba-validation-rules.xlsx` | CRR | EBA validation rules for COREP/FINREP, all framework versions. Sheet `v3.0(3.0.1)` is the current CRR one. |
| `boe-banking-taxonomy-validations-v4.1.1.zip` | Basel 3.1 | BoE banking XBRL taxonomy validation rules v4.1.1 (27 Aug 2026; supersedes v4.0.0 for entry point PRA001 from 1 Jan 2027). The Banking Reporting module holds the OF credit-risk tables. |
| `boe-banking-taxonomy-release-note-v4.1.1.pdf` | Basel 3.1 | The v4.1.1 release note: entry points, SchemaRefs and what each release changed. |
| `boe-banking-known-issues-august-2026.xlsx` | Basel 3.1 | The BoE known-issues log — rules downgraded or deactivated between taxonomy releases. Not yet applied by the extractor (plan item P2.59). |

These are the raw inputs to [`scripts/extract_validation_rules.py`](#scriptsextract_validation_rulespy-extract-the-committed-validation-rule-json) below.

#### Published template workbooks

The row and column codes of a reporting template, and the band labels and column letters of a fixed-format disclosure template, are only in the published workbook. The instruction PDFs give column *ranges*. The manifest therefore carries the workbooks too:

| File | Templates |
|------|-----------|
| `CRR - corep-own-funds.xlsx` | CRR COREP, one sheet per template (`2` = C 02.00, `7` = C 07.00, `8.1`–`8.7`, `9.1`/`9.2`) |
| `0F07 - annex-i-of-07-00-credit-risk-sa-reporting-template.xlsx` | Basel 3.1 OF 07.00 |
| `OF0801-annex-i-of-08-01-credit-risk-irb-reporting-template.xlsx` | Basel 3.1 OF 08.01 |
| `OF0802-annex-i-of-08-02-credit-risk-irb-reporting-template.xlsx` | Basel 3.1 OF 08.02 |
| `ps1-26-annex-i-output-floor-and-capital-summaries-disclosure-templates.xlsx` | UKB OV1, KM1, CMS1, CMS2; UK INS1, INS2, OVC |
| `december-2026-annex-i-output-floor-and-capital-summaries-disclosure-templates.xlsx` | The same set as corrected by PRA2026/35, in force 1 January 2027 |
| `ps1-26-annex-xix-credit-risk-sa-disclosure-templates.xlsx` | UKB CRD, CR4, CR5 |
| `ps1-26-annex-xxi-credit-risk-irb-disclosure-templates.xlsx` | UKB CRE, CR6, CR6-A, CR7, CR7-A; UK CR8, CR9, CR9.1 |
| `ps1-26-annex-xxiii-credit-risk-irb-disclosure-templates.xlsx` | UKB CR10 |
| `ps1-26-annex-xxv-ccr-disclosure-templates.xlsx` | Table UK CCRA; UKB CCR1, CCR3; UK CCR4, CCR5, CCR6, CCR7, CCR8 |

The first four keep the filenames the specifications cite them by. In the Disclosure (CRR) Part the templates are the odd-numbered annexes (XIX, XXI, XXIII, XXV) and the instructions are the even-numbered ones (XX, XXII, XXIV, XXVI).

#### XBRL Filing Manual

`boe-xbrl-filing-manual.pdf` is the Bank's XBRL Filing Manual v1.0.1 (30 May 2024), published as `xbrl-filing-manual-april-2024.pdf`. The rwa-filer publisher-issue register quotes it page by page, and `tests/contracts/test_publisher_issue_quotes.py` checks those quotes against it once it is downloaded.

#### Keeping the manifest complete

`tests/contracts/test_asset_manifest_coverage.py` fails when the repository names a `docs/assets/` file that the manifest does not fetch, either as an entry or as an archive member it extracts. It reads names in four forms:

1. `docs/assets/<name>` written out in a tracked Markdown, Python, TOML, YAML, text, shell or config file. The extension may be any case of `pdf`, `xls`, `xlsx`, `xlsm`, `doc`, `docx`, `zip` or `csv`, and the name may contain spaces and brackets.
2. A literal name joined onto an assets-directory constant in Python, such as `ASSETS_DIR / "eba-validation-rules.xlsx"`.
3. The `file` of each document in every packaged rwa-filer publisher-issue register.
4. `scripts/regulation_text.py`'s `REGIME_DOCUMENTS`.

It does not read a bare filename held in a variable and joined elsewhere, a glob pattern, or JSON other than the registers. `IMPLEMENTATION_PLAN.md` is exempt, because a plan bullet may name an artefact that is still to be acquired. A name in a form the test does not read needs its own check, or a citation in one of the four forms.

The test also fails when it no longer finds a known citation of each form, so a scan that has gone blind cannot pass on an empty population. It fails as well when one of the template workbooks above loses its download URL. To cite a new document, add its `DocEntry` in the same change.

#### Archive entries and extraction

A manifest entry may name a member to pull out of a downloaded archive, via two optional `DocEntry` fields:

- `extract_member` — the member path inside the zip. Setting it marks the entry as an archive.
- `extract_as` — the filename to write it as, defaulting to the member's own basename.

The BoE zip uses both: it extracts the Banking Reporting workbook to `docs/assets/boe-validation-rules-banking-reporting-v4.1.1.xlsx`. Archive entries therefore produce two lines in the run summary — one for the archive, one for the extracted member — and a successful extraction reports the status `extracted`:

```text
  skip     boe-banking-taxonomy-validations-v4.1.1.zip (already exists, 1.5 MB)
  extract  boe-validation-rules-banking-reporting-v4.1.1.xlsx ... done (434.5 KB)

Download Summary
==================================================
  Extracted:   1 files (434.5 KB)
  Skipped:     16 files (already present)
```

Extraction is idempotent and independent of the download outcome, which matters in practice: if the zip is already on disk but the workbook has been deleted, the script re-extracts it **without** re-downloading the archive. `--force` redoes both; `--dry-run` reports `would extract` and writes nothing. A missing archive member is reported as a failure in the summary and sets a non-zero exit code, rather than raising.

!!! info "See also"
    This script is referenced in the [Installation Guide](../getting-started/installation.md) setup steps. Full flag reference in [`scripts/README.md`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/scripts/README.md).

### `scripts/extract_validation_rules.py` — Extract the committed validation-rule JSON

Reads the two validation-rule workbooks fetched above and emits a filtered, machine-readable JSON extract (see [Reporting Validation Rules](../reference/validation-rules/index.md)), covering only the templates this project produces. The extraction itself lives in `rwa-filer` (`rwa_filer.rules.importer`, also exposed as `rwa-filer rules import`); this script binds it to the repository's paths — the workbooks in `docs/assets/`, the committed extracts in `packages/rwa-filer/src/rwa_filer/rules/data/`:

| Output | Framework | Scope |
|--------|-----------|-------|
| `crr-eba-v3.0-credit-risk.json` | CRR | COREP C 02.00 / C 07.00 / C 08.0x / C 09.0x / C 34.xx |
| `basel31-boe-v4.1.1-credit-risk.json` | Basel 3.1 | OF02 / OF07 / OF08 / OF09 / C08.04 / C09.04 / C34.xx |

The source workbooks are gitignored; **the JSON extracts are the committed artefact**, so downstream consumers and CI never need the raw xlsx. Re-run this only when the workbooks are refreshed — and commit the regenerated JSON with it.

```bash
# Re-extract and write the JSON
uv run python scripts/extract_validation_rules.py

# Fail non-zero if the committed JSON is stale (CI gate)
uv run python scripts/extract_validation_rules.py --check

# Print 3 parsed rules per source for inspection
uv run python scripts/extract_validation_rules.py --sample 3
```

If the workbooks are missing it exits non-zero and points you back at `download_docs.py` rather than failing obscurely.

### `scripts/deploy.py` — Version bumping and PyPI publication

Automates the release process end to end: checks that the local branch is current with `origin`, the tag is free and `gh` is logged in (before the tests, so a stale checkout fails in seconds), runs tests, updates version strings across all files (`pyproject.toml`, `__init__.py`, docs, changelog), regenerates the version-stamped docs pages, syncs `uv.lock`, builds the package, commits and tags the release, pushes the branch and tag to `origin` in one atomic push, and creates the GitHub Release from the promoted changelog section. That release is the publish step: `.github/workflows/publish.yml` runs on a published release and uploads to PyPI. The irreversible steps are named up front and confirmed interactively unless `--yes` is passed. Intended for maintainers.

```bash
# Bump patch version (e.g. 0.1.3 -> 0.1.4), commit, tag, push and release
uv run python scripts/deploy.py --bump patch

# Set a specific version; --yes skips the confirmation prompt (what /release passes)
uv run python scripts/deploy.py 0.1.4 --yes

# Push the tag but create no GitHub Release, so nothing is published
uv run python scripts/deploy.py 0.1.4 --no-github-release

# Commit and tag locally without pushing
uv run python scripts/deploy.py 0.1.4 --no-push

# Upload from this machine instead of via the GitHub Release
uv run python scripts/deploy.py 0.1.4 --publish

# Dry run
uv run python scripts/deploy.py --bump patch --dry-run

# Release the workspace member instead (its own version, changelog and tag)
uv run python scripts/deploy.py --package rwa-filer 0.1.0

# Release every workspace package, dependencies first
uv run python scripts/deploy.py --package all --set-version rwa-filer=0.1.0 --set-version rwa-calc=0.3.35
```

The repository releases two packages; `--package rwa-filer` releases the member
with its own version files, changelog and `rwa-filer-v*` tag, and
`--package all` releases every package in dependency order. See
[Workspace & Packages](workspace.md#releasing) for the release order.

!!! info "See also"
    Full details (Windows batch wrapper, PyPI token setup, post-deployment git workflow) in [`scripts/README.md`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/scripts/README.md).

### `scripts/generate_dependency_graph.py` — Regenerate the module dependency graph

Builds the live import graph of `src/rwa_calc` with the [`curfew`](https://github.com/OpenAfterHours) dev tool and writes the [Module Dependencies](module-dependencies.md) page — a package-level overview plus the full module-level graph. Re-run by `scripts/deploy.py` on every release, so it normally only needs running by hand after a structural refactor.

```bash
# Regenerate the docs page
uv run python scripts/generate_dependency_graph.py

# Inspect the graph directly without writing docs
uv run curfew show --mermaid                       # full module graph to stdout
uv run curfew report rwa_calc.engine.classify  # one module's deps + dependents
```

### `scripts/generate_regulatory_tables.py` — Regenerate the pack-derived tables

Resolves both rulepacks and renders `docs/data-model/regulatory-tables.md` plus the `<!-- BEGIN/END GENERATED -->` regions inside the `basel31` and `crr` skill reference files under `.claude/skills/`. `tests/contracts/test_docs_freshness.py` runs it with `--check` and fails on any target that differs from a fresh render. It also runs on every release, because the page carries the package version.

```bash
uv run python scripts/generate_regulatory_tables.py           # rewrite stale targets
uv run python scripts/generate_regulatory_tables.py --check   # exit 1 if any is stale
uv run python scripts/sync_agent_skills.py                    # then refresh the .agents/skills mirror
```

Most skill regions list their entries explicitly in the script's `FRAGMENTS` spec, so they move only when a named entry or the spec itself changes. One does not: `regime-divergence` in `basel31/references/what-changed.md` holds every simple-shape entry (`Feature`, `ScalarParam`, `IntParam`, `DateParam`) that both packs carry with different values. A new on/off `Feature` therefore joins it with no author action, and so does any existing entry whose two values start to differ. When a skill region is stale, both `--check` and a write list what moved in it, entry by entry. A write prints that list before it writes anything, so it still appears when `.claude/` cannot be written and the write fails. The `--check` output is what the freshness test shows when it fails:

```text
What moved inside each stale skill region (committed -> fresh render):
  .claude/skills/basel31/references/what-changed.md, region `regime-divergence`
    computed membership: holds every simple-shape entry carried by both
    packs whose CRR and Basel 3.1 values differ, so entries join and leave
    it with no author action
    + `new_feature_applies` entered
  .claude/skills/crr/references/sa-risk-weights.md, region `crr-sa-public-sector`
    ~ `mdb_risk_weights_table_2b` changed
The .agents/skills mirror must follow; this generator does not refresh it:
  uv run python scripts/sync_agent_skills.py
```

`-` marks an entry that left a region. A region whose entries only changed places, or whose layout moved, is still listed, with `(no entry entered, left or changed - only order or layout moved)` under it. A structured entry (`LookupTable`, `BandedTable`, `FormulaParams` and the like) renders its citation note on its own line, so a note-only edit moves its region. A simple-shape entry renders no note, so the same edit moves nothing.

---

## Architecture & Correctness Gates

### `scripts/arch_check.py` — The numbered architectural invariants

The project's structural gate. It runs on every commit through the pre-commit hook and again in CI, and each numbered check is a lesson that graduated out of `.claude/LESSONS.md` into something that fails automatically.

```bash
# Run every check against src/rwa_calc/ (the default target)
uv run python scripts/arch_check.py

# Scope to a subpath; whole-package checks skip themselves
uv run python scripts/arch_check.py src/rwa_calc/engine

# Bank an improvement in the architecture-debt ratchet (check 11)
uv run python scripts/arch_check.py --update-baseline
```

**The canonical list of checks is the module docstring in `scripts/arch_check.py` itself**, and it is deliberately not restated here — a numbered list copied into prose drifts from the code, which is the failure this project graduated the skill-value generator to stop. Read the docstring; each check names its own allowlist constant and the justification an entry there must carry.

Exit codes are `0` (all checks pass) and `1` (violations found). Soft warnings — currently the watchfire `unresolved` bucket and pack citations outside the bundled index — print under `[WARN]` and do not fail the run.

### `scripts/validator_reachability.py` — Contracts guard reachability census

The human-readable face of **check 20**. Check 20 fails the build when a guard in the `contracts/` layer is unreachable from production code; this script prints the same measurement as a census, so a developer draining the list sees the shape of the problem instead of a pass/fail.

```bash
uv run python scripts/validator_reachability.py
```

For each module under `contracts/` it reports the production entry points, the reachable guards, and the unreachable ones with their line counts. There are exactly two correct responses to a name in the unreachable list: wire it into a production path, or delete it. A validator that no production path invokes is not a guard — it is documentation with a green test attached, and the estate has shipped 402 lines of exactly that (see [the escape log](escape-log.md)).

The analysis has one implementation, in `arch_check.py`; this script reads it from there. The dependency points diagnostic → gate and never the other way, so the gate keeps working if this script is renamed or deleted. `tests/contracts/test_guard_reachability_gate.py` asserts both halves.

### `scripts/check_parked_registers.py` — The parked-findings ratchet

A *parked finding* is one a gate made and the estate then agreed to tolerate: a strict xfail against the oracle, a recorded classification disagreement, a published supervisory rule we knowingly break. `docs/development/escape-log.md`'s `caught-and-parked` escape class exists for what they share — a gate fires, the finding is recorded, and the wrong number ships anyway.

This script gates the five registers whose membership is **declared**:

- `tests/oracle/test_oracle.py::KNOWN_DISAGREEMENTS` — keyed by oracle id for the direct-branch cases, and by `"<id>@pipeline"` for a disagreement seen only when that record runs end to end through `PipelineOrchestrator` in `tests/oracle/test_oracle_pipeline.py`
- `tests/conformance/classification_table.toml`'s `[[known_disagreement]]`
- `tests/conformance/cell_rederivation.toml`'s `known_difference` cells
- `packages/rwa-filer/tests/boe/test_publisher_issues_oracle.py::KNOWN_DISAGREEMENTS`, read by static parse (a `rwa-calc` script never imports a member's test modules)
- the **marker census** (`test_tree_parked_markers`): every `pytest.mark.xfail(strict=True)` and every unconditional `pytest.mark.skip` with a literal reason, in `tests/` and `packages/*/tests/`

A strict xfail written straight onto a test is the same decision as a register entry — ship a number we have evidence is wrong — so the census counts it the same way. Its id is `<relpath>::<qualname>`, plus `[<label>]` for a mark carried on one `pytest.param` (the param's `id=`, else its first literal value). Renaming a parked test therefore reads as one removal and one addition: move the id in the baseline by hand in the same change. An unconditional skip is counted with the xfails because it is the weaker form: it never runs, so it can never XPASS, and leaving it out would make it the way round the gate.

```bash
# Census — every entry and the plan bullet that owns it
uv run python scripts/check_parked_registers.py

# The gate (exit 1 on a failure)
uv run python scripts/check_parked_registers.py --check

# Prune ids that have left the register and refresh owners. Will NOT add.
uv run python scripts/check_parked_registers.py --update-baseline
```

Four conditions fail it. **A marker the census cannot count** — an xfail mark without `strict=True` or with `run=False` (it never runs, so it could never XPASS), a reason that is not a string literal (outside the helper sites listed in `DYNAMIC_MARKER_SITES`, where a register builds the reason and is ratcheted itself), a bare `@pytest.mark.xfail` or `@pytest.mark.skip`, an imperative `pytest.xfail()`, a `pytest.skip()` not under an `if`, loop, handler or comprehension and not after an `if` in the same block that returns or raises (`if path is not None: return path` then `pytest.skip(...)` is the same guard as `if path is None: pytest.skip(...)`), a `skipif` with no condition or one written as a fixed literal (a literal, a literal string, or a module-level name assigned a constant once), two markers sharing one id, or a declared site that no longer builds a marker. So is **a literal-reason mark that would park more than one test**: the census counts marker call sites, so a literal reason is admitted only as a plain decorator of one unparametrized test function at module or class level, or in the `marks=` of one `pytest.param` written straight into that test's only `parametrize` decorator, outside any loop or comprehension. A mark on a class, at module level, bound to a name (`pytestmark` included), on a parametrized test, on a test defined inside a function or in a parametrized or in-module-inherited class, or built inside a function body is refused. Each is refused rather than skipped, because each is a way to park findings the count would not see. A refusal cannot be banked — no baseline entry admits a marker the census cannot count — so the remedy is always a source edit: for a parametrized test, move the mark onto each failing case's own `pytest.param` with its reason written out as a literal, flattening stacked `parametrize` decorators into one (`tests/acceptance/reporting/test_irb_coverage_legs.py` is the worked example). Names are resolved through the module's own bindings — `import pytest as X`, `from pytest import mark | skip | xfail | param [as Y]` (or `*`), and a plain re-binding `Y = pytest.mark` — so an aliased import is the same marker, not a different one; a `getattr` or `importlib` load of pytest is not resolved. The census reads guards and conditions **syntactically**, and these are its limits — each a shape it admits, or does not see, that could still park a finding: any `if` counts as a guard (`if True:` included), so a feature-absence skip under an `if` (`if <feature missing>: pytest.skip("... not yet ...")`, the shape `tests/unit/test_corep_ccr.py` and `tests/unit/reporting/pillar3/test_p2_29_ov1_equity_subapproach.py` use, dormant while the feature exists) reads as an environment skip and is neither counted nor owner-checked; a `skipif` condition is fixed only when it is a literal or such a name, so `skipif(1 == 1, ...)`, `skipif(True or False, ...)` and `skipif("1 == 1", ...)` read as real conditions; and `raise pytest.skip.Exception(...)` is not read at all. **An entry outside `scripts/parked_registers_baseline.json`** — the id set may only shrink, and `--update-baseline` deliberately refuses to bank an addition, so parking a new known-wrong number means hand-editing the baseline where a reviewer sees it. **An entry naming no owning plan bullet** — every reason string must carry an `OWNER: P<tier>.<n>` token pointing at the `IMPLEMENTATION_PLAN.md` item responsible for the fix (`.claude/LESSONS.md` B7). **An entry naming a plan bullet that is not open** — the script reads `IMPLEMENTATION_PLAN.md`, and an owner counts only while its bullet carries a status box other than `[x]`; closed bullets are pruned, so a bullet the plan no longer holds is a closed one. Every `OWNER:` token in a reason is held to that, not only the first (the entry's owner, which the baseline banks), so a closed bullet cited as history is written as prose, `plan item P<n>.<n>`. A token that parses owns nothing once its bullet has closed, so the change that closes or prunes an owning bullet fails this gate until it removes the entries it fixed, re-owns the ones it did not, or reopens the bullet. Removing an entry is free: that is the outcome the register exists to provoke, and `xfail(strict=True)` already fails the suite when a parked disagreement starts agreeing. A new register needs its block added to the baseline by hand before `--update-baseline` is run: run first, the verb writes an empty block for it and refuses its entries.

The set arithmetic, the owner grammar and the plan reader (`open_bullets`, `stale_owners`, `closed_owners`) live in `scripts/tolerated_findings.py`, shared with the **measured** register in `tests/acceptance/reporting/test_supervisory_validations.py` — that one keeps its own runner, because its membership is a union over sixteen pipeline runs, but both use the same `diff`. `tests/contracts/test_parked_register_ratchet.py` runs this gate on every pytest run, so it cannot rot unwired. The measured register is held to owners by `tests/contracts/test_register_owners.py`: every break reason there that is not wholly a publisher issue's carries an `OWNER:`, and every `OWNER:` in it names an open bullet; `tests/contracts/test_branch_census_ratchet.py` holds the branch census's dead limbs to the same open-owner rule, and `tests/contracts/test_known_issues_dispositions.py` holds every `OWNER:` in `tests/contracts/data/known_issues_dispositions.json` (the known-issues entries parked `owed`) to it as well. `test_parked_register_ratchet.py` also re-reads the test trees with a separately written AST scan — a flat walk with its own alias resolution and none of the census's scope, guard or param logic — and requires every literal-reason xfail or skip mark, and every literal-reason `pytest.xfail()`, it finds to sit in some register; a marker the census's walk mis-reads or never visits fails there. That scan matches by reason text, so it cannot tell how many tests one marker parks. For that, the contract test collects the files that hold census entries with pytest itself and requires each entry's reason to be carried by exactly as many collected tests as census ids carry it. That catches what the census does not try to read — a parametrized fixture the test requests, a `pytest_generate_tests` hook, parametrization a class inherits from its base — and a census entry that collects to no test at all.

---

### `scripts/check_table_key_census.py` — The SA table-key census

A table can carry a key whose activating input value no registered portfolio
holds: every cell is populated, every rule passes, every branch-census limb is
reached, and a wrong value at that key ships. CRR Art. 121(1) Table 5 did exactly
that — every registered unrated institution had a null `cp_sovereign_cqs` (P1.316).
This census works one level beneath `scripts/check_branch_census.py`: it counts which
**key** of which keyed SA table each row was priced on, at the **site** that read
it, from the engine's own `sa_rw_table_key` column.

```bash
uv run python scripts/check_table_key_census.py                    # the census, per site
uv run python scripts/check_table_key_census.py --check            # the gate
uv run python scripts/check_table_key_census.py --update-baseline  # bank newly reached keys
```

It runs the same matrix as the template cell-coverage census (`RUNS` plus the
property corpus under both regimes) and ratchets `scripts/table_key_census_baseline.json`
two ways, through `scripts/tolerated_findings.py`: a **reached** id that goes quiet
is a hard failure, and so is a new **unrealised** id. `--update-baseline` banks
newly reached ids and refuses both a loss and a new unrealised id — banking one is
a hand edit carrying a reason and an `OWNER: P<n>.<n>` naming an open plan bullet,
held by `tests/contracts/test_table_key_census_ratchet.py`. Each site's `DEFAULT`
(its residual) is counted apart from its keys, and the id names the column the
branch reads, not the key the pack declares. The ratchet test is `slow`; the
`Table-Key Census` CI job is the only place it runs.

"Reached" means the row's output depends on the key. A post-ladder step that
replaces the whole weight without reading it — the Art. 140(2)(a) 150%, the Art. 127
defaulted weight, the Art. 113(6) intragroup 0% — supersedes the key, so a defaulted
row never credits the table its pre-default weight came from.

Keyed tables not yet instrumented — the census cannot see their keys: the
Art. 137 ECA/MEIP score table, the Art. 129(5) covered-bond unrated derivations and
the Basel 3.1 SA specialised-lending table (ladder limbs: a row they price reads
`not_table_keyed`); the guarantor-side tables in `engine/sa/guarantor_rw.py` (a
guaranteed leg keeps its own ladder key; the guarantor's is recorded nowhere); and
the PS1/26 Art. 121(6) sovereign floor's read of `cgcb_risk_weights` on
`cp_sovereign_cqs` (a floor rather than a pricing site; its outcomes are in the
branch census); the real-estate limbs — the CRR Art. 124(1)/125/126 residual
(`crr_real_estate.py`, `re_residual_rw.py`), the Basel 3.1 Art. 124F/124H/124J
weights (the CQS-join weight in `risk_weights.py`) and the Basel 3.1 Art.
124H(3)(b)(i) corporate table — which read CQS-keyed tables while their rows read
`not_table_keyed`, and which no census-matrix row reaches with a rated `cqs`; and the
pre-ladder Art. 139(2) issue/issuer seniority comparison
(`issuer_rating_seniority.py`), which reads the rated tables only to choose the
assessment.

### `scripts/filing_mapping_report.py` — The filing-mapping ratchet

Measures how much of the generated Basel 3.1 COREP estate has a place in the
PRA001 taxonomy. It runs every Basel 3.1 portfolio in the supervisory
register's matrix, re-addresses each generated cell to the taxonomy's
coordinates, and counts the cells that land on a data point and the non-zero
figures that do not.

```bash
uv run python scripts/filing_mapping_report.py              # measure and print
uv run python scripts/filing_mapping_report.py --check      # gate against the baseline
uv run python scripts/filing_mapping_report.py --update-baseline
```

`--check` fails if `placed_cells` fell, if `unplaced_figures`,
`structure_findings` or `error_rule_breaks` rose, or if any cell of their
breakdowns rose. A move the good way is printed as an `[IMPROVED]` line, one per
total and per breakdown cell (a cell fixed to zero shows as `N -> 0`), followed
by the `--update-baseline` command; it does not fail the check. Confirm each
line is a real gain before banking it: a newly placed cell can be a zero where
none belongs. `[OK] no metric moved` means nothing moved in either direction.
The baseline is
`scripts/filing_mapping_baseline.json`. See
[Workspace & Packages](workspace.md#the-filing-mapping-ratchet) for the counts
and what each reason means.

### `scripts/coverage_report.py` — The reporting coverage ratchet

Measures how much of the generated estate the supervisory gates can see. It runs
the supervisory register's whole portfolio × regime matrix (`RUNS`), evaluates
every published rule, and folds every generated template cell into union sets
keyed by (regime, template, sheet, row, column).

```bash
uv run python scripts/coverage_report.py                    # measure and print
uv run python scripts/coverage_report.py --check            # gate against the baseline
uv run python scripts/coverage_report.py --update-baseline  # bank a deliberate move
```

`--check` fails if a floor falls or a ceiling rises, against
`scripts/coverage_baseline.json`:

| Metric | Counts | Direction |
|---|---|---|
| `union_binding_rules_crr` / `_b31` | rules reaching PASS or FAIL in at least one run | may not fall |
| `cells_live` | cells holding any value, 0.00 included, in at least one run | may not fall |
| `cells_nonzero` | cells holding a value above 1e-6 in magnitude in at least one run | may not fall |
| `template_cell_liveness_bp` | `cells_live` as a share of declared cells | may not fall |
| `dead_cells` | declared cells never holding a value | may not rise |
| `never_evaluated_rules` | rules never evaluated in any run | may not rise |

The two cell floors catch different losses. A figure that falls to 0.00 is still
live, so only `cells_nonzero` falls. A filed 0.00 that becomes a blank (the
"uninteresting zeros" clean-ups) moves only `cells_live`. `cells_nonzero` counts
cell addresses, keyed by (regime, template, sheet, row, column), so it also falls
when a figure goes to 0.00 on one sheet while the same column stays lit on another.
`scripts/check_template_cell_coverage.py` counts (template, column) pairs and cannot
see that. Both cell floors are **net counts**,
not per-cell guards: a figure that moves from one cell to another moves neither,
and cells lit since the last bank absorb an equal number of later losses. The
liveness ratio and the dead-cell count can improve while coverage is destroyed,
because their denominator moves with their numerator; read the two floors first.

`cells_nonzero` counts a cell only when its magnitude is above
`NONZERO_TOLERANCE` (1e-6), not on the template census's exact non-zero test. A
figure worked out as a running sum, such as a closing balance built from an opening
balance plus flows, can end up with a rounding residue whose size depends on how
many threads Polars uses. One C 08.04 closing balance was exactly 0.0 at 1 and 4
threads and 7.45e-09 at 2, so an exact count gave different results on CI runners
with different core counts. Every value in the matrix is either below 7.45e-09 or
at least 2e-04, so the 1e-6 cut-off does not drop any real figure. Re-measured on the
39-run matrix (2026-11-24): no dust at 1, 2 or 4 threads, and 5440 non-zero cells at
each.

A cell that is 0.00 in every run cannot be caught by any ratchet. The metrics JSON
lists those addresses as `always_zero_cell_list`, so you can check whether the
cell you are changing is non-zero anywhere before you trust a green run.

The metrics are a union over `RUNS`, so the baseline records the matrix it was
measured over and `--check` refuses to compare across a change to it. The gate runs
in its own CI job (`Reporting Coverage Ratchet`); its local mirror,
`tests/contracts/test_coverage_ratchet.py`, is `slow`-marked apart from its fast
structural and zero-ness tests.


### `scripts/build_filer_release.py` — Packaging an rwa-filer taxonomy release

Builds, checks or re-measures one taxonomy release of `rwa-filer` from the Bank of
England's own files, into `packages/rwa-filer`. The release must be listed in
`packages/rwa-filer/src/rwa_filer/releases.json`; the Bank's downloads for it are
read from `.taxonomy/boe-banking-<version>/` (git-ignored).

```bash
uv run python scripts/build_filer_release.py 4.2.0                  # build (and retire unlisted releases)
uv run python scripts/build_filer_release.py 4.1.1 --check          # rebuild in scratch, fail on any difference
uv run python scripts/build_filer_release.py 4.1.1 --measure-only   # re-measure without the Bank's files
uv run python scripts/build_filer_release.py 4.1.1 --deny-list      # import the Bank's newest deny list
uv run python scripts/build_filer_release.py 4.1.1 --deny-list --check   # fail if the packaged one is not it
```

The downloads folder is a fixed place, not an argument: a path built from the
command line is a `pythonsecurity:S8707` sink (`arch_check` check 19). A caller
that needs another folder imports `rwa_filer.release_build`. Every build and check
writes `packages/rwa-filer/tests/releases/<version>/measurements.json`, the numbers
the release's tests are held to (`tests/test_release_measurements.py`). See
[rwa-filer → Packaging a taxonomy release](../rwa-filer/index.md#packaging-a-taxonomy-release).

### `scripts/build_filer_eba_release.py` — Packaging an EBA taxonomy release

The counterpart of `build_filer_release.py` for a release the EBA published, which
is how UK CRR firms file COREP own funds until 31 December 2026 (release `3.0.1`:
`COREP_OF_IND` and `COREP_OF_CON`). `build_filer_release.py` refuses a release
that the Bank did not publish. The build writes, for each module:

- **The pack.** The EBA publishes no DPM database for the release, so the pack is
  compiled from the taxonomy's own XBRL files by `rwa_filer.eba.linkbase_compiler`.
  Every fact of the EBA's sample instance for the module must be a data point of
  the pack.
- **The rule book.** `rwa_filer.eba.rulebook` translates each of the module's
  validation rules from its XBRL formula into the rule-book format
  `rwa_filer.boe` runs. A rule it cannot translate is kept and marked
  `unsupported` with the reason, so a run reports it as not evaluated.
- **The deny list.** `rwa_filer.eba.deactivations` reads the rules the EBA has
  switched off from its validation-rule workbook, sheet `v3.0(3.0.1)`. The
  script reads the workbook from `rules/` in the download folder, or the
  repository's copy (`docs/assets/eba-validation-rules.xlsx`) when that folder
  is left out.

It also starts an empty issue register for the release if there is none. The EBA
publishes no known-issues log for it.

```bash
uv run python scripts/build_filer_eba_release.py 3.0.1                 # build
uv run python scripts/build_filer_eba_release.py 3.0.1 --check         # rebuild in scratch, fail on any difference
uv run python scripts/build_filer_eba_release.py 3.0.1 --measure-only  # re-measure without the EBA's files
```

The downloads are read from `.taxonomy/eba-<version>/` (git-ignored), one folder
per part of the publication: `framework/`, `dictionary/`, `earlier/` (the full
taxonomy of each earlier release whose tables this one reuses; for 3.0, the 2.10
full taxonomy), `layout/` (the annotated table layout workbook), `samples/` and,
optionally, `rules/` (the validation-rule workbook).
`packages/rwa-filer/tests/eba/test_linkbase_compiler_integration.py` runs the
check against those files when `RWA_FILER_EBA_DIR` names the folder, and skips
otherwise. That test reads the folder alone, so it needs `rules/` there. With
the same variable set,
`packages/rwa-filer/tests/eba/test_arelle_oracle.py` also compares the engine's
count of satisfied and unsatisfied evaluations, rule by rule, with what Arelle
counted on the EBA's own sample instances. Without it, the comparison runs on a
small committed return only.

The release is temporary. [Removing the EBA release](removing-the-eba-release.md)
is the procedure for taking it out after the last 2026 return.

### `scripts/check_bank_publications.py` — The Bank's between-release files

The Bank of England publishes its validations deny list and its banking
known-issues log between taxonomy releases, monthly, and both override the
taxonomy. This command finds the current file of each by the link on the Bank's
banking reporting page, downloads both into `docs/assets/` under the Bank's own
names, and runs `build_filer_release.py <release> --deny-list --check` for every
release `rwa-filer` ships.

```bash
uv run python scripts/check_bank_publications.py
```

It takes no arguments and fails closed: when the page links no file of a kind,
links two, links one outside the Bank's banking reporting folder, or names one
whose month and year cannot be read (the check reads the newest file by that
date). It also fails when `docs/assets/` already holds a later-dated file than
the one the Bank lists, since the check would read that file instead. A new
known-issues log alone fails the check too: the packaged list records the log it
was joined to, byte for byte. To bring a release up to date, run
`build_filer_release.py <release> --deny-list` and read the diff.

The scheduled `Bank Publications` workflow (`.github/workflows/bank-publications.yml`,
weekly, on demand, and on a pull request touching the deny list, the register or
these files) runs it, then runs `tests/contracts/test_known_issues_dispositions.py`
and the log half of `tests/contracts/test_publisher_issue_quotes.py` with
`RWA_BANK_FILES_REQUIRED` set, so a missing log fails rather than skips. Its
contract tests are in `tests/contracts/test_bank_publications.py`.

### `scripts/referee_differential.py` — The referee differential

Files golden returns from the calculator and asks an independent XBRL processor
about them. For every Basel 3.1 portfolio whose estate has no structure finding
it writes the XBRL instance, runs Arelle on it against the Bank of England's
taxonomy package, and compares Arelle's verdict on every rule with the native
rule engine's.

```bash
# Once: put the Bank's package where the script looks for it
mkdir -p .taxonomy && cp /path/to/boe-banking-v411.zip .taxonomy/

export RWA_FILER_ARELLE_PYTHON=/path/to/arelle-venv/bin/python
uv run python scripts/referee_differential.py --check
uv run python scripts/referee_differential.py --portfolio off-bs   # one return, a quick look
uv run python scripts/referee_differential.py --check --jobs 3     # more workers at once
uv run python scripts/referee_differential.py --check --no-cache   # ask Arelle afresh
uv run python scripts/referee_differential.py --update-baseline
```

The package and the interpreter are found at fixed places and are not
arguments: `.taxonomy/boe-banking-v411.zip`, and the interpreter
`RWA_FILER_ARELLE_PYTHON` names (or the current one, if it has Arelle). Each run
leaves its instances, Arelle's per-worker files, `measured.json` and
`timings.json` in `.referee-run/`, which it clears first, all but its `cache/`.
Both folders are git-ignored.

A run has three phases. Every golden return is built and written, one after
another; then every Arelle worker of every return runs through one pool; then
each return is set beside the native engine. A worker is under a minute and up
to 3.9 GB. The pool runs as many at once as fit in the memory available,
less 1.5 GB, at `--max-rss-gb` each (default 5 GB, above the largest worker
measured), and no more than one per CPU: two on a 16 GB, 4-core machine.
Available is the kernel's `MemAvailable`, or the room under a cgroup memory
limit (a container's `--memory`) where that is less. `--jobs N` sets the
number outright. Ctrl-C, or a SIGTERM, kills the running workers within about
half a second; each runs in a session of its own, so nothing else would.

A worker's result is cached in `.referee-run/cache/` (or the folder
`RWA_FILER_REFEREE_CACHE` names), keyed by a SHA-256 over everything it reads
and runs with: the instance's and the package's bytes, the overlay's contents,
the filing-rule plug-in, the worker's settings, every distribution installed
in the Arelle environment (the `arelle-release` pin leaves lxml, regex and the
rest free to move), the Python version and the referee's code. A run whose
returns did not change reuses every result; one whose code under
`rwa_filer/referee/` changed reuses none. A reused result is Arelle's own,
byte for byte, and the comparison with the native engine always runs. Only a
worker that finished with every assertion answered and no error or exception
logged is stored, and an entry whose digest line does not match it is
recomputed. `--no-cache` runs every worker and stores nothing.

A cached result freezes one sample of a worker's `examples` (the first few
evaluation messages and the facts they bind). Arelle does not pick the same
sample from one run to the next, even on identical inputs, so two raw chunk
files can differ in their examples while their verdicts, counts and messages
are identical. Examples are not gated; compare the assertions and messages,
never the raw files, when checking a cached run against a fresh one.

| Full run, 16 golden returns (51 workers), 4 cores / 16 GB | Wall time |
|---|---|
| Before: one worker at a time, each closing its session | 49 min |
| No cache, 2 workers at once (the default here) | 16–17 min |
| No cache, `--jobs 3` (11.8 GB at the peak, 2.7 GB left) | 12.7 min |
| Cache cold (filled by the run; measured before the cache key took in every Arelle distribution) | 16.5 min |
| Cache warm, 3 returns changed (10 of 51 workers run) | 5.4 min |
| Cache warm (no return changed) | 40–46 s |

Held two-way against `scripts/referee_differential_baseline.json`: the
disagreements, Arelle's error codes and the count differences of each golden
return must be exactly the banked lists, the number of rules compared may not
fall, and the set of golden returns may not change unrecorded. A run that did
not finish fails. It needs Arelle and the taxonomy package, and so runs in its
own workflow (`.github/workflows/referee-differential.yml`, which restores the
cache for the same package, Arelle environment and referee code, drops the
entries a full run did not use, and saves it) and not in `ci.yml`. Its fast contract tests are in
`tests/contracts/test_referee_differential.py`.

## Test Data Scripts

### `tests/fixtures/generate_all.py` — Regenerate test fixture parquet files

Master script that runs all fixture generators in dependency order, producing the parquet files used by the test suite. Run this after modifying any fixture definition in `tests/fixtures/`.

```bash
uv run python tests/fixtures/generate_all.py
```

!!! info "See also"
    [Testing Guide — Generating Fixture Data](testing.md#generating-fixture-data) for the full fixture authoring workflow.

### `workbooks/crr_expected_outputs/generate_outputs.py` — Generate CRR golden files

Generates the expected RWA output files in `tests/expected_outputs/crr/` used by CRR acceptance tests. Run this after adding or changing CRR test scenarios.

```bash
uv run python workbooks/crr_expected_outputs/generate_outputs.py
```

Basel 3.1 expected outputs are generated via the Marimo workbook orchestrator at `workbooks/basel31_expected_outputs/main.py`.

!!! info "See also"
    [Workbooks & UI — Expected Output Workbooks](workbooks.md#expected-output-workbooks) for the full scenario authoring workflow.

---

## Development Automation

### `loop.sh` — Iterative Claude agent development loop

Runs Claude Code in headless mode, reading a prompt file from `prompts/` (`prompts/build.md` or `prompts/plan.md`), executing the instructions, pushing changes, and repeating for a configurable number of iterations. Useful for hands-off agent-driven development sessions.

```bash
# Build mode, 2 iterations (default)
./loop.sh

# Build mode, 20 iterations
./loop.sh 20

# Plan mode, 2 iterations
./loop.sh plan

# Plan mode, 5 iterations
./loop.sh plan 5
```

!!! tip
    Requires Claude CLI installed and git push access to the current branch. Output is logged as structured JSON to `logs/`.
