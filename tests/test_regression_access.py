"""Regression: who may reach what.

* every route of the service, called without a sign-in, is refused (401 / 403 / a redirect to the sign-in page),
  apart from the short list of public routes below; a new route that forgets its check fails here;
* the rights matrix: an account with one right opens its own part and gets 403 everywhere else.

When a route is added on purpose without a sign-in, add it to PUBLIC with the reason.
"""
import re
import sys
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import make_user, sign_in  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401

PUBLIC = {
    ("GET", "/health"), ("GET", "/ready"),                           # load balancer checks
    ("GET", "/login"), ("GET", "/server"),                           # the sign-in pages
    ("GET", "/api/branding"), ("GET", "/brand/logo"),                # name and logo on the sign-in page
    ("POST", "/api/server/logout"),                                  # signing out needs no sign-in
    ("GET", "/api/server/password-help"), ("POST", "/api/server/forgot-password"),
    ("POST", "/api/server/reset-password"),                          # needs the e-mailed code (400 without it)
    ("POST", "/api/server/recover"),                                 # a super admin's recovery code (400 without it)
    ("GET", "/api/server/account-request-help"), ("POST", "/api/server/account-requests"),   # "Request an account" on the sign-in page
}
# downloads are looked up by the caller's own sign-in or API key: without one nothing is found (404, nothing leaks)
NOT_FOUND_FOR_STRANGERS = {"/api/deliveries/{delivery_id}", "/api/deliveries/{delivery_id}/file",
                           "/admin", "/admin/"}            # signed out, /admin looks like a page that does not exist
REFUSED = {401, 403, 303, 307}


def _routes(app):
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                yield method, route


def _url(route: APIRoute) -> str:
    """A callable URL: path parameters filled in (numbers where a number is expected), required query values given."""
    path = route.path
    for field in route.dependant.path_params:
        number = field.field_info.annotation in (int, float)
        path = re.sub(r"\{" + field.name + r"(:path)?\}", "1" if number else "x", path)
    query = [f"{field.name}=x" for field in route.dependant.query_params if field.field_info.is_required()]
    return path + ("?" + "&".join(query) if query else "")


def test_every_route_refuses_a_caller_without_a_sign_in(client):  # noqa: F811
    client.cookies.clear()
    open_routes = []
    for method, route in _routes(client.app):
        if (method, route.path) in PUBLIC:
            continue
        status = client.request(method, _url(route), json={} if method != "GET" else None, follow_redirects=False).status_code
        allowed = REFUSED | ({404} if route.path in NOT_FOUND_FOR_STRANGERS else set())
        if status not in allowed:
            open_routes.append(f"{method} {route.path} -> {status}")
    assert open_routes == [], "routes that answer without a sign-in:\n" + "\n".join(open_routes)


def test_the_public_list_is_still_true(client):  # noqa: F811
    """Each PUBLIC route exists and really answers without a sign-in (so the list does not hide a removed route)."""
    known = {(method, route.path) for method, route in _routes(client.app)}
    assert PUBLIC <= known, PUBLIC - known
    client.cookies.clear()
    for method, path in PUBLIC:
        assert client.request(method, path, json={} if method != "GET" else None, follow_redirects=False).status_code not in (401, 403)


# what each part of the service is reached through (a page and its API)
PARTS = {
    "admin": [("/admin", "page"), ("/api/admin/users", "api"), ("/api/admin/logs", "api"), ("/api/admin/monitoring", "api"),
              ("/api/admin/api-keys", "api")],
    "designer": [("/designer", "page"), ("/api/admin/workspace", "api")],
    "query": [("/query", "page")],
    "server": [("/server", "page"), ("/api/server/repository", "api"), ("/api/server/schedules", "api")],
    "analytics": [("/analytics", "page"), ("/api/analytics/datasets", "api"), ("/api/analytics/dashboards", "api")],
    "runner": [("/reports", "page"), ("/generate/R1.csv", "api")],
}
# parts a right opens besides its own: Admin manages the workspace; the designer's dataset dialog lists saved queries
ALSO = {"admin": {"/api/admin/workspace", "/api/query/saved"}, "designer": {"/api/query/saved"}, "query": {"/api/query/saved"}}
EVERY_URL = sorted({url for urls in PARTS.values() for url, _ in urls} | {"/api/query/saved"})


@pytest.mark.parametrize("right", ["admin", "designer", "query", "views", "edit", "ai", "server", "analytics", "python", "pipelines", "runner", None])
def test_one_right_opens_only_its_own_part(client, right):  # noqa: F811
    name = f"user_{right or 'none'}"
    assert make_user(client, name, [right] if right else []).status_code == 200
    sign_in(client, name)
    mine = {url for url, _ in PARTS.get(right, [])} | ALSO.get(right, set())
    wrong = []
    for url in EVERY_URL:
        status = client.get(url, follow_redirects=False).status_code
        if (status == 200) != (url in mine):
            wrong.append(f"{url} -> {status} (expected {'200' if url in mine else '403'})")
        elif url not in mine and status != 403:
            wrong.append(f"{url} -> {status} (expected 403)")
    assert wrong == [], f"right {right!r}:\n" + "\n".join(wrong)
    # every signed-in account has its home page and its own details
    assert client.get("/home").status_code == 200
    assert client.get("/api/server/me").json()["rights"] == ([right] if right else [])


def test_super_admin_opens_everything(client):  # noqa: F811
    assert make_user(client, "boss", [], super_admin=True).status_code == 200
    sign_in(client, "boss")
    closed = [url for url in EVERY_URL if client.get(url, follow_redirects=False).status_code != 200]
    assert closed == []


def test_taking_a_right_away_closes_its_part_at_once(client):  # noqa: F811
    from test_access_rights import ADMIN_HEADERS
    make_user(client, "sam", ["server", "runner"])
    sign_in(client, "sam")
    assert client.get("/api/server/repository").status_code == 200
    assert client.put("/api/admin/users/sam", headers=ADMIN_HEADERS, json={"rights": ["runner"]}).status_code == 200
    assert client.get("/api/server/repository").status_code in (401, 403)    # the same sign-in, no new login needed


def test_a_failed_last_used_note_does_not_fail_the_report(client, monkeypatch):  # noqa: F811
    """Noting when an API key was last used is bookkeeping: when that write fails (a locked file, a database
    hiccup), the report still runs."""
    from backend.app.db import people
    from backend.app.security import api_keys
    from test_access_rights import ADMIN_HEADERS
    made = client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Site", "folders": ["General"]}).json()

    def locked(*_a, **_k):
        raise PermissionError("[WinError 5] Access is denied: api_keys.tmp -> api_keys.json")
    monkeypatch.setattr(people, "touch_key", locked)
    api_keys._last_touch.clear()
    client.cookies.clear()
    assert client.get("/generate/R1.csv", headers={"X-API-Key": made["secret"]}).status_code == 200
