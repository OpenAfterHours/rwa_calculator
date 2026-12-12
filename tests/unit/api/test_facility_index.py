"""A repricing partition must keep every utilisation and protection edge together."""

from __future__ import annotations

from dataclasses import replace

import polars as pl
import pytest
from tests.fixtures.raw_bundle import make_raw_bundle, seal_raw_table

from rwa_calc.api._incremental_facilities import index_facilities
from rwa_calc.api._incremental_protection import index_protection
from rwa_calc.contracts.bundles import RawDataBundle


def _portfolio() -> RawDataBundle:
    """The root A spans B's sub-limit, loan and contingent. C and D borrow separately."""
    return make_raw_bundle(
        counterparties=pl.DataFrame({"counterparty_reference": list("ABCD")}),
        loans=pl.DataFrame(
            {"loan_reference": ["LB", "LC", "LD"], "counterparty_reference": list("BCD")}
        ),
        facilities=pl.DataFrame(
            {"facility_reference": ["FA", "FB", "FC", "FD"], "counterparty_reference": list("ABCD")}
        ),
        contingents=pl.DataFrame(
            {"contingent_reference": ["CB", "CD"], "counterparty_reference": ["B", "D"]}
        ),
        facility_mappings=pl.DataFrame(
            {
                "parent_facility_reference": ["FD", "FA", "FB", "FB", "FC", "FD"],
                "child_reference": ["LD", "FB", "LB", "CB", "LC", "CD"],
                "child_type": ["loan", "facility", "loan", "contingent", "loan", "contingent"],
            }
        ),
        collateral=pl.DataFrame(
            {
                "collateral_reference": ["CASH"],
                "collateral_type": ["cash"],
                "beneficiary_type": ["facility"],
                "beneficiary_reference": ["FA"],
            }
        ),
        collateral_links=pl.DataFrame(
            {
                "collateral_reference": ["CASH"] * 3,
                "beneficiary_type": ["facility", "contingent", "facility"],
                "beneficiary_reference": ["FA", "CB", "FC"],
            }
        ),
    )


def test_nested_facility_and_cross_facility_cash_connect_owners_and_keep_mapping_order() -> None:
    data = _portfolio()
    loans = data.loans.collect()
    index = index_facilities(data, loans)
    assert index is not None and index.active
    assert index.connections == (("A", "B"),)
    protection = index_protection(data, loans, index)
    assert protection is not None
    assert ("A", "C") in protection.connections
    members = pl.Series(["A", "B", "C"])
    partition = index.select(data, members)
    assert partition.facilities.collect()["facility_reference"].to_list() == ["FA", "FB", "FC"]
    assert partition.contingents is not None
    assert partition.contingents.collect()["contingent_reference"].to_list() == ["CB"]
    assert partition.facility_mappings.collect()["child_reference"].to_list() == [
        "FB",
        "LB",
        "CB",
        "LC",
    ]
    subset = protection.select(partition, members)
    assert subset is not None and subset.collateral_links is not None
    assert subset.collateral_links.collect()["beneficiary_reference"].to_list() == [
        "FA",
        "CB",
        "FC",
    ]


@pytest.mark.parametrize(
    ("parent", "child", "kind"),
    [
        ("FA", "FB", "facility"),  # duplicate
        ("FB", "FA", "facility"),  # cycle
        ("FC", "FB", "facility"),  # second parent
        ("FC", "LB", "loan"),  # duplicate utilisation
        ("missing", "FA", "facility"),
        ("FA", "missing", "loan"),
        ("FA", "FC", "loan"),  # wrong type
        ("FA", "FC", None),
    ],
)
def test_ambiguous_facility_edges_decline_reuse(parent: str, child: str, kind: str | None) -> None:
    data = _portfolio()
    mappings = data.facility_mappings.collect()
    extra = pl.DataFrame([(parent, child, kind)], schema=mappings.schema, orient="row")
    revised = replace(
        data, facility_mappings=seal_raw_table(mappings.vstack(extra), "facility_mappings")
    )
    assert index_facilities(revised, revised.loans.collect()) is None


def test_shared_flat_limit_requires_global_choice() -> None:
    data = _portfolio()
    mappings = data.facility_mappings.filter(pl.col("child_reference") != "FB")
    facilities = data.facilities.with_columns(
        pl.when(pl.col("facility_reference") == "FB")
        .then(pl.lit("A"))
        .otherwise(pl.col("counterparty_reference"))
        .alias("counterparty_reference")
    )
    candidate = replace(
        data,
        facilities=seal_raw_table(facilities, "facilities"),
        facility_mappings=seal_raw_table(mappings, "facility_mappings"),
    )
    index = index_facilities(candidate, candidate.loans.collect())
    assert index is not None
    assert index.shared_owners == ("A",)
    assert ("A", "B") in index.connections


def test_standalone_facilities_and_unmapped_contingents_keep_source_order() -> None:
    data = replace(_portfolio(), facility_mappings=make_raw_bundle().facility_mappings)
    index = index_facilities(data, data.loans.collect())
    assert index is not None and index.sources is not None
    assert index.sources["source_exposure_reference"].to_list() == [
        "LB",
        "LC",
        "LD",
        "CB",
        "CD",
        "FA",
        "FB",
        "FC",
        "FD",
    ]
    partition = index.select(data, pl.Series(["B"]))
    assert partition.facility_mappings.collect().is_empty()
    assert partition.facilities.collect()["facility_reference"].to_list() == ["FB"]
    assert partition.contingents is not None
    assert partition.contingents.collect()["contingent_reference"].to_list() == ["CB"]


def test_missing_counterparty_invalidates_the_index_even_without_its_own_loan() -> None:
    data = _portfolio()
    counterparties = data.counterparties.filter(pl.col("counterparty_reference") != "A")
    revised = replace(data, counterparties=seal_raw_table(counterparties, "counterparties"))
    assert index_facilities(revised, revised.loans.collect()) is None


def test_guarantee_on_parent_and_contingent_connects_each_beneficiary_to_provider() -> None:
    data = _portfolio()
    guarantees = pl.DataFrame(
        {
            "guarantee_reference": ["G1", "G2"],
            "guarantor": ["D", "D"],
            "beneficiary_type": ["facility", "contingent"],
            "beneficiary_reference": ["FA", "CB"],
            "protection_type": ["guarantee"] * 2,
        }
    )
    revised = replace(data, guarantees=seal_raw_table(guarantees, "guarantees"))
    loans = revised.loans.collect()
    index = index_facilities(revised, loans)
    assert index is not None
    protection = index_protection(revised, loans, index)
    assert protection is not None
    assert {("D", "A"), ("D", "B")} <= set(protection.connections)


@pytest.mark.parametrize("reference", ["LB", "CB", "FA", "FA_UNDRAWN", "FA_UNDRAWN_FB"])
def test_raw_and_potential_synthetic_source_collisions_decline_reuse(reference: str) -> None:
    data = _portfolio()
    loans = data.loans.with_columns(pl.col("loan_reference").replace("LD", reference))
    # Keep both the input and its mapping internally consistent.
    mappings = data.facility_mappings.with_columns(
        pl.col("child_reference").replace("LD", reference)
    )
    revised = replace(
        data,
        loans=seal_raw_table(loans, "loans"),
        facility_mappings=seal_raw_table(mappings, "facility_mappings"),
    )
    assert index_facilities(revised, revised.loans.collect()) is None


def test_unknown_protection_owner_does_not_skip_a_link() -> None:
    data = _portfolio()
    assert data.collateral_links is not None
    invalid = data.collateral_links.with_columns(
        pl.col("beneficiary_reference").replace("FC", "unknown")
    )
    data = replace(data, collateral_links=seal_raw_table(invalid, "collateral_links"))
    loans = data.loans.collect()
    facilities = index_facilities(data, loans)
    assert facilities is not None
    assert index_protection(data, loans, facilities) is None


def test_no_facility_index_for_loan_only_books_and_netting_is_unsupported() -> None:
    clean = make_raw_bundle(loans=_portfolio().loans)
    facilities = index_facilities(clean, clean.loans.collect())
    assert facilities is not None and not facilities.active
    netted = replace(
        clean,
        loans=seal_raw_table(
            clean.loans.with_columns(netting_agreement_reference=pl.lit("N")), "loans"
        ),
    )
    assert index_facilities(netted, netted.loans.collect()) is None
