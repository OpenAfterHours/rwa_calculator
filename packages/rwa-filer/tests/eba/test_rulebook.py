"""
An EBA rule, translated: its formula and its workbook row written as one engine rule.

Every case builds a rule the way the EBA publishes one — a formula file
(``eba_rule_builders``) and a workbook row — over the small synthetic pack, runs
the build, and then asks the rule engine for a verdict on a return. So what is
pinned is the behaviour of the written rule, not its spelling: a translation
that reads right and evaluates wrong fails here.

The refusals matter as much: a rule whose translation cannot be shown to be the
rule is left unevaluated with its reason, and is never reported as passed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import polars as pl
import pytest

from boe_builders import T01, T04, T05A
from eba_rule_builders import (
    assertion,
    concept,
    explicit,
    match,
    typed,
    unknown,
    value_test,
    variable,
)
from pack_builders import SAMPLE_MODULE, build_pack, build_return
from rwa_filer.boe.catalogue import SEVERITY_ERROR, SEVERITY_WARNING, rulebook_from
from rwa_filer.boe.engine import (
    REASON_NOT_REPORTED,
    REASON_UNSUPPORTED,
    STATUS_FAIL,
    STATUS_NOT_EVALUATED,
    STATUS_PASS,
    Accuracy,
    RuleResult,
    evaluate_rules,
)
from rwa_filer.eba.assertions import ModuleAssertions, read_assertion
from rwa_filer.eba.rulebook import RulebookBuild, build_rulebook
from rwa_filer.eba.workbook import AxisList, CellReference, WorkbookRule
from rwa_filer.model import DECIMALS_EXACT

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.taxonomy.pack import TaxonomyPack

COLUMNS = ["table", "sheet", "open_key", "row", "column", "value", "text_value", "decimals"]
EXACT = Accuracy(monetary_decimals=DECIMALS_EXACT, percentage_decimals=DECIMALS_EXACT)
RULE = "v0001_m"

#: "Total = part one + part two", as the formula file states it: three facts of
#: one metric, told apart by a dimension.
TOTAL_IS_THE_PARTS = "iaf:numeric-equal($a, iaf:numeric-add($b, $c))"


@pytest.fixture
def pack(tmp_path: Path) -> TaxonomyPack:
    return build_pack(tmp_path / "pack")


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def amount(name: str, member: str) -> str:
    """A variable on T01 column 0010: the row is the member of ``tst_dim:BAS``."""
    return variable(
        name, concept("tst_met:mi1"), explicit("tst_dim:BAS", f"tst_BA:{member}"), fallback="0"
    )


def cell(table: str | None = None, *, every: str = "", **codes: str) -> CellReference:
    """A workbook reference: ``cell(r="0010")`` is ``{r0010}``."""
    return CellReference(
        table=table,
        codes=tuple(sorted((axis, (code,)) for axis, code in codes.items())),
        every=frozenset(every),
    )


def row(
    *references: CellReference, tables: tuple[str, ...] = (T01,), **stated: Any
) -> WorkbookRule:
    """The workbook row of ``RULE``; an axis list is given as ``rows=("0010", "0020")``."""
    lists = {
        axis: AxisList(codes=tuple(stated.pop(axis))) if axis in stated else AxisList()
        for axis in ("rows", "columns", "sheets")
    }
    return WorkbookRule(
        rule_id=RULE,
        kind="Manual",
        severity=stated.pop("severity", "Error"),
        tables=tables,
        formula=stated.pop("formula", "the workbook's text of the rule"),
        references=tuple(references),
        narrative=stated.pop("narrative", ""),
        deactivated=None,
        reactivated=None,
        deleted=False,
        not_in_xbrl=False,
        **lists,
    )


def build(
    pack: TaxonomyPack,
    formula: bytes,
    workbook: WorkbookRule | None,
    *,
    gate: tuple[frozenset[str], ...] | None = None,
    severity: str | None = None,
    module: str = "demo_ind",
) -> RulebookBuild:
    assertions = ModuleAssertions(
        module=module,
        folder="fws/demo/its/2020-11-15",
        assertions={RULE: read_assertion(formula, RULE)},
        severities={RULE: severity} if severity else {},
        gates={RULE: gate} if gate is not None else {},
    )
    rows = {RULE: workbook} if workbook is not None else {}
    return build_rulebook(assertions, rows, pack, source={"taxonomy": "3.0.1"})


def record(built: RulebookBuild) -> dict[str, Any]:
    (only,) = built.rulebook["rules"]
    return only


def run(pack: TaxonomyPack, built: RulebookBuild, *cells: tuple[object, ...]) -> RuleResult:
    padded = [(*one, *([None] * (len(COLUMNS) - len(one)))) for one in cells]
    ret = build_return(pl.DataFrame(padded, schema=COLUMNS, orient="row"))
    (result,) = evaluate_rules(ret, pack, rulebook_from(built.rulebook).rules, accuracy=EXACT)
    return result


def t01(row_code: str, value: float, column: str = "0010") -> tuple[object, ...]:
    return (T01, None, None, row_code, column, value)


THREE_ROWS = (cell(r="0010"), cell(r="0020"), cell(r="0030"))
PARTS = assertion(RULE, TOTAL_IS_THE_PARTS, amount("a", "x1"), amount("b", "x2"), amount("c", "x3"))


# ---------------------------------------------------------------------------
# A rule that translates
# ---------------------------------------------------------------------------


def test_a_rule_takes_its_arithmetic_from_the_formula_and_its_cells_from_the_workbook(
    pack: TaxonomyPack,
) -> None:
    # Arrange — the workbook gives the rows; its one listed column completes each cell.
    built = build(pack, PARTS, row(*THREE_ROWS, columns=("0010",)))

    # Act
    holds = run(pack, built, t01("0010", 100.0), t01("0020", 60.0), t01("0030", 40.0))
    broken = run(pack, built, t01("0010", 100.0), t01("0020", 60.0), t01("0030", 41.0))

    # Assert
    assert built.unsupported == {}
    assert record(built)["tables"] == [T01]
    assert (holds.status, holds.satisfied, holds.unsatisfied) == (STATUS_PASS, 1, 0)
    assert (broken.status, broken.satisfied, broken.unsatisfied) == (STATUS_FAIL, 0, 1)


def test_a_missing_fact_takes_the_formulas_fallback_value(pack: TaxonomyPack) -> None:
    # Arrange — part two is not reported; the formula says to read it as zero.
    built = build(pack, PARTS, row(*THREE_ROWS, columns=("0010",)))

    # Act
    result = run(pack, built, t01("0010", 60.0), t01("0020", 60.0))

    # Assert
    assert result.status == STATUS_PASS


def test_a_rule_repeated_over_a_list_is_evaluated_once_per_code(pack: TaxonomyPack) -> None:
    # Arrange — "{c0010} >= 0" on rows 0010 and 0020, as the workbook lists them.
    formula = assertion(RULE, "$a ge 0", variable("a", concept("tst_met:mi1")))
    built = build(pack, formula, row(cell(c="0010"), rows=("0010", "0020")))

    # Act — row 0030 is negative too, and is not in the list.
    result = run(pack, built, t01("0010", 5.0), t01("0020", -1.0), t01("0030", -9.0))

    # Assert
    assert record(built)["scope"] == f"scope({{t: {T01}, r: 0010; 0020}})"
    assert (result.satisfied, result.unsatisfied) == (1, 1)


def test_an_existence_rule_fails_on_a_return_that_does_not_report_its_cell(
    pack: TaxonomyPack,
) -> None:
    # Arrange — no precondition: the rule is run on every return.
    formula = assertion(RULE, None, variable("a", concept("tst_met:mi7")))
    built = build(pack, formula, row(cell(T05A, r="0010", c="0010"), tables=(T05A,)))

    # Act
    absent = run(pack, built, t01("0010", 1.0))
    present = run(pack, built, (T05A, None, None, "0010", "0010", 7.0))

    # Assert
    assert record(built)["always_execute"] is True
    assert (absent.status, present.status) == (STATUS_FAIL, STATUS_PASS)


def test_a_sum_over_the_rows_another_column_qualifies_carries_the_row_condition(
    pack: TaxonomyPack,
) -> None:
    # Arrange — "the exposure of the grades that have obligors equals the total":
    # one sequence binds the obligor counts above zero, the summed one takes
    # the rows those facts are on.
    formula = assertion(
        RULE,
        "iaf:numeric-equal(iaf:sum($f), $t)",
        variable(
            "e",
            concept("tst_met:ii1"),
            typed("tst_dim:OGR"),
            value_test("data(.) gt 0"),
            sequence=True,
        ),
        variable(
            "f", concept("tst_met:mi6"), match("e", "tst_dim:OGR"), sequence=True, fallback="0"
        ),
        variable("t", concept("tst_met:mi7"), fallback="0"),
    )
    workbook = row(
        cell(T04, every="r", c="0020"),
        cell(T04, every="r", c="0010"),
        cell(T05A, r="0010", c="0010"),
        tables=(T04, T05A),
    )
    grades = [
        (T04, None, None, key, column, value)
        for key, exposure, obligors in (("a", 500.0, 12.0), ("b", 250.0, 0.0), ("c", 40.0, 1.0))
        for column, value in (("0005", 1.0), ("0010", exposure), ("0020", obligors))
    ]

    # Act
    built = build(pack, formula, workbook)
    with_obligors = run(pack, built, *grades, (T05A, None, None, "0010", "0010", 540.0))
    every_row = run(pack, built, *grades, (T05A, None, None, "0010", "0010", 790.0))

    # Assert — the condition is on the summed variable, which also spans the rows.
    assert record(built)["rows_where"] == {"f": {"column": "0020", "operator": ">", "value": "0"}}
    assert "tst_dim:OGR" in record(built)["spans"]["f"]
    assert (with_obligors.status, every_row.status) == (STATUS_PASS, STATUS_FAIL)


def test_the_rule_book_says_where_the_rules_came_from(pack: TaxonomyPack) -> None:
    # Act
    book = build(pack, PARTS, row(*THREE_ROWS, columns=("0010",))).rulebook

    # Assert
    assert (book["framework_version"], book["modules"]) == ("demo_ind", [SAMPLE_MODULE])
    assert book["source"]["publisher"] == "European Banking Authority"
    assert book["source"]["taxonomy"] == "3.0.1"
    assert book["source"]["formulas"]["folder"] == "fws/demo/its/2020-11-15"


# ---------------------------------------------------------------------------
# Severity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("workbook", "taxonomy", "expected"),
    [
        ("Warning", "ERROR", SEVERITY_WARNING),
        ("Error", "WARNING", SEVERITY_ERROR),
        ("", "WARNING", SEVERITY_WARNING),
        ("", None, SEVERITY_ERROR),
    ],
)
def test_the_workbooks_severity_is_the_later_statement_and_wins(
    pack: TaxonomyPack, workbook: str, taxonomy: str | None, expected: str
) -> None:
    # Act
    built = build(
        pack, PARTS, row(*THREE_ROWS, columns=("0010",), severity=workbook), severity=taxonomy
    )

    # Assert
    assert record(built)["severity"] == {SAMPLE_MODULE: expected}


# ---------------------------------------------------------------------------
# When the rule is run
# ---------------------------------------------------------------------------


def test_a_gate_that_is_every_template_the_rule_reads_is_not_written(pack: TaxonomyPack) -> None:
    # Act
    built = build(pack, PARTS, row(*THREE_ROWS, columns=("0010",)), gate=(frozenset({T01}),))

    # Assert — the engine's own default is the same thing.
    assert "gate" not in record(built)


def test_a_rule_with_no_precondition_runs_on_any_return(pack: TaxonomyPack) -> None:
    # Arrange
    built = build(pack, PARTS, row(*THREE_ROWS, columns=("0010",)))

    # Act — T01 is not reported; every cell falls back to zero and 0 = 0 + 0.
    result = run(pack, built, (T05A, None, None, "0010", "0010", 7.0))

    # Assert
    assert record(built)["gate"] == [[]]
    assert result.reason != REASON_NOT_REPORTED


def test_a_gate_that_names_other_templates_is_written_and_decides(pack: TaxonomyPack) -> None:
    # Arrange — the rule reads T01, and the taxonomy runs it only with T05 reported.
    built = build(pack, PARTS, row(*THREE_ROWS, columns=("0010",)), gate=(frozenset({T05A}),))
    broken = (t01("0010", 100.0), t01("0020", 1.0))

    # Act
    without = run(pack, built, *broken)
    with_gate = run(pack, built, *broken, (T05A, None, None, "0010", "0010", 7.0))

    # Assert
    assert record(built)["gate"] == [[T05A]]
    assert (without.status, without.reason) == (STATUS_NOT_EVALUATED, REASON_NOT_REPORTED)
    assert with_gate.status == STATUS_FAIL


def test_a_precondition_on_a_template_the_module_lacks_stops_the_build(
    pack: TaxonomyPack,
) -> None:
    with pytest.raises(ValueError, match="C 99.00, which the pack lacks"):
        build(pack, PARTS, row(*THREE_ROWS, columns=("0010",)), gate=(frozenset({"C 99.00"}),))


# ---------------------------------------------------------------------------
# A rule that is left unevaluated, and says why
# ---------------------------------------------------------------------------


def test_a_workbook_cell_the_formulas_filters_do_not_admit_is_refused(
    pack: TaxonomyPack,
) -> None:
    # Arrange — the workbook's first reference is row 0020; the formula's first
    # variable is the fact of member x1, which is row 0010.
    swapped = row(cell(r="0020"), cell(r="0010"), cell(r="0030"), columns=("0010",))

    # Act
    built = build(pack, PARTS, swapped, gate=(frozenset({T01}),))
    result = run(pack, built, t01("0010", 100.0), t01("0020", 60.0), t01("0030", 40.0))

    # Assert — reported as unevaluated on a return the rule applies to; not as passed.
    assert built.unsupported == {
        RULE: f"the workbook names {T01} r0020 c0010, which the filters of the formula's "
        "variable $a do not admit"
    }
    assert (result.status, result.reason) == (STATUS_NOT_EVALUATED, REASON_UNSUPPORTED)
    assert result.detail == built.unsupported[RULE]


def test_an_unevaluated_rule_keeps_the_workbooks_text_and_is_gated_like_any_other(
    pack: TaxonomyPack,
) -> None:
    # Arrange
    swapped = row(
        cell(r="0020"),
        cell(r="0010"),
        cell(r="0030"),
        columns=("0010",),
        formula="{r0010} = {r0020} + {r0030}",
    )
    built = build(pack, PARTS, swapped, gate=(frozenset({T01}),))

    # Act — a return that does not report the rule's template.
    result = run(pack, built, (T05A, None, None, "0010", "0010", 7.0))

    # Assert — the gateway would not run it here, so nothing is left unchecked.
    assert record(built)["expression"] == "{r0010} = {r0020} + {r0030}"
    assert (result.status, result.reason) == (STATUS_NOT_EVALUATED, REASON_NOT_REPORTED)


def test_a_rule_the_workbook_does_not_list_is_refused(pack: TaxonomyPack) -> None:
    # Act
    built = build(pack, PARTS, None)

    # Assert
    assert built.unsupported == {RULE: "the EBA's rule workbook does not list this rule"}


def test_a_workbook_formula_with_another_number_of_references_is_refused(
    pack: TaxonomyPack,
) -> None:
    # Act
    built = build(pack, PARTS, row(cell(r="0010"), cell(r="0020"), columns=("0010",)))

    # Assert
    assert built.unsupported[RULE] == (
        "the workbook formula names 2 cell reference(s) and the formula file has 3 variable(s)"
    )


def test_a_filter_the_engine_has_no_counterpart_for_is_refused(pack: TaxonomyPack) -> None:
    # Arrange
    formula = assertion(RULE, "$a ge 0", variable("a", concept("tst_met:mi1"), unknown()))

    # Act
    built = build(pack, formula, row(cell(c="0010"), rows=("0010", "0020")))

    # Assert
    assert built.unsupported[RULE] == (
        "the formula uses a filter the rule engine has no counterpart for (parentFilter)"
    )


def test_a_value_test_that_conditions_no_sum_is_refused(pack: TaxonomyPack) -> None:
    # Arrange — "the facts above zero", on a variable no sum takes its rows from.
    formula = assertion(
        RULE, "$a ge 0", variable("a", concept("tst_met:mi1"), value_test("data(.) gt 0"))
    )

    # Act
    built = build(pack, formula, row(cell(c="0010"), rows=("0010", "0020")))

    # Assert
    assert "no counterpart for (value)" in built.unsupported[RULE]


def test_a_test_the_translator_cannot_read_is_refused_with_what_it_met(
    pack: TaxonomyPack,
) -> None:
    # Arrange
    formula = assertion(RULE, "matches($a, '^x')", variable("a", concept("tst_met:mi1")))

    # Act
    built = build(pack, formula, row(cell(c="0010"), rows=("0010", "0020")))

    # Assert
    assert "matches" in built.unsupported[RULE]


def test_a_rule_on_a_metric_no_single_table_carries_is_refused(pack: TaxonomyPack) -> None:
    # Arrange
    formula = assertion(RULE, "$a = 'x'", variable("a", concept("eba_met:ei999")))

    # Act
    built = build(pack, formula, row(CellReference(metric="ei999"), tables=()))

    # Assert
    assert built.unsupported[RULE] == (
        "the rule is on metric ei999, which 0 table(s) of the module carry"
    )
