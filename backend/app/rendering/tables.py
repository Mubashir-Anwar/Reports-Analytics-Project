"""A design as CSV or Excel: one row per record (tabular), or cell for cell like the PDF (grid / mixed);
formulas in cells are neutralised.

Part of the report engine; import from backend.app.rendering.engine (see its docstring)."""
from __future__ import annotations

import base64
import bisect
import io
import re
from typing import Any, Iterable

from backend.app.rendering.design_spec import (
    EXCEL_FONT,
    IMAGE_RE,
    TOKEN_RE,
    band_parts,
    band_present,
    design_bands,
)
from backend.app.rendering.markup import (
    markup_to_text,
)
from backend.app.rendering.pdf import (
    NOT_DRAWN,
    _Render,
)
from backend.app.rendering.validate import (
    tokens_in,
)
from backend.app.rendering.values import (
    eval_expression,
    is_date_pattern,
)


# ----------------------------------------------------------------- tabular (CSV / XLSX) from a design
def _tabular_columns(design: dict[str, Any]) -> list[dict[str, Any]]:
    """Pair each detail text element with the column-header element above it (by horizontal overlap)."""
    detail = sorted((e for e in design["bands"]["detail"]["elements"] if e["type"] in ("textField", "staticText")), key=lambda e: e["x"])
    headers = sorted((e for e in design["bands"]["columnHeader"]["elements"] if e["type"] in ("staticText", "textField")), key=lambda e: e["x"])
    columns = []
    for element in detail:
        centre = element["x"] + element["width"] / 2
        match = next((h for h in headers if h["x"] - 0.5 <= centre <= h["x"] + h["width"] + 0.5), None)
        if match is not None:
            label = markup_to_text(match.get("text"), match.get("markup", "none")) if match["type"] == "staticText" else match.get("expression", "")
        else:
            tokens = tokens_in(element.get("expression", ""))
            label = tokens[0][1] if tokens else (element.get("text") or "")
        columns.append({"label": str(label or ""), "element": element, "header": match})
    # the fields of Detail 2, 3… follow as columns of their own (one row per record)
    for part in band_parts(design["bands"]["detail"])[1:]:
        for element in sorted((e for e in part["elements"] if e["type"] == "textField"), key=lambda e: (e["y"], e["x"])):
            tokens = tokens_in(element.get("expression", ""))
            columns.append({"label": tokens[0][1] if tokens else "", "element": element, "header": None})
    return columns


def has_tabular_layout(design: dict[str, Any]) -> bool:
    """Excel/CSV can be made from the design: text in Detail, or (page layout) any printed element in any band,
    e.g. a Table or Crosstab in the Summary."""
    if any(e["type"] in ("textField", "staticText") for part in band_parts(design["bands"]["detail"]) for e in part["elements"]):
        return True
    if design["page"].get("sheetLayout") != "grid":
        return False
    return any(e["type"] not in ("break", "note") for band in design_bands(design) for e in band["elements"])


def _numeric_format(pattern: str) -> str | None:
    """Java DecimalFormat pattern → Excel number format (prefix/suffix quoted; 0.00E0 → 0.00E+0; a; negative part)."""
    if ";" in (pattern or ""):
        positive, negative = pattern.split(";", 1)
        first = _numeric_format(positive)
        second = _numeric_format(negative)
        return f"{first};{second}" if first and second else first
    match = re.match(r"^(.*?)([#0,]+(?:\.[#0]+)?)(E0+)?(.*)$", pattern or "")
    if not match:
        return None
    prefix, core, exponent, suffix = match.groups()
    core += f"E+{exponent[1:]}" if exponent else ""
    if suffix.strip() == "%":  # a percent pattern: Excel multiplies by 100 like Java's DecimalFormat
        return (f'"{prefix}"' if prefix else "") + core + suffix
    return (f'"{prefix}"' if prefix else "") + core + (f'"{suffix}"' if suffix else "")


def _cell_value(engine: "_Render", element: dict[str, Any], row: dict[str, Any]) -> tuple[Any, str | None]:
    if element["type"] == "staticText":
        return markup_to_text(element.get("text", ""), element.get("markup", "none")), None
    expression = element.get("expression", "")
    found = TOKEN_RE.fullmatch(expression.strip())
    raw: Any = None
    resolve = engine.resolver(element, row)
    pattern = engine.pattern_for(element, resolve)
    if found:
        raw = resolve(found.group(1), found.group(2))
    elif expression.lstrip().startswith("="):
        raw = eval_expression(expression.lstrip()[1:], resolve)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and (not pattern or _numeric_format(pattern)) and not is_date_pattern(pattern):
        return raw, _numeric_format(pattern)
    return markup_to_text(engine.evaluate(element, row), element.get("markup", "none")), None


def _report_end_values(design, title, columns, rows, parameters) -> dict[str, Any]:
    """Final variable values for elements with Evaluation Time Report/Auto (Excel/CSV are filled in one pass)."""
    if not any(e.get("evaluationTime") in ("Report", "Auto") for band in design_bands(design) for e in band["elements"]):
        return {}
    engine = _Render(design, title, columns, rows, parameters, 1)
    for row in engine.rows:
        engine.report_count += 1
        engine.accumulate(row)
    engine.page_number = 1
    return engine.final_values()


def _tabular(design, title, columns, rows, parameters):
    engine = _Render(design, title, columns, rows, parameters, 1)
    engine.final = _report_end_values(design, title, columns, rows, parameters)
    layout = _tabular_columns(design)
    data = []
    for row in engine.rows:
        engine.report_count += 1
        engine.accumulate(row)
        data.append([_cell_value(engine, col["element"], row) for col in layout])
    engine.page_number = engine.total_pages = 1      # one sheet: headings say "Page 1 of 1", not "Page 0 of 0"
    return engine, layout, data


# ----------------------------------------------------------------- grid (pixel-perfect) Excel / CSV
class _NullCanvas:
    """Stands in for the PDF canvas while the report is filled for the grid exporters."""
    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


class _GridCollector(_Render):
    """Fills the report like the PDF (groups, variables, stretch) on one endless page and records every
    printed element with its absolute position, instead of drawing it."""

    def __init__(self, design, title, columns, rows, parameters):
        endless = {**design, "page": {**design["page"], "height": 10**9}}
        super().__init__(endless, title, columns, rows, parameters, 1)
        self.final = _report_end_values(design, title, columns, rows, parameters)
        self.items: list[dict[str, Any]] = []
        self.cursor = 0.0
        self.skip = {id(part) for key in ("pageFooter", "columnFooter", "lastPageFooter", "background")
                     for part in band_parts(design["bands"].get(key))}

    def draw_band(self, canvas, band, top, row, scope_rows=None, engine=None) -> None:
        if id(band) in self.skip:
            return
        self.record(band, row, engine)

    def record(self, band, row, engine=None) -> None:
        eng = engine or self
        if not (band["height"] or band["elements"]):
            return
        height, boxes = eng.band_layout(band, row)
        for element, (y, h) in zip(band["elements"], boxes):
            if element["type"] in NOT_DRAWN or not eng.printing(element, row):
                continue
            item = {"element": element, "x": element["x"] + eng.x_offset, "y": self.cursor + y, "w": element["width"], "h": h}
            if element.get("hyperlink") and (url := eng.link_url(element, row)):
                item["link"] = url
            if element["type"] == "barcode":  # the sheet gets the barcode's value as text
                item["value"], item["format"] = eng.evaluate(element, row or {}), None
            elif element["type"] in ("staticText", "textField"):
                if element.get("_value") is not None and not isinstance(element["_value"], bool):  # a table total / crosstab cell
                    item["value"], item["format"] = element["_value"], _numeric_format(element.get("_pattern", ""))
                    item["text"] = element.get("text", "")
                elif element["type"] == "staticText":
                    item["value"], item["format"] = markup_to_text(element.get("text", ""), element.get("markup", "none")), None
                else:
                    item["value"], item["format"] = _cell_value(eng, element, row or {})
                    item["text"] = markup_to_text(eng.evaluate(element, row or {}), element.get("markup", "none"))  # CSV: as printed
            elif element["type"] == "image":
                src = eng.image_src(element, row)
                if not src:
                    continue
                item["element"] = {**element, "src": src}
            self.items.append(item)
        self.cursor += height

    def collect(self) -> list[dict[str, Any]]:
        self.run(_NullCanvas())
        bands = self.bands
        if not self.early_exit:
            self.skip.clear()
            self.total_pages = self.page_number  # one sheet: "Page X of Y" shows the last page of Y
            footer = bands["lastPageFooter"] if band_present(bands.get("lastPageFooter")) else bands["pageFooter"]
            for part in self.printed(bands["columnFooter"], None) + self.printed(footer, None):
                self.record(part, None)
        return self.items


def _edges(values: Iterable[float]) -> list[float]:
    """Sorted cell boundaries; edges closer than 2pt are merged so elements placed 1-2pt apart share a row/column
    and no hair-thin rows/columns appear."""
    edges: list[float] = []
    for value in sorted(set(round(v, 1) for v in values)):
        if not edges or value - edges[-1] >= 2.0:
            edges.append(value)
    return edges


def _grid(design, title, columns, rows, parameters):
    items = _GridCollector(design, title, columns, rows, parameters).collect()
    xs = _edges([0.0] + [i["x"] for i in items] + [i["x"] + i["w"] for i in items])
    ys = _edges([0.0] + [i["y"] for i in items] + [i["y"] + i["h"] for i in items])

    def index(edges: list[float], value: float) -> int:
        position = bisect.bisect_right(edges, round(value, 1) + 0.5) - 1
        return max(0, min(position, len(edges) - 1))

    for item in items:
        item["c1"], item["r1"] = index(xs, item["x"]), index(ys, item["y"])
        item["c2"] = max(item["c1"], index(xs, item["x"] + item["w"]) - 1)
        item["r2"] = max(item["r1"], index(ys, item["y"] + item["h"]) - 1)
    return items, xs, ys


def render_grid_csv(design, title, columns, rows, parameters) -> bytes:
    """Classic-style CSV: every printed text (title, headings, details, totals) in its grid position."""
    import csv
    items, xs, _ys = _grid(design, title, columns, rows, parameters)
    cells: dict[tuple[int, int], Any] = {}
    for item in items:
        shown = item.get("text", item.get("value"))  # formatted like the PDF (e.g. 25.00%)
        if "value" in item and (item["r1"], item["c1"]) not in cells and str(shown if shown is not None else "").strip():
            cells[(item["r1"], item["c1"])] = shown
    used_columns = sorted({c for _r, c in cells})
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    for r in sorted({r for r, _c in cells}):
        writer.writerow(["" if cells.get((r, c)) is None else csv_safe(cells.get((r, c))) for c in used_columns])
    return out.getvalue().encode("utf-8-sig")


def render_grid_xlsx(design, title, columns, rows, parameters) -> bytes:
    """Classic-style XLSX: the page layout in cells (merged where an element spans several), with fonts,
    colours, borders, lines and images — so the sheet looks like the PDF, headings included."""
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    items, xs, ys = _grid(design, title, columns, rows, parameters)
    book = Workbook()
    sheet = book.active
    sheet.title = "Report"
    sheet.sheet_view.showGridLines = False
    for c in range(1, len(xs)):
        sheet.column_dimensions[get_column_letter(c)].width = max(0.5, (xs[c] - xs[c - 1]) / 5.25)
    for r in range(1, len(ys)):
        sheet.row_dimensions[r].height = max(1.0, ys[r] - ys[r - 1])
    _paint_grid(sheet, items, ys)
    sheet.page_setup.orientation = "landscape" if design["page"]["width"] > design["page"]["height"] else "portrait"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    neutralize_formulas(sheet)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


HEAD_BANDS = ("title", "pageHeader", "columnHeader")


def render_mixed_xlsx(design, title, columns, rows, parameters) -> bytes:
    """Headings like the PDF, data as a table. The Title, Page Header and Column Header are placed exactly as designed
    (merged cells, fonts, colours, borders, images: e.g. a report-number box on the right); then every record is one
    row in the columns of the Detail band, with a filter on the heading row and the panes frozen below it, so the data
    can still be sorted and filtered in Excel."""
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    bands = design["bands"]
    heads = {id(part) for key in HEAD_BANDS for part in band_parts(bands[key])}
    collector = _GridCollector(design, title, columns, rows, parameters)
    collector.skip = {id(part) for part in design_bands(design) if id(part) not in heads}
    collector.run(_NullCanvas())                      # records only the heading bands (the rest is skipped cheaply)
    head = collector.items
    engine, layout, data = _tabular(design, title, columns, rows, parameters)
    detail = [col["element"] for col in layout]
    # every heading element gets its own exact cell edges (pixel-perfect, e.g. "Report ID:" and its value side by
    # side in a box on the right); a data column that a heading edge cuts through is merged across those cells
    xs = _edges([0.0] + [e["x"] for e in detail] + [e["x"] + e["width"] for e in detail]
                + [i["x"] for i in head] + [i["x"] + i["w"] for i in head])
    ys = _edges([0.0] + [i["y"] for i in head] + [i["y"] + i["h"] for i in head])

    def index(edges: list[float], value: float) -> int:
        position = bisect.bisect_right(edges, round(value, 1) + 0.5) - 1
        return max(0, min(position, len(edges) - 1))

    for item in head:                                  # each heading element covers the data columns under it
        item["c1"], item["r1"] = index(xs, item["x"]), index(ys, item["y"])
        item["c2"] = max(item["c1"], index(xs, item["x"] + item["w"]) - 1)
        item["r2"] = max(item["r1"], index(ys, item["y"] + item["h"]) - 1)
    book = Workbook()
    sheet = book.active
    sheet.title = "Report"
    for c in range(1, len(xs)):
        sheet.column_dimensions[get_column_letter(c)].width = max(1.0, (xs[c] - xs[c - 1]) / 5.25)
    for r in range(1, len(ys)):
        sheet.row_dimensions[r].height = max(1.0, ys[r] - ys[r - 1])
    _paint_grid(sheet, head, ys)
    header_ids = {id(e) for part in band_parts(bands["columnHeader"]) for e in part["elements"]}
    heading_rows = [item["r2"] + 1 for item in head if id(item["element"]) in header_ids]
    first_data = max(len(ys), 1)                      # the row below the headings (1-based)
    places = [index(xs, e["x"]) + 1 for e in detail]
    ends = [max(place, index(xs, e["x"] + e["width"])) for place, e in zip(places, detail)]
    for offset, record in enumerate(data):
        row_number = first_data + offset
        for place, end, element, (value, number_format) in zip(places, ends, detail, record):
            cell = sheet.cell(row=row_number, column=place, value=value)
            _xlsx_style(cell, element)
            if number_format:
                cell.number_format = number_format
            if end > place:                            # same size on every row, so Excel can still sort
                for extra in range(place + 1, end + 1):
                    _xlsx_style(sheet.cell(row=row_number, column=extra), element)
                sheet.merge_cells(start_row=row_number, start_column=place, end_row=row_number, end_column=end)
    if heading_rows and detail:
        header_row = max(heading_rows)
        last = get_column_letter(max(ends))
        sheet.auto_filter.ref = f"{get_column_letter(min(places))}{header_row}:{last}{max(header_row, first_data + len(data) - 1)}"
        sheet.freeze_panes = sheet.cell(row=first_data, column=1)
        single_sheet_print_setup(sheet, header_row)
    neutralize_formulas(sheet)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def _paint_grid(sheet, items: list[dict[str, Any]], ys: list[float], row_offset: int = 0) -> None:
    """Put grid items (with r1/c1/r2/c2) on the sheet: fills, borders, lines, texts (merged across their span) and
    images. row_offset moves everything down (rows above are used for something else)."""
    from openpyxl.styles import Border, PatternFill, Side
    from openpyxl.utils import get_column_letter
    if row_offset:
        items = [{**item, "r1": item["r1"] + row_offset, "r2": item["r2"] + row_offset} for item in items]
        ys = [ys[0]] * row_offset + ys
    occupied: set[tuple[int, int]] = set()
    images = 0

    def side_for(element):
        return Side(style="thin" if (element.get("borderWidth") or 1) <= 1 else "medium", color=(element.get("borderColor") or element.get("color") or "#000000").lstrip("#"))

    def add_border(r1, c1, r2, c2, **sides):
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                cell = sheet.cell(row=r + 1, column=c + 1)
                current = cell.border
                cell.border = Border(left=sides.get("left") if c == c1 and "left" in sides else current.left,
                                     right=sides.get("right") if c == c2 and "right" in sides else current.right,
                                     top=sides.get("top") if r == r1 and "top" in sides else current.top,
                                     bottom=sides.get("bottom") if r == r2 and "bottom" in sides else current.bottom)

    # backgrounds first (rectangles and filled text boxes), then lines, texts and images on top
    for item in items:
        element = item["element"]
        if element["type"] in ("rectangle", "ellipse", "frame", "staticText", "textField", "barcode") and element.get("backColor"):
            fill = PatternFill("solid", start_color=element["backColor"].lstrip("#"), end_color=element["backColor"].lstrip("#"))
            for r in range(item["r1"], item["r2"] + 1):
                for c in range(item["c1"], item["c2"] + 1):
                    sheet.cell(row=r + 1, column=c + 1).fill = fill
        if element["type"] in ("rectangle", "ellipse", "frame", "staticText", "textField", "barcode") and element.get("borderWidth"):
            side = side_for(element)
            add_border(item["r1"], item["c1"], item["r2"], item["c2"], left=side, right=side, top=side, bottom=side)
        if element.get("borders"):
            sides = {name: side_for({**element, "borderWidth": width}) for name, width in element["borders"].items() if width}
            if sides:
                add_border(item["r1"], item["c1"], item["r2"], item["c2"], **sides)
        if element["type"] == "line":
            side = side_for(element)
            if item["w"] >= item["h"]:  # horizontal: the top edge of the row it starts on
                row_index = bisect.bisect_left(ys, round(item["y"], 1) - 0.5)
                if row_index < len(ys) - 1:
                    add_border(row_index, item["c1"], row_index, item["c2"], top=side)
                elif row_index > 0:
                    add_border(row_index - 1, item["c1"], row_index - 1, item["c2"], bottom=side)
            else:  # vertical: the left edge of the column it starts on
                add_border(item["r1"], item["c1"], item["r2"], item["c1"], left=side)
    for item in items:
        element = item["element"]
        if "value" in item:
            r1, c1, r2, c2 = item["r1"], item["c1"], item["r2"], item["c2"]
            span = {(r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)}
            if (r1, c1) in occupied:
                continue
            cell = sheet.cell(row=r1 + 1, column=c1 + 1, value=item["value"])
            _xlsx_style(cell, {**element, "backColor": None, "borderWidth": 0})
            if element.get("backColor"):
                cell.fill = PatternFill("solid", start_color=element["backColor"].lstrip("#"), end_color=element["backColor"].lstrip("#"))
            if item.get("format"):
                cell.number_format = item["format"]
            if item.get("link"):                        # Hyperlink: a link of the cell (not a =HYPERLINK formula)
                cell.hyperlink = item["link"]
                cell.hyperlink.tooltip = element["hyperlink"].get("tooltip") or None
            if len(span) > 1 and not (span & occupied):
                sheet.merge_cells(start_row=r1 + 1, start_column=c1 + 1, end_row=r2 + 1, end_column=c2 + 1)
                occupied |= span
            else:
                occupied.add((r1, c1))
        elif element["type"] == "image" and images < 500:
            try:
                from openpyxl.drawing.image import Image as SheetImage
                data = base64.b64decode(IMAGE_RE.fullmatch(element["src"]).group(2))
                picture = SheetImage(io.BytesIO(data))
                ratio = min(item["w"] / max(picture.width * 0.75, 1), item["h"] / max(picture.height * 0.75, 1))
                picture.width, picture.height = picture.width * ratio, picture.height * ratio  # points → pixels via 0.75
                sheet.add_image(picture, f"{get_column_letter(item['c1'] + 1)}{item['r1'] + 1}")
                images += 1
            except Exception:  # noqa: BLE001 - Pillow missing or unreadable image: leave the cells empty
                pass


EXCEL_ROTATION = {"Left": 90, "Right": 180}  # Excel: 90 = up, 180 = down (upside down is not possible)


def _xlsx_style(cell, element) -> None:
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    font_name = element.get("fontName", "SansSerif")
    cell.font = Font(name=EXCEL_FONT.get(font_name, font_name), size=max(6, min(element["fontSize"], 40)), bold=element["bold"],
                     italic=element["italic"], underline="single" if element.get("underline") else None,
                     color=element["color"].lstrip("#"))
    horizontal = "justify" if element["align"] == "justified" else element["align"]
    cell.alignment = Alignment(horizontal=horizontal, vertical={"top": "top", "middle": "center", "bottom": "bottom"}[element.get("vAlign", "top")], wrap_text=True,
                               text_rotation=EXCEL_ROTATION.get(element.get("rotation", "None"), 0))
    if element["backColor"] and not element.get("transparent"):
        cell.fill = PatternFill("solid", start_color=element["backColor"].lstrip("#"), end_color=element["backColor"].lstrip("#"))
    if element["borderWidth"]:
        side = Side(style="thin", color=(element["borderColor"] or "#000000").lstrip("#"))
        cell.border = Border(left=side, right=side, top=side, bottom=side)


def render_design_csv(design, title, columns, rows, parameters) -> bytes:
    import csv
    if design["page"].get("sheetLayout") == "grid":
        return render_grid_csv(design, title, columns, rows, parameters)
    _engine, layout, data = _tabular(design, title, columns, rows, parameters)
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow([csv_safe(col["label"]) for col in layout])
    for record in data:
        writer.writerow(["" if value is None else csv_safe(value) for value, _fmt in record])
    return out.getvalue().encode("utf-8-sig")


CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value: Any) -> Any:
    """Prefix text that a spreadsheet would run as a formula with an apostrophe (OWASP CSV injection).

    Only strings change; real numbers (e.g. -5) stay numbers. Text such as "-5" from MongoDB is
    still prefixed, because Excel would otherwise evaluate it.
    """
    if isinstance(value, str) and value.startswith(CSV_FORMULA_PREFIXES):
        return "'" + value
    return value


def neutralize_formulas(sheet) -> None:
    """Keep every cell literal text/number: openpyxl turns any string starting with '=' into a live formula.

    Report data comes from MongoDB, so a value such as '=HYPERLINK(...)' must never execute in Excel.
    No renderer here writes formulas on purpose, so all formula cells are switched back to strings.
    """
    for row in sheet.iter_rows():
        for cell in row:
            if cell.data_type == "f":
                cell.data_type = "s"


def single_sheet_print_setup(sheet, header_row: int) -> None:
    """All data stays on one worksheet; when printed it fits one page wide (rows continue down)
    and the column header repeats, instead of being split into PDF-style pages."""
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_setup.orientation = "landscape"
    sheet.print_title_rows = f"{header_row}:{header_row}"


def render_design_xlsx(design, title, columns, rows, parameters) -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("XLSX export needs: pip install openpyxl") from exc
    if design["page"].get("sheetLayout") == "grid":
        return render_grid_xlsx(design, title, columns, rows, parameters)
    if design["page"].get("sheetLayout") == "mixed":
        return render_mixed_xlsx(design, title, columns, rows, parameters)
    engine, layout, data = _tabular(design, title, columns, rows, parameters)
    book = Workbook()
    sheet = book.active
    sheet.title = "Report"
    last_col = max(len(layout), 1)

    def style_cell(cell, element) -> None:
        font_name = element.get("fontName", "SansSerif")
        cell.font = Font(name=EXCEL_FONT.get(font_name, font_name), size=max(6, min(element["fontSize"], 40)), bold=element["bold"],
                         italic=element["italic"], underline="single" if element.get("underline") else None,
                         color=element["color"].lstrip("#"))
        horizontal = "justify" if element["align"] == "justified" else element["align"]
        cell.alignment = Alignment(horizontal=horizontal, vertical={"top": "top", "middle": "center", "bottom": "bottom"}[element.get("vAlign", "top")], wrap_text=True,
                                   text_rotation=EXCEL_ROTATION.get(element.get("rotation", "None"), 0))
        if element["backColor"] and not element.get("transparent"):
            cell.fill = PatternFill("solid", start_color=element["backColor"].lstrip("#"), end_color=element["backColor"].lstrip("#"))
        if element["borderWidth"]:
            side = Side(style="thin", color=(element["borderColor"] or "#000000").lstrip("#"))
            cell.border = Border(left=side, right=side, top=side, bottom=side)

    row_number = 1
    # headings above the table: the Title band, then the Page Header band (each text on its own row)
    title_elements = [e for key in ("title", "pageHeader")
                      for part in band_parts(design["bands"][key])
                      for e in sorted((e for e in part["elements"] if e["type"] in ("staticText", "textField")), key=lambda e: (e["y"], e["x"]))]
    for element in title_elements:
        text = element.get("text", "") if element["type"] == "staticText" else engine.evaluate(element, None)
        text = markup_to_text(text, element.get("markup", "none"))
        if not str(text).strip():
            continue
        cell = sheet.cell(row=row_number, column=1, value=text)
        style_cell(cell, {**element, "backColor": element["backColor"], "borderWidth": 0})
        if last_col > 1:
            sheet.merge_cells(start_row=row_number, start_column=1, end_row=row_number, end_column=last_col)
        sheet.row_dimensions[row_number].height = max(18, min(element["height"], 80) * 0.75)
        row_number += 1
    header_row = row_number
    for index, col in enumerate(layout, start=1):
        cell = sheet.cell(row=header_row, column=index, value=col["label"])
        style_cell(cell, col["header"] or {**col["element"], "bold": True, "backColor": "#e2e8f0", "borderWidth": 0.5, "borderColor": "#000000"})
        sheet.column_dimensions[get_column_letter(index)].width = max(8, min(60, col["element"]["width"] / 6.2))
    sheet.row_dimensions[header_row].height = max(16, design["bands"]["columnHeader"]["height"] * 0.75)
    for record in data:
        row_number += 1
        for index, (value, number_format) in enumerate(record, start=1):
            cell = sheet.cell(row=row_number, column=index, value=value)
            style_cell(cell, layout[index - 1]["element"])
            if number_format:
                cell.number_format = number_format
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)
    single_sheet_print_setup(sheet, header_row)
    neutralize_formulas(sheet)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()
