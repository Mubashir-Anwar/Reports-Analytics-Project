"""/admin → Users → Add many: POST /api/admin/users/bulk.

Every row is checked like one new account (name, e-mail, rights the caller may give, password); a check run creates
nothing; bad rows are reported and skipped while the good ones are created; generated passwords are returned once and
work; an administrator who is not a super admin cannot make administrators this way either; size limit.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN_HEADERS, PASSWORD, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client, login  # noqa: E402,F401

URL = "/api/admin/users/bulk"


def names(client):
    return {u["username"]: u for u in client.get("/api/admin/users", headers=ADMIN_HEADERS).json()["users"]}


def test_check_then_create_with_rights_per_row(client):
    make_user(client, "taken", ["server"])
    rows = [
        {"username": "ali.khan", "fullName": "Ali Khan", "email": "ali@example.com", "rights": ["designer", "query"]},
        {"username": "sara", "email": "sara@example.com", "rights": ["server", "runner"], "password": PASSWORD},
        {"username": "taken", "email": "t2@example.com", "rights": ["server"]},                  # name in use
        {"username": "ALI.KHAN", "email": "x@example.com", "rights": ["server"]},                # twice in the list
        {"username": "bob", "email": "ali@example.com", "rights": ["server"]},                   # e-mail twice
        {"username": "x", "email": "x1@example.com", "rights": ["server"]},                      # name too short
        {"username": "rooty", "email": "r@example.com", "rights": ["root"]},                     # unknown right
        {"username": "nomail", "rights": ["server"]},                                            # e-mail needed
        {"username": "weak", "email": "w@example.com", "rights": ["server"], "password": "short"},
    ]
    check = client.post(URL, headers=ADMIN_HEADERS, json={"users": rows, "dryRun": True})
    assert check.status_code == 200, check.text
    body = check.json()
    assert body["dryRun"] is True and body["created"] == 0 and body["failed"] == 7
    status = [(r["row"], r["status"], r.get("field", "")) for r in body["results"]]
    assert status == [(1, "ok", ""), (2, "ok", ""), (3, "error", "username"), (4, "error", "username"), (5, "error", "email"),
                      (6, "error", "username"), (7, "error", ""), (8, "error", ""), (9, "error", "")]
    assert body["results"][0]["rights"] == ["designer", "query"]
    assert "password" not in body["results"][0], "a check run makes no password"
    assert "ali.khan" not in names(client), "a check run creates nothing"

    made = client.post(URL, headers=ADMIN_HEADERS, json={"users": rows}).json()
    assert made["created"] == 2 and made["failed"] == 7
    first, second = made["results"][0], made["results"][1]
    assert first["status"] == "created" and len(first["password"]) == 14, "no password given: one is made and returned once"
    assert second["status"] == "created" and "password" not in second, "a typed password is never sent back"
    users = names(client)
    assert users["ali.khan"]["rights"] == ["designer", "query"] and users["ali.khan"]["fullName"] == "Ali Khan"
    assert sorted(users["sara"]["rights"]) == ["runner", "server"]
    assert users["ali.khan"]["mustChangePassword"] and users["sara"]["mustChangePassword"]
    assert login(client, "ali.khan", first["password"]).status_code == 200, "the generated password works"

    again = client.post(URL, headers=ADMIN_HEADERS, json={"users": rows[:1]}).json()
    assert again["created"] == 0 and again["results"][0]["field"] == "username"


def test_only_a_super_admin_makes_administrators(client):
    make_user(client, "helper", ["admin"])
    sign_in(client, "helper")
    answer = client.post(URL, json={"users": [
        {"username": "plain", "email": "plain@example.com", "rights": ["server"]},
        {"username": "boss2", "email": "boss2@example.com", "rights": ["admin"]},
        {"username": "boss3", "email": "boss3@example.com", "rights": [], "superAdmin": True},
    ]})
    assert answer.status_code == 200, answer.text
    results = answer.json()["results"]
    assert [r["status"] for r in results] == ["created", "error", "error"]
    assert "super admin" in results[1]["message"]
    users = names(client)
    assert "plain" in users and "boss2" not in users and "boss3" not in users

    make_user(client, "viewer", ["server"])
    sign_in(client, "viewer")
    assert client.post(URL, json={"users": [{"username": "sneaky", "email": "s@example.com", "rights": ["admin"]}]}).status_code in (401, 403)


def test_shape_and_limits(client):
    assert client.post(URL, headers=ADMIN_HEADERS, json={"users": []}).status_code == 422
    assert client.post(URL, headers=ADMIN_HEADERS, json={"users": "ali"}).status_code == 422
    many = [{"username": f"user{i}", "email": f"u{i}@example.com", "rights": ["server"]} for i in range(201)]
    assert client.post(URL, headers=ADMIN_HEADERS, json={"users": many}).status_code == 413
    odd = client.post(URL, headers=ADMIN_HEADERS, json={"users": ["not a row", {"username": "noemail", "rights": ["server"]}], "requireEmail": False}).json()
    assert [r["status"] for r in odd["results"]] == ["error", "created"], "a row that is not an object is reported, e-mail can be optional"
