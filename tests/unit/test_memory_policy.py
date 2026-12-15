"""Intermediate lifetimes and identical figures under the two reporting read policies."""

from __future__ import annotations

from dataclasses import fields
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.context import ArtifactKey, PipelineContext
from rwa_calc.engine.orchestrator import StageSpec, run_stages
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep import generator as corep
from rwa_calc.reporting.pillar3 import generator as pillar
from rwa_calc.rulebook import RulepackV0
from tests.fixtures.reporting_portfolio import build_reporting_bundle

if TYPE_CHECKING:
    from pathlib import Path


def test_last_use_release_is_immutable_and_optional() -> None:
    key: ArtifactKey[int] = ArtifactKey("short_lived")
    config = CalculationConfig.basel_3_1(reporting_date=date(2027, 3, 31))
    ctx = PipelineContext.empty().put(key, 5)
    seen = []

    def reader(ctx, rulepack, run_config):
        seen.append(ctx.has(key))
        return ctx

    stages = [StageSpec("first", reader, "test", release=(key,)), StageSpec("last", reader, "test")]
    args = (ctx, RulepackV0.from_config(config), config, stages)
    assert run_stages(*args, release_intermediates=True).has(key) is False
    assert seen == [True, False]
    assert run_stages(*args).get(key) == 5
    assert ctx.get(key) == 5


def _same(left, right):
    if isinstance(left, pl.DataFrame):
        assert_frame_equal(left, right)
    elif isinstance(left, dict):
        assert left.keys() == right.keys()
        for key in left:
            _same(left[key], right[key])
    else:
        assert left == right


@pytest.mark.parametrize("module", [corep, pillar])
def test_low_memory_reports_match_every_sheet(tmp_path: Path, monkeypatch, module) -> None:
    config = CalculationConfig.basel_3_1(reporting_date=date(2027, 3, 31))
    result = PipelineOrchestrator().run_with_data(build_reporting_bundle(), config)
    frame = result.results.collect()
    assert frame.height > 0
    path = tmp_path / "results.parquet"
    frame.write_parquet(path)
    generator = corep.COREPGenerator() if module is corep else pillar.Pillar3Generator()
    source = pl.scan_parquet(path)
    normal = generator.generate_from_lazyframe(source, framework="BASEL_3_1")

    def unexpected(lf):
        pytest.fail("eager materialisation at the reporting boundary")

    monkeypatch.setattr(module, "materialise_results", unexpected)
    reduced = generator.generate_from_lazyframe(source, framework="BASEL_3_1", low_memory=True)
    for field in fields(normal):
        _same(getattr(normal, field.name), getattr(reduced, field.name))
