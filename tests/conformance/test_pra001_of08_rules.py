"""Source-to-filed-fact evidence for selected PRA001 OF 08 IRB obligations.

Sources: PRA2026/1, Annex E (IRB Part), Arts. 153(1), 158(5), 160(1), 161(1)
and 162(2), (2A)(f), 166A(2), 166C(1) and 166D(1), (3), (5); Annex D,
Art. 111(1), Table A1 row (5); Annex II §§3.3.2–3.3.4. The corporate
portfolio is non-SME, non-financial, performing, GBP, with no recognised
CRM, PMA or floor contribution to class RWEA. The independent oracles
below never read the calculator's regulatory parameters or result columns.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import exp, log, sqrt
from statistics import NormalDist

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.fixtures.raw_bundle import make_raw_bundle

DATE = date(2027, 3, 31)
START = date(2025, 3, 31)
MATURITY = date(2033, 3, 31)
TABLE_1 = "OF08.01.01.01"
TABLE_2 = "OF08.02.01.01"
TABLE_3 = "OF08.03.01.01"
FIRB_SHEET = "0012"
AIRB_SHEET = "0011"
STANDARD_CCF = 0.40


@dataclass(frozen=True)
class Case:
    """Input facts for one revolving loan facility and its model permission."""

    name: str
    pd: float
    drawn: float = 1_000.0
    limit: float = 2_000.0
    own_lgd: float | None = None
    own_ccf: float | None = None
    own_ead: float | None = None
    drawn_parts: tuple[float, ...] = ()

    @property
    def approach(self) -> str:
        """The chosen permission, not inferred from calculated output."""
        return "advanced_irb" if self.own_lgd is not None else "foundation_irb"

    @property
    def sheet(self) -> str:
        """Annex II §3.3.2 item 3.4: non-SME general corporate sheet."""
        return AIRB_SHEET if self.own_lgd is not None else FIRB_SHEET

    @property
    def headroom(self) -> float:
        """The portion of the advised limit not yet drawn."""
        return self.limit - self.drawn

    @property
    def applied_pd(self) -> float:
        """Art. 160(1): floor the non-defaulted model PD at 0.05%."""
        return max(self.pd, 0.0005)

    @property
    def applied_lgd(self) -> float:
        """Art. 161: 40% supervisory unsecured LGD, or the own estimate here."""
        return 0.40 if self.own_lgd is None else self.own_lgd

    @property
    def undrawn_ead(self) -> float:
        """Art. 166C/166D amount allocated to the off-BS reporting leg."""
        standard_ead = self.headroom * STANDARD_CCF
        if self.own_ead is not None:
            # Article 166D(3), (5)(b) gives the WHOLE facility amount. Annex II
            # r0030 assigns its excess over the on-BS amount to the off-BS leg.
            return max(self.own_ead, self.drawn + standard_ead / 2) - self.drawn
        if self.own_ccf is None:
            return standard_ead
        return self.headroom * max(self.own_ccf, STANDARD_CCF / 2)

    @property
    def total_ead(self) -> float:
        """The credit exposures to this borrower in the absence of other legs."""
        return self.drawn + self.undrawn_ead

    @property
    def rwa(self) -> float:
        """Apply the independent corporate formula to the total EAD."""
        return self.total_ead * _corporate_risk_weight(self.applied_pd, self.applied_lgd)

    @property
    def el(self) -> float:
        """Art. 158(5): performing EL = PD × LGD × exposure value."""
        return self.applied_pd * self.applied_lgd * self.total_ead


FIRB = Case("FIRB", 0.0002)
OWN_CCF_LOW = Case("CCF-LOW", 0.015, own_lgd=0.30, own_ccf=0.05)
OWN_CCF_HIGH = Case("CCF-HIGH", 0.020, own_lgd=0.30, own_ccf=0.65)
UNDRAWN_EAD_LOW = Case("UNDRAWN-LOW", 0.025, drawn=0, own_lgd=0.30, own_ead=150.0)
UNDRAWN_EAD_HIGH = Case("UNDRAWN-HIGH", 0.03, drawn=0, own_lgd=0.30, own_ead=510.0)
PARTIAL_EAD_LOW = Case("PARTIAL-LOW", 0.035, own_lgd=0.30, own_ead=1_050.0)
PARTIAL_EAD_HIGH = Case(
    "PARTIAL-HIGH", 0.04, own_lgd=0.30, own_ead=1_510.0, drawn_parts=(300.0, 700.0)
)
PASSING_CASES = (FIRB, OWN_CCF_LOW, OWN_CCF_HIGH, UNDRAWN_EAD_LOW, UNDRAWN_EAD_HIGH)
PARTIAL_CASES = (PARTIAL_EAD_LOW, PARTIAL_EAD_HIGH)


def _corporate_risk_weight(pd: float, lgd: float) -> float:
    # PS1/26 Art. 153(1)(c), using the standard library normal distribution; no
    # large-FSE correlation uplift or SME sales adjustment. Article 162(2),
    # (2A)(f): stated remaining contractual maturity six years, capped at five.
    maturity = 5.0
    normal = NormalDist()
    weight = (1 - exp(-50 * pd)) / (1 - exp(-50))
    correlation = 0.12 * weight + 0.24 * (1 - weight)
    stressed = normal.cdf(
        (normal.inv_cdf(pd) + sqrt(correlation) * normal.inv_cdf(0.999)) / sqrt(1 - correlation)
    )
    b = (0.11852 - 0.05478 * log(pd)) ** 2
    adjustment = (1 + (maturity - 2.5) * b) / (1 - 1.5 * b)
    return 12.5 * lgd * (stressed - pd) * adjustment


def _run(cases: tuple[Case, ...]) -> tuple[pl.DataFrame, pl.DataFrame]:
    common = {"value_date": START, "maturity_date": MATURITY, "currency": "GBP"}
    counterparties = []
    ratings = []
    facilities = []
    loans = []
    mappings = []
    for case in cases:
        cp = case.name
        counterparties.append(
            {
                "counterparty_reference": cp,
                "entity_type": "corporate",
                "country_code": "GB",
                "annual_revenue": 100_000_000.0,
                "default_status": False,
            }
        )
        ratings.append(
            {
                "rating_reference": f"R-{cp}",
                "counterparty_reference": cp,
                "rating_type": "internal",
                "internal_rating_grade": f"G-{cp}",
                "pd": case.pd,
                "model_id": case.approach,
                "rating_date": DATE,
            }
        )
        facilities.append(
            {
                "facility_reference": f"F-{cp}",
                "counterparty_reference": cp,
                "product_type": "revolving_credit_facility",
                "limit": case.limit,
                "risk_type": "OC",
                "committed": True,
                "is_revolving": True,
                "lgd": case.own_lgd,
                "has_sufficient_collateral_data": case.own_lgd is not None,
                "ccf_modelled": case.own_ccf,
                "ead_modelled": case.own_ead,
                **common,
            }
        )
        parts = case.drawn_parts or ((case.drawn,) if case.drawn else ())
        assert sum(parts) == case.drawn, (
            "Drawn loan inputs must foot to the facility's drawn amount"
        )
        for index, drawn in enumerate(parts):
            loan_ref = f"L-{cp}-{index}"
            loans.append(
                {
                    "loan_reference": loan_ref,
                    "counterparty_reference": cp,
                    "product_type": "revolving_credit_facility",
                    "drawn_amount": drawn,
                    "seniority": "senior",
                    "lgd": case.own_lgd,
                    "has_sufficient_collateral_data": case.own_lgd is not None,
                    **common,
                }
            )
            mappings.append(
                {
                    "parent_facility_reference": f"F-{cp}",
                    "child_reference": loan_ref,
                    "child_type": "loan",
                }
            )
    permissions = pl.LazyFrame(
        [
            {"model_id": approach, "exposure_class": "corporate", "approach": approach}
            for approach in ("foundation_irb", "advanced_irb")
        ]
    )
    raw = make_raw_bundle(
        counterparties=pl.DataFrame(counterparties),
        loans=pl.DataFrame(loans),
        facilities=pl.DataFrame(facilities),
        facility_mappings=pl.DataFrame(mappings),
        ratings=pl.DataFrame(ratings),
        model_permissions=permissions,
    )
    config = CalculationConfig.basel_3_1(reporting_date=DATE, permission_mode=PermissionMode.IRB)
    result = PipelineOrchestrator().run_with_data(raw, config)
    assert not result.errors, result.errors
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    header = ReturnHeader("5493001KJTIIGC8Y1R12", DATE, "PRA001")
    return result.results.collect(), build_canonical_return(corep, header).canonical.facts


def _fact(facts: pl.DataFrame, table: str, sheet: str, row: str, column: str) -> float:
    item = facts.filter(
        (pl.col("table") == table)
        & (pl.col("sheet") == sheet)
        & (pl.col("row") == row)
        & (pl.col("column") == column)
    )
    assert item.height == 1, f"Expected one fact at {table} z{sheet} r{row} c{column}"
    value = item["value"].item()
    assert value is not None, f"Expected numeric value at {table} z{sheet} r{row} c{column}"
    return value


@pytest.fixture(scope="module")
def _portfolio() -> tuple[pl.DataFrame, pl.DataFrame]:
    """Ordinary F-IRB, A-IRB own CCF and fully undrawn direct-EAD books."""
    return _run(PASSING_CASES)


@pytest.mark.parametrize("case", PASSING_CASES, ids=lambda case: case.name)
def test_of08_corporate_grade_matches_article_oracles(
    _portfolio: tuple[pl.DataFrame, pl.DataFrame], case: Case
) -> None:
    """The OF 08.02 ordered grade fact preserves model EAD/PD/EL/RWEA."""
    ledger, facts = _portfolio
    exposures = ledger.filter(pl.col("counterparty_reference") == case.name)
    assert exposures.height == (2 if case.drawn else 1)
    assert set(exposures["reporting_approach"]) == {case.approach}
    assert exposures["ead_final"].sum() == pytest.approx(case.total_ead)
    assert exposures["rwa_pre_floor"].sum() == pytest.approx(case.rwa, abs=1e-6)
    assert exposures["expected_loss"].sum() == pytest.approx(case.el, abs=1e-9)

    # §3.3.4: 1-based numeric row identifier, best first. Each of these model
    # grades is unique on its sheet and their raw PDs are strictly ordered.
    sheet_cases = [member for member in PASSING_CASES if member.sheet == case.sheet]
    grade_row = str(1 + sheet_cases.index(case))
    for column, expected in {
        "0010": case.applied_pd,
        "0020": case.limit,
        "0110": case.total_ead,
        "0251": case.rwa,
        "0260": case.rwa,
        "0280": case.el,
        "0282": case.el,
    }.items():
        assert _fact(facts, TABLE_2, case.sheet, grade_row, column) == pytest.approx(
            expected, abs=1e-6
        ), f"{case.name} OF 08.02 row {grade_row} column {column}"


def test_of08_01_separates_supervisory_and_own_estimates(
    _portfolio: tuple[pl.DataFrame, pl.DataFrame],
) -> None:
    """A 20% floored own CCF remains in the own-estimate bucket, not the 20% SA bucket."""
    _, facts = _portfolio
    assert _fact(facts, TABLE_1, FIRB_SHEET, "0001", "0020") == FIRB.headroom
    assert _fact(facts, TABLE_1, FIRB_SHEET, "0001", "0110") == FIRB.undrawn_ead

    airb = tuple(case for case in PASSING_CASES if case.sheet == AIRB_SHEET)
    assert _fact(facts, TABLE_1, AIRB_SHEET, "0035", "0020") == sum(c.headroom for c in airb)
    assert _fact(facts, TABLE_1, AIRB_SHEET, "0035", "0110") == sum(c.undrawn_ead for c in airb)
    for column, expected in {
        "0110": sum(c.total_ead for c in airb),
        "0260": sum(c.rwa for c in airb),
        "0282": sum(c.el for c in airb),
    }.items():
        assert _fact(facts, TABLE_1, AIRB_SHEET, "0010", column) == pytest.approx(
            expected, abs=1e-6
        ), f"OF 08.01 A-IRB total column {column}"


def test_revolving_commitment_memo_includes_standard_and_modelled_headroom(_portfolio) -> None:
    """Annex II 3.3.3.1 r0017 includes the commitment outstanding on each revolver."""
    _, facts = _portfolio
    for sheet in (FIRB_SHEET, AIRB_SHEET):
        cases = [case for case in PASSING_CASES if case.sheet == sheet]
        assert _fact(facts, TABLE_1, sheet, "0017", "0020") == sum(c.headroom for c in cases)
        assert _fact(facts, TABLE_1, sheet, "0017", "0110") == pytest.approx(
            sum(c.undrawn_ead for c in cases)
        )


@pytest.mark.parametrize("case", PARTIAL_CASES, ids=lambda case: case.name)
def test_166d_partial_revolver_counts_direct_ead_only_once(case: Case) -> None:
    """The linked drawn loan and OBS row are reporting parts of one EAD."""
    ledger, facts = _run((case,))
    assert ledger.height == 1 + (len(case.drawn_parts) or 1)
    assert set(ledger["reporting_approach"]) == {"advanced_irb"}
    assert ledger["ead_final"].sum() == pytest.approx(case.total_ead)
    assert ledger["ead_sa_equivalent"].sum() == pytest.approx(
        case.drawn + STANDARD_CCF * case.headroom
    )
    assert _fact(facts, TABLE_1, AIRB_SHEET, "0010", "0110") == case.total_ead
    assert _fact(facts, TABLE_1, AIRB_SHEET, "0020", "0110") == case.drawn
    assert _fact(facts, TABLE_1, AIRB_SHEET, "0030", "0110") == case.undrawn_ead
    assert _fact(facts, TABLE_1, AIRB_SHEET, "0035", "0110") == case.undrawn_ead
    # 3.5% and 4% raw PDs are in the published 2.5–<5% band, row 0110.
    assert _fact(facts, TABLE_3, AIRB_SHEET, "0110", "0020") == case.headroom
    assert _fact(facts, TABLE_3, AIRB_SHEET, "0110", "0030") == pytest.approx(
        case.undrawn_ead / case.headroom, abs=1e-12
    )
    assert _fact(facts, TABLE_3, AIRB_SHEET, "0110", "0040") == case.total_ead
    assert _fact(facts, TABLE_2, AIRB_SHEET, "1", "0260") == pytest.approx(case.rwa, abs=1e-6)
    assert _fact(facts, TABLE_2, AIRB_SHEET, "1", "0282") == pytest.approx(case.el, abs=1e-9)
