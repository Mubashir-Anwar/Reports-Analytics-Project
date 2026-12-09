"""The server protects itself under load (overload.py): container-aware sizing, the memory budget, load shedding."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import overload  # noqa: E402
from backend.app.services import explorer  # noqa: E402
from test_workspace_and_server import client, setup_login  # noqa: E402,F401

GB = 1024 ** 3


@pytest.fixture
def cgroup(tmp_path, monkeypatch):
    """A fake /sys/fs/cgroup (v2) for one test."""
    root = tmp_path / "cgroup"
    root.mkdir()
    monkeypatch.setattr(overload, "CGROUP", root)
    monkeypatch.setattr(overload, "_sample", {"at": 0.0, "value": None})
    for name in ("ANALYTICS_QUERIES_AT_ONCE", "REPORTING_MEMORY_LIMIT_MB", "REPORT_MAX_CONCURRENT", "ANALYTICS_MEMORY_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    return root


def test_cpus_come_from_the_container_quota_not_the_machine(cgroup, monkeypatch):
    monkeypatch.setattr(overload.os, "cpu_count", lambda: 32)
    assert overload.effective_cpus() == 32                      # no quota: the machine
    (cgroup / "cpu.max").write_text("150000 100000")           # --cpus 1.5 / limits.cpu: 1500m
    assert overload.effective_cpus() == 2
    (cgroup / "cpu.max").write_text("max 100000")
    assert overload.effective_cpus() == 32


def test_memory_limit_and_use_come_from_the_container(cgroup):
    (cgroup / "memory.max").write_text(str(8 * GB))
    (cgroup / "memory.current").write_text(str(3 * GB))
    (cgroup / "memory.stat").write_text(f"anon 1\ninactive_file {GB}\n")
    assert overload.memory_limit_bytes() == 8 * GB
    assert overload.memory_used_bytes() == 2 * GB              # page cache the kernel can drop is not counted
    assert overload.memory()["percent"] == 25.0


def test_a_big_node_no_longer_lets_analytics_outgrow_the_pod(cgroup, monkeypatch):
    """The bug: 32 CPUs on the node, 8 GB pod, 1 GB per query → 16 queries at once = 16 GB → the pod is killed."""
    from backend.app.analytics import settings
    monkeypatch.setattr(overload.os, "cpu_count", lambda: 32)
    (cgroup / "memory.max").write_text(str(8 * GB))
    at_once = settings.queries_at_once()
    plan = overload.budget()
    assert at_once < 16 and plan["fits"], plan
    assert (at_once + plan["analyticsImportsAtOnce"]) * GB + plan["reportsAtOnce"] * plan["reportMemory"] <= plan["budget"]
    assert settings.memory_limit() == "1GB"
    (cgroup / "memory.max").write_text(str(2 * GB))            # a small pod: smaller DuckDB memory (it spills to disk)
    assert overload.to_bytes(settings.memory_limit()) < GB
    small = overload.budget()
    assert small["fits"] and settings.queries_at_once() >= 1, small
    monkeypatch.setenv("ANALYTICS_MEMORY_LIMIT", "2GB")       # an administrator's own memory limit is kept
    assert settings.memory_limit() == "2GB" and settings.queries_at_once() == 1
    monkeypatch.delenv("ANALYTICS_MEMORY_LIMIT")
    monkeypatch.setenv("ANALYTICS_QUERIES_AT_ONCE", "6")       # an administrator's own number always wins
    assert settings.queries_at_once() == 6


def test_heavy_and_light_requests():
    assert overload.is_heavy("/api/query/mongo/find", "POST")
    assert overload.is_heavy("/api/analytics/query-batch", "POST")
    assert overload.is_heavy("/generate/sales.pdf", "GET")
    assert overload.is_heavy("/api/v1/reports/R1/run", "POST")
    assert not overload.is_heavy("/api/server/me", "GET")
    assert not overload.is_heavy("/api/server/login", "POST")
    assert not overload.is_heavy("/query", "GET")
    assert not overload.is_heavy("/api/query/saved", "POST")


def test_high_memory_refuses_new_heavy_work_but_pages_still_answer(client, monkeypatch):
    setup_login(client)
    monkeypatch.setattr(overload, "memory", lambda: {"used": 9, "limit": 10, "percent": 90.0})
    busy = client.post("/api/query/mongo/find", json={"connectionId": "default", "collection": "orders"})
    assert busy.status_code == 503 and busy.headers["retry-after"] == "5" and busy.json()["busy"] is True
    assert "memory" in busy.json()["detail"]
    assert client.get("/api/server/me").status_code == 200
    assert client.get("/query").status_code == 200
    assert client.get("/ready").status_code == 200              # 90%: still ready (shedding is enough)
    monkeypatch.setattr(overload, "memory", lambda: {"used": 96, "limit": 100, "percent": 96.0})
    assert client.get("/ready").status_code == 503              # 96%: the load balancer sends people elsewhere
    assert client.get("/health").status_code in (200, 503)      # liveness is not about memory: never restarted for it


def test_too_many_heavy_requests_at_once(monkeypatch):
    monkeypatch.setenv("REPORTING_MAX_HEAVY_REQUESTS", "2")
    monkeypatch.setattr(overload, "memory", lambda: {"used": 1, "limit": 10, "percent": 10.0})
    monkeypatch.setattr(overload, "_inside", {"heavy": 0, "peak": 0, "shed": 0})
    assert overload.admit("/api/analytics/query", "POST") is None
    assert overload.admit("/api/analytics/query", "POST") is None
    refused = overload.admit("/api/analytics/query", "POST")
    assert refused and refused["status"] == 503 and "2 heavy requests" in refused["detail"]
    overload.leave("/api/analytics/query", "POST")
    assert overload.admit("/api/analytics/query", "POST") is None   # a place came free
    assert overload.stats()["shed"] == 1 and overload.stats()["heavyPeak"] == 2


def test_shedding_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("REPORTING_LOAD_SHEDDING", "false")
    monkeypatch.setattr(overload, "memory", lambda: {"used": 99, "limit": 100, "percent": 99.0})
    assert overload.admit("/api/analytics/query", "POST") is None


def test_query_answers_stop_at_the_size_limit(monkeypatch):
    monkeypatch.setenv("REPORTING_QUERY_MAX_MB", "1")
    big = [{"_id": i, "text": "x" * 300_000} for i in range(10)]   # 3 MB together
    docs, cut = explorer.collect(iter(big), 500)
    assert cut and 1 <= len(docs) <= 4
    docs, cut = explorer.collect(iter(big[:2]), 500)
    assert not cut and len(docs) == 2
    docs, cut = explorer.collect(iter([{"_id": 1, "text": "x" * 3_000_000}]), 500)
    assert docs and not cut                                     # one huge document still shows (never an empty page)


def test_this_process_memory_is_really_read(cgroup):
    """Found by tools/stress_test.py: on Windows the reading was 0, so the server never said busy."""
    assert overload.process_rss() > 10 * 1024 * 1024
    assert overload.memory()["used"] > 0
