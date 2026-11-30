"""Regression: the scheduler in the situations that go wrong in production.

Each test drives the real service (API → scheduler tick → run → run log → monitoring alert):
a service that was down for days, an owner who lost a right, a report taken off the server, an e-mail server that does
not answer, a one-time schedule, pause/resume, and two ticks at the same moment.
"""
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.jobs import mailer, store  # noqa: E402
from test_access_rights import ADMIN_HEADERS, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client, setup_login  # noqa: E402,F401

UTC = timezone.utc
DAILY = {"reportId": "R1", "format": "csv", "label": "Daily R1", "recurrence": {"type": "daily", "time": "08:00"}, "timezone": "UTC"}


def runner_of(client):  # noqa: F811
    runner = client.app.state.ctx.job_runner
    runner.inline = True
    return runner


def new_schedule(client, **extra):  # noqa: F811
    created = client.post("/api/server/schedules", json={**DAILY, **extra})
    assert created.status_code == 200, created.text
    return created.json()["schedule"]


def runs_of(client, job_id):  # noqa: F811
    return client.get(f"/api/server/runs?jobId={job_id}").json()["runs"]


def alerts(client):  # noqa: F811
    client.app.state.ctx.monitor.check(sender=lambda *_a: None)
    return client.app.state.ctx.monitor.state()["alerts"]


def test_a_service_that_was_down_for_days_runs_a_missed_schedule_once(client):  # noqa: F811
    runner = runner_of(client)
    assert setup_login(client).status_code == 200
    job = new_schedule(client)
    later = datetime.now(UTC) + timedelta(days=5)
    assert len(runner.tick(later)) == 1                     # five missed mornings: one run, not five
    assert runner.tick(later) == []
    listed = client.get("/api/server/schedules").json()["schedules"][0]
    assert datetime.fromisoformat(listed["nextRunAt"]) > later   # the next time is after the restart, not in the past
    assert [r["status"] for r in runs_of(client, job["id"])] == ["success"]


def test_an_owner_who_lost_the_right_gets_a_failed_run_and_an_alert(client):  # noqa: F811
    runner = runner_of(client)
    assert make_user(client, "sam", ["designer", "server", "runner"]).status_code == 200   # scheduling needs Designer
    sign_in(client, "sam")
    job = new_schedule(client, label="Sam's R1")
    assert client.put("/api/admin/users/sam", headers=ADMIN_HEADERS, json={"rights": ["runner"]}).status_code == 200
    [run] = runner.tick(datetime.now(UTC) + timedelta(days=1))
    assert run["status"] == "failed" and "owner may no longer run it" in run["error"] and not run["file"]
    firing = {a["id"]: a for a in alerts(client)}
    assert "schedule_failed" in firing and firing["schedule_failed"]["severity"] == "critical"
    assert any("R1" in line for line in firing["schedule_failed"]["detail"])
    assert job["id"] in {s["id"] for s in store.load_schedules()}     # the schedule stays; the owner can be fixed


def test_a_report_taken_off_the_server_fails_clearly_and_keeps_the_schedule(client):  # noqa: F811
    runner = runner_of(client)
    assert setup_login(client).status_code == 200
    job = new_schedule(client)
    assert client.request("DELETE", "/api/server/reports/R1", json={}).status_code == 200
    [run] = runner.tick(datetime.now(UTC) + timedelta(days=1))
    assert run["status"] == "failed" and "no longer published" in run["error"]
    listed = {s["id"]: s for s in client.get("/api/server/schedules").json()["schedules"]}
    assert listed[job["id"]]["lastRun"]["status"] == "failed"


def test_an_e_mail_server_that_does_not_answer_keeps_the_file_and_raises_an_alert(client, monkeypatch):  # noqa: F811
    runner = runner_of(client)
    monkeypatch.setattr(mailer, "configured", lambda: True)

    def down(*_a, **_k):
        raise ConnectionRefusedError("SMTP server does not answer")
    monkeypatch.setattr(mailer, "send", down)
    assert setup_login(client).status_code == 200
    job = new_schedule(client, email={"to": ["boss@example.com"]})
    [run] = runner.tick(datetime.now(UTC) + timedelta(days=1))
    assert run["status"] == "success" and run["file"]                     # the report itself is fine
    assert run["email"].startswith("not sent") and "does not answer" in run["email"]
    assert client.get(f"/api/server/runs/{run['id']}/file").status_code == 200
    firing = {a["id"]: a for a in alerts(client)}
    assert "schedule_failed" in firing and "e-mail" in firing["schedule_failed"]["summary"]
    assert runs_of(client, job["id"])[0]["email"].startswith("not sent")


def test_a_one_time_schedule_runs_once_and_switches_itself_off(client):  # noqa: F811
    runner = runner_of(client)
    assert setup_login(client).status_code == 200
    at = (datetime.now(UTC) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    job = new_schedule(client, recurrence={"type": "once", "at": at})
    assert runner.tick() == []                                        # not yet
    assert len(runner.tick(datetime.now(UTC) + timedelta(hours=3))) == 1
    assert runner.tick(datetime.now(UTC) + timedelta(days=30)) == []
    listed = {s["id"]: s for s in client.get("/api/server/schedules").json()["schedules"]}[job["id"]]
    assert listed["enabled"] is False and not listed["nextRunAt"]


def test_a_paused_schedule_does_not_catch_up_when_resumed(client):  # noqa: F811
    runner = runner_of(client)
    assert setup_login(client).status_code == 200
    job = new_schedule(client)
    assert client.post(f"/api/server/schedules/{job['id']}/enabled", json={"enabled": False}).status_code == 200
    assert runner.tick(datetime.now(UTC) + timedelta(days=3)) == []
    resumed = client.post(f"/api/server/schedules/{job['id']}/enabled", json={"enabled": True}).json()["schedule"]
    assert datetime.fromisoformat(resumed["nextRunAt"]) > datetime.now(UTC)   # from now on, nothing missed is run
    assert runner.tick() == []


def test_two_ticks_at_the_same_moment_start_one_run(client):  # noqa: F811
    runner = runner_of(client)
    assert setup_login(client).status_code == 200
    job = new_schedule(client)
    moment = datetime.now(UTC) + timedelta(days=1)
    started, gate = [], threading.Barrier(4)

    def tick():
        gate.wait()
        started.extend(runner.tick(moment))
    threads = [threading.Thread(target=tick) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(started) == 1 and len(runs_of(client, job["id"])) == 1


def test_a_restart_marks_unfinished_runs_failed_and_the_schedule_goes_on(client):  # noqa: F811
    runner = runner_of(client)
    assert setup_login(client).status_code == 200
    job = new_schedule(client)
    [run] = runner.tick(datetime.now(UTC) + timedelta(days=1))
    store.save_run({**run, "status": "running", "finishedAt": ""})     # the process stopped half-way
    runner._recover()                                                  # what start() does after a restart
    after = runs_of(client, job["id"])[0]
    assert after["status"] == "failed" and "restarted" in after["error"]
    assert len(runner.tick(datetime.now(UTC) + timedelta(days=2))) == 1
