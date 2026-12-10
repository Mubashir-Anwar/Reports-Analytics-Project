"""API keys: one per client website or system that runs reports by URL.

A key looks like  mrk_<id>_<secret>.  Only a SHA-256 of the secret is stored (the secret is 256 random bits,
so a plain hash is enough), the full key is shown once when it is created.

The client's server sends it in a header (X-API-Key or Authorization: Bearer) and never puts it in a browser.
For a browser it asks for a short-lived signed link instead (POST /api/v1/links): that link carries KeyId,
Expires and Signature, so the key's limits (folders, expiry, disabled) still apply when it is opened.

Every key belongs to a user (owner). It can do no more than that user may do today: each scope needs the user's
right (SCOPE_RIGHTS), a report folder needs the user's Run permission too, and a disabled or removed user's keys stop.
Keys made before owners existed have none and keep working as before until an administrator gives them one.

Scopes say what a key is for: reports, links (signed links and embedding), analytics, flows, mcp. A key from
before scopes has none stored and may do all of them.

Rotation gives a key a new secret; the old one keeps working until previousUntil (a few hours, so the website can
switch without a gap). A daily quota (quotaPerDay) counts calls per UTC day, on top of the per-minute rate limit.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.app.security.access import _in_networks, _parse_networks

LOG = logging.getLogger("mongo_reporting_service")

KEY = "api-keys.json"          # the older document; moved into rs_api_keys at start-up
TOKEN_PATTERN = re.compile(r"^mrk_([a-f0-9]{12})_([A-Za-z0-9_-]{30,64})$")
ID_PATTERN = re.compile(r"^[a-f0-9]{12}$")
_TOUCH_SECONDS = 60
_last_touch: dict[str, float] = {}

SCOPES = ("reports", "links", "analytics", "flows", "mcp")
SCOPE_TITLES = {"reports": "Run reports (/generate, /api/v1 reports and jobs)", "links": "Signed links and embedding",
                "analytics": "Analytics (datasets and dashboards)", "flows": "Start flows", "mcp": "MCP server (AI tools)"}
SCOPE_RIGHTS = {"reports": "runner", "links": "runner", "analytics": "analytics", "flows": "admin", "mcp": "ai"}
MAX_GRACE_HOURS = 168


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def load_keys() -> list[dict[str, Any]]:
    """API keys from api_keys, api_key_folders and api_key_networks (db/people.py), oldest first."""
    from backend.app.db.people import load_keys as load  # noqa: PLC0415
    items = load()
    return sorted((item for item in items if ID_PATTERN.fullmatch(str(item.get("id", "")))), key=lambda item: item.get("createdAt") or "")


def save_keys(keys: list[dict[str, Any]]) -> None:
    from backend.app.db.people import save_keys as save  # noqa: PLC0415
    save(keys)


def key_scopes(item: dict[str, Any]) -> list[str]:
    """What the key may do (a key from before scopes: everything)."""
    stored = [scope for scope in item.get("scopes") or [] if scope in SCOPES]
    return stored if item.get("scopes") else list(SCOPES)


def owner_session(item: dict[str, Any]) -> dict[str, Any] | None:
    """The owner as a session (username, role, rights) when the owner may still sign in; None = no owner or not
    allowed any more (removed, disabled, a temporary account after its time)."""
    owner = str(item.get("owner") or "")
    if not owner:
        return None
    from backend.app.security.users import derived_role, find_user, is_expired, is_super_admin, user_rights  # noqa: PLC0415
    user = find_user(owner)
    if user is None or user.get("disabled") or is_expired(user):
        return None
    rights = user_rights(user)
    return {"username": user["username"], "role": derived_role(rights, is_super_admin(user)), "rights": rights}


def owner_ok(item: dict[str, Any]) -> bool:
    """A key without an owner (made before owners) works as before; one with an owner works while the owner can."""
    return not item.get("owner") or owner_session(item) is not None


def allows(item: dict[str, Any], scope: str) -> bool:
    """May this key do `scope` now: the key has the scope, and its owner (if any) still has the right for it."""
    if scope not in key_scopes(item):
        return False
    if not item.get("owner"):
        return True
    session = owner_session(item)
    return session is not None and SCOPE_RIGHTS[scope] in session["rights"]


def scope_refusal(item: dict[str, Any], scope: str) -> str | None:
    """Why the key may not do `scope` (None = it may), for the 403 answer."""
    if scope not in key_scopes(item):
        return f"This API key is not allowed to use {SCOPE_TITLES[scope]}; give it the scope \"{scope}\" first"
    if item.get("owner") and not allows(item, scope):
        return f"The owner of this API key ({item['owner']}) no longer has the right this needs"
    return None


def quota_per_day(item: dict[str, Any]) -> int:
    own = item.get("quotaPerDay")
    return own if isinstance(own, int) and not isinstance(own, bool) and own > 0 else 0


def key_view(item: dict[str, Any]) -> dict[str, Any]:
    """What the admin page shows (never the hash)."""
    previous_until = item.get("previousUntil") if _in_grace(item) else None
    return {name: item.get(name) for name in ("id", "name", "folders", "allowedIps", "expiresAt", "disabled", "createdBy",
                                               "createdAt", "lastUsedAt", "lastIp", "webhookUrl", "ratePerMinute", "embedOrigins",
                                               "owner", "rotatedAt")} | {
        "prefix": f"mrk_{item['id']}_…", "webhookSecretSet": bool(item.get("webhookSecret")), "rateLimit": rate_limit(item),
        "scopes": key_scopes(item), "allScopes": not item.get("scopes"), "quotaPerDay": quota_per_day(item) or None,
        "previousUntil": previous_until, "ownerActive": owner_ok(item)}


def create_key(name: str, folders: list[str], allowed_ips: list[str], expires_at: str | None, created_by: str,
               owner: str | None = None, scopes: list[str] | None = None, extra: dict[str, Any] | None = None) -> tuple[dict[str, Any], str]:
    key_id, secret = secrets.token_hex(6), secrets.token_urlsafe(32)
    record = {"id": key_id, "name": name, "hash": _digest(secret), "folders": folders, "allowedIps": allowed_ips,
              "expiresAt": expires_at, "disabled": False, "createdBy": created_by, "createdAt": _now(), "lastUsedAt": None,
              "owner": owner or None, "scopes": sorted(set(scopes or SCOPES)), **(extra or {})}
    keys = load_keys()
    keys.append(record)
    save_keys(keys)
    return record, f"mrk_{key_id}_{secret}"


def rotate_key(key_id: str, grace_hours: int) -> tuple[dict[str, Any], str]:
    """A new secret for the key. The old one still works for grace_hours (0 = stops now)."""
    keys = load_keys()
    item = next((stored for stored in keys if stored["id"] == key_id), None)
    if item is None:
        raise KeyError(key_id)
    secret = secrets.token_urlsafe(32)
    hours = max(0, min(int(grace_hours), MAX_GRACE_HOURS))
    if hours:
        item["previousHash"] = item["hash"]
        item["previousUntil"] = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(timespec="seconds")
    else:
        item.pop("previousHash", None)
        item.pop("previousUntil", None)
    item["hash"], item["rotatedAt"] = _digest(secret), _now()
    save_keys(keys)
    return item, f"mrk_{key_id}_{secret}"


def _in_grace(item: dict[str, Any]) -> bool:
    until = item.get("previousUntil")
    if not until or not item.get("previousHash"):
        return False
    try:
        return datetime.fromisoformat(str(until).replace("Z", "+00:00")) > datetime.now(timezone.utc)
    except ValueError:
        return False


def _usable(item: dict[str, Any] | None, client_ip: str) -> dict[str, Any] | None:
    if item is None or item.get("disabled") or not owner_ok(item):
        return None
    expires = item.get("expiresAt")
    if expires:
        try:
            if datetime.fromisoformat(str(expires).replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                return None
        except ValueError:
            return None
    allowed = [str(value) for value in item.get("allowedIps") or []]
    if allowed and not _in_networks(client_ip, _parse_networks(",".join(allowed), "API key allowedIps")):
        return None
    return item


def _touch(item: dict[str, Any], client_ip: str = "") -> None:
    """Remember when and from where the key was last used (at most once a minute per key, so runs do not rewrite
    the record each time)."""
    if time.monotonic() - _last_touch.get(item["id"], -_TOUCH_SECONDS) < _TOUCH_SECONDS:
        return
    _last_touch[item["id"]] = time.monotonic()
    from backend.app.db.people import touch_key  # noqa: PLC0415
    try:
        touch_key(item["id"], _now(), client_ip or None)
    except Exception as exc:  # noqa: BLE001 - "last used" is bookkeeping: the caller's request goes on
        LOG.warning("Could not note the last use of API key %s: %s", item["id"], exc)


def key_from_token(token: str, client_ip: str) -> dict[str, Any] | None:
    """The active key for a full mrk_… value, or None."""
    match = TOKEN_PATTERN.fullmatch(token.strip())
    if not match:
        return None
    item = next((stored for stored in load_keys() if stored["id"] == match.group(1)), None)
    if item is None:
        return None
    digest = _digest(match.group(2))
    current = secrets.compare_digest(str(item.get("hash", "")), digest)
    previous = _in_grace(item) and secrets.compare_digest(str(item.get("previousHash", "")), digest)
    if not (current or previous):
        return None
    item = _usable(item, client_ip)
    if item is not None:
        _touch(item, client_ip)
    return item


def key_by_id(key_id: str, client_ip: str) -> dict[str, Any] | None:
    """The active key named in a signed link (the link's Signature proves it was issued for this key)."""
    if not ID_PATTERN.fullmatch(key_id or ""):
        return None
    item = _usable(next((stored for stored in load_keys() if stored["id"] == key_id), None), client_ip)
    if item is not None:
        _touch(item, client_ip)
    return item


def key_for_owner(key_id: str) -> dict[str, Any] | None:
    """The key that owns a background run, if it is still enabled and not expired (no address check: the run
    happens on the server, not at the caller)."""
    item = next((stored for stored in load_keys() if stored["id"] == key_id), None)
    if item is None or item.get("disabled") or not owner_ok(item):
        return None
    expires = item.get("expiresAt")
    if expires:
        try:
            if datetime.fromisoformat(str(expires).replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                return None
        except ValueError:
            return None
    return item


# ------------------------------------------------------------------ requests per minute, per key (every instance: rate_store.py)


def rate_limit(item: dict[str, Any]) -> int:
    own = item.get("ratePerMinute")
    if isinstance(own, int) and own > 0:
        return own
    from backend.app import limits  # noqa: PLC0415
    return int(limits.value("REPORTING_API_RATE_PER_MINUTE"))


_bursts: dict[str, list[float]] = {}
_bursts_lock = threading.Lock()


def burst_limit(item: dict[str, Any]) -> int:
    """Calls in one second (each server process); a key with a high limit per minute may send twice its share. 0 = off."""
    from backend.app import limits  # noqa: PLC0415
    most = int(limits.value("REPORTING_API_BURST_PER_SECOND"))
    return max(most, rate_limit(item) // 30) if most else 0


def _over_burst(item: dict[str, Any]) -> bool:
    most = burst_limit(item)
    if not most:
        return False
    now = time.monotonic()
    with _bursts_lock:
        times = [moment for moment in _bursts.get(item["id"], []) if now - moment < 1.0]
        over = len(times) >= most
        if not over:
            times.append(now)
        _bursts[item["id"]] = times
    return over


def check_limits(item: dict[str, Any], *, burst: bool = False) -> tuple[int, str]:
    """(0, "") when the call may go ahead, else (seconds to wait, why): the calls of this second (burst=True: a call
    with the key itself, not a visitor of an embedded page), the per-minute rate limit (a sliding minute, 0 = off),
    then the daily quota (calls per UTC day, 0 = none)."""
    from backend.app.security import rate_store  # noqa: PLC0415
    if burst and _over_burst(item):
        return 1, f"Too many requests in one second for this API key (at most {burst_limit(item)}); send them more slowly"
    wait = rate_store.hit(item["id"], rate_limit(item))
    if wait:
        return wait, f"Too many requests for this API key; try again in {wait} s"
    quota = quota_per_day(item)
    wait = rate_store.day_hit(item["id"], quota) if quota else 0
    if wait:
        return wait, f"This API key has used its {quota:,} calls for today (UTC); it can call again in {wait // 3600} h {wait % 3600 // 60} min"
    return 0, ""


def over_limit(item: dict[str, Any]) -> int:
    """0 when the call may go ahead, else the seconds to wait (rate limit and daily quota)."""
    return check_limits(item)[0]


def link_secret() -> str:
    """Secret for signed links issued to API keys (separate from REPORTING_ACCESS_SECRET)."""
    from backend.app.security.users import _session_secret
    return hmac.new(_session_secret(), b"api-key-links-v1", hashlib.sha256).hexdigest()


def folder_allowed(item: dict[str, Any], folder: str) -> bool:
    """A key limited to folders may only run reports in those folders (and their subfolders). A key with an owner
    may also only reach folders the owner may run reports in today."""
    limits = [str(value).strip("/") for value in item.get("folders") or [] if str(value).strip("/")]
    folder = str(folder or "").strip("/")
    if limits and not any(folder == limit or folder.startswith(limit + "/") for limit in limits):
        return False
    if not item.get("owner"):
        return True
    session = owner_session(item)
    if session is None:
        return False
    from backend.app.security import permissions  # noqa: PLC0415
    return permissions.level(session, folder) >= permissions.RUN


# ------------------------------------------------------------------ reminders before a key expires
NOTICE_DAYS = 7


def expiry_reminders(now: datetime | None = None, send: Any = None) -> list[str]:
    """Once per key: an e-mail NOTICE_DAYS before it expires, to its owner and to REPORTING_ALERT_EMAIL, so the
    website gets a new key in time. Runs with the scheduler (one instance). Returns the ids that were reminded."""
    import os  # noqa: PLC0415

    from backend.app.jobs import mailer  # noqa: PLC0415
    from backend.app.security.users import find_user  # noqa: PLC0415
    now = now or datetime.now(timezone.utc)
    if send is None:
        if not mailer.configured():
            return []
        send = mailer.send
    admins = [item.strip() for item in os.getenv("REPORTING_ALERT_EMAIL", "").split(",") if item.strip()]
    keys, reminded = load_keys(), []
    for item in keys:
        if item.get("disabled") or not item.get("expiresAt") or item.get("expiryNoticeAt"):
            continue
        try:
            expires = datetime.fromisoformat(str(item["expiresAt"]).replace("Z", "+00:00"))
        except ValueError:
            continue
        if not now < expires <= now + timedelta(days=NOTICE_DAYS):
            continue
        owner = find_user(str(item.get("owner") or "")) if item.get("owner") else None
        recipients = sorted({*([owner["email"]] if owner and owner.get("email") else []), *admins})
        if not recipients:
            continue
        days = max(1, round((expires - now).total_seconds() / 86400))
        text = (f"The API key \"{item['name']}\" (mrk_{item['id']}_…) expires on {expires:%Y-%m-%d %H:%M} UTC, in about {days} day(s).\n\n"
                "The website or system that uses it stops working then. Give it a new expiry date, or rotate the key\n"
                "and put the new key on that system: My account → API keys (or Admin → API keys).\n")
        try:
            send(recipients, f"API key \"{item['name']}\" expires in {days} day(s)", text)
        except Exception as exc:  # noqa: BLE001 - tried again on the next round
            LOG.warning("Expiry reminder for API key %s could not be sent: %s", item["id"], exc)
            continue
        item["expiryNoticeAt"] = _now()
        reminded.append(item["id"])
    if reminded:
        save_keys(keys)
        LOG.info("Expiry reminders sent for API keys %s", ", ".join(reminded))
    return reminded
