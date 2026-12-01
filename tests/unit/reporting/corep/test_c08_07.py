"""COREP C 08.07 / OF 08.07 IRB scope-of-use tests.

Split from tests/unit/test_corep.py (Phase 7 Sn) — bodies verbatim.
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.reporting.corep.generator import COREPTemplateBundle
from rwa_calc.reporting.corep.templates import (
    B31_C08_07_ROWS,
    CRR_C08_07_ROWS,
)
from tests.fixtures.recon_ledger import LedgerShimCorepGenerator
from tests.fixtures.reporting_historical_portfolio import permitted_reporting_scope


def _irb_scope_of_use_results() -> pl.LazyFrame:
    """Synthetic results with mixed SA and IRB exposures for scope of use testing.

    Creates a dataset with:
    - Corporate: 5000 IRB EAD (2500 RWA), 3000 SA EAD (1500 RWA)
    - Institution: 2000 IRB EAD (800 RWA)
    - Retail mortgage: 4000 SA EAD (1200 RWA)
    - Retail QRRE: 1000 IRB EAD (200 RWA)
    - Specialised lending: 3000 slotting EAD (2100 RWA)
    - Equity: 500 SA EAD (1250 RWA)

    Total IRB EAD: 5000 + 2000 + 1000 + 3000 = 11000
    Total SA EAD: 3000 + 4000 + 500 = 7500
    Grand total EAD: 18500
    """
    return pl.LazyFrame(
        {
            "exposure_reference": [
                "E1",
                "E2",
                "E3",
                "E4",
                "E5",
                "E6",
                "E7",
                "E8",
            ],
            "approach_applied": [
                "foundation_irb",
                "standardised",
                "foundation_irb",
                "standardised",
                "advanced_irb",
                "slotting",
                "standardised",
                "standardised",
            ],
            "exposure_class": [
                "corporate",
                "corporate",
                "institution",
                "retail_mortgage",
                "retail_qrre",
                "specialised_lending",
                "equity",
                "equity",
            ],
            "ead_final": [
                5000.0,
                3000.0,
                2000.0,
                4000.0,
                1000.0,
                3000.0,
                300.0,
                200.0,
            ],
            "rwa_final": [
                2500.0,
                1500.0,
                800.0,
                1200.0,
                200.0,
                2100.0,
                750.0,
                500.0,
            ],
        }
    )


class TestC0807TemplateDefinitions:
    """Tests for C 08.07 / OF 08.07 template structure definitions."""

    def test_crr_c0807_has_5_columns(self) -> None:
        from rwa_calc.reporting.corep.templates import CRR_C08_07_COLUMNS

        assert len(CRR_C08_07_COLUMNS) == 5

    def test_b31_c0807_has_18_columns(self) -> None:
        from rwa_calc.reporting.corep.templates import B31_C08_07_COLUMNS

        assert len(B31_C08_07_COLUMNS) == 18

    def test_crr_c0807_has_17_rows(self) -> None:
        from rwa_calc.reporting.corep.templates import CRR_C08_07_ROWS

        assert len(CRR_C08_07_ROWS) == 17

    def test_b31_c0807_has_10_rows(self) -> None:
        """Eight Art. 147B(1) roll-out classes + Total (0260) + immateriality (0270)."""
        from rwa_calc.reporting.corep.templates import B31_C08_07_ROWS

        assert len(B31_C08_07_ROWS) == 10

    def test_column_refs_match_crr_columns(self) -> None:
        from rwa_calc.reporting.corep.templates import C08_07_COLUMN_REFS, CRR_C08_07_COLUMNS

        assert [c.ref for c in CRR_C08_07_COLUMNS] == C08_07_COLUMN_REFS

    def test_b31_column_refs_match_b31_columns(self) -> None:
        from rwa_calc.reporting.corep.templates import B31_C08_07_COLUMN_REFS, B31_C08_07_COLUMNS

        assert [c.ref for c in B31_C08_07_COLUMNS] == B31_C08_07_COLUMN_REFS

    def test_get_c08_07_columns_crr(self) -> None:
        from rwa_calc.reporting.corep.templates import CRR_C08_07_COLUMNS, get_c08_07_columns

        assert get_c08_07_columns("CRR") is CRR_C08_07_COLUMNS

    def test_get_c08_07_columns_b31(self) -> None:
        from rwa_calc.reporting.corep.templates import B31_C08_07_COLUMNS, get_c08_07_columns

        assert get_c08_07_columns("BASEL_3_1") is B31_C08_07_COLUMNS

    def test_get_c08_07_rows_crr(self) -> None:
        from rwa_calc.reporting.corep.templates import CRR_C08_07_ROWS, get_c08_07_rows

        assert get_c08_07_rows("CRR") is CRR_C08_07_ROWS

    def test_get_c08_07_rows_b31(self) -> None:
        from rwa_calc.reporting.corep.templates import B31_C08_07_ROWS, get_c08_07_rows

        assert get_c08_07_rows("BASEL_3_1") is B31_C08_07_ROWS

    def test_crr_row_refs_unique(self) -> None:
        from rwa_calc.reporting.corep.templates import CRR_C08_07_ROWS

        refs = [r[0] for r in CRR_C08_07_ROWS]
        assert len(refs) == len(set(refs))

    def test_b31_row_refs_unique(self) -> None:
        from rwa_calc.reporting.corep.templates import B31_C08_07_ROWS

        refs = [r[0] for r in B31_C08_07_ROWS]
        assert len(refs) == len(set(refs))

    def test_crr_total_row_is_last_data_row(self) -> None:
        """CRR Total row (0170) is the last row."""
        from rwa_calc.reporting.corep.templates import CRR_C08_07_ROWS

        assert CRR_C08_07_ROWS[-1][1] == "Total"
        assert CRR_C08_07_ROWS[-1][0] == "0170"

    def test_b31_total_and_materiality_rows(self) -> None:
        """B31 has Total (0260) and the aggregate-immateriality row (0270).

        PS1/26 Annex II §3.3.10.2 rows: "0260 TOTAL"; "0270 PERCENTAGE SUBJECT TO
        PERMANENT PARTIAL USE PERMISSION (IMMATERIALITY IN AGGREGATE)".
        """
        from rwa_calc.reporting.corep.templates import B31_C08_07_ROWS

        total_row = [r for r in B31_C08_07_ROWS if r[1] == "Total"]
        assert len(total_row) == 1
        assert total_row[0][0] == "0260"
        mat_row = [r for r in B31_C08_07_ROWS if "immateriality" in r[1]]
        assert len(mat_row) == 1
        assert mat_row[0][0] == "0270"

    def test_irb_approaches_frozenset(self) -> None:
        from rwa_calc.reporting.corep.templates import C08_07_IRB_APPROACHES

        assert "foundation_irb" in C08_07_IRB_APPROACHES
        assert "advanced_irb" in C08_07_IRB_APPROACHES
        assert "slotting" in C08_07_IRB_APPROACHES
        assert "standardised" not in C08_07_IRB_APPROACHES

    def test_crr_retail_classes_frozenset(self) -> None:
        from rwa_calc.reporting.corep.templates import C08_07_CRR_RETAIL_CLASSES

        assert "retail_mortgage" in C08_07_CRR_RETAIL_CLASSES
        assert "retail_qrre" in C08_07_CRR_RETAIL_CLASSES
        assert "retail_other" in C08_07_CRR_RETAIL_CLASSES
        assert "corporate" not in C08_07_CRR_RETAIL_CLASSES

    def test_b31_column_groups(self) -> None:
        """Basel 3.1 columns cover Exposure, Coverage %, RWEA, SA Breakdown, Materiality."""
        from rwa_calc.reporting.corep.templates import B31_C08_07_COLUMNS

        groups = {c.group for c in B31_C08_07_COLUMNS}
        assert "Exposure" in groups
        assert "Coverage %" in groups
        assert "RWEA" in groups
        assert "RWEA: SA Breakdown" in groups
        assert "Materiality" in groups


class TestC0807Generation:
    """Tests for C 08.07 / OF 08.07 generation logic."""

    def test_c0807_produces_output(self) -> None:
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        assert bundle.c08_07 is not None
        assert isinstance(bundle.c08_07, pl.DataFrame)

    def test_c0807_crr_has_correct_column_count(self) -> None:
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results(), framework="CRR")
        df = bundle.c08_07
        assert df is not None
        # 5 data columns + row_ref + row_name = 7
        assert len(df.columns) == 7

    def test_c0807_b31_has_correct_column_count(self) -> None:
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        # 18 data columns + row_ref + row_name = 20
        assert len(df.columns) == 20

    def test_c0807_crr_has_17_rows(self) -> None:
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        assert bundle.c08_07 is not None
        assert len(bundle.c08_07) == 17

    def test_c0807_b31_has_10_rows(self) -> None:
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        assert bundle.c08_07 is not None
        assert len(bundle.c08_07) == 10

    def test_c0807_none_for_sa_only(self) -> None:
        """Returns None when no IRB or SA data (empty results)."""
        gen = LedgerShimCorepGenerator()
        empty = pl.LazyFrame(
            schema={
                "exposure_reference": pl.String,
                "approach_applied": pl.String,
                "exposure_class": pl.String,
                "ead_final": pl.Float64,
                "rwa_final": pl.Float64,
            }
        )
        bundle = gen.generate_from_lazyframe(empty)
        assert bundle.c08_07 is None

    def test_c0807_none_for_missing_columns(self) -> None:
        """Returns None with error when required columns missing."""
        gen = LedgerShimCorepGenerator()
        no_ead = pl.LazyFrame(
            {
                "exposure_reference": ["E1"],
                "approach_applied": ["foundation_irb"],
            }
        )
        bundle = gen.generate_from_lazyframe(no_ead)
        assert bundle.c08_07 is None
        assert any("C 08.07" in e for e in bundle.errors)

    def test_c0807_has_row_ref_and_row_name(self) -> None:
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        assert "row_ref" in df.columns
        assert "row_name" in df.columns


class TestC0807ColumnValues:
    """Tests for C 08.07 column values with hand-calculated expectations."""

    def test_corporate_irb_ead(self) -> None:
        """Col 0010 (IRB EAD) for corporate = 5000."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")
        assert row["0010"][0] == pytest.approx(5000.0)

    def test_corporate_total_ead(self) -> None:
        """Col 0020 (total EAD) for corporate = 5000 + 3000 = 8000."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")
        assert row["0020"][0] == pytest.approx(8000.0)

    def test_corporate_sa_pct(self) -> None:
        """Col 0030 (SA share) for corporate = 3000/8000 = 0.375 (a DPM fraction)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")
        assert row["0030"][0] == pytest.approx(0.375, rel=1e-4)

    def test_corporate_irb_pct(self) -> None:
        """Col 0050 (IRB share) for corporate = 5000/8000 = 0.625."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")
        assert row["0050"][0] == pytest.approx(0.625, rel=1e-4)

    def test_institution_fully_irb(self) -> None:
        """Institution is fully IRB: SA share 0, IRB share 1."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0040")
        assert row["0030"][0] == pytest.approx(0.0)
        assert row["0050"][0] == pytest.approx(1.0)
        assert row["0010"][0] == pytest.approx(2000.0)

    def test_retail_mortgage_fully_sa(self) -> None:
        """Retail mortgage is fully SA: IRB EAD=0, SA share 1."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0110")
        assert row["0010"][0] == pytest.approx(0.0)
        assert row["0030"][0] == pytest.approx(1.0)
        assert row["0050"][0] == pytest.approx(0.0)

    def test_specialised_lending_fully_irb(self) -> None:
        """Specialised lending (slotting) row 0070 is fully IRB."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0070")
        assert row["0010"][0] == pytest.approx(3000.0)
        assert row["0050"][0] == pytest.approx(1.0)

    def test_total_row_sums(self) -> None:
        """Total row (0170) aggregates all classes correctly."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0170")
        # IRB EAD: 5000 + 2000 + 1000 + 3000 = 11000
        assert row["0010"][0] == pytest.approx(11000.0)
        # Total EAD: 11000 + 3000 + 4000 + 500 = 18500
        assert row["0020"][0] == pytest.approx(18500.0)
        # IRB share: 11000/18500 ~ 0.59459
        assert row["0050"][0] == pytest.approx(11000.0 / 18500.0, rel=1e-4)

    def test_retail_aggregate_row(self) -> None:
        """CRR row 0090 (Retail) aggregates mortgage + QRRE + other."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0090")
        # Retail IRB: QRRE 1000; Retail SA: mortgage 4000
        assert row["0010"][0] == pytest.approx(1000.0)
        assert row["0020"][0] == pytest.approx(5000.0)

    def test_equity_row(self) -> None:
        """Equity row (0150) shows 100% SA."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0150")
        assert row["0010"][0] == pytest.approx(0.0)
        assert row["0020"][0] == pytest.approx(500.0)
        assert row["0050"][0] == pytest.approx(0.0)

    def test_rollout_plan_pct_zero(self) -> None:
        """Col 0040 (roll-out plan %) is 0 when the fixture supplies no
        ``is_under_irb_rollout`` input — the whole SA share stays in col 0030
        (backwards compatible; the split only appears when the input is present)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        total = df.filter(pl.col("row_ref") == "0170")
        assert total["0040"][0] == pytest.approx(0.0)


class TestC0807B31Features:
    """Tests for Basel 3.1 OF 08.07 specific features."""

    def test_b31_total_rwea(self) -> None:
        """Col 0060 (total RWEA) on the Total row (0260) sums the ROLL-OUT CLASSES.

        Equity is not an Art. 147B(1) roll-out class, so its 750 + 500 = 1250 RWA
        is outside the OF 08.07 Total (unlike the CRR Total, which is the whole
        population).
        """
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        total = df.filter(pl.col("row_ref") == "0260")
        # Roll-out-class RWA: 2500 + 1500 + 800 + 1200 + 200 + 2100 = 8300
        assert total["0060"][0] == pytest.approx(8300.0)

    def test_b31_irb_rwea(self) -> None:
        """Col 0150 (IRB RWEA) correct under B31."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        total = df.filter(pl.col("row_ref") == "0260")
        # IRB RWA: 2500 + 800 + 200 + 2100 = 5600 (all inside roll-out classes)
        assert total["0150"][0] == pytest.approx(5600.0)

    def test_b31_sa_rwea_other(self) -> None:
        """Col 0140 (SA RWEA: other) = roll-out-class SA RWEA when no sa_use_reason."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        total = df.filter(pl.col("row_ref") == "0260")
        # SA RWA inside the roll-out classes: 1500 + 1200 = 2700 (equity excluded)
        assert total["0140"][0] == pytest.approx(2700.0)

    def test_b31_materiality_columns_null_for_total(self) -> None:
        """Materiality cols 0160-0180 are null (requires institutional config)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        total = df.filter(pl.col("row_ref") == "0260")
        assert total["0160"][0] is None
        assert total["0170"][0] is None
        assert total["0180"][0] is None

    def test_b31_materiality_row_present(self) -> None:
        """B31 has an aggregate immateriality row (0270)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        mat_row = df.filter(pl.col("row_ref") == "0270")
        assert len(mat_row) == 1

    def test_b31_corporate_class_row(self) -> None:
        """B31 row 0210 is the Art. 147B(1)(d) combined-corporates roll-out class."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0210")
        assert row["0010"][0] == pytest.approx(5000.0)  # IRB corporate EAD
        assert row["0020"][0] == pytest.approx(8000.0)  # Total corporate EAD

    def test_b31_sa_breakdown_cols_zero_without_reason(self) -> None:
        """SA RWEA breakdown cols 0070-0130 are 0 without sa_use_reason data."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        total = df.filter(pl.col("row_ref") == "0260")
        for ref in ["0070", "0080", "0090", "0100", "0110", "0120", "0130"]:
            assert total[ref][0] == pytest.approx(0.0)

    def test_b31_rwea_additive(self) -> None:
        """Col 0060 = sum of SA RWEA breakdown (0070-0140) + IRB RWEA (0150)."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        total = df.filter(pl.col("row_ref") == "0260")
        sa_breakdown = sum(
            total[ref][0]
            for ref in ["0070", "0080", "0090", "0100", "0110", "0120", "0130", "0140"]
        )
        irb = total["0150"][0]
        assert total["0060"][0] == pytest.approx(sa_breakdown + irb, rel=1e-4)


class TestC0807EdgeCases:
    """Edge case tests for C 08.07 / OF 08.07."""

    def test_c0807_bundle_default_is_none(self) -> None:
        """COREPTemplateBundle.c08_07 defaults to None."""
        bundle = COREPTemplateBundle(c07_00={}, c08_01={}, c08_02={})
        assert bundle.c08_07 is None

    def test_c0807_single_irb_class(self) -> None:
        """Works with a single IRB class."""
        gen = LedgerShimCorepGenerator()
        results = pl.LazyFrame(
            {
                "exposure_reference": ["E1"],
                "approach_applied": ["foundation_irb"],
                "exposure_class": ["corporate"],
                "ead_final": [1000.0],
                "rwa_final": [500.0],
            }
        )
        bundle = gen.generate_from_lazyframe(results)
        assert bundle.c08_07 is not None
        total = bundle.c08_07.filter(pl.col("row_ref") == "0170")
        assert total["0010"][0] == pytest.approx(1000.0)
        assert total["0050"][0] == pytest.approx(1.0)

    def test_c0807_all_sa(self) -> None:
        """All SA exposures: IRB EAD = 0, IRB% = 0 everywhere."""
        gen = LedgerShimCorepGenerator()
        results = pl.LazyFrame(
            {
                "exposure_reference": ["E1", "E2"],
                "approach_applied": ["standardised", "standardised"],
                "exposure_class": ["corporate", "institution"],
                "ead_final": [1000.0, 2000.0],
                "rwa_final": [500.0, 800.0],
            }
        )
        bundle = gen.generate_from_lazyframe(results)
        assert bundle.c08_07 is not None
        total = bundle.c08_07.filter(pl.col("row_ref") == "0170")
        assert total["0010"][0] == pytest.approx(0.0)
        assert total["0020"][0] == pytest.approx(3000.0)
        assert total["0050"][0] == pytest.approx(0.0)
        assert total["0030"][0] == pytest.approx(1.0)

    def test_c0807_without_rwa_column(self) -> None:
        """Works even when rwa_final column is absent (CRR only needs EAD)."""
        gen = LedgerShimCorepGenerator()
        results = pl.LazyFrame(
            {
                "exposure_reference": ["E1"],
                "approach_applied": ["foundation_irb"],
                "exposure_class": ["corporate"],
                "ead_final": [1000.0],
            }
        )
        bundle = gen.generate_from_lazyframe(results)
        assert bundle.c08_07 is not None

    def test_c0807_zero_ead_class(self) -> None:
        """A class with zero total exposure has NO share to report - not 0%.

        Each share is defined as a quotient over the class's total exposure
        value in column 0020 ("Institutions shall calculate this percentage by
        dividing (1) by (2)", PS1/26 Annex II 3.3.10.2, columns 0030-0050). With
        nothing in column 0020 there is no quotient. Reporting 0.0 in all three
        is a made-up figure, and one the Bank's own rule rejects: boe_b0778
        requires the three to total 1 wherever they are reported.
        """
        gen = LedgerShimCorepGenerator()
        results = pl.LazyFrame(
            {
                "exposure_reference": ["E1"],
                "approach_applied": ["foundation_irb"],
                "exposure_class": ["corporate"],
                "ead_final": [0.0],
                "rwa_final": [0.0],
            }
        )
        bundle = gen.generate_from_lazyframe(results)
        assert bundle.c08_07 is not None
        row = bundle.c08_07.filter(pl.col("row_ref") == "0050")
        # Zero exposure -> no share at all; the amounts stay a reported zero.
        assert row["0020"][0] == pytest.approx(0.0)
        assert row["0030"][0] is None
        assert row["0040"][0] is None
        assert row["0050"][0] is None

    def test_c0807_preserves_row_order(self) -> None:
        """Rows are emitted in the order defined by the template."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(_irb_scope_of_use_results())
        df = bundle.c08_07
        assert df is not None
        refs = df["row_ref"].to_list()
        expected = [r[0] for r in CRR_C08_07_ROWS]
        assert refs == expected

    def test_c0807_b31_preserves_row_order(self) -> None:
        """B31 rows are emitted in the order defined by the template."""
        gen = LedgerShimCorepGenerator()
        bundle = gen.generate_from_lazyframe(
            _irb_scope_of_use_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        )
        df = bundle.c08_07
        assert df is not None
        refs = df["row_ref"].to_list()
        expected = [r[0] for r in B31_C08_07_ROWS]
        assert refs == expected


def _rollout_results() -> pl.LazyFrame:
    """Mixed SA/IRB portfolio carrying the optional ``is_under_irb_rollout`` flag.

    Corporate (row 0050):
    - E1: IRB 5000 EAD
    - E2: SA 3000 EAD, under a roll-out plan
    - E3: SA 2000 EAD, permanent partial use
      -> total 10000, IRB 5000, roll-out 3000, PPU 2000.

    Institution (row 0040):
    - E4: IRB 1000 EAD, roll-out-flagged. Already on IRB, so the flag must NOT
      count towards col 0040 (a roll-out plan carves the SA slice only).
    """
    return pl.LazyFrame(
        {
            "exposure_reference": ["E1", "E2", "E3", "E4"],
            "approach_applied": [
                "foundation_irb",
                "standardised",
                "standardised",
                "foundation_irb",
            ],
            "exposure_class": ["corporate", "corporate", "corporate", "institution"],
            "ead_final": [5000.0, 3000.0, 2000.0, 1000.0],
            "rwa_final": [2500.0, 1500.0, 1000.0, 400.0],
            "is_under_irb_rollout": [False, True, False, True],
        }
    )


class TestC0807RolloutPlan:
    """Col 0040 ("% subject to a roll-out plan", CRR Art. 148) splits the SA
    coverage into the roll-out slice (0040) and permanent partial use (0030)."""

    def test_corporate_rollout_pct(self) -> None:
        """0040 = SA-and-roll-out EAD / row total = 3000/10000 = 0.30."""
        gen = LedgerShimCorepGenerator()
        df = gen.generate_from_lazyframe(_rollout_results()).c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")
        assert row["0040"][0] == pytest.approx(0.30, rel=1e-9)

    def test_corporate_ppu_pct_excludes_rollout(self) -> None:
        """0030 (permanent partial use) = (10000 - 5000 IRB - 3000 roll-out) /
        10000 = 0.20 — the SA share NOT under a roll-out plan."""
        gen = LedgerShimCorepGenerator()
        df = gen.generate_from_lazyframe(_rollout_results()).c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")
        assert row["0030"][0] == pytest.approx(0.20, rel=1e-9)

    def test_corporate_sa_aggregate_preserved(self) -> None:
        """0030 + 0040 == the total SA coverage (the pre-R14 col 0030 = 0.50)."""
        gen = LedgerShimCorepGenerator()
        df = gen.generate_from_lazyframe(_rollout_results()).c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")
        assert row["0030"][0] + row["0040"][0] == pytest.approx(0.50, rel=1e-9)

    def test_corporate_irb_pct_unchanged(self) -> None:
        """0050 (IRB share) is untouched by the roll-out split = 5000/10000 = 0.50."""
        gen = LedgerShimCorepGenerator()
        df = gen.generate_from_lazyframe(_rollout_results()).c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")
        assert row["0050"][0] == pytest.approx(0.50, rel=1e-9)

    def test_irb_leg_flag_not_counted_in_rollout(self) -> None:
        """An IRB leg flagged is_under_irb_rollout=True is already on IRB, so its
        institution row shows no roll-out share and a full IRB share (the flag
        carves the SA slice only)."""
        gen = LedgerShimCorepGenerator()
        df = gen.generate_from_lazyframe(_rollout_results()).c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0040")  # Institutions
        assert row["0040"][0] == pytest.approx(0.0)
        assert row["0030"][0] == pytest.approx(0.0)
        assert row["0050"][0] == pytest.approx(1.0)

    def test_total_row_rollout_pct(self) -> None:
        """Total row 0040 = all roll-out EAD (3000) / grand total (11000)."""
        gen = LedgerShimCorepGenerator()
        df = gen.generate_from_lazyframe(_rollout_results()).c08_07
        assert df is not None
        total = df.filter(pl.col("row_ref") == "0170")
        assert total["0040"][0] == pytest.approx(3000.0 / 11000.0, rel=1e-9)
        assert total["0030"][0] + total["0040"][0] == pytest.approx(
            (11000.0 - 6000.0) / 11000.0, rel=1e-9
        )

    def test_absent_column_is_backwards_compatible(self) -> None:
        """With no ``is_under_irb_rollout`` column, 0040 = 0.0 and 0030 keeps the
        whole SA share."""
        gen = LedgerShimCorepGenerator()
        df = gen.generate_from_lazyframe(_irb_scope_of_use_results()).c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")  # Corporate: SA 3000/8000
        assert row["0040"][0] == pytest.approx(0.0)
        assert row["0030"][0] == pytest.approx(0.375, rel=1e-4)

    def test_zero_denominator_row(self) -> None:
        """A class with zero total EAD (but a roll-out flag) reports NO roll-out
        share: the zero-denominator guard yields an empty cell, not 0%."""
        gen = LedgerShimCorepGenerator()
        results = pl.LazyFrame(
            {
                "exposure_reference": ["E1"],
                "approach_applied": ["standardised"],
                "exposure_class": ["corporate"],
                "ead_final": [0.0],
                "rwa_final": [0.0],
                "is_under_irb_rollout": [True],
            }
        )
        df = gen.generate_from_lazyframe(results).c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0050")
        assert row["0040"][0] is None
        assert row["0030"][0] is None

    def test_the_three_shares_total_one_wherever_they_are_reported(self) -> None:
        """The published identity (boe_b0778 / EBA v09796_m), on every row of a real book.

        A roll-out class with exposure reports three shares that total 1. A
        class with none reports no share - and so gives the rule nothing to
        evaluate, which is the only way that row can be right.
        """
        # Arrange
        gen = LedgerShimCorepGenerator()

        # Act
        df = gen.generate_from_lazyframe(
            _rollout_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        ).c08_07
        assert df is not None
        shares = df.select("row_ref", "0020", "0030", "0040", "0050")

        # Assert
        with_exposure = shares.filter(pl.col("0020") > 0)
        without = shares.filter(pl.col("0020").is_null() | (pl.col("0020") == 0))
        assert with_exposure.height > 0 and without.height > 0
        for row in with_exposure.iter_rows(named=True):
            total = row["0030"] + row["0040"] + row["0050"]
            assert total == pytest.approx(1.0, abs=1e-12), row["row_ref"]
        for row in without.iter_rows(named=True):
            assert (row["0030"], row["0040"], row["0050"]) == (None, None, None), row["row_ref"]

    def test_b31_rollout_split(self) -> None:
        """The roll-out split applies identically under Basel 3.1 OF 08.07."""
        gen = LedgerShimCorepGenerator()
        df = gen.generate_from_lazyframe(
            _rollout_results(),
            framework="BASEL_3_1",
            reporting_evidence=permitted_reporting_scope(),
        ).c08_07
        assert df is not None
        row = df.filter(pl.col("row_ref") == "0210")  # B31 combined corporates
        assert row["0040"][0] == pytest.approx(0.30, rel=1e-9)
        assert row["0030"][0] == pytest.approx(0.20, rel=1e-9)
        assert row["0050"][0] == pytest.approx(0.50, rel=1e-9)
