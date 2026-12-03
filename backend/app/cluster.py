"""Several instances of the service behind one load balancer: who is running, what each one does, and work that only
one instance may do at a time.

REPORTING_ROLE (default all)
    all      answers requests and runs background reports (one instance, or every instance the same)
    web      answers requests; background and scheduled reports wait in the shared queue for a worker
    worker   runs background and scheduled reports from the shared queue, and the scheduler; keep it out of the
             load balancer (it still answers /health)

Every instance writes its row in service_instances every REPORTING_HEARTBEAT_SECONDS (default 10): its role, version,
and what it is doing (reports running and waiting, downloads, background runs). An instance not seen for three
heartbeats (at least 30 s) is taken as stopped: what it was making is marked failed so nobody waits for it, and
Admin → Capacity shows it as gone.

lease(name) gives one instance at a time the right to do something (the scheduler): taken with an atomic insert in
the system database, renewed by its holder, taken over by another instance when the holder stops renewing.
"""
from __future__ import annotations

import os
import secrets
import socket
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from backend.app.constants import SERVICE_VERSION
from backend.app.logs import LOG

ROLES = ("all", "web", "worker")
INSTANCE_ID = f"{(os.getenv('REPORTING_INSTANCE_NAME', '').strip() or socket.gethostname())[:40]}-{os.getpid()}-{secrets.token_hex(4)}"
_STATS: dict[str, Callable[[], Any]] = {}
_STATE: dict[str, Any] = {"thread": None, "stop": threading.Event(), "startedAt": "", "beats": 0, "error": ""}


def now_ms() -> int:
    return int(time.time() * 1000)


def role() -> str:
    value = os.getenv("REPORTING_ROLE", "all").strip().lower() or "all"
    if value not in ROLES:
        raise RuntimeError("REPORTING_ROLE must be all, web or worker")
    return value


def runs_work() -> bool:
    """Does this instance run background and scheduled reports?"""
    return role() in ("all", "worker")


def heartbeat_seconds() -> int:
    try:
        return max(2, min(300, int(os.getenv("REPORTING_HEARTBEAT_SECONDS", "10") or 10)))
    except ValueError:
        return 10


def dead_after_ms() -> int:
    """How long an instance may stay silent before it is taken as stopped."""
    return max(30_000, 3 * heartbeat_seconds() * 1000)


def shared() -> bool:
    """Several instances can share this service only through a shared system database (not the files backend)."""
    from backend.app.storage.store import storage_settings  # noqa: PLC0415
    return storage_settings()[0] != "files"


def add_stats(name: str, provider: Callable[[], Any]) -> None:
    """What this instance reports in its heartbeat (the run gate, downloads, background runs)."""
    _STATS[name] = provider


def _stats() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, provider in list(_STATS.items()):
        try:
            out[name] = provider()
        except Exception as exc:  # noqa: BLE001 - one broken counter must not stop the heartbeat
            out[name] = {"error": str(exc)[:200]}
    try:
        import psutil  # noqa: PLC0415 - optional
        out["memoryMb"] = round(psutil.Process().memory_info().rss / 1_048_576)
    except Exception:  # noqa: BLE001
        pass
    return out


def marker_folder() -> Any:
    """<export folder>/.instances: each instance keeps a small file there, so Admin → Capacity can tell whether every
    instance sees the same (shared) export folder."""
    from backend.app.rendering import spool  # noqa: PLC0415
    folder = spool.export_directory() / ".instances"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _touch_marker() -> None:
    try:
        (marker_folder() / f"{INSTANCE_ID}.txt").write_text(str(now_ms()), encoding="utf-8")
    except OSError as exc:
        LOG.warning("The export folder cannot be written: %s", exc)


def sees_folder_of(instance_id: str) -> bool:
    """Does this instance see the marker another instance wrote (= the same export folder)?"""
    return (marker_folder() / f"{instance_id}.txt").is_file()


def beat() -> dict[str, Any]:
    """Write this instance's row now."""
    from backend.app.db import entities as ent  # noqa: PLC0415
    _touch_marker()
    row = {"instanceId": INSTANCE_ID, "name": (os.getenv("REPORTING_INSTANCE_NAME", "").strip() or socket.gethostname())[:80],
           "role": role(), "host": socket.gethostname()[:120], "pid": os.getpid(), "version": SERVICE_VERSION,
           "startedAt": _STATE["startedAt"] or datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "seenAt": now_ms(), "stats": _stats()}
    ent.get_entities().put(ent.SERVICE_INSTANCES, row)
    _STATE["beats"] += 1
    return row


def instances(include_gone: bool = True) -> list[dict[str, Any]]:
    """Every instance's last heartbeat, with alive = seen within the dead-after time."""
    from backend.app.db import entities as ent  # noqa: PLC0415
    moment, limit = now_ms(), dead_after_ms()
    rows = ent.get_entities().find(ent.SERVICE_INSTANCES)
    out = []
    for row in rows:
        row["alive"] = moment - int(row.get("seenAt") or 0) < limit
        row["self"] = row["instanceId"] == INSTANCE_ID
        if include_gone or row["alive"]:
            out.append(row)
    return sorted(out, key=lambda row: (not row["alive"], row.get("name") or "", row["instanceId"]))


def alive_ids() -> set[str]:
    return {row["instanceId"] for row in instances(include_gone=False)} | {INSTANCE_ID}


def others_alive() -> bool:
    """Another instance is running now (so start-up clean-up must leave its work alone)."""
    return any(row["alive"] and not row["self"] for row in instances())


def forget_gone(older_than_ms: int = 24 * 3600 * 1000) -> int:
    """Rows of instances gone for more than a day are removed (Admin → Capacity shows the recent ones)."""
    from backend.app.db import entities as ent  # noqa: PLC0415
    cutoff, removed = now_ms() - older_than_ms, 0
    for row in instances():
        if int(row.get("seenAt") or 0) < cutoff:
            removed += ent.get_entities().delete(ent.SERVICE_INSTANCES, row["instanceId"])
            (marker_folder() / f"{row['instanceId']}.txt").unlink(missing_ok=True)
    return removed


# ------------------------------------------------------------------ leases
def lease(name: str, seconds: int) -> bool:
    """True while this instance holds `name`: takes it when free or expired, renews it when already held."""
    from backend.app.db import entities as ent  # noqa: PLC0415
    db, moment = ent.get_entities(), now_ms()
    mine = {"name": name, "holder": INSTANCE_ID, "until": moment + seconds * 1000}
    held = db.get(ent.LEASES, name)
    if held is None:
        return db.insert(ent.LEASES, mine)
    if held["holder"] == INSTANCE_ID:
        db.put(ent.LEASES, mine)
        return True
    if int(held["until"]) > moment and held["holder"] in alive_ids():
        return False
    # expired, or its holder stopped: only the instance whose delete removes exactly that row may insert next
    if db.delete_where(ent.LEASES, {"name": name, "holder": held["holder"], "until": int(held["until"])}) != 1:
        return False
    return db.insert(ent.LEASES, mine)


def release(name: str) -> None:
    from backend.app.db import entities as ent  # noqa: PLC0415
    ent.get_entities().delete_where(ent.LEASES, {"name": name, "holder": INSTANCE_ID})


def holder(name: str) -> str:
    from backend.app.db import entities as ent  # noqa: PLC0415
    held = ent.get_entities().get(ent.LEASES, name)
    return held["holder"] if held and int(held["until"]) > now_ms() else ""


# ------------------------------------------------------------------ life cycle
def _loop() -> None:
    stop: threading.Event = _STATE["stop"]
    last_cleanup = 0.0
    while not stop.wait(heartbeat_seconds()):
        try:
            beat()
            _STATE["error"] = ""
            if time.monotonic() - last_cleanup > 3600:
                last_cleanup = time.monotonic()
                forget_gone()
        except Exception as exc:  # noqa: BLE001 - the heartbeat must keep running
            if not _STATE["error"]:
                LOG.warning("Heartbeat could not be written: %s", exc)
            _STATE["error"] = str(exc)[:300]


def start() -> None:
    role()                                     # a wrong REPORTING_ROLE stops the start with a clear message
    _STATE["startedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _STATE["stop"] = threading.Event()
    try:
        beat()
    except Exception as exc:  # noqa: BLE001 - the system database check in monitoring reports the database itself
        LOG.warning("First heartbeat failed: %s", exc)
    if _STATE["thread"] is None:
        thread = threading.Thread(target=_loop, name="heartbeat", daemon=True)
        _STATE["thread"] = thread
        thread.start()
    LOG.info("Instance %s started as %s", INSTANCE_ID, role())


def stop() -> None:
    """A clean stop removes this instance's row at once (a crash leaves it to time out)."""
    _STATE["stop"].set()
    _STATE["thread"] = None
    try:
        from backend.app.db import entities as ent  # noqa: PLC0415
        release("scheduler")
        ent.get_entities().delete(ent.SERVICE_INSTANCES, INSTANCE_ID)
        (marker_folder() / f"{INSTANCE_ID}.txt").unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def status() -> dict[str, Any]:
    return {"instanceId": INSTANCE_ID, "role": role(), "shared": shared(), "heartbeatSeconds": heartbeat_seconds(),
            "beats": _STATE["beats"], "error": _STATE["error"]}
