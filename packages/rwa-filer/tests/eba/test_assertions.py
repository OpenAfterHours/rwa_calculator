"""
The EBA's formula files, read: each rule's test, variables, filters and gate.

Every case is a formula file small enough to read, written by
``eba_rule_builders`` with the elements, namespaces and arc roles the EBA's
validation layer uses. What is pinned is what the rule-book build relies on:
that a filter is kept as what it is (and an unknown one by name, never
dropped), and that a filing-indicator precondition is read as the alternatives
of templates it states.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from eba_rule_builders import (
    assertion,
    concept,
    cover,
    either,
    every,
    explicit,
    group,
    match,
    pivot,
    preconditions,
    severities,
    typed,
    unknown,
    validation_schema,
    value_test,
    variable,
)
from rwa_filer.eba.assertions import (
    FILTER_AND,
    FILTER_CONCEPT,
    FILTER_COVER,
    FILTER_EXPLICIT,
    FILTER_MATCH,
    FILTER_OR,
    FILTER_OTHER,
    FILTER_TYPED,
    FILTER_VALUE,
    KIND_EXISTENCE,
    KIND_VALUE,
    AssertionError_,
    read_assertion,
    read_gates,
    read_module_assertions,
)
from rwa_filer.taxonomy._linkbase import TaxonomyPackage

if TYPE_CHECKING:
    from pathlib import Path

FOLDER = "www.example.test/eu/fr/xbrl/crr/fws/demo/its/2020-11-15"


# ---------------------------------------------------------------------------
# One assertion file
# ---------------------------------------------------------------------------


def test_a_value_assertion_gives_its_test_and_each_variable() -> None:
    # Arrange
    content = assertion(
        "v0001_m",
        "iaf:numeric-equal($a, iaf:sum($b))",
        variable("a", concept("tst_met:mi1"), fallback="0"),
        variable("b", concept("tst_met:mi2"), sequence=True),
    )

    # Act
    rule = read_assertion(content, "v0001_m")

    # Assert
    assert (rule.rule_id, rule.kind) == ("v0001_m", KIND_VALUE)
    assert rule.test == "iaf:numeric-equal($a, iaf:sum($b))"
    assert {name: (v.sequence, v.fallback) for name, v in rule.variables.items()} == {
        "a": (False, "0"),
        "b": (True, None),
    }
    assert rule.content == content


def test_an_existence_assertion_has_no_test() -> None:
    # Act
    rule = read_assertion(assertion("e0001_e", None, variable("a", concept("m"))), "e0001_e")

    # Assert
    assert (rule.kind, rule.test) == (KIND_EXISTENCE, None)


def test_concept_and_dimension_filters_are_kept_with_their_flags() -> None:
    # Arrange
    content = assertion(
        "v0002_m",
        "$a ge 0",
        variable(
            "a",
            concept("tst_met:mi1"),
            explicit("tst_dim:BAS", "tst_BA:x1", "tst_BA:x2"),
            explicit("tst_dim:EXC", complement=True),
            typed("tst_dim:OGR"),
            cover(),
        ),
    )

    # Act
    filters = read_assertion(content, "v0002_m").variables["a"].filters

    # Assert
    assert [(f.kind, f.dimension, f.names, f.complement, f.cover) for f in filters] == [
        (FILTER_CONCEPT, None, ("tst_met:mi1",), False, True),
        (FILTER_EXPLICIT, "tst_dim:BAS", ("tst_BA:x1", "tst_BA:x2"), False, True),
        (FILTER_EXPLICIT, "tst_dim:EXC", (), True, True),
        (FILTER_TYPED, "tst_dim:OGR", (), False, True),
        (FILTER_COVER, None, (), False, True),
    ]


def test_a_boolean_filter_keeps_the_filters_beneath_it() -> None:
    # Arrange
    content = assertion(
        "v0003_m",
        "$a ge 0",
        variable(
            "a",
            either(
                explicit("tst_dim:BAS", "tst_BA:x1"),
                every(explicit("tst_dim:BAS", "tst_BA:x2"), typed("tst_dim:OGR")),
            ),
        ),
    )

    # Act
    (alternatives,) = read_assertion(content, "v0003_m").variables["a"].filters

    # Assert
    assert alternatives.kind == FILTER_OR
    first, second = alternatives.children
    assert (first.kind, first.names) == (FILTER_EXPLICIT, ("tst_BA:x1",))
    assert second.kind == FILTER_AND
    assert [child.kind for child in second.children] == [FILTER_EXPLICIT, FILTER_TYPED]


def test_filters_of_the_whole_rule_are_kept_apart_from_a_variables() -> None:
    # Arrange
    content = assertion(
        "v0004_m",
        "$a ge 0",
        variable("a", concept("tst_met:mi1")),
        group(explicit("tst_dim:EXC", "tst_EC:x1")),
    )

    # Act
    rule = read_assertion(content, "v0004_m")

    # Assert
    assert [(f.kind, f.dimension) for f in rule.group_filters] == [(FILTER_EXPLICIT, "tst_dim:EXC")]
    assert [f.kind for f in rule.variables["a"].filters] == [FILTER_CONCEPT]


@pytest.mark.parametrize(
    ("test", "expected"),
    [
        ("data(.) lt 1", ("<", "1")),
        ("data(.) = 1", ("=", "1")),
        ("data(.) ge 0.5", (">=", "0.5")),
        ("data(.) != -2", ("!=", "-2")),
    ],
)
def test_a_test_on_the_facts_own_value_is_an_operator_and_a_number(
    test: str, expected: tuple[str, str]
) -> None:
    # Act
    (found,) = (
        read_assertion(assertion("v", "true()", variable("e", value_test(test))), "v")
        .variables["e"]
        .filters
    )

    # Assert
    assert (found.kind, found.names) == (FILTER_VALUE, expected)


def test_a_general_filter_that_is_not_a_value_test_is_kept_by_name() -> None:
    # Act
    (found,) = (
        read_assertion(
            assertion("v", "true()", variable("e", value_test("string-length(.) gt 3"))), "v"
        )
        .variables["e"]
        .filters
    )

    # Assert — the build refuses the rule on this; it is not read as "no filter".
    assert found.kind == FILTER_OTHER
    assert "string-length(.) gt 3" in found.detail


def test_a_match_filter_names_the_dimension_and_the_other_variable() -> None:
    # Act
    (found,) = (
        read_assertion(
            assertion("v", "true()", variable("f", match("e", "tst_dim:OGR"), sequence=True)), "v"
        )
        .variables["f"]
        .filters
    )

    # Assert
    assert (found.kind, found.dimension, found.names) == (FILTER_MATCH, "tst_dim:OGR", ("e",))


def test_a_filter_of_an_unknown_kind_is_kept_by_name() -> None:
    # Act
    (found,) = (
        read_assertion(assertion("v", "true()", variable("a", unknown(strict="true"))), "v")
        .variables["a"]
        .filters
    )

    # Assert
    assert (found.kind, found.detail) == (FILTER_OTHER, "parentFilter strict=true")


def test_the_pivot_variable_makes_a_rule_run_on_an_empty_return() -> None:
    # Act
    with_pivot = read_assertion(assertion("v", "true()", variable("a"), pivot()), "v")
    without = read_assertion(assertion("v", "true()", variable("a")), "v")

    # Assert — and the pivot is not one of the rule's own variables.
    assert (with_pivot.always_run, without.always_run) == (True, False)
    assert list(with_pivot.variables) == ["a"]


def test_a_file_that_declares_a_document_type_is_not_read() -> None:
    content = b"<!DOCTYPE x [<!ENTITY e 'x'>]>" + assertion("v", "true()")

    with pytest.raises(AssertionError_, match="document type"):
        read_assertion(content, "v")


def test_a_file_without_an_assertion_is_refused() -> None:
    with pytest.raises(AssertionError_, match="holds 0 assertions"):
        read_assertion(preconditions({}), "v")


# ---------------------------------------------------------------------------
# When a rule is run: the filing-indicator preconditions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("test", "expected"),
    [
        ("$find:tC_08.01.a", [{"C 08.01.a"}]),
        ("($find:tC_08.01.a and $find:tC_09.02)", [{"C 08.01.a", "C 09.02"}]),
        ("$find:tC_32.03 or $find:tC_32.04", [{"C 32.03"}, {"C 32.04"}]),
        (
            "($find:tC_07.00.a and $find:tC_09.01.a) or ($find:tC_07.00.a and $find:tC_09.01.b)",
            [{"C 07.00.a", "C 09.01.a"}, {"C 07.00.a", "C 09.01.b"}],
        ),
    ],
)
def test_a_precondition_is_read_as_alternatives_of_templates(
    test: str, expected: list[set[str]]
) -> None:
    # Act
    gates = read_gates(preconditions({"v0001_m": test}))

    # Assert
    assert [set(alternative) for alternative in gates["v0001_m"]] == expected


def test_a_precondition_that_is_more_than_filing_indicators_is_refused() -> None:
    content = preconditions({"v0001_m": "$find:tC_08.01.a and $ReportingLevel = 'con'"})

    with pytest.raises(AssertionError_, match="not a list of filing indicators"):
        read_gates(content)


def test_a_rule_with_two_preconditions_is_refused() -> None:
    # Arrange — the second arc repeats the rule under another locator.
    second = (
        '<variable:precondition xlink:type="resource" xlink:label="second" '
        'test="$find:tC_02.00"/>'
        '<generic:arc xlink:type="arc" '
        'xlink:arcrole="http://xbrl.org/arcrole/2008/variable-set-precondition" '
        'xlink:from="loc0" xlink:to="second"/></generic:link>'
    )
    content = (
        preconditions({"v0001_m": "$find:tC_01.00"}).decode().replace("</generic:link>", second)
    )

    # Act / Assert
    with pytest.raises(AssertionError_, match="more than one precondition"):
        read_gates(content.encode())


# ---------------------------------------------------------------------------
# A module: which rules it runs, how severe each is, and when
# ---------------------------------------------------------------------------


def write_module(root: Path, module: str = "demo_ind") -> TaxonomyPackage:
    val = root / FOLDER / "val"
    val.mkdir(parents=True)
    (root / FOLDER / "set").mkdir()
    (val / f"{module}-val.xsd").write_bytes(validation_schema("v0001_m", "v0002_m"))
    for rule_id in ("v0001_m", "v0002_m", "v0009_m"):
        (val / f"vr-{rule_id}.xml").write_bytes(
            assertion(rule_id, "$a ge 0", variable("a", concept("tst_met:mi1")))
        )
    (val / f"{module}-find-prec.xml").write_bytes(
        preconditions({"v0001_m": "$find:tC_01.00", "v0009_m": "$find:tC_09.00"})
    )
    (root / FOLDER / "set" / f"{module}-val-severity.xml").write_bytes(
        severities({"v0001_m": "error", "v0002_m": "warning"})
    )
    return TaxonomyPackage.open(root)


def test_a_module_runs_the_rules_its_validation_schema_links(tmp_path: Path) -> None:
    # Act — vr-v0009_m.xml is in the folder, but this module does not link it.
    module = read_module_assertions(write_module(tmp_path / "fw"), "DEMO_IND")

    # Assert
    assert (module.module, module.folder) == ("demo_ind", FOLDER)
    assert sorted(module.assertions) == ["v0001_m", "v0002_m"]


def test_a_module_gives_each_rules_severity_and_gate(tmp_path: Path) -> None:
    # Act
    module = read_module_assertions(write_module(tmp_path / "fw"), "DEMO_IND")

    # Assert — v0002_m has no precondition; the gate of a rule the module does
    # not run is not kept.
    assert module.severities == {"v0001_m": "ERROR", "v0002_m": "WARNING"}
    assert module.gates == {"v0001_m": (frozenset({"C 01.00"}),)}


def test_a_package_without_the_modules_validation_schema_is_refused(tmp_path: Path) -> None:
    package = write_module(tmp_path / "fw")

    with pytest.raises(AssertionError_, match="holds 0 validation schema"):
        read_module_assertions(package, "OTHER_CON")
