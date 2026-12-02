"""What the assistant may look at. Each tool names the rights that may use it; the model is shown only the tools of
the person asking, and every tool checks again when it runs (the model may invent a tool name, a report ID or a data
source). Reports follow folder permissions (or, for an API key, its folders); data sources only those of Query,
read-only, with small limits.

The same tools serve Ask AI (a signed-in person) and the MCP server at /mcp (an API key: report tools only).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import HTTPException, Request

from backend.app.constants import USER_RIGHTS

MAX_ROWS = 200                 # rows of a report or query a tool hands to the model
MAX_TEXT = 60_000              # characters of one tool answer
QUERY_MS = 15_000


@dataclass
class Caller:
    """Who is asking: a signed-in person (session), an API key (key) or the admin token (neither)."""
    request: Request
    name: str
    rights: set[str]
    session: dict[str, Any] | None = None
    key: dict[str, Any] | None = None
    kind: str = "user"                       # user | api-key | token
    trail: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)   # changes proposed in this answer (areas.py)

    @classmethod
    def of_session(cls, request: Request, session: dict[str, Any] | None) -> "Caller":
        if session is None:                  # the admin token: every right
            return cls(request, "admin token", set(USER_RIGHTS), kind="token")
        rights = set(USER_RIGHTS) if session.get("superAdmin") else set(session.get("rights") or [])
        return cls(request, session["username"], rights, session=session)

    @classmethod
    def of_key(cls, request: Request, key: dict[str, Any]) -> "Caller":
        return cls(request, str(key.get("name") or key.get("id")), {"runner"}, key=key, kind="api-key")


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    rights: tuple[str, ...]                   # any one of them
    run: Callable[[Any, Caller, dict[str, Any]], Any]
    for_keys: bool = False                    # also offered to API keys (the MCP server)
    all_rights: tuple[str, ...] = ()          # needed as well, every one of them
    writes: bool = False                      # proposes a change the person confirms (never for API keys)

    def allowed(self, caller: Caller) -> bool:
        if caller.kind == "api-key":
            return self.for_keys and not self.writes
        if self.writes and caller.kind != "user":     # a proposal needs a person in a browser to press Yes
            return False
        return bool(caller.rights & set(self.rights)) and set(self.all_rights) <= caller.rights

    def spec(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


class ToolRefused(Exception):
    """The tool may not run (or its input is wrong); the message goes back to the model."""


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


STR = {"type": "string"}


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value if value is not None else default)))
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------ reports
def _scope(caller: Caller) -> None:
    """The report scope of require_report_access: the key's folders, or the user's folder permissions."""
    if caller.key is not None:
        caller.request.state.report_scope = ("key", caller.key)
    elif caller.session is not None:
        caller.request.state.report_scope = ("user", caller.session)
    else:
        caller.request.state.report_scope = None


def _reports(ctx: Any, caller: Caller) -> list[Any]:
    _scope(caller)
    return [d for d in ctx.reports_by_id.values() if d.editor_config is not None and ctx.report_in_scope(caller.request, d)]


def _report(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    report_id = str(args.get("reportId") or "").strip()
    folder = str(args.get("folder") or "").strip() or None
    found = [d for d in _reports(ctx, caller) if d.report_id == report_id and (folder is None or d.folder == folder)]
    if not found:
        raise ToolRefused(f"No report '{report_id}' that you may run. Use list_reports to see the reports you may run.")
    if len(found) > 1:
        raise ToolRefused(f"Report '{report_id}' is in several folders ({', '.join(d.folder for d in found)}); give folder.")
    return found[0]


def list_reports(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    search = str(args.get("search") or "").strip().lower()
    items = [{"reportId": d.report_id, "title": d.title, "folder": d.folder,
              "description": (d.editor_config or {}).get("description", "")[:200]}
             for d in _reports(ctx, caller)
             if not search or search in f"{d.report_id} {d.title} {d.folder}".lower()]
    items.sort(key=lambda x: (x["folder"].lower(), x["title"].lower()))
    return {"reports": items[:100], "total": len(items)}


def describe_report(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    d = _report(ctx, caller, args)
    from backend.app.definitions import resolve_default  # noqa: PLC0415
    return {"reportId": d.report_id, "title": d.title, "folder": d.folder,
            "description": (d.editor_config or {}).get("description", ""), "columns": list(d.columns),
            "parameters": [{"name": p.name, "type": p.kind, "label": p.label or p.name, "required": p.required,
                            **({"allowedValues": list(p.allowed_values)[:50]} if p.allowed_values else {}),
                            **({"default": resolve_default(p)} if p.default is not None else {})}
                           for p in d.parameters if p.prompt]}


def report_data(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    """Run the report (as the run log's channel "ai") and hand back up to MAX_ROWS records."""
    from backend.app.connectors.mongo_fallback import _row_value  # noqa: PLC0415
    from backend.app.definitions import _safe_value, validate_parameters  # noqa: PLC0415
    d = _report(ctx, caller, args)
    given = args.get("parameters") or {}
    if not isinstance(given, dict):
        raise ToolRefused("parameters must be an object such as {\"Branch\": \"LHR\"}")
    limit = _int(args.get("limit"), 50, 1, MAX_ROWS)
    pairs = [(str(n), "" if v is None else str(v)) for n, vs in given.items() for v in (vs if isinstance(vs, list) else [vs])
             if str(n) != "Folder"] + [("Folder", d.folder)]
    started, clock = datetime.now(timezone.utc), time.monotonic()
    common = {"channel": "ai", "actor": caller.name, "actor_type": {"api-key": "api-key", "token": "token"}.get(caller.kind, "user"),
              "started_at": started, "definition": d, "request": caller.request, "output_format": "json", "on_behalf_of": ""}
    try:
        parameters, _ = validate_parameters(d, pairs)
        with ctx.run_gate.slot(f"ai:{caller.name}"):
            rows = ctx.run_report_rows(d, parameters, d.connection_id, max_rows=ctx.settings.max_rows, limit_rows=False)
    except ValueError as exc:
        raise ToolRefused(str(exc)) from None
    except HTTPException as exc:
        ctx.log_run(status="failed", error_code=str(exc.status_code), error_message=str(exc.detail)[:300],
                    duration_ms=int((time.monotonic() - clock) * 1000), parameters=dict(pairs), **common)
        raise ToolRefused(str(exc.detail)) from None
    except Exception:  # noqa: BLE001 - the data source: the model gets no driver detail
        ctx.log_run(status="failed", error_code="query_failed", duration_ms=int((time.monotonic() - clock) * 1000),
                    parameters=dict(pairs), **common)
        raise ToolRefused("The report's data source could not be read") from None
    ctx.log_run(status="success", parameters=parameters, row_count=len(rows), duration_ms=int((time.monotonic() - clock) * 1000), **common)
    data = [{c: _safe_value(_row_value(r, c)) for c in d.columns} for r in rows[:limit]]
    return {"reportId": d.report_id, "columns": list(d.columns), "rows": data, "total": len(rows), "more": len(rows) > limit}


# ------------------------------------------------------------------ data sources of Query (read-only)
def _profiles() -> list[dict[str, Any]]:
    from backend.app.connectors.profiles import profiles_in  # noqa: PLC0415
    return profiles_in("query")


def _source(ctx: Any, args: dict[str, Any], want: str) -> dict[str, Any]:
    cid = str(args.get("connectionId") or "").strip()
    profile = next((p for p in _profiles() if p["id"] == cid), None)
    if profile is None:
        raise ToolRefused(f"No Query data source '{cid}'. Use list_data_sources.")
    kind = profile.get("type", "mongodb")
    if want == "mongo" and kind != "mongodb":
        raise ToolRefused(f"'{cid}' is a {kind} database: use run_sql")
    if want == "sql" and kind == "mongodb":
        raise ToolRefused(f"'{cid}' is MongoDB: use mongo_find or mongo_aggregate")
    try:
        ctx.require_area(cid, "query")
    except HTTPException as exc:
        raise ToolRefused(str(exc.detail)) from None
    return profile


def list_data_sources(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    return {"dataSources": [{"connectionId": p["id"], "name": p.get("name", p["id"]), "type": p.get("type", "mongodb")}
                            for p in _profiles()]}


def _http(work: Callable[[], Any]) -> Any:
    from pymongo.errors import PyMongoError  # noqa: PLC0415

    from backend.app.connectors.errors import ConnectorQueryError  # noqa: PLC0415
    try:
        return work()
    except HTTPException as exc:
        raise ToolRefused(str(exc.detail)) from None
    except (ValueError, ConnectorQueryError) as exc:
        raise ToolRefused(str(exc)) from None
    except PyMongoError as exc:
        from backend.app.connectors.mongodb import _safe_mongo_error  # noqa: PLC0415
        raise ToolRefused(f"MongoDB: {_safe_mongo_error(exc)}") from None


def list_tables(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.services import explorer  # noqa: PLC0415
    profile = _source(ctx, args, "any")
    search = str(args.get("search") or "").strip()[:120]
    if profile.get("type", "mongodb") == "mongodb":
        def collections() -> Any:
            client, database = ctx.get_connection(profile["id"])
            page = explorer.mongo_collections(client[database], search=search, limit=100)
            return {"collections": [c.get("name") for c in page.get("collections", [])], "more": page.get("more", False)}
        return _http(collections)

    def tables() -> Any:
        kind, url = ctx.sql_adapter(profile["id"])
        every = [t for s in explorer.sql_schema(kind, url).get("schemas", []) for t in s.get("tables", [])]
        found = [t for t in every if not search or search.lower() in f"{t['schema']}.{t['name']}".lower()]
        return {"dialect": kind, "tables": [{"schema": t["schema"], "name": t["name"], "kind": t["kind"],
                                              "columns": [c.get("name") for c in t.get("columns", [])][:60]} for t in found[:80]],
                "more": len(found) > 80}
    return _http(tables)


def run_sql(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.services import explorer  # noqa: PLC0415
    profile = _source(ctx, args, "sql")

    def run() -> Any:
        kind, url = ctx.sql_adapter(profile["id"])
        found = explorer.sql_run(kind, url, {"sql": args.get("sql"), "limit": _int(args.get("limit"), 50, 1, MAX_ROWS)}, QUERY_MS)
        return {k: found.get(k) for k in ("columns", "rows", "more", "ms") if k in found}
    return _http(run)


def mongo_find(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.services import explorer  # noqa: PLC0415
    profile = _source(ctx, args, "mongo")

    def run() -> Any:
        client, database = ctx.get_connection(profile["id"])
        payload = {k: args[k] for k in ("filter", "projection", "sort") if args.get(k)}
        payload["limit"] = _int(args.get("limit"), 20, 1, MAX_ROWS)
        return explorer.mongo_find(client[database], str(args.get("collection") or ""), payload, QUERY_MS)
    return _http(run)


def mongo_aggregate(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.services import explorer  # noqa: PLC0415
    profile = _source(ctx, args, "mongo")

    def run() -> Any:
        client, database = ctx.get_connection(profile["id"])
        payload = {"stages": args.get("pipeline") or [], "limit": _int(args.get("limit"), 20, 1, MAX_ROWS)}
        return explorer.mongo_aggregate(client[database], str(args.get("collection") or ""), payload, QUERY_MS)
    return _http(run)


# ------------------------------------------------------------------ Admin
def list_users(ctx: Any, caller: Caller, args: dict[str, Any]) -> Any:
    from backend.app.security.users import load_users  # noqa: PLC0415
    return {"users": [{"username": u["username"], "rights": sorted(u.get("rights") or []), "disabled": bool(u.get("disabled"))}
                      for u in load_users()][:500]}


SOURCE = {"connectionId": {**STR, "description": "the data source's connectionId from list_data_sources"}}
TOOLS: tuple[Tool, ...] = (
    Tool("list_reports", "The published reports the person asking may run (folder permissions apply). Optional search text.",
         _obj({"search": STR}), ("runner",), list_reports, for_keys=True),
    Tool("describe_report", "A report's columns and parameters (with allowed values and defaults).",
         _obj({"reportId": STR, "folder": {**STR, "description": "only when the ID is in several folders"}}, ["reportId"]),
         ("runner",), describe_report, for_keys=True),
    Tool("report_data", f"Run a report and get its records (at most {MAX_ROWS}). parameters: {{name: value}}.",
         _obj({"reportId": STR, "folder": STR, "parameters": {"type": "object"}, "limit": {"type": "integer"}}, ["reportId"]),
         ("runner",), report_data, for_keys=True),
    Tool("list_data_sources", "The databases of the Query workspace (MongoDB and SQL) that may be read.",
         _obj({}), ("query",), list_data_sources),
    Tool("list_tables", "Tables (with columns) of a SQL data source, or collections of a MongoDB one. Optional search.",
         _obj({**SOURCE, "search": STR}, ["connectionId"]), ("query",), list_tables),
    Tool("run_sql", f"Run one read-only SELECT on a SQL data source (at most {MAX_ROWS} rows; nothing can be changed).",
         _obj({**SOURCE, "sql": STR, "limit": {"type": "integer"}}, ["connectionId", "sql"]), ("query",), run_sql),
    Tool("mongo_find", "Find documents in a MongoDB collection. filter / projection / sort as Mongo Shell text, e.g. { Amount: { $gt: 10 } }.",
         _obj({**SOURCE, "collection": STR, "filter": STR, "projection": STR, "sort": STR, "limit": {"type": "integer"}},
              ["connectionId", "collection"]), ("query",), mongo_find),
    Tool("mongo_aggregate", "Run a read-only aggregation pipeline ($out and $merge are refused). pipeline: list of stage texts.",
         _obj({**SOURCE, "collection": STR, "pipeline": {"type": "array", "items": STR}, "limit": {"type": "integer"}},
              ["connectionId", "collection", "pipeline"]), ("query",), mongo_aggregate),
    Tool("list_users", "User accounts with their rights (Admin only; no passwords).", _obj({}), ("admin",), list_users),
)

from backend.app.ai import areas  # noqa: E402 - areas uses the helpers above

TOOLS = TOOLS + areas.TOOLS


def allowed_tools(caller: Caller) -> list[Tool]:
    return [t for t in TOOLS if t.allowed(caller)]


def run_tool(ctx: Any, caller: Caller, name: str, args: dict[str, Any]) -> str:
    """The answer as text for the model (JSON), or the reason it was refused; recorded in caller.trail."""
    tool = next((t for t in TOOLS if t.name == name), None)
    started = time.monotonic()
    try:
        if tool is None or not tool.allowed(caller):
            raise ToolRefused(f"There is no tool '{name}' for you")
        text = json.dumps(tool.run(ctx, caller, args if isinstance(args, dict) else {}), ensure_ascii=False, default=str)
        ok = True
    except ToolRefused as exc:
        text, ok = json.dumps({"error": str(exc)}), False
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + " …(cut: ask for fewer rows)"
    caller.trail.append({"tool": name, "ok": ok, "ms": round((time.monotonic() - started) * 1000)})
    return text
