"""Admin → Capacity: every instance of the service (from their heartbeats, cluster.py), what each is doing, whether
they share what they must share, and how many instances a number of people needs.

    GET /api/admin/cluster?people=1000
"""
from __future__ import annotations

import math
import os
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, Request

from backend.app import cluster

PEOPLE_PER_WEB = 75        # measured: one instance answers ~10 report-sized requests a second (DEPLOYMENT.md)
WEB_PER_WORKER = 4         # background and scheduled runs: one worker instance for about four web instances


def plan(people: int, workers_per_instance: int) -> dict[str, Any]:
    """Instances for `people` active at once (each clicking every few seconds)."""
    people = max(1, min(100_000, people))
    web = max(1, math.ceil(people / PEOPLE_PER_WEB))
    if web == 1:
        return {"people": people, "web": 0, "workers": 0, "all": 1, "total": 1, "jobWorkers": workers_per_instance,
                "advice": ["One instance (REPORTING_ROLE=all) carries this: it answers people and runs background reports."]}
    workers = max(1, math.ceil(web / WEB_PER_WORKER))
    advice = [
        f"{web} web instances behind the load balancer (REPORTING_ROLE=web) and {workers} worker instance(s) "
        f"(REPORTING_ROLE=worker) outside it.",
        "Every instance: the same system database (REPORTING_STORAGE mongodb / sql / postgresql), the same "
        "REPORTING_SECRETS_KEY and REPORTING_SESSION_SECRET, and REPORTING_EXPORT_DIR on one shared folder.",
        f"Background runs at the same time: {workers} × REPORTING_JOB_WORKERS ({workers_per_instance}) = "
        f"{workers * workers_per_instance}; raise REPORTING_JOB_WORKERS (up to 8) or add a worker when the queue grows.",
        f"System database connections: about {(web + workers) * 10} (10 per instance); check the database allows them.",
        f"Sign-ins cost ~0.25 s of CPU each: {people} people signing in within a minute need about "
        f"{max(1, math.ceil(people * 0.25 / 60))} core(s) for that alone.",
    ]
    return {"people": people, "web": web, "workers": workers, "all": 0, "total": web + workers,
            "jobWorkers": workers_per_instance, "advice": advice}


def _num(stats: dict[str, Any], group: str, name: str) -> int:
    value = (stats.get(group) or {}).get(name)
    return int(value) if isinstance(value, (int, float)) else 0


def view(people: int, workers_per_instance: int) -> dict[str, Any]:
    rows = cluster.instances()
    moment = cluster.now_ms()
    alive = [row for row in rows if row["alive"]]
    out_rows = []
    for row in rows:
        stats = row.get("stats") or {}
        downloads = stats.get("downloads") or {}
        out_rows.append({
            "instanceId": row["instanceId"], "name": row.get("name") or "", "role": row.get("role") or "all",
            "host": row.get("host") or "", "version": row.get("version") or "", "startedAt": row.get("startedAt") or "",
            "seenSecondsAgo": max(0, (moment - int(row.get("seenAt") or 0)) // 1000), "alive": row["alive"], "self": row["self"],
            "reports": {"running": _num(stats, "reports", "running"), "waiting": _num(stats, "reports", "waiting"),
                        "limit": _num(stats, "reports", "limit"), "turnedAway": _num(stats, "reports", "rejectedBusy")},
            "downloads": {"making": int(downloads.get("queued", 0)) + int(downloads.get("running", 0)) if isinstance(downloads, dict) else 0},
            "jobs": {"busy": _num(stats, "jobs", "busy"), "workers": _num(stats, "jobs", "workers")},
            "memoryMb": stats.get("memoryMb") or (int((stats.get("load") or {}).get("memoryUsed") or 0) >> 20) or None,
            "load": {"percent": (stats.get("load") or {}).get("memoryPercent"),
                     "limitMb": int((stats.get("load") or {}).get("memoryLimit") or 0) >> 20,
                     "heavy": _num(stats, "load", "heavyInside"), "busy": _num(stats, "load", "shed")},
            "sharesExportFolder": cluster.sees_folder_of(row["instanceId"]) if row["alive"] else None,
        })
    jobs_seen = next((row.get("stats", {}).get("jobs") for row in alive if (row.get("stats") or {}).get("jobs")), {}) or {}
    totals = {
        "instances": len(alive), "web": sum(1 for row in alive if row.get("role") == "web"),
        "workers": sum(1 for row in alive if row.get("role") in ("worker", "all")),
        "reportsRunning": sum(item["reports"]["running"] for item in out_rows if item["alive"]),
        "reportsWaiting": sum(item["reports"]["waiting"] for item in out_rows if item["alive"]),
        "reportPlaces": sum(item["reports"]["limit"] for item in out_rows if item["alive"] and item["role"] != "worker"),
        "downloadsMaking": sum(item["downloads"]["making"] for item in out_rows if item["alive"]),
        "jobWorkers": sum(item["jobs"]["workers"] for item in out_rows if item["alive"] and item["role"] in ("worker", "all")),
        "jobsBusy": sum(item["jobs"]["busy"] for item in out_rows if item["alive"]),
        "queued": int(jobs_seen.get("queued", 0)),
    }
    warnings = []
    if not cluster.shared():
        warnings.append("The system database is the files backend: only one instance can run. Use REPORTING_STORAGE "
                        "mongodb / sql / postgresql for several instances.")
    if any(item["alive"] and item["sharesExportFolder"] is False for item in out_rows):
        warnings.append("Some instances do not see the same export folder: point REPORTING_EXPORT_DIR of every instance at "
                        "one shared folder, or their downloads and big exports are found only on the instance that made them.")
    if totals["instances"] and not totals["workers"]:
        warnings.append("No instance runs background reports (every one is REPORTING_ROLE=web): queued runs wait. "
                        "Start a worker (REPORTING_ROLE=worker).")
    if len(alive) > 1 and not os.getenv("REPORTING_SECRETS_KEY", "").strip():
        warnings.append("REPORTING_SECRETS_KEY is not set: runs with sensitive values (masked parameters) are made by the "
                        "instance that queued them, not by the workers.")
    from backend.app import overload  # noqa: PLC0415
    hot = [item["name"] or item["host"] for item in out_rows
           if item["alive"] and (item["load"]["percent"] or 0) >= overload.shed_percent()]
    if hot:
        warnings.append(f"{', '.join(hot)}: memory above {overload.shed_percent()}% of the container limit, new heavy work is "
                        "answered 'busy'. Add web instances or give them more memory (docs/ARCHITECTURE_LOAD_AND_TOKENS.md).")
    if totals["queued"] > max(10, totals["jobWorkers"] * 5):
        warnings.append(f"{totals['queued']} background runs are waiting: add a worker instance or raise REPORTING_JOB_WORKERS.")
    return {"instances": out_rows, "totals": totals, "scheduler": _holder_name(rows), "warnings": warnings,
            "this": cluster.status(), "plan": plan(people, workers_per_instance), "peoplePerWeb": PEOPLE_PER_WEB}


def _holder_name(rows: list[dict[str, Any]]) -> str:
    held = cluster.holder("scheduler")
    match = next((row for row in rows if row["instanceId"] == held), None)
    return (match.get("name") or held) if match else held


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    @app.get("/api/admin/cluster")
    def get_capacity(request: Request, people: int = 1000) -> dict[str, Any]:
        ctx.require_admin(request)
        return view(people, ctx.job_runner.workers)
