"""
The linkbase compiler: an EBA framework taxonomy in, a pack out, with no annotated workbook.

Pipeline position:
    framework package + dictionary package (+ earlier releases' packages)
        -> linkbase_compiler.compile_pack_from_taxonomy -> compiled pack (format 1)
        -> pack.write_pack -> write_instance / read_instance

The EBA's packages are not redistributed, so these tests compile the miniature
module ``eba_taxonomy_builders`` lays out the way the EBA lays out its own. The
real packages are exercised by the opt-in ``test_linkbase_compiler_integration.py``.

Key responsibilities pinned here:
- The RENDERING is the layout: columns from x, rows from y, a fixed z's sheets
  from its rule nodes, in the arcs' ``order`` and never document order; an
  abstract node is a heading, never a line.
- A cell's data point is the metric and the union of its column's, row's and
  sheet's members, inherited down each tree, less any default member.
- REPORTABILITY is the hypercubes': a grid cell they reject is counted, not emitted.
- An aspect node is an OPEN dimension — a typed open-row key whose code only the
  layout workbook prints, or an open sheet axis whose members the hypercubes give.
- Metrics, dimensions and enumeration members come from the DICTIONARY
  taxonomy; a heading member that is not usable is no value.
- A table the entry point reuses from an earlier release's folder is read from
  that release's package, matched by published path; in none, it is recorded.
- What is compiled can be filed: a return written against it reads back the same.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

import polars as pl
import pytest

import eba_taxonomy_builders as eba
from rwa_filer.model import CanonicalReturn, ReturnHeader
from rwa_filer.taxonomy import _linkbase
from rwa_filer.taxonomy._dictionary import hierarchy_members, read_xbrl_dictionary
from rwa_filer.taxonomy.linkbase_compiler import compile_pack_from_taxonomy, read_key_codes
from rwa_filer.taxonomy.pack import SOURCE_RENDERING, load_pack, write_pack
from rwa_filer.xbrl.reader import read_instance
from rwa_filer.xbrl.writer import write_instance

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class Publisher:
    """Paths of the miniature EBA publication."""

    framework: Path
    dictionary: Path
    earlier: Path
    layout: Path


@pytest.fixture(scope="module")
def publisher(tmp_path_factory: pytest.TempPathFactory) -> Publisher:
    root = tmp_path_factory.mktemp("eba")
    return Publisher(
        framework=eba.build_framework(root / "framework"),
        dictionary=eba.build_dictionary(root / "dictionary"),
        earlier=eba.build_earlier_release(root / "demo-2019.zip"),
        layout=eba.build_layout_workbook(root / "layout.xlsx"),
    )


@pytest.fixture(scope="module")
def pack(publisher: Publisher) -> dict[str, Any]:
    return compile_pack_from_taxonomy(
        publisher.framework,
        publisher.dictionary,
        module=eba.MODULE,
        version="9.9.9",
        taxonomy="demo",
        key_codes=read_key_codes(publisher.layout),
        earlier_packages=[publisher.earlier],
    )


def _datapoint(pack: dict[str, Any], table: str, row: str | None, column: str, sheet: str | None):
    """The data point ``[metric, [dim, member, ...]]`` of one cell, or ``None``."""
    for cell_row, cell_column, cell_sheet, index, _source in pack["tables"][table]["cells"]:
        if (cell_row, cell_column, cell_sheet) == (row, column, sheet):
            return pack["datapoints"][index]
    return None


# ── Layout ────────────────────────────────────────────────────────────────────


def test_closed_table_lays_out_columns_and_rows_in_arc_order(pack: dict[str, Any]) -> None:
    # Arrange
    table = pack["tables"][eba.CLOSED_TABLE]

    # Act
    columns = [code for code, _label in table["columns"]]
    rows = [code for code, _label in table["rows"]]

    # Assert: the column nodes are written 0020 first; their arcs order them 0010 first
    assert (columns, rows) == (["0010", "0020"], ["0010", "0020"])


def test_abstract_heading_node_is_no_line_of_the_table(pack: dict[str, Any]) -> None:
    # Arrange / Act
    table = pack["tables"][eba.CLOSED_TABLE]

    # Assert
    assert [label for _code, label in table["rows"]] == ["First", "Second"]


def test_fixed_z_breakdown_is_a_sheet_per_rule_node(pack: dict[str, Any]) -> None:
    # Arrange / Act
    (axis,) = pack["tables"][eba.CLOSED_TABLE]["z"]

    # Assert
    assert axis["kind"] == "fixed"
    assert [(s["code"], s["members"]) for s in axis["sheets"]] == [
        ("0001", [["eba_dim:CUS", "eba_CU:x0"]]),
        ("0002", [["eba_dim:CUS", "eba_CU:EUR"]]),
    ]


def test_table_title_is_its_verbose_label_without_the_code(pack: dict[str, Any]) -> None:
    # Arrange / Act
    title = pack["tables"][eba.CLOSED_TABLE]["title"]

    # Assert
    assert title == f"Demo table {eba.CLOSED_TABLE}"


def test_group_and_filing_indicator_come_from_the_taxonomy(pack: dict[str, Any]) -> None:
    # Arrange / Act
    table = pack["tables"][eba.CLOSED_TABLE]

    # Assert
    assert (table["group"], table["filing_indicator"]) == ("C_01.00", "C_01.00")


# ── Data points and reportability ─────────────────────────────────────────────


def test_cell_data_point_inherits_members_down_each_tree(pack: dict[str, Any]) -> None:
    # Arrange / Act: row 0010 states no member; its heading fixes BAS=x1
    point = _datapoint(pack, eba.CLOSED_TABLE, "0010", "0010", "0002")

    # Assert
    assert point == ["eba_met:mi1", ["eba_dim:BAS", "eba_BA:x1", "eba_dim:CUS", "eba_CU:EUR"]]


def test_child_rule_replaces_the_inherited_member_of_its_dimension(pack: dict[str, Any]) -> None:
    # Arrange / Act
    point = _datapoint(pack, eba.CLOSED_TABLE, "0020", "0010", "0002")

    # Assert
    assert point == ["eba_met:mi1", ["eba_dim:BAS", "eba_BA:x2", "eba_dim:CUS", "eba_CU:EUR"]]


def test_stated_default_member_is_dropped_from_the_data_point(pack: dict[str, Any]) -> None:
    # Arrange / Act: sheet 0001 states CUS = its default, x0
    point = _datapoint(pack, eba.CLOSED_TABLE, "0010", "0010", "0001")

    # Assert
    assert point == ["eba_met:mi1", ["eba_dim:BAS", "eba_BA:x1"]]


def test_cell_the_hypercubes_reject_is_counted_not_emitted(pack: dict[str, Any]) -> None:
    # Arrange / Act
    greyed = [_datapoint(pack, eba.CLOSED_TABLE, "0020", "0020", s) for s in ("0001", "0002")]

    # Assert
    assert greyed == [None, None]
    assert (
        f"{eba.CLOSED_TABLE}: 2 grid cells are rejected by the definition linkbase (greyed out)"
        in pack["info"]["irregularities"]
    )


def test_every_cell_is_sourced_from_the_rendering(pack: dict[str, Any]) -> None:
    # Arrange / Act
    sources = {cell[4] for table in pack["tables"].values() for cell in table["cells"]}

    # Assert
    assert sources == {SOURCE_RENDERING}


# ── Open dimensions ───────────────────────────────────────────────────────────


def test_typed_open_row_key_takes_its_code_from_the_layout(pack: dict[str, Any]) -> None:
    # Arrange / Act
    table = pack["tables"][eba.OPEN_TABLE]

    # Assert
    assert table["open_rows"] is True
    assert table["open_keys"] == [
        {
            "code": eba.OPEN_KEY_CODE,
            "label": "Id",
            "dimension": "eba_dim:INC",
            "kind": "typed",
            "typed_element": "eba_typ:ID",
            "typed_type": "integer",
            "members": [],
        }
    ]


def test_open_sheet_axis_offers_the_members_the_hypercubes_allow(pack: dict[str, Any]) -> None:
    # Arrange / Act
    (axis,) = pack["tables"][eba.OPEN_TABLE]["z"]

    # Assert
    assert axis == {
        "kind": "open",
        "code": "Z1",
        "label": "Currency",
        "dimension": "eba_dim:CUS",
        "members": ["eba_CU:EUR", "eba_CU:GBP"],
        "default_allowed": False,
    }


def test_open_cell_leaves_its_open_dimensions_as_placeholders(pack: dict[str, Any]) -> None:
    # Arrange / Act
    point = _datapoint(pack, eba.OPEN_TABLE, None, "0010", None)

    # Assert
    assert point == [
        "eba_met:ei2",
        ["eba_dim:BAS", "eba_BA:x1", "eba_dim:CUS", "*open", "eba_dim:INC", "*typed:eba_typ:ID"],
    ]


def test_open_row_key_without_a_layout_code_is_named_and_recorded(publisher: Publisher) -> None:
    # Arrange / Act
    compiled = compile_pack_from_taxonomy(
        publisher.framework,
        publisher.dictionary,
        module=eba.MODULE,
        version="9.9.9",
        taxonomy="demo",
        earlier_packages=[publisher.earlier],
    )

    # Assert
    assert compiled["tables"][eba.OPEN_TABLE]["open_keys"][0]["code"] == "K1"
    assert (
        f"{eba.OPEN_TABLE}: open-row key eba_dim:INC has no code in the layout; named K1"
        in compiled["info"]["irregularities"]
    )


def test_layout_workbook_gives_each_open_table_its_key_codes(publisher: Publisher) -> None:
    # Arrange / Act
    codes = read_key_codes(publisher.layout)

    # Assert: the sheet's "(0001)" suffix is not part of the table code
    assert codes == {eba.OPEN_TABLE: (eba.OPEN_KEY_CODE,)}


# ── Dictionary ────────────────────────────────────────────────────────────────


def test_metrics_carry_type_period_label_and_enumeration(pack: dict[str, Any]) -> None:
    # Arrange / Act
    metrics = pack["metrics"]

    # Assert
    assert metrics["eba_met:mi1"] == {
        "type": "monetary",
        "period": "instant",
        "label": "Amount",
        "enumeration": None,
    }
    assert (metrics["eba_met:pi3"]["type"], metrics["eba_met:ei2"]["enumeration"]) == (
        "percentage",
        eba.ENUMERATION,
    )


def test_dimensions_carry_default_member_and_typed_element(pack: dict[str, Any]) -> None:
    # Arrange / Act
    dimensions = pack["dimensions"]

    # Assert
    assert dimensions["eba_dim:CUS"]["default"] == "eba_CU:x0"
    assert (
        dimensions["eba_dim:INC"]["typed_element"],
        dimensions["eba_dim:INC"]["typed_type"],
    ) == (
        "eba_typ:ID",
        "integer",
    )


def test_enumeration_lists_usable_members_in_hierarchy_order(pack: dict[str, Any]) -> None:
    # Arrange / Act: x2 is a heading (xbrldt:usable="false"); x3 sits beneath it
    members = pack["enumerations"][eba.ENUMERATION]

    # Assert
    assert members == ["eba_AS:x1", "eba_AS:x3"]


def test_enumeration_on_the_standard_link_role_lists_its_whole_domain(
    publisher: Publisher,
) -> None:
    # Arrange
    package = _linkbase.TaxonomyPackage.open(publisher.dictionary)
    read = read_xbrl_dictionary(package)

    # Act
    enumeration = read.dictionary.metrics["eba_met:ei4"].enumeration
    members = hierarchy_members(package, *read.hierarchies[eba.DOMAIN_ENUMERATION])

    # Assert
    assert enumeration == eba.DOMAIN_ENUMERATION
    assert members == ("eba_CU:x0", "eba_CU:EUR", "eba_CU:GBP")


def test_hierarchy_in_a_part_the_package_lacks_has_no_members(publisher: Publisher) -> None:
    # Arrange
    package = _linkbase.TaxonomyPackage.open(publisher.dictionary)

    # Act
    members = hierarchy_members(package, eba.ROLE_AS1, "no/such/hier-def.xml")

    # Assert
    assert members == ()


def test_package_without_a_dictionary_is_refused(publisher: Publisher) -> None:
    # Arrange
    package = _linkbase.TaxonomyPackage.open(publisher.framework)

    # Act / Assert
    with pytest.raises(ValueError, match=r"dict/met/met\.xsd"):
        read_xbrl_dictionary(package)


# ── Tables reused from an earlier release ─────────────────────────────────────


def test_reused_table_is_compiled_from_the_earlier_release(pack: dict[str, Any]) -> None:
    # Arrange / Act
    table = pack["tables"][eba.REUSED_TABLE]

    # Assert
    assert [cell[:3] for cell in table["cells"]] == [["0010", "0010", None]]
    assert pack["info"]["sources"]["earlier_packages"] == ["demo-2019.zip"]


def test_reused_table_in_no_package_given_is_recorded(publisher: Publisher) -> None:
    # Arrange / Act
    compiled = compile_pack_from_taxonomy(
        publisher.framework,
        publisher.dictionary,
        module=eba.MODULE,
        version="9.9.9",
        taxonomy="demo",
    )

    # Assert
    assert eba.REUSED_TABLE not in compiled["tables"]
    assert (
        f"{eba.MODULE}: table rendering {eba.REUSED_RENDERING} is not in the packages given; "
        "the table is not compiled"
    ) in compiled["info"]["irregularities"]


def test_earlier_package_is_searched_by_published_path(publisher: Publisher) -> None:
    # Arrange: the earlier zip keeps its members under a "demo-2019/" top folder
    earlier = _linkbase.TaxonomyPackage.open(publisher.earlier)
    package = _linkbase.TaxonomyPackage.open(publisher.framework).reusing(earlier)

    # Act
    found = package.has(eba.REUSED_RENDERING)

    # Assert
    assert found
    assert eba.REUSED_RENDERING.encode() not in package.read(eba.REUSED_RENDERING)
    earlier.close()


def test_member_listing_stays_the_package_own(publisher: Publisher) -> None:
    # Arrange
    earlier = _linkbase.TaxonomyPackage.open(publisher.earlier)
    package = _linkbase.TaxonomyPackage.open(publisher.framework).reusing(earlier)

    # Act
    listed = package.ending_with("c_02.00-rend.xml")

    # Assert
    assert listed == []
    earlier.close()


def test_missing_earlier_package_is_refused(publisher: Publisher, tmp_path: Path) -> None:
    # Arrange
    missing = tmp_path / "absent.zip"

    # Act / Assert
    with pytest.raises(FileNotFoundError, match="absent.zip"):
        compile_pack_from_taxonomy(
            publisher.framework,
            publisher.dictionary,
            module=eba.MODULE,
            version="9.9.9",
            taxonomy="demo",
            earlier_packages=[missing],
        )


# ── Determinism and filing ────────────────────────────────────────────────────


def test_compilation_is_deterministic(publisher: Publisher, pack: dict[str, Any]) -> None:
    # Arrange / Act
    again = compile_pack_from_taxonomy(
        publisher.framework,
        publisher.dictionary,
        module=eba.MODULE,
        version="9.9.9",
        taxonomy="demo",
        key_codes=read_key_codes(publisher.layout),
        earlier_packages=[publisher.earlier],
    )

    # Assert
    assert again == pack


def test_return_filed_against_the_compiled_pack_reads_back_the_same(
    pack: dict[str, Any], tmp_path: Path
) -> None:
    # Arrange
    write_pack(pack, tmp_path / "pack", valid_from=date(2022, 1, 1))
    loaded = load_pack(tmp_path / "pack")
    columns = ["table", "sheet", "open_key", "row", "column", "value", "text_value"]
    written = CanonicalReturn.from_frame(
        ReturnHeader("5493001KJTIIGC8Y1R12", date(2024, 12, 31), eba.MODULE),
        _facts(
            (eba.CLOSED_TABLE, "0002", None, "0020", "0010", 1500.0, None),
            (eba.CLOSED_TABLE, "0001", None, "0010", "0020", 0.125, None),
            (eba.REUSED_TABLE, None, None, "0010", "0010", 2000.0, None),
            (eba.OPEN_TABLE, None, "GBP", "1", eba.OPEN_KEY_CODE, None, "7"),
            (eba.OPEN_TABLE, None, "GBP", "1", "0010", None, "x3"),
            (eba.OPEN_TABLE, None, "GBP", "1", "0020", 3000.0, None),
        ),
    )
    expected = _facts(
        (eba.CLOSED_TABLE, "0002", None, "0020", "0010", 1500.0, None),
        (eba.CLOSED_TABLE, "0001", None, "0010", "0020", 0.125, None),
        (eba.REUSED_TABLE, None, None, "0010", "0010", 2000.0, None),
        # the reused table's cell is C 01.00's first cell on the default sheet: one fact
        (eba.CLOSED_TABLE, "0001", None, "0010", "0010", 2000.0, None),
        # an open row is named after its key; an enumeration value is qualified
        (eba.OPEN_TABLE, None, "GBP", "7", eba.OPEN_KEY_CODE, None, "7"),
        (eba.OPEN_TABLE, None, "GBP", "7", "0010", None, "eba_AS:x3"),
        (eba.OPEN_TABLE, None, "GBP", "7", "0020", 3000.0, None),
    )

    # Act
    reading = read_instance(write_instance(written, loaded).content, pack=loaded)

    # Assert
    assert [finding.code for finding in reading.findings] == []
    read = reading.ret.facts.select(columns).sort(columns, nulls_last=False)
    assert read.equals(expected.sort(columns, nulls_last=False))


def _facts(*rows: tuple[Any, ...]) -> pl.DataFrame:
    """Fact rows ``(table, sheet, open_key, row, column, value, text_value)``."""
    return pl.DataFrame(
        rows,
        schema={
            "table": pl.String,
            "sheet": pl.String,
            "open_key": pl.String,
            "row": pl.String,
            "column": pl.String,
            "value": pl.Float64,
            "text_value": pl.String,
        },
        orient="row",
    )
