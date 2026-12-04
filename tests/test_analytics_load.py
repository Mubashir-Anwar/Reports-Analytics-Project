"""Many people on dashboards at once: a limit on queries running together, and DuckDB connections kept for reuse."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

pytest.importorskip("duckdb")

from backend.app.analytics import engine  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_pool():
    engine.close_pool()
    yield
    engine.close_pool()


def test_queries_past_the_limit_wait_their_turn_then_say_busy(monkeypatch):
    monkeypatch.setenv("ANALYTICS_QUERIES_AT_ONCE", "1")
    monkeypatch.setenv("ANALYTICS_QUERY_TIMEOUT_SECONDS", "1")
    gate = engine._gate()
    assert gate.acquire(timeout=1)                       # one query is running
    connection = engine._borrow()
    try:
        started = time.monotonic()
        with pytest.raises(engine.QueryTimeout, match="busy"):
            engine._execute(connection, "SELECT 1", [])
        assert time.monotonic() - started >= 0.9         # it waited for its turn first
    finally:
        gate.release()
    assert engine._execute(connection, "SELECT 41 + 1", []) == [(42,)]   # its turn came
    engine._give_back(connection, True)


def test_the_limit_holds_with_many_threads(monkeypatch):
    monkeypatch.setenv("ANALYTICS_QUERIES_AT_ONCE", "2")
    running, most = [0], [0]
    lock = threading.Lock()
    real = engine._execute

    def query(_: int) -> None:
        connection = engine._borrow()
        gate = engine._gate()
        with gate:
            with lock:
                running[0] += 1
                most[0] = max(most[0], running[0])
            time.sleep(0.05)
            with lock:
                running[0] -= 1
        engine._give_back(connection, True)

    threads = [threading.Thread(target=query, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert most[0] <= 2 and real is engine._execute


def test_a_connection_is_kept_for_the_next_request_unless_it_was_stopped(monkeypatch):
    monkeypatch.setenv("ANALYTICS_QUERIES_AT_ONCE", "2")
    first = engine._borrow()
    engine._give_back(first, True)
    second = engine._borrow()
    assert second is first                                # kept, not opened again
    engine._give_back(second, False)                      # its query was stopped: closed
    third = engine._borrow()
    assert third is not first
    engine._give_back(third, True)
    monkeypatch.setenv("ANALYTICS_THREADS", "3")          # a changed setting: a new connection
    assert engine._borrow() is not third
