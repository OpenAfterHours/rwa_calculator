"""
The Fix page's content — what is left to do about a return, one thing at a time.

Pipeline position:
    FilteredBreaks  ->  todo_page / found_page / entry_page  ->  fix.html

Key responsibilities:
- Say in one line what is left: the figures to correct first, then what the
  file cannot hold, what to look into, and what only needs explaining.
- List the breaks by what there is to do about each, never as a list of rules.
- Show one entry in full, with the comparisons that fail and the correction it
  points to; and the same for the rule or cell the filter names.

The verdict is not worked out here. The page states the validation's own beside
this list: a break whose rule looks wrong still counts against the return.

References:
- rwa_filer.workflow.triage — the kinds of break, and how a figure is found
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from rwa_filer.dash.findings import KIND_HEADINGS, KIND_LABELS, KIND_NOTES, counted
from rwa_filer.workflow.triage import (
    KIND_CHECK,
    KIND_CORRECT,
    KIND_EXPLAIN,
    KIND_RECHECK,
    KIND_RULE,
    KIND_STRUCTURE,
    KINDS,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from rwa_filer.boe.issues import PublisherIssue
    from rwa_filer.dash.filter_bar import FilteredBreaks
    from rwa_filer.dash.findings import Comparison, Entry, Findings
    from rwa_filer.readers.detail import Cell
    from rwa_filer.validate.issue_labels import IssueNote
    from rwa_filer.workflow.triage import Break, Group, Triage

#: Comparisons a page shows before the rest are asked for, and how many more each time.
COMPARISONS_SHOWN: Final = 6
COMPARISONS_MORE: Final = 24
#: Entries one section lists. A return past it is filtered, not scrolled.
ENTRIES_SHOWN: Final = 100
_WORDS: Final = (
    "No",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
)


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class Section:
    """The entries of one kind, under one heading."""

    kind: str
    heading: str
    note: str
    entries: tuple[Entry, ...]
    left_out: int


@dataclass(frozen=True)
class BarPart:
    """One stretch of the bar that shares the breaks out by kind."""

    kind: str
    count: int
    label: str


@dataclass(frozen=True)
class TodoPage:
    """Everything left to do about a return."""

    headline: str
    lead: str
    bar: tuple[BarPart, ...]
    sections: tuple[Section, ...]
    untried: int


@dataclass(frozen=True)
class Comparisons:
    """The comparisons a page lists; ``more`` is how many to ask for next, or 0."""

    listed: tuple[Comparison, ...]
    total: int
    more: int


@dataclass(frozen=True)
class FoundPage:
    """What the filter found: the breaks of one rule, or on one cell."""

    over: str
    title: str
    text: str
    sections: tuple[Section, ...]
    comparisons: Comparisons


@dataclass(frozen=True)
class EntryPage:
    """One thing to do, in full.

    Attributes:
        entry: What it is.
        comparisons: Its breaks.
        cell: The cell it is about, or the first one it read, for the links to
            the template and the map; ``None`` where it has no cell.
        typed: The figure the rules point to, as the correction form takes it.
        data_type: The type of that figure's cell.
        also: The other cells that report the same figure, corrected with it.
        note / issue: The known issue, for an entry whose rule looks wrong.
    """

    entry: Entry
    comparisons: Comparisons
    cell: Cell | None
    typed: str
    data_type: str
    also: tuple[Cell, ...]
    note: IssueNote | None
    issue: PublisherIssue | None


def todo_page(view: FilteredBreaks) -> TodoPage:
    """What is left to do about a return, as its filter shows it."""
    return TodoPage(
        headline=headline(view.every),
        lead=_lead(view.every),
        bar=tuple(
            BarPart(kind, count, _bar_label(view.every, kind))
            for kind in KINDS
            if (count := view.every.count(kind))
        ),
        sections=_sections(view.findings, view.shown),
        untried=view.findings.triage.untried,
    )


def found_page(view: FilteredBreaks, wanted: int = COMPARISONS_SHOWN) -> FoundPage:
    """What the filter's rule or cell turns up; for a filter that names one."""
    findings, selection = view.findings, view.selection
    if selection.cell is not None:
        name = findings.name(selection.cell)
        over = f"Cell {findings.address_text(selection.cell)}"
        title = findings.held(selection.cell).value or "Not reported"
        text = f"{name.row}: {name.figure}" if name.figure != name.row else name.row
    else:
        over = f"Rule {selection.rule}"
        title = findings.rule_name(selection.rule)
        text = findings.published(selection.rule)
    return FoundPage(
        over=over,
        title=title,
        text=text if text != title else "",
        sections=_sections(findings, view.shown),
        comparisons=_comparisons(
            findings,
            view.shown.breaks,
            [selection.cell] if selection.cell is not None else [],
            wanted,
        ),
    )


def entry_page(findings: Findings, group: Group, wanted: int = COMPARISONS_SHOWN) -> EntryPage:
    """One group of breaks, in full."""
    figure = group.figure
    note, issue = findings.issue(group)
    about = (figure.cell, *figure.also) if figure else ()
    return EntryPage(
        entry=findings.entry(group),
        # A finding about the return is not a comparison: its message says what is wrong.
        comparisons=_comparisons(
            findings, group.breaks if group.finding is None else (), about, wanted
        ),
        cell=group.anchor,
        typed=_typed(figure.expected) if figure else "",
        data_type=findings.data_type(figure.cell) if figure else "",
        also=figure.also if figure else (),
        note=note,
        issue=issue,
    )


def headline(found: Triage) -> str:
    """What is left to do, in a few words: the first kind of work there is."""
    first = next((kind for kind in KINDS if found.count(kind)), None)
    groups = len(found.of_kind(first)) if first else 0
    if first == KIND_CORRECT:
        return f"{number_word(groups)} figure{_s(groups)} to correct"
    if first == KIND_STRUCTURE:
        return f"{number_word(groups)} thing{_s(groups)} the file cannot hold"
    if first == KIND_CHECK:
        return f"{number_word(groups)} check{_s(groups)} to look into"
    if first == KIND_RECHECK:
        return f"{number_word(groups)} thing{_s(groups)} to double-check"
    return "No figure to correct" if first else "Nothing to fix"


def number_word(number: int) -> str:
    """``Two``, or ``11`` past ten."""
    return _WORDS[number] if number < len(_WORDS) else f"{number:,}"


# =============================================================================
# Private helpers
# =============================================================================


def _lead(found: Triage) -> str:
    """What the breaks under the headline come from, and what the rest need."""
    total = len(found.breaks)
    if not total:
        return "No rule that ran breaks on this return."
    first = next(kind for kind in KINDS if found.count(kind))
    rest = total - found.count(first)
    opening = _opening(found, first)
    if not rest or first in (KIND_RULE, KIND_EXPLAIN):
        return opening
    left_alone = found.count(KIND_RULE) + found.count(KIND_EXPLAIN)
    if left_alone == rest:
        needs = "needs" if rest == 1 else "need"
        return f"{opening} The other {rest:,} {needs} no change to your figures."
    return f"{opening} Work through the rest in the order below."


def _opening(found: Triage, first: str) -> str:
    """What the headline's own breaks come from; ``first`` is their kind."""
    count, groups = found.count(first), len(found.of_kind(first))
    if first == KIND_CORRECT:
        causes = "They cause" if groups > 1 else "It causes"
        total = len(found.breaks)
        if count == total:
            return f"{causes} {counted(count, 'break')}, and there are no others."
        return f"{causes} {count:,} of the {counted(total, 'break')}."
    if first == KIND_STRUCTURE:
        return "The taxonomy has no place for them, so the return cannot be filed yet."
    if first == KIND_CHECK:
        one = "It fails" if count == 1 else f"It fails in {count:,} places"
        fails = one if groups == 1 else "Each one fails"
        return f"{fails}, and the return alone does not show which figure is wrong."
    if first == KIND_RECHECK:
        doubt = "It does not stop a build, but it looks"
        return f"{doubt if groups == 1 else 'They do not stop a build, but they look'} wrong."
    if first == KIND_RULE:
        comes = "comes" if count == 1 else "come"
        return (
            f"{counted(count, 'break')} {comes} from published rules "
            "that look wrong, not from your figures."
        )
    needs = "needs" if count == 1 else "need"
    return (
        f"{counted(count, 'Warning')} {needs} a reason when you submit, if the figures are right."
    )


def _bar_label(found: Triage, kind: str) -> str:
    groups = len(found.of_kind(kind))
    if kind == KIND_CORRECT:
        return f"from {number_word(groups).lower()} wrong figure{_s(groups)}"
    return KIND_LABELS[kind][:1].lower() + KIND_LABELS[kind][1:]


def _sections(findings: Findings, found: Triage) -> tuple[Section, ...]:
    sections = []
    for kind in KINDS:
        groups = found.of_kind(kind)
        if groups:
            sections.append(
                Section(
                    kind=kind,
                    heading=KIND_HEADINGS[kind],
                    note=KIND_NOTES[kind],
                    entries=tuple(findings.entry(group) for group in groups[:ENTRIES_SHOWN]),
                    left_out=max(0, len(groups) - ENTRIES_SHOWN),
                )
            )
    return tuple(sections)


def _comparisons(
    findings: Findings, breaks: tuple[Break, ...], about: Iterable[Cell], wanted: int
) -> Comparisons:
    shown = max(1, wanted)
    marked = tuple(about)
    return Comparisons(
        listed=tuple(findings.comparison(item, marked) for item in breaks[:shown]),
        total=len(breaks),
        more=min(len(breaks), shown + COMPARISONS_MORE) if len(breaks) > shown else 0,
    )


def _typed(value: float | None) -> str:
    """A number as the correction form reads it back: all its digits, no grouping."""
    if value is None:
        return ""
    return f"{value:.0f}" if value.is_integer() else repr(value)


def _s(number: int) -> str:
    return "" if number == 1 else "s"
