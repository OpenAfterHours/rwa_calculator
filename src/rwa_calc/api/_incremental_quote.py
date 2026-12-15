"""Bounded, baseline-relative loan quotes with an ordinary ledger fallback."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from typing import TYPE_CHECKING, Literal

import polars as pl

from rwa_calc.api._incremental_facilities import connected_members
from rwa_calc.contracts.edges import RAW_TABLE_EDGES
from rwa_calc.domain.enums import ApproachType, CRMCollateralMethod, PermissionMode

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_calc.api.incremental import IncrementalResult
    from rwa_calc.contracts.bundles import (
        AggregatedResultBundle,
        ELPortfolioSummary,
        OutputFloorSummary,
        RawDataBundle,
    )
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError


@dataclass(frozen=True)
class LoanQuote:
    """Summary only. Diagnostics suppress the numeric quote until the book is clean."""

    mode: Literal["indexed", "incremental", "full", "reused"]
    reason: str
    repriced_loans: int
    reused_loans: int
    total_rwa: float | None
    delta_rwa: float | None
    errors: tuple[CalculationError, ...] = ()
    affected: pl.DataFrame | None = None
    output_floor_summary: OutputFloorSummary | None = None
    el_summary: ELPortfolioSummary | None = None

    @classmethod
    def from_result(cls, base: AggregatedResultBundle, update: IncrementalResult) -> LoanQuote:
        """Use the same output as normal repricing when the shortcut cannot be proven."""
        errors = (*base.errors, *update.result.errors)
        total = delta = None
        if not errors:
            total = _total(update.result)
            delta = total - _total(base)
        return cls(
            update.mode,
            update.reason,
            update.repriced_loans,
            update.reused_loans,
            total,
            delta,
            errors,
            output_floor_summary=update.result.output_floor_summary,
            el_summary=update.result.el_summary,
        )


def _total(result: AggregatedResultBundle) -> float:
    # A binding floor can add RWA even when no modelled leg can carry the shortfall.
    if result.output_floor_summary is not None:
        return result.output_floor_summary.total_rwa_post_floor
    return float(result.results.select(pl.col("rwa_final").sum()).collect().item())


_LOAN = "loan_reference"
_OWNER = "counterparty_reference"
_FAC = "parent_facility_reference"
_AMOUNT = "drawn_amount"
_KEY = "source_exposure_reference"
_CASH = "collateral_reference"
_BEN = "beneficiary_reference"


def _plain_rows(table: str, allowed: set[str], condition: pl.Expr) -> pl.Expr:
    """Ignore only known inert inputs. Even a new optional field must be at its default."""
    defaults = [
        pl.col(name).eq_missing(pl.lit(spec.default, dtype=spec.dtype))
        for name, spec in RAW_TABLE_EDGES[table].columns.items()
        if name not in allowed
    ]
    return pl.all_horizontal(condition, *defaults).fill_null(False)


def _plain(frame: pl.DataFrame, table: str, allowed: set[str], condition: pl.Expr) -> bool:
    return frame.select(_plain_rows(table, allowed, condition).all()).item()


def _corporate_filters() -> dict[str, pl.Expr]:
    """Admit only simple domestic draws whose classification is independent of size."""
    common = {_OWNER, "product_type", "currency", "value_date", "maturity_date"}
    sterling = pl.col("currency") == "GBP"
    return {
        "loans": _plain_rows(
            "loans",
            common | {_LOAN, _AMOUNT, "due_diligence_performed"},
            sterling
            & (pl.col("product_type") == "term_loan")
            & pl.col("due_diligence_performed")
            & (pl.col(_AMOUNT) > 0),
        ),
        "facilities": _plain_rows(
            "facilities",
            common | {"facility_reference", "limit", "is_revolving", "risk_type"},
            sterling
            & pl.col("is_revolving")
            & (pl.col("product_type") == "revolving_credit_facility")
            & (pl.col("risk_type") == "OC")
            & (pl.col("limit") > 0),
        ),
        "counterparties": _plain_rows(
            "counterparties",
            {_OWNER, "counterparty_name", "entity_type", "country_code", "annual_revenue"},
            (pl.col("entity_type") == "corporate")
            & (pl.col("country_code") == "GB")
            & (pl.col("annual_revenue") > 0),
        ),
        "facility_mappings": _plain_rows(
            "facility_mappings",
            {_FAC, "child_reference", "child_type"},
            pl.col("child_type") == "loan",
        ),
    }


def _claims(data: RawDataBundle) -> pl.DataFrame | None:
    """Collect each loan's claims without duplicating its facility utilisation."""
    if data.collateral is None and data.collateral_links is None:
        return pl.DataFrame(
            schema={
                _LOAN: pl.String,
                "_claims": pl.List(
                    pl.Struct(
                        {
                            _CASH: pl.String,
                            "priority": pl.Int64,
                            "max_pledge_amount": pl.Float64,
                            "_value": pl.Float64,
                        }
                    )
                ),
            }
        )
    if data.collateral is None or data.collateral_links is None:
        return None
    cash, links = data.collateral.collect(), data.collateral_links.collect()
    if not cash.height or not _plain(
        cash,
        "collateral",
        {
            _CASH,
            "collateral_type",
            "currency",
            "market_value",
            "beneficiary_type",
            _BEN,
            "is_eligible_financial_collateral",
        },
        (pl.col("currency") == "GBP")
        & (pl.col("collateral_type") == "cash")
        & pl.col("is_eligible_financial_collateral")
        & (pl.col("beneficiary_type") == "loan")
        & (pl.col("market_value") > 0),
    ):
        return None
    if not _plain(
        links,
        "collateral_links",
        {_CASH, _BEN, "beneficiary_type", "priority", "max_pledge_amount"},
        (pl.col("beneficiary_type") == "loan")
        & pl.col("priority").is_not_null()
        & (pl.col("max_pledge_amount").fill_null(0) >= 0),
    ):
        return None
    if (
        links.n_unique([_CASH, _BEN]) != links.height
        or links.n_unique([_CASH, "priority"]) != links.height
        or cash.join(links, on=[_CASH, _BEN], how="anti").height
    ):
        return None
    return (
        links.join(
            cash.select(_CASH, pl.col("market_value").alias("_value")),
            on=_CASH,
        )
        .group_by(pl.col(_BEN).alias(_LOAN))
        .agg(pl.struct(_CASH, "priority", "max_pledge_amount", "_value").alias("_claims"))
    )


def _project(rows: pl.DataFrame) -> pl.DataFrame | None:
    """Price all competing claims together, including any headroom that disappears."""
    from rwa_calc.engine.crm.link_allocation import CollateralLinkAllocator
    from rwa_calc.engine.hierarchy.facility_undrawn import _exceeds_headroom_dust
    from rwa_calc.engine.kernels import polars_plugins
    from rwa_calc.engine.sa.factors_output import calculate_rwa

    utilisation = (
        rows.filter(pl.col(_FAC).is_not_null())
        .group_by(_FAC)
        .agg(
            pl.col(_AMOUNT).sum(),
            pl.col("limit").first(),
            pl.col("facility_ccf").first(),
            pl.col("facility_rw").first(),
            pl.col("facility_rwa").first(),
        )
    )
    residual = pl.col("limit") - pl.col(_AMOUNT)
    if utilisation.select(
        ((residual < 0) | ((residual > 0) & pl.col("facility_ccf").is_null())).any()
    ).item():
        # Over-limit drawings and unproven commitment terms need the full hierarchy.
        return None
    undrawn = utilisation.select(
        pl.col(_FAC).alias(_KEY),
        pl.when(_exceeds_headroom_dust(residual, pl.col("limit")))
        .then(residual * pl.col("facility_ccf"))
        .otherwise(0.0)
        .alias("ead_final"),
        pl.col("facility_rw").fill_null(0.0).alias("risk_weight"),
        pl.col("facility_rwa").fill_null(0.0).alias("previous_rwa"),
    )
    claims = (
        rows.lazy()
        .filter(pl.col("_claims").is_not_null())
        .explode("_claims", empty_as_null=False)
        .unnest("_claims")
        .select(
            _CASH,
            "priority",
            "max_pledge_amount",
            "_value",
            pl.lit("loan").alias("beneficiary_type"),
            pl.col(_LOAN).alias(_BEN),
            pl.col(_AMOUNT).alias("_demand"),
            pl.lit(0.0).alias("_metric"),
        )
    )
    # Every priority is unique within the pool. The ranking metric cannot break a tie.
    # Count actual claims in the indexed rows, including several per loan.
    # Do not run the explode or the sorted allocation twice to select a kernel.
    claim_count = (
        int(rows["_claims"].list.len().sum()) if polars_plugins.plugin_library() is not None else 0
    )
    allocated, missing = CollateralLinkAllocator._allocate_slices(claims, claim_count=claim_count)
    if missing:
        return None
    cover = (
        allocated.filter(pl.col("_slice") > 1e-9)
        .group_by(pl.col(_BEN).alias(_LOAN))
        .agg(pl.col("_slice").sum())
    )
    loans = (
        rows.lazy()
        .join(cover, on=_LOAN, how="left")
        .select(
            pl.col(_LOAN).alias(_KEY),
            (pl.col(_AMOUNT) - pl.col("_slice").fill_null(0.0))
            .clip(lower_bound=0)
            .alias("ead_final"),
            "risk_weight",
            "previous_rwa",
        )
    )
    priced = (
        calculate_rwa(pl.concat([loans, undrawn.lazy()]))
        .select(_KEY, "previous_rwa", "ead_final", pl.col("rwa_pre_factor").alias("rwa_final"))
        .collect()
    )
    if not priced["rwa_final"].is_finite().fill_null(False).all():
        return None
    return priced


@dataclass(frozen=True)
class QuoteIndex:
    """One narrow row per loan. Scenario lookup touches only the affected components."""

    rows: pl.DataFrame
    positions: dict[str, int]
    by_owner: dict[str, list[int]]
    graph: dict[str, set[str]]
    total: float

    def price(self, amounts: Mapping[str, float]) -> LoanQuote | None:
        """Return None to fall back to the engine if terms cannot be held constant."""
        changes: dict[str, float] = {}
        for ref, value in amounts.items():
            pos = self.positions.get(ref)
            if pos is None:
                raise ValueError("Balance update has unknown or ambiguous loan references")
            if not isfinite(value) or value <= 0:
                return None
            if value != self.rows[_AMOUNT][pos]:
                changes[ref] = float(value)
        if not changes:
            return LoanQuote("reused", "No changes", 0, self.rows.height, self.total, 0.0)

        owners = {self.rows[_OWNER][self.positions[ref]] for ref in changes}
        members = connected_members(owners, self.graph)
        indices = sorted(i for owner in members for i in self.by_owner.get(owner, ()))
        selected = self.rows.gather(indices).with_columns(
            pl.col(_LOAN).replace_strict(changes, default=pl.col(_AMOUNT)).alias(_AMOUNT)
        )
        legs = _project(selected)
        if legs is None:
            return None
        delta = float((legs["rwa_final"] - legs["previous_rwa"]).sum())
        total = self.total + delta
        if not isfinite(total) or total < 0:
            return None
        return LoanQuote(
            "indexed",
            "Reallocated linked cash and undrawn commitments",
            selected.height,
            self.rows.height - selected.height,
            total,
            delta,
            affected=legs,
        )


def prepare_quotes(
    data: RawDataBundle,
    config: CalculationConfig,
    baseline: AggregatedResultBundle,
    graph: dict[str, set[str]],
    *,
    rebuild_controls: bool = False,
) -> QuoteIndex | None:
    """Build the optional quote projection only after a successful full calculation."""
    if (
        not config.is_basel_3_1
        or config.permission_mode != PermissionMode.STANDARDISED
        or config.base_currency != "GBP"
        or config.uses_non_credit_internal_models
        or config.output_floor.gcra_amount != 0
        or config.output_floor.sa_t2_credit != 0
        or config.output_floor.art_40_deductions != 0
        or config.crm_collateral_method != CRMCollateralMethod.COMPREHENSIVE
        or not config.enable_collateral_link_splitting
        or any(
            t is not None and t.collect().height
            for t in (
                data.guarantees,
                data.ratings,
                data.model_permissions,
                data.contingents,
                data.lending_mappings,
                data.fx_rates,
            )
        )
    ):
        return None
    floor = baseline.output_floor_summary
    if floor is None or (
        not rebuild_controls and (floor.portfolio_floor_binding or floor.of_adj != 0)
    ):
        return None
    ledger = baseline.results.select(
        _KEY,
        "exposure_type",
        "approach_applied",
        "exposure_class",
        "is_sme",
        "risk_weight",
        "ccf",
        "ead_final",
        "rwa_final",
    ).collect()
    eligible = (
        (pl.col("approach_applied") == ApproachType.SA.value)
        & (pl.col("exposure_class") == "corporate")
        & ~pl.col("is_sme")
        & pl.col("risk_weight").is_finite()
    )
    if (
        ledger[_KEY].n_unique() != ledger.height
        or not ledger.select(eligible.fill_null(False).all()).item()
    ):
        return None
    if not all(
        getattr(data, name).select(expr.all()).collect().item()
        for name, expr in _corporate_filters().items()
    ):
        return None
    claims = _claims(data)
    if claims is None:
        return None
    from rwa_calc.engine.ccf import sa_ccf_expression

    facility = (
        data.facilities.select(
            pl.col("facility_reference").alias(_FAC),
            "limit",
            sa_ccf_expression(is_basel_3_1=config.is_basel_3_1).alias("_commitment_ccf"),
        )
        .collect()
        .join(
            ledger.filter(pl.col("exposure_type") == "facility_undrawn").select(
                pl.col(_KEY).alias(_FAC),
                pl.col("ccf").alias("facility_ccf"),
                pl.col("risk_weight").alias("facility_rw"),
                pl.col("rwa_final").alias("facility_rwa"),
            ),
            on=_FAC,
            how="left",
        )
    )
    mapping = data.facility_mappings.select(_FAC, pl.col("child_reference").alias(_LOAN)).collect()
    if facility.join(mapping, on=_FAC, how="anti").height:
        return None
    rows = (
        data.loans.select(_LOAN, _OWNER, _AMOUNT)
        .collect()
        .join(
            ledger.select(
                pl.col(_KEY).alias(_LOAN), "risk_weight", pl.col("rwa_final").alias("previous_rwa")
            ),
            on=_LOAN,
            how="left",
        )
        .join(mapping, on=_LOAN, how="left")
        .join(facility, on=_FAC, how="left")
        .join(claims, on=_LOAN, how="left")
        # A fully drawn line has no baseline headroom leg. In this restricted
        # profile the same unrated, non-SME borrower owns the OC commitment
        # and the draw. No protection applies directly to its undrawn amount.
        .with_columns(
            facility_ccf=pl.coalesce("facility_ccf", "_commitment_ccf"),
            facility_rw=pl.coalesce("facility_rw", "risk_weight"),
        )
        .drop("_commitment_ccf")
    )
    # Reconcile every exposure, including fully covered loans. Total-only checks
    # would miss offsetting allocation errors between borrowers with the same RW.
    projected = _project(rows)
    if projected is None:
        return None
    fields = [_KEY, "ead_final", "rwa_final"]
    if (
        not projected.select(fields)
        .sort(_KEY)
        .equals(
            ledger.select(fields)
            .join(facility.select(pl.col(_FAC).alias(_KEY)), on=_KEY, how="full", coalesce=True)
            .fill_null(0.0)
            .sort(_KEY)
        )
    ):
        return None
    positions = {ref: i for i, ref in enumerate(rows[_LOAN])}
    by_owner: dict[str, list[int]] = defaultdict(list)
    for i, owner in enumerate(rows[_OWNER]):
        by_owner[owner].append(i)
    return QuoteIndex(rows, positions, by_owner, graph, _total(baseline))
