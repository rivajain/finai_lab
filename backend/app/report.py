"""PDF research reports: equity report (Q&A, valuation, scenario, Monte Carlo, ESG) and ESG report.

The AI's Markdown is rendered properly (headings, bullets, tables, bold), every [SOURCE n] citation
becomes a numbered link to a Sources appendix that names the exact document, filing date and
passage, and numbers are formatted for reading rather than printed raw.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Frame, HRFlowable, KeepTogether, PageTemplate,
                                Paragraph, Spacer, Table, TableStyle)

INK = colors.HexColor("#111827")
MUTED = colors.HexColor("#6b7280")
RULE = colors.HexColor("#e5e7eb")
ACCENT = colors.HexColor("#be123c")
ACCENT_SOFT = colors.HexColor("#fff1f2")
BAND = colors.HexColor("#0b0b0f")
ZEBRA = colors.HexColor("#f9fafb")
GOOD = colors.HexColor("#047857")

PAGE_W, PAGE_H = A4
MARGIN = 16 * mm
WIDTH = PAGE_W - 2 * MARGIN


# ---------------------------------------------------------------- fonts

def _register_fonts() -> Tuple[str, str, bool]:
    """A Unicode TrueType family if the machine has one (≈, −, Δ, β…), else Helvetica + transliteration."""
    candidates = [
        ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
         "/System/Library/Fonts/Supplemental/Arial Italic.ttf", "/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf"),
        ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/ariali.ttf", "C:/Windows/Fonts/arialbi.ttf"),
    ]
    for regular, bold, italic, bold_italic in candidates:
        if all(os.path.exists(p) for p in (regular, bold, italic, bold_italic)):
            try:
                pdfmetrics.registerFont(TTFont("Body", regular))
                pdfmetrics.registerFont(TTFont("Body-Bold", bold))
                pdfmetrics.registerFont(TTFont("Body-Italic", italic))
                pdfmetrics.registerFont(TTFont("Body-BoldItalic", bold_italic))
                pdfmetrics.registerFontFamily("Body", normal="Body", bold="Body-Bold", italic="Body-Italic", boldItalic="Body-BoldItalic")
                return "Body", "Body-Bold", True
            except Exception:
                pass
    return "Helvetica", "Helvetica-Bold", False


FONT, FONT_BOLD, UNICODE = _register_fonts()

# Characters that even Arial/DejaVu may lack, or that Helvetica (cp1252) certainly lacks.
_TRANSLIT = {"\u2011": "-", "\u2010": "-", "\u2212": "-", "\u2009": " ", "\u202f": " ", "\u200b": "", "\u2248": "~", "\u2264": "<=",
             "\u2265": ">=", "\u2192": "->", "\u2190": "<-", "\u2194": "<->", "\u0394": "Delta ", "\u03b2": "beta", "\u03c3": "sigma",
             "\u03bc": "mu", "\u221a": "sqrt", "\u2713": "v", "\u2714": "v", "\u2717": "x", "\u2605": "*", "\u2192\ufe0f": "->"}


def clean(text: Any) -> str:
    """Text safe for the PDF fonts: typographic characters transliterated when no Unicode font is available, emoji dropped."""
    s = "" if text is None else str(text)
    for k, v in _TRANSLIT.items():
        if k in s and (not UNICODE or k in "\u2011\u2010\u200b\u2713\u2714\u2717\u2605\u2009\u202f"):
            s = s.replace(k, v)
    if not UNICODE:
        s = s.encode("cp1252", "replace").decode("cp1252")
    # Drop emoji and other astral-plane characters no font here can draw.
    return "".join(ch for ch in s if ord(ch) < 0x10000)


# ---------------------------------------------------------------- styles

def make_styles() -> Dict[str, ParagraphStyle]:
    """Paragraph styles for every report (title band, headings, body, tables, citations, small print)."""
    base = getSampleStyleSheet()
    def st(name, **kw):
        kw.setdefault("fontName", FONT)
        kw.setdefault("textColor", INK)
        return ParagraphStyle(name, parent=base["Normal"], **kw)
    return {
        "title": st("title", fontName=FONT_BOLD, fontSize=20, leading=24, textColor=colors.white),
        "band": st("band", fontSize=9, leading=13, textColor=colors.HexColor("#d1d5db")),
        "band_b": st("band_b", fontName=FONT_BOLD, fontSize=9, leading=13, textColor=colors.white, alignment=TA_RIGHT),
        "h1": st("h1", fontName=FONT_BOLD, fontSize=13.5, leading=17, textColor=ACCENT, spaceBefore=14, spaceAfter=6),
        "h2": st("h2", fontName=FONT_BOLD, fontSize=11, leading=14.5, spaceBefore=10, spaceAfter=4),
        "h3": st("h3", fontName=FONT_BOLD, fontSize=9.8, leading=13, spaceBefore=7, spaceAfter=3),
        "body": st("body", fontSize=9.4, leading=13.6, spaceAfter=5),
        "bullet": st("bullet", fontSize=9.4, leading=13.4, leftIndent=12, bulletIndent=2, spaceAfter=2.5),
        "quote": st("quote", fontSize=9.4, leading=13.4, textColor=colors.HexColor("#374151"), leftIndent=8),
        "q": st("q", fontName=FONT_BOLD, fontSize=9.8, leading=13.6),
        "small": st("small", fontSize=7.8, leading=10.5, textColor=MUTED),
        "cell": st("cell", fontSize=8.3, leading=10.8),
        "cell_b": st("cell_b", fontName=FONT_BOLD, fontSize=8.3, leading=10.8),
        "cell_r": st("cell_r", fontSize=8.3, leading=10.8, alignment=TA_RIGHT),
        "cell_rb": st("cell_rb", fontName=FONT_BOLD, fontSize=8.3, leading=10.8, alignment=TA_RIGHT),
        "head": st("head", fontName=FONT_BOLD, fontSize=7.6, leading=10, textColor=colors.white),
        "head_r": st("head_r", fontName=FONT_BOLD, fontSize=7.6, leading=10, textColor=colors.white, alignment=TA_RIGHT),
        "tile_l": st("tile_l", fontSize=7, leading=9, textColor=MUTED),
        "tile_v": st("tile_v", fontName=FONT_BOLD, fontSize=13, leading=16),
        "tile_s": st("tile_s", fontSize=7, leading=9, textColor=MUTED),
        "src": st("src", fontSize=8.2, leading=11.2, leftIndent=18, firstLineIndent=-18, spaceBefore=4),
        "excerpt": st("excerpt", fontName=FONT, fontSize=7.4, leading=10, textColor=MUTED, leftIndent=18, spaceAfter=3),
        "caveat": st("caveat", fontSize=7.8, leading=10.8, textColor=MUTED),
    }


# ---------------------------------------------------------------- number formats

def money(v: Any, currency: str = "USD", decimals: int = 2) -> str:
    """Currency amount for the PDF, shortened with M/B/T (e.g. $478.83B); '—' when missing."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    sym = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}.get(currency or "USD", (currency or "") + " ")
    a = abs(x)
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if a >= div:
            return f"{'-' if x < 0 else ''}{sym}{a / div:,.2f}{suf}"
    return f"{'-' if x < 0 else ''}{sym}{a:,.{decimals}f}"


def pct(v: Any, d: int = 1) -> str:
    """Fraction as a percentage (0.33 -> '33.0%'); '—' when missing."""
    try:
        return f"{float(v) * 100:.{d}f}%"
    except (TypeError, ValueError):
        return "—"


def num(v: Any, d: int = 2, suffix: str = "") -> str:
    """Number with thousands separators and an optional suffix (e.g. '36.4x'); '—' when missing."""
    try:
        return f"{float(v):,.{d}f}{suffix}"
    except (TypeError, ValueError):
        return "—"


# ---------------------------------------------------------------- citations

CITE = re.compile(r"\[\s*SOURCES?\s*\d+(?:\s*(?:,|;|&|and)\s*(?:SOURCES?\s*)?\d+)*\s*\]|\(\s*SOURCES?\s*\d+(?:\s*,\s*\d+)*\s*\)|[\[(]\s*deal\s*model\s*[\])]", re.IGNORECASE)


class Sources:
    """Global numbering for the Sources appendix across every answer and the ESG section."""

    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []
        self._index: Dict[Tuple, int] = {}

    def add(self, src: Dict[str, Any]) -> int:
        key = (src.get("document_id") or src.get("title"), src.get("where"), (src.get("excerpt") or "")[:80])
        if key not in self._index:
            self.items.append(src)
            self._index[key] = len(self.items)
        return self._index[key]

    def mapper(self, local: List[Dict[str, Any]]) -> Callable[[int], Optional[int]]:
        """Local [SOURCE n] numbers of one answer -> global numbers; only cited sources are added."""
        cache: Dict[int, Optional[int]] = {}
        def to_global(n: int) -> Optional[int]:
            if n not in cache:
                cache[n] = self.add(local[n - 1]) if 1 <= n <= len(local) else None
            return cache[n]
        return to_global


def _cite_markup(match: re.Match, to_global: Optional[Callable[[int], Optional[int]]]) -> str:
    """A [SOURCE n] citation as a superscript link to its entry in the Sources appendix ([DEAL MODEL] stays as a label)."""
    if "model" in match.group(0).lower():
        return '<super><font size="6" color="#6b7280">[deal model]</font></super>'
    nums = [int(n) for n in re.findall(r"\d+", match.group(0))]
    if not to_global:
        return ""
    out = []
    for n in nums:
        g = to_global(n)
        out.append(f'<a href="#src{g}" color="#be123c">{g}</a>' if g else f"?{n}")
    return f'<super><font size="6.5" color="#be123c">[{",".join(out)}]</font></super>'


# ---------------------------------------------------------------- markdown -> flowables

def inline(md: str, to_global=None) -> str:
    """Inline Markdown to reportlab paragraph markup, with HTML escaped first."""
    text = re.sub(r"<br\s*/?>", " ", clean(md), flags=re.IGNORECASE)  # models put <br> in table cells
    cites: List[str] = []
    def keep(m):
        cites.append(_cite_markup(m, to_global))
        return f"\x00{len(cites) - 1}\x00"
    text = CITE.sub(keep, text)
    links: List[str] = []
    def keep_link(m):
        label, url = m.group(1), m.group(2)
        if not re.match(r"https?://", url):
            return label
        links.append(f'<a href="{escape(url, {chr(34): "&quot;"})}" color="#be123c">{escape(label)}</a>')
        return f"\x01{len(links) - 1}\x01"
    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", keep_link, text)
    text = escape(text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<i>\1</i>", text)
    text = re.sub(r"`([^`]+)`", r'<font name="Courier" size="8">\1</font>', text)
    text = re.sub(r"\x01(\d+)\x01", lambda m: links[int(m.group(1))], text)
    text = re.sub(r"\x00(\d+)\x00", lambda m: cites[int(m.group(1))], text)
    return text


def _table(rows: List[List[str]], styles, to_global=None, col_widths=None) -> Table:
    """A Markdown table from the AI's answer as a styled PDF table, with citations linked."""
    ncol = max(len(r) for r in rows)
    rows = [r + [""] * (ncol - len(r)) for r in rows]
    numeric = [all(re.fullmatch(r"[\s$€£¥()+\-−~≈%.,0-9xXBMTKk/]*", c or "") for c in (r[j] for r in rows[1:])) and any(c for c in (r[j] for r in rows[1:])) for j in range(ncol)]
    data = [[Paragraph(inline(c, to_global), styles["head_r" if numeric[j] and j else "head"]) for j, c in enumerate(rows[0])]]
    for r in rows[1:]:
        data.append([Paragraph(inline(c, to_global), styles["cell_r" if numeric[j] and j else "cell"]) for j, c in enumerate(r)])
    if not col_widths:
        lengths = [max(4, min(60, max(len(r[j]) for r in rows))) for j in range(ncol)]
        total = sum(lengths)
        col_widths = [WIDTH * n / total for n in lengths]
    t = Table(data, colWidths=col_widths, repeatRows=1, hAlign="LEFT")
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE), ("BOX", (0, 0), (-1, -1), 0.4, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    return t


def markdown(md: str, styles, to_global=None, heading_shift: int = 1) -> List[Any]:
    """Block Markdown (headings, paragraphs, bullets, numbered lists, tables, quotes, rules) to flowables."""
    out: List[Any] = []
    lines = clean(md or "").replace("\r", "").split("\n")
    para: List[str] = []
    def flush():
        if para:
            out.append(Paragraph(inline(" ".join(x.strip() for x in para), to_global), styles["body"]))
            para.clear()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            flush(); i += 1; continue
        if stripped.startswith("|"):
            flush()
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i].strip()); i += 1
            rows = [[c.strip() for c in r.strip("|").split("|")] for r in block]
            rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c) for c in r if c)]
            if rows:
                out += [Spacer(1, 3), _table(rows, styles, to_global), Spacer(1, 6)]
            continue
        h = re.match(r"(#{1,6})\s+(.*)", stripped)
        if h:
            flush()
            level = min(3, len(h.group(1)) + heading_shift - 1)
            out.append(Paragraph(inline(h.group(2).strip("# "), to_global), styles[("h1", "h2", "h3")[max(0, level - 1)]]))
            i += 1; continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            flush(); out.append(HRFlowable(width="100%", thickness=0.5, color=RULE, spaceBefore=4, spaceAfter=6)); i += 1; continue
        b = re.match(r"(\s*)([-*+•]|\d+[.)])\s+(.*)", line)
        if b:
            flush()
            depth = min(3, len(b.group(1).replace("\t", "    ")) // 2)
            marker = "•" if not b.group(2)[0].isdigit() else b.group(2).rstrip(")").rstrip(".") + "."
            style = ParagraphStyle("b", parent=styles["bullet"], leftIndent=12 + depth * 12, bulletIndent=2 + depth * 12)
            text = b.group(3)
            i += 1
            while i < len(lines) and lines[i].strip() and not re.match(r"\s*([-*+•]|\d+[.)])\s+|#|\|", lines[i]) and lines[i].startswith(" "):
                text += " " + lines[i].strip(); i += 1
            out.append(Paragraph(inline(text, to_global), style, bulletText=marker))
            continue
        if stripped.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip().lstrip("> ")); i += 1
            t = Table([[Paragraph(inline(" ".join(quote), to_global), styles["quote"])]], colWidths=[WIDTH])
            t.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 2, ACCENT), ("BACKGROUND", (0, 0), (-1, -1), ACCENT_SOFT),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
            out += [t, Spacer(1, 5)]
            continue
        para.append(stripped); i += 1
    flush()
    return out


# ---------------------------------------------------------------- building blocks

def band(title: str, subtitle_rows: List[Tuple[str, str]], styles) -> Table:
    """The dark title band at the top of each report: title on the left, report type, date and model on the right."""
    left = [Paragraph("FINAI RESEARCH LAB", ParagraphStyle("k", parent=styles["band"], fontName=FONT_BOLD, fontSize=7.5, textColor=colors.HexColor("#fb7185"))),
            Spacer(1, 3), Paragraph(escape(clean(title)), styles["title"])]
    right = [Paragraph(f'<font color="#9ca3af">{escape(k)}</font>&nbsp;&nbsp;{escape(clean(v))}', styles["band_b"]) for k, v in subtitle_rows]
    t = Table([[left, right]], colWidths=[WIDTH * 0.58, WIDTH * 0.42])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BAND), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 14), ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                           ("TOPPADDING", (0, 0), (-1, -1), 14), ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
                           ("LINEBELOW", (0, 0), (-1, -1), 3, ACCENT)]))
    return t


def tiles(items: List[Tuple[str, str, str]], styles, per_row: int = 4) -> Table:
    """Headline figures as a grid of tiles (label, value, note), four to a row by default."""
    cells = [[Paragraph(escape(l.upper()), styles["tile_l"]), Paragraph(escape(clean(v)), styles["tile_v"]), Paragraph(escape(clean(s)), styles["tile_s"])] for l, v, s in items]
    rows = [cells[i:i + per_row] for i in range(0, len(cells), per_row)]
    rows[-1] += [""] * (per_row - len(rows[-1]))
    t = Table(rows, colWidths=[WIDTH / per_row] * per_row)
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, RULE), ("INNERGRID", (0, 0), (-1, -1), 0.5, RULE),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 7),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 7), ("LEFTPADDING", (0, 0), (-1, -1), 8)]))
    return t


def kv_table(rows: List[Tuple[str, str]], styles, width: float, bold_rows=()) -> Table:
    """Two-column label/value table, optionally with bold rows (e.g. totals)."""
    data = [[Paragraph(escape(clean(k)), styles["cell_b" if i in bold_rows else "cell"]), Paragraph(escape(clean(v)), styles["cell_rb" if i in bold_rows else "cell_r"])] for i, (k, v) in enumerate(rows)]
    t = Table(data, colWidths=[width * 0.64, width * 0.36])
    style = [("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE), ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
             ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
    style += [("BACKGROUND", (0, i), (-1, i), ACCENT_SOFT) for i in bold_rows]
    t.setStyle(TableStyle(style))
    return t


def side_by_side(left, right, gap: float = 10) -> Table:
    """Two flowables next to each other (e.g. a chart and a table)."""
    w = (WIDTH - gap) / 2
    t = Table([[left, right]], colWidths=[w + gap / 2, w + gap / 2])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (0, -1), gap / 2),
                           ("RIGHTPADDING", (1, 0), (1, -1), 0), ("LEFTPADDING", (1, 0), (1, -1), gap / 2)]))
    return t


def _axis_style(axis):
    axis.labels.fontName = FONT
    axis.labels.fontSize = 6.5
    axis.labels.fillColor = MUTED
    axis.strokeColor = RULE


def price_chart(history: List[Dict[str, Any]], width: float, title: str) -> Optional[Drawing]:
    """Line chart of closing prices for the report; None if there is no usable history."""
    pts = [(float(h["timestamp"]), float(h["close"])) for h in history or [] if h.get("close") is not None]
    if len(pts) < 5:
        return None
    d = Drawing(width, 150)
    d.add(String(0, 140, title, fontName=FONT_BOLD, fontSize=8.5, fillColor=INK))
    lp = LinePlot()
    lp.x, lp.y, lp.width, lp.height = 30, 18, width - 40, 110
    lp.data = [pts]
    lp.lines[0].strokeColor = ACCENT
    lp.lines[0].strokeWidth = 1.4
    lo, hi = min(p[1] for p in pts), max(p[1] for p in pts)
    pad = (hi - lo) * 0.08 or 1
    lp.yValueAxis.valueMin, lp.yValueAxis.valueMax = lo - pad, hi + pad
    lp.yValueAxis.visibleGrid = True
    lp.yValueAxis.gridStrokeColor = colors.HexColor("#f0f0f0")
    lp.yValueAxis.labelTextFormat = lambda v: f"{v:,.0f}"
    lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = pts[0][0], pts[-1][0]
    span = pts[-1][0] - pts[0][0]
    lp.xValueAxis.valueSteps = [pts[0][0] + span * k / 4 for k in range(5)]
    lp.xValueAxis.labelTextFormat = lambda v: datetime.fromtimestamp(v, timezone.utc).strftime("%b %y")
    _axis_style(lp.xValueAxis); _axis_style(lp.yValueAxis)
    d.add(lp)
    return d


def bar_chart(rows: List[Dict[str, Any]], width: float, title: str, currency: str) -> Optional[Drawing]:
    """Revenue and net income by fiscal year as grouped bars; None if there is no data."""
    rows = [r for r in rows or [] if r.get("revenue") is not None][-6:]
    if len(rows) < 2:
        return None
    d = Drawing(width, 150)
    d.add(String(0, 140, title, fontName=FONT_BOLD, fontSize=8.5, fillColor=INK))
    bc = VerticalBarChart()
    bc.x, bc.y, bc.width, bc.height = 34, 18, width - 44, 100
    scale = 1e9
    bc.data = [[r["revenue"] / scale for r in rows], [(r.get("net_income") or 0) / scale for r in rows]]
    bc.categoryAxis.categoryNames = [str(r.get("year")) for r in rows]
    bc.bars[0].fillColor = ACCENT
    bc.bars[1].fillColor = colors.HexColor("#9ca3af")
    bc.bars.strokeColor = None
    bc.barSpacing, bc.groupSpacing = 1.5, 8
    bc.valueAxis.valueMin = 0
    bc.valueAxis.visibleGrid = True
    bc.valueAxis.gridStrokeColor = colors.HexColor("#f0f0f0")
    bc.valueAxis.labelTextFormat = lambda v: f"{v:,.0f}B"
    _axis_style(bc.valueAxis); _axis_style(bc.categoryAxis)
    d.add(bc)
    d.add(String(0, 127, "■ Revenue", fontName=FONT, fontSize=7, fillColor=ACCENT))
    d.add(String(50, 127, "■ Net income", fontName=FONT, fontSize=7, fillColor=colors.HexColor("#6b7280")))
    return d


def section(title: str, styles) -> List[Any]:
    """A section heading with a rule beneath it."""
    return [CondPageBreak(60 * mm), Paragraph(escape(title), styles["h1"]), HRFlowable(width="100%", thickness=0.6, color=RULE, spaceAfter=6)]


def sources_appendix(src: Sources, styles) -> List[Any]:
    """The numbered Sources appendix: every cited passage with its document, filing date, location and a link to the passage."""
    out = section("Sources", styles)
    if not src.items:
        return out + [Paragraph("No document passages were cited.", styles["small"])]
    out.append(Paragraph("Each number matches a citation in the text. Links open the filing at the quoted passage in Chrome, Edge and Safari; other browsers open the document.", styles["small"]))
    for n, s in enumerate(src.items, 1):
        bits = [f'<a name="src{n}"/><b>[{n}]</b>&nbsp; <b>{escape(clean(s.get("title") or s.get("filename") or "Document"))}</b>']
        meta = [x for x in (f"filed {s['filing_date']}" if s.get("filing_date") else None, s.get("where"), s.get("source")) if x]
        if meta:
            bits.append(escape(" · ".join(meta)))
        link = s.get("link") or s.get("url")
        if link:
            bits.append(f'<a href="{escape(link, {chr(34): "&quot;"})}" color="#be123c">Open passage</a>')
        out.append(Paragraph(" · ".join(bits), styles["src"]))
        if s.get("excerpt"):
            out.append(Paragraph("“" + escape(clean(s["excerpt"][:320])) + "…”", styles["excerpt"]))
    return out


class _Doc(BaseDocTemplate):
    def __init__(self, buf, label: str):
        super().__init__(buf, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN + 4 * mm, bottomMargin=MARGIN,
                         title=label, author="FinAI Research Lab")
        self.label = label
        frame = Frame(MARGIN, MARGIN, WIDTH, PAGE_H - 2 * MARGIN - 4 * mm, id="body", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        self.addPageTemplates([PageTemplate(id="page", frames=[frame], onPage=self._decorate)])

    def _decorate(self, canvas, doc):
        canvas.saveState()
        canvas.setFont(FONT, 7)
        canvas.setFillColor(MUTED)
        if doc.page > 1:
            canvas.drawString(MARGIN, PAGE_H - MARGIN + 2, self.label)
            canvas.setStrokeColor(RULE); canvas.setLineWidth(0.4)
            canvas.line(MARGIN, PAGE_H - MARGIN, PAGE_W - MARGIN, PAGE_H - MARGIN)
        canvas.drawString(MARGIN, MARGIN - 9, "FinAI Research Lab · Scenario outputs are estimates, not investment advice.")
        canvas.drawRightString(PAGE_W - MARGIN, MARGIN - 9, f"Page {doc.page}")
        canvas.restoreState()


# ---------------------------------------------------------------- reports

def _qa_block(i: int, question: str, answer: str, local_sources, verification, src: Sources, styles) -> List[Any]:
    """One question and the AI's answer, with citations renumbered to the report-wide Sources list and the evidence-check score."""
    to_global = src.mapper(local_sources or [])
    q = Table([[Paragraph(f'<font color="#be123c">Q{i}</font>&nbsp;&nbsp;{escape(clean(question))}', styles["q"])]], colWidths=[WIDTH])
    q.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), ACCENT_SOFT), ("LINEBEFORE", (0, 0), (0, -1), 2.5, ACCENT),
                           ("LEFTPADDING", (0, 0), (-1, -1), 9), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    out: List[Any] = [Spacer(1, 4), KeepTogether([q, Spacer(1, 4)])]
    out += markdown(answer or "No answer recorded.", styles, to_global, heading_shift=2)
    if verification is not None:
        if isinstance(verification, (int, float)):
            out.append(Paragraph(f"Evidence check: {float(verification):.0f}/100 (a second model scored how well the supplied evidence supports this answer).", styles["small"]))
    return out


def equity_report(*, symbol: str, model: str, market: Dict[str, Any], valuation: Dict[str, Any], forecast: Dict[str, Any],
                  conversation: List[Dict[str, Any]], esg: Dict[str, Any], monte_carlo_flowables: List[Any], buf) -> None:
    """The equity research PDF: headline figures, valuation (DCF walk and WACC build-up), scenario
    forecast, the AI analyst's questions and answers, optional Monte Carlo and ESG sections,
    and the Sources appendix. Written to buf.
    """
    styles = make_styles()
    f = market.get("fundamentals") or {}
    q = market.get("quote") or {}
    cur = f.get("Currency") or "USD"
    name = f.get("Name") or symbol
    now = datetime.now(timezone.utc)
    src = Sources()
    story: List[Any] = [band(f"{name} ({symbol})", [("Report", "Equity research"), ("Date", now.strftime("%d %b %Y, %H:%M UTC")),
                                                    ("Exchange", f.get("Exchange") or "—"), ("AI model", model or "—")], styles), Spacer(1, 10)]
    va = valuation.get("assumptions") or {}
    upside = valuation.get("upside_to_dcf")
    story.append(tiles([
        ("Share price", money(q.get("price"), cur), f"as of {q.get('latest_trading_day') or '—'}"),
        ("Market cap", money(f.get("MarketCapitalization"), cur), "Yahoo Finance"),
        ("P/E", num(f.get("PERatio"), 1, "x"), f"EPS {money(f.get('EPS'), cur)}"),
        ("DCF value / share", money(valuation.get("dcf_value_per_share"), cur), "vs price " + (f"{upside * 100:+.1f}%" if upside is not None else "—")),
        ("Revenue (TTM)", money(f.get("RevenueTTM"), cur), "SEC filings"),
        ("Net income (TTM)", money(f.get("NetIncomeTTM"), cur), f"margin {pct(f.get('ProfitMargin'))}"),
        ("Free cash flow", money(f.get("FCF"), cur), "operating CF − capex"),
        ("Return on equity", pct(f.get("ReturnOnEquityTTM")), f"beta {num(f.get('Beta'))}"),
    ], styles))
    w = (WIDTH - 10) / 2
    pc, bc = price_chart(market.get("history") or [], w, "Share price, last year"), bar_chart(market.get("financial_history") or [], w, f"Revenue and net income ({cur} bn)", cur)
    if pc or bc:
        story += [Spacer(1, 10), side_by_side(pc or Spacer(1, 1), bc or Spacer(1, 1))]

    if conversation:
        story += section("Analyst questions and answers", styles)
        for i, item in enumerate(conversation, 1):
            story += _qa_block(i, item.get("question", ""), item.get("answer", ""), item.get("sources"), item.get("verification"), src, styles)

    if valuation:
        story += section("Valuation", styles)
        story.append(Paragraph(
            f"Free cash flow grows at {pct(va.get('revenue_growth'))} a year for {va.get('forecast_years', 5)} years and is discounted at a "
            f"{pct(va.get('wacc'), 2)} WACC, with {pct(va.get('terminal_growth'))} growth after that. This gives "
            f"<b>{money(valuation.get('dcf_value_per_share'), cur)}</b> a share against a price of <b>{money(valuation.get('current_price'), cur)}</b>"
            + (f" ({upside * 100:+.1f}%)." if upside is not None else "."), styles["body"]))
        ev, eq = valuation.get("enterprise_value"), valuation.get("equity_value")
        walk = [("Free cash flow, latest year", money(valuation.get("fcf_base"), cur)), (f"PV of years 1–{va.get('forecast_years', 5)}", money(valuation.get("pv_fcfs"), cur)),
                ("PV of terminal value", money(valuation.get("pv_terminal"), cur)), ("Enterprise value", money(ev, cur)),
                ("+ cash − debt", money((eq or 0) - (ev or 0), cur) if ev is not None and eq is not None else "—"), ("Equity value", money(eq, cur)),
                ("DCF value per share", money(valuation.get("dcf_value_per_share"), cur)), ("Exit P/E value per share", money(valuation.get("exit_pe_value_per_share"), cur))]
        wacc = [("Risk-free rate", pct(va.get("risk_free_rate"), 2)), ("Beta", num(va.get("beta"))), ("Market return", pct(va.get("market_return"))),
                ("Cost of equity", pct(va.get("cost_of_equity"), 2)), ("Cost of debt (pre-tax)", pct(va.get("cost_of_debt"), 2)),
                ("Tax rate", pct(va.get("tax_rate"))), ("WACC", pct(va.get("wacc"), 2)), ("Terminal growth", pct(va.get("terminal_growth")))]
        story += [Spacer(1, 4), side_by_side(kv_table(walk, styles, w, bold_rows=(3, 5, 6)), kv_table(wacc, styles, w, bold_rows=(3, 6)))]
        sens = valuation.get("sensitivity") or []
        if sens:
            gk = [k for k in sens[0] if k.startswith("g_")]
            rows = [["WACC \\ terminal growth"] + [pct(float(k[2:])) for k in gk]] + [[pct(r["wacc"], 2)] + [money(r[k], cur) for k in gk] for r in sens]
            t = _table(rows, styles, col_widths=[WIDTH * 0.28] + [WIDTH * 0.72 / len(gk)] * len(gk))
            mid_r, mid_c = len(sens) // 2 + 1, len(gk) // 2 + 1
            t.setStyle(TableStyle([("BACKGROUND", (mid_c, mid_r), (mid_c, mid_r), ACCENT_SOFT), ("BOX", (mid_c, mid_r), (mid_c, mid_r), 1, ACCENT)]))
            story += [Spacer(1, 8), Paragraph("Sensitivity of value per share", styles["h3"]), t,
                      Paragraph("Outlined: the central case.", styles["small"])]

    rows_f = (forecast or {}).get("forecast") or []
    if rows_f:
        story += section("Five-year scenario", styles)
        a = forecast.get("assumptions") or {}
        story.append(Paragraph(f"Revenue growth {pct(a.get('revenue_growth'))} a year, starting net margin {pct(a.get('starting_margin'))}, "
                               f"margin change {pct(a.get('annual_margin_change'), 2)} a year, exit P/E {num(a.get('exit_pe'), 1, 'x')}. A scenario, not a prediction.", styles["body"]))
        rows = [["Year", "Revenue", "Net income", "Net margin", "EPS", "Implied price"]] + [
            [f"Year {r['year']}", money(r["revenue"], cur), money(r["net_income"], cur), pct(r["margin"]), money(r.get("eps"), cur), money(r.get("implied_price"), cur)] for r in rows_f]
        story.append(_table(rows, styles, col_widths=[WIDTH * x for x in (0.12, 0.2, 0.2, 0.14, 0.14, 0.2)]))

    if monte_carlo_flowables:
        story += section("Monte Carlo simulation", styles) + monte_carlo_flowables

    if esg and esg.get("analysis"):
        story += section("ESG assessment", styles)
        story += _esg_body(esg, src, styles)

    story += sources_appendix(src, styles)
    story += section("Method and checks", styles)
    checks = []
    nv = (valuation or {}).get("numerical_verification") or {}
    if nv:
        checks.append(f"Enterprise value recomputed independently: {'matches' if nv.get('verified') else 'does not match'} (difference {float(nv.get('absolute_error') or 0):.1e}).")
    fv = (forecast or {}).get("numerical_verification") or {}
    if fv:
        checks.append(f"Scenario revenue checked against the compound-growth formula: {'matches' if fv.get('verified') else 'review'} (relative error {float(fv.get('relative_error') or 0):.1e}).")
    retrieved = str(market.get("retrieved_at") or "—")[:16].replace("T", " ")
    checks += [f"Prices from Yahoo Finance (retrieved {retrieved} UTC); financial statements from SEC EDGAR XBRL.",
               "AI answers are limited to the supplied market data and document passages; every cited passage is listed under Sources."]
    story += [Paragraph(escape(c), styles["bullet"], bulletText="•") for c in checks]
    story += [Spacer(1, 8), Paragraph("Scenario and simulation outputs follow from stated assumptions and are not guaranteed outcomes. "
                                      "Yahoo Finance is an unofficial public endpoint. This report is not personalised investment advice.", styles["caveat"])]
    _Doc(buf, f"FinAI · {name} ({symbol}) · Equity research").build(story)


def _esg_body(esg: Dict[str, Any], src: Sources, styles) -> List[Any]:
    """The ESG assessment (Markdown) with its citations linked to the Sources appendix."""
    local = sorted(esg.get("sources") or [], key=lambda s: s.get("number") or 0)
    out = []
    docs = esg.get("documents") or []
    if docs:
        out.append(Paragraph("Evidence: " + escape(", ".join(f"{d.get('form') or d.get('filename')} filed {d.get('filing_date')}" for d in docs)), styles["small"]))
    out += markdown(esg["analysis"], styles, src.mapper(local), heading_shift=2)
    if esg.get("disclaimer"):
        out.append(Paragraph(escape(clean(esg["disclaimer"])), styles["small"]))
    return out


def esg_report(*, symbol: str, name: str, esg: Dict[str, Any], buf) -> None:
    """The ESG PDF: the cited Environmental / Social / Governance assessment and its Sources appendix. Written to buf."""
    styles = make_styles()
    src = Sources()
    when = esg.get("generated_at") or datetime.now(timezone.utc).isoformat()
    story: List[Any] = [band(f"{name} ({symbol})", [("Report", "ESG assessment"), ("Generated", when[:16].replace("T", " ") + " UTC"),
                                                    ("AI model", esg.get("served_by") or esg.get("model") or "—"), ("Score", "none — evidence only")], styles), Spacer(1, 10)]
    story += _esg_body(esg, src, styles)
    story += sources_appendix(src, styles)
    _Doc(buf, f"FinAI · {name} ({symbol}) · ESG assessment").build(story)


def mna_report(*, analysis: Dict[str, Any], memo: Dict[str, Any], buf) -> None:
    """The M&A due-diligence PDF: deal terms and EPS impact, warnings, the sensitivity grid, five
    years of financial diligence for both companies, the AI memo and the Sources appendix.
    The deal is hypothetical. Written to buf.
    """
    styles = make_styles()
    src = Sources()
    a, t = analysis["acquirer"], analysis["target"]
    d, acc, asm = analysis["deal"], analysis["accretion"], analysis["assumptions"]
    cur = a.get("currency") or "USD"
    now = datetime.now(timezone.utc)
    story: List[Any] = [band(f"{a['name']} acquiring {t['name']}", [("Report", "M&A due diligence"), ("Date", now.strftime("%d %b %Y, %H:%M UTC")),
                                                                  ("Deal", f"{a['symbol']} / {t['symbol']} (hypothetical)"), ("Status", "Scenario analysis")], styles), Spacer(1, 10)]
    verdict = {"accretive": "Accretive", "dilutive": "Dilutive", "neutral": "Neutral"}[acc["verdict"]]
    story.append(tiles([
        ("Offer per share", money(d["offer_price"], cur), f"{pct(asm['premium'], 0)} premium to {money(t['price'], cur)}"),
        ("Equity value", money(d["equity_value"], cur), f"EV {money(d['enterprise_value'], cur)}"),
        ("EV / revenue", num(d.get("ev_to_revenue"), 1, "x"), f"P/E paid {num(d.get('pe_paid'), 1, 'x')}"),
        ("EPS impact, year 1", f"{acc['accretion'] * 100:+.1f}%", verdict),
        ("Consideration", f"{pct(asm['stock_pct'], 0)} stock", f"{pct(asm['cash_pct'], 0)} cash, debt-funded"),
        ("Breakeven synergies", money(acc["breakeven_synergies"], cur) if acc["breakeven_synergies"] > 0 else "None needed",
         f"assumed {money(asm['synergies'], cur)} a year" if acc["breakeven_synergies"] > 0 else "accretive before synergies"),
        ("Target holders own", pct(d["target_ownership"]), "of the combined company"),
        ("Pro forma net debt / FCF", num(analysis["pro_forma"].get("net_debt_to_fcf"), 1, "x"), f"net debt {money(analysis['pro_forma']['net_debt'], cur)}"),
    ], styles))
    for w in analysis.get("warnings") or []:
        story += [Spacer(1, 4), Paragraph("⚠ " + escape(clean(w)) if UNICODE else escape(clean(w)), styles["small"])]

    story += section("Accretion / dilution", styles)
    w = (WIDTH - 10) / 2
    rows = [("Acquirer standalone EPS", money(acc["standalone_eps"], cur)), ("Acquirer net income", money(a["net_income"], cur)),
            ("+ Target net income", money(t["net_income"], cur)), ("+ Synergies after tax", money(acc["after_tax_synergies"], cur)),
            ("− Interest on new debt after tax", money(acc["after_tax_interest"], cur)), ("Pro forma net income", money(acc["pro_forma_net_income"], cur)),
            ("Pro forma shares", f"{acc['pro_forma_shares'] / 1e9:,.3f}B"), ("Pro forma EPS", money(acc["pro_forma_eps"], cur))]
    terms = [("Premium", pct(asm["premium"], 0)), ("Stock / cash", f"{pct(asm['stock_pct'], 0)} / {pct(asm['cash_pct'], 0)}"),
             ("New shares issued", f"{d['new_shares'] / 1e6:,.1f}M"), ("New debt", money(d["cash_consideration"], cur)),
             ("Cost of debt", pct(asm["cost_of_debt"], 2)), ("Tax rate", pct(asm["tax_rate"])),
             ("Synergies (pre-tax, a year)", money(asm["synergies"], cur)), ("Target net debt assumed", money(d["target_net_debt"], cur))]
    story += [side_by_side(kv_table(rows, styles, w, bold_rows=(5, 7)), kv_table(terms, styles, w)), Spacer(1, 4),
              Paragraph(escape(asm["financing"]) + " Year-one EPS, before integration costs and purchase-price amortisation.", styles["small"])]
    sens = analysis.get("sensitivity") or {}
    if sens.get("rows"):
        mixes = sens["stock_mixes"]
        def cell(v):  # green when accretive, red when dilutive
            return f"**{v * 100:+.1f}%**" if v > 0 else f"{v * 100:+.1f}%"
        grid = [["Premium \\ stock share"] + [pct(m, 0) for m in mixes]] + [[pct(r["premium"], 0)] + [cell(r[f"stock_{m:.2f}"]) for m in mixes] for r in sens["rows"]]
        tbl = _table(grid, styles, col_widths=[WIDTH * 0.25] + [WIDTH * 0.75 / len(mixes)] * len(mixes))
        tbl.setStyle(TableStyle([("BACKGROUND", (j, i), (j, i), colors.HexColor("#ecfdf5") if r[f"stock_{m:.2f}"] > 0 else ACCENT_SOFT)
                                 for i, r in enumerate(sens["rows"], 1) for j, m in enumerate(mixes, 1)]))
        story += [Spacer(1, 8), Paragraph("EPS impact by premium and consideration mix", styles["h3"]), tbl,
                  Paragraph("Green: accretive (pro forma EPS above standalone). Red: dilutive. Same synergies and financing in every cell.", styles["small"])]

    story += section("Financial diligence", styles)
    for sym in (t["symbol"], a["symbol"]):
        fd = (analysis.get("diligence") or {}).get(sym) or {}
        frows = [r for r in fd.get("rows") or [] if r.get("revenue")]
        story.append(Paragraph(escape(f"{sym} — five-year history (SEC 10-K)"), styles["h3"]))
        for f in fd.get("findings") or []:
            mark = {"good": "+", "watch": "!", "info": "·"}.get(f["level"], "·")
            story.append(Paragraph(escape(clean(f["text"])), styles["bullet"], bulletText=mark))
        if frows:
            grid = [["Year", "Revenue", "Growth", "Gross margin", "Op. margin", "FCF margin", "FCF / NI", "Net debt"]] + [
                [r["year"], money(r["revenue"], cur), pct(r["growth"]), pct(r["gross_margin"]), pct(r["operating_margin"]),
                 pct(r["fcf_margin"]), pct(r["fcf_conversion"], 0), money(r["net_debt"], cur)] for r in frows]
            story += [Spacer(1, 3), _table(grid, styles, col_widths=[WIDTH * x for x in (0.1, 0.14, 0.1, 0.12, 0.12, 0.12, 0.1, 0.2)]), Spacer(1, 6)]

    if memo and memo.get("memo"):
        story += section("AI due-diligence memo", styles)
        if memo.get("served_by"):
            story.append(Paragraph(escape(f"Written by {memo['served_by']} from the target's and acquirer's SEC filings and your uploads."), styles["small"]))
        local = sorted(memo.get("sources") or [], key=lambda s: s.get("number") or 0)
        story += markdown(memo["memo"], styles, src.mapper(local), heading_shift=2)
        if memo.get("disclaimer"):
            story.append(Paragraph(escape(clean(memo["disclaimer"])), styles["small"]))

    story += sources_appendix(src, styles)
    story += section("Method and checks", styles)
    nv = analysis.get("numerical_verification") or {}
    for c in ["Offer price = target share price × (1 + premium); equity value = offer price × target shares; enterprise value adds the target's net debt.",
              "Pro forma EPS = (acquirer net income + target net income + synergies × (1 − tax) − new-debt interest × (1 − tax)) ÷ (acquirer shares + new shares).",
              f"Independent check: at the breakeven synergies the EPS impact is zero — {'passed' if nv.get('verified') else 'review'}.",
              "Prices and trailing-twelve-month figures: Yahoo Finance and SEC XBRL; five-year history: SEC 10-K company facts.",
              "This is a hypothetical scenario built from public data, not an actual or proposed transaction."]:
        story.append(Paragraph(escape(c), styles["bullet"], bulletText="•"))
    story += [Spacer(1, 8), Paragraph("Not legal, tax or investment advice. Excludes integration costs, purchase-price allocation, fees and financing conditions.", styles["caveat"])]
    _Doc(buf, f"FinAI · {a['symbol']} / {t['symbol']} · M&A due diligence").build(story)
