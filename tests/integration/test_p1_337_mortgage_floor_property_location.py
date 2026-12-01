"""
Integration tests: the property location reaches the Art. 154(4A)(b) floor (P1.337).

Pipeline position:
    Loader -> HierarchyResolver -> Classifier -> CRMProcessor -> RealEstateSplitter
        -> IRBCalculator (apply_post_model_adjustments) -> Aggregator

Why a pipeline test: the oracle (ORC-142) drives ``IRBCalculator.calculate_branch``
directly and BYPASSES the hierarchy, classifier and CRM stages - so it cannot show
that a ``property_country_code`` supplied on a collateral row survives four edge
seals to the IRB gate. An undeclared column is stripped silently at any one of them,
which would leave the gate reading its conservative default forever. This file runs
the production orchestrator end to end.

Rule text (verbatim, ``ps126app1.pdf`` Art. 154(4A)(b)): "any amount needed to ensure
that risk-weighted exposure amounts for non-defaulted exposures which are retail
exposures secured by UK residential immovable property are greater than or equal to
10% of the exposure value for such exposures (following application of any post
model adjustments calculated under point (b) of Article 146(3))".

Hand calculation (every leg identical but for where the property is): A-IRB retail
mortgage, EAD 250,000, PD 1%, own LGD 5% (the Art. 164(4) retail-RRE input floor, so
non-binding), Art. 154(3) R = 0.15, no scaling factor under Basel 3.1 ->
RW = 0.06266547285 (the ORC-100 / ORC-142 oracle figure), modelled RWEA =
15,666.37. Floor = 10% x 250,000 = 25,000.00, so the add-on where the floor applies
is 25,000.00 - 15,666.37 = 9,333.63, and 0.00 where it does not.

UK CRR has no paragraph 4A (the CRR pack disables ``post_model_adjustments``), so
under CRR every leg's add-on is 0.00 whatever the location.

References:
- PS1/26 Art. 154(3), 154(4A)(b), 164(4)
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.irb_test_helpers import create_full_irb_model_permissions
from tests.fixtures.raw_bundle import make_raw_bundle

#: Must match ``create_full_irb_model_permissions``.
_MODEL_ID = "TEST_FULL_IRB"
_EAD = 250_000.0
_PD = 0.01
_LGD = 0.05
#: PS1/26 Art. 154(1)(b) with R = 0.15 at PD 1%, LGD 5% (ORC-100 / ORC-142).
_RW_MODELLED = 0.06266547284671632
_RWEA_MODELLED = _RW_MODELLED * _EAD
_FLOOR_ADD_ON = 0.10 * _EAD - _RWEA_MODELLED

#: leg -> (obligor country, [property countries]). The obligor country is varied
#: AGAINST the property's on purpose: the article locates the property, and an
#: obligor-country proxy would get the first and last legs wrong in opposite ways.
_LEGS: dict[str, tuple[str, list[str | None]]] = {
    "L_GB_OBLIGOR_US_PROPERTY": ("GB", ["US"]),
    "L_GB_OBLIGOR_FR_PROPERTY": ("GB", ["FR"]),
    "L_GB_OBLIGOR_GB_PROPERTY": ("GB", ["GB"]),
    "L_US_AND_GB_PROPERTY": ("GB", ["US", "GB"]),
    "L_UNLOCATED_PROPERTY": ("GB", [None]),
    "L_US_OBLIGOR_GB_PROPERTY": ("US", ["GB"]),
    # Review round 3, F1: correctly shaped codes that name no place - the ISO
    # 3166-1 user-assigned ranges (AA, QM-QZ, XA-XZ, ZZ; CLDR "ZZ" = Unknown
    # Region) and the common "XX" placeholder. Each is an unknown location.
    "L_ZZ_PROPERTY": ("GB", ["ZZ"]),
    "L_XX_PROPERTY": ("GB", ["XX"]),
    "L_AA_PROPERTY": ("GB", ["AA"]),
    "L_QZ_PROPERTY": ("GB", ["QZ"]),
    "L_ZZ_AND_US_PROPERTY": ("GB", ["ZZ", "US"]),
}

#: Basel 3.1: only the first leg is out of scope of limb (b).
_B31_ADD_ON: dict[str, float] = {
    "L_GB_OBLIGOR_US_PROPERTY": 0.0,
    "L_GB_OBLIGOR_FR_PROPERTY": 0.0,
    "L_GB_OBLIGOR_GB_PROPERTY": _FLOOR_ADD_ON,
    "L_US_AND_GB_PROPERTY": _FLOOR_ADD_ON,
    "L_UNLOCATED_PROPERTY": _FLOOR_ADD_ON,
    "L_US_OBLIGOR_GB_PROPERTY": _FLOOR_ADD_ON,
    "L_ZZ_PROPERTY": _FLOOR_ADD_ON,
    "L_XX_PROPERTY": _FLOOR_ADD_ON,
    "L_AA_PROPERTY": _FLOOR_ADD_ON,
    "L_QZ_PROPERTY": _FLOOR_ADD_ON,
    "L_ZZ_AND_US_PROPERTY": _FLOOR_ADD_ON,
}


def _bundle(pd: float = _PD) -> Any:
    counterparties = []
    loans = []
    ratings = []
    collateral = []
    for leg, (obligor_country, property_countries) in _LEGS.items():
        cp = f"CP_{leg}"
        counterparties.append(
            {
                "counterparty_reference": cp,
                "counterparty_name": cp,
                "entity_type": "individual",
                "country_code": obligor_country,
                "default_status": False,
                "is_natural_person": True,
                "is_managed_as_retail": True,
            }
        )
        loans.append(
            {
                "loan_reference": leg,
                "product_type": "mortgage",
                "book_code": "B",
                "counterparty_reference": cp,
                "value_date": date(2024, 1, 1),
                "maturity_date": date(2045, 1, 1),
                "currency": "GBP",
                "drawn_amount": _EAD,
                "interest": 0.0,
                "seniority": "senior",
                "lgd": _LGD,
                "has_sufficient_collateral_data": True,
            }
        )
        ratings.append(
            {
                "rating_reference": f"RTG_{leg}",
                "counterparty_reference": cp,
                "rating_type": "internal",
                "pd": pd,
                "model_id": _MODEL_ID,
                "rating_date": date(2024, 1, 1),
            }
        )
        for index, country in enumerate(property_countries):
            collateral.append(
                {
                    "collateral_reference": f"P{index}_{leg}",
                    "collateral_type": "real_estate",
                    "currency": "GBP",
                    "is_eligible_irb_collateral": True,
                    "market_value": _EAD / 0.60 / len(property_countries),
                    "property_ltv": 0.60,
                    "property_type": "residential",
                    "property_country_code": country,
                    "beneficiary_type": "loan",
                    "beneficiary_reference": leg,
                }
            )
    return make_raw_bundle(
        counterparties=_frame(counterparties),
        loans=_frame(loans),
        ratings=_frame(ratings),
        collateral=_frame(collateral),
        model_permissions=create_full_irb_model_permissions(),
        facility_mappings=pl.DataFrame(
            schema={
                "parent_facility_reference": pl.String,
                "child_reference": pl.String,
                "child_type": pl.String,
            }
        ),
    )


def _frame(rows: list[dict[str, Any]]) -> pl.DataFrame:
    keys: list[str] = []
    for row in rows:
        keys.extend(k for k in row if k not in keys)
    return pl.DataFrame({k: [row.get(k) for row in rows] for k in keys}, strict=False)


def _run(regime: str, pd: float = _PD) -> dict[str, dict[str, Any]]:
    if regime == "b31":
        config = CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 1),
            permission_mode=PermissionMode.IRB,
            enforce_retail_granularity=False,
        )
    else:
        config = CalculationConfig.crr(
            reporting_date=date(2026, 6, 30), permission_mode=PermissionMode.IRB
        )
    results = PipelineOrchestrator().run_with_data(_bundle(pd), config).results.collect()
    return {row["exposure_reference"]: row for row in results.to_dicts()}


@pytest.fixture(scope="module")
def b31() -> dict[str, dict[str, Any]]:
    return _run("b31")


@pytest.fixture(scope="module")
def crr() -> dict[str, dict[str, Any]]:
    return _run("crr")


class TestBasel31FloorReadsThePropertyLocation:
    """PS1/26 Art. 154(4A)(b) through the production orchestrator."""

    def test_every_leg_is_a_non_defaulted_airb_retail_mortgage_below_the_floor(
        self, b31: dict[str, dict[str, Any]]
    ) -> None:
        """Adequacy: each leg is in scope of the floor on every limb but location.

        If any leg routed SA, defaulted, left the retail_mortgage class or modelled
        above 10%, its add-on would be zero for a reason other than its location.
        """
        # Arrange / Act / Assert
        assert set(b31) == set(_LEGS), f"one ledger row per leg: {sorted(b31)}"
        for leg, row in b31.items():
            assert row["approach_applied"] == "advanced_irb", leg
            assert row["exposure_class"] == "retail_mortgage", leg
            assert row["is_defaulted"] is False, leg
            assert row["rwa_pre_adjustments"] == pytest.approx(_RWEA_MODELLED, rel=1e-6), leg

    @pytest.mark.parametrize("leg", list(_B31_ADD_ON))
    def test_floor_add_on_per_leg(self, leg: str, b31: dict[str, dict[str, Any]]) -> None:
        """Only the leg secured solely by non-UK residential property loses the floor.

        Pre-fix every leg took 9,333.63: the location never reached the gate. In
        review round 3 (F1) the placeholder-code legs (ZZ, XX, AA, QZ, ZZ + US) took
        0.00: a correctly shaped code that names no place was read as non-UK.
        """
        # Arrange / Act
        row = b31[leg]

        # Assert
        assert pytest.approx(9_333.63, abs=0.01) == _FLOOR_ADD_ON
        assert row["mortgage_rw_floor_adjustment"] == pytest.approx(
            _B31_ADD_ON[leg], rel=1e-6, abs=1e-6
        )


class TestCrrHasNoMortgageFloor:
    """UK CRR Art. 154 has no paragraph 4A: zero add-on wherever the property is."""

    @pytest.mark.parametrize("leg", list(_LEGS))
    def test_crr_floor_add_on_is_zero(self, leg: str, crr: dict[str, dict[str, Any]]) -> None:
        # Arrange / Act
        row = crr[leg]

        # Assert
        assert row["approach_applied"] == "advanced_irb", leg
        assert row["mortgage_rw_floor_adjustment"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Every route by which the CRM attaches real estate keeps the floor on
# ---------------------------------------------------------------------------
#
# Each leg below is ALSO secured, directly, by a residential property positively
# located in the US, and by a UK residential property that reaches it by a route
# OTHER than a ``real_estate`` row's own beneficiary at loan / immediate parent
# facility / counterparty level. The CRM counts that second property as security
# (its ``collateral_re_market_value`` includes it), so the leg IS "secured by UK
# residential immovable property" and the full 9,333.63 add-on is due. A carrier
# that reads a narrower population than the CRM releases the floor here.
#
# The legs are A-IRB retail mortgages at the same EAD, PD and LGD as the legs
# above, so the same hand calculation applies.

#: One direct US residential property per leg, worth EAD / 0.60 (LTV 60%).
_US_PROPERTY_VALUE = _EAD / 0.60

#: leg (loan reference) -> B31 add-on. The control is secured by the US property
#: alone and proves the run CAN release the floor, so a 9,333.63 elsewhere is caused
#: by the second property, not by a run that never releases.
_ROUTE_B31_ADD_ON: dict[str, float] = {
    # (A) a UK property M:N-linked to this loan through ``collateral_links`` (its
    #     own beneficiary is a sibling loan, A_L1_UK_OWNER)
    "A_L2_LINKED_UK": _FLOOR_ADD_ON,
    # (B) a UK property supplied as ``collateral_type`` "rre", an alias the CRM
    #     counts as real estate (``REAL_ESTATE_COLLATERAL_TYPES``)
    "B_L1_RRE_ALIAS_UK": _FLOOR_ADD_ON,
    # (C) a UK property pledged to the GRANDPARENT facility C_F1 (C_F1 -> C_F2 ->
    #     loan); the CRM cascades facility collateral over every ancestor
    "C_L1_GRANDPARENT_UK": _FLOOR_ADD_ON,
    # (D) a residential property described only on the loan row (``property_type``,
    #     no location, no collateral row), beside a counterparty-level US pledge
    "D_L1_LOAN_ROW_PROPERTY": _FLOOR_ADD_ON,
    # (E) review round 3, F2: the same, but the loan row carries only an ``ltv``
    #     (no ``property_type``) - property data the classifier reads as evidence of
    #     property security (``classify/re_evidence.py``), so unlocated property
    "E_L1_LOAN_ROW_LTV": _FLOOR_ADD_ON,
    # (F) an LTV-only loan row with a US property pledged to the loan ITSELF: the
    #     two are read as one property (as for a typed loan row), which is located
    "F_L1_LOAN_ROW_LTV_DIRECT_US": 0.0,
    # control: the US property alone
    "R_L1_US_ONLY": 0.0,
}

#: Legs whose second property the CRM itself counts: their CRM real-estate value
#: must exceed the US property's alone (the test's premise, asserted below).
_CRM_COUNTED_LEGS = ("A_L2_LINKED_UK", "B_L1_RRE_ALIAS_UK", "C_L1_GRANDPARENT_UK")


def _routes_bundle() -> Any:
    """Five CRM-routed shapes plus two release controls, one counterparty each."""
    counterparties = []
    ratings = []
    for cp in ("CP_A", "CP_B", "CP_C", "CP_D", "CP_E", "CP_F", "CP_R"):
        counterparties.append(
            {
                "counterparty_reference": cp,
                "counterparty_name": cp,
                "entity_type": "individual",
                "country_code": "GB",
                "default_status": False,
                "is_natural_person": True,
                "is_managed_as_retail": True,
            }
        )
        ratings.append(
            {
                "rating_reference": f"RTG_{cp}",
                "counterparty_reference": cp,
                "rating_type": "internal",
                "pd": _PD,
                "model_id": _MODEL_ID,
                "rating_date": date(2024, 1, 1),
            }
        )
    loans = [
        _route_loan("A_L1_UK_OWNER", "CP_A"),
        _route_loan("A_L2_LINKED_UK", "CP_A"),
        _route_loan("B_L1_RRE_ALIAS_UK", "CP_B"),
        _route_loan("C_L1_GRANDPARENT_UK", "CP_C"),
        _route_loan("D_L1_LOAN_ROW_PROPERTY", "CP_D", property_type="residential"),
        _route_loan("E_L1_LOAN_ROW_LTV", "CP_E", ltv=0.60),
        _route_loan("F_L1_LOAN_ROW_LTV_DIRECT_US", "CP_F", ltv=0.60),
        _route_loan("R_L1_US_ONLY", "CP_R"),
    ]
    collateral = [
        _route_property("A_UK", "GB", "loan", "A_L1_UK_OWNER"),
        _route_property("A_US", "US", "loan", "A_L2_LINKED_UK"),
        _route_property("B_UK", "GB", "loan", "B_L1_RRE_ALIAS_UK", collateral_type="rre"),
        _route_property("B_US", "US", "loan", "B_L1_RRE_ALIAS_UK"),
        _route_property("C_UK", "GB", "facility", "C_F1"),
        _route_property("C_US", "US", "loan", "C_L1_GRANDPARENT_UK"),
        _route_property("D_US", "US", "counterparty", "CP_D"),
        _route_property("E_US", "US", "counterparty", "CP_E"),
        _route_property("F_US", "US", "loan", "F_L1_LOAN_ROW_LTV_DIRECT_US"),
        _route_property("R_US", "US", "loan", "R_L1_US_ONLY"),
    ]
    links = [
        {
            "collateral_reference": "A_UK",
            "beneficiary_type": "loan",
            "beneficiary_reference": "A_L1_UK_OWNER",
        },
        {
            "collateral_reference": "A_UK",
            "beneficiary_type": "loan",
            "beneficiary_reference": "A_L2_LINKED_UK",
        },
    ]
    facilities = [_route_facility("C_F1", "CP_C"), _route_facility("C_F2", "CP_C")]
    mappings = [
        {"parent_facility_reference": "C_F1", "child_reference": "C_F2", "child_type": "facility"},
        {
            "parent_facility_reference": "C_F2",
            "child_reference": "C_L1_GRANDPARENT_UK",
            "child_type": "loan",
        },
    ]
    return make_raw_bundle(
        counterparties=_frame(counterparties),
        loans=_frame(loans),
        facilities=_frame(facilities),
        facility_mappings=_frame(mappings),
        ratings=_frame(ratings),
        collateral=_frame(collateral),
        collateral_links=_frame(links),
        model_permissions=create_full_irb_model_permissions(),
    )


def _route_loan(
    ref: str, cp: str, *, property_type: str | None = None, ltv: float | None = None
) -> dict[str, Any]:
    return {
        "loan_reference": ref,
        "product_type": "mortgage",
        "book_code": "B",
        "counterparty_reference": cp,
        "value_date": date(2024, 1, 1),
        "maturity_date": date(2045, 1, 1),
        "currency": "GBP",
        "drawn_amount": _EAD,
        "interest": 0.0,
        "seniority": "senior",
        "lgd": _LGD,
        "has_sufficient_collateral_data": True,
        "property_type": property_type,
        "ltv": ltv,
    }


def _route_property(
    ref: str,
    country: str,
    level: str,
    beneficiary: str,
    *,
    collateral_type: str = "real_estate",
) -> dict[str, Any]:
    return {
        "collateral_reference": ref,
        "collateral_type": collateral_type,
        "currency": "GBP",
        "is_eligible_irb_collateral": True,
        "market_value": _US_PROPERTY_VALUE,
        "property_ltv": 0.60,
        "property_type": "residential",
        "property_country_code": country,
        "beneficiary_type": level,
        "beneficiary_reference": beneficiary,
    }


def _route_facility(ref: str, cp: str) -> dict[str, Any]:
    # Limit = the one drawn loan's balance, so neither facility emits a headroom row.
    return {
        "facility_reference": ref,
        "product_type": "mortgage",
        "book_code": "B",
        "counterparty_reference": cp,
        "value_date": date(2024, 1, 1),
        "maturity_date": date(2045, 1, 1),
        "currency": "GBP",
        "limit": _EAD,
        "committed": True,
        "seniority": "senior",
        "risk_type": "MR",
    }


def _run_routes(regime: str) -> dict[str, dict[str, Any]]:
    if regime == "b31":
        config = CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 1),
            permission_mode=PermissionMode.IRB,
            enforce_retail_granularity=False,
        )
    else:
        config = CalculationConfig.crr(
            reporting_date=date(2026, 6, 30), permission_mode=PermissionMode.IRB
        )
    results = PipelineOrchestrator().run_with_data(_routes_bundle(), config).results.collect()
    return {row["exposure_reference"]: row for row in results.to_dicts()}


@pytest.fixture(scope="module")
def b31_routes() -> dict[str, dict[str, Any]]:
    return _run_routes("b31")


@pytest.fixture(scope="module")
def crr_routes() -> dict[str, dict[str, Any]]:
    return _run_routes("crr")


class TestEveryCrmSecurityRouteKeepsTheFloor:
    """A UK property reaching the exposure by ANY CRM route keeps limb (b) in scope."""

    def test_route_legs_are_in_scope_on_every_limb_but_location(
        self, b31_routes: dict[str, dict[str, Any]]
    ) -> None:
        """Adequacy: each leg is a non-defaulted A-IRB retail mortgage below 10% RW."""
        # Arrange / Act / Assert
        for leg in _ROUTE_B31_ADD_ON:
            row = b31_routes[leg]
            assert row["approach_applied"] == "advanced_irb", leg
            assert row["exposure_class"] == "retail_mortgage", leg
            assert row["is_defaulted"] is False, leg
            assert row["rwa_pre_adjustments"] == pytest.approx(_RWEA_MODELLED, rel=1e-6), leg

    @pytest.mark.parametrize("leg", _CRM_COUNTED_LEGS)
    def test_the_crm_counts_the_uk_property_as_security(
        self, leg: str, b31_routes: dict[str, dict[str, Any]]
    ) -> None:
        """Premise: the CRM attaches the UK property to the leg, beyond the US one."""
        # Arrange / Act
        crm_re_value = b31_routes[leg]["collateral_re_market_value"]

        # Assert
        assert crm_re_value > _US_PROPERTY_VALUE + 1.0, (leg, crm_re_value)

    @pytest.mark.parametrize("leg", list(_ROUTE_B31_ADD_ON))
    def test_floor_add_on_per_route(self, leg: str, b31_routes: dict[str, dict[str, Any]]) -> None:
        """9,333.63 wherever a UK or unlocated residential property secures the leg.

        Review F1 (2026-11-24): the carrier read only the property-coverage path, so
        legs A to D took 0.00 although a UK property secured each of them. Review
        round 3, F2: leg E took 0.00 because a loan-row ``ltv`` without a
        ``property_type`` was not read as a (unlocated) property.
        """
        # Arrange / Act
        row = b31_routes[leg]

        # Assert
        assert row["mortgage_rw_floor_adjustment"] == pytest.approx(
            _ROUTE_B31_ADD_ON[leg], rel=1e-6, abs=1e-6
        )

    @pytest.mark.parametrize("leg", list(_ROUTE_B31_ADD_ON))
    def test_crr_route_add_on_is_zero(
        self, leg: str, crr_routes: dict[str, dict[str, Any]]
    ) -> None:
        # Arrange / Act
        row = crr_routes[leg]

        # Assert
        assert row["approach_applied"] == "advanced_irb", leg
        assert row["mortgage_rw_floor_adjustment"] == pytest.approx(0.0)


@pytest.mark.parametrize(
    ("regime", "uk_pd", "non_uk_pd"), [("b31", 0.001, 0.0005), ("crr", 0.0003, 0.0003)]
)
def test_low_pd_follows_the_security_country(regime: str, uk_pd: float, non_uk_pd: float) -> None:
    # Art. 163(1)(b)/(c) distinguishes the location of the residential security.
    rows = _run(regime, pd=0.0002)
    domestic = rows["L_GB_OBLIGOR_GB_PROPERTY"]
    overseas = rows["L_GB_OBLIGOR_FR_PROPERTY"]
    for leg, floor in [(domestic, uk_pd), (overseas, non_uk_pd)]:
        assert leg["pd_floored"] == pytest.approx(floor)
        assert leg["expected_loss"] == pytest.approx(floor * leg["lgd_floored"] * leg["ead_final"])
    if regime == "b31":
        assert overseas["rwa_pre_adjustments"] < domestic["rwa_pre_adjustments"]
        assert rows["L_US_AND_GB_PROPERTY"]["pd_floored"] == pytest.approx(uk_pd)
