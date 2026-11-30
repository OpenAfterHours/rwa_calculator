"""
The table-key vocabulary is anchored to the pack, the join and the edges (P5.42).

``rwa_calc.domain.table_keys`` writes each site's keys out by hand, because
``domain`` may not import the rulebook (arch_check check 12). A hand-written key
list is exactly the kind of source that drifts with the code it describes
(`.claude/LESSONS.md` B3), so these tests hold it to three things that cannot
drift with it:

- the pack entry each site names — its keys are the entry's keys, less the
  unrated row the site's ``DEFAULT`` stands for;
- the CQS-table join — each base-join site's class prices exactly the entry the
  site names, so the id cannot credit a cell the join never read;
- the sealed edges — the column is declared, optional and typed from the
  registry, or ``conform`` strips it and the census reads nothing.

References:
- src/rwa_calc/domain/table_keys.py — the registry
- src/rwa_calc/engine/sa/crr_risk_weight_tables.py, b31_risk_weight_tables.py — the join
- IMPLEMENTATION_PLAN.md P5.42
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.edges import (
    AGGREGATOR_EXIT_EDGE,
    IRB_BRANCH_EDGE,
    RE_SPLIT_EXIT_EDGE,
    SA_BRANCH_EDGE,
    SLOTTING_BRANCH_EDGE,
)
from rwa_calc.domain.enums import CQS
from rwa_calc.domain.table_keys import (
    B31_BASE_JOIN_SITES,
    CRR_BASE_JOIN_SITES,
    SA_RW_TABLE_KEY,
    TABLE_KEY_SITES,
    TableKeySite,
    table_key_dtype,
    table_key_ids,
)
from rwa_calc.engine.sa.b31_risk_weight_tables import get_b31_combined_cqs_risk_weights
from rwa_calc.engine.sa.crr_risk_weight_tables import get_combined_cqs_risk_weights
from rwa_calc.rulebook.resolve import resolve

_PACKS = {"crr": resolve("crr", date(2026, 1, 1)), "b31": resolve("b31", date(2027, 1, 1))}

#: The pack's own spellings of "unrated" — the row a site's DEFAULT stands for.
_UNRATED_PACK_KEYS = {int(CQS.UNRATED), None}


def _normalise(key: object) -> int | str | None:
    """A pack key as the value the engine compares: an int CQS, a grade, or None."""
    if key is None or isinstance(key, str):
        return key
    return int(key)  # a CQS IntEnum or a plain int


@pytest.mark.parametrize("site", TABLE_KEY_SITES, ids=lambda s: s.site)
def test_every_site_key_is_a_key_of_the_pack_entry_it_names(site: TableKeySite) -> None:
    """Arrange: the site and its pack entry. Assert: the site's keys are the entry's rated keys."""
    # Arrange
    entry_keys = {_normalise(key) for key in _PACKS[site.pack].lookup(site.entry).entries}

    # Act
    missing_from_pack = set(site.key_values) - entry_keys
    unaccounted = entry_keys - set(site.key_values) - _UNRATED_PACK_KEYS

    # Assert
    assert not missing_from_pack, f"{site.site} declares keys the pack lacks: {missing_from_pack}"
    assert not unaccounted, f"{site.site} omits pack keys {unaccounted} — they would read DEFAULT"


@pytest.mark.parametrize(
    ("sites", "table"),
    [
        (CRR_BASE_JOIN_SITES, get_combined_cqs_risk_weights),
        (B31_BASE_JOIN_SITES, get_b31_combined_cqs_risk_weights),
    ],
    ids=["crr", "b31"],
)
def test_each_base_join_site_names_the_entry_its_class_is_priced_from(sites, table) -> None:
    """The join's rows for a site's class are the named entry's rated cells, value for value."""
    # Arrange
    joined = table()

    for site in sites:
        # Act
        rows = joined.filter(
            (pl.col("exposure_class") == site.lookup_class) & pl.col("cqs").is_not_null()
        )
        from_join = dict(zip(rows["cqs"].to_list(), rows["risk_weight"].to_list(), strict=True))
        from_pack = {
            _normalise(key): float(value)
            for key, value in _PACKS[site.pack].lookup(site.entry).entries.items()
            if _normalise(key) not in _UNRATED_PACK_KEYS
        }

        # Assert
        assert from_join == from_pack, f"{site.site}: the join does not price {site.entry}"


@pytest.mark.parametrize("site", TABLE_KEY_SITES, ids=lambda s: s.site)
def test_every_site_reads_a_column_the_sa_branch_receives(site: TableKeySite) -> None:
    """A key on a column the SA input never carries would read DEFAULT on every row (B1)."""
    assert site.column in RE_SPLIT_EXIT_EDGE.columns


def test_ids_are_unique_and_every_site_name_is_distinct() -> None:
    """Two sites with one name would merge their populations in the census."""
    ids = table_key_ids()
    names = [site.site for site in TABLE_KEY_SITES]

    assert len(ids) == len(set(ids))
    assert len(names) == len(set(names))


@pytest.mark.parametrize(
    "edge",
    [SA_BRANCH_EDGE, IRB_BRANCH_EDGE, SLOTTING_BRANCH_EDGE, AGGREGATOR_EXIT_EDGE],
    ids=lambda e: e.name,
)
def test_the_column_is_declared_optional_and_typed_from_the_registry(edge) -> None:
    """``conform`` strips an undeclared column, so a missing declaration is silent."""
    declared = edge.columns[SA_RW_TABLE_KEY]

    assert declared.dtype == table_key_dtype()
    assert declared.required is False
