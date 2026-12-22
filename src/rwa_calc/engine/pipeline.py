"""
Pipeline Orchestrator facade for the RWA Calculator.

Orchestrates the complete RWA calculation pipeline by folding a
PipelineContext through the literal stage registry:
    Loader -> securitisation -> hierarchy -> CCR -> classifier -> CRM
        -> RE-split -> calculators -> equity -> aggregation

Pipeline position:
    Entry point for full pipeline execution. The stage fold itself lives in
    ``engine/orchestrator.py``; the ordered stage list in
    ``engine/registry.py``; per-stage adapters in ``engine/stages/``.

Key responsibilities:
- Run lifecycle: run_id binding, edge capture, stage timing surface,
  audit-artifact persistence — wrapped around the pure stage fold.
- EUR/GBP FX-rate sync: finalise the effective config (CRR-only) BEFORE
  components and the rulepack are built, so the fold sees one immutable
  config per run.
- Per-run component construction (injected overrides honoured) and the
  Rulepack-v0 build.
- Error-channel merge (unified, P2.21): loader/securitisation bundle
  errors, then stage data-quality errors (STAGE_ERRORS — original
  codes/severity/category preserved verbatim), then converted stage-crash
  PIPELINE_* errors; branch-calculator warnings are already on
  ``result.errors`` from the aggregate stage. A run halted by a stage
  crash whose policy is "immediate" (every stage before the calculators,
  and equity) returns an empty result that still carries every finding
  the completed stages accumulated — branch warnings, then bundle, then
  stage findings, the clean-run order — with the crash error last
  (P1.495).

Usage:
    from rwa_calc.engine.pipeline import create_pipeline

    pipeline = create_pipeline()
    result = pipeline.run(config)

    # Or with pre-loaded data:
    result = pipeline.run_with_data(raw_data, config)

References:
- CRR Art. 92: Own funds requirements (the 8% multiplier the pipeline serves)
- CRR Art. 107: Approaches to credit risk (selects SA vs IRB stage wiring)
- CRR Art. 110: Treatment of credit risk adjustments (provision accumulation)
- PRA PS1/26 (Basel 3.1): Output floor wiring (CRR Art. 92(3a)) and revised
  SA/IRB stage order effective 1 Jan 2027
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from rwa_calc.contracts.context import PipelineContext
from rwa_calc.contracts.input_spelling import normalise_input_spelling
from rwa_calc.contracts.reporting_intake import ReportingInputCheck, prepare_reporting_inputs
from rwa_calc.contracts.validation import (
    scrub_non_finite_values,
    validate_aggregated_bundle,
    validate_branch_reasons,
    validate_bundle_values,
)
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.aggregator import rekey_candidate_errors
from rwa_calc.engine.fx_rate_sync import extract_eur_gbp_rate
from rwa_calc.engine.materialise import (
    begin_edge_capture,
    current_edge_events,
    end_edge_capture,
    materialise_raw_inputs,
)
from rwa_calc.engine.orchestrator import (
    BRANCH_ERRORS,
    CCR_PRICING,
    COMPONENTS,
    HALTED,
    PIPELINE_ERRORS,
    RAW_DATA,
    RESULT,
    SECURITISATION_RESOLVED,
    STAGE_ERRORS,
    PipelineError,
    build_components,
    convert_pipeline_error,
    crash_message,
    create_error_result,
    run_stages,
)
from rwa_calc.engine.registry import PIPELINE_STAGES
from rwa_calc.observability import clear_run_id, new_run_id, stage_timer
from rwa_calc.rulebook import RulepackV0
from rwa_calc.rulebook.audit import serialize_pack

if TYPE_CHECKING:
    import polars as pl

    from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.contracts.protocols import (
        ClassifierProtocol,
        CRMProcessorProtocol,
        EquityCalculatorProtocol,
        HierarchyResolverProtocol,
        IRBCalculatorProtocol,
        LoaderProtocol,
        OutputAggregatorProtocol,
        RealEstateSplitterProtocol,
        SACalculatorProtocol,
        SecuritisationAllocatorProtocol,
        SlottingCalculatorProtocol,
    )
    from rwa_calc.engine.orchestrator import CCRPricing

logger = logging.getLogger(__name__)

__all__ = [
    "PipelineError",
    "PipelineOrchestrator",
    "create_pipeline",
    "create_test_pipeline",
]


# =============================================================================
# Pipeline Orchestrator Facade
# =============================================================================


class PipelineOrchestrator:
    """
    Orchestrate the complete RWA calculation pipeline.

    Implements PipelineProtocol over the Phase 4 fold orchestrator: the
    stage sequence is the literal ``engine/registry.PIPELINE_STAGES`` list,
    folded by ``engine/orchestrator.run_stages``. This facade owns the run
    lifecycle (run_id, edge capture, FX-rate sync, error merge, audit
    persistence) and the per-run component wiring.

    Components can be injected for testing or customisation; defaults are
    built fresh every run from the effective config (never cached across
    runs — a framework switch on a reused orchestrator gets framework-fresh
    components).

    Usage:
        orchestrator = PipelineOrchestrator(loader=ParquetLoader(base_path))
        result = orchestrator.run(config)
    """

    def __init__(
        self,
        loader: LoaderProtocol | None = None,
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
    ) -> None:
        """
        Initialize the pipeline facade.

        Args:
            loader: Data loader (optional - required for run())
            securitisation_allocator: Securitisation pool allocator
            hierarchy_resolver: Hierarchy resolver
            classifier: Exposure classifier
            crm_processor: CRM processor
            re_splitter: Real estate loan-splitter (CRR Art. 125/126,
                B3.1 Art. 124F/H)
            sa_calculator: SA calculator
            irb_calculator: IRB calculator
            slotting_calculator: Slotting calculator
            equity_calculator: Equity calculator
            output_aggregator: Output aggregator
        """
        self._loader = loader
        self._securitisation_allocator = securitisation_allocator
        self._hierarchy_resolver = hierarchy_resolver
        self._classifier = classifier
        self._crm_processor = crm_processor
        self._re_splitter = re_splitter
        self._sa_calculator = sa_calculator
        self._irb_calculator = irb_calculator
        self._slotting_calculator = slotting_calculator
        self._equity_calculator = equity_calculator
        self._output_aggregator = output_aggregator

    # =========================================================================
    # Public API
    # =========================================================================

    def run(self, config: CalculationConfig) -> AggregatedResultBundle:
        """
        Execute the complete RWA calculation pipeline.

        Requires a loader to be configured.

        Args:
            config: Calculation configuration

        Returns:
            AggregatedResultBundle with all results and audit trail

        Raises:
            ValueError: If no loader is configured
        """
        if self._loader is None:
            raise ValueError("No loader configured. Use run_with_data() or provide a loader.")

        try:
            with stage_timer(logger, "loader"):
                raw_data = self._loader.load()
        except Exception as e:  # noqa: BLE001 — loader failure becomes the error result
            return create_error_result(
                [PipelineError(stage="loader", error_type="load_error", message=crash_message(e))]
            )

        # A registered permission file is available to every file-based run.
        # Only an IRB run elects to use it. Explicit org-wide permissions in
        # the calculation config retain their existing legacy behaviour.
        if (
            config.permission_mode == PermissionMode.STANDARDISED
            and raw_data.model_permissions is not None
        ):
            raw_data = replace(raw_data, model_permissions=None)
        return self.run_with_data(raw_data, config)

    def run_with_data(
        self,
        data: RawDataBundle,
        config: CalculationConfig,
        *,
        rulepack: RulepackV0 | None = None,
        _ccr_pricing: CCRPricing | None = None,
    ) -> AggregatedResultBundle:
        """
        Execute pipeline with pre-loaded data.

        Folds a PipelineContext through the literal stage registry; all
        approach-specific calculators run sequentially on one unified
        LazyFrame, avoiding plan tree duplication and mid-pipeline
        materialisation.

        Args:
            data: Pre-loaded raw data bundle
            config: Calculation configuration
            rulepack: Pre-resolved rulepack used verbatim instead of
                ``RulepackV0.from_config(config)`` — for amendment overlays and
                tests that substitute a custom resolved pack (e.g. an overridden
                floor entry). The EUR/GBP FX-sync still runs on ``config``; an
                injected pack is not re-derived from the synced config.

        Returns:
            AggregatedResultBundle with all results and audit trail
        """
        run_id, run_id_token = new_run_id()
        edge_capture_token = begin_edge_capture()
        run_start = time.perf_counter()
        started_at = datetime.now(UTC)
        try:
            logger.info(
                "pipeline run starting (framework=%s, permission_mode=%s)",
                config.framework.value,
                config.permission_mode.value,
                extra={
                    "stage": "pipeline",
                    "framework": config.framework.value,
                    "permission_mode": config.permission_mode.value,
                    "run_id": run_id,
                },
            )
            # Read the raw input tables once, before any consumer. A bundle
            # handed to run_with_data may hold lazy file scans (the file loaders
            # have already collected theirs; a caller's own bundle may not
            # have), and every stage below references each table many times
            # over — see materialise_raw_inputs for what that costs on Polars
            # 1.x and why the run never finishes on 2.x.
            data = materialise_raw_inputs(data)

            # Coded values in one spelling (P1.500), so no reader below has to allow
            # for letter case or padding.
            data = normalise_input_spelling(data)

            # Non-finite input gate (DQ011): null NaN/±inf in the raw float
            # columns before ANY consumer — including the fx-rate sync below —
            # sees them. A NaN survives every downstream arithmetic step and
            # poisons rwa_final (AGG001) and, via the B31 portfolio output
            # floor, the whole portfolio; null degrades per the documented
            # null semantics instead. Runs here (not the file loader) so the
            # in-memory run_with_data entry path is covered too.
            pre_scrub_error_count = len(data.errors)
            data = scrub_non_finite_values(data)
            if len(data.errors) > pre_scrub_error_count:
                logger.warning(
                    "non-finite input gate nulled values in %d table column(s); "
                    "see DQ011 errors for detail",
                    len(data.errors) - pre_scrub_error_count,
                )

            loaded = data
            data, intake_blocked = prepare_reporting_inputs(data, config.reporting_date)
            if intake_blocked:
                return replace(create_error_result([]), errors=data.errors)

            # Input-domain gate: categorical AND numeric (PD/LGD/CCF/amounts)
            # column domains, plus collateral-link referential integrity. Runs
            # here so the in-memory run_with_data entry is covered — the file
            # loader also calls validate_bundle_values at load, so its errors
            # are already on the bundle and _new_input_domain_errors keeps only
            # what is not there yet. Appended to the BUNDLE (not the result) so
            # they flow through the existing loader-error merge below.
            if loaded.errors and (
                loaded.provisions is not data.provisions or loaded.guarantees is not data.guarantees
            ):
                # The file loader has already validated the unfiltered feed.
                # Revalidate domain findings against the actual reporting snapshot.
                original_domains = set(validate_bundle_values(loaded))
                data = replace(data, errors=[e for e in data.errors if e not in original_domains])
            reporting_input = ReportingInputCheck()
            domain_errors = _new_input_domain_errors(data, config, reporting_input)
            if domain_errors:
                logger.warning(
                    "input-domain gate raised %d error(s) not already on the bundle",
                    len(domain_errors),
                )
                data = replace(data, errors=list(data.errors) + domain_errors)

            if reporting_input.missing_balances:
                return replace(create_error_result([]), errors=data.errors)
            if not reporting_input.has_lending_links:
                # The public input supplied a valid nil table. The internal group
                # resolver's no-links representation avoids repeated graph scans.
                data = replace(data, lending_mappings=None)

            # Keep eur_gbp_rate in step with the loaded fx_rates table so the IRB
            # SME correlation and the pack-derived regulatory thresholds (EUR
            # bases × eur_gbp_rate, engine/thresholds.py) use the same rate as FX
            # amount conversion. CRR-only: B3.1 thresholds are GBP-native.
            # Runs BEFORE components/rulepack are built — the fold sees one
            # immutable effective config per run.
            if config.is_crr and config.sync_eur_gbp_rate_from_fx_table:
                derived_rate = extract_eur_gbp_rate(data.fx_rates)
                if derived_rate is not None and derived_rate != config.eur_gbp_rate:
                    logger.warning(
                        "eur_gbp_rate auto-sync: replacing %s with %s from fx_rates table",
                        config.eur_gbp_rate,
                        derived_rate,
                    )
                    config = config.with_fx_rate(derived_rate)

            components = build_components(
                config,
                securitisation_allocator=self._securitisation_allocator,
                hierarchy_resolver=self._hierarchy_resolver,
                classifier=self._classifier,
                crm_processor=self._crm_processor,
                re_splitter=self._re_splitter,
                sa_calculator=self._sa_calculator,
                irb_calculator=self._irb_calculator,
                slotting_calculator=self._slotting_calculator,
                equity_calculator=self._equity_calculator,
                output_aggregator=self._output_aggregator,
            )
            rulepack = rulepack if rulepack is not None else RulepackV0.from_config(config)

            # IRB mode without model_permissions → all exposures fall back to
            # SA. The classifier forces all permission expressions to False
            # when has_model_permissions=False in IRB mode. Surface a
            # pipeline-level error so the user can see per-model gating is off.
            initial_errors: tuple[PipelineError, ...] = ()
            if config.permission_mode == PermissionMode.IRB and data.model_permissions is None:
                logger.warning(
                    "IRB permission mode selected but no model_permissions data provided. "
                    "All exposures will route to SA; supply a model_permissions table "
                    "to enable IRB."
                )
                initial_errors = (
                    PipelineError(
                        stage="pipeline",
                        error_type="missing_model_permissions",
                        message=(
                            "IRB permission mode selected but no model_permissions "
                            "data was provided. All exposures will route to SA. "
                            "Supply a model_permissions table to enable per-model "
                            "IRB approach routing."
                        ),
                    ),
                )

            ctx = (
                PipelineContext.empty()
                .put(RAW_DATA, data)
                .put(COMPONENTS, components)
                .put(CCR_PRICING, _ccr_pricing)
                .put(SECURITISATION_RESOLVED, None)
                .put(PIPELINE_ERRORS, initial_errors)
                .put(STAGE_ERRORS, ())
            )

            ctx = run_stages(ctx, rulepack, config, PIPELINE_STAGES, release_intermediates=True)

            pipeline_errors = list(ctx.get_or(PIPELINE_ERRORS, ()))
            halted = ctx.get_or(HALTED, "")
            if halted == "immediate":
                # Stage crash with an "immediate" policy: the result stays
                # empty (no ledger, no summaries), but it keeps every finding
                # raised before the halt, in clean-run merge order, with the
                # crash error last (P1.495). A crashed run is the one that
                # most needs the data-quality findings that usually explain
                # the crash.
                halt_result = create_error_result(pipeline_errors)
                return replace(halt_result, errors=_halted_run_errors(ctx, halt_result.errors))
            if halted == "merged":
                # Calculator/aggregator crash: the error result still flows
                # through the branch + channel merges below (verbatim
                # pre-fold behaviour, including its double-conversion of
                # pipeline errors).
                result = create_error_result(pipeline_errors)
                branch_errors = ctx.get_or(BRANCH_ERRORS, ())
                if branch_errors:
                    result = replace(result, errors=list(result.errors) + list(branch_errors))
            else:
                result = ctx.get(RESULT)

            # Unified error channel (P2.21): ``result.errors`` already
            # carries the branch-calculator warnings (merged by the
            # aggregate stage, original codes). Append, in order:
            # loader/securitisation bundle errors (DQ*, SEC*), stage
            # data-quality errors from STAGE_ERRORS (HIE*, CLS*, CCR*,
            # CRM*, RE*, equity — CalculationErrors verbatim, original
            # code/severity/category/context preserved), then converted
            # stage-CRASH PipelineErrors (PIPELINE_<STAGE> — a crash has
            # no original code).
            converted_errors = [convert_pipeline_error(e) for e in pipeline_errors]
            extra_errors = _bundle_and_stage_findings(ctx) + converted_errors
            if extra_errors:
                all_errors = list(result.errors) + extra_errors
                result = replace(result, errors=all_errors)

            # Facility-share candidates that LOST are priced rows that never
            # reach the ledger, so a classification / CRM warning raised against
            # one is noise about an exposure the submission does not contain.
            # Re-key it to the surviving reference where the WINNER raised it and
            # drop it otherwise. This is the only merge point that sees every
            # channel at once (aggregator + branch + loader + stage + crash), so
            # it is the only place the pass can be complete. No-op on every
            # portfolio with no facility share, which is most of them.
            #
            # Applied UNCONDITIONALLY. The pass has two effects and only one of
            # them changes the list LENGTH: suppressing a loser's error shortens
            # it, but RE-KEYING the winner's rewrites an element in place. A
            # length guard therefore discards the whole result whenever only the
            # winner raised anything, and the ``@<member>`` suffix leaks onto the
            # error channel naming a row the results frame does not contain.
            # ``replace`` on an unchanged list is free, so there is nothing to
            # guard for.
            rekeyed = rekey_candidate_errors(result.errors, result.facility_share_resolution)
            dropped_error_count = len(result.errors) - len(rekeyed)
            if dropped_error_count:
                logger.info(
                    "facility share: suppressed %d error(s) raised against dropped candidates",
                    dropped_error_count,
                )
            result = replace(result, errors=rekeyed)

            # Output-bounds gate (OUT001-005): risk_weight above the 1250% cap
            # or negative, negative rwa_final, null ead_final, null
            # rwa_final. Runs on every
            # run, at the exit, so a bound violation is reported rather than
            # published. The results frame is already materialised (the
            # aggregator seals it through materialise_sealed_edge), so this
            # re-reads an in-memory frame rather than re-executing the plan.
            bound_errors = _run_output_bounds_gate(result)
            if bound_errors:
                result = replace(result, errors=list(result.errors) + bound_errors)

            total_ms = round((time.perf_counter() - run_start) * 1000.0, 2)
            logger.info(
                "pipeline run finished in %.1f ms (%d errors)",
                total_ms,
                len(result.errors),
                extra={
                    "stage": "pipeline",
                    "elapsed_ms": total_ms,
                    "error_count": len(result.errors),
                },
            )

            # Opt-in audit cache: persist aggregated summary frames and write
            # a manifest.json. No-op unless config.audit_cache_dir is set.
            _persist_audit_artifacts(
                result,
                config,
                rulepack,
                run_id=run_id,
                started_at=started_at,
                elapsed_ms=total_ms,
            )

            return result
        finally:
            # Close the run's edge capture: deletes spill files and logs the
            # materialisation map (every stage-edge collect in one place).
            edge_events = end_edge_capture(edge_capture_token)
            if edge_events:
                logger.info(
                    "materialisation map: %s",
                    "; ".join(
                        f"{e.label}={e.rows}r/{e.estimated_bytes >> 20}MiB/{e.wall_ms}ms"
                        + ("/spill" if e.spilled else "")
                        for e in edge_events
                    ),
                    extra={"stage": "pipeline", "edge_count": len(edge_events)},
                )
            clear_run_id(run_id_token)


# =============================================================================
# Factory Functions
# =============================================================================


def create_pipeline(
    data_path: str | Path | None = None,
    loader: LoaderProtocol | None = None,
) -> PipelineOrchestrator:
    """
    Create a pipeline orchestrator with default components.

    Args:
        data_path: Path to data directory (creates ParquetLoader)
        loader: Pre-configured loader (overrides data_path)

    Returns:
        PipelineOrchestrator ready for use

    Usage:
        # With data path (uses ParquetLoader)
        pipeline = create_pipeline(data_path="/path/to/data")

        # With custom loader
        pipeline = create_pipeline(loader=CSVLoader("/path/to/data"))

        # Without loader (use run_with_data)
        pipeline = create_pipeline()
    """
    from rwa_calc.engine.loader import ParquetLoader

    if loader is None and data_path is not None:
        loader = ParquetLoader(base_path=data_path)

    return PipelineOrchestrator(loader=loader)


def create_test_pipeline() -> PipelineOrchestrator:
    """
    Create a pipeline configured for test fixtures.

    Returns:
        PipelineOrchestrator with ParquetLoader pointing to test fixtures
    """
    from rwa_calc.engine.loader import create_test_loader

    return PipelineOrchestrator(loader=create_test_loader())


# =============================================================================
# Error-channel helpers
# =============================================================================


def _halted_run_errors(
    ctx: PipelineContext, crash_errors: list[CalculationError]
) -> list[CalculationError]:
    """The errors of a run halted by an "immediate" stage crash, in clean-run order.

    A completed run's errors read: the aggregate stage's (the branch-calculator
    warnings on BRANCH_ERRORS, which that stage merges into the result), then
    the bundle findings, then STAGE_ERRORS, then the crash errors. An immediate
    halt never reaches the aggregate stage, so a calculators stage that
    completed before the crash (an equity-stage crash) would lose its warnings
    unless they are placed here — first, where the aggregate stage would have
    put them. Then the bundle and stage findings, then ``crash_errors`` (the
    converted PIPELINE errors, the halting crash last).

    So a halted run reports every finding a clean run would have reported from
    the stages that completed before the crash — never fewer (P1.495).
    """
    branch_findings = list(ctx.get_or(BRANCH_ERRORS, ()))
    return branch_findings + _bundle_and_stage_findings(ctx) + crash_errors


def _bundle_and_stage_findings(ctx: PipelineContext) -> list[CalculationError]:
    """The bundle findings, then each stage's STAGE_ERRORS, in merge order.

    The loader, input-domain-gate, reporting-scope and securitisation findings
    carried on ``RawDataBundle.errors`` (DQ*, SCP*, SEC*), then each stage's
    STAGE_ERRORS in pipeline order (HIE*, CCR*, CLS*, CRM*, RE*, equity) —
    every CalculationError verbatim, original code/severity/category/context
    preserved. Stage-CRASH errors (``PIPELINE_<STAGE>``) are not findings and
    are not included; the caller appends them after these.

    Reads the bundle from the context (RAW_DATA as the last stage left it),
    never ``run_with_data``'s local ``data``: that is the bundle BEFORE any
    stage ran, and the scope and securitisation stages report their findings
    by republishing RAW_DATA with them appended. Shared by the completed-run
    merge and the immediate-halt result so the two cannot read different
    bundles.
    """
    final_data = ctx.get(RAW_DATA)
    bundle_errors = list(final_data.errors) if final_data.errors else []
    return bundle_errors + list(ctx.get_or(STAGE_ERRORS, ()))


# =============================================================================
# Input-domain / output-bounds gate helpers
# =============================================================================


def _new_input_domain_errors(
    data: RawDataBundle, config: CalculationConfig, reporting_input: ReportingInputCheck
) -> list[CalculationError]:
    """Input-domain errors for ``data`` that are not already on the bundle.

    ``validate_bundle_values`` is idempotent over a bundle, so running it at
    the pipeline entry covers the in-memory ``run_with_data`` path without
    double-reporting on the file path: the loader already ran the same
    function over the same frames, so every error it produced is present on
    ``data.errors`` and is filtered out here. (``CalculationError`` is a
    frozen dataclass, hence hashable, so the set difference is exact.) On the
    loader path the only survivors are therefore errors the loader could NOT
    have produced: the configuration-dependent checks, which only this call
    can run (the loader has no ``CalculationConfig``) — today DQ020, a
    currency with no FX rate into ``config.base_currency``; CCR037, an FX
    second leg whose missing notional the rule needs (one in
    ``config.base_currency`` does not); and the protection links whose
    finding turns on ``enable_collateral_link_splitting``,
    ``apply_fx_conversion`` or the reporting scope
    (``contracts/validation.py::_CONFIG_BOUND``). The scrub between
    the two calls (``scrub_non_finite_values``) can only remove errors.

    Never raises: a validator defect must not stop a run, exactly as in
    ``engine/loader.py::_scrub_and_validate``.
    """
    try:
        errors = validate_bundle_values(data, config=config, reporting_input=reporting_input)
    except Exception as e:
        logger.warning("Input-domain validation failed: %s", e)
        # An unrelated domain validator failure must not bypass principal completeness.
        errors = reporting_input.evaluate(data)

    already_reported = set(data.errors)
    return [error for error in errors if error not in already_reported]


def _run_output_bounds_gate(result: AggregatedResultBundle) -> list[CalculationError]:
    """Regulatory output bounds on the aggregated results frame.

    Never raises: a bound-check defect must not sink a completed run — the
    numbers are already computed and the caller still needs them.
    """
    try:
        return validate_aggregated_bundle(result) + validate_branch_reasons(result)
    except Exception as e:
        logger.warning("Output-bounds validation failed: %s", e)
        return []


# =============================================================================
# Audit cache helpers
# =============================================================================


def _persist_audit_artifacts(
    result: AggregatedResultBundle,
    config: CalculationConfig,
    rulepack: RulepackV0,
    *,
    run_id: str,
    started_at: datetime,
    elapsed_ms: float,
) -> None:
    """Sink aggregated summary frames and write the per-run manifest.

    No-op when ``config.audit_cache_dir`` is None — the audit cache is opt-in.
    Mirrors the per-stage ``sink_audit`` calls in ``CRMProcessor`` so the
    final on-disk layout under ``<audit_cache_dir>/<run_id>/`` contains both
    CRM intermediates and the aggregator's pre/post-CRM summary views.

    The manifest records the run's resolved rulepack snapshot (id, content
    hash, and every cited entry) under its ``rulepack`` key — the audit trail
    of exactly which regime data produced the result.

    Failures are logged at WARNING and swallowed — audit caching must never
    break a real run.
    """
    import json as _json

    from rwa_calc.observability.audit_cache import prune_audit_cache as _prune_audit_cache
    from rwa_calc.observability.audit_cache import sink_audit as _sink_audit
    from rwa_calc.observability.config_snapshot import effective_config

    if config.audit_cache_dir is None:
        return

    summary_frames: dict[str, pl.LazyFrame | None] = {
        "summary_by_class": result.summary_by_class,
        "summary_by_approach": result.summary_by_approach,
        "results": result.results,
        # Pre-floor per-approach views — diff against ``results`` to attribute
        # output-floor uplift back to a specific approach branch.
        "sa_results": result.sa_results,
        "irb_results": result.irb_results,
        "slotting_results": result.slotting_results,
        "equity_results": result.equity_results,
        # Per-exposure output-floor impact (Basel 3.1 only; None under CRR).
        "floor_impact": result.floor_impact,
        # Per-exposure SME / infrastructure factor impact (CRR only).
        "supporting_factor_impact": result.supporting_factor_impact,
        # Securitisation per-pool summary + per-exposure reconciliation
        # (both None unless ``securitisation_allocations`` was supplied).
        "securitisation_summary": result.securitisation_summary,
        "securitisation_audit": result.securitisation_audit,
    }
    for name, frame in summary_frames.items():
        if frame is not None:
            _sink_audit(frame, config, name)

    run_dir = Path(config.audit_cache_dir) / run_id
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        artifacts: list[dict[str, object]] = []
        if run_dir.exists():
            for parquet_path in sorted(run_dir.glob("*.parquet")):
                try:
                    artifacts.append(
                        {
                            "name": parquet_path.name,
                            "bytes": parquet_path.stat().st_size,
                        }
                    )
                except OSError:
                    continue

        finished_at = datetime.now(UTC)
        manifest = {
            "run_id": run_id,
            "framework": config.framework.value,
            "reporting_date": config.reporting_date.isoformat(),
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "elapsed_ms": elapsed_ms,
            "effective_config": effective_config(config),
            "config": {
                "permission_mode": config.permission_mode.value,
                "base_currency": config.base_currency,
                "collect_engine": config.collect_engine,
                "crm_collateral_method": config.crm_collateral_method.value,
            },
            "artifacts": artifacts,
            "error_count": len(result.errors),
            # The run's resolved regime data: id, content hash, and every
            # cited entry (Phase 5 S12 — audit the rulepack that produced this
            # result). Serialised via ``rulebook/audit.py`` (Decimal-as-string;
            # no float boundary crossed here).
            "rulepack": serialize_pack(rulepack.pack),
            # Every stage-edge collect of this run: label, rows, columns,
            # estimated bytes, wall ms, spill mode (migration Phase 1).
            "materialisation_map": [e.as_dict() for e in current_edge_events()],
        }
        manifest_path = run_dir / "manifest.json"
        tmp_path = run_dir / "manifest.json.tmp"
        tmp_path.write_text(_json.dumps(manifest, indent=2), encoding="utf-8")
        tmp_path.replace(manifest_path)
        logger.info("wrote audit manifest %s", manifest_path)
    except Exception as exc:  # noqa: BLE001 — audit caching must never break a run
        logger.warning("audit manifest write failed: %s", exc)

    # Trim oldest runs AFTER this one's artifacts are committed so the cap
    # applies including the just-written run (max_runs total, not max_runs+1).
    _prune_audit_cache(config)
