"""
The Compare page limited to chosen templates, through its page model and through HTTP.

The returns are the comparison tests' two-template return — OF 07.00 and
OF 02.00 in one file — opened as the old system's and as rwa-filer's, the pair
a parallel run starts with.

What is pinned:

- The page offers every template either file reports, and compares only the
  ones chosen: the changed cells, the findings, the rule outcomes and the
  verdict are all of those templates.
- A choice survives every link of the page — a filter, a page turn, a swap, the
  brief — and is dropped only by the link that says it drops it.
- A pair is compared once per choice, however the choice is written.
- A template the module does not have, or that neither file reports, is
  refused with its reason, never drawn as an empty agreement.
"""

from __future__ import annotations

import re
from html import unescape
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

from compare_builders import OWN_FUNDS_TABLE, TABLE, two_template_csv
from dash_builders import HEADER

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn, Workspace
    from rwa_filer.dash.compare import ComparePage

SA = "OF07.00.01"
OWN_FUNDS = "OF02.00.01"


def _pair(
    workspace: Workspace, tmp_path: Path, earlier: dict[str, object] | None = None, **later: object
) -> tuple[OpenedReturn, OpenedReturn]:
    """The old system's two-template return, and rwa-filer's with ``later``'s differences."""
    (tmp_path / "old-system.csv").write_text(two_template_csv(**(earlier or {})))
    (tmp_path / "rwa-filer.csv").write_text(two_template_csv(**later))
    return (
        workspace.open(tmp_path / "old-system.csv", HEADER),
        workspace.open(tmp_path / "rwa-filer.csv", HEADER),
    )


def _address(earlier: OpenedReturn, later: OpenedReturn, **params: str) -> str:
    query = "".join(f"&{name}={value}" for name, value in params.items())
    return f"/returns/{later.return_id}/compare?against={earlier.return_id}{query}"


def _view(client: TestClient, address: str) -> ComparePage:
    response = client.get(address)
    assert response.status_code == 200, response.text
    return response.context["view"]  # type: ignore[attr-defined]


def _text(page: str) -> str:
    """A page as it reads: no markup, and every run of white space one space."""
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", page)).split())


def _verdict(page: str) -> str:
    found = re.search(r'<h1 id="revision-verdict">(.*?)</h1>', page, re.DOTALL)
    assert found is not None
    return unescape(found.group(1)).strip()


# ---------------------------------------------------------------------------
# The choice
# ---------------------------------------------------------------------------


def test_the_page_offers_every_template_either_file_reports(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    """rwa-filer does not produce own funds yet: the old system alone reports it."""
    earlier, later = _pair(workspace, tmp_path, own_funds=False)

    view = _view(client, _address(earlier, later))

    assert [(item.code, item.reported_by, item.selected) for item in view.templates] == [
        (OWN_FUNDS, "old-system.csv only", False),
        (SA, "both files", False),
    ]
    assert view.templates[0].title == "OWN FUNDS REQUIREMENTS (CA2)"
    assert view.scope_param == ""


def test_each_template_is_a_checkbox_and_the_ones_compared_are_ticked(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)

    page = client.get(_address(earlier, later, templates=SA)).text
    boxes = dict(
        re.findall(r'<input type="checkbox" name="templates" value="([^"]+)"( checked)?', page)
    )

    assert boxes == {OWN_FUNDS: "", SA: " checked"}


def test_the_boxes_ticked_are_the_templates_compared(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    """A form of ticked boxes sends ``templates`` once per box."""
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)
    address = f"{_address(earlier, later)}&templates={SA}&templates={OWN_FUNDS}"

    view = _view(client, address)

    assert view.comparison.scope is not None
    assert view.comparison.scope.templates == (OWN_FUNDS, SA)
    assert view.scope_param == f"{OWN_FUNDS},{SA}"


# ---------------------------------------------------------------------------
# What the page then shows
# ---------------------------------------------------------------------------


def test_a_difference_in_another_template_is_no_longer_on_the_page(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    # Arrange — the two agree on OF 07.00; rwa-filer's total risk exposure is 250,000 higher.
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)

    # Act
    whole = client.get(_address(earlier, later))
    scoped = client.get(_address(earlier, later, templates="OF 07.00"))

    # Assert
    whole_view, scoped_view = whole.context["view"], scoped.context["view"]  # type: ignore[attr-defined]
    assert not whole_view.comparison.is_equivalent, "the pair must differ as a whole"
    assert {item.table for item in whole_view.tables} == {OWN_FUNDS_TABLE}
    assert scoped_view.comparison.is_equivalent
    assert scoped_view.identical
    assert scoped_view.tables == ()
    assert _verdict(scoped.text) == f"Equivalent in {SA}"


def test_a_difference_in_the_template_chosen_is_all_the_page_lists(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    # Arrange — a different risk weight in OF 07.00, and a different total risk exposure too.
    earlier, later = _pair(workspace, tmp_path, risk_weight_row="0220", other_risk=250_000.0)

    # Act
    response = client.get(_address(earlier, later, templates=SA))
    view = response.context["view"]  # type: ignore[attr-defined]

    # Assert
    count = len(view.comparison.findings)
    assert {item.table for item in view.tables} == {TABLE}
    assert {cell.table for cell in view.cells} == {TABLE}
    assert count > 0
    assert _verdict(response.text) == (
        f"{count} finding{'s' if count != 1 else ''} to explain in {SA}"
    )


def test_the_page_says_what_was_left_out_and_which_rules_were_not_run(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)

    response = client.get(_address(earlier, later, templates=SA))
    scope = response.context["view"].comparison.scope  # type: ignore[attr-defined]
    page = _text(response.text)
    said = page[page.index("Comparing ") : page.index("Change the templates compared")]

    assert scope.left_out == (OWN_FUNDS,)
    assert "boe_b0222" in scope.rules_not_run
    assert f"Comparing {SA} only." in said
    assert f"1 other template either file reports is left out: {OWN_FUNDS} ." in said
    assert f"{len(scope.rules_not_run)} rules also read a template outside these" in said


def test_a_whole_comparison_says_nothing_of_a_choice(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)

    response = client.get(_address(earlier, later))

    assert response.context["view"].comparison.scope is None  # type: ignore[attr-defined]
    assert 'id="revision-templates"' not in response.text
    assert " in OF" not in _verdict(response.text)


def test_rule_outcomes_are_of_the_rules_that_read_the_templates_compared(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    """boe_b0703 reads OF 07.00 alone, and breaks where the ECAI columns are left empty."""
    # Arrange — only the old system fills the ECAI columns in.
    earlier, later = _pair(workspace, tmp_path, earlier={"ecai_columns": True})

    # Act
    whole = _view(client, _address(earlier, later))
    own_funds = _view(client, _address(earlier, later, templates=OWN_FUNDS))
    standardised = _view(client, _address(earlier, later, templates=SA))

    # Assert
    assert "boe_b0703" in {rule.rule_id for rule in whole.broken}
    assert own_funds.broken == () and own_funds.fixed == ()
    assert own_funds.comparison.is_equivalent
    assert "boe_b0703" in {rule.rule_id for rule in standardised.broken}


def test_rules_broken_in_both_are_counted_within_the_templates_compared(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    """Neither file fills the ECAI columns in: boe_b0703 breaks in both, in OF 07.00."""
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)

    whole = _view(client, _address(earlier, later))
    own_funds = _view(client, _address(earlier, later, templates=OWN_FUNDS))

    assert whole.still_broken > 0, "a rule must break in both files, or this proves nothing"
    assert "boe_b0703" in whole.shared_breaks
    assert own_funds.still_broken == 0
    assert own_funds.shared_breaks == ()


# ---------------------------------------------------------------------------
# The choice is kept
# ---------------------------------------------------------------------------


def test_every_link_of_the_page_keeps_the_choice_but_the_one_that_drops_it(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    # Arrange — a difference in OF 07.00, so the page has filters, categories and a finding.
    earlier, later = _pair(workspace, tmp_path, risk_weight_row="0220", other_risk=250_000.0)
    base = f"/returns/{later.return_id}/compare"

    # Act
    page = unescape(client.get(_address(earlier, later, templates=SA)).text)
    links = [link for link in re.findall(r'href="([^"]+)"', page) if link.startswith(f"{base}?")]
    kept = [link for link in links if parse_qs(urlsplit(link).query).get("templates") == [SA]]
    dropped = [link for link in links if link not in kept]

    # Assert
    assert len(kept) >= 4, "swap, the brief, a category and a finding must all be links here"
    assert len(dropped) == 1
    assert f'<a id="compare-every-template" href="{dropped[0]}"' in page
    assert f'<input type="hidden" name="templates" value="{SA}">' in page


def test_the_brief_is_of_the_templates_compared(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)

    brief = client.get(_address(earlier, later, templates=SA, download="brief")).text

    assert f"EQUIVALENT in {SA}: " in brief
    assert f"  compared   {SA} only" in brief.splitlines()
    assert "blocking finding(s) in the whole file" in brief


def test_the_command_line_hint_names_the_templates_compared(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)

    page = unescape(client.get(_address(earlier, later, templates=SA)).text)

    assert f"rwa-filer compare EARLIER LATER --templates {SA}" in page


# ---------------------------------------------------------------------------
# Compared once per choice
# ---------------------------------------------------------------------------


def test_a_pair_is_compared_once_for_a_choice_however_it_is_written(
    workspace: Workspace, tmp_path: Path
) -> None:
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)

    scoped = workspace.comparison(earlier, later, ["OF 07.00"])

    assert workspace.comparison(earlier, later, [SA]) is scoped
    assert workspace.kept_comparison(earlier, later, ["of07.00.01.01"]) is scoped
    assert scoped.scope is not None


def test_a_choice_and_the_whole_pair_are_kept_apart(workspace: Workspace, tmp_path: Path) -> None:
    earlier, later = _pair(workspace, tmp_path, other_risk=250_000.0)

    scoped = workspace.comparison(earlier, later, [SA])
    kept_whole_before = workspace.kept_comparison(earlier, later)
    whole = workspace.comparison(earlier, later)

    assert kept_whole_before is None
    assert whole is not scoped
    assert whole.scope is None and not whole.is_equivalent
    assert scoped.is_equivalent
    assert workspace.kept_comparison(earlier, later, [OWN_FUNDS]) is None


# ---------------------------------------------------------------------------
# Refused
# ---------------------------------------------------------------------------


def test_a_template_the_module_does_not_have_is_refused_with_the_one_meant(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    earlier, later = _pair(workspace, tmp_path)

    response = client.get(_address(earlier, later, templates="C 07.00"))

    assert response.status_code == 400
    page = unescape(response.text)
    assert "The two returns could not be compared" in page
    assert f"has no template 'C 07.00'; did you mean {SA}?" in page


def test_a_template_neither_file_reports_is_refused_not_drawn_as_equivalent(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    earlier, later = _pair(workspace, tmp_path)

    response = client.get(_address(earlier, later, templates="OF 09.01"))

    assert response.status_code == 400
    assert "neither return reports OF09.01.01" in unescape(response.text)
