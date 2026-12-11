"""Python scripts in Analytics: clean, reshape or model datasets with pandas, scikit-learn and scipy.

A script reads one to five datasets (`df`, `dfs["name"]`) and leaves a DataFrame in `result`. It can be tried
(run → the first rows, the printed output) or saved as a dataset of its own (sourceKind "python"): refreshing that
dataset runs the script again on the current data of its inputs, so it can be scheduled like any other dataset.

Each run is a separate Python process (pysandbox.py) with an empty environment, its own temporary folder, a time
limit and a memory limit; it never sees the service's settings or files. Only accounts with the Analytics and the
Python right may run scripts (routers/analytics.py), and every run is in the audit trail.

    ANALYTICS_PYTHON_TIMEOUT_SECONDS   a script is stopped after this (default 120)
    ANALYTICS_PYTHON_MEMORY_MB         memory one script may use (default 2048; 0 = no limit). A limit that cannot be
                                       set stops the script (fail-closed)
    ANALYTICS_PYTHON_MAX_ROWS          most rows a script reads from one dataset and returns (default 1,000,000)
    ANALYTICS_PYTHON_CPU_SECONDS       CPU time of one script (default: the time limit; 0 = none)
    ANALYTICS_PYTHON_MAX_OUTPUT_MB     the largest result one script may write (default 512; 0 = none)
    ANALYTICS_PYTHON_AT_ONCE           scripts running at the same time here (default 2); more wait for a place
    REPORTING_PYTHON_REQUIRE_ISOLATION on: never a plain child process, and no script while no runner answers
    REPORTING_PYTHON_RUNNER            process (default): a guarded child process (pysandbox.py)
                                       service: the python-runner service (pyrunner.py; REPORTING_PYTHON_SPOOL is the
                                                job folder both see). Docker compose uses it
                                       docker: every script in a container of its own (the strongest)
                                       bwrap: Linux, bubblewrap: no network, no other processes, only Python's own
                                              folders and the work folder visible (nothing of the service's files)
                                       off: Python scripts are switched off on this server
    REPORTING_PYTHON_IMAGE             the image for docker (Python with pandas, numpy, scikit-learn, scipy; the
                                       service's own image works). The work folder is mounted; nothing else is
    REPORTING_PYTHON_DOCKER            the docker command (default "docker"; e.g. podman)
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from backend.app.analytics import settings
from backend.app.connectors import tempfiles
from backend.app.logs import LOG

SANDBOX = Path(__file__).with_name("pysandbox.py")
CONNECTION, LANGUAGE = "python", "pandas"        # what a Python dataset has as its data adapter and query language
MAX_SCRIPT = 100_000
MAX_INPUTS = 5
PRELOAD = ("sklearn", "sklearn.preprocessing", "sklearn.impute", "sklearn.cluster", "sklearn.linear_model", "sklearn.ensemble",
           "sklearn.model_selection", "sklearn.metrics", "sklearn.decomposition", "scipy", "scipy.stats", "scipy.signal",
           "scipy.interpolate", "statistics", "re", "datetime", "math", "json", "collections", "itertools")
EXAMPLE = '''# df = the first dataset, dfs["Name"] = any of them. pd = pandas, np = numpy.
# Leave the cleaned data in `result`; it becomes a new dataset when you save.
result = (
    df.drop_duplicates()
      .dropna(how="all")
)
print(result.shape, "rows x columns")
'''


def timeout_seconds() -> int:
    return settings._int("ANALYTICS_PYTHON_TIMEOUT_SECONDS", 120, 5, 3600)


def memory_mb() -> int:
    return settings._int("ANALYTICS_PYTHON_MEMORY_MB", 2048, 0, 262_144)


def max_rows() -> int:
    return settings._int("ANALYTICS_PYTHON_MAX_ROWS", 1_000_000, 10, 50_000_000)


def cpu_seconds() -> int:
    """CPU time one script may use (0 = no CPU limit; the time limit still applies). Default: the time limit."""
    return settings._int("ANALYTICS_PYTHON_CPU_SECONDS", timeout_seconds(), 0, 36_000)


def max_output_mb() -> int:
    """The largest result one script may write (0 = no limit)."""
    return settings._int("ANALYTICS_PYTHON_MAX_OUTPUT_MB", 512, 0, 100_000)


def at_once() -> int:
    """Scripts this instance runs at the same time; more wait (up to the time limit) for a place."""
    return settings._int("ANALYTICS_PYTHON_AT_ONCE", 2, 1, 64)


def require_isolation() -> bool:
    """On: a script runs only away from the service (service, docker or bwrap), never as a plain child process."""
    return os.getenv("REPORTING_PYTHON_REQUIRE_ISOLATION", "").strip().lower() in ("1", "true", "yes", "on")


_PLACES: threading.BoundedSemaphore | None = None
_PLACES_SIZE = 0
_PLACES_LOCK = threading.Lock()


def _places() -> threading.BoundedSemaphore:
    global _PLACES, _PLACES_SIZE
    with _PLACES_LOCK:
        if _PLACES is None or _PLACES_SIZE != at_once():
            _PLACES_SIZE = at_once()
            _PLACES = threading.BoundedSemaphore(_PLACES_SIZE)
        return _PLACES


def available() -> str:
    """"" when scripts can run here, else why not (switched off, a package is missing)."""
    try:
        kind = runner()
        if kind == "off":
            return "Python scripts are switched off on this server (REPORTING_PYTHON_RUNNER=off)"
    except ValueError as exc:
        return str(exc)
    if kind == "process" and require_isolation():
        return ("Python scripts must run away from the service here (REPORTING_PYTHON_REQUIRE_ISOLATION), but "
                "REPORTING_PYTHON_RUNNER is process: set it to service, docker or bwrap")
    if kind == "service":
        from backend.app.analytics import pyrunner  # noqa: PLC0415
        problem = pyrunner.missing(pyrunner.spool())
        if problem:
            return problem
    try:
        import pandas  # noqa: F401, PLC0415
    except ImportError:
        return "pandas is not installed on this server (pip install -r requirements.txt)"
    return ""


def clean_source(payload: dict[str, Any], find: Callable[[str], dict[str, Any] | None], own_id: str = "") -> dict[str, Any]:
    """The source of a Python dataset: the script and its input datasets (IDs, 1–5, not itself)."""
    script = payload.get("script")
    if not isinstance(script, str) or not script.strip():
        raise ValueError("Write the Python script")
    if len(script) > MAX_SCRIPT:
        raise ValueError(f"The script is longer than {MAX_SCRIPT:,} characters")
    inputs = payload.get("inputs")
    if not isinstance(inputs, list) or not inputs:
        raise ValueError("Choose the dataset(s) the script reads")
    if len(inputs) > MAX_INPUTS:
        raise ValueError(f"A script reads at most {MAX_INPUTS} datasets")
    clean: list[str] = []
    for value in inputs:
        dataset_id = str(value or "")
        item = find(dataset_id)
        if item is None:
            raise ValueError(f"Dataset {dataset_id or '(empty)'} not found")
        if own_id and (dataset_id == own_id or own_id in depends_on(item, find)):
            raise ValueError(f"“{item.get('name')}” is made from this dataset; a script cannot read its own result")
        if dataset_id not in clean:
            clean.append(dataset_id)
    return {"sourceKind": "python", "script": script.replace("\r\n", "\n"), "inputs": clean}


def depends_on(item: dict[str, Any], find: Callable[[str], dict[str, Any] | None], depth: int = 0) -> set[str]:
    """Every dataset a Python dataset is made from (its inputs, theirs, …)."""
    if item.get("sourceKind") not in ("python", "pipeline") or depth > 10:
        return set()
    found: set[str] = set()
    for dataset_id in item.get("inputs") or []:
        found.add(dataset_id)
        parent = find(dataset_id)
        if parent is not None:
            found |= depends_on(parent, find, depth + 1)
    return found


def runner() -> str:
    value = os.getenv("REPORTING_PYTHON_RUNNER", "process").strip().lower() or "process"
    if value not in ("process", "service", "docker", "bwrap", "off"):
        raise ValueError("REPORTING_PYTHON_RUNNER must be process, service, docker, bwrap or off")
    return value


def isolation() -> dict[str, str]:
    """How scripts are kept apart here, in words for Admin (and the service log)."""
    kinds = {"process": "a guarded child process (no network, no programs, only its own folder; not a container)",
             "service": "the Python runner service (its own container: no network, read-only, no secrets, capped)",
             "docker": "a container per script (no network, read-only, memory and CPU caps, no privileges)",
             "bwrap": "a bubblewrap sandbox per script (no network, no other processes, only Python and its own folder)",
             "off": "switched off"}
    try:
        kind = runner()
    except ValueError as exc:
        return {"runner": "invalid", "text": str(exc)}
    return {"runner": kind, "text": kinds[kind]}


def bwrap_command(work: Path) -> list[str]:
    """One script in a bubblewrap sandbox (Linux): new namespaces for everything (no network), a new session, ends with
    the service; read-only system and Python folders, the work folder writable, nothing else of the server visible
    (not the service's folder, its .env or data)."""
    command = [os.getenv("REPORTING_PYTHON_BWRAP", "bwrap").strip() or "bwrap", "--unshare-all", "--die-with-parent",
               "--new-session", "--clearenv", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for folder in ("/usr", "/lib", "/lib64", "/bin", "/etc/ld.so.cache", "/etc/localtime"):
        command += ["--ro-bind-try", folder, folder]
    python_folders = {sys.prefix, sys.base_prefix, sys.exec_prefix, str(Path(sys.executable).resolve().parent.parent)}
    python_folders |= {item for item in sys.path if item and ("site-packages" in item or "dist-packages" in item)}
    for folder in sorted(python_folders):
        if folder and Path(folder).is_dir() and not str(folder).startswith(("/usr/", "/lib")):
            command += ["--ro-bind", folder, folder]
    command += ["--ro-bind", str(SANDBOX), "/sandbox/pysandbox.py", "--bind", str(work), str(work), "--chdir", str(work)]
    for key, value in _environment().items():
        command += ["--setenv", key, value]
    return [*command, sys.executable, "-I", "-X", "utf8", "/sandbox/pysandbox.py", str(work)]


def docker_command(work: Path, name: str) -> list[str]:
    """One script in a container of its own: no network, a read-only file system except the work folder, memory and
    CPU caps, no extra privileges, an unprivileged user. Only the work folder and the sandbox program are mounted."""
    image = os.getenv("REPORTING_PYTHON_IMAGE", "").strip()
    if not image:
        raise ValueError("REPORTING_PYTHON_RUNNER=docker needs REPORTING_PYTHON_IMAGE (an image with Python, pandas, numpy, "
                         "scikit-learn and scipy, e.g. the service's own image)")
    megabytes, threads = memory_mb(), str(settings.threads())
    command = [os.getenv("REPORTING_PYTHON_DOCKER", "docker").strip() or "docker", "run", "--rm", "--name", name,
               "--network", "none", "--read-only", "--tmpfs", "/tmp:rw,size=64m", "--pids-limit", "64",
               "--cpus", threads, "--security-opt", "no-new-privileges", "--cap-drop", "ALL", "--user", "65534:65534",
               "--ulimit", "nofile=256:256", "--ulimit", "core=0:0",
               "-v", f"{work}:/work:rw", "-v", f"{SANDBOX}:/sandbox/pysandbox.py:ro", "-w", "/work"]
    if megabytes:
        command += ["--memory", f"{megabytes}m", "--memory-swap", f"{megabytes}m"]
    for key, value in {"PYTHONIOENCODING": "utf-8", "OMP_NUM_THREADS": threads, "OPENBLAS_NUM_THREADS": threads,
                       "MKL_NUM_THREADS": threads, "LOKY_MAX_CPU_COUNT": threads, "PYTHONHASHSEED": "0"}.items():
        command += ["-e", f"{key}={value}"]
    return [*command, image, "python", "-I", "-X", "utf8", "/sandbox/pysandbox.py", "/work"]


def _environment() -> dict[str, str]:
    """An almost empty environment: nothing of the service's (passwords, keys, connection strings) is passed on."""
    keep = {name: os.environ[name] for name in ("SYSTEMROOT", "SystemRoot", "WINDIR", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
            if name in os.environ}
    threads = str(settings.threads())
    return {**keep, "PATH": str(Path(sys.executable).parent), "PYTHONIOENCODING": "utf-8", "OMP_NUM_THREADS": threads,
            "OPENBLAS_NUM_THREADS": threads, "MKL_NUM_THREADS": threads, "LOKY_MAX_CPU_COUNT": threads, "PYTHONHASHSEED": "0"}


def _load_frame(dataset: dict[str, Any], limit: int) -> Any:
    from backend.app.analytics import importer  # noqa: PLC0415
    path = importer.file_path(dataset.get("file") or "")
    if path is None or not path.exists():
        raise ValueError(f"The dataset “{dataset.get('name')}” has no data yet: refresh it first")
    con = importer.connect()
    try:
        frame = con.execute(f"SELECT * FROM read_parquet({importer.quote_path(path)}) LIMIT {limit + 1}").df()
    finally:
        con.close()
    if len(frame) > limit:
        raise ValueError(f"“{dataset.get('name')}” has more than {limit:,} rows (ANALYTICS_PYTHON_MAX_ROWS); "
                         "make a smaller dataset for the script")
    return frame


def execute(script: str, frames: list[dict[str, Any]], work: Path) -> dict[str, Any]:
    """Run a script in `work` (an empty folder) on pandas DataFrames ({"name", "id", "frame"}).

    Returns {"ok", "error", "output", "notes", "produced" (the NDJSON result or None), "dates" (its date columns),
    "durationMs"}. Raises ValueError when it ran out of time. Pipelines (pipeline.py) use this for their Python steps."""
    missing = available()
    if missing:
        raise ValueError(missing)
    started = time.monotonic()
    places = _places()
    if not places.acquire(timeout=timeout_seconds()):
        raise ValueError(f"{at_once()} script(s) are already running on this server (ANALYTICS_PYTHON_AT_ONCE); try again "
                         "when one has finished")
    try:
        return _execute(script, frames, work, started)
    finally:
        places.release()


def _execute(script: str, frames: list[dict[str, Any]], work: Path, started: float) -> dict[str, Any]:
    kind = runner()
    target = work
    if kind == "service":
        from backend.app.analytics import pyrunner  # noqa: PLC0415
        target = pyrunner.new_job(pyrunner.spool())        # written straight into the shared job folder
    try:
        return _run_in(script, frames, work, target, kind, started)
    finally:
        if target is not work:
            from backend.app.analytics import pyrunner  # noqa: PLC0415
            for suffix in (".tmp", ".job", ".run"):
                pyrunner.forget(target.with_suffix(suffix))


def _run_in(script: str, frames: list[dict[str, Any]], work: Path, target: Path, kind: str, started: float) -> dict[str, Any]:
    limit = max_rows()
    files = []
    for index, item in enumerate(frames):
        if len(item["frame"]) > limit:
            raise ValueError(f"“{item['name']}” has more than {limit:,} rows (ANALYTICS_PYTHON_MAX_ROWS)")
        name = f"in{index}.pkl"
        item["frame"].to_pickle(target / name)
        files.append({"file": name, "name": str(item["name"]), "id": str(item["id"])})
    (target / "script.py").write_text(script, encoding="utf-8")
    in_container = kind == "docker"
    # in a container per script the memory cap is the container's (--memory); the program inside does not set its own.
    # The service runner runs several scripts in one container, so each still gets its own memory cap.
    output_bytes = max_output_mb() * 1024 * 1024
    (target / "job.json").write_text(json.dumps({
        "inputs": files, "maxRows": limit, "memoryMb": 0 if kind == "docker" else memory_mb(), "preload": list(PRELOAD),
        "cpuSeconds": cpu_seconds(), "maxOutputBytes": output_bytes, "timeoutSeconds": timeout_seconds(),
        "threads": settings.threads()}), encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    name = f"rs-py-{os.getpid()}-{int(time.time() * 1000)}"
    if kind == "service":
        from backend.app.analytics import pyrunner  # noqa: PLC0415
        try:
            finished, ended = pyrunner.submit_and_wait(target, timeout_seconds() + 30)
        except TimeoutError:
            raise ValueError(f"The script ran longer than {timeout_seconds()} s (ANALYTICS_PYTHON_TIMEOUT_SECONDS) and was "
                             "stopped") from None
        if ended.get("stoppedBy") == "time":
            raise ValueError(f"The script ran longer than {timeout_seconds()} s (ANALYTICS_PYTHON_TIMEOUT_SECONDS) and was "
                             "stopped")
        for name in ("result.json", "out.ndjson"):          # the result comes back to the service's own folder
            if (finished / name).exists():
                shutil.move(str(finished / name), str(work / name))
        process = subprocess.CompletedProcess([], ended.get("exitCode") or 0, b"",
                                              str(ended.get("stderr") or "").encode("utf-8"))
        return _report(work, process, started)
    if in_container:
        os.chmod(work, 0o777)                            # the container's unprivileged user writes the result here
        for item in work.iterdir():
            os.chmod(item, 0o644)
        command, environment = docker_command(work, name), {**os.environ}
    elif kind == "bwrap":
        command, environment = bwrap_command(work), _environment()
    else:
        command, environment = [sys.executable, "-I", "-X", "utf8", str(SANDBOX), str(work)], _environment()
    try:
        process = subprocess.run(command, cwd=work, env=environment, stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=timeout_seconds(), creationflags=flags)
    except subprocess.TimeoutExpired:
        if in_container:                                 # the docker command ended; the container must end too
            subprocess.run([command[0], "kill", name], capture_output=True, timeout=30, creationflags=flags, check=False)
        raise ValueError(f"The script ran longer than {timeout_seconds()} s (ANALYTICS_PYTHON_TIMEOUT_SECONDS) and was stopped") from None
    except FileNotFoundError:
        raise ValueError(f"REPORTING_PYTHON_RUNNER={kind}: the command {command[0]!r} was not found on this server") from None
    return _report(work, process, started)


def _out_of_cpu_time(process: subprocess.CompletedProcess, started: float) -> bool:
    """Linux ended the script at its CPU limit (RLIMIT_CPU: SIGXCPU, then SIGKILL one second later). A busy script reaches
    that limit (by default the time limit) about when the clock does, so it is the same stop as the time limit."""
    if os.name == "nt" or not cpu_seconds():
        return False
    code = process.returncode
    return code == -getattr(signal, "SIGXCPU", 24) or (code == -signal.SIGKILL and time.monotonic() - started >= cpu_seconds())


def _report(work: Path, process: subprocess.CompletedProcess, started: float) -> dict[str, Any]:
    if _out_of_cpu_time(process, started) and cpu_seconds() >= timeout_seconds():
        # the CPU limit is the time limit (the default): the same stop and message as the clock (a lower own CPU limit
        # is reported below, as a script that stopped without a result)
        raise ValueError(f"The script ran longer than {timeout_seconds()} s (ANALYTICS_PYTHON_TIMEOUT_SECONDS) and was stopped")
    report_file, produced = work / "result.json", work / "out.ndjson"
    for item in (report_file, produced):
        # A link instead of a file would make the service read one of ITS OWN files as the script's answer (a script that
        # got around the guard of pysandbox.py, inside its container, could leave one): never followed
        if item.is_symlink() or (item.exists() and (not item.is_file() or item.stat().st_nlink > 1)):
            LOG.warning("Analytics script left a link instead of a result file (%s): refused", item.name)
            return {"ok": False, "error": "The script did not leave an ordinary result file", "output": "", "notes": [],
                    "produced": None, "dates": [], "durationMs": _ms(started)}
    if not report_file.exists() or report_file.stat().st_size > 2_000_000:
        detail = process.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] if process.stderr else []
        if process.returncode and not detail:
            detail = [f"exit code {process.returncode}; it may have used more than {memory_mb()} MB of memory "
                      f"or {cpu_seconds()} s of CPU time"]
        LOG.warning("Analytics script ended without a report: %s", " ".join(detail)[:300])
        return {"ok": False, "error": f"The script stopped without a result ({' '.join(detail)[:300] or 'no report'})",
                "output": "", "notes": [], "produced": None, "dates": [], "durationMs": _ms(started)}
    report = json.loads(report_file.read_text(encoding="utf-8"))
    result = {"ok": bool(report.get("ok")), "error": str(report.get("error") or "")[:4000],
              "output": str(report.get("output") or "")[:70_000], "notes": [str(n)[:200] for n in report.get("notes") or []][:5],
              "produced": produced if produced.exists() else None,
              "dates": [name for name, kind in (report.get("dtypes") or {}).items() if str(kind).startswith("datetime64")],
              "durationMs": _ms(started)}
    if result["ok"] and result["produced"] is None:
        result.update({"ok": False, "error": "The script did not leave a result"})
    cap = max_output_mb() * 1024 * 1024
    if result["produced"] is not None and cap and result["produced"].stat().st_size > cap:   # checked here too
        result.update({"ok": False, "produced": None,
                       "error": f"The result is larger than {max_output_mb()} MB (ANALYTICS_PYTHON_MAX_OUTPUT_MB)"})
    return result


def run(script: str, inputs: list[dict[str, Any]], *, output: Path | None = None, preview_rows: int = 50) -> dict[str, Any]:
    """Run a script on the input datasets (records with a Parquet file).

    Returns {"ok", "error", "output", "notes", "columns", "rowCount", "rows" (the first preview_rows), "durationMs"}.
    With `output`, a successful result is also written there as a Parquet file. Raises ValueError when it cannot start
    (no data, too many rows) or ran out of time."""
    missing = available()
    if missing:
        raise ValueError(missing)
    started = time.monotonic()
    work = Path(tempfiles.make_folder("rs-py-"))
    try:
        frames = [{"name": str(item.get("name") or item["id"]), "id": item["id"], "frame": _load_frame(item, max_rows())}
                  for item in inputs]
        report = execute(script, frames, work)
        result = {**{k: report[k] for k in ("ok", "error", "output", "notes")}, "columns": [], "rowCount": 0, "rows": []}
        if report["ok"]:
            result.update(_read_result(report["produced"], output, preview_rows, report["dates"]))
        result["durationMs"] = _ms(started)
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def ndjson_source(con: Any, produced: Path, dates: list[str] | None = None) -> str:
    """A FROM part that reads a script's NDJSON output with DuckDB (types detected again; pandas dates are ISO text,
    so they are made dates again)."""
    from backend.app.analytics import importer  # noqa: PLC0415
    source = (f"read_json({importer.quote_path(produced)}, format='newline_delimited', union_by_name=true, sample_size=-1, "
              "maximum_object_size=67108864)")
    known = {row[0] for row in con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()}
    stamps = [name for name in dates or [] if name in known]
    if stamps:
        quoted = lambda name: '"' + name.replace('"', '""') + '"'  # noqa: E731
        source = f"(SELECT * REPLACE ({', '.join(f'TRY_CAST({quoted(n)} AS TIMESTAMP) AS {quoted(n)}' for n in stamps)}) FROM {source})"
    return source


def _read_result(produced: Path, output: Path | None, preview_rows: int, dates: list[str] | None = None) -> dict[str, Any]:
    """The script's NDJSON output read by DuckDB (types detected again: numbers, dates, text): the first rows and,
    when saving, a Parquet file."""
    from backend.app.analytics import importer  # noqa: PLC0415
    if produced.stat().st_size == 0:
        return {"columns": [], "rowCount": 0, "rows": []}
    con = importer.connect()
    try:
        source = ndjson_source(con, produced, dates)
        count = int(con.execute(f"SELECT count(*) FROM {source}").fetchone()[0])
        cursor = con.execute(f"SELECT * FROM {source} LIMIT {int(preview_rows)}")
        columns = [item[0] for item in cursor.description]
        rows = [[importer.plain(value) for value in row] for row in cursor.fetchall()]
        if output is not None and count:
            part = output.with_suffix(".parquet.part")
            con.execute(f"COPY (SELECT * FROM {source}) TO {importer.quote_path(part)} (FORMAT parquet, COMPRESSION zstd)")
            part.replace(output)
    finally:
        con.close()
    return {"columns": columns, "rowCount": count, "rows": rows}


def run_import(dataset: dict[str, Any], find: Callable[[str], dict[str, Any] | None]) -> dict[str, Any]:
    """Refresh a Python dataset: run its script on the current data of its inputs (the importer's result shape)."""
    import secrets  # noqa: PLC0415

    from backend.app.analytics import importer  # noqa: PLC0415
    started = time.monotonic()
    inputs = []
    for dataset_id in dataset.get("inputs") or []:
        item = find(dataset_id)
        if item is None:
            raise ValueError(f"An input dataset ({dataset_id}) was deleted; choose the inputs again")
        inputs.append(item)
    name = f"{dataset['id']}-{secrets.token_hex(4)}.parquet"
    target = settings.directory() / name
    result = run(str(dataset.get("querySource") or ""), inputs, output=target, preview_rows=0)
    if not result["ok"]:
        raise ValueError(f"The script failed: {result['error'][:400]}")
    if not result["rowCount"]:
        return {"file": "", "rowCount": 0, "sizeBytes": 0, "columns": [], "durationMs": _ms(started)}
    columns = importer.merge_columns(importer.describe(target), dataset.get("columns") or [])
    return {"file": name, "rowCount": result["rowCount"], "sizeBytes": target.stat().st_size, "columns": columns,
            "durationMs": _ms(started)}
