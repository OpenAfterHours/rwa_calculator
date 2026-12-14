"""
Linkbase compiler — a pack from the XBRL taxonomy alone, with no annotated workbook.

Pipeline position:
    framework taxonomy package (mod/, tab/)  +  dictionary taxonomy package (dict/)
        ->  compile_pack_from_taxonomy(..., module="COREP_OF_IND")
        ->  compiled pack (format 1, the same dict ``compiler.compile_pack`` returns)
        ->  pack.write_pack

Key responsibilities:
- Lay each table of one entry point out from its RENDERING linkbase
  (``_rendering``): the x breakdown's ordinates are the columns, the y
  breakdown's the rows (or, where y is an aspect node, the open-row keys), and
  each z breakdown a fixed list of sheets or an open sheet axis.
- Give each cell the data point its ordinates' aspect rules make: the metric,
  and the union of the column's, row's and sheet's members, less any member
  that is its dimension's default (an instance never reports one).
- Take REPORTABILITY from the table's definition-linkbase hypercubes, as the
  workbook compiler does (``_linkbase.accepts``): a cell is emitted when a
  closed hypercube accepts its data point. A cell of the grid they reject is a
  cell the publisher greys out, and is counted, not emitted.
- Take metrics, dimensions, defaults, typed elements and enumeration member
  lists from the DICTIONARY taxonomy (``_dictionary``), and each open axis' or
  open key's members from what the hypercubes allow for its dimension.
- Supply the code of each open-row key column, which only the publisher's
  layout workbook prints (``read_key_codes``): an aspect node has no rc-code.
- Assemble the result with the workbook compiler's own assembly
  (``compiler.assemble_sections``), so the two compilers write one format.
- Record every data condition in ``info.irregularities``; never raise for one.

Why a second compiler: the EBA publishes its 3.0 frameworks with annotated
layouts that list no modules and a DPM dictionary workbook that lists no
metrics — neither is the input ``compiler.compile_pack`` reads. The taxonomy is
complete, and it is what the gateway loads.

References:
- XBRL Table Linkbase 1.0; XBRL Dimensions 1.0 (dimensional validity)
- EBA XBRL taxonomy architecture: frameworks, modules and the dictionary
  (https://www.eba.europa.eu/risk-and-data-analysis/reporting/reporting-frameworks)
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Final

from rwa_filer.inputs import load_workbook
from rwa_filer.taxonomy import _linkbase
from rwa_filer.taxonomy._dictionary import hierarchy_members, read_xbrl_dictionary
from rwa_filer.taxonomy._rendering import AXIS_X, AXIS_Y, AXIS_Z, read_rendered_table
from rwa_filer.taxonomy.compiler import (
    CompiledCell,
    CompiledTable,
    FixedAxis,
    Grid,
    GridLine,
    OpenAxis,
    OpenKey,
    Recorder,
    SheetEntry,
    TableLayout,
    assemble_sections,
    drop_default_members,
    namespace_for_prefix,
    open_placeholders,
)
from rwa_filer.taxonomy.pack import PACK_FORMAT, SOURCE_RENDERING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from rwa_filer.taxonomy._dictionary import XbrlDictionary
    from rwa_filer.taxonomy._linkbase import Hypercubes, ModuleTable, TaxonomyPackage
    from rwa_filer.taxonomy._rendering import Ordinate, RenderedTable

logger = logging.getLogger(__name__)

#: The label a fixed sheet axis is given: the rendering names no z breakdown.
FIXED_AXIS_LABEL: Final = "Sheets"

#: A layout workbook sheet is named for its table, with the sheet's z code after
#: it in brackets when the table has several: ``C 08.02(0001)``.
_SHEET_NAME: Final = re.compile(r"^(?P<table>.+?)(?:\(\d+\))?$")
#: An ordinate code as the layout workbook prints it.
_CODE: Final = re.compile(r"^\d{3,4}$")
#: The placeholder an open-row key column shows on its one template row.
_KEY_PLACEHOLDER: Final = re.compile(r"^<.+>$", re.S)
#: Column A of a layout workbook's template row.
_ROWS_HEADER: Final = "Rows"


# ── Public entry point ────────────────────────────────────────────────────────


def compile_pack_from_taxonomy(  # noqa: PLR0913 - the module's inputs and its identity, each needed
    framework_package: Path,
    dictionary_package: Path,
    *,
    module: str,
    version: str,
    taxonomy: str,
    title: str | None = None,
    key_codes: Mapping[str, tuple[str, ...]] | None = None,
    sources: Mapping[str, str] | None = None,
    earlier_packages: Sequence[Path] = (),
) -> dict[str, Any]:
    """Compile one entry point of a framework taxonomy into a pack (format 1).

    Args:
        framework_package: The taxonomy package that holds the module's entry
            point and tables (``mod/``, ``tab/``), as a .zip or a folder.
        dictionary_package: The taxonomy package that holds the dictionary
            (``dict/met``, ``dict/dim``, ``dict/dom``), as a .zip or a folder.
            May be the same path as ``framework_package``.
        module: The entry point's code (``"COREP_OF_IND"``): the name of its
            ``mod/<module>.xsd``, compared case-insensitively.
        version: The release the pack belongs to, as ``releases.json`` lists it.
        taxonomy: The taxonomy family the pack names (``"eba-crr"``).
        title: The module's name. Defaults to ``module``.
        key_codes: Table code -> the codes of its open-row key columns, left
            to right (``read_key_codes``). A key with no code is recorded.
        sources: More provenance for ``info.sources`` (the layout workbook).
        earlier_packages: Framework packages of earlier releases, newest first.
            A release reuses some tables from an earlier release's dated
            folders and does not ship them again (EBA 3.0 COREP takes C 13.01,
            C 17.01 and C 32.04 from CIR 680/2014 folders that only the 2.10
            full taxonomy holds); those tables are read from these. A table
            found in none of the packages is recorded and not compiled.

    Returns:
        The compiled pack, as ``compiler.compile_pack`` documents it. Its
        cells' source is ``"rendering"``.

    Raises:
        FileNotFoundError: an input path does not exist.
        ValueError: a package has no such module or no dictionary, or a part
            is not well-formed XML.
    """
    for path in (framework_package, dictionary_package, *earlier_packages):
        if not path.exists():
            raise FileNotFoundError(f"taxonomy compiler input not found: {path}")
    irregularities: list[str] = []
    earlier = [_linkbase.TaxonomyPackage.open(path) for path in earlier_packages]
    framework = _linkbase.TaxonomyPackage.open(framework_package).reusing(*earlier)
    dictionary_source = (
        framework
        if dictionary_package == framework_package
        else _linkbase.TaxonomyPackage.open(dictionary_package)
    )
    try:
        read = read_xbrl_dictionary(dictionary_source)
        irregularities.extend(f"dictionary: {note}" for note in read.notes)
        listing = _linkbase.read_module(framework, module)
        tables = [
            compiled
            for code, module_table in listing.tables.items()
            if (
                compiled := _compile_table(
                    module_table,
                    framework,
                    dictionary_source,
                    read,
                    (key_codes or {}).get(code, ()),
                    Recorder(code, irregularities),
                )
            )
        ]
    finally:
        for package in (framework, dictionary_source, *earlier):
            package.close()
    irregularities.extend(
        f"{module.upper()}: table rendering {path} is not in the packages given; the table "
        "is not compiled"
        for path in listing.absent
    )
    sections = assemble_sections(tables, read.dictionary, irregularities)
    info = {
        "module": module.upper(),
        "title": title or module.upper(),
        "taxonomy": taxonomy,
        "version": version,
        "entry_point": listing.entry_point,
        "sources": {
            "framework_package": framework_package.name,
            "dictionary_package": dictionary_package.name,
            **(
                {"earlier_packages": [path.name for path in earlier_packages]}
                if earlier_packages
                else {}
            ),
            **dict(sources or {}),
        },
        "irregularities": irregularities,
    }
    logger.info(
        "compiled %s from the taxonomy: %d tables, %d cells, %d data points, %d irregularities",
        module,
        len(sections["tables"]),
        sum(len(table["cells"]) for table in sections["tables"].values()),
        len(sections["datapoints"]),
        len(irregularities),
    )
    return {"format": PACK_FORMAT, "info": info, **sections}


# ── Supporting public functions ───────────────────────────────────────────────


def read_key_codes(layout_workbook: Path) -> dict[str, tuple[str, ...]]:
    """Table code -> its open-row key columns' codes, from a publisher's layout workbook.

    An open-row table's template row reads ``Rows`` in column A and shows each
    key column's placeholder (``<Obligor grade>``) under that column's code.
    Every sheet of one table must agree; the first is kept.

    Raises:
        MissingExtraError: openpyxl is not installed.
        ValueError: ``layout_workbook`` is not a readable .xlsx workbook.
    """
    workbook = load_workbook(
        layout_workbook,
        needed_for="Reading the open-row key codes of a layout workbook",
        command="taxonomy compile",
        read_only=True,
    )
    found: dict[str, tuple[str, ...]] = {}
    try:
        for sheet in workbook.worksheets:
            match = _SHEET_NAME.match(sheet.title.strip())
            if match is None or match.group("table") in found:
                continue
            codes = _key_codes_of(list(sheet.iter_rows(max_row=60, values_only=True)))
            if codes:
                found[match.group("table").strip()] = codes
    finally:
        workbook.close()
    return found


# ── Private helpers ───────────────────────────────────────────────────────────


def _compile_table(  # noqa: PLR0913 - one table's inputs, each needed
    module_table: ModuleTable,
    framework: TaxonomyPackage,
    dictionary_source: TaxonomyPackage,
    read: XbrlDictionary,
    key_codes: tuple[str, ...],
    note: Recorder,
) -> CompiledTable | None:
    """Compile one table from its rendering and hypercubes, or record why it could not be."""
    definition = module_table.definition
    if not framework.has(module_table.rendering) or not framework.has(definition):
        note("skipped - the package has no rendering or no definition linkbase for it")
        return None
    rendered = read_rendered_table(framework, module_table)
    for text in rendered.notes:
        note(text)
    _check_prefixes(rendered, note)
    with framework.stream(definition) as stream, framework.well_formed(definition):
        cubes = _linkbase.read_hypercubes(stream)
    dimensions = read.dictionary.dimensions
    defaults = {dim: info.default for dim, info in dimensions.items()}
    layout = _layout(rendered, cubes, read, defaults, key_codes, note)
    if layout is None:
        return None
    cells = _cells(rendered, layout, cubes, defaults, note)
    enumerations: dict[str, tuple[str, ...]] = {}
    for metric in sorted({cell.metric for cell in cells}):
        info = read.dictionary.metrics.get(metric)
        if info is None or info.enumeration is None:
            continue
        role, part = read.hierarchies[info.enumeration]
        members = hierarchy_members(dictionary_source, role, part)
        if not members:
            note(f"enumeration {info.enumeration} of {metric} has no members in the dictionary")
        enumerations[info.enumeration] = members
    logger.debug("table %s: %d reportable cells", rendered.code, len(cells))
    return CompiledTable(
        layout=layout,
        group=module_table.group_id.partition("_tg")[2] or module_table.filing_indicator,
        filing_indicator=module_table.filing_indicator,
        cells=tuple(sorted(cells, key=lambda cell: cell.order)),
        enumerations=enumerations,
    )


def _layout(  # noqa: PLR0913 - one table's layout inputs, each needed
    rendered: RenderedTable,
    cubes: Hypercubes,
    read: XbrlDictionary,
    defaults: Mapping[str, str | None],
    key_codes: tuple[str, ...],
    note: Recorder,
) -> TableLayout | None:
    """The table's rows, columns, open keys and sheet axes."""
    across = rendered.on(AXIS_X)
    if not across or not across[0].ordinates:
        note("skipped - the rendering has no x breakdown with columns")
        return None
    if len(across) > 1:
        note(f"{len(across)} x breakdowns; only the first is read")
    down = [breakdown for breakdown in rendered.on(AXIS_Y) if breakdown.ordinates]
    if len(down) > 1:
        note(f"{len(down)} y breakdowns with rows; only the first is read")
    rows = down[0].ordinates if down else ()
    # Each open-row key is an aspect node; a table keyed by two dimensions
    # (C 34.06: counterparty and its group) has one y breakdown per key.
    aspects = tuple(a for breakdown in rendered.on(AXIS_Y) for a in breakdown.open_aspects)
    if rows and aspects:
        note("the y axis has both rows and an open aspect; the open aspect is ignored")
        aspects = ()
    keys: list[OpenKey] = []
    for position, aspect in enumerate(aspects):
        code = key_codes[position] if position < len(key_codes) else f"K{position + 1}"
        if position >= len(key_codes):
            note(f"open-row key {aspect.dimension} has no code in the layout; named {code}")
        keys.append(_open_key(code, aspect.label, aspect.dimension, cubes, read, defaults, note))
    axes: list[FixedAxis | OpenAxis] = []
    for number, breakdown in enumerate(rendered.on(AXIS_Z), 1):
        if breakdown.ordinates:
            axes.append(_fixed_axis(f"Z{number}", breakdown.ordinates, note))
        for aspect in breakdown.open_aspects:
            members = _allowed(cubes, aspect.dimension)
            if not members:
                note(f"open sheet axis {aspect.dimension} has no member any hypercube allows")
            axes.append(
                OpenAxis(
                    code=f"Z{number}",
                    label=aspect.label,
                    dimension=aspect.dimension,
                    members=members,
                    default_allowed=defaults.get(aspect.dimension) in members,
                )
            )
    if sum(isinstance(axis, OpenAxis) for axis in axes) > 1:
        note("more than one open sheet axis; a fact can address only the first")
    return TableLayout(
        code=rendered.code,
        title=rendered.title,
        grid=Grid(
            code_row=0,
            code_column=None,
            rows=tuple(_line(ordinate) for ordinate in rows if ordinate.code is not None),
            columns=tuple(_line(ordinate) for ordinate in across[0].ordinates if ordinate.code),
            key_columns=tuple(range(len(keys))),
        ),
        axes=tuple(axes),
        open_keys=tuple(keys),
        column_annotations={},
        row_annotations={},
    )


def _cells(
    rendered: RenderedTable,
    layout: TableLayout,
    cubes: Hypercubes,
    defaults: Mapping[str, str | None],
    note: Recorder,
) -> list[CompiledCell]:
    """Every grid cell x sheet whose data point the table's hypercubes accept."""
    columns = [o for o in rendered.on(AXIS_X)[0].ordinates if o.code is not None]
    down = [breakdown for breakdown in rendered.on(AXIS_Y) if breakdown.ordinates]
    rows: list[Ordinate | None] = [o for o in down[0].ordinates if o.code] if down else []
    if not rows:
        rows = [None]
    fixed = next((axis for axis in layout.axes if isinstance(axis, FixedAxis)), None)
    sheets = _sheet_ordinates(rendered, fixed)
    if sum(isinstance(axis, FixedAxis) for axis in layout.axes) > 1:
        note("more than one fixed sheet axis; only the first is expanded")
    placeholders = open_placeholders(layout)
    cells: list[CompiledCell] = []
    conflicts: set[str] = set()
    rejected = unannotated = 0
    for row in rows:
        for column in columns:
            for sheet in sheets:
                parts = [part for part in (column, row, sheet) if part is not None]
                metrics = {part.metric for part in parts if part.metric}
                if not metrics:
                    unannotated += 1
                    continue
                if len(metrics) > 1:
                    conflicts.add("the axes state different metrics for one cell")
                metric = next(part.metric for part in parts if part.metric)
                merged: dict[str, str] = {}
                for part in parts:
                    for dim, member in part.members.items():
                        if merged.get(dim, member) != member:
                            conflicts.add(f"{dim} has different members on two axes")
                        merged.setdefault(dim, member)
                kept = {
                    d: m
                    for d, m in drop_default_members(merged, defaults).items()
                    if d not in placeholders
                }
                if not _linkbase.accepts(cubes, metric, kept, placeholders.keys(), defaults):
                    rejected += 1
                    continue
                signature = kept | placeholders
                cells.append(
                    CompiledCell(
                        row=None if row is None else row.code,
                        column=column.code,
                        sheet=None if sheet is None else sheet.code,
                        metric=metric,
                        dims=tuple(p for d in sorted(signature) for p in (d, signature[d])),
                        source=SOURCE_RENDERING,
                    )
                )
    for conflict in sorted(conflicts):
        note(conflict)
    if unannotated:
        note(f"{unannotated} grid cells have no metric on any axis (not reportable)")
    if rejected:
        note(f"{rejected} grid cells are rejected by the definition linkbase (greyed out)")
    repeats = len(cells) - len({(cell.metric, cell.dims) for cell in cells})
    if repeats:
        note(f"{repeats} cells repeat the data point of another cell of this table")
    return cells


def _sheet_ordinates(rendered: RenderedTable, fixed: FixedAxis | None) -> list[Ordinate | None]:
    """The first fixed sheet axis' ordinates, or one "no sheet" for a table without one."""
    if fixed is None:
        return [None]
    breakdown = next(item for item in rendered.on(AXIS_Z) if item.ordinates)
    return [ordinate for ordinate in breakdown.ordinates if ordinate.code is not None]


def _fixed_axis(code: str, ordinates: tuple[Ordinate, ...], note: Recorder) -> FixedAxis:
    """A z breakdown of rule nodes: one sheet per non-abstract node with a code."""
    sheets = [
        SheetEntry(ordinate.code, ordinate.label, tuple(sorted(ordinate.members.items())))
        for ordinate in ordinates
        if ordinate.code is not None
    ]
    if any(ordinate.metric for ordinate in ordinates):
        note("a sheet states a metric; the pack's sheets carry members only")
    if len({sheet.code for sheet in sheets}) != len(sheets):
        note("duplicate sheet codes on a fixed z-axis")
    return FixedAxis(code, FIXED_AXIS_LABEL, tuple(sorted(sheets, key=lambda e: e.code or "")))


def _open_key(  # noqa: PLR0913 - one key's identity and the table's dimension context
    code: str,
    label: str,
    dimension: str,
    cubes: Hypercubes,
    read: XbrlDictionary,
    defaults: Mapping[str, str | None],
    note: Recorder,
) -> OpenKey:
    """An open-row key: typed, or explicit with the members the hypercubes allow."""
    info = read.dictionary.dimensions.get(dimension)
    if info is None:
        note(f"key dimension {dimension} is not in the dictionary")
    if info is not None and info.kind == "typed":
        return OpenKey(
            code=code,
            label=label,
            dimension=dimension,
            kind="typed",
            typed_element=info.typed_element,
            typed_type=info.typed_type,
            members=(),
            default_allowed=False,
        )
    members = _allowed(cubes, dimension)
    return OpenKey(
        code=code,
        label=label,
        dimension=dimension,
        kind="explicit",
        typed_element=None,
        typed_type=None,
        members=members,
        default_allowed=defaults.get(dimension) in members,
    )


def _allowed(cubes: Hypercubes, dimension: str) -> tuple[str, ...]:
    """Every member any of the table's hypercubes allows for ``dimension``, sorted."""
    found: set[str] = set()
    for table_cubes in cubes.values():
        for cube in table_cubes:
            allowed = cube.get(dimension)
            if allowed:
                found |= allowed
    return tuple(sorted(found))


def _line(ordinate: Ordinate) -> GridLine:
    """A row or column of the pack: its code and label (``index`` is its position)."""
    return GridLine(ordinate.code, ordinate.label, ordinate.position)


def _check_prefixes(rendered: RenderedTable, note: Recorder) -> None:
    """Record a dictionary prefix the rendering binds to another namespace than the packs do.

    The pack writes QNames with the publishers' standard prefixes; a rendering
    that bound one differently would make its QNames mean something else.
    """
    for prefix, uri in sorted(rendered.namespaces.items()):
        expected = namespace_for_prefix(prefix)
        if expected and expected != uri:
            note(f"prefix {prefix} is bound to {uri}, not {expected}")


def _key_codes_of(rows: list[tuple[Any, ...]]) -> tuple[str, ...]:
    """The key codes of one layout sheet: each placeholder's column code, left to right."""
    for number, row in enumerate(rows):
        if not row or row[0] != _ROWS_HEADER or number == 0:
            continue
        above = rows[number - 1]
        codes = [
            str(above[column]).strip()
            for column, value in enumerate(row)
            if isinstance(value, str)
            and _KEY_PLACEHOLDER.match(value.strip())
            and column < len(above)
            and _CODE.match(str(above[column] or "").strip())
        ]
        return tuple(codes)
    return ()
