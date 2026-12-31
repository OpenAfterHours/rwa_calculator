"""
RWA Calculator — server-rendered read-only UI (``rwa-calc ui``, or ``rwa-ui``).

Pipeline position:
    browser -> FastAPI (this app) -> CreditRiskCalc / ui.views -> Jinja + SVG

Key responsibilities:
- Serve the polished read-only surface (landing, calculator, results explorer,
  CRR vs Basel 3.1 comparison), styled with the shared --oah-* tokens so it
  matches the Zensical docs site.
- Mount the REST API (``rwa_calc.api.rest``) in the same process — the
  library-first contract the UI itself consumes.

Runs locally; packaged via moonlit (entry point ``rwa_calc.ui.app.main:main``).
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib.util
import json
import logging
import math
import os
import posixpath
import uuid
import webbrowser
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal
from urllib.parse import unquote, urlencode, urlsplit

import polars as pl
import uvicorn
from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from rwa_calc.api import run_index
from rwa_calc.api.reconciliation import loads_reconciliation_config
from rwa_calc.api.rest import (
    ReconWorkspace,
    filing_status,
    get_recon_workspace,
    get_reconciliation,
    get_run,
    get_template_bundles,
    read_reporting_entities,
    register_recon_workspace,
    register_reconciliation_with_id,
    register_run_with_id,
)
from rwa_calc.api.rest import router as api_router
from rwa_calc.api.service import CreditRiskCalc, get_supported_frameworks
from rwa_calc.api.validation import validate_data_path, validate_output_path
from rwa_calc.domain.enums import ReportingBasis
from rwa_calc.reporting import catalog
from rwa_calc.reporting import lineage as reporting_lineage
from rwa_calc.ui.app.calculator_state import (
    CalculatorFormState,
    load_calculator_state,
    save_calculator_state,
)
from rwa_calc.ui.app.output_writer import export_stamp, write_selected_formats
from rwa_calc.ui.app.progress import (
    EXPORT_STAGE_NAME,
    EXPORT_STAGE_SEQUENCE,
    RECON_STAGE_NAME,
    RECON_STAGE_SEQUENCE,
    STAGE_INDEX,
    STAGE_SEQUENCE,
    Job,
    attach_progress_handler,
    create_job,
    get_job,
    submit_job,
)
from rwa_calc.ui.app.recon_signoff import (
    clear_all_decisions,
    clear_decision,
    load_decisions,
    upsert_decision,
    workspace_id,
)
from rwa_calc.ui.app.recon_state import (
    STATE_DIR_ENV_VAR,
    ReconciliationFormState,
    clear_last_run,
    load_last_run,
    save_last_run,
)
from rwa_calc.ui.views import charts, method_split
from rwa_calc.ui.views import comparison as comparison_view
from rwa_calc.ui.views import filing as filing_view
from rwa_calc.ui.views import hierarchy as hierarchy_view
from rwa_calc.ui.views import lineage as lineage_view
from rwa_calc.ui.views import reconciliation as reconciliation_view
from rwa_calc.ui.views import report_templates as report_templates_view
from rwa_calc.ui.views import return_recon as return_recon_view

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Mapping, Sequence

    from rwa_calc.api.models import CalculationResponse, ReconciliationResponse
    from rwa_calc.api.reconciliation import ReconciliationSettings
    from rwa_calc.contracts.bundles import ComparisonBundle
    from rwa_calc.ui.app.output_writer import OutputWriteResult
    from rwa_calc.ui.app.recon_signoff import Decision

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths and constants
# ---------------------------------------------------------------------------
_APP_DIR = Path(__file__).parent
_STATIC_DIR = _APP_DIR / "static"
_TEMPLATES_DIR = _APP_DIR / "templates"

_DEFAULT_HOST = "127.0.0.1"
_DEFAULT_PORT = 8000

# Hosts the loopback server answers to — the TrustedHost allowlist and the
# same-origin allowlist for state-changing routes. The server is loopback-only
# and single-user, so a user-supplied output folder becoming a real filesystem
# write target is acceptable; these two guards stop a rebound DNS name or a
# cross-origin page from driving that write without the user's knowledge.
_ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

# Cadence at which the SSE stream re-reads job state (in-memory; cheap).
_SSE_POLL_SECONDS = 0.15

# Tombstone for a stale Marimo service worker. The previous Marimo-based UI ran
# on this same port and registered a worker at ``./public-files-sw.js`` relative
# to whichever page was open; those registrations outlive the app, so the
# browser re-fetches the script on every in-scope navigation (404 noise) and
# keeps the dead worker installed. Serving this self-unregistering worker lets
# the browser's update check replace it with one that simply unregisters itself.
# We deliberately do NOT reload any tab: forcing a reload would also reload
# unrelated in-scope tabs (e.g. an old ``/results/<id>`` page from a previous
# server run, whose in-memory result is gone) and they would then 404. The
# registration finishes uninstalling when its controlled pages next navigate or
# close; until then this worker has no fetch handler, so it intercepts nothing.
# A no-op for browsers that never had the old worker.
_TOMBSTONE_SERVICE_WORKER = """\
self.addEventListener('install', function () {
  self.skipWaiting();
});
self.addEventListener('activate', function (event) {
  event.waitUntil(self.registration.unregister().catch(function () {}));
});
"""

# User-facing loopback URL. The literal "localhost" host keeps this a recognised
# loopback address (no TLS applies to a local dev server); binding still uses the
# 127.0.0.1 literal above.
_LOCAL_URL = f"http://localhost:{_DEFAULT_PORT}"

# Form-field Literal types as module-level aliases. Referenced by name in the
# route signatures so the values FastAPI validates against survive ruff's
# annotation rewriting under `from __future__ import annotations`.
FrameworkArg = Literal["CRR", "BASEL_3_1"]
PermissionArg = Literal["standardised", "irb"]
FormatArg = Literal["parquet", "csv"]

# Readable subset of the wide results frame for the on-screen table.
_RESULT_TABLE_COLS = [
    "exposure_reference",
    "exposure_class",
    "approach_applied",
    "ead_final",
    "risk_weight",
    "rwa_final",
]

# Output formats the UI can write/download, in canonical order. parquet/csv are
# dependency-free; excel/corep/pillar3 need xlsxwriter (see _xlsxwriter_available).
EXPORT_FORMATS = ("parquet", "csv", "excel", "corep", "pillar3")
_DEFAULT_OUTPUT_FORMATS = ("parquet", "csv")

# Rendered by the GET results page and both branches of the save route.
_RESULTS_TEMPLATE = "results.html"

# Shown when a reconciliation id is unknown (expired from the in-memory registry
# or never existed) — reused by the report, explorer and single-loan routes.
_RECON_NOT_FOUND_MESSAGE = "That reconciliation has expired or does not exist."

# Shown on the loan forensic when the return-template comparison could be built
# in principle but raised. Says which panel is missing and which are not, so a
# degraded panel is never read as a degraded forensic.
_PLACEMENT_BUILD_FAILED = (
    "The return-template comparison could not be generated for this "
    "reconciliation, so where this exposure landed on the firm's side cannot be "
    "shown. The driver chain and sign-off below are unaffected."
)

# Shown when the comparison COULD be built but has not been. Deliberately an
# offer rather than a wait: generating both sides costs ~1s at 10k exposures and
# ~5s at 100k, growing linearly, against a 20ms page. See ``_loan_placement``.
_PLACEMENT_NOT_BUILT = (
    "The return-template comparison for this reconciliation has not been "
    "generated yet, so where this exposure landed cannot be shown. Open the "
    "return-template comparison below — it generates both sides once, and this "
    "panel fills in when you come back."
)

templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

# Calc-time write outcomes keyed by run_id (== job_id), surfaced on the results
# page. Mirrors the in-memory _RUNS registry: process-local, cleared on restart.
_EXPORT_OUTCOMES: dict[str, OutputWriteResult] = {}


# =============================================================================
# App factory
# =============================================================================


def create_app() -> FastAPI:
    """Build the read-only UI app with the REST API mounted alongside."""
    app = FastAPI(title="RWA Calculator")
    # DNS-rebinding defence: only answer to the loopback host names. The bind
    # stays on 127.0.0.1 (see main); the middleware strips the port before
    # matching, so "localhost:8000" / "127.0.0.1:8000" both pass.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=_ALLOWED_HOSTS)
    attach_progress_handler()
    # Reload the persisted calculation run index (reuse offers survive a
    # restart) and re-register the reloaded runs so their /results/{run_id}
    # pages resolve again too.
    run_index.configure_persistence(_state_home())
    for entry in run_index.entries():
        register_run_with_id(entry.run_id, entry.response)
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")
    app.include_router(api_router)
    _register_pages(app)
    return app


def main() -> None:
    """Start the RWA Calculator UI server (``rwa-calc ui``, or the ``rwa-ui`` script)."""
    from rwa_calc.observability import configure_logging

    configure_logging("INFO", "text")
    app = create_app()
    logger.info("RWA Calculator UI: %s", _LOCAL_URL)
    try:
        webbrowser.open(_LOCAL_URL)
    except Exception:  # pragma: no cover - browser launch is best-effort
        logger.debug("could not open browser automatically", exc_info=True)
    uvicorn.run(app, host=_DEFAULT_HOST, port=_DEFAULT_PORT)


def require_same_origin(request: Request) -> None:
    """Reject cross-site state-changing requests (CSRF / DNS-rebinding belt).

    A browser always attaches ``Sec-Fetch-Site`` (and ``Origin``) to a
    cross-origin form POST, so a page on another origin cannot silently drive a
    disk-writing route here. Local non-browser clients send neither header and
    are allowed — they already run as the user. Pairs with the
    ``TrustedHostMiddleware`` on ``create_app`` (which blocks DNS-rebinding for
    every route); this dependency guards the routes that write to disk.
    """
    site = request.headers.get("sec-fetch-site")
    if site is not None and site not in ("same-origin", "none"):
        raise HTTPException(status_code=400, detail="cross-site request rejected")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).hostname not in _ALLOWED_HOSTS:
        raise HTTPException(status_code=400, detail="cross-origin request rejected")


# =============================================================================
# Page routes
# =============================================================================


def _register_pages(app: FastAPI) -> None:
    """Attach the HTML page routes to *app*."""

    # Service-worker tombstones are registered FIRST so they win over the
    # "/results/{run_id}", "/calculating/{job_id}", … parameter routes. The old
    # Marimo UI registered "./public-files-sw.js" *relative to whichever page
    # was open*, so stale registrations can sit at the root scope AND under
    # nested scopes (/results/, /calculator/, …). Serving the self-unregistering
    # worker (see _TOMBSTONE_SERVICE_WORKER) at every such path lets each scope's
    # update check clean itself up instead of 404ing forever.
    @app.get("/public-files-sw.js", include_in_schema=False)
    def public_files_service_worker() -> Response:
        return _sw_tombstone_response()

    @app.get("/{sw_scope:path}/public-files-sw.js", include_in_schema=False)
    def scoped_public_files_service_worker(sw_scope: str) -> Response:
        del sw_scope  # the path only distinguishes the dead worker's scope
        return _sw_tombstone_response()

    @app.get("/", response_class=HTMLResponse)
    def landing(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request=request, name="landing.html", context=_nav())

    @app.get("/calculator", response_class=HTMLResponse)
    def calculator(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="calculator.html",
            context=_nav(_calculator_context()),
        )

    @app.get("/hierarchy", response_class=HTMLResponse)
    def hierarchy(request: Request, data_path: str | None = None) -> HTMLResponse:
        """Render the reporting-entity hierarchy for a data directory.

        ``data_path`` is optional: omitting it shows a prompt (no registry read);
        a bad path or an unreadable registry re-renders with a friendly callout,
        never a 500 (see ``_hierarchy_context``).
        """
        return templates.TemplateResponse(
            request=request,
            name="hierarchy.html",
            context=_nav(_hierarchy_context(data_path)),
        )

    @app.post(
        "/calculate",
        response_class=HTMLResponse,
        dependencies=[Depends(require_same_origin)],
    )
    def run_calculation(  # noqa: PLR0913 - the optional reporting-scope form fields
        request: Request,
        data_path: Annotated[str, Form()],
        reporting_date: Annotated[str, Form()],
        framework: Annotated[FrameworkArg, Form()] = "CRR",
        permission_mode: Annotated[PermissionArg, Form()] = "standardised",
        data_format: Annotated[FormatArg, Form()] = "parquet",
        output_folder: Annotated[str, Form()] = "",
        output_formats: Annotated[list[str] | None, Form()] = None,
        reporting_entity: Annotated[str, Form()] = "",
        reporting_basis: Annotated[str, Form()] = "",
    ) -> Response:
        formats = _clean_formats(output_formats)

        def _form_error(message: str) -> Response:
            # Re-render the form non-destructively: every field (incl. selects and
            # the typed output folder/formats + reporting scope) is echoed back.
            return templates.TemplateResponse(
                request=request,
                name="calculator.html",
                context=_nav(
                    _calculator_context(
                        default_path=data_path,
                        default_date=reporting_date,
                        selected_framework=framework,
                        selected_permission=permission_mode,
                        selected_format=data_format,
                        default_output_folder=output_folder,
                        selected_output_formats=formats,
                        reporting_entity=reporting_entity,
                        reporting_basis=reporting_basis,
                        error=message,
                    )
                ),
                status_code=400,
            )

        # Resolve the optional reporting scope first: an entity without a basis
        # (or a bad basis) is a friendly form error, never the config ValueError
        # surfacing as a 500.
        entity, basis, scope_error = _parse_scope(reporting_entity, reporting_basis)
        if scope_error is not None:
            return _form_error(scope_error)

        validation = validate_data_path(data_path=data_path, data_format=data_format)
        if not validation.valid:
            missing = ", ".join(str(f) for f in validation.files_missing[:5])
            return _form_error(f"Data path invalid. Missing: {missing or 'see logs'}")

        if output_folder.strip():
            out_validation = validate_output_path(output_folder)
            if not out_validation.valid:
                return _form_error(out_validation.errors[0].message)

        # Run off the request thread so the browser gets a live, stage-by-stage
        # stepper instead of a frozen tab. The job_id doubles as the eventual
        # results id (see _calculation_worker -> register_run_with_id). A run with
        # an output folder + formats writes exports after calculate(), so the
        # stepper shows the trailing "Create exports" step.
        job = create_job(writes_exports=bool(output_folder.strip() and formats))
        submit_job(
            job,
            _calculation_worker(
                data_path=data_path,
                framework=framework,
                reporting_date=date.fromisoformat(reporting_date),
                permission_mode=permission_mode,
                data_format=data_format,
                output_folder=output_folder,
                output_formats=formats,
                reporting_entity=entity,
                reporting_basis=basis,
            ),
        )
        return RedirectResponse(url=f"/calculating/{job.job_id}", status_code=303)

    @app.get("/calculating/{job_id}", response_class=HTMLResponse)
    def calculating(request: Request, job_id: str) -> HTMLResponse:
        job = get_job(job_id)
        if job is None:
            return _not_found(request, "That calculation has expired or does not exist.")
        # Show the trailing "Create exports" step only when this run writes exports,
        # so the spinner has a labelled step to park on while the files write.
        stages = EXPORT_STAGE_SEQUENCE if job.writes_exports else STAGE_SEQUENCE
        return templates.TemplateResponse(
            request=request,
            name="calculating.html",
            context=_nav({"job_id": job_id, "stages": stages}),
        )

    @app.get("/jobs/{job_id}")
    def job_status(job_id: str) -> JSONResponse:
        job = get_job(job_id)
        if job is None:
            return JSONResponse({"detail": f"unknown job_id: {job_id}"}, status_code=404)
        snap = job.snapshot()
        return JSONResponse(
            {
                "job_id": job_id,
                "status": snap.status,
                "success": snap.success,
                "error": snap.error,
                "completed": list(snap.completed),
                "total_stages": len(STAGE_SEQUENCE),
            }
        )

    @app.get("/jobs/{job_id}/events")
    async def job_events(request: Request, job_id: str) -> Response:
        job = get_job(job_id)
        if job is None:
            return Response(status_code=404)
        return StreamingResponse(
            _stage_event_stream(request, job),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/results/{run_id}", response_class=HTMLResponse)
    def results(request: Request, run_id: str) -> HTMLResponse:
        response = get_run(run_id)
        if response is None:
            return _not_found(request, "That result has expired or does not exist.")
        return templates.TemplateResponse(
            request=request,
            name=_RESULTS_TEMPLATE,
            context=_nav(
                _results_context(run_id, response, save_outcome=_EXPORT_OUTCOMES.get(run_id))
            ),
        )

    @app.get("/results/{run_id}/templates", response_class=HTMLResponse)
    def report_templates(
        request: Request,
        run_id: str,
        template: str | None = None,
        sheet: str | None = None,
        prior_run_id: str | None = None,
    ) -> HTMLResponse:
        """Render one COREP / Pillar III template sheet for a completed run.

        The bundles are generated once per (run, prior_run) pair and cached
        (``get_template_bundles``), so switching template or sheet is a
        re-render, not a re-generation. ``prior_run_id`` — an already-
        registered run to use as the comparative prior period for CR8's RWEA
        flow rows — is explicit only; an unknown or incompatible prior run
        raises the same 404/422 ``get_template_bundles`` raises for the REST
        export endpoint (see ``_require_prior_run``), never a silent guess.
        """
        response = get_run(run_id)
        bundles = get_template_bundles(run_id, prior_run_id=prior_run_id)
        if response is None or bundles is None:
            return _not_found(request, "That result has expired or does not exist.")
        page = report_templates_view.template_page(
            bundles.corep,
            bundles.pillar3,
            run_id=run_id,
            framework=response.framework,
            template_id=template or None,
            sheet=sheet or None,
        )
        return templates.TemplateResponse(
            request=request,
            name="report_templates.html",
            context=_nav({"page": page}),
        )

    @app.get("/results/{run_id}/filing", response_class=HTMLResponse)
    def filing(
        request: Request,
        run_id: str,
        entity_identifier: str | None = None,
        prior_run_id: str | None = None,
        consolidation_basis: str | None = None,
        entity_scheme: str | None = None,
    ) -> HTMLResponse:
        """Show whether a completed run can be filed as the PRA's XBRL return.

        Asks ``/api/filing/status`` twice for the identifier entered: as it
        stands, for the verdict, and with every override, to learn whether a
        file for review can be written at all and to show the validation
        findings even where unplaced figures stop the return being validated.
        Before an identifier is entered only the form is shown. A CRR run with
        no consolidation basis of its own is offered the bases to choose from,
        because the basis chooses its module (COREP_OF_IND or COREP_OF_CON). A
        run there is no such return for (a CRR run with no basis, or no
        packaged taxonomy) is the same page with the reason, not an error page.
        The identifier is an LEI unless ``entity_scheme`` says it is an FRN; a
        scheme the form does not offer is refused there too, before a return
        is generated for it.
        """
        response = get_run(run_id)
        if response is None:
            return _not_found(request, "That result has expired or does not exist.")
        identifier = (entity_identifier or "").strip()
        bases = (
            tuple(basis.value for basis in ReportingBasis)
            if response.framework == "CRR" and response.reporting_basis is None
            else ()
        )
        chosen = (consolidation_basis or "").strip() if bases else ""
        scheme = (entity_scheme or "").strip()
        status = review = None
        problem = filing_view.scheme_problem(scheme)
        basis = None
        if chosen and not problem:
            try:
                basis = ReportingBasis(chosen)
            except ValueError:
                problem = f"Unknown consolidation basis {chosen!r}."
        if identifier and not problem:
            try:
                status = filing_status(
                    run_id,
                    identifier,
                    prior_run_id=prior_run_id,
                    consolidation_basis=basis,
                    entity_scheme=scheme or None,
                )
                review = filing_status(
                    run_id,
                    identifier,
                    prior_run_id=prior_run_id,
                    allow_incomplete=True,
                    allow_rule_breaks=True,
                    consolidation_basis=basis,
                    entity_scheme=scheme or None,
                )
            except HTTPException as exc:
                status = review = None
                problem = str(exc.detail)
        page = filing_view.filing_page(
            run_id,
            response.framework,
            entity_identifier=identifier,
            entity_scheme=scheme,
            consolidation_basis=chosen,
            bases=bases,
            status=status,
            review=review,
            problem=problem,
        )
        return templates.TemplateResponse(
            request=request, name="filing.html", context=_nav({"page": page})
        )

    @app.get("/results/{run_id}/lineage", response_class=HTMLResponse)
    def cell_lineage(  # noqa: PLR0913 - the cell key addresses one reported figure
        request: Request,
        run_id: str,
        template: str,
        row: str,
        col: str,
        sheet: str | None = None,
    ) -> HTMLResponse:
        """Explain one clicked template cell: its meaning, and the legs behind it."""
        response = get_run(run_id)
        bundles = get_template_bundles(run_id)
        if response is None or bundles is None:
            return _not_found(request, "That result has expired or does not exist.")
        if not reporting_lineage.is_instrumented(template, response.framework):
            return _not_found(request, "That template is not instrumented for lineage.")
        summed = reporting_lineage.summed_sheet_reason(template, sheet or None)
        if summed is not None:
            return _not_found(request, summed)

        resolver = reporting_lineage.sheet_lineage(
            response, template, sheet or None, corep_bundle=bundles.corep
        )
        view = catalog.template_sheet(bundles.corep, bundles.pillar3, template, sheet or None)
        query = resolver.query(row, col) if resolver is not None else None
        if query is not None and query.derives_from_prior_period:
            # The report may show a comparative-period figure here, but this
            # drill-down runs on the current-period ledger only — decline with a
            # distinct reason rather than a null that contradicts the screen.
            return _not_found(
                request,
                "That cell derives from the prior period; the drill-down covers "
                "the current-period ledger only.",
            )
        if query is not None and query.reads_unavailable_side_value:
            # An out-of-frame SideContext (OV1 row 27's OF-ADJ): the template is
            # rendered WITH the run's output-floor summary, but this drill-down
            # carries no side input — decline rather than show a null the screen
            # contradicts.
            return _not_found(
                request,
                "That cell reads an out-of-frame side value the drill-down does not carry.",
            )
        result = resolver.cell(row, col, run_id=run_id, limit=200) if resolver is not None else None
        if result is None or view is None:
            return _not_found(request, "That cell has no lineage.")

        col_name = next((c.name for c in view.columns if c.ref == col), col)
        back = f"/results/{run_id}/templates?template={template}&sheet={sheet or ''}"
        panel = lineage_view.lineage_panel(
            result,
            run_id=run_id,
            template_title=view.info.title,
            col_name=col_name,
            back_url=back,
        )
        return templates.TemplateResponse(
            request=request,
            name="cell_lineage.html",
            context=_nav({"panel": panel}),
        )

    @app.post(
        "/results/{run_id}/save",
        response_class=HTMLResponse,
        dependencies=[Depends(require_same_origin)],
    )
    def save_results(
        request: Request,
        run_id: str,
        output_folder: Annotated[str, Form()],
        output_formats: Annotated[list[str] | None, Form()] = None,
    ) -> Response:
        # Re-export an already-computed run to a chosen folder without recomputing.
        # The subfolder is stamped from ``export_stamp``, never from the URL text.
        response = get_run(run_id)
        stamp = export_stamp(run_id)
        if response is None or stamp is None:
            return _not_found(
                request,
                "That result has expired or does not exist — re-run the calculation.",
            )
        formats = _clean_formats(output_formats)
        validation = validate_output_path(output_folder)
        if not validation.valid or not formats:
            message = (
                validation.errors[0].message
                if not validation.valid
                else "Choose at least one output format."
            )
            return templates.TemplateResponse(
                request=request,
                name=_RESULTS_TEMPLATE,
                context=_nav(
                    _results_context(
                        run_id,
                        response,
                        save_error=message,
                        default_output_folder=output_folder,
                        selected_output_formats=formats,
                    )
                ),
                status_code=400,
            )
        outcome = write_selected_formats(
            response, Path(validation.data_path), formats, run_id=stamp
        )
        return templates.TemplateResponse(
            request=request,
            name=_RESULTS_TEMPLATE,
            context=_nav(
                _results_context(
                    run_id,
                    response,
                    save_outcome=outcome,
                    default_output_folder=str(validation.data_path),
                    selected_output_formats=formats,
                )
            ),
        )

    @app.get("/comparison", response_class=HTMLResponse)
    def comparison_form(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="comparison.html",
            context=_nav(
                {
                    "default_path": _default_data_path(),
                    "default_date": "2027-06-30",
                    "reporting_entity": "",
                    "reporting_basis": "",
                    "error": None,
                    "result": None,
                }
            ),
        )

    @app.post("/comparison", response_class=HTMLResponse)
    def run_comparison(
        request: Request,
        data_path: Annotated[str, Form()],
        reporting_date: Annotated[str, Form()],
        permission_mode: Annotated[PermissionArg, Form()] = "standardised",
        data_format: Annotated[FormatArg, Form()] = "parquet",
        reporting_entity: Annotated[str, Form()] = "",
        reporting_basis: Annotated[str, Form()] = "",
    ) -> HTMLResponse:
        # One reporting scope applies to BOTH regime runs. An entity without a
        # basis (or a bad basis) is a friendly form error, not a 500.
        entity, basis, scope_error = _parse_scope(reporting_entity, reporting_basis)
        if scope_error is not None:
            result, error = None, scope_error
        else:
            try:
                result = _compute_comparison(
                    data_path,
                    date.fromisoformat(reporting_date),
                    permission_mode,
                    data_format,
                    reporting_entity=entity,
                    reporting_basis=basis,
                )
                error = None
            except Exception as exc:  # noqa: BLE001 - surface any run failure to the page
                logger.warning("comparison failed: %s", exc)
                result, error = None, str(exc)
        return templates.TemplateResponse(
            request=request,
            name="comparison.html",
            context=_nav(
                {
                    "default_path": data_path,
                    "default_date": reporting_date,
                    "reporting_entity": reporting_entity,
                    "reporting_basis": reporting_basis,
                    "error": error,
                    "result": result,
                }
            ),
        )

    @app.get("/reconciliation", response_class=HTMLResponse)
    def reconciliation_form(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="reconciliation.html",
            context=_nav(_reconciliation_form_context()),
        )

    @app.post("/reconciliation", response_class=HTMLResponse)
    def run_reconciliation(  # noqa: PLR0913 - the optional reporting-scope form fields
        request: Request,
        data_path: Annotated[str, Form()],
        reporting_date: Annotated[str, Form()],
        mapping_toml: Annotated[str, Form()],
        framework: Annotated[FrameworkArg, Form()] = "CRR",
        permission_mode: Annotated[PermissionArg, Form()] = "standardised",
        data_format: Annotated[FormatArg, Form()] = "parquet",
        reuse_calculation: Annotated[str | None, Form()] = None,
        reporting_entity: Annotated[str, Form()] = "",
        reporting_basis: Annotated[str, Form()] = "",
    ) -> Response:
        def _form_error(message: str) -> Response:
            # Re-render the form (mapping + selects + scope echoed) with an error.
            context = _reconciliation_form_context(
                default_path=data_path,
                default_date=reporting_date,
                mapping_toml=mapping_toml,
                selected_framework=framework,
                selected_permission=permission_mode,
                selected_format=data_format,
                reporting_entity=reporting_entity,
                reporting_basis=reporting_basis,
            )
            context["error"] = message
            return templates.TemplateResponse(
                request=request, name="reconciliation.html", context=_nav(context), status_code=400
            )

        # Parse the mapping (and date) synchronously so a bad config re-renders
        # the form with an error before any work is dispatched.
        try:
            settings = loads_reconciliation_config(mapping_toml, base_dir=data_path or ".")
            parsed_date = date.fromisoformat(reporting_date)
        except Exception as exc:  # noqa: BLE001 - surface any parse failure to the page
            logger.warning("reconciliation config invalid: %s", exc)
            return _form_error(str(exc))
        # An entity without a basis (or a bad basis) is a friendly form error,
        # never the config ValueError surfacing as a 500.
        entity, basis, scope_error = _parse_scope(reporting_entity, reporting_basis)
        if scope_error is not None:
            return _form_error(scope_error)
        # A ticked reuse checkbox is re-verified NOW against the posted values and
        # the current on-disk data (the rendered form may be stale). A miss is a
        # silent fall-through to the full run — the checkbox is a preference,
        # never a promise the data kept. The scope is folded in so a scoped form
        # only ever reuses a run of the same scope.
        calculation: CalculationResponse | None = None
        if reuse_calculation:
            reuse = run_index.find_reusable(
                run_index.compute_fingerprint(
                    data_path=data_path,
                    framework=framework,
                    reporting_date=parsed_date,
                    permission_mode=permission_mode,
                    data_format=data_format,
                    reporting_entity=entity,
                    reporting_basis=_basis_value(basis),
                )
            )
            if reuse is not None:
                calculation = reuse.response
                logger.info("reconciliation reusing calculation run %s", reuse.run_id)
            else:
                logger.info("requested calculation reuse unavailable; running the pipeline")
        # Run the reconciliation (a full pipeline run + the legacy join, or just
        # the legacy join when reusing a cached run) off the request thread so the
        # browser gets the live stage stepper instead of a frozen tab. The job_id
        # doubles as the recon result id (see _reconciliation_worker ->
        # register_reconciliation_with_id).
        job = create_job()
        submit_job(
            job,
            _reconciliation_worker(
                settings=settings,
                data_path=data_path,
                framework=framework,
                reporting_date=parsed_date,
                permission_mode=permission_mode,
                data_format=data_format,
                form_state=ReconciliationFormState(
                    data_path=data_path,
                    reporting_date=reporting_date,
                    framework=framework,
                    permission_mode=permission_mode,
                    data_format=data_format,
                    mapping_toml=mapping_toml,
                    reporting_entity=reporting_entity,
                    reporting_basis=reporting_basis,
                ),
                calculation=calculation,
                reporting_entity=entity,
                reporting_basis=basis,
            ),
        )
        return RedirectResponse(url=f"/reconciling/{job.job_id}", status_code=303)

    @app.get("/reconciling/{job_id}", response_class=HTMLResponse)
    def reconciling(request: Request, job_id: str) -> HTMLResponse:
        if get_job(job_id) is None:
            return _not_found(request, _RECON_NOT_FOUND_MESSAGE)
        return templates.TemplateResponse(
            request=request,
            name="reconciling.html",
            context=_nav({"job_id": job_id, "stages": RECON_STAGE_SEQUENCE}),
        )

    @app.get("/reconciliation/reset", dependencies=[Depends(require_same_origin)])
    def reconciliation_reset() -> Response:
        # Registered before "/reconciliation/{recon_id}" so the literal path wins.
        # Same-origin guarded: this GET has a side effect (clears the saved form
        # prefill), so a cross-site <img src=…/reset> must not be able to trigger it.
        clear_last_run()
        return RedirectResponse(url="/reconciliation", status_code=303)

    @app.get("/reconciliation/{recon_id}", response_class=HTMLResponse)
    def reconciliation_result(
        request: Request, recon_id: str, hide_immaterial: bool = False
    ) -> HTMLResponse:
        response = get_reconciliation(recon_id)
        if response is None:
            return _not_found(request, _RECON_NOT_FOUND_MESSAGE)
        context = _reconciliation_form_context()
        decisions = _recon_decisions(recon_id)
        fps = reconciliation_view.current_fingerprints(response, decisions)
        context["result"] = _reconciliation_result(
            recon_id, response, decisions, fps, hide_immaterial=hide_immaterial
        )
        return templates.TemplateResponse(
            request=request, name="reconciliation.html", context=_nav(context)
        )

    @app.get("/reconciliation/{recon_id}/rows", response_class=HTMLResponse)
    def reconciliation_rows(
        request: Request,
        recon_id: str,
        bucket: str = "",
        exposure_class: str = "",
        approach: str = "",
        method: str = "",
        worst_component: str = "",
        status: str = reconciliation_view.SIGNOFF_OPEN,
        hide_immaterial: bool = False,
        q: str = "",
        sort: str = "",
        sort_dir: str = "desc",
        page: int = 1,
        page_size: int = reconciliation_view.DEFAULT_PAGE_SIZE,
    ) -> HTMLResponse:
        response = get_reconciliation(recon_id)
        if response is None or not response.success:
            return _not_found(request, _RECON_NOT_FOUND_MESSAGE)
        # "all" imposes no status constraint; any other value is an exact match on
        # the derived signoff_status column. The page defaults to Open so the list
        # is the un-actioned worklist, shrinking as the analyst signs items off.
        status_filter = None if status == reconciliation_view.SIGNOFF_ALL else (status or None)
        filters = reconciliation_view.ForensicFilters(
            bucket=bucket or None,
            exposure_class=exposure_class or None,
            approach=approach or None,
            method=method or None,
            worst_component=worst_component or None,
            status=status_filter,
            hide_immaterial=hide_immaterial,
            query=q or None,
            sort=sort or None,
            descending=(sort_dir != "asc"),
            page=page,
            page_size=page_size,
        )
        decisions = _recon_decisions(recon_id)
        fps = reconciliation_view.current_fingerprints(response, decisions)
        try:
            result_page = reconciliation_view.forensic_page(response, filters, decisions, fps)
        except ValueError as exc:
            return _bad_request(request, str(exc))
        return templates.TemplateResponse(
            request=request,
            name="recon_explorer.html",
            context=_nav(
                _reconciliation_explorer(recon_id, response, filters, result_page, decisions, fps)
            ),
        )

    @app.get("/reconciliation/{recon_id}/templates", response_class=HTMLResponse)
    def reconciliation_templates(  # noqa: PLR0913 - the cell's address is the query
        request: Request,
        recon_id: str,
        template: str = "",
        sheet: str = "",
        group: str = "",
        money: str = "rwa_final",
        row: str = "",
        col: str = "",
        term: str = "",
        moved_from: str = "",
        moved_to: str = "",
        materiality_abs: float = return_recon_view.DEFAULT_MATERIALITY_ABSOLUTE,
        materiality_pct: float = return_recon_view.DEFAULT_MATERIALITY_PERCENT,
    ) -> HTMLResponse:
        # A template is another segment axis on this reconciliation, so it lives
        # under the recon id and drills into the same per-loan forensic. Every
        # selector is a query param with a fallback, so a hand-edited URL renders
        # the default view rather than 404ing on an unknown template or sheet.
        response = get_reconciliation(recon_id)
        if response is None or not response.success:
            return _not_found(request, _RECON_NOT_FOUND_MESSAGE)
        return templates.TemplateResponse(
            request=request,
            name="recon_templates.html",
            context=_nav(
                _reconciliation_templates(
                    recon_id,
                    response,
                    template_id=template,
                    sheet=sheet,
                    predicate_key=group,
                    money_column=money,
                    row_ref=row,
                    col_ref=col,
                    term=term,
                    moved_from=moved_from,
                    moved_to=moved_to,
                    materiality=return_recon_view.Materiality(
                        absolute=max(0.0, materiality_abs),
                        percent=max(0.0, materiality_pct),
                    ),
                )
            ),
        )

    @app.get("/reconciliation/{recon_id}/loan", response_class=HTMLResponse)
    def reconciliation_loan(
        request: Request, recon_id: str, key: str = "", return_to: str = ""
    ) -> HTMLResponse:
        response = get_reconciliation(recon_id)
        if response is None or not response.success:
            return _not_found(request, _RECON_NOT_FOUND_MESSAGE)
        # ``key`` defaults to "" so an omitted ?key= reaches the handler and gets
        # the styled explanation below rather than FastAPI's raw 422 for a
        # missing required query param.
        #
        # The inbound key is RESOLVED rather than looked up: the template-compare
        # page links a leg through on its exposure reference alone, while this
        # view keys on ``_recon_key`` — a ``||``-joined concatenation of the
        # mapping's ``our_keys``. Under any composite mapping the two differ, and
        # the old direct lookup 404'd with "No reconciliation row matches that
        # key", which reads as "this loan does not exist". It does.
        destination = _loan_return_to(request, recon_id, return_to)
        resolved = reconciliation_view.resolve_recon_key(response, key)
        detail = (
            reconciliation_view.loan_detail(response, resolved.recon_key)
            if resolved.recon_key
            else None
        )
        if detail is None:
            return _unresolved_loan(request, recon_id, resolved, destination)
        key = resolved.recon_key
        decision = _recon_decisions(recon_id).get(key)
        # Only a row that is STILL a material difference (not exact / within-tolerance)
        # can be stale — a break fixed at source is resolved, not "changed, re-review".
        still_a_difference = detail.get("row_bucket") not in (
            reconciliation_view.BUCKET_EXACT,
            reconciliation_view.BUCKET_WITHIN,
        )
        stale = (
            decision is not None
            and still_a_difference
            and reconciliation_view.is_signoff_stale(
                decision, reconciliation_view.recon_fingerprint(response, key)
            )
        )
        context = _reconciliation_loan(recon_id, response, detail, decision, stale=stale)
        context["return_to"] = destination
        context["signoff_return_to"] = destination
        context["placement"] = _loan_placement(recon_id, response, resolved)
        return templates.TemplateResponse(
            request=request, name="recon_loan.html", context=_nav(context)
        )

    @app.post(
        "/reconciliation/{recon_id}/signoff",
        response_class=HTMLResponse,
        dependencies=[Depends(require_same_origin)],
    )
    def reconciliation_signoff(
        request: Request,
        recon_id: str,
        key: Annotated[str, Form()],
        status: Annotated[str, Form()],
        reason: Annotated[str, Form()] = "",
        return_to: Annotated[str, Form()] = "",
    ) -> Response:
        # Record (or clear) one exposure's accept/reject decision. A browser form
        # post gets a 303 back to the page it came from (the actioned row drops out
        # of the Open worklist on reload); the explorer's inline-accept fetch sends
        # ``X-Requested-With: fetch`` and gets a small JSON payload instead, so the
        # row can be dropped client-side without losing the analyst's scroll spot.
        # The decision store is keyed by the run's stable workspace, so it survives a
        # restart and a re-run of the same dataset.
        is_ajax = request.headers.get("x-requested-with") == "fetch"
        response = get_reconciliation(recon_id)
        workspace = get_recon_workspace(recon_id)
        if response is None or not response.success or workspace is None:
            return _not_found(request, _RECON_NOT_FOUND_MESSAGE)
        destination = _safe_return_to(return_to, f"/reconciliation/{recon_id}/rows")
        valid = {
            reconciliation_view.SIGNOFF_ACCEPTED,
            reconciliation_view.SIGNOFF_REJECTED,
            reconciliation_view.SIGNOFF_OPEN,
        }
        if status not in valid:
            message = f"unknown sign-off status: {status!r}"
            if is_ajax:
                return JSONResponse({"error": message}, status_code=400)
            return _bad_request(request, message)
        if status == reconciliation_view.SIGNOFF_OPEN:
            clear_decision(workspace.workspace_id, key)
            return _signoff_done(
                is_ajax, response, workspace.workspace_id, status, key, destination
            )
        reason = reason.strip()
        if status == reconciliation_view.SIGNOFF_REJECTED and not reason:
            message = "A reason is required to reject a difference."
            if is_ajax:
                return JSONResponse({"error": message}, status_code=400)
            return _signoff_loan_error(
                request, recon_id, response, workspace.workspace_id, key, message
            )
        # Snapshot the current shape of the difference so a later re-run can tell
        # whether it has moved (and re-flag this decision) rather than wave a changed
        # difference through under an old approval.
        fingerprint = reconciliation_view.recon_fingerprint(response, key)
        upsert_decision(
            workspace.workspace_id, workspace.data_path, key, status, reason, fingerprint
        )
        return _signoff_done(is_ajax, response, workspace.workspace_id, status, key, destination)

    @app.post(
        "/reconciliation/{recon_id}/signoff/clear-all",
        response_class=HTMLResponse,
        dependencies=[Depends(require_same_origin)],
    )
    def reconciliation_signoff_clear_all(
        request: Request,
        recon_id: str,
        return_to: Annotated[str, Form()] = "",
    ) -> Response:
        # Forget every sign-off decision for this run's dataset, then 303 back. A
        # destructive reset, guarded client-side by a confirm() (recon-signoff.js).
        workspace = get_recon_workspace(recon_id)
        if workspace is None:
            return _not_found(request, _RECON_NOT_FOUND_MESSAGE)
        clear_all_decisions(workspace.workspace_id)
        destination = _safe_return_to(return_to, f"/reconciliation/{recon_id}/rows")
        return RedirectResponse(url=destination, status_code=303)


# =============================================================================
# Background calculation jobs (the live-progress stepper backend)
# =============================================================================


def _calculation_worker(
    *,
    data_path: str,
    framework: FrameworkArg,
    reporting_date: date,
    permission_mode: PermissionArg,
    data_format: FormatArg,
    output_folder: str = "",
    output_formats: Sequence[str] | None = None,
    reporting_entity: str | None = None,
    reporting_basis: ReportingBasis | None = None,
) -> Callable[[Job], None]:
    """Build the background worker that runs one calculation for a job.

    Runs on the progress executor, off the request thread. The job_id is reused
    as the results id, so the ``/calculating/{id}`` progress URL and the
    ``/results/{id}`` page share one identifier. ``CreditRiskCalc.calculate``
    captures its own failures as ``success=False``, so an error result is still
    registered and rendered; ``submit_job`` only catches a truly unexpected
    crash (-> ``job.fail``).

    When an ``output_folder`` was given, the selected formats are written to disk
    *after* ``calculate()`` returns — outside ``STAGE_SEQUENCE``, so the live
    stepper stays responsive and the stage count is unchanged. The form inputs
    are remembered (best-effort) so the next calculator render is pre-filled.
    """
    formats = list(output_formats or [])

    def _work(job: Job) -> None:
        # Fingerprint BEFORE the run: if an input file changes mid-run, the stored
        # (pre-run) signature no longer matches the on-disk state at lookup time,
        # so the run can never be reused against data it did not read.
        fingerprint = run_index.compute_fingerprint(
            data_path=data_path,
            framework=framework,
            reporting_date=reporting_date,
            permission_mode=permission_mode,
            data_format=data_format,
            reporting_entity=reporting_entity,
            reporting_basis=_basis_value(reporting_basis),
        )
        response = CreditRiskCalc(
            data_path=data_path,
            framework=framework,
            reporting_date=reporting_date,
            permission_mode=permission_mode,
            data_format=data_format,
            # Under the state home (when persistence is on) so the cached
            # results — and with them the reuse offer — survive a restart.
            cache_dir=run_index.run_cache_dir(job.job_id),
            reporting_entity=reporting_entity,
            reporting_basis=reporting_basis,
        ).calculate()
        register_run_with_id(job.job_id, response)
        run_index.register_calculation(fingerprint, job.job_id, response)
        if output_folder.strip() and formats:
            _EXPORT_OUTCOMES[job.job_id] = write_selected_formats(
                response, Path(output_folder).expanduser(), formats, run_id=job.job_id
            )
            # Tick the trailing "Create exports" step (the stepper parked on it
            # while the files wrote). Marked only when exports actually ran, to
            # match the conditional step shown by the /calculating page.
            job.mark_stage(EXPORT_STAGE_NAME)
        save_calculator_state(
            CalculatorFormState(
                data_path=data_path,
                reporting_date=reporting_date.isoformat(),
                framework=framework,
                permission_mode=permission_mode,
                data_format=data_format,
                output_folder=output_folder,
                output_formats=",".join(formats),
                reporting_entity=reporting_entity or "",
                reporting_basis=_basis_value(reporting_basis) or "",
            )
        )
        job.finish(success=response.success)

    return _work


def _reconciliation_worker(
    *,
    settings: ReconciliationSettings,
    data_path: str,
    framework: FrameworkArg,
    reporting_date: date,
    permission_mode: PermissionArg,
    data_format: FormatArg,
    form_state: ReconciliationFormState,
    calculation: CalculationResponse | None = None,
    reporting_entity: str | None = None,
    reporting_basis: ReportingBasis | None = None,
) -> Callable[[Job], None]:
    """Build the background worker that runs one reconciliation for a job.

    Mirrors ``_calculation_worker``: runs on the progress executor, off the
    request thread, and the job_id is reused as the recon result id (so
    ``/reconciling/{id}`` and ``/reconciliation/{id}`` share one identifier). The
    embedded ``calculate()`` streams every engine stage to the progress tap for
    free; the worker then *warms* the lazy bundle frames so the heavy full-outer
    join runs here — under the stepper — instead of freezing the result page on
    its first collect, and marks the ``recon_reconcile`` tail step done.

    When ``calculation`` carries a verified reusable run (see
    ``rwa_calc.api.run_index``), the embedded pipeline run is skipped: no engine
    stage events will fire, so every engine stage is ticked up front and the
    stepper goes straight to the reconcile tail. A FULL run seeds the run index
    with its embedded calculation instead, so a recon-first session gets the
    reuse offer on its next reconciliation.
    """

    def _work(job: Job) -> None:
        if calculation is not None:
            for info in STAGE_SEQUENCE:
                job.mark_stage(info.name)
        # Pre-run fingerprint + a persistent cache home for the embedded run,
        # mirroring _calculation_worker (both are no-ops on the reuse path).
        fingerprint = run_index.compute_fingerprint(
            data_path=data_path,
            framework=framework,
            reporting_date=reporting_date,
            permission_mode=permission_mode,
            data_format=data_format,
            reporting_entity=reporting_entity,
            reporting_basis=_basis_value(reporting_basis),
        )
        calc_run_id = uuid.uuid4().hex
        response = CreditRiskCalc(
            data_path=data_path,
            framework=framework,
            reporting_date=reporting_date,
            permission_mode=permission_mode,
            data_format=data_format,
            cache_dir=None if calculation is not None else run_index.run_cache_dir(calc_run_id),
            reporting_entity=reporting_entity,
            reporting_basis=reporting_basis,
        ).reconcile(settings, calculation=calculation)
        embedded = response.calculation
        if calculation is None and embedded is not None and embedded.success:
            register_run_with_id(calc_run_id, embedded)
            run_index.register_calculation(fingerprint, calc_run_id, embedded)
        _warm_reconciliation_frames(response)
        job.mark_stage(RECON_STAGE_NAME)
        register_reconciliation_with_id(job.job_id, response)
        register_recon_workspace(
            job.job_id,
            ReconWorkspace(
                workspace_id=workspace_id(
                    data_path,
                    settings.mapping.our_keys,
                    settings.mapping.legacy_keys,
                    settings.legacy_file,
                    reporting_entity=reporting_entity,
                    reporting_basis=_basis_value(reporting_basis),
                ),
                data_path=data_path,
            ),
        )
        save_last_run(form_state)
        job.finish(success=response.success)

    return _work


def _warm_reconciliation_frames(response: ReconciliationResponse) -> None:
    """Force the lazy reconcile join to execute, caching every result frame.

    The ``ReconciliationBundle`` is lazy; its full-outer join + bucketing fires on
    the first ``collect_*`` call (``api/models.py``). Warming the cache on the
    worker thread keeps that heavy compute under the progress stepper and makes
    the subsequent overview render hit the cache instead of freezing.

    The small summary frames and the ranked break worklist are warmed (they back
    the aggregates-first overview); the wide ``component_reconciliation`` frame is
    deliberately left lazy — the overview never touches it, and it is collected
    on the first explorer/loan drill so a large portfolio is never materialised
    just to show the summary page.
    """
    response.collect_totals_tie_out()
    response.collect_summary_by_component()
    response.collect_summary_by_bucket()
    response.collect_summary_by_exposure_class()
    response.collect_summary_by_approach()
    response.collect_class_allocation()
    response.collect_breaks_detail()


async def _stage_event_stream(request: Request, job: Job) -> AsyncIterator[str]:
    """Stream Server-Sent Events as pipeline stages complete, then a terminal.

    Driven off completed-stage *order* (never a synthesised percentage): the
    client ticks each stage off a fixed checklist and the spinner honestly
    parks on the heavy ``calculators`` collect. Replays every stage completed so
    far on each (re)connection, so EventSource auto-reconnect stays idempotent.
    """
    sent = 0
    yield ": connected\n\n"
    while True:
        if await request.is_disconnected():
            return
        snap = job.snapshot()
        while sent < len(snap.completed):
            name = snap.completed[sent]
            yield _sse("stage", {"name": name, "index": STAGE_INDEX.get(name, -1)})
            sent += 1
        if snap.status == "done":
            yield _sse("done", {"run_id": job.job_id, "success": snap.success})
            return
        if snap.status == "error":
            yield _sse("failed", {"error": snap.error or "Calculation failed."})
            return
        await asyncio.sleep(_SSE_POLL_SECONDS)


def _sse(event: str, data: dict) -> str:
    """Format one Server-Sent Event frame (``event:`` name + JSON ``data:``)."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


# =============================================================================
# View-context builders
# =============================================================================


def _results_context(
    run_id: str,
    response: CalculationResponse,
    *,
    save_outcome: OutputWriteResult | None = None,
    save_error: str | None = None,
    default_output_folder: str = "",
    selected_output_formats: Sequence[str] | None = None,
) -> dict:
    """Build the template context for the results page.

    The optional ``save_*`` arguments carry the outcome of a "Save to folder"
    action (or a calc-time write) back to the page; they default to the page's
    first render where no save has happened yet.
    """
    rwa_by_class, ead_by_class = _class_chart_items(response)
    approach_split = _approach_chart_items(response)
    class_method_df = _class_method_df(response)
    class_method_sections = method_split.single_series_sections(class_method_df, "total_rwa")
    class_method_ead_sections = method_split.single_series_sections(class_method_df, "total_ead")
    selected = list(
        selected_output_formats if selected_output_formats is not None else _DEFAULT_OUTPUT_FORMATS
    )
    return {
        "run_id": run_id,
        "success": response.success,
        "framework": response.framework,
        "summary": response.summary,
        "errors": response.errors,
        "chart_rwa_by_class": charts.horizontal_bar_svg(rwa_by_class),
        "chart_ead_by_class": charts.horizontal_bar_svg(ead_by_class),
        "chart_approach": charts.horizontal_bar_svg(approach_split),
        "class_method_sections": class_method_sections,
        "class_method_ead_sections": class_method_ead_sections,
        "table_columns": _RESULT_TABLE_COLS,
        "table_rows": _result_rows(response),
        # Download buttons stream from the existing GET /api/export/{fmt} endpoint.
        "export_parquet_url": f"/api/export/parquet?run_id={run_id}",
        "export_csv_url": f"/api/export/csv?run_id={run_id}",
        "export_excel_url": f"/api/export/excel?run_id={run_id}",
        "export_corep_url": f"/api/export/corep?run_id={run_id}",
        "export_pillar3_url": f"/api/export/pillar3?run_id={run_id}",
        # Excel/COREP/Pillar III need xlsxwriter; grey them out when it is not installed.
        "xlsx_available": _xlsxwriter_available(),
        # "Save to folder" form scaffolding + the last save outcome (if any).
        "export_formats": EXPORT_FORMATS,
        "selected_output_formats": selected,
        "default_output_folder": default_output_folder,
        "save_outcome": save_outcome,
        "save_error": save_error,
    }


def _compute_comparison(
    data_path: str,
    reporting_date: date,
    permission_mode: str,
    data_format: str,
    *,
    reporting_entity: str | None = None,
    reporting_basis: ReportingBasis | None = None,
) -> dict:
    """Run both frameworks and build the comparison template context.

    A configured reporting scope applies identically to both regime runs — it is
    folded into both pre-run fingerprints AND both framework configs, so the two
    embedded runs are calculated and indexed under that scope.
    """
    from rwa_calc.analysis.comparison import CapitalImpactAnalyzer, DualFrameworkRunner
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.domain.enums import PermissionMode
    from rwa_calc.engine.loader import CSVLoader, ParquetLoader

    # Pre-run fingerprints for both embedded runs (see _calculation_worker for
    # why they are captured before any input file is read).
    started_at = datetime.now()
    basis_str = _basis_value(reporting_basis)
    fingerprints = {
        fw: run_index.compute_fingerprint(
            data_path=data_path,
            framework=fw,
            reporting_date=reporting_date,
            permission_mode=permission_mode,
            data_format=data_format,
            reporting_entity=reporting_entity,
            reporting_basis=basis_str,
        )
        for fw in ("CRR", "BASEL_3_1")
    }

    base = Path(data_path)
    loader = CSVLoader(base_path=base) if data_format == "csv" else ParquetLoader(base_path=base)
    raw = loader.load()
    mode = PermissionMode(permission_mode)
    crr_cfg = CalculationConfig.crr(
        reporting_date=reporting_date,
        permission_mode=mode,
        reporting_entity=reporting_entity,
        reporting_basis=reporting_basis,
    )
    b31_cfg = CalculationConfig.basel_3_1(
        reporting_date=reporting_date,
        permission_mode=mode,
        reporting_entity=reporting_entity,
        reporting_basis=reporting_basis,
    )

    bundle = DualFrameworkRunner().compare(raw, crr_cfg, b31_cfg)
    impact = CapitalImpactAnalyzer().analyze(bundle)

    # Seed the run index with both embedded runs so a follow-up reconciliation
    # (or the calculator page) can reuse them without another pipeline run. The
    # formatter is scope-agnostic, so the scope is stamped onto the seeded
    # responses here to match their scoped fingerprints (else a scoped fingerprint
    # would point at an unscoped response — a cache inconsistency).
    _seed_comparison_runs(
        bundle, fingerprints, reporting_date, started_at, reporting_entity, basis_str
    )

    summary = comparison_view.executive_summary(bundle)
    steps = comparison_view.waterfall_steps(impact)
    by_class = comparison_view.summary_by_class(bundle)
    grouped = [
        (row["exposure_class"], row.get("total_rwa_crr", 0.0), row.get("total_rwa_b31", 0.0))
        for row in by_class.to_dicts()
        if "exposure_class" in row
    ]
    # The by-class delta split by methodology (STD/FIRB/AIRB/…): one grouped bar
    # (CRR vs B31) per method, sharing one scale so methods stay comparable.
    class_method = comparison_view.summary_by_class_method(bundle)
    class_method_sections = method_split.grouped_series_sections(
        class_method,
        left_col=f"total_rwa_{bundle.baseline_label}",
        right_col=f"total_rwa_{bundle.variant_label}",
    )

    # Cache the comparison under a fresh id so the download buttons can stream it
    # without re-running both frameworks. The comparison page renders inline (no
    # background job), so the id + export URLs ride along in this same response.
    from rwa_calc.api.models import ComparisonExportResponse
    from rwa_calc.api.rest import register_comparison

    comparison_id = register_comparison(
        ComparisonExportResponse.from_bundles(bundle, impact, summary=summary)
    )
    return {
        "summary": summary,
        "chart_waterfall": charts.waterfall_svg(steps),
        "chart_by_class": charts.grouped_bar_svg(grouped),
        "class_method_sections": class_method_sections,
        "class_columns": by_class.columns,
        "class_rows": by_class.to_dicts(),
        "export_csv_url": f"/api/comparison/export/csv?comparison_id={comparison_id}",
        "export_parquet_url": f"/api/comparison/export/parquet?comparison_id={comparison_id}",
        "export_excel_url": f"/api/comparison/export/excel?comparison_id={comparison_id}",
        "xlsx_available": _xlsxwriter_available(),
    }


def _seed_comparison_runs(
    bundle: ComparisonBundle,
    fingerprints: Mapping[str, run_index.CalculationFingerprint],
    reporting_date: date,
    started_at: datetime,
    reporting_entity: str | None = None,
    reporting_basis: str | None = None,
) -> None:
    """Format and index a comparison's two embedded runs for later reuse.

    The comparison itself keeps computing from the rich ``ComparisonBundle``
    (its capital-impact attribution needs the floor-impact and pre-factor
    frames a cached ``CalculationResponse`` does not persist — see the plan's
    follow-on notes); this only *seeds* the index so a follow-up reconciliation
    reuses either run. Best-effort by design: seeding is an optimisation, so a
    failure is logged and must never break the comparison page.

    ``ResultFormatter.format_response`` is scope-agnostic (it only sees
    framework / reporting_date), so the reporting scope is stamped onto each
    seeded response here — matching the scoped ``fingerprints`` these responses
    are indexed under, so a scoped fingerprint can never resolve to an unscoped
    response.
    """
    from rwa_calc.api.formatters import ResultFormatter
    from rwa_calc.api.results_cache import ResultsCache

    sides = {"CRR": bundle.baseline_results, "BASEL_3_1": bundle.variant_results}
    for framework, results_bundle in sides.items():
        try:
            run_id = uuid.uuid4().hex
            cache_dir = run_index.run_cache_dir(run_id)
            if cache_dir is None:
                import tempfile

                cache_dir = Path(tempfile.mkdtemp(prefix="rwa_cache_"))
            response = ResultFormatter().format_response(
                bundle=results_bundle,
                cache=ResultsCache(cache_dir),
                framework=framework,
                reporting_date=reporting_date,
                started_at=started_at,
            )
            response = dataclasses.replace(
                response, reporting_entity=reporting_entity, reporting_basis=reporting_basis
            )
            register_run_with_id(run_id, response)
            run_index.register_calculation(fingerprints[framework], run_id, response)
        except Exception:  # noqa: BLE001 - seeding must never break the page
            logger.warning("could not seed the %s comparison run for reuse", framework)


def _calculator_context(
    *,
    default_path: str | None = None,
    default_date: str | None = None,
    error: str | None = None,
    selected_framework: str | None = None,
    selected_permission: str | None = None,
    selected_format: str | None = None,
    default_output_folder: str | None = None,
    selected_output_formats: Sequence[str] | None = None,
    reporting_entity: str | None = None,
    reporting_basis: str | None = None,
) -> dict:
    """Build the calculator form context (precedence: override > last run > default).

    The last completed run is remembered via ``calculator_state`` so the form
    opens pre-filled; an explicit override (a validation re-render) wins, so a
    bounce echoes the user's just-typed values back and never resets the selects.
    """
    saved = load_calculator_state()

    def _pick(override: str | None, saved_value: str | None, fallback: str) -> str:
        if override is not None:
            return override
        if saved_value is not None:
            return saved_value
        return fallback

    if selected_output_formats is not None:
        selected_formats = list(selected_output_formats)
    elif saved is not None:
        selected_formats = saved.formats
    else:
        selected_formats = list(_DEFAULT_OUTPUT_FORMATS)

    context = {
        "frameworks": get_supported_frameworks(),
        "default_path": _pick(
            default_path, saved.data_path if saved else None, _default_data_path()
        ),
        "default_date": _pick(default_date, saved.reporting_date if saved else None, "2025-01-01"),
        "selected_framework": _pick(selected_framework, saved.framework if saved else None, "CRR"),
        "selected_permission": _pick(
            selected_permission, saved.permission_mode if saved else None, "standardised"
        ),
        "selected_format": _pick(selected_format, saved.data_format if saved else None, "parquet"),
        "default_output_folder": _pick(
            default_output_folder, saved.output_folder if saved else None, ""
        ),
        "selected_output_formats": selected_formats,
        "export_formats": EXPORT_FORMATS,
        "xlsx_available": _xlsxwriter_available(),
        "reporting_entity": _pick(reporting_entity, saved.reporting_entity if saved else None, ""),
        "reporting_basis": _pick(reporting_basis, saved.reporting_basis if saved else None, ""),
        "error": error,
    }
    # A fresh matching run gets a non-blocking "view its results" banner (the
    # template ignores the other keys — a will-recompute note would be
    # noise on a page whose whole purpose is to run the calculation). The reuse
    # lookup carries the reporting scope so a scoped form only ever matches a run
    # of the same scope (never an unscoped run over the same data).
    context.update(
        _calculation_reuse_context(
            data_path=context["default_path"],
            reporting_date=context["default_date"],
            framework=context["selected_framework"],
            permission_mode=context["selected_permission"],
            data_format=context["selected_format"],
            reporting_entity=context["reporting_entity"] or None,
            reporting_basis=context["reporting_basis"] or None,
        )
    )
    return context


def _hierarchy_context(data_path: str | None) -> dict:
    """Build the reporting-hierarchy page context from an optional data path.

    No ``data_path`` -> a prompt state (no registry read). A path that is not an
    existing directory, or a registry that fails to read, is a friendly error
    callout — never a 500. A valid path with no ``config/reporting_entities``
    file yields an empty view whose template explains what the table is.
    """
    trimmed = (data_path or "").strip()
    context: dict = {
        "data_path": trimmed,
        "expected_columns": hierarchy_view.EXPECTED_COLUMNS,
        "scope_legend": hierarchy_view.SCOPE_LEGEND,
        "view": None,
        "error": None,
    }
    if not trimmed:
        return context
    root = Path(trimmed).expanduser()
    if not root.is_dir():
        context["error"] = f"Not a data directory: {trimmed}"
        return context
    try:
        rows = read_reporting_entities(root)
    except Exception as exc:  # noqa: BLE001 - a malformed registry must not 500 the page
        logger.warning("could not read reporting entities from %s: %s", trimmed, exc)
        context["error"] = f"Could not read config/reporting_entities: {exc}"
        return context
    context["view"] = hierarchy_view.build_hierarchy(rows)
    return context


def _reconciliation_form_context(
    *,
    default_path: str | None = None,
    default_date: str | None = None,
    mapping_toml: str | None = None,
    selected_framework: str | None = None,
    selected_permission: str | None = None,
    selected_format: str | None = None,
    reporting_entity: str | None = None,
    reporting_basis: str | None = None,
) -> dict:
    """Base template context for the reconciliation page (form fields + no result).

    Each field resolves with the precedence: explicit override (a failure
    re-render) > the last completed run > the built-in default. The three
    ``selected_*`` keys drive the ``<select>`` pre-selection in the template.
    """
    saved = load_last_run()

    def _pick(override: str | None, saved_value: str | None, fallback: str) -> str:
        if override is not None:
            return override
        if saved_value is not None:
            return saved_value
        return fallback

    context = {
        "frameworks": get_supported_frameworks(),
        "default_path": _pick(
            default_path, saved.data_path if saved else None, _default_data_path()
        ),
        "default_date": _pick(default_date, saved.reporting_date if saved else None, "2025-01-01"),
        "mapping_toml": _pick(
            mapping_toml,
            saved.mapping_toml if saved else None,
            reconciliation_view.DEFAULT_MAPPING_TOML,
        ),
        "selected_framework": _pick(selected_framework, saved.framework if saved else None, "CRR"),
        "selected_permission": _pick(
            selected_permission, saved.permission_mode if saved else None, "standardised"
        ),
        "selected_format": _pick(selected_format, saved.data_format if saved else None, "parquet"),
        "reporting_entity": _pick(reporting_entity, saved.reporting_entity if saved else None, ""),
        "reporting_basis": _pick(reporting_basis, saved.reporting_basis if saved else None, ""),
        "has_saved_run": saved is not None,
        "error": None,
        "result": None,
    }
    context.update(
        _calculation_reuse_context(
            data_path=context["default_path"],
            reporting_date=context["default_date"],
            framework=context["selected_framework"],
            permission_mode=context["selected_permission"],
            data_format=context["selected_format"],
            reporting_entity=context["reporting_entity"] or None,
            reporting_basis=context["reporting_basis"] or None,
        )
    )
    return context


def _calculation_reuse_context(
    *,
    data_path: str,
    reporting_date: str,
    framework: str,
    permission_mode: str,
    data_format: str,
    reporting_entity: str | None = None,
    reporting_basis: str | None = None,
) -> dict:
    """The reuse block for the reconciliation form, from the form's effective values.

    ``reusable_run`` (a fresh, still-valid matching run -> the reuse checkbox),
    ``other_version`` (the same calculation was last made by the version it names)
    and ``data_changed`` (it ran before but an input file changed) are mutually
    exclusive; the last two each give a passive will-recompute note. All falsy
    means no matching run is known at all. An unparseable date just means no reuse offer.

    The reporting scope is folded into the fingerprint so a scoped form only
    matches a run of the same scope — a scoped form must never offer to reuse an
    unscoped run over the same data (nor vice versa).
    """
    no_reuse = {"reusable_run": None, "other_version": None, "data_changed": False}
    try:
        parsed_date = date.fromisoformat(reporting_date)
    except ValueError:
        return no_reuse
    fingerprint = run_index.compute_fingerprint(
        data_path=data_path,
        framework=framework,
        reporting_date=parsed_date,
        permission_mode=permission_mode,
        data_format=data_format,
        reporting_entity=reporting_entity,
        reporting_basis=reporting_basis,
    )
    fresh = run_index.find_reusable(fingerprint)
    if fresh is not None:
        return no_reuse | {
            "reusable_run": {
                "run_id": fresh.run_id,
                "completed_at": fresh.completed_at.strftime("%Y-%m-%d %H:%M"),
            },
        }
    latest = run_index.find_latest_for_params(fingerprint)
    if latest is None:
        return no_reuse
    if (version := run_index.other_version(latest.response)) is not None:
        return no_reuse | {"other_version": version}
    return no_reuse | {"data_changed": True}


def _reconciliation_result(
    recon_id: str,
    response: ReconciliationResponse,
    decisions: Mapping[str, Decision],
    current_fps: Mapping[str, str],
    *,
    hide_immaterial: bool = False,
) -> dict:
    """Build the aggregates-first overview context for a registered reconciliation.

    The overview renders only the small pre-aggregated frames (headline tie-out,
    per-component summary, the segment tables) plus a ranked "biggest breaks"
    top-N — it never collects the wide per-key frame, so it renders in constant
    time and constant DOM for any portfolio size. The full row-level diff is
    reached by drilling into the explorer (``/rows``) and a single loan
    (``/loan``); the segment rows carry the filter that pre-narrows the explorer.

    With ``hide_immaterial`` the breakdown counts (per-component, by-bucket, the
    segment tables and the worklist) exclude zero-gross-exposure rows — legitimate
    but immaterial our-only/legacy-only lines that add nothing to any money total.
    That opt-in path re-derives the material summaries from the wide frame (one
    extra collect); the money charts / tie-out are inherently unaffected, so they
    are left untouched. The toggle is carried into the explorer drill links.
    """
    warnings = [f"[{e.code}] {e.message}" for e in response.errors]
    if not response.success:
        return {"recon_id": recon_id, "success": False, "warnings": warnings}

    segments = reconciliation_view.segment_tables(response, hide_immaterial=hide_immaterial)
    by_bucket = segments["by_bucket"]
    total_rows = (
        int(by_bucket.get_column("count").sum() or 0) if "count" in by_bucket.columns else 0
    )

    # Count of rows the toggle suppressed, for the on-screen label. Computed only in
    # the opt-in hidden view (which already collected the material summaries); the
    # default view never touches the wide per-key frame.
    hidden_count = 0
    if hide_immaterial:
        all_bucket = response.collect_summary_by_bucket()
        all_total = (
            int(all_bucket.get_column("count").sum() or 0) if "count" in all_bucket.columns else 0
        )
        hidden_count = max(0, all_total - total_rows)

    breaks_detail = response.collect_breaks_detail()
    break_count = (
        breaks_detail.filter(~pl.col("is_immaterial")).height
        if hide_immaterial and "is_immaterial" in breaks_detail.columns
        else breaks_detail.height
    )

    base_url = f"/reconciliation/{recon_id}"
    return {
        "recon_id": recon_id,
        "success": True,
        "warnings": warnings,
        "has_breaks": response.has_breaks,
        # Materiality toggle (hide zero-gross-exposure rows)
        "hide_immaterial": hide_immaterial,
        "hide_qs": "&hide_immaterial=1" if hide_immaterial else "",
        "hidden_count": hidden_count,
        "toggle_hide_url": base_url if hide_immaterial else f"{base_url}?hide_immaterial=1",
        # Tier 1 — headline
        "headline": reconciliation_view.headline_stats(response),
        "chart_abs_delta": charts.horizontal_bar_svg(
            reconciliation_view.abs_delta_chart_items(response)
        ),
        "chart_tie_out": charts.grouped_bar_svg(
            reconciliation_view.tie_out_chart_items(response), series=("Legacy", "Ours")
        ),
        "component_table": _table(
            reconciliation_view.summary_by_component_table(
                response, hide_immaterial=hide_immaterial
            )
        ),
        # Tier 2 — segment (each row drills into the explorer, pre-filtered)
        "bucket_table": _table(by_bucket),
        "allocation_table": _table(reconciliation_view.class_allocation_table(response)),
        "chart_allocation": charts.grouped_bar_svg(
            reconciliation_view.class_allocation_chart_items(response), series=("Legacy", "Ours")
        ),
        # The allocation split by methodology — populated only when the `approach`
        # component is mapped. Both are empty otherwise and the template falls back
        # to the combined chart + table above.
        "allocation_method_sections": reconciliation_view.class_allocation_method_sections(
            response
        ),
        "allocation_method_table": _table(
            reconciliation_view.class_allocation_by_method_table(response)
        ),
        "class_table": _table(segments["by_class"]),
        "approach_table": _table(segments["by_approach"]),
        "class_method_table": _table(segments["by_class_method"]),
        # Tier 3 — ranked worklist (top-N open breaks; the full diff lives in the
        # explorer). Reviewed breaks drop off, so the worklist burns down; a break
        # whose difference moved since sign-off stays (stale) for re-review.
        "biggest_breaks": _table(
            reconciliation_view.biggest_breaks(
                response, decisions, current_fps, hide_immaterial=hide_immaterial
            )
        ),
        "biggest_n": reconciliation_view.BIGGEST_BREAKS_LIMIT,
        "break_count": break_count,
        "signoff_progress": reconciliation_view.breaks_signoff_progress(
            response, decisions, current_fps, hide_immaterial=hide_immaterial
        ),
        "signoff_decision_count": len(decisions),
        "total_rows": total_rows,
        # Navigation (explorer_url is query-free — drill macros append ?param=…;
        # direct links append the toggle themselves).
        "explorer_url": f"{base_url}/rows",
        "loan_url_base": f"{base_url}/loan",
        "clear_all_url": f"{base_url}/signoff/clear-all",
        # Linked unconditionally: whether a template is *reachable* depends on
        # the mapping, and the templates page itself names what to map when it
        # is not (see `page.unavailable_reason` / `page.remedies`). Hiding the
        # link on an unmapped reconciliation would hide that answer too.
        "templates_url": f"{base_url}/templates",
        "export_csv_url": f"/api/reconcile/export/csv?recon_id={recon_id}",
        "export_excel_url": f"/api/reconcile/export/excel?recon_id={recon_id}",
    }


def _reconciliation_explorer(
    recon_id: str,
    response: ReconciliationResponse,
    filters: reconciliation_view.ForensicFilters,
    page: reconciliation_view.ForensicPage,
    decisions: Mapping[str, Decision],
    current_fps: Mapping[str, str],
) -> dict:
    """Build the per-key explorer context (one filtered/sorted/paged window).

    ``query_base`` is the active filter set (sans sort/page) pre-encoded, so the
    template's sortable-header and prev/next links preserve the filters (including
    the sign-off status) without re-assembling the query string by hand.
    """
    by_bucket = response.collect_summary_by_bucket()
    grand_total = (
        int(by_bucket.get_column("count").sum() or 0) if "count" in by_bucket.columns else 0
    )
    # filters.status is None for the "all" pseudo-filter; carry the explicit token
    # in links and the <select> so paging/sorting preserve the chosen status.
    status_param = filters.status or reconciliation_view.SIGNOFF_ALL
    base_params = {
        "bucket": filters.bucket,
        "exposure_class": filters.exposure_class,
        "approach": filters.approach,
        "method": filters.method,
        "worst_component": filters.worst_component,
        "status": status_param,
        "hide_immaterial": "1" if filters.hide_immaterial else None,
        "q": filters.query,
        "page_size": page.page_size,
    }
    query_base = urlencode({k: v for k, v in base_params.items() if v})
    return {
        "recon_id": recon_id,
        "framework": response.framework,
        "columns": page.columns,
        "rows": page.rows,
        "total": page.total,
        "grand_total": grand_total,
        "page": page.page,
        "pages": page.pages,
        "page_size": page.page_size,
        "max_page_size": reconciliation_view.MAX_PAGE_SIZE,
        "first_row": page.offset + 1 if page.rows else 0,
        "last_row": page.offset + len(page.rows),
        "sort": page.sort,
        "sort_dir": "desc" if page.descending else "asc",
        "filters": {
            "bucket": filters.bucket or "",
            "exposure_class": filters.exposure_class or "",
            "approach": filters.approach or "",
            "method": filters.method or "",
            "worst_component": filters.worst_component or "",
            "status": status_param,
            "hide_immaterial": filters.hide_immaterial,
            "q": filters.query or "",
        },
        "options": reconciliation_view.forensic_filter_options(response),
        "signoff_progress": reconciliation_view.breaks_signoff_progress(
            response, decisions, current_fps
        ),
        "signoff_decision_count": len(decisions),
        "key_column": "_recon_key",
        "status_column": "signoff_status",
        "signoff_post_url": f"/reconciliation/{recon_id}/signoff",
        "clear_all_url": f"/reconciliation/{recon_id}/signoff/clear-all",
        "explorer_path": f"/reconciliation/{recon_id}/rows",
        "query_base": query_base,
        "loan_url_base": f"/reconciliation/{recon_id}/loan",
        "report_url": f"/reconciliation/{recon_id}"
        + ("?hide_immaterial=1" if filters.hide_immaterial else ""),
        "export_csv_url": f"/api/reconcile/export/csv?recon_id={recon_id}",
        "export_excel_url": f"/api/reconcile/export/excel?recon_id={recon_id}",
    }


def _reconciliation_loan(
    recon_id: str,
    response: ReconciliationResponse,
    detail: dict | None,
    decision: Decision | None = None,
    *,
    stale: bool = False,
) -> dict:
    """Build the single-loan forensic context (incl. any existing sign-off).

    ``stale`` is True when an existing decision no longer matches the row's current
    difference (it moved since sign-off) — the template warns and asks for re-review.

    ``detail`` is ``None`` on the UNRESOLVED page, where the key could not be
    matched to one reconciled row; the template then renders the explanation and
    the candidates instead of the driver chain. ``return_to`` / ``placement``
    default to the explorer and to no panel, so the sign-off error re-render (the
    other caller) keeps working untouched.
    """
    explorer = f"/reconciliation/{recon_id}/rows"
    return {
        "recon_id": recon_id,
        "framework": response.framework,
        "detail": detail,
        "decision": decision,
        "signoff_stale": stale,
        "signoff_post_url": f"/reconciliation/{recon_id}/signoff",
        "signoff_return_to": explorer,
        "signoff_error": None,
        "report_url": f"/reconciliation/{recon_id}",
        "explorer_url": explorer,
        "templates_url": f"/reconciliation/{recon_id}/templates",
        "return_to": explorer,
        "resolution": None,
        "placement": None,
    }


def _loan_placement(
    recon_id: str,
    response: ReconciliationResponse,
    resolved: reconciliation_view.KeyResolution,
) -> reconciliation_view.PlacementPanel:
    """The "where this exposure lands" panel, off the MEMOISED comparison.

    **This panel NEVER builds a comparison; it only reads one already memoised.**
    Arriving from a template cell is therefore free — the comparison the grid
    built is still held — and a cold arrival costs nothing at all, at any
    portfolio size.

    That is a deliberate reversal of the obvious design, and the reversal is
    driven by the whole-PAGE measurement rather than by ``build_recon`` in
    isolation. ``build_recon`` on an in-memory frame reads 372 ms at 10 legs and
    785 ms at 10,000, which looks like a rounding error. The page, which scans
    the results parquet the way production does, does not:

    ======  =========  =========  ==========
    legs    cold page  warm page  panel cost
    ======  =========  =========  ==========
     1,000      969 ms      23 ms     946 ms
    10,000    1,154 ms      18 ms   1,135 ms
    50,000    2,541 ms      22 ms   2,520 ms
    100,000   4,860 ms      24 ms   4,836 ms
    ======  =========  =========  ==========

    A 20 ms page became a 4.9 s page, growing linearly — and this project
    benchmarks to 1M exposures (the ``scale_1m`` marker), where the same slope is
    ~40 s. A build-on-demand panel is a page that hangs on exactly the books
    whose placement questions are most worth asking. Gating on the memo is
    bounded at every size, needs no threshold to tune, and SELF-HEALS: the
    "unavailable" panel links to the compare page, opening it builds the
    comparison, and coming back renders the panel populated.

    Three degraded paths, and none is a 500 or a silent blank:

    - No comparison is memoised. The panel says so and offers the one click that
      builds it. This is the common cold arrival.
    - The comparison CANNOT be built at all (no legacy ledger, no calculation, a
      framework mismatch). ``comparison_inputs`` already returns the typed reason
      with its remedy, and that reason is what the panel shows — checked FIRST,
      so a reconciliation with no second side gets the actionable mapping remedy
      rather than a link to a page that would only repeat it.
    - Reading the memoised comparison RAISES. It should not, but the loan
      forensic is not the page on which to find out with a 500, and the rest of
      it (the driver chain, the sign-off) is still correct and still useful.
    """
    recon_key = resolved.recon_key
    inputs = return_recon_view.comparison_inputs(response)
    if inputs.ours is None or inputs.theirs is None:
        return reconciliation_view.placement_panel(None, recon_key, reason=inputs.reason)
    # ``cached_comparison`` is the read-only half of ``build_comparison``: one
    # lookup that yields the object or nothing, so there is no "check, then
    # build" gap for the memo's own eviction to fall through.
    recon = return_recon_view.cached_comparison(recon_id)
    if recon is None:
        return reconciliation_view.placement_panel(None, recon_key, reason=_PLACEMENT_NOT_BUILT)
    try:
        return reconciliation_view.placement_panel(
            recon, recon_key, key_columns=resolved.key_columns
        )
    except Exception:
        logger.exception("loan placement panel: reading the comparison for %s failed", recon_id)
        return reconciliation_view.placement_panel(None, recon_key, reason=_PLACEMENT_BUILD_FAILED)


def _loan_return_to(request: Request, recon_id: str, return_to: str) -> str:
    """Where the loan page's breadcrumb and sign-off go back to.

    An explicit ``?return_to=`` wins — the same field the sign-off form already
    posts, so there is one mechanism and not two. It is what
    ``recon_templates.html``'s pair table now sends: that link carries the cell's
    own address, so the breadcrumb back to it is exact rather than inferred.

    The ``Referer`` fallback is kept and is NOT redundant. It is what makes the
    breadcrumb work from every OTHER entry point — the explorer's rows, the
    sign-off worklist, a hand-typed link — none of which appends the
    parameter, and a same-origin header is put through ``_same_origin_path``
    before it reaches the same ``_safe_return_to`` guard. The explicit parameter
    is an added signal, not a replacement for a guard.
    Anything that is not a relative ``/reconciliation/`` path falls back to the
    explorer, which is where this page pointed before.
    """
    fallback = f"/reconciliation/{recon_id}/rows"
    if return_to:
        return _safe_return_to(return_to, fallback)
    return _safe_return_to(_same_origin_path(request, request.headers.get("referer", "")), fallback)


def _same_origin_path(request: Request, url: str) -> str:
    """``/path?query`` of *url* when it is same-origin with *request*, else ``""``.

    A cross-origin referrer is DROPPED rather than reduced to its path: the point
    of honouring one is "you came from this cell of this app", and a foreign site
    linking at us says nothing about that. So is one that will not parse — see
    the ``ValueError`` branch, which is the difference between a fallback and a
    500 on an attacker-influenceable header.

    The origin test reads ``scheme OR netloc``, and the ``netloc`` half is the
    load-bearing one. Gating on ``scheme`` alone let a SCHEME-RELATIVE referrer
    (``//evil.example/reconciliation/x``) skip the test entirely — empty scheme —
    and be reduced to ``/reconciliation/x``, which is exactly what this docstring
    said could not happen. Measured, then fixed. The consequence was bounded (the
    result is a relative path on our own origin, so never an off-site link and
    never a ``javascript:`` URL — ``_safe_return_to`` rejects anything without a
    leading ``/reconciliation/``), and it granted no capability the explicit
    ``?return_to=`` does not already grant. It is fixed anyway: a guard that does
    not do what its own docstring claims is the more expensive defect.
    """
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        # A ``Referer`` that will not parse is, by definition, not same-origin,
        # so the fallback is the correct answer and not a workaround. Without
        # this the page 500s on an attacker-influenceable header: ``urlsplit``
        # raises ``ValueError: Invalid IPv6 URL`` for any unbalanced bracket in
        # the authority (``http://[::1``, ``http://]/x``, ``//[``, and six more
        # measured spellings), which is a denial of service on the loan forensic
        # reachable by anyone who can get a user to follow a link. Note the
        # catch is ``ValueError`` and not ``Exception``: ``UnicodeError`` (the
        # IDNA failure mode) subclasses it, so both are covered without
        # swallowing a programming error.
        logger.debug("loan breadcrumb: Referer could not be parsed, using the fallback")
        return ""
    base = urlsplit(str(request.base_url))
    if (parts.scheme or parts.netloc) and (parts.scheme, parts.netloc) != (
        base.scheme,
        base.netloc,
    ):
        return ""
    return f"{parts.path}?{parts.query}" if parts.query else parts.path


def _unresolved_loan(
    request: Request,
    recon_id: str,
    resolved: reconciliation_view.KeyResolution,
    destination: str,
) -> HTMLResponse:
    """The loan page for a key that resolved to no single reconciled row.

    Two outcomes, two status codes, because they are two different answers:
    ``300 Multiple Choices`` when the reference addresses SEVERAL reconciled rows
    (the page lists them and the analyst picks), and ``404`` when it addresses
    none. Both carry the reason naming the run's actual join key — the thing the
    old blanket "No reconciliation row matches that key." never said.
    """
    context = {
        "recon_id": recon_id,
        "framework": None,
        "detail": None,
        "decision": None,
        "signoff_stale": False,
        "signoff_error": None,
        "signoff_post_url": f"/reconciliation/{recon_id}/signoff",
        "signoff_return_to": destination,
        "report_url": f"/reconciliation/{recon_id}",
        "explorer_url": f"/reconciliation/{recon_id}/rows",
        "templates_url": f"/reconciliation/{recon_id}/templates",
        "return_to": destination,
        "loan_url_base": f"/reconciliation/{recon_id}/loan",
        "resolution": resolved,
        "placement": None,
    }
    return templates.TemplateResponse(
        request=request,
        name="recon_loan.html",
        context=_nav(context),
        status_code=300 if resolved.candidates else 404,
    )


def _reconciliation_templates(  # noqa: PLR0913 - the cell's address is the signature
    recon_id: str,
    response: ReconciliationResponse,
    *,
    template_id: str = "",
    sheet: str = "",
    predicate_key: str = "",
    money_column: str = "rwa_final",
    row_ref: str = "",
    col_ref: str = "",
    term: str = "",
    moved_from: str = "",
    moved_to: str = "",
    materiality: return_recon_view.Materiality = return_recon_view.DEFAULT_MATERIALITY,
) -> dict:
    """Build the template-compare context for one registered reconciliation.

    Both sides' template bundles are generated ONCE per ``recon_id`` and
    memoised (``build_comparison``) — a screen full of cells must not cost a
    generation per cell.

    BOTH coverage records are threaded, and ``theirs_coverage`` is the one that
    matters: without it every column the firm's mapping cannot populate reads as
    a MEASURED figure rather than as unavailable, because the generator really
    does print one (an injected all-null column sums to 0.00). The waterfall
    then reconciles and attributes the money to ``measurement`` — "same loans,
    different number" — which is the most misleading thing this page could say.
    They arrive together on ``ComparisonInputs`` so this call site cannot drop
    one by forgetting to look it up.

    A reconciliation with no projected legacy ledger degrades to an explanation
    with the remedy on it: there is no second side to compare a return against,
    which is a mapping gap the analyst can close, not an error.
    """
    inputs = return_recon_view.comparison_inputs(response)
    warnings = [f"[{e.code}] {e.message}" for e in response.errors]
    recon = (
        return_recon_view.build_comparison(
            recon_id,
            inputs.ours,
            inputs.theirs,
            ours_coverage=inputs.ours_coverage,
            theirs_coverage=inputs.theirs_coverage,
        )
        if inputs.ours is not None and inputs.theirs is not None
        else None
    )
    page = return_recon_view.template_page(
        recon,
        recon_id=recon_id,
        framework=response.framework or "",
        coverage=inputs.theirs_coverage,
        unavailable_reason=inputs.reason,
        warnings=warnings,
        template_id=template_id or None,
        sheet=sheet or None,
        row_ref=row_ref,
        col_ref=col_ref,
        term=term,
        predicate_key=predicate_key,
        money_column=money_column,
        moved_from=moved_from,
        moved_to=moved_to,
        materiality=materiality,
    )
    # The selector state, minus the selected cell — the grid's cell links append
    # their own row/col, so a click keeps the template, sheet, population,
    # pricing and materiality the analyst chose. ``term`` is deliberately NOT
    # here: it filters ONE cell's pair table, so carrying it onto the next cell
    # clicked would silently narrow a table the analyst never asked to narrow.
    # The waterfall rows append it themselves, and the loan breadcrumb built
    # from this base returns to the unfiltered cell, which is a superset.
    # ``moved_from`` / ``moved_to`` are out for the same reason and one more:
    # they address a cell of the MIGRATION matrix, so carrying them onto a
    # different population or a different price would list the legs of a pair
    # that matrix no longer has. The matrix cells append them themselves.
    selectors = {
        "template": page.selected.id if page.selected else "",
        "sheet": page.sheet or "",
        "group": page.matrix.predicate_key if page.matrix else "",
        "money": page.money_column,
        "materiality_abs": page.materiality.absolute,
        "materiality_pct": page.materiality.percent,
    }
    base_url = f"/reconciliation/{recon_id}"
    return {
        "page": page,
        "recon_id": recon_id,
        "base_url": base_url,
        "page_url": f"{base_url}/templates",
        "explorer_url": f"{base_url}/rows",
        "loan_url_base": f"{base_url}/loan",
        "query_base": urlencode({k: v for k, v in selectors.items() if v != ""}),
    }


# =============================================================================
# Private helpers
# =============================================================================


def _recon_decisions(recon_id: str) -> dict[str, Decision]:
    """Load the stored sign-off decisions for a run (empty if it has no workspace)."""
    workspace = get_recon_workspace(recon_id)
    return load_decisions(workspace.workspace_id) if workspace else {}


def _basis_value(basis: ReportingBasis | None) -> str | None:
    """The string value of a ``ReportingBasis`` (None passes through unchanged).

    The fingerprint / workspace-hash / form-state layers all store the basis as
    ``str | None`` (matching the response field), so the enum is rendered to its
    value at those boundaries and the two stay in lock-step.
    """
    return basis.value if basis is not None else None


def _parse_scope(
    reporting_entity: str, reporting_basis: str
) -> tuple[str | None, ReportingBasis | None, str | None]:
    """Resolve the optional reporting-scope form fields into typed values.

    Returns ``(entity, basis, error)``. Blank both is the unscoped path
    ``(None, None, None)``. An unrecognised basis, or an entity given with no
    basis, yields a friendly ``error`` string so the config-layer ``ValueError``
    never surfaces as a 500 — the caller re-renders the form with that message.
    """
    entity = reporting_entity.strip() or None
    raw_basis = reporting_basis.strip()
    basis: ReportingBasis | None = None
    if raw_basis:
        try:
            basis = ReportingBasis(raw_basis)
        except ValueError:
            return entity, None, f"Unknown reporting basis: {raw_basis!r}."
    if entity is not None and basis is None:
        return entity, None, "Select a reporting basis for the reporting entity."
    return entity, basis, None


def _safe_return_to(return_to: str, fallback: str) -> str:
    """Honour only a same-site relative reconciliation path; else the fallback.

    Guards the post-sign-off redirect against open-redirect: an absolute URL
    (``http://…``) or a protocol-relative ``//host`` never starts with
    ``/reconciliation/``, so it falls back to the explorer.

    The prefix test alone was WEAKER THAN THIS DOCSTRING, which claimed to
    constrain the target to the reconciliation subtree: ``/reconciliation/../..
    /evil`` passes it and every browser then resolves it to ``/evil``. Never an
    off-site link — it stays on our origin, so the worst case is a breadcrumb
    pointing at another page of our own app, which is no capability a user
    typing the URL lacks. Tightened anyway, because "the guard is weaker than
    its docstring" is the defect class, not the blast radius.

    So the target is also NORMALISED BEFORE the prefix is re-tested, and the
    normalisation runs on a decoded, forward-slashed copy — browsers resolve
    ``%2e%2e`` as a dot segment and (per WHATWG, for special schemes) treat
    ``\\`` as ``/``, so testing the raw string would leave both spellings open.
    Only the copy is normalised; the value returned is the caller's own string,
    so nothing is silently rewritten. No legitimate producer is affected: every
    one is ``/reconciliation/{id}``, ``…/rows`` or ``…/templates?…``, none of
    which carries a dot segment.

    TWO NEAR-MISSES THAT ARE DELIBERATELY KEPT, recorded because each is easy to
    "fix" wrongly later:

    - ``/reconciliation/%252e%252e/x`` is ACCEPTED and should be. A browser
      decodes it once, to the literal characters ``%2e%2e`` — not to a dot
      segment — so it addresses a path with a strange name inside the subtree.
      Decoding twice here to "catch" it would reject a legal target.
    - ``/reconciliation/\\evil.example/x`` is ACCEPTED and should be. Folding the
      backslash yields ``/reconciliation//evil.example/x``, whose leading
      ``/reconciliation`` makes the rest a PATH, not an authority — the
      ``//host`` hazard needs the ``//`` at the very start of the reference.
    """
    if not return_to.startswith("/reconciliation/"):
        return fallback
    probe = unquote(urlsplit(return_to).path).replace("\\", "/")
    if not posixpath.normpath(probe).startswith("/reconciliation/"):
        return fallback
    return return_to


def _signoff_done(
    is_ajax: bool,
    response: ReconciliationResponse,
    workspace_id_value: str,
    status: str,
    key: str,
    destination: str,
) -> Response:
    """Answer a successful sign-off: fresh-progress JSON for fetch, else a 303.

    The JSON payload carries the recomputed break-worklist burndown so the
    explorer's inline-accept script can update the counters in place without a
    second request — and without a full-page reload that would lose the scroll spot.
    """
    if not is_ajax:
        return RedirectResponse(url=destination, status_code=303)
    decisions = load_decisions(workspace_id_value)
    fps = reconciliation_view.current_fingerprints(response, decisions)
    progress = reconciliation_view.breaks_signoff_progress(response, decisions, fps)
    return JSONResponse({"status": status, "key": key, "progress": progress})


def _signoff_loan_error(
    request: Request,
    recon_id: str,
    response: ReconciliationResponse,
    workspace_id_value: str,
    key: str,
    message: str,
) -> HTMLResponse:
    """Re-render the loan forensic with a sign-off error callout (HTTP 400)."""
    detail = reconciliation_view.loan_detail(response, key)
    if detail is None:
        return _not_found(request, "No reconciliation row matches that key.")
    decision = load_decisions(workspace_id_value).get(key)
    context = _reconciliation_loan(recon_id, response, detail, decision)
    context["signoff_error"] = message
    return templates.TemplateResponse(
        request=request, name="recon_loan.html", context=_nav(context), status_code=400
    )


def _table(df: pl.DataFrame) -> dict:
    """Convert a DataFrame to a template-friendly ``{columns, rows}`` table."""
    clean = df.fill_nan(None)
    return {"columns": clean.columns, "rows": clean.to_dicts()}


def _class_chart_items(
    response: CalculationResponse,
) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    """(rwa_by_class, ead_by_class) item lists from the class summary."""
    lf = response.scan_summary_by_class()
    if lf is None:
        return [], []
    df = lf.collect().fill_nan(None)
    rwa = _items(df, "exposure_class", "total_rwa")
    ead = _items(df, "exposure_class", "total_ead")
    return rwa, ead


def _approach_chart_items(response: CalculationResponse) -> list[tuple[str, float]]:
    """RWA-by-approach item list from the approach summary."""
    lf = response.scan_summary_by_approach()
    if lf is None:
        return []
    return _items(lf.collect().fill_nan(None), "approach_applied", "total_rwa")


def _class_method_df(response: CalculationResponse) -> pl.DataFrame | None:
    """The class x method summary as a display-ready DataFrame (or ``None``).

    Feeds the results page's per-methodology "RWA by exposure class" and "EAD by
    exposure class" sections (built by ``method_split``). Returns ``None`` when
    the summary is unavailable (an older cache predating the frame) so the
    template falls back to the single combined chart.
    """
    lf = response.scan_summary_by_class_method()
    if lf is None:
        return None
    df = lf.collect().fill_nan(None)
    if not {"method", "exposure_class"} <= set(df.columns):
        return None
    return df


def _items(df: pl.DataFrame, label_col: str, value_col: str) -> list[tuple[str, float]]:
    """Build (label, value) tuples from two columns, tolerating absence.

    Non-finite (NaN / inf) values are dropped so a single poisoned IRB row
    cannot collapse the chart's bar scale (the bars are sized relative to the
    largest value). The underlying issue is surfaced as an aggregator error.
    """
    if label_col not in df.columns or value_col not in df.columns:
        return []
    items: list[tuple[str, float]] = []
    for row in df.sort(value_col, descending=True).to_dicts():
        raw = row[value_col]
        if raw is None:
            items.append((str(row[label_col]), 0.0))
            continue
        value = float(raw)
        if not math.isfinite(value):
            continue
        items.append((str(row[label_col]), value))
    return items


def _result_rows(response: CalculationResponse) -> list[dict]:
    """A small, display-ready sample of the exposure-level results."""
    lf = response.scan_results()
    available = [c for c in _RESULT_TABLE_COLS if c in lf.collect_schema().names()]
    if not available:
        return []
    df: pl.DataFrame = lf.select(available).head(100).collect().fill_nan(None)
    return df.to_dicts()


def _state_home() -> Path:
    """The per-user state home (env override, else ``~/.rwa_calc``).

    The same resolution the last-run form-state files use (``recon_state`` /
    ``calculator_state``), so the persisted run index and the run caches live
    beside them.
    """
    override = os.environ.get(STATE_DIR_ENV_VAR)
    return Path(override) if override else Path.home() / ".rwa_calc"


def _default_data_path() -> str:
    """Repo fixtures path when present (dev), else empty (installed)."""
    candidate = _APP_DIR.parents[3] / "tests" / "fixtures"
    return str(candidate) if candidate.exists() else ""


def _xlsxwriter_available() -> bool:
    """Whether xlsxwriter is importable (gates the Excel/COREP export options)."""
    return importlib.util.find_spec("xlsxwriter") is not None


def _clean_formats(raw: list[str] | None) -> list[str]:
    """Keep only known export formats, de-duplicated, in canonical order."""
    requested = set(raw or [])
    return [fmt for fmt in EXPORT_FORMATS if fmt in requested]


def _nav(extra: dict | None = None) -> dict:
    """Common template context (active nav handled in the template)."""
    context: dict = {"docs_url": "https://openafterhours.github.io/rwa_calculator/"}
    if extra:
        context.update(extra)
    return context


def _sw_tombstone_response() -> Response:
    """Serve the self-unregistering service-worker tombstone (see the constant)."""
    return Response(
        content=_TOMBSTONE_SERVICE_WORKER,
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


def _not_found(request: Request, message: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="not_found.html",
        context=_nav({"message": message}),
        status_code=404,
    )


def _bad_request(request: Request, message: str) -> HTMLResponse:
    """Render the lightweight error page with a 400 (e.g. an invalid sort column)."""
    return templates.TemplateResponse(
        request=request,
        name="not_found.html",
        context=_nav({"message": message}),
        status_code=400,
    )


if __name__ == "__main__":
    main()
