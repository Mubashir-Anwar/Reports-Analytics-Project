"""Deployment record: super admins only, secrets only as set / fingerprint, notes, downloads and the history of starts."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN, ADMIN_HEADERS, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401

from backend.app import deploy_record  # noqa: E402

SIGNING_VALUE = "-".join(["a", "signing", "value", "long", "enough", "1234"])


@pytest.fixture(autouse=True)
def fresh_state():
    deploy_record._STATE["start"] = None
    yield
    deploy_record._STATE["start"] = None


def test_only_super_admins_open_the_record(client):
    make_user(client, "adam", ["admin"])
    make_user(client, "boss", [], super_admin=True)
    sign_in(client, "adam")
    for call in (lambda: client.get("/api/admin/deploy-record"),
                 lambda: client.get("/api/admin/deploy-record/download?format=md"),
                 lambda: client.put("/api/admin/deploy-record/notes", json={"values": {"tls": "x"}})):
        assert call().status_code == 403
    sign_in(client, "boss")
    assert client.get("/api/admin/deploy-record").status_code == 200
    client.cookies.clear()
    assert client.get("/api/admin/deploy-record").status_code in (401, 403)            # signed out
    assert client.get("/api/admin/deploy-record", headers=ADMIN_HEADERS).status_code == 200  # the admin token (automation)


def test_secrets_are_never_shown_only_set_and_fingerprint(client, monkeypatch):
    monkeypatch.setenv("REPORTING_SESSION_SECRET", SIGNING_VALUE)
    monkeypatch.setenv("REPORTING_STORAGE_URL", "postgresql://svc:db-Passw0rd@db.local:5432/reporting")
    monkeypatch.setenv("REPORT_MAX_ROWS", "250000")
    data = client.get("/api/admin/deploy-record", headers=ADMIN_HEADERS).json()
    text = json.dumps(data)
    for secret in (ADMIN, SIGNING_VALUE, "db-Passw0rd"):
        assert secret not in text
    secrets = {item["name"]: item for item in data["secrets"]}
    assert secrets["REPORTING_SESSION_SECRET"]["set"] and secrets["REPORTING_SESSION_SECRET"]["fingerprint"] == deploy_record.fingerprint(SIGNING_VALUE)
    assert secrets["REPORTING_SECRETS_KEY"]["set"] is False and secrets["REPORTING_SECRETS_KEY"]["fingerprint"] == ""
    assert secrets["REPORTING_STORAGE_URL"]["shown"] == "postgresql://svc@db.local:5432/reporting"
    assert {"name": "REPORT_MAX_ROWS", "value": "250000"} in data["settings"]
    assert any("REPORTING_SECRETS_KEY" in item for item in data["warnings"])
    assert data["service"]["version"] and data["dataSources"][0]["where"] == "mongodb://main/a"


def test_a_url_loses_its_password_and_query():
    assert deploy_record.without_password("redis://:pw@cache:6379/0?ssl=true") == "redis://cache:6379/0"
    assert deploy_record.without_password("mysql://u:p@h/db") == "mysql://u@h/db"
    assert deploy_record.is_secret("SMTP_PASSWORD") and deploy_record.is_secret("REPORTING_ALERT_WEBHOOK_URL")
    assert not deploy_record.is_secret("REPORT_MAX_ROWS")


def test_api_keys_and_super_admins_are_listed_without_secrets(client):
    make_user(client, "boss", [], super_admin=True)
    made = client.post("/api/admin/api-keys", headers=ADMIN_HEADERS, json={"name": "Website", "folders": ["General"]}).json()
    data = client.get("/api/admin/deploy-record", headers=ADMIN_HEADERS).json()
    assert [item["name"] for item in data["apiKeys"]] == ["Website"] and data["apiKeys"][0]["folders"] == "General"
    assert made["secret"] and made["secret"] not in json.dumps(data)
    assert [item["username"] for item in data["superAdmins"]] == ["boss"]
    assert any("two" in item for item in data["warnings"])                      # only one super admin


def test_notes_are_saved_checked_and_audited(client):
    put = lambda values: client.put("/api/admin/deploy-record/notes", headers=ADMIN_HEADERS, json={"values": values})  # noqa: E731
    saved = put({"tls": "Renew on 2027-03-01", "backups": "Nightly to the NAS"}).json()
    values = {item["key"]: item["value"] for item in saved["fields"]}
    assert values["tls"] == "Renew on 2027-03-01" and values["backups"] == "Nightly to the NAS" and saved["updatedAt"]
    assert put({"tls": ""}).json()["fields"][1]["value"] == ""
    assert put({"nonsense": "x"}).status_code == 400
    assert put({"other": "x" * 1001}).status_code == 400
    record = client.get("/api/admin/deploy-record", headers=ADMIN_HEADERS).json()
    assert {item["key"]: item["value"] for item in record["notes"]["fields"]}["backups"] == "Nightly to the NAS"
    events = client.get("/api/admin/audit-events?action=deploy.notes_saved", headers=ADMIN_HEADERS).json()["events"]
    assert events and events[0]["action"] == "deploy.notes_saved"


def test_markdown_and_pdf_downloads(client, monkeypatch):
    monkeypatch.setenv("REPORTING_SESSION_SECRET", SIGNING_VALUE)
    md = client.get("/api/admin/deploy-record/download?format=md", headers=ADMIN_HEADERS)
    assert md.status_code == 200 and md.headers["content-disposition"].startswith('attachment; filename="deployment-record-')
    assert "# Deployment record" in md.text and "## Secrets to keep" in md.text and SIGNING_VALUE not in md.text
    assert deploy_record.fingerprint(SIGNING_VALUE) in md.text
    pdf = client.get("/api/admin/deploy-record/download?format=pdf", headers=ADMIN_HEADERS)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and pdf.headers["content-type"] == "application/pdf"
    assert client.get("/api/admin/deploy-record/download?format=html", headers=ADMIN_HEADERS).status_code == 400


def test_every_start_is_kept_with_what_changed(client, monkeypatch):
    from backend.app import monitoring
    from backend.app.db import entities as ent
    monkeypatch.setenv("REPORTING_INSTANCE_NAME", "app-1")
    monkeypatch.delenv("REPORTING_SESSION_SECRET", raising=False)
    monkeypatch.setenv("REPORT_MAX_ROWS", "100000")
    audited = []
    first = deploy_record.note_start(lambda *args: audited.append(args))
    assert first["changes"] == [] and first["secretsChanged"] == [] and deploy_record.secret_alert() is None

    monkeypatch.setenv("REPORTING_SESSION_SECRET", SIGNING_VALUE)
    monkeypatch.setenv("REPORT_MAX_ROWS", "200000")
    second = deploy_record.note_start(lambda *args: audited.append(args))
    changes = {item["name"]: item for item in second["changes"]}
    assert changes["REPORT_MAX_ROWS"]["before"] == "100000" and changes["REPORT_MAX_ROWS"]["after"] == "200000"
    assert changes["REPORTING_SESSION_SECRET"]["before"] == "not set"
    assert changes["REPORTING_SESSION_SECRET"]["after"] == f"set · {deploy_record.fingerprint(SIGNING_VALUE)}"
    assert second["secretsChanged"] == ["REPORTING_SESSION_SECRET"]
    assert audited == [("deploy.secret_changed", "app-1", {"settings": ["REPORTING_SESSION_SECRET"]})]
    stored = json.dumps(ent.get_entities().find(ent.DEPLOY_STARTS))
    assert SIGNING_VALUE not in stored and ADMIN not in stored

    found = monitoring.evaluate(monitoring.Rules.from_env(), monitoring.Metrics(), memory=(0, 0), rejected_since_last=0)
    assert found["secret_changed"]["severity"] == "warning" and "REPORTING_SESSION_SECRET" in found["secret_changed"]["summary"]
    later = datetime.now(timezone.utc) + timedelta(hours=deploy_record.ALERT_HOURS + 1)
    assert deploy_record.secret_alert(later) is None                                   # a day later the alert is over

    history = client.get("/api/admin/deploy-record", headers=ADMIN_HEADERS).json()["history"]
    assert [item["startId"] for item in history[:2]] == [second["startId"], first["startId"]]


def test_a_new_version_is_a_change_and_old_starts_are_pruned(client, monkeypatch):
    from backend.app.db import entities as ent
    monkeypatch.setenv("REPORTING_INSTANCE_NAME", "app-2")
    monkeypatch.setattr(deploy_record, "KEEP_STARTS", 3)
    monkeypatch.setenv("REPORTING_BUILD_COMMIT", "aaaa111")
    deploy_record.note_start()
    monkeypatch.setenv("REPORTING_BUILD_COMMIT", "bbbb222")
    row = deploy_record.note_start()
    assert {"name": "Build", "before": "aaaa111", "after": "bbbb222", "secret": False} in row["changes"]
    for _ in range(3):
        deploy_record.note_start()
    assert len(ent.get_entities().find(ent.DEPLOY_STARTS)) == 3


def test_the_command_line_prints_the_same_fingerprint(monkeypatch, capsys):
    monkeypatch.setattr(deploy_record.getpass, "getpass", lambda _prompt: SIGNING_VALUE)
    assert deploy_record.main(["--fingerprint"]) == 0
    assert capsys.readouterr().out.strip() == deploy_record.fingerprint(SIGNING_VALUE)
    assert len(deploy_record.fingerprint("x")) == 14 and deploy_record.fingerprint("x") != deploy_record.fingerprint("y")


def test_the_schema_has_version_14():
    from backend.app.db import sql
    assert sql.ENTITY_MIGRATIONS[13][0] == 14


def test_starts_in_the_same_instant_keep_their_order(client, monkeypatch):
    from backend.app.db import model
    monkeypatch.setenv("REPORTING_INSTANCE_NAME", "app-3")
    same = model.now()
    monkeypatch.setattr(model, "now", lambda: same)      # a fast machine: both starts get the same startedAt
    first = deploy_record.note_start()
    second = deploy_record.note_start()
    mine = [item["startId"] for item in deploy_record.history() if item["server"] == "app-3"]
    assert mine[:2] == [second["startId"], first["startId"]]
