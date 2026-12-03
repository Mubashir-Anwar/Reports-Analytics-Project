"""Password recovery: e-mailed 6-digit codes, super admin recovery codes, password history and the e-mails."""
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN_HEADERS, PASSWORD, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client, login  # noqa: E402,F401


@pytest.fixture
def mail(monkeypatch):
    """Every e-mail, at once: (recipients, subject, text)."""
    from backend.app.jobs import mailer
    from backend.app.security import recovery
    sent = []
    monkeypatch.setattr(recovery, "MAIL_IN_BACKGROUND", False)
    monkeypatch.setattr(mailer, "configured", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, attachment=None: sent.append((sorted(to), subject, text)))
    return sent


def ask_code(client, mail, who="ali"):
    client.post("/api/server/forgot-password", json={"username": who, "method": "email_code"})
    found = [item for item in mail if item[1].startswith("Your password code")]
    return found[-1][1].rsplit(" ", 1)[1]


def reset(client, code, password="Fresh-passw0rd-1", who="ali"):
    return client.post("/api/server/reset-password", json={"username": who, "code": code, "password": password})


# ---------------------------------------------------------------- e-mailed code
def test_the_emailed_code_works_once_and_signs_old_sessions_out(client, mail):
    make_user(client, "ali", ["runner"])
    sign_in(client, "ali")
    old_cookies = dict(client.cookies)
    code = ask_code(client, mail)
    assert reset(client, code).json()["username"] == "ali"
    assert reset(client, code, "Other-passw0rd-2").status_code == 400                  # once
    client.cookies.clear()
    client.cookies.update(old_cookies)
    assert client.get("/api/server/me").status_code == 401                            # the old session is gone
    client.cookies.clear()
    assert login(client, "ali", "Fresh-passw0rd-1").status_code == 200
    changed = [item for item in mail if item[1] == "Your password was changed"]
    assert changed and changed[-1][0] == ["ali@example.com"] and "e-mailed" in changed[-1][2]


def test_five_wrong_codes_end_the_request(client, mail):
    make_user(client, "ali", ["runner"])
    code = ask_code(client, mail)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert reset(client, wrong).status_code == 400
    assert reset(client, code).status_code == 400                                       # even the right one now
    assert login(client, "ali", PASSWORD).status_code == 200


def test_an_old_code_stops_after_its_minutes(client, mail):
    make_user(client, "ali", ["runner"])
    from backend.app.db import entities as ent, model
    code = ask_code(client, mail)
    db = ent.get_entities()
    row = next(item for item in db.find(ent.PASSWORD_RESETS) if item["method"] == "email_code")
    db.put(ent.PASSWORD_RESETS, {**row, "expiresAt": model.now() - timedelta(seconds=1)})
    assert reset(client, code).status_code == 400


def test_a_new_request_replaces_the_code_and_the_code_is_never_stored(client, mail):
    make_user(client, "ali", ["runner"])
    first = ask_code(client, mail)
    second = ask_code(client, mail)
    from backend.app.db import entities as ent
    rows = ent.get_entities().find(ent.PASSWORD_RESETS)
    assert all(second not in str(row) for row in rows)                                  # only a hash
    if first != second:
        assert reset(client, first).status_code == 400
    assert reset(client, second).status_code == 200


def test_the_code_minutes_come_from_admin_limits(client, mail, monkeypatch):
    make_user(client, "ali", ["runner"])
    from backend.app import limits
    assert limits.BY_ENV["REPORTING_RESET_CODE_MINUTES"].group == limits.BY_ENV["REPORTING_RESET_APPROVAL_HOURS"].group == "signin"
    assert limits.value("REPORTING_RESET_CODE_MINUTES") == 10 and limits.value("REPORTING_RESET_APPROVAL_HOURS") == 24
    monkeypatch.setenv("REPORTING_RESET_CODE_MINUTES", "3")
    limits._CACHE["value"] = None
    assert client.post("/api/server/forgot-password", json={"username": "ali", "method": "email_code"}).json()["minutes"] == 3
    assert any("within 3 minutes" in item[2] for item in mail)


def test_every_request_is_emailed_to_the_administrators(client, mail, monkeypatch):
    monkeypatch.setenv("REPORTING_ALERT_EMAIL", "alerts@example.com")
    make_user(client, "boss", ["admin"], super_admin=True)
    make_user(client, "helper", ["admin"])
    make_user(client, "ali", ["runner"])
    client.post("/api/server/forgot-password", json={"username": "ali", "method": "admin_approval"})
    notice = next(item for item in mail if item[1] == "Password reset asked for ali")
    assert notice[0] == ["alerts@example.com", "boss@example.com", "helper@example.com"]
    before = len(mail)
    client.post("/api/server/forgot-password", json={"username": "nobody", "method": "admin_approval"})
    assert len(mail) == before                                                         # unknown accounts: nothing


def test_the_answer_is_the_same_for_every_account(client, mail):
    make_user(client, "boss", ["admin"], super_admin=True)
    make_user(client, "ali", ["runner"])
    answers = [client.post("/api/server/forgot-password", json={"username": who, "method": "email_code"}).json()
               for who in ("ali", "nobody", "boss")]
    assert answers[0] == answers[1] == answers[2]


# ---------------------------------------------------------------- super admins
def test_a_super_admin_gets_no_email_code_and_no_approval(client, mail):
    make_user(client, "boss", ["admin"], super_admin=True)
    make_user(client, "chief", ["admin"], super_admin=True)
    client.post("/api/server/forgot-password", json={"username": "boss", "method": "email_code"})
    client.post("/api/server/forgot-password", json={"username": "boss", "method": "admin_approval"})
    assert not [item for item in mail if item[1].startswith("Your password code")]
    from backend.app.db import entities as ent
    assert ent.get_entities().find(ent.PASSWORD_RESETS) == []
    assert any(item[1] == "Password reset asked for boss" and item[0] == ["chief@example.com"] for item in mail)


def test_recovery_codes_set_a_new_password_once_each(client, mail):
    make_user(client, "boss", ["admin"], super_admin=True)
    sign_in(client, "boss")
    assert client.get("/api/server/account/recovery-codes").json() == {"superAdmin": True, "left": 0, "total": 0, "madeAt": ""}
    assert client.get("/api/server/me").json()["recoveryCodesLeft"] == 0
    assert client.post("/api/server/account/recovery-codes", json={"currentPassword": "wrong"}).status_code == 403
    made = client.post("/api/server/account/recovery-codes", json={"currentPassword": PASSWORD}).json()
    codes = made["codes"]
    assert len(codes) == 10 and len(set(codes)) == 10 and made["left"] == 10
    from backend.app.db import entities as ent
    assert all(code.replace("-", "") not in str(ent.get_entities().find(ent.RECOVERY_CODES)) for code in codes)
    client.post("/api/server/logout", json={})
    client.cookies.clear()
    answer = client.post("/api/server/recover", json={"username": "boss", "code": codes[0].lower(), "password": "Boss-new-passw0rd"})
    assert answer.status_code == 200 and answer.json()["codesLeft"] == 9
    again = client.post("/api/server/recover", json={"username": "boss", "code": codes[0], "password": "Boss-other-passw0rd"})
    assert again.status_code == 400                                                    # each code works once
    assert login(client, "boss", "Boss-new-passw0rd").status_code == 200
    assert client.get("/api/server/me").json()["recoveryCodesLeft"] == 9
    assert any("Recovery codes left: 9" in item[2] for item in mail if item[1] == "Your password was changed")
    # new codes: the old ones stop
    fresh = client.post("/api/server/account/recovery-codes", json={"currentPassword": "Boss-new-passw0rd"}).json()["codes"]
    client.cookies.clear()
    assert client.post("/api/server/recover", json={"username": "boss", "code": codes[1], "password": "Boss-third-passw0rd"}).status_code == 400
    assert client.post("/api/server/recover", json={"username": "boss", "code": fresh[1], "password": "Boss-third-passw0rd"}).status_code == 200


def test_recovery_codes_are_only_for_super_admins(client, mail):
    make_user(client, "ali", ["admin"])
    sign_in(client, "ali")
    assert client.get("/api/server/account/recovery-codes").json()["superAdmin"] is False
    assert client.post("/api/server/account/recovery-codes", json={"currentPassword": PASSWORD}).status_code == 403
    assert "recoveryCodesLeft" not in client.get("/api/server/me").json()


def test_wrong_recovery_codes_are_limited(client, mail):
    make_user(client, "boss", ["admin"], super_admin=True)
    sign_in(client, "boss")
    good = client.post("/api/server/account/recovery-codes", json={"currentPassword": PASSWORD}).json()["codes"][0]
    client.cookies.clear()
    for _ in range(5):
        assert client.post("/api/server/recover", json={"username": "boss", "code": "AAAAA-AAAAA", "password": "Boss-new-passw0rd"}).status_code == 400
    assert client.post("/api/server/recover", json={"username": "boss", "code": good, "password": "Boss-new-passw0rd"}).status_code == 429
    assert client.post("/api/server/recover", json={"username": "nobody", "code": good, "password": "Boss-new-passw0rd"}).status_code == 429


def test_a_too_short_password_keeps_the_recovery_code(client, mail):
    make_user(client, "boss", ["admin"], super_admin=True)
    sign_in(client, "boss")
    code = client.post("/api/server/account/recovery-codes", json={"currentPassword": PASSWORD}).json()["codes"][0]
    client.cookies.clear()
    assert client.post("/api/server/recover", json={"username": "boss", "code": code, "password": "short"}).status_code == 422
    assert client.post("/api/server/recover", json={"username": "boss", "code": code, "password": "Boss-new-passw0rd"}).status_code == 200


# ---------------------------------------------------------------- password history
def test_none_of_the_last_five_passwords_comes_back(client, mail):
    make_user(client, "ali", ["runner"])
    sign_in(client, "ali")
    current = PASSWORD
    for number in range(1, 6):
        new = f"Number-{number}-passw0rd"
        answer = client.post("/api/server/account/password", json={"currentPassword": current, "newPassword": new})
        assert answer.status_code == 200, answer.text
        current = new
    for old in ("Number-2-passw0rd", "Number-4-passw0rd"):                          # among the last 5
        answer = client.post("/api/server/account/password", json={"currentPassword": current, "newPassword": old})
        assert answer.status_code == 422 and "last 5" in answer.json()["detail"]
    code = ask_code(client, mail)
    assert reset(client, code, "Number-3-passw0rd").status_code == 422                # the forgot-password way too
    assert reset(client, code, "Number-1-passw0rd").status_code == 422                # the 5th last
    assert reset(client, code, PASSWORD).status_code == 200                           # 6 passwords ago: allowed again
    from backend.app.db import entities as ent
    assert len(ent.get_entities().find(ent.PASSWORD_HISTORY)) == 4                    # no more than needed are kept


def test_an_administrator_setting_a_password_mails_the_owner(client, mail):
    make_user(client, "ali", ["runner"])
    assert client.put("/api/admin/users/ali", headers=ADMIN_HEADERS, json={"password": PASSWORD}).status_code == 200
    assert any(item[0] == ["ali@example.com"] and "by an administrator" in item[2] for item in mail if item[1] == "Your password was changed")


def test_a_deleted_user_takes_codes_and_history_along(client, mail):
    make_user(client, "boss", ["admin"], super_admin=True)
    make_user(client, "chief", ["admin"], super_admin=True)
    sign_in(client, "boss")
    client.post("/api/server/account/recovery-codes", json={"currentPassword": PASSWORD})
    client.post("/api/server/account/password", json={"currentPassword": PASSWORD, "newPassword": "Boss-new-passw0rd"})
    client.cookies.clear()
    assert client.delete("/api/admin/users/boss", headers=ADMIN_HEADERS).status_code == 200
    from backend.app.db import entities as ent
    db = ent.get_entities()
    assert db.find(ent.RECOVERY_CODES) == [] and db.find(ent.PASSWORD_HISTORY) == []


def test_the_schema_reaches_version_13():
    from backend.app.db import sql
    assert sql.ENTITY_MIGRATIONS[-1][0] == 13
