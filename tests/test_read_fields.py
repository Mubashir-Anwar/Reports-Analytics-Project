"""Designer -> Read fields of a MongoDB query (services/read_fields.py): a query without $project, a collection named by
a parameter, test values that match nothing, and a parameter of the wrong type. The data tests need MONGO_TEST_URL."""
import os
import sys
import uuid
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.services import read_fields, runs  # noqa: E402
from test_workspace_and_server import client, token  # noqa: E402,F401

MONGO_URL = os.getenv("MONGO_TEST_URL")

QUERY = """{
  "runCommand": {
    "aggregate": $P{CollectionName},
    "pipeline":[
        { "$match" : { "WorkflowIdentifier" : { $eq: $P{Identifier}} } },
        { "$unwind" : { "path" : "$PaymentPlanResponse.Yearly", "includeArrayIndex" : "arrayIndex", "preserveNullAndEmptyArrays" : false } },
        { "$lookup" : { "from" : "Companies", "localField" : "PaymentPlanResponse.Fields.DCF014", "foreignField" : "Code", "as" : "PaymentPlanResponse.Fields.DCF014" } },
    ]
  }
}"""


def draft(**changes):
    return {"id": "R1", "title": "R1", "connectionId": "c1", "collection": "$P{CollectionName}", "queryLanguage": "aggregation-json",
            "querySource": QUERY, "columns": [], "parameters": [{"name": "CollectionName", "type": "string", "required": True},
                                                                {"name": "Identifier", "type": "string", "required": True}], **changes}


def test_fields_of_nested_records():
    rows = [{"_id": 1, "a": {"b": 2, "c": {"d": 3}}, "list": [{"x": 1}]}, {"_id": 2, "z": None, "empty": {}}]
    assert read_fields.field_names(rows) == ["_id", "a.b", "a.c.d", "list", "z", "empty"]


@pytest.fixture
def mongo():
    if not MONGO_URL:
        pytest.skip("MONGO_TEST_URL is not set")
    from pymongo import MongoClient
    server = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)
    name = f"rf_test_{uuid.uuid4().hex[:8]}"
    ctx = SimpleNamespace(settings=SimpleNamespace(max_time_ms=5000, allow_disk_use=False, max_rows=100),
                          strip_workspace_meta=lambda raw: raw, report_connection_ids=lambda raw: [], require_area=lambda *a: None,
                          chosen_connection=lambda payload, definition: definition.connection_id, adapter_kind=lambda cid: "mongodb",
                          get_connection=lambda cid: (server, name), caller_identity=lambda request: ("t", "user"), logged=[])
    ctx.log_run = lambda **kw: ctx.logged.append(kw)
    for function in ("draft_definition", "admin_parameters", "run_report_rows"):
        setattr(ctx, function, partial(getattr(runs, function), ctx))
    server[name].DCL.insert_many([{"WorkflowIdentifier": str(i), "Customer": {"Name": "A"},
                                   "PaymentPlanResponse": {"Yearly": [{"Amount": 1}, {"Amount": 2}], "Fields": {"DCF014": "X"}}} for i in range(3)])
    server[name].Numbers.insert_one({"WorkflowIdentifier": 3314944, "PaymentPlanResponse": {"Yearly": [1], "Fields": {"DCF014": "X"}}})
    server[name].Companies.insert_one({"Code": "X", "Name": "Insurer"})
    try:
        yield ctx
    finally:
        server.drop_database(name)
        server.close()


def read(ctx, **values):
    return read_fields.read_draft_fields(ctx, {"definition": draft(), "parameters": values, "connectionId": "c1"})


def test_a_query_without_project_gives_the_fields_of_its_records(mongo):
    result = read(mongo, CollectionName="DCL", Identifier="1")
    assert result["from"] == "data" and result["hint"] == ""
    assert result["columns"] == ["_id", "WorkflowIdentifier", "Customer.Name", "PaymentPlanResponse.Yearly.Amount",
                                 "PaymentPlanResponse.Fields.DCF014", "arrayIndex"]
    assert mongo.logged[-1]["status"] == "success" and mongo.logged[-1]["row_count"] == 2      # it read real data: recorded


def test_values_that_match_nothing_still_give_the_fields(mongo):
    result = read(mongo, CollectionName="DCL", Identifier="999")
    assert result["from"] == "sample" and "Customer.Name" in result["columns"]
    empty = read(mongo, CollectionName="DCL", Identifier="")                                      # a required value left empty
    assert empty["from"] == "sample" and "Identifier" in empty["hint"]


def test_a_text_parameter_over_numbers_is_named_as_the_reason(mongo):
    result = read(mongo, CollectionName="Numbers", Identifier="3314944")
    assert result["from"] == "sample" and "holds numbers" in result["hint"] and "Identifier" in result["hint"]


@pytest.mark.parametrize("value, message", [("", "type a test value"), ("system.users", "letters, numbers"), ("a b", "letters, numbers")])
def test_the_collection_name_is_still_checked(mongo, value, message):
    with pytest.raises(HTTPException) as failure:
        read(mongo, CollectionName=value, Identifier="1")
    assert failure.value.status_code == 422 and message in failure.value.detail


def test_an_empty_collection_says_so(mongo):
    result = read(mongo, CollectionName="Nothing", Identifier="1")
    assert result["columns"] == [] and "Nothing" in result["hint"]


def test_a_pipeline_that_writes_is_refused(mongo):
    body = draft(querySource='[{"$match": {"a": $P{Identifier}}}, {"$out": "copy"}]')
    with pytest.raises(HTTPException) as failure:
        read_fields.read_draft_fields(mongo, {"definition": body, "parameters": {"CollectionName": "DCL"}})
    assert failure.value.status_code == 422 and "read-only" in failure.value.detail


def test_only_designers_may_read_fields(client):
    assert client.post("/api/admin/query/read-fields", json={}).status_code == 401
    assert client.post("/api/admin/query/read-fields", headers=token(), json={}).status_code == 400
