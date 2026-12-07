# Installation

This guide covers how to install the UK Credit Risk RWA Calculator and its dependencies.

The calculator is installed and run with [uv](https://docs.astral.sh/uv/), and every
command in this documentation assumes it. uv installs the right Python version, creates
the project's virtual environment and keeps the lockfile, so there is no environment to
create or activate by hand: you prefix a command with `uv run` and it runs inside the
project's environment.

## Requirements

- **Python**: 3.13 or higher (uv downloads it for you if it is missing)
- **Operating System**: Windows, macOS, or Linux
- **Package Manager**: [uv](https://docs.astral.sh/uv/)

## Install uv

=== "macOS/Linux"

    ```bash
    curl -LsSf https://astral.sh/uv/install.sh | sh
    ```

=== "Windows (PowerShell)"

    ```powershell
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    ```

Check it with `uv --version`. The
[uv installation guide](https://docs.astral.sh/uv/getting-started/installation/) lists
other options, such as Homebrew and WinGet.

---

## Install from PyPI (Recommended)

Add the calculator to a uv project. If you do not have one yet, create it first:

```bash
# Create a project that targets Python 3.13 (skip if you already have a pyproject.toml)
uv init --python 3.13 my-rwa-project
cd my-rwa-project

# Add the calculator
uv add rwa-calc
```

For the published **0.3.34** release, also run `uv add "watchfire==0.3.1"`.
Without it, importing `rwa_calc.api` or starting `rwa-ui` fails because the wheel
omits that runtime dependency. The dependency is declared on the current source branch.

`uv add` records `rwa-calc` in `pyproject.toml`, pins the resolved versions in
`uv.lock`, and installs everything into the project's `.venv`. Run your code and the
calculator's commands through `uv run`, which uses that environment without activating
it:

```bash
uv run python my_calculation.py   # your own script using rwa_calc
uv run rwa-ui                     # the web UI, on http://localhost:8000
```

The base package is all you need: the web UI, the REST API and
[`rwa-filer`](../rwa-filer/index.md) are all included. The Marimo
[expected-output workbooks](../development/workbooks.md) are not part of the package;
they run from a source checkout (see [Install from Source](#install-from-source)).

### Run the UI without a project

Use the project installation above for 0.3.34. On a release that declares
Watchfire, you can also run the web UI without creating a project:

```bash
uvx --from rwa-calc rwa-ui
```

To keep the UI available as a command on your `PATH`, install it as a uv tool:

```bash
uv tool install rwa-calc
rwa-ui
```

<a id="dependencies"></a><a id="core-dependencies"></a>

### Optional Dependencies

Use `uv add rwa-calc` for the calculator, web UI and REST API. Development tools come from the source checkout’s default dependency group. To inspect the extras declared by your installed release, run:

```sh
uv run python -c "from importlib.metadata import metadata; print(metadata('rwa-calc').get_all('Provides-Extra') or [])"
```

---

<a id="development-dependencies"></a>

## Install from Source

For development or to get the latest unreleased changes, install from the GitHub
repository:

```bash
# Clone the repository
git clone https://github.com/OpenAfterHours/rwa_calculator.git
cd rwa_calculator

# Create .venv and install the locked dependencies, development tools included
# (pytest, ruff, ty, zensical, marimo)
uv sync

# Download regulatory reference documents
uv run python scripts/download_docs.py
```

The repository is a [uv workspace](../development/workspace.md). `uv sync` installs
`rwa-calc` and `rwa-filer` in editable mode, so a change under `src/` takes effect
without reinstalling. Run every script, test and tool through `uv run` so it uses that
environment.

<a id="project-structure"></a><a id="ide-setup"></a><a id="vs-code"></a><a id="pycharm"></a>

See the [development guide](../development/index.md) for the project layout and IDE setup.

## Verifying Installation

After installing from PyPI, check that the calculator's entry point imports:

```bash
uv run python -c "import rwa_calc; from rwa_calc.api import CreditRiskCalc; print(rwa_calc.__version__)"
```

From a source checkout, build the test fixtures (they are git-ignored, so a fresh clone
has none) and run the test suite:

```bash
uv run python tests/fixtures/generate_all.py
uv run pytest tests/
```

pytest ends with a summary of passed and skipped tests. No test should fail.

## Environment Variables

The calculator uses sensible defaults, but you can configure:

| Variable | Description | Default |
|----------|-------------|---------|
| `RWA_DATA_PATH` | Default path for input data | `./data` |
| `RWA_OUTPUT_PATH` | Default path for output files | `./output` |

## Troubleshooting

### Common Issues

**Python version mismatch**

```bash
# List the Python versions uv can find or has installed
uv python list

# Install Python 3.13 (uv also does this on demand)
uv python install 3.13

# Pin the project to it
uv python pin 3.13
```

If `uv add rwa-calc` fails because your project's Python requirement is lower than 3.13,
set `requires-python = ">=3.13"` in your `pyproject.toml` and run `uv add rwa-calc`
again.

**Import errors or `command not found`**

`ModuleNotFoundError: No module named 'rwa_calc'` or `rwa-ui: command not found` usually
means the command ran outside the project's environment. Run it through `uv run`:

```bash
uv run python my_calculation.py
uv run rwa-ui
```

In a source checkout, `uv sync` brings an out-of-date environment back in line with
`uv.lock`:

```bash
uv sync
```

**Polars installation issues**

```bash
# Polars needs a recent CPU instruction set. For older CPUs,
# add the compatibility runtime:
uv add "polars[rtcompat]"
```

## Next Steps

- [Quick Start Guide](quickstart.md) - Run your first calculation
- [Concepts](concepts.md) - Understand the key terminology
