"""Search a real taxonomy sheet, inspect a flagged cell and draft an override through HTTP."""

from __future__ import annotations

import re
from html import unescape
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest

from dash_builders import BROKEN_CSV, HEADER

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn, Workspace


CORPORATES = {"table": "OF07.00.01.01", "sheet": "0008"}


def _visible_rows(page: str) -> set[str]:
    """Row codes in the worksheet itself, excluding links in the evidence panel."""
    return set(
        re.findall(
            r'<th scope="row" class="row-head[^"]*"[^>]*><span class="code">([^<]+)</span>', page
        )
    )


def _override_fields(page: str, base: str) -> dict[str, str]:
    """The hidden fields a user would submit through the inspector's draft form."""
    form = re.search(rf'<form [^>]*action="{base}/adjustments"[^>]*>(.*?)</form>', page, re.S)
    assert form is not None
    fields = re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form.group(1))
    return {key: unescape(value) for key, value in fields}


@pytest.mark.parametrize("query", ["1250%", "0270"])
def test_sheet_search_finds_the_late_risk_weight_row_by_label_or_code(
    client: TestClient, broken: OpenedReturn, query: str
) -> None:
    # Arrange — the corporate sheet includes the 1250% risk weight at r0270.
    url = f"/returns/{broken.return_id}/templates"

    # Act
    page = client.get(url, params={**CORPORATES, "row_q": query})

    # Assert — unrelated rows, including the heavily flagged first row, are filtered out.
    assert page.is_success
    assert _visible_rows(page.text) == {"0270"}


def test_flagged_rows_and_text_search_can_exclude_the_previously_selected_cell(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange — later rows match "1250%" but have no flagged cells.
    url = f"/returns/{broken.return_id}/templates"
    selection = {**CORPORATES, "row": "0010", "col": "0010", "flagged": "1"}

    # Act
    flagged = client.get(url, params=selection)
    empty = client.get(url, params={**selection, "row_q": "1250%"})

    # Assert — an empty worksheet offers no override on the old selection.
    assert _visible_rows(flagged.text) == {"0010"}
    assert empty.is_success
    assert "No rows match" in empty.text
    assert not _visible_rows(empty.text)
    assert f'action="/returns/{broken.return_id}/adjustments"' not in empty.text


def test_opening_a_cell_and_drafting_from_it_preserves_the_review_scope(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange — follow a link and submit the hidden fields exactly as the UI renders them.
    base = f"/returns/{broken.return_id}"
    filters = {**CORPORATES, "row_q": "exposures", "flagged": "1"}
    page = client.get(f"{base}/templates", params=filters).text
    link = re.search(r'<a href="([^"]*/templates\?row=0010&amp;col=0030&amp;[^"]*)"', page)
    assert link is not None
    selected = client.get(unescape(link.group(1)))
    fields = _override_fields(selected.text, base)
    reason = "Correct the corporate exposure adjustment"

    # Act
    drafted = client.post(
        f"{base}/adjustments",
        data={
            **fields,
            "value": "-4999",
            "reason": reason,
        },
    )

    # Assert — both navigations keep the original view and selected coordinate.
    for response in (selected, drafted):
        params = parse_qs(urlsplit(str(response.url)).query)
        assert {key: params[key] for key in filters} == {
            key: [value] for key, value in filters.items()
        }
        assert params["row"] == ["0010"]
        assert params["col"] == ["0030"]
        assert _visible_rows(response.text) == {"0010"}
    selected_link = re.search(r'<a [^>]*id="worksheet-cell"[^>]*>(.*?)</a>', drafted.text, re.S)
    assert selected_link is not None
    spoken = " ".join(unescape(re.sub(r"<[^>]*>", "", selected_link.group(1))).split())
    assert spoken.startswith("Row 0010, column 0030, -4,999")
    assert spoken.count("-4,999") == 1
    assert "-5,000" not in spoken
    assert "override drafted" in spoken
    assert "Working value · drafted override" in drafted.text
    assert '<div class="value">-4,999</div>' in drafted.text
    assert "Opened value · -5,000" in drafted.text
    assert reason in drafted.text
    assert f'action="{base}/adjustments/drop"' in drafted.text


def test_full_rule_evidence_and_draft_form_start_collapsed_for_a_selected_fact(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange — r0010 c0010 feeds three broken rules and can be overridden.
    base = f"/returns/{broken.return_id}"

    # Act
    response = client.get(f"{base}/templates", params={**CORPORATES, "row": "0010", "col": "0010"})
    panel = response.text.split('aria-label="Selected cell"', 1)[1].split("</aside>", 1)[0]

    # Assert — the controls are available inside their own closed native disclosures.
    def collapsed_contents(section_id: str) -> str:
        opening = re.search(rf'<details\b[^>]*\bid="{section_id}"[^>]*>', panel)
        assert opening is not None, section_id
        assert not re.search(r"\sopen(?:[\s=>])", opening.group())
        rest = panel[opening.end() :]
        depth = 1
        for tag in re.finditer(r"</?details\b[^>]*>", rest):
            depth += -1 if tag.group().startswith("</") else 1
            if depth == 0:
                return rest[: tag.start()]
        pytest.fail(f"Unclosed disclosure {section_id}")

    rules = collapsed_contents("cell-rules")
    assert set(re.findall(r'data-rule="([^"]+)"', rules)) == {"boe_b0708", "boe_b0713", "boe_b0721"}
    assert "1,000,000" in rules
    fields = _override_fields(collapsed_contents("override"), base)
    assert (fields["row"], fields["col"]) == ("0010", "0010")


def test_the_worksheet_spans_the_window_while_reading_pages_keep_their_width(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange — a published worksheet can be many times wider than the 74rem reading column.
    base = f"/returns/{broken.return_id}"

    # Act
    inspector = client.get(f"{base}/templates", params=CORPORATES).text
    overview = client.get(base).text

    # Assert — only the worksheet page opts in to the full window width.
    assert '<body class="full-width">' in inspector
    assert "<body>" in overview


def test_locked_unreported_cell_explains_its_state_without_an_override(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange — the corporates sheet excludes counterparty credit risk netting sets here.
    base = f"/returns/{broken.return_id}"
    params = {**CORPORATES, "row": "0090", "col": "0010"}

    # Act
    page = client.get(f"{base}/templates", params=params)

    # Assert — selecting a hatched cell never offers a draft for it.
    assert page.is_success
    panel = page.text.split('aria-label="Selected cell"', 1)[1].split("</aside>", 1)[0]
    assert "r0090 · c0010" in panel
    assert "Not reportable on this sheet" in panel
    assert f'action="{base}/adjustments"' not in panel
    assert 'href="#override"' not in panel


@pytest.mark.parametrize(
    ("row", "column", "shown"), [("9999", "0010", "753"), ("0010", "9999", "source note")]
)
def test_off_grid_reported_fact_can_be_inspected_and_removed_at_its_exact_address(
    client: TestClient, workspace: Workspace, tmp_path: Path, row: str, column: str, shown: str
) -> None:
    # Arrange — a numeric fact off the row axis and a text fact off the column axis.
    path = tmp_path / "off-grid.csv"
    path.write_text(
        BROKEN_CSV + "OF07.00.01.01,0008,9999,0010,753\nOF07.00.01.01,0008,0010,9999,source note\n"
    )
    opened = workspace.open(path, HEADER)
    base = f"/returns/{opened.return_id}"
    address = {**CORPORATES, "row": row, "col": column}

    # Act — post the actual form rather than manufacturing its cell coordinates.
    selected = client.get(f"{base}/templates", params=address)
    panel = selected.text.split('aria-label="Selected cell"', 1)[1].split("</aside>", 1)[0]
    assert f"r{row} · c{column}" in panel
    assert f'<div class="value">{shown}</div>' in panel
    assert 'type="checkbox" name="remove" value="yes"' in panel
    fields = _override_fields(panel, base)
    assert {key: fields[key] for key in address} == address
    assert fields["key"] == ""
    reason = "Remove the source fact outside the taxonomy."
    drafted = client.post(f"{base}/adjustments", data={**fields, "remove": "yes", "reason": reason})

    # Assert — the working return loses only the requested fact, keeping the original exposures.
    assert drafted.is_success
    assert reason in drafted.text
    working = workspace.working(opened).current
    expected = opened.ret.facts.filter(
        ~((opened.ret.facts["row"] == row) & (opened.ret.facts["column"] == column))
    )
    assert expected.height == 3
    assert working.ret.facts.sort("row", "column").equals(expected.sort("row", "column"))
    assert working.ret.facts.filter(row="0010", column="0010")["value"].item() == 1_000_000


@pytest.mark.parametrize(
    "address",
    [
        {**CORPORATES, "row": "9999", "col": "0010"},
        {**CORPORATES, "row": "0010", "col": "9999"},
        {**CORPORATES, "sheet": "9999", "row": "0010", "col": "0010"},
        {**CORPORATES, "table": "OF99.99.99.99", "row": "0010", "col": "0010"},
    ],
    ids=["unknown-row", "unknown-column", "unknown-sheet", "unknown-table"],
)
def test_unknown_explicit_cell_address_never_offers_a_draft_for_a_different_fact(
    client: TestClient, broken: OpenedReturn, address: dict[str, str]
) -> None:
    # Arrange — the selected return has a flagged, editable fact at r0010 c0010 on sheet 0008.
    base = f"/returns/{broken.return_id}"

    # Act
    selected = client.get(f"{base}/templates", params=address)

    # Assert — an unresolved deep link cannot authorize editing a fallback cell.
    assert selected.status_code in {200, 404}
    assert f'action="{base}/adjustments"' not in selected.text
    assert f'action="{base}/adjustments/drop"' not in selected.text
