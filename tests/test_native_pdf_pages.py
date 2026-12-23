"""Desktop PDF work: layouts and timetables in made files, page work on the project's PDFs, and the owner's saved format."""
import io
import json
from pathlib import Path

import pytest

from smara import docs_build as build
from smara import docs_html
from smara import native_docs as nd

pytest.importorskip("pypdf")
from PIL import Image  # noqa: E402
from pypdf import PdfReader  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DOC_FORMATS_DIR", str(tmp_path / "formats"))
    (tmp_path / "p").mkdir()
    return str(tmp_path / "p")


def no_browser(monkeypatch):
    def refuse(*args, **kwargs):
        raise docs_html.BrowserMissing("none")
    monkeypatch.setattr(docs_html, "print_pdf", refuse)


def pdf(path: Path, n: int, tag: str, band=None, head="") -> None:
    c = canvas.Canvas(str(path))
    for i in range(n):
        if band:
            c.setFillColorRGB(*band)
            c.rect(0, 752, 595, 90, fill=1, stroke=0)
            c.setFillColorRGB(0, 0, 0)
        if head:
            c.setFont("Helvetica-Bold", 22)
            c.drawString(110, 790, head)
        c.setFont("Helvetica", 12)
        c.drawString(72, 500, f"{tag} page {i + 1}")
        c.showPage()
    c.save()


TT = {"type": "timetable", "corner": "Time", "columns": ["Mon", "Tue"], "rows": [["9:00", "Maths\nMr Rao", "English"],
                                                                              ["10:00", "Lunch", "Lunch"], ["11:00", "Physics", "Maths"]],
      "legend": [["Lab", "Room 12"]]}


def test_the_engine_is_the_hosted_one():
    hosted = Path(nd.__file__).resolve().parents[2] / "server" / "src" / "agent" / "pdf_engine.py"
    if not hosted.exists():
        pytest.skip("server source not here")
    same = lambda p: p.read_bytes().replace(b"\r\n", b"\n")      # noqa: E731  (a Windows checkout may give one copy CRLF)
    assert same(Path(nd.__file__).with_name("pdf_engine.py")) == same(hosted)


def test_merge_split_pages_and_stamp_make_new_files_and_leave_the_originals(ws):
    root = Path(ws)
    (root / "docs").mkdir()
    pdf(root / "docs" / "a.pdf", 3, "A")
    pdf(root / "docs" / "b.pdf", 1, "B")
    Image.new("RGB", (300, 200), "red").save(root / "docs" / "bill.jpg")
    before = (root / "docs" / "a.pdf").read_bytes()
    m = nd.call("doc_pdf_pages", {"op": "merge", "paths": ["docs/a.pdf", "docs/b.pdf", "docs/bill.jpg"]}, ws)
    assert m["saved"] == ["docs/a_merged.pdf"] and m["made"][0]["pages"] == 5 and m["verified"]
    again = nd.call("doc_pdf_pages", {"op": "merge", "paths": ["docs/a.pdf", "docs/b.pdf"]}, ws)
    assert again["saved"] == ["docs/a_merged (2).pdf"]                                    # never over an existing file
    s = nd.call("doc_pdf_pages", {"op": "split", "paths": ["docs/a.pdf"], "options": {"ranges": ["1", "2-3"]}}, ws)
    assert s["saved"] == ["docs/a_p1.pdf", "docs/a_p2-3.pdf"]
    p = nd.call("doc_pdf_pages", {"op": "pages", "paths": ["docs/a.pdf"], "options": {"order": [3, 1]}, "save_as": "out/short"}, ws)
    assert p["saved"] == ["out/short.pdf"] and len(PdfReader(str(root / "out" / "short.pdf")).pages) == 2
    st = nd.call("doc_pdf_pages", {"op": "stamp", "paths": ["docs/a.pdf"], "picture": "docs/bill.jpg",
                                   "options": {"text": "Received", "page_numbers": True}}, ws)
    assert "Received" in PdfReader(str(root / st["saved"][0])).pages[0].extract_text()
    assert (root / "docs" / "a.pdf").read_bytes() == before
    assert nd.call("doc_pdf_pages", {"op": "info", "paths": ["docs/a.pdf"]}, ws)["info"][0]["pages"] == 3
    with pytest.raises(nd.DocsError, match="page 9 does not exist"):
        nd.call("doc_pdf_pages", {"op": "pages", "paths": ["docs/a.pdf"], "options": {"delete": [9]}}, ws)
    with pytest.raises(nd.DocsError, match="inside the project"):
        nd.call("doc_pdf_pages", {"op": "merge", "paths": ["../x.pdf"]}, ws)


def test_word_and_plain_pdf_hold_timetables_signatures_letterhead_and_colour(ws, monkeypatch):
    no_browser(monkeypatch)
    root = Path(ws)
    Image.new("RGB", (120, 120), "blue").save(root / "logo.png")
    spec = {"path": "tt", "title": "Class 9 timetable", "style": "timetable", "accent_color": "#1F4E9C", "logo": "logo.png",
            "letterhead": "Sunrise School", "letterhead_line": "Indore", "blocks": [TT, {"type": "signature", "text": "Principal"}]}
    w = nd.call("doc_make_docx", spec, ws)
    from docx import Document
    d = Document(str(root / w["path"]))
    cells = [c.text for t in d.tables for r in t.rows for c in r.cells]
    assert "Maths\nMr Rao" in cells and d.sections[0].page_width > d.sections[0].page_height and len(d.inline_shapes) == 1
    assert any("Sunrise School" in p.text for p in d.paragraphs) and any("Principal" in p.text for p in d.paragraphs)
    p = nd.call("doc_make_pdf", {**spec, "path": "tt"}, ws)
    page = PdfReader(str(root / p["path"])).pages[0]
    assert p["engine"] == "plain" and "Mr Rao" in page.extract_text() and float(page.mediabox.width) > float(page.mediabox.height)


def test_the_browser_page_has_the_grid_bands_and_style(ws, monkeypatch):
    seen = {}

    def capture(html, out, **kw):
        seen["html"], seen["kw"] = html, kw
        Path(out).write_bytes(b"%PDF-1.4\n%%EOF")
    monkeypatch.setattr(docs_html, "print_pdf", capture)
    monkeypatch.setattr(nd, "_layout", lambda path, pages=4: {})
    nd.call("doc_make_pdf", {"path": "c", "title": "Certificate of Merit", "style": "certificate", "accent_color": "#8A1C3A",
                             "blocks": [{"type": "heading", "text": "Kavya"}, {"type": "signature", "text": "Principal"},
                                        {"type": "signature", "text": "Teacher"}, TT]}, ws)
    html = seen["html"]
    assert "colspan='2'" in html and "#8A1C3A" in html and "class=\"frame\"" in html and html.count("class=\"sign\"") == 2
    assert seen["kw"]["width_mm"] == 297                                   # a certificate is landscape


def test_a_format_learned_from_a_sample_is_used_by_default_and_none_turns_it_off(ws, monkeypatch):
    no_browser(monkeypatch)
    root = Path(ws)
    pdf(root / "sample.pdf", 1, "S", band=(0.12, 0.3, 0.6), head="Neha Classes")
    saved = nd.call("doc_format", {"action": "save", "name": "My Letterhead", "sample": "sample.pdf", "style": "letter"}, ws)
    assert saved["name"] == "my-letterhead" and saved["default"] and saved["read_from_sample"]["letterhead"] == "Neha Classes"
    out = nd.call("doc_make_docx", {"path": "notice", "blocks": [{"type": "paragraph", "text": "Fees due"}]}, ws)
    from docx import Document
    assert out["used_format"] == "my-letterhead"
    assert any("Neha Classes" in p.text for p in Document(str(root / out["path"])).paragraphs)
    plain = nd.call("doc_make_docx", {"path": "plain", "my_format": "none", "blocks": [{"type": "paragraph", "text": "x"}]}, ws)
    assert "used_format" not in plain
    Image.new("RGB", (80, 80), "green").save(root / "logo.png")
    nd.call("doc_format", {"action": "save", "name": "bills", "style": "invoice", "accent_color": "#1E7B45", "logo": "logo.png", "default": True}, ws)
    listed = nd.call("doc_format", {"action": "list"}, ws)["formats"]
    assert {f["name"]: f["default"] for f in listed} == {"bills": True, "my-letterhead": False}
    withlogo = nd.call("doc_make_pdf", {"path": "bill", "blocks": [{"type": "paragraph", "text": "Total 500"}]}, ws)
    assert withlogo["used_format"] == "bills" and PdfReader(str(root / withlogo["path"])).pages[0].images
    assert nd.call("doc_format", {"action": "delete", "name": "bills"}, ws)["deleted"]
    assert nd.call("doc_format", {"action": "list"}, ws)["formats"][0]["default"] is True     # the other one is the default again
    with pytest.raises(nd.DocsError, match="accent_color"):
        nd.call("doc_format", {"action": "save", "name": "x", "accent_color": "blue"}, ws)


def test_the_new_tools_are_offered_and_described_briefly():
    names = {t["name"] for t in nd.TOOLS}
    assert {"doc_pdf_pages", "doc_format"} <= names
    for t in nd.TOOLS:
        if t["name"] in ("doc_pdf_pages", "doc_format"):
            assert len(t["description"]) < 900
    from smara.native_prompt import BASE_PROMPT
    assert "doc_pdf_pages" in BASE_PROMPT and "doc_format" in BASE_PROMPT
