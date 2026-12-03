"""
The Polars engine every materialising collect in the calculator runs on.

Pipeline position:
    Read by ``engine/materialise.py`` (every stage-edge, branch and reporting
    materialisation) and by ``contracts/validation.py`` (the input gate's
    facility undrawn rows). It sits in ``contracts/`` because that is the lowest
    layer both of them may import; ``scripts/arch_check.py`` allows ``engine=``
    in a collect only here and in ``engine/materialise.py``.

Key responsibilities:
- Name the one engine the calculator's materialising collects use: in-memory
- ``collect_in_memory`` / ``collect_all_in_memory``: collect on that engine

Why the engine is named rather than left to Polars: the calculator's stated
execution semantics have always been in-memory edges
(``CalculationConfig.collect_engine``), with spill-to-parquet as the out-of-core
mode. On the supported Polars 1.x the default ``collect()`` engine is already
in-memory, so naming it changes nothing there; from Polars 2.0 the default
(``"auto"``) is the STREAMING engine unless a process-wide affinity says
otherwise, and the pipeline's deep plans (hundreds of joins over frames already
in memory) run several times slower on it — measured on Polars 2.2.0, 10K
counterparties: the hierarchy exit edge 5.7 s streaming against 1.9 s in-memory,
the input gate's facility undrawn rows 3.7 s against 0.8 s. Setting a
process-wide affinity instead would change the engine for the caller's own
queries too.

Why ``pyproject.toml`` holds Polars below 2.0 all the same: the 2.x in-memory
engine DEADLOCKS on the pipeline's plans — no error, no bound. Measured on
Polars 2.1.0 and 2.2.0 (2.0.0 panics outright): the B31 IRB run over
``tests/fixtures`` hangs at the hierarchy exit edge on every run with one, two
or three worker threads (the test suite runs with one), and the input gate's
old findings union hung on half of all runs even with four. Turning off the 2.x
``join_order`` optimisation cleared the first and not the second. Lifting the
cap needs both reproduced and gone first; the streaming engine does not hang,
but it is the slow path above.

Not every collect goes through here. A plan that should run in-memory but does
not is a performance matter, never a numerical one — the engines return the
same frame — so small diagnostic collects stay on the default.

References:
- docs/architecture/pipeline-collect-barriers.md (stage-edge inventory)
- https://docs.pola.rs/api/python/stable/reference/lazyframe/api/polars.LazyFrame.collect.html
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import polars as pl

if TYPE_CHECKING:
    from collections.abc import Sequence

IN_MEMORY_ENGINE: Final = "in-memory"


def collect_in_memory(lf: pl.LazyFrame) -> pl.DataFrame:
    """Collect ``lf`` on the in-memory engine, whatever Polars' default engine is.

    Number-neutral: the result is the frame ``lf.collect()`` returns on any
    engine; only the execution strategy is fixed.
    """
    return lf.collect(engine=IN_MEMORY_ENGINE)


def collect_all_in_memory(lfs: Sequence[pl.LazyFrame]) -> list[pl.DataFrame]:
    """Collect ``lfs`` together on the in-memory engine, sharing common subplans.

    The ``pl.collect_all`` form of :func:`collect_in_memory`: one call, so Polars
    can evaluate a subplan the plans share once, in input order.
    """
    return pl.collect_all(list(lfs), engine=IN_MEMORY_ENGINE)
