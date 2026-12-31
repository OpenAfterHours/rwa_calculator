"""
XBRL instance reader — a submission file, from any system, as a canonical return.

Pipeline position:
    <name>.xbrl | <name>.zip  ->  read_instance
        (xbrl.document: what the file holds; xbrl.filing_rules: what it breaks)
        ->  InstanceReading(ret: CanonicalReturn, findings)
        ->  validate.returns.validate_return

Key responsibilities:
- Read an XBRL 2.1 instance written by this package or by anything else, and
  put every fact back in the cell — table, sheet, row, column — the taxonomy
  shows it in. The same structure checks and published rules then run on a
  file exactly as they run on a fact table.
- Choose the taxonomy release from the file's own ``schemaRef``. The file says
  which module and entry point it is filed against; among the shipped releases
  with that entry point the default applies (``rwa_filer.release``), and a
  release the user names must have the same entry point. Nothing is guessed.
- Honour the file's filing indicators: a fact is placed only in templates the
  file declares as reported, and a template may be reported with no facts.
- Report what the file contains that the module does not accept — a fact that
  is no data point of the module, a fact no reported template shows, a breach
  of a Filing Manual rule the reader can see — as findings, never by dropping
  it in silence.

Cost: what depends only on the taxonomy is worked out once per pack and kept
with it (``TaxonomyPack.derived``) — the index of the module's data points that
every fact is matched through. What depends only on a context is worked out
once per context, not once per fact that refers to it. The cyclic garbage
collector is paused for the length of a read (``rwa_filer._gc``): a read builds
thousands of small objects that all live until the return is assembled, which
gives the collector a great deal to walk and nothing to free.

A value is read as XML Schema writes one of its type, and no more widely: Python
reads ``1E3``, ``1_000`` and ``INF`` as numbers and ``xs:decimal`` does not, so
such a value is kept as the text it is and reported (``STR006``).

What the reader does NOT do: validate the file as XBRL. It does not load the
taxonomy's schemas or linkbases, so it cannot say that the file is valid
against them — that is what the Arelle referee is for.

References:
- BoE XBRL Filing Manual v1.0.1: 1.7.1 (facts of templates not indicated),
  2.16 (duplicates), 3.1(b) (currency of denomination)
- XBRL 2.1; XBRL Dimensions 1.0; XML Schema part 2 (the forms of a value)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from itertools import combinations
from operator import itemgetter, lt
from pathlib import Path
from typing import TYPE_CHECKING, Final

import polars as pl

from rwa_filer._gc import collector_paused
from rwa_filer.model import DECIMALS_EXACT, FACT_SCHEMA, CanonicalReturn, ReturnHeader
from rwa_filer.release import ReleaseNotFoundError, release_for_pack, resolve_release
from rwa_filer.rules.catalogue import SEVERITY_ERROR
from rwa_filer.taxonomy.pack import MEMBER_OPEN_OPTIONAL, MEMBER_TYPED_PREFIX
from rwa_filer.validate.checker import FactPosition, Finding
from rwa_filer.validate.currency import denominated_cells, row_currencies
from rwa_filer.validate.structure import ROW_KEY_SEPARATOR, local_name
from rwa_filer.xbrl.document import (
    InstanceFormatError,
    Value,
    parse_document,
    read_content,
)
from rwa_filer.xbrl.filing_rules import (
    NUMERIC_TYPES,
    READER_REFERENCE,
    TYPE_INTEGER,
    TYPE_MONETARY,
    filing_rule_findings,
    reporting_currency,
    rule_finding,
)
from rwa_filer.xbrl.writer import NS_ISO4217

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from rwa_filer.release import Release
    from rwa_filer.taxonomy.pack import Table, TaxonomyPack
    from rwa_filer.xbrl.document import Context, Document, RawFact

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

#: A fact that is not a data point of the module: its metric and dimension
#: members, taken together, are in no reportable cell.
FINDING_UNKNOWN_DATAPOINT: Final = "XBR001"
#: A fact that only templates the file does not declare as reported would show.
FINDING_FACT_NOT_INDICATED: Final = "XBR002"
#: The currency assumed for a file that has no amount.
DEFAULT_CURRENCY: Final = "GBP"

#: Examples named in one finding.
MAX_EXAMPLES: Final = 5

#: How ``xs:decimal`` and ``xs:integer`` write a number, once trimmed.
_DECIMAL: Final = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
_INTEGER: Final = re.compile(r"[+-]?[0-9]+")
#: The other way ``xs:boolean`` writes each value.
_BOOLEAN_DIGITS: Final = {"1": "true", "0": "false"}

#: One cell with its value: a row of ``model.FACT_SCHEMA``.
_Cell = tuple[str, str | None, str | None, str | None, str, float | None, str | None, int | None]

#: (dimension, member) pairs, as a data point lists them.
_Pairs = tuple[tuple[str, str], ...]


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class InstanceReading:
    """An instance read back into the canonical return.

    Attributes:
        ret: The return: header, facts in their cells, and the filing
            indicators as the file declares them.
        release: The taxonomy release the file was read against — chosen from
            its ``schemaRef``, or the pack a caller passed.
        findings: What the file holds that the module does not accept
            (``XBR001``-``XBR003``). Each blocks submission, but for a
            breach of what the Filing Manual only recommends: a warning.
        facts: XBRL facts in the file.
    """

    ret: CanonicalReturn
    release: Release
    findings: tuple[Finding, ...]
    facts: int

    @property
    def pack(self) -> TaxonomyPack:
        """The taxonomy pack the file was read against."""
        return self.release.pack


@collector_paused()
def read_instance(
    source: Path | bytes,
    *,
    pack: TaxonomyPack | None = None,
    taxonomy: str | None = None,
    today: date | None = None,
) -> InstanceReading:
    """Read an XBRL instance — a ``.xbrl`` file, a ``.zip`` holding one, or its bytes.

    Args:
        source: The file, or its content.
        pack: The taxonomy pack to read it against. Give this or ``taxonomy``.
        taxonomy: The release to read it against, by version. It must have the
            entry point the file's ``schemaRef`` names. With neither, the
            default among the shipped releases that have that entry point.
        today: The run date the default release is worked out for.

    Raises:
        InstanceFormatError: the content is not well-formed XML, is not an XBRL
            instance, or declares a document type; or no shipped release can
            read it — none has its entry point, or the one named has another.
    """
    document = parse_document(read_content(source))
    release = _release_for(document.schema_refs, pack, taxonomy, today)
    pack = release.pack
    header = _header(document, pack)
    findings = filing_rule_findings(document, pack)

    facts, duplicate_findings = _distinct_facts(document, pack)
    findings.extend(duplicate_findings)
    indicators = dict(sorted(document.indicators.items())) if document.indicators else None
    placed, placement_findings = _place(facts, pack, indicators)
    findings.extend(placement_findings)

    frame = pl.DataFrame([row for row, _fact in placed], schema=FACT_SCHEMA, orient="row")
    findings.extend(_denomination_findings(placed, frame, pack))
    logger.info(
        "read %s %s instance: %d fact(s) into %d cell(s), %d finding(s)",
        pack.info.module,
        pack.info.version,
        len(document.facts),
        frame.height,
        len(findings),
    )
    return InstanceReading(
        ret=CanonicalReturn.from_frame(header, frame, indicators),
        release=release,
        findings=tuple(findings),
        facts=len(document.facts),
    )


def read_instance_header(source: Path | bytes) -> tuple[ReturnHeader, int]:
    """The header an instance states, and how many facts it holds. Its facts are not placed.

    Raises:
        InstanceFormatError: as ``read_instance``, whose answer this is part of.
    """
    document = parse_document(read_content(source))
    release = _release_for(document.schema_refs, None, None, None)
    return _header(document, release.pack), len(document.facts)


# =============================================================================
# Private helpers — the header and the pack
# =============================================================================


def _release_for(
    schema_refs: list[str],
    pack: TaxonomyPack | None,
    taxonomy: str | None,
    today: date | None,
) -> Release:
    """The release the file is read against: the caller's pack, else its ``schemaRef``'s."""
    if pack is not None:
        if taxonomy is not None:
            raise ValueError("pass pack or taxonomy, not both")
        return release_for_pack(pack, today=today)
    if len(schema_refs) != 1:
        raise InstanceFormatError(
            f"A filing names exactly one taxonomy entry point; this file has {len(schema_refs)} "
            "schemaRef element(s)"
        )
    try:
        return resolve_release(None, taxonomy, entry_point=schema_refs[0], today=today)
    except ReleaseNotFoundError as error:
        raise InstanceFormatError(str(error)) from error


def _header(document: Document, pack: TaxonomyPack) -> ReturnHeader:
    """Who is reporting and as at when, from the file's first context."""
    context = next(iter(document.contexts.values()), None)
    if context is None or context.instant is None:
        raise InstanceFormatError("The file has no context with an instant period")
    try:
        reference_date = date.fromisoformat(context.instant[:10])
    except ValueError as error:
        raise InstanceFormatError(f"The file's period {context.instant!r} is not a date") from error
    return ReturnHeader(
        entity_identifier=context.identifier,
        reference_date=reference_date,
        module=pack.info.module,
        currency=reporting_currency(document, pack) or DEFAULT_CURRENCY,
        entity_scheme=context.scheme,
    )


# =============================================================================
# Private helpers — facts
# =============================================================================


@dataclass(frozen=True)
class _Fact:
    """One distinct fact, in the pack's own prefixes."""

    metric: str
    members: tuple[tuple[str, Value], ...]
    value: float | None
    text: str | None
    decimals: int | None
    #: The currency an amount is in, as its unit names it.
    currency: str | None = None

    @property
    def label(self) -> str:
        members = ", ".join(f"{dimension}={value}" for dimension, (value, _typed) in self.members)
        return f"{self.metric}[{members}]" if members else self.metric


@dataclass(frozen=True, slots=True)
class _Names:
    """The file's names in the pack's prefixes, each worked out once."""

    units: Mapping[str, tuple[str, str]]
    prefixes: Mapping[str, str]
    known: dict[str, str]

    def qname(self, uri: str, name: str) -> str:
        return f"{self.prefixes.get(uri, uri)}:{name}"

    def canonical(self, clark: str) -> str:
        """``{uri}local`` in the pack's prefixes."""
        known = self.known.get(clark)
        if known is None:
            uri, _, name = clark[1:].partition("}")
            known = self.known[clark] = self.qname(uri, name)
        return known

    def currency_of(self, fact: RawFact) -> str | None:
        """The currency ``fact``'s unit names, if any."""
        uri, name = self.units.get(fact.unit or "", ("", ""))
        return name if uri == NS_ISO4217 and name else None


def _distinct_facts(document: Document, pack: TaxonomyPack) -> tuple[list[_Fact], list[Finding]]:
    """The file's facts in the pack's prefixes, one per metric and context content.

    A file may give a fact once. Of any others the first is kept, and every one
    after it is reported: one that says the same (rule 2.16 forbids it no less),
    one that disagrees, and one that is in another unit (rule 2.16.1).
    """
    names = _Names(document.units, {uri: prefix for prefix, uri in pack.namespaces.items()}, {})
    # Several facts refer to one context, and its members are the same for each.
    members_of: dict[str, tuple[tuple[str, Value], ...]] = {}
    distinct: dict[tuple[str, tuple[tuple[str, Value], ...]], _Fact] = {}
    repeats: list[FactPosition] = []
    for raw in document.facts:
        context = document.contexts.get(raw.context)
        if context is None:
            continue
        metric = names.qname(*raw.name)
        members = members_of.get(raw.context)
        if members is None:
            members = members_of[raw.context] = _members_in_pack_prefixes(context, names.canonical)
        fact = _typed_fact(metric, members, raw, pack, names)
        seen = distinct.setdefault((metric, members), fact)
        if seen is not fact:
            repeats.append(_fact_position(fact, _repetition(seen, fact)))

    findings = (
        [
            rule_finding(
                "2.16", "each fact is reported once, in one unit", len(repeats), tuple(repeats)
            )
        ]
        if repeats
        else []
    )
    return list(distinct.values()), findings


def _repetition(first: _Fact, fact: _Fact) -> str:
    """How ``fact`` stands to the ``first`` fact of the same metric and members."""
    if (first.value, first.text) != (fact.value, fact.text):
        return "an earlier fact reports another value"
    if first.currency != fact.currency:
        return f"an earlier fact reports it in {first.currency or 'no currency'}"
    return "an earlier fact reports the same"


def _members_in_pack_prefixes(
    context: Context, canonical: Callable[[str], str]
) -> tuple[tuple[str, Value], ...]:
    """A context's dimension members in the pack's own prefixes, sorted by dimension."""
    return tuple(
        sorted(
            (
                (
                    canonical(dimension),
                    (
                        value if element else canonical(value),
                        canonical(element) if element else None,
                    ),
                )
                for dimension, (value, element) in context.members
            ),
            key=itemgetter(0),
        )
    )


def _typed_fact(
    metric: str,
    members: tuple[tuple[str, Value], ...],
    raw: RawFact,
    pack: TaxonomyPack,
    names: _Names,
) -> _Fact:
    """``raw``'s value as the canonical model holds one of the metric's type.

    A value the type does not take is kept as text, for the structure checks to
    report: guessing at what it meant would file a figure nobody gave.
    """
    definition = pack.metrics.get(metric)
    kind = definition.data_type if definition is not None else None
    text = raw.text.strip()
    if kind in NUMERIC_TYPES:
        currency = names.currency_of(raw) if kind == TYPE_MONETARY else None
        if not (_INTEGER if kind == TYPE_INTEGER else _DECIMAL).fullmatch(text):
            return _Fact(metric, members, None, text or None, None, currency)
        return _Fact(metric, members, float(text), None, _decimals(raw.decimals), currency)
    if kind == "enumeration" and ":" in text:
        text = names.qname(*raw.scope.split(text))
    elif kind == "boolean":
        text = _BOOLEAN_DIGITS.get(text, text)
    return _Fact(metric, members, None, text or None, None)


def _decimals(text: str | None) -> int | None:
    if text is None:
        return None
    if text.strip().upper() == "INF":
        return DECIMALS_EXACT
    try:
        return int(text)
    except ValueError:
        return None


# =============================================================================
# Private helpers — placing facts in cells
# =============================================================================


def _place(
    facts: list[_Fact], pack: TaxonomyPack, indicators: dict[str, bool] | None
) -> tuple[list[tuple[_Cell, _Fact]], list[Finding]]:
    """Each cell the taxonomy shows a fact in, with the fact it was filled from.

    A fact is placed in every reported template that shows its data point —
    some figures appear in two tables, and the rules of both read them.
    """
    index = pack.derived(_index_of)
    reported = None if indicators is None else {code for code, filed in indicators.items() if filed}
    matched = [index.match(fact) for fact in facts]
    shown = _cells_showing(pack, matched)
    rows: dict[tuple[str | None, ...], tuple[_Cell, _Fact]] = {}
    unknown: list[_Fact] = []
    orphaned: list[_Fact] = []
    for fact, points in zip(facts, matched, strict=True):
        if not points:
            unknown.append(fact)
            continue
        placed = False
        for point in points:
            for table_code, row, column, sheet in shown.get(point, ()):
                table = pack.tables[table_code]
                if reported is not None and table.filing_indicator not in reported:
                    continue
                placed = True
                for cell in _cells(fact, table, row, column, sheet):
                    rows.setdefault(cell[:5], (cell, fact))
        if not placed:
            orphaned.append(fact)

    findings: list[Finding] = []
    if unknown:
        findings.append(
            _finding(
                FINDING_UNKNOWN_DATAPOINT,
                f"{len(unknown)} fact(s) are not data points of {pack.info.module} "
                f"{pack.info.version}: no reportable cell has that metric with those dimension "
                f"members. {_examples([fact.label for fact in unknown])}.",
                subject=pack.info.module,
                expected="a data point of the module",
                actual=f"{len(unknown)} fact(s)",
                positions=tuple(_fact_position(fact) for fact in unknown),
            )
        )
    if orphaned:
        findings.append(
            _finding(
                FINDING_FACT_NOT_INDICATED,
                f"{len(orphaned)} fact(s) appear only in templates the file does not declare "
                f"as reported (Filing Manual rule 1.7.1): {_examples([f.label for f in orphaned])}.",
                subject="1.7.1",
                expected="a positive filing indicator for a template showing the fact",
                actual=f"{len(orphaned)} fact(s)",
                positions=tuple(_fact_position(fact) for fact in orphaned),
            )
        )
    return list(rows.values()), findings


def _cells_showing(
    pack: TaxonomyPack, matched: list[list[int]]
) -> dict[int, list[tuple[str, str | None, str, str | None]]]:
    """The cell(s) showing each matched data point, in the order the pack lists them.

    Read from the pack's cell table for the data points this file reports and
    no others: a file fills a fraction of the module's cells.
    """
    wanted = sorted({point for points in matched for point in points})
    shown: dict[int, list[tuple[str, str | None, str, str | None]]] = {}
    if not wanted:
        return shown
    for table, row, column, sheet, point in (
        pack.cells.filter(pl.col("datapoint").is_in(wanted))
        .select("table", "row", "column", "sheet", "datapoint")
        .iter_rows()
    ):
        shown.setdefault(point, []).append((table, row, column, sheet))
    return shown


@dataclass(frozen=True, slots=True)
class _DataPointIndex:
    """Finds the data point(s) a fact's metric and members identify.

    A data point fixes most of its members and may leave some OPEN, to be
    chosen by the filer. A fact matches when its members are exactly the fixed
    ones plus a member for each open dimension (an optional one may be absent).

    One index serves every read against a pack, on every thread (``_index_of``),
    so it is never changed once built: reading only looks things up.
    """

    #: By metric, then by the members a data point fixes (in order, each once):
    #: the data point with them, or the data points in the pack's order where
    #: several share them.
    fixed: Mapping[str, Mapping[_Pairs, int | tuple[int, ...]]]
    #: The (dimension, placeholder) pairs a data point leaves open, where it does.
    opened: Mapping[int, _Pairs]
    #: Every dimension some data point leaves open.
    open_names: frozenset[str]
    #: The most dimensions any one data point leaves open.
    most_open: int

    def match(self, fact: _Fact) -> list[int]:
        """The data points ``fact`` reports, fewest supplied dimensions first."""
        matches: list[int] = []
        bucket = self.fixed.get(fact.metric)
        if bucket is None:
            return matches
        members = dict(fact.members)
        candidates = [dimension for dimension in members if dimension in self.open_names]
        # A typed member is never one a data point fixes: the fact supplies it.
        typed = {
            dimension for dimension, (_value, element) in members.items() if element is not None
        }
        pairs = sorted([(dimension, value) for dimension, (value, _element) in members.items()])
        # A fact is matched by a data point only if every dimension it supplies
        # is one that data point leaves open (``_accepts``), and none leaves
        # more than ``most_open`` open. Larger choices cannot match and are not
        # tried: trying every subset is 2**k for a fact carrying k of them.
        for size in range(min(len(candidates), self.most_open) + 1):
            for supplied in combinations(candidates, size):
                if not typed.issubset(supplied):
                    continue
                found = bucket.get(tuple(pair for pair in pairs if pair[0] not in supplied))
                # Only a hit pays for the call: most subsets fix no data point.
                if found is not None:
                    self._collect_accepting(found, supplied, members, matches)
        return matches

    def _collect_accepting(
        self,
        found: int | tuple[int, ...],
        supplied: tuple[str, ...],
        members: dict[str, Value],
        matches: list[int],
    ) -> None:
        """Append to ``matches`` each data point in ``found`` that accepts ``supplied``.

        ``found`` is one bucket entry of ``fixed``: the bare number of a data
        point, or the numbers of several sharing their fixed members, in the
        pack's order — the order they are appended in.
        """
        for number in (found,) if isinstance(found, int) else found:
            if self._accepts(number, set(supplied), members):
                matches.append(number)

    def _accepts(self, number: int, supplied: set[str], members: dict[str, Value]) -> bool:
        opened = self.opened.get(number, ())
        if not supplied <= {dimension for dimension, _placeholder in opened}:
            return False
        for dimension, placeholder in opened:
            if dimension not in supplied:
                if placeholder != MEMBER_OPEN_OPTIONAL:
                    return False
                continue
            _value, element = members[dimension]
            is_typed = placeholder.startswith(MEMBER_TYPED_PREFIX)
            if is_typed != (element is not None):
                return False
            if is_typed and placeholder[len(MEMBER_TYPED_PREFIX) :] != element:
                return False
        return True


@collector_paused()
def _index_of(pack: TaxonomyPack) -> _DataPointIndex:
    """The index of ``pack``'s data points: built once per pack by ``pack.derived(_index_of)``.

    It is kept for as long as the pack is, so it is built small, and out of
    things the garbage collector does not have to walk: a data point that
    leaves nothing open (most do) is keyed by the tuple of members the pack
    already holds, and its entry is the bare number of the data point. Only
    data points that share their fixed members get a tuple of numbers.

    The key is the fixed members in order, each once — one spelling of the SET
    of them, so the order a pack lists a data point's members in, or a member
    listed twice, does not decide what it matches.
    """
    fixed: dict[str, dict[_Pairs, int | tuple[int, ...]]] = {}
    opened: dict[int, _Pairs] = {}
    for number, point in enumerate(pack.datapoints):
        pairs = point.dimensions
        left_open = [pair for pair in pairs if pair[1].startswith("*")]
        if left_open:
            opened[number] = tuple(left_open)
            pairs = tuple(pair for pair in pairs if not pair[1].startswith("*"))
        # In order and each once already, as every packaged pack lists them:
        # then the pack's own tuple is the key, and nothing is allocated.
        if not all(map(lt, pairs, pairs[1:])):
            pairs = tuple(sorted(set(pairs)))
        bucket = fixed.get(point.metric)
        if bucket is None:
            bucket = fixed[point.metric] = {}
        seen = bucket.get(pairs)
        if seen is None:
            bucket[pairs] = number
        elif isinstance(seen, int):
            bucket[pairs] = (seen, number)
        else:
            bucket[pairs] = (*seen, number)
    return _DataPointIndex(
        fixed=fixed,
        opened=opened,
        open_names=frozenset(
            dimension for pairs in opened.values() for dimension, _placeholder in pairs
        ),
        most_open=max((len(pairs) for pairs in opened.values()), default=0),
    )


def _cells(
    fact: _Fact, table: Table, row: str | None, column: str, sheet: str | None
) -> Iterator[_Cell]:
    """The canonical fact row(s) for ``fact`` in one cell of ``table``.

    In an open-row table the row is identified by its key values, and each key
    is itself a fact in its key column.
    """
    members = dict(fact.members)
    axis = table.open_axis
    open_key = None
    if axis is not None and axis.dimension in members:
        open_key = local_name(members[axis.dimension][0])
    if not table.open_rows:
        yield (table.code, sheet, open_key, row, column, fact.value, fact.text, fact.decimals)
        return

    keys = [
        (key.code, _key_text(members.get(key.dimension), key.kind == "explicit"))
        for key in table.open_keys
    ]
    row_id = ROW_KEY_SEPARATOR.join(text for _code, text in keys)
    for code, text in keys:
        yield (table.code, sheet, open_key, row_id, code, None, text, None)
    yield (table.code, sheet, open_key, row_id, column, fact.value, fact.text, fact.decimals)


def _key_text(value: Value | None, explicit: bool) -> str:
    if value is None:
        return ""
    return local_name(value[0]) if explicit else value[0]


def _denomination_findings(
    placed: list[tuple[_Cell, _Fact]], frame: pl.DataFrame, pack: TaxonomyPack
) -> list[Finding]:
    """An amount in its currency of denomination that is in some other currency.

    The row it is in names the currency (``validate.currency``). A row that
    names none is a structure finding, whatever the return was read from.
    """
    columns = {table: column for table, column in denominated_cells(pack).columns.items() if column}
    if not columns or not frame["table"].is_in(list(columns)).any():
        return []
    named = row_currencies(frame, pack)
    marked = {
        (table, column)
        for table, column in pack.cells.filter(
            pl.col("datapoint").is_in(list(denominated_cells(pack).datapoints))
        )
        .select("table", "column")
        .iter_rows()
    }
    wrong: list[FactPosition] = []
    for (table, sheet, open_key, row, column, *_value), fact in placed:
        if (table, column) not in marked:
            continue
        currency = named.get((table, sheet, open_key, row))
        if currency is not None and fact.currency != currency:
            wrong.append(
                FactPosition(
                    table=table,
                    sheet=sheet,
                    open_key=open_key,
                    row=row,
                    column=column,
                    value=fact.value,
                    text_value=fact.text,
                    detail=f"filed in {fact.currency or 'no currency'}; its row names {currency}",
                    source_ref=fact.label,
                )
            )
    if not wrong:
        return []
    return [
        rule_finding(
            "3.1",
            "an amount in its currency of denomination is in the currency its row names",
            len(wrong),
            tuple(wrong),
        )
    ]


def _fact_position(fact: _Fact, detail: str = "") -> FactPosition:
    """A fact the reader could not place, located by what it reports."""
    return FactPosition(
        value=fact.value, text_value=fact.text, detail=detail, source_ref=fact.label
    )


def _examples(labels: list[str]) -> str:
    shown = "; ".join(labels[:MAX_EXAMPLES])
    more = "" if len(labels) <= MAX_EXAMPLES else f" (first {MAX_EXAMPLES} of {len(labels)})"
    return f"{shown}{more}"


def _finding(  # noqa: PLR0913 - a Finding's fields
    code: str,
    message: str,
    *,
    subject: str,
    expected: str,
    actual: str,
    positions: tuple[FactPosition, ...] = (),
) -> Finding:
    return Finding(
        code=code,
        severity=SEVERITY_ERROR,
        message=message,
        reference=READER_REFERENCE,
        subject=subject,
        expected=expected,
        actual=actual,
        positions=positions,
    )
