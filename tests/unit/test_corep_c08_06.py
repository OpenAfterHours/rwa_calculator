"""
Tests for COREP C 08.06 / OF 08.06 — IRB specialised lending slotting template.

C 08.06 reports slotting exposures by category (Strong/Good/Satisfactory/Weak/Default)
× maturity band (< 2.5yr / >= 2.5yr), one submission per SL type.

Why: The slotting template is a mandatory regulatory report for specialised lending
under CRR Art. 153(5). These tests verify that pipeline slotting data is correctly
reshaped into the regulatory template format with correct row/column structure,
category assignment, maturity band allocation, and column value computation.

References:
- CRR Art. 153(5), Regulation (EU) 2021/451 Annex I (C 08.06)
- PRA PS1/26 Art. 153(5) Table A (OF 08.06)
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.reporting.corep.templates import (
    B31_C08_06_COLUMNS,
    B31_C08_06_ROWS,
    B31_SL_TYPES,
    C08_06_CATEGORY_MAP,
    C08_06_COLUMN_REFS,
    CRR_C08_06_COLUMNS,
    CRR_C08_06_ROWS,
    CRR_SL_TYPES,
    get_c08_06_columns,
    get_c08_06_rows,
    get_c08_06_sl_types,
)
from tests.fixtures.recon_ledger import LedgerShimCorepGenerator

# RE-ANCHORED 2026-11-13: the Basel 3.1 OF 08 sheets moved from exposure-class keys to the
# published axis (taxonomy v4.1.1 OF08.01.01.01); each OF08_* name is one published sheet.
from tests.unit.reporting.corep._irb_sheet_frames import (
    OF08_SPECIALISED_LENDING_FIRB_SLOTTING,
    irb_sheet,
)

# =============================================================================
# TEST FIXTURES (module-level functions, not pytest fixtures)
# =============================================================================


def _slotting_results() -> pl.LazyFrame:
    """Slotting pipeline results with known values for hand-verification.

    Contains 6 exposures across 2 SL types:
    - 2 project_finance: strong/short (RW 50%, EAD 1M), good/long (RW 90%, EAD 2M)
    - 2 ipre: satisfactory/short (RW 115%, EAD 500K), weak/long (RW 250%, EAD 300K)
    - 1 ipre: default/long (RW 0%, EAD 100K)
    - 1 object_finance: strong/long (RW 70%, EAD 1.5M)

    Expected values:
    - PF total EAD: 3M (1M + 2M)
    - PF strong/short EAD: 1M, RWEA: 500K (1M * 0.50)
    - PF good/long EAD: 2M, RWEA: 1.8M (2M * 0.90)
    - IPRE total EAD: 900K (500K + 300K + 100K)
    - OF strong/long EAD: 1.5M, RWEA: 1.05M (1.5M * 0.70)
    """
    return pl.LazyFrame(
        {
            "exposure_reference": ["SL001", "SL002", "SL003", "SL004", "SL005", "SL006"],
            "counterparty_reference": ["CP01", "CP02", "CP03", "CP04", "CP05", "CP06"],
            "exposure_class": ["specialised_lending"] * 6,
            "approach_applied": ["slotting"] * 6,
            "sl_type": [
                "project_finance",
                "project_finance",
                "ipre",
                "ipre",
                "ipre",
                "object_finance",
            ],
            "slotting_category": [
                "strong",
                "good",
                "satisfactory",
                "weak",
                "default",
                "strong",
            ],
            "is_hvcre": [False, False, False, False, False, False],
            "is_short_maturity": [True, False, True, False, False, False],
            "slotting_short_maturity_rw_applied": [True, False, True, False, False, False],
            "risk_weight": [0.50, 0.90, 1.15, 2.50, 0.0, 0.70],
            "ead_final": [1_000_000, 2_000_000, 500_000, 300_000, 100_000, 1_500_000],
            "rwa_final": [500_000, 1_800_000, 575_000, 750_000, 0, 1_050_000],
            "drawn_amount": [900_000, 1_800_000, 450_000, 270_000, 90_000, 1_350_000],
            "nominal_amount": [100_000, 200_000, 50_000, 30_000, 10_000, 150_000],
            "expected_loss": [4_000, 16_000, 14_000, 24_000, 50_000, 6_000],
            "provision_held": [2_000, 8_000, 7_000, 12_000, 50_000, 3_000],
        }
    )


def _slotting_results_with_irb() -> pl.LazyFrame:
    """Slotting + IRB results to verify slotting-only filtering.

    Has 2 slotting and 2 F-IRB exposures. Only slotting should appear in C 08.06.
    """
    return pl.LazyFrame(
        {
            "exposure_reference": ["SL001", "SL002", "IRB01", "IRB02"],
            "counterparty_reference": ["CP01", "CP02", "CP03", "CP04"],
            "exposure_class": [
                "specialised_lending",
                "specialised_lending",
                "corporate",
                "corporate",
            ],
            "approach_applied": ["slotting", "slotting", "foundation_irb", "advanced_irb"],
            "sl_type": ["project_finance", "project_finance", None, None],
            "slotting_category": ["strong", "good", None, None],
            "is_hvcre": [False, False, None, None],
            "is_short_maturity": [True, False, None, None],
            "slotting_short_maturity_rw_applied": [True, False, None, None],
            "risk_weight": [0.50, 0.90, 0.65, 0.45],
            "ead_final": [1_000_000, 2_000_000, 500_000, 300_000],
            "rwa_final": [500_000, 1_800_000, 325_000, 135_000],
            "drawn_amount": [900_000, 1_800_000, 450_000, 270_000],
            "nominal_amount": [100_000, 200_000, 50_000, 30_000],
            "expected_loss": [4_000, 16_000, 5_000, 3_000],
            "provision_held": [2_000, 8_000, 2_500, 1_500],
        }
    )


def _b31_slotting_with_hvcre() -> pl.LazyFrame:
    """Basel 3.1 slotting data with HVCRE separated from IPRE.

    Under B31, HVCRE is reported as a separate SL type.
    - 1 IPRE: strong/long (RW 70%, EAD 2M)
    - 1 HVCRE: strong/long (RW 95%, EAD 1M)
    """
    return pl.LazyFrame(
        {
            "exposure_reference": ["SL_IPRE", "SL_HVCRE"],
            "counterparty_reference": ["CP_IPRE", "CP_HVCRE"],
            "exposure_class": ["specialised_lending", "specialised_lending"],
            "approach_applied": ["slotting", "slotting"],
            "sl_type": ["ipre", "hvcre"],
            "slotting_category": ["strong", "strong"],
            "is_hvcre": [False, True],
            "is_short_maturity": [False, False],
            "slotting_short_maturity_rw_applied": [False, False],
            "risk_weight": [0.70, 0.95],
            "ead_final": [2_000_000, 1_000_000],
            "rwa_final": [1_400_000, 950_000],
            "drawn_amount": [1_800_000, 900_000],
            "nominal_amount": [200_000, 100_000],
            "expected_loss": [8_000, 4_000],
            "provision_held": [4_000, 2_000],
        }
    )


def _b31_slotting_with_flagged_ipre() -> pl.LazyFrame:
    """Canonical B31 shape: HVCRE remains ``ipre`` and is identified by its flag."""
    return _b31_slotting_with_hvcre().with_columns(
        pl.when(pl.col("is_hvcre"))
        .then(pl.lit("ipre"))
        .otherwise(pl.col("sl_type"))
        .alias("sl_type")
    )


def _fully_substituted_slotting_result() -> pl.LazyFrame:
    """One origin-slotting leg whose post-CRM treatment is standardised."""
    return pl.LazyFrame(
        {
            "exposure_reference": ["SL_SUB"],
            "counterparty_reference": ["CP_SUB"],
            "exposure_class": ["specialised_lending"],
            "approach_applied": ["slotting"],
            "approach_post_crm": ["standardised"],
            "sl_type": ["project_finance"],
            "slotting_category": ["strong"],
            "is_hvcre": [False],
            "is_short_maturity": [True],
            "slotting_short_maturity_rw_applied": [True],
            "exposure_type": ["loan"],
            "risk_weight": [0.50],
            "ead_final": [80.0],
            "rwa_final": [40.0],
            "drawn_amount": [90.0],
            "interest": [10.0],
            "nominal_amount": [0.0],
            "undrawn_amount": [0.0],
            "expected_loss": [6.0],
            "provision_held": [7.0],
        }
    )


def _sa_only_results() -> pl.LazyFrame:
    """SA-only results with no slotting exposures."""
    return pl.LazyFrame(
        {
            "exposure_reference": ["SA01", "SA02"],
            "counterparty_reference": ["CP01", "CP02"],
            "exposure_class": ["corporate", "retail_mortgage"],
            "approach_applied": ["standardised", "standardised"],
            "risk_weight": [1.0, 0.35],
            "ead_final": [500_000, 300_000],
            "rwa_final": [500_000, 105_000],
            "drawn_amount": [500_000, 300_000],
        }
    )


def _slotting_with_supporting_factors() -> pl.LazyFrame:
    """CRR slotting data with infrastructure supporting factor applied."""
    return pl.LazyFrame(
        {
            "exposure_reference": ["SL_SF"],
            "counterparty_reference": ["CP_SF"],
            "exposure_class": ["specialised_lending"],
            "approach_applied": ["slotting"],
            "sl_type": ["project_finance"],
            "slotting_category": ["strong"],
            "is_hvcre": [False],
            "is_short_maturity": [False],
            "slotting_short_maturity_rw_applied": [False],
            "risk_weight": [0.70],
            "ead_final": [1_000_000],
            "rwa_final": [525_000],
            "rwa_post_factor": [525_000],  # 700K * 0.75 SF
            "drawn_amount": [900_000],
            "nominal_amount": [100_000],
            "expected_loss": [4_000],
            "provision_held": [2_000],
        }
    )


# =============================================================================
# TEMPLATE DEFINITIONS TESTS
# =============================================================================


class TestC0806TemplateDefinitions:
    """Verify template structure constants are correctly defined."""

    def test_crr_column_count(self):
        assert len(CRR_C08_06_COLUMNS) == 10

    def test_b31_column_count(self):
        assert len(B31_C08_06_COLUMNS) == 10

    def test_b31_adds_fccm_column(self):
        b31_refs = {c.ref for c in B31_C08_06_COLUMNS}
        crr_refs = {c.ref for c in CRR_C08_06_COLUMNS}
        assert "0031" in b31_refs
        assert "0031" not in crr_refs

    def test_crr_row_count(self):
        assert len(CRR_C08_06_ROWS) == 12

    def test_b31_row_count(self):
        assert len(B31_C08_06_ROWS) == 10

    def test_b31_adds_substantially_stronger_rows(self):
        b31_refs = {row[0] for row in B31_C08_06_ROWS}
        crr_refs = {row[0] for row in CRR_C08_06_ROWS}
        assert "0015" in b31_refs
        assert "0025" in b31_refs
        assert "0015" not in crr_refs
        assert "0025" not in crr_refs

    def test_column_refs_match_crr(self):
        assert [c.ref for c in CRR_C08_06_COLUMNS] == C08_06_COLUMN_REFS

    def test_get_c08_06_columns_crr(self):
        assert get_c08_06_columns("CRR") is CRR_C08_06_COLUMNS

    def test_get_c08_06_columns_b31(self):
        assert get_c08_06_columns("BASEL_3_1") is B31_C08_06_COLUMNS

    def test_get_c08_06_rows_crr(self):
        assert get_c08_06_rows("CRR") is CRR_C08_06_ROWS

    def test_get_c08_06_rows_b31(self):
        assert get_c08_06_rows("BASEL_3_1") is B31_C08_06_ROWS

    def test_crr_sl_types_count(self):
        assert len(CRR_SL_TYPES) == 4

    def test_b31_sl_types_count(self):
        assert len(B31_SL_TYPES) == 5

    def test_b31_separates_hvcre(self):
        assert "hvcre" in B31_SL_TYPES
        assert "hvcre" not in CRR_SL_TYPES

    def test_get_sl_types_crr(self):
        assert get_c08_06_sl_types("CRR") is CRR_SL_TYPES

    def test_get_sl_types_b31(self):
        assert get_c08_06_sl_types("BASEL_3_1") is B31_SL_TYPES

    def test_category_map_covers_all_categories(self):
        expected = {"strong", "good", "satisfactory", "weak", "default"}
        assert set(C08_06_CATEGORY_MAP.values()) == expected

    def test_crr_rwea_label_includes_supporting_factors(self):
        rwea_col = [c for c in CRR_C08_06_COLUMNS if c.ref == "0080"][0]
        assert "supporting factors" in rwea_col.name.lower()

    def test_b31_rwea_label_excludes_supporting_factors(self):
        rwea_col = [c for c in B31_C08_06_COLUMNS if c.ref == "0080"][0]
        assert "supporting factors" not in rwea_col.name.lower()


# =============================================================================
# GENERATION TESTS
# =============================================================================


class TestC0806Generation:
    """Verify C 08.06 template generation produces correct structure."""

    def test_c08_06_is_dict(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        assert isinstance(bundle.c08_06, dict)

    def test_c08_06_keys_are_sl_types(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        assert "project_finance" in bundle.c08_06
        assert "ipre" in bundle.c08_06
        assert "object_finance" in bundle.c08_06

    def test_c08_06_crr_column_count(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework="CRR")
        for sl_type, df in bundle.c08_06.items():
            # 10 data columns + row_ref + row_name = 12
            assert len(df.columns) == 12, f"{sl_type}: expected 12 cols, got {len(df.columns)}"

    def test_c08_06_b31_column_count(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework="BASEL_3_1")
        for sl_type, df in bundle.c08_06.items():
            # Ten published data columns plus row_ref and row_name.
            assert len(df.columns) == 12, f"{sl_type}: expected 12 cols, got {len(df.columns)}"

    def test_c08_06_empty_for_sa_only(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_sa_only_results())
        assert bundle.c08_06 == {}

    def test_c08_06_excludes_irb_exposures(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results_with_irb())
        # Only project_finance SL type should appear (the 2 slotting exposures)
        assert "project_finance" in bundle.c08_06
        # Corporate IRB exposures should NOT appear
        assert "corporate" not in bundle.c08_06

    def test_c08_06_default_factory_empty(self):
        """COREPTemplateBundle.c08_06 defaults to empty dict."""
        from rwa_calc.reporting.corep.generator import COREPTemplateBundle

        bundle = COREPTemplateBundle(c07_00={}, c08_01={}, c08_02={})
        assert bundle.c08_06 == {}

    def test_c08_06_framework_in_bundle(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework="CRR")
        assert bundle.framework == "CRR"


# =============================================================================
# ROW ASSIGNMENT TESTS
# =============================================================================


class TestC0806RowAssignment:
    """Verify exposures land in correct category × maturity rows."""

    def test_strong_short_maturity_row(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        row = pf.filter(pl.col("row_ref") == "0010")
        assert len(row) == 1
        assert row["row_name"][0] == "Category 1 (Strong)"
        # EAD should be 1M (the strong/short PF exposure)
        assert row["0040"][0] == pytest.approx(1_000_000, rel=1e-4)

    def test_good_long_maturity_row(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        row = pf.filter(pl.col("row_ref") == "0040")
        assert len(row) == 1
        assert row["row_name"][0] == "Category 2 (Good)"
        assert row["0040"][0] == pytest.approx(2_000_000, rel=1e-4)

    def test_satisfactory_short_maturity_row(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        ipre = bundle.c08_06["ipre"]
        row = ipre.filter(pl.col("row_ref") == "0050")
        assert len(row) == 1
        assert row["0040"][0] == pytest.approx(500_000, rel=1e-4)

    def test_weak_long_maturity_row(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        ipre = bundle.c08_06["ipre"]
        row = ipre.filter(pl.col("row_ref") == "0080")
        assert len(row) == 1
        assert row["0040"][0] == pytest.approx(300_000, rel=1e-4)

    def test_default_long_maturity_row(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        ipre = bundle.c08_06["ipre"]
        row = ipre.filter(pl.col("row_ref") == "0100")
        assert len(row) == 1
        assert row["0040"][0] == pytest.approx(100_000, rel=1e-4)

    def test_total_short_row(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        ipre = bundle.c08_06["ipre"]
        row = ipre.filter(pl.col("row_ref") == "0110")
        assert len(row) == 1
        # Only satisfactory/short (500K)
        assert row["0040"][0] == pytest.approx(500_000, rel=1e-4)

    def test_total_long_row(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        ipre = bundle.c08_06["ipre"]
        row = ipre.filter(pl.col("row_ref") == "0120")
        assert len(row) == 1
        # weak/long (300K) + default/long (100K) = 400K
        assert row["0040"][0] == pytest.approx(400_000, rel=1e-4)

    def test_empty_categories_have_zero_values(self):
        """Categories with no exposures should still appear with zero values."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        # PF has no satisfactory, weak, or default exposures
        row_0050 = pf.filter(pl.col("row_ref") == "0050")
        assert len(row_0050) == 1
        assert row_0050["0040"][0] == pytest.approx(0.0)


# =============================================================================
# COLUMN VALUE TESTS
# =============================================================================


class TestC0806ColumnValues:
    """Verify individual column computations are correct."""

    def test_col_0010_original_exposure(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        strong_short = pf.filter(pl.col("row_ref") == "0010")
        # drawn_amount + nominal_amount = 900K + 100K = 1M
        assert strong_short["0010"][0] == pytest.approx(1_000_000, rel=1e-4)

    def test_col_0040_ead(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        good_long = pf.filter(pl.col("row_ref") == "0040")
        assert good_long["0040"][0] == pytest.approx(2_000_000, rel=1e-4)

    def test_col_0070_risk_weight(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        strong_short = pf.filter(pl.col("row_ref") == "0010")
        assert strong_short["0070"][0] == pytest.approx(0.50, rel=1e-4)

    def test_col_0070_is_empty_on_both_total_rows_under_crr(self):
        """CRR col 0070 is Table 1's fixed weight per row; a Total row has none.

        Annex II p.115: "This is a fixed column for information purposes. It shall
        not be altered." Art. 153(5) Table 1 gives a weight per category x
        maturity cell and none for a total, so both Total rows leave 0070 blank,
        as the CR10 disclosure of the same grid does. The category rows keep
        their Table 1 weight.
        """
        # Arrange
        gen = LedgerShimCorepGenerator()

        # Act
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework="CRR")
        pf = bundle.c08_06["project_finance"]
        col_0070 = dict(zip(pf["row_ref"], pf["0070"], strict=True))

        # Assert: both Totals are live (the PF sheet holds a short AND a long
        # leg, so an average would exist on each), yet neither reports a weight.
        assert pf.filter(pl.col("row_ref") == "0110")["0040"][0] == pytest.approx(1_000_000)
        assert pf.filter(pl.col("row_ref") == "0120")["0040"][0] == pytest.approx(2_000_000)
        assert col_0070["0110"] is None
        assert col_0070["0120"] is None
        assert col_0070["0010"] == pytest.approx(0.50)
        assert col_0070["0040"] == pytest.approx(0.90)

    def test_col_0080_rwea(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        strong_short = pf.filter(pl.col("row_ref") == "0010")
        assert strong_short["0080"][0] == pytest.approx(500_000, rel=1e-4)

    def test_col_0090_expected_loss(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        strong_short = pf.filter(pl.col("row_ref") == "0010")
        assert strong_short["0090"][0] == pytest.approx(4_000, rel=1e-4)

    def test_col_0100_provisions(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        strong_short = pf.filter(pl.col("row_ref") == "0010")
        assert strong_short["0100"][0] == pytest.approx(2_000, rel=1e-4)

    def test_col_0030_off_bs_original(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        strong_short = pf.filter(pl.col("row_ref") == "0010")
        # nominal_amount = 100K (off-BS proxy)
        assert strong_short["0030"][0] == pytest.approx(100_000, rel=1e-4)

    def test_col_0060_ccr_none_for_populated_rows(self):
        """CCR column is None for rows with actual exposures (CCR is out of scope)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        # Check populated rows (strong/short and good/long have exposures)
        strong_short = pf.filter(pl.col("row_ref") == "0010")
        assert strong_short["0060"][0] is None
        good_long = pf.filter(pl.col("row_ref") == "0040")
        assert good_long["0060"][0] is None

    def test_total_ead_equals_sum_of_maturity_bands(self):
        """Total short EAD + total long EAD = sum of all individual EADs."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        total_short = pf.filter(pl.col("row_ref") == "0110")["0040"][0]
        total_long = pf.filter(pl.col("row_ref") == "0120")["0040"][0]
        # PF: 1M (short) + 2M (long) = 3M
        assert total_short + total_long == pytest.approx(3_000_000, rel=1e-4)

    def test_total_rwea_equals_sum_of_maturity_bands(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf = bundle.c08_06["project_finance"]
        total_short = pf.filter(pl.col("row_ref") == "0110")["0080"][0]
        total_long = pf.filter(pl.col("row_ref") == "0120")["0080"][0]
        # PF: 500K (short) + 1.8M (long) = 2.3M
        assert total_short + total_long == pytest.approx(2_300_000, rel=1e-4)

    @pytest.mark.parametrize("framework", ["CRR", "BASEL_3_1"])
    def test_totals_tie_to_c08_01_slotting_row(self, framework):
        """C08.06's post-basis totals reconcile to C08.01 row 0080."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework=framework)
        c08_01_total = bundle.c08_01[
            irb_sheet(framework, "specialised_lending", OF08_SPECIALISED_LENDING_FIRB_SLOTTING)
        ].filter(pl.col("row_ref") == "0080")

        def c08_06_total(column_ref: str) -> float:
            return sum(
                sheet.filter(
                    pl.col("row_ref").is_in(
                        ["0095"] if framework == "BASEL_3_1" else ["0110", "0120"]
                    )
                )[column_ref].sum()
                for sheet in bundle.c08_06.values()
            )

        assert c08_06_total("0020") == pytest.approx(c08_01_total["0090"][0])
        assert c08_06_total("0040") == pytest.approx(c08_01_total["0110"][0])
        assert c08_06_total("0080") == pytest.approx(c08_01_total["0260"][0])


# =============================================================================
# GROSS-SIDE-CARRIER TESTS (R-gross-side-carriers)
# =============================================================================


def _mixed_gross_side_carrier_data():
    """One category x maturity row (Strong, short, ref "0010"): a loan, a
    contingent, and a facility_undrawn commitment, sealed-shape via
    ``exposure_type``. See .claude/state/gross-side-carriers-spec.md."""
    return pl.LazyFrame(
        {
            "exposure_reference": ["LN1", "CO1", "FU1"],
            "counterparty_reference": ["CP1", "CP2", "CP3"],
            "exposure_class": ["specialised_lending"] * 3,
            "approach_applied": ["slotting"] * 3,
            "sl_type": ["project_finance"] * 3,
            "slotting_category": ["strong"] * 3,
            "is_short_maturity": [True, True, True],
            "slotting_short_maturity_rw_applied": [True, True, True],
            "exposure_type": ["loan", "contingent", "facility_undrawn"],
            "risk_weight": [0.5, 0.5, 0.5],
            "ead_final": [5000.0, 1000.0, 3000.0],
            "rwa_final": [2500.0, 500.0, 1500.0],
            "drawn_amount": [5000.0, 0.0, 0.0],
            "interest": [0.0, 0.0, 0.0],
            "nominal_amount": [0.0, 2000.0, 4000.0],
            "undrawn_amount": [0.0, 0.0, 4000.0],
            "expected_loss": [10.0, 5.0, 15.0],
            "provision_held": [1.0, 2.0, 3.0],
        }
    )


class TestC0806GrossSideCarriers:
    """Root cause: col 0010 sums ALL FOUR raw carriers (drawn, interest,
    nominal, undrawn) over the row unconditionally, so a facility_undrawn
    leg's headroom (aliased onto BOTH nominal_amount and undrawn_amount) is
    counted TWICE; col 0030 (off-BS gross) predicates on the retired
    exposure_type ladder ("facility"/"contingent"), which never recognises
    "facility_undrawn", so a mixed bucket (with a contingent also present)
    drops the commitment's headroom entirely.
    """

    def test_col_0010_counts_facility_undrawn_headroom_once(self):
        """Col 0010 = on-BS (loan 5000) + off-BS (contingent 2000 + FU 4000)
        = 11000 (today: drawn 5000 + interest 0 + nominal 6000 + undrawn 4000
        = 15000 — the FU headroom counted via BOTH nominal and undrawn)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_mixed_gross_side_carrier_data())
        pf = bundle.c08_06["project_finance"]
        row = pf.filter(pl.col("row_ref") == "0010")
        assert row["0010"][0] == pytest.approx(11_000.0)

    def test_col_0030_off_bs_includes_facility_undrawn_in_mixed_bucket(self):
        """Col 0030 (off-BS gross) = contingent 2000 + FU 4000 = 6000 (today:
        2000 — the contingent's presence means the whole-bucket fallback does
        not fire, and the off_bs predicate excludes facility_undrawn)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_mixed_gross_side_carrier_data())
        pf = bundle.c08_06["project_finance"]
        row = pf.filter(pl.col("row_ref") == "0010")
        assert row["0030"][0] == pytest.approx(6_000.0)


# =============================================================================
# BASEL 3.1 SPECIFIC TESTS
# =============================================================================


class TestC0806B31Features:
    """Verify Basel 3.1-specific template features."""

    def test_b31_fccm_column_present(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework="BASEL_3_1")
        for sl_type, df in bundle.c08_06.items():
            assert "0031" in df.columns, f"{sl_type}: missing col 0031"

    def test_b31_fccm_column_null_for_populated_rows(self):
        """FCCM deduction is None for populated rows (not yet wired from pipeline)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework="BASEL_3_1")
        pf = bundle.c08_06["project_finance"]
        # Strong/short has actual data — FCCM should be None
        strong_short = pf.filter(pl.col("row_ref") == "0005")
        assert strong_short["0031"][0] is None

    def test_b31_hvcre_separate_sl_type(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_b31_slotting_with_hvcre(), framework="BASEL_3_1")
        assert "ipre" in bundle.c08_06
        assert "hvcre" in bundle.c08_06

    def test_b31_hvcre_ead_correct(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_b31_slotting_with_hvcre(), framework="BASEL_3_1")
        hvcre = bundle.c08_06["hvcre"]
        total_long = hvcre.filter(pl.col("row_ref") == "0095")
        assert total_long["0040"][0] == pytest.approx(1_000_000, rel=1e-4)

    def test_b31_ipre_excludes_hvcre(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_b31_slotting_with_hvcre(), framework="BASEL_3_1")
        ipre = bundle.c08_06["ipre"]
        total_long = ipre.filter(pl.col("row_ref") == "0095")
        # Only IPRE exposure (2M), not HVCRE (1M)
        assert total_long["0040"][0] == pytest.approx(2_000_000, rel=1e-4)

    def test_b31_flagged_ipre_is_reported_once_on_hvcre_sheet(self):
        """The canonical IPRE+flag representation must partition, never duplicate."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _b31_slotting_with_flagged_ipre(), framework="BASEL_3_1"
        )

        ipre_total = bundle.c08_06["ipre"].filter(pl.col("row_ref") == "0095")["0040"][0]
        hvcre_total = bundle.c08_06["hvcre"].filter(pl.col("row_ref") == "0095")["0040"][0]

        assert ipre_total == pytest.approx(2_000_000, rel=1e-4)
        assert hvcre_total == pytest.approx(1_000_000, rel=1e-4)
        assert ipre_total + hvcre_total == pytest.approx(3_000_000, rel=1e-4)

    def test_b31_hvcre_flag_does_not_move_another_sl_type(self):
        """The HVCRE flag refines IPRE; it must not override PF/OF/CF sheets."""
        results = _slotting_results().with_columns(
            pl.when(pl.col("exposure_reference") == "SL001")
            .then(pl.lit(value=True))
            .otherwise(pl.col("is_hvcre"))
            .alias("is_hvcre")
        )
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(results, framework="BASEL_3_1")

        assert "hvcre" not in bundle.c08_06
        pf = bundle.c08_06["project_finance"]
        pf_total = pf.filter(pl.col("row_ref") == "0095")["0040"].sum()
        assert pf_total == pytest.approx(3_000_000, rel=1e-4)

    def test_b31_substantially_stronger_rows_present(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework="BASEL_3_1")
        pf = bundle.c08_06["project_finance"]
        row_0015 = pf.filter(pl.col("row_ref") == "0015")
        row_0025 = pf.filter(pl.col("row_ref") == "0025")
        assert len(row_0015) == 1
        assert len(row_0025) == 1

    def test_b31_substantially_stronger_rows_zero_ead(self):
        """Substantially stronger rows have zero EAD (pipeline doesn't identify them yet)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework="BASEL_3_1")
        pf = bundle.c08_06["project_finance"]
        row_0015 = pf.filter(pl.col("row_ref") == "0015")
        assert row_0015["0040"][0] == pytest.approx(0.0)

    def test_crr_no_fccm_column(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results(), framework="CRR")
        for sl_type, df in bundle.c08_06.items():
            assert "0031" not in df.columns, f"{sl_type}: CRR should not have col 0031"

    def test_crr_combines_ipre_hvcre(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_b31_slotting_with_hvcre(), framework="CRR")
        # Under CRR, IPRE and HVCRE are combined into one SL type
        assert "ipre" in bundle.c08_06
        ipre = bundle.c08_06["ipre"]
        total_long = ipre.filter(pl.col("row_ref") == "0120")
        # Both IPRE (2M) and HVCRE (1M) = 3M
        assert total_long["0040"][0] == pytest.approx(3_000_000, rel=1e-4)


# =============================================================================
# SUPPORTING FACTORS TESTS
# =============================================================================


class TestC0806SupportingFactors:
    """Verify CRR supporting factor handling in RWEA column."""

    def test_crr_uses_post_factor_rwea(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_with_supporting_factors(), framework="CRR")
        pf = bundle.c08_06["project_finance"]
        strong_long = pf.filter(pl.col("row_ref") == "0020")
        # rwa_post_factor = 525K (with SF)
        assert strong_long["0080"][0] == pytest.approx(525_000, rel=1e-4)

    def test_b31_uses_plain_rwea(self):
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _slotting_with_supporting_factors(), framework="BASEL_3_1"
        )
        pf = bundle.c08_06["project_finance"]
        strong_long = pf.filter(pl.col("row_ref") == "0035")
        # B31 should use rwa_final (525K) — no separate post-factor under B31
        assert strong_long["0080"][0] == pytest.approx(525_000, rel=1e-4)


# =============================================================================
# EDGE CASE TESTS
# =============================================================================


class TestC0806EdgeCases:
    """Verify edge cases and error handling."""

    def test_no_approach_column_returns_empty(self):
        lf = pl.LazyFrame(
            {"ead_final": [100.0], "rwa_final": [50.0], "slotting_category": ["strong"]}
        )
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(lf)
        assert bundle.c08_06 == {}

    def test_no_slotting_category_returns_empty(self):
        lf = pl.LazyFrame(
            {
                "approach_applied": ["slotting"],
                "ead_final": [100.0],
                "rwa_final": [50.0],
            }
        )
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(lf)
        assert bundle.c08_06 == {}

    def test_missing_ead_column_returns_empty(self):
        lf = pl.LazyFrame(
            {
                "approach_applied": ["slotting"],
                "slotting_category": ["strong"],
                "rwa_final": [50.0],
            }
        )
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(lf)
        assert bundle.c08_06 == {}

    def test_no_sl_type_column_uses_single_key(self):
        """Without sl_type column, all slotting goes to 'specialised_lending' key."""
        lf = pl.LazyFrame(
            {
                "exposure_reference": ["SL01"],
                "counterparty_reference": ["CP01"],
                "approach_applied": ["slotting"],
                "slotting_category": ["strong"],
                "is_short_maturity": [True],
                "slotting_short_maturity_rw_applied": [True],
                "risk_weight": [0.50],
                "ead_final": [1_000_000],
                "rwa_final": [500_000],
                "drawn_amount": [900_000],
                "nominal_amount": [100_000],
            }
        )
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(lf)
        assert "specialised_lending" in bundle.c08_06

    def test_no_maturity_column_defaults_to_long(self):
        """Without the maturity band carrier, all exposures go to long maturity rows."""
        lf = pl.LazyFrame(
            {
                "exposure_reference": ["SL01"],
                "counterparty_reference": ["CP01"],
                "approach_applied": ["slotting"],
                "sl_type": ["project_finance"],
                "slotting_category": ["strong"],
                "risk_weight": [0.70],
                "ead_final": [1_000_000],
                "rwa_final": [700_000],
                "drawn_amount": [900_000],
                "nominal_amount": [100_000],
            }
        )
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(lf)
        pf = bundle.c08_06["project_finance"]
        # Short maturity row should have 0 EAD
        total_short = pf.filter(pl.col("row_ref") == "0110")
        assert total_short["0040"][0] == pytest.approx(0.0)
        # Long maturity total should have full 1M
        total_long = pf.filter(pl.col("row_ref") == "0120")
        assert total_long["0040"][0] == pytest.approx(1_000_000, rel=1e-4)

    def test_zero_ead_exposure(self):
        lf = pl.LazyFrame(
            {
                "exposure_reference": ["SL01"],
                "counterparty_reference": ["CP01"],
                "approach_applied": ["slotting"],
                "sl_type": ["project_finance"],
                "slotting_category": ["strong"],
                "is_short_maturity": [True],
                "slotting_short_maturity_rw_applied": [True],
                "risk_weight": [0.50],
                "ead_final": [0.0],
                "rwa_final": [0.0],
                "drawn_amount": [0.0],
            }
        )
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(lf)
        pf = bundle.c08_06["project_finance"]
        strong_short = pf.filter(pl.col("row_ref") == "0010")
        assert strong_short["0040"][0] == pytest.approx(0.0)

    def test_zero_ead_total_row_reports_no_risk_weight_under_crr(self):
        """A zero-EAD Total row does not borrow its first leg's risk weight.

        The zero-EAD branch writes the subset's first risk weight into col 0070
        where no weighted average exists. On a category row that IS the row's
        Table 1 weight; on a Total row it is a weight the template does not have
        (Annex II p.115: col 0070 is fixed, and Table 1 has no total weight).
        """
        # Arrange: one strong / short leg carrying no exposure value.
        lf = pl.LazyFrame(
            {
                "exposure_reference": ["SL01"],
                "counterparty_reference": ["CP01"],
                "approach_applied": ["slotting"],
                "sl_type": ["project_finance"],
                "slotting_category": ["strong"],
                "is_short_maturity": [True],
                "slotting_short_maturity_rw_applied": [True],
                "risk_weight": [0.50],
                "ead_final": [0.0],
                "rwa_final": [0.0],
                "drawn_amount": [0.0],
            }
        )
        gen = LedgerShimCorepGenerator()

        # Act
        bundle = gen.generate_from_lazyframe(lf, framework="CRR")
        pf = bundle.c08_06["project_finance"]
        col_0070 = dict(zip(pf["row_ref"], pf["0070"], strict=True))

        # Assert
        assert col_0070["0010"] == pytest.approx(0.50)
        assert col_0070["0110"] is None

    def test_errors_list_populated_on_missing_columns(self):
        lf = pl.LazyFrame(
            {
                "approach_applied": ["slotting"],
                "ead_final": [100.0],
                "rwa_final": [50.0],
            }
        )
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(lf)
        assert any("C08.06" in e for e in bundle.errors)

    def test_multiple_sl_types_independent(self):
        """Each SL type gets its own independent template."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_slotting_results())
        pf_total_ead = (
            bundle.c08_06["project_finance"]
            .filter(pl.col("row_ref").is_in(["0110", "0120"]))["0040"]
            .sum()
        )
        ipre_total_ead = (
            bundle.c08_06["ipre"].filter(pl.col("row_ref").is_in(["0110", "0120"]))["0040"].sum()
        )
        of_total_ead = (
            bundle.c08_06["object_finance"]
            .filter(pl.col("row_ref").is_in(["0110", "0120"]))["0040"]
            .sum()
        )
        assert pf_total_ead == pytest.approx(3_000_000, rel=1e-4)
        assert ipre_total_ead == pytest.approx(900_000, rel=1e-4)
        assert of_total_ead == pytest.approx(1_500_000, rel=1e-4)

    def test_fully_substituted_row_preserves_origin_basis_cells(self):
        """Empty post basis must not erase gross exposure, EL, or provisions."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_fully_substituted_slotting_result())
        row = bundle.c08_06["project_finance"].filter(pl.col("row_ref") == "0010")

        assert row["0010"][0] == pytest.approx(100.0)
        assert row["0030"][0] == pytest.approx(0.0)
        assert row["0090"][0] == pytest.approx(6.0)
        assert row["0100"][0] == pytest.approx(7.0)
        assert row["0020"][0] == pytest.approx(0.0)
        assert row["0040"][0] == pytest.approx(0.0)
        assert row["0050"][0] == pytest.approx(0.0)
        assert row["0070"][0] == pytest.approx(0.50)
        assert row["0080"][0] == pytest.approx(0.0)
