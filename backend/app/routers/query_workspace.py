"""The Query workspace (/query) API: browse a data adapter and run read-only queries. Needs the Designer right.

    POST /api/query/mongo/collections   {connectionId, search, offset, limit}            -> {collections, total, more} (one page)
    POST /api/query/mongo/find          {connectionId, collection, filter, projection, sort, skip, limit}
    POST /api/query/mongo/aggregate     {connectionId, collection, stages: [text…], limit} (the first n stages: a preview)
    POST /api/query/mongo/fields        {connectionId, collection}                       -> fields in a sample
    POST /api/query/sql/schema          {connectionId}                                   -> schemas, tables, columns, keys
    POST /api/query/sql/run             {connectionId, sql, parameters, limit}           -> columns, rows
    POST /api/query/model/join          {datasets: [ids], paths}                         -> SQL joining them along the model
    POST /api/query/model/sources       {sql}                                            -> the datasets it reads, their adapters
    POST /api/query/model/datasets      {}                                               -> the datasets and relationships one may see
    POST /api/query/sql/view            {connectionId, schema, name, sql}                -> CREATE VIEW in that database
    POST /api/query/mongo/view          {connectionId, collection, name, stages}         -> db.createView in that database
    POST /api/query/mongo/set           {connectionId, collection, id, field, old, hadField, value, kind} -> one field changed

Two actions here write to a database, and both are recorded in the audit trail: creating a view needs the Query and
the "Create views" rights (services/views.py says what is checked); changing one field of one MongoDB document (a cell
of the result grid) needs the Query and the "Edit data" rights, and happens only if the field still holds what was read.

The Analytics model (connectionId "analytics-model") is one more SQL source: its tables are the Analytics datasets
the user may see, so one query can join data from several data adapters (analytics/report_source.py).
"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from pymongo.errors import PyMongoError
from starlette.concurrency import run_in_threadpool

from backend.app.connectors.errors import ConnectorQueryError
from backend.app.constants import ANALYTICS_MODEL_ID
from backend.app.services import explorer, views

COLLECTION_NAME = re.compile(r"^[^\x00$][^\x00]{0,254}$")


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    require_admin = ctx.require_admin
    json_body = ctx.json_body

    def limit_ms() -> int:
        return min(int(getattr(ctx.settings, "max_time_ms", 30_000) or 30_000), 60_000)

    async def call(work: Callable[[], Any]) -> Any:
        try:
            return await run_in_threadpool(work)
        except HTTPException:
            raise
        except (ValueError, ConnectorQueryError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except PyMongoError as exc:
            from backend.app.connectors.mongodb import _safe_mongo_error
            raise HTTPException(status_code=422, detail=f"MongoDB: {_safe_mongo_error(exc)}") from None

    async def mongo(request: Request, need_collection: bool = True) -> tuple[Any, str, dict[str, Any]]:
        require_admin(request, "query")
        payload = await json_body(request)
        connection_id = str(payload.get("connectionId") or "").strip()
        if not connection_id:
            raise HTTPException(status_code=422, detail="Choose a data adapter")
        ctx.require_area(connection_id, "query")
        collection = str(payload.get("collection") or "")
        if need_collection and not COLLECTION_NAME.match(collection):
            raise HTTPException(status_code=422, detail="Choose a collection")
        client, database = await run_in_threadpool(ctx.get_connection, connection_id)
        return client[database], collection, payload

    @app.post("/api/query/mongo/collections")
    async def query_mongo_collections(request: Request) -> dict[str, Any]:
        db, _collection, payload = await mongo(request, need_collection=False)
        search = str(payload.get("search") or "")[:120]
        try:
            offset, limit = int(payload.get("offset") or 0), int(payload.get("limit") or 50)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="offset and limit are numbers") from None
        page = await call(lambda: explorer.mongo_collections(db, search=search, offset=offset, limit=limit))
        return {**page, "database": db.name, "search": search}

    @app.post("/api/query/mongo/find")
    async def query_mongo_find(request: Request) -> dict[str, Any]:
        db, collection, payload = await mongo(request)
        return await call(lambda: explorer.mongo_find(db, collection, payload, limit_ms()))

    @app.post("/api/query/mongo/aggregate")
    async def query_mongo_aggregate(request: Request) -> dict[str, Any]:
        db, collection, payload = await mongo(request)
        result = await call(lambda: explorer.mongo_aggregate(db, collection, payload, limit_ms()))
        result["code"] = await call(lambda: explorer.shell_code(collection, explorer.mongo_pipeline(payload.get("stages", []))))
        return result

    @app.post("/api/query/mongo/fields")
    async def query_mongo_fields(request: Request) -> dict[str, Any]:
        db, collection, _payload = await mongo(request)
        return await call(lambda: explorer.mongo_fields(db, collection, limit_ms()))

    async def sql(request: Request) -> tuple[str, str, dict[str, Any]]:
        require_admin(request, "query")
        payload = await json_body(request)
        connection_id = str(payload.get("connectionId") or "").strip()
        ctx.require_area(connection_id, "query")
        kind, url = ctx.sql_adapter(connection_id)
        return kind, url, payload

    def model():
        from backend.app.analytics import report_source  # noqa: PLC0415 - the Analytics part is optional
        if not report_source.available():
            raise HTTPException(status_code=404, detail="The Analytics model is not available on this server")
        return report_source

    async def as_reader(request: Request, work: Callable[[], Any]) -> Any:
        """Run `work` while the Analytics model shows only the datasets of this user (the context goes with the thread)."""
        source = model()
        with source.reader(ctx.current_session(request)):
            return await call(work)

    def designer_or_query(request: Request) -> None:
        try:
            require_admin(request, "query")
        except HTTPException:
            require_admin(request, "designer")

    @app.post("/api/query/sql/schema")
    async def query_sql_schema(request: Request) -> dict[str, Any]:
        kind, url, payload = await sql(request)
        if str(payload.get("connectionId") or "").strip() == ANALYTICS_MODEL_ID:
            return await as_reader(request, lambda: model().schema())
        return await call(lambda: explorer.sql_schema(kind, url))

    @app.post("/api/query/sql/run")
    async def query_sql_run(request: Request) -> dict[str, Any]:
        kind, url, payload = await sql(request)
        if str(payload.get("connectionId") or "").strip() == ANALYTICS_MODEL_ID:
            def run() -> dict[str, Any]:
                found = explorer.sql_run(kind, url, payload, limit_ms())
                return {**found, "sources": model().sources(str(payload.get("sql") or ""))}
            return await as_reader(request, run)
        return await call(lambda: explorer.sql_run(kind, url, payload, limit_ms()))

    @app.post("/api/query/model/join")
    async def query_model_join(request: Request) -> dict[str, Any]:
        """SQL that joins the chosen Analytics datasets along the model's relationships (Query workspace and Designer)."""
        designer_or_query(request)
        payload = await json_body(request)
        ids = payload.get("datasets")
        paths = payload.get("paths")
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise HTTPException(status_code=422, detail="datasets must be a list of dataset ids")
        if paths is not None and not (isinstance(paths, dict) and all(
                isinstance(k, str) and isinstance(v, list) and all(isinstance(x, str) for x in v) for k, v in paths.items())):
            raise HTTPException(status_code=422, detail="paths must be {dataset id: [relationship ids]}")
        from backend.app.analytics.engine import QueryError  # noqa: PLC0415
        source = model()
        with source.reader(ctx.current_session(request)):
            try:
                return await call(lambda: source.join_sql(ids, paths))
            except QueryError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.post("/api/query/model/sources")
    async def query_model_sources(request: Request) -> dict[str, Any]:
        """Which datasets a model query reads: the adapter each came from (name and type) and its last refresh."""
        designer_or_query(request)
        payload = await json_body(request)
        source = model()
        text = str(payload.get("sql") or "")[:100_000]
        with source.reader(ctx.current_session(request)):
            return {"sources": await call(lambda: source.sources(text))}

    @app.post("/api/query/model/datasets")
    async def query_model_datasets(request: Request) -> dict[str, Any]:
        """The datasets (tables) and relationships of the model this user may see: the Designer's join helper."""
        designer_or_query(request)
        await json_body(request)
        return await as_reader(request, lambda: model().schema())

    # ------------------------------------------------------------------ views (writes to the database)
    def require_views(request: Request) -> None:
        require_admin(request, "query")
        session = getattr(request.state, "session", None)
        if session is not None and not ({"views", "admin"} & set(session.get("rights") or ())):
            raise HTTPException(status_code=403, detail="Creating a view needs the Create views right (ask an administrator)")

    @app.post("/api/query/sql/view")
    async def query_sql_view(request: Request) -> dict[str, Any]:
        require_views(request)
        payload = await json_body(request)
        connection_id = str(payload.get("connectionId") or "").strip()
        ctx.require_area(connection_id, "query")
        if connection_id == ANALYTICS_MODEL_ID:
            raise HTTPException(status_code=422, detail="The Analytics model is read-only: a view there is a dataset (Analytics)")
        kind, url = ctx.sql_adapter(connection_id)
        schema, name, text = str(payload.get("schema") or ""), str(payload.get("name") or ""), str(payload.get("sql") or "")[:100_000]
        made = await call(lambda: views.create_sql_view(kind, url, schema, name, text, limit_ms()))
        ctx.audit_event(request, "query.view.created", f"{connection_id}:{made['schema'] + '.' if made['schema'] else ''}{made['name']}",
                        {"connectionId": connection_id, "kind": kind, "select": made["select"][:2000]})
        return {**made, "connectionId": connection_id}

    @app.post("/api/query/mongo/view")
    async def query_mongo_view(request: Request) -> dict[str, Any]:
        require_views(request)
        db, collection, payload = await mongo(request)
        connection_id = str(payload.get("connectionId") or "").strip()
        made = await call(lambda: views.create_mongo_view(db, str(payload.get("name") or ""), collection, payload.get("stages", [])))
        ctx.audit_event(request, "query.view.created", f"{connection_id}:{made['name']}",
                        {"connectionId": connection_id, "viewOn": collection, "stages": made["stages"]})
        return {**made, "connectionId": connection_id}

    # ------------------------------------------------------------------ one edited cell (writes to the database)
    @app.post("/api/query/mongo/set")
    async def query_mongo_set(request: Request) -> dict[str, Any]:
        require_admin(request, "query")
        session = getattr(request.state, "session", None)
        if session is not None and not ({"edit", "admin"} & set(session.get("rights") or ())):
            raise HTTPException(status_code=403, detail="Changing data needs the Edit data right (ask an administrator)")
        db, collection, payload = await mongo(request)
        connection_id = str(payload.get("connectionId") or "").strip()
        done = await call(lambda: explorer.mongo_set_field(db, collection, payload))
        ctx.audit_event(request, "query.data.changed", f"{connection_id}:{collection}",
                        {"connectionId": connection_id, "collection": collection, "id": payload.get("id"), "field": done["field"],
                         "old": str(payload.get("old"))[:500], "new": str(done["value"])[:500]})
        return done
