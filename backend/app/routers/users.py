"""/admin → Users: accounts and what each may open (rights), super admins.

Rules:
  * an account with the Admin right manages accounts that are not administrators;
  * only a super admin (or the admin token) may create, change or delete an administrator or super admin,
    or give someone the Admin right / make them super admin;
  * at least one active super admin always remains.

Many accounts at once: POST /api/admin/users/bulk {users: [...], dryRun}. Every row is checked like a single new
account (same rules, same rights checks); rows with a problem are reported and skipped, the others are created.
A row without a password gets a generated one, returned once in the answer (each user must change it at first sign-in).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from backend.app.constants import PASSWORD_ITERATIONS, RIGHT_LABELS, USER_RIGHTS, USER_ROLES, USERNAME_PATTERN
from backend.app.logs import LOG
from backend.app.routers.accounts import EMAIL_PATTERN, PHONE_PATTERN, check_contact
from backend.app.security.users import (
    delete_user,
    find_user,
    is_permanent_super_admin,
    is_super_admin,
    is_temporary,
    load_users,
    needs_first_admin,
    save_user,
    set_user_password,
    user_rights,
    users_lock,
)

BULK_LIMIT = 200                     # accounts per request
PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"   # no 0/O, 1/l/I


def generated_password(length: int = 14) -> str:
    """A random password that is easy to read out (no look-alike letters), with at least one digit."""
    while True:
        value = "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(length))
        if any(ch.isdigit() for ch in value) and any(ch.isupper() for ch in value) and any(ch.islower() for ch in value):
            return value


def problem_of(error: HTTPException) -> dict[str, str]:
    """An HTTPException's detail as {field, message} for one row of a bulk request."""
    detail = error.detail
    if isinstance(detail, dict):
        return {"field": str(detail.get("field") or ""), "message": str(detail.get("message") or detail)}
    return {"field": "", "message": str(detail)}


# Old clients send role instead of rights.
ROLE_RIGHTS = {"viewer": ["server", "runner"], "designer": ["designer", "query", "server", "runner"]}


def _stamp(value: Any) -> float:
    """An ISO time as Unix seconds (0 when missing or broken)."""
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return 0.0


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    """Add the users endpoints to the app."""
    json_body = ctx.json_body
    now_iso = ctx.now_iso
    require_admin = ctx.require_admin
    super_admins_left = ctx.super_admins_left
    user_view = ctx.user_view
    valid_password = ctx.valid_password
    valid_rights = ctx.valid_rights
    valid_role = ctx.valid_role

    def caller_is_super(request: Request) -> bool:
        session = getattr(request.state, "session", None)
        return session is None or bool(session.get("superAdmin"))   # None = the admin token

    def is_administrator(user: dict[str, Any]) -> bool:
        return is_super_admin(user) or "admin" in user_rights(user)

    def apply_access(user: dict[str, Any], payload: dict[str, Any]) -> None:
        if "rights" in payload or "superAdmin" in payload:
            was_super = is_super_admin(user)            # read before "rights" is set (older accounts: role admin)
            user["rights"] = valid_rights(payload.get("rights", sorted(user_rights(user))))
            user["superAdmin"] = bool(payload.get("superAdmin", was_super))
        elif "role" in payload:
            role = valid_role(payload["role"])
            user["superAdmin"] = role == "admin"
            user["rights"] = list(USER_RIGHTS) if role == "admin" else ROLE_RIGHTS[role]
        user.pop("role", None)

    def guard_administrators(request: Request, before: dict[str, Any] | None, after: dict[str, Any] | None) -> None:
        if caller_is_super(request):
            return
        touched = [item for item in (before, after) if item is not None and is_administrator(item)]
        if touched:
            raise HTTPException(status_code=403, detail="Only a super admin may create, change or delete administrators")

    def end_setup_admins(request: Request, users: list[dict[str, Any]], admin: dict[str, Any]) -> list[str]:
        """Once a lasting super admin is made (or helped back in) the setup admin goes, whether its time is over or not."""
        if not is_permanent_super_admin(admin):
            return []
        gone = [item["username"] for item in users if is_temporary(item)]
        users[:] = [item for item in users if not is_temporary(item)]
        for username in gone:
            LOG.info("Setup admin %s removed: a lasting super admin exists", username)
            ctx.audit_event(request, "user.deleted", username, {"reason": "setup admin replaced by a new admin"})
        return gone

    @app.get("/api/admin/users")
    def admin_list_users(request: Request, search: str = "", right: str = "", status: str = "", offset: int = 0,
                         limit: int = 0) -> dict[str, Any]:
        """All accounts, or (with limit) one page of them: search in username, name, e-mail and phone; filter by a
        right or a status (admin, disabled, never, locked-out names are not shown here). total = matches before paging."""
        require_admin(request)
        views = [user_view(item) for item in load_users()]
        needle = search.strip().casefold()
        if needle:
            views = [v for v in views if any(needle in str(v.get(f) or "").casefold() for f in ("username", "fullName", "email", "phone"))]
        if right:
            views = [v for v in views if right in v["rights"] or (right == "admin" and v["superAdmin"])]
        if status == "disabled":
            views = [v for v in views if v["disabled"]]
        elif status == "active":
            views = [v for v in views if not v["disabled"]]
        elif status == "never":
            views = [v for v in views if not v.get("lastLoginAt")]
        elif status == "super":
            views = [v for v in views if v["superAdmin"]]
        views.sort(key=lambda v: (not v["superAdmin"], str(v["username"]).casefold()))
        total = len(views)
        if limit > 0:
            offset = max(0, offset)
            views = views[offset:offset + min(limit, 200)]
        return {"users": views, "total": total, "offset": max(0, offset), "needsFirstAdmin": needs_first_admin(),
                "roles": list(USER_ROLES), "rights": [{"id": right, "label": RIGHT_LABELS[right]} for right in USER_RIGHTS],
                "youAreSuperAdmin": caller_is_super(request)}

    @app.post("/api/admin/users")
    async def admin_create_user(request: Request) -> dict[str, Any]:
        require_admin(request)
        payload = await json_body(request)
        username = str(payload.get("username", "")).strip()
        if not USERNAME_PATTERN.fullmatch(username):
            raise HTTPException(status_code=422, detail="Username: 2-64 letters, numbers, dot, @, _ or -")
        with users_lock():
            return create_user(request, payload, username)

    def prepare_user(request: Request, payload: dict[str, Any], username: str) -> dict[str, Any]:
        """A new account checked (name free, contact, rights the caller may give, password) but not stored yet."""
        if find_user(username) is not None:
            raise HTTPException(status_code=409, detail={"field": "username", "message": "A user with this name already exists"})
        new_user: dict[str, Any] = {"username": username, "sessionVersion": 0, "createdAt": now_iso(),
                                    "createdBy": getattr(request.state, "actor", ""), "mustChangePassword": True,
                                    **check_contact(payload, required_email=payload.get("requireEmail", True) is not False)}
        apply_access(new_user, payload if ("rights" in payload or "superAdmin" in payload or "role" in payload) else {"role": "viewer"})
        guard_administrators(request, None, new_user)
        valid_password(payload.get("password"))
        return new_user

    def create_user(request: Request, payload: dict[str, Any], username: str) -> dict[str, Any]:
        """The rest of admin_create_user, while holding the accounts lock (two admins cannot take one name)."""
        return store_user(request, prepare_user(request, payload, username), payload.get("password"))

    def store_user(request: Request, new_user: dict[str, Any], password: Any) -> dict[str, Any]:
        set_user_password(new_user, valid_password(password))
        username = new_user["username"]
        users = load_users()
        users.append(new_user)
        removed = end_setup_admins(request, users, new_user)
        save_user(new_user, by=getattr(request.state, "actor", ""))
        for gone in removed:
            delete_user(gone)
        LOG.info("User %s created by %s (rights %s%s)", username, getattr(request.state, "actor", "?"),
                 ",".join(new_user["rights"]), ", super admin" if new_user["superAdmin"] else "")
        ctx.audit_event(request, "user.created", username, {"rights": new_user["rights"], "superAdmin": new_user["superAdmin"]})
        return {"user": user_view(new_user), "removedSetupAdmins": removed}

    @app.post("/api/admin/users/bulk")
    async def admin_create_users(request: Request) -> dict[str, Any]:
        """Many accounts at once (a table or a CSV in /admin). dryRun = only check the rows.

        Each row: {username, fullName, email, phone, rights, superAdmin, password}. The answer has one result per row:
        {row, username, status: "ok" (dry run) | "created" | "error", field, message, password (generated only)}.
        """
        require_admin(request)
        payload = await json_body(request)
        rows = payload.get("users")
        if not isinstance(rows, list) or not rows:
            raise HTTPException(status_code=422, detail="users must be a list of accounts")
        if len(rows) > BULK_LIMIT:
            raise HTTPException(status_code=413, detail=f"At most {BULK_LIMIT} accounts at a time")
        dry_run = bool(payload.get("dryRun"))
        require_email = payload.get("requireEmail", True) is not False
        results: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        seen_emails: set[str] = set()
        created = 0
        with users_lock():
            for index, raw in enumerate(rows, start=1):
                row = raw if isinstance(raw, dict) else {}
                username = str(row.get("username", "")).strip()
                result: dict[str, Any] = {"row": index, "username": username}
                results.append(result)
                try:
                    if not USERNAME_PATTERN.fullmatch(username):
                        raise HTTPException(status_code=422, detail={"field": "username", "message": "Username: 2-64 letters, numbers, dot, @, _ or -"})
                    if username.casefold() in seen_names:
                        raise HTTPException(status_code=409, detail={"field": "username", "message": "This name is twice in the list"})
                    email = str(row.get("email") or "").strip().casefold()
                    if email and email in seen_emails:
                        raise HTTPException(status_code=409, detail={"field": "email", "message": "This e-mail address is twice in the list"})
                    fields = {key: row[key] for key in ("fullName", "email", "phone", "rights", "superAdmin") if key in row}
                    generated = not str(row.get("password") or "")
                    password = generated_password() if generated else str(row.get("password"))
                    account = prepare_user(request, {**fields, "password": password, "requireEmail": require_email}, username)
                    seen_names.add(username.casefold())
                    if email:
                        seen_emails.add(email)
                    if dry_run:
                        result.update(status="ok", rights=account["rights"], superAdmin=account["superAdmin"])
                        continue
                    stored = store_user(request, account, password)["user"]
                    created += 1
                    result.update(status="created", rights=stored["rights"], superAdmin=stored["superAdmin"])
                    if generated:
                        result["password"] = password
                except HTTPException as error:
                    result.update(status="error", **problem_of(error))
        failed = sum(1 for item in results if item["status"] == "error")
        if not dry_run:
            LOG.info("Bulk accounts by %s: %d created, %d skipped", getattr(request.state, "actor", "?"), created, failed)
            ctx.audit_event(request, "user.bulkCreated", f"{created} accounts", {"created": created, "skipped": failed})
        return {"results": results, "created": created, "failed": failed, "dryRun": dry_run}

    @app.put("/api/admin/users/{username}")
    async def admin_update_user(username: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        payload = await json_body(request)
        users = load_users()
        user = next((item for item in users if str(item["username"]).casefold() == username.casefold()), None)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        if is_temporary(user) and ("rights" in payload or "superAdmin" in payload or "role" in payload):
            raise HTTPException(status_code=409, detail="The setup admin is temporary: create your own admin instead of changing it")
        before, super_admins_before = dict(user), super_admins_left(users)
        apply_access(user, payload)
        user.update(check_contact({key: payload[key] for key in ("fullName", "email", "phone") if key in payload},
                                  required_email=False, username=user["username"]))
        if "disabled" in payload:
            user["disabled"] = bool(payload["disabled"])
        if payload.get("password"):
            from backend.app.security import recovery  # noqa: PLC0415
            recovery.change_password(user, valid_password(payload["password"]), how="by an administrator", check_reuse=False)
            user["mustChangePassword"] = True                          # set by an admin: the user picks their own next
        guard_administrators(request, before, user)
        if super_admins_before and not super_admins_left(users):
            raise HTTPException(status_code=409, detail="Keep at least one active super admin")
        user["sessionVersion"] = int(user.get("sessionVersion", 0)) + 1  # signs this user out everywhere
        removed = end_setup_admins(request, users, user)
        save_user(user, by=getattr(request.state, "actor", ""))
        for gone in removed:
            delete_user(gone)
        LOG.info("User %s changed by %s", user["username"], getattr(request.state, "actor", "?"))
        change: dict[str, Any] = {}
        if sorted(user_rights(before)) != sorted(user_rights(user)):
            change["rights"] = {"from": sorted(user_rights(before)), "to": sorted(user_rights(user))}
        if is_super_admin(before) != is_super_admin(user):
            change["superAdmin"] = is_super_admin(user)
        if bool(before.get("disabled")) != bool(user.get("disabled")):
            change["disabled"] = bool(user.get("disabled"))
        if payload.get("password"):
            change["passwordReset"] = True
        ctx.audit_event(request, "user.changed", user["username"], change)
        return {"user": user_view(user), "removedSetupAdmins": removed}

    @app.delete("/api/admin/users/{username}")
    def admin_delete_user(username: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        users = load_users()
        target = next((item for item in users if str(item["username"]).casefold() == username.casefold()), None)
        if target is None:
            raise HTTPException(status_code=404, detail="User not found")
        guard_administrators(request, target, None)
        remaining = [item for item in users if item is not target]
        if super_admins_left(users) and not super_admins_left(remaining):
            raise HTTPException(status_code=409, detail="Keep at least one active super admin")
        delete_user(target["username"])
        LOG.info("User %s deleted by %s", target["username"], getattr(request.state, "actor", "?"))
        ctx.audit_event(request, "user.deleted", target["username"])
        return {"status": "deleted", "username": username}

    # ---------------------------------------------------------------- account requests ("First time here?")
    # Someone without an account asks for one on the sign-in page: their details, the parts they need and their own
    # password (kept only as a salted hash). The request waits in Admin → Users → Account requests; an administrator
    # approves it (and may change the rights) or rejects it. The answer on the sign-in page is always the same, so it
    # never tells whether a username is taken. Admin and super admin are never asked for here: an administrator gives them.
    from backend.app.security import recovery, shared_state  # noqa: PLC0415
    from backend.app.security.users import _hash_password  # noqa: PLC0415
    from backend.app.storage.store import get_store  # noqa: PLC0415

    requests_key = "people/account-requests.json"
    requestable = [right for right in USER_RIGHTS if right != "admin"]
    waiting_limit = 200

    def requests_enabled() -> bool:
        return os.getenv("REPORTING_ACCOUNT_REQUESTS", "on").strip().lower() not in ("off", "false", "0", "no")

    def load_requests() -> list[dict[str, Any]]:
        raw = get_store().read_json(requests_key) or {}
        return [item for item in raw.get("requests", []) if isinstance(item, dict)]

    def save_requests(items: list[dict[str, Any]]) -> None:
        get_store().write_json(requests_key, {"requests": items[-1000:]}, private=True)

    def request_view(item: dict[str, Any]) -> dict[str, Any]:
        view = {key: item.get(key) for key in ("requestId", "username", "fullName", "email", "phone", "note", "rights", "status",
                                               "requestedAt", "decidedBy", "decidedAt", "clientIp", "reason")}
        view["taken"] = item.get("status") == "waiting" and find_user(str(item.get("username") or "")) is not None
        return view

    # ---- against bots and repeats (docs/SECURITY_TESTING.md, "Request an account")
    # 1. a form token: signed, made when the page opens the form, good for one request, at least MIN seconds old (a
    #    person needs time to fill seven fields; a script posts at once) and at most TOKEN_HOURS old;
    # 2. a honeypot field ("website") people never see: a bot that fills every field gets the normal answer and nothing
    #    is stored or e-mailed;
    # 3. limits: 3 per computer in 10 minutes and 10 a day, and PER_HOUR for everyone together (a bot on many addresses);
    # 4. repeats: a second request with the same e-mail (sana+x@ and s.a.n.a@ count as the same) or the same username
    #    while one waits, or after a rejection in the last day, is not stored again;
    # 5. the administrators get at most one e-mail every 10 minutes about new requests.
    # Every answer that is not a field error is the same text, so a bot learns nothing about what was kept.
    token_hours = 2
    sent_message = ("Request sent. An administrator will look at it; once approved you sign in with the username and "
                    "password you chose here. If you sent one already it is still waiting: there is no need to send it again.")

    def _form_secret() -> bytes:
        return hmac.new(os.getenv("REPORTING_ADMIN_TOKEN", "").encode("utf-8") + os.getenv("REPORTING_SESSION_SECRET", "").encode("utf-8"),
                        b"account-request-form-v1", hashlib.sha256).digest()

    def min_seconds() -> int:
        try:
            return max(0, min(int(os.getenv("REPORTING_ACCOUNT_REQUEST_MIN_SECONDS", "4")), 120))
        except ValueError:
            return 4

    def per_hour() -> int:
        try:
            return max(1, min(int(os.getenv("REPORTING_ACCOUNT_REQUESTS_PER_HOUR", "30")), 10000))
        except ValueError:
            return 30

    def make_form_token() -> str:
        body = f"{int(time.time())}.{secrets.token_hex(8)}"
        return body + "." + hmac.new(_form_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()[:32]

    def check_form_token(token: Any) -> str:
        """The token's nonce, or an HTTPException."""
        parts = str(token or "").split(".")
        if len(parts) != 3 or not parts[0].isdigit():
            raise HTTPException(status_code=400, detail="This form is out of date: reload the page and fill it in again")
        body = f"{parts[0]}.{parts[1]}"
        expected = hmac.new(_form_secret(), body.encode("ascii", "ignore"), hashlib.sha256).hexdigest()[:32]
        age = time.time() - int(parts[0])
        if not secrets.compare_digest(parts[2], expected) or age > token_hours * 3600 or age < -60:
            raise HTTPException(status_code=400, detail="This form is out of date: reload the page and fill it in again")
        if age < min_seconds():
            raise HTTPException(status_code=429, detail="That was very quick. Check the form and send it again")
        return parts[1][:32]

    def same_email(value: str) -> str:
        """sana+test@x.com, S.A.N.A@x.com and sana@x.com are one person (one waiting request each)."""
        local, _, domain = value.strip().casefold().partition("@")
        return local.split("+", 1)[0].replace(".", "") + "@" + domain

    @app.get("/api/server/account-request-help")
    def account_request_help() -> dict[str, Any]:
        """What the sign-in page's "Request an account" form may offer, and its one-time form token."""
        if not requests_enabled():
            return {"enabled": False, "rights": []}
        return {"enabled": True, "rights": [{"id": right, "label": RIGHT_LABELS[right]} for right in requestable],
                "form": make_form_token()}

    @app.post("/api/server/account-requests")
    async def account_request_create(request: Request) -> dict[str, Any]:
        """Ask for an account. Same answer whether the name is free or not; at most 3 requests per computer in 10 minutes."""
        ctx.require_json_request(request)
        if not requests_enabled():
            raise HTTPException(status_code=403, detail="Account requests are switched off here. Ask your administrator for an account")
        from backend.app.security.access import client_address  # noqa: PLC0415
        client = client_address(request)
        key = f"account-request:{client}"
        day_key, all_key = f"account-request-day:{client}", "account-request:all"
        if shared_state.recent_failures(key, 600) >= 3 or shared_state.recent_failures(day_key, 86400) >= 10:
            raise HTTPException(status_code=429, detail="Too many requests from this computer; wait a few minutes and try again")
        if shared_state.recent_failures(all_key, 3600) >= per_hour():
            LOG.warning("Account requests: %d in the last hour from everyone, new ones refused for now", per_hour())
            raise HTTPException(status_code=429, detail="Many account requests are coming in right now; try again in an hour or ask "
                                                        "your administrator directly")
        payload = await json_body(request)
        nonce = check_form_token(payload.get("form"))
        form_key = f"account-form:{nonce}"
        if shared_state.recent_failures(form_key, token_hours * 3600):
            raise HTTPException(status_code=400, detail="This form was sent already: reload the page to send another request")
        if str(payload.get("website") or "").strip():               # the hidden field: only a bot fills it
            for counted in ((key, 600), (day_key, 86400), (all_key, 3600), (form_key, token_hours * 3600)):
                shared_state.record_failure(*counted)
            LOG.warning("Account request from %s dropped: the hidden field was filled (a bot)", client)
            ctx.audit_event(request, "user.requestDropped", "?", {"reason": "bot"}, actor="?", actor_type="anonymous")
            return {"message": sent_message}
        username = str(payload.get("username", "")).strip()
        if not USERNAME_PATTERN.fullmatch(username):
            raise HTTPException(status_code=422, detail={"field": "username", "message": "Username: 2-64 letters, numbers, dot, @, _ or -"})
        # only the format here: "already used" would tell a stranger which addresses have accounts (checked on approval)
        contact = {"fullName": str(payload.get("fullName") or "").strip()[:120], "email": str(payload.get("email") or "").strip(),
                   "phone": str(payload.get("phone") or "").strip() or None}
        if not contact["fullName"]:
            raise HTTPException(status_code=422, detail={"field": "fullName", "message": "Your full name, so the administrator knows who asks"})
        if len(contact["email"]) > 254 or not EMAIL_PATTERN.fullmatch(contact["email"]):
            raise HTTPException(status_code=422, detail={"field": "email", "message": "Your work e-mail address"})
        if contact["phone"] and not PHONE_PATTERN.fullmatch(contact["phone"]):
            raise HTTPException(status_code=422, detail={"field": "phone", "message": "Phone: digits, spaces, ( ) and - only, e.g. +92 300 1234567"})
        wanted = payload.get("rights") or []
        if not isinstance(wanted, list) or not wanted or any(right not in requestable for right in wanted):
            raise HTTPException(status_code=422, detail={"field": "rights", "message": "Choose at least one part you need"})
        password = valid_password(payload.get("password"))
        for counted in ((key, 600), (day_key, 86400), (all_key, 3600), (form_key, token_hours * 3600)):   # every request counts;
            # the form token is used up only now, so a field error can be fixed and sent again with the same form
            shared_state.record_failure(*counted)
        items = load_requests()
        if sum(1 for item in items if item.get("status") == "waiting") >= waiting_limit:
            raise HTTPException(status_code=429, detail="Many requests are waiting already; ask your administrator directly")
        person, recent = same_email(contact["email"]), time.time() - 86400
        for item in items:                                          # the same details again: keep the first, store nothing
            mine = same_email(str(item.get("email") or "")) == person or str(item.get("username", "")).casefold() == username.casefold()
            if not mine:
                continue
            if item.get("status") == "waiting" or (item.get("status") == "rejected" and _stamp(item.get("decidedAt")) > recent):
                LOG.info("Account request for %s not stored again: request %s (%s) has the same e-mail or username",
                         username, item.get("requestId"), item.get("status"))
                ctx.audit_event(request, "user.requestRepeated", username, {"first": item.get("requestId"), "status": item.get("status")},
                                actor=username, actor_type="anonymous")
                return {"message": sent_message}
        salt, digest = _hash_password(password)
        note = " ".join(str(payload.get("note") or "").split())[:500]
        items.append({"requestId": secrets.token_hex(8), "username": username, **contact, "note": note,
                      "rights": sorted(set(wanted), key=requestable.index), "salt": salt, "hash": digest,
                      "iterations": PASSWORD_ITERATIONS, "status": "waiting", "requestedAt": now_iso(), "clientIp": client[:64]})
        save_requests(items)
        ctx.audit_event(request, "user.requested", username, {"rights": sorted(set(wanted))}, actor=username, actor_type="anonymous")
        if not shared_state.recent_failures("account-request:mail", 600):     # one e-mail per 10 minutes at most
            shared_state.record_failure("account-request:mail", 600)
            waiting = sum(1 for item in items if item.get("status") == "waiting")
            recovery._send(recovery.admin_addresses(), f"Account requested: {username}",     # noqa: SLF001 - same background sending
                           f"{contact.get('fullName')} asked for the account {username} ({', '.join(RIGHT_LABELS[r] for r in wanted)}).\n"
                           f"{waiting} request{'s' if waiting != 1 else ''} waiting now.\n\n"
                           "Approve or reject them in Admin → Users → Account requests.")
        return {"message": sent_message}

    @app.get("/api/admin/account-requests")
    def account_requests_list(request: Request) -> dict[str, Any]:
        require_admin(request)
        items = sorted(load_requests(), key=lambda item: str(item.get("requestedAt") or ""), reverse=True)[:200]
        return {"requests": [request_view(item) for item in items],
                "waiting": sum(1 for item in items if item.get("status") == "waiting"),
                "rights": [{"id": right, "label": RIGHT_LABELS[right]} for right in requestable]}

    @app.post("/api/admin/account-requests/{request_id}/{decision}")
    async def account_requests_decide(request_id: str, decision: str, request: Request) -> dict[str, Any]:
        """approve {rights?}: the account is made with the requester's own password; reject {reason?}: closed."""
        require_admin(request)
        if decision not in ("approve", "reject"):
            raise HTTPException(status_code=404, detail="Use approve or reject")
        payload = await json_body(request) if request.headers.get("content-length", "0") not in ("", "0") else {}
        with users_lock():
            items = load_requests()
            item = next((row for row in items if row.get("requestId") == request_id), None)
            if item is None or item.get("status") != "waiting":
                raise HTTPException(status_code=409, detail="This request is not waiting any more")
            decided = {"decidedBy": getattr(request.state, "actor", ""), "decidedAt": now_iso()}
            if decision == "reject":
                item.update(status="rejected", reason=" ".join(str(payload.get("reason") or "").split())[:300], **decided)
                save_requests(items)
                ctx.audit_event(request, "user.requestRejected", item["username"])
                return {"status": "rejected"}
            rights = payload.get("rights", item.get("rights") or [])
            account = prepare_user(request, {key: item.get(key) for key in ("fullName", "email", "phone")} |
                                   {"rights": rights, "superAdmin": False, "password": generated_password(), "requireEmail": False},
                                   str(item["username"]))
            account.update(salt=item["salt"], hash=item["hash"], iterations=item.get("iterations", PASSWORD_ITERATIONS),
                           mustChangePassword=False, createdBy=decided["decidedBy"])
            save_user(account, by=decided["decidedBy"])
            item.update(status="approved", **decided)
            for key in ("salt", "hash", "iterations"):            # the account has it now; the request keeps no copy
                item.pop(key, None)
            save_requests(items)
        LOG.info("Account %s approved by %s (rights %s)", account["username"], decided["decidedBy"], ",".join(account["rights"]))
        ctx.audit_event(request, "user.created", account["username"], {"rights": account["rights"], "fromRequest": request_id})
        return {"status": "approved", "user": user_view(account)}
