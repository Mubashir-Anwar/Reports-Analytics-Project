"""Server: who deployed a report or dashboard and when, and who changed it last (backend/app/deployed.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_server_resources import WITH_PARAM, publish, users  # noqa: E402
from test_workspace_and_server import ADMIN, client, login, token  # noqa: E402,F401

from backend.app import deployed  # noqa: E402


def listed(client, report_id, folder="Finance"):
    return next(r for r in client.get("/api/server/repository").json()["reports"] if (r["id"], r["folder"]) == (report_id, folder))


def facts(item):
    return {name: item[name] for name in deployed.FIELDS}


def test_the_designer_who_saved_and_the_one_who_deployed(client):
    users(client)
    client.put("/api/admin/workspace/R2?create=true", headers=token(), json=WITH_PARAM)                  # saved by one
    assert client.post("/api/admin/workspace/R2/publish", headers=token(ADMIN), json={"folder": "Finance"}).status_code == 200   # deployed by another
    login(client, "vic", "vic-pass-12")
    item = listed(client, "R2")
    assert (item["modifiedBy"], item["deployedBy"]) == ("designer token", "admin token")
    assert item["modifiedAt"] and item["deployedAt"] >= item["modifiedAt"]
    assert facts(client.get("/api/server/reports/R2?folder=Finance").json()) == facts(item)


def test_an_edit_on_the_server_changes_only_last_modified(client):
    publish(client, WITH_PARAM)
    users(client)
    login(client, "dee", "dee-pass-12")
    before = listed(client, "R2")
    assert client.put("/api/server/reports/R2", json={"title": "Other"}).status_code == 200
    after = listed(client, "R2")
    assert after["modifiedBy"] == "dee" and after["modifiedAt"] > before["modifiedAt"]
    assert (after["deployedBy"], after["deployedAt"]) == (before["deployedBy"], before["deployedAt"])


def test_a_move_changes_nothing_and_a_copy_is_a_deploy(client):
    publish(client, WITH_PARAM)
    users(client)
    login(client, "dee", "dee-pass-12")
    before = facts(listed(client, "R2"))
    assert client.post("/api/server/reports/R2/move", json={"folder": "Sales"}).status_code == 200
    assert facts(listed(client, "R2", "Sales")) == before
    assert client.post("/api/server/reports/R2/copy", json={"folder": "Finance"}).status_code == 200
    copied = listed(client, "R2")
    assert copied["deployedBy"] == copied["modifiedBy"] == "dee"


def test_a_report_from_before_is_read_from_its_history(client):
    publish(client, WITH_PARAM)
    users(client)
    login(client, "dee", "dee-pass-12")
    client.put("/api/server/reports/R2", json={"title": "Other"})
    deployed.forget("report", "Finance/R2")
    item = listed(client, "R2")
    assert item["deployedBy"] == "designer token" and item["modifiedBy"] == "dee" and item["deployedAt"] < item["modifiedAt"]
    assert deployed.read("report", "Finance/R2") == facts(item)                       # kept, so it is read only once


def test_a_report_without_a_history_says_nothing(client):
    users(client)
    login(client, "vic", "vic-pass-12")
    assert facts(listed(client, "R1", "General")) == dict.fromkeys(deployed.FIELDS, "")


def test_a_deleted_report_leaves_nothing(client):
    publish(client, WITH_PARAM)
    users(client)
    login(client, "boss", "boss-pass-1")
    assert deployed.read("report", "Finance/R2")
    assert client.request("DELETE", "/api/server/reports/R2", json={}).status_code == 200
    assert deployed.read("report", "Finance/R2") is None


def test_dashboards():
    item = {"id": "d1", "owner": "ali", "createdAt": "2026-12-01T10:00:00.000Z", "updatedBy": "sara", "updatedAt": "2026-12-02T10:00:00.000Z"}
    assert deployed.of_dashboard(item, {}) == {"deployedBy": "ali", "deployedAt": "2026-12-01T10:00:00.000Z",
                                               "modifiedBy": "sara", "modifiedAt": "2026-12-02T10:00:00.000Z"}
    known = {("dashboard", "d1"): {"deployedBy": "omar", "deployedAt": "2026-12-03T10:00:00.000Z"}}
    assert deployed.of_dashboard(item, known)["deployedBy"] == "omar"
