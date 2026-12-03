"""
P1.384 — a natural person is not an eligible provider of unfunded credit protection.

Pipeline position:
    ClassifiedExposuresBundle -> CRMProcessor.get_crm_unified_bundle
        -> apply_guarantees -> assign_guarantor_approach (Art. 201 gate)
        -> record_ineligible_guarantors (CRM013)

Why this exists: the P1.227 Art. 201 gate covered CORPORATE guarantors only and
let every other guarantor class through. A natural person (entity_type
``individual`` / ``natural_person`` / ``retail`` -> guarantor class
``retail_other``) is in no limb of the Art. 201 list in either regime. On an
F-IRB beneficiary whose guarantor carries an internal PD the engine applied
parameter substitution at the person's retail PD, so capital fell (registered
portfolio crm-substitution, leg S2). On SA and slotting beneficiaries the same
guarantee was declined only because the SA guarantor-RW builder has no retail
branch, silently and without a CRM013. P1.227 probed the natural person on an SA
beneficiary only (its G5) and generalised from there.

What is pinned, per regime x natural-person alias x beneficiary approach (SA,
slotting, F-IRB):
- the guaranteed leg exists (adequacy - without it every assertion is vacuous);
- ``guarantor_approach`` is ``""`` - in particular NOT ``"irb"``, which is the
  half-fix that clears the class but leaves parameter substitution running;
- ``guarantor_exposure_class`` is ``""`` and the covered leg keeps the obligor's
  class;
- exactly one CRM013 names the guarantor, with the natural-person cause.

Control: under CRR an A-IRB (own-LGD) beneficiary is outside the Art. 201 list
altogether - CRR Art. 108(2) routes it to Chapter 3 (Art. 161(3), 164(2),
183), where the firm specifies the guarantor types it recognises - so its
natural-person guarantee keeps parameter substitution and raises no CRM013.

P1.394 - the Basel 3.1 A-IRB limb. PS1/26 has no Art. 108(2) route: Credit Risk
General Provisions Art. 108(1) sends all CRM through CRM Part Art. 191A, whose
Appendix 1 Part 3 tree gives an Advanced IRB exposure the Risk-Weight
Substitution Method or the Parameter Substitution Method (or the LGD Adjustment
Method, which acts only through the firm's own LGD estimate). Both substitution
methods are under Art. 194 (para A1), and Art. 194(6)(c) requires a provider on
the Art. 201 list, which names no natural person. So under Basel 3.1 the A-IRB
beneficiary is gated like every other: the leg routes to neither ``"irb"`` (the
parameter substitution route, guarantor with an internal PD) nor ``"sa"`` (the
risk-weight substitution fallback, guarantor without one) and raises CRM013. The
switch is the pack Feature ``airb_ucp_outside_art_201`` (CRR on, Basel 3.1 off).
The CRR rows of the same parametrisation keep both routes, so each regime can
fail on its own.

References:
- CRR Art. 201(1)/(2), Art. 194(5), Art. 108(1)/(2)
- PS1/26 Credit Risk Mitigation (CRR) Part Art. 201(1)/(2), Art. 194(A1)/(6)(c),
  Art. 191A(2)(c) and Appendix 1 Part 3; Credit Risk: General Provisions Art. 108(1)
"""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest
from tests.fixtures.resolved_bundle import make_classified_bundle, make_counterparty_lookup

from rwa_calc.contracts.config import CalculationConfig, IRBPermissions
from rwa_calc.contracts.errors import ERROR_INELIGIBLE_GUARANTOR, CalculationError
from rwa_calc.data.schemas import NATURAL_PERSON_ENTITY_TYPES
from rwa_calc.domain.enums import ApproachType, ExposureClass, PermissionMode
from rwa_calc.engine.crm.processor import CRMProcessor
from rwa_calc.rulebook import RulepackV0
from rwa_calc.rulebook.model import Feature

if TYPE_CHECKING:
    from rwa_calc.rulebook.resolve import ResolvedRulepack

_GUARANTOR = "GTOR_NP"
_EXPOSURE = "EXP001"
_GUARANTOR_PD = 0.02

#: The beneficiary approaches the Art. 201 list governs, with the exposure class
#: each is booked under here (slotting is its own specialised-lending class).
_GATED_APPROACHES: dict[str, str] = {
    "foundation_irb": "corporate",
    "standardised": "corporate",
    "slotting": "specialised_lending",
}


def _config(regime: str) -> CalculationConfig:
    if regime == "crr":
        return CalculationConfig.crr(
            reporting_date=date(2025, 12, 31), permission_mode=PermissionMode.IRB
        )
    return CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 1), permission_mode=PermissionMode.IRB
    )


def _run(
    config: CalculationConfig,
    approach: str,
    exposure_class: str,
    guarantor_entity_type: str,
    *,
    guarantor_pd: float | None = _GUARANTOR_PD,
    pack: ResolvedRulepack | None = None,
) -> tuple[pl.DataFrame, list[CalculationError]]:
    """One 60%-guaranteed exposure whose guarantor carries an internal PD.

    The internal PD and the firm's retail IRB permission are what route an IRB
    beneficiary's natural-person guarantor to parameter substitution. With
    ``guarantor_pd=None`` the guarantor is unrated, which routes an eligible
    guarantor of an IRB beneficiary to the risk-weight substitution fallback.
    """
    exposures = pl.LazyFrame(
        [
            {
                "exposure_reference": _EXPOSURE,
                "counterparty_reference": "BORROWER01",
                "exposure_class": exposure_class,
                "approach": approach,
                "drawn_amount": 1000.0,
                "interest": 0.0,
                "nominal_amount": 0.0,
                "risk_type": "MR",
                "lgd": 0.45,
                "seniority": "senior",
            }
        ]
    )
    guarantees = pl.LazyFrame(
        [
            {
                "beneficiary_reference": _EXPOSURE,
                "guarantor": _GUARANTOR,
                "amount_covered": 0.0,
                "percentage_covered": 0.6,
            }
        ]
    )
    counterparties = pl.LazyFrame(
        [
            {"counterparty_reference": _GUARANTOR, "entity_type": guarantor_entity_type},
            {"counterparty_reference": "BORROWER01", "entity_type": "corporate"},
        ]
    )
    ratings = pl.LazyFrame(
        [
            {
                "counterparty_reference": _GUARANTOR,
                "cqs": None,
                "pd": guarantor_pd,
                "internal_pd": guarantor_pd,
                "rating_type": "internal",
            }
        ],
        schema={
            "counterparty_reference": pl.String,
            "cqs": pl.Int8,
            "pd": pl.Float64,
            "internal_pd": pl.Float64,
            "rating_type": pl.String,
        },
    )
    bundle = make_classified_bundle(
        all_exposures=exposures,
        equity_exposures=None,
        counterparty_lookup=make_counterparty_lookup(
            counterparties=counterparties,
            parent_mappings=pl.LazyFrame(
                schema={
                    "child_counterparty_reference": pl.String,
                    "parent_counterparty_reference": pl.String,
                }
            ),
            ultimate_parent_mappings=pl.LazyFrame(
                schema={
                    "counterparty_reference": pl.String,
                    "ultimate_parent_reference": pl.String,
                    "hierarchy_depth": pl.Int32,
                }
            ),
            rating_inheritance=ratings,
        ),
        collateral=None,
        guarantees=guarantees,
        provisions=None,
    )

    result = CRMProcessor().get_crm_unified_bundle(bundle, config, pack=pack)

    leg = result.exposures.collect().filter(pl.col("guaranteed_portion") > 0)
    crm013 = [e for e in result.crm_errors if e.code == ERROR_INELIGIBLE_GUARANTOR]
    return leg, crm013


class TestNaturalPersonIsNotAnEligibleProvider:
    """Art. 201(1)/(2) name no natural person, in either regime."""

    @pytest.mark.parametrize("regime", ["crr", "b31"])
    @pytest.mark.parametrize("entity_type", NATURAL_PERSON_ENTITY_TYPES)
    @pytest.mark.parametrize("approach", list(_GATED_APPROACHES))
    def test_guarantee_is_not_recognised(
        self, regime: str, entity_type: str, approach: str
    ) -> None:
        """The leg routes nowhere, keeps the obligor's class, and names the cause."""
        exposure_class = _GATED_APPROACHES[approach]

        leg, crm013 = _run(_config(regime), approach, exposure_class, entity_type)

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == "", (
            f"{regime}/{approach}/{entity_type}: a natural person must not route to "
            f"'{leg['guarantor_approach'][0]}' - 'irb' here means parameter substitution "
            "still runs at the person's retail PD"
        )
        assert leg["guarantor_exposure_class"][0] == ""
        assert leg["post_crm_exposure_class_guaranteed"][0] == exposure_class
        assert len(crm013) == 1, [e.message for e in crm013]
        assert _GUARANTOR in crm013[0].message
        assert "natural person" in crm013[0].message
        assert crm013[0].regulatory_reference == "CRR Art. 201(1)"


class TestOwnLgdBeneficiaryUnderCrr:
    """CRR Art. 108(2): an own-LGD exposure takes CRM under Chapter 3, not Art. 201."""

    def test_airb_beneficiary_keeps_parameter_substitution(self) -> None:
        """Art. 161(3) / 164(2) / 183 - the firm specifies the guarantor types it recognises."""
        leg, crm013 = _run(_config("crr"), "advanced_irb", "corporate", "individual")

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == "irb"
        assert leg["guarantor_exposure_class"][0] == "retail_other"
        assert crm013 == []


class TestOwnLgdBeneficiaryFeature:
    """The pack switch: CRR Art. 108(2) on, PS1/26 (no Art. 108(2) route) off."""

    @pytest.mark.parametrize(("regime", "enabled"), [("crr", True), ("b31", False)])
    def test_feature_value_per_regime(self, regime: str, enabled: bool) -> None:
        """A pack typo fails here, before the routing tests below."""
        # Arrange
        pack = RulepackV0.from_config(_config(regime)).pack

        # Act / Assert
        assert pack.feature("airb_ucp_outside_art_201") is enabled


#: (regime, guarantor PD) -> the route an A-IRB beneficiary's natural-person
#: guarantee must take. CRR keeps Chapter 3 recognition (Art. 108(2)): parameter
#: substitution with a PD, the risk-weight substitution fallback without one.
#: Basel 3.1 declines both (Art. 194(6)(c) / Art. 201).
_OWN_LGD_ROUTES = [
    pytest.param("crr", _GUARANTOR_PD, "irb", id="crr-with-pd-parameter-substitution"),
    pytest.param("crr", None, "sa", id="crr-no-pd-risk-weight-substitution"),
    pytest.param("b31", _GUARANTOR_PD, "", id="b31-with-pd-declined"),
    pytest.param("b31", None, "", id="b31-no-pd-declined"),
]


class TestOwnLgdBeneficiaryPerRegime:
    """P1.394: an A-IRB beneficiary is outside Art. 201 under CRR only."""

    @pytest.mark.parametrize("entity_type", NATURAL_PERSON_ENTITY_TYPES)
    @pytest.mark.parametrize(("regime", "guarantor_pd", "route"), _OWN_LGD_ROUTES)
    def test_natural_person_route_on_an_airb_beneficiary(
        self, regime: str, guarantor_pd: float | None, route: str, entity_type: str
    ) -> None:
        """Basel 3.1 declines with CRM013 on both routes; CRR keeps both."""
        # Arrange
        config = _config(regime)

        # Act
        leg, crm013 = _run(
            config, "advanced_irb", "corporate", entity_type, guarantor_pd=guarantor_pd
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == route, (
            f"{regime}/{entity_type}/pd={guarantor_pd}: expected route {route!r}, got "
            f"{leg['guarantor_approach'][0]!r} - 'irb' is parameter substitution at the "
            "person's retail PD, 'sa' the risk-weight substitution fallback"
        )
        if route:
            assert leg["guarantor_exposure_class"][0] == "retail_other"
            assert crm013 == [], [e.message for e in crm013]
            return
        assert leg["guarantor_exposure_class"][0] == ""
        assert leg["post_crm_exposure_class_guaranteed"][0] == "corporate"
        assert len(crm013) == 1, [e.message for e in crm013]
        assert _GUARANTOR in crm013[0].message
        assert "natural person" in crm013[0].message


_FEATURE = "airb_ucp_outside_art_201"


def _flipped(regime: str) -> ResolvedRulepack:
    """The run's pack with ``airb_ucp_outside_art_201`` alone inverted."""
    pack = RulepackV0.from_config(_config(regime)).pack
    entry = pack.entry(_FEATURE)
    assert isinstance(entry, Feature)
    return pack.with_overrides(
        **{_FEATURE: Feature(name=_FEATURE, enabled=not entry.enabled, citation=entry.citation)}
    )


class TestOwnLgdBeneficiaryGateReadsTheFeature:
    """The gate reads ``airb_ucp_outside_art_201`` itself, not a same-valued neighbour.

    ``double_default`` has the same per-regime values (CRR on, Basel 3.1 off), so
    the routing tests above cannot tell the two apart. Inverting this one entry on
    an otherwise unchanged pack must invert the route in each regime.
    """

    @pytest.mark.parametrize(
        ("regime", "route"),
        [
            pytest.param("crr", "", id="crr-feature-off-declines"),
            pytest.param("b31", "irb", id="b31-feature-on-substitutes"),
        ],
    )
    def test_inverting_the_feature_inverts_the_route(self, regime: str, route: str) -> None:
        """Only the overridden entry differs from the regime's own run."""
        # Arrange
        pack = _flipped(regime)

        # Act
        leg, crm013 = _run(_config(regime), "advanced_irb", "corporate", "individual", pack=pack)

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == route, leg["guarantor_approach"][0]
        assert len(crm013) == (0 if route else 1), [e.message for e in crm013]


def _without_retail_airb(regime: str) -> CalculationConfig:
    """The regime's IRB config with A-IRB withdrawn from ``retail_other`` alone.

    The beneficiary's own approach is an input here, so the corporate permission
    is irrelevant to it; the withdrawn permission is the one Appendix 1 Part 3
    asks about - the approach a comparable direct exposure to the provider (a
    natural person, booked ``retail_other``) would take.
    """
    config = _config(regime)
    full = config.irb_permissions.permissions  # ty: ignore[missing-union-attribute]
    permissions = {
        ec: ({ApproachType.SA} if ec == ExposureClass.RETAIL_OTHER else approaches)
        for ec, approaches in full.items()
    }
    return dataclasses.replace(config, irb_permissions=IRBPermissions(permissions=permissions))


_LGDAM_HINT = "LGD Adjustment Method"


class TestLgdAdjustmentMethodHint:
    """Appendix 1 Part 3: LGDAM is open to an A-IRB exposure only via an A-IRB provider.

    PS1/26 Appendix 1 Part 3 asks which approach the firm would apply to a
    comparable direct exposure to the protection provider: Standardised gives the
    Risk-Weight Substitution Method, Foundation IRB the Parameter Substitution
    Method, Advanced IRB "either the Parameter Substitution Method or the LGD
    Adjustment Method". So the CRM013 that declines a natural person on an A-IRB
    exposure points to the LGD Adjustment Method only where the firm holds A-IRB
    permission for the guarantor's own class, and qualifies it even then (a class
    permission is not the per-model decision Appendix 1 Part 3 asks about).
    """

    def test_hint_given_where_the_providers_class_has_airb_permission(self) -> None:
        """Full Basel 3.1 IRB permissions: ``retail_other`` is A-IRB."""
        # Arrange / Act
        _, crm013 = _run(_config("b31"), "advanced_irb", "corporate", "individual")

        # Assert
        assert len(crm013) == 1, [e.message for e in crm013]
        assert _LGDAM_HINT in crm013[0].message
        assert "comparable direct exposure to the provider" in crm013[0].message

    def test_no_hint_where_the_providers_class_has_no_airb_permission(self) -> None:
        """``retail_other`` on SA: Risk-Weight Substitution only, so nothing to recognise."""
        # Arrange
        config = _without_retail_airb("b31")

        # Act
        leg, crm013 = _run(config, "advanced_irb", "corporate", "individual")

        # Assert
        assert leg["guarantor_approach"][0] == ""
        assert len(crm013) == 1, [e.message for e in crm013]
        assert "natural person" in crm013[0].message
        assert _LGDAM_HINT not in crm013[0].message

    @pytest.mark.parametrize("approach", list(_GATED_APPROACHES))
    def test_no_hint_on_a_beneficiary_that_is_not_advanced_irb(self, approach: str) -> None:
        """SA, slotting and F-IRB exposures have no LGD Adjustment Method branch at all."""
        # Arrange
        exposure_class = _GATED_APPROACHES[approach]

        # Act
        _, crm013 = _run(_config("b31"), approach, exposure_class, "individual")

        # Assert
        assert len(crm013) == 1, [e.message for e in crm013]
        assert _LGDAM_HINT not in crm013[0].message
