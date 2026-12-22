"""
The filter bar — what the Fix, Templates and Map pages share.

Pipeline position:
    Findings + the review filter + the page's Selection  ->  FilteredBreaks
        ->  _filter_bar.html, and the page under it

Key responsibilities:
- Hold a return's breaks as a page shows them: first without those the review
  filter hides, then with only those the rule, cell and kind picked let through.
- Count what the bar shows: every kind there is, as the rule or cell picked
  leaves it, and how many breaks of how many are on the page.

References:
- rwa_filer.dash.selection — the filter itself, and its address
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

from rwa_filer.dash.findings import KIND_LABELS
from rwa_filer.dash.selection import Selection
from rwa_filer.workflow.triage import KINDS

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_filer.dash.findings import Findings
    from rwa_filer.readers.detail import Cell
    from rwa_filer.validate.review import ReviewFilter
    from rwa_filer.workflow.triage import CellMark, Triage


@dataclass(frozen=True)
class KindChoice:
    """One kind of break the bar offers; ``kind`` is empty for all of them."""

    kind: str
    label: str
    count: int
    selection: Selection
    current: bool


@dataclass(frozen=True)
class FilteredBreaks:
    """A return's breaks as one page shows them.

    Attributes:
        findings: Every break, named.
        selection: What the page is filtered to.
        every: The breaks the review filter shows.
        shown: Those of them the selection lets through.
        hidden: How many the review filter hides.
    """

    findings: Findings
    selection: Selection
    every: Triage
    shown: Triage
    hidden: int

    @cached_property
    def kinds(self) -> tuple[KindChoice, ...]:
        """All, then each kind the return has, counted under the rule or cell picked."""
        placed = self.selection.of_kind("").apply(self.every)
        choices = [("", "All", len(placed.breaks))]
        choices += [
            (kind, KIND_LABELS[kind], placed.count(kind))
            for kind in KINDS
            if self.every.count(kind)
        ]
        return tuple(
            KindChoice(
                kind, label, count, self.selection.of_kind(kind), kind == self.selection.kind
            )
            for kind, label, count in choices
        )

    @cached_property
    def label(self) -> str:
        """The rule or the cell picked, as the bar names it."""
        if self.selection.rule:
            return f"Rule {self.selection.rule}"
        if self.selection.cell is not None:
            return f"Cell {self.findings.address_text(self.selection.cell)}"
        return ""

    @cached_property
    def marks(self) -> Mapping[Cell, CellMark]:
        """Every cell a break read, whatever the page is filtered to."""
        return self.every.marks()

    @property
    def total(self) -> int:
        return len(self.every.breaks)

    @property
    def count(self) -> int:
        return len(self.shown.breaks)


def filtered_breaks(
    findings: Findings, review: ReviewFilter, params: Mapping[str, str]
) -> FilteredBreaks:
    """The breaks a page shows, from its address and the browser's review filter."""
    selection = Selection.read(params)
    every = findings.triage.reviewed(findings.opened.validation, review)
    return FilteredBreaks(
        findings=findings,
        selection=selection,
        every=every,
        shown=selection.apply(every),
        hidden=len(findings.triage.breaks) - len(every.breaks),
    )
