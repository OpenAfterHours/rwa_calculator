"""
P1.348 — an A-IRB-permitted row with no own LGD: name the demotion, route the rule-set rows.

Pipeline position:
    HierarchyResolver -> ExposureClassifier (engine/classify) -> CRMProcessor

Rule text (verbatim):
    CRR Art. 151(7): "For exposures belonging to the exposure class referred to in point
    (d) of Article 147(2), institutions shall provide own estimates of LGDs and
    conversion factors in accordance with Article 143 and Section 6."
    CRR Art. 151(9): "For all exposures belonging to the exposure classes referred to in
    points (a) to (c) of Article 147(2), the competent authority shall permit
    institutions to use own estimates of LGDs and conversion factors ..."
    PS1/26 Art. 151(7)(b): "An institution permitted to use the Advanced IRB Approach
    shall, for exposures within the scope of the permission, provide its own estimates
    of LGDs in accordance with Section 6, except where the institution uses LGD values
    in accordance with Article 161(2) or points (b) or (c) of Article 164(1) ..."
    PS1/26 Art. 161(2)(a): "An institution using the Advanced IRB Approach shall apply
    the LGD value in: (i) point (e) of paragraph 1 where PD is determined in accordance
    with point (a) of Article 160(2); (ii) point (f) ... (iii) point (g) ..."
    CRR Art. 161(2): "For dilution and default risk if an institution has received
    permission ... to use own LGD estimates for corporate exposures ... and it can
    decompose its EL estimates for purchased corporate receivables into PDs and LGDs in
    a manner the competent authority considers to be reliable, the LGD estimate for
    purchased corporate receivables may be used."
    CRR Art. 160(6) / PS1/26 Art. 160(6): "For dilution risk of purchased corporate
    receivables, PD shall be set equal to the EL estimate of the institution for
    dilution risk."
    CRR Art. 163(3): "For dilution risk of purchased receivables PD shall be set equal to
    EL estimates for dilution risk." (PS1/26 Art. 163(3)(a) the same.)
    CRR Art. 164(1): "For dilution risk of purchased receivables, an LGD value of 75 %
    shall be used. If an institution can decompose its EL estimates for dilution risk
    ... in a reliable manner, the institution may use its own LGD estimate."
    PS1/26 Art. 164(1)(b): "for dilution risk of purchased receivables, use an LGD value
    of 100% where PD is determined in accordance with point (a) of Article 163(3)."

Two limbs:

1. **The demotion is named (no RWA change), both regimes.** A row whose A-IRB route
   needs an own LGD and has none (``lgd`` and ``ccr_modelled_lgd`` both null) is
   demoted — to F-IRB where an F-IRB permission also matches, otherwise to SA (or
   slotting) — and nothing said so: ``classification_errors`` was ``[]`` under CRR.
   One CLS017 WARNING per landed approach now carries the count. It is a
   counterfactual: it fires only where the row WOULD have taken the A-IRB rung had an
   LGD been present, so rows that land the same way whatever their LGD (CCP, Art. 147A
   large corporate, B31 IPRE slotting, an SA-only firm) stay silent. The counterfactual
   row is the one the classifier would have built with that LGD, so where the LGD also
   changes the class (an SME managed as retail is reclassified to retail) the A-IRB rung
   is judged on that class. Routing of these rows is unchanged.
2. **Rule-set LGD rows take the rule's route (owner sign-off), both regimes.** The
   supervisory receivables LGD is the A-IRB route only on the PD the rule pairs it
   with — the Art. 160(2)(a)/(b) or Art. 160(6) / 163(3) first-sentence PD, which only
   the engine's derivation supplies (``_pr_pd_derived``):
   - Purchased corporate receivables on a derived PD reach A-IRB at the Art.
     161(1)(e)-(g) value: PS1/26 Art. 161(2)(a), and CRR Art. 161(2) — the counterpart
     of PS1/26 Art. 151(7)(b)'s exception (own LGD only where the EL decomposes
     reliably). A firm-supplied or obligor PD wins over the derivation, so it is no
     evidence of that: the row still needs an own LGD, and is demoted and named. Nor is
     a defaulted obligor's: Art. 160(3) sets it at 100%, so the rule supplies no A-IRB
     LGD and the row keeps its pre-P1.348 route (SA, or F-IRB beside an F-IRB
     permission), named by CLS017 (``TestDefaultedReceivableNeedsAnOwnLgd``).
   - The managed-as-retail-without-LGD rung holds a row whose obligor is managed as
     retail on SA for want of an own LGD, and carries no Art. 147(5)(a) natural-person /
     SME limb, so the receivable splits on the obligor. An SME meets (a)(ii): with an own
     LGD the row is retail, whose default-risk LGD is an own estimate (CRR Art. 164(1);
     PS1/26 Art. 164(1)(a)), so it stays on SA without one on every permission map,
     F-IRB-only maps included, and CLS017 names it only where an own LGD would have taken
     it to A-IRB — judged on that retail class, where no receivables PD is derived, so an
     SME's derived-PD receivable is not named (``TestManagedAsRetailReceivable``). A
     NON-SME fails (a)(ii): the row is a corporate receivable with an own LGD or without
     (CRR Art. 147(7); PS1/26 Art. 147(4A)), so it passes the rung to A-IRB at the rule's
     LGD wherever the A-IRB rung takes it, unnamed; elsewhere (an F-IRB-only map, a Basel
     3.1 Art. 147A block) it keeps its SA route (``TestNonSmeManagedAsRetailReceivable``).
   - Retail dilution risk: no retail PD is derived, so a retail row's PD is its obligor
     rating PD, not the Art. 163(3) PD. In BOTH regimes, whatever its
     ``el_dilution_estimate``, the row keeps its route (SA) and is named by CLS017 on
     the model-permission path, and on the org-wide path when the counterparty is
     managed as retail (the managed-as-retail-without-LGD rung).
   - On F-IRB the regimes differ on the dilution LGD alone: CRR Art. 161(1)(g) gives
     75% whatever the PD, so a CRR obligor-PD dilution row on F-IRB is not named (its
     PD is residual (a), not pinned here); PS1/26 Art. 161(1)(g) binds the 100% to the
     EL PD, so the Basel 3.1 one is.

Not covered, and deliberately not pinned (P1.348 residual (d)): on the ORG-WIDE path a
row with a subtype, no own LGD and a non-derived PD that is not caught by the
managed-as-retail rung stays on A-IRB at the supervisory subtype LGD, silently. The
org-wide A-IRB rung has no LGD term (P1.299), so neither the routing change nor CLS017
reaches it, and BR001 does not fire because ``apply_firb_lgd`` prices it as
``supervisory_subtype`` without checking the PD's provenance. No test here asserts that
route: it is the shape this item calls a capital defect.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig, IRBPermissions, PermissionMode
from rwa_calc.contracts.edges import CCR_EXIT_EDGE, seal_lenient
from rwa_calc.contracts.errors import CalculationError
from rwa_calc.domain.enums import ApproachType, ExposureClass
from rwa_calc.engine.classify import ExposureClassifier
from rwa_calc.engine.irb.transforms import apply_firb_lgd, classify_approach
from rwa_calc.rulebook import RulepackV0
from tests.fixtures.contract_columns import pad_crm_exit_defaults as _pad
from tests.fixtures.resolved_bundle import make_counterparty_lookup, make_resolved_bundle

# ---------------------------------------------------------------------------
# Scenario constants
# ---------------------------------------------------------------------------

_CODE = "CLS017"
_MODEL = "M_P1348"
_CP = "CP_P1348"
_DRAWN = 1_000_000.0
_RETAIL_DRAWN = 100_000.0
_PD = 0.01

# Below the PS1/26 Art. 147A(1)(e) GBP 440m cut (which would force F-IRB and mask the
# A-IRB route) and above the CRR SME / B31 SME turnover tests.
_MID_REVENUE = 100_000_000.0
_LARGE_REVENUE = 500_000_000.0

# Art. 160(2)(a) senior EL estimate: PD = EL / LGD(e) = 0.004 / 0.45 (CRR) or / 0.40 (B31).
_EL_SENIOR = 0.004
# The Art. 161(1)(e)/(f)/(g) and Art. 164(1) supervisory LGDs the A-IRB row must take.
_LGD_PR_SENIOR = {"crr": 0.45, "b31": 0.40}
_LGD_PR_SUBORDINATED = 1.00
_LGD_DILUTION = {"crr": 0.75, "b31": 1.00}

REGIMES = ["crr", "b31"]


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _config(regime: str, *, irb_permissions: IRBPermissions | None = None) -> CalculationConfig:
    """Model-permission runs use PermissionMode.IRB; org-wide runs pass a permission map."""
    mode = PermissionMode.STANDARDISED if irb_permissions is not None else PermissionMode.IRB
    if regime == "crr":
        config = CalculationConfig.crr(reporting_date=date(2025, 12, 31), permission_mode=mode)
    else:
        config = CalculationConfig.basel_3_1(
            reporting_date=date(2027, 12, 31), permission_mode=mode
        )
    if irb_permissions is not None:
        config = replace(config, irb_permissions=irb_permissions)
    return config


def _full_irb(regime: str) -> IRBPermissions:
    return IRBPermissions.full_irb() if regime == "crr" else IRBPermissions.full_irb_b31()


def _sa_only_config(regime: str) -> CalculationConfig:
    """The default factory: PermissionMode.STANDARDISED, the SA-only permission map."""
    if regime == "crr":
        return CalculationConfig.crr(reporting_date=date(2025, 12, 31))
    return CalculationConfig.basel_3_1(reporting_date=date(2027, 12, 31))


def _permissions(*rows: tuple[str, str]) -> pl.LazyFrame:
    """(exposure_class, approach) model-permission rows for the scenario model."""
    return pl.LazyFrame(
        {
            "model_id": [_MODEL] * len(rows),
            "exposure_class": [row[0] for row in rows],
            "approach": [row[1] for row in rows],
        }
    )


_CORP_AIRB = (ExposureClass.CORPORATE.value, ApproachType.AIRB.value)
_CORP_FIRB = (ExposureClass.CORPORATE.value, ApproachType.FIRB.value)
_RETAIL_AIRB = (ExposureClass.RETAIL_OTHER.value, ApproachType.AIRB.value)
_SL_AIRB = (ExposureClass.SPECIALISED_LENDING.value, ApproachType.AIRB.value)
_INSTITUTION_AIRB = (ExposureClass.INSTITUTION.value, ApproachType.AIRB.value)


def _counterparties(
    *,
    entity_type: str = "corporate",
    revenue: float | None = _MID_REVENUE,
    managed_as_retail: bool = False,
    defaulted: bool = False,
) -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "counterparty_reference": [_CP],
            "entity_type": [entity_type],
            "country_code": ["GB"],
            "annual_revenue": [revenue],
            "total_assets": [500_000_000.0 if revenue is not None else None],
            "default_status": [defaulted],
            "is_managed_as_retail": [managed_as_retail],
        },
        schema_overrides={"annual_revenue": pl.Float64, "total_assets": pl.Float64},
    )


def _exposure(
    *,
    lgd: float | None = None,
    internal_pd: float | None = _PD,
    model_id: str | None = _MODEL,
    subtype: str | None = None,
    el_estimate: float | None = None,
    el_dilution_estimate: float | None = None,
    drawn: float = _DRAWN,
    ccr_modelled_lgd: float | None = None,
    is_defaulted: bool = False,
) -> pl.LazyFrame:
    """One loan; ``is_defaulted`` is the row-level default flag (CRR Art. 178)."""
    return pl.LazyFrame(
        {
            "exposure_reference": ["LN_P1348"],
            "exposure_type": ["loan"],
            "counterparty_reference": [_CP],
            "value_date": [date(2025, 1, 15)],
            "maturity_date": [date(2028, 1, 15)],
            "currency": ["GBP"],
            "drawn_amount": [drawn],
            "undrawn_amount": [0.0],
            "nominal_amount": [0.0],
            "seniority": ["senior"],
            "lgd": [lgd],
            "internal_pd": [internal_pd],
            "model_id": [model_id],
            "purchased_receivables_subtype": [subtype],
            "el_estimate": [el_estimate],
            "el_dilution_estimate": [el_dilution_estimate],
            "ccr_modelled_lgd": [ccr_modelled_lgd],
            "is_defaulted": [is_defaulted],
        },
        schema_overrides={
            "lgd": pl.Float64,
            "internal_pd": pl.Float64,
            "model_id": pl.String,
            "purchased_receivables_subtype": pl.String,
            "el_estimate": pl.Float64,
            "el_dilution_estimate": pl.Float64,
            "ccr_modelled_lgd": pl.Float64,
        },
    )


def _sl_table(sl_type: str) -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "counterparty_reference": [_CP],
            "sl_type": [sl_type],
            "slotting_category": ["good"],
            "is_hvcre": [sl_type == "hvcre"],
        }
    )


def _run(
    config: CalculationConfig,
    exposure: pl.LazyFrame,
    counterparties: pl.LazyFrame,
    model_permissions: pl.LazyFrame | None = None,
    specialised_lending: pl.LazyFrame | None = None,
) -> tuple[pl.LazyFrame, list[CalculationError]]:
    bundle = make_resolved_bundle(
        exposure,
        counterparty_lookup=make_counterparty_lookup(counterparties=counterparties),
        lending_group_totals=pl.LazyFrame(
            schema={"lending_group_reference": pl.String, "total_exposure": pl.Float64}
        ),
        hierarchy_errors=[],
        model_permissions=model_permissions,
        specialised_lending=specialised_lending,
    )
    if exposure.select(pl.col("ccr_modelled_lgd").is_not_null().any()).collect().item():
        # ``ccr_modelled_lgd`` is a CCR_EXIT_EDGE-only carrier (P1.215): the
        # hierarchy_exit seal drops it, so a CCR row reaches the classifier on the
        # ccr_exit brand, as the pipeline's CCR spread delivers it.
        sealed, _missing, _lossy = seal_lenient(exposure, CCR_EXIT_EDGE)
        bundle = replace(bundle, exposures=sealed)
    result = ExposureClassifier().classify(bundle, config)
    return result.all_exposures, list(result.classification_errors)


def _classify(*args: object, **kwargs: object) -> tuple[dict, list[CalculationError]]:
    frame, errors = _run(*args, **kwargs)  # type: ignore[arg-type]
    return frame.collect().to_dicts()[0], errors


def _classify_with_lgd(*args: object, **kwargs: object) -> dict:
    """Classify, then run the IRB LGD assignment the classified row lands on."""
    frame, _errors = _run(*args, **kwargs)  # type: ignore[arg-type]
    config = args[0]
    return (
        _pad(frame)
        .pipe(classify_approach, config)
        .pipe(apply_firb_lgd, config)
        .collect()
        .to_dicts()[0]
    )


def _demotions(errors: list[CalculationError]) -> list[str | None]:
    """The landed approach each CLS017 names, in emission order."""
    return [error.actual_value for error in errors if error.code == _CODE]


# ---------------------------------------------------------------------------
# Limb 1 — the demotion is named; the route is unchanged
# ---------------------------------------------------------------------------


class TestDemotionIsNamed:
    @pytest.mark.parametrize("regime", REGIMES)
    def test_airb_only_permission_lands_on_sa_with_one_warning(self, regime: str) -> None:
        # Arrange — A-IRB-only model permission, internal PD, no LGD from any source
        exposure = _exposure()

        # Act
        row, errors = _classify(
            _config(regime), exposure, _counterparties(), _permissions(_CORP_AIRB)
        )

        # Assert — the route is unchanged; the demotion is no longer silent
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize("regime", REGIMES)
    def test_airb_plus_firb_permission_lands_on_firb_with_one_warning(self, regime: str) -> None:
        # Arrange
        exposure = _exposure()

        # Act
        row, errors = _classify(
            _config(regime), exposure, _counterparties(), _permissions(_CORP_AIRB, _CORP_FIRB)
        )

        # Assert
        assert row["approach"] == ApproachType.FIRB.value
        assert _demotions(errors) == [ApproachType.FIRB.value]

    @pytest.mark.parametrize("regime", REGIMES)
    def test_warning_carries_the_row_count_and_the_lgd_field(self, regime: str) -> None:
        # Arrange
        exposure = _exposure()

        # Act
        _row, errors = _classify(
            _config(regime), exposure, _counterparties(), _permissions(_CORP_AIRB)
        )

        # Assert
        (warning,) = [error for error in errors if error.code == _CODE]
        assert warning.severity.value == "warning"
        assert warning.field_name == "lgd"
        assert warning.message.startswith("1 exposure(s)")

    @pytest.mark.parametrize("regime", REGIMES)
    def test_orgwide_managed_as_retail_row_without_lgd_is_named(self, regime: str) -> None:
        """The managed-as-retail-without-LGD rung sends the row to SA on ANY permission
        source; with an LGD it would have reached the org-wide A-IRB retail permission."""
        # Arrange
        exposure = _exposure(model_id=None, internal_pd=0.02, drawn=_RETAIL_DRAWN)
        counterparties = _counterparties(
            entity_type="individual", revenue=None, managed_as_retail=True
        )

        # Act
        row, errors = _classify(
            _config(regime, irb_permissions=_full_irb(regime)), exposure, counterparties
        )

        # Assert
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize("regime", REGIMES)
    def test_crr_ipre_without_lgd_is_named_but_b31_slotting_is_not(self, regime: str) -> None:
        """B31 Art. 147A(1)(c) slots IPRE whatever its LGD; CRR has no such rung, so the
        SL A-IRB route really was lost to the missing LGD there."""
        # Arrange
        exposure = _exposure()

        # Act
        row, errors = _classify(
            _config(regime),
            exposure,
            _counterparties(entity_type="specialised_lending"),
            _permissions(_SL_AIRB),
            specialised_lending=_sl_table("ipre"),
        )

        # Assert
        if regime == "b31":
            assert row["approach"] == ApproachType.SLOTTING.value
            assert _demotions(errors) == []
        else:
            assert row["approach"] == ApproachType.SA.value
            assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("sl_type", ["project_finance", "object_finance", "ipre"])
    def test_orgwide_sl_without_lgd_is_named_on_slotting(self, regime: str, sl_type: str) -> None:
        """The org-wide SL A-IRB rung needs an LGD as the model-path one does, so a
        full-IRB SL row without one falls to slotting and is named — except a Basel 3.1
        IPRE row, which Art. 147A(1)(c) slots whatever its LGD."""
        # Arrange
        lgd_blind = regime == "b31" and sl_type == "ipre"
        config = _config(regime, irb_permissions=_full_irb(regime))
        counterparties = _counterparties(entity_type="specialised_lending")

        # Act
        row, errors = _classify(
            config,
            _exposure(model_id=None),
            counterparties,
            specialised_lending=_sl_table(sl_type),
        )
        row_with_lgd, _ = _classify(
            config,
            _exposure(model_id=None, lgd=0.45),
            counterparties,
            specialised_lending=_sl_table(sl_type),
        )

        # Assert — the org-wide path, so no model_permissions table and no model_id
        assert row["approach"] == ApproachType.SLOTTING.value
        assert row_with_lgd["approach"] == (
            ApproachType.SLOTTING.value if lgd_blind else ApproachType.AIRB.value
        )
        assert _demotions(errors) == ([] if lgd_blind else [ApproachType.SLOTTING.value])

    @pytest.mark.parametrize("regime", REGIMES)
    def test_crr_large_corporate_is_named_but_b31_large_corporate_is_not(self, regime: str) -> None:
        """PS1/26 Art. 147A(1)(e) removes A-IRB from a > GBP 440m corporate whatever its
        LGD, so under B31 the LGD caused nothing. CRR has no such restriction."""
        # Arrange
        exposure = _exposure()

        # Act
        row, errors = _classify(
            _config(regime),
            exposure,
            _counterparties(revenue=_LARGE_REVENUE),
            _permissions(_CORP_AIRB),
        )

        # Assert
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == ([] if regime == "b31" else [ApproachType.SA.value])


class TestNoFalseAlarm:
    @pytest.mark.parametrize("regime", REGIMES)
    def test_own_lgd_reaches_airb_silently(self, regime: str) -> None:
        row, errors = _classify(
            _config(regime), _exposure(lgd=0.45), _counterparties(), _permissions(_CORP_AIRB)
        )

        assert row["approach"] == ApproachType.AIRB.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    def test_firb_only_permission_without_lgd_is_not_a_demotion(self, regime: str) -> None:
        row, errors = _classify(
            _config(regime), _exposure(), _counterparties(), _permissions(_CORP_FIRB)
        )

        assert row["approach"] == ApproachType.FIRB.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    def test_ccp_lands_on_sa_whatever_its_lgd(self, regime: str) -> None:
        row, errors = _classify(
            _config(regime),
            _exposure(),
            _counterparties(entity_type="ccp", revenue=None),
            _permissions(_CORP_AIRB, _INSTITUTION_AIRB),
        )

        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    def test_sa_only_firm_managed_as_retail_row_is_not_a_demotion(self, regime: str) -> None:
        """B9: run the alarm where nothing is wrong — an SA-only firm holds no A-IRB
        permission, so a null LGD cost it nothing."""
        row, errors = _classify(
            _sa_only_config(regime),
            _exposure(model_id=None, internal_pd=0.02, drawn=_RETAIL_DRAWN),
            _counterparties(entity_type="individual", revenue=None, managed_as_retail=True),
        )

        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    def test_orgwide_airb_corporate_without_lgd_stays_on_airb_silently(self, regime: str) -> None:
        """The org-wide path keeps the row on A-IRB (BR001 names it at the exit)."""
        row, errors = _classify(
            _config(regime, irb_permissions=_full_irb(regime)),
            _exposure(model_id=None),
            _counterparties(),
        )

        assert row["approach"] == ApproachType.AIRB.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    def test_no_internal_rating_is_not_an_lgd_demotion(self, regime: str) -> None:
        row, errors = _classify(
            _config(regime),
            _exposure(internal_pd=None),
            _counterparties(),
            _permissions(_CORP_AIRB),
        )

        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    def test_ccr_modelled_lgd_is_an_own_estimate_for_the_airb_rung(self, regime: str) -> None:
        """P1.215: a CCR row carries its A-IRB own-estimate LGD on ``ccr_modelled_lgd``."""
        row, errors = _classify(
            _config(regime),
            _exposure(ccr_modelled_lgd=0.40),
            _counterparties(),
            _permissions(_CORP_AIRB),
        )

        assert row["approach"] == ApproachType.AIRB.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    def test_managed_as_retail_row_with_ccr_modelled_lgd_is_not_named(self, regime: str) -> None:
        """The managed-as-retail rung reads the lending ``lgd`` only, so this row still
        lands on SA — but it HAS an own LGD estimate, so CLS017's "lgd and
        ccr_modelled_lgd both null" would misstate the cause. Routing unchanged."""
        # Arrange
        exposure = _exposure(
            model_id=None, internal_pd=0.02, drawn=_RETAIL_DRAWN, ccr_modelled_lgd=0.40
        )
        counterparties = _counterparties(
            entity_type="individual", revenue=None, managed_as_retail=True
        )

        # Act
        row, errors = _classify(
            _config(regime, irb_permissions=_full_irb(regime)), exposure, counterparties
        )

        # Assert
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == []


# ---------------------------------------------------------------------------
# Limb 2 — rule-set LGD rows take the rule's route
# ---------------------------------------------------------------------------

# A purchased corporate receivable on a derived PD with no own LGD lands on A-IRB in
# both regimes, whichever map holds the A-IRB permission: PS1/26 Art. 161(2)(a) and
# CRR Art. 161(2) (own LGD only where the EL decomposes reliably) both give the
# A-IRB institution the Art. 161(1)(e)-(g) value.
_PERMISSION_MAPS = {"airb": (_CORP_AIRB,), "airb+firb": (_CORP_AIRB, _CORP_FIRB)}


class TestPurchasedCorporateReceivablesTakeTheRuleRoute:
    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("permission_map", ["airb", "airb+firb"])
    def test_senior_receivable_on_a_derived_pd_lands_on_airb_unnamed(
        self, regime: str, permission_map: str
    ) -> None:
        # Arrange — Art. 160(2)(a) pool: no obligor PD, no LGD, an EL estimate
        exposure = _exposure(internal_pd=None, subtype="senior", el_estimate=_EL_SENIOR)

        # Act
        row, errors = _classify(
            _config(regime),
            exposure,
            _counterparties(),
            _permissions(*_PERMISSION_MAPS[permission_map]),
        )

        # Assert — pre-P1.348: SA (A-IRB-only) / F-IRB (A-IRB + F-IRB), silently, both
        # regimes. Round 4 kept CRR there (SA named by CLS017, F-IRB silent).
        assert row["approach"] == ApproachType.AIRB.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("permission_map", ["airb", "airb+firb"])
    def test_senior_receivable_takes_the_art_161_1_e_lgd(
        self, regime: str, permission_map: str
    ) -> None:
        # Arrange — A-IRB at 45% (CRR) / 40% (B31)
        exposure = _exposure(internal_pd=None, subtype="senior", el_estimate=_EL_SENIOR)

        # Act
        row = _classify_with_lgd(
            _config(regime),
            exposure,
            _counterparties(),
            _permissions(*_PERMISSION_MAPS[permission_map]),
        )

        # Assert
        assert row["approach"] == ApproachType.AIRB.value
        assert row["lgd"] == pytest.approx(_LGD_PR_SENIOR[regime], abs=1e-12)
        assert row["irb_lgd_branch_reason"] == "supervisory_subtype"

    @pytest.mark.parametrize("regime", REGIMES)
    def test_subordinated_receivable_takes_the_art_161_1_f_lgd(self, regime: str) -> None:
        exposure = _exposure(internal_pd=None, subtype="subordinated", el_estimate=0.03)

        row = _classify_with_lgd(
            _config(regime),
            exposure,
            _counterparties(),
            _permissions(*_PERMISSION_MAPS["airb+firb"]),
        )

        assert row["approach"] == ApproachType.AIRB.value
        assert row["lgd"] == pytest.approx(_LGD_PR_SUBORDINATED, abs=1e-12)

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("permission_map", ["airb", "airb+firb"])
    def test_corporate_dilution_receivable_on_the_el_pd_lands_on_airb_unnamed(
        self, regime: str, permission_map: str
    ) -> None:
        """Art. 160(6) first sentence: PD = the dilution EL estimate; Art. 161(1)(g)."""
        # Arrange
        exposure = _exposure(internal_pd=None, subtype="dilution_risk", el_dilution_estimate=0.01)

        # Act
        row, errors = _classify(
            _config(regime),
            exposure,
            _counterparties(),
            _permissions(*_PERMISSION_MAPS[permission_map]),
        )

        # Assert
        assert row["approach"] == ApproachType.AIRB.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("subtype", ["senior", "subordinated"])
    def test_firm_supplied_pd_without_lgd_is_demoted_and_named(
        self, regime: str, subtype: str
    ) -> None:
        """PS1/26 Art. 161(2)(a)(i)/(ii) supply the A-IRB LGD only "where PD is determined
        in accordance with point (a)/(b) of Article 160(2)" (CRR Art. 161(1)(e)/(f): where
        the institution "is not able to estimate PDs"). A firm PD wins over the derivation,
        so the row is not that population and needs an own LGD for A-IRB."""
        # Arrange — firm PD 0.1%, no EL estimate, no LGD, A-IRB-only
        exposure = _exposure(internal_pd=0.001, subtype=subtype)

        # Act
        row, errors = _classify(
            _config(regime), exposure, _counterparties(), _permissions(_CORP_AIRB)
        )

        # Assert
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize("regime", REGIMES)
    def test_firm_supplied_pd_on_firb_is_a_named_demotion_not_the_rule_route(
        self, regime: str
    ) -> None:
        """The F-IRB landing carries the rule's value only for the derived-PD population;
        a firm-PD receivable reached F-IRB because its own LGD was missing."""
        exposure = _exposure(internal_pd=0.001, subtype="senior")

        row, errors = _classify(
            _config(regime),
            exposure,
            _counterparties(),
            _permissions(*_PERMISSION_MAPS["airb+firb"]),
        )

        assert row["approach"] == ApproachType.FIRB.value
        assert _demotions(errors) == [ApproachType.FIRB.value]

    @pytest.mark.parametrize("regime", REGIMES)
    def test_firm_supplied_pd_beats_an_el_estimate_and_is_still_demoted(self, regime: str) -> None:
        """An EL estimate on the row does not make the PD derived: the firm PD wins."""
        exposure = _exposure(internal_pd=0.001, subtype="senior", el_estimate=_EL_SENIOR)

        row, errors = _classify(
            _config(regime), exposure, _counterparties(), _permissions(_CORP_AIRB)
        )

        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]


# A PD on the row before the Art. 160(6) derivation runs: the obligor's own (rating)
# PD, which wins the derivation's coalesce. 0.1% — well below the dilution EL.
_OBLIGOR_PD = 0.001
_EL_DILUTION = 0.01


class TestCorporateDilutionNeedsTheElPd:
    """Both regimes set the dilution PD equal to the EL estimate for dilution risk (CRR
    and PS1/26 Art. 160(6) first sentence); only a reliable decomposition displaces it,
    and then the decomposed LGD goes with it (CRR Art. 161(2); PS1/26 Art.
    161(2)(b)(ii)). A rated pool counterparty's own PD overrides
    ``el_dilution_estimate``, so the A-IRB rung does not supply the (g) LGD for it in
    either regime. On F-IRB the regimes differ on the LGD alone: CRR Art. 161(1)(g)
    ("for dilution risk of purchased corporate receivables: 75 %") has no PD condition,
    PS1/26 Art. 161(1)(g) does."""

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        "el_dilution", [None, _EL_DILUTION], ids=["no_el_estimate", "different_el_estimate"]
    )
    def test_obligor_pd_dilution_on_an_airb_only_map_lands_on_sa_and_is_named(
        self, regime: str, el_dilution: float | None
    ) -> None:
        # Arrange — obligor PD 0.1%, no LGD, A-IRB-only
        exposure = _exposure(
            internal_pd=_OBLIGOR_PD, subtype="dilution_risk", el_dilution_estimate=el_dilution
        )

        # Act
        row, errors = _classify(
            _config(regime), exposure, _counterparties(), _permissions(_CORP_AIRB)
        )

        # Assert — round 2 put the B31 row on A-IRB at PD 0.1% / LGD 100%, below SA; a
        # CRR corporate route not gated on the PD's provenance would do the same at 75%
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize(
        "el_dilution", [None, _EL_DILUTION], ids=["no_el_estimate", "different_el_estimate"]
    )
    def test_b31_obligor_pd_dilution_on_firb_is_a_named_demotion(
        self, el_dilution: float | None
    ) -> None:
        # Arrange
        exposure = _exposure(
            internal_pd=_OBLIGOR_PD, subtype="dilution_risk", el_dilution_estimate=el_dilution
        )

        # Act
        row, errors = _classify(
            _config("b31"), exposure, _counterparties(), _permissions(_CORP_AIRB, _CORP_FIRB)
        )

        # Assert — PS1/26 Art. 161(1)(g) binds the 100% to the EL PD, so the F-IRB
        # landing does not carry the rule's LGD
        assert row["approach"] == ApproachType.FIRB.value
        assert _demotions(errors) == [ApproachType.FIRB.value]

    @pytest.mark.parametrize(
        "el_dilution", [None, _EL_DILUTION], ids=["no_el_estimate", "different_el_estimate"]
    )
    def test_crr_obligor_pd_dilution_stays_on_firb_at_75_percent_unnamed(
        self, el_dilution: float | None
    ) -> None:
        """CRR Art. 161(1)(g) gives the F-IRB rung its 75% whatever supplied the PD, so
        no LGD is missing and CLS017 is silent. The PD is the obligor's, not the
        Art. 160(6) EL: that is P1.348 residual (a), a PD-side defect this test does NOT
        pin (it asserts no RWA)."""
        # Arrange
        exposure = _exposure(
            internal_pd=_OBLIGOR_PD, subtype="dilution_risk", el_dilution_estimate=el_dilution
        )
        config = _config("crr")
        permissions = _permissions(_CORP_AIRB, _CORP_FIRB)

        # Act
        row, errors = _classify(config, exposure, _counterparties(), permissions)
        priced = _classify_with_lgd(config, exposure, _counterparties(), permissions)

        # Assert
        assert row["approach"] == ApproachType.FIRB.value
        assert _demotions(errors) == []
        assert priced["lgd"] == pytest.approx(_LGD_DILUTION["crr"], abs=1e-12)

    @pytest.mark.parametrize("regime", REGIMES)
    def test_el_derived_dilution_pd_takes_the_airb_route(self, regime: str) -> None:
        """No PD on the row: Art. 160(6) first sentence sets PD = 1%, and the (g) LGD
        applies on A-IRB in both regimes (A-IRB + F-IRB permission)."""
        # Arrange
        exposure = _exposure(
            internal_pd=None, subtype="dilution_risk", el_dilution_estimate=_EL_DILUTION
        )

        # Act
        row = _classify_with_lgd(
            _config(regime),
            exposure,
            _counterparties(),
            _permissions(*_PERMISSION_MAPS["airb+firb"]),
        )

        # Assert
        assert row["approach"] == ApproachType.AIRB.value
        assert row["internal_pd"] == pytest.approx(_EL_DILUTION, abs=1e-12)
        assert row["lgd"] == pytest.approx(_LGD_DILUTION[regime], abs=1e-12)


# ---------------------------------------------------------------------------
# An obligor in default: Art. 160(3) sets the PD, so the rule supplies no A-IRB LGD
# ---------------------------------------------------------------------------

# A senior EL estimate high enough to be a defaulted pool's: the Art. 160(2)(a) derivation
# still fills ``internal_pd`` (0.30 / 0.45 CRR, 0.30 / 0.40 B31), which the F-IRB rung
# needs; the IRB stage then overrides it with the Art. 160(3) 100%.
_EL_DEFAULTED = 0.30


def _is_defaulted_frame(
    subtype: str, *, pd_derived: bool, is_defaulted: bool | None
) -> pl.LazyFrame:
    """The columns the two rule-LGD predicates read, for one corporate receivable on F-IRB."""
    # Imported here so the module still collects against a tree without the provenance.
    from rwa_calc.engine.classify.subtypes import PURCHASED_RECEIVABLES_PD_DERIVED_COLUMN

    return pl.LazyFrame(
        {
            "purchased_receivables_subtype": [subtype],
            "exposure_class_irb": [ExposureClass.CORPORATE.value],
            PURCHASED_RECEIVABLES_PD_DERIVED_COLUMN: [pd_derived],
            "is_defaulted": [is_defaulted],
            "approach": [ApproachType.FIRB.value],
        },
        schema_overrides={"is_defaulted": pl.Boolean},
    )


class TestDefaultedReceivableNeedsAnOwnLgd:
    """PS1/26 Art. 161(2)(a)(i)-(iii) give the A-IRB institution the Art. 161(1)(e)-(g)
    value only "where PD is determined in accordance with" Art. 160(2)(a)/(b) or the
    first sentence of Art. 160(6), and Art. 160(3) reads "An institution shall use a PD
    of 100% for obligors in default." A defaulted obligor's PD is not the derived one,
    so the rule supplies no LGD: an A-IRB institution owes an own LGD-in-default and
    ELBE (Art. 181(1)(h)), and without them the row keeps the route it had before
    P1.348 — SA on an A-IRB-only map, F-IRB beside an F-IRB permission — and CLS017
    names it. CRR the same, through Art. 161(1)(e)/(f) ("where an institution is not
    able to estimate PDs") and Art. 160(3).

    Round 6 of this item took the row to A-IRB at the supervisory LGD with a null BEEL
    read as 0 — K = LGD, EL 0, no error: CRR 5,625,000 / EL 0 against SA 1,500,000 or
    F-IRB 0 / EL 450,000; Basel 3.1 5,000,000 / EL 0 against 1,500,000 or 0 / 400,000.

    The F-IRB landing is named too (``_firb_rule_lgd_expr``'s derived-PD limb excludes
    a defaulted row): that limb holds an F-IRB row at the rule's Art. 161(1)(e)-(g)
    value on the PD the rule pairs it with, and a defaulted row's PD is the Art. 160(3)
    one, so like any other defaulted row without an own LGD it was demoted. The CRR
    dilution limb is the one exception, deliberately: CRR Art. 161(1)(g) gives 75% with
    no PD condition, so a CRR defaulted dilution row on F-IRB is not named; PS1/26 Art.
    161(1)(g) binds the 100% to the Art. 160(6) PD, so the Basel 3.1 one is."""

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("permission_map", ["airb", "airb+firb"])
    @pytest.mark.parametrize("default_source", ["counterparty", "exposure"])
    def test_defaulted_derived_pd_receivable_keeps_its_route_and_is_named(
        self, regime: str, permission_map: str, default_source: str
    ) -> None:
        # Arrange — no PD, no LGD, a senior EL estimate; default on the obligor or the row
        exposure = _exposure(
            internal_pd=None,
            subtype="senior",
            el_estimate=_EL_DEFAULTED,
            is_defaulted=default_source == "exposure",
        )
        counterparties = _counterparties(defaulted=default_source == "counterparty")
        landed = ApproachType.SA if permission_map == "airb" else ApproachType.FIRB

        # Act
        row, errors = _classify(
            _config(regime),
            exposure,
            counterparties,
            _permissions(*_PERMISSION_MAPS[permission_map]),
        )

        # Assert — round 6: advanced_irb on both maps, no CLS017
        assert row["is_defaulted"] is True
        assert row["internal_pd"] == pytest.approx(
            _EL_DEFAULTED / _LGD_PR_SENIOR[regime], abs=1e-12
        )
        assert row["approach"] == landed.value
        assert _demotions(errors) == [landed.value]

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        ("is_defaulted", "expected"),
        [(True, False), (False, True), (None, True)],
        ids=["defaulted", "performing", "null_flag"],
    )
    def test_the_rule_set_gate_excludes_an_obligor_in_default(
        self, regime: str, is_defaulted: bool | None, expected: bool
    ) -> None:
        """A null flag reads as performing, as every other ``is_defaulted`` consumer in
        the classifier reads it (``audit``'s DQ008)."""
        from rwa_calc.engine.classify.approach import _rule_set_airb_lgd_expr

        # Arrange
        frame = _is_defaulted_frame("senior", pd_derived=True, is_defaulted=is_defaulted)
        pack = RulepackV0.from_config(_config(regime)).pack

        # Act
        opened = frame.select(_rule_set_airb_lgd_expr(pack)).collect().item()

        # Assert
        assert opened is expected

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        ("is_defaulted", "expected"),
        [(True, False), (False, True), (None, True)],
        ids=["defaulted", "performing", "null_flag"],
    )
    def test_the_firb_rule_lgd_derived_pd_limb_excludes_an_obligor_in_default(
        self, regime: str, is_defaulted: bool | None, expected: bool
    ) -> None:
        """A senior row, so only the derived-PD limb can hold it (the CRR dilution limb
        is subtype ``dilution_risk`` only)."""
        from rwa_calc.engine.classify.approach import _firb_rule_lgd_expr

        # Arrange
        frame = _is_defaulted_frame("senior", pd_derived=True, is_defaulted=is_defaulted)
        pack = RulepackV0.from_config(_config(regime)).pack

        # Act
        held = frame.select(_firb_rule_lgd_expr(pack)).collect().item()

        # Assert
        assert held is expected

    @pytest.mark.parametrize(("regime", "named"), [("crr", []), ("b31", [ApproachType.FIRB.value])])
    def test_defaulted_dilution_receivable_on_firb_is_named_only_where_the_lgd_needs_the_pd(
        self, regime: str, named: list[str]
    ) -> None:
        """CRR Art. 161(1)(g) "for dilution risk of purchased corporate receivables: 75 %"
        has no PD condition, so the F-IRB 75% is the rule's whatever the PD; PS1/26 Art.
        161(1)(g) gives the 100% only "where PD is determined in accordance with the first
        sentence of Article 160(6)", which a defaulted obligor's PD is not."""
        # Arrange — Art. 160(6) EL 30%, no PD, no LGD, obligor in default
        exposure = _exposure(
            internal_pd=None, subtype="dilution_risk", el_dilution_estimate=_EL_DEFAULTED
        )

        # Act
        row, errors = _classify(
            _config(regime),
            exposure,
            _counterparties(defaulted=True),
            _permissions(*_PERMISSION_MAPS["airb+firb"]),
        )

        # Assert — round 6: advanced_irb, no CLS017, in both regimes
        assert row["approach"] == ApproachType.FIRB.value
        assert _demotions(errors) == named


def _retail_dilution(*, el_dilution: float | None, model_id: str | None) -> pl.LazyFrame:
    """A GBP 100,000 retail dilution receivable on the obligor's rating PD (0.1%)."""
    return _exposure(
        internal_pd=_OBLIGOR_PD,
        model_id=model_id,
        subtype="dilution_risk",
        el_dilution_estimate=el_dilution,
        drawn=_RETAIL_DRAWN,
    )


def _retail_counterparty() -> pl.LazyFrame:
    """An individual managed as retail: the managed-as-retail-without-LGD rung applies."""
    return _counterparties(entity_type="individual", revenue=None, managed_as_retail=True)


class TestRetailDilutionRoute:
    """CRR Art. 163(3) and PS1/26 Art. 163(3)(a): "For dilution risk of purchased
    receivables PD shall be set equal to EL estimates for dilution risk", unless the EL
    decomposes reliably — and then the decomposed LGD goes with it (CRR Art. 164(1)
    third sentence; PS1/26 Art. 164(1)(c)). The supervisory dilution LGD (CRR Art.
    164(1) 75%; PS1/26 Art. 164(1)(b) 100%) is therefore the rule's A-IRB route only on
    a PD equal to the dilution EL. No retail PD is derived: a retail row's ``internal_pd``
    can only be the obligor's rating PD from the counterparty ratings join (the loan,
    facility and contingent schemas carry no PD), so in BOTH regimes the row keeps its
    route (SA) and is named by CLS017 — on the model-permission path, and on the
    org-wide path for a counterparty managed as retail. The org-wide row NOT managed as
    retail is residual (d) (see the module docstring) and is not pinned here."""

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        "el_dilution", [None, _EL_DILUTION], ids=["no_el_estimate", "with_el_estimate"]
    )
    def test_model_path_retail_dilution_on_a_rating_pd_stays_on_sa_and_is_named(
        self, regime: str, el_dilution: float | None
    ) -> None:
        # Arrange
        exposure = _retail_dilution(el_dilution=el_dilution, model_id=_MODEL)

        # Act
        row, errors = _classify(
            _config(regime), exposure, _retail_counterparty(), _permissions(_RETAIL_AIRB)
        )

        # Assert — round 4 put the CRR row on A-IRB at the rating PD 0.1% / LGD 75%
        # (32,983.71 against SA 75,000) with no error; round 3 did the same under B31
        assert row["approach"] == ApproachType.SA.value
        assert row["internal_pd"] == pytest.approx(_OBLIGOR_PD, abs=1e-12)
        assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        "el_dilution", [None, _EL_DILUTION], ids=["no_el_estimate", "with_el_estimate"]
    )
    def test_orgwide_retail_dilution_on_a_rating_pd_stays_on_sa_and_is_named(
        self, regime: str, el_dilution: float | None
    ) -> None:
        """The org-wide full-IRB permission: the managed-as-retail-without-LGD rung keeps
        the row on SA unless the rule supplies its LGD, which it does not on this PD."""
        # Arrange
        exposure = _retail_dilution(el_dilution=el_dilution, model_id=None)

        # Act
        row, errors = _classify(
            _config(regime, irb_permissions=_full_irb(regime)), exposure, _retail_counterparty()
        )

        # Assert — round 4: CRR A-IRB at PD 0.1% / LGD 75%, no error
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize(
        ("regime", "pd_derived", "expected"),
        [
            ("crr", False, False),
            ("crr", True, True),
            ("b31", False, False),
            ("b31", True, True),
        ],
        ids=["crr-rating_pd", "crr-el_pd", "b31-rating_pd", "b31-el_pd"],
    )
    def test_the_retail_dilution_gate_is_the_pd_method(
        self, regime: str, pd_derived: bool, expected: bool
    ) -> None:
        """The gate is the PD's provenance, not a blanket retail exclusion: a retail
        Art. 163(3) PD (``_pr_pd_derived``, set by the PD derivation) would open the limb
        in either regime with no change to the gate."""
        # Imported here, not at module top, so the rest of this module still collects
        # (and fails per test) against a tree without the gate.
        from rwa_calc.engine.classify.approach import _rule_set_airb_lgd_expr
        from rwa_calc.engine.classify.subtypes import PURCHASED_RECEIVABLES_PD_DERIVED_COLUMN

        # Arrange
        frame = pl.LazyFrame(
            {
                "purchased_receivables_subtype": ["dilution_risk"],
                "exposure_class_irb": [ExposureClass.RETAIL_OTHER.value],
                PURCHASED_RECEIVABLES_PD_DERIVED_COLUMN: [pd_derived],
                "is_defaulted": [False],
            }
        )
        pack = RulepackV0.from_config(_config(regime)).pack

        # Act
        opened = frame.select(_rule_set_airb_lgd_expr(pack)).collect().item()

        # Assert
        assert opened is expected

    @pytest.mark.parametrize("regime", REGIMES)
    def test_retail_senior_subtype_has_no_rule_set_lgd_and_stays_demoted(self, regime: str) -> None:
        """Art. 161(1)(e) is a CORPORATE receivables rate; retail A-IRB takes own LGDs
        (Art. 164(1)(a)), so a retail senior receivable without one is a data gap."""
        row, errors = _classify(
            _config(regime),
            _exposure(internal_pd=0.02, subtype="senior", drawn=_RETAIL_DRAWN),
            _retail_counterparty(),
            _permissions(_RETAIL_AIRB),
        )

        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize("regime", REGIMES)
    def test_respelled_subtype_is_not_the_rule_set_population(self, regime: str) -> None:
        """The LGD dispatch matches the subtype exactly, so ``Dilution_Risk`` would be
        priced on the generic fallback — it is not routed, and the demotion is named."""
        row, errors = _classify(
            _config(regime),
            _exposure(internal_pd=0.02, subtype="Dilution_Risk", drawn=_RETAIL_DRAWN),
            _retail_counterparty(),
            _permissions(_RETAIL_AIRB),
        )

        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]


# ---------------------------------------------------------------------------
# The managed-as-retail-without-LGD rung: judged on the class an LGD would give
# ---------------------------------------------------------------------------

# A GBP 5m-turnover SME managed as retail, EAD GBP 100,000: it qualifies as retail (CRR /
# PS1/26 Art. 147(5)), and ``reclassify_corporate_to_retail`` would put it in retail had it
# carried an own LGD; without one its IRB class stays CORPORATE_SME.
_SME_REVENUE = 5_000_000.0
_FIRM_PD = 0.001
_SME_AIRB = (ExposureClass.CORPORATE_SME.value, ApproachType.AIRB.value)
_SME_FIRB = (ExposureClass.CORPORATE_SME.value, ApproachType.FIRB.value)
_MORTGAGE_AIRB = (ExposureClass.RETAIL_MORTGAGE.value, ApproachType.AIRB.value)
# The org-wide F-IRB-only map: F-IRB for corporates, no A-IRB anywhere.
_ORGWIDE_FIRB_ONLY = IRBPermissions(
    permissions={
        ExposureClass.CORPORATE: {ApproachType.SA, ApproachType.FIRB},
        ExposureClass.CORPORATE_SME: {ApproachType.SA, ApproachType.FIRB},
    }
)
# Model-permission rows per map; ``orgwide_*`` maps run with no model_permissions table.
_MAR_MODEL_MAPS: dict[str, tuple[tuple[str, str], ...]] = {
    "model_sme_airb": (_SME_AIRB,),
    "model_sme_airb_firb": (_SME_AIRB, _SME_FIRB),
    "model_sme_firb": (_SME_FIRB,),
    "model_retail_airb": (_RETAIL_AIRB,),
    "model_retail_airb_sme_firb": (_RETAIL_AIRB, _SME_FIRB),
    "model_mortgage_airb": (_MORTGAGE_AIRB,),
}
_MAR_ORGWIDE_MAPS = ("orgwide_full_irb", "orgwide_firb_only")


def _mar_sme(
    regime: str,
    permission_map: str,
    *,
    internal_pd: float | None,
    lgd: float | None = None,
    subtype: str | None = "senior",
    property_value: float | None = None,
    apply_fi_scalar: bool = False,
) -> tuple[dict, list[CalculationError]]:
    """The managed-as-retail SME, ``lgd`` (None: no own LGD), on ``permission_map``.

    ``internal_pd`` None: a senior receivable whose PD the Art. 160(2)(a) derivation
    supplies (EL estimate, corporate class only); otherwise the firm's PD.
    ``property_value``: property collateral, so an own LGD reclassifies the row to
    RETAIL_MORTGAGE rather than RETAIL_OTHER. ``apply_fi_scalar``: the obligor is flagged
    for the Art. 153(2) multiplier (FSE status under Basel 3.1 on a corporate row only).
    """
    orgwide = permission_map in _MAR_ORGWIDE_MAPS
    exposure = _exposure(
        lgd=lgd,
        internal_pd=internal_pd,
        subtype=subtype,
        el_estimate=_EL_SENIOR if internal_pd is None else None,
        drawn=_RETAIL_DRAWN,
        model_id=None if orgwide else _MODEL,
    )
    if property_value is not None:
        exposure = exposure.with_columns(
            pl.lit(property_value, dtype=pl.Float64).alias("property_collateral_value")
        )
    counterparties = _counterparties(revenue=_SME_REVENUE, managed_as_retail=True)
    if apply_fi_scalar:
        counterparties = counterparties.with_columns(
            pl.lit(value=True).alias("apply_fi_scalar"),
            pl.lit(value=False).alias("is_financial_sector_entity"),
        )
    if permission_map == "orgwide_full_irb":
        return _classify(
            _config(regime, irb_permissions=_full_irb(regime)), exposure, counterparties
        )
    if permission_map == "orgwide_firb_only":
        return _classify(
            _config(regime, irb_permissions=_ORGWIDE_FIRB_ONLY), exposure, counterparties
        )
    return _classify(
        _config(regime), exposure, counterparties, _permissions(*_MAR_MODEL_MAPS[permission_map])
    )


class TestManagedAsRetailReceivable:
    """An SME managed as retail: the managed-as-retail-without-LGD rung holds it on SA.

    The obligor is managed as retail, qualifies as retail and is SME-sized, so the row
    meets CRR / PS1/26 Art. 147(5)(a)(ii): with an own LGD it is a retail exposure, not a
    purchased CORPORATE receivable, so Art. 160(2), 161(1)(e)-(g) and 161(2) do not supply
    its LGD; retail default risk takes an own LGD (CRR Art. 164(1); PS1/26
    Art. 164(1)(a)). The row stays on SA without one on every permission map, as before
    P1.348. (A non-SME obligor fails (a)(ii) and passes the rung:
    ``TestNonSmeManagedAsRetailReceivable``.)

    CLS017 names it only where an own LGD would have taken it to A-IRB, and an own LGD
    also moves it: ``reclassify_corporate_to_retail`` puts it in RETAIL_OTHER (or
    RETAIL_MORTGAGE where property secures it), where the purchased-receivables PD
    derivation does not run. So the counterfactual is judged on that retail class — a
    retail A-IRB permission, a PD the firm supplied — not on the CORPORATE_SME class the
    missing LGD left it in.

    An earlier attempt judged it on CORPORATE_SME: it named a derived-PD receivable on every
    A-IRB map and a firm-PD one on a CORPORATE_SME A-IRB map — rows an own LGD leaves on SA —
    and stayed silent on a firm-PD row on a RETAIL_OTHER A-IRB map, which an own LGD
    takes to A-IRB (CRR 36,966.69, Basel 3.1 45,772.72 against SA 57,142.50 / 75,000.00).
    """

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        "permission_map",
        ["model_sme_airb", "model_sme_airb_firb", "model_retail_airb", "orgwide_full_irb"],
    )
    def test_derived_pd_receivable_stays_on_sa_unnamed(
        self, regime: str, permission_map: str
    ) -> None:
        """An own LGD makes it retail, where no PD is derived: SA either way."""
        # Arrange / Act — Art. 160(2)(a) pool: no obligor PD, no LGD, an EL estimate
        row, errors = _mar_sme(regime, permission_map, internal_pd=None)

        # Assert
        assert row["internal_pd"] == pytest.approx(_EL_SENIOR / _LGD_PR_SENIOR[regime]), (
            "the PD was not derived, so this row cannot tell a counterfactual that keeps "
            "the corporate-only PD from one that drops it"
        )
        assert row["qualifies_as_retail"] is True
        assert row["exposure_class_irb"] == ExposureClass.CORPORATE_SME.value
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("permission_map", ["model_sme_firb", "orgwide_firb_only"])
    def test_firb_only_map_keeps_the_receivable_on_sa_unnamed(
        self, regime: str, permission_map: str
    ) -> None:
        """No A-IRB permission, so no A-IRB route was lost: SA, and no CLS017."""
        # Arrange / Act
        row, errors = _mar_sme(regime, permission_map, internal_pd=None)

        # Assert — an earlier attempt put it on foundation_irb here, with no error
        assert row["internal_pd"] == pytest.approx(_EL_SENIOR / _LGD_PR_SENIOR[regime]), (
            "the PD was not derived, so the row is not the rule-set population"
        )
        assert row["qualifies_as_retail"] is True
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        ("permission_map", "named"),
        [
            ("model_sme_airb", False),
            ("model_sme_airb_firb", False),
            ("model_sme_firb", False),
            ("model_retail_airb", True),
            ("model_retail_airb_sme_firb", True),
            ("orgwide_full_irb", True),
            ("orgwide_firb_only", False),
        ],
    )
    def test_firm_pd_row_is_named_only_where_its_retail_class_holds_airb(
        self, regime: str, permission_map: str, named: bool
    ) -> None:
        """A firm PD of 0.1%: named where the RETAIL class holds an A-IRB permission."""
        # Arrange / Act
        row, errors = _mar_sme(regime, permission_map, internal_pd=_FIRM_PD)

        # Assert — an earlier attempt named model_sme_airb[_firb] and missed
        # model_retail_airb[_sme_firb]
        assert row["exposure_class_irb"] == ExposureClass.CORPORATE_SME.value
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == ([ApproachType.SA.value] if named else [])

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        ("permission_map", "named"),
        [("model_mortgage_airb", True), ("model_retail_airb", False)],
    )
    def test_property_secured_row_is_judged_on_the_retail_mortgage_class(
        self, regime: str, permission_map: str, named: bool
    ) -> None:
        """Property collateral: an own LGD reclassifies the row to RETAIL_MORTGAGE."""
        # Arrange / Act
        row, errors = _mar_sme(
            regime, permission_map, internal_pd=_FIRM_PD, subtype=None, property_value=50_000.0
        )

        # Assert
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == ([ApproachType.SA.value] if named else [])

    @pytest.mark.parametrize("regime", REGIMES)
    def test_fi_scalar_obligor_is_judged_on_its_retail_fse_status(self, regime: str) -> None:
        """Basel 3.1 reads ``apply_fi_scalar`` as FSE status on a corporate row only
        (``derive_effective_fse_status``), and the Art. 147A(1)(e) block reads that status.
        The row is corporate without an LGD and retail with one, so the counterfactual
        must read the retail row's status (not FSE), or the block hides the demotion."""
        # Arrange / Act
        row, errors = _mar_sme(
            regime, "model_retail_airb", internal_pd=_FIRM_PD, subtype=None, apply_fi_scalar=True
        )

        # Assert
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize(
        "permission_map", [*_MAR_MODEL_MAPS, *_MAR_ORGWIDE_MAPS], ids=lambda name: name
    )
    @pytest.mark.parametrize(
        ("internal_pd", "subtype", "property_value", "apply_fi_scalar"),
        [
            (None, "senior", None, False),
            (_FIRM_PD, "senior", None, False),
            (_FIRM_PD, None, 50_000.0, False),
            (_FIRM_PD, None, None, True),
        ],
        ids=["derived_pd", "firm_pd", "property", "fi_scalar"],
    )
    def test_named_exactly_where_an_own_lgd_reaches_airb(
        self,
        regime: str,
        permission_map: str,
        internal_pd: float | None,
        subtype: str | None,
        property_value: float | None,
        apply_fi_scalar: bool,
    ) -> None:
        """The counterfactual against the real thing: supply the LGD and run the classifier.

        Anchored on the classifier's own route with an LGD, not on the counterfactual's
        reconstruction of it (LESSONS B3), across every map and row shape above."""
        # Arrange
        shape = {
            "internal_pd": internal_pd,
            "subtype": subtype,
            "property_value": property_value,
            "apply_fi_scalar": apply_fi_scalar,
        }

        # Act
        row, errors = _mar_sme(regime, permission_map, **shape)
        row_with_lgd, _ = _mar_sme(regime, permission_map, lgd=0.45, **shape)

        # Assert
        reaches_airb = row_with_lgd["approach"] == ApproachType.AIRB.value
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == ([ApproachType.SA.value] if reaches_airb else [])

    @pytest.mark.parametrize("regime", REGIMES)
    def test_the_sa_landing_message_names_the_managed_as_retail_rung(self, regime: str) -> None:
        """An F-IRB route was permitted (CORPORATE_SME) and the row still landed on SA:
        the message must not say no other IRB route could take the row."""
        # Arrange / Act
        _row, errors = _mar_sme(regime, "model_retail_airb_sme_firb", internal_pd=_FIRM_PD)

        # Assert
        (warning,) = [error for error in errors if error.code == _CODE]
        assert "managed as retail" in warning.message
        assert "no other IRB route" not in warning.message


# ---------------------------------------------------------------------------
# A managed-as-retail obligor that is not an SME: still a corporate receivable
# ---------------------------------------------------------------------------

# CRR / PS1/26 Art. 147(5)(a) admit to the retail class only "(i) exposures to one or more
# natural persons; or (ii) exposures to an SME"; any other credit obligation is corporate
# (CRR Art. 147(7); PS1/26 Art. 147(4A)). ``qualifies_as_retail`` carries no SME limb, so a
# non-SME obligor managed as retail still meets the managed-as-retail rung's conditions.
# Obligors: GBP 100m turnover (above both SME tests, below the PS1/26 Art. 147A(1)(e)
# GBP 440m cut), both regimes; and, CRR only, no turnover and no balance-sheet total, which
# the CRR SME test reads as not an SME. A Basel 3.1 null turnover is the CLS008 large-
# corporate case instead (``TestNonSmeManagedAsRetailReceivable`` restricted cases).
_NON_SME_OBLIGORS = [("crr", _MID_REVENUE), ("crr", None), ("b31", _MID_REVENUE)]
_NON_SME_IDS = ["crr_gbp100m", "crr_null_revenue", "b31_gbp100m"]
_NON_SME_MODEL_MAPS: dict[str, tuple[tuple[str, str], ...]] = {
    "model_airb": (_CORP_AIRB,),
    "model_airb_firb": (_CORP_AIRB, _CORP_FIRB),
    "model_firb": (_CORP_FIRB,),
}
_NON_SME_AIRB_MAPS = ["model_airb", "model_airb_firb", "orgwide_full_irb"]
_NON_SME_FIRB_ONLY_MAPS = ["model_firb", "orgwide_firb_only"]


def _mar_non_sme_args(
    regime: str,
    permission_map: str,
    *,
    revenue: float | None,
    internal_pd: float | None = None,
    lgd: float | None = None,
    defaulted: bool = False,
) -> tuple[object, ...]:
    """``_classify`` arguments: a GBP 100,000 senior receivable of a non-SME obligor managed
    as retail, on ``permission_map``. ``internal_pd`` None: the Art. 160(2)(a) derivation
    supplies the PD (EL 0.4%, no obligor PD); ``lgd`` None: no own LGD."""
    orgwide = permission_map.startswith("orgwide")
    exposure = _exposure(
        lgd=lgd,
        internal_pd=internal_pd,
        subtype="senior",
        el_estimate=_EL_SENIOR if internal_pd is None else None,
        drawn=_RETAIL_DRAWN,
        model_id=None if orgwide else _MODEL,
    )
    counterparties = _counterparties(revenue=revenue, managed_as_retail=True, defaulted=defaulted)
    if permission_map == "orgwide_full_irb":
        return (_config(regime, irb_permissions=_full_irb(regime)), exposure, counterparties)
    if permission_map == "orgwide_firb_only":
        return (_config(regime, irb_permissions=_ORGWIDE_FIRB_ONLY), exposure, counterparties)
    return (
        _config(regime),
        exposure,
        counterparties,
        _permissions(*_NON_SME_MODEL_MAPS[permission_map]),
    )


class TestNonSmeManagedAsRetailReceivable:
    """A derived-PD senior receivable of a NON-SME obligor managed as retail.

    The obligor fails the Art. 147(5)(a)(ii) SME limb, so the row is a purchased CORPORATE
    receivable (CRR Art. 147(7); PS1/26 Art. 147(4A)) — the classifier agrees: with an own
    LGD ``reclassify_corporate_to_retail`` refuses it on ``is_sme_by_size`` and its IRB
    class stays CORPORATE. Its A-IRB LGD is the rule's (PS1/26 Art. 161(2)(a) with
    Art. 151(7)(b); CRR Art. 161(2)), so the managed-as-retail-without-LGD rung — whose
    reason is that a retail-eligible exposure needs an own LGD — must let it through to
    the A-IRB rung on every map that grants A-IRB, both regimes, with no CLS017.

    Before P1.348 the row stayed on SA on every map, silently (no warning); an earlier
    round of this item named it by CLS017 ("supply lgd"), which Art. 151(7)(b) excepts: CRR 18,187.68 -> 100,000.00, Basel 3.1 59,500.00 post-floor ->
    100,000.00 at EAD 100,000, EL 0.04% (``tests/acceptance``).

    The rung is passed only where the A-IRB rung takes the row (the sign-off brief: general
    routing unchanged). On an F-IRB-only map, and where PS1/26 Art. 147A blocks A-IRB, the
    rung's pre-P1.348 SA route is kept — the rung's missing SME limb is a general-routing
    defect for every non-SME row managed as retail, whatever supplied its PD, not one this
    item opens (residual (g)).
    """

    @pytest.mark.parametrize(("regime", "revenue"), _NON_SME_OBLIGORS, ids=_NON_SME_IDS)
    @pytest.mark.parametrize("permission_map", _NON_SME_AIRB_MAPS)
    def test_derived_pd_receivable_takes_the_airb_route_unnamed(
        self, regime: str, revenue: float | None, permission_map: str
    ) -> None:
        """Lands on A-IRB, as it does with an own LGD (the classifier keeps it corporate)."""
        # Arrange
        args = _mar_non_sme_args(regime, permission_map, revenue=revenue)
        args_with_lgd = _mar_non_sme_args(regime, permission_map, revenue=revenue, lgd=0.45)

        # Act
        row, errors = _classify(*args)
        row_with_lgd, _ = _classify(*args_with_lgd)

        # Assert — the rung's conditions hold, and an own LGD does not make it retail
        assert row["cp_is_managed_as_retail"] is True
        assert row["qualifies_as_retail"] is True
        assert row["internal_pd"] == pytest.approx(_EL_SENIOR / _LGD_PR_SENIOR[regime])
        assert row_with_lgd["exposure_class_irb"] == ExposureClass.CORPORATE.value
        # (null, not False, when neither turnover nor total assets is known)
        assert row_with_lgd["reclassified_to_retail"] is not True
        assert row_with_lgd["approach"] == ApproachType.AIRB.value
        # pre-fix: standardised on every map, silent (no CLS017 existed before P1.348)
        assert row["exposure_class_irb"] == ExposureClass.CORPORATE.value
        assert row["approach"] == ApproachType.AIRB.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize(("regime", "revenue"), _NON_SME_OBLIGORS, ids=_NON_SME_IDS)
    @pytest.mark.parametrize("permission_map", _NON_SME_AIRB_MAPS)
    def test_derived_pd_receivable_takes_the_art_161_1_e_lgd(
        self, regime: str, revenue: float | None, permission_map: str
    ) -> None:
        """Priced at the supervisory senior receivables LGD: 45% CRR, 40% Basel 3.1."""
        # Arrange / Act
        row = _classify_with_lgd(*_mar_non_sme_args(regime, permission_map, revenue=revenue))

        # Assert
        assert row["approach"] == ApproachType.AIRB.value
        assert row["lgd"] == pytest.approx(_LGD_PR_SENIOR[regime], abs=1e-12)
        assert row["irb_lgd_branch_reason"] == "supervisory_subtype"

    @pytest.mark.parametrize(("regime", "revenue"), _NON_SME_OBLIGORS, ids=_NON_SME_IDS)
    @pytest.mark.parametrize("permission_map", _NON_SME_FIRB_ONLY_MAPS)
    def test_firb_only_map_keeps_it_on_sa_unnamed(
        self, regime: str, revenue: float | None, permission_map: str
    ) -> None:
        """No A-IRB permission, so the rule-set A-IRB LGD opens nothing: the rung keeps the
        row on SA, as before P1.348, and no A-IRB route was lost (no CLS017). Opening the
        rung here too (SA -> F-IRB at Art. 161(1)(e)) was measured and not adopted."""
        # Arrange / Act
        row, errors = _classify(*_mar_non_sme_args(regime, permission_map, revenue=revenue))

        # Assert
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize(
        ("regime", "revenue", "landed"),
        [
            ("crr", _LARGE_REVENUE, ApproachType.AIRB),
            ("b31", _LARGE_REVENUE, ApproachType.SA),
            ("b31", None, ApproachType.SA),
        ],
        ids=["crr_gbp500m", "b31_gbp500m", "b31_null_revenue"],
    )
    @pytest.mark.parametrize("permission_map", ["model_airb_firb", "orgwide_full_irb"])
    def test_art_147a_blocked_obligor_keeps_the_sa_route_unnamed(
        self,
        regime: str,
        revenue: float | None,
        landed: ApproachType,
        permission_map: str,
    ) -> None:
        """PS1/26 Art. 147A(1)(e) takes A-IRB from a large corporate (GBP 500m, or a null
        turnover, CLS008) whatever its LGD, so the rung is not passed and the F-IRB
        permission beside it does not move the row either. CRR has no such restriction."""
        # Arrange / Act
        row, errors = _classify(*_mar_non_sme_args(regime, permission_map, revenue=revenue))

        # Assert
        assert row["approach"] == landed.value
        assert _demotions(errors) == []

    @pytest.mark.parametrize(("regime", "revenue"), _NON_SME_OBLIGORS, ids=_NON_SME_IDS)
    @pytest.mark.parametrize("permission_map", _NON_SME_AIRB_MAPS)
    def test_defaulted_obligor_keeps_the_sa_route_and_is_named(
        self, regime: str, revenue: float | None, permission_map: str
    ) -> None:
        """Art. 160(3): a defaulted obligor's PD is 100%, not the derived one, so the rule
        supplies no LGD and the row owes an own LGD-in-default (Art. 181(1)(h))."""
        # Arrange / Act
        row, errors = _classify(
            *_mar_non_sme_args(regime, permission_map, revenue=revenue, defaulted=True)
        )

        # Assert
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]

    @pytest.mark.parametrize(("regime", "revenue"), _NON_SME_OBLIGORS, ids=_NON_SME_IDS)
    @pytest.mark.parametrize("permission_map", _NON_SME_AIRB_MAPS)
    def test_firm_pd_row_keeps_the_sa_route_and_is_named(
        self, regime: str, revenue: float | None, permission_map: str
    ) -> None:
        """A firm PD is no evidence of the Art. 160(2)(a) method, so the rule supplies no
        LGD: the rung keeps the row on SA — on the org-wide map too, whose A-IRB rung has
        no LGD term and would otherwise take it at the supervisory LGD."""
        # Arrange / Act
        row, errors = _classify(
            *_mar_non_sme_args(regime, permission_map, revenue=revenue, internal_pd=_PD)
        )

        # Assert
        assert row["approach"] == ApproachType.SA.value
        assert _demotions(errors) == [ApproachType.SA.value]
