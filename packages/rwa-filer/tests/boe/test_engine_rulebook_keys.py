"""
What a rule book may say about a rule beyond its text: its gate, a sum's row condition, "unsupported".

Pipeline position:
    a rule-book record (``gate``, ``rows_where``, ``unsupported``)
        ->  boe.catalogue.rulebook_from  ->  Rule
        ->  boe.engine (whether the rule runs, and which rows a sum takes)

The Bank of England's rule books need none of the three: a Bank rule runs when
every template it reads is reported, sums whole columns, and is always written
in the engine's own language. A rule book translated from another publisher's
formulas (the EBA's) needs each:

- ``gate`` — the publisher's filing-indicator precondition names fewer
  templates than the rule reads, or alternatives of them, or none;
- ``rows_where`` — "the sum over the rows whose other column is below 1";
- ``unsupported`` — the rule could not be written, and says why.

What is pinned, on the synthetic pack: each key's effect on the verdict, that a
rule which carries none of them runs exactly as before, and that a rule's
fingerprint is unchanged unless it states one.

References:
- rwa_filer.boe.catalogue — ``Rule.gate``, ``Rule.rows_where``, ``Rule.unsupported``
- docs/development/removing-the-eba-release.md — the one writer of these keys,
  and what becomes of them when it goes
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

import polars as pl
import pytest

from boe_builders import T01, T04, T05A, ref, rule
from pack_builders import SAMPLE_MODULE, build_pack, build_return
from rwa_filer.boe.catalogue import RowCondition, rulebook_from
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
from rwa_filer.model import DECIMALS_EXACT

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.boe.catalogue import Rule
    from rwa_filer.taxonomy.pack import TaxonomyPack

COLUMNS = ["table", "sheet", "open_key", "row", "column", "value", "text_value", "decimals"]
EXACT = Accuracy(monetary_decimals=DECIMALS_EXACT, percentage_decimals=DECIMALS_EXACT)

#: The shared total (T05A) equals the sum of the open rows' exposure (T04 c0010).
TOTAL_IS_THE_SUM = f"{ref(T05A, '0010', '0010')} i= isum({ref(T04, c='0010', seq=True, var='v1')})"
#: Rows a and c have obligors (c0020 > 0); row b has none; row d does not say.
GRADES = (
    (T04, None, None, "a", "0005", 1.0),
    (T04, None, None, "a", "0010", 500.0),
    (T04, None, None, "a", "0020", 12.0),
    (T04, None, None, "b", "0005", 2.0),
    (T04, None, None, "b", "0010", 250.0),
    (T04, None, None, "b", "0020", 0.0),
    (T04, None, None, "c", "0005", 3.0),
    (T04, None, None, "c", "0010", 40.0),
    (T04, None, None, "c", "0020", 1.0),
    (T04, None, None, "d", "0005", 4.0),
    (T04, None, None, "d", "0010", 7.0),
)


@pytest.fixture
def pack(tmp_path: Path) -> TaxonomyPack:
    return build_pack(tmp_path / "pack")


def run(pack: TaxonomyPack, a_rule: Rule, *rows: tuple[object, ...]) -> RuleResult:
    padded = [(*row, *([None] * (len(COLUMNS) - len(row)))) for row in rows]
    ret = build_return(pl.DataFrame(padded, schema=COLUMNS, orient="row"))
    (result,) = evaluate_rules(ret, pack, [a_rule], accuracy=EXACT)
    return result


def total(value: float) -> tuple[object, ...]:
    return (T05A, None, None, "0010", "0010", value)


# ---------------------------------------------------------------------------
# rows_where — a sum over the rows whose own cell meets a condition
# ---------------------------------------------------------------------------


def test_a_sum_takes_only_the_rows_whose_condition_holds(pack: TaxonomyPack) -> None:
    # Arrange — only rows a and c have obligors: 500 + 40.
    with_obligors = rule(
        "with-obligors",
        TOTAL_IS_THE_SUM,
        tables=(T05A, T04),
        rows_where={"v1": RowCondition("0020", ">", Decimal(0))},
    )
    every_row = rule("every-row", TOTAL_IS_THE_SUM, tables=(T05A, T04))

    # Act
    conditioned = run(pack, with_obligors, *GRADES, total(540.0))
    unconditioned = run(pack, every_row, *GRADES, total(540.0))

    # Assert — the condition is what makes 540 the sum; without it the rows add to 797.
    assert conditioned.status == STATUS_PASS
    assert unconditioned.status == STATUS_FAIL


@pytest.mark.parametrize(
    ("operator", "number", "expected"),
    [
        ("<", "12", 290.0),  # rows b (0) and c (1)
        ("<=", "12", 790.0),  # a, b and c
        ("=", "0", 250.0),  # b
        ("!=", "0", 540.0),  # a and c
        (">=", "1", 540.0),  # a and c
        (">", "1", 500.0),  # a
    ],
)
def test_each_operator_compares_the_reported_value_exactly(
    pack: TaxonomyPack, operator: str, number: str, expected: float
) -> None:
    # Arrange
    conditioned = rule(
        "conditioned",
        TOTAL_IS_THE_SUM,
        tables=(T05A, T04),
        rows_where={"v1": RowCondition("0020", operator, Decimal(number))},
    )

    # Act
    result = run(pack, conditioned, *GRADES, total(expected))

    # Assert
    assert (result.status, result.satisfied) == (STATUS_PASS, 1)


def test_a_row_that_does_not_report_the_condition_cell_is_not_taken(pack: TaxonomyPack) -> None:
    """Row d reports exposure and no obligor count: no condition on the count takes it."""
    # Arrange — "at most 12 obligors" is true of a, b and c; d does not say.
    at_most = rule(
        "at-most",
        TOTAL_IS_THE_SUM,
        tables=(T05A, T04),
        rows_where={"v1": RowCondition("0020", "<=", Decimal(12))},
    )

    # Act
    result = run(pack, at_most, *GRADES, total(790.0))

    # Assert
    assert result.status == STATUS_PASS


def test_a_condition_no_row_meets_leaves_the_sum_at_its_default(pack: TaxonomyPack) -> None:
    # Arrange — no row has more than a thousand obligors: the sum is its ``dv``, zero.
    none_taken = rule(
        "none-taken",
        TOTAL_IS_THE_SUM,
        tables=(T05A, T04),
        rows_where={"v1": RowCondition("0020", ">", Decimal(1000))},
    )

    # Act
    result = run(pack, none_taken, *GRADES, total(0.0))

    # Assert
    assert result.status == STATUS_PASS


def test_a_row_condition_on_a_single_cell_is_not_evaluated(pack: TaxonomyPack) -> None:
    """A condition is on the rows a SUM takes; on one cell it has no meaning to guess at."""
    # Arrange
    single = rule(
        "single",
        f"{ref(T04, c='0010', var='v0')} >= 0",
        tables=(T04,),
        rows_where={"v0": RowCondition("0020", ">", Decimal(0))},
    )

    # Act
    result = run(pack, single, *GRADES)

    # Assert
    assert (result.status, result.reason) == (STATUS_NOT_EVALUATED, REASON_UNSUPPORTED)


def test_a_row_condition_names_one_of_the_six_comparisons() -> None:
    with pytest.raises(ValueError, match="not a row condition's operator"):
        RowCondition("0020", "lt", Decimal(1))


# ---------------------------------------------------------------------------
# gate — which templates must be reported for the rule to run
# ---------------------------------------------------------------------------


def test_a_rule_runs_on_its_gate_alone_and_reads_the_rest_as_unreported(
    pack: TaxonomyPack,
) -> None:
    # Arrange — the total is gated on T05A only; T04 is not filed, so its sum is zero.
    gated = rule("gated", TOTAL_IS_THE_SUM, tables=(T05A, T04), gate=(frozenset({T05A}),))
    ungated = rule("ungated", TOTAL_IS_THE_SUM, tables=(T05A, T04))

    # Act
    ran = run(pack, gated, total(0.0))
    broke = run(pack, gated, total(5.0))
    blocked = run(pack, ungated, total(0.0))

    # Assert
    assert ran.status == STATUS_PASS
    assert broke.status == STATUS_FAIL
    assert (blocked.status, blocked.reason, blocked.detail) == (
        STATUS_NOT_EVALUATED,
        REASON_NOT_REPORTED,
        T04,
    )


def test_a_rule_whose_gate_is_not_reported_does_not_run_though_it_reads_a_reported_table(
    pack: TaxonomyPack,
) -> None:
    # Arrange — gated on T05A, which is not filed; T04 is.
    gated = rule("gated", TOTAL_IS_THE_SUM, tables=(T05A, T04), gate=(frozenset({T05A}),))

    # Act
    result = run(pack, gated, *GRADES)

    # Assert
    assert (result.status, result.reason, result.detail) == (
        STATUS_NOT_EVALUATED,
        REASON_NOT_REPORTED,
        T05A,
    )


def test_a_rule_with_alternatives_runs_when_either_is_reported(pack: TaxonomyPack) -> None:
    # Arrange
    either = rule(
        "either",
        f"{ref(T01, '0010', '0010')} >= 0",
        tables=(T01, T04, T05A),
        gate=(frozenset({T01, T04}), frozenset({T01, T05A})),
    )
    figure = (T01, None, None, "0010", "0010", 1.0)

    # Act
    with_first = run(pack, either, figure, *GRADES)
    with_second = run(pack, either, figure, total(1.0))
    with_neither = run(pack, either, figure)

    # Assert — with neither, the alternative that lacks least is the one named.
    assert with_first.status == with_second.status == STATUS_PASS
    assert (with_neither.reason, with_neither.detail) == (REASON_NOT_REPORTED, T04)


def test_an_empty_gate_runs_the_rule_on_any_return(pack: TaxonomyPack) -> None:
    """A rule with no precondition is run on a return that files none of its templates."""
    # Arrange — "T01's first cell is reported", on a return that files T05A only.
    must_exist = rule(
        "must-exist",
        f"not(isnull({ref(T01, '0010', '0010', dv='emptySequence()')}))",
        tables=(T01,),
        always_execute=True,
        gate=(frozenset(),),
    )

    # Act
    result = run(pack, must_exist, total(1.0))

    # Assert
    assert (result.status, result.unsatisfied) == (STATUS_FAIL, 1)


# ---------------------------------------------------------------------------
# unsupported — a rule the rule book could not write
# ---------------------------------------------------------------------------


def test_an_unsupported_rule_is_reported_where_the_gateway_would_run_it(
    pack: TaxonomyPack,
) -> None:
    # Arrange — the expression is the publisher's own text, which is not parsed.
    foreign = rule(
        "foreign",
        "{T 01, r0010, c0010} in {[x1], [x2]}",
        tables=(T01,),
        unsupported="the rule is on a metric two tables carry",
    )

    # Act
    filed = run(pack, foreign, (T01, None, None, "0010", "0010", 1.0))
    not_filed = run(pack, foreign, total(1.0))

    # Assert — said where T01 is filed; elsewhere the rule simply does not apply.
    assert (filed.status, filed.reason, filed.detail) == (
        STATUS_NOT_EVALUATED,
        REASON_UNSUPPORTED,
        "the rule is on a metric two tables carry",
    )
    assert (not_filed.status, not_filed.reason) == (STATUS_NOT_EVALUATED, REASON_NOT_REPORTED)


def test_an_unsupported_rule_counts_as_unreadable() -> None:
    foreign = rule("foreign", "not this language {", tables=(T01,), unsupported="why")

    assert foreign.parse_error == "why"


# ---------------------------------------------------------------------------
# The record: read from a rule book, and part of the rule's identity
# ---------------------------------------------------------------------------


def _record(**extra: object) -> dict[str, object]:
    return {
        "id": "r1",
        "expression": TOTAL_IS_THE_SUM,
        "severity": {SAMPLE_MODULE: "ERROR"},
        "tables": [T05A, T04],
        **extra,
    }


def _book(*records: dict[str, object]) -> dict[str, object]:
    return {
        "format": 1,
        "framework_version": "test",
        "modules": [SAMPLE_MODULE],
        "source": {"taxonomy": "1.0.0"},
        "rules": list(records),
    }


def test_a_rule_book_states_the_three_keys_per_rule() -> None:
    # Arrange
    payload = _book(
        _record(
            gate=[[T05A], []],
            rows_where={"v1": {"column": "0020", "operator": "<", "value": "1"}},
            unsupported="why",
        ),
        _record(id="plain"),
    )

    # Act
    stated, plain = rulebook_from(payload).rules

    # Assert
    assert stated.gate == (frozenset({T05A}), frozenset())
    assert stated.rows_where == {"v1": RowCondition("0020", "<", Decimal(1))}
    assert stated.unsupported == "why"
    assert (plain.gate, plain.rows_where, plain.unsupported) == (None, {}, None)


@pytest.mark.parametrize(
    "extra",
    [
        {"gate": [[T05A]]},
        {"rows_where": {"v1": {"column": "0020", "operator": "<", "value": "1"}}},
        {"unsupported": "why"},
    ],
)
def test_each_key_is_part_of_the_rules_fingerprint(extra: dict[str, object]) -> None:
    # Arrange
    plain, stated = rulebook_from(_book(_record(), _record(**extra))).rules

    # Act / Assert — a rule that runs differently is a different check.
    assert stated.fingerprint(SAMPLE_MODULE) != plain.fingerprint(SAMPLE_MODULE)
