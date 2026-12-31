"""
What the writer refuses, the structure check reports first — and says where.

A build validates a return and then writes it. The writer is the last thing to
run, so anything it alone refuses is found only when a file is actually
written: on a return with a broken rule, only once the rule breaks are
overridden. A refusal there is an exception, not a finding, so it reaches the
filer as one sentence with no cell list, after everything else looked ready.

These tests pin the two halves of the remedy: the structure check passes
exactly the values the writer can write (on the synthetic pack, value by value,
and on every enumeration metric of the shipped PRA001 pack), and where the
writer still refuses, its message names the cell and what to do about it.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from pack_builders import VALID_LEI, build_pack, build_return
from rwa_filer.model import CanonicalReturn, ReturnHeader
from rwa_filer.release import resolve_release
from rwa_filer.taxonomy.pack import DIMENSION_EXPLICIT, OpenKey, TaxonomyPack
from rwa_filer.validate.structure import FINDING_VALUE_TYPE, check_structure
from rwa_filer.xbrl import writer
from rwa_filer.xbrl.writer import InstanceOptions, UnwritableReturnError

COLUMNS = ["table", "sheet", "open_key", "row", "column", "value", "text_value"]


@pytest.fixture
def pack(tmp_path: Path) -> TaxonomyPack:
    return build_pack(tmp_path / "pack")


def ret(*rows: tuple[object, ...]) -> CanonicalReturn:
    padded = [(*row, *([None] * (len(COLUMNS) - len(row)))) for row in rows]
    return build_return(pl.DataFrame(padded, schema=COLUMNS, orient="row"))


def writes(candidate: CanonicalReturn, pack: TaxonomyPack) -> bool:
    """Whether the writer, handed ``candidate`` unchecked, writes it."""
    try:
        writer._write_checked(candidate, pack, InstanceOptions())
    except UnwritableReturnError:
        return False
    return True


# ---------------------------------------------------------------------------
# The structure check and the writer agree
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "writable"),
    [
        ("x1", True),
        ("tst_ZZ:x1", True),
        ("tst_ZZ:x9", True),
        ("Not a member", False),
        ("made:up", False),
    ],
)
def test_the_structure_check_passes_exactly_the_choices_the_writer_writes(
    pack: TaxonomyPack, text: str, writable: bool
) -> None:
    # Arrange — column 0030 of T06 takes a member of tst_ZZ:ZZ1 (x1 or x2).
    candidate = ret(("T06.00.01.01", None, None, "0010", "0030", None, text))

    # Act
    sound = not check_structure(candidate, pack)
    written = writes(candidate, pack)

    # Assert — neither is stricter than the other.
    assert (sound, written) == (writable, writable)


def test_every_enumeration_cell_of_the_shipped_pack_is_checked_before_it_is_written() -> None:
    """On the pack a firm files against: free text is a finding, a member is written."""
    # Arrange — one cell per enumeration metric. Every such metric has a cell,
    # most of them in tables of open rows, so a sweep of the fixed-row tables
    # alone would reach a fifth of them.
    pack = resolve_release("PRA001").pack
    header = ReturnHeader(VALID_LEI, pack.info.valid_from, pack.info.module)
    cells: dict[str, dict[str, object]] = {}
    for cell in pack.cells.iter_rows(named=True):
        name = pack.datapoints[cell["datapoint"]].metric
        if pack.metrics[name].data_type == "enumeration":
            cells.setdefault(name, cell)
    enumerated = {
        name for name, metric in pack.metrics.items() if metric.data_type == "enumeration"
    }
    assert set(cells) == enumerated and len(enumerated) > 20

    def candidate(cell: dict[str, object], text: str) -> CanonicalReturn:
        table = pack.tables[str(cell["table"])]
        axis = table.open_axis
        open_key = axis.members[0] if axis is not None and not axis.default_allowed else None
        place = (table.code, cell["sheet"], open_key, "1" if table.open_rows else cell["row"])
        keys = table.open_keys if table.open_rows else ()
        rows = [(*place, key.code, None, _key_value(key)) for key in keys]
        rows.append((*place, cell["column"], None, text))
        return CanonicalReturn.from_frame(header, pl.DataFrame(rows, schema=COLUMNS, orient="row"))

    for name, cell in cells.items():
        members = pack.enumerations[pack.metrics[name].enumeration or ""]

        # Act
        refused = check_structure(candidate(cell, "Not a member"), pack)
        accepted = candidate(cell, members[0])

        # Assert — the finding is the value's, and a member goes through both.
        assert [finding.code for finding in refused] == [FINDING_VALUE_TYPE], name
        assert check_structure(accepted, pack) == [], name
        assert writes(accepted, pack), name


def _key_value(key: OpenKey) -> str:
    """A value an open row's ``key`` accepts."""
    if key.kind == DIMENSION_EXPLICIT:
        return key.members[0]
    return {"integer": "1", "date": "2027-03-31"}.get(key.typed_type or "", "K1")


# ---------------------------------------------------------------------------
# A refusal names the cell
# ---------------------------------------------------------------------------


def test_a_data_point_given_two_values_is_refused_naming_both_cells(pack: TaxonomyPack) -> None:
    # Arrange — T05.00.01.01 and T05.00.01.02 show one data point; here they disagree.
    clashing = ret(
        ("T05.00.01.01", None, None, "0010", "0010", 9_000.0),
        ("T05.00.01.02", None, None, "0010", "0010", 7_000.0),
    )

    # Act
    with pytest.raises(UnwritableReturnError) as refusal:
        writer._write_checked(clashing, pack, InstanceOptions())

    # Assert — both cells and both values, so either can be corrected.
    message = str(refusal.value)
    assert "T05.00.01.01[r0010][c0010]" in message and "T05.00.01.02[r0010][c0010]" in message
    assert "9000" in message and "7000" in message


def test_a_choice_that_cannot_be_written_is_refused_naming_its_cell(pack: TaxonomyPack) -> None:
    # Arrange
    unlisted = ret(("T06.00.01.01", None, None, "0010", "0030", None, "Not a member"))

    # Act
    with pytest.raises(UnwritableReturnError) as refusal:
        writer._write_checked(unlisted, pack, InstanceOptions())

    # Assert
    message = str(refusal.value)
    assert "T06.00.01.01[r0010][c0030]" in message
    assert "'Not a member'" in message and "x1, x2" in message


def test_a_value_in_an_undeclared_namespace_is_refused_naming_its_cell(
    pack: TaxonomyPack,
) -> None:
    # Arrange
    foreign = ret(("T06.00.01.01", None, None, "0010", "0030", None, "made:up"))

    # Act
    with pytest.raises(UnwritableReturnError) as refusal:
        writer._write_checked(foreign, pack, InstanceOptions())

    # Assert
    message = str(refusal.value)
    assert "T06.00.01.01[r0010][c0030]" in message and "'made'" in message


def test_a_cell_with_no_value_is_refused_naming_its_cell(pack: TaxonomyPack) -> None:
    # Arrange — a monetary cell with text in place of its figure.
    empty = ret(("T01.00.01.01", None, None, "0010", "0010", None, "n/a"))

    # Act
    with pytest.raises(UnwritableReturnError) as refusal:
        writer._write_checked(empty, pack, InstanceOptions())

    # Assert
    assert "T01.00.01.01[r0010][c0010]" in str(refusal.value)
