"""Crash test: can reports, analytics and queries together take one server process down?

    python tools/stress_test.py [--users 30] [--seconds 60] [--memory-mb 1500] [--mongo-uri mongodb://127.0.0.1:27017]

It starts its OWN server (a new empty data folder, a random admin token and password it never prints, its own port),
seeds a MongoDB database `rs_stress` (orders + big documents), installs the Analytics demo dashboards and publishes a
report, then runs the same mixed load twice:

  1. "old"  - the protections of overload.py switched off (no load shedding, no size limit on Query answers);
  2. "new"  - as shipped: memory budget, load shedding at 85 % of --memory-mb, 16 MB per Query answer.

Each virtual user clicks at random: pages and the menu (/home, /api/server/me), Query (find of big documents,
an aggregation), an Analytics dashboard (every visual in one batch) and a report (CSV). The access token lives one
minute, so refresh-token rotation also runs under load (any 401 is counted).

--memory-mb plays the container's memory limit (Kubernetes limits.memory / Docker mem_limit). On Windows nothing kills
the process at that line, so the report says whether the peak memory WOULD have passed it (= OOM kill in a pod).
The result goes to --out (JSON) and a short table is printed.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from sanity_test import ProcessWatch  # noqa: E402


def server_pid(pid: int) -> int:
    """On Windows a virtual environment's python.exe starts the real interpreter as a child: watch that one."""
    if os.name != "nt":
        return pid
    found = subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"(Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid}' | Select-Object -First 1).ProcessId"],
                           capture_output=True, text=True, check=False).stdout.strip()
    return int(found) if found.isdigit() else pid


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def seed(uri: str, database: str) -> None:
    from pymongo import MongoClient  # noqa: PLC0415
    db = MongoClient(uri, serverSelectionTimeoutMS=3000)[database]
    if db.orders.estimated_document_count() >= 20000 and db.blobs.estimated_document_count() >= 300:
        return
    db.orders.drop()
    db.blobs.drop()
    rng = random.Random(7)
    branches = ["KHI", "LHE", "ISB", "PEW", "QTA"]
    db.orders.insert_many([{"Order": i, "Branch": rng.choice(branches), "Amount": round(rng.uniform(10, 5000), 2),
                            "Customer": f"Customer {rng.randint(1, 900)}", "Items": rng.randint(1, 9)} for i in range(20000)])
    filler = "x" * 100_000                                         # 100 KB per document: 500 of them = 50 MB per answer
    db.blobs.insert_many([{"n": i, "note": filler, "Branch": branches[i % 5]} for i in range(300)])


def prepare(folder: Path, uri: str, database: str, admin_token: str) -> None:
    (folder / "connections.json").write_text(json.dumps({"connections": [
        {"id": "default", "name": "Stress", "storage": "file", "database": database}]}), encoding="utf-8")
    (folder / "private_secrets.json").write_text(json.dumps({"admin_token": admin_token, "mongo_connections": {
        "default": {"uri": f"{uri.rstrip('/')}/{database}", "database": database}}}), encoding="utf-8")


def make_admin(env: dict[str, str], password: str) -> None:
    """The setup admin, made in a child process with the server's environment (the password goes through stdin)."""
    code = ("import sys; from backend.app.setup import make_setup_admin; "
            "make_setup_admin('stress_admin', sys.stdin.read().strip(), 24, force=True)")
    subprocess.run([sys.executable, "-c", code], input=password, text=True, env=env, cwd=ROOT, check=True,
                   capture_output=True)


def server_env(folder: Path, admin_token: str, memory_mb: int, protected: bool) -> dict[str, str]:
    env = dict(os.environ)
    env.update({"REPORTING_SKIP_ENV_FILE": "1", "REPORTING_STORAGE": "files", "REPORTING_DATA_DIR": str(folder),
                "REPORTING_ADMIN_TOKEN": admin_token, "REPORTING_SINGLE_SESSION": "false", "REPORTING_ACCESS_MINUTES": "1",
                "REPORTING_MEMORY_LIMIT_MB": str(memory_mb), "REPORTING_LOGIN_MAX_FAILURES": "100",
                "REPORTING_LOAD_SHEDDING": "true" if protected else "false",
                "REPORTING_TRAFFIC_GUARD": "off",
                "REPORTING_QUERY_MAX_MB": "16" if protected else "1024", "PYTHONUNBUFFERED": "1"})
    return env


async def wait_ready(base: str, seconds: float = 60) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=5) as probe:
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            try:
                if (await probe.get("/ready")).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
    raise RuntimeError("The test server did not start")


class Stats:
    def __init__(self) -> None:
        self.calls: dict[str, list[tuple[int, float]]] = {}

    def add(self, op: str, status: int, seconds: float) -> None:
        self.calls.setdefault(op, []).append((status, seconds))

    def summary(self) -> dict:
        out = {}
        for op, items in sorted(self.calls.items()):
            times = sorted(s for _, s in items)
            codes: dict[str, int] = {}
            for status, _ in items:
                codes[str(status)] = codes.get(str(status), 0) + 1
            out[op] = {"calls": len(items), "codes": codes, "p50ms": round(statistics.median(times) * 1000),
                       "p95ms": round(times[int(len(times) * 0.95) - 1 if len(times) > 1 else 0] * 1000),
                       "maxms": round(times[-1] * 1000)}
        return out


async def setup_content(base: str, admin_token: str, password: str, users: int) -> dict:
    async with httpx.AsyncClient(base_url=base, timeout=300) as web:
        signed = await web.post("/api/server/login", json={"username": "stress_admin", "password": password})
        signed.raise_for_status()
        await web.post("/api/analytics/samples/install", json={})
        boards = (await web.get("/api/analytics/dashboards")).json()["dashboards"]
        board = (await web.get(f"/api/analytics/dashboards/{boards[0]['id']}")).json()
        tiles = [tile for tile in board.get("dashboard", board).get("tiles", []) if tile.get("dataset")][:12]
        draft = {"id": "STRESS", "title": "Stress orders", "collection": "orders", "connectionId": "default", "parameters": [],
                 "queryLanguage": "aggregation-json", "querySource": '[{"$limit": 5000}, {"$project": {"Order": 1, "Branch": 1, "Amount": 1}}]',
                 "columns": ["Order", "Branch", "Amount"], "formats": ["csv", "pdf"], "folder": "General"}
        head = {"X-Admin-Token": admin_token}
        (await web.put("/api/admin/workspace/STRESS?create=true", headers=head, json=draft)).raise_for_status()
        (await web.post("/api/admin/workspace/STRESS/publish", headers=head, json={})).raise_for_status()
        for n in range(users):                                     # one account per virtual user: 40 different people
            made = await web.post("/api/admin/users", headers=head, json={
                "username": f"stress_user_{n}", "email": f"stress_user_{n}@example.com", "password": password,
                "superAdmin": True, "rights": []})
            if made.status_code not in (200, 201, 409):
                made.raise_for_status()
        return {"tiles": tiles}


async def user(n: int, web: httpx.AsyncClient, content: dict, stats: Stats, until: float) -> None:
    rng = random.Random(n)
    actions = [("page", 4), ("query-find-big", 3), ("query-aggregate", 2), ("analytics-dashboard", 3), ("report-csv", 2)]
    names, weights = zip(*actions)
    while time.monotonic() < until:
        op = rng.choices(names, weights)[0]
        started = time.monotonic()
        try:
            if op == "page":
                status = max((await web.get("/home")).status_code, (await web.get("/api/server/me")).status_code)
            elif op == "query-find-big":
                status = (await web.post("/api/query/mongo/find", json={"connectionId": "default", "collection": "blobs",
                                                                         "limit": 500, "count": False})).status_code
            elif op == "query-aggregate":
                status = (await web.post("/api/query/mongo/aggregate", json={"connectionId": "default", "collection": "orders",
                          "stages": ['{ $group: { _id: "$Branch", total: { $sum: "$Amount" } } }'], "limit": 50})).status_code
            elif op == "analytics-dashboard":
                status = (await web.post("/api/analytics/query-batch", json={"queries": content["tiles"]})).status_code
            else:
                status = (await web.post("/api/server/reports/STRESS/run", json={"format": "csv", "parameters": {}})).status_code
        except httpx.HTTPError as exc:
            status = 599 if not isinstance(exc, httpx.TimeoutException) else 598
        stats.add(op, status, time.monotonic() - started)
        await asyncio.sleep(rng.uniform(0.05, 0.4))


async def phase(name: str, protected: bool, args: argparse.Namespace, folder: Path, admin_token: str, password: str) -> dict:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = server_env(folder, admin_token, args.memory_mb, protected)
    log = (folder / f"server-{name}.log").open("w", encoding="utf-8")
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                               cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        await wait_ready(base)
        content = await setup_content(base, admin_token, password, args.users) if name == "old" else args._content
        args._content = content
        stop = asyncio.Event()
        watch = ProcessWatch(server_pid(process.pid))
        watcher = asyncio.create_task(watch.run(stop))
        stats = Stats()
        limits = httpx.Limits(max_connections=4, max_keepalive_connections=4)
        people = [httpx.AsyncClient(base_url=base, timeout=120, limits=limits) for _ in range(args.users)]
        try:
            for n, web in enumerate(people):                       # each person signs in on their own
                (await web.post("/api/server/login", json={"username": f"stress_user_{n}", "password": password})).raise_for_status()
            until = time.monotonic() + args.seconds
            await asyncio.gather(*(user(i, web, content, stats, until) for i, web in enumerate(people)))
            alive = (await people[0].get("/ready")).status_code
        finally:
            for web in people:
                await web.aclose()
        stop.set()
        await watcher
        peak = max((s["mb"] for s in watch.samples), default=0.0)
        summary = stats.summary()
        all_calls = [c for items in stats.calls.values() for c in items]
        return {"phase": name, "protected": protected, "users": args.users, "seconds": args.seconds,
                "memoryLimitMb": args.memory_mb, "peakMb": peak, "wouldBeKilled": peak > args.memory_mb,
                "aliveAtEnd": alive == 200 and process.poll() is None,
                "errors5xx": sum(1 for s, _ in all_calls if s >= 500 and s != 503),
                "busy503": sum(1 for s, _ in all_calls if s == 503), "unauthorized401": sum(1 for s, _ in all_calls if s == 401),
                "ok": sum(1 for s, _ in all_calls if s < 400), "calls": len(all_calls), "ops": summary,
                "memory": [s["mb"] for s in watch.samples]}
    finally:
        process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()


def show(result: dict) -> None:
    print(f"\n== {result['phase']} ({'protections on' if result['protected'] else 'protections off'}) - "
          f"{result['users']} users, {result['seconds']} s")
    print(f"   peak memory {result['peakMb']:.0f} MB of a {result['memoryLimitMb']} MB limit -> "
          f"{'WOULD BE KILLED (OOM)' if result['wouldBeKilled'] else 'fits'}; alive at the end: {result['aliveAtEnd']}")
    print(f"   {result['calls']} calls: {result['ok']} ok, {result['busy503']} busy (503), {result['errors5xx']} errors, "
          f"{result['unauthorized401']} signed out (401)")
    for op, item in result["ops"].items():
        print(f"   {op:22} {item['calls']:5} calls  p50 {item['p50ms']:6} ms  p95 {item['p95ms']:6} ms  {item['codes']}")


async def main_async(args: argparse.Namespace) -> int:
    seed(args.mongo_uri, "rs_stress")
    folder = Path(tempfile.mkdtemp(prefix="rs-stress-"))
    admin_token, password = secrets.token_urlsafe(32), secrets.token_urlsafe(18) + "-Aa1"
    prepare(folder, args.mongo_uri, "rs_stress", admin_token)
    make_admin(server_env(folder, admin_token, args.memory_mb, True), password)
    results = []
    for name, protected in (("old", False), ("new", True)):
        result = await phase(name, protected, args, folder, admin_token, password)
        show(result)
        results.append(result)
    Path(args.out).write_text(json.dumps({"results": results, "dataFolder": str(folder)}, indent=2), encoding="utf-8")
    print(f"\nSaved {args.out}; server logs in {folder}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--users", type=int, default=30)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--memory-mb", type=int, default=1500, help="the container memory limit to play")
    parser.add_argument("--mongo-uri", default="mongodb://127.0.0.1:27017")
    parser.add_argument("--out", default="stress_result.json")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
