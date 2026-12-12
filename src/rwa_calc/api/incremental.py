"""Reprice independent loan scenarios against one in-memory, full-run snapshot.

Detailed calculations reuse pre-aggregation branches, then rebuild portfolio
adjustments and reporting carriers together. A separate summary quote can use
a reconciled projection where changes are additive. Unknown dependencies and
diagnostics go through the ordinary whole-book run.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, fields, replace
from time import perf_counter
from typing import TYPE_CHECKING, Literal, Self
from uuid import uuid4

import polars as pl

from rwa_calc.api._incremental_facilities import (
    FACILITY_TABLES,
    FacilityIndex,
    connected_members,
    index_facilities,
)
from rwa_calc.api._incremental_mixed import prepare_mixed
from rwa_calc.api._incremental_netting import NettingIndex, index_netting
from rwa_calc.api._incremental_protection import (
    PROTECTION_TABLES,
    ProtectionIndex,
    index_protection,
)
from rwa_calc.api._incremental_quote import LoanQuote as LoanQuote
from rwa_calc.api._incremental_quote import prepare_quotes
from rwa_calc.contracts.edges import RAW_TABLE_EDGES, seal
from rwa_calc.domain.enums import PermissionMode

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import date

    from rwa_calc.contracts.bundles import (
        AggregatedResultBundle,
        EquityResultBundle,
        RawDataBundle,
    )
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.contracts.protocols import SACalculatorProtocol
    from rwa_calc.rulebook.resolve import ResolvedRulepack

_LOAN = "loan_reference"
_SOURCE = "source_exposure_reference"
_BORROWER = "counterparty_reference"
_PARENT = "parent_counterparty_reference"
_CHILD = "child_counterparty_reference"
_LOOKUPS = frozenset(
    {
        "counterparties",
        "lending_mappings",
        "ratings",
        "fx_rates",
        "model_permissions",
        *FACILITY_TABLES,
        *PROTECTION_TABLES,
    }
)


@dataclass(frozen=True)
class IncrementalResult:
    """A normal engine result and the execution decision, counted in source loans."""

    result: AggregatedResultBundle
    mode: Literal["incremental", "full", "reused"]
    reason: str
    repriced_loans: int
    reused_loans: int
    baseline_id: str = ""
    config_changed: bool = False


def _unsupported(data: RawDataBundle, config: CalculationConfig) -> str | None:
    """Fail closed for new input types, shared resources and global populations."""
    if (
        config.audit_cache_dir is not None
        or config.spill_edges
        or config.collect_engine == "streaming"
    ):
        return "Audit or spill mode needs a full pipeline run"
    if config.reporting_entity is not None or config.enforce_retail_granularity:
        return "Reporting scope or granularity depends on the whole population"
    if data.errors:
        return "Input diagnostics require a full run"
    for field in fields(data):
        if field.name in _LOOKUPS or field.name in ("loans", "errors"):
            continue
        value = getattr(data, field.name)
        if value is not None and (not isinstance(value, pl.LazyFrame) or value.collect().height):
            return f"Unpartitioned input: {field.name}"
    return None


def _lookup_changes(
    before: RawDataBundle, after: RawDataBundle, protection: ProtectionIndex
) -> pl.Series | None:
    """Allow value edits only on fixed, ordered owner maps. None means rebuild."""
    mutable = {
        "facilities": ("limit",),
        "collateral": ("market_value", "property_ltv"),
        "guarantees": ("amount_covered",),
    }
    owners = dict(protection.owners)
    seeds = [pl.Series(_BORROWER, [], dtype=pl.String)]
    # Even an empty optional table can have different semantics from an
    # absent one. Both snapshots have already passed the type/population gate.
    for field in fields(before):
        name = field.name
        if name in ("loans", "errors"):
            continue
        left = getattr(before, name)
        right = getattr(after, name)
        if left is right:
            continue
        if left is None or right is None:
            return None
        old, new = left.collect(), right.collect()
        if old.equals(new):
            continue
        columns = mutable.get(name)
        if columns is None or not old.drop(columns).equals(new.drop(columns)):
            return None
        affected = old[_BORROWER] if name == "facilities" else owners[name]
        for column in columns:
            seeds.append(affected.filter(old[column].ne_missing(new[column])))
    return pl.concat(seeds)


def _fixed_trading_book(data: RawDataBundle, config: CalculationConfig) -> bool:
    """Admit an unchanged trading book for disjoint SA loan quotes only."""
    if data.ccr is None and data.sft is None:
        return False
    if (
        config.permission_mode != PermissionMode.STANDARDISED
        or config.uses_non_credit_internal_models
    ):
        return False
    if data.ccr is not None and (
        data.ccr.failed_trades is not None or data.ccr.default_fund_contributions is not None
    ):
        return False
    credit = replace(data, ccr=None, sft=None, cva_counterparties=None)
    return _unsupported(credit, config) is None


def _unambiguous(loans: pl.DataFrame) -> bool:
    return (
        not loans[_LOAN].null_count()
        and loans[_LOAN].n_unique() == loans.height
        and not loans[_BORROWER].null_count()
    )


def _changed_balances(before: pl.DataFrame, after: pl.DataFrame) -> pl.Series:
    changed = before["drawn_amount"].ne_missing(after["drawn_amount"]) | before[
        "interest"
    ].ne_missing(after["interest"])
    return after[_BORROWER].filter(changed)


def _changed_borrowers(before: pl.DataFrame, after: pl.DataFrame) -> pl.Series | None:
    """Include both ends of insertions and removals, and compare common terms exactly."""
    seeds: list[pl.Series] = []
    if not before[_LOAN].equals(after[_LOAN]):
        if not _unambiguous(after):
            return None
        retained = before[_LOAN].is_in(after[_LOAN].implode())
        existing = after[_LOAN].is_in(before[_LOAN].implode())
        seeds.extend((before[_BORROWER].filter(~retained), after[_BORROWER].filter(~existing)))
        before = before.filter(retained)
        after = after.filter(existing)
    if not before.drop("drawn_amount", "interest", "ltv").equals(
        after.drop("drawn_amount", "interest", "ltv")
    ):
        return None
    seeds.append(after[_BORROWER].filter(before["ltv"].ne_missing(after["ltv"])))
    return pl.concat([*seeds, _changed_balances(before, after)])


def _neighbours(
    data: RawDataBundle, protection: ProtectionIndex, facilities: FacilityIndex
) -> dict[str, set[str]]:
    """Weak connectivity is a conservative partition only. Hierarchy still prices directed groups."""
    neighbours: dict[str, set[str]] = {}
    for owner, related in protection.connections + facilities.connections:
        neighbours.setdefault(owner, set()).add(related)
        neighbours.setdefault(related, set()).add(owner)
    if data.lending_mappings is not None:
        edges = data.lending_mappings.select(_PARENT, _CHILD).drop_nulls().collect()
        for parent, child in edges.iter_rows():
            neighbours.setdefault(parent, set()).add(child)
            neighbours.setdefault(child, set()).add(parent)
    return neighbours


def _component_calculator() -> SACalculatorProtocol:
    """Evaluate the shared SA plan once before the three branch schema walks."""
    from rwa_calc.engine.materialise import materialise_edge
    from rwa_calc.engine.sa.calculator import SACalculator

    class ComponentCalculator(SACalculator):
        def calculate_unified(
            self,
            exposures: pl.LazyFrame,
            config: CalculationConfig,
            *,
            errors: list[CalculationError] | None = None,
            pack: ResolvedRulepack | None = None,
        ) -> pl.LazyFrame:
            # Only the repriced component is materialised. The default pipeline
            # and full fallbacks retain their ordinary plan and memory profile.
            plan = super().calculate_unified(exposures, config, errors=errors, pack=pack)
            return materialise_edge(plan, config, "incremental_unified_sa")

    return ComponentCalculator()


def _partition(data: RawDataBundle, loans: pl.DataFrame, members: pl.Series) -> RawDataBundle:
    """Keep complete reference tables when a rating may refer to an issuer or an issue."""
    subset = replace(data, loans=seal(loans.lazy(), RAW_TABLE_EDGES["loans"]))
    if data.ratings is not None and data.ratings.collect().height:
        return subset
    subset = replace(
        subset,
        counterparties=seal(
            data.counterparties.filter(pl.col(_BORROWER).is_in(members.implode())),
            RAW_TABLE_EDGES["counterparties"],
        ),
    )
    if data.lending_mappings is not None:
        subset = replace(
            subset,
            lending_mappings=seal(
                data.lending_mappings.filter(pl.col(_PARENT).is_in(members.implode())),
                RAW_TABLE_EDGES["lending_mappings"],
            ),
        )
    return subset


@dataclass(frozen=True)
class _PortfolioAggregator:
    """Substitute the complete pre-floor branches at the normal aggregation boundary."""

    baseline: AggregatedResultBundle
    members: pl.Series
    loan_order: pl.DataFrame

    def _merge(self, old: pl.LazyFrame | None, new: pl.LazyFrame) -> pl.LazyFrame:
        if old is None:
            return new
        # Both inputs are the existing in-memory branch checkpoints. A quote
        # often changes a single contiguous block. Slice and share the rest.
        previous, fresh = old.collect(), new.collect()
        affected = previous[_BORROWER].is_in(self.members.implode())
        positions = affected.arg_true()
        if positions.is_empty() and fresh.is_empty():
            return old
        if (
            len(positions) == fresh.height
            and positions[-1] - positions[0] + 1 == fresh.height
            and previous["exposure_reference"].filter(affected).equals(fresh["exposure_reference"])
        ):
            return pl.concat(
                [previous[: positions[0]], fresh, previous[positions[-1] + 1 :]]
            ).lazy()

        # Insertions, deletions and non-adjacent edits need a new order.
        # Build it from a narrow index, keeping any unexpected rows so the
        # source check can reject them. Gather each wide branch once.
        index = pl.concat(
            [
                previous.select(_SOURCE).with_row_index("_position").filter(~affected),
                fresh.select(_SOURCE).with_row_index("_position", offset=previous.height),
            ]
        )
        order = self.loan_order.join(
            index, on=_SOURCE, how="right", maintain_order="left_right"
        ).get_column("_position")
        return pl.concat([previous, fresh]).gather(order).lazy()

    def aggregate(
        self,
        sa_results: pl.LazyFrame,
        irb_results: pl.LazyFrame,
        slotting_results: pl.LazyFrame,
        equity_bundle: EquityResultBundle | None,
        config: CalculationConfig,
        securitisation_audit: pl.LazyFrame | None = None,
        *,
        securitisation_positions: pl.LazyFrame | None = None,
        pack: ResolvedRulepack | None = None,
        cva_rwa: float = 0.0,
        reporting_context: pl.LazyFrame | None = None,
    ) -> AggregatedResultBundle:
        """Preserve the engine's run-specific rulepack and reporting context."""
        from rwa_calc.engine.aggregator import OutputAggregator

        return OutputAggregator().aggregate(
            sa_results=self._merge(self.baseline.sa_results, sa_results),
            irb_results=self._merge(self.baseline.irb_results, irb_results),
            slotting_results=self._merge(self.baseline.slotting_results, slotting_results),
            equity_bundle=equity_bundle,
            config=config,
            securitisation_audit=securitisation_audit,
            securitisation_positions=securitisation_positions,
            pack=pack,
            cva_rwa=cva_rwa,
            reporting_context=reporting_context,
        )


def _matches_sources(
    result: AggregatedResultBundle, loans: pl.DataFrame, facilities: FacilityIndex
) -> bool:
    """Every uniquely identified leg must trace to a single known loan and borrower."""
    legs = result.results.select(
        "exposure_reference", _SOURCE, _BORROWER, "exposure_type"
    ).collect()
    if (
        legs["exposure_reference"].null_count()
        or legs["exposure_reference"].n_unique() != legs.height
    ):
        return False
    if facilities.sources is not None:
        # Only committed headroom is optional. Its root can produce zero, one
        # or several rows, and a sub-limit can belong to a different borrower.
        identity = [_SOURCE, "exposure_type"]
        direct = legs.filter(pl.col("exposure_type") != "facility_undrawn")
        expected = facilities.sources.filter(pl.col("exposure_type") != "facility_undrawn")
        key = [*identity, _BORROWER]
        return legs.join(facilities.sources, on=identity, how="anti").is_empty() and direct.select(
            key
        ).unique().sort(_SOURCE).equals(expected.select(key).sort(_SOURCE))
    keys = legs.select(pl.col(_SOURCE).alias(_LOAN), _BORROWER)
    if keys.height > loans.height:
        keys = keys.unique()
    expected = loans.select(_LOAN, _BORROWER)
    return keys.height == loans.height and (
        keys.equals(expected) or keys.sort(_LOAN).equals(expected.sort(_LOAN))
    )


class IncrementalCalculator:
    """Run independent scenarios from a fixed, in-memory loan book.

    Construction performs the baseline calculation. Every scenario starts from
    the same frozen inputs, even after a full fallback. Start another session
    to refresh the source data, or publish a new version with ScenarioStore.
    """

    def __init__(self, data: RawDataBundle, config: CalculationConfig) -> None:
        from rwa_calc.engine.materialise import materialise_raw_inputs
        from rwa_calc.engine.pipeline import PipelineOrchestrator

        pinned = materialise_raw_inputs(replace(data, errors=list(data.errors)))
        settings = deepcopy(config)
        baseline = PipelineOrchestrator().run_with_data(pinned, settings)
        self._initialise(pinned, settings, baseline)

    @classmethod
    def _from_verified(
        cls, data: RawDataBundle, config: CalculationConfig, baseline: AggregatedResultBundle
    ) -> Self:
        """Rebuild transient indexes after the store authenticates the pinned calculation."""
        session = cls.__new__(cls)
        session._initialise(data, deepcopy(config), baseline)
        return session

    @property
    def baseline_id(self) -> str:
        """Session identity used to reject cross-session reporting updates."""
        return self._baseline_id

    @property
    def config(self) -> CalculationConfig:
        """Return an independent copy of the scenario's pinned settings."""
        return deepcopy(self._config)

    def _initialise(
        self, data: RawDataBundle, config: CalculationConfig, baseline: AggregatedResultBundle
    ) -> None:
        self._baseline_id = uuid4().hex
        self._config = config
        self._data = data
        self._loans = data.loans.collect()
        self._baseline = baseline
        start = perf_counter()
        fixed_trading = _fixed_trading_book(data, config)
        self._blocked = None if fixed_trading else _unsupported(self._data, self._config)
        if not self._blocked and self._baseline.errors:
            self._blocked = "Baseline diagnostics require a full run"
        netting = index_netting(self._loans) if not self._blocked else None
        if not self._blocked and netting is None:
            self._blocked = "Unsupported netting agreement"
        self._netting = netting or NettingIndex()
        facilities = (
            index_facilities(self._data, self._loans, allow_netting=self._netting.active)
            if not self._blocked
            else None
        )
        if not self._blocked and facilities is None:
            self._blocked = "Unsupported facility, netting or exposure identity"
        self._facilities = facilities or FacilityIndex()
        if not self._blocked and (
            not _unambiguous(self._loans)
            or (
                not fixed_trading
                and not _matches_sources(self._baseline, self._loans, self._facilities)
            )
        ):
            self._blocked = "Loan or exposure identity is ambiguous"
        protection = (
            index_protection(self._data, self._loans, self._facilities)
            if not self._blocked
            else None
        )
        if not self._blocked and protection is None:
            self._blocked = "Unsupported or ambiguous protection dependencies"
        self._protection = protection or ProtectionIndex()
        self._graph = (
            _neighbours(self._data, self._protection, self._facilities) if not self._blocked else {}
        )
        self._graph_seconds = perf_counter() - start
        from rwa_calc.api._incremental_retail import prepare_retail

        if self._config.enforce_retail_granularity and _unambiguous(self._loans):
            self._quotes = prepare_retail(self._data, self._config, self._baseline)
        elif self._blocked or self._netting.active or fixed_trading:
            self._quotes = None
        elif self._facilities.active and not self._facilities.shared_owners:
            self._quotes = prepare_quotes(self._data, self._config, self._baseline, self._graph)
        else:
            self._quotes = prepare_retail(self._data, self._config, self._baseline)
        self._mixed = (
            prepare_mixed(data, config, baseline, self._facilities, self._protection, self._graph)
            if not self._blocked and not self._netting.active and self._quotes is None
            else None
        )
        if fixed_trading and not self._blocked:
            self._blocked = "Detailed CCR or SFT calculation requires the complete book"
        self._index_seconds = perf_counter() - start

    @property
    def graph_seconds(self) -> float:
        """Time checking dependencies and indexing relationships after the baseline."""
        return self._graph_seconds

    @property
    def index_seconds(self) -> float:
        """Total time after baseline pricing, including the graph and quote projection."""
        return self._index_seconds

    def quote_loans(
        self,
        drawn_amounts: Mapping[str, float],
        *,
        pds: Mapping[str, float] | None = None,
        lgds: Mapping[str, float] | None = None,
        maturity_dates: Mapping[str, date] | None = None,
    ) -> LoanQuote:
        """Quote balances and model inputs. PD keys identify borrowers, other keys identify loans."""
        if self._mixed is not None:
            quote = self._mixed.price(
                drawn_amounts, pds=pds, lgds=lgds, maturity_dates=maturity_dates
            )
            if quote is not None:
                return quote
        if self._quotes is not None and not (pds or lgds or maturity_dates):
            quote = self._quotes.price(drawn_amounts)
            if quote is not None:
                return quote
        updated = self.reprice_loans(
            drawn_amounts, pds=pds, lgds=lgds, maturity_dates=maturity_dates
        )
        return LoanQuote.from_result(self._baseline, updated)

    @property
    def baseline(self) -> AggregatedResultBundle:
        """The original complete calculation, with a separate diagnostics list."""
        return replace(self._baseline, errors=list(self._baseline.errors))

    def _full(
        self, data: RawDataBundle, config: CalculationConfig, reason: str
    ) -> IncrementalResult:
        from rwa_calc.engine.pipeline import PipelineOrchestrator

        result = PipelineOrchestrator().run_with_data(data, config)
        return IncrementalResult(
            result,
            "full",
            reason,
            data.loans.collect().height,
            0,
            self.baseline_id,
            config != self._config,
        )

    def _revised_loans(
        self,
        drawn_amounts: Mapping[str, float],
        *,
        pds: Mapping[str, float] | None = None,
        lgds: Mapping[str, float] | None = None,
        maturity_dates: Mapping[str, date] | None = None,
    ) -> RawDataBundle:
        """Apply the complete edit set together, including on the fallback path."""
        amounts = dict(drawn_amounts)
        loans = self._loans
        refs = set(amounts).union(lgds or {}, maturity_dates or {})
        if refs:
            matches = loans[_LOAN].filter(loans[_LOAN].is_in(list(refs)))
            if len(matches) != len(refs) or matches.n_unique() != len(refs):
                raise ValueError("Balance update has unknown or ambiguous loan references")
            for field, changes in (
                ("drawn_amount", amounts),
                ("lgd", lgds),
                ("maturity_date", maturity_dates),
            ):
                if changes:
                    loans = loans.with_columns(
                        pl.col(_LOAN)
                        .replace_strict(
                            dict(changes), default=pl.col(field), return_dtype=loans.schema[field]
                        )
                        .alias(field)
                    )
        ratings = self._data.ratings
        if pds:
            internal = pl.col("rating_type") == "internal"
            if ratings is None:
                raise ValueError("PD update has no internal ratings")
            matched = ratings.filter(internal & pl.col(_BORROWER).is_in(list(pds))).collect()
            if matched.height != len(pds) or matched[_BORROWER].n_unique() != len(pds):
                raise ValueError("PD update has unknown or ambiguous internal ratings")
            ratings = seal(
                ratings.with_columns(
                    pd=pl.when(internal)
                    .then(
                        pl.col(_BORROWER).replace_strict(
                            dict(pds), default=pl.col("pd"), return_dtype=pl.Float64
                        )
                    )
                    .otherwise(pl.col("pd"))
                ),
                RAW_TABLE_EDGES["ratings"],
            )
        return replace(
            self._data, loans=seal(loans.lazy(), RAW_TABLE_EDGES["loans"]), ratings=ratings
        )

    def reprice_loans(
        self,
        drawn_amounts: Mapping[str, float],
        *,
        pds: Mapping[str, float] | None = None,
        lgds: Mapping[str, float] | None = None,
        maturity_dates: Mapping[str, date] | None = None,
    ) -> IncrementalResult:
        """Apply absolute values. PD keys identify borrowers, other keys identify loans."""
        revised = self._revised_loans(
            drawn_amounts, pds=pds, lgds=lgds, maturity_dates=maturity_dates
        )
        if pds or lgds or maturity_dates:
            return self._full(revised, self._config, "Rating or loan terms changed")
        loans = revised.loans.collect()
        return self._calculate(revised, loans, _changed_balances(self._loans, loans))

    def recalculate(
        self, data: RawDataBundle, *, config: CalculationConfig | None = None
    ) -> IncrementalResult:
        """Compare a complete revised snapshot, including reference data, with the baseline."""
        from rwa_calc.engine.materialise import materialise_raw_inputs

        pinned = materialise_raw_inputs(data)
        if config is not None and config != self._config:
            return self._full(pinned, config, "Calculation configuration changed")
        blocked = self._blocked or _unsupported(pinned, self._config)
        if blocked:
            return self._full(pinned, self._config, blocked)
        lookup_changes = _lookup_changes(self._data, pinned, self._protection)
        if lookup_changes is None:
            return self._full(pinned, self._config, "Reference data changed")
        loans = pinned.loans.collect()
        if (
            self._netting.active or self._facilities.active or self._protection.owners
        ) and not loans[_LOAN].equals(self._loans[_LOAN]):
            return self._full(pinned, self._config, "Protected loan population changed")
        seeds = _changed_borrowers(self._loans, loans)
        if seeds is None:
            return self._full(pinned, self._config, "Loan structure or terms changed")
        return self._calculate(pinned, loans, pl.concat([seeds, lookup_changes]))

    def _calculate(
        self, data: RawDataBundle, loans: pl.DataFrame, seeds: pl.Series
    ) -> IncrementalResult:
        from rwa_calc.engine.pipeline import PipelineOrchestrator

        if self._blocked:
            return self._full(data, self._config, self._blocked)
        if not self._netting.accepts(loans):
            return self._full(data, self._config, "Netting agreement or deposit role changed")
        if seeds.is_empty():
            return IncrementalResult(
                self.baseline, "reused", "No changes", 0, loans.height, self.baseline_id
            )
        owners = connected_members(
            set(seeds.to_list()).union(self._facilities.shared_owners), self._graph
        )
        # Some CRM stages initialise carriers even on unprotected loans.
        # Include a complete, unchanged pool when a table would be absent.
        # Count all of its loans as repriced and replace its rows only once.
        added_pool = False
        for _, borrowers in self._protection.owners:
            if not borrowers.is_in(list(owners)).any():
                owners.update(connected_members({borrowers[0]}, self._graph))
                added_pool = True
        members = pl.Series(_BORROWER, list(owners), dtype=pl.String)
        subset = loans.filter(loans[_BORROWER].is_in(members.implode()))
        if subset.is_empty():
            return self._full(data, self._config, "No surviving loans to reprice")
        if subset.height == loans.height:
            if added_pool:
                return self._full(
                    data, self._config, "Keeping protection stages requires all loans"
                )
            return self._full(data, self._config, "All loans affected")
        protected = self._protection.select(data, members)
        if protected is None:
            return self._full(data, self._config, "Partition would skip a protection stage")
        protected = self._facilities.select(protected, members)
        sources = self._facilities.sources
        order = (
            loans.select(pl.col(_LOAN).alias(_SOURCE))
            if sources is None
            else sources.select(_SOURCE)
        )
        aggregator = _PortfolioAggregator(self._baseline, members, order)
        result = PipelineOrchestrator(
            output_aggregator=aggregator, sa_calculator=_component_calculator()
        ).run_with_data(_partition(protected, subset, members), self._config)
        if result.errors or not _matches_sources(result, loans, self._facilities):
            return self._full(data, self._config, "Diagnostics or changed exposure identity")
        return IncrementalResult(
            result,
            "incremental",
            "Repriced affected lending, facility and protection groups",
            subset.height,
            loans.height - subset.height,
            self.baseline_id,
        )
