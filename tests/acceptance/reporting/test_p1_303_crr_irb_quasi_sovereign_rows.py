"""
P1.303 — a CRR IRB named MDB / international organisation is a central-government exposure.

Pipeline position:
    reporting_crr_irb_quasi_sovereign_portfolio -> PipelineOrchestrator
        -> COREP + Pillar 3

Key assertion:
    CRR Art. 147(3) (legislation.gov.uk, verbatim): "The following exposures shall
    be assigned to the class laid down in point (a) of paragraph 2: ... (b)
    exposures to multilateral development banks referred to in Article 117(2); (c)
    exposures to International Organisations which attract a risk weight of 0 %
    under Article 118." Point (a) is "exposures to central governments and central
    banks". CRR Art. 160(1): "The PD of an exposure to a corporate or an
    institution shall be at least 0,03 %" — no floor for central governments.

    Before the fix, measured on this portfolio: the named MDB and the international
    organisation, each with an internal PD (the latter with an own LGD) and a
    central-government F-IRB / A-IRB permission, were routed ``standardised`` at 0%
    under the Art. 112 labels ``mdb`` / ``international_organisation``; total CRR
    RWEA 1,525,147.41 (the sovereign alone). After it they route F-IRB / A-IRB in
    the central-government class: total 3,026,992.18 (+1,501,844.77).

    Every assertion is ABSOLUTE — a leg's own PD, a hand-calculated Art. 153(1)
    RWEA, or a template cell against the fixture's own amounts — and each named
    "fails pre-fix" below is red on the unfixed engine. The central government
    beside them is the two-leg control (LESSONS B5): it fills the same sheet and
    rows before and after the fix.

    The Basel 3.1 run of the same bundle is the negative control: PS1/26
    Art. 147(3)(f)-(g) + 147A(1)(a) make every one of these Standardised, so the
    fix moves only the IRB class label there and nothing the output floor reads.

References:
- CRR Art. 147(2)(a), 147(3)(b)-(c); Art. 117(2); Art. 118; Art. 153(1); Art. 160(1)
- COREP Annex II §3.3.2; C 08.01 central-government sheet; C 09.02 row 0010;
  C 02.00 rows 0260 / 0320
- PS1/26 Art. 147(3)(f)-(g), 147A(1)(a)
- tests/fixtures/reporting_crr_irb_quasi_sovereign_portfolio.py
"""

from __future__ import annotations

import math
from datetime import date
from statistics import NormalDist
from typing import TYPE_CHECKING

import polars as pl
import pytest
from tests.fixtures.reporting_crr_irb_quasi_sovereign_portfolio import (
    CRR_CGCB_IRB_LEGS,
    CRR_MOVED_LEGS,
    DRAWN_IO,
    DRAWN_MDB_NAMED,
    DRAWN_MDB_NAMED_SA,
    DRAWN_SOV,
    LGD_IO,
    LN_IO,
    LN_MDB_NAMED,
    LN_MDB_NAMED_SA,
    LN_SOV,
    PD_IO,
    PD_MDB_NAMED,
    PD_SOV,
    build_reporting_crr_irb_quasi_sovereign_bundle,
)

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.pillar3.generator import Pillar3Generator
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import OutputFloorSummary
    from rwa_calc.reporting.corep.generator import COREPTemplateBundle
    from rwa_calc.reporting.pillar3.generator import Pillar3TemplateBundle

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_CGCB = "central_govt_central_bank"
_MDB = "mdb"
_IO = "international_organisation"

#: The central-government book on the origin basis — every IRB leg.
_CGCB_EXPOSURE = DRAWN_SOV + DRAWN_MDB_NAMED + DRAWN_IO

#: The C 08 templates whose CRR sheets are keyed on the Art. 147 class.
_C08_TEMPLATES = ("c08_01", "c08_02", "c08_03", "c08_04", "c08_05")

#: CRR Art. 153(1), typed from the article (an oracle independent of the pack):
#: the corporate / institution / central-government correlation bounds and
#: k-factor, the maturity-adjustment constants, and the 1.06 scaling factor.
_R_LOW, _R_HIGH, _K = 0.12, 0.24, 50.0
_B_A, _B_B = 0.11852, 0.05478
_SCALING = 1.06
#: CRR Art. 161(1)(a): F-IRB senior unsecured LGD.
_FIRB_SENIOR_LGD = 0.45

_RTOL = 1e-9


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


class _Run:
    """One pipeline run of the portfolio, with its sealed results and templates."""

    def __init__(self, config: CalculationConfig, framework: str) -> None:
        result = PipelineOrchestrator().run_with_data(
            build_reporting_crr_irb_quasi_sovereign_bundle(), config
        )
        self.results: pl.DataFrame = result.results.collect()
        self.floor: OutputFloorSummary | None = result.output_floor_summary
        self.corep: COREPTemplateBundle = COREPGenerator().generate_from_lazyframe(
            result.results,
            framework=framework,
            output_floor_summary=result.output_floor_summary,
        )
        self.pillar3: Pillar3TemplateBundle = Pillar3Generator().generate_from_lazyframe(
            result.results, framework=framework
        )

    def leg(self, reference: str) -> dict[str, object]:
        """The sealed row of one exposure leg."""
        rows = self.results.filter(pl.col("exposure_reference") == reference).to_dicts()
        assert len(rows) == 1, f"{reference}: expected one sealed leg, found {len(rows)}"
        return rows[0]


@pytest.fixture(scope="module")
def crr_config() -> CalculationConfig:
    """The registered CRR config: IRB permission, the gate's reporting date."""
    return CalculationConfig.crr(
        reporting_date=date(2025, 12, 31), permission_mode=PermissionMode.IRB
    )


@pytest.fixture(scope="module")
def crr_run(crr_config: CalculationConfig) -> _Run:
    """The registered CRR run."""
    return _Run(crr_config, "CRR")


@pytest.fixture(scope="module")
def b31_run() -> _Run:
    """The same bundle under Basel 3.1 — the negative control."""
    return _Run(
        CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 1),
            permission_mode=PermissionMode.IRB,
            enforce_retail_granularity=False,
        ),
        "BASEL_3_1",
    )


# ---------------------------------------------------------------------------
# Fixture adequacy (LESSONS C11) — passes on either engine
# ---------------------------------------------------------------------------


def test_fixture_reaches_the_population(crr_run: _Run, crr_config: CalculationConfig) -> None:
    """The book holds what the assertions below need, or they prove nothing: a live
    central-government F-IRB control, a named MDB whose PD is PAST the CRR
    corporate floor (so the floor arm it takes is visible), a five-year effective
    maturity the hand calculation can use, and an SA named-MDB control."""
    # Arrange
    floors = RulepackV0.from_config(crr_config).pack.formula("pd_floors").params
    sovereign = crr_run.leg(LN_SOV)

    # Assert
    assert (sovereign["approach_applied"], sovereign["exposure_class_applied"]) == (
        "foundation_irb",
        _CGCB,
    )
    assert float(sovereign["irb_maturity_m"]) == 5.0, (
        "the hand calculation assumes the Art. 162(2) five-year cap binds"
    )
    assert float(floors["corporate"]) > PD_MDB_NAMED > float(floors["sovereign"]), (
        "the named MDB's PD no longer separates the corporate and sovereign floor "
        "arms - the PD-floor assertion would prove nothing"
    )
    assert crr_run.leg(LN_MDB_NAMED_SA)["approach_applied"] == "standardised"


# ---------------------------------------------------------------------------
# Routing, class and capital
# ---------------------------------------------------------------------------


def test_crr_quasi_sovereigns_route_to_irb_in_the_central_government_class(
    crr_run: _Run,
) -> None:
    """Fails pre-fix (both legs ``standardised`` on their Art. 112 label): every IRB
    leg is in the Art. 147(2)(a) class on the routing carrier, the applied class and
    both reporting twins."""
    # Arrange / Act
    observed = {
        ref: (
            crr_run.leg(ref)["approach_applied"],
            crr_run.leg(ref)["exposure_class_irb"],
            crr_run.leg(ref)["exposure_class_applied"],
            crr_run.leg(ref)["reporting_class_origin"],
            crr_run.leg(ref)["reporting_class"],
        )
        for ref in CRR_CGCB_IRB_LEGS
    }

    # Assert
    assert observed == {
        ref: (approach, _CGCB, _CGCB, _CGCB, _CGCB) for ref, approach in CRR_CGCB_IRB_LEGS.items()
    }


def test_crr_named_mdb_takes_the_central_government_pd_floor(crr_run: _Run) -> None:
    """Fails pre-fix (no IRB PD at all). CRR Art. 160(1) floors corporates and
    institutions at 0.03% and central governments not at all, so the aligned named
    MDB keeps its own 0.02% PD. Left on the ``mdb`` label it would take the
    corporate arm and be floored to 0.03%."""
    # Arrange / Act
    floored = crr_run.leg(LN_MDB_NAMED)["pd_floored"]

    # Assert
    assert floored == pytest.approx(PD_MDB_NAMED, rel=_RTOL)


@pytest.mark.parametrize(
    ("reference", "pd", "lgd", "ead"),
    [
        (LN_MDB_NAMED, PD_MDB_NAMED, _FIRB_SENIOR_LGD, DRAWN_MDB_NAMED),
        (LN_IO, PD_IO, LGD_IO, DRAWN_IO),
    ],
    ids=["named_mdb_firb", "international_org_airb"],
)
def test_crr_quasi_sovereign_rwea_is_the_art_153_central_government_value(
    crr_run: _Run, reference: str, pd: float, lgd: float, ead: float
) -> None:
    """Fails pre-fix (RWEA 0.00 on SA). The RWEA is the CRR Art. 153(1) formula at
    the leg's own PD (no floor applies to a central government), its LGD (Art.
    161(1)(a) senior unsecured for F-IRB; the own estimate for A-IRB) and M = 5."""
    # Arrange
    expected = _art_153_rwea(pd=pd, lgd=lgd, maturity=5.0, ead=ead)

    # Act
    rwea = float(crr_run.leg(reference)["rwa_final"])

    # Assert
    assert rwea == pytest.approx(expected, rel=1e-9)
    assert rwea > 0.0


# ---------------------------------------------------------------------------
# COREP
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("template", _C08_TEMPLATES)
def test_c08_emits_no_mdb_or_international_organisation_sheet(crr_run: _Run, template: str) -> None:
    """Neither label is on the C 08 sheet axis; the legs belong on the Art. 147(2)(a)
    central-government sheet."""
    # Arrange / Act
    sheets = getattr(crr_run.corep, template)

    # Assert
    assert _CGCB in sheets, f"{template}: central-government sheet not emitted"
    assert not ({_MDB, _IO} & set(sheets)), f"{template}: stray sheet in {sorted(sheets)}"


def test_c08_01_central_government_sheet_holds_every_cgcb_leg(crr_run: _Run) -> None:
    """Fails pre-fix (3,000,000 — the sovereign alone). C 08.01 r0010 col 0020
    (original exposure) on the central-government sheet is the whole IRB book."""
    # Arrange
    sheet = crr_run.corep.c08_01[_CGCB]

    # Act
    original_exposure = _cell(sheet, "0010", "0020")

    # Assert
    assert original_exposure == pytest.approx(_CGCB_EXPOSURE, rel=_RTOL)


def test_c09_02_row_0010_holds_the_quasi_sovereigns_and_row_0150_foots(crr_run: _Run) -> None:
    """Fails pre-fix (row 0010 = 3,000,000). C 09.02 row 0010 ("Central banks and
    central governments") carries every IRB leg, and row 0150 = rows 0010 + 0020 +
    0030 + 0060 + 0140 (``v6052_m``) holds on the origin exposure column."""
    # Arrange
    sheet = crr_run.corep.c09_02["TOTAL"]

    # Act
    row_0010 = _cell(sheet, "0010", "0010")
    parts = sum(_cell(sheet, row, "0010") for row in ("0010", "0020", "0030", "0060", "0140"))

    # Assert
    assert row_0010 == pytest.approx(_CGCB_EXPOSURE, rel=_RTOL)
    assert _cell(sheet, "0150", "0010") == pytest.approx(parts, rel=_RTOL)


def test_c02_00_central_government_rows_hold_the_quasi_sovereign_rwea(crr_run: _Run) -> None:
    """Fails pre-fix (row 0260 = the sovereign alone, row 0320 = 0.00). C 02.00 row
    0260 (F-IRB central governments) is the Art. 153(1) RWEA of the sovereign and
    the named MDB, row 0320 (A-IRB central governments) that of the international
    organisation, and with no other IRB class in the book they equal the F-IRB
    (0250) and A-IRB (0310) totals."""
    # Arrange
    c02 = crr_run.corep.c_02_00
    assert c02 is not None
    firb = _art_153_rwea(
        pd=PD_SOV, lgd=_FIRB_SENIOR_LGD, maturity=5.0, ead=DRAWN_SOV
    ) + _art_153_rwea(pd=PD_MDB_NAMED, lgd=_FIRB_SENIOR_LGD, maturity=5.0, ead=DRAWN_MDB_NAMED)
    airb = _art_153_rwea(pd=PD_IO, lgd=LGD_IO, maturity=5.0, ead=DRAWN_IO)

    # Act
    row_0260 = _cell(c02, "0260", "0010")
    row_0320 = _cell(c02, "0320", "0010")

    # Assert
    assert row_0260 == pytest.approx(firb, rel=1e-9)
    assert row_0320 == pytest.approx(airb, rel=1e-9)
    assert _cell(c02, "0250", "0010") == pytest.approx(row_0260, rel=_RTOL)
    assert _cell(c02, "0310", "0010") == pytest.approx(row_0320, rel=_RTOL)


def test_sa_named_mdb_stays_on_the_c07_mdb_sheet(crr_run: _Run) -> None:
    """On SA ``mdb`` is the correct Art. 112(1)(d) class: the C 07.00 ``mdb`` sheet
    carries the SA named MDB's original exposure (col 0010) and its 0% weight — and
    only it. Fails pre-fix (1,700,000): the internally rated named MDB was SA too."""
    # Arrange / Act
    sheets = crr_run.corep.c07_00
    leg = crr_run.leg(LN_MDB_NAMED_SA)

    # Assert
    assert _MDB in sheets, f"C 07.00 'mdb' sheet not emitted: {sorted(sheets)}"
    assert _cell(sheets[_MDB], "0010", "0010") == pytest.approx(DRAWN_MDB_NAMED_SA, rel=_RTOL)
    assert (leg["exposure_class_applied"], float(leg["rwa_final"])) == (_MDB, 0.0)


# ---------------------------------------------------------------------------
# Pillar 3
# ---------------------------------------------------------------------------


def test_cr6_central_government_sheet_holds_the_quasi_sovereigns(crr_run: _Run) -> None:
    """Fails pre-fix (3,000,000). CR6 col b (original on-balance-sheet gross
    exposure) on the central-government sheet's Total row is the whole IRB book;
    no ``mdb`` / ``international_organisation`` sheet."""
    # Arrange
    sheets = crr_run.pillar3.cr6

    # Act
    total_row = sheets[_CGCB].filter(pl.col("row_ref") == "18")

    # Assert
    assert not ({_MDB, _IO} & set(sheets))
    assert total_row["row_name"].item() == "Total"
    assert total_row["b"].item() == pytest.approx(_CGCB_EXPOSURE, rel=_RTOL)


# ---------------------------------------------------------------------------
# Basel 3.1 negative control
# ---------------------------------------------------------------------------


def test_basel_3_1_keeps_every_quasi_sovereign_standardised(b31_run: _Run) -> None:
    """PS1/26 Art. 147(3)(f)-(g) + 147A(1)(a): every leg is Standardised on its
    Art. 112 class, its IRB class is the Art. 147(2)(a) one, nothing reaches
    C 08.01, and the output floor's U-TREA and S-TREA are both 0.00 — the fix
    moves no Basel 3.1 capital. Fails pre-fix on the IRB class only (``mdb`` /
    ``international_organisation``)."""
    # Arrange / Act
    approaches = set(b31_run.results["approach_applied"].to_list())
    moved = {
        ref: (b31_run.leg(ref)["exposure_class_applied"], b31_run.leg(ref)["exposure_class_irb"])
        for ref in CRR_MOVED_LEGS
    }

    # Assert
    assert approaches == {"standardised"}
    assert moved == {LN_MDB_NAMED: (_MDB, _CGCB), LN_IO: (_IO, _CGCB)}
    assert _CGCB not in b31_run.corep.c08_01
    assert b31_run.floor is not None
    assert (b31_run.floor.u_trea, b31_run.floor.s_trea) == (0.0, 0.0)


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _art_153_rwea(*, pd: float, lgd: float, maturity: float, ead: float) -> float:
    """CRR Art. 153(1) RWEA for a non-defaulted corporate / institution / central
    government exposure, from the article's own formula."""
    normal = NormalDist()
    weight = (1.0 - math.exp(-_K * pd)) / (1.0 - math.exp(-_K))
    correlation = _R_LOW * weight + _R_HIGH * (1.0 - weight)
    b = (_B_A - _B_B * math.log(pd)) ** 2
    conditional = normal.cdf(
        (normal.inv_cdf(pd) + math.sqrt(correlation) * normal.inv_cdf(0.999))
        / math.sqrt(1.0 - correlation)
    )
    capital = (lgd * conditional - pd * lgd) * (1.0 + (maturity - 2.5) * b) / (1.0 - 1.5 * b)
    return capital * 12.5 * _SCALING * ead


def _cell(frame: pl.DataFrame, row: str, column: str) -> float:
    """One cell as a float; a null (an unreported cell) reads as 0.0 for sums."""
    value = frame.filter(pl.col("row_ref") == row)[column].item()
    return 0.0 if value is None else float(value)
