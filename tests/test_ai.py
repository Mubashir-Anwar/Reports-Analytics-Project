"""Ask AI and MCP: a fake local model server (Ollama and OpenAI-style) asks for tools; only the tools of the person's
rights are offered and run; this service as an MCP server for an API key; an outside MCP server's tools for the rights
Admin chose."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN_HEADERS, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401


class Fake:
    """A small HTTP server; `answer(path, body)` gives (status, content type, text)."""

    def __init__(self, answer):
        self.seen = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - the http.server name
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
                fake.seen.append((self.path, body, dict(self.headers)))
                status, kind, text, extra = (*answer(self.path, body), {})[:4]
                self.send_response(status)
                self.send_header("Content-Type", kind)
                for name, value in (extra or {}).items():
                    self.send_header(name, value)
                data = text.encode("utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def ollama_model(script):
    """Each call takes the next answer: a tool call {name, arguments} or a final text (str); a callable gets the body."""
    calls = iter(script)

    def answer(path, body):
        assert path == "/api/chat"
        step = next(calls)
        step = step(body) if callable(step) else step
        if isinstance(step, str):
            message = {"role": "assistant", "content": step}
        else:
            message = {"role": "assistant", "content": "", "tool_calls": [{"function": step}]}
        return 200, "application/json", json.dumps({"model": body["model"], "message": message, "done": True})
    return answer


@pytest.fixture
def model_server():
    servers = []

    def start(answer):
        servers.append(Fake(answer))
        return servers[-1]
    yield start
    for server in servers:
        server.close()


def turn_on(client, url, **extra):  # noqa: F811
    answer = client.put("/api/admin/ai", headers=ADMIN_HEADERS, json={"enabled": True, "url": url, "style": "ollama", "model": "tiny", **extra})
    assert answer.status_code == 200, answer.text
    return answer.json()


def ask(client, question="Which reports are there?"):  # noqa: F811
    return client.post("/api/ai/chat", json={"messages": [{"role": "user", "content": question}]})


def offered(seen, index=0):
    return sorted(t["function"]["name"] for t in seen[index][1].get("tools", []))


def test_ask_ai_needs_its_right_and_admin_turning_it_on(client, model_server):  # noqa: F811
    fake = model_server(ollama_model(["hello"]))
    make_user(client, "nora", ["runner"])
    sign_in(client, "nora")
    assert ask(client).status_code == 403
    assert client.get("/api/ai/status").json()["allowed"] is False
    assert client.put("/api/admin/users/nora", headers=ADMIN_HEADERS, json={"rights": ["runner", "ai"]}).status_code == 200
    sign_in(client, "nora")
    answer = ask(client)
    assert answer.status_code == 503 and "Admin → AI" in answer.json()["detail"]
    turn_on(client, fake.url)
    answer = ask(client)
    assert answer.status_code == 200, answer.text
    assert answer.json()["reply"] == "hello"
    assert offered(fake.seen) == ["describe_report", "list_reports", "report_data"]
    client.cookies.clear()
    assert client.get("/api/ai/status").status_code == 401
    assert ask(client).status_code == 401


def test_the_model_reads_only_reports_the_person_may_run(client, model_server):  # noqa: F811
    def final(body):
        result = json.loads(body["messages"][-1]["content"])
        return f"{len(result['rows'])} rows: {', '.join(r['Name'] for r in result['rows'])}"
    fake = model_server(ollama_model([
        {"name": "list_reports", "arguments": {}},
        {"name": "report_data", "arguments": {"reportId": "R1", "limit": 5}},
        final,
    ]))
    make_user(client, "rita", ["runner", "ai"])
    sign_in(client, "rita")
    turn_on(client, fake.url)
    answer = ask(client)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["reply"] == "2 rows: a, b"
    assert [s["tool"] for s in body["steps"]] == ["list_reports", "report_data"] and all(s["ok"] for s in body["steps"])
    listed = json.loads(fake.seen[1][1]["messages"][-1]["content"])
    assert [r["reportId"] for r in listed["reports"]] == ["R1"]
    audit = str(client.get("/api/admin/audit-events?limit=50", headers=ADMIN_HEADERS).json())
    assert "ai.ask" in audit and "report_data" in audit


def test_a_tool_outside_the_rights_is_refused_even_when_the_model_asks(client, model_server):  # noqa: F811
    fake = model_server(ollama_model([
        {"name": "list_users", "arguments": {}},
        {"name": "run_sql", "arguments": {"connectionId": "default", "sql": "SELECT 1"}},
        lambda body: body["messages"][-1]["content"],
    ]))
    make_user(client, "amy", ["ai"])
    sign_in(client, "amy")
    turn_on(client, fake.url)
    answer = ask(client)
    assert answer.status_code == 200, answer.text
    assert offered(fake.seen) == []                                 # no right but Ask AI: no tools at all
    assert [(s["tool"], s["ok"]) for s in answer.json()["steps"]] == [("list_users", False), ("run_sql", False)]
    assert "no tool" in answer.json()["reply"]
    assert "username" not in json.dumps(fake.seen[1][1]["messages"])


def test_openai_style_server_with_a_key(client, model_server):  # noqa: F811
    def answer(path, body):
        assert path == "/v1/chat/completions"
        if not any(m["role"] == "tool" for m in body["messages"]):
            call = {"id": "c1", "type": "function", "function": {"name": "list_reports", "arguments": "{}"}}
            return 200, "application/json", json.dumps({"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [call]}}]})
        assert body["messages"][-1]["tool_call_id"] == "c1"
        return 200, "application/json", json.dumps({"choices": [{"message": {"role": "assistant", "content": "One report: R1"}}]})
    fake = model_server(answer)
    view = turn_on(client, fake.url, style="openai", apiKey="sk-local-test")
    assert view["apiKeySet"] is True and "sk-local" not in json.dumps(view)
    assert "sk-local" not in client.get("/api/admin/ai", headers=ADMIN_HEADERS).text
    make_user(client, "olga", ["runner", "ai"])
    sign_in(client, "olga")
    reply = ask(client)
    assert reply.status_code == 200, reply.text
    assert reply.json()["reply"] == "One report: R1"
    assert fake.seen[0][2].get("Authorization") == "Bearer sk-local-test"


def test_admin_settings_are_checked(client, model_server):  # noqa: F811
    assert client.put("/api/admin/ai", headers=ADMIN_HEADERS, json={"url": "http://169.254.169.254/latest"}).status_code == 422
    assert client.put("/api/admin/ai", headers=ADMIN_HEADERS, json={"url": "file:///etc/passwd"}).status_code == 422
    assert client.put("/api/admin/ai", headers=ADMIN_HEADERS, json={"style": "other"}).status_code == 422
    assert client.put("/api/admin/ai", headers=ADMIN_HEADERS, json={"maxSteps": 99}).status_code == 422
    fake = model_server(ollama_model(["ready"]))
    turn_on(client, fake.url)
    assert client.post("/api/admin/ai/test", headers=ADMIN_HEADERS).json() == {"ok": True, "reply": "ready", "model": "tiny"}
    make_user(client, "rob", ["runner", "ai"])
    sign_in(client, "rob")
    assert client.get("/api/admin/ai").status_code == 403
    assert client.put("/api/admin/ai", json={"enabled": False}).status_code == 403


# ------------------------------------------------------------------ this service as an MCP server
def mcp(client, key, *messages):  # noqa: F811
    body = list(messages) if len(messages) > 1 else messages[0]
    return client.post("/mcp", headers={"Authorization": f"Bearer {key}"}, json=body)


def test_mcp_server_offers_the_reports_of_the_key(client):  # noqa: F811
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    key = client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Agent", "folders": ["General"]}).json()["secret"]
    other = client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Other", "folders": ["Elsewhere"]}).json()["secret"]
    hello = mcp(client, key, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert hello.json()["result"]["protocolVersion"] == "2025-06-18"
    assert mcp(client, key, {"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    listed = mcp(client, key, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()["result"]["tools"]
    assert sorted(t["name"] for t in listed) == ["describe_report", "list_reports", "report_data"]
    called = mcp(client, key, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "report_data", "arguments": {"reportId": "R1"}}})
    result = called.json()["result"]
    assert result["isError"] is False and json.loads(result["content"][0]["text"])["total"] == 2
    refused = mcp(client, other, {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "report_data", "arguments": {"reportId": "R1"}}})
    assert refused.json()["result"]["isError"] is True
    sneaky = mcp(client, key, {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "run_sql", "arguments": {}}})
    assert sneaky.json()["result"]["isError"] is True
    both = mcp(client, key, {"jsonrpc": "2.0", "id": 6, "method": "ping"}, {"jsonrpc": "2.0", "id": 7, "method": "nope"})
    assert [a["id"] for a in both.json()] == [6, 7] and both.json()[1]["error"]["code"] == -32601
    assert client.put("/api/admin/ai", headers=ADMIN_HEADERS, json={"mcpServer": False}).status_code == 200
    assert mcp(client, key, {"jsonrpc": "2.0", "id": 8, "method": "tools/list"}).status_code == 404


# ------------------------------------------------------------------ outside MCP servers
def outside_mcp(answer_text="sunny"):
    def answer(path, body):
        if body.get("method") == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "weather"}}
            return 200, "application/json", json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}), {"Mcp-Session-Id": "s-1"}
        if "id" not in body:
            return 202, "application/json", ""
        if body["method"] == "tools/list":
            result = {"tools": [{"name": "forecast", "description": "The weather", "inputSchema": {"type": "object", "properties": {"city": {"type": "string"}}}}]}
        else:
            result = {"content": [{"type": "text", "text": f"{body['params']['arguments'].get('city')}: {answer_text}"}]}
        event = f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': result})}\n\n"
        return 200, "text/event-stream", event
    return answer


def test_outside_mcp_server_tools_only_for_the_rights_admin_chose(client, model_server):  # noqa: F811
    weather = model_server(outside_mcp())
    added = client.post("/api/admin/ai/mcp-servers", headers=ADMIN_HEADERS,
                        json={"name": "Weather", "url": f"{weather.url}/mcp", "token": "w-secret", "rights": ["analytics"]})
    assert added.status_code == 200, added.text
    server_id = added.json()["id"]
    assert "w-secret" not in client.get("/api/admin/ai", headers=ADMIN_HEADERS).text
    test = client.post(f"/api/admin/ai/mcp-servers/{server_id}/test", headers=ADMIN_HEADERS).json()
    assert test == {"ok": True, "tools": [{"name": "forecast", "description": "The weather"}]}
    assert weather.seen[0][2].get("Authorization") == "Bearer w-secret"
    assert any(h.get("Mcp-Session-Id") == "s-1" for _p, _b, h in weather.seen[1:])

    fake = model_server(ollama_model([
        {"name": "weather__forecast", "arguments": {"city": "Lahore"}},
        lambda body: body["messages"][-1]["content"],
        {"name": "weather__forecast", "arguments": {"city": "Lahore"}},
        lambda body: body["messages"][-1]["content"],
    ]))
    turn_on(client, fake.url)
    make_user(client, "ana", ["analytics", "ai"])
    sign_in(client, "ana")
    answer = ask(client, "Weather in Lahore?")
    assert answer.status_code == 200, answer.text
    assert answer.json()["reply"] == "Lahore: sunny"
    assert "weather__forecast" in offered(fake.seen) and "list_reports" not in offered(fake.seen)
    make_user(client, "bob", ["runner", "ai"])
    sign_in(client, "bob")
    answer = ask(client, "Weather in Lahore?")
    assert "weather__forecast" not in offered(fake.seen, 2)
    assert answer.json()["steps"] == [{"tool": "weather__forecast", "ok": False, "ms": answer.json()["steps"][0]["ms"]}]
    assert client.delete(f"/api/admin/ai/mcp-servers/{server_id}").status_code == 403
    assert client.delete(f"/api/admin/ai/mcp-servers/{server_id}", headers=ADMIN_HEADERS).status_code == 200
    assert client.get("/api/admin/ai", headers=ADMIN_HEADERS).json()["mcpServers"] == []
