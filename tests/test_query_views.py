"""Query → Create view: the statement for each database, what is refused, the right, the audit, and real databases
(MongoDB with MONGO_TEST_URL, PostgreSQL with PG_TEST_URL, MySQL with MYSQL_TEST_URL when they are set)."""
import os
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.services import views  # noqa: E402
from test_access_rights import ADMIN_HEADERS, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401


def test_statement_is_quoted_for_each_database():
    select = 'SELECT "OrderId", Amount FROM orders WHERE Amount > 10;'
    assert views.view_statement("postgresql", "", "v_big", select)[0] == 'CREATE VIEW "v_big" AS\nSELECT "OrderId", Amount FROM orders WHERE Amount > 10'
    assert views.view_statement("postgresql", "sales", "v_big", select)[0].startswith('CREATE VIEW "sales"."v_big" AS')
    assert views.view_statement("mysql", "", "v_big", select)[0].startswith("CREATE VIEW `v_big` AS")
    assert views.view_statement("sqlserver", "dbo", "v_big", select)[0].startswith("CREATE VIEW [dbo].[v_big] AS")
    assert views.view_statement("oracle", "", "V_BIG", select)[0].startswith('CREATE VIEW "V_BIG" AS')


@pytest.mark.parametrize("kind, schema, name, sql, message", [
    ("postgresql", "", "v1", "DELETE FROM orders", None),
    ("postgresql", "", "v1", "SELECT 1; DROP TABLE orders", None),
    ("postgresql", "", "v1", "SELECT * FROM orders WHERE id = $P{Id}", "cannot take parameters"),
    ("postgresql", "", "v 1", "SELECT 1", "View name"),
    ("postgresql", "", 'v"; DROP', "SELECT 1", "View name"),
    ("postgresql", "a.b", "v1", "SELECT 1", "Schema"),
    ("files", "", "v1", "SELECT 1", "not in files"),
    ("analytics", "", "v1", "SELECT 1", "not in files"),
])
def test_anything_but_a_plain_read_only_select_is_refused(kind, schema, name, sql, message):
    with pytest.raises(ValueError, match=message):
        views.view_statement(kind, schema, name, sql)


def test_mongo_view_refuses_writing_stages_and_bad_names():
    class Db:
        def list_collection_names(self, filter=None):  # noqa: A002 - the driver's name
            return ["taken"] if filter and filter.get("name") == "taken" else []

        def command(self, *_args):
            raise AssertionError("nothing may be created")
    with pytest.raises(ValueError, match="read-only"):
        views.create_mongo_view(Db(), "v1", "orders", ['{ $out: "x" }'])
    with pytest.raises(ValueError, match="View name"):
        views.create_mongo_view(Db(), "1v", "orders", [])
    with pytest.raises(ValueError, match="already"):
        views.create_mongo_view(Db(), "taken", "orders", [])


def test_the_create_views_right_is_needed(client, monkeypatch):  # noqa: F811
    made = []
    monkeypatch.setattr(views, "create_sql_view", lambda kind, url, schema, name, sql, timeout: made.append(name) or
                        {"name": name, "schema": schema, "statement": "CREATE VIEW", "select": sql})
    monkeypatch.setattr(client.app.state.ctx, "sql_adapter", lambda cid: ("postgresql", "postgresql://u:p@h/db"))
    monkeypatch.setattr(client.app.state.ctx, "require_area", lambda cid, area: None)
    body = {"connectionId": "default", "name": "v_sales", "sql": "SELECT 1 AS one"}
    assert make_user(client, "reader", ["query"]).status_code == 200
    sign_in(client, "reader")
    answer = client.post("/api/query/sql/view", json=body)
    assert answer.status_code == 403 and "Create views" in answer.json()["detail"]
    assert made == []
    assert client.put("/api/admin/users/reader", headers=ADMIN_HEADERS, json={"rights": ["query", "views"]}).status_code == 200
    sign_in(client, "reader")
    answer = client.post("/api/query/sql/view", json=body)
    assert answer.status_code == 200, answer.text
    assert made == ["v_sales"]
    audit = client.get("/api/admin/audit-events?limit=20", headers=ADMIN_HEADERS).json()
    assert "query.view.created" in str(audit)


MONGO_URL = os.getenv("MONGO_TEST_URL")


def test_mongo_view_is_created_in_the_database():
    if not MONGO_URL:
        pytest.skip("MONGO_TEST_URL is not set")
    from pymongo import MongoClient
    mongo = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)
    db = mongo[f"qv_test_{uuid.uuid4().hex[:8]}"]
    try:
        db.orders.insert_many([{"Branch": "KHI", "Amount": 5}, {"Branch": "LHE", "Amount": 7}])
        made = views.create_mongo_view(db, "v_khi", "orders", ["{ $match: { Branch: 'KHI' } }", "{ $project: { _id: 0, Amount: 1 } }"])
        assert made["stages"] == 2 and made["code"].startswith('db.createView("v_khi", "orders"')
        assert list(db.v_khi.find()) == [{"Amount": 5}]
        with pytest.raises(ValueError, match="already"):
            views.create_mongo_view(db, "v_khi", "orders", [])
    finally:
        mongo.drop_database(db.name)
        mongo.close()


@pytest.mark.parametrize("kind, env", [("postgresql", "PG_TEST_URL"), ("mysql", "MYSQL_TEST_URL")])
def test_sql_view_is_created_in_the_database(kind, env):
    url = os.getenv(env)
    if not url:
        pytest.skip(f"{env} is not set")
    name = f"v_rs_{uuid.uuid4().hex[:8]}"
    made = views.create_sql_view(kind, url, "", name, "SELECT 1 AS one")
    assert made["name"] == name
    from backend.app.connectors import sql as sql_connector
    from backend.app.queries.sql_query import prepare_sql
    try:
        columns, rows = sql_connector.run_table(kind, url, prepare_sql(f"SELECT * FROM {views.quote(kind, name)}"), {}, max_rows=5, timeout_ms=5000)
        assert columns == ["one"] and [list(r) for r in rows] == [[1]]
        with pytest.raises(Exception):                         # the same name again: the database refuses
            views.create_sql_view(kind, url, "", name, "SELECT 2 AS two")
    finally:
        connection = views._open_for_writing(kind, url, 5000)
        connection.cursor().execute(f"DROP VIEW {views.quote(kind, name)}")
        connection.commit()
        connection.close()
