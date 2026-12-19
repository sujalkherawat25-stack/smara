"""The shared table reader: files are read by meaning, not exact spelling, non-data rows are left out with a reason, and a file that
cannot be read with confidence turns into a question for the owner instead of a wrong figure. All names and numbers are made up."""
import asyncio
import csv
import io
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from openpyxl import Workbook

from src.agent import bank, gst, register_audit, tables, tds_check
from src.agent.policy import SessionCtx
from src.ingest import sheet_mapper


def xlsx(rows, merges=()) -> bytes:
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    for m in merges:
        wb.active.merge_cells(m)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def csv_bytes(rows) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode()


# ---- words and values -----------------------------------------------------------------------------------------------------------
def test_headers_are_read_as_words_with_abbreviations_expanded():
    assert tables.words("C.GST Amt (Rs.)") == ("cgst", "amount")
    assert tables.words("Vch / Chq No.") == ("voucher", "cheque", "number")
    assert tables.words("O/S Amt (₹)") == ("outstanding", "amount")
    assert tables.words("Party's Name") == ("party", "name")
    assert tables.words("Bill#") == ("bill", "number")
    assert tables.words("Dt.") == ("date",)
    assert tables.words("बिल नं") == ("bill", "number")
    assert tables.words("GST Rate %") == ("gst", "rate", "percent")


def test_amounts_in_every_way_offices_write_them():
    m = tables.money
    assert m("1,23,456.50") == 12345650 and m("Rs. 1,234") == 123400 and m("₹1,234.5") == 123450 and m(" 5,00,000.00 Dr") == 50000000
    assert m("(1,234.00)") == -123400 and m("1,234.00-") == -123400 and m("-75") == -7500
    assert m("-") == 0 and m("nil") == 0 and m(1500) == 150000 and m(0.1 + 0.2) == 30
    assert m("abc") is None and m("") is None and m(None) is None and m("12%") is None
    assert tables.drcr("1,234.00 Cr") == "cr" and tables.drcr("Dr") == "dr" and tables.drcr("D") == "dr" and tables.drcr("Sharma") == ""


def test_dates_day_first_in_many_styles_and_month_first_only_when_the_column_shows_it():
    d = date(2026, 10, 7)
    for s in ("07-10-2026", "7/10/26", "07.10.2026", "7-Oct-2026", "07 Oct 26", "2026-10-07", "Oct 7, 2026", "07/10/2026 00:00:00", datetime(2026, 10, 7)):
        assert tables.when(s) == d, s
    assert tables.when(46302, serials=True) == date(2026, 10, 7) and tables.when(46302) is None
    assert tables.when("31/31/2026") is None and tables.when("KH/26-27/001") is None
    assert tables._date_order(["10/07/2026", "10/25/2026"]) == "mdy" and tables._date_order(["25/10/2026", "07/10/2026"]) == "dmy"
    assert tables.when("10/25/2026", "mdy") == date(2026, 10, 25)


# ---- a purchase register and a GSTR-2B in many dialects ---------------------------------------------------------------------------
GSTINS = ["07AAAPK1111A1Z1", "07AAAPD2222B1Z2", "27AAAPR3333C1Z3", "07AAAPS4444D1Z4", "09AAAPM5555E1Z5", "07AAAPN6666F1Z6"]
NAMES = ["Kumar Steel", "Delhi Pipes", "Rao Bearings", "Shah Fasteners", "Mehta Paints", "Nanda Tools"]


def invoices(n=18):
    out = []
    for i in range(n):
        g = i % len(GSTINS)
        taxable = 1000 * (i + 3) + 0.5
        inter = GSTINS[g][:2] != "07"
        tax = round(taxable * 0.18, 2)
        out.append({"gstin": GSTINS[g], "name": NAMES[g], "invoice": f"{NAMES[g][:3].upper()}/{i + 1:03d}", "date": datetime(2026, 10, 1 + i),
                    "taxable": taxable, "cgst": 0 if inter else round(tax / 2, 2), "sgst": 0 if inter else round(tax / 2, 2), "igst": tax if inter else 0,
                    "total": round(taxable + tax, 2)})
    return out


def register(header, fields, rows, *, title=True, page_every=0, subtotal_every=0, text_amounts=False):
    out = [["SHREE GANESH TRADERS"], ["Purchase Register Oct-26"], []] if title else []
    out.append(header)
    run = 0
    for i, r in enumerate(rows, 1):
        vals = [r[f] for f in fields]
        if text_amounts:
            vals = [f"{v:,.2f}" if isinstance(v, float) else v for v in vals]
        out.append(vals)
        run += r["total"]
        if page_every and i % page_every == 0:
            out += [[f"Page {i // page_every}"], [], list(header)]
        if subtotal_every and i % subtotal_every == 0:
            out.append([None, "Sub Total c/f"] + [None] * (len(fields) - 3) + [round(run, 2)])
    out.append([None, "Grand Total"] + [None] * (len(fields) - 3) + [round(run, 2)])
    return out


BOOK_FIELDS = ["date", "name", "gstin", "invoice", "taxable", "cgst", "sgst", "igst", "total"]
TWO_B = [["GSTR-2B"], [], ["GSTIN of supplier", "Trade/Legal name", "Invoice number", "Invoice Date", "Taxable Value (₹)", "Central Tax(₹)",
                           "State/UT Tax(₹)", "Integrated Tax(₹)", "Invoice Value(₹)"]] + [
    [r["gstin"], r["name"].upper() + " PVT LTD", r["invoice"].replace("/", "-"), r["date"], r["taxable"], r["cgst"], r["sgst"], r["igst"], r["total"]]
    for r in invoices()[:-2]]


def reconcile(books_bytes, name="books.xlsx"):
    b = gst.parse_file(name, books_bytes)
    assert "question" not in b, b.get("question")
    return gst.reconcile(b["rows"], gst.parse_file("GSTR2B.xlsx", xlsx(TWO_B))["rows"])


def test_one_register_in_five_software_dialects_and_messy_layouts_gives_one_answer():
    want = None
    dialects = {
        "busy": ["Vch Date", "Party Name", "GSTIN", "Bill No.", "Taxable Amt.", "CGST Amt.", "SGST Amt.", "IGST Amt.", "Bill Amt."],
        "tally": ["Date", "Particulars", "GSTIN/UIN", "Supplier Invoice No.", "Taxable Value", "Input CGST", "Input SGST", "Input IGST", "Gross Total"],
        "marg": ["Entry Dt", "Supplier", "GST No.", "Inv. No.", "Taxable", "C.GST", "S.GST", "I.GST", "Net Amt"],
        "zoho": ["Date", "Vendor Name", "GST Identification Number (GSTIN)", "Bill#", "Sub Total", "CGST", "SGST", "IGST", "Total"],
        "hand": ["dt", "party", "gst no", "inv no", "basic amt", "cgst amt", "sgst amt", "igst amt", "total amt"],
    }
    for name, header in dialects.items():
        for layout in ({}, {"page_every": 5}, {"subtotal_every": 4}, {"text_amounts": True}):
            r = reconcile(xlsx(register(header, BOOK_FIELDS, invoices(), **layout)))
            got = (r["counts"]["books_invoices"], r["counts"]["matched"], r["itc_at_risk_rupees"], len(r["double_booked_in_books"]))
            want = want or got
            assert got == want == (18, 16, got[2], 0), (name, layout, got)
            assert not r["doubt"]


def test_the_repeated_header_and_page_lines_are_left_out_and_counted():
    t = tables.read("b.xlsx", xlsx(register(["Date", "Party", "GSTIN", "Bill No", "Taxable", "CGST", "SGST", "IGST", "Total"], BOOK_FIELDS,
                                            invoices(), page_every=5)), gst.SCHEMA)
    assert len(t.rows) == 18 and t.skipped["repeated header"] == 3 and t.skipped["page line"] == 3
    assert "repeated header" in t.describe()


def test_the_portal_two_row_header_is_read_as_one():
    rows = [["Goods and Services Tax - GSTR-2B"], [],
            ["GSTIN of supplier", "Trade/Legal name", "Invoice details", None, None, "Taxable Value (₹)", "Tax Amount", None, None, "ITC Availability"],
            [None, None, "Invoice number", "Invoice Date", "Invoice Value(₹)", None, "Integrated Tax(₹)", "Central Tax(₹)", "State/UT Tax(₹)", None]]
    rows += [[r["gstin"], r["name"], r["invoice"], r["date"], r["total"], r["taxable"], r["igst"], r["cgst"], r["sgst"], "Yes"] for r in invoices()]
    p = gst.parse_file("GSTR2B.xlsx", xlsx(rows, ["C3:E3", "G3:I3", "A3:A4", "B3:B4", "F3:F4", "J3:J4"]))
    assert len(p["rows"]) == 18 and p["rows"][0]["invoice"] == "KUM/001"
    assert p["rows"][2]["tax"] == round(invoices()[2]["taxable"] * 18) and p["rows"][0]["taxable"] == 300050


def test_a_rate_column_next_to_the_tax_is_never_read_as_the_tax():
    header = ["Date", "Party", "GSTIN", "Bill No", "Taxable", "CGST Rate", "CGST Amount", "SGST Rate", "SGST Amount", "IGST %", "IGST Amount", "Total"]
    rows = [[r["date"], r["name"], r["gstin"], r["invoice"], r["taxable"], 9, r["cgst"], 9, r["sgst"], 18, r["igst"], r["total"]] for r in invoices()]
    p = gst.parse_file("b.xlsx", xlsx([header] + rows))
    assert [round(x["tax"] / 100, 2) for x in p["rows"][:3]] == [round(r["cgst"] + r["sgst"] + r["igst"], 2) for r in invoices()[:3]]


def test_one_tax_column_or_none_at_all():
    header = ["Date", "Party", "GSTIN", "Bill No", "Taxable", "GST Amount", "Total"]
    rows = [[r["date"], r["name"], r["gstin"], r["invoice"], r["taxable"], round(r["cgst"] + r["sgst"] + r["igst"], 2), r["total"]] for r in invoices()]
    assert reconcile(xlsx([header] + rows))["counts"]["matched"] == 16
    derived = gst.parse_file("b.xlsx", xlsx([["Date", "Party", "GSTIN", "Bill No", "Taxable", "Total"]] + [x[:5] + x[6:] for x in rows]))
    assert derived["rows"][0]["tax"] == round(rows[0][6] * 100) - round(rows[0][4] * 100) and any("invoice value minus taxable" in n for n in derived["notes"])
    none = gst.parse_file("b.xlsx", xlsx([["Date", "Party", "GSTIN", "Bill No", "Taxable"]] + [x[:5] for x in rows]))
    assert "could not find the tax" in none["question"]


# ---- when the reader is not sure, the tool asks -----------------------------------------------------------------------------------
def test_figures_that_do_not_add_up_make_a_question_not_a_report():
    header = ["Date", "Party", "GSTIN", "Bill No", "Taxable", "CGST", "SGST", "IGST", "Total"]
    rows = [[r["date"], r["name"], r["gstin"], r["invoice"], r["taxable"], 9, 9, 0, r["total"]] for r in invoices()]      # rates typed under the tax headers
    p = gst.parse_file("b.xlsx", xlsx([header] + rows))
    assert "does not add up" in p["question"] and any(c.startswith("I: Total (e.g.") for c in p["columns_in_file"])


def test_tax_zero_on_every_row_is_asked_about():
    header = ["Date", "Party", "GSTIN", "Bill No", "Taxable", "CGST", "SGST", "IGST"]
    rows = [[r["date"], r["name"], r["gstin"], r["invoice"], r["taxable"], 0, 0, 0] for r in invoices()]
    assert "zero on almost every row" in gst.parse_file("b.xlsx", xlsx([header] + rows))["question"]


def test_files_with_no_invoice_in_common_are_asked_about_and_go_ahead_only_when_the_owner_says_so(monkeypatch):
    from src.agent import actions, ca_reports
    other = [x[:2] + [f"X{x[2]}"] + x[3:] if i >= 3 else x for i, x in enumerate(TWO_B)]
    files = {"a": ("books.xlsx", xlsx(register(["Date", "Party", "GSTIN", "Bill No", "Taxable", "CGST", "SGST", "IGST", "Total"], BOOK_FIELDS, invoices()))),
             "b": ("GSTR2B_nov.xlsx", xlsx(other))}

    async def fetch(app, ref, ctx=None):
        return files[ref][1], "", files[ref][0]

    async def deliver(app, ctx, **kw):
        return {"files": [], "sent": [], "not_sent": [], "_new_files": [], "file_refs": {}}
    monkeypatch.setattr(actions, "_fetch", fetch)
    monkeypatch.setattr(ca_reports, "deliver", deliver)
    ctx = SessionCtx("s", "t", "TRUSTED", files=("a", "b"))
    r = asyncio.run(gst.gst_reconcile(SimpleNamespace(), ctx, {"books_file_ref": "a", "gstr2b_file_ref": "b"}))
    assert "Not one invoice number" in r["question"] and "summary_lines" not in r and "owner_confirmed" in r["next"]
    r = asyncio.run(gst.gst_reconcile(SimpleNamespace(), ctx, {"books_file_ref": "a", "gstr2b_file_ref": "b", "owner_confirmed": True}))
    assert r["counts"]["matched"] == 0 and r["summary_lines"]


def test_the_owner_names_a_column_and_the_tool_uses_it():
    header = ["Date", "Party", "GSTIN", "Ref", "Taxable", "CGST", "SGST", "IGST", "Total"]       # 'Ref' alone is a weak name for the bill number
    rows = [[r["date"], r["name"], r["gstin"], r["invoice"], r["taxable"], r["cgst"], r["sgst"], r["igst"], r["total"]] for r in invoices()]
    data = xlsx([["Date", "Party", "GSTIN", "Particulars 2", "Taxable", "CGST", "SGST", "IGST", "Total"]] + rows)
    asked = gst.parse_file("b.xlsx", data)
    assert "invoice number" in asked["question"] and any(c.startswith("D: Particulars 2 (e.g.") for c in asked["columns_in_file"])
    for spec in ("Particulars 2", "D", "4"):
        assert len(gst.parse_file("b.xlsx", data, {"invoice": spec})["rows"]) == 18
    assert len(gst.parse_file("b.xlsx", xlsx([header] + rows))["rows"]) == 18


def test_tds_without_a_pan_column_asks_and_goes_on_when_every_vendor_has_one():
    rows = [["Vch", "Date", "Deductee Name", "Section Code", "Amount Paid/Credited", "TDS"]] + [
        [f"PV/{i}", "05-10-2026", f"Vendor {i}", "194J", 50000, 5000] for i in range(12)]
    p = tds_check.parse_file("t.xlsx", xlsx(rows))
    assert "PAN" in p["question"]
    ok = tds_check.parse_file("t.xlsx", xlsx(rows), pan_ok=True)
    res = tds_check.check(ok["rows"], {"194J": 10}, {}, 20)
    assert len(ok["rows"]) == 12 and not res["short"] and not res["doubt"]
    assert tds_check.check(ok["rows"], {"194J": 20}, {}, 20)["doubt"]                 # every payment short: probably a wrong rate or column


# ---- bank files ----------------------------------------------------------------------------------------------------------------
def statement(n=20, start=100000.0):
    rows, bal = [], start
    for i in range(n):
        amt = 1000.0 + 37 * i
        dep = i % 3 == 0
        bal = round(bal + (amt if dep else -amt), 2)
        rows.append({"date": datetime(2026, 10, 1) + timedelta(days=i), "desc": f"Party {i}", "ref": str(400100 + i), "in": amt if dep else None,
                     "out": None if dep else amt, "balance": bal})
    return rows


def book_for(stmt):
    return xlsx([["Bank book"], ["Opening balance as on 01-10-2026: 1,00,000.00 Dr"], ["Date", "Particulars", "Chq No", "Receipt", "Payment"]] +
                [[r["date"], r["desc"], r["ref"], r["in"], r["out"]] for r in stmt])


def run_bank(stmt_bytes, stmt=None):
    stmt = stmt or statement()
    b = bank.parse_file("book.xlsx", book_for(stmt), "books")
    s = bank.parse_file("stmt.xlsx", stmt_bytes, "bank")
    assert "question" not in s, s.get("question")
    return bank.reconcile(b, s), s


def test_one_amount_column_with_a_dr_cr_column():
    rows = [["Date", "Description", "Chq / Ref No.", "Amount", "Dr / Cr", "Balance"]] + [
        [r["date"], r["desc"], r["ref"], r["in"] or r["out"], "Cr" if r["in"] else "Dr", r["balance"]] for r in statement()]
    res, _ = run_bank(xlsx(rows))
    assert res["reconciles"] and res["counts"]["matched"] == 20


def test_a_statement_newest_first_takes_its_closing_balance_from_the_top():
    rows = [["Txn Date", "Narration", "Ref No./Cheque No.", "Debit", "Credit", "Balance"]] + [
        [r["date"].strftime("%d/%m/%y"), r["desc"], r["ref"], r["out"], r["in"], r["balance"]] for r in reversed(statement())]
    res, s = run_bank(xlsx(rows))
    assert s["closing"] == round(statement()[-1]["balance"] * 100) and res["reconciles"]


def test_columns_labelled_the_wrong_way_round_are_corrected_by_the_balance_and_said():
    rows = [["Date", "Narration", "Cheque No", "Deposit", "Withdrawal", "Balance"]] + [
        [r["date"], r["desc"], r["ref"], r["out"], r["in"], r["balance"]] for r in statement()]
    res, s = run_bank(xlsx(rows))
    assert res["reconciles"] and any("other way round" in n for n in s["notes"])


def test_a_statement_with_rows_missing_is_asked_about():
    stmt = statement()
    rows = [["Date", "Narration", "Cheque No", "Withdrawal", "Deposit", "Balance"]] + [
        [r["date"], r["desc"], r["ref"], r["out"], r["in"], r["balance"]] for i, r in enumerate(stmt) if i % 2]
    p = bank.parse_file("stmt.xlsx", xlsx(rows), "bank")
    assert "running balance does not follow" in p["question"]


def test_unreadable_dates_in_a_bank_file_are_asked_about_not_dropped():
    stmt = statement()
    rows = [["Date", "Narration", "Cheque No", "Withdrawal", "Deposit", "Balance"]] + [
        ["31/31/2026" if i in (3, 7, 9) else r["date"], r["desc"], r["ref"], r["out"], r["in"], r["balance"]] for i, r in enumerate(stmt)]
    p = bank.parse_file("stmt.xlsx", xlsx(rows), "bank")
    assert "could not be read as a date" in p["question"] and "31/31/2026" in p["question"]


# ---- register audit and the receivables importer -------------------------------------------------------------------------------
def test_a_duplicate_sale_typed_in_other_capitals_and_spaces_is_still_a_duplicate():
    head = ["Invoice No", "Date", "Customer", "GSTIN", "Type", "Place of Supply", "Taxable", "CGST", "SGST", "IGST", "Invoice Value", "Rate"]
    rows = [[f"S-{i}", "05-10-2026", f"Buyer {i}", "", "B2C", "Delhi", 1000, 90, 90, 0, 1180, 18] for i in range(10)]
    rows.append(["S-3", "05/10/2026", "  BUYER  3 ", "", "B2C", "delhi", 1000, 90, 90, 0, "1,180.00", 18])
    p = register_audit.parse_file("s.xlsx", xlsx([head] + rows))
    a = register_audit.audit(p["rows"], p["cols"], "Delhi")
    assert a["counts"]["entered_twice"] == 1 and sum(a["counts"].values()) == 1


def test_the_importer_reads_other_names_dates_and_two_row_headers():
    for header in (["Party Name", "Bill No.", "Bill Date", "Due Date", "Balance Amt."], ["Customer", "Invoice No", "Invoice Date", "Due Date", "O/S Amt (Rs)"],
                   ["customer", "bill", "dt", "due dt", "baki"]):
        rows, skipped = sheet_mapper.map_sheet("d.csv", csv_bytes([header, ["Anand Stores", "B-1", "07 Oct 26", "6 Nov 26", "8,400.00"],
                                                                     ["Page 2"], header, ["Bose Traders", "B-2", "08-10-2026", "07-11-2026", "1,200"]]))
        assert [(r.party, r.amount_paise, r.due_date) for r in rows] == [("Anand Stores", 840000, date(2026, 11, 6)), ("Bose Traders", 120000, date(2026, 11, 7))]
        assert skipped == []
    two = xlsx([["Party", "Bill", None, "Pending Amount"], [None, "No.", "Due on", None], ["Anand Stores", "B-1", "06-11-2026", 8400]], ["B1:C1", "A1:A2", "D1:D2"])
    rows, _ = sheet_mapper.map_sheet("d.xlsx", two)
    assert [(r.party, r.invoice_ref, r.amount_paise) for r in rows] == [("Anand Stores", "B-1", 840000)]


def test_a_column_with_no_name_is_listed_with_its_values_so_the_owner_can_point_at_it():
    header = ["Date", "", "Party", "GSTIN", "Taxable", "CGST", "SGST", "IGST", "Total"]
    rows = [[r["date"], r["invoice"], r["name"], r["gstin"], r["taxable"], r["cgst"], r["sgst"], r["igst"], r["total"]] for r in invoices()]
    asked = gst.parse_file("b.xlsx", xlsx([header] + rows))
    first = invoices()[0]["invoice"]
    assert "invoice number" in asked["question"]
    assert any(c.startswith(f"B: (no name) (e.g. {first}") for c in asked["columns_in_file"])
    assert len(gst.parse_file("b.xlsx", xlsx([header] + rows), {"invoice": "B"})["rows"]) == 18


def test_a_field_named_in_other_words_is_understood_and_a_wrong_one_is_a_question():
    header = ["Date", "", "Party", "GSTIN", "Taxable", "CGST", "SGST", "IGST", "Total"]
    data = xlsx([header] + [[r["date"], r["invoice"], r["name"], r["gstin"], r["taxable"], r["cgst"], r["sgst"], r["igst"], r["total"]]
                            for r in invoices()])
    for key in ("invoice", "invoice_number", "Invoice No", "bill number"):
        assert len(gst.parse_file("b.xlsx", data, {key: "B"})["rows"]) == 18, key
    wrong = gst.parse_file("b.xlsx", data, {"colour": "B"})
    assert "'colour' is not something I read" in wrong["question"] and "invoice" in wrong["question"]
    missing = gst.parse_file("b.xlsx", data, {"invoice": "Bill Number"})
    assert "no column 'Bill Number'" in missing["question"]
