"""A real Redis (REDIS_TEST_URL): the calls-per-minute and per-day counts of API keys, and Redis as a data source.

The other Redis tests use stand-ins, so they pass whatever the installed client does. These talk to a server: CI runs
them, so an update of the redis package is tested for real. Every key they write has its own random name and is taken
away again; nothing else in that Redis is touched."""
import os
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.connectors import sql  # noqa: E402
from backend.app.queries.sql_query import prepare_sql  # noqa: E402
from backend.app.security import rate_store  # noqa: E402

URL = os.getenv("REDIS_TEST_URL", "")


@pytest.fixture
def name():
    """A random name, and a Redis without a trace of it afterwards."""
    if not URL:
        pytest.skip("REDIS_TEST_URL is not set")
    import redis
    made = f"t{secrets.token_hex(6)}"
    yield made
    with redis.Redis.from_url(URL) as client:
        for key in list(client.scan_iter(match=f"*{made}*")):
            client.delete(key)


@pytest.fixture
def client(name):
    import redis
    with redis.Redis.from_url(URL, decode_responses=True) as connection:
        yield connection


def now() -> float:
    return time.time() * 1000


def test_two_instances_count_the_same_minute(name):
    one, two = rate_store.RedisStore(URL), rate_store.RedisStore(URL)
    assert [one.hit(name, 3, now()), two.hit(name, 3, now()), one.hit(name, 3, now())] == [0, 0, 0]
    assert 1 <= two.hit(name, 3, now()) <= 61                       # the seconds to wait
    assert one.hit(f"{name}-other", 3, now()) == 0                  # another key has its own count


def test_of_calls_at_the_same_moment_exactly_the_limit_goes_ahead(name):
    stores = [rate_store.RedisStore(URL) for _ in range(4)]
    with ThreadPoolExecutor(16) as pool:
        waits = list(pool.map(lambda i: stores[i % 4].hit(name, 10, now()), range(40)))
    assert waits.count(0) == 10


def test_the_minute_ends_by_itself(name, client):
    rate_store.RedisStore(URL).hit(name, 1, now())
    assert 0 < client.pttl(f"rs:rate:{name}") <= rate_store.WINDOW_MS


def test_calls_of_the_day(name):
    one, two = rate_store.RedisStore(URL), rate_store.RedisStore(URL)
    moment = now()
    assert one.day_used(name, moment) == 0
    assert [one.day_hit(name, 2, moment), two.day_hit(name, 2, moment)] == [0, 0]
    assert one.day_hit(name, 2, moment) > 0                         # the quota is used up, and a refused call is not counted
    assert two.day_used(name, moment) == 2


def test_the_limit_of_the_service_uses_it(name, monkeypatch):
    monkeypatch.setenv("REPORTING_RATE_STORE", URL)
    rate_store.reset()
    try:
        assert rate_store.hit(name, 1) == 0 and rate_store.hit(name, 1) >= 1
        assert rate_store.status()["store"] == "redis" and rate_store.status()["down"] is False
    finally:
        rate_store.reset()


def test_every_kind_of_key_is_read_as_a_table(name, client):
    client.hset(f"{name}:1", mapping={"name": "Ali", "age": "30", "city": "لاہور"})
    client.set(f"{name}:2", '{"name": "Sara", "age": 25, "tags": ["a", "b"]}')
    client.set(f"{name}:3", "plain text")
    client.rpush(f"{name}:4", "first", "second")
    client.sadd(f"{name}:5", "y", "x")
    client.zadd(f"{name}:6", {"low": 1, "high": 2.5})
    client.xadd(f"{name}:7", {"n": "1"})                            # a kind that is only named

    def rows(text, **values):
        return sql.run_query("redis", URL, prepare_sql(text), values, max_rows=50, timeout_ms=10_000)

    assert "key prefixes" in sql.test("redis", URL)["message"]
    assert rows(f"SELECT _id, _type FROM {name} ORDER BY _id") == [
        {"_id": "1", "_type": "hash"}, {"_id": "2", "_type": "string"}, {"_id": "3", "_type": "string"}, {"_id": "4", "_type": "list"},
        {"_id": "5", "_type": "set"}, {"_id": "6", "_type": "zset"}, {"_id": "7", "_type": "stream"}]
    people = rows(f"SELECT name, CAST(age AS INT) AS age, city FROM {name} WHERE name <> $P{{N}} ORDER BY name", N="nobody")
    assert people == [{"name": "Ali", "age": 30, "city": "لاہور"}, {"name": "Sara", "age": 25, "city": None}]
    values = {row["_id"]: row["value"] for row in rows(f"SELECT _id, value FROM {name} WHERE value IS NOT NULL")}
    assert values == {"3": "plain text", "4": '["first", "second"]', "5": '["x", "y"]', "6": '[["low", 1.0], ["high", 2.5]]'}
