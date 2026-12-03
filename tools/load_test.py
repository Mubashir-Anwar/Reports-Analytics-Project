"""Hit the report server with many report runs at the same time and show how it copes.

    python tools/load_test.py --key <API key> --report SALES --formats csv,xlsx,pdf --hits 20 --concurrency 10 \
        --param Branch=KHI [--later] [--base http://127.0.0.1:8000]

* without --later every request waits for its file (POST /api/v1/reports/{id}/run); with many at once some get
  429/503 "busy" when every place for reports is taken — that is the server protecting its memory;
* with --later each request is answered at once (header X-Deliver: later), the server makes the files in the
  background and queues them when it is busy; the script then collects every file from /api/deliveries/{id}/file.

* with --jobs each run is a background job (POST /api/v1/reports/{id}/jobs): it waits in the shared queue for a worker
  instance; the script polls GET /api/v1/jobs/{id} and downloads the file.

Several instances: give --base more than once (or comma-separated). Each request goes to the next instance in turn, and
the status and file of a run are asked from a *different* instance than the one that took it, so the test shows the
instances need no sticky sessions (shared tickets, queue and export folder).

At the end it prints, per format: how many succeeded, failed or were turned away, the fastest/median/slowest time,
and the total bytes. While it runs, open the Designer or the Report Server: the pages should stay quick.
The API key needs the right to run the report (Admin → API keys); its requests-per-minute limit applies.
"""
from __future__ import annotations

import argparse
import itertools
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx


class Clients:
    """One client per instance; next() gives them in turn (a load balancer without sticky sessions)."""

    def __init__(self, bases: list[str], key: str, timeout: float):
        self.items = [httpx.Client(base_url=base, headers={"X-API-Key": key}, timeout=timeout) for base in bases]
        self.turn = itertools.count()
        self.lock = threading.Lock()

    def next(self) -> httpx.Client:
        with self.lock:
            return self.items[next(self.turn) % len(self.items)]

    def close(self) -> None:
        for client in self.items:
            client.close()


def one_job(clients: Clients, args: argparse.Namespace, fmt: str) -> dict:
    started = time.monotonic()
    try:
        response = clients.next().post(f"/api/v1/reports/{args.report}/jobs", json={"format": fmt, "parameters": dict(args.param)})
        if response.status_code not in (200, 201, 202):
            return {"format": fmt, "status": response.status_code, "seconds": time.monotonic() - started, "bytes": 0, "error": response.text[:200]}
        job = response.json().get("job") or response.json()
        while True:
            job = clients.next().get(f"/api/v1/jobs/{job['id']}").json().get("job") or job
            if job.get("status") in ("success", "failed"):
                break
            if time.monotonic() - started > args.timeout:
                return {"format": fmt, "status": 0, "seconds": time.monotonic() - started, "bytes": 0, "error": "timed out waiting"}
            time.sleep(0.5)
        if job["status"] == "failed":
            return {"format": fmt, "status": 500, "seconds": time.monotonic() - started, "bytes": 0, "error": str(job.get("error"))[:200]}
        file = clients.next().get(f"/api/v1/jobs/{job['id']}/file")
        return {"format": fmt, "status": file.status_code, "seconds": time.monotonic() - started,
                "bytes": len(file.content) if file.status_code == 200 else 0, "error": "" if file.status_code == 200 else file.text[:200]}
    except httpx.HTTPError as exc:
        return {"format": fmt, "status": 0, "seconds": time.monotonic() - started, "bytes": 0, "error": str(exc)[:200]}


def one_run(clients: Clients, args: argparse.Namespace, fmt: str) -> dict:
    if args.jobs:
        return one_job(clients, args, fmt)
    body = {"format": fmt, "parameters": dict(args.param)}
    url = f"/api/v1/reports/{args.report}/run"
    started = time.monotonic()
    client = clients.next()
    try:
        if not args.later:
            response = client.post(url, json=body)
            return {"format": fmt, "status": response.status_code, "seconds": time.monotonic() - started,
                    "bytes": len(response.content) if response.status_code == 200 else 0,
                    "error": "" if response.status_code == 200 else response.text[:200]}
        response = client.post(url, json=body, headers={"X-Deliver": "later"})
        if response.status_code != 202:
            return {"format": fmt, "status": response.status_code, "seconds": time.monotonic() - started, "bytes": 0, "error": response.text[:200]}
        status_url = response.json()["delivery"]["statusUrl"]
        while True:
            delivery = clients.next().get(status_url).json()["delivery"]     # any instance answers
            if delivery["status"] in ("ready", "failed"):
                break
            time.sleep(0.5)
        if delivery["status"] == "failed":
            return {"format": fmt, "status": delivery["statusCode"] or 500, "seconds": time.monotonic() - started, "bytes": 0,
                    "error": delivery["error"][:200], "queued": delivery.get("waitedForPlace")}
        file = clients.next().get(delivery["fileUrl"])
        return {"format": fmt, "status": file.status_code, "seconds": time.monotonic() - started, "bytes": len(file.content),
                "error": "", "queued": delivery.get("waitedForPlace")}
    except httpx.HTTPError as exc:
        return {"format": fmt, "status": 0, "seconds": time.monotonic() - started, "bytes": 0, "error": str(exc)[:200]}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")      # a Windows console without UTF-8
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", action="append", default=[], help="an instance (repeatable or comma-separated; default http://127.0.0.1:8000)")
    parser.add_argument("--key", required=True, help="API key (Admin → API keys)")
    parser.add_argument("--report", required=True, help="report ID")
    parser.add_argument("--formats", default="csv,xlsx,pdf")
    parser.add_argument("--hits", type=int, default=10, help="runs per format")
    parser.add_argument("--concurrency", type=int, default=10, help="requests in flight at the same time")
    parser.add_argument("--param", action="append", default=[], type=lambda s: tuple(s.split("=", 1)), help="Name=value (repeatable)")
    parser.add_argument("--later", action="store_true", help="ask with X-Deliver: later and collect the files")
    parser.add_argument("--jobs", action="store_true", help="background jobs through the shared queue")
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args()
    bases = [b.strip() for item in (args.base or ["http://127.0.0.1:8000"]) for b in item.split(",") if b.strip()]
    formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()]
    jobs = [fmt for fmt in formats for _ in range(args.hits)]
    mode = "background jobs" if args.jobs else "deliver later" if args.later else "wait for the file"
    print(f"{len(jobs)} runs of {args.report} ({', '.join(formats)}), {args.concurrency} at a time, {mode} → {', '.join(bases)}")
    results: list[dict] = []
    started = time.monotonic()
    clients = Clients(bases, args.key, args.timeout)
    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        futures = [pool.submit(one_run, clients, args, fmt) for fmt in jobs]
        for done, future in enumerate(as_completed(futures), 1):
            result = future.result()
            results.append(result)
            mark = "ok " if result["status"] == 200 else f"{result['status']}"
            print(f"  [{done:>3}/{len(jobs)}] {result['format']:<4} {mark:<4} {result['seconds']:6.2f} s  {result['bytes']:>10,} B  {result['error']}")
    clients.close()
    total = time.monotonic() - started
    print(f"\nAll done in {total:.1f} s")
    for fmt in formats:
        mine = [r for r in results if r["format"] == fmt]
        good = [r for r in mine if r["status"] == 200]
        busy = [r for r in mine if r["status"] in (429, 503)]
        times = sorted(r["seconds"] for r in good)
        line = f"  {fmt.upper():<5} ok {len(good)}/{len(mine)}  busy {len(busy)}  failed {len(mine) - len(good) - len(busy)}"
        if times:
            line += f"  fastest {times[0]:.2f} s  median {statistics.median(times):.2f} s  slowest {times[-1]:.2f} s"
            line += f"  {sum(r['bytes'] for r in good):,} B"
        if args.later:
            line += f"  waited in queue {sum(1 for r in mine if r.get('queued'))}"
        print(line)
    return 0 if all(r["status"] == 200 for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
