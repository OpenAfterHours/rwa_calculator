"""Lossless JSON values for the effective configuration recorded at run exit."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig


def _value(value: object) -> object:
    if isinstance(value, Enum):
        return _value(value.value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal | Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(_value(k)): _value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_value(v) for v in value]
    if isinstance(value, set | frozenset):
        return sorted((_value(v) for v in value), key=str)
    if value is None or isinstance(value, str | bool | int | float):
        return value
    raise TypeError(f"Unsupported configuration value {type(value).__name__}")


def effective_config(config: CalculationConfig) -> dict[str, object]:
    """Include resolved defaults and dated schedules after configuration synchronisation."""
    return {name: _value(value) for name, value in asdict(config).items()}
