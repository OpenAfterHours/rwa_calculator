"""One invoice pool can have non-payment risk and a distinct dilution risk.

Commercial motivation: invoice finance can be combined with separately
defined debtor protection (Lloyds Bank Invoice Finance and HSBC Receivables
Finance Credit Protection). These fixtures represent exposures already
determined to be purchased receivables; a product name does not make them so.

Rule oracle: PRA PS1/26 Art. 153(1), 157, 158(5)/(10), 160(6), 161(1)(e)/(g);
Annex II §3.3.3.1 puts dilution in r0180, not the obligor grades in r0070.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from math import exp, log, sqrt
from statistics import NormalDist

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep import c08_01_rows
from rwa_calc.reporting.corep.crm_substitution import irb_origin_inflows
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import CanonicalReturn, ReturnHeader
from rwa_filer.validate.returns import validate_return
from tests.fixtures.raw_bundle import make_raw_bundle
from tests.properties.portfolios import ExposureSpec, build_bundle

AS_OF = date(2027, 3, 31)
ONE_YEAR = date(2028, 3, 30)  # 365 days; assume dilution is monitored and resolved in a year.
CORPORATE_FIRB = "0012"
IRB = "OF08.01.01.01"
GRADE_TABLE = "OF08.02.01.01"
DEFAULT_EAD = 450_000.0
DILUTION_EAD = 100_000.0
ORDINARY_EAD = 300_000.0
DEFAULT_PD = 0.01
DILUTION_EL_RATE = 0.025


def _rwea(ead: float, pd: float, lgd: float) -> float:
    # Non-SME and non-financial sector; remaining maturity of one gives MA=1.
    normal = NormalDist()
    r = 0.12 + 0.12 * (exp(-50 * pd) - exp(-50)) / (1 - exp(-50))
    tail = normal.cdf((normal.inv_cdf(pd) + sqrt(r) * normal.inv_cdf(0.999)) / sqrt(1 - r))
    b = (0.11852 - 0.05478 * log(pd)) ** 2
    maturity_adjustment = (1 + (1 - 2.5) * b) / (1 - 1.5 * b)
    return 12.5 * ead * lgd * (tail - pd) * maturity_adjustment


@pytest.fixture(scope="module")
def result() -> tuple[pl.DataFrame, CanonicalReturn]:
    """Run separately attested credit/default and dilution legs alongside a loan."""
    exposures = (
        ExposureSpec(drawn=DEFAULT_EAD, purchased_receivables_subtype="senior"),
        ExposureSpec(drawn=DILUTION_EAD, purchased_receivables_subtype="dilution_risk"),
        ExposureSpec(drawn=ORDINARY_EAD),
    )
    inputs = build_bundle(
        tuple(
            replace(spec, internal_grade=grade, internal_pd=DEFAULT_PD, annual_revenue=200_000_000)
            for spec, grade in zip(exposures, ("G1", "DILUTION", "G1"), strict=True)
        )
    )
    assert inputs.model_permissions is not None
    assert inputs.ratings is not None
    raw = make_raw_bundle(
        counterparties=inputs.counterparties,
        loans=inputs.loans.with_columns(
            pl.lit(ONE_YEAR).alias("maturity_date"),
            pl.when(pl.col("loan_reference") == "LN001")
            .then(pl.lit(DILUTION_EL_RATE))
            .otherwise(pl.lit(None, dtype=pl.Float64))
            .alias("el_dilution_estimate"),
        ),
        ratings=inputs.ratings.with_columns(
            pl.when(pl.col("counterparty_reference") == "CP001")
            .then(pl.lit(None, dtype=pl.Float64))
            .otherwise(pl.col("pd"))
            .alias("pd"),
        ),
        model_permissions=inputs.model_permissions.filter(
            (pl.col("approach") == "foundation_irb") & (pl.col("exposure_class") == "corporate")
        ),
    )
    run = PipelineOrchestrator().run_with_data(
        raw, CalculationConfig.basel_3_1(reporting_date=AS_OF, permission_mode=PermissionMode.IRB)
    )
    assert not run.errors, run.errors
    corep = COREPGenerator().generate_from_lazyframe(
        run.results, framework="BASEL_3_1", output_floor_summary=run.output_floor_summary
    )
    facts = build_canonical_return(corep, ReturnHeader("5493001KJTIIGC8Y1R12", AS_OF, "PRA001"))
    return run.results.collect(), facts.canonical


def _fact(facts: pl.DataFrame, row: str, column: str) -> float | None:
    match = facts.filter(
        (pl.col("table") == IRB)
        & (pl.col("sheet") == CORPORATE_FIRB)
        & (pl.col("row") == row)
        & (pl.col("column") == column)
    )
    assert match.height <= 1, (row, column, match.height)
    return match["value"].item() if match.height else None


@pytest.mark.parametrize(
    ("reference", "ead", "pd", "lgd"),
    [
        ("LN000", DEFAULT_EAD, DEFAULT_PD, 0.40),
        ("LN001", DILUTION_EAD, DILUTION_EL_RATE, 1.00),
        ("LN002", ORDINARY_EAD, DEFAULT_PD, 0.40),
    ],
    ids=("purchased-default", "purchased-dilution", "ordinary-control"),
)
def test_nonpayment_and_dilution_have_independent_parameters(
    result: tuple[pl.DataFrame, CanonicalReturn], reference: str, ead: float, pd: float, lgd: float
) -> None:
    """Art. 160(6) derives dilution PD from its own EL estimate, not borrower PD."""
    ledger, _ = result
    matches = ledger.filter(pl.col("source_exposure_reference") == reference)
    assert matches.height == 1
    row = matches.row(0, named=True)
    assert row["reporting_approach_origin"] == "foundation_irb"
    assert row["ead_final"] == ead
    assert row["pd_floored"] == pd
    assert row["lgd"] == lgd
    assert row["expected_loss"] == pytest.approx(pd * lgd * ead, rel=0, abs=1e-8)
    assert row["rwa_pre_floor"] == pytest.approx(_rwea(ead, pd, lgd), rel=0, abs=0.0002)


@pytest.mark.parametrize(
    ("column", "purchased", "dilution", "ordinary"),
    [
        ("0020", DEFAULT_EAD, DILUTION_EAD, ORDINARY_EAD),  # original exposure
        ("0090", DEFAULT_EAD, DILUTION_EAD, ORDINARY_EAD),  # pre-CCF, after substitution
        ("0110", DEFAULT_EAD, DILUTION_EAD, ORDINARY_EAD),  # EAD after CRM
        (
            "0260",
            _rwea(DEFAULT_EAD, DEFAULT_PD, 0.40),
            _rwea(DILUTION_EAD, DILUTION_EL_RATE, 1.00),
            _rwea(ORDINARY_EAD, DEFAULT_PD, 0.40),
        ),
        (
            "0280",
            DEFAULT_EAD * DEFAULT_PD * 0.40,
            DILUTION_EAD * DILUTION_EL_RATE,
            ORDINARY_EAD * DEFAULT_PD * 0.40,
        ),
    ],
)
def test_pra001_separates_dilution_from_grades_and_purchased_credit(
    result: tuple[pl.DataFrame, CanonicalReturn],
    column: str,
    purchased: float,
    dilution: float,
    ordinary: float,
) -> None:
    """Annex II §3.3.3.1: grade pool and dilution are distinct, r0175 is a memo."""
    _, canonical = result
    facts = canonical.facts
    for row, expected in (
        ("0175", purchased),
        ("0010", purchased + dilution + ordinary),
        ("0070", purchased + ordinary),
        ("0180", dilution),
    ):
        assert _fact(facts, row, column) == pytest.approx(expected, rel=0, abs=0.0002)

    grades = facts.filter(
        (pl.col("table") == GRADE_TABLE)
        & (pl.col("sheet") == CORPORATE_FIRB)
        & (pl.col("column") == column)
    )
    # The bought credit and the ordinary loan share a valid grade; the
    # separately estimated dilution has no place on this grade axis.
    assert grades.height == 1
    assert grades["value"].item() == pytest.approx(purchased + ordinary, rel=0, abs=0.0002)


def test_pra001_grade_tie_out_passes_filing_controls(
    result: tuple[pl.DataFrame, CanonicalReturn],
) -> None:
    """Exercise the actual BoE checks, not just the ledger and file arithmetic."""
    _, canonical = result
    validation = validate_return(canonical, taxonomy="4.1.1", today=AS_OF)
    assert validation.report is not None
    checked = {row.rule_id: row for row in validation.report.results}
    for rule in ("boe_b0752_9", "boe_b0752_10"):
        assert checked[rule].status == "PASS", checked[rule]


def test_substituted_dilution_is_separate_on_the_destination_treatment_axis() -> None:
    """Already substituted ledger legs: dilution must not become guarantor-grade credit."""
    ledger = pl.DataFrame(
        {
            "reporting_class_origin": ["corporate", "corporate"],
            "reporting_approach_origin": ["foundation_irb", "foundation_irb"],
            "reporting_approach": ["foundation_irb", "foundation_irb"],
            "post_crm_exposure_class_guaranteed": ["institution", "institution"],
            "purchased_receivables_subtype": ["dilution_risk", "senior"],
            "guaranteed_portion": [25_000.0, 40_000.0],
            "reporting_gross_on_bs": [25_000.0, 40_000.0],
            "reporting_gross_off_bs": [0.0, 0.0],
            "bs_type": ["ONB", "ONB"],
        }
    )
    cols = set(ledger.columns)
    flow = irb_origin_inflows(
        ledger.lazy(),
        cols,
        destination="irb",
        dilution_expr=c08_01_rows.dilution_risk_expr(cols, "BASEL_3_1"),
    )["institution"]
    ctx = c08_01_rows.inflow_context(flow)
    assert (flow.total, flow.on_bs, flow.off_bs) == (65_000.0, 65_000.0, 0.0)
    assert ctx.side_value("substitution_inflow_graded") == 40_000.0
    assert ctx.side_value("substitution_inflow_dilution") == 25_000.0
    assert ctx.side_value("substitution_inflow_slotting") == 0.0
    assert c08_01_rows.inflow_rows(flow) == {"0010", "0020", "0070", "0180"}
