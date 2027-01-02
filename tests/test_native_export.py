"""The export desk on Desktop (smara_export): the same rules file as the hosted server, the desk's records, the files it makes,
reading a sales register for GSTR-1, and who carries the tools. Made-up people and clients only."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from smara import export_core, native_export, native_hire, native_views

HERE = Path(__file__).resolve().parent
SETUP = {"legal_name": "Asha Rao", "address": "12 Lake Road, Pune 411001", "gstin": "27ABCDE1234F1Z0", "sac": "998314",
         "lut_arn": "AD2704260012345", "purpose_code": "P0802", "bank_details": "Test Bank, A/c 000111222, IFSC TEST0000001"}
INVOICE = {"client": "Northwind Labs LLC", "client_address": "1 Main St, Austin TX", "country": "United States", "currency": "USD",
           "amount": 2000, "rate": 85.5, "rate_source": "RBI reference rate", "description": "Web app development, November"}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    for name, value in (("SMARA_DESKTOP_STATE", tmp_path / "state" / "desktop.json"), ("SMARA_AUDIT_DIR", tmp_path / "audit"),
                        ("SMARA_BRIDGE_HOME", tmp_path / "bridge"), ("SMARA_NATIVE_HOME", tmp_path / "native"),
                        ("SMARA_EXPORT_DIR", tmp_path / "export")):
        monkeypatch.setenv(name, str(value))
    monkeypatch.setenv("SMARA_EXPORT_TODAY", "2026-12-20")
    project = tmp_path / "project"
    project.mkdir()
    run = lambda tool, **args: native_export.call(tool, args, str(project))  # noqa: E731
    return run, project


def test_the_rules_file_is_the_hosted_servers_own():
    server = (HERE.parent / "server" / "src" / "agent" / "exporter.py").read_bytes().replace(b"\r\n", b"\n")
    assert Path(export_core.__file__).read_bytes().replace(b"\r\n", b"\n") == server


def test_an_invoice_is_numbered_kept_and_made_as_a_pdf_with_the_lut_words(desk):
    run, project = desk
    assert "LUT ARN for FY 2026-27" in run("export_setup")["missing"][-1]
    with pytest.raises(ValueError, match="not a valid GSTIN"):
        run("export_setup", gstin="27ABCDE")
    saved = run("export_setup", **SETUP)
    assert saved["missing"] == [] and "LUT for 2026-27" in saved["saved"]
    asks = run("export_invoice", client="Northwind", currency="USD", amount=100)
    assert any("exchange rate" in a for a in asks["cannot_make_yet"]) and not (project / "Export invoices").exists()
    made = run("export_invoice", **INVOICE)
    assert made["invoice"]["number"] == "EXP-26-27-001" and made["invoice"]["inr_value"] == "171000.00"
    assert made["path"] == "Export invoices/EXP-26-27-001.pdf" and (project / made["path"]).stat().st_size > 1000
    from smara.native_docs import call as docs
    text = json.dumps(docs("doc_read", {"path": made["path"]}, str(project)))
    assert "LETTER OF UNDERTAKING" in text and "AD2704260012345" in text and "171,000" in text.replace("1,71,000", "171,000")
    assert run("export_invoice", **{**INVOICE, "amount": 500})["invoice"]["number"] == "EXP-26-27-002"
    with pytest.raises(ValueError, match="back-dated"):
        run("export_invoice", **{**INVOICE, "date": "2026-12-01"})


def test_two_chats_making_invoices_at_once_get_two_numbers(desk):
    run, _ = desk
    run("export_setup", **SETUP)
    numbers, errors = [], []

    def one(amount):
        try:
            numbers.append(run("export_invoice", **{**INVOICE, "amount": amount})["invoice"]["number"])
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=one, args=(100 + k,)) for k in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and sorted(numbers) == [f"EXP-26-27-00{k}" for k in range(1, 5)]


def test_payments_match_review_tax_edf_binder_and_cancel(desk):
    run, project = desk
    run("export_setup", **SETUP)
    run("export_invoice", **INVOICE)
    run("export_invoice", **{**INVOICE, "amount": 1500})
    run("export_invoice", **{**INVOICE, "amount": 1500, "description": "Support, November"})
    (project / "fira.pdf").write_bytes(b"%PDF-1.4 made-up")
    paid = run("export_payment", date="2026-12-15", payer="NORTHWIND LABS", currency="USD", amount=1950, inr_amount=166140,
               fira_no="FIRA-2026-0007", file="fira.pdf")
    assert paid["matched"] == [{"invoice": "EXP-26-27-001", "amount": "1950.00", "charges": "50.00"}] and "charges" in paid and "no_proof" not in paid
    assert run("export_payment", date="2026-12-15", payer="Northwind", currency="USD", amount=1950, fira_no="FIRA-2026-0007", file="fira.pdf")["already_recorded"]
    with pytest.raises(ValueError, match="inside the project"):
        run("export_payment", date="2026-12-16", currency="USD", amount=5, file="../outside.pdf")
    with pytest.raises(ValueError, match="bank's document"):       # a client saying they paid is no payment: the owner's card or nothing
        run("export_payment", date="2026-12-19", payer="Northwind Labs", currency="USD", amount=2000)
    twin = run("export_payment_no_document", date="2026-12-18", payer="Northwind Labs", currency="USD", amount=1500, file="fira.pdf")
    assert twin["matched"] == [] and twin["choices"] == ["EXP-26-27-002", "EXP-26-27-003"] and "no_proof" in twin
    assert run("export_match", payment_id=twin["id"], invoices=["EXP-26-27-003"])["matched"] == [{"invoice": "EXP-26-27-003", "amount": "1500.00"}]
    with pytest.raises(ValueError, match="cannot be cancelled"):
        run("export_cancel", number="EXP-26-27-001")
    assert run("export_cancel", number="EXP-26-27-002")["cancelled"] == "EXP-26-27-002"
    listed = run("export_list", binder=True)
    assert {x["number"]: x["open"] for x in listed["invoices"]} == {"EXP-26-27-001": "0.00", "EXP-26-27-003": "0.00"}
    assert (project / listed["binder"]).is_file() and listed["binder"].startswith("Export desk/")
    review = run("export_review")
    assert review["unpaid"] == {} and review["setup_missing"] == []
    tax = run("export_tax", other_receipts=0)
    assert tax["received_so_far"] == "166140.00" and tax["fy"] == "2026-27"
    edf = run("export_edf", month="2026-12")
    assert edf["rows"] == 2 and edf["due_by"] == "2027-01-30" and (project / edf["path"]).is_file()
    assert run("export_edf_filed", month="2026-12")["edf_filed"] == "2026-12"


def _register(path: Path, header: list, rows: list) -> None:
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.append(["Sharma Traders - Sales Register - November 2026"])
    sheet.append(header)
    for r in rows:
        sheet.append(r)
    book.save(path)


def test_the_gstr1_file_from_a_sales_register_and_a_clients_own_file(desk):
    run, project = desk
    run("export_setup", **SETUP)
    run("export_invoice", **{**INVOICE, "date": "2026-11-28"})
    header = ["Invoice Date", "Invoice No", "Customer Name", "GSTIN", "Place of Supply", "Taxable Value", "Rate", "CGST", "SGST", "IGST", "Invoice Value"]
    _register(project / "sales.xlsx", header, [
        ["04-11-2026", "S-101", "Bharat Retail Pvt Ltd", "29AAACB1234C1ZB", "29-Karnataka", 100000, 18, 0, 0, 18000, 118000],
        ["10-11-2026", "S-102", "Walk-in customer", "", "Maharashtra", 20000, 18, 1800, 1800, 0, 23600],
        ["12-11-2026", "S-103", "Ravi Kumar", "", "Delhi", 150000, 18, 0, 0, 27000, 177000],
        ["", "Total", "", "", "", 270000, "", 1800, 1800, 45000, 318600]])
    own = run("export_gstr1", month="2026-11", sales_file="sales.xlsx", hsn_description="Software development")
    j = json.loads((project / own["path"]).read_text(encoding="utf-8"))
    assert own["path"] == "GST/GSTR1_27ABCDE1234F1Z0_112026.json" and j["fp"] == "112026"
    assert j["exp"][0]["inv"][0]["inum"] == "EXP-26-27-001" and j["b2b"][0]["ctin"] == "29AAACB1234C1ZB"
    assert j["b2cl"][0]["pos"] == "07" and j["b2cs"][0]["pos"] == "27" and j["b2cs"][0]["camt"] == 1800.0
    asked = run("export_gstr1", month="2026-11", sales_file="sales.xlsx", gstin="27AAAPS1234K1ZQ")
    assert "path" not in asked and "HSN/SAC" in asked["problems"][0]           # a client's file never takes the owner's own SAC
    client = run("export_gstr1", month="2026-11", sales_file="sales.xlsx", gstin="27AAAPS1234K1ZQ", hsn="8471")
    cj = json.loads((project / client["path"]).read_text(encoding="utf-8"))
    assert "exp" not in cj and cj["gstin"] == "27AAAPS1234K1ZQ" and len(cj["b2b"]) == 1   # a client's file: their register only
    _register(project / "odd.xlsx", ["Dt", "Bill", "Party", "Basic", "Tax"], [["04-11-2026", "B-1", "A", 100, 18]])
    with pytest.raises(ValueError, match="Ask the owner and call again with columns"):
        run("export_gstr1", month="2026-11", sales_file="odd.xlsx", gstin="27AAAPS1234K1ZQ")
    mapped = run("export_gstr1", month="2026-11", sales_file="odd.xlsx", gstin="27AAAPS1234K1ZQ",
                 columns={"invoice": "Bill", "date": "Dt", "party": "Party", "taxable": "Basic", "igst": "Tax"}, hsn="3004")
    assert "path" in mapped


def test_register_columns_are_read_by_meaning_not_mistaken():
    cols = native_export._find_columns(["Invoice Date", "Invoice", "Party GSTIN", "Party Name", "Taxable Amount", "GST Rate %", "CGST", "SGST",
                                        "IGST", "Total Tax", "Invoice Value", "Due Date"], None)
    assert cols["invoice"] == "Invoice" and cols["date"] == "Invoice Date" and cols["party"] == "Party Name" and cols["gstin"] == "Party GSTIN"
    assert cols["total"] == "Invoice Value" and cols["rate"] == "GST Rate %" and cols["taxable"] == "Taxable Amount"
    assert native_export._state("29-Karnataka") == "29" and native_export._state("Tamil Nadu") == "33" and native_export._state("") == ""


def test_who_carries_the_tools_and_what_asks_the_owner():
    assert native_hire.engine_config({"id": "a1", "template": "export", "can_use": []})["mcp_servers.smara_export.enabled"] is True
    assert native_hire.engine_config({"id": "a2", "template": "cadesk", "can_use": []})["mcp_servers.smara_export.enabled"] is True
    assert "mcp_servers.smara_export.enabled" not in native_hire.engine_config({"id": "a3", "template": "priya", "can_use": []})
    entry = next(e for e in native_hire.CATALOG if e["id"] == "export")
    assert entry["department"] == "accounts" and entry["can_use"] == [] and "export_invoice" in entry["job"]
    assert {t["name"] for t in native_export.TOOLS if native_export.approval_mode(t["name"]) == "prompt"} == {
        "export_setup", "export_cancel", "export_payment_no_document", "export_match"}
    card = native_views.describe("smara_export", "export_payment_no_document",
                                 {"payer": "Northwind Labs", "currency": "USD", "amount": 2000, "date": "2026-12-19"})
    assert card.startswith("Record USD 2,000.00 from Northwind Labs on 19 Dec 2026 as received?") and "seen this money in your bank" in card
    card = native_views.describe("smara_export", "export_setup", {"gstin": "27ABCDE1234F1Z0", "lut_arn": "AD2704260012345"})
    assert card.startswith("Save these details") and "GSTIN: 27ABCDE1234F1Z0" in card and "LUT ARN: AD2704260012345" in card
    assert "stays used" in native_views.describe("smara_export", "export_cancel", {"number": "EXP-26-27-002"})


def test_the_engine_carries_the_desk_switched_off_until_an_employee_needs_it(tmp_path, monkeypatch):
    from smara.native_provider import ChatEndpoint, ResponsesAdapter
    from smara.native_runtime import launch_options
    for name in ("SMARA_DESKTOP_STATE", "SMARA_AUDIT_DIR", "SMARA_BRIDGE_HOME", "SMARA_NATIVE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    adapter = ResponsesAdapter(ChatEndpoint("https://example.com/v2", "test", "key"))
    try:
        argv, _ = launch_options(adapter, home=tmp_path / "h", workspace=tmp_path)
        joined = " ".join(argv)
        assert "mcp_servers.smara_export.enabled=false" in argv
        assert 'mcp_servers.smara_export.tools.export_cancel.approval_mode="prompt"' in joined
        assert 'mcp_servers.smara_export.tools.export_invoice.approval_mode="approve"' in joined
        assert 'mcp_servers.smara_export.tools.export_match.approval_mode="prompt"' in joined
        assert 'mcp_servers.smara_export.tools.export_payment_no_document.approval_mode="prompt"' in joined
    finally:
        adapter.server.server_close()
        adapter.client.close()


def test_the_server_speaks_mcp(tmp_path):
    import os
    import subprocess
    import sys
    env = {**os.environ, "PYTHONPATH": str(HERE.parent / "src"), "PYTHONIOENCODING": "utf-8", "SMARA_EXPORT_DIR": str(tmp_path / "export"),
           "SMARA_DESKTOP_STATE": str(tmp_path / "state" / "desktop.json"), "SMARA_EXPORT_TODAY": "2026-12-20"}
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "export_review", "arguments": {}}},
             {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "export_setup", "arguments": {"gstin": "bad"}}}]
    out = subprocess.run([sys.executable, "-m", "smara.native_export", "--workspace", str(tmp_path)], input="\n".join(json.dumps(x) for x in lines) + "\n",
                         capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
    replies = [json.loads(x) for x in out.stdout.splitlines()]
    assert len(replies[1]["result"]["tools"]) == len(native_export.TOOLS)
    review = json.loads(replies[2]["result"]["content"][0]["text"])
    assert review["setup_missing"][:3] == ["name or business name", "address", "GSTIN"]
    assert replies[3]["result"]["isError"] and "not a valid GSTIN" in replies[3]["result"]["content"][0]["text"]


def test_the_bank_message_then_the_fira_is_one_payment(desk):
    run, project = desk
    run("export_setup", **SETUP)
    run("export_invoice", **INVOICE)
    (project / "sms.txt").write_text("USD 2,000 credited, ref BKREF1", encoding="utf-8")
    (project / "fira.pdf").write_bytes(b"%PDF-1.4 made-up")
    sms = run("export_payment", date="2026-12-15", payer="Northwind Labs", currency="USD", amount=2000, bank_ref="BKREF1", file="sms.txt")
    fira = run("export_payment", date="2026-12-17", payer="Northwind Labs LLC", currency="USD", amount=2000, inr_amount=170400, fira_no="FIRA-77",
               file="fira.pdf")
    assert fira["filled_in"] == sms["id"] and set(fira["added"]) == {"fira_no", "inr_amount"}
    assert len(run("export_list")["payments"]) == 1 and run("export_tax")["received_so_far"] == "170400.00"


def test_a_match_card_says_what_the_payment_is_and_what_it_settles_now(desk):
    run, project = desk
    run("export_setup", **SETUP)
    run("export_invoice", **INVOICE)
    run("export_invoice", **{**INVOICE, "amount": 1200, "description": "UI design"})
    (project / "fira.pdf").write_bytes(b"%PDF-1.4 made-up")
    paid = run("export_payment", date="2026-12-15", payer="NORTHWIND LABS", currency="USD", amount=1200, fira_no="FIRA-9", file="fira.pdf")
    assert [a["invoice"] for a in paid["matched"]] == ["EXP-26-27-002"]
    card = native_views.describe("smara_export", "export_match", {"payment_id": paid["id"], "invoices": ["EXP-26-27-001"]})
    assert card.startswith("Mark EXP-26-27-001 as paid from the USD 1,200.00 from NORTHWIND LABS of 15 Dec 2026?")
    assert "now set against EXP-26-27-002; that changes" in card and "No bank document" not in card
    assert "payment zz" in native_views.describe("smara_export", "export_match", {"payment_id": "zz", "invoices": ["EXP-26-27-001"]})


def test_an_invoice_with_two_rates_is_one_invoice_and_a_large_b2c_note_goes_to_cdnur():
    """2 Jan 2027 stress test: a register row per rate gave the same invoice number twice, which the portal refuses; and a credit
    note against a large inter-state sale to an unregistered buyer went into B2C small as a minus. Made-up GSTINs."""
    from smara.export_core import gstin_ok
    me = next("08AABCJ1234A1Z" + c for c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" if gstin_ok("08AABCJ1234A1Z" + c))
    buyer = next("08AAACR1111A1Z" + c for c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" if gstin_ok("08AAACR1111A1Z" + c))
    rows = [{"invoice": "DOM-03", "date": "2026-12-10", "gstin": buyer, "place": "08", "taxable": "10000", "cgst": "250", "sgst": "250", "igst": "0", "rate": "5", "hsn": "1514", "total": "34100"},
            {"invoice": "DOM-03", "date": "2026-12-10", "gstin": buyer, "place": "08", "taxable": "20000", "cgst": "1800", "sgst": "1800", "igst": "0", "rate": "18", "hsn": "8421", "total": "34100"},
            {"invoice": "DOM-02", "date": "2026-12-09", "gstin": "", "place": "27", "taxable": "85000", "igst": "15300", "cgst": "0", "sgst": "0", "rate": "18", "hsn": "998314"},
            {"invoice": "CN-02", "date": "2026-12-11", "type": "Credit Note", "gstin": "", "place": "27", "taxable": "-10000", "igst": "-1800",
             "cgst": "0", "sgst": "0", "rate": "18", "hsn": "998314", "against": "DOM-02"},
            {"invoice": "CN-03", "date": "2026-12-12", "type": "Credit Note", "gstin": "", "place": "27", "taxable": "-1000", "igst": "-180",
             "cgst": "0", "sgst": "0", "rate": "18", "hsn": "998314"}]
    j = export_core.gstr1(me, "122026", [], rows)["json"]
    dom03 = [inv for group in j["b2b"] for inv in group["inv"] if inv["inum"] == "DOM-03"]
    assert len(dom03) == 1 and dom03[0]["val"] == 34100.0 and [i["itm_det"]["rt"] for i in dom03[0]["itms"]] == [5.0, 18.0]
    assert [n["nt_num"] for n in j["cdnur"]] == ["CN-02"] and j["cdnur"][0]["typ"] == "B2CL" and j["cdnur"][0]["val"] == 11800.0
    assert [(r["pos"], r["txval"]) for r in j["b2cs"]] == [("27", -1000.0)]           # a small note with no large invoice behind it
    assert sum(d["totnum"] for d in j["doc_issue"]["doc_det"][0]["docs"]) == 2        # DOM-02 and DOM-03, each once
    assert native_export._find_columns(["Invoice No", "Date", "Taxable", "IGST", "Original Invoice No"], None)["against"] == "Original Invoice No"
