"""
The EBA's validation layer in miniature — one assertion file, in the published shape.

The EBA publishes each validation rule as an XBRL formula file
(``val/vr-<rule>.xml``): one assertion, its fact variables, and the filters hung
off each. The real files run to hundreds of arcs; these builders write the same
elements, namespaces and arc roles for a rule small enough to read in a test.

It is test data, not a statement about any real rule. Each builder returns the
XML of one resource together with the arcs that attach it, so a test composes a
file by listing what the rule has:

    assertion(
        "v0001_m",
        "iaf:numeric-equal($a, $b)",
        variable("a", concept("mi1"), explicit("BAS", "tst_BA:x1")),
        variable("b", concept("mi1"), explicit("BAS", "tst_BA:x2")),
    )

``write_rule_workbook`` writes the other half of a rule — its row of the EBA's
validation-rule workbook — laid out by position as the published sheet is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import count
from typing import TYPE_CHECKING, Any

from openpyxl import Workbook

from rwa_filer.rules import importer

if TYPE_CHECKING:
    from pathlib import Path

_ARCROLE = "http://xbrl.org/arcrole/2008"
_NAMESPACES = (
    'xmlns:link="http://www.xbrl.org/2003/linkbase" '
    'xmlns:xlink="http://www.w3.org/1999/xlink" '
    'xmlns:generic="http://xbrl.org/2008/generic" '
    'xmlns:va="http://xbrl.org/2008/assertion/value" '
    'xmlns:ea="http://xbrl.org/2008/assertion/existence" '
    'xmlns:variable="http://xbrl.org/2008/variable" '
    'xmlns:cf="http://xbrl.org/2008/filter/concept" '
    'xmlns:df="http://xbrl.org/2008/filter/dimension" '
    'xmlns:bf="http://xbrl.org/2008/filter/boolean" '
    'xmlns:gf="http://xbrl.org/2008/filter/general" '
    'xmlns:mf="http://xbrl.org/2008/filter/match" '
    'xmlns:asf="http://xbrl.org/2010/filter/aspect-cover" '
    'xmlns:tf="http://xbrl.org/2008/filter/tuple"'
)
_LABELS = count(1)


@dataclass(frozen=True)
class FilterXml:
    """One filter resource: its label, its XML, and how its arc is flagged."""

    label: str
    xml: str
    complement: bool = False
    cover: bool = True
    nested: tuple[FilterXml, ...] = field(default=())


def concept(metric: str) -> FilterXml:
    """A concept filter: the fact is of ``metric``."""
    label = _label("concept")
    return FilterXml(
        label,
        f'<cf:conceptName xlink:type="resource" xlink:label="{label}">'
        f"<cf:concept><cf:qname>{metric}</cf:qname></cf:concept></cf:conceptName>",
    )


def explicit(dimension: str, *members: str, complement: bool = False) -> FilterXml:
    """An explicit-dimension filter; with no member, "the fact has the dimension"."""
    label = _label("explicit")
    listed = "".join(f"<df:member><df:qname>{m}</df:qname></df:member>" for m in members)
    return FilterXml(
        label,
        f'<df:explicitDimension xlink:type="resource" xlink:label="{label}">'
        f"<df:dimension><df:qname>{dimension}</df:qname></df:dimension>{listed}"
        "</df:explicitDimension>",
        complement=complement,
    )


def typed(dimension: str, *, complement: bool = False) -> FilterXml:
    """A typed-dimension filter: the fact has the dimension, whatever its value."""
    label = _label("typed")
    return FilterXml(
        label,
        f'<df:typedDimension xlink:type="resource" xlink:label="{label}">'
        f"<df:dimension><df:qname>{dimension}</df:qname></df:dimension></df:typedDimension>",
        complement=complement,
    )


def value_test(test: str, *, complement: bool = False) -> FilterXml:
    """A general filter on the fact itself: ``data(.) lt 1``."""
    label = _label("general")
    return FilterXml(
        label,
        f'<gf:general xlink:type="resource" xlink:label="{label}" test="{test}"/>',
        complement=complement,
    )


def match(variable_name: str, dimension: str, *, complement: bool = False) -> FilterXml:
    """A match filter: the fact's member of ``dimension`` is that of ``variable_name``'s fact."""
    label = _label("match")
    return FilterXml(
        label,
        f'<mf:matchDimension xlink:type="resource" xlink:label="{label}" '
        f'variable="{variable_name}" dimension="{dimension}" matchAny="true"/>',
        complement=complement,
    )


def cover(aspect: str = "unit") -> FilterXml:
    """An aspect-cover filter: the variable takes every value of ``aspect``."""
    label = _label("cover")
    return FilterXml(
        label,
        f'<asf:aspectCover xlink:type="resource" xlink:label="{label}">'
        f"<asf:aspect>{aspect}</asf:aspect></asf:aspectCover>",
    )


def either(*alternatives: FilterXml) -> FilterXml:
    """An ``or`` filter over ``alternatives``."""
    return _boolean("orFilter", alternatives)


def every(*parts: FilterXml) -> FilterXml:
    """An ``and`` filter over ``parts``."""
    return _boolean("andFilter", parts)


def unknown(element: str = "tf:parentFilter", **attributes: str) -> FilterXml:
    """A filter of a kind the reader keeps by name only."""
    label = _label("other")
    stated = "".join(f' {key}="{value}"' for key, value in attributes.items())
    return FilterXml(label, f'<{element} xlink:type="resource" xlink:label="{label}"{stated}/>')


def variable(
    name: str, *filters: FilterXml, sequence: bool = False, fallback: str | None = None
) -> str:
    """A fact variable of the rule, with its own filters."""
    stated = f' fallbackValue="{fallback}"' if fallback is not None else ""
    return (
        f'<variable:factVariable xlink:type="resource" xlink:label="{name}" '
        f'bindAsSequence="{str(sequence).lower()}"{stated}/>'
        f'<variable:variableArc xlink:type="arc" xlink:arcrole="{_ARCROLE}/variable-set" '
        f'xlink:from="rule" xlink:to="{name}" name="{name}"/>'
        + "".join(_attached(one, source=name, arc="variableFilterArc") for one in filters)
    )


def group(*filters: FilterXml) -> str:
    """Filters every variable of the rule is read through."""
    return "".join(_attached(one, source="rule", arc="variableSetFilterArc") for one in filters)


def pivot() -> str:
    """The Eurofiling pivot variable: the rule is run once on a return with none of its cells."""
    return (
        '<variable:generalVariable xlink:type="resource" xlink:label="pivot" select="1"/>'
        f'<variable:variableArc xlink:type="arc" xlink:arcrole="{_ARCROLE}/variable-set" '
        'xlink:from="rule" xlink:to="pivot" name="pvar:_pivot"/>'
    )


def assertion(rule_id: str, test: str | None, *parts: str) -> bytes:
    """One assertion file; ``test=None`` writes an existence assertion."""
    element = (
        f'<ea:existenceAssertion xlink:type="resource" xlink:label="rule" id="eba_{rule_id}"/>'
        if test is None
        else f'<va:valueAssertion xlink:type="resource" xlink:label="rule" id="eba_{rule_id}" '
        f'test="{_escaped(test)}"/>'
    )
    return _linkbase(element + "".join(parts))


def preconditions(gates: dict[str, str]) -> bytes:
    """A module's filing-indicator precondition linkbase: rule code -> its test."""
    body = ""
    for number, (rule_id, test) in enumerate(gates.items()):
        body += (
            f'<variable:precondition xlink:type="resource" xlink:label="prec{number}" '
            f'test="{_escaped(test)}"/>'
            f'<link:loc xlink:type="locator" xlink:href="vr-{rule_id}.xml#eba_{rule_id}" '
            f'xlink:label="loc{number}"/>'
            f'<generic:arc xlink:type="arc" xlink:arcrole="{_ARCROLE}/variable-set-precondition" '
            f'xlink:from="loc{number}" xlink:to="prec{number}"/>'
        )
    return _linkbase(body)


def severities(levels: dict[str, str]) -> bytes:
    """A module's assertion-severity linkbase: rule code -> ``error`` or ``warning``."""
    body = ""
    for number, (rule_id, level) in enumerate(levels.items()):
        body += (
            f'<link:loc xlink:type="locator" xlink:href="../val/vr-{rule_id}.xml#eba_{rule_id}" '
            f'xlink:label="rule{number}"/>'
            '<link:loc xlink:type="locator" '
            f'xlink:href="http://www.xbrl.org/2016/severities.xml#{level}" '
            f'xlink:label="level{number}"/>'
            '<generic:arc xlink:type="arc" '
            'xlink:arcrole="http://xbrl.org/arcrole/2016/assertion-unsatisfied-severity" '
            f'xlink:from="rule{number}" xlink:to="level{number}"/>'
        )
    return _linkbase(body)


def validation_schema(*rule_ids: str) -> bytes:
    """A module's validation schema: it links each rule's assertion, label and message files."""
    links = "".join(
        f'<link:linkbaseRef xlink:type="simple" xlink:href="vr-{rule_id}{suffix}.xml"/>'
        for rule_id in rule_ids
        for suffix in ("", "-lab-en", "-err-en")
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" '
        'xmlns:link="http://www.xbrl.org/2003/linkbase" '
        'xmlns:xlink="http://www.w3.org/1999/xlink"><xs:annotation><xs:appinfo>'
        f"{links}</xs:appinfo></xs:annotation></xs:schema>"
    ).encode()


def workbook_row(rule_id: str, formula: str, **cells: Any) -> list[Any]:
    """One row of the EBA rule sheet, addressed by the importer's own column positions.

    ``tables`` takes a tuple of table codes; ``deactivated`` / ``reactivated``
    a date; the rest text, as the sheet holds it.
    """
    row: list[Any] = [None] * importer.EBA_WIDTH
    row[importer.EBA_COL_ID] = rule_id
    row[importer.EBA_COL_FORMULA] = formula
    row[importer.EBA_COL_TYPE] = cells.pop("kind", "Manual")
    row[importer.EBA_COL_SEVERITY] = cells.pop("severity", "Error")
    for position, table in zip(importer.EBA_COL_TABLES, cells.pop("tables", ()), strict=False):
        row[position] = table
    positions = {
        "deactivated": importer.EBA_COL_DEACTIVATED,
        "reactivated": importer.EBA_COL_REACTIVATED,
        "deleted": importer.EBA_COL_DELETED,
        "not_in_xbrl": importer.EBA_COL_NOT_IN_XBRL,
        "rows": importer.EBA_COL_ROWS,
        "columns": importer.EBA_COL_COLUMNS,
        "sheets": importer.EBA_COL_SHEETS,
        "narrative": importer.EBA_COL_NARRATIVE,
    }
    for name, value in cells.items():
        row[positions[name]] = value
    return row


def write_rule_workbook(path: Path, rows: list[list[Any]], *, sheet: str | None = None) -> Path:
    """The EBA's validation-rule workbook: one sheet for the release, a header and ``rows``."""
    book = Workbook()
    page = book.active
    page.title = sheet or importer.EBA_SHEET
    page.append([f"column {number}" for number in range(importer.EBA_WIDTH)])
    for row in rows:
        page.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return path


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _boolean(element: str, children: tuple[FilterXml, ...]) -> FilterXml:
    label = _label(element)
    return FilterXml(
        label,
        f'<bf:{element} xlink:type="resource" xlink:label="{label}"/>',
        nested=children,
    )


def _attached(one: FilterXml, *, source: str, arc: str) -> str:
    """A filter, the arc that hangs it off ``source``, and whatever hangs off it in turn."""
    role = {
        "variableFilterArc": "variable-filter",
        "variableSetFilterArc": "variable-set-filter",
        "booleanFilterArc": "boolean-filter",
    }[arc]
    flags = f'complement="{str(one.complement).lower()}"'
    if arc != "variableSetFilterArc":
        flags += f' cover="{str(one.cover).lower()}"'
    prefix = "bf" if arc == "booleanFilterArc" else "variable"
    return (
        one.xml
        + f'<{prefix}:{arc} xlink:type="arc" xlink:arcrole="{_ARCROLE}/{role}" '
        + f'xlink:from="{source}" xlink:to="{one.label}" {flags}/>'
        + "".join(
            _attached(child, source=one.label, arc="booleanFilterArc") for child in one.nested
        )
    )


def _linkbase(body: str) -> bytes:
    return (
        f'<?xml version="1.0" encoding="utf-8"?><link:linkbase {_NAMESPACES}>'
        '<generic:link xlink:type="extended" xlink:role="http://www.xbrl.org/2003/role/link">'
        f"{body}</generic:link></link:linkbase>"
    ).encode()


def _label(kind: str) -> str:
    return f"{kind}_{next(_LABELS)}"


def _escaped(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
