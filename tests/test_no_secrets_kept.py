"""Nothing secret in the database, the logs or an answer.

Every secret below is a made-up mark that appears nowhere else. The service is used the ordinary way (accounts, wrong
passwords, data sources, API keys, schedules, automations, reports with a CNIC); afterwards every byte of the data folder
(the whole system database), the service log, and the answer of every GET the service has are searched for the marks.
"""
import io
import logging
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.connectors import webapi  # noqa: E402
from test_access_rights import ADMIN_HEADERS, publish  # noqa: E402
from test_workspace_and_server import client, login  # noqa: E402,F401

FIRST = "MARK-first-Pw-71ax"
OWN = "MARK-own-Pw-82by"
MARKS = {
    "first password": FIRST, "own password": OWN, "wrong password": "MARK-wrong-Pw-93cz", "password typed as a name": "MARK-as-name-Pw-04dw",
    "database password": "MARK-db-Pw-15ev", "tested database password": "MARK-try-Pw-26fu", "web API key": "MARK-api-27gt",
    "SFTP password": "MARK-sftp-38hs", "header value": "MARK-head-49ir", "CNIC": "4210199988877", "wrong CNIC": "4210155566677x",
    "web address key": "MARK-hook-50jq", "PIN": "MARK-pin-61kp", "URL token": "MARK-url-72lo",
}
CNIC = {"name": "Cnic", "type": "string", "label": "CNIC", "sensitive": True, "maxLength": 13, "required": True}
PIN = {"name": "CustomerPin", "type": "string", "label": "PIN"}           # nobody ticked "sensitive" on this one


@pytest.fixture()
def used(client, monkeypatch):  # noqa: F811
    """The service after a day of ordinary (and wrong) use."""
    monkeypatch.setenv("REPORTING_SECRETS_KEY", "a passphrase for the tests, longer than 32 letters")
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")
    ctx = client.app.state.ctx
    ctx.request_log.inline = True
    ctx.job_runner.inline = True
    log = io.StringIO()
    handler = logging.StreamHandler(log)
    logging.getLogger().addHandler(handler)
    for name in ("mongo_reporting_service", "mongo_reporting_service.http"):
        logging.getLogger(name).addHandler(handler)
    marks = dict(MARKS)
    from backend.app.security.secrets import close_old_document
    close_old_document()                        # as at a start with the key
    made = client.post("/api/admin/users", headers=ADMIN_HEADERS, json={
        "username": "boss", "email": "boss@example.com", "password": FIRST, "rights": ["admin", "server", "runner", "designer", "analytics", "query"], "superAdmin": True})
    assert made.status_code == 200, made.text
    assert login(client, "boss", FIRST).status_code == 200
    assert client.post("/api/server/account/password", json={"currentPassword": FIRST, "newPassword": OWN}).status_code == 200
    login(client, "boss", MARKS["wrong password"])
    login(client, MARKS["password typed as a name"], "x")                    # a person one field off
    client.cookies.clear()
    assert login(client, "boss", OWN).status_code == 200
    marks["session cookie"] = next(value for name, value in client.cookies.items() if "refresh" not in name)

    assert client.post("/api/server/forgot-password", json={"username": "boss", "email": "boss@example.com"}).status_code < 500
    def post(path, body, *ok):
        answer = client.post(path, json=body)
        assert answer.status_code in (ok or (200,)), (path, answer.status_code, answer.text[:300])
        return answer.json()

    # data sources: saved, tried with a wrong password, another system's API
    post("/api/data-sources", {"type": "postgresql", "id": "bank", "name": "Bank", "database": "x", "create": True,
                               "uri": f"postgresql://svc:{MARKS['database password']}@127.0.0.1:1/x"})
    client.post("/api/data-sources/bank/test", json={})
    for body in ({"type": "postgresql", "uri": f"postgresql://svc:{MARKS['tested database password']}@127.0.0.1:1/y", "database": "y"},
                 {"type": "mongodb", "uri": f"mongodb://svc:{MARKS['tested database password']}@127.0.0.1:1/y", "database": "y"}):
        client.post("/api/data-sources/test", json=body)
    post("/api/data-sources", {"type": "webapi", "id": "hr", "name": "HR", "create": True, "uri": webapi.encode({
        "base": "https://example.com/v1", "auth": {"kind": "header", "name": "X-Key", "value": MARKS["web API key"]},
        "tables": [{"name": "people", "path": "/people", "rows": ""}]})})
    # a key, a link and an embedded report; a key typed wrongly; a token in the address
    key = post("/api/admin/api-keys", {"name": "Site", "folders": ["General"]})["secret"]
    marks["API key"] = key
    client.get(f"/reports?token={MARKS['URL token']}", headers={"X-API-Key": key + "x", "Authorization": f"Bearer {MARKS['URL token']}"})
    # reports with a CNIC: right, refused, in the background, by schedule, through the API
    publish(client, "ACC", "General", [CNIC, PIN])
    good, bad = MARKS["CNIC"], MARKS["wrong CNIC"]
    body = {"reportId": "ACC", "format": "csv", "parameters": {"Cnic": good, "CustomerPin": MARKS["PIN"]}}
    assert client.get(f"/generate/ACC.csv?Cnic={good}&CustomerPin={MARKS['PIN']}").status_code == 200
    assert client.get(f"/generate/ACC.csv?Cnic={bad}").status_code == 422
    assert client.post("/api/v1/reports/ACC/run", headers={"X-API-Key": key}, json=body).status_code == 200
    for path in ("run", "background"):
        assert client.post(f"/api/server/reports/ACC/{path}", json=body).status_code == 200
        client.post(f"/api/server/reports/ACC/{path}", json={**body, "parameters": {"Cnic": bad}})
    schedule = post("/api/server/schedules", {
        **body, "label": "Daily", "recurrence": {"type": "daily", "time": "08:00"}, "timezone": "UTC", "parameters": {"Cnic": good},
        "deliver": [{"type": "sftp", "host": "127.0.0.1", "port": 1, "username": "u", "password": MARKS["SFTP password"], "folder": "/in"},
                    {"type": "http", "url": "https://93.184.216.34/up", "headers": [{"name": "Authorization", "value": f"Bearer {MARKS['header value']}"}]}]})
    marks["_schedule"] = schedule["schedule"]["id"]
    assert client.post(f"/api/server/schedules/{marks['_schedule']}/run", json={}).status_code == 200
    made = post("/api/admin/automations", {"name": "Hook", "url": f"http://127.0.0.1:1/{MARKS['web address key']}", "events": ["report.run.succeeded", "report.run.failed"]})
    marks["webhook secret"] = made["secret"]
    client.post(f"/api/admin/automations/{made['automation']['id']}/test", json={})
    from backend.app import automations
    automations.wait_idle()
    marks["log"] = log
    yield client, marks
    logging.getLogger().removeHandler(handler)
    for name in ("mongo_reporting_service", "mongo_reporting_service.http"):
        logging.getLogger(name).removeHandler(handler)


def found_in(text: str, marks: dict) -> list[str]:
    return [what for what, mark in marks.items() if isinstance(mark, str) and not what.startswith("_") and mark in text]


def test_no_secret_in_the_database_the_log_or_an_answer(used, tmp_path):
    client, marks = used  # noqa: F811
    problems = []
    for path in sorted(tmp_path.rglob("*")):
        if path.is_file():
            text = path.read_bytes().decode("utf-8", "replace")
            place = path.relative_to(tmp_path).as_posix()
            problems += [f"{place}: {what}" for what in found_in(text, marks)]
    assert len(marks["log"].getvalue()) > 50
    problems += [f"the service log: {what}" for what in found_in(marks["log"].getvalue(), marks)]
    asked = 0
    for route in client.app.routes:
        path = getattr(route, "path", "")
        if "GET" not in (getattr(route, "methods", None) or ()) or path.startswith(("/generate", "/assets")):
            continue
        path = re.sub(r"\{[^}]*schedule[^}]*\}|\{job_id\}", marks["_schedule"], path)
        path = re.sub(r"\{[^}]*(connection|source)[^}]*\}", "bank", path)
        path = re.sub(r"\{[^}]*report[^}]*\}", "ACC", path)
        path = re.sub(r"\{[^}]*user[^}]*\}", "boss", path)
        path = re.sub(r"\{[^}]*\}", "1", path)
        answer = client.get(path, follow_redirects=False)
        asked += answer.status_code == 200
        problems += [f"GET {path} ({answer.status_code}): {what}" for what in found_in(answer.text, marks)]
    assert asked > 40, asked
    assert not problems, "\n".join(problems)


# ------------------------------------------------------------------ and what had to stay usable
@pytest.mark.parametrize("name", ["password", "UserPassword", "PIN", "CustomerPin", "api_key", "apiKey", "accessToken", "CVV", "otp_code"])
def test_a_parameter_called_like_a_secret_is_not_written_down(name):
    from backend.app.db import model
    assert model.masked_parameters({name: "12345678"}, set()) == {name: "********"}


@pytest.mark.parametrize("name", ["CNIC", "customerCnic", "IBAN", "CardNo", "account_number", "PassportNumber"])
def test_a_number_of_a_person_is_masked_though_nobody_ticked_it(name):
    from backend.app.db import model
    assert model.masked_parameters({name: "4210112345671"}, set()) == {name: "42*********71"}


@pytest.mark.parametrize("name", ["Branch", "FromDate", "Shipping", "Opinion", "Technician", "AccountType", "tokens_sold", "KeyAccount", "Ribbon", "CardType"])
def test_ordinary_parameters_are_kept_as_they_are(name):
    from backend.app.db import model
    assert model.masked_parameters({name: "Lahore"}, set()) == {name: "Lahore"}


def test_a_schedule_runs_with_the_real_value_and_shows_it_masked(client, monkeypatch, tmp_path):  # noqa: F811
    from backend.app.jobs import store
    from test_workspace_and_server import setup_login
    monkeypatch.setenv("REPORTING_SECRETS_KEY", "a passphrase for the tests, longer than 32 letters")
    client.app.state.ctx.job_runner.inline = True
    publish(client, "ACC", "General", [CNIC])
    setup_login(client)
    body = {"reportId": "ACC", "format": "csv", "label": "Daily", "recurrence": {"type": "daily", "time": "08:00"}, "timezone": "UTC",
            "parameters": {"Cnic": MARKS["CNIC"]}}
    made = client.post("/api/server/schedules", json=body).json()["schedule"]
    assert made["parameters"] == {"Cnic": "42*********77"} and "sensitive" not in made
    kept = (tmp_path / "records/tables/schedules.json").read_text(encoding="utf-8")
    assert MARKS["CNIC"] not in kept and "sealed:fernet-v1:" in kept
    # saved again the way the page shows it: nothing changes; the report still runs with the real number
    path = f"/api/server/schedules/{made['id']}"
    assert client.put(path, json={**body, "label": "Daily 2", "parameters": made["parameters"]}).status_code == 200
    assert store.load_schedules()[0]["parameters"] == {"Cnic": MARKS["CNIC"]}
    seen = []
    runner = client.app.state.ctx.job_runner
    real = runner._first_rows
    monkeypatch.setattr(runner, "_first_rows", lambda definition, parameters, fmt: seen.append(dict(parameters)) or real(definition, parameters, fmt))
    client.post(f"{path}/run", json={})
    assert seen and seen[0]["Cnic"] == MARKS["CNIC"]
    # a new number replaces it
    client.put(path, json={**body, "parameters": {"Cnic": "3520100000001"}})
    assert store.load_schedules()[0]["parameters"] == {"Cnic": "3520100000001"}
    # the same schedule saved once more is not written again (the stored text stays the same)
    before = (tmp_path / "records/tables/schedules.json").read_bytes()
    store.save_schedules(store.load_schedules())
    assert (tmp_path / "records/tables/schedules.json").read_bytes() == before


def test_a_schedule_from_before_is_sealed_at_the_next_start(client, monkeypatch, tmp_path):  # noqa: F811
    from backend.app.jobs import store
    from test_workspace_and_server import setup_login
    publish(client, "ACC", "General", [CNIC])
    setup_login(client)
    assert client.post("/api/server/schedules", json={
        "reportId": "ACC", "format": "csv", "label": "Daily", "recurrence": {"type": "daily", "time": "08:00"}, "timezone": "UTC",
        "parameters": {"Cnic": MARKS["CNIC"]}}).status_code == 200
    items = store.load_schedules()
    items[0].pop("sensitive")
    store.save_schedules(items)
    monkeypatch.setenv("REPORTING_SECRETS_KEY", "a passphrase for the tests, longer than 32 letters")
    assert client.app.state.ctx.job_runner.seal_schedules() == 1
    assert MARKS["CNIC"] not in (tmp_path / "records/tables/schedules.json").read_text(encoding="utf-8")
    assert store.load_schedules()[0]["parameters"] == {"Cnic": MARKS["CNIC"]}
    assert client.app.state.ctx.job_runner.seal_schedules() == 0


def test_a_lost_key_empties_the_value_and_nothing_else(monkeypatch):
    from backend.app.security import secrets
    monkeypatch.setenv("REPORTING_SECRETS_KEY", "a passphrase for the tests, longer than 32 letters")
    sealed = secrets.seal("4210199988877")
    assert sealed.startswith(secrets.SEALED) and secrets.seal(sealed) == sealed and secrets.unseal(sealed) == "4210199988877"
    monkeypatch.setenv("REPORTING_SECRETS_KEY", "another passphrase for the tests, longer than 32")
    assert secrets.unseal(sealed) == "" and secrets.unseal("plain") == "plain"
    monkeypatch.delenv("REPORTING_SECRETS_KEY")
    assert secrets.unseal(sealed) == "" and secrets.seal("plain") == "plain"


def test_the_address_of_a_webhook_is_kept_apart_and_shown_in_part(client, monkeypatch, tmp_path):  # noqa: F811
    from backend.app import automations, flows
    monkeypatch.setenv("REPORTING_SECRETS_KEY", "a passphrase for the tests, longer than 32 letters")
    monkeypatch.setenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "true")
    url, other = "http://127.0.0.1:9/hook/T0P-SECRET", "http://127.0.0.1:9/hook/NEW-SECRET"
    made = client.post("/api/admin/automations", headers=ADMIN_HEADERS, json={"name": "Hook", "url": url, "events": ["report.published"]}).json()
    shown, path = made["automation"]["url"], f"/api/admin/automations/{made['automation']['id']}"
    assert shown.startswith("http://127.0.0.1:9/…") and "SECRET" not in shown
    assert client.put(path, headers=ADMIN_HEADERS, json={"url": shown, "enabled": False}).status_code == 200      # what the page was shown
    assert automations.get(made["automation"]["id"])["url"] == url
    assert automations.secret_of(made["automation"]["id"]) == made["secret"]
    client.post(f"{path}/secret", headers=ADMIN_HEADERS)
    assert automations.get(made["automation"]["id"])["url"] == url                  # a new signing secret keeps the address
    assert client.put(path, headers=ADMIN_HEADERS, json={"url": "http://127.0.0.1:9/…abcdef"}).status_code == 422
    assert client.put(path, headers=ADMIN_HEADERS, json={"url": other}).status_code == 200
    assert automations.get(made["automation"]["id"])["url"] == other

    flow = client.post("/api/admin/flows", headers=ADMIN_HEADERS, json={"name": "Flow", "trigger": {"type": "manual"}, "steps": [
        {"id": "s1", "type": "webhook", "url": url, "message": "x"}]}).json()["flow"]
    assert flow["steps"][0]["url"] == shown
    assert client.put(f"/api/admin/flows/{flow['id']}", headers=ADMIN_HEADERS, json={"steps": flow["steps"]}).status_code == 200
    assert flows.get(flow["id"])["steps"][0]["url"] == url
    data = "".join(p.read_text(encoding="utf-8", errors="replace") for p in tmp_path.rglob("*") if p.is_file())
    assert "T0P-SECRET" not in data and "NEW-SECRET" not in data
    client.delete(path, headers=ADMIN_HEADERS)
    assert automations.get(made["automation"]["id"]) is None


def test_addresses_from_before_are_moved_at_the_next_start(client, monkeypatch, tmp_path):  # noqa: F811
    from backend.app import automations, flows
    from backend.app.db import entities as ent
    from backend.app.db import model
    stamp = model.now()
    ent.get_entities().put(ent.AUTOMATIONS, {"id": "au_000000000001", "orgId": "default", "name": "Old", "url": "https://example.com/hook/OLD",
                                             "events": ["report.published"], "createdAt": stamp})
    ent.get_entities().put(ent.FLOWS, {"id": "fl_000000000001", "orgId": "default", "name": "Old", "trigger": {"type": "manual"}, "createdAt": stamp,
                                       "steps": [{"id": "s1", "type": "webhook", "url": "https://example.com/hook/OLD"}]})
    monkeypatch.setenv("REPORTING_SECRETS_KEY", "a passphrase for the tests, longer than 32 letters")
    assert automations.hide_addresses() == 1 and flows.hide_addresses() == 1
    assert automations.load()[0]["url"] == flows.load()[0]["steps"][0]["url"] == "https://example.com/hook/OLD"
    assert automations.hide_addresses() == 0 and flows.hide_addresses() == 0
    assert "hook/OLD" not in "".join(p.read_text(encoding="utf-8", errors="replace") for p in tmp_path.rglob("*") if p.is_file())


def test_a_wrong_password_names_the_account_and_never_an_unknown_name(client):  # noqa: F811
    from test_access_rights import make_user
    make_user(client, "rana", ["runner"])
    login(client, "rana", "wrong-password-1")
    login(client, "rana", "wrong-password-2")
    login(client, "my own secret sentence", "x")
    events = client.get("/api/admin/audit-events", headers=ADMIN_HEADERS).json()["events"]
    targets = [e["target"] for e in events if e["action"] == "auth.login_failed"]
    assert targets == ["(no such account)", "rana", "rana"]


# ------------------------------------------------------------------ the check an administrator runs
def test_the_data_check_is_clean_after_ordinary_use(used, capsys):
    from backend.app import data_check
    found = data_check.check()
    print(data_check.main(["--columns"]))
    assert found["problems"] == []
    assert not any("do not say why" in note for note in found["notes"]), found["notes"]
    assert found["tables"]["runs"]["rows"] >= 2 and found["tables"]["users"]["rows"] >= 1


def test_the_data_check_finds_what_is_wrong_without_showing_it(client, capsys):  # noqa: F811
    from datetime import datetime, timedelta, timezone

    from backend.app import data_check
    from backend.app.db import get_records
    long_ago = datetime.now(timezone.utc) - timedelta(days=3)
    base = {"startedAt": long_ago, "channel": "api", "actor": "x", "actorType": "user", "reportId": "R1"}
    get_records().add_run({**base, "status": "running"})
    get_records().add_run({**base, "status": "failed", "finishedAt": long_ago, "parameters": {"CNIC": "4210199988877"},
                           "errorMessage": "could not connect to postgresql://svc:MARK-Pw@db/x"})
    get_records().audit("x.y", actor="x", details={"password": "MARK-Pw-2", "passwordChangedAt": "2026-01-01", "note": "Bearer abcdefghijklmnop1234"})
    get_records().add_api_call({"caller": "x", "callerType": "api-key", "channel": "api", "runId": "gone", "endpoint": "/x", "reportId": "R1", "httpStatus": 200})
    assert data_check.main([]) == 1
    said = capsys.readouterr().out
    for part in ("a password inside an address", "a value called password", "a bearer token", "CNIC is not masked", "more than a day",
                 "stored without encryption", "api_calls.runId: 1 row point"):
        assert part in said, (part, said)
    assert "MARK" not in said and "4210199988877" not in said and "passwordChangedAt" not in said
    assert data_check.main(["--json"]) == 1 and '"problems"' in capsys.readouterr().out


def test_the_older_secrets_document_is_not_left_readable(monkeypatch, tmp_path):
    from backend.app.db import entities as ent
    from backend.app.security import secrets
    from backend.app.storage.store import get_store
    monkeypatch.setenv("REPORTING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REPORTING_STORAGE", "files")
    monkeypatch.delenv("REPORTING_SECRETS_KEY", raising=False)
    ent.reset_cache()
    old = {"admin_token": "t", "mongo_connections": {"a": {"uri": "mongodb://u:MARK-old@db/x"}}}
    get_store().write_json("private_secrets.json", old)
    secrets._save_private_secrets(secrets._load_private_secrets())               # no key yet: put aside as it was
    assert "MARK-old" in (tmp_path / secrets.OLD_DOCUMENT).read_text(encoding="utf-8")
    monkeypatch.setenv("REPORTING_SECRETS_KEY", "a passphrase for the tests, longer than 32 letters")
    assert secrets.close_old_document() is True and secrets.close_old_document() is False
    assert secrets._load_private_secrets()["mongo_connections"] == old["mongo_connections"] and secrets.secrets_encrypted()
    assert "MARK-old" not in "".join(p.read_text(encoding="utf-8", errors="replace") for p in tmp_path.rglob("*") if p.is_file())
    get_store().write_json("private_secrets.json", old)                          # put aside with a key: never readable
    secrets._save_private_secrets(secrets._load_private_secrets())
    assert "MARK-old" not in (tmp_path / secrets.OLD_DOCUMENT).read_text(encoding="utf-8")


def test_the_database_says_who_made_a_draft_and_a_folder(client):  # noqa: F811
    from backend.app.db import entities as ent
    from test_access_rights import make_user, sign_in
    make_user(client, "dina", ["designer"])
    sign_in(client, "dina")
    draft = {"id": "NEW", "title": "New", "collection": "orders", "connectionId": "default", "parameters": [], "queryLanguage": "aggregation-json",
             "querySource": '[{"$project": {"Name": 1}}]', "columns": ["Name"], "formats": ["csv"], "folder": "Fresh"}
    assert client.put("/api/admin/workspace/NEW?create=true", json=draft).status_code == 200
    db = ent.get_entities()
    row = db.find(ent.WORKSPACE_REPORTS, {"reportCode": "NEW"})[0]
    assert row["createdBy"] == "dina" and row["updatedBy"] == "dina"
    make_user(client, "dora", ["designer"])
    sign_in(client, "dora")
    assert client.put("/api/admin/workspace/NEW", json={**draft, "title": "Newer"}).status_code == 200
    row = db.find(ent.WORKSPACE_REPORTS, {"reportCode": "NEW"})[0]
    assert row["createdBy"] == "dina" and row["updatedBy"] == "dora"
    assert db.find(ent.FOLDER_TREE, {"fullPath": "Fresh"})[0]["createdBy"] == "dina"
