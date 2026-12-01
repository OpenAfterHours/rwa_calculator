"""
RWA Calculator API Service.

CreditRiskCalc is the single entry point for RWA calculations:

    from rwa_calc.api import CreditRiskCalc

    response = CreditRiskCalc(
        data_path="/path/to/data",
        framework="CRR",
        reporting_date=date(2024, 12, 31),
    ).calculate()
"""

from __future__ import annotations

import dataclasses
import logging
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from rwa_calc.api.errors import create_load_error
from rwa_calc.api.formatters import ResultFormatter
from rwa_calc.api.models import (
    CalculationResponse,
    ValidationRequest,
    ValidationResponse,
)
from rwa_calc.api.results_cache import ResultsCache
from rwa_calc.api.validation import DataPathValidator

logger = logging.getLogger(__name__)


# =============================================================================
# CreditRiskCalc
# =============================================================================


class CreditRiskCalc:
    """
    Single entry point for credit risk RWA calculations.

    Encapsulates all parameters and orchestration needed to run a calculation.
    Handles configuration setup, data loading, pipeline execution, and result
    formatting.

    Permission Modes:
        - **standardised**: All exposures use SA. Model permissions ignored.
        - **irb**: Approach routing is driven by ``model_permissions`` input data.
          Each row grants IRB approval for a model_id + exposure_class, optionally
          scoped by geography and book code exclusions. Exposures without a matching
          model permission fall back to SA. If no ``model_permissions`` file exists,
          all exposures fall back to SA with a warning.

    Usage:
        from datetime import date
        from rwa_calc.api import CreditRiskCalc

        response = CreditRiskCalc(
            data_path="/path/to/data",
            framework="CRR",
            reporting_date=date(2024, 12, 31),
            permission_mode="irb",
        ).calculate()

        if response.success:
            print(f"Total RWA: {response.summary.total_rwa:,.0f}")
            print(response.collect_results())
    """

    def __init__(
        self,
        data_path: str | Path,
        framework: Literal["CRR", "BASEL_3_1"],
        reporting_date: date,
        permission_mode: Literal["standardised", "irb"] = "standardised",
        data_format: Literal["parquet", "csv"] = "parquet",
        base_currency: str = "GBP",
        eur_gbp_rate: Decimal = Decimal("0.8732"),
        cache_dir: Path | None = None,
        log_level: str = "INFO",
        log_format: Literal["text", "json"] = "text",
        audit_cache_dir: Path | None = None,
        audit_cache_max_runs: int | None = None,
        reporting_entity: str | None = None,
        reporting_basis: ReportingBasis | None = None,
        uses_non_credit_internal_models: bool = False,
    ) -> None:
        self.data_path = Path(data_path)
        self.framework = framework
        self.reporting_date = reporting_date
        self.permission_mode = permission_mode
        self.data_format = data_format
        self.base_currency = base_currency
        self.eur_gbp_rate = eur_gbp_rate
        self.log_level = log_level
        self.log_format = log_format
        self.audit_cache_dir = audit_cache_dir
        self.audit_cache_max_runs = audit_cache_max_runs
        self.reporting_entity = reporting_entity
        self.reporting_basis = reporting_basis
        self.uses_non_credit_internal_models = uses_non_credit_internal_models

        if cache_dir is None:
            import tempfile

            cache_dir = Path(tempfile.mkdtemp(prefix="rwa_cache_"))

        self._validator = DataPathValidator()
        self._formatter = ResultFormatter()
        self._cache = ResultsCache(cache_dir)

    def calculate(self) -> CalculationResponse:
        """
        Run the RWA calculation.

        Creates pipeline configuration, loads data, runs calculation,
        and formats results.

        Returns:
            CalculationResponse with results or errors
        """
        started_at = datetime.now()

        validation = self._validator.validate(
            ValidationRequest(
                data_path=self.data_path,
                data_format=self.data_format,
                permission_mode=self.permission_mode,
            )
        )
        if not validation.valid:
            return self._stamp_scope(
                self._formatter.format_error_response(
                    errors=validation.errors,
                    cache=self._cache,
                    framework=self.framework,
                    reporting_date=self.reporting_date,
                    started_at=started_at,
                )
            )

        try:
            config = self._create_config()
            from rwa_calc.observability import configure_logging

            configure_logging(config.log_level, config.log_format)
            loader = self._create_loader()
            pipeline = self._create_pipeline(loader)

            result_bundle = pipeline.run(config)

            return self._stamp_scope(
                self._formatter.format_response(
                    bundle=result_bundle,
                    cache=self._cache,
                    framework=self.framework,
                    reporting_date=self.reporting_date,
                    started_at=started_at,
                )
            )

        except Exception as e:
            error = create_load_error(str(e))
            return self._stamp_scope(
                self._formatter.format_error_response(
                    errors=[error],
                    cache=self._cache,
                    framework=self.framework,
                    reporting_date=self.reporting_date,
                    started_at=started_at,
                )
            )

    def validate(self) -> ValidationResponse:
        """
        Validate the data path for calculation readiness.

        Checks that the directory exists and contains required files.

        Returns:
            ValidationResponse with validation results
        """
        return self._validator.validate(
            ValidationRequest(
                data_path=self.data_path,
                data_format=self.data_format,
                permission_mode=self.permission_mode,
            )
        )

    def reconcile(
        self,
        settings: ReconciliationSettings | str | Path,
        calculation: CalculationResponse | None = None,
    ) -> ReconciliationResponse:
        """
        Reconcile this calculator's results against a legacy calculator's output.

        Runs ``self.calculate()`` for our side (or reuses a supplied, already
        completed run), loads and maps the legacy output per ``settings``, and
        reconciles them component by component.

        Args:
            settings: A ``ReconciliationSettings`` object, or a path to a TOML
                reconciliation config file.
            calculation: An already-completed ``CalculationResponse`` for this
                calculator's parameters. When provided, the embedded pipeline
                run is skipped and this response's cached results are
                reconciled instead. The caller owns freshness verification
                (see ``rwa_calc.api.run_index``).

        Returns:
            ReconciliationResponse with per-component buckets, summaries, a break
            worklist, a totals tie-out, and — when the mapping reaches at least
            one scoped template — the legacy extract projected into the sealed
            reporting-ledger vocabulary (``legacy_ledger`` /
            ``legacy_ledger_coverage``), so the firm's side of a return can be
            generated from it afterwards.
        """
        from rwa_calc.analysis.reconciliation import ReconciliationRunner
        from rwa_calc.api.models import ReconciliationResponse
        from rwa_calc.api.reconciliation import (
            LegacyOutputLoader,
            load_reconciliation_config,
        )
        from rwa_calc.api.reconciliation import (
            ReconciliationSettings as _Settings,
        )
        from rwa_calc.contracts.bundles import create_empty_reconciliation_bundle

        if not isinstance(settings, _Settings):
            settings = load_reconciliation_config(settings)

        calc_response = calculation if calculation is not None else self.calculate()
        if not calc_response.success:
            # Our-side calculation failed (bad data path, missing model
            # permissions, a pipeline exception, ...). The error path writes a
            # 0-row results parquet that still carries the reconciliation schema,
            # so reconciling it would silently mark every legacy row missing_left
            # with our_* blank and report success — hiding the real failure.
            # Surface the calculation's own errors instead.
            return ReconciliationResponse(
                success=False,
                bundle=create_empty_reconciliation_bundle(),
                legacy_file=settings.legacy_file,
                framework=self.framework,
                reporting_date=self.reporting_date,
                errors=list(calc_response.errors),
            )

        our_results = calc_response.scan_results()
        legacy_results = LegacyOutputLoader(settings).load()

        # Project the loaded extract BEFORE the runner consumes it into a join —
        # the runner keeps no copy, so this is the only place the mapped legacy
        # frame is still in scope.
        ledger, coverage, ledger_warning = self._project_legacy_ledger(
            legacy_results, settings.mapping
        )

        bundle = ReconciliationRunner().reconcile(our_results, legacy_results, settings.mapping)
        response = ReconciliationResponse.from_bundle(
            bundle,
            legacy_file=settings.legacy_file,
            framework=self.framework,
            reporting_date=self.reporting_date,
            calculation=calc_response,
            legacy_ledger=ledger,
            legacy_ledger_coverage=coverage,
        )
        if ledger_warning is None:
            return response
        return dataclasses.replace(response, errors=[*response.errors, ledger_warning])

    def _project_legacy_ledger(
        self, legacy: pl.LazyFrame, mapping: LegacyColumnMapping
    ) -> tuple[LegacyLedgerSource | None, LedgerCoverage | None, APIError | None]:
        """Project the loaded legacy extract into the sealed reporting-ledger names.

        Runs once per reconciliation over the frame the runner is about to join,
        so the firm's side of a COREP template can be generated from the same
        extract afterwards (``docs/plans/return-reconciliation.md`` Phase 2).

        Stays LAZY. The projection renames and types — it is never collected
        here, and no template is generated: the reconciliation path is already
        heavy and that work belongs to the caller, later.

        Degrades without touching the reconciliation. A projection that raises,
        or a mapping too thin to reach ANY scoped template, yields
        ``(None, None, warning)``: the firm still gets its exposure-grain
        reconciliation and the warning says what is missing. Nothing here raises
        for a data condition.

        Args:
            legacy: The loaded extract (``LegacyOutputLoader.load()``).
            mapping: The same mapping the loader was given.

        Returns:
            The projected source, its coverage, and a non-blocking REC008
            warning when there is no usable projection (``None`` otherwise).
        """
        from rwa_calc.analysis.legacy_ledger import (
            LEDGER_TEMPLATE_IDS,
            TEMPLATE_REQUIRED_COLUMNS,
            project_legacy_ledger,
        )
        from rwa_calc.api.errors import convert_to_api_error
        from rwa_calc.contracts.errors import (
            ERROR_RECON_LEDGER_UNAVAILABLE,
            reconciliation_warning,
        )

        try:
            source, coverage = project_legacy_ledger(legacy, mapping, framework=self.framework)
        except Exception as exc:
            logger.warning("legacy ledger projection failed: %s", exc)
            return (
                None,
                None,
                convert_to_api_error(
                    reconciliation_warning(
                        ERROR_RECON_LEDGER_UNAVAILABLE,
                        f"legacy reporting-ledger projection failed ({exc}); the "
                        "exposure-grain reconciliation is unaffected, but no return "
                        "template can be generated from this extract",
                        actual_value=str(exc),
                    )
                ),
            )

        if coverage.reachable_templates:
            return source, coverage, None

        # No template is reachable, which is a different failure from a sparse
        # one: the coverage would describe a projection nothing can consume, so
        # it is dropped and the columns that would unlock a template are named
        # on the warning instead.
        unlocking = sorted(
            name
            for template_id in LEDGER_TEMPLATE_IDS
            for group in TEMPLATE_REQUIRED_COLUMNS[template_id]
            if not set(group) & coverage.supplied
            for name in group
        )
        logger.info(
            "legacy ledger projection reached none of the %d scoped templates; "
            "map one of %s to unlock one",
            len(LEDGER_TEMPLATE_IDS),
            unlocking,
        )
        return (
            None,
            None,
            convert_to_api_error(
                reconciliation_warning(
                    ERROR_RECON_LEDGER_UNAVAILABLE,
                    "legacy reporting-ledger projection reached none of "
                    f"{list(LEDGER_TEMPLATE_IDS)}: the mapping supplies no "
                    f"{', '.join(unlocking)}. The exposure-grain reconciliation is "
                    "unaffected; no return template can be generated from this extract",
                    actual_value=", ".join(unlocking),
                )
            ),
        )

    def _stamp_scope(self, response: CalculationResponse) -> CalculationResponse:
        """Stamp the reporting scope onto a formatter-built response.

        The formatter is scope-agnostic — it only sees framework / reporting_date
        — so the reporting entity and basis are injected here. The basis enum is
        rendered as its string value to match the response's ``str | None`` field.
        With no scope configured this replaces None with None: the response is
        equal to the un-stamped one, so the no-scope path stays byte-identical.
        """
        basis = self.reporting_basis.value if self.reporting_basis is not None else None
        evidence = None
        if (
            response.success
            and self.framework == "BASEL_3_1"
            and (self.data_path / "reporting" / "perimeter.json").is_file()
        ):
            from rwa_calc.reporting.evidence import ReportingEvidence

            evidence = ReportingEvidence.from_directory(
                self.data_path / "reporting", data_format=self.data_format
            )
            evidence.check_scope(self.reporting_date, self.reporting_entity, basis)
        return dataclasses.replace(
            response,
            reporting_entity=self.reporting_entity,
            reporting_basis=basis,
            reporting_evidence=evidence,
        )

    def _create_config(self) -> CalculationConfig:
        """Create CalculationConfig from instance parameters."""
        from rwa_calc.contracts.config import CalculationConfig
        from rwa_calc.domain.enums import PermissionMode

        mode = PermissionMode(self.permission_mode)

        if self.framework == "CRR":
            return CalculationConfig.crr(
                reporting_date=self.reporting_date,
                permission_mode=mode,
                base_currency=self.base_currency,
                eur_gbp_rate=self.eur_gbp_rate,
                log_level=self.log_level,
                log_format=self.log_format,
                audit_cache_dir=self.audit_cache_dir,
                audit_cache_max_runs=self.audit_cache_max_runs,
                reporting_entity=self.reporting_entity,
                reporting_basis=self.reporting_basis,
            )
        else:
            return CalculationConfig.basel_3_1(
                reporting_date=self.reporting_date,
                permission_mode=mode,
                uses_non_credit_internal_models=self.uses_non_credit_internal_models,
                base_currency=self.base_currency,
                log_level=self.log_level,
                log_format=self.log_format,
                audit_cache_dir=self.audit_cache_dir,
                audit_cache_max_runs=self.audit_cache_max_runs,
                reporting_entity=self.reporting_entity,
                reporting_basis=self.reporting_basis,
            )

    def _create_loader(self) -> LoaderProtocol:
        """Create data loader based on data format."""
        from rwa_calc.engine.loader import CSVLoader, ParquetLoader

        if self.data_format == "csv":
            return CSVLoader(base_path=self.data_path)
        else:
            return ParquetLoader(base_path=self.data_path)

    def _create_pipeline(self, loader: LoaderProtocol) -> PipelineOrchestrator:
        """Create pipeline orchestrator with loader."""
        from rwa_calc.engine.pipeline import PipelineOrchestrator

        return PipelineOrchestrator(loader=loader)


# =============================================================================
# Type Hints for Internal Use
# =============================================================================


if TYPE_CHECKING:
    import polars as pl

    from rwa_calc.analysis.legacy_ledger import LedgerCoverage, LegacyLedgerSource
    from rwa_calc.analysis.recon_registry import LegacyColumnMapping
    from rwa_calc.api.models import APIError, ReconciliationResponse
    from rwa_calc.api.reconciliation import ReconciliationSettings
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.protocols import LoaderProtocol
    from rwa_calc.domain.enums import ReportingBasis
    from rwa_calc.engine.pipeline import PipelineOrchestrator


# =============================================================================
# Module-Level Utilities
# =============================================================================


def get_supported_frameworks() -> list[dict[str, str]]:
    """
    Get list of supported regulatory frameworks.

    Returns:
        List of framework descriptors with id, name, and description
    """
    return [
        {
            "id": "CRR",
            "name": "CRR (Basel 3.0)",
            "description": "Capital Requirements Regulation - effective until Dec 2026",
        },
        {
            "id": "BASEL_3_1",
            "name": "Basel 3.1",
            "description": "PRA PS1/26 UK implementation - effective from Jan 2027",
        },
    ]


def get_default_config(
    framework: Literal["CRR", "BASEL_3_1"],
    reporting_date: date,
) -> dict:
    """
    Get default configuration values for a framework.

    Args:
        framework: Regulatory framework
        reporting_date: As-of date for calculation

    Returns:
        Dictionary of default configuration values
    """
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook import RulepackV0

    if framework == "CRR":
        config = CalculationConfig.crr(reporting_date=reporting_date)
    else:
        config = CalculationConfig.basel_3_1(reporting_date=reporting_date)
    pack = RulepackV0.from_config(config).pack

    return {
        "framework": config.framework.value,
        "reporting_date": config.reporting_date.isoformat(),
        "base_currency": config.base_currency,
        "scaling_factor": str(pack.scalar("irb_scaling_factor")),
        "eur_gbp_rate": str(config.eur_gbp_rate),
        "pd_floors": {
            "corporate": str(pack.formula("pd_floors").params["corporate"]),
            "retail_mortgage": str(pack.formula("pd_floors").params["retail_mortgage"]),
        },
        "supporting_factors_enabled": pack.feature("supporting_factors"),
        "output_floor_enabled": config.output_floor.enabled,
        "output_floor_percentage": str(config.output_floor.get_floor_percentage(reporting_date)),
    }
