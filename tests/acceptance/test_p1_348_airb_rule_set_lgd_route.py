"""P1.348 through the real pipeline: rule-set-LGD receivables take the rule's route.

Pipeline position:
    RawDataBundle -> PipelineOrchestrator -> AggregatedResultBundle (IRB rows)

Rule text (verbatim):
    PS1/26 Art. 151(7)(b): "An institution permitted to use the Advanced IRB Approach
    shall, for exposures within the scope of the permission, provide its own estimates
    of LGDs in accordance with Section 6, except where the institution uses LGD values
    in accordance with Article 161(2) or points (b) or (c) of Article 164(1) ..."
    PS1/26 Art. 161(2)(a): "An institution using the Advanced IRB Approach shall apply
    the LGD value in: (i) point (e) of paragraph 1 where PD is determined in accordance
    with point (a) of Article 160(2) ..."; Art. 161(1)(e): "40%".
    PS1/26 Art. 161(1)(g) / 161(2)(a)(iii): "for dilution risk of purchased corporate
    receivables where PD is determined in accordance with the first sentence of Article
    160(6): 100%"; Art. 160(6): "... set PD equal to the EL estimate of the institution
    for dilution risk."
    CRR Art. 161(2): "For dilution and default risk if an institution has received
    permission from the competent authority to use own LGD estimates for corporate
    exposures pursuant to Article 143 and it can decompose its EL estimates for
    purchased corporate receivables into PDs and LGDs in a manner the competent
    authority considers to be reliable, the LGD estimate for purchased corporate
    receivables may be used."; CRR Art. 161(1)(e): "for senior purchased corporate
    receivables exposures where an institution is not able to estimate PDs ...: 45 %";
    CRR Art. 161(1)(g): "for dilution risk of purchased corporate receivables: 75 %";
    CRR Art. 160(6): "For dilution risk of purchased corporate receivables, PD shall be
    set equal to the EL estimate of the institution for dilution risk."
    CRR Art. 163(3) / PS1/26 Art. 163(3)(a): "For dilution risk of purchased receivables
    PD shall be set equal to EL estimates for dilution risk."; CRR Art. 164(1): "For
    dilution risk of purchased receivables, an LGD value of 75 % shall be used."; PS1/26
    Art. 164(1)(b): "... 100% where PD is determined in accordance with point (a) of
    Article 163(3)."

The model-permission path required an OWN LGD for A-IRB, so these rows fell to the
Standardised Approach on an A-IRB-only permission (1,000,000 at the SA weight), or to
F-IRB where an F-IRB permission also matched, silently. Scenario: a GBP 1,000,000
senior purchased corporate receivable with no obligor PD and no LGD, PD from
Art. 160(2)(a) (EL / LGD(e)); a GBP 1,000,000 corporate dilution receivable; and a
GBP 100,000 retail dilution receivable on a rating PD of 0.1% or 2%. Residual maturity
exactly 1.0 year, so the Art. 153(1) maturity adjustment is 1.

- Purchased corporate receivables on a derived PD, both regimes, either permission
  map: A-IRB at the Art. 161(1)(e)/(g) value (PS1/26 Art. 161(2)(a); CRR Art. 161(2),
  the counterpart of PS1/26 Art. 151(7)(b)'s exception), with no CLS017.
- Both regimes: a FIRM-supplied or obligor PD is not an Art. 160(2)/(6) derivation, so
  a row on one with no LGD is demoted and named, whatever the EL estimate says.
- Corporate dilution risk on an obligor PD (0.1%): the A-IRB rung does not supply the
  (g) LGD in either regime (the PD is not the dilution EL), so the row stays on SA
  (A-IRB-only), named by CLS017. Round 2 of this item put the B31 row on A-IRB at PD
  0.1% / LGD 100% — 414,889.40 pre-floor, 587,500.00 post-floor, 41% below SA. On an
  A-IRB + F-IRB map the regimes differ on the F-IRB LGD alone: CRR Art. 161(1)(g) has
  no PD condition, so the CRR row stays on F-IRB at 75%, unnamed (its PD is residual
  (a) — not pinned here); the B31 row lands on F-IRB, named.
- Retail dilution risk on a rating PD, obligor managed as retail: no retail PD is
  derived, so in BOTH regimes the row's PD is the obligor's, not the Art. 163(3) PD, and
  the row stays on SA at 75,000, named by CLS017 — on the model path, and on an org-wide
  full-IRB permission (no model_permissions table, so the org-wide path really runs;
  the managed-as-retail-without-LGD rung), with or without an ``el_dilution_estimate``.
  Round 3 put the B31 model-path row on A-IRB at PD 0.1% / LGD 100% (41,488.94
  pre-floor, 43,750.00 post-floor); round 4 put the CRR model-path row on A-IRB at PD
  0.1% / LGD 75% (32,983.71) with no error.

Not asserted here (P1.348 residual (d)): on the org-wide path an obligor NOT managed as
retail never meets the LGD gate, and a subtype row on a non-derived PD stays on A-IRB at
the supervisory subtype LGD with no error, before and after this item (CRR retail
dilution 32,983.71 against SA 75,000; B31 corporate dilution on a 0.1% obligor PD
414,889.40 pre-floor / 587,500.00 post-floor against SA 1,000,000). No test pins it.

An obligor in default (``TestDefaultedReceivable``): Art. 160(3) sets its PD at 100%, so
the derived PD is not the one the receivables LGD pairs with, and the row keeps its
pre-P1.348 route on the model path — SA 1,500,000, or F-IRB 0 with EL 450,000 (CRR) /
400,000 (B31) — named by CLS017. On the org-wide path it stays on A-IRB at K = LGD, EL 0
(P1.348 residual (f)); that test asserts no route, RWA or EL, so it does not pin it.

Hand calculation (``tests/oracle/derivations/formulas.py``, no ``rwa_calc`` import):

    CRR  senior, EL 0.04%: PD 0.04/45 = 0.0889%, LGD 45%, A-IRB -> RWA 181,876.79
    CRR  senior, EL 0.90%: PD 0.90/45 = 2.00%,   LGD 45%, A-IRB -> RWA 1,015,169.41
    B31  senior, EL 0.04%: PD 0.04/40 = 0.10%,   LGD 40%  -> RWEA pre-floor 165,955.76
    B31  senior, EL 0.90%: PD 0.90/40 = 2.25%,   LGD 40%  -> RWEA pre-floor 886,347.61
    CRR  corp dilution, EL 1%: PD 1%, LGD 75%,  A-IRB -> RWA 1,294,584.74
    B31  corp dilution, EL 1%: PD 1%, LGD 100%        -> RWEA pre-floor 1,628,408.48
    CRR / B31 retail dilution, rating PD 0.1% / 2%     -> SA 75,000, CLS017

On an A-IRB + F-IRB map the CRR senior and dilution rows were already on F-IRB at the
same LGD and PD, so their RWA does not move (181,876.79 / 1,015,169.41 / 1,294,584.74
there too) — unless the firm makes the CRR Art. 162(1) fixed-maturity election, under
which the F-IRB row took M = 2.5 and the A-IRB row takes its Art. 162(2) M
(``TestCrrFixedMaturityElection``: 293,390.18 -> 404,903.56 at 4 years, -> 181,876.79 at
1 year). On an A-IRB-only map they leave SA (1,000,000). The senior route is
RWA-reducing at both measured PDs under Basel 3.1 (165,955.76 at EL 0.04%, 886,347.61 at
EL 0.90%, -11.4%) and at the low PD under CRR (181,876.79), and increasing under CRR at
EL 0.90% (1,015,169.41, +1.5%). The corporate dilution route (LGD 75% CRR / 100% B31)
increases it in both regimes (1,294,584.74 / 1,628,408.48 at EL 1%).

The managed-as-retail-without-LGD rung holds a row whose obligor is managed as retail on SA
for want of an own LGD, and has no Art. 147(5)(a) natural-person / SME limb, so a derived-PD
receivable whose obligor is managed as retail splits on the obligor:

- An SME meets Art. 147(5)(a)(ii): with an own LGD the row is retail, whose default-risk LGD
  is an own estimate (CRR Art. 164(1); PS1/26 Art. 164(1)(a)), so it stays on SA on every
  permission map, F-IRB-only maps included — ``TestManagedAsRetailReceivable``. CLS017 names
  such a row only where an own LGD would have taken it to A-IRB, judged on the retail class
  that LGD gives it (``reclassify_corporate_to_retail``): not an SME's derived-PD
  receivable, whose PD is derived on a corporate class only, and a firm-PD row only where
  the retail class holds an A-IRB permission (at PD 1%, CRR 36,966.69 / Basel 3.1 45,772.72
  with the LGD, against SA 57,142.50 / 75,000.00 without it).
- A non-SME fails (a)(ii), so the row is a purchased corporate receivable with an own LGD or
  without, and passes the rung to A-IRB at the rule's LGD wherever the A-IRB rung takes it:
  EAD 100,000, EL 0.04%, CRR 100,000.00 -> 18,187.68; Basel 3.1 100,000.00 -> 16,595.58
  pre-floor, 59,500.00 post-floor, no CLS017 — ``TestNonSmeManagedAsRetailReceivable``. On an
  F-IRB-only map it keeps its SA route (general routing unchanged; residual (g)).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.bundles import OutputFloorSummary
from rwa_calc.contracts.config import CalculationConfig, IRBPermissions, PermissionMode
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import COUNTERPARTY_SCHEMA, LOAN_SCHEMA, RATINGS_SCHEMA
from rwa_calc.domain.enums import ApproachType, ExposureClass
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import make_raw_bundle
from tests.oracle.derivations import formulas as oracle

_MODEL = "M_P1348"
_REPORTING_DATE = {"crr": date(2025, 12, 31), "b31": date(2027, 12, 31)}
# 365 days after each reporting date: a residual maturity of exactly 1.0 year.
_MATURITY_DATE = {"crr": date(2026, 12, 31), "b31": date(2028, 12, 30)}
_SCALING = {"crr": oracle.CRR_IRB_SCALING_FACTOR, "b31": oracle.B31_IRB_SCALING_FACTOR}

_CORPORATE_EAD = 1_000_000.0
_RETAIL_EAD = 100_000.0
# Art. 161(1)(e) senior purchased-receivables LGD and Art. 164(1) retail dilution LGD.
_LGD_SENIOR = {"crr": 0.45, "b31": 0.40}
_LGD_DILUTION = {"crr": 0.75, "b31": 1.00}

_EL_LOW = 0.0004
_EL_HIGH = 0.009
_RETAIL_PD_LOW = 0.001
_RETAIL_PD_HIGH = 0.02
# Corporate dilution: the pool's EL estimate for dilution risk, and a rated pool
# counterparty's own (obligor default) PD, which wins the Art. 160(6) coalesce.
_EL_DILUTION = 0.01
_OBLIGOR_PD = 0.001

_EXPECTED_SENIOR = {
    ("crr", _EL_LOW): 181_876.79,
    ("crr", _EL_HIGH): 1_015_169.41,
    ("b31", _EL_LOW): 165_955.76,
    ("b31", _EL_HIGH): 886_347.61,
}
# The retail SA weight (75%) the retail dilution row keeps in both regimes.
_RETAIL_SA_RWA = 75_000.0
_CORPORATE_DILUTION_EL_ROUTE = {"crr": 1_294_584.74, "b31": 1_628_408.48}
# CRR reports no output floor, so its pre-floor figure is ``rwa_final``.
_RWA_PRE_FLOOR = {"crr": "rwa_final", "b31": "rwa_pre_floor"}
_PERMISSION_MAPS = {
    "airb": ("advanced_irb",),
    "airb+firb": ("advanced_irb", "foundation_irb"),
}

REGIMES = ["crr", "b31"]


def _config(
    regime: str,
    *,
    orgwide: bool = False,
    firb_fixed_maturity: bool = False,
    orgwide_permissions: IRBPermissions | None = None,
) -> CalculationConfig:
    """Model permissions (PermissionMode.IRB), or an org-wide permission map.

    The org-wide map is ``orgwide_permissions``, or the full-IRB map when that is None.
    ``firb_fixed_maturity`` is the CRR Art. 162(1) election (CRR factory only: PS1/26
    Art. 162(1) is left blank).
    """
    if regime == "crr" and not orgwide:
        return CalculationConfig.crr(
            reporting_date=_REPORTING_DATE[regime],
            permission_mode=PermissionMode.IRB,
            firb_fixed_maturity=firb_fixed_maturity,
        )
    factory = CalculationConfig.crr if regime == "crr" else CalculationConfig.basel_3_1
    if not orgwide:
        return factory(reporting_date=_REPORTING_DATE[regime], permission_mode=PermissionMode.IRB)
    if orgwide_permissions is None:
        orgwide_permissions = (
            IRBPermissions.full_irb() if regime == "crr" else IRBPermissions.full_irb_b31()
        )
    return replace(
        factory(reporting_date=_REPORTING_DATE[regime]), irb_permissions=orgwide_permissions
    )


def _run(
    regime: str,
    *,
    entity_type: str,
    exposure_class: str,
    subtype: str,
    drawn: float,
    pd_value: float | None = None,
    el_estimate: float | None = None,
    el_dilution_estimate: float | None = None,
    approaches: tuple[str, ...] = ("advanced_irb",),
    orgwide: bool = False,
    managed_as_retail: bool | None = None,
    annual_revenue: float | None = None,
    maturity_date: date | None = None,
    firb_fixed_maturity: bool = False,
    defaulted: bool = False,
) -> tuple[dict, list[str]]:
    """One loan on a model permission (A-IRB-only by default) or the org-wide full-IRB
    map; return its row and error codes."""
    row, codes, _summary = _run_with_floor(
        regime,
        entity_type=entity_type,
        exposure_class=exposure_class,
        subtype=subtype,
        drawn=drawn,
        pd_value=pd_value,
        el_estimate=el_estimate,
        el_dilution_estimate=el_dilution_estimate,
        approaches=approaches,
        orgwide=orgwide,
        managed_as_retail=managed_as_retail,
        annual_revenue=annual_revenue,
        maturity_date=maturity_date,
        firb_fixed_maturity=firb_fixed_maturity,
        defaulted=defaulted,
    )
    return row, codes


def _run_with_floor(
    regime: str,
    *,
    entity_type: str,
    exposure_class: str,
    subtype: str,
    drawn: float,
    pd_value: float | None,
    el_estimate: float | None,
    el_dilution_estimate: float | None,
    approaches: tuple[str, ...],
    orgwide: bool,
    managed_as_retail: bool | None,
    annual_revenue: float | None,
    maturity_date: date | None,
    firb_fixed_maturity: bool,
    orgwide_permissions: IRBPermissions | None = None,
    defaulted: bool = False,
    lgd: float | None = None,
    model_permission_rows: tuple[tuple[str, str], ...] | None = None,
) -> tuple[dict, list[str], OutputFloorSummary | None]:
    """``_run`` plus the run's Basel 3.1 output-floor summary (None under CRR).

    ``lgd`` is the loan's own LGD (None: no own estimate). ``model_permission_rows``
    are (exposure_class, approach) rows that replace the ``exposure_class`` x
    ``approaches`` model permissions.

    ``managed_as_retail`` defaults to True for a natural person and False for a
    corporate; ``annual_revenue`` to GBP 100m for a corporate (no SME, no Art. 147A
    cut) and None otherwise; ``maturity_date`` to one year after the reporting date.
    ``defaulted`` is the counterparty's ``default_status`` (CRR Art. 178).
    """
    corporate = entity_type == "corporate"
    if managed_as_retail is None:
        managed_as_retail = not corporate
    if annual_revenue is None and corporate:
        annual_revenue = 100_000_000.0
    counterparties = pl.DataFrame(
        [
            {
                "counterparty_reference": "CP_P1348",
                "counterparty_name": "P1.348 receivables pool",
                "entity_type": entity_type,
                "country_code": "GB",
                "default_status": defaulted,
                "is_managed_as_retail": managed_as_retail,
                # Default above the SME tests, below the PS1/26 Art. 147A GBP 440m cut.
                "annual_revenue": annual_revenue,
                "total_assets": 500_000_000.0 if corporate else None,
            }
        ],
        schema_overrides=dtypes_of(COUNTERPARTY_SCHEMA),
    )
    loans = pl.DataFrame(
        [
            {
                "loan_reference": "LN_P1348",
                "counterparty_reference": "CP_P1348",
                "currency": "GBP",
                "value_date": date(_REPORTING_DATE[regime].year, 1, 1),
                "maturity_date": maturity_date or _MATURITY_DATE[regime],
                "drawn_amount": drawn,
                "interest": 0.0,
                "seniority": "senior",
                "lgd": lgd,
                "purchased_receivables_subtype": subtype,
                "el_estimate": el_estimate,
                "el_dilution_estimate": el_dilution_estimate,
            }
        ],
        schema_overrides=dtypes_of(LOAN_SCHEMA),
    )
    ratings = pl.DataFrame(
        [
            {
                "rating_reference": "RTG_P1348",
                "counterparty_reference": "CP_P1348",
                "rating_type": "internal",
                "pd": pd_value,
                "rating_date": _REPORTING_DATE[regime],
                "model_id": _MODEL,
            }
        ],
        schema_overrides=dtypes_of(RATINGS_SCHEMA),
    )
    # The classifier takes the model-permission path whenever a model_permissions
    # table is present (``engine/classify/classifier.py``: ``has_model_permissions =
    # data.model_permissions is not None``) and then ignores ``config.irb_permissions``,
    # so an org-wide run must carry none.
    if model_permission_rows is None:
        model_permission_rows = tuple((exposure_class, approach) for approach in approaches)
    model_permissions = (
        None
        if orgwide
        else pl.DataFrame(
            {
                "model_id": [_MODEL] * len(model_permission_rows),
                "exposure_class": [row[0] for row in model_permission_rows],
                "approach": [row[1] for row in model_permission_rows],
            }
        )
    )
    bundle = make_raw_bundle(
        counterparties=counterparties,
        loans=loans,
        ratings=ratings,
        model_permissions=model_permissions,
    )
    config = _config(
        regime,
        orgwide=orgwide,
        firb_fixed_maturity=firb_fixed_maturity,
        orgwide_permissions=orgwide_permissions,
    )
    result = PipelineOrchestrator().run_with_data(bundle, config)
    (row,) = result.results.collect().to_dicts()
    return row, [error.code for error in result.errors], result.output_floor_summary


def _senior_rw(regime: str, el_estimate: float) -> float:
    """Art. 153(1) RW at the Art. 160(2)(a) PD (EL / LGD(e)) and the Art. 161(1)(e) LGD."""
    pd_value = el_estimate / _LGD_SENIOR[regime]
    return oracle.irb_risk_weight_corporate(
        pd_value=pd_value,
        lgd=_LGD_SENIOR[regime],
        maturity=1.0,
        correlation=oracle.correlation_corporate(pd_value),
        scaling_factor=_SCALING[regime],
    )


class TestSeniorPurchasedCorporateReceivable:
    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("permission_map", ["airb", "airb+firb"])
    @pytest.mark.parametrize("el_estimate", [_EL_LOW, _EL_HIGH], ids=["low_pd", "high_pd"])
    def test_derived_pd_lands_on_airb_at_the_art_161_1_e_lgd(
        self, regime: str, permission_map: str, el_estimate: float
    ) -> None:
        # Arrange
        expected_rw = _senior_rw(regime, el_estimate)

        # Act
        row, codes = _run(
            regime,
            entity_type="corporate",
            exposure_class="corporate",
            subtype="senior",
            drawn=_CORPORATE_EAD,
            el_estimate=el_estimate,
            approaches=_PERMISSION_MAPS[permission_map],
        )

        # Assert — pre-P1.348: standardised at 1,000,000 (A-IRB-only) or foundation_irb
        # (A-IRB + F-IRB), with no error naming it; round 4 kept CRR there
        assert row["approach_applied"] == "advanced_irb"
        assert row["maturity"] == pytest.approx(1.0, abs=1e-12)
        assert row["lgd_floored"] == pytest.approx(_LGD_SENIOR[regime], abs=1e-12)
        rwa = row[_RWA_PRE_FLOOR[regime]]
        assert rwa == pytest.approx(expected_rw * _CORPORATE_EAD, abs=0.01)
        assert rwa == pytest.approx(_EXPECTED_SENIOR[(regime, el_estimate)], abs=0.01)
        assert "CLS017" not in codes


class TestFirmPdReceivableWithoutLgd:
    @pytest.mark.parametrize("regime", REGIMES)
    def test_firm_pd_senior_receivable_stays_on_sa_and_is_named(self, regime: str) -> None:
        """Art. 161(2)(a)(i) binds the LGD to a PD "determined in accordance with point
        (a) of Article 160(2)" (CRR Art. 161(1)(e): where the institution "is not able
        to estimate PDs"); a firm PD of 0.1% is not that, so no LGD is supplied."""
        row, codes = _run(
            regime,
            entity_type="corporate",
            exposure_class="corporate",
            subtype="senior",
            drawn=_CORPORATE_EAD,
            pd_value=0.001,
        )

        assert row["approach_applied"] == "standardised"
        assert row["rwa_final"] == pytest.approx(_CORPORATE_EAD, abs=0.01)
        assert "CLS017" in codes


class TestRetailDilutionReceivable:
    """CRR Art. 163(3) / PS1/26 Art. 163(3)(a) set the dilution PD equal to the EL
    estimates for dilution risk, and the supervisory dilution LGD (CRR Art. 164(1) 75%,
    PS1/26 Art. 164(1)(b) 100%) goes with that PD. The rating PD is the obligor's
    default PD, not that, and no retail PD is derived."""

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("orgwide", [False, True], ids=["model_path", "orgwide_full_irb"])
    @pytest.mark.parametrize(
        "pd_value", [_RETAIL_PD_LOW, _RETAIL_PD_HIGH], ids=["low_pd", "high_pd"]
    )
    @pytest.mark.parametrize(
        "el_dilution", [None, _EL_DILUTION], ids=["no_el_estimate", "with_el_estimate"]
    )
    def test_rating_pd_stays_on_sa_and_is_named(
        self, regime: str, orgwide: bool, pd_value: float, el_dilution: float | None
    ) -> None:
        # Act
        row, codes = _run(
            regime,
            entity_type="individual",
            exposure_class="retail_other",
            subtype="dilution_risk",
            drawn=_RETAIL_EAD,
            pd_value=pd_value,
            el_dilution_estimate=el_dilution,
            orgwide=orgwide,
        )

        # Assert — round 4: CRR model path advanced_irb at the rating PD / LGD 75%
        # (32,983.71 at PD 0.1%), no error; round 3 the same under B31 at LGD 100%
        # (41,488.94 pre-floor, 43,750.00 post-floor)
        assert row["approach_applied"] == "standardised"
        assert row["rwa_final"] == pytest.approx(_RETAIL_SA_RWA, abs=0.01)
        assert "CLS017" in codes


class TestCorporateDilutionReceivable:
    """CRR / PS1/26 Art. 160(6): the dilution PD is the EL estimate for dilution risk. A
    rated pool counterparty's own PD is not that, in either regime."""

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        "el_dilution", [None, _EL_DILUTION], ids=["no_el_estimate", "different_el_estimate"]
    )
    def test_obligor_pd_dilution_on_an_airb_only_map_stays_on_sa_and_is_named(
        self, regime: str, el_dilution: float | None
    ) -> None:
        # Arrange — obligor PD 0.1% from the counterparty rating, no LGD, A-IRB-only

        # Act
        row, codes = _run(
            regime,
            entity_type="corporate",
            exposure_class="corporate",
            subtype="dilution_risk",
            drawn=_CORPORATE_EAD,
            pd_value=_OBLIGOR_PD,
            el_dilution_estimate=el_dilution,
        )

        # Assert — round 2: B31 A-IRB at PD 0.1% / LGD 100%, 414,889.40 pre-floor,
        # 587,500.00 post-floor, with no CLS017
        assert row["approach_applied"] == "standardised"
        assert row["rwa_final"] == pytest.approx(_CORPORATE_EAD, abs=0.01)
        assert "CLS017" in codes

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("permission_map", ["airb", "airb+firb"])
    def test_el_derived_dilution_pd_lands_on_airb_at_the_art_161_1_g_lgd(
        self, regime: str, permission_map: str
    ) -> None:
        """No PD on the row, so Art. 160(6) sets PD = 1% (the EL)."""
        # Arrange
        expected_rw = oracle.irb_risk_weight_corporate(
            pd_value=_EL_DILUTION,
            lgd=_LGD_DILUTION[regime],
            maturity=1.0,
            correlation=oracle.correlation_corporate(_EL_DILUTION),
            scaling_factor=_SCALING[regime],
        )

        # Act
        row, codes = _run(
            regime,
            entity_type="corporate",
            exposure_class="corporate",
            subtype="dilution_risk",
            drawn=_CORPORATE_EAD,
            el_dilution_estimate=_EL_DILUTION,
            approaches=_PERMISSION_MAPS[permission_map],
        )

        # Assert — pre-P1.348: standardised at 1,000,000 / foundation_irb; round 4 kept
        # CRR there
        assert row["approach_applied"] == "advanced_irb"
        assert row["pd_floored"] == pytest.approx(_EL_DILUTION, abs=1e-12)
        assert row["lgd_floored"] == pytest.approx(_LGD_DILUTION[regime], abs=1e-12)
        rwa = row[_RWA_PRE_FLOOR[regime]]
        assert rwa == pytest.approx(expected_rw * _CORPORATE_EAD, abs=0.01)
        assert rwa == pytest.approx(_CORPORATE_DILUTION_EL_ROUTE[regime], abs=0.01)
        assert "CLS017" not in codes

    def test_b31_obligor_pd_dilution_on_airb_plus_firb_lands_on_firb_and_is_named(
        self,
    ) -> None:
        row, codes = _run(
            "b31",
            entity_type="corporate",
            exposure_class="corporate",
            subtype="dilution_risk",
            drawn=_CORPORATE_EAD,
            pd_value=_OBLIGOR_PD,
            el_dilution_estimate=_EL_DILUTION,
            approaches=_PERMISSION_MAPS["airb+firb"],
        )

        assert row["approach_applied"] == "foundation_irb"
        assert "CLS017" in codes

    @pytest.mark.parametrize(
        "el_dilution", [None, _EL_DILUTION], ids=["no_el_estimate", "different_el_estimate"]
    )
    def test_crr_obligor_pd_dilution_stays_on_firb_at_75_percent_unnamed(
        self, el_dilution: float | None
    ) -> None:
        """CRR Art. 161(1)(g) gives the F-IRB rung its 75% whatever supplied the PD, so
        no LGD is missing and CLS017 is silent. The PD is the obligor's 0.1%, not the
        Art. 160(6) EL (1% where one is given): that is P1.348 residual (a), and this
        test deliberately asserts no RWA, so it does not pin it."""
        # Act
        row, codes = _run(
            "crr",
            entity_type="corporate",
            exposure_class="corporate",
            subtype="dilution_risk",
            drawn=_CORPORATE_EAD,
            pd_value=_OBLIGOR_PD,
            el_dilution_estimate=el_dilution,
            approaches=_PERMISSION_MAPS["airb+firb"],
        )

        # Assert
        assert row["approach_applied"] == "foundation_irb"
        assert row["lgd_floored"] == pytest.approx(_LGD_DILUTION["crr"], abs=1e-12)
        assert "CLS017" not in codes


# ---------------------------------------------------------------------------
# A purchased receivable whose obligor is in default
# ---------------------------------------------------------------------------

# A defaulted pool: senior EL estimate 30%, no PD, no LGD, EAD GBP 1,000,000. The Art.
# 160(2)(a) derivation still fills the PD (the F-IRB rung needs one); the IRB stage then
# applies the Art. 160(3) 100%.
_EL_DEFAULTED = 0.30
# SA: the defaulted corporate's 150% (no specific provision).
_DEFAULTED_SA_RWA = 1_500_000.0
# F-IRB at PD 100%: K = 0 and EL = LGD x EAD at the Art. 161(1) senior value.
_DEFAULTED_FIRB_EL = {"crr": 450_000.0, "b31": 400_000.0}


class TestDefaultedReceivable:
    """PS1/26 Art. 160(3): "An institution shall use a PD of 100% for obligors in default."
    Art. 161(2)(a)(i) supplies the A-IRB LGD only "where PD is determined in accordance
    with point (a) of Article 160(2)", so a defaulted obligor's receivable needs an own
    LGD-in-default and ELBE (Art. 181(1)(h)) for A-IRB; CRR the same through Art.
    161(1)(e) ("where an institution is not able to estimate PDs") and Art. 160(3). It
    keeps the route it had before P1.348, and CLS017 names it on both maps.

    Round 6 of this item took it to A-IRB at the supervisory LGD with the null BEEL read
    as 0 — K = LGD, EL 0, no error: CRR 5,625,000 / EL 0 and Basel 3.1 5,000,000 / EL 0
    (U-TREA 5,000,000 above S-TREA 1,500,000) on both maps, against SA 1,500,000 and
    F-IRB 0 with EL 450,000 (CRR) / 400,000 (B31). The EL fall took the Art. 159
    shortfall with it."""

    @pytest.mark.parametrize("regime", REGIMES)
    def test_airb_only_map_keeps_the_sa_route_and_names_it(self, regime: str) -> None:
        # Act
        row, codes, summary = _run_with_floor(
            regime,
            entity_type="corporate",
            exposure_class="corporate",
            subtype="senior",
            drawn=_CORPORATE_EAD,
            pd_value=None,
            el_estimate=_EL_DEFAULTED,
            el_dilution_estimate=None,
            approaches=_PERMISSION_MAPS["airb"],
            orgwide=False,
            managed_as_retail=None,
            annual_revenue=None,
            maturity_date=None,
            firb_fixed_maturity=False,
            defaulted=True,
        )

        # Assert — round 6: advanced_irb, 5,625,000 (CRR) / 5,000,000 (B31), EL 0
        assert row["approach_applied"] == "standardised"
        assert row["rwa_final"] == pytest.approx(_DEFAULTED_SA_RWA, abs=0.01)
        assert codes.count("CLS017") == 1
        if regime == "b31":
            assert summary is not None
            assert summary.u_trea == pytest.approx(_DEFAULTED_SA_RWA, abs=0.01)
            assert summary.s_trea == pytest.approx(_DEFAULTED_SA_RWA, abs=0.01)

    @pytest.mark.parametrize("regime", REGIMES)
    def test_airb_plus_firb_map_keeps_the_firb_route_and_names_it(self, regime: str) -> None:
        # Act
        row, codes = _run(
            regime,
            entity_type="corporate",
            exposure_class="corporate",
            subtype="senior",
            drawn=_CORPORATE_EAD,
            el_estimate=_EL_DEFAULTED,
            approaches=_PERMISSION_MAPS["airb+firb"],
            defaulted=True,
        )

        # Assert — round 6: advanced_irb, K = LGD, EL 0
        assert row["approach_applied"] == "foundation_irb"
        assert row["pd_floored"] == pytest.approx(1.0, abs=1e-12)
        assert row["lgd_floored"] == pytest.approx(_LGD_SENIOR[regime], abs=1e-12)
        assert row["rwa_final"] == pytest.approx(0.0, abs=0.01)
        assert row["expected_loss"] == pytest.approx(_DEFAULTED_FIRB_EL[regime], abs=0.01)
        assert codes.count("CLS017") == 1

    @pytest.mark.parametrize("regime", REGIMES)
    def test_orgwide_full_irb_row_is_not_reached_by_the_default_gate(self, regime: str) -> None:
        """A no-over-firing guard: CLS017 does not name the org-wide defaulted row.

        The org-wide A-IRB rung carries no LGD term, so the row is never demoted and
        CLS017 must stay silent. This guard is green before and after P1.348 (no CLS017
        existed before): it cannot show that the default gate runs, only that the
        counterfactual does not over-fire on this path. The row's route is P1.348
        residual (f), not this item's: A-IRB at the supervisory LGD with the null BEEL
        read as 0 (K = LGD, EL 0, silently), as on the base branch. The test therefore
        asserts no approach, RWA or EL, so it does not pin that route."""
        # Act
        row, codes = _run(
            regime,
            entity_type="corporate",
            exposure_class="corporate",
            subtype="senior",
            drawn=_CORPORATE_EAD,
            el_estimate=_EL_DEFAULTED,
            orgwide=True,
            defaulted=True,
        )

        # Assert
        assert row["ead_final"] == pytest.approx(_CORPORATE_EAD, abs=0.01)
        assert "CLS017" not in codes


# ---------------------------------------------------------------------------
# A purchased receivable whose obligor is managed as retail
# ---------------------------------------------------------------------------

# A GBP 5m-turnover SME, managed as retail and qualifying as retail (EAD GBP 100,000):
# the SA leg weights it as regulatory retail (75%, x 0.7619 Art. 501 factor under CRR).
# ``reclassify_corporate_to_retail`` would put it in IRB retail had it carried an own LGD;
# without one its IRB class stays CORPORATE_SME and the managed-as-retail rung keeps it
# on SA.
_SME_REVENUE = 5_000_000.0
_SME_EAD = 100_000.0
_MAR_SME_SA_RWA = {"crr": 57_142.50, "b31": 75_000.00}
_FIRM_PD = 0.001
_OWN_LGD = 0.45
# The org-wide F-IRB-only map: F-IRB for corporates, no A-IRB anywhere.
_ORGWIDE_FIRB_ONLY = IRBPermissions(
    permissions={
        ExposureClass.CORPORATE: {ApproachType.SA, ApproachType.FIRB},
        ExposureClass.CORPORATE_SME: {ApproachType.SA, ApproachType.FIRB},
    }
)
_SME = ExposureClass.CORPORATE_SME.value
_RETAIL_OTHER = ExposureClass.RETAIL_OTHER.value
# (model-permission rows, org-wide map, org-wide?) per permission map; ``orgwide_*`` maps
# run with no model_permissions table.
_MAR_PERMISSION_MAPS: dict[str, tuple[tuple[tuple[str, str], ...], IRBPermissions | None, bool]] = {
    "model_sme_airb": (((_SME, "advanced_irb"),), None, False),
    "model_sme_airb_firb": (((_SME, "advanced_irb"), (_SME, "foundation_irb")), None, False),
    "model_sme_firb": (((_SME, "foundation_irb"),), None, False),
    "model_retail_airb": (((_RETAIL_OTHER, "advanced_irb"),), None, False),
    "orgwide_full_irb": ((), None, True),
    "orgwide_firb_only": ((), _ORGWIDE_FIRB_ONLY, True),
}


def _run_mar_sme(
    regime: str,
    *,
    permission_map: str,
    el_estimate: float | None = None,
    pd_value: float | None = None,
    lgd: float | None = None,
) -> tuple[dict, list[str], OutputFloorSummary | None]:
    """The managed-as-retail SME senior receivable on ``permission_map``; no own LGD
    unless ``lgd`` is given."""
    rows, orgwide_permissions, orgwide = _MAR_PERMISSION_MAPS[permission_map]
    return _run_with_floor(
        regime,
        entity_type="corporate",
        exposure_class=_SME,
        subtype="senior",
        drawn=_SME_EAD,
        pd_value=pd_value,
        el_estimate=el_estimate,
        el_dilution_estimate=None,
        approaches=(),
        orgwide=orgwide,
        managed_as_retail=True,
        annual_revenue=_SME_REVENUE,
        maturity_date=None,
        firb_fixed_maturity=False,
        orgwide_permissions=orgwide_permissions,
        lgd=lgd,
        model_permission_rows=rows,
    )


def _retail_airb_rwa(regime: str, pd_value: float) -> float:
    """The firm-PD row on A-IRB as RETAIL_OTHER with the own LGD: CRR / PS1/26 Art. 154(1)
    at ``pd_value`` and LGD 45% (above both floors), times the CRR Art. 501 SME factor."""
    rw = oracle.irb_risk_weight_retail(
        pd_value=pd_value,
        lgd=_OWN_LGD,
        correlation=oracle.correlation_retail(pd_value),
        scaling_factor=_SCALING[regime],
    )
    factor = (
        oracle.sme_supporting_factor(_SME_EAD) if regime == "crr" else oracle.B31_SUPPORTING_FACTOR
    )
    return rw * _SME_EAD * factor


class TestManagedAsRetailReceivable:
    """The managed-as-retail-without-LGD rung (``approach.py``) stops an SME's row whatever
    supplied its PD, on every permission map.

    The obligor is managed as retail, qualifies as retail and is an SME, so the row meets
    CRR / PS1/26 Art. 147(5)(a)(ii): with an own LGD it is a retail exposure, not a
    purchased CORPORATE receivable, so Art. 160(2), 161(1)(e)-(g) and 161(2) do not supply
    its LGD; retail default risk takes an own LGD (CRR Art. 164(1); PS1/26
    Art. 164(1)(a)). A non-SME obligor fails (a)(ii) and passes the rung
    (``TestNonSmeManagedAsRetailReceivable``). This is not P1.278's org-wide receivable,
    whose obligor is not managed as retail (it fails Art. 147(5)(b)-(d)).

    CLS017 names the row only where an own LGD would have taken it to A-IRB, and an own
    LGD also reclassifies it to RETAIL_OTHER, where no purchased-receivables PD is
    derived. So the SME's derived-PD receivable is not named, and a firm-PD row is named
    only where RETAIL_OTHER holds an A-IRB permission. An earlier attempt judged it on
    CORPORATE_SME: it named the derived-PD receivable on every A-IRB map and the firm-PD
    row on a CORPORATE_SME A-IRB map (an own LGD leaves both on SA), and missed the firm-PD
    row on a RETAIL_OTHER A-IRB map (an own LGD takes it to A-IRB). Another opened the rung
    for the SME's derived PD: CRR 57,142.50 -> 10,926.96, Basel 3.1 75,000.00 -> 44,500.00
    post-floor at EL 0.04%. These tests hold it on SA."""

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        "permission_map",
        ["model_sme_airb", "model_sme_airb_firb", "model_retail_airb", "orgwide_full_irb"],
    )
    @pytest.mark.parametrize("el_estimate", [_EL_LOW, _EL_HIGH], ids=["low_pd", "high_pd"])
    def test_derived_pd_receivable_stays_on_sa_unnamed(
        self, regime: str, permission_map: str, el_estimate: float
    ) -> None:
        """An own LGD makes the row RETAIL_OTHER, where no PD is derived: SA either way."""
        # Act
        row, codes, _summary = _run_mar_sme(
            regime, permission_map=permission_map, el_estimate=el_estimate
        )
        row_with_lgd, _codes, _summary = _run_mar_sme(
            regime, permission_map=permission_map, el_estimate=el_estimate, lgd=_OWN_LGD
        )

        # Assert — an earlier attempt: CLS017 on every map here
        assert row["approach_applied"] == "standardised"
        assert row["rwa_final"] == pytest.approx(_MAR_SME_SA_RWA[regime], abs=0.01)
        assert row_with_lgd["approach_applied"] == "standardised"
        assert "CLS017" not in codes

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("permission_map", ["model_sme_firb", "orgwide_firb_only"])
    @pytest.mark.parametrize("el_estimate", [_EL_LOW, _EL_HIGH], ids=["low_pd", "high_pd"])
    def test_firb_only_map_keeps_the_receivable_on_sa_unnamed(
        self, regime: str, permission_map: str, el_estimate: float
    ) -> None:
        """No A-IRB permission, so no A-IRB route was lost: SA, and no CLS017."""
        # Act
        row, codes, _summary = _run_mar_sme(
            regime, permission_map=permission_map, el_estimate=el_estimate
        )

        # Assert — an earlier attempt: foundation_irb, 10,926.96 (CRR) / 44,500.00
        # post-floor (B31)
        assert row["approach_applied"] == "standardised"
        assert row["rwa_final"] == pytest.approx(_MAR_SME_SA_RWA[regime], abs=0.01)
        assert "CLS017" not in codes

    @pytest.mark.parametrize(
        "permission_map",
        ["model_sme_airb", "model_sme_firb", "orgwide_full_irb", "orgwide_firb_only"],
    )
    def test_b31_output_floor_does_not_bind_on_the_sa_receivable(self, permission_map: str) -> None:
        # Act
        _row, _codes, summary = _run_mar_sme(
            "b31", permission_map=permission_map, el_estimate=_EL_LOW
        )

        # Assert — an SA-only book: U-TREA = S-TREA, threshold 60% of it, no add-on
        assert summary is not None
        assert summary.u_trea == pytest.approx(_MAR_SME_SA_RWA["b31"], abs=0.01)
        assert summary.s_trea == pytest.approx(_MAR_SME_SA_RWA["b31"], abs=0.01)
        assert summary.total_rwa_post_floor == pytest.approx(_MAR_SME_SA_RWA["b31"], abs=0.01)

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        ("permission_map", "named"),
        [("model_sme_airb", False), ("model_retail_airb", True), ("orgwide_full_irb", True)],
    )
    def test_firm_pd_row_is_named_only_where_retail_holds_airb(
        self, regime: str, permission_map: str, named: bool
    ) -> None:
        """A firm PD of 0.1%: CLS017 exactly where the own-LGD run reaches A-IRB."""
        # Act
        row, codes, _summary = _run_mar_sme(
            regime, permission_map=permission_map, pd_value=_FIRM_PD
        )
        row_with_lgd, _codes, _summary = _run_mar_sme(
            regime, permission_map=permission_map, pd_value=_FIRM_PD, lgd=_OWN_LGD
        )

        # Assert — an earlier attempt named model_sme_airb and missed model_retail_airb
        assert row["approach_applied"] == "standardised"
        assert row["rwa_final"] == pytest.approx(_MAR_SME_SA_RWA[regime], abs=0.01)
        assert row_with_lgd["approach_applied"] == ("advanced_irb" if named else "standardised")
        assert codes.count("CLS017") == (1 if named else 0)

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("pd_value", [_FIRM_PD, 0.01], ids=["pd_0.1pct", "pd_1pct"])
    def test_the_route_an_own_lgd_opens_is_retail_airb(self, regime: str, pd_value: float) -> None:
        """What CLS017 tells the firm it lost: the firm-PD row on a RETAIL_OTHER A-IRB map,
        run with its own LGD, lands on retail A-IRB (CRR / PS1/26 Art. 154(1)). Measured:
        CRR 9,015.34 (PD 0.1%) / 36,966.69 (PD 1%); Basel 3.1 pre-floor 11,162.93 /
        45,772.72, post-floor 44,437.50 (the floor binds on SA 75,000) / 45,772.72 —
        against SA 57,142.50 / 75,000.00, where the row stays without the LGD. Routing is
        unchanged by P1.348, so these are not RWA moves, only what the warning names."""
        # Act
        row, _codes, summary = _run_mar_sme(
            regime, permission_map="model_retail_airb", pd_value=pd_value, lgd=_OWN_LGD
        )

        # Assert
        assert row["approach_applied"] == "advanced_irb"
        assert row[_RWA_PRE_FLOOR[regime]] == pytest.approx(
            _retail_airb_rwa(regime, pd_value), abs=0.01
        )
        if regime == "b31":
            assert summary is not None
            assert summary.s_trea == pytest.approx(_MAR_SME_SA_RWA["b31"], abs=0.01)
            assert summary.total_rwa_post_floor == pytest.approx(
                {_FIRM_PD: 44_437.50, 0.01: 45_772.72}[pd_value], abs=0.01
            )


# ---------------------------------------------------------------------------
# A managed-as-retail obligor that is NOT an SME: a corporate receivable
# ---------------------------------------------------------------------------

# GBP 100m turnover and GBP 500m total assets: above both SME tests (CRR Art. 4(1)(128D)
# turnover or balance sheet; PS1/26 glossary turnover only), below the PS1/26 Art. 147A(1)(e)
# GBP 440m cut. Managed as retail, so ``qualifies_as_retail`` (no SME limb) holds.
_NON_SME_EAD = 100_000.0
_NON_SME_AIRB_RWA = {"crr": 18_187.68, "b31": 16_595.58}
# Basel 3.1: S-TREA 100,000 (SA corporate 100%), floor 60% (2027), OF-ADJ -12.5 x EL
# shortfall (EL 0.10% x 40% x 100,000 = 40, no provisions): 60,000 - 500.
_NON_SME_B31_POST_FLOOR = 59_500.00
_NON_SME_MAPS: dict[str, tuple[tuple[str, ...], bool]] = {
    "airb": (("advanced_irb",), False),
    "airb+firb": (("advanced_irb", "foundation_irb"), False),
    "orgwide_full_irb": ((), True),
}


def _run_non_sme(
    regime: str,
    *,
    approaches: tuple[str, ...],
    orgwide: bool,
    managed_as_retail: bool = True,
) -> tuple[dict, list[str], OutputFloorSummary | None]:
    """The non-SME obligor's GBP 100,000 senior receivable, EL 0.04%, no PD, no LGD."""
    return _run_with_floor(
        regime,
        entity_type="corporate",
        exposure_class="corporate",
        subtype="senior",
        drawn=_NON_SME_EAD,
        pd_value=None,
        el_estimate=_EL_LOW,
        el_dilution_estimate=None,
        approaches=approaches,
        orgwide=orgwide,
        managed_as_retail=managed_as_retail,
        annual_revenue=100_000_000.0,
        maturity_date=None,
        firb_fixed_maturity=False,
    )


class TestNonSmeManagedAsRetailReceivable:
    """The obligor is managed as retail but is not an SME, so it fails CRR / PS1/26
    Art. 147(5)(a) ("(i) exposures to one or more natural persons; or (ii) exposures to an
    SME") and the row is a purchased CORPORATE receivable (CRR Art. 147(7); PS1/26
    Art. 147(4A)). Its A-IRB LGD is the rule's — PS1/26 Art. 161(2)(a)(i) with
    Art. 151(7)(b); CRR Art. 161(2) — so the managed-as-retail-without-LGD rung lets it
    through to the A-IRB rung, and it lands exactly where the same receivable of an obligor
    NOT managed as retail lands.

    Before P1.348 the row stayed on SA on every map (100,000.00 in both regimes), silently;
    an earlier round of this item added CLS017 telling the firm to supply an LGD that
    Art. 151(7)(b) does not require. Hand
    calculation (``tests/oracle/derivations/formulas.py``): PD 0.04/45 = 0.0889% (CRR) /
    0.04/40 = 0.10% (B31), M = 1 -> CRR 18,187.68; B31 16,595.58 pre-floor, 59,500.00
    post-floor (the floor binds: 60% x S-TREA 100,000 + OF-ADJ -500).

    The rung is passed only where the A-IRB rung takes the row. On an F-IRB-only map the
    row keeps its pre-P1.348 SA route (measured and not adopted: F-IRB at the Art.
    161(1)(e) LGD, CRR 18,187.68 / B31 59,500.00 post-floor) — the rung's missing SME limb
    holds every non-SME row managed as retail on SA there, whatever supplied its PD."""

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("permission_map", list(_NON_SME_MAPS))
    def test_derived_pd_receivable_lands_on_airb_at_the_art_161_1_e_lgd(
        self, regime: str, permission_map: str
    ) -> None:
        # Arrange
        approaches, orgwide = _NON_SME_MAPS[permission_map]
        expected_rw = _senior_rw(regime, _EL_LOW)

        # Act
        row, codes, summary = _run_non_sme(regime, approaches=approaches, orgwide=orgwide)
        not_managed, _codes, _summary = _run_non_sme(
            regime, approaches=approaches, orgwide=orgwide, managed_as_retail=False
        )

        # Assert — pre-fix: standardised, rwa_final 100,000.00, silent
        assert row["approach_applied"] == "advanced_irb"
        assert row["lgd_floored"] == pytest.approx(_LGD_SENIOR[regime], abs=1e-12)
        rwa = row[_RWA_PRE_FLOOR[regime]]
        assert rwa == pytest.approx(expected_rw * _NON_SME_EAD, abs=0.01)
        assert rwa == pytest.approx(_NON_SME_AIRB_RWA[regime], abs=0.01)
        assert not_managed["approach_applied"] == "advanced_irb"
        assert not_managed[_RWA_PRE_FLOOR[regime]] == pytest.approx(rwa, abs=0.01)
        assert "CLS017" not in codes
        if regime == "b31":
            assert summary is not None
            assert summary.u_trea == pytest.approx(_NON_SME_AIRB_RWA["b31"], abs=0.01)
            assert summary.s_trea == pytest.approx(_NON_SME_EAD, abs=0.01)
            assert summary.floor_threshold == pytest.approx(_NON_SME_B31_POST_FLOOR, abs=0.01)
            assert summary.total_rwa_post_floor == pytest.approx(_NON_SME_B31_POST_FLOOR, abs=0.01)

    @pytest.mark.parametrize("regime", REGIMES)
    def test_firb_only_map_keeps_the_sa_route_unnamed(self, regime: str) -> None:
        """No A-IRB permission: the rule-set A-IRB LGD opens nothing, and with an own LGD
        the row would go to F-IRB, not A-IRB, so no A-IRB route was lost either."""
        # Act
        row, codes, summary = _run_non_sme(regime, approaches=("foundation_irb",), orgwide=False)

        # Assert
        assert row["approach_applied"] == "standardised"
        assert row["rwa_final"] == pytest.approx(_NON_SME_EAD, abs=0.01)
        assert "CLS017" not in codes
        if regime == "b31":
            assert summary is not None
            assert summary.total_rwa_post_floor == pytest.approx(_NON_SME_EAD, abs=0.01)


# ---------------------------------------------------------------------------
# The CRR Art. 162(1) fixed-maturity election
# ---------------------------------------------------------------------------

# Residual maturities after the CRR reporting date (2025-12-31): 4.0 and 1.0 years.
_CRR_MATURITY_4Y = date(2029, 12, 31)
_CRR_MATURITY_1Y = date(2026, 12, 31)
_CRR_FIXED_M_AIRB = {4.0: 404_903.56, 1.0: 181_876.79}
_CRR_FIXED_M_FIRB_PRE_FIX = 293_390.18


class TestCrrFixedMaturityElection:
    """CRR only (PS1/26 Art. 162(1) is left blank). Under the Art. 162(1) election a
    derived-PD senior receivable on an A-IRB + F-IRB map used to land on F-IRB at the
    fixed M = 2.5 (293,390.18 whatever its residual maturity). On A-IRB it takes the
    Art. 162(2) M of an own-LGD firm ("shall calculate M for each of these exposures"),
    so its RWA follows its maturity: up 38.0% at 4 years (404,903.56), down 38.0% at 1
    year (181,876.79). Without the election, or under Basel 3.1, F-IRB and A-IRB share
    the Art. 162(2) M and the move is RWA-neutral."""

    @pytest.mark.parametrize(
        ("maturity_date", "maturity"),
        [(_CRR_MATURITY_4Y, 4.0), (_CRR_MATURITY_1Y, 1.0)],
        ids=["4y", "1y"],
    )
    def test_receivable_on_airb_takes_the_art_162_2_maturity(
        self, maturity_date: date, maturity: float
    ) -> None:
        # Arrange
        pd_value = _EL_LOW / _LGD_SENIOR["crr"]
        expected_rw = oracle.irb_risk_weight_corporate(
            pd_value=pd_value,
            lgd=_LGD_SENIOR["crr"],
            maturity=maturity,
            correlation=oracle.correlation_corporate(pd_value),
            scaling_factor=_SCALING["crr"],
        )

        # Act
        row, codes = _run(
            "crr",
            entity_type="corporate",
            exposure_class="corporate",
            subtype="senior",
            drawn=_CORPORATE_EAD,
            el_estimate=_EL_LOW,
            approaches=_PERMISSION_MAPS["airb+firb"],
            maturity_date=maturity_date,
            firb_fixed_maturity=True,
        )

        # Assert — pre-P1.348: foundation_irb at M = 2.5, 293,390.18
        assert row["approach_applied"] == "advanced_irb"
        assert row["maturity"] == pytest.approx(maturity, abs=1e-12)
        assert row["rwa_final"] == pytest.approx(expected_rw * _CORPORATE_EAD, abs=0.01)
        assert row["rwa_final"] == pytest.approx(_CRR_FIXED_M_AIRB[maturity], abs=0.01)
        assert "CLS017" not in codes

    def test_the_pre_fix_firb_figure_is_the_fixed_maturity(self) -> None:
        """The 293,390.18 the rows above left: the same PD and LGD at M = 2.5."""
        pd_value = _EL_LOW / _LGD_SENIOR["crr"]
        rw = oracle.irb_risk_weight_corporate(
            pd_value=pd_value,
            lgd=_LGD_SENIOR["crr"],
            maturity=2.5,
            correlation=oracle.correlation_corporate(pd_value),
            scaling_factor=_SCALING["crr"],
        )

        assert rw * _CORPORATE_EAD == pytest.approx(_CRR_FIXED_M_FIRB_PRE_FIX, abs=0.01)
