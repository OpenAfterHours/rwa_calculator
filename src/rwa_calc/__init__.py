"""
UK Credit Risk RWA Calculator.

A high-performance Risk-Weighted Assets (RWA) calculator for UK credit risk,
supporting both CRR (Basel 3.0) and Basel 3.1 (PRA PS1/26) frameworks.

Basic usage:
    >>> from datetime import date
    >>> from rwa_calc.engine.pipeline import create_pipeline
    >>> from rwa_calc.contracts.config import CalculationConfig
    >>>
    >>> config = CalculationConfig.crr(reporting_date=date(2026, 12, 31))
    >>> pipeline = create_pipeline()
    >>> result = pipeline.run(config)

Polars execution engine:
    Importing this package selects Polars' **in-memory** engine as the process
    default, unless ``POLARS_ENGINE_AFFINITY`` is already set. Polars 2.0 made
    the streaming engine the default for ``LazyFrame.collect()``; the calculator
    is validated, golden-tested and benchmarked on the in-memory engine, which
    is both the faster of the two on this workload and the one that preserves
    row order through joins and group-bys. See ``_select_polars_engine`` below
    and docs/architecture/pipeline-collect-barriers.md ("Execution engine").
"""

import os
import sys

__version__ = "0.3.34"
__author__ = "OpenAfterHours"
__license__ = "Apache-2.0"

__all__ = [
    "__version__",
    "__author__",
    "__license__",
]

#: The environment variable Polars reads its default engine from. Polars'
#: own ``pl.Config.set_engine_affinity`` is a thin wrapper over it.
POLARS_ENGINE_ENV_VAR = "POLARS_ENGINE_AFFINITY"

#: The engine the calculator runs on. Measured on Polars 2.2.0 against the
#: streaming default (4 cores, CRR SA, minimum of 3 runs): 3.9 s vs 8.9 s at
#: 10k counterparties, 20.7 s vs 29.7 s at 100k.
POLARS_ENGINE = "in-memory"


def _select_polars_engine() -> None:
    """Make the in-memory engine the process default for ``collect()``.

    Why a process default and not an ``engine=`` argument at each call: the
    package has several hundred ``collect`` / ``collect_all`` sites across the
    engine, reporting and API layers, and one that is missed silently runs on a
    different engine from its neighbours (``arch_check`` check 4 bans the
    per-call argument for the same reason — the engine is chosen once).

    Why at import, and why this module: the engine has to be settled before the
    first ``collect`` anywhere in the package, and ``rwa_calc/__init__.py`` is
    the one module every entry point — API, CLI, UI, batch worker, test —
    imports first.

    An explicit choice wins. If ``POLARS_ENGINE_AFFINITY`` is already set — in
    the shell, or by ``pl.Config.set_engine_affinity(...)`` before this package
    was imported — it is left alone. That is an escape hatch for measurement,
    not a supported configuration: the streaming engine does not preserve row
    order through joins and group-bys, and nothing here is tested on it.

    Polars reads the variable once, when it is imported. A process that
    imported Polars *first* therefore needs the setter, which also reloads the
    value; one that has not yet imported Polars needs only the variable — and
    must not import Polars here, because ``rwa_calc.worker_bootstrap`` relies on
    this module importing nothing heavier than ``os`` and ``sys`` (it sizes the
    Polars thread pool of a batch worker before that worker imports Polars).
    """
    if os.environ.get(POLARS_ENGINE_ENV_VAR):
        return
    os.environ[POLARS_ENGINE_ENV_VAR] = POLARS_ENGINE
    polars = sys.modules.get("polars")
    if polars is not None:
        polars.Config.set_engine_affinity(POLARS_ENGINE)


_select_polars_engine()
