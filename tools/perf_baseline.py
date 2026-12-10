"""Performance baselines: big exports and concurrent report runs, measured and checked against targets.

    python tools/perf_baseline.py                      # profile "quick" (about 3 minutes), as in Release checks
    python tools/perf_baseline.py --profile full       # 1 000 000 records, up to 64 callers at once (about 10 minutes)
    python tools/perf_baseline.py --no-fail            # measure and report only

It starts its OWN throwaway service (a new temporary data folder, a random admin token, the project's .env is not
read) on a free port, gives it a SQLite data source with generated sales records, publishes the reports below and
then measures through the public API, as a website would:

* exports   — background jobs (POST /api/v1/reports/{id}/jobs) of CSV and Excel files with many records: seconds
              until the file is ready, records a second, file size and how much the server's memory grew;
* runs      — reports made while the caller waits (POST /api/v1/reports/{id}/run): CSV and Excel with 10 000 records
              and a designed PDF; the median of three;
* at once   — N callers (each with its own API key) run a 1 000-record CSV over and over for some seconds, stage by
              stage: runs a second, p50 / p95 / p99, "busy" answers (429 / 503: the server protecting itself), errors,
              and how quick a light request (the report list) stays meanwhile.

The numbers go to <out>/perf-<profile>.json and .md, next to the targets of tools/perf_targets.json; a missed
target is FAIL and the exit code is 1. The data source is a local file, so the numbers show the service's own work
(query reading, rendering, files, queueing), not a remote database's speed: compare runs on the same kind of machine.
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import platform
import random
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
TARGETS = Path(__file__).resolve().parent / "perf_targets.json"
PROFILES: dict[str, dict[str, Any]] = {
    "quick": {"rows": 200_000, "exports": [("csv", 200_000), ("xlsx", 50_000)], "stages": [1, 4, 8, 16], "seconds": 12},
    "full": {"rows": 1_000_000, "exports": [("csv", 1_000_000), ("xlsx", 200_000), ("csv", 200_000)], "stages": [1, 8, 16, 32, 64],
             "seconds": 30},
}
COLUMNS = ["id", "day", "branch", "customer", "product", "qty", "amount", "note"]
BRANCHES = ["LHR", "KHI", "ISB", "MUX", "PEW", "QTA", "FSD", "SKT"]
PRODUCTS = ["Savings", "Current", "Term deposit", "Car loan", "Home loan", "Card", "Remittance", "Insurance"]
DESIGN = {"bands": {
    "columnHeader": {"height": 20, "elements": [
        {"type": "staticText", "x": 0, "y": 0, "width": 60, "height": 16, "text": "No"},
        {"type": "staticText", "x": 65, "y": 0, "width": 80, "height": 16, "text": "Day"},
        {"type": "staticText", "x": 150, "y": 0, "width": 50, "height": 16, "text": "Branch"},
        {"type": "staticText", "x": 205, "y": 0, "width": 160, "height": 16, "text": "Customer"},
        {"type": "staticText", "x": 370, "y": 0, "width": 90, "height": 16, "text": "Amount"}]},
    "detail": {"height": 16, "elements": [
        {"type": "textField", "x": 0, "y": 0, "width": 60, "height": 14, "expression": "$F{id}"},
        {"type": "textField", "x": 65, "y": 0, "width": 80, "height": 14, "expression": "$F{day}"},
        {"type": "textField", "x": 150, "y": 0, "width": 50, "height": 14, "expression": "$F{branch}"},
        {"type": "textField", "x": 205, "y": 0, "width": 160, "height": 14, "expression": "$F{customer}"},
        {"type": "textField", "x": 370, "y": 0, "width": 90, "height": 14, "expression": "$F{amount}", "pattern": "#,##0.00"}]}}}


def log(text: str) -> None:
    print(text, flush=True)


# ------------------------------------------------------------------------------------------------ data and service
def make_database(path: Path, rows: int) -> None:
    """A SQLite file with `rows` sales records (the same every time: fixed seed)."""
    rng = random.Random(7)
    start = date(2023, 1, 1)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE sales (id INTEGER PRIMARY KEY, day TEXT, branch TEXT, customer TEXT, product TEXT, qty INTEGER, amount REAL, note TEXT)")
    batch = []
    for n in range(1, rows + 1):
        batch.append((n, (start + timedelta(days=n % 1000)).isoformat(), BRANCHES[n % 8], f"Customer {rng.randint(1, 50_000):05d}",
                      PRODUCTS[rng.randint(0, 7)], rng.randint(1, 40), round(rng.uniform(100, 250_000), 2),
                      "" if n % 5 else f"Checked by branch {BRANCHES[(n // 5) % 8]}"))
        if len(batch) == 50_000:
            con.executemany("INSERT INTO sales VALUES (?, ?, ?, ?, ?, ?, ?, ?)", batch)
            batch.clear()
    con.executemany("INSERT INTO sales VALUES (?, ?, ?, ?, ?, ?, ?, ?)", batch)
    con.commit()
    con.execute("VACUUM")
    con.close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Service:
    """The service in its own process, with a throwaway data folder; removed again by stop()."""

    def __init__(self, workdir: Path, python: str, extra_env: dict[str, str] | None = None, workers: int = 1) -> None:
        storage = (extra_env or {}).get("REPORTING_STORAGE", "files")
        if workers > 1 and (storage == "files" or (extra_env or {}).get("REPORTING_STORAGE_URL", "").startswith("sqlite")):
            # files and SQLite have one writer: several processes need a database server (DEPLOYMENT.md)
            raise SystemExit("--workers above 1 needs a database for the service's own data: --env REPORTING_STORAGE=sql "
                             "--env REPORTING_STORAGE_URL=postgresql://… (a TEST database), or REPORTING_STORAGE=mongodb")
        self.data = workdir / "data"
        self.data.mkdir()
        self.token = "perf-" + secrets.token_hex(24)
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("REPORTING_", "REPORT_", "SMTP_"))}
        env.update({"REPORTING_SKIP_ENV_FILE": "1", "REPORTING_DATA_DIR": str(self.data), "REPORTING_ADMIN_TOKEN": self.token,
                    "REPORTING_LOG_TO_FILE": "false", "REPORTING_MAX_BODY_MB": "400", "REPORTING_UPGRADE_BACKUP": "off",
                    "REPORTING_TRAFFIC_GUARD": "off", "REPORTING_API_BURST_PER_SECOND": "0",
                    "PYTHONUNBUFFERED": "1", **(extra_env or {})})
        self.storage = env.get("REPORTING_STORAGE", "files")
        url = env.get("REPORTING_STORAGE_URL", "")
        if url:
            self.storage += " (" + re.sub(r"//[^@/]*@", "//", url).split("?")[0].rsplit("/", 1)[0] + ")"   # no password
        self.workers = workers
        self.logfile = (workdir / "service.log").open("w", encoding="utf-8")
        self.proc = subprocess.Popen([python, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", str(self.port),
                                      "--log-level", "warning", *(["--workers", str(workers)] if workers > 1 else [])], cwd=ROOT, env=env, stdout=self.logfile, stderr=subprocess.STDOUT,
                                     start_new_session=os.name != "nt")    # its own process group: stop() ends the workers too
        self.admin = httpx.Client(base_url=self.base, headers={"X-Admin-Token": self.token}, timeout=600)
        for _ in range(600):
            if self.proc.poll() is not None:
                raise SystemExit(f"The service stopped at start-up; see {workdir / 'service.log'}")
            try:
                if self.admin.get("/health").status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        raise SystemExit("The service did not start within a minute")

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.admin.request(method, path, **kwargs)
        if response.status_code >= 300:
            raise SystemExit(f"{method} {path} -> {response.status_code}: {response.text[:300]}")
        return response.json() if "json" in response.headers.get("content-type", "") else response.content

    def memory(self) -> int:
        """The service's memory now (bytes), from its own /metrics."""
        text = self.admin.get("/metrics").text
        found = re.search(r"^reporting_process_memory_bytes (\d+)", text, re.M)
        return int(found.group(1)) if found else 0

    def info(self) -> dict[str, Any]:
        text = self.admin.get("/metrics").text
        places = dict(re.findall(r'^reporting_report_places\{state="(\w+)"\} (\d+)', text, re.M))
        version = re.search(r'^reporting_info\{version="([^"]+)"\}', text, re.M)
        return {"version": version.group(1) if version else "?", "reportPlaces": int(places.get("limit", 0)), "storage": self.storage,
                "workers": self.workers}

    def stop(self) -> None:
        """Stops the service and its worker processes (with --workers, stopping only the first one leaves them running)."""
        self.admin.close()
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True, check=False)
        else:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            if os.name != "nt":
                os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.kill()
        self.logfile.close()


class MemoryWatch:
    """Polls the service's memory while something runs; .peak is the highest value seen."""

    def __init__(self, service: Service) -> None:
        self.service, self.peak, self.stop_flag = service, service.memory(), threading.Event()
        self.start_value = self.peak
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self) -> None:
        while not self.stop_flag.wait(0.2):
            try:
                self.peak = max(self.peak, self.service.memory())
            except httpx.HTTPError:
                pass

    def done(self) -> float:
        self.stop_flag.set()
        self.thread.join(2)
        return round((self.peak - self.start_value) / 1_048_576, 1)


def setup(service: Service, database: Path, profile: dict[str, Any]) -> list[str]:
    """The data source, the reports and one API key per caller; returns the API keys."""
    service.call("POST", "/api/data-sources/perf/files", json={"kind": "sqlite", "name": "perf.sqlite",
                                                                "file": base64.b64encode(database.read_bytes()).decode()})
    service.call("POST", "/api/data-sources", json={"id": "perf", "name": "Performance data", "type": "sqlite", "uri": "sqlite://local/perf"})
    select = "SELECT id, day, branch, customer, product, qty, amount, note FROM sales WHERE id <= {n} ORDER BY id"
    reports = {f"EXP{n}": n for _fmt, n in profile["exports"]} | {"RUN10K": 10_000, "AT_ONCE": 1_000}
    for report_id, n in reports.items():
        publish(service, {"id": report_id, "title": f"{n:,} records", "querySource": select.format(n=n)})
    publish(service, {"id": "PDF2K", "title": "Designed PDF, 2,000 records", "querySource": select.format(n=2_000), "design": DESIGN,
                      "formats": ["pdf"]})
    keys = []
    for n in range(max(profile["stages"]) + 1):
        made = service.call("POST", "/api/admin/api-keys", json={"name": f"perf caller {n}", "folders": ["Perf"]})
        service.call("PUT", f"/api/admin/api-keys/{made['key']['id']}", json={"ratePerMinute": 100_000})
        keys.append(made["secret"])
    return keys


def publish(service: Service, extra: dict[str, Any]) -> None:
    report = {"connectionId": "perf", "queryLanguage": "sql", "columns": COLUMNS, "parameters": [], "formats": ["csv", "xlsx", "pdf"],
              "folder": "Perf", "collection": "", **extra}
    service.call("PUT", f"/api/admin/workspace/{report['id']}?create=true", json=report)
    service.call("POST", f"/api/admin/workspace/{report['id']}/publish", json={})


# ------------------------------------------------------------------------------------------------ measurements
def exports(service: Service, key: str, profile: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    with httpx.Client(base_url=service.base, headers={"X-API-Key": key}, timeout=1800) as http:
        for fmt, rows in profile["exports"]:
            log(f"  export {rows:,} records as {fmt.upper()} ...")
            watch = MemoryWatch(service)
            started = time.monotonic()
            job = http.post(f"/api/v1/reports/EXP{rows}/jobs", json={"format": fmt}).json()["job"]
            while job["status"] in ("queued", "running"):
                time.sleep(0.25)
                job = http.get(f"/api/v1/jobs/{job['id']}").json()["job"]
            ready = time.monotonic() - started
            if job["status"] != "success":
                watch.done()
                out.append({"name": f"{fmt}:{rows}", "format": fmt, "rows": rows, "error": job.get("error", job["status"])})
                continue
            clock = time.monotonic()
            size, first = 0, b""
            with http.stream("GET", f"/api/v1/jobs/{job['id']}/file") as response:
                for chunk in response.iter_bytes():
                    first = first or chunk[:200]
                    size += len(chunk)
            if response.status_code != 200:
                watch.done()
                out.append({"name": f"{fmt}:{rows}", "format": fmt, "rows": rows,
                            "error": f"download {response.status_code}: {first.decode(errors='replace')[:150]}"})
                continue
            out.append({"name": f"{fmt}:{rows}", "format": fmt, "rows": rows, "seconds": round(ready, 2),
                        "rowsPerSecond": round(rows / ready), "downloadSeconds": round(time.monotonic() - clock, 2),
                        "megabytes": round(size / 1_048_576, 1), "memoryGrowthMb": watch.done()})
    return out


def runs(service: Service, key: str) -> list[dict[str, Any]]:
    out = []
    with httpx.Client(base_url=service.base, headers={"X-API-Key": key}, timeout=600) as http:
        for report_id, fmt, rows in (("RUN10K", "csv", 10_000), ("RUN10K", "xlsx", 10_000), ("PDF2K", "pdf", 2_000)):
            log(f"  run {rows:,} records as {fmt.upper()} (waiting for it) ...")
            times, size, status = [], 0, 200
            watch = MemoryWatch(service)
            for _ in range(3):
                clock = time.monotonic()
                response = http.post(f"/api/v1/reports/{report_id}/run", json={"format": fmt})
                times.append(time.monotonic() - clock)
                status, size = response.status_code, len(response.content)
                if status != 200:
                    break
            out.append({"name": f"{fmt}:{rows}", "format": fmt, "rows": rows, "status": status, "medianSeconds": round(statistics.median(times), 2),
                        "kilobytes": round(size / 1024), "memoryGrowthMb": watch.done()})
    return out


def percentile(values: list[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)                                    # nearest rank
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def at_once(service: Service, keys: list[str], profile: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for callers in profile["stages"]:
        log(f"  {callers} caller(s) at once for {profile['seconds']} s ...")
        stop = time.monotonic() + profile["seconds"]
        lock = threading.Lock()
        times: list[float] = []
        counts = {"ok": 0, "busy": 0, "errors": 0}
        errors: list[str] = []
        light: list[float] = []

        def caller(key: str) -> None:
            with httpx.Client(base_url=service.base, headers={"X-API-Key": key}, timeout=120) as http:
                while time.monotonic() < stop:
                    clock = time.monotonic()
                    try:
                        response = http.post("/api/v1/reports/AT_ONCE/run", json={"format": "csv"})
                        kind = "ok" if response.status_code == 200 else "busy" if response.status_code in (429, 503) else "errors"
                        detail = "" if kind != "errors" else f"{response.status_code} {response.text[:120]}"
                    except Exception as exc:  # noqa: BLE001 - every failure is counted, the caller goes on
                        kind, detail = "errors", type(exc).__name__
                    with lock:
                        counts[kind] += 1
                        if kind == "ok":
                            times.append(time.monotonic() - clock)
                        elif detail and len(errors) < 5:
                            errors.append(detail)
                    if kind == "busy":
                        time.sleep(0.5)

        def light_requests() -> None:            # someone opening a page meanwhile
            with httpx.Client(base_url=service.base, headers={"X-API-Key": keys[-1]}, timeout=60) as http:
                while time.monotonic() < stop:
                    clock = time.monotonic()
                    try:
                        http.get("/api/v1/reports")
                    except Exception:  # noqa: BLE001 - a light request that fails counts as slow as the stage
                        pass
                    light.append(time.monotonic() - clock)
                    time.sleep(0.25)

        watch = MemoryWatch(service)
        threads = [threading.Thread(target=caller, args=(keys[n],)) for n in range(callers)] + [threading.Thread(target=light_requests)]
        clock = time.monotonic()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        took = time.monotonic() - clock
        total = sum(counts.values())
        out.append({"callers": callers, "runs": counts["ok"], "runsPerSecond": round(counts["ok"] / took, 1),
                    "p50": round(percentile(times, 0.5) or 0, 3), "p95": round(percentile(times, 0.95) or 0, 3),
                    "p99": round(percentile(times, 0.99) or 0, 3), "busy": counts["busy"], "errors": counts["errors"],
                    "errorPercent": round(100 * counts["errors"] / total, 2) if total else 0.0, "errorSamples": errors,
                    "lightP95": round(percentile(light, 0.95) or 0, 3), "memoryGrowthMb": watch.done()})
    return out


# ------------------------------------------------------------------------------------------------ targets and report
def check(results: dict[str, Any], targets: dict[str, Any]) -> list[dict[str, Any]]:
    """Each target as a row: what was measured, the limit, PASS / FAIL (a missing measurement is FAIL)."""
    rows: list[dict[str, Any]] = []

    def add(what: str, value: Any, limit: float, kind: str = "max") -> None:
        ok = value is not None and (value <= limit if kind == "max" else value >= limit)
        rows.append({"check": what, "value": value, "target": f"{'≤' if kind == 'max' else '≥'} {limit}", "result": "PASS" if ok else "FAIL"})

    by_name = {item["name"]: item for item in results["exports"]}
    for name, limit in targets.get("exportSeconds", {}).items():
        add(f"export {name}: seconds until ready", by_name.get(name, {}).get("seconds"), limit)
    for name, limit in targets.get("exportMemoryGrowthMb", {}).items():
        add(f"export {name}: memory growth MB", by_name.get(name, {}).get("memoryGrowthMb"), limit)
    by_run = {item["name"]: item for item in results["runs"]}
    for name, limit in targets.get("runMedianSeconds", {}).items():
        item = by_run.get(name, {})
        add(f"run {name}: median seconds", item.get("medianSeconds") if item.get("status") == 200 else None, limit)
    stages = {str(item["callers"]): item for item in results["atOnce"]}
    for callers, limit in targets.get("atOnceP95Seconds", {}).items():
        add(f"{callers} at once: p95 seconds", stages.get(callers, {}).get("p95"), limit)
    for callers, limit in targets.get("atOnceMinRunsPerSecond", {}).items():
        add(f"{callers} at once: runs a second", stages.get(callers, {}).get("runsPerSecond"), limit, "min")
    for stage in results["atOnce"]:
        add(f"{stage['callers']} at once: errors %", stage["errorPercent"], targets.get("atOnceMaxErrorPercent", 0))
        add(f"{stage['callers']} at once: light request p95 seconds", stage["lightP95"], targets.get("lightP95Seconds", 1.0))
    return rows


def markdown(results: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    m = results["machine"]
    lines = [f"# Performance baseline — {results['profile']}", "",
             f"{results['at']} · service {results['service']['version']} · {results['service']['workers']} process(es), "
             f"{results['service']['reportPlaces']} report places each · storage {results['service']['storage']} · "
             f"{m['cpus']} CPUs · {m['system']} · Python {m['python']} · {results['dataRows']:,} records in SQLite", "",
             "## Exports (background job)", "", "| Export | Seconds | Records/s | File MB | Download s | Memory growth MB |", "|---|---|---|---|---|---|"]
    for e in results["exports"]:
        lines.append(f"| {e['name']} | {e.get('seconds', 'error: ' + str(e.get('error')))} | {e.get('rowsPerSecond', '')} | {e.get('megabytes', '')} | "
                     f"{e.get('downloadSeconds', '')} | {e.get('memoryGrowthMb', '')} |")
    lines += ["", "## Runs while the caller waits (median of 3)", "", "| Run | Status | Seconds | KB | Memory growth MB |", "|---|---|---|---|---|"]
    lines += [f"| {r['name']} | {r['status']} | {r['medianSeconds']} | {r['kilobytes']} | {r['memoryGrowthMb']} |" for r in results["runs"]]
    lines += ["", "## Callers at once (1,000-record CSV)", "",
              "| Callers | Runs | Runs/s | p50 s | p95 s | p99 s | Busy (429/503) | Errors | Light request p95 s | Memory growth MB |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    lines += [f"| {s['callers']} | {s['runs']} | {s['runsPerSecond']} | {s['p50']} | {s['p95']} | {s['p99']} | {s['busy']} | {s['errors']} | "
              f"{s['lightP95']} | {s['memoryGrowthMb']} |" for s in results["atOnce"]]
    failed = [r for r in rows if r["result"] == "FAIL"]
    lines += ["", f"## Targets ({len(rows) - len(failed)} of {len(rows)} met)", "", "| Check | Measured | Target | Result |", "|---|---|---|---|"]
    lines += [f"| {r['check']} | {r['value']} | {r['target']} | {r['result']} |" for r in rows]
    return "\n".join(lines) + "\n"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # the Windows console
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--profile", choices=sorted(PROFILES), default="quick")
    parser.add_argument("--out", default=str(ROOT / "perf-results"), help="folder for perf-<profile>.json and .md")
    parser.add_argument("--targets", default=str(TARGETS))
    parser.add_argument("--python", default=sys.executable, help="the Python that runs the service")
    parser.add_argument("--no-fail", action="store_true", help="exit 0 even when a target is missed")
    parser.add_argument("--keep", action="store_true", help="keep the temporary folder (data, service.log)")
    parser.add_argument("--stages", help="callers at once, e.g. 1,8,32 (instead of the profile's)")
    parser.add_argument("--seconds", type=int, help="seconds per stage (instead of the profile's)")
    parser.add_argument("--env", action="append", default=[], metavar="NAME=VALUE",
                        help="a setting for the service, e.g. REPORT_MAX_CONCURRENT=4 (repeatable)")
    parser.add_argument("--workers", type=int, default=1, help="service processes (uvicorn --workers)")
    parser.add_argument("--only", choices=["exports", "runs", "at-once"], help="measure only this part")
    args = parser.parse_args()
    profile = dict(PROFILES[args.profile])
    if args.stages:
        profile["stages"] = [int(n) for n in args.stages.split(",")]
    if args.seconds:
        profile["seconds"] = args.seconds
    targets = json.loads(Path(args.targets).read_text(encoding="utf-8")).get(args.profile, {})
    workdir = Path(tempfile.mkdtemp(prefix="rs-perf-"))
    service = None
    try:
        log(f"Making {profile['rows']:,} records ...")
        database = workdir / "perf.sqlite"
        make_database(database, profile["rows"])
        log("Starting a throwaway service ...")
        service = Service(workdir, args.python, dict(item.split("=", 1) for item in args.env), args.workers)
        keys = setup(service, database, profile)
        wanted = (lambda part: args.only in (None, part))
        log("Exports:")
        export_results = exports(service, keys[0], profile) if wanted("exports") else []
        log("Runs:")
        run_results = runs(service, keys[0]) if wanted("runs") else []
        log("At once:")
        stage_results = at_once(service, keys, profile) if wanted("at-once") else []
        results = {"profile": args.profile, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "dataRows": profile["rows"],
                   "service": service.info(), "machine": {"cpus": os.cpu_count(), "system": f"{platform.system()} {platform.release()}",
                                                          "python": platform.python_version()},
                   "exports": export_results, "runs": run_results, "atOnce": stage_results}
    finally:
        if service:
            service.stop()
        if not args.keep:
            shutil.rmtree(workdir, ignore_errors=True)
        else:
            log(f"Kept {workdir}")
    rows = check(results, targets)
    results["targets"] = rows
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"perf-{args.profile}.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    report = markdown(results, rows)
    (out / f"perf-{args.profile}.md").write_text(report, encoding="utf-8")
    log("\n" + report)
    failed = [r for r in rows if r["result"] == "FAIL"]
    log(f"{len(rows) - len(failed)} of {len(rows)} targets met; results in {out}")
    return 1 if failed and not args.no_fail else 0


if __name__ == "__main__":
    sys.exit(main())
