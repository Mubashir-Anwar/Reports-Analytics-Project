"""Create a view in the user's own database from a Query (the one place where Query writes to a database).

Only a view is made, never a table or data: the query under it is checked exactly like every Query query (one
read-only SELECT for SQL; no $out / $merge for MongoDB) and the statement is built here, with the view name quoted
for the database. It needs the "views" right and a database user that may create views; the database itself has the
last word. The view is not replaced when one with that name is there already.

    SQL      CREATE VIEW <schema>.<name> AS <select>       PostgreSQL, MySQL / MariaDB, SQL Server, Oracle
    MongoDB  db.createView(<name>, <collection>, <pipeline>)
"""
from __future__ import annotations

import re
from typing import Any

from backend.app.connectors import sql as sql_connector
from backend.app.connectors.errors import ConnectorQueryError

VIEW_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
SCHEMA_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,62}$")
SQL_KINDS = ("postgresql", "mysql", "mariadb", "sqlserver", "oracle")
CONNECT_SECONDS = 10


def check_name(name: Any, what: str = "View name") -> str:
    text = str(name or "").strip()
    if not VIEW_NAME.match(text):
        raise ValueError(f"{what}: letters, digits and _ only, starting with a letter (at most 63), e.g. v_monthly_sales")
    return text


def quote(kind: str, name: str) -> str:
    if kind in ("mysql", "mariadb"):
        return f"`{name}`"
    if kind == "sqlserver":
        return f"[{name}]"
    return f'"{name}"'


def view_statement(kind: str, schema: str, name: str, select: str) -> tuple[str, str]:
    """(the CREATE VIEW statement, the checked SELECT). Raises ValueError for anything but one read-only SELECT
    without parameters, or a name that is not a plain identifier."""
    if kind not in SQL_KINDS:
        raise ValueError("Views can be created in PostgreSQL, MySQL / MariaDB, SQL Server and Oracle databases "
                         "(and MongoDB); not in files, sheets or this kind of data source")
    from backend.app.queries.sql_query import prepare_sql
    prepared = prepare_sql(select)
    if prepared.parameter_names:
        raise ValueError(f"A view cannot take parameters: put fixed values in place of "
                         f"{', '.join('$P{' + n + '}' for n in prepared.parameter_names)}")
    body = str(select).strip().rstrip(";").strip()
    name = check_name(name)
    schema = str(schema or "").strip()
    if schema and not SCHEMA_NAME.match(schema):
        raise ValueError("Schema: letters, digits and _ only")
    target = f"{quote(kind, schema)}.{quote(kind, name)}" if schema else quote(kind, name)
    return f"CREATE VIEW {target} AS\n{body}", body


def _open_for_writing(kind: str, url: str, timeout_ms: int):
    """A plain connection (not the read-only one the Query uses), with a time limit."""
    module = sql_connector._driver(kind)
    if kind == "postgresql":
        return module.connect(url, connect_timeout=CONNECT_SECONDS, autocommit=False,
                              options=f"-c statement_timeout={int(timeout_ms)}")
    p = sql_connector._url_parts(kind, url)
    if kind in ("mysql", "mariadb"):
        return module.connect(host=p["host"], port=p["port"], user=p["user"], password=p["password"], database=p["database"],
                              connect_timeout=CONNECT_SECONDS, read_timeout=max(5, timeout_ms // 1000 + 5), charset="utf8mb4",
                              autocommit=False)
    if kind == "sqlserver":
        return module.connect(server=p["host"], port=str(p["port"]), user=p["user"], password=p["password"], database=p["database"],
                              login_timeout=CONNECT_SECONDS, timeout=max(1, timeout_ms // 1000), autocommit=False,
                              appname="mongo-reporting-service")
    connection = module.connect(user=p["user"], password=p["password"], dsn=f"{p['host']}:{p['port']}/{p['database']}",
                                tcp_connect_timeout=CONNECT_SECONDS)
    connection.call_timeout = int(timeout_ms)
    return connection


def create_sql_view(kind: str, url: str, schema: str, name: str, select: str, timeout_ms: int = 30_000) -> dict[str, Any]:
    statement, body = view_statement(kind, schema, name, select)
    try:
        connection = _open_for_writing(kind, url, timeout_ms)
    except ConnectorQueryError:
        raise
    except Exception as exc:  # noqa: BLE001 - every driver has its own error classes
        raise ConnectorQueryError(f"Cannot connect: {sql_connector.safe_error(exc, url)}") from None
    try:
        cursor = connection.cursor()
        cursor.execute(statement)
        connection.commit()
    except Exception as exc:  # noqa: BLE001
        try:
            connection.rollback()
        except Exception:  # noqa: BLE001,S110
            pass
        raise ConnectorQueryError(f"The database did not create the view: {sql_connector.safe_error(exc, url)}") from None
    finally:
        try:
            connection.close()
        except Exception:  # noqa: BLE001,S110
            pass
    return {"name": name, "schema": schema, "statement": statement, "select": body}


def create_mongo_view(db: Any, name: str, collection: str, stages: Any) -> dict[str, Any]:
    from backend.app.services import explorer
    name = check_name(name)
    pipeline = explorer.mongo_pipeline(stages)            # refuses $out / $merge like every Query pipeline
    if name in db.list_collection_names(filter={"name": name}):
        raise ValueError(f"There is already a collection or view named {name}")
    db.command({"create": name, "viewOn": collection, "pipeline": pipeline})
    return {"name": name, "viewOn": collection, "stages": len(pipeline),
            "code": f"db.createView({name!r}, {collection!r}, {explorer.to_json(pipeline)})".replace("'", '"')}
