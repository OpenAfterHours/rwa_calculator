"""A local MCP client shares the browser's working return throughout one dashboard session."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from starlette.testclient import TestClient

from dash_builders import BASE_URL, HEADER_FORM, draft
from rwa_filer.cli import main
from rwa_filer.dash import create_app

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from rwa_filer.dash import Workspace

AGENT_HEADERS = {
    "Authorization": "Bearer agent-secret",
    "Accept": "application/json, text/event-stream",
}


def rpc(client: TestClient, method: str, params: dict[str, Any]) -> dict[str, Any]:
    response = client.post(
        "/mcp",
        headers=AGENT_HEADERS,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def call(client: TestClient, name: str, **arguments: object) -> dict[str, Any]:
    return rpc(client, "tools/call", {"name": name, "arguments": arguments})


def test_agent_sees_only_shared_files_and_the_current_draft(
    workspace: Workspace, broken_csv: Path
) -> None:
    app = create_app(workspace, token="browser-secret", mcp_token="agent-secret", progress_after=60)
    with TestClient(app, base_url=BASE_URL) as client:
        client.get("/?token=browser-secret")
        assert "Share with agent" in client.get("/").text
        page = client.get("/?task=agent")
        assert f"{BASE_URL}/mcp" in page.text
        assert "Bearer agent-secret" in page.text
        assert page.headers["cache-control"] == "no-store"
        assert (
            client.post("/mcp").status_code == 401
        )  # A browser cookie is not an agent credential.
        rpc(
            client,
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        dashboard_tools = {tool["name"] for tool in rpc(client, "tools/list", {})["tools"]}
        assert dashboard_tools.isdisjoint({"list_files", "open_return"})
        assert call(client, "list_returns")["structuredContent"]["returns"] == []

        data = {"path": str(broken_csv), **HEADER_FORM}
        private = client.post("/open", data=data, follow_redirects=False).headers["location"]
        shared = client.post(
            "/open",
            data={**HEADER_FORM, "share_with_agent": "on"},
            files={"file": ("selected.csv", broken_csv.read_bytes(), "text/csv")},
            follow_redirects=False,
        ).headers["location"]
        return_id = shared.split("/")[-1]
        listed = call(client, "list_returns")["structuredContent"]["returns"]
        assert [item["return_id"] for item in listed] == [return_id]
        assert call(client, "get_return", return_id=private.split("/")[-1])["isError"]
        pre = call(client, "get_return", return_id=return_id)["structuredContent"]
        assert pre["revision"] == 0 and pre["status"] == "BLOCKED"
        findings = call(client, "list_findings", return_id=return_id)["structuredContent"]
        assert findings["total"] and findings["items"]
        rule_id = next(item["subject"] for item in findings["items"] if item["code"] == "VAL001")
        rule = call(client, "get_rule", return_id=return_id, rule_id=rule_id)["structuredContent"]
        assert rule["status"] == "FAIL" and rule["items"][0]["addresses"]
        opened = workspace.get(return_id)
        assert opened is not None
        draft(client, opened, "0010", value="0", reason="Source correction")
        revised = call(client, "get_return", return_id=return_id)["structuredContent"]
        assert revised["revision"] == 1 and revised["applied_adjustments"] == 1
        facts = call(
            client,
            "read_facts",
            return_id=return_id,
            table="OF07.00.01.01",
            sheet="0008",
            row="0010",
            column="0010",
        )["structuredContent"]
        assert facts["revision"] == 1 and facts["items"][0]["value"] == 0.0
        client.post(shared + "/sharing", data={"shared": "no"})
        assert call(client, "get_return", return_id=return_id)["isError"]
        assert call(client, "list_returns")["structuredContent"]["returns"] == []


def test_mcp_is_opt_in_and_uses_separate_credentials(workspace: Workspace) -> None:
    with TestClient(create_app(workspace), base_url=BASE_URL) as client:
        assert "Share with agent" not in client.get("/").text
        assert "rwa-filer ui --mcp" in client.get("/?task=agent").text
        assert client.post("/mcp").status_code == 404

    with TestClient(
        create_app(workspace, token="browser", mcp_token="agent-secret"), base_url=BASE_URL
    ) as client:
        assert client.get("/", headers=AGENT_HEADERS).status_code == 403
        assert (
            client.post(
                "/mcp", headers={**AGENT_HEADERS, "Origin": "https://example.com"}
            ).status_code
            == 403
        )


def test_mcp_flag_starts_the_empty_dashboard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = {}
    monkeypatch.setattr("rwa_filer.dash.serve", lambda workspace, **kwargs: seen.update(kwargs))
    assert main(["ui", "--mcp", "--no-browser", "--workdir", str(tmp_path)]) == 0
    assert seen["mcp"] and seen["start_path"] == "/"
