"""Access token + refresh token for browser sign-in.

Signing in gives the browser two httpOnly, SameSite=Strict cookies:

* rs_session  - the ACCESS token: signed (HMAC-SHA256), says who and which session, and lives only
                REPORTING_ACCESS_MINUTES (default 15). Every request checks it without a database read
                (only the revoked list, cached for 2 s).
* rs_refresh  - the REFRESH token: 32 random bytes. The server keeps only its SHA-256 (meta/refresh-tokens.json,
                in the system database, so every instance sees it). It lives as long as the session
                (REPORTING_SESSION_HOURS, default 8) and is used once.

When the access token is over, the next request (a page or an API call) brings the refresh token: the server
checks it, gives a new access token and a NEW refresh token (rotation) and marks the old one used. The browser never
sees a sign-in page while the session lasts, and the page code needs no change.

A used refresh token that comes back later than REUSE_GRACE_SECONDS means it was copied: the whole session
(its "family", the session id `n` both tokens carry) is ended on every instance and the event is audited.
Within the grace, two requests sent at the same moment with the same old cookie both get an access token, so
parallel calls of one page never sign a user out.

Signing out, a new password, switching an account off or "Sign out everywhere" (sessionVersion + 1) end the
refresh tokens too.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
from typing import Any

from backend.app.storage.store import get_store

REFRESH_COOKIE = "rs_refresh"
KEY = "meta/refresh-tokens.json"
REUSE_GRACE_SECONDS = 30
_LOCK = threading.Lock()


def access_lifetime_seconds() -> int:
    """REPORTING_ACCESS_MINUTES (1-60, default 15), never longer than the session itself."""
    from backend.app.security.users import session_lifetime_seconds  # noqa: PLC0415
    try:
        minutes = float(os.getenv("REPORTING_ACCESS_MINUTES", "15"))
    except ValueError:
        minutes = 15
    return int(min(max(1.0, min(minutes, 60.0)) * 60, session_lifetime_seconds()))


def refresh_early_seconds() -> int:
    """Refresh this long BEFORE the access token is over (the last quarter of its life, at most 2 minutes).

    Found by tools/stress_test.py: a request whose token was still good when the middleware looked at it had run out
    by the time its handler read it (a few hundred ms later, under load) and got 401 / the sign-in page."""
    return max(1, min(120, access_lifetime_seconds() // 4))


def needs_refresh(access_cookie: str) -> bool:
    """No access token, a bad one, or one in its last refresh_early_seconds()."""
    from backend.app.security.users import read_session_cookie  # noqa: PLC0415
    body = read_session_cookie(access_cookie)
    return body is None or int(body.get("exp", 0)) - time.time() < refresh_early_seconds()


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> float:
    return time.time()


def _load(store: Any) -> dict[str, dict[str, Any]]:
    data = store.read_json(KEY) or {}
    now = _now()
    return {key: item for key, item in data.items() if isinstance(item, dict) and item.get("exp", 0) > now}


def issue(username: str, version: int, family: str, lifetime_seconds: float) -> str:
    """A new refresh token for the session `family` (the session id). Returns the token (only its hash is kept)."""
    token = secrets.token_urlsafe(32)
    with _LOCK:
        store = get_store()
        data = _load(store)
        data[_digest(token)] = {"u": username, "v": int(version), "n": family, "exp": _now() + lifetime_seconds,
                                "at": _now()}
        store.write_json(KEY, data)
    return token


def rotate(token: str) -> dict[str, Any]:
    """Use a refresh token once.

    {"ok": True, "u", "v", "n", "exp", "refresh": new token or None (a parallel request inside the grace)}
    {"ok": False, "reason": "unknown" | "reused", "u"?, "n"?}
    """
    if not token or len(token) > 200:
        return {"ok": False, "reason": "unknown"}
    key = _digest(token)
    with _LOCK:
        store = get_store()
        data = _load(store)
        item = data.get(key)
        if item is None:
            return {"ok": False, "reason": "unknown"}
        if item.get("usedAt"):
            if _now() - float(item["usedAt"]) <= REUSE_GRACE_SECONDS:
                return {"ok": True, "u": item["u"], "v": item["v"], "n": item["n"], "exp": item["exp"], "refresh": None}
            family = item["n"]
            store.write_json(KEY, {k: v for k, v in data.items() if v.get("n") != family})
            return {"ok": False, "reason": "reused", "u": item["u"], "n": family}
        fresh = secrets.token_urlsafe(32)
        item["usedAt"] = _now()
        data[_digest(fresh)] = {"u": item["u"], "v": item["v"], "n": item["n"], "exp": item["exp"], "at": _now()}
        store.write_json(KEY, data)
    return {"ok": True, "u": item["u"], "v": item["v"], "n": item["n"], "exp": item["exp"], "refresh": fresh}


def forget_family(family: str) -> int:
    """End every refresh token of one session (sign-out). Returns how many were removed."""
    if not family:
        return 0
    with _LOCK:
        store = get_store()
        data = _load(store)
        kept = {k: v for k, v in data.items() if v.get("n") != family}
        store.write_json(KEY, kept)
    return len(data) - len(kept)


def sessions_of(username: str) -> list[dict[str, Any]]:
    """The live sessions (families) of a user: [{n, since, until}] - for monitoring and tests."""
    found: dict[str, dict[str, Any]] = {}
    for item in _load(get_store()).values():
        if str(item.get("u", "")).casefold() == username.casefold() and not item.get("usedAt"):
            found[item["n"]] = {"n": item["n"], "since": item.get("at"), "until": item.get("exp")}
    return list(found.values())
