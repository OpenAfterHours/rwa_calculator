"""PRA CCR Part 1.2 and Article 274(2A). Phase the frozen opening difference
while the legacy CVA election continues, independently of the current CCR EAD.
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.ccr.p829_addon_builder import (
    P829_NS_FIN_LEGACY_ID,
    P829_NS_NFC_LEGACY_ID,
    P829_NS_NFC_NONLEG_ID,
    P829_OPENING_ALPHA_ADD_ON,
    build_p829_bundle,
    build_p829_two_ns_book,
)

# Phase fractions for each reporting year (Art. 274(2A) schedule).
_PHASE = {2027: 0.6, 2028: 0.4, 2029: 0.2, 2030: 0.0}


# ---------------------------------------------------------------------------
# Config factories — each test controls framework + reporting_date.
# ---------------------------------------------------------------------------


def _b31_config(year: int) -> CalculationConfig:
    """Basel 3.1 config for 30 June of the given year."""
    return CalculationConfig.basel_3_1(
        reporting_date=date(year, 6, 30),
        permission_mode=PermissionMode.STANDARDISED,
    )


def _crr_config(year: int = 2027) -> CalculationConfig:
    """CRR config for 30 June of the given year."""
    return CalculationConfig.crr(
        reporting_date=date(year, 6, 30),
        permission_mode=PermissionMode.STANDARDISED,
    )


# ---------------------------------------------------------------------------
# Shared helper: locate the single CCR row for a netting set.
# ---------------------------------------------------------------------------


def _locate_ccr_row(result_bundle, ns_id: str, scenario_label: str) -> dict:
    """
    Locate the single synthetic CCR exposure row for the given netting-set ID.

    The pipeline emits one row per netting set with:
        exposure_reference == "ccr__<ns_id>"

    Fails with a clear assertion message if the row is absent.
    """
    df = result_bundle.results.collect()
    expected_ref = f"ccr__{ns_id}"
    rows = df.filter(pl.col("exposure_reference") == expected_ref).to_dicts()
    assert len(rows) == 1, (
        f"{scenario_label}: expected exactly 1 CCR exposure row with "
        f"exposure_reference={expected_ref!r}, got {len(rows)}. "
        f"All ccr__ references: "
        f"{df.filter(pl.col('exposure_reference').str.starts_with('ccr__'))['exposure_reference'].to_list()!r}. "
        "The CCR pipeline adapter must emit one synthetic row per netting set."
    )
    return rows[0]


# ---------------------------------------------------------------------------
# Module-scoped pipeline fixtures — ADDON-1 (legacy NFC) at all four years.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def addon1_2027_result_bundle():
    """
    CCR-ALPHA-ADDON-1 @ Basel 3.1 2027-06-30 (legacy NFC, α=1.0 base).

    Arrange:
        CP-NFC-ADDON-01 (non_financial, legacy CVA-exempt, corporate)
        NS-NFC-ADDON-01, unmargined, T-NFC-ADDON-01 (CCR-A1 economics).
        Framework: Basel 3.1.  Reporting date: 2027-06-30 (phase = 60%).
    """
    bundle = build_p829_bundle("non_financial", True)
    config = _b31_config(2027)
    return PipelineOrchestrator().run_with_data(bundle, config)


@pytest.fixture(scope="module")
def addon1_2028_result_bundle():
    """CCR-ALPHA-ADDON-1 @ Basel 3.1 2028-06-30 (phase = 40%)."""
    bundle = build_p829_bundle("non_financial", True)
    config = _b31_config(2028)
    return PipelineOrchestrator().run_with_data(bundle, config)


@pytest.fixture(scope="module")
def addon1_2029_result_bundle():
    """CCR-ALPHA-ADDON-1 @ Basel 3.1 2029-06-30 (phase = 20%)."""
    bundle = build_p829_bundle("non_financial", True)
    config = _b31_config(2029)
    return PipelineOrchestrator().run_with_data(bundle, config)


@pytest.fixture(scope="module")
def addon1_2030_result_bundle():
    """CCR-ALPHA-ADDON-1 @ Basel 3.1 2030-06-30 (phase = 0% — add-on expired)."""
    bundle = build_p829_bundle("non_financial", True)
    config = _b31_config(2030)
    return PipelineOrchestrator().run_with_data(bundle, config)


# ADDON-2 (non-legacy NFC, same economics) — provides the base EAD at each year.
# The base EAD is the correctly computed EAD(α=1.0) without any transitional uplift.
# Using ADDON-2 isolates the base from any add-on that might be incorrectly applied.


@pytest.fixture(scope="module")
def addon2_2027_result_bundle():
    """
    CCR-ALPHA-ADDON-2 @ Basel 3.1 2027-06-30 (non-legacy NFC, is_legacy_cva_exempt=False).

    Dual role:
      1.  Control: the add-on must NOT fire — regression guard.
      2.  Baseline: provides the clean EAD(α=1.0) for computing expected transitional EAD.
    """
    bundle = build_p829_bundle("non_financial", False)
    config = _b31_config(2027)
    return PipelineOrchestrator().run_with_data(bundle, config)


@pytest.fixture(scope="module")
def addon2_2028_result_bundle():
    """CCR-ALPHA-ADDON-2 @ Basel 3.1 2028-06-30 (non-legacy baseline for 2028 EAD)."""
    bundle = build_p829_bundle("non_financial", False)
    config = _b31_config(2028)
    return PipelineOrchestrator().run_with_data(bundle, config)


@pytest.fixture(scope="module")
def addon2_2029_result_bundle():
    """CCR-ALPHA-ADDON-2 @ Basel 3.1 2029-06-30 (non-legacy baseline for 2029 EAD)."""
    bundle = build_p829_bundle("non_financial", False)
    config = _b31_config(2029)
    return PipelineOrchestrator().run_with_data(bundle, config)


@pytest.fixture(scope="module")
def addon2_2030_result_bundle():
    """CCR-ALPHA-ADDON-2 @ Basel 3.1 2030-06-30 (non-legacy baseline for 2030 EAD)."""
    bundle = build_p829_bundle("non_financial", False)
    config = _b31_config(2030)
    return PipelineOrchestrator().run_with_data(bundle, config)


@pytest.fixture(scope="module")
def addon3_2027_result_bundle():
    """
    CCR-ALPHA-ADDON-3 @ Basel 3.1 2027-06-30 (legacy financial, α=1.4 control).

    The add-on gate requires alpha_applied == 1.0; financial CPs get α=1.4, so the
    add-on must NOT fire.
    """
    bundle = build_p829_bundle("financial", True)
    config = _b31_config(2027)
    return PipelineOrchestrator().run_with_data(bundle, config)


@pytest.fixture(scope="module")
def addon4_crr_result_bundle():
    """
    CCR-ALPHA-ADDON-4 @ CRR 2027-06-30 (legacy NFC, CRR framework gate).

    The transitional add-on is Basel 3.1-only — it must NOT fire under CRR.
    """
    bundle = build_p829_bundle("non_financial", True)
    config = _crr_config(2027)
    return PipelineOrchestrator().run_with_data(bundle, config)


@pytest.fixture(scope="module")
def two_ns_2027_result_bundle():
    """
    2-NS regression book @ Basel 3.1 2027-06-30.

    NS-NFC-ADDON-01: legacy, add-on FIRES.
    NS-NFC-ADDON-02: non-legacy, add-on suppressed.
    """
    bundle = build_p829_two_ns_book()
    config = _b31_config(2027)
    return PipelineOrchestrator().run_with_data(bundle, config)


# ---------------------------------------------------------------------------
# Row-locating fixtures.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def addon1_2027_row(addon1_2027_result_bundle) -> dict:
    """CCR row for NS-NFC-ADDON-01 at 2027-06-30 (ADDON-1, legacy)."""
    return _locate_ccr_row(
        addon1_2027_result_bundle, P829_NS_NFC_LEGACY_ID, "CCR-ALPHA-ADDON-1@2027"
    )


@pytest.fixture(scope="module")
def addon1_2028_row(addon1_2028_result_bundle) -> dict:
    """CCR row for NS-NFC-ADDON-01 at 2028-06-30."""
    return _locate_ccr_row(
        addon1_2028_result_bundle, P829_NS_NFC_LEGACY_ID, "CCR-ALPHA-ADDON-1@2028"
    )


@pytest.fixture(scope="module")
def addon1_2029_row(addon1_2029_result_bundle) -> dict:
    """CCR row for NS-NFC-ADDON-01 at 2029-06-30."""
    return _locate_ccr_row(
        addon1_2029_result_bundle, P829_NS_NFC_LEGACY_ID, "CCR-ALPHA-ADDON-1@2029"
    )


@pytest.fixture(scope="module")
def addon1_2030_row(addon1_2030_result_bundle) -> dict:
    """CCR row for NS-NFC-ADDON-01 at 2030-06-30."""
    return _locate_ccr_row(
        addon1_2030_result_bundle, P829_NS_NFC_LEGACY_ID, "CCR-ALPHA-ADDON-1@2030"
    )


@pytest.fixture(scope="module")
def addon2_2027_row(addon2_2027_result_bundle) -> dict:
    """CCR row for NS-NFC-ADDON-02 at 2027-06-30 (non-legacy baseline)."""
    return _locate_ccr_row(
        addon2_2027_result_bundle, P829_NS_NFC_NONLEG_ID, "CCR-ALPHA-ADDON-2@2027"
    )


@pytest.fixture(scope="module")
def addon2_2028_row(addon2_2028_result_bundle) -> dict:
    """CCR row for NS-NFC-ADDON-02 at 2028-06-30 (non-legacy baseline)."""
    return _locate_ccr_row(
        addon2_2028_result_bundle, P829_NS_NFC_NONLEG_ID, "CCR-ALPHA-ADDON-2@2028"
    )


@pytest.fixture(scope="module")
def addon2_2029_row(addon2_2029_result_bundle) -> dict:
    """CCR row for NS-NFC-ADDON-02 at 2029-06-30 (non-legacy baseline)."""
    return _locate_ccr_row(
        addon2_2029_result_bundle, P829_NS_NFC_NONLEG_ID, "CCR-ALPHA-ADDON-2@2029"
    )


@pytest.fixture(scope="module")
def addon2_2030_row(addon2_2030_result_bundle) -> dict:
    """CCR row for NS-NFC-ADDON-02 at 2030-06-30 (non-legacy baseline)."""
    return _locate_ccr_row(
        addon2_2030_result_bundle, P829_NS_NFC_NONLEG_ID, "CCR-ALPHA-ADDON-2@2030"
    )


@pytest.fixture(scope="module")
def addon3_2027_row(addon3_2027_result_bundle) -> dict:
    """CCR row for NS-FIN-ADDON-01 at 2027-06-30 (financial α=1.4 control)."""
    return _locate_ccr_row(
        addon3_2027_result_bundle, P829_NS_FIN_LEGACY_ID, "CCR-ALPHA-ADDON-3@2027"
    )


@pytest.fixture(scope="module")
def addon4_crr_row(addon4_crr_result_bundle) -> dict:
    """CCR row for NS-NFC-ADDON-01 under CRR @2027-06-30 (framework gate control)."""
    return _locate_ccr_row(
        addon4_crr_result_bundle, P829_NS_NFC_LEGACY_ID, "CCR-ALPHA-ADDON-4@CRR-2027"
    )


@pytest.fixture(scope="module")
def two_ns_ccr_rows(two_ns_2027_result_bundle) -> list[dict]:
    """All CCR exposure rows from the 2-NS result."""
    df = two_ns_2027_result_bundle.results.collect()
    return df.filter(pl.col("exposure_reference").str.starts_with("ccr__")).to_dicts()


# ---------------------------------------------------------------------------
# CCR-ALPHA-ADDON-1: phasing acceptance tests (LOAD-BEARING RED).
#
# Strategy: expected EAD for the legacy row is derived from the non-legacy
# baseline EAD (same trade economics, no add-on) by applying the phase factor.
# This correctly tracks the Basel 3.1 PFE as the trade matures across years.
# ---------------------------------------------------------------------------


class TestCCRAlphaAddon1Phasing:
    """Hold the opening £40,000 difference fixed as today's exposure changes."""

    @pytest.mark.parametrize("year", [2027, 2028, 2029, 2030])
    def test_addon_and_resulting_exposure(self, year, request):
        legacy = request.getfixturevalue(f"addon1_{year}_row")
        current = request.getfixturevalue(f"addon2_{year}_row")
        expected_add_on = P829_OPENING_ALPHA_ADD_ON * _PHASE[year]
        assert legacy["transitional_add_on"] == pytest.approx(expected_add_on)
        assert legacy["ead_ccr"] == pytest.approx(current["ead_ccr"] + expected_add_on)
        assert legacy["ead_final"] == pytest.approx(legacy["ead_ccr"])
        assert legacy["pfe_addon"] == pytest.approx(current["pfe_addon"])


class TestCCRAlphaAddon2NonLegacyControl:
    """
    CCR-ALPHA-ADDON-2 / P8.29: non-legacy NFC control — add-on must NOT fire.

    is_legacy_cva_exempt=False → gate closed → transitional_add_on == 0.

    This scenario PASSES on the unfixed engine (no add-on exists for either path).
    It is a regression guard that the add-on does NOT fire for non-legacy trades
    once the P8.29 fix is implemented.

    Expected behaviour:
        ead_ccr == pfe_addon (α=1.0, no transitional uplift)
        transitional_add_on == 0.0 (or absent → None → accepted)
    """

    def test_addon2_transitional_add_on_is_zero(self, addon2_2027_row: dict) -> None:
        """
        ADDON-2 @ 2027: transitional_add_on == 0.0 (non-legacy → add-on gate closed).

        Defensive .get() — None is accepted as equivalent to 0.0 here since the
        engine does not yet emit the column.  Post-fix: must be explicitly 0.0.

        This assertion PASSES on the unfixed engine (column absent → None accepted).

        References: PRA PS1/26 Art. 274(2A).
        """
        # Assert — accept None or 0.0 for non-legacy trades
        actual_addon = addon2_2027_row.get("transitional_add_on")
        assert actual_addon is None or actual_addon == pytest.approx(0.0, abs=1e-9), (
            f"CCR-ALPHA-ADDON-2 @2027: transitional_add_on must be 0.0 or absent "
            f"(non-legacy trade, gate closed), got {actual_addon!r}. "
            "PRA PS1/26 Art. 274(2A)."
        )


# ---------------------------------------------------------------------------
# CCR-ALPHA-ADDON-3: legacy financial control (α=1.4 gate excludes add-on).
# ---------------------------------------------------------------------------


class TestCCRAlphaAddon3FinancialControl:
    """
    CCR-ALPHA-ADDON-3 / P8.29: legacy financial CP — add-on must NOT fire.

    The transitional add-on gate requires alpha_applied == 1.0.  Financial
    counterparties receive α=1.4, so the gate is FALSE even if is_legacy_cva_exempt
    is True.

    Expected behaviour:
        ead_ccr == α=1.4 × pfe_addon (no additional transitional add-on)
        transitional_add_on == 0.0 or absent

    Both assertions PASS on the unfixed engine.
    """

    def test_addon3_ead_equals_alpha14_base(self, addon3_2027_row: dict) -> None:
        """
        ADDON-3 @ 2027: ead_ccr == 1.4 × pfe_addon (α=1.4, no transitional add-on).

        Arrange:
            CP-FIN-ADDON-01 (financial, is_legacy_cva_exempt=True), NS-FIN-ADDON-01,
            CCR-A1 economics, Basel 3.1 @2027-06-30.
        Act:
            Full Basel 3.1 SA pipeline.
        Assert:
            ead_ccr == approx(1.4 × pfe_addon, rel=1e-6).

        This PASSES on the unfixed engine.  Post-fix regression guard:
        the α=1.4 gate must exclude the transitional add-on even for legacy trades.

        References:
            CRR Art. 274(2) — α=1.4 for financial CPs.
            PRA PS1/26 Art. 274(2A) — gate: alpha_applied==1.0 required.
        """
        # Arrange — expected EAD is α=1.4 × pfe_addon
        pfe = addon3_2027_row["pfe_addon"]
        expected_ead = pfe * 1.4

        # Assert
        actual_ead = addon3_2027_row["ead_ccr"]
        assert actual_ead == pytest.approx(expected_ead, rel=1e-6), (
            f"CCR-ALPHA-ADDON-3 @2027: expected ead_ccr={expected_ead:,.3f} "
            f"(1.4 × pfe_addon={pfe:,.3f}, no transitional add-on), got {actual_ead:,.3f}. "
            "The transitional add-on gate (alpha_applied==1.0) must exclude "
            "financial counterparties (α=1.4). "
            "PRA PS1/26 Art. 274(2A)."
        )

    def test_addon3_transitional_add_on_is_zero(self, addon3_2027_row: dict) -> None:
        """
        ADDON-3 @ 2027: transitional_add_on == 0.0 (α=1.4 gate closed).

        Defensive .get() — None accepted as 0.0 (engine emits no column yet).

        References: PRA PS1/26 Art. 274(2A).
        """
        # Assert
        actual_addon = addon3_2027_row.get("transitional_add_on")
        assert actual_addon is None or actual_addon == pytest.approx(0.0, abs=1e-9), (
            f"CCR-ALPHA-ADDON-3 @2027: transitional_add_on must be 0.0 or absent "
            f"(financial CP, α=1.4 gate closed), got {actual_addon!r}. "
            "PRA PS1/26 Art. 274(2A): gate requires alpha_applied==1.0."
        )


# ---------------------------------------------------------------------------
# CCR-ALPHA-ADDON-4: CRR framework gate (add-on must NOT fire under CRR).
# ---------------------------------------------------------------------------


class TestCCRAlphaAddon4FrameworkGate:
    """
    CCR-ALPHA-ADDON-4 / P8.29: legacy NFC under CRR — framework gate suppresses add-on.

    The transitional add-on is PS1/26 / Basel 3.1 only.  Under CRR the add-on must
    never fire regardless of is_legacy_cva_exempt or counterparty_type.

    Expected behaviour:
        ead_ccr == α=1.4 × pfe_addon (CRR has no NFC carve-out — CCR (CRR) Part
        Art. 274(2) "α = 1.4" — and no transitional uplift)
        transitional_add_on == 0.0 or absent

    Review CC-01 inverted the EAD assertion: it previously pinned α = 1.0 under CRR,
    i.e. the Basel 3.1 carve-out leaking into the current-UK-CRR run.
    """

    def test_addon4_ead_equals_alpha_14_times_pfe_under_crr(self, addon4_crr_row: dict) -> None:
        """
        ADDON-4 @ CRR 2027: ead_ccr == 1.4 × pfe_addon (no carve-out, no add-on).

        Arrange:
            CP-NFC-ADDON-01 (non_financial, is_legacy_cva_exempt=True), NS-NFC-ADDON-01,
            CCR-A1 economics, CRR framework @2027-06-30.
        Act:
            Full CRR SA pipeline (framework = CRR, NOT Basel 3.1).
        Assert:
            ead_ccr == approx(1.4 × pfe_addon, rel=1e-9) — RC=0 and α=1.4.

        References:
            PRA CCR (CRR) Part Art. 274(2) — "Exposure value = α · (RC + PFE) ...
            α = 1.4." (no carve-out before PS1/26).
            PRA PS1/26 Art. 274(2) / (2A) — carve-out and add-on, Basel 3.1 only.
        """
        # Arrange — under CRR alpha is 1.4 for every netting set: EAD = 1.4 × pfe_addon
        pfe = addon4_crr_row["pfe_addon"]
        expected_ead = 1.4 * pfe

        # Assert
        assert addon4_crr_row["alpha_applied"] == 1.4
        actual_ead = addon4_crr_row["ead_ccr"]
        assert actual_ead == pytest.approx(expected_ead, rel=1e-9), (
            f"CCR-ALPHA-ADDON-4 @CRR-2027: expected ead_ccr={expected_ead:,.3f} "
            f"(CRR framework, α=1.4 × pfe={pfe:,.3f}), got {actual_ead:,.3f}. "
            "The α = 1 carve-out and the transitional add-on are Basel 3.1 only "
            "(PRA PS1/26 Art. 274(2) / 274(2A))."
        )

    def test_addon4_transitional_add_on_is_zero_under_crr(self, addon4_crr_row: dict) -> None:
        """
        ADDON-4 @ CRR 2027: transitional_add_on == 0.0 (CRR framework gate closed).

        Defensive .get() — None accepted as 0.0 here.

        References: PRA PS1/26 Art. 274(2A) — Basel 3.1 only.
        """
        # Assert
        actual_addon = addon4_crr_row.get("transitional_add_on")
        assert actual_addon is None or actual_addon == pytest.approx(0.0, abs=1e-9), (
            f"CCR-ALPHA-ADDON-4 @CRR-2027: transitional_add_on must be 0.0 or absent "
            f"(CRR framework gate closed), got {actual_addon!r}. "
            "PRA PS1/26 Art. 274(2A) is Basel 3.1 only."
        )


# ---------------------------------------------------------------------------
# 2-NS keyed-join guard.
# ---------------------------------------------------------------------------


class TestCCRAlphaAddonTwoNsKeyedJoinGuard:
    """
    2-NS keyed-join regression guard / P8.29: add-on per-NS collapse.

    WHY single-NS fixtures cannot catch fan-out:
        The 1×1×1 per-scenario tests (CCR-ALPHA-ADDON-1..4) each have one trade per
        NS. A per-trade→per-NS collapse of ``any(is_legacy_cva_exempt)`` that is
        implemented as a cross-join (counterparties × netting_sets) would produce:
          - 1 NS × 1 CP → 1 row — indistinguishable from a correct keyed join.
        This 2-NS book (NS-NFC-ADDON-01: legacy=True, NS-NFC-ADDON-02: legacy=False)
        exposes the bug:
          - Cross-join: 2 NS × 2 CP → 4 rows (fan-out).
          - Correct keyed join: 2 NS × 1 matched CP each → 2 rows.
        Even if the cross-join degenerate-projects back to 2 rows, the legacy flag
        from NS-01 would pollute NS-02, causing NS-02's add-on to fire incorrectly.

    Load-bearing RED assertions:
        Row-count == 2  — passes on unfixed engine (no fan-out in existing join).
        NS-NFC-ADDON-01 transitional_add_on > 0  — FAILS (None not > 0).
        NS-NFC-ADDON-02 transitional_add_on == 0 — passes (None accepted as 0).
    """

    def test_two_ns_book_produces_exactly_two_ccr_rows(self, two_ns_ccr_rows: list[dict]) -> None:
        """
        Exactly 2 CCR exposure rows in the 2-NS book.

        Arrange:
            2 netting sets (NS-NFC-ADDON-01: legacy=True, NS-NFC-ADDON-02: legacy=False),
            2 counterparties (both non_financial), 2 trades.
        Act:
            Full Basel 3.1 SA pipeline @2027-06-30.
        Assert:
            Exactly 2 rows with exposure_reference starting with "ccr__".

        A cross-join fan-out in the legacy flag → NS join would produce 4 rows.
        The single-NS scenarios (1×1×1) cannot catch this — only a 2-NS book can.

        References: standard pipeline — one EAD row per netting set.
        """
        # Arrange
        expected_count = 2

        # Assert
        actual_count = len(two_ns_ccr_rows)
        assert actual_count == expected_count, (
            f"CCR-ALPHA-ADDON 2-NS guard: expected {expected_count} CCR rows "
            f"(one per netting set), got {actual_count}. "
            f"NS refs found: {[r.get('exposure_reference') for r in two_ns_ccr_rows]!r}. "
            f"A cross-join of is_legacy_cva_exempt collapse × netting-sets would "
            f"produce {expected_count * expected_count} rows for a {expected_count}-NS book. "
            "Single-NS (1×1×1) scenarios cannot catch this fan-out. "
            "P8.29 fix: aggregate is_legacy_cva_exempt keyed by netting_set_id "
            "before the per-NS add-on computation."
        )

    def test_two_ns_legacy_ns_has_positive_transitional_add_on(
        self, two_ns_ccr_rows: list[dict]
    ) -> None:
        """
        NS-NFC-ADDON-01 (legacy=True) in the 2-NS book: transitional_add_on > 0.

        This is the LOAD-BEARING RED assertion for the 2-NS guard.
        On the unfixed engine the column is absent → row.get(...) == None →
        AssertionError: (None is not None) evaluates to False.

        Read defensively via row.get("transitional_add_on").

        References: PRA PS1/26 Art. 274(2A).
        """
        # Arrange: locate the legacy NS row
        legacy_rows = [
            r
            for r in two_ns_ccr_rows
            if r.get("exposure_reference") == f"ccr__{P829_NS_NFC_LEGACY_ID}"
        ]
        assert len(legacy_rows) == 1, (
            f"CCR-ALPHA-ADDON 2-NS guard: expected 1 row for NS {P829_NS_NFC_LEGACY_ID!r}, "
            f"got {len(legacy_rows)}. "
            f"All refs: {[r.get('exposure_reference') for r in two_ns_ccr_rows]!r}."
        )
        row = legacy_rows[0]

        # Assert
        actual_addon = row.get("transitional_add_on")
        assert actual_addon is not None and actual_addon > 0, (
            f"CCR-ALPHA-ADDON 2-NS guard: NS {P829_NS_NFC_LEGACY_ID!r} (legacy=True) "
            f"must have transitional_add_on > 0 at Basel 3.1 @2027-06-30. "
            f"Got transitional_add_on={actual_addon!r}. "
            "The unfixed engine does not emit 'transitional_add_on' → None is not > 0. "
            "P8.29 fix: per-NS any(is_legacy_cva_exempt) collapse must be keyed by "
            "netting_set_id so NS-01 (legacy) gets add-on and NS-02 (non-legacy) does not. "
            "PRA PS1/26 Art. 274(2A)."
        )

    def test_two_ns_nonlegacy_ns_has_zero_transitional_add_on(
        self, two_ns_ccr_rows: list[dict]
    ) -> None:
        """
        NS-NFC-ADDON-02 (legacy=False) in the 2-NS book: transitional_add_on == 0.0.

        Non-legacy NS must not receive add-on.  If the per-NS collapse is
        implemented as a cross-join, the legacy=True flag from NS-01 would
        pollute NS-02, causing this to fail even after the add-on is wired.

        Defensive .get() — None accepted as 0.0.

        References: PRA PS1/26 Art. 274(2A).
        """
        # Arrange: locate the non-legacy NS row
        nonleg_rows = [
            r
            for r in two_ns_ccr_rows
            if r.get("exposure_reference") == f"ccr__{P829_NS_NFC_NONLEG_ID}"
        ]
        assert len(nonleg_rows) == 1, (
            f"CCR-ALPHA-ADDON 2-NS guard: expected 1 row for NS {P829_NS_NFC_NONLEG_ID!r}, "
            f"got {len(nonleg_rows)}. "
            f"All refs: {[r.get('exposure_reference') for r in two_ns_ccr_rows]!r}."
        )
        row = nonleg_rows[0]

        # Assert
        actual_addon = row.get("transitional_add_on")
        assert actual_addon is None or actual_addon == pytest.approx(0.0, abs=1e-9), (
            f"CCR-ALPHA-ADDON 2-NS guard: NS {P829_NS_NFC_NONLEG_ID!r} (legacy=False) "
            f"must have transitional_add_on == 0.0 or absent. "
            f"Got {actual_addon!r}. "
            "If a cross-join leaks legacy=True from NS-01 to NS-02, this fails post-fix. "
            "PRA PS1/26 Art. 274(2A)."
        )
