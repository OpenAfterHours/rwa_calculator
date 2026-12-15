"""
Fold orchestrator for the RWA pipeline (migration Phase 4).

Pipeline position:
    PipelineOrchestrator (engine/pipeline.py facade) -> run_stages over the
    literal stage registry (engine/registry.py) -> stage adapter modules
    (engine/stages/*)

Key responsibilities:
- ``run_stages``: a pure fold — thread one immutable ``PipelineContext``
  through the registered stages, wrapping each in ``stage_timer`` and
  applying the stage's declared failure policy. No domain logic lives here.
- ``StageSpec`` / ``StageFn``: the final uniform stage shape,
  ``Stage(ctx, rulepack, run_config) -> PipelineContext``.
- Artifact keys for every cross-stage handoff (the typed replacement for
  the orchestrator's former ``self._*`` scratch attributes).
- ``StageComponents`` / ``build_components``: adapter-era dependency wiring
  for today's class-shaped stages. Components are built per run — never
  cached across runs — so the historical stale-``CRMProcessor`` failure
  mode (framework switch on a reused orchestrator) is unrepresentable.
- The error channels: ``STAGE_ERRORS`` carries stage data-quality
  ``CalculationError``s verbatim (original code/severity/category/context
  preserved — the unified channel, P2.21); ``PipelineError`` +
  ``convert_pipeline_error`` record stage CRASHES only, as
  ``PIPELINE_<STAGE>`` codes (a crash has no original code).

References:
- CRR Art. 92: Own funds requirements (the 8% multiplier the pipeline serves)
- CRR Art. 107: Approaches to credit risk (selects SA vs IRB stage wiring)
- docs/plans/target-architecture-migration.md (Phase 4 — uniform stage model)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.contracts.context import ArtifactKey, PipelineContext
from rwa_calc.observability import stage_timer

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    import polars as pl

    from rwa_calc.contracts.bundles import (
        ClassifiedExposuresBundle,
        CRMAdjustedBundle,
        EquityResultBundle,
        RawCCRBundle,
        RawDataBundle,
        ResolvedHierarchyBundle,
    )
    from rwa_calc.contracts.config import CalculationConfig, RunConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.contracts.protocols import (
        ClassifierProtocol,
        CRMProcessorProtocol,
        EquityCalculatorProtocol,
        HierarchyResolverProtocol,
        IRBCalculatorProtocol,
        OutputAggregatorProtocol,
        RealEstateSplitterProtocol,
        SACalculatorProtocol,
        SecuritisationAllocatorProtocol,
        SlottingCalculatorProtocol,
    )
    from rwa_calc.rulebook import RulepackV0

    # An optional, run-local dispatch around just the SA-CCR exposure kernel.
    # The adapter and every upstream/downstream control still run normally.
    type CCRPricing = Callable[[RawCCRBundle, Callable[[RawCCRBundle], pl.LazyFrame]], pl.LazyFrame]

logger = logging.getLogger(__name__)


# =============================================================================
# Error types (the stage-CRASH channel — PIPELINE_<STAGE> codes)
# =============================================================================


@dataclass
class PipelineError:
    """A stage crash (unexpected exception) during pipeline execution.

    Crash-only since the error-channel unification slice (P2.21): stage
    data-quality ``CalculationError``s travel the STAGE_ERRORS channel
    verbatim and are never converted into this type.
    """

    stage: str
    error_type: str
    message: str
    context: dict = field(default_factory=dict)


def crash_message(exc: BaseException) -> str:
    """The ``PipelineError.message`` recorded for a crash: the exception's type, then its text.

    The traceback is not kept, and ``str(exc)`` alone is empty or a bare key
    for several exception types (``KeyError('exposure_reference')`` reads
    ``'exposure_reference'``), which would leave the cause undiagnosable. So
    every crash site — the fold, the stages that catch their own crashes
    (securitisation allocator, equity) and the loader — records
    ``"KeyError: 'exposure_reference'"`` instead (P1.495).
    """
    return f"{type(exc).__name__}: {exc}"


def convert_pipeline_error(error: PipelineError) -> CalculationError:
    """Convert a stage-crash PipelineError to the standard error format.

    Crashes have no original code, so the ``PIPELINE_<STAGE>`` code is
    minted here. Real data-quality CalculationErrors never pass through
    this function — they reach the result verbatim via STAGE_ERRORS.
    """
    from rwa_calc.contracts.errors import CalculationError, ErrorCategory, ErrorSeverity

    return CalculationError(
        code=f"PIPELINE_{error.stage.upper()}",
        message=f"[{error.stage}] {error.error_type}: {error.message}",
        severity=ErrorSeverity.ERROR,
        category=ErrorCategory.CALCULATION,
    )


def create_error_result(errors: Sequence[PipelineError]) -> AggregatedResultBundle:
    """Create the error result returned when the pipeline halts.

    The empty results frame comes from the aggregator-exit contract so the
    error bundle satisfies the same sealed-field registration as a
    successful run (schema-complete, zero rows).
    """
    from rwa_calc.contracts.edges import AGGREGATOR_EXIT_EDGE

    return AggregatedResultBundle(
        results=AGGREGATOR_EXIT_EDGE.empty_frame(),
        errors=[convert_pipeline_error(e) for e in errors],
    )


# =============================================================================
# Artifact keys — the typed cross-stage handoffs
# =============================================================================

# Whole-bundle artifacts (adapter-era grain: stages still exchange Phase 3
# sealed bundles; later slices decompose these into per-frame keys as each
# stage converts to the uniform anatomy).
RAW_DATA: ArtifactKey[RawDataBundle] = ArtifactKey("raw_data")
CCR_PRICING: ArtifactKey[CCRPricing | None] = ArtifactKey("ccr_pricing")
RESOLVED_HIERARCHY: ArtifactKey[ResolvedHierarchyBundle] = ArtifactKey("resolved_hierarchy")
CLASSIFIED: ArtifactKey[ClassifiedExposuresBundle] = ArtifactKey("classified")
CRM_ADJUSTED: ArtifactKey[CRMAdjustedBundle] = ArtifactKey("crm_adjusted")
EQUITY_RESULT: ArtifactKey[EquityResultBundle | None] = ArtifactKey("equity_result")
RESULT: ArtifactKey[AggregatedResultBundle] = ArtifactKey("result")

# Side artifacts (formerly orchestrator ``self._*`` scratch).
SECURITISATION_RESOLVED: ArtifactKey[pl.LazyFrame | None] = ArtifactKey("securitisation_resolved")

# Group-wide obligor aggregates of a solo / sub-consolidated run (CRR Art. 123(c)
# / 501(1); PS1/26 Art. 123/123A/147(5)). Absent on an unscoped run and None when
# the run already covers the whole reporting group, so those runs are unchanged.
# - GROUP_POPULATION: the whole reporting group's raw bundle (scope stage).
# - GROUP_OBLIGOR_INCREMENTS: per obligor-group key, what the rest of the group
#   adds to the retail-threshold aggregate and to the Art. 501 E* (hierarchy
#   stage; the E* half is read by the calculators stage).
GROUP_POPULATION: ArtifactKey[RawDataBundle | None] = ArtifactKey("group_population")
GROUP_OBLIGOR_INCREMENTS: ArtifactKey[pl.LazyFrame | None] = ArtifactKey("group_obligor_increments")

# Eager branch results (branch-edge branded DataFrames from the shared
# calculator collect).
SA_RESULTS: ArtifactKey[pl.DataFrame] = ArtifactKey("sa_results")
IRB_RESULTS: ArtifactKey[pl.DataFrame] = ArtifactKey("irb_results")
SLOTTING_RESULTS: ArtifactKey[pl.DataFrame] = ArtifactKey("slotting_results")

# The final reader owns the lifetime of each intermediate. Keep RAW_DATA and
# all finding channels for the facade's successful and halted error merges.
RELEASE_AFTER_HIERARCHY = (GROUP_POPULATION, SECURITISATION_RESOLVED)
RELEASE_AFTER_CLASSIFICATION = (RESOLVED_HIERARCHY,)
RELEASE_AFTER_CRM = (CLASSIFIED,)
RELEASE_AFTER_CALCULATORS = (GROUP_OBLIGOR_INCREMENTS,)
RELEASE_AFTER_AGGREGATION = (CRM_ADJUSTED, SA_RESULTS, IRB_RESULTS, SLOTTING_RESULTS, EQUITY_RESULT)

# Error channels, merged in a fixed order by the facade:
# - STAGE_ERRORS: stage data-quality CalculationErrors, verbatim — original
#   code/severity/category and all reference fields preserved (the unified
#   channel, P2.21).
# - PIPELINE_ERRORS: stage crashes only (converted to PIPELINE_<STAGE>).
# - BRANCH_ERRORS: calculator-branch warnings, merged by the aggregate
#   stage ahead of the facade merge (original codes).
PIPELINE_ERRORS: ArtifactKey[tuple[PipelineError, ...]] = ArtifactKey("pipeline_errors")
STAGE_ERRORS: ArtifactKey[tuple[CalculationError, ...]] = ArtifactKey("stage_errors")
BRANCH_ERRORS: ArtifactKey[tuple[CalculationError, ...]] = ArtifactKey("branch_errors")

# Set by the fold when a stage raised; value is the failed StageSpec's halt
# policy ("immediate" | "merged"). Absent on a clean run.
HALTED: ArtifactKey[str] = ArtifactKey("halted")


# =============================================================================
# Stage shape — the final signature (Phase 4 freeze)
# =============================================================================

if TYPE_CHECKING:
    StageFn = Callable[[PipelineContext, "RulepackV0", "RunConfig"], PipelineContext]


@dataclass(frozen=True)
class StageSpec:
    """One registered pipeline stage.

    Attributes:
        name: ``stage_timer`` label (pinned by the observability tests).
        fn: the stage function — ``Stage(ctx, rulepack, run_config)``.
        error_type: ``PipelineError.error_type`` recorded when ``fn`` raises.
        release: Artifacts whose last consumer is this stage in the production fold.
        halt: failure policy when ``fn`` raises. ``"immediate"`` — the run
            returns the empty error result at once, carrying the findings
            the completed stages accumulated (BRANCH_ERRORS, bundle, then
            STAGE_ERRORS — the clean-run merge order) and then the crash
            error (P1.495); ``"merged"`` — the
            error result still flows through the facade's full error merge
            (branch channel included). Which stages take which policy is a
            verbatim port of the pre-fold per-stage behaviour.
    """

    name: str
    fn: StageFn
    error_type: str
    halt: Literal["immediate", "merged"] = "immediate"
    release: tuple[ArtifactKey[Any], ...] = ()


def run_stages(
    ctx: PipelineContext,
    rulepack: RulepackV0,
    run_config: RunConfig,
    stages: Sequence[StageSpec],
    *,
    release_intermediates: bool = False,
) -> PipelineContext:
    """Fold the context through the registered stages.

    Each stage runs under its own ``stage_timer``. A raising stage appends
    a ``PipelineError`` to the PIPELINE_ERRORS channel, marks the context
    HALTED with the stage's halt policy, and stops the fold — the facade
    owns turning a halted context into the error result. Stages whose
    failure policy is "swallow and continue" (securitisation allocator,
    equity) implement it inside their own stage body.

    The crash error's message names the exception's type as well as its
    text (``crash_message``), so the cause stays diagnosable (P1.495).

    The pipeline facade opts into last-use release. Callers inspecting a stage
    prefix retain all its artifacts by default. Never discard findings on a halt.
    """
    for spec in stages:
        try:
            with stage_timer(logger, spec.name):
                ctx = spec.fn(ctx, rulepack, run_config)
                if release_intermediates and spec.release:
                    ctx = ctx.without(spec.release)
        except Exception as exc:  # noqa: BLE001 — per-stage failure policy, never silent
            ctx = append_pipeline_error(
                ctx,
                PipelineError(
                    stage=spec.name, error_type=spec.error_type, message=crash_message(exc)
                ),
            )
            return ctx.put(HALTED, spec.halt)
    return ctx


def append_pipeline_error(ctx: PipelineContext, error: PipelineError) -> PipelineContext:
    """Append one stage-crash PipelineError to the PIPELINE_ERRORS channel."""
    return ctx.put(PIPELINE_ERRORS, (*ctx.get_or(PIPELINE_ERRORS, ()), error))


def append_stage_errors(ctx: PipelineContext, *errors: CalculationError) -> PipelineContext:
    """Append stage data-quality CalculationErrors to STAGE_ERRORS, verbatim.

    The unified error channel (error-channel slice, P2.21): bundle-attached
    errors keep their original code, severity, category, and every reference
    field all the way to ``AggregatedResultBundle.errors`` — they are never
    rewritten to ``PIPELINE_<STAGE>`` codes.
    """
    if not errors:
        return ctx
    return ctx.put(STAGE_ERRORS, (*ctx.get_or(STAGE_ERRORS, ()), *errors))


# =============================================================================
# Adapter-era component wiring
# =============================================================================


@dataclass(frozen=True)
class StageComponents:
    """The class-shaped stage implementations the adapters invoke.

    Originally adapter-era scaffolding, on the plan that each stage would
    convert to the uniform function-module anatomy and delete its slot, and
    the dataclass would go with the last class-shaped stage.

    FROZEN 2026-08-29, deliberately, and the reason is not "not got round to
    it". This dataclass is also the **test injection seam**: ``build_components``
    takes a per-component override for every slot, and that is how
    ``tests/fixtures/context.py::…`` seeds a ``PipelineContext`` with a mocked
    stage, and how ``tests/unit/test_pipeline.py`` pins the override mechanism
    itself. Deleting the dataclass does not simplify the engine — it moves the
    seam somewhere else and rewrites every test that mocks a stage, for no
    change in behaviour.

    So the ten slots are not debt awaiting demolition; they are the injection
    points, and a slot leaves only when its stage stops being mockable in its
    own right. Anyone shrinking this needs a replacement seam FIRST.

    See docs/plans/architecture-review-2026-08-29.md item S2, which measured
    the alternative and recorded this as the deliberate outcome.
    """

    securitisation_allocator: SecuritisationAllocatorProtocol
    hierarchy_resolver: HierarchyResolverProtocol
    classifier: ClassifierProtocol
    crm_processor: CRMProcessorProtocol
    re_splitter: RealEstateSplitterProtocol
    sa_calculator: SACalculatorProtocol
    irb_calculator: IRBCalculatorProtocol
    slotting_calculator: SlottingCalculatorProtocol
    equity_calculator: EquityCalculatorProtocol
    output_aggregator: OutputAggregatorProtocol


COMPONENTS: ArtifactKey[StageComponents] = ArtifactKey("components")


def build_components(
    config: CalculationConfig,
    *,
    securitisation_allocator: SecuritisationAllocatorProtocol | None = None,
    hierarchy_resolver: HierarchyResolverProtocol | None = None,
    classifier: ClassifierProtocol | None = None,
    crm_processor: CRMProcessorProtocol | None = None,
    re_splitter: RealEstateSplitterProtocol | None = None,
    sa_calculator: SACalculatorProtocol | None = None,
    irb_calculator: IRBCalculatorProtocol | None = None,
    slotting_calculator: SlottingCalculatorProtocol | None = None,
    equity_calculator: EquityCalculatorProtocol | None = None,
    output_aggregator: OutputAggregatorProtocol | None = None,
) -> StageComponents:
    """Build per-run stage components, honouring injected overrides.

    Defaults are constructed fresh every run. ``CRMProcessor`` no longer carries
    constructor regime-state: it reads the framework per-method from the
    *effective* config (post FX-rate sync) each entry point already receives, so
    a single instance is framework-correct under either regime. The per-run
    rebuild still isolates frameworks for any component that does cache state.
    """
    from rwa_calc.engine.aggregator import OutputAggregator
    from rwa_calc.engine.classify import ExposureClassifier
    from rwa_calc.engine.crm.processor import CRMProcessor
    from rwa_calc.engine.equity.calculator import EquityCalculator
    from rwa_calc.engine.hierarchy import HierarchyResolver
    from rwa_calc.engine.irb.calculator import IRBCalculator
    from rwa_calc.engine.re_split import RealEstateSplitter
    from rwa_calc.engine.sa.calculator import SACalculator
    from rwa_calc.engine.securitisation.allocator import SecuritisationAllocator
    from rwa_calc.engine.slotting.calculator import SlottingCalculator

    return StageComponents(
        securitisation_allocator=securitisation_allocator or SecuritisationAllocator(),
        hierarchy_resolver=hierarchy_resolver or HierarchyResolver(),
        classifier=classifier or ExposureClassifier(),
        crm_processor=crm_processor or CRMProcessor(),
        re_splitter=re_splitter or RealEstateSplitter(),
        sa_calculator=sa_calculator or SACalculator(),
        irb_calculator=irb_calculator or IRBCalculator(),
        slotting_calculator=slotting_calculator or SlottingCalculator(),
        equity_calculator=equity_calculator or EquityCalculator(),
        output_aggregator=output_aggregator or OutputAggregator(),
    )
