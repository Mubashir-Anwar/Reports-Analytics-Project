"""Security state that every app instance must see: signed-out sessions, failed sign-ins, forms that were sent.

Kept as rows of the security_state table (db/entities.py), one row per fact. Earlier versions kept whole JSON documents that
each instance read, changed and wrote back: two instances doing that at the same moment lost one of the changes (a
sign-out that did not end the session, a wrong password that was not counted). Adding a row cannot lose another row.

    claim_once(key)            True for exactly one caller, whatever the instance: form tokens, reset links and codes
    record_failure(client)     one counted try; recent_failures() counts those inside a window
    revoke_session / is_revoked, claim_session / replaced     sessions ended by sign-out or by a newer sign-in

Every instance counts the same tries; a storage error is never taken for "nothing was counted" (it is raised, so the request
fails). Lists read on every request (revoked, replaced) are cached for a couple of seconds.

On the files backend one process owns the data directory, so counters need no more than a lock; claims use files
created with O_EXCL, so even two processes cannot both get one."""
from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
from pathlib import Path

from backend.app.logs import LOG
from backend.app.storage.store import get_store

REVOKED_KEY = "meta/revoked-sessions.json"           # documents of earlier versions: still read (sessions ended by
REPLACED_KEY = "meta/replaced-sessions.json"         # an instance that is not updated yet), never written
CACHE_SECONDS = 2.0
SWEEP_SECONDS = 600
CLAIMS_FOLDER = "records/claims"
_LOCK = threading.Lock()
_SWEPT: dict[str, float] = {}
_cache: dict[str, object] = {"at": 0.0, "revoked": {}, "store": None}


def _now() -> float:
    return time.time()


def _ms(seconds: float) -> int:
    return int(seconds * 1000)


def _db():
    from backend.app.db import entities as ent  # noqa: PLC0415
    return ent.get_entities(), ent.SECURITY_STATE


def _subject(text: str) -> str:
    """The counter's name; a long one as its hash (the column holds 128 characters)."""
    return text if len(text) <= 100 else "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _where(store) -> str:
    """Which store the cache belongs to (tests and tools may switch the data directory)."""
    return getattr(store, "url", None) or str(store.root)


def _add(kind: str, subject: str, lifetime_seconds: float, data: dict | None = None, ident: str = "") -> dict:
    """Add one row; returns it."""
    db, entity = _db()
    ident = ident or f"{kind}:{secrets.token_hex(16)}"
    now = _now()
    row = {"id": ident, "kind": kind, "subject": _subject(subject), "at": _ms(now), "until": _ms(now + lifetime_seconds),
           **({"data": data} if data else {})}
    db.put(entity, row)
    _sweep()
    return row


def _rows(kind: str, subject: str | None = None) -> list[dict]:
    """The rows of a kind (and subject) that still mean something."""
    db, entity = _db()
    where = {"kind": kind, **({"subject": _subject(subject)} if subject is not None else {})}
    now = _ms(_now())
    return [row for row in db.find(entity, where) if row["until"] > now]


def _sweep() -> None:
    """Delete expired rows (and old claim files) every ten minutes; a failure here never stops a request."""
    place = _where(get_store())
    if time.monotonic() - _SWEPT.get(place, float("-inf")) < SWEEP_SECONDS:
        return
    _SWEPT[place] = time.monotonic()
    try:
        db, entity = _db()
        db.delete_below(entity, "until", _ms(time.time()))
        folder = _claims_folder()
        for item in folder.iterdir() if folder is not None and folder.is_dir() else ():
            if item.stat().st_mtime < time.time() - 32 * 86400:          # longer than any session may last
                item.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001 - tidying only
        LOG.warning("Expired sign-in rows could not be deleted", exc_info=True)


# ----------------------------------------------------------------- used once
def _claims_folder() -> Path | None:
    store = get_store()
    return store.root.joinpath(*CLAIMS_FOLDER.split("/")) if store.backend == "files" else None


def _claim_id(key: str) -> str:
    return "claim:" + hashlib.sha256(key.encode("utf-8")).hexdigest()


def claim_once(key: str, lifetime_seconds: float) -> bool:
    """True for exactly one caller ever (for the lifetime), on all instances together; False for all others.

    The database decides: a row is inserted under the key, and a primary key is taken only once. An error of the storage is
    raised - never an answer, so a one-time thing is refused rather than used twice."""
    ident = _claim_id(key)
    folder = _claims_folder()
    if folder is not None:
        folder.mkdir(parents=True, exist_ok=True)
        try:
            os.close(os.open(folder / ident.split(":", 1)[1], os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            return False
        return True
    db, entity = _db()
    now = _now()
    added = db.insert(entity, {"id": ident, "kind": "claim", "subject": _subject(key), "at": _ms(now), "until": _ms(now + lifetime_seconds)})
    _sweep()
    return added


def claimed_at(key: str) -> float | None:
    """When the key was claimed (seconds since 1970), or None."""
    folder = _claims_folder()
    if folder is not None:
        try:
            return (folder / _claim_id(key).split(":", 1)[1]).stat().st_mtime
        except FileNotFoundError:
            return None
    db, entity = _db()
    row = db.get(entity, _claim_id(key))
    return row["at"] / 1000 if row else None


def give_back(key: str) -> None:
    """Undo a claim whose work was refused before anything happened (a password that breaks the rules)."""
    folder = _claims_folder()
    if folder is not None:
        (folder / _claim_id(key).split(":", 1)[1]).unlink(missing_ok=True)
        return
    db, entity = _db()
    db.delete(entity, _claim_id(key))


# ----------------------------------------------------------------- signed-out sessions
def revoke_session(nonce: str, lifetime_seconds: float) -> None:
    if not nonce:
        return
    _add("revoked", nonce, lifetime_seconds, ident=f"revoked:{hashlib.sha256(nonce.encode()).hexdigest()}")
    with _LOCK:
        _cache["at"] = 0.0                             # this instance sees it at once, the others within CACHE_SECONDS


def is_revoked(nonce: str | None) -> bool:
    if not nonce:
        return False
    store = get_store()
    with _LOCK:
        fresh = _now() - float(_cache["at"]) <= CACHE_SECONDS and _cache["store"] == _where(store)
        revoked: dict = _cache["revoked"]  # type: ignore[assignment]
    if not fresh:
        at = _now()
        revoked = {row["subject"]: row["until"] / 1000 for row in _rows("revoked")}
        revoked.update({n: exp for n, exp in (store.read_json(REVOKED_KEY) or {}).items() if n not in revoked})
        with _LOCK:
            _cache.update({"at": at, "revoked": revoked, "store": _where(store)})
    expiry = revoked.get(_subject(nonce))
    return bool(expiry and expiry > _now())


# ----------------------------------------------------------------- counted tries
def recent_failures(client: str, window_seconds: float = 600) -> int:
    since = _ms(_now() - window_seconds)
    return sum(1 for row in _rows("event", client) if row["at"] > since)


def seconds_until_below(client: str, window_seconds: float, limit: int) -> int:
    """How long until fewer than `limit` failures are left in the window (0: not over the limit now)."""
    now = _now()
    stamps = sorted(row["at"] / 1000 for row in _rows("event", client) if row["at"] / 1000 > now - window_seconds)
    if len(stamps) < limit:
        return 0
    return max(1, int(stamps[len(stamps) - limit] + window_seconds - now + 0.999))


def record_failure(client: str, window_seconds: float = 600, *, of: str = "") -> str:
    """Count one event for `client`; it means something for window_seconds. `of`: whose try it was (see
    clear_failures). Returns the row's id for forget_failure().

    Count FIRST and look at the number after, when the limit must also hold for tries made at the same moment."""
    return _add("event", client, window_seconds, {"of": of} if of else None)["id"]


def forget_failure(ident: str) -> None:
    """Take one counted try back (it turned out not to be a failure)."""
    db, entity = _db()
    db.delete(entity, ident)


def account_key(username: str) -> str:
    """The failed sign-in counter of one account (by name, also for names that do not exist)."""
    return "user:" + username.strip().casefold()[:64]


def clear_failures(client: str, *, of: str = "") -> None:
    """Forget the counted tries of `client`; with `of`, only those made for that account."""
    db, entity = _db()
    if not of:
        db.delete_where(entity, {"kind": "event", "subject": _subject(client)})
        return
    for row in _rows("event", client):
        if (row.get("data") or {}).get("of") == of:
            db.delete(entity, row["id"])


# ----------------------------------------------------------------- one browser per user
# Signing in on another browser (or a private window) replaces the session there: the old one is told so and is signed
# out GRACE seconds later. REPORTING_SINGLE_SESSION=false lets a user stay signed in on several browsers.
_replaced_cache: dict[str, object] = {"at": 0.0, "replaced": {}, "store": None}


def single_session() -> bool:
    return os.getenv("REPORTING_SINGLE_SESSION", "true").strip().lower() not in ("0", "false", "no", "off")


def grace_seconds() -> float:
    try:
        return max(0.0, min(float(os.getenv("REPORTING_SINGLE_SESSION_GRACE", "10")), 300.0))
    except ValueError:
        return 10.0


def _replace(old: dict, agent: str) -> None:
    """The session `old` (an "active" row) ends in grace_seconds()."""
    nonce = str((old.get("data") or {}).get("nonce") or "")
    if not nonce:
        return
    _add("replaced", nonce, max(1.0, old["until"] / 1000 - _now()), {"logoutAt": _now() + grace_seconds(), "agent": agent[:120]},
         ident=f"replaced:{hashlib.sha256(nonce.encode()).hexdigest()}")
    db, entity = _db()
    db.delete(entity, old["id"])


def claim_session(username: str, nonce: str, agent: str, lifetime_seconds: float) -> dict | None:
    """Make `nonce` the user's one session. Returns the session it replaces ({agent, at}) or None.

    Each sign-in adds its own row and then looks at the others, so of two sign-ins at the same moment (on two
    instances) exactly one stays: the newest (by time, then id). It is compared with the row this call wrote, not with
    the one it reads back: a newer sign-in may have taken that away already, and must not be ended for it."""
    if not single_session() or not username or not nonce:
        return None
    subject = f"session:{username.casefold()}"
    me = _add("active", subject, lifetime_seconds, {"nonce": nonce, "agent": agent[:120]},
              ident=f"active:{hashlib.sha256(nonce.encode()).hexdigest()}")
    previous = None
    for row in sorted((row for row in _rows("active", subject) if row["id"] != me["id"]), key=lambda row: (row["at"], row["id"])):
        if (row["at"], row["id"]) > (me["at"], me["id"]):
            _replace(me, str((row.get("data") or {}).get("agent") or ""))        # a newer sign-in came in between
            break
        _replace(row, agent)
        previous = row
    with _LOCK:
        _replaced_cache["at"] = 0.0
    return {"agent": (previous.get("data") or {}).get("agent", ""), "at": previous["at"] / 1000} if previous else None


def release_session(username: str, nonce: str) -> None:
    """Sign-out: the user has no active session any more (a later sign-in replaces nothing)."""
    if not username or not nonce:
        return
    db, entity = _db()
    db.delete(entity, f"active:{hashlib.sha256(nonce.encode()).hexdigest()}")


def replaced(nonce: str | None) -> dict | None:
    """{logoutAt, agent} when this session was replaced by a sign-in on another browser."""
    if not nonce:
        return None
    store = get_store()
    with _LOCK:
        fresh = _now() - float(_replaced_cache["at"]) <= CACHE_SECONDS and _replaced_cache["store"] == _where(store)
        found: dict = _replaced_cache["replaced"]  # type: ignore[assignment]
    if not fresh:
        at = _now()
        found = {row["subject"]: row.get("data") or {} for row in _rows("replaced")}
        found.update({n: item for n, item in (store.read_json(REPLACED_KEY) or {}).items() if n not in found and item.get("exp", 0) > at})
        with _LOCK:
            _replaced_cache.update({"at": at, "replaced": found, "store": _where(store)})
    return found.get(_subject(nonce))


def replaced_and_over(nonce: str | None) -> bool:
    item = replaced(nonce)
    return bool(item and item.get("logoutAt", 0) <= _now())


def describe_agent(user_agent: str, address: str = "") -> str:
    """'Firefox on Windows (10.0.0.5)' from a User-Agent header."""
    ua = user_agent or ""
    browser = next((name for token, name in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                                              ("Safari/", "Safari")) if token in ua), "a browser")
    system = next((name for token, name in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                             ("Mac OS", "macOS"), ("Linux", "Linux")) if token in ua), "")
    text = f"{browser} on {system}" if system else browser
    return f"{text} ({address})" if address else text
