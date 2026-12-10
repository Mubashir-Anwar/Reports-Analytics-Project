"""Another system's REST API as a data source (connectors/webapi.py)."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("duckdb")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_workspace_and_server import ADMIN, client, token  # noqa: E402,F401

from backend.app.connectors import sql, webapi  # noqa: E402
from backend.app.connectors.errors import ConnectorQueryError  # noqa: E402
from backend.app.queries.sql_query import prepare_sql  # noqa: E402


@pytest.fixture()
def api(monkeypatch):
    monkeypatch.setenv("REPORTING_API_SOURCE_ALLOW_PRIVATE", "true")
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append((self.path, dict(self.headers)))
            status, body, extra = 200, None, {}
            if self.path == "/v1/orders":
                body = {"data": [{"id": 1, "customer": {"city": "Lahore"}, "tags": ["a"]}], "next": "/v1/orders?page=2"}
            elif self.path == "/v1/orders?page=2":
                body = {"data": [{"id": 2, "customer": {"city": "Karachi"}, "note": "x"}], "next": "http://evil.invalid/steal"}
            elif self.path == "/v1/people":
                body = [{"name": "Ali"}, {"name": "Sara"}]
            elif self.path == "/v1/deep":
                body = {"result": {"list": [{"x": 5}]}}
            elif self.path == "/v1/secret":
                status, body = (200, [{"ok": 1}]) if self.headers.get("X-Key") == "k1" else (401, {})
            elif self.path == "/v1/moved":
                status, body, extra = 302, {}, {"Location": "http://169.254.169.254/"}
            else:
                status, body = 200, None
            data = b"<html>" if body is None else json.dumps(body).encode()
            self.send_response(status)
            for key, value in extra.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1", seen
    server.shutdown()


def url(base, *tables, auth=None):
    return webapi.encode({"base": base, "auth": auth or {"kind": "none"}, "tables": [dict(zip(("name", "path", "rows"), t)) for t in tables]})


def run(address, text, values=None):
    return sql.run_query("webapi", address, prepare_sql(text), values or {}, max_rows=50, timeout_ms=10_000)


def test_pages_nested_records_and_parameters(client, api):  # noqa: F811
    base, seen = api
    address = url(base, ("orders", "/orders"), ("people", "people"))
    assert run(address, "SELECT id, customer_city FROM orders ORDER BY id") == [{"id": 1, "customer_city": "Lahore"}, {"id": 2, "customer_city": "Karachi"}]
    assert run(address, "SELECT id FROM orders WHERE customer_city = $P{C}", {"C": "Karachi"}) == [{"id": 2}]
    assert run(address, "SELECT count(*) AS n FROM people") == [{"n": 2}]
    assert [path for path, _ in seen] == ["/v1/orders", "/v1/orders?page=2", "/v1/people"]     # once: the copy is fresh
    assert "2 tables (orders, people)" in sql.test("webapi", address)["message"]
    assert {row[1] for row in sql.read_schema("webapi", address)["columns"]} == {"orders", "people"}


def test_the_place_of_the_records_and_the_key(client, api):  # noqa: F811
    base, seen = api
    assert run(url(base, ("d", "/deep", "result.list")), "SELECT x FROM d") == [{"x": 5}]
    assert run(url(base, ("s", "/secret"), auth={"kind": "header", "name": "X-Key", "value": "k1"}), "SELECT ok FROM s") == [{"ok": 1}]
    with pytest.raises(ConnectorQueryError, match="401") as caught:        # another key never reads the first one's copy
        run(url(base, ("s", "/secret"), auth={"kind": "header", "name": "X-Key", "value": "wrong-key"}), "SELECT ok FROM s")
    assert "wrong-key" not in str(caught.value)
    run(url(base, ("people", "/people"), auth={"kind": "bearer", "value": "tok"}), "SELECT 1 FROM people")
    assert seen[-1][1]["Authorization"] == "Bearer tok"


@pytest.mark.parametrize(("path", "words"), [("/moved", "redirect"), ("/html", "JSON"), ("https://evil.invalid/x", "another host"), ("//evil.invalid/x", "another host")])
def test_what_is_refused(client, api, path, words):  # noqa: F811
    with pytest.raises(ConnectorQueryError, match=words):
        run(url(api[0], ("t", path)), "SELECT 1")


def test_internal_addresses_are_refused(client, api, monkeypatch):  # noqa: F811
    monkeypatch.delenv("REPORTING_API_SOURCE_ALLOW_PRIVATE")
    monkeypatch.delenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", raising=False)
    with pytest.raises(ConnectorQueryError, match="internal address"):
        run(url(api[0], ("people", "/people")), "SELECT 1")
    monkeypatch.setenv("REPORTING_API_SOURCE_ALLOW_PRIVATE", "true")
    with pytest.raises(ConnectorQueryError, match="metadata"):
        run(url("http://169.254.169.254/latest", ("t", "/x")), "SELECT 1")


@pytest.mark.parametrize("config", [
    {"base": "ftp://x", "tables": [{"name": "a"}]}, {"base": "https://u:p@x.example", "tables": [{"name": "a"}]},
    {"base": "https://x.example", "tables": []}, {"base": "https://x.example:no", "tables": [{"name": "a"}]},
    {"base": "https://x.example", "tables": [{"name": "a"}], "auth": {"kind": "header", "name": "A: b"}},
    {"base": "https://x.example", "tables": [{"name": "a"}], "auth": {"kind": "bearer", "value": "a\r\nX: y"}}])
def test_bad_connections(config):
    with pytest.raises(ConnectorQueryError):
        webapi.decode(webapi.encode(config))


def test_save_and_use_in_the_service(client, api):  # noqa: F811
    headers, address = token(ADMIN), url(api[0], ("people", "/people"), auth={"kind": "bearer", "value": "very-secret-token"})
    assert client.post("/api/data-sources/webapi", headers=headers, json={"uri": "webapi://x/api?c=bad"}).status_code == 422
    read = client.post("/api/data-sources/webapi", headers=headers, json={"uri": address})
    assert read.status_code == 200 and read.json()["tables"][0]["columns"] == ["name"]
    assert client.post("/api/data-sources/webapi", json={"uri": address}).status_code in (401, 403)
    assert client.post("/api/data-sources", headers=headers, json={"type": "webapi", "id": "hr", "name": "HR", "uri": "webapi://x/api?c=bad"}).status_code == 422
    assert client.post("/api/data-sources", headers=headers, json={"type": "webapi", "id": "hr", "name": "HR", "uri": address}).status_code == 200
    listed = client.get("/api/data-sources", headers=headers)
    assert "very-secret-token" not in listed.text and address not in listed.text
    assert "1 tables (people)" in client.post("/api/data-sources/hr/test", headers=headers).json()["message"]
    assert client.delete("/api/data-sources/hr", headers=headers).status_code == 200
