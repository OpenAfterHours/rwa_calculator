"""The ``rwa-filer build`` command and XBRL input to ``validate``, on the packaged pack."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from pack_builders import VALID_LEI
from rwa_filer.cli import EXIT_FAILED, EXIT_OK, main

HEADER_ARGS = ["--entity", VALID_LEI, "--reference-date", "2027-03-31", "--module", "PRA001"]
BASE = f"{VALID_LEI}_PRA001_2027-03-31"

#: One reported zero in a real PRA001 cell (OF 07.00, corporates, original
#: exposure). Every rule that reads the cell runs, and holds.
GOOD_CSV = "table,sheet,row,column,value\nOF07.00.01.01,0008,0010,0010,0\n"

#: An exposure and a value adjustment, and nothing else. Structurally sound, and
#: a broken rule: the exposure net of adjustments (column 0040) is unreported,
#: so zero to the regulator, and 995,000 is not zero.
BROKEN_CSV = (
    "table,sheet,row,column,value\n"
    "OF07.00.01.01,0008,0010,0010,1000000\n"
    "OF07.00.01.01,0008,0010,0030,-5000\n"
)


#: The reported zero of ``GOOD_CSV``, and the same cell on sheet 0014, which
#: OF 07.00 does not have: a structure finding (STR003), and one cell the
#: taxonomy cannot express beside one it can.
UNEXPRESSIBLE_CSV = GOOD_CSV + "OF07.00.01.01,0014,0010,0010,1\n"


def _csv(tmp_path: Path, text: str = BROKEN_CSV) -> Path:
    path = tmp_path / "facts.csv"
    path.write_text(text)
    return path


def test_build_writes_nothing_while_the_rule_checks_do_not_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Act
    code = main(["build", str(_csv(tmp_path)), "--out", str(tmp_path / "out"), *HEADER_ARGS])

    # Assert
    out = capsys.readouterr().out
    assert code == EXIT_FAILED
    assert "NOT WRITTEN" in out and "--force" in out
    assert not (tmp_path / "out").exists()


def test_a_refused_build_says_that_an_earlier_file_is_still_there(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The folder holds a file to upload, and it is not of the figures just refused."""
    # Arrange
    out = tmp_path / "out"
    assert main(["build", str(_csv(tmp_path, GOOD_CSV)), "--out", str(out), *HEADER_ARGS]) == 0
    written = (out / f"{BASE}.xbrl").read_bytes()
    capsys.readouterr()

    # Act
    code = main(["build", str(_csv(tmp_path)), "--out", str(out), *HEADER_ARGS])

    # Assert
    printed = capsys.readouterr().out
    assert code == EXIT_FAILED
    assert f"{BASE}.xbrl is from an earlier build" in printed
    assert (out / f"{BASE}.xbrl").read_bytes() == written


def test_build_with_force_writes_the_package_and_still_reports_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Act
    code = main(
        [
            "build",
            str(_csv(tmp_path)),
            "--out",
            str(tmp_path / "out"),
            *HEADER_ARGS,
            "--force",
            "--zip",
            "--no-timestamp",
            "--monetary-decimals",
            "2",
        ]
    )

    # Assert — written, but the exit code still says "not submittable".
    out = capsys.readouterr().out
    assert code == EXIT_FAILED
    assert f"{BASE}.xbrl: 2 fact(s) from 2 cell(s), 1 template(s) reported" in out
    assert "Diagnostic file only. Do not submit." in out
    assert "this is the file to upload" not in out
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == [
        f"{BASE}.manifest.json",
        f"{BASE}.xbrl",
        f"{BASE}.zip",
    ]
    text = (tmp_path / "out" / f"{BASE}.xbrl").read_text()
    assert 'decimals="2" unitRef="uGBP">1000000<' in text and "creationdate" not in text
    manifest = json.loads((tmp_path / "out" / f"{BASE}.manifest.json").read_text())
    assert manifest["validation"]["submittable"] is False
    assert "left_out" not in manifest
    assert "VAL001" in [finding["code"] for finding in manifest["validation"]["findings"]]
    assert manifest["instance"]["monetary_decimals"] == 2


def test_build_writes_a_return_that_passes_and_exits_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Act — no --force: nothing blocks this one.
    code = main(
        [
            "build",
            str(_csv(tmp_path, GOOD_CSV)),
            "--out",
            str(tmp_path / "out"),
            *HEADER_ARGS,
            "--zip",
        ]
    )

    # Assert — and the creation time is stamped unless asked otherwise.
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert out.startswith("SUBMITTABLE") and "NOT WRITTEN" not in out
    assert "this is the file to upload" in out and "Do not submit" not in out
    assert "creationdate=" in (tmp_path / "out" / f"{BASE}.xbrl").read_text()


def test_build_refuses_a_structure_error_unless_forced(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    path = _csv(tmp_path, UNEXPRESSIBLE_CSV)

    # Act
    code = main(["build", str(path), "--out", str(tmp_path / "out"), *HEADER_ARGS])

    # Assert — nothing written, and the way to get the file is named.
    out = capsys.readouterr().out
    assert code == EXIT_FAILED
    assert "STR003" in out and "cannot be expressed in the taxonomy" in out
    assert "NOT WRITTEN" in out and "--force" in out
    assert not (tmp_path / "out").exists()


def test_build_with_force_writes_what_can_be_expressed_and_lists_what_it_left_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    path = _csv(tmp_path, UNEXPRESSIBLE_CSV)

    # Act
    code = main(["build", str(path), "--out", str(tmp_path / "out"), *HEADER_ARGS, "--force"])

    # Assert — a file, the cell it does not hold, and still a failure.
    out = capsys.readouterr().out
    assert code == EXIT_FAILED
    assert out.startswith("BLOCKED") and "NOT WRITTEN" not in out
    assert "Diagnostic file only. Do not submit." in out
    assert "Left out 1 cell(s)" in out
    assert "OF07.00.01.01[z0014][r0010][c0010]" in out and "not the whole return" in out
    instance = (tmp_path / "out" / f"{BASE}.xbrl").read_text()
    assert instance.count("<eba_met:") == 1
    manifest = json.loads((tmp_path / "out" / f"{BASE}.manifest.json").read_text())
    assert manifest["left_out"]["cells"] == 1
    assert manifest["left_out"]["by_finding"] == {"STR003": 1}
    assert manifest["validation"]["submittable"] is False


def test_build_with_force_names_the_first_cells_it_left_out_and_counts_the_rest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange — the reported zero, and twelve figures in columns OF 07.00 does not have.
    stray = "".join(f"OF07.00.01.01,0008,0010,{9000 + number},1\n" for number in range(12))
    path = _csv(tmp_path, GOOD_CSV + stray)

    # Act
    main(["build", str(path), "--out", str(tmp_path / "out"), *HEADER_ARGS, "--force"])

    # Assert — ten named, the other two counted, and where the rest are.
    out = capsys.readouterr().out
    assert "Left out 12 cell(s)" in out
    assert "[c9009]" in out and "[c9010]" not in out
    assert "... and 2 more; the manifest lists them" in out


def test_build_with_force_writes_nothing_when_no_fact_can_be_expressed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange — the one cell of the return is on a sheet OF 07.00 does not have.
    path = _csv(tmp_path, "table,sheet,row,column,value\nOF07.00.01.01,0014,0010,0010,1\n")

    # Act
    code = main(["build", str(path), "--out", str(tmp_path / "out"), *HEADER_ARGS, "--force"])

    # Assert
    out = capsys.readouterr().out
    assert code == EXIT_FAILED
    assert "NOT WRITTEN" in out and "no fact of the return can be expressed" in out
    assert not (tmp_path / "out").exists()


def test_a_forced_build_from_an_instance_lists_the_facts_it_could_not_place(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange — a written instance, with its one fact repeated in the context
    # that has no dimensions: a metric and members no cell of the module has.
    main(["build", str(_csv(tmp_path, GOOD_CSV)), "--out", str(tmp_path / "first"), *HEADER_ARGS])
    written = (tmp_path / "first" / f"{BASE}.xbrl").read_text()
    fact = re.search(r'  <(eba_met:\w+) contextRef="\w+"([^>]*)>0</\1>\n', written)
    assert fact is not None
    stray = f'  <{fact.group(1)} contextRef="c0"{fact.group(2)}>5</{fact.group(1)}>\n'
    source = tmp_path / "source.xbrl"
    source.write_text(written.replace(fact.group(0), fact.group(0) + stray))
    capsys.readouterr()

    # Act
    stopped = main(["build", str(source), "--out", str(tmp_path / "stopped")])
    forced = main(["build", str(source), "--out", str(tmp_path / "out"), "--force"])

    # Assert — stopped by the reader's finding; forced, written without the
    # fact the return never held, and saying so.
    out = capsys.readouterr().out
    assert (stopped, forced) == (EXIT_FAILED, EXIT_FAILED)
    assert not (tmp_path / "stopped").exists()
    assert "Left out 1 cell(s)" in out and f"{fact.group(1)} [XBR001] holds 5" in out
    assert (tmp_path / "out" / f"{BASE}.xbrl").read_text().count("<eba_met:") == 1
    manifest = json.loads((tmp_path / "out" / f"{BASE}.manifest.json").read_text())
    assert manifest["left_out"]["by_finding"] == {"XBR001": 1}


def test_a_written_instance_validates_like_the_table_it_came_from(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``validate`` reads the .xbrl — and the .zip — with no header options at all."""
    # Arrange
    main(
        ["build", str(_csv(tmp_path)), "--out", str(tmp_path / "out"), *HEADER_ARGS]
        + ["--force", "--zip"]
    )
    capsys.readouterr()

    # Act
    main(["validate", str(tmp_path / "out" / f"{BASE}.xbrl"), "--format", "json"])
    from_instance = json.loads(capsys.readouterr().out)
    main(["validate", str(tmp_path / "out" / f"{BASE}.zip"), "--format", "json"])
    from_zip = json.loads(capsys.readouterr().out)
    main(["validate", str(_csv(tmp_path)), *HEADER_ARGS, "--format", "json"])
    from_table = json.loads(capsys.readouterr().out)

    # Assert — the same facts in two containers: one evidence id, two file fingerprints.
    instance_identity, zip_identity = from_instance.pop("identity"), from_zip.pop("identity")
    assert instance_identity["evidence_id"] == zip_identity["evidence_id"]
    assert (instance_identity["input"]["format"], zip_identity["input"]["format"]) == (
        "xbrl",
        "zip",
    )
    assert instance_identity["input"]["file_sha256"] != zip_identity["input"]["file_sha256"]
    assert from_instance == from_zip
    for key in ("header", "taxonomy", "submittable", "facts", "tables", "summary", "findings"):
        assert from_instance[key] == from_table[key], key


def test_a_file_that_is_not_an_instance_is_a_clean_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    path = tmp_path / "broken.xbrl"
    path.write_text("<not-xbrl/>")

    # Act
    code = main(["validate", str(path)])

    # Assert
    assert code == EXIT_FAILED
    assert "not an XBRL instance" in capsys.readouterr().err
