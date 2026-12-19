"""Edit a PDF or Word file the owner sent, in place: put new words where the old ones were and leave everything else as it was.

Runs inside the sandbox (its source travels with each job, like sheet_engine.py). A PDF keeps its logos, borders, fonts and layout:
the old words are taken out of the page's drawing instructions (or, when that cannot be done cleanly, covered with the page's
own background colour) and the new words are written at the same place, size and alignment. Every result is checked by reading
the saved file back: the new words are there, the old ones are gone, and every other character is where it was. A Word file is
changed paragraph by paragraph, keeping each run's formatting; headers, footers, tables and text boxes are included.

spec: {"src": "in/<name>", "dst": "out/<name>", "replacements": [{"find", "replace", "page"?, "occurrence"?: n | "all"}],
       "fields": {name: value}?, "keep_pages": [1, ...]?, "preview": bool}
"""
import glob
import io
import json
import os
import re
import sys
from pathlib import Path

MAX_REPLACEMENTS = 40
MAX_PAGES = 60
INDIC = re.compile(r"[\u0900-\u0DFF]")
_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2018": "'", "\u2019": "'", "\u2013": "-", "\u2014": "-",
                         "\u2212": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " "})


def norm(s: str) -> str:
    """Same length as `s`: curly quotes, dashes and odd spaces become plain ones, so a find written with straight quotes matches."""
    return str(s).translate(_QUOTES)


def _words(text: str) -> set:
    return {w for w in re.findall(r"\w+", norm(text).lower()) if len(w) > 1}


def finder(find: str, flags: int = 0):
    parts = [re.escape(p) for p in norm(find).split()]
    return re.compile(r"\s+".join(parts), flags) if parts else None


def spans(text: str, find: str) -> list[tuple[int, int]]:
    """Where `find` occurs in `text`: exact case first, then ignoring case."""
    t = norm(text)
    for flags in (0, re.IGNORECASE):
        rx = finder(find, flags)
        found = [(m.start(), m.end()) for m in rx.finditer(t)] if rx else []
        if found:
            return found
    return []


def pick(found: list, occurrence):
    """The matches a replacement applies to, or an error string when the choice is ambiguous."""
    if len(found) <= 1 or occurrence == "all":
        return found
    if isinstance(occurrence, int) and 1 <= occurrence <= len(found):
        return [found[occurrence - 1]]
    return None


# ---------------------------------------------------------------------------------------------------------------- fonts

def _font_files() -> dict:
    roots = ["/usr/share/fonts", "/usr/local/share/fonts", "C:/Windows/Fonts", os.path.expanduser("~/.fonts")]
    files = {}
    for root in roots:
        for p in glob.glob(os.path.join(root, "**", "*.ttf"), recursive=True):
            files.setdefault(Path(p).name.lower(), p)
    return files


_STYLES = {"": ("regular", ""), "bold": ("bold", "b"), "italic": ("italic", "i"), "bolditalic": ("bolditalic", "z")}
_FAMILIES = {                       # (file name stem, style suffix index): Carlito is the free font with Calibri's exact widths
    "calibri": [("carlito", 0), ("calibri", 1)],
    "serif": [("liberationserif", 0), ("notoserif", 0), ("times", 1)],
    "sans": [("notosans", 0), ("liberationsans", 0), ("arial", 1)],
}


def _pick_font(files: dict, family: str, bold: bool, italic: bool):
    """A TrueType file close to the original's look: Carlito (or Calibri) for Calibri, a serif for Times, otherwise a plain sans."""
    style = ("bold" if bold else "") + ("italic" if italic else "")
    stems = {n[:-4].replace("-", "").replace("_", ""): path for n, path in files.items()}
    for fam in dict.fromkeys([family, "sans"]):
        for prefix, k in _FAMILIES[fam]:
            word = _STYLES[style][k]
            for stem in ([prefix + word] if k == 0 else [prefix + word, prefix + ("bi" if style == "bolditalic" else word)]):
                if stem in stems:
                    return stems[stem]
    return None


def _family_of(fontname: str) -> str:
    n = fontname.lower()
    if "calibri" in n or "carlito" in n:
        return "calibri"
    if "times" in n or "serif" in n and "sans" not in n or "georgia" in n or "garamond" in n or "cambria" in n:
        return "serif"
    return "sans"


# ---------------------------------------------------------------------------------------------------------------- pdf

def _rgb(color):
    if color is None:
        return (0.0, 0.0, 0.0)
    try:
        c = [float(x) for x in (color if isinstance(color, (list, tuple)) else [color])]
    except (TypeError, ValueError):
        return (0.0, 0.0, 0.0)
    if len(c) == 1:
        return (c[0], c[0], c[0])
    if len(c) == 3:
        return tuple(c)
    if len(c) == 4:
        k = c[3]
        return tuple((1 - min(1.0, v + k)) for v in c[:3])
    return (0.0, 0.0, 0.0)


def _line_text(line) -> tuple[str, list]:
    """The line's text and, for each character of it, the pdfplumber char it came from (None for a gap we turned into a space)."""
    text, owners, prev = [], [], None
    for ch in line["chars"]:
        if prev is not None and ch["text"] != " " and prev["text"] != " " and ch["x0"] - prev["x1"] > 0.12 * max(ch["size"], 1):
            text.append(" ")
            owners.append(None)
        text.append(ch["text"])
        owners.append(ch)
        prev = ch
    return "".join(text), owners


def _lines(page):
    out = []
    for line in page.extract_text_lines(return_chars=True, strip=False):
        t, owners = _line_text(line)
        if t.strip():
            out.append({"text": t, "owners": owners, "x0": line["x0"], "x1": line["x1"], "top": line["top"], "bottom": line["bottom"]})
    return out


def _compact_spans(owners: list, find: str) -> list[tuple[int, int]]:
    """Where `find` occurs among the line's characters, ignoring spaces on both sides (a PDF often has no space characters at all,
    only gaps), as indexes into `owners`."""
    letters = [(i, o) for i, o in enumerate(owners) if o is not None and o["text"].strip()]
    hay = norm("".join(o["text"] for _, o in letters))
    want = re.sub(r"\s+", "", norm(find))
    if not want:
        return []
    for flags in (0, re.IGNORECASE):
        found = [(letters[m.start()][0], letters[m.end() - 1][0] + 1) for m in re.finditer(re.escape(want), hay, flags)]
        if found:
            return found
    return []


def _matches_on(page, find: str) -> list[dict]:
    """Every place `find` occurs on the page, each with its box, font, size, colour and alignment."""
    found = []
    pc = page.width / 2
    for ln in _lines(page):
        for s, e in _compact_spans(ln["owners"], find):
            chars = [c for c in ln["owners"][s:e] if c is not None]
            if not chars:
                continue
            x0, x1 = min(c["x0"] for c in chars), max(c["x1"] for c in chars)
            first = chars[0]
            fname = re.sub(r"^[A-Z]{6}\+", "", str(first.get("fontname") or ""))
            low = fname.lower()
            found.append({"line": ln["text"], "x0": x0, "x1": x1, "top": min(c["top"] for c in chars), "bottom": max(c["bottom"] for c in chars),
                          "baseline": float(first["matrix"][5]) if first.get("matrix") else page.height - first["bottom"] + 0.2 * first["size"],
                          "size": float(first["size"]), "font": fname, "bold": "bold" in low or "black" in low,
                          "italic": "italic" in low or "oblique" in low, "color": _rgb(first.get("non_stroking_color")),
                          "centered": abs((x0 + x1) / 2 - pc) <= 4.5, "text": "".join(c["text"] for c in chars)})
    return found


def _background(page, m) -> tuple:
    cx, cy = (m["x0"] + m["x1"]) / 2, (m["top"] + m["bottom"]) / 2
    best = None
    for r in page.rects:
        if r.get("fill") and r["x0"] <= cx <= r["x1"] and r["top"] <= cy <= r["bottom"] and (r["x1"] - r["x0"]) > 2 and (r["bottom"] - r["top"]) > 2:
            area = (r["x1"] - r["x0"]) * (r["bottom"] - r["top"])
            if best is None or area < best[0]:
                best = (area, _rgb(r.get("non_stroking_color")))
    return best[1] if best else (1.0, 1.0, 1.0)


def _mult(a, b):
    """The matrix that applies a, then b (PDF row-vector convention)."""
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def _text_origins(operations) -> dict:
    """index of each text-showing operation -> where its first character starts on the page. Only the first show after a position
    is set is trusted (later ones start where the earlier text ended, which needs font widths)."""
    ident = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    cm, stack, tm, tlm, leading, fresh, out = ident, [], ident, ident, 0.0, False, {}
    for i, (args, op) in enumerate(operations):
        try:
            if op == b"q":
                stack.append(cm)
            elif op == b"Q" and stack:
                cm = stack.pop()
            elif op == b"cm":
                cm = _mult(tuple(float(a) for a in args), cm)
            elif op == b"BT":
                tm = tlm = ident
                fresh = True
            elif op == b"Tm":
                tm = tlm = tuple(float(a) for a in args)
                fresh = True
            elif op in (b"Td", b"TD"):
                tx, ty = float(args[0]), float(args[1])
                if op == b"TD":
                    leading = -ty
                tlm = _mult((1.0, 0.0, 0.0, 1.0, tx, ty), tlm)
                tm = tlm
                fresh = True
            elif op == b"TL":
                leading = float(args[0])
            elif op == b"T*":
                tlm = _mult((1.0, 0.0, 0.0, 1.0, 0.0, -leading), tlm)
                tm = tlm
                fresh = True
            elif op in (b"Tj", b"TJ", b"'", b'"'):
                if op in (b"'", b'"'):
                    tlm = _mult((1.0, 0.0, 0.0, 1.0, 0.0, -leading), tlm)
                    tm = tlm
                    fresh = True
                if fresh:
                    x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                    y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                    out[i] = (x, y)
                fresh = False
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _remove_text(page, reader, boxes) -> int:
    """Empty every text-showing operation of `page` whose first character starts inside one of `boxes` (x0, x1, baseline).
    Returns how many were emptied."""
    from pypdf.generic import ArrayObject, ByteStringObject, ContentStream
    cs = ContentStream(page.get_contents(), reader)
    ops = cs.operations
    origins = _text_origins(ops)
    n = 0
    for i, (x, y) in origins.items():
        if any(b[0] - 1.5 <= x <= b[1] + 1.5 and abs(y - b[2]) <= 2.5 for b in boxes):
            args, op = ops[i]
            if op == b"TJ":
                ops[i] = ([ArrayObject([])], op)
            else:
                ops[i] = ([ByteStringObject(b"")] if op == b"Tj" else args[:-1] + [ByteStringObject(b"")], op)
            n += 1
    if n:
        page.replace_contents(cs)
    return n


def _register(files: dict, cache: dict, family: str, bold: bool, italic: bool, text: str):
    """A reportlab font name for the style, registering a TrueType file when one is found; falls back to Helvetica."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    key = (family, bold, italic)
    if key not in cache:
        path = _pick_font(files, family, bold, italic)
        name = None
        if path:
            name = "E_" + re.sub(r"\W", "", Path(path).stem) + ("" if bold or italic else "_r")
            try:
                if name not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont(name, path))
            except Exception:
                name = None
        if not name:
            base = {"serif": "Times", "calibri": "Helvetica", "sans": "Helvetica"}[family]
            if base == "Times":
                name = {(False, False): "Times-Roman", (True, False): "Times-Bold", (False, True): "Times-Italic", (True, True): "Times-BoldItalic"}[(bold, italic)]
            else:
                name = {(False, False): "Helvetica", (True, False): "Helvetica-Bold", (False, True): "Helvetica-Oblique", (True, True): "Helvetica-BoldOblique"}[(bold, italic)]
        cache[key] = name
    return cache[key]


def _can_draw(name: str, text: str) -> bool:
    from reportlab.pdfbase import pdfmetrics
    try:
        f = pdfmetrics.getFont(name)
        face = getattr(f, "face", None)
        if face is not None and hasattr(face, "charToGlyph"):
            return all(ord(c) in face.charToGlyph or c in "\n" for c in text)
    except Exception:
        return True
    try:                                         # a built-in PDF font draws what Windows-1252 has (curly quotes, dashes, the euro sign)
        text.replace("\n", "").encode("cp1252")
        return True
    except UnicodeEncodeError:
        return False


def _fit(m, text: str, fontname: str, page_w: float, margin: float = 24.0):
    from reportlab.pdfbase.pdfmetrics import stringWidth
    size = m["size"]
    avail = page_w - 2 * margin
    w = stringWidth(text, fontname, size)
    floor = size * 0.7
    while w > avail and size > floor:
        size -= 0.25
        w = stringWidth(text, fontname, size)
    if w > avail or (not m["centered"] and m["x0"] + w > page_w - margin / 2):
        return None
    x = (m["x0"] + m["x1"]) / 2 - w / 2 if m["centered"] else m["x0"]
    return x, size, w


def _overlay(page_w, page_h, items):
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(page_w, page_h))
    for it in items:
        if it["kind"] == "cover":
            c.setFillColorRGB(*it["color"])
            c.setStrokeColorRGB(*it["color"])
            pad = 1.2
            c.rect(it["x0"] - pad, it["y0"] - pad, it["x1"] - it["x0"] + 2 * pad, it["y1"] - it["y0"] + 2 * pad, stroke=0, fill=1)
        else:
            c.setFillColorRGB(*it["color"])
            c.setFont(it["font"], it["size"])
            y = it["y"]
            for line in it["text"].split("\n"):
                c.drawString(it["x"], y, line)
                y -= it["size"] * 1.25
    c.save()
    buf.seek(0)
    return buf


def _extract(data: bytes, pages=None):
    """For each page: its characters as (text, x0, top) and its lines' text, read back with a different reader than the writer."""
    import pdfplumber
    out = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, p in enumerate(pdf.pages):
            if pages is not None and i not in pages:
                continue
            out.append({"chars": [(c["text"], c["x0"], c["top"]) for c in p.chars], "lines": [ln["text"] for ln in _lines(p)], "width": p.width, "height": p.height})
    return out


def _has_text(lines: list, text: str) -> bool:
    want = re.sub(r"\s+", "", norm(text)).lower()
    return bool(want) and any(want in re.sub(r"\s+", "", norm(ln)).lower() for ln in lines)


def _written(chars, it) -> bool:
    """Every character of the new words is on the page where it was drawn (checked by position, so it also holds when the old words
    are still underneath and the two read together as one jumbled line)."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    text = it["new"].replace("\n", " ")
    for i, ch in enumerate(text):
        if not ch.strip():
            continue
        x = it["draw_x"] + stringWidth(text[:i], it["font_name"], it["draw_size"])
        if not any(c[0] == ch and abs(c[1] - x) <= 1.6 and abs(c[2] - it["top"]) <= max(3.0, 0.6 * it["size"]) for c in chars):
            return False
    return True


def _near(chars, ch, tol=2.0) -> bool:
    return any(c[0] == ch[0] and abs(c[1] - ch[1]) <= tol and abs(c[2] - ch[2]) <= tol for c in chars)


def edit_pdf(spec: dict) -> dict:
    from pypdf import PdfReader, PdfWriter
    import pdfplumber
    src = Path(spec["src"]).read_bytes()
    reps = spec.get("replacements") or []
    keep = spec.get("keep_pages")
    fields = spec.get("fields") or {}
    reader = PdfReader(io.BytesIO(src))
    n_pages = len(reader.pages)
    if n_pages > MAX_PAGES:
        return {"error": f"the PDF has {n_pages} pages; this edits files of up to {MAX_PAGES} pages"}
    if keep is not None:
        if not isinstance(keep, list) or not keep or any(not isinstance(k, int) or k < 1 or k > n_pages for k in keep) or len(set(keep)) != len(keep):
            return {"error": f"keep_pages must be page numbers between 1 and {n_pages}, each once, like [1]"}
    files = _font_files()
    fcache: dict = {}
    plan, problems = [], []
    with pdfplumber.open(io.BytesIO(src)) as pdf:
        for ri, rep in enumerate(reps):
            find, new = str(rep.get("find") or ""), str(rep.get("replace") if rep.get("replace") is not None else "")
            if not find.strip():
                problems.append(f"replacement {ri + 1}: 'find' is empty")
                continue
            if INDIC.search(new):
                problems.append(f"replacement {ri + 1}: Hindi/Gujarati and other Indian-script text cannot be written into an existing PDF "
                                "(the letters would not join correctly). Ask the owner for the Word file, or make a new document with make_document")
                continue
            only = rep.get("page")
            pages = [only - 1] if isinstance(only, int) and 1 <= only <= n_pages else range(n_pages)
            hits = []
            for pi in pages:
                for m in _matches_on(pdf.pages[pi], find):
                    hits.append({**m, "page": pi})
            if not hits:
                near = []
                for pi in pages:
                    near += [f"p{pi + 1}: {ln['text'].strip()[:70]}" for ln in _lines(pdf.pages[pi]) if _words(find) & _words(ln["text"])]
                problems.append(f"replacement {ri + 1}: could not find {find!r} in the PDF's text" + (f" (lines with some of its words: {near[:5]})" if near else
                                " (a scanned or image-only page has no text to find; ask the owner for the original file)"))
                continue
            chosen = pick(hits, rep.get("occurrence"))
            if chosen is None:
                problems.append(f"replacement {ri + 1}: {find!r} appears {len(hits)} times ({[ (h['page'] + 1, h['line'].strip()[:50]) for h in hits[:6]]}); "
                                "give a longer 'find', or occurrence (1, 2, ...) or 'all'")
                continue
            for h in chosen:
                plan.append({**h, "new": new, "ri": ri, "bg": _background(pdf.pages[h["page"]], h)})
    if problems:
        return {"error": "; ".join(problems), "saved": False}
    if len(plan) > MAX_REPLACEMENTS:
        return {"error": f"at most {MAX_REPLACEMENTS} replacements in one call", "saved": False}
    # where each replacement will go, and whether it fits
    for it in plan:
        pw = float(reader.pages[it["page"]].mediabox.width)
        name = _register(files, fcache, _family_of(it["font"]), it["bold"], it["italic"], it["new"])
        if it["new"] and not _can_draw(name, it["new"]):
            name = _register(files, fcache, "sans", it["bold"], it["italic"], it["new"])
            if not _can_draw(name, it["new"]):
                problems.append(f"replacement {it['ri'] + 1}: the text has a character no available font can draw")
                continue
        fit = _fit(it, it["new"], name, pw) if it["new"] else (0, it["size"], 0)
        if fit is None:
            problems.append(f"replacement {it['ri'] + 1}: {it['new']!r} is too long to fit where {it['text']!r} was; use shorter words")
            continue
        it["font_name"], (it["draw_x"], it["draw_size"], it["draw_w"]) = name, fit
    if problems:
        return {"error": "; ".join(problems), "saved": False}
    preview = [{"replacement": it["ri"] + 1, "page": it["page"] + 1, "old": it["text"], "new": it["new"], "centered": it["centered"],
                "font": it["font"], "size": round(it["size"], 1)} for it in plan]
    if spec.get("preview"):
        return {"preview": True, "saved": False, "would_change": preview}
    # apply: take the old words out of the page (a page where that does not read back cleanly gets covers instead), then write the new ones
    by_page: dict = {}
    for it in plan:
        by_page.setdefault(it["page"], []).append(it)
    cover_only: set = set()
    for _ in range(2):
        writer = PdfWriter(clone_from=reader)
        removed = {}
        for pi, items in by_page.items():
            removed[pi] = 0 if pi in cover_only else _remove_text(writer.pages[pi], writer, [(i["x0"], i["x1"], i["baseline"]) for i in items])
        probe = _extract(_to_bytes(writer), {pi for pi, n in removed.items() if n})
        failed = {pi for pi, got in zip([pi for pi, n in removed.items() if n], probe)
                  if any(_has_text(got["lines"], i["text"]) for i in by_page[pi])}
        if not failed:
            break
        cover_only |= failed
    for pi, items in by_page.items():
        page = writer.pages[pi]
        draw = []
        for it in items:
            if removed.get(pi):
                it["removed"] = True
            else:
                draw.append({"kind": "cover", "x0": it["x0"], "x1": it["x1"], "y0": float(page.mediabox.height) - it["bottom"],
                             "y1": float(page.mediabox.height) - it["top"], "color": it["bg"]})
            if it["new"]:
                draw.append({"kind": "text", "x": it["draw_x"], "y": it["baseline"], "size": it["draw_size"], "font": it["font_name"],
                             "text": it["new"], "color": it["color"]})
        page.merge_page(PdfReader(_overlay(float(page.mediabox.width), float(page.mediabox.height), draw)).pages[0])
    if fields:
        form = reader.get_fields() or {}
        unknown = [k for k in fields if k not in form]
        if unknown:
            return {"error": f"this PDF has no form field named {unknown}; its fields are {list(form)[:30]}", "saved": False}
        for p in writer.pages:
            writer.update_page_form_field_values(p, {k: str(v) for k, v in fields.items()}, auto_regenerate=False)
        writer.set_need_appearances_writer(True)
    if keep is not None:
        final = PdfWriter()
        for k in keep:
            final.add_page(writer.pages[k - 1])
        writer = final
    out_bytes = _to_bytes(writer)
    return _check_pdf(spec, src, out_bytes, plan, keep, n_pages, fields)


def _to_bytes(writer) -> bytes:
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _check_pdf(spec, src, out_bytes, plan, keep, n_pages, fields) -> dict:
    """Read the saved file back and prove it: right page count, new words present, old words gone, every other character in place."""
    problems = []
    order = keep if keep is not None else list(range(1, n_pages + 1))
    before = _extract(src)
    after = _extract(out_bytes)
    if len(after) != len(order):
        problems.append(f"the saved file has {len(after)} pages, expected {len(order)}")
    changed = []
    for it in plan:
        if it["page"] + 1 not in order:
            continue                                  # a replacement on a page that was dropped
        a = after[order.index(it["page"] + 1)] if len(after) == len(order) else None
        if a is None:
            continue
        if it["new"] and "\n" not in it["new"] and not _written(a["chars"], it):
            problems.append(f"the new words {it['new']!r} are not readable on page {it['page'] + 1} of the saved file")
        changed.append({"page": it["page"] + 1, "old": it["text"], "new": it["new"], "old_text_removed": bool(it.get("removed"))})
    # nothing else moved: each character of the original that is outside every replaced box must still be where it was
    for k in order:
        a = after[order.index(k)] if len(after) == len(order) else None
        if a is None:
            continue
        boxes = [(it["x0"] - 3, it["x1"] + 3, it["top"] - 3, it["bottom"] + 3) for it in plan if it["page"] + 1 == k]
        lost = []
        for ch in before[k - 1]["chars"]:
            if any(b[0] <= ch[1] <= b[1] and b[2] <= ch[2] <= b[3] for b in boxes):
                continue
            if ch[0].strip() and not _near(a["chars"], ch):
                lost.append(ch[0])
        if lost:
            problems.append(f"page {k}: {len(lost)} other characters moved or went missing ({''.join(lost)[:30]!r})")
    covered = [c for c in changed if not c["old_text_removed"]]
    res = {"saved": not problems, "verified": not problems, "pages": len(after), "changes": changed}
    if fields:
        res["fields_set"] = list(fields)
    if covered:
        res["note"] = ("the old words are covered with the page's background but still inside the file: they would show if the text "
                       "were copied out of the PDF")
    if problems:
        res["error"] = "; ".join(problems)
    else:
        Path(spec["dst"]).parent.mkdir(parents=True, exist_ok=True)
        Path(spec["dst"]).write_bytes(out_bytes)
    return res


# ---------------------------------------------------------------------------------------------------------------- word

def _all_paragraphs(doc):
    """Every paragraph of a Word file: body, tables (nested), text boxes, headers and footers."""
    from docx.text.paragraph import Paragraph
    seen = set()        # the elements themselves, not id(): an lxml proxy that is freed can hand its id to the next paragraph
    roots = [doc.element.body]
    for s in doc.sections:
        for part in (s.header, s.footer, s.first_page_header, s.first_page_footer, s.even_page_header, s.even_page_footer):
            try:
                if not part.is_linked_to_previous:      # only a header or footer that exists: looking must not add empty ones to the file
                    roots.append(part._element)
            except Exception:
                continue
    for root in roots:
        for p in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
            if p in seen:
                continue
            seen.add(p)
            yield Paragraph(p, None)


def _ptext(par) -> str:
    return "".join(r.text for r in par.runs)


def _replace_span(par, s: int, e: int, new: str) -> None:
    """Put `new` where characters s..e of the paragraph's run text are, keeping the formatting of the run the match starts in."""
    runs = par.runs
    pos, first, last = 0, None, None
    bounds = []
    for r in runs:
        bounds.append((pos, pos + len(r.text)))
        pos += len(r.text)
    for i, (a, b) in enumerate(bounds):
        if first is None and a <= s < b or (first is None and s == b and i == len(bounds) - 1):
            first = i
        if a < e <= b:
            last = i
    if first is None:
        return
    last = first if last is None else last
    a0 = bounds[first][0]
    head = runs[first].text[: s - a0]
    tail = runs[last].text[e - bounds[last][0]:]
    runs[first].text = head + new + (tail if last == first else "")
    for i in range(first + 1, last + 1):
        runs[i].text = tail if i == last else ""
    if last != first:
        runs[last].text = tail


def edit_docx(spec: dict) -> dict:
    import docx
    reps = spec.get("replacements") or []
    if spec.get("keep_pages") or spec.get("fields"):
        return {"error": "page selection and form fields are for PDFs; a Word file is changed with replacements only", "saved": False}
    doc = docx.Document(spec["src"])
    pars = list(_all_paragraphs(doc))
    before = [_ptext(p) for p in pars]
    problems, plan = [], []
    for ri, rep in enumerate(reps):
        find, new = str(rep.get("find") or ""), str(rep.get("replace") if rep.get("replace") is not None else "")
        if not find.strip():
            problems.append(f"replacement {ri + 1}: 'find' is empty")
            continue
        hits = [(pi, s, e) for pi, p in enumerate(pars) for s, e in spans(_ptext(p), find)]
        if not hits:
            near = [t.strip()[:70] for t in before if _words(find) & _words(t)]
            problems.append(f"replacement {ri + 1}: could not find {find!r} in the document" + (f" (paragraphs with some of its words: {near[:5]})" if near else ""))
            continue
        chosen = pick(hits, rep.get("occurrence"))
        if chosen is None:
            problems.append(f"replacement {ri + 1}: {find!r} appears {len(hits)} times ({[before[h[0]].strip()[:50] for h in hits[:6]]}); "
                            "give a longer 'find', or occurrence (1, 2, ...) or 'all'")
            continue
        plan += [(pi, s, e, new, ri) for pi, s, e in chosen]
    if problems:
        return {"error": "; ".join(problems), "saved": False}
    if spec.get("preview"):
        return {"preview": True, "saved": False, "would_change": [{"replacement": ri + 1, "old": before[pi][s:e], "new": new, "paragraph": before[pi].strip()[:80]} for pi, s, e, new, ri in plan]}
    expected = list(before)
    for pi, s, e, new, ri in sorted(plan, key=lambda x: (x[0], -x[1])):   # right to left in each paragraph keeps the offsets true
        _replace_span(pars[pi], s, e, new)
        expected[pi] = expected[pi][:s] + new + expected[pi][e:]
    dst = Path(spec["dst"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst))
    after_doc = docx.Document(str(dst))
    after = [_ptext(p) for p in _all_paragraphs(after_doc)]
    ok = [a.replace("\n", "") for a in after] == [x.replace("\n", "") for x in expected]
    res = {"saved": ok, "verified": ok, "changes": [{"old": before[pi][s:e], "new": new} for pi, s, e, new, ri in plan]}
    if not ok:
        dst.unlink(missing_ok=True)
        res["error"] = "the saved file did not read back as planned; it was not kept"
    return res


def main(spec_path: str) -> dict:
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    name = str(spec["src"]).lower()
    try:
        if name.endswith(".pdf"):
            return edit_pdf(spec)
        if name.endswith(".docx"):
            return edit_docx(spec)
    except Exception as e:                                     # a damaged or unusual file: say so, do not guess
        return {"error": f"could not edit this file: {type(e).__name__}: {str(e)[:300]}", "saved": False}
    return {"error": "only PDF and Word (.docx) files can be edited this way", "saved": False}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1] if len(sys.argv) > 1 else "in/_spec.json"), ensure_ascii=False, default=str))
