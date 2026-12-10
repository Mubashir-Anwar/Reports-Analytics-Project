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
    monkeypatch.setenv("REPORTING_API_SOURCE_ALLOW_HTTP_AUTH", "true")        # the test server speaks plain http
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


# ---------------------------------------------------------------- what the server may call, and what it may send there
PEOPLE = ("people", "/people")


@pytest.mark.parametrize(("own", "webhook", "allowed"), [
    (None, None, False), ("false", "true", False), (None, "true", False), ("true", None, True), ("true", "false", True)])
def test_only_its_own_setting_opens_the_own_network(client, api, monkeypatch, own, webhook, allowed):  # noqa: F811
    for name, value in (("REPORTING_API_SOURCE_ALLOW_PRIVATE", own), ("REPORTING_WEBHOOK_ALLOW_PRIVATE", webhook)):
        monkeypatch.setenv(name, value) if value else monkeypatch.delenv(name, raising=False)
    if allowed:
        assert run(url(api[0], PEOPLE), "SELECT count(*) AS n FROM people") == [{"n": 2}]
    else:
        with pytest.raises(ConnectorQueryError, match="internal address.*REPORTING_API_SOURCE_ALLOW_PRIVATE"):
            run(url(api[0], PEOPLE), "SELECT 1")
        assert api[1] == []                                       # not one call was made


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "10.1.2.3", "192.168.1.1", "100.64.0.1", "0.0.0.0", "224.0.0.1",
                                  "[::1]", "[::ffff:10.0.0.1]", "[::ffff:127.0.0.1]", "[fc00::1]", "[64:ff9b::a00:1]", "[2002:a00:1::]",
                                  "2130706433", "127.1", "0x7f000001"])
def test_every_way_to_write_an_internal_address(client, monkeypatch, host):  # noqa: F811
    monkeypatch.delenv("REPORTING_API_SOURCE_ALLOW_PRIVATE", raising=False)
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")
    with pytest.raises(ConnectorQueryError, match="internal|cannot be found|link-local"):
        run(url(f"http://{host}:8080/v1", ("t", "/x")), "SELECT 1")


@pytest.mark.parametrize("host", ["169.254.169.254", "[::ffff:169.254.169.254]", "[64:ff9b::a9fe:a9fe]", "[fe80::1%25eth0]", "[fd00:ec2::254]",
                                  "100.100.100.200", "192.0.0.192", "168.63.129.16", "metadata.google.internal", "METADATA.google.internal."])
def test_cloud_metadata_is_never_called(client, monkeypatch, host):  # noqa: F811
    monkeypatch.setenv("REPORTING_API_SOURCE_ALLOW_PRIVATE", "true")
    with pytest.raises(ConnectorQueryError, match="metadata|link-local"):
        run(url(f"http://{host}/latest", ("t", "/x")), "SELECT 1")


@pytest.mark.parametrize("address", ["8.8.8.8", "2606:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808"])
def test_public_addresses_are_public(address):
    from backend.app.security import outbound
    assert not outbound.is_internal(address) and not outbound.is_metadata(address)


@pytest.mark.parametrize("base", ["http://[::1", "https://x.example:99999/v1", "http://exa mple/", "https://"])
def test_addresses_that_are_none(base):
    with pytest.raises(ConnectorQueryError):
        webapi.decode(webapi.encode({"base": "https://x.example", "tables": [{"name": "a"}]}).split("?c=")[0] + "?c=" + __import__("base64").urlsafe_b64encode(
            json.dumps({"base": base, "tables": [{"name": "a"}]}).encode()).decode())
        raise AssertionError("accepted")


def _rebinding(monkeypatch, *answers):
    """DNS that gives another answer every time it is asked (the last one for ever)."""
    import socket
    real, asked = socket.getaddrinfo, []

    def lookup(host, port, *args, **kwargs):
        if host != "rebind.example":
            return real(host, port, *args, **kwargs)
        address = answers[min(len(asked), len(answers) - 1)]
        asked.append(address)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port or 80))]
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    return asked


@pytest.mark.parametrize("public_answers", [1, 2, 3])
def test_a_name_that_changes_its_address_after_the_check_reaches_nothing(client, api, monkeypatch, public_answers):  # noqa: F811
    monkeypatch.delenv("REPORTING_API_SOURCE_ALLOW_PRIVATE")
    port = api[0].rsplit(":", 1)[1].split("/")[0]
    import socket
    connected = []
    real = socket.create_connection

    def connect(where, *args, **kwargs):
        connected.append(where[0])
        if where[0] == "93.184.215.14":
            raise OSError("not in a test")
        return real(where, *args, **kwargs)
    monkeypatch.setattr(socket, "create_connection", connect)
    _rebinding(monkeypatch, *["93.184.215.14"] * public_answers, "127.0.0.1")
    with pytest.raises(ConnectorQueryError):
        run(url(f"http://rebind.example:{port}/v1", PEOPLE), "SELECT 1")
    assert api[1] == [] and "127.0.0.1" not in connected          # the socket only ever goes to an address that was checked


def test_a_webhook_host_that_changes_its_address_reaches_nothing(client, api, monkeypatch):  # noqa: F811
    from backend.app.security import webhooks
    monkeypatch.delenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", raising=False)
    port = api[0].rsplit(":", 1)[1].split("/")[0]
    _rebinding(monkeypatch, "93.184.215.14", "127.0.0.1")
    ok, why = webhooks.deliver(f"http://rebind.example:{port}/v1/people", "s", "test", {})
    assert not ok and "internal" in why and api[1] == []


def test_the_next_page_is_checked_like_the_first(client, api, monkeypatch):  # noqa: F811
    """A page that names another host or port, or no address at all, ends the reading; the key stays here."""
    for link in ("http://169.254.169.254/x", "http://127.0.0.1:1/x", "https://127.0.0.1/x", "http://[", "//evil.invalid/x"):
        answers = [({"data": [{"id": 1}], "next": link}, "")]
        called = []
        monkeypatch.setattr(webapi, "_get", lambda address, _h, _s, seen=called, left=answers: (seen.append(address), left[0])[1])
        config = webapi.decode(url(api[0], PEOPLE, auth={"kind": "bearer", "value": "tok"}))
        assert webapi.read_table(config, config["tables"][0], 1e12) == [{"id": 1}] and len(called) == 1, link


def test_a_key_is_only_sent_over_https(client, api, monkeypatch):  # noqa: F811
    base, seen = api
    signins = [{"kind": "bearer", "value": "tok-1234"}, {"kind": "header", "name": "X-Key", "value": "tok-1234"},
               {"kind": "basic", "user": "u", "value": "tok-1234"}]
    for value in (None, "false", "1"):
        monkeypatch.setenv("REPORTING_API_SOURCE_ALLOW_HTTP_AUTH", value) if value else monkeypatch.delenv("REPORTING_API_SOURCE_ALLOW_HTTP_AUTH")
        monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")          # another setting does not open it
        for auth in signins:
            with pytest.raises(ConnectorQueryError, match="https://") as caught:
                run(url(base, PEOPLE, auth=auth), "SELECT 1")
            assert "tok-1234" not in str(caught.value)
            saved = client.post("/api/data-sources", headers=token(ADMIN), json={"type": "webapi", "id": "x", "name": "X", "uri": url(base, PEOPLE, auth=auth)})
            assert saved.status_code == 422 and "https://" in saved.text and "tok-1234" not in saved.text
    assert seen == []
    assert run(url(base, PEOPLE), "SELECT count(*) AS n FROM people") == [{"n": 2}]           # no key: http is fine
    assert webapi.decode(url("https://x.example", PEOPLE, auth=signins[0]))["auth"]["kind"] == "bearer"


@pytest.mark.parametrize("name", ["Host", "content-length", "Transfer-Encoding", "Connection"])
def test_the_key_cannot_be_a_header_of_the_call_itself(name):
    with pytest.raises(ConnectorQueryError, match="cannot be the header"):
        webapi.decode(url("https://x.example", PEOPLE, auth={"kind": "header", "name": name, "value": "v"}))


def test_proxy_variables_are_not_followed(client, api, monkeypatch):  # noqa: F811
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert run(url(api[0], PEOPLE), "SELECT count(*) AS n FROM people") == [{"n": 2}]


def test_a_slow_answer_is_cut_off():
    class Drip:
        def read1(self, _size):
            return b" "
    with pytest.raises(TimeoutError):
        webapi._read(Drip(), stop_at=-1)


def test_the_locks_do_not_grow():
    assert len({id(webapi.lock_of(f"webapi://x/{i}")) for i in range(1000)}) <= 128
    assert webapi.lock_of("webapi://x/1") is webapi.lock_of("webapi://x/1")


def test_an_answer_that_is_no_http_is_an_ordinary_error(client, monkeypatch):  # noqa: F811
    import socket
    from backend.app.security import webhooks
    monkeypatch.setenv("REPORTING_API_SOURCE_ALLOW_PRIVATE", "true")
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")
    listener = socket.create_server(("127.0.0.1", 0))

    def serve():
        for _ in range(2):
            connection, _who = listener.accept()
            connection.recv(65536)
            connection.sendall(b"SSH-2.0-nothing here\r\n\r\n")
            connection.close()
    threading.Thread(target=serve, daemon=True).start()
    base = f"http://127.0.0.1:{listener.getsockname()[1]}"
    with pytest.raises(ConnectorQueryError, match="cannot be reached"):
        run(url(base, ("t", "/x")), "SELECT 1")
    assert webhooks.deliver(base, "s", "test", {})[0] is False           # "never raises"
    listener.close()
