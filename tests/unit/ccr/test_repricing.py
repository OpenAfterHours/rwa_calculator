"""The impact group must close over either kind of shared identifier."""

import polars as pl

from rwa_calc.engine.ccr.repricing import affected_sets


def test_follow_both_counterparty_and_agreement_links_in_both_directions():
    sets = pl.DataFrame(
        {
            "netting_set_id": ["A", "B", "C", "D", "E"],
            "counterparty_reference": ["X", "X", "Y", "Y", "Z"],
            "margin_agreement_id": [None, "shared", "shared", None, None],
        }
    )
    for start in ("A", "D"):
        assert affected_sets(sets, {start}) == {"A", "B", "C", "D"}
    assert affected_sets(sets, {"E"}) == {"E"}
    assert affected_sets(sets, {"absent"}) is None
    assert affected_sets(pl.concat([sets, sets.head(1)]), {"A"}) is None
