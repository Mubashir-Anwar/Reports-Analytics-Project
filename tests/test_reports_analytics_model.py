"""Reports and the Query workspace on several data adapters: the built-in "Analytics model" source reads the Analytics
datasets (each imported from its own adapter) with SQL, so one report query joins SQL and MongoDB data."""
import sys
from pathlib import Path

import pytest

pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.analytics import report_source  # noqa: E402
from backend.app.security import permissions  # noqa: E402
from test_access_rights import make_user, sign_in  # noqa: E402
from test_analytics import bi, make_dataset  # noqa: E402,F401
from test_workspace_and_server import client, token  # noqa: E402,F401

MODEL = "analytics-model"
ORDERS = [{"OrderId": 1, "Cust": "C1", "Amount": 100.0}, {"OrderId": 2, "Cust": "C1", "Amount": 50.0},
          {"OrderId": 3, "Cust": "C2", "Amount": 30.0}, {"OrderId": 4, "Cust": "C9", "Amount": 5.0}]
CUSTOMERS = [{"Cust": "C1", "Segment": "Retail"}, {"Cust": "C2", "Segment": "Enterprise"}]
JOIN = ('SELECT c."Segment", SUM(o."Amount") AS "Total" FROM "Orders" o JOIN "Customers" c ON o."Cust" = c."Cust" '
        'WHERE c."Segment" = $P{Segment} GROUP BY c."Segment"')


@pytest.fixture
def model(bi):
    bi.sources.update({"sql_orders": ORDERS, "mongo_customers": CUSTOMERS})
    ids = {"orders": make_dataset(bi, "Orders", "sql_orders")["id"], "customers": make_dataset(bi, "Customers", "mongo_customers")["id"]}
    rel = bi.post("/api/analytics/relationships", json={"fromDataset": ids["orders"], "fromColumn": "Cust",
                                                       "toDataset": ids["customers"], "toColumn": "Cust"})
    assert rel.status_code == 201, rel.text
    return bi, ids


def report(**more):
    return {"id": "MODEL_REPORT", "title": "Segments", "folder": "General", "connectionId": MODEL, "queryLanguage": "sql",
            "querySource": JOIN, "columns": ["Segment", "Total"],
            "parameters": [{"name": "Segment", "type": "string", "required": True}], "formats": ["csv", "pdf"], **more}


def test_the_model_is_listed_as_a_built_in_source_without_an_address(model):
    client, _ids = model
    admin = token("admin-token-for-tests-0123456789")
    for area in ("designer", "query", "server"):
        listed = {c["id"]: c for c in client.get(f"/api/data-sources?area={area}", headers=admin).json()["connections"]}
        assert listed[MODEL]["builtIn"] is True and listed[MODEL]["type"] == "analytics"
        assert "uri" not in listed[MODEL] and "analytics://" not in str(listed[MODEL])


def test_fields_preview_publish_and_run_join_two_adapters(model):
    client, _ids = model
    fields = client.post("/api/admin/query/fields", json={"connectionId": MODEL, "querySource": JOIN})
    assert fields.status_code == 200, fields.text
    assert fields.json() == {"columns": ["Segment", "Total"], "parameterNames": ["Segment"]}
    preview = client.post("/api/admin/drafts/preview", json={"definition": report(), "parameters": {"Segment": "Retail"}})
    assert preview.status_code == 200, preview.text
    assert preview.json()["rows"] == [{"Segment": "Retail", "Total": 150.0}]
    # published (by the admin token), the report runs like any SQL report: parameters are bound values
    assert client.put("/api/admin/workspace/MODEL_REPORT?create=true", headers=token(), json=report()).status_code == 200
    published = client.post("/api/admin/workspace/MODEL_REPORT/publish", headers=token(), json={})
    assert published.status_code == 200, published.text
    admin = token("admin-token-for-tests-0123456789")
    csv = client.get("/generate/MODEL_REPORT.csv?Segment=Enterprise", headers=admin)
    assert csv.status_code == 200 and "Enterprise" in csv.text and "30" in csv.text and "Retail" not in csv.text
    injected = client.get("/generate/MODEL_REPORT.csv", params={"Segment": "x' OR '1'='1"}, headers=admin)
    assert injected.status_code == 200 and "Retail" not in injected.text           # a value, never SQL


def test_a_sub_dataset_reads_the_model_while_the_main_query_reads_its_own_adapter(model):
    client, _ids = model
    design = {"bands": {"title": {"height": 40, "elements": []}}, "datasets": [
        {"name": "BySegment", "connectionId": MODEL, "queryLanguage": "sql", "fields": ["Segment", "Total"],
         "querySource": 'SELECT c."Segment", SUM(o."Amount") AS "Total" FROM "Orders" o JOIN "Customers" c USING ("Cust") GROUP BY 1'}]}
    from backend.app.rendering import engine as designer_render
    found = []
    loader = client.app.state.ctx.dataset_loader("default", "sub")
    cleaned = designer_render._clean_datasets(design["datasets"])
    found = loader(cleaned[0], {})
    assert sorted((r["Segment"], r["Total"]) for r in found) == [("Enterprise", 30.0), ("Retail", 150.0)]


def test_query_workspace_schema_run_sources_and_join(model):
    client, ids = model
    make_user(client, "quentin", ["query", "analytics"])
    sign_in(client, "quentin")
    schema = client.post("/api/query/sql/schema", json={"connectionId": MODEL}).json()
    tables = {t["name"]: t for t in schema["schemas"][0]["tables"]}
    assert set(tables) == {"Orders", "Customers"}
    assert {"table": "Orders", "column": "Cust", "refTable": "Customers", "refColumn": "Cust"}.items() <= schema["foreignKeys"][0].items()
    ran = client.post("/api/query/sql/run", json={"connectionId": MODEL, "sql": JOIN, "parameters": {"Segment": "Retail"}})
    assert ran.status_code == 200, ran.text
    body = ran.json()
    assert body["columns"] == ["Segment", "Total"] and body["rows"] == [["Retail", 150.0]]
    assert sorted(s["dataset"] for s in body["sources"]) == ["Customers", "Orders"]
    for source in body["sources"]:                 # the adapter by name and type, when it was refreshed; no address
        assert source["lastRefresh"] and source["status"] == "ready" and source["adapter"]
        assert "mongodb://" not in str(source) and "password" not in str(source).lower()
    assert all(t["id"].startswith("ds_") for t in tables.values())
    joined = client.post("/api/query/model/join", json={"datasets": [ids["orders"], ids["customers"]]})
    assert joined.status_code == 200, joined.text
    sql = joined.json()["sql"]
    assert 'LEFT JOIN "Customers" AS d1 ON d0."Cust" = d1."Cust"' in sql
    rows = client.post("/api/query/sql/run", json={"connectionId": MODEL, "sql": sql}).json()["rows"]
    assert len(rows) == 4                                       # every order, the unknown customer too (LEFT JOIN)
    alone = client.post("/api/query/model/join", json={"datasets": [ids["customers"], "ds_nope"]})
    assert alone.status_code == 422


def test_the_designer_helpers_work_without_the_query_right(model):
    client, ids = model                                   # maya: Designer and Analytics, no Query right
    listed = client.post("/api/query/model/datasets", json={})
    assert listed.status_code == 200 and {t["name"] for t in listed.json()["schemas"][0]["tables"]} == {"Orders", "Customers"}
    joined = client.post("/api/query/model/join", json={"datasets": [ids["orders"], ids["customers"]]})
    assert joined.status_code == 200 and "LEFT JOIN" in joined.json()["sql"]
    where = client.post("/api/query/model/sources", json={"sql": JOIN}).json()["sources"]
    assert sorted(s["dataset"] for s in where) == ["Customers", "Orders"]
    assert client.post("/api/query/sql/run", json={"connectionId": MODEL, "sql": JOIN}).status_code == 403   # the Query right


def test_only_reading_queries_and_only_the_datasets(model):
    client, _ids = model
    for bad in ('CREATE TABLE x AS SELECT * FROM "Orders"', 'SELECT * FROM "Orders"; DROP TABLE "Orders"',
                "COPY (SELECT 1) TO 'out.csv'"):
        answer = client.post("/api/admin/query/fields", json={"connectionId": MODEL, "querySource": bad})
        assert answer.status_code == 422, bad
    outside = client.post("/api/admin/drafts/preview", json={"definition": report(querySource="SELECT * FROM read_csv('C:/Windows/win.ini')",
                                                                                  columns=["x"], parameters=[]), "parameters": {}})
    assert outside.status_code == 503 and "disabled" in outside.json()["detail"]      # no file outside the datasets
    mongo = client.post("/api/admin/drafts/preview", json={"definition": {**report(), "queryLanguage": "aggregation-json", "collection": "x",
                                                                          "querySource": "[{\"$match\": {}}]"}, "parameters": {"Segment": "Retail"}})
    assert mongo.status_code == 422 and "SQL" in mongo.json()["detail"]


def test_a_user_reads_only_the_datasets_of_folders_they_may_see(model):
    client, ids = model
    make_user(client, "dora", ["designer", "query"])
    permissions.save_rules_for("Analytics", {"users": {"dora": "none"}, "roles": {}})
    sign_in(client, "dora")
    schema = client.post("/api/query/sql/schema", json={"connectionId": MODEL}).json()
    assert schema["schemas"] == []
    refused = client.post("/api/admin/query/fields", json={"connectionId": MODEL, "querySource": 'SELECT * FROM "Orders"'})
    assert refused.status_code == 422 and "Orders" not in str(client.post("/api/query/sql/schema", json={"connectionId": MODEL}).json())
    with pytest.raises(ValueError, match="may not see"):
        report_source.check_publisher([JOIN], "dora")
    report_source.check_publisher([JOIN], "maya")             # the modeller sees both: fine


def test_the_model_is_off_when_analytics_is_off(model, monkeypatch):
    client, _ids = model
    monkeypatch.setenv("REPORTING_ENABLED_AREAS", "designer,server,query,admin")
    listed = {c["id"] for c in client.get("/api/data-sources?area=designer", headers=token("admin-token-for-tests-0123456789")).json()["connections"]}
    assert MODEL not in listed
