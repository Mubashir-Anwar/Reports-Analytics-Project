"""Several data adapters in one dashboard: relationships across adapters, path choice, validation, join preview,
filter propagation (and why a filter does not apply), many-to-many safety, sample dashboards and compatibility."""
import sys
from pathlib import Path

import pytest

pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.analytics import engine, samples, store  # noqa: E402
from test_access_rights import make_user, sign_in  # noqa: E402
from test_analytics import bi, make_dataset, query  # noqa: E402,F401
from test_workspace_and_server import client  # noqa: E402,F401

SQL_ORDERS = [{"OrderId": 1, "Cust": "C1", "Amount": 100.0}, {"OrderId": 2, "Cust": "C1", "Amount": 50.0},
              {"OrderId": 3, "Cust": "C2", "Amount": 30.0}, {"OrderId": 4, "Cust": "C9", "Amount": 5.0}]
MONGO_CUSTOMERS = [{"Cust": "C1", "Segment": "Retail", "Region": "North"}, {"Cust": "C2", "Segment": "Enterprise", "Region": "South"}]
REGIONS = [{"Region": "North", "Manager": "Asma"}, {"Region": "South", "Manager": "Omar"}]
SEGMENTS = [{"Segment": "Retail", "Manager": "Asma"}, {"Segment": "Enterprise", "Manager": "Omar"}]
MANAGERS = [{"Manager": "Asma", "Team": "A"}, {"Manager": "Omar", "Team": "B"}]
TAGS = [{"Cust": "C1", "Tag": "vip"}, {"Cust": "C1", "Tag": "late"}, {"Cust": "C2", "Tag": "vip"}]
TARGETS = [{"Month": "2026-01", "Target": 500.0}]


@pytest.fixture
def model(bi):
    bi.sources.update({"sql_orders": SQL_ORDERS, "mongo_customers": MONGO_CUSTOMERS, "regions": REGIONS, "segments": SEGMENTS,
                       "managers": MANAGERS, "tags": TAGS, "targets": TARGETS})
    ids = {name: make_dataset(bi, name, name)["id"] for name in ("sql_orders", "mongo_customers", "targets")}
    return bi, ids


def relate(client, a, ac, b, bc, **more):
    made = client.post("/api/analytics/relationships", json={"fromDataset": a, "fromColumn": ac, "toDataset": b, "toColumn": bc, **more})
    assert made.status_code == 201, made.text
    return made.json()["relationship"]


# 1 + 3: the single dataset workflow is unchanged; a cross-adapter join returns the expected records
def test_single_dataset_unchanged_and_cross_adapter_join(model):
    client, ids = model
    alone = query(client, dataset=ids["sql_orders"], values=[{"column": "Amount", "agg": "sum"}])
    assert alone["rows"] == [[185.0]] and alone["path"] == [] and alone["warnings"] == []
    assert alone["sources"][0]["dataset"] == ids["sql_orders"] and "querySource" not in alone["sources"][0]
    relate(client, ids["sql_orders"], "Cust", ids["mongo_customers"], "Cust")
    joined = query(client, dataset=ids["sql_orders"], groupBy=[{"dataset": ids["mongo_customers"], "column": "Segment"}],
                   values=[{"column": "Amount", "agg": "sum"}], sort=[{"by": "group:0", "dir": "asc"}])
    assert joined["rows"] == [["Enterprise", 30.0], ["Retail", 150.0], [None, 5.0]]
    assert [s["toDataset"] for s in joined["path"]] == [ids["mongo_customers"]] and joined["path"][0]["cardinality"] == "many-to-one"
    assert [s["dataset"] for s in joined["sources"]] == [ids["sql_orders"], ids["mongo_customers"]]
    for source in joined["sources"]:              # name and type only: never an address or a password
        assert set(source) == {"dataset", "name", "adapter", "type", "status", "refreshedAt", "lastError", "refreshEveryMinutes",
                               "stale", "staleReason"}


# 2: relationships are created, edited, deactivated, deleted and persisted
def test_relationship_crud_and_persistence(model):
    client, ids = model
    rel = relate(client, ids["sql_orders"], "Cust", ids["mongo_customers"], "Cust", note="orders to CRM")
    assert store.relationship(rel["id"])["note"] == "orders to CRM"
    changed = client.put(f"/api/analytics/relationships/{rel['id']}", json={"active": False, "cardinality": "one-to-one"})
    assert changed.status_code == 200 and changed.json()["relationship"]["active"] is False
    assert store.relationship(rel["id"])["cardinality"] == "one-to-one"
    listed = client.get("/api/analytics/relationships").json()["relationships"]
    assert [r["id"] for r in listed] == [rel["id"]]
    refused = client.post("/api/analytics/query", json={"dataset": ids["sql_orders"], "groupBy": [{"dataset": ids["mongo_customers"], "column": "Segment"}],
                                                         "values": [{"column": "Amount", "agg": "sum"}]})
    assert refused.status_code == 422 and "not related" in refused.json()["detail"]      # inactive: not followed
    assert client.request("DELETE", f"/api/analytics/relationships/{rel['id']}", json={}).status_code == 200
    assert store.relationship(rel["id"]) is None


# 4: invalid, missing, ambiguous and unauthorized requests get a safe error
def test_invalid_and_unauthorized_requests(model):
    client, ids = model
    bad_col = client.post("/api/analytics/relationships", json={"fromDataset": ids["sql_orders"], "fromColumn": "Nope",
                                                                "toDataset": ids["mongo_customers"], "toColumn": "Cust"})
    assert bad_col.status_code == 422 and "is not a column" in bad_col.json()["detail"]
    same = client.post("/api/analytics/relationships", json={"fromDataset": ids["sql_orders"], "fromColumn": "Cust",
                                                             "toDataset": ids["sql_orders"], "toColumn": "Cust"})
    assert same.status_code == 422
    relate(client, ids["sql_orders"], "Cust", ids["mongo_customers"], "Cust")
    dup = client.post("/api/analytics/relationships", json={"fromDataset": ids["mongo_customers"], "fromColumn": "Cust",
                                                            "toDataset": ids["sql_orders"], "toColumn": "Cust"})
    assert dup.status_code == 422 and "already have an active relationship" in dup.json()["detail"]
    assert store.kinds_problem("bool", "text") and store.kinds_problem("date", "number") and not store.kinds_problem("text", "number")
    bad_paths = client.post("/api/analytics/query", json={"dataset": ids["sql_orders"], "values": [{"agg": "countrows"}],
                                                          "paths": {"ds_x": ["DROP TABLE"]}})
    assert bad_paths.status_code == 422 and "paths" in bad_paths.json()["detail"]
    make_user(client, "vic", ["analytics"])                    # Analytics without Designer: may not change the model
    sign_in(client, "vic")
    assert client.post("/api/analytics/relationships", json={}).status_code == 403
    assert client.get("/api/analytics/model/validate").status_code == 403
    assert client.post("/api/analytics/samples/install", json={}).status_code == 403
    make_user(client, "nob", ["server"])                       # no Analytics right at all
    sign_in(client, "nob")
    assert client.post("/api/analytics/model/preview", json={"dataset": ids["sql_orders"], "columns": [{"column": "Cust"}]}).status_code == 403


def test_ambiguous_path_asks_and_a_chosen_path_runs(model):
    client, ids = model
    for name in ("regions", "segments", "managers"):
        ids[name] = make_dataset(client, name, name)["id"]
    relate(client, ids["sql_orders"], "Cust", ids["mongo_customers"], "Cust")
    via_region = relate(client, ids["mongo_customers"], "Region", ids["regions"], "Region")
    via_segment = relate(client, ids["mongo_customers"], "Segment", ids["segments"], "Segment")
    to_mgr_r = relate(client, ids["regions"], "Manager", ids["managers"], "Manager")
    relate(client, ids["segments"], "Manager", ids["managers"], "Manager")
    visual = {"dataset": ids["mongo_customers"], "groupBy": [{"dataset": ids["managers"], "column": "Team"}], "values": [{"agg": "countrows"}]}
    asked = client.post("/api/analytics/query", json=visual)
    assert asked.status_code == 422 and "2 ways" in asked.json()["detail"]
    options = asked.json()["ambiguous"]["options"]
    assert asked.json()["ambiguous"]["dataset"] == ids["managers"] and len(options) == 2
    assert {option[0]["relationship"] for option in options} == {via_region["id"], via_segment["id"]}
    chosen = query(client, **visual, paths={ids["managers"]: [via_region["id"], to_mgr_r["id"]]})
    assert sorted(chosen["rows"]) == [["A", 1], ["B", 1]] and [s["relationship"] for s in chosen["path"]] == [via_region["id"], to_mgr_r["id"]]
    broken = client.post("/api/analytics/query", json={**visual, "paths": {ids["managers"]: [to_mgr_r["id"]]}})
    assert broken.status_code == 422 and "not connected" in broken.json()["detail"]
    report = client.get("/api/analytics/model/validate").json()
    assert any(p["code"] == "loop" for p in report["problems"]) and report["active"] == 5


def test_many_to_many_totals_are_refused_and_fan_out_warns(model):
    client, ids = model
    ids["tags"] = make_dataset(client, "tags", "tags")["id"]
    relate(client, ids["mongo_customers"], "Cust", ids["tags"], "Cust", cardinality="many-to-many")
    refused = client.post("/api/analytics/query", json={"dataset": ids["mongo_customers"], "groupBy": [{"dataset": ids["tags"], "column": "Tag"}],
                                                         "values": [{"agg": "countrows"}]})
    assert refused.status_code == 422 and "many-to-many" in refused.json()["detail"]
    distinct = query(client, dataset=ids["mongo_customers"], groupBy=[{"dataset": ids["tags"], "column": "Tag"}],
                     values=[{"column": "Cust", "agg": "distinct"}], sort=[{"by": "group:0", "dir": "asc"}])
    assert distinct["rows"] == [["late", 1], ["vip", 2]]
    client.put(f"/api/analytics/relationships/{store.relationships()[0]['id']}", json={"cardinality": "one-to-many"})
    fan = query(client, dataset=ids["mongo_customers"], groupBy=[{"dataset": ids["tags"], "column": "Tag"}], values=[{"agg": "countrows"}])
    assert fan["warnings"] and "repeats" in fan["warnings"][0]


# 5: dashboard filters reach related tiles; unrelated tiles say why the filter does not apply
def test_filter_propagation_and_reason(model):
    client, ids = model
    relate(client, ids["sql_orders"], "Cust", ids["mongo_customers"], "Cust")
    results = client.post("/api/analytics/query-batch", json={
        "queries": [{"tileId": "a", "dataset": ids["sql_orders"], "values": [{"column": "Amount", "agg": "sum"}]},
                    {"tileId": "b", "dataset": ids["targets"], "values": [{"column": "Target", "agg": "sum"}]},
                    {"tileId": "s", "dataset": ids["mongo_customers"], "groupBy": [{"column": "Segment"}], "values": [{"agg": "countrows"}]}],
        "filters": [{"dataset": ids["mongo_customers"], "column": "Segment", "op": "in", "values": ["Retail"], "fromTile": "s"}]}).json()["results"]
    assert results[0]["rows"] == [[150.0]] and results[0]["ignoredFilters"] == []
    assert results[1]["rows"] == [[500.0]] and len(results[1]["ignoredFilters"]) == 1
    assert "not related" in results[1]["ignoredFilters"][0]["reason"]
    assert len(results[2]["rows"]) == 2                     # the slicer's own filter does not filter itself


def test_join_preview(model):
    client, ids = model
    relate(client, ids["sql_orders"], "Cust", ids["mongo_customers"], "Cust")
    preview = client.post("/api/analytics/model/preview", json={
        "dataset": ids["sql_orders"], "columns": [{"column": "OrderId"}, {"dataset": ids["mongo_customers"], "column": "Segment"}]})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert [s["dataset"] for s in body["sources"]] == [ids["sql_orders"], ids["mongo_customers"]]
    assert [s["dataset"] for s in body["sourceRows"]] == [ids["sql_orders"], ids["mongo_customers"]]
    assert body["sourceRows"][0]["rowCount"] == 4 and body["rowCount"] == 4 and len(body["path"]) == 1
    assert any("not found" in w for w in body["warnings"])          # C9 has no customer
    filtered = client.post("/api/analytics/model/preview", json={
        "dataset": ids["sql_orders"], "columns": [{"column": "OrderId"}],
        "filters": [{"dataset": ids["mongo_customers"], "column": "Segment", "op": "in", "values": ["Retail"]}]}).json()
    assert filtered["rowCount"] == 2 and filtered["warnings"] == []


# 6: row limits and the time limit still apply to joined visuals; nothing is written to the sources
def test_limits_still_apply(model, monkeypatch):
    client, ids = model
    relate(client, ids["sql_orders"], "Cust", ids["mongo_customers"], "Cust")
    limited = query(client, dataset=ids["sql_orders"], detail=True, limit=2,
                    columns=[{"column": "OrderId"}, {"dataset": ids["mongo_customers"], "column": "Segment"}])
    assert limited["rowCount"] == 2 and limited["truncated"] is True
    monkeypatch.setenv("ANALYTICS_QUERY_MAX_ROWS", "10")                         # the server's cap wins over the visual's
    capped = client.post("/api/analytics/query", json={"dataset": ids["sql_orders"], "detail": True, "limit": 500, "columns": [{"column": "OrderId"}]})
    assert capped.status_code == 200 and engine.row_limit({"limit": 500}) == 10

    def slow(con, sql, params):
        raise engine.QueryTimeout("The visual took longer than 1 s; filter it or summarise more")
    monkeypatch.setattr(engine, "_execute", slow)
    timed = client.post("/api/analytics/query", json={"dataset": ids["sql_orders"], "values": [{"agg": "countrows"}]})
    assert timed.status_code == 422 and "longer than" in timed.json()["detail"]


def test_validate_reports_problems(model):
    client, ids = model
    rel = relate(client, ids["sql_orders"], "Cust", ids["mongo_customers"], "Cust")
    assert client.get("/api/analytics/model/validate").json()["ok"] is True
    store.save_relationship({**rel, "id": "rel_aaaaaaaaaaaa", "fromColumn": "Gone"})      # as an old import could leave it
    report = client.get("/api/analytics/model/validate?data=true").json()
    codes = {p["code"] for p in report["problems"]}
    assert report["ok"] is False and "missing-key" in codes and "duplicate" in codes
    assert report["support"]["many-to-many"].startswith("Joins and tables only")


# 7: sample dashboards install on a clean setup, run, are idempotent and degrade gracefully without data
def test_sample_dashboards(model):
    client, _ids = model
    listed = client.get("/api/analytics/samples").json()
    assert len(listed["samples"]) == 4 and all(s["installed"] is None for s in listed["samples"])
    made = client.post("/api/analytics/samples/install", json={})
    assert made.status_code == 200, made.text
    assert len(made.json()["dashboards"]) == 4 and made.json()["relationships"] == 4
    again = client.post("/api/analytics/samples/install", json={}).json()
    assert all(not d["created"] for d in again["dashboards"]) and again["relationships"] == 0
    for item in made.json()["dashboards"]:
        board = client.get(f"/api/analytics/dashboards/{item['id']}").json()["dashboard"]
        queries = [{**t, "tileId": t["id"]} for t in board["tiles"]]
        results = client.post("/api/analytics/query-batch", json={"queries": queries}).json()["results"]
        assert all("error" not in r for r in results), [r.get("error") for r in results]
        assert all(r["rows"] or r.get("rowCount") == 0 for r in results)
    multi = next(d for d in made.json()["dashboards"] if d["name"].startswith("Customers across"))
    board = client.get(f"/api/analytics/dashboards/{multi['id']}").json()["dashboard"]
    seg = client.post("/api/analytics/query-batch", json={"queries": [{**board["tiles"][0], "tileId": "x"}]}).json()["results"][0]
    assert {s["type"] for s in seg["sources"]} == {"sql", "mongodb"} and "synthetic" in seg["sources"][0]["adapter"]
    # the data file is gone (another server, a cleanup): a clear message, not a broken chart
    orders = store.dataset(samples.IDS["orders"])
    from backend.app.analytics import importer
    importer.file_path(orders["file"]).unlink()
    gone = client.post("/api/analytics/query-batch", json={"queries": [{**board["tiles"][0], "tileId": "x"}]}).json()["results"][0]
    assert "error" in gone and "Orders" in gone["error"]
    refreshed = client.post(f"/api/analytics/datasets/{orders['id']}/refresh", json={})
    assert refreshed.status_code == 202 and "synthetic" in refreshed.json()["dataset"]["lastError"]
    restored = client.post("/api/analytics/samples/install", json={"keys": ["customers"]}).json()
    assert "Orders" in restored["datasets"]["created"]
    assert client.post("/api/analytics/samples/install", json={"keys": ["nope"]}).status_code == 422
    # the demo data stays in Analytics: not in Query / the Designer (the Analytics model), the Server or Home's Recent
    sample_names = {"Orders", "Products", "Branches", "Customers", "Support tickets", "Monthly targets"} - {
        d["name"] for d in store.datasets() if not d.get("sample")}
    from test_access_rights import make_user, sign_in
    assert make_user(client, "sami", ["query", "analytics", "server", "designer"], super_admin=True).status_code in (200, 201)
    sign_in(client, "sami")
    tables = {t["name"] for t in client.post("/api/query/sql/schema", json={"connectionId": "analytics-model"}).json().get("tables", [])}
    assert not tables & sample_names, tables
    repository = client.get("/api/server/repository").json()
    assert not any(d["name"].endswith("(demo)") for d in repository["dashboards"]) and samples.FOLDER not in repository["folders"]
    home = client.get("/api/home").json()["analytics"]
    assert home["recent"] == [] and home["dashboards"] == 0, home
    assert any(d["name"].endswith("(demo)") for d in client.get("/api/analytics/dashboards").json()["dashboards"])   # still in Analytics


# 9: API backward compatibility: old relationships (no note, no id in the file) and old visuals still work
def test_backward_compatibility(model):
    client, ids = model
    store.save_relationship({"id": "rel_bbbbbbbbbbbb", "fromDataset": ids["sql_orders"], "fromColumn": "Cust",
                             "toDataset": ids["mongo_customers"], "toColumn": "Cust"})          # no active, cardinality or note
    old = query(client, dataset=ids["sql_orders"], groupBy=[{"dataset": ids["mongo_customers"], "column": "Segment"}],
                values=[{"column": "Amount", "agg": "sum"}])
    assert len(old["rows"]) == 3 and {"columns", "rows", "rowCount", "truncated", "ignoredFilters"} <= set(old)
    board = client.post("/api/analytics/dashboards", json={"name": "Old", "tiles": [
        {"id": "t1", "type": "column", "dataset": ids["sql_orders"], "groupBy": [{"dataset": ids["mongo_customers"], "column": "Segment"}],
         "values": [{"column": "Amount", "agg": "sum"}]}]}).json()["dashboard"]
    file = client.get(f"/api/analytics/dashboards/{board['id']}/file").json()
    assert file["version"] == 1 and file["relationships"][0]["fromColumn"] == "Cust"
    legacy = {**file, "relationships": [{k: v for k, v in r.items() if k in ("fromDataset", "fromColumn", "toDataset", "toColumn")}
                                        for r in file["relationships"]]}
    up = client.post("/api/analytics/dashboards/import", json={"content": legacy, "folder": "Copies"})
    assert up.status_code in (200, 201), up.text
