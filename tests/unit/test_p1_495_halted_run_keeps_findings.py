"""
P1.495 — a run that halts on a stage crash keeps every finding raised before the halt.

When a stage whose failure policy is ``"immediate"`` raised,
``PipelineOrchestrator.run_with_data`` returned ``create_error_result(pipeline_errors)``:
an error result holding ONLY the ``PIPELINE_<STAGE>`` crash code. It dropped
``RawDataBundle.errors`` (the loader findings and the input-domain gate's) and every
finding that the completed upstream stages had already accumulated. Measured by the
P1.494 premise audit: CRR and Basel 3.1 both lost DQ006 on a crashed run. So the run
that most needs its diagnostics reported none of the data-quality findings that
usually explain the crash.

The contract (CLAUDE.md, Error Handling: errors are accumulated in
``list[CalculationError]`` and propagated, never dropped). The halt result carries
every finding a clean run would have reported from the stages that completed, in the
order a clean run merges them, then the crash:

1. the branch-calculator warnings (BRANCH_ERRORS — a clean run's aggregate stage puts
   them first; an equity-stage crash halts after the calculators completed);
2. the bundle findings (``RawDataBundle.errors``): the loader's, the input-domain
   gate's, then those the reporting-scope and securitisation stages append to the
   bundle they republish;
3. each completed stage's STAGE_ERRORS, in pipeline order;
4. then the ``PIPELINE_<STAGE>`` crash error, last.

Each stage reports its sentinel finding on the channel its PRODUCTION adapter uses
(``STAGE_CHANNEL``), so an implementation that reads the wrong copy of a channel — the
bundle as it was before any stage ran, say — loses a sentinel here as it would lose a
real SEC001 or SCP finding in production.

The result is otherwise empty, as before: the sealed aggregator-exit frame with zero
rows. The halt policies themselves are unchanged
(``tests/unit/test_orchestrator_fold.py::TestRegistry::test_failure_policies_are_pinned``).

Every crash error also records the exception's TYPE as well as its text
(``crash_message``), so an exception whose text alone says nothing is still
diagnosable: ``KeyError('exposure_reference')`` reads ``'exposure_reference'`` on its
own. That holds for the fold, for the two stages that catch their own crashes
(securitisation allocator, equity) and for the loader.

Every ``"immediate"`` stage in the registry is forced to raise in turn, under both
regimes. The stage list is read from ``engine/registry.py`` rather than typed here, so
a stage added later is covered automatically — and must declare its channel in
``STAGE_CHANNEL`` (``test_every_registry_stage_declares_its_error_channel``).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.edges import sealed_edge_of
from rwa_calc.contracts.errors import (
    ERROR_INVALID_COLUMN_VALUE,
    CalculationError,
    optional_file_load_error,
)
from rwa_calc.domain.enums import ErrorCategory, ErrorSeverity
from rwa_calc.engine import pipeline as pipeline_module
from rwa_calc.engine.orchestrator import (
    BRANCH_ERRORS,
    PIPELINE_ERRORS,
    RAW_DATA,
    StageSpec,
    append_stage_errors,
    run_stages,
)
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.engine.registry import PIPELINE_STAGES
from rwa_calc.rulebook import RulepackV0
from tests.fixtures.context import make_context
from tests.integration.conftest import make_counterparty, make_loan, make_raw_data_bundle

if TYPE_CHECKING:
    from collections.abc import Callable

    from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle
    from rwa_calc.contracts.context import PipelineContext


# =============================================================================
# Inputs
# =============================================================================

#: Every stage whose crash halts the run at once with the empty error result.
IMMEDIATE_STAGES: tuple[str, ...] = tuple(
    spec.name for spec in PIPELINE_STAGES if spec.halt == "immediate"
)

#: The channel each registry stage's production adapter reports its findings on.
#: - "bundle": the stage republishes RAW_DATA with its findings appended to
#:   ``RawDataBundle.errors`` (``engine/scope/resolver.py::_with_errors``;
#:   ``engine/stages/securitisation.py``, SEC*).
#: - "stage": ``append_stage_errors`` onto STAGE_ERRORS.
#: - "branch": BRANCH_ERRORS (``engine/stages/calc.py``), merged into the result by
#:   the aggregate stage.
#: - "result": the aggregate stage writes the result bundle itself. No
#:   ``"immediate"`` stage follows it, so it is never a completed stage here.
STAGE_CHANNEL: dict[str, str] = {
    "resolve_scope": "bundle",
    "securitisation_allocator": "bundle",
    "hierarchy_resolver": "stage",
    "ccr_sa_ccr": "stage",
    "sft_fccm": "stage",
    "classifier": "stage",
    "crm_processor": "stage",
    "re_splitter": "stage",
    "calculators": "branch",
    "equity_calculator": "stage",
    "aggregator": "result",
}

CONFIGS: dict[str, Callable[[], CalculationConfig]] = {
    "CRR": lambda: CalculationConfig.crr(reporting_date=date(2026, 6, 30)),
    "B31": lambda: CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30)),
}

#: A finding only the file loader can raise (the gate cannot re-derive it), carried
#: on the bundle exactly as ``engine/loader.py`` attaches it.
LOADER_FINDING = optional_file_load_error(
    relative_path="collateral.parquet",
    field_name="collateral",
    exc=OSError("corrupt parquet footer"),
)

#: The counterparty value the pipeline's own input-domain gate rejects (DQ006).
OUT_OF_DOMAIN_ENTITY_TYPE = "not_an_entity_type"

#: An exception whose text alone does not say what went wrong.
UNDIAGNOSABLE_CRASH = KeyError("exposure_reference")


def _bundle() -> RawDataBundle:
    """A one-loan book carrying a loader finding and an out-of-domain entity_type."""
    bundle = make_raw_data_bundle(
        counterparties=[make_counterparty(entity_type=OUT_OF_DOMAIN_ENTITY_TYPE)],
        loans=[make_loan()],
    )
    return replace(bundle, errors=[*bundle.errors, LOADER_FINDING])


def _is_gate_finding(error: CalculationError) -> bool:
    """The DQ006 the input-domain gate raises for the out-of-domain entity_type."""
    return (
        error.code == ERROR_INVALID_COLUMN_VALUE
        and error.field_name == "entity_type"
        and error.actual_value == OUT_OF_DOMAIN_ENTITY_TYPE
    )


def _stage_sentinel(stage: str) -> CalculationError:
    """A data-quality finding the named stage reports on its production channel."""
    return CalculationError(
        code="TST495",
        message=f"sentinel finding raised by {stage}",
        severity=ErrorSeverity.WARNING,
        category=ErrorCategory.DATA_QUALITY,
        field_name=stage,
    )


# =============================================================================
# Stage wrappers
# =============================================================================


def _reporting(spec: StageSpec) -> StageSpec:
    """The stage, run as normal, then reporting its sentinel on its production channel."""
    channel = STAGE_CHANNEL[spec.name]

    def run(ctx: PipelineContext, rulepack: RulepackV0, run_config: object) -> PipelineContext:
        ctx = spec.fn(ctx, rulepack, run_config)
        sentinel = _stage_sentinel(spec.name)
        if channel == "bundle":
            data = ctx.get(RAW_DATA)
            return ctx.put(RAW_DATA, replace(data, errors=[*data.errors, sentinel]))
        if channel == "branch":
            return ctx.put(BRANCH_ERRORS, (*ctx.get_or(BRANCH_ERRORS, ()), sentinel))
        if channel == "stage":
            return append_stage_errors(ctx, sentinel)
        raise ValueError(f"{spec.name} reports on {channel!r}, which this test cannot model")

    return replace(spec, fn=run)


def _raising(spec: StageSpec) -> StageSpec:
    """The stage, replaced by one that crashes."""

    def run(ctx: PipelineContext, rulepack: RulepackV0, run_config: object) -> PipelineContext:
        raise RuntimeError(f"forced crash in {spec.name}")

    return replace(spec, fn=run)


def _stages_crashing_at(stage: str) -> tuple[StageSpec, ...]:
    """The registry with every stage before ``stage`` reporting, and ``stage`` raising."""
    crash_at = next(i for i, spec in enumerate(PIPELINE_STAGES) if spec.name == stage)
    return (
        *(_reporting(spec) for spec in PIPELINE_STAGES[:crash_at]),
        _raising(PIPELINE_STAGES[crash_at]),
        *PIPELINE_STAGES[crash_at + 1 :],
    )


def _completed_sentinels(stage: str, channel: str) -> list[CalculationError]:
    """The sentinels of the stages that completed before ``stage``, on one channel."""
    names = [spec.name for spec in PIPELINE_STAGES]
    completed = names[: names.index(stage)]
    return [_stage_sentinel(name) for name in completed if STAGE_CHANNEL[name] == channel]


def _expected_findings(stage: str, gate_finding: CalculationError) -> list[CalculationError]:
    """Every finding the halt must keep, in clean-run merge order (before the crash)."""
    return [
        *_completed_sentinels(stage, "branch"),
        LOADER_FINDING,
        gate_finding,
        *_completed_sentinels(stage, "bundle"),
        *_completed_sentinels(stage, "stage"),
    ]


# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture(
    scope="module",
    params=[(regime, stage) for regime in CONFIGS for stage in IMMEDIATE_STAGES],
    ids=lambda p: f"{p[0]}-{p[1]}",
)
def halted(request: pytest.FixtureRequest) -> tuple[str, AggregatedResultBundle]:
    """(crashing stage, result) for one regime with one immediate-halt stage forced to raise."""
    regime, stage = request.param
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pipeline_module, "PIPELINE_STAGES", _stages_crashing_at(stage))
        result = PipelineOrchestrator().run_with_data(_bundle(), CONFIGS[regime]())
    return stage, result


# =============================================================================
# Tests
# =============================================================================


def test_every_registry_stage_declares_its_error_channel():
    # Arrange
    registered = [spec.name for spec in PIPELINE_STAGES]

    # Act
    undeclared = [name for name in registered if name not in STAGE_CHANNEL]
    stale = [name for name in STAGE_CHANNEL if name not in registered]

    # Assert
    assert (undeclared, stale) == ([], []), (
        "STAGE_CHANNEL must name the error channel of exactly the registered stages"
    )


class TestHaltedRunKeepsFindings:
    """An immediate halt returns every finding accumulated before it, then the crash."""

    def test_halted_run_keeps_the_loader_and_input_gate_findings(self, halted):
        # Arrange
        stage, result = halted

        # Act
        gate_findings = [e for e in result.errors if _is_gate_finding(e)]

        # Assert
        assert LOADER_FINDING in result.errors, (
            f"{stage} crashed and the loader's DQ007 was dropped: {[e.code for e in result.errors]}"
        )
        assert len(gate_findings) == 1, (
            f"{stage} crashed and the input-domain gate's DQ006 was dropped: "
            f"{[e.code for e in result.errors]}"
        )

    def test_halted_run_keeps_each_completed_stage_findings_in_merge_order(self, halted):
        # Arrange
        stage, result = halted
        expected = [
            *_completed_sentinels(stage, "branch"),
            *_completed_sentinels(stage, "bundle"),
            *_completed_sentinels(stage, "stage"),
        ]

        # Act
        reported = [e for e in result.errors if e.code == "TST495"]

        # Assert
        assert reported == expected

    def test_crash_error_comes_last_after_every_finding_in_clean_run_order(self, halted):
        # Arrange
        stage, result = halted
        crash_code = f"PIPELINE_{stage.upper()}"
        gate_finding = next(e for e in result.errors if _is_gate_finding(e))

        # Act
        positions = [result.errors.index(e) for e in _expected_findings(stage, gate_finding)]

        # Assert
        assert positions == sorted(positions)
        assert [e.code for e in result.errors].count(crash_code) == 1
        assert result.errors[-1].code == crash_code
        assert "forced crash in" in result.errors[-1].message

    def test_halted_result_is_otherwise_empty(self, halted):
        # Arrange
        _, result = halted

        # Act
        frame = result.results.collect()

        # Assert
        assert sealed_edge_of(result.results) == "aggregator_exit"
        assert frame.height == 0


class _CrashingSecuritisationAllocator:
    """A securitisation allocator that fails the way an unexpected engine defect does."""

    def allocate(self, data, config):
        raise UNDIAGNOSABLE_CRASH


class _CrashingEquityCalculator:
    """An equity calculator that fails the way an unexpected engine defect does."""

    def get_equity_result_bundle(self, data, config, *, pack=None):
        raise UNDIAGNOSABLE_CRASH


class _CrashingLoader:
    """A loader that fails the way an unexpected I/O defect does."""

    def load(self):
        raise UNDIAGNOSABLE_CRASH


class TestCrashErrorIsDiagnosable:
    """Every crash site keeps the exception's type and text in the crash error."""

    @pytest.mark.parametrize("regime", list(CONFIGS))
    def test_fold_crash_error_names_the_exception_type_and_text(self, regime):
        # Arrange
        config = CONFIGS[regime]()

        def missing_column(ctx, rulepack, run_config):
            raise UNDIAGNOSABLE_CRASH

        stages = (StageSpec("classifier", missing_column, error_type="classification_error"),)

        # Act
        out = run_stages(make_context(), RulepackV0.from_config(config), config, stages)

        # Assert
        (error,) = out.get(PIPELINE_ERRORS)
        assert error.message == "KeyError: 'exposure_reference'"

    @pytest.mark.parametrize("regime", list(CONFIGS))
    @pytest.mark.parametrize(
        ("component", "crashing", "code", "expected_message"),
        [
            (
                "securitisation_allocator",
                _CrashingSecuritisationAllocator,
                "PIPELINE_SECURITISATION_ALLOCATOR",
                "[securitisation_allocator] allocation_error: KeyError: 'exposure_reference'",
            ),
            (
                "equity_calculator",
                _CrashingEquityCalculator,
                "PIPELINE_EQUITY_CALCULATOR",
                "[equity_calculator] equity_calculation_error: KeyError: 'exposure_reference'",
            ),
        ],
        ids=["securitisation_allocator", "equity_calculator"],
    )
    def test_self_caught_stage_crash_names_the_exception_type_and_text(
        self, regime, component, crashing, code, expected_message
    ):
        # Arrange
        orchestrator = PipelineOrchestrator(**{component: crashing()})

        # Act
        result = orchestrator.run_with_data(_bundle(), CONFIGS[regime]())

        # Assert
        messages = [e.message for e in result.errors if e.code == code]
        assert messages == [expected_message]

    @pytest.mark.parametrize("regime", list(CONFIGS))
    def test_loader_crash_names_the_exception_type_and_text(self, regime):
        # Arrange
        orchestrator = PipelineOrchestrator(loader=_CrashingLoader())

        # Act
        result = orchestrator.run(CONFIGS[regime]())

        # Assert
        assert [(e.code, e.message) for e in result.errors] == [
            ("PIPELINE_LOADER", "[loader] load_error: KeyError: 'exposure_reference'")
        ]
