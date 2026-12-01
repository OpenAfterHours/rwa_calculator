"""The Basel 3.1 S-TREA exposure value of one row (``engine/crm/sa_equivalent.py``).

``finalise_sa_equivalent`` writes ``ead_sa_equivalent`` per row from the split
pre-CRM stocks. Its counterparty-credit-risk arm is the one branch no registered
portfolio reaches with a loan-book basis that differs from ``ead_final``, so it is
pinned here on a hand-built frame.

PS1/26 Art. 111(2): "The exposure value of a derivative instrument ... shall be
determined in accordance with ... Counterparty Credit Risk (CRR) Part"; Art.
111(2A): an institution that takes CRM into account in the exposure value of
securities financing transactions "shall calculate such exposure values
consistently with Credit Risk Mitigation (CRR) Part Article 191A in accordance with
either [the CCR Part] or Chapter 3 of Credit Risk Mitigation (CRR) Part"; Art.
111(3): "Where an exposure NOT IN SCOPE OF PARAGRAPH 2 OR 2A is subject to funded
credit protection, the exposure value applicable to that item may be amended in
accordance with the Credit Risk Mitigation (CRR) Part." So the S-TREA funded-CRM
election (``OutputFloorConfig.recognise_sa_funded_crm``, Art. 108(1) / 111(3) /
191A) governs a loan-book row. A derivative or SFT row keeps the CCR-Part exposure
value its own capital uses, in either state of the election.

The SA calculator reads the value back (``engine/sa/calculator.py::
calculate_unified``). A frame that never passed the CRM stage carries no
``ead_sa_equivalent``; its IRB rows must not get a null ``sa_rwa``, which the
floor would sum as zero, so the calculator falls back to their ``ead_final`` and
says so with a WARNING. That fallback is pinned here too.

The Art. 127(1) denominator of a defaulted row's S-TREA leg is on the same basis
(``sa_equivalent_outstanding``): the pre-CRM Art. 111 value with the SA split of
the row's specific credit risk adjustments added back. It is pinned here per row
shape; ``tests/unit/sa/test_defaulted_rw_s_trea_basis.py`` pins the weight it buys.

References:
- PRA PS1/26 Art. 92(3A)(b)(ii), 111(2), 111(2A), 111(3) (ps126app1.pdf pp.15, 29-32)
- PRA PS1/26 Art. 127(1) (p.59): "20% of the outstanding amount of the item or facility"
- PRA PS1/26 Art. 223(4)(a), 228(1): E* on the 100% basis, then the factor
"""

from __future__ import annotations

import dataclasses
import logging
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import CRMCollateralMethod, ExposureClass, PermissionMode
from rwa_calc.engine.ccf import SA_CCF_COLUMN
from rwa_calc.engine.crm.sa_equivalent import (
    SA_EQUIVALENT_COLLATERAL,
    SA_EQUIVALENT_EAD,
    SA_EQUIVALENT_FOR_CRM,
    SA_EQUIVALENT_OUTSTANDING,
    SA_EQUIVALENT_PRE_CRM,
    add_sa_equivalent_basis,
    finalise_sa_equivalent,
)
from rwa_calc.engine.sa.calculator import SACalculator

#: One shape on every row: a 1,000,000 commitment at a 40% Table A1 factor with
#: 300,000 of SA-eligible cash, and an own exposure value of 250,000.
_NOMINAL = 1_000_000.0
_FACTOR = 0.40
_CASH = 300_000.0
_OWN_EAD = 250_000.0

#: The loan-book row's S-TREA value: E* = (1,000,000 - 300,000) x 40% when the
#: firm recognises SA funded CRM in S-TREA; 400,000 unmitigated when it does not.
_LOAN_BOOK_E_STAR = (_NOMINAL - _CASH) * _FACTOR
_LOAN_BOOK_UNMITIGATED = _NOMINAL * _FACTOR


def _config(*, recognise_crm: bool) -> CalculationConfig:
    config = CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 30),
        permission_mode=PermissionMode.IRB,
        crm_collateral_method=CRMCollateralMethod.COMPREHENSIVE,
    )
    return dataclasses.replace(
        config,
        output_floor=dataclasses.replace(
            config.output_floor, recognise_sa_funded_crm=recognise_crm
        ),
    )


def _frame() -> pl.LazyFrame:
    """Three rows with identical stocks: a loan-book F-IRB row, an F-IRB SFT netting
    set, and a standardised row."""
    references = ["LOAN_BOOK", "SFT", "SA"]
    return pl.LazyFrame(
        {
            "exposure_reference": references,
            "approach": ["foundation_irb", "foundation_irb", "standardised"],
            "risk_type": ["OC", "CCR_SFT", "OC"],
            "ead_final": [_OWN_EAD] * 3,
            SA_EQUIVALENT_FOR_CRM: [_NOMINAL] * 3,
            SA_EQUIVALENT_PRE_CRM: [_NOMINAL * _FACTOR] * 3,
            SA_EQUIVALENT_COLLATERAL: [_CASH] * 3,
            SA_EQUIVALENT_OUTSTANDING: [_NOMINAL * _FACTOR] * 3,
            "exposure_volatility_haircut": [0.0] * 3,
        }
    )


def _values(*, recognise_crm: bool) -> dict[str, float | None]:
    out = finalise_sa_equivalent(_frame(), _config(recognise_crm=recognise_crm)).collect()
    return dict(zip(out["exposure_reference"], out[SA_EQUIVALENT_EAD], strict=True))


def test_the_rows_differ_only_in_what_routes_them() -> None:
    """Adequacy: every row carries the same stocks, and the CCR row's own exposure
    value differs from both loan-book answers, so an arm that priced it on the
    loan-book basis could not pass the test below."""
    # Assert
    assert _OWN_EAD not in (_LOAN_BOOK_E_STAR, _LOAN_BOOK_UNMITIGATED)


@pytest.mark.parametrize(
    ("recognise_crm", "loan_book"),
    [
        pytest.param(True, _LOAN_BOOK_E_STAR, id="recognised"),
        pytest.param(False, _LOAN_BOOK_UNMITIGATED, id="not-recognised"),
    ],
)
def test_the_election_reaches_loan_book_rows_and_not_ccr_rows(
    recognise_crm: bool, loan_book: float
) -> None:
    """Art. 111(3) scope: the loan-book row follows the election; the SFT row keeps
    its CCR-Part ``ead_final`` in both states (Art. 111(2A)); an SA row is null —
    its S-TREA value is its own ``ead_final``, filled by the SA calculator."""
    # Act
    values = _values(recognise_crm=recognise_crm)
    # Assert
    assert values["LOAN_BOOK"] == pytest.approx(loan_book)
    assert values["SFT"] == pytest.approx(_OWN_EAD)
    assert values["SA"] is None


def test_a_frame_without_the_carrier_prices_irb_rows_on_ead_final_and_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No ``ead_sa_equivalent`` on the frame: an IRB row's ``sa_rwa`` is ``ead_final``
    x SA RW, never null, and the calculator logs the fallback.

    Unrated non-SME corporate, PS1/26 Art. 122(2): 100%. A null here is what the
    floor (``engine/aggregator/_floor.py``) would sum into S-TREA as zero.
    """
    # Arrange
    frame = pl.LazyFrame(
        {
            "exposure_reference": ["IRB_ROW", "SA_ROW"],
            "exposure_class": [ExposureClass.CORPORATE.value] * 2,
            "approach": ["foundation_irb", "standardised"],
            "ead_final": [1_000_000.0, 500_000.0],
            "cqs": pl.Series([None, None], dtype=pl.Int8),
        }
    )

    # Act
    with caplog.at_level(logging.WARNING, logger="rwa_calc.engine.sa.calculator"):
        result = SACalculator().calculate_unified(frame, _config(recognise_crm=True)).collect()

    # Assert
    sa_rwa = dict(zip(result["exposure_reference"], result["sa_rwa"], strict=True))
    assert sa_rwa == {"IRB_ROW": pytest.approx(1_000_000.0), "SA_ROW": pytest.approx(500_000.0)}
    assert [
        record.levelno
        for record in caplog.records
        if f"{SA_EQUIVALENT_EAD} absent" in record.getMessage()
    ] == [logging.WARNING]


def test_the_art_127_outstanding_amount_is_kept_on_loan_book_modelled_rows_only() -> None:
    """``sa_equivalent_outstanding`` survives on the loan-book row and is null on the
    SFT and SA rows, whose Art. 127(1) denominator is their own
    ``ead_gross + provision_deducted``."""
    # Act
    out = finalise_sa_equivalent(_frame(), _config(recognise_crm=True)).collect()
    # Assert
    values = dict(zip(out["exposure_reference"], out[SA_EQUIVALENT_OUTSTANDING], strict=True))
    assert values == {"LOAN_BOOK": pytest.approx(_NOMINAL * _FACTOR), "SFT": None, "SA": None}


def test_the_art_127_outstanding_amount_adds_the_sa_provision_split_back() -> None:
    """An F-IRB commitment, 1,000,000 at 40%, with an 85,000 specific provision and
    nothing drawn: the IRB measures its nominal gross (Art. 166A(2)), so the CCF
    stage leaves ``nominal_after_provision`` at 1,000,000. The SA split puts the
    whole provision on the nominal: Art. 111 value (1,000,000 - 85,000) x 40% =
    366,000, and the outstanding amount 366,000 + 85,000 = 451,000 — not the IRB
    EAD's 400,000. An SA row's stocks are already net, and its outstanding amount
    is its ``ead_gross + provision_deducted`` (366,000 + 85,000)."""
    # Arrange
    provision = 85_000.0
    frame = pl.LazyFrame(
        {
            "exposure_reference": ["FIRB", "SA"],
            "approach": ["foundation_irb", "standardised"],
            "drawn_amount": [0.0, 0.0],
            "nominal_amount": [_NOMINAL, _NOMINAL],
            "provision_specific_allocated": [provision, provision],
            "on_bs_for_ead": [0.0, 0.0],
            "nominal_after_provision": [_NOMINAL, _NOMINAL - provision],
            SA_CCF_COLUMN: [_FACTOR, _FACTOR],
        }
    )
    # Act
    out = add_sa_equivalent_basis(frame, _config(recognise_crm=True)).collect()
    # Assert
    sa_value = (_NOMINAL - provision) * _FACTOR
    assert out[SA_EQUIVALENT_PRE_CRM].to_list() == pytest.approx([sa_value, sa_value])
    assert out[SA_EQUIVALENT_OUTSTANDING].to_list() == pytest.approx(
        [sa_value + provision, sa_value + provision]
    )
    assert sa_value + provision != pytest.approx(_NOMINAL * _FACTOR), "bases coincide"
