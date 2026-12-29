"""The export desk tool with a real database (made-up people and clients only)."""
import asyncio
import json
from datetime import date
from types import SimpleNamespace

import pytest
from test_agent_db import env  # noqa: F401

from src.accounts import google
from src.agent import ca_reports, documents, export_desk, extras
from src.agent.policy import SessionCtx, pre_tool_use
from src.agent.tools import TOOL_NAMES

SETUP = {"action": "setup", "legal_name": "Asha Rao", "address": "12 Lake Road, Pune 411001", "gstin": "27ABCDE1234F1Z0", "sac": "998314",
         "lut_arn": "AD2704260012345", "purpose_code": "P0802"}
INVOICE = {"action": "invoice", "client": "Northwind Labs LLC", "client_address": "1 Main St, Austin TX", "country": "United States",
           "currency": "USD", "amount": 2000, "rate": 85.5, "rate_source": "RBI reference rate", "description": "Web app development, November"}


@pytest.fixture
def desk(env, monkeypatch):
    made, sent, reports, jsons = [], [], [], {}

    async def make_document(app, ctx, args):
        made.append(args)
        return {"file_ref": f"sandbox:j{len(made)}:invoice.pdf", "filename": "invoice.pdf"}

    async def send_file(app, ctx, args, report_ref=None):
        sent.append(args)
        return {"sent": True}

    async def deliver(app, ctx, **kw):
        reports.append(kw)
        return {"files": [kw["xl_name"]], "sent": [kw["xl_name"]], "not_sent": {}, "file_refs": {}, "_new_files": []}

    class Sandbox:
        async def run(self, code, inputs, timeout_s=60, owner=None):
            d = json.loads(inputs["_data.json"])
            jsons[d["name"]] = d["json"]
            return {"job_id": "j9", "outputs": [d["name"]]}

    monkeypatch.setattr(documents, "make_document", make_document)
    monkeypatch.setattr(extras, "send_file_to_owner", send_file)
    monkeypatch.setattr(ca_reports, "deliver", deliver)
    monkeypatch.setattr(export_desk, "_today", lambda: date(2026, 12, 20))
    env.app.state.sandbox = Sandbox()
    ctx = SessionCtx("chat-1", str(env.t.id), "TRUSTED")
    run = lambda args, c=ctx: export_desk.export_desk(env.app, c, args)
    return SimpleNamespace(env=env, run=run, ctx=ctx, made=made, sent=sent, reports=reports, jsons=jsons)


async def test_setup_asks_for_what_is_missing_and_refuses_a_wrong_gstin(desk):
    r = await desk.run({"action": "setup"})
    assert r["missing"][:3] == ["name or business name", "address", "GSTIN"] and "LUT ARN for FY 2026-27" in r["missing"][3]
    assert "not a valid GSTIN" in (await desk.run({"action": "setup", "gstin": "27ABCDE1234"}))["error"]
    r = await desk.run(SETUP)
    assert r["missing"] == [] and "LUT for 2026-27" in r["saved"] and "nightly check" in r["next"]
    shown = await desk.run({"action": "setup"})
    assert shown["profile"]["gstin"] == "27ABCDE1234F1Z0" and shown["profile"]["luts"] == [{"fy": "2026-27", "arn": "AD2704260012345"}]


async def test_invoices_are_numbered_in_order_even_when_two_are_asked_at_once(desk):
    await desk.run(SETUP)
    asks = await desk.run({"action": "invoice", "client": "Northwind", "currency": "USD", "amount": 100})
    assert "cannot_make_yet" in asks and any("exchange rate" in a for a in asks["cannot_make_yet"]) and not desk.made
    a, b = await asyncio.gather(desk.run(INVOICE), desk.run({**INVOICE, "client": "Contoso GmbH", "currency": "EUR", "rate": 92, "amount": 900}))
    assert sorted([a["invoice"]["number"], b["invoice"]["number"]]) == ["EXP-26-27-001", "EXP-26-27-002"]
    first = a if a["invoice"]["client"].startswith("Northwind") else b
    assert first["invoice"]["inr_value"] == "171000.00" and first["invoice"]["under_lut"] and first["pdf_sent"]
    page = json.dumps(desk.made[0]["blocks"])
    assert "LETTER OF UNDERTAKING WITHOUT PAYMENT OF INTEGRATED TAX" in page and "AD2704260012345" in page and desk.made[0]["style"] == "invoice"
    assert "due under RBI rules by" in first["next"]
    old = await desk.run({**INVOICE, "date": "2026-12-01"})
    assert "back-dated" in old["error"]                                  # a later invoice exists: the order Rule 46 needs would break


async def test_payments_match_their_invoices_and_the_same_fira_is_kept_once(desk):
    await desk.run(SETUP)
    await desk.run(INVOICE)
    await desk.run({**INVOICE, "amount": 1500})
    await desk.run({**INVOICE, "amount": 1500, "description": "Support, November"})
    r = await desk.run({"action": "receipt", "date": "2026-12-15", "payer": "NORTHWIND LABS", "currency": "USD", "amount": 1950,
                        "inr_amount": 166140, "fira_no": "FIRA-2026-0007"})
    assert r["matched"] == [{"invoice": "EXP-26-27-001", "amount": "1950.00", "charges": "50.00"}] and "charges" in r and "no_proof" not in r
    again = await desk.run({"action": "receipt", "date": "2026-12-15", "payer": "NORTHWIND LABS", "currency": "USD", "amount": 1950, "fira_no": "FIRA-2026-0007"})
    assert again["already_recorded"]
    twin = await desk.run({"action": "receipt", "date": "2026-12-18", "payer": "Northwind Labs", "currency": "USD", "amount": 1500})
    assert twin["matched"] == [] and twin["choices"] == ["EXP-26-27-002", "EXP-26-27-003"] and "no_proof" in twin
    m = await desk.run({"action": "match", "receipt_id": twin["id"], "invoices": ["EXP-26-27-003"]})
    assert m["matched"] == [{"invoice": "EXP-26-27-003", "amount": "1500.00"}]
    bad = await desk.run({"action": "match", "receipt_id": twin["id"], "invoices": ["EXP-26-27-999"]})
    assert "unknown" in bad["error"]
    listed = await desk.run({"action": "list"})
    open_ = {x["number"]: x["open"] for x in listed["invoices"]}
    assert open_ == {"EXP-26-27-001": "0.00", "EXP-26-27-002": "1500.00", "EXP-26-27-003": "0.00"}   # the $50 the bank kept settles it


async def test_review_tax_edf_gstr1_and_the_binder_come_from_the_desk(desk):
    await desk.run(SETUP)
    await desk.run({**INVOICE})
    await desk.run({"action": "receipt", "date": "2026-12-19", "payer": "Someone", "currency": "GBP", "amount": 300, "inr_amount": 33000})
    rv = await desk.run({"action": "review"})
    whats = " | ".join(i["what"] for i in rv["needs_you"])
    assert "has no invoice" in whats and rv["unpaid"] == {"USD": "2,000.00"} and rv["setup_missing"] == []
    t = await desk.run({"action": "tax", "other_receipts": 600000})
    assert t["received_so_far"] == "633000.00" and t["fy"] == "2026-27"
    e = await desk.run({"action": "edf", "month": "2026-12"})
    assert e["rows"] == 1 and e["due_by"] == "2027-01-30" and desk.reports[-1]["xl_name"] == "EDF_2026-12.xlsx"
    assert (await desk.run({"action": "edf", "month": "2026-10"}))["rows"] == 0
    assert (await desk.run({"action": "edf_filed", "month": "2026-12"}))["edf_filed"] == "2026-12"
    g = await desk.run({"action": "gstr1", "month": "2026-12", "hsn_description": "Software development"})
    j = desk.jsons["GSTR1_27ABCDE1234F1Z0_122026.json"]
    assert g["json_sent"] and j["fp"] == "122026" and j["exp"][0]["inv"][0]["inum"] == "EXP-26-27-001" and j["hsn"]["hsn_b2c"][0]["hsn_sc"] == "998314"
    assert desk.sent[-1]["caption"].startswith("GSTR-1 upload file")
    client = await desk.run({"action": "gstr1", "month": "2026-12", "gstin": "29AAACB1234C1ZB"})
    assert "nil GSTR-1" in client["note"]                                # a client's file never carries the desk's own exports
    nil = await desk.run({"action": "gstr1", "month": "2026-10"})
    assert "nil GSTR-1" in nil["note"]
    b = await desk.run({"action": "list", "binder": True})
    sheets = {s[0]: s for s in desk.reports[-1]["sheets"]}
    assert set(sheets) == {"Invoices", "Payments", "Tax estimate"} and sheets["Invoices"][2][0][0] == "EXP-26-27-001" and b["invoices"]


async def test_cancelling_keeps_the_number_and_a_paid_invoice_cannot_be_cancelled(desk):
    await desk.run(SETUP)
    await desk.run(INVOICE)
    await desk.run({**INVOICE, "amount": 700})
    await desk.run({"action": "receipt", "date": "2026-12-19", "payer": "Northwind", "currency": "USD", "amount": 2000})
    assert "cannot be cancelled" in (await desk.run({"action": "cancel_invoice", "number": "EXP-26-27-001"}))["error"]
    assert (await desk.run({"action": "cancel_invoice", "number": "EXP-26-27-002"}))["cancelled"] == "EXP-26-27-002"
    nxt = await desk.run({**INVOICE, "amount": 50})
    assert nxt["invoice"]["number"] == "EXP-26-27-003"
    await desk.run({"action": "gstr1", "month": "2026-12"})
    docs = desk.jsons["GSTR1_27ABCDE1234F1Z0_122026.json"]["doc_issue"]["doc_det"][0]["docs"][0]
    assert docs == {"num": 1, "from": "EXP-26-27-001", "to": "EXP-26-27-003", "totnum": 3, "cancel": 1, "net_issue": 2}


async def test_one_persons_desk_is_never_seen_by_another(desk):
    await desk.run(SETUP)
    await desk.run(INVOICE)
    other = SessionCtx("chat-2", str(desk.env.other.id), "TRUSTED")
    assert (await desk.run({"action": "list"}, other)) == {"invoices": [], "payments": []}


def test_who_may_change_the_desk_and_what_needs_a_tap():
    v = lambda ctx, a: pre_tool_use(ctx, "export_desk", a, TOOL_NAMES).verdict
    owner = SessionCtx("s", "t", "TRUSTED")
    nightly = SessionCtx("s", "t", "SYSTEM", asked_by_owner=True)
    job = SessionCtx("s", "t", "SYSTEM")
    stranger = SessionCtx("s", "t", "UNTRUSTED", party_id="p")
    assert v(owner, {"action": "invoice"}) == "allow" and v(owner, {"action": "review"}) == "allow"
    assert v(owner, {"action": "cancel_invoice", "number": "EXP-26-27-002"}) == "approve"
    tap = pre_tool_use(owner, "export_desk", {"action": "setup", "bank_details": "A/c 999 IFSC X"}, TOOL_NAMES)
    assert tap.verdict == "approve" and "A/c 999 IFSC X" in tap.card and "pay into this account" in tap.card   # where clients pay: always a card
    assert v(nightly, {"action": "setup", "bank_details": "A/c 999"}) == "deny"
    # a payment no bank document shows, and a match the owner chooses: a card naming what will show as paid
    said = pre_tool_use(owner, "export_desk", {"action": "receipt", "payer": "Northwind", "currency": "USD", "amount": 2000, "date": "2026-12-19"}, TOOL_NAMES)
    assert said.verdict == "approve" and said.card.startswith("Record USD 2,000.00 from Northwind on 19 Dec 2026 as received?")
    assert v(owner, {"action": "receipt", "file_ref": "local:abcdefghijklmnop:fira.pdf"}) == "allow"
    moved = pre_tool_use(owner, "export_desk", {"action": "match", "receipt_id": "9f3a", "invoices": ["EXP-26-27-002"]}, TOOL_NAMES)
    assert moved.verdict == "approve" and moved.card.startswith("Mark EXP-26-27-002 as paid from payment 9f3a?")
    assert v(nightly, {"action": "receipt", "amount": 2000}) == "deny" and v(nightly, {"action": "match", "invoices": ["x"]}) == "deny"
    assert v(nightly, {"action": "review"}) == "allow" and v(nightly, {"action": "receipt", "file_ref": "local:abcdefghijklmnop:fira.pdf"}) == "allow"
    assert v(nightly, {"action": "invoice"}) == "deny" and v(nightly, {"action": "setup", "gstin": "x"}) == "deny"
    assert v(job, {"action": "receipt"}) == "deny" and v(job, {"action": "review"}) == "allow"
    assert v(stranger, {"action": "review"}) == "deny"
    assert v(owner, {"action": "gstr1", "sales_file_ref": "whatsapp:someone-else:x.xlsx"}) == "deny"
    g = lambda ctx, a: pre_tool_use(ctx, "gmail", a, TOOL_NAMES).verdict
    assert g(nightly, {"action": "search", "query": "FIRA"}) == "allow" and g(nightly, {"action": "save_attachment", "id": "x"}) == "allow"
    assert g(nightly, {"action": "draft", "to": "a@b.co", "body": "x"}) == "deny" and g(job, {"action": "search"}) == "deny"
    assert g(owner, {"action": "send", "to": "a@b.co", "body": "x"}) == "approve"


def test_an_emails_attachments_are_listed_with_their_ids():
    payload = {"mimeType": "multipart/mixed", "parts": [
        {"mimeType": "text/plain", "body": {"data": "aGk="}},
        {"mimeType": "application/pdf", "filename": "FIRA_Dec.pdf", "body": {"attachmentId": "ANGjdJ8x", "size": 20480}},
        {"mimeType": "multipart/alternative", "parts": [{"mimeType": "image/png", "filename": "logo.png", "body": {"attachmentId": "ANGjdJ9y", "size": 512}}]}]}
    assert [(a["name"], a["attachment_id"], a["size_kb"]) for a in google._attachments(payload)] == [("FIRA_Dec.pdf", "ANGjdJ8x", 20), ("logo.png", "ANGjdJ9y", 0)]


async def test_the_bank_message_then_the_fira_is_one_payment_and_the_tax_counts_it_once(desk):
    await desk.run(SETUP)
    await desk.run(INVOICE)
    sms = await desk.run({"action": "receipt", "date": "2026-12-15", "payer": "Northwind Labs", "currency": "USD", "amount": 2000, "bank_ref": "BKREF1"})
    assert sms["matched"] == [{"invoice": "EXP-26-27-001", "amount": "2000.00"}] and "no_rupees" in sms
    assert (await desk.run({"action": "tax"}))["not_counted"]["payments"] == ["2026-12-15 USD 2,000.00"]
    fira = await desk.run({"action": "receipt", "date": "2026-12-17", "payer": "NORTHWIND LABS LLC", "currency": "USD", "amount": 2000,
                           "inr_amount": 170400, "fira_no": "FIRA-77"})
    assert fira["filled_in"] == sms["id"] and set(fira["added"]) == {"fira_no", "inr_amount"} and "separate=true" in fira["note"]
    listed = await desk.run({"action": "list"})
    assert len(listed["payments"]) == 1 and listed["payments"][0]["fira"] == "FIRA-77"
    t = await desk.run({"action": "tax"})
    assert t["received_so_far"] == "170400.00" and "not_counted" not in t
    again = await desk.run({"action": "receipt", "date": "2026-12-17", "currency": "USD", "amount": 2000, "fira_no": "fira-77"})
    assert again["already_recorded"]
    other = await desk.run({"action": "receipt", "date": "2026-12-18", "payer": "Northwind Labs", "currency": "USD", "amount": 2000,
                            "fira_no": "FIRA-78", "separate": True})
    assert other["recorded"] and len((await desk.run({"action": "list"}))["payments"]) == 2
