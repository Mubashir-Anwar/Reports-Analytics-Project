"""SQL backend: PostgreSQL, MySQL, SQL Server, Oracle or SQLite through SQLAlchemy Core (no ORM).

Every table starts with rs_ so it can live next to other tables. Columns use types every database has
(NVARCHAR/VARCHAR2 with lengths, large text for JSON, millisecond timestamps in UTC without a time zone).
Schema changes are numbered steps in MIGRATIONS; rs_schema_version remembers the last one applied and
rs_upgrade_log records every step that was started, finished or failed (db/recovery.py: backup, restore, status).
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import sqlalchemy as sa
from sqlalchemy.dialects import mssql, mysql, oracle

from backend.app.db import model
from backend.app.db.base import DuplicateSeq, RecordsBackend
from backend.app.db.urls import sqlalchemy_url

# Millisecond timestamps on every database (MySQL DATETIME and Oracle DATE would drop the milliseconds).
TIME = (sa.DateTime()
        .with_variant(mysql.DATETIME(fsp=3), "mysql", "mariadb")
        .with_variant(mssql.DATETIME2(precision=3), "mssql")
        .with_variant(oracle.TIMESTAMP(), "oracle"))
# NVARCHAR(MAX) on SQL Server, CLOB on Oracle, LONGTEXT on MySQL (its TEXT stops at 64 KB), TEXT elsewhere
TEXT = sa.UnicodeText().with_variant(mysql.LONGTEXT(), "mysql", "mariadb")
# Files (report outputs): MySQL's BLOB also stops at 64 KB
BINARY = sa.LargeBinary().with_variant(mysql.LONGBLOB(), "mysql", "mariadb")

metadata = sa.MetaData()

# Oracle reserves these but SQLAlchemy's Oracle word list does not have them, so columns with these names are
# always quoted (quoting a lower-case name changes nothing on the other databases).
ALWAYS_QUOTE = {"file", "access", "audit", "column", "level", "mode", "online", "rows", "session", "uid", "validate"}

schema_version = sa.Table(
    "rs_schema_version", metadata,
    sa.Column("component", sa.Unicode(32), primary_key=True),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("applied_at", TIME, nullable=False),
)

# One row per schema step (component records / entities / documents) and per start of a new service version
# (component "service"): running -> done | failed. A "running" row left by a stopped process is how the next start
# knows that an upgrade was cut off; the steps are safe to run again, so it simply continues.
upgrade_log = sa.Table(
    "rs_upgrade_log", metadata,
    sa.Column("id", sa.Unicode(36), primary_key=True),
    sa.Column("started_at", TIME, nullable=False),
    sa.Column("finished_at", TIME),
    sa.Column("service_version", sa.Unicode(32), nullable=False),
    sa.Column("component", sa.Unicode(32), nullable=False),
    sa.Column("step", sa.Integer, nullable=False),
    sa.Column("title", sa.Unicode(300), nullable=False),
    sa.Column("status", sa.Unicode(16), nullable=False),
    sa.Column("error", TEXT),
    sa.Column("backup", sa.Unicode(400)),
    sa.Index("ix_rs_upgrade_log_started", "started_at"),
)


def _snake(name: str) -> str:
    return "".join(f"_{char.lower()}" if char.isupper() else char for char in name)


def _columns(fields: dict[str, tuple[str, int | None, bool]], primary: str) -> list[sa.Column]:
    columns = []
    for name, (kind, size, required) in fields.items():
        column_type = {"str": sa.Unicode(size or 255), "int": sa.BigInteger(), "time": TIME, "json": TEXT}[kind]
        column = _snake(name)
        columns.append(sa.Column(column, column_type, primary_key=name == primary, nullable=not required and name != primary,
                                 quote=True if column in ALWAYS_QUOTE else None))
    return columns


# version 1 tables (kept, never written again: the previous version of the service can still read them)
legacy_runs = sa.Table("rs_report_runs", metadata, *_columns(model.RUN_FIELDS_V1, "id"),
                       sa.Index("ix_rs_runs_started", "org_id", "started_at"),
                       sa.Index("ix_rs_runs_report", "report_id", "started_at"),
                       sa.Index("ix_rs_runs_actor", "actor", "started_at"),
                       sa.Index("ix_rs_runs_status", "status", "started_at"))

legacy_events = sa.Table("rs_audit_events", metadata, *_columns(model.AUDIT_FIELDS_V1, "id"),
                         sa.UniqueConstraint("seq", name="uq_rs_audit_seq"),
                         sa.Index("ix_rs_audit_at", "org_id", "at"),
                         sa.Index("ix_rs_audit_action", "action", "at"),
                         sa.Index("ix_rs_audit_actor", "actor", "at"))

# schema v2: runs and audit_events (no prefix: the service has its own database)
report_runs = sa.Table("runs", metadata, *_columns(model.RUN_FIELDS, "id"),
                       sa.Index("ix_runs_started", "org_id", "started_at"),
                       sa.Index("ix_runs_report", "report_id", "started_at"),
                       sa.Index("ix_runs_actor", "actor", "started_at"),
                       sa.Index("ix_runs_status", "status", "started_at"),
                       sa.Index("ix_runs_type", "run_type", "started_at"),
                       sa.Index("ix_runs_schedule", "schedule_id", "started_at"))

audit_events = sa.Table("audit_events", metadata, *_columns(model.AUDIT_FIELDS, "id"),
                        sa.UniqueConstraint("seq", name="uq_audit_events_seq"),
                        sa.Index("ix_audit_events_at", "org_id", "at"),
                        sa.Index("ix_audit_events_action", "action", "at"),
                        sa.Index("ix_audit_events_actor", "actor", "at"),
                        sa.Index("ix_audit_events_target", "target_type", "target_id"))


request_log = sa.Table("request_log", metadata, *_columns(model.REQUEST_FIELDS, "id"),
                        sa.Index("ix_request_log_at", "org_id", "requested_at"),
                        sa.Index("ix_request_log_status", "http_status", "requested_at"),
                        sa.Index("ix_request_log_caller", "caller", "requested_at"))

api_calls = sa.Table("api_calls", metadata, *_columns(model.API_CALL_FIELDS, "id"),
                     sa.Index("ix_api_calls_at", "org_id", "called_at"),
                     sa.Index("ix_api_calls_key", "api_key_id", "called_at"),
                     sa.Index("ix_api_calls_report", "report_id", "called_at"),
                     sa.Index("ix_api_calls_run", "run_id"))

KIND_TABLES = {"runs": report_runs, "events": audit_events, "requests": request_log, "api_calls": api_calls}


def _copy_rows(connection: Any, source: sa.Table, target: sa.Table, batch: int = 1000) -> None:
    """Every row of a version 1 table into its v2 table (new columns empty), in batches."""
    if connection.execute(sa.select(sa.func.count()).select_from(target)).scalar():
        return
    names = [column.name for column in source.columns]
    order = source.c.seq if "seq" in source.c else source.c.id
    offset = 0
    while True:
        rows = connection.execute(sa.select(source).order_by(order).offset(offset).limit(batch)).fetchall()
        if not rows:
            break
        connection.execute(target.insert(), [{name: row._mapping[name] for name in names} for row in rows])
        offset += len(rows)


def _schema_v2_records(connection: Any) -> None:
    metadata.create_all(connection, tables=[legacy_runs, legacy_events, report_runs, audit_events], checkfirst=True)
    _copy_rows(connection, legacy_runs, report_runs)
    _copy_rows(connection, legacy_events, audit_events)

# Numbered schema steps for the records component. Never change a step that has shipped; add a new one.
MIGRATIONS: list[tuple[int, str, Any]] = [
    (1, "report runs and audit events", lambda connection: metadata.create_all(
        connection, tables=[legacy_runs, legacy_events], checkfirst=True)),
    (2, "schema v2: runs and audit_events (copied from rs_report_runs and rs_audit_events)", _schema_v2_records),
    (3, "schema v2: request_log and api_calls", lambda connection: metadata.create_all(
        connection, tables=[request_log, api_calls], checkfirst=True)),
]

def entity_table(entity: Any) -> sa.Table:
    """The rs_<name> table of a typed entity (db/entities.py), built once."""
    if entity.table in metadata.tables:
        return metadata.tables[entity.table]
    kinds = {"str": None, "int": sa.BigInteger(), "bool": sa.Boolean(), "time": TIME, "json": TEXT}
    columns = []
    for name, (kind, size, required) in entity.fields.items():
        column_type = sa.Unicode(size or 255) if kind == "str" else kinds[kind]
        column = _snake(name)
        columns.append(sa.Column(column, column_type, primary_key=name in entity.key, nullable=not required,
                                 quote=True if column in ALWAYS_QUOTE else None))
    columns.append(sa.Column("extra", TEXT))
    indexes = [sa.Index(_index_name(entity.table, fields), *[_snake(f) for f in fields]) for fields in entity.indexes]
    return sa.Table(entity.table, metadata, *columns, *indexes)


_INDEX_NAMES: dict[str, str] = {}


def _index_name(table: str, fields: tuple[str, ...]) -> str:
    """At most 30 characters (Oracle) and unique in the schema. Names that were already unique when cut to 30 stay as
    they were (existing databases keep their indexes); a name that would repeat one gets a short hash instead."""
    full = f"ix_{table}_{'_'.join(_snake(f) for f in fields)}"
    name = full[:30]
    if _INDEX_NAMES.get(name, full) != full:
        name = f"{full[:21]}_{hashlib.sha1(full.encode(), usedforsecurity=False).hexdigest()[:8]}"
    _INDEX_NAMES[name] = full
    return name


def _create_entities(connection: Any) -> None:
    from backend.app.db.entities import ENTITIES  # noqa: PLC0415 - entities import this module
    metadata.create_all(connection, tables=[entity_table(entity) for entity in ENTITIES], checkfirst=True)


# Numbered schema steps for the typed entities (accounts, keys, permissions, versions, history).
ENTITY_MIGRATIONS: list[tuple[int, str, Any]] = [
    (1, "users, API keys, folder permissions, report versions and history", _create_entities),
    (2, "schedules and job runs", _create_entities),      # create_all only adds the tables that are missing
    (3, "reports, drafts, folders and data sources", _create_entities),
    (4, "analytics: datasets, relationships, dashboards and refreshes", _create_entities),
    (5, "analytics: saved DAX / SQL queries", _create_entities),
    (6, "schema v2: folders, workspace_reports, server_reports, report_versions, report_history", _create_entities),
    (7, "schema v2: users, user_rights, user_groups, user_group_members, folder_permissions, password_resets, api_keys",
     _create_entities),
    (8, "schema v2: secrets", _create_entities),
    (9, "schema v2: schedules, schedule_targets", _create_entities),
    (10, "schema v2: run_files, run_deliveries", _create_entities),
    (11, "automations, flows and API rate-limit hits (shared by every instance)", _create_entities),
    (12, "API keys: scopes and calls per day (daily quota)", _create_entities),
    (13, "password recovery: super admin recovery codes and password history", _create_entities),
    (14, "deployment record: one row per service start", _create_entities),
    (15, "scale: service instances, work queue, leases and shared downloads", _create_entities),
    (16, "sign-in safety: one row per counted try, used form, ended session and refresh token", _create_entities),
]

_ENGINES: dict[str, sa.Engine] = {}
_ENGINES_LOCK = threading.Lock()


ORACLE_SCHEMA = re.compile(r"[A-Za-z][A-Za-z0-9_$#]{0,127}")


def oracle_schema(url: str) -> tuple[str, str]:
    """oracle://…/?service_name=X&schema=REPORTING -> (the URL without schema=, "REPORTING").

    On Oracle a schema is a user: the service's tables go into the schema REPORTING (default when the Admin form
    made the URL). The driver does not know schema=, so it is taken out here and set on every new connection with
    ALTER SESSION SET CURRENT_SCHEMA. Connecting as the REPORTING user itself needs nothing more; another user
    needs CREATE ANY TABLE (or the tables made by the DBA) to work in it."""
    parts = urlsplit(url)
    if not parts.scheme.lower().startswith("oracle"):
        return url, ""
    query = parse_qsl(parts.query, keep_blank_values=True)
    schema = next((value for key, value in query if key.lower() == "schema"), "").strip()
    if not schema:
        return url, ""
    if not ORACLE_SCHEMA.fullmatch(schema):
        raise ValueError("The Oracle schema is a name of letters, digits, _ $ # (starting with a letter), e.g. REPORTING")
    rest = urlencode([(key, value) for key, value in query if key.lower() != "schema"])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, rest, parts.fragment)), schema.upper()


def engine_for(url: str) -> sa.Engine:
    """One pooled engine per URL for the whole process."""
    plain, schema = oracle_schema(url)
    full = sqlalchemy_url(plain)
    key = f"{full}#schema={schema}"
    with _ENGINES_LOCK:
        if key not in _ENGINES:
            options: dict[str, Any] = {"pool_pre_ping": True}
            if full.startswith("sqlite"):
                options["connect_args"] = {"check_same_thread": False}
            engine = sa.create_engine(full, **options)
            if schema:
                statement = f'ALTER SESSION SET CURRENT_SCHEMA = "{schema}"'

                # insert=True: before SQLAlchemy's own first-connect step, so it reads REPORTING as the default schema
                @sa.event.listens_for(engine, "connect", insert=True)
                def _use_schema(dbapi_connection: Any, _record: Any) -> None:
                    cursor = dbapi_connection.cursor()
                    try:
                        cursor.execute(statement)
                    finally:
                        cursor.close()
            _ENGINES[key] = engine
        return _ENGINES[key]


def log_step(engine: sa.Engine, component: str, step: int, title: str, status: str, *, row_id: str = "",
             error: str = "", backup: str = "") -> str:
    """Add (no row_id) or finish (row_id) one row of rs_upgrade_log; returns its id. Never raises: the log must not
    be the reason an upgrade stops."""
    from backend.app.constants import SERVICE_VERSION  # noqa: PLC0415
    now = _db_time(model.now())
    try:
        with engine.begin() as connection:
            if row_id:
                values: dict[str, Any] = {"status": status, "finished_at": now}
                if error:
                    values["error"] = error[:4000]
                connection.execute(upgrade_log.update().where(upgrade_log.c.id == row_id).values(**values))
                return row_id
            row_id = uuid.uuid4().hex
            connection.execute(upgrade_log.insert().values(
                id=row_id, started_at=now, finished_at=None if status == "running" else now, service_version=SERVICE_VERSION,
                component=component, step=step, title=title[:300], status=status, error=error[:4000] or None,
                backup=backup[:400] or None))
            return row_id
    except sa.exc.SQLAlchemyError:
        from backend.app.logs import LOG  # noqa: PLC0415
        LOG.warning("Could not write the upgrade log (%s step %s %s)", component, step, status)
        return row_id


# what a database says when another process made the same table or row a moment earlier (several instances or
# workers starting together on a new or older database); SQLite says "locked" while the other one writes
_CONCURRENT = re.compile(r"already exists|already an object|duplicate|unique constraint|unique key|ORA-00955|ORA-00001|"
                         r"database is locked|deadlock|lock wait timeout|could not serialize|"
                         r"table definition has changed|concurrent ddl|\(1412|\(1684", re.I)   # MySQL: DDL of another session


class _OtherProcess(Exception):
    """Another process is upgrading the same database at this moment."""


def apply_migrations(engine: sa.Engine, component: str, steps: list[tuple[int, str, Any]]) -> int:
    """Run the steps newer than the stored version, each with its version update in one transaction.

    Every step can run again: tables are made only when missing and rows are copied only into an empty table. On
    databases where CREATE TABLE commits by itself (MySQL, Oracle) a step that failed half-way leaves its new tables
    behind but not its version, so the next start runs the whole step again. rs_upgrade_log shows which step failed.

    Several processes may start at once (instances, uvicorn --workers): when one of them makes a table or the version
    row first, the others see "already exists" / "duplicate" (on MySQL also "table definition has changed" or a
    deadlock, anywhere in the attempt: reading the version, the upgrade log); they wait a moment and look again (up to 8
    times)."""
    for attempt in range(8):
        try:
            return _apply_once(engine, component, steps)
        except _OtherProcess as exc:
            cause: BaseException = exc.__cause__ or exc
        except sa.exc.DBAPIError as exc:
            if not _CONCURRENT.search(str(exc)):
                raise
            cause = exc
        if attempt == 7:
            raise cause from None
        time.sleep(0.2 * (attempt + 1) + random.random() * 0.3)
    raise AssertionError("not reached")


def _apply_once(engine: sa.Engine, component: str, steps: list[tuple[int, str, Any]]) -> int:
    try:
        metadata.create_all(engine, tables=[schema_version, upgrade_log], checkfirst=True)
    except sa.exc.DBAPIError as exc:
        if _CONCURRENT.search(str(exc)):
            raise _OtherProcess() from exc
        raise
    with engine.begin() as connection:
        row = connection.execute(sa.select(schema_version.c.version).where(schema_version.c.component == component)).first()
    current = row[0] if row else 0
    for version, title, step in steps:
        if version <= current:
            continue
        row_id = log_step(engine, component, version, title, "running")
        try:
            with engine.begin() as connection:
                step(connection)
                values = {"version": version, "applied_at": _db_time(model.now())}
                if current == 0:
                    connection.execute(schema_version.insert().values(component=component, **values))
                else:
                    connection.execute(schema_version.update().where(schema_version.c.component == component).values(**values))
        except Exception as exc:
            if isinstance(exc, sa.exc.DBAPIError) and _CONCURRENT.search(str(exc)):
                try:
                    log_step(engine, component, version, title, "retried", row_id=row_id,
                             error=f"another process was doing the same step: {type(exc).__name__}")
                except sa.exc.DBAPIError:
                    pass                                    # only a note; the step is tried again either way
                raise _OtherProcess() from exc
            log_step(engine, component, version, title, "failed", row_id=row_id, error=f"{type(exc).__name__}: {exc}")
            from backend.app.logs import LOG  # noqa: PLC0415
            LOG.error("Schema step %s %s (%s) failed; the database stays at step %s. Fix the cause and start again (the step "
                      "runs again), or restore the backup taken before the upgrade: python -m backend.app.db.recovery list",
                      component, version, title, current)
            raise
        log_step(engine, component, version, title, "done", row_id=row_id)
        current = version
    return current


def _db_time(value: datetime | str | None) -> datetime | None:
    """Naive UTC for the database."""
    if value is None:
        return None
    return model.parse_time(value).astimezone(timezone.utc).replace(tzinfo=None)


class SqlRecords(RecordsBackend):
    name = "sql"

    def __init__(self, url: str):
        self.url = url
        self.engine = engine_for(url)

    def ensure_schema(self) -> None:
        apply_migrations(self.engine, "records", MIGRATIONS)

    def schema_version(self) -> int:
        try:
            with self.engine.connect() as connection:
                row = connection.execute(sa.select(schema_version.c.version).where(schema_version.c.component == "records")).first()
            return row[0] if row else 0
        except sa.exc.DBAPIError:
            return 0

    # camelCase records <-> snake_case rows
    @staticmethod
    def _to_row(record: dict[str, Any], fields: dict) -> dict[str, Any]:
        row = {}
        for name, (kind, _size, _required) in fields.items():
            value = record.get(name)
            if kind == "time":
                value = _db_time(value)
            elif kind == "json" and value is not None:
                value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            row[_snake(name)] = value
        return row

    @staticmethod
    def _from_row(row: Any, fields: dict) -> dict[str, Any]:
        mapping = row._mapping
        record = {}
        for name, (kind, _size, _required) in fields.items():
            value = mapping[_snake(name)]
            if kind == "time":
                value = model.iso(value)
            elif kind == "json" and value is not None:
                value = json.loads(value)
            elif kind == "int" and value is not None:
                value = int(value)
            record[name] = value
        return record

    def _insert_run(self, run: dict[str, Any]) -> None:
        with self.engine.begin() as connection:
            connection.execute(report_runs.insert().values(**self._to_row(run, model.RUN_FIELDS)))

    def _upsert_run(self, run: dict[str, Any]) -> None:
        values = self._to_row(run, model.RUN_FIELDS)
        with self.engine.begin() as connection:
            if not connection.execute(report_runs.update().where(report_runs.c.id == run["id"]).values(**values)).rowcount:
                connection.execute(report_runs.insert().values(**values))

    def _delete_run(self, run_id: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(report_runs.delete().where(report_runs.c.id == run_id))

    def _insert_many(self, kind: str, records: list[dict[str, Any]]) -> None:
        fields = model.RECORD_KINDS[kind][0]
        with self.engine.begin() as connection:
            connection.execute(KIND_TABLES[kind].insert(), [self._to_row(record, fields) for record in records])

    def _delete_before(self, kind: str, cutoff) -> int:
        table = KIND_TABLES[kind]
        column = table.c[_snake(model.RECORD_KINDS[kind][1])]
        with self.engine.begin() as connection:
            return connection.execute(table.delete().where(column < _db_time(cutoff))).rowcount or 0

    def _find(self, kind, filters, since, until, limit, newest_first=True):
        fields, time_field = model.RECORD_KINDS[kind]
        table, time_column = KIND_TABLES[kind], _snake(time_field)
        query = sa.select(table)
        for key, value in filters.items():
            query = query.where(table.c[_snake(key)] == (int(value) if fields.get(key, ("",))[0] == "int" else value))
        if since:
            query = query.where(table.c[time_column] >= _db_time(since))
        if until:
            query = query.where(table.c[time_column] < _db_time(until))
        order = [table.c[time_column], table.c.seq if kind == "events" else table.c.id]
        query = query.order_by(*[column.desc() if newest_first else column.asc() for column in order]).limit(limit)
        with self.engine.connect() as connection:
            return [self._from_row(row, fields) for row in connection.execute(query)]

    def _last_event(self) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(sa.select(audit_events).order_by(audit_events.c.seq.desc()).limit(1)).first()
        return self._from_row(row, model.AUDIT_FIELDS) if row else None

    def _insert_event(self, event: dict[str, Any]) -> None:
        try:
            with self.engine.begin() as connection:
                connection.execute(audit_events.insert().values(**self._to_row(event, model.AUDIT_FIELDS)))
        except sa.exc.IntegrityError:
            raise DuplicateSeq from None
        except sa.exc.DBAPIError as exc:
            # SQL Server 1205, MySQL 1213, PostgreSQL 40P01/40001: the database chose this insert as a deadlock victim
            text = str(exc.orig).lower()
            if "deadlock" in text or "40001" in text or "could not serialize" in text:
                raise DuplicateSeq from None
            raise

    def _events_from(self, seq: int, limit: int) -> list[dict[str, Any]]:
        query = sa.select(audit_events).where(audit_events.c.seq >= seq).order_by(audit_events.c.seq).limit(limit)
        with self.engine.connect() as connection:
            return [self._from_row(row, model.AUDIT_FIELDS) for row in connection.execute(query)]
