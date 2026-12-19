"""Editing a PDF or Word file the owner sent, in place (src/agent/doc_engine.py, which runs inside the sandbox).

One owner sent a college's cover-page template (logos, a frame, fixed fonts) and asked for it filled with her project title, group
number and names. Smara rebuilt a plain page from the text it read, three times, without the logos or the frame. These tests make
small stand-ins for such files and check the edit keeps everything else and proves it."""
import io
import json

import pytest

pytest.importorskip("pdfplumber")
docx = pytest.importorskip("docx")
from reportlab.pdfgen import canvas  # noqa: E402

from src.agent import doc_engine as de  # noqa: E402


def template_pdf(path):
    """Two pages: a cover page (a logo block, a frame, a centred title, 'Group No:' and three centred name lines) and a second page."""
    c = canvas.Canvas(str(path), pagesize=(595, 842))
    c.setFillColorRGB(0.1, 0.2, 0.6)
    c.rect(75, 700, 120, 60, stroke=0, fill=1)                      # the logo
    c.setLineWidth(2)
    c.rect(65, 80, 465, 600)                                        # the frame
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 18)
    c.drawCentredString(297.5, 560, "\u201cProject Title\u201d")
    c.setFont("Helvetica", 12)
    c.drawCentredString(297.5, 500, "Group No:")
    for i, y in enumerate((470, 445, 420), 1):
        c.drawCentredString(297.5, y, f"Student{i} Name, Enrolment No")
    c.showPage()
    c.setFont("Helvetica", 12)
    c.drawString(72, 700, "Project Documentation should contain following data")
    c.save()


def run(tmp_path, src, reps=None, **kw):
    spec = {"src": str(src), "dst": str(tmp_path / "out" / "done" / src.name), "replacements": reps or [], **kw}
    (tmp_path / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    return de.main(str(tmp_path / "spec.json")), tmp_path / "out" / "done" / src.name


def read(path):
    import pdfplumber
    with pdfplumber.open(str(path)) as pdf:
        return [([ln["text"] for ln in de._lines(p)], p.chars, p.width) for p in pdf.pages], len(pdf.pages)


FILL = [{"find": "\u201cProject Title\u201d", "replace": "\u201cBloom Her\u201d"}, {"find": "Group No:", "replace": "Group No: 80"},
        {"find": "Student1 Name, Enrolment No", "replace": "Kavya Parmar, 2024001"}, {"find": "Student2 Name, Enrolment No", "replace": "Vidushi T, 2024002"},
        {"find": "Student3 Name, Enrolment No", "replace": "Manvi Jain, 2024003"}]


def test_a_template_is_filled_keeping_its_look_and_only_the_cover_page_kept(tmp_path):
    src = tmp_path / "template.pdf"
    template_pdf(src)
    res, out = run(tmp_path, src, FILL, keep_pages=[1])
    assert res["saved"] and res["verified"] and res["pages"] == 1 and "error" not in res, res
    assert all(c["old_text_removed"] for c in res["changes"]) and "note" not in res
    pages, n = read(out)
    lines = " | ".join(pages[0][0])
    assert n == 1 and "Bloom Her" in lines and "Group No: 80" in lines and "Kavya Parmar, 2024001" in lines
    assert "Project Title" not in lines and "Student1" not in lines                    # the old words are gone from the file itself
    assert "Documentation" not in lines                                                # the second page was dropped
    # still centred where the placeholder was centred
    xs = [c["x0"] for c in pages[0][1] if c["text"] == "K"][:1] + [c["x1"] for c in pages[0][1] if c["text"] == "1"][-1:]
    assert abs((xs[0] + xs[1]) / 2 - 297.5) < 6
    # the frame and the logo are untouched: the page still draws the same rectangles
    import pdfplumber
    with pdfplumber.open(str(src)) as a, pdfplumber.open(str(out)) as b:
        assert len(a.pages[0].rects) == len(b.pages[0].rects) >= 2


def test_every_page_is_kept_by_default(tmp_path):
    src = tmp_path / "template.pdf"
    template_pdf(src)
    res, out = run(tmp_path, src, FILL[:1])
    assert res["verified"] and res["pages"] == 2 and read(out)[1] == 2


def test_a_find_that_matches_many_places_asks_for_a_choice_and_saves_nothing(tmp_path):
    src = tmp_path / "template.pdf"
    template_pdf(src)
    res, out = run(tmp_path, src, [{"find": "Name, Enrolment No", "replace": "X"}])
    assert not res["saved"] and "appears 3 times" in res["error"] and not out.exists()
    res, out = run(tmp_path, src, [{"find": "Name, Enrolment No", "replace": "Manvi Jain", "occurrence": 3}])
    assert res["verified"] and len(res["changes"]) == 1 and res["changes"][0]["new"] == "Manvi Jain"
    assert out.exists()
    # the match starts in the middle of a line's text, so the old words cannot be cut out of the file: they are covered, and it says so
    assert not res["changes"][0]["old_text_removed"] and "still inside the file" in res["note"]
    res, out = run(tmp_path, src, [{"find": "Student3 Name, Enrolment No", "replace": "Manvi Jain"}])
    assert res["verified"] and res["changes"][0]["old_text_removed"] and "Student3" not in " | ".join(read(out)[0][0][0])


def test_words_that_are_not_on_the_page_are_reported_with_the_lines_that_are(tmp_path):
    src = tmp_path / "template.pdf"
    template_pdf(src)
    res, out = run(tmp_path, src, [{"find": "Student9 Name", "replace": "X"}])
    assert not res["saved"] and "could not find 'Student9 Name'" in res["error"] and "Student1 Name" in res["error"] and not out.exists()


def test_text_that_cannot_fit_or_cannot_be_drawn_is_refused(tmp_path):
    src = tmp_path / "template.pdf"
    template_pdf(src)
    res, _ = run(tmp_path, src, [{"find": "Group No:", "replace": "Group No " + "9" * 200}])
    assert not res["saved"] and "too long" in res["error"]
    res, _ = run(tmp_path, src, [{"find": "Group No:", "replace": "\u0917\u094d\u0930\u0941\u092a"}])
    assert not res["saved"] and "Indian-script" in res["error"]


def test_a_preview_changes_nothing(tmp_path):
    src = tmp_path / "template.pdf"
    template_pdf(src)
    res, out = run(tmp_path, src, FILL, preview=True)
    assert res["preview"] and len(res["would_change"]) == 5 and res["would_change"][0]["centered"] and not out.exists()


def test_when_the_old_words_cannot_be_taken_out_they_are_covered_and_the_file_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(de, "_remove_text", lambda *a, **k: 0)
    src = tmp_path / "template.pdf"
    template_pdf(src)
    res, out = run(tmp_path, src, FILL[2:3])
    assert res["verified"] and not res["changes"][0]["old_text_removed"] and "still inside the file" in res["note"]
    import pdfplumber
    with pdfplumber.open(str(out)) as pdf:
        p = pdf.pages[0]
        cover = [r for r in p.rects if r.get("fill") and abs((r["x0"] + r["x1"]) / 2 - 297.5) < 80 and 400 < 842 - r["top"] < 500]
        assert cover and cover[0]["non_stroking_color"] in ((1, 1, 1), (1.0, 1.0, 1.0), [1, 1, 1], 1, (1,))


def test_other_text_going_missing_fails_the_check(tmp_path, monkeypatch):
    real = de._remove_text

    def greedy(page, reader, boxes):                       # a removal that also takes out the 'Group No:' line
        return real(page, reader, boxes + [(0, 600, 500)])
    monkeypatch.setattr(de, "_remove_text", greedy)
    src = tmp_path / "template.pdf"
    template_pdf(src)
    res, out = run(tmp_path, src, FILL[2:3])
    assert not res["saved"] and "moved or went missing" in res["error"] and not out.exists()


def test_form_fields_are_filled(tmp_path):
    src = tmp_path / "form.pdf"
    c = canvas.Canvas(str(src), pagesize=(595, 842))
    c.drawString(72, 760, "Name")
    c.acroForm.textfield(name="applicant", x=120, y=750, width=200, height=20)
    c.save()
    res, out = run(tmp_path, src, [], fields={"applicant": "Meera Shah"})
    assert res.get("fields_set") == ["applicant"], res
    from pypdf import PdfReader
    assert PdfReader(str(out)).get_fields()["applicant"].get("/V") == "Meera Shah"
    res, _ = run(tmp_path, src, [], fields={"nope": "x"})
    assert not res["saved"] and "no form field named" in res["error"] and "applicant" in res["error"]


# ---------------------------------------------------------------------------------------------------------------- Word

def template_docx(path):
    d = docx.Document()
    p = d.add_paragraph()
    p.add_run("Project Report for ").bold = True
    r = p.add_run("\u201cProject ")
    r.bold = True
    p.add_run("Title\u201d").bold = True                           # a placeholder split over two runs
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "Group No:"
    t.cell(0, 1).text = "000"
    t.cell(1, 0).text = "Student1 Name"
    t.cell(1, 1).text = "Student1 Name"
    d.sections[0].header.paragraphs[0].text = "Department of Computer Applications, Batch 2024"
    d.save(str(path))


def test_a_word_file_is_changed_across_runs_tables_and_headers_keeping_formatting(tmp_path):
    src = tmp_path / "t.docx"
    template_docx(src)
    res, out = run(tmp_path, src, [{"find": "\u201cProject Title\u201d", "replace": "\u201cBloom Her\u201d"}, {"find": "000", "replace": "80"},
                                   {"find": "Batch 2024", "replace": "Batch 2026"}, {"find": "Student1 Name", "replace": "Kavya", "occurrence": 2}])
    assert res["verified"], res
    d = docx.Document(str(out))
    assert d.paragraphs[0].text == "Project Report for \u201cBloom Her\u201d"
    assert d.paragraphs[0].runs[1].bold and "Bloom Her" in d.paragraphs[0].runs[1].text      # the first run's bold is kept
    assert d.tables[0].cell(0, 1).text == "80" and d.tables[0].cell(1, 1).text == "Kavya" and d.tables[0].cell(1, 0).text == "Student1 Name"
    assert d.sections[0].header.paragraphs[0].text == "Department of Computer Applications, Batch 2026"


def test_word_ambiguity_and_unsupported_options_are_refused(tmp_path):
    src = tmp_path / "t.docx"
    template_docx(src)
    res, out = run(tmp_path, src, [{"find": "Student1 Name", "replace": "X"}])
    assert not res["saved"] and "appears 2 times" in res["error"] and not out.exists()
    res, _ = run(tmp_path, src, [{"find": "000", "replace": "1"}], keep_pages=[1])
    assert not res["saved"] and "for PDFs" in res["error"]


def test_other_file_types_are_refused(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("hello")
    res, _ = run(tmp_path, src, [{"find": "hello", "replace": "x"}])
    assert not res["saved"] and "only PDF and Word" in res["error"]
