"""
The EBA's validation rules as XBRL formula assertions — read from the taxonomy.

Pipeline position:
    the EBA framework taxonomy package (``fws/<framework>/val/``, ``.../set/``)
        ->  read_module_assertions  ->  ModuleAssertions
        ->  eba.rulebook (each rule's test, variables and filters)

Key responsibilities:
- Say which assertions a module runs: the ones its validation schema
  (``val/<module>-val.xsd``) links.
- Read each assertion file (``val/vr-<rule>.xml``): its test, each fact
  variable (name, whether it binds a sequence, its fallback value and its own
  filters) and the filters hung off the whole variable set.
- Keep every filter as a tree, so the build can ask which data points a
  variable admits and hold a translated rule to them.
- Say whether an assertion carries the Eurofiling pivot variable, which makes
  it run once on a return that reports none of its cells.
- Say when each rule is run at all: the filing indicators its precondition
  names (``val/<module>-find-prec.xml``), which are not always every template
  the rule reads.

It reads no values and evaluates nothing. Anything it finds that it has no
record for — a filter it does not know — is kept by name (``FILTER_OTHER``),
so that the build refuses the rule rather than run half of it.

References:
- XBRL Formula 1.0; Variables 1.0; Concept, Dimension, Boolean, Aspect-cover,
  General and Match filters 1.0
- EBA XBRL taxonomy architecture — the validation layer (``val``) and the
  assertion-set severities (``set``)
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_filer.taxonomy._linkbase import TaxonomyPackage

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

FILTER_CONCEPT: Final = "concept"
FILTER_EXPLICIT: Final = "explicit"
FILTER_TYPED: Final = "typed"
FILTER_AND: Final = "and"
FILTER_OR: Final = "or"
FILTER_COVER: Final = "cover"
#: The fact's own value against a number: ``names`` is (operator, number).
FILTER_VALUE: Final = "value"
#: The fact's member of ``dimension`` is that of a fact of another variable,
#: the one ``names`` holds.
FILTER_MATCH: Final = "match"
#: A filter this module keeps by name only: the build cannot reason about it.
FILTER_OTHER: Final = "other"

KIND_VALUE: Final = "value"
KIND_EXISTENCE: Final = "existence"

#: The variable every always-run assertion binds beside its own.
PIVOT_VARIABLE: Final = "pvar:_pivot"

_XLINK: Final = "{http://www.w3.org/1999/xlink}"
_ARCROLE: Final = f"{_XLINK}arcrole"
_FROM: Final = f"{_XLINK}from"
_TO: Final = f"{_XLINK}to"
_LABEL: Final = f"{_XLINK}label"
_HREF: Final = f"{_XLINK}href"
_ARC_VARIABLE: Final = "variable-set"
_ARC_SET_FILTER: Final = "variable-set-filter"
_ARC_VARIABLE_FILTER: Final = "variable-filter"
_ARC_BOOLEAN_FILTER: Final = "boolean-filter"
_ARC_PRECONDITION: Final = "variable-set-precondition"
_ASSERTIONS: Final = {"valueAssertion": KIND_VALUE, "existenceAssertion": KIND_EXISTENCE}
_BOOLEAN: Final = {"andFilter": FILTER_AND, "orFilter": FILTER_OR}

#: A module's validation schema links each rule's label and message files by
#: name (``vr-<rule>-lab-en.xml``); the assertion itself is ``vr-<rule>.xml``.
_RULE_FILE: Final = re.compile(r'href="vr-(\w+)(?:-[a-z]+-[a-z]+)?\.xml"')
#: The severity linkbase points at ``../val/vr-<rule>.xml#...`` and at a severity.
_SEVERITY_RULE: Final = re.compile(r"/vr-(\w+)\.xml#")
_SEVERITY_LEVEL: Final = re.compile(r"severities\.xml#(\w+)$")
#: A filing indicator in a precondition: ``$find:tC_08.01.a`` is table C 08.01.a.
_GATE_TABLE: Final = re.compile(r"\$find:t([A-Za-z]+)_([\w.]+)")
_GATE_REST: Final = re.compile(r"\band\b|[()\s]")
_GATE_OR: Final = re.compile(r"\bor\b")
#: A general filter on the fact's own value: ``data(.) lt 1``.
_VALUE_TEST: Final = re.compile(
    r"^\s*data\(\.\)\s*(lt|le|eq|ne|ge|gt|<=|>=|!=|<|>|=)\s*(-?\d+(?:\.\d+)?)\s*$"
)
_VALUE_OPERATORS: Final = {"lt": "<", "le": "<=", "eq": "=", "ne": "!=", "ge": ">=", "gt": ">"}
#: XML that declares a document type or an entity is refused, not parsed.
_FORBIDDEN: Final = (b"<!DOCTYPE", b"<!ENTITY")


# =============================================================================
# Records
# =============================================================================


class AssertionError_(ValueError):  # noqa: N801, N818 - not the built-in AssertionError
    """An assertion file that is not what the EBA's validation layer holds."""


@dataclass(frozen=True)
class Filter:
    """One filter of a variable or a variable set, with what hangs off it.

    Attributes:
        kind: One of the ``FILTER_*`` constants.
        dimension: The dimension an explicit, typed or cover filter is on.
        names: The concepts of a concept filter; the members of an explicit
            one; the operator and the number of a value filter; the variable a
            match filter matches.
        children: The filters of a boolean filter.
        complement: The filter admits what it would otherwise refuse.
        cover: The filter covers its aspect: the variable takes every value of
            it, and it is not matched to the rest of the rule.
        detail: For ``FILTER_OTHER``, the element and what it tests.
    """

    kind: str
    dimension: str | None = None
    names: tuple[str, ...] = ()
    children: tuple[Filter, ...] = ()
    complement: bool = False
    cover: bool = False
    detail: str = ""


@dataclass(frozen=True)
class FactVariable:
    """One fact variable of an assertion."""

    name: str
    sequence: bool
    fallback: str | None
    filters: tuple[Filter, ...]


@dataclass(frozen=True)
class Assertion:
    """One validation rule as its formula file states it.

    Attributes:
        rule_id: The rule's code (``v0314_m``).
        kind: ``KIND_VALUE`` or ``KIND_EXISTENCE``.
        test: The XPath test; ``None`` for an existence assertion.
        variables: Its fact variables, by name.
        group_filters: The filters every variable is read through.
        always_run: It binds the pivot variable, so it is evaluated once even
            where none of its own variables finds a fact.
        content: The file's bytes, for what else reads it (``boe.formulas``).
    """

    rule_id: str
    kind: str
    test: str | None
    variables: Mapping[str, FactVariable]
    group_filters: tuple[Filter, ...]
    always_run: bool
    content: bytes


@dataclass(frozen=True)
class ModuleAssertions:
    """Every assertion one module runs.

    Attributes:
        module: The module's code, lower case (``corep_of_ind``).
        folder: The framework folder they were read from.
        assertions: The assertions, by rule code.
        severities: Rule code -> ``ERROR`` or ``WARNING``, as the taxonomy's
            severity linkbase states it; a rule it does not list is an error.
        gates: Rule code -> when the rule is run, as the module's
            filing-indicator preconditions state it: one set of table codes
            per alternative, and the rule runs on a return that reports every
            table of at least one. A rule absent here has no precondition and
            runs on every return.
    """

    module: str
    folder: str
    assertions: Mapping[str, Assertion]
    severities: Mapping[str, str]
    gates: Mapping[str, tuple[frozenset[str], ...]] = field(default_factory=dict)


# =============================================================================
# Public entry points
# =============================================================================


def read_module_assertions(package: TaxonomyPackage, module: str) -> ModuleAssertions:
    """Read every assertion ``module`` runs from the framework taxonomy.

    Args:
        package: The framework taxonomy package, opened.
        module: The module's code (``COREP_OF_IND``), in any case.

    Raises:
        AssertionError_: the package has no validation schema for the module,
            or an assertion file is not one.
    """
    code = module.lower()
    schemas = package.ending_with(f"/val/{code}-val.xsd")
    if len(schemas) != 1:
        raise AssertionError_(
            f"{package.path.name} holds {len(schemas)} validation schema(s) for {module}"
        )
    folder = schemas[0].rsplit("/val/", 1)[0]
    listed = sorted(set(_RULE_FILE.findall(package.read(schemas[0]).decode("utf-8-sig"))))
    assertions = {
        rule_id: read_assertion(package.read(f"{folder}/val/vr-{rule_id}.xml"), rule_id)
        for rule_id in listed
    }
    severity_file = f"{folder}/set/{code}-val-severity.xml"
    severities = _severities(package.read(severity_file)) if package.has(severity_file) else {}
    gate_file = f"{folder}/val/{code}-find-prec.xml"
    gates = read_gates(package.read(gate_file)) if package.has(gate_file) else {}
    logger.info("read %d assertion(s) of %s from %s", len(assertions), module, folder)
    return ModuleAssertions(
        module=code,
        folder=folder,
        assertions=assertions,
        severities=severities,
        gates={rule_id: gate for rule_id, gate in gates.items() if rule_id in assertions},
    )


def read_assertion(content: bytes, rule_id: str) -> Assertion:
    """Read one assertion file.

    Raises:
        AssertionError_: the file declares a document type or an entity, or
            holds no assertion, or more than one.
    """
    if any(marker in content for marker in _FORBIDDEN):
        raise AssertionError_(f"vr-{rule_id}.xml declares a document type or an entity; not read")
    root = ET.fromstring(content)  # noqa: S314 - DOCTYPE and ENTITY refused above
    resources: dict[str, ET.Element] = {}
    arcs: dict[str, list[ET.Element]] = {}
    for element in root.iter():
        if (label := element.get(_LABEL)) is not None:
            resources[label] = element
        elif (source := element.get(_FROM)) is not None:
            arcs.setdefault(source, []).append(element)
    found = [
        (label, element)
        for label, element in resources.items()
        if _local(element.tag) in _ASSERTIONS
    ]
    if len(found) != 1:
        raise AssertionError_(f"vr-{rule_id}.xml holds {len(found)} assertions, not one")
    label, element = found[0]
    variables: dict[str, FactVariable] = {}
    group_filters: list[Filter] = []
    always_run = False
    for arc in arcs.get(label, ()):
        role, target = _role(arc), resources.get(arc.get(_TO, ""))
        if target is None:
            continue
        if role == _ARC_SET_FILTER:
            group_filters.append(_filter(arc, target, resources, arcs))
        elif role == _ARC_VARIABLE and (name := arc.get("name")) is not None:
            if _local(target.tag) != "factVariable":
                always_run = always_run or name == PIVOT_VARIABLE
                continue
            variables[name] = FactVariable(
                name=name,
                sequence=target.get("bindAsSequence") == "true",
                fallback=target.get("fallbackValue"),
                filters=tuple(
                    _filter(inner, resource, resources, arcs)
                    for inner in arcs.get(arc.get(_TO, ""), ())
                    if _role(inner) == _ARC_VARIABLE_FILTER
                    and (resource := resources.get(inner.get(_TO, ""))) is not None
                ),
            )
    return Assertion(
        rule_id=rule_id,
        kind=_ASSERTIONS[_local(element.tag)],
        test=element.get("test"),
        variables=variables,
        group_filters=tuple(group_filters),
        always_run=always_run,
        content=content,
    )


def read_gates(content: bytes) -> dict[str, tuple[frozenset[str], ...]]:
    """Rule code -> its gate, from a module's filing-indicator precondition linkbase.

    Raises:
        AssertionError_: the file declares a document type or an entity, or a
            precondition is more than filing indicators joined by ``and`` and
            ``or``.
    """
    if any(marker in content for marker in _FORBIDDEN):
        raise AssertionError_("the precondition linkbase declares a document type or an entity")
    root = ET.fromstring(content)  # noqa: S314 - DOCTYPE and ENTITY refused above
    tests: dict[str, str] = {}
    rules: dict[str, str] = {}
    for element in root.iter():
        label = element.get(_LABEL)
        if label is None:
            continue
        if _local(element.tag) == "precondition":
            tests[label] = element.get("test", "")
        elif (rule := _SEVERITY_RULE.search(f"/{element.get(_HREF, '')}")) is not None:
            rules[label] = rule.group(1)
    gates: dict[str, tuple[frozenset[str], ...]] = {}
    for element in root.iter():
        source, target = element.get(_FROM), element.get(_TO)
        if _role(element) != _ARC_PRECONDITION or source not in rules or target not in tests:
            continue
        if rules[source] in gates:
            raise AssertionError_(f"{rules[source]} has more than one precondition")
        gates[rules[source]] = _gate(tests[target])
    return gates


# =============================================================================
# Private helpers
# =============================================================================


def _gate(test: str) -> tuple[frozenset[str], ...]:
    """A precondition as alternatives of table codes: ``(A and B) or (A and C)``."""
    alternatives: list[frozenset[str]] = []
    for part in _GATE_OR.split(test):
        tables = frozenset(f"{letters} {rest}" for letters, rest in _GATE_TABLE.findall(part))
        left_over = _GATE_REST.sub("", _GATE_TABLE.sub("", part))
        if left_over or not tables or part.count("(") != part.count(")"):
            raise AssertionError_(f"the precondition {test!r} is not a list of filing indicators")
        alternatives.append(tables)
    return tuple(alternatives)


def _filter(
    arc: ET.Element,
    resource: ET.Element,
    resources: Mapping[str, ET.Element],
    arcs: Mapping[str, list[ET.Element]],
    seen: frozenset[str] = frozenset(),
) -> Filter:
    """One filter, with the filters of a boolean filter beneath it."""
    name = _local(resource.tag)
    complement = arc.get("complement") == "true"
    cover = arc.get("cover") == "true"
    if name in _BOOLEAN:
        label = resource.get(_LABEL, "")
        children = tuple(
            _filter(inner, target, resources, arcs, seen | {label})
            for inner in arcs.get(label, ())
            if _role(inner) == _ARC_BOOLEAN_FILTER
            and (target := resources.get(inner.get(_TO, ""))) is not None
            and inner.get(_TO, "") not in seen
        )
        return Filter(_BOOLEAN[name], children=children, complement=complement, cover=cover)
    qnames = [
        (_local(child.tag), (grandchild.text or "").strip())
        for child in resource
        for grandchild in child
        if _local(grandchild.tag) == "qname"
    ]
    if name == "conceptName":
        concepts = tuple(text for tag, text in qnames if tag == "concept")
        return Filter(FILTER_CONCEPT, names=concepts, complement=complement, cover=cover)
    dimension = next((text for tag, text in qnames if tag == "dimension"), None)
    if name in ("explicitDimension", "typedDimension") and dimension and not resource.get("test"):
        members = tuple(text for tag, text in qnames if tag == "member")
        plain = len(members) == sum(1 for child in resource if _local(child.tag) == "member")
        if plain:
            kind = FILTER_EXPLICIT if name == "explicitDimension" else FILTER_TYPED
            return Filter(
                kind, dimension=dimension, names=members, complement=complement, cover=cover
            )
    if name == "aspectCover":
        return Filter(FILTER_COVER, dimension=dimension, complement=complement, cover=cover)
    if name == "general" and (value := _VALUE_TEST.match(resource.get("test", ""))) is not None:
        operator = _VALUE_OPERATORS.get(value.group(1), value.group(1))
        return Filter(
            FILTER_VALUE, names=(operator, value.group(2)), complement=complement, cover=cover
        )
    if name == "matchDimension" and resource.get("variable") and resource.get("dimension"):
        return Filter(
            FILTER_MATCH,
            dimension=resource.get("dimension"),
            names=(resource.get("variable", ""),),
            complement=complement,
            cover=cover,
        )
    detail = " ".join(
        f"{key}={value}" for key, value in sorted(resource.attrib.items()) if "}" not in key
    )
    return Filter(FILTER_OTHER, complement=complement, cover=cover, detail=f"{name} {detail}")


def _severities(content: bytes) -> dict[str, str]:
    """Rule code -> severity, from a module's assertion-severity linkbase."""
    if any(marker in content for marker in _FORBIDDEN):
        raise AssertionError_("the severity linkbase declares a document type or an entity")
    root = ET.fromstring(content)  # noqa: S314 - DOCTYPE and ENTITY refused above
    rules: dict[str, str] = {}
    levels: dict[str, str] = {}
    for element in root.iter():
        label, href = element.get(_LABEL), element.get(_HREF)
        if label is None or href is None:
            continue
        if (rule := _SEVERITY_RULE.search(href)) is not None:
            rules[label] = rule.group(1)
        elif (level := _SEVERITY_LEVEL.search(href)) is not None:
            levels[label] = level.group(1).upper()
    return {
        rules[source]: levels[target]
        for element in root.iter()
        if (source := element.get(_FROM)) in rules and (target := element.get(_TO)) in levels
    }


def _role(arc: ET.Element) -> str:
    return arc.get(_ARCROLE, "").rsplit("/", 1)[-1]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
