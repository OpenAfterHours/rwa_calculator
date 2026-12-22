"""
A raw bundle holding the rows of one input table, whichever table it is.

The nested CCR and SFT tables sit two bundles deep, so a test that visits every input
table would otherwise build three kinds of bundle by hand. ``bundle_with_table`` takes
the ``TABLE_SCHEMAS`` name and puts the rows where the pipeline reads them; every other
table is empty or absent.

Usage:
    from tests.fixtures.one_table import bundle_with_table, input_frame

    rows = input_frame("ccr.trades", [{"trade_id": "T1"}])
    bundle = bundle_with_table("ccr.trades", rows)

References:
- rwa_calc/contracts/validation.py (bundle_frames)
"""

from __future__ import annotations

from typing import Any

import polars as pl

from rwa_calc.contracts.bundles import (
    CCRCollateralBundle,
    FailedTradesBundle,
    MarginAgreementBundle,
    NettingSetBundle,
    RawCCRBundle,
    RawDataBundle,
    RawSFTBundle,
    SftCollateralBundle,
    SftTradeBundle,
    TradeBundle,
)
from rwa_calc.contracts.edges import SFT_TABLE_EDGES, seal_lenient
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import TABLE_SCHEMAS
from tests.fixtures.raw_bundle import make_raw_bundle


def bundle_with_table(table: str, rows: pl.DataFrame) -> RawDataBundle:
    """A bundle whose only supplied rows are ``rows``, in ``table``."""
    composite, _, _ = table.partition(".")
    if composite == "ccr":
        return make_raw_bundle(ccr=_ccr_bundle(table, rows))
    if composite == "sft":
        return make_raw_bundle(sft=_sft_bundle(table, rows))
    return make_raw_bundle(**{table: rows})


def input_frame(table: str, rows: list[dict[str, Any]]) -> pl.DataFrame:
    """Rows of ``table`` with every declared column, in its declared type."""
    schema = dtypes_of(TABLE_SCHEMAS[table])
    return pl.DataFrame([{**dict.fromkeys(schema), **row} for row in rows], schema=schema)


def _ccr_bundle(table: str, rows: pl.DataFrame) -> RawCCRBundle:
    def at(name: str) -> pl.LazyFrame:
        return _rows_or_empty(f"ccr.{name}", table, rows)

    return RawCCRBundle(
        trades=TradeBundle(trades=at("trades")),
        netting_sets=NettingSetBundle(netting_sets=at("netting_sets")),
        margin_agreements=MarginAgreementBundle(margin_agreements=at("margin_agreements")),
        ccr_collateral=CCRCollateralBundle(ccr_collateral=at("ccr_collateral")),
        failed_trades=FailedTradesBundle(failed_trades=at("failed_trades")),
        default_fund_contributions=at("default_fund_contributions"),
    )


def _sft_bundle(table: str, rows: pl.DataFrame) -> RawSFTBundle:
    def at(name: str) -> pl.LazyFrame:
        frame = _rows_or_empty(f"sft.{name}", table, rows)
        sealed, _missing, _lossy = seal_lenient(frame, SFT_TABLE_EDGES[f"sft_{name}"])
        return sealed

    return RawSFTBundle(
        trades=SftTradeBundle(sft_trades=at("trades")),
        collateral=SftCollateralBundle(sft_collateral=at("collateral")),
    )


def _rows_or_empty(name: str, table: str, rows: pl.DataFrame) -> pl.LazyFrame:
    return rows.lazy() if name == table else input_frame(name, []).lazy()
