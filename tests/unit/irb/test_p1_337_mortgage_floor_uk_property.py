"""
P1.337 - the Art. 154(4A)(b) mortgage RWEA floor reaches UK residential property only.

Pipeline stage: IRB calculator - ``engine/irb/adjustments.py::apply_post_model_adjustments``
    (limb (b) of PS1/26 Art. 154(4A)).

Rule text (verbatim, ``ps126app1.pdf`` Art. 154(4A)): "An institution shall increase
the total risk-weighted exposure amounts calculated under paragraphs 1, 3 and 4 for
retail exposures to reflect: ... (b) any amount needed to ensure that risk-weighted
exposure amounts for non-defaulted exposures which are retail exposures secured by
UK residential immovable property are greater than or equal to 10% of the exposure
value for such exposures (following application of any post model adjustments
calculated under point (b) of Article 146(3))".

Bug: the gate tested the class and the default flag only, so a retail mortgage
secured by residential property outside the UK took the floor too (ORC-142: an add-on
of 373,345.27 on a 10m exposure the article leaves at its modelled 626,654.73). The
location is the PROPERTY's, never the obligor's, so the gate reads the hierarchy's
per-exposure carrier ``re_collateral_residential_non_uk_only`` - True only on positive
evidence of a possibly-residential property outside the UK and no possibly-residential
property in the UK or unlocated on any route the CRM attaches real estate by
(``engine/hierarchy/property_location.py``). A False or null carrier, and a frame
without it, keep the floor: an unknown location must not release capital.

UK CRR has no counterpart (CRR Art. 154 has no paragraph 4A; the ``post_model_
adjustments`` Feature is off in the CRR pack), so the CRR control is zero on every row.

References:
    - PRA PS1/26 Art. 154(4A)(b)
    - PRA PS1/26 Annex II, OF 08.01 column 0253 (p.112)
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import polars as pl
import pytest
from tests.fixtures.contract_columns import pad_property_security

from rwa_calc.contracts.config import CalculationConfig, PostModelAdjustmentConfig
from rwa_calc.domain.enums import ApproachType, ExposureClass
from rwa_calc.engine.irb.transforms import apply_post_model_adjustments
from rwa_calc.rulebook.resolve import resolve

#: The per-exposure property-location carrier the hierarchy stage writes. Typed as
#: a literal on purpose: the test must still COLLECT against an engine that has no
#: such constant, so the red run measures the gate rather than an ImportError.
NON_UK_COL = "re_collateral_residential_non_uk_only"

_REPORTING_DATE = date(2028, 3, 31)
#: One exposure value for every row, so a floor add-on reads as floor x EAD - RWEA.
_EAD = 10_000_000.0
#: Modelled RW strictly below the 10% floor, so the floor binds wherever it applies.
_MODELLED_RW = 0.04
_MODELLED_RWEA = _MODELLED_RW * _EAD

#: reference -> carrier value. The three states the carrier can arrive in.
_ROWS: dict[str, bool | None] = {
    "MTG_NON_UK": True,  # every residential property positively located outside the UK
    "MTG_UK": False,  # a UK (or unlocated) residential property secures it
    "MTG_UNLOCATED": None,  # carrier null - no evidence either way
}


def _frame(*, with_carrier: bool = True) -> pl.LazyFrame:
    """Three non-defaulted A-IRB retail mortgages modelling below the floor."""
    refs = list(_ROWS)
    data: dict[str, object] = {
        "exposure_reference": refs,
        "approach": [ApproachType.AIRB.value] * len(refs),
        "exposure_class": [ExposureClass.RETAIL_MORTGAGE.value] * len(refs),
        "is_defaulted": pl.Series([False] * len(refs), dtype=pl.Boolean),
        "risk_weight": [_MODELLED_RW] * len(refs),
        "rwa": [_MODELLED_RWEA] * len(refs),
        "ead_final": [_EAD] * len(refs),
        "expected_loss": [1_000.0] * len(refs),
    }
    if with_carrier:
        data[NON_UK_COL] = pl.Series(list(_ROWS.values()), dtype=pl.Boolean)
    # No property-type evidence (a null ``property_type``), so the P1.324 commercial-only
    # narrowing of limb (ii) leaves every row on the residential limbs and only the
    # location carrier can move the floor here.
    return pad_property_security(pl.LazyFrame(data))


def _floor() -> float:
    """The Basel 3.1 ``mortgage_rw_floor`` pack scalar (PS1/26 Art. 154(4A)(b))."""
    return float(resolve("b31", _REPORTING_DATE).scalar("mortgage_rw_floor"))


def _run(config: CalculationConfig, lf: pl.LazyFrame) -> dict[str, dict[str, object]]:
    result = lf.pipe(apply_post_model_adjustments, config).collect()
    return {row["exposure_reference"]: row for row in result.to_dicts()}


@pytest.fixture(scope="module")
def b31_rows() -> dict[str, dict[str, object]]:
    return _run(CalculationConfig.basel_3_1(reporting_date=_REPORTING_DATE), _frame())


class TestUkLimbOfTheMortgageFloor:
    """Basel 3.1: the carrier, and only the carrier, takes a row out of limb (b)."""

    def test_the_floor_binds_on_this_frame(self) -> None:
        """Adequacy: the modelled RW is below the pack floor, so the floor would bind.

        Without this the zero on the non-UK row could be "the floor does not bind",
        not "the floor does not apply", and the test would prove nothing.
        """
        # Arrange / Act
        floor = _floor()

        # Assert
        assert floor == pytest.approx(0.10)
        assert floor > _MODELLED_RW

    def test_residential_property_outside_the_uk_takes_no_floor(
        self, b31_rows: dict[str, dict[str, object]]
    ) -> None:
        """Art. 154(4A)(b): not "secured by UK residential immovable property".

        Pre-fix the row took (0.10 - 0.04) x 10m = 600,000.00 and an RWEA of 1m.
        """
        # Arrange / Act
        row = b31_rows["MTG_NON_UK"]

        # Assert
        assert row["mortgage_rw_floor_adjustment"] == pytest.approx(0.0)
        assert row["rwa"] == pytest.approx(_MODELLED_RWEA)

    @pytest.mark.parametrize("reference", ["MTG_UK", "MTG_UNLOCATED"])
    def test_uk_or_unlocated_property_keeps_the_floor(
        self, reference: str, b31_rows: dict[str, dict[str, object]]
    ) -> None:
        """A False or null carrier keeps the floor: an unknown location is not evidence."""
        # Arrange
        expected_add_on = _floor() * _EAD - _MODELLED_RWEA

        # Act
        row = b31_rows[reference]

        # Assert
        assert expected_add_on == pytest.approx(600_000.0)
        assert row["mortgage_rw_floor_adjustment"] == pytest.approx(expected_add_on)
        assert row["rwa"] == pytest.approx(_floor() * _EAD)

    def test_a_frame_without_the_carrier_keeps_the_floor(self) -> None:
        """A direct-call frame that never ran the hierarchy reads as "location unknown"."""
        # Arrange
        config = CalculationConfig.basel_3_1(reporting_date=_REPORTING_DATE)

        # Act
        rows = _run(config, _frame(with_carrier=False))

        # Assert
        for reference, row in rows.items():
            assert row["mortgage_rw_floor_adjustment"] == pytest.approx(600_000.0), reference

    def test_the_carrier_removes_limb_b_only(self) -> None:
        """Limb (a), the Art. 146(3)(b) general PMA, still reaches the non-UK row.

        The carrier is a scope term of limb (b); it must not switch the row out of
        the post-model adjustments as a whole.
        """
        # Arrange
        config = CalculationConfig.basel_3_1(
            reporting_date=_REPORTING_DATE,
            post_model_adjustments=PostModelAdjustmentConfig.basel_3_1(
                pma_rwa_scalar=Decimal("0.25")
            ),
        )

        # Act
        row = _run(config, _frame())["MTG_NON_UK"]

        # Assert
        assert row["post_model_adjustment_rwa"] == pytest.approx(0.25 * _MODELLED_RWEA)
        assert row["mortgage_rw_floor_adjustment"] == pytest.approx(0.0)
        assert row["rwa"] == pytest.approx(1.25 * _MODELLED_RWEA)


class TestCrrHasNoMortgageFloor:
    """UK CRR Art. 154 has no paragraph 4A: zero on every row, carrier or not."""

    @pytest.mark.parametrize("with_carrier", [True, False])
    def test_crr_floor_add_on_is_zero_on_every_row(self, with_carrier: bool) -> None:
        # Arrange
        config = CalculationConfig.crr(reporting_date=date(2026, 6, 30))

        # Act
        rows = _run(config, _frame(with_carrier=with_carrier))

        # Assert
        for reference, row in rows.items():
            assert row["mortgage_rw_floor_adjustment"] == pytest.approx(0.0), reference
            assert row["rwa"] == pytest.approx(_MODELLED_RWEA), reference
