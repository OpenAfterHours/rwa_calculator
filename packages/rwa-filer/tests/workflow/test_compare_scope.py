"""
A comparison limited to chosen templates: what is compared, what is left out, and what is said.

Pipeline position:
    two returns  ->  compare_returns(templates=[...])
        ->  scope.resolve_templates / restrict_return / rules_within
        ->  ReturnComparison(scope=ComparisonScope)

What is pinned, on real PRA001 cells and the packaged rule book:

- A name a person types ("OF 07.00") is the taxonomy's own template code, and a
  name the module does not have is refused, never compared as nothing.
- Only the named templates' cells, filing declarations and rules decide the
  verdict: a difference, or a template only one return files, outside them no
  longer makes the pair different — and one inside them still does.
- A rule that also reads a template outside the scope judges neither return.
  Left to run on the cut-down returns it would read the missing template as
  unreported, and a rule its publisher gates on one template alone would then
  BREAK in both, although it holds in both returns as filed.
- A figure two templates show is one fact of the file. It is compared in the
  template compared whichever template's cell it was written in, and a
  difference in it is a difference there.
- The verdict says what it covers, and two returns are never called
  equivalent in a template neither of them reports.

References:
- rwa_filer.workflow.scope — the scope, and why its unit is the template
- tests/workflow/test_compare.py — the comparison itself, on whole returns
"""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING

import polars as pl
import pytest

from compare_builders import (
    OWN_FUNDS_SA,
    OWN_FUNDS_TABLE,
    SA_TOTAL,
    SHARED_IN_OWN_FUNDS,
    SHARED_IN_SA,
    TABLE,
    TOTAL_SHEET,
    two_template_return,
)
from rwa_filer.boe.catalogue import Rule, RuleBook
from rwa_filer.boe.engine import STATUS_FAIL, STATUS_PASS, evaluate_rules
from rwa_filer.readers import SourceReading
from rwa_filer.release import resolve_release
from rwa_filer.validate.checker import Finding
from rwa_filer.validate.structure import check_structure
from rwa_filer.workflow.compare import compare_returns, render_text
from rwa_filer.workflow.explain import (
    CATEGORY_MATERIAL,
    CATEGORY_SAME,
    CATEGORY_SCOPE,
    KIND_CALCULATION,
    KIND_ONE_SIDED,
    Names,
)
from rwa_filer.workflow.scope import (
    ComparisonScope,
    resolve_templates,
    restrict_return,
    rules_within,
    template_tables,
)

if TYPE_CHECKING:
    from rwa_filer.model import CanonicalReturn
    from rwa_filer.workflow.compare import ReturnComparison

SA = "OF07.00.01"
OWN_FUNDS = "OF02.00.01"
GEOGRAPHICAL = "OF09.01.01"
NAMES = Names("the old system", "rwa-filer")


def reading(**differences: object) -> SourceReading:
    """One two-template return, checked to be a valid PRA001 return."""
    ret = two_template_return(**differences)
    pack = resolve_release(ret.header.module).pack
    assert check_structure(ret, pack) == [], "the fixture must be a valid PRA001 return"
    return SourceReading(ret=ret)


def compare(
    baseline: dict[str, object],
    candidate: dict[str, object],
    templates: list[str] | None = None,
) -> ReturnComparison:
    return compare_returns(
        reading(**baseline), reading(**candidate), names=NAMES, templates=templates
    )


def tables(comparison: ReturnComparison) -> set[str]:
    return set(comparison.cells["table"].unique().to_list())


# ---------------------------------------------------------------------------
# The names a person types
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "written", ["OF 07.00", "of07.00", " OF 07.00 ", "OF07.00.01", "OF07.00.01.02", "OF_07.00"]
)
def test_a_template_is_named_as_a_person_writes_it(written: str) -> None:
    """The template, its filing indicator, or any one of its tables: all are OF 07.00."""
    pack = resolve_release("PRA001").pack

    assert resolve_templates(pack, [written]) == (SA,)


def test_several_names_may_be_given_together_or_separated_by_commas() -> None:
    pack = resolve_release("PRA001").pack

    assert resolve_templates(pack, ["OF 07.00,OF 02.00", "OF 07.00"]) == (OWN_FUNDS, SA)


def test_a_name_that_several_templates_begin_with_takes_them_all() -> None:
    """OF 16.00 is filed under four filing indicators: naming it means all four."""
    pack = resolve_release("PRA001").pack
    family = tuple(code for code in pack.filing_indicators if code.startswith("OF16.00."))
    assert len(family) > 1, "OF 16.00 is one filing indicator now: this proves nothing"

    assert resolve_templates(pack, ["OF 16.00"]) == family


def test_a_template_named_exactly_is_not_widened_to_those_that_begin_with_it() -> None:
    """Where one template's code begins another's, the name written in full means that one."""
    pack = SimpleNamespace(
        filing_indicators=("T_08.05", "T_08.05.1", "T_08.06"),
        tables={},
        info=SimpleNamespace(module="TST", version="1"),
    )

    assert resolve_templates(pack, ["T 08.05"]) == ("T_08.05",)
    assert resolve_templates(pack, ["T 08"]) == ("T_08.05", "T_08.05.1", "T_08.06")


def test_a_template_the_module_does_not_have_is_refused_with_the_one_meant() -> None:
    """C 07.00 is the CRR name; in PRA001 the template is OF 07.00, and the refusal says so."""
    pack = resolve_release("PRA001").pack

    with pytest.raises(ValueError, match=r"PRA001 .* has no template 'C 07\.00'.*OF07\.00\.01"):
        resolve_templates(pack, ["C 07.00"])


# ---------------------------------------------------------------------------
# What is compared, and what is left out
# ---------------------------------------------------------------------------


def test_a_difference_outside_the_templates_compared_does_not_make_the_pair_different() -> None:
    """The two agree on OF 07.00; rwa-filer's total risk exposure amount is 250,000 higher."""
    whole = compare({}, {"other_risk": 250_000.0})
    scoped = compare({}, {"other_risk": 250_000.0}, ["OF 07.00"])

    assert not whole.is_equivalent, "the fixture must differ somewhere, or this proves nothing"
    assert OWN_FUNDS_TABLE in tables(whole)
    assert scoped.is_equivalent
    assert tables(scoped) == {TABLE}
    assert scoped.scope == ComparisonScope(
        templates=(SA,), left_out=(OWN_FUNDS,), rules_not_run=scoped.scope.rules_not_run
    )


def test_a_difference_inside_the_templates_compared_is_still_found() -> None:
    scoped = compare({"risk_weight_row": "0200"}, {"risk_weight_row": "0220"}, ["OF 07.00"])

    assert scoped.findings, "a different risk weight must be a finding"
    assert {finding.kind for finding in scoped.findings} == {KIND_CALCULATION}
    assert {cell[0] for finding in scoped.findings for cell in finding.cells} == {TABLE}
    assert scoped.counts()[CATEGORY_MATERIAL] > 0
    assert not scoped.is_equivalent


def test_a_template_only_one_return_files_outside_the_scope_is_not_a_difference() -> None:
    """The old system files own funds too; rwa-filer files OF 07.00 alone."""
    whole = compare({}, {"own_funds": False})
    scoped = compare({}, {"own_funds": False}, ["OF 07.00"])

    assert whole.indicators == {OWN_FUNDS: (True, None)}
    assert whole.counts()[CATEGORY_SCOPE] > 0
    assert scoped.indicators == {}
    assert scoped.counts()[CATEGORY_SCOPE] == 0
    assert scoped.is_equivalent


def test_a_template_in_scope_that_only_one_return_files_is_a_difference() -> None:
    scoped = compare({}, {"own_funds": False}, ["OF 02.00"])

    assert scoped.indicators == {OWN_FUNDS: (True, None)}
    assert not scoped.is_equivalent


def test_two_returns_are_never_called_equivalent_in_a_template_neither_reports() -> None:
    """An empty comparison would otherwise find nothing to explain and say EQUIVALENT."""
    with pytest.raises(ValueError, match=rf"neither return reports {GEOGRAPHICAL}"):
        compare({}, {}, ["OF 07.00", "OF 09.01"])


def test_a_template_declared_not_reported_by_both_is_not_compared_either() -> None:
    unreported = replace(two_template_return(), indicators={SA: True, OWN_FUNDS: False})
    pair = [SourceReading(ret=unreported), SourceReading(ret=unreported)]

    with pytest.raises(ValueError, match=rf"neither return reports {OWN_FUNDS}"):
        compare_returns(*pair, templates=["OF 02.00"])


def test_no_templates_named_is_the_whole_return() -> None:
    whole = compare({}, {"other_risk": 250_000.0})

    for nothing in (None, [], ()):
        unscoped = compare({}, {"other_risk": 250_000.0}, nothing)  # type: ignore[arg-type]
        assert unscoped.scope is None
        assert unscoped.counts() == whole.counts()


def test_a_fact_the_reader_could_not_place_still_stands_in_the_way() -> None:
    """A fact with no cell in the module belongs to no template: no scope can leave it out."""
    unplaced = Finding("XBR001", "ERROR", "1 fact(s) are not data points", "", "XBR001", "", "")
    baseline = replace(reading(), findings=(unplaced,))

    scoped = compare_returns(baseline, reading(), templates=["OF 07.00"])

    assert scoped.baseline_unplaced == (unplaced,)
    assert not scoped.is_equivalent


# ---------------------------------------------------------------------------
# A figure two templates share
# ---------------------------------------------------------------------------

#: The SA total as OF 07.00 shows it: the total sheet's RWEA.
SHARED_CELL = (TABLE, TOTAL_SHEET, None, *SA_TOTAL)


def category(comparison: ReturnComparison, cell: tuple[str | None, ...]) -> str | None:
    """The category of one cell of the comparison; ``None`` where it is not compared."""
    table, sheet, _key, row, column = cell
    found = comparison.cells.filter(
        (pl.col("table") == table)
        & (pl.col("sheet") == sheet)
        & (pl.col("row") == row)
        & (pl.col("column") == column)
    )
    return found["category"].item() if found.height else None


def test_the_fixture_shares_one_data_point_between_the_two_templates() -> None:
    """What the tests below rest on: OF 02.00's SA amount IS OF 07.00's total RWEA."""
    pack = resolve_release("PRA001").pack

    def point(table: str, sheet: str | None, row: str, column: str) -> int:
        cells = pack.cells.filter(
            (pl.col("table") == table) & (pl.col("row") == row) & (pl.col("column") == column)
        )
        cells = cells.filter(
            pl.col("sheet").is_null() if sheet is None else pl.col("sheet") == sheet
        )
        return cells["datapoint"].item()

    assert point(TABLE, TOTAL_SHEET, *SA_TOTAL) == point(OWN_FUNDS_TABLE, None, *OWN_FUNDS_SA)


def test_a_shared_figure_is_compared_whichever_template_it_was_written_in() -> None:
    """The old system's extract writes the SA total in OF 02.00 only; rwa-filer's in OF 07.00.

    It is the same fact with the same value: in OF 07.00 the two agree on it.
    Cut down by table code alone, the old system's return would lose the figure
    and the two would differ in a cell they both report.
    """
    scoped = compare(
        {"shared_figure": SHARED_IN_OWN_FUNDS}, {"shared_figure": SHARED_IN_SA}, ["OF 07.00"]
    )

    assert category(scoped, SHARED_CELL) == CATEGORY_SAME
    assert scoped.is_equivalent


def test_a_difference_in_a_shared_figure_is_a_difference_in_the_template_compared() -> None:
    """rwa-filer's SA total is at 75%; the old system wrote its own in OF 02.00 only."""
    scoped = compare(
        {"shared_figure": SHARED_IN_OWN_FUNDS},
        {"shared_figure": SHARED_IN_SA, "risk_weight_row": "0220"},
        ["OF 07.00"],
    )

    table, sheet, _key, row, column = SHARED_CELL
    (cell,) = scoped.cells.filter(
        (pl.col("table") == table)
        & (pl.col("sheet") == sheet)
        & (pl.col("row") == row)
        & (pl.col("column") == column)
    ).to_dicts()
    assert cell["category"] == CATEGORY_MATERIAL
    assert (cell["baseline"], cell["candidate"]) == (500_000.0, 750_000.0)
    assert cell["held_by"] is None, "both returns report the figure: it is not one-sided"
    assert not scoped.is_equivalent


def test_a_shared_figure_is_not_given_to_a_template_the_return_does_not_file() -> None:
    """Showing a data point does not file a template: a return of OF 02.00 alone
    has no cell of OF 07.00, though its SA amount is a figure OF 07.00 shows."""
    whole = two_template_return()
    own_funds_alone = replace(whole, facts=whole.facts.filter(pl.col("table") == OWN_FUNDS_TABLE))
    pack = resolve_release("PRA001").pack

    cut = restrict_return(own_funds_alone, pack, (SA,))

    assert own_funds_alone.facts.height > 0
    assert cut.facts.height == 0


def test_cutting_a_return_down_keeps_what_it_declares_about_the_templates_kept() -> None:
    declared = replace(two_template_return(), indicators={SA: True, OWN_FUNDS: True})
    pack = resolve_release("PRA001").pack

    cut = restrict_return(declared, pack, (SA,))

    assert cut.indicators == {SA: True}
    assert set(cut.facts["table"].unique()) == {TABLE}
    assert restrict_return(two_template_return(), pack, (SA,)).indicators is None


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------


def test_a_rule_inside_the_templates_compared_still_judges_them() -> None:
    """boe_b0703 reads OF 07.00 alone: it holds where the ECAI columns are filled in."""
    scoped = compare({"ecai_columns": True}, {}, ["OF 07.00"])

    (finding,) = scoped.findings
    assert finding.kind == KIND_ONE_SIDED
    assert "boe_b0703" in {rule.rule_id for rule in finding.rules}
    assert "boe_b0703" not in scoped.scope.rules_not_run


def test_rules_that_also_read_another_template_are_not_run_and_are_named() -> None:
    """boe_b0222 ties OF 07.00 to OF 09.01: outside a comparison of OF 07.00 alone."""
    release = resolve_release("PRA001")
    assert release.rulebook is not None
    enforced = release.rulebook.enforced("PRA001")
    inside = template_tables(release.pack, (SA,))
    crossing = {
        rule.rule_id
        for rule in enforced
        if set(rule.tables) & inside and not set(rule.tables) <= inside
    }
    assert "boe_b0222" in crossing, "boe_b0222 no longer ties OF 07.00 to another template"

    scoped = compare({}, {}, ["OF 07.00"])

    assert set(scoped.scope.rules_not_run) == crossing
    assert list(scoped.scope.rules_not_run) == sorted(crossing)


def test_rules_within_keeps_the_rules_that_read_nothing_else() -> None:
    def rule(rule_id: str, *read: str) -> Rule:
        return Rule(rule_id, "test", "{}", {"PRA001": "ERROR"}, tuple(read))

    inside, crossing, elsewhere, nothing = (
        rule("inside", "A.01", "A.02"),
        rule("crossing", "A.01", "B.01"),
        rule("elsewhere", "B.01"),
        rule("nothing"),
    )

    kept, not_run = rules_within((inside, crossing, elsewhere, nothing), {"A.01", "A.02"})

    assert kept == (inside,)
    assert not_run == ("crossing",)


#: OF 07.00's corporates RWEA equals an own funds figure — and the rule is gated
#: on OF 07.00 alone, as a publisher's filing-indicator precondition can be: it
#: runs whenever OF 07.00 is filed, reading an unreported OF 02.00 as zero.
_TAIL = "dv: 0, seq: False, f: test, fv: test"
GATED_TIE = Rule(
    rule_id="gated_tie",
    framework_version="test",
    expression=(
        f"{{t: {TABLE}, r: 0010, c: 0220, z: 0008, {_TAIL}}} "
        f"i= {{t: {OWN_FUNDS_TABLE}, r: 0010, c: 0010, {_TAIL}}}"
    ),
    severities={"PRA001": "ERROR"},
    tables=(TABLE, OWN_FUNDS_TABLE),
    gate=(frozenset({TABLE}),),
)


def _with_gated_tie(ret: CanonicalReturn) -> SourceReading:
    release = resolve_release(ret.header.module)
    book = RuleBook("test", release.version, ("PRA001",), {}, (GATED_TIE,))
    return SourceReading(ret=ret, release=replace(release, rulebook=book))


def test_a_rule_gated_on_a_compared_template_does_not_break_for_want_of_the_other() -> None:
    """The escape this closes, seen on a real return: a rule that holds in both
    returns as filed was reported as breaking in both once they were cut down to
    one template, because its other template then read as zero."""
    # Arrange — RWEA 500,000 in OF 07.00 and the same figure in own funds: the tie holds.
    ret = two_template_return()
    pack = resolve_release(ret.header.module).pack
    whole = evaluate_rules(ret, pack, [GATED_TIE])
    cut = evaluate_rules(restrict_return(ret, pack, (SA,)), pack, [GATED_TIE])
    assert [result.status for result in whole] == [STATUS_PASS], "the tie must hold as filed"
    assert [result.status for result in cut] == [STATUS_FAIL], (
        "cut down to OF 07.00 the rule must break, or this fixture cannot show the escape"
    )

    # Act
    unscoped = compare_returns(_with_gated_tie(ret), _with_gated_tie(ret))
    scoped = compare_returns(_with_gated_tie(ret), _with_gated_tie(ret), templates=["OF 07.00"])

    # Assert
    assert unscoped.shared_breaks == ()
    assert scoped.shared_breaks == ()
    assert scoped.scope.rules_not_run == ("gated_tie",)
    assert scoped.is_equivalent


# ---------------------------------------------------------------------------
# What is said
# ---------------------------------------------------------------------------


def test_the_verdict_says_which_templates_it_covers() -> None:
    equivalent = render_text(compare({}, {"other_risk": 250_000.0}, ["OF 07.00"]))
    different = compare({"risk_weight_row": "0200"}, {"risk_weight_row": "0220"}, ["OF 07.00"])
    count = len(different.findings)

    assert equivalent.startswith(f"EQUIVALENT in {SA}: ")
    assert render_text(different).startswith(
        f"DIFFERENT in {SA}: {count} finding{'s' if count != 1 else ''} to explain "
        f"({count} at the inputs)"
    )


def test_the_text_says_what_was_left_out_and_which_rules_were_not_run() -> None:
    comparison = compare({}, {"other_risk": 250_000.0}, ["OF 07.00"])
    not_run = len(comparison.scope.rules_not_run)
    assert not_run > 0

    text = render_text(comparison)

    assert f"  compared   {SA} only" in text.splitlines()
    assert f"  left out   1 other template either return reports: {OWN_FUNDS}" in text.splitlines()
    assert (
        f"  {not_run} rule(s) also read a template outside the comparison and were not run"
        in text.splitlines()
    )


def test_a_whole_comparison_says_nothing_of_a_scope() -> None:
    text = render_text(compare({}, {}))

    assert text.startswith("EQUIVALENT: ")
    assert not [line for line in text.splitlines() if line.startswith(("  compared", "  left out"))]
    assert "outside the comparison" not in text


def test_the_record_carries_the_scope() -> None:
    scoped = compare({}, {"other_risk": 250_000.0}, ["OF 07.00"])
    whole = compare({}, {"other_risk": 250_000.0})

    record = json.loads(json.dumps(scoped.as_record()))

    assert record["scope"] == {
        "templates": [SA],
        "left_out": [OWN_FUNDS],
        "rules_not_run": list(scoped.scope.rules_not_run),
    }
    assert whole.as_record()["scope"] is None
