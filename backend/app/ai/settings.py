"""Admin → AI: the model server and the outside MCP servers.

Kept in the store as one JSON document (ai/settings.json). Keys and tokens are never in it: they are in the
private secrets (encrypted with REPORTING_SECRETS_KEY when it is set), under "ai_secrets".
"""
from __future__ import annotations

import re
import secrets as random
import threading
import time
from typing import Any
from urllib.parse import urlparse

from backend.app.constants import USER_RIGHTS

KEY = "ai/settings.json"
STYLES = ("ollama", "openai")          # Ollama's /api/chat, or the OpenAI-style /v1/chat/completions (LM Studio, llama.cpp, vLLM…)
DEFAULTS = {"enabled": False, "style": "ollama", "url": "http://127.0.0.1:11434", "model": "llama3.1",
            "maxSteps": 6, "timeoutSeconds": 90, "temperature": 0.2, "mcpServer": True}
MAX_MCP_SERVERS = 20
NAME = re.compile(r"^[A-Za-z0-9 ._()@-]{2,64}$")
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "value": None}
LIVE_SECONDS = 3.0


def _store() -> Any:
    from backend.app.storage.store import get_store  # noqa: PLC0415
    return get_store()


def _where() -> tuple[Any, ...]:
    """Which store the cached value came from (a test or a second data folder must not see another's)."""
    import os  # noqa: PLC0415

    from backend.app.storage.store import storage_settings  # noqa: PLC0415
    return (*storage_settings(), os.getenv("REPORTING_DATA_DIR", ""))


def load() -> dict[str, Any]:
    """{...model settings, "mcpServers": [...]} with the defaults filled in."""
    store = _store()
    where = _where()
    with _lock:
        if _cache["value"] is not None and _cache.get("where") == where and time.monotonic() - _cache["at"] < LIVE_SECONDS:
            return {**_cache["value"], "mcpServers": [dict(s) for s in _cache["value"]["mcpServers"]]}
    stored = store.read_json(KEY) or {}
    value = {**DEFAULTS, **{k: stored[k] for k in DEFAULTS if k in stored}, "mcpServers": list(stored.get("mcpServers") or [])}
    with _lock:
        _cache.update(at=time.monotonic(), value=value, where=where)
    return {**value, "mcpServers": [dict(s) for s in value["mcpServers"]]}


def _write(value: dict[str, Any], by: str) -> None:
    from backend.app.db import model  # noqa: PLC0415
    _store().write_json(KEY, {**value, "updatedAt": model.iso(model.now()), "updatedBy": by})
    with _lock:
        _cache["at"] = 0.0


def check_url(url: Any, what: str) -> str:
    """An http(s) address of the own network or outside; never the cloud metadata service."""
    text = str(url or "").strip().rstrip("/")
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"{what}: give an address such as http://127.0.0.1:11434")
    if parsed.username or parsed.password:
        raise ValueError(f"{what}: put no user name or password in the address")
    if len(text) > 500:
        raise ValueError(f"{what}: the address is too long")
    from backend.app.security.outbound import refuse_metadata_url  # noqa: PLC0415
    refuse_metadata_url(text)
    return text


def save_model(payload: dict[str, Any], by: str) -> dict[str, Any]:
    current = load()
    out = {k: current[k] for k in DEFAULTS}
    if "enabled" in payload:
        out["enabled"] = bool(payload["enabled"])
    if "mcpServer" in payload:
        out["mcpServer"] = bool(payload["mcpServer"])
    if "style" in payload:
        if payload["style"] not in STYLES:
            raise ValueError("Model server type: ollama, or openai (the OpenAI-style chat API of LM Studio, llama.cpp, vLLM…)")
        out["style"] = payload["style"]
    if "url" in payload:
        out["url"] = check_url(payload["url"], "Model server")
    if "model" in payload:
        model = str(payload["model"] or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._:/@+-]{1,120}", model):
            raise ValueError("Model: the model's name on the server, e.g. llama3.1 or qwen2.5:14b")
        out["model"] = model
    for key, low, high in (("maxSteps", 1, 12), ("timeoutSeconds", 10, 600)):
        if key in payload:
            try:
                number = int(payload[key])
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a whole number") from None
            if not low <= number <= high:
                raise ValueError(f"{key} must be {low} to {high}")
            out[key] = number
    if "temperature" in payload:
        try:
            out["temperature"] = max(0.0, min(1.5, float(payload["temperature"])))
        except (TypeError, ValueError):
            raise ValueError("temperature must be a number from 0 to 1.5") from None
    if "apiKey" in payload:                      # "" removes it; leaving it out keeps it
        set_secret("model", str(payload["apiKey"] or "").strip() or None)
    _write({**out, "mcpServers": current["mcpServers"]}, by)
    return view()


def clean_server(payload: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
    name = str(payload.get("name", (current or {}).get("name", "")) or "").strip()
    if not NAME.match(name):
        raise ValueError("Name: 2-64 letters, numbers, spaces, dot, @, _, ( ) or -")
    url = check_url(payload.get("url", (current or {}).get("url")), "MCP server")
    rights = payload.get("rights", (current or {}).get("rights", ["admin"]))
    if not isinstance(rights, list) or not rights or not all(r in USER_RIGHTS for r in rights):
        raise ValueError(f"Who may use it: one or more of {', '.join(USER_RIGHTS)}")
    return {"name": name, "url": url, "rights": sorted(set(rights)),
            "enabled": bool(payload.get("enabled", (current or {}).get("enabled", True)))}


def add_server(payload: dict[str, Any], by: str) -> dict[str, Any]:
    current = load()
    if len(current["mcpServers"]) >= MAX_MCP_SERVERS:
        raise ValueError(f"At most {MAX_MCP_SERVERS} MCP servers")
    record = {"id": f"mcp_{random.token_hex(4)}", **clean_server(payload), "createdBy": by}
    if any(s["name"].lower() == record["name"].lower() for s in current["mcpServers"]):
        raise ValueError("An MCP server with this name already exists")
    if payload.get("token"):
        set_secret(f"mcp:{record['id']}", str(payload["token"]).strip())
    _write({**{k: current[k] for k in DEFAULTS}, "mcpServers": [*current["mcpServers"], record]}, by)
    return record


def update_server(server_id: str, payload: dict[str, Any], by: str) -> dict[str, Any]:
    current = load()
    found = next((s for s in current["mcpServers"] if s["id"] == server_id), None)
    if found is None:
        raise KeyError(server_id)
    record = {**found, **clean_server(payload, found)}
    if "token" in payload:
        set_secret(f"mcp:{server_id}", str(payload["token"] or "").strip() or None)
    _write({**{k: current[k] for k in DEFAULTS}, "mcpServers": [record if s["id"] == server_id else s for s in current["mcpServers"]]}, by)
    return record


def delete_server(server_id: str, by: str) -> None:
    current = load()
    if not any(s["id"] == server_id for s in current["mcpServers"]):
        raise KeyError(server_id)
    set_secret(f"mcp:{server_id}", None)
    _write({**{k: current[k] for k in DEFAULTS}, "mcpServers": [s for s in current["mcpServers"] if s["id"] != server_id]}, by)


def get_secret(name: str) -> str:
    from backend.app.security.secrets import _load_private_secrets  # noqa: PLC0415
    return str(((_load_private_secrets().get("ai_secrets") or {}).get(name) or ""))


def set_secret(name: str, value: str | None) -> None:
    from backend.app.security.secrets import _load_private_secrets, _save_private_secrets  # noqa: PLC0415
    private = _load_private_secrets()
    every = dict(private.get("ai_secrets") or {})
    if value:
        every[name] = value
    elif name in every:
        every.pop(name)
    else:
        return
    private["ai_secrets"] = every
    _save_private_secrets(private)


def view() -> dict[str, Any]:
    """What Admin sees (never a key or token: only whether one is set)."""
    value = load()
    return {**{k: value[k] for k in DEFAULTS}, "apiKeySet": bool(get_secret("model")),
            "mcpServers": [{**s, "tokenSet": bool(get_secret(f"mcp:{s['id']}"))} for s in value["mcpServers"]]}
