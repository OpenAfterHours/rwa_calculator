"""
Plain names: templates, cells, rules and known issues in words a preparer reads.

A name is wording and decides nothing, so what can go wrong with one is that it
is missing, runs on, or says something the rule does not. The first two are
checked over every rule of every packaged book; the third by examples of each
shape of rule, read against the published expression.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from rwa_filer.boe.issues import available_issue_registers, load_issues
from rwa_filer.release import release_rulebook
from rwa_filer.taxonomy.pack import available_packs, load_packaged
from rwa_filer.workflow import plain_names
from rwa_filer.workflow.plain_names import (
    FAMILIES,
    cell_name,
    issue_heading,
    rule_name,
    sentence,
    sheet_name,
    shortened,
    template_code,
    template_family,
    template_name,
    template_order,
)

if TYPE_CHECKING:
    from rwa_filer.taxonomy.pack import PackInfo

PACKS = available_packs()
#: The longest name a list has room for: two quoted labels and what joins them.
LONGEST = 160


@pytest.mark.parametrize("info", PACKS, ids=[info.key for info in PACKS])
def test_every_packaged_rule_has_a_name_a_list_can_hold(info: PackInfo) -> None:
    rulebook = release_rulebook(info.version, info.module)
    if rulebook is None:
        pytest.skip(f"no rule book is packaged for {info.key}")
    pack = load_packaged(info.key)

    names = {rule.rule_id: rule_name(rule, pack) for rule in rulebook.rules}

    assert names
    assert {rule for rule, name in names.items() if not 0 < len(name) <= LONGEST} == set()


@pytest.mark.parametrize("info", PACKS, ids=[info.key for info in PACKS])
def test_every_packaged_template_has_a_name_and_a_family(info: PackInfo) -> None:
    pack = load_packaged(info.key)

    for table in pack.tables.values():
        assert template_name(table.filing_indicator, table.title)
        assert template_family(table.filing_indicator) in FAMILIES


@pytest.mark.parametrize(
    ("rule_id", "name"),
    [
        ("boe_b0713", "Class sheets add up to the total sheet"),
        ("boe_b0721", "Rows add up to “Total exposures”"),
        ("boe_b0751", "Columns add up to “Risk-weighted exposure amount”"),
        ("boe_b0306", "No OF 08.01 figure it reads is positive"),
        ("boe_b0314_10", "No OF 08.01 figure it reads is negative"),
        ("boe_b0381", "Every OF 08.01 figure it reads is at most 1"),
        ("boe_b0912", "“Component value” is reported"),
        ("v6260_m", "“Total SREP capital requirement ratio (TSCR)” is at least 8%"),
        ("v7347_m", "“Exposure-weighted average maturity of assets” is more than 0"),
    ],
)
def test_a_rule_is_named_by_what_its_expression_checks(rule_id: str, name: str) -> None:
    rulebook = release_rulebook("4.1.1", "PRA001")
    assert rulebook is not None
    rule = next(rule for rule in rulebook.rules if rule.rule_id == rule_id)

    assert rule_name(rule, load_packaged("pra001-4.1.1")) == name


def test_every_heading_given_to_a_known_issue_is_of_an_issue_in_the_register() -> None:
    registered = {
        issue.id for release in available_issue_registers() for issue in load_issues(release).issues
    }

    assert set(plain_names._ISSUES) <= registered


def test_an_issue_with_no_heading_here_keeps_its_own_title() -> None:
    issues = [
        issue for release in available_issue_registers() for issue in load_issues(release).issues
    ]

    for issue in issues:
        assert issue_heading(issue) == plain_names._ISSUES.get(issue.id, issue.title) or (
            issue_heading(issue) == issue.title
        )
        assert issue_heading(issue)


@pytest.mark.parametrize(
    ("indicator", "code", "name", "family"),
    [
        ("OF07.00.01", "OF 07.00", "Credit risk: standardised", "Standardised approach"),
        ("C08.04", "C 08.04", "RWEA flow statement", "IRB approach"),
        ("SC701.00.01", "SC 701.00", "PRA supplementary data", "General"),
        ("LV40.00.01", "LV 40.00", "Leverage ratio", "Leverage"),
        ("ZZZ", "ZZZ", "Leverage ratio", "Other"),
    ],
)
def test_a_template_is_named_by_its_number(
    indicator: str, code: str, name: str, family: str
) -> None:
    named = (
        template_code(indicator),
        template_name(indicator, "LEVERAGE RATIO"),
        template_family(indicator),
    )

    assert named == (code, name, family)


def test_templates_are_ordered_by_number_whatever_their_prefix() -> None:
    codes = ["OF09.01", "C08.04", "OF08.03", "OF02.00", "C03.00"]

    assert sorted(codes, key=template_order) == [
        "OF02.00",
        "C03.00",
        "OF08.03",
        "C08.04",
        "OF09.01",
    ]


def test_a_cell_is_named_by_its_template_sheet_row_and_column() -> None:
    name = cell_name(load_packaged("pra001-4.1.1"), ("OF07.00.01.01", "0008", None, "0010", "0220"))

    assert (name.code, name.template, name.sheet) == (
        "OF 07.00",
        "Credit risk: standardised",
        "Corporates",
    )
    assert (name.row, name.column) == ("Total exposures", "Risk-weighted exposure amount")


@pytest.mark.parametrize(
    ("published", "read"),
    [
        ("CREDIT RISK: SA AND IRB (LGD)", "Credit risk: SA and IRB (LGD)"),
        ("exposure value", "Exposure value"),
        ("Of which: SME", "Of which: SME"),
    ],
)
def test_a_publisher_s_capitals_are_read_as_a_sentence(published: str, read: str) -> None:
    assert sentence(published) == read


def test_a_long_label_is_cut_between_words() -> None:
    label = "The quick brown fox jumps over the lazy dog and runs on for a good while after that"

    cut = shortened(label, 60)

    assert len(cut) <= 60
    assert cut.endswith("…")
    assert label.startswith(cut.removesuffix("…"))
    assert label[len(cut) - 1] == " "


@pytest.mark.parametrize(
    ("table", "sheet", "open_key", "name"),
    [
        ("OF07.00.01.01", "0008", None, "Corporates"),
        ("OF09.01.01.01", None, "GB", "Country GB"),
        ("OF09.01.01.01", None, "x1", "All countries"),
        ("C33.00.01.01", None, "GB", "Country GB"),
        ("OF02.00.01.01", None, None, ""),
    ],
)
def test_a_sheet_is_named_by_its_class_or_its_country(
    table: str, sheet: str | None, open_key: str | None, name: str
) -> None:
    pack = load_packaged("pra001-4.1.1")

    assert sheet_name(pack.tables[table], sheet, open_key) == name
