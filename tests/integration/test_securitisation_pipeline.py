"""End-to-end pipeline tests for the securitisation pool allocation feature.

Covers SEC-01 ... SEC-08 from the implementation plan -- the full pipeline
runs with a hand-built RawDataBundle and a ``securitisation_allocations``
input frame; assertions verify the carved-out behaviour at the aggregator.

References:
- CRR Art. 109, Art. 244-246
- PRA PS1/26 Art. 147A(1)(j)
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.edges import RAW_TABLE_EDGES, reseal_with, seal
from rwa_calc.contracts.errors import (
    ERROR_SEC_FULLY_SECURITISED,
    ERROR_SEC_NO_SIGNIFICANT_RISK_TRANSFER,
    ERROR_SEC_OVER_ALLOCATED,
    ERROR_SEC_UNKNOWN_REFERENCE,
)
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.pillar3.generator import Pillar3Generator
from tests.fixtures.raw_bundle import make_raw_bundle

_REPORTING_DATE = date(2025, 12, 31)
_VALUE_DATE = date(2024, 1, 1)
_MATURITY_DATE = date(2029, 12, 31)


# ---------------------------------------------------------------------------
# Minimal fixture builders
# ---------------------------------------------------------------------------


def _counterparty_row() -> dict:
    """Single corporate counterparty CP1, unrated -> 100% RW under SA."""
    return {
        "counterparty_reference": ["CP1"],
        "counterparty_name": ["Test Corp"],
        "entity_type": ["corporate"],
        "country_code": ["GB"],
        "annual_revenue": [200_000_000.0],
        "total_assets": [None],
        "default_status": [False],
        "sector_code": [None],
        "apply_fi_scalar": [None],
        "is_managed_as_retail": [False],
        "is_natural_person": [False],
        "is_social_housing": [False],
        "is_financial_sector_entity": [False],
        "scra_grade": [None],
        "is_investment_grade": [None],
        "is_ccp_client_cleared": [False],
        "borrower_income_currency": [None],
        "sovereign_cqs": [None],
        "local_currency": [None],
        "institution_cqs": [None],
    }


def _empty_facility_frame() -> pl.LazyFrame:
    return pl.LazyFrame(
        schema={
            "facility_reference": pl.String,
            "counterparty_reference": pl.String,
            "limit": pl.Float64,
            "committed": pl.Boolean,
            "currency": pl.String,
            "value_date": pl.Date,
            "maturity_date": pl.Date,
        }
    )


def _empty_facility_mapping_frame() -> pl.LazyFrame:
    return pl.LazyFrame(
        schema={
            "parent_facility_reference": pl.String,
            "child_reference": pl.String,
            "child_type": pl.String,
        }
    )


def _empty_lending_mapping_frame() -> pl.LazyFrame:
    return pl.LazyFrame(
        schema={
            "parent_counterparty_reference": pl.String,
            "child_counterparty_reference": pl.String,
        }
    )


def _loans(loans: list[dict]) -> pl.LazyFrame:
    """Build a loans LazyFrame from a list of dicts.

    Each dict needs ``loan_reference`` and ``drawn_amount``; everything else
    defaults via the schema.
    """
    rows = {
        "loan_reference": [],
        "product_type": [],
        "book_code": [],
        "counterparty_reference": [],
        "value_date": [],
        "maturity_date": [],
        "currency": [],
        "drawn_amount": [],
        "interest": [],
        "lgd": [],
        "lgd_unsecured": [],
        "has_sufficient_collateral_data": [],
        "beel": [],
        "seniority": [],
        "is_payroll_loan": [],
        "is_buy_to_let": [],
        "has_one_day_maturity_floor": [],
        "netting_agreement_reference": [],
        "due_diligence_performed": [],
        "due_diligence_override_rw": [],
    }
    for loan in loans:
        rows["loan_reference"].append(loan["loan_reference"])
        rows["product_type"].append("term_loan")
        rows["book_code"].append("BANK")
        rows["counterparty_reference"].append(loan.get("counterparty_reference", "CP1"))
        rows["value_date"].append(_VALUE_DATE)
        rows["maturity_date"].append(_MATURITY_DATE)
        rows["currency"].append("GBP")
        rows["drawn_amount"].append(loan["drawn_amount"])
        rows["interest"].append(0.0)
        rows["lgd"].append(0.45)
        rows["lgd_unsecured"].append(0.45)
        rows["has_sufficient_collateral_data"].append(True)
        rows["beel"].append(None)
        rows["seniority"].append("senior")
        rows["is_payroll_loan"].append(False)
        rows["is_buy_to_let"].append(False)
        rows["has_one_day_maturity_floor"].append(False)
        rows["netting_agreement_reference"].append(None)
        rows["due_diligence_performed"].append(None)
        rows["due_diligence_override_rw"].append(None)
    return pl.LazyFrame(rows)


def _allocs(rows: list[dict]) -> pl.LazyFrame:
    """Build a securitisation_allocations LazyFrame."""
    return pl.LazyFrame(
        {
            "exposure_reference": [r["exposure_reference"] for r in rows],
            "exposure_type": [r.get("exposure_type", "loan") for r in rows],
            "pool_reference": [r["pool_reference"] for r in rows],
            "allocation_pct": [r["allocation_pct"] for r in rows],
            "significant_risk_transfer": [True] * len(rows),
            "no_retained_positions": [True] * len(rows),
        }
    )


def _bundle(loans: list[dict], allocs: pl.LazyFrame | None = None) -> RawDataBundle:
    return make_raw_bundle(
        counterparties=pl.LazyFrame(_counterparty_row()),
        facilities=_empty_facility_frame(),
        loans=_loans(loans),
        facility_mappings=_empty_facility_mapping_frame(),
        lending_mappings=_empty_lending_mapping_frame(),
        securitisation_allocations=allocs,
    )


def _crr_config() -> CalculationConfig:
    return CalculationConfig.crr(
        reporting_date=_REPORTING_DATE, permission_mode=PermissionMode.STANDARDISED
    )


def _run(bundle: RawDataBundle, config: CalculationConfig | None = None):
    return PipelineOrchestrator().run_with_data(bundle, config or _crr_config())


# ---------------------------------------------------------------------------
# SEC-01 ... SEC-08
# ---------------------------------------------------------------------------


def test_sec_01_fully_securitised_loan_zero_standard_rwa() -> None:
    """SEC-01: £1m loan, 100% to pool A -> standard RWA = £0."""
    bundle = _bundle(
        loans=[{"loan_reference": "L001", "drawn_amount": 1_000_000.0}],
        allocs=_allocs(
            [{"exposure_reference": "L001", "pool_reference": "POOL_A", "allocation_pct": 1.0}]
        ),
    )
    result = _run(bundle)

    # The on-balance-sheet view (after residual multiplier) has zero EAD/RWA.
    df = result.results.collect()
    row = df.filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    assert row["ead_final"] == pytest.approx(0.0)
    assert row["rwa_final"] == pytest.approx(0.0)

    # Pool summary shows the carved-off slice.
    pool = result.securitisation_summary.collect()
    assert pool.height == 1
    pool_row = pool.row(0, named=True)
    assert pool_row["pool_reference"] == "POOL_A"
    assert pool_row["total_ead"] == pytest.approx(1_000_000.0)
    assert pool_row["total_rwa_placeholder"] == pytest.approx(1_000_000.0)

    # SEC005 informational warning surfaces.
    assert any(e.code == ERROR_SEC_FULLY_SECURITISED for e in result.errors)


def test_sec_02_half_securitised_loan() -> None:
    """SEC-02: £1m loan, 50% pool A, 50% residual -> standard RWA = 50% x full."""
    bundle = _bundle(
        loans=[{"loan_reference": "L001", "drawn_amount": 1_000_000.0}],
        allocs=_allocs(
            [{"exposure_reference": "L001", "pool_reference": "POOL_A", "allocation_pct": 0.5}]
        ),
    )
    result = _run(bundle)

    df = result.results.collect()
    row = df.filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    # Unrated corporate -> 100% RW. Residual EAD = 500k. Residual RWA = 500k.
    assert row["ead_final"] == pytest.approx(500_000.0)
    assert row["rwa_final"] == pytest.approx(500_000.0)
    assert row["securitisation_residual_pct"] == pytest.approx(0.5)

    pool_row = result.securitisation_summary.collect().row(0, named=True)
    assert pool_row["total_ead"] == pytest.approx(500_000.0)


def test_sec_03_three_way_split() -> None:
    """SEC-03: 40% pool A + 30% pool B + 30% residual."""
    bundle = _bundle(
        loans=[{"loan_reference": "L001", "drawn_amount": 1_000_000.0}],
        allocs=_allocs(
            [
                {"exposure_reference": "L001", "pool_reference": "POOL_A", "allocation_pct": 0.4},
                {"exposure_reference": "L001", "pool_reference": "POOL_B", "allocation_pct": 0.3},
            ]
        ),
    )
    result = _run(bundle)

    df = result.results.collect()
    row = df.filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    assert row["ead_final"] == pytest.approx(300_000.0)
    assert row["securitisation_residual_pct"] == pytest.approx(0.3)

    pool = result.securitisation_summary.collect().sort("pool_reference")
    rows = {r["pool_reference"]: r for r in pool.iter_rows(named=True)}
    assert rows["POOL_A"]["total_ead"] == pytest.approx(400_000.0)
    assert rows["POOL_B"]["total_ead"] == pytest.approx(300_000.0)


def test_sec_06_residual_equals_pro_rata_via_linearity() -> None:
    """SEC-06: residual_rwa == full_pipeline_rwa * residual_pct.

    Two parallel pipeline runs: one un-securitised, one 60% securitised. The
    residual contribution of the securitised run equals 0.4x the un-securitised
    RWA -- demonstrates the linearity argument that justifies late multiplication.
    """
    # Run 1: un-securitised baseline
    bundle_baseline = _bundle(loans=[{"loan_reference": "L001", "drawn_amount": 1_000_000.0}])
    baseline = _run(bundle_baseline)
    baseline_row = (
        baseline.results.collect().filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    )

    # Run 2: 60% securitised
    bundle_secur = _bundle(
        loans=[{"loan_reference": "L001", "drawn_amount": 1_000_000.0}],
        allocs=_allocs(
            [{"exposure_reference": "L001", "pool_reference": "POOL_A", "allocation_pct": 0.6}]
        ),
    )
    secur = _run(bundle_secur)
    secur_row = (
        secur.results.collect().filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    )

    # Linearity property
    assert secur_row["rwa_final"] == pytest.approx(baseline_row["rwa_final"] * 0.4)
    assert secur_row["ead_final"] == pytest.approx(baseline_row["ead_final"] * 0.4)


def test_sec_07_over_allocation_dq_error() -> None:
    """SEC-07: sum > 1.0 -> SEC001 raised, exposure kept fully on-balance-sheet."""
    bundle = _bundle(
        loans=[{"loan_reference": "L001", "drawn_amount": 1_000_000.0}],
        allocs=_allocs(
            [
                {"exposure_reference": "L001", "pool_reference": "POOL_A", "allocation_pct": 0.7},
                {"exposure_reference": "L001", "pool_reference": "POOL_B", "allocation_pct": 0.5},
            ]
        ),
    )
    result = _run(bundle)

    df = result.results.collect()
    row = df.filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    # Standard RWA = un-securitised value (residual_pct = 1.0).
    assert row["securitisation_residual_pct"] == pytest.approx(1.0)
    assert row["rwa_final"] == pytest.approx(1_000_000.0)

    assert any(e.code == ERROR_SEC_OVER_ALLOCATED for e in result.errors)


def test_sec_08_orphan_reference_dq_warning() -> None:
    """SEC-08: allocation references unknown loan -> warning, row dropped."""
    bundle = _bundle(
        loans=[{"loan_reference": "L001", "drawn_amount": 1_000_000.0}],
        allocs=_allocs(
            [
                {
                    "exposure_reference": "L_ORPHAN",
                    "pool_reference": "POOL_A",
                    "allocation_pct": 0.5,
                },
                {"exposure_reference": "L001", "pool_reference": "POOL_A", "allocation_pct": 0.3},
            ]
        ),
    )
    result = _run(bundle)

    df = result.results.collect()
    row = df.filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    # The valid L001 row honours its 30% allocation.
    assert row["securitisation_residual_pct"] == pytest.approx(0.7)

    assert any(e.code == ERROR_SEC_UNKNOWN_REFERENCE for e in result.errors)


# ---------------------------------------------------------------------------
# Audit + reconciliation
# ---------------------------------------------------------------------------


def test_securitisation_audit_reconciles_parent_ead() -> None:
    """parent_ead = residual_ead + securitised_ead; reconciliation_delta = 0."""
    bundle = _bundle(
        loans=[{"loan_reference": "L001", "drawn_amount": 1_000_000.0}],
        allocs=_allocs(
            [
                {"exposure_reference": "L001", "pool_reference": "POOL_A", "allocation_pct": 0.4},
                {"exposure_reference": "L001", "pool_reference": "POOL_B", "allocation_pct": 0.3},
            ]
        ),
    )
    result = _run(bundle)

    audit = result.securitisation_audit.collect()
    assert audit.height == 1
    row = audit.row(0, named=True)
    assert row["exposure_reference"] == "L001"
    assert row["parent_ead"] == pytest.approx(1_000_000.0)
    assert row["residual_ead"] == pytest.approx(300_000.0)
    assert row["securitised_ead"] == pytest.approx(700_000.0)
    assert row["reconciliation_delta"] == pytest.approx(0.0, abs=1e-6)
    assert row["audit_status"] == "ok"


def test_no_allocations_supplied_means_no_securitisation_outputs() -> None:
    """When no allocations are supplied, summary and audit are None."""
    bundle = _bundle(loans=[{"loan_reference": "L001", "drawn_amount": 1_000_000.0}])
    result = _run(bundle)

    assert result.securitisation_summary is None
    assert result.securitisation_audit is None

    # Standard pipeline still works -- L001 RWA is the unmodified £1m.
    df = result.results.collect()
    row = df.filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    assert row["rwa_final"] == pytest.approx(1_000_000.0)


# ---------------------------------------------------------------------------
# IV-04 -- significant_risk_transfer=False carves nothing out (both regimes)
# ---------------------------------------------------------------------------
#
# CRR Art. 244(1), verbatim: "The originator institution of a traditional
# securitisation may exclude underlying exposures from its calculation of
# risk-weighted exposure amounts and, where relevant, expected loss amounts if
# either of the following conditions is fulfilled: (a) significant credit risk
# associated with the underlying exposures has been transferred to third
# parties; (b) the originator institution applies a 1 250 % risk weight to all
# securitisation positions it holds in the securitisation or deducts these
# securitisation positions from Common Equity Tier 1 items". Art. 245(1) is the
# synthetic twin, and PS1/26 leaves the chapter in CRR (Table A2 row (1)), so the
# rule is the same in both regimes.
#
# Hand calculation: GBP 1,000,000 drawn, unrated non-SME corporate (100% in both
# regimes), allocated 100% to POOL_A.
#   SRT False -> no carve-out -> EAD 1,000,000, RWA 1,000,000, SEC006
#                (pre-fix: EAD 0, RWA 0, only SEC005)
#   SRT True  -> carve-out    -> EAD 0, RWA 0, SEC005 (unchanged)

_B31_REPORTING_DATE = date(2027, 6, 30)


def _config_for(framework: str) -> CalculationConfig:
    if framework == "CRR":
        return _crr_config()
    return CalculationConfig.basel_3_1(
        reporting_date=_B31_REPORTING_DATE, permission_mode=PermissionMode.STANDARDISED
    )


def _srt_bundle(*, srt: bool | None) -> RawDataBundle:
    allocs = pl.LazyFrame(
        {
            "exposure_reference": ["L001"],
            "exposure_type": ["loan"],
            "pool_reference": ["POOL_A"],
            "allocation_pct": [1.0],
            "significant_risk_transfer": [srt],
            "no_retained_positions": [True],
        }
    )
    return _bundle(
        loans=[
            {"loan_reference": "L001", "drawn_amount": 1_000_000.0},
            {"loan_reference": "L002", "drawn_amount": 1_000_000.0},
        ],
        allocs=allocs,
    )


@pytest.mark.parametrize("framework", ["CRR", "BASEL_3_1"])
def test_iv04_srt_false_keeps_full_rwa_on_balance_sheet(framework: str) -> None:
    """IV-04: an explicit SRT=False leaves the loan's EAD and RWA in the total."""
    # Arrange
    bundle = _srt_bundle(srt=False)

    # Act
    result = _run(bundle, _config_for(framework))

    # Assert
    df = result.results.collect()
    row = df.filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    control = df.filter(pl.col("exposure_reference") == "L002").row(0, named=True)
    assert control["rwa_final"] == pytest.approx(1_000_000.0), "control loan must weigh 100%"
    assert row["securitisation_residual_pct"] == pytest.approx(1.0)
    assert row["ead_final"] == pytest.approx(1_000_000.0)
    assert row["rwa_final"] == pytest.approx(1_000_000.0)
    codes = {e.code for e in result.errors}
    assert ERROR_SEC_NO_SIGNIFICANT_RISK_TRANSFER in codes
    assert ERROR_SEC_FULLY_SECURITISED not in codes
    # Nothing was carved out, so no pool carries a slice.
    assert result.securitisation_summary is None
    audit = result.securitisation_audit.collect().row(0, named=True)
    assert audit["audit_status"] == "no_significant_risk_transfer"
    assert audit["securitised_ead"] == pytest.approx(0.0)


@pytest.mark.parametrize("framework", ["CRR", "BASEL_3_1"])
def test_iv04_srt_true_still_carves_the_loan_out(framework: str) -> None:
    """IV-04 control: an asserted SRT keeps the existing carve-out (RWA 0)."""
    # Arrange
    bundle = _srt_bundle(srt=True)

    # Act
    result = _run(bundle, _config_for(framework))

    # Assert
    df = result.results.collect()
    row = df.filter(pl.col("exposure_reference") == "L001").row(0, named=True)
    assert row["ead_final"] == pytest.approx(0.0)
    assert row["rwa_final"] == pytest.approx(0.0)
    codes = {e.code for e in result.errors}
    assert ERROR_SEC_FULLY_SECURITISED in codes
    assert ERROR_SEC_NO_SIGNIFICANT_RISK_TRANSFER not in codes


@pytest.mark.parametrize("framework", ["CRR", "BASEL_3_1"])
def test_unknown_srt_retains_the_underlying(framework: str) -> None:
    # Art. 244(1)(a) requires that significant credit risk has been transferred.
    result = _run(_srt_bundle(srt=None), _config_for(framework))
    row = result.results.filter(pl.col("exposure_reference") == "L001").collect().row(0, named=True)
    assert row["ead_final"] == row["rwa_final"] == pytest.approx(1_000_000)
    assert any(err.code == "SEC006" for err in result.errors)


@pytest.mark.parametrize("framework", ["CRR", "BASEL_3_1"])
@pytest.mark.parametrize(
    ("treatment", "srt", "alternative", "expected_own", "expected_sa"),
    [
        ("sec_irba", True, False, 60_000, 90_000),
        ("sec_iaa", True, False, 30_000, 65_000),
        ("sec_sa", True, False, 16_000, 16_000),
        ("sec_erba", True, False, 12_000, 12_000),
        ("1250", False, True, 250_000, 250_000),
        ("deducted", False, True, 0, 0),
    ],
)
def test_retained_positions_reconcile_to_pool_and_own_funds(
    framework: str,
    treatment: str,
    srt: bool,
    alternative: bool,
    expected_own: int,
    expected_sa: int,
) -> None:
    # The firm uses an internal model outside credit risk, so OF 02.01 and
    # CMS1 are applicable even when its retained position is 1,250%-weighted
    # or deducted and the underlying loans use SA.
    cfg = replace(_config_for(framework), uses_non_credit_internal_models=True)
    raw = _srt_bundle(srt=srt)
    assert raw.securitisation_allocations is not None
    allocations = reseal_with(
        raw.securitisation_allocations,
        {
            "allocation_pct": pl.lit(0.5),
            "all_retained_1250_or_deducted": pl.lit(alternative),
            "no_retained_positions": pl.lit(False),
        },
        RAW_TABLE_EDGES["securitisation_allocations"],
    )
    pos = pl.LazyFrame(
        {
            "pool_reference": ["POOL_A"],
            "position_reference": ["TR1"],
            "reporting_date": [cfg.reporting_date],
            "inventory_complete": [True],
            "treatment": [treatment],
            "exposure_value": [20_000.0],
            "own_rwea": [float(expected_own)],
            "standardised_rwea": [float(expected_sa)],
            "cet1_deduction": [20_000.0 if treatment == "deducted" else 0.0],
        }
    )
    position_feed = seal(pos, RAW_TABLE_EDGES["securitisation_positions"])
    result = _run(
        replace(
            raw, securitisation_allocations=allocations, securitisation_positions=position_feed
        ),
        cfg,
    )
    ledger = result.results.collect()
    assert ledger.filter(pl.col("exposure_reference") == "L001")[
        "ead_final"
    ].item() == pytest.approx(500_000)
    assert result.securitisation_summary is not None
    summary = result.securitisation_summary.collect().row(0, named=True)
    assert summary["total_ead"] == pytest.approx(500_000)
    assert summary["retained_exposure_value"] == pytest.approx(20_000)
    assert summary["retained_own_rwea"] == pytest.approx(expected_own)
    assert summary["retained_cet1_deduction"] == pytest.approx(
        20_000 if treatment == "deducted" else 0
    )
    report = COREPGenerator().generate_from_lazyframe(
        result.results, framework=framework, output_floor_summary=result.output_floor_summary
    )
    c02 = report.c_02_00
    assert c02.filter(pl.col("row_ref") == "0470")["0010"].item() == pytest.approx(expected_own)
    assert c02.filter(pl.col("row_ref") == "0040")["0010"].item() == pytest.approx(
        1_500_000 + expected_own
    )
    pillar3 = Pillar3Generator().generate_from_lazyframe(result.results, framework=framework)
    assert pillar3.ov1 is not None
    ov1 = pillar3.ov1
    assert ov1.filter(pl.col("row_ref") == "1")["a"].item() == pytest.approx(1_500_000)
    method_ref = {
        "sec_irba": "17",
        "sec_erba": "18",
        "sec_iaa": "18",
        "sec_sa": "19",
        "1250": "UK19a",
        "deducted": "UK19a",
    }[treatment]
    for ref in ("16", method_ref):
        assert ov1.filter(pl.col("row_ref") == ref)["a"].item() == pytest.approx(expected_own)
    if framework == "BASEL_3_1":
        assert c02.filter(pl.col("row_ref") == "0470")["0020"].item() == pytest.approx(expected_sa)
        floor = report.of_02_01
        assert floor is not None
        assert floor.filter(pl.col("row_ref") == "0040")["0030"].item() == pytest.approx(
            expected_own
        )
        assert floor.filter(pl.col("row_ref") == "0040")["0040"].item() == pytest.approx(
            expected_sa
        )

        assert result.output_floor_summary is not None
        assert result.output_floor_summary.u_trea == pytest.approx(1_500_000 + expected_own)
        assert result.output_floor_summary.s_trea == pytest.approx(1_500_000 + expected_sa)
        assert pillar3.cms1 is not None
        sec = pillar3.cms1.filter(pl.col("row_ref") == "0040").row(0, named=True)
        assert (sec["c"], sec["d"]) == pytest.approx((expected_own, expected_sa))


@pytest.mark.parametrize(
    "issue",
    [
        "missing_status",
        "missing_inventory",
        "incomplete",
        "wrong_date",
        "duplicate",
        "short_deduction",
        "partial_weight",
        "non_finite",
        "inconsistent_zero_retention",
        "no_alternative_election",
        "future_transfer",
        "invalid_form",
    ],
)
def test_unevidenced_transfers_keep_the_whole_underlying(issue: str) -> None:
    # Inspect the allocator output directly, including the as-of date and per-pool inventory check.
    from rwa_calc.engine.securitisation.allocator import SecuritisationAllocator

    cfg = _config_for("BASEL_3_1")
    raw = _srt_bundle(srt=False)
    assert raw.securitisation_allocations is not None
    allocations = reseal_with(
        raw.securitisation_allocations,
        {
            "significant_risk_transfer": pl.lit(
                None if issue == "missing_status" else False, dtype=pl.Boolean
            ),
            "all_retained_1250_or_deducted": pl.lit(
                issue not in {"no_alternative_election", "missing_status"}
            ),
            "no_retained_positions": pl.lit(issue == "inconsistent_zero_retention"),
            "transfer_type": pl.lit("invalid" if issue == "invalid_form" else "traditional"),
            "effective_date": pl.lit(
                date(2028, 1, 1) if issue == "future_transfer" else cfg.reporting_date
            ),
        },
        RAW_TABLE_EDGES["securitisation_allocations"],
    )
    position = pl.LazyFrame(
        {
            "pool_reference": ["POOL_A"],
            "position_reference": ["A"],
            "reporting_date": [cfg.reporting_date],
            "inventory_complete": [True],
            "treatment": ["1250"],
            "exposure_value": [20_000.0],
            "own_rwea": [250_000.0],
            "standardised_rwea": [250_000.0],
            "cet1_deduction": [0.0],
        }
    )
    changes = {
        "incomplete": {"inventory_complete": False},
        "wrong_date": {"reporting_date": date(2026, 1, 1)},
        "short_deduction": {
            "treatment": "deducted",
            "own_rwea": 0.0,
            "standardised_rwea": 0.0,
            "cet1_deduction": 19_999.0,
        },
        "partial_weight": {"own_rwea": 249_999.0},
        "non_finite": {"standardised_rwea": float("nan")},
    }
    position = position.with_columns(
        pl.lit(value).alias(key) for key, value in changes.get(issue, {}).items()
    )
    if issue == "duplicate":
        position = pl.concat([position, position])
    feed = (
        None
        if issue == "missing_inventory"
        else seal(position, RAW_TABLE_EDGES["securitisation_positions"])
    )
    _, resolved, errors = SecuritisationAllocator().allocate(
        replace(raw, securitisation_allocations=allocations, securitisation_positions=feed), cfg
    )
    assert resolved is not None
    assert resolved.collect()["securitisation_residual_pct"].item() == 1.0
    assert "SEC006" in {err.code for err in errors}


@pytest.mark.parametrize("second_form", ["synthetic", "invalid"])
def test_inconsistent_pool_form_keeps_both_underlyings(second_form: str) -> None:
    from rwa_calc.engine.securitisation.allocator import SecuritisationAllocator

    cfg = _config_for("BASEL_3_1")
    raw = _srt_bundle(srt=True)
    assert raw.securitisation_allocations is not None
    second = reseal_with(
        raw.securitisation_allocations,
        {"exposure_reference": pl.lit("L002"), "transfer_type": pl.lit(second_form)},
        RAW_TABLE_EDGES["securitisation_allocations"],
    )
    allocations = seal(
        pl.concat([raw.securitisation_allocations, second]),
        RAW_TABLE_EDGES["securitisation_allocations"],
    )
    _, resolved, errors = SecuritisationAllocator().allocate(
        replace(raw, securitisation_allocations=allocations), cfg
    )
    assert resolved is not None
    assert resolved.collect()["securitisation_residual_pct"].to_list() == [1.0, 1.0]
    assert "SEC006" in {err.code for err in errors}


def test_dated_parquet_position_is_counted_once_for_two_underlyings(tmp_path: Path) -> None:
    """The external file contains both 2027 returns and one tranche against two loans."""
    from rwa_calc.engine.loader import DataSourceConfig, ParquetLoader

    raw = _srt_bundle(srt=True)
    files = DataSourceConfig.from_registry()
    march = date(2027, 3, 31)
    june = date(2027, 6, 30)
    allocations = pl.LazyFrame(
        {
            "exposure_reference": ["L001", "L002"],
            "exposure_type": ["loan", "loan"],
            "pool_reference": ["POOL_A", "POOL_A"],
            "allocation_pct": [0.5, 0.5],
            "significant_risk_transfer": [True, True],
        }
    )
    positions = pl.LazyFrame(
        {
            "pool_reference": ["POOL_A", "POOL_A"],
            "position_reference": ["A", "A"],
            "reporting_date": [march, june],
            "inventory_complete": [True, True],
            "treatment": ["sec_irba", "sec_irba"],
            "exposure_value": [20_000.0, 20_000.0],
            "own_rwea": [60_000.0, 40_000.0],
            "standardised_rwea": [90_000.0, 75_000.0],
            "cet1_deduction": [0.0, 0.0],
        }
    )
    for path, frame in [
        (files.loans_file, raw.loans),
        (files.facilities_file, raw.facilities),
        (files.counterparties_file, raw.counterparties),
        (files.facility_mappings_file, raw.facility_mappings),
        (files.lending_mappings_file, raw.lending_mappings),
        (files.securitisation_allocations_file, allocations),
        (files.securitisation_positions_file, positions),
    ]:
        assert path is not None
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        frame.collect().write_parquet(target)
    for date_of_return, own, standardised in ((march, 60_000, 90_000), (june, 40_000, 75_000)):
        result = PipelineOrchestrator(loader=ParquetLoader(tmp_path)).run(
            replace(_config_for("BASEL_3_1"), reporting_date=date_of_return)
        )
        assert result.securitisation_summary is not None
        pool = result.securitisation_summary.collect().row(0, named=True)
        assert (
            pool["total_ead"],
            pool["retained_exposure_value"],
            pool["retained_own_rwea"],
            pool["retained_standardised_rwea"],
        ) == pytest.approx((1_000_000, 20_000, own, standardised))
        ledger = result.results.collect()
        assert ledger.filter(pl.col("risk_type") == "SECURITISATION").height == 1
        report = COREPGenerator().generate_from_lazyframe(
            result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
        )
        c02 = report.c_02_00
        assert c02.filter(pl.col("row_ref") == "0470").select("0010", "0020").row(
            0
        ) == pytest.approx((own, standardised))
        assert c02.filter(pl.col("row_ref") == "0040").select("0010", "0020").row(
            0
        ) == pytest.approx((1_000_000 + own, 1_000_000 + standardised))
