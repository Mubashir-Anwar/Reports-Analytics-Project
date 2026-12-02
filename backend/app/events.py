"""Internal events: something happened here; whoever listens is told.

    publish("report.published", {...})   called where it happens (never raises, never slows the action down)
    subscribe("my-name", handler)         handler(event, data) -> int; the same name again replaces the handler

Listeners (each queues its own work in backend/app/background.py, so publishing stays fast):
    automations   signed webhooks to n8n, Zapier, Make or an own server (backend/app/automations.py)
    flows         flows whose trigger is this event (backend/app/flows.py)

Where events come from:
    report.run.succeeded / .failed           services/records.py log_run (every run of a report)
    dataset.refresh.succeeded / .failed      the same, for an Analytics refresh
    report.published                         routers/workspace.py publish
    schedule.delivery.failed                 jobs/runner.py (e-mail, SFTP, API or folder target)
    alert.raised                             monitoring.py notify (firing and resolved)

Values of report parameters are never put into an event.
"""
from __future__ import annotations

import threading
from typing import Any, Callable

from backend.app.logs import LOG

EVENTS: dict[str, str] = {
    "report.run.succeeded": "A report ran: on the server, by the API, a schedule, an embed or /generate",
    "report.run.failed": "A report run failed",
    "report.published": "A report was published to the server",
    "schedule.delivery.failed": "A scheduled report could not be sent (e-mail, SFTP, API or folder)",
    "dataset.refresh.succeeded": "An Analytics dataset was refreshed",
    "dataset.refresh.failed": "An Analytics dataset could not be refreshed",
    "alert.raised": "A monitoring alert started or ended",
}
# runs from the designer (its preview and test runs) are someone building a report, not something to act on
QUIET_CHANNELS = {"designer-preview", "designer-run"}

Handler = Callable[[str, dict[str, Any]], Any]
_lock = threading.Lock()
_handlers: dict[str, Handler] = {}


def subscribe(name: str, handler: Handler) -> None:
    with _lock:
        _handlers[name] = handler


def unsubscribe(name: str) -> None:
    with _lock:
        _handlers.pop(name, None)


def _listeners() -> dict[str, Handler]:
    with _lock:
        if not {"automations", "flows"} <= set(_handlers):
            from backend.app import automations, flows  # noqa: PLC0415 - the built-in listeners
            _handlers.setdefault("automations", automations.emit)
            _handlers.setdefault("flows", flows.on_event)
        return dict(_handlers)


def publish(event: str, data: dict[str, Any]) -> dict[str, int]:
    """Tell every listener. Returns {listener: how much it queued}. Never raises."""
    told: dict[str, int] = {}
    try:
        listeners = _listeners()
    except Exception:  # noqa: BLE001
        LOG.exception("Event listeners could not be loaded; %s not told", event)
        return told
    for name, handler in listeners.items():
        try:
            told[name] = int(handler(event, data) or 0)
        except Exception:  # noqa: BLE001 - one listener never breaks the action or the other listeners
            LOG.exception("Listener %s failed on %s", name, event)
            told[name] = 0
    return told


def run_event(record: dict[str, Any]) -> None:
    """A row of the run log: report.run.* (or dataset.refresh.* for an Analytics refresh)."""
    channel = str(record.get("channel") or "")
    if channel in QUIET_CHANNELS:
        return
    ok = record.get("status") == "success"
    failure = {} if ok else {"error": str(record.get("errorMessage") or record.get("errorCode") or "")[:300]}
    if channel == "analytics":
        publish(f"dataset.refresh.{'succeeded' if ok else 'failed'}", {
            "dataset": record.get("reportId"), "title": record.get("reportTitle"), "folder": record.get("folder") or "",
            "rowCount": record.get("rowCount"), "durationMs": record.get("durationMs"), **failure})
        return
    publish(f"report.run.{'succeeded' if ok else 'failed'}", {
        "runId": record.get("id"), "reportId": record.get("reportId"), "title": record.get("reportTitle"),
        "folder": record.get("folder") or "", "format": record.get("format") or "", "channel": channel,
        "by": record.get("actor"), "byType": record.get("actorType"), "rowCount": record.get("rowCount"),
        "durationMs": record.get("durationMs"), **failure})
