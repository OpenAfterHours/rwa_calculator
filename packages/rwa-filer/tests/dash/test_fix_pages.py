"""The Fix, Templates and Map pages over HTTP: one filter, one figure corrected, no script.

Every control is a link or a form. The tests follow them as a browser with its
scripts switched off does, so nothing they reach needs one.
"""

from __future__ import annotations

import re
from html import unescape
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest

from compare_builders import OWN_FUNDS_TABLE, TABLE, TOTAL_SHEET
from dash_builders import DOUBTED_CELL, HEADER, MISTYPED_CELL, ROUNDED_CSV, mistyped_csv
from rwa_filer.dash.selection import write_cell
from rwa_filer.validate.structure import FINDING_PERCENTAGE_SCALE, FINDING_ROUNDED_DATAPOINT
from rwa_filer.workflow.triage import KIND_CORRECT, KIND_EXPLAIN, KIND_RECHECK

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn, Workspace

_TABLE, _SHEET, _ROW, _COLUMN = MISTYPED_CELL
RWEA = write_cell((_TABLE, _SHEET, None, _ROW, _COLUMN))
VIEWS = ("", "/templates", "/map")


def _page(client: TestClient, opened: OpenedReturn, view: str = "", **params: str) -> str:
    response = client.get(f"/returns/{opened.return_id}{view}", params=params)
    assert response.status_code == 200
    return unescape(response.text)


def _entries(page: str) -> list[str]:
    return re.findall(r'data-entry="([^"]+)"', page)


def _form(page: str, action: str) -> dict[str, list[str]]:
    """The fields of the one form that posts to ``action``, as they stand."""
    form = re.search(rf'<form[^>]*action="[^"]*{action}"[^>]*>(.*?)</form>', page, re.S)
    assert form is not None
    fields: dict[str, list[str]] = {}
    for tag in re.findall(r"<input[^>]*>", form[1]):
        attributes = dict(re.findall(r'(\w+)="([^"]*)"', tag))
        fields.setdefault(attributes["name"], []).append(attributes.get("value", ""))
    return fields


# =============================================================================
# What to do, and doing it
# =============================================================================


def test_the_fix_page_puts_the_wrong_figure_first(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    page = _page(client, mistyped)

    assert "One figure to correct" in page
    assert len(_entries(page)) == 1
    assert "410,000" in page
    assert "500,000" in page


def test_correcting_the_figure_from_its_entry_leaves_nothing_to_fix(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    # Arrange — the form as the entry gives it: the figure the checks point to is filled in.
    [entry] = _entries(_page(client, mistyped))
    fields = _form(_page(client, mistyped, item=entry), "/adjustments")
    assert fields["value"] == ["500000"]

    # Act
    after = client.post(
        f"/returns/{mistyped.return_id}/adjustments",
        data={**fields, "reason": "Typing error"},
    )

    # Assert — back on the entry's own address, which says that it is dealt with.
    assert after.status_code == 200
    assert parse_qs(urlsplit(str(after.url)).query)["item"] == [entry]
    assert _entries(_page(client, mistyped)) == []
    assert "Nothing to fix" in _page(client, mistyped)


def test_a_figure_reported_in_two_templates_is_corrected_in_both_at_once(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    wrong = {
        (OWN_FUNDS_TABLE, "", "0050", "0010"): 410_000,
        (TABLE, TOTAL_SHEET, "0010", "0220"): 410_000,
    }
    path = tmp_path / "two.csv"
    path.write_text(mistyped_csv(wrong))
    opened = workspace.open(path, HEADER)
    [entry] = _entries(_page(client, opened))
    page = _page(client, opened, item=entry)

    client.post(
        f"/returns/{opened.return_id}/adjustments",
        data={**_form(page, "/adjustments"), "reason": "Typing error"},
    )

    assert "The return reports this figure in 2 cells" in page
    drafted = {
        (item.table, item.sheet or "", item.row, item.column, item.value)
        for item in workspace.adjustments(opened.return_id)
    }
    assert drafted == {(*place, 500_000.0) for place in wrong}
    assert "Nothing to fix" in _page(client, opened)


def test_a_correction_that_cannot_be_made_everywhere_is_made_nowhere(
    client: TestClient, workspace: Workspace, mistyped: OpenedReturn
) -> None:
    """A second cell that cannot be read must not leave the first corrected alone."""
    [entry] = _entries(_page(client, mistyped))
    fields = _form(_page(client, mistyped, item=entry), "/adjustments")

    after = client.post(
        f"/returns/{mistyped.return_id}/adjustments",
        data={**fields, "reason": "Typing error", "also": ["not a cell"]},
    )

    assert "does not name a cell" in unescape(after.text)
    assert workspace.adjustments(mistyped.return_id) == ()


def test_what_looks_wrong_and_can_be_filed_is_listed_and_leads_to_its_cell(
    client: TestClient, doubtful: OpenedReturn
) -> None:
    # Act — the list, then its one entry.
    listed = _page(client, doubtful)
    [entry] = _entries(listed)
    page = _page(client, doubtful, item=entry)

    # Assert
    assert "One thing to double-check" in listed
    assert "Nothing found blocks submission." in listed
    assert "over 1250%" in page
    table, _, _, row, column = DOUBTED_CELL
    addresses = [parse_qs(urlsplit(href).query) for href in re.findall(r'href="([^"]*)"', page)]
    assert {"table": [table], "row": [row], "col": [column]} in addresses
    assert 'id="breaks-title"' not in page  # It is no rule, so no check failed.


def test_a_finding_is_not_offered_as_a_rule_to_read(
    client: TestClient, doubtful: OpenedReturn
) -> None:
    page = _page(client, doubtful, rule=FINDING_PERCENTAGE_SCALE)

    assert "Percentages that may be 100 times too large" in page
    assert "The rule in full" not in page


def test_a_rounding_difference_is_to_double_check_and_says_which_value_is_filed(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    # Arrange
    path = tmp_path / "rounded.csv"
    path.write_text(ROUNDED_CSV)
    rounded = workspace.open(path, HEADER)

    # Act
    listed = _page(client, rounded, rule=FINDING_ROUNDED_DATAPOINT, kind=KIND_RECHECK)
    [_kept, other] = _entries(listed)
    page = _page(client, rounded, rule=FINDING_ROUNDED_DATAPOINT, item=other)

    # Assert
    assert "One figure is reported with a rounding difference" in page
    assert "the value of OF02.00.01.01[r0050][c0010]: a difference of 0.02" in page


def test_an_entry_that_is_no_longer_there_says_so(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    page = _page(client, mistyped, item="figure-gone")

    assert _entries(page), "the list is shown in its place"
    assert 'id="settled"' in page


# =============================================================================
# The filter
# =============================================================================


@pytest.mark.parametrize("view", VIEWS)
@pytest.mark.parametrize(
    "filtered", [{"rule": "boe_b0703"}, {"cell": RWEA}, {"kind": KIND_CORRECT}]
)
def test_every_view_is_filtered_by_its_address_and_keeps_the_filter_in_its_tabs(
    client: TestClient, mistyped: OpenedReturn, view: str, filtered: dict[str, str]
) -> None:
    page = _page(client, mistyped, view, **filtered)

    count = re.search(r'id="filter-count"[^>]*>([^<]+)<', page)
    assert count is not None
    assert re.match(r"\d+ of 5 breaks", count[1])
    tabs = re.search(r'<nav class="section-nav".*?</nav>', page, re.S)
    assert tabs is not None
    [(name, value)] = filtered.items()
    for other in VIEWS:
        links = re.findall(rf'href="/returns/{mistyped.return_id}{other}\?([^"]*)"', tabs[0])
        assert any(parse_qs(query).get(name) == [value] for query in links), other


@pytest.mark.parametrize("view", VIEWS)
def test_a_filter_that_matches_nothing_says_so(
    client: TestClient, mistyped: OpenedReturn, view: str
) -> None:
    page = _page(client, mistyped, view, rule="no_such_rule")

    assert "0 of 5 breaks" in page
    assert "No break of this rule" in page or "Nothing here matches the filter" in page


def test_filtering_by_a_cell_shows_every_comparison_that_reads_it(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    page = _page(client, mistyped, cell=RWEA)

    assert "Cell OF 07.00, Corporates, row 0010, column 0220" in page
    assert len(set(re.findall(r'data-break="([^"]+)"', page))) == 5


@pytest.mark.parametrize("view", ["fix", "templates", "map"])
def test_enter_goes_to_the_best_match_on_the_same_view(
    client: TestClient, mistyped: OpenedReturn, view: str
) -> None:
    response = client.get(
        f"/returns/{mistyped.return_id}/find",
        params={"view": view, "q": "boe_b0703"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    target = urlsplit(response.headers["location"])
    suffix = "" if view == "fix" else f"/{view}"
    assert target.path == f"/returns/{mistyped.return_id}{suffix}"
    assert parse_qs(target.query) == {"rule": ["boe_b0703"]}


def test_words_that_match_nothing_leave_the_filter_and_say_so(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    response = client.get(
        f"/returns/{mistyped.return_id}/find",
        params={"view": "map", "q": "zebra", "rule": "boe_b0703"},
    )

    assert parse_qs(urlsplit(str(response.url)).query) == {"rule": ["boe_b0703"]}
    assert "No rule or cell with a break matches “zebra”" in unescape(response.text)


def test_a_view_the_dash_does_not_have_sends_nobody_elsewhere(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    for view in ("//evil.example", "https://evil.example", "../../x"):
        response = client.get(
            f"/returns/{mistyped.return_id}/find",
            params={"view": view, "q": "boe_b0703"},
            follow_redirects=False,
        )

        assert response.headers["location"].startswith(f"/returns/{mistyped.return_id}?")


def test_suggestions_link_to_the_view_they_were_asked_from(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    response = client.get(
        f"/returns/{mistyped.return_id}/suggestions", params={"view": "map", "q": "corporates 0220"}
    )

    first = response.json()["Cells"][0]
    assert response.headers["cache-control"] == "no-store"
    assert urlsplit(first["href"]).path == f"/returns/{mistyped.return_id}/map"
    assert parse_qs(urlsplit(first["href"]).query) == {"cell": [RWEA]}
    assert (first["count"], first["kind"]) == ("5 rules", KIND_CORRECT)


@pytest.mark.parametrize("view", VIEWS)
@pytest.mark.parametrize("name", ["rule", "cell", "kind", "item", "at", "q", "table", "sheet"])
def test_what_an_address_says_is_never_run_as_markup(
    client: TestClient, mistyped: OpenedReturn, view: str, name: str
) -> None:
    """The names are read from the address, so any page may be handed a script there."""
    attack = '"><script>alert(1)</script>'

    response = client.get(f"/returns/{mistyped.return_id}{view}", params={name: attack})

    assert "<script>alert(1)" not in response.text


# =============================================================================
# The template and the map
# =============================================================================


def test_the_templates_open_on_the_figure_to_correct(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    page = _page(client, mistyped, "/templates")

    cell = re.search(
        r'<td class="([^"]*)"[^>]*>\s*<a [^>]*id="worksheet-cell">(.*?)</a>', page, re.S
    )
    assert cell is not None
    assert {"cell-marked", "cell-figure", "cell-selected"} <= set(cell[1].split())
    assert "410,000" in cell[2]
    assert "to correct" in cell[2]


def test_a_cell_to_double_check_is_marked_on_its_template(
    client: TestClient, doubtful: OpenedReturn
) -> None:
    page = _page(client, doubtful, "/templates", kind=KIND_RECHECK)

    marked = re.findall(r'<td class="([^"]*cell-marked[^"]*)"', page)
    assert [f"kind-{KIND_RECHECK}" in classes.split() for classes in marked] == [True]


def test_the_map_names_each_marked_cell_and_links_to_its_breaks(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    page = _page(client, mistyped, "/map")

    marked = re.findall(r'<a href="([^"]*)" aria-label="([^"]*)"><title>', page)
    found = {parse_qs(urlsplit(href).query).get("cell", [""])[0]: said for href, said in marked}
    assert "OF 07.00, Corporates, row 0010, column 0220" in found[RWEA]


def test_a_kind_the_return_has_none_of_is_not_offered(
    client: TestClient, mistyped: OpenedReturn
) -> None:
    page = _page(client, mistyped)

    assert f"kind={KIND_EXPLAIN}" not in page
