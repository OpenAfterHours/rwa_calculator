"""
Comparing two returns: what differs, and which side the evidence points at.

Every return is a few real PRA001 cells (``compare_builders``), judged by the
packaged rule book, so the findings rest on the Bank's own rules rather than on
synthetic ones written to agree with this code. Each test changes one thing
between the two returns and asserts the finding that one change produces — and
the first asserts that nothing at all is found when nothing differs, because a
comparison that finds something on every pair carries no information.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

import polars as pl
import pytest

from compare_builders import (
    CORPORATES,
    HEADER,
    OWN_FUNDS_CELLS,
    OWN_FUNDS_TABLE,
    TABLE,
    corporate_return,
    own_funds_return,
    unreported_return,
)
from rwa_filer.boe.deny import DENY_DOWNGRADED, DenyEntry, DenyList
from rwa_filer.boe.engine import CellAddress, Evaluation
from rwa_filer.model import COORDINATE_COLUMNS, CanonicalReturn
from rwa_filer.readers import SourceReading
from rwa_filer.release import resolve_release
from rwa_filer.validate.checker import Finding
from rwa_filer.validate.structure import check_structure
from rwa_filer.workflow.compare import ReturnComparison, compare_returns
from rwa_filer.workflow.explain import (
    CATEGORY_MATERIAL,
    CATEGORY_ROUNDING,
    CATEGORY_SAME,
    CATEGORY_SCOPE,
    CATEGORY_ZERO_OR_BLANK,
    KIND_CALCULATION,
    KIND_DOES_NOT_ADD_UP,
    KIND_ONE_SIDED,
    KIND_RULE_ONLY,
    KIND_UNEXPECTED_ZERO,
    POINTS_AT_INPUTS,
    SIDE_BASELINE,
    SIDE_CANDIDATE,
    STANDING_BREAKS,
    STANDING_HOLDS,
    Cell,
    Names,
    explain_differences,
)

#: The 4.1.1 deny list switches boe_b0710 off at the Bank's gateway from 19 October 2026.
BEFORE_B0710_OFF = date(2026, 10, 18)
B0710_OFF = date(2026, 10, 19)


def compare(
    baseline: dict[str, object],
    candidate: dict[str, object],
    *,
    submission_date: date | None = None,
) -> ReturnComparison:
    """Compare two corporates returns built from ``corporate_return`` keyword arguments."""
    readings = []
    for differences in (baseline, candidate):
        ret = corporate_return(**differences)
        pack = resolve_release(ret.header.module).pack
        assert check_structure(ret, pack) == [], "the fixture must be a valid PRA001 return"
        readings.append(SourceReading(ret=ret))
    return compare_returns(
        *readings, names=Names("the old system", "rwa-filer"), submission_date=submission_date
    )


def kinds(comparison: ReturnComparison) -> list[str]:
    return [item.kind for item in comparison.findings]


# ---------------------------------------------------------------------------
# Nothing differs
# ---------------------------------------------------------------------------


def test_two_identical_returns_are_equivalent_and_find_nothing() -> None:
    comparison = compare({}, {})

    assert comparison.is_equivalent
    assert comparison.findings == ()
    assert set(comparison.counts()) >= {CATEGORY_SAME}
    assert comparison.counts()[CATEGORY_SAME] == comparison.cells.height


def test_rules_both_returns_break_are_shared_and_not_a_finding() -> None:
    """Neither return fills OF 07.00 cols 0160-0190, so boe_b0710 breaks in both.

    On a day the Bank's gateway still runs it: the deny list switches it off later.
    """
    comparison = compare({}, {}, submission_date=BEFORE_B0710_OFF)

    assert "boe_b0710" in comparison.shared_breaks
    assert comparison.is_equivalent


# ---------------------------------------------------------------------------
# The Bank's validations deny list
# ---------------------------------------------------------------------------


def test_a_rule_the_gateway_does_not_run_on_the_submission_date_is_not_compared() -> None:
    """From 19 October 2026 the deny list switches boe_b0710 off: it judges neither return."""
    comparison = compare({}, {}, submission_date=B0710_OFF)

    assert "boe_b0710" not in comparison.shared_breaks
    assert "boe_b0710" in comparison.switched_off
    assert comparison.submission_date == B0710_OFF


def test_a_rule_the_gateway_still_runs_is_not_listed_as_switched_off() -> None:
    comparison = compare({}, {}, submission_date=BEFORE_B0710_OFF)

    assert comparison.switched_off == ()


def test_a_rule_the_deny_list_downgrades_is_still_compared() -> None:
    """A downgraded rule still runs at the gateway, as a warning: a break is still a break."""
    entry = DenyEntry(
        rule_id="boe_b0713",
        module="PRA001",
        deny_type=DENY_DOWNGRADED,
        date_applied=BEFORE_B0710_OFF,
        known_issue=None,
    )
    ret = corporate_return()
    release = resolve_release(ret.header.module)
    downgraded = replace(release, deny_list=DenyList(release=release.version, entries=(entry,)))
    reading = SourceReading(ret=ret, release=downgraded)

    comparison = compare_returns(reading, reading, submission_date=BEFORE_B0710_OFF)

    assert "boe_b0713" in comparison.shared_breaks
    assert "boe_b0713" not in comparison.switched_off


def test_the_record_says_which_day_the_gateway_was_judged_for() -> None:
    record = compare({}, {}, submission_date=B0710_OFF).as_record()

    assert record["submission_date"] == "2026-10-19"
    assert "boe_b0710" in record["switched_off"]


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


def test_figures_within_the_accuracy_both_files_state_are_rounding() -> None:
    """Both state thousands (decimals -3): each is good to 500, so 400 apart is the same."""
    comparison = compare({"decimals": -3}, {"decimals": -3, "nudge": 400.0})

    assert comparison.counts()[CATEGORY_ROUNDING] == 4
    assert comparison.counts()[CATEGORY_MATERIAL] == 0
    assert comparison.is_equivalent


def test_figures_beyond_the_stated_accuracy_are_material() -> None:
    comparison = compare({"decimals": -3}, {"decimals": -3, "nudge": 1_200.0})

    assert comparison.counts()[CATEGORY_MATERIAL] > 0
    assert not comparison.is_equivalent


def test_figures_that_state_no_accuracy_are_exact_unless_a_tolerance_is_given() -> None:
    readings = [
        SourceReading(ret=corporate_return()),
        SourceReading(ret=corporate_return(nudge=0.4)),
    ]

    exact = compare_returns(*readings)
    tolerant = compare_returns(*readings, tolerance=1.0)

    assert exact.counts()[CATEGORY_MATERIAL] > 0
    assert tolerant.counts()[CATEGORY_MATERIAL] == 0


def test_a_zero_against_a_blank_that_no_rule_minds_is_not_a_difference() -> None:
    """Col 0235 = 0 where the other return leaves it empty; boe_b0703 holds either way."""
    comparison = compare({"ecai_columns": True}, {"ecai_columns": True})
    baseline_only = compare({}, {})

    assert comparison.is_equivalent
    assert baseline_only.counts()[CATEGORY_ZERO_OR_BLANK] == 0


def test_a_template_only_one_return_reports_is_scope_and_not_equivalent() -> None:
    """The candidate declares OF 09.01 reported, with no facts: every cell of it is zero."""
    comparison = compare({}, {"indicators": {"OF07.00.01": True, "OF09.01.01": True}})

    assert comparison.indicators == {"OF09.01.01": (None, True)}
    assert not comparison.is_equivalent


def test_cells_of_a_template_the_other_return_does_not_report_are_scope() -> None:
    """The baseline declares OF 07.00 not reported: everything the candidate has there is scope."""
    baseline = SourceReading(ret=unreported_return({"OF07.00.01": False}))

    comparison = compare_returns(baseline, SourceReading(ret=corporate_return()))

    assert comparison.counts()[CATEGORY_SCOPE] == comparison.cells.height > 0
    assert comparison.indicators == {"OF07.00.01": (False, True)}


def test_a_fact_the_reader_could_not_place_is_kept_and_not_equivalent() -> None:
    """A fact with no cell in the module is in neither return to the Bank: say so, never drop it."""
    unplaced = Finding("XBR001", "ERROR", "1 fact(s) are not data points", "", "XBR001", "", "")
    baseline = SourceReading(ret=corporate_return(), findings=(unplaced,))

    comparison = compare_returns(baseline, SourceReading(ret=corporate_return()))

    assert comparison.baseline_unplaced == (unplaced,)
    assert not comparison.is_equivalent


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


def test_a_figure_in_another_row_is_one_finding_that_points_at_the_inputs() -> None:
    """50% in the old system, 75% in rwa-filer: one exposure, two calculations."""
    comparison = compare({"risk_weight_row": "0200"}, {"risk_weight_row": "0220"})

    (finding,) = comparison.findings
    assert (finding.kind, finding.points_at) == (KIND_CALCULATION, POINTS_AT_INPUTS)
    (move,) = finding.moves
    assert (move.table, move.sheet, move.baseline_row, move.candidate_row) == (
        TABLE,
        CORPORATES,
        "0200",
        "0220",
    )
    assert move.amount == 1_000_000
    assert set(move.columns) >= {"0010", "0150", "0200"}


def test_a_move_between_rate_rows_is_checked_against_the_column_that_applies_the_rate() -> None:
    """1,000,000 x (75% - 50%) is the 250,000 the RWEA column moved: the move explains it."""
    comparison = compare({"risk_weight_row": "0200"}, {"risk_weight_row": "0220"})

    check = comparison.findings[0].rate_check
    assert check is not None
    assert (check.column, check.implied, check.observed, check.consistent) == (
        "0220",
        250_000,
        250_000,
        True,
    )


def test_every_differing_cell_of_a_consistent_difference_is_in_its_one_finding() -> None:
    comparison = compare({"risk_weight_row": "0200"}, {"risk_weight_row": "0220"})

    material = comparison.cells.filter(comparison.cells["category"] == CATEGORY_MATERIAL)
    assert material.height > 2, "a move touches several cells, or this test proves nothing"
    assert material["finding"].to_list() == [1] * material.height


def test_a_total_that_does_not_add_up_in_one_return_points_at_that_return() -> None:
    """The old system adds 50,000 to the RWEA total and to nothing it is the sum of."""
    comparison = compare({"total_overlay": 50_000.0}, {})

    (finding,) = comparison.findings
    assert (finding.kind, finding.points_at, finding.gap) == (
        KIND_DOES_NOT_ADD_UP,
        SIDE_BASELINE,
        50_000,
    )
    (part,) = finding.breakdown
    assert (part.cell, part.delta, part.explained, part.unexplained) == (
        (TABLE, CORPORATES, None, "0010", "0220"),
        -50_000,
        0,
        -50_000,
    )
    assert {rule.baseline for rule in finding.rules} == {STANDING_BREAKS}
    assert {rule.candidate for rule in finding.rules} == {STANDING_HOLDS}


def test_a_column_only_one_return_fills_points_at_the_return_whose_rules_break() -> None:
    """rwa-filer leaves col 0230 empty and breaks boe_b0703; the old system fills it."""
    comparison = compare({"ecai_columns": True}, {})

    (finding,) = comparison.findings
    assert (finding.kind, finding.points_at) == (KIND_ONE_SIDED, SIDE_CANDIDATE)
    assert {cell[4] for cell in finding.cells} == {"0230"}
    assert [(r.rule_id, r.baseline, r.candidate) for r in finding.rules] == [
        ("boe_b0703", STANDING_HOLDS, STANDING_BREAKS)
    ]


def test_a_zero_the_bank_expects_left_empty_points_at_the_return_that_files_it() -> None:
    comparison = compare({"zero_where_empty": True}, {})

    (finding,) = comparison.findings
    assert (finding.kind, finding.points_at) == (KIND_UNEXPECTED_ZERO, SIDE_BASELINE)
    assert finding.cells == ((TABLE, CORPORATES, None, "0140", "0010"),)
    assert "boe_b0441" in {rule.rule_id for rule in finding.rules}


def test_several_differences_at_once_are_each_found_and_every_material_cell_is_explained() -> None:
    comparison = compare(
        {"risk_weight_row": "0200", "ecai_columns": True, "zero_where_empty": True},
        {"risk_weight_row": "0220"},
    )

    assert kinds(comparison) == [KIND_CALCULATION, KIND_ONE_SIDED, KIND_UNEXPECTED_ZERO]
    material = comparison.cells.filter(comparison.cells["category"] == CATEGORY_MATERIAL)
    assert material["finding"].null_count() == 0
    placed = [cell for item in comparison.findings for cell in item.cells]
    assert len(placed) == len(set(placed)), "a cell is in one finding only"


def test_findings_are_numbered_in_the_order_they_are_listed() -> None:
    comparison = compare({"ecai_columns": True, "zero_where_empty": True}, {})

    assert [item.number for item in comparison.findings] == list(
        range(1, len(comparison.findings) + 1)
    )


def test_findings_name_the_two_returns_as_the_caller_does() -> None:
    comparison = compare({"total_overlay": 50_000.0}, {})

    assert comparison.findings[0].title.startswith("In the old system,")


# ---------------------------------------------------------------------------
# A table with no sheets
# ---------------------------------------------------------------------------


def test_a_cell_reported_twice_is_compared_by_the_copy_that_differs() -> None:
    """The last copy agreeing with the other return does not make the first one agree."""
    # Arrange
    sound = corporate_return()
    figure = sound.facts.filter(pl.col("value").is_not_null()).head(1)
    twice = replace(
        sound,
        facts=pl.concat([figure.with_columns(pl.col("value") + 1_000_000.0), sound.facts]),
    )

    # Act
    comparison = compare_returns(SourceReading(ret=sound), SourceReading(ret=twice))

    # Assert
    assert not comparison.is_equivalent
    assert comparison.cells.filter(pl.col("category") == CATEGORY_MATERIAL).height == 1


def test_one_return_written_two_ways_is_equivalent() -> None:
    """Codes without their zeros, members by qualified name, rows of the filer's own numbering.

    A fact table and an XBRL file of the same return write all three
    differently, and each used to be a cell only one of them reported.
    """
    # Arrange
    desk = [
        ("OF24.03.01.06", None, None, "{row}", "0001", None, "Rates"),
        ("OF24.03.01.06", None, None, "{row}", "0020", 125.0, None),
        ("OF09.01.01.01", None, "{gb}", "{total}", "0010", 80.0, None),
    ]

    def written(row: str, gb: str, total: str) -> SourceReading:
        named = {"{row}": row, "{gb}": gb, "{total}": total}
        frame = pl.DataFrame(
            [tuple(named.get(cell, cell) for cell in fact) for fact in desk],
            schema=[*COORDINATE_COLUMNS, "value", "text_value"],
            orient="row",
        )
        return SourceReading(ret=CanonicalReturn.from_frame(HEADER, frame))

    # Act
    comparison = compare_returns(
        written("line 7", "eba_GA:GB", "170"), written("Rates", "GB", "0170")
    )

    # Assert
    assert comparison.is_equivalent
    assert set(comparison.cells["category"]) == {CATEGORY_SAME}
    assert comparison.cells.height == len(desk)


def test_returns_that_differ_only_in_a_table_with_no_sheets_are_compared() -> None:
    """Own funds has no sheet axis: every differing cell's sheet is empty.

    The escape this closes: the differing cells were put in a frame whose
    ``sheet`` column, all empty, had no type, and joining it to the taxonomy's
    cells raised - on any resubmission whose changes were all in such a table.
    """
    # Arrange
    readings = [
        SourceReading(ret=own_funds_return(amount)) for amount in (1_000_000.0, 1_500_000.0)
    ]
    pack = resolve_release(readings[0].ret.header.module).pack
    table = pack.table(OWN_FUNDS_TABLE)
    assert table is not None, f"{OWN_FUNDS_TABLE} is not in the pack"
    assert table.fixed_axis is None, (
        f"{OWN_FUNDS_TABLE} has gained a sheet axis - this no longer tests a table without one"
    )
    assert table.open_axis is None, (
        f"{OWN_FUNDS_TABLE} has gained a sheet axis - this no longer tests a table without one"
    )
    for reading in readings:
        assert check_structure(reading.ret, pack) == [], "the fixture must be a valid return"

    # Act
    comparison = compare_returns(*readings)

    # Assert
    (finding,) = comparison.findings
    assert (finding.kind, finding.points_at) == (KIND_CALCULATION, POINTS_AT_INPUTS)
    assert set(finding.cells) == {
        (OWN_FUNDS_TABLE, None, None, row, column) for row, column in OWN_FUNDS_CELLS
    }
    assert comparison.counts()[CATEGORY_MATERIAL] == len(OWN_FUNDS_CELLS)


# ---------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "baseline", [{}, {"risk_weight_row": "0220", "ecai_columns": True, "total_overlay": 1.0}]
)
def test_the_record_is_json_ready_and_carries_the_verdict(baseline: dict[str, object]) -> None:
    comparison = compare(baseline, {})

    record = json.loads(json.dumps(comparison.as_record()))

    assert record["equivalent"] is comparison.is_equivalent
    assert len(record["findings"]) == len(comparison.findings)
    assert record["counts"] == comparison.counts()


# ---------------------------------------------------------------------------
# A rule that breaks in one return only
# ---------------------------------------------------------------------------


def test_declaring_a_template_and_leaving_it_empty_breaks_its_ties_in_that_return() -> None:
    """OF 09.01 reported empty: its corporates row is 0 where OF 07.00 says 1,000,000."""
    comparison = compare({}, {"indicators": {"OF07.00.01": True, "OF09.01.01": True}})

    assert comparison.findings, "a template that breaks the Bank's ties must be found"
    assert {item.points_at for item in comparison.findings} == {SIDE_CANDIDATE}
    assert {item.kind for item in comparison.findings} == {KIND_DOES_NOT_ADD_UP}
    assert "boe_b0222" in {rule.rule_id for item in comparison.findings for rule in item.rules}


def _evaluation(rule_id: str, *, holds: bool, cell: Cell) -> Evaluation:
    return Evaluation(
        rule_id=rule_id,
        place=(("r", cell[3]),),
        holds=holds,
        relation="<=",
        left=(CellAddress(*cell),),
    )


def test_a_rule_broken_in_one_return_that_no_finding_explains_is_still_a_finding() -> None:
    """The safety net: a one-sided break is never dropped for want of a differing cell."""
    cell: Cell = (TABLE, CORPORATES, None, "0010", "0220")
    pack = resolve_release("PRA001").pack

    findings = explain_differences(
        {},
        [_evaluation("boe_x", holds=True, cell=cell)],
        [_evaluation("boe_x", holds=False, cell=cell)],
        pack,
    )

    (finding,) = findings
    assert (finding.kind, finding.points_at) == (KIND_RULE_ONLY, SIDE_CANDIDATE)
    assert "No differing cell is behind it" in finding.detail


def test_a_rule_broken_in_both_returns_at_different_places_is_not_one_sided() -> None:
    """A figure moved to another row takes its break with it: the rule breaks in both."""
    first: Cell = (TABLE, CORPORATES, None, "0200", "0220")
    second: Cell = (TABLE, CORPORATES, None, "0220", "0220")
    pack = resolve_release("PRA001").pack

    findings = explain_differences(
        {},
        [_evaluation("boe_x", holds=False, cell=first)],
        [_evaluation("boe_x", holds=False, cell=second)],
        pack,
    )

    assert findings == ()
