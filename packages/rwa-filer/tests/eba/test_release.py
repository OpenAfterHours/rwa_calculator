"""
The EBA's 3.0.1 release, as shipped: COREP own funds for UK CRR firms before 2027.

Pipeline position:
    releases.json (3.0.1: publisher EBA)
        ->  resolve_release("COREP_OF_IND" | "COREP_OF_CON")
        ->  validate_return / build_filing / write_instance / read_instance

Key responsibilities pinned here:
- The release is the EBA's: its packs, its rule book, the rules the EBA has
  switched off as its deny list, and an issue register under the EBA's name —
  never the Bank's.
- A return dated before 2027 resolves to it by default — and after 2027 too,
  as the module's only release (superseded, never a refusal); a reference date
  after 2026 is flagged (``STR011``).
- Validation runs the EBA's rules: a return that meets them is clean and is
  filed with no override; a broken rule is reported under its code and blocks
  the filing; a rule the EBA switched off is reported as switched off, by the
  EBA.
- What is written against it is an EBA instance: the EBA's entry point, read
  back to the same figures.
- The rule-book commands show its switched-off list and its issue register.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest

from pack_builders import VALID_LEI
from rwa_filer.boe.engine import REASON_DEACTIVATED_BY_PUBLISHER, STATUS_FAIL, STATUS_PASS
from rwa_filer.cli import EXIT_OK, main
from rwa_filer.filing import build_filing
from rwa_filer.model import CanonicalReturn, ReturnHeader
from rwa_filer.release import (
    DEFAULT_PUBLISHER,
    STATUS_LIVE,
    STATUS_SUPERSEDED,
    release_publisher,
    resolve_release,
    shipped_releases,
)
from rwa_filer.validate.checker import FINDING_RULE_ERROR
from rwa_filer.validate.returns import validate_return
from rwa_filer.xbrl.reader import read_instance
from rwa_filer.xbrl.writer import write_instance

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.release import Release

EBA = "3.0.1"
PUBLISHER = "European Banking Authority"
MODULES = ("COREP_OF_IND", "COREP_OF_CON")
#: C 02.00's total (row 0010) is the sum of its parts: broken by a total alone.
TOTAL_IS_ITS_PARTS = "v0204_m"
FACT_COLUMNS = {
    "table": pl.String,
    "sheet": pl.String,
    "row": pl.String,
    "column": pl.String,
    "value": pl.Float64,
    "text_value": pl.String,
}
ENTRY_POINT = "http://www.eba.europa.eu/eu/fr/xbrl/crr/fws/corep/its-005-2020/2020-11-15/mod/{}.xsd"


@pytest.fixture(scope="module")
def release() -> Release:
    return resolve_release("COREP_OF_IND", today=date(2026, 6, 30))


def _return(
    release: Release,
    reference_date: date = date(2026, 3, 31),
    *,
    total_alone: float | None = None,
) -> CanonicalReturn:
    """C 00.01 (the nature of the report); with ``total_alone``, C 02.00's total and no part."""
    cells: list[tuple[str, str, float | None, str | None]] = [
        ("C 00.01", "0010", None, "eba_AS:x2"),
        ("C 00.01", "0020", None, "eba_SC:x6"),
    ]
    if total_alone is not None:
        cells.append(("C 02.00", "0010", total_alone, None))
    facts = pl.DataFrame(
        [
            {
                "table": table,
                "sheet": None,
                "row": row,
                "column": "0010",
                "value": value,
                "text_value": text,
            }
            for table, row, value, text in cells
        ],
        schema=FACT_COLUMNS,
    )
    header = ReturnHeader(VALID_LEI, reference_date, release.module)
    return CanonicalReturn.from_frame(header, facts)


# ── The release ───────────────────────────────────────────────────────────────


def test_the_eba_release_is_shipped_beside_the_banks() -> None:
    # Arrange / Act
    shipped = shipped_releases()

    # Assert
    assert EBA in shipped
    assert release_publisher(EBA) == PUBLISHER
    assert shipped_releases(publisher=PUBLISHER) == (EBA,)
    assert EBA not in shipped_releases(publisher=DEFAULT_PUBLISHER)


@pytest.mark.parametrize("module", MODULES)
def test_each_module_resolves_to_its_eba_entry_point(module: str) -> None:
    # Act
    chosen = resolve_release(module, today=date(2026, 6, 30))

    # Assert
    assert (chosen.version, chosen.status) == (EBA, STATUS_LIVE)
    assert chosen.info.entry_point == ENTRY_POINT.format(module.lower())
    assert (chosen.info.valid_from, chosen.info.valid_to) == (date(2022, 1, 1), date(2026, 12, 31))


def test_the_release_carries_the_ebas_rules_and_the_ones_the_eba_switched_off(
    release: Release,
) -> None:
    # Assert
    assert release.rulebook is not None
    assert release.rulebook.taxonomy == EBA
    assert release.rulebook.enforced(release.module)
    assert release.deny_list.entries
    assert {entry.publisher for entry in release.deny_list.entries} == {f"the {PUBLISHER}"}
    assert release.issues.issues == ()


def test_its_empty_issue_register_is_the_ebas_not_the_banks(release: Release) -> None:
    """What a validation reports against the release names the release's own publisher."""
    # Assert
    assert release.issues.publisher == "European Banking Authority"
    assert release.issues.release == EBA


def test_after_2026_the_module_still_resolves_to_its_only_release() -> None:
    # Act — a December 2026 return filed in 2027
    chosen = resolve_release("COREP_OF_IND", today=date(2027, 2, 12))

    # Assert
    assert (chosen.version, chosen.status) == (EBA, STATUS_SUPERSEDED)


# ── Validating and filing ─────────────────────────────────────────────────────


def test_a_return_that_meets_the_rules_is_clean_and_is_filed_with_no_override(
    release: Release, tmp_path: Path
) -> None:
    # Act
    validation = validate_return(_return(release), release=release)
    filing = build_filing(_return(release), tmp_path / "filed", release=release)

    # Assert — rules ran (some passed), none is broken, and nothing was waived
    assert (validation.structure, validation.rules) == ((), ())
    assert validation.is_submittable
    assert any(result.status == STATUS_PASS for result in validation.report.results)
    assert filing.written


def test_a_broken_rule_is_reported_under_its_code_and_blocks_the_filing(
    release: Release, tmp_path: Path
) -> None:
    # Arrange — a total with none of the parts it must equal
    broken = _return(release, total_alone=125_000.0)

    # Act
    validation = validate_return(broken, release=release)
    refused = build_filing(broken, tmp_path / "refused", release=release)
    accepted = build_filing(broken, tmp_path / "accepted", release=release, allow_rule_breaks=True)

    # Assert
    failed = {
        result.rule_id for result in validation.report.results if result.status == STATUS_FAIL
    }
    assert failed == {TOTAL_IS_ITS_PARTS}
    assert [
        finding.code for finding in validation.rules if TOTAL_IS_ITS_PARTS in finding.message
    ] == [FINDING_RULE_ERROR]
    assert not validation.is_submittable
    assert (refused.written, refused.blocked_by) == (False, "rules")
    assert accepted.written


def test_a_rule_the_eba_switched_off_is_reported_as_switched_off_by_the_eba(
    release: Release,
) -> None:
    # Arrange
    switched_off = {entry.rule_id for entry in release.deny_list.entries}

    # Act
    validation = validate_return(_return(release), release=release)

    # Assert — every one of them, and each says who switched it off
    reported = {
        result.rule_id: result.detail
        for result in validation.report.results
        if result.reason == REASON_DEACTIVATED_BY_PUBLISHER
    }
    assert set(reported) == switched_off
    assert all(f"deactivated by the {PUBLISHER}" in detail for detail in reported.values())


def test_a_return_dated_after_2026_is_flagged_outside_the_release(release: Release) -> None:
    # Act
    validation = validate_return(_return(release, date(2027, 3, 31)), release=release)

    # Assert — a warning about the release chosen: it never blocks, it is never silent
    assert [finding.code for finding in validation.release_findings] == ["STR011"]


def test_what_is_written_is_an_eba_instance_that_reads_back_the_same(release: Release) -> None:
    # Arrange
    written = _return(release)

    # Act
    instance = write_instance(written, release.pack)
    reading = read_instance(instance.content)

    # Assert — read with no pack given: the release is found from the schemaRef
    assert ENTRY_POINT.format("corep_of_ind").encode() in instance.content
    assert reading.findings == ()
    columns = ["table", "sheet", "row", "column", "value", "text_value"]
    assert reading.ret.facts.select(columns).equals(written.facts.select(columns))


# ── The rule-book commands ────────────────────────────────────────────────────


def test_the_deny_list_command_lists_what_the_eba_switched_off(
    release: Release, capsys: pytest.CaptureFixture[str]
) -> None:
    # Act
    status = main(["rulebook", "deny-list", "--taxonomy", EBA, "--module", release.module])

    # Assert
    out = capsys.readouterr().out
    assert status == EXIT_OK
    assert all(
        entry.rule_id in out
        for entry in release.deny_list.entries
        if entry.module == release.module
    )
    assert f"deactivated by the {PUBLISHER}" in out
    assert "Bank of England" not in out


def test_each_listing_keeps_the_module_code_apart_from_the_next_column(
    release: Release, capsys: pytest.CaptureFixture[str]
) -> None:
    """The EBA's module codes are longer than any of the Bank's: no column may swallow one."""
    # Arrange
    module = release.module
    denied = next(entry.rule_id for entry in release.deny_list.entries if entry.module == module)

    # Act
    main(["rulebook", "deny-list", "--taxonomy", EBA, "--module", module])
    deny_rows = [line.split() for line in capsys.readouterr().out.splitlines()]
    main(["taxonomy", "list", "--module", module])
    taxonomy_rows = [line.split() for line in capsys.readouterr().out.splitlines()]
    main(["rulebook", "list"])
    rulebook_rows = [line.split() for line in capsys.readouterr().out.splitlines()]

    # Assert
    assert [module, denied] in [row[:2] for row in deny_rows]
    assert [module, EBA] in [row[:2] for row in taxonomy_rows]
    assert any(module in row and EBA in row for row in rulebook_rows)


def test_the_issues_command_shows_the_release_has_no_known_issue(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Act
    status = main(["rulebook", "issues", "--taxonomy", EBA])

    # Assert
    assert status == EXIT_OK
    assert f"Taxonomy {EBA}: 0 known issue(s)" in capsys.readouterr().out
