"""
The provisions of one book are the same amount on every template that reports them.

C 07.00 col 0030 and C 08.01 col 0290 show provisions by exposure class; C 09.01 and
C 09.02 cols 0050 (general) and 0055 (specific) show them by country. Both views cover the
same exposures, so their totals agree. The country view was empty on every run until
2026-12-22, and no published rule compares the two, so nothing said so.

The other reductions of own funds that Art. 159 counts beside provisions are in C 08.01
col 0290 only: C 09.02 has no column for them.

References:
- CRR Art. 110, Art. 111(1)-(2), Art. 159
- COREP Annex II / PS1/26 Annex II: C 07.00 col 0030, C 08.01 col 0290, C 09.01 and
  C 09.02 cols 0050 and 0055
- docs/development/escape-log.md (2026-12-22)
"""

from __future__ import annotations

import polars as pl
import pytest
from tests.acceptance.reporting.test_supervisory_validations import RUNS
from tests.fixtures.reporting_outputs import ReportingOutputs

#: The registered books that state provisions. ``facility-share-binding`` states only the
#: other reductions of own funds.
PORTFOLIOS = ("default-populations", "s-trea-basis", "facility-share-binding")
_RUNS = [run for run in RUNS if run.portfolio in PORTFOLIOS]


@pytest.fixture(
    scope="module", params=_RUNS, ids=[f"{run.framework}-{run.portfolio}" for run in _RUNS]
)
def outputs(request: pytest.FixtureRequest) -> ReportingOutputs:
    return ReportingOutputs(request.param)


def test_the_books_cover_both_regimes_and_both_approaches() -> None:
    """The ties below are worth nothing on a book with no provisions."""
    assert {(run.framework, run.portfolio) for run in _RUNS} == {
        (framework, portfolio) for framework in ("CRR", "BASEL_3_1") for portfolio in PORTFOLIOS
    }


def test_standardised_provisions_are_the_same_by_class_and_by_country(
    outputs: ReportingOutputs,
) -> None:
    corep = outputs.corep(prior=False)

    by_class = _cells(corep.c07_00["total"], "0010", "0030") if corep.c07_00 else 0.0
    by_country = _cells(corep.c09_01["TOTAL"], "0170", "0050", "0055") if corep.c09_01 else 0.0

    assert by_country == pytest.approx(-by_class)
    assert (by_country > 0) == (outputs.run.portfolio != "facility-share-binding")


def test_irb_provisions_are_the_same_by_class_and_by_country(outputs: ReportingOutputs) -> None:
    corep = outputs.corep(prior=False)
    if not corep.c08_01:
        pytest.skip("a Standardised book")
    other = outputs.current.results.filter(
        pl.col("reporting_approach_origin").is_in(["foundation_irb", "advanced_irb", "slotting"])
    ).select(pl.col("reporting_own_funds_reductions").sum())

    by_class = sum(
        _cells(sheet, "0010", "0290")
        for name, sheet in corep.c08_01.items()
        if not name.startswith("total")
    )
    by_country = _cells(corep.c09_02["TOTAL"], "0150", "0050", "0055")

    assert by_class < 0
    assert by_country + other.collect().item() == pytest.approx(-by_class)


def _cells(sheet: pl.DataFrame, row: str, *columns: str) -> float:
    (cells,) = sheet.filter(pl.col("row_ref") == row).select(columns).rows()
    return sum(value or 0.0 for value in cells)
