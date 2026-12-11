"""/server portal API (login session): repository, run, resources, copy/move, upload/download, folders."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from defusedxml import ElementTree as SafeET
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.background import BackgroundTask

from backend.app import deployed, limits
from backend.app.analytics import bundle as analytics_bundle, store as analytics_store
from backend.app.connectors import tempfiles
from backend.app.connectors.profiles import profiles_in
from backend.app.constants import OUTPUT_FORMATS, REPORT_ID_PATTERN, SESSION_COOKIE, WORKSPACE_META
from backend.app.definitions import clean_folder
from backend.app.logs import LOG
from backend.app.mrd import parse_report_definition_xml, render_report_definition_xml
from backend.app.security import permissions, shared_state, tokens
from backend.app.security.access import client_address, enabled_areas
from backend.app.security.headers import is_https, set_session_cookies
from backend.app.security.users import (
    check_user_password,
    derived_role,
    find_user,
    is_expired,
    is_super_admin,
    load_users,
    make_session_cookie,
    password_needs_upgrade,
    read_session_cookie,
    role_at_least,
    session_lifetime_seconds,
    set_user_password,
    spend_password_check,
    user_rights,
)
from backend.app.services import access
from backend.app.services.export_zip import build_zip, safe_name
from backend.app.storage.files import add_saved_folder, list_saved_folders, move_target, normalize_folder_path


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    """Add the server portal endpoints to the app."""
    admin_report_payload = ctx.admin_report_payload
    connection_summary = ctx.connection_summary
    current_session = ctx.current_session
    delete_published_report = ctx.delete_published_report
    delete_repository_folder = ctx.delete_repository_folder
    folder_contents = ctx.folder_contents
    free_report_id = ctx.free_report_id
    json_body = ctx.json_body
    now_iso = ctx.now_iso
    published_report_summaries = ctx.published_report_summaries
    record_history = ctx.record_history
    reports_by_id = ctx.reports_by_id
    require_json_request = ctx.require_json_request
    require_session = ctx.require_session
    resource_details = ctx.resource_details
    run_definition_file = ctx.run_definition_file
    save_report_payload = ctx.save_report_payload
    session_view = ctx.session_view
    sync_workspace_copy = ctx.sync_workspace_copy

    @app.post("/api/server/login")
    async def server_login(request: Request) -> JSONResponse:
        require_json_request(request)
        payload = await json_body(request)
        username = str(payload.get("username", "")).strip()
        password = str(payload.get("password", ""))
        client = client_address(request)
        # Admin → Limits → Sign-in: wrong passwords per account, and a wider limit per computer (many names tried).
        # Counted in the store, so on every instance.
        max_failures = int(limits.value("REPORTING_LOGIN_MAX_FAILURES"))
        lock_minutes = int(limits.value("REPORTING_LOGIN_LOCK_MINUTES"))
        window = lock_minutes * 60
        account = shared_state.account_key(username) if username else ""
        computer_limit = max(10, max_failures * 2)

        def locked(message: str, key: str, limit: int, failed: int) -> HTTPException:
            """429 with the seconds left, so the sign-in page can count down."""
            seconds = shared_state.seconds_until_below(key, window, limit) or window
            return HTTPException(status_code=429, headers={"Retry-After": str(seconds)},
                                 detail={"message": message, "attemptsLeft": 0, "failed": failed, "maxFailures": max_failures,
                                         "lockMinutes": lock_minutes, "retryAfter": seconds})

        if shared_state.recent_failures(client, window) >= computer_limit:
            raise locked("Too many failed sign-ins from this computer. Wait for the timer, then try again", client, computer_limit,
                         computer_limit)
        if account and shared_state.recent_failures(account, window) >= max_failures:
            shared_state.record_failure(client, window, of=account)  # hammering a locked account still counts for the computer
            raise locked(f"This account is locked after {max_failures} wrong passwords. Wait for the timer, or ask an administrator "
                         "to set a new password", account, max_failures, max_failures)
        # Counted BEFORE the password is checked, and taken back when it was right: a hundred guesses sent at the same
        # moment (to several instances) get max_failures answers, not a hundred.
        tried = [shared_state.record_failure(client, window, of=account)]
        if account:
            tried.append(shared_state.record_failure(account, window))
            if shared_state.recent_failures(account, window) > max_failures:
                shared_state.forget_failure(tried[1])            # a refused try does not make the lock longer
                raise locked(f"This account is locked after {max_failures} wrong passwords. Wait for the timer, or ask an administrator "
                             "to set a new password", account, max_failures, max_failures)
        user = find_user(username) if username else None
        session_user, version = "", 0
        if user is None or user.get("disabled") or not password:
            spend_password_check(password)     # an unknown name takes as long as a real one: the time tells nothing
        elif check_user_password(user, password):
            if is_expired(user):
                for row in tried:
                    shared_state.forget_failure(row)
                ctx.audit_event(request, "auth.login_failed", username[:64], {"reason": "the setup admin's time is over"},
                                actor=user["username"], actor_type="user")
                raise HTTPException(status_code=403, detail="This setup account is switched off: its time is over. Sign in with your own "
                                    "admin account, or run 'python -m backend.app.setup' on the server for a new 24 hours")
            session_user, version = user["username"], int(user.get("sessionVersion", 0))
        if not session_user:
            # A name that is no account is not written down: people type their password into the wrong box
            named = str(user["username"])[:64] if user is not None else "(no such account)" if username else "?"
            LOG.warning("Failed /server sign-in for user %r from %s", named, client)
            ctx.audit_event(request, "auth.login_failed", named, {"reason": "wrong username or password"},
                            actor=named, actor_type="anonymous")
            if not load_users():
                raise HTTPException(status_code=401, detail="There are no accounts yet. On the server, in the project folder, run: "
                                    "python -m backend.app.setup")
            failed = min(max_failures, shared_state.recent_failures(account, window)) if account else 0
            left = max(0, max_failures - failed)
            if left == 0:
                raise locked(f"We could not sign you in with this username and password ({failed} of {max_failures}). This name is now locked for {lock_minutes} "
                             f"minute{'s' if lock_minutes != 1 else ''}", account, max_failures, failed)
            # every wrong password says how many are used and how many are left (Admin → Limits → Sign-in sets both numbers)
            raise HTTPException(status_code=401, detail={
                "message": f"We could not sign you in with this username and password. Check the spelling of both, or request an account if you have none. {failed} failed, {left} more attempt{'s' if left != 1 else ''} before a "
                           f"{lock_minutes}-minute lock", "attemptsLeft": left, "failed": failed, "maxFailures": max_failures,
                "lockMinutes": lock_minutes})
        # only this account's wrong tries: signing in with one's own account must not wipe the count of other names tried
        shared_state.clear_failures(client, of=account)
        shared_state.clear_failures(account)
        from backend.app.db.people import put_user  # noqa: PLC0415
        user["lastLoginAt"] = now_iso()
        if password_needs_upgrade(user):  # older, weaker hash: replace it now that we know the password
            set_user_password(user, password)
        put_user(user)                    # only this account's row changes
        rights = sorted(user_rights(user))
        super_admin = is_super_admin(user)
        role = derived_role(set(rights), super_admin)
        LOG.info("User %s signed in (%s)", session_user, ", ".join(rights) or "no rights")
        ctx.audit_event(request, "auth.login", session_user, {"rights": rights},
                        actor=session_user, actor_type="user")
        cookie = make_session_cookie(session_user, version)
        nonce = (read_session_cookie(cookie) or {}).get("n", "")
        agent = shared_state.describe_agent(request.headers.get("user-agent", ""), client)
        previous = shared_state.claim_session(session_user, nonce, agent, session_lifetime_seconds())
        if previous:
            LOG.info("User %s signed in on %s; the session on %s ends in %ss", session_user, agent, previous["agent"], shared_state.grace_seconds())
            ctx.audit_event(request, "auth.session_replaced", session_user, {"old": previous["agent"], "new": agent},
                            actor=session_user, actor_type="user")
        response = JSONResponse({"username": session_user, "role": role, "rights": rights,
                                 "superAdmin": super_admin,
                                 "mustChangePassword": bool(user.get("mustChangePassword")),
                                 "replacedOther": {"by": previous["agent"], "seconds": shared_state.grace_seconds()} if previous else None})
        # HTTPS directly or through a trusted proxy (X-Forwarded-Proto), or forced by the setting
        secure = is_https(request) or os.getenv("REPORTING_SECURE_COOKIES", "false").strip().lower() == "true"
        set_session_cookies(response, cookie, tokens.issue(session_user, version, nonce, session_lifetime_seconds()),
                            tokens.access_lifetime_seconds(), session_lifetime_seconds(), secure)
        return response

    @app.post("/api/server/logout")
    def server_logout(request: Request) -> JSONResponse:
        session = current_session(request)
        if session is not None:
            shared_state.revoke_session(session["nonce"], session_lifetime_seconds())  # on every instance
            shared_state.release_session(session["username"], session["nonce"])
            tokens.forget_family(str(session["nonce"] or ""))
            LOG.info("User %s signed out of /server", session["username"])
            ctx.audit_event(request, "auth.logout", session["username"], actor=session["username"], actor_type="user")
        response = JSONResponse({"status": "signed-out"})
        response.delete_cookie(SESSION_COOKIE, path="/")
        response.delete_cookie(tokens.REFRESH_COOKIE, path="/")
        return response

    @app.post("/api/server/refresh")
    def server_refresh(request: Request) -> dict[str, Any]:
        """Refresh the access token now (a browser never needs this: any request does it on its own). 401 when the
        session is over."""
        session = current_session(request)
        if session is None:
            raise HTTPException(status_code=401, detail="Sign in first")
        return {"username": session["username"], "accessSeconds": tokens.access_lifetime_seconds()}

    @app.get("/api/server/me")
    def server_me(request: Request) -> dict[str, Any]:
        """Who is signed in and which parts they may open (every page's app menu asks this)."""
        session = current_session(request)
        if session is None:
            raise HTTPException(status_code=401, detail="Sign in first")
        view = session_view(session)
        if session.get("superAdmin") and session.get("username"):     # the menu warns a super admin without recovery codes
            from backend.app.db import people  # noqa: PLC0415
            from backend.app.security import recovery  # noqa: PLC0415
            row = people.find_user_row(str(session["username"]))
            if row is not None:
                view["recoveryCodesLeft"] = recovery.codes_state(row["userId"])["left"]
        from backend.app import ui_style  # noqa: PLC0415
        try:
            view["style"] = ui_style.user_style(str(session.get("username") or ""))   # None: the admin's default
        except Exception:  # noqa: BLE001 - the page style must never stop the menu from loading
            view["style"] = None
        view["defaultStyle"] = ui_style.default_style()
        return view

    @app.put("/api/server/me/style")
    async def server_my_style(request: Request) -> dict[str, Any]:
        """{"style": "unikrew" | "pixelfx" | "studio" | "bold" | ""}: this user's own page style ("" = the admin's default)."""
        from backend.app import ui_style  # noqa: PLC0415
        session = current_session(request)
        if session is None:
            raise HTTPException(status_code=401, detail="Sign in first")
        require_json_request(request)
        payload = await json_body(request)
        try:
            style = ui_style.save_user_style(str(session.get("username") or ""), payload.get("style"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except LookupError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"style": style, "defaultStyle": ui_style.default_style()}

    def samples_only(used: set[str]) -> set[str]:
        """The Analytics samples folder, when nothing but the demo dashboards is in it: the Server does not show it."""
        from backend.app.analytics import samples  # noqa: PLC0415 - the Analytics part is optional
        folder = samples.FOLDER
        return set() if any(f == folder or f.startswith(f"{folder}/") for f in used) else {folder}

    @app.get("/api/server/repository")
    def server_repository(request: Request) -> dict[str, Any]:
        """Only the folders and reports this user may see (folder permissions); each with the user's access."""
        session = require_session(request)
        try:
            folders = list_saved_folders()
        except ValueError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from None
        rules = permissions.load_rules()
        reports = []
        known = deployed.every()
        for item in (published_report_summaries() if access.sees_reports(session) else []):   # reports: the Designer right
            have = permissions.level(session, item["folder"], rules)
            if have >= permissions.RUN:
                reports.append({**item, "access": permissions.NAMES[have], **deployed.of_report(ctx, item["id"], item["folder"], known)})
        dashboards = []
        if "analytics" in enabled_areas() and access.sees_dashboards(session):   # dashboards: the Analytics right; same folders and permissions
            for item in analytics_store.dashboards():
                if item.get("sample"):                   # demo dashboards (synthetic data) stay in Analytics only
                    continue
                folder = item.get("folder") or "Analytics"
                have = permissions.level(session, folder, rules)
                if have >= permissions.RUN:
                    dashboards.append({"id": item["id"], "name": item.get("name", ""), "folder": folder, "description": item.get("description") or "",
                                       "tiles": len(item.get("tiles") or []), "owner": item.get("owner"), "updatedAt": item.get("updatedAt"),
                                       "access": permissions.NAMES[have], **deployed.of_dashboard(item, known)})
        seen_folders = {r["folder"] for r in reports} | {d["folder"] for d in dashboards}
        folders = sorted((set(folders) | {d["folder"] for d in dashboards}) - {"General"} - samples_only(seen_folders))   # General = the top level
        visible = [f for f in folders if permissions.level(session, f, rules) >= permissions.RUN
                   or any(s == f or s.startswith(f"{f}/") for s in seen_folders)]
        return {"folders": visible, "reports": sorted(reports, key=lambda item: item["title"].casefold()),
                "dashboards": sorted(dashboards, key=lambda item: item["name"].casefold()),
                "user": session_view(session), "folderAccess": {f: permissions.NAMES[permissions.level(session, f, rules)] for f in visible},
                "shows": {"reports": access.sees_reports(session), "dashboards": access.sees_dashboards(session)}}

    def report_at(session: dict[str, Any], report_id: str, request: Request, needed: int) -> Any:
        """The report in ?folder= (the same ID may be used in several folders), if this user may use it at `needed`."""
        access.require_server_reports(session)
        return ctx.require_report(session, report_id, needed, folder=clean_folder(request.query_params.get("folder")))

    @app.post("/api/server/reports/{report_id}/run")
    async def server_run_report(report_id: str, request: Request) -> Response:
        session = require_session(request)
        definition = report_at(session, report_id, request, permissions.RUN)
        payload = await json_body(request)
        return run_definition_file(definition, payload, request.url.path, "server-session",
                                   fixed_connection=True, user=session["username"], session=session, request=request)

    @app.post("/api/server/folders")
    async def server_create_folder(request: Request) -> dict[str, Any]:
        session = require_session(request, "designer")
        payload = await json_body(request)
        try:
            folder = normalize_folder_path(payload.get("path", ""))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        ctx.require_folder(session, folder.rsplit("/", 1)[0] if "/" in folder else "", permissions.MANAGE)
        return {"folder": folder, "folders": add_saved_folder(folder)}

    @app.delete("/api/server/folders")
    async def server_delete_folder(request: Request) -> dict[str, Any]:
        session = require_session(request, "admin")
        payload = await json_body(request)
        try:
            folder = normalize_folder_path(payload.get("path", ""))
            move_to = move_target(payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if move_to:
            ctx.require_folder(session, move_to, permissions.MANAGE)
        return delete_repository_folder(folder, payload.get("recursive") is True, session["username"], move_to)

    @app.get("/api/server/folders/contents")
    def server_folder_contents(path: str, request: Request) -> dict[str, Any]:
        """What deleting a folder would remove (shown in the confirmation)."""
        session = require_session(request)
        try:
            folder = normalize_folder_path(path)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        ctx.require_folder(session, folder, permissions.RUN)
        return {"folder": folder, **folder_contents(folder)}

    @app.delete("/api/server/reports/{report_id}")
    def server_delete_report(report_id: str, request: Request) -> dict[str, str]:
        session = require_session(request, "admin")
        definition = report_at(session, report_id, request, permissions.MANAGE)
        result = delete_published_report(report_id, definition.folder)
        record_history(report_id, "deleted", session["username"], folder=definition.folder)
        LOG.info("Report %s removed from the server by %s", report_id, session["username"])
        return result

    @app.get("/api/server/reports/{report_id}")
    def server_report_details(report_id: str, request: Request) -> dict[str, Any]:
        session = require_session(request)
        definition = report_at(session, report_id, request, permissions.RUN)
        return {**resource_details(definition, session), "access": permissions.NAMES[ctx.report_level(session, definition)]}

    @app.put("/api/server/reports/{report_id}")
    async def server_edit_report(report_id: str, request: Request) -> dict[str, Any]:
        """Edit a published report's properties: title, description, formats, data adapter, the questions
        (label, help, required, default, allowed values) and, for designers, the query.
        Linking a data source (connectionId alone) needs only the Manage permission on the report's folder."""
        session = require_session(request)
        definition = report_at(session, report_id, request, permissions.MANAGE)
        changes = await json_body(request)
        if set(changes) - {"connectionId"} and not role_at_least(session["role"], "designer"):
            raise HTTPException(status_code=403, detail="This needs a designer account; you may link the report to another data source")
        if "connectionId" in changes and not any(item["id"] == str(changes["connectionId"] or "").strip()
                                                 for item in profiles_in("server")):
            raise HTTPException(status_code=422, detail=f"There is no data source {changes['connectionId']!s} on the Report Server")
        payload = copy.deepcopy(definition.editor_config)
        for key in ("title", "description"):
            if key in changes:
                payload[key] = str(changes[key] or "")[:300 if key == "title" else 2000]
        if "formats" in changes:
            formats = [f for f in changes["formats"] if f in OUTPUT_FORMATS] if isinstance(changes["formats"], list) else []
            if not formats:
                raise HTTPException(status_code=422, detail="Enable at least one output format")
            payload["formats"] = formats
        if "defaultFormat" in changes:
            payload["defaultFormat"] = str(changes["defaultFormat"])
        if "exportSlices" in changes:                     # years of data: big exports read a slice at a time (slices.py)
            from backend.app import slices  # noqa: PLC0415
            try:
                setting = slices.clean(changes["exportSlices"], payload.get("parameters") or [])
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            if setting:
                payload["exportSlices"] = setting
            else:
                payload.pop("exportSlices", None)
        if payload.get("defaultFormat") not in payload.get("formats", sorted(OUTPUT_FORMATS)):
            payload["defaultFormat"] = payload.get("formats", ["pdf"])[0]
        if "connectionId" in changes:
            payload["connectionId"] = str(changes["connectionId"] or "").strip()
            wants_sql = str(payload.get("queryLanguage", "")).lower() == "sql"
            if (ctx.adapter_kind(payload["connectionId"]) != "mongodb") != wants_sql:
                raise HTTPException(status_code=422, detail="Choose a data adapter of the same kind as the query: "
                                                            + ("a SQL database" if wants_sql else "MongoDB"))
        if isinstance(changes.get("parameters"), list):
            edits = {str(item.get("name")): item for item in changes["parameters"] if isinstance(item, dict)}
            for parameter in payload.get("parameters", []):
                edit = edits.get(str(parameter.get("name")))
                if not edit or parameter.get("prompt") is False:
                    continue
                for key in ("label", "description", "required", "default", "allowedValues"):
                    if key in edit:
                        parameter[key] = edit[key]
                if parameter.get("default") in ("", None):
                    parameter.pop("default", None)
        if "querySource" in changes:
            payload["querySource"] = str(changes["querySource"] or "")
            if changes.get("queryLanguage") in ("mongosh", "json", "python"):
                payload["queryLanguage"] = changes["queryLanguage"]
            if "collection" in changes:
                payload["collection"] = str(changes["collection"] or "").strip()
        saved = save_report_payload(payload, expected_id=report_id, previous=definition, action="edited", user=session["username"])
        changed = sorted(k for k in changes if k in ("title", "description", "formats", "defaultFormat", "connectionId", "parameters", "querySource"))
        sync_workspace_copy(saved, lambda data: data.update({k: copy.deepcopy(saved.editor_config.get(k)) for k in
                                                                ("title", "description", "formats", "defaultFormat",
                                                                 "parameters", "querySource", "queryLanguage", "collection")
                                                                if k in saved.editor_config}), by=session["username"])
        draft = ctx.find_workspace_entry(report_id, saved.folder) if "connectionId" in changes else None
        if draft is not None:                                  # the next publish of the draft keeps this link
            before = str(draft[1].get("connectionId") or "")
            if before and ctx.counterpart(saved.connection_id, "designer") == saved.connection_id:
                sync_workspace_copy(saved, lambda data: data.update({"connectionId": saved.connection_id}), by=session["username"])
            elif before:
                ctx.remember_counterpart(before, "server", saved.connection_id)
        record_history(report_id, "edited", session["username"], ", ".join(changed), folder=saved.folder)
        return resource_details(saved, session)

    @app.post("/api/server/reports/{report_id}/copy")
    async def server_copy_report(report_id: str, request: Request) -> dict[str, Any]:
        session = require_session(request, "designer")
        definition = report_at(session, report_id, request, permissions.RUN)
        body = await json_body(request, optional=True)
        payload = copy.deepcopy(definition.editor_config)
        try:
            payload["folder"] = normalize_folder_path(body.get("folder") or payload.get("folder", "General"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        ctx.require_folder(session, payload["folder"], permissions.MANAGE)
        target = payload["folder"]
        # into another folder the copy keeps its ID (like a report server); in the same folder it needs a new one
        keep_id = target != definition.folder and f"{target}/{report_id}" not in reports_by_id
        new_id = str(body.get("newId") or "").strip() or (report_id if keep_id else free_report_id(report_id, target))
        if f"{target}/{new_id}" in reports_by_id:
            raise HTTPException(status_code=409, detail=f"/{target} already has a report with the ID {new_id}")
        payload["id"] = new_id
        payload["title"] = str(body.get("title") or (definition.title if new_id == report_id else f"{definition.title} (copy)"))[:300]
        saved = save_report_payload(payload, action="copied", user=session["username"])
        add_saved_folder(payload["folder"])
        record_history(new_id, "copied", session["username"], f"from /{definition.ref}", folder=saved.folder)
        return {"report": resource_details(saved, session)}

    @app.post("/api/server/reports/{report_id}/move")
    async def server_move_report(report_id: str, request: Request) -> dict[str, Any]:
        session = require_session(request, "designer")
        definition = report_at(session, report_id, request, permissions.MANAGE)
        body = await json_body(request)
        try:
            folder = normalize_folder_path(body.get("folder", ""))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        ctx.require_folder(session, folder, permissions.MANAGE)
        before = definition.folder
        payload = {**copy.deepcopy(definition.editor_config), "folder": folder}
        saved = save_report_payload(payload, expected_id=report_id, previous=definition, action="moved", user=session["username"])
        add_saved_folder(folder)
        record_history(report_id, "moved", session["username"], f"{before} → {folder}", folder=saved.folder)
        return {"report": resource_details(saved, session)}

    @app.get("/api/server/reports/{report_id}/file")
    def server_download_report(report_id: str, request: Request) -> Response:
        """The whole report (query, parameters, data adapter, band design, images) as one .mrd file."""
        session = require_session(request, "designer")
        definition = report_at(session, report_id, request, permissions.MANAGE)  # the file holds the query
        return Response(render_report_definition_xml(admin_report_payload(definition)), media_type="application/xml; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{report_id}.mrd"'})

    @app.get("/api/server/export")
    def server_export_zip(request: Request, folder: str = "", reports: bool = True, dashboards: bool = True) -> Response:
        """A ZIP of the repository (or of one folder and what is below it): .mrd and .mdash files in their server
        folders, with an index of which item is in which folder. Only what this user may manage."""
        session = require_session(request, "designer")
        try:
            scope = normalize_folder_path(folder) if folder.strip() else ""
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        rules = permissions.load_rules()

        def wanted(path: str) -> bool:
            return (not scope or path == scope or path.startswith(f"{scope}/")) and permissions.level(session, path, rules) >= permissions.MANAGE

        report_items = [] if not reports else [
            {"folder": item.folder, "id": item.report_id, "title": item.title, "dataSource": item.connection_id,
             "content": lambda item=item: render_report_definition_xml(admin_report_payload(item))}
            for item in list(reports_by_id.values()) if wanted(item.folder)]
        boards = [] if not dashboards or "analytics" not in enabled_areas() else [
            {"folder": item.get("folder") or "Analytics", "id": item["id"], "title": item.get("name") or item["id"],
             "datasets": ", ".join((found or {}).get("name", "") for found in map(analytics_store.dataset, analytics_bundle.used_datasets(item)) if found),
             "content": lambda item=item: json.dumps(analytics_bundle.export(item), ensure_ascii=False, indent=1)}
            for item in analytics_store.dashboards() if not item.get("sample") and wanted(item.get("folder") or "Analytics")]
        folders = sorted(({path for path in list_saved_folders() if wanted(path)} - samples_only({item["folder"] for item in (*report_items, *boards)}))
                         | {item["folder"] for item in (*report_items, *boards)})
        try:
            handle = tempfile.NamedTemporaryFile(prefix="report-server-export-", suffix=".zip", delete=False)
        except OSError as exc:
            raise HTTPException(status_code=503, detail=str(tempfiles.problem(exc))) from None
        try:
            with handle:
                made = build_zip(handle, report_items, boards, folders, f"/{scope}" if scope else "Everything")
        except Exception:
            os.unlink(handle.name)
            raise
        ctx.audit_event(request, "server.exported", scope or "/", made, actor=session["username"], actor_type="user")
        stem = safe_name(scope.replace("/", "-")) if scope else "everything"
        return FileResponse(handle.name, media_type="application/zip", filename=f"report-server-{stem}-{datetime.now():%Y%m%d-%H%M}.zip",
                            background=BackgroundTask(os.unlink, handle.name))

    @app.post("/api/server/upload")
    async def server_upload_report(request: Request) -> dict[str, Any]:
        """Add a resource: a .mrd file (or a .jrxml) is published into a folder."""
        session = require_session(request, "designer")
        body = await json_body(request)
        content = body.get("content")
        if not isinstance(content, str) or not content.strip():
            raise HTTPException(status_code=400, detail="Choose a .mrd or .jrxml file")
        if len(content.encode("utf-8")) > 12_000_000:
            raise HTTPException(status_code=413, detail="The file is larger than 12 MB")
        warnings: list[str] = []
        try:
            root_tag = SafeET.fromstring(content, forbid_dtd=True).tag.split("}")[-1]
            if root_tag == "jasperReport":
                from backend.app.importers import jrxml as jrxml_import
                imported = jrxml_import.import_jrxml(content, body.get("resources"))   # + its image files
                payload = {**imported["report"], "design": imported["design"]}
                warnings = list(imported.get("warnings") or [])
            else:
                payload = parse_report_definition_xml(content)
        except (ET.ParseError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail=f"The file could not be read: {exc}") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if body.get("newId"):
            payload["id"] = str(body["newId"]).strip()
        if body.get("connectionId"):
            payload["connectionId"] = str(body["connectionId"]).strip()
        if body.get("collection"):
            payload["collection"] = str(body["collection"]).strip()
        try:
            payload["folder"] = normalize_folder_path(body.get("folder") or payload.get("folder") or "General")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        report_id = str(payload.get("id", ""))
        ctx.require_folder(session, payload["folder"], permissions.MANAGE)
        existing = dict.get(reports_by_id, f"{payload['folder']}/{report_id}")   # the same ID in another folder is another report
        exists = existing is not None
        if exists and body.get("replace") is not True:
            raise HTTPException(status_code=409, detail=f"{report_id} is already in /{payload['folder']}; tick “Replace” or give it a new ID")
        saved = save_report_payload(payload, expected_id=report_id if exists else None, previous=existing, action="uploaded", user=session["username"])
        add_saved_folder(payload["folder"])
        record_history(report_id, "uploaded", session["username"], f"{'replaced' if exists else 'new'} in {payload['folder']}", folder=saved.folder)
        return {"report": resource_details(saved, session), "replaced": exists, "warnings": warnings}

    @app.get("/api/server/connections")
    def server_connections(request: Request) -> dict[str, Any]:
        """Every data source of the Report Server, from any folder: a report can be linked to any of them."""
        require_session(request)
        return {"connections": [connection_summary(item["id"]) for item in profiles_in("server")]}

    # ---------------------------------------------------------------- versions (every save of a server report)
    @app.get("/api/server/reports/{report_id}/versions")
    def server_report_versions(report_id: str, request: Request) -> dict[str, Any]:
        session = require_session(request, "designer")
        definition = report_at(session, report_id, request, permissions.MANAGE)
        return {"versions": ctx.list_versions(report_id, definition.folder)}

    @app.get("/api/server/reports/{report_id}/versions/{number}")
    def server_report_version(report_id: str, number: int, request: Request) -> dict[str, Any]:
        session = require_session(request, "designer")
        definition = report_at(session, report_id, request, permissions.MANAGE)
        found = ctx.get_version(report_id, number, definition.folder) if REPORT_ID_PATTERN.fullmatch(report_id) else None
        if not found:
            raise HTTPException(status_code=404, detail="Version not found")
        return found

    @app.post("/api/server/reports/{report_id}/versions/{number}/restore")
    def server_restore_version(report_id: str, number: int, request: Request) -> dict[str, Any]:
        """Make an older version the current one again (as a new version; nothing is lost)."""
        session = require_session(request, "designer")
        require_json_request(request)
        current = report_at(session, report_id, request, permissions.MANAGE)
        found = ctx.get_version(report_id, number, current.folder)
        if not found or not isinstance(found.get("definition"), dict):
            raise HTTPException(status_code=404, detail="Version not found")
        payload = copy.deepcopy(found["definition"])
        payload["folder"] = current.folder  # restoring does not move it
        saved = save_report_payload(payload, expected_id=report_id, previous=current, action=f"restored version {number}", user=session["username"])

        def replace_draft(data: dict[str, Any]) -> None:
            meta = data.get(WORKSPACE_META)
            data.clear()
            data.update(copy.deepcopy(saved.editor_config))
            if meta:
                data[WORKSPACE_META] = meta
            ctx.draft_connections(data)                        # the draft reads from data sources of the Designer
        sync_workspace_copy(saved, replace_draft, by=session["username"])
        record_history(report_id, "restored", session["username"], f"version {number}", folder=saved.folder)
        return {"report": resource_details(saved, session), "versions": ctx.list_versions(report_id, saved.folder)}


    # ---------------------------------------------------------------- folder permissions (administrators)
    @app.get("/api/server/permissions")
    def server_get_permissions(request: Request, path: str = "") -> dict[str, Any]:
        """The rules on one folder ("" = the root), what applies there from parent folders, and every user's result."""
        require_session(request, "admin")
        try:
            folder = normalize_folder_path(path) if path else ""
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        rules = permissions.load_rules()
        entry = {"users": {}, "roles": {}, "groups": {}, **rules.get(folder, {})}
        effective = []
        for user in load_users():
            if user.get("disabled"):
                continue
            rights = user_rights(user)
            role = derived_role(rights, is_super_admin(user))
            if "server" in rights:
                level, why = permissions.explain({"username": user["username"], "role": role}, folder, rules)
            else:
                level, why = permissions.NONE, "no Report Server right"
            effective.append({"username": user["username"], "role": role, "level": permissions.NAMES[level], "why": why})
        inherited = [{"folder": f, **rules[f]} for f in permissions.folder_chain(folder)[1:] if f in rules]
        from backend.app.db.people import load_groups  # noqa: PLC0415
        return {"folder": folder, "rules": entry, "inherited": inherited, "effective": effective,
                "users": sorted(u["username"] for u in load_users()),
                "groups": [{"groupId": g["groupId"], "name": g["name"], "members": g["members"]} for g in load_groups()]}

    @app.put("/api/server/permissions")
    async def server_set_permissions(request: Request) -> dict[str, Any]:
        session = require_session(request, "admin")
        require_json_request(request)
        body = await json_body(request)
        try:
            folder = normalize_folder_path(body["path"]) if body.get("path") else ""
            entry = permissions.clean_entry(body.get("rules"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        known = {str(u["username"]).casefold() for u in load_users()}
        unknown = sorted(name for name in entry["users"] if name not in known)
        if unknown:
            raise HTTPException(status_code=422, detail=f"Unknown user(s): {', '.join(unknown)}")
        permissions.save_rules_for(folder, entry, by=session["username"])
        LOG.info("Permissions of /%s changed by %s: %s", folder, session["username"], entry)
        return server_get_permissions(request, folder)


    @app.post("/api/server/connections/{connection_id}/test")
    def server_test_connection(connection_id: str, request: Request) -> dict[str, Any]:
        """Test a data adapter from a report's Data Source tab (designers and admins; no password is shown)."""
        require_session(request, "designer")
        require_json_request(request)
        return ctx.test_adapter_by_id(connection_id)
