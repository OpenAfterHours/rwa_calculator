"""Review a filing's breaks and their cell evidence through the server-rendered queue."""

from __future__ import annotations

import re
from html import unescape
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

from rwa_filer.dash import views

if TYPE_CHECKING:
    from _pytest.monkeypatch import MonkeyPatch
    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn


def _link_url(html: str, attribute: str, value: str) -> str:
    tag = re.search(rf'<a\b[^>]*\b{attribute}="{value}"[^>]*>', html)
    assert tag is not None, f'No link with {attribute}="{value}"'
    href = re.search(r'href="([^"]+)"', tag.group())
    assert href is not None
    return unescape(href[1])


def test_next_and_previous_cross_queue_pages_with_the_same_filters(
    client: TestClient, broken: OpenedReturn, monkeypatch: MonkeyPatch
) -> None:
    # Arrange — only one of the two error rules fits on a page.
    monkeypatch.setattr(views, "RULES_PER_PAGE", 1)
    url = f"/returns/{broken.return_id}/rules"
    filters = {"status": "FAIL", "template": "OF07.00.01", "q": "boe_b07", "severity": "ERROR"}
    first = client.get(url, params={**filters, "rule": "boe_b0708"})

    # Act — follow the same links a keyboard or script-free browser uses.
    second = client.get(_link_url(first.text, "data-step", "next"))
    back = client.get(_link_url(second.text, "data-step", "previous"))
    direct = client.get(url, params={**filters, "rule": "boe_b0713"})

    # Assert — the selected rule, its page and the filtered scope travel together.
    assert second.is_success and back.is_success
    assert dict(second.url.params) == {**filters, "page": "2", "rule": "boe_b0713"}
    assert {key: back.url.params[key] for key in filters} == filters
    assert back.url.params.get("page", "1") == "1" and back.url.params["rule"] == "boe_b0708"
    assert direct.is_success
    results = client.get(_link_url(direct.text, "id", "back-to-results"))
    assert results.is_success and dict(results.url.params) == {**filters, "page": "2"}
    assert set(re.findall(r'data-rule="([^"]+)"', results.text)) == {"boe_b0713"}
    for response, rule_id in ((second, "boe_b0713"), (back, "boe_b0708"), (direct, "boe_b0713")):
        assert f">{rule_id}</span>" in response.text.split('id="rule-detail"', 1)[1]


def test_search_opens_a_later_result_in_a_separate_evidence_view(
    client: TestClient, broken: OpenedReturn, monkeypatch: MonkeyPatch
) -> None:
    # Arrange — the warning follows both errors in queue order.
    monkeypatch.setattr(views, "RULES_PER_PAGE", 1)
    url = f"/returns/{broken.return_id}/rules"
    initial = client.get(url)
    assert initial.is_success and 'id="queue-results"' in initial.text
    assert 'id="rule-detail"' not in initial.text
    assert '<details id="queue-filters">' in initial.text
    assert set(re.findall(r'data-rule="([^"]+)"', initial.text)) == {"boe_b0708"}

    # Act — search from the first page without explicitly selecting a rule.
    result = client.get(url, params={"q": "boe_b0721"})
    opened = client.get(_link_url(result.text, "data-rule", "boe_b0721"))
    returned = client.get(_link_url(opened.text, "id", "back-to-results"))

    # Assert — searching and leaving evidence both show only the same filtered results.
    for results in (result, returned):
        assert results.is_success and 'id="queue-results"' in results.text
        assert 'id="rule-detail"' not in results.text
        assert set(re.findall(r'data-rule="([^"]+)"', results.text)) == {"boe_b0721"}
    assert opened.is_success and 'id="queue-results"' not in opened.text
    assert "boe_b0721" in opened.text.split('id="rule-detail"', 1)[1]
    assert returned.url.params["q"] == "boe_b0721"


def test_an_empty_queue_retains_the_entire_filings_verdict_and_coverage(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Arrange — the visible errors-only set omits an actual failed warning.
    base = f"/returns/{broken.return_id}"
    report = broken.validation.report
    assert report is not None
    assert any(rule.status == "FAIL" and rule.severity == "WARNING" for rule in report.results)
    client.post(f"{base}/review", data={"section": "rules", "errors_only": "1"})

    # Act — narrow that working list further until no rule is visible.
    result = client.get(f"{base}/rules", params={"q": "no-matching-rule"})

    # Assert — clearing the display removes neither the blockers nor the unchecked rules.
    assert result.is_success and "No rule matches." in result.text
    summary = result.text.split('aria-label="Whole return validation">', 1)[1].split("</details>")[
        0
    ]
    assert f"{len(broken.validation.blocking)} blocking findings" in summary
    assert "Blocked" in summary
    assert f"{report.rules_executed:,} of {report.rules_enforced:,} rules ran" in summary
    counts = report.status_counts()
    assert f"{counts['FAIL']:,} failed · {counts['NOT_EVALUATED']:,} not evaluated" in summary


def test_occurrence_opens_its_own_cell_evidence_beyond_the_initial_batch(
    client: TestClient, broken: OpenedReturn, monkeypatch: MonkeyPatch
) -> None:
    # Arrange — this rule fails on c0010 and c0030, with only the first in the initial batch.
    monkeypatch.setattr(views, "FAILURES_LISTED", 1)
    url = f"/returns/{broken.return_id}/rules"

    # Act
    result = client.get(url, params={"rule": "boe_b0713", "occurrence": "2"})

    # Assert — the only displayed occurrence links to the later column on the real template.
    assert result.is_success
    detail = result.text.split('id="rule-detail"', 1)[1]
    assert re.findall(r'data-occurrence="(\d+)"', detail) == ["2"]
    links = re.findall(r'href="([^"]+/templates\?[^"]+)"', detail)
    cells = [parse_qs(urlsplit(unescape(link)).query) for link in links]
    assert cells and {cell["col"][0] for cell in cells} == {"0030"}
    assert all(cell["focus"] == ["boe_b0713"] for cell in cells)
    evidence = detail.split("<caption>Cells read by this rule</caption>", 1)[1].split("</table>")[0]
    assert "-5,000 GBP" in evidence and "Unreported" in evidence
