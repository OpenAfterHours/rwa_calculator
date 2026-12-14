"""
Rendering-linkbase reader — a table's layout from the XBRL Table Linkbase alone.

Pipeline position:
    taxonomy package -> _linkbase.read_module -> ModuleTable
        -> read_rendered_table(package, module_table) -> RenderedTable
        -> linkbase_compiler.compile_pack_from_taxonomy

Key responsibilities:
- Walk every breakdown of a table (``x`` columns, ``y`` rows, ``z`` sheets) in
  the linkbase's own order: breakdown-tree arcs, then definition-node-subtree
  arcs by their ``order``, parent first.
- Carry each rule node's aspect rules down its subtree. The concept (metric) and
  the explicit-dimension members a node states hold for every node beneath it,
  and a node's own rule replaces an ancestor's rule for the same aspect.
- Report each non-abstract rule node as an ORDINATE: its rc-code, its label and
  the metric and members in force there. An abstract node is a heading: it
  constrains, and is never a row, a column or a sheet itself.
- Report each aspect node as an OPEN dimension: one the filer supplies the
  member of — a typed key of an open-row table, or an open sheet axis.
- Record what the reader does not model (an element it does not know, a
  non-abstract node with no rc-code, a prefix bound to an unexpected namespace)
  as a note on the table instead of raising: one odd table must not hide the
  hundred others.

The EBA publishes its tables this way and in no workbook a compiler can read
(its annotated layouts carry no Table of Contents of modules), so for an EBA
framework the rendering linkbase IS the layout. It holds every rc-code but one
kind: an aspect node has none, so the code of an open-row table's key column is
supplied from elsewhere (``linkbase_compiler.read_key_codes``).

References:
- XBRL Table Linkbase 1.0: breakdowns, rule nodes (``abstract``, aspect rules),
  aspect nodes, ``table-breakdown`` / ``breakdown-tree`` /
  ``definition-node-subtree`` arcs
- XBRL Formula 1.0 aspect rules: ``formula:concept``, ``formula:explicitDimension``
- Eurofiling architecture: the ``rc-code`` label role
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from rwa_filer.taxonomy._linkbase import node_labels

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_filer.taxonomy._linkbase import ModuleTable, TaxonomyPackage

#: XBRL Table Linkbase, Formula and generic-link namespaces, as ElementTree tags.
_TABLE: Final = "{http://xbrl.org/2014/table}"
_FORMULA: Final = "{http://xbrl.org/2008/formula}"
_XLINK: Final = "{http://www.w3.org/1999/xlink}"

#: The table axes, in the order a table is read.
AXIS_X: Final = "x"
AXIS_Y: Final = "y"
AXIS_Z: Final = "z"
_AXES: Final = (AXIS_X, AXIS_Y, AXIS_Z)

#: Label roles, matched on their final path segment.
_RC_CODE: Final = "/rc-code"
_LABEL: Final = "/label"
_VERBOSE_LABEL: Final = "/verboseLabel"
_RENDERING_SUFFIX: Final = "-rend.xml"

#: The Table Linkbase elements the reader knows. Any other in a rendering is
#: recorded as not read. An aspect node's filter (``aspectNodeFilterArc``) is
#: known and deliberately not read: the members an open axis offers are the
#: hypercubes' to say (``linkbase_compiler``), not the rendering's.
_KNOWN: Final = frozenset(
    f"{_TABLE}{name}"
    for name in (
        "table",
        "breakdown",
        "tableBreakdownArc",
        "breakdownTreeArc",
        "definitionNodeSubtreeArc",
        "aspectNodeFilterArc",
        "ruleNode",
        "aspectNode",
        "dimensionAspect",
    )
)


# ── Records ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Ordinate:
    """A non-abstract rule node: one row, column or sheet of the table.

    ``members`` is every explicit dimension the node and its ancestors fix;
    ``metric`` the concept in force there, if any node on the path states one.
    ``position`` is the ordinate's place in its breakdown, from 0.
    """

    code: str | None
    label: str
    metric: str | None
    members: Mapping[str, str]
    position: int


@dataclass(frozen=True)
class OpenAspect:
    """An aspect node: a dimension whose member the filer supplies."""

    dimension: str
    label: str
    node: str


@dataclass(frozen=True)
class Breakdown:
    """One breakdown of a table on one axis, in document order."""

    axis: str
    ordinates: tuple[Ordinate, ...]
    open_aspects: tuple[OpenAspect, ...]


@dataclass(frozen=True)
class RenderedTable:
    """A table as its rendering linkbase lays it out.

    ``breakdowns`` are in the table's own ``order`` within each axis. ``notes``
    are the conditions the reader recorded, each a sentence about this table.
    """

    code: str
    title: str
    breakdowns: tuple[Breakdown, ...]
    namespaces: Mapping[str, str] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def on(self, axis: str) -> tuple[Breakdown, ...]:
        """The table's breakdowns on ``axis``, in order."""
        return tuple(item for item in self.breakdowns if item.axis == axis)


# ── Public entry point ────────────────────────────────────────────────────────


def read_rendered_table(package: TaxonomyPackage, module_table: ModuleTable) -> RenderedTable:
    """Read one table's breakdowns, ordinates and open aspects from its rendering.

    Args:
        package: The taxonomy package that holds the table.
        module_table: The table, as ``_linkbase.read_module`` lists it.

    Returns:
        The table's layout. Codes and labels come from the rendering's
        ``-lab-codes.xml`` and ``-lab-en.xml``; a node without one has ``None``
        (code) or ``""`` (label).

    Raises:
        ValueError: the rendering is not well-formed XML.
    """
    rendering = module_table.rendering
    content = package.read(rendering)
    with package.well_formed(rendering):
        root = ET.fromstring(content)
        namespaces = _declared_namespaces(content)
    stem = rendering[: -len(_RENDERING_SUFFIX)]
    codes = node_labels(package, f"{stem}-lab-codes.xml", _RC_CODE)
    labels = node_labels(package, f"{stem}-lab-en.xml", _LABEL)
    verbose = node_labels(package, f"{stem}-lab-en.xml", _VERBOSE_LABEL)
    notes: list[str] = []
    walker = _Walker(root, codes, labels, notes)
    table_label = next(
        (n.get(f"{_XLINK}label") for n in root.iter(f"{_TABLE}table")), module_table.table_id
    )
    breakdowns = [
        walker.breakdown(axis, target)
        for axis, target in _breakdowns_of(root, table_label or "")
        if axis in _AXES
    ]
    unknown = sorted(
        {e.tag for e in root.iter() if e.tag.startswith(_TABLE) and e.tag not in _KNOWN}
    )
    notes.extend(f"table linkbase element {tag} is not read" for tag in unknown)
    title = verbose.get(module_table.table_id) or labels.get(module_table.table_id) or ""
    return RenderedTable(
        code=module_table.code,
        title=_strip_code(title, module_table.code),
        breakdowns=tuple(sorted(breakdowns, key=lambda item: _AXES.index(item.axis))),
        namespaces=namespaces,
        notes=tuple(notes),
    )


# ── Private helpers ───────────────────────────────────────────────────────────


@dataclass
class _Walker:
    """Walks breakdown trees, carrying aspect rules down each subtree."""

    root: ET.Element
    codes: Mapping[str, str]
    labels: Mapping[str, str]
    notes: list[str]

    def __post_init__(self) -> None:
        self.nodes: dict[str, ET.Element] = {
            node.get(f"{_XLINK}label", ""): node
            for node in self.root.iter()
            if node.tag in (f"{_TABLE}ruleNode", f"{_TABLE}aspectNode")
        }
        self.children: dict[str, list[tuple[float, str]]] = {}
        for tag in ("breakdownTreeArc", "definitionNodeSubtreeArc"):
            for arc in self.root.iter(f"{_TABLE}{tag}"):
                self.children.setdefault(arc.get(f"{_XLINK}from", ""), []).append(
                    (float(arc.get("order", "0")), arc.get(f"{_XLINK}to", ""))
                )

    def breakdown(self, axis: str, label: str) -> Breakdown:
        """The ordinates and open aspects under one breakdown resource."""
        ordinates: list[Ordinate] = []
        aspects: list[OpenAspect] = []
        for child in self._ordered(label):
            self._walk(child, None, {}, ordinates, aspects)
        return Breakdown(axis, tuple(ordinates), tuple(aspects))

    def _ordered(self, label: str) -> list[str]:
        return [target for _order, target in sorted(self.children.get(label, []))]

    def _walk(
        self,
        label: str,
        metric: str | None,
        members: Mapping[str, str],
        ordinates: list[Ordinate],
        aspects: list[OpenAspect],
    ) -> None:
        node = self.nodes.get(label)
        if node is None:
            self.notes.append(f"breakdown arc to {label!r}, which is no rule or aspect node")
            return
        node_id = node.get("id", label)
        if node.tag == f"{_TABLE}aspectNode":
            dimension = (node.findtext(f"{_TABLE}dimensionAspect") or "").strip()
            if not dimension:
                self.notes.append(f"aspect node {node_id} names no dimension; ignored")
            else:
                aspects.append(OpenAspect(dimension, self.labels.get(node_id, ""), node_id))
            return
        metric, members = self._apply(node, node_id, metric, members)
        if node.get("abstract") != "true":
            code = self.codes.get(node_id)
            if code is None:
                self.notes.append(f"rule node {node_id} is not abstract but has no rc-code")
            ordinates.append(
                Ordinate(code, self.labels.get(node_id, ""), metric, members, len(ordinates))
            )
        for child in self._ordered(label):
            self._walk(child, metric, members, ordinates, aspects)

    def _apply(
        self, node: ET.Element, node_id: str, metric: str | None, members: Mapping[str, str]
    ) -> tuple[str | None, dict[str, str]]:
        """The metric and members in force below ``node``: its own rules over the inherited."""
        merged = dict(members)
        for rule in node:
            if rule.tag == f"{_FORMULA}concept":
                metric = (rule.findtext(f"{_FORMULA}qname") or "").strip() or metric
            elif rule.tag == f"{_FORMULA}explicitDimension":
                member = (rule.findtext(f"{_FORMULA}member/{_FORMULA}qname") or "").strip()
                dimension = rule.get("dimension", "")
                if dimension and member:
                    merged[dimension] = member
                else:
                    self.notes.append(f"rule node {node_id}: explicit dimension rule not read")
            else:
                self.notes.append(f"rule node {node_id}: aspect rule {rule.tag} is not read")
        return metric, merged


def _breakdowns_of(root: ET.Element, table_label: str) -> list[tuple[str, str]]:
    """``(axis, breakdown label)`` of the table's breakdowns, by axis then ``order``."""
    found = [
        (arc.get("axis", ""), float(arc.get("order", "0")), arc.get(f"{_XLINK}to", ""))
        for arc in root.iter(f"{_TABLE}tableBreakdownArc")
        if arc.get(f"{_XLINK}from") == table_label
    ]
    return [(axis, label) for axis, _order, label in sorted(found)]


def _declared_namespaces(content: bytes) -> dict[str, str]:
    """Every ``prefix -> namespace`` the document declares (the QNames' bindings)."""
    declared: dict[str, str] = {}
    for _event, (prefix, uri) in ET.iterparse(io.BytesIO(content), events=("start-ns",)):
        declared.setdefault(prefix, uri)
    return declared


def _strip_code(title: str, code: str) -> str:
    """A table's title without the leading rc-code the EBA prefixes it with."""
    stripped = title.strip()
    if stripped.startswith(code):
        stripped = stripped[len(code) :].strip()
    return stripped
