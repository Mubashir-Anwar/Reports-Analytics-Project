"""Sign-in page: "Request an account" and the safe failure message.

* anyone may ask for an account with their details, the parts they need and their own password; the answer is the
  same whether the name is free or not, and never says that an e-mail address is already used;
* the request waits in Admin → Users → Requests; approving makes the account with the requester's own password and
  the rights the administrator kept; rejecting closes it; admin rights can never be asked for;
* a wrong password and an unknown username get the same message, which points to "Request an account";
* against bots: a one-time signed form token that must be a few seconds old, a hidden field only bots fill, limits per
  computer and for everyone, and the same details sent again are not stored twice (nor e-mailed twice).
"""
import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN_HEADERS, PASSWORD, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client, login  # noqa: E402,F401

ASK = {"fullName": "Sana Malik", "username": "sana", "email": "sana@example.com", "phone": "+92 300 7654321",
       "rights": ["designer", "query"], "note": "Finance reports", "password": "Sana-chooses-1"}


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setenv("REPORTING_ACCOUNT_REQUEST_MIN_SECONDS", "0")      # tests fill the form at once


def _ask(client, body, form=None):  # noqa: F811
    """Post the form the way the page does: with a fresh form token from the help call."""
    if form is None:
        form = client.get("/api/server/account-request-help").json().get("form")
    return client.post("/api/server/account-requests", json={**body, "form": form})


def _requests(client):  # noqa: F811
    return client.get("/api/admin/account-requests", headers=ADMIN_HEADERS).json()


def test_the_help_lists_the_parts_without_admin(client):  # noqa: F811
    help_ = client.get("/api/server/account-request-help").json()
    assert help_["enabled"] is True
    ids = [item["id"] for item in help_["rights"]]
    assert "designer" in ids and "admin" not in ids


def test_request_then_approve_signs_in_with_the_chosen_password(client):  # noqa: F811
    sent = _ask(client, ASK)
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
    _ask(client, ASK)
    item = _requests(client)["requests"][0]
    assert client.post(f"/api/admin/account-requests/{item['requestId']}/reject", headers=ADMIN_HEADERS, json={"reason": "Not staff"}).json() == {"status": "rejected"}
    assert _requests(client)["requests"][0]["status"] == "rejected" and login(client, "sana", ASK["password"]).status_code == 401


def test_the_answer_never_tells_what_is_taken(client):  # noqa: F811
    make_user(client, "ali", ["runner"])
    free = _ask(client, ASK).json()
    taken = _ask(client, {**ASK, "username": "ali", "email": "ali@example.com"}).json()
    assert free == taken
    waiting = {item["username"]: item for item in _requests(client)["requests"]}
    assert waiting["ali"]["taken"] is True and waiting["sana"]["taken"] is False


def test_admin_cannot_be_asked_for_and_fields_are_checked(client):  # noqa: F811
    assert _ask(client, {**ASK, "rights": ["admin"]}).status_code == 422
    assert _ask(client, {**ASK, "rights": []}).status_code == 422
    assert _ask(client, {**ASK, "email": "nope"}).status_code == 422
    assert _ask(client, {**ASK, "fullName": " "}).status_code == 422
    assert _ask(client, {**ASK, "password": "short"}).status_code == 422


def test_requests_are_limited_per_computer(client):  # noqa: F811
    for number in range(3):
        assert _ask(client, {**ASK, "username": f"user{number}"}).status_code == 200
    assert _ask(client, {**ASK, "username": "user9"}).status_code == 429


def test_only_administrators_see_and_decide(client):  # noqa: F811
    make_user(client, "maker", ["designer"])
    _ask(client, ASK)
    sign_in(client, "maker")
    assert client.get("/api/admin/account-requests").status_code == 403
    client.cookies.clear()
    assert client.get("/api/admin/account-requests").status_code in (401, 403)


def test_switched_off_requests_are_refused(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("REPORTING_ACCOUNT_REQUESTS", "off")
    assert client.get("/api/server/account-request-help").json() == {"enabled": False, "rights": []}
    assert _ask(client, ASK).status_code == 403


def test_wrong_password_and_unknown_name_say_the_same(client):  # noqa: F811
    make_user(client, "ali", ["runner"])
    wrong = login(client, "ali", "wrong-password").json()["detail"]
    unknown = login(client, "nobody", "wrong-password").json()["detail"]
    assert wrong["message"].split(". ")[:2] == unknown["message"].split(". ")[:2]
    assert "request an account" in wrong["message"]
    assert PASSWORD  # the shared fixture password stays usable for the other tests


def test_the_form_token_is_needed_once_and_not_too_fast(client, monkeypatch):  # noqa: F811
    assert client.post("/api/server/account-requests", json=ASK).status_code == 400          # no token: a script
    assert _ask(client, ASK, form="1.abc.def").status_code == 400                             # made up
    form = client.get("/api/server/account-request-help").json().get("form")
    assert _ask(client, {**ASK, "email": "nope"}, form=form).status_code == 422               # a field error keeps it usable
    assert _ask(client, ASK, form=form).status_code == 200
    assert _ask(client, {**ASK, "username": "other", "email": "o@example.com"}, form=form).status_code == 400  # used up
    monkeypatch.setenv("REPORTING_ACCOUNT_REQUEST_MIN_SECONDS", "30")
    assert _ask(client, {**ASK, "username": "quick", "email": "q@example.com"}).status_code == 429             # posted at once


def test_the_hidden_field_drops_a_bot_quietly(client):  # noqa: F811
    person = _ask(client, ASK).json()
    bot = _ask(client, {**ASK, "username": "bot1", "email": "bot@example.com", "website": "http://spam.example"})
    assert bot.status_code == 200 and bot.json() == person                                    # same answer: it learns nothing
    assert [item["username"] for item in _requests(client)["requests"]] == ["sana"]


def test_the_same_details_are_kept_once(client):  # noqa: F811
    first = _ask(client, ASK).json()
    for again in ({**ASK, "username": "sana3", "email": "S.A.N.A+bot@Example.com"},   # the same mailbox written differently
                  {**ASK, "email": "other@example.com"}):                      # same username, other e-mail
        assert _ask(client, again).json() == first
    data = _requests(client)
    assert data["waiting"] == 1 and len(data["requests"]) == 1


def test_a_rejected_person_cannot_ask_again_the_same_day(client):  # noqa: F811
    _ask(client, ASK)
    item = _requests(client)["requests"][0]
    client.post(f"/api/admin/account-requests/{item['requestId']}/reject", headers=ADMIN_HEADERS, json={})
    assert _ask(client, {**ASK, "username": "sana-again"}).status_code == 200
    assert [row["status"] for row in _requests(client)["requests"]] == ["rejected"]


def test_everyone_together_is_limited_and_admins_get_one_mail(client, monkeypatch):  # noqa: F811
    from backend.app.security import recovery
    mails = []
    monkeypatch.setattr(recovery, "_send", lambda to, subject, body: mails.append(subject))
    monkeypatch.setenv("REPORTING_ACCOUNT_REQUESTS_PER_HOUR", "2")
    assert _ask(client, ASK).status_code == 200
    assert _ask(client, {**ASK, "username": "omar", "email": "omar@example.com"}).status_code == 200
    third = _ask(client, {**ASK, "username": "zara", "email": "zara@example.com"})
    assert third.status_code == 429 and "right now" in third.json()["detail"]
    assert _requests(client)["waiting"] == 2 and len(mails) == 1                               # one e-mail per 10 minutes
