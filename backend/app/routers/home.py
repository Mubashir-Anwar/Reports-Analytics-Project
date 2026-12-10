"""/home after signing in: a short summary of what this account can do and what is there already.

    GET /api/home    parts by right: {designer, server, query, analytics, admin}; an account sees only its own parts
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request

from backend.app.analytics import store as analytics_store
from backend.app.connectors.profiles import AREAS, profiles_in, visible_to
from backend.app.db import get_records
from backend.app.logs import LOG
from backend.app.security import permissions
from backend.app.security.access import enabled_areas
from backend.app.security.users import load_users

RECENT = 4
QUIET_ACTIONS = {"auth.login", "auth.logout", "auth.session_replaced"}   # not worth a line on Home


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    def designer(_session: dict[str, Any]) -> dict[str, Any]:
        drafts = [ctx.workspace_summary(data) for _, data in ctx.workspace_entries()]
        drafts.sort(key=lambda item: item.get("updatedAt") or "", reverse=True)
        return {"reports": len(drafts), "notPublished": sum(not item["onServer"] for item in drafts),
                "recent": [{name: item[name] for name in ("id", "title", "folder", "updatedAt")} for item in drafts[:RECENT]]}

    def server(session: dict[str, Any]) -> dict[str, Any]:
        rules = permissions.load_rules()
        reports = [item for item in ctx.published_report_summaries() if permissions.level(session, item["folder"], rules) >= permissions.RUN]
        return {"reports": len(reports), "folders": len({item["folder"] for item in reports})}

    def analytics(session: dict[str, Any]) -> dict[str, Any]:
        rules = permissions.load_rules()
        boards = [item for item in analytics_store.dashboards()
                  if permissions.level(session, item.get("folder") or "Analytics", rules) >= permissions.RUN]
        boards.sort(key=lambda item: item.get("updatedAt") or "", reverse=True)
        own = [item for item in boards if not item.get("sample")]   # the demo dashboards (synthetic data) show only in Analytics
        return {"dashboards": len(own), "datasets": len([d for d in analytics_store.datasets() if not d.get("sample")]),
                "mayModel": bool(session.get("superAdmin")) or bool(set(session["rights"]) & {"designer", "admin"}),
                "recent": [{"id": item["id"], "name": item.get("name"), "tiles": len(item.get("tiles") or []),
                            "updatedAt": item.get("updatedAt")} for item in own[:RECENT]]}

    def query(_session: dict[str, Any]) -> dict[str, Any]:
        return {}

    def admin(_session: dict[str, Any]) -> dict[str, Any]:
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        failed = [run for run in get_records().runs(since=since, limit=500) if run.get("status") == "failed"]
        return {"users": sum(not user.get("temporary") for user in load_users()), "failedRuns24h": len(failed)}

    @app.get("/api/home")
    def home(request: Request) -> dict[str, Any]:
        session = ctx.current_session(request)
        if session is None:
            raise HTTPException(status_code=401, detail="Sign in first")
        parts: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "designer": designer, "server": server, "query": query, "analytics": analytics, "admin": admin}
        out: dict[str, Any] = {}
        me = str(session.get("username") or "")
        administrator = bool(session.get("superAdmin")) or "admin" in session["rights"]
        areas = enabled_areas()
        for right, part in parts.items():
            if right not in session["rights"] or (right != "query" and right not in areas):
                continue
            try:
                out[right] = part(session)
                if right in AREAS:                             # every part has its own data sources (the ones this person sees)
                    out[right]["dataSources"] = sum(visible_to(item, me, administrator) for item in profiles_in(right))
            except Exception:  # noqa: BLE001 - one part that cannot be read must not hide the others
                LOG.exception("Home: the %s summary could not be made", right)
                out[right] = {}
        try:
            out["activity"] = activity(me)
        except Exception:  # noqa: BLE001 - the activity is a nice-to-have
            LOG.exception("Home: the activity could not be read")
            out["activity"] = {"events": [], "runs7d": 0, "failed7d": 0, "days": []}
        return out

    def activity(me: str) -> dict[str, Any]:
        """This person's own last steps (audit events) and report runs of the last 7 days, by day."""
        records = get_records()
        since = datetime.now(timezone.utc) - timedelta(days=14)          # this week, and the one before to compare with
        events = [{"at": str(item.get("at") or ""), "action": item.get("action") or "", "target": item.get("target") or ""}
                  for item in records.events(actor=me, limit=40) if item.get("action") not in QUIET_ACTIONS][:8]
        every = records.runs(actor=me, since=since, limit=2000)
        today = datetime.now(timezone.utc).date()
        first, before = (today - timedelta(days=6)).isoformat(), (today - timedelta(days=13)).isoformat()
        runs = [run for run in every if str(run.get("startedAt") or "")[:10] >= first]
        earlier = sum(before <= str(run.get("startedAt") or "")[:10] < first for run in every)
        days = []
        for back in range(6, -1, -1):
            day = (today - timedelta(days=back)).isoformat()
            mine = [run for run in runs if str(run.get("startedAt") or "")[:10] == day]
            days.append({"day": day, "runs": len(mine), "failed": sum(run.get("status") == "failed" for run in mine)})
        return {"events": events, "runs7d": len(runs), "earlier7d": earlier, "failed7d": sum(run.get("status") == "failed" for run in runs), "days": days}
