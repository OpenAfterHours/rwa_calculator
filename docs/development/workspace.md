# Workspace: two packages in one repository

The repository is a [uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/)
that releases two Python packages on their own versions:

| Package | Import name | Where | What it is |
|---------|-------------|-------|------------|
| `rwa-calc` | `rwa_calc` | repository root (`src/rwa_calc`) | The calculator: pipeline, rulepacks, reporting templates, UI |
| `rwa-filer` | `rwa_filer` | `packages/rwa-filer` | The filing package: validates regulatory returns against the published supervisory rules and writes them for submission |

`rwa-filer` is standalone. It can be installed without `rwa-calc` and fed
template-level figures from any system. `rwa-calc` depends on it and reaches it
through one adapter.

## Layout

```
rwa_calculator/                 workspace root AND the rwa-calc project
├── pyproject.toml              [project] rwa-calc + [tool.uv.workspace]
├── uv.lock                     one lockfile for both packages
├── src/rwa_calc/               unchanged
├── tests/                      rwa-calc's tests (unchanged)
├── scripts/                    gates and release tooling for both
└── packages/
    └── rwa-filer/
        ├── pyproject.toml      [project] rwa-filer — depends on polars only
        ├── CHANGELOG.md
        ├── src/rwa_filer/
        └── tests/              rwa-filer's own suite
```

The root stays the `rwa-calc` project and becomes the workspace root; uv allows
one directory to be both. That is deliberate: `src/rwa_calc`, `tests/` and
`scripts/` did not move, so no gate path changed. The alternative — a virtual
root with both packages under `packages/` — would have moved every path the
gates hard-code.

The two additions to the root `pyproject.toml`:

```toml
[project]
dependencies = [
    # ...
    "rwa-filer>=0.1,<0.2",
]

[tool.uv.workspace]
members = ["packages/*"]

[tool.uv.sources]
rwa-filer = { workspace = true }
```

Inside this repository `rwa-filer` resolves from the workspace (an editable
install of `packages/rwa-filer`). In a built `rwa-calc` wheel the same line is an
ordinary `Requires-Dist: rwa-filer<0.2,>=0.1`, resolved from PyPI.

## What lives where

| Concern | Package | Location |
|---------|---------|----------|
| Published rule extracts, and the importer that builds them | `rwa-filer` | `rwa_filer.rules` |
| Rule engine: parse, expand, evaluate, report | `rwa-filer` | `rwa_filer.validate` |
| Taxonomy packs: the reportable cells and data points of a module | `rwa-filer` | `rwa_filer.taxonomy` |
| The canonical return, its structure checks and its file readers | `rwa-filer` | `rwa_filer.model`, `rwa_filer.validate.structure`, `rwa_filer.readers` |
| The XBRL instance (writer and reader) and the filing package | `rwa-filer` | `rwa_filer.xbrl`, `rwa_filer.filing` |
| Which of our bundle members carries each published table code | `rwa-calc` | `rwa_calc.reporting.filing.bindings` |
| Which of our per-class sheets each published sheet code addresses | `rwa-calc` | `rwa_calc.reporting.filing.sheet_maps` |
| Mapping the engine's findings onto `CalculationError` (`VAL001`–`VAL003`) | `rwa-calc` | `rwa_calc.reporting.filing.checks` |
| Re-addressing our generated cells to the taxonomy's coordinates, and accounting for those with no place | `rwa-calc` | `rwa_calc.reporting.filing.canonical` |
| The filing package for a generated estate; refusing an incomplete one | `rwa-calc` | `rwa_calc.reporting.filing.package` |
| Computing the template figures | `rwa-calc` | `rwa_calc.reporting.corep`, `rwa_calc.reporting.pillar3` |

`rwa_calc.reporting.filing` is the adapter. Everything that knows about the
calculator's bundles, sheet names or exposure classes is on its side of the
boundary; everything that knows how to load, parse and evaluate a published rule
is in `rwa-filer`. The adapter re-exports none of the engine's names — import
those from `rwa_filer` directly.

## The EBA 3.0 release is temporary

Until the return for 31 December 2026, a UK CRR firm files COREP own funds on the
EBA's reporting framework 3.0. `rwa-filer` ships it as release `3.0.1` (modules
`COREP_OF_IND` and `COREP_OF_CON`), with the EBA's validation rules translated
into the rule book `rwa_filer.boe` runs. PRA001 replaces it from 1 January 2027.

Everything that exists only for that release is kept where it can be deleted:

| Package | Where |
|---------|-------|
| `rwa-filer` | `rwa_filer/eba/` (the code that reads the EBA's publication) and the packaged data named `3.0.1` |
| `rwa-calc` | `rwa_calc/reporting/filing/crr_eba.py` |

`tests/contracts/test_eba_release_removal.py` fails if any other file names the
release without being on its removal list, so new EBA-specific code goes in one
of those two places. A capability the rule engine needs for a translated rule
book must be generic: a rule-book key with its own test, not a branch on the
publisher. [Removing the EBA release](removing-the-eba-release.md) is the
procedure.

## The filing-mapping ratchet

`rwa_calc.reporting.filing.canonical.build_canonical_return` turns a generated
Basel 3.1 COREP bundle into a canonical return. Every generated cell is either
placed on a taxonomy data point or returned as unplaced with a reason. None is
dropped.

`scripts/filing_mapping_report.py` runs that over every Basel 3.1 portfolio in
the supervisory register's matrix and ratchets two counts against
`scripts/filing_mapping_baseline.json`:

| Count | Banked | Rule |
|-------|-------:|------|
| `placed_cells` — distinct cells that land on a taxonomy data point | 1,911 | May not fall |
| `unplaced_figures` — distinct cells holding a non-zero figure with no place | 1,025 | May not rise, in total or for any (template, reason) |
| `structure_findings` — placed facts that still cannot be filed | 2 | May not rise, in total or for any (finding, table) |

A zero in a cell the taxonomy lacks loses nothing and is not counted.

The two structure findings are one defect in the generated estate, seen from
both of the tables that show the data point, on one portfolio
(`facility-share-binding`, the one whose output floor binds):

| Finding | Table | What is wrong |
|---------|-------|---------------|
| `STR007` | OF 02.00 | Row 0297, column 0010 is one data point in the taxonomy with OF 08.01 sheet 0012, row 0010, column 0260. OF 02.00 carries the un-floored RWEA, OF 08.01 the RWEA after the output-floor add-on, so the two cells hold different values (plan item P1.369). |
| `STR007` | OF 08.01 | The same data point, from the OF 08.01 side. |

An exposure-weighted average maturity is not a structure finding. OF 08.01 /
OF 08.02 column 0250 (days) and OF 08.03 column 0080 (years) are typed integer
in the taxonomy, so the adapter files them as whole numbers, rounded to nearest
with ties to even as the Bank's XBRL Filing Manual (rule 2.18) requires. The
generated templates keep the exact average. See
[COREP reporting](../features/corep-reporting.md).

The unplaced figures are the work list. The reasons, largest first:

| Reason | Figures | What it means |
|--------|--------:|---------------|
| `sheet_coarser_than_published_axis` | 816 | Our IRB sheets (OF 08.01–08.05) were per exposure class. The published sheet axis also splits by approach and by SME / non-SME, so a figure on one of our sheets could not be assigned to one published sheet. Cleared 2026-11-13: OF 08.01, 08.02, 08.03 and 08.05 are generated on the published seventeen-sheet axis (see [COREP reporting](../features/corep-reporting.md)). C 08.04 stays keyed by exposure class, and its figures now report as `sheet_has_no_published_code`. |
| `cell_not_reportable` | 102 | The row and column both exist, but the taxonomy greys that cell. |
| `open_rows_not_mapped` | 40 | OF 08.02 has open rows (obligor grades); the adapter does not yet map them. |
| `open_key_not_a_member` | 32 | A sheet key that is not a member of the table's open axis (OF 08.06 specialised-lending types, OF 34.02 netting sets). |
| `column_not_in_taxonomy` | 24 | A column the published table does not have. |
| `row_not_in_taxonomy` | 11 | A row the published table does not have. |

```bash
uv run python scripts/filing_mapping_report.py              # measure and print
uv run python scripts/filing_mapping_report.py --check      # gate against the baseline
uv run python scripts/filing_mapping_report.py --update-baseline
```

The gate is its own CI job, `Filing Mapping Ratchet`. It is not part of
`arch_check`, and its pytest mirror is `slow`-marked, so nothing in the dev loop
runs the measurement. Bank a deliberate move with `--update-baseline` and say
why in the baseline's `_note`.

`--check` names every total and every breakdown cell that moved the good way as
an `[IMPROVED]` line and still passes. Confirm that each line is a real gain
before you bank it. `placed_cells` counts a placed zero like any other cell, so
a rise can be a zero where none belongs. The Bank's Filing Manual (rule 2.19)
says uninteresting zeros should not be reported. Banking such a rise makes the
defect a floor, and the fix that removes the zeros then fails the ratchet. A
real gain that is not banked leaves slack: while the ceiling stays above the
measurement, a later regression can climb back up to it without failing
anything. Only an Error-rule fix is forced to be re-banked. The supervisory
register fails when a banked gateway break stops breaking, and
`tests/contracts/test_gateway_break_registers_agree.py` holds the two files equal.

## The gateway leg of the supervisory register

The supervisory register (`tests/acceptance/reporting/test_supervisory_validations.py`,
banked in `tests/expected_outputs/reporting/validation_known_breaks.json`) reads
our template frames through the template-level engine. That engine reads a
Bank rule differently from the gateway in six measured ways, so for every
Basel 3.1 run the register also files the same generated COREP as a canonical
return and validates it with `rwa_filer.boe`, the engine the gateway and
`export_filing_package` use. The Bank's validations deny list applies as it
stands on the run date, as `export_filing_package` applies it: a deactivated
rule is not evaluated, a downgraded one breaks as a Warning. The filing itself
is `scripts/filing_mapping_report.py::file_on_gateway`, the same function the
filing-mapping ratchet measures through, so the two cannot file different
returns.

Two sections hold what it finds, each two-way ratcheted and keyed per
(rule, portfolio), so a rule that starts breaking on one more portfolio is a
new entry. A gateway break is keyed on its severity too, so a break the deny
list moves from Error to Warning is a new entry whose reason is written again:

| Section | Holds |
|---------|-------|
| `known_gateway_breaks` | Every rule the gateway engine breaks on a filed return, Error and Warning, with a written reason per (rule, portfolio) |
| `known_engine_disagreements` | Every (rule, portfolio) where one engine breaks a rule the other holds |

The Error half of `known_gateway_breaks` must equal the filing-mapping
baseline's `error_rules_by_rule`, rule for rule and portfolio count for
portfolio count (`tests/contracts/test_gateway_break_registers_agree.py`, fast).
Re-bank the two in the same change:

```bash
REGEN_VALIDATION_BASELINE=1 uv run pytest tests/acceptance/reporting/test_supervisory_validations.py -n 0
uv run python scripts/filing_mapping_report.py --update-baseline
```

A reason says whose the break is. `publisher issue PI-nn: ...` means the Bank's
rule is the cause, as recorded in the publisher-issue register
([known issues with the published validation rules](../rwa-filer/publisher-issues.md));
a reason that starts `not PI-nn - ...` says the issue names the rule but this
break is not that issue, and goes on to say whose it is (usually ours). A pair
whose places have both causes reads `publisher issue PI-nn, in part: ...` and
names our defect, with its `OWNER: P<n>.<n>`, for the rest in the same reason. A
Basel 3.1 break on a rule a `fails_correct_returns` issue names as its subject
must carry one of the labels, and a cited issue must have that effect
(`tests/contracts/test_register_publisher_issues.py`, fast).

A reason that is not wholly a publisher issue's — it says "our defect", cites an
issue only "in part", or cites none in full, which covers an unattributed break,
a rebuttal citing no other issue and every CRR entry — names the plan bullet that
owns the fix with `OWNER: P<n>.<n>` after its label (`our defect, OWNER: P2.100:
...`). `plan item P<n>.<n>` in prose is not an owner: reasons cite closed bullets
as history. Every `OWNER:` in the register must name a bullet
`IMPLEMENTATION_PLAN.md` still holds open, so a change that closes or prunes an
owning bullet must remove or re-own the entries it owned
(`tests/contracts/test_register_owners.py`, fast; it reads the plan).

## The verdict set of the supervisory register

A rule the template-level engine cannot evaluate on a run is `NOT_EVALUATED`
there. That is not a break and not a vacuous pass, and while the template has
other rules it is not an uncovered template either, so a rule that used to pass
can stop being evaluated without any of the register's liability sections
moving. Dropping one emitted row (C 02.00 r0160) from the CRR `rich` run does
exactly that to `v3335_i`, an Error rule that no other run evaluates.

So the register also banks `rules_with_a_verdict`: per regime, every rule id the
template-level engine brings to `PASS`, `FAIL` or `VACUOUS` on at least one
registered run. It is the covered set, not a liability, and its entries carry no
reason. Two legs ratchet it both ways:

| Leg | Fails when |
|-----|------------|
| (m) | A listed rule reaches no verdict on any run. The failure names the rule and why each run left it `NOT_EVALUATED`. |
| (n) | A rule reaches a verdict and is not listed. Bank it, so leg (m) holds it from then on. |

It is a set, not a count. `scripts/coverage_report.py --check` ratchets the same
population as counts (`never_evaluated_rules`, `union_binding_rules_*`), so
there one rule going dark while another activates nets to zero.

Leg (m) sees only a rule's last verdict. A rule that loses its verdict on one run
and keeps one on another moves nothing. The section also moves when the rule set
does: the template-level rules are loaded with the Bank's deny list as it stands
on the day the gate runs, so a deny-list entry coming into force, or an extract
or taxonomy refresh, is a deliberate re-bank, with the reason in the commit:

```bash
REGEN_VALIDATION_BASELINE=1 uv run pytest tests/acceptance/reporting/test_supervisory_validations.py -n 0
```

## The referee differential

Every other check on the filing package is this repository checking its own
work. The referee differential asks someone else. For each Basel 3.1 portfolio
whose generated estate has no structure finding, it writes the XBRL instance,
runs [Arelle](https://arelle.org) on it against the Bank of England's taxonomy
package, and requires two things: Arelle raises no error, and Arelle's verdict
on every rule is the verdict of `rwa-filer`'s own rule engine.

```bash
# The Bank's package at .taxonomy/boe-banking-v411.zip; Arelle in its own environment
RWA_FILER_ARELLE_PYTHON=/path/to/arelle-venv/bin/python \
    uv run python scripts/referee_differential.py --check
```

Fourteen of the fifteen Basel 3.1 portfolios qualify. The fifteenth,
`facility-share-binding`, carries the two structure findings above, which are
the filing-mapping ratchet's business, and is not filed. A portfolio that joins
or leaves the fourteen must be re-banked and explained.

The gate needs Arelle and the Bank's package, neither of which is in the
repository. A full run is about 16 minutes on a 16 GB, 4-core machine with
nothing cached and under a minute when no return changed: Arelle's workers run
several at once, and a worker's result is reused while nothing it reads has
changed (see [Scripts](scripts.md)). It runs in its own workflow, `Referee
Differential`, and not in `ci.yml`: on a pull
request or push that touches the code it referees, weekly, and on demand. A pull
request that touches none of those paths does not run it. Its baseline logic
and its workflow wiring are pinned by the fast tests in
`tests/contracts/test_referee_differential.py`.

A disagreement is never re-banked as a number. It means the engine or Arelle
has misread a rule, or the taxonomy's formula differs from the workbook text,
and each of those has happened: see
[How the rules are evaluated](../rwa-filer/index.md#how-the-rules-are-evaluated).

## The one rule: the dependency points one way

`rwa-calc` may import `rwa_filer`. **`rwa_filer` may never import `rwa_calc`.**

The shared workspace environment makes `rwa_calc` importable from everywhere, so
an import in the wrong direction passes lint, types and the whole test suite
here — and raises `ModuleNotFoundError` for the first person who installs the
`rwa-filer` wheel without the calculator. Two gates close that, and they catch
different things — and a third, which covers both packages:

| Gate | What it proves | Where |
|------|----------------|-------|
| `arch_check` check 23 | No module under `packages/rwa-filer/src/rwa_filer` imports `rwa_calc`, as a statement or through `importlib.import_module` / `__import__`. Also holds the member to checks 1, 2 and 14. | `scripts/arch_check.py` — every commit, and CI's lint job |
| `rwa-filer (isolated)` CI job | The member's declared dependencies are complete: its suite passes in an environment built with `uv sync --package rwa-filer`, which contains `rwa-filer`, Polars and pytest and nothing from `rwa-calc`. | `.github/workflows/ci.yml` |
| `scripts/check_wheel_install.py` | Each package's *built wheel* works from a clean install: installed into a fresh environment holding only its declared dependencies (workspace siblings from the same build), every module it ships imports, every console script resolves, and the `rwa-calc ui` app serves its landing page. | the `wheel-install` CI job on every push; `publish.yml` and `scripts/deploy.py` on every release |

The second and third gates are the only places a *missing dependency
declaration* shows up — every other job runs in the shared dev environment,
which holds the dev extra and group. A new runtime dependency for `rwa-filer`
goes in `packages/rwa-filer/pyproject.toml` — adding it to the root project alone
would work locally and fail there. For `rwa-calc`, the third gate is the only
one: a module-level import of a package declared only as a dev dependency is
green everywhere else. That is how every release from 0.2.24 to 0.3.34 shipped
unable to import `rwa_calc.api` (`watchfire`; escape log, 2026-11-14).

## Day-to-day commands

```bash
# The whole dev environment (both packages and the `dev` group)
uv sync

# rwa-calc's tests — does NOT collect packages/
uv run pytest tests/

# rwa-filer's tests, in the shared environment, on parallel workers
uv run pytest packages/rwa-filer -n auto --dist=loadfile

# Lint, format and types cover both
uv run ruff check src tests scripts packages
uv run ruff format --check src tests scripts packages
uv run ty check src/rwa_calc/
uv run ty check packages/rwa-filer/src/
```

`rwa-filer` carries its own `[tool.pytest.ini_options]`. pytest takes its
configuration from the closest `pyproject.toml` that has one, so the member's
suite runs without the root project's `addopts` (`-n 8`, the marker filter,
`--benchmark-disable`), which need plugins an `rwa-filer`-only environment does
not install. Its `tests/` directory has no `__init__.py`, so it can never collide
with the root `tests` package.

To reproduce the isolated CI job without disturbing the dev environment, build
the member's environment somewhere else:

```bash
export UV_PROJECT_ENVIRONMENT=/tmp/rwa-filer-venv
uv sync --package rwa-filer
RWA_FILER_ISOLATED=1 uv run --no-sync pytest packages/rwa-filer -n auto --dist=loadfile
unset UV_PROJECT_ENVIRONMENT
```

!!! warning "`uv sync --package rwa-filer` rebuilds the active environment"
    Without `UV_PROJECT_ENVIRONMENT`, that command makes `.venv` hold the member
    alone and removes everything else. Run `uv sync` to restore it.

## Releasing

Each package has its own version, changelog, tag and PyPI project.

| | `rwa-calc` | `rwa-filer` |
|---|---|---|
| Version files | `pyproject.toml`, `src/rwa_calc/__init__.py` | `packages/rwa-filer/pyproject.toml`, `packages/rwa-filer/src/rwa_filer/__init__.py` |
| Changelog | `docs/appendix/changelog.md` | `packages/rwa-filer/CHANGELOG.md` |
| Tag | `v0.3.35` | `rwa-filer-v0.1.0` |
| Release command | `uv run python scripts/deploy.py 0.3.35` | `uv run python scripts/deploy.py --package rwa-filer 0.1.0` |
| Slash command | `/release rwa-calc 0.3.35` | `/release rwa-filer 0.1.0` |
| Build | `uv build` → `dist/` | `uv build --package rwa-filer -o dist/rwa-filer` |
| PyPI project | `rwa-calc` | `rwa-filer` |

`.github/workflows/publish.yml` runs on every published GitHub Release, and on
a dispatch with `index: pypi` on a release tag (how a merged release pull
request publishes; see below). Either way it chooses the package from the tag
prefix: `v*` publishes `rwa-calc`, `rwa-filer-v*` publishes `rwa-filer`, and
any other tag — or a PyPI dispatch on a branch — fails the run without
publishing anything. Each package builds into its own directory so one release
can never check or upload the other's artefacts.

### Publishing the documentation

After the production PyPI upload succeeds, `publish.yml` queues **Deploy
Documentation** on the default branch. A merge to `master` or a TestPyPI
upload leaves the public site at its previous release. Maintainers can preview
pending documentation locally with `uv run zensical serve`.

The Pages build waits for the published version to appear on PyPI. It reads
the latest stable version with an available distribution for each package
and builds one site from those Git tags. The calculator tag supplies its
guides, API source, site theme, citation and confidence matrices, and the
PRA001 evidence under `docs/development/pra001-*`. The filer tag supplies `docs/rwa-filer/`,
`docs/reference/validation-rules/`, the filer navigation and the filer source.
Shared development pages, plans and the appendix (including the repository
changelog) come from the tags' common ancestor, so changes there become
public once both releases include them. Put instructions for a new filer
feature in the filer guide to publish them with the filer release. Before upload,
the build replays each available first-run example against the selected package sources.

For a local `deploy.py --publish` run, the release script queues the same
build after uploading the package and pushing its tag. If you opt out of the
push, it prints the command to run once the tag is on GitHub. To retry Pages
after a deployment failure, run `gh workflow run docs.yml`. A rebuild resolves
both versions from PyPI again, including when retrying an older release after
a newer one has shipped.

### Release order

**Release `rwa-filer` first.** An installed `rwa-calc` resolves `rwa-filer` from
PyPI, so an `rwa-calc` release that needs a new `rwa-filer` version only installs
once that version is published.

`scripts/deploy.py` enforces this. Before an `rwa-calc` run that publishes, it
reads the `rwa-filer` range from the root `pyproject.toml`, asks PyPI which
versions exist, and refuses the release — before the tests, before anything is
bumped — unless one satisfies the range. "PyPI could not be reached" also
refuses: unknown is not published. Nothing inside the workspace could catch
this, because here `rwa-filer` always resolves from the checkout.
`--skip-filer-check` bypasses it for the case where the version has been
confirmed by hand.

While `rwa-filer` is `0.x`, `rwa-calc` pins its minor version
(`>=0.1,<0.2`). A breaking `rwa-filer` change is a minor bump, so `rwa-calc`
never picks one up unannounced; widening the range is an explicit edit to the
root `pyproject.toml`. `scripts/deploy.py` refuses to release a member at a
version another workspace package's declared range excludes, before anything
changes. Nothing else would catch it: `uv lock` takes a workspace member at
whatever version it is, so every test here would run `rwa-calc` against the new
`rwa-filer` while an installed `rwa-calc` resolved the old one from PyPI.

### Releasing every package at once

```bash
uv run python scripts/deploy.py --package all --set-version rwa-filer=0.1.0 --set-version rwa-calc=0.3.35
```

or `/release all rwa-filer=0.1.0 rwa-calc=0.3.35`. Packages not pinned with
`--set-version` take `--bump` (default `patch`); a single positional version is
refused, since the packages do not share one. The run:

1. Orders the packages so each follows the workspace packages it depends on,
   read from each package's own `pyproject.toml` (today: `rwa-filer`, then
   `rwa-calc`).
2. Checks every range, every tag's remote state and runs every package's test
   suite before the first package changes — a failure here publishes nothing.
3. Releases each package through the same flow a single-package run uses.
4. After a package that a later one depends on, waits (up to 30 minutes) until
   that exact version is on PyPI before starting the next. If it times out, it
   stops and prints the single-package commands that finish the rest.

### Releasing as a pull request

The release above pushes `master` and a tag, then creates a GitHub Release. A
checkout that may do neither — a Claude Code cloud session pushes only its own
branch and cannot create releases, and `master` takes changes only through a
reviewed pull request — adds `--pr` to any of the commands above:

```bash
uv run python scripts/deploy.py --package all --set-version rwa-filer=0.1.13 --set-version rwa-calc=0.4.0 --pr
```

or `/release all rwa-filer=0.1.13 rwa-calc=0.4.0 --pr`; the slash command adds
`--pr` by itself in a cloud session. The run checks the branch before the tests
(not `master`, contains the latest `origin/master`, not behind its upstream, no
release tag on the remote yet, `gh api` reachable), then tests, bumps, promotes
and builds exactly as a direct release does, and commits each package's release
**without a tag**. It then pushes the branch once and opens one pull request
into `master` whose description says that merging it publishes.

**Merging that pull request is the release.** On every push to `master`,
`.github/workflows/release-on-merge.yml` runs `scripts/release_on_merge.py`,
which:

1. Finds each package whose version at the pushed commit has no release tag on
   the remote, has a promoted changelog section (so a stray version edit
   publishes nothing) and is not on PyPI. A remote or PyPI it cannot read stops
   the run: unknown never reads as "not released yet". A push that carries no
   new version finds nothing and exits.
2. In dependency order, creates each package's tag and GitHub Release at the
   merge commit, from the same notes `deploy.py` writes.
3. Runs `publish.yml` on the tag with `index: pypi`, and waits for the version
   on PyPI before releasing a package that depends on it.

`publish.yml` is dispatched rather than left to fire on the release because a
release created with a workflow's `GITHUB_TOKEN` starts no other workflow. It
is still `publish.yml` that uploads, so the PyPI trusted publishers need no
change. A release made the direct way is already tagged when the push reaches
`master`, so the workflow leaves it alone. If a run stops part-way, it prints
the commands that finish the rest by hand, in order;
`gh workflow run release-on-merge.yml` re-runs it, and it skips whatever is
already tagged.

### Adding a workspace package

A new member under `packages/` joins `--package all` once it has an entry in
`scripts/deploy.py::MEMBER_RELEASES`, a build directory in
`scripts/check_distribution.py::DIST_DIRS`, clean-install probes in
`scripts/check_wheel_install.py::PROBES`, and a tag-prefix arm plus a
version-check step in `.github/workflows/publish.yml`.
`tests/contracts/test_release_coverage.py` fails until all four exist. The
fifth step — a trusted (pending) publisher for the new PyPI project, as below —
cannot be checked from the repository.

### One-time PyPI set-up for `rwa-filer`

PyPI trusted publishing is configured per PyPI project. Before the first
`rwa-filer` release, add a *pending publisher* for the project name `rwa-filer`
on PyPI, naming this repository, the workflow file `publish.yml` and the
environment `pypi` — the same values the `rwa-calc` project uses.
