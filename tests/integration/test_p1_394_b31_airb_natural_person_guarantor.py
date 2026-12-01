"""
P1.394 — Basel 3.1: a natural person never substitutes on an Advanced IRB exposure.

Pipeline wired end to end through ``PipelineOrchestrator`` (loader seal ->
hierarchy -> classifier -> CRM -> SA-equivalent -> IRB calculator ->
aggregator). No mocking.

The rule. PS1/26 has no counterpart of CRR Art. 108(2) (own-LGD exposures take
CRM under Chapter 3). Credit Risk: General Provisions Art. 108(1) sends all CRM
through CRM Part Art. 191A; for unfunded protection Art. 191A(2)(c) applies the
Appendix 1 Part 3 decision tree, which gives an Advanced IRB exposure the
Risk-Weight Substitution Method (comparable direct exposure to the provider on
SA or slotting), the Parameter Substitution Method (F-IRB), or either the
Parameter Substitution Method or the LGD Adjustment Method (A-IRB). Art. 194
para A1 puts both substitution methods under Art. 194, whose (6)(c) admits
unfunded protection only where "the protection provider is of a kind that is
included in the list of eligible protection providers set out in Article 201",
and Art. 201(1)/(2) ("An institution using the Risk-Weight Substitution Method or
the Parameter Substitution Method may use the following parties ...") name no
natural person. The LGD Adjustment Method (Art. 183) is a branch only where the
firm would apply A-IRB to a comparable direct exposure to the provider, and works
only through the firm's own LGD estimate, which is an input here, not a
substitution.

So under Basel 3.1 the guarantee is declined on both engine routes, with a
CRM013 per covered leg:

- WITH an internal PD the guarantor used to route ``"irb"`` (parameter
  substitution at the person's retail PD and correlation). Declining it can only
  raise IRB RWEA (substitution was applied only where it beat the obligor), and
  it moves expected loss to the obligor's own PD x LGD. This is the change the
  rule requires, and U-TREA is where it shows.
- WITHOUT one it used to route ``"sa"`` (the risk-weight substitution fallback).
  The guarantee was then declined anyway (no SA weight for a retail guarantor),
  and P1.398 already settled the covered leg's IRB exposure value back on the own
  conversion factor, so U-TREA does not move on this route. What moves is the
  output-floor SA-equivalent. The P1.398 cross-approach swap had put the covered
  undrawn amount on the Art. 111 SA factor in the CRM-exit ``ead_final`` that
  ``sa_rwa`` reads, and that is the basis S-TREA needs: PS1/26 Required Level of
  Own Funds Art. 92(3A)(b)(ii) computes it "as if permission to use ... the IRB
  Approach has not been granted". With no route there is no swap, so the leg's
  ``sa_rwa`` now follows the firm's own conversion factor, as it already does on
  every A-IRB leg whose guarantor is not treated under SA. That own-CCF basis is the engine's current S-TREA basis and
  an open defect (P1.474: S-TREA uses the A-IRB own-estimate EAD instead of the
  Art. 111 exposure value). This item widens the P1.474 gap to the declined
  natural-person covered legs; the test below pins the engine's current figures,
  labelled as the defect, and records the Art. 111 figures P1.474 must rebase to.

Shape (every case, after P1.398's): a corporate obligor, PD 0.3%, own LGD 45%;
a 500,000 drawn loan under an 800,000 revolving facility (300,000 undrawn) with
an own conversion factor; the facility 60% guaranteed by an individual.

Exposure value (rule-supported, PS1/26 Art. 166D(1)(a)): a revolving loan
commitment on A-IRB takes the own conversion factor, above the Art. 166D(5)(a)
floor of half the SA factor (0.25) at both 0.30 and 0.80.

Output-floor SA-equivalent (unrated non-SME corporate, PS1/26 Art. 122(2)
Table 6, 100%; pack ``b31_corporate_risk_weights``). The engine's Art. 111 factor
for this facility (``risk_type`` medium_risk) is the pack's ``sa_ccf`` MR entry,
0.50, the factor the P1.398 swap applied before this item:

                 covered undrawn leg                 S-TREA (whole exposure)
                 engine now   Art. 111   before      engine now   Art. 111   before
    own CCF 0.30     54,000     90,000    90,000        590,000    650,000   626,000
    own CCF 0.80    144,000     90,000    90,000        740,000    650,000   686,000

    covered leg = CCF x 300,000 x 0.6      engine now: own CCF; Art. 111: 0.50
    S-TREA      = 500,000 + CCF x 300,000  (all four legs are A-IRB)
    The Art. 111 columns are the P1.474 rebase target.

TREA at the 2027 floor percentage (60%), measured through PipelineOrchestrator,
with every other figure as the engine computes it:

    own CCF 0.30   before 365,643.75   after 344,043.75   Art. 111 S-TREA 380,043.75
    own CCF 0.80   before 408,827.81   after 431,512.50   Art. 111 S-TREA 408,827.81

So on the no-PD route this item moves TREA away from the Art. 92(3A) figure in
both directions (14,400 short -> 36,000 short; exact -> 22,684.69 over), until
P1.474 rebases S-TREA. On the with-PD route S-TREA was already on the own-CCF
basis (590,000 / 740,000 before and after); U-TREA rises (312,846.93 ->
325,957.31; 392,384.29 -> 408,827.81) and OF-ADJ with the lower expected loss
(-39,382.50 -> -9,956.25; -49,395.00 -> -12,487.50), so TREA goes 314,617.50 ->
344,043.75 and 394,605.00 -> 431,512.50.

Expected loss with no substitution: 0.003 x 0.45 x EAD (590,000 -> 796.5;
740,000 -> 999.0); with parameter substitution it was 3,150.6 / 3,951.6.

Control: the same shape under CRR keeps parameter substitution (Art. 108(2),
then Art. 161(3) / 164(2) / 183) and raises no CRM013, so a pack Feature wrongly
switched off under CRR fails here too (LESSONS C7: each regime fails on its own).

References:
- PS1/26 Credit Risk: General Provisions Art. 108(1); CRM Part Art. 191A(2)(c)
  and Appendix 1 Part 3; Art. 194 para A1 and (6)(c); Art. 201(1)/(2); Art. 183
- PS1/26 IRB Part Art. 166D(1)(a) and (5)(a); Required Level of Own Funds
  Art. 92(3A)(b)(ii); open plan item P1.474
- CRR Art. 108(2), 161(3), 164(2), 183
"""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.bundles import OutputFloorSummary, RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.errors import ERROR_INELIGIBLE_GUARANTOR, CalculationError
from rwa_calc.data.schemas import GUARANTEE_SCHEMA
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import seal_raw_table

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

DRAWN: float = 500_000.0
LIMIT: float = 800_000.0
UNDRAWN: float = LIMIT - DRAWN
COVERED_SHARE: float = 0.6
OBLIGOR_PD: float = 0.003
OWN_LGD: float = 0.45
GUARANTOR_PD: float = 0.02

#: PS1/26 Art. 122(2) Table 6, unrated corporate (pack ``b31_corporate_risk_weights``).
SA_RW_UNRATED_CORPORATE: float = 1.00

#: PS1/26 Art. 111 factor for this medium-risk facility (pack ``sa_ccf`` "MR"): the
#: factor the P1.398 swap put the covered leg on before this item, and the one
#: Art. 92(3A)(b)(ii) S-TREA needs on every leg.
SA_CCF_ART_111: float = 0.50

#: P1.474 rebase targets: S-TREA "as if permission to use ... the IRB Approach has
#: not been granted" (Art. 92(3A)(b)(ii)), on the Art. 111 factor, whatever the own CCF.
P1474_COVERED_LEG_SA_RWA: float = (
    SA_CCF_ART_111 * UNDRAWN * COVERED_SHARE * SA_RW_UNRATED_CORPORATE
)  # 90,000
P1474_S_TREA: float = (DRAWN + SA_CCF_ART_111 * UNDRAWN) * SA_RW_UNRATED_CORPORATE  # 650,000

_MODEL_ID: str = "P1394_MODEL"
_GUARANTOR: str = "P1394_GTOR"
_OBLIGOR: str = "P1394_BORR"
_FACILITY: str = "P1394_FAC"

_PARAMETER_SUBSTITUTION = "PD_PARAMETER_SUBSTITUTION"


# =============================================================================
# HELPERS
# =============================================================================


def _config(regime: str) -> CalculationConfig:
    if regime == "CRR":
        return CalculationConfig.crr(
            reporting_date=date(2025, 12, 31), permission_mode=PermissionMode.IRB
        )
    return CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 1), permission_mode=PermissionMode.IRB
    )


def _bundle(*, own_ccf: float, guarantor_pd: float | None) -> RawDataBundle:
    """One A-IRB obligor, one drawn loan under one facility, a 60% personal guarantee.

    The firm holds A-IRB permission for corporates and for retail, so a guarantor
    with an internal PD is one the engine could rate under IRB (the parameter
    substitution route); without one it is unrated.
    """
    counterparties = [
        make_counterparty(counterparty_reference=_OBLIGOR, entity_type="corporate"),
        make_counterparty(counterparty_reference=_GUARANTOR, entity_type="individual"),
    ]
    loans = [
        make_loan(
            loan_reference="P1394_LN",
            counterparty_reference=_OBLIGOR,
            drawn_amount=DRAWN,
            interest=0.0,
            lgd=OWN_LGD,
        )
    ]
    facilities = [
        make_facility(
            facility_reference=_FACILITY,
            counterparty_reference=_OBLIGOR,
            limit=LIMIT,
            risk_type="medium_risk",
            is_revolving=True,
            ccf_modelled=own_ccf,
            lgd=OWN_LGD,
        )
    ]
    guarantor_rating: dict[str, Any] = (
        {"rating_type": "internal", "pd": guarantor_pd, "cqs": None, "model_id": _MODEL_ID}
        if guarantor_pd is not None
        else {
            "rating_type": "external",
            "rating_agency": "S&P",
            "rating_value": "BBB",
            "cqs": None,
            "pd": None,
        }
    )
    ratings = [
        make_rating(
            rating_reference="P1394_R_BORR",
            counterparty_reference=_OBLIGOR,
            pd=OBLIGOR_PD,
            model_id=_MODEL_ID,
        ),
        make_rating(
            rating_reference="P1394_R_GTOR", counterparty_reference=_GUARANTOR, **guarantor_rating
        ),
    ]
    permissions = [
        make_model_permission(
            model_id=_MODEL_ID, exposure_class=exposure_class, approach="advanced_irb"
        )
        for exposure_class in ("corporate", "retail_other")
    ]
    bundle = make_raw_data_bundle(
        counterparties=counterparties,
        loans=loans,
        facilities=facilities,
        model_permissions=permissions,
        ratings=ratings,
    )
    guarantee = _rows_to_lazyframe(
        [
            {
                "guarantee_reference": "P1394_G",
                "guarantee_type": "guarantee",
                "guarantor": _GUARANTOR,
                "currency": "GBP",
                "maturity_date": date(2030, 12, 31),
                "amount_covered": None,
                "percentage_covered": COVERED_SHARE,
                "beneficiary_type": "facility",
                "beneficiary_reference": _FACILITY,
                "protection_type": "guarantee",
                "includes_restructuring": True,
            }
        ],
        GUARANTEE_SCHEMA,
    )
    return dataclasses.replace(bundle, guarantees=seal_raw_table(guarantee, "guarantees"))


def _run(
    regime: str, *, own_ccf: float, guarantor_pd: float | None
) -> tuple[pl.DataFrame, list[CalculationError]]:
    df, crm013, _ = _run_with_floor(regime, own_ccf=own_ccf, guarantor_pd=guarantor_pd)
    return df, crm013


def _run_with_floor(
    regime: str, *, own_ccf: float, guarantor_pd: float | None
) -> tuple[pl.DataFrame, list[CalculationError], OutputFloorSummary | None]:
    result = PipelineOrchestrator().run_with_data(
        _bundle(own_ccf=own_ccf, guarantor_pd=guarantor_pd), _config(regime)
    )
    frame = result.results
    df = frame.collect() if isinstance(frame, pl.LazyFrame) else frame
    crm013 = [e for e in result.errors if e.code == ERROR_INELIGIBLE_GUARANTOR]
    return df, crm013, result.output_floor_summary


def _guarantor_legs(df: pl.DataFrame) -> pl.DataFrame:
    legs = df.filter(pl.col("exposure_reference").str.contains("__G_"))
    assert legs.height == 2, "the guarantee did not split the loan and the undrawn leg"
    return legs


def _remainder_legs(df: pl.DataFrame) -> pl.DataFrame:
    return df.filter(pl.col("exposure_reference").str.ends_with("__REM"))


def _undrawn_guarantor_leg(df: pl.DataFrame) -> dict[str, Any]:
    legs = _guarantor_legs(df).filter(pl.col("nominal_amount") > 0)
    assert legs.height == 1, "expected exactly one covered off-balance-sheet leg"
    return legs.row(0, named=True)


# =============================================================================
# BASEL 3.1 — declined on both routes
# =============================================================================


@pytest.mark.parametrize("guarantor_pd", [GUARANTOR_PD, None], ids=["with-pd", "no-pd"])
def test_basel31_declines_the_guarantee_with_crm013(guarantor_pd: float | None) -> None:
    """No route, no guarantor class, one CRM013 per covered leg naming the person."""
    # Arrange / Act
    df, crm013 = _run("BASEL_3_1", own_ccf=0.80, guarantor_pd=guarantor_pd)

    # Assert
    legs = _guarantor_legs(df)
    assert set(legs["guarantor_approach"].to_list()) == {""}, legs["guarantor_approach"]
    assert set(legs["guarantor_exposure_class"].to_list()) == {""}
    assert _PARAMETER_SUBSTITUTION not in legs["guarantee_status"].to_list()
    assert len(crm013) == legs.height, [e.message for e in crm013]
    assert all(_GUARANTOR in e.message and "natural person" in e.message for e in crm013)


@pytest.mark.parametrize("own_ccf", [0.30, 0.80])
def test_basel31_declined_covered_leg_keeps_its_own_ccf_exposure_value(own_ccf: float) -> None:
    """Art. 166D(1)(a): the declined leg's IRB exposure value is the own estimate."""
    # Arrange
    own_covered_ead = own_ccf * UNDRAWN * COVERED_SHARE

    # Act
    df, crm013 = _run("BASEL_3_1", own_ccf=own_ccf, guarantor_pd=None)

    # Assert — adequacy: an off-balance-sheet covered leg whose guarantee is declined.
    leg = _undrawn_guarantor_leg(df)
    assert leg["guarantor_approach"] == ""
    assert crm013, "the guarantee was not declined - the leg is not the population under test"

    # Assert — rule-supported: own CCF and the exposure value it gives (P1.398 settled
    # the IRB side here before this item too; this pins that it still does).
    assert leg["ccf_guaranteed"] == pytest.approx(own_ccf, rel=1e-12)
    assert leg["ead_final"] == pytest.approx(own_covered_ead, rel=1e-12)
    assert float(df["ead_final"].sum()) == pytest.approx(DRAWN + own_ccf * UNDRAWN, rel=1e-12)


@pytest.mark.parametrize(
    ("own_ccf", "covered_sa_rwa", "s_trea"),
    [
        # Own estimate below the Art. 111 factor: below the P1.474 target (was 90,000 / 626,000).
        pytest.param(0.30, 54_000.0, 590_000.0, id="own-ccf-below-sa"),
        # Own estimate above the Art. 111 factor: above the P1.474 target (was 90,000 / 686,000).
        pytest.param(0.80, 144_000.0, 740_000.0, id="own-ccf-above-sa"),
    ],
)
def test_basel31_declined_covered_leg_s_trea_on_own_ccf_basis_p1_474_defect(
    own_ccf: float, covered_sa_rwa: float, s_trea: float
) -> None:
    """PINS A KNOWN DEFECT (P1.474): S-TREA reads the own-CCF exposure value.

    PS1/26 Art. 92(3A)(b)(ii) computes S-TREA "as if permission to use ... the IRB
    Approach has not been granted", i.e. on the Art. 111 factor. Before this item the
    P1.398 swap kept this covered leg on it (``sa_rwa`` 90,000); with the guarantee
    declined at the router there is no swap, so the leg joins the A-IRB legs already on
    the engine's own-CCF basis. When P1.474 rebases S-TREA these assertions must move
    to ``P1474_COVERED_LEG_SA_RWA`` (90,000) and ``P1474_S_TREA`` (650,000) at BOTH own
    estimates; until then they pin the figures the engine reports.
    """
    # Arrange
    own_covered_ead = own_ccf * UNDRAWN * COVERED_SHARE

    # Act
    df, crm013, floor = _run_with_floor("BASEL_3_1", own_ccf=own_ccf, guarantor_pd=None)

    # Assert — adequacy: a declined off-balance-sheet covered leg and a floor summary.
    leg = _undrawn_guarantor_leg(df)
    assert leg["guarantor_approach"] == ""
    assert crm013, "the guarantee was not declined - the leg is not the population under test"
    assert floor is not None, "no output-floor summary on a Basel 3.1 IRB run"

    # Assert — the engine's current S-TREA basis (own CCF), not the Art. 92(3A) one.
    assert covered_sa_rwa == pytest.approx(own_covered_ead * SA_RW_UNRATED_CORPORATE)
    assert leg["sa_rwa"] == pytest.approx(covered_sa_rwa, rel=1e-12)
    assert float(df["sa_rwa"].sum()) == pytest.approx(s_trea, rel=1e-12)
    assert floor.s_trea == pytest.approx(s_trea, rel=1e-12)

    # Assert — the P1.474 gap (Art. 92(3A) target minus engine) is the conversion-factor
    # difference on the undrawn amount alone: short at 0.30 (+60,000), over at 0.80 (-90,000).
    ccf_gap = SA_CCF_ART_111 - own_ccf
    assert P1474_COVERED_LEG_SA_RWA - leg["sa_rwa"] == pytest.approx(
        ccf_gap * UNDRAWN * COVERED_SHARE * SA_RW_UNRATED_CORPORATE, rel=1e-12
    )
    assert P1474_S_TREA - floor.s_trea == pytest.approx(
        ccf_gap * UNDRAWN * SA_RW_UNRATED_CORPORATE, rel=1e-12
    )


@pytest.mark.parametrize("own_ccf", [0.30, 0.80])
def test_basel31_with_pd_leg_keeps_the_obligors_own_airb_parameters(own_ccf: float) -> None:
    """No parameter substitution: the covered legs carry the obligor's RW and PD x LGD."""
    # Arrange
    ead = DRAWN + own_ccf * UNDRAWN

    # Act
    df, _ = _run("BASEL_3_1", own_ccf=own_ccf, guarantor_pd=GUARANTOR_PD)

    # Assert
    legs = _guarantor_legs(df)
    own_rw = _remainder_legs(df)["risk_weight"].unique().to_list()
    assert len(own_rw) == 1, f"the obligor's remainder legs disagree on their RW: {own_rw}"
    assert legs["risk_weight"].to_list() == pytest.approx([own_rw[0]] * legs.height, rel=1e-12)
    assert float(df["expected_loss"].sum()) == pytest.approx(OBLIGOR_PD * OWN_LGD * ead, rel=1e-12)


# =============================================================================
# CRR CONTROL — Art. 108(2) keeps Chapter 3 recognition
# =============================================================================


def test_crr_airb_beneficiary_keeps_parameter_substitution() -> None:
    """CRR Art. 108(2) -> Art. 161(3) / 164(2) / 183: no Art. 201 gate, no CRM013."""
    # Arrange / Act
    df, crm013 = _run("CRR", own_ccf=0.80, guarantor_pd=GUARANTOR_PD)

    # Assert
    legs = _guarantor_legs(df)
    assert set(legs["guarantor_approach"].to_list()) == {"irb"}
    assert set(legs["guarantee_status"].to_list()) == {_PARAMETER_SUBSTITUTION}
    assert crm013 == [], [e.message for e in crm013]
