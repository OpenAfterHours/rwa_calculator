"""The read-only pages, through HTTP: open a return, its overview, its rules, its templates."""

from __future__ import annotations

import json
import re
from html import unescape
from typing import TYPE_CHECKING

import pytest

from dash_builders import (
    FRN_HEADER_FORM,
    FRN_SCHEME_TEXT,
    HEADER,
    HEADER_FORM,
    LEI_SCHEME_TEXT,
    make_fileable,
)
from rwa_filer.boe.engine import STATUS_FAIL, STATUS_PASS
from rwa_filer.dash.views import rules_page
from rwa_filer.extras import MissingExtraError
from rwa_filer.release import shipped_releases

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn, Workspace


def _open(client: TestClient, path: Path, **fields: str) -> str:
    """Open ``path`` through the form and return the address it redirects to."""
    response = client.post("/open", data={"path": str(path), **fields}, follow_redirects=False)
    assert response.status_code == 303, response.text
    return response.headers["location"]


# ---------------------------------------------------------------------------
# Opening a return
# ---------------------------------------------------------------------------


def test_the_open_page_offers_every_packaged_module(client: TestClient) -> None:
    # Act
    page = client.get("/").text

    # Assert
    assert '<option value="PRA001"' in page and '<option value="LVR001"' in page


def test_a_fact_table_with_its_header_opens_on_what_there_is_to_fix(
    client: TestClient, broken_csv: Path
) -> None:
    # Act
    location = _open(client, broken_csv, **HEADER_FORM)
    page = client.get(location).text

    # Assert
    assert re.fullmatch(r"/returns/[0-9a-f]{8}", location)
    assert 'data-verdict="blocked"' in page
    assert "PRA001, 31 March 2027" in page


def test_an_uploaded_file_is_opened_like_a_named_one(
    client: TestClient, workspace: Workspace, broken_csv: Path
) -> None:
    # Act
    response = client.post(
        "/open",
        files={"file": ("../../etc/broken.csv", broken_csv.read_bytes())},
        data=HEADER_FORM,
        follow_redirects=False,
    )

    # Assert — opened, and kept inside the workspace under a name of its own.
    assert response.status_code == 303
    (opened,) = workspace.returns()
    assert opened.path.is_relative_to(workspace.directory)
    assert opened.path.name == "broken.csv"


def test_a_return_nothing_blocks_reads_submittable(client: TestClient, clean_csv: Path) -> None:
    # Act
    page = client.get(_open(client, clean_csv, **HEADER_FORM)).text

    # Assert
    assert 'data-verdict="submittable"' in page
    assert "SUBMITTABLE" in page


def test_the_evidence_behind_the_verdict_downloads_as_json_lines(
    client: TestClient, broken_csv: Path
) -> None:
    # Arrange
    overview = client.get(_open(client, broken_csv, **HEADER_FORM)).text
    (link,) = re.findall(r'id="evidence-download" href="([^"]+)"', overview)

    # Act
    response = client.get(link)

    # Assert
    lines = [json.loads(line) for line in response.text.splitlines()]
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert "broken.evidence.jsonl" in response.headers["content-disposition"]
    assert lines[0]["record"] == "header" and lines[-1]["record"] == "trailer"
    assert lines[0]["status"] == "BLOCKED"
    assert lines[0]["identity"]["input"]["file"] == "broken.csv"


def test_the_evidence_answers_for_the_return_with_its_drafted_overrides(
    client: TestClient, broken: OpenedReturn
) -> None:
    """Like every page of a return, the evidence is of what a build would file now."""
    # Arrange
    link = f"/returns/{broken.return_id}/evidence.jsonl"
    as_opened = json.loads(client.get(link).text.splitlines()[0])

    # Act
    make_fileable(client, broken)
    with_drafts = json.loads(client.get(link).text.splitlines()[0])

    # Assert — other figures, the same source file.
    assert (as_opened["status"], with_drafts["status"]) == ("BLOCKED", "INCOMPLETE")
    opened_input, drafted_input = as_opened["identity"]["input"], with_drafts["identity"]["input"]
    assert opened_input["facts_sha256"] != drafted_input["facts_sha256"]
    assert opened_input["file_sha256"] == drafted_input["file_sha256"] is not None


def test_an_unblocked_return_left_incomplete_says_so(client: TestClient, clean_csv: Path) -> None:
    """Nothing blocks the clean return, but OF 07.00 alone leaves out linked templates."""
    # Act
    page = unescape(client.get(_open(client, clean_csv, **HEADER_FORM)).text)

    # Assert
    assert 'data-status="INCOMPLETE"' in page
    assert "Validation status: INCOMPLETE — linked templates not reported" in page


def test_a_fact_table_without_its_header_is_refused_with_the_reason(
    client: TestClient, broken_csv: Path
) -> None:
    # Act
    response = client.post("/open", data={"path": str(broken_csv)})

    # Assert
    assert response.status_code == 400
    assert "carries no header" in response.text


def test_a_missing_file_is_refused_not_a_traceback(client: TestClient, tmp_path: Path) -> None:
    # Act
    response = client.post("/open", data={"path": str(tmp_path / "absent.xbrl")})

    # Assert
    assert response.status_code == 400
    assert "file not found" in response.text


def test_a_reference_date_that_is_not_a_date_is_refused(
    client: TestClient, broken_csv: Path
) -> None:
    # Act
    response = client.post(
        "/open", data={"path": str(broken_csv), **HEADER_FORM, "reference_date": "31/03/2027"}
    )

    # Assert
    assert response.status_code == 400
    assert "is not a date" in unescape(response.text)


@pytest.mark.parametrize("scheme", [LEI_SCHEME_TEXT, FRN_SCHEME_TEXT])
def test_the_open_form_offers_each_scheme_a_bank_may_identify_itself_by(
    client: TestClient, scheme: str
) -> None:
    # Act
    page = client.get("/").text

    # Assert
    assert f'<option value="{scheme}"' in page


def test_a_return_opened_under_the_frn_scheme_is_shown_under_it(
    client: TestClient, workspace: Workspace, clean_csv: Path
) -> None:
    # Act
    page = client.get(_open(client, clean_csv, **FRN_HEADER_FORM)).text

    # Assert
    (opened,) = workspace.returns()
    assert opened.ret.header.entity_scheme == FRN_SCHEME_TEXT
    assert 'Entity <span class="mono">123456</span> (FRN)' in page


def test_a_return_opened_without_a_scheme_is_shown_under_the_lei(
    client: TestClient, workspace: Workspace, clean_csv: Path
) -> None:
    # Act
    page = client.get(_open(client, clean_csv, **HEADER_FORM)).text

    # Assert
    (opened,) = workspace.returns()
    assert opened.ret.header.entity_scheme == LEI_SCHEME_TEXT
    assert "</span> (LEI)" in page


def test_a_scheme_the_filing_manual_does_not_allow_is_refused(
    client: TestClient, workspace: Workspace, clean_csv: Path
) -> None:
    # Act — the FCA register with https, which the gateway rejects.
    response = client.post(
        "/open",
        data={
            "path": str(clean_csv),
            **FRN_HEADER_FORM,
            "entity_scheme": "https://www.fca.org.uk/register",
        },
    )

    # Assert
    assert response.status_code == 400
    assert "is not an identifier scheme a return can be filed under" in unescape(response.text)
    assert workspace.returns() == []


def test_neither_a_file_nor_a_path_asks_for_one(client: TestClient) -> None:
    # Act
    response = client.post("/open", data={})

    # Assert
    assert response.status_code == 400
    assert "Choose a file to open" in response.text


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


def test_the_overview_states_how_many_rules_ran_and_why_others_did_not(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange
    report = broken.validation.report
    assert report is not None and report.not_evaluated_reasons()

    # Act
    page = client.get(f"/returns/{broken.return_id}").text

    # Assert — the executed count, and every not-evaluated reason, are on the page.
    assert f"{report.rules_executed:,}" in page
    for reason in report.not_evaluated_reasons():
        assert reason in page


def test_the_fix_page_leads_to_every_break_of_every_broken_rule(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange
    report = broken.validation.report
    assert report is not None
    expected = {
        f"{result.rule_id}.{index}"
        for result in report.results
        if result.status == STATUS_FAIL
        for index in range(len(result.failures))
    }
    assert expected, "the fixture must break a rule, or this test checks nothing"
    base = f"/returns/{broken.return_id}"

    # Act — open each entry the page lists, with room for every comparison.
    entries = re.findall(r'data-entry="([^"]+)"', client.get(base).text)
    found = [
        key
        for entry in entries
        for key in re.findall(
            r'data-break="([^"]+)"', client.get(base, params={"item": entry, "show": "99"}).text
        )
    ]

    # Assert — each once: a break belongs to one entry.
    assert sorted(found) == sorted(expected)


def test_the_overview_names_each_linked_template_not_in_the_return(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange
    report = broken.validation.report
    assert report is not None
    assert report.templates_missing, "the fixture must leave one out"

    # Act
    page = client.get(f"/returns/{broken.return_id}").text

    # Assert
    assert 'id="missing-templates"' in page
    assert all(item.code in page for item in report.templates_missing)


def test_an_unknown_return_is_not_found(client: TestClient) -> None:
    # Act
    response = client.get("/returns/00000000/rules")

    # Assert
    assert response.status_code == 404
    assert "No return is open under that address" in response.text


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def test_the_rules_page_details_a_broken_rule_and_its_cells(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange
    report = broken.validation.report
    assert report is not None
    result = next(item for item in report.results if item.status == STATUS_FAIL)
    address = result.failures[0].addresses[0]

    # Act
    page = unescape(client.get(f"/returns/{broken.return_id}/rules?rule={result.rule_id}").text)

    # Assert — the rule's own text, and a link to each cell it read on the grid.
    detail = page[page.index('id="rule-detail"') :]
    assert result.rule_id in detail
    assert (
        f"table={address.table}" in detail and f"row={address.row}&col={address.column}" in detail
    )


def test_the_rules_page_filters_by_status(client: TestClient, broken: OpenedReturn) -> None:
    # Arrange
    report = broken.validation.report
    assert report is not None
    passed = next(item.rule_id for item in report.results if item.status == STATUS_PASS)
    failed = next(item.rule_id for item in report.results if item.status == STATUS_FAIL)

    # Act
    page = client.get(f"/returns/{broken.return_id}/rules?status=PASS").text

    # Assert
    assert f'data-rule="{passed}"' in page and f'data-rule="{failed}"' not in page


def test_the_rules_page_searches_rule_ids(client: TestClient, broken: OpenedReturn) -> None:
    # Arrange
    report = broken.validation.report
    assert report is not None
    first, second = [item.rule_id for item in report.results if item.status == STATUS_FAIL][:2]

    # Act
    page = client.get(f"/returns/{broken.return_id}/rules?q={first}").text

    # Assert
    assert f'data-rule="{first}"' in page and f'data-rule="{second}"' not in page


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


def test_the_grid_marks_a_cell_a_broken_rule_read(client: TestClient, broken: OpenedReturn) -> None:
    # Arrange — a reported cell read by a broken Error rule.
    report = broken.validation.report
    assert report is not None
    address = next(
        address
        for result in report.results
        if result.status == STATUS_FAIL and result.severity == "ERROR"
        for failure in result.failures
        for address in failure.addresses
        if address.reported
    )

    # Act
    page = client.get(
        f"/returns/{broken.return_id}/templates",
        params={
            "table": address.table,
            "sheet": address.sheet or "",
            "row": address.row,
            "col": address.column,
        },
    ).text

    # Assert — the cell's <td> carries the mark and the selection.
    cell = re.search(
        rf'<td class="([^"]*)">\s*<a href="[^"]*\?row={address.row}&amp;col={address.column}(?:&amp;|")',
        page,
    )
    assert cell is not None
    assert "cell-marked" in cell.group(1) and "cell-selected" in cell.group(1)


def test_the_grid_greys_cells_the_sheet_does_not_accept(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange — a cell of OF 07.00 the taxonomy does not accept on sheet 0008.
    pack = broken.pack
    table = pack.tables["OF07.00.01.01"]
    accepted = {
        (row, column)
        for row, column in pack.cells.filter(
            (pack.cells["table"] == table.code) & (pack.cells["sheet"] == "0008")
        )
        .select("row", "column")
        .iter_rows()
    }
    locked = next(
        (row, column)
        for row in table.row_codes
        for column in table.column_codes
        if (row, column) not in accepted
    )

    # Act
    page = client.get(
        f"/returns/{broken.return_id}/templates",
        params={"table": table.code, "sheet": "0008", "all": "1"},
    ).text

    # Assert
    cell = re.search(
        rf'<td class="([^"]*)">\s*<a href="[^"]*\?row={locked[0]}&amp;col={locked[1]}(?:&amp;|")',
        page,
    )
    assert cell is not None and "cell-locked" in cell.group(1)


def test_filtering_to_one_rule_leaves_the_others_cells_unmarked(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange — two rules that read different cells of sheet 0008.
    marks_page = client.get(
        f"/returns/{broken.return_id}/templates",
        params={"table": "OF07.00.01.01", "sheet": "0008", "all": "1"},
    ).text
    filtered = client.get(
        f"/returns/{broken.return_id}/templates",
        params={"table": "OF07.00.01.01", "sheet": "0008", "all": "1", "rule": "boe_b0721"},
    ).text

    # Assert — boe_b0708 marks column 0040; boe_b0721 does not read it.
    def column_0040(page: str) -> str:
        match = re.search(
            r'<td class="([^"]*)">\s*<a href="[^"]*\?row=0010&amp;col=0040(?:&amp;|")', page
        )
        assert match is not None
        return match.group(1)

    assert "cell-marked" in column_0040(marks_page)
    assert "cell-marked" not in column_0040(filtered)


def _cell_panel(client: TestClient, broken: OpenedReturn, **params: str) -> str:
    """The selected-cell panel of OF 07.00 r0010 c0010 on sheet 0008, unescaped."""
    page = client.get(
        f"/returns/{broken.return_id}/templates",
        params={"table": "OF07.00.01.01", "sheet": "0008", "row": "0010", "col": "0010", **params},
    ).text
    panel = page[page.index('aria-label="Selected cell"') :]
    return unescape(panel[: panel.index("</aside>")])


def test_the_cell_panel_explains_each_broken_rule_without_leaving_the_page(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange — boe_b0713, read at this cell, with the words and values a reader needs.
    report = broken.validation.report
    assert report is not None
    rule = next(item for item in report.results if item.rule_id == "boe_b0713")
    detail = rules_page(broken, rule_id=rule.rule_id).selected
    assert detail is not None
    assert detail.row.label
    assert detail.expression
    reading = next(
        failure
        for failure in rule.failures
        if any((a.sheet, a.row, a.column) == ("0008", "0010", "0010") for a in failure.addresses)
    )

    # Act
    panel = _cell_panel(client, broken)

    # Assert — its label on the card, and the rule in full in a section that expands in place.
    card = panel[panel.index(rule.rule_id) :]
    card = card[: card.index("</details>")]
    assert detail.row.label in card
    assert "<details" in card
    assert detail.expression in card
    assert all(cell in card for cell in reading.cells)


def test_the_cell_panel_still_links_each_rule_to_the_rules_page(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Act
    panel = _cell_panel(client, broken)

    # Assert
    assert f'href="/returns/{broken.return_id}/rules?rule=boe_b0713"' in panel


def test_the_rule_filtered_to_opens_expanded_and_the_others_closed(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Act
    panel = _cell_panel(client, broken, rule="boe_b0713")

    # Assert
    opened = re.findall(r'<details class="mark-more" data-rule="([^"]+)" open>', panel)
    closed = re.findall(r'<details class="mark-more" data-rule="([^"]+)">', panel)
    assert opened == ["boe_b0713"]
    assert "boe_b0708" in closed


# ---------------------------------------------------------------------------
# Theme
# ---------------------------------------------------------------------------


def test_dark_is_the_default_look_and_light_is_remembered(client: TestClient) -> None:
    # Act
    before = client.get("/").text
    switch = client.post("/theme", data={"theme": "light", "next": "/"}, follow_redirects=False)
    after = client.get("/").text

    # Assert
    assert '<html lang="en" class="t-dark">' in before
    assert switch.status_code == 303
    assert '<html lang="en" class="t-light">' in after


def test_the_theme_switch_never_redirects_off_the_dashboard(client: TestClient) -> None:
    # Act
    response = client.post(
        "/theme", data={"theme": "dark", "next": "//elsewhere.example/"}, follow_redirects=False
    )

    # Assert
    assert response.headers["location"] == "/"


def test_a_workbook_without_the_excel_extra_is_refused_with_the_remedy(
    client: TestClient, workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading a workbook needs openpyxl; without it the page says how to get it."""
    # Arrange — opening raises what readers.excel raises when openpyxl is missing.
    message = "Reading a workbook needs openpyxl, from the rwa-filer[excel] extra."

    def missing_extra(*_args: object, **_kwargs: object) -> None:
        raise MissingExtraError(message, name="openpyxl")

    monkeypatch.setattr(workspace, "open", missing_extra)
    workbook = tmp_path / "return.xlsx"
    workbook.write_bytes(b"PK")

    # Act
    response = client.post("/open", data={"path": str(workbook)})

    # Assert
    assert response.status_code == 400
    assert "rwa-filer[excel]" in response.text


# ---------------------------------------------------------------------------
# Taxonomy releases
# ---------------------------------------------------------------------------


def test_the_open_page_offers_the_default_and_every_shipped_release(client: TestClient) -> None:
    page = client.get("/").text

    assert '<option value="">Default: the release live for the module</option>' in page
    for version in shipped_releases():
        assert f'<option value="{version}"' in page


def test_every_page_of_a_return_says_which_release_it_was_validated_against(
    client: TestClient, broken_csv: Path
) -> None:
    # Act
    location = _open(client, broken_csv, **HEADER_FORM)
    pages = [client.get(f"{location}{suffix}").text for suffix in ("", "/rules", "/templates")]

    # Assert
    for page in pages:
        chip = page[page.index('id="taxonomy-release"') :]
        assert "Taxonomy 4.1.1" in chip[:400] and "PRA001" in chip[:600]


def test_a_return_opened_against_a_release_that_is_not_shipped_is_refused(
    client: TestClient, broken_csv: Path
) -> None:
    # Act
    response = client.post(
        "/open", data={"path": str(broken_csv), **HEADER_FORM, "taxonomy": "9.9.9"}
    )

    # Assert
    assert response.status_code == 400
    assert "Taxonomy 9.9.9 is not shipped" in response.text


def test_switching_to_the_release_already_used_keeps_the_return(
    client: TestClient, broken_csv: Path
) -> None:
    location = _open(client, broken_csv, **HEADER_FORM)

    response = client.post(
        f"{location}/taxonomy", data={"taxonomy": "4.1.1"}, follow_redirects=False
    )

    assert response.status_code == 303 and response.headers["location"] == location


def test_switching_to_a_release_that_is_not_shipped_says_why(
    client: TestClient, broken_csv: Path
) -> None:
    location = _open(client, broken_csv, **HEADER_FORM)

    response = client.post(f"{location}/taxonomy", data={"taxonomy": "9.9.9"})

    assert response.status_code == 400
    assert "Taxonomy 9.9.9 is not shipped" in response.text


def test_a_return_reopened_against_a_named_release_is_kept_beside_the_first(
    workspace: Workspace, broken_csv: Path
) -> None:
    # Arrange
    first = workspace.open(broken_csv, HEADER)

    # Act
    second = workspace.reopen(first, "4.1.1")

    # Assert
    assert second.return_id != first.return_id
    assert (first.release.chosen_by, second.release.chosen_by) == ("default", "version")
    assert second.ret.header == first.ret.header
    assert {item.return_id for item in workspace.returns()} >= {first.return_id, second.return_id}


def test_the_rules_page_says_the_bank_switched_a_rule_off_and_when(
    client: TestClient, broken: OpenedReturn
) -> None:
    """boe_b0710 is on the Bank's validations deny list (known issue #22) from 19 October 2026."""
    # Arrange
    report = broken.validation.report
    assert report is not None
    result = next(item for item in report.results if item.rule_id == "boe_b0710")
    assert result.deny is not None, "the dashboard validates on today's date, after 2026-10-19"

    # Act
    base = f"/returns/{broken.return_id}/rules"
    listed = client.get(base, params={"status": "NOT_EVALUATED", "q": result.rule_id}).text
    page = unescape(
        client.get(base, params={"status": "NOT_EVALUATED", "rule": result.rule_id}).text
    )

    # Assert — on the list, and in the detail, with the date and the known issue.
    detail = page[page.index('id="rule-detail"') :]
    assert "Switched off by the Bank" in listed
    assert (
        "This rule was deactivated by the Bank of England on 19 October 2026 "
        "(validations deny list; known issues log #22)."
    ) in detail
    assert "deactivated_by_publisher" in detail


def test_the_reference_page_marks_the_rules_on_the_banks_deny_list(client: TestClient) -> None:
    page = unescape(client.get("/reference/PRA001?release=4.1.1&q=boe_b0710").text)

    assert "On the Bank's deny list" in page
    assert "deactivated by the Bank of England on 19 October 2026" in page


# ---------------------------------------------------------------------------
# Known issues with the published rules
# ---------------------------------------------------------------------------


@pytest.fixture
def known_issue(workspace: Workspace, tmp_path: Path) -> OpenedReturn:
    """PI-23's own minimal return: it breaks boe_b0779 on OF 08.07 column 0050."""
    from rwa_filer.boe.issues import load_issues

    issue = load_issues("4.1.1").issue("PI-23")
    assert issue is not None
    assert issue.example is not None
    lines = ["table,sheet,row,column,value"]
    for table, sheet, _key, row, column, value, _text, _decimals in issue.example.facts:
        lines.append(f"{table},{sheet or ''},{row},{column},{value}")
    path = tmp_path / "pi23.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return workspace.open(path, HEADER)


def test_a_known_issue_is_called_out_on_the_rules_page_and_in_the_cell_panel(
    client: TestClient, known_issue: OpenedReturn
) -> None:
    # Arrange
    report = known_issue.validation.report
    assert report is not None
    assert [note.issue_id for note in report.notes_for("boe_b0779")] == ["PI-23"]
    base = f"/returns/{known_issue.return_id}"

    # Act
    rules = unescape(client.get(f"{base}/rules?rule=boe_b0779").text)
    listed = client.get(f"{base}/rules?q=boe_b0779").text
    cell = unescape(client.get(f"{base}/templates?table=OF08.07.01.01&row=0260&col=0050").text)
    todo = unescape(client.get(base).text)
    entry = unescape(client.get(f"{base}?item=PI-23").text)

    # Assert
    detail = rules[rules.index('id="rule-detail"') :]
    assert "Known issue PI-23" in listed
    assert "Known issue with the published rule" in detail
    assert "rwa-filer rulebook issues PI-23" in detail
    assert "Known issue with the published rule" in cell
    assert "PI-23" in cell
    assert 'data-entry="PI-23"' in todo
    assert "rwa-filer rulebook issues PI-23" in entry


def test_the_reference_page_marks_the_rules_a_known_issue_names(client: TestClient) -> None:
    page = unescape(client.get("/reference/PRA001?release=4.1.1&q=boe_b0779").text)
    question = unescape(client.get("/reference/PRA001?release=4.1.1&q=boe_b1041").text)

    assert "Known issue PI-23" in page
    assert "Open question PI-06" in question


def test_mixed_zero_breaks_on_the_rules_page(client: TestClient, tmp_path: Path) -> None:
    source = tmp_path / "mixed.csv"
    source.write_text(
        "table,sheet,row,column,value\nOF08.01.01.01,0006,0010,0101,0\n"
        "OF08.01.01.01,0006,0010,0102,1\n"
    )
    url = _open(client, source, **HEADER_FORM) + "/rules"
    listed = client.get(url, params={"hide_zero": "1", "q": "boe_b1039", "money": "10"})
    assert listed.is_success and 'id="queue-results"' in listed.text
    assert "1 error occurrence(s) and 0 warning occurrence(s) hidden" in listed.text
    assert 'name="money"' in listed.text and "Show all occurrences" in listed.text
    link = re.search(r'<a\b(?=[^>]*data-rule="boe_b1039")[^>]*href="([^"]+)"', listed.text)
    assert link is not None
    response = client.get(unescape(link[1]))
    assert response.is_success and 'id="rule-detail"' in response.text
    assert "column of v0 0102" in response.text and "column of v0 0101" not in response.text
    assert "column of v0 0101" not in client.get(url, params={"rule": "boe_b1039"}).text
    assert client.get(url, params={"money": "NaN"}).status_code == 400


def test_review_settings_follow_the_return_through_tabs_and_reset(
    client: TestClient, tmp_path: Path
) -> None:
    source = tmp_path / "review.csv"
    source.write_text(
        "table,sheet,row,column,value\nOF08.01.01.01,0006,0010,0101,0\n"
        "OF08.01.01.01,0006,0010,0102,1\nOF08.03.01.01,0012,0070,0010,-5\n"
    )
    base = _open(client, source, **HEADER_FORM)
    other = _open(client, source, **HEADER_FORM)
    query = "table=OF08.01.01.01&sheet=0006&row=0010&col=0101"
    mark = 'data-rule="boe_b1039"'
    warning_url = f"{base}/templates?table=OF08.03.01.01&sheet=0012&row=0070&col=0010"
    warning = 'data-rule="boe_b0317"'
    assert warning in client.get(warning_url).text
    assert mark in client.get(f"{base}/templates?{query}").text
    evidence = client.get(f"{base}/evidence.jsonl")
    assert evidence.status_code == 200 and "boe_b1039" in evidence.text
    saved = client.post(
        f"{base}/review",
        data={
            "section": "rules",
            "query": "rule=boe_b1039",
            "money": "5.01",
            "bps": "1",
            "hide_zero": "1",
        },
    )
    assert saved.status_code == 200 and saved.url.path == f"{base}/rules"
    assert saved.url.params["rule"] == "boe_b1039"
    (templates_url,) = re.findall(r'<a\b[^>]*href="(/returns/[0-9a-f]+/templates)"', saved.text)
    assert mark not in client.get(f"{templates_url}?{query}").text
    nonzero = query.replace("col=0101", "col=0102")
    assert mark in client.get(f"{templates_url}?{nonzero}").text
    assert warning not in client.get(warning_url).text
    for tab in ("", "/rules", "/investigate", "/compare", "/filing", "/referee"):
        assert 'name="money" min="0" step="any" value="5.01"' in client.get(base + tab).text
    assert 'data-verdict="blocked"' in client.get(base).text
    assert client.get(f"{base}/evidence.jsonl").content == evidence.content
    assert mark in client.get(f"{other}/templates?{query}").text
    assert client.post(f"{base}/review", data={"money": "-1"}).status_code == 400
    assert mark not in client.get(f"{base}/templates?{query}").text
    reset = client.post(
        f"{base}/review", data={"reset": "1", "section": "templates", "query": query}
    )
    assert reset.url.params["col"] == "0101" and mark in reset.text
    assert warning in client.get(warning_url).text


def test_zero_only_b0430_warning_disappears_from_rules_and_templates(
    client: TestClient, tmp_path: Path
) -> None:
    source = tmp_path / "zero.csv"
    source.write_text("table,sheet,row,column,value\nOF07.00.01.01,0002,0170,0010,0\n")
    base = _open(client, source, **HEADER_FORM)
    query = "q=boe_b0430&rule=boe_b0430"
    grid = f"{base}/templates?table=OF07.00.01.01&sheet=0002&row=0170&col=0010"
    marker = 'data-rule="boe_b0430"'
    assert 'id="rule-detail"' in client.get(f"{base}/rules?{query}").text
    assert marker in client.get(grid).text

    rules = client.post(
        f"{base}/review", data={"hide_zero": "1", "section": "rules", "query": query}
    )
    assert "1 warning occurrence(s) hidden" in rules.text
    assert "No rule matches." in rules.text
    assert marker not in client.get(grid).text


def test_errors_only_follows_the_return_and_combines_with_the_zero_filter(
    client: TestClient, tmp_path: Path
) -> None:
    source = tmp_path / "errors-and-warnings.csv"
    source.write_text(
        "table,sheet,row,column,value\n"
        "OF07.00.01.01,0002,0170,0010,1\n"
        "OF08.01.01.01,0006,0010,0101,0\n"
    )
    base = _open(client, source, **HEADER_FORM)
    warning = f"{base}/templates?table=OF07.00.01.01&sheet=0002&row=0170&col=0010"
    error = f"{base}/templates?table=OF08.01.01.01&sheet=0006&row=0010&col=0101"
    assert 'data-rule="boe_b0430"' in client.get(warning).text

    rules = client.post(f"{base}/review", data={"section": "rules", "errors_only": "1"})
    assert "boe_b1039" in rules.text and "boe_b0430" not in rules.text
    assert 'data-rule="boe_b0430"' not in client.get(warning).text
    assert 'data-rule="boe_b1039"' in client.get(error).text

    client.post(f"{base}/review", data={"section": "rules", "errors_only": "1", "hide_zero": "1"})
    assert 'data-rule="boe_b1039"' not in client.get(error).text
    client.post(f"{base}/review", data={"section": "rules", "reset": "1"})
    assert 'data-rule="boe_b0430"' in client.get(warning).text
