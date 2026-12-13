"""SFT FCCM bulk pricing must preserve exact set-level results and row-level diagnostics."""

from __future__ import annotations

from datetime import date
from math import isnan
from unittest.mock import patch

import pytest
from polars.testing import assert_frame_equal

from rwa_calc.engine.sft import fccm
from rwa_calc.rulebook.resolve import resolve
from tests.fixtures.ccr.sft_fccm_review_builder import build_sft_bundle, sft_collateral, sft_trade


@pytest.mark.parametrize(("regime", "bands"), [("crr", 3), ("b31", 5)])
def test_haircuts_once_per_active_band(regime: str, bands: int) -> None:
    """The scalar lookups see bands, including exact boundaries and unknown maturities."""
    reporting = date(2026 if regime == "crr" else 2027, 6, 30)
    pack = resolve(regime, reporting)
    years = [None, 1.0, 3.0, 5.0, 10.0, *(i / 40 for i in range(1, 513))]
    trades = [
        sft_trade(
            f"T{i}",
            str(i),
            exposure_collateral_type="corp_bond",
            exposure_security_cqs=1,
            exposure_security_residual_maturity_years=y,
            notional=100_000.11 + i,
        )
        for i, y in enumerate(years)
    ]
    collateral = [
        sft_collateral(
            f"C{i}", str(i), "corp_bond", 35_000.25 + i, issuer_cqs=2, residual_maturity_years=y
        )
        for i, y in enumerate(years)
    ]
    raw = build_sft_bundle(trades, collateral)

    with (
        patch.object(fccm, "_derive_margining_terms", wraps=fccm._derive_margining_terms) as margin,
        patch.object(
            fccm, "_derive_ccr_sft_maturity_years", wraps=fccm._derive_ccr_sft_maturity_years
        ) as maturity,
        patch.object(fccm, "_compute_exposure_haircut", wraps=fccm._compute_exposure_haircut) as he,
        patch.object(
            fccm,
            "_compute_collateral_cva_contribution",
            wraps=fccm._compute_collateral_cva_contribution,
        ) as hc,
    ):
        priced, errors = fccm.sft_bundle_to_exposures(raw, reporting, rulepack=pack)
        rows = priced.collect()

    assert not errors
    assert rows.height == len(years)
    assert margin.call_count == maturity.call_count == 1
    assert he.call_count == hc.call_count == bands
    actual = dict(rows.select("source_netting_set_id", "ead_ccr").iter_rows())
    for i, y in enumerate(years):
        uplift = fccm._compute_exposure_haircut(
            "corp_bond", 1, y, 5, 1, revised_table=regime == "b31"
        )
        value = fccm._compute_collateral_cva_contribution(
            "corp_bond", 35_000.25 + i, 2, y, "GBP", "GBP", 5, 1, revised_table=regime == "b31"
        )
        assert value is not None
        assert actual[str(i)] == (100_000.11 + i) * (1.0 + uplift) - value


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_grouped_prices_preserve_terms_and_warning_order(regime: str) -> None:
    """Mixed terms, unknown keys, repeated rejections and FX match the direct path exactly."""
    reporting = date(2026 if regime == "crr" else 2027, 6, 30)
    pack = resolve(regime, reporting)
    trades = []
    collateral = []
    for i in range(160):
        for j in range(2):
            trades.append(
                sft_trade(
                    f"T{i}x{j}",
                    str(i),
                    notional=120_000.19 + i + j,
                    under_master_netting_agreement=True,
                    is_legally_enforceable=True,
                    exposure_collateral_type="gold" if j else None,
                    is_margined=(i + j) % 2 == 1,
                    remargining_frequency_days=(i + j) % 3 + 1,
                    ccr_modelled_lgd=0.2 if not j else 0.45,
                    qualifies_one_day_maturity_floor=True,
                    maturity_date=date(2028, 1, 1 + j),
                )
            )
        collateral.append(
            sft_collateral(
                f"C{i}",
                str(i),
                "gold",
                20_000.21 + i,
                currency="GBP" if i % 2 else "EUR",
                issuer_cqs=None,
            )
        )
    collateral.extend(
        [
            sft_collateral("BAD-1", "0", "corp_bond", 600.0, issuer_cqs=5),
            sft_collateral("ORPHAN", "other", "cash", 1.0),
            sft_collateral("BAD-2", "0", "corp_bond", 1_000.0, issuer_cqs=5),
        ]
    )
    raw = build_sft_bundle(trades, collateral)
    with patch.object(fccm, "_GROUP_TERMS_FROM", 1):
        grouped, errors = fccm.sft_bundle_to_exposures(raw, reporting, rulepack=pack)
    with patch.object(fccm, "_GROUP_TERMS_FROM", 1000):
        direct, direct_errors = fccm.sft_bundle_to_exposures(raw, reporting, rulepack=pack)

    rows = grouped.collect()
    assert rows.height == 160
    assert rows["ccr_trade_count"].to_list() == [2] * 160
    assert rows["ccr_modelled_lgd"].to_list() == [0.45] * 160
    assert rows["ccr_effective_maturity"].n_unique() == 1
    assert rows["ccr_effective_maturity"][0] == fccm._remaining_years(reporting, date(2028, 1, 1))
    assert [e.code for e in errors] == ["CCR027"] * 3
    assert all(
        ref in error.message
        for ref, error in zip(("BAD-1", "ORPHAN", "BAD-2"), errors, strict=True)
    )
    assert errors == direct_errors
    assert_frame_equal(rows, direct.collect(), check_exact=True)


def test_lgd_max_preserves_nulls_and_first_non_null_nan() -> None:
    """Direct stage callers may bypass the pipeline's non-finite value scrub."""
    netting_sets = {
        "leading": [None, float("nan"), 0.8],
        "middle": [0.2, float("nan"), 0.8],
        "absent": [None, None],
    }
    raw = build_sft_bundle(
        [
            sft_trade(
                f"{key}/{j}",
                key,
                ccr_modelled_lgd=lgd,
                under_master_netting_agreement=True,
                is_legally_enforceable=True,
            )
            for key, lgds in netting_sets.items()
            for j, lgd in enumerate(lgds)
        ]
    )
    with patch.object(fccm, "_GROUP_TERMS_FROM", 1):
        grouped, errors = fccm.sft_bundle_to_exposures(raw, date(2026, 6, 30))
    direct, direct_errors = fccm.sft_bundle_to_exposures(raw, date(2026, 6, 30))
    rows = grouped.collect()
    actual = dict(rows.select("source_netting_set_id", "ccr_modelled_lgd").iter_rows())
    assert isnan(actual["leading"])
    assert actual["middle"] == 0.8
    assert actual["absent"] is None
    assert not errors and not direct_errors
    assert_frame_equal(rows, direct.collect(), check_exact=True)
