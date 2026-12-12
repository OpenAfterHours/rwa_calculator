"""Differential checks for the optional native collateral allocator."""

from __future__ import annotations

import random
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from rwa_calc.engine.crm import link_allocation as links

if TYPE_CHECKING:
    from _pytest.monkeypatch import MonkeyPatch


def test_small_allocations_use_the_python_reference() -> None:
    assert links._fill_kernel(3) is links._residual_fill


def test_missing_extension_keeps_the_python_path(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "rwa_calc_native", None)
    assert links._fill_kernel(250_000) is links._residual_fill


def test_extension_matches_reference_on_interdependent_links() -> None:
    native = pytest.importorskip("rwa_calc_native")
    size = 25_000
    run = links._fill_kernel(size)
    assert run is native.residual_fill
    rng = random.Random(241)
    args = (
        [rng.choice([None, f"cash-£-{i % 991}"]) for i in range(size)],
        [rng.choice(["loan", "facility", None]) for _ in range(size)],
        [rng.choice([None, f"key-{i % 1597}"]) for i in range(size)],
        [rng.choice([None, 7.5, 27.0, 0.0, 1e-9]) for _ in range(size)],
        [rng.choice([1e-10, 3.7, 4.5, 55.0]) for _ in range(size)],
        [rng.choice([1e-9, 1e-10, 0.0, 0.1, 0.3, 5.1]) for _ in range(size)],
    )
    assert run(*args) == links._residual_fill(*args)
    with pytest.raises(ValueError, match="length"):
        run(*args[:-1], [])


@pytest.mark.parametrize(
    "module", [object(), SimpleNamespace(ALLOCATION_API=1, residual_fill=None)]
)
def test_invalid_native_api_is_visible(monkeypatch: MonkeyPatch, module: object) -> None:
    monkeypatch.setitem(sys.modules, "rwa_calc_native", module)
    with pytest.raises(ImportError, match="incompatible"):
        links._fill_kernel(250_000)
