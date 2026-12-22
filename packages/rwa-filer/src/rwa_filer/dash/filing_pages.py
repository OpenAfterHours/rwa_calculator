"""
The write actions: draft a cell override, build the package, sign it off, verify it.

Pipeline position:
    browser form  ->  these routes  ->  dash.filing  ->  filing / workflow.acts
        ->  files on disk (instance, zip, manifest, ledger, sign-off)

Key responsibilities:
- Take each act a preparer can take on the command line — adjust, build, sign
  off, verify — as a form, and say plainly why one was refused.
- Write files only where the person said, and offer for download only the
  files a build recorded — never a path the browser names.
- Keep every refusal on the page it was made from: an override refused on the
  template grid is reported there, not on another page.
- Draw a build that failed as the latest thing that happened: its reason at the
  top of the page, and the build before it — still the last one on record —
  marked as the earlier build, so its outcome is not read as this one's.
- Run what validates the whole return — a build, and the re-validation a
  drafted or withdrawn override calls for — as a dashboard task, so a return
  that takes more than a moment shows its progress instead of a page that does
  not answer.

References:
- rwa_filer.cli — ``build``, ``signoff`` and ``verify``, which these mirror
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final

from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, RedirectResponse
from starlette.routing import Route

from rwa_filer.dash.context import review_of
from rwa_filer.dash.filing import (
    FILE_KINDS,
    LEFT_OUT_SHOWN,
    BuildOptions,
    blocked_reason,
    build_file,
    build_package,
    draft_adjustment,
    filing_page,
)
from rwa_filer.dash.readiness import readiness
from rwa_filer.dash.selection import read_cell
from rwa_filer.dash.task_pages import follow
from rwa_filer.progress import PHASE_RULES, PHASE_STRUCTURE, PHASE_WRITING
from rwa_filer.workflow.acts import ledger_beside, record_signoff

if TYPE_CHECKING:
    from starlette.datastructures import FormData
    from starlette.requests import Request
    from starlette.responses import Response

    from rwa_filer.dash.context import DashContext
    from rwa_filer.dash.workspace import FilingRecord, OpenedReturn, WorkingReturn
    from rwa_filer.progress import ProgressCallback
    from rwa_filer.readers.detail import Cell

logger = logging.getLogger(__name__)

#: The accuracies the build form offers for monetary figures.
MONETARY_DECIMALS: Final = (-3, 0, 2)
#: The steps of validating the return again with its drafted overrides.
REVALIDATION_PHASES: Final = (PHASE_STRUCTURE, PHASE_RULES)
#: The steps of a build: validate as the file will be written, then write it.
BUILD_PHASES: Final = (PHASE_STRUCTURE, PHASE_RULES, PHASE_WRITING)


# =============================================================================
# Public entry point
# =============================================================================


def routes(context: DashContext) -> list[Route]:
    """The write actions, bound to ``context``."""
    pages = FilingPages(context)
    prefix = "/returns/{return_id}"
    return [
        Route(f"{prefix}/filing", pages.filing, name="filing"),
        Route(f"{prefix}/adjustments", pages.draft, methods=["POST"], name="draft"),
        Route(f"{prefix}/adjustments/drop", pages.drop, methods=["POST"], name="drop"),
        Route(f"{prefix}/build", pages.build, methods=["POST"], name="build"),
        Route(f"{prefix}/builds/{{index:int}}/signoff", pages.signoff, methods=["POST"]),
        Route(f"{prefix}/builds/{{index:int}}/files/{{kind}}", pages.download, name="download"),
    ]


class FilingPages:
    """The handlers of the write actions."""

    def __init__(self, context: DashContext) -> None:
        self.context = context

    def filing(self, request: Request) -> Response:
        """The File page."""
        return self._page(
            request,
            self.context.working(request),
            verify=request.query_params.get("verify") == "1",
        )

    async def draft(self, request: Request) -> Response:
        """Draft an override of a figure, from the template grid's cell panel or its Fix page."""
        opened = self.context.opened(request)
        form = await request.form()
        back = _local(_text(form, "next"), f"/returns/{opened.return_id}/templates")
        try:
            draft_adjustment(
                self.context.workspace,
                opened,
                cell=_cell(form),
                value=_text(form, "value"),
                remove=_text(form, "remove") == "yes",
                reason=_text(form, "reason"),
                data_type=_text(form, "data_type"),
                also=[_cell_named(str(item)) for item in form.getlist("also")],
            )
        except ValueError as exc:
            self.context.flash(opened.return_id, str(exc))
            return RedirectResponse(back, status_code=303)
        return await self._revalidate(request, opened, back)

    async def drop(self, request: Request) -> Response:
        """Withdraw a drafted override."""
        opened = self.context.opened(request)
        form = await request.form()
        self.context.workspace.drop_adjustment(opened.return_id, _cell(form))
        back = _local(_text(form, "next"), f"/returns/{opened.return_id}/filing")
        return await self._revalidate(request, opened, back)

    async def build(self, request: Request) -> Response:
        """Build the filing package, as ``rwa-filer build`` would.

        A form that cannot be a build is refused at once; the build itself runs
        as a task, whose progress is shown if it takes a while.
        """
        opened = self.context.opened(request)
        form = await request.form()
        try:
            options = _build_options(form)
        except ValueError as exc:
            return self._page(
                request, self._working(opened), error=str(exc), failed_build=True, status_code=400
            )
        workspace, at = self.context.workspace, datetime.now(UTC)

        def work(progress: ProgressCallback) -> str:
            build_package(workspace, opened, options, at=at, progress=progress)
            # To what the build did — written, or not and why — which is below
            # the form: the form itself is what the person has just filled in.
            return f"/returns/{opened.return_id}/filing#package"

        def refused(request: Request, error: str, status_code: int) -> Response:
            return self._page(
                request,
                self._working(opened),
                error=error,
                failed_build=True,
                status_code=status_code,
            )

        task = self.context.tasks.start(
            f"Building the filing package for {opened.name}",
            work,
            phases=BUILD_PHASES,
            refused=refused,
        )
        return await follow(self.context, request, task)

    async def signoff(self, request: Request) -> Response:
        """Record an approval of a written package, bound to its checksum."""
        opened = self.context.opened(request)
        record = self._record(request, opened)
        manifest = record.package.manifest_path
        if manifest is None:
            raise HTTPException(status_code=404, detail="That build wrote no package to sign off.")
        form = await request.form()
        try:
            record_signoff(
                manifest,
                ledger=record.ledger or ledger_beside(manifest),
                approver=_text(form, "approver"),
                role=_text(form, "role"),
                at=datetime.now(UTC),
                statement=_text(form, "statement") or None,
                acknowledge_findings=_text(form, "acknowledge") == "yes",
            )
        except ValueError as exc:
            return self._page(request, self._working(opened), error=str(exc), status_code=400)
        return RedirectResponse(f"/returns/{opened.return_id}/filing#signoff", status_code=303)

    def download(self, request: Request) -> Response:
        """One file a build wrote — only ever a file the build recorded."""
        opened = self.context.opened(request)
        record = self._record(request, opened)
        kind = str(request.path_params["kind"])
        path = build_file(record, kind) if kind in FILE_KINDS else None
        if path is None:
            raise HTTPException(status_code=404, detail="That build has no such file.")
        return FileResponse(path, filename=path.name)

    # -- helpers ----------------------------------------------------------------

    async def _revalidate(self, request: Request, opened: OpenedReturn, back: str) -> Response:
        """Validate ``opened`` again with its drafts as they now stand, then go ``back``.

        The validation is what the page ``back`` would otherwise run while it
        is drawn (``Workspace.working``); run as a task, it shows its progress
        when it takes a while, and the page is then drawn from its result.
        """
        workspace = self.context.workspace

        def work(progress: ProgressCallback) -> str:
            workspace.triage(workspace.working(opened, progress=progress).current)
            return back

        def refused(request: Request, error: str, status_code: int) -> Response:
            return self.context.render(
                request,
                "error.html",
                status_code=status_code,
                title="The return could not be validated with its overrides",
                message=error,
            )

        task = self.context.tasks.start(
            f"Validating {opened.name} with its drafted overrides",
            work,
            phases=REVALIDATION_PHASES,
            refused=refused,
        )
        return await follow(self.context, request, task)

    def _record(self, request: Request, opened: OpenedReturn) -> FilingRecord:
        builds = self.context.workspace.builds(opened.return_id)
        index = int(request.path_params["index"])
        if not 0 <= index < len(builds):
            raise HTTPException(status_code=404, detail="No such build of this return.")
        return builds[index]

    def _working(self, opened: OpenedReturn) -> WorkingReturn:
        return self.context.workspace.working(opened)

    def _page(
        self,
        request: Request,
        working: WorkingReturn,
        *,
        error: str | None = None,
        failed_build: bool = False,
        verify: bool = False,
        status_code: int = 200,
    ) -> Response:
        """The File page.

        Args:
            error: Why the act the page answers was not done.
            failed_build: Whether that act was a build. The page then says the
                package was not built, and marks the last build on record as
                the earlier one: a failed build is not kept, so without the
                mark its predecessor's outcome reads as this build's.
        """
        view = filing_page(
            self.context.workspace, working, verify=verify, review=review_of(request)
        )
        latest = view.latest
        return self.context.render(
            request,
            "filing.html",
            status_code=status_code,
            working=working,
            section="filing",
            view=view,
            readiness=readiness(working.current.validation, self.context.findings(working).triage),
            error=error,
            failed_build=failed_build,
            blocked=blocked_reason(latest.record) if latest else None,
            left_out_shown=LEFT_OUT_SHOWN,
            monetary_decimals=MONETARY_DECIMALS,
        )


# =============================================================================
# Private helpers
# =============================================================================


def _text(form: FormData, name: str) -> str:
    value = form.get(name)
    return value.strip() if isinstance(value, str) else ""


def _cell(form: FormData) -> Cell:
    return (
        _text(form, "table"),
        _text(form, "sheet") or None,
        _text(form, "key") or None,
        _text(form, "row"),
        _text(form, "col"),
    )


def _cell_named(text: str) -> Cell:
    """Another cell a correction is for. One that cannot be read must not be passed over."""
    cell = read_cell(text)
    if cell is None:
        raise ValueError(f"{text!r} does not name a cell, so nothing was drafted.")
    return cell


def _local(target: str, fallback: str) -> str:
    """``target`` if it is an address on this dashboard, else ``fallback``."""
    return target if target.startswith("/") and not target.startswith("//") else fallback


def _build_options(form: FormData) -> BuildOptions:
    """The build form as ``BuildOptions``.

    Raises:
        ValueError: no folder was given, the folder is under the home of a user
            this machine does not have, or an accuracy is not a whole number.
    """
    directory = _text(form, "directory")
    if not directory:
        raise ValueError("Say which folder the package should be written to.")
    try:
        folder = Path(directory).expanduser()
    except RuntimeError:
        # ``~name/...`` for a name with no home here. A RuntimeError is not a
        # refusal the page would draw: left to rise, it is a bare server error.
        raise ValueError(
            f"{directory} starts at the home folder of a user this machine does not know. "
            "Under “Write to”, give the folder's full path."
        ) from None
    try:
        monetary = int(_text(form, "monetary_decimals") or "-3")
        percentage = int(_text(form, "percentage_decimals") or "4")
    except ValueError:
        raise ValueError("The accuracies are whole numbers of decimal places.") from None
    return BuildOptions(
        directory=folder,
        name=_text(form, "name") or None,
        monetary_decimals=monetary,
        percentage_decimals=percentage,
        declare_unreported=_text(form, "declare_unreported") == "yes",
        always_zip=_text(form, "always_zip") == "yes",
        reproducible=_text(form, "reproducible") == "yes",
        force=_text(form, "force") == "yes",
        author=_text(form, "author") or None,
    )
