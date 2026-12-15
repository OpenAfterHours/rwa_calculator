"""
An EBA rule's XPath test, written in the rule engine's language.

Pipeline position:
    eba.assertions (a rule's ``test``)  ->  eba.xpath.parse_test / rule_expression
        ->  eba.rulebook  ->  the rule book ``rwa_filer.boe`` runs

What is pinned: each construct the EBA's own-funds rules use, written the way
the Bank of England's rule books write the rules they share with the EBA — the
``iaf:`` interval functions become the ``i``-prefixed operators that allow for
rounding, a plain operator stays exact — and that anything else is refused by
name, never guessed.

Each variable is written here as ``{A}``, ``{B}``, ...: where the cell
references come from is ``eba.rulebook``'s business.

References:
- XBRL Formula 1.0; XPath 2.0; the Eurofiling ``iaf:`` and ``xff:`` functions
- rwa_filer.boe.grammar — the language written
"""

from __future__ import annotations

import pytest

from rwa_filer.boe.grammar import parse_expression
from rwa_filer.eba.xpath import XPathError, parse_test, rule_expression, variables_in

REFERENCES = {name: "{" + name.upper() + "}" for name in "abcd"}


def written(test: str, *, sequences: tuple[str, ...] = (), level: str | None = None) -> str:
    parameters = {"ReportingLevel": level} if level else None
    return rule_expression(
        parse_test(test), REFERENCES, sequences=set(sequences), parameters=parameters
    )


# ---------------------------------------------------------------------------
# Interval arithmetic: the comparisons and sums that allow for rounding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("function", "operator"),
    [
        ("iaf:numeric-equal", "i="),
        ("iaf:numeric-greater-equal-than", "i>="),
        ("iaf:numeric-less-equal-than", "i<="),
        ("iaf:numeric-greater-than", "i>"),
        ("iaf:numeric-less-than", "i<"),
    ],
)
def test_an_interval_comparison_is_the_operator_that_allows_for_rounding(
    function: str, operator: str
) -> None:
    assert written(f"{function}($a, $b)") == f"{{A}} {operator} {{B}}"


@pytest.mark.parametrize(
    ("function", "operator"),
    [
        ("iaf:numeric-add", "i+"),
        ("iaf:numeric-subtract", "i-"),
        ("iaf:numeric-multiply", "i*"),
        ("iaf:numeric-divide", "i/"),
    ],
)
def test_interval_arithmetic_is_the_interval_operator(function: str, operator: str) -> None:
    assert written(f"iaf:numeric-equal($a, {function}($b, $c))") == (
        f"{{A}} i= ({{B}} {operator} {{C}})"
    )


def test_a_sum_of_listed_terms_is_a_chain_and_a_negated_term_is_subtracted() -> None:
    test = "iaf:numeric-equal($a, iaf:sum(($b, $c, iaf:numeric-unary-minus($d))))"

    assert written(test) == "{A} i= ({B} i+ {C} i- {D})"


def test_a_sum_of_a_sequence_variable_is_the_engines_isum() -> None:
    assert written("iaf:numeric-equal($a, iaf:sum($b))", sequences=("b",)) == "{A} i= isum({B})"


def test_a_maximum_of_several_values_is_nested_in_pairs() -> None:
    """The engine's ``imax`` takes two values; the EBA's takes a sequence."""
    test = "iaf:numeric-greater-equal-than(iaf:max(($a, $b, $c)), iaf:abs($d))"

    assert written(test) == "imax(imax({A}, {B}), {C}) i>= iabs({D})"


# ---------------------------------------------------------------------------
# Plain XPath: exact comparisons, logic, conditionals, emptiness, members
# ---------------------------------------------------------------------------


def test_a_plain_comparison_stays_exact() -> None:
    assert written("iaf:numeric-add($a, $b) = iaf:numeric-add($c, $d)") == (
        "({A} i+ {B}) = ({C} i+ {D})"
    )


@pytest.mark.parametrize(
    ("xpath", "operator"),
    [("eq", "="), ("ne", "!="), ("lt", "<"), ("le", "<="), ("gt", ">"), ("ge", ">=")],
)
def test_a_value_comparison_keyword_is_its_operator(xpath: str, operator: str) -> None:
    assert written(f"$a {xpath} 0") == f"{{A}} {operator} 0"


def test_logic_keeps_its_grouping() -> None:
    test = "string-length($a) = 20 and $b > 0 or not($c lt 1)"

    assert written(test) == "((stringlength({A}) = 20) and ({B} > 0)) or not({C} < 1)"


def test_a_cell_that_is_empty_or_fell_back_is_null() -> None:
    test = (
        "if (not(empty($a) or xff:has-fallback-value(QName('', 'a')))) "
        "then ($b = xs:QName('eba_ZZ:x1')) else (true())"
    )

    assert written(test) == "if not(isnull({A})) then {B} = [eba_ZZ:x1] else true()"


def test_equality_with_a_list_of_members_holds_for_any_of_them() -> None:
    """XPath's general comparison against a sequence: true if it holds for any item."""
    test = "$a = (xs:QName('eba_AS:x1'), xs:QName('eba_AS:x2'))"

    assert written(test) == "{A} = [eba_AS:x1] or {A} = [eba_AS:x2]"


@pytest.mark.parametrize(("level", "folded"), [("con", "true()"), ("ind", "false()")])
def test_the_reporting_level_is_decided_when_the_rule_book_is_built(
    level: str, folded: str
) -> None:
    """A module is individual or consolidated: the rule book is built for one of them."""
    test = "if ($ReportingLevel = 'con') then ($a ge 0) else ($b ge 0)"

    assert written(test, level=level) == f"if {folded} then {{A}} >= 0 else {{B}} >= 0"


# ---------------------------------------------------------------------------
# What is written is the engine's language; what is not understood is refused
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "test",
    [
        "iaf:numeric-equal($a, iaf:sum(($b, $c, iaf:numeric-unary-minus($d))))",
        "iaf:numeric-greater-equal-than(iaf:max(($a, $b, $c)), iaf:abs($d))",
        "string-length($a) = 20 and $b > 0 or not($c lt 1)",
        "if (not(empty($a) or xff:has-fallback-value(QName('', 'a')))) then ($b = 1) else (true())",
    ],
)
def test_what_is_written_parses_as_a_rule_of_the_engine(test: str) -> None:
    # Arrange — real references in place of the placeholders.
    cells = {
        name: f"{{t: T, r: 0010, c: 00{index}0, dv: 0, seq: False, id: {name}}}"
        for index, name in enumerate("abcd", start=1)
    }

    # Act
    expression = rule_expression(parse_test(test), cells)

    # Assert — the engine's own parser reads it.
    assert parse_expression(expression) is not None


def test_the_variables_of_a_test_are_listed_in_the_order_it_reads_them() -> None:
    tree = parse_test("iaf:numeric-equal($b, iaf:numeric-add($a, $c))")

    assert variables_in(tree) == ("b", "a", "c")


@pytest.mark.parametrize(
    ("test", "named"),
    [
        ("$a = $find:tC_01.00", "is not a cell"),
        ("matches($a, '^[A-Z]+$')", r"matches\(\) has no counterpart"),
        ("iaf:numeric-equal($a, $b", "expected"),
    ],
)
def test_what_the_engine_has_no_counterpart_for_is_refused_by_name(test: str, named: str) -> None:
    with pytest.raises(XPathError, match=named):
        written(test)


def test_a_variable_with_no_reference_is_refused() -> None:
    with pytest.raises(XPathError):
        rule_expression(parse_test("$z = 1"), REFERENCES)
