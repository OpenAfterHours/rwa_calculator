"""
Triage — a return's breaks, grouped by what a preparer has to do about each.

Pipeline position:
    CanonicalReturn + its ReturnValidation  ->  triage  ->  Triage
        ->  the dashboard's Fix, Templates and Map pages

Key responsibilities:
- Turn the breaks of a validation into a short list of things to do. One wrong
  figure usually breaks several rules, so a list of broken rules reads as many
  problems where there is one.
- Put each break in exactly one group, of one kind:

  - ``correct`` — one figure is behind the breaks, and the rules agree on its
    value (``workflow.figure_search`` says when that may be claimed);
  - ``structure`` — the file holds something the taxonomy does not accept;
  - ``check`` — an Error with no single figure behind it;
  - ``recheck`` — something that can be filed and looks wrong: a percentage
    over 1,250%, say. No published rule breaks, so nothing is owed for it;
  - ``rule`` — the published rule is known to be wrong here, or open to
    question (the publisher-issue register);
  - ``explain`` — a Warning, which does not stop the return but is explained.

- Never change a verdict. Every break of the validation is here once, with the
  severity the validation gave it.

References:
- rwa_filer.validate.issue_labels — where a known issue applies
- BoE XBRL Filing Manual — an Error rejects the return, a Warning is explained
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from rwa_filer.boe.catalogue import SEVERITY_ERROR, SEVERITY_WARNING
from rwa_filer.boe.engine import (
    REASON_DEACTIVATED_BY_PUBLISHER,
    REASON_NOT_REPORTED,
    REASON_UNKNOWN_TABLE,
    REASON_UNSUPPORTED,
    STATUS_FAIL,
    CellAddress,
    _Store,
    _trace_indexed,
    evaluation_place,
)
from rwa_filer.boe.issues import ATTRIBUTION_CERTAIN
from rwa_filer.validate.issue_labels import evaluation_issues
from rwa_filer.validate.structure import FINDING_INCONSISTENT_DATAPOINT
from rwa_filer.workflow.figure_search import (
    Clash,
    DataPoints,
    FigureSearch,
    FoundFigure,
    coordinates,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from rwa_filer.boe.engine import Evaluation
    from rwa_filer.model import CanonicalReturn
    from rwa_filer.readers.detail import Cell
    from rwa_filer.validate.checker import Finding
    from rwa_filer.validate.returns import ReturnValidation
    from rwa_filer.validate.review import ReviewFilter
    from rwa_filer.workflow.figure_search import Figure

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

KIND_CORRECT: Final = "correct"
KIND_STRUCTURE: Final = "structure"
KIND_CHECK: Final = "check"
KIND_RECHECK: Final = "recheck"
KIND_RULE: Final = "rule"
KIND_EXPLAIN: Final = "explain"
#: Every kind, in the order the work is done (see the module docstring).
KINDS: Final = (
    KIND_CORRECT,
    KIND_STRUCTURE,
    KIND_CHECK,
    KIND_RECHECK,
    KIND_RULE,
    KIND_EXPLAIN,
)

#: Rules that cannot run on this return, whatever one cell of it holds.
_NEVER_RUN: Final = frozenset(
    {
        REASON_DEACTIVATED_BY_PUBLISHER,
        REASON_NOT_REPORTED,
        REASON_UNKNOWN_TABLE,
        REASON_UNSUPPORTED,
    }
)


#: One sheet of a table: the table, its sheet code and its open-axis member.
type Sheet = tuple[str, str | None, str | None]


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class Break:
    """One unsatisfied evaluation of one rule, or one finding about the return itself.

    Attributes:
        rule_id: The rule, or the finding's code (``STR007``).
        severity: ``ERROR`` or ``WARNING``, as the validation ran it.
        occurrence: Its position among the rule's breaks, which is its
            position in ``RuleResult.failures``.
        place: Where the rule was evaluated, in words.
        relation: The comparison at the top of the rule; ``None`` where the
            rule is not one comparison.
        left / right: The cells each side read, in rule order. A rule that is
            not one comparison has every cell on the left.
        cells: Every cell it read, each once.
        left_value / right_value: Each side's number, where it is one.
        issues: The known issues whose footprint holds this break.
        sure: Whether one of them is certain to be the cause.
        message: What the finding says; empty for a rule.
    """

    rule_id: str
    severity: str
    occurrence: int
    place: str = ""
    relation: str | None = None
    left: tuple[CellAddress, ...] = ()
    right: tuple[CellAddress, ...] = ()
    cells: tuple[CellAddress, ...] = ()
    left_value: float | None = None
    right_value: float | None = None
    issues: tuple[str, ...] = ()
    sure: bool = False
    message: str = ""

    @property
    def key(self) -> str:
        """What an address names the break by: ``boe_b0713.2``."""
        return f"{self.rule_id}.{self.occurrence}"

    @property
    def is_error(self) -> bool:
        return self.severity == SEVERITY_ERROR

    @property
    def gap(self) -> float | None:
        """``left - right``; ``None`` where a side is not a number."""
        if self.left_value is None or self.right_value is None:
            return None
        return self.left_value - self.right_value

    def reads(self, cell: Cell) -> bool:
        """Whether it read ``cell``, reported or not."""
        return any(coordinates(address) == cell for address in self.cells)


@dataclass(frozen=True)
class Group:
    """One thing to do, with the breaks it is about.

    Attributes:
        key: What an address names the group by; the same for the same return.
        kind: One of ``KINDS``.
        breaks: Its breaks, in the validation's order.
        figure: The figure to correct (``KIND_CORRECT`` only).
        issue_id: The known issue (``KIND_RULE`` only).
        finding: The finding about the return itself (``KIND_STRUCTURE`` and
            ``KIND_RECHECK`` only).
    """

    key: str
    kind: str
    breaks: tuple[Break, ...]
    figure: Figure | None = None
    issue_id: str | None = None
    finding: Finding | None = None

    @property
    def rule_ids(self) -> tuple[str, ...]:
        """The rules it holds breaks of, each once."""
        return tuple(dict.fromkeys(item.rule_id for item in self.breaks))

    @property
    def figure_cells(self) -> frozenset[Cell]:
        """The cells it says to correct: the figure's, and those reporting the same figure."""
        return frozenset((self.figure.cell, *self.figure.also)) if self.figure else frozenset()

    @property
    def anchor(self) -> Cell | None:
        """The cell it is shown at: its figure's, or else the first its breaks read."""
        if self.figure:
            return self.figure.cell
        addresses = (address for item in self.breaks for address in item.cells)
        return next(map(coordinates, addresses), None)

    @property
    def is_error(self) -> bool:
        """Whether any of its breaks stops the return being accepted."""
        return any(item.is_error for item in self.breaks)

    @property
    def sure(self) -> bool:
        """Whether every break is certain to be the known issue's."""
        return bool(self.breaks) and all(item.sure for item in self.breaks)


@dataclass(frozen=True)
class CellMark:
    """How the breaks that read a cell mark it on a drawing of its sheet.

    Attributes:
        kind: The first kind, in the order the work is done, of those breaks.
        figure: Whether it is a figure to correct.
        breaks: The breaks that read it.
    """

    kind: str
    figure: bool
    breaks: tuple[Break, ...]


@dataclass(frozen=True)
class Triage:
    """Every break of a validation, in groups.

    ``untried`` is how many worked-out values were left untried, the search
    having reached its limit: some breaks to look into may then have one
    figure behind them after all.
    """

    groups: tuple[Group, ...] = ()
    untried: int = 0

    @property
    def breaks(self) -> tuple[Break, ...]:
        return tuple(item for group in self.groups for item in group.breaks)

    @property
    def figures(self) -> tuple[Cell, ...]:
        """The cells to correct, in the order of their groups."""
        return tuple(
            cell
            for group in self.groups
            for cell in sorted(group.figure_cells, key=lambda place: tuple(map(str, place)))
        )

    def count(self, kind: str) -> int:
        """How many breaks are in groups of ``kind``."""
        return sum(len(group.breaks) for group in self.of_kind(kind))

    def of_kind(self, kind: str) -> tuple[Group, ...]:
        return tuple(group for group in self.groups if group.kind == kind)

    def named(self, key: str) -> tuple[Break, ...]:
        """The breaks an address names: a whole group's, or one of them."""
        group = self.group(key)
        if group is not None:
            return group.breaks
        return tuple(item for item in self.breaks if item.key == key)

    def correcting(self, cell: Cell) -> Group | None:
        """The group that says to correct ``cell``, if one does."""
        return next((group for group in self.groups if cell in group.figure_cells), None)

    def group(self, key: str) -> Group | None:
        return next((group for group in self.groups if group.key == key), None)

    def marks(self) -> dict[Cell, CellMark]:
        """Every cell a break read, and how it is marked."""
        found: dict[Cell, CellMark] = {}
        for group in self.groups:
            figures = group.figure_cells
            for item in group.breaks:
                for cell in map(coordinates, item.cells):
                    known = found.get(cell)
                    found[cell] = CellMark(
                        kind=min(group.kind, known.kind, key=KINDS.index) if known else group.kind,
                        figure=cell in figures or (known is not None and known.figure),
                        breaks=(*(known.breaks if known else ()), item),
                    )
        return found

    def sheets(self) -> Counter[Sheet]:
        """How many breaks read each sheet."""
        return Counter(
            sheet
            for item in self.breaks
            for sheet in {coordinates(address)[:3] for address in item.cells}
        )

    def on_sheet(self, sheet: Sheet) -> Triage:
        """The groups with only the breaks that read a cell of one sheet."""
        return self.keeping(
            lambda item: any(coordinates(address)[:3] == sheet for address in item.cells)
        )

    def keeping(self, wanted: Callable[[Break], bool]) -> Triage:
        """The groups with only the breaks ``wanted`` lets through; none is left empty."""
        kept = (
            replace(group, breaks=tuple(item for item in group.breaks if wanted(item)))
            for group in self.groups
        )
        return replace(self, groups=tuple(group for group in kept if group.breaks))

    def reviewed(self, validation: ReturnValidation, review: ReviewFilter) -> Triage:
        """The groups with only the breaks the review filter shows."""
        if not review.active:
            return self
        results = validation.report.results if validation.report is not None else ()
        hidden = {
            (result.rule_id, index)
            for result in results
            if result.status == STATUS_FAIL
            for index, failure in enumerate(result.failures)
            if review.hides(result.severity, failure)
        }
        return self.keeping(
            lambda item: (
                not review.hides_severity(item.severity)
                and (item.rule_id, item.occurrence) not in hidden
            )
        )


def triage(ret: CanonicalReturn, validation: ReturnValidation) -> Triage:
    """Group every break of ``validation`` by what to do about it.

    Args:
        ret: The return the validation is of, with any drafted override applied.
        validation: Its validation.
    """
    advisories = (*validation.release_findings, *validation.advisories)
    found = [
        *_finding_groups(validation.structure, KIND_STRUCTURE),
        *_finding_groups(advisories, KIND_RECHECK),
    ]
    clashes = _clashes(validation)
    broken, unsatisfied, figures, untried = _search(ret, validation, clashes)
    breaks = [*broken, *_clash_breaks(clashes, validation)]
    groups = [*_break_groups(breaks, figures), *found]
    logger.info(
        "triaged %d break(s) of %d evaluation(s) into %d group(s), %d figure(s) found",
        len(breaks),
        unsatisfied,
        len(groups),
        len(figures),
    )
    order = {kind: index for index, kind in enumerate(KINDS)}
    groups.sort(key=lambda group: (order[group.kind], not group.is_error, -len(group.breaks)))
    return Triage(tuple(groups), untried=untried)


# =============================================================================
# Private helpers — the breaks
# =============================================================================


def _search(
    ret: CanonicalReturn, validation: ReturnValidation, clashes: Sequence[Clash]
) -> tuple[list[Break], int, list[FoundFigure], int]:
    """The rule breaks, how many there are, the figures found, and the values left untried."""
    report, rulebook = validation.report, validation.rulebook
    if report is None or rulebook is None:
        return [], 0, [], 0
    severity = {
        result.rule_id: result.severity for result in report.results if result.status == STATUS_FAIL
    }
    if not severity and not clashes:
        return [], 0, [], 0
    enforced = {rule.rule_id: rule for rule in rulebook.enforced(validation.pack.info.module)}
    store = _Store(ret, validation.pack, validation.accuracy)
    trace = _trace_indexed(store, [enforced[rule_id] for rule_id in severity], max_failures=0)
    unsatisfied = [item for item in trace.evaluations if not item.holds]
    runnable = [
        enforced[result.rule_id] for result in report.results if result.reason not in _NEVER_RUN
    ]
    search = FigureSearch(ret, store, runnable, validation.release.issues)
    figures = search.run(unsatisfied, trace.cells, clashes)
    breaks = _rule_breaks(unsatisfied, severity, validation)
    return breaks, len(trace.evaluations), figures, search.untried


def _rule_breaks(
    unsatisfied: Iterable[Evaluation], severity: Mapping[str, str], validation: ReturnValidation
) -> list[Break]:
    """Each unsatisfied evaluation, in the validation's order, with its known issues."""
    notes = validation.report.issue_notes if validation.report is not None else ()
    certain = {
        (note.rule_id, note.issue_id) for note in notes if note.attribution == ATTRIBUTION_CERTAIN
    }
    register, module = validation.release.issues, validation.pack.info.module
    occurrence: Counter[str] = Counter()
    found: list[Break] = []
    for item in unsatisfied:
        issues = evaluation_issues(item, notes, register, module) or ()
        sides = dict.fromkeys((*item.left, *item.right))
        others = sorted(item.cells - set(sides), key=lambda cell: str(coordinates(cell)))
        found.append(
            Break(
                rule_id=item.rule_id,
                severity=severity[item.rule_id],
                occurrence=occurrence[item.rule_id],
                place=evaluation_place(item.place),
                relation=item.relation,
                left=item.left,
                right=item.right,
                cells=(*sides, *others),
                left_value=item.left_value,
                right_value=item.right_value,
                # A certain cause is named before a possible one.
                issues=tuple(sorted(issues, key=lambda i: (item.rule_id, i) not in certain)),
                sure=any((item.rule_id, issue) in certain for issue in issues),
            )
        )
        occurrence[item.rule_id] += 1
    return found


def _clashes(validation: ReturnValidation) -> list[Clash]:
    """The data points reported with different values, one entry each (``STR007``).

    The finding lists every such cell of a table together; what belongs
    together is the cells of one data point, in whichever tables they are.
    """
    points = DataPoints(validation.pack)
    found: dict[tuple[int | None, str | None], list[CellAddress]] = defaultdict(list)
    for finding in validation.structure:
        if finding.code == FINDING_INCONSISTENT_DATAPOINT:
            for address in _positions(finding):
                found[(points.of(address), address.open_key)].append(address)
    return [Clash(tuple(cells)) for cells in found.values()]


def _clash_breaks(clashes: Sequence[Clash], validation: ReturnValidation) -> list[Break]:
    """A break for each clash: its first cell against the others."""
    values = {
        address: position.value
        for finding in validation.structure
        if finding.code == FINDING_INCONSISTENT_DATAPOINT
        for address, position in zip(_positions(finding), finding.positions, strict=True)
    }
    return [
        Break(
            rule_id=FINDING_INCONSISTENT_DATAPOINT,
            severity=SEVERITY_ERROR,
            occurrence=index,
            relation="=",
            left=clash.cells[:1],
            right=clash.cells[1:],
            cells=clash.cells,
            left_value=values[clash.cells[0]],
            right_value=next(
                (
                    values[cell]
                    for cell in clash.cells[1:]
                    if values[cell] != values[clash.cells[0]]
                ),
                None,
            ),
            message="One figure is reported with two different values.",
        )
        for index, clash in enumerate(clashes)
    ]


def _finding_groups(findings: Iterable[Finding], kind: str) -> list[Group]:
    """Each finding about the return itself as a group of its own, but for the clashes."""
    groups: list[Group] = []
    occurrence: Counter[str] = Counter()
    for finding in findings:
        if finding.code == FINDING_INCONSISTENT_DATAPOINT:
            continue
        index = occurrence[finding.code]
        occurrence[finding.code] += 1
        cells = _positions(finding)
        item = Break(
            rule_id=finding.code,
            severity=finding.severity,
            occurrence=index,
            left=cells,
            cells=cells,
            message=finding.message,
        )
        groups.append(Group(f"{finding.code}-{index}", kind, breaks=(item,), finding=finding))
    return groups


def _positions(finding: Finding) -> tuple[CellAddress, ...]:
    """The cells a finding is about, leaving out what has no cell."""
    return tuple(
        CellAddress(item.table, item.sheet, item.open_key, item.row, item.column)
        for item in finding.positions
        if item.table is not None and item.row is not None and item.column is not None
    )


# =============================================================================
# Private helpers — the groups
# =============================================================================


def _break_groups(breaks: Sequence[Break], figures: Sequence[FoundFigure]) -> list[Group]:
    """Every break in one group: its figure's, its known issue's, or its rule's."""
    groups = [
        Group(
            key="-".join(("figure", *(part or "" for part in item.figure.cell))),
            kind=KIND_CORRECT,
            breaks=tuple(breaks[index] for index in sorted(item.clears)),
            figure=item.figure,
        )
        for item in figures
    ]
    placed = {index for item in figures for index in item.clears}
    by_issue: dict[str, list[Break]] = defaultdict(list)
    by_rule: dict[str, list[Break]] = defaultdict(list)
    for index, item in enumerate(breaks):
        if index in placed:
            continue
        if item.issues:
            by_issue[item.issues[0]].append(item)
        elif item.rule_id == FINDING_INCONSISTENT_DATAPOINT:
            # Each is its own figure: nothing joins two of them.
            by_rule[f"{item.rule_id}-{item.occurrence}"].append(item)
        else:
            by_rule[item.rule_id].append(item)
    groups.extend(
        Group(issue_id, KIND_RULE, tuple(items), issue_id=issue_id)
        for issue_id, items in by_issue.items()
    )
    groups.extend(
        Group(
            key,
            KIND_EXPLAIN if items[0].severity == SEVERITY_WARNING else KIND_CHECK,
            tuple(items),
        )
        for key, items in by_rule.items()
    )
    return groups
