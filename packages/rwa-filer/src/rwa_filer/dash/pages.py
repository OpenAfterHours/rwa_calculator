"""
The read-only pages: open a return, what to fix, its templates, its map, its rules.

Pipeline position:
    browser  ->  these routes  ->  Workspace / dash.views / dash.grid
        ->  DashContext.render  ->  HTML

Key responsibilities:
- Open a return from an uploaded file or a path on this machine, with the
  header a fact table needs, and say plainly why one could not be opened.
  The reading and validating run as a dashboard task (``dash.tasks``): a
  return that takes more than a moment shows its progress meanwhile.
- Draw what is left to fix, the template viewer, the map and the rules of an
  opened return as a build would file it now: with the overrides drafted for it applied, and
  validated again once per change of them (``Workspace.working``).
- Read the one filter the Fix, Templates and Map pages share from the address,
  and answer its box: the rules and cells that match, and the best of them.
- Keep tab selections in the address and share this browser's review settings
  across the pages of the open return.
- Hand over the evidence behind an opened return's verdict as the file
  ``rwa-filer validate --evidence`` writes.
- For a return opened with breakdown columns, split the picked cell by one of
  them, and set each member's figures beside the return's for the broken
  rules that read it (``dash.breakdown``).

References:
- rwa_filer.cli — ``rwa-filer validate``, which these pages show the result of
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Final

from polars.exceptions import PolarsError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from rwa_filer.boe.engine import STATUS_FAIL
from rwa_filer.dash.breakdown import (
    breakdown_summary,
    cell_breakdown,
    pick_dimension,
)
from rwa_filer.dash.context import (
    REVIEW_KEYS,
    SECTIONS,
    THEME_COOKIE,
    THEMES,
    link,
    place,
    read_review,
    review_of,
    review_query,
    save_review,
)
from rwa_filer.dash.fix import COMPARISONS_SHOWN, entry_page, found_page, todo_page
from rwa_filer.dash.forms import form_values, page_number, read_open_form
from rwa_filer.dash.grid import evidence_cells, template_grid
from rwa_filer.dash.return_map import return_map
from rwa_filer.dash.rule_exports import FailureReport, markdown, matched_traces, workbook
from rwa_filer.dash.security import served_securely
from rwa_filer.dash.task_pages import follow
from rwa_filer.dash.views import failed_rule_details, overview, rules_page
from rwa_filer.progress import PHASE_READING, PHASE_RULES, PHASE_STRUCTURE
from rwa_filer.readers.detail import breakdown_options
from rwa_filer.release import release_packs, shipped_releases
from rwa_filer.validate.review import SHOW_ALL, ReviewFilter

if TYPE_CHECKING:
    from starlette.requests import Request

    from rwa_filer.dash.breakdown import CellBreakdown
    from rwa_filer.dash.context import DashContext
    from rwa_filer.dash.filter_bar import FilteredBreaks
    from rwa_filer.dash.findings import PanelGroup
    from rwa_filer.dash.grid import TemplateGrid
    from rwa_filer.dash.selection import Selection
    from rwa_filer.dash.workspace import WorkingReturn
    from rwa_filer.progress import ProgressCallback
    from rwa_filer.workflow.attribution import Attribution

logger = logging.getLogger(__name__)

#: What the panel beside a sheet is about: the cell picked, its sheet, or the whole return.
SIDE_CELL: Final = "cell"
SIDE_SHEET: Final = "sheet"
SIDE_RETURN: Final = "return"
SIDES: Final = (SIDE_CELL, SIDE_SHEET, SIDE_RETURN)
#: The steps of opening a return: read the file, then validate it.
OPENING_PHASES: Final = (PHASE_READING, PHASE_STRUCTURE, PHASE_RULES)


# =============================================================================
# Public entry point
# =============================================================================


def routes(context: DashContext) -> list[Route]:
    """The read-only pages, bound to ``context``."""
    pages = ReturnPages(context)
    sharing = (
        [Route("/returns/{return_id}/sharing", pages.share, methods=["POST"])]
        if context.mcp_token is not None
        else []
    )
    return [
        *sharing,
        Route("/", pages.home, name="home"),
        Route("/open", pages.open_return, methods=["POST"], name="open"),
        Route("/open/breakdown-options", pages.breakdown_options, methods=["POST"]),
        Route("/returns/{return_id}", pages.fix, name="fix"),
        Route("/returns/{return_id}/find", pages.find, name="find"),
        Route("/returns/{return_id}/suggestions", pages.suggestions, name="suggestions"),
        Route("/returns/{return_id}/map", pages.return_map, name="map"),
        Route("/returns/{return_id}/rules", pages.rules, name="rules"),
        Route("/returns/{return_id}/rules/export", pages.export_failures, name="export_failures"),
        Route("/returns/{return_id}/review", pages.set_review, methods=["POST"], name="review"),
        Route("/returns/{return_id}/templates", pages.templates, name="templates"),
        Route(
            "/returns/{return_id}/taxonomy",
            pages.switch_taxonomy,
            methods=["POST"],
            name="switch_taxonomy",
        ),
        Route("/returns/{return_id}/evidence.jsonl", pages.evidence, name="evidence"),
        Route("/theme", pages.theme, methods=["POST"], name="theme"),
    ]


class ReturnPages:
    """The handlers of the read-only pages."""

    def __init__(self, context: DashContext) -> None:
        self.context = context

    def home(self, request: Request) -> Response:
        """The open page: the returns opened so far, and the form to open another."""
        return self._home(request)

    async def breakdown_options(self, request: Request) -> Response:
        """Offer the actual reporting columns and group codes before validation."""
        async with request.form() as form:
            upload = form.get("file")
            path = Path(str(form.get("path") or "")).expanduser()
            column = str(form.get("breakdown") or "")
            if isinstance(upload, UploadFile) and upload.filename:
                source, suffix = upload.file, Path(upload.filename).suffix
            else:
                source, suffix = path, path.suffix
            try:
                options = await run_in_threadpool(breakdown_options, source, suffix.lower(), column)
            except (OSError, ValueError, PolarsError) as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(options)

    async def open_return(self, request: Request) -> Response:
        """Open the uploaded file, or the file at the given path, and show what there is to fix.

        What the form itself gets wrong is refused at once; the reading and the
        validation run as a task, whose progress is shown if it takes a while.
        """
        form = await request.form()
        values = form_values(form)
        share = self.context.mcp_token is not None and form.get("share_with_agent") == "on"
        if share:
            values["share_with_agent"] = "on"
        try:
            asked = await read_open_form(self.context.workspace, form)
        except ValueError as exc:
            return self._home(request, error=str(exc), values=values, status_code=400)
        workspace = self.context.workspace

        def work(progress: ProgressCallback) -> str:
            opened = asked.open(workspace, progress)
            workspace.triage(opened)
            if share:
                workspace.set_shared(opened.return_id, shared=True)
            return f"/returns/{opened.return_id}"

        def refused(request: Request, error: str, status_code: int) -> Response:
            return self._home(request, error=error, values=values, status_code=status_code)

        task = self.context.tasks.start(
            f"Validating {asked.name}", work, phases=OPENING_PHASES, refused=refused
        )
        return await follow(self.context, request, task)

    async def share(self, request: Request) -> Response:
        """Share or withdraw a return through the authenticated dashboard."""
        opened = self.context.opened(request)
        form = await request.form()
        self.context.workspace.set_shared(opened.return_id, shared=form.get("shared") == "yes")
        return RedirectResponse(f"/returns/{opened.return_id}", status_code=303)

    async def switch_taxonomy(self, request: Request) -> Response:
        """Open the return again against the release the form names, and show it."""
        opened = self.context.opened(request)
        form = await request.form()
        version = str(form.get("taxonomy") or "").strip()
        if not version or version == opened.release.version:
            return RedirectResponse(f"/returns/{opened.return_id}", status_code=303)
        workspace = self.context.workspace

        def work(progress: ProgressCallback) -> str:
            made = workspace.reopen(opened, version, progress=progress)
            workspace.triage(made)
            return f"/returns/{made.return_id}"

        def refused(request: Request, error: str, status_code: int) -> Response:
            return self.context.render(
                request,
                "error.html",
                status_code=status_code,
                title="The return could not be opened against that release",
                message=error,
            )

        task = self.context.tasks.start(
            f"Validating {opened.name} against taxonomy {version}",
            work,
            phases=OPENING_PHASES,
            refused=refused,
        )
        return await follow(self.context, request, task)

    def fix(self, request: Request) -> Response:
        """What is left to do about the return, and whether it is fit to file.

        ``item`` in the address is one entry's own page; a rule or a cell in the
        filter shows what it turns up; otherwise it is the whole list.
        """
        working = self.context.working(request)
        filtered = self.context.filtered(request, working)
        query = request.query_params
        wanted = max(page_number(query.get("show")), COMPARISONS_SHOWN)
        key = query.get("item", "")
        group = filtered.every.group(key) if key else None
        entry = entry_page(filtered.findings, group, wanted) if group else None
        found = found_page(filtered, wanted) if filtered.selection.narrowed and not entry else None
        detail = working.opened.detail
        return self.context.render(
            request,
            "fix.html",
            working=working,
            filtered=filtered,
            section="fix",
            entry=entry,
            found=found,
            todo=todo_page(filtered) if not (entry or found) else None,
            settled=bool(key) and group is None,
            agent_enabled=self.context.mcp_token is not None,
            shared=self.context.workspace.get(working.opened.return_id, shared_only=True)
            is not None,
            view=overview(working.current, review=review_of(request)),
            breakdown=breakdown_summary(detail) if detail is not None else None,
            flash=self.context.take_flash(working.opened.return_id),
        )

    def find(self, request: Request) -> Response:
        """Go to the view the filter box is on, filtered to the best match for its words.

        What Enter does, with or without the page's script. Words that match
        nothing leave the filter as it was and say so.
        """
        working = self.context.working(request)
        filtered = self.context.filtered(request, working)
        base = f"/returns/{working.opened.return_id}"
        path = base + _view_suffix(request.query_params.get("view", ""))
        words = request.query_params.get("q", "").strip()
        best = filtered.findings.suggest(words, filtered.every).first if words else None
        if best is None:
            if words:
                self.context.flash(
                    working.opened.return_id, f"No rule or cell with a break matches “{words}”."
                )
            return RedirectResponse(link(path, **filtered.selection.params), status_code=303)
        return RedirectResponse(link(path, **best.selection.params), status_code=303)

    def suggestions(self, request: Request) -> Response:
        """The rules and cells that match the words typed into the filter box, as JSON."""
        working = self.context.working(request)
        filtered = self.context.filtered(request, working)
        path = f"/returns/{working.opened.return_id}" + _view_suffix(
            request.query_params.get("view", "")
        )
        found = filtered.findings.suggest(request.query_params.get("q", ""), filtered.every)
        listed = {
            name: [
                {
                    "title": item.title,
                    "detail": item.detail,
                    "count": item.count,
                    "kind": item.kind,
                    "href": link(path, **item.selection.params),
                }
                for item in items
            ]
            for name, items in (("Rules", found.rules), ("Cells", found.cells))
        }
        return JSONResponse(listed, headers={"Cache-Control": "no-store"})

    def return_map(self, request: Request) -> Response:
        """Every sheet of the return drawn to its shape, with the breaks on it."""
        working = self.context.working(request)
        filtered = self.context.filtered(request, working)
        at = request.query_params.get("at", "")
        # A filter picks its breaks out; so does one break, or one entry, named in the address.
        lit = filtered.shown.named(at) if at else ()
        if not lit and filtered.selection.narrowed:
            lit = filtered.shown.breaks
        drawn = return_map(filtered.findings, filtered.shown, lit or None)
        return self.context.render(
            request,
            "map.html",
            working=working,
            filtered=filtered,
            section="map",
            title=_map_title(filtered, at),
            map=drawn,
            lines=[(line.start, line.end, line.kind) for line in drawn.lines],
            panel=filtered.findings.panel(filtered.shown, at),
            at=at,
            flash=self.context.take_flash(working.opened.return_id),
        )

    def rules(self, request: Request) -> Response:
        """The rules, filtered as the address says, with one picked in full."""
        working = self.context.working(request)
        query = request.query_params
        legacy = any(key in query for key in REVIEW_KEYS)
        try:
            review = read_review(query) if legacy else review_of(request)
        except ValueError as exc:
            return self.context.render(
                request,
                "error.html",
                working=working,
                status_code=400,
                title="Invalid review filter",
                message=str(exc),
            )
        view = rules_page(
            working.current,
            status=query.get("status", STATUS_FAIL),
            severity=query.get("severity", ""),
            query=query.get("q", ""),
            template=query.get("template", ""),
            review=review,
            rule_id=query.get("rule", ""),
            page=page_number(query.get("page")),
            occurrence=page_number(query.get("occurrence")),
        )
        detail = working.opened.detail
        dimensions = detail.dimensions if detail else ()
        by = query.get("by", "")
        dimension = by if by in dimensions else ""
        rule = view.selected
        selected = (rule,) if rule and rule.failures else ()
        failure = (
            rule.failures[view.occurrence - view.failure_offset - 1]
            if rule and rule.failures
            else None
        )
        attribution = (
            self._rule_attribution(working, dimension, (rule.row.rule_id,), review)
            if rule and failure
            else None
        )
        response = self.context.render(
            request,
            "rules.html",
            working=working,
            section="rules",
            view=view,
            review=review,
            dimension=dimension,
            dimensions=dimensions,
            attribution=attribution,
            traces=matched_traces(selected, attribution, offset=view.failure_offset),
            rule=rule,
            failure=failure,
            cells=evidence_cells(working.current, failure.addresses) if failure else (),
        )
        if legacy:
            save_review(request, response, working.opened.return_id, review)
        return response

    def export_failures(self, request: Request) -> Response:
        """Preview or download every visible occurrence from the working return."""
        working = self.context.working(request)
        current = working.current
        params = request.query_params
        try:
            review = (
                read_review(params)
                if any(key in params for key in REVIEW_KEYS)
                else review_of(request)
            )
        except ValueError as exc:
            return self.context.render(
                request,
                "error.html",
                working=working,
                status_code=400,
                title="Invalid review filter",
                message=str(exc),
            )
        severity = "" if review.errors_only else params.get("severity", "")
        template, query = params.get("template", ""), params.get("q", "")
        dimension, download = params.get("by", ""), params.get("download", "")
        detail = working.opened.detail
        dimensions = detail.dimensions if detail else ()
        if download not in ("", "md", "xlsx") or (dimension and dimension not in dimensions):
            return self.context.render(
                request,
                "error.html",
                working=working,
                status_code=400,
                title="Invalid export option",
                message="Choose an available format and reporting column.",
            )
        rules = failed_rule_details(
            current, severity=severity, template=template, query=query, review=review
        )
        header = current.ret.header
        summary = {
            "Return": current.name,
            "Entity": header.entity_identifier,
            "Reference date": str(header.reference_date),
            "Module": header.module,
            "Taxonomy release": current.release.version,
            "Figures": "With drafted overrides" if working.adjusted else "As opened",
            "Status": "Failed",
            "Severity": "ERROR" if review.errors_only else severity or "All",
            "Template": template or "All",
            "Search": query or "All",
            "Warning threshold (money)": f"{review.money} {header.currency}"
            if review.money is not None
            else "None",
            "Warning threshold (bp)": str(review.basis_points)
            if review.basis_points is not None
            else "None",
            "Hide zero-only null checks": "Yes" if review.hide_zero_null else "No",
            "Reporting-unit breakdown": dimension or "Omitted",
        }
        # A preview traces only its sample rule. Downloads use every matching rule.
        ids = tuple(rule.row.rule_id for rule in (rules if download else rules[:1]))
        attribution = self._rule_attribution(working, dimension, ids, review)
        report = FailureReport(summary, rules, dimension, attribution)
        if not download:
            first = rules[0] if rules else None
            trace = (
                matched_traces(rules[:1], attribution).get((first.row.rule_id, 1))
                if first
                else None
            )
            return self.context.render(
                request,
                "rule_export.html",
                section="rules",
                working=working,
                review=review,
                report=report,
                dimensions=dimensions,
                sample=first,
                trace=trace,
                severity=severity,
                template=template,
                query=query,
            )
        if download == "md":
            body, media = markdown(report).encode(), "text/markdown"
        else:
            try:
                body = workbook(report)
            except ValueError as exc:
                return self.context.render(
                    request,
                    "error.html",
                    working=working,
                    status_code=400,
                    title="Workbook could not be exported",
                    message=str(exc),
                )
            media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"failed-rules-{header.reference_date}.{download}"
        return Response(
            body,
            media_type=media,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    async def set_review(self, request: Request) -> Response:
        """Save the browser's review settings and return to the same tab and selection."""
        opened = self.context.opened(request)
        form = await request.form()
        try:
            review = (
                SHOW_ALL
                if form.get("reset") == "1"
                else ReviewFilter.from_text(
                    str(form.get("money", "")),
                    str(form.get("bps", "")),
                    form.get("hide_zero") == "1",
                    errors_only=form.get("errors_only") == "1",
                )
            )
        except ValueError as exc:
            return self.context.render(
                request,
                "error.html",
                working=self.context.workspace.working(opened),
                status_code=400,
                title="Invalid review filter",
                message=str(exc),
            )
        suffix = next((s.suffix for s in SECTIONS if s.key == form.get("section")), "/rules")
        query = review_query(str(form.get("query", "")))
        destination = f"/returns/{opened.return_id}{suffix}"
        response = RedirectResponse(
            f"{destination}?{query}" if query else destination, status_code=303
        )
        save_review(request, response, opened.return_id, review)
        return response

    def evidence(self, request: Request) -> Response:
        """The evidence behind the verdict the pages show, as the file ``--evidence`` writes.

        That is the return with its drafted overrides applied, as every page of
        it is drawn — so the evidence answers for what a build would file now.
        Collected the first time it is asked for, at the accuracy the Fix page's
        verdict was reached at, and written inside the session's workspace once
        per validation (``Workspace.evidence``): a later download, or one asked
        for while it is collected, is handed the same file.
        """
        current = self.context.working(request).current
        written = self.context.workspace.evidence(current)
        name = f"{current.path.stem}.evidence.jsonl"
        return FileResponse(written, filename=name, media_type="application/x-ndjson")

    def templates(self, request: Request) -> Response:
        """One table of the return on its grid, with the cells its breaks read marked."""
        working = self.context.working(request)
        filtered = self.context.filtered(request, working)
        query = request.query_params
        review = review_of(request)
        # A filter by cell opens the sheet the cell is on, unless another is asked for.
        address = (
            {name: query.get(name, "") for name in ("table", "sheet", "key", "row", "col")}
            if query.get("table") or filtered.selection.cell is None
            else place(filtered.selection.cell)
        )
        grid = template_grid(
            working,
            filtered.shown,
            review=review,
            table=address["table"],
            sheet=address["sheet"],
            key=address["key"],
            row=address["row"],
            column=address["col"],
            row_query=query.get("row_q", ""),
            flagged_only=query.get("flagged") == "1",
            whole=query.get("all") == "1",
        )
        side = query.get("side", "")
        if side not in SIDES:
            picked = bool(address["row"] or address["col"] or query.get("row_q"))
            side = _first_side(grid, filtered.selection, picked=picked)
        on_sheet = (
            filtered.shown.on_sheet((grid.table, grid.page.sheet, grid.page.open_key))
            if grid
            else filtered.shown
        )
        at = query.get("at", "")
        # The sheet's own figure to correct comes before the ones its breaks lead to.
        own = next((g.key for g in on_sheet.groups if grid and grid.holds(g.figure_cells)), "")
        panel: tuple[PanelGroup, ...] = ()
        if side != SIDE_CELL:
            listed = on_sheet if side == SIDE_SHEET else filtered.shown
            panel = filtered.findings.panel(listed, at or own)
        by, breakdown, breakdown_failed = "", None, False
        detail = working.opened.detail
        if detail and detail.dimensions:
            by = pick_dimension(detail, query.get("by", ""))
        if side == SIDE_CELL:
            try:
                breakdown = self._cell_breakdown(working, grid, by, review)
            except Exception:  # Keep the validated grid available if the unit calculation fails.
                logger.exception("cell breakdown failed for %s by %s", working.opened.return_id, by)
                breakdown_failed = True
        return self.context.render(
            request,
            "templates.html",
            working=working,
            filtered=filtered,
            section="templates",
            grid=grid,
            side=side,
            on_sheet=len(on_sheet.breaks),
            panel=panel,
            at=at,
            by=by,
            breakdown=breakdown,
            breakdown_failed=breakdown_failed,
            flash=self.context.take_flash(working.opened.return_id),
        )

    async def theme(self, request: Request) -> Response:
        """Switch between the dark and the light look, and go back where the person was."""
        form = await request.form()
        chosen = str(form.get("theme") or "")
        target = str(form.get("next") or "/")
        if not target.startswith("/") or target.startswith("//"):
            target = "/"
        response = RedirectResponse(target, status_code=303)
        if chosen in THEMES:
            response.set_cookie(
                THEME_COOKIE,
                chosen,
                max_age=365 * 24 * 3600,
                httponly=True,
                secure=served_securely(request),
                samesite="strict",
            )
        return response

    # -- helpers ----------------------------------------------------------------

    def _rule_attribution(
        self, working: WorkingReturn, dimension: str, ids: tuple[str, ...], review: ReviewFilter
    ) -> Attribution | None:
        if not dimension or not ids:
            return None
        try:
            result = self.context.workspace.attribution(working, dimension, rule_ids=ids)
            return result.reviewed(working.current.validation, review)
        except Exception:
            logger.exception(
                "Rule breakdown failed for %s by %s", working.opened.return_id, dimension
            )
            return None

    def _cell_breakdown(
        self,
        working: WorkingReturn,
        grid: TemplateGrid | None,
        dimension: str,
        review: ReviewFilter,
    ) -> CellBreakdown | None:
        """The picked cell split by ``dimension``, with its broken rules member by member.

        Shares indexed inputs and finished rules with other cells and Investigate.
        """
        if grid is None or grid.cell is None or not dimension:
            return None
        cell = (grid.table, grid.page.sheet, grid.page.open_key, grid.cell.row, grid.cell.column)
        rule_ids = tuple(mark.rule_id for mark in grid.cell.marks)
        attribution = None
        if rule_ids:
            attribution = self.context.workspace.attribution(working, dimension, rule_ids=rule_ids)
            attribution = attribution.reviewed(working.current.validation, review)
        return cell_breakdown(working, cell, dimension, rule_ids, attribution)

    def _home(
        self,
        request: Request,
        *,
        error: str | None = None,
        values: dict[str, str] | None = None,
        status_code: int = 200,
    ) -> Response:
        shipped = shipped_releases()
        modules = sorted({info.module for version in shipped for info in release_packs(version)})
        workspace = self.context.workspace
        response = self.context.render(
            request,
            "open.html",
            mcp_token=self.context.mcp_token,
            status_code=status_code,
            listed=[workspace.working(opened) for opened in workspace.returns()],
            error=error,
            values=values or {},
            modules=modules,
            releases=shipped,
        )
        if self.context.mcp_token is not None:
            response.headers["Cache-Control"] = "no-store"
        return response


# =============================================================================
# Private helpers
# =============================================================================


def _map_title(filtered: FilteredBreaks, at: str) -> str:
    """What the map picks out: an entry, a rule, a cell, or nothing in particular."""
    group = filtered.shown.group(at)
    if group is not None:
        return filtered.findings.entry(group).title
    named = filtered.shown.named(at)
    if named:
        return filtered.findings.rule_name(named[0].rule_id)
    return filtered.label or "Every sheet of the return"


def _first_side(grid: TemplateGrid | None, selection: Selection, *, picked: bool) -> str:
    """The side panel a sheet opens with, where the address does not say."""
    # A sheet with breaks lists them, and a filter that finds none here says so.
    listed = selection.active or bool(grid and grid.page.breaks)
    return SIDE_SHEET if listed and not picked else SIDE_CELL


def _view_suffix(key: str) -> str:
    """The address of the view a filter form was sent from; the Fix page's for any other."""
    return next((item.suffix for item in SECTIONS if item.key == key and item.filtered), "")
