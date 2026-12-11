"""Admin → Automations: signed webhooks to n8n, Zapier, Make or an own server (see backend/app/automations.py)."""
from __future__ import annotations

import re
import secrets
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from backend.app import automations
from backend.app.db import model
from backend.app.logs import LOG
from backend.app.security import webhooks
from backend.app.storage.files import normalize_folder_path

NAME_PATTERN = re.compile(r"^[\w .@()-]{2,64}$")
ID_PATTERN = re.compile(r"^au_[a-f0-9]{12}$")


def view(item: dict[str, Any]) -> dict[str, Any]:
    """What the Admin page shows (never the secret)."""
    out = {name: item.get(name) for name in ("id", "name", "url", "events", "folders", "createdBy", "lastStatus", "lastResult")}
    out["url"] = webhooks.shown_url(item.get("url") or "")          # the rest of it works like a password: never shown again
    out.update({"enabled": bool(item.get("enabled")), "createdAt": model.iso(item.get("createdAt")),
                "updatedAt": model.iso(item.get("updatedAt")), "lastSentAt": model.iso(item.get("lastSentAt")),
                "folders": list(item.get("folders") or [])})
    return out


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    require_admin = ctx.require_admin
    json_body = ctx.json_body

    def clean(payload: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
        merged = {**(current or {}), **payload}
        if current and merged.get("url") == webhooks.shown_url(current["url"]):
            merged["url"] = current["url"]                      # the page sends back what it was shown: unchanged
        name = str(merged.get("name") or "").strip()
        if not NAME_PATTERN.fullmatch(name):
            raise HTTPException(status_code=422, detail="Name: 2-64 letters, numbers, spaces, dot, @, _, ( ) or - (e.g. n8n invoices)")
        if any(a["id"] != (current or {}).get("id") and str(a.get("name", "")).casefold() == name.casefold() for a in automations.load()):
            raise HTTPException(status_code=409, detail="An automation with this name already exists")
        try:
            url = webhooks.check_url(str(merged.get("url") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        events = merged.get("events")
        if not isinstance(events, list) or not events or any(e not in automations.EVENTS for e in events):
            raise HTTPException(status_code=422, detail=f"Choose at least one event: {', '.join(automations.EVENTS)}")
        folders: list[str] = []
        for raw in merged.get("folders") or []:
            try:
                folder = normalize_folder_path(raw)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
            if folder not in folders:
                folders.append(folder)
        if len(folders) > 50:
            raise HTTPException(status_code=422, detail="At most 50 folders")
        return {"name": name, "url": url, "events": list(dict.fromkeys(events)), "folders": folders,
                "enabled": merged.get("enabled") is not False}

    def found(automation_id: str) -> dict[str, Any]:
        item = automations.get(automation_id) if ID_PATTERN.fullmatch(automation_id or "") else None
        if item is None:
            raise HTTPException(status_code=404, detail="There is no such automation")
        return item

    @app.get("/api/admin/automations")
    def automations_list(request: Request) -> dict[str, Any]:
        require_admin(request)
        return {"automations": [view(item) for item in automations.load()],
                "events": [{"name": name, "text": text} for name, text in automations.EVENTS.items()],
                "limit": automations.MAX_AUTOMATIONS}

    @app.post("/api/admin/automations")
    async def automations_create(request: Request) -> dict[str, Any]:
        require_admin(request)
        record = clean(await json_body(request))
        if len(automations.load()) >= automations.MAX_AUTOMATIONS:
            raise HTTPException(status_code=409, detail=f"At most {automations.MAX_AUTOMATIONS} automations: delete one first")
        stamp = model.now()
        record.update({"id": f"au_{secrets.token_hex(6)}", "createdBy": str(request.state.actor or "")[:128],
                       "createdAt": stamp, "updatedAt": stamp})
        secret = automations.new_secret()
        automations.set_secret(record["id"], secret)
        automations.save(record)
        LOG.info("Automation %s (%s) created by %s", record["id"], record["name"], request.state.actor)
        ctx.audit_event(request, "automation.created", record["id"], {"name": record["name"], "events": record["events"],
                                                                       "host": webhooks.urlparse(record["url"]).hostname})
        return {"automation": view(record), "secret": secret,
                "note": "Copy the signing secret now: it is shown only once. The receiver checks X-Reporting-Signature with it."}

    @app.put("/api/admin/automations/{automation_id}")
    async def automations_update(automation_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        current = found(automation_id)
        record = {**current, **clean(await json_body(request), current), "updatedAt": model.now()}
        automations.save(record)
        ctx.audit_event(request, "automation.updated", automation_id, {"name": record["name"], "events": record["events"],
                                                                        "enabled": record["enabled"]})
        return {"automation": view(record)}

    @app.post("/api/admin/automations/{automation_id}/secret")
    def automations_new_secret(automation_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        found(automation_id)
        secret = automations.new_secret()
        automations.set_secret(automation_id, secret)
        ctx.audit_event(request, "automation.secret", automation_id, {})
        return {"secret": secret, "note": "The old secret stops working now. Put this one in the receiving tool."}

    @app.post("/api/admin/automations/{automation_id}/test")
    def automations_test(automation_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        item = found(automation_id)
        payload = {"id": f"evt_{secrets.token_hex(8)}", "at": model.iso(model.now()),
                   "data": {"automation": item["name"], "message": "A test from the reporting service. The signature is real."}}
        ok, result = automations.send_now(item, automations.TEST_EVENT, payload)
        return {"ok": ok, "result": result, "event": automations.TEST_EVENT}

    @app.get("/api/admin/automations/{automation_id}/deliveries")
    def automations_deliveries(automation_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        found(automation_id)
        return {"deliveries": [{**row, "sentAt": model.iso(row.get("sentAt"))} for row in automations.deliveries(automation_id)]}

    @app.delete("/api/admin/automations/{automation_id}")
    def automations_delete(automation_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        item = found(automation_id)
        automations.delete(automation_id)
        ctx.audit_event(request, "automation.deleted", automation_id, {"name": item["name"]})
        return {"deleted": automation_id}
