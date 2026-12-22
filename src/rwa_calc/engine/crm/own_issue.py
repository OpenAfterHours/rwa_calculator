"""
Own-issue gate: a security issued by the obligor's own group protects nothing.

Pipeline position:
    CRMProcessor (Step 3.6), before the third-party-deposit split (3.65) and the
    collateral link split (3.7)

Key responsibilities:
- Find the obligor of every exposure a security is meant to protect: through the
  collateral row's own beneficiary pair, or, for an item listed in
  ``collateral_links`` with link splitting on, through each of its links.
- Take out a security that would protect an exposure to its own issuer, or to a
  member of the issuer's group, and report it (CRM015).
- For a linked item take out only the links that Art. 207(2) bars. The value then
  goes to the item's other beneficiaries, and an item with no link left goes
  altogether: its own pair is not read in place of the links.

A null ``issuer_counterparty_reference`` is permissive: nothing says who issued the
item, so the gate cannot fire. The covered-bond exception of Art. 207(2) (the
obligor's own eligible covered bonds posted for a repurchase transaction) is not
applied, which gives less relief than the article allows.

References:
- CRR / PS1/26 Art. 207(2): "The institution may not use securities issued by the
  obligor, or any related group entity, as eligible collateral."
- PS1/26 Art. 193(7): an item covering several exposures is subdivided, and each
  portion is allocated to one exposure
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import ERROR_OWN_ISSUE_COLLATERAL, crm_warning
from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.engine.crm.third_party_deposit import is_third_party_deposit_expr
from rwa_calc.engine.materialise import materialise_frame

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import CounterpartyLookup
    from rwa_calc.contracts.errors import CalculationError

logger = logging.getLogger(__name__)

_ITEM = "collateral_reference"
_ISSUER = "issuer_counterparty_reference"
_BENEFICIARY = "beneficiary_reference"
#: What ``is_third_party_deposit_expr`` reads; a unit frame may omit either.
_DEPOSIT_COLUMNS = {
    name: ColumnSpec(pl.String, required=False)
    for name in ("collateral_type", "held_by_counterparty_reference")
}


@cites("CRR Art. 207")
@cites("PS1/26, paragraph 207")
def apply_own_issue_gate(
    collateral: pl.LazyFrame | None,
    links: pl.LazyFrame | None,
    exposures: pl.LazyFrame,
    counterparty_lookup: CounterpartyLookup | None,
    errors: list[CalculationError],
) -> tuple[pl.LazyFrame | None, pl.LazyFrame | None]:
    """Return ``(collateral, links)`` without what Art. 207(2) bars, one CRM015 each.

    ``links`` is the ``collateral_links`` table when link splitting is on, else None.
    An item it lists is read through its links, as the link allocator reads it, except
    a third-party deposit, which is read by its own pair only
    (``third_party_deposit.py``).

    The collateral frame is returned materialised in memory (``materialise_frame``,
    outside the stage-edge map) on every path. It is the frame every later collateral
    consumer reads, the third-party-deposit split, the link allocator, the type check,
    the AIRB misdirection finder, the lookup joins and the life-insurance and deposit
    aggregates among them, and each re-executed the netting concat for itself.
    """
    if collateral is None:
        return None, links
    names = collateral.collect_schema().names()
    collateral = materialise_frame(collateral)
    if not {_ITEM, _ISSUER, _BENEFICIARY}.issubset(names):
        return collateral, links

    items = _mark_items_read_through_links(
        ensure_columns(collateral, _DEPOSIT_COLUMNS, present=names), links
    )
    through_links = pl.col("_through_links")
    issued = items.filter(pl.col(_ISSUER).is_not_null())
    protects = [issued.filter(~through_links).select(_ITEM, _ISSUER, _BENEFICIARY)]
    if links is not None:
        edges = links.select(pl.col(_ITEM, _BENEFICIARY).cast(pl.String))
        linked = issued.filter(through_links).select(_ITEM, _ISSUER)
        protects.append(edges.join(linked, on=_ITEM).select(_ITEM, _ISSUER, _BENEFICIARY))

    barred = _barred_pairs(pl.concat(protects), exposures, counterparty_lookup)
    if barred.is_empty():
        return collateral, links
    _record(barred, errors)

    flag = pl.lit(value=True)
    items = items.join(
        barred.lazy().with_columns(flag.alias("_barred")),
        on=barred.columns,
        how="left",
        maintain_order="left",
    ).filter(through_links | pl.col("_barred").ne_missing(True))
    if links is None:
        return items.select(names), links

    kept = links.join(barred.lazy(), on=[_ITEM, _BENEFICIARY], how="anti")
    unlinked = barred.lazy().select(_ITEM).unique().join(kept, on=_ITEM, how="anti")
    items = items.join(
        unlinked.with_columns(flag.alias("_unlinked")),
        on=_ITEM,
        how="left",
        maintain_order="left",
    ).filter(~through_links | pl.col("_unlinked").ne_missing(True))
    return items.select(names), kept


def _mark_items_read_through_links(
    collateral: pl.LazyFrame, links: pl.LazyFrame | None
) -> pl.LazyFrame:
    """Add ``_through_links``: ``links`` lists the item and it is not a third-party deposit."""
    if links is None:
        return collateral.with_columns(pl.lit(value=False).alias("_through_links"))
    listed = links.select(pl.col(_ITEM).cast(pl.String)).unique()
    return (
        collateral.join(
            listed.with_columns(pl.lit(value=True).alias("_listed")),
            on=_ITEM,
            how="left",
            maintain_order="left",
        )
        .with_columns(
            (pl.col("_listed").eq_missing(True) & ~is_third_party_deposit_expr()).alias(
                "_through_links"
            )
        )
        .drop("_listed")
    )


def _barred_pairs(
    protects: pl.LazyFrame, exposures: pl.LazyFrame, counterparty_lookup: CounterpartyLookup | None
) -> pl.DataFrame:
    """The (item, issuer, beneficiary) rows whose issuer is in the beneficiary's group.

    A facility can hold exposures to several obligors; the pair is barred if the issuer
    is related to any of them, because the item cannot be split between them here.
    """
    pairs = protects.join(_beneficiary_obligors(exposures), left_on=_BENEFICIARY, right_on="_key")
    issuer, obligor = pl.col(_ISSUER), pl.col("_obligor")
    related = issuer == obligor
    if counterparty_lookup is not None:
        ultimate = counterparty_lookup.ultimate_parent_mappings
        for reference, column in ((_ISSUER, "_issuer_ultimate"), ("_obligor", "_obligor_ultimate")):
            parents = ultimate.select(
                pl.col("counterparty_reference").alias(reference),
                pl.col("ultimate_parent_reference").alias(column),
            )
            pairs = pairs.join(parents, on=reference, how="left")
        related = (
            related
            | (issuer == pl.col("_obligor_ultimate"))
            | (obligor == pl.col("_issuer_ultimate"))
            | (pl.col("_issuer_ultimate") == pl.col("_obligor_ultimate"))
        )
    return (
        pairs.filter(related)  # a comparison with an unresolved parent is null: not related
        .select(_ITEM, _ISSUER, _BENEFICIARY)
        .unique()
        .sort(_ITEM, _BENEFICIARY, _ISSUER)
        .collect()
    )


def _beneficiary_obligors(exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Every (beneficiary key, obligor) pair: exposure, parent facility and counterparty."""
    obligor = pl.col("counterparty_reference").alias("_obligor")
    return pl.concat(
        [
            exposures.select(pl.col(key).cast(pl.String).alias("_key"), obligor)
            for key in ("exposure_reference", "parent_facility_reference", "counterparty_reference")
        ],
        how="vertical",
    )


def _record(barred: pl.DataFrame, errors: list[CalculationError]) -> None:
    for item, issuer, beneficiary in barred.iter_rows():
        errors.append(
            crm_warning(
                ERROR_OWN_ISSUE_COLLATERAL,
                f"Collateral '{item}' securing '{beneficiary}' is issued by '{issuer}', which "
                "is the obligor or a member of the obligor's group. Art. 207(2) does not allow "
                "securities issued by the obligor or a related group entity as eligible "
                "collateral, so it gives that exposure no credit risk mitigation.",
                exposure_reference=beneficiary,
                regulatory_reference="CRR / PS1/26 Art. 207(2)",
            )
        )
