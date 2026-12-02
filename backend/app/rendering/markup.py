"""Rich text in a text element (HTML or styled markup) to a PDF paragraph or to plain text.

Part of the report engine; import from backend.app.rendering.engine (see its docstring)."""
from __future__ import annotations

import re
from typing import Any

from backend.app.rendering.design_spec import (
    FONT_FAMILY,
    PDF_FAMILIES,
)

MARKUPS = {"none", "html", "styled"}
_HTML_FONT_SIZES = {"1": 8, "2": 10, "3": 12, "4": 14, "5": 18, "6": 24, "7": 36}
_CSS_COLOR = re.compile(r"^(#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|[a-zA-Z]{3,20})$")
_BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "tr", "table"}
_HEADING_SIZE = {"h1": 2.0, "h2": 1.5, "h3": 1.17, "h4": 1.0, "h5": 0.83, "h6": 0.67}


_RGB = re.compile(r"^\s*rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*(?:,\s*([\d.]+)\s*)?\)\s*$", re.I)


def _css_color(value: str | None) -> str | None:
    """A CSS colour the PDF understands: #rgb / #rrggbb / a name, and rgb(…) as browsers write it (an editor's
    highlight). Transparent and fully see-through colours are no colour."""
    text = (value or "").strip()
    match = _RGB.match(text)
    if match:
        if match.group(4) is not None and float(match.group(4)) == 0:
            return None
        return "#%02x%02x%02x" % tuple(min(255, int(match.group(i))) for i in (1, 2, 3))
    if not _CSS_COLOR.fullmatch(text) or text.lower() == "transparent":
        return None
    return text


def _xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _css_size(value: str, base: float) -> float | None:
    match = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(px|pt|em|%)?\s*$", value or "")
    if not match:
        return None
    number, unit = float(match.group(1)), match.group(2) or "px"
    size = number * base if unit == "em" else number * base / 100 if unit == "%" else number
    return max(4.0, min(size, 96.0))


class _MarkupParser:
    """Turn HTML / classic styled text into ReportLab paragraph markup (for PDF) or plain text (for Excel/CSV).

    Only formatting survives: bold, italic, underline, strike, sub/superscript, colour, size, font, line
    breaks, paragraphs and lists. Scripts, links, images, tables' structure and every other tag are dropped
    (their text is kept), so data from MongoDB cannot inject anything into the document.
    """

    def __init__(self, base_size: float, styled: bool, plain: bool):
        from html.parser import HTMLParser

        self.base_size, self.styled, self.plain = base_size, styled, plain
        self.out: list[str] = []
        self.stack: list[tuple[str, list[str]]] = []
        self.lists: list[list[Any]] = []
        self.skip = 0
        parser = HTMLParser(convert_charrefs=True)
        parser.handle_starttag = self.start
        parser.handle_startendtag = lambda tag, attrs: self.start(tag, attrs, void=True)
        parser.handle_endtag = self.end
        parser.handle_data = self.data
        self.parser = parser

    # ---- helpers
    def _break(self) -> None:
        if self.out and self.out[-1] not in ("<br/>", "\n"):
            self.out.append("\n" if self.plain else "<br/>")

    def _font_tag(self, color: str | None = None, size: float | None = None, face: str | None = None, back: str | None = None) -> str:
        attrs = []
        color, back = _css_color(color), _css_color(back)
        if color:
            attrs.append(f'color="{color}"')
        if back:
            attrs.append(f'backColor="{back}"')
        if size:
            attrs.append(f'size="{size:g}"')
        if face and face in FONT_FAMILY:
            attrs.append(f'face="{PDF_FAMILIES[FONT_FAMILY[face]][0]}"')
        return f"<font {' '.join(attrs)}>" if attrs else ""

    def _open(self, tag: str, openings: list[str]) -> None:
        closings = []
        for opening in openings:
            if not opening:
                continue
            if not self.plain:
                self.out.append(opening)
            closings.insert(0, "</" + opening[1:].split(" ", 1)[0].rstrip(">") + ">")
        self.stack.append((tag, closings))

    def _style_openings(self, color=None, size=None, face=None, bold=False, italic=False, underline=False, strike=False,
                        back=None) -> list[str]:
        openings = [self._font_tag(color, size, face, back)]
        openings += ["<b>"] if bold else []
        openings += ["<i>"] if italic else []
        openings += ["<u>"] if underline else []
        openings += ["<strike>"] if strike else []
        return openings

    # ---- parser callbacks
    def start(self, tag: str, attrs: list[tuple[str, str | None]], void: bool = False) -> None:
        tag = tag.lower()
        values = {key.lower(): (value or "") for key, value in attrs}
        if tag in ("script", "style") and not (tag == "style" and self.styled):
            if not void:
                self.skip += 1
                self.stack.append((tag, []))
            return
        if tag == "br":
            self.out.append("\n" if self.plain else "<br/>")
            return
        if tag in ("hr",):
            self._break()
            return
        if void:
            return
        openings: list[str] = []
        if tag in ("b", "strong"):
            openings = ["<b>"]
        elif tag in ("i", "em", "cite"):
            openings = ["<i>"]
        elif tag in ("u", "ins"):
            openings = ["<u>"]
        elif tag == "mark":
            openings = [self._font_tag(back=values.get("color") or "#ffff00")]
        elif tag in ("s", "strike", "del"):
            openings = ["<strike>"]
        elif tag in ("sup", "sub"):
            openings = ["<super>" if tag == "sup" else "<sub>"]
        elif tag in _HEADING_SIZE:
            self._break()
            openings = [self._font_tag(size=max(4.0, min(96.0, self.base_size * _HEADING_SIZE[tag]))), "<b>"]
        elif tag in _BLOCK_TAGS:
            self._break()
            if tag in ("ul", "ol"):
                self.lists.append([tag, 0])
        elif tag == "li":
            self._break()
            if self.lists and self.lists[-1][0] == "ol":
                self.lists[-1][1] += 1
                self.data(f"{self.lists[-1][1]}. ")
            else:
                self.data("• ")
        elif tag in ("td", "th"):
            if self.out and self.out[-1] not in ("<br/>", "\n"):
                self.data("  ")
        elif tag == "font":
            size = values.get("size", "")
            points = _HTML_FONT_SIZES.get(size.strip()) if size.strip() in _HTML_FONT_SIZES else _css_size(size, self.base_size)
            openings = [self._font_tag(values.get("color"), points, values.get("face"))]
        elif tag == "span" or tag == "style":
            if tag == "style":
                truthy = lambda name: values.get(name.lower(), "").lower() == "true"  # noqa: E731
                openings = self._style_openings(
                    values.get("forecolor"), _css_size(values.get("size", ""), self.base_size) if values.get("size") else None,
                    values.get("fontname"), truthy("isBold"), truthy("isItalic"), truthy("isUnderline"), truthy("isStrikeThrough"),
                    values.get("backcolor"),
                )
            else:
                css = {}
                for rule in values.get("style", "").split(";"):
                    if ":" in rule:
                        key, value = rule.split(":", 1)
                        css[key.strip().lower()] = value.strip()
                face = css.get("font-family", "").split(",")[0].strip().strip("'\"")
                decoration = css.get("text-decoration", "")
                openings = self._style_openings(
                    css.get("color"), _css_size(css.get("font-size", ""), self.base_size) if css.get("font-size") else None, face,
                    css.get("font-weight", "") in ("bold", "bolder", "600", "700", "800", "900"), css.get("font-style") == "italic",
                    "underline" in decoration, "line-through" in decoration, css.get("background-color"),
                )
        self._open(tag, openings)

    def end(self, tag: str) -> None:
        tag = tag.lower()
        if not any(item[0] == tag for item in self.stack):
            return
        while self.stack:
            name, closings = self.stack.pop()
            if name in ("script", "style") and (name != "style" or not self.styled):
                self.skip = max(0, self.skip - 1)
            if not self.plain:
                self.out.extend(closings)
            if name in ("ul", "ol") and self.lists:
                self.lists.pop()
            if name in _BLOCK_TAGS or name in _HEADING_SIZE:
                self._break()
            if name == tag:
                break

    def data(self, text: str) -> None:
        if self.skip:
            return
        if not self.plain:
            text = re.sub(r"[\r\n\t ]+", " ", text)
            self.out.append(_xml_escape(text))
        else:
            self.out.append(re.sub(r"[\r\n\t ]+", " ", text))

    def convert(self, source: str) -> str:
        self.parser.feed(source)
        self.parser.close()
        while self.stack:
            _name, closings = self.stack.pop()
            if not self.plain:
                self.out.extend(closings)
        result = "".join(self.out)
        if self.plain:
            lines = [line.strip() for line in result.split("\n")]
            return "\n".join(lines).strip("\n")
        return re.sub(r"^(<br/>)+|(<br/>)+$", "", result)


def markup_to_paragraph(text: Any, markup: str, base_size: float = 10) -> str:
    """ReportLab paragraph markup for a text in the given markup mode (plain text is escaped)."""
    source = "" if text is None else str(text)
    if markup not in ("html", "styled"):
        return "<br/>".join(_xml_escape(line) for line in source.split("\n"))
    return _MarkupParser(base_size, markup == "styled", plain=False).convert(source)


def markup_to_text(text: Any, markup: str) -> str:
    """Plain text of an HTML/styled value, for Excel and CSV (tags removed, entities decoded, line breaks kept)."""
    source = "" if text is None else str(text)
    if markup not in ("html", "styled"):
        return source
    return _MarkupParser(10, markup == "styled", plain=True).convert(source)
