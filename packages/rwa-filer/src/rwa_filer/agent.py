"""Local MCP tools for investigating regulatory returns.

Both transports read validated returns from a session workspace. The browser
selects returns for dashboard HTTP clients. A stdio client owns its workspace
and can open supported files beneath its configured directory.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

import polars as pl
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from starlette.concurrency import run_in_threadpool

from rwa_filer.dash.workspace import Workspace
from rwa_filer.readers import INSTANCE_SUFFIXES, SUPPORTED_SUFFIXES, HeaderFields

if TYPE_CHECKING:
    from rwa_filer.dash.workspace import OpenedReturn, WorkingReturn

_PAGE_SIZE = 25
_READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def review_server(workspace: Workspace) -> FastMCP:
    """Build the review tools over the returns shared in this workspace."""
    server = FastMCP("rwa-filer", stateless_http=True, json_response=True, log_level="WARNING")

    async def working(return_id: str) -> WorkingReturn:
        opened = workspace.get(return_id, shared_only=True)
        if opened is None:
            raise ValueError("No shared return has that ID.")
        result = await run_in_threadpool(workspace.working, opened)
        if workspace.get(return_id, shared_only=True) is None:
            raise ValueError("This return is no longer shared.")
        return result

    @server.tool(annotations=_READ_ONLY)
    def list_returns() -> dict[str, Any]:
        """List the returns available for review in this session and their IDs."""
        return {"returns": [_identity(opened) for opened in workspace.returns(shared_only=True)]}

    @server.tool(annotations=_READ_ONLY)
    async def get_return(return_id: str) -> dict[str, Any]:
        """Get the current working verdict, draft revision, scope, tables and completeness reasons."""
        draft = await working(return_id)
        current = draft.current
        validation = current.validation
        return {
            **_identity(current),
            **_draft_state(draft),
            "currency": current.ret.header.currency,
            "taxonomy": current.release.version,
            "status": validation.status,
            "blocking_findings": len(validation.blocking),
            "completeness": [asdict(cause) for cause in validation.completeness],
            "tables": await run_in_threadpool(lambda: current.ret.tables),
            "fact_count": current.ret.facts.height,
        }

    @server.tool(annotations=_READ_ONLY)
    async def list_findings(return_id: str, offset: int = 0) -> dict[str, Any]:
        """List current validation findings, including rule IDs and publisher notes, 25 at a time."""
        draft = await working(return_id)
        findings = draft.current.validation.findings
        return {
            **_draft_state(draft),
            **_page_info(len(findings), offset),
            "items": [
                {
                    "code": item.code,
                    "severity": item.severity,
                    "subject": item.subject,
                    "message": item.message,
                    "expected": item.expected,
                    "actual": item.actual,
                    "reference": item.reference,
                    "publisher_issues": item.publisher_issues,
                }
                for item in findings[offset : offset + _PAGE_SIZE]
            ],
        }

    @server.tool(annotations=_READ_ONLY)
    async def get_rule(return_id: str, rule_id: str, offset: int = 0) -> dict[str, Any]:
        """Inspect a rule's working verdict, reason and failing evaluations with their cell addresses."""
        draft = await working(return_id)
        report = draft.current.validation.report
        rule = next((r for r in report.results if r.rule_id == rule_id), None) if report else None
        if rule is None:
            raise ValueError("This return has no result for that rule ID.")
        return {
            **_draft_state(draft),
            "rule_id": rule.rule_id,
            "status": rule.status,
            "severity": rule.severity,
            "reason": rule.reason,
            "detail": rule.detail,
            "satisfied": rule.satisfied,
            "unsatisfied": rule.unsatisfied,
            **_page_info(len(rule.failures), offset),
            "items": [asdict(item) for item in rule.failures[offset : offset + _PAGE_SIZE]],
        }

    @server.tool(annotations=_READ_ONLY)
    async def read_facts(
        return_id: str,
        table: str,
        sheet: str | None = None,
        row: str | None = None,
        column: str | None = None,
        open_key: str | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read a page of reported facts from a working table, optionally filtered by cell coordinates."""
        draft = await working(return_id)
        coordinates = {
            "table": table,
            "sheet": sheet,
            "row": row,
            "column": column,
            "open_key": open_key,
        }

        def select() -> dict[str, Any]:
            frame = draft.current.ret.facts.filter(
                *[pl.col(key) == value for key, value in coordinates.items() if value is not None]
            )
            return {
                **_draft_state(draft),
                **_page_info(frame.height, offset),
                "items": frame.slice(min(offset, frame.height), _PAGE_SIZE).to_dicts(),
            }

        return await run_in_threadpool(select)

    return server


def standalone_server(root: Path) -> FastMCP:
    """Build a stdio session that can discover and open returns beneath ``root``."""
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"--root must be an existing directory: {root}")
    workspace = Workspace(root)
    server = review_server(workspace)

    def resolve(path: str) -> Path:
        candidate = (root / path).resolve()
        if not candidate.is_relative_to(root):
            raise ValueError("The path is outside the configured returns directory.")
        return candidate

    @server.tool(annotations=_READ_ONLY)
    def list_files(path: str = ".", offset: int = 0) -> dict[str, Any]:
        """List subdirectories and supported return files in one directory, 25 at a time.

        Paths are relative to the configured root. Pass a directory from the
        results as path to browse it, or pass a file path to open_return.
        """
        entries = []
        for entry in sorted(resolve(path).iterdir()):
            if entry.is_symlink() and not entry.resolve().is_relative_to(root):
                continue
            if entry.is_dir():
                kind = "directory"
            elif (
                entry.suffix.lower() in (*SUPPORTED_SUFFIXES, *INSTANCE_SUFFIXES)
                and entry.is_file()
            ):
                kind = "file"
            else:
                continue
            entries.append({"path": entry.relative_to(root).as_posix(), "kind": kind})
        return {**_page_info(len(entries), offset), "items": entries[offset : offset + _PAGE_SIZE]}

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False))
    async def open_return(
        path: str,
        entity: str | None = None,
        reference_date: date | None = None,
        module: str | None = None,
        currency: str | None = None,
        entity_scheme: str | None = None,
        taxonomy: str | None = None,
    ) -> dict[str, str]:
        """Open and validate a file under the configured root. Use its return_id in review tools.

        CSV and Parquet fact tables require entity, reference_date (YYYY-MM-DD) and module.
        Workbooks and XBRL instances (including ZIP) supply their own header. Set optional
        header fields to override it, or taxonomy to choose a shipped release version.
        Reopen a corrected file to validate a fresh snapshot under a new ID.
        """
        fields = HeaderFields(
            entity=entity,
            reference_date=reference_date,
            module=module,
            currency=currency,
            entity_scheme=entity_scheme,
        )
        opened = await run_in_threadpool(workspace.open, resolve(path), fields, taxonomy=taxonomy)
        workspace.set_shared(opened.return_id, shared=True)
        return {**_identity(opened), "status": opened.validation.status}

    return server


def _identity(opened: OpenedReturn) -> dict[str, str]:
    header = opened.ret.header
    return {
        "return_id": opened.return_id,
        "name": opened.name,
        "module": header.module,
        "entity": header.entity_identifier,
        "reference_date": header.reference_date.isoformat(),
    }


def _draft_state(draft: WorkingReturn) -> dict[str, Any]:
    return {
        "return_id": draft.opened.return_id,
        "revision": draft.revision,
        "applied_adjustments": len(draft.applied),
        "draft_problem": draft.problem,
    }


def _page_info(total: int, offset: int) -> dict[str, int | None]:
    if offset < 0:
        raise ValueError("Offset must be zero or greater.")
    end = offset + _PAGE_SIZE
    return {"offset": offset, "total": total, "next_offset": end if end < total else None}
