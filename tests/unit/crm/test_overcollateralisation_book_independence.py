"""
The secured amount of a property pledge does not depend on the other collateral in the book.

CRR Art. 230 divides non-financial collateral by an overcollateralisation ratio
set by its type alone (1.4 for immovable property). ``engine/crm/collateral``
builds that ratio as a literal-valued conditional on the collateral type. When
every pledge in the book takes the same branch, Polars 2 keeps the ratio as one
value and a length, and a plain ``/`` by it is computed through the reciprocal:
312,500 / 1.4 is 223,214.28571428574 and through the reciprocal it is
223,214.2857142857. A property pledge then secured one figure in an
all-property book and another as soon as the book held a receivable
(docs/architecture/pipeline-collect-barriers.md, "Polars 2").

The division uses ``engine.utils.ieee_quotient``. These tests run one F-IRB
exposure with one property pledge through collateral recognition in an
all-property book, alone, and beside a receivables pledge, and compare bits.

References:
    CRR Art. 230 Table 5: overcollateralisation of non-financial collateral
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest
from tests.fixtures.resolved_bundle import make_classified_bundle
from tests.unit.crm._crm_bundles import empty_counterparty_lookup, with_ancestor_facilities

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import ApproachType, PermissionMode
from rwa_calc.engine.crm.processor import CRMProcessor

if TYPE_CHECKING:
    from polars._typing import PolarsDataType

_SUBJECT = "SUBJECT_LOAN"
_PLEDGE = 312_500.0
_SECURED = 312_500.0 / 1.4
_SECURED_COLUMNS = ["crm_alloc_real_estate", "total_collateral_for_lgd", "lgd_post_crm"]

_COLLATERAL_SCHEMA: dict[str, PolarsDataType] = {
    "collateral_reference": pl.String,
    "beneficiary_reference": pl.String,
    "beneficiary_type": pl.String,
    "collateral_type": pl.String,
    "market_value": pl.Float64,
    "currency": pl.String,
    "issuer_cqs": pl.Int8,
    "issuer_type": pl.String,
    "residual_maturity_years": pl.Float64,
    "is_eligible_financial_collateral": pl.Boolean,
    "is_eligible_irb_collateral": pl.Boolean,
    "is_airb_model_collateral": pl.Boolean,
    "pledge_percentage": pl.Float64,
    "collateral_maturity_date": pl.Date,
}

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _exposure(reference: str) -> dict[str, object]:
    """A senior F-IRB corporate loan of 700,000 on its own obligor and facility."""
    return {
        "exposure_reference": reference,
        "counterparty_reference": f"CP_{reference}",
        "exposure_class": "corporate",
        "approach": ApproachType.FIRB.value,
        "drawn_amount": 700_000.0,
        "interest": 0.0,
        "nominal_amount": 0.0,
        "risk_type": "FR",
        "lgd": 0.45,
        "seniority": "senior",
        "parent_facility_reference": f"FAC_{reference}",
        "currency": "GBP",
        "maturity_date": None,
    }


def _pledge(reference: str, loan: str, collateral_type: str, value: float) -> dict[str, object]:
    """An eligible pledge held directly against ``loan``."""
    return {
        "collateral_reference": reference,
        "beneficiary_reference": loan,
        "beneficiary_type": "loan",
        "collateral_type": collateral_type,
        "market_value": value,
        "currency": "GBP",
        "issuer_cqs": None,
        "issuer_type": None,
        "residual_maturity_years": None,
        "is_eligible_financial_collateral": False,
        "is_eligible_irb_collateral": True,
        "is_airb_model_collateral": False,
        "pledge_percentage": None,
        "collateral_maturity_date": None,
    }


def _subject_secured(other_pledge_types: list[str]) -> dict[str, str]:
    """The subject loan's secured figures as bit patterns.

    The subject holds one property pledge of 312,500. A second loan holds one
    pledge of each type in ``other_pledge_types``.
    """
    exposures = [_exposure(_SUBJECT), _exposure("OTHER_LOAN")]
    collateral = [_pledge("SUBJECT_PROPERTY", _SUBJECT, "real_estate", _PLEDGE)] + [
        _pledge(f"OTHER_{index}", "OTHER_LOAN", collateral_type, 100_000.0)
        for index, collateral_type in enumerate(other_pledge_types)
    ]
    bundle = make_classified_bundle(
        all_exposures=with_ancestor_facilities(pl.LazyFrame(exposures)),
        equity_exposures=None,
        counterparty_lookup=empty_counterparty_lookup(),
        collateral=pl.LazyFrame(collateral, schema=_COLLATERAL_SCHEMA),
        guarantees=None,
        provisions=None,
    )
    config = CalculationConfig.crr(
        reporting_date=date(2024, 12, 31), permission_mode=PermissionMode.IRB
    )

    book = CRMProcessor().get_crm_unified_bundle(bundle, config).exposures.collect()

    subject = book.filter(pl.col("exposure_reference") == _SUBJECT)
    return {column: subject[column][0].hex() for column in _SECURED_COLUMNS}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_an_all_property_book_secures_the_quotient_rounded_once() -> None:
    """Two property pledges: every row of the ratio takes the property branch."""
    secured = _subject_secured(other_pledge_types=["real_estate"])

    assert secured["crm_alloc_real_estate"] == _SECURED.hex()
    assert _SECURED != _PLEDGE * (1.0 / 1.4), "312,500 / 1.4 no longer discriminates"


@pytest.mark.parametrize(
    "other_pledge_types",
    [[], ["receivables"], ["real_estate", "receivables"]],
    ids=["alone", "beside-receivables", "beside-property-and-receivables"],
)
def test_the_secured_amount_does_not_depend_on_the_other_pledges(
    other_pledge_types: list[str],
) -> None:
    all_property = _subject_secured(other_pledge_types=["real_estate"])

    other_book = _subject_secured(other_pledge_types=other_pledge_types)

    assert other_book == all_property
