"""
Table-key provenance for the SA risk-weight ladder — which table key priced a row.

Pipeline position:
    CRMProcessor -> SACalculator (engine/sa/risk_weights.py) -> OutputAggregator
    The CRR and Basel 3.1 override ladders are built as a :class:`TracedChain`,
    which yields ``risk_weight`` and, beside it, ``sa_rw_table_key`` — the
    ``(site, key)`` id of ``rwa_calc.domain.table_keys`` that priced the row.

Key responsibilities:
- :class:`TracedChain`: a ``when``/``then`` builder with the shape of a Polars
  chain that builds the VALUE chain and the KEY chain from the same predicate
  objects, in the same order, so the key names the limb the value took.
- :class:`KeyedValue`: a limb's value together with the key expression that
  says which table key it read.
- :func:`keyed`: attach a site's key to an existing value expression, matching
  each key by EQUALITY on the column the site reads.
- :func:`keyed_cqs_lookup` / :func:`base_join_key_expr`: the CQS-table builders
  for a ladder branch and for the CQS-table join the ladder falls back on.
- :func:`supersede_key`: clear the key where a post-ladder step replaces the
  whole weight without reading it, so the census counts only keys the row's
  output still depends on.

Why not ``engine/branch_reason.py::decide``
-------------------------------------------
``decide`` answers "was this decision determinate?": its reason chain names a
row ``UNKNOWN_FALLBACK`` at the FIRST predicate that evaluates to null. The
ladder's predicates read nullable columns everywhere (``cqs``, maturities,
grades), and Polars falls through a null predicate to the next limb — so
``decide`` over the whole ladder would label most rows UNKNOWN_FALLBACK and hide
the limb that actually priced them, which is the quantity this census counts.
:class:`TracedChain` keeps ``decide``'s guarantee — value and key are built
from the same predicate objects, so they cannot drift — and drops the nullity
interleave: a null predicate falls through in the key chain exactly as it does
in the value chain.

Why the value chain is provably unchanged
-----------------------------------------
:meth:`TracedChain.otherwise` builds ``pl.when(p1).then(v1).when(p2).then(v2)…
.otherwise(v0)`` from exactly the predicates and values the caller passed, in
the order passed — the expression the ladder had before instrumentation. A
:class:`KeyedValue` contributes its ``value`` unaltered. Only the key chain is
new, and nothing reads it but the census. ``tests/unit/engine/
test_table_key_chain.py`` pins the equivalence on a frame with null predicates.

Why equality and not the weight's own predicates
------------------------------------------------
Several tables are read through collapsed ranges — CRR Table 4 prices CQS 1-3
off the CQS 1 cell, Basel 3.1 Table 5A prices ``A_ENHANCED`` off ``A``. The key
is the row's own key VALUE at the site, matched by equality, so a CQS 2 row
reads ``CQS2`` there however the weight was found, and a value outside the
site's keys (null included) reads the site's ``DEFAULT`` — never a key it did
not match (`.claude/LESSONS.md` B3).

What "reached" means here
-------------------------
A row carries a key only while its output still DEPENDS on that key: a wrong
cell there must move the row's weight, RWA, a reported pre-CRM weight or the
S-TREA behind the Basel 3.1 output floor. The ladder writes the key; every
post-ladder step then either reads the base weight or discards it.

- **Steps that read the base weight keep the key.** The Art. 140(2)(b) 100%
  floor and the PS1/26 Art. 121(6) sovereign floor (``max`` against the base);
  FCSM, life-insurance, third-party-deposit and guarantee substitution (blends
  of the base, benefit tests against it, and the ``pre_fcsm_risk_weight`` /
  ``pre_crm_risk_weight`` carriers that report it); the Art. 123B currency
  mismatch multiplier; the Art. 110A due-diligence floor.
- **Steps that replace the whole weight without reading it supersede the key**
  — the row reads ``NOT_TABLE_KEYED`` from there on (:func:`supersede_key`, built
  from the SAME predicate the step's value chain branches on). They are the
  Art. 140(2)(a) 150% broadcast and the Art. 127 defaulted weight
  (``risk_weights.py``), and the Art. 113(6) intragroup 0%
  (``rw_adjustments.py``). Measured before this rule: the only registered rows
  reaching the unrated PSE / RGLA residuals (Art. 116(1), Art. 115(1)(a)) were
  defaulted and unsecured, so Art. 127 discarded the residual and a wrong value
  there moved nothing in any of the 71 census runs, while the census banked
  them as reached.

One limit, stated rather than hidden: a life-insurance blend (Art. 232) at 100%
cover weights the base by zero yet keeps the key — superseding it there needs a
schema probe in ``apply_life_insurance_rw_mapping`` that the
``engine_collect_schema_sites`` ratchet has no room for. The estate's one
life-insurance pledge (``irb-shapes``, ``IRS-COLL-LIFE``) is partial cover by
design, so no census row sits in that limit today.

References:
- IMPLEMENTATION_PLAN.md P5.42 — the input-domain census
- rwa_calc.domain.table_keys — the sites and ids
- engine/branch_reason.py — the shared-predicate primitive this mirrors
- .claude/LESSONS.md B3, D1
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.domain.table_keys import NOT_TABLE_KEYED, SA_RW_TABLE_KEY, table_key_dtype
from rwa_calc.engine.sa.sovereign_derived import cqs_table_lookup_expr

if TYPE_CHECKING:
    from collections.abc import Sequence
    from decimal import Decimal

    from rwa_calc.domain.enums import CQS
    from rwa_calc.domain.table_keys import TableKeySite

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class KeyedValue:
    """A limb's value and the table key it read.

    Attributes:
        value: The risk-weight expression, exactly as the ladder computes it.
        key: An ``sa_rw_table_key``-typed expression naming the key read.
    """

    value: pl.Expr
    key: pl.Expr

    def aliased(self, value_name: str, key_name: str) -> list[pl.Expr]:
        """Both expressions, named — ready for ``with_columns``."""
        return [self.value.alias(value_name), self.key.alias(key_name)]


class TracedChain:
    """A ``when``/``then`` ladder whose key chain shares its value chain's predicates.

    Duck-types the slice of the Polars chain API the SA ladder uses —
    ``.when(predicate).then(value)`` repeated, closed by ``.otherwise(value)`` —
    so the ladder's branch appenders extend it unchanged. A ``then`` value may
    be a plain expression (the limb reads no table: ``NOT_TABLE_KEYED``) or a
    :class:`KeyedValue`. Immutable: every ``then`` returns a new chain.
    """

    __slots__ = ("_limbs",)

    def __init__(self, limbs: tuple[tuple[pl.Expr, KeyedValue], ...] = ()) -> None:
        self._limbs = limbs

    def when(self, predicate: pl.Expr) -> TracedWhen:
        """Open the next limb; first match wins, exactly as in ``pl.when``."""
        return TracedWhen(self._limbs, predicate)

    def otherwise(self, value: pl.Expr | KeyedValue) -> KeyedValue:
        """Close the ladder: the value chain and the key chain, built from one limb list.

        Raises:
            ValueError: the chain has no limb — a programming error.
        """
        if not self._limbs:
            raise ValueError("a TracedChain needs at least one when/then limb")
        fallback = _as_keyed(value)
        (first_predicate, first), *rest = self._limbs
        value_chain = pl.when(first_predicate).then(first.value)
        key_chain = pl.when(first_predicate).then(first.key)
        for predicate, limb in rest:
            value_chain = value_chain.when(predicate).then(limb.value)
            key_chain = key_chain.when(predicate).then(limb.key)
        return KeyedValue(value_chain.otherwise(fallback.value), key_chain.otherwise(fallback.key))


class TracedWhen:
    """A :class:`TracedChain` limb awaiting its value."""

    __slots__ = ("_limbs", "_predicate")

    def __init__(self, limbs: tuple[tuple[pl.Expr, KeyedValue], ...], predicate: pl.Expr) -> None:
        self._limbs = limbs
        self._predicate = predicate

    def then(self, value: pl.Expr | KeyedValue) -> TracedChain:
        """Close the limb with its value; a plain expression reads no table."""
        return TracedChain((*self._limbs, (self._predicate, _as_keyed(value))))


def traced_when(predicate: pl.Expr) -> TracedWhen:
    """Start a traced ladder — the ``pl.when`` of a :class:`TracedChain`."""
    return TracedChain().when(predicate)


def keyed(site: TableKeySite, value: pl.Expr) -> KeyedValue:
    """Attach ``site``'s key to a value the site computes from its table.

    The key matches each of the site's key values by EQUALITY on the column the
    site reads; anything else — null included — is the site's ``DEFAULT``.
    """
    return KeyedValue(value, _site_key_expr(site))


def keyed_cqs_lookup(
    site: TableKeySite,
    table: dict[CQS, Decimal],
    unrated_default: pl.Expr | float,
) -> KeyedValue:
    """``cqs_table_lookup_expr`` on the site's column, with the site's key beside it."""
    return keyed(site, cqs_table_lookup_expr(site.column, table, unrated_default))


def supersede_key(supersedes: pl.Expr) -> pl.Expr:
    """``sa_rw_table_key`` after a step that replaces the whole weight without reading it.

    Pass the SAME predicate the step's value chain branches on, so the two cannot
    drift (``engine/branch_reason.py``'s guarantee). Where it holds the row's
    weight no longer depends on the key the ladder read, so the row reads
    ``NOT_TABLE_KEYED``; elsewhere the key stands. A null predicate keeps the
    key, exactly as ``when(null)`` keeps the weight in the value chain.
    """
    return (
        pl.when(supersedes)
        .then(pl.lit(NOT_TABLE_KEYED, dtype=table_key_dtype()))
        .otherwise(pl.col(SA_RW_TABLE_KEY))
        .alias(SA_RW_TABLE_KEY)
    )


def base_join_key_expr(sites: Sequence[TableKeySite]) -> pl.Expr:
    """The key of the CQS-table join the ladder's ``otherwise`` falls back on.

    The join (``risk_weights.py::_prepare_risk_weight_lookup``) prices a row off
    the table of its ``_lookup_class`` at its ``cqs``. A row of a class with a
    site reads that site's key; a row of any other class read no keyed table.
    """
    dtype = table_key_dtype()
    lookup_class = pl.col("_lookup_class")
    first, *rest = sites
    key = pl.when(lookup_class == first.lookup_class).then(_site_key_expr(first))
    for site in rest:
        key = key.when(lookup_class == site.lookup_class).then(_site_key_expr(site))
    return key.otherwise(pl.lit(NOT_TABLE_KEYED, dtype=dtype))


def _site_key_expr(site: TableKeySite) -> pl.Expr:
    """Match each of ``site``'s key values by equality; anything else is its DEFAULT."""
    dtype = table_key_dtype()
    column = pl.col(site.column)
    first, *rest = site.key_values
    key = pl.when(column == first).then(pl.lit(site.key_id(first), dtype=dtype))
    for key_value in rest:
        key = key.when(column == key_value).then(pl.lit(site.key_id(key_value), dtype=dtype))
    return key.otherwise(pl.lit(site.default_id, dtype=dtype))


def _as_keyed(value: pl.Expr | KeyedValue) -> KeyedValue:
    """A plain limb value read no keyed table."""
    if isinstance(value, KeyedValue):
        return value
    return KeyedValue(value, pl.lit(NOT_TABLE_KEYED, dtype=table_key_dtype()))
