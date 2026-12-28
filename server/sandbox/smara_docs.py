"""Business documents for owners: one block model, rendered to a PDF (print quality, Hindi/Gujarati shaped correctly)
or a Word file. Runs inside the sandbox image, where WeasyPrint, python-docx and the Noto fonts are installed.

A spec is plain JSON the server builds from the ledger (so every number comes from the database, never from the model):
    {"title", "subtitle", "shop": {"name", "line"}, "meta": [[label, value]], "footer",
     "style": report | letter | invoice | certificate | flyer | timetable | minimal,
     "look": {"accent": "#hex", "font": "sans" | "serif", "landscape", "page": A4 | A5 | Letter, "logo": "in/<picture>"},
     "blocks": [heading | paragraph | table | stats | keyvalues | bar_chart | note | letter | signature | bullets | numbered |
                image {src: "in/<picture>", width: percent, caption, align} | timetable | page_break | spacer]}
A timetable is a grid: {"columns": ["Mon", ...], "rows": [["9:00-9:45", "Maths", ...] | {"label", "cells"}], "legend": [[code, meaning]],
"corner": "Time"}. Each subject keeps one soft colour across the grid, a row that is the same for every column (Lunch) is one band,
and the same subject in consecutive rows of a column is one tall cell (a double period).
Money is given in rupees and formatted here in Indian grouping (Rs 1,23,456.50 -> ₹1,23,456.50).
"""
from __future__ import annotations

import html
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ACCENT = "#0b5d4b"
TONES = {"bad": "#b42318", "good": "#067647", "warn": "#b54708", "neutral": "#1f2933"}
BLOCK_TYPES = frozenset({"heading", "paragraph", "table", "stats", "keyvalues", "bar_chart", "note", "letter", "signature", "bullets",
                         "numbered", "image", "timetable", "page_break", "spacer"})
STYLES = ("report", "letter", "invoice", "certificate", "flyer", "timetable", "minimal")
PAGES = {"A4": (210, 297), "A5": (148, 210), "A3": (297, 420), "LETTER": (215.9, 279.4)}
# Soft fills for timetable subjects: each has dark text on it (contrast over 7:1).
PASTELS = ("#dbeafe", "#dcfce7", "#fef3c7", "#fce7f3", "#ede9fe", "#ffedd5", "#ccfbf1", "#fee2e2", "#e0e7ff", "#ecfccb", "#f5f5f4",
           "#cffafe")
STAT_PT, STAT_MIN_PT = 15.0, 7.0
STAT_ROW_PT, STAT_GAP_PT, STAT_INSET_PT = 516.6, 6.0, 16.5     # the row of boxes on A4, the space between two, padding + border


def _stat_size(items: list[dict]) -> float:
    """The type size, one for the whole row, at which the longest unbroken word stays inside its box: a crore figure in a
    row of five ran past the edge at full size. Character widths are rough figures for Noto Sans Bold, rounded up."""
    room = (STAT_ROW_PT - STAT_GAP_PT * (len(items) + 1)) / max(len(items), 1) - STAT_INSET_PT
    em = lambda c: 0.32 if c in " .,:;'|!ijl" else 0.95 if c in "MWmw%@" else 0.74 if c.isupper() else 0.62
    longest = max((sum(map(em, word)) for s in items for word in str(s.get("value", "")).split()), default=0)
    fit = int(room / longest * 10) / 10 if longest else STAT_PT
    return max(STAT_MIN_PT, min(STAT_PT, fit))


def inr(value, decimals: int = 2, symbol: bool = True) -> str:
    """12345678.5 -> ₹1,23,45,678.50 (lakh/crore grouping)."""
    q = Decimal(str(value or 0)).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    sign = "-" if q < 0 else ""
    whole, _, frac = f"{abs(q):f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    body = ",".join(groups + [tail]) if groups else tail
    return f"{sign}{'₹' if symbol else ''}{body}{('.' + frac) if decimals else ''}"


def _e(text) -> str:
    return html.escape("" if text is None else str(text), quote=True).replace("\n", "<br>")


def _cell(value, kind: str) -> str:
    """A money cell is shown in rupees when it holds a number (also written '1,395.10' or '₹ 413.90'); anything else as written.
    A money column holding stock names, or figures with commas, stopped the whole document on 18-22 Dec."""
    if value is None or value == "":
        return "–" if kind == "money" else ""
    if kind == "money":
        plain = re.sub(r"^(?:₹|rs\.?|inr)\s*", "", str(value).strip(), flags=re.I).replace(",", "")
        try:
            return inr(Decimal(plain)) if re.fullmatch(r"-?\d+(?:\.\d+)?", plain) else str(value)
        except InvalidOperation:
            return str(value)
    return str(value)


# --------------------------------------------------------------------------------------------------------- HTML / PDF
CSS = f"""
@page {{ size: A4; margin: 16mm 16mm 20mm 16mm;
  @bottom-left {{ content: string(foot); font: 7.5pt 'Noto Sans', sans-serif; color: #7b8794; }}
  @bottom-right {{ content: "Page " counter(page) " of " counter(pages); font: 7.5pt 'Noto Sans', sans-serif; color: #7b8794; }} }}
html {{ font-family: 'Noto Sans', 'Noto Sans Devanagari', 'Noto Sans Gujarati', sans-serif; font-size: 9.5pt; color: #1f2933; line-height: 1.45; }}
body {{ margin: 0; }}
.foot {{ string-set: foot content(); height: 0; overflow: hidden; visibility: hidden; margin: 0; padding: 0; }}
header.top {{ display: table; width: 100%; padding-bottom: 9px; border-bottom: 2.5px solid {ACCENT}; margin-bottom: 16px; }}
header.top .l, header.top .r {{ display: table-cell; vertical-align: bottom; }}
header.top .r {{ text-align: right; }}
.shop {{ font-size: 19pt; font-weight: 700; color: {ACCENT}; letter-spacing: -0.01em; line-height: 1.15; }}
.shopline {{ color: #616e7c; font-size: 8.5pt; margin-top: 2px; }}
.doctitle {{ font-size: 8.5pt; font-weight: 700; letter-spacing: .14em; text-transform: uppercase; color: #616e7c; }}
.subtitle {{ font-size: 13pt; font-weight: 600; margin-top: 2px; }}
table.meta {{ border-collapse: collapse; margin: 0 0 14px; }}
table.meta td {{ padding: 1px 18px 1px 0; font-size: 9pt; }}
table.meta td:first-child {{ color: #616e7c; }}
table.meta td:last-child {{ font-weight: 600; }}
h2 {{ font-size: 11.5pt; color: {ACCENT}; margin: 18px 0 6px; padding-bottom: 3px; border-bottom: 1px solid #d3dcd9; page-break-after: avoid; }}
p {{ margin: 0 0 8px; orphans: 3; widows: 3; }}
div.statwrap {{ margin: 4px -8px 10px; }}
table.stats {{ width: 100%; border-collapse: separate; border-spacing: 8px 0; table-layout: fixed; }}
table.stats td {{ background: #f4f7f6; border: 1px solid #dfe7e4; border-radius: 6px; padding: 8px 10px; vertical-align: top; }}
.stat-l {{ font-size: 7.5pt; text-transform: uppercase; letter-spacing: .07em; color: #616e7c; }}
.stat-v {{ font-size: {STAT_PT:g}pt; font-weight: 700; margin-top: 1px; line-height: 1.2; overflow-wrap: break-word; }}
.stat-h {{ font-size: 7.5pt; color: #7b8794; }}
table.data {{ width: 100%; border-collapse: collapse; margin: 4px 0 12px; }}
table.data caption {{ caption-side: top; text-align: left; font-weight: 600; padding: 0 0 4px; }}
table.data thead {{ display: table-header-group; }}
table.data th {{ background: {ACCENT}; color: #fff; font-size: 7.8pt; text-transform: uppercase; letter-spacing: .06em; font-weight: 600; padding: 6px 8px; text-align: left; }}
table.data td {{ padding: 5px 8px; border-bottom: 1px solid #e4e9e7; vertical-align: top; }}
table.data tbody tr:nth-child(even) td {{ background: #f8faf9; }}
table.data tr {{ page-break-inside: avoid; }}
table.data .r {{ text-align: right; white-space: nowrap; }}
table.data .c {{ text-align: center; }}
table.data tr.total td {{ font-weight: 700; background: #e6f0ed; border-top: 1.5px solid {ACCENT}; border-bottom: 0; }}
table.data tr.empty td {{ text-align: center; color: #7b8794; padding: 14px; }}
table.kv {{ border-collapse: collapse; margin: 2px 0 10px; }}
table.kv td {{ padding: 2px 22px 2px 0; vertical-align: top; }}
table.kv td:first-child {{ color: #616e7c; }}
table.kv td:last-child {{ font-weight: 600; }}
.chart {{ margin: 4px 0 12px; }}
.chart .t {{ font-weight: 600; margin-bottom: 5px; }}
.bar {{ display: table; width: 100%; margin: 3px 0; }}
.bar > div {{ display: table-cell; vertical-align: middle; }}
.bar .lab {{ width: 26%; font-size: 8.5pt; padding-right: 8px; }}
.bar .trk {{ width: 54%; }}
.bar .trk i {{ display: block; height: 11px; border-radius: 2px; background: {ACCENT}; }}
.bar .val.zero {{ color: #9aa5b1; font-weight: 400; }}
.bar .val {{ width: 20%; text-align: right; font-size: 8.5pt; font-weight: 600; padding-left: 8px; white-space: nowrap; }}
.note {{ background: #f4f7f6; border-left: 3px solid {ACCENT}; padding: 7px 11px; margin: 6px 0 10px; font-size: 8.7pt; color: #3e4c59; }}
.letter {{ font-size: 10pt; line-height: 1.6; margin: 8px 0 12px; }}
.sign {{ margin-top: 34px; width: 46%; border-top: 1px solid #9aa5b1; padding-top: 4px; font-size: 8.5pt; color: #616e7c; }}
"""


def _blocks_html(blocks: list[dict]) -> str:
    out = []
    for b in blocks:
        t = b.get("type")
        if t == "heading":
            out.append(f"<h2>{_e(b.get('text'))}</h2>")
        elif t == "paragraph":
            out.append(f"<p>{_e(b.get('text'))}</p>")
        elif t == "letter":
            out.append(f"<div class='letter'>{_e(b.get('text'))}</div>")
        elif t == "note":
            out.append(f"<div class='note'>{_e(b.get('text'))}</div>")
        elif t == "signature":
            out.append(f"<div class='sign'>{_e(b.get('text') or 'Authorised signatory')}</div>")
        elif t in ("bullets", "numbered"):
            tag = "ul" if t == "bullets" else "ol"
            out.append(f"<{tag}>" + "".join(f"<li>{_e(i)}</li>" for i in b.get("items", [])) + f"</{tag}>")
        elif t == "image":
            uri = _picture(b.get("src"))
            if uri:
                align = b.get("align") if b.get("align") in ("left", "center", "right") else "center"
                width = max(8, min(int(b.get("width") or 60), 100))
                cap = f"<div class='cap'>{_e(b.get('caption'))}</div>" if b.get("caption") else ""
                out.append(f"<figure style='text-align:{align}'><img src='{uri}' style='width:{width}%'>{cap}</figure>")
        elif t == "timetable":
            out.append(_timetable_html(b))
        elif t == "page_break":
            out.append("<div style='break-after:page'></div>")
        elif t == "spacer":
            out.append("<div style='height:16pt'></div>")
        elif t == "keyvalues":
            rows = "".join(f"<tr><td>{_e(k)}</td><td>{_e(v)}</td></tr>" for k, v in b.get("items", []))
            out.append(f"<table class='kv'>{rows}</table>")
        elif t == "stats":
            size = _stat_size(b.get("items", []))
            smaller = f";font-size:{size:g}pt" if size < STAT_PT else ""
            cells = "".join(
                f"<td><div class='stat-l'>{_e(s.get('label'))}</div>"
                f"<div class='stat-v' style='color:{TONES.get(s.get('tone', 'neutral'), TONES['neutral'])}{smaller}'>{_e(s.get('value'))}</div>"
                f"{('<div class=stat-h>' + _e(s.get('hint')) + '</div>') if s.get('hint') else ''}</td>"
                for s in b.get("items", []))
            out.append(f"<div class='statwrap'><table class='stats'><tr>{cells}</tr></table></div>")
        elif t == "bar_chart":
            items = b.get("items", [])
            top = max([float(i.get("value") or 0) for i in items] + [1e-9])
            rows = "".join(
                f"<div class='bar'><div class='lab'>{_e(i.get('label'))}</div>"
                f"<div class='trk'>{_bar(i.get('value'), top)}</div>"
                f"<div class='val{' zero' if not float(i.get('value') or 0) else ''}'>{_e(_chart_value(i.get('value'), b.get('money', True)))}</div></div>" for i in items)
            out.append(f"<div class='chart'>{('<div class=t>' + _e(b.get('title')) + '</div>') if b.get('title') else ''}{rows}</div>")
        elif t == "table":
            cols = b.get("columns", [])
            head = "".join(f"<th class='{_align(c)}'>{_e(c.get('label'))}</th>" for c in cols)
            body = "".join("<tr>" + "".join(f"<td class='{_align(c)}'>{_e(_cell(v, c.get('kind', 'text')))}</td>"
                                            for c, v in zip(cols, r)) + "</tr>" for r in b.get("rows", []))
            if not b.get("rows"):
                body = f"<tr class='empty'><td colspan='{len(cols)}'>{_e(b.get('empty') or 'Nothing to show')}</td></tr>"
            total = b.get("total_row")
            foot = ("<tr class='total'>" + "".join(f"<td class='{_align(c)}'>{_e(_cell(v, c.get('kind', 'text')) if v not in (None, '') else '')}</td>"
                                                    for c, v in zip(cols, total)) + "</tr>") if total else ""
            cap = f"<caption>{_e(b.get('caption'))}</caption>" if b.get("caption") else ""
            thead = f"<thead><tr>{head}</tr></thead>" if any(str(c.get("label") or "").strip() for c in cols) else ""
            out.append(f"<table class='data'>{cap}{thead}<tbody>{body}{foot}</tbody></table>")
    return "\n".join(out)


def _picture(src) -> str:
    """A picture from the job's own in/ folder as a data: URI (nothing is fetched from anywhere else)."""
    import base64
    import mimetypes
    import os
    name = os.path.basename(str(src or ""))
    path = os.path.join("in", name)
    if not name or not os.path.isfile(path) or os.path.getsize(path) > 8 * 1024 * 1024:
        return ""
    kind = mimetypes.guess_type(name)[0] or "image/png"
    with open(path, "rb") as f:
        return f"data:{kind};base64," + base64.b64encode(f.read()).decode("ascii")


def subject_key(text) -> str:
    """'Maths\nMr Rao' and 'maths' share a colour: the first line, without case, spaces or a trailing room or class code."""
    first = str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""
    return " ".join(first.lower().replace("-", " ").split())


def timetable_grid(b: dict) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Columns and rows of a timetable block, whichever way it was written: rows as [label, cell, ...] or {label, cells}, or
    entries [{row, column, text}] (rows and columns in the order first seen)."""
    cols = [str(c) for c in b.get("columns") or []]
    rows = []
    for r in b.get("rows") or []:
        if isinstance(r, dict):
            cells = [("" if c is None else str(c)) for c in (r.get("cells") or [])]
            rows.append((str(r.get("label") or r.get("time") or ""), cells))
        elif isinstance(r, (list, tuple)) and r:
            rows.append((str(r[0]), [("" if c is None else str(c)) for c in r[1:]]))
    if not rows and b.get("entries"):
        order_r, order_c, cell = [], list(cols), {}
        for e in b["entries"]:
            if not isinstance(e, dict):
                continue
            rr, cc = str(e.get("row") or e.get("time") or ""), str(e.get("column") or e.get("day") or "")
            if rr not in order_r:
                order_r.append(rr)
            if cc not in order_c:
                order_c.append(cc)
            cell[(rr, cc)] = str(e.get("text") or e.get("subject") or "")
        cols = order_c
        rows = [(rr, [cell.get((rr, cc), "") for cc in cols]) for rr in order_r]
    width = max([len(cols)] + [len(c) for _, c in rows] or [0])
    cols = cols + [""] * (width - len(cols))
    return cols, [(label, cells + [""] * (width - len(cells))) for label, cells in rows]


def _cell_html(text: str) -> str:
    lines = [ln for ln in str(text).splitlines() if ln.strip()]
    if not lines:
        return ""
    return f"<b>{_e(lines[0])}</b>" + "".join(f"<span>{_e(ln)}</span>" for ln in lines[1:])


def _timetable_html(b: dict) -> str:
    cols, rows = timetable_grid(b)
    if not cols or not rows:
        return ""
    colour = {}
    for _, cells in rows:
        for c in cells:
            k = subject_key(c)
            if k and k not in colour:
                colour[k] = PASTELS[len(colour) % len(PASTELS)]
    # the same subject in consecutive rows of a column is one tall cell
    span = [[1] * len(cols) for _ in rows]
    for j in range(len(cols)):
        i = 0
        while i < len(rows):
            k = i + 1
            while k < len(rows) and rows[i][1][j].strip() and rows[k][1][j] == rows[i][1][j] and len(set(rows[k][1])) > 1 and len(set(rows[i][1])) > 1:
                k += 1
            span[i][j] = k - i
            for m in range(i + 1, k):
                span[m][j] = 0
            i = k
    head = f"<th class='corner'>{_e(b.get('corner') or '')}</th>" + "".join(f"<th>{_e(c)}</th>" for c in cols)
    body = []
    for i, (label, cells) in enumerate(rows):
        tds = [f"<td class='slot'>{_e(label)}</td>"]
        if len(set(cells)) == 1 and cells[0].strip() and len(cols) > 1:
            tds.append(f"<td class='band' colspan='{len(cols)}'>{_cell_html(cells[0])}</td>")
        else:
            for j, c in enumerate(cells):
                if span[i][j] == 0:
                    continue
                fill = colour.get(subject_key(c))
                rs = f" rowspan='{span[i][j]}'" if span[i][j] > 1 else ""
                tds.append(f"<td{rs}" + (f" style='background:{fill}'" if fill else " class='free'") + f">{_cell_html(c)}</td>")
        body.append("<tr>" + "".join(tds) + "</tr>")
    legend = b.get("legend") or []
    leg = ""
    if legend:
        leg = "<div class='legend'>" + " · ".join(f"<b>{_e(x[0])}</b> {_e(x[1])}" for x in legend if isinstance(x, (list, tuple)) and len(x) >= 2) + "</div>"
    cap = f"<caption>{_e(b.get('title'))}</caption>" if b.get("title") else ""
    return f"<table class='tt'>{cap}<thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>{leg}"


def _bar(value, top: float) -> str:
    v = max(0.0, float(value or 0))
    return f"<i style='width:{v / top * 100:.1f}%'></i>" if v else ""


def _chart_value(value, money: bool) -> str:
    if not float(value or 0):
        return "–"
    return inr(value) if money else str(value)


def _align(col: dict) -> str:
    return {"right": "r", "center": "c"}.get(col.get("align") or ("right" if col.get("kind") == "money" else "left"), "")


def look_of(spec: dict) -> dict:
    """The style and look of a document, every value checked: an unknown style is a report, a colour must be #RRGGBB."""
    import re
    look = dict(spec.get("look") or {})
    style = spec.get("style") if spec.get("style") in STYLES else "report"
    accent = str(look.get("accent") or "")
    accent = accent if re.fullmatch(r"#[0-9a-fA-F]{6}", accent) else ("#222222" if style == "minimal" else ACCENT)
    page = str(look.get("page") or "A4").upper()
    w, h = PAGES.get(page, PAGES["A4"])
    landscape = look.get("landscape")
    if landscape is None:
        landscape = style in ("certificate", "timetable")
    if landscape:
        w, h = h, w
    return {"style": style, "accent": accent, "serif": look.get("font") == "serif" or (style == "certificate" and look.get("font") != "sans"),
            "w": w, "h": h, "logo": look.get("logo") or "", "border": bool(look.get("border", style == "certificate"))}


def _style_css(lk: dict) -> str:
    a = lk["accent"]
    base = (f"@page {{ size: {lk['w']}mm {lk['h']}mm; }}\n"
            f"table.tt {{ width: 100%; border-collapse: collapse; table-layout: fixed; margin: 4px 0 10px; font-size: 8.6pt; }}\n"
            f"table.tt caption {{ caption-side: top; text-align: left; font-weight: 700; color: {a}; padding-bottom: 4px; }}\n"
            f"table.tt th {{ background: {a}; color: #fff; padding: 6px 4px; font-size: 8.4pt; border: 1px solid #fff; }}\n"
            f"table.tt th.corner {{ width: 13%; }}\n"
            "table.tt td { border: 1px solid #cfd8dc; padding: 5px 4px; text-align: center; vertical-align: middle; height: 30px; line-height: 1.25; }\n"
            "table.tt td b { display: block; font-weight: 700; } table.tt td span { display: block; font-size: 7.4pt; color: #3e4c59; }\n"
            "table.tt td.slot { background: #f4f6f8; font-weight: 600; font-size: 8pt; white-space: nowrap; }\n"
            "table.tt td.band { background: #eceff1; letter-spacing: .12em; text-transform: uppercase; color: #52606d; }\n"
            "table.tt td.free { background: #fff; } table.tt tr { page-break-inside: avoid; }\n"
            ".legend { font-size: 8pt; color: #3e4c59; margin: 2px 0 10px; }\n"
            "figure { margin: 6px 0 12px; } figure img { max-height: 160mm; object-fit: contain; } .cap { font-size: 8pt; color: #616e7c; margin-top: 3px; }\n"
            "ul, ol { margin: 0 0 9px; padding-left: 18px; } li { margin-bottom: 3px; }\n"
            "img.logo { max-height: 18mm; max-width: 45mm; object-fit: contain; }\n")
    if lk["serif"]:
        base += "html { font-family: 'Noto Serif', 'Noto Serif Devanagari', 'Noto Sans Devanagari', 'Noto Sans Gujarati', serif; }\n"
    if lk["border"]:
        base += f"@page {{ margin: 14mm; border: 3px double {a}; padding: 8mm; }}\n"
    if lk["style"] in ("certificate", "flyer"):            # one page to hand out: no page count, no 'prepared by' line
        base += "@page { @bottom-left { content: none; } @bottom-right { content: none; } }\n"
    st = lk["style"]
    if st == "letter":
        base += (f"header.top {{ border-bottom: 1px solid {a}; }} .doctitle {{ display: none; }} .subtitle {{ font-size: 10pt; }}\n"
                 ".subject { font-weight: 700; margin: 4px 0 10px; } table.meta { float: right; margin: 0 0 8px 20px; }\n")
    elif st == "invoice":
        base += (f".doctitle {{ font-size: 22pt; letter-spacing: .06em; color: {a}; }} .subtitle {{ font-size: 10pt; color: #52606d; }}\n"
                 "table.meta { width: 100%; background: #f4f7f6; border: 1px solid #dfe7e4; } table.meta td { padding: 5px 10px; }\n"
                 f"table.data tr.total td {{ font-size: 11pt; background: {a}; color: #fff; }}\n")
    elif st == "certificate":
        base += (".cert { text-align: center; } header.top { display: none; } table.meta { display: none; }\n"
                 f".cert .org {{ font-size: 13pt; letter-spacing: .18em; text-transform: uppercase; color: {a}; margin-top: 4mm; }}\n"
                 f".cert h1 {{ font-size: 34pt; color: {a}; margin: 8mm 0 2mm; font-weight: 700; }}\n"
                 ".cert .sub { font-size: 13pt; color: #52606d; margin-bottom: 8mm; } .cert p { font-size: 13pt; line-height: 1.7; }\n"
                 ".cert h2 { border: 0; font-size: 24pt; color: #1f2933; margin: 4mm 0; } .cert img.logo { max-height: 24mm; }\n"
                 ".signs { display: flex; justify-content: space-around; margin-top: 16mm; } .signs .sign { width: 30%; text-align: center; }\n")
    elif st == "flyer":
        base += (f"header.top {{ display: block; background: {a}; color: #fff; text-align: center; padding: 10mm 6mm; border: 0; border-radius: 4px; }}\n"
                 "header.top .l, header.top .r { display: block; text-align: center; } .shop { color: #fff; font-size: 30pt; }\n"
                 ".shopline, .doctitle { color: #f0f4f8; } .subtitle { font-size: 16pt; } table.meta { display: none; }\n"
                 f"h2 {{ font-size: 18pt; text-align: center; border: 0; color: {a}; }} p, li {{ font-size: 13pt; }} p {{ text-align: center; }}\n"
                 "ul, ol { list-style-position: inside; text-align: center; padding: 0; }\n")
    elif st == "timetable":
        base += ("header.top { margin-bottom: 8px; padding-bottom: 6px; } .shop { font-size: 15pt; } table.meta { display: none; }\n"
                 "@page { margin: 10mm 10mm 13mm 10mm; }\n")
    elif st == "minimal":
        base += ("header.top { border-bottom: 1px solid #222; } .shop { color: #111; } h2 { color: #111; border-bottom: 1px solid #bbb; }\n"
                 "table.data th { background: #fff; color: #111; border-bottom: 1.5px solid #111; }\n")
    return base


def build_html(spec: dict) -> str:
    shop = spec.get("shop") or {}
    lk = look_of(spec)
    css = CSS.replace(ACCENT, lk["accent"]) + _style_css(lk)
    logo = _picture(lk["logo"]) if lk["logo"] else ""
    logo_img = f"<img class='logo' src='{logo}'>" if logo else ""
    meta = "".join(f"<tr><td>{_e(k)}</td><td>{_e(v)}</td></tr>" for k, v in spec.get("meta", []))
    blocks = spec.get("blocks", [])
    foot = f"<div class='foot'>{_e(spec.get('footer') or '')}</div>"
    if lk["style"] == "certificate":
        signs = [b for b in blocks if b.get("type") == "signature"]
        rest = [b for b in blocks if b.get("type") != "signature"]
        sign_html = ("<div class='signs'>" + "".join(f"<div class='sign'>{_e(b.get('text') or 'Signature')}</div>" for b in signs) + "</div>") if signs else ""
        body = (f"<div class='cert'>{logo_img}<div class='org'>{_e(shop.get('name'))}</div><h1>{_e(spec.get('title'))}</h1>"
                f"<div class='sub'>{_e(spec.get('subtitle'))}</div>{_blocks_html(rest)}{sign_html}</div>")
    else:
        title_r = (f"<div class='doctitle'>{_e(spec.get('title'))}</div><div class='subtitle'>{_e(spec.get('subtitle'))}</div>")
        left = f"<div class='shop'>{_e(shop.get('name'))}</div><div class='shopline'>{_e(shop.get('line'))}</div>"
        if logo_img:
            left = f"<table style='border-collapse:collapse'><tr><td style='padding:0 10px 0 0;vertical-align:middle'>{logo_img}</td><td style='vertical-align:middle;min-width:75mm'>{left}</td></tr></table>"
        if lk["style"] == "flyer":
            head = f"<header class='top'>{logo_img}<div class='shop'>{_e(spec.get('title'))}</div><div class='subtitle'>{_e(spec.get('subtitle'))}</div></header>"
        else:
            head = f"<header class='top'><div class='l'>{left}</div><div class='r'>{title_r}</div></header>"
        subject = f"<div class='subject'>{_e(spec.get('title'))}</div>" if lk["style"] == "letter" and spec.get("title") else ""
        body = f"{head}{('<table class=meta>' + meta + '</table>') if meta else ''}{subject}{_blocks_html(blocks)}"
    return (f"<!doctype html><html lang='{_e(spec.get('lang') or 'en')}'><head><meta charset='utf-8'><title>{_e(spec.get('title'))}</title>"
            f"<style>{css}</style></head><body>{foot}{body}</body></html>")


def to_pdf(spec: dict, path: str) -> dict:
    from weasyprint import HTML
    doc = HTML(string=build_html(spec)).render()
    doc.write_pdf(path)
    return {"pages": len(doc.pages)}


# ------------------------------------------------------------------------------------------------------------- Word
def to_docx(spec: dict, path: str) -> dict:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    lk = look_of(spec)
    green = RGBColor.from_string(lk["accent"].lstrip("#").upper())
    d = Document()
    sec = d.sections[0]
    sec.page_width, sec.page_height = Cm(lk["w"] / 10), Cm(lk["h"] / 10)
    sec.left_margin = sec.right_margin = Cm(1.8)
    sec.top_margin, sec.bottom_margin = Cm(1.6), Cm(1.8)
    normal = d.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "Calibri")

    def shade(cell, fill):
        pr = cell._tc.get_or_add_tcPr()
        el = OxmlElement("w:shd")
        el.set(qn("w:val"), "clear"), el.set(qn("w:color"), "auto"), el.set(qn("w:fill"), fill)
        pr.append(el)

    def run(par, text, bold=False, size=None, color=None):
        r = par.add_run(str(text))
        r.bold = bold
        if size:
            r.font.size = Pt(size)
        if color is not None:
            r.font.color.rgb = color
        return r

    def picture(src, width_cm):
        import os
        path = os.path.join("in", os.path.basename(str(src or "")))
        if src and os.path.isfile(path):
            try:
                d.add_picture(path, width=Cm(width_cm))
                return True
            except Exception:          # a picture Word cannot hold (WebP): left out rather than failing the file
                return False
        return False

    shop = spec.get("shop") or {}
    if lk["logo"]:
        picture(lk["logo"], 3.2)
    p = d.add_paragraph()
    run(p, shop.get("name") or "", True, 20, green)
    p.paragraph_format.space_after = Pt(0)
    if shop.get("line"):
        run(d.add_paragraph(), shop["line"], size=9, color=RGBColor(0x61, 0x6E, 0x7C))
    t = d.add_paragraph()
    run(t, (spec.get("title") or "").upper(), True, 9, RGBColor(0x61, 0x6E, 0x7C))
    if spec.get("subtitle"):
        run(t, "   " + spec["subtitle"], True, 13)
    for k, v in spec.get("meta", []):
        m = d.add_paragraph()
        m.paragraph_format.space_after = Pt(0)
        run(m, f"{k}: ", size=9.5, color=RGBColor(0x61, 0x6E, 0x7C))
        run(m, v, True, 9.5)

    def table(rows, widths_align, header=None, total=None, caption=None):
        if caption:
            run(d.add_paragraph(), caption, True)
        n = len(widths_align)
        tb = d.add_table(rows=0, cols=n)
        tb.style = "Table Grid"
        tb.alignment = WD_TABLE_ALIGNMENT.CENTER
        if header:
            cells = tb.add_row().cells
            for c, h in zip(cells, header):
                shade(c, lk["accent"].lstrip("#").upper())
                run(c.paragraphs[0], str(h).upper(), True, 8, RGBColor(255, 255, 255))
        for i, r in enumerate(rows):
            cells = tb.add_row().cells
            for c, v, al in zip(cells, r, widths_align):
                if i % 2:
                    shade(c, "F8FAF9")
                par = c.paragraphs[0]
                par.alignment = WD_ALIGN_PARAGRAPH.RIGHT if al == "r" else WD_ALIGN_PARAGRAPH.LEFT
                run(par, v, size=9.5)
        if total:
            cells = tb.add_row().cells
            for c, v, al in zip(cells, total, widths_align):
                shade(c, "E6F0ED")
                c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT if al == "r" else WD_ALIGN_PARAGRAPH.LEFT
                run(c.paragraphs[0], v, True, 9.5)
        d.add_paragraph()

    for b in spec.get("blocks", []):
        kind = b.get("type")
        if kind == "heading":
            h = d.add_paragraph()
            h.paragraph_format.space_before = Pt(10)
            run(h, b.get("text"), True, 12, green)
        elif kind in ("paragraph", "letter"):
            run(d.add_paragraph(), b.get("text"), size=10.5 if kind == "letter" else 10)
        elif kind == "note":
            n = d.add_paragraph()
            n.paragraph_format.left_indent = Cm(0.4)
            run(n, b.get("text"), size=9, color=RGBColor(0x3E, 0x4C, 0x59))
        elif kind == "signature":
            s = d.add_paragraph("\n\n")
            run(s, "______________________________\n" + (b.get("text") or "Authorised signatory"), size=9)
        elif kind in ("bullets", "numbered"):
            for i, item in enumerate(b.get("items", []), 1):
                try:
                    li = d.add_paragraph(style="List Bullet" if kind == "bullets" else "List Number")
                    run(li, item)
                except KeyError:
                    run(d.add_paragraph(), ("• " if kind == "bullets" else f"{i}. ") + str(item))
        elif kind == "image":
            width = (lk["w"] - 36) / 10 * max(8, min(int(b.get("width") or 60), 100)) / 100
            if picture(b.get("src"), width) and b.get("caption"):
                run(d.add_paragraph(), b["caption"], size=8.5, color=RGBColor(0x61, 0x6E, 0x7C))
        elif kind == "timetable":
            cols, rows = timetable_grid(b)
            if cols and rows:
                if b.get("title"):
                    run(d.add_paragraph(), b["title"], True, 11, green)
                tb = d.add_table(rows=1, cols=len(cols) + 1)
                tb.style = "Table Grid"
                for c, h in zip(tb.rows[0].cells, [b.get("corner") or ""] + cols):
                    shade(c, lk["accent"].lstrip("#").upper())
                    run(c.paragraphs[0], h, True, 9, RGBColor(255, 255, 255))
                colour = {}
                for label, cells in rows:
                    rc = tb.add_row().cells
                    run(rc[0].paragraphs[0], label, True, 8.5)
                    for c, v in zip(rc[1:], cells):
                        k = subject_key(v)
                        if k:
                            colour.setdefault(k, PASTELS[len(colour) % len(PASTELS)])
                            shade(c, colour[k].lstrip("#").upper())
                        c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
                        run(c.paragraphs[0], v, size=8.5)
                for x in b.get("legend") or []:
                    if isinstance(x, (list, tuple)) and len(x) >= 2:
                        run(d.add_paragraph(), f"{x[0]}: {x[1]}", size=8.5)
                d.add_paragraph()
        elif kind == "page_break":
            d.add_page_break()
        elif kind == "spacer":
            d.add_paragraph()
        elif kind == "keyvalues":
            table([[k, v] for k, v in b.get("items", [])], ["l", "l"])
        elif kind == "stats":
            items = b.get("items", [])
            table([[s.get("value") for s in items]], ["l"] * len(items), header=[s.get("label") for s in items])
        elif kind == "bar_chart":
            items = b.get("items", [])
            top = max([float(i.get("value") or 0) for i in items] + [1e-9])
            table([[i.get("label"), "█" * max(1, round(float(i.get("value") or 0) / top * 24)),
                    inr(i.get("value")) if b.get("money", True) else i.get("value")] for i in items], ["l", "l", "r"], caption=b.get("title"))
        elif kind == "table":
            cols = b.get("columns", [])
            rows = [[_cell(v, c.get("kind", "text")) for c, v in zip(cols, r)] for r in b.get("rows", [])]
            tot = [_cell(v, c.get("kind", "text")) for c, v in zip(cols, b["total_row"])] if b.get("total_row") else None
            table(rows or [[b.get("empty") or "Nothing to show"] + [""] * (len(cols) - 1)], ["r" if _align(c) == "r" else "l" for c in cols],
                  header=[c.get("label") for c in cols] if any(str(c.get("label") or "").strip() for c in cols) else None,
                  total=tot, caption=b.get("caption"))
    if spec.get("footer"):
        f = sec.footer.paragraphs[0]
        run(f, spec["footer"], size=8, color=RGBColor(0x7B, 0x87, 0x94))
    d.save(path)
    return {"pages": None}


def render(spec: dict, path: str, fmt: str = "pdf") -> dict:
    spec = {**spec, "blocks": [b for b in spec.get("blocks", []) if b.get("type") in BLOCK_TYPES]}
    return to_docx(spec, path) if fmt == "docx" else to_pdf(spec, path)
