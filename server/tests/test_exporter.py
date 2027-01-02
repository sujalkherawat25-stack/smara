"""The export desk's rules and arithmetic (src/agent/exporter.py), with made-up people and clients only."""
import json
from datetime import date
from decimal import Decimal

import pytest

from src.agent import exporter as X

PROFILE = {"legal_name": "Asha Rao", "address": "12 Lake Road, Pune 411001", "gstin": "27ABCDE1234F1Z0", "sac": "998314",
           "luts": [{"fy": "2026-27", "arn": "AD2703260012345", "from": "2026-04-01"}], "purpose_code": "P0802"}


def inv(number, day, client="Northwind Labs LLC", amount="2000", cur="USD", rate="85.50", **kw):
    rec = X.invoice_record(PROFILE, {"client": client, "country": "United States", "currency": cur, "amount": amount, "rate": rate,
                                     "description": "Web app development", **kw}, number, date.fromisoformat(day))
    return {**rec, "status": "open"}


def test_money_dates_and_numbers():
    assert X.rs(1234567.5) == "12,34,567.50" and X.rs(999) == "999.00" and X.rs(-100000) == "-1,00,000.00"
    assert X.add_months(date(2026, 5, 31), 9) == date(2027, 2, 28) and X.add_months(date(2026, 12, 15), 12) == date(2027, 12, 15)
    assert X.fy_of(date(2026, 3, 31)) == "2025-26" and X.fy_of(date(2026, 4, 1)) == "2026-27"
    assert X.next_number("EXP", "2026-27", []) == "EXP-26-27-001"
    assert X.next_number("EXP", "2026-27", ["EXP-26-27-001", "EXP-26-27-009", "EXP-25-26-044"]) == "EXP-26-27-010"
    assert len(X.next_number("INVOICE#1", "2026-27", [])) <= 16 and X.INVOICE_NO.match(X.next_number("INVOICE#1", "2026-27", []))
    assert X.parse_day("05-11-2026") == date(2026, 11, 5) and X.parse_day("2026-11-05") == date(2026, 11, 5) and X.parse_day("31-02-2026") is None


def test_an_export_invoice_is_valued_in_rupees_under_the_lut_with_both_deadlines():
    rec = inv("EXP-26-27-001", "2026-11-10")
    assert rec["inr_value"] == "171000.00" and rec["under_lut"] and rec["lut_arn"] == "AD2703260012345"
    assert rec["realise_by"] == "2027-08-10" and rec["lut_pay_by"] == "2027-11-10"
    words = json.dumps(X.invoice_blocks(PROFILE, rec))
    assert X.LUT_WORDS in words and "AD2703260012345" in words and "96 - Other Countries" in words and "27ABCDE1234F1Z0" in words
    assert "Nil (export under LUT)" in words and "USD 2,000.00" in words
    assert X.invoice_record(PROFILE, {"client": "A", "country": "UK", "currency": "INR", "amount": "50000", "description": "x"},
                            "EXP-26-27-002", date(2026, 11, 10))["realise_by"] == "2027-11-10"      # billed in rupees: 12 months
    later = X.invoice_record(PROFILE, {"client": "A", "country": "UK", "currency": "GBP", "amount": "10", "rate": "110", "description": "x"},
                             "EXP-27-28-001", date(2027, 4, 2))
    assert not later["under_lut"] and "Rs 1" in json.dumps(X.invoice_blocks(PROFILE, later))    # no LUT for that year: IGST shown


def test_what_is_missing_is_asked_for_not_guessed():
    asks = X.invoice_problems({}, {"currency": "usd", "amount": 0})
    joined = " ".join(asks)
    for word in ("your GSTIN", "client's name", "country", "amount", "exchange rate", "what the work was"):
        assert word in joined
    assert X.invoice_problems(PROFILE, {"client": "A", "country": "UK", "currency": "INR", "amount": 5, "description": "x"}) == []
    assert "valid GSTIN" in " ".join(X.invoice_problems({**PROFILE, "gstin": "27ABC"}, {}))


def test_payments_match_the_right_invoices_and_ambiguity_is_never_guessed():
    a, b, c = inv("EXP-26-27-001", "2026-09-01"), inv("EXP-26-27-002", "2026-10-01", amount="1500"), inv("EXP-26-27-003", "2026-10-05", client="Contoso GmbH", amount="900", cur="EUR", rate="92")
    invoices = [a, b, c]
    # less the platform's fee: settles one invoice, the shortfall is charges
    m = X.match({"currency": "USD", "amount": "1940", "payer": "NORTHWIND LABS"}, invoices, [])
    assert m["allocations"] == [{"invoice": "EXP-26-27-001", "amount": "1940.00", "charges": "60.00"}] and m["charges"] == "60.00"
    assert X.open_amount(a, [{"allocations": m["allocations"]}]) == Decimal("0.00")          # realised in full: the shortfall is charges
    # both invoices of the client together
    m = X.match({"currency": "USD", "amount": "3490", "payer": "Northwind Labs LLC"}, invoices, [])
    assert m["allocations"] == [{"invoice": "EXP-26-27-001", "amount": "2000.00"}, {"invoice": "EXP-26-27-002", "amount": "1490.00", "charges": "10.00"}]
    assert m["how"] == "2 invoices together"
    # the person says which invoices: short by more than charges is a part payment, within them it settles
    assert X.manual_allocations({"currency": "USD", "amount": "1450"}, [b], [])[0] == [{"invoice": "EXP-26-27-002", "amount": "1450.00", "charges": "50.00"}]
    assert X.manual_allocations({"currency": "USD", "amount": "1000"}, [b], [])[0] == [{"invoice": "EXP-26-27-002", "amount": "1000.00"}]
    # a different currency is never matched to a USD invoice
    assert X.match({"currency": "EUR", "amount": "1940", "payer": "Northwind Labs"}, invoices, [])["allocations"] == []
    # a payment that fits two invoices equally is a question
    twins = [inv("EXP-26-27-004", "2026-11-01", amount="500"), inv("EXP-26-27-005", "2026-11-02", amount="500")]
    m = X.match({"currency": "USD", "amount": "500", "payer": "Northwind"}, twins, [])
    assert m["allocations"] == [] and m["choices"] == ["EXP-26-27-004", "EXP-26-27-005"]
    # a paid invoice is not open any more; a smaller payment on the client's only open invoice is a part payment
    paid = [{"currency": "USD", "amount": "1940", "allocations": [{"invoice": "EXP-26-27-001", "amount": "2000"}]}]
    assert X.open_amount(a, paid) == Decimal("0.00")
    m = X.match({"currency": "USD", "amount": "700", "payer": "Northwind"}, [a, b], paid)
    assert m["allocations"] == [{"invoice": "EXP-26-27-002", "amount": "700.00"}] and m["how"] == "part payment"
    assert X.same_payer("CONTOSO GMBH", "Contoso GmbH") and not X.same_payer("Fabrikam Inc", "Contoso GmbH")


def test_the_review_puts_deadlines_unmatched_money_the_lut_and_the_edf_first():
    old = inv("EXP-26-27-001", "2026-03-02")      # last year: under no LUT for 2025-26 in this profile
    near = inv("EXP-26-27-002", "2026-04-05")
    fresh = inv("EXP-26-27-003", "2026-11-20")
    receipts = [{"currency": "USD", "amount": "800", "payer": "Someone Else", "date": "2026-12-01", "allocations": []},
                {"currency": "USD", "amount": "1950", "payer": "Northwind", "date": "2026-12-02", "inr_amount": "166000",
                 "allocations": [{"invoice": "EXP-26-27-003", "amount": "1950"}]}]
    items = X.review(PROFILE, [old, near, fresh], receipts, date(2026, 12, 29))
    text = " | ".join(f"{i['level']}: {i['what']}" for i in items)
    assert "act_now: EXP-26-27-001" in text and "past the RBI (FEMA) deadline of 02 Dec 2026" in text
    assert "EXP-26-27-002" in text and "days to the RBI (FEMA) deadline (05 Jan 2027)" in text
    assert "EXP-26-27-003" not in text.split("has no invoice")[0].split("EDF")[0]          # paid
    assert "has no invoice" in text and "No FIRA" in text and "EDF for Nov 2026 invoices was due 30 Dec" not in text
    assert "EDF for Nov 2026 invoices due by 30 Dec 2026" in text
    assert [i["level"] for i in items] == sorted((i["level"] for i in items), key=["act_now", "soon", "info"].index)
    no_lut = X.review({**PROFILE, "luts": []}, [fresh], [], date(2026, 12, 29))
    assert no_lut[0]["what"] == "No LUT recorded for FY 2026-27"
    march = X.review(PROFILE, [], [], date(2027, 3, 3))
    assert any("LUT for FY 2027-28" in i["what"] for i in march)
    assert not any("EDF" in i["what"] for i in X.review({**PROFILE, "edf_filed": ["2026-11"]}, [fresh], [], date(2026, 12, 29)))


def test_income_tax_slabs_rebate_marginal_relief_and_the_set_aside():
    assert X.slab_tax(Decimal(1_200_000)) == 0
    assert X.slab_tax(Decimal(1_210_000)) == Decimal(10_000)          # marginal relief: no more than the income above Rs 12 lakh
    assert X.slab_tax(Decimal(2_000_000)) == Decimal(200_000)
    assert X.slab_tax(Decimal(3_000_000)) == Decimal(300_000 + 180_000)
    receipts = [{"date": "2026-0%d-10" % m, "inr_amount": "400000"} for m in range(4, 10)]       # Rs 24 lakh in Apr-Sep
    t = X.tax_estimate(PROFILE, receipts, date(2026, 9, 30))
    # Rs 48 lakh a year at this pace, Rs 24 lakh presumptive income: tax 3,00,000 + 4% cess
    assert t["year_at_this_pace"] == "4800000.00" and t["presumptive_income"] == "2400000.00" and t["tax_for_the_year"] == "312000.00"
    assert t["set_aside_so_far"] == "156000.00" and t["safe_to_spend"] == "2244000.00"
    assert t["next_instalment"] == {"by": "2027-03-15", "amount": "312000.00", "rule": "presumptive: the whole year's advance tax in one instalment by 15 March"}
    assert "warning" not in t
    big = X.tax_estimate(PROFILE, [{"date": "2026-04-10", "inr_amount": "8000000"}], date(2027, 3, 20))
    assert "pass Rs 75 lakh" in big["warning"]
    small = X.tax_estimate(PROFILE, [{"date": "2026-04-10", "inr_amount": "900000"}], date(2027, 3, 31))
    assert small["tax_for_the_year"] == "0.00" and "next_instalment" not in small


def test_the_gstr1_file_has_exports_domestic_sales_notes_hsn_and_documents():
    exports = [inv("EXP-26-27-007", "2026-11-03"), inv("EXP-26-27-008", "2026-11-28", client="Contoso GmbH", amount="1000", cur="EUR", rate="92"),
               inv("EXP-26-27-006", "2026-10-30")]                                   # October: not in November's file
    sales = [{"invoice": "S-101", "date": "2026-11-04", "gstin": "29AAACB1234C1ZB", "place": "29", "taxable": 100000, "igst": 18000, "rate": 18, "hsn": "998314"},
             {"invoice": "S-102", "date": "2026-11-06", "gstin": "", "place": "27", "taxable": 20000, "cgst": 1800, "sgst": 1800, "hsn": "998314"},
             {"invoice": "S-103", "date": "2026-11-07", "gstin": "", "place": "07", "taxable": 150000, "igst": 27000, "hsn": "998314"},
             {"invoice": "CN-01", "date": "2026-11-20", "gstin": "29AAACB1234C1ZB", "place": "29", "taxable": -10000, "igst": -1800, "hsn": "998314"}]
    r = X.gstr1("27ABCDE1234F1Z0", "112026", exports, sales, hsn="998314", desc="Software development services and support")
    j = r["json"]
    assert r["problems"] == [] and j["gstin"] == "27ABCDE1234F1Z0" and j["fp"] == "112026"
    assert j["exp"] == [{"exp_typ": "WOPAY", "inv": [
        {"inum": "EXP-26-27-007", "idt": "03-11-2026", "val": 171000.0, "itms": [{"txval": 171000.0, "rt": 18.0, "iamt": 0, "csamt": 0}]},
        {"inum": "EXP-26-27-008", "idt": "28-11-2026", "val": 92000.0, "itms": [{"txval": 92000.0, "rt": 18.0, "iamt": 0, "csamt": 0}]}]}]
    assert j["b2b"] == [{"ctin": "29AAACB1234C1ZB", "inv": [{"inum": "S-101", "idt": "04-11-2026", "val": 118000.0, "pos": "29", "rchrg": "N",
                                                              "inv_typ": "R", "itms": [{"num": 1, "itm_det": {"txval": 100000.0, "rt": 18.0, "iamt": 18000.0, "camt": 0.0, "samt": 0.0, "csamt": 0}}]}]}]
    assert j["b2cl"][0]["pos"] == "07" and j["b2cl"][0]["inv"][0]["val"] == 177000.0
    assert j["b2cs"] == [{"sply_ty": "INTRA", "pos": "27", "typ": "OE", "rt": 18.0, "txval": 20000.0, "iamt": 0.0, "camt": 1800.0, "samt": 1800.0, "csamt": 0}]
    assert j["cdnr"][0]["nt"][0]["ntty"] == "C" and j["cdnr"][0]["nt"][0]["val"] == 11800.0
    b2b_hsn, b2c_hsn = j["hsn"]["hsn_b2b"], j["hsn"]["hsn_b2c"]
    assert b2b_hsn == [{"hsn_sc": "998314", "desc": "Software development services", "uqc": "OTH", "qty": 0, "rt": 18.0, "txval": 90000.0,
                        "iamt": 16200.0, "camt": 0.0, "samt": 0.0, "csamt": 0.0, "num": 1}]
    assert b2c_hsn[0]["txval"] == 171000.0 + 92000.0 + 20000.0 + 150000.0 and b2c_hsn[0]["iamt"] == 27000.0
    assert j["doc_issue"]["doc_det"][0] == {"doc_num": 1, "docs": [{"num": 1, "from": "EXP-26-27-007", "to": "EXP-26-27-008", "totnum": 2, "cancel": 0, "net_issue": 2},
                                                                   {"num": 2, "from": "S-101", "to": "S-103", "totnum": 3, "cancel": 0, "net_issue": 3}]}
    gone = X.gstr1("27ABCDE1234F1Z0", "112026", exports + [{**inv("EXP-26-27-009", "2026-11-29"), "status": "cancelled"}])["json"]
    assert len(gone["exp"][0]["inv"]) == 2 and gone["doc_issue"]["doc_det"][0]["docs"][0] == {
        "num": 1, "from": "EXP-26-27-007", "to": "EXP-26-27-009", "totnum": 3, "cancel": 1, "net_issue": 2}
    assert j["doc_issue"]["doc_det"][1]["doc_num"] == 5
    assert r["summary"]["counts"] == {"exports": 2, "b2b": 1, "b2cl": 1, "b2cs_rows": 1, "credit_notes": 1}
    assert r["summary"]["totals"]["exports_under_lut"] == 263000.0
    assert "GSTIN" in " ".join(X.gstr1("27ABC", "112026", exports)["problems"])
    assert X.gstr1("27ABCDE1234F1Z0", "2026-11", exports)["problems"] == ["period must be MMYYYY, e.g. 112026"]
    no_lut = {**exports[0], "under_lut": False}
    assert "not under an LUT" in " ".join(X.gstr1("27ABCDE1234F1Z0", "112026", [no_lut])["problems"])


def test_the_edf_draft_lists_the_months_invoices_and_what_is_missing():
    e = X.edf_rows(PROFILE, [inv("EXP-26-27-007", "2026-11-03"), inv("EXP-26-27-008", "2026-11-28", purpose_code=""),
                             inv("EXP-26-27-006", "2026-10-30")], "2026-11")
    assert e["due_by"] == "2026-12-30" and [r[0] for r in e["rows"]] == ["EXP-26-27-007", "EXP-26-27-008"]
    assert e["rows"][0][-1] == "2027-08-03" and e["missing"] == [] and e["exporter"]["gstin"] == "27ABCDE1234F1Z0"
    bare = X.edf_rows({**PROFILE, "purpose_code": "", "sac": ""}, [{**inv("EXP-26-27-009", "2026-11-03"), "purpose_code": "", "sac": ""}], "2026-11")
    assert bare["missing"] == ["SAC", "purpose code"]


def test_a_payment_told_twice_is_kept_once_and_filled_in_and_unclear_ones_are_asked():
    day = date(2026, 12, 20)
    rec = lambda **kw: X.receipt_record({"currency": "USD", "amount": 1500, "date": "2026-12-18", "payer": "Northwind Labs", **kw}, day)[0]  # noqa: E731
    sms = {**rec(bank_ref="BKREF998877"), "id": "a1b2c3d4", "allocations": [{"invoice": "EXP-26-27-003", "amount": "1500.00"}]}
    fira = rec(date="2026-12-19", fira_no="FIRA-2026-0011", inr_amount=127200, file_ref="local:tok:fira.pdf")
    placed = X.place_receipt(fira, [sms])
    assert placed["kind"] == "fill" and not placed["exact"] and placed["added"] == ["fira_no", "inr_amount", "file_ref"]
    assert placed["data"]["bank_ref"] == "BKREF998877" and placed["data"]["rate"] == "84.8000" and placed["data"]["allocations"] == sms["allocations"]
    reply = X.place_reply(placed, lambda r: r["id"])
    assert reply["filled_in"] == "a1b2c3d4" and "separate=true" in reply["note"]
    kept = {**placed["data"], "id": "a1b2c3d4"}
    assert X.place_receipt(fira, [kept])["kind"] == "duplicate"                               # the FIRA again: nothing new
    assert X.place_receipt(rec(bank_ref="OTHER1"), [kept])["kind"] == "new"                    # a different bank reference
    assert X.place_receipt(fira, [sms], separate=True)["kind"] == "new"                        # the person says it is another payment
    twin = {**sms, "id": "e5f6a7b8", "bank_ref": "", "date": "2026-12-17"}
    plain = {**sms, "bank_ref": ""}
    asked = X.place_receipt(rec(fira_no="FIRA-2026-0012"), [plain, twin])
    assert asked["kind"] == "ask" and len(asked["near"]) == 2 and "same_as" in X.place_reply(asked, lambda r: r["id"])["next"]
    assert X.place_receipt(rec(fira_no="FIRA-2026-0012"), [plain, twin], same_as="e5f6")["kept"]["id"] == "e5f6a7b8"
    for bad in (dict(same_as="zzzz"), dict(same_as="e5f6")):
        try:
            X.place_receipt(rec(amount=99) if bad["same_as"] == "e5f6" else fira, [plain, twin], **bad)
            raise AssertionError(bad)
        except ValueError as e:
            assert "recorded payment" in str(e) or "not the same payment" in str(e)
    assert X.place_receipt({**rec(payer="Contoso GmbH", fira_no="F-9")}, [sms])["kind"] == "new"   # another payer


def test_a_payment_with_no_rupee_amount_is_named_not_silently_left_out_of_the_tax():
    day = date(2026, 12, 20)
    r1 = {"date": "2026-10-02", "currency": "USD", "amount": "2000.00", "inr_amount": "170000.00"}
    r2 = {"date": "2026-12-18", "currency": "USD", "amount": "1500.00", "inr_amount": ""}
    t = X.tax_estimate(PROFILE, [r1, r2], day)
    assert t["received_so_far"] == "170000.00" and t["not_counted"]["payments"] == ["2026-12-18 USD 1,500.00"]
    assert "no_rupees" in X.receipt_reply({**r2, "fira_no": "F", "file_ref": ""}, {"allocations": [], "how": "", "choices": []})
    assert "not_counted" not in X.tax_estimate(PROFILE, [r1], day)


def test_a_clients_register_gives_hsn_rows_by_each_items_own_code():
    """A CA's client register with an HSN column: the summary is by each line's own code (a leading zero kept), never the desk's SAC."""
    import io
    from openpyxl import Workbook
    from src.agent import register_audit
    wb = Workbook()
    ws = wb.active
    ws.append(["Bill Date", "Bill No", "Party", "Party GSTIN", "State", "HSN", "Basic", "Rate %", "CGST Amt", "SGST Amt", "IGST Amt", "Bill Amount"])
    for row in (["02-11-2026", "ST/101", "Mehta Hardware", "27AABCM1111A1ZF", "Maharashtra", "8205", 80000, 18, 7200, 7200, 0, 94400],
                ["09-11-2026", "ST/102", "Gupta Stores", "24AAGPG2222B1ZN", "Gujarat", "6911", 60000, 12, 0, 0, 7200, 67200],
                ["15-11-2026", "ST/103", "Cash sale", "", "Maharashtra", "0910", 12000, 5, 300, 300, 0, 12600]):
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    parsed = register_audit.parse_file("sharma_nov.xlsx", buf.getvalue(), None)
    assert [r["hsn"] for r in parsed["rows"]] == ["8205", "6911", "0910"]
    out = X.gstr1("27AAAPS1234K1ZQ", "112026", [], parsed["rows"])
    assert not out["problems"]
    codes = {r["hsn_sc"] for tab in out["json"]["hsn"].values() for r in tab}
    assert codes == {"8205", "6911", "0910"} and "exp" not in out["json"]


def test_the_gstin_check_digit_catches_a_typo_in_the_owners_and_a_buyers_gstin():
    assert X.gstin_ok("27ABCDE1234F1Z0") and not X.gstin_ok("27ABCDE1234F1Z5") and not X.gstin_ok("27ABCDE")
    with pytest.raises(ValueError, match="check digit"):
        X.apply_setup({}, {"gstin": "27ABCDE1234F1Z5"}, date(2026, 12, 20))
    sale = {"date": "2026-11-04", "taxable": 1000, "igst": 180, "rate": 18, "place": "29", "hsn": "8471"}
    out = X.gstr1("27ABCDE1234F1Z0", "112026", [], [{**sale, "invoice": "S-1", "gstin": "29AAACB1234C1Z2"}])
    assert out["problems"] == ["S-1: the buyer's GSTIN 29AAACB1234C1Z2 fails the GSTIN check (likely a typo): fix it in the register"]
    unregistered = X.gstr1("27ABCDE1234F1Z0", "112026", [], [{**sale, "invoice": "S-2", "gstin": "URP"}])
    assert not unregistered["problems"] and unregistered["json"]["b2cs"][0]["pos"] == "29"     # 'URP' is an unregistered buyer, not a typo


def test_the_cards_for_a_payment_no_bank_document_shows_and_for_a_match():
    card = X.no_document_card({"payer": "Northwind", "currency": "usd", "amount": "2000", "date": "2026-12-19", "bank_ref": "UTR9"})
    assert card == ("Record USD 2,000.00 from Northwind on 19 Dec 2026 (bank reference UTR9) as received? No bank document (FIRA, e-FIRC or the "
                    "bank's credit advice) shows it. The invoices it settles will show as paid: say yes only if you have seen this money in your bank.")
    paid = {"currency": "USD", "amount": "1950.00", "payer": "Northwind", "date": "2026-12-15", "allocations": [{"invoice": "EXP-26-27-001"}]}
    moved = X.match_card(["EXP-26-27-002"], paid)
    assert "now set against EXP-26-27-001; that changes" in moved and "No bank document is kept" in moved
    assert "that changes" not in X.match_card(["EXP-26-27-001"], {**paid, "file_ref": "x"})


def test_hosted_reads_a_register_in_rupees_and_a_note_goes_with_its_own_invoice():
    """2 Jan 2027: the reader keeps paise and the return took them as rupees, so every amount was 100 times too big."""
    from src.agent import register_audit as R
    csv = ("Invoice Date,Invoice No,Customer Name,GSTIN,Place of Supply,HSN,Taxable Value,GST Rate,CGST,SGST,IGST,Invoice Value,Original Invoice No\n"
           "08-12-2026,S-102,Rohit,,07-Delhi,8205,150000,18,0,0,27000,177000,\n"
           "19-12-2026,S-105,Neha,,07-Delhi,8205,5000,18,0,0,900,5900,\n"
           "23-12-2026,CN-11,Rohit,,07-Delhi,8205,-20000,18,0,0,-3600,-23600,S-102\n")
    rows = R.in_rupees(R.parse_file("register.csv", csv.encode())["rows"])
    j = X.gstr1("08AANCS2187U1Z6", "122026", [], rows)["json"]
    assert [(i["inum"], i["val"]) for p in j["b2cl"] for i in p["inv"]] == [("S-102", 177000.0)]
    assert [(r["pos"], r["txval"]) for r in j["b2cs"]] == [("07", 5000.0)] and j["cdnur"][0]["val"] == 23600.0
