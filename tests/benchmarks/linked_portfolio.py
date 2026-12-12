"""Replicate independent corporate facility pairs with competing claims on cash."""

from __future__ import annotations

from datetime import date

import polars as pl

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.materialise import materialise_raw_inputs
from tests.fixtures.raw_bundle import make_raw_bundle

CONFIG = CalculationConfig.basel_3_1(
    reporting_date=date(2027, 3, 31),
    permission_mode=PermissionMode.STANDARDISED,
    enforce_retail_granularity=False,
)


def linked_book(groups: int, draw: float = 300_000.0) -> RawDataBundle:
    """Build three loans and two facilities per group plus one independent control.

    Only A1-0 varies. Each A1 has first claim on its group's cash. Its draw
    affects the undrawn commitment on FA and the cash remaining for B1 on FB.
    """
    if groups < 1:
        raise ValueError("groups must be positive")
    keys = pl.DataFrame({"group": pl.int_range(0, groups, eager=True)}).lazy()

    def ref(prefix: str) -> pl.Expr:
        return pl.concat_str(pl.lit(prefix), "group", separator="-")

    common = {
        "currency": pl.lit("GBP"),
        "value_date": pl.lit(date(2025, 3, 31)),
        "maturity_date": pl.lit(date(2033, 3, 31)),
        "due_diligence_performed": pl.lit(True),
    }
    facilities = pl.concat(
        [
            keys.select(
                facility_reference=ref("F" + owner),
                counterparty_reference=ref(owner),
                limit=pl.lit(limit),
            )
            for owner, limit in (("A", 1_000_000.0), ("B", 600_000.0))
        ]
    ).with_columns(
        product_type=pl.lit("revolving_credit_facility"),
        risk_type=pl.lit("OC"),
        is_revolving=pl.lit(True),
        committed=pl.lit(True),
        **common,
    )
    counterparties = pl.concat(
        [
            facilities.select("counterparty_reference"),
            pl.LazyFrame({"counterparty_reference": ["C"]}),
        ]
    ).with_columns(
        entity_type=pl.lit("corporate"),
        country_code=pl.lit("GB"),
        annual_revenue=pl.lit(100_000_000.0),
        default_status=pl.lit(False),
    )
    linked = pl.concat(
        [
            keys.select(
                loan_reference=ref(loan),
                counterparty_reference=ref(loan[0]),
                drawn_amount=pl.lit(balance),
            )
            for loan, balance in (("A1", 300_000.0), ("A2", 200_000.0), ("B1", 600_000.0))
        ]
    )
    mappings = linked.select(
        parent_facility_reference=pl.concat_str(pl.lit("F"), "counterparty_reference"),
        child_reference="loan_reference",
        child_type=pl.lit("loan"),
    )
    control = pl.LazyFrame(
        {"loan_reference": ["C1"], "counterparty_reference": ["C"], "drawn_amount": [400_000.0]}
    )
    loans = pl.concat([linked, control]).with_columns(
        drawn_amount=pl.when(pl.col("loan_reference") == "A1-0")
        .then(float(draw))
        .otherwise(pl.col("drawn_amount")),
        product_type=pl.lit("term_loan"),
        seniority=pl.lit("senior"),
        **common,
    )
    cash = keys.select(
        collateral_reference=ref("Cash"),
        collateral_type=pl.lit("cash"),
        currency=pl.lit("GBP"),
        market_value=pl.lit(600_000.0),
        beneficiary_type=pl.lit("loan"),
        beneficiary_reference=ref("A1"),
        is_eligible_financial_collateral=pl.lit(True),
    )
    links = pl.concat(
        [
            keys.select(
                collateral_reference=ref("Cash"),
                beneficiary_type=pl.lit("loan"),
                beneficiary_reference=ref(loan),
                priority=pl.lit(priority),
            )
            for priority, loan in enumerate(("A1", "B1"), start=1)
        ]
    )
    return materialise_raw_inputs(
        make_raw_bundle(
            counterparties=counterparties,
            loans=loans,
            facilities=facilities,
            facility_mappings=mappings,
            collateral=cash,
            collateral_links=links,
        )
    )
