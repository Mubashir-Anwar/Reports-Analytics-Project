"""Import a dataset: run its query on the data adapter and write the records into a Parquet file.

The records are read in batches from a database cursor and written line by line to a temporary NDJSON file, which
DuckDB then turns into a compressed Parquet file (types are detected from all the records). Memory stays small
whatever the size; the file is usually 5-20 times smaller than the data in the source database.

Nested MongoDB documents become dotted columns ("customer.city"); lists are kept as JSON text; ObjectId, Decimal128
and dates become text, numbers and timestamps. A new file gets a new name, so a dashboard reading the old file is
never disturbed; the old file is removed afterwards.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Iterator

from backend.app.analytics import settings
from backend.app.definitions import _dynamic_report

FILE_PATTERN = re.compile(r"^(ds_[a-f0-9]{12})-[0-9a-f]{8}\.parquet$")
MAX_COLUMNS = 400
MAX_DEPTH = 3
NUMBER_TYPES = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT",
                "UHUGEINT", "FLOAT", "DOUBLE", "DECIMAL", "REAL")


def definition_of(dataset: dict[str, Any], parameters: list[dict[str, Any]] | None = None) -> Any:
    """The dataset's source as a runnable (in-memory) report definition, so every designer query language works."""
    return _dynamic_report({
        "id": dataset.get("id") or "dataset_test", "title": dataset.get("name") or "Dataset",
        "connectionId": dataset["connectionId"], "queryLanguage": dataset["queryLanguage"],
        "querySource": dataset["querySource"], "collection": dataset.get("collection") or "",
        "columns": ["_all"], "parameters": parameters or [], "folder": "General",
    })


# ---- incremental refresh: years of data, only the new records read again
INCREMENTAL_TYPES = ("date", "string", "integer")


def clean_incremental(raw: Any, query: str) -> dict[str, str] | None:
    """{"column", "parameter", "type", "start", "key"} or None (off). Raises ValueError.

    The query filters on the parameter itself (e.g. WHERE updated_at >= $P{since}), so this works for every query
    language. The first refresh (and a full one) uses "start"; later ones the largest value of "column" already
    in the dataset. With "key", records read again replace the ones with the same key (use >= then: nothing is lost
    on the edge); without it the new records are added."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise ValueError("incremental must be an object")
    column = str(raw.get("column") or "").strip()
    parameter = str(raw.get("parameter") or "since").strip()
    kind = str(raw.get("type") or "date").strip().lower()
    start = str(raw.get("start") or "").strip()
    key = str(raw.get("key") or "").strip()
    if not column or len(column) > 120:
        raise ValueError("Incremental refresh: name the column that grows (a date, time or number such as updatedAt)")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,59}", parameter):
        raise ValueError("Incremental refresh: the parameter name may use letters, digits and _")
    if kind not in INCREMENTAL_TYPES:
        raise ValueError("Incremental refresh: the type must be date, string or integer")
    if not start:
        raise ValueError("Incremental refresh: give the start value for the first (full) refresh, e.g. 2015-01-01")
    _typed(start, kind)
    if f"$P{{{parameter}}}" not in (query or ""):
        raise ValueError(f"Incremental refresh: use $P{{{parameter}}} in the query's filter, e.g. WHERE {column} >= $P{{{parameter}}}")
    if len(key) > 120:
        raise ValueError("Incremental refresh: the key column name is too long")
    return {"column": column, "parameter": parameter, "type": kind, "start": start, "key": key}


def _typed(value: Any, kind: str) -> Any:
    if kind == "integer":
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValueError(f"Incremental refresh: {value!r} is not a whole number") from None
    if kind == "date":
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            raise ValueError(f"Incremental refresh: {value!r} is not a date (YYYY-MM-DD)") from None
    return value.isoformat(sep=" ") if isinstance(value, datetime) else str(value)


def _quote_name(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def watermark(path: Path, column: str) -> Any:
    """The largest value of `column` in the dataset's file (None when the column is not there or empty)."""
    con = connect()
    try:
        names = {str(row[0]) for row in con.execute(f"DESCRIBE SELECT * FROM read_parquet({quote_path(path)})").fetchall()}
        if column not in names:
            return None
        return con.execute(f"SELECT max({_quote_name(column)}) FROM read_parquet({quote_path(path)})").fetchone()[0]
    finally:
        con.close()


def merge_files(old: Path, new: Path, target: Path, key: str) -> int:
    """old + new into target (Parquet). With a key, a record of `new` replaces the record of `old` with that key."""
    con = connect()
    part = target.with_suffix(".parquet.part")
    try:
        old_rows = f"SELECT * FROM read_parquet({quote_path(old)})"
        if key:
            old_rows += (f" WHERE {_quote_name(key)} IS NULL OR {_quote_name(key)} NOT IN "
                         f"(SELECT {_quote_name(key)} FROM read_parquet({quote_path(new)}) WHERE {_quote_name(key)} IS NOT NULL)")
        con.execute(f"COPY ({old_rows} UNION ALL BY NAME SELECT * FROM read_parquet({quote_path(new)})) "
                    f"TO {quote_path(part)} (FORMAT parquet, COMPRESSION zstd)")
        count = con.execute(f"SELECT count(*) FROM read_parquet({quote_path(part)})").fetchone()[0]
    finally:
        con.close()
    part.replace(target)
    return int(count)


def plain(value: Any) -> Any:
    """A JSON-friendly value (ObjectId → text, Decimal128 → number, bytes → base64)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "to_decimal"):                    # bson Decimal128
        return float(value.to_decimal())
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, (list, tuple)):
        return json.dumps([plain(item) for item in value], ensure_ascii=False, default=str)
    return str(value)


def flatten(row: dict[str, Any], prefix: str = "", depth: int = 0, out: dict[str, Any] | None = None) -> dict[str, Any]:
    out = {} if out is None else out
    for key, value in row.items():
        name = f"{prefix}{key}"[:120]
        if isinstance(value, dict) and depth < MAX_DEPTH:
            flatten(value, f"{name}.", depth + 1, out)
        elif isinstance(value, dict):
            out[name] = json.dumps(value, ensure_ascii=False, default=str)
        else:
            out[name] = plain(value)
    return out


def kind_of(duck_type: str) -> str:
    upper = duck_type.upper()
    if upper.startswith(NUMBER_TYPES):
        return "number"
    if upper.startswith(("DATE", "TIMESTAMP", "TIME")):
        return "date"
    if upper == "BOOLEAN":
        return "bool"
    return "text"


def connect() -> Any:
    import duckdb  # noqa: PLC0415 - only the analytics area needs it
    return duckdb.connect(":memory:", config={"memory_limit": settings.memory_limit(), "threads": settings.threads()})


def quote_path(path: Path) -> str:
    return "'" + str(path).replace("\\", "/").replace("'", "''") + "'"


def no_data(dataset: dict[str, Any]) -> str:
    """Why a dataset's records cannot be read here. A dataset that was imported (it names its file) but whose file is
    not in this server's folder is the sign of several servers that do not share REPORTING_ANALYTICS_DIR."""
    name = dataset.get("name") or dataset.get("id") or "?"
    if dataset.get("file"):
        return (f"The data file of the dataset '{name}' is not on this server. With several servers, "
                "REPORTING_ANALYTICS_DIR must be one folder they all share; refresh the dataset to make the file again")
    return f"The dataset '{name}' has no data yet: refresh it first"


def write_parquet(rows: Iterable[dict[str, Any]], target: Path, limit: int) -> int:
    """Write the records to `target` (Parquet). Returns how many; 0 records = no file."""
    temp = target.with_suffix(".ndjson.part")
    count = 0
    names: set[str] = set()
    try:
        with temp.open("w", encoding="utf-8") as handle:
            for row in rows:
                count += 1
                if count > limit:
                    raise ValueError(f"The dataset has more than {limit:,} records (ANALYTICS_IMPORT_MAX_ROWS); "
                                     "filter or summarise it in the query")
                flat = flatten(row if isinstance(row, dict) else {"value": row})
                names.update(flat)
                if len(names) > MAX_COLUMNS:
                    raise ValueError(f"The records have more than {MAX_COLUMNS} different fields; choose fields with $project")
                handle.write(json.dumps(flat, ensure_ascii=False, default=str))
                handle.write("\n")
        if count == 0:
            return 0
        con = connect()
        try:
            part = target.with_suffix(".parquet.part")
            con.execute(f"COPY (SELECT * FROM read_json({quote_path(temp)}, format='newline_delimited', union_by_name=true, "
                        f"sample_size=-1, maximum_object_size=67108864)) TO {quote_path(part)} (FORMAT parquet, COMPRESSION zstd)")
        finally:
            con.close()
        part.replace(target)
        return count
    finally:
        temp.unlink(missing_ok=True)
        target.with_suffix(".parquet.part").unlink(missing_ok=True)


def describe(path: Path) -> list[dict[str, Any]]:
    con = connect()
    try:
        found = con.execute(f"DESCRIBE SELECT * FROM read_parquet({quote_path(path)})").fetchall()
    finally:
        con.close()
    return [{"name": str(name), "type": str(kind)} for name, kind, *_ in found]


def merge_columns(found: list[dict[str, Any]], known: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The new file's columns with the model settings people made before (label, role, aggregation, format, hidden)."""
    before = {item["name"]: item for item in known or []}
    out = []
    for column in found:
        kind = kind_of(column["type"])
        old = before.get(column["name"], {})
        guessed_role = "measure" if kind == "number" and not re.search(r"(^|[._ ])(id|code|year|no|number)$", column["name"], re.I) else "dimension"
        out.append({"name": column["name"], "type": column["type"], "kind": kind,
                    "label": old.get("label") or column["name"], "role": old.get("role") or guessed_role,
                    "agg": old.get("agg") or ("sum" if kind == "number" else "count"),
                    "format": old.get("format", ""), "hidden": bool(old.get("hidden", False))})
    return out


def file_path(name: str) -> Path | None:
    return settings.directory() / name if name and FILE_PATTERN.fullmatch(name) else None


def run_import(ctx: SimpleNamespace, dataset: dict[str, Any], full: bool = False) -> dict[str, Any]:
    """Import now (in the calling thread). Returns {"file", "rowCount", "sizeBytes", "columns", "durationMs"}
    (and "incremental" when only the new records were read)."""
    if dataset.get("sourceKind") == "pipeline":         # ETL / ELT steps over other datasets: run them again
        from backend.app.analytics import pipeline, store  # noqa: PLC0415
        return pipeline.run_import(dataset, store.dataset)
    if dataset.get("sourceKind") == "python":           # a Python script over other datasets: run it again
        from backend.app.analytics import pyscript, store  # noqa: PLC0415
        return pyscript.run_import(dataset, store.dataset)
    started = time.monotonic()
    setting = dataset.get("incremental") if isinstance(dataset.get("incremental"), dict) else None
    if setting:
        return _run_incremental(ctx, dataset, setting, full, started)
    definition = definition_of(dataset)
    name = f"{dataset['id']}-{secrets.token_hex(4)}.parquet"
    target = settings.directory() / name
    rows: Iterator[dict[str, Any]] = ctx.iter_report_rows(definition, {}, definition.connection_id,
                                                          limit=settings.import_max_rows() + 1,
                                                          timeout_ms=settings.import_max_time_ms())
    try:
        count = write_parquet(rows, target, settings.import_max_rows())
    finally:
        close = getattr(rows, "close", None)
        if close:
            close()
    columns = merge_columns(describe(target), dataset.get("columns") or []) if count else []
    return {"file": name if count else "", "rowCount": count, "sizeBytes": target.stat().st_size if count else 0,
            "columns": columns, "durationMs": int((time.monotonic() - started) * 1000)}


def _run_incremental(ctx: SimpleNamespace, dataset: dict[str, Any], setting: dict[str, str], full: bool,
                     started: float) -> dict[str, Any]:
    old = file_path(dataset.get("file") or "")
    since: Any = None
    if not full and old is not None and old.is_file():
        since = watermark(old, setting["column"])
    first = since is None
    value = _typed(setting["start"] if first else since, setting["type"])
    kind = {"integer": "integer", "date": "date"}.get(setting["type"], "string")
    definition = definition_of(dataset, [{"name": setting["parameter"], "type": kind, "required": True, "maxLength": 2000}])
    limit = settings.import_max_rows()
    rows: Iterator[dict[str, Any]] = ctx.iter_report_rows(definition, {setting["parameter"]: value}, definition.connection_id,
                                                          limit=limit + 1, timeout_ms=settings.import_max_time_ms())
    name = f"{dataset['id']}-{secrets.token_hex(4)}.parquet"
    target = settings.directory() / name
    fresh = target.with_name(f"{target.stem}-new.parquet") if not first else target
    try:
        added = write_parquet(rows, fresh, limit)
    finally:
        close = getattr(rows, "close", None)
        if close:
            close()
    if first:
        count = added
    elif added == 0:                                   # nothing new: keep the file as it is
        columns = merge_columns(describe(old), dataset.get("columns") or [])
        return {"file": dataset["file"], "rowCount": int(dataset.get("rowCount") or 0), "sizeBytes": old.stat().st_size,
                "columns": columns, "durationMs": int((time.monotonic() - started) * 1000),
                "incremental": {"added": 0, "since": str(value)}}
    else:
        try:
            count = merge_files(old, fresh, target, setting.get("key") or "")
        finally:
            fresh.unlink(missing_ok=True)
        if count > limit:
            target.unlink(missing_ok=True)
            raise ValueError(f"The dataset would have more than {limit:,} records (ANALYTICS_IMPORT_MAX_ROWS)")
    columns = merge_columns(describe(target), dataset.get("columns") or []) if count else []
    out = {"file": name if count else "", "rowCount": count, "sizeBytes": target.stat().st_size if count else 0,
           "columns": columns, "durationMs": int((time.monotonic() - started) * 1000)}
    if not first:
        out["incremental"] = {"added": added, "since": str(value)}
    return out


def preview(ctx: SimpleNamespace, source: dict[str, Any], limit: int = 20) -> dict[str, Any]:
    """The first records of a source (no file): to test the query while making a dataset. An incremental source is
    tested with its start value."""
    setting = clean_incremental(source.get("incremental"), str(source.get("querySource") or "")) if source.get("incremental") else None
    values: dict[str, Any] = {}
    parameters = None
    if setting:
        kind = {"integer": "integer", "date": "date"}.get(setting["type"], "string")
        parameters = [{"name": setting["parameter"], "type": kind, "required": True, "maxLength": 2000}]
        values = {setting["parameter"]: _typed(setting["start"], setting["type"])}
    definition = definition_of(source, parameters)
    rows = ctx.iter_report_rows(definition, values, definition.connection_id, limit=10_000_000, timeout_ms=ctx.settings.max_time_ms)
    found = []
    try:
        for row in rows:
            found.append(flatten(row if isinstance(row, dict) else {"value": row}))
            if len(found) >= limit:
                break
    finally:
        close = getattr(rows, "close", None)
        if close:
            close()
    columns: list[str] = []
    for row in found:
        columns.extend(name for name in row if name not in columns)
    return {"columns": columns, "rows": [[row.get(name) for name in columns] for row in found], "rowCount": len(found)}


def remove_old_files(dataset_id: str, keep: str) -> None:
    for path in settings.directory().glob(f"{dataset_id}-*.parquet"):
        if path.name != keep:
            try:
                path.unlink()
            except OSError:                              # still open somewhere (Windows): removed next time
                pass
