"""
One spelling for every coded input value: letter case and padding.

Pipeline position:
    Both pipeline entries, just before ``contracts/validation.py::
    scrub_non_finite_values`` and the input gate (``engine/loader.py`` at load,
    ``engine/pipeline.py::run_with_data`` for an in-memory book).

Key responsibilities:
- Rewrite a value of a constrained column (``data/schemas.py::
  COLUMN_VALUE_CONSTRAINTS``) that differs from a permitted value only in letter
  case or surrounding blanks to the permitted spelling
- Trim and upper-case currency and country codes (``ISO_CODE_COLUMNS``)
- Leave every other value alone, so the gate still reports it as supplied (DQ006)

The gate tests these columns whatever their letter case, but about half of the engine's
readers compare exactly. "Subordinated" therefore passed the gate and lost the 150%
subordinated-debt weight, and "gb" read as a foreign country, both without a finding
(P1.500). Normalising once here fixes the readers that exist and those still to be
written; ``tests/integration/test_input_spelling.py`` holds every permitted value to it.

References:
- PS1/26 Art. 133(5); CRR / PS1/26 Art. 139(2), 161(1): the subordinated treatments
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import polars as pl
import polars.selectors as cs

from rwa_calc.contracts.edges import brand, sealed_edge_of
from rwa_calc.contracts.validation import bundle_frames
from rwa_calc.data.schemas import COLUMN_VALUE_CONSTRAINTS, ISO_CODE_COLUMNS

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from rwa_calc.contracts.bundles import RawDataBundle

logger = logging.getLogger(__name__)

#: Where each nested CCR / SFT table of ``bundle_frames`` lives on the bundle. Every
#: other table is a field of ``RawDataBundle`` under its own name.
_NESTED_TABLES: dict[str, tuple[str, ...]] = {
    "ccr.trades": ("ccr", "trades", "trades"),
    "ccr.netting_sets": ("ccr", "netting_sets", "netting_sets"),
    "ccr.margin_agreements": ("ccr", "margin_agreements", "margin_agreements"),
    "ccr.ccr_collateral": ("ccr", "ccr_collateral", "ccr_collateral"),
    "ccr.failed_trades": ("ccr", "failed_trades", "failed_trades"),
    "ccr.default_fund_contributions": ("ccr", "default_fund_contributions"),
    "sft.trades": ("sft", "trades", "sft_trades"),
    "sft.collateral": ("sft", "collateral", "sft_collateral"),
}


def normalise_input_spelling(bundle: RawDataBundle) -> RawDataBundle:
    """Return ``bundle`` with coded values in their permitted spelling.

    One ``collect_all`` asks every table which of its coded columns hold a value to
    rewrite; only those columns are touched, and a clean bundle is returned as it is.
    """
    frames = {name: lf for name, lf in bundle_frames(bundle).items() if lf is not None}
    rules = {name: _rules(name) for name in frames}
    checked = [name for name in frames if rules[name]]
    if not checked:
        return bundle

    # A selector that matches nothing drops out of the select, so a table that does
    # not carry a column (an unsealed CCR leaf) needs no schema probe.
    flags = pl.collect_all(
        [
            frames[name].select(
                rule.respells(cs.by_name(column, require_all=False) & cs.string()).any()
                for column, rule in rules[name].items()
            )
            for name in checked
        ]
    )
    for name, found in zip(checked, flags, strict=True):
        dirty = [column for column in found.columns if found.height and found.item(0, column)]
        if not dirty:
            continue
        logger.info("%s: normalised the letter case or padding of %s", name, ", ".join(dirty))
        frame = frames[name].with_columns(
            rules[name][column].spelled(pl.col(column)).alias(column) for column in dirty
        )
        edge = sealed_edge_of(frames[name])
        path = _NESTED_TABLES.get(name, (name,))
        bundle = _with_frame(bundle, path, frame if edge is None else brand(frame, edge))
    return bundle


class _PermittedValues:
    """Respell a value as the permitted value it matches when case and blanks are ignored."""

    def __init__(self, permitted: Collection[str]) -> None:
        # Sorted, so two permitted spellings of one value ("FR", "fr") resolve alike
        # on every run. Both stay as supplied; only a third spelling ("Fr") moves.
        self._spelling = {value.lower(): value for value in sorted(permitted, reverse=True)}
        self._permitted = sorted(permitted)

    def respells(self, column: pl.Expr) -> pl.Expr:
        """True where the value is not permitted as written but is once respelled."""
        return column.is_in(self._permitted).not_() & _folded(column).is_in(list(self._spelling))

    def spelled(self, column: pl.Expr) -> pl.Expr:
        """The permitted spelling, or the value as supplied when there is none."""
        return (
            pl.when(self.respells(column))
            .then(_folded(column).replace_strict(self._spelling, default=None))
            .otherwise(column)
        )


class _IsoCode:
    """Respell a currency or country code: trimmed and in upper case."""

    def respells(self, column: pl.Expr) -> pl.Expr:
        """True where the code is padded or not in upper case."""
        return column.ne(self.spelled(column))

    def spelled(self, column: pl.Expr) -> pl.Expr:
        """The code as the engine compares it."""
        return column.str.strip_chars().str.to_uppercase()


def _rules(table: str) -> Mapping[str, _PermittedValues | _IsoCode]:
    """The respelling rule of each coded column of ``table``."""
    rules: dict[str, _PermittedValues | _IsoCode] = {
        column: _PermittedValues(permitted)
        for column, permitted in COLUMN_VALUE_CONSTRAINTS.get(table, {}).items()
    }
    return rules | {column: _IsoCode() for column in ISO_CODE_COLUMNS.get(table, ())}


def _folded(column: pl.Expr) -> pl.Expr:
    """A value with its case and surrounding blanks removed."""
    return column.str.strip_chars().str.to_lowercase()


def _with_frame(owner: Any, path: tuple[str, ...], frame: pl.LazyFrame) -> Any:
    """``owner`` with the frame at ``path`` replaced, rebuilding each bundle on the way."""
    field, *rest = path
    value = _with_frame(getattr(owner, field), tuple(rest), frame) if rest else frame
    return replace(owner, **{field: value})
