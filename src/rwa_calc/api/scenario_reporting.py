"""Opt-in, baseline-relative PRA001 credit cell changes for detailed scenarios.

The scope is OF02.00, OF07.00 and OF08.01, without firm-supplied evidence.
This comparison of calculated figures cannot be filed. A submission still
requires the firm's other templates, filing indicators, movement bridges,
disclosures and full supervisory validation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import polars as pl

from rwa_calc.reporting.corep.c02 import generate_c02_00
from rwa_calc.reporting.corep.c07 import generate_c07_with_total
from rwa_calc.reporting.corep.c08 import generate_c08_01
from rwa_calc.reporting.corep.c08_sheets import IRB_APPROACHES
from rwa_calc.reporting.corep.generator import COREPGenerator, COREPTemplateBundle
from rwa_calc.reporting.corep.templates import C07_00_TOTAL_SHEET_KEY
from rwa_calc.reporting.filing import FILING_MODULE, build_canonical_return
from rwa_calc.reporting.kernel import (
    available_columns,
    ensure_gross_side_carriers,
    materialise_results,
)
from rwa_filer.model import COORDINATE_COLUMNS, ReturnHeader
from rwa_filer.rules.catalogue import FRAMEWORK_BASEL_3_1

if TYPE_CHECKING:
    from rwa_calc.api.incremental import IncrementalCalculator, IncrementalResult
    from rwa_calc.contracts.bundles import AggregatedResultBundle

_TOTAL, _SA, _IRB = _SCOPE = ("OF02.00", "OF07.00", "OF08.01")
_ORIGIN = "reporting_approach_origin"
_POST = "reporting_approach"


@dataclass(frozen=True)
class ReportingUpdate:
    """Canonical cell edits against one baseline, including explicit additions and removals.

    ``cells`` carries the published table, sheet, open_key, row and column, plus
    action, previous/current figures, text (including Boolean flags) and decimals.
    ``refreshed`` names the families rebuilt within this three-family view.
    ``unplaced`` retains nonzero or missing-source figures without a published cell.
    ``diagnostics`` preserves the generator's findings for the templates it ran,
    which can include out-of-scope templates on full reporting runs.
    """

    baseline_id: str
    mode: Literal["incremental", "full", "reused"]
    refreshed: tuple[str, ...]
    cells: pl.DataFrame
    unplaced: pl.DataFrame
    diagnostics: tuple[str, ...]


def _cell_changes(before: pl.DataFrame, after: pl.DataFrame) -> pl.DataFrame:
    """Compare facts by published address. An absent fact differs from a reported zero."""

    def side(frame: pl.DataFrame, name: str) -> pl.DataFrame:
        return frame.select(
            *COORDINATE_COLUMNS,
            pl.lit(True).alias(f"_{name}"),
            pl.col("value").alias(name),
            pl.col("text_value").alias(f"{name}_text"),
            pl.col("decimals").alias(f"{name}_decimals"),
        )

    return (
        side(before, "previous")
        .join(
            side(after, "current"),
            on=COORDINATE_COLUMNS,
            how="full",
            coalesce=True,
            nulls_equal=True,
            validate="1:1",
        )
        .with_columns(
            action=pl.when(pl.col("_previous").is_null())
            .then(pl.lit("added"))
            .when(pl.col("_current").is_null())
            .then(pl.lit("removed"))
            .when(
                pl.any_horizontal(
                    pl.col("previous" + suffix).ne_missing(pl.col("current" + suffix))
                    for suffix in ("", "_text", "_decimals")
                )
            )
            .then(pl.lit("changed"))
        )
        .filter(pl.col("action").is_not_null())
        .drop("_previous", "_current")
        .sort(COORDINATE_COLUMNS)
    )


def _families(results: pl.LazyFrame) -> frozenset[str]:
    """Require one unambiguous reporting family per leg, before and after CRM."""
    if not {_ORIGIN, _POST} <= available_columns(results):
        return frozenset()
    families = set()
    for origin, post in results.select(_ORIGIN, _POST).unique().collect().iter_rows():
        if origin != post or origin not in ("standardised", *IRB_APPROACHES):
            return frozenset()
        families.add(_SA if origin == "standardised" else _IRB)
    return frozenset(families)


def _changed_family(
    before: pl.LazyFrame, after: pl.LazyFrame, families: frozenset[str]
) -> str | None:
    """Reuse a mixed book's other family only on equality of all its input columns."""
    if (
        not families
        or families != _families(after)
        or before.collect_schema() != after.collect_schema()
    ):
        return None
    if len(families) == 1:
        return next(iter(families))

    # The engine already materialised the ledger. Only split changed slices
    # by family to bound scratch space on wide, mixed portfolios.
    old, new = before.collect(), after.collect()
    if old.height != new.height or not old[_ORIGIN].equals(new[_ORIGIN]):
        return None
    changed = set()
    for left, right in zip(old.iter_slices(4096), new.iter_slices(4096), strict=True):
        if left.equals(right):
            continue
        sa = left[_ORIGIN] == "standardised"
        for family, mask in ((_SA, sa), (_IRB, ~sa)):
            if family not in changed and not left.filter(mask).equals(right.filter(mask)):
                changed.add(family)
        if len(changed) > 1:
            return None
    return next(iter(changed), None)


class ScenarioReporting:
    """Build a full reporting baseline once, then compare independent detailed scenarios.

    No reporting work runs when a caller uses only the pricing session.
    A change affecting both families, cross-approach CRM or a full repricing
    runs the normal full report generator. A different session or a changed
    configuration requires a new reporting baseline. Any pricing diagnostic,
    including a warning, blocks both baseline creation and scenario updates.
    """

    def __init__(self, session: IncrementalCalculator) -> None:
        config = session.config
        if not config.is_basel_3_1:
            raise ValueError("PRA001 scenario reporting requires a Basel 3.1 calculation")
        self._baseline_id = session.baseline_id
        self._floor = config.output_floor
        self._header = ReturnHeader(
            entity_identifier=config.reporting_entity or "scenario",
            reference_date=config.reporting_date,
            module=FILING_MODULE,
            currency=config.base_currency,
        )
        baseline = session.baseline
        if baseline.errors:
            raise ValueError(f"Resolve baseline diagnostics before reporting: {baseline.errors[0]}")
        self._results = baseline.results
        self._families = _families(self._results)
        report = self._full(baseline)
        self._sa = report.c07_00
        self._irb = report.c08_01
        self._facts, self._unplaced = self._map(report)
        self._diagnostics = tuple(report.errors)

    @property
    def baseline(self) -> pl.DataFrame:
        """The original three credit families in PRA001 coordinates."""
        return self._facts.clone()

    @property
    def baseline_unplaced(self) -> pl.DataFrame:
        """Baseline figures the filing adapter could not place in the selected views."""
        return self._unplaced.clone()

    def update(self, scenario: IncrementalResult) -> ReportingUpdate:
        """Return exact edits relative to the original baseline, never the previous scenario."""
        if scenario.baseline_id != self._baseline_id:
            raise ValueError("Scenario and reporting baseline belong to different sessions")
        if scenario.config_changed:
            raise ValueError("The calculation configuration changed. Start a new reporting session")
        if scenario.result.errors:
            raise ValueError(
                f"Resolve scenario diagnostics before reporting: {scenario.result.errors[0]}"
            )
        if scenario.mode == "reused":
            empty = self._facts.clear()
            return ReportingUpdate(
                self._baseline_id,
                "reused",
                (),
                _cell_changes(empty, empty),
                self._unplaced.clone(),
                self._diagnostics,
            )

        family = (
            _changed_family(self._results, scenario.result.results, self._families)
            if scenario.mode == "incremental" and self._unplaced.is_empty()
            else None
        )
        if family is None:
            report = self._full(scenario.result)
        else:
            report = self._refresh(scenario.result, family)
            if report.errors:
                # Off-axis sheets or missing reporting inputs warrant the
                # complete generator's diagnostics, including other templates.
                report = self._full(scenario.result)
                family = None
        facts, unplaced = self._map(report)
        return ReportingUpdate(
            self._baseline_id,
            "full" if family is None else "incremental",
            _SCOPE if family is None else (_TOTAL, family),
            _cell_changes(self._facts, facts),
            unplaced,
            tuple(report.errors),
        )

    def _full(self, result: AggregatedResultBundle) -> COREPTemplateBundle:
        return COREPGenerator().generate_from_lazyframe(
            result.results,
            framework=FRAMEWORK_BASEL_3_1,
            output_floor_config=self._floor,
            output_floor_summary=result.output_floor_summary,
        )

    def _map(self, report: COREPTemplateBundle) -> tuple[pl.DataFrame, pl.DataFrame]:
        # Map the views together. OF02.00 shares published data points with
        # both books, and the filing adapter reconciles their rounding.
        mapping = build_canonical_return(report, self._header)
        facts = mapping.canonical.facts.filter(pl.col("table").str.head(7).is_in(_SCOPE))
        unplaced = mapping.unplaced.filter(
            pl.col("template").is_in(["c_02_00", "c07_00", "c08_01"])
            & pl.col("value").ne_missing(0.0)
        )
        return facts, unplaced

    def _refresh(self, result: AggregatedResultBundle, family: str) -> COREPTemplateBundle:
        """Run the existing credit generators over the complete revised ledger."""
        errors: list[str] = []
        results = materialise_results(
            ensure_gross_side_carriers(result.results, available_columns(result.results))
        )
        cols = available_columns(results)
        framework = FRAMEWORK_BASEL_3_1
        sa, irb = self._sa, self._irb
        if family == _SA:
            sa, total = generate_c07_with_total(results, cols, framework, errors)
            if total is not None:
                sa = {C07_00_TOTAL_SHEET_KEY: total, **sa}
        else:
            irb = generate_c08_01(results, cols, framework, errors, totals=True)
        requirements = generate_c02_00(
            results,
            cols,
            framework,
            errors,
            output_floor_config=self._floor,
            output_floor_summary=result.output_floor_summary,
        )
        return COREPTemplateBundle(
            c_02_00=requirements,
            c07_00=sa,
            c08_01=irb,
            c08_02={},
            framework=framework,
            errors=errors,
        )
