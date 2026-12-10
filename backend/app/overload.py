"""Keep one server process alive when reports, analytics and queries pile up.

What kills a web process under load is memory: a container that goes over its limit is killed at once (OOM), every
request on it fails and Kubernetes or Docker restarts it. The per-feature limits (RunGate for reports, the analytics
gate and DuckDB memory limit, row and time limits) each bound ONE kind of work; this module looks at the process as
a whole:

1. Container-aware sizing. Inside Docker or Kubernetes `os.cpu_count()` is the CPUs of the whole machine (32 on a big
   node), not the 1-2 the pod may use. effective_cpus() reads the cgroup CPU quota, and memory_limit_bytes() the cgroup
   memory limit, so the defaults (analytics queries at once, reports at once) fit the pod and not the node.
2. A memory budget. analytics queries at once x ANALYTICS_MEMORY_LIMIT + imports x the same + reports at once x
   REPORTING_REPORT_MEMORY_MB must fit in REPORTING_MEMORY_BUDGET_PERCENT (default 70) of the limit; analytics queries at
   once are lowered until it does (budget()).
3. Load shedding. When memory use passes REPORTING_SHED_MEMORY_PERCENT (default 85) of the limit, or more than
   REPORTING_MAX_HEAVY_REQUESTS heavy requests are already inside, a NEW heavy request (query, analytics, report,
   export, import, AI) is answered at once with 503 + Retry-After instead of being started. Pages, sign-in, the menu,
   health checks and sign-out still answer, so people see "busy, try again" rather than a dead server, and the running
   work finishes.
4. /ready says not ready above REPORTING_UNREADY_MEMORY_PERCENT (default 95): the load balancer sends new people to
   another instance until this one has recovered. /health (liveness) is not changed, so it is not restarted for it.
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

CGROUP = Path("/sys/fs/cgroup")
SAMPLE_SECONDS = 1.0
# work that reads a data source, runs DuckDB or Python, renders a file or asks the AI (POST), and file downloads (GET)
HEAVY_POST = re.compile(r"^/api/.+/(run|preview|query|query-batch|find|aggregate|refresh|import|export|join|datasets|chat|data|jobs"
                        r"|fields|schema|view|sources|trigger|render|import-design|read-fields|files|sheet|webapi|inspect"
                        r"|install|check|set)$|^/mcp$")
HEAVY_GET = re.compile(r"^/generate/|^/api/server/export$|/file$")
_UNITS = {"KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}
_lock = threading.Lock()
_sample: dict[str, Any] = {"at": 0.0, "value": None}
_inside = {"heavy": 0, "peak": 0, "shed": 0}


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.getenv(name, "").strip() or default)))
    except ValueError:
        return default


def to_bytes(text: str) -> int:
    match = re.fullmatch(r"(\d+)(KB|MB|GB|TB)", str(text).strip().upper().replace(" ", ""))
    return int(match.group(1)) * _UNITS[match.group(2)] if match else 0


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return ""


# ----------------------------------------------------------------- what the container allows
def effective_cpus() -> int:
    """CPUs this process may really use: the cgroup quota (Docker --cpus, Kubernetes limits.cpu), else the machine's."""
    machine = os.cpu_count() or 2
    quota = _read(CGROUP / "cpu.max").split()                      # cgroup v2: "200000 100000" or "max 100000"
    if len(quota) == 2 and quota[0].isdigit() and quota[1].isdigit() and int(quota[1]) > 0:
        return max(1, min(machine, -(-int(quota[0]) // int(quota[1]))))
    old_quota, old_period = _read(CGROUP / "cpu" / "cpu.cfs_quota_us"), _read(CGROUP / "cpu" / "cpu.cfs_period_us")
    if old_quota.lstrip("-").isdigit() and int(old_quota) > 0 and old_period.isdigit() and int(old_period) > 0:
        return max(1, min(machine, -(-int(old_quota) // int(old_period))))
    return machine


def memory_limit_bytes() -> int:
    """The container's memory limit (cgroup v2 or v1), else REPORTING_MEMORY_LIMIT_MB, else the machine's memory."""
    configured = _env_int("REPORTING_MEMORY_LIMIT_MB", 0, 0, 10_000_000)
    if configured:
        return configured * 1024 ** 2
    for path in (CGROUP / "memory.max", CGROUP / "memory" / "memory.limit_in_bytes"):
        raw = _read(path)
        if raw.isdigit() and 0 < int(raw) < 1 << 60:                # v1 says "no limit" with a huge number
            return int(raw)
    return _machine_memory()


def _machine_memory() -> int:
    if sys.platform == "win32":
        try:
            import ctypes  # noqa: PLC0415

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("pt", ctypes.c_ulonglong), ("pa", ctypes.c_ulonglong),
                            ("vt", ctypes.c_ulonglong), ("va", ctypes.c_ulonglong), ("ve", ctypes.c_ulonglong)]
            status = Status()
            status.length = ctypes.sizeof(Status)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return int(status.total)
        except Exception:  # noqa: BLE001
            return 8 * 1024 ** 3
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return 8 * 1024 ** 3


def memory_used_bytes() -> int:
    """Memory in use now: the whole container (cgroup) when there is one, else this process (resident set)."""
    for path in (CGROUP / "memory.current", CGROUP / "memory" / "memory.usage_in_bytes"):
        raw = _read(path)
        if raw.isdigit():
            used = int(raw)
            stat = _read(path.parent / ("memory.stat"))
            inactive = re.search(r"^(?:inactive_file|total_inactive_file) (\d+)$", stat, re.M)
            return max(0, used - (int(inactive.group(1)) if inactive else 0))   # page cache the kernel can drop
    return process_rss()


def process_rss() -> int:
    if sys.platform == "win32":
        try:
            import ctypes  # noqa: PLC0415
            from ctypes import wintypes  # noqa: PLC0415

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak_ws", ctypes.c_size_t),
                            ("ws", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t),
                            ("d", ctypes.c_size_t), ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t)]
            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            # 64-bit handles: without restype/argtypes ctypes passes the handle as a 32-bit int and the call fails
            # (found by tools/stress_test.py: memory read as 0, so nothing was ever shed on Windows)
            current = ctypes.windll.kernel32.GetCurrentProcess
            current.restype = ctypes.c_void_p
            info = ctypes.windll.psapi.GetProcessMemoryInfo
            info.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), wintypes.DWORD]
            info.restype = wintypes.BOOL
            if not info(current(), ctypes.byref(counters), counters.cb):
                return 0
            return int(counters.ws)
        except Exception:  # noqa: BLE001
            return 0
    statm = _read(Path("/proc/self/statm")).split()
    if len(statm) > 1 and statm[1].isdigit():
        return int(statm[1]) * os.sysconf("SC_PAGE_SIZE")
    try:
        import resource  # noqa: PLC0415
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
    except Exception:  # noqa: BLE001
        return 0


def memory() -> dict[str, Any]:
    """{used, limit, percent} - sampled at most once a second (cheap enough for every request)."""
    now = time.monotonic()
    with _lock:
        if _sample["value"] is not None and now - _sample["at"] < SAMPLE_SECONDS:
            return dict(_sample["value"])
    limit = memory_limit_bytes()
    used = memory_used_bytes()
    value = {"used": used, "limit": limit, "percent": round(100.0 * used / limit, 1) if limit else 0.0}
    with _lock:
        _sample.update(at=now, value=value)
    return dict(value)


# ----------------------------------------------------------------- the memory budget
def report_memory_bytes() -> int:
    """What one report being made may hold (rows in memory, the PDF/Excel file): REPORTING_REPORT_MEMORY_MB, default 64."""
    return _env_int("REPORTING_REPORT_MEMORY_MB", 64, 8, 65536) * 1024 ** 2


def budget_bytes() -> int:
    return memory_limit_bytes() * _env_int("REPORTING_MEMORY_BUDGET_PERCENT", 70, 10, 95) // 100


def analytics_queries_fitting(per_query: int, imports: int, reports: int) -> int:
    """How many analytics queries fit in the budget next to the imports and reports (at least 1)."""
    room = budget_bytes() - imports * per_query - reports * report_memory_bytes()
    return max(1, room // per_query) if per_query > 0 else 256


def budget() -> dict[str, Any]:
    """The memory plan of this instance (Admin → Capacity and the start-up log)."""
    from backend.app import limits  # noqa: PLC0415
    from backend.app.analytics import settings  # noqa: PLC0415
    per_query = to_bytes(settings.memory_limit())
    at_once, imports = settings.queries_at_once(), settings.refresh_workers()
    reports = int(limits.value("REPORT_MAX_CONCURRENT"))
    planned = (at_once + imports) * per_query + reports * report_memory_bytes()
    return {"limit": memory_limit_bytes(), "budget": budget_bytes(), "planned": planned, "fits": planned <= budget_bytes(),
            "cpus": effective_cpus(), "analyticsQueriesAtOnce": at_once, "analyticsImportsAtOnce": imports,
            "analyticsMemoryPerQuery": per_query, "reportsAtOnce": reports, "reportMemory": report_memory_bytes(),
            "shedPercent": shed_percent(), "unreadyPercent": unready_percent(), "maxHeavyRequests": max_heavy()}


# ----------------------------------------------------------------- load shedding
def shed_percent() -> int:
    return _env_int("REPORTING_SHED_MEMORY_PERCENT", 85, 50, 99)


def unready_percent() -> int:
    return _env_int("REPORTING_UNREADY_MEMORY_PERCENT", 95, 50, 100)


def max_heavy() -> int:
    """Heavy requests inside one process at once (default 64; each waits for its own gate, but holds memory)."""
    return _env_int("REPORTING_MAX_HEAVY_REQUESTS", 64, 1, 5000)


def is_heavy(path: str, method: str) -> bool:
    if method == "POST":
        return bool(HEAVY_POST.search(path))
    return method in ("GET", "HEAD") and bool(HEAVY_GET.search(path))


def admit(path: str, method: str) -> dict[str, Any] | None:
    """None: go ahead (call leave() afterwards). Else {status, detail, retryAfter} to answer at once."""
    if not is_heavy(path, method):
        return None
    if os.getenv("REPORTING_LOAD_SHEDDING", "true").strip().lower() in ("0", "false", "no", "off"):
        with _lock:
            _inside["heavy"] += 1
        return None
    state = memory()
    reason = ""
    if state["percent"] >= shed_percent():
        reason = f"the server is using {state['percent']:.0f}% of its memory"
    with _lock:
        if not reason and _inside["heavy"] >= max_heavy():
            reason = f"{_inside['heavy']} heavy requests are already running"
        if reason:
            _inside["shed"] += 1
        else:
            _inside["heavy"] += 1
            _inside["peak"] = max(_inside["peak"], _inside["heavy"])
    if reason:
        return {"status": 503, "retryAfter": 5,
                "detail": f"The server is busy ({reason}). Your work was not started; try again in a few seconds"}
    return None


def leave(path: str, method: str) -> None:
    if is_heavy(path, method):
        with _lock:
            _inside["heavy"] = max(0, _inside["heavy"] - 1)


def stats() -> dict[str, Any]:
    with _lock:
        inside = dict(_inside)
    state = memory()
    return {"heavyInside": inside["heavy"], "heavyPeak": inside["peak"], "shed": inside["shed"],
            "memoryUsed": state["used"], "memoryLimit": state["limit"], "memoryPercent": state["percent"]}


def ready() -> bool:
    return memory()["percent"] < unready_percent()
