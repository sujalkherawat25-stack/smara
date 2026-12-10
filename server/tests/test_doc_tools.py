"""edit_document as the agent calls it: a PDF or Word file the owner sent goes into the sandbox, comes back edited under a sendable
file_ref, and a follow-up change builds on that file (the owner-facing half of test_doc_engine)."""
from types import SimpleNamespace

import pytest

pytest.importorskip("pdfplumber")
pytest.importorskip("docx")
from test_doc_engine import FILL, read, template_docx, template_pdf  # noqa: E402

from src.agent import doc_tools  # noqa: E402
from src.agent.policy import SessionCtx, pre_tool_use  # noqa: E402
from src.agent.tools import TOOL_NAMES, TOOLS  # noqa: E402
from src.agent_loop import EXECUTORS, HEAVY_TOOLS, PC_DOES_IT  # noqa: E402
from src.box.sandbox import Sandbox  # noqa: E402


@pytest.fixture
def app(tmp_path, monkeypatch):
    sb = Sandbox(str(tmp_path / "jobs"), mode="local")
    template_pdf(tmp_path / "CP_documentation format.pdf")
    template_docx(tmp_path / "t.docx")
    files = {"local:a:CP_documentation format.pdf": (tmp_path / "CP_documentation format.pdf").read_bytes(), "local:a:t.docx": (tmp_path / "t.docx").read_bytes()}

    async def fetch(app, ref, ctx=None):
        if ref.startswith("sandbox:"):
            _, jid, name = ref.split(":", 2)
            return sb.read_output(jid, name), "", name
        return files[ref], "", ref.split(":", 2)[2]
    monkeypatch.setattr(doc_tools.actions, "_fetch", fetch)
    return SimpleNamespace(state=SimpleNamespace(sandbox=sb))


async def test_a_pdf_template_comes_back_filled_under_a_sendable_ref_and_chains(app):
    ctx = SimpleNamespace(tenant_id="t")
    r = await doc_tools.edit_document(app, ctx, {"file_ref": "local:a:CP_documentation format.pdf", "replacements": FILL, "keep_pages": [1]})
    assert r["verified"] and r["pages"] == 1 and r["file_ref"].startswith("sandbox:") and r["_new_files"] == [r["file_ref"]]
    assert r["filename"] == "CP_documentation_format_edited.pdf" and "send_file_to_owner" in r["next"]
    r2 = await doc_tools.edit_document(app, ctx, {"file_ref": r["file_ref"], "replacements": [{"find": "Group No: 80", "replace": "Group No: 81"}],
                                                  "output_name": "Final cover"})
    assert r2["verified"] and r2["filename"] == "Final_cover.pdf"
    _, jid, name = r2["file_ref"].split(":", 2)
    import io
    import pdfplumber
    with pdfplumber.open(io.BytesIO(app.state.sandbox.read_output(jid, name))) as pdf:
        text = pdf.pages[0].extract_text()
    assert "Group No: 81" in text and "Kavya Parmar" in text and "Group No: 80" not in text      # both changes are in the last file


async def test_a_word_file_works_and_bad_calls_are_explained(app):
    ctx = SimpleNamespace(tenant_id="t")
    r = await doc_tools.edit_document(app, ctx, {"file_ref": "local:a:t.docx", "replacements": [{"find": "000", "replace": "80"}]})
    assert r["verified"] and r["filename"] == "t_edited.docx"
    assert "nothing to change" in (await doc_tools.edit_document(app, ctx, {"file_ref": "local:a:t.docx"}))["error"]
    assert "replacements must be" in (await doc_tools.edit_document(app, ctx, {"file_ref": "local:a:t.docx", "replacements": "x"}))["error"]
    miss = await doc_tools.edit_document(app, ctx, {"file_ref": "local:a:t.docx", "replacements": [{"find": "Nothing here", "replace": "x"}]})
    assert miss["saved"] is False and "could not find" in miss["error"] and "file_ref" not in miss


async def test_a_photo_is_not_editable_and_the_error_says_what_to_ask_for(app, monkeypatch):
    async def fetch(app, ref, ctx=None):
        return b"\xff\xd8", "", "photo.jpg"
    monkeypatch.setattr(doc_tools.actions, "_fetch", fetch)
    r = await doc_tools.edit_document(app, SimpleNamespace(tenant_id="t"), {"file_ref": "local:a:photo.jpg", "replacements": FILL[:1]})
    assert "ask the owner for the original file" in r["error"]


def test_the_tool_is_registered_everywhere_a_file_tool_must_be():
    assert "edit_document" in TOOL_NAMES and "edit_document" in EXECUTORS and "edit_document" in HEAVY_TOOLS and "edit_document" in PC_DOES_IT
    desc = next(t["function"]["description"] for t in TOOLS if t["function"]["name"] == "edit_document")
    assert "keeps the logos" in desc and "SENT" in desc
    make = next(t["function"]["description"] for t in TOOLS if t["function"]["name"] == "make_document")
    assert "edit_document" in make
    owner = SessionCtx(id="s", tenant_id="t", trust="TRUSTED", files=["local:a:x.pdf"])
    other = SessionCtx(id="s", tenant_id="t", trust="UNTRUSTED", files=[])
    assert pre_tool_use(owner, "edit_document", {"file_ref": "local:a:x.pdf"}, TOOL_NAMES).verdict == "allow"
    assert pre_tool_use(other, "edit_document", {"file_ref": "local:a:x.pdf"}, TOOL_NAMES).verdict == "deny"
