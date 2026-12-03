"""Independent PRA001 geographic evidence from input tables to taxonomy facts.

PS1/26 Annex II §3.4 ¶¶86–87 distinguishes immediate and ultimate obligor
residence; §§3.4.1–3.4.2 specify the SA/IRB numerators and row hierarchies.
Money below is derived from the synthetic transactions and the effective
PRA Rulebook, not from either the ledger or another template's results.
"""

from __future__ import annotations

import math
from statistics import NormalDist
from typing import TYPE_CHECKING

import polars as pl
import pytest

from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.c08_01_rows import purchased_credit_exprs
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.fixtures.raw_bundle import make_raw_bundle
from tests.properties.portfolios import ExposureSpec, build_bundle, config_for

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawDataBundle

SA = "OF09.01.01.01"
IRB = "OF09.02.01.01"
ALL_COUNTRIES = "x1"
REVENUE = 100_000_000  # Other general corporates, neither SME nor large.
FIRB_LGD = 0.40  # IRB Article 161(1)(aa), nonfinancial senior unsecured.
IRB_M = 5.0  # Residual contractual maturities beyond the Article 162(2) cap.
NORMAL = NormalDist()


@pytest.fixture(scope="module")
def facts() -> pl.DataFrame:
    """Run a mixed five-obligor book and return the PRA001 canonical facts."""
    inputs = build_bundle(
        (
            ExposureSpec(
                drawn=1_000,
                off_bs_nominal=200,
                off_bs_risk_type="OC",
                external_cqs=3,
                country_code="FR",
                annual_revenue=REVENUE,
                guarantee_amount=400,
                guarantor_entity_type="corporate",
                guarantor_cqs=1,
            ),
            ExposureSpec(drawn=300, external_cqs=2, country_code="GB", annual_revenue=REVENUE),
            ExposureSpec(
                drawn=800,
                off_bs_nominal=200,
                off_bs_risk_type="OC",
                internal_pd=0.01,
                country_code="FR",
                annual_revenue=REVENUE,
            ),
            ExposureSpec(drawn=1_200, internal_pd=0.02, country_code="GB", annual_revenue=REVENUE),
            ExposureSpec(
                drawn=500,
                internal_pd=0.03,
                country_code="DE",
                annual_revenue=REVENUE,
                is_specialised_lending=True,
            ),
        )
    )
    assert inputs.contingents is not None
    assert inputs.model_permissions is not None
    # Grant Slotting for specialised lending and F-IRB for the rest. An
    # accidental fallback from A-IRB with missing own LGD is not a clean case.
    raw = make_raw_bundle(
        counterparties=inputs.counterparties.with_columns(
            pl.col("annual_revenue").fill_null(REVENUE)
        ),
        loans=inputs.loans.with_columns(pl.lit(True).alias("due_diligence_performed")),
        contingents=inputs.contingents.with_columns(
            pl.lit(True).alias("due_diligence_performed"),
            pl.lit(True).alias("is_obs_commitment"),
        ),
        ratings=inputs.ratings,
        guarantees=inputs.guarantees,
        specialised_lending=inputs.specialised_lending,
        model_permissions=inputs.model_permissions.filter(
            (pl.col("approach") == "slotting")
            | (
                (pl.col("approach") == "foundation_irb")
                & (pl.col("exposure_class") != "specialised_lending")
            )
        ),
    )
    return _canonical_facts(raw)


def _canonical_facts(raw: RawDataBundle) -> pl.DataFrame:
    config = config_for("B31")
    result = PipelineOrchestrator().run_with_data(raw, config)
    assert not result.errors, result.errors
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    header = ReturnHeader("5493001KJTIIGC8Y1R12", config.reporting_date, "PRA001")
    return build_canonical_return(corep, header).canonical.facts


def _fact(
    facts: pl.DataFrame,
    table: str,
    member: str,
    row: str,
    column: str,
    *,
    axis: str = "open_key",
) -> float:
    address = f"{table} {axis}={member} r{row} c{column}"
    matches = facts.filter(
        (pl.col("table") == table)
        & (pl.col(axis) == member)
        & (pl.col("row") == row)
        & (pl.col("column") == column)
    )
    assert matches.height == 1, f"{address}: expected exactly one fact"
    value = matches["value"].item()
    assert value is not None, f"{address}: expected a non-null numeric fact"
    return value


# SA Article 111(1) & Table A1 row 5: 200 x 40% = 80. Credit Risk Mitigation
# Article 235(1): cover 400 of the FR drawn 1,000 with a GB CQS1 guarantee; the
# 600 residuum stays FR. SA Article 122(2), Table 6: CQS1/2/3 are 20/50/75%.
SA_EXPECTED = {
    "FR": (1_000 + 200, 1_000 - 400 + 200 * 0.4, (1_000 - 400 + 200 * 0.4) * 0.75),
    "GB": (300, 300 + 400, 300 * 0.50 + 400 * 0.20),
    ALL_COUNTRIES: (1_500, 1_380, 740),
}


@pytest.mark.parametrize("country", ("FR", "GB", ALL_COUNTRIES))
@pytest.mark.parametrize("row", ("0070", "0170"))
def test_of09_01_sa_exposure_geography_and_rwea(
    facts: pl.DataFrame, country: str, row: str
) -> None:
    """Original exposure stays with FR; GBP 400 of EAD and GBP 80 RWEA go to GB."""
    for column, expected in zip(("0010", "0075", "0090"), SA_EXPECTED[country], strict=True):
        assert _fact(facts, SA, country, row, column) == pytest.approx(expected, rel=0, abs=1e-8), (
            f"{SA} {country} r{row} c{column}"
        )


def _irb_rwea(ead: float, pd: float) -> float:
    """IRB Article 153(1)(c), senior unsecured nonfinancial corporate."""
    a = -math.expm1(-50 * pd) / -math.expm1(-50)
    correlation = 0.12 * a + 0.24 * (1 - a)
    b = (0.11852 - 0.05478 * math.log(pd)) ** 2
    maturity_adjustment = (1 + (IRB_M - 2.5) * b) / (1 - 1.5 * b)
    conditional_pd = NORMAL.cdf(
        (NORMAL.inv_cdf(pd) + math.sqrt(correlation) * NORMAL.inv_cdf(0.999))
        / math.sqrt(1 - correlation)
    )
    return 12.5 * FIRB_LGD * (conditional_pd - pd) * maturity_adjustment * ead


# IRB Article 166C(1) uses the SA Article 111 CCF for this commitment, not
# 100% of the nominal. Article 158(5): EL amount = PD x LGD x exposure value.
FR_EAD = 800 + 200 * 0.4
GB_EAD = 1_200
FR_PD, GB_PD = 0.01, 0.02
SLOTTING_GROSS = 500
# Art. 151(5) (as amended by PRA2026/24) sends slotting exposures to Art.
# 153(5) Table A and Arts. 166A–166C. Strong project finance at long maturity
# uses 70%; Article 158(6) Table B assigns 0.4% EL.
SLOTTING_RWA = SLOTTING_GROSS * 0.70
SLOTTING_EL = SLOTTING_GROSS * 0.004
IRB_EXPECTED = {
    "FR": (1_000, FR_PD, FR_EAD, _irb_rwea(FR_EAD, FR_PD), FR_PD * FIRB_LGD * FR_EAD),
    "GB": (1_200, GB_PD, GB_EAD, _irb_rwea(GB_EAD, GB_PD), GB_PD * FIRB_LGD * GB_EAD),
    ALL_COUNTRIES: (
        2_200,
        (FR_PD * FR_EAD + GB_PD * GB_EAD) / (FR_EAD + GB_EAD),
        FR_EAD + GB_EAD,
        _irb_rwea(FR_EAD, FR_PD) + _irb_rwea(GB_EAD, GB_PD),
        FIRB_LGD * (FR_PD * FR_EAD + GB_PD * GB_EAD),
    ),
}


@pytest.mark.parametrize("country", ("FR", "GB", ALL_COUNTRIES))
@pytest.mark.parametrize("row", ("0030", "0055", "0150"))
def test_of09_02_firb_exposure_and_rwea(facts: pl.DataFrame, country: str, row: str) -> None:
    """The two parent rows include the German slotting exposure, unlike r0055."""
    gross, pd, ead, rwa, el = IRB_EXPECTED[country]
    if country == ALL_COUNTRIES and row in {"0030", "0150"}:
        gross += SLOTTING_GROSS
        ead += SLOTTING_GROSS
        rwa += SLOTTING_RWA
        el += SLOTTING_EL
    expected = {"0010": gross, "0080": pd, "0090": FIRB_LGD, "0105": ead, "0110": rwa, "0130": el}
    for column, value in expected.items():
        tolerance = 1e-10 if column in {"0080", "0090"} else 1e-6
        assert _fact(facts, IRB, country, row, column) == pytest.approx(
            value, rel=0, abs=tolerance
        ), f"{IRB} {country} r{row} c{column}"


@pytest.mark.parametrize("country", ("DE", ALL_COUNTRIES))
def test_of09_02_slotting_is_separate_from_firb_and_has_no_rated_parameters(
    facts: pl.DataFrame, country: str
) -> None:
    """Annex II §3.4.2 r0045 separates slotting and c0090 has no available LGD."""
    row = "0045"
    for column, expected in {
        "0010": SLOTTING_GROSS,
        "0105": SLOTTING_GROSS,
        "0110": SLOTTING_RWA,
        "0130": SLOTTING_EL,
    }.items():
        assert _fact(facts, IRB, country, row, column) == pytest.approx(expected, rel=0, abs=1e-8)
    assert facts.filter(
        (pl.col("table") == IRB)
        & (pl.col("open_key") == country)
        & (pl.col("row") == row)
        & pl.col("column").is_in(("0080", "0090"))
        & pl.col("value").is_not_null()
    ).is_empty()


def test_the_same_independent_totals_reach_of07_and_of08(facts: pl.DataFrame) -> None:
    """A cross-template tie-out alone can agree incorrectly; check both against the inputs."""
    sa_gross, sa_ead, sa_rwa = SA_EXPECTED[ALL_COUNTRIES]
    irb_gross, _, irb_ead, irb_rwa, irb_el = IRB_EXPECTED[ALL_COUNTRIES]
    for table, sheet, expected in (
        ("OF07.00.01.01", "0008", {"0010": sa_gross, "0200": sa_ead, "0220": sa_rwa}),
        (
            "OF08.01.01.01",
            "0012",
            {"0020": irb_gross, "0110": irb_ead, "0260": irb_rwa, "0280": irb_el},
        ),
    ):
        for column, value in expected.items():
            assert _fact(facts, table, sheet, "0010", column, axis="sheet") == pytest.approx(
                value, rel=0, abs=1e-6
            ), f"{table} z{sheet} r0010 c{column}"


@pytest.fixture(scope="module")
def receivables_facts() -> pl.DataFrame:
    """Each country contains an Article 157 receivable and an ordinary control."""
    inputs = build_bundle(
        (
            ExposureSpec(
                drawn=450,
                country_code="FR",
                annual_revenue=REVENUE,
                internal_pd=0.01,
                purchased_receivables_subtype="senior",
            ),
            ExposureSpec(drawn=300, country_code="FR", annual_revenue=REVENUE, internal_pd=0.01),
            ExposureSpec(
                entity_type="individual",
                drawn=600,
                country_code="GB",
                internal_pd=0.02,
                firm_lgd=0.35,
                purchased_receivables_subtype="senior",
            ),
            ExposureSpec(
                entity_type="individual",
                drawn=200,
                country_code="GB",
                internal_pd=0.02,
                firm_lgd=0.35,
            ),
        )
    )
    assert inputs.model_permissions is not None
    return _canonical_facts(
        make_raw_bundle(
            counterparties=inputs.counterparties.with_columns(
                pl.lit("GBP").alias("borrower_income_currency"),
            ),
            loans=inputs.loans,
            ratings=inputs.ratings,
            model_permissions=inputs.model_permissions.filter(
                (
                    (pl.col("approach") == "foundation_irb")
                    & (pl.col("exposure_class") == "corporate")
                )
                | (
                    (pl.col("approach") == "advanced_irb")
                    & (pl.col("exposure_class") == "retail_other")
                )
            ),
        )
    )


@pytest.mark.parametrize(
    ("country", "parent", "receivables", "other", "pr_amount", "control_amount"),
    [
        ("FR", "0030", "0049", "0055", 450, 300),
        ("GB", "0060", "0105", "0130", 600, 200),
        (ALL_COUNTRIES, "0030", "0049", "0055", 450, 300),
        (ALL_COUNTRIES, "0060", "0105", "0130", 600, 200),
    ],
)
def test_of09_02_purchased_receivable_rows_exclude_the_ordinary_loan_control(
    receivables_facts: pl.DataFrame,
    country: str,
    parent: str,
    receivables: str,
    other: str,
    pr_amount: int,
    control_amount: int,
) -> None:
    """Annex II §3.4.2.1: purchased receivables and ordinary loans must not overlap.

    Taxonomy rules boe_b0783 and boe_b0785 require disjoint row partitions.
    Cross-template rules that compare residual rows to non-residual OF08
    sheets are a separate known publisher issue (PI-15), not a basis to empty
    the purchased-receivables rows.
    """
    for column in ("0010", "0105"):
        assert _fact(receivables_facts, IRB, country, parent, column) == pr_amount + control_amount
        assert _fact(receivables_facts, IRB, country, receivables, column) == pr_amount
        assert _fact(receivables_facts, IRB, country, other, column) == control_amount


def _retail_rwea(ead: float) -> float:
    """IRB Article 154(1)(b) and (5), retail purchased credit in other retail."""
    pd, lgd = 0.02, 0.35
    a = -math.expm1(-35 * pd) / -math.expm1(-35)
    correlation = 0.03 * a + 0.16 * (1 - a)
    conditional_pd = NORMAL.cdf(
        (NORMAL.inv_cdf(pd) + math.sqrt(correlation) * NORMAL.inv_cdf(0.999))
        / math.sqrt(1 - correlation)
    )
    return 12.5 * lgd * (conditional_pd - pd) * ead


@pytest.mark.parametrize(
    ("sheet", "pr_amount", "full_amount", "pr_rwa", "full_rwa"),
    [
        ("0012", 450, 750, _irb_rwea(450, 0.01), _irb_rwea(750, 0.01)),
        ("0017", 600, 800, _retail_rwea(600), _retail_rwea(800)),
    ],
)
def test_of08_01_purchased_receivables_are_a_memo_not_an_additive_breakdown(
    receivables_facts: pl.DataFrame,
    sheet: str,
    pr_amount: int,
    full_amount: int,
    pr_rwa: float,
    full_rwa: float,
) -> None:
    """Annex II §3.3.3.1 r0175 discloses part of r0070; neither total changes."""
    table = "OF08.01.01.01"
    for column, memo, total in (
        ("0020", pr_amount, full_amount),
        ("0110", pr_amount, full_amount),
        ("0260", pr_rwa, full_rwa),
    ):
        for row, expected in (("0010", total), ("0070", total), ("0175", memo)):
            assert _fact(
                receivables_facts, table, sheet, row, column, axis="sheet"
            ) == pytest.approx(expected, rel=0, abs=1e-6), f"{table} z{sheet} r{row} c{column}"


def test_of08_purchase_memo_discriminator_excludes_dilution_and_other_classes() -> None:
    """Credit/dilution is a distinct risk axis, even if they share the receivable."""
    frame = pl.DataFrame(
        {
            "purchased_receivables_subtype": [
                "senior",
                "subordinated",
                "dilution_risk",
                "senior",
                None,
            ],
            "reporting_class_origin": [
                "corporate",
                "retail_other",
                "corporate",
                "institution",
                "corporate",
            ],
        }
    )
    exprs = purchased_credit_exprs(set(frame.columns), "BASEL_3_1")
    assert frame.select(exprs).to_series().to_list() == [True, True, False, False, False]
    assert not purchased_credit_exprs(set(frame.columns), "CRR")


def test_of08_purchase_memo_is_not_populated_on_other_class_sheets(
    facts: pl.DataFrame, receivables_facts: pl.DataFrame
) -> None:
    """No purchased-credit input produces no memo; positive facts use only the correct classes."""
    table = "OF08.01.01.01"
    memo = (pl.col("table") == table) & (pl.col("row") == "0175") & (pl.col("column") == "0020")
    assert facts.filter(memo).is_empty()
    assert _fact(receivables_facts, table, "0001", "0175", "0020", axis="sheet") == 600
    assert _fact(receivables_facts, table, "0002", "0175", "0020", axis="sheet") == 450
    populated_classes = receivables_facts.filter(
        memo & (~pl.col("sheet").is_in(("0001", "0002"))) & (pl.col("value") != 0.0)
    )
    assert set(populated_classes["sheet"]) == {"0012", "0017"}
