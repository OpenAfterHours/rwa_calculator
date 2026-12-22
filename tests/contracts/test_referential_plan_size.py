"""
Ceiling on the query plans the referential-integrity gate collects.

The gate resolves every declared link against the rows the engine will mint, and
its plans read each other: the undrawn rows read the mapping edges, which read the
colliding references. Polars does not reliably share such a sub-plan between its
readers, and ``.cache()`` still leaves a copy of the plan inside each of them, so
the plan multiplied at every level: 1,028 joins on a real run, over the same few
input tables. ``validation._collected_once`` runs each shared part once.

Nothing else measures this. The gate's plans are not a stage edge, so
``tests/integration/test_stage_edges.py`` does not see them, and the collect
budget (``test_pipeline_collect_budget.py``) counts collects, not what is in them.

The join count does not depend on the number of rows, so one row per table is
enough.
"""

from __future__ import annotations

import polars as pl
import pytest
from tests.fixtures.raw_bundle import make_raw_bundle
from tests.integration.conftest import (
    make_contingent,
    make_counterparty,
    make_facility,
    make_loan,
)

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.validation import validate_referential_integrity

#: Joins in the largest single plan the gate collects: 85 measured on the bundle
#: below (2026-12-22, Polars 2.2.0), 539 on the same bundle before the shared
#: parts were run once. A count that rises past this means a shared part is being
#: read lazily again: collect it once, do not raise the ceiling.
_MAX_JOINS_IN_ONE_PLAN = 120


@pytest.fixture
def linked_bundle() -> RawDataBundle:
    """One row in every table whose links the gate resolves through undrawn rows.

    A facility with a sub-facility, a drawing under each, and a collateral item, a
    guarantee and a provision that all point at the root facility, so every shared
    part of the gate has all of its readers.
    """
    pointer = {"beneficiary_type": "facility", "beneficiary_reference": "FAC_ROOT"}
    mappings = [
        ("FAC_ROOT", "FAC_SUB", "facility"),
        ("FAC_SUB", "LOAN_1", "loan"),
        ("FAC_ROOT", "CONT_1", "contingent"),
    ]
    return make_raw_bundle(
        counterparties=pl.LazyFrame([make_counterparty()]),
        facilities=pl.LazyFrame(
            [
                make_facility(facility_reference="FAC_ROOT"),
                make_facility(facility_reference="FAC_SUB"),
            ]
        ),
        loans=pl.LazyFrame([make_loan(loan_reference="LOAN_1")]),
        contingents=pl.LazyFrame([make_contingent(contingent_reference="CONT_1")]),
        facility_mappings=pl.LazyFrame(
            mappings,
            schema=["parent_facility_reference", "child_reference", "child_type"],
            orient="row",
        ),
        collateral=pl.LazyFrame([{"collateral_reference": "COLL_1", **pointer}]),
        guarantees=pl.LazyFrame([{"guarantee_reference": "GTEE_1", **pointer}]),
        provisions=pl.LazyFrame([{"provision_reference": "PROV_1", **pointer}]),
    )


def test_no_plan_the_gate_collects_repeats_its_shared_parts(
    linked_bundle: RawDataBundle, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange - record the joins in every plan handed to Polars
    joins: list[int] = []
    collect, collect_all = pl.LazyFrame.collect, pl.collect_all

    def record(plan: pl.LazyFrame) -> None:
        joins.append(plan.explain(optimized=False).count("JOIN:"))

    def recording_collect(self: pl.LazyFrame, *args: object, **kwargs: object) -> object:
        record(self)
        return collect(self, *args, **kwargs)  # ty: ignore[no-matching-overload]

    def recording_collect_all(plans: list[pl.LazyFrame], *args: object, **kwargs: object) -> object:
        for plan in plans:
            record(plan)
        return collect_all(plans, *args, **kwargs)  # ty: ignore[invalid-argument-type]

    monkeypatch.setattr(pl.LazyFrame, "collect", recording_collect)
    monkeypatch.setattr(pl, "collect_all", recording_collect_all)

    # Act
    validate_referential_integrity(linked_bundle)

    # Assert
    assert max(joins) > 0, "the bundle reached no joining plan, so the ceiling tests nothing"
    assert max(joins) <= _MAX_JOINS_IN_ONE_PLAN, f"joins per collected plan: {joins}"
