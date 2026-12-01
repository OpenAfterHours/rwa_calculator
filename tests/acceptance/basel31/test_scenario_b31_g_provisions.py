"""
Basel 3.1 Group G: Provisions & Impairments Acceptance Tests.

These tests validate that the production RWA calculator correctly handles
provisions under SA and EL shortfall/excess under F-IRB when running with
Basel 3.1 configuration (PRA PS1/26).

Key Basel 3.1 Differences for Provision Treatment:
- SA provision deduction: unchanged (SCRA reduces EAD before CCF)
- F-IRB supervisory LGD: 40% senior unsecured (was 45%, CRE32.9)
- Expected loss: PD x LGD x EAD — lower LGD reduces EL, changing shortfall/excess
- No 1.06 scaling factor: ~5.7% lower RWA on IRB exposures
- No supporting factor: SF=1.0 for all exposures

Why these tests matter:
    Provisions bridge credit loss accounting (IFRS 9) and capital requirements.
    Under Basel 3.1, the reduced F-IRB LGD (40% vs 45%) directly reduces
    expected loss, which changes the EL shortfall/excess calculation:
    - G2: EL drops from £45k (CRR) to £40k (B31), reducing shortfall from £15k to £10k
    - G3: EL drops from £11.25k (CRR) to £10k (B31), increasing excess from £38.75k to £40k
    The provision deduction mechanism itself (CRR Art 110) is unchanged.

Regulatory References:
- CRE20: SA exposure values (provision deduction unchanged)
- CRE31-32: IRB risk weight formula
- CRE32.9: Revised F-IRB supervisory LGD (40% senior unsecured)
- CRE35.1-3: Expected loss calculation
- CRR Art. 62(d): Excess provisions as T2 capital (capped at 0.6% IRB RWA)
- CRR Art. 110: Specific provisions reduce SA exposure value
- CRR Art. 158-159: EL shortfall treatment
"""

from __future__ import annotations

from typing import Any

import polars as pl
import pytest

from tests.acceptance.basel31.conftest import (
    assert_ead_match,
    assert_rwa_within_tolerance,
    get_result_for_exposure,
)

# Mapping of scenario IDs to exposure references in fixtures
# Same exposures as CRR-G: the framework config drives different IRB results
SCENARIO_EXPOSURE_MAP = {
    "B31-G1": "LOAN_PROV_G1",
    "B31-G2": "LOAN_PROV_G2",
    "B31-G3": "LOAN_PROV_G3",
}


class TestB31GroupG_Provisions:
    """
    Basel 3.1 Provisions acceptance tests.

    Each test runs fixture data through the production calculator with
    Basel 3.1 config and compares output against expected values.
    """

    def test_b31_g1_sa_with_specific_provision(
        self,
        pipeline_results_df: pl.DataFrame,
        expected_outputs_dict: dict[str, dict[str, Any]],
    ) -> None:
        """
        B31-G1: SA exposure with specific provision reduces EAD.

        Input: £1M gross exposure, £50k specific provision (SCRA)
        Expected: Net EAD = £950k, RW = 100%, RWA = £950k

        Provision deduction mechanism is identical under CRR and Basel 3.1.
        The SCRA reduces EAD before CCF application (CRR Art 110).
        """
        expected = expected_outputs_dict["B31-G1"]
        exposure_ref = SCENARIO_EXPOSURE_MAP["B31-G1"]

        result = get_result_for_exposure(pipeline_results_df, exposure_ref)

        if result is None:
            pytest.skip(f"Fixture data not available for {exposure_ref}")

        assert_ead_match(
            result["ead_final"],
            expected["ead"],
            scenario_id="B31-G1",
        )
        assert_rwa_within_tolerance(
            result["rwa_final"],
            expected["rwa_after_sf"],
            scenario_id="B31-G1",
        )

    def test_b31_g2_irb_el_shortfall(
        self,
        firb_results_df: pl.DataFrame,
        expected_outputs_dict: dict[str, dict[str, Any]],
    ) -> None:
        """
        B31-G2: F-IRB EL shortfall — provisions less than expected loss.

        Input: £5M exposure, PD 2%, LGD 40% (B31), provisions £30k
        Expected: EL = £40k (0.02 x 0.40 x 5M), shortfall = £10k

        Under CRR, EL was £45k (0.02 x 0.45 x 5M), shortfall was £15k.
        The Basel 3.1 LGD reduction directly reduces the EL shortfall,
        meaning less CET1/T2 deduction for the same provision level.
        """
        expected = expected_outputs_dict["B31-G2"]
        exposure_ref = SCENARIO_EXPOSURE_MAP["B31-G2"]

        result = get_result_for_exposure(firb_results_df, exposure_ref)

        if result is None:
            pytest.skip(f"Fixture data not available for {exposure_ref}")

        assert_rwa_within_tolerance(
            result["rwa"],
            expected["rwa_after_sf"],
            scenario_id="B31-G2",
        )

    def test_b31_g3_irb_el_excess(
        self,
        firb_results_df: pl.DataFrame,
        expected_outputs_dict: dict[str, dict[str, Any]],
    ) -> None:
        """
        B31-G3: F-IRB EL excess — provisions exceed expected loss.

        Input: £5M exposure, PD 0.5%, LGD 40% (B31), provisions £50k
        Expected: EL = £10k (0.005 x 0.40 x 5M), excess = £40k

        Under CRR, EL was £11.25k (0.005 x 0.45 x 5M), excess was £38.75k.
        T2 credit capped at 0.6% of IRB RWA = £13,919 (was £22,137 under CRR).
        The lower cap reflects the lower IRB RWA under Basel 3.1.
        """
        expected = expected_outputs_dict["B31-G3"]
        exposure_ref = SCENARIO_EXPOSURE_MAP["B31-G3"]

        result = get_result_for_exposure(firb_results_df, exposure_ref)

        if result is None:
            pytest.skip(f"Fixture data not available for {exposure_ref}")

        assert_rwa_within_tolerance(
            result["rwa"],
            expected["rwa_after_sf"],
            scenario_id="B31-G3",
        )


class TestB31GroupG_FrameworkDifferences:
    """
    Cross-framework structural validation tests.

    These tests verify Basel 3.1-specific behavioral changes for
    provision treatment without comparing exact values.
    """

    def test_b31_g1_provision_reduces_ead(
        self,
        pipeline_results_df: pl.DataFrame,
    ) -> None:
        """Verify SA provision deduction reduces EAD from £1M to £950k."""
        result = get_result_for_exposure(pipeline_results_df, "LOAN_PROV_G1")
        if result is None:
            pytest.skip("LOAN_PROV_G1 not in results")

        assert result["ead_final"] == pytest.approx(950_000.0, rel=0.001), (
            f"B31-G1: EAD should be 950k after 50k provision, got {result['ead_final']}"
        )
        assert result["provision_allocated"] == pytest.approx(50_000.0, rel=0.001), (
            f"B31-G1: Provision allocated should be 50k, got {result['provision_allocated']}"
        )

    def test_b31_g2_irb_expected_loss_uses_b31_lgd(
        self,
        firb_results_df: pl.DataFrame,
    ) -> None:
        """Verify F-IRB EL uses Basel 3.1 LGD (40%, not CRR 45%).

        EL = PD x LGD x EAD = 0.02 x 0.40 x 5M = £40,000
        Under CRR: 0.02 x 0.45 x 5M = £45,000
        """
        result = get_result_for_exposure(firb_results_df, "LOAN_PROV_G2")
        if result is None:
            pytest.skip("LOAN_PROV_G2 not in F-IRB results")

        el = result.get("expected_loss", 0)
        assert el == pytest.approx(40_000.0, rel=0.01), (
            f"B31-G2: EL should be 40k (PD 2% × LGD 40% × 5M), got {el}"
        )

    def test_b31_g3_irb_expected_loss_uses_b31_lgd(
        self,
        firb_results_df: pl.DataFrame,
    ) -> None:
        """Verify F-IRB EL uses Basel 3.1 LGD for G3 scenario.

        EL = PD x LGD x EAD = 0.005 x 0.40 x 5M = £10,000
        Under CRR: 0.005 x 0.45 x 5M = £11,250
        """
        result = get_result_for_exposure(firb_results_df, "LOAN_PROV_G3")
        if result is None:
            pytest.skip("LOAN_PROV_G3 not in F-IRB results")

        el = result.get("expected_loss", 0)
        assert el == pytest.approx(10_000.0, rel=0.01), (
            f"B31-G3: EL should be 10k (PD 0.5% × LGD 40% × 5M), got {el}"
        )

    def test_b31_g_irb_provisions_not_deducted_from_ead(
        self,
        firb_results_df: pl.DataFrame,
    ) -> None:
        """Verify IRB provisions are tracked but NOT deducted from EAD.

        Under both CRR and Basel 3.1, IRB provisions are compared to EL
        for capital adjustment — they don't reduce EAD directly.
        """
        for ref in ["LOAN_PROV_G2", "LOAN_PROV_G3"]:
            result = get_result_for_exposure(firb_results_df, ref)
            if result is None:
                continue
            assert result["ead_final"] == pytest.approx(5_000_000.0, rel=0.001), (
                f"{ref}: IRB EAD should be 5M (provisions don't reduce EAD), "
                f"got {result['ead_final']}"
            )
            assert result["provision_deducted"] == pytest.approx(0.0, abs=0.01), (
                f"{ref}: IRB provision_deducted should be 0 (tracked only), "
                f"got {result['provision_deducted']}"
            )

    def test_b31_g_no_supporting_factor(
        self,
        firb_results_df: pl.DataFrame,
        pipeline_results_df: pl.DataFrame,
    ) -> None:
        """Verify no supporting factor applied under Basel 3.1."""
        # Check SA exposure
        sa_result = get_result_for_exposure(pipeline_results_df, "LOAN_PROV_G1")
        if sa_result is not None:
            sf = sa_result.get("supporting_factor", 1.0)
            assert sf == pytest.approx(1.0, abs=0.0001), f"B31-G1: SF should be 1.0, got {sf}"
        # Check IRB exposures
        for ref in ["LOAN_PROV_G2", "LOAN_PROV_G3"]:
            result = get_result_for_exposure(firb_results_df, ref)
            if result is None:
                continue
            sf = result.get("supporting_factor", 1.0)
            assert sf == pytest.approx(1.0, abs=0.0001), (
                f"{ref}: SF should be 1.0 under Basel 3.1, got {sf}"
            )

    def test_b31_g2_supervisory_lgd_40pct(
        self,
        firb_results_df: pl.DataFrame,
    ) -> None:
        """Verify F-IRB supervisory LGD is 40% (Basel 3.1) not 45% (CRR)."""
        result = get_result_for_exposure(firb_results_df, "LOAN_PROV_G2")
        if result is None:
            pytest.skip("LOAN_PROV_G2 not in F-IRB results")

        lgd = result.get("lgd")
        assert lgd is not None and lgd == pytest.approx(0.40, abs=0.01), (
            f"B31-G2: Senior unsecured LGD should be 40% under Basel 3.1, got {lgd}"
        )


class TestB31GroupG_ELShortfallExcess:
    """
    Basel 3.1 EL shortfall/excess column validation.

    Verifies that the production pipeline computes per-exposure
    el_shortfall and el_excess columns correctly under Basel 3.1.
    The lower LGD (40% vs 45%) reduces EL, changing the
    shortfall/excess balance compared to CRR.

    References:
    - CRE35.1-3: Expected loss calculation
    - CRE32.9: Revised F-IRB supervisory LGD (40%)
    - CRR Art. 159: EL shortfall treatment
    - CRR Art. 62(d): Excess provisions as T2 capital
    """

    def test_b31_g2_el_shortfall_column(
        self,
        firb_results_df: pl.DataFrame,
    ) -> None:
        """
        B31-G2: el_shortfall = max(0, EL - provisions) = 40k - 30k = 10k.

        EL = PD(2%) x LGD(40%) x EAD(5M) = 40,000 (CRR: 45,000)
        Provisions = 30,000
        Shortfall = 10,000 (CRR: 15,000) — 33% lower due to LGD reduction
        """
        result = get_result_for_exposure(firb_results_df, "LOAN_PROV_G2")
        if result is None:
            pytest.skip("LOAN_PROV_G2 not in F-IRB results")

        assert "el_shortfall" in result, "el_shortfall column missing from IRB results"
        assert result["el_shortfall"] == pytest.approx(10_000.0, rel=0.01), (
            f"B31-G2: el_shortfall should be 10,000 (EL 40k - prov 30k), "
            f"got {result['el_shortfall']}"
        )

    def test_b31_g2_el_excess_is_zero(
        self,
        firb_results_df: pl.DataFrame,
    ) -> None:
        """B31-G2: el_excess should be zero when EL > provisions."""
        result = get_result_for_exposure(firb_results_df, "LOAN_PROV_G2")
        if result is None:
            pytest.skip("LOAN_PROV_G2 not in F-IRB results")

        assert "el_excess" in result, "el_excess column missing from IRB results"
        assert result["el_excess"] == pytest.approx(0.0, abs=0.01), (
            f"B31-G2: el_excess should be 0 (EL > provisions), got {result['el_excess']}"
        )

    def test_b31_g3_el_excess_column(
        self,
        firb_results_df: pl.DataFrame,
    ) -> None:
        """
        B31-G3: el_excess = max(0, provisions - EL) = 50k - 10k = 40k.

        EL = PD(0.5%) x LGD(40%) x EAD(5M) = 10,000 (CRR: 11,250)
        Provisions = 50,000
        Excess = 40,000 (CRR: 38,750) — higher excess due to lower EL
        """
        result = get_result_for_exposure(firb_results_df, "LOAN_PROV_G3")
        if result is None:
            pytest.skip("LOAN_PROV_G3 not in F-IRB results")

        assert "el_excess" in result, "el_excess column missing from IRB results"
        assert result["el_excess"] == pytest.approx(40_000.0, rel=0.01), (
            f"B31-G3: el_excess should be 40,000 (prov 50k - EL 10k), got {result['el_excess']}"
        )

    def test_b31_g3_el_shortfall_is_zero(
        self,
        firb_results_df: pl.DataFrame,
    ) -> None:
        """B31-G3: el_shortfall should be zero when provisions > EL."""
        result = get_result_for_exposure(firb_results_df, "LOAN_PROV_G3")
        if result is None:
            pytest.skip("LOAN_PROV_G3 not in F-IRB results")

        assert "el_shortfall" in result, "el_shortfall column missing from IRB results"
        assert result["el_shortfall"] == pytest.approx(0.0, abs=0.01), (
            f"B31-G3: el_shortfall should be 0 (provisions > EL), got {result['el_shortfall']}"
        )

    def test_b31_g2_shortfall_lower_than_crr(
        self,
        firb_results_df: pl.DataFrame,
    ) -> None:
        """B31-G2: Shortfall should be lower than CRR due to LGD 40% vs 45%.

        CRR shortfall: 45k - 30k = 15k
        B31 shortfall: 40k - 30k = 10k (33% lower)
        """
        result = get_result_for_exposure(firb_results_df, "LOAN_PROV_G2")
        if result is None:
            pytest.skip("LOAN_PROV_G2 not in F-IRB results")

        crr_shortfall = 15_000.0  # Known CRR value
        assert result["el_shortfall"] < crr_shortfall, (
            f"B31-G2: Shortfall ({result['el_shortfall']}) should be less than "
            f"CRR shortfall ({crr_shortfall}) due to lower LGD"
        )


class TestB31GroupG_PortfolioELSummary:
    """
    Basel 3.1 portfolio-level EL summary acceptance tests.

    Validates T2 credit cap (CRR Art. 62(d)) and deduction split (CRR Art. 159)
    using the Basel 3.1 F-IRB pipeline results with LGD=40%.
    """

    def test_el_summary_populated(self, firb_pipeline_results) -> None:
        """The aggregated bundle should contain a portfolio-level EL summary."""
        assert firb_pipeline_results.el_summary is not None, (
            "el_summary should be populated when IRB results have EL columns"
        )

    def test_el_shortfall_pool_aggregate_nets_to_zero(self, firb_pipeline_results) -> None:
        """B31-G portfolio EL shortfall nets to zero at pool-aggregate grain (P1.221).

        The B31 F-IRB book is a mixed-sign non-defaulted pool: many rows are
        over-provisioned (EL < provisions) while others are under-provisioned
        (EL > provisions). CRR Art. 159(3) / PS1/26 Art. 159 (CRE35.4) net the
        AGGREGATE pool EL against the AGGREGATE Pool B — not the per-row
        max(0, EL_i - B_i) then summed — so the netted value is distinguishable
        from the per-row path (this pool is emphatically mixed-sign).

        Derivation (combined IRB + slotting EL sources — ``firb_pipeline_results``
        ``irb_results`` and ``slotting_results`` — grouped by ``is_defaulted``;
        AVA and other_own_funds_reductions are zero across the whole book):

            Non-defaulted pool (58 F-IRB rows + 9 slotting rows = 67):
                IRB      A_irb  = 383,364.9133618003   B_irb  = 1,668,571.4285714286
                Slotting A_slot = 740,000.0            B_slot = 0.0
                A = ΣEL     = 1,123,364.9133618003
                B = Σpool_b = 1,668,571.4285714286
                nd_shortfall = max(0, A - B) = 0.0
                nd_excess    = max(0, B - A) = 545,206.5152096283

            (A_slot rose by 80,000 with P1.204: PS1/26 Art. 153(5)(d) column A / C is
            a firm election and this config makes none, so the two short-dated
            non-HVCRE legs take column B / D and, by Art. 158(6), the matching
            Table B cell — LOAN_SL_PF_003 Strong 10,000,000 x 0.4% (was column A,
            0%) = +40,000 and LOAN_SL_PF_004 Good 10,000,000 x 0.8% (was column C,
            0.4%) = +40,000. The short HVCRE legs' EL is flat at 0.4% and does not
            move.)

            (A_slot fell by 20,000 with review IV-02 / RG-01: LOAN_SL_HVCRE_TABLE1_FIX
            — HVCRE strong, 5,000,000, slotting EL 0.4% = 20,000 — has no internal
            rating, so no model_id and no model permission row applies to it. PS1/26
            Art. 147A(1)(c) forces IPRE / HVCRE onto slotting only where an IRB
            permission covers the exposure (Art. 107(1)), so the row is now
            standardised and carries no slotting EL. It was force-slotted before.)

            (A_irb rose by 159.10 vs the pre-P1.237 figure: an other-listed equity
            collateral row on a subordinated F-IRB obligor now takes the correct 30%
            haircut, not the anti-conservative 20% main-index default, raising that
            row's EAD and hence its EL. B (provisions) is unchanged. It rose by a
            further 800.00, and the pool by one row, with review finding CM-01: the
            uncommitted ``FAC_CORP_UNCOMMIT_001`` now emits its UCC undrawn row,
            EAD 200,000 at the Table A1 row (7) 10%, EL 800.00, no provision.)

            (A_irb then fell by 72.581846 with review CL-11: LOAN_INST_UK_001's
            COLL_GILT_002 is a ``bond`` with issuer_type "sovereign", CQS 1. It was
            categorised "other" and, being IRB-attested, given the other-physical
            LGDS 25%; it is now financial collateral at LGDS 0% (PS1/26 Art. 230(2)
            "Financial collateral 0%"), as ``government_bond`` always was. Its ES is
            unchanged (580,645, the bond haircut already applied), so LGD* goes
            0.40 - 0.15 x ES/E = 0.398258 -> 0.40 - 0.40 x ES/E = 0.395355, and EL =
            0.0005 x 50,000,000 x LGD goes 9,956.450892 -> 9,883.869046.)
            Defaulted pool: 0 rows -> C = D = 0 -> d_shortfall = d_excess = 0

            art_159_3_applies = (nd_shortfall>0) and (d_excess>0)
                              = (0>0) and (0>0) = False -> combined branch:
            total_el_shortfall = nd_shortfall + d_shortfall = 0.0

        The pre-fix per-row-then-sum path instead reports 983,035.00 (it floors
        and sums each under-provisioned row's shortfall independently, never
        letting the over-provisioned rows in the same pool absorb it; 982,235.00
        before the CM-01 row's unprovisioned 800.00 joined the pool).
        """
        el = firb_pipeline_results.el_summary
        if el is None:
            pytest.skip("el_summary not available")
        assert float(el.total_el_shortfall) == pytest.approx(0.0, abs=1e-6), (
            "Portfolio el_shortfall should net to 0.00 at pool-aggregate grain "
            f"(non-defaulted pool is net over-provisioned), got {el.total_el_shortfall:,.2f}"
        )

    def test_el_excess_pool_aggregate_netted(self, firb_pipeline_results) -> None:
        """B31-G portfolio EL excess equals the pool-aggregate netted value (P1.221).

        Same aggregate ingredients as ``test_el_shortfall_pool_aggregate_nets_to_zero``:

            Non-defaulted: nd_excess = max(0, B - A)
                         = 1,668,571.4285714286 - 1,123,364.9133618003
                         = 545,206.5152096283
            Defaulted:     d_excess = 0

            art_159_3_applies = False -> combined branch:
            total_el_excess = nd_excess + d_excess = 545,206.5152096283

        A moved by +80,000.00 with P1.204 (the Art. 153(5)(d) election is not made,
        so the short-dated Strong / Good slotting legs carry column B / D EL — see
        the shortfall test above); before it the excess was 625,206.52.

        A moved by +800.00 with review finding CM-01: the uncommitted facility
        ``FAC_CORP_UNCOMMIT_001`` (limit 2,000,000, committed=False) now emits
        its UCC undrawn row - PS1/26 Table A1 row (7) 10%, so EAD 200,000 - whose
        F-IRB EL (PD 1% x LGD 40% x 200,000) is exactly 800.00. Review IV-02 /
        RG-01 then took the unpermissioned LOAN_SL_HVCRE_TABLE1_FIX off slotting,
        and its 20,000 slotting EL left A, and review CL-11 lowered A_irb by
        72.58 (a sovereign CQS 1 ``bond`` now takes financial-collateral LGDS 0%).
        Before all three, A was 1,062,637.4952081942
        and the excess 605,933.93.

        The pre-fix per-row-then-sum path instead reports 1,581,112.64 (each
        over-provisioned row's excess is floored and summed independently, so
        the under-provisioned rows' shortfalls never reduce the pool excess).
        """
        el = firb_pipeline_results.el_summary
        if el is None:
            pytest.skip("el_summary not available")
        assert float(el.total_el_excess) == pytest.approx(545_206.5152096283, rel=1e-6), (
            "Portfolio el_excess should be the pool-aggregate netted value "
            f"545,206.52 (non-defaulted pool: B - A), got {el.total_el_excess:,.2f}"
        )

    def test_t2_credit_cap_is_point_six_pct(self, firb_pipeline_results) -> None:
        """The T2 credit cap is 0.6% of the IRB + slotting own RWEA (Art. 62(d)), P1.385.

        Own Funds (CRR) Part Art. 62(d): "up to 0,6% of risk-weighted exposure
        amounts calculated under Chapter 3 of Title II of Part Three CRR" - the
        58 F-IRB legs' pre-floor ``rwa_final`` (86,980,862.00) plus the 9 slotting
        legs' (67,000,000.00) = 153,980,862.00, cap 923,885.17.

        This test used to assert ``cap == total_irb_rwa x 0.006``, which held at
        0 == 0: the base summed ``rwa_post_factor``, a typed null on every sealed
        Basel 3.1 IRB and slotting row, so the cap - and IRB T2 - was 0 on every
        Basel 3.1 run (pre-fix: total_irb_rwa 0.0, t2_credit_cap 0.0).
        """
        el = firb_pipeline_results.el_summary
        assert el is not None
        branch_rwea = sum(
            float(frame.collect()["rwa_final"].sum())
            for frame in (firb_pipeline_results.irb_results, firb_pipeline_results.slotting_results)
        )
        assert (float(el.total_irb_rwa), float(el.t2_credit_cap)) == (
            pytest.approx(branch_rwea, rel=1e-9),
            pytest.approx(0.006 * branch_rwea, rel=1e-9),
        )
        assert float(el.t2_credit_cap) == pytest.approx(923_885.1720299119, rel=1e-6)

    def test_t2_credit_is_the_uncapped_excess(self, firb_pipeline_results) -> None:
        """T2 credit = min(excess 545,206.52, cap 923,885.17) = 545,206.52 (P1.385).

        The cap does not bind here, so the whole Art. 159(3)(d) net excess is
        IRB T2. Pre-fix 0.0 (the zero cap clamped it), which the old relative
        assertion ``t2_credit <= t2_credit_cap`` passed as 0 <= 0.
        """
        el = firb_pipeline_results.el_summary
        assert el is not None
        assert float(el.t2_credit) == pytest.approx(545_206.5152096283, rel=1e-6)

    def test_of_adj_carries_the_irb_t2_credit(self, firb_pipeline_results) -> None:
        """OF-ADJ = 12.5 x (IRB T2 - IRB CET1 - GCRA + SA T2) = 12.5 x 545,206.52 (P1.385).

        PS1/26 Art. 92(2A). There is no shortfall (IRB CET1 0) and no GCRA or SA T2 in
        the config, so OF-ADJ = 6,815,081.44 (pre-fix 0.0). The floor threshold is
        ``x x S-TREA + OF-ADJ``, with S-TREA READ FROM THE SUMMARY, not pinned.

        The engine's S-TREA on this book (452,084,223.42 today) is NOT a derived
        figure. It is the SA-equivalent ``sa_rwa = ead_final x SA RW``, and on the
        F-IRB legs ``ead_final`` is gross of the 1,643,571.43 of specific
        provisions those legs carry. Art. 92(3A)(b)(ii), read with Art.
        111(1)(a), nets them. This is a known conservative deviation that predates
        P1.385 and is owned by P1.474. When that item lands, S-TREA and the
        threshold move, and this test must stay green. Today the threshold reads
        278,065,615.49 (pre-fix 271,250,534.05). The floor does not bind on this book
        (U-TREA 335,530,296.41), so TREA does not move.
        """
        summary = firb_pipeline_results.output_floor_summary
        assert summary is not None
        assert summary.floor_pct == pytest.approx(0.60)
        assert (summary.irb_t2_credit, summary.of_adj, summary.floor_threshold) == (
            pytest.approx(545_206.5152096283, rel=1e-6),
            pytest.approx(6_815_081.440120353, rel=1e-6),
            pytest.approx(0.60 * summary.s_trea + 6_815_081.440120353, rel=1e-9),
        )

    def test_deduction_full_cet1(self, firb_pipeline_results) -> None:
        """EL shortfall deducted 100% from CET1 per Art. 36(1)(d), Art. 159."""
        el = firb_pipeline_results.el_summary
        if el is None:
            pytest.skip("el_summary not available")
        assert float(el.cet1_deduction) == pytest.approx(float(el.total_el_shortfall), rel=1e-6)
        assert float(el.t2_deduction) == pytest.approx(0.0, abs=1e-6)


class TestB31GroupG_ParameterizedValidation:
    """
    Parametrized tests to validate expected outputs structure.
    These tests run without the production calculator.
    """

    def test_all_b31_g_scenarios_exist(
        self,
        expected_outputs_dict: dict[str, dict[str, Any]],
    ) -> None:
        """Verify all B31-G scenarios exist in expected outputs."""
        expected_ids = ["B31-G1", "B31-G2", "B31-G3"]
        for scenario_id in expected_ids:
            assert scenario_id in expected_outputs_dict, (
                f"Missing expected output for {scenario_id}"
            )

    def test_b31_g1_uses_sa_approach(
        self,
        expected_outputs_dict: dict[str, dict[str, Any]],
    ) -> None:
        """Verify B31-G1 (SA provision) uses SA approach."""
        scenario = expected_outputs_dict["B31-G1"]
        assert scenario["approach"] == "SA", "B31-G1 should use SA approach"

    def test_b31_g2_g3_use_firb_approach(
        self,
        expected_outputs_dict: dict[str, dict[str, Any]],
    ) -> None:
        """Verify B31-G2 and G3 (EL shortfall/excess) use F-IRB approach."""
        for scenario_id in ["B31-G2", "B31-G3"]:
            scenario = expected_outputs_dict[scenario_id]
            assert scenario["approach"] == "F-IRB", f"{scenario_id} should use F-IRB approach"

    def test_b31_g_irb_scenarios_have_expected_loss(
        self,
        expected_outputs_dict: dict[str, dict[str, Any]],
    ) -> None:
        """Verify IRB provision scenarios have expected loss calculated."""
        for scenario_id in ["B31-G2", "B31-G3"]:
            scenario = expected_outputs_dict[scenario_id]
            assert scenario["expected_loss"] is not None, f"{scenario_id} should have expected loss"
            assert scenario["expected_loss"] > 0, (
                f"{scenario_id} should have positive expected loss"
            )

    def test_b31_g_irb_lgd_is_40pct(
        self,
        expected_outputs_dict: dict[str, dict[str, Any]],
    ) -> None:
        """Verify F-IRB scenarios use Basel 3.1 supervisory LGD 40%."""
        for scenario_id in ["B31-G2", "B31-G3"]:
            scenario = expected_outputs_dict[scenario_id]
            assert scenario["lgd"] == pytest.approx(0.40, abs=0.001), (
                f"{scenario_id}: LGD should be 0.40 (Basel 3.1 senior unsecured)"
            )

    def test_b31_g_supporting_factor_disabled(
        self,
        b31_g_scenarios: list[dict[str, Any]],
    ) -> None:
        """Verify all B31-G scenarios have SF=1.0 (disabled under Basel 3.1)."""
        for scenario in b31_g_scenarios:
            sf = scenario["supporting_factor"]
            assert sf == pytest.approx(1.0, abs=1e-10), (
                f"Scenario {scenario['scenario_id']}: SF should be 1.0, got {sf}"
            )
            assert scenario["rwa_before_sf"] == pytest.approx(
                scenario["rwa_after_sf"], rel=0.001
            ), (
                f"Scenario {scenario['scenario_id']}: RWA before/after SF "
                f"should be equal when SF=1.0"
            )
