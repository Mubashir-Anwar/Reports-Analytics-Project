"""Designer -> "Read fields" of a MongoDB query: the fields of the records the query really returns.

A draft is not complete while its fields are being read, so this is more forgiving than a run:
- the collection may come from a parameter that has no list of values yet (publishing still asks for the list);
- when no record matches the test values, or a required one is empty, the $match stages that use parameters are left
  out and a small part of the collection is read instead: the fields are the same, only the records differ.
Everything stays read-only: the pipeline goes through the same checks as a report's."""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
from pymongo.errors import PyMongoError

from backend.app.connectors import mongodb
from backend.app.connectors.errors import MongoReadAccessError
from backend.app.connectors.mongo_fallback import _row_value
from backend.app.constants import COLLECTION_PARAM_VALUE
from backend.app.definitions import ReportDefinition
from backend.app.logs import LOG
from backend.app.queries import mongo_query as mq

__all__ = ["read_draft_fields"]

READ_RECORDS = 50          # records of the query looked at
SAMPLE_RECORDS = 200       # records of the collection read when the query finds none
MAX_FIELDS = 500
PARAMETER = re.compile(r"\$P\{([A-Za-z_][A-Za-z0-9_]*)\}")


def field_names(rows: list[dict[str, Any]]) -> list[str]:
    """Every field of the records in the order seen; objects inside objects as a.b (three levels)."""
    found: dict[str, None] = {}

    def walk(value: dict[str, Any], prefix: str, depth: int) -> None:
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                continue
            if isinstance(item, dict) and item and depth < 3:
                walk(item, f"{prefix}{key}.", depth + 1)
            elif len(found) < MAX_FIELDS:
                found[f"{prefix}{key}"] = None

    for row in rows:
        walk(row, "", 1)
    return list(found)


def _named_collection(raw: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """The draft with $P{...} in its collection name filled in, and something in its list of fields."""
    draft = {key: value for key, value in raw.items() if key != "design"}
    named = None if draft.get("queryLanguage") == "python" else mq.split_jasper_query(draft.get("querySource"))
    collection = str(draft.get("collection") or "").strip() or (named[0].strip() if named else "")
    computed = {str(item.get("name")) for item in draft.get("parameters") or [] if isinstance(item, dict) and item.get("prompt") is False}
    for name in PARAMETER.findall(collection):
        if name in computed:
            continue                                   # worked out from the test values when the query runs
        value = str(values.get(name) or "").strip()
        if not value:
            raise HTTPException(status_code=422, detail=f"The collection name comes from {name}: type a test value for {name}, then read the fields again")
        if not COLLECTION_PARAM_VALUE.fullmatch(value):
            raise HTTPException(status_code=422, detail=f"{name}: a collection name may contain only letters, numbers, _ and -")
        collection = collection.replace(f"$P{{{name}}}", value)
    return {**draft, "collection": collection, "columns": ["_id"]}


def _uses_parameter(node: Any) -> bool:
    if isinstance(node, dict):
        return "$param" in node or "$paramIn" in node or any(_uses_parameter(value) for value in node.values())
    return isinstance(node, list) and any(_uses_parameter(value) for value in node)


def _without_filters(pipeline: list[dict[str, Any]], values: dict[str, Any]) -> list[dict[str, Any]]:
    """The pipeline over a small part of the collection, without the $match stages that use parameters."""
    names = {name: values.get(name) for name in mq.pipeline_parameter_names(pipeline)}
    for name in mq.pasted_parameter_names(pipeline):
        if not isinstance(names.get(name), mq.PastedText):
            names[name] = None                         # its stages are not known without test values
    kept = [stage for stage in pipeline if not ("$match" in stage and _uses_parameter(stage))]
    return mq._resolve_pipeline_parameters([{"$limit": SAMPLE_RECORDS}, *kept, {"$limit": READ_RECORDS}], names)


def _type_hint(collection: Any, pipeline: list[dict[str, Any]], values: dict[str, Any], max_time_ms: int) -> str:
    """Why nothing matched, when it is easy to see: a text parameter compared with a field that holds numbers."""
    first = pipeline[0].get("$match") if pipeline else None
    if not isinstance(first, dict):
        return ""
    for field, condition in first.items():
        name = mq.pipeline_parameter_names([{"v": condition}])
        if field.startswith("$") or len(name) != 1 or values.get(name[0]) in (None, ""):
            continue
        row = next(iter(mongodb._execute_report_pipeline(
            collection, [{"$match": {field: {"$exists": True}}}, {"$limit": 1}, {"$project": {field: 1}}],
            max_time_ms=max_time_ms, allow_disk_use=False, max_rows=1)), None)
        stored, given = _row_value(row or {}, field), values[name[0]]
        numeric = isinstance(stored, (int, float)) and not isinstance(stored, bool)
        if numeric and isinstance(given, str):
            return f"{field} holds numbers, but the parameter {name[0]} is Text: change its type to Whole number in Parameters."
        if isinstance(stored, str) and isinstance(given, (int, float)) and not isinstance(given, bool):
            return f"{field} holds text, but the parameter {name[0]} is a number: change its type to Text in Parameters."
    return ""


def read_draft_fields(ctx: SimpleNamespace, payload: Any, request: Any = None) -> dict[str, Any]:
    """{columns, from: "data" | "sample" | "", hint}. Reads real data, so it is recorded like a preview."""
    raw = payload.get("definition") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail="Send the draft report as 'definition'")
    given = payload.get("parameters") if isinstance(payload.get("parameters"), dict) else {}
    definition = ctx.draft_definition({"definition": _named_collection(raw, given)})
    started, clock = datetime.now(timezone.utc), time.monotonic()
    actor, actor_type = ctx.caller_identity(request)
    common = {"channel": "designer-preview", "actor": actor, "actor_type": actor_type, "started_at": started,
              "definition": definition, "request": request, "parameters": given}
    try:
        result = _read(ctx, definition, raw, payload)
    except HTTPException as exc:
        ctx.log_run(status="failed", error_code=str(exc.status_code), error_message=str(exc.detail)[:300],
                    duration_ms=int((time.monotonic() - clock) * 1000), **common)
        raise
    ctx.log_run(status="success", row_count=result.pop("records"), data_source=result.pop("connectionId"),
                duration_ms=int((time.monotonic() - clock) * 1000), **common)
    return result


def _read(ctx: SimpleNamespace, definition: ReportDefinition, raw: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    connection_id = definition.connection_id
    try:
        connection_id = ctx.chosen_connection(payload, definition)
        if ctx.adapter_kind(connection_id) != "mongodb" or definition.query_language in ("sql", "none"):
            raise ValueError("Read fields needs a MongoDB query and a MongoDB data adapter")
        hint, values, rows = "", {}, []
        try:
            values = ctx.admin_parameters(payload, definition)
        except ValueError as exc:
            hint = f"{exc}."                               # an empty or wrong test value: the fields can still be read
        else:
            rows = ctx.run_report_rows(definition, values, connection_id, max_rows=READ_RECORDS, limit_rows=True)
        source = "data" if rows else ""
        if not rows:
            pipeline = mq.parse_query_source(definition.query_language, raw.get("querySource") or "")
            client, database = ctx.get_connection(connection_id)
            if "$P{" in definition.collection and hint:    # its name is calculated from the missing test value
                raise ValueError(hint)
            collection = client[database][mq.resolve_collection(definition.collection, values)]
            limit = ctx.settings.max_time_ms
            rows = mongodb._execute_report_pipeline(collection, _without_filters(pipeline, values), max_time_ms=limit,
                                                    allow_disk_use=ctx.settings.allow_disk_use, max_rows=READ_RECORDS)
            source = "sample" if rows else ""
            if rows and not hint:
                hint = _type_hint(collection, pipeline, values, limit)
            elif not rows and not hint:
                hint = f"The collection {definition.collection} has no records the query can read: check its name."
        return {"columns": field_names(rows), "from": source, "hint": hint, "records": len(rows), "connectionId": connection_id}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except MongoReadAccessError as exc:
        raise HTTPException(status_code=503, detail=ctx.access_error_detail(exc, connection_id)) from None
    except PyMongoError as exc:
        LOG.exception("Reading the fields of a draft failed")
        raise HTTPException(status_code=503, detail=f"MongoDB refused the query ({type(exc).__name__}); see the service log (Logs tab)") from None
