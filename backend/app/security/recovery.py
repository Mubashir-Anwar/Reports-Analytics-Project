"""Passwords after sign-in problems: one place that changes a password, super admin recovery codes and the e-mails.

* change_password()   every new password of an existing account goes through here: none of the last 5 may come back,
                      the old hash goes to password_history, and the owner gets an e-mail ("your password was changed").
* recovery codes      a super admin makes 10 one-time codes and keeps them somewhere safe. Username + one code sets a
                      new password on the sign-in page (Forgot password → Super admin). Only a hash of each code is kept.
                      The server command (python -m backend.app.reset_password) stays the last way back.
* notify_admins()     every forgot-password request is e-mailed to the administrators (and REPORTING_ALERT_EMAIL).

E-mails go out in the background and never stop the action; with no mail server set up they are skipped.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import threading
from datetime import datetime, timezone
from typing import Any

from backend.app.db import entities as ent, model
from backend.app.logs import LOG
from backend.app.security.users import check_user_password, is_super_admin, set_user_password, user_rights

HISTORY_KEEP = 5                      # the current password and the 4 before it may not be chosen again
CODE_COUNT = 10
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O or 1/I, easy to copy from paper
MAIL_IN_BACKGROUND = True             # tests set False to see the e-mails at once
REUSED = f"Choose a password you have not used recently (none of your last {HISTORY_KEEP})"


class PasswordRefused(ValueError):
    """The new password may not be used (one of the last few)."""


# ---------------------------------------------------------------- e-mail
def _send(recipients: list[str], subject: str, text: str) -> None:
    from backend.app.jobs import mailer  # noqa: PLC0415
    recipients = sorted({item.strip() for item in recipients if item and item.strip()}, key=str.casefold)
    if not recipients or not mailer.configured():
        return

    def go() -> None:
        try:
            mailer.send(recipients, subject, text)
        except Exception as exc:  # noqa: BLE001 - the mail server's own errors; the action is done either way
            LOG.error("The e-mail %r could not be sent: %s", subject, exc)

    if MAIL_IN_BACKGROUND:
        threading.Thread(target=go, name="password-mail", daemon=True).start()
    else:
        go()


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def notify_changed(user: dict[str, Any], how: str, extra: str = "") -> None:
    """Tell the owner that the password was changed, so a change they did not make does not go unseen."""
    if not user.get("email"):
        return
    _send([str(user["email"])], "Your password was changed",
          f"The password of {user['username']} was changed {how} on {_stamp()}.\n\n"
          f"{extra + chr(10) + chr(10) if extra else ''}"
          "If this was you, nothing more is needed. If it was not, ask an administrator to set a new password at once "
          "and to look at Admin → Audit.")


def admin_addresses(*, except_username: str = "") -> list[str]:
    """E-mail addresses of the active administrators (super admins and the admin right), plus REPORTING_ALERT_EMAIL."""
    from backend.app.security.users import load_users  # noqa: PLC0415
    out = [item.strip() for item in os.getenv("REPORTING_ALERT_EMAIL", "").split(",") if item.strip()]
    for user in load_users():
        if user.get("disabled") or not user.get("email") or str(user["username"]).casefold() == except_username.casefold():
            continue
        if is_super_admin(user) or "admin" in user_rights(user):
            out.append(str(user["email"]))
    return out


def notify_admins(username: str, way: str, client: str) -> None:
    """A forgot-password request: every administrator hears about it (found accounts only)."""
    _send(admin_addresses(except_username=username), f"Password reset asked for {username}",
          f"Someone asked to reset the password of {username} on {_stamp()} ({way}, from {client or 'an unknown address'}).\n\n"
          "Requests that need an approval wait in Admin → Users → Password requests. "
          "If nobody expected this, look at Admin → Audit.")


# ---------------------------------------------------------------- change a password
def _history(user_id: str) -> list[dict[str, Any]]:
    rows = ent.get_entities().find(ent.PASSWORD_HISTORY, {"userId": user_id})
    return sorted(rows, key=lambda row: str(row.get("replacedAt") or ""), reverse=True)


def used_before(user: dict[str, Any], password: str) -> bool:
    """Is this the current password or one of the few before it?"""
    if user.get("hash") and check_user_password(user, password):
        return True
    for row in _history(str(user.get("userId") or ""))[:HISTORY_KEEP - 1]:
        old = {"salt": row.get("passwordSalt"), "hash": row.get("passwordHash"), "iterations": row.get("passwordIterations")}
        if check_user_password(old, password):
            return True
    return False


def _remember(user: dict[str, Any]) -> None:
    """Keep the hash that is being replaced; drop the ones nobody needs any more."""
    user_id = str(user.get("userId") or "")
    if not user_id or not user.get("hash") or not user.get("salt"):
        return
    db = ent.get_entities()
    db.put(ent.PASSWORD_HISTORY, {"historyId": model.new_id(), "userId": user_id, "passwordHash": str(user["hash"]),
                                  "passwordSalt": str(user["salt"]), "passwordIterations": int(user.get("iterations") or 0),
                                  "replacedAt": model.now()})
    for row in _history(user_id)[HISTORY_KEEP - 1:]:
        db.delete(ent.PASSWORD_HISTORY, row["historyId"])


def change_password(user: dict[str, Any], new: str, *, how: str, check_reuse: bool = True, notify: bool = True,
                    extra: str = "") -> None:
    """Set a new password on this account record (the caller saves it). Raises PasswordRefused for a recent one.
    how: words for the e-mail, e.g. "with an e-mailed code"."""
    if check_reuse and used_before(user, new):
        raise PasswordRefused(REUSED)
    _remember(user)
    set_user_password(user, new)
    user["passwordChangedAt"] = model.now()
    if notify:
        notify_changed(user, how, extra)


# ---------------------------------------------------------------- recovery codes (super admins)
def _clean_code(code: str) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())[:32]


def _code_hash(user_id: str, code: str) -> str:
    return hashlib.sha256(f"{user_id}:{_clean_code(code)}".encode()).hexdigest()


def make_codes(user: dict[str, Any]) -> list[str]:
    """10 new codes (the old ones stop working). They are shown once; only their hashes are kept."""
    user_id = str(user["userId"])
    db = ent.get_entities()
    for row in db.find(ent.RECOVERY_CODES, {"userId": user_id}):
        db.delete(ent.RECOVERY_CODES, row["codeId"])
    codes = []
    for _ in range(CODE_COUNT):
        raw = "".join(secrets.choice(CODE_LETTERS) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
        db.put(ent.RECOVERY_CODES, {"codeId": model.new_id(), "userId": user_id, "codeHash": _code_hash(user_id, raw),
                                    "createdAt": model.now()})
    return codes


def codes_state(user_id: str) -> dict[str, Any]:
    rows = ent.get_entities().find(ent.RECOVERY_CODES, {"userId": user_id})
    made = max((str(row.get("createdAt") or "") for row in rows), default="")
    return {"left": sum(1 for row in rows if not row.get("usedAt")), "total": len(rows), "madeAt": made}


def find_code(user_id: str, code: str) -> dict[str, Any] | None:
    """The unused code row this code matches (every row is compared, in constant time)."""
    wanted = _code_hash(user_id, code)
    found = None
    for row in ent.get_entities().find(ent.RECOVERY_CODES, {"userId": user_id}):
        if secrets.compare_digest(str(row.get("codeHash") or ""), wanted) and not row.get("usedAt"):
            found = row
    return found


def spend_code(row: dict[str, Any]) -> None:
    ent.get_entities().put(ent.RECOVERY_CODES, {**row, "usedAt": model.now()})
