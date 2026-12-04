"""Ask AI (a model on the organisation's own server, answering within the asker's rights) and MCP.

    GET    /api/ai/status                         signed in: is Ask AI on, may I use it, which tools I have
    POST   /api/ai/chat                           {"messages": [{role, content}]} -> {"reply", "steps", "notes"}; Ask AI right
    POST   /api/ai/decision                       {"proposal", "answer": yes|no, "outcome": done|failed|declined}: the
                                                  person's answer to a proposed change, for the audit trail
    GET    /api/admin/ai                          Admin → AI: model server, model, MCP servers (no keys or tokens)
    PUT    /api/admin/ai                          change them ({"apiKey": ""} removes the key)
    POST   /api/admin/ai/test                     a one-line question to the model server
    POST   /api/admin/ai/mcp-servers              add an outside MCP server {name, url, token?, rights, enabled}
    PUT    /api/admin/ai/mcp-servers/{id}         change one
    DELETE /api/admin/ai/mcp-servers/{id}         remove one
    POST   /api/admin/ai/mcp-servers/{id}/test    connect and list its tools
    POST   /mcp                                   this service as an MCP server (Streamable HTTP, JSON answers) for
                                                  outside AI tools: API key (X-API-Key or Authorization: Bearer);
                                                  the report tools, within the key's folders
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from backend.app.ai import assistant, mcp_client, model, settings as ai_settings, tools

MCP_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    json_body = ctx.json_body

    def caller_of(request: Request) -> tools.Caller:
        """A signed-in person (or the admin token) with the Ask AI right."""
        if request.headers.get("X-Admin-Token"):
            ctx.require_admin(request, "admin")
            return tools.Caller.of_session(request, None)
        session = ctx.current_session(request)
        if session is None:
            raise HTTPException(status_code=401, detail="Sign in first")
        caller = tools.Caller.of_session(request, session)
        if "ai" not in caller.rights:
            raise HTTPException(status_code=403, detail="Your account does not have the Ask AI right")
        return caller

    def actor(request: Request) -> str:
        return getattr(request.state, "actor", "") or "admin"

    def bad(exc: Exception) -> HTTPException:
        return HTTPException(status_code=422, detail=str(exc))

    # ------------------------------------------------------------------ Ask AI
    @app.get("/api/ai/status")
    def ai_status(request: Request) -> dict[str, Any]:
        session = ctx.current_session(request)
        if session is None and not request.headers.get("X-Admin-Token"):
            raise HTTPException(status_code=401, detail="Sign in first")
        if session is None:
            ctx.require_admin(request, "admin")
        caller = tools.Caller.of_session(request, session)
        config = ai_settings.load()
        return {"enabled": config["enabled"], "allowed": "ai" in caller.rights, "model": config["model"] if config["enabled"] else "",
                "tools": [t.name for t in tools.allowed_tools(caller)] if "ai" in caller.rights else [],
                "mcpServers": [s["name"] for s in mcp_client.servers_for(caller.rights)] if "ai" in caller.rights else []}

    @app.post("/api/ai/chat")
    async def ai_chat(request: Request) -> dict[str, Any]:
        caller = caller_of(request)
        payload = await json_body(request)
        try:
            return await run_in_threadpool(assistant.ask, ctx, caller, payload.get("messages"))
        except ValueError as exc:
            raise bad(exc) from None
        except assistant.AssistantError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None

    @app.post("/api/ai/decision")
    async def ai_decision(request: Request) -> dict[str, Any]:
        """The person's Yes or No on a proposal card. The change itself (after Yes) is audited by its own endpoint with
        "aiProposal" in its details; this event ties the two together, and records a No as well."""
        caller = caller_of(request)
        payload = await json_body(request)
        proposal_id = str(payload.get("proposal") or "")
        answer = str(payload.get("answer") or "")
        outcome = str(payload.get("outcome") or ("declined" if answer == "no" else ""))
        if not (len(proposal_id) == 12 and all(c in "0123456789abcdef" for c in proposal_id)):
            raise HTTPException(status_code=422, detail="proposal: the 12-character id of a proposal")
        if answer not in ("yes", "no") or outcome not in ("done", "failed", "declined"):
            raise HTTPException(status_code=422, detail="answer: yes or no; outcome: done, failed or declined")
        known = assistant.proposal(proposal_id)
        if known is not None and known["person"] != caller.name:
            raise HTTPException(status_code=403, detail="This proposal was made to someone else")
        details: dict[str, Any] = {"outcome": outcome, "known": known is not None}
        if known is not None:
            details.update({"title": known["title"], "request": f"{known['method']} {known['path']}"})
        message = str(payload.get("message") or "")[:300]
        if message:
            details["message"] = message
        ctx.audit_event(request, f"ai.proposal.{answer}", proposal_id, details)
        return {"ok": True}

    # ------------------------------------------------------------------ Admin → AI
    @app.get("/api/admin/ai")
    def admin_ai(request: Request) -> dict[str, Any]:
        ctx.require_admin(request, "admin")
        return {**ai_settings.view(), "styles": list(ai_settings.STYLES),
                "tools": [{"name": t.name, "description": t.description, "rights": list(t.rights), "alsoNeeds": list(t.all_rights),
                          "proposes": t.writes, "forKeys": t.for_keys} for t in tools.TOOLS]}

    @app.put("/api/admin/ai")
    async def admin_ai_save(request: Request) -> dict[str, Any]:
        ctx.require_admin(request, "admin")
        payload = await json_body(request)
        try:
            return await run_in_threadpool(ai_settings.save_model, payload, actor(request))
        except ValueError as exc:
            raise bad(exc) from None

    @app.post("/api/admin/ai/test")
    async def admin_ai_test(request: Request) -> dict[str, Any]:
        ctx.require_admin(request, "admin")
        try:
            return await run_in_threadpool(model.test, ai_settings.load(), ai_settings.get_secret("model"))
        except model.ModelError as exc:
            return {"ok": False, "error": str(exc)}

    @app.post("/api/admin/ai/mcp-servers")
    async def admin_mcp_add(request: Request) -> dict[str, Any]:
        ctx.require_admin(request, "admin")
        payload = await json_body(request)
        try:
            return await run_in_threadpool(ai_settings.add_server, payload, actor(request))
        except ValueError as exc:
            raise bad(exc) from None

    def found(server_id: str) -> dict[str, Any]:
        server = next((s for s in ai_settings.load()["mcpServers"] if s["id"] == server_id), None)
        if server is None:
            raise HTTPException(status_code=404, detail="MCP server not found")
        return server

    @app.put("/api/admin/ai/mcp-servers/{server_id}")
    async def admin_mcp_update(server_id: str, request: Request) -> dict[str, Any]:
        ctx.require_admin(request, "admin")
        payload = await json_body(request)
        found(server_id)
        try:
            record = await run_in_threadpool(ai_settings.update_server, server_id, payload, actor(request))
        except ValueError as exc:
            raise bad(exc) from None
        mcp_client.forget(server_id)
        return record

    @app.delete("/api/admin/ai/mcp-servers/{server_id}")
    async def admin_mcp_delete(server_id: str, request: Request) -> dict[str, Any]:
        ctx.require_admin(request, "admin")
        found(server_id)
        await run_in_threadpool(ai_settings.delete_server, server_id, actor(request))
        mcp_client.forget(server_id)
        return {"deleted": server_id}

    @app.post("/api/admin/ai/mcp-servers/{server_id}/test")
    async def admin_mcp_test(server_id: str, request: Request) -> dict[str, Any]:
        ctx.require_admin(request, "admin")
        server = found(server_id)
        try:
            listed = await run_in_threadpool(mcp_client.list_tools, server, True)
        except mcp_client.McpError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "tools": [{"name": t["name"], "description": str(t.get("description") or "")[:200]} for t in listed]}

    # ------------------------------------------------------------------ this service as an MCP server
    def mcp_caller(request: Request) -> tools.Caller:
        if not ai_settings.load()["mcpServer"]:
            raise HTTPException(status_code=404, detail="The MCP server is off (Admin → AI)")
        access = ctx.require_report_access(request, scope="mcp")         # API key (its folders, rate limit, addresses) or a sign-in
        scope = getattr(request.state, "report_scope", None)
        if scope and scope[0] == "key":
            return tools.Caller.of_key(request, scope[1])
        if scope and scope[0] == "user":
            return tools.Caller.of_session(request, scope[1])
        if access == "admin-token":
            return tools.Caller.of_session(request, None)
        raise HTTPException(status_code=401, detail="The MCP server needs an API key (X-API-Key or Authorization: Bearer)")

    def rpc(message_id: Any, result: Any = None, error: tuple[int, str] | None = None) -> dict[str, Any]:
        if error:
            return {"jsonrpc": "2.0", "id": message_id, "error": {"code": error[0], "message": error[1]}}
        return {"jsonrpc": "2.0", "id": message_id, "result": result}

    def handle(caller: tools.Caller, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return rpc(None, error=(-32600, "Invalid request"))
        method, params, message_id = message["method"], message.get("params") or {}, message.get("id")
        if "id" not in message:                                  # a notification (e.g. notifications/initialized)
            return None
        if method == "initialize":
            asked = str(params.get("protocolVersion") or "")
            return rpc(message_id, {"protocolVersion": asked if asked in MCP_PROTOCOLS else MCP_PROTOCOLS[0],
                                    "capabilities": {"tools": {"listChanged": False}},
                                    "serverInfo": {"name": "reporting-service", "version": "1"},
                                    "instructions": "Reports this API key may run: list_reports, describe_report, report_data."})
        if method == "ping":
            return rpc(message_id, {})
        if method == "tools/list":
            return rpc(message_id, {"tools": [{"name": t.name, "description": t.description, "inputSchema": t.parameters}
                                              for t in tools.allowed_tools(caller) if not t.writes]})
        if method == "tools/call":
            name = str(params.get("name") or "")
            if any(t.name == name and t.writes for t in tools.TOOLS):       # proposals need Ask AI's Yes / No card
                name = f"{name} (only in Ask AI)"
            text = tools.run_tool(ctx, caller, name, params.get("arguments") or {})
            failed = not caller.trail[-1]["ok"]
            ctx.audit_event(caller.request, "ai.mcp.call", name, {"ok": not failed})
            return rpc(message_id, {"content": [{"type": "text", "text": text}], "isError": failed})
        return rpc(message_id, error=(-32601, f"Method not found: {method}"))

    @app.post("/mcp")
    async def mcp_server(request: Request) -> Response:
        caller = mcp_caller(request)
        try:
            body = json.loads(await request.body() or b"null")
        except ValueError:
            return JSONResponse(rpc(None, error=(-32700, "Parse error")), status_code=400)
        batch = body if isinstance(body, list) else [body]
        answers = [a for a in [await run_in_threadpool(handle, caller, m) for m in batch[:20]] if a is not None]
        if not answers:
            return Response(status_code=202)
        return JSONResponse(answers if isinstance(body, list) else answers[0])

    @app.get("/mcp")
    def mcp_no_stream(request: Request) -> Response:
        mcp_caller(request)
        return JSONResponse({"detail": "This MCP server answers POST requests only (no event stream)"}, status_code=405,
                            headers={"Allow": "POST"})
