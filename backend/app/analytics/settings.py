"""Analytics settings (environment variables, read when used so a restart is not needed in tests).

    REPORTING_ANALYTICS_DIR            where the Parquet files are kept (default <data directory>/analytics)
    ANALYTICS_IMPORT_MAX_ROWS          most records one dataset may import (default 5,000,000)
    ANALYTICS_IMPORT_MAX_TIME_MS       query time limit of one import (default 30 minutes)
    ANALYTICS_QUERY_MAX_ROWS           most result rows one visual may get back (default 5,000)
    ANALYTICS_QUERY_TIMEOUT_SECONDS    a visual's query is stopped after this (default 30)
    ANALYTICS_MEMORY_LIMIT             DuckDB memory per query, e.g. 512MB or 2GB (default 1GB; it spills to disk)
    ANALYTICS_THREADS                  DuckDB threads per query (default 2)
    ANALYTICS_REFRESH_WORKERS          imports at the same time (default 1)
    ANALYTICS_MIN_REFRESH_MINUTES      shortest scheduled refresh interval (default 15)
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from backend.app.logs import LOG
from backend.app.storage.files import data_directory


def _int(name: str, default: int, low: int, high: int) -> int:
    from backend.app import limits  # noqa: PLC0415
    if name in limits.BY_ENV:
        return int(limits.value(name))               # Admin → Limits, else the environment variable
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(low, min(high, int(raw)))
    except ValueError:
        LOG.warning("%s=%r is not a whole number; using %d", name, raw, default)
        return default


def directory() -> Path:
    configured = os.getenv("REPORTING_ANALYTICS_DIR", "").strip()
    folder = Path(configured).expanduser().resolve() if configured else data_directory() / "analytics"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def import_max_rows() -> int:
    return _int("ANALYTICS_IMPORT_MAX_ROWS", 5_000_000, 1, 500_000_000)


def import_max_time_ms() -> int:
    return _int("ANALYTICS_IMPORT_MAX_TIME_MS", 1_800_000, 10_000, 86_400_000)


def query_max_rows() -> int:
    return _int("ANALYTICS_QUERY_MAX_ROWS", 5000, 10, 1_000_000)


def query_timeout_seconds() -> int:
    return _int("ANALYTICS_QUERY_TIMEOUT_SECONDS", 30, 1, 3600)


def memory_limit() -> str:
    """DuckDB memory per query (above it, it spills to disk). Not set by an administrator: 1GB, lowered in a small
    container so two queries and the imports fit in the memory budget next to the reports (overload.py)."""
    from backend.app import limits  # noqa: PLC0415
    if "ANALYTICS_MEMORY_LIMIT" not in limits.saved() and not os.getenv("ANALYTICS_MEMORY_LIMIT", "").strip():
        from backend.app import overload  # noqa: PLC0415
        room = overload.budget_bytes() - int(limits.value("REPORT_MAX_CONCURRENT")) * overload.report_memory_bytes()
        megabytes = max(128, min(1024, room // (2 + refresh_workers()) >> 20))
        return "1GB" if megabytes >= 1024 else f"{megabytes}MB"
    raw = str(limits.value("ANALYTICS_MEMORY_LIMIT")).strip().upper().replace(" ", "")
    if raw and re.fullmatch(r"\d{1,6}(KB|MB|GB|TB)", raw):
        return raw
    if raw:
        LOG.warning("ANALYTICS_MEMORY_LIMIT=%r is not like 512MB or 2GB; using 1GB", raw)
    return "1GB"


def threads() -> int:
    return _int("ANALYTICS_THREADS", 2, 1, 64)


def queries_at_once() -> int:
    """Dashboard queries running at the same time in one instance.

    Default: the CPUs this container may use / ANALYTICS_THREADS (at least 2), then lowered until that many queries of
    ANALYTICS_MEMORY_LIMIT fit in the memory budget next to the imports and reports (overload.py). Before, a pod on a
    32-CPU node allowed 16 queries of 1 GB in an 8 GB pod: a busy dashboard could get the pod killed."""
    if os.getenv("ANALYTICS_QUERIES_AT_ONCE", "").strip():
        return _int("ANALYTICS_QUERIES_AT_ONCE", 2, 1, 256)
    from backend.app import limits, overload  # noqa: PLC0415
    by_cpu = max(2, overload.effective_cpus() // threads())
    fitting = overload.analytics_queries_fitting(overload.to_bytes(memory_limit()), refresh_workers(),
                                                 int(limits.value("REPORT_MAX_CONCURRENT")))
    return max(1, min(by_cpu, fitting))


def refresh_workers() -> int:
    return _int("ANALYTICS_REFRESH_WORKERS", 1, 1, 8)


def min_refresh_minutes() -> int:
    return _int("ANALYTICS_MIN_REFRESH_MINUTES", 15, 1, 1440)


def limits() -> dict[str, object]:
    return {"importMaxRows": import_max_rows(), "importMaxTimeMs": import_max_time_ms(), "queryMaxRows": query_max_rows(),
            "queryTimeoutSeconds": query_timeout_seconds(), "memoryLimit": memory_limit(), "threads": threads(),
            "refreshWorkers": refresh_workers(), "minRefreshMinutes": min_refresh_minutes()}
