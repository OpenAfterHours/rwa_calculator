"""
What there is to do about a return, as the pages show it.

Pipeline position:
    OpenedReturn + its Triage  ->  Findings  ->  the Fix, Templates and Map pages

Key responsibilities:
- Turn each group of breaks into one entry a list can show: what it is about,
  what is reported, what the rules point to, and what to do.
- Lay each break out as the comparison it is — ``6,670,000 should equal
  6,760,000`` — with a caption on every figure that says only what tells it
  apart from the others.
- Suggest the rules and the cells a filter could be set to, from a few typed
  words.
- Hold no judgement of its own. The groups, their figures and their kinds are
  ``workflow.triage``'s, the sides of a comparison are the engine's own
  numbers, and the names are ``workflow.plain_names``'s.

References:
- rwa_filer.workflow.triage — the groups, and what each kind means
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Final

from rwa_filer.dash.grid import EvidenceCell, display_value, evidence_cells
from rwa_filer.dash.selection import Selection
from rwa_filer.release import release_rulebook
from rwa_filer.validate.structure import (
    FINDING_CELL_NOT_REPORTABLE,
    FINDING_CHOICE_NOT_LISTED,
    FINDING_DENOMINATION_CURRENCY,
    FINDING_DUPLICATE_FACT,
    FINDING_EMPTY_RETURN,
    FINDING_HEADER_INVALID,
    FINDING_INCONSISTENT_DATAPOINT,
    FINDING_INDICATOR_INVALID,
    FINDING_MONETARY_ACCURACY,
    FINDING_OPEN_KEY_INVALID,
    FINDING_PERCENTAGE_SCALE,
    FINDING_REFERENCE_DATE_OUTSIDE_RELEASE,
    FINDING_ROUNDED_DATAPOINT,
    FINDING_SHEET_INVALID,
    FINDING_UNKNOWN_TABLE,
    FINDING_VALUE_TYPE,
)
from rwa_filer.workflow.figure_search import coordinates
from rwa_filer.workflow.plain_names import (
    CellName,
    cell_name,
    issue_heading,
    publisher_label,
    rule_name,
    sentence,
    shortened,
    template_code,
    template_name,
)
from rwa_filer.workflow.triage import (
    KIND_CHECK,
    KIND_CORRECT,
    KIND_EXPLAIN,
    KIND_RECHECK,
    KIND_RULE,
    KIND_STRUCTURE,
    KINDS,
)
from rwa_filer.xbrl.filing_rules import FINDING_FILING_RULE
from rwa_filer.xbrl.reader import FINDING_FACT_NOT_INDICATED, FINDING_UNKNOWN_DATAPOINT

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from rwa_filer.boe.catalogue import Rule
    from rwa_filer.boe.engine import CellAddress
    from rwa_filer.boe.issues import PublisherIssue
    from rwa_filer.dash.workspace import OpenedReturn
    from rwa_filer.readers.detail import Cell
    from rwa_filer.validate.issue_labels import IssueNote
    from rwa_filer.workflow.triage import Break, Group, Triage

# =============================================================================
# Constants
# =============================================================================

#: How a kind of break is named on the filter, and over its list.
KIND_LABELS: Final = {
    KIND_CORRECT: "To correct",
    KIND_STRUCTURE: "Not accepted",
    KIND_CHECK: "To look into",
    KIND_RECHECK: "To double-check",
    KIND_RULE: "Rule looks wrong",
    KIND_EXPLAIN: "To explain",
}
KIND_HEADINGS: Final = {
    KIND_CORRECT: "Correct these figures",
    KIND_STRUCTURE: "Not accepted in the file",
    KIND_CHECK: "Look into these",
    KIND_RECHECK: "Double-check these",
    KIND_RULE: "Keep these figures",
    KIND_EXPLAIN: "Explain when you submit",
}
KIND_NOTES: Final = {
    KIND_CORRECT: "Several rules agree on what each figure should be. Check it against your source.",
    KIND_STRUCTURE: "The taxonomy has no place for these, so the return cannot be filed with them.",
    KIND_CHECK: "Each rule fails, and the return alone does not show which of its figures is wrong.",
    KIND_RECHECK: "These do not stop a build, but each one looks wrong. Check them before you file.",
    KIND_RULE: "The published rule looks wrong here, not your return. Each one says what to do.",
    KIND_EXPLAIN: "A Warning does not stop the submission, but the regulator expects a reason.",
}
#: What a finding about the return itself is about, in a few words; its message has the detail.
_FINDING_TITLES: Final = {
    FINDING_UNKNOWN_TABLE: "A table this return does not have",
    FINDING_CELL_NOT_REPORTABLE: "Figures in cells that cannot be reported",
    FINDING_SHEET_INVALID: "A sheet the template does not have",
    FINDING_OPEN_KEY_INVALID: "A row or sheet with a key the template does not accept",
    FINDING_DUPLICATE_FACT: "The same cell is reported more than once",
    FINDING_VALUE_TYPE: "Values of the wrong type",
    FINDING_INCONSISTENT_DATAPOINT: "One figure is reported with two values",
    FINDING_HEADER_INVALID: "The return's header is not accepted",
    FINDING_EMPTY_RETURN: "The return holds no figures",
    FINDING_INDICATOR_INVALID: "A template is not declared as it should be",
    FINDING_REFERENCE_DATE_OUTSIDE_RELEASE: "The reference date is outside this taxonomy release",
    FINDING_MONETARY_ACCURACY: "Figures are stated less precisely than permitted",
    FINDING_DENOMINATION_CURRENCY: "Amounts in a row that does not name their currency",
    FINDING_PERCENTAGE_SCALE: "Percentages that may be 100 times too large",
    FINDING_CHOICE_NOT_LISTED: "Choices that are not on the cell's list",
    FINDING_ROUNDED_DATAPOINT: "One figure is reported with a rounding difference",
    FINDING_UNKNOWN_DATAPOINT: "The file holds a figure this return has no cell for",
    FINDING_FACT_NOT_INDICATED: "Figures in a template not declared as reported",
    FINDING_FILING_RULE: "The file does not follow a Filing Manual rule",
}
#: What to do about each finding that blocks nothing. A figure that is right can stay; a
#: choice off its list or a date off its release may still be refused at the gateway.
_RECHECK_ADVICE: Final = {
    FINDING_PERCENTAGE_SCALE: (
        "Compare these with your source: 45% is reported as 0.45, not 45. If they are right, "
        "keep them. They do not stop a build, and you owe the regulator no reason for them."
    ),
    FINDING_CHOICE_NOT_LISTED: (
        "Take a choice from the cell's list, unless you know that the taxonomy accepts this "
        "one. It does not stop a build, but the regulator's validator may refuse the file."
    ),
    FINDING_ROUNDED_DATAPOINT: (
        "If the difference is only rounding, there is nothing to do: the file holds one figure, "
        "the most accurate of those given. If you did not expect a difference, check the cells "
        "against your source."
    ),
    FINDING_REFERENCE_DATE_OUTSIDE_RELEASE: (
        "Check the reference date. If it is right, open the return again with the release in "
        "force on that date: the regulator accepts a filing against no other."
    ),
    FINDING_FILING_RULE: (
        "The Filing Manual recommends this, and does not require it. It is about the file you "
        "opened: a file built here is written afresh, and follows it."
    ),
}
_RELATIONS: Final = {
    "=": "should equal",
    ">=": "should be at least",
    "<=": "should be at most",
    ">": "should be more than",
    "<": "should be less than",
    "!=": "should differ from",
    "in": "should be one of the allowed values",
}
#: Figures of one side of a comparison listed before the rest are counted.
TERMS_SHOWN: Final = 8
#: Breaks the panel beside a sheet or the map lays out. Past this, the filter finds them.
PANEL_BREAKS: Final = 80
#: Suggestions of each sort under the filter box, before and after something is typed.
SUGGESTED_UNPROMPTED: Final = 4
SUGGESTED: Final = 8
#: Typed words that say what sort of code follows, and match nothing themselves.
_FILLER: Final = frozenset({"row", "column", "col", "cell", "rule", "sheet", "template"})


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class Term:
    """One figure of a comparison.

    Attributes:
        value: The figure as its cell shows it; ``empty`` where nothing is reported.
        caption: What tells it apart from the comparison's other figures.
        title: Its whole address, in words.
        cell: Its coordinates.
        marked: Whether it is the figure the page is about.
        reported: Whether the return holds it.
    """

    value: str
    caption: str
    title: str
    cell: Cell
    marked: bool
    reported: bool


@dataclass(frozen=True)
class Side:
    """One side of a comparison: its figures, and what the rule makes of them.

    ``adds`` is whether they simply add up to ``total``; where they do not, the
    page lists them without a sign, since the rule does something else to them.
    ``hidden`` counts the figures left out, the empty ones first.
    """

    terms: tuple[Term, ...]
    total: str
    adds: bool
    hidden: int


@dataclass(frozen=True)
class Comparison:
    """One break, as the comparison that does not hold."""

    key: str
    rule_id: str
    name: str
    published: str
    severity: str
    where: str
    left: Side
    relation: str
    right: Side
    off: str
    message: str

    @property
    def is_error(self) -> bool:
        return self.severity == "ERROR"


@dataclass(frozen=True)
class Entry:
    """One thing to do, as a list shows it.

    Attributes:
        key: The group's key, which its own page is addressed by.
        kind: The group's kind.
        title: What it is about, in a few words.
        template: The template it is on, by number and short name; empty for a
            finding about the return as a whole.
        place: Where on the template; empty for a rule, which has many places.
        value / expected: The figure reported, and what the rules point to
            (``KIND_CORRECT`` only).
        advice: What to do about it.
        breaks / rules: How many breaks it holds, of how many rules.
        extent: How much it covers, for a list: its breaks, or the cells a
            finding about the return names; empty for a finding with none.
        is_error: Whether it stops the return being accepted.
        status: One phrase for a list: how sure the cause is, or its severity.
    """

    key: str
    kind: str
    title: str
    template: str
    place: str
    value: str
    expected: str
    advice: str
    breaks: int
    rules: int
    extent: str
    is_error: bool
    status: str
    group: Group


@dataclass(frozen=True)
class PanelGroup:
    """One entry with its breaks, for the panel beside a sheet or the map.

    ``left_out`` is how many of its breaks the panel has no room for.
    """

    entry: Entry
    comparisons: tuple[Comparison, ...]
    left_out: int


@dataclass(frozen=True)
class Suggestion:
    """A rule or a cell the filter could be set to."""

    title: str
    detail: str
    count: str
    kind: str
    selection: Selection


@dataclass(frozen=True)
class Suggestions:
    """What a filter box offers for the words typed into it."""

    rules: tuple[Suggestion, ...] = ()
    cells: tuple[Suggestion, ...] = ()

    @property
    def first(self) -> Suggestion | None:
        """What Enter picks: the best rule, or the best cell where no rule matches."""
        return next(iter((*self.rules, *self.cells)), None)


class Findings:
    """One validated return's breaks, named, laid out and searchable.

    Made once for a validation and kept (``DashContext.findings``): the names
    and the figures it looks up are the same for every page of it.
    """

    def __init__(self, opened: OpenedReturn, found: Triage) -> None:
        self.opened = opened
        self.triage = found
        self._pack = opened.pack
        self._names: dict[Cell, CellName] = {}
        self._rule_names: dict[str, str] = {}

    # -- entries ------------------------------------------------------------------

    def entry(self, group: Group) -> Entry:
        """``group`` as a list shows it."""
        figure = group.figure
        title, place = self._title(group)
        name = self.name(group.anchor) if group.anchor else None
        return Entry(
            key=group.key,
            kind=group.kind,
            title=title,
            template=f"{name.code} {name.template}" if name else "",
            place=place,
            value=self.figure_text(figure.cell, figure.value) if figure else "",
            expected=self.figure_text(figure.cell, figure.expected) if figure else "",
            advice=self._advice(group),
            breaks=len(group.breaks),
            rules=len(group.rule_ids),
            extent=_extent(group),
            is_error=group.is_error,
            status=self._status(group),
            group=group,
        )

    def entries(self, found: Triage, kind: str) -> tuple[Entry, ...]:
        """Every entry of one kind in ``found``, which may be a filtered triage."""
        return tuple(self.entry(group) for group in found.of_kind(kind))

    def issue(self, group: Group) -> tuple[IssueNote | None, PublisherIssue | None]:
        """The known issue behind a ``KIND_RULE`` group, and its label on the group's first rule."""
        if group.issue_id is None:
            return None, None
        report = self.opened.validation.report
        notes = report.notes_for(group.rule_ids[0]) if report else ()
        note = next((item for item in notes if item.issue_id == group.issue_id), None)
        return note, self.opened.release.issues.issue(group.issue_id)

    def panel(self, found: Triage, first: str = "") -> tuple[PanelGroup, ...]:
        """The groups of ``found`` with their breaks laid out, ``first`` before the others.

        ``first`` is a group's key or a break's; the panel holds ``PANEL_BREAKS``
        breaks in all, so a return with thousands still draws at once.
        """
        room, listed = PANEL_BREAKS, []
        for group in sorted(found.groups, key=lambda item: not _holds(item, first)):
            if not room:
                break
            breaks = sorted(group.breaks, key=lambda item: item.key != first)[:room]
            room -= len(breaks)
            listed.append(
                PanelGroup(
                    entry=self.entry(group),
                    comparisons=tuple(self.comparison(item, group.figure_cells) for item in breaks),
                    left_out=len(group.breaks) - len(breaks),
                )
            )
        return tuple(listed)

    # -- comparisons --------------------------------------------------------------

    def comparison(self, item: Break, about: Iterable[Cell] = ()) -> Comparison:
        """``item`` laid out as the comparison that fails; ``about`` is the figure to mark."""
        marked = frozenset(about)
        captions = self._captions(item.cells)
        first = next(iter((*item.left, *item.right)), None)
        kind = self.data_type(coordinates(first)) if first else ""
        return Comparison(
            key=item.key,
            rule_id=item.rule_id,
            name=self.rule_name(item.rule_id),
            published=item.message or self.published(item.rule_id),
            severity=item.severity,
            where=self._where(item),
            left=self._side(
                item.left or item.cells,
                item.left_value,
                captions,
                marked,
                kind,
                every=item.relation is None,
            ),
            relation=_RELATIONS.get(item.relation or "", ""),
            right=self._side(item.right, item.right_value, captions, marked, kind),
            off=_off(item, kind),
            message=item.message,
        )

    def _side(
        self,
        addresses: Sequence[CellAddress],
        value: float | None,
        captions: Mapping[Cell, str],
        marked: frozenset[Cell],
        kind: str,
        *,
        every: bool = False,
    ) -> Side:
        """One side; ``every`` lists empty figures beside reported ones, not only counts them.

        Where a rule is not one comparison, an empty cell is often what it is about.
        """
        cells = [coordinates(address) for address in addresses]
        held = [self.held(cell) for cell in cells]
        amounts = [item.amount for item in held]
        adds = value is not None and math.isclose(
            math.fsum(amount or 0.0 for amount in amounts), value, rel_tol=1e-9, abs_tol=1e-6
        )
        # The marked figure is always listed; then what is reported; then what is empty.
        order = sorted(
            range(len(cells)), key=lambda i: (cells[i] not in marked, not held[i].value, i)
        )
        reported = len(held) if every else sum(bool(item.value) for item in held)
        room = max(1, min(TERMS_SHOWN, reported)) if cells else 0
        listed = sorted(order[:room])
        return Side(
            terms=tuple(
                Term(
                    value=held[i].value or "empty",
                    caption=captions[cells[i]],
                    title=self.address_text(cells[i]),
                    cell=cells[i],
                    marked=cells[i] in marked,
                    reported=bool(held[i].value),
                )
                for i in listed
            ),
            total="" if value is None else display_value(value, None, kind),
            adds=adds,
            hidden=len(cells) - len(listed),
        )

    def _captions(self, addresses: Sequence[CellAddress]) -> dict[Cell, str]:
        """A caption for each cell: the parts of its address that differ between them."""
        cells = [coordinates(address) for address in addresses]
        names = [self.name(cell) for cell in cells]
        parts = ("code", "sheet", "row", "column")
        differing = [part for part in parts if len({getattr(name, part) for name in names}) > 1]
        captions = {}
        for cell, name in zip(cells, names, strict=True):
            told = [shortened(getattr(name, part), 56) for part in differing if getattr(name, part)]
            captions[cell] = ", ".join(told) or f"{name.code}, {shortened(name.figure, 56)}"
        # Two long names cut at the same word say nothing apart; their codes do.
        counts = Counter(captions.values())
        for cell, caption in captions.items():
            if counts[caption] > 1:
                codes = {"row": cell[3], "column": cell[4]}
                told = [codes[part] for part in differing if part in codes]
                captions[cell] = " ".join((*told, caption))
        return captions

    def _where(self, item: Break) -> str:
        """The template and sheet a break is on: its first cell's."""
        if not item.cells:
            return ""
        name = self.name(coordinates(item.cells[0]))
        return ", ".join(part for part in (name.code, name.sheet) if part)

    # -- names and figures --------------------------------------------------------

    def rule_name(self, rule_id: str) -> str:
        """What a rule checks, or what a finding about the return is about."""
        known = self._rule_names.get(rule_id)
        if known is None:
            rule = self._rules.get(rule_id)
            known = rule_name(rule, self._pack) if rule else _FINDING_TITLES.get(rule_id, rule_id)
            self._rule_names[rule_id] = known
        return known

    def is_rule(self, rule_id: str) -> bool:
        """Whether ``rule_id`` is a published rule, not the code of a finding."""
        return rule_id in self._rules

    def published(self, rule_id: str) -> str:
        """The publisher's own words for a rule; empty where it gives none."""
        rule = self._rules.get(rule_id)
        return sentence(publisher_label(rule)) if rule else ""

    def name(self, cell: Cell) -> CellName:
        """``cell`` in words."""
        known = self._names.get(cell)
        if known is None:
            known = self._names[cell] = cell_name(self._pack, cell)
        return known

    def address_text(self, cell: Cell) -> str:
        """``cell``'s whole address: ``OF 07.00, Corporates, row 0010, column 0220``."""
        name = self.name(cell)
        parts = (name.code, name.sheet, f"row {cell[3]}", f"column {cell[4]}")
        return ", ".join(part for part in parts if part)

    def held(self, cell: Cell) -> _Held:
        """What a cell some break read holds, as it is shown and as a number."""
        return self._held.get(cell) or _Held("", None, "")

    def data_type(self, cell: Cell) -> str:
        return self.held(cell).data_type

    def figure_text(self, cell: Cell, value: float | None) -> str:
        """``value`` as ``cell`` would show it."""
        if value is None:
            return "Not reported"
        return display_value(value, None, self.data_type(cell))

    # -- suggestions --------------------------------------------------------------

    def suggest(self, words: str, found: Triage) -> Suggestions:
        """The rules and cells of ``found``'s breaks that match every word, the most broken first."""
        needles = _needles(words)
        limit = SUGGESTED if needles else SUGGESTED_UNPROMPTED
        rules: dict[str, list[str]] = {}
        cells: dict[Cell, dict[str, str]] = {}
        for group in found.groups:
            for item in group.breaks:
                rules.setdefault(item.rule_id, []).append(group.kind)
                for address in item.cells:
                    cells.setdefault(coordinates(address), {}).setdefault(item.rule_id, group.kind)
        named = [
            (rule_id, kinds)
            for rule_id, kinds in rules.items()
            if _matches(needles, self._rule_text(rule_id))
        ]
        named.sort(key=lambda item: (item[0].lower() != words.strip().lower(), -len(item[1])))
        placed = [
            (cell, kinds) for cell, kinds in cells.items() if _matches(needles, self._text(cell))
        ]
        placed.sort(key=lambda item: -len(item[1]))
        return Suggestions(
            rules=tuple(
                Suggestion(
                    title=self.rule_name(rule_id),
                    detail=rule_id,
                    count=counted(len(kinds), "break"),
                    kind=min(kinds, key=KINDS.index),
                    selection=Selection(rule=rule_id),
                )
                for rule_id, kinds in named[:limit]
            ),
            cells=tuple(
                Suggestion(
                    title=self.address_text(cell),
                    detail=f"{self.held(cell).value or 'Not reported'}, {self.name(cell).figure}",
                    count=counted(len(kinds), "rule"),
                    kind=min(kinds.values(), key=KINDS.index),
                    selection=Selection(cell=cell),
                )
                for cell, kinds in placed[:limit]
            ),
        )

    # -- private ------------------------------------------------------------------

    @cached_property
    def _rules(self) -> dict[str, Rule]:
        rulebook = release_rulebook(self.opened.release.version, self._pack.info.module)
        return {rule.rule_id: rule for rule in rulebook.rules} if rulebook else {}

    @cached_property
    def _held(self) -> dict[Cell, _Held]:
        """Every cell a break read, with what it holds: one look-up for the whole return."""
        addresses = {
            coordinates(address): address for item in self.triage.breaks for address in item.cells
        }
        shown: dict[Cell, EvidenceCell] = {
            coordinates(item.address): item
            for item in evidence_cells(self.opened, list(addresses.values()))
        }
        amounts = dict(self._amounts(shown))
        return {
            cell: _Held(item.value, amounts.get(cell), item.data_type)
            for cell, item in shown.items()
        }

    def _amounts(self, wanted: Mapping[Cell, EvidenceCell]) -> Iterable[tuple[Cell, float]]:
        columns = ("table", "sheet", "open_key", "row", "column", "value")
        for *cell, value in self.opened.ret.facts.select(columns).iter_rows():
            if value is not None and tuple(cell) in wanted:
                yield tuple(cell), value

    @cached_property
    def _texts(self) -> dict[object, str]:
        return {}

    def _rule_text(self, rule_id: str) -> str:
        """What the filter box searches for a rule."""
        text = self._texts.get(rule_id)
        if text is None:
            rule = self._rules.get(rule_id)
            codes = {
                table.filing_indicator
                for code in (rule.tables if rule else ())
                if (table := self._pack.table(code)) is not None
            }
            words = (rule_id, self.rule_name(rule_id), self.published(rule_id))
            text = self._texts[rule_id] = " ".join((*words, *map(template_code, codes))).lower()
        return text

    def _text(self, cell: Cell) -> str:
        """What the filter box searches for a cell."""
        text = self._texts.get(cell)
        if text is None:
            name, value = self.name(cell), self.held(cell).value
            codes = (part for part in cell if part)
            words = (name.code, name.sheet, name.row, name.column, *codes)
            text = self._texts[cell] = " ".join((*words, value, value.replace(",", ""))).lower()
        return text

    def _title(self, group: Group) -> tuple[str, str]:
        """What a group is about, and where on its template, where that is one place."""
        if group.figure is not None:
            name = self.name(group.figure.cell)
            title = ", ".join(part for part in (name.figure, name.sheet) if part)
            codes = f"Row {group.figure.cell[3]}, column {group.figure.cell[4]}"
            return title, codes if name.figure == name.row else f"{codes}: {name.row}"
        if group.issue_id is not None:
            issue = self.opened.release.issues.issue(group.issue_id)
            return (issue_heading(issue) if issue else group.issue_id), ""
        return self.rule_name(group.rule_ids[0]), ""

    @staticmethod
    def _status(group: Group) -> str:
        if group.kind == KIND_RULE:
            return "Rule at fault" if group.sure else "Rule probably at fault"
        return "Error" if group.is_error else "Warning"

    def _advice(self, group: Group) -> str:
        if group.figure is not None:
            expected = self.figure_text(group.figure.cell, group.figure.expected)
            breaks = len(group.breaks)
            every = {1: "the break here clears", 2: "both breaks here clear"}
            return (
                f"{group.figure.agreeing} checks work this figure out at {expected}. "
                f"With it, {every.get(breaks, f'all {breaks:,} breaks here clear')} "
                "and no new one appears. "
                "Check it against your source before you use it."
            )
        if group.kind == KIND_RULE:
            issue = self.opened.release.issues.issue(group.issue_id or "")
            return issue.meanwhile if issue else ""
        if group.finding is not None:
            message = group.finding.message
            if group.kind == KIND_RECHECK:
                return _RECHECK_ADVICE.get(group.finding.code, message)
            return message
        if group.kind == KIND_EXPLAIN:
            return (
                "Check the figures. If they are right, keep them: a Warning does not stop the "
                "submission, but you need to explain it when you submit."
            )
        return (
            "An Error stops the submission. At least one figure below is wrong or missing, and "
            "this check alone cannot say which. Compare them with your source."
        )


def counted(number: int, noun: str) -> str:
    """``1 break``, ``2,000 breaks``."""
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


# =============================================================================
# Private helpers
# =============================================================================


@dataclass(frozen=True)
class _Held:
    """What a cell holds: as it is shown, as a number where it is one, and its type."""

    value: str
    amount: float | None
    data_type: str


def _extent(group: Group) -> str:
    """``2 breaks``, or ``40 cells`` for a finding, which is one break however many it names."""
    if group.finding is None:
        return counted(len(group.breaks), "break")
    cells = len(group.breaks[0].cells)
    return counted(cells, "cell") if cells else ""


def _holds(group: Group, key: str) -> bool:
    """Whether ``key`` names ``group`` or one of its breaks."""
    return bool(key) and (group.key == key or any(item.key == key for item in group.breaks))


def _off(item: Break, kind: str) -> str:
    """How far a comparison is from holding, in the unit of its figures."""
    gap = item.gap
    if gap is None or item.relation not in {"=", ">=", "<=", ">", "<"}:
        return ""
    amount = display_value(round(abs(gap), 6 if abs(gap) < 1 else 2), None, kind)
    if item.relation == "=":
        return f"Off by {amount}"
    if gap == 0:
        return ""
    return f"{'Over' if gap > 0 else 'Short'} by {amount}"


def _needles(words: str) -> tuple[str, ...]:
    """What was typed, as the words to look for: ``r0010`` finds row 0010."""
    typed = re.split(r"[\s,/]+", words.lower())
    plain = (re.sub(r"^[rcz](?=\d)", "", word) for word in typed)
    return tuple(word for word in plain if word and word not in _FILLER)


def _matches(needles: tuple[str, ...], text: str) -> bool:
    return all(needle in text for needle in needles)


def template_title(opened: OpenedReturn, table: str) -> str:
    """``OF 07.00 Credit risk: standardised`` for a table of it."""
    known = opened.pack.table(table)
    if known is None:
        return table
    code = known.filing_indicator
    return f"{template_code(code)} {template_name(code, known.title)}"
