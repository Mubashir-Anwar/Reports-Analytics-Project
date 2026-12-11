"""A report whose query is put together by formulas: $P!{X} where a whole stage stands, the collection's name from a
formula, lists and c -> … in formulas. What a reader types must never become a part of the query."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.definitions import _dynamic_report, validate_parameters  # noqa: E402
from backend.app.expressions import jexpr  # noqa: E402
from backend.app.importers.jrxml import import_jrxml  # noqa: E402
from backend.app.queries.mongo_query import PastedText, parse_query_source, resolve_collection  # noqa: E402

CODES = r'''($P{Products} == null || $P{Products}.trim().isEmpty())
  ? (java.util.Collection) new java.util.ArrayList()
  : (java.util.Collection) java.util.Arrays.asList($P{Products}.replace("\"", "").split("\\s*,\\s*"))'''
PARAMETERS = {
    "Codes": ("java.util.Collection", CODES),
    "BaseCollection": ("java.lang.String", '"Shop-" + ((java.util.Collection)$P{Codes}).iterator().next() + "-Orders"'),
    "Unions": ("java.lang.String", r'((java.util.Collection)$P{Codes}).stream().skip(1).map(c -> "{ \"$unionWith\": { \"coll\": \"Shop-" + c + "-Orders\" } }").collect(java.util.stream.Collectors.joining())'),
    "Lookups": ("java.lang.String", r'((java.util.Collection)$P{Codes}).stream().map(c -> "{ \"$lookup\": { \"from\": \"Shop-" + c + "-Names\", \"localField\": \"Code\", \"foreignField\": \"Code\", \"as\": \"" + c + "-Name\" } }").collect(java.util.stream.Collectors.joining(","))'),
    "Cases": ("java.lang.String", r'((java.util.Collection)$P{Codes}).stream().map(c -> "{ \"case\": { \"$eq\": [ \"$Code\", \"" + c + "\" ] }, \"then\": { \"$arrayElemAt\": [ \"$" + c + "-Name.Name\", 0 ] } }").collect(java.util.stream.Collectors.joining(","))'),
}
QUERY = """{ "runCommand": { "aggregate": "$P!{BaseCollection}", "pipeline": [
    $P!{Unions}
    { "$match": { "$and": [ {"Day": {"$gte": $P{DayStart}, "$lte": $P{DayEnd}}}, ] } },
    $P!{Lookups},
    { "$project": { "No": "$No", "ProductName": { "$switch": { "branches": [ $P!{Cases} ], "default": null } }, } }
] } }"""


def _greg(name, hours):
    return (f"new java.util.GregorianCalendar($P{{{name}}}.getYear() + 1900, $P{{{name}}}.getMonth(), "
            f"$P{{{name}}}.getDate(), {hours}).getTime()")


def jrxml(parameters=PARAMETERS, query=QUERY):
    hidden = "".join(f'<parameter name="{name}" class="{kind}" isForPrompting="false"><defaultValueExpression><![CDATA[{text}]]>'
                     "</defaultValueExpression></parameter>" for name, (kind, text) in parameters.items())
    both = ('<parameter name="Start" class="java.util.Date"/><parameter name="End" class="java.util.Date"/>'
            f'<parameter name="DayEnd" class="java.util.Date" isForPrompting="false"><defaultValueExpression><![CDATA[{_greg("End", "23, 59, 59")}]]></defaultValueExpression></parameter>'
            f'<parameter name="DayStart" class="java.util.Date" isForPrompting="false"><defaultValueExpression><![CDATA[{_greg("Start", "0, 0, 0")}]]></defaultValueExpression></parameter>'
            '<parameter name="Products" class="java.lang.String"><defaultValueExpression><![CDATA["AA"]]></defaultValueExpression></parameter>'
            f'{hidden}<queryString language="MongoDbQuery"><![CDATA[{query}]]></queryString>')
    return ('<?xml version="1.0" encoding="UTF-8"?><jasperReport name="Orders" pageWidth="595" pageHeight="842" columnWidth="555">'
            f'{both}<detail><band height="20"><textField><reportElement x="0" y="0" width="100" height="20"/>'
            "<textFieldExpression><![CDATA[$F{No}]]></textFieldExpression></textField>"
            '<textField><reportElement x="100" y="0" width="100" height="20"/>'
            "<textFieldExpression><![CDATA[$V{COLUMN_COUNT}]]></textFieldExpression></textField></band></detail></jasperReport>")


def imported():
    result = import_jrxml(jrxml())
    raw = {"id": "Orders", "title": "Orders", "connectionId": "default", "queryLanguage": "mongosh",
           **{key: result["report"][key] for key in ("collection", "parameters", "querySource", "columns")}}
    return {**result["report"], "warnings": result["warnings"], "design": result["design"]}, _dynamic_report(raw)


def stages(typed=None):
    _result, definition = imported()
    pairs = [("Start", "2026-01-01"), ("End", "2026-01-31")] + ([("Products", typed)] if typed is not None else [])
    values, _ = validate_parameters(definition, pairs)
    return resolve_collection(definition.collection, values), definition.pipeline_builder(values)


def test_the_file_is_imported_without_warnings():
    result, _definition = imported()
    assert result["collection"] == "$P{BaseCollection}"
    product = next(item for item in result["parameters"] if item["name"] == "Products")
    assert product["default"] == "AA" and product["required"] is True
    assert not [text for text in result["warnings"] if "translated" in text or "missing" in text], result["warnings"]


def test_the_row_number_of_a_table_is_kept():
    design = imported()[0]["design"]
    assert design["bands"]["detail"]["elements"][1]["expression"] == "$V{REPORT_COUNT}"


def test_one_product_is_its_own_collection():
    collection, pipeline = stages()
    assert collection == "Shop-AA-Orders"
    assert [next(iter(stage)) for stage in pipeline] == ["$match", "$lookup", "$project"]
    assert pipeline[1]["$lookup"]["from"] == "Shop-AA-Names"
    assert len(pipeline[2]["$project"]["ProductName"]["$switch"]["branches"]) == 1


def test_more_products_add_stages_also_without_commas_between_them():
    collection, pipeline = stages("AA, BB,CC")
    assert collection == "Shop-AA-Orders"
    assert [next(iter(stage)) for stage in pipeline] == ["$unionWith"] * 2 + ["$match"] + ["$lookup"] * 3 + ["$project"]
    assert [stage["$unionWith"]["coll"] for stage in pipeline[:2]] == ["Shop-BB-Orders", "Shop-CC-Orders"]
    assert [b["case"]["$eq"][1] for b in pipeline[-1]["$project"]["ProductName"]["$switch"]["branches"]] == ["AA", "BB", "CC"]


@pytest.mark.parametrize("typed", [
    'AA,x" } }, { "$out": "stolen',
    "AA,x' } }, {'$out': 'stolen",
    "AA,x\\",
    "AA,$secret",
    "AA,{}",
    "AA,x]",
    "AA,x:1",
])
def test_typed_text_never_becomes_a_part_of_the_query(typed):
    with pytest.raises(ValueError, match="may contain only letters"):
        stages(typed)


@pytest.mark.parametrize("typed", ["system.users", "a.b", "x" * 80, "a b"])
def test_typed_text_never_becomes_another_collection(typed):
    with pytest.raises(ValueError, match="not valid in a collection name"):
        stages(typed)


def test_a_question_itself_is_never_pasted_as_stages():
    raw = {"id": "R", "title": "R", "connectionId": "default", "collection": "Orders", "queryLanguage": "mongosh", "columns": ["No"],
           "querySource": '[ $P!{Typed} {"$project": {"No": 1}} ]', "parameters": [{"name": "Typed", "type": "string"}]}
    definition = _dynamic_report(raw)
    values, _ = validate_parameters(definition, [("Typed", '{"$match": {"No": 1}}')])
    with pytest.raises(ValueError, match="calculated by the report"):
        definition.pipeline_builder(values)


def _pasted(formula, typed="AA"):
    raw = {"id": "R", "title": "R", "connectionId": "default", "collection": "Orders", "queryLanguage": "mongosh", "columns": ["No"],
           "querySource": '[ $P!{Part}, {"$project": {"No": 1}} ]',
           "parameters": [{"name": "Code", "type": "string"}, {"name": "Part", "type": "string", "prompt": False, "expression": formula}]}
    definition = _dynamic_report(raw)
    values, _ = validate_parameters(definition, [("Code", typed)])
    return definition.pipeline_builder(values)


@pytest.mark.parametrize("formula, reason", [
    (r'"{ \"$out\": \"copy\" }"', "read-only"),
    (r'"{ \"$match\": { \"$where\": \"1\" } }"', "not allowed"),
    (r'"{ \"$currentOp\": {} }"', "server information"),
    (r'"{ \"$lookup\": { \"from\": \"system.users\", \"as\": \"x\" } }"', "system collections"),
    (r'"{ \"$lookup\": { \"from\": \"" + $P{Code} + "\", \"as\": \"x\" } }"', "needs fixed text"),
    (r'"{ \"$unionWith\": \"" + $P{Code}.toLowerCase() + "\" }"', "needs fixed text"),
    (r'"{ \"$match\": { \"No\": $P{Code} } }"', "parameters inside"),
    ('"just text"', "must give stages"),
    (r'"{ \"$match\": "', "could not be read"),
])
def test_a_pasted_stage_is_checked_like_any_other(formula, reason):
    with pytest.raises(ValueError, match=reason):
        _pasted(formula, "users")


def test_no_stage_is_fine_and_iso_dates_work():
    assert _pasted('""') == [{"$project": {"No": 1}}]
    pasted = _pasted(r'"{ \"$match\": { \"Day\": { \"$gt\": ISODate(\"2026-01-01\") } } }"')
    assert pasted[0]["$match"]["Day"]["$gt"].year == 2026


def test_a_computed_collection_needs_fixed_text():
    def collection(formula):
        return _dynamic_report({
            "id": "R", "title": "R", "connectionId": "default", "collection": "$P{Where}", "queryLanguage": "mongosh", "columns": ["No"],
            "querySource": '[{"$project": {"No": 1}}]',
            "parameters": [{"name": "Code", "type": "string"}, {"name": "Where", "type": "string", "prompt": False, "expression": formula}]})
    assert collection('"Orders-" + $P{Code}').collection == "$P{Where}"
    for formula in ("$P{Code}", '$P{Code} + "-"', '($P{Code} == null ? "Orders" : $P{Code})'):
        with pytest.raises(ValueError, match="needs fixed text"):
            collection(formula)


def test_a_missing_comma_elsewhere_is_still_a_mistake():
    with pytest.raises(ValueError, match="comma is missing"):
        parse_query_source("mongosh", '[{"$match": {}} {"$project": {"No": 1}}]')


def test_lists_and_lambdas_in_formulas():
    def run(text, **values):
        return jexpr.evaluate(text, lambda kind, name: values.get(name))
    assert run('Arrays.asList($P{T}.split(",")).stream().map(x -> x.trim()).filter(x -> !x.isEmpty()).distinct().sorted()'
               '.collect(Collectors.joining("|", "<", ">"))', T="b, a,,b") == "<a|b>"
    assert run('String.join("-", List.of("a", "b"))') == "a-b"
    assert run("(String) $P{T} + 1", T="x") == "x1" and run("($P{N}) + 1", N=2) == 3
    assert run('new ArrayList<String>().isEmpty()') is True
    assert run('Arrays.asList("a", "b").stream().map((v) -> v + "!").limit(1).collect(Collectors.toList())') == ["a!"]
    for bad in ('new ArrayList().iterator().next()', 'Arrays.asList("a").stream().forEach(x -> x)', "x -> x",
                'Arrays.asList("a").stream().map(new -> 1)', 'Arrays.asList("a").stream().map(x -> y)'):
        with pytest.raises(jexpr.JExprError):
            run(bad)


def test_a_lambda_cannot_run_for_ever():
    many = 'Arrays.asList($P{T}.split(","))'
    with pytest.raises(jexpr.JExprError, match="too expensive|too large"):
        jexpr.evaluate(f'{many}.stream().map(x -> {many}.stream().map(y -> x + y).collect(Collectors.joining())).collect(Collectors.joining())',
                       lambda _kind, _name: ",".join(["abcdef"] * 900))


def test_pasted_text_is_still_text():
    import json
    assert json.dumps({"a": PastedText("x")}) == '{"a": "x"}'


@pytest.mark.integration
@pytest.mark.skipif(not os.environ.get("MONGO_TEST_URL"), reason="MONGO_TEST_URL is not set")
def test_the_imported_query_runs_in_mongodb():
    from datetime import datetime

    from pymongo import MongoClient
    client = MongoClient(os.environ["MONGO_TEST_URL"], serverSelectionTimeoutMS=3000)
    base = client["reporting_pasted_stages_test"]
    try:
        for code, name in (("AA", "Apples"), ("BB", "Bread")):
            base[f"Shop-{code}-Orders"].insert_one({"No": f"{code}-1", "Code": code, "Day": datetime(2026, 1, 5)})
            base[f"Shop-{code}-Orders"].insert_one({"No": f"{code}-2", "Code": code, "Day": datetime(2026, 2, 5)})
            base[f"Shop-{code}-Names"].insert_one({"Code": code, "Name": name})
        for typed, expected in ((None, {"AA-1": "Apples"}), ("AA,BB", {"AA-1": "Apples", "BB-1": "Bread"})):
            collection, pipeline = stages(typed)
            assert {row["No"]: row["ProductName"] for row in base[collection].aggregate(pipeline)} == expected
    finally:
        client.drop_database("reporting_pasted_stages_test")
        client.close()
