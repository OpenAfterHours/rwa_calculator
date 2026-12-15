"""Deterministic, independently scalable banking books for end-to-end profiling."""

from __future__ import annotations

from datetime import date

import polars as pl

from rwa_calc.contracts.bundles import (
    CCRCollateralBundle,
    MarginAgreementBundle,
    NettingSetBundle,
    RawCCRBundle,
    RawDataBundle,
    TradeBundle,
)
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import CCR_COLLATERAL_SCHEMA
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.materialise import materialise_raw_inputs
from tests.fixtures import reporting_portfolio as rp
from tests.fixtures.ccr.margin_builder import create_margin_agreements
from tests.fixtures.ccr.netting_set_builder import create_netting_sets, make_netting_set
from tests.fixtures.ccr.trade_builder import create_trades, make_trade
from tests.fixtures.raw_bundle import make_raw_bundle

PORTFOLIOS = ("retail", "commercial", "ccr", "mixed")
REPORTING_DATE = date(2027, 3, 31)
_RETAIL = (rp.CP_RETAIL, rp.CP_RRE, rp.CP_AIRB_RET)
_COMMERCIAL = (rp.CP_CORP_UNRATED, rp.CP_CORP_RATED, rp.CP_FIRB, rp.CP_SL)


def benchmark_config() -> CalculationConfig:
    """Use the mixed SA/IRB Basel 3.1 path even at smoke-test scale."""
    return CalculationConfig.basel_3_1(
        reporting_date=REPORTING_DATE,
        permission_mode=PermissionMode.IRB,
        enforce_retail_granularity=False,
    )


def _id(prefix: str) -> pl.Expr:
    return pl.concat_str(pl.lit(prefix), "_group", separator="-")


def _repeat(keys: pl.LazyFrame, rows: pl.LazyFrame, *refs: str) -> pl.LazyFrame:
    return (
        rows.join(keys, how="cross")
        .with_columns(pl.concat_str(ref, "_group", separator="-").alias(ref) for ref in refs)
        .drop("_group")
    )


def _ccr(keys: pl.LazyFrame) -> RawCCRBundle:
    """CC04's opposite-direction swaps in different currency hedging sets."""
    trades = create_trades(
        [
            make_trade(
                trade_id=f"T-{currency}",
                netting_set_id="NS",
                currency=currency,
                notional=100_000_000.0,
                is_long=currency == "GBP",
                start_date=REPORTING_DATE,
                maturity_date=date(2032, 3, 31),
            )
            for currency in ("GBP", "USD")
        ]
    )
    sets = create_netting_sets(
        [
            make_netting_set(
                netting_set_id="NS",
                counterparty_reference=rp.CP_INST,
                is_legally_enforceable=True,
            )
        ]
    )
    return RawCCRBundle(
        trades=TradeBundle(trades=_repeat(keys, trades.lazy(), "trade_id", "netting_set_id")),
        netting_sets=NettingSetBundle(
            netting_sets=_repeat(keys, sets.lazy(), "netting_set_id", "counterparty_reference")
        ),
        margin_agreements=MarginAgreementBundle(
            margin_agreements=create_margin_agreements([]).lazy()
        ),
        ccr_collateral=CCRCollateralBundle(
            ccr_collateral=pl.LazyFrame(schema=dtypes_of(CCR_COLLATERAL_SCHEMA))
        ),
    )


def _commercial_protection(
    keys: pl.LazyFrame,
) -> tuple[pl.LazyFrame, pl.LazyFrame, pl.LazyFrame]:
    """Two ranked claims on one cash pool plus partial third-party protection."""
    cash = keys.select(
        _id("CASH").alias("collateral_reference"),
        collateral_type=pl.lit("cash"),
        currency=pl.lit("GBP"),
        market_value=pl.lit(1_200_000.0),
        beneficiary_type=pl.lit("loan"),
        beneficiary_reference=_id(rp.LN_CORP_UNRATED),
        is_eligible_financial_collateral=pl.lit(True),
    )
    links = pl.concat(
        [
            keys.select(
                collateral_reference=_id("CASH"),
                beneficiary_type=pl.lit("loan"),
                beneficiary_reference=_id(loan),
                priority=pl.lit(priority),
                max_pledge_amount=pl.lit(limit),
            )
            for loan, priority, limit in (
                (rp.LN_CORP_UNRATED, 1, 500_000.0),
                (rp.LN_CORP_RATED, 2, 1_000_000.0),
            )
        ]
    )
    guarantees = keys.select(
        guarantee_reference=_id("GUAR"),
        guarantor=_id(rp.CP_INST),
        currency=pl.lit("GBP"),
        maturity_date=pl.lit(date(2035, 1, 1)),
        amount_covered=pl.lit(500_000.0),
        beneficiary_type=pl.lit("loan"),
        beneficiary_reference=_id(rp.LN_CORP_UNRATED),
        protection_type=pl.lit("guarantee"),
        includes_restructuring=pl.lit(True),
        guarantor_seniority=pl.lit("senior"),
        is_unilaterally_cancellable=pl.lit(False),
        is_unilaterally_changeable=pl.lit(False),
    )
    return cash, links, guarantees


def build_portfolio(portfolio: str = "mixed", groups: int = 1) -> RawDataBundle:
    """Repeat whole relationship groups, materialising all fixture work before timing."""
    if portfolio not in PORTFOLIOS or groups < 1:
        raise ValueError(f"Expected one of {PORTFOLIOS} and groups >= 1")
    retail = portfolio in ("retail", "mixed")
    commercial = portfolio in ("commercial", "mixed")
    ccr = portfolio in ("ccr", "mixed")
    keys = pl.DataFrame({"_group": pl.int_range(0, groups, eager=True)}).lazy()
    base = rp.build_reporting_bundle()
    borrowers = (*(_RETAIL if retail else ()), *(_COMMERCIAL if commercial else ()))
    names = (*borrowers, rp.CP_INST) if commercial or ccr else borrowers
    cp = pl.col("counterparty_reference")
    counterparties = base.counterparties.filter(cp.is_in(names)).with_columns(
        borrower_income_currency=pl.lit("GBP"),
        counterparty_type=pl.when(cp == rp.CP_INST)
        .then(pl.lit("financial"))
        .otherwise(pl.col("counterparty_type")),
    )
    assert base.ratings is not None
    collateral = []
    links = guarantees = specialised = None
    if retail:
        assert base.collateral is not None
        collateral.append(
            _repeat(
                keys,
                base.collateral.filter(pl.col("beneficiary_reference") == rp.LN_RRE).with_columns(
                    currency=pl.lit("GBP"), is_eligible_irb_collateral=pl.lit(True)
                ),
                "beneficiary_reference",
                "collateral_reference",
                "qualification_evidence_reference",
            )
        )
    if commercial:
        assert base.specialised_lending is not None
        specialised = _repeat(
            keys,
            base.specialised_lending.with_columns(project_phase=pl.lit("operational")),
            "counterparty_reference",
        )
        cash, links, guarantees = _commercial_protection(keys)
        collateral.append(cash)
    return materialise_raw_inputs(
        make_raw_bundle(
            counterparties=_repeat(keys, counterparties, "counterparty_reference"),
            loans=_repeat(
                keys,
                base.loans.filter(cp.is_in(borrowers)).with_columns(
                    due_diligence_performed=pl.lit(True)
                ),
                "loan_reference",
                "counterparty_reference",
            ),
            ratings=_repeat(
                keys,
                base.ratings.filter(cp.is_in(names)),
                "rating_reference",
                "counterparty_reference",
            ),
            model_permissions=base.model_permissions,
            specialised_lending=specialised,
            collateral=pl.concat(collateral, how="diagonal_relaxed") if collateral else None,
            collateral_links=links,
            guarantees=guarantees,
            ccr=_ccr(keys) if ccr else None,
            cva_counterparties=keys.select(
                counterparty_reference=_id(rp.CP_INST),
                cva_rw_sector=pl.lit("OTHER"),
                cva_rw_rating_band=pl.lit("IG"),
                cva_in_scope=pl.lit(False),
            )
            if ccr
            else None,
            fx_rates=pl.LazyFrame({"currency_from": ["USD"], "currency_to": ["GBP"], "rate": [1.0]})
            if ccr
            else None,
        )
    )
