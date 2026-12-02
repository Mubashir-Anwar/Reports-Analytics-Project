"""Background work in one place: small named pools of worker threads.

    submit("flows", fn, *args)    run fn later in the "flows" pool; None when the pool is full (the caller logs it)
    stats()                       per pool: workers, running, waiting, done, failed, dropped (Admin → Monitoring)
    wait_idle("flows")            tests: wait until the pool has nothing left
    shutdown()                    the app stops: what waits is dropped, what runs may finish (a later submit, from
                                  a new app in the same process, starts a fresh pool)

Pools (workers / at most waiting):
    automations   3 / 1000   signed webhooks for automation events (backend/app/automations.py)
    flows         2 / 20     flow runs (backend/app/flows.py)
    webhooks      2 / 200    API-key webhooks when a background job is done (security/webhooks.py)

Report jobs, Analytics refreshes and file deliveries keep their own pools, sized by their own settings
(REPORTING_JOB_WORKERS, Analytics refresh workers, delivery workers): they are long work with limits of their own.
A failing task is logged; it never stops its worker.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from backend.app.logs import LOG

POOLS: dict[str, tuple[int, int]] = {"automations": (3, 1000), "flows": (2, 20), "webhooks": (2, 200)}


@dataclass
class _Pool:
    name: str
    workers: int
    max_waiting: int
    executor: ThreadPoolExecutor | None = None
    futures: set[Future] = field(default_factory=set)
    running: int = 0
    done: int = 0
    failed: int = 0
    dropped: int = 0


_lock = threading.Lock()
_pools: dict[str, _Pool] = {}


def _pool(name: str) -> _Pool:
    pool = _pools.get(name)
    if pool is None:
        workers, waiting = POOLS.get(name, (1, 100))
        pool = _pools[name] = _Pool(name, workers, waiting)
    if pool.executor is None:
        pool.executor = ThreadPoolExecutor(max_workers=pool.workers, thread_name_prefix=f"bg-{name}")
    return pool


def submit(name: str, fn: Callable[..., Any], *args: Any) -> Future | None:
    """Queue fn(*args) in the named pool. None when the pool already has too much waiting."""
    with _lock:
        pool = _pool(name)
        pool.futures = {f for f in pool.futures if not f.done()}
        if len(pool.futures) >= pool.workers + pool.max_waiting:
            pool.dropped += 1
            return None

        def task() -> None:
            with _lock:
                pool.running += 1
            ok = False
            try:
                fn(*args)
                ok = True
            except Exception:  # noqa: BLE001 - a task never kills its worker
                LOG.exception("Background task in %s failed", name)
            finally:
                with _lock:
                    pool.running -= 1
                    if ok:
                        pool.done += 1
                    else:
                        pool.failed += 1

        future = pool.executor.submit(task)
        pool.futures.add(future)
        return future


def stats() -> dict[str, dict[str, int]]:
    with _lock:
        out = {}
        for name, (workers, waiting) in POOLS.items():
            pool = _pools.get(name) or _Pool(name, workers, waiting)
            live = sum(1 for f in pool.futures if not f.done())
            out[name] = {"workers": pool.workers, "running": pool.running, "waiting": max(0, live - pool.running),
                         "maxWaiting": pool.max_waiting, "done": pool.done, "failed": pool.failed, "dropped": pool.dropped}
        return out


def wait_idle(name: str | None = None, timeout: float = 30.0) -> bool:
    """Tests: wait until the pool (or every pool) has nothing running or waiting."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with _lock:
            pools = [_pools[name]] if name and name in _pools else ([] if name else list(_pools.values()))
            if all(f.done() for pool in pools for f in pool.futures):
                return True
        time.sleep(0.05)
    return False


def shutdown() -> None:
    """The app stops: waiting work is dropped, running work may finish (threads are daemons). The pools are not
    closed for good: tests and a reload start new apps in the same process, and their work gets a fresh pool."""
    with _lock:
        executors = [pool.executor for pool in _pools.values() if pool.executor is not None]
        for pool in _pools.values():
            pool.executor = None
    for executor in executors:
        executor.shutdown(wait=False, cancel_futures=True)
