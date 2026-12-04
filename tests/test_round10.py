"""Round 10: the API rate limit shared by every instance, Python scripts fail-closed and in containers, the Analytics
result cache, and the README following the frontend's real versions."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.security import rate_store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ rate limit
@pytest.fixture
def files_db(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REPORTING_STORAGE", "files")
    yield tmp_path
    rate_store.reset()


def test_two_instances_share_one_count_in_the_system_database(files_db):
    first, second = rate_store.DatabaseStore(), rate_store.DatabaseStore()      # two service instances
    now = 1_000_000_000.0
    assert [first.hit("k1", 3, now), second.hit("k1", 3, now + 1), first.hit("k1", 3, now + 2)] == [0, 0, 0]
    wait = second.hit("k1", 3, now + 3)
    assert 59 <= wait <= 61                                                    # the oldest call leaves in a minute
    assert first.hit("k1", 3, now + 4) > 0
    assert first.hit("other", 3, now + 5) == 0                                 # every key has its own count
    later = now + 61_000                                                       # a minute on: room again, old rows gone
    assert second.hit("k1", 3, later) == 0
    from backend.app.db import entities as ent
    assert {row["at"] for row in ent.get_entities().find(ent.RATE_HITS, {"keyId": "k1"})} == {int(later)}


def test_memory_counts_only_this_instance():
    first, second = rate_store.MemoryStore(), rate_store.MemoryStore()
    assert first.hit("k", 1, 0) == 0 and first.hit("k", 1, 10) > 0
    assert second.hit("k", 1, 20) == 0


class FakeRedis:
    """Runs the sorted-set script's logic in Python, so the arguments the service sends are checked."""

    def __init__(self):
        self.sets = {}
        self.counts = {}

    def get(self, key):
        return self.counts.get(key)

    def register_script(self, text):
        if "INCR" in text:                       # the daily quota: one counter per key and day
            assert "EXPIRE" in text and "DECR" in text

            def day(keys, args):
                used = self.counts.get(keys[0], 0) + 1
                if used > int(args[0]):
                    return 0
                self.counts[keys[0]] = used
                return used
            return day
        assert "ZREMRANGEBYSCORE" in text and "PEXPIRE" in text and "redis.call('TIME')" in text   # the server's clock

        def script(keys, args):
            now, window, limit, member = int(args[0]), int(args[1]), int(args[2]), args[3]
            entries = [(score, m) for score, m in self.sets.get(keys[0], []) if score > now - window]
            if len(entries) >= limit:
                self.sets[keys[0]] = entries
                return max(1, window - (now - min(score for score, _ in entries)))
            self.sets[keys[0]] = [*entries, (now, member)]
            return 0
        return script


def test_redis_store_counts_in_one_shared_set():
    fake = FakeRedis()
    one, two = rate_store.RedisStore("redis://x", client=fake), rate_store.RedisStore("redis://x", client=fake)
    assert one.hit("k", 2, 1000) == 0 and two.hit("k", 2, 2000) == 0
    assert 59 <= one.hit("k", 2, 3000) <= 60
    assert list(fake.sets) == ["rs:rate:k"]


def test_redis_store_counts_calls_per_day_for_every_instance():
    fake = FakeRedis()
    one, two = rate_store.RedisStore("redis://x", client=fake), rate_store.RedisStore("redis://x", client=fake)
    noon = 1_796_299_200_000.0                                   # 2026-12-03 12:00 UTC
    assert one.day_hit("k", 2, noon) == 0 and two.day_hit("k", 2, noon + 1) == 0
    assert 11 * 3600 < one.day_hit("k", 2, noon + 2) <= 12 * 3600
    assert two.day_used("k", noon) == 2 and list(fake.counts) == ["rs:day:k:2026-12-03"]


def test_which_store(monkeypatch):
    monkeypatch.setenv("REPORTING_STORAGE", "files")
    monkeypatch.delenv("REPORTING_RATE_STORE", raising=False)
    assert rate_store.choice() == "memory"
    monkeypatch.setenv("REPORTING_STORAGE", "mongodb")
    monkeypatch.setenv("REPORTING_STORAGE_URL", "mongodb://127.0.0.1:1/reporting")
    assert rate_store.choice() == "db"
    for value, kind in (("redis://cache:6379/0", "redis"), ("rediss://cache:6380", "redis"), ("memory", "memory"), ("db", "db")):
        monkeypatch.setenv("REPORTING_RATE_STORE", value)
        assert rate_store.choice() == kind
    monkeypatch.setenv("REPORTING_RATE_STORE", "somewhere")
    with pytest.raises(RuntimeError):
        rate_store.choice()


def test_a_store_that_is_down_does_not_stop_the_calls():
    class Down:
        kind = "redis"

        def hit(self, *_args):
            raise ConnectionError("no route")
    rate_store.reset(Down())
    try:
        assert rate_store.hit("k-down", 1) == 0                  # counted in this instance meanwhile
        assert rate_store.hit("k-down", 1) > 0
        assert rate_store.hit("k-down", 0) == 0                  # 0 = no limit
    finally:
        rate_store.reset()


# ------------------------------------------------------------------ Python scripts
pandas = pytest.importorskip("pandas")
from backend.app.analytics import pyscript, pysandbox  # noqa: E402


def test_no_memory_limit_means_no_script(tmp_path, monkeypatch):
    (tmp_path / "job.json").write_text(json.dumps({"inputs": [], "maxRows": 10, "memoryMb": 512}), encoding="utf-8")
    (tmp_path / "script.py").write_text("result = [{'a': 1}]", encoding="utf-8")
    monkeypatch.setattr(pysandbox, "limit_memory", lambda *limits: "no memory limit (test)")
    monkeypatch.setattr(sys, "argv", ["pysandbox.py", str(tmp_path)])
    assert pysandbox.main() == 0
    report = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert report["ok"] is False and "did not run" in report["error"] and "REPORTING_PYTHON_RUNNER=service" in report["error"]
    assert not (tmp_path / "out.ndjson").exists()


def test_scripts_in_a_container(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "docker")
    work = tmp_path / "w"
    work.mkdir()
    frames = [{"name": "Orders", "id": "ds_1", "frame": pandas.DataFrame({"a": [1, 2, 3]})}]
    with pytest.raises(ValueError, match="REPORTING_PYTHON_IMAGE"):
        pyscript.execute("result = df", frames, work)
    monkeypatch.setenv("REPORTING_PYTHON_IMAGE", "reporting:test")
    seen = []
    real_run = subprocess.run

    def fake_docker(command, **kwargs):       # what docker would do: run the mounted sandbox on the mounted folder
        seen.append(command)
        assert command[:3] == ["docker", "run", "--rm"]
        assert json.loads((work / "job.json").read_text(encoding="utf-8"))["memoryMb"] == 0   # the container's cap instead
        return real_run([sys.executable, "-I", "-X", "utf8", str(pyscript.SANDBOX), str(work)], cwd=work, env=pyscript._environment(),
                        stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    monkeypatch.setattr(pyscript.subprocess, "run", fake_docker)
    result = pyscript.execute("result = df.assign(b=df.a * 2)", frames, work)
    assert result["ok"], result["error"]
    command = " ".join(seen[0])
    for part in ("--network none", "--read-only", "--cap-drop ALL", "--security-opt no-new-privileges", "--user 65534:65534",
                 "--memory 2048m", "--pids-limit 64", f"{work}:/work:rw", f"{pyscript.SANDBOX}:/sandbox/pysandbox.py:ro",
                 "reporting:test python -I -X utf8 /sandbox/pysandbox.py /work"):
        assert part in command, part
    assert "REPORTING_" not in command and "SECRET" not in command                # no setting of the service goes in
    monkeypatch.setenv("REPORTING_PYTHON_RUNNER", "elsewhere")
    with pytest.raises(ValueError, match="process, service, docker, bwrap or off"):
        pyscript.execute("result = df", frames, work)


# ------------------------------------------------------------------ Analytics result cache
pytest.importorskip("duckdb")
from test_analytics import bi, make_dataset, query  # noqa: E402,F401
from test_workspace_and_server import client  # noqa: E402,F401


def test_visuals_are_cached_until_the_dataset_is_refreshed(bi):  # noqa: F811
    from backend.app.analytics import engine
    engine.clear_cache()
    orders = make_dataset(bi, "Orders", "orders")
    visual = {"dataset": orders["id"], "groupBy": [{"column": "Branch"}], "values": [{"column": "Amount", "agg": "sum"}]}
    first = query(bi, **visual)
    second = query(bi, **visual)
    assert "cached" not in first and second["cached"] is True and second["rows"] == first["rows"]
    other = query(bi, **{**visual, "filters": [{"column": "Branch", "op": "in", "values": ["LHR"]}]})
    assert "cached" not in other and len(other["rows"]) == 1                    # other filters: another answer
    bi.sources["orders"] = [*bi.sources["orders"], {"_id": "a9", "Branch": "LHR", "Amount": 1000}]   # a copy: other tests share the list
    assert bi.post(f"/api/analytics/datasets/{orders['id']}/refresh", json={}).status_code == 202
    fresh = query(bi, **visual)
    assert "cached" not in fresh and dict(map(tuple, fresh["rows"]))["LHR"] == 1150.5   # the new file is read
    assert engine.cache_stats()["hits"] == 1


def test_a_cached_answer_opens_no_database_connection(bi, monkeypatch):  # noqa: F811
    from backend.app.analytics import engine, importer
    engine.clear_cache()
    orders = make_dataset(bi, "Orders", "orders")
    visual = {"dataset": orders["id"], "values": [{"column": "Amount", "agg": "sum"}]}
    query(bi, **visual)

    def no_connection():
        raise AssertionError("a cached answer opened a connection")
    monkeypatch.setattr(importer, "connect", no_connection)
    assert query(bi, **visual)["cached"] is True


def test_cache_can_be_turned_off(bi, monkeypatch):  # noqa: F811
    from backend.app.analytics import engine
    monkeypatch.setenv("ANALYTICS_QUERY_CACHE_SECONDS", "0")
    orders = make_dataset(bi, "Orders", "orders")
    visual = {"dataset": orders["id"], "values": [{"column": "Amount", "agg": "sum"}]}
    query(bi, **visual)
    assert "cached" not in query(bi, **visual)
    assert engine.cache_entries() == 200


# ------------------------------------------------------------------ docs follow the code
def test_readme_names_the_frontend_versions_in_use():
    package = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    react = package["dependencies"]["react"].lstrip("^~").split(".")[0]
    vite = (package.get("devDependencies") or {}).get("vite", package["dependencies"].get("vite", "")).lstrip("^~").split(".")[0]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert set(re.findall(r"React (\d+)", readme)) == {react}
    assert set(re.findall(r"Vite (\d+)", readme)) == {vite}
