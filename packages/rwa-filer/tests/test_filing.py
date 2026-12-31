"""
The filing package: when a return is written, what is written, and what is recorded.

The synthetic module has no packaged rule book. Validating it without one is a
``VAL003`` (nothing but structure would have been checked), so each build here
is handed a small rule book of its own: ``SOUND`` satisfies ``FOOTING``.

A build validates and then writes, and the writer is handed the return the
validation has just found structurally sound: it does not check the structure a
second time (``xbrl.writer._write_checked``). What that rests on is pinned in
"What stops a return being written" and counted in "One structure check per
build". Mutation evidence, each probe one change, measured 2026-12-15:

- the build's own stop for a structure finding removed, so the unchecked writer
  is reached: red on ``test_overriding_the_rules_does_not_override_a_structure_finding``,
  ``test_findings_from_reading_the_source_stop_the_file``,
  ``test_a_blocked_build_still_writes_its_evidence``,
  ``test_a_forced_build_is_stopped_by_a_finding_not_by_the_writer_failing``,
  ``test_the_writer_called_on_its_own_still_refuses_what_a_build_would_stop``,
  every case of
  ``test_whatever_the_structure_finding_a_file_is_written_and_says_what_it_left_out``
  (each asks first that the return is stopped by default)
  and ``test_cli_build.py::test_build_refuses_a_structure_error_unless_forced``;
- the public ``write_instance`` writing without acting on its check: red on
  ``xbrl/test_writer.py::test_a_return_with_a_structure_finding_is_not_written``
  and on ``test_the_writer_called_on_its_own_still_refuses_what_a_build_would_stop``;
- the build calling the public, checking writer again: red on
  ``test_a_build_checks_the_structure_once`` (2 checks, as before the change).

A structure finding can be overridden too (``allow_structure_findings``), and the
file then holds what the taxonomy can express and says what it left out. That is
pinned in "A return written despite its structure findings", one broken return
per kind of finding, because the point of the override is that it never ends in
a refusal: the first report of this path was a build that failed at its last
step with the box ticked. Mutation evidence, measured the same day:

- the rule gate asking about every blocking finding, a structure finding
  included, so that overriding the structure alone is refused as a rule break:
  red on ``test_whatever_the_structure_finding_...``,
  ``test_a_file_written_despite_a_structure_finding_holds_the_rest_of_the_return``,
  ``test_the_manifest_lists_what_a_file_written_anyway_leaves_out``,
  ``test_the_manifest_counts_every_cell_left_out_and_lists_the_first_of_them``,
  ``test_a_file_written_anyway_lists_the_facts_of_the_source_it_could_not_place``
  and ``test_a_build_written_despite_a_finding_still_checks_the_structure_once``;
- the writer that leaves cells out used on a return the validation calls
  submittable: red on
  ``test_keys_written_two_ways_are_left_out_of_a_forced_file_and_refuse_a_clean_one``;
- a file written with no fact in it: red on
  ``test_nothing_is_written_when_no_fact_can_be``, and on the command's and the
  dashboard's tests of the same;
- the manifest silent about what was left out: red on
  ``test_the_manifest_lists_what_a_file_written_anyway_leaves_out``, and on the
  command's and the dashboard's tests that read the manifest.

The writer's side of the override is ``xbrl/test_writer_expressible.py``.
"""

from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import polars as pl
import pytest

from boe_builders import T01, book, ref, rule
from pack_builders import VALID_LEI, build_pack, build_return
from rwa_filer import filing
from rwa_filer.filing import (
    BLOCKED_BY_RULES,
    BLOCKED_BY_STRUCTURE,
    build_filing,
    default_name,
)
from rwa_filer.model import CanonicalReturn
from rwa_filer.taxonomy.pack import TaxonomyPack
from rwa_filer.validate import structure
from rwa_filer.validate.checker import FactPosition, Finding
from rwa_filer.xbrl.reader import read_instance
from rwa_filer.xbrl.writer import InstanceOptions, UnwritableReturnError, write_instance

COLUMNS = ["table", "sheet", "open_key", "row", "column", "value", "text_value"]
BASE = f"{VALID_LEI}_TST001_2027-03-31"


@pytest.fixture
def pack(tmp_path: Path) -> TaxonomyPack:
    return build_pack(tmp_path / "pack")


def ret(*rows: tuple[object, ...]) -> CanonicalReturn:
    padded = [(*row, *([None] * (len(COLUMNS) - len(row)))) for row in rows]
    return build_return(pl.DataFrame(padded, schema=COLUMNS, orient="row"))


SOUND = (
    ("T01.00.01.01", None, None, "0010", "0010", 100.0),
    ("T01.00.01.01", None, None, "0020", "0010", 60.0),
    ("T01.00.01.01", None, None, "0030", "0010", 40.0),
)

#: ``total = part one + part two`` on T01, which ``SOUND`` satisfies.
FOOTING = rule(
    "tst_b0001",
    f"{ref(T01, '0010', '0010')} i= {ref(T01, '0020', '0010')} i+ {ref(T01, '0030', '0010')}",
    tables=(T01,),
)
RULES = book(FOOTING)


def test_a_sound_return_is_written_with_its_manifest(pack: TaxonomyPack, tmp_path: Path) -> None:
    # Act
    package = build_filing(ret(*SOUND), tmp_path / "out", pack=pack, rulebook=RULES)

    # Assert
    assert package.written and package.blocked_by is None
    assert package.instance_path == tmp_path / "out" / f"{BASE}.xbrl"
    assert package.manifest_path == tmp_path / "out" / f"{BASE}.manifest.json"
    assert package.zip_path is None and package.upload_path == package.instance_path
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == [
        f"{BASE}.manifest.json",
        f"{BASE}.xbrl",
    ]


def test_the_written_instance_is_the_return(pack: TaxonomyPack, tmp_path: Path) -> None:
    # Act
    package = build_filing(ret(*SOUND), tmp_path, pack=pack, rulebook=RULES)
    assert package.instance_path is not None
    back = read_instance(package.instance_path, pack=pack)

    # Assert
    assert back.findings == ()
    assert back.ret.facts.sort("row")["value"].to_list() == [100.0, 60.0, 40.0]


def test_the_manifest_records_what_was_filed_and_under_which_verdict(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Act
    package = build_filing(ret(*SOUND), tmp_path, pack=pack, rulebook=RULES)
    assert package.manifest_path is not None and package.instance_path is not None
    manifest = json.loads(package.manifest_path.read_text())
    content = package.instance_path.read_bytes()

    # Assert — the checksum is of the bytes on disk.
    assert manifest["instance"] == {
        "file": f"{BASE}.xbrl",
        "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "facts": 3,
        "cells": 3,
        "contexts": 4,
        "filing_indicators": ["T01.00.01"],
        "monetary_decimals": -3,
        "percentage_decimals": 4,
    }
    assert manifest["taxonomy"] == {
        "module": "TST001",
        "version": "1.0.0",
        "entry_point": pack.info.entry_point,
        "status": manifest["taxonomy"]["status"],
        "applies_from": pack.info.valid_from.isoformat(),
        "applies_to": None,
        "run_date": manifest["taxonomy"]["run_date"],
        "chosen_by": "pack",
        "shipped": [],
        "covers_reference_date": True,
    }
    assert manifest["upload"] == f"{BASE}.xbrl" and manifest["zip"] is None
    assert manifest["validation"]["submittable"] is True
    assert manifest["created_at"] is None
    assert manifest["header"]["Entity identifier"] == VALID_LEI


def test_building_twice_gives_identical_files(pack: TaxonomyPack, tmp_path: Path) -> None:
    # Act
    first = build_filing(ret(*SOUND), tmp_path / "a", pack=pack, rulebook=RULES, always_zip=True)
    second = build_filing(ret(*SOUND), tmp_path / "b", pack=pack, rulebook=RULES, always_zip=True)

    # Assert — instance, zip and manifest, byte for byte.
    for one, two in (
        (first.instance_path, second.instance_path),
        (first.zip_path, second.zip_path),
        (first.manifest_path, second.manifest_path),
    ):
        assert one is not None and two is not None
        assert one.read_bytes() == two.read_bytes()


def test_a_creation_time_is_recorded_in_the_instance_and_the_manifest(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Arrange
    options = InstanceOptions(created_at=datetime(2027, 4, 20, 9, 30, tzinfo=UTC))

    # Act
    package = build_filing(ret(*SOUND), tmp_path, pack=pack, rulebook=RULES, options=options)
    assert package.manifest_path is not None and package.instance_path is not None

    # Assert
    assert (
        json.loads(package.manifest_path.read_text())["created_at"] == "2027-04-20T09:30:00+00:00"
    )
    assert b'creationdate="2027-04-20T09:30:00+00:00"' in package.instance_path.read_bytes()


# ---------------------------------------------------------------------------
# The zip
# ---------------------------------------------------------------------------


def test_a_zip_on_request_holds_the_instance_and_nothing_else(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Act
    package = build_filing(ret(*SOUND), tmp_path, pack=pack, rulebook=RULES, always_zip=True)
    assert package.zip_path is not None and package.instance_path is not None

    # Assert — the member keeps the .xbrl extension (Filing Manual rule 1.1).
    with zipfile.ZipFile(package.zip_path) as archive:
        assert archive.namelist() == [f"{BASE}.xbrl"]
        assert archive.read(f"{BASE}.xbrl") == package.instance_path.read_bytes()
    assert package.upload_path == package.zip_path


def test_a_zip_of_an_earlier_build_is_brought_up_to_date(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    """Left as it was, it would hold the earlier figures under the name of this return."""
    # Arrange
    earlier = build_filing(ret(*SOUND), tmp_path, pack=pack, rulebook=RULES, always_zip=True)
    assert earlier.zip_path is not None

    # Act — the figures corrected, and no zip asked for.
    restated = [(*cell[:5], cell[5] and cell[5] * 2) for cell in SOUND]
    package = build_filing(ret(*restated), tmp_path, pack=pack, rulebook=RULES)

    # Assert
    assert package.instance_path is not None
    with zipfile.ZipFile(earlier.zip_path) as archive:
        assert archive.read(f"{BASE}.xbrl") == package.instance_path.read_bytes()
    assert package.upload_path == package.zip_path == earlier.zip_path


def test_an_instance_over_the_threshold_is_zipped_unasked(
    pack: TaxonomyPack, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Filing Manual requires a zip above 10 MB; the threshold is lowered to test it."""
    # Arrange
    monkeypatch.setattr(filing, "ZIP_THRESHOLD_BYTES", 100)

    # Act
    package = build_filing(ret(*SOUND), tmp_path, pack=pack, rulebook=RULES)
    assert package.manifest_path is not None

    # Assert
    assert package.zip_path is not None
    manifest = json.loads(package.manifest_path.read_text())
    assert manifest["upload"] == f"{BASE}.zip"
    assert manifest["zip"]["sha256"] == hashlib.sha256(package.zip_path.read_bytes()).hexdigest()


def test_the_threshold_is_the_filing_manuals_ten_megabytes() -> None:
    """In the megabytes a file's size is quoted in, and the smaller of the two readings."""
    assert filing.ZIP_THRESHOLD_BYTES == 10_000_000


# ---------------------------------------------------------------------------
# What stops a return being written
# ---------------------------------------------------------------------------


def test_overriding_the_rules_does_not_override_a_structure_finding(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Arrange — a figure in a greyed cell.
    broken = ret(*SOUND, ("T01.00.01.01", None, None, "0030", "0020", 0.5))

    # Act — asked to write despite a broken rule, which is another override.
    package = build_filing(broken, tmp_path / "out", pack=pack, allow_rule_breaks=True)

    # Assert — nothing on disk at all.
    assert not package.written and package.blocked_by == BLOCKED_BY_STRUCTURE
    assert not (tmp_path / "out").exists()
    assert [finding.code for finding in package.validation.structure] == ["STR002"]


def test_a_forced_build_is_stopped_by_a_finding_not_by_the_writer_failing(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    """A choice that is not on its cell's list is found by the validation, before any write.

    While the structure check did not look at enumeration values, such a return
    validated as structurally sound and only the writer refused it — and a build
    reaches the writer, on a return with a broken rule, only once the rule
    breaks are overridden. So the failure appeared exactly when the file was
    asked for regardless, as an exception rather than a finding.
    """
    # Arrange — a broken rule (100 against 60 + 30), and free text in a cell
    # that takes a member of tst_ZZ:ZZ1.
    wrong = ret(
        ("T01.00.01.01", None, None, "0010", "0010", 100.0),
        ("T01.00.01.01", None, None, "0020", "0010", 60.0),
        ("T01.00.01.01", None, None, "0030", "0010", 30.0),
        ("T06.00.01.01", None, None, "0010", "0030", None, "Not a member"),
    )

    # Act — asked to write regardless of the rule break.
    package = build_filing(
        wrong,
        tmp_path / "out",
        pack=pack,
        rulebook=RULES,
        options=InstanceOptions(monetary_decimals=0),
        allow_rule_breaks=True,
    )

    # Assert — refused as a finding that names the cell; nothing on disk.
    assert not package.written and package.blocked_by == BLOCKED_BY_STRUCTURE
    (finding,) = package.validation.structure
    assert finding.code == "STR006" and "T06.00.01.01[r0010][c0030]" in finding.message
    assert not (tmp_path / "out").exists()


def test_a_module_no_rule_book_covers_is_not_written_unchecked(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    """With no rule book, only structure would have been checked: VAL003, like no rule run."""
    # Act
    package = build_filing(ret(*SOUND), tmp_path / "out", pack=pack)

    # Assert
    assert not package.written and package.blocked_by == BLOCKED_BY_RULES
    assert [finding.code for finding in package.validation.rules] == ["VAL003"]
    assert package.validation.rules[0].subject == "no_rulebook"


def test_a_broken_rule_stops_the_file_unless_overridden(pack: TaxonomyPack, tmp_path: Path) -> None:
    # Arrange — total 100 against parts of 60 + 30.
    wrong = ret(
        ("T01.00.01.01", None, None, "0010", "0010", 100.0),
        ("T01.00.01.01", None, None, "0020", "0010", 60.0),
        ("T01.00.01.01", None, None, "0030", "0010", 30.0),
    )
    footing = rule(
        "tst_b0001",
        f"{ref(T01, '0010', '0010')} i= {ref(T01, '0020', '0010')} i+ {ref(T01, '0030', '0010')}",
        tables=(T01,),
    )
    rules = book(footing)

    # Act
    exact = InstanceOptions(monetary_decimals=0)
    stopped = build_filing(wrong, tmp_path / "stopped", pack=pack, rulebook=rules, options=exact)
    forced = build_filing(
        wrong,
        tmp_path / "forced",
        pack=pack,
        rulebook=rules,
        options=exact,
        allow_rule_breaks=True,
    )

    # Assert
    assert not stopped.written and stopped.blocked_by == BLOCKED_BY_RULES
    assert not (tmp_path / "stopped").exists()
    assert forced.written and not forced.validation.is_submittable
    assert forced.manifest_path is not None
    recorded = json.loads(forced.manifest_path.read_text())["validation"]
    assert recorded["submittable"] is False
    assert [finding["code"] for finding in recorded["findings"]] == ["VAL001"]


def test_findings_from_reading_the_source_stop_the_file(pack: TaxonomyPack, tmp_path: Path) -> None:
    # Arrange — a sound return, but its source held something unreadable.
    stray = Finding("XBR001", "ERROR", "1 fact(s) are not data points", "ref", "TST001", "", "")

    # Act
    package = build_filing(
        ret(*SOUND), tmp_path / "out", pack=pack, rulebook=RULES, source_findings=[stray]
    )

    # Assert
    assert package.blocked_by == BLOCKED_BY_STRUCTURE
    assert package.validation.structure[0] is stray


# ---------------------------------------------------------------------------
# A return written despite its structure findings
# ---------------------------------------------------------------------------

GREYED = ("T01.00.01.01", None, None, "0030", "0020", 0.5)

#: One broken return per kind of structure finding: the rows added to ``SOUND``,
#: the header fields changed, and the cells the file must then say it left out,
#: each with the finding that names it (``None`` where only the writer could tell).
WRITTEN_ANYWAY: dict[str, tuple[tuple[tuple[object, ...], ...], dict[str, Any], list[Any]]] = {
    "a table the module does not have": (
        (("T99.00.01.01", None, None, "0010", "0010", 1.0),),
        {},
        [("T99.00.01.01[r0010][c0010]", "STR001")],
    ),
    "a greyed cell": ((GREYED,), {}, [("T01.00.01.01[r0030][c0020]", "STR002")]),
    "a sheet the table does not have": (
        (("T02.00.01.01", "0009", None, "0010", "0010", 5.0),),
        {},
        [("T02.00.01.01[z0009][r0010][c0010]", "STR003")],
    ),
    "an open key the table does not accept": (
        (("T03.00.01.01", None, "ZZ", "0010", "0010", 5.0),),
        {},
        [("T03.00.01.01[ZZ][r0010][c0010]", "STR004")],
    ),
    "a row with no key": (
        (("T04.00.01.01", None, None, "1", "0010", 5.0),),
        {},
        [("T04.00.01.01[r1][c0010]", "STR004")],
    ),
    "a key of the wrong type, and the row it leaves without one": (
        (
            ("T04.00.01.01", None, None, "1", "0005", None, "seven"),
            ("T04.00.01.01", None, None, "1", "0010", 5.0),
        ),
        {},
        [("T04.00.01.01[r1][c0005]", "STR004"), ("T04.00.01.01[r1][c0010]", None)],
    ),
    "text where a number is expected": (
        (("T01.00.01.01", None, None, "0010", "0020", None, "n/a"),),
        {},
        [("T01.00.01.01[r0010][c0020]", "STR006")],
    ),
    "a fraction in a whole-number cell": (
        (
            ("T04.00.01.01", None, None, "1", "0005", 7.0),
            ("T04.00.01.01", None, None, "1", "0020", 1.5),
        ),
        {},
        [("T04.00.01.01[r1][c0020]", "STR006")],
    ),
    "a malformed boolean": (
        (("T06.00.01.01", None, None, "0010", "0010", None, "maybe"),),
        {},
        [("T06.00.01.01[r0010][c0010]", "STR006")],
    ),
    "a malformed date": (
        (("T06.00.01.01", None, None, "0010", "0020", None, "31/03/2027"),),
        {},
        [("T06.00.01.01[r0010][c0020]", "STR006")],
    ),
    "a choice that is not on the list": (
        (("T06.00.01.01", None, None, "0010", "0030", None, "Not a member"),),
        {},
        [("T06.00.01.01[r0010][c0030]", "STR006")],
    ),
    "two values for one data point": (
        (
            ("T05.00.01.01", None, None, "0010", "0010", 1_000.0),
            ("T05.00.01.02", None, None, "0010", "0010", 3_000.0),
        ),
        {},
        [("T05.00.01.01[r0010][c0010]", "STR007"), ("T05.00.01.02[r0010][c0010]", "STR007")],
    ),
    # Two copies of a cell that disagree are a duplicate (STR005) and, being
    # one data point with two values, an inconsistent data point too. It is
    # the second that leaves the cell with nothing to be written as, and the
    # one the cell is listed under: an exact duplicate (below) is written.
    "one cell given twice with different values": (
        (
            ("T01.00.01.01", None, None, "0010", "0020", 0.1),
            ("T01.00.01.01", None, None, "0010", "0020", 0.2),
        ),
        {},
        [("T01.00.01.01[r0010][c0020]", "STR007")],
    ),
    # In an open-row table the structure check does not compare data points
    # (each row is its own fact), so it is the writer that finds the two
    # copies cannot both be written — and the duplicate that names the cell.
    "one cell of a keyed row given twice with different values": (
        (
            ("T04.00.01.01", None, None, "1", "0005", 7.0),
            ("T04.00.01.01", None, None, "1", "0010", 5.0),
            ("T04.00.01.01", None, None, "1", "0010", 6.0),
        ),
        {},
        [("T04.00.01.01[r1][c0010]", "STR005")],
    ),
    "two rows with one key and different figures": (
        (
            ("T04.00.01.01", None, None, "1", "0005", 7.0),
            ("T04.00.01.01", None, None, "1", "0010", 5.0),
            ("T04.00.01.01", None, None, "2", "0005", 7.0),
            ("T04.00.01.01", None, None, "2", "0010", 6.0),
        ),
        {},
        [("T04.00.01.01[r1][c0010]", None), ("T04.00.01.01[r2][c0010]", None)],
    ),
    "one cell given twice with the same value": ((SOUND[0],), {}, []),
    "an entity identifier that is not an LEI": ((), {"entity_identifier": "NOT-AN-LEI"}, []),
    "a currency that is not a code": ((), {"currency": "pounds & pence"}, []),
}


@pytest.mark.parametrize("case", WRITTEN_ANYWAY)
def test_whatever_the_structure_finding_a_file_is_written_and_says_what_it_left_out(
    case: str, pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Arrange
    rows, header, left_out = WRITTEN_ANYWAY[case]
    padded = [(*row, *([None] * (len(COLUMNS) - len(row)))) for row in (*SOUND, *rows)]
    broken = build_return(pl.DataFrame(padded, schema=COLUMNS, orient="row"), **header)

    # Act
    stopped = build_filing(broken, tmp_path / "stopped", pack=pack, rulebook=RULES)
    package = build_filing(
        broken, tmp_path / "out", pack=pack, rulebook=RULES, allow_structure_findings=True
    )

    # Assert — stopped by default; written when asked, and never as the whole return.
    assert stopped.blocked_by == BLOCKED_BY_STRUCTURE and not (tmp_path / "stopped").exists()
    assert package.written and package.blocked_by is None
    assert [(item.cell, item.code) for item in package.left_out] == left_out
    assert not package.validation.is_submittable
    assert package.instance is not None and package.instance_path is not None
    # The three sound facts are in the file, and nothing a finding names.
    ElementTree.fromstring(package.instance_path.read_bytes())
    assert package.instance.facts == len(SOUND)


def test_a_file_written_despite_a_structure_finding_holds_the_rest_of_the_return(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Act
    package = build_filing(
        ret(*SOUND, GREYED), tmp_path, pack=pack, rulebook=RULES, allow_structure_findings=True
    )
    assert package.instance_path is not None
    back = read_instance(package.instance_path, pack=pack)

    # Assert — what was written reads back as the sound part, and only that.
    assert back.findings == ()
    assert back.ret.facts.sort("row")["value"].to_list() == [100.0, 60.0, 40.0]


def test_the_manifest_lists_what_a_file_written_anyway_leaves_out(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Act
    package = build_filing(
        ret(*SOUND, GREYED), tmp_path, pack=pack, rulebook=RULES, allow_structure_findings=True
    )
    assert package.manifest_path is not None
    manifest = json.loads(package.manifest_path.read_text())

    # Assert — the cell, the finding that names it, what it held and why it is not written.
    assert manifest["left_out"] == {
        "cells": 1,
        "by_finding": {"STR002": 1},
        "listed": [
            {
                "cell": "T01.00.01.01[r0030][c0020]",
                "finding": "STR002",
                "holds": "0.5",
                "reason": "the taxonomy has no reportable cell there",
            }
        ],
    }
    assert manifest["validation"]["submittable"] is False
    assert manifest["instance"]["cells"] == 3


def test_the_manifest_counts_every_cell_left_out_and_lists_the_first_of_them(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Arrange — two more cells in columns T01 does not have than the manifest lists.
    stray = [
        ("T01.00.01.01", None, None, "0010", f"{9000 + number}", 1.0)
        for number in range(filing.LEFT_OUT_LISTED + 2)
    ]

    # Act
    package = build_filing(
        ret(*SOUND, *stray), tmp_path, pack=pack, rulebook=RULES, allow_structure_findings=True
    )

    # Assert — the counts are of all of them; the list stops where it says it does.
    assert package.manifest_path is not None
    left_out = json.loads(package.manifest_path.read_text())["left_out"]
    assert len(package.left_out) == left_out["cells"] == len(stray)
    assert left_out["by_finding"] == {"STR002": len(stray)}
    assert len(left_out["listed"]) == filing.LEFT_OUT_LISTED
    assert left_out["listed"][0]["cell"] == "T01.00.01.01[r0010][c9000]"


def test_a_manifest_says_nothing_of_cells_left_out_when_none_was(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Act — the override allowed, on a return that needs none.
    package = build_filing(
        ret(*SOUND), tmp_path, pack=pack, rulebook=RULES, allow_structure_findings=True
    )
    assert package.manifest_path is not None

    # Assert
    assert package.left_out == ()
    assert "left_out" not in json.loads(package.manifest_path.read_text())


def test_allowing_the_overrides_changes_nothing_of_a_sound_return(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Act
    plain = build_filing(ret(*SOUND), tmp_path / "plain", pack=pack, rulebook=RULES)
    allowed = build_filing(
        ret(*SOUND),
        tmp_path / "allowed",
        pack=pack,
        rulebook=RULES,
        allow_rule_breaks=True,
        allow_structure_findings=True,
    )

    # Assert — the same instance and the same manifest, byte for byte.
    for one, two in (
        (plain.instance_path, allowed.instance_path),
        (plain.manifest_path, allowed.manifest_path),
    ):
        assert one is not None and two is not None
        assert one.read_bytes() == two.read_bytes()


def test_overriding_the_structure_does_not_override_a_broken_rule(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Arrange — total 100 against parts of 60 + 30, and a figure in a greyed cell.
    wrong = ret(SOUND[0], SOUND[1], ("T01.00.01.01", None, None, "0030", "0010", 30.0), GREYED)
    exact = InstanceOptions(monetary_decimals=0)

    # Act
    half = build_filing(
        wrong,
        tmp_path / "half",
        pack=pack,
        rulebook=RULES,
        options=exact,
        allow_structure_findings=True,
    )
    both = build_filing(
        wrong,
        tmp_path / "both",
        pack=pack,
        rulebook=RULES,
        options=exact,
        allow_structure_findings=True,
        allow_rule_breaks=True,
    )

    # Assert — each override answers for its own kind of finding.
    assert half.blocked_by == BLOCKED_BY_RULES and not (tmp_path / "half").exists()
    assert both.written and [item.cell for item in both.left_out] == ["T01.00.01.01[r0030][c0020]"]


@pytest.mark.parametrize(
    "rows", [(GREYED,), ()], ids=["nothing the taxonomy can express", "no fact at all"]
)
def test_nothing_is_written_when_no_fact_can_be(
    rows: tuple[tuple[object, ...], ...], pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Arrange
    padded = [(*row, *([None] * (len(COLUMNS) - len(row)))) for row in rows]
    schema = dict.fromkeys(COLUMNS[:5], pl.String) | {"value": pl.Float64, "text_value": pl.String}
    hollow = build_return(pl.DataFrame(padded, schema=schema, orient="row"))

    # Act — every override given.
    package = build_filing(
        hollow,
        tmp_path / "out",
        pack=pack,
        rulebook=RULES,
        allow_rule_breaks=True,
        allow_structure_findings=True,
    )

    # Assert — an instance with no fact is not a file to look at.
    assert not package.written and package.blocked_by == BLOCKED_BY_STRUCTURE
    assert not (tmp_path / "out").exists()


def test_a_file_written_anyway_lists_the_facts_of_the_source_it_could_not_place(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    """Read from an XBRL file, a fact with no cell in the module never reaches the return.

    The reader reports it (``XBR001``; ``XBR002`` for one shown only in a
    template the file does not declare) and leaves it out of the facts it hands
    on. A file written from those facts cannot hold it, so a file written
    anyway says so: the source held it, and this file does not.
    """
    # Arrange — a sound return, read from a source that held two facts more.
    unknown = Finding(
        "XBR001",
        "ERROR",
        "1 fact(s) are not data points",
        "ref",
        "TST001",
        "",
        "",
        positions=(FactPosition(value=7.0, source_ref="tst_met:mi99 [tst_dim:BAS=tst_BA:x9]"),),
    )
    orphaned = Finding(
        "XBR002",
        "ERROR",
        "1 fact(s) appear only in templates the file does not declare",
        "ref",
        "1.7.1",
        "",
        "",
        positions=(FactPosition(text_value="true", source_ref="tst_met:bi7"),),
    )
    # A breach of a filing rule is about the source file, not about a fact the
    # return lost: nothing of it is left out.
    breach = Finding(
        "XBR003",
        "ERROR",
        "Filing Manual rule 2.7 requires that no context is unused; 1 breach(es) found.",
        "ref",
        "2.7",
        "",
        "",
        positions=(FactPosition(source_ref="context c9", detail="rule 2.7"),),
    )

    # Act
    package = build_filing(
        ret(*SOUND),
        tmp_path,
        pack=pack,
        rulebook=RULES,
        source_findings=[unknown, orphaned, breach],
        allow_structure_findings=True,
    )

    # Assert — written, with the two facts named by what they report.
    assert package.written and not package.validation.is_submittable
    assert [(item.cell, item.code, item.holds) for item in package.left_out] == [
        ("tst_met:mi99 [tst_dim:BAS=tst_BA:x9]", "XBR001", "7"),
        ("tst_met:bi7", "XBR002", "'true'"),
    ]
    assert package.instance is not None and package.instance.facts == len(SOUND)
    assert package.manifest_path is not None
    manifest = json.loads(package.manifest_path.read_text())
    assert manifest["left_out"]["by_finding"] == {"XBR001": 1, "XBR002": 1}


def test_one_sheet_named_two_ways_is_one_sheet_reported_twice(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    """A country's code and its qualified name are one member, and one fact in the file.

    The verdict says so, and a file written in spite of it leaves both figures
    out: which of the two is the return's is for the preparer to say.
    """
    # Arrange
    twice = (
        ("T03.00.01.01", None, "GB", "0010", "0010", 1.0),
        ("T03.00.01.01", None, "eba_GA:GB", "0010", "0010", 2.0),
    )

    # Act
    refused = build_filing(ret(*SOUND, *twice), tmp_path / "no", pack=pack, rulebook=RULES)
    forced = build_filing(
        ret(*SOUND, *twice),
        tmp_path / "forced",
        pack=pack,
        rulebook=RULES,
        allow_structure_findings=True,
    )

    # Assert
    assert not refused.written
    assert {finding.code for finding in refused.validation.structure} == {
        structure.FINDING_DUPLICATE_FACT,
        structure.FINDING_INCONSISTENT_DATAPOINT,
    }
    assert forced.written
    assert [(item.cell, item.code) for item in forced.left_out] == [
        ("T03.00.01.01[GB][r0010][c0010]", structure.FINDING_INCONSISTENT_DATAPOINT)
    ]


# ---------------------------------------------------------------------------
# One structure check per build
# ---------------------------------------------------------------------------


def _structure_checks(monkeypatch: pytest.MonkeyPatch) -> list[CanonicalReturn]:
    """Count ``check_structure`` calls, in every module that has imported it.

    Each importer holds its own name for the function, so the count is put on
    all of them: a new call site in a module already loaded is counted too.
    """
    real = structure.check_structure
    checked: list[CanonicalReturn] = []

    def counting(ret: CanonicalReturn, *args: Any, **kwargs: Any) -> list[Finding]:
        checked.append(ret)
        return real(ret, *args, **kwargs)

    importers = [
        module
        for name, module in list(sys.modules.items())
        if name.startswith("rwa_filer") and getattr(module, "check_structure", None) is real
    ]
    assert {"rwa_filer.validate.returns", "rwa_filer.xbrl.writer"} <= {
        module.__name__ for module in importers
    }, "the validation and the writer must both be counted"
    for module in importers:
        monkeypatch.setattr(module, "check_structure", counting)
    return checked


@pytest.mark.parametrize("with_evidence", [False, True])
def test_a_build_checks_the_structure_once(
    with_evidence: bool, pack: TaxonomyPack, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange — the count is live on the writer: called on its own, it checks.
    sound = ret(*SOUND)
    checked = _structure_checks(monkeypatch)
    write_instance(sound, pack)
    assert len(checked) == 1, "the writer's own check is not being counted"
    checked.clear()

    # Act
    package = build_filing(
        sound,
        tmp_path / "out",
        pack=pack,
        rulebook=RULES,
        evidence=tmp_path / "e.jsonl" if with_evidence else None,
    )

    # Assert
    assert package.written
    assert len(checked) == 1, f"{len(checked)} structure checks in one build"
    assert checked[0] is sound


def test_a_build_written_despite_a_finding_still_checks_the_structure_once(
    pack: TaxonomyPack, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange
    broken = ret(*SOUND, GREYED)
    checked = _structure_checks(monkeypatch)

    # Act
    package = build_filing(
        broken, tmp_path / "out", pack=pack, rulebook=RULES, allow_structure_findings=True
    )

    # Assert — what is left out comes from the findings of that one check.
    assert package.written and len(package.left_out) == 1
    assert len(checked) == 1, f"{len(checked)} structure checks in one build"


def test_the_writer_called_on_its_own_still_refuses_what_a_build_would_stop(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Arrange — a figure in a greyed cell, on top of a sound return.
    broken = ret(*SOUND, ("T01.00.01.01", None, None, "0030", "0020", 0.5))

    # Act
    package = build_filing(broken, tmp_path / "out", pack=pack, rulebook=RULES)

    # Assert — the build stops it, and so does the writer anyone else calls.
    assert package.blocked_by == BLOCKED_BY_STRUCTURE
    assert not (tmp_path / "out").exists()
    with pytest.raises(UnwritableReturnError, match="1 structure finding"):
        write_instance(broken, pack)


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def test_a_name_may_be_given(pack: TaxonomyPack, tmp_path: Path) -> None:
    package = build_filing(ret(*SOUND), tmp_path, pack=pack, rulebook=RULES, name="q1-return")

    assert package.instance_path == tmp_path / "q1-return.xbrl"


def test_the_default_name_is_safe_as_a_file_name() -> None:
    # Arrange — an identifier under a scheme that allows punctuation.
    sample = build_return(
        pl.DataFrame({"table": ["T"], "row": ["1"], "column": ["1"], "value": [1.0]}),
        entity_identifier="12/34 56",
        module="TST-001",
    )

    # Act / Assert
    assert default_name(sample) == "123456_TST001_2027-03-31"


def test_validation_uses_the_accuracy_the_file_is_written_with(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    """A 10-unit gap: within rounding when stated to thousands, a break when stated to units.

    The file's ``decimals`` are what the gateway's comparisons allow for, so the
    validation that decides whether to write must use the same.
    """
    # Arrange — total 100 against parts of 60 + 30.
    wrong = ret(
        ("T01.00.01.01", None, None, "0010", "0010", 100.0),
        ("T01.00.01.01", None, None, "0020", "0010", 60.0),
        ("T01.00.01.01", None, None, "0030", "0010", 30.0),
    )
    footing = rule(
        "tst_b0001",
        f"{ref(T01, '0010', '0010')} i= {ref(T01, '0020', '0010')} i+ {ref(T01, '0030', '0010')}",
        tables=(T01,),
    )

    # Act
    thousands = build_filing(wrong, tmp_path / "a", pack=pack, rulebook=book(footing))
    units = build_filing(
        wrong,
        tmp_path / "b",
        pack=pack,
        rulebook=book(footing),
        options=InstanceOptions(monetary_decimals=0),
    )

    # Assert
    assert thousands.written and thousands.validation.is_submittable
    assert not units.written and units.blocked_by == BLOCKED_BY_RULES


def test_a_reference_date_outside_the_release_is_warned_of_and_still_built(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    """``STR011`` is about the release chosen: it never stops a build."""
    # Arrange — the pack applies from 2027-01-01.
    early = build_return(
        pl.DataFrame(
            [(*row, *([None] * (len(COLUMNS) - len(row)))) for row in SOUND],
            schema=COLUMNS,
            orient="row",
        ),
        reference_date=pack.info.valid_from.replace(year=pack.info.valid_from.year - 1),
    )

    # Act
    package = build_filing(early, tmp_path / "out", pack=pack, rulebook=RULES)

    # Assert
    assert package.written and package.blocked_by is None
    assert [finding.code for finding in package.validation.release_findings] == ["STR011"]
    assert package.validation.structure == ()


# ---------------------------------------------------------------------------
# The evidence behind the verdict
# ---------------------------------------------------------------------------


def test_the_manifest_binds_the_evidence_the_build_wrote(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    # Act
    package = build_filing(
        ret(*SOUND), tmp_path / "out", pack=pack, rulebook=RULES, evidence=tmp_path / "e.jsonl"
    )

    # Assert — the manifest names the file by checksum, so a sign-off covers it.
    assert package.written and package.evidence is not None and package.manifest_path is not None
    manifest = json.loads(package.manifest_path.read_text())
    recorded = manifest["evidence"]
    assert recorded["file"] == "e.jsonl"
    assert recorded["sha256"] == hashlib.sha256((tmp_path / "e.jsonl").read_bytes()).hexdigest()
    assert recorded["evidence_id"] == manifest["identity"]["evidence_id"]
    assert manifest["validation"]["status"] == "CLEAN"


def test_a_blocked_build_still_writes_its_evidence(pack: TaxonomyPack, tmp_path: Path) -> None:
    # Arrange — a figure in a greyed cell: nothing may be written.
    broken = ret(*SOUND, ("T01.00.01.01", None, None, "0030", "0020", 0.5))

    # Act
    package = build_filing(
        broken, tmp_path / "out", pack=pack, rulebook=RULES, evidence=tmp_path / "e.jsonl.gz"
    )

    # Assert
    assert not package.written and package.blocked_by == BLOCKED_BY_STRUCTURE
    assert package.evidence is not None and package.evidence.records["structure_exception"] == 1


def test_a_build_without_evidence_records_none(pack: TaxonomyPack, tmp_path: Path) -> None:
    # Act
    package = build_filing(ret(*SOUND), tmp_path / "out", pack=pack, rulebook=RULES)

    # Assert
    assert package.evidence is None and package.manifest_path is not None
    assert json.loads(package.manifest_path.read_text())["evidence"] is None


def test_the_manifest_carries_the_publisher_issue_labels(
    pack: TaxonomyPack, tmp_path: Path
) -> None:
    """A break a known issue explains is filed as it is, and the manifest says which issue."""
    # Arrange
    from dataclasses import replace

    from boe_builders import issue_register
    from rwa_filer.release import release_for_pack

    broken = ret(
        (T01, None, None, "0010", "0010", 100_000.0, None),
        (T01, None, None, "0020", "0010", 60_000.0, None),
        (T01, None, None, "0030", "0010", 30_000.0, None),
    )
    release = replace(release_for_pack(pack, RULES), issues=issue_register(FOOTING))

    # Act
    package = build_filing(broken, tmp_path, release=release, allow_rule_breaks=True)
    assert package.manifest_path is not None
    manifest = json.loads(package.manifest_path.read_text())

    # Assert
    validation = manifest["validation"]
    labelled = [item for item in validation["findings"] if item["publisher_issues"]]
    assert validation["submittable"] is False
    assert [item["publisher_issues"] for item in labelled] == [["PI-01"]]
    assert [item["issue"] for item in validation["summary"]["publisher_issues"]] == ["PI-01"]
