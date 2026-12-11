"""Automations: signed webhooks that tell other tools (n8n, Zapier, Make, an own server) what happened here.

An administrator adds an automation: a name, an https URL, the events it wants (backend/app/events.py) and
(optionally) the server folders whose reports count. Each automation has its own signing secret (shown once; kept in
the secrets table, encrypted with REPORTING_SECRETS_KEY when it is set). The call is the signed webhook of
security/webhooks.py with the event name, an X-Reporting-Delivery id (the same on the retry) and

    {"event": "report.run.failed", "id": "evt_…", "at": "2026-12-01T10:00:00+00:00", "data": {…}}

This module listens to every event (events.subscribe "automations") and queues one call per automation that wants it
in the "automations" pool of backend/app/background.py (at most 1,000 waiting). A failed call is tried once more after
10 seconds. Each attempt is kept in automation_deliveries (the last 100 per automation).

The other way round (a tool runs a report here) needs no automation: it calls POST /api/v1/reports/<id>/jobs with an
API key (docs/AUTOMATIONS.md has n8n and Zapier recipes).
"""
from __future__ import annotations

import secrets
import threading
import time
from typing import Any

from backend.app import background
from backend.app.events import EVENTS  # noqa: F401 - the events an automation can choose
from backend.app.logs import LOG

TEST_EVENT = "automation.test"
MAX_AUTOMATIONS = 50
KEEP_DELIVERIES = 100
RETRY_SECONDS = 10
SECRET_NAME = "signingSecret"
URL_NAME = "url"               # the whole address is a secret too; the row keeps webhooks.shown_url()
POOL = "automations"

_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "items": []}
CACHE_SECONDS = 5.0
_writes = {"count": 0}


# ----------------------------------------------------------------------------------------------- storage
def _entities() -> Any:
    from backend.app.db import entities as ent  # noqa: PLC0415
    return ent


def _with_urls(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows with their whole addresses (a row from before addresses were secrets has it in itself)."""
    if not items:
        return items
    from backend.app.security.secrets import _load_private_secrets  # noqa: PLC0415
    every = _load_private_secrets().get("automation_secrets") or {}
    return [{**item, "url": (every.get(item["id"]) or {}).get(URL_NAME) or item.get("url") or ""} for item in items]


def load() -> list[dict[str, Any]]:
    ent = _entities()
    return _with_urls(sorted(ent.get_entities().find(ent.AUTOMATIONS), key=lambda item: str(item.get("createdAt") or "")))


def get(automation_id: str) -> dict[str, Any] | None:
    ent = _entities()
    found = ent.get_entities().get(ent.AUTOMATIONS, automation_id)
    return _with_urls([found])[0] if found else None


def save(record: dict[str, Any]) -> None:
    from backend.app.security import webhooks  # noqa: PLC0415
    ent = _entities()
    shown = webhooks.shown_url(record["url"])
    _keep(record["id"], URL_NAME, record["url"] if shown != record["url"] else None)
    ent.get_entities().put(ent.AUTOMATIONS, {**record, "url": shown})
    forget_cache()


def hide_addresses() -> int:
    """At start-up: rows from before addresses were secrets. Returns how many were changed."""
    from backend.app.security import webhooks  # noqa: PLC0415
    ent = _entities()
    old = [item for item in ent.get_entities().find(ent.AUTOMATIONS)
           if "/…" not in str(item.get("url")) and webhooks.shown_url(item.get("url") or "") != item.get("url")]
    for item in old:
        save(item)
    return len(old)


def delete(automation_id: str) -> None:
    ent = _entities()
    db = ent.get_entities()
    db.delete(ent.AUTOMATIONS, automation_id)
    for row in db.find(ent.AUTOMATION_DELIVERIES, {"automationId": automation_id}):
        db.delete(ent.AUTOMATION_DELIVERIES, row["deliveryId"])
    set_secret(automation_id, None)
    forget_cache()


def forget_cache() -> None:
    with _lock:
        _cache["at"] = 0.0


def _active() -> list[dict[str, Any]]:
    """Enabled automations, read again at most every few seconds (an event is cheap when there are none)."""
    with _lock:
        if time.monotonic() - _cache["at"] < CACHE_SECONDS:
            return _cache["items"]
    try:
        items = [item for item in load() if item.get("enabled")]
    except Exception:  # noqa: BLE001 - the storage may be down; events are then not sent
        LOG.exception("Automations could not be read")
        items = []
    with _lock:
        _cache.update({"at": time.monotonic(), "items": items})
    return items


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def secret_of(automation_id: str) -> str:
    from backend.app.security.secrets import _load_private_secrets  # noqa: PLC0415
    every = _load_private_secrets().get("automation_secrets") or {}
    return str((every.get(automation_id) or {}).get(SECRET_NAME) or "")


def set_secret(automation_id: str, value: str | None) -> None:
    from backend.app.security.secrets import _load_private_secrets, _save_private_secrets  # noqa: PLC0415
    private = _load_private_secrets()
    every = dict(private.get("automation_secrets") or {})
    if value:
        every[automation_id] = {**(every.get(automation_id) or {}), SECRET_NAME: value}
    elif automation_id in every:
        every.pop(automation_id)
    else:
        return
    private["automation_secrets"] = every
    _save_private_secrets(private)


def _keep(automation_id: str, name: str, value: str | None) -> None:
    from backend.app.security.secrets import _load_private_secrets, _save_private_secrets  # noqa: PLC0415
    private = _load_private_secrets()
    every = dict(private.get("automation_secrets") or {})
    before = dict(every.get(automation_id) or {})
    after = {**{k: v for k, v in before.items() if k != name}, **({name: value} if value else {})}
    if after == before:
        return
    every.pop(automation_id, None)
    if after:
        every[automation_id] = after
    private["automation_secrets"] = every
    _save_private_secrets(private)


def deliveries(automation_id: str, limit: int = KEEP_DELIVERIES) -> list[dict[str, Any]]:
    ent = _entities()
    rows = ent.get_entities().find(ent.AUTOMATION_DELIVERIES, {"automationId": automation_id})
    return sorted(rows, key=lambda row: str(row.get("sentAt") or ""), reverse=True)[:limit]


def _record(automation: dict[str, Any], event: str, event_id: str, delivery_id: str, ok: bool, result: str, attempts: int,
            duration_ms: int) -> None:
    from backend.app.db import model  # noqa: PLC0415
    ent = _entities()
    db = ent.get_entities()
    stamp = model.now()
    try:
        db.put(ent.AUTOMATION_DELIVERIES, {
            "deliveryId": delivery_id, "automationId": automation["id"], "eventName": event, "eventId": event_id,
            "status": "sent" if ok else "failed", "result": result[:300], "attempts": attempts, "durationMs": duration_ms,
            "sentAt": stamp})
        current = db.get(ent.AUTOMATIONS, automation["id"])
        if current is not None:
            current.update({"lastStatus": "sent" if ok else "failed", "lastResult": result[:300], "lastSentAt": stamp})
            db.put(ent.AUTOMATIONS, current)
        _writes["count"] += 1
        if _writes["count"] % 20 == 0:
            for old in deliveries(automation["id"], 10_000)[KEEP_DELIVERIES:]:
                db.delete(ent.AUTOMATION_DELIVERIES, old["deliveryId"])
    except Exception:  # noqa: BLE001 - the call was made; only its record is missing
        LOG.exception("The automation delivery could not be recorded")


# ----------------------------------------------------------------------------------------------- sending
def _in_folders(automation: dict[str, Any], data: dict[str, Any]) -> bool:
    folders = [str(f) for f in automation.get("folders") or [] if f]
    if not folders:
        return True
    folder = str(data.get("folder") or "").strip("/")
    if not folder:
        return False                                  # an event without a folder goes only to automations for every folder
    return any(folder == f or folder.startswith(f"{f}/") for f in folders)


def wants(automation: dict[str, Any], event: str, data: dict[str, Any]) -> bool:
    return event in (automation.get("events") or []) and _in_folders(automation, data)


def emit(event: str, data: dict[str, Any]) -> int:
    """The events listener: queue `event` for every enabled automation that wants it. Returns how many were queued."""
    targets = [item for item in _active() if wants(item, event, data)]
    if not targets:
        return 0
    from backend.app.db import model  # noqa: PLC0415
    payload = {"id": f"evt_{secrets.token_hex(8)}", "at": model.iso(model.now()), "data": data}
    queued = 0
    from backend.app import limits  # noqa: PLC0415
    from backend.app.security import rate_store  # noqa: PLC0415
    most = int(limits.value("REPORTING_AUTOMATION_PER_MINUTE"))
    for automation in targets:
        if rate_store.hit(f"automation:{automation['id']}"[:64], most):
            LOG.warning("Automation %s: more than %d messages in a minute, %s left out", automation.get("name"), most, event)
            continue
        if background.submit(POOL, _send_with_retry, automation, event, payload) is None:
            LOG.warning("Automation queue full: %s for %s dropped", event, automation.get("name"))
        else:
            queued += 1
    return queued


def send_now(automation: dict[str, Any], event: str, payload: dict[str, Any], *, attempts: int = 1,
             delivery_id: str = "") -> tuple[bool, str]:
    """One call (no retry), recorded. (ok, short result)."""
    from backend.app.security import webhooks  # noqa: PLC0415
    secret = secret_of(automation["id"])
    delivery_id = delivery_id or f"dlv_{secrets.token_hex(8)}"
    started = time.monotonic()
    if not secret:
        ok, result = False, "no signing secret (make a new one)"
    else:
        ok, result = webhooks.deliver(automation["url"], secret, event, payload, delivery_id=delivery_id)
    # the log row of a retry gets its own key; the X-Reporting-Delivery header stays the same
    _record(automation, event, str(payload.get("id") or ""), f"{delivery_id}-{attempts}" if attempts > 1 else delivery_id,
            ok, result, attempts, int((time.monotonic() - started) * 1000))
    return ok, result


def _send_with_retry(automation: dict[str, Any], event: str, payload: dict[str, Any]) -> None:
    delivery_id = f"dlv_{secrets.token_hex(8)}"         # the same id on the retry: the receiver can drop repeats
    ok, _ = send_now(automation, event, payload, delivery_id=delivery_id)
    if not ok:
        time.sleep(RETRY_SECONDS)
        send_now(automation, event, payload, attempts=2, delivery_id=delivery_id)


def wait_idle(timeout: float = 10.0) -> bool:
    """Tests: wait until every queued event was sent (or the time is up)."""
    return background.wait_idle(POOL, timeout)
