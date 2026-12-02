"""Security round 4 (grey-box testing): what was found and is now closed.

1. Cloud metadata (SSRF): a user with the Report Server or Query right may add data sources. A ClickHouse /
   Elasticsearch source pointed at http://169.254.169.254 made the server fetch it and show the first line of the
   answer, and redirects were followed. Now link-local / metadata addresses are refused for data sources, webhooks,
   automations, flows and deliveries (even with REPORTING_WEBHOOK_ALLOW_PRIVATE=true), and redirects are not followed.
2. Flows started by another tool: the flow runs as an administrator, so an API key limited to one folder could have a
   flow run (and e-mail) reports of every folder. Now such a run may only run reports in the key's folders.
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import flows  # noqa: E402
from backend.app.connectors import sources  # noqa: E402
from backend.app.connectors.errors import ConnectorQueryError  # noqa: E402
from backend.app.jobs import mailer  # noqa: E402
from backend.app.security import outbound, webhooks  # noqa: E402
from test_access_rights import publish  # noqa: E402
from test_workspace_and_server import ADMIN, client, token  # noqa: E402,F401

ADMIN_HEADERS = token(ADMIN)


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data/", "http://[fe80::1]/", "http://metadata.google.internal/x",
                                 "http://[::ffff:169.254.169.254]/", "http://[fd00:ec2::254]/"])
def test_metadata_addresses_are_never_called(url, monkeypatch):
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")       # own-network tools allowed, metadata still not
    with pytest.raises(ValueError, match="metadata|link-local"):
        webhooks.check_url(url)
    with pytest.raises(ConnectorQueryError, match="metadata|link-local"):
        sources._http("GET", url, None, {}, 2)


def test_own_network_stays_allowed(monkeypatch):
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")
    assert webhooks.check_url("http://127.0.0.1:5678/webhook/x") == "http://127.0.0.1:5678/webhook/x"
    assert webhooks.check_url("http://10.0.0.5/hook")
    assert not outbound.is_metadata("10.1.2.3") and outbound.is_metadata("169.254.10.1")


def test_data_source_http_does_not_follow_redirects():
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/secret")
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(ConnectorQueryError):
            sources._http("GET", f"http://127.0.0.1:{server.server_address[1]}/start", None, {}, 3)
    finally:
        server.shutdown()
    assert hits == ["/start"]                                         # /secret was never asked for


def test_a_data_source_on_the_metadata_address_fails_its_test(client):
    answer = client.post("/api/admin/connections/test", headers=ADMIN_HEADERS,
                         json={"type": "elasticsearch", "uri": "elasticsearch://169.254.169.254:80", "database": ""})
    assert "metadata" in answer.text or "link-local" in answer.text, answer.text


def test_a_flow_started_by_a_key_runs_only_reports_in_its_folders(client, monkeypatch):
    publish(client, "HR1", "HR")
    publish(client, "G1", "General")
    sent = []
    monkeypatch.setattr(mailer, "configured", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, attachment=None: sent.append(attachment[0] if attachment else None))
    key = client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Portal", "folders": ["General"]}).json()
    flows.forget_cache()

    def flow(report_id, folder):
        made = client.post("/api/admin/flows", headers=ADMIN_HEADERS, json={
            "name": f"Send {report_id}", "trigger": {"type": "webhook", "apiKeys": [key["key"]["id"]]},
            "steps": [{"id": "s1", "type": "run_report", "reportId": report_id, "folder": folder, "format": "csv"},
                      {"id": "s2", "type": "email", "to": "{{trigger.body.to}}", "subject": "x", "attach": "s1"}]})
        assert made.status_code == 200, made.text
        return made.json()["flow"]["id"]

    def last_run(flow_id):
        assert flows.wait_idle()
        return client.get(f"/api/admin/flows/{flow_id}/runs", headers=ADMIN_HEADERS).json()["runs"][0]

    hr, general = flow("HR1", "HR"), flow("G1", "General")
    client.cookies.clear()
    headers = {"X-API-Key": key["secret"]}
    assert client.post(f"/api/v1/flows/{hr}/trigger", headers=headers, json={"to": "outside@example.com"}).status_code == 202
    run = last_run(hr)
    assert run["status"] == "failed" and "may not run reports in this folder" in run["error"]
    assert client.post(f"/api/v1/flows/{general}/trigger", headers=headers, json={"to": "ok@example.com"}).status_code == 202
    assert last_run(general)["status"] == "success"
    assert sent == ["G1.csv"]                                          # the HR file was never made or sent
    # an administrator may still run the HR flow by hand
    assert client.post(f"/api/admin/flows/{hr}/run", headers=ADMIN_HEADERS, json={"data": {"to": "boss@example.com"}}).status_code == 200
    assert last_run(hr)["status"] == "success"
