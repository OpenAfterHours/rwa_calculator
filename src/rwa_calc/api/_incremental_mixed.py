"""Route a proposal only when every edited loan has a reconciled projection."""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.api._incremental_facilities import connected_members
from rwa_calc.api._incremental_quote import (
    LoanQuote,
    QuoteIndex,
    _corporate_filters,
    _total,
    prepare_quotes,
)
from rwa_calc.api._incremental_retail import RetailQuoteIndex, _retail_filters, prepare_retail
from rwa_calc.contracts.config import IRBPermissions
from rwa_calc.contracts.edges import AGGREGATOR_EXIT_EDGE, RAW_TABLE_EDGES, seal
from rwa_calc.domain.enums import ApproachType, PermissionMode

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import date

    from rwa_calc.api._incremental_facilities import FacilityIndex
    from rwa_calc.api._incremental_irb import IRBQuoteIndex
    from rwa_calc.api._incremental_protection import ProtectionIndex
    from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle
    from rwa_calc.contracts.config import CalculationConfig

_OWNER = "counterparty_reference"
_KEY = "source_exposure_reference"


@dataclass(frozen=True)
class MixedIndex:
    """SA components are additive only when the portfolio controls permit it."""

    standardised: tuple[QuoteIndex | RetailQuoteIndex, ...]
    irb: IRBQuoteIndex | None
    total: float
    count: int

    def price(
        self,
        amounts: Mapping[str, float],
        *,
        pds: Mapping[str, float] | None = None,
        lgds: Mapping[str, float] | None = None,
        maturity_dates: Mapping[str, date] | None = None,
    ) -> LoanQuote | None:
        remaining = dict(amounts)
        legs: list[pl.DataFrame] = []
        repriced = 0
        delta = 0.0
        for index in self.standardised:
            changes = {ref: remaining.pop(ref) for ref in list(remaining) if ref in index.positions}
            if not changes:
                continue
            proposal = index.price(changes)
            if proposal is None or proposal.delta_rwa is None:
                return None
            if proposal.affected is not None:
                legs.append(
                    proposal.affected.select(_KEY, "previous_rwa", "ead_final", "rwa_final")
                )
            repriced += proposal.repriced_loans
            delta += proposal.delta_rwa

        affected = pl.concat(legs) if legs else None
        if self.irb is not None:
            return self.irb.price(
                remaining,
                pds=pds,
                lgds=lgds,
                maturity_dates=maturity_dates,
                sa_changes=affected,
                sa_repriced=repriced,
            )
        if remaining or pds or lgds or maturity_dates:
            # Retry the entire proposal, including edits already projected above.
            return None
        total = self.total + delta
        if not isfinite(total) or total < 0:
            return None
        return LoanQuote(
            "indexed" if repriced else "reused",
            "Repriced independent SA components" if repriced else "No changes",
            repriced,
            self.count - repriced,
            total,
            delta,
            affected=affected,
        )


def _eligible_owners(
    data: RawDataBundle,
    baseline: AggregatedResultBundle,
    facilities: FacilityIndex,
    protection: ProtectionIndex,
    graph: dict[str, set[str]],
    *,
    retail: bool,
) -> set[str]:
    """Remove the entire connected component of every unsupported owner."""
    filters = _retail_filters() if retail else _corporate_filters()
    loans, people = data.loans.collect(), data.counterparties.collect()
    owners = set(people.filter(filters["counterparties"])[_OWNER])
    if not owners:
        return set()
    excluded = set(people[_OWNER]) - owners
    bad = ~filters["loans"]
    if retail:
        bad |= pl.col(_OWNER).is_duplicated()
    excluded.update(loans.filter(bad)[_OWNER])
    excluded.update(facilities.shared_owners)
    # Synthetic exposures may share an obligor with a loan. Exclude all
    # participants even when no trading row survived in the final ledger.
    if data.ccr is not None:
        excluded.update(data.ccr.netting_sets.netting_sets.collect()[_OWNER])
    if data.sft is not None:
        excluded.update(data.sft.trades.sft_trades.collect()[_OWNER])
    if data.cva_counterparties is not None:
        excluded.update(data.cva_counterparties.collect()[_OWNER])
    if data.lending_mappings is not None:
        lending = data.lending_mappings.collect()
        excluded.update(lending["parent_counterparty_reference"])
        excluded.update(lending["child_counterparty_reference"])
    for frame in (data.contingents, data.ratings):
        if frame is not None:
            excluded.update(frame.collect()[_OWNER])
    fac = data.facilities.collect()
    if retail:
        excluded.update(fac[_OWNER])
    else:
        excluded.update(fac.filter(~filters["facilities"])[_OWNER])
        if facilities.mapping_owners is not None:
            rejected = (
                data.facility_mappings.select(~filters["facility_mappings"]).collect().to_series()
            )
            excluded.update(facilities.mapping_owners.filter(rejected))
    for table, borrowers in protection.owners:
        if retail or table == "guarantees":
            excluded.update(borrowers)
        elif table == "collateral":
            items = getattr(data, table).collect()
            excluded.update(borrowers.filter(items["collateral_type"] != "cash"))
    ledger = baseline.results.select(
        _OWNER, "approach_applied", "is_sme", "exposure_class"
    ).collect()
    valid = pl.col("approach_applied") == ApproachType.SA.value
    if not retail:
        valid &= ~pl.col("is_sme") & (pl.col("exposure_class") == "corporate")
    excluded.update(ledger.filter(~valid.fill_null(False))[_OWNER])
    return owners - connected_members(excluded, graph)


def _subset(
    data: RawDataBundle,
    baseline: AggregatedResultBundle,
    members: set[str],
    facilities: FacilityIndex,
    protection: ProtectionIndex,
) -> tuple[RawDataBundle, AggregatedResultBundle]:
    """Select only validated SA inputs. Keep the full portfolio control totals."""
    owners = pl.Series(_OWNER, sorted(members), dtype=pl.String)
    keep = pl.col(_OWNER).is_in(owners.implode())
    component = facilities.select(data, owners)
    pools = {}
    for name, borrowers in protection.owners:
        mask = borrowers.is_in(owners.implode())
        if mask.any():
            pools[name] = seal(getattr(data, name).filter(mask), RAW_TABLE_EDGES[name])
    subset = replace(
        component,
        loans=seal(data.loans.filter(keep), RAW_TABLE_EDGES["loans"]),
        counterparties=seal(data.counterparties.filter(keep), RAW_TABLE_EDGES["counterparties"]),
        collateral=pools.get("collateral"),
        collateral_links=pools.get("collateral_links"),
        guarantees=None,
        contingents=None,
        ratings=None,
        lending_mappings=None,
        model_permissions=None,
        # Both SA profiles require GBP inputs, GBP collateral and a GBP
        # calculation. Foreign-currency components were excluded as a unit.
        fx_rates=None,
        ccr=None,
        sft=None,
        cva_counterparties=None,
    )
    return subset, replace(
        baseline, results=seal(baseline.results.filter(keep), AGGREGATOR_EXIT_EDGE)
    )


def prepare_mixed(
    data: RawDataBundle,
    config: CalculationConfig,
    baseline: AggregatedResultBundle,
    facilities: FacilityIndex,
    protection: ProtectionIndex,
    graph: dict[str, set[str]],
) -> MixedIndex | None:
    """Prepare at most one batch per profile. Never run the pipeline per borrower."""
    from rwa_calc.api._incremental_irb import prepare_irb

    floor = baseline.output_floor_summary
    if not config.is_basel_3_1 or floor is None or config.enforce_retail_granularity:
        return None
    irb = prepare_irb(data, config, baseline, graph)
    if irb is None and (
        config.permission_mode != PermissionMode.STANDARDISED
        or floor.portfolio_floor_binding
        or floor.of_adj != 0
    ):
        return None
    indexes: list[QuoteIndex | RetailQuoteIndex] = []
    settings = (
        replace(
            config, permission_mode=PermissionMode.STANDARDISED, irb_permissions=IRBPermissions()
        )
        if irb
        else config
    )
    for retail in (False, True):
        members = _eligible_owners(data, baseline, facilities, protection, graph, retail=retail)
        if not members:
            continue
        subset, ledger = _subset(data, baseline, members, facilities, protection)
        if not subset.loans.limit(1).collect().height:
            continue
        candidate = (
            prepare_retail(subset, settings, ledger, rebuild_controls=irb is not None)
            if retail
            else prepare_quotes(subset, settings, ledger, graph, rebuild_controls=irb is not None)
        )
        if candidate is not None:
            indexes.append(candidate)
    if irb is None and not indexes:
        return None
    return MixedIndex(tuple(indexes), irb, _total(baseline), data.loans.collect().height)
