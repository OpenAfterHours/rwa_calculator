"""The write actions through HTTP: draft overrides, build, sign off, verify, download.

The return is the one the CLI workflow tests use: it breaks a published rule as
it comes, and two overrides — zero the exposure, take the adjustment out — make
it fileable. A build from the dashboard must be the build ``rwa-filer build``
makes from the same return and overrides, byte for byte.
"""

from __future__ import annotations

import re
from html import unescape
from typing import TYPE_CHECKING

import pytest

from dash_builders import BROKEN_CSV, CELL, HEADER, HEADER_ARGS_CLI, draft, make_fileable
from rwa_filer import filing
from rwa_filer.cli import main
from rwa_filer.dash import filing as dash_filing
from rwa_filer.dash.filing import parse_value
from rwa_filer.workflow.ledger import EVENT_ADJUSTMENT, EVENT_BUILD, EVENT_SIGNOFF, read_ledger
from rwa_filer.xbrl.writer import UnwritableReturnError

if TYPE_CHECKING:
    from pathlib import Path

    from httpx import Response
    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn, Workspace

ADJUSTMENTS_CSV = (
    "table,sheet,row,column,value,reason,remove\n"
    "OF07.00.01.01,0008,0010,0010,0,Booked to the wrong class,\n"
    "OF07.00.01.01,0008,0010,0030,,Follows the exposure,yes\n"
)


#: BROKEN with a figure in a column OF 07.00 does not have: a structure finding
#: (STR002) on top of the broken rules.
UNPLACEABLE_CSV = BROKEN_CSV + "OF07.00.01.01,0008,0010,9999,5\n"
#: BROKEN with free text in a cell that takes a choice from a list (C 34.01, the
#: one enumeration cell of the module in a table of fixed rows and one sheet).
UNLISTED_CHOICE_CSV = BROKEN_CSV + "C34.01.01.02,,0070,0100,Not a member\n"


def _build(client: TestClient, opened: OpenedReturn, out: Path, **fields: str) -> str:
    return _build_response(client, opened, out, **fields).text


def _build_response(
    client: TestClient, opened: OpenedReturn, out: Path | str, **fields: str
) -> Response:
    data = {"directory": str(out), "author": "A. Preparer", "reproducible": "yes", **fields}
    return client.post(f"/returns/{opened.return_id}/build", data=data)


def _opened(workspace: Workspace, tmp_path: Path, csv: str) -> OpenedReturn:
    path = tmp_path / "return.csv"
    path.write_text(csv)
    return workspace.open(path, HEADER)


# ---------------------------------------------------------------------------
# Drafting overrides
# ---------------------------------------------------------------------------


def test_a_drafted_override_shows_on_the_grid_and_on_the_filing_page(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Act
    grid = draft(client, broken, "0010", value="0", reason="Booked to the wrong class")
    filing = client.get(f"/returns/{broken.return_id}/filing").text

    # Assert
    cell = re.search(
        r'<td class="([^"]*)"[^>]*>\s*<a href="[^"]*\?row=0010&amp;col=0010(?:&amp;|")', grid
    )
    assert cell is not None and "cell-adjusted" in cell.group(1)
    assert "OF07.00.01.01[z0008][r0010][c0010]" in filing
    assert "Booked to the wrong class" in filing


def test_a_value_that_is_not_a_number_is_refused_on_the_grid(
    client: TestClient, workspace: Workspace, broken: OpenedReturn
) -> None:
    # Act
    page = draft(client, broken, "0010", value="lots", reason="Typo")

    # Assert
    assert 'id="flash"' in page and "is not a number" in unescape(page)
    assert workspace.adjustments(broken.return_id) == ()


def test_removing_a_cell_the_return_does_not_report_is_refused(
    client: TestClient, workspace: Workspace, broken: OpenedReturn
) -> None:
    # Act — column 0040 is empty in this return.
    page = draft(client, broken, "0040", remove="yes", reason="Not needed")

    # Assert
    assert 'id="flash"' in page
    assert workspace.adjustments(broken.return_id) == ()


def test_a_drafted_override_can_be_withdrawn(
    client: TestClient, workspace: Workspace, broken: OpenedReturn
) -> None:
    # Arrange
    draft(client, broken, "0010", value="0", reason="Booked to the wrong class")

    # Act
    client.post(f"/returns/{broken.return_id}/adjustments/drop", data={**CELL, "col": "0010"})

    # Assert
    assert workspace.adjustments(broken.return_id) == ()


def test_the_overrides_are_checked_before_anything_is_built(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange
    make_fileable(client, broken)

    # Act — no button to press: the page checks them as it is drawn.
    page = client.get(f"/returns/{broken.return_id}/filing").text

    # Assert — blocked as opened; nothing blocks with the overrides.
    blocking = len(broken.validation.blocking)
    assert blocking > 0
    assert "With these overrides: nothing blocks submission" in page
    assert f"Blocking findings {blocking} → 0" in page


def test_filing_filters_rule_changes_and_keeps_the_blocking_total(
    client: TestClient, workspace: Workspace, clean_csv: Path
) -> None:
    opened = workspace.open(clean_csv, HEADER)
    base = f"/returns/{opened.return_id}"
    draft(
        client, opened, "0101", table="OF08.01.01.01", sheet="0006", value="0", reason="Test zero"
    )
    before = client.get(f"{base}/filing")
    assert 'data-rule="boe_b1039"' in before.text

    reviewed = client.post(f"{base}/review", data={"section": "filing", "hide_zero": "1"})

    assert 'data-rule="boe_b1039"' not in reviewed.text
    assert (
        reviewed.context["view"].effect.blocking_after
        == before.context["view"].effect.blocking_after
        > 0
    )


@pytest.mark.parametrize(
    ("text", "data_type", "expected"),
    [
        ("1,250,000", "monetary", (1_250_000.0, None)),
        ("0.45%", "percentage", (0.0045, None)),
        ("0.0045", "percentage", (0.0045, None)),
        ("eba_GA:GB", "enumeration", (None, "eba_GA:GB")),
    ],
)
def test_a_typed_value_is_read_as_the_cell_states_it(
    text: str, data_type: str, expected: tuple[float | None, str | None]
) -> None:
    # Act
    number, words = parse_value(text, data_type)

    # Assert
    assert words == expected[1]
    if expected[0] is None:
        assert number is None
    else:
        assert number == pytest.approx(expected[0])


def test_an_empty_value_is_refused() -> None:
    with pytest.raises(ValueError, match="Give the value"):
        parse_value("  ", "monetary")


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------


def test_overrides_are_built_only_against_a_name(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Arrange
    make_fileable(client, broken)

    # Act
    response = client.post(
        f"/returns/{broken.return_id}/build", data={"directory": str(tmp_path / "out")}
    )

    # Assert
    assert response.status_code == 400
    assert "recorded against a name" in response.text
    assert not (tmp_path / "out").exists()


def test_the_dashboard_builds_byte_for_byte_what_the_cli_builds(
    client: TestClient, broken: OpenedReturn, broken_csv: Path, tmp_path: Path
) -> None:
    # Arrange — the same return and overrides, through the CLI.
    (tmp_path / "adjustments.csv").write_text(ADJUSTMENTS_CSV)
    main(
        [
            "build",
            str(broken_csv),
            "--out",
            str(tmp_path / "cli"),
            *HEADER_ARGS_CLI,
            "--no-timestamp",
            "--adjustments",
            str(tmp_path / "adjustments.csv"),
            "--author",
            "A. Preparer",
        ]
    )
    make_fileable(client, broken)

    # Act
    page = _build(client, broken, tmp_path / "dash")

    # Assert — the same files, and the same instance and manifest bytes.
    assert "Package written" in page
    cli = {path.name: path for path in (tmp_path / "cli").iterdir()}
    dash = {path.name: path for path in (tmp_path / "dash").iterdir()}
    assert sorted(dash) == sorted(cli)
    for name in dash:
        if name.endswith((".xbrl", ".manifest.json")):
            assert dash[name].read_bytes() == cli[name].read_bytes(), name


def test_a_build_records_the_overrides_and_itself_in_the_ledger(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Arrange
    make_fileable(client, broken)

    # Act
    _build(client, broken, tmp_path / "out")

    # Assert
    (ledger,) = (tmp_path / "out").glob("*.ledger.jsonl")
    entries = read_ledger(ledger)
    assert [entry.event for entry in entries] == [EVENT_ADJUSTMENT, EVENT_BUILD]
    assert {entry.author for entry in entries} == {"A. Preparer"}


def test_a_blocked_return_is_not_written_unless_written_anyway(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Act
    refused = _build(client, broken, tmp_path / "refused")
    forced = _build(client, broken, tmp_path / "forced", force="yes")

    # Assert
    assert "Nothing was written" in refused and not (tmp_path / "refused").exists()
    assert "Package written" in forced and "Written anyway" in forced


# ---------------------------------------------------------------------------
# A build that writes nothing says why, and what to do
# ---------------------------------------------------------------------------
#
# A return with a broken rule reaches the writing of its files only once "write
# it anyway" is chosen, so whatever stops the file there — a structure finding,
# a folder that cannot be written to — is met for the first time with the box
# ticked. Each of these is what the page then says.


def test_a_build_a_structure_finding_stops_names_the_finding(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    # Arrange
    opened = _opened(workspace, tmp_path, UNPLACEABLE_CSV)

    # Act — asked to write regardless.
    page = unescape(_build(client, opened, tmp_path / "out", force="yes"))

    # Assert — which finding, in which cell, and where to see all of them.
    assert "Nothing was written" in page and not (tmp_path / "out").exists()
    outcome = page[page.index('id="package"') :]
    assert "STR002" in outcome and "OF07.00.01.01[z0008][r0010][c9999]" in outcome
    assert f"/returns/{opened.return_id}#structure-findings" in outcome


def test_write_it_anyway_is_not_offered_while_a_structure_finding_stands(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    # Arrange
    opened = _opened(workspace, tmp_path, UNPLACEABLE_CSV)

    # Act
    page = unescape(client.get(f"/returns/{opened.return_id}/filing").text)

    # Assert — the box could change nothing, so the form says what must be fixed instead.
    form = page[page.index('id="build"') :]
    assert 'name="force"' not in page
    assert "STR002" in form and "OF07.00.01.01[z0008][r0010][c9999]" in form


def test_a_choice_not_on_its_cells_list_stops_the_build_as_a_named_finding(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    # Arrange — free text where the cell takes one of a list of choices.
    opened = _opened(workspace, tmp_path, UNLISTED_CHOICE_CSV)

    # Act — asked to write regardless of the rule breaks.
    response = _build_response(client, opened, tmp_path / "out", force="yes")

    # Assert — a finding with the cell and what it holds, not a failure of the build.
    page = unescape(response.text)
    assert response.status_code == 200 and "Nothing was written" in page
    assert 'id="filing-error"' not in page
    assert "STR006" in page and "C34.01.01.02[r0070][c0100]" in page
    assert "'Not a member'" in page


def test_the_outcome_of_a_build_is_where_the_page_opens(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Act
    response = client.post(
        f"/returns/{broken.return_id}/build",
        data={"directory": str(tmp_path / "out"), "author": "A. Preparer"},
        follow_redirects=False,
    )

    # Assert — at what the build did, not at the form above it.
    assert response.headers["location"].endswith(f"/returns/{broken.return_id}/filing#package")


def test_a_refusal_for_a_broken_rule_counts_the_findings_and_links_to_them(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Act
    page = unescape(_build(client, broken, tmp_path / "out"))

    # Assert
    outcome = page[page.index('id="package"') :]
    blocking = len(broken.validation.blocking)
    assert f"{blocking} blocking finding" in outcome
    assert f"/returns/{broken.return_id}/rules" in outcome


@pytest.mark.parametrize("placing", ["is-a-file", "under-a-file"])
def test_a_folder_that_cannot_be_one_is_refused_in_words(
    client: TestClient, broken: OpenedReturn, tmp_path: Path, placing: str
) -> None:
    # Arrange
    in_the_way = tmp_path / "notes.txt"
    in_the_way.write_text("not a folder")
    directory = in_the_way if placing == "is-a-file" else in_the_way / "out"

    # Act
    response = _build_response(client, broken, directory, force="yes")

    # Assert — what is in the way and what to do; not the system's error text.
    page = unescape(response.text)
    assert response.status_code == 400
    assert f"{in_the_way} is a file, not a folder" in page
    assert "Write to" in page and "[Errno" not in page


def test_a_write_the_system_refuses_is_explained_with_what_to_do(
    client: TestClient, broken: OpenedReturn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange — the folder can be made, and writing the zip into it is refused.
    def refused(path: Path, *_args: object) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(filing, "_write_zip", refused)

    # Act
    response = _build_response(client, broken, tmp_path / "out", force="yes", always_zip="yes")

    # Assert — which folder, why, what to do, and that what is there is not a package.
    page = unescape(response.text)
    assert response.status_code == 400
    assert f"could not be written to {tmp_path / 'out'}" in page
    assert "open in another program" in page and "[Errno" not in page
    assert "do not upload" in page


@pytest.mark.parametrize(
    ("failure", "said"),
    [
        (PermissionError(13, "Permission denied", "FOLDER"), "is not allowed to write to FOLDER"),
        (FileNotFoundError(2, "No such file or directory", "FOLDER"), "could not be made"),
        (OSError(28, "No space left on device", "FOLDER/a.xbrl"), "the disk is full"),
        (OSError(30, "Read-only file system", "FOLDER"), "read-only file system"),
        (OSError(5, "Input/output error", "FOLDER/a.xbrl"), "Input/output error"),
    ],
    ids=["not-permitted", "missing", "disk-full", "read-only", "anything-else"],
)
def test_each_refusal_of_the_system_is_put_in_words(
    client: TestClient,
    broken: OpenedReturn,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: OSError,
    said: str,
) -> None:
    # Arrange — the build's own writing fails the way the system reports it.
    folder = tmp_path / "out"
    failure.filename = str(failure.filename).replace("FOLDER", str(folder))

    def refused(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(dash_filing, "build_filing", refused)

    # Act
    response = _build_response(client, broken, folder, force="yes")

    # Assert — the folder, the cause in words, a remedy; never the bare error text.
    page = unescape(response.text)
    assert response.status_code == 400
    assert f"The package could not be written to {folder}" in page
    assert said.replace("FOLDER", str(folder)) in page
    assert "then build again" in page and "[Errno" not in page


def test_a_folder_under_a_user_this_machine_does_not_have_is_refused_in_words(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Act
    response = _build_response(client, broken, "~no-such-user-zz/filing", force="yes")

    # Assert — a refusal the page explains, not a failure of the server.
    page = unescape(response.text)
    assert response.status_code == 400
    assert "~no-such-user-zz/filing" in page and "home folder" in page


def test_a_base_name_that_is_a_path_is_refused_before_anything_is_made(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Act
    response = _build_response(client, broken, tmp_path / "out", force="yes", name="q1/final")

    # Assert
    page = unescape(response.text)
    assert response.status_code == 400
    assert "base name" in page and "q1/final" in page and "[Errno" not in page
    assert not (tmp_path / "out").exists()


def test_a_refusal_by_the_writer_says_what_it_is_and_that_nothing_was_written(
    client: TestClient, broken: OpenedReturn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange — the writer refuses something the structure check let through.
    def refuse(*_args: object) -> None:
        raise UnwritableReturnError("T01[r0010][c0010] holds nothing")

    monkeypatch.setattr(filing, "_write_checked", refuse)

    # Act
    response = _build_response(client, broken, tmp_path / "out", force="yes")

    # Assert
    page = unescape(response.text)
    assert response.status_code == 400
    assert "The XBRL file could not be written" in page
    assert "T01[r0010][c0010] holds nothing" in page and "Nothing was written" in page
    assert not (tmp_path / "out").exists()


def test_a_ledger_that_does_not_verify_stops_the_build_before_it_writes(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Arrange — a first package, then its ledger edited by hand.
    _build(client, broken, tmp_path / "out", force="yes")
    (instance,) = (tmp_path / "out").glob("*.xbrl")
    (ledger,) = (tmp_path / "out").glob("*.ledger.jsonl")
    ledger.write_text(ledger.read_text().replace("A. Preparer", "Someone Else"))
    instance.write_bytes(b"what the first build left")

    # Act
    response = _build_response(client, broken, tmp_path / "out", force="yes")

    # Assert — refused with the ledger named and what to do, and nothing rewritten.
    page = unescape(response.text)
    assert response.status_code == 400
    assert f"The audit ledger {ledger} does not verify" in page
    assert "Nothing was written" in page and "another base name" in page
    assert instance.read_bytes() == b"what the first build left"


def test_a_failed_attempt_does_not_leave_the_earlier_refusal_as_the_answer(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Arrange — refused for the broken rule, with the advice to write it anyway.
    refused = unescape(_build(client, broken, tmp_path / "out"))
    in_the_way = tmp_path / "notes.txt"
    in_the_way.write_text("not a folder")

    # Act — written anyway, to somewhere that cannot be written to.
    failed = unescape(_build(client, broken, in_the_way, force="yes"))

    # Assert — the page is about the attempt that has just failed.
    advice = "Tick “Write it anyway”"
    assert advice in refused
    assert 'id="filing-error"' in failed and "The package was not built" in failed
    assert advice not in failed and "Earlier build" in failed


# ---------------------------------------------------------------------------
# Sign-off, verification, downloads
# ---------------------------------------------------------------------------


def test_sign_off_then_verify_then_tamper(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Arrange — written despite the break, so sign-off needs the acknowledgement.
    _build(client, broken, tmp_path / "out", force="yes")
    base = f"/returns/{broken.return_id}"
    signing = {"approver": "C. Approver", "role": "Head of Regulatory Reporting"}
    (ledger,) = (tmp_path / "out").glob("*.ledger.jsonl")

    # Act
    refused = client.post(f"{base}/builds/0/signoff", data=signing)
    events_after_refusal = [entry.event for entry in read_ledger(ledger)]
    signed = client.post(f"{base}/builds/0/signoff", data={**signing, "acknowledge": "yes"})
    verified = client.get(f"{base}/filing?verify=1").text
    next((tmp_path / "out").glob("*.xbrl")).write_bytes(b"changed after sign-off")
    tampered = client.get(f"{base}/filing?verify=1").text

    # Assert
    assert refused.status_code == 400 and "acknowledged explicitly" in refused.text
    assert events_after_refusal == [EVENT_BUILD]
    assert "Signed off by" in signed.text
    assert [entry.event for entry in read_ledger(ledger)] == [EVENT_BUILD, EVENT_SIGNOFF]
    assert 'id="verified"' in verified
    assert (
        'id="verify-problems"' in tampered and "is not the file the manifest describes" in tampered
    )


def test_only_a_file_the_build_recorded_is_offered_for_download(
    client: TestClient, broken: OpenedReturn, tmp_path: Path
) -> None:
    # Arrange
    _build(client, broken, tmp_path / "out", force="yes")
    base = f"/returns/{broken.return_id}/builds"

    # Act
    manifest = client.get(f"{base}/0/files/manifest")
    unknown = client.get(f"{base}/0/files/passwd")
    beyond = client.get(f"{base}/7/files/manifest")

    # Assert
    assert manifest.status_code == 200 and manifest.json()["instance"]["facts"] == 2
    assert (unknown.status_code, beyond.status_code) == (404, 404)
