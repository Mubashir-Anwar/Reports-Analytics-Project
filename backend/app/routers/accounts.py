"""People and access (schema v2 step 2): name / e-mail / phone checks, teams, "who can see what", forgotten
passwords and My account.

Forgot password has two ways, both rows in password_resets:
  * email_code      a 6-digit code e-mailed to the account's address, typed on the sign-in page with the new password.
                    It works once, for REPORTING_RESET_CODE_MINUTES (10), and 5 wrong codes end it. Needs SMTP_*.
  * admin_approval  the request waits in Admin → Users; an administrator approves it and gets a one-time link
                    (REPORTING_RESET_APPROVAL_HOURS, 24) to pass on, or rejects it.
  (email_link, the e-mailed link of earlier versions, is no longer sent; links already sent work until they expire.)
A super admin uses neither: a recovery code (security/recovery.py) or the server command. Every request is e-mailed to
the administrators, and every new password to its owner. The answer to "forgot password" is always the same, so nobody
can find out which accounts exist.

Against bots (security/form_guard.py, docs/SECURITY_TESTING.md): a one-time form token at least
REPORTING_FORGOT_PASSWORD_MIN_SECONDS old, a hidden field, 5 per computer in 10 minutes and 20 a day,
REPORTING_PASSWORD_RESETS_PER_HOUR for everyone, one request per account every 2 minutes and 5 a day (so nobody's
inbox is flooded with codes), and one e-mail to the administrators per account every 10 minutes.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from backend.app.constants import USERNAME_PATTERN
from backend.app.db import entities as ent, model, people
from backend.app.logs import LOG
from backend.app.security import permissions
from backend.app.security.access import client_address
from backend.app.security.users import check_user_password, derived_role, is_super_admin, load_users, user_rights

EMAIL_PATTERN = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
PHONE_PATTERN = re.compile(r"^\+?[0-9][0-9 ()-]{5,30}$")
CODE_TRIES = 5
GENERIC_ANSWER = ("If the account exists, the request was sent. With an e-mailed code, check your mail and type the code "
                  "here; otherwise an administrator will contact you.")


def check_contact(payload: dict[str, Any], *, required_email: bool, username: str = "") -> dict[str, str | None]:
    """fullName / email / phone from a form, checked (format, and not used by another account)."""
    out: dict[str, str | None] = {}
    if "fullName" in payload:
        out["fullName"] = str(payload.get("fullName") or "").strip()[:120] or None
    if "email" in payload or required_email:
        email = str(payload.get("email") or "").strip()
        if not email and required_email:
            raise HTTPException(status_code=422, detail="Give the user's e-mail address (password reset links go there)")
        if email and (len(email) > 254 or not EMAIL_PATTERN.fullmatch(email)):
            raise HTTPException(status_code=422, detail="This e-mail address does not look right")
        if email and people.taken("email", email, except_username=username):
            raise HTTPException(status_code=409, detail={"field": "email", "message": "Another account already uses this e-mail address"})
        out["email"] = email or None
    if "phone" in payload:
        phone = str(payload.get("phone") or "").strip()
        if phone and not PHONE_PATTERN.fullmatch(phone):
            raise HTTPException(status_code=422, detail="Phone: digits, spaces, ( ) and - only, e.g. +92 300 1234567")
        if phone and people.taken("phone", phone, except_username=username):
            raise HTTPException(status_code=409, detail={"field": "phone", "message": "Another account already uses this phone number"})
        out["phone"] = phone or None
    return out


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _public_url() -> str:
    return os.getenv("REPORTING_PUBLIC_URL", "").strip().rstrip("/")


def _code_digest(reset_id: str, code: str) -> str:
    return _digest(f"{reset_id}:{code}")


def email_codes_possible() -> bool:
    from backend.app.jobs import mailer  # noqa: PLC0415
    return mailer.configured()


def code_minutes() -> int:
    from backend.app import limits  # noqa: PLC0415
    return int(limits.value("REPORTING_RESET_CODE_MINUTES"))


def approval_hours() -> int:
    from backend.app import limits  # noqa: PLC0415
    return int(limits.value("REPORTING_RESET_APPROVAL_HOURS"))


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    json_body = ctx.json_body
    require_admin = ctx.require_admin
    require_json_request = ctx.require_json_request
    current_session = ctx.current_session

    def actor(request: Request) -> str:
        return str(getattr(request.state, "actor", "") or "admin")[:128]

    # ---------------------------------------------------------------- "already taken" while typing
    @app.get("/api/admin/users/available")
    def users_available(request: Request, username: str = "", email: str = "", phone: str = "", exceptUser: str = "") -> dict[str, Any]:
        """New user / edit user: which of these values another account already has (for administrators only)."""
        require_admin(request)
        answer: dict[str, Any] = {}
        for field, value in (("username", username), ("email", email), ("phone", phone)):
            if value.strip():
                answer[field] = {"taken": people.taken(field, value, except_username=exceptUser)}
        if username.strip() and not USERNAME_PATTERN.fullmatch(username.strip()):
            answer["username"] = {**answer.get("username", {}), "problem": "2-64 letters, numbers, dot, @, _ or -"}
        if email.strip() and not EMAIL_PATTERN.fullmatch(email.strip()):
            answer["email"] = {**answer.get("email", {}), "problem": "does not look like an e-mail address"}
        return answer

    # ---------------------------------------------------------------- teams (user_groups)
    @app.get("/api/admin/user-groups")
    def groups_list(request: Request) -> dict[str, Any]:
        require_admin(request)
        return {"groups": people.load_groups()}

    async def group_payload(request: Request) -> tuple[str, str, list[str]]:
        body = await json_body(request)
        name = str(body.get("name") or "").strip()
        if not name or len(name) > 64:
            raise HTTPException(status_code=422, detail="Give the team a name (at most 64 characters)")
        members = body.get("members") or []
        if not isinstance(members, list) or not all(isinstance(item, str) for item in members):
            raise HTTPException(status_code=422, detail="members must be a list of usernames")
        return name, str(body.get("description") or "").strip()[:300], members

    @app.post("/api/admin/user-groups")
    async def groups_create(request: Request) -> dict[str, Any]:
        require_admin(request)
        name, description, members = await group_payload(request)
        try:
            group = people.save_group(name, description, members, by=actor(request))
        except ValueError as exc:
            raise HTTPException(status_code=409 if "already" in str(exc) else 422, detail=str(exc)) from None
        ctx.audit_event(request, "group.created", name, {"members": group["members"]})
        return {"group": group}

    @app.put("/api/admin/user-groups/{group_id}")
    async def groups_update(group_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        name, description, members = await group_payload(request)
        try:
            group = people.save_group(name, description, members, group_id=group_id, by=actor(request))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=409 if "already" in str(exc) else 422, detail=str(exc)) from None
        ctx.audit_event(request, "group.changed", name, {"members": group["members"]})
        return {"group": group}

    @app.delete("/api/admin/user-groups/{group_id}")
    def groups_delete(group_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        if not people.delete_group(group_id):
            raise HTTPException(status_code=404, detail="This team does not exist")
        ctx.audit_event(request, "group.deleted", group_id)
        return {"status": "deleted", "groupId": group_id}

    # ---------------------------------------------------------------- who can see what
    @app.get("/api/admin/access-report")
    def access_report(request: Request) -> dict[str, Any]:
        """Every active user on every server folder that has a rule (and the root): level and why."""
        require_admin(request)
        from backend.app.storage.store import get_store  # noqa: PLC0415
        rules = permissions.load_rules()
        folders = sorted({"", *get_store().dirs("reports")}, key=str.casefold)
        rows = []
        for user in load_users():
            if user.get("disabled"):
                continue
            rights = user_rights(user)
            role = derived_role(rights, is_super_admin(user))
            for folder in folders:
                if "server" in rights or role == "admin":
                    level, why = permissions.explain({"username": user["username"], "role": role}, folder, rules)
                else:
                    level, why = permissions.NONE, "no Report Server right"
                rows.append({"username": user["username"], "fullName": user.get("fullName") or "", "role": role,
                             "folder": folder, "level": permissions.NAMES[level], "why": why})
        return {"rows": rows, "folders": folders}

    # ---------------------------------------------------------------- forgot password
    from backend.app.security import form_guard, recovery, shared_state  # noqa: PLC0415

    def reset_min_seconds() -> int:
        return form_guard.setting("REPORTING_FORGOT_PASSWORD_MIN_SECONDS", 2, 0, 120)

    def resets_per_hour() -> int:
        return form_guard.setting("REPORTING_PASSWORD_RESETS_PER_HOUR", 60, 1, 10000)

    def find_account(who: str) -> dict[str, Any] | None:
        """The users row for a username or an e-mail address."""
        who = who.strip()[:254]
        row = people.find_user_row(who) if who else None
        if row is None and who and "@" in who:
            row = next((item for item in ent.get_entities().find(ent.USERS_V2) if str(item.get("email") or "").casefold() == who.casefold()), None)
        return row

    def too_many(key: str, limit: int, window: float) -> None:
        if shared_state.recent_failures(key, window) >= limit:
            raise HTTPException(status_code=429, detail="Too many tries; wait a few minutes and try again")

    def new_password_for(user: dict[str, Any], password: str, how: str, extra: str = "") -> None:
        """Set a forgotten password: every old session is signed out."""
        try:
            recovery.change_password(user, ctx.valid_password(password), how=how, extra=extra)
        except recovery.PasswordRefused as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        user.update({"mustChangePassword": False, "sessionVersion": int(user.get("sessionVersion", 0)) + 1})
        people.put_user(user)

    def user_record(user_id: str) -> dict[str, Any] | None:
        return next((item for item in load_users() if item.get("userId") == user_id), None)

    @app.get("/api/server/password-help")
    def password_help() -> dict[str, Any]:
        """Which ways the sign-in page may offer."""
        return {"emailCode": email_codes_possible(), "adminApproval": True, "recoveryCode": True,
                "codeMinutes": code_minutes(), "form": form_guard.make_token("forgot-password")}

    @app.post("/api/server/forgot-password")
    async def forgot_password(request: Request) -> dict[str, Any]:
        """Ask for a new password. The answer is the same whether the account exists or not."""
        require_json_request(request)
        client = client_address(request)
        too_many(f"reset:{client}", 5, 600)
        too_many(f"reset-day:{client}", 20, 86400)
        if form_guard.over("reset:all", 3600, resets_per_hour()):
            LOG.warning("Password resets: %d in the last hour from everyone, new ones refused for now", resets_per_hour())
            raise HTTPException(status_code=429, detail="Many password requests are coming in right now; try again later or ask "
                                                        "your administrator")
        body = await json_body(request)
        form_guard.use_up(form_guard.check_token(body.get("form"), "forgot-password", reset_min_seconds()))
        form_guard.count((f"reset:{client}", 600), (f"reset-day:{client}", 86400), ("reset:all", 3600))   # found or not
        who = str(body.get("username") or "").strip()[:254]
        wants_code = body.get("method") in ("email_code", "email_link") and email_codes_possible()
        answer = {"message": GENERIC_ANSWER, "codeStep": wants_code, "minutes": code_minutes()}
        if form_guard.is_bot(body):                                  # the hidden field: same answer, nothing done
            LOG.warning("Password reset from %s dropped: the hidden field was filled (a bot)", client)
            ctx.audit_event(request, "auth.password_reset_dropped", "?", {"reason": "bot"}, actor="?", actor_type="anonymous")
            return answer
        row = find_account(who)
        if row is None or row.get("isDisabled"):
            LOG.info("Password reset asked for an unknown or disabled account from %s", client)
            return answer
        # one request per account every 2 minutes and 5 a day: a bot cannot flood the owner's inbox with codes
        per_account = f"reset-user:{row['userId']}"
        if form_guard.over(per_account, 120, 1) or form_guard.over(per_account, 86400, 5):
            LOG.info("Password reset for %s not made again: asked for a short while ago", row["username"])
            ctx.audit_event(request, "auth.password_reset_repeated", row["username"], {}, actor=row["username"], actor_type="anonymous")
            return answer
        form_guard.count((per_account, 86400))
        tell_admins = form_guard.once_per(f"reset:mail:{row['userId']}", 600)   # one e-mail per account per 10 minutes
        db = ent.get_entities()
        if row.get("isSuperAdmin"):
            # a super admin uses a recovery code or the server command: no e-mail, no approval by someone else
            ctx.audit_event(request, "auth.password_reset_refused", row["username"], {"reason": "super admin"},
                            actor=row["username"], actor_type="anonymous")
            if tell_admins:
                recovery.notify_admins(row["username"], "refused: a super admin uses a recovery code", client)
            return answer
        for waiting in db.find(ent.PASSWORD_RESETS, {"userId": row["userId"], "status": "waiting"}):
            db.put(ent.PASSWORD_RESETS, {**waiting, "status": "expired"})     # only the newest request counts
        reset = {"resetId": model.new_id(), "userId": row["userId"], "requestedAt": model.now(), "clientIp": client[:64]}
        method = "admin_approval"
        if wants_code and row.get("email"):
            method = "email_code"
            code = f"{secrets.randbelow(10 ** 6):06d}"
            minutes = code_minutes()
            db.put(ent.PASSWORD_RESETS, {**reset, "method": method, "status": "waiting", "tokenHash": _code_digest(reset["resetId"], code),
                                         "expiresAt": model.now() + timedelta(minutes=minutes)})
            recovery._send([row["email"]], f"Your password code: {code}",       # noqa: SLF001 - same background sending
                           f"Someone (hopefully you) asked to reset the password of {row['username']}.\n\n"
                           f"Type this code on the sign-in page within {minutes} minutes:\n\n    {code}\n\n"
                           "It works once. If it was not you, ignore this message: your password stays as it is.")
        else:
            db.put(ent.PASSWORD_RESETS, {**reset, "method": method, "status": "waiting"})
        ctx.audit_event(request, "auth.password_reset_requested", row["username"], {"method": method}, actor=row["username"], actor_type="anonymous")
        if tell_admins:
            recovery.notify_admins(row["username"], "a code by e-mail" if method == "email_code" else "waiting for an approval", client)
        return answer

    @app.get("/api/admin/password-resets")
    def resets_list(request: Request) -> dict[str, Any]:
        require_admin(request)
        names = {row["userId"]: row for row in ent.get_entities().find(ent.USERS_V2)}
        items = []
        for row in ent.get_entities().find(ent.PASSWORD_RESETS, order=("requestedAt", True), limit=200):
            user = names.get(row["userId"])
            if user is None:
                continue
            items.append({key: row.get(key) for key in ("resetId", "method", "status", "requestedAt", "expiresAt", "decidedBy", "decidedAt",
                                                        "usedAt", "clientIp")} | {"username": user["username"], "fullName": user.get("fullName") or "",
                                                                                  "email": user.get("email") or ""})
        return {"requests": items, "waiting": sum(1 for item in items if item["status"] == "waiting" and item["method"] == "admin_approval")}

    @app.post("/api/admin/password-resets/{reset_id}/{decision}")
    def resets_decide(reset_id: str, decision: str, request: Request) -> dict[str, Any]:
        """approve: answers a one-time link (Admin → Limits, 24 hours at first) to pass on to the user; reject: the request is closed."""
        require_admin(request)
        if decision not in ("approve", "reject"):
            raise HTTPException(status_code=404, detail="Use approve or reject")
        db = ent.get_entities()
        row = db.get(ent.PASSWORD_RESETS, reset_id)
        if row is None or row["status"] != "waiting" or row["method"] != "admin_approval":
            raise HTTPException(status_code=409, detail="This request is not waiting any more")
        user = db.get(ent.USERS_V2, row["userId"])
        if user is None:
            raise HTTPException(status_code=404, detail="The account is gone")
        done = {**row, "decidedBy": actor(request), "decidedAt": model.now()}
        if decision == "reject":
            db.put(ent.PASSWORD_RESETS, {**done, "status": "rejected"})
            ctx.audit_event(request, "auth.password_reset_rejected", user["username"])
            return {"status": "rejected"}
        if user.get("isSuperAdmin"):
            raise HTTPException(status_code=409, detail="A super admin sets a new password with a recovery code or the server command")
        hours = approval_hours()
        token = secrets.token_urlsafe(32)
        db.put(ent.PASSWORD_RESETS, {**done, "status": "approved", "tokenHash": _digest(token),
                                     "expiresAt": model.now() + timedelta(hours=hours)})
        ctx.audit_event(request, "auth.password_reset_approved", user["username"])
        base = _public_url() or str(request.base_url).rstrip("/")   # shown to the admin only, never e-mailed
        return {"status": "approved", "link": f"{base}/login?reset={token}", "hours": hours, "username": user["username"]}

    def by_code(who: str, code: str, client: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """The waiting e-mailed-code request of this account that the code fits; wrong tries are counted."""
        refused = HTTPException(status_code=400, detail="The code is not right or does not work any more. Ask for a new one if needed")
        too_many(f"code-ip:{client}", 20, 600)
        row = find_account(who)
        db = ent.get_entities()
        waiting = sorted(db.find(ent.PASSWORD_RESETS, {"userId": row["userId"], "status": "waiting"}) if row else [],
                         key=lambda item: str(item.get("requestedAt") or ""), reverse=True)
        reset = next((item for item in waiting if item.get("method") == "email_code"), None)
        if reset is None or not reset.get("expiresAt") or model.parse_time(reset["expiresAt"]) <= model.now() or row.get("isSuperAdmin"):
            shared_state.record_failure(f"code-ip:{client}")
            raise refused
        key = f"code:{reset['resetId']}"
        window = code_minutes() * 60
        clean = "".join(ch for ch in code if ch.isdigit())[:6]
        shared_state.record_failure(key, window)       # counted first: codes guessed at the same moment count too
        if shared_state.recent_failures(key, window) > CODE_TRIES or \
                not secrets.compare_digest(str(reset.get("tokenHash") or ""), _code_digest(reset["resetId"], clean)):
            shared_state.record_failure(f"code-ip:{client}")
            if shared_state.recent_failures(key, window) >= CODE_TRIES:
                db.put(ent.PASSWORD_RESETS, {**reset, "status": "expired"})     # 5 wrong codes: ask again
            raise refused
        return row, reset

    @app.post("/api/server/reset-password")
    async def reset_password(request: Request) -> dict[str, Any]:
        """Set a new password with {username, code} from the e-mail, or the token of an approved link (works once)."""
        require_json_request(request)
        body = await json_body(request)
        password = str(body.get("password") or "")
        db = ent.get_entities()
        if body.get("code") is not None:
            _, reset = by_code(str(body.get("username") or ""), str(body.get("code") or ""), client_address(request))
        else:
            token = str(body.get("token") or "")
            wanted = _digest(token) if token else ""
            reset = next((item for item in db.find(ent.PASSWORD_RESETS) if wanted and secrets.compare_digest(str(item.get("tokenHash") or ""), wanted)), None)
            usable = reset is not None and reset["method"] in ("admin_approval", "email_link") and reset["status"] in ("waiting", "approved") \
                and reset.get("expiresAt") and model.parse_time(reset["expiresAt"]) > model.now()
            if not usable:
                raise HTTPException(status_code=400, detail="This link does not work any more. Ask for a new one")
        user = user_record(reset["userId"])
        if user is None or user.get("disabled") or is_super_admin(user):
            raise HTTPException(status_code=400, detail="This does not work any more. Ask for a new one")
        how = "with a code e-mailed to you" if reset["method"] == "email_code" else "with a link an administrator approved"
        claim = f"reset-used:{reset['resetId']}"
        if not shared_state.claim_once(claim, 7 * 86400):          # the same link or code sent twice at once
            raise HTTPException(status_code=400, detail="This does not work any more. Ask for a new one")
        try:
            new_password_for(user, password, how)
        except HTTPException:                                       # the password breaks the rules: try another one
            shared_state.give_back(claim)
            raise
        db.put(ent.PASSWORD_RESETS, {**reset, "status": "used", "usedAt": model.now()})
        shared_state.clear_failures(f"code:{reset['resetId']}")
        ctx.audit_event(request, "auth.password_reset_used", user["username"], {"method": reset["method"]},
                        actor=user["username"], actor_type="user")
        return {"status": "changed", "username": user["username"]}

    @app.post("/api/server/recover")
    async def recover(request: Request) -> dict[str, Any]:
        """A super admin: username + one recovery code sets a new password (every code works once)."""
        require_json_request(request)
        body = await json_body(request)
        who, code = str(body.get("username") or "").strip()[:254], str(body.get("code") or "")
        client = client_address(request)
        account = f"recover-user:{who.casefold()}"
        too_many(f"recover:{client}", 5, 600)
        too_many(account, 5, 3600)
        row = find_account(who)
        user = user_record(row["userId"]) if row else None
        found = recovery.find_code(row["userId"], code) if user and is_super_admin(user) and not user.get("disabled") else None
        if user is None or found is None:
            shared_state.record_failure(f"recover:{client}")
            shared_state.record_failure(account, 3600)
            LOG.warning("A wrong recovery code for %r from %s", who[:64], client)
            raise HTTPException(status_code=400, detail="The username or the recovery code is not right")
        claim = f"recovery-code:{found['codeId']}"
        if not shared_state.claim_once(claim, 7 * 86400):          # the same code sent twice at once
            raise HTTPException(status_code=400, detail="The username or the recovery code is not right")
        left = recovery.codes_state(user["userId"])["left"] - 1
        try:
            new_password_for(user, str(body.get("password") or ""), "with a recovery code",
                             f"Recovery codes left: {left}. Make new ones in My account → Recovery codes when few are left.")
        except HTTPException:
            shared_state.give_back(claim)
            raise
        recovery.spend_code(found)
        shared_state.clear_failures(account)
        ctx.audit_event(request, "auth.recovery_code_used", user["username"], {"codesLeft": left},
                        actor=user["username"], actor_type="user")
        return {"status": "changed", "username": user["username"], "codesLeft": left}

    # ---------------------------------------------------------------- My account
    def me(request: Request) -> dict[str, Any]:
        session = current_session(request)
        if session is None:
            raise HTTPException(status_code=401, detail="Sign in with your own account first")
        user = next((item for item in load_users() if str(item["username"]).casefold() == str(session["username"]).casefold()), None)
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in first")
        return user

    def account_view(user: dict[str, Any]) -> dict[str, Any]:
        return {"username": user["username"], "fullName": user.get("fullName") or "", "email": user.get("email") or "",
                "phone": user.get("phone") or "", "rights": sorted(user_rights(user)), "superAdmin": is_super_admin(user),
                "groups": [group["name"] for group in people.load_groups() if user["username"] in group["members"]],
                "passwordChangedAt": user.get("passwordChangedAt") or "", "mustChangePassword": bool(user.get("mustChangePassword")),
                "lastLoginAt": user.get("lastLoginAt") or ""}

    @app.get("/api/server/account")
    def account_get(request: Request) -> dict[str, Any]:
        return account_view(me(request))

    @app.put("/api/server/account")
    async def account_update(request: Request) -> dict[str, Any]:
        """Your own name, e-mail and phone."""
        require_json_request(request)
        user = me(request)
        body = await json_body(request)
        user.update(check_contact({key: body[key] for key in ("fullName", "email", "phone") if key in body},
                                  required_email=False, username=user["username"]))
        if not user.get("email"):
            raise HTTPException(status_code=422, detail="Keep an e-mail address on your account (password reset links go there)")
        people.put_user(user)
        return account_view(user)

    @app.post("/api/server/account/password")
    async def account_password(request: Request) -> dict[str, Any]:
        """Change your own password: the current one first."""
        require_json_request(request)
        user = me(request)
        body = await json_body(request)
        if not check_user_password(user, str(body.get("currentPassword") or "")):
            raise HTTPException(status_code=403, detail="The current password is not right")
        new = ctx.valid_password(body.get("newPassword"))
        if check_user_password(user, new):
            raise HTTPException(status_code=422, detail="Choose a password different from the current one")
        try:
            recovery.change_password(user, new, how="in My account")
        except recovery.PasswordRefused as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        user["mustChangePassword"] = False
        people.put_user(user)                                  # this session stays signed in (same session version)
        ctx.audit_event(request, "user.password_changed", user["username"], actor=user["username"], actor_type="user")
        return {"status": "changed"}

    # ---------------------------------------------------------------- recovery codes (super admins)
    @app.get("/api/server/account/recovery-codes")
    def codes_get(request: Request) -> dict[str, Any]:
        user = me(request)
        if not is_super_admin(user):
            return {"superAdmin": False, "left": 0, "total": 0, "madeAt": ""}
        return {"superAdmin": True, **recovery.codes_state(user["userId"])}

    @app.post("/api/server/account/recovery-codes")
    async def codes_make(request: Request) -> dict[str, Any]:
        """10 new recovery codes, shown this once (the old ones stop working). The current password first."""
        require_json_request(request)
        user = me(request)
        body = await json_body(request)
        if not is_super_admin(user):
            raise HTTPException(status_code=403, detail="Recovery codes are for super admins; others use Forgot password")
        if not check_user_password(user, str(body.get("currentPassword") or "")):
            raise HTTPException(status_code=403, detail="The current password is not right")
        codes = recovery.make_codes(user)
        ctx.audit_event(request, "user.recovery_codes_made", user["username"], {"count": len(codes)},
                        actor=user["username"], actor_type="user")
        if user.get("email"):
            recovery._send([user["email"]], "New recovery codes were made",       # noqa: SLF001
                           f"{len(codes)} new recovery codes were made for {user['username']}; the earlier ones no longer work.\n\n"
                           "If this was not you, sign in and make new ones at once, and look at Admin → Audit.")
        return {"codes": codes, "superAdmin": True, **recovery.codes_state(user["userId"])}
