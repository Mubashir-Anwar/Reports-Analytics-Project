"""Ask AI in Analytics, Pipelines, the Designer and the Report Server: the tools follow the person's rights, and a
change is only proposed: nothing happens until the person's own browser sends it (the card's Yes), where the
endpoint checks the rights again."""
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN_HEADERS, make_user, sign_in  # noqa: E402
from test_ai import ask, model_server, offered, ollama_model, turn_on  # noqa: E402,F401
from test_analytics import bi, make_dataset  # noqa: E402,F401
from test_workspace_and_server import client  # noqa: E402,F401


def give(client, name, rights):  # noqa: F811
    assert client.put(f"/api/admin/users/{name}", headers=ADMIN_HEADERS, json={"rights": rights}).status_code == 200
    sign_in(client, name)


def last_tool_result(body):
    return json.loads(body["messages"][-1]["content"])


def press_yes(client, action):  # noqa: F811
    """What the card's Yes does: the browser sends the proposed request with the person's own session."""
    return client.request(action["method"], action["path"], json=action["body"])


def test_analytics_answers_and_a_dashboard_only_after_yes(bi, model_server):  # noqa: F811
    orders = make_dataset(bi, "Orders", "orders")
    seen = {}

    def keep(name):
        def step(body):
            seen[name] = last_tool_result(body)
            return {"name": "propose_dashboard", "arguments": {"name": "Sales by branch", "tiles": [
                {"type": "column", "title": "Amount by branch", "dataset": orders["id"],
                 "groupBy": [{"column": "Branch"}], "values": [{"column": "Amount", "agg": "sum"}]},
                {"type": "kpi", "title": "Total", "dataset": orders["id"], "values": [{"column": "Amount", "agg": "sum"}]}]}}
        return step
    fake = model_server(ollama_model([
        {"name": "list_datasets", "arguments": {}},
        {"name": "analytics_query", "arguments": {"dataset": "Orders", "groupBy": [{"column": "Branch"}],
                                                  "values": [{"column": "Amount", "agg": "sum"}], "sort": [{"by": "value:0", "dir": "desc"}]}},
        keep("query"),
        "Press Yes to make it.",
    ]))
    turn_on(bi, fake.url)
    give(bi, "maya", ["analytics", "designer", "ai"])
    answer = ask(bi, "Make me a dashboard of sales by branch")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert [s["tool"] for s in body["steps"]] == ["list_datasets", "analytics_query", "propose_dashboard"] and all(s["ok"] for s in body["steps"]), \
        [m["content"][:300] for _p, b, _h in fake.seen[2:3] for m in b["messages"][-1:]]
    listed = json.loads(fake.seen[1][1]["messages"][-1]["content"])
    assert listed["datasets"][0]["name"] == "Orders" and "Amount" in listed["datasets"][0]["columns"]
    assert seen["query"]["rows"][0] == ["KHI", 200]                    # the biggest branch first
    assert "propose_dashboard" in offered(fake.seen) and "list_drafts" in offered(fake.seen)

    [action] = body["actions"]
    assert action["method"] == "POST" and action["path"] == "/api/analytics/dashboards" and action["area"] == "Analytics"
    assert bi.get("/api/analytics/dashboards").json()["dashboards"] == []      # proposed only: nothing made yet
    made = press_yes(bi, action)
    assert made.status_code == 201, made.text
    board = made.json()["dashboard"]
    assert board["owner"] == "maya" and [t["type"] for t in board["tiles"]] == ["column", "kpi"]
    audit = str(bi.get("/api/admin/audit-events?limit=50", headers=ADMIN_HEADERS).json())
    assert "analytics.dashboard.created" in audit and "Sales by branch" in audit


def test_proposals_check_the_rights_first(bi, model_server):  # noqa: F811
    orders = make_dataset(bi, "Orders", "orders")
    fake = model_server(ollama_model([
        {"name": "propose_refresh_dataset", "arguments": {"datasetId": orders["id"]}},
        {"name": "list_drafts", "arguments": {}},
        {"name": "propose_run_pipeline", "arguments": {"datasetId": orders["id"]}},
        "no",
    ]))
    turn_on(bi, fake.url)
    make_user(bi, "vic", ["analytics", "ai"])
    sign_in(bi, "vic")
    answer = ask(bi, "Refresh Orders")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert [(s["tool"], s["ok"]) for s in body["steps"]] == [("propose_refresh_dataset", False), ("list_drafts", False),
                                                             ("propose_run_pipeline", False)]
    assert body["actions"] == []
    tools = offered(fake.seen)
    assert "list_dashboards" in tools and "propose_dashboard" in tools
    assert not {"list_drafts", "list_pipelines", "list_schedules", "propose_publish"} & set(tools)
    assert "Designer or Admin" in json.loads(fake.seen[1][1]["messages"][-1]["content"])["error"]


def test_a_dashboard_of_someone_else_is_not_changed(bi, model_server):  # noqa: F811
    make_dataset(bi, "Orders", "orders")
    board = bi.post("/api/analytics/dashboards", json={"name": "Maya's", "tiles": []}).json()["dashboard"]
    add = {"name": "propose_add_tiles", "arguments": {"dashboardId": board["id"], "tiles": [
        {"type": "kpi", "title": "Total", "dataset": "Orders", "values": [{"column": "Amount", "agg": "sum"}]}]}}
    fake = model_server(ollama_model([add, "ok", add, "ok"]))
    turn_on(bi, fake.url)
    make_user(bi, "sam", ["analytics", "ai"])
    sign_in(bi, "sam")
    body = ask(bi, "Add a total").json()
    assert body["actions"] == [] and body["steps"][0]["ok"] is False
    give(bi, "maya", ["analytics", "designer", "ai"])
    [action] = ask(bi, "Add a total").json()["actions"]
    assert action["method"] == "PUT"
    sign_in(bi, "sam")                                                       # sam presses maya's Yes: the endpoint refuses
    assert press_yes(bi, action).status_code == 403
    sign_in(bi, "maya")
    done = press_yes(bi, action)
    assert done.status_code == 200 and len(done.json()["dashboard"]["tiles"]) == 1


def test_pipelines_need_their_right(bi, model_server):  # noqa: F811
    orders = make_dataset(bi, "Orders", "orders")
    give(bi, "maya", ["analytics", "designer", "pipelines"])
    steps = [{"kind": "source", "name": "orders", "dataset": orders["id"]},
             {"kind": "filter", "name": "big", "input": "orders", "rules": [{"column": "Amount", "op": "gte", "value": 60}]}]
    made = bi.post("/api/analytics/datasets", json={"name": "Big orders", "sourceKind": "pipeline", "steps": steps})
    assert made.status_code == 201, made.text
    flow = made.json()["dataset"]
    fake = model_server(ollama_model([
        {"name": "list_pipelines", "arguments": {}},
        {"name": "pipeline_history", "arguments": {"datasetId": "Big orders"}},
        {"name": "propose_run_pipeline", "arguments": {"datasetId": orders["id"]}},
        {"name": "propose_run_pipeline", "arguments": {"datasetId": flow["id"]}},
        "Press Yes.",
    ]))
    turn_on(bi, fake.url)
    make_user(bi, "pia", ["analytics", "pipelines", "ai"])
    sign_in(bi, "pia")
    body = ask(bi, "Did my pipeline run?").json()
    assert [(s["tool"], s["ok"]) for s in body["steps"]] == [("list_pipelines", True), ("pipeline_history", True),
                                                             ("propose_run_pipeline", False), ("propose_run_pipeline", True)]
    listed = json.loads(fake.seen[1][1]["messages"][-1]["content"])["pipelines"]
    assert [p["name"] for p in listed] == ["Big orders"] and listed[0]["reads"] == ["Orders"]
    history = json.loads(fake.seen[2][1]["messages"][-1]["content"])
    assert history["runs"] and history["runs"][0]["status"] == "success"
    [action] = body["actions"]
    assert action["area"] == "Pipelines" and press_yes(bi, action).status_code == 202


def test_designer_draft_and_publish_after_yes(client, model_server):  # noqa: F811
    fake = model_server(ollama_model([
        {"name": "list_designer_sources", "arguments": {}},
        {"name": "propose_draft", "arguments": {"reportId": "AI_NAMES", "title": "Names", "connectionId": "default",
                                                "collection": "orders", "query": '[{"$project": {"Name": 1}}]', "columns": ["Name"]}},
        "Press Yes.",
        {"name": "describe_draft", "arguments": {"reportId": "AI_NAMES"}},
        {"name": "propose_publish", "arguments": {"reportId": "AI_NAMES"}},
        "Press Yes to publish.",
    ]))
    turn_on(client, fake.url)
    make_user(client, "dina", ["designer", "ai"])
    sign_in(client, "dina")
    body = ask(client, "Make a draft of the names").json()
    assert [s["ok"] for s in body["steps"]] == [True, True], body
    sources = json.loads(fake.seen[1][1]["messages"][-1]["content"])["dataSources"]
    assert any(s["connectionId"] == "default" for s in sources)
    [draft] = body["actions"]
    assert client.get("/api/admin/workspace/AI_NAMES").status_code == 404          # not saved before Yes
    assert press_yes(client, draft).status_code == 200
    assert client.get("/api/admin/workspace/AI_NAMES").json()["columns"] == ["Name"]

    body = ask(client, "Publish it").json()
    described = json.loads(fake.seen[4][1]["messages"][-1]["content"])
    assert described["dataSource"] == "default" and described["problem"] is None
    [publish] = body["actions"]
    assert publish["path"].startswith("/api/admin/workspace/AI_NAMES/publish")
    assert press_yes(client, publish).status_code == 200
    assert any(d.report_id == "AI_NAMES" for d in client.app.state.ctx.reports_by_id.values())     # on the server now


def test_server_runs_and_a_background_run(client, model_server):  # noqa: F811
    fake = model_server(ollama_model([
        {"name": "list_runs", "arguments": {}},
        {"name": "propose_background_run", "arguments": {"reportId": "R1", "format": "csv"}},
        {"name": "propose_schedule_on_off", "arguments": {"scheduleId": "job_nope", "enabled": False}},
        "Press Yes.",
    ]))
    turn_on(client, fake.url)
    make_user(client, "sid", ["server", "runner", "ai"])
    sign_in(client, "sid")
    body = ask(client, "Make R1 as CSV").json()
    assert [(s["tool"], s["ok"]) for s in body["steps"]] == [("list_runs", True), ("propose_background_run", True),
                                                             ("propose_schedule_on_off", False)]
    assert json.loads(fake.seen[1][1]["messages"][-1]["content"])["runs"] == []
    [action] = body["actions"]
    assert action["body"]["format"] == "csv" and "/api/server/reports/R1/background" in action["path"]
    queued = press_yes(client, action)
    assert queued.status_code == 200, queued.text
    assert queued.json()["run"]["owner"] == "sid"


def test_proposals_never_reach_api_keys_or_the_mcp_server(client):  # noqa: F811
    key = client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Agent", "folders": ["General"]}).json()["secret"]
    listed = client.post("/mcp", headers={"Authorization": f"Bearer {key}"},
                         json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()["result"]["tools"]
    assert not any(t["name"].startswith("propose_") for t in listed)
    called = client.post("/mcp", headers={"Authorization": f"Bearer {key}"}, json={
        "jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "propose_dashboard", "arguments": {}}}).json()
    assert called["result"]["isError"] is True
    admin = client.get("/api/admin/ai", headers=ADMIN_HEADERS).json()["tools"]
    assert {t["name"] for t in admin if t["proposes"]} >= {"propose_dashboard", "propose_draft", "propose_publish", "propose_run_pipeline"}
