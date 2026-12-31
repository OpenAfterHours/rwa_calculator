"""
The figure behind several breaks — found from the rules, and tried on the engine.

Pipeline position:
    triage's breaks + the return's index  ->  FigureSearch  ->  FoundFigure, one per figure
        ->  workflow.triage

Key responsibilities:
- Work out, for each broken equality, the value that would mend it in each cell
  it read, one cell at a time. ``A = B + C`` broken by 90 gives three values:
  one for A, one for B, one for C. On its own it cannot say which is wrong.
- Name a figure only when all of this holds:

  1. at least ``MIN_AGREEING`` breaks give the SAME value for it;
  2. with that value in the cell, the engine finds those breaks gone and no
     other rule broken. A rule the publisher-issue register says fails correct
     returns does not count against the value where that issue applies;
  3. it is the only figure that all the breaks gone with it read, so no other
     single figure could explain them. A cell a rule read as empty counts, and
     so does a cell a sum may be missing without the rule naming it;
  4. no other figure does as well for a break the two share.

- Go on from the return as it would be with the figures found so far, so a
  break that read two wrong figures is still cleared once both are found.

A value found this way is what the published rules agree on. It is not proof
the figure is wrong: the preparer checks it against the source.

How the work is kept small: trying a value runs only the rules that read the
cell, over an index made once, and stops after ``MAX_EVALUATIONS`` evaluations.

References:
- rwa_filer.boe.engine — the evaluations, and the check that a value works
- rwa_filer.boe.grammar — a rule's own text, for each cell's part in it
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Final

from rwa_filer.boe import grammar
from rwa_filer.boe.engine import (
    CellAddress,
    _Amount,
    _trace_indexed,
    effective_decimals,
)
from rwa_filer.boe.issues import EFFECT_FAILS_CORRECT_RETURNS
from rwa_filer.model import rounding_allowance
from rwa_filer.validate.structure import local_name

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from rwa_filer.boe.catalogue import Rule
    from rwa_filer.boe.engine import CellFact, Evaluation, _Store, _TableData
    from rwa_filer.boe.issues import IssueRegister
    from rwa_filer.model import CanonicalReturn
    from rwa_filer.readers.detail import Cell
    from rwa_filer.taxonomy.pack import Table, TaxonomyPack

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

#: How many breaks must give the same value before a figure is named. One break
#: points at every cell it reads equally.
MIN_AGREEING: Final = 2
#: How far apart two values may be and still agree, as a share of the change they
#: make, where the rules' rounding allowances would let them be further apart.
AGREEMENT_SHARE: Final = Decimal("0.05")
#: Rule evaluations the search may make on one return, a few seconds of work.
#: A return with a handful of wrong figures uses a fraction of it.
MAX_EVALUATIONS: Final = 25_000

#: Decimal places a worked-out value is given to, by metric type. A type not
#: here holds no number, so no value is worked out for it.
_PLACES: Final = {
    "monetary": Decimal("0.01"),
    "integer": Decimal(1),
    "percentage": Decimal("0.000001"),
    "decimal": Decimal("0.000001"),
}

#: A cell in the engine's own index: (table, (sheet, member, row, column)).
type _Slot = tuple[str, tuple[str | None, str | None, str, str]]
#: A figure: the data point, its open-axis member, and the value it holds. Two
#: cells that show one data point with one value are one figure.
type _FigureId = tuple[object, ...]
#: An evaluation: its rule and its place.
type Key = tuple[str, tuple[tuple[str, str], ...]]


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class Figure:
    """The one figure behind a group of breaks.

    Attributes:
        cell: Where the return reports it, or would.
        also: The other cells of the return that report the same figure, and
            have to change with it.
        value: What it holds; ``None`` where the cell is empty.
        expected: The value the rules agree on.
        agreeing: How many breaks each gave that value on their own.
    """

    cell: Cell
    also: tuple[Cell, ...]
    value: float | None
    expected: float
    agreeing: int


@dataclass(frozen=True)
class FoundFigure:
    """A figure the search settled on, and the breaks it clears, by position."""

    figure: Figure
    clears: frozenset[int]


@dataclass(frozen=True)
class Clash:
    """One data point the return reports with different values: the cells, as reported."""

    cells: tuple[CellAddress, ...]


class FigureSearch:
    """Looks for the figures whose correction clears several breaks at once.

    ``store`` is the return's index. The search changes it — a figure found is
    written into it — so it must be the caller's own, used for nothing else
    afterwards.
    """

    def __init__(
        self,
        ret: CanonicalReturn,
        store: _Store,
        rules: Sequence[Rule],
        issues: IssueRegister,
    ) -> None:
        self._store = store
        self._readers = _Readers(rules, store.pack)
        self._points = DataPoints(store.pack)
        self._issues = issues
        self._slots = _slots_by_figure(store)
        self._written = _written_cells(ret)
        self._readings: list[_Reading] = []
        self._breaks: dict[Key, int] = {}
        self._broken: set[Key] = set()
        self._clashes: dict[int, Clash] = {}
        #: Per rule, its equalities that hold, by figure (``_held_by``).
        self._holding: dict[str, dict[_FigureId, list[tuple[Decimal, Decimal, Decimal]]]] = {}
        #: What each claim tried on the return as it is came to.
        self._outcomes: dict[_Claim, _Outcome] = {}
        #: How much of the engine's work the search has used (``MAX_EVALUATIONS``).
        self.evaluations = 0
        self.untried = 0

    def run(
        self,
        unsatisfied: Sequence[Evaluation],
        cells: Mapping[CellAddress, CellFact],
        clashes: Sequence[Clash] = (),
    ) -> list[FoundFigure]:
        """The figures found, the one behind most breaks first.

        A break's position is its place in ``unsatisfied``, then in ``clashes``.

        Args:
            unsatisfied: Every broken evaluation of the return.
            cells: What each reported cell they read holds.
            clashes: The figures the return reports with different values.
        """
        self._breaks = {evaluation_key(item): index for index, item in enumerate(unsatisfied)}
        self._broken = set(self._breaks)
        self._readings = [self._rule_reading(item, cells) for item in unsatisfied]
        for clash in clashes:
            self._clashes[len(self._readings)] = clash
            self._readings.append(self._clash_reading(clash))

        found: list[FoundFigure] = []
        open_breaks = set(range(len(self._readings)))
        settled: set[tuple[_FigureId, Decimal]] = set()
        while claims := [
            claim
            for claim in _claims(self._readings, open_breaks)
            if (claim.figure, claim.value) not in settled
        ]:
            level = [claim for claim in claims if len(claim.by) == len(claims[0].by)]
            tried = [claim for claim in level if self._tried(claim, open_breaks)]
            if not tried:
                self.untried = len(claims)
                break
            works = [claim for claim in tried if self._outcomes[claim].works]
            rivals = [*works, *(claim for claim in level if claim not in self._outcomes)]
            winner = next(
                (
                    claim
                    for claim in works
                    if not any(
                        other.figure != claim.figure and other.by & claim.by for other in rivals
                    )
                ),
                None,
            )
            figure = self._figure(winner) if winner is not None else None
            if winner is None or figure is None:
                settled.update((claim.figure, claim.value) for claim in tried)
                continue
            clears = self._outcomes[winner].clears
            found.append(FoundFigure(figure, frozenset(clears)))
            open_breaks -= clears
            self._keep(winner, open_breaks)
            # What did not work before may work on the return as it is now.
            settled = {(winner.figure, winner.value)}
        return found

    # -- what each break gives ----------------------------------------------------

    def _rule_reading(
        self, evaluation: Evaluation, cells: Mapping[CellAddress, CellFact]
    ) -> _Reading:
        """What a broken rule read, and the value it gives each figure on its own."""
        rule = self._readers.rule(evaluation.rule_id)
        reads: set[object] = {self._id(address) for address in evaluation.cells}
        if rule is None:
            return _Reading(frozenset(reads))
        # A sum reads whatever is reported, so a figure left out of one is a
        # cell the rule never names. Two breaks of the same sum share that gap.
        reads |= {
            (item.table, item.rows, item.columns, item.sheets, evaluation.place)
            for item in grammar.references(rule.tree)
            if item.sequence
        }
        reading = _Reading(frozenset(reads))
        # A rule known to be wrong here gives no value.
        equality = None if self._excused(evaluation) else self._equality(evaluation, cells)
        if equality is None:
            return reading
        for figure, (weight, address) in equality.shares.items():
            places = _PLACES.get(self._data_type(address))
            if weight and places is not None:
                change = -equality.gap / weight
                value = (_number(cells.get(address)) + change).quantize(places)
                allowed = equality.tolerance / abs(weight)
                reading.gives[figure] = _Given(value, change, allowed, address)
        return reading

    def _equality(
        self, evaluation: Evaluation, cells: Mapping[CellAddress, CellFact]
    ) -> _Equality | None:
        """The evaluation as figures and weights; ``None`` for a rule that is not one such sum."""
        rule = self._readers.rule(evaluation.rule_id)
        terms = self._readers.terms(rule) if rule is not None else None
        if terms is None or evaluation.relation != "=" or len(evaluation.comparisons) != 1:
            return None
        comparison = evaluation.comparisons[0]
        if comparison.difference is None:
            return None
        gap = Decimal(str(comparison.difference))
        shares: dict[_FigureId, tuple[Decimal, CellAddress]] = {}
        total = Decimal(0)
        for address in dict.fromkeys((*evaluation.left, *evaluation.right)):
            weight = sum((weight for codes, weight in terms if codes.name(address)), Decimal(0))
            total += weight * _number(cells.get(address))
            figure = self._id(address)
            if figure is not None:
                before, first = shares.get(figure, (Decimal(0), address))
                shares[figure] = (before + weight, first)
        # The weights are read off the rule's text. If they do not add up to
        # the difference the engine found, the text was read wrongly.
        if abs(total - gap) > max(Decimal("0.000001"), abs(gap) * Decimal("0.000000001")):
            return None
        return _Equality(gap, Decimal(str(comparison.tolerance)), shares)

    def _clash_reading(self, clash: Clash) -> _Reading:
        """Two cells of one data point: each gives the other's value."""
        reading = _Reading(frozenset(self._id(address) for address in clash.cells))
        held = [(address, self._held(address)) for address in clash.cells]
        if len({value for _, value in held}) != 2:  # noqa: PLR2004 - a third value names no one
            return reading
        for address, value in held:
            other = next(item for _, item in held if item != value)
            figure = self._id(address)
            if figure is not None and value is not None and other is not None:
                given = _Given(other, other - value, Decimal(0), address)
                reading.gives.setdefault(figure, given)
        return reading

    # -- trying a value -----------------------------------------------------------

    def _tried(self, claim: _Claim, open_breaks: set[int]) -> bool:
        """Whether the claim has been tried on the return as it is, trying it if there is room."""
        if claim not in self._outcomes and self.evaluations < MAX_EVALUATIONS:
            self._outcomes[claim] = self._try(claim, open_breaks)
        return claim in self._outcomes

    def _try(self, claim: _Claim, open_breaks: set[int]) -> _Outcome:
        """What the claimed value changes.

        An equality that holds with the figure as it is mostly settles it: the
        value would break it, which needs no run of the engine to see. Then the
        rules that gave the value are run first, for the same reason.
        """
        slots = self._slots_of(claim)
        gave = {key[0] for key, index in self._breaks.items() if index in claim.by}
        rules = sorted(self._readers.of(slots), key=lambda rule: rule.rule_id not in gave)
        names = frozenset(rule.rule_id for rule in rules)
        fails = _Outcome(names)
        change = claim.value - (self._held(claim.cells[0]) or Decimal(0))
        if any(
            abs(gap + weight * change) > tolerance
            for rule in rules
            for gap, weight, tolerance in self._held_by(rule).get(claim.figure, ())
        ):
            return fails
        tables = self._with_value(claim)
        kept = {code: self._store.tables[code] for code in tables}
        self._store.tables.update(tables)
        still: set[Key] = set()
        try:
            for rule in rules:
                broken = self._broken_by(rule)
                if any(self._breaks.get(key) in claim.by for key in broken) or any(
                    key not in self._broken and not self._excused(item)
                    for key, item in broken.items()
                ):
                    return fails
                still |= set(broken)
            agreed = {
                index
                for index, clash in self._clashes.items()
                if len({self._held(item) for item in clash.cells}) == 1
            }
        finally:
            self._store.tables.update(kept)
        gone = {key for key in self._broken if key[0] in names} - still
        clears = open_breaks & (agreed | {self._breaks[key] for key in gone if key in self._breaks})
        if not claim.by <= clears or not _is_alone(claim.figure, clears, self._readings):
            return fails
        return _Outcome(names, frozenset(clears), frozenset(still))

    def _broken_by(self, rule: Rule) -> dict[Key, Evaluation]:
        """The rule's evaluations that do not hold on the return as it is."""
        trace = _trace_indexed(self._store, [rule], max_failures=0, comparisons=False)
        self.evaluations += len(trace.evaluations)
        return {evaluation_key(item): item for item in trace.evaluations if not item.holds}

    def _held_by(self, rule: Rule) -> Mapping[_FigureId, list[tuple[Decimal, Decimal, Decimal]]]:
        """The rule's equalities that hold now, by each figure in them: gap, weight, tolerance."""
        known = self._holding.get(rule.rule_id)
        if known is None:
            known = self._holding[rule.rule_id] = defaultdict(list)
            if self._readers.terms(rule) is not None:
                trace = _trace_indexed(self._store, [rule], max_failures=0)
                self.evaluations += len(trace.evaluations)
                for item in trace.evaluations:
                    if not item.holds or self._excused(item):
                        continue
                    equality = self._equality(item, trace.cells)
                    if equality is None:
                        continue
                    for figure, (weight, _) in equality.shares.items():
                        known[figure].append((equality.gap, weight, equality.tolerance))
        return known

    def _with_value(self, claim: _Claim) -> dict[str, _TableData]:
        """The tables the claimed figure is in, copied, with the value in each of its cells."""
        address = claim.cells[0]
        changed: dict[str, _TableData] = {}
        for code, key in self._slots_of(claim):
            if code not in changed:
                data = self._store.data(code)
                assert data is not None  # noqa: S101 - a slot names a table of the pack
                changed[code] = _copied(data)
            data = changed[code]
            held = data.cells.get(key)
            if isinstance(held, _Amount):
                data.cells[key] = replace(held, value=claim.value)
                continue
            point, kind = self._points.of(address), self._data_type(address)
            if point is not None:
                decimals, _ = effective_decimals(None, kind, self._store.accuracy)
                data.add(key, _Amount(claim.value, rounding_allowance(decimals), kind), point)
        return changed

    def _keep(self, claim: _Claim, open_breaks: set[int]) -> None:
        """Go on from the return with the value in: its index, and what is still broken."""
        outcome = self._outcomes[claim]
        self._store.tables.update(self._with_value(claim))
        self._slots = _slots_by_figure(self._store)
        self._broken = {key for key in self._broken if key[0] not in outcome.rules} | outcome.still
        # What any of these rules had to say was about the return as it was.
        for rule_id in outcome.rules:
            self._holding.pop(rule_id, None)
        self._outcomes = {
            other: kept for other, kept in self._outcomes.items() if not kept.rules & outcome.rules
        }
        again = {
            key
            for key in outcome.still
            if (index := self._breaks.get(key)) is not None and index in open_breaks
        }
        names = sorted({key[0] for key in again})
        rules = [rule for name in names if (rule := self._readers.rule(name)) is not None]
        trace = _trace_indexed(self._store, rules, max_failures=0)
        for evaluation in trace.evaluations:
            if (key := evaluation_key(evaluation)) in again:
                self._readings[self._breaks[key]] = self._rule_reading(evaluation, trace.cells)

    def _excused(self, evaluation: Evaluation) -> bool:
        """Whether a known issue says a correct return breaks the rule where it was run."""
        module = self._store.pack.info.module
        return any(
            issue.effect == EFFECT_FAILS_CORRECT_RETURNS
            and (entry := issue.rule(module, evaluation.rule_id)) is not None
            and entry.inside(evaluation.cells)
            for issue in self._issues.for_rule(module, evaluation.rule_id)
        )

    # -- naming a cell ------------------------------------------------------------

    def _slots_of(self, claim: _Claim) -> list[_Slot]:
        """Every cell of the index that shows the claimed figure."""
        return self._slots.get(claim.figure) or [self._slot(claim.cells[0])]

    def _figure(self, claim: _Claim) -> Figure | None:
        """The claim as a page shows it; ``None`` where the return has no such cell to correct."""
        votes = Counter(self._readings[index].gives[claim.figure].cell for index in claim.by)
        address = max(claim.cells, key=lambda item: votes[item])
        places = [coordinates(address), *map(self._place, self._slots.get(claim.figure, ()))]
        cells = tuple(
            dict.fromkeys(self._written[place] for place in places if place in self._written)
        )
        held = self._held(address)
        if held is not None and not cells:
            return None
        cell = cells[0] if held is not None else coordinates(address)
        return Figure(
            cell=cell,
            also=tuple(other for other in cells if other != cell),
            value=None if held is None else float(held),
            expected=float(claim.value),
            agreeing=len(claim.by),
        )

    def _id(self, address: CellAddress) -> _FigureId | None:
        """The figure a cell shows; ``None`` for a cell the taxonomy does not have."""
        table = self._store.pack.tables.get(address.table)
        if table is None:
            return None
        if table.open_rows:
            return coordinates(address)
        point = self._points.of(address)
        return None if point is None else (point, address.open_key, self._held(address))

    def _held(self, address: CellAddress) -> Decimal | None:
        """The number the index has for a cell; ``None`` for an empty cell or one of text."""
        data = self._store.data(address.table)
        held = data.cells.get(self._slot(address)[1]) if data is not None else None
        return held.value if isinstance(held, _Amount) else None

    def _slot(self, address: CellAddress) -> _Slot:
        table = self._store.pack.tables[address.table]
        member = self._store._member(table, address.open_key)  # noqa: SLF001 - the index's own key
        return (address.table, (address.sheet, member, address.row, address.column))

    def _place(self, slot: _Slot) -> Cell:
        """A cell of the index in the return's coordinates."""
        code, (sheet, member, row, column) = slot
        return (code, sheet, _key_name(self._store.tables[code], member), row, column)

    def _data_type(self, address: CellAddress) -> str:
        """The metric type of a cell; empty for one the taxonomy does not have."""
        point = self._points.of(address)
        if point is None:
            data = self._store.data(address.table)
            point = data.points.get(self._slot(address)[1]) if data is not None else None
        if point is None:
            return ""
        metric = self._store.pack.metrics.get(self._store.pack.datapoints[point].metric)
        return metric.data_type if metric is not None else ""


# =============================================================================
# Supporting public classes and functions
# =============================================================================


class DataPoints:
    """The data point each fixed cell of a taxonomy holds, looked up a table at a time."""

    def __init__(self, pack: TaxonomyPack) -> None:
        self._pack = pack
        self._tables: dict[str, dict[tuple[str | None, str | None, str], int]] = {}

    def of(self, address: CellAddress) -> int | None:
        """The index of the cell's data point; ``None`` where it has none of its own."""
        known = self._tables.get(address.table)
        if known is None:
            cells = self._pack.cells
            rows = cells.filter(cells["table"] == address.table)
            known = self._tables[address.table] = {
                (sheet, row, column): point
                for sheet, row, column, point in rows.select(
                    "sheet", "row", "column", "datapoint"
                ).iter_rows()
            }
        return known.get((address.sheet, address.row, address.column))


def coordinates(address: CellAddress) -> Cell:
    """An address as the return's own coordinates: table, sheet, key, row, column."""
    return (address.table, address.sheet, address.open_key, address.row, address.column)


def evaluation_key(evaluation: Evaluation) -> Key:
    """What identifies an evaluation in two runs of one rule: the rule and the place."""
    return (evaluation.rule_id, evaluation.place)


# =============================================================================
# Private helpers — claims
# =============================================================================


@dataclass(frozen=True)
class _Equality:
    """One evaluation of a sum: how far it is out, what it allows, and each figure's weight in it."""

    gap: Decimal
    tolerance: Decimal
    shares: Mapping[_FigureId, tuple[Decimal, CellAddress]]


@dataclass(frozen=True)
class _Given:
    """The value one break gives a figure on its own.

    Attributes:
        value: The value.
        change: How far that is from what the figure holds.
        allowed: How far the rule allows for rounding.
        cell: Where the rule read the figure.
    """

    value: Decimal
    change: Decimal
    allowed: Decimal
    cell: CellAddress

    def agrees_with(self, value: Decimal) -> bool:
        """Whether ``value`` is this one, but for rounding.

        A rule allows for every cell it adds up being rounded to the thousand.
        Where the change is of that size itself, two values that close are not
        the same finding, so the allowance is also held to a share of the change.
        """
        return abs(self.value - value) <= min(self.allowed, abs(self.change) * AGREEMENT_SHARE)


@dataclass
class _Reading:
    """What one break read, and the value it gives each figure on its own.

    ``reads`` holds a figure's id for each cell, and an entry for each sum that
    may be missing a cell: what two breaks have in common.
    """

    reads: frozenset[object]
    gives: dict[_FigureId, _Given] = field(default_factory=dict)


@dataclass(frozen=True)
class _Claim:
    """The value several breaks give one figure: who, and the cells they read it from."""

    figure: _FigureId
    value: Decimal
    by: frozenset[int]
    cells: tuple[CellAddress, ...]


@dataclass(frozen=True)
class _Outcome:
    """What trying a claimed value showed.

    Attributes:
        rules: The rules that read the figure: all the outcome rests on.
        clears: The breaks gone with it, by position; none where it does not work.
        still: The evaluations of those rules still broken with it.
    """

    rules: frozenset[str]
    clears: frozenset[int] = frozenset()
    still: frozenset[Key] = frozenset()

    @property
    def works(self) -> bool:
        return bool(self.clears)


def _claims(readings: Sequence[_Reading], open_breaks: set[int]) -> list[_Claim]:
    """The values enough breaks agree on, the most agreed first.

    A figure that is not alone in the breaks that read it cannot be alone in
    the fewer it clears (condition 3 of the module docstring), so it is not
    claimed: trying it would tell nothing.
    """
    given: dict[_FigureId, dict[int, _Given]] = defaultdict(dict)
    readers: dict[object, list[int]] = defaultdict(list)
    for index in sorted(open_breaks):
        for figure, item in readings[index].gives.items():
            given[figure][index] = item
        for read in readings[index].reads:
            readers[read].append(index)
    claims = [
        claim
        for figure, values in given.items()
        if len(values) >= MIN_AGREEING
        and _is_alone(figure, readers[figure], readings)
        and (claim := _agreed(figure, values)) is not None
    ]
    return sorted(claims, key=lambda claim: (-len(claim.by), min(claim.by), _order(claim.cells[0])))


def _is_alone(figure: _FigureId, breaks: Iterable[int], readings: Sequence[_Reading]) -> bool:
    """Whether ``figure`` is the one thing the breaks that name it all read.

    A sum cleared by filling an empty cell never named the cell, so it has
    nothing to say here.
    """
    naming = [readings[index].reads for index in breaks if figure in readings[index].reads]
    return bool(naming) and frozenset.intersection(*naming) == {figure}


def _agreed(figure: _FigureId, values: Mapping[int, _Given]) -> _Claim | None:
    """The largest set of breaks whose values agree (``_Given.agrees_with``)."""
    best: list[int] = []
    for value in dict.fromkeys(item.value for item in values.values()):
        near = [index for index, item in values.items() if item.agrees_with(value)]
        if len(near) > len(best):
            best = near
    if len(best) < MIN_AGREEING:
        return None
    votes = Counter(values[index].value for index in best)
    # The value most of them give; of two as common, the one stated most exactly.
    first = min(best, key=lambda index: (-votes[values[index].value], values[index].allowed, index))
    return _Claim(
        figure=figure,
        value=values[first].value,
        by=frozenset(best),
        cells=tuple(dict.fromkeys(values[index].cell for index in best)),
    )


def _order(address: CellAddress) -> tuple[str, ...]:
    return tuple(part or "" for part in coordinates(address))


# =============================================================================
# Private helpers — the rules, by the cells they read
# =============================================================================


@dataclass(frozen=True)
class _Codes:
    """The cells one reference names, in its table's own codes; ``None`` for any code."""

    table: Table
    rows: frozenset[str] | None
    columns: frozenset[str] | None
    sheets: frozenset[str] | None
    member: grammar.DimensionFilter | None = None

    def covers(self, code: str, sheet: str | None, row: str, column: str) -> bool:
        """Whether the codes allow a cell of table ``code``."""
        return (
            code == self.table.code
            and (self.rows is None or row in self.rows)
            and (self.columns is None or column in self.columns)
            and (self.sheets is None or sheet in self.sheets)
        )

    def name(self, address: CellAddress) -> bool:
        """Whether the reference names the cell, its open-axis member included."""
        if not self.covers(address.table, address.sheet, address.row, address.column):
            return False
        if self.member is None or self.table.open_axis is None or address.open_key is None:
            return True
        return (local_name(self.member.member) == address.open_key) != self.member.negated


class _Readers:
    """Which rules read a cell, and each cell's part in a rule, from the rules' own text."""

    def __init__(self, rules: Sequence[Rule], pack: TaxonomyPack) -> None:
        self._pack = pack
        self._rules = {rule.rule_id: rule for rule in rules}
        self._by_table: dict[str, list[Rule]] = defaultdict(list)
        self._codes: dict[str, tuple[_Codes, ...]] = {}
        self._terms: dict[str, tuple[tuple[_Codes, Decimal], ...] | None] = {}
        for rule in rules:
            for table in rule.tables:
                self._by_table[table].append(rule)

    def rule(self, rule_id: str) -> Rule | None:
        return self._rules.get(rule_id)

    def of(self, slots: Iterable[_Slot]) -> list[Rule]:
        """The rules that could read any of ``slots``, each once."""
        found: dict[str, Rule] = {}
        for table, (sheet, _member, row, column) in slots:
            for rule in self._by_table.get(table, ()):
                if rule.rule_id not in found and any(
                    codes.covers(table, sheet, row, column) for codes in self._read_by(rule)
                ):
                    found[rule.rule_id] = rule
        return list(found.values())

    def terms(self, rule: Rule) -> tuple[tuple[_Codes, Decimal], ...] | None:
        """``left - right`` as references with weights; ``None`` for a rule not that simple."""
        if rule.rule_id not in self._terms:
            terms = _linear_terms(rule.tree)
            self._terms[rule.rule_id] = (
                None
                if terms is None
                else tuple((self._resolved(item), weight) for item, weight in terms if item.table)
            )
        return self._terms[rule.rule_id]

    def _read_by(self, rule: Rule) -> tuple[_Codes, ...]:
        """Every reference of the rule, with the scope's codes where it writes none."""
        known = self._codes.get(rule.rule_id)
        if known is None:
            scopes = {group.table: group for group in rule.scope_groups}
            trees = [rule.tree, *([rule.where_tree] if rule.where_tree is not None else [])]
            known = self._codes[rule.rule_id] = tuple(
                self._resolved(item, scopes.get(item.table))
                for tree in trees
                for item in grammar.references(tree)
                if item.table in self._pack.tables
            )
        return known

    def _resolved(self, item: grammar.Reference, scope: grammar.ScopeGroup | None = None) -> _Codes:
        table = self._pack.tables[item.table or ""]
        rows = item.rows or (scope.rows if scope else ())
        columns = item.columns or (scope.columns if scope else ())
        sheets = item.sheets or (scope.sheets if scope else ())
        return _Codes(
            table,
            frozenset(table.row_code(code) for code in rows) or None,
            frozenset(table.column_code(code) for code in columns) or None,
            frozenset(table.sheet_code(code) for code in sheets) or None,
            item.dimension_filter,
        )


@dataclass(frozen=True)
class _Weighted:
    """A sum of references, each with its weight, and a constant."""

    terms: tuple[tuple[grammar.Reference, Decimal], ...] = ()
    constant: Decimal = Decimal(0)

    def times(self, factor: Decimal) -> _Weighted:
        terms = tuple((reference, weight * factor) for reference, weight in self.terms)
        return _Weighted(terms, self.constant * factor)

    def plus(self, other: _Weighted) -> _Weighted:
        return _Weighted((*self.terms, *other.terms), self.constant + other.constant)


def _linear_terms(tree: grammar.Node) -> tuple[tuple[grammar.Reference, Decimal], ...] | None:
    """``left - right`` as weighted references; ``None`` where the rule is not one such sum."""
    if not (isinstance(tree, grammar.Binary) and tree.is_comparison):
        return None
    left, right = _weighted(tree.left), _weighted(tree.right)
    if left is None or right is None:
        return None
    whole = left.plus(right.times(Decimal(-1)))
    return whole.terms if whole.constant == 0 else None


def _weighted(node: grammar.Node) -> _Weighted | None:  # noqa: PLR0911 - one return per shape
    match node:
        case grammar.Reference():
            return _Weighted(((node, Decimal(1)),))
        case grammar.Number(value=value):
            return _Weighted(constant=Decimal(str(value)))
        case grammar.Negate(operand=operand):
            inner = _weighted(operand)
            return None if inner is None else inner.times(Decimal(-1))
        case grammar.Call(name="sum" | "isum", arguments=(argument,)):
            return _weighted(argument)
        case grammar.Binary(operator=operator, left=left, right=right):
            one, two = _weighted(left), _weighted(right)
            if one is None or two is None:
                return None
            match operator:
                case "+":
                    return one.plus(two)
                case "-":
                    return one.plus(two.times(Decimal(-1)))
                case "*" if not two.terms:
                    return one.times(two.constant)
                case "*" if not one.terms:
                    return two.times(one.constant)
                case "/" if not two.terms and two.constant:
                    return one.times(1 / two.constant)
                case _:
                    return None
        case _:
            return None


# =============================================================================
# Private helpers — the return's index
# =============================================================================


def _written_cells(ret: CanonicalReturn) -> dict[Cell, Cell]:
    """Each reported cell as the engine addresses it, to how the return writes its key."""
    return {
        (table, sheet, None if key is None else local_name(key), row, column): (
            table,
            sheet,
            key,
            row,
            column,
        )
        for table, sheet, key, row, column in ret.facts.select(
            "table", "sheet", "open_key", "row", "column"
        ).iter_rows()
    }


def _slots_by_figure(store: _Store) -> dict[_FigureId, list[_Slot]]:
    """Every number in a fixed-row table of the index, by the figure it is."""
    found: dict[_FigureId, list[_Slot]] = defaultdict(list)
    for code, data in store.tables.items():
        for key, held in data.cells.items():
            if isinstance(held, _Amount) and not data.table.open_rows:
                name = _key_name(data, key[1])
                found[(data.points[key], name, held.value)].append((code, key))
    return found


def _key_name(data: _TableData, member: str | None) -> str | None:
    """An index member as an address writes it: none for the default one."""
    return None if member is None or member == data.default_member else local_name(member)


def _copied(data: _TableData) -> _TableData:
    """A table's index that can be changed without changing the original."""
    return replace(
        data,
        cells=dict(data.cells),
        points=dict(data.points),
        by_row_column={key: list(cells) for key, cells in data.by_row_column.items()},
        by_column={key: list(cells) for key, cells in data.by_column.items()},
        by_row={key: list(cells) for key, cells in data.by_row.items()},
    )


def _number(fact: CellFact | None) -> Decimal:
    """What a cell holds as a number; zero for one read as empty."""
    value = fact.value if fact is not None else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return Decimal(0)
    return Decimal(str(value))
