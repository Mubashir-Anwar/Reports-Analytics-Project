"""The traffic guard (backend/app/traffic.py): wrong keys, strangers, the server's limit, blocks, flows."""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import automations, background, flows, traffic  # noqa: E402
from test_access_rights import ADMIN_HEADERS, make_user, sign_in  # noqa: E402
from test_flows import make, setup  # noqa: E402,F401
from test_public_api import site  # noqa: E402,F401
from test_workspace_and_server import client  # noqa: E402,F401


@pytest.fixture
def guard(monkeypatch):
    """The guard on, with small numbers, and nothing remembered."""
    monkeypatch.setenv("REPORTING_TRAFFIC_GUARD", "on")
    monkeypatch.setenv("REPORTING_TRUSTED_PROXIES", "")
    for name, value in (("MAX_PER_SECOND", 0), ("ANON_PER_MINUTE", 0), ("WRONG_KEYS", 5), ("BLOCK_MINUTES", 15)):
        monkeypatch.setenv(f"REPORTING_TRAFFIC_{name}", str(value))
    traffic.GUARD.clear()
    yield traffic.GUARD
    traffic.GUARD.clear()


def test_wrong_keys_block_the_address_but_not_a_good_key(site, guard):
    good = {"X-API-Key": site.key["secret"]}
    assert site.get("/api/v1/whoami", headers=good).status_code == 200                # proven
    for _ in range(5):
        assert site.get("/api/v1/reports", headers={"X-API-Key": "mrk_nope"}).status_code == 401
    codes = [site.get("/api/v1/reports", headers={"X-API-Key": "mrk_nope"}).status_code for _ in range(4)]
    assert codes.count(429) >= 3                                                       # one a second is still looked at
    refused = site.get("/api/v1/reports", headers={"X-API-Key": "mrk_nope"})
    assert int(refused.headers["retry-after"]) > 800 and refused.headers["cache-control"] == "no-store"
    assert site.get("/api/v1/whoami", headers=good).status_code == 200                 # the good key goes on
    assert site.get("/health").status_code in (200, 503)
    view = site.get("/api/admin/traffic", headers=ADMIN_HEADERS).json() if site.get("/api/admin/traffic", headers=ADMIN_HEADERS).status_code == 200 else guard.view()
    assert view["blocks"][0]["automatic"] and view["refused"]["wrongKeys"] >= 4
    assert any(c["kind"] == "key" and c["name"] == "Portal" and c["verdict"] == "ok" for c in view["callers"])
    guard.trickle.clear()
    other = site.post("/api/v1/flows/x/trigger", headers=good, json={})
    assert other.status_code in (403, 404)


def test_a_new_good_key_and_a_sign_in_get_through_a_block(site, guard):
    for _ in range(5):
        site.get("/api/v1/reports", headers={"X-API-Key": "mrk_nope"})
    guard.trickle["testclient"] = float("-inf")
    assert site.get("/api/v1/whoami", headers=site.key_headers).status_code == 200     # the one call a second
    assert site.get("/api/v1/whoami", headers=site.key_headers).status_code == 200     # now proven


def test_a_key_without_the_scope_is_not_a_wrong_key(site, guard):
    assert site.put(f"/api/admin/api-keys/{site.key['key']['id']}", headers=ADMIN_HEADERS, json={"scopes": ["reports"]}).status_code in (200, 422)
    for _ in range(8):
        site.post("/api/v1/flows/fl_x/trigger", headers=site.key_headers, json={})
    assert not guard.blocked


def test_signed_out_pages_are_not_wrong_keys(site, guard):
    for _ in range(8):
        assert site.get("/api/server/me").status_code in (200, 401)
        assert site.get("/api/admin/users").status_code == 401
    assert not guard.blocked


def test_strangers_have_a_limit_and_people_do_not(client, guard, monkeypatch):  # noqa: F811
    monkeypatch.setenv("REPORTING_TRAFFIC_ANON_PER_MINUTE", "40")                      # 20 may come at once
    make_user(client, "pat", ["server"])
    sign_in(client, "pat")
    guard.load()
    assert client.get("/api/server/me").status_code == 200
    assert {client.get("/api/server/me").status_code for _ in range(40)} == {200}
    client.cookies.clear()
    codes = [client.get("/login").status_code for _ in range(40)]
    assert codes.count(429) >= 15 and codes[0] == 200


def test_the_server_limit_keeps_places_for_known_callers(guard):
    guard.loaded = time.monotonic()
    guard.limits = {"max": 10, "anonymous": 0, "wrong": 5, "minutes": 15}
    guard.note("198.51.100.1", "cred", "x", "/", status=200, who=("person", "ali"))
    strangers = [guard.decide("198.51.100.2", "") for _ in range(40)]
    allowed = sum(answer is None for answer in strangers)
    assert 19 <= allowed <= 22 and strangers[-1][0] == 503
    assert guard.decide("198.51.100.1", "cred") is None


def test_addresses():
    assert traffic.group_of("2001:db8:1:2:3::4") == traffic.group_of("2001:db8:1:2:ffff::1") == "2001:db8:1:2::/64"
    assert traffic.group_of("::ffff:203.0.113.9") == "203.0.113.9"
    assert [traffic.tool_of(a) for a in ("PostmanRuntime/7.4", "Mozilla/5.0 Chrome", "Googlebot/2.1", "")] == ["script", "browser", "bot", "unknown"]


def test_blocks_by_an_administrator(client, guard):  # noqa: F811
    call = lambda method, **body: client.request(method, "/api/admin/traffic/blocks", headers=ADMIN_HEADERS, json=body)  # noqa: E731
    for bad in ({"address": "nope"}, {"address": "127.0.0.1"}, {"address": "0.0.0.0/0"}, {"address": "203.0.113.9", "minutes": -1}):
        assert call("POST", **bad).status_code == 422, bad
    assert call("POST", address="203.0.113.9", minutes=5, reason="bot").json()["blocks"][0]["address"] == "203.0.113.9/32"
    assert guard.decide("203.0.113.9", "")[0] == 403 and guard.decide("::ffff:203.0.113.9", "")[0] == 403
    assert guard.decide("203.0.113.10", "") is None
    assert call("DELETE", address="203.0.113.9/32").json()["blocks"] == []
    assert call("DELETE", address="203.0.113.9/32").status_code == 404
    assert guard.decide("203.0.113.9", "") is None
    with pytest.raises(ValueError, match="your own"):
        traffic.add_block("198.51.100.0/24", minutes=0, reason="", by="a", own="198.51.100.7")
    make_user(client, "vic", ["server"])
    sign_in(client, "vic")
    assert client.get("/api/admin/traffic").status_code == 403


def test_a_key_has_a_burst_limit(site, monkeypatch):
    monkeypatch.setenv("REPORTING_API_BURST_PER_SECOND", "5")
    codes = [site.get("/api/v1/whoami", headers=site.key_headers) for _ in range(12)]
    late = [answer for answer in codes if answer.status_code == 429]
    assert late and late[0].headers["retry-after"] == "1" and "one second" in late[0].json()["detail"]


def test_flows_run_a_message_once_and_so_many_a_minute(setup, monkeypatch):  # noqa: F811
    key = setup.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "n8n"}).json()
    made = make(setup, [{"id": "s1", "type": "email", "to": "a@example.com", "subject": "Hi"}],
                {"type": "webhook", "apiKeys": [key["key"]["id"]]}, name="Once")
    url, head = f"/api/v1/flows/{made['flow']['id']}/trigger", {"X-API-Key": key["secret"], "Idempotency-Key": "order-7"}
    setup.cookies.clear()
    first, again = (setup.post(url, headers=head, json={}).json() for _ in range(2))
    assert first["runId"] == again["runId"] and again["repeated"] is True
    assert flows.wait_idle() and len(setup.mails) == 1
    monkeypatch.setenv("REPORTING_FLOW_PER_MINUTE", "3")
    codes = []
    for _ in range(6):
        codes.append(setup.post(url, headers={"X-API-Key": key["secret"]}, json={}).status_code)
        flows.wait_idle()
    assert codes.count(202) == 2 and codes[-1] == 429
    assert not flows._waiting


def test_one_flow_never_fills_the_queue(setup, monkeypatch):  # noqa: F811
    made = make(setup, [{"id": "s1", "type": "email", "to": "a@example.com", "subject": "Hi"}], name="Busy")["flow"]
    monkeypatch.setattr(background, "submit", lambda *_args: object())
    started = [flows.start(made, "manual", {}) for _ in range(flows.MAX_OF_ONE_FLOW + 3)]
    assert sum(run is not None for run in started) == flows.MAX_OF_ONE_FLOW
    flows._waiting.clear()


def test_an_automation_has_a_limit(monkeypatch):
    monkeypatch.setenv("REPORTING_AUTOMATION_PER_MINUTE", "2")
    monkeypatch.setattr(automations, "_active", lambda: [{"id": f"au-{time.time()}", "name": "x", "events": ["report.published"]}] * 5)
    sent = []
    monkeypatch.setattr(background, "submit", lambda *args: sent.append(args) or object())
    assert automations.emit("report.published", {}) == 2 and len(sent) == 2
