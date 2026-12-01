"""
SA real-estate legs on the scope-of-use templates, end to end — OF 08.07 /
C 08.07, Pillar 3 CR6-A and CMS2 on the registered ``row-scope`` and
``re-split`` books, in both regimes (P1.532).

Pipeline position:
    build_reporting_{row_scope,re_split}_bundle() -> PipelineOrchestrator
        -> AggregatedResultBundle -> COREPGenerator / Pillar3Generator

Why this exists. The three templates row their figures by Art. 147(2) class
(OF 08.07 / UKB CR6-A by the Art. 147B(1) roll-out class built on it) and used
to key the raw ``exposure_class``. A property-secured SA leg carries
``residential_mortgage`` / ``commercial_mortgage`` there — classes no row claims
— so it left every class row and the OF 08.07 Total while staying in the book.
After P1.262 reclassified the row-scope book's IPRE loan, the registered
``b31/row-scope`` goldens moved OF 08.07 r0260 c0020 from 3,400,000 to
1,400,000 and CR6-A row 3 from 3,000,000 to 1,000,000; the base ``re-split``
goldens had carried the same gap all along (OF 08.07 r0260 c0020 4,625,000 and
CMS2 r0040 4,598,750 against a 9,500,000 / 7,143,750 book).

The adjudicated figures (golden adjudication of ``b31/row-scope``, with its
independent verification): RSC-CP-CORP is a corporate with revenue 250m that is
not an SPV, so PS1/26 Art. 147(4B) does not hold and Art. 147(4D) makes the IPRE
loan an "other general corporate" exposure — roll-out class 147B(1)(d), row
0210. Hence:

- OF 08.07 r0210: c0020 3,000,000; c0060 = c0140 = 750,000 + 600,000 = 1,350,000
- OF 08.07 r0260: c0020 3,400,000; c0060 = c0140 = 1,430,000 (the whole SA book)
- CR6-A row 3 column b 3,000,000
- CMS2 row 0040 columns c / d 1,350,000; row 0041 column d 1,350,000

References:
- PS1/26 Art. 147(4A)-(4D), 147(5B), 147B(1); CRR Art. 147(2), 147(7)
- PS1/26 Annex II §3.3.10 ¶83-84, column 0020, rows 0180-0260 (OF 08.07)
- COREP Annex II §3.3.6 (C 08.07: "by exposure classes ... in the rows")
- PS1/26 Annex XXII UKB CR6-A ¶4, column b; PS1/26 Art. 456(1)(b) (CMS2)
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache

import polars as pl
import pytest
from tests.fixtures.reporting_perimeter import quarterly_perimeter
from tests.fixtures.reporting_re_split_portfolio import (
    DRAWN_CRE_SME,
    TOTAL_DRAWN,
    build_reporting_re_split_bundle,
)
from tests.fixtures.reporting_row_scope_portfolio import (
    DRAWN_ANCHOR,
    DRAWN_CORP_IPRE,
    DRAWN_RRE,
    LN_CORP_IPRE,
    build_reporting_row_scope_bundle,
)

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator, COREPTemplateBundle
from rwa_calc.reporting.pillar3.generator import Pillar3Generator, Pillar3TemplateBundle

_REGIMES: dict[str, str] = {"crr": "CRR", "b31": "BASEL_3_1"}

#: The registered runs' reporting dates (``_sa_config`` in
#: ``test_supervisory_validations.py``), so these cells are the golden cells.
_REPORTING_DATE: dict[str, date] = {"crr": date(2025, 12, 31), "b31": date(2027, 6, 1)}

#: The adjudicated row-scope RWEA (module docstring): 75% anchor, Table 6B 30% on
#: the IPRE loan, Art. 124F 20% on the natural person's mortgage.
_ROW_SCOPE_CORPORATE_RWEA: float = 1_350_000.0
_ROW_SCOPE_RETAIL_RRE_RWEA: float = 80_000.0
_ROW_SCOPE_BOOK_RWEA: float = 1_430_000.0

#: OF 08.07 roll-out class rows; r0260 is their sum (Annex II, boe_b0779).
_B31_ROLLOUT_ROWS: tuple[str, ...] = (
    "0180",
    "0190",
    "0200",
    "0210",
    "0220",
    "0230",
    "0240",
    "0250",
)
#: The CMS2 asset-class rows the Total (0070) decomposes.
_CMS2_CLASS_ROWS: tuple[str, ...] = ("0010", "0020", "0030", "0040", "0050", "0060")


@lru_cache(maxsize=4)
def _run(
    book: str, regime_key: str
) -> tuple[pl.DataFrame, COREPTemplateBundle, Pillar3TemplateBundle]:
    """One registered book through one regime (Standardised, as registered)."""
    builder = {
        "row-scope": build_reporting_row_scope_bundle,
        "re-split": build_reporting_re_split_bundle,
    }[book]
    config = (
        CalculationConfig.crr(
            reporting_date=_REPORTING_DATE[regime_key],
            permission_mode=PermissionMode.STANDARDISED,
        )
        if regime_key == "crr"
        else CalculationConfig.basel_3_1(
            reporting_date=_REPORTING_DATE[regime_key],
            permission_mode=PermissionMode.STANDARDISED,
        )
    )
    result = PipelineOrchestrator().run_with_data(builder(), config)
    framework = _REGIMES[regime_key]
    # These books are all-SA. OF 08.07 and CMS2 are reported only by a firm with
    # model permission (OF 08.07 under Basel 3.1: an IRB permission; CMS2: a credit
    # model), and that is the firm this fix is for: one whose real-estate book is on
    # SA beside its modelled exposures (permanent partial use). So the run reports as
    # such a firm; the figures are the all-SA book's own.
    results = result.results.with_columns(
        pl.lit(value=True).alias("reporting_credit_model_permission")
    )
    corep = COREPGenerator().generate_from_lazyframe(
        results,
        framework=framework,
        reporting_evidence=quarterly_perimeter("Scope-of-use test bank", irb_permission=True),
    )
    pillar3 = Pillar3Generator().generate_from_lazyframe(results, framework=framework)
    return result.results.collect(), corep, pillar3


def _row(frame: pl.DataFrame | None, row_ref: str) -> dict[str, object]:
    """One template row, with the template's and the row's presence asserted (B4)."""
    assert frame is not None, "template not emitted"
    matched = frame.filter(pl.col("row_ref") == row_ref)
    assert matched.height == 1, f"expected exactly one row {row_ref}, got {matched.height}"
    return matched.row(0, named=True)


def _sum_rows(frame: pl.DataFrame | None, refs: tuple[str, ...], column: str) -> float:
    return sum(float(_row(frame, ref)[column] or 0.0) for ref in refs)


class TestTheBooksCarryTheShapeUnderTest:
    """LESSONS C11: the fixture's adequacy, asserted before any outcome."""

    def test_row_scope_ipre_loan_is_a_real_estate_leg_of_a_corporate_obligor(self) -> None:
        # Arrange
        results, _corep, _p3 = _run("row-scope", "b31")
        # Act
        leg = results.filter(pl.col("exposure_reference") == LN_CORP_IPRE).row(0, named=True)
        # Assert
        assert leg["exposure_class"] == "residential_mortgage"
        assert leg["exposure_class_irb"] == "corporate"
        assert leg["ead_final"] == pytest.approx(DRAWN_CORP_IPRE)

    @pytest.mark.parametrize("regime_key", list(_REGIMES))
    def test_re_split_book_carries_real_estate_legs(self, regime_key: str) -> None:
        # Arrange
        results, _corep, _p3 = _run("re-split", regime_key)
        # Act
        legs = results.filter(
            pl.col("exposure_class").is_in(["residential_mortgage", "commercial_mortgage"])
        )
        # Assert: a non-zero amount crosses (C2), every leg's obligor is known
        assert float(legs["ead_final"].sum()) > 0.0
        assert legs["exposure_class_irb"].null_count() == 0


class TestRowScopeOf0807:
    """The ten adjudicated cells of the registered ``b31/row-scope`` run."""

    def test_row_0210_carries_the_corporates_real_estate_leg(self) -> None:
        # Arrange
        _results, corep, _p3 = _run("row-scope", "b31")
        # Act
        row = _row(corep.c08_07, "0210")
        # Assert
        assert row["0020"] == pytest.approx(DRAWN_ANCHOR + DRAWN_CORP_IPRE)
        assert row["0060"] == pytest.approx(_ROW_SCOPE_CORPORATE_RWEA)
        assert row["0140"] == pytest.approx(_ROW_SCOPE_CORPORATE_RWEA)

    def test_row_0230_carries_the_natural_persons_mortgage(self) -> None:
        # Arrange
        _results, corep, _p3 = _run("row-scope", "b31")
        # Act
        row = _row(corep.c08_07, "0230")
        # Assert
        assert row["0020"] == pytest.approx(DRAWN_RRE)
        assert row["0060"] == pytest.approx(_ROW_SCOPE_RETAIL_RRE_RWEA)

    def test_total_row_is_the_whole_book(self) -> None:
        # Arrange
        _results, corep, _p3 = _run("row-scope", "b31")
        # Act
        total = _row(corep.c08_07, "0260")
        # Assert
        assert total["0020"] == pytest.approx(DRAWN_ANCHOR + DRAWN_CORP_IPRE + DRAWN_RRE)
        assert total["0060"] == pytest.approx(_ROW_SCOPE_BOOK_RWEA)
        assert total["0140"] == pytest.approx(_ROW_SCOPE_BOOK_RWEA)


class TestRowScopePillar3:
    def test_cr6a_corporates_row_carries_the_real_estate_leg(self) -> None:
        # Arrange
        _results, _corep, pillar3 = _run("row-scope", "b31")
        # Act / Assert
        assert _row(pillar3.cr6a, "3")["b"] == pytest.approx(DRAWN_ANCHOR + DRAWN_CORP_IPRE)
        assert _row(pillar3.cr6a, "4")["b"] == pytest.approx(DRAWN_RRE)
        assert _row(pillar3.cr6a, "7")["b"] == pytest.approx(
            DRAWN_ANCHOR + DRAWN_CORP_IPRE + DRAWN_RRE
        )

    def test_cms2_corporates_rows_carry_the_real_estate_leg(self) -> None:
        # Arrange
        _results, _corep, pillar3 = _run("row-scope", "b31")
        # Act
        corporates = _row(pillar3.cms2, "0040")
        # Assert
        assert corporates["c"] == pytest.approx(_ROW_SCOPE_CORPORATE_RWEA)
        assert corporates["d"] == pytest.approx(_ROW_SCOPE_CORPORATE_RWEA)
        assert _row(pillar3.cms2, "0041")["d"] == pytest.approx(_ROW_SCOPE_CORPORATE_RWEA)
        assert _row(pillar3.cms2, "0070")["c"] == pytest.approx(_ROW_SCOPE_BOOK_RWEA)


class TestReSplitScopeOfUse:
    """Every obligor of the re-split book is a corporate (``corporate`` or
    ``corporate_sme``), so every leg — residual, secured or whole — belongs to
    the corporates class, whatever its SA class."""

    def test_b31_of0807_corporates_roll_out_class_is_the_whole_book(self) -> None:
        # Arrange
        results, corep, _p3 = _run("re-split", "b31")
        # Act
        corporates = _row(corep.c08_07, "0210")
        total = _row(corep.c08_07, "0260")
        # Assert: c0020 by the fixture; c0060 is 100% of the book's own-approach
        # RWEA (¶84) — ``rwa_pre_floor`` where the floor ran, as OF 08.07 reads it.
        rwea_col = "rwa_pre_floor" if "rwa_pre_floor" in results.columns else "rwa_final"
        book_rwea = float(results[rwea_col].sum())
        assert book_rwea > 0.0
        assert corporates["0020"] == pytest.approx(TOTAL_DRAWN)
        assert total["0020"] == pytest.approx(TOTAL_DRAWN)
        assert corporates["0060"] == pytest.approx(book_rwea)
        assert total["0060"] == pytest.approx(book_rwea)

    @pytest.mark.parametrize("column", ["0020", "0060", "0140"])
    def test_b31_of0807_total_foots_to_the_roll_out_class_rows(self, column: str) -> None:
        # Arrange
        _results, corep, _p3 = _run("re-split", "b31")
        # Act / Assert
        assert float(_row(corep.c08_07, "0260")[column]) == pytest.approx(
            _sum_rows(corep.c08_07, _B31_ROLLOUT_ROWS, column)
        )

    def test_crr_c0807_corporates_row_carries_the_secured_legs(self) -> None:
        """CRR row 0050 keys ``corporate`` and row 0080 ``corporate_sme`` (the
        CRR SME loan is not split), so 0050 is the book less the SME loan."""
        # Arrange
        _results, corep, _p3 = _run("re-split", "crr")
        # Act / Assert
        assert _row(corep.c08_07, "0050")["0020"] == pytest.approx(TOTAL_DRAWN - DRAWN_CRE_SME)
        assert _row(corep.c08_07, "0080")["0020"] == pytest.approx(DRAWN_CRE_SME)
        assert _row(corep.c08_07, "0170")["0020"] == pytest.approx(TOTAL_DRAWN)

    @pytest.mark.parametrize(("regime_key", "total_row"), [("crr", "8"), ("b31", "7")])
    def test_cr6a_corporates_row_is_the_whole_book(self, regime_key: str, total_row: str) -> None:
        # Arrange
        _results, _corep, pillar3 = _run("re-split", regime_key)
        # Act / Assert
        assert _row(pillar3.cr6a, "3")["b"] == pytest.approx(TOTAL_DRAWN)
        assert _row(pillar3.cr6a, total_row)["b"] == pytest.approx(TOTAL_DRAWN)

    @pytest.mark.parametrize("column", ["c", "d"])
    def test_b31_cms2_class_rows_foot_to_the_total(self, column: str) -> None:
        # Arrange
        _results, _corep, pillar3 = _run("re-split", "b31")
        # Act
        total = float(_row(pillar3.cms2, "0070")[column])
        # Assert
        assert total > 0.0
        assert _sum_rows(pillar3.cms2, _CMS2_CLASS_ROWS, column) == pytest.approx(total)
        assert float(_row(pillar3.cms2, "0040")[column]) == pytest.approx(total)
