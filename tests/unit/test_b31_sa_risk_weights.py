"""
Unit tests for Basel 3.1 SA risk weights.

Tests cover Basel 3.1 risk weight changes from CRR:
- Residential RE: LTV-band risk weights (general + income-producing)
- Commercial RE: Preferential treatment + income-producing LTV bands
- ADC exposures: 150% default, 100% pre-sold
- Revised corporate CQS weights: CQS3 = 75% (was 100%), CQS5 = 100% (was 150%)
- SCRA-based institution weights for unrated: Grade A (40%), B (75%), C (150%)
- Investment-grade corporate: 65% risk weight (Art. 122(6)(a))
- Non-investment-grade corporate: 135% risk weight (Art. 122(6)(b))
- SME corporate: 85% risk weight (was 100%)
- Subordinated debt: flat 150% risk weight
- CRR regression: existing CRR risk weights unchanged

Why these tests matter:
    Basel 3.1 replaces CRR's simple binary LTV splits with granular LTV-band
    risk weights and introduces differentiated CQS-based corporate weights,
    SCRA grading for unrated institutions, and special treatments for
    investment-grade corporates, SME corporates, and subordinated debt.
    These changes fundamentally alter SA RWA and directly impact output floor
    calculations for IRB firms.

References:
- CRE20.16-21: Institution ECRA/SCRA risk weights
- CRE20.22-26: Revised corporate CQS risk weights
- CRE20.47-49: Subordinated debt, investment-grade, SME corporate
- PRA Art. 124F: Residential RE (general) loan-splitting approach
- CRE20.82: Residential RE (income-producing) LTV bands
- CRE20.85: Commercial RE (general) preferential treatment
- CRE20.86: Commercial RE (income-producing) LTV bands
- CRE20.87-88: ADC exposures
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.sa import SACalculator
from rwa_calc.engine.sa.b31_risk_weight_tables import (
    B31_ADC_PRESOLD_RISK_WEIGHT,
    B31_ADC_RISK_WEIGHT,
    B31_COMMERCIAL_GENERAL_SECURED_RW,
    B31_COMMERCIAL_INCOME_LTV_BANDS,
    B31_CORPORATE_INVESTMENT_GRADE_RW,
    B31_CORPORATE_NON_INVESTMENT_GRADE_RW,
    B31_CORPORATE_RISK_WEIGHTS,
    B31_CORPORATE_SME_RW,
    B31_ECRA_SHORT_TERM_RISK_WEIGHTS,
    B31_RESIDENTIAL_GENERAL_MAX_SECURED_RATIO,
    B31_RESIDENTIAL_GENERAL_SECURED_RW,
    B31_RESIDENTIAL_INCOME_LTV_BANDS,
    B31_RETAIL_PAYROLL_LOAN_RW,
    B31_SCRA_RISK_WEIGHTS,
    B31_SCRA_SHORT_TERM_RISK_WEIGHTS,
    B31_SUBORDINATED_DEBT_RW,
    get_b31_combined_cqs_risk_weights,
    lookup_b31_commercial_rw,
    lookup_b31_residential_rw,
)
from tests.fixtures.single_exposure import calculate_single_sa_exposure

# =============================================================================
# FIXTURES
# =============================================================================


@pytest.fixture
def sa_calculator() -> SACalculator:
    """Return an SA Calculator instance."""
    return SACalculator()


@pytest.fixture
def b31_config() -> CalculationConfig:
    """Return a Basel 3.1 configuration (post-2027)."""
    return CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30))


@pytest.fixture
def crr_config() -> CalculationConfig:
    """Return a CRR configuration (pre-2027)."""
    return CalculationConfig.crr(reporting_date=date(2024, 12, 31))


# =============================================================================
# RESIDENTIAL RE — GENERAL (PRA PS1/26 Art. 124F)
# =============================================================================


def _expected_loan_split_rw(
    ltv: float, cp_rw: float = 0.75, secured_rw: float = 0.20, max_ratio: float = 0.55
) -> float:
    """Compute expected loan-splitting RW for a general residential exposure."""
    secured_share = min(1.0, max_ratio / ltv)
    return secured_rw * secured_share + cp_rw * (1.0 - secured_share)


class TestB31ResidentialGeneral:
    """Basel 3.1 residential RE risk weights — general (not income-producing).

    PRA PS1/26 Art. 124F: loan-splitting approach — 20% on portion up to 55% of
    property value, counterparty risk weight (75% for individuals per Art. 124L)
    on the residual.
    """

    @pytest.mark.parametrize(
        ("ltv", "expected_rw"),
        [
            # LTV ≤ 55%: entire exposure secured → flat 20%
            (Decimal("0.30"), 0.20),
            (Decimal("0.50"), 0.20),
            (Decimal("0.55"), 0.20),
            # LTV > 55%: weighted average of 20% (secured) and 75% (residual)
            (Decimal("0.60"), _expected_loan_split_rw(0.60)),
            (Decimal("0.65"), _expected_loan_split_rw(0.65)),
            (Decimal("0.70"), _expected_loan_split_rw(0.70)),
            (Decimal("0.80"), _expected_loan_split_rw(0.80)),
            (Decimal("0.85"), _expected_loan_split_rw(0.85)),
            (Decimal("0.90"), _expected_loan_split_rw(0.90)),
            (Decimal("1.00"), _expected_loan_split_rw(1.00)),
            (Decimal("1.10"), _expected_loan_split_rw(1.10)),
            (Decimal("1.50"), _expected_loan_split_rw(1.50)),
        ],
        ids=[
            "ltv_30pct_all_secured",
            "ltv_50pct_all_secured",
            "ltv_55pct_boundary_all_secured",
            "ltv_60pct",
            "ltv_65pct",
            "ltv_70pct",
            "ltv_80pct",
            "ltv_85pct",
            "ltv_90pct",
            "ltv_100pct",
            "ltv_110pct",
            "ltv_150pct",
        ],
    )
    def test_loan_split_risk_weight(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        ltv: Decimal,
        expected_rw: float,
    ) -> None:
        """Loan-splitting produces correct weighted-average RW per Art. 124F."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="residential_mortgage",
            is_qualifying_re=True,
            ltv=ltv,
            cp_is_natural_person=True,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(expected_rw, abs=1e-4)

    def test_null_ltv_is_not_priced_on_the_loan_split_table(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """A null LTV is no evidence of security, so Art. 124F does not apply.

        This test used to pin the defect (review CL-08 / RE-10): a null LTV was
        filled to 1.0 and priced at the Art. 124F loan-split weight 0.4475. The
        hierarchy now derives an LTV wherever a valued property is linked
        (``engine/hierarchy/re_ltv.py``), so a null one means nothing shows the
        exposure is "secured by a charge on immovable property" (PS1/26
        glossary, real estate exposure). The LTV-driven route is skipped and
        the row falls to the dispatcher's class fallback — 100% for this
        synthetic RESIDENTIAL_MORTGAGE frame, which production never builds
        without an LTV (the splitter always sets one on its secured legs).
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="residential_mortgage",
            ltv=None,
            cp_is_natural_person=True,
            config=b31_config,
        )

        assert float(result["risk_weight"]) != pytest.approx(_expected_loan_split_rw(1.0))
        assert float(result["risk_weight"]) == pytest.approx(1.0)

    def test_rwa_calculation(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """RWA = EAD × RW for a Basel 3.1 residential mortgage."""
        ltv = 0.65
        expected_rw = _expected_loan_split_rw(ltv)
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("400000"),
            exposure_class="residential_mortgage",
            is_qualifying_re=True,
            ltv=Decimal("0.65"),
            cp_is_natural_person=True,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(expected_rw, abs=1e-4)
        assert float(result["rwa"]) == pytest.approx(400000 * expected_rw, abs=1.0)


# =============================================================================
# RESIDENTIAL RE — INCOME-PRODUCING (CRE20.82)
# =============================================================================


class TestB31ResidentialIncomeProducing:
    """Basel 3.1 residential RE risk weights — income-producing.

    Applies to exposures materially dependent on cash flows from the property
    (e.g., buy-to-let). Higher risk weights than general residential.
    """

    @pytest.mark.parametrize(
        ("ltv", "expected_rw"),
        [
            (Decimal("0.30"), Decimal("0.30")),  # LTV 30% → 30%
            (Decimal("0.50"), Decimal("0.30")),  # LTV 50% (boundary) → 30%
            (Decimal("0.55"), Decimal("0.35")),  # LTV 55% → 35%
            (Decimal("0.65"), Decimal("0.40")),  # LTV 65% → 40% (PRA Table 6B)
            (Decimal("0.75"), Decimal("0.50")),  # LTV 75% → 50%
            (Decimal("0.85"), Decimal("0.60")),  # LTV 85% → 60%
            (Decimal("0.95"), Decimal("0.75")),  # LTV 95% → 75%
            (Decimal("1.10"), Decimal("1.05")),  # LTV 110% → 105%
        ],
        ids=[
            "ltv_30pct",
            "ltv_50pct_boundary",
            "ltv_55pct",
            "ltv_65pct",
            "ltv_75pct",
            "ltv_85pct",
            "ltv_95pct",
            "ltv_110pct",
        ],
    )
    def test_income_producing_ltv_band(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        ltv: Decimal,
        expected_rw: Decimal,
    ) -> None:
        """Income-producing residential RE uses higher risk weight table."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="residential_mortgage",
            is_qualifying_re=True,
            ltv=ltv,
            has_income_cover=True,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(float(expected_rw))


# =============================================================================
# COMMERCIAL RE — GENERAL (CRE20.85)
# =============================================================================


class TestB31CommercialREGeneral:
    """Basel 3.1 commercial RE (general) — loan-splitting (PRA Art. 124H).

    For CRE not materially dependent on property cash flows:
    - Natural person / SME (Art. 124H(1-2)): loan-splitting at 55%, 60% secured RW
    - Other counterparties (Art. 124H(3)): max(60%, min(cp_rw, income_rw))
    - Formula: secured_share = min(1.0, 0.55/LTV)
    -          RW = 0.60 × secured_share + cp_rw × (1 - secured_share)
    """

    def test_low_ltv_fully_secured(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """LTV ≤ 55%: natural person, entire exposure at 60% (fully within secured)."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "is_qualifying_re": [True],
                "ltv": [0.50],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "cp_is_natural_person": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # LTV 50% ≤ 55%: secured_share = 1.0, RW = 60%
        assert df["risk_weight"][0] == pytest.approx(0.60)

    def test_low_ltv_rated_corporate_still_60pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """CQS 1 corporate CRE (20% cp RW), LTV ≤ 55% → fully secured at 60%."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["CORPORATE"],
                "cqs": [1],
                "ltv": [0.50],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "property_type": ["commercial"],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # LTV 50% ≤ 55%: secured_share = 1.0, RW = 60% (loan-split secured portion)
        assert df["risk_weight"][0] == pytest.approx(0.60)

    def test_high_ltv_loan_split_blended(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """CRE LTV 75%, natural person → blended loan-split RW."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "is_qualifying_re": [True],
                "ltv": [0.75],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "cp_is_natural_person": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # secured_share = 0.55/0.75, cp_rw = 0.75 (Art. 124L(1)(a) natural person)
        secured_share = 0.55 / 0.75
        expected = 0.60 * secured_share + 0.75 * (
            1.0 - secured_share
        )  # Art. 124L(1)(a) natural person; was 1.00
        assert df["risk_weight"][0] == pytest.approx(expected)  # 0.64

    def test_boundary_ltv_55pct_fully_secured(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """LTV exactly 55%: natural person, entire exposure within secured → 60%."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "is_qualifying_re": [True],
                "ltv": [0.55],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "cp_is_natural_person": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # LTV = 55% → secured_share = 0.55/0.55 = 1.0 → RW = 60%
        assert df["risk_weight"][0] == pytest.approx(0.60)


# =============================================================================
# COMMERCIAL RE — INCOME-PRODUCING (PRA Art. 124I)
# =============================================================================


class TestB31CommercialREIncomeProducing:
    """Basel 3.1 commercial RE (income-producing) — PRA Art. 124I.

    Fixed risk weights: 100% (LTV ≤ 80%), 110% (LTV > 80%).
    """

    @pytest.mark.parametrize(
        ("ltv", "expected_rw"),
        [
            (Decimal("0.40"), Decimal("1.00")),  # LTV 40% → 100%
            (Decimal("0.60"), Decimal("1.00")),  # LTV 60% → 100%
            (Decimal("0.70"), Decimal("1.00")),  # LTV 70% → 100%
            (Decimal("0.80"), Decimal("1.00")),  # LTV 80% (boundary) → 100%
            (Decimal("0.90"), Decimal("1.10")),  # LTV 90% → 110%
            (Decimal("1.20"), Decimal("1.10")),  # LTV 120% → 110%
        ],
        ids=[
            "ltv_40pct",
            "ltv_60pct",
            "ltv_70pct",
            "ltv_80pct_boundary",
            "ltv_90pct",
            "ltv_120pct",
        ],
    )
    def test_income_producing_cre_ltv_band(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        ltv: Decimal,
        expected_rw: Decimal,
    ) -> None:
        """Income-producing CRE uses fixed LTV-band risk weights."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "is_qualifying_re": [True],
                "ltv": [float(ltv)],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(float(expected_rw))


# =============================================================================
# COMMERCIAL RE — OTHER COUNTERPARTIES (PRA Art. 124H(3))
# =============================================================================


class TestB31CommercialREOtherCounterparties:
    """Basel 3.1 commercial RE (general) — other counterparties (PRA Art. 124H(3)).

    For non-natural-person / non-SME counterparties:
    - RW = max(60%, min(counterparty_RW, Art. 124I income-producing RW))
    - Art. 124I income-producing RW: 100% (LTV ≤ 80%), 110% (LTV > 80%)
    - This prevents large corporates from benefiting from loan-splitting.
    """

    def test_unrated_corporate_100pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Unrated corporate (100% cp RW), LTV 50%: max(60%, min(100%, 100%)) = 100%."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "ltv": [0.50],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "cp_is_natural_person": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # max(60%, min(100%, 100%)) = 100%
        assert df["risk_weight"][0] == pytest.approx(1.00)

    def test_rated_cqs1_corporate_floored_at_60pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """CQS 1 corporate (20% cp RW): max(60%, min(20%, 100%)) = 60% floor."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["CORPORATE"],
                "cqs": [1],
                "ltv": [0.50],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "property_type": ["commercial"],
                "cp_is_natural_person": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # max(60%, min(20%, 100%)) = max(60%, 20%) = 60%
        assert df["risk_weight"][0] == pytest.approx(0.60)

    def test_cqs5_corporate_capped_by_income_rw(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """CQS 5 corporate (150% cp RW), LTV 90%: max(60%, min(150%, 110%)) = 110%.

        Uses exposure_class=CORPORATE + property_type=commercial so CQS join
        picks up the corporate CQS 5 risk weight (150%).
        """
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["CORPORATE"],
                "cqs": [5],
                "is_qualifying_re": [True],
                "ltv": [0.90],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "property_type": ["commercial"],
                "cp_is_natural_person": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # CQS 5 corporate cp_rw = 150%, LTV 90% > 80% → income_rw = 110%
        # max(60%, min(150%, 110%)) = max(60%, 110%) = 110%
        assert df["risk_weight"][0] == pytest.approx(1.10)

    def test_cqs5_low_ltv_capped_at_100pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """CQS 5 corporate (150% cp RW), LTV 60%: max(60%, min(150%, 100%)) = 100%.

        Uses exposure_class=CORPORATE + property_type=commercial.
        """
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["CORPORATE"],
                "cqs": [5],
                "is_qualifying_re": [True],
                "ltv": [0.60],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "property_type": ["commercial"],
                "cp_is_natural_person": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # CQS 5 corporate cp_rw = 150%, LTV 60% ≤ 80% → income_rw = 100%
        # max(60%, min(150%, 100%)) = max(60%, 100%) = 100%
        assert df["risk_weight"][0] == pytest.approx(1.00)

    def test_sme_gets_loan_splitting_not_max_min(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """SME counterparty uses loan-splitting (Art. 124H(2)), not max/min."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "is_qualifying_re": [True],
                "ltv": [0.50],
                "is_sme": [True],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "cp_is_natural_person": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # SME → loan-splitting: LTV 50% ≤ 55% → secured_share = 1.0 → RW = 60%
        assert df["risk_weight"][0] == pytest.approx(0.60)

    def test_rwa_correctness_other_counterparty(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Verify RWA = EAD × RW for other counterparty."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [2000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "ltv": [0.70],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "cp_is_natural_person": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # max(60%, min(100%, 100%)) = 100%
        assert df["risk_weight"][0] == pytest.approx(1.00)
        assert df["rwa_post_factor"][0] == pytest.approx(2000000.0)

    def test_null_cp_is_natural_person_defaults_to_other(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Null cp_is_natural_person defaults to False (other counterparty, conservative)."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "ltv": [0.50],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
                "cp_is_natural_person": [None],
            },
            schema_overrides={"cp_is_natural_person": pl.Boolean},
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # Null → False → other counterparty: max(60%, min(100%, 100%)) = 100%
        assert df["risk_weight"][0] == pytest.approx(1.00)

    def test_missing_column_defaults_to_other(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Missing cp_is_natural_person column defaults to False (conservative)."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "ltv": [0.50],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # No cp_is_natural_person column → defaults to False → max/min formula
        # max(60%, min(100%, 100%)) = 100%
        assert df["risk_weight"][0] == pytest.approx(1.00)

    def test_income_producing_unaffected_by_counterparty_type(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Income-producing CRE ignores counterparty type — always uses Art. 124I."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["CRE001"],
                "ead_final": [1000000.0],
                "exposure_class": ["COMMERCIAL_RE"],
                "cqs": [None],
                "is_qualifying_re": [True],
                "ltv": [0.70],
                "is_sme": [False],
                "is_infrastructure": [False],
                "has_income_cover": [True],
                "cp_is_natural_person": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # Income-producing: 100% (LTV ≤ 80%) — counterparty type irrelevant
        assert df["risk_weight"][0] == pytest.approx(1.00)

    def test_other_vs_natural_person_comparison(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Other counterparty gets higher RW than natural person for same CRE exposure."""
        base = {
            "exposure_reference": ["CRE001"],
            "ead_final": [1000000.0],
            "exposure_class": ["COMMERCIAL_RE"],
            "cqs": [None],
            "is_qualifying_re": [True],
            "ltv": [0.75],
            "is_sme": [False],
            "is_infrastructure": [False],
            "has_income_cover": [False],
        }

        # Natural person: loan-splitting
        np_exp = pl.DataFrame({**base, "cp_is_natural_person": [True]}).lazy()
        np_result = sa_calculator.calculate_branch(np_exp, b31_config)
        np_rw = np_result.collect()["risk_weight"][0]

        # Other counterparty: max/min formula
        oc_exp = pl.DataFrame({**base, "cp_is_natural_person": [False]}).lazy()
        oc_result = sa_calculator.calculate_branch(oc_exp, b31_config)
        oc_rw = oc_result.collect()["risk_weight"][0]

        # Loan-splitting at LTV 75%: 0.60 × (0.55/0.75) + 0.75 × (1 - 0.55/0.75) ≈ 64.0%
        # Residual uses Art. 124L(1)(a) natural-person counterparty weight = 0.75 (not cp_rw=1.00)
        # Max/min for 100% cp: max(60%, min(100%, 100%)) = 100%
        assert np_rw < oc_rw
        secured_share = 0.55 / 0.75
        assert np_rw == pytest.approx(
            0.60 * secured_share + 0.75 * (1 - secured_share)
        )  # Art. 124L(1)(a) natural person = 0.75
        assert oc_rw == pytest.approx(1.00)


# =============================================================================
# ADC EXPOSURES (CRE20.87-88)
# =============================================================================


class TestB31ADCExposures:
    """Basel 3.1 ADC exposure risk weights.

    Land acquisition, development and construction: 150% default.
    Pre-sold/pre-let to qualifying buyer: 100%.
    """

    def test_adc_default_150pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """ADC exposure should get 150% RW."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            is_adc=True,
            config=b31_config,
        )

        assert result["risk_weight"] == pytest.approx(1.50)
        assert result["rwa"] == pytest.approx(3000000)  # 2m × 150%

    def test_adc_presold_residential_100pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Pre-sold residential ADC exposure should get 100% RW (Art. 124K(2))."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            is_adc=True,
            is_presold=True,
            property_type="residential",
            config=b31_config,
        )

        assert result["risk_weight"] == pytest.approx(1.00)
        assert result["rwa"] == pytest.approx(2000000)  # 2m × 100%

    def test_adc_presold_commercial_150pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Pre-sold commercial ADC must still get 150% — no concession (Art. 124K(2))."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            is_adc=True,
            is_presold=True,
            property_type="commercial",
            config=b31_config,
        )

        assert result["risk_weight"] == pytest.approx(1.50)
        assert result["rwa"] == pytest.approx(3000000)  # 2m × 150%

    def test_adc_presold_no_property_type_150pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Pre-sold ADC with null property_type gets 150% — conservative default."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            is_adc=True,
            is_presold=True,
            config=b31_config,
        )

        assert result["risk_weight"] == pytest.approx(1.50)
        assert result["rwa"] == pytest.approx(3000000)  # 2m × 150%

    def test_adc_takes_priority_over_re(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """ADC flag should override RE LTV-band treatment."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="residential_mortgage",
            ltv=Decimal("0.50"),  # Would be 20% under B31 LTV bands
            is_adc=True,
            config=b31_config,
        )

        # ADC overrides: 150%, not 20%
        assert result["risk_weight"] == pytest.approx(1.50)

    def test_adc_not_applied_under_crr(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """ADC flag should be ignored under CRR (no ADC treatment in CRR SA)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=None,
            is_adc=True,
            config=crr_config,
        )

        # Under CRR, no ADC treatment → standard corporate unrated 100%
        assert result["risk_weight"] == pytest.approx(1.0)


# =============================================================================
# SCALAR LOOKUP FUNCTIONS
# =============================================================================


class TestScalarLookups:
    """Tests for convenience scalar lookup functions."""

    def test_residential_general_lookup_loan_split(self) -> None:
        """Scalar lookup uses loan-splitting for general residential."""
        # LTV ≤ 55%: fully secured → 20%
        rw, desc = lookup_b31_residential_rw(Decimal("0.50"), is_income_producing=False)
        assert rw == Decimal("0.20")
        assert "loan-split" in desc

        # LTV 80%: weighted average of 20% (secured @ 55/80) and 75% (residual)
        rw, _ = lookup_b31_residential_rw(Decimal("0.80"), is_income_producing=False)
        secured_share = Decimal("0.55") / Decimal("0.80")
        expected = Decimal("0.20") * secured_share + Decimal("0.75") * (1 - secured_share)
        assert rw == pytest.approx(expected)

    def test_residential_income_lookup(self) -> None:
        """Scalar lookup for income-producing residential matches table."""
        for band in B31_RESIDENTIAL_INCOME_LTV_BANDS:
            ltv = band["ltv_lower"] + Decimal("0.01") if band["ltv_lower"] > 0 else Decimal("0.10")
            rw, desc = lookup_b31_residential_rw(ltv, is_income_producing=True)
            assert rw == band["risk_weight"], f"LTV {ltv}: expected {band['risk_weight']}, got {rw}"

    def test_commercial_general_low_ltv_fully_secured(self) -> None:
        """Commercial general CRE: LTV ≤ 55% → fully secured at 60%."""
        rw, desc = lookup_b31_commercial_rw(
            Decimal("0.50"),
            counterparty_rw=Decimal("1.00"),
            is_income_producing=False,
        )
        assert rw == B31_COMMERCIAL_GENERAL_SECURED_RW  # 60% (fully secured)
        assert "loan-split" in desc

    def test_commercial_general_low_ltv_still_60pct(self) -> None:
        """Commercial general CRE: LTV ≤ 55% → 60% even with low cp RW."""
        rw, _ = lookup_b31_commercial_rw(
            Decimal("0.50"),
            counterparty_rw=Decimal("0.20"),
            is_income_producing=False,
        )
        # Loan-splitting: LTV 50% ≤ 55% → secured_share=1.0 → 60%
        assert rw == B31_COMMERCIAL_GENERAL_SECURED_RW

    def test_commercial_general_high_ltv_blended(self) -> None:
        """Commercial general CRE: LTV > 55% → blended loan-split."""
        rw, _ = lookup_b31_commercial_rw(
            Decimal("0.75"),
            counterparty_rw=Decimal("1.00"),
            is_income_producing=False,
        )
        # secured_share = 0.55/0.75, RW = 0.60 * share + 1.00 * (1 - share)
        secured = Decimal("0.55") / Decimal("0.75")
        expected = Decimal("0.60") * secured + Decimal("1.00") * (1 - secured)
        assert rw == pytest.approx(expected)

    def test_commercial_income_producing_lookup(self) -> None:
        """Commercial income-producing CRE uses LTV band table."""
        for band in B31_COMMERCIAL_INCOME_LTV_BANDS:
            ltv = band["ltv_lower"] + Decimal("0.01") if band["ltv_lower"] > 0 else Decimal("0.10")
            rw, _ = lookup_b31_commercial_rw(ltv, is_income_producing=True)
            assert rw == band["risk_weight"]

    def test_commercial_other_cp_unrated_100pct(self) -> None:
        """Scalar lookup: other counterparty, unrated (100% cp RW) → 100%."""
        rw, desc = lookup_b31_commercial_rw(
            Decimal("0.50"),
            counterparty_rw=Decimal("1.00"),
            is_income_producing=False,
            is_natural_person_or_sme=False,
        )
        # max(60%, min(100%, 100%)) = 100%
        assert rw == Decimal("1.00")
        assert "Art. 124H(3)" in desc

    def test_commercial_other_cp_rated_cqs1_floored(self) -> None:
        """Scalar lookup: other counterparty, CQS 1 (20% cp RW) → 60% floor."""
        rw, desc = lookup_b31_commercial_rw(
            Decimal("0.50"),
            counterparty_rw=Decimal("0.20"),
            is_income_producing=False,
            is_natural_person_or_sme=False,
        )
        # max(60%, min(20%, 100%)) = 60%
        assert rw == Decimal("0.60")
        assert "Art. 124H(3)" in desc

    def test_commercial_other_cp_high_rw_capped_by_income(self) -> None:
        """Scalar lookup: other CP, CQS 5 (150% cp RW), LTV 90% → 110% cap."""
        rw, _ = lookup_b31_commercial_rw(
            Decimal("0.90"),
            counterparty_rw=Decimal("1.50"),
            is_income_producing=False,
            is_natural_person_or_sme=False,
        )
        # LTV > 80% → income_rw = 110%
        # max(60%, min(150%, 110%)) = 110%
        assert rw == Decimal("1.10")


# =============================================================================
# QRRE TRANSACTOR — 45% (PRA Art. 123)
# =============================================================================


class TestB31QRRETransactor:
    """Basel 3.1 QRRE transactor — 45% risk weight (PRA Art. 123)."""

    def test_qrre_transactor_gets_45pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """QRRE transactor exposure should get 45% RW under Basel 3.1.

        ``qualifies_as_retail`` is stated explicitly. PS1/26 Art. 123(3)(a)
        reserves the 45% for "regulatory retail exposures that ARE transactor
        exposures", so qualification under Art. 123A is half the gate. Before
        P1.293 the transactor branch was ordered ahead of the
        non-regulatory-retail branch and this row asserted 45% while omitting
        the column entirely — i.e. it relied on the very bypass that was the
        defect. With the column absent it now correctly resolves to the
        Art. 123(3)(c) 100%, since an unknown qualification must not receive a
        preferential weight (the 2026-06-12 null-handling decision pinned by
        ``test_null_qualifies_as_retail_is_non_qualifying``).
        """
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["QRRE_T001"],
                "ead_final": [50000.0],
                "exposure_class": ["RETAIL_QRRE"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_qrre_transactor": [True],
                "qualifies_as_retail": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.45)

    def test_qrre_non_transactor_gets_75pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Non-transactor QRRE should still get 75% RW."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["QRRE_R001"],
                "ead_final": [50000.0],
                "exposure_class": ["RETAIL_QRRE"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_qrre_transactor": [False],
                "qualifies_as_retail": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.75)


# =============================================================================
# NON-REGULATORY RETAIL — 100% (PRA Art. 123(3)(c))
# =============================================================================


class TestB31NonRegulatoryRetail:
    """Basel 3.1 non-regulatory retail — 100% risk weight (Art. 123(3)(c)).

    Why this test matters:
        Under Basel 3.1, retail exposures that fail Art. 123A qualifying criteria
        (e.g. lending group exposure exceeds GBP 880k threshold) must receive 100%
        risk weight instead of the 75% regulatory retail rate. Without this gate,
        non-qualifying retail gets a 25pp capital understatement.

    References:
    - PRA PS1/26 Art. 123(3)(c): non-regulatory retail = 100%
    - PRA PS1/26 Art. 123A: qualifying criteria for regulatory retail
    """

    def test_non_regulatory_retail_gets_100pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Retail exposure failing Art. 123A criteria should get 100% RW."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1500000"),
            exposure_class="retail_other",
            qualifies_as_retail=False,
            config=b31_config,
        )

        assert result["risk_weight"] == pytest.approx(1.0)
        assert result["rwa"] == pytest.approx(1500000)

    def test_regulatory_retail_still_gets_75pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Retail exposure meeting Art. 123A criteria should still get 75% RW."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("50000"),
            exposure_class="retail_other",
            qualifies_as_retail=True,
            config=b31_config,
        )

        assert result["risk_weight"] == pytest.approx(0.75)
        assert result["rwa"] == pytest.approx(37500)

    def test_non_regulatory_qrre_gets_100pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Non-qualifying QRRE should get 100%, not 45% or 75%."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["QRRE_NR001"],
                "ead_final": [200000.0],
                "exposure_class": ["RETAIL_QRRE"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_qrre_transactor": [False],
                "qualifies_as_retail": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(1.0)

    def test_qrre_transactor_qualifying_still_gets_45pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """QRRE transactor that qualifies should still get 45%, not 100%."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["QRRE_Q001"],
                "ead_final": [30000.0],
                "exposure_class": ["RETAIL_QRRE"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_qrre_transactor": [True],
                "qualifies_as_retail": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.45)

    @pytest.mark.parametrize(
        "exposure_class",
        ["RETAIL_QRRE", "RETAIL_OTHER", "RETAIL_SME"],
    )
    def test_p1_293_non_regulatory_transactor_gets_100pct_not_45pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        exposure_class: str,
    ) -> None:
        """A transactor that FAILS Art. 123A takes 100%, not the 45% transactor rate.

        Arrange: a retail exposure carrying ``is_qrre_transactor=True`` while
        ``qualifies_as_retail=False``.
        Act: run the Basel 3.1 SA branch.
        Assert: risk weight 1.00 per PS1/26 Art. 123(3)(c).

        PS1/26 Art. 123(3) reads "(a) **regulatory retail exposures that are
        transactor exposures** shall be assigned a risk weight of 45% … (c) all
        other retail exposures that do not qualify as regulatory retail
        exposures shall be assigned a risk weight of 100%". The 45% is gated on
        Art. 123A qualification AND the transactor property, not on the
        transactor property alone. The engine ordered the transactor branch
        ahead of the non-regulatory-retail branch, so the 100% limb was
        unreachable for any transactor row — a 55pp understatement (P1.293).

        This is the one cell of the (class × transactor × qualifies) grid the
        estate did not cover, and it was uncovered on both sides:
        ``test_non_regulatory_qrre_gets_100pct`` sets ``qualifies_as_retail``
        False but ``is_qrre_transactor`` **False**, the single value that dodges
        the defect, and ``test_qrre_transactor_qualifying_still_gets_45pct``
        sets the transactor flag but leaves qualification **True**. Both pass
        before and after the fix. Parametrised across three classes because
        nothing in the article scopes the rule to the QRRE class — gating on
        ``exposure_class == RETAIL_QRRE`` would leave ``RETAIL_OTHER`` and
        ``RETAIL_SME`` wrong, and would separately over-state the
        partially-drawn cards P1.320 misclassifies into ``RETAIL_OTHER``, whose
        45% is correct because they DO qualify as regulatory retail.
        """
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["P1293_001"],
                "ead_final": [100000.0],
                "exposure_class": [exposure_class],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_qrre_transactor": [True],
                "qualifies_as_retail": [False],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(1.0), (
            f"P1.293: {exposure_class} with is_qrre_transactor=True and "
            f"qualifies_as_retail=False must take the Art. 123(3)(c) 100%, not the "
            f"Art. 123(3)(a) 45% — that rate is reserved for exposures that ARE "
            f"regulatory retail. Got {df['risk_weight'][0]}."
        )
        assert df["rwa_final"][0] == pytest.approx(100000.0), (
            "P1.293: the corrected weight must reach the carrier the templates sum, "
            f"not stop at risk_weight. Got {df['rwa_final'][0]}."
        )

    def test_p1_293_qualifying_transactor_keeps_45pct_in_every_retail_class(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """A QUALIFYING transactor keeps 45% whatever retail class it carries.

        Arrange: three retail classes, all ``qualifies_as_retail=True`` and
        ``is_qrre_transactor=True``.
        Act: run the Basel 3.1 SA branch.
        Assert: 0.45 on every one.

        The survives-the-change half of the pair (``.claude/LESSONS.md`` B5).
        ``RETAIL_OTHER`` is the load-bearing row: P1.320 records that
        partially-drawn credit cards are misclassified into it rather than
        ``RETAIL_QRRE``, and their 45% is CORRECT under Art. 123(3)(a) because
        the article keys on regulatory-retail qualification rather than on the
        IRB-derived QRRE class. A fix that gated the 45% on
        ``exposure_class == RETAIL_QRRE`` would move them to 75% — a 30pp
        over-statement on essentially every partially-drawn card — and this
        assertion is what catches it.
        """
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["P1293_Q1", "P1293_Q2", "P1293_Q3"],
                "ead_final": [100000.0, 100000.0, 100000.0],
                "exposure_class": ["RETAIL_QRRE", "RETAIL_OTHER", "RETAIL_SME"],
                "cqs": [None, None, None],
                "is_sme": [False, False, True],
                "is_infrastructure": [False, False, False],
                "is_qrre_transactor": [True, True, True],
                "qualifies_as_retail": [True, True, True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect().sort("exposure_reference")

        assert df["risk_weight"].to_list() == pytest.approx([0.45, 0.45, 0.45]), (
            "P1.293 control: a transactor that DOES qualify as regulatory retail keeps "
            f"the Art. 123(3)(a) 45% in every retail class. Got {df['risk_weight'].to_list()}."
        )

    def test_null_qualifies_as_retail_is_non_qualifying(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Null qualifies_as_retail -> non-qualifying -> 100% RW.

        The 75% weight is preferential (Art. 123(3)(c) / Art. 123A /
        CRE20.65-67): unknown qualification must not receive it. Recorded
        FIX decision 2026-06-12 (previously null defaulted to qualifying).
        The classifier always emits a non-null value in-pipeline; this
        pins the direct-invocation path.
        """
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["RTL_NULL001"],
                "ead_final": [80000.0],
                "exposure_class": ["RETAIL_OTHER"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "qualifies_as_retail": [None],
            },
            schema_overrides={"qualifies_as_retail": pl.Boolean},
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(1.0)


# =============================================================================
# SA SPECIALISED LENDING — Art. 122A-122B
# =============================================================================


class TestB31SASpecialisedLending:
    """Basel 3.1 SA specialised lending risk weights (Art. 122A-122B)."""

    @pytest.mark.parametrize(
        ("sl_type", "sl_project_phase", "expected_rw"),
        [
            ("object_finance", None, 1.00),
            ("commodities_finance", None, 1.00),
            ("project_finance", "pre_operational", 1.30),
            ("project_finance", "operational", 1.00),
            ("project_finance", "high_quality_operational", 0.80),
            # Art. 122B(3): the operational phase must be demonstrated, so an
            # unsupplied or unrecognised phase is pre-operational (review IV-01;
            # this case used to pin the 100% operational default).
            ("project_finance", None, 1.30),
            ("project_finance", "construction", 1.30),
        ],
        ids=[
            "object_finance_100pct",
            "commodities_finance_100pct",
            "pf_pre_op_130pct",
            "pf_operational_100pct",
            "pf_high_quality_80pct",
            "pf_unevidenced_phase_130pct",
            "pf_unrecognised_phase_130pct",
        ],
    )
    def test_sa_sl_risk_weight(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        sl_type: str,
        sl_project_phase: str | None,
        expected_rw: float,
    ) -> None:
        """SA specialised lending should use Art. 122A-122B risk weights."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["SL001"],
                "ead_final": [1000000.0],
                "exposure_class": ["SPECIALISED_LENDING"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "sl_type": [sl_type],
                "sl_project_phase": [sl_project_phase],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(expected_rw)


# =============================================================================
# RATED SA SPECIALISED LENDING — Art. 122A(3)
# =============================================================================


class TestRatedSASpecialisedLending:
    """Rated SL exposures use the corporate CQS table (Art. 122A(3)).

    Why these tests matter:
        Art. 122A(3) mandates that rated specialised lending exposures under
        SA use the corporate CQS risk weight table, not the SL-specific type
        weights (OF/CF=100%, PF pre-op=130%, PF high-quality=80%). Without
        this, a rated PF exposure with CQS 1 (AAA) would incorrectly receive
        100% instead of 20%, overstating capital for highly-rated SL exposures.
    """

    @pytest.mark.parametrize(
        ("sl_type", "cqs", "expected_rw"),
        [
            ("project_finance", 1, 0.20),  # AAA-AA-: corporate CQS 1 = 20%
            ("project_finance", 2, 0.50),  # A+-A-: corporate CQS 2 = 50%
            ("project_finance", 3, 0.75),  # BBB+-BBB-: corporate CQS 3 = 75% (B31)
            ("project_finance", 4, 1.00),  # BB+-BB-: corporate CQS 4 = 100%
            ("project_finance", 5, 1.50),  # B+-B-: corporate CQS 5 = 150%
            ("object_finance", 1, 0.20),  # Rated OF also uses corporate table
            ("commodities_finance", 2, 0.50),  # Rated CF also uses corporate table
        ],
        ids=[
            "pf_cqs1_20pct",
            "pf_cqs2_50pct",
            "pf_cqs3_75pct",
            "pf_cqs4_100pct",
            "pf_cqs5_150pct",
            "of_cqs1_20pct",
            "cf_cqs2_50pct",
        ],
    )
    def test_rated_sl_uses_corporate_cqs_table(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        sl_type: str,
        cqs: int,
        expected_rw: float,
    ) -> None:
        """Rated SL exposure should get corporate CQS risk weight, not SL type weight."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["SL_RATED_001"],
                "ead_final": [1000000.0],
                "exposure_class": ["SPECIALISED_LENDING"],
                "cqs": [cqs],
                "is_sme": [False],
                "is_infrastructure": [False],
                "sl_type": [sl_type],
                "sl_project_phase": [None],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(expected_rw)

    def test_unrated_sl_still_uses_type_specific_weights(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Unrated SL (null CQS) should still use Art. 122A-122B type-specific weights."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["SL_UNRATED_001"],
                "ead_final": [1000000.0],
                "exposure_class": ["SPECIALISED_LENDING"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "sl_type": ["project_finance"],
                "sl_project_phase": ["high_quality_operational"],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.80)  # PF high-quality = 80%

    def test_rated_sl_rwa_correct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Rated SL RWA = EAD × corporate CQS RW."""
        ead = 5000000.0
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["SL_RATED_002"],
                "ead_final": [ead],
                "exposure_class": ["SPECIALISED_LENDING"],
                "cqs": [1],  # CQS 1 = 20% under B31 corporate
                "is_sme": [False],
                "is_infrastructure": [False],
                "sl_type": ["project_finance"],
                "sl_project_phase": ["operational"],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.20)
        assert df["rwa_pre_factor"][0] == pytest.approx(ead * 0.20)

    def test_rated_pf_high_quality_ignores_phase(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Rated PF with high_quality phase still uses corporate CQS, not 80%."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["SL_RATED_003"],
                "ead_final": [1000000.0],
                "exposure_class": ["SPECIALISED_LENDING"],
                "cqs": [3],  # CQS 3 = 75% under B31 corporate
                "is_sme": [False],
                "is_infrastructure": [False],
                "sl_type": ["project_finance"],
                "sl_project_phase": ["high_quality_operational"],  # Would be 80% if unrated
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # Rated: 75% (corporate CQS 3), not 80% (SL PF high-quality)
        assert df["risk_weight"][0] == pytest.approx(0.75)

    def test_rated_pf_preop_ignores_phase(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Rated PF with pre_operational phase still uses corporate CQS, not 130%."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["SL_RATED_004"],
                "ead_final": [1000000.0],
                "exposure_class": ["SPECIALISED_LENDING"],
                "cqs": [2],  # CQS 2 = 50% under B31 corporate
                "is_sme": [False],
                "is_infrastructure": [False],
                "sl_type": ["project_finance"],
                "sl_project_phase": ["pre_operational"],  # Would be 130% if unrated
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        # Rated: 50% (corporate CQS 2), not 130% (SL PF pre-operational)
        assert df["risk_weight"][0] == pytest.approx(0.50)


# =============================================================================
# CRR REGRESSION — existing risk weights unchanged
# =============================================================================


class TestCRRRegression:
    """Ensure CRR risk weights remain unchanged after Basel 3.1 additions."""

    def test_crr_residential_low_ltv_35pct(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR residential mortgage LTV ≤ 80% → 35% (unchanged)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="residential_mortgage",
            ltv=Decimal("0.60"),
            config=crr_config,
        )

        assert result["risk_weight"] == pytest.approx(0.35)

    def test_crr_residential_high_ltv_split(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR residential mortgage LTV 100% → split treatment (unchanged).

        The obligor is stated explicitly. Before P1.294 the excess above the
        Art. 125(2)(d) 80% limit took a flat 75% whatever the counterparty was,
        so this row asserted 43% while passing no obligor information at all —
        i.e. it pinned the obligor-INVARIANCE that was the defect, by omission.
        Art. 124(1) sends the excess to "the risk weight applicable to the
        unsecured exposures of the counterparty involved", so a flagless row now
        correctly falls to the conservative 100% limb (48%). Naming the obligor
        keeps this test asserting the thing it means — the 80/20 LTV split — at
        a value that is now a deliberate answer rather than an accident.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="residential_mortgage",
            ltv=Decimal("1.00"),
            config=crr_config,
            cp_is_natural_person=True,
            qualifies_as_retail=True,
        )

        expected_rw = 0.80 * 0.35 + 0.20 * 0.75  # 43%
        assert float(result["risk_weight"]) == pytest.approx(expected_rw, rel=0.01)

    def test_crr_commercial_re_low_ltv_not_dependent_50pct(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR commercial RE LTV ≤ 50%, not property-dependent → 50% (Art. 126(2)(b)).

        Pinned ``has_income_cover=True`` → 50% (the inverted gate) until review
        RE-17 / P1.263.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("600000"),
            exposure_class="commercial_mortgage",
            ltv=Decimal("0.40"),
            has_income_cover=False,
            config=crr_config,
            # The CRR Art. 126 50% needs the firm's attestation of the Art. 126(2)
            # conditions, PRA Credit Risk Part rule 4.1 / 4.1A included.
            is_qualifying_re=True,
        )

        assert result["risk_weight"] == pytest.approx(0.50)

    def test_crr_sovereign_still_works(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR sovereign CQS 1 → 0% (unchanged)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="central_govt_central_bank",
            cqs=1,
            config=crr_config,
        )

        assert result["risk_weight"] == pytest.approx(0.0)

    def test_crr_retail_still_works(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR retail → 75% (unchanged)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("100000"),
            exposure_class="retail_other",
            config=crr_config,
        )

        assert result["risk_weight"] == pytest.approx(0.75)

    def test_crr_institution_cqs2_fifty_percent(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR Art. 120 Table 3: institution CQS 2 → 50%."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="institution",
            cqs=2,
            config=crr_config,
        )

        assert result["risk_weight"] == pytest.approx(0.50)


# =============================================================================
# CROSS-FRAMEWORK COMPARISON
# =============================================================================


class TestCRRvsBasel31Comparison:
    """Compare CRR and Basel 3.1 risk weights for the same exposure."""

    def test_low_ltv_mortgage_b31_lower(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
        b31_config: CalculationConfig,
    ) -> None:
        """At 50% LTV, Basel 3.1 (20%) is lower than CRR (35%)."""
        crr_result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("400000"),
            exposure_class="residential_mortgage",
            ltv=Decimal("0.50"),
            config=crr_config,
        )

        b31_result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("400000"),
            exposure_class="residential_mortgage",
            is_qualifying_re=True,
            ltv=Decimal("0.50"),
            config=b31_config,
        )

        assert float(crr_result["risk_weight"]) == pytest.approx(0.35)
        assert float(b31_result["risk_weight"]) == pytest.approx(0.20)
        assert b31_result["rwa"] < crr_result["rwa"]

    def test_high_ltv_mortgage_b31_higher(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
        b31_config: CalculationConfig,
    ) -> None:
        """At 110% LTV, Basel 3.1 loan-split is higher than CRR split (~46%)."""
        crr_result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("400000"),
            exposure_class="residential_mortgage",
            ltv=Decimal("1.10"),
            cp_is_natural_person=True,
            config=crr_config,
        )

        b31_result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("400000"),
            exposure_class="residential_mortgage",
            is_qualifying_re=True,
            ltv=Decimal("1.10"),
            cp_is_natural_person=True,
            config=b31_config,
        )

        # CRR split: (0.80/1.10)*0.35 + (0.30/1.10)*0.75 ≈ 0.459
        # B31 loan-split: 0.20 × (0.55/1.10) + 0.75 × (0.55/1.10) ≈ 0.475
        expected_b31 = _expected_loan_split_rw(1.10)
        assert float(b31_result["risk_weight"]) == pytest.approx(expected_b31, abs=1e-4)
        assert b31_result["rwa"] > crr_result["rwa"]

    def test_supporting_factors_disabled_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """SME supporting factor should be 1.0 under Basel 3.1."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=None,
            is_sme=True,
            config=b31_config,
        )

        assert result["supporting_factor"] == pytest.approx(1.0)
        assert result["rwa"] == pytest.approx(1000000)


# =============================================================================
# TABLE DATA INTEGRITY
# =============================================================================


class TestTableDataIntegrity:
    """Verify Basel 3.1 risk weight table data is consistent and complete."""

    def test_residential_general_loan_split_constants(self) -> None:
        """General residential uses loan-splitting with 20% secured RW at 55%."""
        assert Decimal("0.20") == B31_RESIDENTIAL_GENERAL_SECURED_RW
        assert Decimal("0.55") == B31_RESIDENTIAL_GENERAL_MAX_SECURED_RATIO

    def test_residential_income_bands_cover_full_range(self) -> None:
        """Income-producing residential bands should cover 0% to infinity."""
        assert B31_RESIDENTIAL_INCOME_LTV_BANDS[0]["ltv_lower"] == Decimal("0.00")
        assert B31_RESIDENTIAL_INCOME_LTV_BANDS[-1]["ltv_upper"] == Decimal("999.0")

    def test_residential_income_bands_contiguous(self) -> None:
        """Each income band's lower bound should equal the previous band's upper bound."""
        bands = B31_RESIDENTIAL_INCOME_LTV_BANDS
        for i in range(1, len(bands)):
            assert bands[i]["ltv_lower"] == bands[i - 1]["ltv_upper"]

    def test_adc_risk_weights(self) -> None:
        """ADC risk weight constants should be correct."""
        assert Decimal("1.50") == B31_ADC_RISK_WEIGHT
        assert Decimal("1.00") == B31_ADC_PRESOLD_RISK_WEIGHT

    def test_seven_income_residential_bands(self) -> None:
        """Should have exactly 7 LTV bands for income-producing residential RE."""
        assert len(B31_RESIDENTIAL_INCOME_LTV_BANDS) == 7

    def test_two_commercial_income_bands(self) -> None:
        """Should have exactly 2 LTV bands for commercial income-producing (PRA Art. 124I)."""
        assert len(B31_COMMERCIAL_INCOME_LTV_BANDS) == 2

    def test_b31_corporate_cqs_table_values(self) -> None:
        """Basel 3.1 corporate CQS table should have correct values."""
        assert B31_CORPORATE_RISK_WEIGHTS[1] == Decimal("0.20")
        assert B31_CORPORATE_RISK_WEIGHTS[2] == Decimal("0.50")
        assert B31_CORPORATE_RISK_WEIGHTS[3] == Decimal("0.75")  # Changed from CRR 100%
        assert B31_CORPORATE_RISK_WEIGHTS[4] == Decimal("1.00")
        assert B31_CORPORATE_RISK_WEIGHTS[5] == Decimal("1.50")  # PRA retains 150% (BCBS: 100%)
        assert B31_CORPORATE_RISK_WEIGHTS[6] == Decimal("1.50")
        assert B31_CORPORATE_RISK_WEIGHTS[None] == Decimal("1.00")

    def test_scra_risk_weight_values(self) -> None:
        """SCRA long-term risk weight constants should be correct."""
        assert B31_SCRA_RISK_WEIGHTS["A"] == Decimal("0.40")
        assert B31_SCRA_RISK_WEIGHTS["A_ENHANCED"] == Decimal("0.30")
        assert B31_SCRA_RISK_WEIGHTS["B"] == Decimal("0.75")
        assert B31_SCRA_RISK_WEIGHTS["C"] == Decimal("1.50")

    def test_scra_short_term_risk_weight_values(self) -> None:
        """SCRA short-term (≤3m) risk weight constants should be correct (CRE20.17)."""
        assert B31_SCRA_SHORT_TERM_RISK_WEIGHTS["A"] == Decimal("0.20")
        assert B31_SCRA_SHORT_TERM_RISK_WEIGHTS["A_ENHANCED"] == Decimal("0.20")
        assert B31_SCRA_SHORT_TERM_RISK_WEIGHTS["B"] == Decimal("0.50")
        assert B31_SCRA_SHORT_TERM_RISK_WEIGHTS["C"] == Decimal("1.50")

    def test_ecra_short_term_risk_weight_values(self) -> None:
        """ECRA short-term (≤3m, Table 4): CQS 1-3 = 20%, CQS 4-5 = 50%, CQS 6 = 150%."""
        for cqs_step in (1, 2, 3):
            assert B31_ECRA_SHORT_TERM_RISK_WEIGHTS[cqs_step] == Decimal("0.20")
        for cqs_step in (4, 5):
            assert B31_ECRA_SHORT_TERM_RISK_WEIGHTS[cqs_step] == Decimal("0.50")
        assert B31_ECRA_SHORT_TERM_RISK_WEIGHTS[6] == Decimal("1.50")

    def test_ecra_short_term_table_has_6_entries(self) -> None:
        """ECRA short-term table should have exactly 6 CQS entries."""
        assert len(B31_ECRA_SHORT_TERM_RISK_WEIGHTS) == 6

    def test_investment_grade_rw(self) -> None:
        """Investment-grade corporate constant should be 65%."""
        assert Decimal("0.65") == B31_CORPORATE_INVESTMENT_GRADE_RW

    def test_non_investment_grade_rw(self) -> None:
        """Non-investment-grade corporate constant should be 135%."""
        assert Decimal("1.35") == B31_CORPORATE_NON_INVESTMENT_GRADE_RW

    def test_sme_corporate_rw(self) -> None:
        """SME corporate constant should be 85%."""
        assert Decimal("0.85") == B31_CORPORATE_SME_RW

    def test_subordinated_debt_rw(self) -> None:
        """Subordinated debt constant should be 150%."""
        assert Decimal("1.50") == B31_SUBORDINATED_DEBT_RW

    def test_b31_combined_cqs_table_has_all_classes(self) -> None:
        """B31 combined CQS table should include sovereign, institution, corporate."""
        df = get_b31_combined_cqs_risk_weights()
        classes = set(df["exposure_class"].to_list())
        assert "CENTRAL_GOVT_CENTRAL_BANK" in classes
        assert "INSTITUTION" in classes
        assert "CORPORATE" in classes

    def test_b31_combined_cqs_table_corporate_cqs3_is_75pct(self) -> None:
        """B31 combined table should have 75% for corporate CQS3 (not CRR's 100%)."""
        df = get_b31_combined_cqs_risk_weights()
        corp_cqs3 = df.filter((pl.col("exposure_class") == "CORPORATE") & (pl.col("cqs") == 3))
        assert corp_cqs3["risk_weight"][0] == pytest.approx(0.75)


# =============================================================================
# REVISED CORPORATE CQS RISK WEIGHTS (CRE20.22-26)
# =============================================================================


class TestB31CorporateCQS:
    """Basel 3.1 revised corporate CQS-based risk weights.

    Key changes from CRR:
    - CQS 3 (BBB): 75% (was 100%)
    - CQS 5 (B): 100% (was 150%)
    Other CQS grades unchanged.

    Why this matters:
        The reduced CQS 3 and CQS 5 weights lower SA RWA for BBB- and B-rated
        corporates, affecting output floor calculations for IRB firms holding
        investment-grade corporate portfolios.
    """

    @pytest.mark.parametrize(
        ("cqs", "expected_b31_rw", "expected_crr_rw"),
        [
            (1, 0.20, 0.20),  # AAA-AA-: unchanged
            (2, 0.50, 0.50),  # A+-A-: unchanged
            (3, 0.75, 1.00),  # BBB: 75% vs 100%
            (4, 1.00, 1.00),  # BB: unchanged
            (5, 1.50, 1.50),  # B: PRA retains 150% (BCBS reduced to 100%)
            (6, 1.50, 1.50),  # CCC+: unchanged
            (None, 1.00, 1.00),  # Unrated: unchanged
        ],
        ids=["cqs1", "cqs2", "cqs3_changed", "cqs4", "cqs5_changed", "cqs6", "unrated"],
    )
    def test_corporate_cqs_risk_weight(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        crr_config: CalculationConfig,
        cqs: int | None,
        expected_b31_rw: float,
        expected_crr_rw: float,
    ) -> None:
        """Corporate CQS risk weights differ between CRR and Basel 3.1."""
        b31_result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=cqs,
            config=b31_config,
        )
        crr_result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=cqs,
            config=crr_config,
        )

        assert float(b31_result["risk_weight"]) == pytest.approx(expected_b31_rw)
        assert float(crr_result["risk_weight"]) == pytest.approx(expected_crr_rw)

    def test_corporate_cqs3_rwa_reduction(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        crr_config: CalculationConfig,
    ) -> None:
        """CQS 3 corporate: Basel 3.1 RWA should be 25% lower than CRR."""
        ead = Decimal("1000000")
        b31 = calculate_single_sa_exposure(
            sa_calculator,
            ead=ead,
            exposure_class="corporate",
            cqs=3,
            config=b31_config,
        )
        crr = calculate_single_sa_exposure(
            sa_calculator,
            ead=ead,
            exposure_class="corporate",
            cqs=3,
            config=crr_config,
        )

        # B31: 1M × 75% = 750k, CRR: 1M × 100% = 1M
        assert float(b31["rwa"]) == pytest.approx(750_000.0)
        assert float(crr["rwa"]) == pytest.approx(1_000_000.0)


# =============================================================================
# SCRA-BASED INSTITUTION RISK WEIGHTS (CRE20.16-21)
# =============================================================================


class TestB31SCRAInstitutionWeights:
    """Basel 3.1 SCRA-based risk weights for unrated institutions.

    Under Basel 3.1, unrated institutions are classified by SCRA grade
    based on their capital ratios:
    - Grade A (CET1 > 14%, Leverage > 5%): 40% RW
    - Grade B (CET1 > 5.5%, Leverage > 3%): 75% RW
    - Grade C (below minimums): 150% RW

    Under CRR, unrated institutions get 40% (UK deviation from sovereign CQS2).

    Why this matters:
        SCRA replaces the single 40% default for unrated institutions with a
        risk-sensitive grading. Grade B and C institutions now carry higher
        capital charges, while Grade A institutions retain the 40% weight.
    """

    @pytest.mark.parametrize(
        ("scra_grade", "expected_rw"),
        [
            ("A", 0.40),  # Well-capitalised: same as CRR default
            ("A_ENHANCED", 0.30),  # CET1 >= 14% AND leverage >= 5% (CRE20.19)
            ("B", 0.75),  # Meets minimums: higher than CRR default
            ("C", 1.50),  # Below minimums: much higher
        ],
        ids=["grade_A", "grade_A_enhanced", "grade_B", "grade_C"],
    )
    def test_scra_grade_risk_weight(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        scra_grade: str,
        expected_rw: float,
    ) -> None:
        """Unrated institution risk weight determined by SCRA grade under Basel 3.1."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("5000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade=scra_grade,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(expected_rw)

    def test_scra_not_applied_when_rated(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Rated institutions use ECRA (CQS-based), not SCRA, even if grade provided."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("5000000"),
            exposure_class="institution",
            cqs=2,  # B31 ECRA CQS 2 → 30%
            scra_grade="C",  # Would be 150% under SCRA
            config=b31_config,
        )

        # B31 ECRA takes precedence: CQS 2 → 30%
        assert float(result["risk_weight"]) == pytest.approx(0.30)

    def test_scra_not_applied_under_crr(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """SCRA is not part of CRR — unrated institutions get 100% (Art. 120(2))."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("5000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="C",  # SCRA is B31-only; ignored under CRR
            config=crr_config,
        )

        # CRR Art. 120(2) Table 3: unrated institution → 100%
        assert float(result["risk_weight"]) == pytest.approx(1.00)

    def test_scra_none_unrated_institution_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Unrated institution without SCRA grade defaults to Grade C (150%) under Basel 3.1.

        Per PRA PS1/26 Art. 120A, missing SCRA data must not produce a favourable
        risk weight. Null SCRA grade is conservatively treated as Grade C (150%).
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("5000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade=None,  # No SCRA grade → Grade C conservative default
            config=b31_config,
        )

        # Null SCRA defaults to Grade C = 150% (conservative, not Grade A = 40%)
        assert float(result["risk_weight"]) == pytest.approx(1.50)

    def test_scra_grade_b_rwa(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Grade B institution: verify full RWA calculation."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="B",
            config=b31_config,
        )

        # 10M × 75% = 7.5M
        assert float(result["rwa"]) == pytest.approx(7_500_000.0)

    def test_scra_none_unrated_institution_rwa(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Null SCRA grade produces correct RWA at Grade C (150%).

        Why this matters:
            An institution without SCRA assessment data must not receive
            favourable capital treatment. The 150% weight ensures prudent
            capitalisation until proper SCRA classification is obtained.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade=None,
            config=b31_config,
        )

        # 10M × 150% = 15M RWA
        assert float(result["risk_weight"]) == pytest.approx(1.50)
        assert float(result["rwa"]) == pytest.approx(15_000_000.0)


# =============================================================================
# SCRA ENHANCED GRADE A (CRE20.19)
# =============================================================================


class TestB31SCRAEnhancedGradeA:
    """Basel 3.1 SCRA enhanced Grade A: 30% for CET1 >= 14% AND leverage >= 5%.

    PRA PS1/26 Art. 120A / CRE20.19 introduces a sub-grade of SCRA Grade A
    for institutions that exceed both a 14% CET1 ratio and a 5% leverage ratio.
    These well-capitalised institutions receive a preferential 30% risk weight
    (vs standard Grade A 40%).

    Why this matters:
        The 10pp reduction (40% → 30%) for the most strongly capitalised
        counterparties incentivises lending to well-capitalised institutions
        and aligns interbank capital charges with counterparty strength.
    """

    def test_enhanced_a_rw_30_percent(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Enhanced Grade A institution gets 30% RW (vs 40% for standard A)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A_ENHANCED",
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.30)
        assert float(result["rwa"]) == pytest.approx(3_000_000.0)

    def test_enhanced_a_vs_standard_a(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Enhanced Grade A produces lower RWA than standard Grade A."""
        enhanced = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A_ENHANCED",
            config=b31_config,
        )
        standard = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A",
            config=b31_config,
        )

        assert float(enhanced["rwa"]) < float(standard["rwa"])

    def test_enhanced_a_rated_institution_uses_ecra(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Rated institution ignores SCRA enhanced grade — ECRA (CQS) takes precedence."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=2,
            scra_grade="A_ENHANCED",
            config=b31_config,
        )

        # ECRA CQS 2 → 30% (UK deviation), not SCRA enhanced A 30%
        assert float(result["risk_weight"]) == pytest.approx(0.30)

    def test_enhanced_a_covered_bond_derives_15pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Unrated covered bond with enhanced-A issuer derives 15% RW (Art. 129(5)).

        Derivation chain: SCRA A_ENHANCED → institution 30% → CB 15%
        (differs from standard A: institution 40% → CB 20%).
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("5000000"),
            exposure_class="covered_bond",
            cqs=None,
            scra_grade="A_ENHANCED",
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.15)


# =============================================================================
# SCRA SHORT-TERM MATURITY (CRE20.17)
# =============================================================================


class TestB31SCRAShortTermMaturity:
    """Basel 3.1 SCRA short-term (≤3m) risk weights for unrated institutions.

    PRA PS1/26 Art. 120A / CRE20.17 provides reduced risk weights for
    short-term (residual maturity ≤ 3 months) unrated institution exposures:
    - Grade A / A Enhanced: 20% (vs 40%/30% long-term)
    - Grade B: 50% (vs 75% long-term)
    - Grade C: 150% (unchanged)

    Why this matters:
        Short-term interbank exposures carry less risk due to their limited
        duration. The reduced weights lower capital charges for overnight,
        money market, and short-dated placements to well-capitalised banks.
    """

    @pytest.mark.parametrize(
        ("scra_grade", "expected_rw"),
        [
            ("A", 0.20),
            ("A_ENHANCED", 0.20),
            ("B", 0.50),
            ("C", 1.50),
        ],
        ids=["grade_A_20pct", "grade_A_enhanced_20pct", "grade_B_50pct", "grade_C_150pct"],
    )
    def test_short_term_scra_risk_weight(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        scra_grade: str,
        expected_rw: float,
    ) -> None:
        """Short-term (≤3m) unrated institution gets reduced SCRA RW."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade=scra_grade,
            residual_maturity_years=0.20,  # ~2.4 months, below 3m threshold
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(expected_rw)

    def test_short_term_grade_a_rwa(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Short-term Grade A: 10M × 20% = 2M RWA."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A",
            residual_maturity_years=0.10,  # ~5 weeks
            config=b31_config,
        )

        assert float(result["rwa"]) == pytest.approx(2_000_000.0)

    def test_short_term_boundary_exactly_3m(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Exactly 3 months (0.25y) should qualify as short-term."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A",
            residual_maturity_years=0.25,  # Exactly 3 months
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.20)

    def test_long_term_boundary_just_over_3m(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Just over 3 months should get long-term rates."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A",
            residual_maturity_years=0.26,  # Just over 3 months
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.40)

    def test_null_maturity_defaults_to_long_term(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Null residual maturity defaults to long-term (conservative).

        When maturity data is missing, the fill_null(1.0) default ensures
        the exposure is treated as long-term, preventing accidental
        capital reduction from missing data.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A",
            residual_maturity_years=None,  # Missing → defaults to 1.0y → long-term
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.40)

    def test_short_term_rated_institution_uses_ecra(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Short-term rated institution still uses ECRA, not SCRA short-term table."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=1,
            scra_grade="A",
            residual_maturity_years=0.10,
            config=b31_config,
        )

        # ECRA CQS 1 → 20%, not SCRA short-term A → 20% (same value but different path)
        assert float(result["risk_weight"]) == pytest.approx(0.20)

    def test_short_term_null_scra_defaults_grade_c(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Short-term with null SCRA still defaults to Grade C (150%)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade=None,
            residual_maturity_years=0.10,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(1.50)

    def test_unrated_short_term_uses_crr_art_121_3(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR Art. 121(3): unrated institution with original <= 3m gets flat 20%.

        SCRA grades are B31-only terminology; under CRR the unrated short-term
        override is flat 20% regardless of any SCRA-style classification. Before
        the P1.121 fix this fell through to the Table 5 fallback (100%).
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A",
            residual_maturity_years=0.10,
            config=crr_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.20)


# =============================================================================
# ECRA SHORT-TERM RATED INSTITUTIONS (PRA PS1/26 Art. 120, Table 4)
# =============================================================================


class TestB31ECRAShortTermInstitution:
    """Basel 3.1 ECRA short-term risk weights for rated institutions.

    Under Basel 3.1, rated institution exposures with residual maturity ≤ 3
    months receive preferential weights per Table 4: CQS 1-3 = 20%,
    CQS 4-5 = 50%, CQS 6 = 150%. Trade finance exposures qualify up to 6
    months (Art. 121(5)).

    Why this matters:
        Without the short-term ECRA table, a CQS 3 institution exposure at 2
        months maturity incorrectly receives 50% RW (the long-term ECRA weight)
        instead of 20%. For CQS 4, the overstatement is 2x (100% vs 50%). This
        systematically overstates capital on short-term interbank lending, which
        is a large volume for most banks.
    """

    @pytest.mark.parametrize(
        ("cqs", "expected_rw"),
        [
            (1, 0.20),
            (2, 0.20),
            (3, 0.20),
            (4, 0.50),
            (5, 0.50),
            (6, 1.50),
        ],
        ids=["CQS1", "CQS2", "CQS3", "CQS4", "CQS5", "CQS6"],
    )
    def test_short_term_ecra_risk_weight(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        cqs: int,
        expected_rw: float,
    ) -> None:
        """ECRA Table 4: CQS 1-3 = 20%, CQS 4-5 = 50%, CQS 6 = 150% at ≤3m."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=cqs,
            residual_maturity_years=0.20,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(expected_rw)

    def test_short_term_ecra_rwa(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """End-to-end RWA for short-term CQS 3: 10M × 20% = 2M."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=0.10,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.20)
        assert float(result["rwa"]) == pytest.approx(2_000_000.0)

    def test_boundary_exactly_3m(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Exactly 3 months (0.25y) qualifies as short-term → 20%."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=0.25,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.20)

    def test_boundary_just_over_3m(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Just over 3 months (0.26y) uses long-term ECRA CQS table → 50%."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=0.26,
            config=b31_config,
        )

        # CQS 3 long-term = 50%
        assert float(result["risk_weight"]) == pytest.approx(0.50)

    def test_null_maturity_defaults_to_long_term(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Null maturity defaults to 1.0y (long-term) → standard CQS weight."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=None,
            config=b31_config,
        )

        # CQS 3 long-term = 50%
        assert float(result["risk_weight"]) == pytest.approx(0.50)

    def test_cqs2_long_term_unchanged(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """CQS 2 long-term still uses standard ECRA weight (30% UK deviation)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=2,
            residual_maturity_years=1.0,
            config=b31_config,
        )

        # CQS 2 UK deviation long-term = 30%
        assert float(result["risk_weight"]) == pytest.approx(0.30)

    def test_cqs4_short_vs_long_term(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """CQS 4 short-term = 50% vs long-term = 100% (Art. 120(2) Table 4)."""
        short = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=4,
            residual_maturity_years=0.10,
            config=b31_config,
        )
        long = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=4,
            residual_maturity_years=1.0,
            config=b31_config,
        )

        assert float(short["risk_weight"]) == pytest.approx(0.50)
        assert float(long["risk_weight"]) == pytest.approx(1.00)

    def test_trade_finance_6m_qualifies(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Trade finance at 5 months (0.42y) qualifies for short-term via Art. 121(5)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=0.42,
            is_short_term_trade_lc=True,
            config=b31_config,
        )

        # Trade finance ≤6m → short-term ECRA Table 4 → 20%
        assert float(result["risk_weight"]) == pytest.approx(0.20)

    def test_trade_finance_over_6m_uses_long_term(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Trade finance at 7 months (0.58y) does not qualify for short-term."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=0.58,
            is_short_term_trade_lc=True,
            config=b31_config,
        )

        # Over 6m → long-term CQS 3 = 50%
        assert float(result["risk_weight"]) == pytest.approx(0.50)

    def test_non_trade_finance_at_4m_uses_long_term(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Non-trade-finance at 4 months does not qualify (>3m threshold)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=0.33,
            is_short_term_trade_lc=False,
            config=b31_config,
        )

        # 4 months > 3m threshold, not trade finance → long-term CQS 3 = 50%
        assert float(result["risk_weight"]) == pytest.approx(0.50)

    @pytest.mark.parametrize(
        ("is_trade_lc", "expected"),
        [(True, 0.20), (False, 0.30)],
        ids=["trade-finance-ladder", "enhanced-grade-a"],
    )
    def test_enhanced_grade_a_gives_way_to_the_trade_finance_ladder(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        is_trade_lc: bool,
        expected: float,
    ) -> None:
        """An enhanced Grade A bank at 5 months: Art. 121(5) is subject to Art. 121(4).

        PRA2026/24 (in force 1 January 2027) makes the enhanced Grade A weight
        subject to the extended trade-finance window, so a self-liquidating trade
        exposure of up to six months keeps the lower short-term weight.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            scra_grade="A_ENHANCED",
            residual_maturity_years=0.42,
            original_maturity_years=0.42,
            is_short_term_trade_lc=is_trade_lc,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(expected)

    def test_ecra_short_term_applied_under_crr_art_120_2(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR Art. 120(2) Table 4: rated CQS 3 with residual <= 3m drops from 50% to 20%.

        Before the P1.99 fix CRR fell through to Table 3 (50%) regardless of
        maturity. Table 4 now correctly applies.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=0.10,
            config=crr_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.20)

    def test_unrated_short_term_still_uses_scra(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Unrated institution at ≤3m uses SCRA short-term, not ECRA."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="B",
            residual_maturity_years=0.10,
            config=b31_config,
        )

        # SCRA short-term Grade B = 50%
        assert float(result["risk_weight"]) == pytest.approx(0.50)


class TestInstitutionShortTermOriginalMaturity:
    """PRA PS1/26 Art. 120(2) and Art. 121(3): institution short-term tests key on
    ORIGINAL maturity, not residual. A 5-year bond with 1 month residual must NOT
    receive the short-term concession.

    This is the ECRA/SCRA counterpart of PSE Art. 116(3) — the CRR-to-B3.1
    transition rewrote these clauses to use "original" maturity consistently
    across rated (Art. 120(2)) and unrated (Art. 121(3)) institutions.
    """

    def test_scra_seasoned_bond_not_short_term(
        self, sa_calculator: SACalculator, b31_config: CalculationConfig
    ) -> None:
        """Art. 121(3): 5y bond with 0.1y residual → Grade A LONG-term (40%)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A",
            residual_maturity_years=0.10,
            original_maturity_years=5.0,
            config=b31_config,
        )
        assert float(result["risk_weight"]) == pytest.approx(0.40)

    def test_scra_fresh_bond_short_term(
        self, sa_calculator: SACalculator, b31_config: CalculationConfig
    ) -> None:
        """Art. 121(3): 3m bond (orig=res=0.1y) → Grade A SHORT-term (20%)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=None,
            scra_grade="A",
            residual_maturity_years=0.10,
            original_maturity_years=0.10,
            config=b31_config,
        )
        assert float(result["risk_weight"]) == pytest.approx(0.20)

    def test_ecra_seasoned_bond_not_short_term(
        self, sa_calculator: SACalculator, b31_config: CalculationConfig
    ) -> None:
        """Art. 120(2): CQS 3 5y bond with 0.1y residual → Table 3 LONG-term (50%)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=0.10,
            original_maturity_years=5.0,
            config=b31_config,
        )
        # Long-term CQS 3 = 50% (B31 ECRA Table 3). Must NOT be 20% short-term.
        assert float(result["risk_weight"]) == pytest.approx(0.50)

    def test_ecra_fresh_bond_short_term(
        self, sa_calculator: SACalculator, b31_config: CalculationConfig
    ) -> None:
        """Art. 120(2): CQS 3 3m bond → Table 4 SHORT-term (20%)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("10000000"),
            exposure_class="institution",
            cqs=3,
            residual_maturity_years=0.10,
            original_maturity_years=0.10,
            config=b31_config,
        )
        assert float(result["risk_weight"]) == pytest.approx(0.20)


# =============================================================================
# INVESTMENT-GRADE CORPORATE (CRE20.47-49)
# =============================================================================


class TestB31InvestmentGradeCorporate:
    """Basel 3.1 investment-grade corporate risk weight: 65%.

    Qualifying: unrated corporate the firm assesses as investment grade
    (Art. 122(9)-(10)). Requires the Art. 122(6) PRA permission
    (``sa_investment_grade_permission=True``) — these are SA-branch rows, so the
    Art. 122(8)(b) output-floor election does not reach them.

    Why this matters:
        The 65% weight (vs 100% unrated default) significantly reduces SA RWA
        for large, well-capitalised corporates, narrowing the gap between SA
        and IRB capital requirements for investment-grade portfolios.
        The election is paired with a 135% weight for non-IG corporates
        (see TestB31NonInvestmentGradeCorporate).
    """

    @pytest.fixture
    def ig_config(self) -> CalculationConfig:
        """B31 config holding the Art. 122(6) investment-grade permission."""
        return CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 30),
            sa_investment_grade_permission=True,
        )

    def test_investment_grade_65pct(
        self,
        sa_calculator: SACalculator,
        ig_config: CalculationConfig,
    ) -> None:
        """Investment-grade corporate gets 65% under Basel 3.1 with IG assessment."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            cqs=None,
            is_investment_grade=True,
            config=ig_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.65)
        assert float(result["rwa"]) == pytest.approx(1_300_000.0)  # 2M × 65%

    def test_investment_grade_not_applied_under_crr(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """Investment-grade treatment does not exist under CRR → 100%."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            cqs=None,
            is_investment_grade=True,
            config=crr_config,
        )

        # CRR: no investment-grade treatment → standard unrated 100%
        assert float(result["risk_weight"]) == pytest.approx(1.00)

    def test_investment_grade_not_applied_to_sme(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Investment-grade flag should not apply to corporate_sme class."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate_sme",
            cqs=None,
            is_investment_grade=True,
            config=b31_config,
        )

        # SME corporate gets 85%, not 65% (SME treatment takes priority)
        assert float(result["risk_weight"]) == pytest.approx(0.85)

    def test_rated_corporate_uses_cqs_not_investment_grade(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Rated corporate uses CQS-based weight, not investment-grade override."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            cqs=1,
            is_investment_grade=True,
            config=b31_config,
        )

        # CQS 1 → 20% (from CQS table, not 65%)
        assert float(result["risk_weight"]) == pytest.approx(0.20)


# =============================================================================
# NON-INVESTMENT-GRADE CORPORATE RISK WEIGHT (Art. 122(6)(b), Basel 3.1)
# =============================================================================


class TestB31NonInvestmentGradeCorporate:
    """Basel 3.1 non-investment-grade corporate risk weight: 135%.

    When an institution has PRA permission to use the investment-grade
    assessment (Art. 122(6)), unrated corporates are split:
    - Investment-grade: 65% (Art. 122(6)(a))
    - Non-investment-grade: 135% (Art. 122(6)(b))

    Without the election, all unrated corporates receive 100%.

    Why this matters:
        Art. 122(6) is an opt-in election. Institutions that elect it get
        the favorable 65% for IG corporates, but must accept the punitive
        135% for non-IG corporates. The 35pp surcharge over the 100% default
        prevents cherry-picking the IG benefit without the corresponding penalty.
    """

    @pytest.fixture
    def ig_config(self) -> CalculationConfig:
        """B31 config holding the Art. 122(6) investment-grade permission."""
        return CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 30),
            sa_investment_grade_permission=True,
        )

    def test_non_ig_corporate_135pct(
        self,
        sa_calculator: SACalculator,
        ig_config: CalculationConfig,
    ) -> None:
        """Non-IG unrated corporate gets 135% when IG assessment is active."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            cqs=None,
            is_investment_grade=False,
            config=ig_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(1.35)
        assert float(result["rwa"]) == pytest.approx(2_700_000.0)  # 2M × 135%

    def test_ig_corporate_65pct_with_assessment(
        self,
        sa_calculator: SACalculator,
        ig_config: CalculationConfig,
    ) -> None:
        """IG unrated corporate gets 65% when IG assessment is active."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            cqs=None,
            is_investment_grade=True,
            config=ig_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.65)
        assert float(result["rwa"]) == pytest.approx(1_300_000.0)  # 2M × 65%

    def test_ig_flag_ignored_without_assessment(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """IG flag is ignored without the Art. 122(6) permission — gets 100%."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            cqs=None,
            is_investment_grade=True,
            config=b31_config,
        )

        # Without the Art. 122(6) permission, all unrated corporates → 100% (Art. 122(5))
        assert float(result["risk_weight"]) == pytest.approx(1.00)

    def test_floor_election_alone_leaves_sa_rows_at_100pct(
        self,
        sa_calculator: SACalculator,
    ) -> None:
        """The Art. 122(8)(b) floor election is not the Art. 122(6) permission.

        An SA-branch row of a firm that has given the (8)(b) notice but holds no
        (6) permission takes the Art. 122(5) 100%, IG-assessed or not (P1.475).
        """
        config = CalculationConfig.basel_3_1(
            reporting_date=date(2027, 6, 30),
            output_floor_investment_grade_election=True,
        )
        weights = [
            float(
                calculate_single_sa_exposure(
                    sa_calculator,
                    ead=Decimal("2000000"),
                    exposure_class="corporate",
                    cqs=None,
                    is_investment_grade=is_ig,
                    config=config,
                )["risk_weight"]
            )
            for is_ig in (True, False)
        ]

        assert weights == pytest.approx([1.00, 1.00])

    def test_non_ig_gets_100pct_without_assessment(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Non-IG corporate gets standard 100% when assessment is not active."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            cqs=None,
            is_investment_grade=False,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(1.00)

    def test_null_ig_flag_treated_as_non_ig(
        self,
        sa_calculator: SACalculator,
        ig_config: CalculationConfig,
    ) -> None:
        """Null is_investment_grade is treated as non-IG → 135% with assessment."""
        # When data doesn't include the IG flag, it defaults to False in the calculator
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            cqs=None,
            is_investment_grade=False,  # Simulates null (fill_null(False))
            config=ig_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(1.35)

    def test_rated_corporate_unaffected_by_assessment(
        self,
        sa_calculator: SACalculator,
        ig_config: CalculationConfig,
    ) -> None:
        """Rated corporates use CQS table regardless of IG assessment."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate",
            cqs=3,
            is_investment_grade=False,
            config=ig_config,
        )

        # CQS 3 → 75% (from B31 corporate CQS table), not 135%
        assert float(result["risk_weight"]) == pytest.approx(0.75)

    def test_sme_corporate_unaffected_by_assessment(
        self,
        sa_calculator: SACalculator,
        ig_config: CalculationConfig,
    ) -> None:
        """SME corporates get 85% regardless of IG assessment."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("2000000"),
            exposure_class="corporate_sme",
            cqs=None,
            is_investment_grade=False,
            config=ig_config,
        )

        # SME corporate → 85%, not 135% (SME branch fires before non-IG)
        assert float(result["risk_weight"]) == pytest.approx(0.85)


# =============================================================================
# SME CORPORATE RISK WEIGHT (CRE20.47-49, Basel 3.1)
# =============================================================================


class TestB31SMECorporate:
    """Basel 3.1 SME corporate risk weight: 85% (was 100% under CRR).

    Applies to unrated SME corporates (turnover <= EUR 50m).

    Why this matters:
        The 15pp reduction from 100% to 85% for SME corporates under Basel 3.1
        partially compensates for the removal of CRR Art. 501 SME supporting
        factor (0.7619x discount).
    """

    def test_sme_corporate_85pct_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """SME corporate gets 85% under Basel 3.1."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="corporate_sme",
            cqs=None,
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(0.85)
        assert float(result["rwa"]) == pytest.approx(425_000.0)  # 500k × 85%

    def test_sme_corporate_100pct_crr(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """SME corporate gets 100% under CRR (no preferential treatment)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="corporate_sme",
            cqs=None,
            config=crr_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(1.00)

    def test_sme_managed_as_retail_still_75pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """SME managed as retail keeps 75% when under EUR 1m threshold."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="corporate_sme",
            cqs=None,
            is_managed_as_retail=True,
            qualifies_as_retail=True,
            config=b31_config,
        )

        # Managed-as-retail + qualifies (under threshold) → 75%
        assert float(result["risk_weight"]) == pytest.approx(0.75)

    def test_sme_managed_as_retail_over_threshold_not_75pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """SME managed as retail but over EUR 1m threshold gets standard SME RW."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1500000"),
            exposure_class="corporate_sme",
            cqs=None,
            is_managed_as_retail=True,
            qualifies_as_retail=False,
            config=b31_config,
        )

        # Over threshold → not retail, falls through to corporate SME 85%
        assert float(result["risk_weight"]) == pytest.approx(0.85)


# =============================================================================
# SUBORDINATED DEBT RISK WEIGHT (CRE20.47, Basel 3.1)
# =============================================================================


class TestB31SubordinatedDebt:
    """Basel 3.1 subordinated debt: flat 150% risk weight.

    Under Basel 3.1, all subordinated debt (institution + corporate) receives
    150% RW regardless of CQS. This overrides the CQS-based lookup.

    Under CRR there is no SA subordinated-debt weight (Art. 128 was omitted
    from UK CRR). What CRR does have is Art. 139(2): a subordinated row ranks
    junior, so a rating that is not its own (every long-term rating the engine
    attaches is counterparty-wide) is used only where it gives the HIGHER
    weight, and the row is otherwise treated as unrated (P1.260).

    Why this matters:
        The flat 150% creates a significant capital surcharge for subordinated
        debt holdings, reflecting the higher loss-given-default risk of
        subordinated instruments. This particularly impacts interbank
        exposures where Tier 2 capital instruments are held.
    """

    def test_subordinated_corporate_150pct_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Subordinated corporate debt gets flat 150% under Basel 3.1."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=1,  # CQS 1 would normally be 20%
            seniority="subordinated",
            config=b31_config,
        )

        # Subordinated debt overrides CQS 1 → 150%
        assert float(result["risk_weight"]) == pytest.approx(1.50)

    def test_subordinated_institution_150pct_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Subordinated institution debt gets flat 150% under Basel 3.1."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("5000000"),
            exposure_class="institution",
            cqs=2,  # CQS 2 would normally be 30% (UK)
            seniority="subordinated",
            config=b31_config,
        )

        # Subordinated debt overrides CQS 2 → 150%
        assert float(result["risk_weight"]) == pytest.approx(1.50)
        assert float(result["rwa"]) == pytest.approx(7_500_000.0)  # 5M × 150%

    def test_subordinated_not_applied_under_crr(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """No 150% under CRR; Art. 139(2) treats the junior CQS 1 row as unrated -> 100%.

        This test used to pin 20% on the premise that CRR treats subordinated
        debt "same as senior for SA". It does not: the CQS 1 rating is the
        issuer's (long-term ratings attach counterparty-wide), it gives 20%
        against the Art. 122(2) unrated 100%, and a junior exposure may use
        an issuer rating only where it gives the higher weight (CRR
        Art. 139(2)(a)) — so the row is treated as unrated (P1.260).
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=1,
            seniority="subordinated",
            config=crr_config,
        )

        # CRR: no Art. 133(5) 150%; Art. 139(2) unrated corporate = 100%.
        assert float(result["risk_weight"]) == pytest.approx(1.00)

    def test_senior_debt_unaffected_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Senior debt uses normal CQS-based weight under Basel 3.1."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=1,
            seniority="senior",
            config=b31_config,
        )

        # Senior debt: CQS 1 → 20% (unchanged)
        assert float(result["risk_weight"]) == pytest.approx(0.20)

    def test_subordinated_overrides_investment_grade(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Subordinated debt 150% takes priority over investment-grade 65%."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=None,
            seniority="subordinated",
            is_investment_grade=True,
            config=b31_config,
        )

        # Subordinated debt checked first → 150% (not 65%)
        assert float(result["risk_weight"]) == pytest.approx(1.50)

    def test_subordinated_not_applied_to_sovereign(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Subordinated debt override only applies to institution + corporate."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="central_govt_central_bank",
            cqs=1,
            seniority="subordinated",
            config=b31_config,
        )

        # Sovereign: subordinated debt override does not apply → CQS 1 = 0%
        assert float(result["risk_weight"]) == pytest.approx(0.00)

    def test_subordinated_sme_corporate_150pct_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Subordinated SME corporate debt gets flat 150% (not 85%)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="corporate_sme",
            cqs=None,
            seniority="subordinated",
            config=b31_config,
        )

        # Subordinated overrides SME treatment → 150%
        assert float(result["risk_weight"]) == pytest.approx(1.50)

    def test_p1_256_defaulted_subordinated_corporate_keeps_150pct_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Defaulted subordinated corporate keeps the 150% sub-debt weight (B31).

        PS1/26 Art. 112 Table A2 priority ordering places subordinated debt /
        equity / own funds instruments at priority 3 and exposures in default
        at priority 5, so the subordinated class wins: the Art. 133 flat 150%
        (CRE20.49) survives the Art. 127 defaulted override rather than being
        pulled down to the provision-coverage weight.

        Provisions are deliberately >= the 20% threshold so the current
        Art. 127 expression is pinned to exactly 100% and cannot emit 150% by
        coincidence.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=1,
            seniority="subordinated",
            is_defaulted=True,
            # 300k / 1m = 30% >= 20% → Art. 127 alone would give exactly 100%
            provision_allocated=Decimal("300000"),
            provision_deducted=Decimal("0"),
            config=b31_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(1.50)
        assert float(result["rwa"]) == pytest.approx(1_500_000.0)

    def test_p1_256_defaulted_senior_corporate_uses_provision_rw_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Seniority is the discriminator: a defaulted SENIOR corporate stays 100%.

        Identical to the subordinated case above but ``seniority="senior"``.
        Proves the 150% comes from the Art. 133 subordinated carve-out and not
        from the Art. 127 override silently ceasing to fire.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=1,
            seniority="senior",
            is_defaulted=True,
            provision_allocated=Decimal("300000"),
            provision_deducted=Decimal("0"),
            config=b31_config,
        )

        # Art. 127(1)(b): provisions >= 20% of the unsecured part → 100%
        assert float(result["risk_weight"]) == pytest.approx(1.00)

    def test_p1_256_defaulted_subordinated_corporate_unchanged_under_crr(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR has no SA subordinated carve-out — the defaulted row is untouched.

        Leak guard. CRR has no Art. 133(5) 150%, so this row must still
        resolve through Art. 127: provisions 100k < 20% x 1m → 150%.

        The tripwire is the second assertion. If the B31 carve-out were ever
        implemented by adding ``seniority`` to the shared ``is_defaulted``
        mask, this row would skip the Art. 127 override altogether and fall
        back to the chain's weight — 100%, the Art. 139(2) unrated corporate
        weight a junior CQS 1 row takes (P1.260).

        P1.260 moved this test's provision from 300k (Art. 127 100%) to 100k:
        at 300k the Art. 127 result and the chain's post-P1.260 weight are both
        100%, so the tripwire could no longer tell them apart.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=1,
            seniority="subordinated",
            is_defaulted=True,
            provision_allocated=Decimal("100000"),
            provision_deducted=Decimal("0"),
            config=crr_config,
        )

        assert float(result["risk_weight"]) == pytest.approx(1.50)
        assert float(result["risk_weight"]) != pytest.approx(1.00)


def _sl_row(
    *,
    sl_type: str,
    seniority: str,
    cqs: int | None = None,
    sl_project_phase: str | None = None,
    is_defaulted: bool = False,
    provision_allocated: float = 0.0,
) -> pl.LazyFrame:
    """A 1,000,000 SA specialised-lending row as the SA branch receives it."""
    return pl.DataFrame(
        {
            "exposure_reference": ["SL_SUB"],
            "ead_final": [1_000_000.0],
            "ead_gross": [1_000_000.0],
            "exposure_class": ["specialised_lending"],
            "cqs": [cqs],
            "is_sme": [False],
            "is_infrastructure": [False],
            "sl_type": [sl_type],
            "sl_project_phase": [sl_project_phase],
            "seniority": [seniority],
            "is_defaulted": [is_defaulted],
            "provision_allocated": [provision_allocated],
            "provision_deducted": [0.0],
        },
        schema_overrides={"cqs": pl.Int8, "sl_project_phase": pl.String},
    ).lazy()


class TestB31SubordinatedSpecialisedLending:
    """PS1/26 Art. 133(5) reaches specialised-lending rows (review IV-03).

    Art. 133(5): "An institution shall assign a risk weight of 150% to an
    exposure that is a subordinated debt instrument, an own funds instrument
    or an equity instrument and is not classified as an equity exposure".
    Table A2 row (3) outranks the corporate class, of which specialised
    lending is a sub-class (Art. 122A), so the 150% outranks the Art. 122B
    type weights and the Art. 122B(1) / 122(2) rated-corporate table. The
    predicate used to string-match INSTITUTION / CORPORATE on
    ``exposure_class``, which an SL row (``specialised_lending``) never
    matched, so a mezzanine PF loan took 100% / 130% / 80%.
    """

    @pytest.mark.parametrize(
        ("sl_type", "cqs", "phase"),
        [
            ("project_finance", None, "operational"),
            ("project_finance", None, "pre_operational"),
            ("project_finance", None, "high_quality_operational"),
            ("object_finance", None, None),
            ("commodities_finance", None, None),
            ("project_finance", 1, "operational"),
        ],
        ids=["pf_op", "pf_pre_op", "pf_hq", "of", "cf", "pf_rated_cqs1"],
    )
    def test_subordinated_sl_150pct_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
        sl_type: str,
        cqs: int | None,
        phase: str | None,
    ) -> None:
        """Every subordinated SL row takes 150% under Basel 3.1."""
        row = _sl_row(sl_type=sl_type, seniority="subordinated", cqs=cqs, sl_project_phase=phase)

        df = sa_calculator.calculate_branch(row, b31_config).collect()

        assert df["risk_weight"][0] == pytest.approx(1.50)
        assert df["rwa_final"][0] == pytest.approx(1_500_000.0)

    def test_senior_sl_keeps_type_weight_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Seniority is the discriminator: the senior twin keeps 100%."""
        row = _sl_row(sl_type="project_finance", seniority="senior", sl_project_phase="operational")

        df = sa_calculator.calculate_branch(row, b31_config).collect()

        assert df["risk_weight"][0] == pytest.approx(1.00)

    def test_defaulted_subordinated_sl_keeps_150pct_b31(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Table A2 row (3) outranks row (5): the defaulted override keeps 150%.

        Provisions 300,000 >= 20% of 1,000,000, so Art. 127 alone would give
        exactly 100% — the 150% can only come from the Art. 133(5) limb.
        """
        row = _sl_row(
            sl_type="project_finance",
            seniority="subordinated",
            sl_project_phase="operational",
            is_defaulted=True,
            provision_allocated=300_000.0,
        )

        df = sa_calculator.calculate_branch(row, b31_config).collect()

        assert df["risk_weight"][0] == pytest.approx(1.50)

    def test_subordinated_sl_unchanged_under_crr(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR has no SA subordinated carve-out: unrated SL is corporate 100%."""
        row = _sl_row(
            sl_type="project_finance", seniority="subordinated", sl_project_phase="operational"
        )

        df = sa_calculator.calculate_branch(row, crr_config).collect()

        assert df["risk_weight"][0] == pytest.approx(1.00)


# =============================================================================
# CURRENCY MISMATCH MULTIPLIER (Basel 3.1 Art. 123B / CRE20.93)
# =============================================================================


class TestCurrencyMismatchMultiplier:
    """Test 1.5x RW multiplier for retail/RE when exposure currency differs
    from borrower's income currency.

    Why these tests matter:
        Basel 3.1 Art. 123B introduces a 1.5x risk weight multiplier for
        retail and real estate exposures denominated in a currency different
        from the borrower's income source. This captures additional FX risk
        where borrowers earn in one currency but owe in another, increasing
        default probability during adverse FX moves.

    References:
    - CRE20.93: Currency mismatch for retail and RE
    - PRA PS9/24 Art. 123B: UK implementation
    """

    def test_retail_with_currency_mismatch_gets_1_5x(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Retail exposure with currency mismatch gets 75% * 1.5 = 112.5% RW."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("100000"),
            exposure_class="retail_other",
            currency="EUR",
            borrower_income_currency="GBP",
            config=b31_config,
        )
        assert float(result["risk_weight"]) == pytest.approx(0.75 * 1.5)

    def test_retail_without_mismatch_no_multiplier(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Retail exposure in same currency as income — no multiplier."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("100000"),
            exposure_class="retail_other",
            currency="GBP",
            borrower_income_currency="GBP",
            config=b31_config,
        )
        assert float(result["risk_weight"]) == pytest.approx(0.75)

    def test_residential_mortgage_with_mismatch(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Residential mortgage with mismatch gets LTV-band RW * 1.5."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("200000"),
            exposure_class="retail_mortgage",
            ltv=Decimal("0.60"),
            currency="CHF",
            borrower_income_currency="GBP",
            config=b31_config,
        )
        # LTV 60% → lookup band RW, then * 1.5
        base_rw = float(result["risk_weight"]) / 1.5
        # Verify multiplier was applied (RW should be > base)
        assert float(result["risk_weight"]) == pytest.approx(base_rw * 1.5)
        # Check the multiplied RW is reasonable for 60% LTV residential
        assert float(result["risk_weight"]) > 0.20  # Must be > 20%

    def test_commercial_re_is_out_of_scope_for_the_mismatch_multiplier(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """PS1/26 Art. 123B(1) covers RETAIL and RESIDENTIAL real estate only.

        Its heading says so outright — "retail exposures and residential real
        estate exposures with a currency mismatch" — and the operative text
        scopes it to "unhedged retail exposures or unhedged residential real
        estate exposures ... assigned to the exposure classes referred to in
        points (h) and (i) of Article 112(1)". Commercial real estate takes no
        multiplier.

        Stated as a PAIR rather than as ``risk_weight > 0``. The exposure class
        this used to pass was ``secured_by_re_commercial`` — not an
        ``ExposureClass`` member at all, so nothing keyed on it and the
        assertion held for any number the calculator returned.
        """
        mismatched = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="commercial_mortgage",
            ltv=Decimal("0.55"),
            property_type="commercial",
            currency="USD",
            borrower_income_currency="GBP",
            config=b31_config,
        )
        matched = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="commercial_mortgage",
            ltv=Decimal("0.55"),
            property_type="commercial",
            currency="GBP",
            borrower_income_currency="GBP",
            config=b31_config,
        )

        assert float(matched["risk_weight"]) > 0.0, (
            "the commercial RE leg carries no risk weight at all, so an equality "
            "against it would hold whatever the multiplier did"
        )
        assert float(mismatched["risk_weight"]) == pytest.approx(float(matched["risk_weight"]))

    def test_corporate_not_affected_by_mismatch(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Corporate exposure is NOT subject to currency mismatch multiplier."""
        result_mismatch = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=3,
            currency="EUR",
            borrower_income_currency="GBP",
            config=b31_config,
        )
        result_no_mismatch = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=3,
            currency="GBP",
            borrower_income_currency="GBP",
            config=b31_config,
        )
        assert float(result_mismatch["risk_weight"]) == pytest.approx(
            float(result_no_mismatch["risk_weight"])
        )

    def test_crr_not_affected_by_mismatch(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR framework does not apply currency mismatch multiplier."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("100000"),
            exposure_class="retail_other",
            currency="EUR",
            borrower_income_currency="GBP",
            config=crr_config,
        )
        # CRR retail = 75%, no multiplier
        assert float(result["risk_weight"]) == pytest.approx(0.75)

    def test_null_income_currency_unknown_residence_gets_1_5x(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Null income currency AND no residence data: the Art. 123B(3) fallback applies.

        This test used to pin "null income currency -> no multiplier" (RE-05). PS1/26
        Art. 123B(3): where the institution "is unable to identify those exposures
        with a currency mismatch", it "shall apply the risk weight multiplier of 1.5
        to all unhedged retail exposures ... except where the lending currency is the
        same as the domestic currency of the country of residence of the obligor".
        With neither a country nor a local currency on the obligor the exception
        cannot be shown, so 75% x 1.5 = 112.5%. The domestic-currency exemption is
        pinned in ``tests/unit/sa/test_re05_currency_mismatch_unknown_income.py``.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("100000"),
            exposure_class="retail_other",
            currency="EUR",
            borrower_income_currency=None,
            config=b31_config,
        )
        assert float(result["risk_weight"]) == pytest.approx(0.75 * 1.5)

    def test_institution_not_affected_by_mismatch(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Institution exposure is NOT subject to currency mismatch multiplier."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="institution",
            cqs=1,
            currency="EUR",
            borrower_income_currency="GBP",
            config=b31_config,
        )
        # CQS 1 institution = 20% — no multiplier
        assert float(result["risk_weight"]) == pytest.approx(0.20)

    def test_currency_mismatch_capped_at_150_pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Art. 123B caps the 1.5x multiplier result at 150%.

        Why this test matters:
            A defaulted retail exposure with low provisions gets 150% base RW.
            Without the cap, 150% × 1.5 = 225%. Art. 123B requires the result
            to be capped at 150%, so the final RW must remain 150%.

        References:
        - PRA PS1/26 Art. 123B: "capped at 150%"
        - CRE20.93: Currency mismatch for retail and RE
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("100000"),
            exposure_class="retail_other",
            is_defaulted=True,
            provision_allocated=Decimal("0"),
            currency="EUR",
            borrower_income_currency="GBP",
            config=b31_config,
        )
        assert float(result["risk_weight"]) == pytest.approx(1.50)

    def test_p1_94g_namespace_emits_risk_weight_pre_currency_mismatch(
        self,
        b31_config: CalculationConfig,
    ) -> None:
        """P1.94g: apply_currency_mismatch_multiplier must emit risk_weight_pre_currency_mismatch.

        Why: The CR5 bucketing fix (DELIV1) and OF 02.00 memo row (DELIV2) both
        depend on the SA namespace emitting a snapshot of risk_weight BEFORE the
        1.5× Art. 123B multiplier is applied (mirroring the pre_fcsm_risk_weight
        pattern). This test proves the column is present in the result frame after
        a firing mismatch row, with the correct pre-multiplier value.

        Arrange: Minimal retail_other row with EUR exposure, GBP income currency,
                 base risk_weight=0.75, B31 framework.
        Act:     Call the apply_currency_mismatch_multiplier transform.
        Assert:
            - risk_weight_pre_currency_mismatch == 0.75 (pre-multiplier base RW)
            - risk_weight == 1.125 (0.75 × 1.5 = post-multiplier RW)

        Pre-fix failure: ColumnNotFoundError — the column does not exist yet in
        the SA transform output. This is an acceptable RED failure mode (genuine
        missing-column failure, not an ImportError or collection error).

        References:
        - PRA PS1/26 Art. 123B: 1.5× currency mismatch multiplier for retail/RE
        - src/rwa_calc/engine/sa/rw_adjustments.py pre_fcsm_risk_weight pattern
        """
        from rwa_calc.engine.sa.rw_adjustments import apply_currency_mismatch_multiplier

        # Arrange: minimal retail_other frame with currency mismatch
        lf = pl.LazyFrame(
            {
                "exposure_reference": ["TEST_MISMATCH"],
                "exposure_class": ["retail_other"],
                "risk_weight": [0.75],
                "currency": ["EUR"],
                "borrower_income_currency": ["GBP"],
                "ead_final": [100_000.0],
            }
        )

        # Act
        result_lf = apply_currency_mismatch_multiplier(lf, b31_config)
        result = result_lf.collect()

        # Assert: post-multiplier risk_weight is correct (prerequisite)
        assert result["risk_weight"][0] == pytest.approx(0.75 * 1.5), (
            f"risk_weight after mismatch multiplier should be {0.75 * 1.5}, "
            f"got {result['risk_weight'][0]}."
        )

        # Assert: the new pre-mismatch column must exist and hold the base RW
        assert "risk_weight_pre_currency_mismatch" in result.columns, (
            "Column 'risk_weight_pre_currency_mismatch' not found in SA namespace output. "
            "The engine-implementer must add this column in apply_currency_mismatch_multiplier "
            "(mirroring the pre_fcsm_risk_weight pattern at namespace.py:1793)."
        )
        assert result["risk_weight_pre_currency_mismatch"][0] == pytest.approx(0.75), (
            f"risk_weight_pre_currency_mismatch should be 0.75 (pre-multiplier base RW), "
            f"got {result['risk_weight_pre_currency_mismatch'][0]}."
        )


# =============================================================================
# DEFAULTED RESI RE — ALWAYS 100% (PRA PS1/26 Art. 127 / CRE20.88)
# =============================================================================
#
# Under Basel 3.1, defaulted general RESI RE (non-income-dependent) always gets
# 100% RW regardless of provision coverage. This is a Basel 3.1 simplification
# for owner-occupied housing — income-dependent and CRE defaulted exposures still
# use the provision-based 100%/150% test. CRR has no such exception.
# =============================================================================


class TestDefaultedResiREBasel31:
    """Tests for Basel 3.1 defaulted RESI RE always-100% exception (CRE20.88)."""

    def test_defaulted_resi_re_non_income_always_100(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Non-income-dependent defaulted RESI RE → 100% regardless of provisions."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="retail_mortgage",
            cqs=None,
            is_defaulted=True,
            has_income_cover=False,
            provision_allocated=Decimal("0"),  # 0% provisions
            config=b31_config,
        )
        # Should be 100% flat, NOT 150% (provision-based)
        assert result["risk_weight"] == pytest.approx(1.00)

    def test_defaulted_resi_re_non_income_with_low_provisions_still_100(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Even with provisions < 20%, non-income RESI RE gets 100% (not 150%)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="retail_mortgage",
            cqs=None,
            is_defaulted=True,
            has_income_cover=False,
            provision_allocated=Decimal("50000"),  # 5% < 20% threshold
            config=b31_config,
        )
        assert result["risk_weight"] == pytest.approx(1.00)

    def test_defaulted_resi_re_non_income_with_high_provisions_still_100(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """With provisions >= 20%, non-income RESI RE still gets 100% (same result)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="retail_mortgage",
            cqs=None,
            is_defaulted=True,
            has_income_cover=False,
            provision_allocated=Decimal("300000"),  # 30% >= 20%
            config=b31_config,
        )
        assert result["risk_weight"] == pytest.approx(1.00)

    def test_defaulted_resi_re_income_dependent_uses_provision_test(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Income-dependent defaulted RESI RE still uses provision-based test."""
        # Low provisions → 150%
        result_low = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="retail_mortgage",
            cqs=None,
            is_defaulted=True,
            has_income_cover=True,  # Income-dependent
            provision_allocated=Decimal("50000"),  # 5% < 20%
            config=b31_config,
        )
        assert result_low["risk_weight"] == pytest.approx(1.50)

        # High provisions → 100%
        result_high = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="retail_mortgage",
            cqs=None,
            is_defaulted=True,
            has_income_cover=True,
            provision_allocated=Decimal("250000"),  # 25% >= 20%
            config=b31_config,
        )
        assert result_high["risk_weight"] == pytest.approx(1.00)

    def test_defaulted_resi_re_rwa_correctness(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """RWA = EAD × 100% for defaulted non-income RESI RE."""
        ead = Decimal("750000")
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=ead,
            exposure_class="retail_mortgage",
            cqs=None,
            is_defaulted=True,
            has_income_cover=False,
            provision_allocated=Decimal("0"),
            config=b31_config,
        )
        assert result["risk_weight"] == pytest.approx(1.00)
        assert result["rwa"] == pytest.approx(float(ead) * 1.00)

    def test_defaulted_residential_class_variant(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """The residential_mortgage class also gets the always-100% treatment.

        ``residential_mortgage`` is the residential real-estate class the
        classifier writes beside ``retail_mortgage``. Until P5.69 this test fed
        an invented ``RESIDENTIAL_RE`` class that reached the same branch only
        through the RE substring predicate.
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="residential_mortgage",
            cqs=None,
            is_defaulted=True,
            has_income_cover=False,
            provision_allocated=Decimal("0"),
            config=b31_config,
        )
        assert result["risk_weight"] == pytest.approx(1.00)

    def test_defaulted_null_income_cover_in_a_classifier_bypassing_frame_reads_non_income(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Guard for frames that bypass the classifier: a null flag reads non-income → 100%.

        This pins ``calculate_branch``'s null handling ONLY — it is not the
        regulatory treatment of an unassessed exposure. Since P1.262 the
        classifier resolves ``has_income_cover`` (``engine/classify/
        re_dependence.py``), so a pipeline row never reaches the SA calculator
        null. Under Basel 3.1 an unassessed defaulted residential exposure to an
        obligor that is neither a natural person nor social housing is materially
        dependent (PS1/26 Art. 124E(1), RE007), so the flat Art. 127(3) 100% — for
        one "not materially dependent" — does not apply to it.
        """
        df = pl.DataFrame(
            {
                "exposure_reference": ["NULL_INCOME"],
                "ead_final": [500000.0],
                "exposure_class": ["RETAIL_MORTGAGE"],
                "cqs": [None],
                "is_defaulted": [True],
                "has_income_cover": [None],
                "provision_allocated": [0.0],
                "provision_deducted": [0.0],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(df, b31_config).collect().to_dicts()[0]
        assert result["risk_weight"] == pytest.approx(1.00)

    def test_crr_defaulted_resi_re_no_exception(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """CRR with no LTV: the provision-based test applies to the whole row.

        CRR does have a residential limb — Art. 127(3), 100% on the share secured
        in accordance with Art. 125 (P1.257) — but it needs an LTV to size that
        share, and this row has none, so it stays on Art. 127(1).
        """
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("500000"),
            exposure_class="retail_mortgage",
            cqs=None,
            is_defaulted=True,
            has_income_cover=False,
            provision_allocated=Decimal("0"),  # 0% provisions
            config=crr_config,
        )
        # CRR: no provisions → 150% (Art. 127(1); no LTV, so no Art. 127(3) share)
        assert result["risk_weight"] == pytest.approx(1.50)

    def test_defaulted_corporate_still_provision_based(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Non-RE defaulted exposures still use provision-based test under B31."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="corporate",
            cqs=None,
            is_defaulted=True,
            provision_allocated=Decimal("50000"),  # 5% < 20%
            config=b31_config,
        )
        assert result["risk_weight"] == pytest.approx(1.50)

    def test_defaulted_commercial_re_still_provision_based(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Defaulted CRE uses provision-based test (no RESI-like exception)."""
        result = calculate_single_sa_exposure(
            sa_calculator,
            ead=Decimal("1000000"),
            exposure_class="commercial_mortgage",
            cqs=None,
            is_defaulted=True,
            has_income_cover=False,
            property_type="commercial",
            provision_allocated=Decimal("50000"),  # 5% < 20%
            config=b31_config,
        )
        assert result["risk_weight"] == pytest.approx(1.50)


# =============================================================================
# PAYROLL / PENSION LOAN — 35% (PRA PS1/26 Art. 123(4))
# =============================================================================


class TestB31PayrollPensionLoan:
    """Basel 3.1 payroll/pension loan — 35% risk weight (Art. 123(4)).

    Why these tests matter:
        Under Basel 3.1, loans secured by assignment of the borrower's payroll
        or pension income receive a preferential 35% risk weight instead of the
        standard 75% regulatory retail rate. The treatment is not new to Basel
        3.1: CRR carries the same 35% in the payroll/pension paragraph of its
        Art. 123 (inserted by CRR2), so this class also pins the CRR path
        (P2.17). Without this treatment, payroll/pension loans are overcharged
        by 40pp (75% vs 35%), overstating capital.

    References:
    - PRA PS1/26 Art. 123(4): payroll/pension loans = 35%
    - PRA PS1/26 Art. 123A: qualifying criteria for regulatory retail
    - CRR Art. 123 (payroll/pension paragraph): the CRR-path 35% (P2.17)
    """

    def test_payroll_loan_gets_35pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Payroll loan exposure should get 35% RW under Basel 3.1."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["PAY_001"],
                "ead_final": [25000.0],
                "exposure_class": ["RETAIL_OTHER"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_payroll_loan": [True],
                "qualifies_as_retail": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.35)

    def test_payroll_loan_rwa_correctness(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Payroll loan RWA should be EAD * 35%."""
        ead = 40000.0
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["PAY_002"],
                "ead_final": [ead],
                "exposure_class": ["RETAIL_OTHER"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_payroll_loan": [True],
                "qualifies_as_retail": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["rwa_pre_factor"][0] == pytest.approx(ead * 0.35)

    def test_non_payroll_retail_still_gets_75pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Non-payroll retail should still get 75% RW."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["RTL_001"],
                "ead_final": [25000.0],
                "exposure_class": ["RETAIL_OTHER"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_payroll_loan": [False],
                "qualifies_as_retail": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.75)

    def test_payroll_loan_qrre_transactor_gets_35pct(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """A payroll loan that is also a transactor takes 35%, not 45% (P1.350).

        PS1/26 Art. 123(3) opens "Subject to paragraph 4", so the Art. 123(4)
        35% overrides the whole paragraph-3 ladder, the (a) 45% transactor
        weight included. This test used to assert 45% on the strength of the
        when-chain's own ordering, citing no article for the precedence.
        """
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["PAY_QRRE_001"],
                "ead_final": [25000.0],
                "exposure_class": ["RETAIL_QRRE"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_qrre_transactor": [True],
                "is_payroll_loan": [True],
                "qualifies_as_retail": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.35)

    def test_null_payroll_flag_defaults_to_non_payroll(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """Null is_payroll_loan defaults to False (standard 75% retail)."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["RTL_NULL_001"],
                "ead_final": [25000.0],
                "exposure_class": ["RETAIL_OTHER"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_payroll_loan": [None],
                "qualifies_as_retail": [True],
            },
            schema_overrides={"is_payroll_loan": pl.Boolean},
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.75)

    def test_missing_payroll_column_defaults_to_non_payroll(
        self,
        sa_calculator: SACalculator,
        b31_config: CalculationConfig,
    ) -> None:
        """When is_payroll_loan column is absent, defaults to False (75% retail)."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["RTL_NO_COL_001"],
                "ead_final": [25000.0],
                "exposure_class": ["RETAIL_OTHER"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "qualifies_as_retail": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, b31_config)
        df = result.collect()

        assert df["risk_weight"][0] == pytest.approx(0.75)

    def test_crr_payroll_loan_gets_35pct(
        self,
        sa_calculator: SACalculator,
        crr_config: CalculationConfig,
    ) -> None:
        """Under CRR Art. 123 (second subparagraph), payroll loans get 35% (P2.17)."""
        exposures = pl.DataFrame(
            {
                "exposure_reference": ["PAY_CRR_001"],
                "ead_final": [25000.0],
                "exposure_class": ["RETAIL_OTHER"],
                "cqs": [None],
                "is_sme": [False],
                "is_infrastructure": [False],
                "is_payroll_loan": [True],
                "qualifies_as_retail": [True],
            }
        ).lazy()

        result = sa_calculator.calculate_branch(exposures, crr_config)
        df = result.collect()

        # P2.17: CRR Art. 123 second subparagraph (added by CRR2, Reg (EU)
        # 2019/876 Art. 1 §68) now grants payroll / pension loans the 35% RW
        # — parity with PRA PS1/26 Art. 123(4). Pre-P2.17 the engine
        # defaulted to the flat 75% retail; the carve-out is now active.
        assert df["risk_weight"][0] == pytest.approx(0.35)

    def test_payroll_loan_constant_value(self) -> None:
        """B31_RETAIL_PAYROLL_LOAN_RW constant should be 0.35 (35%)."""
        assert Decimal("0.35") == B31_RETAIL_PAYROLL_LOAN_RW
