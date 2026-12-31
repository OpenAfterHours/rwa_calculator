"""
The dashboard application — the routes, the middleware and the static files.

Pipeline position:
    serve()  ->  create_app(workspace)  ->  Starlette  ->  dash.pages handlers

Key responsibilities:
- Assemble the pages each part of the dashboard contributes into one app,
  the progress page of long work among them.
- Guard browser and MCP routes with their respective session credentials and
  apply the host and origin checks to both.
- Answer an unknown address with the dashboard's own page, not a stack trace.

References:
- Starlette: applications, routing, middleware, static files
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from rwa_filer.dash import (
    compare_pages,
    filing_pages,
    home_pages,
    investigate_pages,
    pages,
    referee_pages,
    reference_pages,
    task_pages,
)
from rwa_filer.dash.context import PROGRESS_AFTER_SECONDS, STATIC_DIR, DashContext
from rwa_filer.dash.security import LOOPBACK_HOSTS, AgentGate, SameOriginGate, SessionGate

if TYPE_CHECKING:
    from collections.abc import Sequence

    from starlette.requests import Request
    from starlette.responses import Response

    from rwa_filer.dash.workspace import Workspace


def create_app(
    workspace: Workspace,
    *,
    token: str | None = None,
    mcp_token: str | None = None,
    allowed_hosts: Sequence[str] = LOOPBACK_HOSTS,
    progress_after: float = PROGRESS_AFTER_SECONDS,
) -> Starlette:
    """The dashboard over ``workspace``.

    Args:
        workspace: The returns this session opens, and where its files live.
        token: The session token every request must carry; ``None`` leaves the
            app open (tests, or an app mounted inside one that checks itself).
        mcp_token: The separate bearer credential for the optional agent endpoint.
        allowed_hosts: The ``Host`` headers answered — the loopback names unless
            the server was bound elsewhere on purpose.
        progress_after: Seconds a form that starts long work — opening,
            re-validating or building a return — waits for it before sending
            the person to its progress page.
    """
    context = DashContext(workspace, progress_after=progress_after, mcp_token=mcp_token)
    agent_routes = []
    lifespan = None
    if mcp_token is not None:
        from rwa_filer.agent import review_server

        agent = review_server(workspace).streamable_http_app()
        agent_routes.append(
            Route(
                "/mcp",
                endpoint=agent,
                name="mcp",
                middleware=[Middleware(AgentGate, token=mcp_token), Middleware(SameOriginGate)],
            )
        )
        lifespan = agent.router.lifespan_context

    async def not_found(request: Request, exc: Exception) -> Response:
        detail = exc.detail if isinstance(exc, HTTPException) else "Not found."
        return context.render(request, "error.html", status_code=404, message=detail)

    browser = Mount(
        "/",
        routes=[
            *home_pages.routes(context),
            *pages.routes(context),
            *investigate_pages.routes(context),
            *filing_pages.routes(context),
            *compare_pages.routes(context),
            *referee_pages.routes(context),
            *reference_pages.routes(context),
            *task_pages.routes(context),
            Mount("/static", StaticFiles(directory=STATIC_DIR), name="static"),
        ],
        middleware=[Middleware(SessionGate, token=token), Middleware(SameOriginGate)],
    )
    return Starlette(
        routes=[*agent_routes, browser],
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts))],
        exception_handlers={404: not_found},
        lifespan=lifespan,
    )
