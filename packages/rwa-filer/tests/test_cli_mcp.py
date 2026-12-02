"""Exercise the agent-only workflow through the same stdio transport a client uses."""

from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING, Any

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from dash_builders import BROKEN_CSV, CLEAN_CSV, HEADER_FORM
from rwa_filer.cli import main

if TYPE_CHECKING:
    from pathlib import Path


async def _call(session: ClientSession, name: str, **args: object) -> dict[str, Any]:
    result = await session.call_tool(name, args)
    assert not result.isError, result.content
    assert result.structuredContent is not None
    return result.structuredContent


@pytest.mark.parametrize("use_root", [False, True], ids=["working-directory", "explicit-root"])
def test_agent_opens_and_investigates_a_return(tmp_path: Path, use_root: bool) -> None:
    root = tmp_path / "returns"
    month = root / "March"
    month.mkdir(parents=True)
    (month / "draft.csv").write_text(BROKEN_CSV)
    (root / "notes.txt").write_text("plain text")
    (tmp_path / "elsewhere.csv").write_text(BROKEN_CSV)
    child = StdioServerParameters(
        command=sys.executable,
        args=["-m", "rwa_filer.cli", "mcp", *(["--root", str(root)] if use_root else [])],
        cwd=tmp_path if use_root else root,
    )

    async def investigate() -> None:
        async with stdio_client(child) as (reader, writer), ClientSession(reader, writer) as client:
            await client.initialize()
            assert (await _call(client, "list_returns"))["returns"] == []
            assert (await _call(client, "list_files"))["items"] == [
                {"path": "March", "kind": "directory"}
            ]
            assert (await _call(client, "list_files", path="March"))["items"] == [
                {"path": "March/draft.csv", "kind": "file"}
            ]
            for tool, args in [
                ("list_files", {"path": ".."}),
                ("open_return", {"path": str(tmp_path / "elsewhere.csv"), **HEADER_FORM}),
                ("open_return", {"path": "March/draft.csv"}),
            ]:
                assert (await client.call_tool(tool, args)).isError
            assert (await _call(client, "list_returns"))["returns"] == []

            opened = await _call(client, "open_return", path="March/draft.csv", **HEADER_FORM)
            return_id = opened["return_id"]
            assert (await _call(client, "list_returns"))["returns"][0]["return_id"] == return_id
            summary = await _call(client, "get_return", return_id=return_id)
            assert summary["status"] == "BLOCKED" and summary["reference_date"] == "2027-03-31"
            findings = await _call(client, "list_findings", return_id=return_id)
            rule_id = next(
                item["subject"] for item in findings["items"] if item["code"] == "VAL001"
            )
            rule = await _call(client, "get_rule", return_id=return_id, rule_id=rule_id)
            assert rule["status"] == "FAIL" and rule["items"][0]["addresses"]
            facts = await _call(client, "read_facts", return_id=return_id, table="OF07.00.01.01")
            assert facts["total"] == 2

            # An analyst can correct the source and open a second snapshot in the same session.
            (month / "corrected.csv").write_text(CLEAN_CSV)
            corrected = await _call(
                client, "open_return", path="March/corrected.csv", **HEADER_FORM
            )
            assert corrected["status"] == "INCOMPLETE" and corrected["return_id"] != return_id
            assert (await _call(client, "get_return", return_id=return_id))["status"] == "BLOCKED"

    asyncio.run(investigate())
    assert (month / "draft.csv").read_text() == BROKEN_CSV


def test_file_discovery_pages_and_respects_symlinks(tmp_path: Path) -> None:
    root = tmp_path / "returns"
    root.mkdir()
    outside = tmp_path / "outside.csv"
    outside.write_text(BROKEN_CSV)
    try:
        (root / "external.csv").symlink_to(outside)
        (root / "external-dir").symlink_to(tmp_path, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    for number in range(26):
        (root / f"{number:02d}.csv").touch()

    async def browse() -> None:
        child = StdioServerParameters(
            command=sys.executable, args=["-m", "rwa_filer.cli", "mcp"], cwd=root
        )
        async with stdio_client(child) as (reader, writer), ClientSession(reader, writer) as client:
            await client.initialize()
            first = await _call(client, "list_files")
            assert first["total"] == 26 and len(first["items"]) == 25
            last = await _call(client, "list_files", offset=first["next_offset"])
            assert (
                last["items"] == [{"path": "25.csv", "kind": "file"}]
                and last["next_offset"] is None
            )
            assert (await client.call_tool("list_files", {"offset": -1})).isError
            assert (await client.call_tool("list_files", {"path": "external-dir"})).isError
            for path in ["external.csv", "external-dir/outside.csv"]:
                assert (
                    await client.call_tool("open_return", {"path": path, **HEADER_FORM})
                ).isError

    asyncio.run(browse())


def test_missing_mcp_root_exits_on_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["mcp", "--root", str(tmp_path / "missing")]) == 1
    captured = capsys.readouterr()
    assert "directory" in captured.err and not captured.out
