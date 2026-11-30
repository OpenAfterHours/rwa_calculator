"""Unit tests for the Basel 3.1 effective FSE status (P1.400).

PS1/26 Art. 153(2) applies the 1.25 correlation multiplier "for all exposures to
large financial sector entities and unregulated financial sector entities", and
the IRB Part glossary (rule 1.3) defines both AS financial sector entities. So
under Basel 3.1 an obligor flagged ``apply_fi_scalar`` is an FSE, and
``subtypes.derive_effective_fse_status`` overwrites
``cp_is_financial_sector_entity`` with ``raw FSE flag OR (flag AND in scope)``,
where in scope means a non-retail exposure to an obligor that is not a natural
person. CRR keeps the raw input (pack Feature ``fi_scalar_population_is_fse``
off).

The acceptance test (``tests/acceptance/test_p1_400_*``) drives the same rule end
to end through the loader, which defaults a missing ``is_financial_sector_entity``
to False — so the null branches below are reachable only here.

References:
- PS1/26 Art. 153(2); IRB Part rule 1.3; Art. 147(4C)(b)(i), 147A(1)(e), 161(1)(a)
- CRR Art. 142(1)(5) (the unregulated FSE is not framed as a subset of the FSE)
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.domain.enums import ExposureClass
from rwa_calc.engine.classify.subtypes import (
    FI_SCALAR_OUTSIDE_FSE_SCOPE_COLUMN,
    FSE_FROM_FI_SCALAR_COLUMN,
    derive_effective_fse_status,
)
from rwa_calc.rulebook.resolve import resolve

_CORPORATE = ExposureClass.CORPORATE.value
_INSTITUTION = ExposureClass.INSTITUTION.value
_RETAIL_OTHER = ExposureClass.RETAIL_OTHER.value

#: (reference, apply_fi_scalar, is_fse, is_natural_person, entity_type,
#:  exposure_class, exposure_class_irb)
_ROWS: list[tuple[str, bool | None, bool | None, bool | None, str, str, str]] = [
    ("flag_not_fse", True, False, False, "corporate", _CORPORATE, _CORPORATE),
    ("flag_fse_null", True, None, None, "corporate", _CORPORATE, _CORPORATE),
    ("flag_and_fse", True, True, False, "corporate", _CORPORATE, _CORPORATE),
    ("plain_fse", False, True, False, "corporate", _CORPORATE, _CORPORATE),
    ("neither", False, False, False, "corporate", _CORPORATE, _CORPORATE),
    ("both_null", None, None, None, "corporate", _CORPORATE, _CORPORATE),
    ("flag_institution", True, False, False, "institution", _INSTITUTION, _INSTITUTION),
    ("flag_sole_trader", True, False, True, "corporate", _CORPORATE, _CORPORATE),
    ("flag_individual", True, False, None, "individual", _RETAIL_OTHER, _RETAIL_OTHER),
    ("flag_retail_sme", True, False, False, "corporate", _RETAIL_OTHER, _RETAIL_OTHER),
    ("flag_irb_retail", True, False, False, "corporate", _CORPORATE, _RETAIL_OTHER),
]

#: Basel 3.1: (effective FSE status, derived from the flag, flag withheld).
_EXPECTED_B31: dict[str, tuple[bool | None, bool, bool]] = {
    "flag_not_fse": (True, True, False),
    "flag_fse_null": (True, True, False),
    "flag_and_fse": (True, False, False),
    "plain_fse": (True, False, False),
    "neither": (False, False, False),
    "both_null": (None, False, False),
    "flag_institution": (True, True, False),
    "flag_sole_trader": (False, False, True),
    "flag_individual": (False, False, True),
    "flag_retail_sme": (False, False, True),
    "flag_irb_retail": (False, False, True),
}


def _frame() -> pl.LazyFrame:
    return pl.LazyFrame(
        _ROWS,
        schema={
            "exposure_reference": pl.String,
            "cp_apply_fi_scalar": pl.Boolean,
            "cp_is_financial_sector_entity": pl.Boolean,
            "cp_is_natural_person": pl.Boolean,
            "cp_entity_type": pl.String,
            "exposure_class": pl.String,
            "exposure_class_irb": pl.String,
        },
        orient="row",
    )


def _derive(regime: str) -> dict[str, tuple[bool | None, bool, bool]]:
    reporting_date = date(2027, 6, 1) if regime == "b31" else date(2025, 12, 31)
    df = derive_effective_fse_status(_frame(), pack=resolve(regime, reporting_date)).collect()
    return {
        row["exposure_reference"]: (
            row["cp_is_financial_sector_entity"],
            row[FSE_FROM_FI_SCALAR_COLUMN],
            row[FI_SCALAR_OUTSIDE_FSE_SCOPE_COLUMN],
        )
        for row in df.iter_rows(named=True)
    }


class TestBasel31EffectiveFseStatus:
    """Rule 1.3: the multiplier population is an FSE population (in scope only)."""

    @pytest.mark.parametrize("reference", list(_EXPECTED_B31))
    def test_effective_status_and_warning_flags(self, reference: str) -> None:
        # Arrange
        expected = _EXPECTED_B31[reference]

        # Act
        derived = _derive("b31")[reference]

        # Assert
        assert derived == expected, (
            f"{reference}: (fse, derived, withheld) is {derived}, expected {expected}"
        )


class TestCrrKeepsTheRawFlag:
    """CRR: the Feature is off, so the column is the raw input and nothing warns."""

    def test_every_row_keeps_its_raw_flag_and_no_scratch_flag_is_set(self) -> None:
        # Arrange
        raw = {reference: fse for reference, _flag, fse, *_rest in _ROWS}

        # Act
        derived = _derive("crr")

        # Assert
        assert {reference: value[0] for reference, value in derived.items()} == raw
        assert not any(value[1] or value[2] for value in derived.values())
