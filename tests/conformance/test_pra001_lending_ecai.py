"""PRA001 Annex II pp. 86–87, OF07 c0230/c0235 after CRM substitution.

Measure rated corporate lending and the covered provider legs at the published
coordinates. The unrated SME example is above the Article 123 retail threshold.
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.reporting.corep.c07_ecai import lending_assessments
from tests.conformance import test_pra001_complex_facility as facility
from tests.conformance import test_pra001_complex_groups as groups
from tests.conformance import test_pra001_complex_guarantees as guarantees


def test_rated_export_bond_reports_each_recognised_provider_on_its_own_sheet() -> None:
    _, facts = guarantees._run(cancellable=False, shorter=False)
    for sheet, amount in (("0001", 23_200), ("0007", 18_400), ("0008", 4_800)):
        assert guarantees._fact(facts, guarantees._OF07, sheet, "0010", "0230") == pytest.approx(
            amount
        )


def test_unrated_connected_corporate_smes_report_the_unrated_determinant() -> None:
    _, facts = groups._run(650_000, connected=True)
    # £1.05m drawn plus £40k credit-converted commitment, at 85%.
    for sheet in ("0001", "0008"):
        assert groups._fact(facts, sheet, "0010", "0235") == pytest.approx(926_500)


def test_shared_rated_revolver_reports_the_linked_letter_of_credit_once() -> None:
    _, facts = facility._run(irb=False, inside_limit=True)
    for sheet in ("0001", "0008"):
        assert groups._fact(facts, sheet, "0010", "0230") == pytest.approx(390_000)


def test_borrower_assessment_does_not_decide_the_providers_assessment() -> None:
    ledger, _ = guarantees._run(cancellable=False, shorter=False)
    # Both guarantors still have their own ratings. Remove only the borrower's.
    ledger = ledger.with_columns(pl.lit(None, dtype=pl.Int8).alias("external_cqs"))
    available = lending_assessments(ledger)
    assert available.filter(pl.col("is_guarantee_beneficial"))["c07_rated"].to_list() == [
        True,
        True,
    ]
    assert available.filter(~pl.col("is_guarantee_beneficial"))["c07_rated"].to_list() == [False]

    # The bank's covered leg now lacks its own assessment evidence. The known
    # amounts must never produce a partial Total on this mixed portfolio.
    unresolved = ledger.with_columns(
        pl.when(pl.col("reporting_class") == "institution")
        .then(None)
        .otherwise(pl.col("guarantor_cqs"))
        .alias("guarantor_cqs")
    )
    assert "c07_rated" not in lending_assessments(unresolved).columns


def test_zero_weight_crown_leg_preserves_other_lending_assessments() -> None:
    """Annex II c0230 and c0235 measure RWEA. Zero cover RWEA adds to neither."""
    _, facts = guarantees._run(cancellable=False, shorter=False, rated_crown=False)
    for sheet, amount in (("0001", 23_200), ("0007", 18_400), ("0008", 4_800)):
        assert groups._fact(facts, sheet, "0010", "0230") == pytest.approx(amount)


def test_mixed_retail_and_corporate_smes_report_only_the_scoped_assessment_amount() -> None:
    """Annex II pp. 86–87 includes corporate and excludes retail from c0230/c0235."""
    _, facts = groups._run(1_000_000, connected=False)
    # The GBP 400k retail draw and GBP 100k unused commitment are outside this breakdown.
    for sheet in ("0008", "0001"):
        assert groups._fact(facts, sheet, "0010", "0235") == pytest.approx(850_000)
    retail = facts.filter(
        (pl.col("table") == "OF07.00.01.01")
        & (pl.col("sheet") == "0009")
        & (pl.col("column").is_in(["0230", "0235"]))
    )
    assert retail.is_empty()
