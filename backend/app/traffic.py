"""Who is calling, how often, and who is refused before any work is done (Admin → Traffic).

Guard is the outermost layer of the app. Every request (but /assets, /health, /ready, /metrics) goes through decide(),
which reads only memory, so refusing a flood costs next to nothing:

    1. an address an administrator blocked                                    403
    2. a caller that has not proven who it is (no valid session, key or embed token seen from it):
         * its address sent too many wrong keys: blocked for a while          429
         * more calls a minute than REPORTING_TRAFFIC_ANON_PER_MINUTE         429
    3. the whole server process: REPORTING_TRAFFIC_MAX_PER_SECOND             503
       (three seconds' worth may come at once; unproven callers may use only the first 70 %, so a flood of strangers
       never takes the places of people who are signed in)

A caller is proven when the app itself accepted its session, API key or embed token (request.state, read after the
answer); that is remembered for PROVEN_SECONDS under a hash of the credential. A proven caller is never refused for what
others do from the same address (an office behind one IP). A blocked address may still make one call a second, so a
person there can sign in and a good key there can prove itself.

The program name (User-Agent) is only shown, never trusted: anybody can write anything there. Counts and automatic
blocks are per server process; blocks made by an administrator (settings/traffic.json) hold on every one.
REPORTING_TRAFFIC_GUARD=off switches the refusing off (tests, load tools); callers are still listed.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import threading
import time
from collections import OrderedDict, deque
from http.cookies import CookieError, SimpleCookie
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from backend.app.constants import SESSION_COOKIE
from backend.app.logs import LOG

KEY = "settings/traffic.json"
RELOAD_SECONDS = 5.0
PROVEN_SECONDS = 600
CALLER_SECONDS = 900              # a caller not seen for this long leaves the list
MAX_CALLERS = 3000
MAX_ADDRESSES = 20_000
FREE = ("/assets/", "/favicon")
FREE_EXACT = {"/health", "/ready", "/metrics"}
SCRIPTS = re.compile(r"postman|insomnia|newman|curl|wget|python|httpx|aiohttp|axios|node|undici|go-http|java/|okhttp|libwww|"
                     r"powershell|k6|jmeter|apachebench|hey/|wrk|locust|ruby|php|guzzle|dart", re.I)
BOTS = re.compile(r"bot\b|bot/|crawl|spider|slurp|scan|nikto|sqlmap|nmap|masscan|zgrab|nuclei|headless", re.I)


def switched_on() -> bool:
    return os.getenv("REPORTING_TRAFFIC_GUARD", "on").strip().lower() not in ("off", "false", "0", "no")


def group_of(address: str) -> str:
    """Addresses that count as one: an IPv4 address, or an IPv6 /64 (one household or server owns all of it)."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return address[:64] or "?"
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


def tool_of(agent: str) -> str:
    """What the caller says it is: browser | script | bot | unknown."""
    if not agent:
        return "unknown"
    if BOTS.search(agent):
        return "bot"
    if SCRIPTS.search(agent):
        return "script"
    return "browser" if "mozilla/" in agent.lower() else "unknown"


class Bucket:
    """Tokens that fill at `rate` a second up to `size`; each call takes one."""
    __slots__ = ("tokens", "at")

    def __init__(self, size: float, now: float) -> None:
        self.tokens, self.at = size, now

    def take(self, rate: float, size: float, now: float, keep: float = 0.0) -> bool:
        self.tokens = min(size, self.tokens + max(0.0, now - self.at) * rate)
        self.at = now
        if self.tokens < 1 + keep:
            return False
        self.tokens -= 1
        return True


class Caller:
    __slots__ = ("address", "kind", "name", "agent", "seconds", "total", "refused", "wrong", "errors", "path", "first", "last", "peak")

    def __init__(self, address: str, now: float) -> None:
        self.address, self.kind, self.name, self.agent, self.path = address, "visitor", "", "", ""
        self.seconds: deque[list[int]] = deque(maxlen=60)        # [second, calls]
        self.total = self.refused = self.wrong = self.errors = self.peak = 0
        self.first = self.last = now

    def call(self, now: float) -> None:
        second = int(now)
        if self.seconds and self.seconds[-1][0] == second:
            self.seconds[-1][1] += 1
        else:
            self.seconds.append([second, 1])
        self.peak = max(self.peak, self.seconds[-1][1])
        self.total += 1
        self.last = now

    def within(self, now: float, seconds: int) -> int:
        return sum(count for second, count in self.seconds if second > now - seconds)


class Guard:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.clear()

    def clear(self) -> None:
        self.callers: OrderedDict[tuple[str, str], Caller] = OrderedDict()
        self.proven: OrderedDict[str, tuple[str, str, float]] = OrderedDict()     # credential → (kind, name, until)
        self.anonymous: OrderedDict[str, Bucket] = OrderedDict()
        self.wrong: OrderedDict[str, deque[float]] = OrderedDict()
        self.blocked: dict[str, dict[str, Any]] = {}                              # automatic: group → {until, at, why}
        self.trickle: dict[str, float] = {}
        self.server: Bucket | None = None
        self.seconds: deque[list[int]] = deque(maxlen=120)                        # [second, admitted, refused]
        self.refused = {"blocked": 0, "wrongKeys": 0, "visitor": 0, "busy": 0}
        self.unknown_proxy = ""
        self.loaded = float("-inf")
        self.limits = {"max": 0, "anonymous": 0, "wrong": 0, "minutes": 15}
        self.manual: list[dict[str, Any]] = []
        self.networks: list[tuple[Any, dict[str, Any]]] = []

    # ------------------------------------------------------------------ settings (read in a worker thread)
    def stale(self) -> bool:
        return time.monotonic() - self.loaded > RELOAD_SECONDS

    def load(self) -> None:
        from backend.app import limits  # noqa: PLC0415
        self.loaded = time.monotonic()
        found = {"max": int(limits.value("REPORTING_TRAFFIC_MAX_PER_SECOND")), "anonymous": int(limits.value("REPORTING_TRAFFIC_ANON_PER_MINUTE")),
                 "wrong": int(limits.value("REPORTING_TRAFFIC_WRONG_KEYS")), "minutes": int(limits.value("REPORTING_TRAFFIC_BLOCK_MINUTES"))}
        manual = read_blocks()
        with self.lock:
            self.limits, self.manual = found, manual
            self.networks = [(ipaddress.ip_network(item["address"]), item) for item in manual]

    # ------------------------------------------------------------------ deciding (event loop: memory only)
    def manual_block(self, address: str) -> dict[str, Any] | None:
        if not self.networks:
            return None
        try:
            ip = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError:
            return None
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        now = time.time()
        return next((item for network, item in self.networks
                     if ip.version == network.version and ip in network and (not item.get("until") or item["until"] > now)), None)

    def decide(self, address: str, credential: str, *, per_address: bool = True) -> tuple[int, int, str, str] | None:
        """None: go ahead. Else (status, seconds to wait, sentence, which rule)."""
        now, group = time.monotonic(), group_of(address)
        with self.lock:
            if self.manual_block(address):
                return 403, 0, "This network address is blocked by an administrator", "blocked"
            known = self.proven.get(credential) if credential else None
            proven = bool(known and known[2] > now)
            if not proven and per_address:
                block = self.blocked.get(group)
                if block and block["until"] <= now:
                    self.blocked.pop(group, None)
                    self.trickle.pop(group, None)
                    block = None
                if block:
                    if now - self.trickle.get(group, float("-inf")) < 1.0:
                        return 429, max(1, int(block["until"] - now)), "Too many wrong keys came from this network address; try again later", "wrongKeys"
                    self.trickle[group] = now
                per_minute = self.limits["anonymous"]
                if per_minute:
                    size = max(20.0, per_minute / 4)
                    bucket = self.anonymous.get(group)
                    if bucket is None:
                        bucket = self.anonymous[group] = Bucket(size, now)
                        if len(self.anonymous) > MAX_ADDRESSES:
                            self.anonymous.popitem(last=False)
                    else:
                        self.anonymous.move_to_end(group)
                    if not bucket.take(per_minute / 60, size, now):
                        return 429, 5, "Too many requests without a sign-in from this network address; try again in a few seconds", "visitor"
            most = self.limits["max"]
            if most:
                size = most * 3.0
                if self.server is None:
                    self.server = Bucket(size, now)
                if not self.server.take(most, size, now, keep=0.0 if proven else size * 0.3):
                    return 503, 2, "The server is busy (too many requests at this moment); try again in a few seconds", "busy"
        return None

    # ------------------------------------------------------------------ remembering
    def _caller(self, address: str, name: str, now: float) -> Caller:
        key = (address, name)
        found = self.callers.get(key)
        if found is None:
            found = self.callers[key] = Caller(address, now)
            if len(self.callers) > MAX_CALLERS:
                self.callers.popitem(last=False)
        else:
            self.callers.move_to_end(key)
        return found

    def _second(self, now: float, place: int) -> None:
        second = int(now)
        if not self.seconds or self.seconds[-1][0] != second:
            self.seconds.append([second, 0, 0])
        self.seconds[-1][place] += 1

    def note(self, address: str, credential: str, agent: str, path: str, *, status: int, who: tuple[str, str] | None = None,
             refused: str = "", wrong_key: bool = False, per_address: bool = True) -> None:
        """One finished (or refused) call."""
        now, group = time.monotonic(), group_of(address)
        with self.lock:
            if who is None and credential:
                known = self.proven.get(credential)
                who = (known[0], known[1]) if known and known[2] > now and not wrong_key else None
            elif who is not None and credential:
                self.proven[credential] = (who[0], who[1], now + PROVEN_SECONDS)
                self.proven.move_to_end(credential)
                if len(self.proven) > MAX_ADDRESSES:
                    self.proven.popitem(last=False)
            caller = self._caller(address, who[1] if who else "", now)
            caller.kind, caller.name = who or ("visitor", "")
            caller.agent, caller.path = agent[:160] or caller.agent, path[:160]
            caller.call(now)
            self._second(now, 2 if refused else 1)
            if refused:
                caller.refused += 1
                self.refused[refused] = self.refused.get(refused, 0) + 1
                return
            caller.errors += status >= 400
            if not wrong_key:
                return
            caller.wrong += 1
            most = self.limits["wrong"]
            if not most or not per_address or not switched_on():
                return
            times = self.wrong.setdefault(group, deque(maxlen=most))
            self.wrong.move_to_end(group)
            if len(self.wrong) > MAX_ADDRESSES:
                self.wrong.popitem(last=False)
            times.append(now)
            if len(times) >= most and now - times[0] <= 60 and group not in self.blocked:
                self.blocked[group] = {"until": now + self.limits["minutes"] * 60, "at": time.time(), "agent": agent[:160]}
                self.wrong.pop(group, None)
                LOG.warning("%s blocked for %d minutes: %d wrong keys in a minute", group, self.limits["minutes"], most)

    def free(self, address: str) -> bool:
        with self.lock:
            self.wrong.pop(group_of(address), None)
            return self.blocked.pop(group_of(address), None) is not None or self.blocked.pop(address, None) is not None

    # ------------------------------------------------------------------ Admin → Traffic
    def view(self) -> dict[str, Any]:
        now, clock = time.monotonic(), time.time()
        with self.lock:
            for key in [k for k, c in self.callers.items() if now - c.last > CALLER_SECONDS]:
                del self.callers[key]
            blocked_now = {group for group, item in self.blocked.items() if item["until"] > now}
            rows = []
            for caller in self.callers.values():
                ten, minute = caller.within(now, 10), caller.within(now, 60)
                group = group_of(caller.address)
                verdict, why = "ok", ""
                if self.manual_block(caller.address):
                    verdict, why = "blocked", "Blocked by an administrator"
                elif group in blocked_now and caller.kind == "visitor":
                    verdict, why = "blocked", "Blocked by itself: too many wrong keys"
                elif caller.wrong >= 3:
                    verdict, why = "suspicious", f"{caller.wrong} wrong keys"
                elif caller.kind == "visitor" and tool_of(caller.agent) == "bot":
                    verdict, why = "suspicious", "Says it is a bot or a scanner"
                elif caller.kind == "visitor" and caller.errors >= 20:
                    verdict, why = "suspicious", f"{caller.errors} calls that were refused or found nothing"
                elif ten >= 30 or minute >= 120:
                    verdict, why = "bulk", "Many calls in a short time"
                rows.append({"address": caller.address, "kind": caller.kind, "name": caller.name, "tool": tool_of(caller.agent),
                             "agent": caller.agent, "perSecond": round(ten / 10, 1), "peak": caller.peak, "minute": minute,
                             "total": caller.total, "refused": caller.refused, "wrongKeys": caller.wrong, "errors": caller.errors,
                             "lastPath": caller.path, "lastSecondsAgo": int(now - caller.last), "verdict": verdict, "why": why})
            order = {"blocked": 0, "suspicious": 1, "bulk": 2, "ok": 3}
            rows.sort(key=lambda row: (order[row["verdict"]], -row["minute"], -row["total"]))
            counts = {second: (admitted, refused) for second, admitted, refused in self.seconds}
            last = int(now) - 1
            chart = [{"ago": back, "admitted": counts.get(last - back, (0, 0))[0], "refused": counts.get(last - back, (0, 0))[1]}
                     for back in range(59, -1, -1)]
            automatic = [{"address": group, "automatic": True, "reason": "Too many wrong keys", "at": item["at"],
                          "until": clock + item["until"] - now} for group, item in self.blocked.items() if item["until"] > now]
            manual = [{**item, "automatic": False} for item in self.manual if not item.get("until") or item["until"] > clock]
            return {"on": switched_on(), "limits": dict(self.limits), "chart": chart, "callers": rows[:300], "more": max(0, len(rows) - 300),
                    "blocks": manual + automatic, "refused": dict(self.refused), "unknownProxy": self.unknown_proxy}


GUARD = Guard()


# ---------------------------------------------------------------------- blocks made by an administrator
def _store() -> Any:
    from backend.app.storage.store import get_store  # noqa: PLC0415
    return get_store()


def read_blocks() -> list[dict[str, Any]]:
    try:
        stored = (_store().read_json(KEY) or {}).get("blocks") or []
    except Exception:  # noqa: BLE001 - the guard never stops the service: keep what it had
        return list(GUARD.manual)
    out = []
    for item in stored:
        try:
            ipaddress.ip_network(str(item.get("address")))
            out.append(item)
        except (ValueError, AttributeError):
            continue
    return out


def add_block(address: str, *, minutes: int, reason: str, by: str, own: str) -> dict[str, Any]:
    """Block an address or a network (10.1.2.0/24). ValueError says why not."""
    try:
        network = ipaddress.ip_network(str(address).strip(), strict=False)
    except ValueError:
        raise ValueError("Give an IP address (203.0.113.9) or a network (203.0.113.0/24)") from None
    if network.num_addresses > (2 ** 16 if network.version == 4 else 2 ** 80):
        raise ValueError("That network is too big: at most /16 (IPv6: /48)")
    from backend.app.security.access import _parse_networks  # noqa: PLC0415
    proxies = _parse_networks(os.getenv("REPORTING_TRUSTED_PROXIES", ""), "REPORTING_TRUSTED_PROXIES")
    if network.is_loopback or any(network.version == other.version and network.overlaps(other) for other in proxies):
        raise ValueError("This is the server itself or its proxy: blocking it would block everybody")
    try:
        mine = ipaddress.ip_address(own.split("%", 1)[0])
    except ValueError:
        mine = None
    if mine is not None and mine.version == network.version and mine in network:
        raise ValueError("This is your own address: you would lock yourself out")
    item = {"address": str(network), "reason": str(reason or "").strip()[:200], "by": by, "at": time.time(),
            "until": time.time() + minutes * 60 if minutes else None}
    kept = [other for other in read_blocks() if other["address"] != item["address"] and not (other.get("until") and other["until"] < time.time())]
    if len(kept) >= 500:
        raise ValueError("At most 500 blocks; remove old ones first")
    _store().write_json(KEY, {"blocks": [*kept, item]})
    GUARD.load()
    return item


def remove_block(address: str) -> bool:
    stored = read_blocks()
    kept = [item for item in stored if item["address"] != address]
    if len(kept) != len(stored):
        _store().write_json(KEY, {"blocks": kept})
        GUARD.load()
    return GUARD.free(address) or len(kept) != len(stored)


# ---------------------------------------------------------------------- the outermost layer of the app
def _credential(request: Request) -> tuple[str, bool]:
    """(a hash of what the caller signs in with, is it a key in a header?)"""
    headers = request.headers
    bearer = headers.get("authorization", "")
    header = (headers.get("x-api-key") or (bearer if bearer[:7].lower() == "bearer " else "") or headers.get("x-admin-token")
              or headers.get("x-report-token") or "")
    value = header or headers.get("x-embed-token") or ""
    if not value:
        cookies = headers.get("cookie", "")
        if SESSION_COOKIE in cookies:
            try:
                jar = SimpleCookie(cookies)
                value = jar[SESSION_COOKIE].value if SESSION_COOKIE in jar else ""
            except CookieError:
                value = ""
    return (hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:32] if value else ""), bool(header)


def _who(state: dict[str, Any]) -> tuple[str, str] | None:
    """Who the app accepted this call from (what the guards left in request.state)."""
    chosen = state.get("traffic_who")
    if chosen:
        return chosen
    scope = state.get("report_scope")
    if scope and scope[0] == "key":
        return "key", str(scope[1].get("name") or scope[1].get("id"))
    actor = str(state.get("actor") or "")
    if actor in ("admin token", "designer token"):
        return "token", actor
    if state.get("session_user"):
        return "person", str(state["session_user"])
    return ("person", actor) if actor else None


class TrafficGuard:
    """ASGI middleware (add it last, so it is the first to see a request)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or path.startswith(FREE) or path in FREE_EXACT:
            await self.app(scope, receive, send)
            return
        from backend.app.security.access import client_address  # noqa: PLC0415 - it needs the settings first
        if GUARD.stale():
            GUARD.loaded = time.monotonic()              # the others go on with the old values meanwhile
            try:
                await run_in_threadpool(GUARD.load)
            except Exception:  # noqa: BLE001
                LOG.exception("The traffic limits could not be read")
        request = Request(scope)
        address = client_address(request)
        agent = request.headers.get("user-agent", "")
        credential, header_key = _credential(request)
        per_address = self._own_address(request, address)
        if switched_on():
            refusal = GUARD.decide(address, credential, per_address=per_address)
            if refusal is not None:
                status, wait, detail, rule = refusal
                GUARD.note(address, credential, agent, path, status=status, refused=rule)
                await self._refuse(send, status, wait, detail)
                return
        state = scope.setdefault("state", {})
        seen = {"status": 0}

        async def watch(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                seen["status"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, watch)
        finally:
            status = seen["status"] or 500
            who = _who(state) if hasattr(state, "get") else None
            GUARD.note(address, credential, agent, path, status=status, who=who,
                       wrong_key=header_key and who is None and status == 401, per_address=per_address)

    @staticmethod
    def _own_address(request: Request, address: str) -> bool:
        """False when the address is a proxy's that is not in REPORTING_TRUSTED_PROXIES: everybody has it, so no rule
        per address. Only for a proxy on the own network (a stranger on the internet cannot pretend to be one)."""
        if "x-forwarded-for" not in request.headers or (request.client and request.client.host != address):
            return True
        try:
            private = ipaddress.ip_address(address).is_private
        except ValueError:
            return True
        if private:
            GUARD.unknown_proxy = address
        return not private

    @staticmethod
    async def _refuse(send: Any, status: int, wait: int, detail: str) -> None:
        body = json.dumps({"detail": detail, **({"busy": True} if status == 503 else {})}).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store"),
                   (b"x-content-type-options", b"nosniff")]
        if wait:
            headers.append((b"retry-after", str(wait).encode()))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
