"""The three shared layers: events (publish / subscribe), background pools and outgoing calls."""
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import automations, background, events, flows  # noqa: E402
from test_workspace_and_server import ADMIN, client, token  # noqa: E402,F401


def test_a_failing_listener_does_not_stop_the_others():
    heard = []
    events.subscribe("broken", lambda event, data: 1 / 0)
    events.subscribe("good", lambda event, data: heard.append((event, data["x"])) or 1)
    try:
        told = events.publish("report.published", {"x": 7})
        assert told["broken"] == 0 and told["good"] == 1 and heard == [("report.published", 7)]
        assert {"automations", "flows"} <= set(told)                 # the built-in listeners are always there
    finally:
        events.unsubscribe("broken")
        events.unsubscribe("good")


def test_designer_runs_publish_nothing():
    heard = []
    events.subscribe("probe", lambda event, data: heard.append(event))
    try:
        events.run_event({"channel": "designer-preview", "status": "success"})
        events.run_event({"channel": "server", "status": "failed", "errorMessage": "boom", "reportId": "R1"})
        events.run_event({"channel": "analytics", "status": "success", "reportId": "DS1"})
        assert heard == ["report.run.failed", "dataset.refresh.succeeded"]
    finally:
        events.unsubscribe("probe")


def test_background_pool_counts_drops_and_survives_failures(monkeypatch):
    monkeypatch.setitem(background.POOLS, "test-pool", (1, 1))
    gate = threading.Event()
    assert background.submit("test-pool", gate.wait, 5) is not None            # running
    assert background.submit("test-pool", lambda: None) is not None            # waiting
    assert background.submit("test-pool", lambda: None) is None                # full: turned away
    gate.set()
    assert background.wait_idle("test-pool")
    assert background.submit("test-pool", lambda: 1 / 0) is not None                 # fails inside the worker
    assert background.wait_idle("test-pool")
    stats = background.stats()["test-pool"]
    assert (stats["dropped"], stats["failed"], stats["done"], stats["running"], stats["waiting"]) == (1, 1, 2, 0, 0)
    background.submit("test-pool", lambda: None)
    assert background.wait_idle("test-pool")                                   # the worker survived the failure


def test_stopping_drops_waiting_work_and_a_new_app_can_queue_again(monkeypatch):
    """shutdown() is called when an app stops; another app in the same process (tests, a reload) still gets workers."""
    monkeypatch.setitem(background.POOLS, "stop-pool", (1, 5))
    gate, ran = threading.Event(), []
    background.submit("stop-pool", gate.wait, 5)                               # running
    waiting = background.submit("stop-pool", ran.append, "late")               # waiting
    background.shutdown()
    gate.set()
    assert waiting.cancelled() and ran == []                                   # the waiting work was dropped
    assert background.submit("stop-pool", ran.append, "new") is not None       # a fresh pool
    assert background.wait_idle("stop-pool") and ran == ["new"]


def test_monitoring_shows_the_queues(client):  # noqa: F811
    state = client.get("/api/admin/monitoring", headers=token(ADMIN)).json()
    assert {"automations", "flows", "webhooks"} <= set(state["background"])
    assert state["background"]["flows"]["workers"] == 2


def test_a_restart_marks_its_unfinished_flow_runs(client):  # noqa: F811
    from backend.app.db import entities as ent
    from backend.app.db import model
    db = ent.get_entities()
    db.put(ent.FLOW_RUNS, {"runId": "fr_mine", "flowId": "fl_000000000001", "triggerType": "manual", "status": "running",
                           "startedAt": model.now(), "instance": flows.instance()})
    db.put(ent.FLOW_RUNS, {"runId": "fr_other", "flowId": "fl_000000000001", "triggerType": "manual", "status": "running",
                           "startedAt": model.now(), "instance": "another-server"})
    assert flows.recover() == 1
    assert db.get(ent.FLOW_RUNS, "fr_mine")["status"] == "failed"
    assert "did not finish" in db.get(ent.FLOW_RUNS, "fr_mine")["error"]
    assert db.get(ent.FLOW_RUNS, "fr_other")["status"] == "running"           # another instance may still run it


def test_the_retry_keeps_the_delivery_id(client, monkeypatch):  # noqa: F811
    """The receiver drops repeats by X-Reporting-Delivery: the retry must send the same id."""
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")
    monkeypatch.setattr(automations, "RETRY_SECONDS", 0)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen.append(self.headers["X-Reporting-Delivery"])
            self.send_response(500)
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        made = client.post("/api/admin/automations", headers=token(ADMIN), json={
            "name": "Retry check", "url": f"http://127.0.0.1:{server.server_address[1]}/h", "events": ["report.published"]}).json()
        automations.forget_cache()
        assert events.publish("report.published", {"reportId": "R1", "folder": ""})["automations"] == 1
        assert automations.wait_idle()
        time.sleep(0.05)
    finally:
        server.shutdown()
    assert len(seen) == 2 and seen[0] == seen[1]
    log = client.get(f"/api/admin/automations/{made['automation']['id']}/deliveries", headers=token(ADMIN)).json()["deliveries"]
    assert sorted(row["attempts"] for row in log) == [1, 2]


@pytest.mark.parametrize("module", ["delivery", "monitoring", "webhooks"])
def test_one_way_out(module):
    """No module keeps its own redirect handler any more: outgoing calls go through security/outbound.py."""
    source = {"delivery": "backend/app/jobs/delivery.py", "monitoring": "backend/app/monitoring.py",
              "webhooks": "backend/app/security/webhooks.py"}[module]
    text = (Path(__file__).resolve().parent.parent / source).read_text(encoding="utf-8")
    assert "HTTPRedirectHandler" not in text and "build_opener" not in text
