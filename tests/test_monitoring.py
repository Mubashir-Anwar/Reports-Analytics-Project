"""Monitoring: metrics of report runs, schedules and refreshes; system database check; memory; alerts; /metrics."""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import monitoring  # noqa: E402
from test_access_rights import ADMIN_HEADERS  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401


def run(channel="runner", status="success", ms=200, source="sales", report="R1", error=""):
    return {"channel": channel, "status": status, "durationMs": ms, "dataSource": source, "reportId": report, "errorMessage": error}


class Gate:
    def __init__(self):
        self.rejected = 0

    def stats(self):
        return {"limit": 4, "running": 1, "waiting": 0, "rejectedBusy": self.rejected, "rejectedPerCaller": 0}


def fresh_monitor(monkeypatch, **env):
    for name in [n for n in dict(__import__("os").environ) if n.startswith("REPORTING_ALERT")]:
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, str(value))
    audits = []
    ctx = SimpleNamespace(run_gate=Gate(), audit_event=lambda *args, **kwargs: audits.append(args))
    metrics = monitoring.Metrics()
    monkeypatch.setattr(monitoring, "check_system_db", lambda: (True, 0.01, ""))
    monkeypatch.setattr(monitoring, "memory_used", lambda: 100 * 1_048_576)
    monkeypatch.setattr(monitoring, "memory_limit", lambda: (1000 * 1_048_576, "test"))
    return monitoring.Monitor(ctx, metrics), metrics, audits


def test_rules_fire_and_resolve(monkeypatch):
    monitor, metrics, audits = fresh_monitor(monkeypatch)
    assert monitor.check() == {}
    metrics.observe_run(run("schedule", "failed", report="Daily", error="no rows"))
    metrics.observe_run(run("analytics", "failed", report="dataset:ds1", error="timeout"))
    for _ in range(3):
        metrics.observe_run(run("server", "failed", source="erp", error="connection refused"))
    metrics.note("schedule_email", "Daily: not sent: SMTP down")
    sent = []
    firing = monitor.check(sender=lambda *args: sent.append(args))
    assert {"schedule_failed", "refresh_failed", "source_failing"} <= set(firing)
    assert "1 scheduled run(s) failed and 1 e-mail" in firing["schedule_failed"]["summary"]
    assert "erp (3)" in firing["source_failing"]["summary"]
    assert [a[1] for a in audits].count("alert.firing") == len(firing)
    assert monitor.check() == firing and [a[1] for a in audits].count("alert.firing") == len(firing)   # not repeated at once
    metrics.recent.clear()
    metrics.notes.clear()
    assert monitor.check() == {}
    assert {"alert.resolved"} == {a[1] for a in audits} - {"alert.firing"}
    assert monitor.state()["history"][0]["state"] == "resolved"


def test_database_memory_slow_failing_and_busy(monkeypatch):
    monitor, metrics, _ = fresh_monitor(monkeypatch, REPORTING_ALERT_REPORT_P95_SECONDS=5)
    monkeypatch.setattr(monitoring, "check_system_db", lambda: (False, 3.0, "OperationalError: could not connect"))
    assert "system_db_down" not in monitor.check()              # one failed check is not enough
    assert "system_db_down" in monitor.check()
    monkeypatch.setattr(monitoring, "memory_used", lambda: 900 * 1_048_576)
    for index in range(12):
        metrics.observe_run(run("api", "failed" if index < 4 else "success", ms=9000))
    monitor.ctx.run_gate.rejected = 15
    firing = monitor.check()
    assert {"system_db_down", "memory_high", "reports_slow", "reports_failing", "server_busy"} <= set(firing)
    assert "90%" in firing["memory_high"]["summary"]
    assert "4 of 12" in firing["reports_failing"]["summary"]
    assert "server_busy" not in monitor.check()                 # no new rejections since the last check


def test_rule_set_to_zero_is_off(monkeypatch):
    monitor, metrics, _ = fresh_monitor(monkeypatch, REPORTING_ALERT_SCHEDULE_FAILURES=0, REPORTING_ALERT_SOURCE_FAILURES=0)
    for _ in range(5):
        metrics.observe_run(run("schedule", "failed"))
    assert "schedule_failed" not in monitor.check() and "source_failing" not in monitor.check()


def test_prometheus_text(monkeypatch):
    monitor, metrics, _ = fresh_monitor(monkeypatch)
    metrics.observe_run(run("runner", "success", ms=300))
    metrics.observe_run(run("runner", "failed", ms=40_000))
    metrics.observe_run(run("schedule", "failed", ms=None))
    monitor.check()
    text = monitoring.prometheus(monitor, metrics)
    assert 'reporting_report_runs_total{channel="runner",status="failed"} 1' in text
    assert 'reporting_report_duration_seconds_bucket{channel="runner",le="0.5"} 1' in text
    assert 'reporting_report_duration_seconds_bucket{channel="runner",le="+Inf"} 2' in text
    assert "reporting_schedule_failures_total 1" in text
    assert "reporting_system_db_up 1" in text
    assert 'reporting_alert_firing{alert="schedule_failed",severity="critical"} 1' in text
    for line in text.splitlines():                       # every line is a comment or "name{labels} number"
        assert line.startswith("#") or float(line.rsplit(" ", 1)[1]) is not None


def test_webhook_and_email(monkeypatch):
    received = []

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_args):
            pass
    server = HTTPServer(("127.0.0.1", 0), Hook)
    threading.Thread(target=server.handle_request, daemon=True).start()
    monkeypatch.setenv("REPORTING_ALERT_WEBHOOK_URL", f"http://127.0.0.1:{server.server_port}/hook")
    monkeypatch.setenv("REPORTING_ALERT_EMAIL", "ops@example.com")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "reports@example.com")
    mails = []
    done = monitoring.notify("schedule_failed", "firing", {"severity": "critical", "summary": "1 failed", "detail": ["Daily: x"]},
                             sender=lambda to, subject, text: mails.append((to, subject, text)))
    server.server_close()
    assert done == ["e-mail to 1", "webhook sent"]
    assert mails[0][0] == ["ops@example.com"] and mails[0][1].startswith("[ALERT]") and "Daily: x" in mails[0][2]
    assert received[0]["alert"] == "schedule_failed" and received[0]["state"] == "firing" and received[0]["text"].startswith("[ALERT]")
    monkeypatch.setenv("REPORTING_ALERT_WEBHOOK_URL", "ftp://x")
    monkeypatch.delenv("REPORTING_ALERT_EMAIL")
    assert monitoring.notify("x", "firing", {"summary": "s"}) == ["webhook not sent: ValueError"]


def test_memory_numbers_are_real():
    assert monitoring.memory_used() > 1_000_000
    limit, source = monitoring.memory_limit()
    assert limit > monitoring.memory_used() and source != "unknown"


def test_runs_through_the_service_are_counted(client, monkeypatch):  # noqa: F811
    before = sum(n for (c, _s), n in monitoring.METRICS.snapshot()["runs"].items())
    from backend.app.services import records
    records.log_run(SimpleNamespace(sensitive_parameters=lambda _d: set()), channel="runner", actor="a", actor_type="user",
                    status="success", started_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc), duration_ms=5)
    assert sum(n for (c, _s), n in monitoring.METRICS.snapshot()["runs"].items()) == before + 1


def test_metrics_endpoint_and_admin_page(client, monkeypatch):  # noqa: F811
    assert client.get("/metrics").status_code == 401
    monkeypatch.setenv("REPORTING_METRICS_TOKEN", "m-token-0123456789")
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    answer = client.get("/metrics", headers={"Authorization": "Bearer m-token-0123456789"})
    assert answer.status_code == 200 and "reporting_info{" in answer.text and answer.headers["content-type"].startswith("text/plain")
    assert client.get("/metrics", headers=ADMIN_HEADERS).status_code == 200
    assert client.get("/api/admin/monitoring").status_code in (401, 403)
    state = client.post("/api/admin/monitoring/check", headers=ADMIN_HEADERS).json()
    assert state["systemDb"]["up"] is True and state["memory"]["used"] > 0
    assert {rule["id"] for rule in state["rules"]} >= {"schedule_failed", "refresh_failed", "system_db_down", "memory_high", "reports_slow"}
    monkeypatch.delenv("REPORTING_ALERT_EMAIL", raising=False)
    monkeypatch.delenv("REPORTING_ALERT_WEBHOOK_URL", raising=False)
    assert client.post("/api/admin/monitoring/test", headers=ADMIN_HEADERS).status_code == 409


def test_monitor_thread_starts_and_stops(monkeypatch):
    monitor, metrics, _ = fresh_monitor(monkeypatch, REPORTING_ALERT_CHECK_SECONDS=5)
    monitor.start()
    deadline = time.time() + 5
    while not metrics.db["checks"] and time.time() < deadline:
        time.sleep(0.05)
    monitor.stop()
    assert metrics.db["checks"] >= 1


@pytest.mark.parametrize("values,share,expected", [([], 0.95, None), ([1.0], 0.95, 1.0), ([float(i) for i in range(1, 101)], 0.95, 95.0)])
def test_percentile(values, share, expected):
    assert monitoring.percentile(values, share) == expected
