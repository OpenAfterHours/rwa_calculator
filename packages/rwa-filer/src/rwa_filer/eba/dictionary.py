"""
XBRL dictionary reader — metrics, dimensions and enumerations from the taxonomy itself.

Pipeline position:
    dictionary taxonomy package (``…/dict/met``, ``…/dict/dim``, ``…/dict/dom``)
        ->  read_xbrl_dictionary(package)  ->  XbrlDictionary
        ->  linkbase_compiler.compile_pack_from_taxonomy

Key responsibilities:
- Read every metric of ``dict/met/met.xsd``: its data type (from the XBRL item
  type), its period type, its standard label and, for an enumeration metric,
  the domain hierarchy its values are drawn from (``enum:linkrole``).
- Read every dimension of ``dict/dim/dim.xsd``: explicit or typed, its domain,
  its default member (``dimension-default`` arcs of ``dim-def.xml``) and, for a
  typed dimension, the element and simple type its values are written in.
- List an enumeration hierarchy's members: the usable members reachable from
  the domain head through ``domain-member`` arcs in that hierarchy's link role,
  in arc order.
- Produce the same ``_workbook.Dictionary`` the workbook reader produces, so
  the pack assembly cannot tell which source it came from.

The EBA's DPM dictionary workbook of its 3.0 frameworks lists domains, members
and hierarchies but no metrics, so for an EBA framework the dictionary
TAXONOMY is the one complete source — and it is also what the gateway loads.

References:
- XBRL 2.1 (item types, ``xbrli:periodType``, standard labels)
- XBRL Dimensions 1.0 (``dimension-domain``, ``dimension-default``,
  ``domain-member``, ``xbrldt:usable``, ``xbrldt:typedDomainRef``)
- Extensible Enumerations 1.0 (``enum:domain``, ``enum:linkrole``)
- EBA DPM / XBRL taxonomy architecture: the ``dict`` folder layout
"""

from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from rwa_filer.taxonomy._linkbase import href_to_qname
from rwa_filer.taxonomy._workbook import Dictionary, DimensionInfo, MetricInfo

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from rwa_filer.taxonomy._linkbase import TaxonomyPackage

_XS: Final = "{http://www.w3.org/2001/XMLSchema}"
_XBRLI: Final = "{http://www.xbrl.org/2003/instance}"
_XBRLDT: Final = "{http://xbrl.org/2005/xbrldt}"
_XLINK: Final = "{http://www.w3.org/1999/xlink}"
_LINK: Final = "{http://www.xbrl.org/2003/linkbase}"

_ARC_DIMENSION_DOMAIN: Final = "http://xbrl.org/int/dim/arcrole/dimension-domain"  # NOSONAR
_ARC_DIMENSION_DEFAULT: Final = "http://xbrl.org/int/dim/arcrole/dimension-default"  # NOSONAR
_ARC_DOMAIN_MEMBER: Final = "http://xbrl.org/int/dim/arcrole/domain-member"  # NOSONAR

#: The standard label role, matched on its final path segment.
_STANDARD_LABEL: Final = "/role/label"

#: XBRL item types (local name) -> the pack's data-type names. ``trueItemType``
#: (the EBA's "true or nothing") is a boolean the filer can only state as true.
ITEM_TYPES: Final = {
    "monetaryItemType": "monetary",
    "percentItemType": "percentage",
    "integerItemType": "integer",
    "decimalItemType": "decimal",
    "stringItemType": "string",
    "booleanItemType": "boolean",
    "trueItemType": "boolean",
    "dateItemType": "date",
    "enumerationItemType": "enumeration",
}

#: XML Schema simple types (local name) of a typed dimension's element -> pack names.
_TYPED_TYPES: Final = {"string": "string", "integer": "integer", "date": "date"}


# ── Records ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class XbrlDictionary:
    """A dictionary taxonomy, read.

    Attributes:
        dictionary: Metrics and dimensions keyed by prefixed QName, as the
            workbook reader produces them.
        hierarchies: Enumeration hierarchy name (``eba_AS:eba_AS1``) -> its link
            role and the package path of the definition linkbase that holds it.
        notes: Conditions the reader recorded.
    """

    dictionary: Dictionary
    hierarchies: Mapping[str, tuple[str, str]]
    notes: tuple[str, ...] = ()


# ── Public entry point ────────────────────────────────────────────────────────


def read_xbrl_dictionary(package: TaxonomyPackage) -> XbrlDictionary:
    """Read the metrics and dimensions of every ``dict`` folder in ``package``.

    Raises:
        ValueError: the package holds no ``dict/met/met.xsd`` (it is not a
            dictionary taxonomy), or a part is not well-formed XML.
    """
    schemas = package.ending_with("/dict/met/met.xsd")
    if not schemas:
        raise ValueError(f"taxonomy package {package.path.name} has no dict/met/met.xsd")
    notes: list[str] = []
    metrics: dict[str, MetricInfo] = {}
    hierarchies: dict[str, tuple[str, str]] = {}
    for schema in schemas:
        labels = _concept_labels(package, schema[: -len(".xsd")] + "-lab-en.xml")
        for element in package.parse(schema).iter(f"{_XS}element"):
            qname = _item_qname(schema, element)
            if qname is None:
                continue
            kind = ITEM_TYPES.get(element.get("type", "").rpartition(":")[2])
            if kind is None:
                notes.append(f"metric {qname} has item type {element.get('type')!r}, not read")
            hierarchy = _hierarchy_of(element, schema)
            if hierarchy is not None:
                hierarchies.setdefault(hierarchy[0], hierarchy[1:])
            metrics[qname] = MetricInfo(
                type=kind,
                period=element.get(f"{_XBRLI}periodType"),
                label=labels.get(element.get("id", "")),
                enumeration=None if hierarchy is None else hierarchy[0],
            )
    dimensions: dict[str, DimensionInfo] = {}
    for schema in package.ending_with("/dict/dim/dim.xsd"):
        dimensions.update(_dimensions(package, schema, notes))
    return XbrlDictionary(
        dictionary=Dictionary(package.path.name, metrics, dimensions),
        hierarchies=hierarchies,
        notes=tuple(notes),
    )


# ── Supporting public functions ───────────────────────────────────────────────


def hierarchy_members(package: TaxonomyPackage, role: str, part: str) -> tuple[str, ...]:
    """The usable members of one hierarchy, depth first in arc order.

    Args:
        package: The dictionary taxonomy package.
        role: The hierarchy's link role (an enumeration metric's ``enum:linkrole``).
        part: The package path of the definition linkbase that holds it
            (``XbrlDictionary.hierarchies``).

    Returns:
        Member QNames (``eba_AS:x1``). Empty when the part or the role is absent.
    """
    if not package.has(part):
        return ()
    for link in package.parse(part).iter(f"{_LINK}definitionLink"):
        if link.get(f"{_XLINK}role") != role:
            continue
        locators = {
            loc.get(f"{_XLINK}label"): href_to_qname(_resolve(part, loc.get(f"{_XLINK}href", "")))
            for loc in link.iter(f"{_LINK}loc")
        }
        children: dict[str, list[tuple[float, str, bool]]] = {}
        targets: set[str] = set()
        for arc in link.iter(f"{_LINK}definitionArc"):
            if arc.get(f"{_XLINK}arcrole") != _ARC_DOMAIN_MEMBER:
                continue
            source = locators.get(arc.get(f"{_XLINK}from"), "")
            target = locators.get(arc.get(f"{_XLINK}to"), "")
            usable = arc.get(f"{_XBRLDT}usable") != "false"
            children.setdefault(source, []).append((float(arc.get("order", "0")), target, usable))
            targets.add(target)
        heads = [source for source in children if source not in targets]
        return tuple(dict.fromkeys(_descend(heads, children)))
    return ()


# ── Private helpers ───────────────────────────────────────────────────────────


def _descend(
    heads: list[str], children: Mapping[str, list[tuple[float, str, bool]]]
) -> Iterator[str]:
    """Usable members under ``heads``, parent before child, in arc order."""
    seen: set[str] = set()
    pending = [(target, usable) for head in heads for _, target, usable in sorted(children[head])]
    pending.reverse()
    while pending:
        member, usable = pending.pop()
        if member in seen:
            continue
        seen.add(member)
        if usable:
            yield member
        below = sorted(children.get(member, []))
        pending.extend((target, flag) for _, target, flag in reversed(below))


def _item_qname(schema: str, element: ET.Element) -> str | None:
    """``eba_met:mi1`` for an element of ``…/dict/met/met.xsd`` with id ``eba_mi1``."""
    element_id = element.get("id", "")
    if "_" not in element_id or element.get("name") is None:
        return None
    return href_to_qname(f"{schema}#{element_id}")


def _hierarchy_of(element: ET.Element, schema: str) -> tuple[str, str, str] | None:
    """``(name, link role, definition part)`` of an enumeration metric's member network.

    A hierarchy role is ``…/role/dict/dom/<DOMAIN>/<HIERARCHY>`` and lives in the
    domain's ``hier-def.xml``; its name is written as the packs write it,
    ``<owner>_<DOMAIN>:<owner>_<HIERARCHY>``, the owner being the publisher of
    the metric. A metric whose ``enum:linkrole`` is the standard link role takes
    its members from the whole domain, the domain-member network of the
    domain's ``mem-def.xml``, and is named ``<owner>_<DOMAIN>:<owner>_<DOMAIN>``.
    """
    attributes = {name.rpartition("}")[2]: value for name, value in element.attrib.items()}
    role = attributes.get("linkrole")
    if role is None or "enumerationItemType" not in element.get("type", ""):
        return None
    owner = element.get("id", "").partition("_")[0]
    dictionary = schema.rpartition("/met/")[0]
    if "/dom/" in role:
        domain, _, hierarchy = role.rpartition("/dom/")[2].partition("/")
        part = f"{dictionary}/dom/{domain.lower()}/hier-def.xml"
    else:
        domain = hierarchy = attributes.get("domain", "").rpartition(":")[2]
        part = f"{dictionary}/dom/{domain.lower()}/mem-def.xml"
    return f"{owner}_{domain}:{owner}_{hierarchy}", role, part


def _dimensions(
    package: TaxonomyPackage, schema: str, notes: list[str]
) -> dict[str, DimensionInfo]:
    """Every dimension of one ``dim.xsd``, with its domain, default and typed element."""
    labels = _concept_labels(package, schema[: -len(".xsd")] + "-lab-en.xml")
    domains, defaults = _dimension_arcs(package, schema[: -len(".xsd")] + "-def.xml")
    typed_types = _typed_types(package, schema.rpartition("/dim/")[0] + "/dom/typ.xsd")
    found: dict[str, DimensionInfo] = {}
    for element in package.parse(schema).iter(f"{_XS}element"):
        qname = _item_qname(schema, element)
        if qname is None:
            continue
        element_id = element.get("id", "")
        typed_ref = element.get(f"{_XBRLDT}typedDomainRef")
        if typed_ref is not None:
            fragment = typed_ref.partition("#")[2]
            typed_element = href_to_qname(_resolve(schema, typed_ref))
            typed_type = typed_types.get(fragment)
            if typed_type is None:
                notes.append(f"typed dimension {qname}: no simple type for {typed_ref}")
            found[qname] = DimensionInfo(
                label=labels.get(element_id),
                domain=fragment,
                kind="typed",
                default=None,
                typed_element=typed_element,
                typed_type=typed_type,
            )
            continue
        found[qname] = DimensionInfo(
            label=labels.get(element_id),
            domain=domains.get(element_id),
            kind="explicit",
            default=defaults.get(element_id),
            typed_element=None,
            typed_type=None,
        )
    return found


def _dimension_arcs(package: TaxonomyPackage, part: str) -> tuple[dict[str, str], dict[str, str]]:
    """Dimension id -> domain (``eba_BA``), and dimension id -> default member QName."""
    domains: dict[str, str] = {}
    defaults: dict[str, str] = {}
    if not package.has(part):
        return domains, defaults
    for link in package.parse(part).iter(f"{_LINK}definitionLink"):
        hrefs = {
            loc.get(f"{_XLINK}label"): _resolve(part, loc.get(f"{_XLINK}href", ""))
            for loc in link.iter(f"{_LINK}loc")
        }
        for arc in link.iter(f"{_LINK}definitionArc"):
            source = hrefs.get(arc.get(f"{_XLINK}from"), "").partition("#")[2]
            target = hrefs.get(arc.get(f"{_XLINK}to"), "")
            arcrole = arc.get(f"{_XLINK}arcrole")
            if arcrole == _ARC_DIMENSION_DOMAIN:
                domains[source] = target.partition("#")[2]
            elif arcrole == _ARC_DIMENSION_DEFAULT:
                defaults[source] = href_to_qname(target)
    return domains, defaults


def _typed_types(package: TaxonomyPackage, part: str) -> dict[str, str]:
    """Typed-domain element id (``eba_ID``) -> the pack's type name (``integer``)."""
    if not package.has(part):
        return {}
    found: dict[str, str] = {}
    for element in package.parse(part).iter(f"{_XS}element"):
        kind = _TYPED_TYPES.get(element.get("type", "").rpartition(":")[2])
        if kind is not None and element.get("id"):
            found[element.get("id", "")] = kind
    return found


def _concept_labels(package: TaxonomyPackage, part: str) -> dict[str, str]:
    """Element id -> its standard label, from an XBRL 2.1 label linkbase."""
    if not package.has(part):
        return {}
    root = package.parse(part)
    locators = {
        loc.get(f"{_XLINK}label"): loc.get(f"{_XLINK}href", "").rpartition("#")[2]
        for loc in root.iter(f"{_LINK}loc")
    }
    texts = {
        label.get(f"{_XLINK}label"): label.text or ""
        for label in root.iter(f"{_LINK}label")
        if label.get(f"{_XLINK}role", "").endswith(_STANDARD_LABEL)
    }
    found: dict[str, str] = {}
    for arc in root.iter(f"{_LINK}labelArc"):
        element_id = locators.get(arc.get(f"{_XLINK}from"))
        text = texts.get(arc.get(f"{_XLINK}to"))
        if element_id and text is not None:
            found.setdefault(element_id, text)
    return found


def _resolve(part: str, href: str) -> str:
    """``href`` (relative to ``part``) as a package path, keeping its fragment."""
    location, hash_sign, fragment = href.partition("#")
    if "://" in location:
        return href
    path = posixpath.normpath(posixpath.join(posixpath.dirname(part), location))
    return f"{path}{hash_sign}{fragment}"
