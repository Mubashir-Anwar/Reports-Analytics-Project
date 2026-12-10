"""Access token + refresh token for browser sign-in.

Signing in gives the browser two httpOnly, SameSite=Strict cookies:

* rs_session  - the ACCESS token: signed (HMAC-SHA256), says who and which session, and lives only
                REPORTING_ACCESS_MINUTES (default 15). Every request checks it without a database read
                (only the revoked list, cached for 2 s).
* rs_refresh  - the REFRESH token: 32 random bytes. The server keeps only its SHA-256 (one row of
                refresh_tokens in the system database, so every instance sees it). It lives as long as the session
                (REPORTING_SESSION_HOURS, default 8) and is used once.

When the access token is over, the next request (a page or an API call) brings the refresh token: the server
checks it, gives a new access token and a NEW refresh token (rotation) and marks the old one used. The browser never
sees a sign-in page while the session lasts, and the page code needs no change.

Of two instances that get the same token at the same moment one rotates it: "used" is a claim only one can take
(shared_state.claim_once). One row per token, so a sign-in on one instance never overwrites a sign-in on another.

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
import time
from typing import Any

from backend.app.security import shared_state
from backend.app.storage.store import get_store

REFRESH_COOKIE = "rs_refresh"
OLD_KEY = "meta/refresh-tokens.json"         # the document of earlier versions: its tokens still work, once
REUSE_GRACE_SECONDS = 30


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


def _db():
    from backend.app.db import entities as ent  # noqa: PLC0415
    return ent.get_entities(), ent.REFRESH_TOKENS


def _keep(token: str, username: str, version: int, family: str, until_ms: int) -> None:
    db, entity = _db()
    db.put(entity, {"id": _digest(token), "username": username, "version": int(version), "family": family,
                    "at": int(_now() * 1000), "until": until_ms})


def issue(username: str, version: int, family: str, lifetime_seconds: float) -> str:
    """A new refresh token for the session `family` (the session id). Returns the token (only its hash is kept)."""
    token = secrets.token_urlsafe(32)
    _keep(token, username, version, family, int((_now() + lifetime_seconds) * 1000))
    _sweep()
    return token


_SWEPT = [float("-inf")]


def _sweep() -> None:
    """Expired tokens are deleted, once in ten minutes."""
    if time.monotonic() - _SWEPT[0] < 600:
        return
    _SWEPT[0] = time.monotonic()
    db, entity = _db()
    db.delete_below(entity, "until", int(time.time() * 1000))


def _find(key: str) -> dict[str, Any] | None:
    db, entity = _db()
    row = db.get(entity, key)
    if row is not None:
        return row if row["until"] > _now() * 1000 else None
    old = (get_store().read_json(OLD_KEY) or {}).get(key)           # a sign-in from before the update
    if isinstance(old, dict) and old.get("exp", 0) > _now() and not old.get("usedAt"):
        return {"username": old["u"], "version": old["v"], "family": old["n"], "until": int(old["exp"] * 1000)}
    return None


def rotate(token: str) -> dict[str, Any]:
    """Use a refresh token once.

    {"ok": True, "u", "v", "n", "exp", "refresh": new token or None (a parallel request inside the grace)}
    {"ok": False, "reason": "unknown" | "reused", "u"?, "n"?}
    """
    if not token or len(token) > 200:
        return {"ok": False, "reason": "unknown"}
    key = _digest(token)
    item = _find(key)
    if item is None:
        return {"ok": False, "reason": "unknown"}
    answer = {"ok": True, "u": item["username"], "v": item["version"], "n": item["family"], "exp": item["until"] / 1000, "refresh": None}
    claim = f"refresh:{key}"
    if shared_state.claim_once(claim, max(1.0, item["until"] / 1000 - _now()) + REUSE_GRACE_SECONDS):
        fresh = secrets.token_urlsafe(32)
        _keep(fresh, item["username"], item["version"], item["family"], item["until"])
        db, entity = _db()
        if db.get(entity, key) is not None:                         # for "where am I signed in": the old one does not count
            db.put(entity, {**item, "id": key, "at": item.get("at") or int(_now() * 1000), "usedAt": int(_now() * 1000)})
        return {**answer, "refresh": fresh}
    used_at = shared_state.claimed_at(claim)                        # None: claimed this very moment
    if used_at is None or _now() - used_at <= REUSE_GRACE_SECONDS:
        return answer
    forget_family(item["family"])
    return {"ok": False, "reason": "reused", "u": item["username"], "n": item["family"]}


def forget_family(family: str) -> int:
    """End every refresh token of one session (sign-out). Returns how many were removed."""
    if not family:
        return 0
    db, entity = _db()
    return db.delete_where(entity, {"family": family})


def sessions_of(username: str) -> list[dict[str, Any]]:
    """The live sessions (families) of a user: [{n, since, until}] - for monitoring and tests."""
    found: dict[str, dict[str, Any]] = {}
    db, entity = _db()
    for item in db.find(entity):
        if item["username"].casefold() == username.casefold() and not item.get("usedAt") and item["until"] > _now() * 1000:
            found[item["family"]] = {"n": item["family"], "since": item["at"] / 1000, "until": item["until"] / 1000}
    return list(found.values())
