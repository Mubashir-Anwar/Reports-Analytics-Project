"""The call to the model server the organisation runs itself.

Two kinds of server are understood:
    ollama   POST {url}/api/chat                 (Ollama)
    openai   POST {url}/v1/chat/completions      (the OpenAI-style chat API that LM Studio, llama.cpp server, vLLM and
                                                  most local model servers offer; {url} may already end in /v1)
Both get the same messages and tool list; the answer comes back as {"content": str, "toolCalls": [{id, name, arguments}]}.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

MAX_ANSWER_BYTES = 4_000_000


class ModelError(RuntimeError):
    """The model server could not be reached or gave an answer we cannot read (the message is safe to show)."""


def _endpoint(settings: dict[str, Any]) -> str:
    url = str(settings["url"]).rstrip("/")
    if settings["style"] == "ollama":
        return f"{url}/api/chat"
    return f"{url}/chat/completions" if url.endswith("/v1") else f"{url}/v1/chat/completions"


def _post(url: str, body: dict[str, Any], timeout: float, api_key: str = "") -> dict[str, Any]:
    from backend.app.security.outbound import open_url  # noqa: PLC0415
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with open_url(request, timeout) as response:
            raw = response.read(MAX_ANSWER_BYTES + 1)
    except urllib.error.HTTPError as error:
        detail = error.read(400).decode("utf-8", "replace").strip()
        raise ModelError(f"The model server answered {error.code}{': ' + detail if detail else ''}") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        reason = getattr(error, "reason", error)
        raise ModelError(f"The model server at {url.split('/api/')[0].split('/v1/')[0]} cannot be reached ({reason})") from None
    if len(raw) > MAX_ANSWER_BYTES:
        raise ModelError("The model's answer is too long")
    try:
        return json.loads(raw)
    except ValueError:
        raise ModelError("The model server's answer is not JSON (is the address and server type right?)") from None


def _arguments(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _wire_messages(messages: list[dict[str, Any]], style: str) -> list[dict[str, Any]]:
    """Our messages ({role, content, toolCalls?, toolCallId?}) in the server's own shape."""
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("toolCalls"):
            calls = [{"id": c["id"], "type": "function",
                      "function": {"name": c["name"], "arguments": c["arguments"] if style == "ollama" else json.dumps(c["arguments"])}}
                     for c in m["toolCalls"]]
            out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        elif m["role"] == "tool":
            out.append({"role": "tool", "content": m["content"], "tool_call_id": m.get("toolCallId", ""), "name": m.get("name", "")})
        else:
            out.append({"role": m["role"], "content": m.get("content") or ""})
    return out


def chat(settings: dict[str, Any], messages: list[dict[str, Any]], tools: list[dict[str, Any]], api_key: str = "") -> dict[str, Any]:
    """One turn of the model: {"content", "toolCalls"}. tools: [{name, description, parameters (JSON schema)}]."""
    wire_tools = [{"type": "function", "function": t} for t in tools]
    body: dict[str, Any] = {"model": settings["model"], "messages": _wire_messages(messages, settings["style"]), "stream": False}
    if wire_tools:
        body["tools"] = wire_tools
    if settings["style"] == "ollama":
        body["options"] = {"temperature": settings["temperature"]}
    else:
        body["temperature"] = settings["temperature"]
    answer = _post(_endpoint(settings), body, float(settings["timeoutSeconds"]), api_key)
    if settings["style"] == "ollama":
        message = answer.get("message") or {}
    else:
        choices = answer.get("choices") or [{}]
        message = (choices[0] or {}).get("message") or {}
    if not isinstance(message, dict):
        raise ModelError("The model server's answer has no message")
    calls = []
    for index, call in enumerate(message.get("tool_calls") or []):
        function = (call or {}).get("function") or {}
        if function.get("name"):
            calls.append({"id": str(call.get("id") or f"call_{index}"), "name": str(function["name"]),
                          "arguments": _arguments(function.get("arguments"))})
    return {"content": str(message.get("content") or ""), "toolCalls": calls}


def test(settings: dict[str, Any], api_key: str = "") -> dict[str, Any]:
    """Admin → AI → Test: a one-line question with no tools."""
    answer = chat(settings, [{"role": "user", "content": "Reply with the single word: ready"}], [], api_key)
    return {"ok": True, "reply": answer["content"][:200], "model": settings["model"]}
