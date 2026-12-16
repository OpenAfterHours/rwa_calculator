"""Select the complete SA-CCR dependency group for trade mark changes.

References:
    engine/ccr/exposure_value.py, shared margin agreement calculation.
    engine/ccr/pipeline_adapter.py, synthetic rows before credit weighting.
"""

from __future__ import annotations

import logging
from collections import defaultdict, deque
from dataclasses import replace
from typing import TYPE_CHECKING

import polars as pl

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawCCRBundle

logger = logging.getLogger(__name__)


def affected_sets(sets: pl.DataFrame, changed: set[str]) -> set[str] | None:
    """Follow shared counterparties and margin agreements to a fixed point.

    Each link is traversed once, including when a single agreement connects
    sets with different counterparty keys. A null CSA does not connect all
    unmargined business. Ambiguous keys require ordinary whole-book pricing.
    """
    links: dict[str, list[tuple[str, str]]] = {}
    members: dict[tuple[str, str], list[str]] = defaultdict(list)
    for net, cp, csa in sets.select(
        "netting_set_id", "counterparty_reference", "margin_agreement_id"
    ).iter_rows():
        if not net or not cp or net in links:
            return None
        keys = [("counterparty", cp)]
        if csa is not None:
            keys.append(("agreement", csa))
        links[net] = keys
        for key in keys:
            members[key].append(net)
    if not changed.issubset(links):
        return None
    pending = deque(changed)
    affected = set(changed)
    while pending:
        for key in links[pending.popleft()]:
            for sibling in members.pop(key, ()):
                if sibling not in affected:
                    affected.add(sibling)
                    pending.append(sibling)
    return affected


def restrict_sets(book: RawCCRBundle, ids: set[str]) -> RawCCRBundle:
    """Keep entire sets, including all their trades, collateral and CSA terms."""
    keep = pl.col("netting_set_id").is_in(sorted(ids))
    return replace(
        book,
        trades=replace(book.trades, trades=book.trades.trades.filter(keep)),
        netting_sets=replace(
            book.netting_sets, netting_sets=book.netting_sets.netting_sets.filter(keep)
        ),
        ccr_collateral=replace(
            book.ccr_collateral, ccr_collateral=book.ccr_collateral.ccr_collateral.filter(keep)
        ),
    )


def merge_sets(cached: pl.DataFrame, priced: pl.DataFrame, ids: set[str]) -> pl.LazyFrame | None:
    """Replace complete synthetic rows and preserve the original input order."""
    key = "source_netting_set_id"
    if priced.schema != cached.schema or priced.height != len(ids) or set(priced[key]) != ids:
        return None
    kept = cached.filter(~pl.col(key).is_in(sorted(ids)))
    combined = pl.concat([kept, priced])
    return (
        cached.select(key)
        .lazy()
        .join(combined.lazy(), on=key, how="left", validate="1:1", maintain_order="left")
        .select(cached.columns)
    )
