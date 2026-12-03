"""The Python runner: a service of its own that runs Analytics scripts, away from the reporting service.

    python -m backend.app.analytics.pyrunner            (REPORTING_PYTHON_SPOOL = the shared job folder)

In Docker compose it is the "python-runner" container. That container has:
- no network at all;
- a read-only file system;
- no secrets in its environment;
- an unprivileged user, no capabilities, and caps on memory, CPU and processes;
- only one volume mounted: the job folder it shares with the web and worker instances.

A script there cannot reach the system database, a data adapter, the service's settings or another host, because
none of them is visible from inside.

How the service and the runner trade work (only through files, so no port is open between them):
- The service writes `<spool>/<id>.tmp/` (job.json, script.py, the input pickles), then renames it to `<id>.job`.
- A runner claims a job by renaming `<id>.job` to `<id>.run`; a rename succeeds once only, so two runners never take
  the same job.
- It runs pysandbox.py in that folder, with an empty environment and the job's limits: time, CPU, memory and output
  size.
- It writes `exit.json` last: the service waits for that file, then reads result.json / out.ndjson.
- The service writes `cancel` when it gives up waiting (its own time limit); the runner then ends the script.
- Every few seconds the runner rewrites `<spool>/.runner-<name>.json` (a heartbeat). When no runner has written one
  recently, the service does not start a script (fail-closed) and says why.
- A job folder older than an hour (its service stopped) is deleted.

    ANALYTICS_PYTHON_AT_ONCE   scripts this runner runs at the same time (default 2); more jobs wait in the folder
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

SANDBOX = Path(__file__).with_name("pysandbox.py")
BEAT_SECONDS = 3
DEAD_AFTER_SECONDS = 15
FORGET_AFTER_SECONDS = 3600
POLL_SECONDS = 0.2


# ---------------------------------------------------------------- the service's side
def spool() -> Path | None:
    value = os.getenv("REPORTING_PYTHON_SPOOL", "").strip()
    return Path(value) if value else None


def alive_runners(folder: Path) -> list[dict]:
    """The runners whose heartbeat is recent."""
    found = []
    now = time.time()
    try:
        beats = list(folder.glob(".runner-*.json"))
    except OSError:
        return []
    for beat in beats:
        try:
            info = json.loads(beat.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if now - float(info.get("at") or 0) <= DEAD_AFTER_SECONDS:
            found.append(info)
    return found


def missing(folder: Path | None) -> str:
    """"" when a runner is ready to take scripts, else why not (for the person who ran the script)."""
    if folder is None:
        return "REPORTING_PYTHON_RUNNER=service needs REPORTING_PYTHON_SPOOL (the job folder shared with the Python runner)"
    if not folder.is_dir():
        return f"The Python runner's job folder {folder} does not exist on this server"
    if not alive_runners(folder):
        return ("The Python runner is not running (no heartbeat in the job folder for "
                f"{DEAD_AFTER_SECONDS} s): the script did not run. Start the python-runner service.")
    return ""


def new_job(folder: Path) -> Path:
    """An empty folder for one job, not yet visible to the runner (it takes only *.job)."""
    job = folder / f"{secrets.token_hex(12)}.tmp"
    job.mkdir(mode=0o777)
    os.chmod(job, 0o777)                    # the runner's unprivileged user writes the result here
    return job


def submit_and_wait(job: Path, timeout: float) -> tuple[Path, dict]:
    """Hand the job to a runner and wait for it. Returns (the folder with its result, exit.json).
    Raises TimeoutError when it did not end in time (after asking the runner to stop it)."""
    for item in job.iterdir():
        os.chmod(item, 0o666)
    waiting = job.with_suffix(".job")
    running = job.with_suffix(".run")
    os.replace(job, waiting)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        done = running / "exit.json"
        if done.exists():
            try:
                return running, json.loads(done.read_text(encoding="utf-8"))
            except ValueError:
                pass                       # being written: read it again
        time.sleep(POLL_SECONDS)
    try:                                    # not taken yet: take it back, so no runner starts it any more
        os.replace(waiting, job)
        shutil.rmtree(job, ignore_errors=True)
    except OSError:                         # a runner has it: ask it to stop the script
        try:
            (running / "cancel").write_text("time limit", encoding="utf-8")
        except OSError:
            pass
    raise TimeoutError


def forget(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------- the runner's side
class Runner:
    def __init__(self, folder: Path, at_once: int, name: str = ""):
        self.folder = folder
        self.at_once = max(1, at_once)
        self.name = name or f"{os.uname().nodename if hasattr(os, 'uname') else 'runner'}-{os.getpid()}"
        self.busy: set[str] = set()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.ran = 0

    def beat(self) -> None:
        info = {"name": self.name, "at": time.time(), "atOnce": self.at_once, "busy": len(self.busy), "ran": self.ran}
        target = self.folder / f".runner-{self.name}.json"
        temporary = target.with_suffix(".tmp-beat")
        temporary.write_text(json.dumps(info), encoding="utf-8")
        os.replace(temporary, target)

    def sweep(self) -> None:
        """Delete job folders left behind by a service that stopped (older than an hour)."""
        now = time.time()
        for item in self.folder.iterdir():
            if item.name.startswith(".") or item.name in self.busy:
                continue
            try:
                if now - item.stat().st_mtime > FORGET_AFTER_SECONDS:
                    shutil.rmtree(item, ignore_errors=True)
            except OSError:
                pass

    def claim(self) -> Path | None:
        with self.lock:
            if len(self.busy) >= self.at_once:
                return None
            for waiting in sorted(self.folder.glob("*.job"), key=lambda p: p.stat().st_mtime if p.exists() else 0):
                running = waiting.with_suffix(".run")
                try:
                    os.replace(waiting, running)
                except OSError:
                    continue                # another runner took it, or the service took it back
                self.busy.add(running.name)
                return running
        return None

    def run_one(self, work: Path) -> None:
        started = time.monotonic()
        result = {"exitCode": None, "seconds": 0.0, "stoppedBy": "", "stderr": ""}
        try:
            job = json.loads((work / "job.json").read_text(encoding="utf-8"))
            timeout = float(job.get("timeoutSeconds") or 120)
            command = [sys.executable, "-I", "-X", "utf8", str(SANDBOX), str(work)]
            threads = str(job.get("threads") or 1)
            environment = {"PATH": str(Path(sys.executable).parent), "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0",
                           "OMP_NUM_THREADS": threads, "OPENBLAS_NUM_THREADS": threads, "MKL_NUM_THREADS": threads,
                           "LOKY_MAX_CPU_COUNT": threads}
            for name in ("SYSTEMROOT", "SystemRoot", "WINDIR"):
                if name in os.environ:
                    environment[name] = os.environ[name]
            process = subprocess.Popen(command, cwd=work, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            errors: list[bytes] = []
            reader = threading.Thread(target=lambda: errors.append(process.stderr.read(200_000)), daemon=True)
            reader.start()
            while process.poll() is None:
                if (work / "cancel").exists() or not work.exists():     # the service gave up (or took the folder away)
                    result["stoppedBy"] = "cancel"
                elif time.monotonic() - started > timeout:
                    result["stoppedBy"] = "time"
                elif self.stop.is_set():
                    result["stoppedBy"] = "runner stopping"
                if result["stoppedBy"]:
                    process.kill()
                    break
                time.sleep(POLL_SECONDS)
            process.wait()
            reader.join(5)
            result["exitCode"] = process.returncode
            result["stderr"] = b"".join(errors).decode("utf-8", "replace")[-4000:]
        except Exception as exc:  # noqa: BLE001 - the service must hear back, whatever happened
            result["stderr"] = f"The runner could not run the job: {type(exc).__name__}: {exc}"[:4000]
        result["seconds"] = round(time.monotonic() - started, 3)
        try:
            temporary = work / "exit.json.tmp"
            temporary.write_text(json.dumps(result), encoding="utf-8")
            os.replace(temporary, work / "exit.json")
        except OSError:
            pass                            # the service took the folder away (it gave up waiting)
        with self.lock:
            self.busy.discard(work.name)
            self.ran += 1

    def serve(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        last_beat = last_sweep = 0.0
        print(f"Python runner {self.name}: {self.at_once} script(s) at once, jobs in {self.folder}", flush=True)
        while not self.stop.is_set():
            now = time.monotonic()
            if now - last_beat >= BEAT_SECONDS:
                try:
                    self.beat()
                except OSError as exc:
                    print(f"heartbeat failed: {exc}", flush=True)
                last_beat = now
            if now - last_sweep >= 60:
                self.sweep()
                last_sweep = now
            job = self.claim()
            if job is not None:
                threading.Thread(target=self.run_one, args=(job,), daemon=True).start()
                continue
            self.stop.wait(POLL_SECONDS)
        try:
            (self.folder / f".runner-{self.name}.json").unlink()
        except OSError:
            pass


def main() -> int:
    folder = spool()
    if folder is None:
        print("Set REPORTING_PYTHON_SPOOL to the job folder shared with the reporting service", file=sys.stderr)
        return 2
    try:
        at_once = max(1, min(64, int(os.getenv("ANALYTICS_PYTHON_AT_ONCE", "2"))))
    except ValueError:
        at_once = 2
    runner = Runner(folder, at_once, os.getenv("REPORTING_PYTHON_RUNNER_NAME", "").strip())
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, lambda *_: runner.stop.set())
        except (ValueError, OSError):
            pass
    runner.serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
