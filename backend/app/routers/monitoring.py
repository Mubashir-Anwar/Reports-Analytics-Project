"""Monitoring endpoints (backend/app/monitoring.py).

  * GET  /metrics                        Prometheus text format; Authorization: Bearer REPORTING_METRICS_TOKEN
                                         (or the admin token / an admin's sign-in)
  * GET  /api/admin/monitoring           Admin → Monitoring: alerts, recent runs, system database, memory, rules
  * POST /api/admin/monitoring/check     run the checks now
  * POST /api/admin/monitoring/test      send a test alert to the configured e-mail and webhook
"""
from __future__ import annotations

import os
import secrets
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from backend.app import monitoring


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    require_admin = ctx.require_admin

    def metrics_allowed(request: Request) -> bool:
        token = os.getenv("REPORTING_METRICS_TOKEN", "").strip()
        given = request.headers.get("Authorization", "")
        if token and given.startswith("Bearer ") and secrets.compare_digest(given[7:].strip(), token):
            return True
        try:
            require_admin(request)
            return True
        except HTTPException:
            return False

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request) -> PlainTextResponse:
        if not metrics_allowed(request):
            raise HTTPException(status_code=401, detail="Send Authorization: Bearer <REPORTING_METRICS_TOKEN>",
                                headers={"WWW-Authenticate": "Bearer"})
        return PlainTextResponse(monitoring.prometheus(ctx.monitor), media_type="text/plain; version=0.0.4; charset=utf-8")

    @app.get("/api/admin/monitoring")
    def monitoring_state(request: Request) -> dict[str, Any]:
        require_admin(request)
        return ctx.monitor.state()

    @app.post("/api/admin/monitoring/check")
    def monitoring_check(request: Request) -> dict[str, Any]:
        require_admin(request)
        ctx.monitor.check()
        return ctx.monitor.state()

    @app.post("/api/admin/monitoring/test")
    def monitoring_test(request: Request) -> dict[str, Any]:
        require_admin(request)
        state = ctx.monitor.state()["notifications"]
        if not state["email"] and not state["webhook"]:
            raise HTTPException(status_code=409, detail="Set REPORTING_ALERT_EMAIL and/or REPORTING_ALERT_WEBHOOK_URL first")
        sent = monitoring.notify("test", "test", {"severity": "info", "summary": "Test alert from Admin → Monitoring",
                                                  "detail": ["Nothing is wrong: this checks that alerts reach you."]})
        ctx.audit_event(request, "alert.test", "monitoring", {"sent": sent})
        return {"sent": sent}
