"""Indexed quotes for a single, unsecured personal loan per customer.

Validate the raw population, then reuse the engine's retail qualification,
weight and RWA expressions on a narrow view of the frozen SA ledger.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from math import isfinite
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.api._incremental_quote import LoanQuote, _plain_rows, _total
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import ApproachType, ExposureClass

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle

_KEY = "source_exposure_reference"
_OWNER = "counterparty_reference"
_AMOUNT = "drawn_amount"
_CHECKS = ["qualifies_as_retail", "ead_final", "risk_weight", "rwa_final"]


def _independent(data: RawDataBundle) -> bool:
    """One sterling loan per distinct GB individual, no other live inputs."""
    for field in fields(data):
        if field.name in {"loans", "counterparties", "errors"}:
            continue
        table = getattr(data, field.name)
        if table is not None and (not isinstance(table, pl.LazyFrame) or table.collect().height):
            return False
    loans, people = data.loans.collect(), data.counterparties.collect()
    return (
        loans.height > 0
        and loans.height == loans[_OWNER].n_unique() == people.height == people[_OWNER].n_unique()
        and not loans[_OWNER].null_count()
        and loans.join(people.select(_OWNER), on=_OWNER, how="anti").is_empty()
        and all(
            getattr(data, name).select(expr.all()).collect().item()
            for name, expr in _retail_filters().items()
        )
    )


def _retail_filters() -> dict[str, pl.Expr]:
    return {
        "loans": _plain_rows(
            "loans",
            {
                _OWNER,
                "loan_reference",
                "product_type",
                "book_code",
                "currency",
                _AMOUNT,
                "maturity_date",
                "value_date",
                "due_diligence_performed",
            },
            (pl.col("currency") == "GBP")
            & (pl.col("product_type") == "PERSONAL")
            & (pl.col("book_code") == "RETAIL")
            & pl.col("due_diligence_performed")
            & pl.col(_AMOUNT).is_finite()
            & (pl.col(_AMOUNT) > 0),
        ),
        "counterparties": _plain_rows(
            "counterparties",
            {
                _OWNER,
                "counterparty_name",
                "entity_type",
                "country_code",
                "is_managed_as_retail",
                "borrower_income_currency",
            },
            (pl.col("country_code") == "GB")
            & (pl.col("entity_type") == "individual")
            & (pl.col("borrower_income_currency") == "GBP")
            & pl.col("is_managed_as_retail"),
        ),
    }


@dataclass(frozen=True)
class RetailQuoteIndex:
    """Immutable retail snapshot. Each scenario is relative to the same baseline."""

    rows: pl.DataFrame
    positions: dict[str, int]
    eligible: pl.Expr
    weight: pl.Expr
    total: float
    granular: bool

    def _project(self, loans: pl.DataFrame) -> pl.DataFrame:
        from rwa_calc.engine.sa.factors_output import calculate_rwa

        # With no interest, facilities, protection or other lending, the amount
        # owed by this borrower and the unsecured EAD are both the new balance.
        changed = (
            loans.lazy()
            .with_columns(
                lending_group_adjusted_exposure=pl.col(_AMOUNT),
                out_of_scope_group_adjusted_exposure=pl.lit(None, dtype=pl.Float64),
                ead_final=pl.col(_AMOUNT),
            )
            .with_columns(self.eligible)
            .with_columns(self.weight)
        )
        return (
            calculate_rwa(changed)
            .select(
                _KEY,
                "previous_rwa",
                "ead_final",
                pl.col("rwa_pre_factor").alias("rwa_final"),
                "qualifies_as_retail",
                "risk_weight",
            )
            .collect()
        )

    def price(self, amounts: Mapping[str, float]) -> LoanQuote | None:
        """Use only the changed rows. Unsupported balances go through normal pricing."""
        updates: dict[int, float] = {}
        for ref, amount in amounts.items():
            pos = self.positions.get(ref)
            if pos is None:
                raise ValueError("Balance update has unknown or ambiguous loan references")
            if not isfinite(amount) or amount <= 0:
                return None
            if amount != self.rows[_AMOUNT][pos]:
                updates[pos] = float(amount)
        if not updates:
            return LoanQuote("reused", "No changes", 0, self.rows.height, self.total, 0.0)
        if self.granular:
            # Any denominator change can move *other* borrowers across the limit.
            # Reuse the classification expression over the complete narrow population.
            rows = self.rows.with_columns(
                pl.col(_KEY)
                .replace_strict(dict(amounts), default=pl.col(_AMOUNT), return_dtype=pl.Float64)
                .alias(_AMOUNT)
            )
        else:
            rows = self.rows.gather(list(updates)).with_columns(
                pl.Series(_AMOUNT, list(updates.values()))
            )
        legs = self._project(rows)
        if not legs["rwa_final"].is_finite().fill_null(False).all():
            return None
        delta = float((legs["rwa_final"] - legs["previous_rwa"]).sum())
        total = self.total + delta
        if not isfinite(total) or total < 0:
            return None
        return LoanQuote(
            "indexed",
            "Rechecked portfolio granularity"
            if self.granular
            else "Rechecked independent retail qualification",
            legs.height,
            self.rows.height - legs.height,
            total,
            delta,
            affected=legs,
        )


def prepare_retail(
    data: RawDataBundle,
    config: CalculationConfig,
    baseline: AggregatedResultBundle,
    *,
    rebuild_controls: bool = False,
) -> RetailQuoteIndex | None:
    """Enable the shortcut only when every baseline loan reconciles independently."""
    floor = baseline.output_floor_summary
    if (
        baseline.errors
        or data.errors
        or floor is None
        or (not rebuild_controls and (floor.portfolio_floor_binding or floor.of_adj != 0))
        or replace(config, enforce_retail_granularity=False)
        != CalculationConfig.basel_3_1(reporting_date=config.reporting_date)
        or not _independent(data)
    ):
        return None

    from rwa_calc.engine.classify.attributes import _build_qualifies_as_retail_expr
    from rwa_calc.engine.sa.payroll_loan import payroll_maturity_over_cap_expr
    from rwa_calc.engine.sa.risk_weights import _b31_append_retail_branches
    from rwa_calc.engine.sa.table_key_provenance import TracedChain
    from rwa_calc.engine.thresholds import regulatory_threshold
    from rwa_calc.rulebook import RulepackV0

    pack = RulepackV0.from_config(config).pack
    limit = float(regulatory_threshold(pack, "retail_max_exposure", config.eur_gbp_rate))
    eligible = _build_qualifies_as_retail_expr(config, limit, pack=pack)
    weight = (
        _b31_append_retail_branches(TracedChain(), pl.col("exposure_class").str.to_uppercase())
        .otherwise(pl.lit(None))
        .value.alias("risk_weight")
    )
    valid = (
        (pl.col("approach_applied") == ApproachType.SA.value)
        & (pl.col("exposure_class") == ExposureClass.RETAIL_OTHER.value)
        & (pl.col("exposure_type") == "loan")
        & (pl.col("exposure_reference") == pl.col(_KEY))
    )
    ledger = baseline.results.select(
        _KEY,
        _OWNER,
        _AMOUNT,
        *_CHECKS,
        "exposure_class",
        "cp_is_managed_as_retail",
        "sme_size_metric_gbp",
        "sme_size_source",
        "is_payroll_loan",
        "is_qrre_transactor",
        payroll_maturity_over_cap_expr(pack),
        valid.fill_null(False).alias("_valid"),
    ).collect()
    keys = [_KEY, _OWNER, _AMOUNT]
    expected = data.loans.select(pl.col("loan_reference").alias(_KEY), _OWNER, _AMOUNT).collect()
    if (
        not ledger["_valid"].all()
        or ledger[_KEY].null_count()
        or ledger[_KEY].n_unique() != ledger.height
        or not ledger.select(keys).sort(_KEY).equals(expected.sort(_KEY))
    ):
        return None
    rows = ledger.rename({"rwa_final": "previous_rwa"}).drop(
        "_valid", "qualifies_as_retail", "ead_final", "risk_weight"
    )
    if config.enforce_retail_granularity:
        rows = rows.with_columns(_sa_class=pl.col("exposure_class"))
    index = RetailQuoteIndex(
        rows,
        {ref: i for i, ref in enumerate(rows[_KEY])},
        eligible,
        weight,
        _total(baseline),
        config.enforce_retail_granularity,
    )
    if not isfinite(index.total) or not index._project(rows).select(_CHECKS).equals(
        ledger.select(_CHECKS)
    ):
        return None
    return index
