"""
P1.397 — an internally-rated-only corporate guarantor on the risk-weight route, end to end.

Pipeline wired through ``PipelineOrchestrator`` (loader seal -> hierarchy ->
classifier -> CRM -> IRB calculator -> aggregator -> output floor). No mocking.

The rule. PS1/26 Credit Risk Mitigation (CRR) Part Art. 201(2) admits a corporate
"internally rated by the institution" only "for an exposure where an institution
calculates risk-weighted exposure amounts and expected loss amounts using the
Parameter Substitution Method". Appendix 1 Part 3 sends a Foundation IRB exposure
whose comparable direct exposure to the provider would be Standardised to the
Risk-Weight Substitution Method, where Art. 201(1)(g) asks for an ECAI
assessment. CRR Art. 201(1)(g)(ii) is read per exposure (the P1.227 reading): a
covered part priced at the provider's SA weight is not calculated "under the IRB
Approach". An unrecognised guarantee leaves the exposure on the borrower's own
IRB basis.

Which approach a "comparable direct exposure to the protection provider" gets is
read from the permission source the classifier routes a direct exposure by: the
run's model permissions wherever it has them (in either permission mode), the
``irb_permissions`` class map otherwise.

Shape 1 — declined. An IRB run whose model permissions grant F-IRB to the
borrower's institution model and cover no model of the guarantor. A 1,000,000
drawn loan to an institution (an FSE), PD 3%, senior unsecured, residual maturity
exactly 3y (CRR, reported 2026-06-30) / 2y (Basel 3.1, reported 2027-06-30),
fully guaranteed by a corporate rated only internally (PD 0.5%, no rating model).
A direct exposure to the guarantor would be Standardised, so the guarantee is
risk-weight substitution and the internal rating does not admit it — whatever
the class map says. Before P1.397 the guarantee was recognised: at the
unrated-corporate SA weight (100%) under a class map without the corporate
classes, by parameter substitution under the factory map.

Hand calculation (CRR Art. 153(1); PS1/26 Art. 153(1) without the 1.06; F-IRB
senior FSE LGD 45%, CRR Art. 161(1)(a) / PS1/26 Art. 161(1)(a)):

    A  = (1 - e^(-50 x 0.03)) / (1 - e^(-50))
    R  = 0.12 A + 0.24 (1 - A)                                           = 0.146776
    b  = (0.11852 - 0.05478 ln 0.03)^2                                   = 0.096478
    MA = (1 + (M - 2.5) b) / (1 - 1.5 b)
    RW = 0.45 x (N[(G(0.03) + sqrt(R) G(0.999)) / sqrt(1 - R)] - 0.03) x MA x 12.5 x s
       CRR  (M = 3, s = 1.06): RW = 1.427115 -> RWEA 1,427,115 (was 1,000,000)
       B3.1 (M = 2, s = 1.00): RW = 1.222420 -> RWEA 1,222,420 (was 1,000,000)

Both regimes raise U-TREA, each on its own (LESSONS C7), and the covered part is
reported as an F-IRB institution exposure. The Basel 3.1 output floor does not
bind here; its SA-equivalent leg moves with the decline too: S-TREA 1,000,000
(the guarantor's 100%) -> 1,500,000 (the unrated institution borrower at SCRA
Grade C, 150%). Where the floor binds, the post-floor total can fall instead
(the declined guarantee raises IRB EL and so the EL-shortfall deduction OF-ADJ
subtracts); that is the floor's designed offset, not something this file pins.

Shape 2 — co-guaranteed. The same loan also guaranteed by a CQS 2 corporate: the
declined guarantee is disregarded and the CQS 2 one covers the whole loan at 50%
(500,000), where HEAD gave 750,000.

Shape 3 — recognised. A STANDARDISED run (the API's default mode) whose model
permissions grant F-IRB to one corporate model that rates both the borrower
(PD 3%) and the guarantor (PD 0.5%). The classifier routes a direct exposure to
the guarantor F-IRB in this run, so the guarantee is parameter substitution and
the internal rating admits it:

    RW = LGD x (N[(G(0.005) + sqrt(R) G(0.999)) / sqrt(1 - R)] - 0.005) x MA x 12.5 x s
       CRR  (LGD 45%, M = 3, s = 1.06): RW = 0.799530 -> RWEA 799,530
       B3.1 (LGD 40%, M = 2, s = 1.00): RW = 0.567077 -> RWEA 567,077
         (PS1/26 Art. 161(1)(aa): 40% senior unsecured, non-FSE corporate)

HEAD routed it off the SA-only class map to risk-weight substitution at 100%
(1,000,000); P1.397's first cut declined it with CRM013. Under Basel 3.1 the
output floor binds on it: threshold 60% x 1,000,000 - 12.5 x EL 2,000 = 575,000,
which is the post-floor total (HEAD 1,000,000).

Shape 4 — a model-permission miss. A CQS 2 corporate guarantor with an internal PD
whose rating carries no model id, in an IRB run with model permissions: a direct
exposure to it is Standardised, so the guarantee is risk-weight substitution at
50% (500,000), and CRM033 names the miss. HEAD took parameter substitution off the
class map (RWA falls at PD 1%, rises at PD 0.1%).

The comparable direct exposure (the parity portfolio below) is routed by the
classifier's own steps: the permission row of its IRB class, then the approach
restrictions — every exposure to a CCP Standardised, and under Basel 3.1 no A-IRB
for an institution, a financial sector entity or a large (or unsized) corporate
(PS1/26 Art. 147A(1)(b)/(e)).

References:
- PS1/26 CRM (CRR) Part Art. 201(1)(g), 201(2); Art. 191A(2)(c), Appendix 1 Part 3;
  Art. 193(2A), 235(1)
- CRR Art. 201(1)(g)(i)-(ii), 201(2); Art. 153(1), 161(1)(a); Art. 235(1)
"""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.bundles import AggregatedResultBundle, OutputFloorSummary, RawDataBundle
from rwa_calc.contracts.config import CalculationConfig, IRBPermissions
from rwa_calc.contracts.errors import ERROR_INELIGIBLE_GUARANTOR
from rwa_calc.data.schemas import GUARANTEE_SCHEMA
from rwa_calc.domain.enums import ExposureClass, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import seal_raw_table
from tests.oracle.derivations.formulas import (
    B31_IRB_SCALING_FACTOR,
    CRR_IRB_SCALING_FACTOR,
    correlation_corporate,
    irb_risk_weight_corporate,
)

from .conftest import (
    _rows_to_lazyframe,
    make_counterparty,
    make_facility,
    make_loan,
    make_model_permission,
    make_rating,
    make_raw_data_bundle,
)

# =============================================================================
# SCENARIO CONSTANTS
# =============================================================================

DRAWN: float = 1_000_000.0
BORROWER_PD: float = 0.03
GUARANTOR_PD: float = 0.005
FIRB_SENIOR_FSE_LGD: float = 0.45
LOAN_MATURITY: date = date(2029, 6, 30)

#: F-IRB senior unsecured LGD of a non-FSE corporate: 45% (CRR Art. 161(1)(a)),
#: 40% (PS1/26 Art. 161(1)(aa)).
FIRB_SENIOR_CORPORATE_LGD: dict[str, float] = {"CRR": 0.45, "BASEL_3_1": 0.40}

_BORROWER = "P1397_BANK"
_INTERNAL_GUARANTOR = "P1397_GTOR_INT"
_ECAI_GUARANTOR = "P1397_GTOR_ECAI"
_LOAN = "P1397_LN"
_MODEL_ID = "P1397_INST_MODEL"
_CORPORATE_MODEL_ID = "P1397_CORP_MODEL"
_CORPORATE_BORROWER = "P1397_CORP"

#: The two class maps an IRB run can carry. The run has model permissions, so
#: neither decides the guarantor's route.
_CLASS_MAPS = ["without_corporates", "factory"]

#: (reporting date, residual maturity of the loan in years, IRB scaling factor).
_REGIMES: dict[str, tuple[date, float, float]] = {
    "CRR": (date(2026, 6, 30), 3.0, CRR_IRB_SCALING_FACTOR),
    "BASEL_3_1": (date(2027, 6, 30), 2.0, B31_IRB_SCALING_FACTOR),
}

#: The figure a recognised CQS 2 co-guarantor gives once the declined guarantor
#: is disregarded: it covers the whole loan at 50% (CRR Art. 122 / PS1/26
#: Art. 122(2)).
_CORRECT_CO_GUARANTEED_RWA: float = DRAWN * 0.50

#: Basel 3.1 SA-equivalent RWEA of the loan once the guarantee is declined: the
#: unrated institution borrower at SCRA Grade C, 150% (PS1/26 Art. 121).
_BORROWER_SA_RWA: float = DRAWN * 1.50

#: The output-floor percentage on a 2027 reporting date (PS1/26 Art. 92(5)
#: transitional schedule: 60% in 2027). The floor threshold is
#: ``floor_pct x S-TREA + OF-ADJ``, and with no provisions OF-ADJ is
#: ``-12.5 x IRB EL`` (Art. 92(2A): the EL shortfall deducted from CET1).
B31_FLOOR_PCT_2027: float = 0.60


# =============================================================================
# HELPERS
# =============================================================================


def _config(regime: str, class_map: str = "without_corporates") -> CalculationConfig:
    """IRB run: the factory class map, or F-IRB / A-IRB for every class except corporates."""
    reporting_date = _REGIMES[regime][0]
    if regime == "CRR":
        config = CalculationConfig.crr(
            reporting_date=reporting_date, permission_mode=PermissionMode.IRB
        )
    else:
        config = CalculationConfig.basel_3_1(
            reporting_date=reporting_date, permission_mode=PermissionMode.IRB
        )
    if class_map == "factory":
        return config
    permissions = {
        exposure_class: approaches
        for exposure_class, approaches in config.irb_permissions.permissions.items()  # ty: ignore[missing-union-attribute]
        if exposure_class not in (ExposureClass.CORPORATE, ExposureClass.CORPORATE_SME)
    }
    return dataclasses.replace(config, irb_permissions=IRBPermissions(permissions=permissions))


def _standardised_config(regime: str) -> CalculationConfig:
    """The API's default mode: SA-only class map, IRB only through model permissions."""
    reporting_date = _REGIMES[regime][0]
    if regime == "CRR":
        return CalculationConfig.crr(reporting_date=reporting_date)
    return CalculationConfig.basel_3_1(reporting_date=reporting_date)


def _borrower_rw(regime: str) -> float:
    """The borrower's own F-IRB risk weight, from the article formula."""
    _, maturity, scaling = _REGIMES[regime]
    return irb_risk_weight_corporate(
        pd_value=BORROWER_PD,
        lgd=FIRB_SENIOR_FSE_LGD,
        maturity=maturity,
        correlation=correlation_corporate(BORROWER_PD),
        scaling_factor=scaling,
    )


def _guarantor_psm_rw(regime: str) -> float:
    """The covered part's F-IRB weight at the guarantor's PD (parameter substitution)."""
    _, maturity, scaling = _REGIMES[regime]
    return irb_risk_weight_corporate(
        pd_value=GUARANTOR_PD,
        lgd=FIRB_SENIOR_CORPORATE_LGD[regime],
        maturity=maturity,
        correlation=correlation_corporate(GUARANTOR_PD),
        scaling_factor=scaling,
    )


def _guarantee(reference: str, guarantor: str) -> dict[str, Any]:
    return {
        "guarantee_reference": reference,
        "guarantee_type": "guarantee",
        "guarantor": guarantor,
        "currency": "GBP",
        "maturity_date": date(2030, 12, 31),
        "amount_covered": DRAWN,
        "percentage_covered": None,
        "beneficiary_type": "loan",
        "beneficiary_reference": _LOAN,
        "protection_type": "guarantee",
        "includes_restructuring": True,
    }


def _bundle(*, co_guarantor: bool) -> RawDataBundle:
    """One F-IRB institution loan, guaranteed by an internal-only corporate (and a CQS 2 one)."""
    counterparties = [
        make_counterparty(
            counterparty_reference=_BORROWER,
            entity_type="institution",
            is_financial_sector_entity=True,
        ),
        make_counterparty(counterparty_reference=_INTERNAL_GUARANTOR, entity_type="corporate"),
        make_counterparty(counterparty_reference=_ECAI_GUARANTOR, entity_type="corporate"),
    ]
    ratings = [
        make_rating(
            rating_reference="P1397_R_BANK",
            counterparty_reference=_BORROWER,
            pd=BORROWER_PD,
            model_id=_MODEL_ID,
        ),
        make_rating(
            rating_reference="P1397_R_INT",
            counterparty_reference=_INTERNAL_GUARANTOR,
            pd=GUARANTOR_PD,
        ),
        make_rating(
            rating_reference="P1397_R_ECAI",
            counterparty_reference=_ECAI_GUARANTOR,
            rating_type="external",
            rating_agency="S&P",
            rating_value="A",
            cqs=2,
            pd=None,
        ),
    ]
    bundle = make_raw_data_bundle(
        counterparties=counterparties,
        loans=[
            make_loan(
                loan_reference=_LOAN,
                counterparty_reference=_BORROWER,
                drawn_amount=DRAWN,
                interest=0.0,
                maturity_date=LOAN_MATURITY,
            )
        ],
        facilities=[
            make_facility(
                facility_reference="P1397_FAC", counterparty_reference=_BORROWER, limit=DRAWN
            )
        ],
        model_permissions=[
            make_model_permission(
                model_id=_MODEL_ID, exposure_class="institution", approach="foundation_irb"
            )
        ],
        ratings=ratings,
    )
    rows = [_guarantee("P1397_G_INT", _INTERNAL_GUARANTOR)]
    if co_guarantor:
        rows.append(_guarantee("P1397_G_ECAI", _ECAI_GUARANTOR))
    guarantees = seal_raw_table(_rows_to_lazyframe(rows, GUARANTEE_SCHEMA), "guarantees")
    return dataclasses.replace(bundle, guarantees=guarantees)


def _modelled_guarantor_bundle() -> RawDataBundle:
    """One corporate loan; one F-IRB corporate model rates borrower and guarantor alike."""
    counterparties = [
        make_counterparty(counterparty_reference=_CORPORATE_BORROWER, entity_type="corporate"),
        make_counterparty(counterparty_reference=_INTERNAL_GUARANTOR, entity_type="corporate"),
    ]
    ratings = [
        make_rating(
            rating_reference="P1397_R_CORP",
            counterparty_reference=_CORPORATE_BORROWER,
            pd=BORROWER_PD,
            model_id=_CORPORATE_MODEL_ID,
        ),
        make_rating(
            rating_reference="P1397_R_INT",
            counterparty_reference=_INTERNAL_GUARANTOR,
            pd=GUARANTOR_PD,
            model_id=_CORPORATE_MODEL_ID,
        ),
    ]
    bundle = make_raw_data_bundle(
        counterparties=counterparties,
        loans=[
            make_loan(
                loan_reference=_LOAN,
                counterparty_reference=_CORPORATE_BORROWER,
                drawn_amount=DRAWN,
                interest=0.0,
                maturity_date=LOAN_MATURITY,
            )
        ],
        facilities=[
            make_facility(
                facility_reference="P1397_FAC",
                counterparty_reference=_CORPORATE_BORROWER,
                limit=DRAWN,
            )
        ],
        model_permissions=[
            make_model_permission(
                model_id=_CORPORATE_MODEL_ID, exposure_class="corporate", approach="foundation_irb"
            )
        ],
        ratings=ratings,
    )
    rows = [_guarantee("P1397_G_INT", _INTERNAL_GUARANTOR)]
    guarantees = seal_raw_table(_rows_to_lazyframe(rows, GUARANTEE_SCHEMA), "guarantees")
    return dataclasses.replace(bundle, guarantees=guarantees)


def _run(
    regime: str, *, co_guarantor: bool, class_map: str = "without_corporates"
) -> tuple[pl.DataFrame, AggregatedResultBundle]:
    return _run_bundle(_bundle(co_guarantor=co_guarantor), _config(regime, class_map))


def _run_bundle(
    bundle: RawDataBundle, config: CalculationConfig
) -> tuple[pl.DataFrame, AggregatedResultBundle]:
    result = PipelineOrchestrator().run_with_data(bundle, config)
    frame = result.results
    return (frame.collect() if isinstance(frame, pl.LazyFrame) else frame), result


def _pre_floor_rwa(df: pl.DataFrame) -> float:
    """The IRB RWEA before the Basel 3.1 output floor (CRR has no floor)."""
    column = "rwa_pre_floor" if "rwa_pre_floor" in df.columns else "rwa_final"
    return float(df[column].sum())


def _leg(df: pl.DataFrame, guarantor: str) -> dict[str, Any]:
    legs = df.filter(pl.col("exposure_reference") == f"{_LOAN}__G_{guarantor}")
    assert legs.height == 1, f"no covered leg for {guarantor}: {df['exposure_reference'].to_list()}"
    return legs.row(0, named=True)


def _crm013_for(result: AggregatedResultBundle, guarantor: str) -> list[str]:
    return [
        e.message
        for e in result.errors
        if e.code == ERROR_INELIGIBLE_GUARANTOR and f"'{guarantor}'" in e.message
    ]


def _crm033_for(result: AggregatedResultBundle, guarantor: str) -> list[str]:
    # Imported here so the rest of the file still collects on a tree without CRM033.
    from rwa_calc.contracts.errors import ERROR_GUARANTOR_MODEL_PERMISSION_UNMATCHED

    return [
        e.message
        for e in result.errors
        if e.code == ERROR_GUARANTOR_MODEL_PERMISSION_UNMATCHED and f"'{guarantor}'" in e.message
    ]


def _floor(result: AggregatedResultBundle) -> OutputFloorSummary:
    floor = result.output_floor_summary
    assert floor is not None, "a Basel 3.1 run reports its output floor"
    assert floor.floor_pct == pytest.approx(B31_FLOOR_PCT_2027), (
        "the floor percentage the expected totals are derived with"
    )
    return floor


# =============================================================================
# THE DECLINE — the covered part reverts to the borrower's own F-IRB weight
# =============================================================================


@pytest.mark.parametrize("class_map", _CLASS_MAPS)
@pytest.mark.parametrize("regime", list(_REGIMES))
def test_internal_only_guarantor_on_the_risk_weight_route_is_not_recognised(
    regime: str, class_map: str
) -> None:
    """The run's model permissions cover no model of the guarantor: declined, whatever the map.

    HEAD read the class map instead: without the corporates it recognised the
    guarantee at the unrated-corporate SA weight (100%, reported as a standardised
    corporate exposure); with the factory map, by parameter substitution at the
    guarantor's PD.
    """
    # Arrange
    expected_rw = _borrower_rw(regime)
    assert expected_rw > 1.0, (
        "the borrower's own weight must exceed the guarantor's unrated-corporate SA weight, "
        "or the guarantee is declined as non-beneficial and this test proves nothing"
    )

    # Act
    df, result = _run(regime, co_guarantor=False, class_map=class_map)

    # Assert — the covered part stays an F-IRB institution exposure.
    leg = _leg(df, _INTERNAL_GUARANTOR)
    assert leg["reporting_approach"] == "foundation_irb"
    assert leg["post_crm_exposure_class_guaranteed"] == "institution"
    assert leg["guarantor_approach"] == ""
    assert leg["guarantor_exposure_class"] == ""
    assert leg["risk_weight"] == pytest.approx(expected_rw, rel=1e-6)
    assert _pre_floor_rwa(df) == pytest.approx(DRAWN * expected_rw, rel=1e-6)
    assert len(_crm013_for(result, _INTERNAL_GUARANTOR)) == 1, [e.message for e in result.errors]
    # The method turned on a model-permission miss: the guarantor's rating has no
    # model id, so CRM033 says so (round 4).
    crm033 = _crm033_for(result, _INTERNAL_GUARANTOR)
    assert len(crm033) == 1, [e.message for e in result.errors]
    assert "has no model_id" in crm033[0], crm033[0]


def test_basel_3_1_floor_leg_prices_the_covered_part_at_the_borrower_sa_weight() -> None:
    """S-TREA follows the decline: the borrower's SA weight, not the guarantor's 100%.

    The borrower is an unrated institution with no SCRA grade supplied, which the
    engine treats as SCRA Grade C (PS1/26 Art. 121): 150%. Before P1.397 the covered
    part was priced at the guarantor's unrated-corporate 100% (1,000,000).
    """
    # Act
    df, result = _run("BASEL_3_1", co_guarantor=False)

    # Assert
    floor = result.output_floor_summary
    assert floor is not None
    assert _leg(df, _INTERNAL_GUARANTOR)["sa_rwa"] == pytest.approx(_BORROWER_SA_RWA, rel=1e-9)
    assert floor.s_trea == pytest.approx(_BORROWER_SA_RWA, rel=1e-9)


# =============================================================================
# CO-GUARANTEED — the declined guarantee is disregarded, the CQS 2 one covers all
# =============================================================================


@pytest.mark.parametrize("regime", list(_REGIMES))
def test_co_guaranteed_loan_falls_to_the_eligible_guarantor_alone(regime: str) -> None:
    """Only the CQS 2 guarantee is credit protection, and it covers the whole loan at 50%.

    Each guarantee covers 1,000,000 of a 1,000,000 loan. The internal-only
    guarantor is not an eligible provider (above), so its guarantee is no credit
    protection at all (CRR Art. 194(5) / PS1/26 Art. 194(6)(c)); PS1/26
    Art. 193(2A) also lets a firm disregard any item of protection. The CQS 2
    guarantee alone then covers the loan, and Art. 235(1) prices the covered part
    at the guarantor's weight: 1,000,000 x 50% (CRR Art. 122 / PS1/26
    Art. 122(2)) = 500,000. The engine gets there through the P1.458
    multi-guarantor redistribution, which moves the declined leg's cover onto the
    eligible co-guarantor. Before P1.397 both guarantees were recognised pro rata
    (500,000 x 100% + 500,000 x 50% = 750,000).
    """
    # Act
    df, result = _run(regime, co_guarantor=True)

    # Assert — the gate: one guarantor declined, the other substituted.
    assert _leg(df, _INTERNAL_GUARANTOR)["guarantor_approach"] == ""
    assert _leg(df, _ECAI_GUARANTOR)["guarantor_approach"] == "sa"
    assert len(_crm013_for(result, _INTERNAL_GUARANTOR)) == 1
    assert _crm013_for(result, _ECAI_GUARANTOR) == []
    # Assert — the loan is priced at the eligible guarantor's 50% throughout.
    assert _pre_floor_rwa(df) == pytest.approx(_CORRECT_CO_GUARANTEED_RWA, rel=1e-9)


@pytest.mark.parametrize("class_map", _CLASS_MAPS)
def test_basel_3_1_co_guaranteed_post_floor_total(class_map: str) -> None:
    """The reduction survives the output floor: post-floor 500,000.

    Both legs are SA-substituted at the CQS 2 corporate's 50%, so U-TREA and S-TREA
    are both 500,000; there is no IRB EL, so OF-ADJ is 0 and the threshold is
    60% x 500,000 = 300,000, which does not bind. HEAD: post-floor 750,000 under the
    map without corporates, 533,538 under the factory map (the internal-only
    guarantor by parameter substitution).
    """
    # Act
    _, result = _run("BASEL_3_1", co_guarantor=True, class_map=class_map)

    # Assert
    floor = _floor(result)
    assert floor.u_trea == pytest.approx(_CORRECT_CO_GUARANTEED_RWA, rel=1e-9)
    assert floor.s_trea == pytest.approx(_CORRECT_CO_GUARANTEED_RWA, rel=1e-9)
    assert floor.of_adj == pytest.approx(0.0, abs=1e-6)
    assert floor.floor_threshold == pytest.approx(
        B31_FLOOR_PCT_2027 * _CORRECT_CO_GUARANTEED_RWA, rel=1e-9
    )
    assert floor.total_rwa_post_floor == pytest.approx(_CORRECT_CO_GUARANTEED_RWA, rel=1e-9)


# =============================================================================
# RECOGNISED — a STANDARDISED run whose model permissions cover the guarantor
# =============================================================================


@pytest.mark.parametrize("regime", list(_REGIMES))
def test_modelled_guarantor_in_a_standardised_run_takes_parameter_substitution(
    regime: str,
) -> None:
    """Part 3: a direct exposure to the guarantor is F-IRB in this run -> PSM, admitted.

    The run is STANDARDISED (SA-only class map), but its model permissions make
    both the borrower and a direct exposure to the guarantor F-IRB. HEAD routed the
    guarantee off the class map to risk-weight substitution at 100%; P1.397's first
    cut declined it.
    """
    # Arrange
    expected_rw = _guarantor_psm_rw(regime)
    config = _standardised_config(regime)
    assert config.permission_mode == PermissionMode.STANDARDISED

    # Act
    df, result = _run_bundle(_modelled_guarantor_bundle(), config)

    # Assert
    leg = _leg(df, _INTERNAL_GUARANTOR)
    assert leg["guarantor_approach"] == "irb"
    assert leg["guarantor_exposure_class"] == "corporate"
    assert leg["reporting_approach"] == "foundation_irb"
    assert leg["risk_weight"] == pytest.approx(expected_rw, rel=1e-6)
    assert _pre_floor_rwa(df) == pytest.approx(DRAWN * expected_rw, rel=1e-6)
    assert _crm013_for(result, _INTERNAL_GUARANTOR) == [], [e.message for e in result.errors]


def test_basel_3_1_recognised_guarantee_post_floor_total() -> None:
    """The floor binds on the recognised guarantee: post-floor 575,000, not U-TREA 567,077.

    S-TREA prices the covered part at the guarantor's unrated-corporate 100%
    (1,000,000). IRB EL = 0.5% x 40% x 1,000,000 = 2,000, so OF-ADJ = -12.5 x 2,000
    = -25,000 and the threshold is 60% x 1,000,000 - 25,000 = 575,000 > U-TREA. HEAD:
    post-floor 1,000,000 (risk-weight substitution at 100%, floor not binding).
    """
    # Arrange
    u_trea = DRAWN * _guarantor_psm_rw("BASEL_3_1")
    of_adj = -12.5 * GUARANTOR_PD * FIRB_SENIOR_CORPORATE_LGD["BASEL_3_1"] * DRAWN
    threshold = B31_FLOOR_PCT_2027 * DRAWN + of_adj

    # Act
    _, result = _run_bundle(_modelled_guarantor_bundle(), _standardised_config("BASEL_3_1"))

    # Assert
    floor = _floor(result)
    assert floor.u_trea == pytest.approx(u_trea, rel=1e-6)
    assert floor.s_trea == pytest.approx(DRAWN, rel=1e-9)
    assert floor.of_adj == pytest.approx(of_adj, rel=1e-9)
    assert floor.floor_threshold == pytest.approx(threshold, rel=1e-9)
    assert floor.portfolio_floor_binding is True
    assert floor.total_rwa_post_floor == pytest.approx(threshold, rel=1e-9)


# =============================================================================
# MODEL-PERMISSION MISS — an ECAI-rated guarantor loses parameter substitution
# =============================================================================


def _ecai_and_internal_guarantor_bundle(guarantor_pd: float) -> RawDataBundle:
    """A corporate F-IRB loan guaranteed by a CQS 2 corporate whose internal rating has no model."""
    counterparties = [
        make_counterparty(counterparty_reference=_CORPORATE_BORROWER, entity_type="corporate"),
        make_counterparty(counterparty_reference=_ECAI_GUARANTOR, entity_type="corporate"),
    ]
    ratings = [
        make_rating(
            rating_reference="P1397_R_CORP",
            counterparty_reference=_CORPORATE_BORROWER,
            pd=BORROWER_PD,
            model_id=_CORPORATE_MODEL_ID,
        ),
        make_rating(
            rating_reference="P1397_R_GI",
            counterparty_reference=_ECAI_GUARANTOR,
            pd=guarantor_pd,
        ),
        make_rating(
            rating_reference="P1397_R_GE",
            counterparty_reference=_ECAI_GUARANTOR,
            rating_type="external",
            rating_agency="S&P",
            rating_value="A",
            cqs=2,
            pd=None,
        ),
    ]
    bundle = make_raw_data_bundle(
        counterparties=counterparties,
        loans=[
            make_loan(
                loan_reference=_LOAN,
                counterparty_reference=_CORPORATE_BORROWER,
                drawn_amount=DRAWN,
                interest=0.0,
                maturity_date=LOAN_MATURITY,
            )
        ],
        facilities=[
            make_facility(
                facility_reference="P1397_FAC",
                counterparty_reference=_CORPORATE_BORROWER,
                limit=DRAWN,
            )
        ],
        model_permissions=[
            make_model_permission(
                model_id=_CORPORATE_MODEL_ID, exposure_class="corporate", approach="foundation_irb"
            )
        ],
        ratings=ratings,
    )
    rows = [_guarantee("P1397_G_ECAI", _ECAI_GUARANTOR)]
    guarantees = seal_raw_table(_rows_to_lazyframe(rows, GUARANTEE_SCHEMA), "guarantees")
    return dataclasses.replace(bundle, guarantees=guarantees)


@pytest.mark.parametrize("guarantor_pd", [0.001, 0.01], ids=["pd_0.1pct", "pd_1pct"])
@pytest.mark.parametrize("regime", list(_REGIMES))
def test_unmodelled_internal_rating_routes_an_ecai_rated_guarantor_to_its_sa_weight(
    regime: str, guarantor_pd: float
) -> None:
    """Round-3 review shape (c): IRB run, model permissions, the guarantor's rating has no model.

    A direct exposure to the guarantor is Standardised in this run (no permission
    covers its rating), so the guarantee is risk-weight substitution at the CQS 2
    weight, 50%: 500,000 in both regimes, and post-floor 500,000 under Basel 3.1
    (no IRB EL, threshold 300,000). HEAD took parameter substitution off the class
    map: at PD 1% CRR 1,045,827 / Basel 3.1 764,184 (RWA falls), at PD 0.1%
    CRR 353,142 / Basel 3.1 post-floor 295,000 (RWA rises). CRM033 names the miss.
    """
    # Act
    df, result = _run_bundle(
        _ecai_and_internal_guarantor_bundle(guarantor_pd), _config(regime, "factory")
    )

    # Assert
    leg = _leg(df, _ECAI_GUARANTOR)
    assert leg["guarantor_approach"] == "sa"
    assert leg["risk_weight"] == pytest.approx(0.50, rel=1e-9)
    assert _pre_floor_rwa(df) == pytest.approx(DRAWN * 0.50, rel=1e-9)
    assert _crm013_for(result, _ECAI_GUARANTOR) == []
    crm033 = _crm033_for(result, _ECAI_GUARANTOR)
    assert len(crm033) == 1, [e.message for e in result.errors]
    assert "has no model_id" in crm033[0], crm033[0]
    if regime == "BASEL_3_1":
        assert _floor(result).total_rwa_post_floor == pytest.approx(DRAWN * 0.50, rel=1e-9)


# =============================================================================
# THE COMPARABLE DIRECT EXPOSURE — routed as the classifier routes a direct loan
# =============================================================================
#
# Appendix 1 Part 3 asks which approach the firm "would apply to a comparable
# direct exposure to the protection provider". The classifier answers that for a
# direct loan by keying the model permission on the loan's IRB class: an SME-sized
# corporate is ``corporate_sme``, and under CRR Art. 147(3)-(4) an
# institution-treated RGLA and a non-named MDB are ``institution``. Each guarantor
# below also has a direct loan in the same run, so the run itself says which
# approach a direct exposure to it gets.

_PARITY_BORROWER = "P1397_PB"
_PARITY_BORROWER_MODEL = "P1397_M_BORR"
_SME_REVENUE = 10_000_000.0
_OWN_LGD = 0.40

#: Model id -> (permission class, approach).
_PARITY_MODELS: dict[str, tuple[str, str]] = {
    _PARITY_BORROWER_MODEL: ("corporate", "foundation_irb"),
    "P1397_M_SME": ("corporate_sme", "foundation_irb"),
    "P1397_M_CORP": ("corporate", "foundation_irb"),
    "P1397_M_INST": ("institution", "foundation_irb"),
    "P1397_M_CORP_AIRB": ("corporate", "advanced_irb"),
    "P1397_M_INST_AIRB": ("institution", "advanced_irb"),
}

_MID_REVENUE = 100_000_000.0
_LARGE_REVENUE = 600_000_000.0

#: Guarantor shape -> (counterparty overrides, rating model). Size figures are
#: null unless given.
_PARITY_GUARANTORS: dict[str, tuple[dict[str, Any], str]] = {
    "SME_ON_SME_MODEL": ({"annual_revenue": _SME_REVENUE}, "P1397_M_SME"),
    "SME_ON_CORPORATE_MODEL": ({"annual_revenue": _SME_REVENUE}, "P1397_M_CORP"),
    "NON_SME_ON_CORPORATE_MODEL": ({"annual_revenue": _MID_REVENUE}, "P1397_M_CORP"),
    "NON_SME_ON_SME_MODEL": ({"annual_revenue": _MID_REVENUE}, "P1397_M_SME"),
    "RGLA_INSTITUTION": ({"entity_type": "rgla_institution"}, "P1397_M_INST"),
    "NON_NAMED_MDB": ({"entity_type": "mdb"}, "P1397_M_INST"),
    # Round 4 — the classifier's approach restrictions. An A-IRB-only row: a direct
    # loan to a financial or large corporate (an unsized one read as large) or to an
    # institution cannot be A-IRB under PS1/26 Art. 147A(1)(b)/(e), and there is no
    # F-IRB row, so it is Standardised; CRR has no such restriction.
    "OTHER_CORPORATE_ON_AIRB_MODEL": ({"annual_revenue": _MID_REVENUE}, "P1397_M_CORP_AIRB"),
    "LARGE_CORPORATE_ON_AIRB_MODEL": ({"annual_revenue": _LARGE_REVENUE}, "P1397_M_CORP_AIRB"),
    "UNSIZED_CORPORATE_ON_AIRB_MODEL": ({}, "P1397_M_CORP_AIRB"),
    "FSE_CORPORATE_ON_AIRB_MODEL": (
        {"annual_revenue": _MID_REVENUE, "is_financial_sector_entity": True},
        "P1397_M_CORP_AIRB",
    ),
    "FI_SCALAR_CORPORATE_ON_AIRB_MODEL": (
        {"annual_revenue": _MID_REVENUE, "apply_fi_scalar": True},
        "P1397_M_CORP_AIRB",
    ),
    "INSTITUTION_ON_AIRB_MODEL": ({"entity_type": "institution"}, "P1397_M_INST_AIRB"),
    # Round 4 — every direct exposure to a CCP is Standardised (classify/approach.py),
    # whatever its rating model's rows say, in both regimes.
    "QUALIFYING_CCP": ({"entity_type": "ccp", "is_qccp": True}, "P1397_M_INST"),
    "NON_QUALIFYING_CCP": ({"entity_type": "ccp", "is_qccp": False}, "P1397_M_CORP"),
}

#: Shapes whose expected outcome is the same in both regimes.
_PARITY_COMMON: dict[str, tuple[str, str]] = {
    "SME_ON_SME_MODEL": ("foundation_irb", "irb"),
    "SME_ON_CORPORATE_MODEL": ("standardised", ""),
    "NON_SME_ON_CORPORATE_MODEL": ("foundation_irb", "irb"),
    "NON_SME_ON_SME_MODEL": ("standardised", ""),
    "OTHER_CORPORATE_ON_AIRB_MODEL": ("advanced_irb", "irb"),
    # A qualifying CCP is an Art. 201(1)(h) provider: risk-weight substitution.
    "QUALIFYING_CCP": ("standardised", "sa"),
    # A non-qualifying one is a corporate (Art. 107(2)(b)) rated only internally.
    "NON_QUALIFYING_CCP": ("standardised", ""),
}

#: Expected (direct-loan approach, guarantee route) per regime and shape.
_PARITY_EXPECTED: dict[str, dict[str, tuple[str, str]]] = {
    "CRR": {
        **_PARITY_COMMON,
        "RGLA_INSTITUTION": ("foundation_irb", "irb"),
        "NON_NAMED_MDB": ("foundation_irb", "irb"),
        "LARGE_CORPORATE_ON_AIRB_MODEL": ("advanced_irb", "irb"),
        "UNSIZED_CORPORATE_ON_AIRB_MODEL": ("advanced_irb", "irb"),
        "FSE_CORPORATE_ON_AIRB_MODEL": ("advanced_irb", "irb"),
        "FI_SCALAR_CORPORATE_ON_AIRB_MODEL": ("advanced_irb", "irb"),
        "INSTITUTION_ON_AIRB_MODEL": ("advanced_irb", "irb"),
    },
    "BASEL_3_1": {
        **_PARITY_COMMON,
        # PS1/26 Art. 147(3)(c)-(f) / 147A(1)(a): central government, Standardised.
        "RGLA_INSTITUTION": ("standardised", "sa"),
        "NON_NAMED_MDB": ("standardised", "sa"),
        # PS1/26 Art. 147A(1)(e): F-IRB at most, and no F-IRB row.
        "LARGE_CORPORATE_ON_AIRB_MODEL": ("standardised", ""),
        "UNSIZED_CORPORATE_ON_AIRB_MODEL": ("standardised", ""),
        "FSE_CORPORATE_ON_AIRB_MODEL": ("standardised", ""),
        "FI_SCALAR_CORPORATE_ON_AIRB_MODEL": ("standardised", ""),
        # PS1/26 Art. 147A(1)(b): an institution is an Art. 201(1)(h) provider, so
        # risk-weight substitution rather than a decline.
        "INSTITUTION_ON_AIRB_MODEL": ("standardised", "sa"),
    },
}


def _parity_guarantor(shape: str) -> str:
    return f"P1397_G_{shape}"


def _parity_bundle() -> RawDataBundle:
    """One guaranteed F-IRB corporate loan per shape, and a direct loan to each guarantor."""
    counterparties = [
        make_counterparty(counterparty_reference=_PARITY_BORROWER, entity_type="corporate")
    ]
    ratings = [
        make_rating(
            rating_reference="P1397_R_PB",
            counterparty_reference=_PARITY_BORROWER,
            pd=BORROWER_PD,
            model_id=_PARITY_BORROWER_MODEL,
        )
    ]
    loans: list[dict[str, Any]] = []
    facilities: list[dict[str, Any]] = []
    guarantees: list[dict[str, Any]] = []
    for shape, (overrides, model_id) in _PARITY_GUARANTORS.items():
        guarantor = _parity_guarantor(shape)
        counterparties.append(
            make_counterparty(
                counterparty_reference=guarantor,
                **{
                    "entity_type": "corporate",
                    "annual_revenue": None,
                    "total_assets": None,
                    **overrides,
                },
            )
        )
        ratings.append(
            make_rating(
                rating_reference=f"P1397_R_{shape}",
                counterparty_reference=guarantor,
                pd=GUARANTOR_PD,
                model_id=model_id,
            )
        )
        # The direct loan carries the firm's own LGD estimate, so where its row is
        # A-IRB the classifier's own-LGD test is met and the row decides.
        for loan, obligor, lgd in (
            (f"P1397_LN_{shape}", _PARITY_BORROWER, None),
            (f"P1397_LD_{shape}", guarantor, _OWN_LGD),
        ):
            loans.append(
                make_loan(
                    loan_reference=loan,
                    counterparty_reference=obligor,
                    drawn_amount=DRAWN,
                    interest=0.0,
                    maturity_date=LOAN_MATURITY,
                    lgd=lgd,
                )
            )
            facilities.append(
                make_facility(
                    facility_reference=f"{loan}_FAC", counterparty_reference=obligor, limit=DRAWN
                )
            )
        guarantee = _guarantee(f"P1397_GT_{shape}", guarantor)
        guarantee["beneficiary_reference"] = f"P1397_LN_{shape}"
        guarantees.append(guarantee)
    bundle = make_raw_data_bundle(
        counterparties=counterparties,
        loans=loans,
        facilities=facilities,
        model_permissions=[
            make_model_permission(
                model_id=model_id, exposure_class=exposure_class, approach=approach
            )
            for model_id, (exposure_class, approach) in _PARITY_MODELS.items()
        ],
        ratings=ratings,
    )
    sealed = seal_raw_table(_rows_to_lazyframe(guarantees, GUARANTEE_SCHEMA), "guarantees")
    return dataclasses.replace(bundle, guarantees=sealed)


@pytest.fixture(scope="module")
def parity_runs() -> dict[str, tuple[pl.DataFrame, AggregatedResultBundle]]:
    """The parity portfolio, IRB mode with model permissions, once per regime."""
    return {
        regime: _run_bundle(_parity_bundle(), _config(regime, "factory")) for regime in _REGIMES
    }


@pytest.mark.parametrize("shape", list(_PARITY_GUARANTORS))
@pytest.mark.parametrize("regime", list(_REGIMES))
def test_guarantee_takes_parameter_substitution_exactly_where_a_direct_loan_is_irb(
    parity_runs: dict[str, tuple[pl.DataFrame, AggregatedResultBundle]], regime: str, shape: str
) -> None:
    """Appendix 1 Part 3, read off the same run: PSM iff a direct loan to the guarantor is IRB.

    Round 3 keyed the guarantor's model permission on its SA class: an SME rated on a
    ``corporate_sme`` model was declined with a false CRM013 though a direct loan to it
    is F-IRB (CRR RWEA 1,427,115 instead of 799,530), an SME rated on a ``corporate``
    model took PSM though a direct loan to it is Standardised, and under CRR an
    institution-treated RGLA or non-named MDB took risk-weight substitution though a
    direct loan to it is F-IRB. Round 4 (review finding 2) adds the classifier's
    approach restrictions: round 3 gave PSM to a Basel 3.1 financial / large /
    unsized corporate or institution whose only row is A-IRB, and to a CCP in both
    regimes, though a direct loan to each is Standardised.
    """
    # Arrange
    df, result = parity_runs[regime]
    guarantor = _parity_guarantor(shape)
    expected_direct, expected_route = _PARITY_EXPECTED[regime][shape]

    # Act
    direct = df.filter(pl.col("exposure_reference") == f"P1397_LD_{shape}")
    legs = df.filter(pl.col("exposure_reference") == f"P1397_LN_{shape}__G_{guarantor}")

    # Assert
    assert direct.height == 1 and legs.height == 1, df["exposure_reference"].to_list()
    direct_approach = direct["approach_applied"][0]
    route = legs["guarantor_approach"][0]
    assert direct_approach == expected_direct
    assert route == expected_route
    assert (direct_approach in ("foundation_irb", "advanced_irb")) == (route == "irb")
    assert len(_crm013_for(result, guarantor)) == (1 if route == "" else 0), [
        e.message for e in result.errors
    ]


@pytest.mark.parametrize("regime", list(_REGIMES))
def test_sme_guarantor_on_its_sme_model_prices_the_covered_part_at_its_own_pd(
    parity_runs: dict[str, tuple[pl.DataFrame, AggregatedResultBundle]], regime: str
) -> None:
    """The recognised SME guarantee: the covered leg is F-IRB at the guarantor's PD.

    Round 3 left it at the borrower's own weight (CRR 1.427115). The route and the
    substituted PD are asserted; the risk weight is NOT. PS1/26 Art. 236(1)(a)(i)
    takes the correlation "that would be assigned to a comparable direct exposure
    to the protection provider", which for this GBP 10m-revenue SME carries the
    Art. 153(4) size adjustment (RW about 0.4637 under Basel 3.1, 0.6541 under
    CRR). The engine prices the covered part on the non-SME curve
    (``engine/irb/guarantee.py``: the guarantor's turnover is not carried to the
    parameter-substitution step), RW 0.567077 / 0.799530: a known, conservative
    gap filed as a residual of P1.397, which this test must not pin.
    """
    # Arrange
    df, result = parity_runs[regime]
    guarantor = _parity_guarantor("SME_ON_SME_MODEL")

    # Act
    leg = df.filter(pl.col("exposure_reference") == f"P1397_LN_SME_ON_SME_MODEL__G_{guarantor}")

    # Assert
    assert leg.height == 1
    assert leg["guarantor_approach"][0] == "irb"
    assert leg["reporting_approach"][0] == "foundation_irb"
    assert leg["reporting_pd_post_crm"][0] == pytest.approx(GUARANTOR_PD, rel=1e-9)
    assert _crm013_for(result, guarantor) == []
