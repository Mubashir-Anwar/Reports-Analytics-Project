"""Sign-in page: "Request an account" and the safe failure message.

* anyone may ask for an account with their details, the parts they need and their own password; the answer is the
  same whether the name is free or not, and never says that an e-mail address is already used;
* the request waits in Admin → Users → Requests; approving makes the account with the requester's own password and
  the rights the administrator kept; rejecting closes it; admin rights can never be asked for;
* a wrong password and an unknown username get the same message, which points to "Request an account".
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN_HEADERS, PASSWORD, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client, login  # noqa: E402,F401

ASK = {"fullName": "Sana Malik", "username": "sana", "email": "sana@example.com", "phone": "+92 300 7654321",
       "rights": ["designer", "query"], "note": "Finance reports", "password": "Sana-chooses-1"}


def _requests(client):  # noqa: F811
    return client.get("/api/admin/account-requests", headers=ADMIN_HEADERS).json()


def test_the_help_lists_the_parts_without_admin(client):  # noqa: F811
    help_ = client.get("/api/server/account-request-help").json()
    assert help_["enabled"] is True
    ids = [item["id"] for item in help_["rights"]]
    assert "designer" in ids and "admin" not in ids


def test_request_then_approve_signs_in_with_the_chosen_password(client):  # noqa: F811
    sent = client.post("/api/server/account-requests", json=ASK)
    assert sent.status_code == 200, sent.text
    assert "administrator" in sent.json()["message"]
    data = _requests(client)
    assert data["waiting"] == 1
    item = data["requests"][0]
    assert item["username"] == "sana" and item["rights"] == ["designer", "query"] and "hash" not in item and "salt" not in item
    assert login(client, "sana", ASK["password"]).status_code == 401          # nothing yet
    approved = client.post(f"/api/admin/account-requests/{item['requestId']}/approve", headers=ADMIN_HEADERS, json={"rights": ["query"]})
    assert approved.status_code == 200, approved.text
    assert approved.json()["user"]["rights"] == ["query"]
    signed = login(client, "sana", ASK["password"])
    assert signed.status_code == 200 and signed.json()["mustChangePassword"] is False and signed.json()["rights"] == ["query"]
    again = client.post(f"/api/admin/account-requests/{item['requestId']}/approve", headers=ADMIN_HEADERS, json={})
    assert again.status_code == 409


def test_reject_closes_the_request(client):  # noqa: F811
    client.post("/api/server/account-requests", json=ASK)
    item = _requests(client)["requests"][0]
    assert client.post(f"/api/admin/account-requests/{item['requestId']}/reject", headers=ADMIN_HEADERS, json={"reason": "Not staff"}).json() == {"status": "rejected"}
    assert _requests(client)["requests"][0]["status"] == "rejected" and login(client, "sana", ASK["password"]).status_code == 401


def test_the_answer_never_tells_what_is_taken(client):  # noqa: F811
    make_user(client, "ali", ["runner"])
    free = client.post("/api/server/account-requests", json=ASK).json()
    taken = client.post("/api/server/account-requests", json={**ASK, "username": "ali", "email": "ali@example.com"}).json()
    assert free == taken
    waiting = {item["username"]: item for item in _requests(client)["requests"]}
    assert waiting["ali"]["taken"] is True and waiting["sana"]["taken"] is False


def test_admin_cannot_be_asked_for_and_fields_are_checked(client):  # noqa: F811
    assert client.post("/api/server/account-requests", json={**ASK, "rights": ["admin"]}).status_code == 422
    assert client.post("/api/server/account-requests", json={**ASK, "rights": []}).status_code == 422
    assert client.post("/api/server/account-requests", json={**ASK, "email": "nope"}).status_code == 422
    assert client.post("/api/server/account-requests", json={**ASK, "fullName": " "}).status_code == 422
    assert client.post("/api/server/account-requests", json={**ASK, "password": "short"}).status_code == 422


def test_requests_are_limited_per_computer(client):  # noqa: F811
    for number in range(3):
        assert client.post("/api/server/account-requests", json={**ASK, "username": f"user{number}"}).status_code == 200
    assert client.post("/api/server/account-requests", json={**ASK, "username": "user9"}).status_code == 429


def test_only_administrators_see_and_decide(client):  # noqa: F811
    make_user(client, "maker", ["designer"])
    client.post("/api/server/account-requests", json=ASK)
    sign_in(client, "maker")
    assert client.get("/api/admin/account-requests").status_code == 403
    client.cookies.clear()
    assert client.get("/api/admin/account-requests").status_code in (401, 403)


def test_switched_off_requests_are_refused(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("REPORTING_ACCOUNT_REQUESTS", "off")
    assert client.get("/api/server/account-request-help").json() == {"enabled": False, "rights": []}
    assert client.post("/api/server/account-requests", json=ASK).status_code == 403


def test_wrong_password_and_unknown_name_say_the_same(client):  # noqa: F811
    make_user(client, "ali", ["runner"])
    wrong = login(client, "ali", "wrong-password").json()["detail"]
    unknown = login(client, "nobody", "wrong-password").json()["detail"]
    assert wrong["message"].split(". ")[:2] == unknown["message"].split(". ")[:2]
    assert "request an account" in wrong["message"]
    assert PASSWORD  # the shared fixture password stays usable for the other tests
