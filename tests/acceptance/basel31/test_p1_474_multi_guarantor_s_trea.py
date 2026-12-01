"""P1.474 x P1.458: the S-TREA leg of a multi-guarantor IRB loan with a provision.

Pipeline position:
    RawDataBundle -> PipelineOrchestrator (Basel 3.1, PermissionMode.IRB)
        -> CRM stage (``engine/crm/sa_equivalent.py``: ``ead_sa_equivalent``)
        -> SACalculator.calculate_unified (``sa_rwa``) -> output floor

Two corrections meet on one IRB leg's ``sa_rwa``, and each would go unseen without
the other on a book where they coincide:

- P1.474 (PS1/26 Art. 92(3A)(b)(ii) with Art. 111(1)(a)): S-TREA prices the leg on
  its SA exposure value, net of specific credit risk adjustments, never its IRB
  ``ead_final`` (gross under Art. 166A(2)).
- P1.458 (Art. 235(1) on the whole exposure, Art. 193(1)): where one guarantor is
  declined by the SA benefit test and another has spare cover, the SA pass leaves
  an IRB leg's carriers alone and carries the SA-side redistribution factor
  (``UNAPPLIED_REDISTRIBUTION_SCALE``) to its SA-equivalent instead.

So ``sa_rwa = ead_sa_equivalent x factor x SA risk weight`` on each leg.

The book: one F-IRB corporate loan (internal PD 1.5%, SA-unrated 100%, PS1/26 Art.
122(2)), drawn 1,000,000 with a 100,000 specific provision, guaranteed by ``CP_GA``
(corporate CQS 2, 50% under Art. 122 Table 6) for 500,000 and by ``CP_GB`` (unrated
corporate, no Art. 201 eligibility: always declined) for 1,000,000.

Hand calculation:

- The guarantee split divides the loan on its IRB basis, 1,000,000 (cover 1.5m >
  E, so 2/3 of each amount): A leg 333,333.33, B leg 666,666.67. The Art. 111
  stocks split with it: A 900,000 / 3 = 300,000, B 600,000.
- SA-side redistribution, sized on those IRB legs: A's spare cover 500,000 -
  333,333.33 = 166,666.67 absorbs that much of B's declined share, so A's factor is
  500,000 / 333,333.33 = 1.5 and B's is 1 - 166,666.67 / 666,666.67 = 0.75.
- S-TREA legs: A 300,000 x 1.5 = 450,000 at 50% = 225,000; B 600,000 x 0.75 =
  450,000 at 100% = 450,000. ``sa_rwa`` 675,000.

Either factor dropped gives 750,000: without the redistribution factor, 300,000 x
50% + 600,000 x 100%; on the IRB ``ead_final`` instead of the Art. 111 value,
500,000 x 50% + 500,000 x 100% (the P1.458 figure on the unprovisioned loan).

Known residual, measured and conservative: an SA-only run of the same book sizes
the split and the redistribution on the provision-net exposure (A 300,000 + spare
200,000 = 500,000; B 400,000) and gives 650,000. The IRB run's 675,000 is higher
because the factor comes from the IRB basis, gross of the provision; see "Known
residuals" in ``docs/specifications/basel31/output-floor.md``.

References:
- PRA PS1/26 Art. 92(3A)(b)(ii) (ps126app1.pdf p.15); Art. 111(1)(a) (p.29)
- PRA PS1/26 Art. 166A(2); Art. 235(1); CRM (CRR) Part Art. 193(1) / (2A)
- PRA PS1/26 Art. 122(2), Table 6
"""

from __future__ import annotations

from datetime import date
from functools import cache

import polars as pl
import pytest

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COUNTERPARTY_SCHEMA,
    GUARANTEE_SCHEMA,
    LOAN_SCHEMA,
    MODEL_PERMISSIONS_SCHEMA,
    PROVISION_SCHEMA,
    RATINGS_SCHEMA,
)
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import make_raw_bundle

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_REPORTING_DATE = date(2027, 6, 30)
_VALUE_DATE = date(2027, 1, 1)
_MATURITY_DATE = date(2030, 1, 1)
_MODEL_ID = "P1474_MG_FIRB"

_LOAN = "P1474_MG_LOAN"
_BORROWER = "P1474_MG_IRB"
_GUARANTOR_A = "P1474_MG_GA"
_GUARANTOR_B = "P1474_MG_GB"

_DRAWN = 1_000_000.0
_PROVISION = 100_000.0
_COVER_A = 500_000.0
_COVER_B = 1_000_000.0

#: SA weights: the guarantor's Art. 122 Table 6 CQS 2 50%; the unrated obligor's 100%.
_RW_A = 0.50
_RW_OBLIGOR = 1.00

#: The IRB split (cover 1.5m on a 1,000,000 basis -> 2/3 of each amount).
_IRB_LEG_A = _COVER_A * _DRAWN / (_COVER_A + _COVER_B)
_IRB_LEG_B = _COVER_B * _DRAWN / (_COVER_A + _COVER_B)
#: The Art. 111 value split with it.
_SA_LEG_A = (_DRAWN - _PROVISION) * _IRB_LEG_A / _DRAWN
_SA_LEG_B = (_DRAWN - _PROVISION) * _IRB_LEG_B / _DRAWN
#: The SA-side redistribution factors, sized on the IRB legs.
_FACTOR_A = _COVER_A / _IRB_LEG_A
_FACTOR_B = 1.0 - (_COVER_A - _IRB_LEG_A) / _IRB_LEG_B

_EXPECTED_SA_RWA = _SA_LEG_A * _FACTOR_A * _RW_A + _SA_LEG_B * _FACTOR_B * _RW_OBLIGOR
#: Each factor dropped in turn.
_WITHOUT_FACTOR = _SA_LEG_A * _RW_A + _SA_LEG_B * _RW_OBLIGOR
_ON_IRB_EAD = _IRB_LEG_A * _FACTOR_A * _RW_A + _IRB_LEG_B * _FACTOR_B * _RW_OBLIGOR
#: The SA-only run of the same book (measured; see the module docstring).
_SA_ONLY_S_TREA = 650_000.0


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_the_hand_calculation_separates_both_corrections() -> None:
    """Adequacy: the expected figure differs from each single-factor reading."""
    # Assert
    assert pytest.approx((675_000.0, 750_000.0, 750_000.0)) == (
        _EXPECTED_SA_RWA,
        _WITHOUT_FACTOR,
        _ON_IRB_EAD,
    )


def test_each_irb_leg_has_a_redistribution_factor_and_a_distinct_sa_basis() -> None:
    """Adequacy: both guarantee legs are IRB with a gross ``ead_final`` (1,000,000 in
    all), and their SA basis after the factor is 450,000 each (A 300,000 x 1.5, B
    600,000 x 0.75), 900,000 in all."""
    # Act
    legs = _legs(_run(irb_permission=True))

    # Assert
    assert legs["approach_applied"].unique().to_list() == ["foundation_irb"]
    assert legs["ead_final"].sum() == pytest.approx(_DRAWN)
    assert legs["ead_sa_equivalent"].to_list() == pytest.approx(
        [_SA_LEG_A * _FACTOR_A, _SA_LEG_B * _FACTOR_B]
    )


def test_s_trea_takes_the_art_111_value_and_the_redistribution_factor() -> None:
    """``sa_rwa`` = ead_sa_equivalent x factor x SA RW, summed over the legs: 675,000."""
    # Act
    legs = _legs(_run(irb_permission=True))

    # Assert
    assert legs["sa_rwa"].sum() == pytest.approx(_EXPECTED_SA_RWA, rel=1e-9)


def test_the_sa_only_run_is_the_measured_residual_below_it() -> None:
    """The as-if-no-IRB run sizes the redistribution on the provision-net exposure:
    650,000, 25,000 below the IRB run's S-TREA leg (conservative residual)."""
    # Act
    legs = _legs(_run(irb_permission=False))

    # Assert
    assert legs["approach_applied"].unique().to_list() == ["standardised"]
    assert legs["sa_rwa"].sum() == pytest.approx(_SA_ONLY_S_TREA, rel=1e-9)


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


@cache
def _run(*, irb_permission: bool) -> pl.DataFrame:
    """The book through Basel 3.1, with the F-IRB permission or as an SA-only firm."""
    config = CalculationConfig.basel_3_1(
        reporting_date=_REPORTING_DATE,
        permission_mode=PermissionMode.IRB if irb_permission else PermissionMode.STANDARDISED,
    )
    result = PipelineOrchestrator().run_with_data(_bundle(irb_permission=irb_permission), config)
    return result.results.collect()


def _legs(results: pl.DataFrame) -> pl.DataFrame:
    """The A and B guarantee legs, in that order; the split's remainder is empty."""
    rows = results.filter(pl.col("parent_exposure_reference") == _LOAN)
    remainder = rows.filter(pl.col("guarantor_reference").is_null())
    assert remainder["ead_final"].sum() == 0.0, "cover exceeds E: the remainder must be empty"
    legs = rows.filter(pl.col("guarantor_reference").is_not_null()).sort("guarantor_reference")
    assert legs["guarantor_reference"].to_list() == [_GUARANTOR_A, _GUARANTOR_B]
    return legs


def _bundle(*, irb_permission: bool) -> RawDataBundle:
    counterparties = [
        {
            "counterparty_reference": ref,
            "counterparty_name": ref,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 600_000_000.0,
            "total_assets": 500_000_000.0,
            "default_status": False,
            "apply_fi_scalar": False,
        }
        for ref in (_BORROWER, _GUARANTOR_A, _GUARANTOR_B)
    ]
    ratings = [
        {
            "rating_reference": f"RTG_{_BORROWER}",
            "counterparty_reference": _BORROWER,
            "rating_type": "internal",
            "rating_agency": "internal",
            "rating_value": "4B",
            "pd": 0.015,
            "rating_date": date(2027, 1, 2),
            "is_solicited": False,
            "model_id": _MODEL_ID,
        },
        {
            "rating_reference": f"RTG_{_GUARANTOR_A}",
            "counterparty_reference": _GUARANTOR_A,
            "rating_type": "external",
            "rating_agency": "S&P",
            "rating_value": "A",
            "cqs": 2,
            "rating_date": date(2027, 1, 2),
            "is_solicited": True,
        },
    ]
    loans = [
        {
            "loan_reference": _LOAN,
            "counterparty_reference": _BORROWER,
            "currency": "GBP",
            "value_date": _VALUE_DATE,
            "maturity_date": _MATURITY_DATE,
            "drawn_amount": _DRAWN,
            "interest": 0.0,
            "seniority": "senior",
        }
    ]
    guarantees = [
        {
            "guarantee_reference": f"GTE_{guarantor}",
            "guarantee_type": "corporate_guarantee",
            "guarantor": guarantor,
            "currency": "GBP",
            "maturity_date": _MATURITY_DATE,
            "amount_covered": amount,
            "beneficiary_type": "loan",
            "beneficiary_reference": _LOAN,
        }
        for guarantor, amount in ((_GUARANTOR_A, _COVER_A), (_GUARANTOR_B, _COVER_B))
    ]
    provisions = [
        {
            "provision_reference": f"PRV_{_LOAN}",
            "provision_type": "scra",
            "ifrs9_stage": 2,
            "currency": "GBP",
            "amount": _PROVISION,
            "as_of_date": _REPORTING_DATE,
            "beneficiary_type": "loan",
            "beneficiary_reference": _LOAN,
        }
    ]
    model_permissions = [
        {"model_id": _MODEL_ID, "exposure_class": "corporate", "approach": "foundation_irb"}
    ]
    return make_raw_bundle(
        counterparties=pl.DataFrame(counterparties, schema=dtypes_of(COUNTERPARTY_SCHEMA)),
        ratings=pl.DataFrame(ratings, schema=dtypes_of(RATINGS_SCHEMA)),
        loans=pl.DataFrame(loans, schema=dtypes_of(LOAN_SCHEMA)),
        guarantees=pl.DataFrame(guarantees, schema=dtypes_of(GUARANTEE_SCHEMA)),
        provisions=pl.DataFrame(provisions, schema=dtypes_of(PROVISION_SCHEMA)),
        model_permissions=(
            pl.DataFrame(model_permissions, schema=dtypes_of(MODEL_PERMISSIONS_SCHEMA))
            if irb_permission
            else None
        ),
    )
