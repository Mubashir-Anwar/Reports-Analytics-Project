"""What an import converts: one list for .jrxml report files and one for .pbit / .pbix dashboard files.

The lists are built from the importers' own tables (jrxml.ELEMENTS, jrxml.BANDS, jrxml.CALC_MAP, powerbi.VISUAL_TYPES,
powerbi.DECORATIVE, powerbi.DAX_AGG), so a change to an importer changes what is shown. Each item has a status:

* ``yes``    converted as it is
* ``partly`` converted with a difference (the note says which)
* ``no``     left out; the import reports it

``catalog()`` is the whole list (shown before a file is chosen); ``scan_jrxml`` and ``scan_dashboard`` say which items
one file has, how many of each and what happens to them (shown before the import is applied). Nothing is saved.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from defusedxml import ElementTree as SafeET

from backend.app.analytics import powerbi
from backend.app.importers import jrxml

YES, PARTLY, NO = "yes", "partly", "no"

# ------------------------------------------------------------------ .jrxml
ELEMENT_LABELS = {"staticText": "Static text", "textField": "Text field", "line": "Line", "rectangle": "Rectangle", "image": "Image"}
ELEMENT_NOTES = {"image": "choose its picture files (PNG/JPEG) together with the .jrxml; a picture kept in a field is read for each record"}
# elements a .jrxml may have that are not converted (each one is reported by the import); every *Chart tag is "chart"
JRXML_NOT = {"frame": "Frame (its elements are left out too)", "subreport": "Subreport", "chart": "Chart", "crosstab": "Crosstab",
             "ellipse": "Ellipse", "break": "Page or column break", "genericElement": "Generic element"}
COMPONENT_LABELS = {"table": "Table component", "list": "List or other component", "barbecue": "Barcode (barbecue)",
                    "barcode4j": "Barcode (barcode4j)", "map": "Map component", "spiderChart": "Spider chart"}
BAND_LABELS = {"title": "Title", "pageHeader": "Page header", "columnHeader": "Column header", "detail": "Detail",
               "columnFooter": "Column footer", "pageFooter": "Page footer", "lastPageFooter": "Last page footer",
               "summary": "Summary", "noData": "No data", "background": "Background"}
CALC_LABELS = {"Sum": "Sum", "Count": "Count", "Average": "Average", "Lowest": "Lowest", "Highest": "Highest", "First": "First"}
VARIABLE_NOT = ("Nothing", "DistinctCount", "StandardDeviation", "Variance", "System")


def _item(key: str, name: str, status: str, note: str = "") -> dict[str, str]:
    return {"key": key, "name": name, "status": status, "note": note}


def jrxml_sections() -> list[dict[str, Any]]:
    elements = [_item(f"element:{tag}", ELEMENT_LABELS.get(tag, tag), YES, ELEMENT_NOTES.get(tag, "")) for tag in jrxml.ELEMENTS]
    elements.append(_item("component:table", "Table component", PARTLY,
                          "the first table becomes column header and detail rows; its table header / footer, column footers and "
                          "merged (grouped) column headers are left out"))
    for tag, label in JRXML_NOT.items():
        elements.append(_item(f"element:{tag}", label, NO, "rebuild it in the designer"))
    for tag, label in COMPONENT_LABELS.items():
        if tag != "table":
            elements.append(_item(f"component:{tag}", label, NO, "rebuild it in the designer"))
    bands = [_item(f"band:{key}", BAND_LABELS.get(key, key), YES, "several bands in one section keep their own print-when"
                   if key == "detail" else "") for key in jrxml.BANDS]
    bands.append(_item("band:group", "Group header and footer", PARTLY, "a group on one field is converted; a group on any other "
                                                                       "expression is left out (add it under Outline → Groups)"))
    data = [
        _item("query:MongoDbQuery", "MongoDB query (MongoDbQuery)", YES, "the collection and pipeline go to the Setup tab"),
        _item("query:other", "Query in another language", PARTLY, "the text is kept; check it on the Setup tab, the import may fail"),
        _item("data:field", "Fields", YES, "a field that is not in the query output stays empty"),
        _item("data:parameter", "Parameters", YES, "prompting ones become report questions; derived ones are computed"),
        _item("data:sortField", "Sort fields", YES, "skipped when a field is not in the query output"),
        _item("data:subDataset", "Sub-datasets", PARTLY, "only their parameters are read"),
        _item("data:style", "Styles", YES, "font, colours, borders and alignment are copied onto each element"),
        _item("data:font", "Fonts", PARTLY, "a font that is not on this server prints as SansSerif until its .ttf is added under Fonts"),
    ]
    variables = [_item(f"calc:{calc}", f"Variable: {CALC_LABELS.get(calc, calc)}", YES, "of one field, for the report or a group")
                 for calc in jrxml.CALC_MAP]
    variables += [_item(f"calc:{calc}", f"Variable: {'an expression (no calculation)' if calc == 'Nothing' else calc}", NO,
                        "left out; rebuild it in the designer") for calc in VARIABLE_NOT]
    expressions = [
        _item("expr:simple", "Field, parameter and variable references, text and numbers joined with +", YES),
        _item("expr:pattern", "Date and number patterns (SimpleDateFormat, DecimalFormat)", YES),
        _item("expr:java", "Other Java expressions", PARTLY, "kept when the expression language here reads them; otherwise "
                                                           "left empty with a To do"),
        _item("expr:printWhen", "Print-when expressions (elements and bands)", PARTLY, "same rule as other expressions"),
        _item("link:Reference", "Hyperlink to a web or e-mail address", YES),
        _item("link:ReportExecution", "Hyperlink that opens another report", YES),
        _item("link:other", "Other hyperlink types (anchors, pages)", NO),
    ]
    return [{"title": "Elements", "items": elements}, {"title": "Bands", "items": bands}, {"title": "Data", "items": data},
            {"title": "Variables", "items": variables}, {"title": "Expressions and links", "items": expressions}]


# ------------------------------------------------------------------ .pbit / .pbix
VISUAL_LABELS = {"kpi": "Card", "column": "Column chart", "bar": "Bar chart", "line": "Line chart", "area": "Area chart",
                 "pie": "Pie chart", "donut": "Donut chart", "scatter": "Scatter chart", "table": "Table", "slicer": "Slicer"}
DASHBOARD_NOT = (
    ("other:pageFilters", "Page and report filters", "add filters on the dashboard"),
    ("other:formatting", "Formatting (colours, fonts, titles' style)", "the look here is used"),
    ("other:query", "Data shaping (query) steps", "each table gets its own dataset and query here"),
    ("other:otherDax", "Other formula measures and calculated columns", "add them as fields of the dataset"),
)


def dashboard_sections() -> list[dict[str, Any]]:
    visuals = []
    for kind, (ours, _options, note) in powerbi.VISUAL_TYPES.items():
        visuals.append(_item(f"visual:{kind}", f"{kind} → {VISUAL_LABELS.get(ours, ours)}", PARTLY if note else YES, note))
    visuals.append(_item("visual:decorative", "Text boxes, images, shapes, buttons and navigators", NO,
                         ", ".join(sorted(powerbi.DECORATIVE))))
    visuals.append(_item("visual:other", "Any other visual type (custom visuals, maps, …)", NO, "each one is listed by the import"))
    simple = ", ".join(sorted(name for name, agg in powerbi.DAX_AGG.items() if agg)) + ", COUNTROWS"
    model = [
        _item("model:pages", "Pages", YES, "each page becomes a dashboard; visuals keep about the same place"),
        _item("model:columns", "Columns with their summarisation", YES),
        _item("model:dateLevels", "Date levels (year, quarter, month, day)", YES),
        _item("model:measures", "Simple measures", YES, f"{simple} of one column or table"),
        _item("model:relationships", "Relationships between tables", PARTLY, "from a .pbit; a .pbix does not carry them"),
        _item("model:pbix", "A .pbix data model and data", NO, "only its report part is read: measures, column types and "
                                                              "relationships are missing; a template (.pbit) gives the full model"),
    ]
    other = [_item(key, name, NO, note) for key, name, note in DASHBOARD_NOT]
    return [{"title": "Visuals", "items": visuals}, {"title": "Model", "items": model}, {"title": "Not converted", "items": other}]


def catalog() -> dict[str, Any]:
    return {"jrxml": {"title": "Report file (.jrxml)", "sections": jrxml_sections()},
            "dashboard": {"title": "Dashboard template or report file (.pbit, .pbix)", "sections": dashboard_sections()}}


def _index(sections: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    return {item["key"]: item for section in sections for item in section["items"]}


def _found(index: dict[str, dict[str, str]], counts: Counter, extra: dict[str, dict[str, str]] | None = None) -> list[dict[str, Any]]:
    order = {YES: 0, PARTLY: 1, NO: 2}
    out = []
    for key, count in counts.items():
        item = (extra or {}).get(key) or index.get(key)
        if item:
            out.append({**item, "count": count})
    return sorted(out, key=lambda item: (order[item["status"]], item["name"]))


def summary(found: list[dict[str, Any]]) -> dict[str, int]:
    totals = {YES: 0, PARTLY: 0, NO: 0}
    for item in found:
        totals[item["status"]] += item["count"]
    return totals


# ------------------------------------------------------------------ one file
def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def scan_jrxml(xml_text: str) -> dict[str, Any]:
    """Which listed items this .jrxml has and how many of each. What sits inside a left-out frame, chart, subreport or
    component is not counted: it is left out with it."""
    if not isinstance(xml_text, str) or not xml_text.strip() or len(xml_text.encode("utf-8")) > jrxml.MAX_JRXML_BYTES:
        raise ValueError("The .jrxml is empty or too big")
    try:
        root = SafeET.fromstring(xml_text)
    except Exception as exc:  # noqa: BLE001 - defusedxml raises several kinds
        raise ValueError(f"The .jrxml could not be read: {str(exc)[:200]}") from None
    if _local(root.tag) != "jasperReport":
        raise ValueError("This is not a .jrxml report file")
    index = _index(jrxml_sections())
    counts: Counter = Counter()
    for key in jrxml.BANDS:
        holder = next((child for child in root if _local(child.tag) == key), None)
        if holder is not None and any(_local(band.tag) == "band" and (len(band) or float(band.get("height") or 0)) for band in holder):
            counts[f"band:{key}"] += 1

    def walk(node: Any) -> None:
        tag = _local(node.tag)
        kind = node.get("hyperlinkType")
        if kind not in (None, "", "None"):
            counts[f"link:{kind}" if kind in jrxml.HYPERLINKS else "link:other"] += 1
        if f"element:{tag}" in index and tag in jrxml.ELEMENTS:
            counts[f"element:{tag}"] += 1
        elif f"element:{tag}" in index or (tag.endswith("Chart") and tag != "chart"):
            counts[f"element:{tag}" if f"element:{tag}" in index else "element:chart"] += 1
            return                                                   # left out with everything in it
        elif tag == "componentElement":
            kinds = [_local(child.tag) for child in node if _local(child.tag) != "reportElement"]
            key = f"component:{kinds[0]}" if kinds and f"component:{kinds[0]}" in index else "component:list"
            counts[key] += 1
            if key != "component:table":
                return
        elif tag == "group":
            counts["band:group"] += 1
        elif tag == "field":
            counts["data:field"] += 1
        elif tag == "parameter" and not (node.get("name") or "").startswith(("REPORT_", "JASPER_", "IS_IGNORE")):
            counts["data:parameter"] += 1
        elif tag in ("sortField", "subDataset", "style"):
            counts[f"data:{tag}"] += 1
        elif tag == "queryString":
            counts["query:MongoDbQuery" if (node.get("language") or "").lower() == "mongodbquery" else "query:other"] += 1
        elif tag == "variable" and _own_variable(node.get("name") or ""):
            calc = node.get("calculation") or "Nothing"
            counts[f"calc:{calc}" if f"calc:{calc}" in index else "calc:Nothing"] += 1
        elif tag == "printWhenExpression" and (node.text or "").strip():
            counts["expr:printWhen"] += 1
        elif tag == "textFieldExpression" and (node.text or "").strip():
            counts[_expression_kind(node.text.strip())] += 1
        for child in node:
            walk(child)
    walk(root)
    counts = Counter({key: n for key, n in counts.items() if n})
    found = _found(index, counts)
    return {"kind": "jrxml", "found": found, "summary": summary(found)}


def _own_variable(name: str) -> bool:
    """The importer's rule: built-in variables and the counters every group has are not the report's own."""
    from backend.app.rendering import engine as designer_render
    return not (name in designer_render.BUILTIN_VARIABLES or name.endswith("_COUNT") or name.startswith(("PAGE_", "COLUMN_")))


SIMPLE_PART = re.compile(r'\s*(?:"(?:[^"\\]|\\.)*"|\$[FPV]\{[^{}]+\}|-?\d+(?:\.\d+)?)\s*')
PATTERN_CALL = re.compile(r'new\s+java\.text\.(?:SimpleDateFormat|DecimalFormat)\(')


def _expression_kind(text: str) -> str:
    if PATTERN_CALL.match(text):
        return "expr:pattern"
    if all(SIMPLE_PART.fullmatch(part) for part in jrxml._split_plus(text)):
        return "expr:simple"
    return "expr:java"


def scan_dashboard(template: dict[str, Any]) -> dict[str, Any]:
    """Which listed items this .pbit / .pbix has (template from powerbi.open_template / open_parts)."""
    index = _index(dashboard_sections())
    counts: Counter = Counter()
    extra: dict[str, dict[str, str]] = {}
    pbix = template.get("kind") == "pbix"
    counts["model:pages"] = len(template.get("pages") or [])
    for page in template.get("pages") or []:
        for visual in page.get("visuals") or []:
            kind = visual.get("type") or ""
            if kind in powerbi.DECORATIVE:
                counts["visual:decorative"] += 1
            elif f"visual:{kind}" in index:
                counts[f"visual:{kind}"] += 1
            else:
                key = f"visual:other:{kind or 'custom'}"
                extra[key] = _item(key, f"{kind or 'custom'} visual", NO, "no counterpart here; it is left out")
                counts[key] += 1
    model_tables = powerbi.tables(template.get("model") or {})
    for table in model_tables.values():
        counts["model:columns"] += len(table.get("columns") or [])
        for value in (table.get("measures") or {}).values():
            counts["model:measures" if value is not None else "other:otherDax"] += 1
    relationships = (template.get("model") or {}).get("relationships") or []
    if relationships and not pbix:
        counts["model:relationships"] = len(relationships)
    if pbix:
        counts["model:pbix"] = 1
    counts = Counter({key: n for key, n in counts.items() if n})
    found = _found(index, counts, extra)
    return {"kind": "pbix" if pbix else "pbit", "found": found, "summary": summary(found)}
