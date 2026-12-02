"""Tools of outside MCP servers (Model Context Protocol, the Streamable HTTP transport: JSON-RPC 2.0 over POST).

Admin → AI → MCP servers adds a server (its address, an optional token sent as "Authorization: Bearer", and which
rights may use it). Its tools are offered to the assistant, named "<server>__<tool>", only for people with one of
those rights. A tool list is kept for a few minutes; a call opens its own short MCP session.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from backend.app.ai import settings as ai_settings

PROTOCOL = "2025-06-18"
LIST_SECONDS = 300
TIMEOUT = 30.0
MAX_BYTES = 2_000_000
_lists: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_lock = threading.Lock()


class McpError(RuntimeError):
    """The MCP server could not be reached or answered with an error (safe to show)."""


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:24] or "mcp"


class Session:
    """One MCP conversation: initialize, then requests (the server's Mcp-Session-Id is sent back)."""

    def __init__(self, server: dict[str, Any]):
        self.server = server
        self.token = ai_settings.get_secret(f"mcp:{server['id']}")
        self.session_id = ""
        self.counter = 0

    def _send(self, body: dict[str, Any]) -> dict[str, Any] | None:
        from backend.app.security.outbound import open_url  # noqa: PLC0415
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": PROTOCOL}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(self.server["url"], data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        try:
            with open_url(request, TIMEOUT) as response:
                self.session_id = response.headers.get("Mcp-Session-Id") or self.session_id
                kind = response.headers.get("Content-Type", "")
                raw = response.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as error:
            raise McpError(f"{self.server['name']}: the MCP server answered {error.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
            raise McpError(f"{self.server['name']}: the MCP server cannot be reached ({getattr(error, 'reason', error)})") from None
        if "id" not in body or not raw.strip():
            return None
        if len(raw) > MAX_BYTES:
            raise McpError(f"{self.server['name']}: the answer is too long")
        return _answer(raw.decode("utf-8", "replace"), kind, body["id"], self.server["name"])

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self.counter += 1
        message = _answer_result(self._send({"jsonrpc": "2.0", "id": self.counter, "method": method, "params": params or {}}),
                                 self.server["name"])
        return message

    def open(self) -> "Session":
        self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                    "clientInfo": {"name": "reporting-service", "version": "1"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self


def _answer(text: str, kind: str, wanted: Any, name: str) -> dict[str, Any]:
    """The JSON-RPC answer with this id, from plain JSON or from a text/event-stream (data: lines)."""
    candidates: list[str] = []
    if "text/event-stream" in kind:
        event: list[str] = []
        for line in text.splitlines() + [""]:
            if line.startswith("data:"):
                event.append(line[5:].lstrip())
            elif not line.strip() and event:
                candidates.append("\n".join(event))
                event = []
    else:
        candidates.append(text)
    for item in candidates:
        try:
            parsed = json.loads(item)
        except ValueError:
            continue
        for message in parsed if isinstance(parsed, list) else [parsed]:
            if isinstance(message, dict) and message.get("id") == wanted:
                return message
    raise McpError(f"{name}: the MCP server's answer could not be read")


def _answer_result(message: dict[str, Any] | None, name: str) -> Any:
    if message is None:
        raise McpError(f"{name}: no answer")
    if message.get("error"):
        error = message["error"]
        raise McpError(f"{name}: {str(error.get('message') if isinstance(error, dict) else error)[:300]}")
    return message.get("result") or {}


def list_tools(server: dict[str, Any], fresh: bool = False) -> list[dict[str, Any]]:
    """[{name, description, inputSchema}] of one server (kept LIST_SECONDS)."""
    with _lock:
        cached = _lists.get(server["id"])
        if cached and not fresh and time.monotonic() - cached[0] < LIST_SECONDS:
            return cached[1]
    session = Session(server).open()
    tools, cursor = [], None
    for _page in range(10):
        result = session.request("tools/list", {"cursor": cursor} if cursor else {})
        tools += [t for t in result.get("tools", []) if isinstance(t, dict) and t.get("name")]
        cursor = result.get("nextCursor")
        if not cursor:
            break
    tools = tools[:100]
    with _lock:
        _lists[server["id"]] = (time.monotonic(), tools)
    return tools


def call_tool(server: dict[str, Any], name: str, arguments: dict[str, Any]) -> str:
    result = Session(server).open().request("tools/call", {"name": name, "arguments": arguments})
    parts = []
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(str(item.get("text", "")))
        elif isinstance(item, dict):
            parts.append(f"[{item.get('type', 'content')}]")
    if not parts and result.get("structuredContent") is not None:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False, default=str))
    text = "\n".join(parts)
    return json.dumps({"error": text[:2000] or "The tool failed"}) if result.get("isError") else text


def forget(server_id: str | None = None) -> None:
    with _lock:
        if server_id is None:
            _lists.clear()
        else:
            _lists.pop(server_id, None)


def servers_for(rights: set[str]) -> list[dict[str, Any]]:
    return [s for s in ai_settings.load()["mcpServers"] if s.get("enabled", True) and rights & set(s.get("rights") or [])]


def outside_tools(rights: set[str]) -> tuple[list[dict[str, Any]], dict[str, tuple[dict[str, Any], str]], list[str]]:
    """(tool specs for the model, {model name: (server, tool name)}, problems) for a person with these rights.
    A server that cannot be reached is left out and named in problems."""
    specs, routes, problems = [], {}, []
    for server in servers_for(rights):
        try:
            found = list_tools(server)
        except McpError as exc:
            problems.append(str(exc))
            continue
        prefix = slug(server["name"])
        for tool in found:
            name = f"{prefix}__{re.sub(r'[^A-Za-z0-9_-]', '_', tool['name'])}"[:64]
            routes[name] = (server, tool["name"])
            schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {"type": "object", "properties": {}}
            specs.append({"name": name, "description": f"[{server['name']}] {str(tool.get('description') or '')[:500]}",
                          "parameters": schema})
    return specs, routes, problems
