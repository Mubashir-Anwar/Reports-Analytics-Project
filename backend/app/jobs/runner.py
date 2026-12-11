"""Background jobs: scheduled reports and "run in background" requests.

A queued run is a row in the shared queue (work_queue, in the system database). Every instance whose role runs work
(REPORTING_ROLE all or worker, cluster.py) takes runs from it with its own small worker pool (REPORTING_JOB_WORKERS,
default 2), checking every REPORTING_QUEUE_POLL seconds (default 2) and at once when it queued the run itself. Taking a
run deletes its queue row: only one instance's delete succeeds, so a run is never made twice. Web instances
(REPORTING_ROLE=web) only queue runs.

The run's parameter values travel in the queue sealed with REPORTING_SECRETS_KEY. Without that key a run that holds
sensitive values (masked parameters) is not put where other instances read it: the instance that queued it runs it.

The scheduler (schedules, dataset refreshes, flows, clean-up) runs every REPORTING_SCHEDULER_POLL seconds (default 20)
in one instance at a time: the one holding the "scheduler" lease (cluster.py). REPORTING_SCHEDULER=off keeps an
instance from ever taking it. A run left "running" by an instance that stopped is marked failed."""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from itertools import chain, islice
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from backend.app import cluster, monitoring, slices
from backend.app.connectors.errors import MongoReadAccessError
from backend.app.connectors.mongo_fallback import _row_value
from backend.app.definitions import AmbiguousReport, validate_parameters
from backend.app.jobs import delivery, mailer, schedule, store
from backend.app.logs import LOG
from backend.app.rendering import spool
from backend.app.rendering.outputs import render_report_output
from backend.app.security import api_keys, permissions, webhooks

MAIL_ATTACH_MAX = 15 * 1_048_576  # bigger files are not attached to e-mails (download them on /server, Runs)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime | None) -> str:
    # milliseconds: runs queued in the same second still sort in the order they were queued
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds") if moment else ""


class JobRunner:
    def __init__(self, ctx: SimpleNamespace):
        self.ctx = ctx
        self.workers = max(1, min(8, int(os.getenv("REPORTING_JOB_WORKERS", "2") or 2)))
        self.poll = max(5, int(os.getenv("REPORTING_SCHEDULER_POLL", "20") or 20))
        self.scheduler_on = os.getenv("REPORTING_SCHEDULER", "on").strip().lower() not in ("off", "false", "0", "no")
        self.queue_poll = max(0.5, float(os.getenv("REPORTING_QUEUE_POLL", "2") or 2))
        self.executor = ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="report-job")
        self.inline = False  # tests: run jobs in the calling thread
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self._busy = 0
        self._busy_lock = threading.Lock()
        self._wake = threading.Event()
        self._local: dict[str, dict[str, Any]] = {}   # runs only this instance may make (see _queue)
        self.scheduler_held = False

    # ------------------------------------------------------------- life cycle
    def start(self) -> None:
        self._stop = threading.Event()
        try:
            self.recover()
        except Exception:  # noqa: BLE001 - a system database that is down at start is reported by monitoring
            LOG.exception("Unfinished background runs could not be checked")
        if self._worker is None:               # web instances too: they make the runs only they may make
            self._worker = threading.Thread(target=self._work_loop, name="report-queue", daemon=True)
            self._worker.start()
        if not cluster.runs_work():
            LOG.info("REPORTING_ROLE=web: background and scheduled runs wait in the shared queue for a worker")
            return
        if self.scheduler_on and self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="report-scheduler", daemon=True)
            self._thread.start()
            LOG.info("Report scheduler started (every %d s, %d workers)", self.poll, self.workers)

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self.executor.shutdown(wait=False, cancel_futures=True)
        if self.scheduler_held:
            cluster.release("scheduler")
        self._thread = self._worker = None

    def recover(self, *, grace_seconds: int = 60) -> int:
        """Runs that will never finish are marked failed: "running" on an instance that stopped (or no longer known),
        and "queued" with no queue row left (queued before this version, or lost). Runs of live instances, and runs
        still in the queue, are left alone, so a new instance starting never touches another's work."""
        from backend.app.db import entities as ent  # noqa: PLC0415
        db = ent.get_entities()
        alive = cluster.alive_ids()
        running = {row["runId"]: row for row in db.find(ent.WORK_RUNNING)}
        queued = set()
        for row in db.find(ent.WORK_QUEUE):
            if row.get("onlyOn") and row["onlyOn"] not in alive:
                db.delete(ent.WORK_QUEUE, row["runId"])     # only its stopped instance could make it
            else:
                queued.add(row["runId"])
        cutoff = _iso(_now() - timedelta(seconds=grace_seconds))
        marked = 0
        for run in store.load_runs():
            status = run.get("status")
            if status not in ("queued", "running"):
                continue
            holder = running.get(run["id"])
            if holder is not None and holder["instanceId"] in alive:
                continue
            if status == "queued" and (run["id"] in queued or (run.get("queuedAt") or "") > cutoff):
                continue                       # still waiting for a worker (or just being taken)
            if status == "running" and holder is None and (run.get("startedAt") or "") > cutoff:
                continue
            store.save_run({**run, "status": "failed", "finishedAt": _iso(_now()),
                            "error": "The server running it stopped before the run finished"})
            if holder is not None:
                db.delete(ent.WORK_RUNNING, run["id"])
            marked += 1
        if marked:
            LOG.warning("%d background runs were left unfinished by a stopped server and are marked failed", marked)
        return marked

    # ------------------------------------------------------------- the shared queue
    def _queue(self, run: dict[str, Any]) -> bool:
        """Put the run in the shared queue. False: it holds sensitive values that cannot be sealed (no
        REPORTING_SECRETS_KEY), so it is marked for this instance only (stored as the runs table stores it)."""
        from backend.app.db import entities as ent  # noqa: PLC0415
        from backend.app.security import secrets as secret_store  # noqa: PLC0415
        cipher = secret_store._cipher()
        sensitive = [name for name in run.get("_sensitive") or () if (run.get("parameters") or {}).get(name) not in (None, "")]
        only_here = bool(sensitive) and cipher is None
        if cipher is not None:
            payload = {"sealed": cipher.encrypt(json.dumps(run, default=str).encode("utf-8")).decode("ascii")}
        elif only_here:
            with self._busy_lock:
                self._local[run["id"]] = run   # the values stay in this process, never in the database
            payload = {"here": True}
        else:
            payload = {"plain": run}
        ent.get_entities().put(ent.WORK_QUEUE, {"runId": run["id"], "queuedAt": cluster.now_ms(), "queuedBy": cluster.INSTANCE_ID,
                                                "onlyOn": cluster.INSTANCE_ID if only_here else "", "payload": payload})
        return not only_here

    def _open(self, row: dict[str, Any]) -> dict[str, Any]:
        payload = row["payload"] or {}
        if payload.get("here"):
            with self._busy_lock:
                run = self._local.pop(row["runId"], None)
            if run is None:
                raise RuntimeError("The server that queued this run was restarted before it started")
            return run
        if "sealed" in payload:
            from backend.app.security import secrets as secret_store  # noqa: PLC0415
            cipher = secret_store._cipher()
            if cipher is None:
                raise RuntimeError("This run was queued sealed with REPORTING_SECRETS_KEY; set the same key on every instance")
            return json.loads(cipher.decrypt(payload["sealed"].encode("ascii")))
        return dict(payload.get("plain") or {})

    def free_places(self) -> int:
        with self._busy_lock:
            return self.workers - self._busy

    def take(self, limit: int | None = None) -> int:
        """Take queued runs (oldest first) up to the free places of this instance and start them. Returns how many."""
        from backend.app.db import entities as ent  # noqa: PLC0415
        db = ent.get_entities()
        room = self.free_places() if limit is None else limit
        if room <= 0:
            return 0
        taken = 0
        for row in db.find(ent.WORK_QUEUE, order=("queuedAt", False), limit=max(20, room * 4)):
            if taken >= room:
                break
            if row.get("onlyOn") and row["onlyOn"] != cluster.INSTANCE_ID:
                continue
            if not row.get("onlyOn") and not cluster.runs_work():
                continue                       # web: the workers make it
            if not db.delete(ent.WORK_QUEUE, row["runId"]):
                continue                       # another instance took it first
            db.put(ent.WORK_RUNNING, {"runId": row["runId"], "instanceId": cluster.INSTANCE_ID, "startedAt": cluster.now_ms()})
            try:
                run = self._open(row)
            except Exception as exc:  # noqa: BLE001 - shown on the run
                db.delete(ent.WORK_RUNNING, row["runId"])
                stored = next((r for r in store.load_runs() if r["id"] == row["runId"]), None)
                if stored:
                    store.save_run({**stored, "status": "failed", "error": str(exc)[:500], "finishedAt": _iso(_now())})
                continue
            with self._busy_lock:
                self._busy += 1
            taken += 1
            if self.inline:
                self._run_taken(run)
            else:
                self.executor.submit(self._run_taken, run)
        return taken

    def _run_taken(self, run: dict[str, Any]) -> None:
        from backend.app.db import entities as ent  # noqa: PLC0415
        try:
            job = None
            if run.get("jobId"):
                job = next((item for item in store.load_schedules() if item["id"] == run["jobId"]), None)
            self.execute(run, job)
        except Exception:  # noqa: BLE001 - execute records its own failures; this is the last guard
            LOG.exception("Background run %s failed outside the report", run.get("id"))
        finally:
            with self._busy_lock:
                self._busy -= 1
            try:
                ent.get_entities().delete(ent.WORK_RUNNING, run["id"])
            except Exception:  # noqa: BLE001
                LOG.exception("Could not clear the running mark of %s", run.get("id"))
            self._wake.set()                   # a place is free: look at the queue now

    def _work_loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self.queue_poll)
            self._wake.clear()
            if self._stop.is_set():
                return
            if self.inline:
                continue                       # tests: the calling thread takes its own runs
            try:
                self._catch_up()
                self.take()
            except Exception:  # noqa: BLE001 - the worker must keep running
                LOG.exception("Taking queued runs failed")

    def queue_stats(self) -> dict[str, Any]:
        from backend.app.db import entities as ent  # noqa: PLC0415
        db = ent.get_entities()
        return {"workers": self.workers, "busy": self.workers - self.free_places(), "queued": len(db.find(ent.WORK_QUEUE)),
                "runningEverywhere": len(db.find(ent.WORK_RUNNING)), "scheduler": self.scheduler_held}

    def _loop(self) -> None:
        last_cleanup = last_reap = 0.0
        while not self._stop.wait(self.poll):
            try:
                self._catch_up()
                self.scheduler_held = cluster.lease("scheduler", max(60, self.poll * 3))
                if not self.scheduler_held:
                    continue                   # another instance schedules
                if time.monotonic() - last_reap > 60:
                    last_reap = time.monotonic()
                    self.recover()
                self.tick()
                refresher = getattr(self.ctx, "analytics_refresher", None)
                if refresher is not None:
                    refresher.tick()                   # analytics datasets with a refresh schedule
                from backend.app import flows  # noqa: PLC0415
                flows.tick()                           # flows started by a schedule
                if time.monotonic() - last_cleanup > 3600:
                    last_cleanup = time.monotonic()
                    self.remove_old_outputs()
                    api_keys.expiry_reminders()           # keys that expire within a week: tell their owners
            except Exception:  # noqa: BLE001 - the scheduler must keep running
                LOG.exception("Scheduler tick failed")

    @staticmethod
    def remove_old_outputs(now: datetime | None = None) -> int:
        """Report files hold business data: runs older than REPORTING_OUTPUT_DAYS (default 30) are deleted with
        their files, so outputs do not pile up on the server."""
        days = max(1, int(os.getenv("REPORTING_OUTPUT_DAYS", "30") or 30))
        cutoff = _iso((now or _now()) - timedelta(days=days))
        removed = store.delete_runs(lambda run: (run.get("finishedAt") or run.get("queuedAt") or "") < cutoff)
        if removed:
            LOG.info("Removed %d report runs older than %d days (with their files)", removed, days)
        return removed

    # ------------------------------------------------------------- scheduling
    def seal_schedules(self) -> int:
        """At start-up: schedules saved before their sensitive values were kept encrypted. Returns how many changed."""
        changed = 0
        with store.LOCK:
            schedules = store.load_schedules()
            for job in schedules:
                try:
                    definition = self.ctx.reports_by_id.find(job["reportId"], job.get("folder") or None)
                except AmbiguousReport:
                    definition = None
                names = sorted(self.ctx.sensitive_parameters(definition) & set(job["parameters"])) if definition else job.get("sensitive") or []
                if names != (job.get("sensitive") or []):
                    job["sensitive"] = names
                    changed += 1
            if changed:
                store.save_schedules(schedules)
        return changed

    def tick(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Start every enabled schedule whose time has come and move it to its next time. Returns the runs."""
        now = now or _now()
        due: list[dict[str, Any]] = []
        with store.LOCK:
            schedules = store.load_schedules()
            changed = False
            for job in schedules:
                at = job.get("nextRunAt")
                if not job.get("enabled") or not at or datetime.fromisoformat(at) > now:
                    continue
                following = schedule.next_run(job["recurrence"], job["timezone"], now)
                job["nextRunAt"] = _iso(following)
                if following is None:
                    job["enabled"] = False
                changed = True
                due.append(dict(job))
            if changed:
                store.save_schedules(schedules)
        return [self.enqueue(job["reportId"], job["format"], job["parameters"], job["owner"], "scheduled", job, job.get("folder"))
                for job in due]

    def report(self, report_id: str, folder: str | None) -> Any:
        """The report of a schedule or run: <folder>/<ID>. Older records have no folder: the only report with the ID.
        Not found here: another instance may have published it a moment ago, so look at the shared revision once."""
        found = self.ctx.reports_by_id.find(report_id, folder or None)
        if found is None and self._catch_up(now=True):
            found = self.ctx.reports_by_id.find(report_id, folder or None)
        return found

    def _catch_up(self, now: bool = False) -> bool:
        """A worker gets no web requests, so it reloads the published reports itself when another instance changed them."""
        refresh = getattr(self.ctx, "refresh_if_changed", None)
        if refresh is None:
            return False
        if now:
            self.ctx.state["revision_checked"] = 0.0
        try:
            return bool(refresh())
        except Exception:  # noqa: BLE001 - a failed check must not stop a run
            LOG.warning("Checking the shared report list failed", exc_info=True)
            return False

    # ------------------------------------------------------------- running
    def enqueue(self, report_id: str, output_format: str, parameters: dict[str, str], owner: str, kind: str,
                job: dict[str, Any] | None = None, folder: str | None = None, *, wait: bool = False) -> dict[str, Any]:
        """Queue a run (wait=True: run it now in this thread and return the finished run, for flows)."""
        try:
            definition = self.report(report_id, folder)
        except AmbiguousReport:
            definition = None
        run = {
            "id": schedule.new_id("run"), "jobId": job["id"] if job else "", "jobLabel": job["label"] if job else "",
            "kind": kind, "reportId": report_id, "folder": definition.folder if definition else (folder or ""),
            "title": definition.title if definition else report_id,
            "format": output_format, "parameters": dict(parameters), "owner": owner, "status": "queued", "queuedAt": _iso(_now()),
            "startedAt": "", "finishedAt": "", "rowCount": 0, "error": "", "file": "", "size": 0, "email": "",
            # stored masked (CNIC, account numbers); the run itself uses the values given here
            "_sensitive": sorted(self.ctx.sensitive_parameters(definition)) if definition else [],
        }
        store.save_run(run)
        if wait:
            self.execute(run, job)
            return next((r for r in store.load_runs() if r["id"] == run["id"]), run)
        self._queue(run)
        if self.inline:
            self.take()
            return next((r for r in store.load_runs() if r["id"] == run["id"]), run)
        self._wake.set()                       # this instance looks at the queue now (others within REPORTING_QUEUE_POLL)
        return run

    def _quiet_report(self, run: dict[str, Any]) -> Any:
        try:
            return self.report(run["reportId"], run.get("folder"))
        except AmbiguousReport:
            return None

    def execute(self, run: dict[str, Any], job: dict[str, Any] | None = None) -> None:
        ctx = self.ctx
        started = time.monotonic()
        run = {**run, "status": "running", "startedAt": _iso(_now())}
        store.save_run(run)
        audit: dict[str, Any] = {"requestedAt": _now(), "path": f"/jobs/{run['jobId'] or run['id']}", "reportId": run["reportId"],
                                 "status": "failed", "rowCount": 0, "access": run["kind"], "format": run["format"],
                                 "GeneratedBy": run["owner"]}
        body = b""
        try:
            try:
                definition = self.report(run["reportId"], run.get("folder"))
            except AmbiguousReport as exc:
                raise ValueError(f"{exc.detail} — edit the schedule and choose the report again") from None
            owner = ctx.session_for_user(run["owner"])
            # checked again at run time: the owner may have lost the permission (or the account) since scheduling
            if definition is None or owner is None or ctx.report_level(owner, definition) < permissions.RUN:
                raise ValueError("The report is no longer published on the server, or its owner may no longer run it")
            if owner.get("apiKey") and not api_keys.folder_allowed(owner["apiKey"], ctx.report_folder(definition)):
                raise ValueError("The API key may no longer run reports in this folder")
            enabled = (definition.editor_config or {}).get("formats", ["pdf", "xlsx", "csv"])
            if run["format"] not in enabled:
                raise ValueError(f"The {run['format'].upper()} format is not enabled for this report")
            tz = ZoneInfo(job["timezone"]) if job else ZoneInfo(schedule.default_timezone())
            today = datetime.now(tz).date()
            prompted = {spec.name for spec in definition.parameters if spec.prompt}
            raw = (job or {}).get("parameters") or run.get("parameters") or {}
            pairs = [(k, str(schedule.resolve_relative(v, today))) for k, v in raw.items() if k in prompted]
            parameters, _ = validate_parameters(definition, pairs)
            audit["parameters"] = {k: v.isoformat() if isinstance(v, date) else v for k, v in parameters.items()}
            audit["connectionId"] = definition.connection_id
            name = f"{run['id']}.{run['format']}"
            rows = self._first_rows(definition, parameters, run["format"])
            if isinstance(rows, tuple):           # more than REPORT_MAX_ROWS: a big CSV / Excel written to disk
                first, rest = rows
                count = self._spool(definition, run["format"], name, chain(first, rest))
                size = spool.export_path(name).stat().st_size
                run.update({"status": "success", "rowCount": count, "file": name, "size": size, "spooled": True})
                audit.update({"status": "success", "rowCount": count})
            else:
                rows = [{key: _row_value(row, key) for key in definition.columns} for row in rows]
                body, _media = render_report_output(definition, parameters, rows, run["format"],
                                                    ctx.subreport_loader(ctx.report_allowed_for(owner), definition.folder),
                                                    ctx.dataset_loader(definition.connection_id, definition.report_id))
                store.write_output(name, body)
                run.update({"status": "success", "rowCount": len(rows), "file": name, "size": len(body)})
                audit.update({"status": "success", "rowCount": len(rows)})
        except HTTPException as exc:
            run.update({"status": "failed", "error": str(exc.detail)})
            audit["errorCode"] = str(exc.status_code)
            audit["errorMessage"] = run["error"][:500]
        except Exception as exc:  # noqa: BLE001 - every failure is recorded on the run
            LOG.warning("Job run %s (%s) failed: %s", run["id"], run["reportId"], exc)
            run.update({"status": "failed", "error": str(exc)[:500] or exc.__class__.__name__})
            audit["errorCode"] = "job_error"
            audit["errorMessage"] = run["error"]
        finally:
            run["finishedAt"] = _iso(_now())
            audit["durationMs"] = int((time.monotonic() - started) * 1000)
            by_key = run["owner"].startswith("apikey:")
            ctx.log_run_from_audit(audit, channel="api" if by_key else ("schedule" if run.get("jobId") else "server"),
                                   actor=run["owner"], actor_type="api-key" if by_key else "user",
                                   definition=self._quiet_report(run), body=body or None, run_id=run["id"])
        if job and job.get("email", {}).get("to"):
            if run.get("spooled") and run.get("size", 0) <= MAIL_ATTACH_MAX:
                body = spool.export_path(run["file"]).read_bytes()
            run["email"] = self._mail(job, run, body)
            if run["email"].startswith("not sent"):
                monitoring.note("schedule_email", f"{run['reportId']}: {run['email']}")
                self._delivery_failed(job, run, "email", "e-mail", run["email"])
        if job and job.get("deliver"):                      # SFTP / an API / a network folder
            source: Any = None
            if run["status"] == "success":
                source = spool.export_path(run["file"]) if run.get("spooled") else (body or store.read_output(run))
            run["delivered"] = delivery.deliver_run(job, run, source)
            for result in run["delivered"]:
                if not result.get("ok") and not result.get("skipped"):
                    monitoring.note("schedule_delivery", f"{run['reportId']} → {result.get('label')}: {result.get('result')}")
                    self._delivery_failed(job, run, str(result.get("type") or "target"), str(result.get("label") or ""), str(result.get("result") or ""))
        store.save_run(run, keep_for_job=job.get("keep", 10) if job else None)
        if job:
            self._record_last_run(job["id"], run)
        if run["owner"].startswith("apikey:"):
            self._notify_key(run)

    def _first_rows(self, definition: Any, parameters: dict[str, Any], output_format: str) -> Any:
        """The records of a run: first the normal run (up to REPORT_MAX_ROWS, a list for the normal, designed file).
        Only when that says "too many records" and the file is a CSV / Excel: (the first records, the rest still being
        read) for a file written to disk. Small reports never take the streaming path."""
        ctx = self.ctx
        max_rows = ctx.settings.max_rows
        try:
            return ctx.run_report_rows(definition, parameters, definition.connection_id, max_rows=max_rows, limit_rows=False)
        except HTTPException as too_many:
            if too_many.status_code != 413 or output_format not in ("csv", "xlsx") or ctx.settings.export_max_rows <= max_rows:
                raise
            try:
                stream = self._export_rows(definition, parameters)
                first = list(islice(stream, max_rows + 1))
            except MongoReadAccessError:
                raise too_many from None          # no aggregate permission: only the normal (limited) run is possible
        if len(first) <= max_rows:
            stream.close()
            return first
        LOG.info("Report %s has more than %d records: writing the %s to disk while reading", definition.report_id, max_rows,
                 output_format.upper())
        return first, stream

    def _export_rows(self, definition: Any, parameters: dict[str, Any]) -> Any:
        """The records of a big export: one query, or one query per slice of a long date range (slices.py)."""
        ctx = self.ctx
        limit = ctx.settings.export_max_rows

        def read(values: dict[str, Any]) -> Any:
            return ctx.iter_report_rows(definition, values, definition.connection_id, limit=limit)
        setting = slices.config(definition)
        rows = slices.sliced(read, parameters, setting) if setting else None
        if rows is None:
            return read(parameters)
        LOG.info("Report %s: exporting %s to %s a %s at a time", definition.report_id, parameters.get(setting["from"]),
                 parameters.get(setting["to"]), setting["size"])

        def capped() -> Any:
            try:
                yield from islice(rows, limit)
            finally:
                rows.close()
        return capped()

    @staticmethod
    def _spool(definition: Any, output_format: str, name: str, rows: Any) -> int:
        columns = list(definition.columns)
        layout = (definition.editor_config or {}).get("layout", {}) or {}
        labels = layout.get("columnLabels", {}) or {}
        plain = ({key: _row_value(row, key) for key in columns} for row in rows)
        path = spool.export_path(name)
        if output_format == "csv":
            return spool.write_csv(path, columns, labels, plain)
        return spool.write_xlsx(path, str(layout.get("title") or definition.title), columns, labels, plain)

    def _delivery_failed(self, job: dict[str, Any], run: dict[str, Any], kind: str, label: str, result: str) -> None:
        from backend.app import events  # noqa: PLC0415
        definition = self._quiet_report(run)
        events.publish("schedule.delivery.failed", {
            "scheduleId": job.get("id"), "runId": run.get("id"), "reportId": run.get("reportId"), "title": run.get("title"),
            "folder": getattr(definition, "folder", "") or "", "target": kind, "label": label, "result": result[:300]})

    @staticmethod
    def _notify_key(run: dict[str, Any]) -> None:
        """The API key that asked for this run gets its webhook call (when it has one)."""
        key = api_keys.key_for_owner(run["owner"][7:])
        if not key or not key.get("webhookUrl") or not key.get("webhookSecret"):
            return
        job = {name: run.get(name) for name in ("id", "reportId", "title", "format", "status", "rowCount", "error", "size",
                                                "queuedAt", "startedAt", "finishedAt")}
        job["downloadUrl"] = f"/api/v1/jobs/{run['id']}/file" if run.get("status") == "success" else None
        webhooks.deliver_later(key["webhookUrl"], key["webhookSecret"], "job.finished", {"job": job})

    def _mail(self, job: dict[str, Any], run: dict[str, Any], body: bytes) -> str:
        email = job["email"]
        ok = run["status"] == "success"
        subject = email.get("subject") or f"{run['title']} — {datetime.now(timezone.utc).date().isoformat()}"
        if not ok:
            subject = f"FAILED: {subject}"
        lines = [email.get("message") or f"The scheduled report \"{run['title']}\" has run.", "",
                 f"Status: {run['status']}", f"Records: {run['rowCount']}"]
        if not ok:
            lines.append(f"Error: {run['error']}")
        attachment = (f"{run['reportId']}.{run['format']}", body) if ok and body and email.get("attach", True) else None
        if ok and email.get("attach", True) and not body:
            lines.append(f"The file is too big to send by e-mail ({run.get('size', 0) // 1_048_576} MB): download it on /server, Runs.")
        try:
            mailer.send(email["to"], subject, "\n".join(lines), attachment)
            return f"sent to {len(email['to'])}"
        except Exception as exc:  # noqa: BLE001 - the report itself succeeded; the e-mail problem is shown on the run
            LOG.warning("E-mail for job %s failed: %s", job["id"], exc)
            return f"not sent: {str(exc)[:200]}"

    @staticmethod
    def _record_last_run(job_id: str, run: dict[str, Any]) -> None:
        with store.LOCK:
            schedules = store.load_schedules()
            for job in schedules:
                if job["id"] == job_id:
                    job["lastRun"] = {"runId": run["id"], "status": run["status"], "at": run["finishedAt"], "error": run["error"],
                                      "rowCount": run.get("rowCount", 0), "file": bool(run.get("file"))}
            store.save_schedules(schedules)
