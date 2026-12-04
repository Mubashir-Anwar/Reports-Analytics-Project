"""Analytics Python scripts away from the service.

These tests cover:
- the Python runner service (a shared job folder and a heartbeat);
- fail-closed when the runner or the isolation is missing;
- the limits every runner has: time, CPU time, output size and scripts at once;
- a crash, and cleanup afterwards."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

pd = pytest.importorskip("pandas")

from backend.app.analytics import pyrunner, pyscript  # noqa: E402

FRAME = [{"name": "Sales", "id": "ds_000000000001", "frame": pd.DataFrame({"Amount": [1, 2, 3]})}]


def _run(script: str, work: Path) -> dict:
    work.mkdir(exist_ok=True)
    return pyscript.execute(script, [dict(item) for item in FRAME], work)


@pytest.fixture()
def runner_service(tmp_path, monkeypatch):
    """A Python runner on a job folder of its own, and the service set to use it."""
    folder = tmp_path / "spool"
    folder.mkdir()
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "service")
    monkeypatch.setenv("REPORTING_PYTHON_SPOOL", str(folder))
    runner = pyrunner.Runner(folder, 2, "test-runner")
    thread = threading.Thread(target=runner.serve, daemon=True)
    thread.start()
    for _ in range(50):
        if pyrunner.alive_runners(folder):
            break
        time.sleep(0.1)
    yield runner
    runner.stop.set()
    thread.join(10)


def _jobs_left(runner) -> list[str]:
    return sorted(p.name for p in runner.folder.iterdir() if not p.name.startswith("."))


def test_the_runner_service_runs_a_script_and_leaves_nothing_behind(runner_service, tmp_path):
    result = _run("result = df.assign(Double=df.Amount * 2)\nprint('rows', len(result))", tmp_path / "w1")
    assert result["ok"], result["error"]
    assert "rows 3" in result["output"]
    assert pd.read_json(result["produced"], lines=True)["Double"].tolist() == [2, 4, 6]
    assert _jobs_left(runner_service) == [] and runner_service.ran == 1


def test_no_runner_means_no_script(tmp_path, monkeypatch):
    folder = tmp_path / "spool"
    folder.mkdir()
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "service")
    monkeypatch.setenv("REPORTING_PYTHON_SPOOL", str(folder))
    assert "not running" in pyscript.available()
    with pytest.raises(ValueError, match="not running"):
        _run("result = df", tmp_path / "w")
    old = folder / ".runner-gone.json"                     # a heartbeat from a runner that stopped long ago
    old.write_text('{"name": "gone", "at": 1}', encoding="utf-8")
    assert "not running" in pyscript.available()


def test_isolation_can_be_required(monkeypatch):
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "process")
    monkeypatch.setenv("REPORTING_PYTHON_REQUIRE_ISOLATION", "1")
    assert "REQUIRE_ISOLATION" in pyscript.available()
    monkeypatch.setenv("REPORTING_PYTHON_REQUIRE_ISOLATION", "0")
    assert pyscript.available() == ""


def test_a_script_past_the_time_limit_is_stopped_and_cleaned_up(runner_service, tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYTICS_PYTHON_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("ANALYTICS_PYTHON_CPU_SECONDS", "0")
    started = time.monotonic()
    with pytest.raises(ValueError, match="longer than 5 s"):
        _run("while True:\n    pass", tmp_path / "w")
    assert time.monotonic() - started < 40
    for _ in range(50):                                     # the runner has let the script go
        if not runner_service.busy:
            break
        time.sleep(0.1)
    assert not runner_service.busy and _jobs_left(runner_service) == []


def test_a_crashing_script_is_reported_not_hung(runner_service, tmp_path):
    result = _run("import os\nos._exit(9)", tmp_path / "w")
    assert not result["ok"] and "without a result" in result["error"]
    assert _jobs_left(runner_service) == []


def test_the_cpu_limit_ends_a_busy_script(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "process")
    monkeypatch.setenv("ANALYTICS_PYTHON_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("ANALYTICS_PYTHON_CPU_SECONDS", "2")
    started = time.monotonic()
    result = _run("while True:\n    pass", tmp_path / "w")
    assert not result["ok"] and "CPU" in result["error"]
    assert time.monotonic() - started < 40                  # ended by the CPU limit, long before the time limit


def test_a_result_larger_than_the_limit_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "process")
    monkeypatch.setenv("ANALYTICS_PYTHON_MAX_OUTPUT_MB", "1")
    result = _run("result = pd.DataFrame({'text': ['x' * 200] * 20000})", tmp_path / "w")
    assert not result["ok"] and "larger than 1 MB" in result["error"]
    assert not (tmp_path / "w" / "out.ndjson").exists()


def test_scripts_at_once_are_limited(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "process")
    monkeypatch.setenv("ANALYTICS_PYTHON_AT_ONCE", "1")
    monkeypatch.setenv("ANALYTICS_PYTHON_TIMEOUT_SECONDS", "5")
    places = pyscript._places()
    assert places.acquire(timeout=1)                       # one script is running
    try:
        with pytest.raises(ValueError, match="already running"):
            _run("result = df", tmp_path / "w")
    finally:
        places.release()
    assert _run("result = df", tmp_path / "w2")["ok"]      # the place is free again


def test_two_runners_never_take_the_same_job(tmp_path):
    folder = tmp_path / "spool"
    folder.mkdir()
    (folder / "abc.job").mkdir()
    first, second = pyrunner.Runner(folder, 1, "a"), pyrunner.Runner(folder, 1, "b")
    taken = [first.claim(), second.claim()]
    assert sum(1 for item in taken if item is not None) == 1


def test_the_runner_as_its_own_program_with_no_secrets(tmp_path, monkeypatch):
    """`python -m backend.app.analytics.pyrunner`, as the python-runner container starts it: only the job folder."""
    import os
    import subprocess
    folder = tmp_path / "spool"
    folder.mkdir()
    environment = {"REPORTING_PYTHON_SPOOL": str(folder), "PATH": os.environ.get("PATH", ""),
                   **{k: os.environ[k] for k in ("SYSTEMROOT", "SystemRoot") if k in os.environ}}
    root = Path(__file__).resolve().parent.parent
    process = subprocess.Popen([sys.executable, "-m", "backend.app.analytics.pyrunner"], cwd=root, env=environment,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if pyrunner.alive_runners(folder):
                break
            time.sleep(0.1)
        monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "service")
        monkeypatch.setenv("REPORTING_PYTHON_SPOOL", str(folder))
        monkeypatch.setenv("REPORTING_SECRETS_KEY", "a-secret-the-script-must-not-see")
        result = _run("import os\nresult = df\nprint(sorted(k for k in os.environ if 'SECRET' in k or 'STORAGE' in k))",
                      tmp_path / "w")
        assert result["ok"], result["error"]
        assert "[]" in result["output"]                   # nothing of the service's environment
    finally:
        process.terminate()
        process.wait(15)
