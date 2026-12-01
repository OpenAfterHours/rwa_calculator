"""One registered portfolio's live pipeline results and reporting variants, for test gates."""

from __future__ import annotations

from functools import cached_property
from typing import TYPE_CHECKING

from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator, COREPTemplateBundle
from rwa_calc.reporting.pillar3.generator import Pillar3Generator, Pillar3TemplateBundle

if TYPE_CHECKING:
    import polars as pl
    from scripts.check_template_cell_coverage import RunSpec

    from rwa_calc.contracts.bundles import AggregatedResultBundle
    from rwa_calc.reporting.evidence import ReportingEvidence
    from tests.acceptance.reporting.test_supervisory_validations import GateInput


class ReportingOutputs:
    """Share the actual lazy output within one run; keep distinct reporting inputs distinct."""

    def __init__(self, run: GateInput | RunSpec) -> None:
        self.run = run
        self._corep: dict[bool, COREPTemplateBundle] = {}
        self._pillar3: dict[tuple[bool, bool], Pillar3TemplateBundle] = {}

    @cached_property
    def current(self) -> AggregatedResultBundle:
        return PipelineOrchestrator().run_with_data(
            self.run.build_bundle(), self.run.build_config()
        )

    @cached_property
    def reporting_evidence(self) -> ReportingEvidence | None:
        factory = self.run.reporting_evidence
        return None if factory is None else factory()

    @cached_property
    def prior_results(self) -> pl.LazyFrame | None:
        if self.run.build_prior_config is None:
            return None
        result = PipelineOrchestrator().run_with_data(
            self.run.build_bundle(), self.run.build_prior_config()
        )
        return result.results

    def corep(self, *, prior: bool) -> COREPTemplateBundle:
        has_prior = prior and self.run.build_prior_config is not None
        if has_prior not in self._corep:
            self._corep[has_prior] = COREPGenerator().generate_from_lazyframe(
                self.current.results,
                framework=self.run.framework,
                reporting_evidence=self.reporting_evidence,
                output_floor_summary=self.current.output_floor_summary,
                previous_period_results=self.prior_results if has_prior else None,
            )
        return self._corep[has_prior]

    def pillar3(self, *, prior: bool, floor: bool) -> Pillar3TemplateBundle:
        has_prior = prior and self.run.build_prior_config is not None
        has_floor = floor and self.current.output_floor_summary is not None
        key = (has_prior, has_floor)
        if key not in self._pillar3:
            self._pillar3[key] = Pillar3Generator().generate_from_lazyframe(
                self.current.results,
                framework=self.run.framework,
                reporting_evidence=self.reporting_evidence,
                output_floor_summary=self.current.output_floor_summary if has_floor else None,
                previous_period_results=self.prior_results if has_prior else None,
            )
        return self._pillar3[key]
