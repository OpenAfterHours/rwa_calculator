"""
Groups of connected clients: chains, cycles and shared members (P1.465, review RC-08).

The retail threshold and the CRR SME supporting factor's E* both test the amount
owed "by the obligor client or group of connected clients":

- CRR Art. 4(1)(39)(a): "two or more natural or legal persons who, unless it is
  shown otherwise, constitute a single risk because one of them, directly or
  indirectly, has control over the other or others".
- CRR Art. 123(c): "the total amount owed ... by the obligor client or group of
  connected clients ... shall not ... exceed EUR 1 million".
- CRR Art. 501(1): E* is "the total amount owed ... by the SME or the group of
  connected clients of the SME".
- PS1/26 Art. 123(1)(b)(ii) / 123A(1)(b)(ii) / 147(5)(a)(ii): "the total amount
  ... owed ... by the obligor or group of connected clients ... does not exceed
  GBP 880,000".

``lending_mappings`` rows are directed ``parent -> child`` edges. A group is a
lead and every counterparty reachable from it ("directly or indirectly"); a
cycle of leads is one group; two leads that share a member are NOT thereby one
group (P1 and P2 both controlling Y does not make P1's distress P2's), so the
shared member counts toward each and is itself tested against the largest group
containing it. Before this item the hierarchy kept one membership per
counterparty, first row wins, single level:

- chain ``G1 -> X -> Y``: Y aggregated with neither X nor G1 (400k, not 1.2m);
- mutual ``A <-> B``: each aggregated alone (400k, not 800k);
- shared member ``P1 -> Y``, ``P2 -> Y``: one lead silently lost Y, which one
  depending on input row order.

Every amount below is 400,000 drawn per counterparty unless stated, with no
residential cover, so a group's threshold figure is 400,000 x its member count.

The fix moves RWA either way. An obligor pushed over the threshold leaves the
75% retail weight: unrated it rises (natural person 100%; SME 100% CRR, 85%
Basel 3.1), but a rated SME takes its corporate rating weight, which can be
lower (20% at CQS 1), and under Basel 3.1 the output floor's S-TREA falls with it.
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest
from tests.fixtures.raw_bundle import make_raw_bundle

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.hierarchy import HierarchyResolver
from rwa_calc.engine.hierarchy.group_obligor import (
    attach_out_of_scope_threshold,
    whole_group_increments,
)
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.engine.supporting_factors import compute_e_star_group_drawn

_REPORTING_DATES: dict[str, date] = {"crr": date(2026, 6, 30), "b31": date(2027, 6, 30)}
_DRAWN = 400_000.0

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _config(regime: str) -> CalculationConfig:
    if regime == "crr":
        return CalculationConfig.crr(reporting_date=_REPORTING_DATES["crr"])
    return CalculationConfig.basel_3_1(reporting_date=_REPORTING_DATES["b31"])


def _counterparties(refs: list[str], *, sme: bool = False) -> pl.DataFrame:
    """Natural persons managed as retail, or (``sme``) SME corporates that are not."""
    return pl.DataFrame(
        [
            {
                "counterparty_reference": ref,
                "counterparty_name": ref,
                "entity_type": "corporate" if sme else "individual",
                "country_code": "GB",
                "annual_revenue": 5_000_000.0 if sme else None,
                "is_managed_as_retail": not sme,
            }
            for ref in refs
        ]
    )


def _loans(amounts: dict[str, float], *, product: str = "PERSONAL") -> pl.DataFrame:
    """One senior GBP loan per counterparty, referenced ``L_<counterparty>``."""
    return pl.DataFrame(
        [
            {
                "loan_reference": f"L_{ref}",
                "counterparty_reference": ref,
                "product_type": product,
                "book_code": "RETAIL",
                "value_date": date(2025, 1, 1),
                "maturity_date": date(2030, 1, 1),
                "currency": "GBP",
                "drawn_amount": amount,
                "interest": 0.0,
                "seniority": "senior",
                "risk_type": "FR",
            }
            for ref, amount in amounts.items()
        ]
    )


def _mappings(edges: list[tuple[str, str]]) -> pl.DataFrame:
    """``lending_mappings`` rows, ``(parent, child)``, in the order given."""
    return pl.DataFrame(
        {
            "parent_counterparty_reference": [parent for parent, _ in edges],
            "child_counterparty_reference": [child for _, child in edges],
        },
        schema={
            "parent_counterparty_reference": pl.String,
            "child_counterparty_reference": pl.String,
        },
    )


def _external_ratings(refs: list[str], *, cqs: int) -> pl.DataFrame:
    """One solicited external rating per counterparty at credit quality step ``cqs``."""
    return pl.DataFrame(
        [
            {
                "rating_reference": f"R_{ref}",
                "counterparty_reference": ref,
                "rating_type": "external",
                "rating_agency": "S&P",
                "rating_value": "AA",
                "cqs": cqs,
                "rating_date": date(2025, 12, 31),
                "is_solicited": True,
            }
            for ref in refs
        ]
    )


def _resolve(regime: str, refs: list[str], edges: list[tuple[str, str]]):
    bundle = make_raw_bundle(
        counterparties=_counterparties(refs),
        loans=_loans(dict.fromkeys(refs, _DRAWN)),
        lending_mappings=_mappings(edges),
    )
    return HierarchyResolver().resolve(bundle, _config(regime))


def _threshold_figures(result) -> dict[str, float]:
    """Counterparty -> ``lending_group_adjusted_exposure`` (one row each here)."""
    df = result.exposures.collect()
    assert df.height == df["counterparty_reference"].n_unique(), "a join fanned rows out"
    return dict(
        zip(
            df["counterparty_reference"].to_list(),
            df["lending_group_adjusted_exposure"].to_list(),
            strict=True,
        )
    )


# ---------------------------------------------------------------------------
# The threshold aggregate (hierarchy stage) — both regimes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_mutual_mapping_is_one_group(regime: str) -> None:
    """``A -> B`` and ``B -> A``: one group of two, 800,000 on both (was 400,000 each)."""
    figures = _threshold_figures(_resolve(regime, ["A", "B"], [("A", "B"), ("B", "A")]))

    assert figures == {"A": 800_000.0, "B": 800_000.0}


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_chain_is_one_group_through_the_middle_member(regime: str) -> None:
    """``G1 -> X -> Y``: G1 controls Y indirectly, so all three are one 1,200,000 group.

    Before the fix Y sat in a group "X" that no longer contained X (400,000) and X
    in G1's group without Y (800,000).
    """
    figures = _threshold_figures(_resolve(regime, ["G1", "X", "Y"], [("G1", "X"), ("X", "Y")]))

    assert figures == {"G1": 1_200_000.0, "X": 1_200_000.0, "Y": 1_200_000.0}


@pytest.mark.parametrize("regime", ["crr", "b31"])
@pytest.mark.parametrize(
    "edges",
    [[("P1", "Y"), ("P2", "Y")], [("P2", "Y"), ("P1", "Y")]],
    ids=["p1_row_first", "p2_row_first"],
)
def test_shared_member_counts_in_each_group_whatever_the_row_order(
    regime: str, edges: list[tuple[str, str]]
) -> None:
    """``P1 -> Y`` and ``P2 -> Y``: groups {P1, Y} and {P2, Y}, 800,000 each.

    Y counts toward BOTH leads, and Y's own figure is the larger group (800,000).
    The two leads are NOT merged through Y: 1,200,000 on any row would be the
    undirected union-find over-reach; 1,600,000 on Y would be summing its groups.
    Before the fix one lead lost Y (400,000) — P2 or P1 depending on row order.
    """
    figures = _threshold_figures(_resolve(regime, ["P1", "P2", "Y"], edges))

    assert figures == {"P1": 800_000.0, "P2": 800_000.0, "Y": 800_000.0}


def test_lending_group_totals_report_each_maximal_group_once() -> None:
    """Chain + shared member: one row per group, keyed by its lead.

    ``G1 -> X -> Y`` is one group (X's reach is inside G1's), and ``P1 -> Z``,
    ``P2 -> Z`` are two groups sharing Z.
    """
    result = _resolve(
        "crr",
        ["G1", "X", "Y", "P1", "P2", "Z"],
        [("G1", "X"), ("X", "Y"), ("P1", "Z"), ("P2", "Z")],
    )

    totals = result.lending_group_totals.collect().sort("lending_group_reference")

    assert totals.select(
        "lending_group_reference", "adjusted_exposure", "exposure_count"
    ).rows() == [
        ("G1", 1_200_000.0, 3),
        ("P1", 800_000.0, 2),
        ("P2", 800_000.0, 2),
    ]


def test_overlap_and_cycle_are_named_by_hie007() -> None:
    """A shared member and a cycle each raise one HIE007 WARNING; a plain chain none."""
    result = _resolve(
        "crr",
        ["A", "B", "P1", "P2", "Y", "G1", "X", "Z"],
        [("A", "B"), ("B", "A"), ("P1", "Y"), ("P2", "Y"), ("G1", "X"), ("X", "Z")],
    )

    hie007 = [e for e in result.hierarchy_errors if e.code == "HIE007"]

    assert sorted(e.actual_value for e in hie007) == ["A, B", "P1, P2"]


# ---------------------------------------------------------------------------
# End to end: a mutual pair over the threshold is no longer retail — both regimes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_mutual_pair_over_the_threshold_is_not_regulatory_retail(regime: str) -> None:
    """Two natural persons, 500,000 each, mapped ``A <-> B``: 1,000,000 owed by the group.

    Over CRR EUR 1m x 0.8732 = GBP 873,200 and over PS1/26 GBP 880,000, so neither
    loan qualifies as regulatory retail: 100% (``crr_non_regulatory_retail_rw`` /
    ``b31_retail_non_regulatory_rw``), not 75%. RWA 500,000 per loan (was 375,000).
    """
    bundle = make_raw_bundle(
        counterparties=_counterparties(["A", "B"]),
        loans=_loans({"A": 500_000.0, "B": 500_000.0}),
        lending_mappings=_mappings([("A", "B"), ("B", "A")]),
    )

    result = PipelineOrchestrator().run_with_data(bundle, _config(regime))
    df = result.results.collect().sort("exposure_reference")

    assert df["lending_group_adjusted_exposure"].to_list() == [1_000_000.0, 1_000_000.0]
    assert df["qualifies_as_retail"].to_list() == [False, False]
    assert df["risk_weight"].to_list() == [1.0, 1.0]
    assert df["rwa_final"].to_list() == [500_000.0, 500_000.0]


@pytest.mark.parametrize(
    ("regime", "supporting_factor", "rwa_per_loan", "s_trea"),
    [("crr", 0.7619, 91_428.0, None), ("b31", 1.0, 120_000.0, 240_000.0)],
    ids=["crr", "b31"],
)
def test_rated_sme_pair_over_the_threshold_falls_to_its_corporate_rating_weight(
    regime: str, supporting_factor: float, rwa_per_loan: float, s_trea: float | None
) -> None:
    """SME corporates A and B, managed as retail, 600,000 each, external CQS 1; ``A <-> B``.

    The group owes 1,200,000, over CRR GBP 873,200 and PS1/26 GBP 880,000, so
    neither loan is regulatory retail and each takes its corporate rating weight:
    20% at CQS 1, BELOW the 75% retail weight. Here the fix LOWERS SA RWA:

    - CRR: 75% x 0.7619 x 1,200,000 = 685,710 becomes 20% x 0.7619 x 1,200,000 =
      182,856 (E* is 1,200,000, under the GBP 2,183,000 tier, so 0.7619 both ways).
    - Basel 3.1: 900,000 becomes 240,000, and the output floor's S-TREA falls with
      it, 900,000 to 240,000 (an SA-only book: S-TREA is its SA RWA). CRR has no
      output floor, so no summary.

    Before the fix each loan was tested alone at 600,000: retail, 75%.
    """
    counterparties = _counterparties(["A", "B"], sme=True).with_columns(
        pl.lit(True).alias("is_managed_as_retail")
    )
    bundle = make_raw_bundle(
        counterparties=counterparties,
        loans=_loans({"A": 600_000.0, "B": 600_000.0}, product="TERM_LOAN"),
        lending_mappings=_mappings([("A", "B"), ("B", "A")]),
        ratings=_external_ratings(["A", "B"], cqs=1),
    )

    result = PipelineOrchestrator().run_with_data(bundle, _config(regime))
    df = result.results.collect().sort("exposure_reference")
    summary = result.output_floor_summary

    assert df["lending_group_adjusted_exposure"].to_list() == [1_200_000.0, 1_200_000.0]
    assert df["qualifies_as_retail"].to_list() == [False, False]
    assert df["risk_weight"].to_list() == [0.20, 0.20]
    assert df["supporting_factor"].to_list() == [supporting_factor, supporting_factor]
    assert df["rwa_final"].to_list() == pytest.approx([rwa_per_loan, rwa_per_loan])
    assert (summary.s_trea if summary is not None else None) == pytest.approx(s_trea)


@pytest.mark.parametrize("regime", ["crr", "b31"])
@pytest.mark.parametrize(
    "edges",
    [[("P1", "Y"), ("P2", "Y")], [("P2", "Y"), ("P1", "Y")]],
    ids=["p1_row_first", "p2_row_first"],
)
def test_shared_member_is_tested_against_its_largest_group_not_its_lowest_keyed(
    regime: str, edges: list[tuple[str, str]]
) -> None:
    """Natural persons P1 100,000, Y 300,000, P2 700,000; ``P1 -> Y``, ``P2 -> Y``.

    Y's groups are {P1, Y} = 400,000 and {P2, Y} = 1,000,000. Y is tested against
    the LARGER, which sits under the HIGHER-sorted lead: 1,000,000 is over CRR
    EUR 1m x 0.8732 = GBP 873,200 and over PS1/26 GBP 880,000, so L_Y is not
    regulatory retail - 100%, RWA 300,000. Taking the smaller group or the
    lowest-keyed one tests Y at 400,000 in either row order (75% retail, RWA
    225,000); so did the pre-fix ``keep="first"`` whenever P1's mapping row came
    first.
    """
    bundle = make_raw_bundle(
        counterparties=_counterparties(["P1", "P2", "Y"]),
        loans=_loans({"P1": 100_000.0, "P2": 700_000.0, "Y": 300_000.0}),
        lending_mappings=_mappings(edges),
    )

    result = PipelineOrchestrator().run_with_data(bundle, _config(regime))
    rows = result.results.collect().filter(pl.col("exposure_reference") == "L_Y").to_dicts()

    assert len(rows) == 1, "L_Y must reach the results exactly once"
    row = rows[0]
    assert row["lending_group_reference"] == "P2"
    assert row["lending_group_adjusted_exposure"] == 1_000_000.0
    assert row["qualifies_as_retail"] is False
    assert row["rwa_final"] == pytest.approx(300_000.0)


# ---------------------------------------------------------------------------
# CRR Art. 501 E*: the calculators' grouping is the hierarchy's
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "edges",
    [[("P1", "Y"), ("P2", "Y")], [("P2", "Y"), ("P1", "Y")]],
    ids=["p1_row_first", "p2_row_first"],
)
def test_e_star_on_the_pipeline_counts_the_shared_member_for_each_lead(
    edges: list[tuple[str, str]],
) -> None:
    """SME corporates P1 (100,000), P2 (500,000), Y (2,000,000); ``P1 -> Y``, ``P2 -> Y``.

    E*: P1 = 2,100,000 ({P1, Y}); P2 = 2,500,000 ({P2, Y}); Y = 2,500,000 (largest).
    Over the EUR 2.5m x 0.8732 = GBP 2,183,000 tier, P2's factor is
    (2,183,000 x 0.7619 + 317,000 x 0.85) / 2,500,000 = 0.77307108. A stale
    single-key E* window gives one lead its own drawn alone (0.7619).
    """
    bundle = make_raw_bundle(
        counterparties=_counterparties(["P1", "P2", "Y"], sme=True),
        loans=_loans({"P1": 100_000.0, "P2": 500_000.0, "Y": 2_000_000.0}, product="TERM_LOAN"),
        lending_mappings=_mappings(edges),
    )

    result = PipelineOrchestrator().run_with_data(bundle, _config("crr"))
    df = result.results.collect().sort("exposure_reference")

    assert df["e_star_group_drawn"].to_list() == [2_100_000.0, 2_500_000.0, 2_500_000.0]
    p2_factor = df.filter(pl.col("exposure_reference") == "L_P2")["supporting_factor"][0]
    assert p2_factor == pytest.approx((2_183_000.0 * 0.7619 + 317_000.0 * 0.85) / 2_500_000.0)


def test_e_star_helper_reads_the_mapping_not_the_representative_key() -> None:
    """The helper given the mapping table aggregates over every group, not one key per row.

    ``lending_group_reference`` on the rows carries ONE representative group per
    counterparty (here Y -> P1), which cannot express Y's membership of P2's
    group. P2's E* must still be 800,000.
    """
    frame = pl.LazyFrame(
        {
            "exposure_reference": ["L_P1", "L_P2", "L_Y"],
            "counterparty_reference": ["P1", "P2", "Y"],
            "lending_group_reference": ["P1", "P2", "P1"],
            "drawn_amount": [_DRAWN] * 3,
            "interest": [0.0] * 3,
            "residential_collateral_value": [0.0] * 3,
        }
    )
    config = _config("crr")

    df = compute_e_star_group_drawn(
        frame, config, lending_mappings=_mappings([("P1", "Y"), ("P2", "Y")]).lazy()
    ).collect()

    assert df["e_star_group_drawn"].to_list() == [800_000.0, 800_000.0, 800_000.0]


# ---------------------------------------------------------------------------
# Solo / sub-consolidated runs: increments per group, the maximum taken after
# ---------------------------------------------------------------------------


def _memberships(edges: list[tuple[str, str]]) -> pl.LazyFrame | None:
    """The production resolution of ``edges`` into (group, member) pairs."""
    from rwa_calc.engine.hierarchy.lending_groups import resolve_lending_groups

    return resolve_lending_groups(_mappings(edges).lazy()).memberships


def _frame(rows: list[tuple[str, str, float]]) -> pl.LazyFrame:
    """(exposure, counterparty, drawn) on the hierarchy-resolved shape, no cover."""
    return pl.LazyFrame(
        {
            "exposure_reference": [r[0] for r in rows],
            "counterparty_reference": [r[1] for r in rows],
            "lending_group_reference": [None] * len(rows),
            "drawn_amount": [r[2] for r in rows],
            "interest": [0.0] * len(rows),
            "residential_collateral_value": [0.0] * len(rows),
            "exposure_for_retail_threshold": [r[2] for r in rows],
        },
        schema_overrides={"lending_group_reference": pl.String},
    )


def test_scoped_run_threshold_counts_the_shared_member_booked_elsewhere() -> None:
    """Solo run books P2 only; the group also books P1 and Y. ``P1 -> Y``, ``P2 -> Y``.

    P2's group {P2, Y} owes 800,000 to the banking group: own 400,000 plus 400,000
    booked in another entity. The increment is per group and the maximum taken
    after adding it, so P2's out-of-scope figure is 400,000 — not 0 (Y keyed to
    P1's group) and not 800,000 (P1's debt is not P2's group's).
    """
    memberships = _memberships([("P1", "Y"), ("P2", "Y")])
    own = _frame([("L_P2", "P2", _DRAWN)])
    whole = _frame([("L_P1", "P1", _DRAWN), ("L_P2", "P2", _DRAWN), ("L_Y", "Y", _DRAWN)])

    increments = whole_group_increments(own, whole, memberships=memberships)
    df = attach_out_of_scope_threshold(own, increments, memberships=memberships).collect()

    assert df["out_of_scope_group_adjusted_exposure"].to_list() == [400_000.0]


def test_scoped_run_e_star_adds_the_group_increment_per_group() -> None:
    """The same solo run: P2's E* is its group's 800,000 owed to the banking group."""
    memberships = _memberships([("P1", "Y"), ("P2", "Y")])
    own = _frame([("L_P2", "P2", _DRAWN)])
    whole = _frame([("L_P1", "P1", _DRAWN), ("L_P2", "P2", _DRAWN), ("L_Y", "Y", _DRAWN)])
    increments = whole_group_increments(own, whole, memberships=memberships)

    df = compute_e_star_group_drawn(
        own,
        _config("crr"),
        group_increments=increments,
        lending_mappings=_mappings([("P1", "Y"), ("P2", "Y")]).lazy(),
    ).collect()

    assert df["e_star_group_drawn"].to_list() == [800_000.0]
