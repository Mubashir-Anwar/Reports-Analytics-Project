"""Ask AI in Analytics, Designer, Pipelines and the Report Server: tools to look, and proposals to change.

Looking: every tool needs the right of its area and shows only what the person may see (folder permissions for
datasets, dashboards and reports; their own schedules and runs unless they are an administrator).

Changing: a "propose_*" tool never changes anything. It checks that the person may do it now, then hands back an
action (method, path, body and a plain summary) that Ask AI shows as a card with Yes / No. Only Yes sends the
request, from the person's own browser to the same endpoint the app's own button uses, so every right and
permission is checked again at that moment and the change goes in the audit trail under their name.
"""
from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException

from backend.app.ai.tools import MAX_ROWS, STR, Caller, Tool, ToolRefused, _int, _obj

MAX_PROPOSALS = 5                     # actions one question may propose
INT = {"type": "integer"}
FIELD = {"type": "object", "description": "{column, dataset?} (a column of the dataset, or of a related one)"}
VALUE = {"type": "object", "description": "{column, agg: sum|avg|min|max|count|distinct|countrows|median}"}
FILTER = {"type": "object", "description": "{column, op: in|not_in|eq|ne|gt|gte|lt|lte|between|contains, values: [...]}"}
VISUAL = {"dataset": {**STR, "description": "dataset id (ds_…) from list_datasets"},
          "groupBy": {"type": "array", "items": FIELD, "description": "at most 3"},
          "values": {"type": "array", "items": VALUE, "description": "at most 8"},
          "filters": {"type": "array", "items": FILTER}, "limit": INT}
TILE = {"type": "object", "description": "{type: kpi|column|bar|line|area|pie|donut|table, title, dataset, groupBy, values, filters, w (1-12), h}"}


# ------------------------------------------------------------------ who may see what
def _level(caller: Caller, folder: str) -> int:
    from backend.app.security import permissions  # noqa: PLC0415
    if caller.session is None:                                 # the admin token
        return permissions.MANAGE
    return permissions.level(caller.session, folder)


def _sees(caller: Caller, folder: str) -> bool:
    from backend.app.security import permissions  # noqa: PLC0415
    return _level(caller, folder or "Analytics") >= permissions.RUN


def _has(caller: Caller, *rights: str) -> bool:
    return bool(caller.rights & set(rights))


def _role(caller: Caller) -> str:
    return "admin" if caller.session is None else str(caller.session.get("role") or "viewer")


def _owner_or_admin(caller: Caller, item: dict[str, Any], key: str = "owner") -> bool:
    return caller.session is None or "admin" in caller.rights or item.get(key) == caller.name


def _propose(caller: Caller, area: str, title: str, summary: str, method: str, path: str, body: dict[str, Any],
             details: list[str] | None = None) -> dict[str, Any]:
    if len(caller.actions) >= MAX_PROPOSALS:
        raise ToolRefused(f"At most {MAX_PROPOSALS} changes can be proposed for one question")
    action = {"id": secrets.token_hex(6), "area": area, "title": title, "summary": summary, "method": method, "path": path,
              "body": body, "details": [d for d in (details or []) if d][:12]}
    caller.actions.append(action)
    return {"proposed": True, "waitingFor": "the person to press Yes on the card; nothing has changed yet",
            "title": title, "summary": summary}


# ------------------------------------------------------------------ Analytics: datasets and dashboards
def _datasets(caller: Caller) -> list[dict[str, Any]]:
    from backend.app.analytics import store  # noqa: PLC0415
    return [d for d in store.datasets() if _sees(caller, d.get("folder") or "Analytics")]


def _dataset(caller: Caller, dataset_id: Any) -> dict[str, Any]:
    wanted = str(dataset_id or "").strip()
    found = next((d for d in _datasets(caller) if d["id"] == wanted or d.get("name", "").casefold() == wanted.casefold()), None)
    if found is None:
        raise ToolRefused(f"No dataset '{wanted}' that you may see. Use list_datasets.")
    return found


def _dashboard(caller: Caller, dashboard_id: Any) -> dict[str, Any]:
    from backend.app.analytics import store  # noqa: PLC0415
    wanted = str(dashboard_id or "").strip()
    found = next((d for d in store.dashboards() if (d["id"] == wanted or d.get("name", "").casefold() == wanted.casefold())
                  and _sees(caller, d.get("folder") or "Analytics")), None)
    if found is None:
        raise ToolRefused(f"No dashboard '{wanted}' that you may see. Use list_dashboards.")
    return found


def _columns(item: dict[str, Any]) -> list[str]:
    return [c.get("name") for c in item.get("columns") or [] if isinstance(c, dict)][:60]


def list_datasets(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    search = str(args.get("search") or "").strip().lower()
    items = [{"datasetId": d["id"], "name": d.get("name"), "folder": d.get("folder") or "Analytics",
              "kind": d.get("sourceKind") or "query", "status": d.get("status") or "new", "rows": d.get("rowCount") or 0,
              "refreshedAt": d.get("refreshedAt"), "columns": _columns(d), **_freshness(d), **({"sample": True} if d.get("sample") else {})}
             for d in _datasets(caller) if not search or search in f"{d.get('name')} {d.get('folder')}".lower()]
    return {"datasets": items[:80], "total": len(items)}


def _freshness(item: dict[str, Any]) -> dict[str, Any]:
    """Out-of-date data is said, so the answer can warn: the same rule as the dashboard's "Data as of" line."""
    from backend.app.analytics.refresher import freshness  # noqa: PLC0415
    found = freshness(item)
    return {"stale": True, "staleReason": found["staleReason"]} if found.get("stale") else {"stale": False}


def dataset_rows(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.analytics import engine  # noqa: PLC0415
    item = _dataset(caller, args.get("datasetId"))
    with ctx.run_gate.slot(f"ai:{caller.name}"):
        found = engine.sample(item, _int(args.get("limit"), 20, 1, MAX_ROWS))
    return {"datasetId": item["id"], "name": item.get("name"), "refreshedAt": item.get("refreshedAt"), **_freshness(item), **found}


def _by_id(caller: Caller, visual: dict[str, Any]) -> None:
    """Every dataset a visual reads must be one this person may see; a name the model gave becomes the dataset id."""
    visual["dataset"] = _dataset(caller, visual.get("dataset"))["id"]
    for part in ("groupBy", "values", "filters"):
        for item in visual.get(part) or []:
            if isinstance(item, dict) and item.get("dataset"):
                item["dataset"] = _dataset(caller, item["dataset"])["id"]


def analytics_query(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    """One visual's numbers (group by, sum, count …) over the imported data, like a chart would show them."""
    from backend.app.analytics import engine, store  # noqa: PLC0415
    try:
        visual = store.clean_visual({k: args.get(k) for k in ("dataset", "groupBy", "values", "filters", "sort", "limit") if args.get(k)},
                                    "query")
    except (ValueError, TypeError) as exc:
        raise ToolRefused(str(exc)) from None
    _by_id(caller, visual)
    visual["limit"] = min(visual["limit"] or 50, MAX_ROWS)
    with ctx.run_gate.slot(f"ai:{caller.name}"):
        result = engine.run([visual])[0]
    if result.get("error"):
        raise ToolRefused(result["error"])
    return {k: result.get(k) for k in ("columns", "rows", "rowCount", "truncated", "warnings") if k in result}


def list_dashboards(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.analytics import store  # noqa: PLC0415
    search = str(args.get("search") or "").strip().lower()
    items = [{"dashboardId": d["id"], "name": d.get("name"), "folder": d.get("folder") or "Analytics", "owner": d.get("owner"),
              "tiles": len(d.get("tiles") or []), "mayChange": _owner_or_admin(caller, d), "updatedAt": d.get("updatedAt")}
             for d in store.dashboards() if _sees(caller, d.get("folder") or "Analytics")
             and (not search or search in f"{d.get('name')} {d.get('folder')}".lower())]
    return {"dashboards": items[:80], "total": len(items)}


def describe_dashboard(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    item = _dashboard(caller, args.get("dashboardId"))

    def field(f: dict[str, Any]) -> str:
        name = f"{f.get('agg')}({f.get('column') or '*'})" if f.get("agg") else str(f.get("column"))
        return f"{name} by {f['bucket']}" if f.get("bucket") else name
    return {"dashboardId": item["id"], "name": item.get("name"), "folder": item.get("folder"), "description": item.get("description", ""),
            "owner": item.get("owner"), "mayChange": _owner_or_admin(caller, item),
            "filters": [field(f) for f in item.get("filters") or []],
            "tiles": [{"id": t["id"], "type": t["type"], "title": t.get("title", ""), "dataset": t.get("dataset", ""),
                       "groupBy": [field(f) for f in t.get("groupBy") or []], "values": [field(f) for f in t.get("values") or []],
                       "filters": len(t.get("filters") or [])} for t in item.get("tiles") or []]}


def _tiles(raw: Any, caller: Caller, existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """New tiles: an id and a place below the others; their datasets must be ones this person may see."""
    if not isinstance(raw, list) or not raw or len(raw) > 12:
        raise ToolRefused("tiles: a list of 1 to 12 visuals")
    taken = {t.get("id") for t in existing}
    y = max((int(t.get("y") or 0) + int(t.get("h") or 4) for t in existing), default=0)
    x, row_h, out = 0, 0, []
    for index, tile in enumerate(raw):
        if not isinstance(tile, dict):
            raise ToolRefused(f"tiles[{index}] must be an object")
        w = _int(tile.get("w"), 3 if tile.get("type") == "kpi" else 6, 1, 12)
        h = _int(tile.get("h"), 2 if tile.get("type") == "kpi" else 5, 1, 40)
        if x + w > 12:
            x, y, row_h = 0, y + row_h, 0
        number = len(taken) + index + 1
        while f"t{number}" in taken:
            number += 1
        taken.add(f"t{number}")
        made = {"type": str(tile.get("type") or "column"), "title": str(tile.get("title") or "")[:120], "id": f"t{number}",
                "x": x, "y": y, "w": w, "h": h,
                **{k: tile[k] for k in ("dataset", "groupBy", "values", "filters", "sort", "limit") if tile.get(k)}}
        _by_id(caller, made)
        out.append(made)
        x, row_h = x + w, max(row_h, h)
    return out


def _tile_line(tile: dict[str, Any]) -> str:
    values = ", ".join(f"{v.get('agg', 'sum')}({v.get('column') or '*'})" for v in tile.get("values") or [])
    groups = ", ".join(str(g.get("column")) for g in tile.get("groupBy") or [])
    return f"{tile['type']} “{tile.get('title') or 'untitled'}”: {values or 'columns'}{f' by {groups}' if groups else ''}"


def propose_dashboard(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.analytics import store  # noqa: PLC0415
    folder = str(args.get("folder") or "Analytics").strip() or "Analytics"
    if not _sees(caller, folder):
        raise ToolRefused(f"You may not use the folder {folder}")
    tiles = _tiles(args.get("tiles"), caller, [])
    body = {"name": str(args.get("name") or "").strip(), "folder": folder, "description": str(args.get("description") or "")[:500],
            "tiles": tiles, "filters": []}
    try:
        store.clean_dashboard(body)
    except (ValueError, TypeError) as exc:
        raise ToolRefused(str(exc)) from None
    return _propose(caller, "Analytics", f"New dashboard “{body['name']}”", f"Create a dashboard in /{folder} with {len(tiles)} visual(s).",
                    "POST", "/api/analytics/dashboards", body, [_tile_line(t) for t in tiles])


def propose_add_tiles(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.analytics import store  # noqa: PLC0415
    item = _dashboard(caller, args.get("dashboardId"))
    if not _owner_or_admin(caller, item):
        raise ToolRefused(f"Only {item.get('owner')} or an administrator may change this dashboard")
    existing = item.get("tiles") or []
    tiles = _tiles(args.get("tiles"), caller, existing)
    body = {"tiles": [*existing, *tiles]}
    try:
        store.clean_dashboard(body, item)
    except (ValueError, TypeError) as exc:
        raise ToolRefused(str(exc)) from None
    return _propose(caller, "Analytics", f"Add to “{item.get('name')}”", f"Add {len(tiles)} visual(s) below the {len(existing)} already there.",
                    "PUT", f"/api/analytics/dashboards/{quote(item['id'])}", body, [_tile_line(t) for t in tiles])


def _may_refresh(caller: Caller, item: dict[str, Any]) -> None:
    from backend.app.analytics import pipeline  # noqa: PLC0415
    kind = item.get("sourceKind") or ""
    if _has(caller, "designer", "admin"):
        return
    if kind == "python" and "python" in caller.rights:
        return
    if kind == "pipeline" and "pipelines" in caller.rights and (not pipeline.has_python(item.get("querySource")) or "python" in caller.rights):
        return
    raise ToolRefused({"python": "Refreshing a Python dataset needs the Python scripts right",
                       "pipeline": "Running a pipeline needs the Pipelines right (and Python scripts for a Python step)"}.get(
        kind, "Refreshing a dataset needs the Designer or Admin right"))


def propose_refresh_dataset(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    item = _dataset(caller, args.get("datasetId"))
    if item.get("sample"):
        raise ToolRefused("Sample datasets hold made-up data and are not refreshed")
    _may_refresh(caller, item)
    return _propose(caller, "Analytics", f"Refresh “{item.get('name')}”", "Import its data again from its source now (in the background).",
                    "POST", f"/api/analytics/datasets/{quote(item['id'])}/refresh", {},
                    [f"Now: {item.get('rowCount') or 0} rows, refreshed {item.get('refreshedAt') or 'never'}"])


# ------------------------------------------------------------------ Pipelines
def _pipelines(caller: Caller) -> list[dict[str, Any]]:
    return [d for d in _datasets(caller) if d.get("sourceKind") == "pipeline"]


def _pipeline(caller: Caller, dataset_id: Any) -> dict[str, Any]:
    item = _dataset(caller, dataset_id)
    if item.get("sourceKind") != "pipeline":
        raise ToolRefused(f"'{item.get('name')}' is not a pipeline. Use list_pipelines.")
    return item


def list_pipelines(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.analytics import store  # noqa: PLC0415
    names = {d["id"]: d.get("name") for d in store.datasets()}
    return {"pipelines": [{"datasetId": d["id"], "name": d.get("name"), "folder": d.get("folder") or "Analytics",
                           "status": d.get("status") or "new", "rows": d.get("rowCount") or 0, "refreshedAt": d.get("refreshedAt"),
                           "refreshEveryMinutes": d.get("refreshEveryMinutes") or 0, "lastError": (d.get("lastError") or "")[:300],
                           "reads": [names.get(i, i) for i in d.get("inputs") or []],
                           "steps": [f"{s.get('name')} ({s.get('kind')})" for s in d.get("querySource") or [] if isinstance(s, dict)][:40]}
                          for d in _pipelines(caller)][:80]}


def pipeline_history(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.analytics import store  # noqa: PLC0415
    item = _pipeline(caller, args.get("datasetId"))
    keep = ("startedAt", "finishedAt", "status", "rows", "rowCount", "durationMs", "error", "trigger", "actor")
    return {"name": item.get("name"), "lastSteps": item.get("lastSteps") or [],
            "runs": [{k: r.get(k) for k in keep if r.get(k) not in (None, "")} for r in store.refreshes(item["id"], 20)]}


def propose_run_pipeline(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    item = _pipeline(caller, args.get("datasetId"))
    _may_refresh(caller, item)
    return _propose(caller, "Pipelines", f"Run pipeline “{item.get('name')}”", "Run all its steps now and keep the result (in the background).",
                    "POST", f"/api/analytics/datasets/{quote(item['id'])}/refresh", {},
                    [f"{len(item.get('querySource') or [])} step(s); last run {item.get('refreshedAt') or 'never'} ({item.get('status') or 'new'})"])


# ------------------------------------------------------------------ Designer (drafts in the workspace)
def _drafts(ctx: Any) -> list[dict[str, Any]]:
    return [data for _, data in ctx.workspace_entries()]


def _draft(ctx: Any, args: dict[str, Any]) -> dict[str, Any]:
    from backend.app.definitions import clean_folder  # noqa: PLC0415
    report_id, folder = str(args.get("reportId") or "").strip(), clean_folder(args.get("folder") or None)
    entry = ctx.find_workspace_entry(report_id, folder)
    if entry is None:
        raise ToolRefused(f"No draft '{report_id}' in the Designer workspace. Use list_drafts.")
    return entry[1]


def _problem(ctx: Any, data: dict[str, Any]) -> str:
    from backend.app.definitions import _dynamic_report  # noqa: PLC0415
    try:
        _dynamic_report(ctx.strip_workspace_meta(data))
    except (TypeError, ValueError, KeyError) as exc:
        return str(exc)[:300]
    return ""


def list_drafts(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    search = str(args.get("search") or "").strip().lower()
    items = [ctx.workspace_summary(d) for d in _drafts(ctx)]
    items = [{k: s[k] for k in ("id", "title", "folder", "updatedAt", "onServer", "changedSincePublish")}
             for s in items if not search or search in f"{s['id']} {s['title']} {s['folder']}".lower()]
    items.sort(key=lambda s: (s["folder"].lower(), s["title"].lower()))
    return {"drafts": items[:100], "total": len(items)}


def describe_draft(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    data = _draft(ctx, args)
    design = data.get("design") or {}
    bands = {name: len((band or {}).get("elements") or []) for name, band in (design.get("bands") or {}).items() if isinstance(band, dict)}
    return {"id": data["id"], "title": data.get("title"), "folder": data.get("folder"), "description": data.get("description", ""),
            "dataSource": data.get("connectionId", ""), "queryLanguage": data.get("queryLanguage", ""),
            "query": str(data.get("querySource") or "")[:4000], "columns": list(data.get("columns") or [])[:80],
            "parameters": [{"name": p.get("name"), "type": p.get("type")} for p in data.get("parameters") or [] if isinstance(p, dict)],
            "formats": data.get("formats") or [], "bands": bands, "datasets": [d.get("name") for d in design.get("datasets") or []],
            "onServer": ctx.workspace_summary(data)["onServer"], "problem": _problem(ctx, data) or None}


def _designer_sources() -> dict[str, dict[str, Any]]:
    from backend.app.connectors.profiles import profiles_in  # noqa: PLC0415
    return {p["id"]: p for p in profiles_in("designer")}


def list_designer_sources(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    return {"dataSources": [{"connectionId": p["id"], "name": p.get("name", p["id"]), "type": p.get("type", "mongodb")}
                            for p in _designer_sources().values()]}


def propose_draft(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.constants import REPORT_ID_PATTERN  # noqa: PLC0415
    from backend.app.storage.files import normalize_folder_path  # noqa: PLC0415
    report_id = str(args.get("reportId") or "").strip()
    if not REPORT_ID_PATTERN.fullmatch(report_id):
        raise ToolRefused("reportId: letters, numbers, _ and - (for example SALES_BY_BRANCH)")
    try:
        folder = normalize_folder_path(args.get("folder") or "General")
    except ValueError as exc:
        raise ToolRefused(str(exc)) from None
    if ctx.find_workspace_entry(report_id, folder) is not None:
        raise ToolRefused(f"The workspace folder {folder} already has a report {report_id}; choose another ID")
    source = _designer_sources().get(str(args.get("connectionId") or ""))
    if source is None:
        raise ToolRefused("connectionId: one of the Designer's data sources (list_designer_sources)")
    columns = [str(c).strip() for c in args.get("columns") or [] if str(c).strip()][:80]
    query = str(args.get("query") or "").strip()
    if not columns or not query:
        raise ToolRefused("Give the query and the columns it returns (check them with run_sql first when you can)")
    mongo = source.get("type", "mongodb") == "mongodb"
    language = "aggregation-json" if mongo else "sql"
    body = {"id": report_id, "title": str(args.get("title") or report_id)[:200], "folder": folder,
            "description": str(args.get("description") or "")[:500], "connectionId": source["id"], "queryLanguage": language,
            "querySource": query, "columns": columns, "parameters": [], "formats": ["pdf", "xlsx", "csv"]}
    if mongo:
        body["collection"] = str(args.get("collection") or "").strip()
        if not body["collection"]:
            raise ToolRefused("A MongoDB data source needs the collection")
    return _propose(caller, "Designer", f"New draft “{body['title']}”",
                    f"Save a draft report {report_id} in the Designer workspace (/{folder}); nothing is published.",
                    "PUT", f"/api/admin/workspace/{quote(report_id)}?create=true", body,
                    [f"Data source: {source.get('name', source['id'])}", f"Columns: {', '.join(columns[:12])}", f"Query: {query[:300]}"])


def propose_publish(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.security import permissions  # noqa: PLC0415
    data = _draft(ctx, args)
    problem = _problem(ctx, data)
    if problem:
        raise ToolRefused(f"This draft is not ready to publish: {problem}")
    meta = data.get("_workspace") or {}
    target = str(args.get("toFolder") or meta.get("publishedFolder") or data.get("folder") or "General")
    if _level(caller, target) < permissions.MANAGE:
        raise ToolRefused(f"Publishing into /{target} needs the Manage permission on that folder")
    folder = str(data.get("folder") or "General")
    return _propose(caller, "Designer", f"Publish “{data.get('title') or data['id']}”",
                    f"Publish the draft to the Report Server in /{target}; people with Run on that folder can then run it.",
                    "POST", f"/api/admin/workspace/{quote(data['id'])}/publish?folder={quote(folder)}",
                    {"folder": target} if args.get("toFolder") else {},
                    ["It replaces the published copy" if ctx.workspace_summary(data)["onServer"] else "First time on the server"])


# ------------------------------------------------------------------ Report Server: schedules and runs
def _mine(caller: Caller, item: dict[str, Any]) -> bool:
    return _role(caller) == "admin" or item.get("owner") == caller.name


def list_schedules(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.jobs import schedule, store  # noqa: PLC0415
    keep = ("id", "reportId", "folder", "format", "enabled", "owner", "nextRunAt")
    return {"schedules": [{**{k: j.get(k) for k in keep}, "when": schedule.describe(j["recurrence"]),
                           "lastRun": {k: (j.get("lastRun") or {}).get(k) for k in ("status", "finishedAt", "error")} if j.get("lastRun") else None}
                          for j in store.load_schedules() if _mine(caller, j)][:100]}


def list_runs(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.jobs import store  # noqa: PLC0415
    status = str(args.get("status") or "").strip().lower()
    keep = ("id", "reportId", "folder", "format", "status", "kind", "owner", "queuedAt", "finishedAt", "error", "jobId")
    runs = [{k: r.get(k) for k in keep if r.get(k) not in (None, "")} for r in store.load_runs()
            if _mine(caller, r) and (not status or r.get("status") == status)]
    return {"runs": runs[:_int(args.get("limit"), 30, 1, 100)], "total": len(runs)}


def _schedule(caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    from backend.app.jobs import store  # noqa: PLC0415
    wanted = str(args.get("scheduleId") or "").strip()
    job = next((j for j in store.load_schedules() if j.get("id") == wanted and _mine(caller, j)), None)
    if job is None:
        raise ToolRefused(f"No schedule '{wanted}' of yours. Use list_schedules.")
    if _role(caller) not in ("designer", "admin"):
        raise ToolRefused("Changing schedules needs a designer or administrator account")
    return job


def propose_schedule_on_off(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.jobs import schedule  # noqa: PLC0415
    job = _schedule(caller, args)
    on = args.get("enabled") is True
    if bool(job.get("enabled")) == on:
        raise ToolRefused(f"This schedule is already {'on' if on else 'off'}")
    return _propose(caller, "Server", f"{'Turn on' if on else 'Pause'} the schedule of {job['reportId']}",
                    f"{'Start' if on else 'Stop'} running {job['reportId']} {schedule.describe(job['recurrence'])}.",
                    "POST", f"/api/server/schedules/{quote(job['id'])}/enabled", {"enabled": on})


def propose_run_schedule(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    job = _schedule(caller, args)
    return _propose(caller, "Server", f"Run the schedule of {job['reportId']} now",
                    f"Make the {str(job.get('format', '')).upper()} now and deliver it as the schedule does.",
                    "POST", f"/api/server/schedules/{quote(job['id'])}/run", {})


def propose_background_run(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.definitions import validate_parameters  # noqa: PLC0415
    from backend.app.services import access  # noqa: PLC0415
    if caller.session is not None:
        try:
            access.require_server_reports(caller.session)
        except HTTPException as exc:
            raise ToolRefused(str(exc.detail)) from None
    from backend.app.ai.tools import _report  # noqa: PLC0415
    definition = _report(ctx, caller, args)
    output = str(args.get("format") or "pdf").lower()
    if output not in (definition.editor_config or {}).get("formats", ["pdf", "xlsx", "csv"]):
        raise ToolRefused(f"The {output.upper()} format is not enabled for this report")
    raw = args.get("parameters") or {}
    if not isinstance(raw, dict):
        raise ToolRefused("parameters must be an object such as {\"Branch\": \"LHR\"}")
    prompted = {p.name for p in definition.parameters if p.prompt}
    values = {str(k): ",".join(map(str, v)) if isinstance(v, list) else str(v) for k, v in raw.items() if k in prompted and v not in (None, "")}
    try:
        validate_parameters(definition, list(values.items()))
    except ValueError as exc:
        raise ToolRefused(str(exc)) from None
    return _propose(caller, "Server", f"Make {definition.title} ({output.upper()})",
                    "Run the report in the background; the file appears under Server → Runs.",
                    "POST", f"/api/server/reports/{quote(definition.report_id)}/background?folder={quote(definition.folder)}",
                    {"format": output, "parameters": values}, [f"{k} = {v}" for k, v in values.items()])


# ------------------------------------------------------------------ the tools
ID = {"datasetId": {**STR, "description": "dataset id (ds_…) or its exact name"}}
DASH = {"dashboardId": {**STR, "description": "dashboard id (dash_…) or its exact name"}}
DRAFT = {"reportId": STR, "folder": {**STR, "description": "only when the ID is in several workspace folders"}}
SEARCH = _obj({"search": STR})
PREFIX = "Proposes a change: nothing changes until the person presses Yes on the card. "
TOOLS: tuple[Tool, ...] = (
    # Analytics
    Tool("list_datasets", "Analytics datasets this person may see (folder permissions), with their columns.", SEARCH, ("analytics",), list_datasets),
    Tool("dataset_rows", f"The first rows of an Analytics dataset (at most {MAX_ROWS}).", _obj({**ID, "limit": INT}, ["datasetId"]),
         ("analytics",), dataset_rows),
    Tool("analytics_query", "Numbers over an Analytics dataset like a chart: groupBy columns, values with an aggregation, filters.",
         _obj(VISUAL, ["dataset"]), ("analytics",), analytics_query),
    Tool("list_dashboards", "Analytics dashboards this person may see.", SEARCH, ("analytics",), list_dashboards),
    Tool("describe_dashboard", "A dashboard's visuals (type, dataset, group by, values) and filters.", _obj(DASH, ["dashboardId"]),
         ("analytics",), describe_dashboard),
    Tool("propose_dashboard", PREFIX + "A new dashboard with visuals (check the columns with list_datasets first).",
         _obj({"name": STR, "folder": STR, "description": STR, "tiles": {"type": "array", "items": TILE}}, ["name", "tiles"]),
         ("analytics",), propose_dashboard, writes=True),
    Tool("propose_add_tiles", PREFIX + "Add visuals to a dashboard this person owns (or any, for an administrator).",
         _obj({**DASH, "tiles": {"type": "array", "items": TILE}}, ["dashboardId", "tiles"]), ("analytics",), propose_add_tiles, writes=True),
    Tool("propose_refresh_dataset", PREFIX + "Import a dataset's data again from its source.", _obj(ID, ["datasetId"]),
         ("analytics",), propose_refresh_dataset, writes=True),
    # Pipelines
    Tool("list_pipelines", "ETL pipelines: status, last run, errors, the datasets they read and their steps.", _obj({}),
         ("pipelines",), list_pipelines, all_rights=("analytics",)),
    Tool("pipeline_history", "A pipeline's last runs (time, rows, errors) and the steps of the last run.", _obj(ID, ["datasetId"]),
         ("pipelines",), pipeline_history, all_rights=("analytics",)),
    Tool("propose_run_pipeline", PREFIX + "Run a pipeline now.", _obj(ID, ["datasetId"]), ("pipelines",), propose_run_pipeline,
         all_rights=("analytics",), writes=True),
    # Designer
    Tool("list_drafts", "Draft reports in the Designer workspace (and whether each is on the server).", SEARCH,
         ("designer", "admin"), list_drafts),
    Tool("describe_draft", "A draft's data source, query, columns, parameters, bands and whether it is ready to publish.",
         _obj(DRAFT, ["reportId"]), ("designer", "admin"), describe_draft),
    Tool("list_designer_sources", "The data sources the Designer may use.", _obj({}), ("designer", "admin"), list_designer_sources),
    Tool("propose_draft", PREFIX + "A new draft report (a table of the columns) from a query; the person finishes the layout in the Designer.",
         _obj({"reportId": STR, "title": STR, "folder": STR, "description": STR, "connectionId": STR, "collection": STR,
               "query": {**STR, "description": "SQL SELECT, or a MongoDB filter / pipeline"},
               "columns": {"type": "array", "items": STR}}, ["reportId", "connectionId", "query", "columns"]),
         ("designer", "admin"), propose_draft, writes=True),
    Tool("propose_publish", PREFIX + "Publish a draft to the Report Server.", _obj({**DRAFT, "toFolder": STR}, ["reportId"]),
         ("designer", "admin"), propose_publish, writes=True),
    # Report Server
    Tool("list_schedules", "Report schedules (this person's own; an administrator sees all): when, format, on/off, last run.",
         _obj({}), ("server",), list_schedules),
    Tool("list_runs", "Background and scheduled runs (this person's own; an administrator sees all). Optional status: "
         "queued, running, done, failed.", _obj({"status": STR, "limit": INT}), ("server",), list_runs),
    Tool("propose_schedule_on_off", PREFIX + "Pause or turn on a schedule.", _obj({"scheduleId": STR, "enabled": {"type": "boolean"}},
         ["scheduleId", "enabled"]), ("server",), propose_schedule_on_off, writes=True),
    Tool("propose_run_schedule", PREFIX + "Run a schedule now.", _obj({"scheduleId": STR}, ["scheduleId"]), ("server",),
         propose_run_schedule, writes=True),
    Tool("propose_background_run", PREFIX + "Make a report's file (pdf, xlsx, csv) in the background.",
         _obj({"reportId": STR, "folder": STR, "format": STR, "parameters": {"type": "object"}}, ["reportId"]),
         ("server",), propose_background_run, writes=True),
)
