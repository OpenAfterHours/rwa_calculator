"""P1.385 end to end: the Art. 62(d) IRB T2 credit reaches OF-ADJ under Basel 3.1.

Pipeline position:
    IRBCalculator (irb_branch seal) -> OutputAggregator
        -> compute_el_portfolio_summary (Art. 159 netting, Art. 62(d) cap)
        -> compute_of_adj / apply_floor_with_impact (Art. 92(2A))

Rule text (read verbatim before this test was written):

- PRA Own Funds (CRR) Part Art. 62(d), as at 1 January 2027 (prarulebook.co.uk):
  "for institutions calculating risk-weighted exposure amounts under Chapter 3 of
  Title II of Part Three CRR, positive amounts, gross of tax effects, resulting from
  the calculation laid down in Articles 158 and 159 of CRR up to 0,6% of
  risk-weighted exposure amounts calculated under Chapter 3 of Title II of Part
  Three CRR." UK CRR Art. 62(d) before its revocation reads the same.
- PS1/26 Art. 92(2A) (ps126app1.pdf p.13-14): "TREA = max {U-TREA; x * S-TREA +
  OF-ADJ} ... OF-ADJ = 12.5 * (IRB T2 - IRB CET1 - GCRA + SA T2); ... IRB T2 =
  amounts calculated in accordance with point (d) of Own Funds (CRR) Part Article
  62". Art. 92(5)(a): x is "60% during the period from 1 January 2027 to 31
  December 2027".

The defect: the cap base summed ``rwa_post_factor``, which the Basel 3.1 IRB and
slotting branches never compute (the ``supporting_factors`` Feature is off, so
``IRBCalculator._apply_supporting_factors`` returns early) and the branch seal
fills with typed nulls. The base summed to 0, the cap was 0, and IRB T2 was 0 on
every Basel 3.1 run however large the excess provisions - so OF-ADJ, the floor
threshold and, where the floor binds, TREA were all understated. Pre-fix, on the
book below: ``total_irb_rwa`` 0.0, ``t2_credit`` 0.0, OF-ADJ 0.0, TREA 600,000.

The book is one F-IRB corporate leg built from raw inputs and run through
``PipelineOrchestrator``, so the IRB frame is the sealed production shape (no
hand-pinned ``rwa_post_factor``). Two provision sizes put one case short of the
0.6% clamp and one past it (LESSONS B5). The leg's own RWEA is derived here
independently from the Art. 153(1) formula (M = 1 under Art. 162: a six-month
loan, so the maturity adjustment is exactly 1):

    PD 0.1%, R = 0.12 w + 0.24 (1 - w), w = (1 - e^-0.05) / (1 - e^-50)
    K = LGD [N((G(PD) + sqrt(R) G(0.999)) / sqrt(1 - R)) - PD]
    Basel 3.1: LGD 40% (Art. 161(1)(aa)), no 1.06 scaling -> RWEA 165,955.76
    CRR:       LGD 45% (Art. 161(1)(a)),  x 1.06 scaling  -> RWEA 197,902.25

CRR control: the CRR IRB branch populates ``rwa_post_factor`` (equal to
``rwa_final`` row by row), so CRR was never wrong and its leg CANNOT be reddened
by this item - it is a regression guard that the fix leaves the CRR cap base and
T2 credit where they were, not fail-first evidence (LESSONS C7: recorded, kept
parametrised). CRR has no output floor, so OF-ADJ is asserted for Basel 3.1 only.

S-TREA is derived here as Art. 92(3A)(b)(ii) with Art. 111(1)(a) prices it: the
IRB leg's SA exposure value net of the specific provision, ``(EAD - provision) x
100%``. Until P1.474 the engine priced it gross of the provision (on the IRB
``ead_final``), a conservative deviation this file pinned as such; P1.474 nets it,
and ``test_b31_s_trea_nets_the_specific_provision_like_the_sa_only_run`` holds the
IRB run's S-TREA to an SA-only run of the same book.

References:
- PRA Own Funds (CRR) Part Art. 62(d); UK CRR Art. 62(d)
- PS1/26 Art. 92(2A), 92(5)(a); Art. 159(3)(d)
- src/rwa_calc/engine/aggregator/_el_summary.py::compute_el_portfolio_summary
"""

from __future__ import annotations

import dataclasses
import math
from datetime import date
from statistics import NormalDist
from typing import TYPE_CHECKING

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import make_raw_bundle

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

EAD = 1_000_000.0
PD = 0.001
#: F-IRB senior unsecured LGD for a non-financial corporate, per regime.
FIRB_LGD: dict[str, float] = {"CRR": 0.45, "B31": 0.40}
#: CRR Art. 153(1) 1.06 scaling factor; PS1/26 removes it.
SCALING: dict[str, float] = {"CRR": 1.06, "B31": 1.0}
REPORTING_DATE: dict[str, date] = {"CRR": date(2026, 6, 30), "B31": date(2027, 6, 30)}
#: Art. 62(d) cap rate.
CAP_RATE = 0.006
#: PS1/26 Art. 92(5)(a): x in 2027.
FLOOR_PCT_2027 = 0.60
#: Unrated non-SME corporate: SA 100% (PS1/26 Art. 122(5); Art. 122(8)(a) for the floor).
SA_RISK_WEIGHT = 1.0
#: One provision short of the 0.6% clamp, one past it.
PROVISION_SHORT_OF_CAP = 1_000.0
PROVISION_PAST_CAP = 10_000.0

_N = NormalDist()


def _firb_rwea(regime: str) -> float:
    """Art. 153(1) corporate RWEA at M = 1 (maturity adjustment exactly 1)."""
    lgd = FIRB_LGD[regime]
    weight = (1.0 - math.exp(-50.0 * PD)) / (1.0 - math.exp(-50.0))
    correlation = 0.12 * weight + 0.24 * (1.0 - weight)
    conditional_pd = _N.cdf(
        (_N.inv_cdf(PD) + math.sqrt(correlation) * _N.inv_cdf(0.999)) / math.sqrt(1.0 - correlation)
    )
    k = lgd * conditional_pd - PD * lgd
    return k * 12.5 * EAD * SCALING[regime]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("regime", ["CRR", "B31"])
@pytest.mark.parametrize("provision", [PROVISION_SHORT_OF_CAP, PROVISION_PAST_CAP])
def test_t2_cap_base_is_the_irb_leg_own_rwea(regime: str, provision: float) -> None:
    """``total_irb_rwa`` is the leg's Chapter 3 RWEA and the cap is 0.6% of it.

    Basel 3.1 pre-fix: 0.0 and 0.0 (the base summed an all-null column).
    """
    # Arrange
    rwea = _firb_rwea(regime)

    # Act
    result, irb = _run(regime, provision)

    # Assert
    el = result.el_summary
    assert el is not None
    assert irb["rwa_final"].sum() == pytest.approx(rwea, rel=1e-9), (
        "the leg's own RWEA is not the hand-derived figure - the fixture no longer "
        "states the book the derivation describes"
    )
    assert (float(el.total_irb_rwa), float(el.t2_credit_cap)) == (
        pytest.approx(rwea, rel=1e-9),
        pytest.approx(CAP_RATE * rwea, rel=1e-9),
    )


@pytest.mark.parametrize("regime", ["CRR", "B31"])
@pytest.mark.parametrize("provision", [PROVISION_SHORT_OF_CAP, PROVISION_PAST_CAP])
def test_t2_credit_is_excess_up_to_the_cap(regime: str, provision: float) -> None:
    """IRB T2 = min(Art. 159(3)(d) excess, 0.6% x RWEA).

    Basel 3.1, provision 1,000: excess 600 < cap 995.73 -> 600 (pre-fix 0).
    Basel 3.1, provision 10,000: excess 9,600 > cap -> 995.73 (pre-fix 0).
    """
    # Arrange
    excess = provision - PD * FIRB_LGD[regime] * EAD
    cap = CAP_RATE * _firb_rwea(regime)

    # Act
    result, _irb = _run(regime, provision)

    # Assert
    el = result.el_summary
    assert el is not None
    assert float(el.total_el_excess) == pytest.approx(excess, rel=1e-9)
    assert float(el.t2_credit) == pytest.approx(min(excess, cap), rel=1e-9)


@pytest.mark.parametrize("provision", [PROVISION_SHORT_OF_CAP, PROVISION_PAST_CAP])
def test_b31_irb_t2_credit_reaches_of_adj_and_trea(provision: float) -> None:
    """OF-ADJ = 12.5 x IRB T2 (no shortfall, GCRA and SA T2 zero), and the floor binds.

    OF-ADJ is derived here: 7,500 at provision 1,000 and 12,446.68 at 10,000
    (pre-fix 0.0 on both). The threshold is ``x x S-TREA + OF-ADJ`` with S-TREA
    the Art. 111(1)(a) figure, net of the SCRA (P1.474): 606,900 / 606,446.68
    (607,500 / 612,446.68 while S-TREA was gross of the provision, 600,000 on both
    before P1.385). The floor binds (0.6 x 990,000 = 594,000 >> U-TREA
    165,955.76), so a moved threshold moves TREA.
    """
    # Arrange
    excess = provision - PD * FIRB_LGD["B31"] * EAD
    irb_t2 = min(excess, CAP_RATE * _firb_rwea("B31"))
    of_adj = 12.5 * irb_t2
    s_trea_net_of_scra = (EAD - provision) * SA_RISK_WEIGHT

    # Act
    result, _irb = _run("B31", provision)

    # Assert
    summary = result.output_floor_summary
    assert summary is not None
    assert summary.s_trea == pytest.approx(s_trea_net_of_scra, rel=1e-9), (
        "S-TREA is not the Art. 111(1)(a) figure net of the SCRA"
    )
    assert (summary.floor_pct, summary.portfolio_floor_binding) == (
        pytest.approx(FLOOR_PCT_2027),
        True,
    ), "the floor must bind on this book, or a moved threshold would not move TREA"
    threshold = FLOOR_PCT_2027 * summary.s_trea + of_adj
    assert (
        summary.irb_t2_credit,
        summary.irb_cet1_deduction,
        summary.of_adj,
        summary.floor_threshold,
        summary.total_rwa_post_floor,
    ) == (
        pytest.approx(irb_t2, rel=1e-9),
        pytest.approx(0.0, abs=1e-9),
        pytest.approx(of_adj, rel=1e-9),
        pytest.approx(threshold, rel=1e-9),
        pytest.approx(threshold, rel=1e-9),
    )


@pytest.mark.parametrize("provision", [PROVISION_SHORT_OF_CAP, PROVISION_PAST_CAP])
def test_b31_s_trea_nets_the_specific_provision_like_the_sa_only_run(
    provision: float,
) -> None:
    """S-TREA prices the IRB leg net of its specific provision, as an SA-only run does.

    PS1/26 Art. 92(3A)(b)(ii) computes S-TREA "as if permission to use ... the IRB
    Approach ... has not been granted". So S-TREA cannot depend on whether the
    permission is granted: it is the same book's Standardised Approach RWEA. Art.
    111(1)(a) values that leg at "its accounting value remaining after specific
    credit risk adjustments". The SA control run below therefore gives the rule's
    S-TREA: (EAD - provision) x 100% = 999,000 / 990,000, and the IRB run must give
    the same.

    The IRB leg's ``ead_final`` stays gross (Art. 166A(2); ``engine/crm/
    provisions.py`` sets ``provision_on_drawn`` to 0 for IRB and the SCRA enters
    the Art. 159 pools instead), so ``sa_rwa`` is priced on the CRM stage's
    ``ead_sa_equivalent`` (``engine/crm/sa_equivalent.py``, P1.474). Before P1.474
    it was priced on that gross ``ead_final``: S-TREA read 1,000,000 on both
    provisions, overstated by SCRA x SA RW (1,000 / 10,000), and the threshold and
    TREA by x times that (600 / 6,000 here). This test pinned that gross figure as
    a labelled known deviation until P1.474 corrected it.
    """
    # Arrange
    sa_only = dataclasses.replace(_bundle("B31", provision), model_permissions=None)
    sa_config = CalculationConfig.basel_3_1(
        reporting_date=REPORTING_DATE["B31"], permission_mode=PermissionMode.STANDARDISED
    )

    # Act
    irb_result, _irb = _run("B31", provision)
    sa_result = PipelineOrchestrator().run_with_data(sa_only, sa_config)

    # Assert
    assert sa_result.output_floor_summary is not None
    assert irb_result.output_floor_summary is not None
    assert (
        sa_result.output_floor_summary.s_trea,
        irb_result.output_floor_summary.s_trea,
    ) == (
        pytest.approx((EAD - provision) * SA_RISK_WEIGHT, rel=1e-9),
        pytest.approx((EAD - provision) * SA_RISK_WEIGHT, rel=1e-9),
    ), "the IRB run's S-TREA is not the SA-only run's (EAD - provision) x 100% (P1.474)"


def test_b31_irb_leg_has_the_shape_that_hid_the_defect() -> None:
    """Adequacy: the sealed Basel 3.1 IRB leg carries a null ``rwa_post_factor``.

    The fail-first tests above prove something only while the production frame
    has this shape; a book whose IRB leg populated ``rwa_post_factor`` would have
    been green before the fix (LESSONS C11).
    """
    # Arrange / Act
    _result, irb = _run("B31", PROVISION_SHORT_OF_CAP)

    # Assert
    assert (irb["rwa_post_factor"].null_count(), irb["rwa_final"].null_count()) == (
        irb.height,
        0,
    )


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _run(regime: str, provision: float) -> tuple[AggregatedResultBundle, pl.DataFrame]:
    """Run the one-leg book through ``PipelineOrchestrator``; return the bundle and IRB frame."""
    result = PipelineOrchestrator().run_with_data(_bundle(regime, provision), _config(regime))
    assert result.irb_results is not None
    irb = result.irb_results.collect()
    assert irb.height == 1 and irb["approach_applied"].to_list() == ["foundation_irb"], (
        "the book must hold exactly one F-IRB leg for the derivation to apply"
    )
    return result, irb


def _config(regime: str) -> CalculationConfig:
    """IRB permission mode at a reporting date inside each regime."""
    if regime == "CRR":
        return CalculationConfig.crr(
            reporting_date=REPORTING_DATE[regime], permission_mode=PermissionMode.IRB
        )
    return CalculationConfig.basel_3_1(
        reporting_date=REPORTING_DATE[regime], permission_mode=PermissionMode.IRB
    )


def _bundle(regime: str, provision: float) -> RawDataBundle:
    """One large non-financial corporate, one six-month drawn loan, one specific provision.

    Revenue GBP 600m keeps the obligor out of the SME correlation adjustment in
    both regimes; no own LGD routes the leg to F-IRB; the provision is specific
    (``scra``) on a non-defaulted leg, so Art. 159(1) puts it in pool 'B' and no
    general adjustment reaches the defaulted pool 'D' (P1.210 kept out).
    """
    reporting_date = REPORTING_DATE[regime]
    counterparties = pl.DataFrame(
        {
            "counterparty_reference": ["P1385_CP"],
            "counterparty_name": ["P1385_CP"],
            "entity_type": ["corporate"],
            "country_code": ["GB"],
            "annual_revenue": [600_000_000.0],
            "is_natural_person": [False],
            "is_managed_as_retail": [False],
            "default_status": [False],
        }
    )
    loans = pl.DataFrame(
        {
            "loan_reference": ["P1385_LN"],
            "counterparty_reference": ["P1385_CP"],
            "product_type": ["term_loan"],
            "drawn_amount": [EAD],
            "currency": ["GBP"],
            "value_date": [date(2020, 1, 1)],
            "maturity_date": [date(reporting_date.year, 12, 31)],
            "seniority": ["senior"],
            "is_defaulted": [False],
        }
    )
    ratings = pl.DataFrame(
        {
            "rating_reference": ["P1385_RT"],
            "counterparty_reference": ["P1385_CP"],
            "rating_type": ["internal"],
            "pd": [PD],
            "model_id": ["P1385_MODEL"],
            "rating_date": [date(2020, 1, 1)],
        }
    )
    model_permissions = pl.LazyFrame(
        {
            "model_id": ["P1385_MODEL", "P1385_MODEL"],
            "exposure_class": ["corporate", "corporate"],
            "approach": ["foundation_irb", "advanced_irb"],
        }
    )
    provisions = pl.DataFrame(
        {
            "provision_reference": ["P1385_PROV"],
            "provision_type": ["scra"],
            "ifrs9_stage": [2],
            "currency": ["GBP"],
            "amount": [provision],
            "beneficiary_type": ["loan"],
            "beneficiary_reference": ["P1385_LN"],
        },
        schema_overrides={"ifrs9_stage": pl.Int8},
    )
    return make_raw_bundle(
        counterparties=counterparties,
        loans=loans,
        ratings=ratings,
        model_permissions=model_permissions,
        provisions=provisions,
    )
