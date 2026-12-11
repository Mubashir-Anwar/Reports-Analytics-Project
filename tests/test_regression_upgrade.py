"""Regression: the whole service on a system database left by the first release (schema version 1).

The web service itself starts on the old database (not only the upgrade functions): it takes the upgrade backup,
upgrades, keeps the old run log, and then sign-in, rights, publishing, report runs and the scheduler work on the
upgraded tables. A second start takes no new backup and changes nothing.

files and SQLite always run; MongoDB, PostgreSQL, MySQL, SQL Server and Oracle with their test URLs (CI).
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import service_names as core  # noqa: E402
from backend.app.db import recovery  # noqa: E402
from backend.app.storage import store as store_module  # noqa: E402
from test_access_rights import PASSWORD  # noqa: E402
from test_migration_recovery import ROWS, _settings, counts, make_version_1  # noqa: E402
from test_system_db import _forget, backend  # noqa: E402,F401 - the backend fixture
from test_workspace_and_server import ADMIN, PUBLISHED, FakeMongoClient, login, token  # noqa: E402

ADMIN_HEADERS = {"X-Admin-Token": ADMIN}


def service(monkeypatch) -> TestClient:
    """A fresh process: caches forgotten, the app built again (its start-up runs the upgrade)."""
    _forget()
    monkeypatch.setattr(core.mongodb, "MongoClient", FakeMongoClient)
    monkeypatch.setattr(core.mongodb, "_execute_report_pipeline", lambda *_a, **_k: [{"Name": "a"}, {"Name": "b"}])
    return TestClient(core.make_app())


def seed_settings():
    store = store_module.get_store()
    store.write_json("connections.json", {"connections": [{"id": "default", "name": "Main", "storage": "file", "database": "a"}]})
    store.write_json("private_secrets.json", {"admin_token": ADMIN, "mongo_connections": {"default": {"uri": "mongodb://main/a", "database": "a"}}},
                     private=True)


def test_the_service_starts_on_a_version_1_database_and_everything_works(backend, monkeypatch):  # noqa: F811
    monkeypatch.setenv("REPORTING_ADMIN_TOKEN", ADMIN)
    # the request-log writer threads of apps made by earlier tests in this process may still be saving; they would open
    # this test's (version 1) database before the app under test starts (a real process has one app, started first)
    from backend.app.services.request_log import RequestLog
    monkeypatch.setattr(RequestLog, "_write", lambda self, batch: None)
    kind, url = _settings()
    make_version_1()
    seed_settings()
    assert recovery.pending(kind, url)

    app = service(monkeypatch)
    backups = sorted(recovery.backup_dir().glob("upgrade-*.zip"))
    assert len(backups) == 1 and recovery.verify(backups[0])["versions"].get("records") == 1   # taken before the upgrade
    assert not recovery.pending(kind, url)
    runs_table = "records/runs.jsonl" if kind == "files" else "runs"
    if kind != "files":                                                  # the old run log moved into the new table
        assert counts(recovery.create_backup("check"))[runs_table] == ROWS

    # accounts and rights on the upgraded tables
    for name, rights in (("dina", ["designer"]), ("sam", ["designer", "server", "runner"]), ("rana", ["runner"])):
        assert app.post("/api/admin/users", headers=ADMIN_HEADERS, json={"username": name, "email": f"{name}@example.com",
                                                                         "password": PASSWORD, "rights": rights}).status_code == 200
    assert login(app, "dina", PASSWORD).status_code == 200
    assert app.get("/designer").status_code == 200 and app.get("/admin").status_code == 403
    app.post("/api/server/logout", json={})
    app.cookies.clear()

    # publish and run a report; the run is logged next to the old ones
    draft = {**PUBLISHED, "id": "UP1", "folder": "Sales"}
    assert app.put("/api/admin/workspace/UP1?create=true", headers=token(ADMIN), json=draft).status_code == 200
    assert app.post("/api/admin/workspace/UP1/publish", headers=token(ADMIN), json={}).status_code == 200
    assert login(app, "rana", PASSWORD).status_code == 200
    assert app.get("/generate/UP1.csv").status_code == 200
    from backend.app.db import get_records
    assert [row["status"] for row in get_records().runs(reportId="UP1")] == ["success"]
    app.post("/api/server/logout", json={})
    app.cookies.clear()

    # the scheduler on the upgraded tables
    assert login(app, "sam", PASSWORD).status_code == 200
    created = app.post("/api/server/schedules", json={"reportId": "UP1", "format": "csv", "label": "After the upgrade",
                                                      "recurrence": {"type": "daily", "time": "08:00"}, "timezone": "UTC"})
    assert created.status_code == 200, created.text
    runner = app.app.state.ctx.job_runner
    runner.inline = True
    [run] = runner.tick(datetime.now(timezone.utc) + timedelta(days=1))
    assert run["status"] == "success" and run["rowCount"] == 2

    # a second start (a restart, or a second instance): no new backup, nothing pending, the data is all there
    again = service(monkeypatch)
    assert sorted(recovery.backup_dir().glob("upgrade-*.zip")) == backups
    assert not recovery.pending(kind, url)
    assert login(again, "sam", PASSWORD).status_code == 200
    schedules = again.get("/api/server/schedules").json()["schedules"]
    assert [s["label"] for s in schedules] == ["After the upgrade"] and schedules[0]["lastRun"]["status"] == "success"
    assert again.get("/generate/UP1.csv").status_code == 200
    _forget()


def test_several_processes_starting_together_make_the_schema_once(backend):  # noqa: F811
    """Instances or uvicorn workers that start at the same moment on a new database: each runs the schema steps; the
    ones that come second see "already exists" / "duplicate" / "locked", wait and look again, and none of them fails."""
    import threading

    import sqlalchemy as sa
    if backend in ("files", "mongodb"):
        import pytest
        pytest.skip("the SQL schema steps")
    from backend.app.db import sql
    from backend.app.storage import sql_store
    url = sql.engine_for(_settings()[1]).url
    _forget()
    engines = [sa.create_engine(url, connect_args={"timeout": 30} if url.get_backend_name() == "sqlite" else {}) for _ in range(4)]
    gate, failures = threading.Barrier(len(engines)), []

    def start(engine):
        gate.wait()
        try:
            for component, steps in (("records", sql.MIGRATIONS), ("entities", sql.ENTITY_MIGRATIONS), ("documents", sql_store.MIGRATIONS)):
                assert sql.apply_migrations(engine, component, steps) == steps[-1][0]
        except Exception as exc:  # noqa: BLE001 - collected for the assertion below
            failures.append(f"{type(exc).__name__}: {exc}"[:300])
    threads = [threading.Thread(target=start, args=(engine,)) for engine in engines]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    assert failures == []
    with engines[0].connect() as connection:
        rows = connection.execute(sa.select(sql.schema_version.c.component, sql.schema_version.c.version)).all()
    assert sorted(rows) == sorted([("records", sql.MIGRATIONS[-1][0]), ("entities", sql.ENTITY_MIGRATIONS[-1][0]),
                                   ("documents", sql_store.MIGRATIONS[-1][0])])
    for engine in engines:
        engine.dispose()
    _forget()


def test_a_clash_with_another_process_anywhere_in_an_attempt_is_tried_again(tmp_path, monkeypatch):
    """MySQL answers "Table definition has changed" (1412) or a deadlock when another session makes a table at that
    moment, also while the version or the upgrade log is read: the whole attempt is tried again, not failed."""
    import pytest
    import sqlalchemy as sa

    from backend.app.db import sql
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'clash.db'}")
    real, clashes = sql.log_step, []

    def log_step(*args, **kwargs):
        if not clashes:
            clashes.append(1)
            raise sa.exc.OperationalError("INSERT", {}, Exception("(1412, 'Table definition has changed, please retry transaction')"))
        return real(*args, **kwargs)
    monkeypatch.setattr(sql, "log_step", log_step)
    # only this module's clock: time.sleep itself is everybody's, and MongoDB's background threads would spin without it
    monkeypatch.setattr(sql, "time", SimpleNamespace(sleep=lambda _s: None))
    assert sql.apply_migrations(engine, "records", sql.MIGRATIONS) == sql.MIGRATIONS[-1][0] and clashes == [1]

    def broken(*_args, **_kwargs):
        raise sa.exc.OperationalError("INSERT", {}, Exception("(2013, 'Lost connection to server')"))
    monkeypatch.setattr(sql, "log_step", broken)
    with pytest.raises(sa.exc.OperationalError, match="Lost connection"):   # anything else is not retried
        sql.apply_migrations(sa.create_engine(f"sqlite:///{tmp_path / 'other.db'}"), "records", sql.MIGRATIONS)
    engine.dispose()
