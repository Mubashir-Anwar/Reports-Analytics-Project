"""The application factory (formerly make_app())."""
from __future__ import annotations

import logging
import os
import secrets
import time
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from backend.app import overload
from backend.app.constants import SERVICE_VERSION, SESSION_COOKIE
from backend.app.context import create_context
from backend.app.logs import HTTP_LOG
from backend.app.offload import ThreadedRoute
from backend.app.routers import (
    accounts,
    admin_tools,
    ai as ai_router,
    analytics,
    api_keys,
    automations as automations_router,
    cluster_capacity,
    connections,
    deliveries,
    deploy_record as deploy_record_router,
    designer,
    embed,
    flows as flows_router,
    generate,
    home,
    jobs,
    monitoring,
    pages,
    public_api,
    query_workspace,
    report_layouts,
    repository,
    saved_queries,
    server_logs,
    server_portal,
    system,
    team,
    users,
    workspace,
)
from backend.app.security import audit_trail
from backend.app.security.access import client_address, enabled_areas, management_ip_allowed, path_area
from backend.app.security.headers import BodyLimit, add_security_headers, is_https, set_session_cookies, too_large
from backend.app.security.tokens import REFRESH_COOKIE, needs_refresh
from backend.app.services import versions
from backend.app.services.request_log import RequestLog
from backend.app.traffic import TrafficGuard


def use_cookie(request: Request, name: str, value: str) -> None:
    """Let the rest of this request see a new cookie value (the refreshed access token)."""
    jar = dict(request.cookies)
    jar[name] = value
    header = "; ".join(f"{key}={item}" for key, item in jar.items()).encode("latin-1")
    request.scope["headers"] = [(k, v) for k, v in request.scope["headers"] if k != b"cookie"] + [(b"cookie", header)]
    request.__dict__.pop("_cookies", None)


def make_app() -> FastAPI:
    """Build the FastAPI application: shared context, the app with its middleware, then every router."""
    ctx = create_context()
    docs_on = ctx.docs_on
    lifespan = ctx.lifespan
    ui_directory = ctx.ui_directory
    app = FastAPI(
        title="Analysis API", version=SERVICE_VERSION, lifespan=lifespan,
        docs_url="/docs" if docs_on else None, redoc_url="/redoc" if docs_on else None,
        openapi_url="/openapi.json" if docs_on else None,
    )
    # async handlers run in worker threads: one long export must not freeze every other request
    app.router.route_class = ThreadedRoute
    # every request is recorded in the system database (Report Server → Logs → Requests)
    ctx.request_log = RequestLog(lambda request: ctx.caller_identity(request))
    app.state.ctx = ctx  # tests and tools reach the shared context (e.g. the job runner) here
    app.mount("/assets", StaticFiles(directory=str(ui_directory)), name="assets")

    def signed_in_or_token(request: Request) -> bool:
        if ctx.current_session(request) is not None:
            return True
        expected = os.getenv("REPORTING_ADMIN_TOKEN", "")
        provided = request.headers.get("X-Admin-Token", "")
        return bool(expected and provided and secrets.compare_digest(provided, expected))

    def _audit_change(request: Request, body: bytes) -> None:
        route = request.scope.get("route")
        found = audit_trail.describe(request.method, getattr(route, "path", ""), dict(request.path_params), body)
        if found:
            action, target, details = found
            ctx.audit_event(request, action, target, details)

    @app.middleware("http")
    async def access_policy_and_request_log(request: Request, call_next):
        """Per-path deployment policy (areas switched off, management IP allowlist) and one log line per request."""
        started = time.monotonic()
        path = request.url.path
        # the access token is over but a refresh token came: rotate it before anything reads the session
        refreshed = None
        if (REFRESH_COOKIE in request.cookies and not path.startswith("/assets/")
                and needs_refresh(request.cookies.get(SESSION_COOKIE, ""))):
            refreshed = await run_in_threadpool(ctx.refresh_session, request)
            if refreshed and refreshed.get("access"):
                use_cookie(request, SESSION_COOKIE, refreshed["access"])
        area = path_area(path)
        client = client_address(request)
        current_areas = enabled_areas()
        blocked: Response | None = None
        if area in ("runner", "admin", "designer", "server", "analytics", "docs") and area not in current_areas:
            blocked = JSONResponse({"detail": "Not Found"}, status_code=404)
        elif area == "management-api" and not current_areas & {"admin", "designer"}:
            blocked = JSONResponse({"detail": "Not Found"}, status_code=404)
        elif area in ("admin", "designer", "management-api") and not management_ip_allowed(client):
            HTTP_LOG.warning("Management access refused for %s from %s (not in REPORTING_ADMIN_ALLOWED_IPS)", path, client)
            blocked = JSONResponse({"detail": "Access from this network address is not allowed"}, status_code=403)
        if blocked is None and area == "docs" and not signed_in_or_token(request):
            # the API map lists every endpoint: signed-in users (or the admin token) only
            blocked = (JSONResponse({"detail": "Sign in to read the API description"}, status_code=401)
                       if path.endswith(".json") else
                       RedirectResponse(url=f"/login?next={quote(path, safe='')}", status_code=303))
        if blocked is None:
            blocked = too_large(request)
        # This middleware runs on the event loop, which every request shares: storage reads and writes (the revision
        # check, the audit event) go to a worker thread. Found by tools/sanity_test.py load: done here, each one
        # stopped every other request for its database round trip, and 100 users got ~10 answers a second.
        if (blocked is None and not path.startswith("/assets/")
                and time.monotonic() - ctx.state.get("revision_checked", 0.0) >= versions.REFRESH_EVERY_SECONDS):
            await run_in_threadpool(ctx.refresh_if_changed)  # another instance may have published or deleted reports
        audited_body = b""
        if blocked is None and request.method in ("POST", "PUT", "DELETE") and path.startswith("/api/"):
            audited_body = await request.body()      # kept for the audit target (folder path, report id); never stored whole
        shed = overload.admit(path, request.method) if blocked is None else None
        if shed is not None:                 # memory or heavy requests over the line: answer now, start nothing
            HTTP_LOG.warning("Busy: %s %s refused (%s)", request.method, path, shed["detail"])
            blocked = JSONResponse({"detail": shed["detail"], "busy": True}, status_code=shed["status"],
                                   headers={"Retry-After": str(shed["retryAfter"])})
            admitted = False
        else:
            admitted = blocked is None
        if blocked is not None:
            response = blocked
        else:
            try:
                response = await call_next(request)
            except Exception:
                HTTP_LOG.exception("Unhandled error on %s %s", request.method, path)
                raise
            finally:
                if admitted:
                    overload.leave(path, request.method)
            if response.status_code < 400 and request.method in ("POST", "PUT", "DELETE"):
                await run_in_threadpool(_audit_change, request, audited_body)
        if refreshed:
            if refreshed.get("access"):
                set_session_cookies(response, refreshed["access"], refreshed.get("refresh"), refreshed["accessSeconds"],
                                    refreshed["refreshSeconds"], is_https(request) or os.getenv("REPORTING_SECURE_COOKIES", "false").strip().lower() == "true")
            else:
                response.delete_cookie(REFRESH_COOKIE, path="/")
        add_security_headers(request, response)
        duration = int((time.monotonic() - started) * 1000)
        if not path.startswith("/assets/") or response.status_code >= 400:
            status = response.status_code
            # 503 = a MongoDB/data source problem, already explained in its own log line; 500 = a real bug.
            level = logging.ERROR if status >= 500 and status != 503 else logging.WARNING if status >= 400 and status != 404 else logging.INFO
            HTTP_LOG.log(level, "%s %s -> %s in %d ms (client %s)", request.method, path, response.status_code, duration, client)
        try:
            length = response.headers.get("content-length")
            ctx.request_log.record(request, response.status_code, duration, client, int(length) if length and length.isdigit() else None)
        except Exception:  # noqa: BLE001 - recording must never break a request
            HTTP_LOG.exception("Could not record the request")
        return response

    app.add_middleware(BodyLimit)
    app.add_middleware(TrafficGuard)                    # added last = the first to see a request

    # every area's endpoints; registration order = route matching order (same as the old make_app())
    pages.register(app, ctx)
    home.register(app, ctx)
    designer.register(app, ctx)
    repository.register(app, ctx)
    connections.register(app, ctx)
    workspace.register(app, ctx)
    server_portal.register(app, ctx)
    jobs.register(app, ctx)
    users.register(app, ctx)
    accounts.register(app, ctx)
    api_keys.register(app, ctx)
    automations_router.register(app, ctx)
    flows_router.register(app, ctx)
    system.register(app, ctx)
    deploy_record_router.register(app, ctx)
    cluster_capacity.register(app, ctx)
    generate.register(app, ctx)
    public_api.register(app, ctx)
    embed.register(app, ctx)
    admin_tools.register(app, ctx)
    monitoring.register(app, ctx)
    analytics.register(app, ctx)
    deliveries.register(app, ctx)
    server_logs.register(app, ctx)
    team.register(app, ctx)
    query_workspace.register(app, ctx)
    ai_router.register(app, ctx)
    saved_queries.register(app, ctx)
    report_layouts.register(app, ctx)
    return app
