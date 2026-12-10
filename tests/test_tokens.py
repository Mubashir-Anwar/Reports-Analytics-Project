"""Access token + refresh token (security/tokens.py): short access cookie, rotation, reuse = theft, sign-out."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.security import tokens  # noqa: E402
from test_workspace_and_server import client, setup_login  # noqa: E402,F401


def cookie(response, name):
    return next((value for key, value in response.cookies.items() if key == name), None)


def expire_access(client):
    """What the browser does when rs_session's max-age is over."""
    client.cookies.delete("rs_session")


def test_sign_in_gives_a_short_access_token_and_a_refresh_token(client, tmp_path):
    response = setup_login(client)
    assert response.status_code == 200
    headers = response.headers.get_list("set-cookie")
    access = next(h for h in headers if h.startswith("rs_session="))
    refresh = next(h for h in headers if h.startswith("rs_refresh="))
    assert "Max-Age=900" in access and "HttpOnly" in access and "SameSite=strict" in access
    assert "Max-Age=28800" in refresh and "HttpOnly" in refresh
    raw = cookie(response, "rs_refresh")
    from backend.app.db import entities as ent
    rows = ent.get_entities().find(ent.REFRESH_TOKENS)
    assert len(rows) == 1 and raw not in json.dumps(rows)            # only the SHA-256 is kept
    assert not [p for p in tmp_path.rglob("*.json") if raw in p.read_text(encoding="utf-8")]


def test_an_expired_access_token_is_refreshed_on_the_next_request(client):
    setup_login(client)
    first_refresh = client.cookies.get("rs_refresh")
    expire_access(client)
    me = client.get("/api/server/me")
    assert me.status_code == 200 and me.json()["username"] == "setup_admin"
    assert cookie(me, "rs_session") and cookie(me, "rs_refresh") not in (None, first_refresh)    # rotated
    expire_access(client)
    page = client.get("/query", follow_redirects=False)              # pages too: no trip to the sign-in page
    assert page.status_code == 200


def test_a_used_refresh_token_coming_back_later_ends_the_session(client, monkeypatch):
    setup_login(client)
    stolen = client.cookies.get("rs_refresh")
    expire_access(client)
    assert client.get("/api/server/me").status_code == 200         # the real browser refreshes
    monkeypatch.setattr(tokens, "REUSE_GRACE_SECONDS", 0)
    client.cookies.clear()
    client.cookies.set("rs_refresh", stolen)
    replay = client.get("/api/server/me")
    assert replay.status_code == 401
    assert 'rs_refresh=""' in replay.headers.get("set-cookie", "") or "rs_refresh=;" in replay.headers.get("set-cookie", "") \
        or "Max-Age=0" in replay.headers.get("set-cookie", "")
    assert tokens.sessions_of("setup_admin") == []                   # the real browser's newer token is gone too


def test_two_parallel_requests_with_the_same_old_cookie_both_work(client):
    setup_login(client)
    old = client.cookies.get("rs_refresh")
    expire_access(client)
    assert client.get("/api/server/me").status_code == 200
    client.cookies.clear()
    client.cookies.set("rs_refresh", old)                            # the second request was sent at the same moment
    second = client.get("/api/server/me")
    assert second.status_code == 200 and cookie(second, "rs_refresh") is None   # access only, no second rotation


def test_sign_out_ends_the_refresh_token(client):
    setup_login(client)
    refresh = client.cookies.get("rs_refresh")
    assert client.post("/api/server/logout", json={}).status_code == 200
    client.cookies.clear()
    client.cookies.set("rs_refresh", refresh)
    assert client.get("/api/server/me").status_code == 401
    assert client.get("/query", follow_redirects=False).status_code == 303


def test_a_new_session_version_refuses_the_refresh_token(client):
    setup_login(client)
    from backend.app.db.people import find_user, put_user
    user = find_user("setup_admin")
    user["sessionVersion"] = int(user.get("sessionVersion", 0)) + 1     # Sign out everywhere / new password
    put_user(user)
    expire_access(client)
    assert client.get("/api/server/me").status_code == 401
    assert tokens.sessions_of("setup_admin") == []


def test_unknown_or_huge_refresh_tokens_are_refused(client):
    client.cookies.set("rs_refresh", "x" * 5000)
    assert client.get("/api/server/me").status_code == 401
    client.cookies.set("rs_refresh", "not-a-token")
    assert client.get("/api/server/me").status_code == 401
    assert client.post("/api/server/refresh", json={}).status_code == 401


def test_an_access_token_about_to_run_out_is_refreshed_before_it_does(client):
    """Found by tools/stress_test.py: still good in the middleware, run out in the handler → 401 under load."""
    from backend.app.security.users import make_session_cookie, read_session_cookie
    setup_login(client)
    nonce = read_session_cookie(client.cookies.get("rs_session"))["n"]
    from backend.app.db.people import find_user
    version = int(find_user("setup_admin").get("sessionVersion", 0))
    refresh = client.cookies.get("rs_refresh")
    client.cookies.clear()
    client.cookies.set("rs_session", make_session_cookie("setup_admin", version, nonce, seconds=5))   # 5 s left of 15 min
    client.cookies.set("rs_refresh", refresh)
    me = client.get("/api/server/me")
    assert me.status_code == 200 and cookie(me, "rs_session") and cookie(me, "rs_refresh") not in (None, refresh)
    assert tokens.needs_refresh(cookie(me, "rs_session")) is False             # a full new access token
