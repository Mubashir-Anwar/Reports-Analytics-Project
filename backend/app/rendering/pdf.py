"""Drawing a design as a PDF: bands, elements, tables, crosstabs, subreports, charts, barcodes.

Part of the report engine; import from backend.app.rendering.engine (see its docstring)."""
from __future__ import annotations

import base64
import contextvars
import io
import os
from datetime import date, datetime
from typing import Any
from urllib.parse import urlencode

from backend.app import fonts as own_fonts
from backend.app.expressions import jexpr
from backend.app.rendering import rtl, shaping
from backend.app.rendering.design_spec import (
    DATASET_COMPONENTS,
    DATASET_TYPES,
    EMAIL_RE,
    FONT_FAMILY,
    IMAGE_RE,
    LINE_STYLES,
    MAX_ROWS_RENDER,
    MAX_SUBREPORT_DEPTH,
    PDF_FAMILIES,
    TOKEN_RE,
    WEB_LINK_RE,
    band_parts,
    band_present,
    section_height,
)
from backend.app.rendering.markup import (
    markup_to_paragraph,
    markup_to_text,
)
from backend.app.rendering.validate import (
    FIELD_ONLY_RE,
    link_base,
)
from backend.app.rendering.values import (
    _string_width,
    _to_number,
    eval_expression,
    fill_template,
    format_value,
)


# ----------------------------------------------------------------- rendering
def _font_names() -> tuple[str, str, str, str]:
    """Return (regular, bold, italic, bold-italic); optional TTF via REPORT_PDF_FONT_PATH."""
    path = os.getenv("REPORT_PDF_FONT_PATH", "").strip()
    if path and os.path.exists(path):
        try:
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            if "ReportFont" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("ReportFont", path))
                from reportlab.lib.fonts import addMapping
                for bold in (0, 1):
                    for italic in (0, 1):
                        addMapping("ReportFont", bold, italic, "ReportFont")
            return ("ReportFont",) * 4
        except Exception:  # noqa: BLE001 - fall back to built-in fonts
            pass
    return "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique"


# Set by the service around a render: loader(report_id, parameters) -> {"design", "title", "columns", "rows", "parameters"}
# for Subreport elements (the subreport runs its own query). Without a loader a subreport prints a placeholder.
SUBREPORT_LOADER: contextvars.ContextVar = contextvars.ContextVar("subreport_loader", default=None)
# Set by the service around a render: loader(dataset, parameter_values) -> list of records, for Tables / Crosstabs
# with their own dataset. Without a loader (designer preview without a data adapter) they have no rows.
DATASET_LOADER: contextvars.ContextVar = contextvars.ContextVar("dataset_loader", default=None)


class DatasetError(Exception):
    """A sub-dataset could not be read; the component prints the message instead of failing the report."""
# Not printed by themselves: break (splits the band), note (designer only), and components that expand into rows.
NOT_DRAWN = {"break", "note"} | DATASET_TYPES


def _cell(kind: str, x: float, y: float, w: float, h: float, base: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """A generated table / crosstab cell with every property the drawing and export code reads."""
    cell = {"id": "", "type": kind, "x": x, "y": y, "width": w, "height": h, "fontSize": base.get("fontSize", 9),
            "fontName": base.get("fontName", "SansSerif"), "bold": False, "italic": False, "underline": False, "markup": "none",
            "align": "left", "vAlign": "middle", "color": base.get("color") or "#000000", "backColor": None, "borderColor": None,
            "borderWidth": 0, "stretch": False, "padding": 2, "lineStyle": "solid", "borders": None, "printWhenExpression": "",
            "locked": False}
    if kind == "textField":
        cell.update({"expression": "", "pattern": "", "blankWhenNull": True, "evaluationTime": "Now"})
    else:
        cell["text"] = ""
    cell.update(extra)
    if cell.get("text") is None:
        cell["text"] = ""
    return cell


def _aggregate(calculation: str, values: list[Any]) -> Any:
    if calculation == "Count":
        return sum(1 for v in values if v is not None and v != "")
    numbers = [n for n in (_to_number(v) for v in values) if n is not None]
    if not numbers:
        return None
    if calculation == "Sum":
        return sum(numbers)
    if calculation == "Average":
        return sum(numbers) / len(numbers)
    return min(numbers) if calculation == "Min" else max(numbers)


def _hashable(value: Any) -> Any:
    return value if isinstance(value, (str, int, float, bool, date, datetime, type(None))) else str(value)


def _sort_key(value: Any) -> tuple:
    """Numbers in numeric order, then dates, then text; empty values last."""
    if value is None or value == "":
        return (3, "")
    if isinstance(value, bool):
        return (2, str(value))
    if isinstance(value, (int, float)):
        return (0, value)
    if isinstance(value, (date, datetime)):
        return (1, value.isoformat())
    return (2, str(value).lower())


def _contained(box: dict[str, Any], band: dict[str, Any]) -> list[dict[str, Any]]:
    """Elements of the band that lie inside `box` (the contents of a List)."""
    return [e for e in band["elements"] if e is not box and e["x"] >= box["x"] - 0.5 and e["y"] >= box["y"] - 0.5
            and e["x"] + e["width"] <= box["x"] + box["width"] + 0.5 and e["y"] + e["height"] <= box["y"] + box["height"] + 0.5]


class _Render:
    def __init__(self, design, title, columns, rows, parameters, total_pages):
        from reportlab.lib.colors import HexColor
        self.design, self.title = design, title
        self.columns, self.parameters = columns, parameters
        self.total_pages = total_pages
        self.hex = HexColor
        self.fonts = _font_names()
        self.own_families: dict[str, Any] = {}
        self.page = design["page"]
        self.bands = design["bands"]
        self.groups = design["groups"]
        self.variables = design["variables"]
        self.calculated = design["calculatedFields"]
        jexpr.use_functions(design.get("functions"))
        self.rows = [self._with_calculated(row) for row in rows]
        if design.get("filterExpression"):
            kept = []
            for row in self.rows:
                def resolve(kind, name, row=row):
                    return row.get(name) if kind == "F" else parameters.get(name) if kind == "P" else None
                try:
                    if jexpr.evaluate(design["filterExpression"], resolve):
                        kept.append(row)
                except jexpr.JExprError:
                    pass  # a record the filter cannot evaluate is left out, like a false filter
            self.rows = kept
        for spec in reversed(design.get("sort", [])):
            present = [r for r in self.rows if r.get(spec["field"]) is not None]
            missing = [r for r in self.rows if r.get(spec["field"]) is None]
            try:
                present.sort(key=lambda r, f=spec["field"]: r[f], reverse=spec["order"] == "Descending")
            except TypeError:
                present.sort(key=lambda r, f=spec["field"]: str(r[f]), reverse=spec["order"] == "Descending")
            self.rows = present + missing
        self.state: dict[str, dict[str, Any]] = {}
        for var in self.variables:
            self.state[var["name"]] = {"sum": 0.0, "count": 0, "min": None, "max": None, "first": None}
        self.page_number = 0
        self.report_count = 0
        self.pages_drawn = 0
        self.content_end = 0.0
        self.today = datetime.now().date()
        self.final: dict[str, Any] = {}  # report-end variable values (Evaluation Time Report/Auto)
        self.depth = 0  # subreport nesting level
        self.early_exit = False  # the report printed only the No Data band or a blank page
        self.x_offset = 0.0  # a subreport's bands are shifted to the subreport element's x
        self.repeat_memo: dict[str, tuple[Any, int]] = {}  # element id -> (last printed value, page) for Print Repeated Values
        self.changed_groups: set[str] = set()  # groups that changed at the current record

    # ---- data helpers
    def _with_calculated(self, row: dict[str, Any]) -> dict[str, Any]:
        row = dict(row)
        for item in self.calculated:
            row[item["name"]] = eval_expression(item["expression"], lambda k, n: row.get(n) if k == "F" else None)
        return row

    def reset_variables(self, group_name: str | None) -> None:
        for var in self.variables:
            if group_name is None and var["resetType"] == "Report" or group_name and var["resetGroup"] == group_name:
                self.state[var["name"]] = {"sum": 0.0, "count": 0, "min": None, "max": None, "first": None}

    def accumulate(self, row: dict[str, Any]) -> None:
        for var in self.variables:
            state = self.state[var["name"]]
            raw = row.get(var["field"]) if var["field"] else None
            number = _to_number(raw)
            if var["calculation"] == "Count":
                counted = not var["field"] or raw is not None
            else:
                counted = number is not None
            state["count"] += 1 if counted else 0
            if number is not None:
                state["sum"] += number
                state["min"] = number if state["min"] is None else min(state["min"], number)
                state["max"] = number if state["max"] is None else max(state["max"], number)
            if state["first"] is None:
                state["first"] = raw

    def variable_value(self, name: str) -> Any:
        if name == "PAGE_NUMBER":
            return self.page_number
        if name == "PAGE_COUNT":
            return self.total_pages or self.page_number
        if name == "REPORT_COUNT":
            return self.report_count
        if name == "CURRENT_DATE":
            return self.today
        var = next((v for v in self.variables if v["name"] == name), None)
        if var is None:
            return None
        state = self.state[name]
        calc = var["calculation"]
        if calc == "Sum":
            return state["sum"]
        if calc == "Count":
            return state["count"]
        if calc == "Average":
            return state["sum"] / state["count"] if state["count"] else None
        return {"Min": state["min"], "Max": state["max"], "First": state["first"]}[calc]

    def resolve(self, kind: str, name: str, row: dict[str, Any] | None) -> Any:
        if kind == "F":
            return (row or {}).get(name)
        if kind == "P":
            return self.parameters.get(name)
        return self.variable_value(name)

    def resolver(self, element: dict[str, Any], row: dict[str, Any] | None):
        """Token resolver for one element. With Evaluation Time Report/Auto, $V{...} gives the report's final value
        (e.g. a percentage of the grand total, or "Page X of Y")."""
        late = element.get("evaluationTime") in ("Report", "Auto") and bool(self.final)

        def resolve(kind: str, name: str) -> Any:
            if late and kind == "V" and name in self.final:
                return self.final[name]
            return self.resolve(kind, name, row)
        return resolve

    def final_values(self) -> dict[str, Any]:
        names = [v["name"] for v in self.variables] + ["REPORT_COUNT", "PAGE_COUNT", "PAGE_NUMBER", "CURRENT_DATE"]
        return {name: self.variable_value(name) for name in names}

    def print_when(self, element: dict[str, Any], row: dict[str, Any] | None) -> bool:
        """classic "Print When Expression": the element is printed only when it is true."""
        expression = element.get("printWhenExpression")
        if not expression:
            return True
        try:
            return bool(jexpr.evaluate(expression, self.resolver(element, row)))
        except jexpr.JExprError:
            return True

    def printed(self, band: dict[str, Any] | None, row: dict[str, Any] | None) -> list[dict[str, Any]]:
        """The bands of a section that print for this record: those whose own Print When Expression is true."""
        out = []
        for part in band_parts(band):
            expression = part.get("printWhenExpression")
            if expression:
                try:
                    if not jexpr.evaluate(expression, lambda kind, name: self.resolve(kind, name, row)):
                        continue
                except jexpr.JExprError:               # e.g. $F{X}.split(",") of an empty field: there is nothing to print
                    continue
            out.append(part)
        return out

    def draw_section(self, canvas, band: dict[str, Any] | None, top: float, row: dict[str, Any] | None) -> float:
        """Draw a section's bands one below the other; the height they take."""
        used = 0.0
        for part in self.printed(band, row):
            self.draw_band(canvas, part, top + used, row)
            used += self.band_height(part, row)
        return used

    def shown(self, element: dict[str, Any], row: dict[str, Any] | None) -> bool:
        """Is the element printed for this record? Print When Expression, then the classic "Print Repeated Values"
        (off: a value equal to the one printed before is left out), unless it is the first whole band on a new
        page ("Print In First Whole Band") or its group just changed ("Print When Group Changes")."""
        if not self.print_when(element, row):
            return False
        if element.get("printRepeatedValues", True):
            return True
        memo = self.repeat_memo.get(element["id"])
        if memo is None or memo[0] != self.repeat_key(element, row):
            return True
        if element.get("printInFirstWholeBand") and memo[1] != self.page_number:
            return True
        return bool(element.get("printWhenGroupChanges")) and element["printWhenGroupChanges"] in self.changed_groups

    def repeat_key(self, element: dict[str, Any], row: dict[str, Any] | None) -> Any:
        if element["type"] in ("textField", "barcode"):
            return self.evaluate(element, row)
        return element.get("text", "") if element["type"] == "staticText" else "static"

    def printing(self, element: dict[str, Any], row: dict[str, Any] | None) -> bool:
        """shown(), and remember the printed value for "Print Repeated Values"."""
        if not self.shown(element, row):
            return False
        if not element.get("printRepeatedValues", True):
            self.repeat_memo[element["id"]] = (self.repeat_key(element, row), self.page_number)
        return True

    def pattern_for(self, element: dict[str, Any], resolve) -> str:
        """The Pattern, or what the Pattern Expression gives for this record."""
        pattern = element.get("pattern", "")
        if not pattern:
            # A field printed on its own uses the format chosen for it in Setup → Fields.
            only = FIELD_ONLY_RE.fullmatch(str(element.get("expression", "") or "").strip().lstrip("="))
            if only:
                pattern = (self.design.get("fieldFormats") or {}).get(only.group(1).strip(), {}).get("pattern", "")
        if element.get("patternExpression"):
            try:
                dynamic = jexpr.evaluate(element["patternExpression"], resolve)
            except jexpr.JExprError:
                dynamic = None
            if dynamic not in (None, ""):
                pattern = str(dynamic)[:60]
        return pattern

    def evaluate(self, element: dict[str, Any], row: dict[str, Any] | None) -> str:
        expression = element.get("expression", "")
        found = TOKEN_RE.fullmatch(expression.strip())
        resolve = self.resolver(element, row)
        pattern = self.pattern_for(element, resolve)
        if expression.lstrip().startswith("="):
            value: Any = eval_expression(expression.lstrip()[1:], resolve)
            text = format_value(value, pattern)
        elif found:
            # one field alone: its value is the text (with markup HTML a value that is HTML prints formatted, like classic reports)
            text = format_value(resolve(found.group(1), found.group(2)), pattern)
        elif element.get("markup", "none") in ("html", "styled"):
            # words with data between them: the values are printed as text (escaped)
            text = fill_template(expression, resolve, pattern, formatted=True)
        else:
            text = fill_template(expression, resolve, pattern, formatted=False)
        if text == "" and not element.get("blankWhenNull", True):
            return "null"
        return text

    # ---- drawing
    def family(self, element: dict[str, Any]) -> tuple[str, str, str, str]:
        """Regular/bold/italic/bold-italic PDF fonts for the element's font name (a configured TTF wins)."""
        name = element.get("fontName", "SansSerif")
        if name not in self.own_families:
            self.own_families[name] = own_fonts.pdf_family(name)
        if self.own_families[name]:
            return self.own_families[name]
        if self.fonts[0] == "ReportFont":
            return self.fonts
        return PDF_FAMILIES[FONT_FAMILY.get(element.get("fontName", "SansSerif"), "Helvetica")]

    def font(self, element: dict[str, Any]) -> str:
        regular, bold, italic, both = self.family(element)
        return both if element["bold"] and element["italic"] else bold if element["bold"] else italic if element["italic"] else regular

    def plain_font(self, element: dict[str, Any]) -> str:
        """For Latin words and numbers an own Urdu font does not have."""
        regular, bold, italic, both = self.fonts
        return both if element["bold"] and element["italic"] else bold if element["bold"] else italic if element["italic"] else regular

    def prepared(self, element: dict[str, Any], text: str) -> tuple[dict[str, Any], str]:
        """Right-to-left text ready for wrapping: letters joined, in a font that has them, as plain text (the lines are
        put in order one by one, which formatted paragraphs cannot do)."""
        text = str(text or "")
        if not rtl.has_rtl(text):
            return element, text
        if element.get("markup", "none") != "none":
            text = markup_to_text(text, element["markup"])
        from reportlab.pdfbase import pdfmetrics
        glyphs = getattr(getattr(pdfmetrics.getFont(self.font(element)), "face", None), "charToGlyph", None)
        if not glyphs or not any(ord(ch) in glyphs for ch in text if rtl.has_rtl(ch)):
            family = own_fonts.right_to_left_family()
            if family:
                element = {**element, "fontName": family}
                glyphs = getattr(pdfmetrics.getFont(self.font(element)).face, "charToGlyph", None)
        element = {**element, "markup": "none", "align": "right" if element["align"] == "justified" else element["align"]}
        if shaping.available(self.font(element)):
            above, height = shaping.line_metrics(self.font(element))
            return {**element, "_shaped": True, "_above": above, "_line": height}, text
        return element, rtl.shape(text, (lambda ch: ord(ch) in glyphs) if glyphs else (lambda _ch: False))

    def image_src(self, element: dict[str, Any], row: dict[str, Any] | None) -> str:
        """The picture of an image element as a data URL: its own file, or the one its expression reads from the data."""
        if not element.get("expression"):
            return element.get("src") or ""
        value = self.raw_value(element["expression"], row)
        if isinstance(value, str):
            found = IMAGE_RE.fullmatch("".join(value.split()))
            if found:
                return found.group(0)
            try:
                value = jexpr.Base64Decoder().decode(value) if value.strip() else b""
            except jexpr.JExprError:
                value = b""
        data = bytes(value) if isinstance(value, (bytes, bytearray)) else b""
        kind = "png" if data.startswith(b"\x89PNG\r\n") else "jpeg" if data.startswith(b"\xff\xd8\xff") else ""
        return f"data:image/{kind};base64,{base64.b64encode(data).decode('ascii')}" if kind and len(data) <= 6_000_000 else element.get("src") or ""

    def element_text(self, element: dict[str, Any], row: dict[str, Any] | None) -> str:
        return element.get("text", "") if element["type"] == "staticText" else self.evaluate(element, row)

    @staticmethod
    def leading(element: dict[str, Any], size: float) -> float:
        """Paragraph → Line Spacing (classic reports): Single, 1½, Double, Proportional (× size), Fixed / At Least (points)."""
        base, amount = size * element.get("_line", 1.2), element.get("lineSpacingSize", 1) or 1
        spacing = element.get("lineSpacing", "Single")
        if spacing == "1_1_2":
            return base * 1.5
        if spacing == "Double":
            return base * 2
        if spacing == "Proportional":
            return base * amount
        if spacing == "Fixed":
            return max(amount, 1)
        if spacing == "AtLeast":
            return max(base, amount)
        return base

    def plain_lines(self, element: dict[str, Any], text: str, size: float, width: float) -> list[tuple[str, float, bool, bool]]:
        """Wrapped lines as (text, indent, first line of a paragraph, last line of a paragraph):
        Left / Right Indent narrow the box, First Line Indent moves each paragraph's first line, tabs jump to
        the next Tab Stop."""
        from reportlab.lib.utils import simpleSplit
        name = self.font(element)
        left, right, first = element.get("leftIndent", 0), element.get("rightIndent", 0), element.get("firstLineIndent", 0)
        tab = element.get("tabStopWidth", 40) or 40
        space = max(_string_width(" ", name, size), 0.1)
        room = max(width - left - right, 1)
        lines: list[tuple[str, float, bool, bool]] = []
        for paragraph in str(text).split("\n"):
            if "\t" in paragraph:
                out = ""
                for index, part in enumerate(paragraph.split("\t")):
                    if index:
                        used = shaping.width(out, name, size, self.plain_font(element)) if element.get("_shaped") else _string_width(out, name, size)
                        next_stop = (used // tab + 1) * tab
                        out += " " * max(1, round((next_stop - used) / space))
                    out += part
                paragraph = out
            if element.get("_shaped"):
                parts = shaping.wrap(paragraph, name, size, room, self.plain_font(element), max(room - first, 1))
            else:
                head = simpleSplit(paragraph, name, size, max(room - first, 1)) or [""]
                rest = paragraph[len(head[0]):].lstrip(" ") if len(head) > 1 else ""
                tail = simpleSplit(rest, name, size, room) if rest else []
                parts = [head[0], *tail]
            for index, line in enumerate(parts):
                lines.append((line, left + (first if index == 0 else 0), index == 0, index == len(parts) - 1))
        return lines

    def paragraph_style(self, element: dict[str, Any], size: float):
        from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
        from reportlab.lib.styles import ParagraphStyle
        return ParagraphStyle(
            "element", fontName=self.family(element)[0], fontSize=size, leading=self.leading(element, size),
            textColor=self.hex(element.get("color") or "#000000"),
            alignment={"left": TA_LEFT, "center": TA_CENTER, "right": TA_RIGHT, "justified": TA_JUSTIFY}[element["align"]],
            leftIndent=element.get("leftIndent", 0), rightIndent=element.get("rightIndent", 0),
            firstLineIndent=element.get("firstLineIndent", 0),
            spaceBefore=element.get("spacingBefore", 0), spaceAfter=element.get("spacingAfter", 0),
        )

    def block_height(self, element: dict[str, Any], text: str, size: float, width: float) -> float:
        """Height of the text block (without the padding) at this font size."""
        element, text = self.prepared(element, text)
        if element.get("markup", "none") != "none" or element["align"] == "justified":
            from reportlab.platypus import Paragraph
            style = self.paragraph_style(element, size)
            try:
                _w, block = Paragraph(markup_to_paragraph(text, element.get("markup", "none"), size), style).wrap(width, 1_000_000)
            except Exception:  # noqa: BLE001 - malformed markup: measure the plain text
                block = 0.0
            return block + style.spaceBefore + style.spaceAfter
        lines = self.plain_lines(element, text, size, width)
        paragraphs = sum(1 for line in lines if line[2])
        extra = paragraphs * (element.get("spacingBefore", 0) + element.get("spacingAfter", 0))
        return len(lines) * self.leading(element, size) + extra

    def text_height(self, element: dict[str, Any], text: str) -> float:
        """Height the text needs inside the element's width (same wrapping as draw_text / draw_paragraph)."""
        if element.get("rotation", "None") in ("Left", "Right"):
            return element["height"]  # turned text runs along the height: the box does not grow
        pad = element.get("padding", 2)
        return self.block_height(element, text, element["fontSize"], max(element["width"] - 2 * pad, 1)) + 2 * pad

    def band_layout(self, band: dict[str, Any], row: dict[str, Any] | None) -> tuple[float, list[tuple[float, float]]]:
        """(band height, [(y, height) per element]) after "Stretch With Overflow".

        Like Classic reports: a stretching text grows to fit its value; elements on the same line grow with it
        (stretchType RelativeToTallestObject), elements below it move down (positionType Float) and the band grows.
        """
        elements = band["elements"]
        boxes = [(e["y"], e["height"]) for e in elements]
        growth: list[tuple[float, float, float]] = []  # (top, original bottom, extra height)
        blanks = [e for e in elements if e.get("removeLineWhenBlank") and e["type"] not in NOT_DRAWN]
        hidden = {id(e) for e in blanks if not self.shown(e, row)}
        for index, element in enumerate(elements):
            if not element.get("stretch") or id(element) in hidden:
                continue
            needed = self.text_height(element, self.element_text(element, row))
            if needed > element["height"] + 0.5:
                boxes[index] = (element["y"], needed)
                growth.append((element["y"], element["y"] + element["height"], needed - element["height"]))
        # "Remove Line When Blank": a hidden element's line closes up when nothing else printed is on it
        removed: list[tuple[float, float]] = []
        for element in blanks:
            if id(element) not in hidden or element["height"] <= 0:
                continue
            top, bottom = element["y"], element["y"] + element["height"]
            if not any(other is not element and id(other) not in hidden and other["type"] not in NOT_DRAWN
                       and other["y"] < bottom and other["y"] + max(other["height"], 0.01) > top for other in elements):
                removed.append((top, bottom))
        removed.sort()
        merged: list[list[float]] = []
        for top, bottom in removed:
            if merged and top <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], bottom)
            else:
                merged.append([top, bottom])

        def closed_above(y: float) -> float:
            return sum(max(0.0, min(bottom, y) - top) for top, bottom in merged)

        special = any(e.get("positionType") or e.get("stretchType") for e in elements)
        if not growth and not merged and not special:
            return band["height"], boxes
        result = []
        later: list[int] = []  # depend on the band's final height
        for index, ((y, h), element) in enumerate(zip(boxes, elements)):
            position, stretch = element.get("positionType", ""), element.get("stretchType", "")
            if stretch == "RelativeToTallestObject":
                for top, bottom, g in growth:
                    if top < element["y"] + element["height"] and bottom > element["y"]:
                        h = max(h, bottom + g - element["y"])
            elif not stretch and not element.get("stretch"):  # automatic: grow with a text on the same line
                extra_same_line = max((g for top, _b, g in growth if abs(top - element["y"]) <= 1), default=0.0)
                if extra_same_line and element["type"] in ("staticText", "textField", "rectangle", "line"):
                    if element["type"] != "line" or element["height"] > 1:  # a horizontal line keeps its height
                        h = element["height"] + extra_same_line
            if position == "FixRelativeToTop":
                shift = 0.0
            else:  # Float, or automatic: below a growing element it moves down
                shift = max((g for _top, bottom, g in growth if element["y"] >= bottom - 0.5), default=0.0)
            result.append((y + shift - closed_above(element["y"]), h))
            if position == "FixRelativeToBottom" or stretch in ("RelativeToBandHeight", "ContainerHeight", "ContainerBottom"):
                later.append(index)
        original_bottom = max((e["y"] + e["height"] for e in elements), default=0.0)
        trailing = max(0.0, band["height"] - original_bottom)
        closed = closed_above(float("inf"))
        shown_boxes = [box for box, element in zip(result, elements) if id(element) not in hidden]
        height = max(band["height"] - closed, max((y + h for y, h in shown_boxes), default=0.0) + trailing)
        grown = height - band["height"]
        for index in later:
            element, (y, h) = elements[index], result[index]
            if element.get("positionType") == "FixRelativeToBottom":
                y = element["y"] + grown           # keeps its distance from the band's bottom
            if element.get("stretchType") in ("RelativeToBandHeight", "ContainerHeight"):
                h = element["height"] + max(grown, 0.0)
            elif element.get("stretchType") == "ContainerBottom":
                h = max(element["height"], height - y)
            result[index] = (y, h)
        return height, result

    def band_height(self, band: dict[str, Any], row: dict[str, Any] | None) -> float:
        changes = any(e.get("stretch") or e.get("removeLineWhenBlank") or e.get("positionType") or e.get("stretchType") for e in band["elements"])
        return self.band_layout(band, row)[0] if changes else band["height"]

    def draw_band(self, canvas, band: dict[str, Any], top: float, row: dict[str, Any] | None, scope_rows=None, engine=None) -> None:
        eng = engine or self  # a subreport's bands are evaluated by the subreport's own engine
        left = eng.page["margins"]["left"] + eng.x_offset
        _height, boxes = eng.band_layout(band, row)
        for element, (y, h) in zip(band["elements"], boxes):
            if element["type"] in NOT_DRAWN or not eng.printing(element, row):
                continue
            eng.draw_element(canvas, element, left + element["x"], top + y, row, scope_rows, h)

    # ---- dataset components (Table, Crosstab, List, Subreport): they expand into many printed rows
    def raw_value(self, expression: str, row: dict[str, Any] | None) -> Any:
        """The value of a column expression (a single token keeps its type, so numbers can be totalled)."""
        resolve = lambda kind, name: self.resolve(kind, name, row)  # noqa: E731
        found = TOKEN_RE.fullmatch(expression.strip())
        if found:
            return resolve(found.group(1), found.group(2))
        if expression.lstrip().startswith("="):
            return eval_expression(expression.lstrip()[1:], resolve)
        return TOKEN_RE.sub(lambda m: format_value(resolve(m.group(1), m.group(2)), ""), expression)

    def dataset_rows(self, element: dict[str, Any], row: dict[str, Any] | None, level: int | None) -> list[dict[str, Any]]:
        """Records of a component: its own dataset's records, all report rows, or (scope "group") only the rows of the
        current group; then the filter expression and the sort order."""
        rows = self.rows
        if element.get("datasetName"):
            rows = self.subdataset_rows(element, row)
        elif element.get("scope") == "group" and level is not None and row is not None and self.groups:
            keys = [g["field"] for g in self.groups[:level + 1]]
            rows = [r for r in rows if all(r.get(k) == row.get(k) for k in keys)]
        expression = element.get("filterExpression")
        if expression:
            kept = []
            for item in rows:
                try:
                    if jexpr.evaluate(expression, lambda kind, name, item=item: self.resolve(kind, name, item)):
                        kept.append(item)
                except jexpr.JExprError:
                    pass
            rows = kept
        field = element.get("sortField")
        if field:
            present = [r for r in rows if r.get(field) is not None]
            missing = [r for r in rows if r.get(field) is None]
            present.sort(key=lambda r: _sort_key(r.get(field)), reverse=element.get("sortOrder") == "Descending")
            rows = present + missing
        return rows

    def subdataset_rows(self, element: dict[str, Any], row: dict[str, Any] | None) -> list[dict[str, Any]]:
        """Run the component's sub-dataset (classic datasetRun). Parameters: the mapped expressions; a dataset
        parameter that is not mapped takes the report parameter of the same name, when there is one."""
        dataset = next((d for d in self.design.get("datasets", []) if d["name"] == element["datasetName"]), None)
        if dataset is None:
            raise DatasetError(f"the dataset {element['datasetName']} does not exist")
        loader = DATASET_LOADER.get()
        if loader is None:                         # no data adapter (a preview without data): no rows, never made-up ones
            return []
        values: dict[str, Any] = {}
        mapped = {item["name"]: item["expression"] for item in element.get("datasetParameters", [])}
        for spec in dataset["parameters"]:
            if mapped.get(spec["name"]):
                value = self.raw_value(mapped[spec["name"]], row)
            else:
                value = self.parameters.get(spec["name"])
            if isinstance(value, (date, datetime)):
                value = value.isoformat()
            if value is not None and value != "":
                values[spec["name"]] = value
        try:
            found = loader(dataset, values)
        except DatasetError:
            raise
        except Exception as exc:  # noqa: BLE001 - shown in the report instead of failing the whole report
            raise DatasetError(str(exc)) from None
        return [{field: item.get(field) for field in dataset["fields"]} for item in found]

    def expand(self, element, band, row, level):
        """Segments to print for a component: (kind, band, row, engine, level); kind "header" repeats on new pages."""
        kind = element["type"]
        if kind in DATASET_COMPONENTS and element.get("datasetName"):
            try:
                segments = list(self._table_segments(element, row, level) if kind == "table"
                                else self._crosstab_segments(element, row, level))
            except DatasetError as exc:
                text = f"Dataset {element['datasetName']}: {exc}"
                segments = [("row", {"height": 14, "elements": [
                    _cell("staticText", element["x"], 0, element["width"], 14, element, text=text, italic=True,
                          color="#b91c1c")]}, None, self, None)]
            yield from segments
        elif kind == "table":
            yield from self._table_segments(element, row, level)
        elif kind == "crosstab":
            yield from self._crosstab_segments(element, row, level)
        elif kind == "list":
            yield from self._list_segments(element, band, row, level)
        elif kind == "subreport":
            yield from self._subreport_segments(element, row)

    def _table_segments(self, table, row, level):
        data = self.dataset_rows(table, row, level)
        columns = table.get("columns") or []
        if not columns:
            return
        lefts, x = [], table["x"]
        for col in columns:
            lefts.append(x)
            x += col["width"]
        grid = {"borderWidth": table["gridWidth"], "borderColor": table["gridColor"]} if table["gridWidth"] else {}
        if table["headerHeight"] and any(col["header"] for col in columns):
            yield ("header", {"height": table["headerHeight"], "elements": [
                _cell("staticText", lefts[i], 0, col["width"], table["headerHeight"], table, text=col["header"], bold=True,
                      align=col["align"], backColor=table.get("headerBackColor"), color=table.get("headerColor") or "#000000",
                      stretch=True, **grid)
                for i, col in enumerate(columns)]}, None, self, None)
        for index, item in enumerate(data):
            zebra = table.get("zebraColor") if index % 2 else None
            yield ("row", {"height": table["rowHeight"], "elements": [
                _cell("textField", lefts[i], 0, col["width"], table["rowHeight"], table, expression=col["expression"],
                      pattern=col["pattern"], align=col["align"], stretch=True, backColor=zebra, **grid)
                for i, col in enumerate(columns)]}, item, self, None)
        if table.get("footerHeight") and any(col["footer"] != "none" for col in columns):
            cells = []
            for i, col in enumerate(columns):
                value, text = None, ""
                if col["footer"] == "text":
                    text = col["footerText"]
                elif col["footer"] != "none":
                    raw = [self.raw_value(col["expression"], item) for item in data]
                    value = _aggregate(col["footer"], raw)
                    text = format_value(value, col["pattern"] if col["footer"] != "Count" else "")
                cells.append(_cell("staticText", lefts[i], 0, col["width"], table["footerHeight"], table, text=text, bold=True,
                                   align=col["align"], backColor=table.get("headerBackColor"), stretch=True,
                                   _value=value, _pattern=col["pattern"] if col["footer"] != "Count" else "", **grid))
            yield ("footer", {"height": table["footerHeight"], "elements": cells}, None, self, None)

    def _crosstab_segments(self, cross, row, level):
        data = self.dataset_rows(cross, row, level)
        calc, measure = cross["calculation"], cross["measureField"]
        cells: dict[tuple[Any, Any], list[Any]] = {}
        row_values: dict[Any, None] = {}
        col_values: dict[Any, None] = {}
        for item in data:
            r_key, c_key = _hashable(item.get(cross["rowField"])), _hashable(item.get(cross["columnField"]))
            row_values.setdefault(r_key)
            col_values.setdefault(c_key)
            cells.setdefault((r_key, c_key), []).append(1 if calc == "Count" else item.get(measure))
        rows_sorted = sorted(row_values, key=_sort_key)
        cols_sorted = sorted(col_values, key=_sort_key)
        total = object()
        columns = cols_sorted + ([total] if cross["showRowTotals"] and cols_sorted else [])
        grid = {"borderWidth": cross["gridWidth"], "borderColor": cross["gridColor"]} if cross["gridWidth"] else {}
        rh_w, cell_w, rh = cross["rowHeaderWidth"], cross["cellWidth"], cross["rowHeight"]
        per_block = max(1, int((cross["width"] - rh_w) // cell_w))
        label = lambda v: format_value(v, "") if v not in (None, "") else "(empty)"  # noqa: E731
        pattern = cross["pattern"] if calc != "Count" else ""

        def value_of(r_keys, c_keys):
            values = [v for r in r_keys for c in c_keys for v in cells.get((r, c), [])]
            return _aggregate(calc, values) if values else None

        def number_cell(x, height, value, back=None, bold=False):
            return _cell("staticText", x, 0, cell_w, height, cross, text=format_value(value, pattern), align="right",
                         backColor=back, bold=bold, _value=value, _pattern=pattern, **grid)

        if not columns:
            return
        for start in range(0, len(columns), per_block):
            block = columns[start:start + per_block]
            if start:
                yield ("row", {"height": 8, "elements": []}, None, self, None)  # gap before the next block of columns
            head_h = cross["headerHeight"] or rh
            header = [_cell("staticText", cross["x"], 0, rh_w, head_h, cross, text=cross["cornerText"] or cross["rowField"],
                            bold=True, backColor=cross.get("headerBackColor"), color=cross.get("headerColor") or "#000000", **grid)]
            for i, col in enumerate(block):
                header.append(_cell("staticText", cross["x"] + rh_w + i * cell_w, 0, cell_w, head_h, cross,
                                    text="Total" if col is total else label(col), bold=True, align="center", stretch=True,
                                    backColor=cross.get("totalBackColor") if col is total else cross.get("headerBackColor"),
                                    color=cross.get("headerColor") or "#000000", **grid))
            yield ("header", {"height": head_h, "elements": header}, None, self, None)
            for r_key in rows_sorted:
                elements = [_cell("staticText", cross["x"], 0, rh_w, rh, cross, text=label(r_key), bold=True, stretch=True,
                                  backColor=cross.get("headerBackColor"), **grid)]
                for i, col in enumerate(block):
                    keys = cols_sorted if col is total else [col]
                    elements.append(number_cell(cross["x"] + rh_w + i * cell_w, rh, value_of([r_key], keys),
                                                cross.get("totalBackColor") if col is total else None, col is total))
                yield ("row", {"height": rh, "elements": elements}, None, self, None)
            if cross["showColumnTotals"] and rows_sorted:
                elements = [_cell("staticText", cross["x"], 0, rh_w, rh, cross, text="Total", bold=True,
                                  backColor=cross.get("totalBackColor"), **grid)]
                for i, col in enumerate(block):
                    keys = cols_sorted if col is total else [col]
                    elements.append(number_cell(cross["x"] + rh_w + i * cell_w, rh, value_of(rows_sorted, keys),
                                                cross.get("totalBackColor"), True))
                yield ("row", {"height": rh, "elements": elements}, None, self, None)

    def _list_segments(self, lst, band, row, level):
        """classic List: the elements drawn inside the List box are printed once per record."""
        inside = _contained(lst, band)
        template = [{**e, "y": e["y"] - lst["y"]} for e in inside]
        if lst["backColor"] or lst["borderWidth"] or lst.get("borders"):
            template.insert(0, {**lst, "type": "rectangle", "y": 0, "printWhenExpression": ""})
        cell = {"height": lst["height"], "elements": template}
        for item in self.dataset_rows(lst, row, level):
            yield ("row", cell, item, self, None)

    def _subreport_segments(self, sub, row):
        def message(text):
            return ("row", {"height": max(sub["height"], 14), "elements": [
                _cell("staticText", sub["x"], 0, sub["width"], max(sub["height"], 14), sub, text=text, italic=True,
                      color="#64748b")]}, None, self, None)
        loader = SUBREPORT_LOADER.get()
        if not sub.get("reportId"):
            yield message("Subreport: choose a report in its properties")
            return
        if self.depth >= MAX_SUBREPORT_DEPTH:
            yield message(f"Subreport {sub['reportId']}: subreports can be nested {MAX_SUBREPORT_DEPTH} levels deep")
            return
        if loader is None:
            yield message(f"Subreport {sub['reportId']} — filled from its own query when the report runs")
            return
        params: dict[str, Any] = {}
        for item in sub.get("parameters", []):
            value = self.raw_value(item["expression"], row) if item["expression"] else None
            if isinstance(value, (date, datetime)):
                value = value.isoformat()
            if value is not None and value != "":
                params[item["name"]] = value
        try:
            loaded = loader(sub["reportId"], params)
        except Exception as exc:  # noqa: BLE001 - shown in the report instead of failing the whole report
            yield message(f"Subreport {sub['reportId']}: {exc}")
            return
        child = _Render({**loaded["design"], "page": self.page}, loaded.get("title", ""), loaded["columns"], loaded["rows"],
                        loaded.get("parameters", params), self.total_pages)
        child.depth = self.depth + 1
        child.x_offset = self.x_offset + sub["x"]
        child.page_number = self.page_number
        bands = child.bands
        if not child.rows:
            for part in child.printed(bands.get("noData"), None):
                yield ("row", part, None, child, None)
            return
        if sub.get("showTitle", True):
            for part in child.printed(bands["title"], None):
                yield ("row", part, None, child, None)
        for part in child.printed(bands["columnHeader"], None):
            if part["height"] or part["elements"]:
                yield ("header", part, None, child, None)
        for band_item, band_row, band_level in child.sequence():
            yield ("row", band_item, band_row, child, band_level)
        for key in ("columnFooter", "summary"):
            for part in child.printed(bands[key], None):
                if part["height"] or part["elements"]:
                    yield ("footer", part, None, child, None)

    def sequence(self):
        """The group headers, Detail rows and group footers in print order (variables are updated as it goes)."""
        previous: list[Any] | None = None
        previous_row: dict[str, Any] | None = None
        rows = self.rows
        if self.groups:
            rows = sorted(rows, key=lambda r: tuple("" if r.get(g["field"]) is None else str(r.get(g["field"])) for g in self.groups))
        detail_level = len(self.groups) - 1 if self.groups else None
        for row in rows:
            current = [row.get(g["field"]) for g in self.groups]
            changed_from = len(self.groups)
            if previous is None:
                changed_from = 0
            else:
                for level, (old, new) in enumerate(zip(previous, current)):
                    if old != new:
                        changed_from = level
                        break
            self.changed_groups = {g["name"] for g in self.groups[changed_from:]}
            if previous is not None:
                for level in range(len(self.groups) - 1, changed_from - 1, -1):
                    name = self.groups[level]["name"]
                    for part in self.printed(self.bands["groupFooters"][name], previous_row):
                        yield part, previous_row, level
                    self.reset_variables(name)
            for level in range(changed_from, len(self.groups)):
                for part in self.printed(self.bands["groupHeaders"][self.groups[level]["name"]], row):
                    yield part, row, level
            self.report_count += 1
            self.accumulate(row)
            for part in self.printed(self.bands["detail"], row):
                yield part, row, detail_level
            previous, previous_row = current, row
        if previous is not None:
            for level in range(len(self.groups) - 1, -1, -1):
                for part in self.printed(self.bands["groupFooters"][self.groups[level]["name"]], previous_row):
                    yield part, previous_row, level

    def stroke(self, canvas, element, width=None) -> None:
        canvas.setStrokeColor(self.hex(element.get("borderColor") or element.get("color") or "#000000"))
        canvas.setLineWidth(width if width is not None else (element.get("borderWidth") or 1))
        dash = LINE_STYLES.get(element.get("lineStyle", "solid"))
        if dash:
            canvas.setDash(*dash)

    def text_of(self, expression: str, element: dict[str, Any], row: dict[str, Any] | None) -> str:
        """An expression or a text with $F{}/$P{}/$V{} in it, as printed (no pattern)."""
        return self.evaluate({"expression": expression, "markup": "none", "evaluationTime": element.get("evaluationTime", "Now")}, row)

    def link_url(self, element: dict[str, Any], row: dict[str, Any] | None) -> str:
        """The address an element's hyperlink opens for this record; "" when it has none or the value is not safe."""
        link = element.get("hyperlink")
        if not link:
            return ""
        try:
            if link["type"] == "report":
                values = [(item["name"], self.text_of(item["expression"], element, row)) for item in link["parameters"]]
                if link.get("folder"):
                    values.append(("Folder", link["folder"]))
                if link["format"] == "pdf":
                    values.append(("View", "inline"))   # opens in the browser instead of downloading
                return f"{link_base()}/generate/{link['report']}.{link['format']}?{urlencode(values)}"
            text = self.text_of(link["target"], element, row).strip()
        except Exception:  # noqa: BLE001 - a link that cannot be worked out for one record is left out, not an error
            return ""
        if link["type"] == "email":
            address = text[7:] if text.lower().startswith("mailto:") else text
            address, _, query = address.partition("?")
            return f"mailto:{address}{'?' + query if query else ''}" if EMAIL_RE.fullmatch(address) else ""
        if text.lower().startswith("www."):
            text = "https://" + text
        return text if WEB_LINK_RE.fullmatch(text) else ""   # only web addresses: no javascript:, file: or data: links

    def draw_element(self, canvas, element, x, y_top, row, scope_rows, height=None) -> None:
        height_page = self.page["height"]
        w, h = element["width"], element["height"] if height is None else height
        y = height_page - y_top - h  # bottom-left origin
        kind = element["type"]
        back = None if element.get("transparent") else element["backColor"]  # Appearance → Transparent
        if kind in ("rectangle", "frame", "ellipse") or (kind in ("staticText", "textField", "barcode") and (back or element["borderWidth"])):
            canvas.saveState()
            if back:
                canvas.setFillColor(self.hex(back))
            if element["borderWidth"]:
                self.stroke(canvas, element)
            shape = canvas.ellipse if kind == "ellipse" else None
            if shape:
                canvas.ellipse(x, y, x + w, y + h, stroke=1 if element["borderWidth"] else 0, fill=1 if back else 0)
            else:
                canvas.rect(x, y, w, h, stroke=1 if element["borderWidth"] else 0, fill=1 if back else 0)
            canvas.restoreState()
        if element.get("borders"):  # a separate border per side (classic Borders tab)
            canvas.saveState()
            sides = element["borders"]
            for side, (x1, y1, x2, y2) in {"top": (x, y + h, x + w, y + h), "bottom": (x, y, x + w, y),
                                           "left": (x, y, x, y + h), "right": (x + w, y, x + w, y + h)}.items():
                if sides.get(side):
                    self.stroke(canvas, element, sides[side])
                    canvas.line(x1, y1, x2, y2)
            canvas.restoreState()
        if kind in ("staticText", "textField"):
            text = element.get("text", "") if kind == "staticText" else self.evaluate(element, row)
            self.draw_text(canvas, element, text, x, y, w, h)
        elif kind == "barcode":
            self.draw_barcode(canvas, element, self.evaluate(element, row), x, y, w, h)
        elif kind == "line":
            canvas.saveState()
            self.stroke(canvas, element)
            canvas.line(x, y + h, x + w, y)
            canvas.restoreState()
        elif kind == "image" and (src := self.image_src(element, row)):
            from reportlab.lib.utils import ImageReader
            data = base64.b64decode(IMAGE_RE.fullmatch(src).group(2))
            try:
                canvas.drawImage(ImageReader(io.BytesIO(data)), x, y, w, h, preserveAspectRatio=True, anchor="c", mask="auto")
            except Exception:  # noqa: BLE001 - a damaged picture in the data must not stop the report
                if not element.get("expression"):
                    raise
        elif kind == "chart":
            self.draw_chart(canvas, element, x, y, w, h)
        if element.get("hyperlink") and (url := self.link_url(element, row)):
            canvas.linkURL(url, (x, y, x + w, y + h), relative=0, thickness=0)   # a clickable area in the PDF

    def draw_barcode(self, canvas, element, value: str, x, y, w, h) -> None:
        """QR code or a 1-D barcode (Code 128, Code 39, EAN-13) of the evaluated value, scaled into the box."""
        value = str(value or "").strip()
        if not value:
            return
        from reportlab.graphics import renderPDF
        from reportlab.graphics.shapes import Drawing
        kind = element.get("barcodeType", "qr")
        try:
            if kind == "qr":
                from reportlab.graphics.barcode.qr import QrCodeWidget
                widget = QrCodeWidget(value)
                bx1, by1, bx2, by2 = widget.getBounds()
                side = min(w, h)
                drawing = Drawing(side, side, transform=[side / (bx2 - bx1), 0, 0, side / (by2 - by1), 0, 0])
                drawing.add(widget)
                renderPDF.draw(drawing, canvas, x + (w - side) / 2, y + (h - side) / 2)
                return
            from reportlab.graphics.barcode import createBarcodeDrawing
            name = {"code128": "Code128", "code39": "Standard39", "ean13": "EAN13"}[kind]
            text_room = element["fontSize"] + 2 if element.get("showText", True) else 0
            drawing = createBarcodeDrawing(name, value=value, humanReadable=False, barHeight=max(h - text_room, 4))
            scale = min(w / max(drawing.width, 1), 1.0) if drawing.width > w else 1.0
            drawing.scale(scale, 1)
            renderPDF.draw(drawing, canvas, x + (w - drawing.width * scale) / 2, y + text_room)
            if text_room:
                canvas.saveState()
                canvas.setFont(self.font(element), element["fontSize"])
                canvas.setFillColor(self.hex(element["color"]))
                canvas.drawCentredString(x + w / 2, y + 1, value)
                canvas.restoreState()
        except Exception:  # noqa: BLE001 - e.g. an EAN-13 value that is not 12/13 digits: show the text instead
            self.draw_text(canvas, {**element, "markup": "none", "align": "center"}, value, x, y, w, h)

    def draw_paragraph(self, canvas, element, text, x, y, w, h) -> None:
        """Markup (HTML / styled) or justified text: laid out with a ReportLab Paragraph inside the element box."""
        from reportlab.platypus import Paragraph
        size, pad = element["fontSize"], element.get("padding", 2)
        body = markup_to_paragraph(text, element.get("markup", "none"), size)
        for flag, tag in (("underline", "u"), ("italic", "i"), ("bold", "b")):
            if element.get(flag):
                body = f"<{tag}>{body}</{tag}>"
        style = self.paragraph_style(element, size)
        try:
            paragraph = Paragraph(body, style)
            _width, block = paragraph.wrap(max(w - 2 * pad, 1), 1_000_000)
            if paragraph.minWidth() > w - 2 * pad >= 1:       # a word that only the right padding breaks ("1." in a narrow box)
                _width, block = paragraph.wrap(max(w - pad, 1), 1_000_000)
        except Exception:  # noqa: BLE001 - malformed markup: fall back to the plain text
            paragraph = Paragraph(markup_to_paragraph(markup_to_text(text, element.get("markup", "none")), "none"), style)
            _width, block = paragraph.wrap(max(w - 2 * pad, 1), 1_000_000)
        side, pad = pad, min(pad, max((h - block) / 2, 0))
        block += style.spaceBefore + style.spaceAfter
        if element.get("vAlign") == "middle":
            bottom = y + (h - block) / 2
        elif element.get("vAlign") == "bottom":
            bottom = y + pad
        else:
            bottom = y + h - pad - block
        canvas.saveState()
        path = canvas.beginPath()
        path.rect(x, y, w, h)
        canvas.clipPath(path, stroke=0, fill=0)
        paragraph.drawOn(canvas, x + side, bottom + style.spaceAfter)
        canvas.restoreState()

    def draw_text(self, canvas, element, text, x, y, w, h) -> None:
        rotation = element.get("rotation", "None")
        if rotation in ("Left", "Right", "UpsideDown"):
            # Text Field → Rotation: turn the canvas and draw the text in the turned box
            canvas.saveState()
            if rotation == "Left":        # reads from bottom to top
                canvas.translate(x + w, y)
                canvas.rotate(90)
                box_w, box_h = h, w
            elif rotation == "Right":     # reads from top to bottom
                canvas.translate(x, y + h)
                canvas.rotate(-90)
                box_w, box_h = h, w
            else:
                canvas.translate(x + w, y + h)
                canvas.rotate(180)
                box_w, box_h = w, h
            self.draw_text(canvas, {**element, "rotation": "None", "width": box_w, "height": box_h}, text, 0, 0, box_w, box_h)
            canvas.restoreState()
            return
        element, text = self.prepared(element, text)
        if element.get("textAdjust") == "ScaleFont":
            # Text Adjust → Scale Font: a smaller font until the whole text fits in the box
            pad = element.get("padding", 2)
            size = element["fontSize"]
            while size > 4 and self.block_height(element, text, size, max(w - 2 * pad, 1)) > h - 2 * pad + 0.5:
                size = max(4, size - 0.5)
            element = {**element, "fontSize": size}
        if element.get("markup", "none") != "none" or element["align"] == "justified":
            self.draw_paragraph(canvas, element, text, x, y, w, h)
            return
        size, name, pad = element["fontSize"], self.font(element), element.get("padding", 2)
        lines = self.plain_lines(element, text, size, max(w - 2 * pad, 1))
        leading = self.leading(element, size)
        before, after = element.get("spacingBefore", 0), element.get("spacingAfter", 0)
        right_indent = element.get("rightIndent", 0)
        canvas.saveState()
        block = self.block_height(element, text, size, max(w - 2 * pad, 1))
        # one tall (Nastaliq) line in a box made for another font: centred and not cut off
        # a box just too low for its text (made for another font): the padding above, then a little line height, gives way
        vertical = min(pad, max((h - block) / 2, 0))
        if block > h and len(lines) > 1 and element.get("_line", 1.2) <= 1.2 and element.get("lineSpacing", "Single") == "Single":
            leading = max(size * 1.1, leading - (block - h) / len(lines))
            block = block - len(lines) * (size * element.get("_line", 1.2) - leading)
        over = max(block - h, 0) if len(lines) == 1 and element.get("_line", 1.2) > 1.2 else 0
        path = canvas.beginPath()
        path.rect(x, y - over / 2, w, h + over)
        canvas.clipPath(path, stroke=0, fill=0)
        canvas.setFillColor(self.hex(element["color"]))
        canvas.setFont(name, size)
        if element.get("vAlign") == "middle" or over:
            top_edge = y + (h + block) / 2
        elif element.get("vAlign") == "bottom":
            top_edge = y + block + vertical
        else:
            top_edge = y + h - vertical
        # the first baseline sits one font size below the top (Single spacing: as before); bigger spacing adds room above
        single = size * element.get("_line", 1.2)
        cursor = top_edge - size * element.get("_above", 1) - (leading - single if leading > single else 0)
        for line, indent, first, last in lines:
            if first:
                cursor -= before
            baseline = cursor
            cursor -= leading
            if last:
                cursor -= after
            if baseline < y - size or baseline > y + h + size:
                continue
            if element.get("_shaped"):
                pieces = shaping.parts(line, name, size, self.plain_font(element))
            else:
                line = rtl.visual(line)
                pieces = [(name, line, canvas.stringWidth(line, name, size))]
            line_width = sum(piece[2] for piece in pieces)
            if element["align"] == "right":
                start = x + w - pad - right_indent - line_width
            elif element["align"] == "center":
                start = x + indent + (w - indent - right_indent - line_width) / 2
            else:
                start = x + pad + indent
            at = start
            for piece_font, piece, piece_width in pieces:
                if element.get("_shaped"):
                    canvas.setFont(piece_font, size)
                shaping.draw(canvas, at, baseline, piece, size)
                at += piece_width
            if element.get("underline") and line:
                canvas.setStrokeColor(self.hex(element["color"]))
                canvas.setLineWidth(max(0.5, size / 18))
                canvas.line(start, baseline - size * 0.12, start + line_width, baseline - size * 0.12)
        canvas.restoreState()

    def chart_data(self, element) -> tuple[list[str], list[float]]:
        buckets: dict[str, list[float]] = {}
        rows = self.rows
        if element.get("datasetName"):
            try:
                rows = self.subdataset_rows(element, None)
            except DatasetError:
                rows = []                    # an empty chart; the run log has the query error
        for row in rows:
            label = format_value(row.get(element["categoryField"]), "") or "-"
            number = 1.0 if element["aggregate"] == "Count" else _to_number(row.get(element["valueField"]))
            if number is not None:
                buckets.setdefault(label, []).append(number)
        labels = list(buckets)[:12]
        if element["aggregate"] == "Average":
            values = [sum(buckets[k]) / len(buckets[k]) for k in labels]
        else:
            values = [sum(buckets[k]) for k in labels]
        return labels, values

    def draw_chart(self, canvas, element, x, y, w, h) -> None:
        from reportlab.graphics import renderPDF
        from reportlab.graphics.charts.barcharts import VerticalBarChart
        from reportlab.graphics.charts.linecharts import HorizontalLineChart
        from reportlab.graphics.charts.piecharts import Pie
        from reportlab.graphics.shapes import Drawing, String
        labels, values = self.chart_data(element)
        drawing = Drawing(w, h)
        title_h = 16 if element.get("title") else 0
        if element.get("title"):
            drawing.add(String(w / 2, h - 12, element["title"], textAnchor="middle", fontName=self.fonts[1], fontSize=9))
        if not values:
            drawing.add(String(w / 2, h / 2, "No data", textAnchor="middle", fontName=self.fonts[0], fontSize=9))
        elif element["chartType"] == "spider" and len(values) >= 3:
            from reportlab.graphics.charts.spider import SpiderChart
            spider = SpiderChart()
            side = min(w, h - title_h) - 30
            spider.x, spider.y, spider.width, spider.height = (w - side) / 2, 12, side, side
            spider.data, spider.labels = [values], labels
            spider.strands[0].strokeColor = self.hex(element["color"] if element["color"] != "#000000" else "#2563eb")
            spider.strands[0].fillColor = None
            spider.strands[0].strokeWidth = 1.5
            spider.strandLabels.fontSize = 6
            spider.spokeLabels.fontName, spider.spokeLabels.fontSize = self.fonts[0], 7
            drawing.add(spider)
        elif element["chartType"] == "pie":
            pie = Pie()
            side = min(w, h - title_h) - 20
            pie.x, pie.y, pie.width, pie.height = (w - side) / 2, 8, side, side
            pie.data, pie.labels = values, labels
            pie.slices.fontName, pie.slices.fontSize = self.fonts[0], 7
            palette = ["#2563eb", "#16a34a", "#f59e0b", "#dc2626", "#7c3aed", "#0891b2", "#db2777", "#65a30d", "#ea580c", "#4b5563", "#0d9488", "#9333ea"]
            for index in range(len(values)):
                pie.slices[index].fillColor = self.hex(palette[index % len(palette)])
            drawing.add(pie)
        else:
            chart = VerticalBarChart() if element["chartType"] in ("bar", "spider") else HorizontalLineChart()
            chart.x, chart.y, chart.width, chart.height = 40, 28, w - 55, h - 44 - title_h
            chart.data = [values]
            chart.categoryAxis.categoryNames = labels
            chart.categoryAxis.labels.fontSize = 7
            chart.categoryAxis.labels.angle = 30 if len(labels) > 5 else 0
            chart.categoryAxis.labels.boxAnchor = "ne" if len(labels) > 5 else "n"
            chart.valueAxis.labels.fontSize = 7
            chart.valueAxis.valueMin = min(0, min(values))
            series = self.hex(element["color"] if element["color"] != "#000000" else "#2563eb")
            if element["chartType"] in ("bar", "spider"):  # a spider chart needs 3+ categories; fewer: bars
                chart.bars[0].fillColor = series
            else:
                chart.lines[0].strokeColor = series
                chart.lines[0].strokeWidth = 2
            drawing.add(chart)
        renderPDF.draw(drawing, canvas, x, y)

    # ---- flow
    def run(self, canvas_factory):
        margins = self.page["margins"]
        top_limit, height = margins["top"], self.page["height"]
        canvas = canvas_factory
        bands = self.bands
        page_footer = section_height(bands["pageFooter"])
        column_footer = section_height(bands["columnFooter"])
        bottom_limit = height - margins["bottom"] - page_footer - column_footer
        last_footer = bands.get("lastPageFooter")
        has_last_footer = band_present(last_footer)
        state = {"y": top_limit, "first": True}

        # classic "No Data" section: with no rows, only the No Data band is printed.
        no_data = self.page.get("whenNoDataType", "Auto")
        if not self.rows and (no_data in ("NoPages", "BlankPage") or (no_data == "NoDataSection" and not band_present(bands.get("noData")))):
            # classic "No Pages" / "Blank Page": nothing is printed (a PDF still needs one empty page)
            self.page_number += 1
            self.pages_drawn += 1
            self.content_end = top_limit
            self.early_exit = True
            canvas.showPage()
            return
        if not self.rows and no_data in ("Auto", "NoDataSection") and band_present(bands.get("noData")):
            self.page_number += 1
            self.pages_drawn += 1
            self.content_end = top_limit + self.draw_section(canvas, bands["noData"], top_limit, None)
            self.early_exit = True
            canvas.showPage()
            return

        def start_page(first: bool) -> None:
            self.page_number += 1
            self.pages_drawn += 1
            state["y"] = top_limit
            if band_present(bands.get("background")):
                self.draw_section(canvas, bands["background"], top_limit, None)  # behind everything else on the page
            if first and band_present(self.bands["title"]):
                before = self.pages_drawn
                for part in self.printed(self.bands["title"], None):
                    place(part, None)  # a Table in the Title can run over several pages
                if self.page.get("titleNewPage"):
                    canvas.showPage()  # classic "Title on a new page": the title page has no page header or footer
                    start_page(False)
                    return
                if self.pages_drawn != before:
                    return  # the later pages already printed their page and column headers
            for key in ("pageHeader", "columnHeader"):
                state["y"] += self.draw_section(canvas, self.bands[key], state["y"], None)
            # a Table / Crosstab that continues on this page prints its header again
            for header, header_row, header_engine in state.get("repeat") or []:
                self.draw_band(canvas, header, state["y"], header_row, engine=header_engine)
                state["y"] += header_engine.band_height(header, header_row)

        def end_page(last: bool = False) -> None:
            # On the last page the Last Page Footer (when there is one) replaces the Page Footer.
            footer = last_footer if last and has_last_footer else bands["pageFooter"]
            footer_top = height - margins["bottom"] - section_height(footer)
            # "Float column footer": right under the last Detail row instead of at the bottom of the page
            column_top = state["y"] if self.page.get("floatColumnFooter") else footer_top - column_footer
            self.draw_section(canvas, bands["columnFooter"], column_top, None)
            self.draw_section(canvas, footer, footer_top, None)
            canvas.showPage()

        def place(band: dict[str, Any], row: dict[str, Any] | None, level: int | None = None, engine: "_Render | None" = None,
                  keep: float = 0.0) -> None:
            eng = engine or self
            if not band["height"] and not band["elements"]:
                return
            breaks = sorted(e["y"] for e in band["elements"] if e["type"] == "break" and eng.print_when(e, row))
            if breaks:
                # classic Break element: what is above it stays on this page, what is below it starts a new page.
                cut = breaks[0]
                above = {"height": cut, "elements": [e for e in band["elements"] if e["type"] != "break" and e["y"] < cut]}
                below = {"height": max(0.0, band["height"] - cut),
                         "elements": [{**e, "y": e["y"] - cut} for e in band["elements"] if e["y"] >= cut and not (e["type"] == "break" and e["y"] == cut)]}
                place(above, row, level, engine)
                state["break"] = True
                if below["elements"]:  # empty space below a break does not open a page of its own
                    place(below, row, level, engine)
                return
            components = [e for e in band["elements"] if e["type"] in DATASET_TYPES and eng.print_when(e, row)]
            if components:
                place_component(band, row, level, eng, min(components, key=lambda e: (e["y"], e["x"])))
                return
            if state.pop("break", False) and state["y"] > top_limit:
                end_page()
                start_page(False)
            needed = eng.band_height(band, row)  # taller than designed when a text stretches with overflow
            if state["y"] + needed + keep > bottom_limit and state["y"] > top_limit:
                end_page()
                start_page(False)
            self.draw_band(canvas, band, state["y"], row, engine=engine)
            state["y"] += needed

        def place_component(band, row, level, eng, component) -> None:
            """Print the band in three parts: what is above / beside the component, its rows, what is below it."""
            bottom = component["y"] + component["height"]
            inside = {id(e) for e in _contained(component, band)} if component["type"] == "list" else set()
            rest = [e for e in band["elements"] if e is not component and id(e) not in inside]
            above = [e for e in rest if e["type"] not in DATASET_TYPES and e["y"] < bottom]
            below = [{**e, "y": max(0.0, e["y"] - bottom)} for e in rest if e["y"] >= bottom or (e["type"] in DATASET_TYPES and e["y"] < bottom)]
            if above or component["y"] > 0:
                place({"height": component["y"], "elements": above}, row, level, eng)
            outer = state.get("repeat")
            for kind, segment, segment_row, segment_engine, segment_level in eng.expand(component, band, row, level):
                if kind == "header":
                    place(segment, segment_row, segment_level, segment_engine, keep=component.get("rowHeight", 0) or 0)
                    state["repeat"] = [(segment, segment_row, segment_engine)] if component.get("repeatHeader", True) else None
                else:
                    if kind == "footer":
                        state["repeat"] = outer
                    place(segment, segment_row, segment_level, segment_engine)
            state["repeat"] = outer
            if below or band["height"] > bottom:
                place({"height": max(0.0, band["height"] - bottom), "elements": below}, row, level, eng)

        start_page(True)
        for band_item, band_row, band_level in self.sequence():
            place(band_item, band_row, band_level)
        if self.page.get("summaryNewPage") and band_present(self.bands["summary"]) and state["y"] > top_limit:
            end_page()  # classic "Summary on a new page"
            start_page(False)
        for part in self.printed(self.bands["summary"], None):
            place(part, None)
        if has_last_footer:
            last_limit = height - margins["bottom"] - section_height(last_footer) - column_footer
            if state["y"] > last_limit and state["y"] > top_limit:  # a taller last footer needs its own page
                end_page()
                start_page(False)
        self.content_end = state["y"]
        end_page(last=True)


PDF_MAX = 14_400            # points: the largest page a PDF reader shows


def _sheet(pdf_canvas: Any, target: Any, size: tuple[float, float]) -> Any:
    """A canvas for pages of this size; a page larger than a PDF allows is drawn smaller, all of it."""
    scale = min(1.0, PDF_MAX / max(size))
    if scale == 1.0:
        return pdf_canvas.Canvas(target, pagesize=size)

    class Scaled(pdf_canvas.Canvas):
        def showPage(self) -> None:  # noqa: N802 - reportlab's name
            self._code.insert(0, f"{scale:.8f} 0 0 {scale:.8f} 0 0 cm")
            super().showPage()
    return Scaled(target, pagesize=(size[0] * scale, size[1] * scale))


def render_design_pdf(design: dict[str, Any], title: str, columns: list[str], rows: list[dict[str, Any]],
                      parameters: dict[str, Any], report_id: str = "") -> bytes:
    """Render a validated design. Two passes so $V{PAGE_COUNT} is the real total."""
    try:
        from reportlab.pdfgen import canvas as pdf_canvas
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("PDF export needs: pip install reportlab") from exc
    if len(rows) > MAX_ROWS_RENDER:
        raise ValueError(f"The designer PDF supports up to {MAX_ROWS_RENDER:,} rows")
    if design["page"].get("ignorePagination"):
        # classic "Ignore pagination": one page as tall as the content. Measure first, then draw.
        probe = {**design, "page": {**design["page"], "height": 14400}}
        measure = _Render(probe, title, columns, rows, parameters, 1)
        measure.run(pdf_canvas.Canvas(io.BytesIO(), pagesize=(probe["page"]["width"], 14400)))
        if measure.pages_drawn == 1:
            footer = design["bands"]["lastPageFooter"] if band_present(design["bands"].get("lastPageFooter")) else design["bands"]["pageFooter"]
            extra = section_height(design["bands"]["columnFooter"]) + section_height(footer)
            height = min(14400, max(100, measure.content_end + extra + design["page"]["margins"]["bottom"]))
            design = {**design, "page": {**design["page"], "height": height}}
        else:
            # Taller than the largest PDF page (14 400 pt ≈ 5 m): continue on as few maximum-height pages as possible
            # instead of falling back to the design's own (often very short) page height.
            design = probe
    size = (design["page"]["width"], design["page"]["height"])
    total = 0
    final: dict[str, Any] = {}
    for _ in range(2):
        buffer = io.BytesIO()
        canvas = _sheet(pdf_canvas, buffer, size)
        canvas.setTitle(title or report_id or "Report")
        engine = _Render(design, title, columns, rows, parameters, total)
        engine.final = final  # second pass: the first pass's report-end values (Evaluation Time Report/Auto)
        engine.run(canvas)
        canvas.save()
        total = engine.pages_drawn
        final = engine.final_values()
    return buffer.getvalue()
