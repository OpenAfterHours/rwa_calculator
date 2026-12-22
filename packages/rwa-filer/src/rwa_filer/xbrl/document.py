"""
What an XBRL instance file holds, read in one pass and put in Python's terms.

Pipeline position:
    <name>.xbrl | <name>.zip  ->  read_content  ->  parse_document  ->  Document
        ->  xbrl.filing_rules  (which Filing Manual rules the file breaks)
        ->  xbrl.reader        (which cell of the taxonomy each fact is)

Key responsibilities:
- Refuse what is not a filing at all: not well-formed XML, not ``xbrli:xbrl``,
  not in UTF-8, or declaring a document type.
- Read every context, unit, filing indicator and fact, with each prefixed name
  put in the namespace its prefix has AT THAT ELEMENT. A prefix may be declared
  on any element, and is in force on that element and inside it — not after it.
- Note what only the pass over the XML can see and a Filing Manual rule
  forbids (``Document.breaches``): a footnote, an ``xml:base``, a second
  context with the same id. Nothing is judged here; ``filing_rules`` does that.
- Leave nothing out in silence. An element that is none of the above is noted.

It knows nothing of any taxonomy.

Security: an instance is untrusted input. A document type declaration is
refused outright — a filing never has one, and it is the only way an XML file
can declare entities. It is looked for in the file's bytes, which is sound only
because a file in any encoding but UTF-8 is refused first. A zipped filing is
read only if it holds exactly one instance of a bounded size.

References:
- BoE XBRL Filing Manual v1.0.1: 1.1 (.xbrl, .zip), 1.4 (UTF-8), 1.6 (filing
  indicators), 1.9 (valid XBRL), 2.x (what a file may hold)
- XBRL 2.1; XBRL Dimensions 1.0; Namespaces in XML 1.0, section 6.1 (scoping)
"""

from __future__ import annotations

import codecs
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final
from xml.etree import ElementTree

from rwa_filer.xbrl.writer import NS_FIND, NS_LINK, NS_XBRLDI, NS_XBRLI, NS_XLINK

if TYPE_CHECKING:
    from collections.abc import Mapping

# =============================================================================
# Constants
# =============================================================================

#: The largest instance read from a zip, uncompressed. The Bank's own full
#: PRA001 sample is 45 MB; this is a bound on a hostile archive, not on a return.
MAX_INSTANCE_BYTES: Final = 2 * 1024**3

# The Filing Manual rules whose breaches are noted while the file is parsed.
RULE_INDICATED_ONCE: Final = "1.6.1"
RULE_INDICATORS_FIRST: Final = "1.6.2"
RULE_VALID_XBRL: Final = "1.9"
RULE_NO_SCHEMA_LOCATION: Final = "1.14"
RULE_NO_XINCLUDE: Final = "1.15"
RULE_NO_XML_BASE: Final = "2.1"
RULE_NO_LINKBASE_REF: Final = "2.4"
RULE_CONTEXT_ID: Final = "2.6"
RULE_NO_FOOTNOTES: Final = "2.25"

_NS_XSI: Final = "http://www.w3.org/2001/XMLSchema-instance"  # NOSONAR - an identifier
_NS_XINCLUDE: Final = "http://www.w3.org/2001/XInclude"  # NOSONAR - an identifier
_NS_XML: Final = "http://www.w3.org/XML/1998/namespace"  # NOSONAR - an identifier

_ROOT: Final = f"{{{NS_XBRLI}}}xbrl"
_CONTEXT: Final = f"{{{NS_XBRLI}}}context"
_UNIT: Final = f"{{{NS_XBRLI}}}unit"
_MEASURE: Final = f"{{{NS_XBRLI}}}measure"
_SCHEMA_REF: Final = f"{{{NS_LINK}}}schemaRef"
_LINKBASE_REF: Final = f"{{{NS_LINK}}}linkbaseRef"
_FOOTNOTES: Final = f"{{{NS_LINK}}}footnoteLink"
_ROLE_REFS: Final = frozenset({f"{{{NS_LINK}}}roleRef", f"{{{NS_LINK}}}arcroleRef"})
_INDICATORS: Final = f"{{{NS_FIND}}}fIndicators"
_INDICATOR: Final = f"{{{NS_FIND}}}filingIndicator"
_FILED: Final = f"{{{NS_FIND}}}filed"
_HREF: Final = f"{{{NS_XLINK}}}href"
_NIL: Final = f"{{{_NS_XSI}}}nil"
_ENTITY: Final = f"{{{NS_XBRLI}}}entity"
_IDENTIFIER: Final = f"{{{NS_XBRLI}}}identifier"
_SEGMENT: Final = f"{{{NS_XBRLI}}}segment"
_SCENARIO: Final = f"{{{NS_XBRLI}}}scenario"
_PERIOD: Final = f"{{{NS_XBRLI}}}period"
_INSTANT: Final = f"{{{NS_XBRLI}}}instant"
_EXPLICIT: Final = f"{{{NS_XBRLDI}}}explicitMember"
_TYPED: Final = f"{{{NS_XBRLDI}}}typedMember"
_XINCLUDE: Final = f"{{{_NS_XINCLUDE}}}include"

#: An attribute no element may carry, and the rule that says so.
_FORBIDDEN_ATTRIBUTES: Final[Mapping[str, str]] = {
    f"{{{_NS_XSI}}}schemaLocation": RULE_NO_SCHEMA_LOCATION,
    f"{{{_NS_XSI}}}noNamespaceSchemaLocation": RULE_NO_SCHEMA_LOCATION,
    f"{{{_NS_XML}}}base": RULE_NO_XML_BASE,
}
#: Bytes a file must hold for any element of it to break one of those rules.
#: Most files hold none, and then no element's attributes are looked through.
_FORBIDDEN_MARKERS: Final = (b"chemaLocation", b"xml:base", _NS_XINCLUDE.encode())

_DECLARED_ENCODING: Final = re.compile(
    rb"""(?:\xef\xbb\xbf)?<\?xml\s[^?]*?\sencoding\s*=\s*["']([^"'?]*)["']"""
)
_NOT_UTF_8_MARKS: Final = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE, codecs.BOM_UTF32_BE)

_FALSE: Final[frozenset[str]] = frozenset({"false", "0"})
_TRUE: Final[frozenset[str]] = frozenset({"true", "1"})

#: One dimension of a fact as read: (member QName or typed value, typed element).
Value = tuple[str, str | None]


# =============================================================================
# Public classes
# =============================================================================


class InstanceFormatError(ValueError):
    """The file is not an XBRL instance this package can read at all."""


@dataclass(frozen=True)
class Scope:
    """The namespace prefixes in force on one element.

    One is built per set of declarations, not per element: a filing declares
    its namespaces on the root, so one scope serves the whole file. A scope is
    never changed, and that is what keeps ``clark``, the names already
    resolved under it, true. A declaration inside it that repeats what is in
    force starts nothing, and the same declarations made again and again — a
    writer that declares each fact's own prefix on the fact — share one scope.
    """

    uris: Mapping[str, str]
    clark: dict[str, str] = field(default_factory=dict)
    within: dict[tuple[tuple[str, str], ...], Scope] = field(default_factory=dict)

    def declaring(self, declarations: tuple[tuple[str, str], ...]) -> Scope:
        """The scope inside an element of this one that declares ``(prefix, uri)`` pairs."""
        if all(self.uris.get(prefix) == uri for prefix, uri in declarations):
            return self
        known = self.within.get(declarations)
        if known is None:
            known = self.within[declarations] = Scope({**self.uris, **dict(declarations)})
        return known

    def split(self, qname: str) -> tuple[str, str]:
        """``qname`` as ``(namespace URI, local name)``."""
        prefix, _, name = qname.rpartition(":")
        return self.uris.get(prefix, ""), name

    def clark_of(self, qname: str) -> str:
        """``qname`` as ``{uri}local``."""
        known = self.clark.get(qname)
        if known is None:
            uri, name = self.split(qname)
            known = self.clark[qname] = f"{{{uri}}}{name}"
        return known


@dataclass(frozen=True)
class Context:
    """One context: who reports, as at when, and the dimension members it carries.

    Attributes:
        identifier: The first identifier directly under any entity.
        scheme: That identifier's scheme.
        instant: The first instant directly under any period, as written.
        members: ``(dimension, (member, None))`` for an explicit member and
            ``(dimension, (value, element))`` for a typed one, every name as
            ``{uri}local``, the explicit ones first.
        has_segment: A segment sits directly under an entity.
        has_scenario: The context has a scenario.
        other_content: The scenario is empty, or holds something besides
            dimension members.
    """

    identifier: str
    scheme: str
    instant: str | None
    members: tuple[tuple[str, Value], ...]
    has_segment: bool
    has_scenario: bool = False
    other_content: bool = False


@dataclass(frozen=True)
class RawFact:
    """One fact as the file writes it."""

    name: tuple[str, str]
    context: str
    unit: str | None
    decimals: str | None
    has_precision: bool
    is_nil: bool
    text: str
    scope: Scope


@dataclass
class Document:
    """What an instance holds.

    Attributes:
        units: Each unit's one measure, as ``(namespace URI, local name)``;
            ``("", "")`` for a unit that is anything but one measure.
        indicators: ``{filing indicator: filed}``.
        breaches: Where the file does what a Filing Manual rule forbids, by
            rule, for what only the parse can see (``RULE_...``).
    """

    schema_refs: list[str] = field(default_factory=list)
    contexts: dict[str, Context] = field(default_factory=dict)
    units: dict[str, tuple[str, str]] = field(default_factory=dict)
    indicators: dict[str, bool] = field(default_factory=dict)
    indicator_contexts: set[str] = field(default_factory=set)
    facts: list[RawFact] = field(default_factory=list)
    breaches: dict[str, list[str]] = field(default_factory=dict)

    def breach(self, rule: str, where: str) -> None:
        """Note that the file breaks ``rule`` at ``where``."""
        self.breaches.setdefault(rule, []).append(where)


# =============================================================================
# Public functions
# =============================================================================


def read_content(source: Path | bytes) -> bytes:
    """The instance's bytes, taken out of a zip where the source is one."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    if not data.startswith(b"PK\x03\x04"):
        return data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = [info for info in archive.infolist() if info.filename.lower().endswith(".xbrl")]
        if len(members) != 1:
            raise InstanceFormatError(
                f"A zipped filing holds exactly one .xbrl file; this one holds {len(members)}"
            )
        if members[0].file_size > MAX_INSTANCE_BYTES:
            raise InstanceFormatError("The .xbrl file in the zip is implausibly large")
        return archive.read(members[0])


def parse_document(data: bytes) -> Document:
    """One streaming pass over the instance ``data``.

    Raises:
        InstanceFormatError: it is not well-formed XML in UTF-8, is not an
            XBRL instance, or declares a document type.
    """
    _refuse_other_encodings(data)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise InstanceFormatError(
            "The file declares a document type. An XBRL filing never has one, and it is "
            "refused rather than processed."
        )
    document = Document()
    try:
        _read(data, document)
    except ElementTree.ParseError as error:
        raise InstanceFormatError(f"The file is not well-formed XML: {error}") from error
    return document


# =============================================================================
# Private helpers
# =============================================================================


@dataclass(frozen=True, slots=True)
class _Scopes:
    """The scope of a child of the root, and of each element inside it that has another."""

    outer: Scope
    inner: Mapping[ElementTree.Element, Scope]

    def of(self, element: ElementTree.Element) -> Scope:
        return self.inner.get(element, self.outer)


def _refuse_other_encodings(data: bytes) -> None:
    """Refuse a file that is not in UTF-8 (Filing Manual rule 1.4).

    It is refused, not reported: every byte search made of the file after this
    — for a document type above all — is a search for UTF-8.
    """
    declared = _DECLARED_ENCODING.match(data)
    if data.startswith(_NOT_UTF_8_MARKS) or b"\x00" in data[:4]:
        found = "UTF-16 or UTF-32"
    elif declared is not None and declared[1].upper() != b"UTF-8":
        found = declared[1].decode("ascii", "replace")
    else:
        return
    raise InstanceFormatError(
        f"The file is encoded as {found}. A filing must be in UTF-8 (Filing Manual rule 1.4)."
    )


def _read(data: bytes, document: Document) -> None:
    """Read ``data`` into ``document``, one child of the root at a time."""
    watched = any(marker in data for marker in _FORBIDDEN_MARKERS)
    declared: list[tuple[str, str]] = []
    # The scopes open at this point of the file, each with the depth of the
    # element that opened it. The root is at depth 0.
    scopes: list[tuple[int, Scope]] = []
    inner: dict[ElementTree.Element, Scope] = {}
    depth = 0
    for event, payload in ElementTree.iterparse(
        io.BytesIO(data), events=("start-ns", "start", "end")
    ):
        if event == "start-ns":
            declared.append(payload)
            continue
        if event == "start":
            if depth == 0:
                _require_root(payload)
                scopes.append((0, Scope(dict(declared))))
            elif declared:
                scope = scopes[-1][1].declaring(tuple(declared))
                if scope is not scopes[-1][1]:
                    scopes.append((depth, scope))
            declared.clear()
            if scopes[-1][0] > 1:
                inner[payload] = scopes[-1][1]
            if watched:
                _note_forbidden(payload, document)
            depth += 1
            continue
        depth -= 1
        if depth == 1:
            _read_top_level(payload, document, _Scopes(scopes[-1][1], inner))
            payload.clear()
            inner.clear()
        if scopes[-1][0] == depth:
            scopes.pop()


def _require_root(element: ElementTree.Element) -> None:
    if element.tag != _ROOT:
        raise InstanceFormatError(
            "The file's root element is not xbrli:xbrl, so it is not an XBRL instance"
        )


def _note_forbidden(element: ElementTree.Element, document: Document) -> None:
    """Note an attribute or element the Filing Manual forbids anywhere in a file."""
    name = _local(element.tag)
    if element.tag == _XINCLUDE:
        document.breach(RULE_NO_XINCLUDE, f"element {name}")
    for attribute in element.attrib:
        rule = _FORBIDDEN_ATTRIBUTES.get(attribute)
        if rule is not None:
            document.breach(rule, f"@{_local(attribute)} on element {name}")


def _read_top_level(element: ElementTree.Element, document: Document, scopes: _Scopes) -> None:
    """Record one child of the root: a context, unit, schemaRef, indicator set or fact."""
    tag = element.tag
    if tag == _CONTEXT:
        _record_context(element, document, scopes)
    elif tag == _UNIT:
        name = element.get("id", "")
        if name in document.units:
            document.breach(RULE_VALID_XBRL, f"a second unit with the id {name!r}")
        document.units[name] = _read_unit(element, scopes)
    elif tag == _INDICATORS:
        _record_indicators(element, document)
    elif tag == _SCHEMA_REF:
        document.schema_refs.append(element.get(_HREF, ""))
    elif tag == _LINKBASE_REF:
        document.breach(RULE_NO_LINKBASE_REF, f"linkbaseRef to {element.get(_HREF, '')!r}")
    elif tag == _FOOTNOTES:
        document.breach(RULE_NO_FOOTNOTES, "footnoteLink")
    elif element.get("contextRef") is not None and tag.startswith("{"):
        uri, _, name = tag[1:].partition("}")
        document.facts.append(
            RawFact(
                name=(uri, name),
                context=element.get("contextRef", ""),
                unit=element.get("unitRef"),
                decimals=element.get("decimals"),
                has_precision=element.get("precision") is not None,
                is_nil=element.get(_NIL, "false").strip().lower() in _TRUE,
                text=element.text or "",
                scope=scopes.outer,
            )
        )
    elif tag != _XINCLUDE and tag not in _ROLE_REFS:
        document.breach(RULE_VALID_XBRL, f"element {_local(tag)}, which has no @contextRef")


def _record_context(element: ElementTree.Element, document: Document, scopes: _Scopes) -> None:
    name = element.get("id", "")
    if not name:
        document.breach(RULE_CONTEXT_ID, "a context with no id")
    elif name in document.contexts:
        document.breach(RULE_CONTEXT_ID, f"a second context with the id {name!r}")
    context = document.contexts[name] = _read_context(element, scopes)
    if len({dimension for dimension, _value in context.members}) != len(context.members):
        document.breach(RULE_VALID_XBRL, f"context {name}, which gives one dimension twice")


def _record_indicators(element: ElementTree.Element, document: Document) -> None:
    """One ``find:fIndicators``: which templates are filed, and which are not."""
    if document.facts:
        document.breach(RULE_INDICATORS_FIRST, "filing indicators after a fact")
    elif document.indicators:
        document.breach(RULE_INDICATORS_FIRST, "a second find:fIndicators")
    for indicator in element.iter(_INDICATOR):
        code = (indicator.text or "").strip()
        if not code:
            document.breach(RULE_VALID_XBRL, "a filing indicator that names no template")
            continue
        if code in document.indicators:
            document.breach(RULE_INDICATED_ONCE, f"filing indicator {code}")
        document.indicators[code] = indicator.get(_FILED, "true").strip().lower() not in _FALSE
        document.indicator_contexts.add(indicator.get("contextRef", ""))


def _read_unit(element: ElementTree.Element, scopes: _Scopes) -> tuple[str, str]:
    """The unit's measure, where that is all it is: no divide, no second measure."""
    parts = list(element)
    if len(parts) != 1 or parts[0].tag != _MEASURE:
        return "", ""
    return scopes.of(parts[0]).split((parts[0].text or "").strip())


def _read_context(element: ElementTree.Element, scopes: _Scopes) -> Context:
    """One context, read in one walk of its children (``Context`` says what counts)."""
    identifier: ElementTree.Element | None = None
    instant: ElementTree.Element | None = None
    has_segment = has_scenario = other_content = False
    for section in element:
        if section.tag == _ENTITY:
            identifier, segment_here = _read_entity(section, identifier)
            has_segment = has_segment or segment_here
        elif section.tag == _PERIOD:
            if instant is None:
                instant = next((part for part in section if part.tag == _INSTANT), None)
        elif section.tag == _SCENARIO:
            has_scenario = True
            other_content = other_content or _has_other_content(section)
    return Context(
        identifier=(identifier.text or "").strip() if identifier is not None else "",
        scheme=identifier.get("scheme", "") if identifier is not None else "",
        instant=((instant.text or "").strip() or None) if instant is not None else None,
        members=_context_members(element, scopes),
        has_segment=has_segment,
        has_scenario=has_scenario,
        other_content=other_content,
    )


def _read_entity(
    entity: ElementTree.Element, identifier: ElementTree.Element | None
) -> tuple[ElementTree.Element | None, bool]:
    """One entity's children: the reporter so far, and whether a segment sits directly under it.

    ``identifier`` is the one an earlier entity of the context gave, and is kept
    where there is one: the reporter is the first identifier under ANY entity.
    """
    has_segment = False
    for part in entity:
        if part.tag == _IDENTIFIER:
            if identifier is None:
                identifier = part
        elif part.tag == _SEGMENT:
            has_segment = True
    return identifier, has_segment


def _has_other_content(scenario: ElementTree.Element) -> bool:
    """Whether a scenario is anything but one or more dimension members (rule 2.15)."""
    if len(scenario) == 0 or (scenario.text or "").strip():
        return True
    return any(
        part.tag not in (_EXPLICIT, _TYPED) or (part.tail or "").strip() for part in scenario
    )


def _context_members(
    element: ElementTree.Element, scopes: _Scopes
) -> tuple[tuple[str, Value], ...]:
    """A context's dimension members wherever they sit in it, the explicit ones first.

    A typed member with no child element holds no value and is left out.
    """
    members: list[tuple[str, Value]] = []
    for explicit in element.iter(_EXPLICIT):
        clark = scopes.of(explicit).clark_of
        dimension = clark(explicit.get("dimension", ""))
        members.append((dimension, (clark((explicit.text or "").strip()), None)))
    for typed in element.iter(_TYPED):
        dimension = scopes.of(typed).clark_of(typed.get("dimension", ""))
        child = next(iter(typed), None)
        if child is not None:
            members.append((dimension, ((child.text or "").strip(), child.tag)))
    return tuple(members)


def _local(tag: str) -> str:
    """An element or attribute's local name, for a message."""
    return tag.rpartition("}")[2]
