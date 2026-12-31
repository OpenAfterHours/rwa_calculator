"""
Home — where the dashboard starts, and where every return is opened.

Pipeline position:
    browser  ->  /  ->  home.html
    a file chosen or dropped  ->  /open/details  ->  what the file says of itself
    the form  ->  /open  ->  dash.forms  ->  a dashboard task  ->  the return's Fix page

Key responsibilities:
- Offer each thing a person can start: checking a return, a blank workbook, a
  comparison, a rule to look up, an agent to connect; and list the returns open.
- Say what a chosen file is before anything is asked about it, so the form
  shows what the file states and asks only for the rest: the reporting units of
  a fact table, its entity, its date and its module.
- Open a return from an uploaded file, a path on this machine or the packaged
  sample, and say plainly why one could not be opened. The reading and
  validating run as a dashboard task (``dash.tasks``): a return that takes more
  than a moment shows its progress meanwhile.
- Hand over a blank workbook for a module, as ``rwa-filer template`` writes it.

References:
- rwa_filer.readers.heading — what a file says of itself
- rwa_filer.cli — ``rwa-filer template``
"""

from __future__ import annotations

import logging
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, Final

from polars.exceptions import PolarsError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from rwa_filer.dash.forms import form_values, open_request, read_source
from rwa_filer.dash.home import (
    AGENT,
    CHECK,
    COMPARE,
    RETURNS_LISTED,
    TASKS,
    open_form,
    task_named,
)
from rwa_filer.dash.pages import OPENING_PHASES
from rwa_filer.dash.task_pages import follow
from rwa_filer.extras import MissingExtraError
from rwa_filer.readers import carries_header
from rwa_filer.readers.detail import breakdown_options
from rwa_filer.readers.heading import read_heading
from rwa_filer.release import ReleaseNotFoundError, resolve_release
from rwa_filer.sample import SAMPLE_FIELDS

if TYPE_CHECKING:
    from starlette.requests import Request

    from rwa_filer.dash.context import DashContext
    from rwa_filer.progress import ProgressCallback
    from rwa_filer.readers.heading import Heading

logger = logging.getLogger(__name__)

_WORKBOOK_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# =============================================================================
# Public entry point
# =============================================================================


def routes(context: DashContext) -> list[Route]:
    """Home and what its forms ask for, bound to ``context``."""
    pages = HomePages(context)
    return [
        Route("/", pages.home, name="home"),
        Route("/open", pages.open_return, methods=["POST"], name="open"),
        Route("/open/details", pages.details, methods=["POST"]),
        Route("/open/breakdown-options", pages.breakdown_options, methods=["POST"]),
        Route("/blank-workbook", pages.blank_workbook, name="blank_workbook"),
    ]


class HomePages:
    """The handlers of Home."""

    def __init__(self, context: DashContext) -> None:
        self.context = context

    def home(self, request: Request) -> Response:
        """The task the address names, beside the list of them all."""
        return self._home(request, task=task_named(request.query_params.get("task", "")))

    async def details(self, request: Request) -> Response:
        """What a chosen file says of itself, for the form to show.

        An uploaded file is kept, and ``kept`` names it from then on, so opening
        it does not send it again.
        """
        async with request.form() as form:
            try:
                source = await read_source(self.context.workspace, form)
                heading = await run_in_threadpool(read_heading, source.path)
            except (ValueError, OSError, PolarsError, MissingExtraError) as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
            sample = bool(form.get("sample"))
        return JSONResponse(
            {
                "name": source.name,
                "kept": source.kept,
                "table": not carries_header(source.path),
                **_as_shown(heading, sample=sample),
            }
        )

    async def breakdown_options(self, request: Request) -> Response:
        """The columns of a fact table that could say its reporting units, and one's codes.

        An uploaded file is read as it came, and not kept: Investigate asks for
        the choices of the same file again and again.
        """
        async with request.form() as form:
            upload = form.get("file")
            column = str(form.get("breakdown") or "")
            try:
                if isinstance(upload, UploadFile) and upload.filename:
                    source, suffix = upload.file, Path(upload.filename).suffix
                else:
                    source = (await read_source(self.context.workspace, form)).path
                    suffix = source.suffix
                options = await run_in_threadpool(breakdown_options, source, suffix.lower(), column)
            except (OSError, ValueError, PolarsError) as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(options)

    async def open_return(self, request: Request) -> Response:
        """Open the file the form names, and show what there is to fix.

        What the form itself gets wrong is refused at once; the reading and the
        validation run as a task, whose progress is shown if it takes a while.
        """
        form = await request.form()
        values = form_values(form)
        comparing = form.get("then") == COMPARE
        share = self.context.mcp_token is not None and form.get("share_with_agent") == "on"
        if share:
            values["share_with_agent"] = "on"
        task = COMPARE if comparing else CHECK
        workspace = self.context.workspace
        try:
            source = await read_source(workspace, form)
            values |= source.held
            asked = open_request(source, values)
        except ValueError as exc:
            return self._home(request, task=task, error=str(exc), values=values, status_code=400)

        def work(progress: ProgressCallback) -> str:
            opened = asked.open(workspace, progress)
            workspace.triage(opened)
            if share:
                workspace.set_shared(opened.return_id, shared=True)
            return f"/returns/{opened.return_id}{'/compare' if comparing else ''}"

        def refused(request: Request, error: str, status_code: int) -> Response:
            return self._home(
                request,
                task=task,
                error=error,
                values=values,
                status_code=status_code,
            )

        started = self.context.tasks.start(
            f"Validating {asked.name}", work, phases=OPENING_PHASES, refused=refused
        )
        return await follow(self.context, request, started)

    def blank_workbook(self, request: Request) -> Response:
        """A workbook to fill in for the module the address names."""
        from rwa_filer.readers.excel import write_workbook

        try:
            release = resolve_release(request.query_params.get("module", ""))
            folder = self.context.workspace.directory / "blank" / secrets.token_hex(4)
            folder.mkdir(parents=True)
            path = folder / f"{release.module}-{release.version}.xlsx"
            write_workbook(release.pack, path)
        except (ValueError, ReleaseNotFoundError, MissingExtraError) as exc:
            return self.context.render(
                request,
                "error.html",
                status_code=400,
                title="The workbook could not be written",
                message=str(exc),
            )
        return FileResponse(path, media_type=_WORKBOOK_TYPE, filename=path.name)

    # -- drawing ------------------------------------------------------------------

    def _home(
        self,
        request: Request,
        *,
        task: str,
        error: str | None = None,
        values: dict[str, str] | None = None,
        status_code: int = 200,
    ) -> Response:
        workspace, token = self.context.workspace, self.context.mcp_token
        form = open_form(workspace, values)
        response = self.context.render(
            request,
            "home.html",
            status_code=status_code,
            tasks=TASKS,
            task_key=task,
            listed=[workspace.working(opened) for opened in workspace.returns()],
            error=error,
            form=form,
            checked=form.returns[:RETURNS_LISTED],
            can_share=token is not None,
            mcp_token=token if task == AGENT else None,
        )
        if token is not None:
            response.headers["Cache-Control"] = "no-store"
        return response


# =============================================================================
# Private helpers
# =============================================================================


def _as_shown(heading: Heading, *, sample: bool) -> dict[str, object]:
    """``heading`` as the form's script reads it, its fields named as the form names them.

    ``states`` is what the file says, which the form shows and need not send
    back; ``fill`` is what is filled in for the person, who can change it.
    """
    header = heading.header
    states = {
        "entity": header.entity,
        "entity_scheme": header.entity_scheme,
        "reference_date": header.reference_date.isoformat() if header.reference_date else None,
        "module": header.module,
        "currency": header.currency,
    }
    fill = SAMPLE_FIELDS if sample else {"breakdown": heading.unit, "group_code": heading.group}
    return {
        "kind": heading.kind,
        "figures": heading.figures,
        "states": {name: value for name, value in states.items() if value},
        "fill": {name: value for name, value in fill.items() if value},
        "columns": heading.columns,
        "codes": heading.codes,
    }
