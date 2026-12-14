"""
The EBA's validation-rule workbook, read: each rule's cells, lists and dates.

The formula texts are the workbook's own shapes — a bare row (``{r0090}``), a
full address, "every row" (``rNNN``), a grouped list, a dimension member, a
metric in brackets — on a workbook written by ``eba_rule_builders`` in the
published sheet's layout.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

import pytest

from eba_rule_builders import workbook_row, write_rule_workbook
from rwa_filer.eba.workbook import (
    AXIS_COLUMN,
    AXIS_ROW,
    AXIS_SHEET,
    AxisList,
    CellReference,
    WorkbookError,
    parse_axis_list,
    parse_references,
    read_workbook_rules,
)

if TYPE_CHECKING:
    from pathlib import Path


# ---------------------------------------------------------------------------
# The cell references of a formula text
# ---------------------------------------------------------------------------


def test_references_come_in_reading_order() -> None:
    # Act
    found = parse_references("{r0010} = {r0020} + {r0030}")

    # Assert
    assert [reference.on(AXIS_ROW) for reference in found] == [("0010",), ("0020",), ("0030",)]
    assert all(reference.table is None for reference in found)


def test_a_full_address_names_its_table_and_each_axis() -> None:
    # Act
    (found,) = parse_references("{C 08.01.a, r0070, c0020, s0003} >= 0")

    # Assert
    assert found.table == "C 08.01.a"
    assert (found.on(AXIS_ROW), found.on(AXIS_COLUMN), found.on(AXIS_SHEET)) == (
        ("0070",),
        ("0020",),
        ("0003",),
    )


def test_a_reference_to_a_whole_table_names_no_axis() -> None:
    # Act
    (found,) = parse_references("{C 08.01.a} >= 0")

    # Assert
    assert found == CellReference(table="C 08.01.a")


def test_every_row_and_every_sheet_are_kept_as_such() -> None:
    # Act
    (found,) = parse_references("sum({C 08.02, rNNN, c0020, sNNN}) > 0")

    # Assert — no code on either axis: the rows and sheets are whatever is reported.
    assert found.every == frozenset({AXIS_ROW, AXIS_SHEET})
    assert (found.on(AXIS_ROW), found.on(AXIS_SHEET)) == ((), ())


def test_an_axis_listed_in_parentheses_is_taken_together() -> None:
    # Act
    (found,) = parse_references(
        "{C 07.00.a, r0010, c0200} = sum({C 07.00.a, (r0020-0040), c0200})"
    )[1:]

    # Assert — a range is kept as written; the build expands it on the table.
    assert found.on(AXIS_ROW) == ("0020-0040",)
    assert found.grouped == frozenset({AXIS_ROW})


def test_a_dimension_member_is_a_restriction_not_an_axis() -> None:
    # Act
    (found,) = parse_references("{C 09.02, r0010, c0030, [CEG=eba_GA:x1]} >= 0")

    # Assert
    assert found.members == (("CEG", "eba_GA:x1"),)
    assert found.on(AXIS_SHEET) == ()


def test_a_condition_inside_a_sum_is_a_reference_like_any_other() -> None:
    # Act — the condition's cell comes first, as the formula file orders its variables.
    found = parse_references(
        "sum (where({C 08.02, rNNN, c0010, s0003} < 1){C 08.02, rNNN, c0020, s0003}) = 0"
    )

    # Assert
    assert [reference.on(AXIS_COLUMN) for reference in found] == [("0010",), ("0020",)]


def test_a_metric_in_brackets_stands_for_its_cells() -> None:
    # Act — the members in braces are the allowed values, not references.
    found = parse_references("[ei546] in {[eba_ZZ:x58], [eba_ZZ:x59]}")

    # Assert
    assert found == (CellReference(metric="ei546"),)


def test_a_reference_with_an_unknown_part_is_refused() -> None:
    with pytest.raises(WorkbookError, match="not a part of a cell reference"):
        parse_references("{C 07.00.a, q0010} = 0")


# ---------------------------------------------------------------------------
# The lists a rule is repeated over
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        (None, AxisList()),
        ("", AxisList()),
        ("(All)", AxisList(every=True)),
        ("(0010;0020)", AxisList(codes=("0010", "0020"))),
        ("(0010-0050; 0070)", AxisList(codes=("0010-0050", "0070"))),
    ],
)
def test_an_axis_list_is_every_code_some_codes_or_none(cell: object, expected: AxisList) -> None:
    assert parse_axis_list(cell) == expected


def test_only_a_list_that_says_something_is_stated() -> None:
    assert [AxisList().stated, AxisList(every=True).stated, AxisList(codes=("0010",)).stated] == [
        False,
        True,
        True,
    ]


def test_a_cell_that_is_not_a_list_of_codes_is_refused() -> None:
    with pytest.raises(WorkbookError, match="not a list of codes"):
        parse_axis_list("(see annex)")


# ---------------------------------------------------------------------------
# The sheet
# ---------------------------------------------------------------------------


def test_a_rules_row_is_read_by_position(tmp_path: Path) -> None:
    # Arrange
    workbook = write_rule_workbook(
        tmp_path / "rules.xlsx",
        [
            workbook_row(
                "v0314_m",
                "{r0090} >= {r0100}",
                severity="Warning",
                tables=("C 07.00.a", "(C 07.00.b)"),
                columns="(0200;0215)",
                sheets="(All)",
                narrative="Row 0090 is at least row 0100",
            )
        ],
    )

    # Act
    rule = read_workbook_rules(workbook, {"v0314_m"})["v0314_m"]

    # Assert
    assert (rule.kind, rule.severity) == ("Manual", "Warning")
    assert rule.tables == ("C 07.00.a", "C 07.00.b")
    assert (rule.rows, rule.columns, rule.sheets) == (
        AxisList(),
        AxisList(codes=("0200", "0215")),
        AxisList(every=True),
    )
    assert [reference.on(AXIS_ROW) for reference in rule.references] == [("0090",), ("0100",)]
    assert rule.narrative == "Row 0090 is at least row 0100"


def test_only_the_rules_asked_for_are_read(tmp_path: Path) -> None:
    # Arrange
    workbook = write_rule_workbook(
        tmp_path / "rules.xlsx",
        [workbook_row("v0001_m", "{r0010} > 0"), workbook_row("v0002_m", "{r0020} > 0")],
    )

    # Act
    found = read_workbook_rules(workbook, {"v0002_m", "v0003_m"})

    # Assert — a rule the sheet does not list is simply absent.
    assert sorted(found) == ["v0002_m"]


def test_the_dates_a_rule_was_switched_off_and_on_are_read_as_dates(tmp_path: Path) -> None:
    # Arrange — the sheet holds a date-time in one cell and text in another.
    workbook = write_rule_workbook(
        tmp_path / "rules.xlsx",
        [
            workbook_row(
                "v0337_m",
                "{r0010} > 0",
                deactivated=datetime(2014, 5, 19),
                reactivated="2017-04-27",
            ),
            workbook_row("v0338_m", "{r0010} > 0", deactivated=datetime(2020, 2, 4)),
            workbook_row("v0339_m", "{r0010} > 0", deleted="x", not_in_xbrl="x"),
        ],
    )

    # Act
    found = read_workbook_rules(workbook, {"v0337_m", "v0338_m", "v0339_m"})

    # Assert
    assert (found["v0337_m"].deactivated, found["v0337_m"].reactivated) == (
        date(2014, 5, 19),
        date(2017, 4, 27),
    )
    assert (found["v0338_m"].deactivated, found["v0338_m"].reactivated) == (date(2020, 2, 4), None)
    assert (found["v0339_m"].deleted, found["v0339_m"].not_in_xbrl) == (True, True)
    assert (found["v0338_m"].deleted, found["v0338_m"].not_in_xbrl) == (False, False)


def test_a_formula_the_reader_cannot_parse_leaves_the_rule_without_references(
    tmp_path: Path,
) -> None:
    # Arrange
    workbook = write_rule_workbook(
        tmp_path / "rules.xlsx", [workbook_row("v0001_m", "{C 07.00.a, q0010} = 0")]
    )

    # Act
    rule = read_workbook_rules(workbook, {"v0001_m"})["v0001_m"]

    # Assert — the rule is still read; the build leaves it unevaluated.
    assert (rule.formula, rule.references) == ("{C 07.00.a, q0010} = 0", ())


def test_a_workbook_without_the_releases_sheet_is_refused(tmp_path: Path) -> None:
    workbook = write_rule_workbook(tmp_path / "rules.xlsx", [], sheet="v2.9")

    with pytest.raises(ValueError, match="not the EBA workbook"):
        read_workbook_rules(workbook, {"v0001_m"})
