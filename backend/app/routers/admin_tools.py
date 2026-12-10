"""/admin → System database and Developer tools.

  * GET  /api/admin/system-db             where the service keeps its own data now (and a saved choice for the next start)
  * POST /api/admin/system-db/test        connect to another database (SQL Server, PostgreSQL, MySQL, Oracle, SQLite, MongoDB)
  * POST /api/admin/system-db/switch      copy the current data there and save the choice (.env); used after a restart
  * GET  /api/branding                    the product name and tagline (public: the sign-in page shows them)
  * PUT  /api/admin/branding              rename the product (super admin)
  * PUT  /api/admin/ui-style              the default page style (PixelFX, Studio, Bold) for users without their own
  * GET  /api/admin/capacity              how busy the report server is: places in use, waiting, turned away; limits
  * GET  /api/admin/traffic               who calls, how often; POST / DELETE /api/admin/traffic/blocks: block an address
  * GET  /api/admin/postman/collection.json, /api/admin/postman/environment.json   the Postman files for this server

Choosing the database is for super admins only (it holds every account and secret)."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from backend.app import branding, limits, traffic, ui_style
from backend.app.constants import PROJECT_ROOT
from backend.app.logs import LOG
from backend.app.security.access import client_address
from backend.app.storage import switch

POSTMAN_DIR = PROJECT_ROOT / "postman"
COLLECTION = "Reporting-Service.postman_collection.json"
ENVIRONMENT = "Local.postman_environment.json"


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    require_admin = ctx.require_admin
    json_body = ctx.json_body

    def require_super_admin(request: Request) -> None:
        require_admin(request)
        session = getattr(request.state, "session", None)
        if session is not None and not session.get("superAdmin"):
            raise HTTPException(status_code=403, detail="Only a super admin may choose the system database")

    def form_url(payload: dict[str, Any]) -> str:
        try:
            return switch.build_url(payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.get("/api/branding")
    def get_branding() -> dict[str, str]:
        return {**branding.branding(), "style": ui_style.default_style()}

    @app.put("/api/admin/ui-style")
    async def put_ui_style(request: Request) -> dict[str, Any]:
        """{"style": "unikrew" | "pixelfx" | "studio" | "bold"}: the style of every page for users who did not pick their own."""
        require_admin(request)
        ctx.require_json_request(request)
        payload = await json_body(request)
        before = ui_style.default_style()
        try:
            style = ui_style.save_default(payload.get("style"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        ctx.audit_event(request, "ui_style.default_changed", style, {"before": before, "after": style})
        return {"style": style, "styles": list(ui_style.STYLES)}

    @app.get("/brand/logo", include_in_schema=False)
    def brand_logo() -> Response:
        """The product logo for every page (public: the sign-in page shows it). The own one, else the built-in mark."""
        own = branding.logo_file()
        if own is None:
            return FileResponse(ctx.ui_directory / "brand" / "logo.svg", media_type="image/svg+xml",
                                headers={"Cache-Control": "no-cache"})
        data, kind = own
        return Response(data, media_type=kind, headers={
            "Cache-Control": "public, max-age=31536000, immutable",           # the address carries ?v=<version>
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
            "X-Content-Type-Options": "nosniff"})

    @app.put("/api/admin/branding")
    async def put_branding(request: Request) -> dict[str, str]:
        require_admin(request)
        session = getattr(request.state, "session", None)
        if session is not None and not session.get("superAdmin"):
            raise HTTPException(status_code=403, detail="Only a super admin may rename the product")
        ctx.require_json_request(request)
        payload = await json_body(request)
        before = branding.branding()
        try:
            saved = branding.save_branding(payload.get("name", ""), payload.get("tagline", ""),
                                           payload["logo"] if "logo" in payload else ...)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        ctx.audit_event(request, "branding.changed", saved["name"], {"before": before, "after": saved})
        return saved

    @app.get("/api/admin/capacity")
    def capacity(request: Request) -> dict[str, Any]:
        """Places for report runs in this process (services/capacity.py), background workers and the row limits."""
        require_admin(request)
        from backend.app.jobs import store as job_store  # noqa: PLC0415
        from backend.app.rendering.spool import export_directory  # noqa: PLC0415
        settings = ctx.settings
        active = [run for run in job_store.load_runs() if run.get("status") in ("queued", "running")]
        return {
            "now": ctx.run_gate.stats(),
            "background": {"workers": ctx.job_runner.workers, "queued": sum(r["status"] == "queued" for r in active),
                           "running": sum(r["status"] == "running" for r in active)},
            "limits": {"maxRows": settings.max_rows, "queryTimeMs": settings.max_time_ms, "exportMaxRows": settings.export_max_rows,
                       "exportTimeMs": settings.export_max_time_ms, "maxConcurrent": settings.max_concurrent,
                       "maxPerCaller": settings.max_per_caller, "queueWaitSeconds": settings.queue_wait_seconds},
            "exportDirectory": str(export_directory()),
        }

    def traffic_view() -> dict[str, Any]:
        """This process's numbers, and how many web processes there are: each counts on its own (traffic.py)."""
        from backend.app import cluster  # noqa: PLC0415
        try:
            web = sum(1 for item in cluster.instances(include_gone=False) if item.get("role") != "worker")
        except Exception:  # noqa: BLE001 - the number is only shown
            web = 1
        return {**traffic.GUARD.view(), "webProcesses": max(1, web), "instance": cluster.INSTANCE_ID}

    @app.get("/api/admin/traffic")
    def get_traffic(request: Request) -> dict[str, Any]:
        """Who is calling this server process, how often, and which addresses are blocked."""
        require_admin(request)
        return traffic_view()

    @app.post("/api/admin/traffic/blocks")
    async def block_address(request: Request) -> dict[str, Any]:
        """{"address": IP or network, "minutes": 0 = until it is removed, "reason"}"""
        require_admin(request)
        ctx.require_json_request(request)
        payload = await json_body(request)
        minutes = payload.get("minutes") or 0
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 0 <= minutes <= 525_600:
            raise HTTPException(status_code=422, detail="minutes: 0 (until it is removed) to 525600")
        try:
            item = await run_in_threadpool(traffic.add_block, str(payload.get("address") or ""), minutes=minutes,
                                           reason=str(payload.get("reason") or ""), by=str(getattr(request.state, "actor", "") or "admin"),
                                           own=client_address(request))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        ctx.audit_event(request, "traffic.blocked", item["address"], {"minutes": minutes, "reason": item["reason"]})
        return traffic_view()

    @app.delete("/api/admin/traffic/blocks")
    async def unblock_address(request: Request) -> dict[str, Any]:
        """{"address"}: also ends an automatic block."""
        require_admin(request)
        ctx.require_json_request(request)
        address = str((await json_body(request)).get("address") or "")
        if not await run_in_threadpool(traffic.remove_block, address):
            raise HTTPException(status_code=404, detail="This address is not blocked")
        ctx.audit_event(request, "traffic.unblocked", address, {})
        return traffic_view()

    @app.get("/api/admin/limits")
    def get_limits(request: Request) -> dict[str, Any]:
        """Every limit (reports, downloads, analytics, API) with its value now and where it comes from."""
        require_admin(request)
        return limits.describe()

    @app.put("/api/admin/limits")
    async def put_limits(request: Request) -> dict[str, Any]:
        """{"values": {ENV_NAME: value | null}}: null goes back to the environment variable / default.
        Takes effect on every server within limits.LIVE_SECONDS, without a restart."""
        require_admin(request)
        ctx.require_json_request(request)
        payload = await json_body(request)
        before = {item["key"]: item["value"] for item in limits.describe()["limits"]}
        actor = str(getattr(request.state, "actor", "") or "admin")
        try:
            result = limits.save(payload.get("values") if isinstance(payload, dict) else None, by=actor)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        after = {item["key"]: item["value"] for item in result["limits"]}
        changed = {key: {"before": before[key], "after": after[key]} for key in after if before.get(key) != after[key]}
        ctx.audit_event(request, "limits.changed", ", ".join(changed) or "no change", {"changed": changed})
        ctx.run_gate.stats()                      # the report places follow at once on this server
        return result

    @app.get("/api/admin/system-db")
    def system_db(request: Request) -> dict[str, Any]:
        require_admin(request)
        session = getattr(request.state, "session", None)
        return {**switch.current(), "youMayChange": session is None or bool(session.get("superAdmin"))}

    @app.post("/api/admin/system-db/test")
    async def system_db_test(request: Request) -> dict[str, Any]:
        require_super_admin(request)
        url = form_url(await json_body(request))
        return switch.test(url)

    @app.post("/api/admin/system-db/switch")
    async def system_db_switch(request: Request) -> dict[str, Any]:
        require_super_admin(request)
        payload = await json_body(request)
        url = form_url(payload)
        from backend.app.storage.store import storage_settings  # noqa: PLC0415
        if url == storage_settings()[1]:
            raise HTTPException(status_code=409, detail="The service already uses this database")
        checked = switch.test(url)
        if not checked["ok"]:
            raise HTTPException(status_code=400, detail=f"Cannot use this database: {checked['message']}")
        copied: dict[str, int] | None = None
        if payload.get("copy", True):
            try:
                copied = switch.copy_current_to(url, overwrite=bool(payload.get("overwrite")))
            except Exception as exc:  # noqa: BLE001
                LOG.exception("Copying the data to the new system database failed")
                raise HTTPException(status_code=500, detail=f"Copying the data failed: {switch._clean_error(exc, url)}") from None
        saved = switch.save_choice(url)
        details = {"to": checked["label"], "url": checked["url"], "copied": copied, "saved": saved["saved"]}
        ctx.audit_event(request, "storage.switched", checked["label"], details)
        LOG.warning("System database chosen in Admin: %s (%s); restart to use it", checked["label"], checked["url"])
        return {**saved, "copied": copied, "target": {k: checked[k] for k in ("backend", "label", "family", "url")}}

    def postman_file(name: str) -> dict[str, Any]:
        path = POSTMAN_DIR / name
        if not path.exists():
            raise HTTPException(status_code=404, detail="The Postman files are not on this server (postman/ folder)")
        return json.loads(path.read_text(encoding="utf-8"))

    @app.get("/api/admin/postman/collection.json")
    def postman_collection(request: Request) -> JSONResponse:
        require_admin(request)
        return JSONResponse(postman_file(COLLECTION), headers={"Content-Disposition": f'attachment; filename="{COLLECTION}"'})

    @app.get("/api/admin/postman/environment.json")
    def postman_environment(request: Request) -> JSONResponse:
        """The environment for this server: its address and the signed-in user filled in; secrets stay empty."""
        require_admin(request)
        environment = postman_file(ENVIRONMENT)
        session = getattr(request.state, "session", None) or {}
        base = str(request.base_url).rstrip("/")
        fill = {"baseUrl": base, "username": session.get("username", "admin")}
        if request.url.hostname not in ("localhost", "127.0.0.1", "::1"):   # a real server: the collection only reads there
            fill.update(stage="production", allowChanges="false", mongoUri="")
        for item in environment.get("values", []):
            if item.get("key") in fill:
                item["value"] = fill[item["key"]]
        environment["name"] = f"{branding.brand_name()} — {request.url.hostname}"
        name = "Reporting-Service.postman_environment.json"
        return JSONResponse(environment, headers={"Content-Disposition": f'attachment; filename="{name}"'})
