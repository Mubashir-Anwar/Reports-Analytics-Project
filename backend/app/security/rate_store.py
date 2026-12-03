"""Calls per minute per API key, counted the same by every instance of the service.

Where the count is kept (REPORTING_RATE_STORE):
    redis://… or rediss://…   Redis: one atomic script per call (a sorted set per key; exact one-minute window)
    db                         the system database every instance already shares (REPORTING_STORAGE mongodb / sql /
                               postgresql): one row per call, kept for a minute
    memory                     this process only (right for one instance)
    (not set)                  db when the system database is shared, memory when it is the files backend

hit(key_id, limit) answers 0 when the call may go ahead, else the seconds to wait.

When the shared store cannot be reached (REPORTING_RATE_STORE_DOWN):
    local (default)   this instance counts in memory meanwhile, with its share of the limit: limit / REPORTING_INSTANCES
                      (the number of instances behind the load balancer, default 1), so together they stay near the
                      limit. The service log says so once a minute and Admin → Monitoring shows "rate_store_down".
    closed            every API-key call is refused (429, try again in 30 s) until the store answers again: no instance
                      can let more through than the limit, at the price of the API being unavailable meanwhile.

Redis takes the time from the Redis server (TIME), so instances whose clocks differ still count the same minute.

day_hit(key_id, quota) does the same for the calls of one day (UTC) per key, the key's daily quota. Redis keeps one
counter per key and day; the system database one row per key, day and instance (each instance writes only its own
row, the count is their sum), so two instances answering at the very same moment can go a call or two over.
"""
from __future__ import annotations

import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.app.logs import LOG

WINDOW_MS = 60_000

# One Redis call: drop calls older than the window, count, then add this one only if there is room.
# Answers 0 (go ahead) or the milliseconds until the oldest call leaves the window. The time is the Redis server's own
# (TIME), the same for every instance; ARGV[1] (the instance's clock) is used only by a store without TIME.
REDIS_SCRIPT = """
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)
local window = tonumber(ARGV[2]); local limit = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - window)
if redis.call('ZCARD', KEYS[1]) >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  return math.max(1, window - (now - tonumber(oldest[2])))
end
redis.call('ZADD', KEYS[1], now, ARGV[4])
redis.call('PEXPIRE', KEYS[1], window)
return 0
"""


DAY_SCRIPT = """
local used = redis.call('INCR', KEYS[1])
if used == 1 then redis.call('EXPIRE', KEYS[1], 172800) end
if used > tonumber(ARGV[1]) then redis.call('DECR', KEYS[1]); return 0 end
return used
"""
INSTANCE = secrets.token_hex(6)            # this process, for its own row of the day counts
DOWN_WAIT_SECONDS = 30                     # "closed": how long a caller is told to wait while the store is down


def _wait_seconds(milliseconds: float) -> int:
    return max(1, int(milliseconds / 1000) + 1)


def day_of(now_ms: float) -> str:
    return datetime.fromtimestamp(now_ms / 1000, timezone.utc).strftime("%Y-%m-%d")


def until_tomorrow(now_ms: float) -> int:
    """Seconds until the next day starts (UTC), when a used-up daily quota is free again."""
    moment = datetime.fromtimestamp(now_ms / 1000, timezone.utc)
    tomorrow = (moment + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((tomorrow - moment).total_seconds()) + 1)


class MemoryStore:
    """This process only."""
    kind = "memory"

    def __init__(self) -> None:
        self.hits: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def hit(self, key_id: str, limit: int, now_ms: float) -> int:
        with self.lock:
            hits = [moment for moment in self.hits.get(key_id, []) if now_ms - moment < WINDOW_MS]
            if len(hits) >= limit:
                self.hits[key_id] = hits
                return _wait_seconds(WINDOW_MS - (now_ms - hits[0]))
            hits.append(now_ms)
            self.hits[key_id] = hits
        return 0

    def day_hit(self, key_id: str, quota: int, now_ms: float) -> int:
        day = day_of(now_ms)
        with self.lock:
            days = getattr(self, "days", None)
            if days is None:
                days = self.days = {}
            used = days.get((key_id, day), 0)
            if used >= quota:
                return until_tomorrow(now_ms)
            days[(key_id, day)] = used + 1
        return 0

    def day_used(self, key_id: str, now_ms: float) -> int:
        with self.lock:
            return (getattr(self, "days", None) or {}).get((key_id, day_of(now_ms)), 0)

    def clear(self) -> None:
        with self.lock:
            self.hits.clear()
            self.days = {}


class RedisStore:
    kind = "redis"

    def __init__(self, url: str, client: Any = None) -> None:
        if client is None:
            import redis  # noqa: PLC0415 - only when Redis is chosen
            client = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)
        self.client = client
        self.script = client.register_script(REDIS_SCRIPT)
        self.day_script = client.register_script(DAY_SCRIPT)

    def hit(self, key_id: str, limit: int, now_ms: float) -> int:
        member = f"{int(now_ms)}-{secrets.token_hex(4)}"
        wait_ms = int(self.script(keys=[f"rs:rate:{key_id}"], args=[int(now_ms), WINDOW_MS, limit, member]))
        return _wait_seconds(wait_ms) if wait_ms else 0

    def day_hit(self, key_id: str, quota: int, now_ms: float) -> int:
        used = int(self.day_script(keys=[f"rs:day:{key_id}:{day_of(now_ms)}"], args=[quota]))
        return 0 if used else until_tomorrow(now_ms)

    def day_used(self, key_id: str, now_ms: float) -> int:
        return int(self.client.get(f"rs:day:{key_id}:{day_of(now_ms)}") or 0)


class DatabaseStore:
    """One row per call in the shared system database. A call adds its row first, then counts the rows of the last
    minute in a fixed order (time, id): every instance sees the same order, so exactly `limit` calls go ahead and a
    refused call takes its row away again."""
    kind = "db"

    def hit(self, key_id: str, limit: int, now_ms: float) -> int:
        from backend.app.db import entities as ent  # noqa: PLC0415
        db = ent.get_entities()
        mine = {"id": f"{key_id[:20]}-{int(now_ms)}-{secrets.token_hex(6)}", "keyId": key_id, "at": int(now_ms)}
        db.put(ent.RATE_HITS, mine)
        live = []
        for row in db.find(ent.RATE_HITS, {"keyId": key_id}):
            if now_ms - int(row["at"]) >= WINDOW_MS:
                db.delete(ent.RATE_HITS, row["id"])           # older than a minute: no longer counts
            else:
                live.append(row)
        live.sort(key=lambda row: (int(row["at"]), row["id"]))
        place = next((index for index, row in enumerate(live) if row["id"] == mine["id"]), len(live))
        if place < limit:
            return 0
        db.delete(ent.RATE_HITS, mine["id"])
        return _wait_seconds(WINDOW_MS - (now_ms - int(live[0]["at"])))

    def __init__(self) -> None:
        self.lock = threading.Lock()

    def _rows(self, key_id: str, day: str) -> list[dict[str, Any]]:
        from backend.app.db import entities as ent  # noqa: PLC0415
        db, rows = ent.get_entities(), []
        for row in db.find(ent.RATE_DAYS, {"keyId": key_id}):
            if row["day"] < day:
                db.delete(ent.RATE_DAYS, row["id"])            # an earlier day: no longer counts
            elif row["day"] == day:
                rows.append(row)
        return rows

    def day_hit(self, key_id: str, quota: int, now_ms: float) -> int:
        from backend.app.db import entities as ent  # noqa: PLC0415
        day = day_of(now_ms)
        with self.lock:                                       # this instance's own row: one writer at a time
            rows = self._rows(key_id, day)
            if sum(int(row["calls"]) for row in rows) >= quota:
                return until_tomorrow(now_ms)
            own = next((row for row in rows if row["instance"] == INSTANCE), None)
            ent.get_entities().put(ent.RATE_DAYS, {"id": f"{key_id[:20]}-{day}-{INSTANCE}", "keyId": key_id, "day": day,
                                                   "instance": INSTANCE, "calls": int((own or {}).get("calls", 0)) + 1})
        return 0

    def day_used(self, key_id: str, now_ms: float) -> int:
        return sum(int(row["calls"]) for row in self._rows(key_id, day_of(now_ms)))


_LOCK = threading.Lock()
_STORE: Any = None
_FALLBACK = MemoryStore()
_LAST_PROBLEM = 0.0
_DOWN_SINCE = 0.0                          # time.time() of the first failure in a row (0 = the store answers)
_DOWN_ERROR = ""


def when_down() -> str:
    """local | closed (REPORTING_RATE_STORE_DOWN): what to do while the shared store does not answer."""
    value = os.getenv("REPORTING_RATE_STORE_DOWN", "local").strip().lower() or "local"
    if value not in ("local", "closed"):
        raise RuntimeError("REPORTING_RATE_STORE_DOWN must be local or closed")
    return value


def instances() -> int:
    """How many instances share the limit (REPORTING_INSTANCES, 1-1000); used only while the store is down."""
    try:
        return max(1, min(1000, int(os.getenv("REPORTING_INSTANCES", "1") or 1)))
    except ValueError:
        return 1


def local_share(limit: int) -> int:
    """This instance's part of a limit while it counts alone (at least 1)."""
    return max(1, -(-limit // instances()))


def status() -> dict[str, Any]:
    """For Admin → Monitoring: which store, and whether it is down (since when, why)."""
    try:
        kind = choice()
    except RuntimeError as exc:
        return {"store": "invalid", "down": True, "since": 0, "error": str(exc), "whenDown": "local"}
    return {"store": kind, "down": bool(_DOWN_SINCE), "since": _DOWN_SINCE, "error": _DOWN_ERROR, "whenDown": when_down(),
            "instances": instances()}


def _answered() -> None:
    global _DOWN_SINCE, _DOWN_ERROR  # noqa: PLW0603
    if _DOWN_SINCE:
        LOG.info("The rate-limit store answers again after %.0f s", time.time() - _DOWN_SINCE)
        _DOWN_SINCE, _DOWN_ERROR = 0.0, ""


def _failed(chosen: Any, exc: BaseException) -> None:
    global _LAST_PROBLEM, _DOWN_SINCE, _DOWN_ERROR  # noqa: PLW0603
    if not _DOWN_SINCE:
        _DOWN_SINCE = time.time()
    _DOWN_ERROR = type(exc).__name__
    if time.monotonic() - _LAST_PROBLEM > 60:
        _LAST_PROBLEM = time.monotonic()
        how = ("refusing API-key calls meanwhile (REPORTING_RATE_STORE_DOWN=closed)" if when_down() == "closed"
               else f"counting in this instance meanwhile ({instances()} instance(s) share the limit)")
        LOG.warning("The rate-limit store (%s) could not be reached (%s); %s", chosen.kind, type(exc).__name__, how)


def choice() -> str:
    """redis / db / memory, from REPORTING_RATE_STORE and the system database."""
    from backend.app.storage.store import storage_settings  # noqa: PLC0415
    wanted = os.getenv("REPORTING_RATE_STORE", "").strip()
    if wanted.lower().startswith(("redis://", "rediss://")):
        return "redis"
    if wanted.lower() in ("db", "memory"):
        return wanted.lower()
    if wanted:
        raise RuntimeError("REPORTING_RATE_STORE must be redis://…, db or memory")
    return "memory" if storage_settings()[0] == "files" else "db"


def store() -> Any:
    global _STORE  # noqa: PLW0603 - one store per process
    with _LOCK:
        if _STORE is None:
            kind = choice()
            _STORE = (RedisStore(os.environ["REPORTING_RATE_STORE"].strip()) if kind == "redis"
                      else DatabaseStore() if kind == "db" else MemoryStore())
        return _STORE


def reset(replacement: Any = None) -> None:
    """Forget the store (settings changed, or a test hands one in)."""
    global _STORE  # noqa: PLW0603
    global _DOWN_SINCE, _DOWN_ERROR  # noqa: PLW0603
    with _LOCK:
        _STORE = replacement
    _FALLBACK.clear()
    _DOWN_SINCE, _DOWN_ERROR = 0.0, ""


def hit(key_id: str, limit: int) -> int:
    """0 when the call may go ahead, else the seconds to wait."""
    if limit <= 0:
        return 0
    now_ms = time.time() * 1000
    chosen = store()
    try:
        wait = chosen.hit(key_id, limit, now_ms)
    except Exception as exc:  # noqa: BLE001 - a store that is down: REPORTING_RATE_STORE_DOWN decides
        if chosen is _FALLBACK or isinstance(chosen, MemoryStore):
            raise
        _failed(chosen, exc)
        if when_down() == "closed":
            return DOWN_WAIT_SECONDS
        return _FALLBACK.hit(key_id, local_share(limit), now_ms)
    _answered()
    return wait


def day_hit(key_id: str, quota: int) -> int:
    """0 when today's quota has room (and counts this call), else the seconds until tomorrow (UTC)."""
    if quota <= 0:
        return 0
    now_ms = time.time() * 1000
    chosen = store()
    try:
        wait = chosen.day_hit(key_id, quota, now_ms)
    except Exception as exc:  # noqa: BLE001 - as hit(): REPORTING_RATE_STORE_DOWN decides
        if chosen is _FALLBACK or isinstance(chosen, MemoryStore):
            raise
        _failed(chosen, exc)
        if when_down() == "closed":
            return DOWN_WAIT_SECONDS
        return _FALLBACK.day_hit(key_id, local_share(quota), now_ms)
    _answered()
    return wait


def day_used(key_id: str) -> int | None:
    """Calls counted today for the key's daily quota (None when the store cannot be reached)."""
    try:
        return store().day_used(key_id, time.time() * 1000)
    except Exception:  # noqa: BLE001 - shown on the usage page only
        return None
