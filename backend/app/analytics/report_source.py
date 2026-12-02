"""The "Analytics model" data source: Reports and the Query workspace read the Analytics datasets with SQL.

Every Analytics dataset is a Parquet file imported from its own data adapter (MongoDB, a SQL database, files…). This
source opens them all in one in-process DuckDB, so one report query can join data that came from different adapters,
along the relationships of the Analytics model or by hand.

* The id `analytics-model` works wherever a data adapter id goes (report, sub-dataset, Query workspace). It is not a
  stored data adapter: it has no address and no password, and it is the same on every server.
* SQL only (the report's SQL with $P{…} and $X{IN …} parameters, bound as values). One reading statement; DuckDB is
  locked: only the datasets' own files can be read, nothing written, no setting changed, a time limit per query.
* The data is as fresh as the datasets' last refresh, not live: `sources()` says which datasets a query reads, from
  which adapter (name and type only) and when each was refreshed.
* Who sees what: in the Designer and the Query workspace a signed-in user reads only the datasets of folders they may
  see (`reader(...)`); a published report run reads the datasets its query names, like any data adapter of the report
  (the report's own folder permission decides who may run it), and the publisher must have been able to see them.
"""
from __future__ import annotations

import contextvars
import re
from contextlib import contextmanager
from typing import Any, Iterator

from backend.app.analytics import importer, settings, store
from backend.app.analytics.engine import AmbiguousPath, Plan, QueryError
from backend.app.connectors.errors import ConnectorQueryError
from backend.app.constants import ANALYTICS_MODEL_ID, ANALYTICS_MODEL_KIND, ANALYTICS_MODEL_URL

MODEL_ID, MODEL_KIND, MODEL_URL = ANALYTICS_MODEL_ID, ANALYTICS_MODEL_KIND, ANALYTICS_MODEL_URL
MODEL_NAME = "Analytics model"
MAX_JOIN_DATASETS = 8

# The dataset ids the current caller may read; None = every dataset (a published report run, the admin token).
_VISIBLE: contextvars.ContextVar = contextvars.ContextVar("analytics_model_visible", default=None)


def is_model(connection_id: Any) -> bool:
    return str(connection_id or "").strip() == MODEL_ID


def available() -> bool:
    """The Analytics part is on and DuckDB is installed."""
    from backend.app.security.access import enabled_areas  # noqa: PLC0415
    if "analytics" not in enabled_areas():
        return False
    try:
        import duckdb  # noqa: F401, PLC0415
    except ImportError:  # pragma: no cover - requirements.txt installs it
        return False
    return True


def adapter_entry(uses: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """How the model shows in a list of data adapters (no address, nothing to configure)."""
    return {"id": MODEL_ID, "name": MODEL_NAME, "type": MODEL_KIND, "folder": "", "database": "Analytics datasets",
            "credentialSource": "Built in", "configured": True, "area": "", "options": [], "usedBy": (uses or {}).get("server", []),
            "uses": uses or {}, "builtIn": True,
            "description": "SQL over the Analytics datasets: data from several data adapters in one query"}


def visible_ids(session: dict[str, Any] | None) -> set[str] | None:
    """The datasets a signed-in user may read (folder permission Run or more); None without a session."""
    if session is None:
        return None
    from backend.app.security import permissions  # noqa: PLC0415
    rules = permissions.load_rules()
    return {item["id"] for item in store.datasets()
            if permissions.level(session, item.get("folder") or "Analytics", rules) >= permissions.RUN}


@contextmanager
def reader(session: dict[str, Any] | None) -> Iterator[None]:
    """Within this block the model shows only what `session` may see."""
    token = _VISIBLE.set(visible_ids(session))
    try:
        yield
    finally:
        _VISIBLE.reset(token)


def readable() -> list[dict[str, Any]]:
    """The datasets the model offers here. The sample datasets (synthetic demo data, samples.py) stay in Analytics:
    Query, the Designer and report runs never see them."""
    allowed = _VISIBLE.get()
    return [item for item in store.datasets() if not item.get("sample") and (allowed is None or item["id"] in allowed)]


def open_model(_url: str, timeout_ms: int):
    """A locked DuckDB connection with one view per dataset (its name and its id), like a Files data adapter."""
    from backend.app.connectors.sources import DuckConnection  # noqa: PLC0415
    datasets = readable()
    duck = DuckConnection(int(timeout_ms))          # the report's own time limit (longer for background exports)
    con = duck.con
    con.execute(f"SET memory_limit = '{settings.memory_limit()}'")
    con.execute(f"SET threads = {int(settings.threads())}")
    names: set[str] = set()
    paths: list[str] = []
    for item in datasets:
        path = importer.file_path(item.get("file") or "") if item.get("file") else None
        if item.get("status") != "ready" or path is None or not path.exists():
            continue
        quoted = importer.quote_path(path)
        for name in (item["name"], item["id"]):
            if name.casefold() in names:
                continue
            # plain views (not TEMP): the query runs on a cursor, which does not see another cursor's temp views
            con.execute(f"CREATE VIEW {_q(name)} AS SELECT * FROM read_parquet({quoted})")  # nosec B608 - quoted names, own paths
            names.add(name.casefold())
        paths.append(quoted)
    if not paths:
        duck.close()
        raise ConnectorQueryError("No Analytics dataset has data yet (or you may not see any): make a dataset in "
                                  "Analytics → Data and refresh it")
    # the sandbox: from here on only these files can be read, nothing written outside memory, no setting changed
    con.execute(f"SET allowed_paths = [{', '.join(paths)}]")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return duck


# ------------------------------------------------------------------ what a query reads
_WORD = re.compile(r'"((?:[^"]|"")+)"|([A-Za-z_][A-Za-z0-9_]*)')
_STRIP = re.compile(r"--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'", re.S)


def datasets_in(sql: str, datasets: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The datasets a SQL text names (by name or id, quoted or not), in the order of the dataset list."""
    words = {(m.group(1) or m.group(2) or "").replace('""', '"').casefold() for m in _WORD.finditer(_STRIP.sub(" ", str(sql or "")))}
    return [item for item in (readable() if datasets is None else datasets)
            if item["name"].casefold() in words or item["id"].casefold() in words]


def _adapter_names() -> dict[str, dict[str, str]]:
    from backend.app.connectors.profiles import load_connection_profiles  # noqa: PLC0415
    return {item["id"]: {"name": item.get("name") or item["id"], "type": item.get("type", "mongodb")} for item in load_connection_profiles()}


def sources(sql: str) -> list[dict[str, Any]]:
    """For the screen: each dataset the query reads, its data adapter (name and type, never an address) and the last
    refresh. A sample dataset says it is synthetic."""
    return [source_of(item) for item in datasets_in(sql)]


def source_of(item: dict[str, Any], adapters: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """Where one dataset's data comes from (the same words as a dashboard tile's ⓘ)."""
    from backend.app.analytics import samples  # noqa: PLC0415
    adapters = _adapter_names() if adapters is None else adapters
    kind = item.get("sourceKind") or ""
    adapter = adapters.get(str(item.get("connectionId") or ""))
    if kind in ("pipeline", "python"):
        label, db_type = ("Pipeline" if kind == "pipeline" else "Python script"), kind
    elif item.get("sample") and item.get("connectionId") in samples.DEMO_ADAPTERS:
        label, db_type = samples.DEMO_ADAPTERS[item["connectionId"]]
    elif adapter is not None:
        label, db_type = adapter["name"], adapter["type"]
    else:
        label, db_type = ("Data in the file (no data adapter here)" if item.get("file") else "No data adapter"), ""
    return {"dataset": item["name"], "datasetId": item["id"], "folder": item.get("folder") or "", "adapter": label,
            "adapterType": db_type, "lastRefresh": item.get("refreshedAt") or "", "status": item.get("status") or "",
            "rows": item.get("rowCount")}


def schema() -> dict[str, Any]:
    """The Query workspace's table tree: one table per dataset the caller may see, the relationships as keys."""
    tables = []
    adapters = _adapter_names()
    for item in sorted(readable(), key=lambda d: d["name"].casefold()):
        tables.append({"schema": "main", "id": item["id"], "name": item["name"], "kind": "table" if item.get("status") == "ready" else "view",
                       "columns": [{"name": col["name"], "type": col.get("kind") or col.get("type") or "", "nullable": True, "pk": False}
                                   for col in item.get("columns") or []],
                       "source": source_of(item, adapters)})
    names = {item["id"]: item["name"] for item in readable()}
    links = []
    for rel in store.relationships():
        if rel.get("active") is False or rel["fromDataset"] not in names or rel["toDataset"] not in names:
            continue
        links.append({"schema": "main", "table": names[rel["fromDataset"]], "column": rel["fromColumn"],
                      "refSchema": "main", "refTable": names[rel["toDataset"]], "refColumn": rel["toColumn"],
                      "cardinality": rel.get("cardinality") or "many-to-one", "relationship": rel.get("id") or ""})
        for table in tables:
            if table["name"] == names[rel["fromDataset"]]:
                for col in table["columns"]:
                    if col["name"] == rel["fromColumn"]:
                        col["ref"] = f"{names[rel['toDataset']]}.{rel['toColumn']}"
    # one schema, "main": the SQL names a dataset without a schema in front ("Orders", not "x"."Orders")
    return {"kind": MODEL_KIND, "schemas": [{"name": "main", "tables": tables}] if tables else [],
            "foreignKeys": links, "truncated": False}


# ------------------------------------------------------------------ a join written from the model
def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def join_sql(dataset_ids: list[str], paths: dict[str, list[str]] | None = None, limit: int | None = 1000) -> dict[str, Any]:
    """SQL that joins the chosen datasets along the model (the first one is where the rows come from; the others are
    joined to it with LEFT JOIN along the shortest chain of active relationships). Two chains that are equally short
    are not guessed: the answer then has `ambiguous` with the options to choose from (send them back as `paths`)."""
    seen: list[str] = []
    for value in dataset_ids or []:
        if str(value) not in seen:
            seen.append(str(value))
    if not seen:
        raise QueryError("Choose at least one dataset")
    if len(seen) > MAX_JOIN_DATASETS:
        raise QueryError(f"At most {MAX_JOIN_DATASETS} datasets in one join")
    by_id = {item["id"]: item for item in readable()}
    missing = [value for value in seen if value not in by_id]
    if missing:
        raise QueryError("A chosen dataset does not exist or you may not see it")
    base = by_id[seen[0]]
    plan = Plan(base, by_id, store.relationships(), paths or {})
    alias = {base["id"]: "d0"}
    joins: list[str] = []
    steps: list[dict[str, Any]] = []
    unrelated: list[str] = []
    try:
        for target in seen[1:]:
            chain = plan.path(target)
            if chain is None:
                unrelated.append(by_id[target]["name"])
                continue
            for a, ac, b, bc, rel_id, card in chain:
                if b in alias:
                    continue
                alias[b] = f"d{len(alias)}"
                left, right = f"{alias[a]}.{_q(ac)}", f"{alias[b]}.{_q(bc)}"
                kinds = {store.column_kind((a, ac)), store.column_kind((b, bc))}
                if len(kinds) > 1:
                    left, right = f"CAST({left} AS VARCHAR)", f"CAST({right} AS VARCHAR)"
                joins.append(f"LEFT JOIN {_q(by_id[b]['name'])} AS {alias[b]} ON {left} = {right}")
                steps.append({"relationship": rel_id, "from": by_id[a]["name"], "fromColumn": ac, "to": by_id[b]["name"],
                              "toColumn": bc, "cardinality": card})
    except AmbiguousPath as exc:
        return {"sql": "", "ambiguous": {"dataset": exc.dataset, "options": exc.options}, "message": str(exc)}
    if unrelated:
        raise QueryError(f"{', '.join(unrelated)} is not related to {base['name']} in the model: relate the datasets "
                         "in Analytics → Model first, or write the JOIN yourself")
    columns, taken = [], set()
    for item_id, name in alias.items():
        for col in by_id[item_id].get("columns") or []:
            label = col["name"] if col["name"].casefold() not in taken else f"{by_id[item_id]['name']} {col['name']}"
            taken.add(label.casefold())
            columns.append(f"{name}.{_q(col['name'])}" + ("" if label == col["name"] else f" AS {_q(label)}"))
    sql = (f"SELECT {', '.join(columns) or '*'}\nFROM {_q(base['name'])} AS d0"
           + "".join(f"\n{join}" for join in joins) + (f"\nLIMIT {int(limit)}" if limit else ""))
    warnings = []
    if any(step["cardinality"] in ("one-to-many", "many-to-many") for step in steps):
        warnings.append("A record of the first dataset can repeat once for each matching record of a joined dataset; "
                        "add up totals in the report with care (or start from the dataset on the 'many' side)")
    return {"sql": sql, "steps": steps, "warnings": warnings, "datasets": [by_id[i]["name"] for i in alias]}



# ------------------------------------------------------------------ publishing
def _session_of(username: str) -> dict[str, Any] | None:
    from backend.app.security.users import derived_role, find_user, is_super_admin, user_rights  # noqa: PLC0415
    user = find_user(str(username or ""))
    if user is None:
        return None
    rights, super_admin = user_rights(user), is_super_admin(user)
    return {"username": user["username"], "role": derived_role(rights, super_admin), "rights": rights, "superAdmin": super_admin}


def check_publisher(queries: list[str], username: str) -> None:
    """A report that reads the model may be published only by someone who may see every dataset its queries name
    (otherwise publishing would be a way round the datasets' folder permissions). ValueError says what is wrong."""
    session = _session_of(username) if username else None
    if session is None:
        return                                           # the admin token / automation: full access
    allowed = visible_ids(session) or set()
    everything = store.datasets()
    for text in queries:
        if any(item["id"] not in allowed for item in datasets_in(text, everything)):
            raise ValueError("The report's query reads an Analytics dataset you may not see; ask the dataset's owner for "
                             "access to its folder, or change the query")
