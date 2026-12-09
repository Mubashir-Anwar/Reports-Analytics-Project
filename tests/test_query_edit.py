"""Query → change one cell of a MongoDB document: the Edit data right, what is refused, the check that nobody changed
the field since it was read, the audit, and a real MongoDB (MONGO_TEST_URL)."""
import os
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.services import explorer  # noqa: E402
from test_access_rights import ADMIN_HEADERS, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401


def test_typed_values():
    assert explorer.edited_value("12", "string") == "12"
    assert explorer.edited_value("12", "json") == 12
    assert explorer.edited_value("true", "json") is True
    assert explorer.edited_value("", "null") is None
    with pytest.raises(ValueError, match="Type a value"):
        explorer.edited_value("  ", "json")


@pytest.mark.parametrize("payload, message", [
    ({"id": {"$oid": "0" * 24}, "field": "_id", "value": "x", "kind": "string"}, "top-level"),
    ({"id": {"$oid": "0" * 24}, "field": "a.b", "value": "x", "kind": "string"}, "top-level"),
    ({"id": {"$oid": "0" * 24}, "field": "$set", "value": "x", "kind": "string"}, "top-level"),
    ({"field": "Name", "value": "x", "kind": "string"}, "no _id"),
    ({"id": {"$oid": "0" * 24}, "field": "Name", "value": "{ $where: 'sleep(1)' }", "kind": "json"}, None),
])
def test_refused_before_the_database_is_touched(payload, message):
    class Db:
        def __getitem__(self, _name):
            raise AssertionError("nothing may be written")
    with pytest.raises(ValueError, match=message):
        explorer.mongo_set_field(Db(), "orders", payload)


def test_the_edit_data_right_is_needed(client, monkeypatch):  # noqa: F811
    changed = []
    monkeypatch.setattr(explorer, "mongo_set_field", lambda db, collection, payload: changed.append(payload["field"]) or
                        {"changed": True, "field": payload["field"], "value": payload["value"]})
    monkeypatch.setattr(client.app.state.ctx, "get_connection", lambda cid: ({"db": object()}, "db"))
    monkeypatch.setattr(client.app.state.ctx, "require_area", lambda cid, area: None)
    body = {"connectionId": "default", "collection": "orders", "id": {"$oid": "0" * 24}, "field": "Name", "old": "a", "value": "b", "kind": "string"}
    assert make_user(client, "looker", ["query"]).status_code == 200
    sign_in(client, "looker")
    answer = client.post("/api/query/mongo/set", json=body)
    assert answer.status_code == 403 and "Edit data" in answer.json()["detail"]
    assert changed == []
    assert client.put("/api/admin/users/looker", headers=ADMIN_HEADERS, json={"rights": ["query", "edit"]}).status_code == 200
    sign_in(client, "looker")
    answer = client.post("/api/query/mongo/set", json=body)
    assert answer.status_code == 200, answer.text
    assert changed == ["Name"]
    audit = client.get("/api/admin/audit-events?limit=20", headers=ADMIN_HEADERS).json()
    assert "query.data.changed" in str(audit)


MONGO_URL = os.getenv("MONGO_TEST_URL")


def test_a_cell_is_changed_in_the_database_only_if_nobody_changed_it():
    if not MONGO_URL:
        pytest.skip("MONGO_TEST_URL is not set")
    from pymongo import MongoClient
    mongo = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)
    db = mongo[f"qe_test_{uuid.uuid4().hex[:8]}"]
    try:
        doc_id = db.orders.insert_one({"Branch": "KHI", "Amount": 5}).inserted_id
        read = explorer.to_json(db.orders.find_one())
        done = explorer.mongo_set_field(db, "orders", {"id": read["_id"], "field": "Amount", "old": read["Amount"], "value": "7.5", "kind": "json"})
        assert done == {"changed": True, "field": "Amount", "value": 7.5}
        assert db.orders.find_one({"_id": doc_id})["Amount"] == 7.5
        with pytest.raises(ValueError, match="changed by someone else"):   # the old value is stale now
            explorer.mongo_set_field(db, "orders", {"id": read["_id"], "field": "Amount", "old": 5, "value": "9", "kind": "json"})
        explorer.mongo_set_field(db, "orders", {"id": read["_id"], "field": "Note", "hadField": False, "value": "new", "kind": "string"})
        assert db.orders.find_one({"_id": doc_id})["Note"] == "new"
        explorer.mongo_set_field(db, "orders", {"id": read["_id"], "field": "Branch", "old": "KHI", "value": "", "kind": "null"})
        assert db.orders.find_one({"_id": doc_id})["Branch"] is None
        with pytest.raises(ValueError, match="not there"):
            explorer.mongo_set_field(db, "orders", {"id": {"$oid": "0" * 24}, "field": "Amount", "old": 1, "value": "2", "kind": "json"})
    finally:
        mongo.drop_database(db.name)
        mongo.close()
