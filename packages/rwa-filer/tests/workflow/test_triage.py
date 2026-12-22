"""
Triage: which breaks belong together, and which figure is behind them.

The returns are ``compare_builders``'s, which break no rule as built, so every
break in a test is the error the test put in. What a figure's correction does
is checked by making it (``apply_adjustments``) and validating the return
again: the search tries a value on its own index, and a test that trusted that
index would agree with it when both were wrong.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest

from compare_builders import (
    CORPORATES,
    OWN_FUNDS_TABLE,
    SHARED_IN_SA,
    TABLE,
    TOTAL_SHEET,
    corporate_return,
    country_codes,
    geographical_return,
    two_template_return,
)
from dash_builders import DOUBTED_CELL
from pack_builders import VALID_LEI
from rwa_filer.boe.engine import CellAddress
from rwa_filer.model import CanonicalReturn
from rwa_filer.validate.returns import validate_return
from rwa_filer.validate.review import ReviewFilter
from rwa_filer.validate.structure import (
    FINDING_PERCENTAGE_SCALE,
    FINDING_REFERENCE_DATE_OUTSIDE_RELEASE,
)
from rwa_filer.workflow import figure_search
from rwa_filer.workflow.adjustments import Adjustment, apply_adjustments
from rwa_filer.workflow.triage import (
    KIND_CHECK,
    KIND_CORRECT,
    KIND_EXPLAIN,
    KIND_RECHECK,
    KIND_RULE,
    KIND_STRUCTURE,
    Break,
    Group,
    Triage,
    triage,
)

if TYPE_CHECKING:
    from rwa_filer.validate.returns import ReturnValidation

#: The corporates sheet's RWEA total (500,000 as built), and its original exposure (1,000,000).
RWEA = (TABLE, CORPORATES, None, "0010", "0220")
EXPOSURE = (TABLE, CORPORATES, None, "0010", "0010")
#: One figure in two templates: OF 07.00's total RWEA and OF 02.00's standardised approach.
SA_IN_OF07 = (TABLE, TOTAL_SHEET, None, "0010", "0220")
SA_IN_OF02 = (OWN_FUNDS_TABLE, None, None, "0050", "0010")

type Cell = tuple[str, str | None, str | None, str, str]


def _with(ret: CanonicalReturn, figures: dict[Cell, float | None]) -> CanonicalReturn:
    """``ret`` with each cell holding the value given; ``None`` leaves it out."""
    changed = [
        Adjustment(
            table=table,
            sheet=sheet,
            open_key=key,
            row=row,
            column=column,
            reason="planted by a test",
            value=value,
            remove=value is None,
        )
        for (table, sheet, key, row, column), value in figures.items()
    ]
    return apply_adjustments(ret, changed)[0]


def _return_of(figures: dict[Cell, float | str]) -> CanonicalReturn:
    """A return of these figures alone; a text is a grade's identifier."""
    rows = [
        (*cell, None if isinstance(held, str) else held, held if isinstance(held, str) else None)
        for cell, held in figures.items()
    ]
    frame = pl.DataFrame(
        rows,
        schema={
            **dict.fromkeys(("table", "sheet", "open_key", "row", "column"), pl.String),
            "value": pl.Float64,
            "text_value": pl.String,
        },
        orient="row",
    )
    return CanonicalReturn.from_frame(corporate_return().header, frame)


def _grade(grade: str, column: str) -> Cell:
    """A cell of OF 08.02's row for one obligor grade."""
    return ("OF08.02.01.01", "0012", None, grade, column)


def _all_grades(column: str) -> Cell:
    """The OF 08.01 cell those grades add up to."""
    return ("OF08.01.01.01", "0012", None, "0070", column)


def _checked(ret: CanonicalReturn) -> tuple[ReturnValidation, Triage]:
    validation = validate_return(ret, max_failures=None)
    return validation, triage(ret, validation)


def _broken(validation: ReturnValidation) -> set[tuple[str, str]]:
    assert validation.report is not None
    return {
        (result.rule_id, failure.place)
        for result in validation.report.results
        for failure in result.failures
    } | {(finding.code, finding.message) for finding in validation.structure}


def _consistent(**differences: object) -> CanonicalReturn:
    return two_template_return(ecai_columns=True, **differences)


def _only(groups: tuple[Group, ...]) -> Group:
    assert len(groups) == 1, [group.key for group in groups]
    return groups[0]


# =============================================================================
# The figure behind several breaks
# =============================================================================


def test_a_return_that_breaks_nothing_has_nothing_to_do() -> None:
    _, found = _checked(_consistent())

    assert found.groups == ()


def test_one_wrong_figure_is_one_thing_to_correct() -> None:
    ret = _with(_consistent(), {RWEA: 410_000.0})

    validation, found = _checked(ret)

    group = _only(found.groups)
    assert validation.report is not None
    assert group.kind == KIND_CORRECT
    assert group.figure is not None
    assert group.figure.cell == RWEA
    assert group.figure.value == 410_000.0
    assert group.figure.expected == 500_000.0
    assert len(group.rule_ids) > 1, "one break alone cannot say which figure is wrong"


@pytest.mark.parametrize(
    "planted",
    [
        pytest.param({RWEA: 410_000.0}, id="a total"),
        pytest.param({EXPOSURE: 1_100_000.0}, id="an exposure"),
        pytest.param({RWEA: 410_000.0, EXPOSURE: 1_100_000.0}, id="two figures"),
        pytest.param({SA_IN_OF02: 410_000.0}, id="a figure two templates share"),
        pytest.param({RWEA: None}, id="a figure left out"),
    ],
)
def test_making_the_correction_clears_every_break_it_names_and_makes_none(
    planted: dict[Cell, float | None],
) -> None:
    ret = _with(_consistent(), planted)
    before, found = _checked(ret)
    figures = [group.figure for group in found.of_kind(KIND_CORRECT) if group.figure]

    corrected = _with(
        ret,
        {cell: figure.expected for figure in figures for cell in (figure.cell, *figure.also)},
    )
    after = validate_return(corrected, max_failures=None)

    assert {figure.cell for figure in figures} == set(planted)
    named = {
        (item.rule_id, item.place) for group in found.of_kind(KIND_CORRECT) for item in group.breaks
    }
    assert {rule for rule, _ in named} == {rule for rule, _ in _broken(before)}
    assert _broken(after) == set()


def test_whichever_figure_is_wrong_no_other_is_named() -> None:
    """Every figure of the return in turn: the search names that one, or none."""
    ret = _consistent()
    named = 0

    for table, sheet, key, row, column, value in ret.facts.select(
        "table", "sheet", "open_key", "row", "column", "value"
    ).iter_rows():
        cell = (table, sheet, key, row, column)
        _, found = _checked(_with(ret, {cell: value + 77_000.0}))
        figures = [group.figure for group in found.of_kind(KIND_CORRECT) if group.figure]
        assert all(figure.cell == cell and figure.expected == value for figure in figures), (
            cell,
            figures,
        )
        named += len(figures)

    # So the loop above is not passing for want of a figure to look at.
    assert named > ret.facts.height / 4


def test_a_figure_left_out_is_named_with_the_value_the_rules_give_it() -> None:
    _, found = _checked(_with(_consistent(), {RWEA: None}))

    group = _only(found.groups)

    assert group.figure is not None
    assert group.figure.cell == RWEA
    assert group.figure.value is None
    assert group.figure.expected == 500_000.0


def test_a_figure_reported_two_ways_joins_the_breaks_it_is_behind() -> None:
    _, found = _checked(_with(_consistent(), {SA_IN_OF02: 410_000.0}))

    group = _only(found.groups)

    assert group.figure is not None
    assert group.figure.cell == SA_IN_OF02
    assert "STR007" in group.rule_ids


def test_a_figure_shown_in_two_templates_is_corrected_in_both() -> None:
    wrong = {SA_IN_OF02: 410_000.0, SA_IN_OF07: 410_000.0}

    _, found = _checked(_with(_consistent(), wrong))

    group = _only(found.of_kind(KIND_CORRECT))
    assert group.figure is not None
    assert {group.figure.cell, *group.figure.also} == set(wrong)


def test_a_figure_the_return_writes_once_is_corrected_once() -> None:
    """The rules read it in OF 02.00 too, where this return has no cell to correct."""
    ret = _with(_consistent(shared_figure=SHARED_IN_SA), {SA_IN_OF07: 410_000.0})

    _, found = _checked(ret)

    group = _only(found.of_kind(KIND_CORRECT))
    assert group.figure is not None
    assert (group.figure.cell, group.figure.also) == (SA_IN_OF07, ())


def test_one_break_names_no_figure() -> None:
    """Its total and each class it adds up could all be the wrong one."""
    ret = geographical_return(overlaid={("FR", "0010"): 7_000.0})

    _, found = _checked(ret)

    assert found.of_kind(KIND_CORRECT) == ()
    group = _only(found.of_kind(KIND_CHECK))
    assert group.rule_ids == ("boe_b0730",)


def test_figures_that_explain_the_same_breaks_equally_are_not_named() -> None:
    """Two rules add the same grade up to the same total: either could be the wrong one."""
    ret = _return_of(
        {
            _all_grades("0020"): 90_000.0,
            _all_grades("0090"): 100_000.0,
            _grade("1", "0005"): "1",
            _grade("1", "0020"): 90_000.0,
            _grade("1", "0090"): 90_000.0,
        }
    )

    _, found = _checked(ret)

    reading = {item.rule_id for item in found.breaks if item.reads(_all_grades("0090"))}
    assert len(reading) > 1, "one break would not have been enough to name a figure anyway"
    assert found.of_kind(KIND_CORRECT) == ()


def test_values_that_only_rounding_allowances_bring_together_do_not_agree() -> None:
    """Two errors a few thousand each: one grade's part, and another grade's total.

    Every break allows 1,500 for rounding. Taken alone that lets values which
    have nothing to do with each other pass for one, and neither error is found.
    """
    ret = _return_of(
        {
            _all_grades("0280"): 30_900.0,
            _all_grades("0282"): 30_900.0,
            _grade("3", "0005"): "3",
            _grade("3", "0280"): 14_400.0,
            _grade("3", "0282"): 8_462.97,
            _grade("4", "0005"): "4",
            _grade("4", "0280"): 21_459.09,
            _grade("4", "0282"): 16_500.0,
        }
    )

    _, found = _checked(ret)

    named = {
        group.figure.cell: group.figure.expected
        for group in found.of_kind(KIND_CORRECT)
        if group.figure
    }
    assert named == {_grade("3", "0282"): 14_400.0, _grade("4", "0280"): 16_500.0}


def test_a_value_that_would_break_another_rule_is_not_offered() -> None:
    """Every figure has the wrong sign but one; agreeing with them breaks ``x >= 0`` again."""
    ret = _consistent()
    negated = {
        (table, sheet, key, row, column): -value
        for table, sheet, key, row, column, value in ret.facts.select(
            "table", "sheet", "open_key", "row", "column", "value"
        ).iter_rows()
        if value
    }

    _, found = _checked(_with(ret, {**negated, EXPOSURE: 1_000_000.0}))

    assert found.breaks
    assert found.of_kind(KIND_CORRECT) == ()


def test_the_search_stops_at_its_limit_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(figure_search, "MAX_EVALUATIONS", 0)

    _, found = _checked(_with(_consistent(), {RWEA: 410_000.0}))

    assert found.of_kind(KIND_CORRECT) == ()
    assert found.untried > 0
    assert found.breaks


# =============================================================================
# Every other break
# =============================================================================


def test_every_break_is_in_one_group_with_the_severity_the_validation_gave_it() -> None:
    ret = _with(
        _consistent(), {RWEA: 410_000.0, (OWN_FUNDS_TABLE, None, None, "0010", "0010"): 9.0}
    )

    validation, found = _checked(ret)

    assert validation.report is not None
    counted = {
        (result.rule_id, result.severity): result.unsatisfied
        for result in validation.report.results
        if result.status == "FAIL"
    }
    shown: dict[tuple[str, str], int] = {}
    for item in found.breaks:
        key = (item.rule_id, item.severity)
        shown[key] = shown.get(key, 0) + 1
    assert shown == counted


def test_a_break_keeps_its_place_among_the_rule_s_failures() -> None:
    """The review filter hides breaks by that position, so it has to be the same one."""
    ret = geographical_return(overlaid={("FR", "0010"): 7_000.0, ("GB", "0090"): 9_000.0})

    validation, found = _checked(ret)

    assert validation.report is not None
    results = {result.rule_id: result for result in validation.report.results}
    assert len(found.breaks) > 1
    for item in found.breaks:
        assert results[item.rule_id].failures[item.occurrence].place == item.place


def test_a_warning_with_no_figure_behind_it_is_to_be_explained() -> None:
    _, found = _checked(_consistent(other_risk=1_000_000.0))

    group = _only(found.groups)

    assert (group.kind, group.rule_ids) == (KIND_EXPLAIN, ("boe_b1092",))
    assert not group.is_error


def test_a_break_the_register_explains_is_under_its_issue() -> None:
    """An expected loss above the exposure, which PI-04 says a correct return can report."""
    ret = _return_of(
        {
            _grade("1", "0005"): 0.01,
            _grade("1", "0020"): 90_000.0,
            _grade("1", "0280"): 95_000.0,
        }
    )

    _, found = _checked(ret)

    group = _only(tuple(g for g in found.of_kind(KIND_RULE) if g.issue_id == "PI-04"))
    assert group.rule_ids == ("boe_b0395",)
    assert group.figure is None


def test_something_the_taxonomy_does_not_accept_is_its_own_group() -> None:
    ret = _with(_consistent(), {(TABLE, CORPORATES, None, "0010", "9999"): 1.0})

    validation, found = _checked(ret)

    group = _only(found.of_kind(KIND_STRUCTURE))
    assert group.finding == validation.structure[0]
    assert [cell.column for cell in group.breaks[0].cells] == ["9999"]


def test_what_can_be_filed_and_looks_wrong_is_to_be_double_checked() -> None:
    # Arrange — a ratio of 45 is 4,500%; no published rule reads the cell.
    ret = _return_of({DOUBTED_CELL: 45.0})

    # Act
    validation, found = _checked(ret)

    # Assert
    group = _only(found.of_kind(KIND_RECHECK))
    assert group.finding == validation.advisories[0]
    assert (group.rule_ids, group.is_error) == ((FINDING_PERCENTAGE_SCALE,), False)
    assert group.anchor == DOUBTED_CELL
    assert validation.is_submittable


def test_a_date_outside_the_release_is_to_be_double_checked() -> None:
    ret = _consistent()
    early = replace(ret, header=replace(ret.header, reference_date=date(2020, 3, 31)))

    validation = validate_return(early, taxonomy="4.1.1", max_failures=None)
    group = _only(triage(early, validation).of_kind(KIND_RECHECK))

    assert group.rule_ids == (FINDING_REFERENCE_DATE_OUTSIDE_RELEASE,)
    assert group.anchor is None


def test_showing_errors_only_hides_what_is_to_be_double_checked() -> None:
    validation, found = _checked(_return_of({DOUBTED_CELL: 45.0}))

    assert found.reviewed(validation, ReviewFilter(hide_zero_null=True)).count(KIND_RECHECK) == 1
    assert found.reviewed(validation, ReviewFilter(errors_only=True)).groups == ()


def test_the_review_filter_hides_the_breaks_it_hides_everywhere() -> None:
    validation, found = _checked(_consistent(other_risk=1_000_000.0))

    reviewed = found.reviewed(validation, ReviewFilter(errors_only=True))

    assert found.groups
    assert reviewed.groups == ()


def test_a_return_of_every_country_is_triaged_in_a_moment() -> None:
    """600 breaks of one rule: the work grows with the breaks, not with their square."""
    codes = country_codes(200)
    ret = geographical_return(
        codes, overlaid={(code, column): 5_000.0 for code in codes for column in ("0010", "0090")}
    )

    _, found = _checked(ret)

    group = _only(found.groups)
    assert len(group.breaks) > 400
    assert found.untried == 0


def test_the_groups_have_names_an_address_can_keep() -> None:
    ret = _with(_consistent(), {RWEA: 410_000.0})

    keys = [group.key for group in _checked(ret)[1].groups]

    assert keys == [group.key for group in _checked(ret)[1].groups]
    assert _checked(ret)[1].group(keys[0]) is not None
    assert VALID_LEI not in "".join(keys)


# =============================================================================
# The breaks by the cell, the sheet and the name a page asks for
# =============================================================================


def test_every_cell_a_break_reads_is_marked_with_it() -> None:
    _, found = _checked(_with(_consistent(), {RWEA: 410_000.0}))

    marks = found.marks()

    assert set(marks) == {figure_search.coordinates(a) for i in found.breaks for a in i.cells}
    assert marks[RWEA].breaks == found.breaks
    assert {cell for cell, mark in marks.items() if mark.figure} == {RWEA}


def test_a_cell_read_by_breaks_of_two_kinds_is_marked_with_the_first_to_deal_with() -> None:
    first = Break("a", "ERROR", 0, cells=(CellAddress(*SA_IN_OF07),))
    second = Break("b", "WARNING", 0, cells=(CellAddress(*SA_IN_OF07),))
    found = Triage(
        groups=(Group("one", KIND_EXPLAIN, (second,)), Group("two", KIND_CHECK, (first,)))
    )

    mark = found.marks()[SA_IN_OF07]

    assert mark.kind == KIND_CHECK
    assert mark.breaks == (second, first)


def test_a_sheet_counts_a_break_once_however_many_of_its_cells_it_reads() -> None:
    _, found = _checked(_with(_consistent(), {RWEA: 410_000.0}))
    corporates = (TABLE, CORPORATES, None)

    assert found.sheets()[corporates] == len(found.on_sheet(corporates).breaks)
    assert found.sheets()[corporates] == len(found.breaks)


def test_a_sheet_no_break_reads_has_none() -> None:
    _, found = _checked(_with(_consistent(), {RWEA: 410_000.0}))

    assert found.on_sheet((OWN_FUNDS_TABLE, None, None)).groups == ()


def test_a_name_in_an_address_is_a_group_or_one_break() -> None:
    _, found = _checked(_with(_consistent(), {RWEA: 410_000.0}))
    group = _only(found.groups)

    assert found.named(group.key) == group.breaks
    assert found.named(group.breaks[1].key) == (group.breaks[1],)
    assert found.named("no such break") == ()


def test_the_figures_to_correct_lead_back_to_their_group() -> None:
    wrong = {SA_IN_OF02: 410_000.0, SA_IN_OF07: 410_000.0}
    _, found = _checked(_with(_consistent(), wrong))

    assert set(found.figures) == set(wrong)
    assert {found.correcting(cell) for cell in wrong} == {_only(found.groups)}
    assert found.correcting(RWEA) is None
