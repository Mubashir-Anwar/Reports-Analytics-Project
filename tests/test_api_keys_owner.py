"""API keys of a user: owner rights and folders, scopes, rotation with a grace period, daily quota, usage, expiry e-mails."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.security import api_keys, rate_store  # noqa: E402
from test_access_rights import ADMIN_HEADERS, make_user, publish, setup_login, sign_in  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401


def new_key(client, **body):
    made = client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Site", **body})
    assert made.status_code == 200, made.text
    return made.json()


def key_headers(made):
    return {"X-API-Key": made["secret"]}


@pytest.fixture(autouse=True)
def fresh_counts():
    rate_store.reset()
    yield
    rate_store.reset()


# ------------------------------------------------------------------ scopes
def test_a_key_without_an_owner_keeps_every_scope(client):
    made = new_key(client)
    assert made["key"]["owner"] is None and sorted(made["key"]["scopes"]) == sorted(api_keys.SCOPES)
    client.cookies.clear()
    headers = key_headers(made)
    assert client.get("/reports", headers=headers).status_code == 200
    assert client.get("/api/v1/analytics/datasets", headers=headers).status_code == 200
    assert client.get("/mcp", headers=headers).status_code == 405                       # past the key check
    assert client.post("/api/v1/flows/none/trigger", headers=headers, json={}).status_code == 404


def test_older_keys_saved_without_scopes_keep_every_scope(client):
    made = new_key(client)
    keys = api_keys.load_keys()
    for item in keys:
        item.pop("scopes", None)
    api_keys.save_keys(keys)
    item = next(item for item in api_keys.load_keys() if item["id"] == made["key"]["id"])
    assert sorted(api_keys.key_scopes(item)) == sorted(api_keys.SCOPES) and all(api_keys.allows(item, scope) for scope in api_keys.SCOPES)
    assert api_keys.key_view(item)["allScopes"] is True


def test_a_scope_the_key_lacks_is_refused_and_counted(client):
    publish(client, "P1", "General", [{"name": "Branch", "type": "string"}])
    made = new_key(client, scopes=["reports"])
    client.cookies.clear()
    headers = key_headers(made)
    assert client.get("/reports", headers=headers).status_code == 200
    for refused in (client.post("/api/v1/links", headers=headers, json={"report": "P1", "format": "csv", "parameters": {"Branch": "1"}}),
                    client.post("/api/v1/embed-tokens", headers=headers, json={"report": "P1"}),
                    client.get("/api/v1/analytics/datasets", headers=headers),
                    client.get("/mcp", headers=headers),
                    client.post("/api/v1/flows/none/trigger", headers=headers, json={})):
        assert refused.status_code == 403, refused.text
        assert "scope" in refused.json()["detail"]
    usage = client.get(f"/api/admin/api-keys/{made['key']['id']}/usage", headers=ADMIN_HEADERS).json()
    today = usage["days"][-1]
    assert usage["total"] == 5 and today["errors"] == 5 and today["limited"] == 0


def test_signed_links_of_a_key_without_the_links_scope_stop(client):
    publish(client, "P1", "General", [{"name": "Branch", "type": "string"}])
    made = new_key(client)
    client.cookies.clear()
    url = client.post("/api/v1/links", headers=key_headers(made), json={"report": "P1", "format": "csv", "parameters": {"Branch": "1"}}).json()["url"]
    assert client.get(url).status_code == 200
    assert client.put(f"/api/admin/api-keys/{made['key']['id']}", headers=ADMIN_HEADERS, json={"scopes": ["reports"]}).status_code == 200
    assert client.get(url).status_code == 403


def test_unknown_or_empty_scopes_are_refused(client):
    assert client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "A1", "scopes": ["everything"]}).status_code == 422
    assert client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "A2", "scopes": []}).status_code == 422


# ------------------------------------------------------------------ owner
def test_a_key_can_do_no_more_than_its_owner(client):
    publish(client, "HR1", "HR")
    make_user(client, "rana", ["runner", "server"])
    refused = client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Rana BI", "owner": "rana", "scopes": ["analytics"]})
    assert refused.status_code == 422 and "analytics right" in refused.json()["detail"]
    made = new_key(client, owner="rana")
    assert made["key"]["owner"] == "rana" and made["key"]["scopes"] == ["links", "reports"]   # what rana's rights allow
    client.cookies.clear()
    assert setup_login(client).status_code == 200
    assert client.put("/api/server/permissions", json={"path": "HR", "rules": {"users": {"rana": "none"}, "roles": {}}}).status_code == 200
    client.cookies.clear()
    ids = {item["id"] for item in client.get("/reports", headers=key_headers(made)).json()["reports"]}
    assert "R1" in ids and "HR1" not in ids                                     # the owner's folder rules hold for the key
    assert client.get("/generate/HR1.csv", headers=key_headers(made)).status_code == 404


def test_a_disabled_owner_stops_the_key(client):
    make_user(client, "rana", ["runner"])
    made = new_key(client, owner="rana")
    client.cookies.clear()
    assert client.get("/reports", headers=key_headers(made)).status_code == 200
    assert client.put("/api/admin/users/rana", headers=ADMIN_HEADERS, json={"disabled": True}).status_code == 200
    assert client.get("/reports", headers=key_headers(made)).status_code == 401
    listed = client.get("/api/admin/api-keys", headers=ADMIN_HEADERS).json()["keys"]
    assert listed[0]["ownerActive"] is False


def test_own_keys_from_my_account(client):
    publish(client, "HR1", "HR")
    make_user(client, "rana", ["runner", "server"])
    others = new_key(client, name="Admin site")
    client.cookies.clear()
    assert setup_login(client).status_code == 200
    assert client.put("/api/server/permissions", json={"path": "HR", "rules": {"users": {"rana": "none"}, "roles": {}}}).status_code == 200
    sign_in(client, "rana")
    base = "/api/account/api-keys"
    assert client.post("/api/admin/api-keys", json={"name": "x site"}).status_code == 403    # not every key
    mine = client.post(base, json={"name": "Rana site", "folders": ["General"]})
    assert mine.status_code == 200, mine.text
    key_id = mine.json()["key"]["id"]
    assert mine.json()["key"]["owner"] == "rana"
    assert client.post(base, json={"name": "Rana HR", "folders": ["HR"]}).status_code == 422          # rana may not run HR
    assert client.post(base, json={"name": "Rana fast", "quotaPerDay": 5}).status_code == 403
    assert client.put(f"{base}/{key_id}", json={"owner": "maker"}).status_code == 403
    assert client.put(f"{base}/{key_id}", json={"ratePerMinute": 999}).status_code == 403
    assert client.put(f"{base}/{key_id}", json={"scopes": ["mcp"]}).status_code == 422                # rana has no AI right
    listed = client.get(base).json()
    assert [item["id"] for item in listed["keys"]] == [key_id]
    assert {item["id"]: item["allowed"] for item in listed["scopes"]} == {"reports": True, "links": True, "analytics": False,
                                                                           "flows": False, "mcp": False}
    other_id = others["key"]["id"]
    for answer in (client.put(f"{base}/{other_id}", json={"disabled": True}), client.get(f"{base}/{other_id}/usage"),
                   client.post(f"{base}/{other_id}/rotate", json={}), client.request("DELETE", f"{base}/{other_id}", json={})):
        assert answer.status_code == 404                                                             # another account's key
    assert client.request("DELETE", f"{base}/{key_id}", json={}).status_code == 200
    client.post("/api/server/logout", json={})
    client.cookies.clear()
    assert client.get(base).status_code == 401


# ------------------------------------------------------------------ rotation
def test_rotation_keeps_the_old_secret_for_the_grace_period(client):
    made = new_key(client)
    key_id = made["key"]["id"]
    rotated = client.post(f"/api/admin/api-keys/{key_id}/rotate", headers=ADMIN_HEADERS, json={"graceHours": 2})
    assert rotated.status_code == 200, rotated.text
    new_secret = rotated.json()["secret"]
    assert new_secret != made["secret"] and new_secret.startswith(f"mrk_{key_id}_")
    assert rotated.json()["key"]["previousUntil"] and rotated.json()["key"]["rotatedAt"]
    client.cookies.clear()
    assert client.get("/reports", headers=key_headers(made)).status_code == 200            # old, in the grace period
    assert client.get("/reports", headers={"X-API-Key": new_secret}).status_code == 200
    keys = api_keys.load_keys()
    for item in keys:
        item["previousUntil"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    api_keys.save_keys(keys)
    assert client.get("/reports", headers=key_headers(made)).status_code == 401           # grace over
    assert client.get("/reports", headers={"X-API-Key": new_secret}).status_code == 200


def test_rotation_without_grace_stops_the_old_secret_at_once(client):
    made = new_key(client)
    rotated = client.post(f"/api/admin/api-keys/{made['key']['id']}/rotate", headers=ADMIN_HEADERS, json={"graceHours": 0}).json()
    client.cookies.clear()
    assert client.get("/reports", headers=key_headers(made)).status_code == 401
    assert client.get("/reports", headers={"X-API-Key": rotated["secret"]}).status_code == 200
    assert client.post(f"/api/admin/api-keys/{made['key']['id']}/rotate", headers=ADMIN_HEADERS,
                       json={"graceHours": api_keys.MAX_GRACE_HOURS + 1}).status_code == 422


# ------------------------------------------------------------------ daily quota and usage
def test_daily_quota_refuses_with_429_and_shows_in_usage(client):
    made = new_key(client, quotaPerDay=2)
    client.cookies.clear()
    headers = key_headers(made)
    assert [client.get("/reports", headers=headers).status_code for _ in range(2)] == [200, 200]
    refused = client.get("/reports", headers=headers)
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 0
    assert "day" in refused.json()["detail"]
    usage = client.get(f"/api/admin/api-keys/{made['key']['id']}/usage?days=7", headers=ADMIN_HEADERS).json()
    assert len(usage["days"]) == 7 and usage["days"][-1]["limited"] == 1
    assert usage["today"] == {"used": 2, "quota": 2}
    assert usage["endpoints"] and usage["addresses"]
    assert client.put(f"/api/admin/api-keys/{made['key']['id']}", headers=ADMIN_HEADERS, json={"quotaPerDay": None}).status_code == 200
    assert client.get("/reports", headers=headers).status_code == 200


def test_daily_count_in_memory_and_in_the_system_database(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REPORTING_STORAGE", "files")
    noon = datetime(2026, 12, 3, 12, tzinfo=timezone.utc).timestamp() * 1000
    tomorrow = noon + 13 * 3600 * 1000
    for store in (rate_store.MemoryStore(), rate_store.DatabaseStore()):
        assert [store.day_hit("k", 2, noon), store.day_hit("k", 2, noon + 1)] == [0, 0]
        wait = store.day_hit("k", 2, noon + 2)
        assert 11 * 3600 < wait <= 12 * 3600                                 # until midnight UTC
        assert store.day_used("k", noon) == 2 and store.day_hit("other", 2, noon) == 0
        assert store.day_hit("k", 2, tomorrow) == 0 and store.day_used("k", tomorrow) == 1   # a new day
    second = rate_store.DatabaseStore()                                       # another instance sees the same count
    assert second.day_used("k", tomorrow) == 1


# ------------------------------------------------------------------ expiry e-mails
def test_expiry_reminder_once_to_the_owner_and_the_alert_address(client, monkeypatch):
    monkeypatch.setenv("REPORTING_ALERT_EMAIL", "ops@example.com")
    make_user(client, "rana", ["runner"])
    soon = new_key(client, name="Soon", owner="rana", expiresInDays=3)
    new_key(client, name="Later", owner="rana", expiresInDays=30)
    new_key(client, name="Never", owner="rana")
    sent = []
    send = lambda to, subject, text: sent.append((to, subject, text))  # noqa: E731
    assert api_keys.expiry_reminders(send=send) == [soon["key"]["id"]]
    assert sent[0][0] == ["ops@example.com", "rana@example.com"] and "Soon" in sent[0][1] and soon["key"]["id"] in sent[0][2]
    assert api_keys.expiry_reminders(send=send) == [] and len(sent) == 1                  # once only
    assert client.put(f"/api/admin/api-keys/{soon['key']['id']}", headers=ADMIN_HEADERS, json={"expiresInDays": 2}).status_code == 200
    assert api_keys.expiry_reminders(send=send) == [soon["key"]["id"]]                     # a new date: a new reminder


def test_a_failed_reminder_is_tried_again(client, monkeypatch):
    monkeypatch.setenv("REPORTING_ALERT_EMAIL", "ops@example.com")
    made = new_key(client, expiresInDays=1)

    def broken(*_args):
        raise OSError("mail server down")
    assert api_keys.expiry_reminders(send=broken) == []
    assert api_keys.expiry_reminders(send=lambda *_args: None) == [made["key"]["id"]]
