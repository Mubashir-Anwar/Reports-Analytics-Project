"""Safe upgrades of the system database: a backup before every upgrade, a log of every step, restore and status.

    python -m backend.app.db.recovery status              what version the database is at, steps still to run, last log
    python -m backend.app.db.recovery backup              a backup now (service may keep running; stop it for a clean copy)
    python -m backend.app.db.recovery list                the backups in the backup folder
    python -m backend.app.db.recovery verify FILE         read a backup through and check its row counts
    python -m backend.app.db.recovery restore FILE --yes  put a backup back (STOP the service first)

When the service starts with a new version, or a schema step is still to run, it first writes a backup of the system
database to <data dir>/backups/upgrade-<time>-v<version>.zip (REPORTING_BACKUP_DIR to choose another folder,
REPORTING_UPGRADE_BACKUP=off to skip it, the last REPORTING_UPGRADE_BACKUPS_KEEP=5 upgrade backups are kept). A fresh,
empty database gets none. The upgrade then runs; every step is written to the upgrade log (rs_upgrade_log, or
records/upgrade-log.json on files). A failed or cut-off upgrade continues at the next start: every step can run again.

A backup is one .zip: manifest.json (service version, database type, schema versions, row counts) and one JSON-lines
file per table (SQL), collection (MongoDB) or the data folder's files (files storage; logs/ and backups/ are left out).
Restore puts back exactly what was in the backup: rows of each table are replaced, tables made by a later step are
removed, so the database is again at the backup's schema version; then start the version that made the backup, or the
new version to upgrade again. Before a restore the current state is saved as before-restore-<time>.zip.
Backups hold everything the service stores (secrets stay encrypted with REPORTING_SECRETS_KEY): keep them private."""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import sys
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from backend.app.constants import SERVICE_VERSION
from backend.app.db import model
from backend.app.logs import LOG

FORMAT = 1
BATCH = 500
SKIP_DIRS = ("logs", "backups")
LOG_KEEP = 500
OWNED_PREFIX = "rs_"
SQL_EXTRA_TABLES = {"reporting_documents", "reporting_lines"}       # REPORTING_STORAGE=postgresql documents
IDENTITY_COLUMNS = {"rs_lines": "id", "reporting_lines": "id"}
RECORD_COLLECTIONS = {"runs", "audit_events", "request_log", "api_calls"}


class RecoveryError(RuntimeError):
    """Told to the person running the command, as it is."""


# ------------------------------------------------------------------ where
def _settings() -> tuple[str, str]:
    from backend.app.storage.store import storage_settings  # noqa: PLC0415
    return storage_settings()


def family(backend: str) -> str:
    return "sql" if backend in ("sql", "postgresql") else backend


def backup_dir() -> Path:
    from backend.app.storage.files import data_directory  # noqa: PLC0415
    configured = os.getenv("REPORTING_BACKUP_DIR", "").strip()
    return Path(configured).expanduser().resolve() if configured else data_directory() / "backups"


def _private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(path, 0o700)
    return path


def targets(backend: str) -> dict[str, int]:
    """The schema version each component reaches with this code."""
    from backend.app.db import sql  # noqa: PLC0415
    found = {"records": sql.MIGRATIONS[-1][0] if family(backend) == "sql" else model.SCHEMA_VERSION}
    if backend != "files":
        found["entities"] = sql.ENTITY_MIGRATIONS[-1][0]
    if backend == "sql":
        from backend.app.storage.sql_store import MIGRATIONS as DOCUMENT_STEPS  # noqa: PLC0415
        found["documents"] = DOCUMENT_STEPS[-1][0]
    elif backend == "mongodb":
        found["documents"] = 1
    return found


def step_titles(backend: str) -> dict[str, dict[int, str]]:
    from backend.app.db import sql  # noqa: PLC0415
    if family(backend) != "sql":
        return {}
    titles = {"records": dict((v, t) for v, t, _ in sql.MIGRATIONS), "entities": dict((v, t) for v, t, _ in sql.ENTITY_MIGRATIONS)}
    if backend == "sql":
        from backend.app.storage.sql_store import MIGRATIONS as DOCUMENT_STEPS  # noqa: PLC0415
        titles["documents"] = dict((v, t) for v, t, _ in DOCUMENT_STEPS)
    return titles


# ------------------------------------------------------------------ reading the current state (without upgrading)
def _sql_engine(url: str) -> Any:
    from backend.app.db.sql import engine_for  # noqa: PLC0415
    return engine_for(url)


def owned_names() -> set[str]:
    """The tables / collections of the service that have no rs_ in front (the schema v2 names). Only these and rs_*
    are backed up, restored or removed, so other tables in the same database are never touched."""
    from backend.app.db import entities  # noqa: PLC0415
    return {entity.table for entity in entities.ENTITIES} | RECORD_COLLECTIONS | SQL_EXTRA_TABLES


def _owned(name: str) -> bool:
    return name.startswith(OWNED_PREFIX) or name in owned_names()


def _sql_tables(engine: Any) -> list[str]:
    import sqlalchemy as sa  # noqa: PLC0415
    return sorted(name for name in sa.inspect(engine).get_table_names() if _owned(name))


def _mongo_db(url: str) -> Any:
    from backend.app.db.mongo import database_for  # noqa: PLC0415
    return database_for(url)


def _mongo_collections(db: Any) -> list[str]:
    return sorted(name for name in db.list_collection_names() if _owned(name))


def _files_root() -> Path:
    from backend.app.storage.files import data_directory  # noqa: PLC0415
    return data_directory()


def _data_files(root: Path, skip: Path | None = None) -> Iterator[Path]:
    if not root.is_dir():
        return
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if relative.parts[0] in SKIP_DIRS or not path.is_file():
            continue
        if skip is not None and (path == skip or skip in path.parents):
            continue
        yield path


def versions(backend: str, url: str) -> dict[str, int]:
    """The schema version stored for each component (empty: nothing there yet)."""
    if family(backend) == "sql":
        import sqlalchemy as sa  # noqa: PLC0415

        from backend.app.db.sql import schema_version  # noqa: PLC0415
        engine = _sql_engine(url)
        if "rs_schema_version" not in sa.inspect(engine).get_table_names():
            return {}
        with engine.connect() as connection:
            return {row[0]: int(row[1]) for row in connection.execute(sa.select(schema_version.c.component, schema_version.c.version))}
    if backend == "mongodb":
        return {doc["_id"]: int(doc.get("version", 0)) for doc in _mongo_db(url)["rs_schema_version"].find()}
    path = _files_root() / "records" / "schema-version.json"
    try:
        return {"records": int(json.loads(path.read_text(encoding="utf-8"))["version"])}
    except (OSError, ValueError, KeyError):
        return {}


def is_empty(backend: str, url: str) -> bool:
    """Nothing stored yet: a first start, which needs no backup."""
    if family(backend) == "sql":
        return not _sql_tables(_sql_engine(url))
    if backend == "mongodb":
        return not _mongo_collections(_mongo_db(url))
    return next(_data_files(_files_root(), backup_dir()), None) is None


def pending(backend: str, url: str) -> list[tuple[str, int, str]]:
    """(component, step, title) of the schema steps this code still has to run."""
    stored, titles, found = versions(backend, url), step_titles(backend), []
    for component, target in targets(backend).items():
        for step in range(stored.get(component, 0) + 1, target + 1):
            found.append((component, step, titles.get(component, {}).get(step, f"schema version {step}")))
    return found


# ------------------------------------------------------------------ the upgrade log
class UpgradeLog:
    """rs_upgrade_log (SQL), the rs_upgrade_log collection (MongoDB) or records/upgrade-log.json (files)."""

    def __init__(self, backend: str, url: str):
        self.backend, self.url = backend, url

    def _file(self) -> Path:
        return _files_root() / "records" / "upgrade-log.json"

    def _read_file(self) -> list[dict[str, Any]]:
        try:
            rows = json.loads(self._file().read_text(encoding="utf-8"))
            return rows if isinstance(rows, list) else []
        except (OSError, ValueError):
            return []

    def _write_file(self, rows: list[dict[str, Any]]) -> None:
        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".writing")
        temporary.write_text(json.dumps(rows[-LOG_KEEP:], indent=1), encoding="utf-8")
        os.replace(temporary, path)

    def add(self, component: str, step: int, title: str, status: str, *, error: str = "", backup: str = "") -> str:
        if family(self.backend) == "sql":
            from backend.app.db import sql  # noqa: PLC0415
            engine = _sql_engine(self.url)
            sql.metadata.create_all(engine, tables=[sql.schema_version, sql.upgrade_log], checkfirst=True)
            return sql.log_step(engine, component, step, title, status, error=error, backup=backup)
        import uuid  # noqa: PLC0415
        now = model.now()
        row = {"id": uuid.uuid4().hex, "startedAt": now, "finishedAt": None if status == "running" else now,
               "serviceVersion": SERVICE_VERSION, "component": component, "step": step, "title": title[:300],
               "status": status, "error": error[:4000] or None, "backup": backup or None}
        if self.backend == "mongodb":
            row_id = row.pop("id")
            _mongo_db(self.url)["rs_upgrade_log"].insert_one({"_id": row_id, **row})
            return row_id
        self._write_file([*self._read_file(), {**row, "startedAt": model.iso(now), "finishedAt": row["finishedAt"] and model.iso(now)}])
        return row["id"]

    def finish(self, row_id: str, status: str, error: str = "") -> None:
        if not row_id:
            return
        if family(self.backend) == "sql":
            from backend.app.db import sql  # noqa: PLC0415
            sql.log_step(_sql_engine(self.url), "", 0, "", status, row_id=row_id, error=error)
            return
        values = {"status": status, "finishedAt": model.now(), **({"error": error[:4000]} if error else {})}
        if self.backend == "mongodb":
            _mongo_db(self.url)["rs_upgrade_log"].update_one({"_id": row_id}, {"$set": values})
            return
        rows = self._read_file()
        for row in rows:
            if row.get("id") == row_id:
                row.update({**values, "finishedAt": model.iso(values["finishedAt"])})
        self._write_file(rows)

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        """Newest first, camelCase, times as ISO text."""
        if family(self.backend) == "sql":
            import sqlalchemy as sa  # noqa: PLC0415

            from backend.app.db import sql  # noqa: PLC0415
            engine = _sql_engine(self.url)
            if "rs_upgrade_log" not in sa.inspect(engine).get_table_names():
                return []
            table = sql.upgrade_log
            with engine.connect() as connection:
                rows = connection.execute(sa.select(table).order_by(table.c.started_at.desc(), table.c.id).limit(limit)).fetchall()
            return [{"id": r.id, "startedAt": model.iso(r.started_at), "finishedAt": r.finished_at and model.iso(r.finished_at),
                     "serviceVersion": r.service_version, "component": r.component, "step": r.step, "title": r.title,
                     "status": r.status, "error": r.error, "backup": r.backup} for r in rows]
        if self.backend == "mongodb":
            found = _mongo_db(self.url)["rs_upgrade_log"].find().sort([("startedAt", -1), ("_id", 1)]).limit(limit)
            return [{**{k: v for k, v in doc.items() if k != "_id"}, "id": doc["_id"],
                     "startedAt": model.iso(doc["startedAt"]),
                     "finishedAt": doc.get("finishedAt") and model.iso(doc["finishedAt"])} for doc in found]
        return list(reversed(self._read_file()))[:limit]

    def last_service_version(self) -> str:
        """The version whose upgrade last finished ('' when none did)."""
        for row in self.recent(LOG_KEEP):
            if row["component"] == "service" and row["status"] == "done":
                return str(row["title"])
        return ""


# ------------------------------------------------------------------ value <-> JSON (SQL rows)
def _encode(value: Any) -> Any:
    if isinstance(value, datetime):
        return {"$d": value.isoformat()}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$b": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, Decimal):
        return {"$n": str(value)}
    return value


def _decode(value: Any) -> Any:
    if isinstance(value, dict) and len(value) == 1:
        if "$d" in value:
            return datetime.fromisoformat(value["$d"])
        if "$b" in value:
            return base64.b64decode(value["$b"])
        if "$n" in value:
            return Decimal(value["$n"])
    return value


def _line(row: dict[str, Any]) -> bytes:
    return (json.dumps({key: _encode(value) for key, value in row.items()}, ensure_ascii=False, default=str) + "\n").encode("utf-8")


# ------------------------------------------------------------------ backup
def _code_tables() -> dict[str, Any]:
    """The SQL tables this code knows (their column types read and write values the same on every database)."""
    import backend.app.storage.sql_store  # noqa: F401, PLC0415 - registers rs_documents / rs_lines
    from backend.app.db import entities, sql  # noqa: PLC0415
    for entity in entities.ENTITIES:
        sql.entity_table(entity)
    return dict(sql.metadata.tables)


def _shape(engine: Any, name: str, code: dict[str, Any]) -> Any:
    """The table as it is in the database (its columns), with this code's column types where it knows them."""
    import sqlalchemy as sa  # noqa: PLC0415
    known = code.get(name)
    columns = []
    for info in sa.inspect(engine).get_columns(name):
        column = info["name"]
        if known is not None and column in known.c:
            columns.append(sa.Column(known.c[column].name, known.c[column].type))   # keeps its quoting (Oracle)
        else:
            columns.append(sa.Column(column, info["type"]))
    return sa.Table(name, sa.MetaData(), *columns)


def create_backup(reason: str = "manual", target: Path | None = None) -> Path:
    """Write a backup of the system database; returns the .zip."""
    backend, url = _settings()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    folder = _private_dir(target or backup_dir())
    path = folder / f"{reason}-{stamp}-v{SERVICE_VERSION}.zip"
    number = 1
    while path.exists():
        number += 1
        path = folder / f"{reason}-{stamp}-{number}-v{SERVICE_VERSION}.zip"
    temporary = path.with_suffix(".writing")
    from backend.app.db.urls import redact  # noqa: PLC0415
    manifest: dict[str, Any] = {"format": FORMAT, "createdAt": model.iso(model.now()), "serviceVersion": SERVICE_VERSION,
                                "reason": reason, "storage": backend, "family": family(backend),
                                "location": redact(url) if url else str(_files_root()), "versions": versions(backend, url),
                                "items": {}}
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            if family(backend) == "sql":
                import sqlalchemy as sa  # noqa: PLC0415
                engine = _sql_engine(url)
                manifest["dialect"] = engine.dialect.name
                code = _code_tables()
                with engine.connect() as connection:
                    for name in _sql_tables(engine):
                        table = _shape(engine, name, code)
                        order = [column for column in table.primary_key.columns] or list(table.columns)[:1]
                        count = 0
                        with archive.open(f"tables/{name}.jsonl", "w", force_zip64=True) as out:
                            result = connection.execution_options(stream_results=True, yield_per=BATCH).execute(
                                sa.select(table).order_by(*order))
                            for row in result:
                                out.write(_line(dict(row._mapping)))
                                count += 1
                        manifest["items"][name] = count
            elif backend == "mongodb":
                from bson import json_util  # noqa: PLC0415
                db = _mongo_db(url)
                for name in _mongo_collections(db):
                    count = 0
                    with archive.open(f"collections/{name}.jsonl", "w", force_zip64=True) as out:
                        for doc in db[name].find().sort("_id", 1).batch_size(BATCH):
                            out.write((json_util.dumps(doc, json_options=json_util.CANONICAL_JSON_OPTIONS) + "\n").encode("utf-8"))
                            count += 1
                    manifest["items"][name] = count
            else:
                root = _files_root()
                for file in _data_files(root, folder):
                    archive.write(file, f"files/{file.relative_to(root).as_posix()}")
                    manifest["items"][file.relative_to(root).as_posix()] = file.stat().st_size
            archive.writestr("manifest.json", json.dumps(manifest, indent=1))
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    if os.name != "nt":
        os.chmod(path, 0o600)
    LOG.info("Backup of the system database written: %s (%d %s)", path, len(manifest["items"]),
             "files" if backend == "files" else "tables" if family(backend) == "sql" else "collections")
    return path


def list_backups() -> list[dict[str, Any]]:
    folder = backup_dir()
    found = []
    for path in sorted(folder.glob("*.zip"), reverse=True) if folder.is_dir() else []:
        try:
            manifest = read_manifest(path)
        except RecoveryError:
            manifest = {}
        found.append({"path": path, "bytes": path.stat().st_size, "createdAt": manifest.get("createdAt", ""),
                      "serviceVersion": manifest.get("serviceVersion", "?"), "storage": manifest.get("storage", "?"),
                      "versions": manifest.get("versions", {}), "reason": manifest.get("reason", "")})
    return found


def prune(keep: int) -> None:
    """Only the newest `keep` automatic upgrade backups stay (backups made by hand are never removed)."""
    upgrades = sorted(backup_dir().glob("upgrade-*.zip"), reverse=True)
    for old in upgrades[max(1, keep):]:
        old.unlink(missing_ok=True)
        LOG.info("Older upgrade backup removed: %s", old.name)


def read_manifest(path: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise RecoveryError(f"{path} is not a backup of this service ({type(exc).__name__})") from None
    if manifest.get("format") != FORMAT:
        raise RecoveryError(f"{path}: backup format {manifest.get('format')!r} is not known to this version")
    return manifest


def verify(path: Path) -> dict[str, Any]:
    """Read every line of the backup; the counts must match the manifest."""
    manifest = read_manifest(path)
    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        if bad:
            raise RecoveryError(f"{path}: {bad} is damaged")
        if manifest["family"] in ("sql", "mongodb"):
            folder = "tables" if manifest["family"] == "sql" else "collections"
            for name, expected in manifest["items"].items():
                with archive.open(f"{folder}/{name}.jsonl") as lines:
                    count = sum(1 for _ in lines)
                if count != expected:
                    raise RecoveryError(f"{path}: {name} has {count} rows, the manifest says {expected}")
        else:
            for name, size in manifest["items"].items():
                if archive.getinfo(f"files/{name}").file_size != size:
                    raise RecoveryError(f"{path}: {name} is not the size the manifest says")
    return manifest


# ------------------------------------------------------------------ restore
def _forget_open_connections() -> None:
    from backend.app import db as db_package  # noqa: PLC0415
    from backend.app.db import entities, sql  # noqa: PLC0415
    from backend.app.storage import store  # noqa: PLC0415
    store._STORES.clear()
    db_package.reset_cache()
    entities.reset_cache()
    for engine in sql._ENGINES.values():
        engine.dispose()


def _restore_sql(archive: zipfile.ZipFile, manifest: dict[str, Any], url: str) -> None:
    import sqlalchemy as sa  # noqa: PLC0415
    engine = _sql_engine(url)
    if manifest.get("dialect") and manifest["dialect"] != engine.dialect.name:
        raise RecoveryError(f"This backup is of a {manifest['dialect']} database; the service now uses {engine.dialect.name}. "
                            "Restore it into the same kind of database (Admin → System database copies between kinds).")
    code = _code_tables()
    wanted = set(manifest["items"])
    for name in _sql_tables(engine):
        if name not in wanted:                                   # made by a step after the backup
            sa.Table(name, sa.MetaData()).drop(engine)
            LOG.info("Restore: removed %s (made after the backup)", name)
    existing = set(_sql_tables(engine))
    missing = [name for name in wanted if name not in existing]
    unknown = [name for name in missing if name not in code]
    if unknown:
        raise RecoveryError(f"These tables are in the backup but neither in the database nor known to this version: {', '.join(unknown)}")
    if missing:
        code_metadata = next(iter(code.values())).metadata
        code_metadata.create_all(engine, tables=[code[name] for name in missing], checkfirst=True)
    preparer = engine.dialect.identifier_preparer
    shapes = {name: _shape(engine, name, code) for name in sorted(wanted)}      # read before the rows are locked
    with engine.begin() as connection:                  # every row in one transaction: all of the backup or nothing
        for name, table in shapes.items():
            columns = set(table.c.keys())
            connection.execute(table.delete())
            identity = IDENTITY_COLUMNS.get(name)
            if identity and engine.dialect.name == "mssql":
                connection.exec_driver_sql(f"SET IDENTITY_INSERT {preparer.quote(name)} ON")
            batch: list[dict[str, Any]] = []
            with archive.open(f"tables/{name}.jsonl") as lines:
                for raw in lines:
                    row = {key: _decode(value) for key, value in json.loads(raw).items() if key in columns}
                    batch.append(row)
                    if len(batch) == BATCH:
                        connection.execute(table.insert(), batch)
                        batch = []
            if batch:
                connection.execute(table.insert(), batch)
            if identity and engine.dialect.name == "mssql":
                connection.exec_driver_sql(f"SET IDENTITY_INSERT {preparer.quote(name)} OFF")
            if identity and engine.dialect.name == "postgresql":
                connection.exec_driver_sql(f"SELECT setval(pg_get_serial_sequence('{name}', '{identity}'), "
                                           f"COALESCE((SELECT MAX({identity}) FROM {preparer.quote(name)}), 0) + 1, false)")
    for name, column in IDENTITY_COLUMNS.items():
        if name in wanted and engine.dialect.name == "oracle":
            with engine.begin() as connection:              # DDL: commits by itself on Oracle
                connection.exec_driver_sql(f"ALTER TABLE {preparer.quote(name)} MODIFY ({column} GENERATED BY DEFAULT AS "
                                           "IDENTITY (START WITH LIMIT VALUE))")


def _restore_mongo(archive: zipfile.ZipFile, manifest: dict[str, Any], url: str) -> None:
    from bson import json_util  # noqa: PLC0415
    db = _mongo_db(url)
    wanted = set(manifest["items"])
    for name in _mongo_collections(db):
        if name not in wanted:
            db.drop_collection(name)
            LOG.info("Restore: removed %s (made after the backup)", name)
    for name in sorted(wanted):
        db.drop_collection(name)
        collection = db.create_collection(name)
        batch: list[dict[str, Any]] = []
        with archive.open(f"collections/{name}.jsonl") as lines:
            for raw in lines:
                batch.append(json_util.loads(raw.decode("utf-8"), json_options=json_util.CANONICAL_JSON_OPTIONS))
                if len(batch) == BATCH:
                    collection.insert_many(batch, ordered=True)
                    batch = []
        if batch:
            collection.insert_many(batch, ordered=True)


def _restore_files(archive: zipfile.ZipFile, manifest: dict[str, Any], keep: Path) -> None:
    root = _files_root()
    names = []
    for name in manifest["items"]:
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts or relative.parts[0] in SKIP_DIRS:
            raise RecoveryError(f"The backup holds a path that is not allowed: {name}")
        names.append(relative)
    for file in list(_data_files(root, keep)):
        file.unlink()
    for folder in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        relative = folder.relative_to(root)
        if relative.parts[0] not in SKIP_DIRS and folder != keep and keep not in folder.parents and not any(folder.iterdir()):
            folder.rmdir()
    for relative in names:
        target = root.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(f"files/{relative.as_posix()}") as source, open(target, "wb") as out:
            shutil.copyfileobj(source, out)


def restore(path: Path, safety_backup: bool = True) -> dict[str, Any]:
    """Put the backup back into the configured system database. The service must be stopped."""
    backend, url = _settings()
    manifest = verify(path)
    if manifest["family"] != family(backend):
        raise RecoveryError(f"This backup is of {manifest['storage']} storage; the service is set to {backend} "
                            "(REPORTING_STORAGE). Set it back to the storage of the backup first.")
    safety = create_backup("before-restore") if safety_backup and not is_empty(backend, url) else None
    _forget_open_connections()
    with zipfile.ZipFile(path) as archive:
        if family(backend) == "sql":
            _restore_sql(archive, manifest, url)
        elif backend == "mongodb":
            _restore_mongo(archive, manifest, url)
        else:
            _restore_files(archive, manifest, backup_dir())
    _forget_open_connections()
    UpgradeLog(backend, url).add("restore", 0, path.name, "done", backup=str(safety or ""))
    LOG.warning("System database restored from %s (made by version %s)%s", path, manifest["serviceVersion"],
                f"; the state before is in {safety}" if safety else "")
    return {"manifest": manifest, "safetyBackup": safety}


# ------------------------------------------------------------------ start-up
def _backup_setting() -> str:
    return os.getenv("REPORTING_UPGRADE_BACKUP", "auto").strip().lower() or "auto"


def prepare_upgrade() -> dict[str, Any]:
    """Before anything touches the database at start-up: is this an upgrade? If so back up first and log it."""
    backend, url = _settings()
    if is_empty(backend, url):
        return {"needed": False, "backend": backend, "url": url, "fresh": True}
    log = UpgradeLog(backend, url)
    steps = pending(backend, url)
    previous = log.last_service_version()
    if not steps and previous == SERVICE_VERSION:
        return {"needed": False, "backend": backend, "url": url}
    for row in log.recent(50):
        if row["component"] == "service" and row["status"] == "running":
            LOG.warning("The upgrade started %s (version %s) did not finish; continuing where it stopped",
                        row["startedAt"], row["serviceVersion"])
            log.finish(row["id"], "interrupted")
    LOG.info("Upgrading the system database from version %s to %s; steps to run: %s", previous or "(before the upgrade log)",
             SERVICE_VERSION, ", ".join(f"{c} {n}" for c, n, _ in steps) or "none (data checks only)")
    backup = ""
    if _backup_setting() != "off":
        try:
            backup = str(create_backup("upgrade"))
        except Exception as exc:
            raise RuntimeError(f"The backup before the upgrade failed ({type(exc).__name__}: {exc}); nothing was changed. Free "
                               "space or fix REPORTING_BACKUP_DIR, or set REPORTING_UPGRADE_BACKUP=off to upgrade without one") from exc
        try:
            prune(int(os.getenv("REPORTING_UPGRADE_BACKUPS_KEEP", "5")))
        except ValueError:
            prune(5)
    row_id = log.add("service", len(steps), SERVICE_VERSION, "running", backup=backup)
    return {"needed": True, "backend": backend, "url": url, "backup": backup, "rowId": row_id, "steps": steps}


@contextmanager
def upgrade_guard() -> Iterator[dict[str, Any]]:
    """Around the start-up work that may change the database: backup first, then done / failed in the log."""
    state = prepare_upgrade()
    try:
        yield state
    except Exception as exc:
        if state.get("needed"):
            UpgradeLog(state["backend"], state["url"]).finish(state["rowId"], "failed", f"{type(exc).__name__}: {exc}")
            LOG.error("The upgrade to %s failed: %s: %s. Nothing is lost: fix the cause and start again (finished steps are "
                      "kept, the rest runs again), or put the backup back: python -m backend.app.db.recovery restore %s --yes",
                      SERVICE_VERSION, type(exc).__name__, exc, state.get("backup") or "<backup.zip>")
        raise
    if state.get("needed"):
        UpgradeLog(state["backend"], state["url"]).finish(state["rowId"], "done")
        LOG.info("System database upgraded to %s", SERVICE_VERSION)
    elif state.get("fresh"):
        UpgradeLog(state["backend"], state["url"]).add("service", 0, SERVICE_VERSION, "done")


# ------------------------------------------------------------------ command line
def status() -> dict[str, Any]:
    backend, url = _settings()
    log = UpgradeLog(backend, url)
    return {"storage": backend, "versions": versions(backend, url), "targets": targets(backend), "pending": pending(backend, url),
            "serviceVersion": SERVICE_VERSION, "lastUpgraded": log.last_service_version(), "log": log.recent(15),
            "backups": list_backups()[:10], "backupDir": str(backup_dir())}


def _size(count: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if count < 1024 or unit == "GB":
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1024
    return str(count)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.app.db.recovery", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="schema versions, steps still to run, upgrade log, backups")
    made = commands.add_parser("backup", help="write a backup now")
    made.add_argument("--dir", type=Path, help="folder for the .zip (default REPORTING_BACKUP_DIR or <data>/backups)")
    commands.add_parser("list", help="the backups in the backup folder")
    check = commands.add_parser("verify", help="read a backup through")
    check.add_argument("file", type=Path)
    back = commands.add_parser("restore", help="put a backup back (stop the service first)")
    back.add_argument("file", type=Path)
    back.add_argument("--yes", action="store_true", help="really replace what the system database holds now")
    back.add_argument("--no-safety-backup", action="store_true", help="do not save the current state first")
    args = parser.parse_args(argv)

    from backend.app.security.secrets import load_local_env_file  # noqa: PLC0415
    load_local_env_file()                       # the same .env (system database) as the service
    from backend.app.db.urls import redact  # noqa: PLC0415
    backend, url = _settings()
    print(f"System database: {backend}{' · ' + redact(url) if url else ' · ' + str(_files_root())}")
    try:
        if args.command == "status":
            found = status()
            print(f"Service version {found['serviceVersion']}; last finished upgrade: {found['lastUpgraded'] or 'none recorded'}")
            for component, target in found["targets"].items():
                print(f"  {component:<10} schema {found['versions'].get(component, 0)} of {target}")
            print("Steps still to run: " + (", ".join(f"{c} {n} ({t})" for c, n, t in found["pending"]) or "none"))
            print("Upgrade log (newest first):")
            for row in found["log"]:
                where = f"{row['component']} {row['step']}" if row["component"] != "service" else f"service {row['title']}"
                print(f"  {row['startedAt']}  {row['status']:<11} {where}  {row['title'] if row['component'] != 'service' else ''}"
                      f"{'  ' + row['error'] if row.get('error') else ''}")
            print(f"Backups in {found['backupDir']}: {len(found['backups'])} newest shown")
            for item in found["backups"]:
                print(f"  {item['path'].name}  {_size(item['bytes'])}")
        elif args.command == "backup":
            path = create_backup("manual", args.dir)
            print(f"Backup written: {path} ({_size(path.stat().st_size)})")
        elif args.command == "list":
            for item in list_backups():
                print(f"  {item['path']}  {_size(item['bytes'])}  version {item['serviceVersion']}  {item['storage']}  "
                      f"schema {item['versions']}")
        elif args.command == "verify":
            manifest = verify(args.file)
            print(f"OK: {len(manifest['items'])} items, made {manifest['createdAt']} by version {manifest['serviceVersion']} "
                  f"({manifest['storage']}), schema {manifest['versions']}")
        elif args.command == "restore":
            manifest = read_manifest(args.file)
            print(f"Backup made {manifest['createdAt']} by version {manifest['serviceVersion']} ({manifest['storage']}), "
                  f"schema {manifest['versions']}")
            if not args.yes:
                print("Stop the service, then run again with --yes: what the system database holds now is replaced.")
                return 2
            done = restore(args.file, safety_backup=not args.no_safety_backup)
            if done["safetyBackup"]:
                print(f"The state before the restore: {done['safetyBackup']}")
            print(f"Restored. Start version {manifest['serviceVersion']} again (or the new version to upgrade once more).")
    except RecoveryError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
