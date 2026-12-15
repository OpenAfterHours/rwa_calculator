"""
The rules the EBA has switched off, as the deny list of its release.

The workbook's own rule decides: a rule with a date in "Deactivated on" is to
be disregarded, unless it also has a date in "Reactivated on". Each such rule
becomes one deny-list entry per module that runs it, and a report names the
EBA and its workbook — not the Bank of England's deny list — as the source.
"""

from __future__ import annotations

from datetime import date

from rwa_filer.boe.deny import DENY_DEACTIVATED, deny_list_from
from rwa_filer.eba.deactivations import (
    DENY_DOCUMENT,
    DENY_PUBLISHER,
    build_deny_list,
    is_switched_off,
)
from rwa_filer.eba.workbook import AxisList, WorkbookRule

SOURCE = {"workbook": "rules.xlsx", "sheet": "v3.0(3.0.1)", "sha256": "0" * 64}


def workbook_rule(
    rule_id: str, *, deactivated: date | None = None, reactivated: date | None = None
) -> WorkbookRule:
    return WorkbookRule(
        rule_id=rule_id,
        kind="Manual",
        severity="Error",
        tables=("C 01.00",),
        rows=AxisList(),
        columns=AxisList(),
        sheets=AxisList(),
        formula="{r0010} > 0",
        references=(),
        narrative="",
        deactivated=deactivated,
        reactivated=reactivated,
        deleted=False,
        not_in_xbrl=False,
    )


OFF = workbook_rule("v0002_m", deactivated=date(2020, 2, 4))
BACK_ON = workbook_rule("v0003_m", deactivated=date(2014, 5, 19), reactivated=date(2017, 4, 27))
NEVER_OFF = workbook_rule("v0001_m")


def test_a_rule_is_switched_off_by_a_deactivation_with_no_reactivation() -> None:
    assert [is_switched_off(rule) for rule in (OFF, BACK_ON, NEVER_OFF)] == [True, False, False]


def test_each_switched_off_rule_is_denied_in_each_module_that_runs_it() -> None:
    # Arrange — the consolidated module also runs a rule the individual one does not.
    also_off = workbook_rule("v0004_m", deactivated=date(2026, 3, 17))
    rules_by_module = {
        "DEMO_IND": {rule.rule_id: rule for rule in (NEVER_OFF, OFF, BACK_ON)},
        "DEMO_CON": {rule.rule_id: rule for rule in (NEVER_OFF, OFF, BACK_ON, also_off)},
    }

    # Act
    deny = build_deny_list(rules_by_module, release="3.0.1", source=SOURCE)

    # Assert — sorted by rule then module, dated as the workbook dates them.
    assert [(e.rule_id, e.module, e.deny_type, e.date_applied) for e in deny.entries] == [
        ("v0002_m", "DEMO_CON", DENY_DEACTIVATED, date(2020, 2, 4)),
        ("v0002_m", "DEMO_IND", DENY_DEACTIVATED, date(2020, 2, 4)),
        ("v0004_m", "DEMO_CON", DENY_DEACTIVATED, date(2026, 3, 17)),
    ]
    assert (deny.release, deny.source) == ("3.0.1", SOURCE)


def test_an_entry_says_the_eba_switched_the_rule_off_and_where_that_is_stated() -> None:
    # Act
    (entry,) = build_deny_list(
        {"DEMO_IND": {"v0002_m": OFF}}, release="3.0.1", source=SOURCE
    ).entries

    # Assert
    assert (entry.publisher, entry.document) == (DENY_PUBLISHER, DENY_DOCUMENT)
    assert entry.describe() == (
        "deactivated by the European Banking Authority on 4 February 2020 "
        '(validation rules workbook, sheet "v3.0(3.0.1)")'
    )


def test_the_deny_list_reads_back_as_it_was_written() -> None:
    # Arrange
    deny = build_deny_list({"DEMO_IND": {"v0002_m": OFF}}, release="3.0.1", source=SOURCE)

    # Act
    read_back = deny_list_from(deny.to_payload())

    # Assert
    assert read_back.entries == deny.entries
    assert read_back.release == "3.0.1"
