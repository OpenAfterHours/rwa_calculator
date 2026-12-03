"""Credit-risk evidence for two SMEs under common control and a partly drawn revolver.

The borrower network and the facility tree are separate. Connections are a
bank-approved input, not inferred from a credit agreement or names. A real
example of limit mechanics is the SEC-filed 2014 credit agreement (Ex. 10.1,
https://www.sec.gov/Archives/edgar/data/100826/000119312514440217/d833967dex101.htm);
the test's balances and counterparties are synthetic. PRA SS3/25 discusses
common control and economic dependence for the large exposures framework;
this test instead exercises the approved group under the credit-risk rules.

References: PS1/26 Art. 123(1)(b), 123(3)(b), 123A(1)(a), 122(11) and
111 Table A1 row 5; PS9/24 ¶2.183 explicitly excludes undrawn commitments
from the SA amount-owed test. PRA Annex II §3.2.5 maps the SA facts.
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.fixtures.raw_bundle import make_raw_bundle

REPORTING_DATE = date(2027, 3, 31)
START = date(2025, 1, 1)
END = date(2030, 1, 1)
A_DRAWN = 400_000.0
LIMIT = 500_000.0
TOTAL_SA = "0001"
RETAIL_SHEET = "0009"
CORPORATE_SHEET = "0008"


def _run(b_drawn: float, *, connected: bool) -> tuple[pl.DataFrame, pl.DataFrame]:
    borrowers = pl.DataFrame(
        {
            "counterparty_reference": ["A", "B", "P"],
            "entity_type": ["corporate"] * 3,
            "country_code": ["GB"] * 3,
            "annual_revenue": [2_000_000.0] * 3,
            # Both SME loans are managed in an otherwise qualifying diversified
            # retail cohort. P is a common control node, not itself a borrower.
            "is_managed_as_retail": [True, True, False],
        }
    )
    loans = pl.DataFrame(
        {
            "loan_reference": ["LN-A", "LN-B"],
            "counterparty_reference": ["A", "B"],
            "currency": ["GBP", "GBP"],
            "drawn_amount": [A_DRAWN, b_drawn],
            "product_type": ["term_loan", "term_loan"],
            "value_date": [START, START],
            "maturity_date": [END, END],
            "due_diligence_performed": [True, True],
        }
    )
    facilities = pl.DataFrame(
        {
            "facility_reference": ["FAC"],
            "counterparty_reference": ["A"],
            "currency": ["GBP"],
            "product_type": ["revolving_credit_facility"],
            "committed": [True],
            "is_revolving": [True],
            "risk_type": ["OC"],
            "limit": [LIMIT],
            "value_date": [START],
            "maturity_date": [END],
            "due_diligence_performed": [True],
        }
    )
    inputs = make_raw_bundle(
        counterparties=borrowers,
        loans=loans,
        facilities=facilities,
        facility_mappings=pl.DataFrame(
            {
                "parent_facility_reference": ["FAC"],
                "child_reference": ["LN-A"],
                "child_type": ["loan"],
            }
        ),
        lending_mappings=(
            pl.DataFrame(
                {
                    "parent_counterparty_reference": ["P", "P"],
                    "child_counterparty_reference": ["A", "B"],
                }
            )
            if connected
            else None
        ),
    )
    config = CalculationConfig.basel_3_1(
        reporting_date=REPORTING_DATE, enforce_retail_granularity=False
    )
    result = PipelineOrchestrator().run_with_data(inputs, config)
    assert not result.errors, result.errors
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    header = ReturnHeader("5493001KJTIIGC8Y1R12", REPORTING_DATE, "PRA001")
    return result.results.collect(), build_canonical_return(corep, header).canonical.facts


def _fact(facts: pl.DataFrame, sheet: str, row: str, column: str) -> float:
    selected = facts.filter(
        (pl.col("table") == "OF07.00.01.01")
        & (pl.col("sheet") == sheet)
        & (pl.col("row") == row)
        & (pl.col("column") == column)
    )
    assert selected.height == 1, f"OF07.00.01.01 z{sheet} r{row} c{column}: missing or duplicate"
    value = selected["value"].item()
    assert value is not None, f"OF07.00.01.01 z{sheet} r{row} c{column}: null"
    return value


@pytest.mark.parametrize(
    ("connected", "b_drawn", "classification", "risk_weight", "sheet"),
    [
        pytest.param(True, 480_000.0, "retail_other", 0.75, RETAIL_SHEET, id="connected-at-880k"),
        pytest.param(
            True, 480_000.01, "corporate_sme", 0.85, CORPORATE_SHEET, id="connected-one-penny-over"
        ),
        pytest.param(
            False, 480_000.01, "retail_other", 0.75, RETAIL_SHEET, id="same-loans-unconnected"
        ),
    ],
)
def test_connected_amount_owed_is_not_the_committed_limit_or_ccf_ead(
    connected: bool, b_drawn: float, classification: str, risk_weight: float, sheet: str
) -> None:
    """The same assets file in different class sheets solely due to the group boundary."""
    ledger, facts = _run(b_drawn, connected=connected)

    drawn = A_DRAWN + b_drawn
    undrawn = LIMIT - A_DRAWN
    undrawn_ead = undrawn * 0.40  # Article 111(1) Table A1 row 5, not a threshold input.
    assert ledger.height == 3  # Two loans and one undrawn leg, not a facility copy.
    assert set(ledger["exposure_reference"]) == {"LN-A", "LN-B", "FAC_UNDRAWN"}

    for row in ledger.iter_rows(named=True):
        expected_group = (
            drawn if connected else {"A": A_DRAWN, "B": b_drawn}[row["counterparty_reference"]]
        )
        expected_ead = {
            "LN-A": A_DRAWN,
            "LN-B": b_drawn,
            "FAC_UNDRAWN": undrawn_ead,
        }[row["exposure_reference"]]
        assert row["lending_group_adjusted_exposure"] == pytest.approx(
            expected_group, rel=0, abs=1e-8
        )
        assert row["reporting_class"] == classification
        assert row["risk_weight"] == pytest.approx(risk_weight)
        assert row["ead_final"] == pytest.approx(expected_ead, rel=0, abs=1e-8)
        assert row["rwa_pre_floor"] == pytest.approx(expected_ead * risk_weight, rel=0, abs=1e-8)

    # A missing class fact must not be interpreted as zero; the exact filed
    # class and Total each reproduce the synthetic arithmetic independently.
    for expected_sheet in (sheet, TOTAL_SA):
        for row_ref, nominal, ead in (
            ("0010", drawn + undrawn, drawn + undrawn_ead),
            ("0070", drawn, drawn),
            ("0080", undrawn, undrawn_ead),
        ):
            for column, value in (("0010", nominal), ("0200", ead), ("0220", ead * risk_weight)):
                assert _fact(facts, expected_sheet, row_ref, column) == pytest.approx(
                    value, rel=0, abs=1e-8
                )
