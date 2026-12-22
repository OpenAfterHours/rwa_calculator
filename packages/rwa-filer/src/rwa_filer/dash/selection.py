"""
The one filter — by rule or by cell, and by kind of break — every view reads.

Pipeline position:
    the page address  ->  Selection  ->  the breaks the Fix, Templates and Map
        pages show  ->  the links between them, which carry it on

Key responsibilities:
- Read the filter from an address and write it back into one, so a filtered
  view can be bookmarked, shared and gone back from, and moving between the
  views keeps it.
- Say which breaks of a ``Triage`` it lets through. It hides breaks from a
  page; it never changes a count of what blocks the return, a verdict or a file.

References:
- rwa_filer.workflow.triage — the breaks, and what each kind means
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from rwa_filer.workflow.triage import KINDS

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_filer.readers.detail import Cell
    from rwa_filer.workflow.triage import Break, Triage

#: The address parameters of the filter. No page may use them for anything else.
RULE: Final = "rule"
CELL: Final = "cell"
KIND: Final = "kind"
PARAMETERS: Final = (RULE, CELL, KIND)
#: What parts the coordinates of ``cell=``: a character no code or member holds.
_SEPARATOR: Final = "~"
_COORDINATES: Final = 5


@dataclass(frozen=True)
class Selection:
    """What the person is looking at: one rule or one cell, one kind of break, or everything."""

    rule: str = ""
    cell: Cell | None = None
    kind: str = ""

    @classmethod
    def read(cls, params: Mapping[str, str]) -> Selection:
        """The filter an address asks for; a part that cannot be read is no filter.

        A rule and a cell are alternatives: an address with both keeps the cell.
        """
        cell = read_cell(params.get(CELL, ""))
        kind = params.get(KIND, "")
        return cls(
            rule="" if cell else params.get(RULE, "").strip(),
            cell=cell,
            kind=kind if kind in KINDS else "",
        )

    @property
    def active(self) -> bool:
        return bool(self.rule or self.cell or self.kind)

    @property
    def narrowed(self) -> bool:
        """Whether it names a rule or a cell, rather than only a kind."""
        return bool(self.rule or self.cell)

    @property
    def params(self) -> dict[str, str]:
        """The filter as address parameters, for a link that keeps it."""
        given = {RULE: self.rule, CELL: write_cell(self.cell) if self.cell else "", KIND: self.kind}
        return {name: value for name, value in given.items() if value}

    def of_kind(self, kind: str) -> Selection:
        """The same rule or cell, with only breaks of ``kind``."""
        return replace(self, kind=kind)

    def lets(self, item: Break) -> bool:
        """Whether a break passes the rule or cell; the kind is its group's to say."""
        if self.rule:
            return item.rule_id == self.rule
        return self.cell is None or item.reads(self.cell)

    def apply(self, found: Triage) -> Triage:
        """``found`` with only the breaks the filter shows."""
        if not self.active:
            return found
        of_kind = replace(found, groups=found.of_kind(self.kind)) if self.kind else found
        return of_kind.keeping(self.lets)


def write_cell(cell: Cell) -> str:
    """``cell`` as one address parameter."""
    return _SEPARATOR.join(part or "" for part in cell)


def read_cell(text: str) -> Cell | None:
    """The cell ``write_cell`` wrote, or ``None`` for anything else."""
    parts = text.split(_SEPARATOR)
    if len(parts) != _COORDINATES:
        return None
    table, sheet, open_key, row, column = parts
    if not (table and row and column):
        return None
    return table, sheet or None, open_key or None, row, column
