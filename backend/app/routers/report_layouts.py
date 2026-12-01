"""My layouts: a report design a Designer user keeps as a starting point ("Choose a layout" → My layouts).

    GET    /api/designer/layouts          -> {mine: [...], shared: [...]}   shared = other people's layouts for the team
    GET    /api/designer/layouts/{id}     -> {layout: {..., design}}        one layout with its design (to use it)
    POST   /api/designer/layouts          {name, description, design, team}
    PUT    /api/designer/layouts/{id}     the owner renames it, changes it, or shares / unshares it
    DELETE /api/designer/layouts/{id}     the owner deletes it

A layout is private to its owner unless "team" is true; then everyone with the Designer right sees it and may use it
(a copy goes into their report; the layout itself stays the owner's). Only the design is kept — no data, no query,
no data adapter — so a layout never carries anything that would let someone read data they may not read.
"""
from __future__ import annotations

import json
import re
import secrets
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from backend.app.db import model
from backend.app.db.entities import REPORT_LAYOUTS, get_entities

ID = re.compile(r"^ly_[a-f0-9]{12}$")
MAX_DESIGN_BYTES = 3 * 1024 * 1024          # a design with a few small images; a page of base64 photos is too much
MAX_PER_USER = 200
# only the drawing goes into a layout: where the data comes from stays with each report
DESIGN_KEYS = ("page", "bands", "groups", "variables", "calculatedFields", "functions", "fieldFormats", "styles", "fonts",
               "datasets", "sort", "filterExpression", "parameters")
DROP_IN_DATASETS = ("connectionId", "querySource", "collection")


def _clean_design(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not isinstance(raw.get("bands"), dict) or not isinstance(raw.get("page"), dict):
        raise HTTPException(status_code=422, detail="Send the report design (page and bands)")
    design = {key: raw[key] for key in DESIGN_KEYS if key in raw}
    # sub-datasets keep their name, fields and parameters (Tables use them) but not their adapter or query
    if isinstance(design.get("datasets"), list):
        design["datasets"] = [{k: v for k, v in d.items() if k not in DROP_IN_DATASETS} | {"connectionId": "", "querySource": ""}
                              for d in design["datasets"] if isinstance(d, dict)]
    size = len(json.dumps(design, separators=(",", ":"), default=str))
    if size > MAX_DESIGN_BYTES:
        raise HTTPException(status_code=413, detail=f"The layout is too big to keep ({size // 1024:,} KB; at most {MAX_DESIGN_BYTES // 1024:,} KB)."
                                                    " Large pictures are the usual cause: use smaller images.")
    return design


def register(app: FastAPI, ctx: SimpleNamespace) -> None:

    def me(request: Request) -> str:
        """The signed-in Designer user (or the admin token)."""
        ctx.require_admin(request, "designer")
        return str(getattr(request.state, "actor", "") or "admin token")[:128]

    def mine(item: dict[str, Any], user: str) -> bool:
        return str(item.get("owner", "")).casefold() == user.casefold()

    def view(item: dict[str, Any], user: str, *, design: bool = False) -> dict[str, Any]:
        out = {key: item.get(key) for key in ("id", "name", "description", "owner", "page", "createdAt", "updatedAt")}
        out |= {"team": bool(item.get("team")), "mine": mine(item, user)}
        if design:
            out["design"] = item.get("design")
        return out

    def clean(payload: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
        merged = {**(current or {}), **payload}
        name = str(merged.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail="Give the layout a name")
        if len(name) > 80:
            raise HTTPException(status_code=422, detail="The name is at most 80 characters")
        design = _clean_design(payload["design"]) if "design" in payload else (current or {}).get("design")
        if design is None:
            raise HTTPException(status_code=422, detail="Send the report design (page and bands)")
        page = design.get("page") or {}
        summary = {"width": int(page.get("width") or 0), "height": int(page.get("height") or 0),
                   "elements": sum(len(b.get("elements") or []) for b in (design.get("bands") or {}).values() if isinstance(b, dict))}
        return {"name": name, "description": str(merged.get("description") or "").strip()[:300], "design": design,
                "page": summary, "team": merged.get("team") is True}

    def readable(layout_id: str, user: str) -> dict[str, Any]:
        item = get_entities().get(REPORT_LAYOUTS, layout_id) if ID.fullmatch(layout_id or "") else None
        if item is None or not (mine(item, user) or item.get("team")):
            raise HTTPException(status_code=404, detail="There is no such layout in your list")
        return item

    def owned(layout_id: str, user: str) -> dict[str, Any]:
        item = readable(layout_id, user)
        if not mine(item, user):
            raise HTTPException(status_code=403, detail=f"Only {item.get('owner')} can change this layout; use it and save your own")
        return item

    @app.get("/api/designer/layouts")
    def layouts_list(request: Request) -> dict[str, Any]:
        user = me(request)
        items = sorted(get_entities().find(REPORT_LAYOUTS), key=lambda item: str(item.get("name", "")).casefold())
        return {"mine": [view(i, user) for i in items if mine(i, user)],
                "shared": [view(i, user) for i in items if not mine(i, user) and i.get("team")], "me": user}

    @app.get("/api/designer/layouts/{layout_id}")
    def layouts_get(layout_id: str, request: Request) -> dict[str, Any]:
        user = me(request)
        return {"layout": view(readable(layout_id, user), user, design=True)}

    @app.post("/api/designer/layouts")
    async def layouts_create(request: Request) -> dict[str, Any]:
        user = me(request)
        record = clean(await ctx.json_body(request))
        if sum(1 for i in get_entities().find(REPORT_LAYOUTS, {"owner": user})) >= MAX_PER_USER:
            raise HTTPException(status_code=409, detail=f"You keep {MAX_PER_USER} layouts already: delete one first")
        stamp = model.iso(model.now())
        record.update({"id": f"ly_{secrets.token_hex(6)}", "owner": user, "createdAt": stamp, "updatedAt": stamp})
        get_entities().put(REPORT_LAYOUTS, record)
        return {"layout": view(record, user)}

    @app.put("/api/designer/layouts/{layout_id}")
    async def layouts_update(layout_id: str, request: Request) -> dict[str, Any]:
        user = me(request)
        current = owned(layout_id, user)
        record = {**current, **clean(await ctx.json_body(request), current), "updatedAt": model.iso(model.now())}
        get_entities().put(REPORT_LAYOUTS, record)
        return {"layout": view(record, user)}

    @app.delete("/api/designer/layouts/{layout_id}")
    def layouts_delete(layout_id: str, request: Request) -> dict[str, Any]:
        user = me(request)
        owned(layout_id, user)
        get_entities().delete(REPORT_LAYOUTS, layout_id)
        return {"deleted": layout_id}
