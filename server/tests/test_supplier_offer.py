"""Smara cannot message a supplier: send_whatsapp_message reaches the owner or a saved customer, and a supplier read from a purchase
register is not saved. It used to offer a supplier message "for their approval" after a GST match, then had no way to make the
approval card. Every place the model reads about this now says the owner sends the text from their own WhatsApp."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

from evals import ca_data as cd
from src.agent import actions, ca_reports, documents, extras, gst, skills
from src.agent.policy import SessionCtx
from src.agent.tools import TOOLS

OWN = "own WhatsApp"


def test_the_gst_result_offers_text_the_owner_sends(monkeypatch):
    f, _ = cd.gst_pair()
    files = {"g1": ("purchase_register_oct.xlsx", f["purchase_register_oct.xlsx"]), "g2": ("GSTR2B_102026.xlsx", f["GSTR2B_102026.xlsx"])}

    async def fetch(app, ref, ctx=None):
        name, data = files[ref]
        return data, "", name

    async def send(app, ctx, args, **kw):
        return {"sent": True}

    async def make(app, ctx, args):
        return {"file_ref": "sandbox:j:r.pdf", "filename": "r.pdf", "_new_files": ["sandbox:j:r.pdf"]}

    async def excel(app, name, sheets):
        return f"sandbox:j:{name}", name
    monkeypatch.setattr(actions, "_fetch", fetch)
    monkeypatch.setattr(extras, "send_file_to_owner", send)
    monkeypatch.setattr(documents, "make_document", make)
    monkeypatch.setattr(ca_reports, "excel_file", excel)
    ctx = SessionCtx("s", "t", "TRUSTED", files=tuple(files))
    hint = asyncio.run(gst.gst_reconcile(SimpleNamespace(), ctx, {"books_file_ref": "g1", "gstr2b_file_ref": "g2"}))["next"]
    assert OWN in hint and "You cannot message a supplier" in hint and "for their approval" not in hint


def test_a_rejected_send_says_what_to_do_instead(monkeypatch):
    async def nobody(pool, tenant_id, party_id):
        return None
    monkeypatch.setattr(actions, "party_in_tenant", nobody)
    app = SimpleNamespace(state=SimpleNamespace(pool=None))
    error = asyncio.run(actions.validate_gated(app, SessionCtx("s", "t", "TRUSTED"), "send_whatsapp_message",
                                               {"to": "New Pipes", "text": "Please report the invoice."}))
    assert OWN in error and "supplier" in error and "record a sale" in error


def test_the_skill_and_the_send_tool_promise_no_supplier_send():
    root = Path(__file__).resolve().parents[1] / "skills"
    body = skills._load(str(root))["gst-purchase-reconciliation"]["body"]
    assert len(body) < skills.MAX_BODY, "a longer skill is cut off before the model reads its end"
    assert "You cannot message suppliers" in body and body.count(OWN) >= 3
    assert "for the owner's approval" not in body and "to the owner for approval" not in body
    send = next(t["function"] for t in TOOLS if t["function"]["name"] == "send_whatsapp_message")
    assert "supplier" in send["description"] and OWN in send["description"]
