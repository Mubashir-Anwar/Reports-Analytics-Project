"""Admin → Flows (backend/app/flows.py), and the incoming trigger for other tools:

    GET    /api/admin/flows                    flows, plus what the designer offers (triggers, steps, events, keys)
    POST   /api/admin/flows                    add (the webhook signing secret is shown once)
    PUT    /api/admin/flows/{id}               change
    DELETE /api/admin/flows/{id}
    POST   /api/admin/flows/{id}/run           run now (any trigger); {"data": {…}} is {{trigger.body.…}}
    GET    /api/admin/flows/{id}/runs          the last 50 runs with each step's result
    POST   /api/admin/flows/{id}/secret        a new signing secret for its webhook steps
    POST   /api/v1/flows/{id}/trigger          start a webhook flow with an API key it allows (JSON body ≤ 64 KB)
"""
from __future__ import annotations

import json
import re
import secrets
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.app import events, flows
from backend.app.constants import BOOTSTRAP_USERNAME
from backend.app.db import model
from backend.app.security import api_keys, webhooks

NAME_PATTERN = re.compile(r"^[\w .@()-]{2,64}$")
ID_PATTERN = re.compile(r"^fl_[a-f0-9]{12}$")


def view(item: dict[str, Any]) -> dict[str, Any]:
    out = {name: item.get(name) for name in ("id", "name", "trigger", "steps", "createdBy", "lastStatus")}
    out["steps"] = [{**step, "url": webhooks.shown_url(step["url"])} if step.get("url") else step for step in item.get("steps") or []]
    out.update({"enabled": bool(item.get("enabled")), "createdAt": model.iso(item.get("createdAt")),
                "updatedAt": model.iso(item.get("updatedAt")), "lastRunAt": model.iso(item.get("lastRunAt")),
                "nextRunAt": model.iso(item.get("nextRunAt"))})
    return out


def run_view(row: dict[str, Any]) -> dict[str, Any]:
    return {**{k: row.get(k) for k in ("runId", "flowId", "triggerType", "triggerInfo", "status", "error")},
            "steps": list(row.get("steps") or []), "startedAt": model.iso(row.get("startedAt")),
            "finishedAt": model.iso(row.get("finishedAt"))}


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    require_admin = ctx.require_admin
    json_body = ctx.json_body
    flows.bind(ctx)

    def clean(payload: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
        merged = {**(current or {}), **payload}
        name = str(merged.get("name") or "").strip()
        if not NAME_PATTERN.fullmatch(name):
            raise HTTPException(status_code=422, detail="Name: 2-64 letters, numbers, spaces, dot, @, _, ( ) or - (e.g. Daily sales mail)")
        if any(f["id"] != (current or {}).get("id") and str(f.get("name", "")).casefold() == name.casefold() for f in flows.load()):
            raise HTTPException(status_code=409, detail="A flow with this name already exists")
        # the page sends back the addresses it was shown (webhooks.shown_url): those are unchanged
        known = {webhooks.shown_url(step["url"]): step["url"] for step in (current or {}).get("steps") or [] if step.get("url")}
        if isinstance(merged.get("steps"), list):
            merged["steps"] = [{**step, "url": known.get(step.get("url"), step.get("url"))} if isinstance(step, dict) and step.get("url") else step
                               for step in merged["steps"]]
        try:
            trigger = flows.clean_trigger(merged.get("trigger"))
            steps = flows.clean_steps(merged.get("steps"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if trigger["type"] == "webhook":
            known = {key["id"] for key in api_keys.load_keys()}
            unknown = [k for k in trigger["apiKeys"] if k not in known]
            if unknown:
                raise HTTPException(status_code=422, detail="Trigger: one of the chosen API keys no longer exists")
        return {"name": name, "trigger": trigger, "steps": steps, "enabled": merged.get("enabled") is not False}

    def found(flow_id: str) -> dict[str, Any]:
        item = flows.get(flow_id) if ID_PATTERN.fullmatch(flow_id or "") else None
        if item is None:
            raise HTTPException(status_code=404, detail="There is no such flow")
        return item

    def stamped(record: dict[str, Any], request: Request) -> dict[str, Any]:
        """Whoever saves the flow vouches for it: its reports run as that administrator (the admin token, which
        has every right anyway, runs them as the built-in administrator)."""
        actor = str(request.state.actor or "")
        record.update({"createdBy": (BOOTSTRAP_USERNAME if actor == "admin token" else actor)[:128], "updatedAt": model.now()})
        record["nextRunAt"] = flows.next_time(record)
        return record

    @app.get("/api/admin/flows")
    def flows_list(request: Request) -> dict[str, Any]:
        require_admin(request)
        return {"flows": [view(item) for item in flows.load()], "limit": flows.MAX_FLOWS, "maxSteps": flows.MAX_STEPS,
                "events": [{"name": name, "text": text} for name, text in events.EVENTS.items()],
                "operators": [{"name": name, "text": text} for name, text in flows.OPERATORS.items()],
                "apiKeys": [{"id": key["id"], "name": key.get("name") or key["id"]} for key in api_keys.load_keys()
                            if not key.get("disabled")]}

    @app.post("/api/admin/flows")
    async def flows_create(request: Request) -> dict[str, Any]:
        require_admin(request)
        record = clean(await json_body(request))
        if len(flows.load()) >= flows.MAX_FLOWS:
            raise HTTPException(status_code=409, detail=f"At most {flows.MAX_FLOWS} flows: delete one first")
        record.update({"id": f"fl_{secrets.token_hex(6)}", "createdAt": model.now()})
        stamped(record, request)
        secret = flows.new_secret()
        flows.set_secret(record["id"], secret)
        flows.save(record)
        ctx.audit_event(request, "flow.created", record["id"], {"name": record["name"], "trigger": record["trigger"]["type"],
                                                                 "steps": [s["type"] for s in record["steps"]]})
        return {"flow": view(record), "secret": secret,
                "note": "Webhook steps sign their calls with this secret (X-Reporting-Signature). It is shown only once."}

    @app.put("/api/admin/flows/{flow_id}")
    async def flows_update(flow_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        current = found(flow_id)
        record = stamped({**current, **clean(await json_body(request), current)}, request)
        flows.save(record)
        ctx.audit_event(request, "flow.updated", flow_id, {"name": record["name"], "enabled": record["enabled"],
                                                            "trigger": record["trigger"]["type"]})
        return {"flow": view(record)}

    @app.delete("/api/admin/flows/{flow_id}")
    def flows_delete(flow_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        item = found(flow_id)
        flows.delete(flow_id)
        ctx.audit_event(request, "flow.deleted", flow_id, {"name": item["name"]})
        return {"deleted": flow_id}

    @app.post("/api/admin/flows/{flow_id}/run")
    async def flows_run(flow_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        item = found(flow_id)
        payload = await json_body(request, optional=True)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        run_id = flows.start(item, "manual", {"by": request.state.actor, "body": data}, f"by {request.state.actor}")
        if run_id is None:
            raise HTTPException(status_code=429, detail="Too many flows are waiting; try again in a minute")
        ctx.audit_event(request, "flow.run", flow_id, {"name": item["name"], "runId": run_id})
        return {"runId": run_id}

    @app.get("/api/admin/flows/{flow_id}/runs")
    def flows_runs(flow_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        found(flow_id)
        return {"runs": [run_view(row) for row in flows.runs(flow_id)]}

    @app.post("/api/admin/flows/{flow_id}/secret")
    def flows_new_secret(flow_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        found(flow_id)
        secret = flows.new_secret()
        flows.set_secret(flow_id, secret)
        ctx.audit_event(request, "flow.secret", flow_id, {})
        return {"secret": secret, "note": "The old secret stops working now."}

    @app.post("/api/v1/flows/{flow_id}/trigger", status_code=202, tags=["Public API v1"])
    async def v1_flow_trigger(flow_id: str, request: Request) -> JSONResponse:
        """Start a flow whose trigger is "webhook", with an API key that flow allows. The JSON body is {{trigger.body}}.
        An Idempotency-Key header (any text that is new for each message) makes a message sent twice run only once."""
        ctx.require_report_access(request, scope="flows")
        scope = getattr(request.state, "report_scope", None)
        if scope is None or scope[0] != "key":
            raise HTTPException(status_code=403, detail="Flows are started with an API key: send the X-API-Key header")
        key = scope[1]
        item = flows.get(flow_id) if ID_PATTERN.fullmatch(flow_id or "") else None
        trigger = (item or {}).get("trigger") or {}
        # one answer for "no such flow" and "not for this key": a key cannot find out which flows exist
        if item is None or trigger.get("type") != "webhook" or key["id"] not in (trigger.get("apiKeys") or []):
            raise HTTPException(status_code=404, detail="There is no such flow for this API key")
        if not item.get("enabled"):
            raise HTTPException(status_code=409, detail="The flow is paused")
        raw = await request.body()
        if len(raw) > flows.MAX_BODY:
            raise HTTPException(status_code=413, detail=f"The body may be at most {flows.MAX_BODY // 1024} KB")
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            raise HTTPException(status_code=422, detail="The body must be JSON") from None
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="The body must be a JSON object")
        message_id = request.headers.get("Idempotency-Key", "").strip()[:200]
        run_id = ""
        if message_id:
            run_id, earlier = flows.repeated_run(item, key["id"], message_id)
            if earlier is not None:
                return JSONResponse(status_code=202, content={"runId": run_id, "status": earlier.get("status"), "repeated": True})
        wait = flows.over_limit(item, "webhook")
        if wait:
            raise HTTPException(status_code=429, detail=f"This flow is started too often; try again in {wait} s", headers={"Retry-After": str(wait)})
        run_id = flows.start(item, "webhook", {"key": key.get("name") or key["id"], "keyId": key["id"], "body": body},
                             f"API key {key.get('name') or key['id']}", run_id)
        if run_id is None:
            raise HTTPException(status_code=429, detail="Too many flows are waiting; try again in a minute")
        return JSONResponse(status_code=202, content={"runId": run_id, "status": "running"})
