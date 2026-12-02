"""Flows: a trigger (manual, schedule, event, webhook with an API key) and steps (run a report, condition, e-mail,
signed webhook), with run history."""
import hashlib
import hmac
import json
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import automations, flows  # noqa: E402
from backend.app.jobs import mailer  # noqa: E402
from test_workspace_and_server import ADMIN, client, draft, token  # noqa: E402,F401

ADMIN_HEADERS = token(ADMIN)


@pytest.fixture
def setup(client, monkeypatch):
    """A local receiver for webhook steps, e-mail kept in a list, and reports run in the flow's own thread."""
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")
    calls, mails = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append({"headers": dict(self.headers), "body": body})
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(mailer, "configured", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, attachment=None: mails.append(
        {"to": to, "subject": subject, "text": text, "file": attachment[0] if attachment else None,
         "size": len(attachment[1]) if attachment else 0}))
    flows.forget_cache()
    automations.forget_cache()
    client.url = f"http://127.0.0.1:{server.server_address[1]}/hook"
    client.calls, client.mails = calls, mails
    yield client
    flows.wait_idle()
    automations.wait_idle()
    server.shutdown()
    flows.forget_cache()


def make(client, steps, trigger=None, **extra):
    body = {"name": extra.pop("name", "Daily sales"), "trigger": trigger or {"type": "manual"}, "steps": steps, **extra}
    answer = client.post("/api/admin/flows", headers=ADMIN_HEADERS, json=body)
    assert answer.status_code == 200, answer.text
    return answer.json()


def run_now(client, flow_id, data=None):
    answer = client.post(f"/api/admin/flows/{flow_id}/run", headers=ADMIN_HEADERS, json={"data": data or {}})
    assert answer.status_code == 200, answer.text
    assert flows.wait_idle()
    runs = client.get(f"/api/admin/flows/{flow_id}/runs", headers=ADMIN_HEADERS).json()["runs"]
    return next(r for r in runs if r["runId"] == answer.json()["runId"])


def signed(call, secret):
    stamp = call["headers"]["X-Reporting-Timestamp"]
    expected = "sha256=" + hmac.new(secret.encode(), stamp.encode() + b"." + call["body"], hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, call["headers"]["X-Reporting-Signature"])


def test_run_report_condition_email_and_signed_webhook(setup):
    made = make(setup, [
        {"id": "s1", "type": "run_report", "reportId": "R1", "format": "csv", "label": "Sales"},
        {"id": "s2", "type": "condition", "left": "{{steps.s1.rowCount}}", "operator": "greater", "right": "0"},
        {"id": "s3", "type": "email", "to": "boss@example.com, {{trigger.body.cc}}", "subject": "{{steps.s1.title}}: {{steps.s1.rowCount}} rows",
         "text": "Run {{run.id}} on {{now.date}}", "attach": "s1"},
        {"id": "s4", "type": "webhook", "url": setup.url, "message": "{{flow.name}} sent {{steps.s1.rowCount}} rows"},
    ])
    secret, flow_id = made["secret"], made["flow"]["id"]
    assert secret.startswith("whsec_") and made["flow"]["createdBy"]
    run = run_now(setup, flow_id, {"cc": "cc@example.com"})
    assert run["status"] == "success", run
    assert [s["status"] for s in run["steps"]] == ["ok", "ok", "ok", "ok"]
    rows = run["steps"][0]["output"]["rowCount"]
    assert rows > 0
    mail = setup.mails[-1]
    assert mail["to"] == ["boss@example.com", "cc@example.com"] and mail["file"] == "R1.csv" and mail["size"] > 0
    assert mail["subject"].endswith(f"{rows} rows") and run["runId"] in mail["text"]
    call = setup.calls[-1]
    assert call["headers"]["X-Reporting-Event"] == "flow.step" and signed(call, secret)
    data = json.loads(call["body"])["data"]
    assert data["message"] == f"Daily sales sent {rows} rows" and data["steps"]["s2"]["passed"] is True
    listed = setup.get("/api/admin/flows", headers=ADMIN_HEADERS).json()
    assert listed["flows"][0]["lastStatus"] == "success" and secret not in json.dumps(listed)
    assert {"run_report", "condition"} <= {s["type"] for s in listed["flows"][0]["steps"]}


def test_condition_stops_and_failed_report_fails(setup):
    stop = make(setup, [
        {"id": "s1", "type": "condition", "left": "{{trigger.body.region}}", "operator": "equals", "right": "North"},
        {"id": "s2", "type": "email", "to": "boss@example.com", "subject": "never"},
    ], name="Only north")
    run = run_now(setup, stop["flow"]["id"], {"region": "South"})
    assert run["status"] == "stopped" and [s["status"] for s in run["steps"]] == ["stopped"] and not setup.mails
    assert run_now(setup, stop["flow"]["id"], {"region": "north"})["status"] == "success" and len(setup.mails) == 1

    broken = make(setup, [{"id": "s1", "type": "run_report", "reportId": "NOPE", "format": "pdf"},
                          {"id": "s2", "type": "email", "to": "boss@example.com", "subject": "never"}], name="Broken")
    run = run_now(setup, broken["flow"]["id"])
    assert run["status"] == "failed" and len(run["steps"]) == 1 and "did not run" in run["error"]
    assert len(setup.mails) == 1


def test_event_trigger_and_no_loops(setup):
    published = make(setup, [{"id": "s1", "type": "email", "to": "team@example.com", "subject": "New: {{trigger.data.title}}"}],
                     {"type": "event", "events": ["report.published"], "folders": ["Mine"]}, name="On publish")
    # this flow runs a report itself when a report ran: its own run must not start it again
    make(setup, [{"id": "s1", "type": "run_report", "reportId": "R1", "format": "csv"}],
         {"type": "event", "events": ["report.run.succeeded"]}, name="Echo")
    assert setup.put("/api/admin/workspace/D9?create=true", headers=token(), json=draft("D9")).status_code == 200
    assert setup.post("/api/admin/workspace/D9/publish", headers=token(), json={}).status_code == 200
    assert setup.get("/generate/R1.csv", headers=ADMIN_HEADERS).status_code == 200
    assert flows.wait_idle()
    assert len(setup.mails) == 1 and setup.mails[0]["subject"].startswith("New: ") and len(setup.mails[0]["subject"]) > 5
    runs = setup.get(f"/api/admin/flows/{published['flow']['id']}/runs", headers=ADMIN_HEADERS).json()["runs"]
    assert len(runs) == 1 and runs[0]["triggerType"] == "event" and runs[0]["triggerInfo"] == "report.published"
    echo = next(f for f in setup.get("/api/admin/flows", headers=ADMIN_HEADERS).json()["flows"] if f["name"] == "Echo")
    echo_runs = setup.get(f"/api/admin/flows/{echo['id']}/runs", headers=ADMIN_HEADERS).json()["runs"]
    assert len(echo_runs) == 1 and echo_runs[0]["status"] == "success"


def test_webhook_trigger_with_an_api_key(setup):
    key = setup.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "n8n"}).json()
    other = setup.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Other"}).json()
    made = make(setup, [{"id": "s1", "type": "email", "to": "{{trigger.body.to}}", "subject": "Hi {{trigger.body.name}}"}],
                {"type": "webhook", "apiKeys": [key["key"]["id"]]}, name="From n8n")
    flow_id = made["flow"]["id"]
    setup.cookies.clear()
    url = f"/api/v1/flows/{flow_id}/trigger"
    started = setup.post(url, headers={"X-API-Key": key["secret"]}, json={"to": "ali@example.com", "name": "Ali"})
    assert started.status_code == 202 and started.json()["runId"].startswith("fr_")
    assert flows.wait_idle()
    assert setup.mails[-1]["to"] == ["ali@example.com"] and setup.mails[-1]["subject"] == "Hi Ali"
    assert setup.post(url, headers={"X-API-Key": other["secret"]}, json={}).status_code == 404       # not this key's flow
    assert setup.post(url).status_code in (401, 403)
    assert setup.post(url, headers={"X-API-Key": key["secret"], "Content-Type": "application/json"}, content=b"[1]").status_code == 422
    assert setup.post(url, headers={"X-API-Key": key["secret"]}, content=b"x" * (flows.MAX_BODY + 1)).status_code == 413
    assert setup.put(f"/api/admin/flows/{flow_id}", headers=ADMIN_HEADERS, json={"enabled": False}).status_code == 200
    assert setup.post(url, headers={"X-API-Key": key["secret"]}, json={}).status_code == 409


def test_schedule_trigger_ticks(setup):
    made = make(setup, [{"id": "s1", "type": "email", "to": "boss@example.com", "subject": "Morning {{trigger.scheduledFor}}"}],
                {"type": "schedule", "recurrence": {"type": "daily", "time": "08:00"}, "timezone": "UTC"}, name="Morning")
    first = made["flow"]["nextRunAt"]
    assert first and first.startswith(("20",)) and "08:00" in first
    assert flows.tick(datetime.now(timezone.utc)) == 0                              # not due yet
    assert flows.tick(datetime.now(timezone.utc) + timedelta(days=2)) == 1
    assert flows.wait_idle()
    assert setup.mails[-1]["subject"].startswith("Morning ")
    again = setup.get("/api/admin/flows", headers=ADMIN_HEADERS).json()["flows"][0]
    assert again["nextRunAt"] > first and again["lastStatus"] == "success"


def test_bad_flows_rights_and_delete(setup):
    def bad(body):
        answer = setup.post("/api/admin/flows", headers=ADMIN_HEADERS, json={"name": "Bad one", "trigger": {"type": "manual"}, **body})
        assert answer.status_code == 422, answer.text
        return answer.json()["detail"]

    assert "Add at least one step" in bad({"steps": []})
    assert "choose one of" in bad({"steps": [{"type": "python"}]})
    assert "earlier Run report" in bad({"steps": [{"type": "email", "to": "a@b.co", "subject": "x", "attach": "s9"}]})
    assert "not an e-mail address" in bad({"steps": [{"type": "email", "to": "nobody", "subject": "x"}]})
    assert "API keys" in bad({"trigger": {"type": "webhook"}, "steps": [{"type": "email", "to": "a@b.co", "subject": "x"}]})
    assert "unique" in bad({"steps": [{"id": "a", "type": "email", "to": "a@b.co", "subject": "x"},
                                      {"id": "a", "type": "email", "to": "a@b.co", "subject": "y"}]})
    assert setup.get("/api/admin/flows", headers=token()).status_code in (401, 403)
    made = make(setup, [{"id": "s1", "type": "webhook", "url": setup.url}], name="To delete")
    flow_id = made["flow"]["id"]
    run_now(setup, flow_id)
    assert flows.secret_of(flow_id)
    assert setup.delete(f"/api/admin/flows/{flow_id}", headers=ADMIN_HEADERS).status_code == 200
    assert flows.secret_of(flow_id) == "" and flows.runs(flow_id) == []
    assert setup.get(f"/api/admin/flows/{flow_id}/runs", headers=ADMIN_HEADERS).status_code == 404


def test_templates_only_look_up():
    context = {"trigger": {"body": {"a": {"b": 5}, "list": [1, 2]}}, "steps": {}}
    assert flows.render("x={{ trigger.body.a.b }} y={{trigger.body.list.1}} z={{nope.x}}", context) == "x=5 y=2 z="
    assert flows.render("{{__class__}} {{trigger.body}}", context) == " "
    assert flows.compare("1,200", "greater", "999") and flows.compare("abc", "contains", "B") and flows.compare(" ", "is_empty", "")
