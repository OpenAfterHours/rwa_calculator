"""Per-netting-set C 34.02 plans preserve ledger order without rescanning each sheet."""

from __future__ import annotations

from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal

from rwa_calc.reporting.corep.c34 import c34_02_plans, generate_c34_02


def test_interleaved_sets_keep_ledger_rows_and_sorted_sheet_keys() -> None:
    # Insert the first set out of order, then a second leg in that set after
    # a different set and an SFT with an otherwise identical reference.
    ledger = pl.DataFrame(
        {
            "exposure_reference": ["ccr__Z", "ccr__A", "ccr__Z", "loan", "ccr__Z", None],
            "risk_type": [
                "CCR_DERIVATIVE",
                "CCR_DERIVATIVE",
                "CCR_SFT",
                "loan",
                "CCR_DERIVATIVE",
                "CCR_DERIVATIVE",
            ],
            "ead_final": [0.25, 10.0, 300.0, 400.0, 0.5, 500.0],
            "rwa_final": [0.1, 5.0, 100.0, 200.0, 0.3, 300.0],
            "source_exposure_reference": ["first", "second", "third", "fourth", "fifth", "sixth"],
        }
    )
    rows = pl.concat([ledger.head(2), ledger.slice(2)], rechunk=False)
    cols = set(rows.columns)

    plans = c34_02_plans(rows.lazy(), cols, "CRR", [])
    rendered = generate_c34_02(rows.lazy(), cols)

    assert list(plans) == list(rendered) == ["A", "Z"]
    assert_frame_equal(
        plans["Z"].frame, ledger[[0, 4]].with_columns(netting_set_id=pl.lit("Z")), check_exact=True
    )
    assert_frame_equal(
        plans["A"].frame, ledger[[1]].with_columns(netting_set_id=pl.lit("A")), check_exact=True
    )
    assert rendered["A"]["0010"].item() == 10.0
    assert rendered["Z"]["0010"].item() == 0.75


def test_many_netting_sets_do_not_require_a_ledger_scan_per_sheet() -> None:
    # No risk_type carrier on these legacy rows. All sheets must be emitted.
    rows = pl.DataFrame(
        {
            "exposure_reference": [f"ccr__NS{i:03d}" for i in reversed(range(100))],
            "ead_final": [1.0] * 100,
            "rwa_final": [0.1] * 100,
        }
    )
    with patch.object(
        pl.DataFrame, "filter", autospec=True, side_effect=pl.DataFrame.filter
    ) as filters:
        plans = c34_02_plans(rows.lazy(), set(rows.columns), "CRR", [])

    assert list(plans) == [f"NS{i:03d}" for i in range(100)]
    assert filters.call_count <= 1
