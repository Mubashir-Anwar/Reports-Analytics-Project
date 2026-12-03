"""Production monitoring: metrics of this process and alerts (Admin → Monitoring, GET /metrics).

What is measured (in this process, since it started):
  * every report run, by channel (runner, server, schedule, api, analytics refresh, …) and status, with its duration
  * scheduled runs that failed, e-mails and deliveries of schedules that were not sent, dataset refreshes that failed
  * failed runs per data source (a source that does not answer shows here first)
  * the system database: a check every REPORTING_ALERT_CHECK_SECONDS (up / down, how long it took)
  * memory of the process against the container / machine limit; report places in use, waiting, turned away

Alerts are rules over the last REPORTING_ALERT_WINDOW_MINUTES. A rule that becomes true "fires": it is written to the
service log and the audit trail (alert.firing), and sent to REPORTING_ALERT_EMAIL and REPORTING_ALERT_WEBHOOK_URL; again
every REPORTING_ALERT_REPEAT_MINUTES while it stays true, and once more when it is "resolved".

Every instance measures itself: scrape /metrics of each one (REPORTING_METRICS_TOKEN as a Bearer token).
"""
from __future__ import annotations

import json
import math
import os
import platform
import socket
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.app.constants import SERVICE_VERSION
from backend.app.logs import LOG

BUCKETS = (0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300)           # seconds
WAITED_CHANNELS = ("runner", "server", "designer-preview", "designer-run", "api", "signed-link", "embed")  # someone waits
WINDOW_LIMIT = 50_000
HISTORY_LIMIT = 200


def _env_number(name: str, default: float, low: float = 0) -> float:
    try:
        return max(low, float(os.getenv(name, "").strip() or default))
    except ValueError:
        return default


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z") if moment else None


# ------------------------------------------------------------------ memory
def memory_used() -> int:
    """Resident memory of this process in bytes (0 when the platform does not tell)."""
    try:
        if os.name == "nt":
            import ctypes  # noqa: PLC0415
            from ctypes import wintypes  # noqa: PLC0415

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]
            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            kernel32 = ctypes.WinDLL("kernel32")
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            kernel32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
            if kernel32.K32GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
                return int(counters.WorkingSetSize)
            return 0
        status = Path("/proc/self/status")
        if status.is_file():
            for line in status.read_text().splitlines():
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
        import resource  # noqa: PLC0415
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if platform.system() == "Darwin" else peak * 1024)
    except Exception:  # noqa: BLE001 - memory is shown as unknown
        return 0


def memory_limit() -> tuple[int, str]:
    """(bytes, where it comes from): REPORTING_MEMORY_LIMIT_MB, the container's limit, or the machine's memory."""
    configured = _env_number("REPORTING_MEMORY_LIMIT_MB", 0)
    if configured:
        return int(configured * 1024 * 1024), "REPORTING_MEMORY_LIMIT_MB"
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            text = Path(path).read_text().strip()
            if text.isdigit() and int(text) < 1 << 60:
                return int(text), "container limit"
        except OSError:
            continue
    try:
        if os.name == "nt":
            import ctypes  # noqa: PLC0415

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            status = Status()
            status.dwLength = ctypes.sizeof(Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys), "machine memory"
        elif hasattr(os, "sysconf"):
            return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")), "machine memory"
    except (OSError, ValueError, AttributeError):
        pass
    return 0, "unknown"


# ------------------------------------------------------------------ metrics
@dataclass
class Event:
    at: float
    channel: str
    status: str
    seconds: float | None
    source: str = ""
    report: str = ""
    error: str = ""


@dataclass
class Metrics:
    """Counters since start plus the recent runs (the alert window). Thread-safe; cheap enough for every run."""
    started: float = field(default_factory=time.time)
    runs: dict[tuple[str, str], int] = field(default_factory=dict)
    buckets: dict[str, list[int]] = field(default_factory=dict)
    seconds_sum: dict[str, float] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    problems: dict[str, int] = field(default_factory=dict)         # schedule_email, schedule_delivery, …
    recent: deque = field(default_factory=lambda: deque(maxlen=WINDOW_LIMIT))
    notes: deque = field(default_factory=lambda: deque(maxlen=WINDOW_LIMIT))  # (time, kind, detail)
    db: dict[str, Any] = field(default_factory=lambda: {"up": None, "seconds": None, "checkedAt": None, "error": "",
                                                         "failuresInRow": 0, "failures": 0, "checks": 0})
    lock: threading.Lock = field(default_factory=threading.Lock)

    def observe_run(self, record: dict[str, Any]) -> None:
        channel = str(record.get("channel") or "?")
        status = str(record.get("status") or "?")
        millis = record.get("durationMs")
        seconds = millis / 1000 if isinstance(millis, (int, float)) and millis >= 0 else None
        with self.lock:
            self.runs[(channel, status)] = self.runs.get((channel, status), 0) + 1
            if seconds is not None:
                counts = self.buckets.setdefault(channel, [0] * len(BUCKETS))
                for index, edge in enumerate(BUCKETS):
                    if seconds <= edge:
                        counts[index] += 1
                self.seconds_sum[channel] = self.seconds_sum.get(channel, 0.0) + seconds
                self.counts[channel] = self.counts.get(channel, 0) + 1
            self.recent.append(Event(time.time(), channel, status, seconds, str(record.get("dataSource") or ""),
                                     str(record.get("reportId") or ""), str(record.get("errorMessage") or "")[:200]))

    def note(self, kind: str, detail: str = "") -> None:
        """Something that is not a run: an e-mail or delivery of a schedule that was not sent."""
        with self.lock:
            self.problems[kind] = self.problems.get(kind, 0) + 1
            self.notes.append((time.time(), kind, detail[:200]))

    def observe_db(self, ok: bool, seconds: float, error: str = "") -> None:
        with self.lock:
            db = self.db
            db.update(up=ok, seconds=round(seconds, 4), checkedAt=_iso(_now()), error=error[:200], checks=db["checks"] + 1)
            db["failuresInRow"] = 0 if ok else db["failuresInRow"] + 1
            if not ok:
                db["failures"] += 1

    def window(self, minutes: float) -> tuple[list[Event], list[tuple[float, str, str]]]:
        since = time.time() - minutes * 60
        with self.lock:
            return [e for e in self.recent if e.at >= since], [n for n in self.notes if n[0] >= since]

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {"runs": dict(self.runs), "buckets": {k: list(v) for k, v in self.buckets.items()},
                    "sum": dict(self.seconds_sum), "count": dict(self.counts), "problems": dict(self.problems), "db": dict(self.db),
                    "started": self.started}


METRICS = Metrics()


def observe_run(record: dict[str, Any]) -> None:
    try:
        METRICS.observe_run(record)
    except Exception:  # noqa: BLE001 - monitoring never stops a report
        LOG.debug("Run not counted", exc_info=True)


def note(kind: str, detail: str = "") -> None:
    try:
        METRICS.note(kind, detail)
    except Exception:  # noqa: BLE001
        LOG.debug("Problem not counted", exc_info=True)


def percentile(values: list[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)                      # nearest rank: the smallest value with `share` of them at or below it
    return ordered[min(len(ordered) - 1, max(0, math.ceil(share * len(ordered)) - 1))]


# ------------------------------------------------------------------ alert rules
@dataclass
class Rules:
    window_minutes: float
    schedule_failures: int
    refresh_failures: int
    source_failures: int
    db_failures: int
    memory_percent: float
    slow_seconds: float
    slow_min_runs: int
    error_percent: float
    error_min_runs: int
    busy_rejections: int

    @classmethod
    def from_env(cls) -> Rules:
        return cls(window_minutes=_env_number("REPORTING_ALERT_WINDOW_MINUTES", 15, 1),
                   schedule_failures=int(_env_number("REPORTING_ALERT_SCHEDULE_FAILURES", 1)),
                   refresh_failures=int(_env_number("REPORTING_ALERT_REFRESH_FAILURES", 1)),
                   source_failures=int(_env_number("REPORTING_ALERT_SOURCE_FAILURES", 3)),
                   db_failures=int(_env_number("REPORTING_ALERT_DB_FAILURES", 2, 1)),
                   memory_percent=_env_number("REPORTING_ALERT_MEMORY_PERCENT", 85),
                   slow_seconds=_env_number("REPORTING_ALERT_REPORT_P95_SECONDS", 60),
                   slow_min_runs=int(_env_number("REPORTING_ALERT_REPORT_MIN_RUNS", 5, 1)),
                   error_percent=_env_number("REPORTING_ALERT_ERROR_PERCENT", 25),
                   error_min_runs=int(_env_number("REPORTING_ALERT_ERROR_MIN_RUNS", 10, 1)),
                   busy_rejections=int(_env_number("REPORTING_ALERT_BUSY_REJECTIONS", 10)))

    def describe(self) -> list[dict[str, Any]]:
        """For the Admin page: each rule, its setting and value (0 switches a rule off)."""
        w = f"in {self.window_minutes:g} min"
        return [
            {"id": "schedule_failed", "label": f"Scheduled runs failed, or their e-mail / delivery was not sent {w}",
             "setting": "REPORTING_ALERT_SCHEDULE_FAILURES", "value": self.schedule_failures},
            {"id": "refresh_failed", "label": f"Dataset refreshes (analytics imports) failed {w}",
             "setting": "REPORTING_ALERT_REFRESH_FAILURES", "value": self.refresh_failures},
            {"id": "source_failing", "label": f"Failed runs on one data source {w}", "setting": "REPORTING_ALERT_SOURCE_FAILURES",
             "value": self.source_failures},
            {"id": "system_db_down", "label": "System database checks failed in a row", "setting": "REPORTING_ALERT_DB_FAILURES",
             "value": self.db_failures},
            {"id": "memory_high", "label": "Memory of the process, % of the limit", "setting": "REPORTING_ALERT_MEMORY_PERCENT",
             "value": self.memory_percent},
            {"id": "reports_slow", "label": f"95% of the reports people wait for finish within (s) {w} "
             f"(at least {self.slow_min_runs} runs)", "setting": "REPORTING_ALERT_REPORT_P95_SECONDS", "value": self.slow_seconds},
            {"id": "reports_failing", "label": f"Share of failed reports (%) {w} (at least {self.error_min_runs} runs)",
             "setting": "REPORTING_ALERT_ERROR_PERCENT", "value": self.error_percent},
            {"id": "server_busy", "label": "Requests turned away because all report places were taken (since the last check)",
             "setting": "REPORTING_ALERT_BUSY_REJECTIONS", "value": self.busy_rejections},
        ]


def evaluate(rules: Rules, metrics: Metrics, *, memory: tuple[int, int], rejected_since_last: int) -> dict[str, dict[str, Any]]:
    """The rules that are true now: {id: {severity, summary, detail}}."""
    events, notes = metrics.window(rules.window_minutes)
    found: dict[str, dict[str, Any]] = {}
    span = f"in the last {rules.window_minutes:g} min"

    failed_schedules = [e for e in events if e.channel == "schedule" and e.status == "failed"]
    unsent = [n for n in notes if n[1] in ("schedule_email", "schedule_delivery")]
    if rules.schedule_failures and len(failed_schedules) + len(unsent) >= rules.schedule_failures:
        lines = [f"{e.report}: {e.error or 'failed'}" for e in failed_schedules[-5:]] + [f"{kind}: {text}" for _, kind, text in unsent[-5:]]
        found["schedule_failed"] = {"severity": "critical", "summary": f"{len(failed_schedules)} scheduled run(s) failed and "
                                    f"{len(unsent)} e-mail / delivery not sent {span}", "detail": lines}

    refreshes = [e for e in events if e.channel == "analytics" and e.status == "failed"]
    if rules.refresh_failures and len(refreshes) >= rules.refresh_failures:
        found["refresh_failed"] = {"severity": "warning", "summary": f"{len(refreshes)} dataset refresh(es) failed {span}",
                                   "detail": [f"{e.report.removeprefix('dataset:')}: {e.error or 'failed'}" for e in refreshes[-5:]]}

    by_source: dict[str, list[Event]] = {}
    for e in events:
        if e.status == "failed" and e.source:
            by_source.setdefault(e.source, []).append(e)
    bad = {source: items for source, items in by_source.items() if rules.source_failures and len(items) >= rules.source_failures}
    if bad:
        found["source_failing"] = {"severity": "warning", "summary": f"Data source(s) with failed runs {span}: " +
                                   ", ".join(f"{s} ({len(i)})" for s, i in sorted(bad.items())),
                                   "detail": [f"{s}: {i[-1].error or 'failed'}" for s, i in sorted(bad.items())]}

    db = metrics.snapshot()["db"]
    if db["failuresInRow"] >= rules.db_failures:
        found["system_db_down"] = {"severity": "critical", "summary": f"The system database did not answer {db['failuresInRow']} "
                                   "check(s) in a row", "detail": [db["error"] or "no answer"]}

    used, limit = memory
    if rules.memory_percent and used and limit and used * 100 / limit >= rules.memory_percent:
        found["memory_high"] = {"severity": "warning", "summary": f"The process uses {used * 100 / limit:.0f}% of its memory limit "
                                f"({used // 1_048_576} of {limit // 1_048_576} MB)", "detail": []}

    waited = [e for e in events if e.channel in WAITED_CHANNELS]
    times = [e.seconds for e in waited if e.seconds is not None]
    p95 = percentile(times, 0.95)
    if rules.slow_seconds and p95 is not None and len(times) >= rules.slow_min_runs and p95 > rules.slow_seconds:
        found["reports_slow"] = {"severity": "warning", "summary": f"95% of reports took up to {p95:.1f} s {span} (target "
                                 f"{rules.slow_seconds:g} s, {len(times)} runs)", "detail": []}
    failures = [e for e in waited if e.status == "failed"]
    if rules.error_percent and len(waited) >= rules.error_min_runs and len(failures) * 100 / len(waited) >= rules.error_percent:
        found["reports_failing"] = {"severity": "warning", "summary": f"{len(failures)} of {len(waited)} reports failed {span}",
                                    "detail": [f"{e.report}: {e.error or 'failed'}" for e in failures[-5:]]}

    from backend.app.security import rate_store  # noqa: PLC0415
    shared = rate_store.status()
    if shared["down"]:
        found["rate_store_down"] = {"severity": "critical" if shared["whenDown"] == "closed" else "warning",
                                    "summary": f"The API rate-limit store ({shared['store']}) does not answer"
                                    + ("; API-key calls are refused" if shared["whenDown"] == "closed"
                                       else "; each instance counts alone meanwhile"),
                                    "detail": [shared["error"] or "no answer", "REPORTING_RATE_STORE, REPORTING_RATE_STORE_DOWN"]}

    from backend.app import deploy_record  # noqa: PLC0415
    changed = deploy_record.secret_alert()
    if changed:
        found["secret_changed"] = changed
    try:
        found.update(cluster_alerts())
    except Exception:  # noqa: BLE001 - the system database check reports the database itself
        pass

    if rules.busy_rejections and rejected_since_last >= rules.busy_rejections:
        found["server_busy"] = {"severity": "warning", "summary": f"{rejected_since_last} requests were turned away because all "
                                "report places were taken", "detail": ["Raise REPORT_MAX_CONCURRENT (Admin → Limits) or add an instance"]}
    return found


QUEUE_WAIT_ALERT_MS = 10 * 60 * 1000


def cluster_alerts(now_ms: int | None = None) -> dict[str, dict[str, Any]]:
    """Several instances: background runs waiting long for a worker, and instances that stopped without saying so."""
    from backend.app import cluster  # noqa: PLC0415
    from backend.app.db import entities as ent  # noqa: PLC0415
    moment = now_ms or cluster.now_ms()
    out: dict[str, dict[str, Any]] = {}
    queued = ent.get_entities().find(ent.WORK_QUEUE, order=("queuedAt", False), limit=200)
    late = [row for row in queued if moment - int(row["queuedAt"]) > QUEUE_WAIT_ALERT_MS]
    if late:
        out["queue_backlog"] = {"severity": "warning", "summary": f"{len(late)} background runs have waited more than 10 minutes "
                                "for a worker", "detail": ["Start a worker instance (REPORTING_ROLE=worker) or raise REPORTING_JOB_WORKERS",
                                                          "Admin → Capacity shows the instances and the queue"]}
    gone = [row for row in cluster.instances() if not row["alive"] and moment - int(row.get("seenAt") or 0) < 30 * 60 * 1000]
    if gone:
        out["instance_gone"] = {"severity": "warning", "summary": f"{len(gone)} instance(s) stopped without a clean stop: "
                                + ", ".join(sorted({row.get('name') or row['instanceId'] for row in gone})),
                                "detail": ["What they were making is marked failed; check the container or service log"]}
    return out


# ------------------------------------------------------------------ notifications
def _send_webhook(url: str, payload: dict[str, Any]) -> None:
    if not url.lower().startswith(("https://", "http://")):
        raise ValueError("REPORTING_ALERT_WEBHOOK_URL must start with https:// or http://")
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json",
                                                                              "User-Agent": f"reporting-service/{SERVICE_VERSION}"})
    from backend.app.security import outbound  # noqa: PLC0415
    with outbound.open_url(request, 10) as response:                  # no redirects, no cloud metadata
        if response.status >= 300:
            raise RuntimeError(f"HTTP {response.status}")


def notify(alert_id: str, state: str, alert: dict[str, Any], *, sender: Callable[..., None] | None = None) -> list[str]:
    """E-mail and webhook; returns what was done (for the Admin page). Never raises."""
    instance = os.getenv("REPORTING_INSTANCE_NAME", "").strip() or socket.gethostname()
    word = {"firing": "ALERT", "resolved": "RESOLVED", "test": "TEST"}.get(state, state.upper())
    title = f"[{word}] Reporting service on {instance}: {alert['summary']}"
    lines = [alert["summary"], *alert.get("detail", []), "", f"Alert: {alert_id} ({alert.get('severity', 'warning')})",
             f"Instance: {instance}", f"Version: {SERVICE_VERSION}", f"At: {_iso(_now())}", "Details: /admin#monitoring"]
    done = []
    recipients = [r.strip() for r in os.getenv("REPORTING_ALERT_EMAIL", "").split(",") if r.strip()]
    if recipients:
        try:
            from backend.app.jobs import mailer  # noqa: PLC0415
            if not mailer.configured():
                raise RuntimeError("SMTP_HOST / SMTP_FROM are not set")
            (sender or mailer.send)(recipients, title, "\n".join(lines))
            done.append(f"e-mail to {len(recipients)}")
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Alert e-mail not sent: %s", exc)
            done.append(f"e-mail not sent: {str(exc)[:120]}")
    if state in ("firing", "resolved"):
        from backend.app import events  # noqa: PLC0415
        if events.publish("alert.raised", {"alert": alert_id, "state": state, "severity": alert.get("severity", "warning"),
                                         "summary": alert["summary"], "detail": alert.get("detail", []), "instance": instance}).get("automations"):
            done.append("automations told")
    url = os.getenv("REPORTING_ALERT_WEBHOOK_URL", "").strip()
    if url:
        payload = {"service": "reporting", "alert": alert_id, "state": state, "severity": alert.get("severity", "warning"),
                   "summary": alert["summary"], "detail": alert.get("detail", []), "instance": instance, "version": SERVICE_VERSION,
                   "at": _iso(_now()), "text": title}            # "text": shown as it is by chat tools' incoming webhooks
        try:
            _send_webhook(url, payload)
            done.append("webhook sent")
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Alert webhook not sent: %s", type(exc).__name__)
            done.append(f"webhook not sent: {type(exc).__name__}")
    return done


# ------------------------------------------------------------------ the monitor
def check_system_db() -> tuple[bool, float, str]:
    started = time.monotonic()
    try:
        from backend.app.storage.store import get_store  # noqa: PLC0415
        get_store().read_json("connections.json")
        from backend.app.db import get_records  # noqa: PLC0415
        get_records().schema_version()
        return True, time.monotonic() - started, ""
    except Exception as exc:  # noqa: BLE001 - any failure is "down"
        return False, time.monotonic() - started, f"{type(exc).__name__}: {str(exc)[:150]}"


class Monitor:
    """Checks the database and the rules every REPORTING_ALERT_CHECK_SECONDS; keeps the alerts and their history."""

    def __init__(self, ctx: Any, metrics: Metrics = METRICS):
        self.ctx, self.metrics = ctx, metrics
        self.active: dict[str, dict[str, Any]] = {}
        self.history: deque = deque(maxlen=HISTORY_LIMIT)
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_rejected: int | None = None
        self.enabled = os.getenv("REPORTING_ALERTS", "on").strip().lower() not in ("off", "false", "0", "no")
        self.interval = _env_number("REPORTING_ALERT_CHECK_SECONDS", 60, 5)

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval if self.metrics.db["checks"] else 1):
            try:
                self.check()
            except Exception:  # noqa: BLE001 - the monitor keeps going
                LOG.exception("Monitoring check failed")

    def _rejected(self) -> int:
        stats = self.ctx.run_gate.stats() if getattr(self.ctx, "run_gate", None) else {}
        total = int(stats.get("rejectedBusy", 0))           # one caller over its own share is not a capacity problem
        since = total - (self._last_rejected if self._last_rejected is not None else total)
        self._last_rejected = total
        return since

    def check(self, *, sender: Callable[..., None] | None = None) -> dict[str, dict[str, Any]]:
        ok, seconds, error = check_system_db()
        self.metrics.observe_db(ok, seconds, error)
        if not ok:
            LOG.warning("System database check failed: %s", error)
        rules = Rules.from_env()
        firing = evaluate(rules, self.metrics, memory=(memory_used(), memory_limit()[0]), rejected_since_last=self._rejected())
        repeat = _env_number("REPORTING_ALERT_REPEAT_MINUTES", 60, 1) * 60
        now = time.time()
        with self.lock:
            changes = []
            for alert_id, alert in firing.items():
                known = self.active.get(alert_id)
                if known is None:
                    self.active[alert_id] = {**alert, "id": alert_id, "since": now, "notifiedAt": now}
                    changes.append((alert_id, "firing", alert))
                else:
                    known.update(alert)
                    if now - known["notifiedAt"] >= repeat:
                        known["notifiedAt"] = now
                        changes.append((alert_id, "firing", alert))
            for alert_id in [a for a in self.active if a not in firing]:
                alert = self.active.pop(alert_id)
                changes.append((alert_id, "resolved", alert))
        for alert_id, state, alert in changes:
            self._announce(alert_id, state, alert, sender)
        return firing

    def _announce(self, alert_id: str, state: str, alert: dict[str, Any], sender: Callable[..., None] | None) -> None:
        (LOG.warning if state == "firing" else LOG.info)("Alert %s %s: %s", alert_id, state, alert["summary"])
        sent = notify(alert_id, state, alert, sender=sender)
        with self.lock:
            self.history.appendleft({"at": _iso(_now()), "id": alert_id, "state": state, "severity": alert.get("severity"),
                                     "summary": alert["summary"], "sent": sent})
        try:
            self.ctx.audit_event(None, f"alert.{state}", alert_id, {"summary": alert["summary"], "sent": sent},
                                 actor="monitor", actor_type="system")
        except Exception:  # noqa: BLE001
            LOG.debug("Alert not in the audit trail", exc_info=True)

    def state(self) -> dict[str, Any]:
        """Everything Admin → Monitoring shows."""
        rules = Rules.from_env()
        snap = self.metrics.snapshot()
        events, notes = self.metrics.window(rules.window_minutes)
        used, (limit, limit_from) = memory_used(), memory_limit()
        channels: dict[str, dict[str, Any]] = {}
        for e in events:
            item = channels.setdefault(e.channel, {"channel": e.channel, "runs": 0, "failed": 0, "times": []})
            item["runs"] += 1
            item["failed"] += e.status == "failed"
            if e.seconds is not None:
                item["times"].append(e.seconds)
        for item in channels.values():
            times = item.pop("times")
            item.update(p50=percentile(times, 0.5), p95=percentile(times, 0.95), slowest=max(times) if times else None)
        totals: dict[str, dict[str, int]] = {}
        for (channel, status), count in snap["runs"].items():
            totals.setdefault(channel, {})[status] = count
        with self.lock:
            active = [{**{k: v for k, v in a.items() if k not in ("notifiedAt",)}, "since": _iso(datetime.fromtimestamp(a["since"], timezone.utc))}
                      for a in self.active.values()]
            history = list(self.history)
        return {
            "enabled": self.enabled, "checkSeconds": self.interval, "windowMinutes": rules.window_minutes,
            "instance": os.getenv("REPORTING_INSTANCE_NAME", "").strip() or socket.gethostname(),
            "version": SERVICE_VERSION, "uptimeSeconds": int(time.time() - snap["started"]),
            "systemDb": snap["db"], "memory": {"used": used, "limit": limit, "limitFrom": limit_from},
            "places": self.ctx.run_gate.stats() if getattr(self.ctx, "run_gate", None) else {},
            "background": _background_stats(),
            "recent": sorted(channels.values(), key=lambda c: -c["runs"]), "sinceStart": totals, "problems": snap["problems"],
            "recentProblems": [{"at": _iso(datetime.fromtimestamp(at, timezone.utc)), "kind": kind, "detail": text}
                               for at, kind, text in reversed(notes[-20:])],
            "alerts": active, "history": history, "rules": rules.describe(),
            "notifications": {"email": [r.strip() for r in os.getenv("REPORTING_ALERT_EMAIL", "").split(",") if r.strip()],
                              "webhook": bool(os.getenv("REPORTING_ALERT_WEBHOOK_URL", "").strip()),
                              "metricsToken": bool(os.getenv("REPORTING_METRICS_TOKEN", "").strip())},
        }


def _background_stats() -> dict[str, dict[str, int]]:
    from backend.app import background  # noqa: PLC0415
    return background.stats()


# ------------------------------------------------------------------ Prometheus text format
def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def prometheus(monitor: Monitor | None, metrics: Metrics = METRICS) -> str:
    snap = metrics.snapshot()
    out: list[str] = []

    def metric(name: str, kind: str, help_text: str, samples: list[tuple[dict[str, str], float]]) -> None:
        out.append(f"# HELP {name} {help_text}")
        out.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            text = ",".join(f'{k}="{_label(str(v))}"' for k, v in labels.items())
            number = str(int(value)) if float(value).is_integer() else repr(float(value))   # whole numbers stay exact
            out.append(f"{name}{{{text}}} {number}" if text else f"{name} {number}")

    metric("reporting_info", "gauge", "Version of the service", [({"version": SERVICE_VERSION}, 1)])
    metric("reporting_uptime_seconds", "gauge", "Seconds since this process started", [({}, int(time.time() - snap["started"]))])
    metric("reporting_report_runs_total", "counter", "Report runs by channel and status",
           [({"channel": c, "status": s}, n) for (c, s), n in sorted(snap["runs"].items())])
    out.append("# HELP reporting_report_duration_seconds How long report runs took")
    out.append("# TYPE reporting_report_duration_seconds histogram")
    for channel in sorted(snap["buckets"]):
        for edge, count in zip(BUCKETS, snap["buckets"][channel]):
            out.append(f'reporting_report_duration_seconds_bucket{{channel="{_label(channel)}",le="{edge:g}"}} {count}')
        out.append(f'reporting_report_duration_seconds_bucket{{channel="{_label(channel)}",le="+Inf"}} {snap["count"][channel]}')
        out.append(f'reporting_report_duration_seconds_sum{{channel="{_label(channel)}"}} {snap["sum"][channel]:.3f}')
        out.append(f'reporting_report_duration_seconds_count{{channel="{_label(channel)}"}} {snap["count"][channel]}')
    failed = lambda channel: sum(n for (c, s), n in snap["runs"].items() if c == channel and s == "failed")  # noqa: E731
    metric("reporting_schedule_failures_total", "counter", "Scheduled runs that failed", [({}, failed("schedule"))])
    metric("reporting_schedule_unsent_total", "counter", "E-mails and deliveries of schedules that were not sent",
           [({"kind": "email"}, snap["problems"].get("schedule_email", 0)), ({"kind": "delivery"}, snap["problems"].get("schedule_delivery", 0))])
    metric("reporting_refresh_failures_total", "counter", "Dataset refreshes (analytics imports) that failed", [({}, failed("analytics"))])
    db = snap["db"]
    metric("reporting_system_db_up", "gauge", "1 when the last check of the system database worked",
           [({}, 1 if db["up"] else 0)] if db["up"] is not None else [])
    metric("reporting_system_db_check_seconds", "gauge", "How long the last system database check took",
           [({}, db["seconds"])] if db["seconds"] is not None else [])
    metric("reporting_system_db_check_failures_total", "counter", "System database checks that failed", [({}, db["failures"])])
    used, (limit, _from) = memory_used(), memory_limit()
    metric("reporting_process_memory_bytes", "gauge", "Resident memory of this process", [({}, used)])
    metric("reporting_memory_limit_bytes", "gauge", "Memory limit (container, setting or machine)", [({}, limit)] if limit else [])
    if monitor is not None and getattr(monitor.ctx, "run_gate", None):
        places = monitor.ctx.run_gate.stats()
        metric("reporting_report_places", "gauge", "Report places: limit, in use, waiting",
               [({"state": "limit"}, places["limit"]), ({"state": "running"}, places["running"]), ({"state": "waiting"}, places["waiting"])])
        metric("reporting_report_rejected_total", "counter", "Requests turned away",
               [({"reason": "busy"}, places["rejectedBusy"]), ({"reason": "per_caller"}, places["rejectedPerCaller"])])
    if monitor is not None:
        with monitor.lock:
            active = dict(monitor.active)
        metric("reporting_alert_firing", "gauge", "1 for each alert that is firing",
               [({"alert": a, "severity": v.get("severity", "warning")}, 1) for a, v in sorted(active.items())])
    return "\n".join(out) + "\n"

