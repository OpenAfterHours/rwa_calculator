"""Baseline-relative quotes for performing corporate IRB term loans.

Keep the production IRB formula chain, including its native normal-distribution
expressions. Only a proven fixed SA-equivalent risk weight is carried forward.
Expected loss, capital-tier inputs and floor allocation are portfolio operations.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.api._incremental_facilities import connected_members
from rwa_calc.api._incremental_quote import LoanQuote, _plain
from rwa_calc.domain.enums import ApproachType, ExposureClass, PermissionMode

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import date

    from rwa_calc.contracts.bundles import (
        AggregatedResultBundle,
        ELPortfolioSummary,
        OutputFloorSummary,
        RawDataBundle,
    )
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.rulebook.resolve import ResolvedRulepack

_KEY = "source_exposure_reference"
_OWNER = "counterparty_reference"
_LOAN = "loan_reference"
_APPROACH = "approach_applied"
_SA = ApproachType.SA.value
_IRB = [ApproachType.FIRB.value, ApproachType.AIRB.value]
_VALUES = [
    "ead_final",
    "sa_rwa",
    "pd_floored",
    "lgd_floored",
    "maturity",
    "expected_loss",
    "el_after_adjustment",
    "el_shortfall",
    "el_excess",
    "rwa_final",
]


def _isolated(
    data: RawDataBundle, loans: pl.DataFrame, owners: set[str], graph: dict[str, set[str]]
) -> bool:
    """A change within the group must not alter any SA, facility or protection leg."""
    group = connected_members(owners, graph)
    sources = set(loans[_LOAN])
    if data.loans.filter(pl.col(_OWNER).is_in(group)).select(pl.len()).collect().item() != len(
        sources
    ):
        return False
    for frame in (data.facilities, data.contingents):
        if (
            frame is not None
            and frame.filter(pl.col(_OWNER).is_in(group)).limit(1).collect().height
        ):
            return False
    for frame in (data.collateral, data.collateral_links, data.guarantees):
        if (
            frame is not None
            and frame.filter(pl.col("beneficiary_reference").is_in(sources | group))
            .limit(1)
            .collect()
            .height
        ):
            return False
    return True


def _plain_inputs(
    data: RawDataBundle,
    config: CalculationConfig,
    terms: pl.DataFrame,
    graph: dict[str, set[str]],
) -> bool:
    """One active issuer model rating, no managed retail or non-standard loan features."""
    if data.ratings is None:
        return False
    owners = set(terms[_OWNER])
    loans = data.loans.filter(pl.col(_LOAN).is_in(terms[_KEY].implode())).collect()
    borrowers = data.counterparties.filter(pl.col(_OWNER).is_in(owners)).collect()
    ratings = data.ratings.filter(pl.col(_OWNER).is_in(owners)).collect()
    if (
        loans.height != terms.height
        or borrowers.height != len(owners)
        or borrowers[_OWNER].n_unique() != len(owners)
        or ratings.height != len(owners)
        or ratings[_OWNER].n_unique() != len(owners)
        or not _isolated(data, loans, owners, graph)
    ):
        return False
    return (
        _plain(
            loans,
            "loans",
            {
                _LOAN,
                _OWNER,
                "currency",
                "value_date",
                "maturity_date",
                "book_code",
                "drawn_amount",
                "due_diligence_performed",
                "product_type",
                "lgd",
            },
            (pl.col("currency") == "GBP")
            & (pl.col("product_type").is_in(["term_loan", "TERM"]))
            & pl.col("due_diligence_performed")
            & (pl.col("maturity_date") > pl.col("value_date"))
            & (pl.col("drawn_amount") > 0)
            & pl.col("drawn_amount").is_finite(),
        )
        and _plain(
            borrowers,
            "counterparties",
            {
                _OWNER,
                "counterparty_name",
                "entity_type",
                "country_code",
                "annual_revenue",
                "borrower_income_currency",
            },
            (pl.col("entity_type") == "corporate")
            & (pl.col("country_code") == "GB")
            & (pl.col("borrower_income_currency").fill_null("GBP") == "GBP")
            & ~pl.col("is_managed_as_retail")
            & (pl.col("annual_revenue") > 0)
            & pl.col("annual_revenue").is_finite(),
        )
        and _plain(
            ratings,
            "ratings",
            {_OWNER, "rating_reference", "rating_type", "pd", "rating_date", "model_id"},
            (pl.col("rating_type") == "internal")
            & (pl.col("rating_date") <= config.reporting_date)
            & pl.col("model_id").is_not_null()
            & pl.col("pd").is_between(0, 1, closed="none"),
        )
        and terms.select(_OWNER, "pd", "model_id")
        .unique()
        .sort(_OWNER)
        .equals(ratings.select(_OWNER, "pd", "model_id").sort(_OWNER))
    )


def _project(
    rows: pl.DataFrame,
    config: CalculationConfig,
    pack: ResolvedRulepack,
) -> pl.DataFrame | None:
    """Refresh the IRB chain from fixed unsecured terms, deriving maturity afresh."""
    from rwa_calc.engine.irb.calculator import IRBCalculator
    from rwa_calc.engine.sa.factors_output import calculate_rwa

    # The IRB branch seal drops this CRM-only flag. This is a proven unsecured loan.
    # EAD under either approach is the draw, and the corporate SA weight is fixed.
    inputs = (
        rows.lazy()
        .drop("maturity")
        .with_columns(
            pl.lit(False).alias("re_collateral_may_be_residential"),
            pl.col("risk_weight_pre_currency_mismatch").alias("risk_weight"),
            pl.col("drawn_amount").alias("ead_final"),
            pl.col("drawn_amount").alias("ead_for_crm"),
            pl.when(pl.col(_APPROACH) == ApproachType.AIRB.value)
            .then(pl.col("lgd_input"))
            .alias("lgd"),
            pl.col("pd").alias("internal_pd"),
        )
    )
    inputs = calculate_rwa(inputs).with_columns(pl.col("rwa_pre_factor").alias("sa_rwa"))
    errors: list[CalculationError] = []
    priced = (
        IRBCalculator()
        .calculate_branch(inputs, config, pack=pack, errors=errors)
        .select(_KEY, *_VALUES)
        .collect()
    )
    if (
        errors
        or not priced.select(
            pl.all_horizontal(pl.col(_VALUES).is_finite()).fill_null(False).all()
        ).item()
    ):
        return None
    return priced


def _controls(
    ledger: pl.DataFrame,
    config: CalculationConfig,
    pack: ResolvedRulepack,
    floor: OutputFloorSummary,
) -> tuple[pl.LazyFrame, ELPortfolioSummary | None, OutputFloorSummary]:
    """Recompute the same pre-floor EL netting and floor as the production aggregator."""
    from rwa_calc.engine.aggregator._el_summary import compute_el_portfolio_summary
    from rwa_calc.engine.aggregator._floor import (
        apply_floor_with_impact,
        compute_of_adj,
        gcra_cap_base,
    )
    from rwa_calc.engine.aggregator.aggregator import _capital_tier_inputs

    rows = ledger.lazy()
    el = compute_el_portfolio_summary(rows.filter(pl.col(_APPROACH).is_in(_IRB)))
    settings = config.output_floor
    t2, cet1 = _capital_tier_inputs(el, settings)
    adjustment, capped = compute_of_adj(
        t2,
        cet1,
        settings.gcra_amount,
        settings.sa_t2_credit,
        gcra_cap_base(rows, set(ledger.columns)),
        pack=pack,
    )
    result, _, summary = apply_floor_with_impact(
        rows,
        rows,
        floor.floor_pct,
        of_adj=adjustment,
        irb_t2_credit=t2,
        irb_cet1_deduction=cet1,
        gcra_amount=capped,
        sa_t2_credit=settings.sa_t2_credit,
        cva_rwa=floor.cva_rwa,
    )
    return result, el, summary


def _sa_updates(
    ledger: pl.DataFrame, changes: pl.DataFrame, facilities: frozenset[str]
) -> pl.DataFrame | None:
    """Match independently priced SA changes, including headroom appearing from zero."""
    if changes[_KEY].n_unique() != changes.height or changes[_KEY].null_count():
        return None
    previous = ledger.select(_KEY, _APPROACH, pl.col("previous_rwa").alias("_previous"))
    valid = (
        changes.join(previous, on=_KEY, how="left")
        .select(
            (
                (
                    (pl.col(_APPROACH) == _SA)
                    | (pl.col(_APPROACH).is_null() & pl.col(_KEY).is_in(facilities))
                )
                & (pl.col("_previous").fill_null(0) == pl.col("previous_rwa"))
                & pl.col("ead_final").is_finite()
                & pl.col("rwa_final").is_finite()
            )
            .fill_null(False)
            .all()
        )
        .item()
    )
    if not valid:
        return None
    changed = changes.select(
        _KEY,
        "previous_rwa",
        "ead_final",
        "rwa_final",
        pl.lit(_SA).alias(_APPROACH),
        pl.col("rwa_final").alias("sa_rwa"),
    )
    return ledger.update(changed, on=_KEY, how="full", maintain_order="left_right")


@dataclass(frozen=True)
class IRBQuoteIndex:
    """Price only edited IRB loans, then rebalance a narrow pre-floor portfolio."""

    terms: pl.DataFrame
    ledger: pl.DataFrame
    positions: dict[str, int]
    by_owner: dict[str, list[int]]
    ledger_positions: pl.Series
    facilities: frozenset[str]
    config: CalculationConfig
    pack: ResolvedRulepack
    floor: OutputFloorSummary
    el: ELPortfolioSummary
    loan_count: int

    def _edited(
        self,
        amounts: Mapping[str, float],
        pds: Mapping[str, float],
        lgds: Mapping[str, float],
        maturity_dates: Mapping[str, date],
    ) -> pl.DataFrame | None:
        if (
            not (amounts.keys() | lgds.keys() | maturity_dates.keys()) <= self.positions.keys()
            or not pds.keys() <= self.by_owner.keys()
            or any(not isfinite(v) or v <= 0 for v in amounts.values())
            or any(not 0 < v < 1 for v in pds.values())
            or any(
                not 0 < v <= 1
                or self.terms[_APPROACH][self.positions[k]] != ApproachType.AIRB.value
                for k, v in lgds.items()
            )
            or any(
                v <= self.terms["value_date"][self.positions[k]] for k, v in maturity_dates.items()
            )
        ):
            return None
        changed = {
            self.positions[ref]
            for values, col in (
                (amounts, "drawn_amount"),
                (lgds, "lgd_input"),
                (maturity_dates, "maturity_date"),
            )
            for ref, value in values.items()
            if self.terms[col][self.positions[ref]] != value
        }
        changed.update(
            pos
            for owner, pd in pds.items()
            for pos in self.by_owner[owner]
            if self.terms["pd"][pos] != pd
        )
        if not changed:
            return self.terms.head(0)
        edits = [
            pl.col(key)
            .replace_strict(mapping, default=pl.col(column), return_dtype=self.terms.schema[column])
            .alias(column)
            for key, column, mapping in (
                (_KEY, "drawn_amount", amounts),
                (_KEY, "lgd_input", lgds),
                (_OWNER, "pd", pds),
                (_KEY, "maturity_date", maturity_dates),
            )
            if mapping
        ]
        return self.terms.gather(sorted(changed)).with_columns(edits)

    def price(
        self,
        amounts: Mapping[str, float],
        *,
        pds: Mapping[str, float] | None = None,
        lgds: Mapping[str, float] | None = None,
        maturity_dates: Mapping[str, date] | None = None,
        sa_changes: pl.DataFrame | None = None,
        sa_repriced: int = 0,
    ) -> LoanQuote | None:
        """A PD edit covers every loan of its borrower. Other edits are loan-specific."""
        edited = self._edited(amounts, pds or {}, lgds or {}, maturity_dates or {})
        if edited is None:
            return None
        total = self.floor.total_rwa_post_floor
        ledger = self.ledger
        keys = edited[_KEY]
        if edited.height:
            projected = _project(edited, self.config, self.pack)
            if projected is None:
                return None
            # Scatter into fresh series at the stored positions. A hash join would
            # rebuild the source index and copy unrelated columns on every quote.
            locations = self.ledger_positions.gather([self.positions[k] for k in keys])
            ledger = ledger.with_columns(
                ledger[name].clone().scatter(locations, projected[name]) for name in _VALUES
            )
        if sa_changes is not None:
            updated = _sa_updates(ledger, sa_changes, self.facilities)
            if updated is None:
                return None
            ledger = updated
            keys = pl.concat([keys, sa_changes[_KEY]])
        if not keys.len():
            return LoanQuote(
                "reused",
                "No changes",
                0,
                self.loan_count,
                total,
                0.0,
                output_floor_summary=self.floor,
                el_summary=self.el,
            )
        priced, el, floor = _controls(ledger, self.config, self.pack, self.floor)
        new_total = floor.total_rwa_post_floor
        if el is None or not isfinite(new_total) or new_total < 0:
            return None
        # A binding floor can move final RWA on unedited borrowers too.
        affected = priced.filter(
            pl.col(_KEY).is_in(keys.implode()) | (pl.col("rwa_final") != pl.col("previous_rwa"))
        ).collect()
        count = edited.height + sa_repriced
        return LoanQuote(
            "indexed",
            "Repriced corporate IRB terms and rebuilt portfolio EL and floor",
            count,
            self.loan_count - count,
            new_total,
            new_total - total,
            affected=affected,
            output_floor_summary=floor,
            el_summary=el,
        )


def prepare_irb(
    data: RawDataBundle,
    config: CalculationConfig,
    baseline: AggregatedResultBundle,
    graph: dict[str, set[str]],
) -> IRBQuoteIndex | None:
    """Admit only a complete, clean, independently reconciling IRB/SA ledger."""
    floor = baseline.output_floor_summary
    if (
        config.permission_mode != PermissionMode.IRB
        or not config.is_basel_3_1
        or config.base_currency != "GBP"
        or config.enforce_retail_granularity
        or baseline.errors
        or data.errors
        or baseline.irb_results is None
        or baseline.el_summary is None
        or floor is None
        or floor.facility_share_metric_used is not None
        or not isfinite(floor.total_rwa_post_floor)
    ):
        return None
    # These are the already materialised, shared Arrow buffers. Keep the branch
    # schema intact for the engine and gather only the requested rows per quote.
    terms = baseline.irb_results.collect()
    if terms.is_empty():
        return None
    eligible = (
        pl.col(_APPROACH).is_in(_IRB)
        & pl.col("exposure_class").is_in(
            [ExposureClass.CORPORATE.value, ExposureClass.CORPORATE_SME.value]
        )
        & (pl.col("exposure_class_sa") == ExposureClass.CORPORATE.value)
        & (pl.col("exposure_type") == "loan")
        & (pl.col("exposure_reference") == pl.col(_KEY))
        & ~pl.col("is_defaulted")
        & (pl.col("securitisation_residual_pct") == 1)
        & (pl.col("ead_final") == pl.col("drawn_amount"))
        & (pl.col("ead_sa_equivalent") == pl.col("drawn_amount"))
        & pl.col("risk_weight_pre_currency_mismatch").is_finite()
        & pl.col("lgd_input").is_between(0, 1, closed="right")
    )
    if (
        not terms.select(eligible.fill_null(False).all()).item()
        or terms[_KEY].n_unique() != terms.height
        or not _plain_inputs(data, config, terms, graph)
    ):
        return None
    ledger = baseline.results.select(
        _KEY,
        "exposure_reference",
        _APPROACH,
        *[v for v in _VALUES if v != "rwa_final"],
        pl.col("rwa_final").alias("previous_rwa"),
        pl.col("rwa_pre_floor").alias("rwa_final"),
    ).collect()
    if (
        ledger[_KEY].null_count()
        or ledger[_KEY].n_unique() != ledger.height
        or not ledger[_APPROACH].is_in([*_IRB, _SA]).fill_null(False).all()
    ):
        return None

    from rwa_calc.rulebook import RulepackV0

    pack = RulepackV0.from_config(config).pack
    projection = _project(terms, config, pack)
    expected = ledger.filter(pl.col(_APPROACH).is_in(_IRB)).select(_KEY, *_VALUES)
    if projection is None or not projection.equals(expected):
        return None
    result, el, summary = _controls(ledger, config, pack, floor)
    if (
        el != baseline.el_summary
        or summary != floor
        or not result.select("rwa_final").collect().to_series().equals(ledger["previous_rwa"])
    ):
        return None
    by_owner: dict[str, list[int]] = defaultdict(list)
    for pos, owner in enumerate(terms[_OWNER]):
        by_owner[owner].append(pos)
    return IRBQuoteIndex(
        terms,
        ledger,
        {ref: i for i, ref in enumerate(terms[_KEY])},
        dict(by_owner),
        ledger[_APPROACH].is_in(_IRB).arg_true(),
        frozenset(data.facilities.select("facility_reference").collect().to_series()),
        config,
        pack,
        floor,
        baseline.el_summary,
        data.loans.select(pl.len()).collect().item(),
    )
