"""The Art. 127(1) coverage test of an IRB row's S-TREA leg reads the SA outstanding amount.

PS1/26 Art. 127(1) weighs a defaulted exposure "(a) 150%, where the amount of
specific credit risk adjustments ... is less than 20% of the outstanding amount of
the item or facility; or (b) 100%" otherwise. ``apply_defaulted_risk_weight`` runs
on every row of the unified frame, so on an IRB or slotting row it sets the weight
of that row's S-TREA leg, which Art. 92(3A)(b)(ii) prices "as if permission to use
... the IRB Approach has not been granted". The outstanding amount is then the SA
one — the row's pre-CRM Art. 111 value with its specific credit risk adjustments
added back (``sa_equivalent_outstanding``, written by the CRM stage) — and not the
IRB EAD, whose own conversion factor (Art. 166D) or gross nominal (Art. 166A(2))
gives a different denominator. A row without the carrier keeps its own
``ead_gross + provision_deducted``: an SA-branch row, a CCR row, a CRR frame, a
frame that bypassed the CRM stage.

The row here is the D1 shape of ``tests/fixtures/p1_474``: an F-IRB defaulted
commitment, limit 1,000,000, Table A1 40%, with an 85,000 specific provision on
its nominal. IRB EAD 400,000 (85,000 / 400,000 = 21.25% -> 100%); SA outstanding
(1,000,000 - 85,000) x 40% + 85,000 = 451,000 (18.8% -> 150%).

Art. 127(1) weighs "the part of any item or facility which is not secured ... or
covered by recognised unfunded credit protection" by its coverage of "the
outstanding amount of the item or facility", so the carrier is taken BEFORE CRM and
over the WHOLE item, and on a row where either differs from the S-TREA exposure
value the weight must follow the carrier, not ``ead_sa_equivalent`` plus the
provision. Two such rows, the D3 and D4 shapes of the fixture: a defaulted loan of
1,000,000 with a 120,000 provision and 500,000 of Comprehensive-Method cash (E*
380,000; post-CRM 380,000 + 120,000 = 500,000 -> 24% -> 100%; the item 1,000,000 ->
12% -> 150%), and the uncovered remainder of a defaulted loan of 1,000,000 with a
190,000 provision split 70% by a guarantee (Art. 111 value 567,000; the leg 567,000
+ 190,000 = 757,000 -> 25.1% -> 100%; the item 1,000,000 -> 19% -> 150%).

References:
- PRA PS1/26 Art. 127(1) (ps126app1.pdf p.59); Art. 92(3A)(b)(ii) (p.15)
- CRR Art. 127(1): the CRR predecessor, no S-TREA (no carrier is ever minted)
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import ExposureClass, PermissionMode
from rwa_calc.engine.crm.sa_equivalent import SA_EQUIVALENT_EAD, SA_EQUIVALENT_OUTSTANDING
from rwa_calc.engine.sa.calculator import SACalculator

_NOMINAL = 1_000_000.0
_FACTOR = 0.40
_PROVISION = 85_000.0
#: The IRB EAD: F-IRB takes the SA factor on the GROSS nominal (Art. 166C(1), 166A(2)).
_IRB_EAD = _NOMINAL * _FACTOR
#: The S-TREA exposure value: the Art. 111 value on the net nominal.
_SA_EAD = (_NOMINAL - _PROVISION) * _FACTOR
#: The SA outstanding amount: the Art. 111 value with the provision added back.
_SA_OUTSTANDING = _SA_EAD + _PROVISION
#: Art. 127(1): 20% coverage threshold, 150% below it, 100% at or above it.
_COVERAGE = 0.20
_UNDER_COVERED_RW = 1.50
_COVERED_RW = 1.00


def _frame(*, outstanding: float | None, with_carrier: bool = True) -> pl.LazyFrame:
    """One defaulted, unrated F-IRB corporate row as the CRM stage hands it on."""
    columns: dict[str, object] = {
        "exposure_reference": ["D1"],
        "exposure_class": [ExposureClass.CORPORATE.value],
        "approach": ["foundation_irb"],
        "is_defaulted": [True],
        "cqs": pl.Series([None], dtype=pl.Int8),
        "ead_final": [_IRB_EAD],
        "ead_gross": [_IRB_EAD],
        "provision_deducted": [0.0],
        "provision_allocated": [_PROVISION],
        "provision_specific_allocated": [_PROVISION],
        SA_EQUIVALENT_EAD: [_SA_EAD],
    }
    if with_carrier:
        columns[SA_EQUIVALENT_OUTSTANDING] = pl.Series([outstanding], dtype=pl.Float64)
    return pl.LazyFrame(columns)


def _b31() -> CalculationConfig:
    return CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 30), permission_mode=PermissionMode.IRB
    )


def _unified(frame: pl.LazyFrame, config: CalculationConfig) -> dict[str, object]:
    return SACalculator().calculate_unified(frame, config).collect().row(0, named=True)


def test_the_row_tells_the_two_denominators_apart() -> None:
    """Adequacy: the provision clears 20% of the IRB EAD and not of the SA amount."""
    # Assert
    assert _PROVISION >= _COVERAGE * _IRB_EAD
    assert _PROVISION < _COVERAGE * _SA_OUTSTANDING


def test_basel_3_1_tests_coverage_on_the_sa_outstanding_amount() -> None:
    """With the carrier: 85,000 / 451,000 = 18.8% -> 150% on the 366,000 Art. 111
    value -> ``sa_rwa`` 549,000, as an SA-only run weighs the same commitment."""
    # Act
    row = _unified(_frame(outstanding=_SA_OUTSTANDING), _b31())
    # Assert
    assert row["sa_rwa"] == pytest.approx(_SA_EAD * _UNDER_COVERED_RW)


@pytest.mark.parametrize(
    "with_carrier",
    [pytest.param(True, id="null-carrier"), pytest.param(False, id="absent")],
)
def test_basel_3_1_without_the_carrier_keeps_the_rows_own_denominator(
    with_carrier: bool,
) -> None:
    """Null (what an SA-branch or CCR row carries) or absent (a frame that bypassed
    the CRM stage; the SA input contract injects a typed null): the row's own
    ``ead_gross + provision_deducted`` = 400,000 -> 21.25% -> 100%."""
    # Act
    row = _unified(_frame(outstanding=None, with_carrier=with_carrier), _b31())
    # Assert
    assert row["sa_rwa"] == pytest.approx(_SA_EAD * _COVERED_RW)


@pytest.mark.parametrize(
    ("irb_ead", "sa_ead", "provision"),
    [
        pytest.param(1_000_000.0, 380_000.0, 120_000.0, id="d3-post-crm-e-star"),
        pytest.param(700_000.0, 567_000.0, 190_000.0, id="d4-guarantee-split-remainder"),
    ],
)
def test_basel_3_1_coverage_is_on_the_item_before_crm_not_the_s_trea_value(
    irb_ead: float, sa_ead: float, provision: float
) -> None:
    """The carrier (the item's 1,000,000 before CRM) decides the weight: 12% / 19%
    -> 150%, so ``sa_rwa`` is 570,000 / 850,500. ``ead_sa_equivalent`` plus the
    provision (500,000 / 757,000: 24% / 25.1%) would buy 100%: 380,000 / 567,000."""
    # Arrange
    outstanding = 1_000_000.0
    assert provision < _COVERAGE * outstanding, "100% on the item"
    assert provision >= _COVERAGE * (sa_ead + provision), "the two readings disagree"
    frame = _frame(outstanding=outstanding).with_columns(
        pl.lit(irb_ead).alias("ead_final"),
        pl.lit(outstanding).alias("ead_gross"),
        pl.lit(provision).alias("provision_allocated"),
        pl.lit(provision).alias("provision_specific_allocated"),
        pl.lit(sa_ead).alias(SA_EQUIVALENT_EAD),
    )
    # Act
    row = _unified(frame, _b31())
    # Assert
    assert row["sa_rwa"] == pytest.approx(sa_ead * _UNDER_COVERED_RW)


def test_crr_never_reads_the_carrier() -> None:
    """CRR Art. 127(1) keeps its own pre-provision ``ead_final + provision_deducted``
    (400,000 -> 100%): a carrier on the frame (CRR never mints one) cannot move it."""
    # Arrange
    config = CalculationConfig.crr(
        reporting_date=date(2026, 6, 30), permission_mode=PermissionMode.IRB
    )
    # Act
    row = _unified(_frame(outstanding=_SA_OUTSTANDING), config)
    # Assert
    assert row["risk_weight"] == pytest.approx(_COVERED_RW)
    assert "sa_rwa" not in row
