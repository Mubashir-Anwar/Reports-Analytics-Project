"""The API-key test matrix of roadmap point 2, end to end through HTTP: a per-key limit, 429 with Retry-After, one
count for every instance, and expired or disabled keys stopping at once (their calls are not counted)."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.security import api_keys, rate_store  # noqa: E402
from test_access_rights import ADMIN_HEADERS  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401


@pytest.fixture(autouse=True)
def shared_count(monkeypatch):
    monkeypatch.setenv("REPORTING_RATE_STORE", "db")          # the count in the system database, as with many instances
    rate_store.reset()
    yield
    rate_store.reset()


def new_key(client, **body):
    made = client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Matrix", **body})
    assert made.status_code == 200, made.text
    return made.json()


def calls(client, made, times):
    return [client.get("/reports", headers={"X-API-Key": made["secret"]}).status_code for _ in range(times)]


def change_stored(key_id, **fields):
    keys = api_keys.load_keys()
    for item in keys:
        if item["id"] == key_id:
            item.update(fields)
    api_keys.save_keys(keys)


def test_a_key_of_its_own_limit_gets_429_with_retry_after_and_other_keys_go_on(client):
    tight = new_key(client, name="Tight", ratePerMinute=2)
    other = new_key(client, name="Other")
    client.cookies.clear()
    assert calls(client, tight, 2) == [200, 200]
    refused = client.get("/reports", headers={"X-API-Key": tight["secret"]})
    assert refused.status_code == 429
    assert 1 <= int(refused.headers["retry-after"]) <= 61
    assert "Too many requests" in refused.json()["detail"]
    assert calls(client, other, 3) == [200, 200, 200]           # every key has its own count


def test_every_instance_follows_one_count(client):
    made = new_key(client, ratePerMinute=3)
    client.cookies.clear()
    assert calls(client, made, 2) == [200, 200]                 # instance A
    rate_store.reset(rate_store.DatabaseStore())                # the next calls reach instance B: nothing in memory
    assert calls(client, made, 2) == [200, 429]                 # B sees A's two calls
    rate_store.reset(rate_store.DatabaseStore())                # and instance C as well
    refused = client.get("/reports", headers={"X-API-Key": made["secret"]})
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 0


def test_an_expired_key_stops_at_once(client):
    made = new_key(client)
    client.cookies.clear()
    assert calls(client, made, 1) == [200]
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    change_stored(made["key"]["id"], expiresAt=past)
    assert calls(client, made, 2) == [401, 401]


def test_a_disabled_key_stops_and_comes_back_when_enabled(client):
    made = new_key(client, ratePerMinute=5)
    key_id = made["key"]["id"]
    assert client.put(f"/api/admin/api-keys/{key_id}", headers=ADMIN_HEADERS, json={"disabled": True}).status_code == 200
    client.cookies.clear()
    assert calls(client, made, 3) == [401, 401, 401]
    assert client.put(f"/api/admin/api-keys/{key_id}", headers=ADMIN_HEADERS, json={"disabled": False}).status_code == 200
    client.cookies.clear()
    assert calls(client, made, 5) == [200] * 5                  # refused calls did not use up the limit
    assert calls(client, made, 1) == [429]


def test_a_changed_limit_applies_to_the_next_call(client):
    made = new_key(client, ratePerMinute=1)
    client.cookies.clear()
    assert calls(client, made, 2) == [200, 429]
    assert client.put(f"/api/admin/api-keys/{made['key']['id']}", headers=ADMIN_HEADERS, json={"ratePerMinute": 10}).status_code == 200
    client.cookies.clear()
    assert calls(client, made, 2) == [200, 200]
