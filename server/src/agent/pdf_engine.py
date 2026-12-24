"""Work on PDF files a person sends: join them, split them, reorder, rotate, delete or add pages, put text, a logo, a signature,
a watermark or page numbers on pages, turn photos into a PDF, and say what a PDF holds (pages, sizes, form fields).

One file, two homes: the hosted sandbox runs it (its source travels with each job, like doc_engine.py) and Smara Desktop imports
it (src/smara/pdf_engine.py is the same file; a test keeps them equal). It needs only pypdf, reportlab and Pillow, and never the
network. The original files are never changed: every result is a new file, read back and checked before it is offered.

    run(op, files, args) -> {"files": [(name, bytes)], ...facts}      files: [(name, bytes)], PDFs or pictures
    run("look", [sample]) -> {"look": {...}, "logo": bytes | None}     the format of a sample they like, to make theirs that way
    main(spec_path)      sandbox entry: {"op", "inputs": ["in/a.pdf"], "args", "out_name"} -> files in out/, facts as RESULT
"""
from __future__ import annotations

import io
import json
import re
from pathlib import Path

OPS = ("merge", "split", "pages", "stamp", "info", "look")
MAX_FILES, MAX_PAGES, MAX_BYTES = 20, 400, 40 * 1024 * 1024
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".heic")
MM = 72 / 25.4
A4 = (595.28, 841.89)
POSITIONS = ("top-left", "top", "top-right", "center", "bottom-left", "bottom", "bottom-right")
_LATIN = re.compile(r"^[\x09\x0a\x0d\x20-\x7e\xa0-\xff₹–—‘’“”•…]*$")


class PdfError(ValueError):
    """A plain message for the person (and the model): what was wrong and what to give instead."""


# ------------------------------------------------------------------------------------------------ reading what was sent
def _is_pdf(name: str, data: bytes) -> bool:
    return data[:1024].lstrip().startswith(b"%PDF") or name.lower().endswith(".pdf")


def _reader(name: str, data: bytes, password: str = ""):
    from pypdf import PdfReader
    try:
        r = PdfReader(io.BytesIO(data), strict=False)
    except Exception as e:
        raise PdfError(f"{name} could not be opened as a PDF ({type(e).__name__}); ask for the file again") from None
    if r.is_encrypted:
        try:
            ok = r.decrypt(password or "")
        except Exception:
            ok = 0
        if not ok:
            raise PdfError(f"{name} is locked with a password: ask for it and call again with password")
    return r


def _picture_pdf(name: str, data: bytes, fit: str = "a4") -> bytes:
    """A photo or scan as one PDF page: A4 turned to suit the picture, the picture as large as fits with a small margin."""
    from PIL import Image, ImageOps
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
    except Exception:
        raise PdfError(f"{name} is not a PDF or a picture this can read (PNG, JPG, WebP, BMP, GIF, TIFF)") from None
    if img.mode not in ("RGB", "L"):
        bg = Image.new("RGB", img.size, "white")
        bg.paste(img, mask=img.convert("RGBA").split()[-1])
        img = bg
    w, h = img.size
    if fit == "picture":
        pw, ph, margin = w * 0.75, h * 0.75, 0
    else:
        pw, ph = (A4[1], A4[0]) if w > h else A4
        margin = 10 * MM
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(pw, ph))
    scale = min((pw - 2 * margin) / w, (ph - 2 * margin) / h)
    dw, dh = w * scale, h * scale
    c.drawImage(ImageReader(img), (pw - dw) / 2, (ph - dh) / 2, dw, dh)
    c.showPage()
    c.save()
    return buf.getvalue()


def _as_pdf(name: str, data: bytes, password: str = "", fit: str = "a4"):
    if _is_pdf(name, data):
        return _reader(name, data, password)
    from pypdf import PdfReader
    return PdfReader(io.BytesIO(_picture_pdf(name, data, fit)))


def _page_list(value, n: int, what: str) -> list[int]:
    """[3, 1, '5-7', '9-'] or '1,3,5-7' -> page numbers (1-based), each checked against the file."""
    if value in (None, "", []):
        return []
    items = value if isinstance(value, list) else str(value).split(",")
    out = []
    for it in items:
        s = str(it).strip().lower().replace(" ", "")
        if not s:
            continue
        if s in ("all", "*"):
            out += list(range(1, n + 1))
            continue
        if s == "last":
            out.append(n)
            continue
        m = re.fullmatch(r"(\d+)?-(\d+|last)?", s)
        if m and (m.group(1) or m.group(2)):
            a = int(m.group(1) or 1)
            b = n if m.group(2) in (None, "last") else int(m.group(2))
            if a > b:
                raise PdfError(f"{what}: {it!r} runs backwards")
            out += list(range(a, b + 1))
            continue
        if not s.isdigit():
            raise PdfError(f"{what}: {it!r} is not a page number (use 3, '2-5', '7-' or 'last')")
        out.append(int(s))
    bad = [p for p in out if p < 1 or p > n]
    if bad:
        raise PdfError(f"{what}: page {bad[0]} does not exist; the file has {n} page{'s' * (n != 1)}")
    return out


def _bytes(writer) -> bytes:
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _stem(name: str) -> str:
    return re.sub(r"[^\w\-]+", "_", Path(name).stem).strip("_")[:60] or "file"


def _mm(v: float) -> float:
    return round(v / MM, 1)


# ------------------------------------------------------------------------------------------------ operations
def merge(files: list, args: dict) -> dict:
    """Join PDFs and pictures in the order given. at=n puts the 2nd and later files after page n of the first (insert pages)."""
    from pypdf import PdfWriter
    if len(files) < 2 and not any(not _is_pdf(n, d) for n, d in files):
        raise PdfError("merge needs two or more files (PDFs or photos); for one photo it makes a PDF of it")
    fit = "picture" if args.get("fit") == "picture" else "a4"
    readers = [(_stem(n), _as_pdf(n, d, args.get("password", ""), fit)) for n, d in files]
    w = PdfWriter()
    at = args.get("at")
    if at not in (None, ""):
        first = readers[0][1]
        n0 = len(first.pages)
        if not str(at).isdigit() or not 0 <= int(at) <= n0:
            raise PdfError(f"at must be a page number of the first file, 0 to {n0} (0 = before page 1)")
        at = int(at)
        w.append(first, pages=list(range(0, at)))
        for _, r in readers[1:]:
            w.append(r)
        w.append(first, pages=list(range(at, n0)))
    else:
        for _, r in readers:
            w.append(r)
    expect = sum(len(r.pages) for _, r in readers)
    name = args.get("_out") or (f"{readers[0][0]}_merged.pdf" if len(readers) > 1 else f"{readers[0][0]}.pdf")
    return {"files": [(name, _bytes(w))], "expect_pages": [expect],
            "joined": [f"{n} ({len(r.pages)} page{'s' * (len(r.pages) != 1)})" for n, r in readers]}


def split(files: list, args: dict) -> dict:
    """One file into several: ranges ['1-3', '4-'] each become a file; without ranges, every page becomes its own file."""
    from pypdf import PdfWriter
    name, data = files[0]
    r = _as_pdf(name, data, args.get("password", ""))
    n = len(r.pages)
    ranges = args.get("ranges") or []
    if isinstance(ranges, str):
        ranges = [x for x in ranges.split(";")] if ";" in ranges else [x for x in ranges.split(",")]
    groups = [_page_list(x, n, "ranges") for x in ranges] if ranges else [[p] for p in range(1, n + 1)]
    groups = [g for g in groups if g]
    if not groups:
        raise PdfError("ranges: give the parts like ['1-3', '4-6'] (or leave it out for one file per page)")
    if len(groups) > 60:
        raise PdfError(f"that makes {len(groups)} files; give ranges so there are at most 60")
    out, stem = [], _stem(args.get("_out") or name)
    for i, g in enumerate(groups, 1):
        w = PdfWriter()
        for p in g:
            w.add_page(r.pages[p - 1])
        label = f"p{g[0]}" if len(g) == 1 else f"p{g[0]}-{g[-1]}" if g == list(range(g[0], g[-1] + 1)) else f"part{i}"
        out.append((f"{stem}_{label}.pdf", _bytes(w)))
    return {"files": out, "expect_pages": [len(g) for g in groups], "parts": [f"pages {', '.join(map(str, g)) if len(g) < 6 else f'{g[0]} to {g[-1]}'}" for g in groups]}


def pages(files: list, args: dict) -> dict:
    """Keep, delete, reorder, rotate pages and add blank ones. Page numbers are the ORIGINAL file's numbers.
    order: the new order (pages left out are dropped; a page may repeat); delete: pages to drop; rotate: 90 | 180 | 270 (or -90)
    for rotate_pages (default all); blank_after: add a blank page after these pages (0 = at the start)."""
    from pypdf import PdfWriter
    name, data = files[0]
    r = _as_pdf(name, data, args.get("password", ""))
    n = len(r.pages)
    order = _page_list(args.get("order"), n, "order") or list(range(1, n + 1))
    drop = set(_page_list(args.get("delete"), n, "delete"))
    order = [p for p in order if p not in drop]
    if not order:
        raise PdfError("that would leave no pages")
    rot = args.get("rotate")
    deg = 0
    if rot not in (None, "", 0):
        try:
            deg = int(rot) % 360
        except (TypeError, ValueError):
            deg = -1
        if deg not in (90, 180, 270):
            raise PdfError("rotate must be 90, 180 or 270 (clockwise; -90 turns left)")
    turn = set(_page_list(args.get("rotate_pages"), n, "rotate_pages") or range(1, n + 1)) if deg else set()
    blanks = args.get("blank_after") or []
    blanks = [blanks] if isinstance(blanks, (int, str)) else blanks
    try:
        blank_after = [int(b) for b in blanks]
    except (TypeError, ValueError):
        raise PdfError("blank_after: page numbers, like [2] (0 = a blank first page)") from None
    if any(b < 0 or b > n for b in blank_after):
        raise PdfError(f"blank_after: page numbers 0 to {n}")
    w = PdfWriter()

    def blank_like(p):
        box = r.pages[(p or 1) - 1].mediabox
        w.add_blank_page(float(box.width), float(box.height))
    for _ in range(blank_after.count(0)):
        blank_like(order[0])
    for p in order:
        page = w.add_page(r.pages[p - 1])
        if p in turn:
            page.rotate(deg)
        for _ in range(blank_after.count(p)):
            blank_like(p)
    did = []
    if args.get("order"):
        did.append("new order " + ", ".join(map(str, order[:40])))
    if drop:
        did.append("removed page" + "s" * (len(drop) > 1) + " " + ", ".join(map(str, sorted(drop))))
    if deg:
        did.append(f"turned {'all pages' if len(turn) == n else ('page ' if len(turn) == 1 else 'pages ') + ', '.join(map(str, sorted(turn)))} {deg} degrees")
    if blank_after:
        did.append(f"{len(blank_after)} blank page{'s' * (len(blank_after) > 1)} added")
    if not did:
        raise PdfError("nothing to change: give order, delete, rotate or blank_after")
    out = args.get("_out") or f"{_stem(name)}_edited.pdf"
    return {"files": [(out, _bytes(w))], "expect_pages": [len(order) + len(blank_after)], "changed": did}


def _color(value, default=(0.1, 0.1, 0.1)):
    s = str(value or "").strip().lstrip("#")
    names = {"red": "c62828", "blue": "1f4e9c", "green": "1e7b45", "grey": "777777", "gray": "777777", "black": "111111", "orange": "d9581f"}
    s = names.get(s.lower(), s)
    if re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return tuple(int(s[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return default


def _place(position: str, pw: float, ph: float, w: float, h: float, margin: float) -> tuple[float, float]:
    """Lower-left corner of a w x h box at a named spot on a pw x ph page."""
    pos = position if position in POSITIONS else "bottom-right"
    x = margin if "left" in pos else pw - margin - w if "right" in pos else (pw - w) / 2
    y = ph - margin - h if pos.startswith("top") else margin if pos.startswith("bottom") else (ph - h) / 2
    return x, y


def stamp(files: list, args: dict) -> dict:
    """Put words, a picture (logo, signature, stamp), a watermark or page numbers on pages of an existing PDF. The page's own
    content is not changed; the stamp is drawn on top. files[0] is the PDF, files[1] the picture when there is one."""
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    name, data = files[0]
    if not _is_pdf(name, data):
        raise PdfError(f"{name} is not a PDF: to make a PDF from photos use op merge")
    r = _reader(name, data, args.get("password", ""))
    n = len(r.pages)
    text = str(args.get("text") or "").strip()
    watermark = str(args.get("watermark") or "").strip()
    numbers = args.get("page_numbers")
    picture = files[1] if len(files) > 1 else None
    if not (text or watermark or numbers or picture):
        raise PdfError("nothing to put on the pages: give text, watermark, page_numbers or a picture")
    for words in (text, watermark, numbers if isinstance(numbers, str) else ""):
        if words and not _LATIN.match(words):
            raise PdfError("Hindi, Gujarati and other non-English letters cannot be stamped onto an existing PDF (they would not join "
                           "correctly). Use English words, or make a new document instead")
    which = set(_page_list(args.get("on_pages"), n, "on_pages") or range(1, n + 1))
    position = str(args.get("position") or "").lower().replace("_", "-").replace(" ", "-")
    margin = float(args.get("margin_mm") or 12) * MM
    size = max(5.0, min(float(args.get("size") or 11), 160.0))
    color = _color(args.get("color"))
    opacity = max(0.05, min(float(args.get("opacity") or 1), 1.0))
    img = None
    if picture:
        from PIL import Image, ImageOps
        try:
            pil = ImageOps.exif_transpose(Image.open(io.BytesIO(picture[1])))
        except Exception:
            raise PdfError(f"{picture[0]} is not a picture this can read (PNG or JPG)") from None
        if pil.mode not in ("RGB", "RGBA", "L", "LA"):
            pil = pil.convert("RGBA")
        img = (ImageReader(pil), pil.size)
    width_mm = float(args.get("width_mm") or 35)
    w = PdfWriter(clone_from=r)
    numbered = 0
    for i, page in enumerate(w.pages, 1):
        if i not in which:
            continue
        if page.get("/Rotate"):
            page.transfer_rotation_to_content()
        pw, ph = float(page.mediabox.width), float(page.mediabox.height)
        ox, oy = float(page.mediabox.left), float(page.mediabox.bottom)
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(pw, ph))
        c.setFillColorRGB(*color)
        if watermark:
            c.saveState()
            c.setFillAlpha(min(opacity, 0.25) if args.get("opacity") is None else opacity)
            wsize = float(args.get("size") or 0) or min(96.0, max(24.0, (pw ** 2 + ph ** 2) ** 0.5 / max(len(watermark), 4) * 1.25))
            c.setFont("Helvetica-Bold", wsize)
            c.translate(pw / 2, ph / 2)
            c.rotate(45 if ph >= pw else 30)
            c.drawCentredString(0, -wsize / 3, watermark)
            c.restoreState()
        c.setFillAlpha(opacity)
        if img is not None:
            iw, ih = img[1]
            dw = width_mm * MM
            dh = dw * ih / iw
            if args.get("x_mm") is not None and args.get("y_mm") is not None:
                x, y = float(args["x_mm"]) * MM, ph - float(args["y_mm"]) * MM - dh
            else:
                x, y = _place(position or "bottom-right", pw, ph, dw, dh, margin)
            c.drawImage(img[0], x, y, dw, dh, mask="auto")
        if text:
            c.setFont("Helvetica-Bold" if args.get("bold") else "Helvetica", size)
            lines = text.splitlines()[:12]
            tw = max(c.stringWidth(ln, c._fontname, size) for ln in lines)
            th = size * 1.25 * len(lines)
            if args.get("x_mm") is not None and args.get("y_mm") is not None and img is None:
                x, y = float(args["x_mm"]) * MM, ph - float(args["y_mm"]) * MM - th
            else:
                x, y = _place(position or "top-right", pw, ph, tw, th, margin)
                if img is not None and (position or "bottom-right") == (args.get("text_position") or position or "bottom-right"):
                    y = max(margin * 0.4, y - size * 1.4)             # under the picture, not on it
            for k, ln in enumerate(lines):
                lw = c.stringWidth(ln, c._fontname, size)
                lx = x + (tw - lw) if "right" in (position or "top-right") else x + (tw - lw) / 2 if position in ("top", "bottom", "center") else x
                c.drawString(lx, y + th - size * 1.25 * (k + 1) + size * 0.25, ln)
        if numbers:
            numbered += 1
            fmt = numbers if isinstance(numbers, str) and "{n}" in numbers else "Page {n} of {total}"
            label = fmt.replace("{n}", str(i)).replace("{total}", str(n))
            c.setFont("Helvetica", float(args.get("number_size") or 9))
            nx = {"bottom-left": margin, "bottom-right": pw - margin}.get(str(args.get("number_position") or "bottom"), pw / 2)
            if nx == pw / 2:
                c.drawCentredString(nx, margin * 0.6, label)
            elif nx == margin:
                c.drawString(nx, margin * 0.6, label)
            else:
                c.drawRightString(nx, margin * 0.6, label)
        c.showPage()
        c.save()
        over = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
        if ox or oy:
            from pypdf import Transformation
            over.add_transformation(Transformation().translate(ox, oy))
        page.merge_page(over)
    out = args.get("_out") or f"{_stem(name)}_stamped.pdf"
    did = [x for x in (f"text '{text.splitlines()[0][:60]}'" if text else "", f"watermark '{watermark[:40]}'" if watermark else "",
                       f"picture {picture[0]}" if picture else "", "page numbers" if numbers else "") if x]
    return {"files": [(out, _bytes(w))], "expect_pages": [n], "expect_text": [t for t in (text.splitlines()[0][:40] if text else "", watermark[:20]) if t],
            "changed": did, "on_pages": "all" if len(which) == n else sorted(which)}


def info(files: list, args: dict) -> dict:
    """Pages, page sizes, turned pages, form fields (with their current values), and whether the pages have text or are scans."""
    out = []
    for name, data in files[:MAX_FILES]:
        if not _is_pdf(name, data):
            out.append({"file": name, "kind": "picture"})
            continue
        r = _reader(name, data, args.get("password", ""))
        sizes = {}
        for p in r.pages:
            b = p.mediabox
            sizes.setdefault(_size_name(float(b.width), float(b.height)), 0)
            sizes[_size_name(float(b.width), float(b.height))] += 1
        text_pages = 0
        for p in r.pages[:10]:
            try:
                text_pages += len((p.extract_text() or "").strip()) > 20
            except Exception:
                pass
        fields = {}
        try:
            for k, v in (r.get_fields() or {}).items():
                fields[k] = {"value": str(v.get("/V") or ""), "type": str(v.get("/FT") or "").lstrip("/")}
                opts = v.get("/_States_") or v.get("/Opt")
                if opts:
                    fields[k]["choices"] = [str(o) for o in list(opts)[:12]]
        except Exception:
            pass
        out.append({"file": name, "pages": len(r.pages), "page_sizes": sizes,
                    "turned_pages": [i for i, p in enumerate(r.pages, 1) if p.get("/Rotate")][:40],
                    "form_fields": dict(list(fields.items())[:60]),
                    "has_text": text_pages > 0 if len(r.pages) else False})
    return {"files": [], "info": out}


def _size_name(w: float, h: float) -> str:
    a, b = sorted((w, h))
    for label, (x, y) in {"A4": (595, 842), "A3": (842, 1191), "A5": (420, 595), "Letter": (612, 792), "Legal": (612, 1008)}.items():
        if abs(a - x) < 6 and abs(b - y) < 6:
            return label + (" landscape" if w > h else "")
    return f"{_mm(w):g} x {_mm(h):g} mm"


# ------------------------------------------------------------------------------------------------ learning a format
_TITLE = re.compile(r"(tax\s+)?(invoice|bill|receipt|quotation|estimate|certificate|statement|letter|report|timetable|time table)[\s:.]*", re.I)
_SERIF = re.compile(r"times|serif|georgia|garamond|cambria|book|roman|palatino|baskerville", re.I)


def _rgb(op: bytes, a: list):
    try:
        v = [float(x) for x in a]
    except (TypeError, ValueError):
        return None
    if op in (b"rg", b"sc", b"scn") and len(v) == 3:
        return tuple(v)
    if op in (b"g",) and len(v) == 1:
        return (v[0],) * 3
    if op == b"k" and len(v) == 4:
        c, m, y, k = v
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return None


def _hex(c) -> str:
    return "#" + "".join(f"{max(0, min(255, round(x * 255))):02x}" for x in c)


def _vivid(c) -> bool:
    """A colour someone chose (a brand colour), not black, white or grey, and dark enough to carry white words."""
    hi, lo = max(c), min(c)
    return hi - lo > 0.18 and 0.12 < (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) < 0.72


def _pick_colour(weights: dict) -> str | None:
    vivid = {k: v * (max(k) - min(k)) for k, v in weights.items() if _vivid(k)}
    return _hex(max(vivid, key=vivid.get)) if vivid else None


def look(files: list, args: dict) -> dict:
    """The look of a sample: page size and turn, its main colour, serif or not, the letterhead's name and line, and the logo
    (the first small picture on page 1). A photo of a sample gives its colour and turn only. Nothing is saved here."""
    name, data = files[0]
    found = {}
    if not _is_pdf(name, data):
        from PIL import Image, ImageOps
        try:
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        except Exception:
            raise PdfError(f"{name} is not a PDF or a picture this can read") from None
        found["landscape"] = img.width > img.height
        small = img.resize((80, max(1, round(80 * img.height / img.width))))
        counts = {}
        for (r, g, b_) in small.getdata():
            key = (round(r / 32) * 32 / 255, round(g / 32) * 32 / 255, round(b_ / 32) * 32 / 255)
            counts[key] = counts.get(key, 0) + 1
        if (c := _pick_colour(counts)):
            found["accent"] = c
        return {"files": [], "look": found, "logo": None, "from": "picture",
                "note": "From a photo only the colour and page turn can be taken; read it for the layout and letterhead words."}
    r = _reader(name, data, args.get("password", ""))
    page = r.pages[0]
    box = page.mediabox
    pw, ph = float(box.width), float(box.height)
    found["landscape"] = pw > ph
    size = _size_name(pw, ph).split()[0]
    if size in ("A4", "A5", "Letter"):
        found["page"] = size
    weights, pieces, fonts = {}, [], {}
    state = {"fill": (0, 0, 0)}

    def before(op, operands, cm, tm):
        c = _rgb(op, operands)
        if c is not None:
            state["fill"] = c
        elif op in (b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
            weights[state["fill"]] = weights.get(state["fill"], 0) + 40

    def text(t, cm, tm, font, fsize):
        if not t or not t.strip():
            return
        scale = abs(tm[3] * cm[3]) or abs(tm[0] * cm[0]) or 1
        sz = float(fsize or 0) * scale
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        pieces.append((sz, y, t.strip()))
        weights[state["fill"]] = weights.get(state["fill"], 0) + len(t.strip()) * max(sz, 1) / 10
        base = str((font or {}).get("/BaseFont") or "")
        fonts[base] = fonts.get(base, 0) + len(t) * max(sz, 1)
    try:
        page.extract_text(visitor_operand_before=before, visitor_text=text)
    except Exception:
        pass
    if (c := _pick_colour(weights)):
        found["accent"] = c
    if fonts:
        found["font"] = "serif" if _SERIF.search(max(fonts, key=fonts.get)) else "sans"
    top = sorted([p for p in pieces if p[1] > ph * 0.78 and p[0] > 0 and not _TITLE.fullmatch(p[2])], key=lambda p: -p[1])
    if top:
        biggest = max(p[0] for p in top)
        head = [p for p in top if p[0] >= biggest * 0.95]
        if biggest >= 13:
            found["letterhead"] = " ".join(p[2] for p in head)[:80]
            under = [p[2] for p in top if p[0] < biggest * 0.95 and head[-1][1] - biggest * 3 < p[1] < head[-1][1]][:1]
            if under:
                found["line"] = " · ".join(under)[:160]
    logo = None
    try:
        for im in page.images:
            pic = im.image
            w, h = pic.size
            if 24 <= w <= 2400 and 24 <= h <= 2400 and 0.2 <= w / h <= 5:
                buf = io.BytesIO()
                (pic if pic.mode in ("RGB", "RGBA", "L", "LA") else pic.convert("RGBA")).save(buf, "PNG")
                if buf.tell() <= 1024 * 1024:
                    logo = buf.getvalue()
                    break
    except Exception:
        logo = None
    return {"files": [], "look": found, "logo": logo, "from": "pdf",
            "note": "Check this with the person before saving: the colour, letterhead words and logo were read from page 1 of their sample."}


# ------------------------------------------------------------------------------------------------ the one way in
def _check(result: dict) -> dict:
    """Read every new file back: it opens, has the pages it should, and a stamp's words are on its first stamped page."""
    from pypdf import PdfReader
    made = []
    for k, (name, data) in enumerate(result["files"]):
        try:
            r = PdfReader(io.BytesIO(data))
            got = len(r.pages)
        except Exception as e:
            raise PdfError(f"the new file did not open again ({type(e).__name__}); nothing was kept") from None
        want = (result.get("expect_pages") or [None] * len(result["files"]))[k]
        if want is not None and got != want:
            raise PdfError(f"the new file has {got} pages instead of {want}; nothing was kept")
        made.append({"name": name, "pages": got, "bytes": len(data)})
        on = result.get("on_pages")
        first = 1 if on in (None, "all") else on[0]
        for words in result.get("expect_text") or []:
            seen = re.sub(r"\s+", "", r.pages[first - 1].extract_text() or "")
            if re.sub(r"\s+", "", words) not in seen:
                raise PdfError("the stamped words could not be read back from the new file; nothing was kept")
    result = {k: v for k, v in result.items() if k not in ("expect_pages", "expect_text")}
    result["made"] = made
    result["verified"] = True
    return result


def run(op: str, files: list, args: dict | None = None) -> dict:
    args = dict(args or {})
    if op not in OPS:
        raise PdfError(f"op must be one of {', '.join(OPS)}")
    if not files:
        raise PdfError("give the file(s) to work on")
    if len(files) > MAX_FILES:
        raise PdfError(f"at most {MAX_FILES} files at once")
    if sum(len(d) for _, d in files) > MAX_BYTES:
        raise PdfError("the files add up to more than 40 MB")
    total = 0
    for name, data in files:
        if _is_pdf(name, data):
            try:
                total += len(_reader(name, data, args.get("password", "")).pages)
            except PdfError:
                raise
    if total > MAX_PAGES:
        raise PdfError(f"the files have {total} pages; this works on up to {MAX_PAGES} at once")
    out = {"merge": merge, "split": split, "pages": pages, "stamp": stamp, "info": info, "look": look}[op](files, args)
    return _check(out) if out.get("files") else out


def main(spec_path: str) -> dict:
    """Sandbox entry. Errors come back as {'error': ...} so the model can fix its call."""
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    try:
        files = [(Path(p).name, Path(p).read_bytes()) for p in spec.get("inputs") or []]
        res = run(spec.get("op", ""), files, {**(spec.get("args") or {}), "_out": spec.get("out_name") or None})
    except PdfError as e:
        return {"error": str(e)}
    Path("out").mkdir(exist_ok=True)
    for name, data in res.pop("files", []):
        Path("out", name).write_bytes(data)
    if res.get("logo"):
        Path("out", "logo.png").write_bytes(res["logo"])
        res["logo"] = "logo.png"
    return res
