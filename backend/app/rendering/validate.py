"""Checking a design before it is saved or run: every element, band, dataset, join and hyperlink.
Nothing in a design is ever executed; a design that fails a rule is refused with the reason.

Part of the report engine; import from backend.app.rendering.engine (see its docstring)."""
from __future__ import annotations

import base64
import contextvars
import math
import os
import re
from datetime import date, datetime
from typing import Any

from backend.app import fonts as own_fonts
from backend.app.expressions import functions as builtin, jexpr
from backend.app.rendering.design_spec import (
    BAND_KEYS,
    BARCODE_TYPES,
    BUILTIN_VARIABLES,
    CALCULATIONS,
    CHART_TYPES,
    COLOR_RE,
    CROSSTAB_CALCULATIONS,
    DATASET_COMPONENTS,
    DATASET_LANGUAGES,
    DATASET_PARAMETER_TYPES,
    DATASET_TYPES,
    ELEMENT_TYPES,
    EVALUATION_TIMES,
    FONT_NAMES,
    HYPERLINK_TYPES,
    IMAGE_RE,
    JOIN_KINDS,
    LINE_SPACINGS,
    LINE_STYLES,
    LINK_ELEMENTS,
    LINK_PARAMETER,
    LINK_REPORT_ID,
    MAX_BANDS,
    MAX_DATASETS,
    MAX_ELEMENTS,
    MAX_JOIN_FIELDS,
    MAX_JOIN_KEYS,
    NAME_RE,
    NO_DATA_TYPES,
    POSITION_TYPES,
    RESET_TYPES,
    ROTATIONS,
    STRETCH_TYPES,
    TABLE_FOOTERS,
    TEXT_ADJUSTS,
    TOKEN_RE,
)
from backend.app.rendering.markup import (
    MARKUPS,
)
from backend.app.rendering.values import (
    template_parts,
)


# ----------------------------------------------------------------- validation
def _num(value: Any, name: str, low: float, high: float, default: float | None = None) -> float:
    if value is None and default is not None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(number) or number < low or number > high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}")
    return number


def _color(value: Any, name: str) -> str | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not COLOR_RE.fullmatch(value):
        raise ValueError(f"{name} must be in #RRGGBB format")
    return value


FIELD_ONLY_RE = re.compile(r"\s*\$F\{([^{}]+)\}\s*")


# The widest or tallest page. Very wide list reports exist (one column per field, for a spreadsheet); a PDF page ends at
# 14,400 points, so pdf.py draws a larger one smaller to fit.
MAX_PAGE = 60_000


def tokens_in(expression: str) -> list[tuple[str, str]]:
    return TOKEN_RE.findall(expression or "")


def _font_choice(name: Any) -> str:
    """A built-in font or the name of an own one (kept when its file is not there yet: it prints in SansSerif)."""
    return name if isinstance(name, str) and (name in FONT_NAMES or own_fonts.NAME_RE.fullmatch(name)) else "SansSerif"


def validate_design(design: Any, columns: list[str], parameter_names: set[str]) -> dict[str, Any]:
    """Return a normalized copy of `design` or raise ValueError (English message)."""
    if not isinstance(design, dict):
        raise ValueError("design must be a JSON object")
    raw_page = design.get("page") or {}
    margins = raw_page.get("margins") or {}
    page = {
        "width": _num(raw_page.get("width"), "page.width", 100, MAX_PAGE, 595),
        "height": _num(raw_page.get("height"), "page.height", 100, MAX_PAGE, 842),
        "margins": {side: _num(margins.get(side), f"margins.{side}", 0, 300, 30)
                    for side in ("top", "right", "bottom", "left")},
        "ignorePagination": raw_page.get("ignorePagination") is True,
        # Excel/CSV: "grid" = the whole page laid out in cells like the classic XLSX exporter (headings, images,
        # every band); "table" = one header row and one row per record (best for data analysis).
        "sheetLayout": raw_page.get("sheetLayout") if raw_page.get("sheetLayout") in ("grid", "mixed") else "table",
        # designer only: vertical guide lines (x in px from the left margin), like a classic report designer's ruler guides
        # Report properties (a classic report designer: Report → Properties)
        "whenNoDataType": raw_page.get("whenNoDataType") if raw_page.get("whenNoDataType") in NO_DATA_TYPES else "Auto",
        "titleNewPage": raw_page.get("titleNewPage") is True,
        "summaryNewPage": raw_page.get("summaryNewPage") is True,
        "floatColumnFooter": raw_page.get("floatColumnFooter") is True,
        "guides": sorted({round(float(value), 1) for value in (raw_page.get("guides") if isinstance(raw_page.get("guides"), list) else [])[:50]
                          if isinstance(value, (int, float)) and not isinstance(value, bool)
                          and math.isfinite(value) and -300 <= value <= MAX_PAGE}),
    }

    # Custom functions (Formulas → Custom Functions): Name(input, ...) = a formula over its inputs, usable in every expression.
    functions: list[dict[str, Any]] = []
    raw_functions = design.get("functions") or []
    if not isinstance(raw_functions, list):
        raise ValueError("functions must be a list")
    if len(raw_functions) > jexpr.MAX_FUNCTIONS:
        raise ValueError(f"At most {jexpr.MAX_FUNCTIONS} custom functions")
    for item in raw_functions:
        if not isinstance(item, dict):
            raise ValueError("Each custom function must be an object")
        functions.append({"name": str(item.get("name", "")).strip(),
                          "params": [str(p).strip() for p in (item.get("params") or []) if str(p).strip()],
                          "body": str(item.get("body", "") or "").strip(),
                          "description": str(item.get("description", "") or "").strip()[:300]})
    try:
        jexpr.compile_functions(functions)
    except jexpr.JExprError as error:
        raise ValueError(str(error)) from None
    function_names = {f["name"] for f in functions}

    # Setup → Fields: a label and a display format per field, used wherever the field is printed on its own ($F{X})
    # and its text field has no Pattern of its own. {"Amount": {"label": "Amount (PKR)", "pattern": "#,##0.00"}}
    raw_formats = design.get("fieldFormats") or {}
    if not isinstance(raw_formats, dict):
        raise ValueError("fieldFormats must be an object")
    field_formats: dict[str, dict[str, str]] = {}
    for name, info in list(raw_formats.items())[:2000]:
        if not isinstance(info, dict):
            continue
        label = str(info.get("label", "") or "").strip()[:120]
        pattern = str(info.get("pattern", "") or "").strip()[:60]
        if label or pattern:
            field_formats[str(name)[:200]] = {**({"label": label} if label else {}), **({"pattern": pattern} if pattern else {})}

    field_names = set(columns)
    calculated: list[dict[str, str]] = []
    for item in design.get("calculatedFields", []) or []:
        name = str(item.get("name", "")) if isinstance(item, dict) else ""
        if not NAME_RE.fullmatch(name) or name in field_names:
            raise ValueError(f"A calculated field needs a valid, unique name: {name!r}")
        calculated.append({"name": name, "expression": str(item.get("expression", ""))[:500]})
        field_names.add(name)

    groups: list[dict[str, str]] = []
    for item in design.get("groups", []) or []:
        name = str(item.get("name", "")) if isinstance(item, dict) else ""
        field = str(item.get("field", "")) if isinstance(item, dict) else ""
        if not NAME_RE.fullmatch(name) or any(g["name"] == name for g in groups):
            raise ValueError(f"A group needs a valid, unique name: {name!r}")
        if field not in field_names:
            raise ValueError(f"The field of group '{name}' does not exist: {field!r}")
        groups.append({"name": name, "field": field})
    if len(groups) > 5:
        raise ValueError("At most 5 groups are allowed")

    variables: list[dict[str, Any]] = []
    for item in design.get("variables", []) or []:
        if not isinstance(item, dict):
            raise ValueError("Each variable must be a JSON object")
        name = str(item.get("name", ""))
        if not NAME_RE.fullmatch(name) or name in BUILTIN_VARIABLES or any(v["name"] == name for v in variables):
            raise ValueError(f"A variable needs a valid, unique name: {name!r}")
        calculation = str(item.get("calculation", "Sum"))
        if calculation not in CALCULATIONS:
            raise ValueError(f"The calculation of variable '{name}' must be one of {', '.join(sorted(CALCULATIONS))}")
        field = str(item.get("field", ""))
        if calculation != "Count" and field not in field_names:
            raise ValueError(f"The field of variable '{name}' does not exist: {field!r}")
        reset = str(item.get("resetType", "Report"))
        if reset not in RESET_TYPES:
            raise ValueError(f"The resetType of variable '{name}' must be Report or Group")
        reset_group = str(item.get("resetGroup", ""))
        if reset == "Group" and not any(g["name"] == reset_group for g in groups):
            raise ValueError(f"The resetGroup of variable '{name}' is not an existing group")
        variables.append({"name": name, "calculation": calculation, "field": field,
                          "resetType": reset, "resetGroup": reset_group if reset == "Group" else ""})
    variable_names = {v["name"] for v in variables} | BUILTIN_VARIABLES
    sort_spec: list[dict[str, str]] = []
    for item in design.get("sort", []) or []:
        if not isinstance(item, dict) or str(item.get("field", "")) not in field_names:
            raise ValueError("The sort field does not exist")
        sort_spec.append({"field": str(item["field"]), "order": "Descending" if item.get("order") == "Descending" else "Ascending"})

    datasets = _clean_datasets(design.get("datasets"))
    datasets_by_name = {d["name"]: d for d in datasets}
    joined = {field["as"] for d in datasets if d.get("join") for field in d["join"]["fields"]}
    for dataset in datasets:
        for key in (dataset.get("join") or {}).get("on", []):
            if key["main"] not in field_names or key["main"] in joined:
                raise ValueError(f"Data source {dataset['name']}: the report has no field {key['main']!r} to join on "
                                 "(join on a field of the report's own query)")

    counter = {"elements": 0, "image_bytes": 0}
    seen_images: set[str] = set()

    def check_expression(expression: str, where: str, fields: set[str] | None = None) -> None:
        for kind, name in tokens_in(expression):
            known = {"F": field_names if fields is None else fields, "P": parameter_names, "V": variable_names}[kind]
            if name not in known:
                raise ValueError(f"{where}: ${kind}{{{name}}} is not defined")
        text = expression[1:] if expression.lstrip().startswith("=") else expression
        for name in sorted(jexpr.called_functions(text.strip()) - function_names - builtin.NAMES):
            raise ValueError(f"{where}: the function {name}() is not defined (add it under Formulas → Custom Functions)")

    def clean_element(raw: Any, band_name: str) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise ValueError(f"{band_name}: each element must be a JSON object")
        counter["elements"] += 1
        if counter["elements"] > MAX_ELEMENTS:
            raise ValueError(f"At most {MAX_ELEMENTS} elements are allowed")
        kind = str(raw.get("type", ""))
        if kind not in ELEMENT_TYPES:
            raise ValueError(f"{band_name}: invalid element type: {kind!r}")
        element: dict[str, Any] = {
            "id": re.sub(r"[^A-Za-z0-9_-]", "", str(raw.get("id", "")))[:80] or f"el-{counter['elements']}",
            "type": kind,
            "x": _num(raw.get("x"), "x", -2000, MAX_PAGE, 0),
            "y": _num(raw.get("y"), "y", -2000, MAX_PAGE, 0),
            "width": _num(raw.get("width"), "width", 1, MAX_PAGE, 100),
            "height": _num(raw.get("height"), "height", 0, 5000, 20),
            "fontSize": _num(raw.get("fontSize"), "fontSize", 4, 96, 10),
            "fontName": _font_choice(raw.get("fontName")),
            "bold": raw.get("bold") is True,
            "italic": raw.get("italic") is True,
            "underline": raw.get("underline") is True,
            "markup": raw.get("markup") if raw.get("markup") in MARKUPS else "none",
            "align": raw.get("align") if raw.get("align") in ("left", "center", "right", "justified") else "left",
            "vAlign": raw.get("vAlign") if raw.get("vAlign") in ("top", "middle", "bottom") else "top",
            "color": _color(raw.get("color"), "color") or "#000000",
            "backColor": _color(raw.get("backColor"), "backColor"),
            "borderColor": _color(raw.get("borderColor"), "borderColor"),
            "borderWidth": _num(raw.get("borderWidth"), "borderWidth", 0, 20, 0),
            # classic "Stretch With Overflow" (textAdjust=StretchHeight): long text makes the element and its band taller
            "stretch": raw.get("stretch") is True and kind in ("staticText", "textField"),
            # designer only: a locked element cannot be moved or resized on the canvas
            "locked": raw.get("locked") is True,
        }
        if kind != "line" and element["height"] < 1:
            element["height"] = 1.0
        # Appearance / Advanced (a classic report designer property tabs)
        element["padding"] = _num(raw.get("padding"), "padding", 0, 50, 2)
        element["lineStyle"] = raw.get("lineStyle") if raw.get("lineStyle") in LINE_STYLES else "solid"
        raw_borders = raw.get("borders")
        if isinstance(raw_borders, dict) and any(raw_borders.get(side) for side in ("top", "right", "bottom", "left")):
            element["borders"] = {side: _num(raw_borders.get(side), f"borders.{side}", 0, 20, 0) for side in ("top", "right", "bottom", "left")}
        else:
            element["borders"] = None
        print_when = str(raw.get("printWhenExpression", "") or "").strip()[:4000]
        if print_when:
            if not jexpr.check_syntax(print_when):
                raise ValueError(f"{band_name}: the Print When expression could not be understood: {print_when[:60]}")
            check_expression(print_when, f"{band_name} Print When")
        element["printWhenExpression"] = print_when
        # Appearance: Position Type / Stretch Type ("" = the earlier automatic behaviour: float below a growing
        # text, grow with a text on the same line), Transparent, Label / Key, print details (classic names)
        element["positionType"] = raw.get("positionType") if raw.get("positionType") in POSITION_TYPES else ""
        element["stretchType"] = raw.get("stretchType") if raw.get("stretchType") in STRETCH_TYPES else ""
        element["transparent"] = raw.get("transparent") is True
        element["label"] = re.sub(r"[\x00-\x1f]", "", str(raw.get("label") or ""))[:120]
        element["key"] = re.sub(r"[\x00-\x1f]", "", str(raw.get("key") or ""))[:120]
        element["printRepeatedValues"] = raw.get("printRepeatedValues", True) is not False
        element["removeLineWhenBlank"] = raw.get("removeLineWhenBlank") is True
        element["printInFirstWholeBand"] = raw.get("printInFirstWholeBand") is True
        element["printWhenDetailOverflows"] = raw.get("printWhenDetailOverflows") is True
        element["printWhenGroupChanges"] = str(raw.get("printWhenGroupChanges") or "")[:80]
        element["hyperlink"] = _clean_hyperlink(raw.get("hyperlink"), band_name, check_expression) if kind in LINK_ELEMENTS else None
        if kind in ("staticText", "textField"):
            # Text Field / Static Text: Text Adjust, Rotation and Paragraph
            adjust = raw.get("textAdjust")
            if adjust not in TEXT_ADJUSTS:
                adjust = "StretchHeight" if element["stretch"] else "CutText"
            element["textAdjust"] = adjust
            element["stretch"] = adjust == "StretchHeight"
            element["rotation"] = raw.get("rotation") if raw.get("rotation") in ROTATIONS else "None"
            element["lineSpacing"] = raw.get("lineSpacing") if raw.get("lineSpacing") in LINE_SPACINGS else "Single"
            element["lineSpacingSize"] = _num(raw.get("lineSpacingSize"), "lineSpacingSize", 0, 500, 1)
            for name in ("firstLineIndent", "leftIndent", "rightIndent", "spacingBefore", "spacingAfter"):
                element[name] = _num(raw.get(name), name, -500 if name == "firstLineIndent" else 0, 500, 0)
            element["tabStopWidth"] = _num(raw.get("tabStopWidth"), "tabStopWidth", 1, 500, 40)
        if kind == "staticText":
            element["text"] = str(raw.get("text", ""))[:20000]
        elif kind == "textField":
            element["expression"] = str(raw.get("expression", ""))[:20000]
            element["pattern"] = str(raw.get("pattern", ""))[:60]
            if not element["expression"].lstrip().startswith("="):
                for kind_, part in template_parts(element["expression"], element["markup"] != "none"):
                    if kind_ == "formula" and not jexpr.check_syntax(part):
                        raise ValueError(f"{band_name}: the formula {{={part[:60]}}} in the text could not be understood")
            # Pattern Expression: a pattern that depends on the record, e.g. $F{Currency} == "USD" ? "$ #,##0.00" : "Rs #,##0"
            pattern_expression = str(raw.get("patternExpression", "") or "").strip()[:500]
            if pattern_expression:
                if not jexpr.check_syntax(pattern_expression):
                    raise ValueError(f"{band_name}: the Pattern Expression could not be understood: {pattern_expression[:60]}")
                check_expression(pattern_expression, f"{band_name} Pattern Expression")
            element["patternExpression"] = pattern_expression
            element["blankWhenNull"] = raw.get("blankWhenNull", True) is True
            # classic Evaluation Time: Now = while filling; Report/Auto = variables take their final (report-end) value
            element["evaluationTime"] = raw.get("evaluationTime") if raw.get("evaluationTime") in EVALUATION_TIMES else "Now"
            check_expression(element["expression"], f"{band_name} textField")
        elif kind == "barcode":
            element["barcodeType"] = raw.get("barcodeType") if raw.get("barcodeType") in BARCODE_TYPES else "qr"
            element["expression"] = str(raw.get("expression", ""))[:1000]
            element["showText"] = raw.get("showText", True) is not False
            element["evaluationTime"] = "Now"
            check_expression(element["expression"], f"{band_name} barcode")
        elif kind == "image":
            src = str(raw.get("src", ""))
            if src:
                match = IMAGE_RE.fullmatch(src)
                if not match:
                    raise ValueError(f"{band_name}: an image must be a PNG/JPEG data URL")
                try:
                    size = len(base64.b64decode(match.group(2), validate=True))
                except ValueError:
                    raise ValueError(f"{band_name}: invalid image data") from None
                counter["image_bytes"] += 0 if src in seen_images else size      # the same picture used again costs nothing
                seen_images.add(src)
                if size > 2_500_000 or counter["image_bytes"] > 8_000_000:
                    raise ValueError("Keep the images under 8 MB in total (up to 2.5 MB each)")
            element["src"] = src
            # a picture from the data: the expression gives base64 text, a data URL or bytes (PNG/JPEG)
            element["expression"] = str(raw.get("expression", "") or "").strip()[:4000]
            if element["expression"].startswith("=") and not jexpr.check_syntax(element["expression"][1:]):
                raise ValueError(f"{band_name}: the image expression could not be understood: {element['expression'][:60]}")
            check_expression(element["expression"], f"{band_name} image")
            # where the picture came from, shown on the server's resource page (the bytes are in src)
            element["srcName"] = re.sub(r"[\x00-\x1f]", "", str(raw.get("srcName") or ""))[:200]
            url = str(raw.get("srcUrl") or "").strip()
            element["srcUrl"] = url[:500] if re.match(r"^https?://", url, re.I) else ""
            element["reference"] = re.sub(r"[\x00-\x1f]", "", str(raw.get("reference") or ""))[:300]
        elif kind == "chart":
            chart_type = str(raw.get("chartType", "bar"))
            if chart_type not in CHART_TYPES:
                raise ValueError(f"{band_name}: chartType must be bar, line, pie or spider")
            category, value = str(raw.get("categoryField", "")), str(raw.get("valueField", ""))
            aggregate = str(raw.get("aggregate", "Sum"))
            # a chart can draw another data source's records (its own dataset) instead of the report's
            chart_fields = field_names
            dataset_name = str(raw.get("datasetName", "") or "")
            element["datasetName"] = dataset_name
            element["datasetParameters"] = []
            if dataset_name:
                dataset = datasets_by_name.get(dataset_name)
                if dataset is None:
                    raise ValueError(f"{band_name} chart: the dataset {dataset_name!r} does not exist (Setup -> More data sources)")
                chart_fields = set(dataset["fields"])
                declared = {p["name"] for p in dataset["parameters"]}
                for item in (raw.get("datasetParameters") or [])[:30]:
                    if not isinstance(item, dict) or str(item.get("name", "")) not in declared:
                        raise ValueError(f"{band_name} chart: each dataset parameter must be one of the dataset's parameters")
                    expression = str(item.get("expression", "") or "")[:500]
                    check_expression(expression, f"{band_name} chart dataset parameter {item['name']}")
                    element["datasetParameters"].append({"name": str(item["name"]), "expression": expression})
            if category not in chart_fields or (aggregate != "Count" and value not in chart_fields):
                raise ValueError(f"{band_name}: the chart categoryField/valueField does not exist")
            if aggregate not in {"Sum", "Count", "Average"}:
                raise ValueError(f"{band_name}: the chart aggregate must be Sum, Count or Average")
            element.update({"chartType": chart_type, "categoryField": category, "valueField": value,
                            "aggregate": aggregate, "title": str(raw.get("title", ""))[:120]})
        elif kind == "line":
            element["height"] = _num(raw.get("height"), "height", 0, 5000, 0) or 0.01
        elif kind == "note":
            element["text"] = str(raw.get("text", ""))[:2000]
        elif kind in DATASET_TYPES:
            where = f"{band_name} {kind}"
            own = field_names  # the fields this component's expressions may use
            dataset_name = str(raw.get("datasetName", "") or "") if kind in DATASET_COMPONENTS else ""
            element["datasetName"] = dataset_name
            element["datasetParameters"] = []
            if dataset_name:
                dataset = datasets_by_name.get(dataset_name)
                if dataset is None:
                    raise ValueError(f"{where}: the dataset {dataset_name!r} does not exist (Dataset and Query -> Datasets)")
                own = set(dataset["fields"])
                declared = {p["name"] for p in dataset["parameters"]}
                for item in (raw.get("datasetParameters") or [])[:30]:
                    if not isinstance(item, dict) or str(item.get("name", "")) not in declared:
                        raise ValueError(f"{where}: each dataset parameter must be one of the dataset's parameters")
                    expression = str(item.get("expression", "") or "")[:500]
                    check_expression(expression, f"{where} dataset parameter {item['name']}")  # main report scope
                    element["datasetParameters"].append({"name": str(item["name"]), "expression": expression})
            element["scope"] = "group" if raw.get("scope") == "group" and not dataset_name else "report"
            element["filterExpression"] = str(raw.get("filterExpression", "") or "").strip()[:500]
            if element["filterExpression"]:
                if not jexpr.check_syntax(element["filterExpression"]):
                    raise ValueError(f"{where}: the filter expression could not be understood")
                check_expression(element["filterExpression"], f"{where} filter", own)
            sort_field = str(raw.get("sortField", "") or "")
            if sort_field and sort_field not in own:
                raise ValueError(f"{where}: the sort field {sort_field} does not exist")
            element["sortField"] = sort_field
            element["sortOrder"] = "Descending" if raw.get("sortOrder") == "Descending" else "Ascending"
            if kind in ("table", "crosstab"):
                element["headerBackColor"] = _color(raw.get("headerBackColor"), "headerBackColor") or None
                element["headerColor"] = _color(raw.get("headerColor"), "headerColor") or "#000000"
                element["gridColor"] = _color(raw.get("gridColor"), "gridColor") or "#94a3b8"
                element["gridWidth"] = _num(raw.get("gridWidth"), "gridWidth", 0, 5, 0.5)
                element["rowHeight"] = _num(raw.get("rowHeight"), "rowHeight", 4, 300, 16)
                element["headerHeight"] = _num(raw.get("headerHeight"), "headerHeight", 0, 300, 18)
                element["repeatHeader"] = raw.get("repeatHeader", True) is not False
            if kind == "table":
                raw_columns = raw.get("columns") or []
                if not isinstance(raw_columns, list) or len(raw_columns) > 40:
                    raise ValueError(f"{where}: give at most 40 columns")
                columns_out = []
                for index, col in enumerate(raw_columns):
                    if not isinstance(col, dict):
                        raise ValueError(f"{where}: each column must be a JSON object")
                    expression = str(col.get("expression", ""))[:1000]
                    check_expression(expression, f"{where} column {index + 1}", own)
                    footer = col.get("footer") if col.get("footer") in TABLE_FOOTERS else "none"
                    columns_out.append({
                        "header": str(col.get("header", ""))[:200],
                        "expression": expression,
                        "width": _num(col.get("width"), f"{where} column width", 5, 5000, 80),
                        "pattern": str(col.get("pattern", "") or "")[:60],
                        "align": col.get("align") if col.get("align") in ("left", "center", "right") else "left",
                        "footer": footer,
                        "footerText": str(col.get("footerText", "") or "")[:200],
                    })
                element["columns"] = columns_out
                element["footerHeight"] = _num(raw.get("footerHeight"), "footerHeight", 0, 300, 18)
                element["zebraColor"] = _color(raw.get("zebraColor"), "zebraColor")
            elif kind == "crosstab":
                row_field, column_field = str(raw.get("rowField", "")), str(raw.get("columnField", ""))
                measure = str(raw.get("measureField", "") or "")
                calculation = raw.get("calculation") if raw.get("calculation") in CROSSTAB_CALCULATIONS else "Sum"
                if row_field not in own or column_field not in own:
                    raise ValueError(f"{where}: choose existing fields for the rows and the columns")
                if calculation != "Count" and measure not in own:
                    raise ValueError(f"{where}: choose an existing measure field (or the Count calculation)")
                element.update({
                    "rowField": row_field, "columnField": column_field, "measureField": measure, "calculation": calculation,
                    "pattern": str(raw.get("pattern", "") or "")[:60],
                    "rowHeaderWidth": _num(raw.get("rowHeaderWidth"), "rowHeaderWidth", 20, 3000, 100),
                    "cellWidth": _num(raw.get("cellWidth"), "cellWidth", 15, 2000, 60),
                    "cornerText": str(raw.get("cornerText", "") or "")[:200],
                    "totalBackColor": _color(raw.get("totalBackColor"), "totalBackColor"),
                    "showRowTotals": raw.get("showRowTotals", True) is not False,
                    "showColumnTotals": raw.get("showColumnTotals", True) is not False,
                })
            elif kind == "subreport":
                report_id = re.sub(r"[^A-Za-z0-9_.-]", "", str(raw.get("reportId", "")))[:120]
                mapped = []
                for item in (raw.get("parameters") or [])[:30]:
                    if not isinstance(item, dict) or not NAME_RE.fullmatch(str(item.get("name", ""))):
                        raise ValueError(f"{where}: each subreport parameter needs a valid name")
                    expression = str(item.get("expression", ""))[:500]
                    check_expression(expression, f"{where} parameter {item['name']}")
                    mapped.append({"name": str(item["name"]), "expression": expression})
                element.update({"reportId": report_id, "parameters": mapped, "showTitle": raw.get("showTitle", True) is not False})
        return element

    def clean_band(raw: Any, name: str, first: bool = True) -> dict[str, Any]:
        if raw is None:
            return {"height": 0, "elements": []}
        if not isinstance(raw, dict):
            raise ValueError(f"Band '{name}' must be a JSON object")
        height = _num(raw.get("height"), f"{name}.height", 0, MAX_PAGE, 0)
        elements = raw.get("elements", []) or []
        if not isinstance(elements, list):
            raise ValueError(f"The elements of band '{name}' must be a list")
        band: dict[str, Any] = {"height": height, "elements": [clean_element(item, name) for item in elements]}
        print_when = str(raw.get("printWhenExpression", "") or "").strip()[:4000]
        if print_when:                                     # Classic reports: a band's own Print When Expression
            if not jexpr.check_syntax(print_when):
                raise ValueError(f"Band '{name}': the Print When expression could not be understood: {print_when[:60]}")
            check_expression(print_when, f"Band {name} Print When")
            band["printWhenExpression"] = print_when
        more = raw.get("more") or []
        if first and more:
            if not isinstance(more, list) or len(more) >= MAX_BANDS:
                raise ValueError(f"At most {MAX_BANDS} bands in one section ({name})")
            band["more"] = [clean_band(item or {}, f"{name} {number}", False) for number, item in enumerate(more, start=2)]
        return band

    raw_bands = design.get("bands") or {}
    if not isinstance(raw_bands, dict):
        raise ValueError("design.bands must be a JSON object")
    bands: dict[str, Any] = {key: clean_band(raw_bands.get(key), key) for key in BAND_KEYS}
    for side in ("groupHeaders", "groupFooters"):
        mapping = raw_bands.get(side) or {}
        if not isinstance(mapping, dict):
            raise ValueError(f"design.bands.{side} must be a JSON object")
        bands[side] = {g["name"]: clean_band(mapping.get(g["name"]), f"{side}.{g['name']}") for g in groups}

    for item in calculated:
        check_expression(item["expression"], f"calculated field {item['name']}")

    # Dataset filter expression (classic reports: Dataset → Filter Expression): only records for which it is true are printed
    filter_expression = str(design.get("filterExpression", "") or "").strip()[:1000]
    if filter_expression:
        if not jexpr.check_syntax(filter_expression):
            raise ValueError(f"The report filter expression could not be understood: {filter_expression[:60]}")
        check_expression(filter_expression, "Report filter expression")

    return {"version": 1, "page": page, "calculatedFields": calculated, "groups": groups,
            "variables": variables, "sort": sort_spec, "filterExpression": filter_expression, "datasets": datasets,
            "bands": bands, "functions": functions, "fieldFormats": field_formats}


def _clean_datasets(raw: Any) -> list[dict[str, Any]]:
    """classic sub-datasets: a name, an optional own data adapter, a query, its fields and its parameters.
    The query itself is checked (read-only, parameters defined) by definitions.compile_dataset when it runs or is saved."""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_DATASETS:
        raise ValueError(f"datasets must be a list of at most {MAX_DATASETS} datasets")
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each dataset must be a JSON object")
        name = str(item.get("name", ""))
        if not NAME_RE.fullmatch(name) or any(d["name"] == name for d in out):
            raise ValueError(f"A dataset needs a valid, unique name: {name!r}")
        language = str(item.get("queryLanguage", "mongosh")).lower()
        if language not in DATASET_LANGUAGES:
            raise ValueError(f"Dataset {name}: unknown query language {language!r}")
        connection = str(item.get("connectionId", "") or "").strip()
        if connection and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", connection):
            raise ValueError(f"Dataset {name}: invalid data adapter ID")
        fields = item.get("fields") or []
        if (not isinstance(fields, list) or not fields or len(fields) > 200
                or not all(isinstance(f, str) and 0 < len(f) <= 200 for f in fields)):
            raise ValueError(f"Dataset {name}: read its fields first (at least one field)")
        params: list[dict[str, str]] = []
        for p in (item.get("parameters") or [])[:30]:
            p_name = str(p.get("name", "")) if isinstance(p, dict) else ""
            if not NAME_RE.fullmatch(p_name) or any(x["name"] == p_name for x in params):
                raise ValueError(f"Dataset {name}: each parameter needs a valid, unique name")
            p_type = str(p.get("type", "string")).lower()
            params.append({"name": p_name, "type": p_type if p_type in DATASET_PARAMETER_TYPES else "string"})
        out.append({
            "name": name, "connectionId": connection, "queryLanguage": language,
            "collection": "" if language == "sql" else str(item.get("collection", "") or "").strip()[:200],
            "querySource": str(item.get("querySource", "") or "")[:100_000],
            "fields": list(dict.fromkeys(fields)), "parameters": params,
            **({"join": join} if (join := _clean_join(item.get("join"), name, fields)) else {}),
        })
    taken: set[str] = set()
    for dataset in out:                       # two data sources cannot both fill the same report field
        for field in (dataset.get("join") or {}).get("fields", []):
            if field["as"] in taken:
                raise ValueError(f"Data source {dataset['name']}: the field name {field['as']!r} is used twice")
            taken.add(field["as"])
    return out


def _clean_join(raw: Any, name: str, fields: list[str]) -> dict[str, Any] | None:
    """A dataset joined into the report's records: {"kind": "left"|"inner", "on": [{"main", "dataset"}],
    "fields": [{"name", "as"}]}. None (no join) when it is missing or empty."""
    if raw in (None, "", {}):
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"Data source {name}: the join must be a JSON object")
    kind = str(raw.get("kind", "left") or "left")
    if kind not in JOIN_KINDS:
        raise ValueError(f"Data source {name}: the join kind must be left or inner")
    on: list[dict[str, str]] = []
    for item in raw.get("on") or []:
        main = str(item.get("main", "") or "") if isinstance(item, dict) else ""
        theirs = str(item.get("dataset", "") or "") if isinstance(item, dict) else ""
        if not main or theirs not in fields:
            raise ValueError(f"Data source {name}: each join key needs a report field and one of the data source's fields")
        on.append({"main": main[:200], "dataset": theirs})
    if not on or len(on) > MAX_JOIN_KEYS:
        raise ValueError(f"Data source {name}: join on 1 to {MAX_JOIN_KEYS} key fields")
    picked: list[dict[str, str]] = []
    for item in raw.get("fields") or []:
        field = str(item.get("name", "") or "") if isinstance(item, dict) else ""
        alias = str(item.get("as", "") or "").strip() or field if isinstance(item, dict) else ""
        if field not in fields:
            raise ValueError(f"Data source {name}: {field!r} is not one of its fields")
        if not NAME_RE.fullmatch(alias) or any(x["as"] == alias for x in picked):
            raise ValueError(f"Data source {name}: each joined field needs a valid, unique name: {alias!r}")
        picked.append({"name": field, "as": alias})
    if not picked or len(picked) > MAX_JOIN_FIELDS:
        raise ValueError(f"Data source {name}: choose 1 to {MAX_JOIN_FIELDS} fields to add to the report")
    return {"kind": kind, "on": on, "fields": picked}


def joined_fields(design: Any) -> list[str]:
    """The report fields that joined data sources add (their "as" names, in order). Reads a raw or a clean
    design; a broken one gives [] here and its error when the design is validated."""
    out: list[str] = []
    datasets = design.get("datasets") if isinstance(design, dict) else None
    for dataset in datasets if isinstance(datasets, list) else []:
        join = dataset.get("join") if isinstance(dataset, dict) else None
        for item in (join.get("fields") or []) if isinstance(join, dict) and isinstance(join.get("fields"), list) else []:
            if isinstance(item, dict):
                alias = str(item.get("as", "") or "").strip() or str(item.get("name", "") or "")
                if alias and alias not in out:
                    out.append(alias)
    return out


def join_key(value: Any) -> str | None:
    """A join key as text: 7, 7.0 and "7" match; an ObjectId matches its hex text; empty keys never match."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else repr(float(value))
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        return text
    return str(int(number)) if number.is_integer() and abs(number) < 1e15 else text


def join_index(dataset: dict[str, Any], found: list[dict[str, Any]]) -> dict[tuple[str, ...], dict[str, Any]]:
    """The first record of a joined data source for each key (a lookup: later records with the same key are not used)."""
    index: dict[tuple[str, ...], dict[str, Any]] = {}
    for item in found:
        key = tuple(join_key(item.get(k["dataset"])) for k in dataset["join"]["on"])
        if None not in key and key not in index:
            index[key] = item
    return index


def join_row(row: dict[str, Any], joins: list[tuple[dict[str, Any], dict[tuple[str, ...], dict[str, Any]]]]) -> dict[str, Any] | None:
    """One report record with the joined fields filled in; None when an inner join finds no match (the record is left out)."""
    out = dict(row)
    for dataset, index in joins:
        join = dataset["join"]
        match = index.get(tuple(join_key(row.get(k["main"])) for k in join["on"]))
        if match is None and join["kind"] == "inner":
            return None
        for field in join["fields"]:
            out[field["as"]] = None if match is None else match.get(field["name"])
    return out


# The address of this server for "open another report" links (REPORTING_PUBLIC_URL wins; else the run's own address)
LINK_BASE: contextvars.ContextVar = contextvars.ContextVar("link_base", default="")


def link_base() -> str:
    return (os.getenv("REPORTING_PUBLIC_URL", "").strip() or LINK_BASE.get() or "").rstrip("/")


def _clean_hyperlink(raw: Any, where: str, check_expression) -> dict[str, Any] | None:
    """The Hyperlink of an element, checked; None when it has none."""
    if not isinstance(raw, dict) or raw.get("type") not in HYPERLINK_TYPES:
        return None
    kind = raw["type"]
    link: dict[str, Any] = {"type": kind, "tooltip": re.sub(r"[\x00-\x1f]", "", str(raw.get("tooltip") or ""))[:200]}
    if kind == "report":
        report = str(raw.get("report") or "").strip()
        if not LINK_REPORT_ID.fullmatch(report):
            raise ValueError(f"{where}: choose the report the hyperlink opens")
        link["report"] = report
        link["folder"] = str(raw.get("folder") or "").strip()[:300]
        link["format"] = raw.get("format") if raw.get("format") in ("pdf", "xlsx", "csv") else "pdf"
        parameters = []
        for item in (raw.get("parameters") or [])[:30]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            expression = str(item.get("expression") or "").strip()[:2000]
            if not name:
                continue
            if not LINK_PARAMETER.fullmatch(name):
                raise ValueError(f"{where}: invalid hyperlink parameter name {name[:40]!r}")
            check_expression(expression, f"{where} hyperlink parameter {name}")
            parameters.append({"name": name, "expression": expression})
        link["parameters"] = parameters
    else:
        target = str(raw.get("target") or "").strip()[:2000]
        if not target:
            raise ValueError(f"{where}: give the hyperlink's {'address' if kind == 'url' else 'e-mail address'}")
        check_expression(target, f"{where} hyperlink")
        link["target"] = target
    return link
