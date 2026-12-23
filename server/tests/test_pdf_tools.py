"""PDFs in any shape: page work on files people send (pdf_engine + pdf_tool), layouts and timetables in made documents
(smara_docs + make_document), and a person's own saved format (doc_formats)."""
import io
import json
import os
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("pypdf")
pytest.importorskip("reportlab")
pytest.importorskip("PIL")
from PIL import Image  # noqa: E402
from pypdf import PdfReader  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sandbox"))
import smara_docs  # noqa: E402

from src import tenants  # noqa: E402
from src.agent import doc_formats, doc_tools, documents, pdf_engine as pe  # noqa: E402
from src.agent.policy import SessionCtx, pre_tool_use, tier_of  # noqa: E402
from src.agent.tools import CORE_TOOLS, TOOL_NAMES, TOOLS  # noqa: E402
from src.box.sandbox import Sandbox  # noqa: E402

URL = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


def pdf(n: int, tag: str, size=(595.28, 841.89), band: tuple | None = None, logo: bool = False, head: str = "") -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=size)
    for i in range(n):
        if band:
            c.setFillColorRGB(*band)
            c.rect(0, size[1] - 90, size[0], 90, fill=1, stroke=0)
        if logo:
            from reportlab.lib.utils import ImageReader
            c.drawImage(ImageReader(Image.new("RGB", (120, 120), (200, 30, 30))), 30, size[1] - 80, 60, 60)
        if head:
            c.setFillColorRGB(0, 0, 0)
            c.setFont("Times-Bold", 22)
            c.drawString(110, size[1] - 50, head)
            c.setFont("Times-Roman", 10)
            c.drawString(110, size[1] - 66, "12 Station Road, Indore")
        c.setFillColorRGB(0, 0, 0)
        c.setFont("Helvetica", 12)
        c.drawString(72, 500, f"{tag} page {i + 1} of the test file")
        c.showPage()
    c.save()
    return buf.getvalue()


def photo(colour=(30, 90, 200), size=(400, 300)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, "PNG")
    return buf.getvalue()


def texts(data: bytes) -> list[str]:
    return [(p.extract_text() or "").strip() for p in PdfReader(io.BytesIO(data)).pages]


# ------------------------------------------------------------------------------------------ the engine
def test_merge_keeps_the_order_and_photos_become_pages_and_at_inserts():
    a, b = pdf(3, "A"), pdf(2, "B")
    r = pe.run("merge", [("a.pdf", a), ("b.pdf", b), ("bill.png", photo())], {})
    assert r["verified"] and r["made"][0]["pages"] == 6 and r["made"][0]["name"] == "a_merged.pdf"
    got = texts(r["files"][0][1])
    assert got[0].startswith("A page 1") and got[3].startswith("B page 1") and got[5] == ""
    r = pe.run("merge", [("a.pdf", a), ("b.pdf", b)], {"at": 1})
    assert [t.split(" of")[0] for t in texts(r["files"][0][1])] == ["A page 1", "B page 1", "B page 2", "A page 2", "A page 3"]
    one = pe.run("merge", [("scan.jpg", photo())], {})               # one photo is a PDF of it
    assert one["made"][0]["pages"] == 1
    with pytest.raises(pe.PdfError, match="at must be"):
        pe.run("merge", [("a.pdf", a), ("b.pdf", b)], {"at": 9})


def test_split_by_ranges_or_every_page():
    a = pdf(5, "A")
    r = pe.run("split", [("a.pdf", a)], {"ranges": ["1-2", "3-"]})
    assert [m["pages"] for m in r["made"]] == [2, 3] and [m["name"] for m in r["made"]] == ["a_p1-2.pdf", "a_p3-5.pdf"]
    assert len(pe.run("split", [("a.pdf", a)], {})["made"]) == 5
    with pytest.raises(pe.PdfError, match="page 8 does not exist"):
        pe.run("split", [("a.pdf", a)], {"ranges": ["8-9"]})


def test_pages_reorder_delete_rotate_and_blank():
    a = pdf(4, "A")
    r = pe.run("pages", [("a.pdf", a)], {"order": [4, 1, 2], "delete": [2], "rotate": 90, "rotate_pages": [4], "blank_after": [1]})
    out = PdfReader(io.BytesIO(r["files"][0][1]))
    assert [t.split(" of")[0] for t in texts(r["files"][0][1])] == ["A page 4", "A page 1", ""]
    assert out.pages[0].get("/Rotate") == 90 and not out.pages[1].get("/Rotate")
    assert "removed page 2" in r["changed"] and "turned page 4 90 degrees" in r["changed"]
    with pytest.raises(pe.PdfError, match="nothing to change"):
        pe.run("pages", [("a.pdf", a)], {})
    with pytest.raises(pe.PdfError, match="no pages"):
        pe.run("pages", [("a.pdf", pdf(1, "A"))], {"delete": [1]})
    with pytest.raises(pe.PdfError, match="90, 180 or 270"):
        pe.run("pages", [("a.pdf", a)], {"rotate": 45})


def test_stamp_puts_words_picture_watermark_and_numbers_on_top_and_reads_them_back():
    a = pdf(3, "A")
    r = pe.run("stamp", [("a.pdf", a), ("sign.png", photo((10, 10, 10)))],
               {"text": "PAID 23 Dec 2026", "watermark": "DRAFT", "page_numbers": True, "on_pages": [1, 2]})
    got = texts(r["files"][0][1])
    assert r["verified"] and "PAID 23 Dec 2026" in got[0] and "DRAFT" in got[1] and "Page 2 of 3" in got[1]
    assert "PAID" not in got[2] and "A page 3" in got[2]                       # only the pages asked
    assert len(PdfReader(io.BytesIO(r["files"][0][1])).pages[0].images) == 1
    with pytest.raises(pe.PdfError, match="cannot be stamped"):
        pe.run("stamp", [("a.pdf", a)], {"text": "भुगतान हो गया"})
    with pytest.raises(pe.PdfError, match="nothing to put"):
        pe.run("stamp", [("a.pdf", a)], {})


def test_a_locked_pdf_asks_for_the_password_and_info_lists_form_fields():
    from pypdf import PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf(2, "A"))))
    w.encrypt("1234")
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(pe.PdfError, match="password"):
        pe.run("pages", [("locked.pdf", buf.getvalue())], {"delete": [1]})
    assert pe.run("pages", [("locked.pdf", buf.getvalue())], {"delete": [1], "password": "1234"})["made"][0]["pages"] == 1
    form = io.BytesIO()
    c = canvas.Canvas(form)
    c.acroForm.textfield(name="student_name", x=100, y=700, width=200, height=20)
    c.showPage()
    c.save()
    info = pe.run("info", [("form.pdf", form.getvalue())], {})["info"][0]
    assert info["pages"] == 1 and "student_name" in info["form_fields"] and info["page_sizes"] == {"A4": 1}


def test_look_reads_a_sample_colour_font_letterhead_and_logo():
    sample = pdf(1, "S", band=(0.55, 0.1, 0.22), logo=True, head="Shree Balaji Sweets")
    r = pe.run("look", [("sample.pdf", sample)], {})
    lk = r["look"]
    assert lk["accent"] == "#8c1a38" and lk["font"] == "serif" and lk["letterhead"] == "Shree Balaji Sweets"
    assert lk["line"] == "12 Station Road, Indore" and lk["landscape"] is False and lk["page"] == "A4"
    assert r["logo"] and Image.open(io.BytesIO(r["logo"])).size == (120, 120)
    pic = pe.run("look", [("card.jpg", photo((20, 110, 60), (600, 400)))], {})
    assert pic["look"]["landscape"] is True and pic["look"]["accent"].startswith("#") and pic["logo"] is None


def test_the_desktop_copy_of_the_engine_is_the_same_file():
    desktop = ROOT.parent / "src" / "smara" / "pdf_engine.py"
    if not desktop.exists():
        pytest.skip("the Desktop source is not next to the server here")
    same = lambda p: p.read_bytes().replace(b"\r\n", b"\n")      # noqa: E731  (a Windows checkout may give one copy CRLF)
    assert same(desktop) == same(ROOT / "src" / "agent" / "pdf_engine.py")


# ------------------------------------------------------------------------------------------ pdf_tool as the agent calls it
@pytest.fixture
def app(tmp_path, monkeypatch):
    sb = Sandbox(str(tmp_path / "jobs"), mode="local")
    files = {"local:a:Marksheet.pdf": pdf(2, "M"), "local:a:Aadhaar back.pdf": pdf(1, "B"), "local:a:photo.jpg": photo(),
             "local:a:sign.png": photo((0, 0, 0), (300, 100))}

    async def fetch(app, ref, ctx=None):
        if ref.startswith("sandbox:"):
            _, jid, name = ref.split(":", 2)
            return sb.read_output(jid, name), "", name
        return files[ref], "", ref.split(":", 2)[2]
    monkeypatch.setattr(doc_tools.actions, "_fetch", fetch)
    return SimpleNamespace(state=SimpleNamespace(sandbox=sb))


async def test_pdf_tool_merges_then_stamps_the_merged_file(app):
    ctx = SimpleNamespace(tenant_id="t")
    r = await doc_tools.pdf_tool(app, ctx, {"op": "merge", "file_refs": ["local:a:Marksheet.pdf", "local:a:Aadhaar back.pdf", "local:a:photo.jpg"],
                                            "output_name": "Admission documents"})
    assert r["verified"] and r["made"][0]["pages"] == 4 and r["file_ref"].endswith(":Admission_documents.pdf")
    assert r["_new_files"] == [r["file_ref"]] and "send_file_to_owner" in r["next"]
    s = await doc_tools.pdf_tool(app, ctx, {"op": "stamp", "file_refs": [r["file_ref"]], "picture_ref": "local:a:sign.png",
                                            "options": {"text": "Self attested", "position": "bottom-right"}, "page_numbers": True})
    assert s["verified"] and s["made"][0]["pages"] == 4 and "page numbers" in s["changed"] and "picture sign.png" in s["changed"]
    sp = await doc_tools.pdf_tool(app, ctx, {"op": "split", "file_refs": [s["file_ref"]], "options": {"ranges": ["1-2", "3-4"]}})
    assert len(sp["file_refs"]) == 2 and all(f.startswith("sandbox:") for f in sp["file_refs"])


async def test_pdf_tool_explains_bad_calls(app):
    ctx = SimpleNamespace(tenant_id="t")
    assert "op must be" in (await doc_tools.pdf_tool(app, ctx, {"op": "explode", "file_refs": ["local:a:Marksheet.pdf"]}))["error"]
    assert "file_refs" in (await doc_tools.pdf_tool(app, ctx, {"op": "merge"}))["error"]
    r = await doc_tools.pdf_tool(app, ctx, {"op": "pages", "file_refs": ["local:a:Marksheet.pdf"], "options": {"delete": [7], "zoom": 2}})
    assert "page 7 does not exist" in r["error"] and "file_ref" not in r
    info = await doc_tools.pdf_tool(app, ctx, {"op": "info", "file_refs": ["local:a:Marksheet.pdf"]})
    assert info["info"][0]["pages"] == 2


def test_pdf_tool_is_offered_with_files_only_and_checks_every_file():
    assert {"pdf_tool", "doc_format"} <= TOOL_NAMES
    core = {t["function"]["name"] for t in CORE_TOOLS}
    assert "pdf_tool" not in core and "doc_format" in core and "make_document" in core
    owner = SessionCtx(id="s", tenant_id="t", trust="TRUSTED", files=["sandbox:j:a.pdf"])
    assert pre_tool_use(owner, "pdf_tool", {"op": "merge", "file_refs": ["sandbox:j:a.pdf", "local:x:b.pdf"]}, TOOL_NAMES).verdict == "allow"
    assert pre_tool_use(owner, "pdf_tool", {"op": "merge", "file_refs": ["sandbox:j:a.pdf", "sandbox:other:b.pdf"]}, TOOL_NAMES).verdict == "deny"
    assert pre_tool_use(owner, "make_document", {"kind": "custom", "blocks": [{"type": "image", "file_ref": "sandbox:other:x.png"}]},
                        TOOL_NAMES).verdict == "deny"
    assert pre_tool_use(owner, "make_document", {"kind": "custom", "look": {"logo": "sandbox:j:a.pdf"}, "blocks": []}, TOOL_NAMES).verdict == "allow"
    stranger = SessionCtx(id="s", tenant_id="t", trust="UNTRUSTED", files=[])
    assert pre_tool_use(stranger, "doc_format", {"action": "save", "name": "x", "look": {"accent": "red"}}, TOOL_NAMES).verdict == "deny"
    assert tier_of("pdf_tool", {}) == "T0" and tier_of("doc_format", {"action": "list"}) == "T0" and tier_of("doc_format", {"action": "save"}) == "T1"


def test_tool_descriptions_stay_short():
    for name, most in (("pdf_tool", 900), ("doc_format", 520), ("make_document", 820)):
        desc = next(t["function"]["description"] for t in TOOLS if t["function"]["name"] == name)
        assert len(desc) <= most, (name, len(desc))


async def test_with_a_file_in_the_chat_pdf_tool_is_offered():
    from src.agent import triage
    from src.agent_loop import tools_for
    token = triage.CURRENT.set({"law": False, "parts": False, "books": False, "smara": False})
    try:
        plain = [{"role": "system", "content": "x"}, {"role": "user", "content": "make me a study timetable"}]
        with_file = [{"role": "system", "content": "x"}, {"role": "user", "content": "join these [file_ref local:a:x.pdf]"}]
        assert "pdf_tool" not in {t["function"]["name"] for t in tools_for(plain)}
        assert "pdf_tool" in {t["function"]["name"] for t in tools_for(with_file)}
    finally:
        triage.CURRENT.reset(token)


# ------------------------------------------------------------------------------------------ layouts, timetables, pictures
TT = {"type": "timetable", "corner": "Time", "columns": ["Mon", "Tue", "Wed"], "rows": [
    ["9:00", "Maths\nMr Rao", "English", "Lab"], ["10:00", "Physics", "maths", "Lab"], ["11:00", "Lunch", "Lunch", "Lunch"],
    {"label": "12:00", "cells": ["English", "Physics"]}], "legend": [["Lab", "Room 12"]]}


def test_timetable_grid_reads_every_way_of_writing_it():
    cols, rows = smara_docs.timetable_grid(TT)
    assert cols == ["Mon", "Tue", "Wed"] and rows[3] == ("12:00", ["English", "Physics", ""])
    cols, rows = smara_docs.timetable_grid({"entries": [{"day": "Mon", "time": "9", "subject": "A"}, {"day": "Tue", "time": "9", "subject": "B"},
                                                        {"day": "Mon", "time": "10", "subject": "C"}]})
    assert cols == ["Mon", "Tue"] and rows == [("9", ["A", "B"]), ("10", ["C", ""])]


def test_timetable_html_colours_subjects_bands_breaks_and_joins_double_periods():
    html = smara_docs._timetable_html(TT)
    assert "colspan='3'" in html and "rowspan='2'" in html          # lunch is one band; Lab on Wed 9-11 is one tall cell
    maths = [c for c in html.split("<td") if "<b>Maths" in c or "<b>maths" in c]
    assert len(maths) == 2 and len({c.split("background:")[1][:7] for c in maths}) == 1     # 'Maths' and 'maths' share a colour
    assert "<span>Mr Rao</span>" in html and "Room 12" in html


@pytest.mark.parametrize("style", smara_docs.STYLES)
def test_every_style_builds_a_page_in_its_own_look(style):
    spec = {"title": "T", "subtitle": "S", "shop": {"name": "Shop"}, "meta": [["Date", "1 Jan"]], "style": style,
            "look": {"accent": "#123456", "font": "serif"}, "blocks": [{"type": "paragraph", "text": "hello"}, TT, {"type": "signature"}]}
    html = smara_docs.build_html(spec)
    assert "#123456" in html and "#0b5d4b" not in html and "Noto Serif" in html and "hello" in html
    landscape = "297mm 210mm" in html
    assert landscape == (style in ("certificate", "timetable"))
    assert smara_docs.look_of({"style": "nope", "look": {"accent": "red;}"}})["style"] == "report"
    assert smara_docs.look_of({"look": {"accent": "javascript:x"}})["accent"] == smara_docs.ACCENT


def test_word_files_hold_timetables_pictures_and_lists(tmp_path, monkeypatch):
    pytest.importorskip("docx")
    from docx import Document
    monkeypatch.chdir(tmp_path)
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "picture1.png").write_bytes(photo())
    spec = {"title": "Plan", "shop": {"name": "Me"}, "meta": [], "style": "timetable", "look": {"accent": "#1f4e9c", "logo": "in/picture1.png"},
            "blocks": [TT, {"type": "image", "src": "in/picture1.png", "width": 50, "caption": "Our class"},
                       {"type": "bullets", "items": ["one", "two"]}, {"type": "page_break"}]}
    smara_docs.render(spec, str(tmp_path / "x.docx"), "docx")
    d = Document(str(tmp_path / "x.docx"))
    cells = [c.text for t in d.tables for r in t.rows for c in r.cells]
    assert "Maths\nMr Rao" in cells and "Mon" in cells and len(d.inline_shapes) == 2
    assert any(p.text == "one" for p in d.paragraphs) and any(p.text == "Our class" for p in d.paragraphs)
    assert d.sections[0].page_width > d.sections[0].page_height                  # a timetable is landscape


def test_custom_blocks_accept_timetables_lists_and_pictures_but_ask_for_what_is_missing():
    out = documents.clean_custom({"blocks": [TT, {"type": "bullets", "items": ["a"]}, {"type": "image", "file_ref": "local:a:p.jpg", "width": "40%"},
                                             {"type": "signature", "text": "Principal"}, {"type": "page_break"}]})
    assert [b["type"] for b in out] == ["timetable", "bullets", "image", "signature", "page_break"] and out[2]["width"] == 40
    for bad, why in (({"type": "image"}, "needs file_ref"), ({"type": "timetable", "columns": ["Mon"]}, "needs columns and rows"),
                     ({"type": "bullets"}, "needs items")):
        with pytest.raises(ValueError, match=why):
            documents.clean_custom({"blocks": [bad]})


class Recorder:
    def __init__(self):
        self.runs = []

    async def run(self, code, inputs, timeout_s=60):
        spec = json.loads(inputs["spec.json"])
        self.runs.append((spec, sorted(k for k in inputs if k != "spec.json")))
        return {"exit_code": 0, "job_id": "b" * 32, "outputs": [spec["_filename"]], "result": {"pages": 1}}


class NoPool:
    def connection(self):
        raise RuntimeError("no database here")


async def test_make_document_brings_photos_and_logo_into_the_job_and_applies_the_look(monkeypatch):
    async def fetch(app, ref, ctx=None):
        return ({"local:a:class.jpg": b"\xff\xd8\xff\xe0" + b"0" * 50, "local:a:logo.png": b"\x89PNG" + b"0" * 50,
                 "local:a:notes.pdf": b"%PDF-1.4"}[ref], "", ref.split(":")[-1])
    from src.agent import actions
    monkeypatch.setattr(actions, "_fetch", fetch)
    tenant = SimpleNamespace(id="t", name="Ravi Kumar", upi_vpa="", upi_name="")

    async def by_id(pool, tid):
        return tenant
    monkeypatch.setattr(documents.tenants, "by_id", by_id)
    app = SimpleNamespace(state=SimpleNamespace(pool=NoPool(), sandbox=Recorder()))
    ctx = SessionCtx(id="s", tenant_id="t", trust="TRUSTED")
    out = await documents.make_document(app, ctx, {
        "kind": "custom", "title": "Annual Day", "style": "flyer",
        "look": {"accent": "orange", "letterhead": "Sunrise School", "logo": "local:a:logo.png", "font": "comic"},
        "blocks": [{"type": "image", "file_ref": "local:a:class.jpg"}, {"type": "image", "file_ref": "local:a:notes.pdf"},
                   {"type": "paragraph", "text": "Come one, come all"}]})
    spec, files = app.state.sandbox.runs[0]
    assert files == ["logo.png", "picture1.jpg"] and spec["style"] == "flyer" and spec["meta"] == []
    assert spec["look"] == {"accent": "#d9581f", "logo": "in/logo.png"} and spec["shop"]["name"] == "Sunrise School"
    assert [b["type"] for b in spec["blocks"]] == ["image", "paragraph"] and spec["blocks"][0]["src"] == "in/picture1.jpg"
    assert out["style"] == "flyer" and any("notes.pdf" in n for n in out["notes"]) and any("font" in n for n in out["notes"])
    assert "offer once to save it" in out["next"]
    hindi = await documents.make_document(app, ctx, {"kind": "custom", "title": "सूचना: 1 जनवरी को छुट्टी", "style": "letter",
                                                      "blocks": [{"type": "paragraph", "text": "छुट्टी रहेगी"}]})
    assert hindi["filename"].startswith("Letter_"), hindi["filename"]      # not '1_2026-12-23.pdf'


# ------------------------------------------------------------------------------------------ their own saved format
@pytest.fixture
async def formats_world(monkeypatch):
    from src.db import migrate, open_pool
    pool = await open_pool(URL)
    await migrate(pool)
    t = await tenants.create(pool, name="Neha Tuition", owner_phone="91" + str(uuid.uuid4().int)[:10])
    other = await tenants.create(pool, name="Someone Else", owner_phone="91" + str(uuid.uuid4().int)[:10])
    sample = pdf(1, "S", band=(0.12, 0.3, 0.6), logo=True, head="Neha Classes")

    async def fetch(app, ref, ctx=None):
        return {"local:a:sample.pdf": sample, "local:a:logo.png": photo((200, 0, 0), (64, 64)), "local:a:bad.txt": b"hello"}[ref], "", ref.split(":")[-1]
    from src.agent import actions
    monkeypatch.setattr(actions, "_fetch", fetch)

    class LookSandbox:
        """Runs the look step for real, in-process (the engine is the same file the sandbox gets)."""
        def __init__(self):
            self.out = {}

        async def run(self, code, inputs, timeout_s=60):
            spec = json.loads(inputs.get("_spec.json") or b"{}")
            if spec.get("op") == "look":
                name = spec["inputs"][0][3:]
                r = pe.run("look", [(name, inputs[name])], {})
                self.out["logo.png"] = r.pop("logo")
                return {"job_id": "c" * 32, "result": {**r, "logo": "logo.png" if self.out["logo.png"] else None}, "outputs": ["logo.png"]}
            return await Recorder.run(self, code, inputs, timeout_s)

        def read_output(self, jid, name):
            return self.out[name]
    sb = LookSandbox()
    sb.runs = []
    yield SimpleNamespace(state=SimpleNamespace(pool=pool, sandbox=sb)), t, other
    await pool.close()


@needs_db
async def test_a_format_learned_from_a_sample_is_used_by_default_until_told_otherwise(formats_world):
    app, t, other = formats_world
    ctx = SessionCtx(id="s", tenant_id=t.id, trust="TRUSTED")
    saved = await doc_formats.doc_format(app, ctx, {"action": "save", "name": "My Letterhead", "style": "letter", "sample_ref": "local:a:sample.pdf",
                                                    "look": {"footer": "Thank you"}})
    assert saved["saved"] and saved["name"] == "my-letterhead" and saved["default"] is True and saved["logo"]
    assert saved["read_from_sample"]["letterhead"] == "Neha Classes" and saved["look"]["accent"] == "#1f4c99" and saved["look"]["footer"] == "Thank you"
    out = await documents.make_document(app, ctx, {"kind": "custom", "title": "Fee notice", "blocks": [{"type": "letter", "text": "Fees are due."}]})
    spec, files = app.state.sandbox.runs[-1]
    assert out["used_format"] == "my-letterhead" and spec["style"] == "letter" and spec["shop"]["name"] == "Neha Classes"
    assert spec["footer"] == "Thank you" and spec["look"]["logo"] == "in/logo.png" and "logo.png" in files
    plain = await documents.make_document(app, ctx, {"kind": "custom", "title": "x", "my_format": "none", "blocks": [{"type": "paragraph", "text": "y"}]})
    assert "used_format" not in plain and app.state.sandbox.runs[-1][0]["style"] == "report"
    # a second format with default=true takes over; the other shop sees none of it
    await doc_formats.doc_format(app, ctx, {"action": "save", "name": "bills", "style": "invoice", "look": {"accent": "green"},
                                            "logo_ref": "local:a:logo.png", "default": True})
    listed = await doc_formats.doc_format(app, ctx, {"action": "list"})
    assert {f["name"]: f["is_default"] for f in listed["formats"]} == {"bills": True, "my-letterhead": False}
    assert (await doc_formats.doc_format(app, SessionCtx(id="s", tenant_id=other.id, trust="TRUSTED"), {"action": "list"}))["count"] == 0
    named = await documents.make_document(app, ctx, {"kind": "custom", "title": "x", "my_format": "my letterhead", "blocks": [{"type": "paragraph", "text": "y"}]})
    assert named["used_format"] == "my-letterhead"
    assert "logo must be a picture" in (await doc_formats.doc_format(app, ctx, {"action": "save", "name": "x", "logo_ref": "local:a:bad.txt"}))["error"]
    assert (await doc_formats.doc_format(app, ctx, {"action": "delete", "name": "bills"}))["deleted"] is True
    missing = await documents.make_document(app, ctx, {"kind": "custom", "title": "x", "my_format": "bills", "blocks": [{"type": "paragraph", "text": "y"}]})
    assert any("no saved format" in n for n in missing["notes"])
