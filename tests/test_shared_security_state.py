"""Sign-in safety when several requests, threads or instances act at the same moment (security/shared_state.py, tokens.py,
form_guard.py): a one-time thing works once, and no counted try, sign-out or refresh token is lost.

Every race starts behind a barrier, so all threads are inside the same step together: nothing here depends on sleeping."""
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT))

from test_access_rights import ADMIN_HEADERS, PASSWORD, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client, login  # noqa: E402,F401

from backend.app.db import entities as ent  # noqa: E402
from backend.app.security import form_guard, shared_state, tokens  # noqa: E402

THREADS = 12


@pytest.fixture(params=["files", "sql", "mongodb"])
def storage(request, tmp_path, monkeypatch):
    """Each place the service may keep its data, empty."""
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REPORTING_STORAGE", request.param)
    ent.reset_cache()
    drop = None
    if request.param == "sql":
        pytest.importorskip("sqlalchemy")
        monkeypatch.setenv("REPORTING_STORAGE_URL", f"sqlite:///{(tmp_path / 'system.db').as_posix()}")
    if request.param == "mongodb":
        server = os.getenv("MONGO_TEST_URL")
        if not server:
            pytest.skip("MONGO_TEST_URL is not set")
        name = f"rs_test_security_{os.getpid()}"
        monkeypatch.setenv("REPORTING_STORAGE_URL", f"{server.rstrip('/')}/{name}")
        from pymongo import MongoClient
        drop = lambda: MongoClient(server).drop_database(name)  # noqa: E731
        drop()
    yield request.param
    ent.reset_cache()
    if drop:
        drop()


def together(work, count=THREADS):
    """work(i) in `count` threads that start at the same moment; the results (an exception is a result too)."""
    barrier = threading.Barrier(count)

    def one(index):
        barrier.wait(30)
        try:
            return work(index)
        except Exception as exc:  # noqa: BLE001 - looked at by the test
            return exc
    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(one, range(count)))


# ---------------------------------------------------------------- used once
def test_of_many_claims_exactly_one_wins(storage):
    assert sorted(map(str, together(lambda _i: shared_state.claim_once("the-one", 60)))) == ["False"] * (THREADS - 1) + ["True"]
    assert shared_state.claim_once("another", 60) is True
    shared_state.give_back("the-one")
    assert shared_state.claim_once("the-one", 60) is True


def test_a_form_token_is_used_up_by_exactly_one_request(storage, monkeypatch):
    monkeypatch.setenv("REPORTING_SESSION_SECRET", "x" * 40)
    key = form_guard.check_token(form_guard.make_token("t"), "t", 0)
    results = together(lambda _i: form_guard.use_up(key))
    assert results.count(None) == 1
    refused = [r for r in results if r is not None]
    assert all(isinstance(r, HTTPException) and r.status_code == 400 and r.detail == form_guard.SENT_ALREADY for r in refused), refused


CLAIM = """
import sys
from backend.app.security import shared_state
shared_state.claimed_at("warm-up")
print("ready", flush=True)
sys.stdin.readline()
print(sum(shared_state.claim_once(f"key-{i}", 600) for i in range(25)), flush=True)
"""


@pytest.mark.parametrize("storage", ["files", "sql"], indirect=True)
def test_separate_processes_share_one_claim(storage, tmp_path):
    """Real instances: four processes on one storage, let go together. Each of 25 keys is taken by one of them."""
    shared_state.claimed_at("make the tables first")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    started = [subprocess.Popen([sys.executable, "-c", CLAIM], cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
               for _ in range(4)]
    try:
        assert all(p.stdout.readline().strip() == "ready" for p in started)
        for process in started:
            process.stdin.write("go\n")
            process.stdin.flush()
        wins = [int(p.stdout.readline()) for p in started]
    finally:
        for process in started:
            process.kill()
            process.wait()
    assert sum(wins) == 25, wins


def test_a_storage_error_refuses_it_never_lets_it_through(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("REPORTING_ACCOUNT_REQUEST_MIN_SECONDS", "0")
    form = client.get("/api/server/account-request-help").json()["form"]

    def broken(*_args, **_kwargs):
        raise OSError("the database is away")
    monkeypatch.setattr(shared_state, "claim_once", broken)
    with pytest.raises(OSError):
        client.post("/api/server/account-requests", json={**ASK, "form": form})
    monkeypatch.undo()
    from backend.app.storage.store import get_store
    assert get_store().keys("people/account-requests") == []


ASK = {"fullName": "Sana Malik", "username": "sana", "email": "sana@example.com", "phone": "", "rights": ["query"],
       "note": "", "password": "Sana-chooses-1"}


def test_the_same_form_sent_many_times_at_once_makes_one_request(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("REPORTING_ACCOUNT_REQUEST_MIN_SECONDS", "0")
    form = client.get("/api/server/account-request-help").json()["form"]
    answers = together(lambda i: client.post("/api/server/account-requests", json={
        **ASK, "username": f"sana{i}", "email": f"sana{i}@example.com", "form": form}).status_code, 8)
    assert sorted(answers) == [200] + [400] * 7
    assert client.get("/api/admin/account-requests", headers=ADMIN_HEADERS).json()["waiting"] == 1


def test_a_field_error_leaves_the_form_usable(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("REPORTING_ACCOUNT_REQUEST_MIN_SECONDS", "0")
    form = client.get("/api/server/account-request-help").json()["form"]
    assert client.post("/api/server/account-requests", json={**ASK, "email": "no", "form": form}).status_code == 422
    assert client.post("/api/server/account-requests", json={**ASK, "form": form}).status_code == 200
    assert client.post("/api/server/account-requests", json={**ASK, "form": form}).status_code == 400


def test_an_old_account_request_document_is_still_read(client):  # noqa: F811
    """Requests stored by an earlier version (one document for all) can still be seen and decided."""
    from backend.app.storage.store import get_store
    get_store().write_json("people/account-requests.json", {"requests": [
        {"requestId": "old1", "username": "older", "fullName": "Older", "email": "o@example.com", "rights": ["query"], "salt": "s",
         "hash": "h", "status": "waiting", "requestedAt": "2026-12-01T00:00:00+00:00"}]}, private=True)
    assert client.get("/api/admin/account-requests", headers=ADMIN_HEADERS).json()["waiting"] == 1
    answers = together(lambda _i: client.post("/api/admin/account-requests/old1/reject", headers=ADMIN_HEADERS, json={}).status_code, 4)
    assert sorted(answers) == [200, 409, 409, 409]
    shown = client.get("/api/admin/account-requests", headers=ADMIN_HEADERS).json()
    assert shown["waiting"] == 0 and shown["requests"][0]["status"] == "rejected"
    assert "hash" not in get_store().read_json("people/account-requests/old1.json")       # a refused person's password is not kept


def test_an_approved_reset_link_works_once_also_at_the_same_moment(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("REPORTING_FORGOT_PASSWORD_MIN_SECONDS", "0")
    make_user(client, "ali", ["runner"])
    form = client.get("/api/server/password-help").json()["form"]
    client.post("/api/server/forgot-password", json={"username": "ali", "method": "admin_approval", "form": form})
    waiting = client.get("/api/admin/password-resets", headers=ADMIN_HEADERS).json()["requests"][0]
    link = client.post(f"/api/admin/password-resets/{waiting['resetId']}/approve", headers=ADMIN_HEADERS, json={}).json()["link"]
    reset = link.split("reset=")[1]
    weak = client.post("/api/server/reset-password", json={"token": reset, "password": "short"})
    assert weak.status_code == 422                                              # a refused password does not use the link up
    answers = together(lambda i: client.post("/api/server/reset-password", json={"token": reset, "password": f"Fresh-passw0rd-{i}"}).status_code, 6)
    assert sorted(answers) == [200] + [400] * 5


# ---------------------------------------------------------------- counted tries
def test_no_counted_try_is_lost(storage):
    together(lambda _i: shared_state.record_failure("198.51.100.7"))
    assert shared_state.recent_failures("198.51.100.7") == THREADS
    shared_state.clear_failures("198.51.100.7")
    assert shared_state.recent_failures("198.51.100.7") == 0


def test_passwords_guessed_at_the_same_moment_count_too(client):  # noqa: F811
    """The limit is 5: of 12 guesses sent together at most 5 may be told "wrong", the rest "locked"."""
    make_user(client, "ali", ["runner"])
    answers = together(lambda i: login(client, "ali", f"wrong-password-{i}").status_code)
    assert set(answers) <= {401, 429} and answers.count(401) <= 5, answers
    assert login(client, "ali", PASSWORD).status_code == 429                    # and the account is locked


def test_signing_in_does_not_wipe_the_count_of_other_names(client, monkeypatch):  # noqa: F811
    """Somebody with an account of their own cannot try other people's names without end by signing in in between."""
    make_user(client, "ali", ["runner"])
    for index in range(9):
        assert login(client, f"victim{index}", "wrong-password-1").status_code == 401
    assert login(client, "ali", PASSWORD).status_code == 200
    assert login(client, "victim9", "wrong-password-1").status_code == 401       # the tenth from this computer
    assert login(client, "victim10", "wrong-password-1").status_code == 429


def test_codes_guessed_at_the_same_moment_count_too(client, monkeypatch):  # noqa: F811
    from backend.app.jobs import mailer
    from backend.app.security import recovery
    monkeypatch.setenv("REPORTING_FORGOT_PASSWORD_MIN_SECONDS", "0")
    monkeypatch.setattr(recovery, "MAIL_IN_BACKGROUND", False)
    monkeypatch.setattr(mailer, "configured", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda *_a, **_k: None)
    from backend.app.routers import accounts
    compared = []
    real = accounts._code_digest
    monkeypatch.setattr(accounts, "_code_digest", lambda reset_id, code: compared.append(code) or real(reset_id, code))
    make_user(client, "ali", ["runner"])
    form = client.get("/api/server/password-help").json()["form"]
    client.post("/api/server/forgot-password", json={"username": "ali", "method": "email_code", "form": form})
    del compared[:]
    together(lambda i: client.post("/api/server/reset-password", json={"username": "ali", "code": f"00000{i}"[-6:], "password": "Fresh-passw0rd-1"}))
    assert len(compared) <= 5                                                    # only five were even looked at


# ---------------------------------------------------------------- sessions
def test_no_sign_out_is_lost(storage):
    together(lambda i: shared_state.revoke_session(f"session-{i}", 3600))
    assert all(shared_state.is_revoked(f"session-{i}") for i in range(THREADS))
    assert not shared_state.is_revoked("session-99")


def test_a_sign_out_of_an_earlier_version_still_counts(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path))
    import time

    from backend.app.storage.store import get_store
    get_store().write_json(shared_state.REVOKED_KEY, {"before": time.time() + 600})
    assert shared_state.is_revoked("before") and not shared_state.is_revoked("after")


def test_of_sign_ins_at_the_same_moment_one_session_stays(storage, monkeypatch):
    monkeypatch.setenv("REPORTING_SINGLE_SESSION_GRACE", "0")
    together(lambda i: shared_state.claim_session("ali", f"n{i}", "Firefox", 3600))
    left = [i for i in range(THREADS) if not shared_state.replaced(f"n{i}")]
    assert len(left) == 1, left
    assert shared_state.claim_session("ali", "later", "Chrome", 3600)["agent"] == "Firefox"
    assert shared_state.replaced(f"n{left[0]}")["agent"] == "Chrome"


def test_a_sign_in_overtaken_before_it_looks_does_not_end_the_newer_one(storage, monkeypatch):
    """The order the test above meets only now and then: the first sign-in has added its row, and a second one starts and
    ends (taking that row away) before the first looks who else is there. The second one must stay."""
    monkeypatch.setenv("REPORTING_SINGLE_SESSION_GRACE", "0")
    real_rows, real_now, later = shared_state._rows, shared_state._now, []
    monkeypatch.setattr(shared_state, "_now", lambda: real_now() + len(later))   # the second one is a second newer

    def rows(kind, subject=None):
        if kind == "active" and not later:
            later.append(True)
            assert shared_state.claim_session("ali", "second", "Chrome", 3600)["agent"] == "Firefox"
        return real_rows(kind, subject)
    monkeypatch.setattr(shared_state, "_rows", rows)
    assert shared_state.claim_session("ali", "first", "Firefox", 3600) is None   # it replaced nobody
    assert later and shared_state.replaced("first")["agent"] == "Chrome"
    assert shared_state.replaced("second") is None


def test_no_refresh_token_is_lost_and_one_is_rotated_once(storage):
    issued = together(lambda i: tokens.issue(f"user{i}", 0, f"family{i}", 3600))
    assert len({tokens.rotate(item)["n"] for item in issued}) == THREADS        # every sign-in kept its token
    token = tokens.issue("ali", 0, "ali-family", 3600)
    answers = together(lambda _i: tokens.rotate(token))
    assert all(item["ok"] for item in answers)                                  # parallel calls of one page: all go on
    assert sum(1 for item in answers if item["refresh"]) == 1                   # but one new token, not twelve
    assert len(tokens.sessions_of("ali")) == 1


def test_a_stolen_refresh_token_ends_the_session(storage, monkeypatch):
    token = tokens.issue("ali", 0, "fam", 3600)
    assert tokens.rotate(token)["refresh"]
    monkeypatch.setattr(tokens, "REUSE_GRACE_SECONDS", -1)
    again = tokens.rotate(token)
    assert again == {"ok": False, "reason": "reused", "u": "ali", "n": "fam"}
    assert tokens.sessions_of("ali") == [] and tokens.rotate(token)["reason"] == "unknown"


def test_a_refresh_token_of_an_earlier_version_works_once(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path))
    import time

    from backend.app.storage.store import get_store
    get_store().write_json(tokens.OLD_KEY, {tokens._digest("old-token"): {"u": "ali", "v": 3, "n": "f", "exp": time.time() + 600, "at": time.time()}})
    first = tokens.rotate("old-token")
    assert first["ok"] and first["v"] == 3 and tokens.rotate(first["refresh"])["ok"]
    monkeypatch.setattr(tokens, "REUSE_GRACE_SECONDS", -1)
    assert tokens.rotate("old-token")["reason"] == "reused"


def test_expired_rows_are_swept(storage, monkeypatch):
    shared_state._SWEPT.clear()
    shared_state.record_failure("a", 1)
    import time
    later = time.time() + 3600
    monkeypatch.setattr(time, "time", lambda: later)
    shared_state._SWEPT.clear()
    shared_state.record_failure("b", 60)
    db = ent.get_entities()
    assert [row["subject"] for row in db.find(ent.SECURITY_STATE, {"kind": "event"})] == ["b"]


def test_signing_out_on_one_instance_ends_it_on_the_other(client):  # noqa: F811
    from fastapi.testclient import TestClient
    import service_names as core
    make_user(client, "ali", ["runner"])
    sign_in(client, "ali")
    second = TestClient(core.make_app())                    # another instance on the same storage
    second.cookies.update(client.cookies)
    assert second.get("/api/server/me").status_code == 200
    assert client.post("/api/server/logout", json={}).status_code == 200
    shared_state._cache["at"] = 0.0                         # the two seconds an instance may take to notice
    assert second.get("/api/server/me").status_code == 401
