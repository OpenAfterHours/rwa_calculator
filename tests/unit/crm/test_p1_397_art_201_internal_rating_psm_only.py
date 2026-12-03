"""
P1.397 — an internal rating admits a corporate guarantor only under parameter substitution.

Pipeline position:
    ClassifiedExposuresBundle -> CRMProcessor.get_crm_unified_bundle
        -> apply_guarantees -> assign_guarantor_approach (Art. 201 gate, routing)
        -> record_ineligible_guarantors (CRM013)

The rule. PS1/26 Credit Risk Mitigation (CRR) Part Art. 201(1)(g) admits "other
corporate entities ... where those other corporate entities have a credit
assessment by an ECAI" under both methods; Art. 201(2) adds, "for an exposure
where an institution calculates risk-weighted exposure amounts and expected loss
amounts using the Parameter Substitution Method", corporates "internally rated by
the institution". Appendix 1 Part 3 sends an F-IRB or A-IRB exposure whose
comparable direct exposure to the provider would be Standardised to the
Risk-Weight Substitution Method, so an internal rating does not admit the
provider there. CRR Art. 201(1)(g)(ii) is read per exposure, as P1.227 already
reads it for an SA beneficiary: the covered part priced at the provider's SA
weight is not "calculated under the IRB Approach".

The defect. The gate keyed the internal-rating limb on the BORROWER being F-IRB /
A-IRB. Routing sends an internal-only corporate to parameter substitution
('irb') only when the run would treat a direct exposure to it under IRB; without
that the leg routes 'sa' (risk-weight substitution) and was accepted at the
unrated-corporate SA weight. Each regime is red on its own at HEAD.

Which permission answers Part 3's question. The classifier routes a direct
exposure by the run's model permissions wherever it has them, in either
permission mode, and by the ``irb_permissions`` class map otherwise. The guarantor
leg reads the same source: its own rating model's F-IRB / A-IRB permission,
resolved by the classifier's ``resolve_model_permissions``, or the class map. So
a modelled guarantor in a STANDARDISED run with model permissions takes
parameter substitution (HEAD routed it 'sa' off the SA-only class map), and an
unmodelled one in an IRB run is declined (HEAD routed it 'irb' off the full class
map). Under Basel 3.1 a sovereign-like guarantor never qualifies (PS1/26
Art. 147A(1)(a) keeps a direct exposure to it Standardised).

Controls that must not move: the same guarantor under the factory (full) IRB
permissions takes parameter substitution; a corporate F-IRB-only or A-IRB-only
permission still admits it (Part 3: comparable direct exposure F-IRB or A-IRB ->
PSM), except that under Basel 3.1 an A-IRB-only permission does not admit a
financial or large corporate, as a direct loan to one cannot be A-IRB; an
ECAI-rated corporate stays eligible on the 'sa' route; and an internal-only
corporate stays declined on an SA or slotting borrower (Part 3 sends both
straight to risk-weight substitution).

Round 4 mirrors the classifier's approach restrictions (every CCP Standardised;
Basel 3.1 Art. 147A(1)(b)/(e) no A-IRB for institutions, financial sector
entities and large corporates) and pins CRM033, the warning raised where a
model-permission miss decided the guarantee's method.

References:
- PS1/26 CRM (CRR) Part Art. 201(1)(g), 201(2); Art. 191A(2)(c) and Appendix 1 Part 3
- PS1/26 Art. 147A(1)(a); CRR Art. 143, 148, 150 (the permission a direct exposure reads)
- CRR Art. 201(1)(g)(i)-(ii), 201(2)
"""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import Any

import polars as pl
import pytest
from tests.fixtures.resolved_bundle import make_classified_bundle, make_counterparty_lookup

from rwa_calc.contracts.config import CalculationConfig, IRBPermissions
from rwa_calc.contracts.errors import ERROR_INELIGIBLE_GUARANTOR, CalculationError
from rwa_calc.domain.enums import ApproachType, ExposureClass, PermissionMode
from rwa_calc.engine.crm.guarantor_eligibility import assign_guarantor_approach
from rwa_calc.engine.crm.processor import CRMProcessor

_GUARANTOR = "GTOR_CORP"
_BORROWER = "BORROWER01"
_EXPOSURE = "EXP001"
_REGIMES = ["crr", "b31"]
_IRB_APPROACHES = ["foundation_irb", "advanced_irb"]
_INTERNAL_PD = 0.01
_BORROWER_MODEL = "M_BORROWER"
_GUARANTOR_MODEL = "M_GUARANTOR"
_MODES = ["standardised", "irb"]

#: Guarantor sizes. SME-sized on either regime's threshold (CRR EUR 50m turnover /
#: EUR 43m balance sheet, Art. 4(1)(128D); PS1/26 glossary SME, GBP 44m turnover
#: only); a mid-sized "other general corporate"; and a large corporate (PS1/26
#: Art. 147(4C)(b)(ii): revenue above GBP 440m).
_SME_REVENUE = 10_000_000.0
_MID_REVENUE = 100_000_000.0
_LARGE_REVENUE = 600_000_000.0
_SME_ASSETS = 20_000_000.0

_RATING_SCHEMA: dict[str, Any] = {
    "counterparty_reference": pl.String,
    "cqs": pl.Int8,
    "pd": pl.Float64,
    "internal_pd": pl.Float64,
    "internal_model_id": pl.String,
    "rating_type": pl.String,
}


def _config(regime: str) -> CalculationConfig:
    """The factory IRB config: every corporate class holds F-IRB and A-IRB permission."""
    if regime == "crr":
        return CalculationConfig.crr(
            reporting_date=date(2025, 12, 31), permission_mode=PermissionMode.IRB
        )
    return CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 1), permission_mode=PermissionMode.IRB
    )


def _with_corporate_approaches(
    regime: str, corporate: set[ApproachType] | None
) -> CalculationConfig:
    """The factory config with the corporate classes' permission replaced (None = SA only)."""
    config = _config(regime)
    permissions = dict(config.irb_permissions.permissions)  # ty: ignore[missing-union-attribute]
    for exposure_class in (ExposureClass.CORPORATE, ExposureClass.CORPORATE_SME):
        if corporate is None:
            permissions.pop(exposure_class, None)
        else:
            permissions[exposure_class] = corporate
    return dataclasses.replace(config, irb_permissions=IRBPermissions(permissions=permissions))


def _no_corporate_irb(regime: str) -> CalculationConfig:
    """IRB for every class except corporates: an internal-only corporate routes 'sa'."""
    return _with_corporate_approaches(regime, None)


def _standardised_mode(regime: str) -> CalculationConfig:
    """The STANDARDISED factory: an SA-only class map, IRB borrowers only via model_permissions."""
    if regime == "crr":
        return CalculationConfig.crr(reporting_date=date(2025, 12, 31))
    return CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 1))


def _mode_config(regime: str, mode: str) -> CalculationConfig:
    """STANDARDISED (SA-only class map) or IRB (factory full class map)."""
    return _standardised_mode(regime) if mode == "standardised" else _config(regime)


def _model_permissions(
    *rows: tuple[str, str, str], country_codes: str | None = None
) -> pl.LazyFrame:
    """Model-permission rows ``(model_id, exposure_class, approach)``.

    The borrower's own F-IRB row is always present, so every run below has model
    permissions whatever it grants the guarantor.
    """
    records = [
        {
            "model_id": _BORROWER_MODEL,
            "exposure_class": "corporate",
            "approach": "foundation_irb",
            "country_codes": None,
        },
        *(
            {
                "model_id": model_id,
                "exposure_class": exposure_class,
                "approach": approach,
                "country_codes": country_codes,
            }
            for model_id, exposure_class, approach in rows
        ),
    ]
    return pl.LazyFrame(
        records,
        schema={
            "model_id": pl.String,
            "exposure_class": pl.String,
            "approach": pl.String,
            "country_codes": pl.String,
        },
    )


def _rating(
    *, cqs: int | None, internal_pd: float | None, model_id: str | None = None
) -> pl.LazyFrame:
    rating_type = "internal" if internal_pd is not None else "external"
    return pl.LazyFrame(
        [
            {
                "counterparty_reference": _GUARANTOR,
                "cqs": cqs,
                "pd": internal_pd,
                "internal_pd": internal_pd,
                "internal_model_id": model_id,
                "rating_type": rating_type,
            }
        ],
        schema=_RATING_SCHEMA,
    )


def _run(config: CalculationConfig, **kwargs: Any) -> tuple[pl.DataFrame, list[CalculationError]]:
    """:func:`_run_all`, keeping only the CRM013 warnings."""
    leg, errors = _run_all(config, **kwargs)
    return leg, [e for e in errors if e.code == ERROR_INELIGIBLE_GUARANTOR]


def _run_all(
    config: CalculationConfig,
    *,
    approach: str,
    cqs: int | None = None,
    internal_pd: float | None = _INTERNAL_PD,
    exposure_class: str = "corporate",
    guarantor_entity_type: str = "corporate",
    is_qccp: bool | None = None,
    guarantor_model_id: str | None = None,
    model_permissions: pl.LazyFrame | None = None,
    guarantor_country: str = "GB",
    guarantor_revenue: float | None = None,
    guarantor_group_revenue: float | None = None,
    guarantor_assets: float | None = None,
    guarantor_fse: bool = False,
    guarantor_apply_fi_scalar: bool = False,
) -> tuple[pl.DataFrame, list[CalculationError]]:
    """One 60%-guaranteed exposure through the CRM stage; returns its guaranteed leg and errors.

    The guarantor's size figures (own revenue, group revenue, own total assets)
    are null unless given: not SME-sized, and under Basel 3.1 read as a large
    corporate (PS1/26 Art. 147(4C)(b)(ii); the classifier's conservative default).
    """
    exposures = pl.LazyFrame(
        [
            {
                "exposure_reference": _EXPOSURE,
                "counterparty_reference": _BORROWER,
                "exposure_class": exposure_class,
                "approach": approach,
                "drawn_amount": 1000.0,
                "interest": 0.0,
                "nominal_amount": 0.0,
                "risk_type": "MR",
                "lgd": 0.45,
                "seniority": "senior",
                "currency": "GBP",
                "original_currency": "GBP",
                "cp_entity_type": "corporate",
                "cp_is_natural_person": False,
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
            {
                "counterparty_reference": _GUARANTOR,
                "entity_type": guarantor_entity_type,
                "is_qccp": is_qccp,
                "country_code": guarantor_country,
                "annual_revenue": guarantor_revenue,
                "group_annual_revenue": guarantor_group_revenue,
                "total_assets": guarantor_assets,
                "is_financial_sector_entity": guarantor_fse,
                "apply_fi_scalar": guarantor_apply_fi_scalar,
            },
            {
                "counterparty_reference": _BORROWER,
                "entity_type": "corporate",
                "is_qccp": None,
                "country_code": "GB",
                "annual_revenue": None,
                "group_annual_revenue": None,
                "total_assets": None,
                "is_financial_sector_entity": False,
                "apply_fi_scalar": False,
            },
        ],
        schema={
            "counterparty_reference": pl.String,
            "entity_type": pl.String,
            "is_qccp": pl.Boolean,
            "country_code": pl.String,
            "annual_revenue": pl.Float64,
            "group_annual_revenue": pl.Float64,
            "total_assets": pl.Float64,
            "is_financial_sector_entity": pl.Boolean,
            "apply_fi_scalar": pl.Boolean,
        },
    )
    # Passed only when given: a run without model permissions builds the bundle
    # exactly as before P1.397 added the field.
    extra: dict[str, Any] = (
        {} if model_permissions is None else {"model_permissions": model_permissions}
    )
    bundle = make_classified_bundle(
        all_exposures=exposures,
        equity_exposures=None,
        counterparty_lookup=make_counterparty_lookup(
            counterparties=counterparties,
            rating_inheritance=_rating(
                cqs=cqs, internal_pd=internal_pd, model_id=guarantor_model_id
            ),
        ),
        collateral=None,
        guarantees=guarantees,
        provisions=None,
        **extra,
    )

    result = CRMProcessor().get_crm_unified_bundle(bundle, config)

    leg = result.exposures.collect().filter(pl.col("guaranteed_portion") > 0)
    return leg, list(result.crm_errors)


def _gate_frame(*, approach: str, cqs: int | None, internal_pd: float | None) -> pl.LazyFrame:
    """The columns ``assign_guarantor_approach`` reads, for one guaranteed leg."""
    return pl.LazyFrame(
        {
            "approach": [approach],
            "guarantor_exposure_class": ["corporate"],
            "guarantor_entity_type": ["corporate"],
            "guarantor_cqs": [cqs],
            "guarantor_internal_pd": [internal_pd],
            "guarantor_is_natural_person": [False],
            "guarantor_is_qccp": [None],
            "guarantor_country_code": ["GB"],
            "guaranteed_portion": [1.0],
        },
        schema_overrides={
            "guarantor_cqs": pl.Int8,
            "guarantor_internal_pd": pl.Float64,
            "guarantor_is_qccp": pl.Boolean,
        },
    )


class TestInternalRatingOnTheRiskWeightSubstitutionRouteIsDeclined:
    """PS1/26 Art. 201(2) / CRR Art. 201(1)(g)(ii): the internal limb is PSM-only."""

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("approach", _IRB_APPROACHES)
    def test_gate_flags_internal_only_corporate_without_corporate_irb_permission(
        self, regime: str, approach: str
    ) -> None:
        # Arrange
        frame = _gate_frame(approach=approach, cqs=None, internal_pd=_INTERNAL_PD)

        # Act
        result = assign_guarantor_approach(frame, _no_corporate_irb(regime)).collect()

        # Assert
        assert result["guarantor_approach"].to_list() == [""]
        assert result["guarantor_exposure_class"].to_list() == [""]
        assert result["_guarantor_ineligible"].to_list() == [True]

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("approach", _IRB_APPROACHES)
    def test_internal_only_corporate_reverts_to_the_borrower_basis_with_crm013(
        self, regime: str, approach: str
    ) -> None:
        # Arrange — an institution borrower, so the covered part's post-CRM class
        # tells the borrower (institution) from the guarantor (corporate).
        config = _no_corporate_irb(regime)

        # Act
        leg, crm013 = _run(config, approach=approach, exposure_class="institution")

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == ""
        assert leg["guarantor_exposure_class"][0] == ""
        assert leg["post_crm_exposure_class_guaranteed"][0] == "institution"
        assert len(crm013) == 1, [e.message for e in crm013]
        assert _GUARANTOR in crm013[0].message
        assert "Parameter Substitution Method" in crm013[0].message, crm013[0].message
        assert crm013[0].regulatory_reference == "CRR Art. 201(1)(g)"

    @pytest.mark.parametrize("regime", _REGIMES)
    def test_standardised_mode_without_model_permissions_reads_the_sa_only_class_map(
        self, regime: str
    ) -> None:
        """No model permissions: the SA-only class map grants the guarantor no IRB."""
        # Arrange
        config = _standardised_mode(regime)
        assert config.permission_mode == PermissionMode.STANDARDISED

        # Act
        leg, crm013 = _run(config, approach="foundation_irb")

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == ""
        assert len(crm013) == 1, [e.message for e in crm013]

    @pytest.mark.parametrize("regime", _REGIMES)
    def test_internal_only_non_qualifying_ccp_is_declined_naming_both_causes(
        self, regime: str
    ) -> None:
        """Art. 107(2)(b) makes it a corporate, so the same PSM-only limb applies."""
        # Arrange
        config = _no_corporate_irb(regime)

        # Act
        leg, crm013 = _run(
            config, approach="foundation_irb", guarantor_entity_type="ccp", is_qccp=False
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == ""
        assert len(crm013) == 1, [e.message for e in crm013]
        assert "not a qualifying central counterparty" in crm013[0].message
        assert "Parameter Substitution Method" in crm013[0].message, crm013[0].message


class TestEligibleRoutesAreUnchanged:
    """Controls: each must hold before and after the fix."""

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("approach", _IRB_APPROACHES)
    def test_factory_permissions_route_internal_only_corporate_to_parameter_substitution(
        self, regime: str, approach: str
    ) -> None:
        leg, crm013 = _run(_config(regime), approach=approach)

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_exposure_class"][0] == "corporate"
        assert leg["guarantor_approach"][0] == "irb"
        assert crm013 == []

    @pytest.mark.parametrize("regime", _REGIMES)
    def test_corporate_firb_permission_admits_internal_only_guarantor_of_airb_borrower(
        self, regime: str
    ) -> None:
        """Part 3: A-IRB exposure, comparable direct exposure F-IRB -> Parameter Substitution."""
        config = _with_corporate_approaches(regime, {ApproachType.SA, ApproachType.FIRB})

        leg, crm013 = _run(config, approach="advanced_irb")

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == "irb"
        assert crm013 == []

    @pytest.mark.parametrize(
        ("regime", "revenue"),
        [("crr", None), ("crr", _LARGE_REVENUE), ("b31", _MID_REVENUE)],
        ids=["crr-unsized", "crr-large", "b31-other-general-corporate"],
    )
    @pytest.mark.parametrize("approach", _IRB_APPROACHES)
    def test_corporate_airb_only_permission_admits_internal_only_guarantor(
        self, regime: str, revenue: float | None, approach: str
    ) -> None:
        """Part 3: comparable direct exposure A-IRB -> Parameter Substitution, F-IRB not needed.

        Under Basel 3.1 only where a direct exposure to the guarantor may be A-IRB:
        an "other general corporate" (PS1/26 Art. 147A(1)(f)), here GBP 100m revenue.
        A null-size or large one is the Art. 147A(1)(e) case below
        (``TestBasel31AirbRestrictionMirrorsTheClassifier``); round 3 pinned the
        null-size one here as admitted although a direct loan to it is Standardised.
        """
        config = _with_corporate_approaches(regime, {ApproachType.SA, ApproachType.AIRB})

        leg, crm013 = _run(config, approach=approach, guarantor_revenue=revenue)

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == "irb"
        assert crm013 == []

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("internal_pd", [None, _INTERNAL_PD], ids=["ecai_only", "both"])
    def test_ecai_rated_corporate_stays_eligible_on_the_sa_route(
        self, regime: str, internal_pd: float | None
    ) -> None:
        """Art. 201(1)(g): the ECAI limb is unconditional, internal rating or not."""
        leg, crm013 = _run(
            _no_corporate_irb(regime), approach="foundation_irb", cqs=2, internal_pd=internal_pd
        )

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_exposure_class"][0] == "corporate"
        assert leg["guarantor_approach"][0] == "sa"
        assert crm013 == []

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize(
        ("approach", "exposure_class"),
        [("standardised", "corporate"), ("slotting", "specialised_lending")],
    )
    def test_internal_only_corporate_stays_declined_on_sa_and_slotting_borrowers(
        self, regime: str, approach: str, exposure_class: str
    ) -> None:
        """Part 3 sends SA and slotting exposures straight to risk-weight substitution."""
        leg, crm013 = _run(_config(regime), approach=approach, exposure_class=exposure_class)

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == ""
        assert leg["guarantor_exposure_class"][0] == ""
        assert len(crm013) == 1, [e.message for e in crm013]


class TestModelPermissionsDecideTheGuarantorRoute:
    """A run with model permissions routes the guarantor as a direct exposure to it.

    The permission is the guarantor's own rating model's, whatever the permission
    mode — the source the classifier routes a direct exposure by. HEAD read the
    class map instead: SA-only in a STANDARDISED run, full in an IRB run.
    """

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("mode", _MODES)
    @pytest.mark.parametrize("approach", ["foundation_irb", "advanced_irb"])
    def test_modelled_guarantor_takes_parameter_substitution(
        self, regime: str, mode: str, approach: str
    ) -> None:
        """STANDARDISED: HEAD routed it 'sa' off the SA-only class map; IRB is the control.

        The guarantor is a mid-sized "other general corporate" (GBP 100m revenue), so a
        direct exposure to it may be A-IRB under Basel 3.1 too (PS1/26
        Art. 147A(1)(f)); an unsized or large one on an A-IRB row is the Art. 147A(1)(e)
        case of ``TestBasel31AirbRestrictionMirrorsTheClassifier``.
        """
        # Arrange
        permissions = _model_permissions((_GUARANTOR_MODEL, "corporate", approach))

        # Act
        leg, crm013 = _run(
            _mode_config(regime, mode),
            approach="foundation_irb",
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
            guarantor_revenue=_MID_REVENUE,
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_exposure_class"][0] == "corporate"
        assert leg["guarantor_approach"][0] == "irb"
        assert crm013 == []

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("mode", _MODES)
    @pytest.mark.parametrize(
        ("guarantor_model_id", "permission_rows", "country_codes"),
        [
            (None, [], None),
            ("M_OTHER", [], None),
            (_GUARANTOR_MODEL, [(_GUARANTOR_MODEL, "institution", "foundation_irb")], None),
            (_GUARANTOR_MODEL, [(_GUARANTOR_MODEL, "corporate", "foundation_irb")], "DE"),
            (
                _GUARANTOR_MODEL,
                [
                    (_GUARANTOR_MODEL, "corporate", "foundation_irb"),
                    (_GUARANTOR_MODEL, "corporate", "standardised"),
                ],
                None,
            ),
        ],
        ids=[
            "no_model_id",
            "model_not_permissioned",
            "model_for_another_class",
            "geography_excludes_guarantor_country",
            "standardised_row_takes_precedence",
        ],
    )
    def test_unmodelled_internal_only_guarantor_is_declined(
        self,
        regime: str,
        mode: str,
        guarantor_model_id: str | None,
        permission_rows: list[tuple[str, str, str]],
        country_codes: str | None,
    ) -> None:
        """No model permission covers a direct exposure to it: RWSM, so Art. 201(1)(g) applies.

        HEAD: 'sa' off the SA-only class map (STANDARDISED) or 'irb' off the full one
        (IRB) — accepted either way. The filters are the classifier's own
        (``resolve_model_permissions``): model id, class, the guarantor's country,
        and the CRR Art. 150 standardised row winning over an IRB row.
        """
        # Arrange
        permissions = _model_permissions(*permission_rows, country_codes=country_codes)

        # Act
        leg, crm013 = _run(
            _mode_config(regime, mode),
            approach="foundation_irb",
            guarantor_model_id=guarantor_model_id,
            model_permissions=permissions,
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == ""
        assert leg["guarantor_exposure_class"][0] == ""
        assert len(crm013) == 1, [e.message for e in crm013]
        assert "Parameter Substitution Method" in crm013[0].message, crm013[0].message

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("mode", _MODES)
    def test_unmodelled_ecai_rated_guarantor_takes_risk_weight_substitution(
        self, regime: str, mode: str
    ) -> None:
        """Control: the ECAI limb is unconditional — RWSM, not a decline."""
        leg, crm013 = _run(
            _mode_config(regime, mode),
            approach="foundation_irb",
            cqs=2,
            model_permissions=_model_permissions(),
        )

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_exposure_class"][0] == "corporate"
        assert leg["guarantor_approach"][0] == "sa"
        assert crm013 == []

    @pytest.mark.parametrize(
        ("regime", "expected_approach"),
        [("crr", "irb"), ("b31", "sa")],
    )
    def test_basel_3_1_sovereign_like_guarantor_never_takes_parameter_substitution(
        self, regime: str, expected_approach: str
    ) -> None:
        """PS1/26 Art. 147A(1)(a): a direct exposure to a central government is Standardised.

        A non-domestic sovereign (Germany, GBP guarantee — no Art. 114(4) 0%
        short-circuit) whose rating model holds F-IRB permission for the
        central-government class. CRR: the model permission gives parameter
        substitution. Basel 3.1: the classifier's ``b31_sa_only`` gate keeps a direct
        exposure to it Standardised, so the guarantee takes risk-weight substitution.
        """
        # Arrange
        permissions = _model_permissions(
            (_GUARANTOR_MODEL, "central_govt_central_bank", "foundation_irb")
        )

        # Act
        leg, crm013 = _run(
            _standardised_mode(regime),
            approach="foundation_irb",
            guarantor_entity_type="sovereign",
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
            guarantor_country="DE",
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_exposure_class"][0] == "central_govt_central_bank"
        assert leg["guarantor_approach"][0] == expected_approach
        assert crm013 == []


# =============================================================================
# THE COMPARABLE DIRECT EXPOSURE'S IRB CLASS
# =============================================================================


def _class_frame(
    entity_type: str,
    *,
    regime: str,
    is_qccp: bool | None = None,
    is_natural_person: bool | None = False,
    revenue: float | None = None,
    assets: float | None = None,
    managed_as_retail: bool | None = None,
) -> pl.LazyFrame:
    """One guarantee leg as ``assign_guarantor_approach`` sees it, CCP demotion applied."""
    from rwa_calc.engine.crm.guarantor_eligibility import (
        GUARANTOR_GROUP_ASSETS,
        GUARANTOR_GROUP_REVENUE,
        GUARANTOR_MANAGED_AS_RETAIL,
        demote_non_qualifying_ccp_guarantors,
    )
    from rwa_calc.engine.entity_class_maps import entity_type_to_sa_class
    from rwa_calc.rulebook import RulepackV0

    pack = RulepackV0.from_config(_config(regime)).pack
    frame = pl.LazyFrame(
        {
            "guarantor_entity_type": [entity_type],
            "guarantor_exposure_class": [entity_type_to_sa_class(pack).get(entity_type, "")],
            "guarantor_is_qccp": [is_qccp],
            "guarantor_is_natural_person": [is_natural_person],
            GUARANTOR_GROUP_REVENUE: [revenue],
            GUARANTOR_GROUP_ASSETS: [assets],
            GUARANTOR_MANAGED_AS_RETAIL: [managed_as_retail],
        },
        schema_overrides={
            "guarantor_is_qccp": pl.Boolean,
            "guarantor_is_natural_person": pl.Boolean,
            GUARANTOR_GROUP_REVENUE: pl.Float64,
            GUARANTOR_GROUP_ASSETS: pl.Float64,
            GUARANTOR_MANAGED_AS_RETAIL: pl.Boolean,
        },
    )
    return demote_non_qualifying_ccp_guarantors(frame)


class TestComparableDirectExposureIRBClass:
    """The class a direct exposure to the guarantor would take, as the classifier keys it.

    The classifier keys a direct exposure's IRB permission on ``exposure_class_irb``
    (``classify/permissions.py``), not the SA class. Round 3 of P1.397 keyed the
    guarantor's permission on its SA class, so an SME guarantor whose model is
    keyed ``corporate_sme`` (as the firm's direct SME exposures need) found no
    permission and was falsely declined, and under CRR an RGLA / PSE / MDB found
    none under its Art. 147(3)-(4) class.
    """

    @pytest.mark.parametrize(
        ("regime", "entity_type", "kwargs", "expected"),
        [
            # Corporates: the classifier's SME test on consolidated figures.
            ("crr", "corporate", {"revenue": _LARGE_REVENUE}, "corporate"),
            ("b31", "corporate", {"revenue": _LARGE_REVENUE}, "corporate"),
            ("crr", "corporate", {"revenue": _SME_REVENUE}, "corporate_sme"),
            ("b31", "corporate", {"revenue": _SME_REVENUE}, "corporate_sme"),
            ("crr", "company", {"revenue": _SME_REVENUE}, "corporate_sme"),
            ("crr", "corporate", {}, "corporate"),
            # Balance-sheet total: an SME limb under CRR only (sme_size_assets_fallback).
            ("crr", "corporate", {"assets": _SME_ASSETS}, "corporate_sme"),
            ("b31", "corporate", {"assets": _SME_ASSETS}, "corporate"),
            # A CCP: Art. 107(2) first, then the corporate SME test.
            ("crr", "ccp", {"is_qccp": False, "revenue": _SME_REVENUE}, "corporate_sme"),
            ("b31", "ccp", {"is_qccp": True, "revenue": _SME_REVENUE}, "institution"),
            # Art. 147(3)-(4): CRR keys the institution-treated RGLA / PSE and a
            # non-named MDB on institutions, the rest on central government.
            ("crr", "rgla_institution", {}, "institution"),
            ("crr", "pse_institution", {}, "institution"),
            ("crr", "rgla_sovereign", {}, "central_govt_central_bank"),
            ("crr", "pse_sovereign", {}, "central_govt_central_bank"),
            ("crr", "mdb", {}, "institution"),
            ("crr", "mdb_named", {}, "central_govt_central_bank"),
            ("crr", "international_org", {}, "central_govt_central_bank"),
            # PS1/26 Art. 147(3)(c)-(f): every RGLA / PSE / MDB is central government.
            ("b31", "rgla_institution", {}, "central_govt_central_bank"),
            ("b31", "pse_institution", {}, "central_govt_central_bank"),
            ("b31", "mdb", {}, "central_govt_central_bank"),
            ("crr", "institution", {}, "institution"),
            ("b31", "sovereign", {}, "central_govt_central_bank"),
            # Natural persons: IRB retail (Art. 147(5)(a)(i)) unless managed as a
            # corporate (Art. 147(5)(c)); a null flag reads as managed as retail.
            ("crr", "individual", {}, "retail_other"),
            ("crr", "corporate", {"is_natural_person": True}, "retail_other"),
            (
                "b31",
                "corporate",
                {"is_natural_person": True, "managed_as_retail": False},
                "corporate",
            ),
            ("crr", "not_an_entity_type", {}, ""),
        ],
    )
    def test_irb_class_of_a_comparable_direct_exposure(
        self, regime: str, entity_type: str, kwargs: dict[str, Any], expected: str
    ) -> None:
        # Arrange
        from rwa_calc.engine.crm.guarantor_eligibility import (
            GUARANTOR_IRB_CLASS,
            derive_guarantor_irb_class,
        )
        from rwa_calc.rulebook import RulepackV0

        config = _config(regime)
        frame = _class_frame(entity_type, regime=regime, **kwargs)

        # Act
        result = derive_guarantor_irb_class(
            frame,
            config,
            pack=RulepackV0.from_config(config).pack,
            schema_names=frame.collect_schema().names(),
        ).collect()

        # Assert
        assert result[GUARANTOR_IRB_CLASS].to_list() == [expected]


class TestGuarantorRoutedOnItsIRBClass:
    """The guarantee's method follows the model permission of the guarantor's IRB class."""

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("mode", _MODES)
    def test_sme_guarantor_on_a_corporate_sme_model_takes_parameter_substitution(
        self, regime: str, mode: str
    ) -> None:
        """A direct exposure to it is F-IRB on the ``corporate_sme`` row: PSM, admitted.

        Round 3 keyed the lookup on ``corporate`` and declined it with a false CRM013.
        """
        # Arrange
        permissions = _model_permissions((_GUARANTOR_MODEL, "corporate_sme", "foundation_irb"))

        # Act
        leg, crm013 = _run(
            _mode_config(regime, mode),
            approach="foundation_irb",
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
            guarantor_revenue=_SME_REVENUE,
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_exposure_class"][0] == "corporate"
        assert leg["guarantor_approach"][0] == "irb"
        assert crm013 == []

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("mode", _MODES)
    def test_sme_guarantor_on_a_corporate_only_model_is_declined(
        self, regime: str, mode: str
    ) -> None:
        """The classifier routes a direct exposure to it Standardised (CLS006): RWSM.

        Internal rating only, so Art. 201(1)(g) declines it. Round 3 gave PSM.
        """
        # Arrange
        permissions = _model_permissions((_GUARANTOR_MODEL, "corporate", "foundation_irb"))

        # Act
        leg, crm013 = _run(
            _mode_config(regime, mode),
            approach="foundation_irb",
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
            guarantor_revenue=_SME_REVENUE,
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == ""
        assert len(crm013) == 1, [e.message for e in crm013]

    @pytest.mark.parametrize("regime", _REGIMES)
    def test_sme_sizing_reads_the_groups_figures(self, regime: str) -> None:
        """A small subsidiary of a large group is not an SME: the ``corporate`` row covers it."""
        # Arrange
        permissions = _model_permissions((_GUARANTOR_MODEL, "corporate", "foundation_irb"))

        # Act
        leg, crm013 = _run(
            _standardised_mode(regime),
            approach="foundation_irb",
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
            guarantor_revenue=_SME_REVENUE,
            guarantor_group_revenue=_LARGE_REVENUE,
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == "irb"
        assert crm013 == []

    @pytest.mark.parametrize(
        ("regime", "expected_approach", "expected_crm013"),
        [("crr", "irb", 0), ("b31", "", 1)],
    )
    def test_balance_sheet_sized_sme_guarantor_per_regime(
        self, regime: str, expected_approach: str, expected_crm013: int
    ) -> None:
        """No turnover, total assets GBP 20m, model keyed ``corporate_sme``.

        CRR: an SME on its balance sheet (Art. 4(1)(128D)) -> the row covers it, PSM.
        Basel 3.1: turnover only, so not an SME -> the ``corporate`` class has no row,
        RWSM, declined. Each regime red on its own in round 3 (both keyed corporate).
        """
        # Arrange
        permissions = _model_permissions((_GUARANTOR_MODEL, "corporate_sme", "foundation_irb"))

        # Act
        leg, crm013 = _run(
            _standardised_mode(regime),
            approach="foundation_irb",
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
            guarantor_assets=_SME_ASSETS,
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == expected_approach
        assert len(crm013) == expected_crm013, [e.message for e in crm013]

    @pytest.mark.parametrize("regime", _REGIMES)
    def test_class_map_run_reads_the_irb_class_too(self, regime: str) -> None:
        """No model permissions: a class map granting ``corporate_sme`` alone admits an SME.

        Round 3 and HEAD keyed the class map on ``corporate``: declined (round 3) or
        risk-weight substitution at 100% (HEAD).
        """
        # Arrange
        config = _no_corporate_irb(regime)
        permissions = dict(config.irb_permissions.permissions)  # ty: ignore[missing-union-attribute]
        permissions[ExposureClass.CORPORATE_SME] = {ApproachType.SA, ApproachType.FIRB}
        config = dataclasses.replace(
            config, irb_permissions=IRBPermissions(permissions=permissions)
        )

        # Act
        leg, crm013 = _run(config, approach="foundation_irb", guarantor_revenue=_SME_REVENUE)

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == "irb"
        assert crm013 == []

    @pytest.mark.parametrize(
        ("regime", "entity_type", "model_class", "expected_approach"),
        [
            ("crr", "rgla_institution", "institution", "irb"),
            ("crr", "pse_institution", "institution", "irb"),
            ("crr", "mdb", "institution", "irb"),
            ("crr", "rgla_sovereign", "central_govt_central_bank", "irb"),
            # Basel 3.1: central government by Art. 147(3)(c)-(f), and a direct
            # exposure to it Standardised by Art. 147A(1)(a): RWSM.
            ("b31", "rgla_institution", "central_govt_central_bank", "sa"),
            ("b31", "mdb", "central_govt_central_bank", "sa"),
        ],
    )
    def test_rgla_pse_and_mdb_guarantors_take_their_article_147_class(
        self, regime: str, entity_type: str, model_class: str, expected_approach: str
    ) -> None:
        """CRR Art. 147(3)-(4): the model row for the IRB class covers the guarantor.

        Round 3 keyed the lookup on the SA class (``rgla`` / ``pse`` / ``mdb``), which
        no permission row can name, so under CRR every such guarantor took
        risk-weight substitution.
        """
        # Arrange
        permissions = _model_permissions((_GUARANTOR_MODEL, model_class, "foundation_irb"))

        # Act
        leg, crm013 = _run(
            _standardised_mode(regime),
            approach="foundation_irb",
            guarantor_entity_type=entity_type,
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
            guarantor_country="DE",
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == expected_approach
        assert crm013 == []


class TestLgdAdjustmentHintReadsTheModelPermission:
    """P1.394's CRM013 hint asks the same question as the route, of the same source.

    Basel 3.1, A-IRB beneficiary, natural-person guarantor (always declined). The
    hint points to the LGD Adjustment Method only where the firm would apply A-IRB
    to a comparable direct exposure to the person: in a run with model
    permissions, its own rating model's A-IRB row for ``retail_other``. HEAD read
    the class map whatever the run had.
    """

    @pytest.mark.parametrize(
        ("mode", "model_approach", "hint"),
        [
            ("standardised", "advanced_irb", True),
            ("irb", "advanced_irb", True),
            ("irb", "foundation_irb", False),
            ("irb", None, False),
        ],
        ids=["sa_mode_airb_model", "irb_mode_airb_model", "firb_model", "no_model_row"],
    )
    def test_hint_follows_the_guarantors_model_permission(
        self, mode: str, model_approach: str | None, hint: bool
    ) -> None:
        # Arrange
        rows = (
            [] if model_approach is None else [(_GUARANTOR_MODEL, "retail_other", model_approach)]
        )
        permissions = _model_permissions(*rows)

        # Act
        leg, crm013 = _run(
            _mode_config("b31", mode),
            approach="advanced_irb",
            guarantor_entity_type="individual",
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == ""
        assert len(crm013) == 1, [e.message for e in crm013]
        assert ("LGD Adjustment Method" in crm013[0].message) is hint, crm013[0].message


# =============================================================================
# THE CLASSIFIER'S APPROACH RESTRICTIONS, MIRRORED (round 4)
# =============================================================================


class TestBasel31AirbRestrictionMirrorsTheClassifier:
    """PS1/26 Art. 147A(1)(b)/(e): no A-IRB for institutions, FSEs and large corporates.

    ``approach._apply_b31_approach_restrictions`` takes A-IRB away from a direct
    exposure to an institution, a financial sector entity or a large corporate
    (null size read as large), so where the firm's only IRB row for the class is
    A-IRB a direct loan to it is Standardised. The guarantee then takes risk-weight
    substitution (Appendix 1 Part 3), and an internal rating does not admit a
    corporate. Round 3 read "F-IRB or A-IRB row" alone and gave parameter
    substitution. CRR has no such restriction: the same rows give PSM there, so
    each regime can fail on its own.
    """

    @pytest.mark.parametrize(
        ("regime", "expected_approach", "expected_crm013"),
        [("crr", "irb", 0), ("b31", "", 1)],
    )
    @pytest.mark.parametrize(
        "guarantor",
        [
            {},
            {"guarantor_revenue": _LARGE_REVENUE},
            {"guarantor_revenue": _MID_REVENUE, "guarantor_fse": True},
            {"guarantor_revenue": _MID_REVENUE, "guarantor_apply_fi_scalar": True},
        ],
        ids=["unsized", "large", "fse", "fi_scalar"],
    )
    def test_airb_only_class_map_does_not_admit_a_financial_or_large_corporate(
        self,
        regime: str,
        expected_approach: str,
        expected_crm013: int,
        guarantor: dict[str, Any],
    ) -> None:
        # Arrange
        config = _with_corporate_approaches(regime, {ApproachType.SA, ApproachType.AIRB})

        # Act
        leg, crm013 = _run(config, approach="foundation_irb", **guarantor)

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == expected_approach
        assert len(crm013) == expected_crm013, [e.message for e in crm013]

    @pytest.mark.parametrize(
        ("regime", "expected_approach", "expected_crm013"),
        [("crr", "irb", 0), ("b31", "", 1)],
    )
    @pytest.mark.parametrize("mode", _MODES)
    def test_airb_only_model_row_does_not_admit_an_unsized_corporate(
        self, regime: str, expected_approach: str, expected_crm013: int, mode: str
    ) -> None:
        """The model-permission path reads the same restriction."""
        # Arrange
        permissions = _model_permissions((_GUARANTOR_MODEL, "corporate", "advanced_irb"))

        # Act
        leg, crm013 = _run(
            _mode_config(regime, mode),
            approach="foundation_irb",
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == expected_approach
        assert len(crm013) == expected_crm013, [e.message for e in crm013]

    @pytest.mark.parametrize(
        ("regime", "expected_approach"),
        [("crr", "irb"), ("b31", "sa")],
    )
    def test_airb_only_institution_guarantor_takes_risk_weight_substitution(
        self, regime: str, expected_approach: str
    ) -> None:
        """Art. 147A(1)(b): an institution is F-IRB at most, so A-IRB alone leaves it SA.

        An institution is an Art. 201(1)(h) provider whatever its rating, so the
        guarantee is not declined: it is substituted at the institution's SA weight.
        """
        # Arrange
        config = _config(regime)
        permissions = dict(config.irb_permissions.permissions)  # ty: ignore[missing-union-attribute]
        permissions[ExposureClass.INSTITUTION] = {ApproachType.SA, ApproachType.AIRB}
        config = dataclasses.replace(
            config, irb_permissions=IRBPermissions(permissions=permissions)
        )

        # Act
        leg, crm013 = _run(config, approach="foundation_irb", guarantor_entity_type="institution")

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_exposure_class"][0] == "institution"
        assert leg["guarantor_approach"][0] == expected_approach
        assert crm013 == []

    @pytest.mark.parametrize("regime", _REGIMES)
    def test_firb_row_still_admits_a_large_corporate(self, regime: str) -> None:
        """Control: Art. 147A(1)(e)(ii) leaves F-IRB, so an F-IRB row gives PSM."""
        config = _with_corporate_approaches(regime, {ApproachType.SA, ApproachType.FIRB})

        leg, crm013 = _run(config, approach="advanced_irb", guarantor_revenue=_LARGE_REVENUE)

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == "irb"
        assert crm013 == []


class TestCcpGuarantorIsStandardisedAsADirectExposure:
    """``approach._build_approach_expr`` routes every exposure to a CCP to SA, both regimes.

    So a guarantee from a CCP never takes parameter substitution, whatever its
    rating model's rows say: a qualifying CCP (Art. 201(1)(h)) is substituted at
    its SA weight; a non-qualifying one (a corporate by Art. 107(2)(b)) rated only
    internally is declined. Round 3 gave both parameter substitution.
    """

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("mode", _MODES)
    def test_qualifying_ccp_on_a_permitted_model_takes_risk_weight_substitution(
        self, regime: str, mode: str
    ) -> None:
        # Arrange
        permissions = _model_permissions((_GUARANTOR_MODEL, "institution", "foundation_irb"))

        # Act
        leg, errors = _run_all(
            _mode_config(regime, mode),
            approach="foundation_irb",
            guarantor_entity_type="ccp",
            is_qccp=True,
            guarantor_model_id=_GUARANTOR_MODEL,
            model_permissions=permissions,
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_exposure_class"][0] == "institution"
        assert leg["guarantor_approach"][0] == "sa"
        assert [e.code for e in errors if e.code.startswith("CRM")] == []

    @pytest.mark.parametrize("regime", _REGIMES)
    def test_internal_only_non_qualifying_ccp_is_declined_under_the_factory_map(
        self, regime: str
    ) -> None:
        """The factory class map grants corporates F-IRB, but a direct loan to a CCP is SA."""
        leg, crm013 = _run(
            _config(regime), approach="foundation_irb", guarantor_entity_type="ccp", is_qccp=False
        )

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == ""
        assert len(crm013) == 1, [e.message for e in crm013]
        assert "a direct exposure to a central counterparty is Standardised" in crm013[0].message


# =============================================================================
# CRM033 — A MODEL-PERMISSION MISS THAT DECIDES THE METHOD IS NEVER SILENT
# =============================================================================


def _crm033(errors: list[CalculationError]) -> list[CalculationError]:
    # Imported here so the rest of the file still collects on a tree without CRM033.
    from rwa_calc.contracts.errors import ERROR_GUARANTOR_MODEL_PERMISSION_UNMATCHED

    return [e for e in errors if e.code == ERROR_GUARANTOR_MODEL_PERMISSION_UNMATCHED]


class TestModelPermissionMissIsDiagnosed:
    """An internally rated guarantor whose rating model no permission row covers.

    The classifier routes a direct exposure to it Standardised (CLS006), so the
    guarantee takes risk-weight substitution, not parameter substitution: a
    guarantor rated only internally is declined (CRM013), an ECAI-rated one is
    substituted at its SA weight. Either way the method turned on a permission row,
    so CRM033 names the cause, the model and the class (round-3 finding 1: the
    ECAI-rated case moved RWA in both directions with no diagnostic at all).
    """

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("mode", _MODES)
    @pytest.mark.parametrize(
        ("guarantor_model_id", "permission_rows", "names"),
        [
            (None, [], ["has no model_id", "ratings table"]),
            ("M_STALE", [], ["'M_STALE' does not appear in the model_permissions table"]),
            (
                _GUARANTOR_MODEL,
                [(_GUARANTOR_MODEL, "institution", "foundation_irb")],
                [f"'{_GUARANTOR_MODEL}' F-IRB or A-IRB for exposure class 'corporate'"],
            ),
        ],
        ids=["null_model_id", "unmatched_model_id", "filter_rejected"],
    )
    def test_internal_only_guarantor_is_declined_and_the_miss_named(
        self,
        regime: str,
        mode: str,
        guarantor_model_id: str | None,
        permission_rows: list[tuple[str, str, str]],
        names: list[str],
    ) -> None:
        # Act
        leg, errors = _run_all(
            _mode_config(regime, mode),
            approach="foundation_irb",
            guarantor_model_id=guarantor_model_id,
            model_permissions=_model_permissions(*permission_rows),
        )

        # Assert
        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == ""
        assert len([e for e in errors if e.code == ERROR_INELIGIBLE_GUARANTOR]) == 1
        crm033 = _crm033(errors)
        assert len(crm033) == 1, [e.message for e in errors]
        message = crm033[0].message
        for name in names:
            assert name in message, message
        assert f"'{_GUARANTOR}' on '{_EXPOSURE}'" in message, message
        assert "1 of them, with no ECAI credit assessment, are declined" in message, message

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("mode", _MODES)
    def test_ecai_rated_guarantor_loses_parameter_substitution_with_a_warning(
        self, regime: str, mode: str
    ) -> None:
        """The reviewer's shape (c): CQS 2 and an internal PD, the rating carries no model id.

        Risk-weight substitution at the CQS 2 weight; not declined, so no CRM013 — and
        before round 4 nothing at all said why parameter substitution was not used.
        """
        leg, errors = _run_all(
            _mode_config(regime, mode),
            approach="foundation_irb",
            cqs=2,
            model_permissions=_model_permissions(),
        )

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert leg["guarantor_approach"][0] == "sa"
        assert [e for e in errors if e.code == ERROR_INELIGIBLE_GUARANTOR] == []
        crm033 = _crm033(errors)
        assert len(crm033) == 1, [e.message for e in errors]
        assert "has no model_id" in crm033[0].message
        assert "0 of them" in crm033[0].message, crm033[0].message

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize(
        "case",
        [
            "covered_model",
            "no_model_permissions",
            "sa_beneficiary",
            "ecai_only_guarantor",
            "ccp_guarantor",
            "airb_restricted",
        ],
    )
    def test_no_warning_where_no_permission_row_decided_the_method(
        self, regime: str, case: str
    ) -> None:
        """Controls: PSM taken; no model permissions; no PSM possible whatever the rows say.

        ``airb_restricted`` is an unsized corporate on an A-IRB-only model row: under
        Basel 3.1 the Art. 147A(1)(e) restriction, not a miss, decides it (the row
        matched); under CRR the row gives PSM.
        """
        kwargs: dict[str, Any] = {
            "approach": "foundation_irb",
            "guarantor_model_id": _GUARANTOR_MODEL,
            "model_permissions": _model_permissions(
                (_GUARANTOR_MODEL, "corporate", "foundation_irb")
            ),
        }
        if case == "no_model_permissions":
            kwargs.update(guarantor_model_id=None, model_permissions=None)
        elif case == "sa_beneficiary":
            kwargs.update(approach="standardised", guarantor_model_id=None)
        elif case == "ecai_only_guarantor":
            kwargs.update(cqs=2, internal_pd=None, guarantor_model_id=None)
        elif case == "ccp_guarantor":
            kwargs.update(guarantor_entity_type="ccp", is_qccp=True, guarantor_model_id=None)
        elif case == "airb_restricted":
            kwargs.update(
                model_permissions=_model_permissions(
                    (_GUARANTOR_MODEL, "corporate", "advanced_irb")
                )
            )

        leg, errors = _run_all(_standardised_mode(regime), **kwargs)

        assert leg.height == 1, "no guaranteed leg - every assertion below would be vacuous"
        assert _crm033(errors) == [], [e.message for e in _crm033(errors)]

    def test_misses_roll_up_per_cause_model_and_class(self) -> None:
        """One warning per (cause, model, class), counting its legs and its declines."""
        # Arrange
        from rwa_calc.engine.crm.guarantor_eligibility import (
            GUARANTOR_MODEL_PERMISSION_MISS,
            record_guarantor_model_permission_misses,
        )

        miss = pl.Struct({"cause": pl.String, "model_id": pl.String, "exposure_class": pl.String})
        frame = pl.DataFrame(
            {
                GUARANTOR_MODEL_PERMISSION_MISS: [
                    {
                        "cause": "unmatched_model_id",
                        "model_id": "M1",
                        "exposure_class": "corporate",
                    },
                    {
                        "cause": "unmatched_model_id",
                        "model_id": "M1",
                        "exposure_class": "corporate",
                    },
                    {"cause": "null_model_id", "model_id": None, "exposure_class": "corporate"},
                    None,
                ],
                "parent_exposure_reference": ["E1", "E2", "E3", "E4"],
                "guarantor_reference": ["G1", "G2", "G3", "G4"],
                "_guarantor_ineligible": [True, False, False, True],
            },
            schema_overrides={GUARANTOR_MODEL_PERMISSION_MISS: miss},
        )
        errors: list[CalculationError] = []

        # Act
        record_guarantor_model_permission_misses(frame, errors)

        # Assert
        assert len(_crm033(errors)) == len(errors) == 2, [e.code for e in errors]
        stale, unkeyed = (e.message for e in errors)
        assert stale.startswith("2 guarantee leg(s)"), stale
        assert "'M1' does not appear" in stale and "1 of them" in stale, stale
        assert "'G1' on 'E1', 'G2' on 'E2'" in stale, stale
        assert unkeyed.startswith("1 guarantee leg(s)") and "has no model_id" in unkeyed
        assert "G4" not in stale + unkeyed
