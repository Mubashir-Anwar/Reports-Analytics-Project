"""Make the PDF copies of the documentation (docs/pdf/): one PDF per Markdown document, and one handbook with all.

    python tools/docs_to_pdf.py            # writes docs/pdf/*.pdf
    python tools/docs_to_pdf.py --out DIR

Each PDF has a cover, a table of contents, a header with the document's name and page numbers. The Markdown read
here is the subset the documents use: headings, paragraphs, nested lists, tables, code blocks, quotes, rules, and
**bold**, *italic*, `code` and [links](...) inside text. Uses reportlab (already a dependency of the service).

Fonts: Segoe UI / Consolas / Segoe UI Symbol on Windows, DejaVu on Linux, otherwise the PDF base fonts (then a few
symbols such as ✓ may show as a box). Rebuild the PDFs whenever a document changes.
"""
from __future__ import annotations

import argparse
import atexit
import re
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Frame,
    Image,
    KeepTogether,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Preformatted,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.flowables import HRFlowable
from reportlab.platypus.tableofcontents import TableOfContents

ROOT = Path(__file__).resolve().parents[1]

# The documents, in the order of the handbook: (file, title, one line on who it is for)
DOCS = [
    ("docs/USER_GUIDE.md", "User guide", "What Analysis does, where and why: every part, for the people who use it"),
    ("docs/COMPLETE_GUIDE.md", "Complete guide", "Every part, screen by screen, and the features that are easy to miss"),
    ("docs/TECHNICAL_GUIDE.md", "Technical guide", "Each part defined: code, API, storage and rights"),
    ("README.md", "Overview", "The product, the quick start and the project layout"),
    ("README_roman_urdu.md", "Overview (Roman Urdu)", "The same overview in Roman Urdu"),
    ("ARCHITECTURE.md", "Architecture", "The layers, the rules for new code and the details of each area"),
    ("DEPLOYMENT.md", "Deployment", "Settings, security, storage, several instances, API keys, embedding"),
    ("docs/KUBERNETES.md", "Kubernetes", "Running Analysis on Kubernetes: image, storage, secrets, scaling, upgrades"),
    ("docs/CI_CD.md", "Checks and releases", "What is checked on every change, and how to publish a release"),
    ("docs/SETTINGS.md", "Settings", "Every setting and its default"),
    ("TESTING.md", "Testing by hand", "Testing the product step by step"),
    ("docs/TESTING.md", "Running the tests", "The automated tests: unit, database, browser, and how to run them"),
    ("docs/TEST_SCENARIOS.md", "Test scenarios", "Every situation the product must handle, what has to happen, and what checks it"),
    ("docs/SECURITY_TESTING.md", "Security testing", "How the security of the service is checked"),
    ("docs/MULTI_SOURCE.md", "Several data sources", "Reports and dashboards over more than one data source"),
    ("docs/MORE_DATA_SOURCES.md", "More data sources", "The other kinds of data source and how to add them"),
    ("docs/AUTOMATIONS.md", "Automations", "Signed webhooks to other tools when something happens"),
    ("docs/FLOWS.md", "Flows", "Steps in a row: run a report, check a value, send, call a webhook"),
    ("docs/ASK_AI_AND_MCP.md", "Ask AI and MCP", "The assistant on a local model, with rights, and MCP both ways"),
    ("docs/AI_AND_DATA_ACCESS.md", "AI and data access", "For administrators: who the assistant may read for, what goes to the model, the audit chain"),
    ("docs/ANALYTICS_BENCHMARK.md", "Analytics benchmark", "Measured speed by dataset size, many people at once, data freshness"),
    ("docs/LOOK_AND_SHORTCUTS.md", "Look and shortcuts", "The look of the pages and every keyboard shortcut"),
    ("docs/TABS_FULLSCREEN_BULK_USERS.md", "Tabs, full screen, bulk users", "Closing tabs, full-screen dashboards, many users at once"),
    ("docs/ARCHITECTURE_LOAD_AND_TOKENS.md", "Tokens, data and server load",
     "Access and refresh tokens, where data is kept, and how the server keeps standing under load (with a crash test)"),
]

INK, MUTED, LINE, SOFT, ACCENT, CODE_BG = (colors.HexColor(c) for c in ("#0f1b2d", "#5b6577", "#d5dbe5", "#f1f4f9", "#4f46e5", "#f4f6fa"))


# ---------------------------------------------------------------- fonts
def _font(name: str, *paths: str) -> bool:
    for path in paths:
        if Path(path).is_file():
            pdfmetrics.registerFont(TTFont(name, path))
            return True
    return False


def load_fonts() -> dict[str, str]:
    win, deja = "C:/Windows/Fonts/", "/usr/share/fonts/truetype/dejavu/"
    if _font("Body", win + "segoeui.ttf", deja + "DejaVuSans.ttf") and _font("Body-Bold", win + "segoeuib.ttf", deja + "DejaVuSans-Bold.ttf"):
        _font("Body-Italic", win + "segoeuii.ttf", deja + "DejaVuSans-Oblique.ttf") or pdfmetrics.registerFont(TTFont("Body-Italic", win + "segoeui.ttf"))
        _font("Body-BoldItalic", win + "segoeuiz.ttf", deja + "DejaVuSans-BoldOblique.ttf") or pdfmetrics.registerFont(TTFont("Body-BoldItalic", win + "segoeuib.ttf"))
        pdfmetrics.registerFontFamily("Body", normal="Body", bold="Body-Bold", italic="Body-Italic", boldItalic="Body-BoldItalic")
        body = "Body"
    else:
        body = "Helvetica"
    mono = "Mono" if _font("Mono", win + "consola.ttf", deja + "DejaVuSansMono.ttf") else "Courier"
    symbol = "Symbol2" if _font("Symbol2", win + "seguisym.ttf", deja + "DejaVuSans.ttf") else ""
    return {"body": body, "bold": "Body-Bold" if body == "Body" else "Helvetica-Bold", "mono": mono, "symbol": symbol}


class Glyphs:
    """Wraps characters the body font lacks in the symbol font (✓, ◎, ⛃, ✦ …)."""

    def __init__(self, fonts: dict[str, str]):
        self.symbol = fonts["symbol"]
        self.have: dict[str, set[int]] = {}
        for key in ("body", "mono", "symbol"):
            name = fonts[key]
            try:
                self.have[name] = set(pdfmetrics.getFont(name).face.charToGlyph)
            except AttributeError:
                self.have[name] = set(range(32, 256))
        self.fonts = fonts

    SAME = str.maketrans({"＋": "+", "⤓": "↓", "⤒": "↑"})       # no font here has these: a plain look-alike

    def fix(self, text: str, font: str) -> str:
        text = text.translate(self.SAME)
        if not self.symbol:
            return text
        have, sym = self.have.get(font, set()), self.have.get(self.symbol, set())
        out = []
        for ch in text:
            code = ord(ch)
            if code < 128 or code in have or code not in sym:
                out.append(ch)
            else:
                out.append(f'<font name="{self.symbol}">{ch}</font>')
        return "".join(out)


# ---------------------------------------------------------------- styles
def make_styles(f: dict[str, str]) -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("body", fontName=f["body"], fontSize=10, leading=14.5, textColor=INK, spaceAfter=6, alignment=TA_LEFT)
    s = {
        "body": base,
        "h1": ParagraphStyle("h1", parent=base, fontName=f["bold"], fontSize=20, leading=25, spaceBefore=10, spaceAfter=10, textColor=INK),
        "h2": ParagraphStyle("h2", parent=base, fontName=f["bold"], fontSize=15, leading=19, spaceBefore=14, spaceAfter=6, textColor=ACCENT),
        "h3": ParagraphStyle("h3", parent=base, fontName=f["bold"], fontSize=12, leading=16, spaceBefore=10, spaceAfter=4),
        "h4": ParagraphStyle("h4", parent=base, fontName=f["bold"], fontSize=10.5, leading=14, spaceBefore=8, spaceAfter=3, textColor=MUTED),
        "cell": ParagraphStyle("cell", parent=base, fontSize=8.6, leading=11.5, spaceAfter=0),
        "head": ParagraphStyle("head", parent=base, fontName=f["bold"], fontSize=8.6, leading=11.5, spaceAfter=0, textColor=colors.white),
        "code": ParagraphStyle("code", fontName=f["mono"], fontSize=8, leading=10.6, textColor=INK),
        "quote": ParagraphStyle("quote", parent=base, textColor=MUTED, leftIndent=10),
        "caption": ParagraphStyle("caption", parent=base, fontSize=8.6, leading=12, textColor=MUTED, spaceBefore=4, spaceAfter=0),
        "cover_t": ParagraphStyle("cover_t", parent=base, fontName=f["bold"], fontSize=34, leading=40, textColor=colors.white),
        "cover_s": ParagraphStyle("cover_s", parent=base, fontSize=13, leading=18, textColor=colors.HexColor("#c9d2e3")),
        "cover_k": ParagraphStyle("cover_k", parent=base, fontName=f["bold"], fontSize=10, leading=14, textColor=colors.HexColor("#22d3ee")),
        "toc_h": ParagraphStyle("toc_h", parent=base, fontName=f["bold"], fontSize=18, leading=24, spaceAfter=12),
    }
    for level in range(1, 5):
        s[f"li{level}"] = ParagraphStyle(f"li{level}", parent=base, leftIndent=14 * level, bulletIndent=14 * level - 10, spaceAfter=2.5)
    return s


# ---------------------------------------------------------------- inline Markdown → reportlab markup
INLINE = re.compile(r"(`[^`]+`)|\*\*(.+?)\*\*|(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)|\[([^\]]+)\]\(([^)]+)\)")


def inline(text: str, f: dict[str, str], glyphs: Glyphs) -> str:
    out, at = [], 0
    for m in INLINE.finditer(text):
        out.append(glyphs.fix(escape(text[at:m.start()]), f["body"]))
        if m.group(1):
            code = glyphs.fix(escape(m.group(1)[1:-1]), f["mono"])
            out.append(f'<font name="{f["mono"]}" size="8.6" color="#9f1239">{code}</font>')
        elif m.group(2) is not None:
            out.append(f"<b>{inline(m.group(2), f, glyphs)}</b>")
        elif m.group(3) is not None:
            out.append(f"<i>{inline(m.group(3), f, glyphs)}</i>")
        else:
            label, href = m.group(4), m.group(5)
            shown = inline(label, f, glyphs)
            if href.startswith(("http://", "https://")):
                out.append(f'<a href="{escape(href)}" color="#4f46e5"><u>{shown}</u></a>')
            else:
                out.append(f'<font color="#4f46e5">{shown}</font>')
        at = m.end()
    out.append(glyphs.fix(escape(text[at:]), f["body"]))
    return "".join(out)


# ---------------------------------------------------------------- block Markdown → flowables
class Heading(Paragraph):
    """A heading that goes into the table of contents (and the PDF outline)."""

    def __init__(self, text: str, style: ParagraphStyle, level: int, plain: str, key: str):
        super().__init__(f'<a name="{key}"/>{text}', style)
        self.toc_level, self.plain, self.key = level, plain, key


def blocks(md: str, s: dict, f: dict, glyphs: Glyphs, prefix: str, top_level: int, base_dir: Path = ROOT) -> list:
    lines = md.replace("\r\n", "\n").split("\n")
    flow: list = []
    para: list[str] = []
    i = 0
    count = [0]

    def flush():
        if para:
            flow.append(Paragraph(inline(" ".join(x.strip() for x in para), f, glyphs), s["body"]))
            para.clear()

    def heading(level: int, text: str):
        count[0] += 1
        plain = re.sub(r"[*`]", "", re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text))
        style = s[f"h{min(level, 4)}"]
        h = Heading(inline(text, f, glyphs), style, top_level + level - 1, plain, f"{prefix}-{count[0]}")
        flow.append(CondPageBreak(60 * mm if level <= 2 else 30 * mm))
        flow.append(h)

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i].rstrip())
                i += 1
            i += 1
            text = "\n".join(code)
            wrapped = []
            for row in text.split("\n"):
                while len(row) > 110:
                    wrapped.append(row[:110])
                    row = "  " + row[110:]
                wrapped.append(row)
            for at in range(0, len(wrapped), 55):              # a long block goes on over several pages
                box = Table([[Preformatted("\n".join(wrapped[at:at + 55]), s["code"])]], colWidths=["100%"])
                box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), CODE_BG), ("BOX", (0, 0), (-1, -1), 0.6, LINE),
                                         ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                                         ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
                flow.append(box)
            flow.append(Spacer(1, 6))
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush()
            heading(len(m.group(1)), m.group(2).strip())
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            flush()
            flow.append(HRFlowable(width="100%", thickness=0.6, color=LINE, spaceBefore=6, spaceAfter=8))
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            flush()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                if not re.match(r"^\|?\s*:?-{2,}", lines[i].strip()):
                    cells = re.split(r"(?<!\\)\|", lines[i].strip().strip("|"))
                    rows.append([c.strip().replace("\\|", "|") for c in cells])
                i += 1
            made = make_table(rows, s, f, glyphs)
            flow.extend(made if isinstance(made, list) else [made])
            continue
        im = re.match(r"^!\[([^\]]*)\]\(([^)\s]+)\)$", stripped)
        if im:
            flush()
            flow.extend(picture((base_dir / im.group(2)).resolve(), im.group(1), s, f, glyphs))
            i += 1
            continue
        if stripped.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            box = Table([[Paragraph(inline(" ".join(quote), f, glyphs), s["quote"])]], colWidths=["100%"])
            box.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 2.5, ACCENT), ("BACKGROUND", (0, 0), (-1, -1), SOFT),
                                     ("LEFTPADDING", (0, 0), (-1, -1), 8)]))
            flow.extend([box, Spacer(1, 6)])
            continue
        lm = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", line)
        if lm:
            flush()
            items = []
            while i < len(lines):
                lm = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", lines[i])
                if lm:
                    items.append([len(lm.group(1).expandtabs(4)), lm.group(2), lm.group(3)])
                elif lines[i].strip() and items and (lines[i].startswith("  ") or lines[i].startswith("\t")):
                    items[-1][2] += " " + lines[i].strip()       # a wrapped line of the same item
                else:
                    break
                i += 1
            indents = sorted({it[0] for it in items})
            for indent, mark, text in items:
                level = min(indents.index(indent) + 1, 4)
                bullet = mark if mark[0].isdigit() else ("•" if level == 1 else "◦" if level == 2 else "▪")
                flow.append(Paragraph(inline(text, f, glyphs), s[f"li{level}"], bulletText=glyphs.fix(bullet, f["body"]) if bullet in "◦▪" else bullet))
            flow.append(Spacer(1, 4))
            continue
        if not stripped:
            flush()
            i += 1
            continue
        if re.match(r"^<[^>]+>", stripped):                   # raw HTML in Markdown (rare): skip the tag line
            i += 1
            continue
        para.append(line)
        i += 1
    flush()
    return flow


def make_table(rows: list[list[str]], s: dict, f: dict, glyphs: Glyphs) -> Table:
    width = A4[0] - 40 * mm
    n = max(len(r) for r in rows)
    rows = [r + [""] * (n - len(r)) for r in rows]
    # column widths by the length of their text, within limits
    lengths = [max(min(len(r[c]), 70) for r in rows) + 4 for c in range(n)]
    total = sum(lengths)
    widths = [max(width * x / total, 18 * mm) for x in lengths]
    scale = width / sum(widths)
    widths = [w * scale for w in widths]
    data = [[Paragraph(inline(c, f, glyphs), s["head" if r == 0 else "cell"]) for c in row] for r, row in enumerate(rows)]
    table = Table(data, colWidths=widths, repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), INK), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("GRID", (0, 0), (-1, -1), 0.4, LINE), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
             ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]
    style += [("BACKGROUND", (0, r), (-1, r), SOFT) for r in range(2, len(rows), 2)]
    table.setStyle(TableStyle(style))
    return KeepTogether([table, Spacer(1, 8)]) if len(rows) <= 8 else [table, Spacer(1, 8)]


SMALL = Path(tempfile.mkdtemp(prefix="docs_to_pdf_"))          # pictures at print size; removed when the tool ends
atexit.register(shutil.rmtree, SMALL, ignore_errors=True)
PRINT_WIDTH = 1100                                            # pixels across the page: sharp on paper (160 dpi), small in the file


def print_size(path: Path) -> Path:
    """A smaller copy of a screenshot: the documents hold sixty of them, and the PDFs live in the repository."""
    from PIL import Image as Photo  # noqa: PLC0415
    small = SMALL / f"{path.stem}.jpg"
    if not small.is_file():
        with Photo.open(path) as photo:
            if photo.width <= PRINT_WIDTH:
                return path
            photo.convert("RGB").resize((PRINT_WIDTH, round(photo.height * PRINT_WIDTH / photo.width)), Photo.LANCZOS).save(small, quality=72, optimize=True)
    return small


def picture(path: Path, caption: str, s: dict, f: dict, glyphs: Glyphs) -> list:
    """An image at the text width (or smaller), with its caption under it, kept on one page."""
    if not path.is_file():
        return [Paragraph(f'<font color="#9f1239">[missing picture: {escape(path.name)}]</font>', s["body"])]
    from reportlab.lib.utils import ImageReader  # noqa: PLC0415
    w, h = ImageReader(str(path)).getSize()
    path = print_size(path)
    width = min(A4[0] - 40 * mm, w * 0.75)                            # never blown up beyond 96 dpi
    height = width * h / w
    if height > 150 * mm:
        height, width = 150 * mm, 150 * mm * w / h
    img = Image(str(path), width=width, height=height)
    framed = Table([[img]], colWidths=[width + 2])
    framed.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, INK), ("LEFTPADDING", (0, 0), (-1, -1), 1), ("RIGHTPADDING", (0, 0), (-1, -1), 1),
                                ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    out = [Spacer(1, 4), framed]
    if caption:
        out.append(Paragraph(f'<i>{inline(caption, f, glyphs)}</i>', s["caption"]))
    return [KeepTogether(out), Spacer(1, 8)]


# ---------------------------------------------------------------- the document
class Doc(BaseDocTemplate):
    def __init__(self, path: Path, title: str, fonts: dict[str, str]):
        super().__init__(str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=22 * mm, bottomMargin=18 * mm,
                         title=title, author="Analysis", subject=title, creator="tools/docs_to_pdf.py")
        self.fonts, self.doc_title = fonts, title
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        self.addPageTemplates([PageTemplate("cover", [frame], onPage=self.cover), PageTemplate("page", [frame], onPage=self.page)])

    def cover(self, canvas, _doc):
        w, h = A4
        canvas.saveState()
        canvas.setFillColor(INK)
        canvas.rect(0, 0, w, h, stroke=0, fill=1)
        # the pixel mark: three bars, PixelFX style
        for n, (bh, col) in enumerate([(18, "#22d3ee"), (30, "#818cf8"), (44, "#4f46e5")]):
            canvas.setFillColor(colors.HexColor(col))
            canvas.rect(20 * mm + n * 7 * mm, h - 40 * mm, 5 * mm, bh * mm / 4, stroke=0, fill=1)
        canvas.setFillColor(colors.HexColor("#4f46e5"))
        canvas.rect(0, 0, w, 6 * mm, stroke=0, fill=1)
        canvas.restoreState()

    def page(self, canvas, doc):
        w, h = A4
        canvas.saveState()
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.5)
        canvas.line(20 * mm, h - 14 * mm, w - 20 * mm, h - 14 * mm)
        canvas.setFont(self.fonts["bold"], 8)
        canvas.setFillColor(ACCENT)
        canvas.drawString(20 * mm, h - 11.5 * mm, "Analysis")
        canvas.setFont(self.fonts["body"], 8)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(w - 20 * mm, h - 11.5 * mm, self.doc_title)
        canvas.drawString(20 * mm, 10 * mm, f"© {date.today().year} Analysis · {date.today():%d %B %Y}")
        canvas.drawRightString(w - 20 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    def beforeDocument(self):
        self._outline = -1                                   # the last outline level (a new build starts again)

    def afterFlowable(self, flowable):
        if isinstance(flowable, Heading) and flowable.toc_level <= 2:
            level = max(0, min(flowable.toc_level, self._outline + 1))   # the outline may not skip a level
            self._outline = level
            self.notify("TOCEntry", (level, flowable.plain, self.page, flowable.key))
            self.canv.bookmarkPage(flowable.key)
            self.canv.addOutlineEntry(flowable.plain, flowable.key, level=level, closed=level > 0)


def cover(s: dict, kicker: str, title: str, subtitle: str, extra: list[str]) -> list:
    out = [Spacer(1, 70 * mm), Paragraph(kicker.upper(), s["cover_k"]), Spacer(1, 4 * mm),
           Paragraph(escape(title), s["cover_t"]), Spacer(1, 6 * mm), Paragraph(escape(subtitle), s["cover_s"]), Spacer(1, 14 * mm)]
    out += [Paragraph(escape(line), s["cover_s"]) for line in extra]
    return out


def toc(s: dict, f: dict) -> list:
    t = TableOfContents()
    t.levelStyles = [ParagraphStyle("t0", fontName=f["bold"], fontSize=10.5, leading=15, leftIndent=0, spaceBefore=5, textColor=INK),
                     ParagraphStyle("t1", fontName=f["body"], fontSize=9.2, leading=12.5, leftIndent=12, textColor=INK),
                     ParagraphStyle("t2", fontName=f["body"], fontSize=8.6, leading=11.5, leftIndent=24, textColor=MUTED)]
    t.dotsMinLevel = 0
    return [Paragraph("Contents", s["toc_h"]), t]


def strip_first_title(md: str) -> str:
    """The cover shows the title; drop the document's own first # heading."""
    return re.sub(r"\A\s*#\s+[^\n]*\n", "", md, count=1)


def build_one(src: Path, title: str, about: str, out: Path, fonts, s, glyphs) -> None:
    doc = Doc(out, title, fonts)
    story = cover(s, "Analysis documentation", title, about, [f"Source: {src.relative_to(ROOT).as_posix()}", f"{date.today():%d %B %Y}"])
    story += [NextPageTemplate("page"), PageBreak()] + toc(s, fonts) + [PageBreak()]
    story += blocks(strip_first_title(src.read_text(encoding="utf-8")), s, fonts, glyphs, src.stem, -1, src.parent)   # ## → level 0
    doc.multiBuild(story)


def build_handbook(items: list[tuple[Path, str, str]], out: Path, fonts, s, glyphs) -> None:
    doc = Doc(out, "Handbook", fonts)
    story = cover(s, "Analysis documentation", "The complete handbook",
                  "Every guide in one book: for the people who use the product, build it and run it.",
                  [f"{len(items)} documents", f"{date.today():%d %B %Y}"])
    story += [NextPageTemplate("page"), PageBreak()] + toc(s, fonts)
    for n, (src, title, about) in enumerate(items, 1):
        story.append(PageBreak())
        story.append(Heading(f"{n}. {escape(title)}", s["h1"], 0, f"{n}. {title}", f"doc{n}"))
        story.append(Paragraph(f'<font color="#5b6577">{escape(about)} · {src.relative_to(ROOT).as_posix()}</font>', s["body"]))
        story.append(HRFlowable(width="100%", thickness=1.2, color=ACCENT, spaceBefore=2, spaceAfter=10))
        story += blocks(strip_first_title(src.read_text(encoding="utf-8")), s, fonts, glyphs, f"d{n}", 0, src.parent)   # ## → level 1
    doc.multiBuild(story)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", default=str(ROOT / "docs" / "pdf"))
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    fonts = load_fonts()
    styles = make_styles(fonts)
    glyphs = Glyphs(fonts)
    items = []
    for rel, title, about in DOCS:
        src = ROOT / rel
        if not src.is_file():
            print(f"skipped (missing): {rel}")
            continue
        name = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")
        target = out / f"Analysis_{name}.pdf"
        build_one(src, title, about, target, fonts, styles, glyphs)
        items.append((src, title, about))
        print(f"{target.relative_to(ROOT).as_posix()}")
    hand = out / "Analysis_Handbook.pdf"
    build_handbook(items, hand, fonts, styles, glyphs)
    print(hand.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main())
