# Contribute a change

## Development setup

<a id="prerequisites"></a><a id="setup-steps"></a><a id="ide-configuration"></a>

From a source checkout, install the locked workspace and generate the test portfolios. The Python interpreter for your editor is in `.venv`.

```sh
uv sync --locked
uv run python tests/fixtures/generate_all.py
```

The root package is `rwa-calc`. The separately released `rwa-filer` member has its own tests and runtime dependencies. [Workspace and package releases](workspace.md)

<a id="overview"></a><a id="development-workflow"></a><a id="tdd-approach"></a><a id="project-structure"></a>

## Change and verify

| What are you changing? | Start here | Check the result |
|---|---|---|
| A regulatory treatment | Find the [regime specification](../specifications/index.md) and its cited rulepack entry. | Derive the expected amount independently. Run the relevant acceptance case and check the reported cell when reporting is affected. [Testing guide](testing.md) |
| A schema or public interface | Change the input schema, registry or public docstring that defines it. | Exercise the [service](../api/service.md) using the [sample portfolio](../getting-started/quickstart.md) or an input that covers the new case. |
| A filing rule or template mapping | Identify the owning package and the rule engine used by that workflow. | Run the [filer tests](workspace.md) and compare the affected finding and coordinates. |
| A guide or example | Edit the maintained source and regenerate any derived tables or downloads. | Replay the first-run examples, check links and build the site. [Documentation conventions](documentation-conventions.md) |

<a id="key-development-principles"></a><a id="1-lazyframe-operations"></a><a id="2-protocol-based-design"></a><a id="3-immutable-data"></a><a id="4-error-accumulation"></a>

For stage boundaries, immutable bundles and error handling, see the [architecture guide](../architecture/index.md). For extending an existing stage, see [adding features](extending.md).

<a id="tests"></a><a id="linting"></a><a id="type-checking"></a><a id="documentation"></a>

## Running tasks

```sh
uv run ruff check src tests scripts packages
uv run ruff format --check src tests scripts packages
uv run ty check src/rwa_calc/
uv run ty check packages/rwa-filer/src/
uv run python scripts/arch_check.py
```

For calculator tests run `uv run pytest tests/`. For the standalone filer run `uv run pytest packages/rwa-filer`. The [testing guide](testing.md) explains suite selection. To preview documentation edits run `uv run zensical serve`; to verify them run `uv run zensical build --strict`.

<a id="next-steps"></a><a id="branch-strategy"></a><a id="commit-convention"></a>

[Code style](code-style.md) · [Scripts and automation](scripts.md) · [Workbooks](workbooks.md) · [Benchmarks](benchmarks.md) · [Citation tracking](citation-tracking.md) · [Escape log](escape-log.md) · [Plans and design archive](../plans/index.md)
