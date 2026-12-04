"""The query engine: a visual (fields to group by, values to summarise, filters) → DuckDB SQL over Parquet files.

Nothing a caller sends is put into the SQL as text except names that were checked against the dataset's columns
(and then quoted); every value is a bound parameter, cast to the column's own type. Fields of other datasets are
reached through the model's relationships (LEFT JOIN along the shortest path), so one visual can combine a MongoDB
dataset with a SQL Server one.

Every query has a memory limit (ANALYTICS_MEMORY_LIMIT; DuckDB spills to disk beyond it), a thread limit, a time
limit (ANALYTICS_QUERY_TIMEOUT_SECONDS, then it is interrupted) and a row limit (ANALYTICS_QUERY_MAX_ROWS).

Result cache: a visual's answer is kept in memory for ANALYTICS_QUERY_CACHE_SECONDS (default 300; 0 = off), at most
ANALYTICS_QUERY_CACHE_ENTRIES answers (default 200), each at most CACHE_MAX_ROWS rows. The key is the SQL with its
parameters, and the SQL names the Parquet file of every dataset it reads; a refresh writes a new file, so it never
answers from old data. Saved DAX / SQL queries (queries.py) are not cached.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import OrderedDict
from datetime import date, datetime, time as clock_time
from decimal import Decimal
from typing import Any

from backend.app.analytics import importer, ml, settings, store
from backend.app.logs import LOG

TYPE_PATTERN = re.compile(r"^[A-Z0-9_(), ]{1,60}$")
AGG_SQL = {"sum": "SUM({c})", "avg": "AVG({c})", "min": "MIN({c})", "max": "MAX({c})", "count": "COUNT({c})",
           "distinct": "COUNT(DISTINCT {c})", "countrows": "COUNT(*)", "median": "MEDIAN({c})"}
AGG_LABEL = {"sum": "Sum of", "avg": "Average of", "min": "Min of", "max": "Max of", "count": "Count of",
             "distinct": "Distinct", "countrows": "Count of rows", "median": "Median of"}
NUMBER_ONLY = {"sum", "avg", "median"}
BUCKET_SQL = {
    "year": "strftime(TRY_CAST({c} AS TIMESTAMP), '%Y')",
    "quarter": "strftime(TRY_CAST({c} AS TIMESTAMP), '%Y') || '-Q' || CAST(quarter(TRY_CAST({c} AS TIMESTAMP)) AS VARCHAR)",
    "month": "strftime(TRY_CAST({c} AS TIMESTAMP), '%Y-%m')",
    "week": "strftime(date_trunc('week', TRY_CAST({c} AS TIMESTAMP)), '%Y-%m-%d')",
    "day": "strftime(TRY_CAST({c} AS TIMESTAMP), '%Y-%m-%d')",
}


class QueryError(ValueError):
    """The visual cannot be answered (unknown field, no path between datasets, …): shown to the user as is."""


class QueryTimeout(RuntimeError):
    pass


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date, clock_time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, float) and value != value:          # NaN
        return None
    if isinstance(value, (bytes, bytearray)):
        return None
    return value


MAX_PATH_OPTIONS = 6
FAN_OUT = {"one-to-many", "many-to-many"}       # stepping into the "many" side repeats the rows already joined
TOTALS = {"sum", "avg", "count", "countrows", "median"}  # wrong when rows repeat (distinct, min and max are not)


def flip(cardinality: str) -> str:
    left, _, right = (cardinality or "many-to-one").partition("-to-")
    return f"{right}-to-{left}"


class AmbiguousPath(QueryError):
    """Two or more equally short relationship paths lead to a dataset: the visual must choose one ("paths")."""

    def __init__(self, message: str, dataset: str, options: list[list[dict[str, Any]]]):
        super().__init__(message)
        self.dataset = dataset
        self.options = options


class Plan:
    """The datasets one query needs, their aliases and the joins between them.

    A dataset is reached along the shortest chain of active relationships from the visual's dataset. When two chains
    are equally short (a loop in the model) the engine does not pick one: it raises AmbiguousPath, and the visual names
    the relationships to follow in "paths" ({dataset id: [relationship ids]})."""

    def __init__(self, base: dict[str, Any], datasets: dict[str, dict[str, Any]], relationships: list[dict[str, Any]],
                 chosen: dict[str, list[str]] | None = None):
        self.base = base
        self.datasets = datasets
        self.relationships = [rel for rel in relationships if rel.get("active") is not False]
        self.by_id = {rel.get("id"): rel for rel in self.relationships if rel.get("id")}
        self.chosen = chosen or {}
        self.alias = {base["id"]: "t0"}
        self.joins: list[str] = []
        self.steps: list[dict[str, Any]] = []          # the relationships this query follows, in join order
        self.where = ""
        self.columns = {item_id: {col["name"]: col for col in item.get("columns") or []} for item_id, item in datasets.items()}

    def _edges(self, node: str):
        for rel in self.relationships:
            card = rel.get("cardinality") or "many-to-one"
            for a, ac, b, bc, way in ((rel["fromDataset"], rel["fromColumn"], rel["toDataset"], rel["toColumn"], card),
                                      (rel["toDataset"], rel["toColumn"], rel["fromDataset"], rel["fromColumn"], flip(card))):
                if a == node and b in self.datasets:
                    yield (a, ac, b, bc, rel.get("id") or "", way)

    def shortest(self, target: str) -> list[list[tuple]]:
        """Every shortest chain of steps (from, from column, to, to column, relationship id, cardinality) to target
        (at most MAX_PATH_OPTIONS of them)."""
        start = self.base["id"]
        if target == start:
            return [[]]
        level: list[tuple[str, list]] = [(start, [])]
        seen = {start}
        while level:
            found, after, reached = [], [], set()
            for node, steps in level:
                for edge in self._edges(node):
                    b = edge[2]
                    if b in seen:
                        continue
                    chain = [*steps, edge]
                    if b == target:
                        found.append(chain)
                    else:
                        after.append((b, chain))
                        reached.add(b)
            if found:
                return found[:MAX_PATH_OPTIONS]
            seen |= reached
            level = after[:500]
        return []

    def path(self, target: str) -> list[tuple] | None:
        if target in self.chosen:
            return self._chosen(target)
        options = self.shortest(target)
        if not options:
            return None
        if len(options) > 1:
            name = self.datasets[target]["name"]
            described = [[self.describe(step) for step in chain] for chain in options]
            routes = "; ".join(" → ".join([self.base["name"], *[d["toName"] for d in chain]]) for chain in described)
            raise AmbiguousPath(f"{name} can be reached from {self.base['name']} in {len(options)} ways ({routes}): "
                                "choose the path the visual should follow", target, described)
        return options[0]

    def _chosen(self, target: str) -> list[tuple]:
        """The chain of relationships the visual chose, checked: active, connected, from the base to target."""
        node, steps = self.base["id"], []
        for rel_id in self.chosen[target]:
            rel = self.by_id.get(rel_id)
            if rel is None:
                raise QueryError(f"The chosen path to {self.datasets[target]['name']} uses a relationship that is not active "
                                 "or no longer exists: choose the path again")
            card = rel.get("cardinality") or "many-to-one"
            if rel["fromDataset"] == node:
                step = (node, rel["fromColumn"], rel["toDataset"], rel["toColumn"], rel_id, card)
            elif rel["toDataset"] == node:
                step = (node, rel["toColumn"], rel["fromDataset"], rel["fromColumn"], rel_id, flip(card))
            else:
                raise QueryError(f"The chosen path to {self.datasets[target]['name']} is not connected: choose the path again")
            if step[2] not in self.datasets:
                raise QueryError("The chosen path uses a dataset that no longer exists: choose the path again")
            steps.append(step)
            node = step[2]
        if node != target:
            raise QueryError(f"The chosen path does not end at {self.datasets[target]['name']}: choose the path again")
        return steps

    def describe(self, step: tuple) -> dict[str, Any]:
        a, ac, b, bc, rel_id, card = step
        return {"relationship": rel_id, "fromDataset": a, "fromName": self.datasets[a]["name"], "fromColumn": ac,
                "toDataset": b, "toName": self.datasets[b]["name"], "toColumn": bc, "cardinality": card}

    def reach(self, dataset_id: str) -> str | None:
        """The alias of a dataset, joining it in when needed (None: no relationship path)."""
        if dataset_id in self.alias:
            return self.alias[dataset_id]
        steps = self.path(dataset_id)
        if steps is None:
            return None
        for step in steps:
            a, ac, b, bc = step[:4]
            if b in self.alias:
                continue
            target = self.datasets[b]
            path = importer.file_path(target.get("file", ""))
            if path is None or not path.exists():
                raise QueryError(importer.no_data(target))
            self.alias[b] = f"t{len(self.alias)}"
            left, right = f"{self.alias[a]}.{ident(ac)}", f"{self.alias[b]}.{ident(bc)}"
            kinds = {(self.columns[a].get(ac) or {}).get("kind"), (self.columns[b].get(bc) or {}).get("kind")}
            if len(kinds) > 1:            # text and number keys (a MongoDB "42" and a SQL 42) are compared as text
                left, right = f"CAST({left} AS VARCHAR)", f"CAST({right} AS VARCHAR)"
            self.joins.append(f"LEFT JOIN read_parquet({importer.quote_path(path)}) AS {self.alias[b]} ON {left} = {right}")
            self.steps.append({**self.describe(step), "fromAlias": self.alias[a], "toAlias": self.alias[b]})
        return self.alias[dataset_id]

    def fans_out(self) -> list[dict[str, Any]]:
        """The steps that repeat rows (into the "many" side of a relationship)."""
        return [step for step in self.steps if step["cardinality"] in FAN_OUT]

    def column(self, field: dict[str, Any], *, optional: bool = False) -> tuple[str, dict[str, Any]] | None:
        """(SQL expression, column model) of a field; None for an unreachable optional field (a dashboard filter)."""
        dataset_id = field.get("dataset") or self.base["id"]
        if dataset_id not in self.datasets:
            if optional:
                return None
            raise QueryError(f"Unknown dataset '{dataset_id}'")
        column = self.columns[dataset_id].get(field.get("column", ""))
        if column is None:
            if optional:
                return None
            raise QueryError(f"'{field.get('column')}' is not a column of {self.datasets[dataset_id]['name']}")
        try:
            alias = self.reach(dataset_id)
        except AmbiguousPath:
            if optional:                  # a dashboard filter whose path is ambiguous does not apply (and says why)
                return None
            raise
        if alias is None:
            if optional:
                return None
            raise QueryError(f"{self.datasets[dataset_id]['name']} is not related to {self.base['name']}: "
                             "add a relationship in the Model")
        return f"{alias}.{ident(column['name'])}", column

    def why_not(self, field: dict[str, Any]) -> str:
        """Why a dashboard filter does not apply to this visual (shown on the tile)."""
        dataset_id = field.get("dataset") or self.base["id"]
        item = self.datasets.get(dataset_id)
        if item is None:
            return "its dataset no longer exists"
        if field.get("column", "") not in self.columns[dataset_id]:
            return f"'{field.get('column')}' is not a column of {item['name']} any more"
        try:
            options = [self._chosen(dataset_id)] if dataset_id in self.chosen else self.shortest(dataset_id)
        except QueryError as exc:
            return str(exc)
        if not options:
            return f"{item['name']} is not related to {self.base['name']} in the model"
        if len(options) > 1:
            return f"{item['name']} can be reached from {self.base['name']} in {len(options)} ways; choose a path for this visual"
        return "it does not reach this visual"


def _group_expr(expr: str, field: dict[str, Any]) -> str:
    bucket = field.get("bucket")
    return BUCKET_SQL[bucket].format(c=expr) if bucket else expr


def _cast(column: dict[str, Any]) -> str:
    kind = str(column.get("type") or "VARCHAR").upper()
    return kind if TYPE_PATTERN.fullmatch(kind) else "VARCHAR"


def _filter_sql(plan: Plan, item: dict[str, Any], params: list[Any], optional: bool) -> str | None:
    found = plan.column(item, optional=optional)
    if found is None:
        return None
    expr, column = found
    op, values = item["op"], list(item.get("values") or [])
    if item.get("bucket"):
        expr, cast = _group_expr(expr, item), "VARCHAR"
    else:
        cast = _cast(column)

    def bind(value: Any) -> str:
        params.append(value if value is None or isinstance(value, (bool, int, float)) else str(value))
        return f"TRY_CAST(? AS {cast})"

    if op == "is_null":
        return f"{expr} IS NULL"
    if op == "not_null":
        return f"{expr} IS NOT NULL"
    if op in ("in", "not_in"):
        if not values:
            return None if op == "in" and optional else ("FALSE" if op == "in" else None)
        has_null = any(value is None for value in values)
        listed = [bind(value) for value in values if value is not None]
        parts = [f"{expr} IN ({', '.join(listed)})"] if listed else []
        if has_null:
            parts.append(f"{expr} IS NULL")
        sql = "(" + " OR ".join(parts) + ")"
        return sql if op == "in" else f"NOT {sql}"
    if not values:
        raise QueryError(f"The filter on {column['name']} needs a value")
    if op == "between":
        if len(values) != 2:
            raise QueryError(f"The 'between' filter on {column['name']} needs two values")
        return f"{expr} BETWEEN {bind(values[0])} AND {bind(values[1])}"
    if op in ("contains", "starts"):
        params.append(str(values[0]).lower())
        function = "contains" if op == "contains" else "starts_with"
        return f"{function}(lower(CAST({expr} AS VARCHAR)), ?)"
    symbol = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
    return f"{expr} {symbol} {bind(values[0])}"


def compile_query(visual: dict[str, Any], extra_filters: list[dict[str, Any]] | None = None, *,
                  plan_out: list | None = None) -> tuple[str, list[Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """(sql, parameters, result columns, ignored dashboard filters) for one visual. Each ignored filter carries a
    "reason". When plan_out is a list, the Plan is appended to it (the joins it made: path, warnings, preview)."""
    every = {item["id"]: item for item in store.datasets()}
    base = every.get(visual["dataset"])
    if base is None:
        raise QueryError(f"Unknown dataset '{visual['dataset']}'")
    base_path = importer.file_path(base.get("file", ""))
    if base_path is None or not base_path.exists():
        raise QueryError(importer.no_data(base))
    plan = Plan(base, every, store.relationships(), visual.get("paths"))
    if plan_out is not None:
        plan_out.append(plan)
    params: list[Any] = []
    select, group, out_columns = [], [], []

    if visual.get("detail"):
        for index, field in enumerate(visual["columns"]):
            expr, column = plan.column(field)
            select.append(f"{expr} AS c{index}")
            out_columns.append({"name": column["name"], "label": field.get("label") or column.get("label") or column["name"],
                                "kind": column["kind"], "role": "column", "dataset": field.get("dataset") or base["id"]})
    else:
        for index, field in enumerate(visual["groupBy"]):
            expr, column = plan.column(field)
            grouped = _group_expr(expr, field)
            select.append(f"{grouped} AS g{index}")
            group.append(f"g{index}")
            out_columns.append({"name": column["name"], "label": field.get("label") or column.get("label") or column["name"],
                                "kind": "text" if field.get("bucket") else column["kind"], "role": "group",
                                "bucket": field.get("bucket", ""), "dataset": field.get("dataset") or base["id"]})
        for index, field in enumerate(visual["values"]):
            agg = field["agg"]
            if agg == "countrows":
                expr, column = "", {"name": "", "label": "rows", "kind": "number"}
            else:
                expr, column = plan.column(field)
                if agg in NUMBER_ONLY and column["kind"] != "number":
                    raise QueryError(f"'{column['name']}' is not a number: use count, distinct, min or max")
            select.append(f"{AGG_SQL[agg].format(c=expr)} AS v{index}")
            label = field.get("label") or (f"{AGG_LABEL[agg]} {column.get('label') or column['name']}" if agg != "countrows" else "Count of rows")
            out_columns.append({"name": column["name"], "label": label, "kind": "number" if agg != "min" and agg != "max" else column["kind"],
                                "role": "value", "agg": agg, "dataset": field.get("dataset") or base["id"]})
        if not select:
            raise QueryError("Add a field to group by or a value to summarise")

    where, ignored = [], []
    for item in visual.get("filters") or []:
        sql = _filter_sql(plan, item, params, optional=False)
        if sql:
            where.append(sql)
    for item in extra_filters or []:                 # dashboard filters: skipped for visuals they do not reach
        sql = _filter_sql(plan, item, params, optional=True)
        if sql:
            where.append(sql)
        elif item.get("op") != "in" or item.get("values"):
            ignored.append({**item, "reason": plan.why_not(item)})

    totals = [field for field in (visual.get("values") or []) if field.get("agg") in TOTALS] if not visual.get("detail") else []
    crossing = [step for step in plan.steps if step["cardinality"] == "many-to-many"]
    if totals and crossing:
        step = crossing[0]
        raise QueryError(f"{step['fromName']} and {step['toName']} are related many-to-many: sums, averages and counts across "
                         "it would count rows more than once, so they are not supported. Use distinct, min or max, a table "
                         "without totals, or relate both to a list (one-to-many) instead")

    order = []
    for item in visual.get("sort") or []:
        kind, _, number = item["by"].partition(":")
        name = {"group": "g", "value": "v", "column": "c"}[kind] + number
        if not any(part.endswith(f" AS {name}") for part in select):
            raise QueryError(f"Sort by {item['by']}: there is no such field in the visual")
        order.append(f"{name} {'DESC' if item['dir'] == 'desc' else 'ASC'} NULLS LAST")
    if not order and group:
        bucketed = any(field.get("bucket") for field in visual["groupBy"])
        order = ([f"{g} ASC NULLS LAST" for g in group] if bucketed or not visual["values"] else ["v0 DESC NULLS LAST"])
    analysis = visual.get("ml")
    if analysis and analysis["model"] == "forecast":
        order = ["g0 ASC NULLS LAST"] if group else order
    limit = row_limit(visual)

    sql = f"SELECT {', '.join(select)} FROM read_parquet({importer.quote_path(base_path)}) AS t0"
    if plan.joins:
        sql += " " + " ".join(plan.joins)
    if where:
        sql += " WHERE " + " AND ".join(where)
    plan.where = " AND ".join(where)                  # (the select part has no parameters: they all belong to it)
    if group:
        sql += " GROUP BY " + ", ".join(group)
    if order:
        sql += " ORDER BY " + ", ".join(order)
    if analysis and analysis["model"] != "forecast":      # the same random sample every time
        return f"SELECT * FROM ({sql}) USING SAMPLE reservoir({limit} ROWS) REPEATABLE (42)", params, out_columns, ignored
    sql += f" LIMIT {limit + 1}"
    return sql, params, out_columns, ignored


_GATE: threading.BoundedSemaphore | None = None
_GATE_SIZE = 0
_GATE_LOCK = threading.Lock()


def _gate() -> threading.BoundedSemaphore:
    """At most ANALYTICS_QUERIES_AT_ONCE queries run at the same time in this process; the others wait their turn.
    Without it, 50 people opening dashboards start 50 queries of ANALYTICS_THREADS threads each on a few CPUs: every
    one gets slower and the server does less in total (measured: tools/analytics_benchmark.py, docs/ANALYTICS_BENCHMARK.md)."""
    global _GATE, _GATE_SIZE
    size = settings.queries_at_once()
    with _GATE_LOCK:
        if _GATE is None or _GATE_SIZE != size:
            _GATE, _GATE_SIZE = threading.BoundedSemaphore(size), size
        return _GATE


def _execute(con: Any, sql: str, params: list[Any]) -> list[tuple]:
    gate = _gate()
    if not gate.acquire(timeout=settings.query_timeout_seconds()):
        raise QueryTimeout(f"The server is busy: {settings.queries_at_once()} queries are running and this one waited "
                           f"{settings.query_timeout_seconds()} s for its turn (ANALYTICS_QUERIES_AT_ONCE); try again")
    timer = threading.Timer(settings.query_timeout_seconds(), con.interrupt)
    timer.start()
    try:
        return con.execute(sql, params).fetchall()
    except Exception as exc:  # noqa: BLE001 - DuckDB raises its own classes
        if type(exc).__name__ == "InterruptException":
            raise QueryTimeout(f"The visual took longer than {settings.query_timeout_seconds()} s; filter it or summarise more") from None
        raise
    finally:
        timer.cancel()
        gate.release()


CACHE_MAX_ROWS = 20_000
_CACHE: OrderedDict[str, tuple[float, list[tuple]]] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_STATS = {"hits": 0, "misses": 0}


def _cache_setting(name: str, default: int, high: int) -> int:
    try:
        return max(0, min(high, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def cache_seconds() -> int:
    return _cache_setting("ANALYTICS_QUERY_CACHE_SECONDS", 300, 86_400)


def cache_entries() -> int:
    return _cache_setting("ANALYTICS_QUERY_CACHE_ENTRIES", 200, 10_000)


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
        _CACHE_STATS.update(hits=0, misses=0)


def cache_stats() -> dict[str, int]:
    with _CACHE_LOCK:
        return {**_CACHE_STATS, "entries": len(_CACHE)}


def _cached_execute(con: Any, sql: str, params: list[Any]) -> tuple[list[tuple], bool]:
    """(rows, from the cache?) for a visual's SQL (it names its Parquet files, so a refresh is a new key).
    con may be a function that opens the connection: then a cached answer opens none (that is most of its cost)."""
    seconds, size = cache_seconds(), cache_entries()
    if not seconds or not size:
        return _execute(con() if callable(con) else con, sql, params), False
    key = sql + "\x00" + json.dumps(params, default=str)
    now = time.monotonic()
    with _CACHE_LOCK:
        found = _CACHE.get(key)
        if found and now - found[0] < seconds:
            _CACHE.move_to_end(key)
            _CACHE_STATS["hits"] += 1
            return found[1], True
        _CACHE.pop(key, None)
        _CACHE_STATS["misses"] += 1
    rows = _execute(con() if callable(con) else con, sql, params)
    if len(rows) <= CACHE_MAX_ROWS:
        with _CACHE_LOCK:
            _CACHE[key] = (now, rows)
            while len(_CACHE) > size:
                _CACHE.popitem(last=False)
    return rows, False


def row_limit(visual: dict[str, Any]) -> int:
    if visual.get("ml"):
        return ml.MAX_ROWS
    return min(visual.get("limit") or settings.query_max_rows(), settings.query_max_rows())


def _analyse(config: dict[str, Any], columns: list[dict[str, Any]], rows: list[tuple], ignored: list, started: float) -> dict[str, Any]:
    try:
        answer = ml.run(config, columns, rows)
    except ml.MlError as exc:
        return {"error": str(exc)}
    except Exception:  # noqa: BLE001
        LOG.exception("The analysis %s failed", config["model"])
        return {"error": "The analysis could not be done with this data"}
    return {"columns": columns, "rows": [], "rowCount": len(rows), "truncated": len(rows) >= ml.MAX_ROWS, "ml": answer,
            "ignoredFilters": ignored, "durationMs": int((time.monotonic() - started) * 1000)}


def public_step(step: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in step.items() if key not in ("fromAlias", "toAlias")}


def join_warnings(plan: Plan, visual: dict[str, Any]) -> list[str]:
    """What the user should know about the joins of a visual (rows that repeat)."""
    out = []
    totals = not visual.get("detail") and any(field.get("agg") in TOTALS for field in visual.get("values") or [])
    for step in plan.fans_out():
        if step["cardinality"] == "one-to-many" and totals:
            out.append(f"Each {step['fromName']} row repeats for every matching {step['toName']} row: totals of "
                       f"{step['fromName']} columns count it more than once (totals of {step['toName']} columns are right)")
    return out


def preview(visual: dict[str, Any], sample_rows: int = 5, limit: int = 50) -> dict[str, Any]:
    """A join before it is used: the first records of each dataset, the relationships followed, the joined records
    (a table visual), how many rows the join has and how many keys found nothing on the other side."""
    plans: list[Plan] = []
    sql, params, columns, _ignored = compile_query({**visual, "detail": True, "limit": limit}, plan_out=plans)
    plan = plans[0]
    con = importer.connect()
    try:
        rows = _execute(con, sql, params)
        source = f"FROM read_parquet({importer.quote_path(importer.file_path(plan.base['file']))}) AS t0 " + " ".join(plan.joins)
        where = plan.where
        checks = [f"COUNT(*) FILTER (WHERE {s['fromAlias']}.{ident(s['fromColumn'])} IS NOT NULL AND {s['toAlias']}.{ident(s['toColumn'])} IS NULL)"
                  for s in plan.steps]
        counted = _execute(con, f"SELECT COUNT(*){''.join(', ' + c for c in checks)} {source}" + (f" WHERE {where}" if where else ""),
                           params if where else [])[0]
    finally:
        con.close()
    used = list(plan.alias)
    warnings = join_warnings(plan, {"values": [{"agg": "sum"}]}) if plan.fans_out() else []
    for step, missing in zip(plan.steps, counted[1:]):
        if missing:
            warnings.append(f"{missing:,} joined rows have a {step['fromColumn']} that is not found in {step['toName']}.{step['toColumn']}: "
                            f"their {step['toName']} columns are blank")
    return {
        "sourceRows": [{"dataset": item_id, "name": plan.datasets[item_id]["name"], **sample(plan.datasets[item_id], sample_rows),
                     "totalRows": int(plan.datasets[item_id].get("rowCount") or 0)} for item_id in used],
        "path": [public_step(step) for step in plan.steps],
        "columns": columns, "rows": [[json_value(value) for value in row] for row in rows[:limit]],
        "rowCount": int(counted[0]), "truncated": len(rows) > limit, "warnings": warnings,
    }


_POOL: list[tuple[tuple[str, int], Any]] = []
_POOL_LOCK = threading.Lock()


def _borrow() -> Any:
    """A DuckDB connection: a kept one when there is one (opening one costs tens of ms), else a new one."""
    key = (settings.memory_limit(), settings.threads())
    stale = []
    found = None
    with _POOL_LOCK:
        while _POOL and found is None:
            kept_key, connection = _POOL.pop()
            if kept_key == key:
                found = connection
            else:
                stale.append(connection)             # the memory or thread setting changed
    for connection in stale:
        connection.close()
    return found if found is not None else importer.connect()


def _give_back(connection: Any, healthy: bool) -> None:
    """Keep a connection for the next request (up to ANALYTICS_QUERIES_AT_ONCE idle ones), or close it. A connection
    whose query was stopped or failed in an unexpected way is closed, never handed to another request."""
    if healthy:
        with _POOL_LOCK:
            if len(_POOL) < settings.queries_at_once():
                _POOL.append(((settings.memory_limit(), settings.threads()), connection))
                return
    connection.close()


def close_pool() -> None:
    with _POOL_LOCK:
        kept = [connection for _, connection in _POOL]
        _POOL.clear()
    for connection in kept:
        connection.close()


def run(visuals: list[dict[str, Any]], dashboard_filters: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Answer several visuals with one DuckDB connection (a dashboard asks for all its visuals at once).
    A visual that fails gets {"error": "…"}; the others still get their rows."""
    results = []
    opened: list[Any] = []
    healthy = [True]

    def con() -> Any:               # taken at the first visual the cache cannot answer
        if not opened:
            opened.append(_borrow())
        return opened[0]
    try:
        for visual in visuals:
            started = time.monotonic()
            own = [item for item in dashboard_filters or [] if item.get("fromTile") != visual.get("tileId")]
            plans: list[Plan] = []
            try:
                sql, params, columns, ignored = compile_query(visual, own, plan_out=plans)
                rows, cached = _cached_execute(con, sql, params)
            except AmbiguousPath as exc:
                results.append({"error": str(exc), "ambiguous": {"dataset": exc.dataset, "options": exc.options}})
                continue
            except QueryError as exc:
                results.append({"error": str(exc)})
                continue
            except QueryTimeout as exc:
                healthy[0] = False                   # interrupted: not handed to another request
                results.append({"error": str(exc)})
                continue
            except Exception as exc:  # noqa: BLE001
                healthy[0] = False
                message = str(exc).split("\n")[0][:300]
                results.append({"error": f"The query could not run: {message}"})
                continue
            joined = {"path": [public_step(step) for step in plans[0].steps], "warnings": join_warnings(plans[0], visual)}
            if visual.get("ml"):
                results.append({**_analyse(visual["ml"], columns, rows, ignored, started), **joined})
                continue
            limit = row_limit(visual)
            results.append({"columns": columns, "rows": [[json_value(value) for value in row] for row in rows[:limit]],
                            "rowCount": min(len(rows), limit), "truncated": len(rows) > limit,
                            "ignoredFilters": ignored, "durationMs": int((time.monotonic() - started) * 1000),
                            **({"cached": True} if cached else {}), **joined})
    finally:
        for connection in opened:
            _give_back(connection, healthy[0])
    return results


def sample(dataset: dict[str, Any], limit: int = 50) -> dict[str, Any]:
    """The first records of an imported dataset."""
    path = importer.file_path(dataset.get("file", ""))
    if path is None or not path.exists():
        return {"columns": [], "rows": [], "rowCount": 0}
    con = importer.connect()
    try:
        cursor = con.execute(f"SELECT * FROM read_parquet({importer.quote_path(path)}) LIMIT {int(limit)}")
        names = [item[0] for item in cursor.description]
        rows = [[json_value(value) for value in row] for row in cursor.fetchall()]
    finally:
        con.close()
    return {"columns": names, "rows": rows, "rowCount": len(rows)}
