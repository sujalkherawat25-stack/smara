"""The business book on Desktop (smara_books): what each tool keeps, the files it makes, what asks the owner, routines learned once
and run in code, and who carries the tools. Made-up businesses, people and GSTINs only."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from openpyxl import Workbook

from smara import books_core as B
from smara import export_core as X
from smara import native_books, native_hire, native_views
from smara.native_routines import RoutineStore, clean_steps


def gstin(first14: str) -> str:
    return next(first14 + ch for ch in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" if X.gstin_ok(first14 + ch))


ME = {"legal_name": "Test Traders", "gstin": gstin("08AABCT1111A1Z"), "address": "1 Test Road", "city": "Jaipur", "pin": "302001",
      "turnover": "up_to_5cr", "bank_details": "Test Bank A/c 000111, IFSC TEST0000001"}


REAL_PDF = {"test_an_order_becomes_a_numbered_invoice_with_its_stock_out_and_a_pdf"}   # the others get a quick stand-in file


@pytest.fixture
def book(tmp_path, monkeypatch, request):
    for name, value in (("SMARA_DESKTOP_STATE", tmp_path / "state" / "desktop.json"), ("SMARA_AUDIT_DIR", tmp_path / "audit"),
                        ("SMARA_BRIDGE_HOME", tmp_path / "bridge"), ("SMARA_NATIVE_HOME", tmp_path / "native"),
                        ("SMARA_BOOKS_DIR", tmp_path / "book"), ("SMARA_ROUTINES_DB", tmp_path / "routines.sqlite3"),
                        ("SMARA_CRM_FAKE_REPORT", tmp_path / "reports.jsonl")):
        monkeypatch.setenv(name, str(value))
    monkeypatch.setenv("SMARA_BOOKS_TODAY", "2026-12-15")
    project = tmp_path / "project"
    project.mkdir()
    if request.node.name not in REAL_PDF:      # a real PDF is printed by a browser: seconds each
        monkeypatch.setattr(native_books, "_pdf", lambda workspace, book, doc: native_books._write_text(workspace, f"Books/{doc['number']}", ".pdf", "%PDF-1.4 stand-in"))
    run = lambda tool, **args: native_books.call(tool, args, str(project))  # noqa: E731
    run("books_setup", **ME)
    run("books_save", party={"name": "Mehta Kirana", "kind": "customer", "gstin": gstin("08AAAPM1234C1Z"), "credit_days": 15, "phone": "9800000001"})
    run("books_save", party={"name": "Patel Distributors", "kind": "customer", "gstin": gstin("24AAACP5678D1Z"), "credit_days": 30, "language": "hi"})
    run("books_save", party={"name": "Rajdhani Oils", "kind": "supplier", "gstin": gstin("08AAACR9012E1Z"), "msme": "micro", "agreed_days": 30})
    run("books_save", item={"sku": "OIL", "name": "Mustard oil 1 L", "hsn": "15149120", "gst_rate": 5, "unit": "pcs", "sale_rate": 165,
                            "purchase_rate": 140, "reorder_level": 50, "reorder_qty": 200, "pack_size": 12, "supplier": "Rajdhani Oils"})
    run("books_save", item={"sku": "SOAP", "name": "Bath soap", "hsn": "34011190", "gst_rate": 18, "unit": "pcs", "sale_rate": 30, "purchase_rate": 22})
    return run, project


def stock(run, sku):
    return sum(float(row["qty"]) for row in run("books_find", what="stock", text=sku)["stock"] if row["sku"] == sku)


def receive(run, sku="OIL", qty=200, **extra):
    po = run("books_order", kind="purchase_order", party="Rajdhani Oils", lines=[{"sku": sku, "qty": qty}])["draft"]
    number = run("books_confirm", id=po["id"])["document"]["number"]
    run("books_receive", order=number, **extra)
    return number


def test_an_order_becomes_a_numbered_invoice_with_its_stock_out_and_a_pdf(book):
    run, project = book
    receive(run)
    draft = run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 24}], source_ref="WhatsApp, 15 Dec")
    assert draft["draft"]["number"] == "(draft)" and draft["draft"]["totals"]["total"] == "4,158.00"
    again = run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 24}], source_ref="WhatsApp,  15 Dec")
    assert again["already"] and again["document"]["id"] == draft["draft"]["id"]          # the same order read twice is one draft
    assert stock(run, "OIL") == 200                                                      # a draft moves nothing
    made = run("books_confirm", id=draft["draft"]["id"])
    assert made["document"]["number"] == "INV-26-27-001" and made["document"]["due"] == "2026-12-30"
    assert made["files"] == ["Invoices/INV-26-27-001.pdf"] and (project / made["files"][0]).stat().st_size > 1000
    assert stock(run, "OIL") == 176
    from smara.native_docs import call as docs
    text = json.dumps(docs("doc_read", {"path": made["files"][0]}, str(project)))
    assert "INV-26-27-001" in text and "Mehta Kirana" in text and "4,158" in text and "15149120" in text
    with pytest.raises(B.BookError, match="already issued"):
        run("books_confirm", id=draft["draft"]["id"])


def test_two_chats_issuing_at_once_get_two_numbers(book):
    run, _ = book
    receive(run)
    drafts = [run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 1}])["draft"]["id"] for _ in range(4)]
    numbers, errors = [], []

    def issue(ident):
        try:
            numbers.append(run("books_confirm", id=ident)["document"]["number"])
        except Exception as error:  # noqa: BLE001
            errors.append(error)
    threads = [threading.Thread(target=issue, args=(d,)) for d in drafts]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and sorted(numbers) == [f"INV-26-27-00{n}" for n in range(1, 5)]


def test_an_invoice_cannot_take_stock_that_is_not_there(book):
    run, _ = book
    draft = run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "SOAP", "qty": 5}])
    assert "cannot be issued until the stock is there" in draft["draft"]["warnings"][0]
    with pytest.raises(B.BookError, match="only 0 in stock"):
        run("books_confirm", id=draft["draft"]["id"])
    assert run("books_find", what="documents", kind="invoice")["documents"][0]["number"] == "(draft)"   # nothing half-done


def test_a_gst_rate_in_the_book_changes_only_on_the_owners_card(book):
    run, _ = book
    with pytest.raises(B.BookError, match="changes only with books_rate"):
        run("books_save", item={"sku": "SOAP", "gst_rate": 5})
    draft = run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "SOAP", "qty": 10}])["draft"]
    assert "books_rate" in {t["name"] for t in native_books.TOOLS} and native_books.approval_mode("books_rate") == "prompt"
    card = native_books.card("books_rate", {"sku": "SOAP", "gst_rate": 5, "reason": "customer asked"})
    assert "GST rate 18% -> 5%" in card and "Only say yes if you or your CA decided this" in card
    run("books_rate", sku="SOAP", gst_rate=5, reason="CA said soap is 5% from 22 Sep 2025")
    receive(run, "SOAP", 20)
    with pytest.raises(B.BookError, match="figures changed since it was made"):
        run("books_confirm", id=draft["id"])                  # what the owner saw on the card is what gets issued, or nothing
    redone = run("books_order", kind="invoice", id=draft["id"], party="Mehta", lines=[{"sku": "SOAP", "qty": 10}])["draft"]
    assert run("books_confirm", id=redone["id"])["document"]["totals"]["cgst"] == "7.50"


def test_procure_to_pay_with_a_short_delivery_a_higher_rate_and_an_msme_due_date(book):
    run, _ = book
    drafts = run("books_reorder")
    assert drafts["count"] == 1 and drafts["drafts"][0]["lines"][0]["qty"] == "204"          # 200 up to 17 packs of 12
    again = run("books_reorder")                                                           # the draft counts as on order
    assert again["count"] == 0 and again["drafts_already_waiting"][0]["id"] == drafts["drafts"][0]["id"] and "already wait" in again["next"]
    number = run("books_confirm", id=drafts["drafts"][0]["id"])["document"]["number"]
    got = run("books_receive", order=number, lines=[{"sku": "OIL", "qty": 190}], their_challan="DC-77")
    assert got["goods_received"]["number"] == "GRN-26-27-001" and stock(run, "OIL") == 190
    assert run("books_review")["needs_owner"] == [] or all(n["kind"] != "reorder" for n in run("books_review")["needs_owner"])
    bill = run("books_bill", party="Rajdhani", bill_no="RO/889", order=number, lines=[{"sku": "OIL", "qty": 200, "rate": 142}], their_total=29820)
    text = bill["tell_the_owner"]
    assert "does NOT match" in text and "billed 200, received 190" in text and "billed at 142.00, ordered at 140.00" in text
    assert bill["bill"]["due"] == "2027-01-14" and "MSMED Act" in bill["bill"]["due_reason"]
    assert run("books_bill", party="Rajdhani", bill_no="ro/889", order=number)["already"]       # the same bill twice is one bill
    review = run("books_review")
    assert any(n["kind"] == "bill_mismatch" for n in review["needs_owner"]) and review["money"]["you_owe_suppliers"] == "29,820.00"


def test_batches_go_out_earliest_expiry_first_and_expired_stock_is_flagged(book):
    run, _ = book
    run("books_save", item={"sku": "SYRUP", "name": "Cough syrup", "hsn": "30049011", "gst_rate": 5, "sale_rate": 90, "purchase_rate": 60,
                            "batches": True, "supplier": "Rajdhani"})
    with pytest.raises(B.BookError, match="kept by batch"):
        receive(run, "SYRUP", 10)
    po = run("books_order", kind="purchase_order", party="Rajdhani", lines=[{"sku": "SYRUP", "qty": 30}])["draft"]
    number = run("books_confirm", id=po["id"])["document"]["number"]
    run("books_receive", order=number, lines=[{"sku": "SYRUP", "qty": 10, "batch": "L2", "expiry": "2027-08-31"},
                                              {"sku": "SYRUP", "qty": 10, "batch": "L1", "expiry": "2027-01-10"},
                                              {"sku": "SYRUP", "qty": 10, "batch": "L0", "expiry": "2026-12-10"}])
    sale = run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "SYRUP", "qty": 15}])["draft"]
    made = run("books_confirm", id=sale["id"])
    assert made["document"]["lines"][0]["batches"] == [{"batch": "L1", "expiry": "2027-01-10", "qty": "10"},
                                                        {"batch": "L2", "expiry": "2027-08-31", "qty": "5"}]
    kinds = {n["kind"] for n in run("books_review")["needs_owner"]}
    assert "expired" in kinds


def test_a_production_run_short_of_a_part_says_what_to_buy_then_costs_the_finished_item(book):
    run, _ = book
    run("books_save", item={"sku": "TIN", "name": "Empty tin 15 L", "hsn": "73101090", "gst_rate": 18, "purchase_rate": 50, "supplier": "Rajdhani"})
    run("books_save", item={"sku": "OIL15", "name": "Mustard oil 15 L tin", "hsn": "15149120", "gst_rate": 5, "sale_rate": 2400})
    run("books_save", recipe={"sku": "OIL15", "makes": 1, "parts": [{"sku": "OIL", "qty": 15}, {"sku": "TIN", "qty": 1}]})
    receive(run, "OIL", 200)
    with pytest.raises(B.BookError, match="TIN: need 10, have 0"):
        run("books_produce", sku="OIL15", qty=10)
    receive(run, "TIN", 10)
    made = run("books_produce", sku="OIL15", qty=10)
    assert made["made"] == {"sku": "OIL15", "qty": "10", "unit_cost": "2,150.00"}                # 15 x 140 + 50
    assert stock(run, "OIL") == 50 and stock(run, "TIN") == 0 and stock(run, "OIL15") == 10


def test_returns_credit_notes_and_cancelling(book):
    run, project = book
    receive(run)
    inv = run("books_confirm", id=run("books_order", kind="invoice", party="Patel", lines=[{"sku": "OIL", "qty": 100}])["draft"]["id"])["document"]
    assert inv["supply"] == "inter" and inv["totals"]["igst"] == "825.00"
    note = run("books_order", kind="credit_note", against=inv["number"], lines=[{"sku": "OIL", "qty": 10}], returned=True)["draft"]
    issued = run("books_confirm", id=note["id"])["document"]
    assert issued["number"] == "CN-26-27-001" and stock(run, "OIL") == 110
    with pytest.raises(B.BookError, match="can still come back"):
        run("books_order", kind="credit_note", against=inv["number"], lines=[{"sku": "OIL", "qty": 95}], returned=True)
    with pytest.raises(B.BookError, match="credit note against it"):
        run("books_cancel", ref=inv["number"])
    other = run("books_confirm", id=run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 5}])["draft"]["id"])["document"]
    run("books_cancel", ref=other["number"], reason="wrong customer")
    assert stock(run, "OIL") == 110
    found = run("books_find", what="documents", kind="invoice")["documents"]
    assert {d["number"]: d["status"] for d in found} == {"INV-26-27-001": "issued", "INV-26-27-002": "cancelled"}
    first = run("books_report", report="gstr1", month="2026-12")
    body = json.loads((project / first["file"]).read_text(encoding="utf-8"))
    issued = next(d for d in body["doc_issue"]["doc_det"] if d["doc_num"] == 1)["docs"][0]
    assert (issued["totnum"], issued["cancel"], issued["net_issue"]) == (2, 1, 1)
    assert body["cdnr"][0]["nt"][0]["nt_num"] == "CN-26-27-001"


def test_a_walk_in_cash_sale_is_paid_at_the_counter_never_chased_and_goes_to_tally_under_cash(book):
    run, project = book
    receive(run)
    draft = run("books_order", kind="invoice", party="cash", lines=[{"sku": "OIL", "qty": 2}])["draft"]
    assert "paid in cash at the counter" in native_books.card("books_confirm", {"id": draft["id"]})
    sale = run("books_confirm", id=draft["id"])["document"]
    assert sale["status"] == "paid"
    assert run("books_dues")["count"] == 0                                    # no "Namaste Cash sale ji" reminder
    tally = run("books_report", report="tally", month="2026-12")
    xml = (project / tally["file"]).read_text(encoding="utf-8")
    assert "<PARTYLEDGERNAME>Cash</PARTYLEDGERNAME>" in xml and "Receipt" not in xml     # one sales voucher; no second receipt for its cash
    run("books_cancel", ref=sale["number"], reason="entered twice")                  # its own cash goes with it
    assert run("books_find", what="documents", kind="invoice")["documents"][0]["status"] == "cancelled"


def test_each_book_keeper_keeps_their_own_side_so_one_sale_is_never_entered_twice(book, monkeypatch):
    run, _ = book
    order = receive(run)
    monkeypatch.setenv(native_books.ROLE, "stock")
    for tool, args in (("books_order", {"kind": "invoice", "party": "Mehta", "lines": [{"sku": "OIL", "qty": 1}]}),
                       ("books_order", {"kind": "sales_order", "party": "Mehta", "lines": [{"sku": "OIL", "qty": 1}]}),
                       ("books_payment", {"direction": "in", "party": "Mehta", "amount": 100})):
        with pytest.raises(native_books.BookError, match="billing employee's side"):
            run(tool, **args)
    assert run("books_order", kind="purchase_order", party="Rajdhani", lines=[{"sku": "OIL", "qty": 5}])["draft"]
    monkeypatch.setenv(native_books.ROLE, "billing")
    for tool, args in (("books_order", {"kind": "purchase_order", "party": "Rajdhani", "lines": [{"sku": "OIL", "qty": 5}]}),
                       ("books_receive", {"order": order})):
        with pytest.raises(native_books.BookError, match="stock employee's side"):
            run(tool, **args)
    assert run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 1}])["draft"]
    from smara import native_hire
    for template, role in (("isha", "stock"), ("billing", "billing")):
        saved: dict = {}
        native_hire.hire(saved, {"template": template})
        assert native_hire.engine_config(saved["agents"][0])[f"mcp_servers.smara_books.env.{native_books.ROLE}"] == role


def test_an_invoice_for_goods_on_an_open_sales_order_warns_on_its_card(book):
    run, _ = book
    receive(run)
    so = run("books_confirm", id=run("books_order", kind="sales_order", party="Mehta", lines=[{"sku": "OIL", "qty": 10}])["draft"]["id"])["document"]
    draft = run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 10}])["draft"]
    assert f"make the invoice against {so['number']} instead" in native_books.card("books_confirm", {"id": draft["id"]})


def test_the_payment_card_names_an_older_invoice_the_amount_exactly_pays(book):
    run, _ = book
    receive(run)
    first = run("books_confirm", id=run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 10}])["draft"]["id"])["document"]
    second = run("books_confirm", id=run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 4}])["draft"]["id"])["document"]
    owed = first["totals"]["total"].replace(",", "")
    card = native_books.card("books_payment", {"direction": "in", "party": "Mehta", "amount": owed, "against": [second["number"]]})
    assert f"exactly what {first['number']}" in card
    assert "exactly" not in native_books.card("books_payment", {"direction": "in", "party": "Mehta", "amount": owed})
    assert run("books_find", what="business")["business"]["gstin"] == ME["gstin"]


def test_payments_settle_invoices_once_and_a_cancelled_payment_reopens_them(book):
    run, _ = book
    receive(run)
    a = run("books_confirm", id=run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 10}])["draft"]["id"])["document"]
    b = run("books_confirm", id=run("books_order", kind="invoice", party="Mehta", lines=[{"sku": "OIL", "qty": 20}])["draft"]["id"])["document"]
    paid = run("books_payment", direction="in", party="Mehta", amount=2000, mode="upi", ref="UTR001")
    assert [(x["number"], x["amount"]) for x in paid["settled"]] == [(a["number"], "1733.00"), (b["number"], "267.00")]
    assert run("books_payment", direction="in", party="Mehta", amount=2000, mode="upi", ref="UTR001")["already"]
    assert run("books_find", what="documents", kind="invoice", status="paid")["count"] == 1
    run("books_cancel", ref=paid["payment"], reason="bounced")
    assert run("books_find", what="documents", kind="invoice", status="paid")["count"] == 0


def test_overdue_customers_get_reminder_drafts_in_their_language_and_nothing_is_sent(book, monkeypatch):
    run, project = book
    receive(run)
    for party in ("Mehta", "Patel"):
        run("books_confirm", id=run("books_order", kind="invoice", party=party, lines=[{"sku": "OIL", "qty": 10}])["draft"]["id"])
    monkeypatch.setenv("SMARA_BOOKS_TODAY", "2027-01-20")
    made = run("books_dues")
    assert made["count"] == 2 and (project / made["file"]).is_file()
    hindi = next(d for d in made["drafts"] if d["party"] == "Patel Distributors")["message"]
    assert "नमस्ते" in hindi and "1,733" in hindi
    assert not Path(str(Path(native_books.root()) / "outbox")).exists()


def test_the_months_gst_and_tally_files(book):
    run, project = book
    order = receive(run)
    with pytest.raises(native_books.BookError, match="the bill's own figures"):
        run("books_bill", party="Rajdhani", bill_no="RO/1", order=order)          # never the order's figures copied onto the bill
    run("books_bill", party="Rajdhani", bill_no="RO/1", order=order, lines=[{"sku": "OIL", "qty": 200, "rate": 140}])
    for party, qty in (("Mehta", 10), ("Patel", 20), ("cash", 2)):
        run("books_confirm", id=run("books_order", kind="invoice", party=party, lines=[{"sku": "OIL", "qty": qty}])["draft"]["id"])
    first = run("books_report", report="gstr1", month="2026-12")
    body = json.loads((project / first["file"]).read_text(encoding="utf-8"))
    assert body["gstin"] == ME["gstin"] and body["fp"] == "122026" and len(body["b2b"]) == 2 and body["b2cs"]
    work = run("books_report", report="gstr3b", month="2026-12")
    assert work["input_tax_4_a_5"]["cgst"] == "700.00" and (project / work["file"]).is_file()
    tally = run("books_report", report="tally", month="2026-12")
    assert tally["vouchers"] == 4 and "Rajdhani Oils" in tally["ledgers_used"] and "Purchase @ 5%" in tally["ledgers_used"]
    assert run("books_report", report="einvoice")["count"] == 0                                 # up to Rs 5 crore: no e-invoices
    run("books_setup", turnover="5_to_10cr")
    inv = run("books_find", what="documents", kind="invoice", party="Mehta")["documents"][0]["number"]
    asks = run("books_report", report="einvoice", number=inv)
    assert "file" not in asks and "Mehta Kirana's address and city are missing" in asks["problems"][0]
    run("books_save", party={"name": "Mehta Kirana", "address": "4 Bazaar Lane", "city": "Jaipur", "pin": "302002"})
    made = run("books_report", report="einvoice", number=inv)
    irp = json.loads((project / made["file"]).read_text(encoding="utf-8"))
    assert irp["Version"] == "1.1" and irp["DocDtls"]["No"] == inv and irp["SellerDtls"]["Gstin"] == ME["gstin"]


def test_items_parties_and_opening_stock_come_from_a_tally_export_once(book):
    run, project = book
    (project / "items.csv").write_text("Name of Item,Part No,HSN/SAC,GST Rate,Units,Rate,Reorder Level\n"
                                       "Mustard oil 1 L,OIL,15149120,5%,Pcs,165,50\nGhee 500 ml,GHEE,04059020,12,Pcs,310,20\n"
                                       "Grand Total,,,,,,\n", encoding="utf-8")
    first = run("books_import", what="items", file="items.csv")
    assert first["added"] == 1 and first["unchanged_or_already_read"] == 1 and "OIL" not in json.dumps(first["problems"])
    assert any("22 Sep 2025" in p for p in first["problems"])                                   # ghee at 12%: the owner is told
    (project / "items2.csv").write_text("Name of Item,Part No,HSN/SAC,GST Rate\nMustard oil 1 L,OIL,15149120,18\n", encoding="utf-8")
    second = run("books_import", what="items", file="items2.csv")
    assert "changes only with books_rate" in second["problems"][0]
    assert run("books_find", what="items", text="OIL")["items"][0]["gst_rate"] == "5"
    (project / "stock.csv").write_text("Item Name,Batch No,Expiry Date,Closing Qty,Closing Rate\nGhee 500 ml,G1,31-03-2027,40,280\n", encoding="utf-8")
    assert run("books_import", what="stock", file="stock.csv")["added"] == 1
    assert run("books_import", what="stock", file="stock.csv")["unchanged_or_already_read"] == 1
    assert stock(run, "GHEE") == 40


def test_what_asks_the_owner_and_what_their_card_says(book):
    run, _ = book
    receive(run)
    asks = {t["name"] for t in native_books.TOOLS if native_books.approval_mode(t["name"]) == "prompt"}
    assert asks == {"books_setup", "books_rate", "books_confirm", "books_payment", "books_adjust", "books_cancel", "books_routine_approve"}
    draft = run("books_order", kind="invoice", party="Patel", lines=[{"sku": "OIL", "qty": 10}])["draft"]
    card = native_views.describe("smara_books", "books_confirm", {"id": draft["id"]})
    assert card.startswith("Issue tax invoice to Patel Distributors") and "IGST Rs 82.50" in card and "total Rs 1,733.00" in card
    assert "Nothing is sent" in card
    pay = native_views.describe("smara_books", "books_payment", {"direction": "in", "party": "Patel", "amount": 1733, "mode": "upi"})
    assert "RECEIVED from Patel Distributors" in pay and "really reached your bank" in pay
    assert "Saying yes does nothing" in native_views.describe("smara_books", "books_confirm", {"id": "D9999"})
    with pytest.raises(B.BookError, match="A routine never"):
        native_books.call("books_payment", {"direction": "in", "party": "Patel", "amount": 1}, "", routine=True)


def test_a_job_done_once_is_learned_approved_on_a_card_and_then_runs_by_itself(book, tmp_path):
    run, project = book
    run("books_review")
    run("books_reorder")
    made = run("books_routine_learn", name="Morning stock check", every="day", at="08:30")
    assert "Check the business book" in made["card"] and "DRAFT purchase order" in made["card"] and "never covered" in made["card"]
    shown = native_views.describe("smara_books", "books_routine_approve", {"routine_id": made["routine_id"], "card_hash": made["card_hash"]})
    assert shown == made["card"]
    assert RoutineStore().get(made["routine_id"])["state"] == "draft"
    run("books_routine_approve", routine_id=made["routine_id"], card_hash=made["card_hash"])
    from smara import books_routines
    done = books_routines.tick(now=time.time() + 86400 * 2)
    assert len(done) == 1 and done[0]["failed"] == 0 and "1 earlier draft purchase order(s) still wait for you" in done[0]["report"]
    assert "Check: nothing needs you today" in done[0]["report"]           # the reorder is covered by the draft, which is not yet old
    assert "Nothing was issued, paid, sent or filed" in done[0]["report"]
    sent = [json.loads(line) for line in (tmp_path / "reports.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(sent) == 1 and sent[0]["key"].startswith("books-routine:")
    assert books_routines.tick(now=time.time() + 86400 * 2) == []                       # once per occurrence
    for tool in ("books_confirm", "books_payment", "books_cancel", "books_adjust", "books_rate"):
        with pytest.raises(ValueError):
            clean_steps([{"tool": tool}])


def test_only_the_book_keepers_carry_the_tools(book, tmp_path):
    settings = native_books.runtime_settings(tmp_path)
    assert settings["mcp_servers.smara_books.enabled"] is False
    assert settings["mcp_servers.smara_books.tools.books_confirm.approval_mode"] == "prompt"
    assert settings["mcp_servers.smara_books.tools.books_order.approval_mode"] == "approve"
    for template in ("isha", "billing"):
        assert native_hire.engine_config({"id": template, "template": template, "can_use": []})["mcp_servers.smara_books.enabled"] is True
    assert "mcp_servers.smara_books.enabled" not in native_hire.engine_config({"id": "priya", "template": "priya", "can_use": []})
    for template in ("isha", "billing"):
        job = native_hire.BY_ID[template]["job"]
        assert "books_review" in job and "never" in job and len(job) <= 1100


def test_the_server_speaks_mcp_and_keeps_rupees_and_hindi(book, tmp_path):
    run, project = book
    src = Path(native_books.__file__).parents[1]
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "books_find", "arguments": {"what": "parties", "text": "patel"}}},
             {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "books_confirm", "arguments": {"id": "nope"}}}]
    done = subprocess.run([sys.executable, "-m", "smara.native_books", "--workspace", str(project)], input="\n".join(json.dumps(x) for x in lines) + "\n",
                          capture_output=True, text=True, encoding="utf-8", timeout=60, env={**__import__("os").environ, "PYTHONPATH": str(src)})
    replies = [json.loads(line) for line in done.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4]
    assert len(replies[1]["result"]["tools"]) == len(native_books.TOOLS)
    assert "Patel Distributors" in replies[2]["result"]["content"][0]["text"] and replies[2]["result"]["isError"] is False
    assert replies[3]["result"]["isError"] and replies[3]["result"]["content"][0]["text"].startswith("Business book refused:")


def test_a_reverse_charge_bill_owes_the_supplier_the_value_and_a_blocked_one_claims_nothing(book):
    """A GTA freight bill (reverse charge) and a staff-lunch bill (s.17(5)), as the owner records them; 2 Jan 2027 stress test."""
    run, project = book
    run("books_save", party={"name": "Marwar Roadlines", "kind": "supplier", "gstin": gstin("08AAACM6666F1Z")})
    run("books_save", item={"sku": "FREIGHT", "name": "Freight", "hsn": "996511", "gst_rate": 5, "kind": "service", "purchase_rate": 15000})
    run("books_save", item={"sku": "SALT", "name": "Salt", "hsn": "25010010", "gst_rate": 0, "zero": "nil", "sale_rate": 20})
    freight = run("books_bill", party="Marwar", bill_no="LR/445", lines=[{"sku": "FREIGHT", "qty": 1}], their_total=15000, reverse_charge=True)
    assert freight["bill"]["totals"]["total"] == "15,000.00" and "reverse charge" in freight["tell_the_owner"]
    assert "does NOT match" not in freight["tell_the_owner"]                          # their 15,000 is right: they charged no GST
    lunch = run("books_bill", party="Rajdhani", bill_no="RO/77", lines=[{"sku": "SOAP", "qty": 10, "rate": 100}], blocked_itc=True)
    assert "blocked" in lunch["tell_the_owner"]
    working = run("books_report", report="gstr3b", month="2026-12")
    assert working["reverse_charge_3_1_d"]["cgst"] == "375.00" and working["input_tax_4_a_3"]["cgst"] == "375.00"
    assert working["blocked_4_b_1"]["cgst"] == "90.00"
    with pytest.raises(Exception, match="books_rate"):
        run("books_save", item={"sku": "SALT", "name": "Salt", "zero": "exempt"})       # what a 0% item is changes on the owner's card
    changed = run("books_rate", sku="SALT", zero="exempt", reason="CA says exempt")
    assert changed["now"]["gst_rate"] == "0" and changed["done"]


def test_tallys_taxability_column_says_what_a_zero_rated_item_is_and_an_unsaid_one_is_asked_about(book):
    """2 Jan 2027 mock month: the import read no Taxability, so exempt milk and non-GST diesel went into the return as nil-rated, unsaid."""
    run, project = book
    wb = Workbook()
    for row in (["Item Code", "Item Name", "HSN/SAC", "Taxability", "GST Rate", "Unit", "Sale Rate"], ["TIN", "Oil tin", "15149120", "Taxable", 5, "PCS", 900],
                ["MILK", "Fresh milk", "04012000", "Exempt", 0, "LTR", 60], ["DIES", "Diesel", "27101944", "Non-GST", 0, "LTR", 90],
                ["SALT", "Salt", "25010010", "Nil Rated", "", "KGS", 20], ["CURD", "Loose curd", "04039010", "", "Exempt", "KGS", 80],
                ["EGGS", "Eggs", "04072100", "", 0, "NOS", 7]):
        wb.active.append(row)
    wb.save(project / "items.xlsx")
    made = run("books_import", what="items", file="items.xlsx")
    kinds = {i["sku"]: i.get("zero") for i in run("books_find", what="items", limit=50)["items"]}
    assert (kinds["TIN"], kinds["MILK"], kinds["DIES"], kinds["SALT"], kinds["CURD"], kinds["EGGS"]) == (None, "exempt", "non_gst", "nil", "exempt", None)
    assert [p for p in made["problems"] if "Eggs" in p and "nil-rated" in p] and not [p for p in made["problems"] if "milk" in p.lower() and "MILK" in p]
    run("books_import", what="stock", file=_stock_file(project, [("EGGS", 500), ("MILK", 100)]))
    draft = run("books_order", kind="invoice", party="cash", lines=[{"sku": "EGGS", "qty": 100}, {"sku": "MILK", "qty": 10}])["draft"]
    run("books_confirm", id=draft["id"])
    first = run("books_report", report="gstr3b", month="2026-12")
    assert (first["nil_rated_3_1_c"], first["non_gst_3_1_e"]) == ("1,300.00", "0.00") and "Eggs" in first["ask_the_owner"] and "milk" not in first["ask_the_owner"].split("Ask if")[0]
    run("books_save", item={"sku": "EGGS", "zero": "exempt"})                       # said after the sale: the month's return takes it
    done = run("books_report", report="gstr1", month="2026-12")
    assert "ask_the_owner" not in done
    nil = json.loads((project / done["file"]).read_text(encoding="utf-8"))["nil"]["inv"]
    assert sum(r["nil_amt"] for r in nil) == 0 and sum(r["expt_amt"] for r in nil) == 1300.0


def _stock_file(project, rows):
    wb = Workbook()
    wb.active.append(["Item Code", "Item Name", "Closing Qty", "Rate"])
    for sku, qty in rows:
        wb.active.append([sku, sku, qty, 5])
    wb.save(project / "stock.xlsx")
    return "stock.xlsx"
