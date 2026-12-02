"""Automations: signed webhooks for n8n / Zapier / an own server, with events, folders, a test call and a delivery log."""
import hashlib
import hmac
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import automations  # noqa: E402
from test_workspace_and_server import ADMIN, client, draft, token  # noqa: E402,F401

ADMIN_HEADERS = token(ADMIN)


@pytest.fixture
def receiver(monkeypatch):
    """A small HTTP server on 127.0.0.1 that keeps every call it gets."""
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")
    monkeypatch.setattr(automations, "RETRY_SECONDS", 0)
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - the http.server name
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append({"headers": dict(self.headers), "body": body, "path": self.path})
            self.send_response(500 if self.path == "/fail" else 200)
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    automations.forget_cache()
    yield f"http://127.0.0.1:{server.server_address[1]}", calls
    automations.wait_idle()
    server.shutdown()
    automations.forget_cache()


def signed(call, secret):
    stamp = call["headers"]["X-Reporting-Timestamp"]
    expected = "sha256=" + hmac.new(secret.encode(), stamp.encode() + b"." + call["body"], hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, call["headers"]["X-Reporting-Signature"])


def events(calls):
    return [json.loads(c["body"])["event"] for c in calls]


def create(client, url, **extra):
    body = {"name": "n8n reports", "url": url, "events": ["report.run.succeeded", "report.run.failed", "report.published"], **extra}
    answer = client.post("/api/admin/automations", headers=ADMIN_HEADERS, json=body)
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_create_list_test_call_and_secret_shown_once(client, receiver):
    url, calls = receiver
    made = create(client, url + "/hook")
    secret = made["secret"]
    assert secret.startswith("whsec_")
    listed = client.get("/api/admin/automations", headers=ADMIN_HEADERS).json()
    assert secret not in json.dumps(listed)
    assert {e["name"] for e in listed["events"]} >= {"report.run.failed", "report.published", "alert.raised"}
    automation_id = made["automation"]["id"]

    tested = client.post(f"/api/admin/automations/{automation_id}/test", headers=ADMIN_HEADERS).json()
    assert tested["ok"] is True and tested["result"] == "HTTP 200"
    call = calls[-1]
    assert call["headers"]["X-Reporting-Event"] == "automation.test" and call["headers"]["X-Reporting-Delivery"].startswith("dlv_")
    assert signed(call, secret)
    log = client.get(f"/api/admin/automations/{automation_id}/deliveries", headers=ADMIN_HEADERS).json()["deliveries"]
    assert log[0]["status"] == "sent" and log[0]["eventName"] == "automation.test"

    # a new secret: the old one no longer signs
    fresh = client.post(f"/api/admin/automations/{automation_id}/secret", headers=ADMIN_HEADERS).json()["secret"]
    client.post(f"/api/admin/automations/{automation_id}/test", headers=ADMIN_HEADERS)
    assert signed(calls[-1], fresh) and not signed(calls[-1], secret)


def test_runs_and_publish_send_events_with_no_parameter_values(client, receiver):
    url, calls = receiver
    create(client, url + "/hook")
    assert client.get("/generate/R1.csv", headers=ADMIN_HEADERS).status_code == 200
    assert client.get("/generate/R1.csv?Secret=secret-value", headers=ADMIN_HEADERS).status_code == 422   # a failed run
    assert client.put("/api/admin/workspace/D9?create=true", headers=token(), json=draft("D9")).status_code == 200
    assert client.post("/api/admin/workspace/D9/publish", headers=token(), json={}).status_code == 200
    assert automations.wait_idle()
    got = events(calls)
    assert {"report.run.succeeded", "report.run.failed", "report.published"} <= set(got)
    run = next(json.loads(c["body"]) for c in calls if json.loads(c["body"])["event"] == "report.run.succeeded")
    assert run["data"]["reportId"] == "R1" and run["data"]["folder"] == "General" and run["id"].startswith("evt_")
    bodies = [json.loads(c["body"]) for c in calls]
    assert "secret-value" not in json.dumps(bodies) and not any("parameters" in b["data"] for b in bodies)
    published = next(json.loads(c["body"]) for c in calls if json.loads(c["body"])["event"] == "report.published")
    assert published["data"]["reportId"] == "D9" and published["data"]["folder"] == "Mine"


def test_folders_disabled_and_failed_calls(client, receiver):
    url, calls = receiver
    other = create(client, url + "/other", name="Only Finance", folders=["Finance"])
    off = create(client, url + "/off", name="Switched off", enabled=False)
    failing = create(client, url + "/fail", name="Failing", events=["report.run.succeeded"])
    assert client.get("/generate/R1.csv", headers=ADMIN_HEADERS).status_code == 200
    assert automations.wait_idle()
    paths = [c["path"] for c in calls]
    assert "/other" not in paths and "/off" not in paths      # R1 is in General; the second one is off
    assert paths.count("/fail") == 2                          # one retry
    log = client.get(f"/api/admin/automations/{failing['automation']['id']}/deliveries", headers=ADMIN_HEADERS).json()["deliveries"]
    assert [row["status"] for row in log] == ["failed", "failed"] and log[0]["result"] == "HTTP 500"
    listed = {a["id"]: a for a in client.get("/api/admin/automations", headers=ADMIN_HEADERS).json()["automations"]}
    assert listed[failing["automation"]["id"]]["lastStatus"] == "failed"
    assert listed[other["automation"]["id"]]["folders"] == ["Finance"] and listed[off["automation"]["id"]]["enabled"] is False


def test_bad_input_rights_and_delete(client, receiver, monkeypatch):
    url, _calls = receiver
    bad = client.post("/api/admin/automations", headers=ADMIN_HEADERS, json={"name": "x1", "url": url, "events": ["nope"]})
    assert bad.status_code == 422 and "Choose at least one event" in bad.text
    assert client.post("/api/admin/automations", headers=ADMIN_HEADERS,
                       json={"name": "x2", "url": "ftp://example.com", "events": ["report.published"]}).status_code == 422
    monkeypatch.delenv("REPORTING_WEBHOOK_ALLOW_PRIVATE")
    internal = client.post("/api/admin/automations", headers=ADMIN_HEADERS, json={"name": "x3", "url": url, "events": ["report.published"]})
    assert internal.status_code == 422 and "internal address" in internal.text
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")
    made = create(client, url)
    assert client.post("/api/admin/automations", headers=ADMIN_HEADERS,
                       json={"name": "N8N REPORTS", "url": url, "events": ["report.published"]}).status_code == 409
    # the designer token is not an administrator
    assert client.get("/api/admin/automations", headers=token()).status_code in (401, 403)
    automation_id = made["automation"]["id"]
    assert automations.secret_of(automation_id)
    assert client.delete(f"/api/admin/automations/{automation_id}", headers=ADMIN_HEADERS).status_code == 200
    assert automations.secret_of(automation_id) == ""
    assert client.get(f"/api/admin/automations/{automation_id}/deliveries", headers=ADMIN_HEADERS).status_code == 404
