"""Admin → Deployment record (super admins only): the record, its notes, and the Markdown / PDF download."""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from backend.app import deploy_record


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    require_admin = ctx.require_admin

    def require_super_admin(request: Request) -> str:
        """A signed-in super admin, or the admin token (automation already has every right)."""
        require_admin(request)
        session = getattr(request.state, "session", None)
        if session is not None and not session.get("superAdmin"):
            raise HTTPException(status_code=403, detail="Only a super admin can open the deployment record")
        return getattr(request.state, "actor", "") or "admin token"

    @app.get("/api/admin/deploy-record")
    def get_record(request: Request) -> dict[str, Any]:
        require_super_admin(request)
        return deploy_record.record()

    @app.put("/api/admin/deploy-record/notes")
    async def put_notes(request: Request) -> dict[str, Any]:
        who = require_super_admin(request)
        body = await ctx.json_body(request)
        try:
            saved = deploy_record.save_notes(body.get("values") if isinstance(body, dict) else None, by=who)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ctx.audit_event(request, "deploy.notes_saved", "deployment record", {"fields": sorted((body or {}).get("values", {}))})
        return saved

    @app.get("/api/admin/deploy-record/download")
    def download(request: Request, format: str = "md") -> Response:  # noqa: A002 - the query parameter's name
        require_super_admin(request)
        if format not in ("md", "pdf"):
            raise HTTPException(status_code=400, detail="format must be md or pdf")
        data = deploy_record.record()
        server = re.sub(r"[^A-Za-z0-9._-]+", "-", data["service"]["server"]).strip("-") or "server"
        name = f"deployment-record-{server}-{data['generatedAt'][:10]}.{format}"
        ctx.audit_event(request, "deploy.record_downloaded", "deployment record", {"format": format})
        headers = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}
        if format == "pdf":
            return Response(deploy_record.pdf(data), media_type="application/pdf", headers=headers)
        return Response(deploy_record.markdown(data), media_type="text/markdown; charset=utf-8", headers=headers)
