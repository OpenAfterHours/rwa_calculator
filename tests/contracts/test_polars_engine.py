"""
Contract tests: the calculator runs on Polars' in-memory engine.

Pipeline position:
    (no pipeline stage - ``rwa_calc/__init__.py::_select_polars_engine`` runs
    when the package is imported, before any stage exists)

Key responsibilities:
- Pin the engine. Polars 2.0 made the streaming engine the default for
  ``LazyFrame.collect()``. The calculator is validated, golden-tested and
  benchmarked on the in-memory engine - the faster of the two on this workload,
  and the one that preserves row order through joins and group-bys - and it
  selects that engine itself, so that a Polars upgrade cannot change which
  engine a regulatory number was computed on.
- Pin it in BOTH import orders. Polars reads ``POLARS_ENGINE_AFFINITY`` once,
  when it is imported: setting the variable afterwards does nothing. Most
  callers import Polars before this package; a batch worker imports this
  package first. Each order needs a different mechanism and each is tested in a
  fresh interpreter, because by the time a test in this process runs, both
  imports have long since happened.
- Keep the escape hatch honest: an engine chosen explicitly is left alone.
- Keep the import cheap: ``rwa_calc/__init__.py`` must not import Polars
  itself, or ``worker_bootstrap`` can no longer size a worker's thread pool
  before Polars exists.

References:
- docs/architecture/pipeline-collect-barriers.md ("Execution engine")
- src/rwa_calc/worker_bootstrap.py (why the package import must stay light)
- scripts/arch_check.py check 4 (no per-call ``engine=`` argument)
"""

from __future__ import annotations

import os
import subprocess
import sys

import polars as pl

import rwa_calc

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_REPORT = 'print(pl.Config.state()["POLARS_ENGINE_AFFINITY"])'


def _engine_in_fresh_interpreter(code: str, *, preset: str | None = None) -> str:
    """Run *code* in a new interpreter and return the last line it prints.

    The child's environment is this process's with ``POLARS_ENGINE_AFFINITY``
    removed (this process has it set - that is what is under test), or set to
    *preset* to stand in for an operator's own choice.
    """
    env = {k: v for k, v in os.environ.items() if k != rwa_calc.POLARS_ENGINE_ENV_VAR}
    if preset is not None:
        env[rwa_calc.POLARS_ENGINE_ENV_VAR] = preset
    done = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip().splitlines()[-1]


# ---------------------------------------------------------------------------
# This process
# ---------------------------------------------------------------------------


def test_the_test_suite_itself_runs_on_the_in_memory_engine() -> None:
    """Every test in this process is evidence about the in-memory engine only.

    Fails if the suite was started with another engine exported: a green run on
    the streaming engine says nothing about what the calculator ships on.
    """
    assert pl.Config.state()["POLARS_ENGINE_AFFINITY"] == "in-memory"
    assert os.environ.get(rwa_calc.POLARS_ENGINE_ENV_VAR) == "in-memory"


def test_the_selected_engine_is_the_in_memory_one() -> None:
    assert rwa_calc.POLARS_ENGINE == "in-memory"
    assert rwa_calc.POLARS_ENGINE_ENV_VAR == "POLARS_ENGINE_AFFINITY"


# ---------------------------------------------------------------------------
# Fresh interpreters - the two import orders
# ---------------------------------------------------------------------------


def test_polars_defaults_to_no_engine_choice_without_the_package() -> None:
    """The control: with Polars alone, nothing selects an engine.

    If this ever reports ``in-memory``, the tests below pass without the package
    doing anything, and prove nothing.
    """
    assert _engine_in_fresh_interpreter(f"import polars as pl\n{_REPORT}") == "None"


def test_importing_the_package_after_polars_selects_the_engine() -> None:
    """The common order. The variable alone is too late here; Polars must be told."""
    code = f"import polars as pl\nimport rwa_calc\n{_REPORT}"

    assert _engine_in_fresh_interpreter(code) == "in-memory"


def test_importing_the_package_before_polars_selects_the_engine() -> None:
    """The batch-worker order: Polars picks the variable up when it is imported."""
    code = f"import rwa_calc\nimport polars as pl\n{_REPORT}"

    assert _engine_in_fresh_interpreter(code) == "in-memory"


def test_importing_the_package_does_not_import_polars() -> None:
    """``worker_bootstrap`` sizes a worker's thread pool before Polars exists.

    It can only do that while importing ``rwa_calc`` costs nothing heavier than
    the standard library - Polars fixes its thread pool the moment it loads.
    """
    code = (
        "import sys\n"
        "import rwa_calc.worker_bootstrap\n"
        "print('polars' in sys.modules)\n"
        "import polars as pl\n"
        f"{_REPORT}"
    )
    env = {k: v for k, v in os.environ.items() if k != rwa_calc.POLARS_ENGINE_ENV_VAR}

    done = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["False", "in-memory"]


# ---------------------------------------------------------------------------
# An explicit choice is left alone
# ---------------------------------------------------------------------------


def test_an_engine_exported_in_the_environment_is_left_alone() -> None:
    code = f"import rwa_calc\nimport polars as pl\n{_REPORT}"

    assert _engine_in_fresh_interpreter(code, preset="streaming") == "streaming"


def test_an_engine_set_through_polars_before_the_import_is_left_alone() -> None:
    code = (
        "import polars as pl\n"
        'pl.Config.set_engine_affinity("streaming")\n'
        "import rwa_calc\n"
        f"{_REPORT}"
    )

    assert _engine_in_fresh_interpreter(code) == "streaming"


def test_an_empty_variable_counts_as_no_choice() -> None:
    """``POLARS_ENGINE_AFFINITY=`` in a shell profile is not a choice of engine."""
    code = f"import rwa_calc\nimport polars as pl\n{_REPORT}"

    assert _engine_in_fresh_interpreter(code, preset="") == "in-memory"
