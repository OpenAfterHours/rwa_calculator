"""Unit tests for Basel 3.1 Art. 147A approach restrictions.

Tests cover:
- IRBPermissions.full_irb_b31() factory method (permission-level restrictions)
- Classifier-level B31 restrictions:
  - Sovereign/quasi-sovereign → SA only
  - Institution → F-IRB only
  - IPRE/HVCRE → Slotting only
  - FSE corporate → F-IRB only (no A-IRB)
  - Large corporate (>GBP 440m) → F-IRB only (no A-IRB)
- CalculationConfig.basel_3_1() uses full_irb_b31() permissions

References:
- PRA PS1/26 Art. 147A
"""

from __future__ import annotations

import dataclasses
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.bundles import (
    ClassifiedExposuresBundle,
    ResolvedHierarchyBundle,
)
from rwa_calc.contracts.config import CalculationConfig, IRBPermissions
from rwa_calc.domain.enums import ApproachType, ExposureClass, PermissionMode
from rwa_calc.engine.classify import ExposureClassifier
from tests.fixtures.resolved_bundle import make_counterparty_lookup, make_resolved_bundle

# =============================================================================
# Helpers
# =============================================================================

_TEST_MODEL_ID = "TEST_MODEL"


def _full_model_permissions(model_id: str = _TEST_MODEL_ID) -> pl.LazyFrame:
    """Model permissions granting all IRB approaches for all exposure classes."""
    rows = []
    for ec in ExposureClass:
        for approach in ["advanced_irb", "foundation_irb", "slotting"]:
            rows.append({"model_id": model_id, "exposure_class": ec.value, "approach": approach})
    return pl.DataFrame(rows).lazy()


def _make_counterparty(
    ref: str = "CP001",
    entity_type: str = "corporate",
    annual_revenue: float | None = 100_000_000.0,
    total_assets: float | None = 500_000_000.0,
    apply_fi_scalar: bool = False,
    is_financial_sector_entity: bool | None = None,
    country_code: str = "GB",
) -> pl.LazyFrame:
    """Create a single-row counterparty LazyFrame."""
    data: dict = {
        "counterparty_reference": [ref],
        "counterparty_name": [f"Test {ref}"],
        "entity_type": [entity_type],
        "country_code": [country_code],
        "annual_revenue": [annual_revenue],
        "total_assets": [total_assets],
        "default_status": [False],
        "sector_code": ["MANU"],
        "apply_fi_scalar": [apply_fi_scalar],
        "is_managed_as_retail": [False],
    }
    if is_financial_sector_entity is not None:
        data["is_financial_sector_entity"] = [is_financial_sector_entity]
    return pl.DataFrame(data).lazy()


def _make_exposure(
    ref: str = "EXP001",
    cp_ref: str = "CP001",
    lgd: float | None = 0.45,
    internal_pd: float | None = 0.005,
) -> pl.LazyFrame:
    """Create a single-row exposure LazyFrame with IRB-ready fields."""
    return pl.DataFrame(
        {
            "exposure_reference": [ref],
            "exposure_type": ["loan"],
            "product_type": ["TERM_LOAN"],
            "book_code": ["CORP"],
            "counterparty_reference": [cp_ref],
            "value_date": [date(2023, 1, 1)],
            "maturity_date": [date(2028, 1, 1)],
            "currency": ["GBP"],
            "drawn_amount": [5_000_000.0],
            "undrawn_amount": [0.0],
            "nominal_amount": [0.0],
            "lgd": [lgd],
            "seniority": ["senior"],
            "exposure_has_parent": [False],
            "root_facility_reference": [None],
            "facility_hierarchy_depth": [1],
            "counterparty_has_parent": [False],
            "parent_counterparty_reference": [None],
            "ultimate_parent_reference": [None],
            "counterparty_hierarchy_depth": [1],
            "lending_group_reference": [None],
            "lending_group_total_exposure": [0.0],
            "internal_pd": [internal_pd],
            "model_id": [_TEST_MODEL_ID],
        }
    ).lazy()


def _make_bundle(
    exposures: pl.LazyFrame,
    counterparties: pl.LazyFrame,
    specialised_lending: pl.LazyFrame | None = None,
    model_permissions: pl.LazyFrame | None = None,
) -> ResolvedHierarchyBundle:
    """Create a ResolvedHierarchyBundle for testing."""
    enriched_cp = counterparties.with_columns(
        [
            pl.lit(False).alias("counterparty_has_parent"),
            pl.lit(None).cast(pl.String).alias("parent_counterparty_reference"),
            pl.lit(None).cast(pl.String).alias("ultimate_parent_reference"),
            pl.lit(0).cast(pl.Int32).alias("counterparty_hierarchy_depth"),
            pl.lit(None).cast(pl.Int8).alias("cqs"),
        ]
    )

    exp_schema = exposures.collect_schema()
    if "residential_collateral_value" not in exp_schema.names():
        exposures = exposures.with_columns(
            pl.lit(0.0).alias("residential_collateral_value"),
        )
    if "exposure_for_retail_threshold" not in exp_schema.names():
        exposures = exposures.with_columns(
            (
                pl.col("drawn_amount")
                + pl.col("nominal_amount")
                - pl.col("residential_collateral_value")
            ).alias("exposure_for_retail_threshold"),
        )
    if "lending_group_adjusted_exposure" not in exp_schema.names():
        exposures = exposures.with_columns(
            pl.col("lending_group_total_exposure").alias("lending_group_adjusted_exposure"),
        )

    return make_resolved_bundle(
        exposures=exposures,
        counterparty_lookup=make_counterparty_lookup(
            counterparties=enriched_cp,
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
            rating_inheritance=pl.LazyFrame(
                schema={
                    "counterparty_reference": pl.String,
                    "internal_pd": pl.Float64,
                    "internal_model_id": pl.String,
                    "external_cqs": pl.Int8,
                    "cqs": pl.Int8,
                    "pd": pl.Float64,
                }
            ),
        ),
        collateral=pl.LazyFrame(),
        guarantees=pl.LazyFrame(),
        provisions=pl.LazyFrame(),
        specialised_lending=specialised_lending,
        model_permissions=model_permissions,
        lending_group_totals=pl.LazyFrame(
            schema={
                "lending_group_reference": pl.String,
                "total_drawn": pl.Float64,
                "total_nominal": pl.Float64,
                "total_exposure": pl.Float64,
                "adjusted_exposure": pl.Float64,
                "total_residential_coverage": pl.Float64,
                "exposure_count": pl.UInt32,
            }
        ),
    )


def _classify(
    entity_type: str = "corporate",
    annual_revenue: float | None = 100_000_000.0,
    is_financial_sector_entity: bool | None = None,
    lgd: float | None = 0.45,
    internal_pd: float | None = 0.005,
    specialised_lending: pl.LazyFrame | None = None,
    framework: str = "b31",
    country_code: str = "GB",
    total_assets: float | None = 500_000_000.0,
) -> pl.DataFrame:
    """Classify a single exposure and return collected results."""
    result = _classify_bundle(
        entity_type=entity_type,
        annual_revenue=annual_revenue,
        is_financial_sector_entity=is_financial_sector_entity,
        lgd=lgd,
        internal_pd=internal_pd,
        specialised_lending=specialised_lending,
        framework=framework,
        country_code=country_code,
        total_assets=total_assets,
    )
    collected = result.all_exposures.collect()
    assert isinstance(collected, pl.DataFrame)
    return collected


def _classify_bundle(
    entity_type: str = "corporate",
    annual_revenue: float | None = 100_000_000.0,
    is_financial_sector_entity: bool | None = None,
    lgd: float | None = 0.45,
    internal_pd: float | None = 0.005,
    specialised_lending: pl.LazyFrame | None = None,
    framework: str = "b31",
    country_code: str = "GB",
    total_assets: float | None = 500_000_000.0,
) -> ClassifiedExposuresBundle:
    """Classify a single exposure and return the classifier's output bundle."""
    cp = _make_counterparty(
        entity_type=entity_type,
        annual_revenue=annual_revenue,
        total_assets=total_assets,
        is_financial_sector_entity=is_financial_sector_entity,
        country_code=country_code,
    )
    exp = _make_exposure(lgd=lgd, internal_pd=internal_pd)
    bundle = _make_bundle(
        exp,
        cp,
        specialised_lending=specialised_lending,
        model_permissions=_full_model_permissions(),
    )

    if framework == "b31":
        config = CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 30),
            permission_mode=PermissionMode.IRB,
        )
    else:
        config = CalculationConfig.crr(
            reporting_date=date(2024, 12, 31),
            permission_mode=PermissionMode.IRB,
        )

    return ExposureClassifier().classify(bundle, config)


def _make_sl_table(sl_type: str, is_hvcre: bool = False) -> pl.LazyFrame:
    """Create a specialised lending table for the counterparty."""
    return pl.DataFrame(
        {
            "counterparty_reference": ["CP001"],
            "sl_type": [sl_type],
            "slotting_category": ["good"],
            "is_hvcre": [is_hvcre],
        }
    ).lazy()


# =============================================================================
# IRBPermissions.full_irb_b31() Tests
# =============================================================================


class TestFullIRBB31Permissions:
    """Tests for IRBPermissions.full_irb_b31() factory method."""

    def test_sovereign_sa_only(self) -> None:
        """Art. 147A(1)(a): Sovereigns must use SA only under B31."""
        perms = IRBPermissions.full_irb_b31()
        assert perms.get_permitted_approaches(ExposureClass.CENTRAL_GOVT_CENTRAL_BANK) == {
            ApproachType.SA
        }

    def test_pse_sa_only(self) -> None:
        """Art. 147A(1)(a)/Art. 147(3): PSE quasi-sovereigns must use SA only."""
        perms = IRBPermissions.full_irb_b31()
        assert perms.get_permitted_approaches(ExposureClass.PSE) == {ApproachType.SA}

    def test_mdb_sa_only(self) -> None:
        """Art. 147A(1)(a)/Art. 147(3): MDB quasi-sovereigns must use SA only."""
        perms = IRBPermissions.full_irb_b31()
        assert perms.get_permitted_approaches(ExposureClass.MDB) == {ApproachType.SA}

    def test_rgla_sa_only(self) -> None:
        """Art. 147A(1)(a)/Art. 147(3): RGLA quasi-sovereigns must use SA only."""
        perms = IRBPermissions.full_irb_b31()
        assert perms.get_permitted_approaches(ExposureClass.RGLA) == {ApproachType.SA}

    def test_institution_firb_only(self) -> None:
        """Art. 147A(1)(b): Institutions must use F-IRB only (no A-IRB)."""
        perms = IRBPermissions.full_irb_b31()
        permitted = perms.get_permitted_approaches(ExposureClass.INSTITUTION)
        assert ApproachType.SA in permitted
        assert ApproachType.FIRB in permitted
        assert ApproachType.AIRB not in permitted

    def test_corporate_allows_airb(self) -> None:
        """Art. 147A(1)(f): General corporates may use A-IRB with permission."""
        perms = IRBPermissions.full_irb_b31()
        permitted = perms.get_permitted_approaches(ExposureClass.CORPORATE)
        assert ApproachType.AIRB in permitted
        assert ApproachType.FIRB in permitted

    def test_corporate_sme_allows_airb(self) -> None:
        """Corporate SMEs may use A-IRB with permission."""
        perms = IRBPermissions.full_irb_b31()
        permitted = perms.get_permitted_approaches(ExposureClass.CORPORATE_SME)
        assert ApproachType.AIRB in permitted
        assert ApproachType.FIRB in permitted

    def test_retail_unchanged(self) -> None:
        """Art. 147A(3): Retail classes retain A-IRB option."""
        perms = IRBPermissions.full_irb_b31()
        for ec in [
            ExposureClass.RETAIL_MORTGAGE,
            ExposureClass.RETAIL_QRRE,
            ExposureClass.RETAIL_OTHER,
        ]:
            permitted = perms.get_permitted_approaches(ec)
            assert ApproachType.SA in permitted
            assert ApproachType.AIRB in permitted
            assert ApproachType.FIRB not in permitted

    def test_specialised_lending_all_approaches(self) -> None:
        """SL retains all approaches (IPRE/HVCRE slotting enforced at classifier)."""
        perms = IRBPermissions.full_irb_b31()
        permitted = perms.get_permitted_approaches(ExposureClass.SPECIALISED_LENDING)
        assert ApproachType.SA in permitted
        assert ApproachType.SLOTTING in permitted
        assert ApproachType.FIRB in permitted
        assert ApproachType.AIRB in permitted

    def test_equity_sa_only(self) -> None:
        """Art. 147A: Equity must use SA only under B31."""
        perms = IRBPermissions.full_irb_b31()
        assert perms.get_permitted_approaches(ExposureClass.EQUITY) == {ApproachType.SA}

    def test_covered_bond_sa_only(self) -> None:
        """Covered bonds remain SA only under B31."""
        perms = IRBPermissions.full_irb_b31()
        assert perms.get_permitted_approaches(ExposureClass.COVERED_BOND) == {ApproachType.SA}


# =============================================================================
# CalculationConfig Integration Tests
# =============================================================================


class TestB31ConfigUsesB31Permissions:
    """Test that CalculationConfig.basel_3_1() uses full_irb_b31() permissions."""

    def test_b31_irb_config_uses_b31_permissions(self) -> None:
        """B31 IRB config should use full_irb_b31(), not full_irb()."""
        config = CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 30),
            permission_mode=PermissionMode.IRB,
        )
        # Institution should be FIRB only (B31), not AIRB+FIRB (CRR)
        assert config.irb_permissions is not None
        assert not config.irb_permissions.is_permitted(ExposureClass.INSTITUTION, ApproachType.AIRB)
        assert config.irb_permissions.is_permitted(ExposureClass.INSTITUTION, ApproachType.FIRB)

    def test_crr_irb_config_uses_full_irb(self) -> None:
        """CRR IRB config should use full_irb() with AIRB for institutions."""
        config = CalculationConfig.crr(
            reporting_date=date(2024, 12, 31),
            permission_mode=PermissionMode.IRB,
        )
        # Institution should have AIRB under CRR
        assert config.irb_permissions is not None
        assert config.irb_permissions.is_permitted(ExposureClass.INSTITUTION, ApproachType.AIRB)

    def test_b31_sa_config_uses_sa_only(self) -> None:
        """B31 SA-only config should use sa_only() — no IRB."""
        config = CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 30),
            permission_mode=PermissionMode.STANDARDISED,
        )
        # No IRB for any class
        assert config.irb_permissions is not None
        assert not config.irb_permissions.is_permitted(ExposureClass.CORPORATE, ApproachType.FIRB)

    def test_b31_sovereign_forced_sa(self) -> None:
        """B31 IRB config blocks IRB for sovereigns."""
        config = CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 30),
            permission_mode=PermissionMode.IRB,
        )
        assert config.irb_permissions is not None
        assert not config.irb_permissions.is_permitted(
            ExposureClass.CENTRAL_GOVT_CENTRAL_BANK, ApproachType.FIRB
        )
        assert not config.irb_permissions.is_permitted(
            ExposureClass.CENTRAL_GOVT_CENTRAL_BANK, ApproachType.AIRB
        )


# =============================================================================
# Classifier-Level B31 Restriction Tests
# =============================================================================


class TestB31SovereignSAOnly:
    """Art. 147A(1)(a): Sovereign exposures must use SA only under B31."""

    def test_sovereign_gets_sa_under_b31(self) -> None:
        """Sovereign with internal PD still forced to SA under B31."""
        df = _classify(entity_type="sovereign")
        assert df["approach"][0] == ApproachType.SA.value

    def test_sovereign_gets_irb_under_crr(self) -> None:
        """Sovereign with internal PD gets AIRB under CRR."""
        df = _classify(entity_type="sovereign", framework="crr")
        assert df["approach"][0] == ApproachType.AIRB.value


class TestB31QuasiSovereignSAOnly:
    """Art. 147A(1)(a)/Art. 147(3): RGLAs/PSEs/MDBs forced to SA under B31.

    Art. 147(3)(a)-(f) assign central governments, central banks, regional
    governments, local authorities, public sector entities and MDBs to the
    quasi-sovereign exposure class (Art. 147(2)(a)) UNCONDITIONALLY; the 0%
    SA RW qualifier in Art. 147(3)(g) binds only the international-
    organisations limb. Art. 147A(1)(a) then makes the whole class SA-only.
    This drops the CRR-era "treated as institution" carve-out (Art.
    147(4)(b)), so the institution-typed variants rgla_institution /
    pse_institution are in scope here too, not routed to F-IRB.
    """

    def test_pse_sovereign_gets_sa_under_b31(self) -> None:
        """pse_sovereign with internal PD forced to SA under B31 (quasi-sovereign)."""
        df = _classify(entity_type="pse_sovereign")
        assert df["approach"][0] == ApproachType.SA.value

    def test_mdb_gets_sa_under_b31(self) -> None:
        """MDB with internal PD still forced to SA under B31."""
        df = _classify(entity_type="mdb")
        assert df["approach"][0] == ApproachType.SA.value

    def test_international_org_gets_sa_under_b31(self) -> None:
        """international_org with internal PD forced to SA under B31 (0% SA RW)."""
        df = _classify(entity_type="international_org")
        assert df["approach"][0] == ApproachType.SA.value

    def test_rgla_sovereign_gets_sa_under_b31(self) -> None:
        """rgla_sovereign with internal PD forced to SA under B31 (quasi-sovereign)."""
        df = _classify(entity_type="rgla_sovereign")
        assert df["approach"][0] == ApproachType.SA.value

    def test_rgla_institution_forced_to_sa_under_b31(self) -> None:
        """Art. 147A(1)(a)/147(3)(d): rgla_institution with internal PD forced to SA.

        Regional govts/local authorities treated as institutions are still
        assigned to the quasi-sovereign class unconditionally under Art.
        147(3)(d); the F-IRB-only Art. 147A(1)(b) institution carve-out does
        NOT apply here — this class is SA-only per Art. 147A(1)(a).
        """
        df = _classify(entity_type="rgla_institution")
        assert df["approach"][0] == ApproachType.SA.value

    def test_rgla_institution_airb_blocked_under_b31(self) -> None:
        """Art. 147A(1)(a): rgla_institution with PD + LGD still forced to SA."""
        df = _classify(entity_type="rgla_institution", lgd=0.35, internal_pd=0.01)
        assert df["approach"][0] == ApproachType.SA.value

    def test_rgla_institution_lgd_handled_like_rgla_sovereign_under_b31(self) -> None:
        """SA-routed rgla_institution keeps its LGD exactly as rgla_sovereign does.

        PS1/26 Art. 147(3)(c)-(d) put both in the central-government class
        (P1.303), so neither is an Art. 147A(1)(b) institution and neither has an
        F-IRB LGD-clearing trigger; Art. 147A(1)(a) makes both SA, where the LGD
        carrier moves no RWA. Before P1.303 the rgla_institution row carried the
        institutions IRB class and the institution A-IRB block cleared its LGD (this
        test then asserted None) — an artefact of the wrong class, not a rule.
        """
        institution = _classify(entity_type="rgla_institution")
        sovereign = _classify(entity_type="rgla_sovereign")
        assert (institution["lgd"][0], sovereign["lgd"][0]) == (0.45, 0.45)

    def test_pse_institution_forced_to_sa_under_b31(self) -> None:
        """Art. 147A(1)(a)/147(3)(e): pse_institution with internal PD forced to SA."""
        df = _classify(entity_type="pse_institution")
        assert df["approach"][0] == ApproachType.SA.value

    def test_pse_institution_airb_blocked_under_b31(self) -> None:
        """Art. 147A(1)(a): pse_institution with PD + LGD still forced to SA."""
        df = _classify(entity_type="pse_institution", lgd=0.35, internal_pd=0.01)
        assert df["approach"][0] == ApproachType.SA.value


class TestB31InstitutionFIRBOnly:
    """Art. 147A(1)(b): Institution exposures must use F-IRB only (no A-IRB)."""

    def test_institution_gets_firb_under_b31(self) -> None:
        """Institution with internal PD + LGD gets FIRB (not AIRB) under B31."""
        df = _classify(entity_type="institution")
        assert df["approach"][0] == ApproachType.FIRB.value

    def test_institution_gets_airb_under_crr(self) -> None:
        """Institution with internal PD + LGD gets AIRB under CRR."""
        df = _classify(entity_type="institution", framework="crr")
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_bank_gets_firb_under_b31(self) -> None:
        """Bank entity_type (maps to institution) gets FIRB under B31."""
        df = _classify(entity_type="bank")
        assert df["approach"][0] == ApproachType.FIRB.value

    def test_institution_lgd_cleared_under_b31(self) -> None:
        """Institution FIRB should have LGD cleared (uses supervisory LGD)."""
        df = _classify(entity_type="institution")
        assert df["lgd"][0] is None


class TestCRRRGLAPSEIRBRouting:
    """CRR Art. 147(3) / 147(4)(b): RGLA / PSE IRB eligibility.

    Under CRR there is no Art. 147A restriction, so RGLAs and PSEs are fully
    IRB-eligible via their IRB exposure class:
    - rgla_sovereign / pse_sovereign → CENTRAL_GOVT_CENTRAL_BANK (Art. 147(3))
    - rgla_institution / pse_institution → INSTITUTION (Art. 147(4)(b))
    """

    def test_rgla_institution_gets_airb_under_crr(self) -> None:
        """rgla_institution with PD + LGD gets AIRB under CRR (via INSTITUTION)."""
        df = _classify(entity_type="rgla_institution", framework="crr")
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_rgla_institution_gets_firb_under_crr_no_lgd(self) -> None:
        """rgla_institution with PD only (no modelled LGD) gets FIRB under CRR."""
        df = _classify(entity_type="rgla_institution", framework="crr", lgd=None)
        assert df["approach"][0] == ApproachType.FIRB.value

    def test_rgla_institution_uses_institution_irb_class_under_crr(self) -> None:
        """After IRB routing, exposure_class becomes INSTITUTION for IRB formulas."""
        df = _classify(entity_type="rgla_institution", framework="crr")
        assert df["exposure_class"][0] == ExposureClass.INSTITUTION.value
        assert df["exposure_class_sa"][0] == ExposureClass.RGLA.value
        assert df["exposure_class_irb"][0] == ExposureClass.INSTITUTION.value

    def test_rgla_sovereign_gets_airb_under_crr(self) -> None:
        """rgla_sovereign with PD + LGD gets AIRB under CRR (via CGCB)."""
        df = _classify(entity_type="rgla_sovereign", framework="crr")
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_rgla_sovereign_uses_cgcb_irb_class_under_crr(self) -> None:
        """After IRB routing, exposure_class becomes CGCB for sovereign-treated RGLA."""
        df = _classify(entity_type="rgla_sovereign", framework="crr")
        assert df["exposure_class"][0] == ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value

    def test_pse_institution_gets_airb_under_crr(self) -> None:
        """pse_institution with PD + LGD gets AIRB under CRR (via INSTITUTION)."""
        df = _classify(entity_type="pse_institution", framework="crr")
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_pse_sovereign_gets_airb_under_crr(self) -> None:
        """pse_sovereign with PD + LGD gets AIRB under CRR (via CGCB)."""
        df = _classify(entity_type="pse_sovereign", framework="crr")
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_rgla_institution_no_pd_falls_to_sa_under_crr(self) -> None:
        """Without an internal rating, rgla_institution falls to SA even under CRR."""
        df = _classify(entity_type="rgla_institution", framework="crr", internal_pd=None)
        assert df["approach"][0] == ApproachType.SA.value

    def test_sa_routed_rgla_institution_keeps_rgla_sa_class(self) -> None:
        """SA-routed rgla_institution keeps exposure_class = RGLA (Art. 115 table)."""
        df = _classify(entity_type="rgla_institution", framework="crr", internal_pd=None)
        assert df["approach"][0] == ApproachType.SA.value
        assert df["exposure_class"][0] == ExposureClass.RGLA.value


class TestB31IPREHVCRESlottingOnly:
    """Art. 147A(1)(c): IPRE/HVCRE must use slotting only under B31."""

    def test_ipre_forced_to_slotting_under_b31(self) -> None:
        """IPRE specialised lending forced to slotting under B31."""
        sl_table = _make_sl_table("ipre")
        df = _classify(
            entity_type="specialised_lending",
            specialised_lending=sl_table,
        )
        assert df["approach"][0] == ApproachType.SLOTTING.value

    def test_hvcre_forced_to_slotting_under_b31(self) -> None:
        """HVCRE specialised lending forced to slotting under B31."""
        sl_table = _make_sl_table("hvcre", is_hvcre=True)
        df = _classify(
            entity_type="specialised_lending",
            specialised_lending=sl_table,
        )
        assert df["approach"][0] == ApproachType.SLOTTING.value

    def test_project_finance_can_use_airb_under_b31(self) -> None:
        """PF specialised lending can still use AIRB under B31."""
        sl_table = _make_sl_table("project_finance")
        df = _classify(
            entity_type="specialised_lending",
            specialised_lending=sl_table,
        )
        # PF with internal PD + LGD should get AIRB (not slotting-forced)
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_object_finance_can_use_airb_under_b31(self) -> None:
        """OF specialised lending can still use AIRB under B31."""
        sl_table = _make_sl_table("object_finance")
        df = _classify(
            entity_type="specialised_lending",
            specialised_lending=sl_table,
        )
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_ipre_gets_airb_under_crr(self) -> None:
        """IPRE gets AIRB under CRR (no slotting-only restriction)."""
        sl_table = _make_sl_table("ipre")
        df = _classify(
            entity_type="specialised_lending",
            specialised_lending=sl_table,
            framework="crr",
        )
        assert df["approach"][0] == ApproachType.AIRB.value


def _sl_model_permissions(rows: list[tuple[str, str | None]]) -> pl.LazyFrame:
    """(approach, ppu_reason) permission rows for the specialised-lending class."""
    return pl.DataFrame(
        {
            "model_id": [_TEST_MODEL_ID] * len(rows),
            "exposure_class": [ExposureClass.SPECIALISED_LENDING.value] * len(rows),
            "approach": [r[0] for r in rows],
            "ppu_reason": [r[1] for r in rows],
        },
        schema_overrides={"ppu_reason": pl.String},
    ).lazy()


def _classify_ipre(
    *,
    permission_mode: PermissionMode = PermissionMode.STANDARDISED,
    irb_permissions: IRBPermissions | None = None,
    model_permissions: pl.LazyFrame | None = None,
    sl_type: str = "ipre",
    framework: str = "b31",
) -> str:
    """Classify one IPRE / HVCRE exposure under the given permissions; return its approach."""
    bundle = _make_bundle(
        _make_exposure(lgd=0.45, internal_pd=0.005),
        _make_counterparty(entity_type="specialised_lending"),
        specialised_lending=_make_sl_table(sl_type, is_hvcre=sl_type == "hvcre"),
        model_permissions=model_permissions,
    )
    if framework == "b31":
        config = CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 30), permission_mode=permission_mode
        )
    else:
        config = CalculationConfig.crr(
            reporting_date=date(2026, 6, 30), permission_mode=permission_mode
        )
    if irb_permissions is not None:
        config = dataclasses.replace(config, irb_permissions=irb_permissions)
    df = ExposureClassifier().classify(bundle, config).all_exposures.collect()
    assert isinstance(df, pl.DataFrame)
    return df["approach"][0]


class TestB31IPREHVCRESlottingNeedsIRBPermission:
    """Art. 147A(1)(c) slots IPRE / HVCRE only for a firm permitted to use IRB.

    PS1/26 Art. 107(1): institutions "shall apply either the Standardised
    Approach ... or, if permitted by the PRA in accordance with ... Article
    143, the IRB Approach"; Art. 147A(1)(c): "(i) the Standardised Approach
    for exposures where permission has been granted under Article 148 or
    Article 150; or (ii) the Slotting Approach for all other IPRE exposures
    and HVCRE exposures". The forced slotting used to fire with no permission
    at all and over an Art. 150 standardised permission row (review IV-02 /
    RG-01). The tests above keep the permissioned (IRB mode, full model
    permissions) case on slotting.
    """

    @pytest.mark.parametrize("sl_type", ["ipre", "hvcre"])
    def test_sa_only_firm_keeps_sa(self, sl_type: str) -> None:
        """Default B31 factory (PermissionMode.STANDARDISED): no IRB permission -> SA."""
        assert _classify_ipre(sl_type=sl_type) == ApproachType.SA.value

    def test_orgwide_slotting_permission_forces_slotting(self) -> None:
        approach = _classify_ipre(irb_permissions=IRBPermissions.full_irb_b31())

        assert approach == ApproachType.SLOTTING.value

    def test_orgwide_permission_without_sl_class_keeps_sa(self) -> None:
        """An org-wide grant that does not cover the SL class is no SL permission."""
        corporate_only = IRBPermissions(
            permissions={ExposureClass.CORPORATE: {ApproachType.SA, ApproachType.FIRB}}
        )

        assert _classify_ipre(irb_permissions=corporate_only) == ApproachType.SA.value

    @pytest.mark.parametrize(
        "approach",
        [ApproachType.SLOTTING.value, ApproachType.FIRB.value, ApproachType.AIRB.value],
    )
    def test_any_sl_model_permission_forces_slotting(self, approach: str) -> None:
        """An F-IRB / A-IRB / slotting SL row covers IPRE, which (c)(ii) slots."""
        model_permissions = _sl_model_permissions([(approach, None)])

        result = _classify_ipre(
            permission_mode=PermissionMode.IRB, model_permissions=model_permissions
        )

        assert result == ApproachType.SLOTTING.value

    @pytest.mark.parametrize("ppu_reason", ["art_150_1_a", "art_148_rollout"])
    def test_art_148_150_standardised_row_keeps_sa(self, ppu_reason: str) -> None:
        """Art. 147A(1)(c)(i): a standardised permission row beats the slotting row."""
        model_permissions = _sl_model_permissions(
            [(ApproachType.SLOTTING.value, None), (ApproachType.SA.value, ppu_reason)]
        )

        result = _classify_ipre(
            permission_mode=PermissionMode.IRB, model_permissions=model_permissions
        )

        assert result == ApproachType.SA.value

    def test_irb_mode_without_model_permissions_keeps_sa(self) -> None:
        assert _classify_ipre(permission_mode=PermissionMode.IRB) == ApproachType.SA.value

    def test_crr_sa_only_firm_keeps_sa(self) -> None:
        """CRR control: no forced slotting at all (Feature off), SA as before."""
        assert _classify_ipre(framework="crr") == ApproachType.SA.value


class TestB31FSEFIRBOnly:
    """Art. 147A(1)(e): FSE corporates must use F-IRB only (no A-IRB)."""

    def test_fse_corporate_gets_firb_under_b31(self) -> None:
        """FSE corporate with internal PD + LGD gets FIRB (not AIRB) under B31."""
        df = _classify(
            entity_type="corporate",
            is_financial_sector_entity=True,
        )
        assert df["approach"][0] == ApproachType.FIRB.value

    def test_fse_corporate_gets_airb_under_crr(self) -> None:
        """FSE corporate gets AIRB under CRR (no FSE restriction)."""
        df = _classify(
            entity_type="corporate",
            is_financial_sector_entity=True,
            framework="crr",
        )
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_non_fse_corporate_gets_airb_under_b31(self) -> None:
        """Non-FSE corporate with internal PD + LGD gets AIRB under B31."""
        df = _classify(
            entity_type="corporate",
            is_financial_sector_entity=False,
        )
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_fse_corporate_lgd_cleared_under_b31(self) -> None:
        """FSE corporate FIRB should have LGD cleared (supervisory LGD)."""
        df = _classify(
            entity_type="corporate",
            is_financial_sector_entity=True,
        )
        assert df["lgd"][0] is None

    def test_null_fse_treated_as_non_fse(self) -> None:
        """Null is_financial_sector_entity defaults to non-FSE (AIRB permitted)."""
        df = _classify(
            entity_type="corporate",
            is_financial_sector_entity=None,
        )
        assert df["approach"][0] == ApproachType.AIRB.value


class TestB31LargeCorporateFIRBOnly:
    """Art. 147(4C)(b)(ii) / 147A(1)(e)(ii): large corporates (>GBP 440m) are F-IRB only."""

    def test_large_corporate_gets_firb_under_b31(self) -> None:
        """Corporate with revenue > GBP 440m gets FIRB under B31."""
        df = _classify(
            entity_type="corporate",
            annual_revenue=500_000_000.0,  # GBP 500m > 440m threshold
        )
        assert df["approach"][0] == ApproachType.FIRB.value

    def test_large_corporate_gets_airb_under_crr(self) -> None:
        """Large corporate gets AIRB under CRR (no revenue restriction)."""
        df = _classify(
            entity_type="corporate",
            annual_revenue=500_000_000.0,
            framework="crr",
        )
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_below_threshold_gets_airb_under_b31(self) -> None:
        """Corporate at GBP 440m (at threshold) gets AIRB under B31."""
        df = _classify(
            entity_type="corporate",
            annual_revenue=440_000_000.0,  # Exactly at threshold — not above
        )
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_just_above_threshold_gets_firb_under_b31(self) -> None:
        """Corporate at GBP 440m + 1 gets FIRB under B31."""
        df = _classify(
            entity_type="corporate",
            annual_revenue=440_000_001.0,
        )
        assert df["approach"][0] == ApproachType.FIRB.value

    def test_large_corporate_lgd_cleared(self) -> None:
        """Large corporate FIRB should have LGD cleared."""
        df = _classify(
            entity_type="corporate",
            annual_revenue=500_000_000.0,
        )
        assert df["lgd"][0] is None

    def test_sme_corporate_gets_airb(self) -> None:
        """SME corporate (below threshold) gets AIRB under B31."""
        df = _classify(
            entity_type="corporate",
            annual_revenue=30_000_000.0,
        )
        assert df["approach"][0] == ApproachType.AIRB.value


class TestB31NoIRBDataFallback:
    """Test that exposures without IRB data still fall to SA gracefully."""

    def test_no_internal_pd_gets_sa(self) -> None:
        """Corporate without internal PD gets SA even under B31 IRB config."""
        df = _classify(
            entity_type="corporate",
            internal_pd=None,
        )
        assert df["approach"][0] == ApproachType.SA.value

    def test_fse_no_internal_pd_gets_sa(self) -> None:
        """FSE without internal PD gets SA (not FIRB)."""
        df = _classify(
            entity_type="corporate",
            is_financial_sector_entity=True,
            internal_pd=None,
        )
        assert df["approach"][0] == ApproachType.SA.value


class TestB31WithoutFSEColumn:
    """Test B31 restrictions work when is_financial_sector_entity column is absent."""

    def test_corporate_gets_airb_without_fse_column(self) -> None:
        """Without FSE column, corporate defaults to non-FSE treatment (AIRB ok)."""
        # Don't pass is_financial_sector_entity at all
        df = _classify(entity_type="corporate")
        assert df["approach"][0] == ApproachType.AIRB.value

    def test_large_corporate_still_restricted_without_fse_column(self) -> None:
        """Large corporate revenue check works even without FSE column."""
        df = _classify(
            entity_type="corporate",
            annual_revenue=500_000_000.0,
        )
        assert df["approach"][0] == ApproachType.FIRB.value


class TestB31FinancialLargeCorporatePopulation:
    """Who is in the PS1/26 Art. 147(2)(c)(ii) financial-and-large subclass (P1.321).

    PS1/26 Art. 147(4C): "Exposures to corporates shall be assigned to the
    financial corporates and large corporates exposure subclass ... if: (a) they do
    not fall within the specialised lending exposure subclass ...; and (b) the
    exposures are to: (i) financial sector entities; or (ii) 'large' corporates with
    annual revenue of more than GBP 440 million". Art. 147A(1)(e)(ii) then allows
    that subclass only "the Foundation IRB Approach for all other exposures within
    that exposure subclass", while Art. 147A(1)(d)(iii) leaves object, project and
    commodities finance open to the Advanced IRB Approach.

    Two population errors are pinned here:

    - ``company`` is the documented alias of ``corporate`` (both map to the
      corporate class), so a large ``company`` is in the subclass and is F-IRB only.
    - A row in the specialised-lending subclass (an SL table row, so
      ``exposure_class == specialised_lending``) is excluded by 4C(a) on BOTH limbs,
      so neither revenue nor the FSE flag may strip its A-IRB own LGD.

    The routing of a ``specialised_lending``-typed obligor with NO SL row is an open
    owner decision (classification_table.toml D2); it is pinned at its current
    behaviour so a change to it is a visible decision rather than a side effect.
    """

    def test_large_company_gets_firb_under_b31(self) -> None:
        """A GBP 600m-revenue ``company`` is F-IRB only, with its own LGD cleared."""
        df = _classify(entity_type="company", annual_revenue=600_000_000.0)

        assert (df["approach"][0], df["lgd"][0]) == (ApproachType.FIRB.value, None)

    def test_company_with_unknown_revenue_takes_the_conservative_firb_default(self) -> None:
        """Null revenue, assets above the SME balance-sheet limit: F-IRB plus CLS008."""
        result = _classify_bundle(entity_type="company", annual_revenue=None)
        df = result.all_exposures.collect()
        codes = {error.code for error in result.classification_errors}

        assert df["approach"][0] == ApproachType.FIRB.value
        assert "CLS008" in codes

    def test_company_with_unknown_turnover_and_small_assets_warns_cls015(self) -> None:
        """The Basel 3.1 SME-turnover-unknown warning covers the ``company`` alias too."""
        result = _classify_bundle(
            entity_type="company", annual_revenue=None, total_assets=10_000_000.0
        )
        codes = {error.code for error in result.classification_errors}

        assert "CLS015" in codes

    def test_large_corporate_project_finance_keeps_airb_and_its_own_lgd(self) -> None:
        """4C(a): an SL row is outside the subclass, however large its obligor."""
        df = _classify(
            entity_type="corporate",
            annual_revenue=600_000_000.0,
            specialised_lending=_make_sl_table("project_finance"),
        )

        assert (df["approach"][0], df["lgd"][0]) == (ApproachType.AIRB.value, 0.45)

    def test_fse_flagged_project_finance_keeps_airb_and_its_own_lgd(self) -> None:
        """4C(a) qualifies the (b)(i) FSE limb as well as the (b)(ii) revenue limb."""
        df = _classify(
            entity_type="corporate",
            is_financial_sector_entity=True,
            specialised_lending=_make_sl_table("project_finance"),
        )

        assert (df["approach"][0], df["lgd"][0]) == (ApproachType.AIRB.value, 0.45)

    def test_corporate_typed_sl_spv_with_unknown_revenue_raises_no_cls008(self) -> None:
        """CLS008 announces the conservative F-IRB default — an SL row never takes it."""
        result = _classify_bundle(
            entity_type="corporate",
            annual_revenue=None,
            specialised_lending=_make_sl_table("project_finance"),
        )
        codes = {error.code for error in result.classification_errors}

        assert "CLS008" not in codes

    def test_sl_typed_project_finance_with_unknown_revenue_keeps_airb(self) -> None:
        """Detector: listing ``specialised_lending`` in the corporate test must not
        pull an SL SPV's null revenue into the conservative F-IRB default."""
        df = _classify(
            entity_type="specialised_lending",
            annual_revenue=None,
            specialised_lending=_make_sl_table("project_finance"),
        )

        assert (df["approach"][0], df["lgd"][0]) == (ApproachType.AIRB.value, 0.45)

    def test_sl_typed_obligor_without_sl_row_keeps_its_current_routing(self) -> None:
        """Pin, not a verdict: the no-SL-row ``specialised_lending`` case is an open
        owner decision (classification_table.toml D2). Settling it is a separate,
        deliberate change — not a side effect of widening the corporate test."""
        df = _classify(entity_type="specialised_lending", annual_revenue=600_000_000.0)

        assert (df["approach"][0], df["lgd"][0]) == (ApproachType.AIRB.value, 0.45)

    @pytest.mark.parametrize("annual_revenue", [600_000_000.0, None])
    def test_large_or_unknown_company_keeps_airb_under_crr(
        self, annual_revenue: float | None
    ) -> None:
        """CRR Art. 147(2)(c) is one undivided corporates class: no size restriction."""
        result = _classify_bundle(
            entity_type="company", annual_revenue=annual_revenue, framework="crr"
        )
        df = result.all_exposures.collect()
        codes = {error.code for error in result.classification_errors}

        assert (df["approach"][0], df["lgd"][0]) == (ApproachType.AIRB.value, 0.45)
        assert "CLS008" not in codes
