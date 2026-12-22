"""
Which rules of the Filing Manual an instance file breaks, as findings.

Pipeline position:
    xbrl.document.Document + TaxonomyPack
        ->  filing_rule_findings  ->  InstanceReading.findings (``XBR003``)

Key responsibilities:
- Check every MUST rule that can be seen in the file and the pack, without
  loading the taxonomy's schemas. The regulator rejects the file for any of
  them before it looks at a figure, so each is an ERROR and blocks.
- Check the SHOULD rules a filer would want to hear of and that cost nothing to
  see. Each is a WARNING, and does not stop a filing.
- One finding per rule and requirement, whose positions name every context,
  unit or fact in breach.
- Say which currency the return is reported in (``reporting_currency``): that
  of its amounts, leaving out those stated in their currency of denomination.

Rules 2.16 (duplicates) and 3.1(b) (currency of denomination) need the facts
matched to the taxonomy, so ``xbrl.reader`` checks them.

What this does NOT do: validate the file as XBRL. It cannot say that a file is
valid against the taxonomy's schemas — that is what the Arelle referee is for.

References:
- BoE XBRL Filing Manual v1.0.1, sections 1 and 2
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from rwa_filer.rules.catalogue import SEVERITY_ERROR, SEVERITY_WARNING
from rwa_filer.validate.checker import FactPosition, Finding
from rwa_filer.validate.currency import (
    CONVERSION_DIMENSION,
    ISO_4217_CODES,
    MEMBER_DENOMINATED,
)
from rwa_filer.xbrl import document as parsed
from rwa_filer.xbrl.writer import NS_ISO4217, NS_XBRLI

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from rwa_filer.taxonomy.pack import TaxonomyPack
    from rwa_filer.xbrl.document import Document, RawFact

# =============================================================================
# Constants
# =============================================================================

#: The file breaks a Filing Manual rule.
FINDING_FILING_RULE: Final = "XBR003"

READER_REFERENCE: Final = "BoE XBRL Filing Manual; Bank of England Banking Taxonomy"

NUMERIC_TYPES: Final = frozenset({"monetary", "percentage", "integer", "decimal"})
TYPE_MONETARY: Final = "monetary"
TYPE_INTEGER: Final = "integer"

_PURE: Final = (NS_XBRLI, "pure")
_PLAIN_DATE: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_WHOLE_NUMBER: Final = re.compile(r"[+-]?[0-9]+")
_DECIMALS_EXACT: Final = "INF"
_EXACT_COUNTS: Final = frozenset({"0", "+0", "-0", _DECIMALS_EXACT})

#: What each rule whose breaches the parse notes requires of the file.
_REQUIREMENTS: Final = {
    parsed.RULE_INDICATED_ONCE: "each template has one filing indicator",
    parsed.RULE_VALID_XBRL: "the file is valid XBRL",
    parsed.RULE_NO_SCHEMA_LOCATION: (
        "neither @schemaLocation nor @noNamespaceSchemaLocation is used"
    ),
    parsed.RULE_NO_XINCLUDE: "XInclude is not used",
    parsed.RULE_NO_XML_BASE: "@xml:base is not used",
    parsed.RULE_NO_LINKBASE_REF: "link:linkbaseRef is not used",
    parsed.RULE_CONTEXT_ID: "every context has an id of its own",
    parsed.RULE_NO_FOOTNOTES: "there are no footnotes",
    parsed.RULE_INDICATORS_FIRST: "all filing indicators are in one find:fIndicators before the facts",
}
_RECOMMENDED: Final = frozenset({parsed.RULE_INDICATORS_FIRST})


# =============================================================================
# Public functions
# =============================================================================


def filing_rule_findings(document: Document, pack: TaxonomyPack) -> list[Finding]:
    """Every breach the file and the pack show, one finding per rule and requirement."""
    view = _View.of(document, pack)
    checks = (
        *_noted_while_parsed(document),
        *_entry_point_rules(view),
        *_indicator_rules(view),
        *_context_rules(view),
        *_fact_rules(view),
        *_unit_rules(view),
    )
    return [
        rule_finding(
            check.rule,
            check.requirement,
            check.count,
            tuple(FactPosition(source_ref=ref, detail=f"rule {check.rule}") for ref in check.refs),
            severity=check.severity,
        )
        for check in checks
        if check.count
    ]


def rule_finding(
    rule: str,
    requirement: str,
    count: int,
    positions: tuple[FactPosition, ...],
    *,
    severity: str = SEVERITY_ERROR,
) -> Finding:
    """The finding for ``count`` breaches of Filing Manual rule ``rule``."""
    verb = "requires" if severity == SEVERITY_ERROR else "recommends"
    return Finding(
        code=FINDING_FILING_RULE,
        severity=severity,
        message=(f"Filing Manual rule {rule} {verb} that {requirement}; {count} breach(es) found."),
        reference=READER_REFERENCE,
        subject=rule,
        expected=requirement,
        actual=f"{count} breach(es)",
        positions=positions,
    )


def reporting_currency(document: Document, pack: TaxonomyPack) -> str | None:
    """The currency the return is reported in, or ``None`` where no fact says.

    It is the one its amounts are in. An amount in its currency of denomination
    says nothing about it; where the file has only those, the first currency
    any unit names is all there is to go on.
    """
    currencies = _View.of(document, pack).reporting_currencies()
    if currencies:
        return currencies.most_common(1)[0][0]
    named = sorted(name for uri, name in document.units.values() if uri == NS_ISO4217 and name)
    return named[0] if named else None


# =============================================================================
# Private helpers
# =============================================================================


@dataclass(frozen=True, slots=True)
class _Check:
    """One requirement, and where the file does not meet it.

    ``count`` is the rule's own measure, which for "all the same" is how many
    values there are beyond the first; ``refs`` names every place in breach.
    """

    rule: str
    requirement: str
    count: int
    refs: list[str]
    severity: str = SEVERITY_ERROR


@dataclass(frozen=True, slots=True)
class _View:
    """A document beside its pack: what type each fact is of, and what to call it."""

    document: Document
    pack: TaxonomyPack
    types: dict[tuple[str, str], str]
    prefixes: dict[str, str]
    #: Contexts whose amounts are in their currency of denomination.
    denominated: frozenset[str]

    @classmethod
    def of(cls, document: Document, pack: TaxonomyPack) -> _View:
        types: dict[tuple[str, str], str] = {}
        for qname, metric in pack.metrics.items():
            prefix, _, name = qname.partition(":")
            if prefix in pack.namespaces:
                types[pack.namespaces[prefix], name] = metric.data_type
        dimension = _clark(CONVERSION_DIMENSION, pack)
        member = (_clark(MEMBER_DENOMINATED, pack), None)
        return cls(
            document=document,
            pack=pack,
            types=types,
            prefixes={uri: prefix for prefix, uri in pack.namespaces.items()},
            denominated=frozenset(
                name
                for name, context in document.contexts.items()
                if (dimension, member) in context.members
            ),
        )

    def numeric(self) -> list[tuple[RawFact, str]]:
        """Each numeric fact of the module, with its data type."""
        return [
            (fact, kind)
            for fact in self.document.facts
            if (kind := self.types.get(fact.name)) in NUMERIC_TYPES and kind is not None
        ]

    def currency(self, fact: RawFact) -> str | None:
        """The currency ``fact``'s unit is, where it is one."""
        uri, name = self.document.units.get(fact.unit or "", ("", ""))
        return name if uri == NS_ISO4217 and name in ISO_4217_CODES else None

    def reporting_amounts(self) -> Iterator[tuple[RawFact, str]]:
        """Each amount that is in the reporting currency, with the currency it is in."""
        for fact in self.document.facts:
            if self.types.get(fact.name) == TYPE_MONETARY and fact.context not in self.denominated:
                currency = self.currency(fact)
                if currency is not None:
                    yield fact, currency

    def reporting_currencies(self) -> Counter[str]:
        """How many amounts are in each currency, leaving out those in their own."""
        return Counter(currency for _fact, currency in self.reporting_amounts())

    def name(self, fact: RawFact) -> str:
        uri, name = fact.name
        return f"{self.prefixes.get(uri, uri)}:{name} in context {fact.context}"

    def names(self, facts: Iterable[RawFact]) -> list[str]:
        return [self.name(fact) for fact in facts]


def _noted_while_parsed(document: Document) -> Iterator[_Check]:
    for rule, requirement in _REQUIREMENTS.items():
        refs = document.breaches.get(rule, [])
        severity = SEVERITY_WARNING if rule in _RECOMMENDED else SEVERITY_ERROR
        yield _Check(rule, requirement, len(refs), refs, severity)


def _entry_point_rules(view: _View) -> Iterator[_Check]:
    named = view.document.schema_refs
    entry_point = view.pack.info.entry_point
    yield _Check(
        "2.3",
        "the file names exactly one taxonomy entry point",
        0 if len(named) == 1 else max(len(named) - 1, 1),
        [f"schemaRef {ref!r}" for ref in named] or ["no schemaRef"],
    )
    wrong = [f"schemaRef {ref!r}" for ref in named[:1] if ref != entry_point]
    yield _Check(
        "2.2",
        f"the entry point is the published one, in full: {entry_point}",
        len(wrong),
        wrong,
    )


def _indicator_rules(view: _View) -> Iterator[_Check]:
    document = view.document
    missing = bool(document.facts) and not document.indicators
    yield _Check(
        "1.6",
        "a filing indicator says which templates are reported",
        int(missing),
        ["the file has facts and no filing indicator"],
    )
    qualified = [
        f"context {name}"
        for name in sorted(document.indicator_contexts)
        if (context := document.contexts.get(name)) is not None
        and (context.members or context.has_segment or context.has_scenario)
    ]
    yield _Check(
        "1.6",
        "filing indicators refer to a context with no segment and no scenario",
        len(qualified),
        qualified,
    )


def _context_rules(view: _View) -> Iterator[_Check]:
    contexts = view.document.contexts

    def where(breaks: Callable[[parsed.Context], bool]) -> list[str]:
        return [f"context {name}" for name, context in contexts.items() if breaks(context)]

    reporters = Counter((context.identifier, context.scheme) for context in contexts.values())
    reporter = _commonest(reporters)
    yield _Check(
        "2.9",
        "every context names the same reporting entity and identifier scheme",
        max(len(reporters) - 1, 0),
        where(lambda context: (context.identifier, context.scheme) != reporter),
    )
    instants = Counter(context.instant for context in contexts.values() if context.instant)
    instant = _commonest(instants)
    undated = sum(context.instant is None for context in contexts.values())
    yield _Check(
        "2.10",
        "every context carries the same instant date",
        max(len(instants) - 1, 0) + undated,
        where(lambda context: context.instant is None or context.instant != instant),
    )
    timed = where(
        lambda context: context.instant is not None and not _PLAIN_DATE.fullmatch(context.instant)
    )
    yield _Check(
        "2.10",
        "every date is a whole day, YYYY-MM-DD, with no time or time zone",
        len(timed),
        timed,
    )
    segments = where(lambda context: context.has_segment)
    yield _Check("2.14", "no context uses xbrli:segment", len(segments), segments)
    other = where(lambda context: context.other_content)
    yield _Check(
        "2.15",
        "a scenario holds one or more dimension members and nothing else",
        len(other),
        other,
    )
    used = {fact.context for fact in view.document.facts} | view.document.indicator_contexts
    unused = [f"context {name}" for name in sorted(set(contexts) - used)]
    yield _Check("2.7", "no context is unused", len(unused), unused, SEVERITY_WARNING)


def _fact_rules(view: _View) -> Iterator[_Check]:
    document = view.document
    unfound = view.names(fact for fact in document.facts if fact.context not in document.contexts)
    unfound += [
        f"a filing indicator in context {name}"
        for name in sorted(document.indicator_contexts - set(document.contexts))
    ]
    yield _Check(
        "1.9",
        "every fact and filing indicator refers to a context of the file",
        len(unfound),
        unfound,
    )
    precise = view.names(fact for fact in document.facts if fact.has_precision)
    yield _Check("2.17", "no fact uses @precision", len(precise), precise)

    numeric = view.numeric()
    unstated = view.names(fact for fact, _kind in numeric if fact.decimals is None)
    yield _Check("2.18", "every numeric fact states @decimals", len(unstated), unstated)
    unreadable = view.names(
        fact
        for fact, _kind in numeric
        if fact.decimals is not None
        and fact.decimals.strip() != _DECIMALS_EXACT
        and not _WHOLE_NUMBER.fullmatch(fact.decimals.strip())
    )
    yield _Check("2.18", "@decimals is a whole number or INF", len(unreadable), unreadable)
    # A count that claims too LITTLE is a structure finding (STR012), which the
    # same return would get from any other source.
    finer = view.names(
        fact
        for fact, kind in numeric
        if kind == TYPE_INTEGER
        and fact.decimals is not None
        and _WHOLE_NUMBER.fullmatch(fact.decimals.strip())
        and int(fact.decimals) > 0
    )
    yield _Check("2.18", "a count states @decimals of 0 or INF", len(finer), finer)

    nil = view.names(fact for fact in document.facts if fact.is_nil)
    yield _Check("2.19", "no fact is nil", len(nil), nil)
    empty = view.names(fact for fact in document.facts if not fact.text.strip() and not fact.is_nil)
    yield _Check("2.19", "no fact is empty", len(empty), empty)


def _unit_rules(view: _View) -> Iterator[_Check]:
    units = view.document.units
    numeric = view.numeric()
    unfound = view.names(fact for fact, _kind in numeric if fact.unit not in units)
    yield _Check("1.9", "every numeric fact refers to a unit of the file", len(unfound), unfound)

    measured = [(fact, kind) for fact, kind in numeric if fact.unit in units]
    no_currency = view.names(
        fact for fact, kind in measured if kind == TYPE_MONETARY and view.currency(fact) is None
    )
    yield _Check(
        "2.24",
        "an amount is in a unit that is one ISO 4217 currency and nothing else",
        len(no_currency),
        no_currency,
    )
    impure = view.names(
        fact for fact, kind in measured if kind != TYPE_MONETARY and units[fact.unit or ""] != _PURE
    )
    yield _Check(
        "3.2", "a number that is not an amount is in the unit xbrli:pure", len(impure), impure
    )

    currencies = view.reporting_currencies()
    reporting = _commonest(currencies)
    elsewhere = [
        f"{view.name(fact)}, in {currency}"
        for fact, currency in view.reporting_amounts()
        if currency != reporting
    ]
    yield _Check(
        "3.1",
        "every amount is in one reporting currency, but for those in their currency of "
        "denomination",
        max(len(currencies) - 1, 0),
        elsewhere,
    )

    used = {fact.unit for fact in view.document.facts}
    unused = [f"unit {name}" for name in sorted(set(units) - used)]
    yield _Check("2.22", "no unit is unused", len(unused), unused, SEVERITY_WARNING)
    kept: dict[tuple[str, str], str] = {}
    repeated = [
        f"unit {name}"
        for name, measure in units.items()
        if measure[1] and kept.setdefault(measure, name) != name
    ]
    yield _Check("2.21", "no two units are the same", len(repeated), repeated, SEVERITY_WARNING)


def _commonest[T](counts: Counter[T]) -> T | None:
    """The value that occurs most often (the first seen, on a tie); ``None`` for none."""
    return counts.most_common(1)[0][0] if counts else None


def _clark(qname: str, pack: TaxonomyPack) -> str:
    """A QName in the pack's prefixes as ``{uri}local``."""
    prefix, _, name = qname.partition(":")
    return f"{{{pack.namespaces.get(prefix, prefix)}}}{name}"
