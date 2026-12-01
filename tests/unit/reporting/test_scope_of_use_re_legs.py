"""
SA real-estate legs on the scope-of-use templates — C 08.07 / OF 08.07, Pillar 3
CR6-A and CMS2 — row by their obligor's Art. 147 class (P1.532).

Why this exists. The three templates row their figures by the Art. 147(2) class
(OF 08.07 and UKB CR6-A by the Art. 147B(1) roll-out class built on it), and
used to key the raw ``exposure_class``. The SA loan-splitter labels a
property-secured leg ``residential_mortgage`` / ``commercial_mortgage`` — classes
no row claims — so the leg fell out of every class row (and out of the OF 08.07
Total, the sum of rows 0180-0250) while staying in the book. Measured on the
registered ``b31/row-scope`` run after P1.262: OF 08.07 r0260 c0020 read
1,400,000 against a 3,400,000 book.

The synthetic ledger is the row-scope book in miniature, with the absolute
oracle figures the golden adjudication derived for it:

- anchor corporate loan 1,000,000, RWEA 750,000 (Art. 122 CQS 3, 75%);
- the IPRE loan to the SAME corporate (not an SPV, revenue 250m -> PS1/26
  Art. 147(4D) other general corporate), 2,000,000 whole-loan
  ``residential_mortgage`` at Art. 124G Table 6B 30% -> RWEA 600,000;
- a natural person's residential mortgage 400,000 at 20% -> RWEA 80,000.

So the corporate roll-out class (r0210 / CR6-A row 3 / CMS2 row 0040) carries
3,000,000 and 1,350,000, retail-secured-by-residential carries 400,000 and
80,000, and the book is 3,400,000 / 1,430,000.

References:
- PS1/26 Art. 147(4A)-(4D), 147(5B), 147B(1); CRR Art. 147(2), 147(7)
- PS1/26 Annex II §3.3.10 ¶83-84, rows 0180-0260 (OF 08.07);
  COREP Annex II §3.3.6 (C 08.07)
- PS1/26 Annex XXII UKB CR6-A ¶4, column b; PS1/26 Art. 456(1)(b) (CMS2)
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.domain.enums import ExposureClass
from rwa_calc.reporting.corep.c08_07 import generate_c08_07
from rwa_calc.reporting.pillar3.cms2 import generate_cms2
from rwa_calc.reporting.pillar3.cr6a import generate_cr6a

_FRAMEWORKS: tuple[str, ...] = ("CRR", "BASEL_3_1")

#: Oracle figures (see module docstring for the hand derivation).
_CORPORATE_EAD: float = 3_000_000.0
_CORPORATE_RWEA: float = 1_350_000.0
_RETAIL_RRE_EAD: float = 400_000.0
_RETAIL_RRE_RWEA: float = 80_000.0
_BOOK_EAD: float = 3_400_000.0
_BOOK_RWEA: float = 1_430_000.0

#: The OF 08.07 roll-out class rows the Total (0260) is the sum of.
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


def _ledger(*, commercial_retail_leg: bool = False) -> pl.LazyFrame:
    """The row-scope book as a sealed-ledger slice (all Standardised).

    ``commercial_retail_leg`` adds a natural person's commercial_mortgage leg
    (100,000, RWEA 60,000) — the one shape whose roll-out class differs by
    regime.
    """
    rows = [
        # (ref, exposure_class, exposure_class_irb, ead, rwea)
        ("ANCHOR", "corporate", "corporate", 1_000_000.0, 750_000.0),
        ("CORP-IPRE", "residential_mortgage", "corporate", 2_000_000.0, 600_000.0),
        ("RRE", "retail_mortgage", "retail_mortgage", 400_000.0, 80_000.0),
    ]
    if commercial_retail_leg:
        rows.append(("NP-CRE", "commercial_mortgage", "retail_other", 100_000.0, 60_000.0))
    refs, classes, irb_classes, ead, rwea = (list(column) for column in zip(*rows, strict=True))
    return pl.LazyFrame(
        {
            "exposure_reference": refs,
            "exposure_class": classes,
            "exposure_class_irb": irb_classes,
            "approach_applied": ["standardised"] * len(refs),
            "reporting_approach_origin": ["standardised"] * len(refs),
            "ead_final": ead,
            "reporting_ead": ead,
            "rwa_final": rwea,
            "sa_rwa": rwea,
        }
    )


def _row(frame: pl.DataFrame, row_ref: str) -> dict[str, object]:
    matched = frame.filter(pl.col("row_ref") == row_ref)
    assert matched.height == 1, f"expected exactly one row {row_ref}, got {matched.height}"
    return matched.row(0, named=True)


def _c08_07(framework: str, ledger: pl.LazyFrame) -> pl.DataFrame:
    errors: list[str] = []
    frame = generate_c08_07(ledger, set(ledger.collect_schema().names()), framework, errors)
    assert frame is not None, f"C 08.07 not emitted: {errors}"
    return frame


def _cr6a(framework: str, ledger: pl.LazyFrame) -> pl.DataFrame:
    errors: list[str] = []
    frames = generate_cr6a(ledger, set(ledger.collect_schema().names()), framework, errors)
    assert "cr6a" in frames, f"CR6-A not emitted: {errors}"
    return frames["cr6a"]


def _cms2(ledger: pl.LazyFrame) -> pl.DataFrame:
    """CMS2 for a firm with a credit model: the template is reported only then."""
    errors: list[str] = []
    ledger = ledger.with_columns(pl.lit(value=True).alias("reporting_credit_model_permission"))
    frames = generate_cms2(ledger, set(ledger.collect_schema().names()), "BASEL_3_1", errors)
    assert "cms2" in frames, f"CMS2 not emitted: {errors}"
    return frames["cms2"]


class TestOf0807RealEstateLegsOnTheirRolloutClass:
    """PS1/26 Annex II ¶83: rows are Art. 147B(1) roll-out classes; column 0020
    includes the SA exposures; r0260 is the sum of rows 0180-0250."""

    def test_corporate_obligors_real_estate_leg_is_on_row_0210(self) -> None:
        # Arrange
        frame = _c08_07("BASEL_3_1", _ledger())
        # Act
        row = _row(frame, "0210")
        # Assert
        assert row["0020"] == pytest.approx(_CORPORATE_EAD)
        assert row["0060"] == pytest.approx(_CORPORATE_RWEA)
        assert row["0140"] == pytest.approx(_CORPORATE_RWEA)

    def test_total_row_carries_every_roll_out_class_leg(self) -> None:
        # Arrange
        frame = _c08_07("BASEL_3_1", _ledger())
        # Act
        total = _row(frame, "0260")
        # Assert
        assert total["0020"] == pytest.approx(_BOOK_EAD)
        assert total["0060"] == pytest.approx(_BOOK_RWEA)
        assert total["0140"] == pytest.approx(_BOOK_RWEA)

    @pytest.mark.parametrize("column", ["0020", "0060", "0140"])
    def test_total_row_foots_to_the_roll_out_class_rows(self, column: str) -> None:
        """boe_b0779: r0260 = sum(r0180..r0250)."""
        # Arrange
        frame = _c08_07("BASEL_3_1", _ledger())
        # Act
        rows_sum = sum(float(_row(frame, ref)[column] or 0.0) for ref in _B31_ROLLOUT_ROWS)
        # Assert
        assert float(_row(frame, "0260")[column]) == pytest.approx(rows_sum)

    def test_retail_obligors_commercial_leg_is_other_retail(self) -> None:
        """PS1/26 Art. 147(5B) names residential property only -> 147B(1)(h)."""
        # Arrange
        frame = _c08_07("BASEL_3_1", _ledger(commercial_retail_leg=True))
        # Act / Assert
        assert _row(frame, "0250")["0020"] == pytest.approx(100_000.0)
        assert _row(frame, "0230")["0020"] == pytest.approx(_RETAIL_RRE_EAD)


class TestCrrC0807RealEstateLegsOnTheirExposureClass:
    """COREP Annex II §3.3.6: "by exposure classes, in accordance with the
    breakdown of exposure classes included in the rows" — the Art. 147(2)
    classes, where CRR Art. 147(7) sends a corporate's secured loan to
    corporates."""

    def test_corporate_obligors_real_estate_leg_is_on_row_0050(self) -> None:
        # Arrange
        frame = _c08_07("CRR", _ledger())
        # Act / Assert
        assert _row(frame, "0050")["0020"] == pytest.approx(_CORPORATE_EAD)

    def test_retail_obligors_commercial_leg_is_retail_secured_by_real_estate(self) -> None:
        """CRR's retail rows 0100/0110 are "secured by real estate property" —
        commercial property included."""
        # Arrange
        frame = _c08_07("CRR", _ledger(commercial_retail_leg=True))
        # Act / Assert
        assert _row(frame, "0110")["0020"] == pytest.approx(_RETAIL_RRE_EAD + 100_000.0)
        assert _row(frame, "0090")["0020"] == pytest.approx(_RETAIL_RRE_EAD + 100_000.0)


class TestCr6aRealEstateLegsOnTheirClassRow:
    """UKB CR6-A ¶4 assigns exposures to roll-out classes (Art. 147B); column b
    is SA plus IRB exposure value per class."""

    @pytest.mark.parametrize("framework", _FRAMEWORKS)
    def test_corporate_obligors_real_estate_leg_is_on_the_corporates_row(
        self, framework: str
    ) -> None:
        # Arrange
        frame = _cr6a(framework, _ledger())
        # Act / Assert
        assert _row(frame, "3")["b"] == pytest.approx(_CORPORATE_EAD)
        assert _row(frame, "4")["b"] == pytest.approx(_RETAIL_RRE_EAD)

    @pytest.mark.parametrize(
        ("framework", "class_rows", "total_row"),
        [
            ("CRR", ("1", "2", "3", "4", "5", "6", "7"), "8"),
            ("BASEL_3_1", ("1", "2", "3", "4", "5", "6"), "7"),
        ],
    )
    def test_class_rows_foot_to_the_total(
        self, framework: str, class_rows: tuple[str, ...], total_row: str
    ) -> None:
        # Arrange
        frame = _cr6a(framework, _ledger(commercial_retail_leg=True))
        # Act
        rows_sum = sum(float(_row(frame, ref)["b"] or 0.0) for ref in class_rows)
        # Assert
        assert float(_row(frame, total_row)["b"]) == pytest.approx(_BOOK_EAD + 100_000.0)
        assert rows_sum == pytest.approx(_BOOK_EAD + 100_000.0)

    @pytest.mark.parametrize(("framework", "row_ref"), [("CRR", "4"), ("BASEL_3_1", "6")])
    def test_retail_obligors_commercial_leg_row_follows_the_regime(
        self, framework: str, row_ref: str
    ) -> None:
        # Arrange
        frame = _cr6a(framework, _ledger(commercial_retail_leg=True))
        # Act
        expected = 100_000.0 + (_RETAIL_RRE_EAD if row_ref == "4" else 0.0)
        # Assert
        assert _row(frame, row_ref)["b"] == pytest.approx(expected)


class TestCms2RealEstateLegsOnTheirAssetClassRow:
    """CMS2 rows are the IRB asset classes; the class rows must foot to the Total
    (which already carried the legs through ``CMS2_TOTAL_CLASSES``)."""

    def test_corporate_obligors_real_estate_leg_is_on_the_corporates_row(self) -> None:
        # Arrange
        frame = _cms2(_ledger())
        # Act
        corporates = _row(frame, "0040")
        # Assert
        assert corporates["c"] == pytest.approx(_CORPORATE_RWEA)
        assert corporates["d"] == pytest.approx(_CORPORATE_RWEA)
        # Column d of the "of which F-IRB" sub-row compares at the parent level.
        assert _row(frame, "0041")["d"] == pytest.approx(_CORPORATE_RWEA)

    def test_retail_residential_leg_is_on_the_retail_rows(self) -> None:
        # Arrange
        frame = _cms2(_ledger())
        # Act / Assert
        assert _row(frame, "0050")["c"] == pytest.approx(_RETAIL_RRE_RWEA)
        assert _row(frame, "0053")["c"] == pytest.approx(_RETAIL_RRE_RWEA)

    @pytest.mark.parametrize("column", ["c", "d"])
    def test_class_rows_foot_to_the_total(self, column: str) -> None:
        # Arrange
        frame = _cms2(_ledger(commercial_retail_leg=True))
        # Act
        rows_sum = sum(
            float(_row(frame, ref)[column] or 0.0)
            for ref in ("0010", "0020", "0030", "0040", "0050", "0060")
        )
        # Assert
        assert float(_row(frame, "0070")[column]) == pytest.approx(_BOOK_RWEA + 60_000.0)
        assert rows_sum == pytest.approx(_BOOK_RWEA + 60_000.0)

    def test_retail_obligors_commercial_leg_is_other_retail(self) -> None:
        # Arrange
        frame = _cms2(_ledger(commercial_retail_leg=True))
        # Act / Assert
        assert _row(frame, "0052")["c"] == pytest.approx(60_000.0)
        assert _row(frame, "0053")["c"] == pytest.approx(_RETAIL_RRE_RWEA)


def test_classes_used_here_are_exposure_class_members() -> None:
    """B2/B3: the ledger above is keyed on real ``ExposureClass`` values."""
    # Arrange
    members = {member.value for member in ExposureClass}
    used = set(_ledger(commercial_retail_leg=True).collect()["exposure_class"].to_list())
    used |= set(_ledger(commercial_retail_leg=True).collect()["exposure_class_irb"].to_list())
    # Act / Assert
    assert used <= members
