"""
Unit tests for ``reporting.kernel.art147`` — the Art. 147 class an SA
real-estate leg reports under on the scope-of-use templates.

Why this exists (P1.532): OF 08.07 / C 08.07, Pillar 3 CR6-A and CMS2 row their
figures by the Art. 147(2) class (Basel 3.1: the Art. 147B(1) roll-out class
built on it), but the SA loan-splitter labels a property-secured leg with one of
two Standardised-Approach-only classes, ``residential_mortgage`` /
``commercial_mortgage``. No Art. 147 class is "secured by real estate": the leg
belongs to the class of its obligor — CRR Art. 147(7) / PS1/26 Art. 147(4A) send
any other credit obligation to corporates, and PS1/26 Art. 147(5B) puts a RETAIL
exposure secured by RESIDENTIAL property in subclass (d)(ii). The classifier
already derives that obligor class (``exposure_class_irb``), and the splitter
never rewrites it.

Keyed on ``ExposureClass`` members, never on hand-written strings, so a renamed
member breaks this test rather than silently missing (``.claude/LESSONS.md`` B2).

References:
- CRR Art. 147(2), 147(7); PS1/26 Art. 147(2), 147(4A)-(4D), 147(5B)-(5C), 147B(1)
- COREP Annex II §3.3.6 (C 08.07); PS1/26 Annex II §3.3.10 (OF 08.07) ¶83-84
- PS1/26 Annex XXII UKB CR6-A ¶4
"""

from __future__ import annotations

import logging

import polars as pl
import pytest

from rwa_calc.domain.enums import ExposureClass
from rwa_calc.reporting.kernel.art147 import (
    ART147_CLASS_COL,
    SA_REAL_ESTATE_CLASSES,
    with_art147_class,
)

_FRAMEWORKS: tuple[str, ...] = ("CRR", "BASEL_3_1")

_RRE = ExposureClass.RESIDENTIAL_MORTGAGE.value
_CRE = ExposureClass.COMMERCIAL_MORTGAGE.value


def _derive(raw: str, obligor: str | None, framework: str) -> str | None:
    """Derive the Art. 147 class of one leg (raw SA class, obligor IRB class)."""
    frame = pl.DataFrame(
        {"exposure_class": [raw], "exposure_class_irb": [obligor]},
        schema={"exposure_class": pl.String, "exposure_class_irb": pl.String},
    )
    return with_art147_class(frame, framework)[ART147_CLASS_COL][0]


class TestTheSaRealEstateClassesAreTheOnesTheSplitterEmits:
    """The routed set is exactly the two loan-splitter classes."""

    def test_routed_set_is_the_two_loan_splitter_classes(self) -> None:
        # Arrange / Act / Assert
        assert set(SA_REAL_ESTATE_CLASSES) == {_RRE, _CRE}


class TestARealEstateLegTakesItsObligorsArt147Class:
    """A corporate / institution / sovereign obligor's leg reports in that class,
    in both regimes."""

    @pytest.mark.parametrize("framework", _FRAMEWORKS)
    @pytest.mark.parametrize("raw", [_RRE, _CRE])
    @pytest.mark.parametrize(
        "obligor",
        [
            ExposureClass.CORPORATE,
            ExposureClass.CORPORATE_SME,
            ExposureClass.SPECIALISED_LENDING,
            ExposureClass.INSTITUTION,
            ExposureClass.CENTRAL_GOVT_CENTRAL_BANK,
        ],
    )
    def test_non_retail_obligor_class_is_the_leg_class(
        self, framework: str, raw: str, obligor: ExposureClass
    ) -> None:
        # Arrange: a secured leg the splitter labelled with an SA-only RE class
        # Act
        derived = _derive(raw, obligor.value, framework)
        # Assert
        assert derived == obligor.value

    @pytest.mark.parametrize("framework", _FRAMEWORKS)
    @pytest.mark.parametrize(
        "obligor",
        [ExposureClass.RETAIL_OTHER, ExposureClass.RETAIL_MORTGAGE, ExposureClass.RETAIL_QRRE],
    )
    def test_retail_obligor_residential_leg_is_retail_secured_by_residential_property(
        self, framework: str, obligor: ExposureClass
    ) -> None:
        """PS1/26 Art. 147(5B) / CRR retail "secured by real estate": a retail
        obligor's residential leg is never QRRE (Art. 147(5A)(b): unsecured) nor
        other retail."""
        # Arrange / Act
        derived = _derive(_RRE, obligor.value, framework)
        # Assert
        assert derived == ExposureClass.RETAIL_MORTGAGE.value

    @pytest.mark.parametrize(
        ("framework", "expected"),
        [
            # CRR: the retail "secured by real estate property" rows take any
            # immovable property (C 08.07 rows 0100/0110, CR6-A row 4).
            ("CRR", ExposureClass.RETAIL_MORTGAGE),
            # PS1/26 Art. 147(5B) names RESIDENTIAL property only; a commercial
            # leg is other retail (Art. 147(5C)) -> roll-out class 147B(1)(h).
            ("BASEL_3_1", ExposureClass.RETAIL_OTHER),
        ],
    )
    def test_retail_obligor_commercial_leg_diverges_by_regime(
        self, framework: str, expected: ExposureClass
    ) -> None:
        # Arrange / Act
        derived = _derive(_CRE, ExposureClass.RETAIL_OTHER.value, framework)
        # Assert
        assert derived == expected.value


class TestEveryOtherLegKeepsItsOwnClass:
    """Only the two SA-only RE classes are re-routed: every other leg keeps its
    raw ``exposure_class`` (the origination key these templates already used)."""

    @pytest.mark.parametrize("framework", _FRAMEWORKS)
    def test_corporate_leg_with_retail_irb_class_is_not_rerouted(self, framework: str) -> None:
        """A CRR natural person expelled to SA corporate keeps an IRB retail class
        (``sync_irb_exposure_class``); this item does not move it."""
        # Arrange / Act
        derived = _derive(
            ExposureClass.CORPORATE.value, ExposureClass.RETAIL_OTHER.value, framework
        )
        # Assert
        assert derived == ExposureClass.CORPORATE.value

    @pytest.mark.parametrize("framework", _FRAMEWORKS)
    def test_retail_mortgage_leg_keeps_its_class(self, framework: str) -> None:
        # Arrange / Act
        derived = _derive(
            ExposureClass.RETAIL_MORTGAGE.value, ExposureClass.RETAIL_MORTGAGE.value, framework
        )
        # Assert
        assert derived == ExposureClass.RETAIL_MORTGAGE.value


class TestAnUnknownObligorIsNeverGuessed:
    """With no obligor class there is nothing to route on: the leg keeps its raw
    class (it lands on no class row, exactly as before) and the gap is LOGGED,
    never silently filled with a guessed class."""

    @pytest.mark.parametrize("framework", _FRAMEWORKS)
    def test_null_obligor_class_keeps_the_raw_class(
        self, framework: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Arrange / Act
        with caplog.at_level(logging.WARNING, logger="rwa_calc.reporting.kernel.art147"):
            derived = _derive(_RRE, None, framework)
        # Assert
        assert derived == _RRE
        assert "no obligor Art. 147 class" in caplog.text

    @pytest.mark.parametrize("framework", _FRAMEWORKS)
    def test_absent_obligor_carrier_keeps_the_raw_class_and_warns(
        self, framework: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Arrange
        frame = pl.DataFrame({"exposure_class": [_CRE, ExposureClass.CORPORATE.value]})
        # Act
        with caplog.at_level(logging.WARNING, logger="rwa_calc.reporting.kernel.art147"):
            derived = with_art147_class(frame, framework)
        # Assert
        assert derived[ART147_CLASS_COL].to_list() == [_CRE, ExposureClass.CORPORATE.value]
        assert "no obligor Art. 147 class" in caplog.text

    @pytest.mark.parametrize("framework", _FRAMEWORKS)
    def test_absent_obligor_carrier_is_silent_when_there_is_no_real_estate_leg(
        self, framework: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """B9: an alarm that fires on every synthetic frame carries no signal."""
        # Arrange
        frame = pl.DataFrame({"exposure_class": [ExposureClass.CORPORATE.value]})
        # Act
        with caplog.at_level(logging.WARNING, logger="rwa_calc.reporting.kernel.art147"):
            with_art147_class(frame, framework)
        # Assert
        assert caplog.text == ""

    @pytest.mark.parametrize("framework", _FRAMEWORKS)
    def test_absent_exposure_class_adds_no_column(self, framework: str) -> None:
        """A tolerant ``equals`` term matches nothing on an absent column — the
        same outcome these templates had before on a frame with no class."""
        # Arrange
        frame = pl.DataFrame({"ead_final": [1.0]})
        # Act
        derived = with_art147_class(frame, framework)
        # Assert
        assert ART147_CLASS_COL not in derived.columns
