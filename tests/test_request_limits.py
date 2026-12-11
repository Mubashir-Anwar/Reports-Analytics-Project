"""Limits that keep one request from taking the server: bodies without a size, spreadsheets that unpack to gigabytes, JSON
nested thousands deep, a script that leaves a link as its result, one database connection for everybody."""
import io
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_workspace_and_server import client  # noqa: E402,F401

from backend.app.connectors import sources  # noqa: E402
from backend.app.connectors.errors import ConnectorQueryError  # noqa: E402


# ---------------------------------------------------------------- bodies
def _chunks(size, taken):
    for _ in range(size // 100_000):
        taken.append(1)
        yield b"x" * 100_000


@pytest.mark.parametrize("path", ["/api/server/login", "/mcp", "/api/v1/analytics/query"])
def test_a_body_that_does_not_say_its_size_has_the_same_limit(client, monkeypatch, path):  # noqa: F811
    monkeypatch.setenv("REPORTING_MAX_BODY_MB", "1")
    taken = []
    answer = client.post(path, content=_chunks(5_000_000, taken), headers={"Content-Type": "application/json"})
    assert "content-length" not in answer.request.headers
    assert answer.status_code == 413 and "1 MB" in answer.text


def test_the_limit_stops_reading_at_the_limit(monkeypatch):
    """Not after the body: what is over the limit is never asked for."""
    import asyncio

    from backend.app.security.headers import BodyLimit
    monkeypatch.setenv("REPORTING_MAX_BODY_MB", "1")
    asked, sent = [], []

    async def app(_scope, receive, _send):
        while (await receive()).get("more_body"):
            pass

    async def receive():
        asked.append(1)
        return {"type": "http.request", "body": b"x" * 300_000, "more_body": True}          # never ends

    async def send(message):
        sent.append(message)
    asyncio.run(BodyLimit(app)({"type": "http", "method": "POST", "path": "/", "headers": []}, receive, send))
    assert 4 <= len(asked) <= 5 and sent[0]["status"] == 413


def test_an_ordinary_chunked_body_is_read(client):  # noqa: F811
    answer = client.post("/api/server/login", content=iter([b'{"username": "x",', b' "password": "y"}']), headers={"Content-Type": "application/json"})
    assert answer.status_code == 401


def test_json_nested_very_deep_is_a_bad_request(client):  # noqa: F811
    answer = client.post("/api/server/login", content="[" * 200_000, headers={"Content-Type": "application/json"})
    assert answer.status_code == 400


# ---------------------------------------------------------------- spreadsheets
def test_a_spreadsheet_that_unpacks_to_gigabytes_is_refused(monkeypatch):
    monkeypatch.setattr(sources, "MAX_UNPACKED_BYTES", 1_000_000)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", b"0" * 5_000_000)
    assert len(packed.getvalue()) < 20_000
    with pytest.raises(ConnectorQueryError, match="too big"):
        sources._excel_tables(packed.getvalue())


def test_a_spreadsheet_with_too_many_cells_is_refused(monkeypatch):
    from openpyxl import Workbook
    book, out = Workbook(), io.BytesIO()
    for row in range(30):
        book.active.append([row, "x"])
    book.save(out)
    assert len(sources._excel_tables(out.getvalue())[0][2]) == 29
    monkeypatch.setattr(sources, "MAX_EXCEL_CELLS", 50)
    with pytest.raises(ConnectorQueryError, match="more than 50 cells"):
        sources._excel_tables(out.getvalue())


# ---------------------------------------------------------------- a script's result
def _link(kind, secret, target):
    """A hard or a symbolic link; a system that lets this account make none skips the test (only that: whatever else
    goes wrong, and anything the service itself does, still fails)."""
    import errno
    import os
    refused = {errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV, errno.EMLINK}
    try:
        (os.link if kind == "hard" else os.symlink)(secret, target)
    except NotImplementedError as exc:
        pytest.skip(f"this system has no {kind} links: {exc}")
    except OSError as exc:
        # 1314: Windows without "Create symbolic links" (Developer Mode); 1: a disk without links (FAT)
        if exc.errno in refused or getattr(exc, "winerror", None) in (1, 5, 50, 1314):
            pytest.skip(f"this account may not make {kind} links here: {exc}")
        raise


@pytest.mark.parametrize("kind", ["hard", "symbolic"])
@pytest.mark.parametrize("name", ["result.json", "out.ndjson"])
def test_a_link_is_not_taken_for_a_scripts_result(tmp_path, name, kind):
    import subprocess

    from backend.app.analytics import pyscript
    work = tmp_path / "work"
    work.mkdir()
    (work / "result.json").write_text('{"ok": true}', encoding="utf-8")
    secret = tmp_path / "secret.json"
    secret.write_text('{"ok": true, "output": "the service\'s own secret"}', encoding="utf-8")
    (work / name).unlink(missing_ok=True)
    _link(kind, secret, work / name)
    report = pyscript._report(work, subprocess.CompletedProcess([], 0, b"", b""), 0.0)
    assert report["ok"] is False and report["produced"] is None and "secret" not in str(report)


@pytest.mark.parametrize("name", ["result.json", "out.ndjson"])
@pytest.mark.parametrize("what", ["hard", "symbolic", "folder"])
def test_the_refusal_of_links_needs_no_right_to_make_one(tmp_path, monkeypatch, name, what):
    """The same protection where the account may not make links: what the file system would say is put in its place."""
    import os
    import pathlib
    import subprocess
    import types

    from backend.app.analytics import pyscript
    (tmp_path / "result.json").write_text('{"ok": true, "output": "secret"}', encoding="utf-8")
    (tmp_path / "out.ndjson").write_text('{"a": 1}', encoding="utf-8")
    target = tmp_path / name
    if what == "folder":
        target.unlink()
        target.mkdir()
    elif what == "symbolic":
        real = pathlib.Path.is_symlink
        monkeypatch.setattr(pathlib.Path, "is_symlink", lambda self: self == target or real(self))
    else:
        real_stat = pathlib.Path.stat

        def two_names(self, **keys):
            found = real_stat(self, **keys)
            if self != target:
                return found
            return types.SimpleNamespace(st_nlink=2, st_mode=found.st_mode, st_size=found.st_size)
        monkeypatch.setattr(pathlib.Path, "stat", two_names)
    assert os.path.lexists(target)
    report = pyscript._report(tmp_path, subprocess.CompletedProcess([], 0, b"", b""), 0.0)
    assert report["ok"] is False and report["produced"] is None and "secret" not in str(report)


def test_ordinary_files_are_still_a_scripts_result(tmp_path):
    import subprocess

    from backend.app.analytics import pyscript
    (tmp_path / "result.json").write_text('{"ok": true, "output": "fine"}', encoding="utf-8")
    (tmp_path / "out.ndjson").write_text('{"a": 1}', encoding="utf-8")
    report = pyscript._report(tmp_path, subprocess.CompletedProcess([], 0, b"", b""), 0.0)
    assert report["ok"] is True and report["produced"] == tmp_path / "out.ndjson" and report["output"] == "fine"


# ---------------------------------------------------------------- what counts as heavy
@pytest.mark.parametrize("path", ["/api/admin/designer/render", "/api/admin/designer/import-design", "/api/data-sources/x/files", "/mcp",
                                  "/api/data-sources/webapi", "/api/analytics/powerbi/inspect", "/api/analytics/samples/install"])
def test_expensive_calls_are_counted_as_heavy(path):
    from backend.app import overload
    assert overload.is_heavy(path, "POST")


# ---------------------------------------------------------------- the PostgreSQL document store
class _Database:
    """What psycopg gives, for a server that answers when the test says so."""
    class OperationalError(Exception):
        pass

    def __init__(self, hold=None):
        self.hold, self.opened, self.lock, self.fail = hold, [], threading.Lock(), None

    def connect(self, *_args, **_kwargs):
        outer = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def execute(self, sql, _params=None):
                if outer.fail and outer.fail(connection):
                    connection.broken = connection.closed = True
                    raise outer.OperationalError("gone")
                if outer.hold and sql.startswith("SELECT body"):
                    outer.hold.wait(20)

            def fetchone(self):
                return ({"ok": 1},)

        class Connection:
            closed = broken = False

            def execute(self, sql):
                outer.settings = sql

            def cursor(self):
                return Cursor()

            def close(self):
                self.closed = True
        connection = Connection()
        with self.lock:
            self.opened.append(connection)
        return connection


def _documents(database, monkeypatch, places=4):
    from backend.app.storage.store import _PostgresDocuments
    monkeypatch.setenv("REPORTING_DOCUMENT_CONNECTIONS", str(places))
    store = object.__new__(_PostgresDocuments)
    store.psycopg, store.url, store.idle, store.lock = database, "postgresql://x", [], threading.Lock()
    store.places = threading.BoundedSemaphore(places)
    return store


def test_documents_are_read_at_the_same_time(monkeypatch):
    """Four reads are inside the database together: each waits for the other three. With one connection this never ends."""
    store = _documents(_Database(threading.Barrier(4)), monkeypatch)
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda i: store.read_json(f"d{i}.json"), range(4))) == [{"ok": 1}] * 4
    assert len(store.psycopg.opened) == 4
    store.psycopg.hold = None
    store.read_json("again.json")
    assert len(store.psycopg.opened) == 4 and "statement_timeout" in store.psycopg.settings     # kept and used again


def test_never_more_connections_than_allowed(monkeypatch):
    store = _documents(_Database(), monkeypatch, places=2)
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(lambda i: store.read_json(f"d{i}.json"), range(200)))
    assert len(store.psycopg.opened) <= 2


def test_a_database_that_was_restarted_is_connected_again(monkeypatch):
    store = _documents(_Database(), monkeypatch)
    store.read_json("a.json")
    old = store.psycopg.opened[0]
    store.psycopg.fail = lambda connection: connection is old
    assert store.read_json("a.json") == {"ok": 1} and len(store.psycopg.opened) == 2
    store.psycopg.fail = lambda _connection: True                      # it is really down: an error, and the place is given back
    for _ in range(6):
        with pytest.raises(store.psycopg.OperationalError):
            store.read_json("a.json")
    store.psycopg.fail = None
    assert store.read_json("a.json") == {"ok": 1}


def test_no_free_connection_is_an_error_not_a_hang(monkeypatch):
    store = _documents(_Database(), monkeypatch, places=1)
    monkeypatch.setattr(type(store), "POOL_WAIT_SECONDS", 0.05)
    store.places.acquire()
    with pytest.raises(RuntimeError, match="busy"):
        store.read_json("a.json")
