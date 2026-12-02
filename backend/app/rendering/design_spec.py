"""What a design may contain: band keys, element and dataset kinds, limits, fonts, patterns.

Part of the report engine; import from backend.app.rendering.engine (see its docstring)."""
from __future__ import annotations

import re
from typing import Any

BAND_KEYS = ("title", "pageHeader", "columnHeader", "detail", "columnFooter", "pageFooter", "lastPageFooter",
             "summary", "noData", "background")


def band_present(band: dict[str, Any] | None) -> bool:
    """Like a band that exists in a JRXML: it has a height or elements. Absent bands are not printed."""
    return bool(band and any(part.get("height") or part.get("elements") for part in band_parts(band)))


def band_parts(band: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The band and the ones added to its section ("Detail 2", "Summary 2"…: band["more"]), in print order."""
    return [band, *(band.get("more") or [])] if band else []


def section_height(band: dict[str, Any] | None) -> float:
    return sum(part.get("height") or 0 for part in band_parts(band))


def design_bands(design: dict[str, Any]) -> list[dict[str, Any]]:
    """Every band of a design: sections, the bands added to them, group headers and footers."""
    bands = design["bands"]
    sections = [bands[key] for key in BAND_KEYS if bands.get(key)] + [
        band for side in ("groupHeaders", "groupFooters") for band in (bands.get(side) or {}).values()]
    return [part for band in sections for part in band_parts(band)]


ELEMENT_TYPES = {"staticText", "textField", "line", "rectangle", "image", "chart", "ellipse", "frame", "break", "barcode",
                 "table", "crosstab", "list", "subreport", "note"}
# Elements that print many records and make their band grow (classic components fed by a dataset).
DATASET_TYPES = {"table", "crosstab", "list", "subreport"}
TABLE_FOOTERS = {"none", "text", "Sum", "Count", "Average", "Min", "Max"}
CROSSTAB_CALCULATIONS = {"Sum", "Count", "Average", "Min", "Max"}
MAX_SUBREPORT_DEPTH = 2
# Sub-datasets (classic subDataset): a Table or Crosstab can read its own query instead of the report's records.
DATASET_COMPONENTS = {"table", "crosstab"}
MAX_DATASETS = 10
# More data sources (report Setup): a dataset can also be joined into the report's own records on a key. Its fields then
# are fields of the report (their "as" names), filled in from the first dataset record whose key matches.
JOIN_KINDS = {"left", "inner"}
MAX_JOIN_KEYS = 3
MAX_JOIN_FIELDS = 50
DATASET_LANGUAGES = {"aggregation-json", "mongosh", "javascript", "python", "sql"}
DATASET_PARAMETER_TYPES = {"string", "integer", "number", "date", "boolean"}
# classic "When No Data Type". Auto = the No Data band when there is one, else all sections without Detail.
NO_DATA_TYPES = {"Auto", "NoPages", "BlankPage", "AllSectionsNoDetail", "NoDataSection"}
BARCODE_TYPES = {"qr", "code128", "code39", "ean13"}
LINE_STYLES = {"solid": None, "dashed": (4, 3), "dotted": (1, 2)}
EVALUATION_TIMES = {"Now", "Report", "Auto"}
# Appearance / Text Field properties
POSITION_TYPES = {"Float", "FixRelativeToTop", "FixRelativeToBottom"}
STRETCH_TYPES = {"NoStretch", "RelativeToTallestObject", "RelativeToBandHeight", "ContainerHeight", "ContainerBottom"}
TEXT_ADJUSTS = {"CutText", "StretchHeight", "ScaleFont"}
ROTATIONS = {"None", "Left", "Right", "UpsideDown"}
LINE_SPACINGS = {"Single", "1_1_2", "Double", "AtLeast", "Fixed", "Proportional"}
BOX_TYPES = {"rectangle", "ellipse", "frame"}
CALCULATIONS = {"Sum", "Count", "Average", "Min", "Max", "First"}
RESET_TYPES = {"Report", "Group"}
CHART_TYPES = {"bar", "line", "pie", "spider"}
BUILTIN_VARIABLES = {"PAGE_NUMBER", "PAGE_COUNT", "REPORT_COUNT", "CURRENT_DATE"}
MAX_ELEMENTS = 3000
MAX_BANDS = 60          # bands in one section (Detail 1, Detail 2, …)
MAX_ROWS_RENDER = 50_000
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
TOKEN_RE = re.compile(r"\$([FPV])\{([^{}]+)\}")
IMAGE_RE = re.compile(r"^data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)$")
# Hyperlinks of Text Field / Static Text / Image: a web address, an e-mail address or another report (drill-down)
HYPERLINK_TYPES = ("url", "email", "report")
LINK_ELEMENTS = ("staticText", "textField", "image")
LINK_REPORT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
LINK_PARAMETER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")
EMAIL_RE = re.compile(r"^[^@\s<>\"'()]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")
WEB_LINK_RE = re.compile(r"^https?://[^\s<>\"]+$", re.IGNORECASE)

DEFAULT_PAGE = {"width": 595, "height": 842, "margins": {"top": 30, "right": 30, "bottom": 30, "left": 30}}

# Font names as offered in the designer. PDF uses the matching built-in family; Excel keeps the real name.
FONT_FAMILY = {
    "SansSerif": "Helvetica", "Arial": "Helvetica", "Helvetica": "Helvetica", "Verdana": "Helvetica", "Tahoma": "Helvetica",
    "Calibri": "Helvetica", "Segoe UI": "Helvetica", "Serif": "Times", "Times New Roman": "Times", "Georgia": "Times",
    "Monospaced": "Courier", "Courier New": "Courier",
}
FONT_NAMES = set(FONT_FAMILY)
EXCEL_FONT = {"SansSerif": "Arial", "Serif": "Times New Roman", "Monospaced": "Courier New", "Helvetica": "Arial"}
PDF_FAMILIES = {
    "Helvetica": ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique"),
    "Times": ("Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic"),
    "Courier": ("Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique"),
}
# classic "markup": none = text as-is; html = a safe subset of HTML; styled = classic <style ...> tags (plus the HTML subset).
