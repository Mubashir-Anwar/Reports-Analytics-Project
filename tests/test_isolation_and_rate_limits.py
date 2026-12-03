"""Hardening: the API rate limit when the shared store is down (several instances), and the isolation of Python scripts."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.security import rate_store  # noqa: E402


class Down:
    kind = "redis"

    def hit(self, *_args):
        raise ConnectionError("no route")

    def day_hit(self, *_args):
        raise ConnectionError("no route")


@pytest.fixture
def down_store(monkeypatch):
    monkeypatch.delenv("REPORTING_RATE_STORE_DOWN", raising=False)
    monkeypatch.delenv("REPORTING_INSTANCES", raising=False)
    monkeypatch.setenv("REPORTING_RATE_STORE", "redis://cache:6379/0")
    rate_store.reset(Down())
    yield
    rate_store.reset()


# ---------------------------------------------------------------- rate limit, store down
def test_while_the_store_is_down_each_instance_takes_its_share(down_store, monkeypatch):
    monkeypatch.setenv("REPORTING_INSTANCES", "3")
    assert [rate_store.hit("k-share", 6) for _ in range(2)] == [0, 0]     # 6 / 3 instances = 2 here
    assert rate_store.hit("k-share", 6) > 0
    assert [rate_store.day_hit("k-day", 9) for _ in range(3)] == [0, 0, 0] and rate_store.day_hit("k-day", 9) > 0
    state = rate_store.status()
    assert state["down"] is True and state["error"] == "ConnectionError" and state["instances"] == 3


def test_closed_refuses_every_call_while_the_store_is_down(down_store, monkeypatch):
    monkeypatch.setenv("REPORTING_RATE_STORE_DOWN", "closed")
    assert rate_store.hit("k-closed", 1000) == rate_store.DOWN_WAIT_SECONDS
    assert rate_store.day_hit("k-closed", 1000) == rate_store.DOWN_WAIT_SECONDS
    assert rate_store.hit("k-closed", 0) == 0                            # 0 = no limit at all
    monkeypatch.setenv("REPORTING_RATE_STORE_DOWN", "sometimes")
    with pytest.raises(RuntimeError):
        rate_store.when_down()


def test_the_store_answering_again_ends_the_alarm(down_store):
    rate_store.hit("k-back", 5)
    assert rate_store.status()["down"] is True

    class Up:
        kind = "redis"

        def hit(self, *_args):
            return 0
    rate_store.reset(Up())
    rate_store._DOWN_SINCE = 1.0                                       # as if it had been down
    assert rate_store.hit("k-back", 5) == 0 and rate_store.status()["down"] is False


def test_monitoring_raises_rate_store_down(down_store, monkeypatch):
    from backend.app import monitoring
    rules = monitoring.Rules.from_env()
    assert "rate_store_down" not in monitoring.evaluate(rules, monitoring.Metrics(), memory=(0, 0), rejected_since_last=0)
    rate_store.hit("k-alarm", 5)
    found = monitoring.evaluate(rules, monitoring.Metrics(), memory=(0, 0), rejected_since_last=0)
    assert found["rate_store_down"]["severity"] == "warning" and "counts alone" in found["rate_store_down"]["summary"]
    monkeypatch.setenv("REPORTING_RATE_STORE_DOWN", "closed")
    found = monitoring.evaluate(rules, monitoring.Metrics(), memory=(0, 0), rejected_since_last=0)
    assert found["rate_store_down"]["severity"] == "critical"


def test_an_api_key_is_refused_while_closed(down_store, monkeypatch):
    """The key's check says wait (the API answers 429 with Retry-After) while the shared store is down and closed."""
    from backend.app.security import api_keys
    item = {"id": "key-closed", "ratePerMinute": 120}
    assert api_keys.check_limits(item) == (0, "")                       # local: its share goes ahead
    monkeypatch.setenv("REPORTING_RATE_STORE_DOWN", "closed")
    wait, why = api_keys.check_limits(item)
    assert wait == rate_store.DOWN_WAIT_SECONDS and "Too many requests" in why


# ---------------------------------------------------------------- Python scripts
pandas = pytest.importorskip("pandas")
from backend.app.analytics import pyscript, pysandbox  # noqa: E402

FRAMES = lambda: [{"name": "Orders", "id": "ds_1", "frame": pandas.DataFrame({"a": [1, 2, 3]})}]  # noqa: E731


def test_scripts_can_be_switched_off(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "off")
    assert "switched off" in pyscript.available()
    assert pyscript.isolation() == {"runner": "off", "text": "switched off"}
    with pytest.raises(ValueError, match="switched off"):
        pyscript.execute("result = df", FRAMES(), tmp_path)


@pytest.mark.parametrize("script, refused", [
    ("import gc\nobjs = gc.get_objects()", "gc.get_objects"),
    ("import gc\nfor o in gc.get_referrers(len): pass", "gc.get_referrers"),
    ("import sys\nsys._current_frames()", "sys._current_frames"),
    ("import sys\nsys.settrace(lambda *a: None)", "sys.settrace"),
    ("import subprocess\nsubprocess.run(['whoami'])", "subprocess"),
    ("import os\nos.system('whoami')", "os.system"),
])
def test_the_guard_cannot_be_reached_or_passed(tmp_path, script, refused):
    result = pyscript.execute(f"{script}\nresult = df", FRAMES(), tmp_path)
    assert result["ok"] is False and "Not allowed" in result["error"] and refused.split(".")[0] in result["error"], result["error"]


def test_a_normal_script_still_runs_with_every_limit(tmp_path):
    result = pyscript.execute("import numpy as np\nresult = df.assign(b=np.sqrt(df.a))", FRAMES(), tmp_path)
    assert result["ok"], result["error"]


@pytest.mark.skipif(os.name != "nt", reason="the Windows job object")
def test_windows_allows_no_second_process_even_past_the_hook(tmp_path):
    """The child is in a job object of one process: starting a program fails in Windows itself, not only in the hook."""
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import subprocess, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import pysandbox\n"
        "assert pysandbox.limit_memory(0) == ''\n"
        "try:\n"
        "    subprocess.run([sys.executable, '-c', 'print(1)'], check=True, capture_output=True)\n"
        "    print('STARTED')\n"
        "except OSError as exc:\n"
        "    print('REFUSED', exc.winerror)\n", encoding="utf-8")
    done = subprocess.run([sys.executable, str(probe), str(Path(pysandbox.__file__).parent)], capture_output=True, text=True, timeout=60)
    assert "REFUSED" in done.stdout, done.stdout + done.stderr


def test_bwrap_shows_the_script_nothing_of_the_service(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "bwrap")
    command = pyscript.bwrap_command(tmp_path)
    text = " ".join(command)
    for part in ("--unshare-all", "--die-with-parent", "--new-session", "--clearenv", f"--bind {tmp_path} {tmp_path}",
                 f"--ro-bind {pyscript.SANDBOX} /sandbox/pysandbox.py", "-I -X utf8 /sandbox/pysandbox.py"):
        assert part in text, part
    service_root = str(Path(pyscript.__file__).resolve().parents[3])
    binds = [command[i + 1] for i, word in enumerate(command) if word in ("--bind", "--ro-bind", "--ro-bind-try")
             and command[i + 1] != str(pyscript.SANDBOX)]                    # the sandbox program itself, read-only
    assert not any(path == service_root or (path.startswith(service_root) and ".venv" not in path and "site-packages" not in path)
                   for path in binds), binds
    assert "REPORTING_" not in text and "SECRET" not in text
    assert pyscript.isolation()["runner"] == "bwrap"

    seen = []
    real_run = subprocess.run

    def fake_bwrap(command, **kwargs):            # what bwrap would do: run the sandbox on the work folder
        seen.append(command)
        return real_run([sys.executable, "-I", "-X", "utf8", str(pyscript.SANDBOX), str(tmp_path)], cwd=tmp_path,
                        env=pyscript._environment(), stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    monkeypatch.setattr(pyscript.subprocess, "run", fake_bwrap)
    result = pyscript.execute("result = df.assign(b=df.a * 2)", FRAMES(), tmp_path)
    assert result["ok"], result["error"]
    assert seen[0][0] == "bwrap"
    assert json.loads((tmp_path / "job.json").read_text(encoding="utf-8"))["memoryMb"] == 2048
