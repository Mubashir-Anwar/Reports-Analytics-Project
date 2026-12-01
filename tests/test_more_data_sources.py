"""More data sources in report Setup: a dataset with its own data adapter and query, joined into the report's records on a
key (its fields become report fields), or drawn by a Chart (as Tables and Crosstabs already could)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.connectors import sql as sql_connector  # noqa: E402
from backend.app.definitions import _dynamic_report  # noqa: E402
from backend.app.rendering import engine as dr  # noqa: E402
from test_workspace_and_server import client, token  # noqa: E402,F401

COLUMNS = ["OrderId", "CustomerId", "Amount"]
CUSTOMERS = {"name": "Customers", "connectionId": "crm_pg", "queryLanguage": "sql",
             "querySource": "SELECT id, name, city FROM customers", "fields": ["id", "name", "city"], "parameters": [],
             "join": {"kind": "left", "on": [{"main": "CustomerId", "dataset": "id"}],
                      "fields": [{"name": "name", "as": "CustomerName"}, {"name": "city", "as": ""}]}}


def validate(datasets, elements=(), columns=COLUMNS):
    return dr.validate_design({"page": {"sheetLayout": "grid"}, "datasets": list(datasets),
                               "bands": {"summary": {"height": 60, "elements": list(elements)}}}, columns, set())


def test_join_config_is_cleaned_and_its_fields_become_report_fields():
    clean = validate([CUSTOMERS], columns=COLUMNS + dr.joined_fields({"datasets": [CUSTOMERS]}))
    join = clean["datasets"][0]["join"]
    assert join == {"kind": "left", "on": [{"main": "CustomerId", "dataset": "id"}],
                    "fields": [{"name": "name", "as": "CustomerName"}, {"name": "city", "as": "city"}]}
    assert dr.joined_fields(clean) == ["CustomerName", "city"]
    # a text field may use a joined field like any other report field
    text = {"type": "textField", "x": 0, "y": 0, "width": 100, "height": 20, "expression": "$F{CustomerName}"}
    validate([CUSTOMERS], [text], COLUMNS + ["CustomerName", "city"])


@pytest.mark.parametrize("join, message", [
    ({"on": [{"main": "Nope", "dataset": "id"}], "fields": [{"name": "name"}]}, "no field 'Nope'"),
    ({"on": [{"main": "CustomerId", "dataset": "nope"}], "fields": [{"name": "name"}]}, "join key"),
    ({"on": [], "fields": [{"name": "name"}]}, "1 to 3 key"),
    ({"on": [{"main": "CustomerId", "dataset": "id"}], "fields": []}, "1 to 50 fields"),
    ({"on": [{"main": "CustomerId", "dataset": "id"}], "fields": [{"name": "nope"}]}, "not one of its fields"),
    ({"on": [{"main": "CustomerId", "dataset": "id"}], "fields": [{"name": "name", "as": "bad name"}]}, "valid, unique"),
    ({"kind": "outer", "on": [{"main": "CustomerId", "dataset": "id"}], "fields": [{"name": "name"}]}, "left or inner"),
])
def test_bad_joins_are_refused(join, message):
    with pytest.raises(ValueError, match=message):
        validate([{**CUSTOMERS, "join": join}])


def test_two_sources_cannot_fill_the_same_field_and_cannot_join_on_a_joined_field():
    other = {**CUSTOMERS, "name": "Other"}
    with pytest.raises(ValueError, match="used twice"):
        validate([CUSTOMERS, other])
    chained = {**CUSTOMERS, "name": "Chained", "join": {"on": [{"main": "CustomerName", "dataset": "id"}], "fields": [{"name": "city", "as": "C2"}]}}
    with pytest.raises(ValueError, match="no field 'CustomerName'"):
        validate([CUSTOMERS, chained], columns=COLUMNS + ["CustomerName", "city", "C2"])


def test_join_rows_left_and_inner_with_loose_key_matching():
    dataset = validate([CUSTOMERS])["datasets"][0]
    found = [{"id": "7", "name": "Ali", "city": "KHI"}, {"id": 8.0, "name": "Sara", "city": "LHR"},
             {"id": 7, "name": "Second Ali", "city": "ISB"}]       # a second record with key 7 is not used
    joins = [(dataset, dr.join_index(dataset, found))]
    rows = [{"OrderId": 1, "CustomerId": 7}, {"OrderId": 2, "CustomerId": "8"}, {"OrderId": 3, "CustomerId": 9},
            {"OrderId": 4, "CustomerId": None}]
    out = [dr.join_row(r, joins) for r in rows]
    assert [(r["CustomerName"], r["city"]) for r in out] == [("Ali", "KHI"), ("Sara", "LHR"), (None, None), (None, None)]
    inner = [{**dataset, "join": {**dataset["join"], "kind": "inner"}}]
    joins = [(inner[0], dr.join_index(inner[0], found))]
    assert [r["OrderId"] for r in rows if dr.join_row(r, joins) is not None] == [1, 2]


def test_definition_lists_the_joined_fields_after_its_own():
    report = {"id": "J", "title": "J", "connectionId": "shop_pg", "queryLanguage": "sql", "querySource": "SELECT 1",
              "columns": COLUMNS, "design": {"page": {"sheetLayout": "grid"}, "datasets": [CUSTOMERS], "bands": {}}}
    definition = _dynamic_report(report)
    assert list(definition.columns) == COLUMNS + ["CustomerName", "city"]
    # saved again with the joined fields already in its columns: still the same list
    again = _dynamic_report({**report, "columns": list(definition.columns)})
    assert list(again.columns) == COLUMNS + ["CustomerName", "city"]


def test_chart_draws_its_own_data_source():
    sales = {"name": "Sales", "queryLanguage": "sql", "querySource": "SELECT region, total FROM sales",
             "fields": ["region", "total"], "parameters": []}
    chart = {"type": "chart", "x": 0, "y": 0, "width": 200, "height": 60, "chartType": "bar", "datasetName": "Sales",
             "categoryField": "region", "valueField": "total", "aggregate": "Sum"}
    clean = validate([sales], [chart])
    element = clean["bands"]["summary"]["elements"][0]
    assert element["datasetName"] == "Sales"
    with pytest.raises(ValueError, match="categoryField"):      # the report's own fields are not the chart's now
        validate([sales], [{**chart, "categoryField": "CustomerId"}])
    with pytest.raises(ValueError, match="does not exist"):
        validate([sales], [{**chart, "datasetName": "Missing"}])
    engine = dr._Render(clean, "T", COLUMNS, [{"OrderId": 1, "CustomerId": 1, "Amount": 5}], {}, 1)
    token_ = dr.DATASET_LOADER.set(lambda d, v: [{"region": "N", "total": 2}, {"region": "N", "total": 3}, {"region": "S", "total": 1}])
    try:
        assert engine.chart_data(element) == (["N", "S"], [5.0, 1.0])
    finally:
        dr.DATASET_LOADER.reset(token_)


def test_joined_source_through_publish_and_generate(client, monkeypatch):
    monkeypatch.setattr(sql_connector, "test", lambda kind, url: {"ok": True, "message": "ok", "database": "shop"})
    seen = []

    def run_query(kind, url, prepared, values, *, max_rows, timeout_ms):
        seen.append(prepared.source)
        if "FROM customers" in prepared.source:
            return [{"id": 1, "name": "Ali", "city": "KHI"}, {"id": 2, "name": "Sara", "city": "LHR"}]
        return [{"OrderId": 10, "CustomerId": 1, "Amount": 30}, {"OrderId": 11, "CustomerId": 3, "Amount": 70}]
    monkeypatch.setattr(sql_connector, "run_query", run_query)
    admin = token("admin-token-for-tests-0123456789")
    for name in ("Shop PG", "CRM PG"):
        assert client.post("/api/admin/connections", headers=admin,
                           json={"type": "postgresql", "name": name, "uri": "postgresql://r:pw@db.local/x"}).status_code == 200
    report = {"id": "JOINDS", "title": "Joined", "folder": "General", "connectionId": "shop_pg", "queryLanguage": "sql",
              "querySource": "SELECT order_id AS \"OrderId\", customer_id AS \"CustomerId\", amount AS \"Amount\" FROM orders",
              "columns": COLUMNS, "formats": ["csv"],
              "design": {"page": {"sheetLayout": "grid"}, "datasets": [CUSTOMERS], "bands": {}}}
    assert client.put("/api/admin/workspace/JOINDS?create=true", headers=token(), json=report).status_code == 200
    published = client.post("/api/admin/workspace/JOINDS/publish", headers=token(), json={})
    assert published.status_code == 200, published.text
    out = client.get("/generate/JOINDS.csv", headers=admin)
    assert out.status_code == 200, out.text
    assert "Ali" in out.text and "KHI" in out.text and "CustomerName" in out.text
    assert any("FROM customers" in source for source in seen)

    # inner: the order of customer 3 (not in the CRM) is left out
    inner = {**report, "id": "JOINDS_IN", "design": {**report["design"], "datasets": [{**CUSTOMERS, "join": {**CUSTOMERS["join"], "kind": "inner"}}]}}
    assert client.put("/api/admin/workspace/JOINDS_IN?create=true", headers=token(), json=inner).status_code == 200
    assert client.post("/api/admin/workspace/JOINDS_IN/publish", headers=token(), json={}).status_code == 200
    out = client.get("/generate/JOINDS_IN.csv", headers=admin)
    assert out.status_code == 200 and "Ali" in out.text and ",70" not in out.text
