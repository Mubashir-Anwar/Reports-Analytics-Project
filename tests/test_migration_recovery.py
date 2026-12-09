"""Upgrade rehearsals: an older (schema version 1) system database is backed up, upgraded, cut off half-way, resumed,
restored and upgraded again, on every backend.

files and SQLite always run; MongoDB, PostgreSQL, MySQL, SQL Server and Oracle run with their test URLs
(MONGO_TEST_URL, PG_TEST_URL, MYSQL_TEST_URL, MSSQL_TEST_URL, ORACLE_TEST_URL; CI starts all of them)."""
from __future__ import annotations

import json
import os
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_system_db import _forget, backend  # noqa: E402, F401 - the backend fixture (one storage per run)

from backend.app.db import model, recovery  # noqa: E402

ROWS = 1234          # more than two restore batches


def _value(kind: str, size: int | None, name: str, index: int, target: str):
    if kind == "str":
        return f"{name[:6]}-{index}"[: size or 255]
    if kind == "int":
        return index
    if kind == "bool":
        return index % 2 == 0
    if kind == "time":
        moment = datetime(2025, 3, 1, 10, 0, 0, 123000, tzinfo=timezone.utc)
        return moment.replace(tzinfo=None) if target == "sql" else model.iso(moment) if target == "files" else moment
    if kind == "json":
        return {"n": index} if target != "sql" else json.dumps({"n": index})
    raise AssertionError(kind)


def _records(fields: dict, target: str, snake: bool = False) -> list[dict]:
    from backend.app.db.sql import _snake
    rows = []
    for index in range(ROWS):
        row = {(_snake(name) if snake else name): _value(kind, size, name, index, target) for name, (kind, size, _r) in fields.items()}
        if "seq" in fields:
            row["seq"] = index + 1
        rows.append(row)
    return rows


def _settings():
    from backend.app.storage.store import storage_settings
    return storage_settings()


def make_version_1() -> None:
    """The system database as the first release left it: runs and audit events in the version 1 tables."""
    kind, url = _settings()
    if recovery.family(kind) == "sql":
        from backend.app.db import sql
        engine = sql.engine_for(url)
        sql.apply_migrations(engine, "records", sql.MIGRATIONS[:1])
        sql.apply_migrations(engine, "entities", sql.ENTITY_MIGRATIONS[:1])
        with engine.begin() as connection:
            connection.execute(sql.legacy_runs.insert(), _records(model.RUN_FIELDS_V1, "sql", snake=True))
            connection.execute(sql.legacy_events.insert(), _records(model.AUDIT_FIELDS_V1, "sql", snake=True))
    elif kind == "mongodb":
        db = recovery._mongo_db(url)
        db["rs_report_runs"].insert_many(_records(model.RUN_FIELDS_V1, "mongodb"))
        db["rs_audit_events"].insert_many(_records(model.AUDIT_FIELDS_V1, "mongodb"))
        db["rs_schema_version"].insert_one({"_id": "records", "version": 1, "appliedAt": model.now()})
    else:
        folder = recovery._files_root() / "records"
        folder.mkdir(parents=True)
        for name, fields in (("report-runs.jsonl", model.RUN_FIELDS_V1), ("audit-events.jsonl", model.AUDIT_FIELDS_V1)):
            (folder / name).write_text("".join(json.dumps(row) + "\n" for row in _records(fields, "files")), encoding="utf-8")
        (folder / "schema-version.json").write_text(json.dumps({"version": 1}), encoding="utf-8")
    (recovery._files_root()).mkdir(parents=True, exist_ok=True)


def _quiet_background_writers(monkeypatch) -> None:
    """Stop the background writes of apps made by earlier tests in this process (a real service has one app)."""
    from backend.app import cluster, monitoring
    from backend.app.services.request_log import RequestLog
    monkeypatch.setattr(RequestLog, "_write", lambda self, batch: None)
    monkeypatch.setattr(cluster, "beat", lambda: {})
    monkeypatch.setattr(monitoring.Monitor, "check", lambda self, *args, **kwargs: None)


def start_service() -> dict:
    """What the service does at start-up, without the web part."""
    from backend.app.db.upgrade import upgrade_storage
    from backend.app.security.secrets import ensure_admin_token
    from backend.app.storage.files import initialize_data_directory
    _forget()
    with recovery.upgrade_guard() as state:
        initialize_data_directory()
        ensure_admin_token()
        upgrade_storage()      # exactly what context.py runs: every step must happen inside the guard
    _forget()
    return state


def counts(path: Path) -> dict:
    items = recovery.read_manifest(path)["items"]
    return {name: count for name, count in items.items() if "upgrade-log" not in name and name != "rs_upgrade_log"}


def test_upgrade_rehearsal(backend, monkeypatch):  # noqa: F811 - the fixture
    # apps made by earlier tests leave background threads running (request log, heartbeat, monitor); they write into
    # whatever data folder is set now, so records/ could appear before the version 1 database is made
    _quiet_background_writers(monkeypatch)
    kind, url = _settings()
    make_version_1()
    before = recovery.versions(kind, url)
    assert before.get("records") == 1
    assert recovery.pending(kind, url)
    rehearsal = recovery.create_backup("rehearsal")
    assert recovery.verify(rehearsal)["versions"] == before

    if recovery.family(kind) == "sql":                 # cut off after step 2: the next start goes on from there
        from backend.app.db import sql

        def broken(_connection):
            raise RuntimeError("disk full (rehearsal)")
        real = sql.MIGRATIONS
        monkeypatch.setattr(sql, "MIGRATIONS", [*real[:2], (3, real[2][1], broken)])
        with pytest.raises(RuntimeError, match="disk full"):
            start_service()
        assert recovery.versions(kind, url)["records"] == 2
        failed = [row for row in recovery.UpgradeLog(kind, url).recent(50) if row["status"] == "failed"]
        assert any(row["component"] == "records" and row["step"] == 3 and "disk full" in row["error"] for row in failed)
        monkeypatch.setattr(sql, "MIGRATIONS", real)          # the cause is fixed
        first_backups = [p for p in recovery.backup_dir().glob("upgrade-*.zip")]
        assert len(first_backups) == 1                  # taken before the first try
        assert recovery.read_manifest(first_backups[0])["versions"] == before

    state = start_service()                              # (the first start on files / MongoDB)
    assert state["needed"] and state["backup"]
    assert not recovery.pending(kind, url)
    assert recovery.UpgradeLog(kind, url).last_service_version()
    log = recovery.UpgradeLog(kind, url).recent(100)
    if recovery.family(kind) == "sql":
        assert any(row["component"] == "records" and row["step"] == 3 and row["status"] == "done" for row in log)
        assert any(row["status"] == "interrupted" or row["status"] == "failed" for row in log if row["component"] == "service")
    upgraded = counts(recovery.create_backup("check"))
    runs_table = "records/runs.jsonl" if kind == "files" else "runs"
    assert upgraded[runs_table] == (ROWS if kind != "files" else upgraded[runs_table])

    again = start_service()                              # same version again: nothing to do, no new backup
    assert not again["needed"]

    done = recovery.restore(rehearsal)
    assert done["safetyBackup"] and done["safetyBackup"].exists()
    assert recovery.versions(kind, url) == before
    restored = counts(recovery.create_backup("after-restore"))
    assert restored == counts(rehearsal)
    assert runs_table not in restored                    # made by the upgrade, removed by the restore

    start_service()                                      # upgrade once more from the restored state
    assert not recovery.pending(kind, url)
    assert counts(recovery.create_backup("second"))[runs_table] == upgraded[runs_table]
    if kind == "sql":
        from backend.app.storage.store import get_store
        get_store().append_line("logs/rehearsal.log", "a line after the restore")   # identity column carries on


def test_fresh_database_gets_no_backup(backend):  # noqa: F811
    state = start_service()
    assert not state["needed"]
    kind, url = _settings()
    assert recovery.UpgradeLog(kind, url).last_service_version()
    assert not list(recovery.backup_dir().glob("*.zip"))
    assert not start_service()["needed"]


def test_every_schema_step_can_run_again():
    """Resuming means running a step a second time: on a complete database each step changes nothing."""
    import sqlalchemy as sa
    from backend.app.db import sql
    from backend.app.storage import sql_store
    engine = sa.create_engine("sqlite://")
    for component, steps in (("records", sql.MIGRATIONS), ("entities", sql.ENTITY_MIGRATIONS), ("documents", sql_store.MIGRATIONS)):
        sql.apply_migrations(engine, component, steps)
    with engine.begin() as connection:
        connection.execute(sql.legacy_runs.insert(), _records(model.RUN_FIELDS_V1, "sql", snake=True)[:5])
    with engine.begin() as connection:
        sql._schema_v2_records(connection)
    tables = sa.inspect(engine).get_table_names()
    for steps in (sql.MIGRATIONS, sql.ENTITY_MIGRATIONS, sql_store.MIGRATIONS):
        for _version, _title, step in steps:
            with engine.begin() as connection:
                step(connection)
    assert sa.inspect(engine).get_table_names() == tables
    with engine.connect() as connection:
        assert connection.execute(sa.select(sa.func.count()).select_from(sql.report_runs)).scalar() == 5


def test_restore_refuses_other_storage_and_bad_files(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REPORTING_STORAGE", "files")
    (tmp_path / "data" / "reports").mkdir(parents=True)
    (tmp_path / "data" / "reports" / "a.json").write_text("{}", encoding="utf-8")
    good = recovery.create_backup("manual")
    with pytest.raises(recovery.RecoveryError, match="not a backup"):
        recovery.verify(tmp_path / "nothing.zip")
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(good) as source, zipfile.ZipFile(bad, "w") as out:
        manifest = json.loads(source.read("manifest.json"))
        manifest["items"]["../outside.txt"] = 1
        out.writestr("manifest.json", json.dumps(manifest))
        out.writestr("files/../outside.txt", "x")
        out.writestr("files/reports/a.json", "{}")
    with pytest.raises(recovery.RecoveryError, match="not allowed"):
        recovery.restore(bad, safety_backup=False)
    assert not (tmp_path / "outside.txt").exists()
    monkeypatch.setenv("REPORTING_STORAGE", "sql")
    monkeypatch.setenv("REPORTING_STORAGE_URL", f"sqlite:///{(tmp_path / 'x.db').as_posix()}")
    with pytest.raises(recovery.RecoveryError, match="files storage"):
        recovery.restore(good)


def test_backup_failure_stops_the_upgrade(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REPORTING_STORAGE", "files")
    make_version_1()

    def no_space(*_args, **_kwargs):
        raise OSError("No space left on device")
    monkeypatch.setattr(recovery, "create_backup", no_space)
    with pytest.raises(RuntimeError, match="backup before the upgrade failed"):
        start_service()
    assert recovery.versions("files", "")["records"] == 1          # nothing changed
    monkeypatch.setenv("REPORTING_UPGRADE_BACKUP", "off")
    assert start_service()["needed"]
    assert not recovery.pending("files", "")


def test_old_upgrade_backups_are_pruned(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REPORTING_STORAGE", "files")
    folder = recovery.backup_dir()
    folder.mkdir(parents=True)
    for day in range(1, 9):
        (folder / f"upgrade-202601{day:02d}-000000-v0.1.zip").write_bytes(b"")
    (folder / "manual-20250101-000000-v0.1.zip").write_bytes(b"")
    recovery.prune(3)
    assert sorted(p.name for p in folder.glob("*.zip")) == ["manual-20250101-000000-v0.1.zip", "upgrade-20260106-000000-v0.1.zip",
                                                            "upgrade-20260107-000000-v0.1.zip", "upgrade-20260108-000000-v0.1.zip"]


def test_command_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REPORTING_STORAGE", "files")
    monkeypatch.setenv("REPORTING_SKIP_ENV_FILE", "1")
    make_version_1()
    assert recovery.main(["status"]) == 0
    assert "records    schema 1 of" in capsys.readouterr().out
    assert recovery.main(["backup"]) == 0
    path = Path(capsys.readouterr().out.split("Backup written: ")[1].split(" (")[0])
    assert recovery.main(["verify", str(path)]) == 0
    assert recovery.main(["restore", str(path)]) == 2                  # needs --yes
    assert "--yes" in capsys.readouterr().out
    assert recovery.main(["restore", str(path), "--yes"]) == 0
    assert recovery.main(["list"]) == 0
    assert os.path.basename(path) in capsys.readouterr().out
