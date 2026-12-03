"""
The input gate derives a facility's undrawn rows once, in memory, outside its findings union.

``contracts/validation.py::validate_referential_integrity`` unions every declared
link's finding plans into one collect. Each polymorphic pointer table
(``collateral``, ``guarantees``, ``provisions``) resolves against a universe
that includes the undrawn rows the hierarchy stage will mint for each facility
(``_facility_undrawn_rows``) — a plan of hundreds of joins over the facility
forest. It used to reach the union as a ``LazyFrame.cache()`` node, one copy per
pointer table and type. Polars 1.x shared the cached copies; Polars 2.x runs the
union on the streaming engine by default and re-derived them in every branch:
measured on Polars 2.2.0 at 10K counterparties, the gate took 13.0 s (2.2 s on
Polars 1.42.1), and the in-memory engine deadlocked on the union intermittently.

Collecting the undrawn rows once, on the in-memory engine
(``contracts/polars_engine.py``), before the union is built took the gate to
1.7 s on Polars 2.2.0 (1.2 s on Polars 1.42.1). What the tests pin:

- the union holds no copy of the undrawn derivation — recognised by the keys it
  mints (``<facility>_UNDRAWN``) — however many tables point at undrawn rows;
- adequacy (LESSONS C11): the marker IS in the derivation the gate collected,
  so the first assertion cannot pass because the derivation changed shape, and
  the derivation is collected once for three pointer tables.

The findings themselves are pinned by ``test_validation_beneficiary_links.py``;
this module pins only where the derivation is evaluated.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest
from tests.fixtures.raw_bundle import make_raw_bundle

import rwa_calc.contracts.validation as validation
from rwa_calc.contracts.config import CalculationConfig

#: The expression that mints a facility's plain undrawn key, as Polars renders it.
_MINTED_UNDRAWN_KEY = 'concat_horizontal(["_UNDRAWN"])'

_POINTER_TABLES = ("collateral", "guarantees", "provisions")


def test_the_findings_union_does_not_rederive_the_undrawn_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    collected: list[pl.LazyFrame] = []
    unions: list[pl.LazyFrame] = []
    collect = validation.collect_in_memory
    concat = pl.concat

    def spy_collect(lf: pl.LazyFrame) -> pl.DataFrame:
        collected.append(lf)
        return collect(lf)

    def spy_concat(items: Any, *args: Any, **kwargs: Any) -> Any:
        out = concat(items, *args, **kwargs)
        if kwargs.get("how") == "diagonal":
            unions.append(out)
        return out

    monkeypatch.setattr(validation, "collect_in_memory", spy_collect, raising=False)
    monkeypatch.setattr(pl, "concat", spy_concat)

    # Act
    validation.validate_bundle_values(_bundle(), config=CalculationConfig.crr(date(2026, 1, 1)))

    # Assert
    assert unions, "the gate built no findings union"
    embedded = [plan for plan in unions if _MINTED_UNDRAWN_KEY in plan.explain(optimized=False)]
    assert not embedded, "the findings union re-derives the facility undrawn rows"
    derived = [plan for plan in collected if _MINTED_UNDRAWN_KEY in plan.explain(optimized=False)]
    assert len(derived) == 1, (
        "adequacy: the undrawn derivation must be collected exactly once for the "
        f"{len(_POINTER_TABLES)} pointer tables, and recognisable by the key it mints"
    )


def _bundle() -> Any:
    """One facility with headroom, its drawn loan, and an undrawn pointer from each table."""
    return make_raw_bundle(
        counterparties=pl.LazyFrame(
            {"counterparty_reference": ["CP1", "CPG"], "entity_type": ["corporate", "sovereign"]}
        ),
        facilities=pl.LazyFrame(
            {
                "facility_reference": ["F1"],
                "counterparty_reference": ["CP1"],
                "currency": ["GBP"],
                "limit": [2_000_000.0],
                "risk_type": ["medium_risk"],
                "committed": [True],
            }
        ),
        loans=pl.LazyFrame(
            {
                "loan_reference": ["L1"],
                "drawn_amount": [1_000_000.0],
                "currency": ["GBP"],
                "counterparty_reference": ["CP1"],
            }
        ),
        facility_mappings=pl.LazyFrame(
            {
                "parent_facility_reference": ["F1"],
                "child_reference": ["L1"],
                "child_type": ["loan"],
            }
        ),
        collateral=pl.LazyFrame(
            {
                "collateral_reference": ["COL0"],
                "collateral_type": ["cash"],
                "market_value": [1.0],
                "beneficiary_type": ["exposure"],
                "beneficiary_reference": ["F1_UNDRAWN"],
            }
        ),
        guarantees=pl.LazyFrame(
            {
                "guarantee_reference": ["GUA0"],
                "guarantor": ["CPG"],
                "amount_covered": [1.0],
                "beneficiary_type": ["exposure"],
                "beneficiary_reference": ["F1_UNDRAWN"],
            }
        ),
        provisions=pl.LazyFrame(
            {
                "provision_reference": ["PRO0"],
                "amount": [1.0],
                "beneficiary_type": ["exposure"],
                "beneficiary_reference": ["F1_UNDRAWN"],
            }
        ),
    )
