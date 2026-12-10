"""Browser security headers and the request size limit (production hardening).

* Every response: X-Content-Type-Options, Referrer-Policy, Permissions-Policy, X-Frame-Options (SAMEORIGIN: the
  designer previews PDFs in a frame of its own page).
* HTML pages: a Content-Security-Policy that allows only this site's own scripts (the React build has no inline
  script), inline styles, data:/blob: images and blob: frames (PDF preview). XML and SVG answers get it too (a browser
  can run a script inside them). /docs and /redoc (signed in only) load their viewer from one CDN: their policy allows
  that CDN and nothing else, and the page may call only this site.
* HTTPS (directly, or X-Forwarded-Proto from a trusted proxy): Strict-Transport-Security when REPORTING_HSTS=true.
* Request bodies larger than REPORTING_MAX_BODY_MB (default 25) are refused with 413 before they are read."""
from __future__ import annotations

import os
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from backend.app.security.access import _in_networks, _parse_networks

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self'; frame-src 'self' blob:; object-src 'none'; base-uri 'self'; "
       "form-action 'self'; frame-ancestors 'self'")
DOCS_PATHS = ("/docs", "/redoc")
DOCS_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
            "font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: https://fastapi.tiangolo.com https://cdn.redoc.ly; "
            "connect-src 'self'; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
ACTIVE_TYPES = ("text/html", "application/xhtml+xml", "image/svg+xml", "application/xml", "text/xml")


def max_body_bytes() -> int:
    from backend.app import limits  # noqa: PLC0415
    if "REPORTING_MAX_BODY_MB" in limits.saved():           # set in Admin → Limits (whole MB)
        return int(limits.value("REPORTING_MAX_BODY_MB")) * 1024 * 1024
    try:                                                     # the environment may give part of a MB, e.g. 0.5
        return int(float(os.getenv("REPORTING_MAX_BODY_MB", "25")) * 1024 * 1024)
    except ValueError:
        return 25 * 1024 * 1024


def too_large(request: Request) -> JSONResponse | None:
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > max_body_bytes():
        return JSONResponse({"detail": f"The request is larger than {max_body_bytes() // (1024 * 1024)} MB"}, status_code=413)
    return None


class BodyLimit:
    """ASGI middleware: the limit of too_large() for a body that does not say its size ("Transfer-Encoding: chunked").
    Such a body is read here, counted, and handed on when it ends within the limit; one that does not is answered with 413
    and no more of it is asked for. (A body with a Content-Length cannot be longer than that: the HTTP server sees to it.)"""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or any(name == b"content-length" for name, _value in scope["headers"]):
            await self.app(scope, receive, send)
            return
        messages, size, limit = [], 0, 0
        while True:
            message = await receive()
            messages.append(message)
            size += len(message.get("body") or b"")
            if size > 65_536:                        # nearly every body is smaller: the setting is not even looked up
                limit = limit or max_body_bytes()
                if size > limit:
                    answer = JSONResponse({"detail": f"The request is larger than {limit // (1024 * 1024)} MB"}, status_code=413,
                                          headers={"Connection": "close"})
                    await answer(scope, receive, send)
                    return
            if message["type"] != "http.request" or not message.get("more_body"):
                break
        waiting = iter(messages)

        async def again() -> Any:
            message = next(waiting, None)
            return message if message is not None else await receive()
        await self.app(scope, again, send)


def is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    proxies = _parse_networks(os.getenv("REPORTING_TRUSTED_PROXIES", ""), "REPORTING_TRUSTED_PROXIES")
    direct = request.client.host if request.client else ""
    return bool(proxies) and _in_networks(direct, proxies) and request.headers.get("x-forwarded-proto", "").lower() == "https"


def add_security_headers(request: Request, response: Response) -> Response:
    headers = response.headers
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("Referrer-Policy", "same-origin")
    own_policy = headers.get("Content-Security-Policy", "")
    if "frame-ancestors" not in own_policy or "frame-ancestors 'self'" in own_policy:
        headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    if response.headers.get("content-type", "").startswith(ACTIVE_TYPES):
        headers.setdefault("Content-Security-Policy", DOCS_CSP if request.url.path.startswith(DOCS_PATHS) else CSP)
    if os.getenv("REPORTING_HSTS", "false").strip().lower() == "true" and is_https(request):
        headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


def set_session_cookies(response: Any, access: str, refresh: str | None, access_seconds: int, refresh_seconds: int,
                        secure: bool) -> None:
    """The access token (rs_session) and, when there is a new one, the refresh token (rs_refresh): httpOnly,
    SameSite=Strict, Secure on HTTPS (security/tokens.py)."""
    from backend.app.constants import SESSION_COOKIE  # noqa: PLC0415
    from backend.app.security.tokens import REFRESH_COOKIE  # noqa: PLC0415
    response.set_cookie(SESSION_COOKIE, access, max_age=access_seconds, httponly=True, samesite="strict", secure=secure, path="/")
    if refresh:
        response.set_cookie(REFRESH_COOKIE, refresh, max_age=refresh_seconds, httponly=True, samesite="strict", secure=secure,
                            path="/")
