"""Scale: several instances sharing one system database — heartbeats, leases, the shared queue of background runs,
"deliver later" tickets any instance can answer, date-sliced exports, incremental dataset refresh and Admin → Capacity."""
import json
import sys
from datetime import date
from pathlib import Path

import pytest
from starlette.requests import Request
from starlette.responses import Response

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN_HEADERS  # noqa: E402
from test_workspace_and_server import client, setup_login  # noqa: E402,F401

from backend.app import cluster, slices  # noqa: E402
from backend.app.constants import SESSION_COOKIE  # noqa: E402
from backend.app.db import entities as ent  # noqa: E402
from backend.app.jobs import store  # noqa: E402
from backend.app.services import deliveries  # noqa: E402

OTHER = "other-host-1-abcd"


def _request(cookie: str = "session-a", path: str = "/api/v1/reports/R1/run") -> Request:
    scope = {"type": "http", "method": "POST", "path": path, "query_string": b"", "root_path": "",
             "headers": [(b"cookie", f"{SESSION_COOKIE}={cookie}".encode())], "server": ("test", 80), "scheme": "http"}
    return Request(scope)


def _as_other(monkeypatch):
    monkeypatch.setattr(cluster, "INSTANCE_ID", OTHER)


def _beat_other(seen_ms: int, role: str = "all"):
    ent.get_entities().put(ent.SERVICE_INSTANCES, {"instanceId": OTHER, "name": "other", "role": role, "seenAt": seen_ms, "stats": {}})


# ---------------------------------------------------------------- the database primitive and leases
def test_insert_adds_a_row_only_once(client):
    db = ent.get_entities()
    row = {"name": "demo", "holder": "a", "until": 1}
    assert db.insert(ent.LEASES, row) is True
    assert db.insert(ent.LEASES, {**row, "holder": "b"}) is False
    assert db.get(ent.LEASES, "demo")["holder"] == "a"


def test_one_instance_holds_a_lease_until_it_stops(client, monkeypatch):
    assert cluster.lease("job", 60) is True
    mine = cluster.INSTANCE_ID
    cluster.beat()
    _as_other(monkeypatch)
    assert cluster.lease("job", 60) is False                      # held and its holder is alive
    monkeypatch.setattr(cluster, "INSTANCE_ID", mine)
    ent.get_entities().delete(ent.SERVICE_INSTANCES, mine)         # the holder stops (no heartbeat any more)
    _as_other(monkeypatch)
    assert cluster.lease("job", 60) is True and cluster.holder("job") == OTHER


def test_heartbeats_show_alive_and_stopped_instances(client):
    cluster.beat()
    _beat_other(cluster.now_ms() - 10 * 60 * 1000)
    rows = {row["instanceId"]: row for row in cluster.instances()}
    assert rows[cluster.INSTANCE_ID]["alive"] and rows[cluster.INSTANCE_ID]["self"]
    assert rows[OTHER]["alive"] is False and not cluster.others_alive()
    _beat_other(cluster.now_ms())
    assert cluster.others_alive()


def test_a_wrong_role_stops_the_start(monkeypatch):
    monkeypatch.setenv("REPORTING_ROLE", "boss")
    with pytest.raises(RuntimeError):
        cluster.role()
    monkeypatch.setenv("REPORTING_ROLE", "WEB")
    assert cluster.role() == "web" and not cluster.runs_work()


# ---------------------------------------------------------------- deliver later: any instance answers
def test_a_download_made_on_one_instance_is_collected_from_another(client, monkeypatch):
    made = deliveries.Deliveries(workers=2)
    made.inline = True
    answer = made.submit(_request(), lambda: Response(b"a,b\n1,2\n", media_type="text/csv",
                                                      headers={"content-disposition": 'attachment; filename="r1.csv"'}))
    ident = json.loads(answer.body)["delivery"]["id"]
    cluster.beat()
    elsewhere = deliveries.Deliveries(workers=2)                   # another process: nothing in its memory
    _as_other(monkeypatch)
    item = elsewhere.find(_request(), ident)
    assert item["status"] == "ready" and item["filename"] == "r1.csv"
    served = elsewhere.file(_request(), ident)
    assert Path(served.path).read_bytes() == b"a,b\n1,2\n"
    with pytest.raises(Exception) as other_caller:
        elsewhere.find(_request("session-b"), ident)
    assert getattr(other_caller.value, "status_code", 0) == 404    # still only the caller who asked
    assert [d["id"] for d in elsewhere.mine(_request())] == [ident]
    assert elsewhere.forget(_request(), ident)["deleted"] == ident and not Path(served.path).exists()


def test_a_download_left_by_a_stopped_instance_fails_instead_of_waiting(client, monkeypatch):
    _beat_other(cluster.now_ms() - 10 * 60 * 1000)
    ent.get_entities().put(ent.DELIVERY_TICKETS, {"id": "t1", "owner": deliveries.caller_key(_request()), "status": "running",
                                                  "instanceId": OTHER, "createdAt": "2026-12-03T10:00:00+00:00"})
    item = deliveries.Deliveries(workers=2).find(_request(), "t1")
    assert item["status"] == "failed" and "stopped" in item["error"]


# ---------------------------------------------------------------- the shared queue of background runs
def _runner(client):
    runner = client.app.state.ctx.job_runner
    runner.inline = True
    return runner


def test_a_web_instance_queues_and_a_worker_makes_the_run(client, monkeypatch):
    assert setup_login(client).status_code == 200
    runner = _runner(client)
    monkeypatch.setenv("REPORTING_ROLE", "web")
    run = client.post("/api/server/reports/R1/background", json={"format": "csv"}).json()["run"]
    assert run["status"] == "queued"                                 # nobody here makes it
    assert [row["runId"] for row in ent.get_entities().find(ent.WORK_QUEUE)] == [run["id"]]
    monkeypatch.setenv("REPORTING_ROLE", "worker")
    _as_other(monkeypatch)
    assert runner.take() == 1
    done = next(r for r in store.load_runs() if r["id"] == run["id"])
    assert done["status"] == "success" and done["file"]
    assert ent.get_entities().find(ent.WORK_QUEUE) == [] and ent.get_entities().find(ent.WORK_RUNNING) == []
    assert runner.take() == 0                                        # taken once only


def test_a_worker_finds_a_report_another_instance_just_published(client, monkeypatch):
    """A worker gets no web requests: it reloads the report list itself instead of failing the run."""
    from backend.app.storage.store import get_store
    assert setup_login(client).status_code == 200
    ctx = client.app.state.ctx
    runner = _runner(client)
    monkeypatch.setenv("REPORTING_ROLE", "web")
    run = client.post("/api/server/reports/R1/background", json={"format": "csv"}).json()["run"]
    ctx.reports_by_id.clear()                                          # this worker started before R1 was published
    get_store().write_json("meta/repository-revision.json", {"revision": "published-elsewhere", "at": ""})
    monkeypatch.setenv("REPORTING_ROLE", "worker")
    _as_other(monkeypatch)
    assert runner.take() == 1
    done = next(r for r in store.load_runs() if r["id"] == run["id"])
    assert done["status"] == "success", done["error"]
    assert ctx.reports_by_id.find("R1", None) is not None


def test_parameter_values_travel_sealed_with_the_secrets_key(client, monkeypatch):
    monkeypatch.setenv("REPORTING_SECRETS_KEY", "a-passphrase-that-is-at-least-32-characters-long")
    runner = _runner(client)
    run = {"id": "run-sealed", "parameters": {"Account": "PK12-3456"}, "_sensitive": ["Account"]}
    assert runner._queue(run) is True
    row = ent.get_entities().get(ent.WORK_QUEUE, "run-sealed")
    assert set(row["payload"]) == {"sealed"} and "PK12-3456" not in json.dumps(row) and not row.get("onlyOn")
    assert runner._open(row)["parameters"] == {"Account": "PK12-3456"}


def test_without_a_key_sensitive_values_never_reach_the_database(client, monkeypatch):
    monkeypatch.delenv("REPORTING_SECRETS_KEY", raising=False)
    runner = _runner(client)
    assert runner._queue({"id": "run-here", "parameters": {"Account": "PK12-3456"}, "_sensitive": ["Account"]}) is False
    row = ent.get_entities().get(ent.WORK_QUEUE, "run-here")
    assert row["payload"] == {"here": True} and row["onlyOn"] == cluster.INSTANCE_ID
    assert "PK12-3456" not in json.dumps(row)
    runner._local.clear()


def test_runs_of_a_stopped_instance_are_failed_and_live_ones_left_alone(client):
    assert setup_login(client).status_code == 200
    runner = _runner(client)
    cluster.beat()
    base = {"jobId": "", "jobLabel": "", "kind": "background", "reportId": "R1", "folder": "", "title": "R1", "format": "csv",
            "parameters": {}, "owner": "admin", "queuedAt": "2020-01-01T00:00:00.000+00:00", "startedAt": "2020-01-01T00:00:01.000+00:00",
            "finishedAt": "", "rowCount": 0, "error": "", "file": "", "size": 0, "email": ""}
    store.save_run({**base, "id": "run-20200101000000-aaaaaaa1", "status": "running"})
    store.save_run({**base, "id": "run-20200101000000-aaaaaaa2", "status": "running"})
    db = ent.get_entities()
    db.put(ent.WORK_RUNNING, {"runId": "run-20200101000000-aaaaaaa1", "instanceId": "gone-1", "startedAt": 1})
    db.put(ent.WORK_RUNNING, {"runId": "run-20200101000000-aaaaaaa2", "instanceId": cluster.INSTANCE_ID, "startedAt": 1})
    assert runner.recover() == 1
    status = {r["id"]: r["status"] for r in store.load_runs()}
    assert status["run-20200101000000-aaaaaaa1"] == "failed" and status["run-20200101000000-aaaaaaa2"] == "running"


# ---------------------------------------------------------------- years of data: slices
def test_slices_cover_the_range_once_inclusive_and_exclusive():
    assert slices.windows("2024-01-15", "2024-03-10", "month") == [
        (date(2024, 1, 15), date(2024, 1, 31)), (date(2024, 2, 1), date(2024, 2, 29)), (date(2024, 3, 1), date(2024, 3, 10))]
    assert slices.windows("2024-01-15", "2024-03-10", "month", "exclusive") == [
        (date(2024, 1, 15), date(2024, 2, 1)), (date(2024, 2, 1), date(2024, 3, 1)), (date(2024, 3, 1), date(2024, 3, 10))]
    assert len(slices.windows("2015-01-01", "2024-12-31", "year")) == 10
    assert slices.windows("2024-05-01", "2024-05-20", "month") == [(date(2024, 5, 1), date(2024, 5, 20))]
    weeks = slices.windows("2024-01-03", "2024-01-20", "week")                  # Wednesday to a Saturday
    assert weeks[0] == (date(2024, 1, 3), date(2024, 1, 7)) and weeks[1][0] == date(2024, 1, 8)


def test_a_sliced_export_reads_one_slice_at_a_time():
    asked = []

    def read(values):
        asked.append((values["From"], values["To"]))
        return iter([{"day": values["From"]}])
    rows = slices.sliced(read, {"From": date(2023, 1, 1), "To": date(2023, 12, 31), "Branch": "KHI"},
                         {"from": "From", "to": "To", "toIs": "inclusive", "size": "month"})
    assert asked == []                                               # nothing read before the file asks for it
    assert len(list(rows)) == 12 and len(asked) == 12 and asked[-1] == (date(2023, 12, 1), date(2023, 12, 31))
    assert slices.sliced(read, {"From": date(2023, 1, 1), "To": date(2023, 1, 9)},
                         {"from": "From", "to": "To", "toIs": "inclusive", "size": "month"}) is None


def test_the_slice_setting_is_checked():
    params = [{"name": "From", "type": "date"}, {"name": "To", "type": "date"}, {"name": "Branch", "type": "string"}]
    assert slices.clean({"from": "From", "to": "To"}, params) == {"from": "From", "to": "To", "toIs": "inclusive", "size": "month"}
    assert slices.clean(None, params) is None
    for bad in ({"from": "From", "to": "Branch"}, {"from": "From", "to": "From"}, {"from": "From", "to": "To", "size": "hour"}):
        with pytest.raises(ValueError):
            slices.clean(bad, params)


# ---------------------------------------------------------------- years of data: incremental dataset refresh
def test_incremental_setting_needs_the_parameter_in_the_query():
    from backend.app.analytics import importer
    good = importer.clean_incremental({"column": "updatedAt", "start": "2015-01-01", "key": "id"}, "SELECT * FROM t WHERE updated_at >= $P{since}")
    assert good == {"column": "updatedAt", "parameter": "since", "type": "date", "start": "2015-01-01", "key": "id"}
    with pytest.raises(ValueError, match=r"\$P\{since\}"):
        importer.clean_incremental({"column": "updatedAt", "start": "2015-01-01"}, "SELECT * FROM t")
    with pytest.raises(ValueError):
        importer.clean_incremental({"column": "updatedAt", "start": "yesterday"}, "WHERE x >= $P{since}")


def test_new_records_replace_old_ones_with_the_same_key(tmp_path):
    from backend.app.analytics import importer
    old, new, target = tmp_path / "old.parquet", tmp_path / "new.parquet", tmp_path / "merged.parquet"
    importer.write_parquet(iter([{"id": 1, "amount": 10, "day": "2024-01-01"}, {"id": 2, "amount": 20, "day": "2024-01-02"}]), old, 100)
    importer.write_parquet(iter([{"id": 2, "amount": 25, "day": "2024-01-02"}, {"id": 3, "amount": 30, "day": "2024-01-03"}]), new, 100)
    assert str(importer.watermark(old, "day")) == "2024-01-02" and importer.watermark(old, "missing") is None
    assert importer.merge_files(old, new, target, "id") == 3
    con = importer.connect()
    try:
        rows = con.execute(f"SELECT id, amount FROM read_parquet({importer.quote_path(target)}) ORDER BY id").fetchall()
    finally:
        con.close()
    assert rows == [(1, 10), (2, 25), (3, 30)]
    assert importer.merge_files(old, new, tmp_path / "all.parquet", "") == 4    # no key: added


# ---------------------------------------------------------------- Admin → Capacity and alerts
def test_capacity_shows_instances_and_plans_for_a_thousand_people(client):
    cluster.beat()
    data = client.get("/api/admin/cluster?people=1000", headers=ADMIN_HEADERS).json()
    assert any(item["self"] and item["alive"] and item["sharesExportFolder"] for item in data["instances"])
    assert data["plan"]["web"] == 14 and data["plan"]["workers"] == 4 and data["plan"]["total"] == 18
    assert any("files backend" in item for item in data["warnings"])          # the tests use the files backend
    assert client.get("/api/admin/cluster").status_code in (401, 403)
    from backend.app.routers.cluster_capacity import plan
    assert plan(40, 2)["total"] == 1


def test_a_long_queue_and_a_stopped_instance_raise_alerts(client):
    from backend.app import monitoring
    moment = cluster.now_ms()
    ent.get_entities().put(ent.WORK_QUEUE, {"runId": "old-run", "queuedAt": moment - 20 * 60 * 1000, "queuedBy": "x", "payload": {"plain": {}}})
    _beat_other(moment - 5 * 60 * 1000)
    found = monitoring.cluster_alerts(moment)
    assert "queue_backlog" in found and "instance_gone" in found and "other" in found["instance_gone"]["summary"]


def test_an_incremental_refresh_reads_only_new_records_and_a_full_one_reads_all(client, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from backend.app.analytics import importer, settings
    monkeypatch.setattr(settings, "directory", lambda: tmp_path)
    source = [{"id": 1, "day": date(2024, 1, 1)}, {"id": 2, "day": date(2024, 1, 2)}]
    asked = []

    def rows(definition, values, _connection, **_options):
        asked.append(values["since"])
        return iter([row for row in source if row["day"] >= values["since"]])
    ctx = SimpleNamespace(iter_report_rows=rows)
    dataset = {"id": "ds_0123456789ab", "name": "Orders", "connectionId": "c", "queryLanguage": "sql",
               "querySource": "SELECT * FROM orders WHERE day >= $P{since}", "collection": "",
               "incremental": {"column": "day", "parameter": "since", "type": "date", "start": "2020-01-01", "key": "id"}}
    monkeypatch.setattr(importer, "definition_of", lambda item, parameters=None: SimpleNamespace(connection_id="c"))
    first = importer.run_import(ctx, dataset)
    assert first["rowCount"] == 2 and "incremental" not in first and asked == [date(2020, 1, 1)]
    source.append({"id": 3, "day": date(2024, 1, 3)})
    second = importer.run_import(ctx, {**dataset, "file": first["file"], "rowCount": 2})
    assert asked[-1] == date(2024, 1, 2)                                     # from the largest day already imported
    assert second["rowCount"] == 3 and second["incremental"] == {"added": 2, "since": "2024-01-02"}   # day 2 read again, replaced
    full = importer.run_import(ctx, {**dataset, "file": second["file"]}, full=True)
    assert asked[-1] == date(2020, 1, 1) and full["rowCount"] == 3


def test_a_report_keeps_its_slice_setting():
    from backend.app.definitions import _dynamic_report
    definition = _dynamic_report({
        "id": "SLICED", "title": "Sliced", "connectionId": "c", "queryLanguage": "sql", "folder": "General",
        "querySource": "SELECT * FROM t WHERE d >= $P{From} AND d <= $P{To}", "columns": ["d"],
        "parameters": [{"name": "From", "type": "date"}, {"name": "To", "type": "date"}],
        "exportSlices": {"from": "From", "to": "To", "toIs": "inclusive", "size": "year"}})
    assert slices.config(definition) == {"from": "From", "to": "To", "toIs": "inclusive", "size": "year"}
