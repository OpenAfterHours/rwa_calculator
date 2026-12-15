"""
Builders for the linkbase-compiler tests: a miniature publisher laid out as the EBA lays out its own.

The EBA publishes each framework as XBRL taxonomy packages and annotated
layouts that list no modules, so ``linkbase_compiler`` reads the taxonomy
alone. The real packages are the publisher's and are not redistributed; these
builders write a synthetic module of the same anatomy:

- ``build_dictionary`` — a dictionary package: ``dict/met`` (a monetary, a
  percentage and an enumeration metric, with standard labels), ``dict/dim`` (an
  explicit dimension, one with a default member and a typed one),
  ``dict/dom/typ.xsd`` and the enumeration's hierarchy, which has a heading
  member that is not usable;
- ``build_framework`` — a framework package whose entry point lists three tables:
  ``C 01.00``, closed, 2 columns x 2 rows x a fixed z of 2 sheets, with one cell
  per sheet that its hypercube rejects (greyed out); ``C 03.00``, open, with a
  typed open-row key, an open sheet axis and an enumeration column; and
  ``C 02.00``, which the entry point reuses from an earlier release's dated
  folder and which this package therefore does not hold;
- ``build_earlier_release`` — a zipped package, under a top folder of its own,
  that holds that reused ``C 02.00``;
- ``build_layout_workbook`` — the layout sheet that prints ``C 03.00``'s key code,
  which an aspect node does not carry;
- ``add_validation_files`` — the framework's validation layer, given as files
  (``eba_rule_builders`` writes them).

The two cells ``C 01.00`` greys out, on each sheet, are row 0020 x column 0020:
the percentage metric's hypercube allows only the first row's member.
"""

from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

from openpyxl import Workbook

from taxonomy_builders import definition_linkbase, labels_linkbase

if TYPE_CHECKING:
    from collections.abc import Mapping

MODULE = "DEMO_OF"
HOST = "www.example.test"
ENTRY_POINT = f"http://{HOST}/eu/fr/xbrl/crr/fws/demo/3.0/mod/demo_of.xsd"
CLOSED_TABLE = "C 01.00"
REUSED_TABLE = "C 02.00"
OPEN_TABLE = "C 03.00"
#: Where the reused table sits, as the entry point's presentation linkbase names it.
REUSED_RENDERING = f"{HOST}/eu/fr/xbrl/crr/fws/demo/2019-01-01/tab/c_02.00/c_02.00-rend.xml"
OPEN_KEY_CODE = "0005"
ENUMERATION = "eba_AS:eba_AS1"
ROLE_AS1 = "http://www.eba.europa.eu/xbrl/crr/role/dict/dom/AS/AS1"
#: The enumeration of a metric whose members are its whole domain.
DOMAIN_ENUMERATION = "eba_CU:eba_CU"
STANDARD_ROLE = "http://www.xbrl.org/2003/role/link"

_FRAMEWORK = f"{HOST}/eu/fr/xbrl/crr/fws/demo"
_DICTIONARY = "www.eba.europa.eu/eu/fr/xbrl/crr/dict"
_EBA = "http://www.eba.europa.eu/xbrl/crr/dict"
_NAMESPACES = (
    'xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:gen="http://xbrl.org/2008/generic" '
    'xmlns:table="http://xbrl.org/2014/table" xmlns:formula="http://xbrl.org/2008/formula" '
    'xmlns:xlink="http://www.w3.org/1999/xlink" '
    f'xmlns:eba_met="{_EBA}/met" xmlns:eba_dim="{_EBA}/dim" '
    f'xmlns:eba_BA="{_EBA}/dom/BA" xmlns:eba_CU="{_EBA}/dom/CU"'
)
_SCHEMA = (
    '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" '
    'xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldt="http://xbrl.org/2005/xbrldt" '
    'xmlns:enum="http://xbrl.org/2014/extensible-enumerations">{}</xs:schema>'
)
_DEFINITION = (
    '<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" '
    'xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:xbrldt="http://xbrl.org/2005/xbrldt">'
    "{}</link:linkbase>"
)
_DIM = "http://xbrl.org/int/dim/arcrole/"

#: One rendering node: ``(id, abstract, concept, {dimension: member}, children)``,
#: or ``(id, dimension)`` for an aspect node.
type Node = tuple[str, bool, str | None, dict[str, str], list[Node]] | tuple[str, str]


# ── Dictionary package ────────────────────────────────────────────────────────


def build_dictionary(root: Path) -> Path:
    """Write an extracted dictionary package under ``root`` and return it."""
    _write(
        root / "META-INF/taxonomyPackage.xml",
        '<tp:taxonomyPackage xmlns:tp="http://xbrl.org/2016/taxonomy-package">'
        "<tp:name>Demo dictionary</tp:name></tp:taxonomyPackage>",
    )
    base = root / _DICTIONARY
    _write(
        base / "met/met.xsd",
        _SCHEMA.format(
            '<xs:element name="mi1" id="eba_mi1" type="xbrli:monetaryItemType" '
            'xbrli:periodType="instant" substitutionGroup="xbrli:item"/>'
            '<xs:element name="pi3" id="eba_pi3" type="xbrli:percentItemType" '
            'xbrli:periodType="instant" substitutionGroup="xbrli:item"/>'
            '<xs:element name="ei2" id="eba_ei2" type="enum:enumerationItemType" '
            f'xbrli:periodType="instant" enum:domain="eba_AS:AS" enum:linkrole="{ROLE_AS1}" '
            'substitutionGroup="xbrli:item"/>'
            # the whole currency domain: the standard link role, not a hierarchy's
            '<xs:element name="ei4" id="eba_ei4" type="enum:enumerationItemType" '
            f'xbrli:periodType="instant" enum:domain="eba_exp:CU" enum:linkrole="{STANDARD_ROLE}" '
            'substitutionGroup="xbrli:item"/>'
        ),
    )
    _write(
        base / "met/met-lab-en.xml",
        _concept_labels("met.xsd", {"eba_mi1": "Amount", "eba_pi3": "Ratio", "eba_ei2": "Status"}),
    )
    _write(
        base / "dim/dim.xsd",
        _SCHEMA.format(
            '<xs:element name="BAS" id="eba_BAS" substitutionGroup="xbrldt:dimensionItem"/>'
            '<xs:element name="CUS" id="eba_CUS" substitutionGroup="xbrldt:dimensionItem"/>'
            '<xs:element name="INC" id="eba_INC" substitutionGroup="xbrldt:dimensionItem" '
            'xbrldt:typedDomainRef="../dom/typ.xsd#eba_ID"/>'
        ),
    )
    _write(
        base / "dim/dim-lab-en.xml",
        _concept_labels("dim.xsd", {"eba_BAS": "Base", "eba_CUS": "Currency", "eba_INC": "Id"}),
    )
    _write(
        base / "dim/dim-def.xml",
        _DEFINITION.format(
            '<link:definitionLink xlink:role="http://www.xbrl.org/2003/role/link">'
            + _locator("dim.xsd#eba_BAS", "bas")
            + _locator("dim.xsd#eba_CUS", "cus")
            + _locator("../dom/exp.xsd#eba_BA", "ba")
            + _locator("../dom/exp.xsd#eba_CU", "cu")
            + _locator("../dom/cu/mem.xsd#eba_x0", "x0")
            + _arc("dimension-domain", "bas", "ba")
            + _arc("dimension-domain", "cus", "cu")
            + _arc("dimension-default", "cus", "x0")
            + "</link:definitionLink>"
        ),
    )
    _write(
        base / "dom/cu/mem-def.xml",
        _DEFINITION.format(
            f'<link:definitionLink xlink:role="{STANDARD_ROLE}">'
            + _locator("../exp.xsd#eba_CU", "cu")
            + "".join(_locator(f"mem.xsd#eba_{code}", code) for code in ("x0", "EUR", "GBP"))
            + _arc("domain-member", "cu", "x0", order=1)
            + _arc("domain-member", "cu", "EUR", order=2)
            + _arc("domain-member", "cu", "GBP", order=3)
            + "</link:definitionLink>"
        ),
    )
    _write(
        base / "dom/typ.xsd",
        _SCHEMA.format('<xs:element name="ID" id="eba_ID" type="xs:integer"/>'),
    )
    _write(
        base / "dom/as/hier-def.xml",
        _DEFINITION.format(
            f'<link:definitionLink xlink:role="{ROLE_AS1}">'
            + _locator("../exp.xsd#eba_AS", "as")
            + "".join(_locator(f"mem.xsd#eba_{code}", code) for code in ("x1", "x2", "x3"))
            # x2 is a heading: listed, but not a value a filer may report
            + _arc("domain-member", "as", "x1", order=1)
            + _arc("domain-member", "as", "x2", order=2, usable=False)
            + _arc("domain-member", "x2", "x3", order=1)
            + "</link:definitionLink>"
        ),
    )
    return root


# ── Framework packages ────────────────────────────────────────────────────────


def build_framework(root: Path) -> Path:
    """Write an extracted framework package under ``root`` and return it."""
    _write(
        root / "META-INF/taxonomyPackage.xml",
        '<tp:taxonomyPackage xmlns:tp="http://xbrl.org/2016/taxonomy-package"><tp:entryPoints>'
        f'<tp:entryPoint><tp:name>{MODULE}</tp:name><tp:entryPointDocument href="{ENTRY_POINT}"/>'
        "</tp:entryPoint></tp:entryPoints></tp:taxonomyPackage>",
    )
    base = root / _FRAMEWORK / "3.0"
    _write(base / "mod/demo_of.xsd", _SCHEMA.format(""))
    renderings = {
        CLOSED_TABLE: "../tab/c_01.00/c_01.00-rend.xml",
        REUSED_TABLE: "../../2019-01-01/tab/c_02.00/c_02.00-rend.xml",
        OPEN_TABLE: "../tab/c_03.00/c_03.00-rend.xml",
    }
    arcs = ""
    for number, (table, href) in enumerate(renderings.items()):
        code = table.replace(" ", "_")
        arcs += (
            f'<link:loc xlink:href="../tab/tab.xsd#eba_tg{code}" xlink:label="g{number}"/>'
            f'<link:loc xlink:href="{href}#eba_t{code}" xlink:label="t{number}"/>'
            f'<gen:arc xlink:from="g{number}" xlink:to="t{number}"/>'
        )
    _write(base / "mod/demo_of-pre.xml", _linkbase(f"<gen:link>{arcs}</gen:link>"))
    _closed_table(base / "tab/c_01.00")
    _open_table(base / "tab/c_03.00")
    return root


def add_validation_files(root: Path, files: Mapping[str, bytes]) -> None:
    """Add validation files to the framework package at ``root``.

    ``files`` maps a path inside the framework's own folder (``val/vr-x.xml``,
    ``set/demo_of-val-severity.xml``) to its content.
    """
    for name, content in files.items():
        path = root / _FRAMEWORK / "3.0" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def build_earlier_release(archive: Path) -> Path:
    """Zip a package of an earlier release, holding the reused ``C 02.00``.

    The members sit under a top folder of the release's own, as publishers ship
    them, so the reused table is found by its published path and not by its
    path inside either package.
    """
    with tempfile.TemporaryDirectory(prefix="eba-earlier-") as scratch:
        return _zip_earlier_release(Path(scratch), archive)


def build_layout_workbook(path: Path) -> Path:
    """The layout sheet of ``C 03.00``: its key's code above the key's placeholder."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = f"{OPEN_TABLE}(0001)"
    sheet.append([f"{OPEN_TABLE} - Open table"])
    sheet.append([None, "Id", "Status", "Amount"])
    sheet.append([None, OPEN_KEY_CODE, "0010", "0020"])
    sheet.append(["Rows", "<Id>", None, None])
    unrelated = workbook.create_sheet(CLOSED_TABLE)
    unrelated.append([None, "Amount", "Ratio"])
    unrelated.append([None, "0010", "0020"])
    workbook.save(path)
    return path


# ── Private helpers: the tables ───────────────────────────────────────────────


def _zip_earlier_release(staging: Path, archive: Path) -> Path:
    folder = staging / REUSED_RENDERING.rpartition("/")[0]
    _write(
        folder / "c_02.00-rend.xml",
        _rendering(
            REUSED_TABLE,
            x=[("c2", False, "eba_met:mi1", {}, [])],
            y=[("r2", False, None, {"eba_dim:BAS": "eba_BA:x1"}, [])],
        ),
    )
    _table_labels(folder, "c_02.00", REUSED_TABLE, {"c2": "0010", "r2": "0010"}, {})
    _write(
        folder / "c_02.00-def.xml",
        definition_linkbase([("eba_mi1", [("eba_BAS", "eba_BA", "ba", ["x1"])], [])]),
    )
    with zipfile.ZipFile(archive, "w") as bundle:
        for path in sorted(staging.rglob("*")):
            if path.is_file():
                bundle.write(path, f"demo-2019/{path.relative_to(staging).as_posix()}")
    return archive


def _closed_table(folder: Path) -> None:
    _write(
        folder / "c_01.00-rend.xml",
        _rendering(
            CLOSED_TABLE,
            x=[
                (
                    "x.root",
                    True,
                    None,
                    {},
                    # given out of document order: the arcs' ``order`` decides
                    [("c20", False, "eba_met:pi3", {}, []), ("c10", False, "eba_met:mi1", {}, [])],
                )
            ],
            y=[
                (
                    "y.root",
                    True,
                    None,
                    {"eba_dim:BAS": "eba_BA:x1"},
                    [
                        ("r10", False, None, {}, []),
                        ("r20", False, None, {"eba_dim:BAS": "eba_BA:x2"}, []),
                    ],
                )
            ],
            z=[
                (
                    "z.root",
                    True,
                    None,
                    {},
                    [
                        # the default member, stated: an instance never reports it
                        ("s1", False, None, {"eba_dim:CUS": "eba_CU:x0"}, []),
                        ("s2", False, None, {"eba_dim:CUS": "eba_CU:EUR"}, []),
                    ],
                )
            ],
            orders={"c20": 2, "c10": 1},
        ),
    )
    _table_labels(
        folder,
        "c_01.00",
        CLOSED_TABLE,
        {"c10": "0010", "c20": "0020", "r10": "0010", "r20": "0020", "s1": "0001", "s2": "0002"},
        {"c10": "Amount", "c20": "Ratio", "r10": "First", "r20": "Second", "s2": "Euro"},
    )
    currency = ("eba_CUS", "eba_CU", "cu", ["x0", "EUR"])
    _write(
        folder / "c_01.00-def.xml",
        definition_linkbase(
            [
                ("eba_mi1", [("eba_BAS", "eba_BA", "ba", ["x1", "x2"])], [currency]),
                ("eba_pi3", [("eba_BAS", "eba_BA", "ba", ["x1"])], [currency]),
            ]
        ),
    )


def _open_table(folder: Path) -> None:
    _write(
        folder / "c_03.00-rend.xml",
        _rendering(
            OPEN_TABLE,
            x=[
                (
                    "x.root",
                    True,
                    None,
                    {"eba_dim:BAS": "eba_BA:x1"},
                    [("c10", False, "eba_met:ei2", {}, []), ("c20", False, "eba_met:mi1", {}, [])],
                )
            ],
            y=[("y.key", "eba_dim:INC")],
            z=[("z.key", "eba_dim:CUS")],
        ),
    )
    _table_labels(
        folder,
        "c_03.00",
        OPEN_TABLE,
        {"c10": "0010", "c20": "0020"},
        {"c10": "Status", "c20": "Amount", "y.key": "Id", "z.key": "Currency"},
    )
    _write(
        folder / "c_03.00-def.xml",
        definition_linkbase(
            [
                (
                    metric,
                    [("eba_BAS", "eba_BA", "ba", ["x1"]), ("eba_INC", None, None, [])],
                    [("eba_CUS", "eba_CU", "cu", ["EUR", "GBP"])],
                )
                for metric in ("eba_ei2", "eba_mi1")
            ]
        ),
    )


def _table_labels(
    folder: Path, stem: str, table: str, codes: dict[str, str], labels: dict[str, str]
) -> None:
    """A table's ``-lab-codes.xml`` (rc-codes, filing indicator) and ``-lab-en.xml``."""
    table_id = f"eba_t{table.replace(' ', '_')}"
    rendering = f"{stem}-rend.xml"
    _write(
        folder / f"{stem}-lab-codes.xml",
        labels_linkbase(
            rendering,
            [
                (table_id, "rc-code", table),
                (table_id, "filing-indicator-code", table.replace(" ", "_")),
                *((f"eba_{node}", "rc-code", code) for node, code in codes.items()),
            ],
        ),
    )
    _write(
        folder / f"{stem}-lab-en.xml",
        labels_linkbase(
            rendering,
            [
                (table_id, "verboseLabel", f"{table} Demo table {table}"),
                *((f"eba_{node}", "label", text) for node, text in labels.items()),
            ],
        ),
    )


def _rendering(
    table: str,
    *,
    x: list[Node],
    y: list[Node] | None = None,
    z: list[Node] | None = None,
    orders: dict[str, int] | None = None,
) -> str:
    """A table rendering: one breakdown per axis given, each a tree of nodes."""
    table_id = f"eba_t{table.replace(' ', '_')}"
    body = f'<table:table id="{table_id}" xlink:label="{table_id}"/>'
    for axis, trees in (("x", x), ("y", y), ("z", z)):
        if trees is None:
            continue
        breakdown = f"eba_{axis}"
        body += (
            f'<table:breakdown id="{breakdown}" xlink:label="{breakdown}"/>'
            f'<table:tableBreakdownArc xlink:from="{table_id}" xlink:to="{breakdown}" '
            f'axis="{axis}" order="1"/>'
        )
        for tree in trees:
            body += _node(tree, breakdown, "breakdownTreeArc", 0, orders or {})
    return _linkbase(f"<gen:link>{body}</gen:link>")


def _node(node: Node, parent: str, arc: str, order: int, orders: dict[str, int]) -> str:
    """One node, the arc from its parent, and its subtree."""
    label = f"eba_{node[0]}"
    position = orders.get(node[0], order)
    link = f'<table:{arc} xlink:from="{parent}" xlink:to="{label}" order="{position}"/>'
    if len(node) == 2:
        dimension = node[1]
        return (
            f'<table:aspectNode id="{label}" xlink:label="{label}">'
            f"<table:dimensionAspect>{dimension}</table:dimensionAspect></table:aspectNode>" + link
        )
    _, abstract, concept, members, children = node
    rules = (
        f"<formula:concept><formula:qname>{concept}</formula:qname></formula:concept>"
        if concept
        else ""
    )
    rules += "".join(
        f'<formula:explicitDimension dimension="{dimension}"><formula:member>'
        f"<formula:qname>{member}</formula:qname></formula:member></formula:explicitDimension>"
        for dimension, member in members.items()
    )
    flag = ' abstract="true"' if abstract else ""
    text = f'<table:ruleNode id="{label}" xlink:label="{label}"{flag}>{rules}</table:ruleNode>'
    text += link
    for number, child in enumerate(children, 1):
        text += _node(child, label, "definitionNodeSubtreeArc", number, orders)
    return text


# ── Private helpers: XML ──────────────────────────────────────────────────────


def _concept_labels(schema: str, labels: dict[str, str]) -> str:
    """An XBRL 2.1 label linkbase of standard labels."""
    body = ""
    for number, (element_id, text) in enumerate(labels.items()):
        body += (
            f'<link:loc xlink:href="{schema}#{element_id}" xlink:label="l{number}"/>'
            f'<link:label xlink:label="t{number}" '
            f'xlink:role="http://www.xbrl.org/2003/role/label">{text}</link:label>'
            f'<link:labelArc xlink:from="l{number}" xlink:to="t{number}"/>'
        )
    return (
        '<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" '
        'xmlns:xlink="http://www.w3.org/1999/xlink">'
        f"<link:labelLink>{body}</link:labelLink></link:linkbase>"
    )


def _locator(href: str, label: str) -> str:
    return f'<link:loc xlink:href="{href}" xlink:label="{label}"/>'


def _arc(arcrole: str, source: str, target: str, *, order: int = 1, usable: bool = True) -> str:
    flag = "" if usable else ' xbrldt:usable="false"'
    return (
        f'<link:definitionArc xlink:arcrole="{_DIM}{arcrole}" xlink:from="{source}" '
        f'xlink:to="{target}" order="{order}"{flag}/>'
    )


def _linkbase(body: str) -> str:
    return f"<link:linkbase {_NAMESPACES}>{body}</link:linkbase>"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
