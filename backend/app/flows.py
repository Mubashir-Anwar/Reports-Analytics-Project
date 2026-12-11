"""Flows: a trigger and a chain of steps, built in Admin → Flows. No code runs: steps are fixed kinds and values are
filled from {{templates}} by plain look-up.

Triggers
    manual     Run now on the Admin page
    schedule   a recurrence (the same as report schedules), checked by the scheduler loop
    event      one of the automation events (report.run.failed, report.published, …), optionally only some folders
    webhook    POST /api/v1/flows/<id>/trigger with an API key the flow allows; the JSON body is {{trigger.body.…}}

Steps (at most 20, run one after the other; a failed step stops the flow)
    run_report  run a report as the flow's owner (the administrator who saved it) → {{steps.<id>.rowCount}}, file
    condition   compare two values; when false the flow stops (status "stopped", not an error)
    email       send an e-mail, optionally with the file of an earlier run_report step
    webhook     a signed POST (the flow's own whsec_ secret, the same headers as automations)

Templates: {{trigger.event}}, {{trigger.data.title}}, {{trigger.body.branch}}, {{steps.s1.rowCount}},
{{steps.s1.status}}, {{now.date}}, {{now.time}}, {{flow.name}}, {{run.id}}. Report parameters may also use the
relative dates of schedules ({today-1}, {monthStart}, …).

Runs of a flow (the last 50) are kept in flow_runs with each step's result. Reports run by a flow do not start
event flows again (no loops); automations still hear about them.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import socket
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from backend.app import background
from backend.app.logs import LOG
from backend.app.security.secrets import seal, unseal

TRIGGERS = ("manual", "schedule", "event", "webhook")
STEP_TYPES = ("run_report", "condition", "email", "webhook")
OPERATORS = {
    "equals": "is", "not_equals": "is not", "contains": "contains", "greater": "is more than", "less": "is less than",
    "is_empty": "is empty", "not_empty": "is not empty",
}
MAX_FLOWS = 50
MAX_STEPS = 20
KEEP_RUNS = 50
MAX_BODY = 64 * 1024                 # the JSON body of an incoming trigger
MAX_ATTACHMENT = 10 * 1024 * 1024
SECRET_NAME = "signingSecret"
TEMPLATE = re.compile(r"\{\{\s*([A-Za-z0-9_.\-]+)\s*\}\}")

_ctx: dict[str, Any] = {"ctx": None}
_lock = threading.Lock()
POOL = "flows"                       # backend/app/background.py: 2 workers, at most 20 waiting
_local = threading.local()           # set while a flow runs: events from its own reports start no flows
_cache: dict[str, Any] = {"at": 0.0, "items": []}
CACHE_SECONDS = 5.0


def bind(ctx: Any) -> None:
    _ctx["ctx"] = ctx


def instance() -> str:
    """This server process's name on its flow runs (a restart finds its own unfinished runs by it)."""
    return (os.getenv("REPORTING_INSTANCE_NAME", "").strip() or socket.gethostname())[:64]


def recover() -> int:
    """At start: runs this instance left "running" when it stopped are marked failed (they will not finish)."""
    from backend.app.db import model  # noqa: PLC0415
    ent = _entities()
    db = ent.get_entities()
    marked = 0
    try:
        for row in db.find(ent.FLOW_RUNS, {"status": "running"}):
            if row.get("instance") in ("", None, instance()):
                row.update({"status": "failed", "error": "The server stopped during this run; it did not finish",
                            "finishedAt": model.now()})
                db.put(ent.FLOW_RUNS, row)
                marked += 1
    except Exception:  # noqa: BLE001 - the storage may be down at start
        LOG.exception("Unfinished flow runs could not be checked")
    if marked:
        LOG.warning("%d flow runs were cut off by a restart and are marked failed", marked)
    return marked


# ----------------------------------------------------------------------------------------------- storage
def _entities() -> Any:
    from backend.app.db import entities as ent  # noqa: PLC0415
    return ent


def load() -> list[dict[str, Any]]:
    ent = _entities()
    return [_with(item, unseal) for item in
            sorted(ent.get_entities().find(ent.FLOWS), key=lambda item: str(item.get("createdAt") or ""))]


def get(flow_id: str) -> dict[str, Any] | None:
    ent = _entities()
    found = ent.get_entities().get(ent.FLOWS, flow_id)
    return _with(found, unseal) if found else None


def save(record: dict[str, Any]) -> None:
    ent = _entities()
    ent.get_entities().put(ent.FLOWS, _with(record, seal))
    forget_cache()


def _with(flow: dict[str, Any], change: Callable[[str], str]) -> dict[str, Any]:
    """The flow with `change` (seal / unseal) done to what its steps hold that is like a password: webhook addresses,
    and the values a report runs with."""
    steps = []
    for step in flow.get("steps") or []:
        if step.get("url"):
            step = {**step, "url": change(step["url"])}
        if isinstance(step.get("parameters"), dict):
            step = {**step, "parameters": {k: change(v) if isinstance(v, str) else v for k, v in step["parameters"].items()}}
        steps.append(step)
    return {**flow, "steps": steps}


def hide_addresses() -> int:
    """At start-up: flows saved before their addresses were sealed (or before there was a key). Returns how many."""
    ent = _entities()
    old = [item for item in ent.get_entities().find(ent.FLOWS) if _with(item, seal) != item]
    for item in old:
        save(item)
    return len(old)


def delete(flow_id: str) -> None:
    ent = _entities()
    db = ent.get_entities()
    db.delete(ent.FLOWS, flow_id)
    for row in db.find(ent.FLOW_RUNS, {"flowId": flow_id}):
        db.delete(ent.FLOW_RUNS, row["runId"])
    set_secret(flow_id, None)
    forget_cache()


def forget_cache() -> None:
    with _lock:
        _cache["at"] = 0.0


def _active() -> list[dict[str, Any]]:
    with _lock:
        if time.monotonic() - _cache["at"] < CACHE_SECONDS:
            return _cache["items"]
    try:
        items = [item for item in load() if item.get("enabled")]
    except Exception:  # noqa: BLE001 - the storage may be down; no flow starts then
        LOG.exception("Flows could not be read")
        items = []
    with _lock:
        _cache.update({"at": time.monotonic(), "items": items})
    return items


def runs(flow_id: str, limit: int = KEEP_RUNS) -> list[dict[str, Any]]:
    ent = _entities()
    rows = ent.get_entities().find(ent.FLOW_RUNS, {"flowId": flow_id})
    return sorted(rows, key=lambda row: str(row.get("startedAt") or ""), reverse=True)[:limit]


def get_run(run_id: str) -> dict[str, Any] | None:
    ent = _entities()
    return ent.get_entities().get(ent.FLOW_RUNS, run_id)


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def secret_of(flow_id: str) -> str:
    from backend.app.security.secrets import _load_private_secrets  # noqa: PLC0415
    every = _load_private_secrets().get("flow_secrets") or {}
    return str((every.get(flow_id) or {}).get(SECRET_NAME) or "")


def set_secret(flow_id: str, value: str | None) -> None:
    from backend.app.security.secrets import _load_private_secrets, _save_private_secrets  # noqa: PLC0415
    private = _load_private_secrets()
    every = dict(private.get("flow_secrets") or {})
    if value:
        every[flow_id] = {SECRET_NAME: value}
    elif flow_id in every:
        every.pop(flow_id)
    else:
        return
    private["flow_secrets"] = every
    _save_private_secrets(private)


# ----------------------------------------------------------------------------------------------- templates
def lookup(context: dict[str, Any], path: str) -> Any:
    """A dotted look-up (trigger.data.title, steps.s1.rowCount). Missing → ""."""
    value: Any = context
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return ""
        if value is None:
            return ""
    return value


def render(text: Any, context: dict[str, Any]) -> str:
    """Fill {{path}} in a text. Only look-ups: nothing is evaluated."""
    def one(match: re.Match[str]) -> str:
        value = lookup(context, match.group(1))
        return value if isinstance(value, str) else ("" if isinstance(value, (dict, list)) else str(value))
    return TEMPLATE.sub(one, str(text or ""))


def _number(value: str) -> float | None:
    try:
        return float(value.replace(",", "").strip())
    except ValueError:
        return None


def compare(left: str, operator: str, right: str) -> bool:
    if operator == "is_empty":
        return not left.strip()
    if operator == "not_empty":
        return bool(left.strip())
    if operator in ("greater", "less"):
        a, b = _number(left), _number(right)
        if a is None or b is None:
            a, b = left, right                           # type: ignore[assignment]  # text order when not numbers
        return a > b if operator == "greater" else a < b  # type: ignore[operator]
    if operator == "contains":
        return right.casefold() in left.casefold()
    same = left.strip().casefold() == right.strip().casefold()
    return same if operator == "equals" else not same


# ----------------------------------------------------------------------------------------------- checking a flow
def _text(raw: Any, limit: int, what: str, *, required: bool = False) -> str:
    value = str(raw or "").strip()
    if required and not value:
        raise ValueError(f"{what} is required")
    if len(value) > limit:
        raise ValueError(f"{what}: at most {limit} characters")
    return value


def clean_trigger(raw: Any) -> dict[str, Any]:
    from backend.app import events  # noqa: PLC0415
    from backend.app.jobs import schedule  # noqa: PLC0415
    from backend.app.storage.files import normalize_folder_path  # noqa: PLC0415
    if not isinstance(raw, dict) or raw.get("type") not in TRIGGERS:
        raise ValueError(f"Trigger: choose one of {', '.join(TRIGGERS)}")
    kind = raw["type"]
    out: dict[str, Any] = {"type": kind}
    if kind == "schedule":
        out["recurrence"] = schedule.clean_recurrence(raw.get("recurrence"))
        tz = str(raw.get("timezone") or schedule.default_timezone())
        schedule.zone(tz)
        out["timezone"] = tz
    elif kind == "event":
        chosen = raw.get("events")
        if not isinstance(chosen, list) or not chosen or any(e not in events.EVENTS for e in chosen):
            raise ValueError(f"Trigger: choose at least one event ({', '.join(events.EVENTS)})")
        out["events"] = list(dict.fromkeys(chosen))
        folders: list[str] = []
        for item in raw.get("folders") or []:
            folder = normalize_folder_path(item)
            if folder not in folders:
                folders.append(folder)
        out["folders"] = folders[:50]
    elif kind == "webhook":
        keys = [str(k) for k in raw.get("apiKeys") or [] if str(k).strip()]
        if not keys:
            raise ValueError("Trigger: choose the API keys that may start this flow")
        out["apiKeys"] = list(dict.fromkeys(keys))[:20]
    return out


def clean_steps(raw: Any) -> list[dict[str, Any]]:
    from backend.app.constants import OUTPUT_FORMATS  # noqa: PLC0415
    from backend.app.security import webhooks  # noqa: PLC0415
    if not isinstance(raw, list) or not raw:
        raise ValueError("Add at least one step")
    if len(raw) > MAX_STEPS:
        raise ValueError(f"At most {MAX_STEPS} steps")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for number, item in enumerate(raw, 1):
        if not isinstance(item, dict) or item.get("type") not in STEP_TYPES:
            raise ValueError(f"Step {number}: choose one of {', '.join(STEP_TYPES)}")
        step_id = str(item.get("id") or f"s{number}")
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,15}", step_id) or step_id in seen:
            raise ValueError(f"Step {number}: the id must be short, lower case and unique (like s{number})")
        seen.add(step_id)
        kind = item["type"]
        where = f"Step {number}"
        step: dict[str, Any] = {"id": step_id, "type": kind, "label": _text(item.get("label"), 80, f"{where} label")}
        if kind == "run_report":
            step["reportId"] = _text(item.get("reportId"), 128, f"{where}: report", required=True)
            step["folder"] = _text(item.get("folder"), 300, f"{where}: folder")
            fmt = str(item.get("format") or "pdf").lower()
            if fmt not in OUTPUT_FORMATS:
                raise ValueError(f"{where}: the format must be pdf, xlsx or csv")
            step["format"] = fmt
            params = item.get("parameters") or {}
            if not isinstance(params, dict) or len(params) > 50:
                raise ValueError(f"{where}: parameters must be a list of names and values")
            step["parameters"] = {_text(k, 64, f"{where}: parameter name", required=True): _text(v, 500, f"{where}: {k}")
                                  for k, v in params.items()}
        elif kind == "condition":
            step["left"] = _text(item.get("left"), 300, f"{where}: value", required=True)
            if item.get("operator") not in OPERATORS:
                raise ValueError(f"{where}: choose how to compare")
            step["operator"] = item["operator"]
            step["right"] = _text(item.get("right"), 300, f"{where}: compare with")
        elif kind == "email":
            recipients = item.get("to") if isinstance(item.get("to"), list) else re.split(r"[,;\s]+", str(item.get("to") or ""))
            recipients = [r.strip() for r in recipients if r and r.strip()]
            if not recipients or len(recipients) > 50:
                raise ValueError(f"{where}: give 1 to 50 e-mail addresses")
            for address in recipients:
                if "{{" not in address and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
                    raise ValueError(f"{where}: {address} is not an e-mail address")
            step["to"] = recipients
            step["subject"] = _text(item.get("subject"), 200, f"{where}: subject", required=True)
            step["text"] = _text(item.get("text"), 5000, f"{where}: message")
            attach = str(item.get("attach") or "")
            if attach and attach not in {s["id"] for s in out if s["type"] == "run_report"}:
                raise ValueError(f"{where}: the file to attach must come from an earlier Run report step")
            step["attach"] = attach
        elif kind == "webhook":
            step["url"] = webhooks.check_url(_text(item.get("url"), 500, f"{where}: URL", required=True))
            step["message"] = _text(item.get("message"), 2000, f"{where}: message")
        out.append(step)
    return out


def next_time(flow: dict[str, Any], after: datetime | None = None) -> datetime | None:
    trigger = flow.get("trigger") or {}
    if trigger.get("type") != "schedule" or not flow.get("enabled"):
        return None
    from backend.app.jobs import schedule  # noqa: PLC0415
    return schedule.next_run(trigger["recurrence"], trigger.get("timezone") or schedule.default_timezone(),
                             after or datetime.now(timezone.utc))


# ----------------------------------------------------------------------------------------------- starting
MAX_OF_ONE_FLOW = 12                 # running or waiting at once: one busy flow never fills the whole queue
_waiting: dict[str, int] = {}


def over_limit(flow: dict[str, Any], trigger_type: str) -> int:
    """0 when the flow may start, else the seconds to wait: runs per minute asked for by others (Admin → Limits)."""
    if trigger_type not in ("webhook", "event"):
        return 0
    from backend.app import limits  # noqa: PLC0415
    from backend.app.security import rate_store  # noqa: PLC0415
    return rate_store.hit(f"flow:{flow['id']}"[:64], int(limits.value("REPORTING_FLOW_PER_MINUTE")))


def repeated_run(flow: dict[str, Any], caller: str, message_id: str) -> tuple[str, dict[str, Any] | None]:
    """(run id for this message, the run it already started): the same message sent twice runs once."""
    ent = _entities()
    digest = hashlib.sha256(f"{flow['id']}|{caller}|{message_id}".encode()).hexdigest()
    run_id = f"fr_{digest[:20]}"
    return run_id, ent.get_entities().get(ent.FLOW_RUNS, run_id)


def start(flow: dict[str, Any], trigger_type: str, trigger_data: dict[str, Any], info: str = "", run_id: str = "") -> str | None:
    """Queue a run of the flow. Returns its run id, or None when too many flows (or runs of this one) are waiting."""
    with _lock:
        if _waiting.get(flow["id"], 0) >= MAX_OF_ONE_FLOW:
            LOG.warning("Flow %s not started: %d of its runs are running or waiting", flow.get("name"), MAX_OF_ONE_FLOW)
            return None
        _waiting[flow["id"]] = _waiting.get(flow["id"], 0) + 1
    try:
        started = _start(flow, trigger_type, trigger_data, info, run_id or f"fr_{secrets.token_hex(10)}")
    except BaseException:
        _done(flow["id"])
        raise
    if started is None:
        _done(flow["id"])
    return started


def _done(flow_id: str) -> None:
    with _lock:
        _waiting[flow_id] = max(0, _waiting.get(flow_id, 0) - 1)
        if not _waiting[flow_id]:
            _waiting.pop(flow_id)


def _start(flow: dict[str, Any], trigger_type: str, trigger_data: dict[str, Any], info: str, run_id: str) -> str | None:
    from backend.app.db import model  # noqa: PLC0415
    ent = _entities()
    db = ent.get_entities()
    db.put(ent.FLOW_RUNS, {
        "runId": run_id, "flowId": flow["id"], "triggerType": trigger_type, "triggerInfo": info[:300],
        "status": "running", "steps": [], "error": "", "startedAt": model.now(), "instance": instance()})
    if background.submit(POOL, _run_safely, flow, run_id, trigger_type, trigger_data) is None:
        db.delete(ent.FLOW_RUNS, run_id)
        LOG.warning("Flow %s not started: too many flows are waiting", flow.get("name"))
        return None
    return run_id


def wait_idle(timeout: float = 30.0) -> bool:
    """Tests: wait until every started flow is done."""
    return background.wait_idle(POOL, timeout)


def on_event(event: str, data: dict[str, Any]) -> int:
    """An automation event: start the enabled flows waiting for it (not for events of a flow's own reports)."""
    if getattr(_local, "flow", None):
        return 0
    from backend.app import automations  # noqa: PLC0415
    started = 0
    for flow in _active():
        trigger = flow.get("trigger") or {}
        if trigger.get("type") == "event" and event in (trigger.get("events") or []) and automations._in_folders(trigger, data):
            if over_limit(flow, "event"):
                LOG.warning("Flow %s not started for %s: more than its runs per minute (Admin → Limits)", flow.get("name"), event)
                continue
            if start(flow, "event", {"event": event, "data": dict(data)}, event):
                started += 1
    return started


def tick(now: datetime | None = None) -> int:
    """The scheduler loop: start the schedule flows that are due, and set their next time."""
    from backend.app.db import model  # noqa: PLC0415
    now = now or datetime.now(timezone.utc)
    started = 0
    try:
        items = [f for f in load() if f.get("enabled") and (f.get("trigger") or {}).get("type") == "schedule"]
    except Exception:  # noqa: BLE001
        LOG.exception("Flows could not be read for the schedule")
        return 0
    for flow in items:
        if not flow.get("nextRunAt"):
            continue
        due = model.parse_time(flow["nextRunAt"])
        due = due if due.tzinfo else due.replace(tzinfo=timezone.utc)
        if due > now:
            continue
        flow = {**flow, "nextRunAt": next_time(flow, now)}
        save(flow)                                       # first: a slow flow must not start twice
        if start(flow, "schedule", {"scheduledFor": model.iso(due)}, model.iso(due) or ""):
            started += 1
    return started


# ----------------------------------------------------------------------------------------------- running
def _run_safely(flow: dict[str, Any], run_id: str, trigger_type: str, trigger_data: dict[str, Any]) -> None:
    _local.flow = flow["id"]
    try:
        execute(flow, run_id, trigger_type, trigger_data)
    except Exception as exc:  # noqa: BLE001 - recorded on the run; the worker goes on
        LOG.exception("Flow %s run %s failed outside a step", flow.get("name"), run_id)
        try:
            from backend.app.db import model  # noqa: PLC0415
            ent = _entities()
            row = ent.get_entities().get(ent.FLOW_RUNS, run_id) or {"runId": run_id, "flowId": flow["id"], "triggerType": trigger_type,
                                                                     "startedAt": model.now()}
            row.update({"status": "failed", "error": f"internal error: {exc.__class__.__name__}", "finishedAt": model.now()})
            ent.get_entities().put(ent.FLOW_RUNS, row)
        except Exception:  # noqa: BLE001
            LOG.exception("Flow run %s could not be marked failed", run_id)
    finally:
        _local.flow = None
        _done(flow["id"])


def execute(flow: dict[str, Any], run_id: str, trigger_type: str, trigger_data: dict[str, Any]) -> dict[str, Any]:
    from backend.app.db import model  # noqa: PLC0415
    ent = _entities()
    db = ent.get_entities()
    clock = datetime.now(timezone.utc)
    context: dict[str, Any] = {
        "trigger": {"type": trigger_type, **trigger_data}, "steps": {},
        "now": {"date": clock.date().isoformat(), "time": clock.strftime("%H:%M"), "iso": model.iso(clock)},
        "flow": {"id": flow["id"], "name": flow.get("name")}, "run": {"id": run_id},
    }
    files: dict[str, tuple[str, bytes]] = {}
    results: list[dict[str, Any]] = []
    status, error = "success", ""
    record = db.get(ent.FLOW_RUNS, run_id) or {"runId": run_id, "flowId": flow["id"], "triggerType": trigger_type,
                                                "startedAt": model.now()}
    for step in flow.get("steps") or []:
        started = time.monotonic()
        try:
            ok, result, output = STEP_RUNNERS[step["type"]](step, context, flow, files)
        except Exception as exc:  # noqa: BLE001 - recorded on the step
            LOG.warning("Flow %s step %s failed: %s", flow.get("name"), step.get("id"), exc)
            ok, result, output = False, str(exc)[:300] or exc.__class__.__name__, {}
        output = {**output, "status": "ok" if ok is True else ("stopped" if ok is None else "failed")}
        context["steps"][step["id"]] = output
        results.append({"id": step["id"], "type": step["type"], "label": step.get("label") or "", "status": output["status"],
                        "result": result[:300], "output": {k: v for k, v in output.items() if k != "status"},
                        "durationMs": int((time.monotonic() - started) * 1000)})
        record.update({"steps": results})
        db.put(ent.FLOW_RUNS, record)
        if ok is None:
            status = "stopped"
            break
        if not ok:
            status, error = "failed", f"{step.get('label') or step['id']}: {result}"[:500]
            break
    record.update({"status": status, "error": error, "steps": results, "finishedAt": model.now()})
    db.put(ent.FLOW_RUNS, record)
    current = db.get(ent.FLOWS, flow["id"])
    if current is not None:
        current.update({"lastRunAt": record["finishedAt"], "lastStatus": status})
        db.put(ent.FLOWS, current)
    for old in runs(flow["id"], 10_000)[KEEP_RUNS:]:
        db.delete(ent.FLOW_RUNS, old["runId"])
    return record


def _run_report(step: dict[str, Any], context: dict[str, Any], flow: dict[str, Any],
                files: dict[str, tuple[str, bytes]]) -> tuple[bool | None, str, dict[str, Any]]:
    from backend.app.jobs import store  # noqa: PLC0415
    ctx = _ctx["ctx"]
    if ctx is None or getattr(ctx, "job_runner", None) is None:
        return False, "the report runner is not running", {}
    owner = str(flow.get("createdBy") or "")
    key_id = context["trigger"].get("keyId") if context["trigger"].get("type") == "webhook" else None
    if key_id:
        # started by another tool: only reports in that API key's folders, although the flow runs as an administrator
        from backend.app.security import api_keys  # noqa: PLC0415
        key = api_keys.key_for_owner(key_id)
        try:
            definition = ctx.job_runner.report(step["reportId"], step.get("folder") or None)
        except Exception:  # noqa: BLE001 - an ambiguous ID is reported by the run below
            definition = None
        if key is None:
            return False, "the API key that started the flow no longer exists", {}
        if definition is not None and not api_keys.folder_allowed(key, ctx.report_folder(definition)):
            return False, "the API key that started the flow may not run reports in this folder", {}
    parameters = {name: render(value, context) for name, value in (step.get("parameters") or {}).items()}
    run = ctx.job_runner.enqueue(step["reportId"], step["format"], parameters, owner, "background", None,
                                 step.get("folder") or None, wait=True)
    output = {"runId": run.get("id"), "reportId": step["reportId"], "title": run.get("title"), "format": step["format"],
              "rowCount": run.get("rowCount") or 0, "error": run.get("error") or ""}
    if run.get("status") != "success":
        return False, f"the report did not run: {run.get('error') or run.get('status')}", output
    body: bytes | None = None
    if run.get("spooled"):
        path = store.output_path(run)
        if path is not None and path.stat().st_size <= MAX_ATTACHMENT:
            body = path.read_bytes()
    else:
        body = store.read_output(run)
    if body is not None:
        files[step["id"]] = (f"{step['reportId']}.{step['format']}", body)
    return True, f"{output['rowCount']} records, {step['format'].upper()}", output


def _condition(step: dict[str, Any], context: dict[str, Any], _flow: dict[str, Any],
               _files: dict[str, tuple[str, bytes]]) -> tuple[bool | None, str, dict[str, Any]]:
    left, right = render(step["left"], context), render(step.get("right"), context)
    passed = compare(left, step["operator"], right)
    said = f'"{left[:60]}" {OPERATORS[step["operator"]]}' + ("" if step["operator"] in ("is_empty", "not_empty") else f' "{right[:60]}"')
    return (True if passed else None), f"{said}: {'yes, go on' if passed else 'no, the flow stops here'}", {"passed": passed}


def _email(step: dict[str, Any], context: dict[str, Any], _flow: dict[str, Any],
           files: dict[str, tuple[str, bytes]]) -> tuple[bool | None, str, dict[str, Any]]:
    from backend.app.jobs import mailer  # noqa: PLC0415
    recipients = [render(r, context).strip() for r in step["to"]]
    recipients = [r for r in recipients if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", r)]
    if not recipients:
        return False, "no e-mail address left after filling the template", {}
    attachment = files.get(step.get("attach") or "")
    if step.get("attach") and attachment is None:
        return False, "the report file to attach is not there (too big, or the step did not run)", {}
    mailer.send(recipients, render(step["subject"], context)[:200], render(step.get("text"), context), attachment)
    return True, f"sent to {len(recipients)} address{'es' if len(recipients) != 1 else ''}", {"sentTo": len(recipients)}


def _webhook(step: dict[str, Any], context: dict[str, Any], flow: dict[str, Any],
             _files: dict[str, tuple[str, bytes]]) -> tuple[bool | None, str, dict[str, Any]]:
    from backend.app.db import model  # noqa: PLC0415
    from backend.app.security import webhooks  # noqa: PLC0415
    secret = secret_of(flow["id"])
    if not secret:
        return False, "the flow has no signing secret (make a new one)", {}
    steps = {key: {k: v for k, v in value.items() if k in ("status", "rowCount", "title", "reportId", "runId", "passed")}
             for key, value in context["steps"].items()}
    payload = {"id": f"evt_{secrets.token_hex(8)}", "at": model.iso(model.now()),
               "data": {"flow": flow.get("name"), "flowId": flow["id"], "runId": context["run"]["id"],
                        "trigger": context["trigger"]["type"], "message": render(step.get("message"), context), "steps": steps}}
    ok, result = webhooks.deliver(step["url"], secret, "flow.step", payload, delivery_id=f"dlv_{secrets.token_hex(8)}")
    return ok, result, {"result": result}


STEP_RUNNERS = {"run_report": _run_report, "condition": _condition, "email": _email, "webhook": _webhook}
