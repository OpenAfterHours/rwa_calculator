"""Optional Polars expressions for hierarchy windows and collateral allocation.

The wheel is built separately against a specific Polars plugin ABI. Absence
or another Polars version keeps the reference expressions. An installed,
broken wheel must be visible to the operator.

References:
    CRR Art. 4 (connected clients) and CRR Art. 230-231 (collateral allocation).
    These helpers handle execution only. The callers supply all business rules.
"""

from __future__ import annotations

import logging
from functools import cache
from importlib import import_module
from pathlib import Path

import polars as pl
from polars.plugins import register_plugin_function

logger = logging.getLogger(__name__)


@cache
def plugin_library() -> Path | None:
    """Resolve only the installed package, never a build or working directory."""
    if pl.__version__ != "2.2.0":
        logger.debug("Using reference kernels for Polars %s", pl.__version__)
        return None
    try:
        wheel = import_module("rwa_calc_polars")
    except ModuleNotFoundError as exc:
        if exc.name != "rwa_calc_polars":
            raise
        return None
    if getattr(wheel, "PLUGIN_API", None) != 1:
        raise ImportError("Incompatible rwa_calc_polars plugin API")
    path = Path(wheel.LIBRARY)
    if not path.is_absolute() or not path.is_file():
        raise ImportError("Missing rwa_calc_polars native library")
    return path


def ordered_window(library: Path, key: str, amount: pl.Expr) -> pl.Expr:
    """Sort and sum one Float64 measure per key and broadcast in original order."""
    return register_plugin_function(
        plugin_path=library,
        function_name="ordered_window",
        args=[pl.col(key), amount],
        is_elementwise=False,
        use_abs_path=True,
    )


def residual_fill(library: Path) -> pl.Expr:
    """Allocate across the complete, globally sorted set of competing claims."""
    return register_plugin_function(
        plugin_path=library,
        function_name="residual_fill",
        args=[
            pl.col("collateral_reference"),
            pl.col("beneficiary_type"),
            pl.col("beneficiary_reference"),
            pl.col("_value"),
            pl.col("_demand"),
            pl.col("_demand_eff"),
        ],
        is_elementwise=False,
        use_abs_path=True,
    ).alias("_slice")
