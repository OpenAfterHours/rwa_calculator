"""
The EBA's 3.0.1 release, as shipped: COREP own funds for UK CRR firms before 2027.

Pipeline position:
    releases.json (3.0.1: publisher EBA, without_rules)
        ->  resolve_release("COREP_OF_IND" | "COREP_OF_CON")
        ->  validate_return / build_filing / write_instance / read_instance

Key responsibilities pinned here:
- The release is the EBA's and declares that it ships no rules: it has packs,
  and an empty deny list and issue register, never the Bank's.
- A return dated before 2027 resolves to it by default — and after 2027 too,
  as the module's only release (superseded, never a refusal); a reference date
  after 2026 is flagged (``STR011``).
- Validation says plainly that no published rule was run (``VAL003``), so a
  filing is written only when the caller accepts that.
- What is written against it is an EBA instance: the EBA's entry point, read
  back to the same figures.
- The rule-book commands say it ships no rules rather than show it empty.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest

from pack_builders import VALID_LEI
from rwa_filer.cli import EXIT_FAILED, main
from rwa_filer.filing import build_filing
from rwa_filer.model import CanonicalReturn, ReturnHeader
from rwa_filer.release import (
    STATUS_LIVE,
    STATUS_SUPERSEDED,
    release_publisher,
    release_without_rules,
    resolve_release,
    rule_releases,
    shipped_releases,
)
from rwa_filer.validate.returns import validate_return
from rwa_filer.xbrl.reader import read_instance
from rwa_filer.xbrl.writer import write_instance

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.release import Release

EBA = "3.0.1"
MODULES = ("COREP_OF_IND", "COREP_OF_CON")
ENTRY_POINT = "http://www.eba.europa.eu/eu/fr/xbrl/crr/fws/corep/its-005-2020/2020-11-15/mod/{}.xsd"


@pytest.fixture(scope="module")
def release() -> Release:
    return resolve_release("COREP_OF_IND", today=date(2026, 6, 30))


def _return(release: Release, reference_date: date = date(2026, 3, 31)) -> CanonicalReturn:
    """A one-figure return on the first cell of C 02.00 (own funds requirements)."""
    cell = release.pack.cells.filter(pl.col("table") == "C 02.00").row(0, named=True)
    facts = pl.DataFrame(
        [
            {
                "table": cell["table"],
                "sheet": cell["sheet"],
                "row": cell["row"],
                "column": cell["column"],
                "value": 125_000.0,
            }
        ]
    )
    header = ReturnHeader(VALID_LEI, reference_date, release.module)
    return CanonicalReturn.from_frame(header, facts)


# ── The release ───────────────────────────────────────────────────────────────


def test_the_eba_release_is_shipped_beside_the_banks() -> None:
    # Arrange / Act
    shipped = shipped_releases()

    # Assert
    assert EBA in shipped
    assert release_publisher(EBA) == "European Banking Authority"
    assert {release_publisher(version) for version in rule_releases()} == {"Bank of England"}


def test_the_eba_release_ships_no_rules_and_says_why() -> None:
    # Arrange / Act
    reason = release_without_rules(EBA)

    # Assert
    assert EBA not in rule_releases()
    assert reason is not None and "rule engine" in reason


@pytest.mark.parametrize("module", MODULES)
def test_each_module_resolves_to_its_eba_entry_point(module: str) -> None:
    # Act
    chosen = resolve_release(module, today=date(2026, 6, 30))

    # Assert
    assert (chosen.version, chosen.status) == (EBA, STATUS_LIVE)
    assert chosen.info.entry_point == ENTRY_POINT.format(module.lower())
    assert (chosen.info.valid_from, chosen.info.valid_to) == (date(2022, 1, 1), date(2026, 12, 31))


def test_the_release_carries_no_rule_book_deny_list_or_issue_register(release: Release) -> None:
    # Assert
    assert release.rulebook is None
    assert release.deny_list.entries == ()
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


def test_validation_checks_structure_and_says_no_published_rule_ran(release: Release) -> None:
    # Act
    validation = validate_return(_return(release), release=release)

    # Assert
    assert validation.structure == ()
    assert [finding.code for finding in validation.rules] == ["VAL003"]
    assert "none of its published rules was run" in validation.rules[0].message


def test_a_filing_is_written_only_when_the_caller_accepts_no_rules_ran(
    release: Release, tmp_path: Path
) -> None:
    # Act
    refused = build_filing(_return(release), tmp_path / "refused", release=release)
    accepted = build_filing(
        _return(release), tmp_path / "accepted", release=release, allow_rule_breaks=True
    )

    # Assert
    assert (refused.written, refused.blocked_by) == (False, "rules")
    assert accepted.written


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
    columns = ["table", "sheet", "row", "column", "value"]
    assert reading.ret.facts.select(columns).equals(written.facts.select(columns))


# ── The rule-book commands ────────────────────────────────────────────────────


@pytest.mark.parametrize("command", ["issues", "deny-list"])
def test_the_rule_book_commands_say_the_release_ships_no_rules(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # Act
    status = main(["rulebook", command, "--taxonomy", EBA])

    # Assert
    assert status == EXIT_FAILED
    assert f"taxonomy {EBA} ships no rules" in capsys.readouterr().err
