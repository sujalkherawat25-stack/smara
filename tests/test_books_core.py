"""The business book's rules (books_core): GST worked out by code, numbering, stock by batch and expiry, reorder, MSME due dates,
the three-way bill check, GSTR-1, GSTR-3B and the Tally import file. Made-up businesses and GSTINs only."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from smara import books_core as B
from smara import export_core as X


def gstin(first14: str) -> str:
    """A made-up GSTIN with a correct check digit."""
    return next(first14 + ch for ch in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" if X.gstin_ok(first14 + ch))


ME = {"legal_name": "Test Traders", "gstin": gstin("08AABCT1111A1Z"), "turnover": "up_to_5cr"}
LOCAL = {"id": "local", "name": "Local Shop", "gstin": gstin("08AAACL2222B1Z"), "state": "08"}
OUTSIDE = {"id": "outside", "name": "Outside Co", "gstin": gstin("24AAACO3333C1Z"), "state": "24"}
WALKIN = {"id": "cash", "name": "Cash sale", "state": "08"}
ITEMS = {"OIL": {"sku": "OIL", "name": "Oil 1 L", "hsn": "15149120", "gst_rate": "5", "unit": "PCS", "kind": "goods", "sale_rate": "165.00"},
         "SOAP": {"sku": "SOAP", "name": "Soap", "hsn": "34011190", "gst_rate": "18", "unit": "PCS", "kind": "goods", "sale_rate": "30.00"},
         "FIX": {"sku": "FIX", "name": "Repair work", "hsn": "998719", "gst_rate": "18", "unit": "NOS", "kind": "service", "sale_rate": "500.00"}}
DAY = date(2026, 12, 15)


def test_tax_inside_the_state_is_split_and_across_states_is_igst():
    inside = B.price(ME, LOCAL, ITEMS, [{"sku": "OIL", "qty": 3}, {"sku": "SOAP", "qty": 7, "rate": 29.99}], "invoice", DAY)
    assert inside["supply"] == "intra" and inside["place"] == "08"
    oil, soap = inside["lines"]
    assert (oil["taxable"], oil["cgst"], oil["sgst"], oil["igst"]) == ("495.00", "12.38", "12.38", "0")
    assert soap["taxable"] == "209.93" and soap["cgst"] == soap["sgst"] == "18.89"
    t = inside["totals"]
    assert t["total"] == "768" or Decimal(t["total"]) == Decimal(t["total"]).quantize(Decimal(1))   # an invoice is rounded to the rupee
    assert Decimal(t["taxable"]) + Decimal(t["tax"]) + Decimal(t["round_off"]) == Decimal(t["total"])
    across = B.price(ME, OUTSIDE, ITEMS, [{"sku": "OIL", "qty": 3}], "invoice", DAY)
    assert across["supply"] == "inter" and across["place"] == "24"
    assert (across["lines"][0]["igst"], across["lines"][0]["cgst"]) == ("24.75", "0")


def test_the_tax_rate_always_comes_from_the_item_never_from_the_line():
    made = B.price(ME, LOCAL, ITEMS, [{"sku": "SOAP", "qty": 1, "gst_rate": 0}], "invoice", DAY)
    assert made["lines"][0]["gst_rate"] == "18"


def test_hsn_digits_follow_the_turnover_and_the_buyer():
    short = {**ITEMS, "SOAP": {**ITEMS["SOAP"], "hsn": "3401"}}
    assert B.price(ME, LOCAL, short, [{"sku": "SOAP", "qty": 1}], "invoice", DAY)["problems"] == []          # 4 digits: enough up to Rs 5 cr
    assert B.price(ME, WALKIN, {**ITEMS, "SOAP": {**ITEMS["SOAP"], "hsn": ""}}, [{"sku": "SOAP", "qty": 1}], "invoice", DAY)["problems"] == []
    big = {**ME, "turnover": "above_10cr"}
    assert "at least 6 digits" in B.price(big, LOCAL, short, [{"sku": "SOAP", "qty": 1}], "invoice", DAY)["problems"][0]


def test_rates_and_values_are_checked():
    with pytest.raises(B.BookError, match="not a GST rate"):
        B.item_record({"sku": "X", "name": "X", "gst_rate": 13})
    item, warnings = B.item_record({"sku": "X", "name": "X", "gst_rate": 12})
    assert warnings and "22 Sep 2025" in warnings[0]
    with pytest.raises(B.BookError, match="hsn must be"):
        B.item_record({"sku": "X", "name": "X", "gst_rate": 5, "hsn": "123"})
    assert "above the MRP" in B.price(ME, LOCAL, {"M": {**ITEMS["OIL"], "sku": "M", "mrp": "150"}}, [{"sku": "M", "qty": 1}], "invoice", DAY)["problems"][0]
    assert B.item_record({"sku": "S", "name": "Service", "gst_rate": 18, "hsn": "998313"})[0]["kind"] == "service"


def test_numbers_run_in_one_series_a_financial_year():
    assert B.number("invoice", ME, DAY, []) == "INV-26-27-001"
    assert B.number("invoice", ME, DAY, ["INV-26-27-001", "INV-26-27-002"]) == "INV-26-27-003"
    assert B.number("invoice", ME, date(2027, 4, 1), ["INV-26-27-003"]) == "INV-27-28-001"
    assert B.number("purchase_order", {**ME, "invoice_prefix": "ST"}, DAY, []) == "PO-26-27-001"
    assert B.number("invoice", {**ME, "invoice_prefix": "ABCDEFGHIJK"}, DAY, []) == "ABCDE-26-27-001"   # the IRP's 16 characters


def test_stock_goes_out_earliest_expiry_first_and_never_expired():
    moves = [{"sku": "OIL", "qty": "10", "batch": "B1", "expiry": "2026-12-01"},     # already past
             {"sku": "OIL", "qty": "5", "batch": "B3", "expiry": "2027-06-30"},
             {"sku": "OIL", "qty": "8", "batch": "B2", "expiry": "2027-02-28"}]
    stock = B.on_hand(moves)
    picks = B.pick(stock, "OIL", Decimal(10), DAY)
    assert [(p["batch"], p["qty"]) for p in picks] == [("B2", Decimal(8)), ("B3", Decimal(2))]
    with pytest.raises(B.BookError, match=r"only 13 in stock \(10 more is past its expiry\)"):
        B.pick(stock, "OIL", Decimal(14), DAY)


def test_reorder_counts_what_is_on_order_and_rounds_to_the_pack():
    items = {"OIL": {**ITEMS["OIL"], "reorder_level": "50", "reorder_qty": "100", "pack_size": "12", "supplier": "sup"},
             "SOAP": {**ITEMS["SOAP"], "reorder_level": "20", "reorder_qty": "40"}}
    stock = B.on_hand([{"sku": "OIL", "qty": "30"}, {"sku": "SOAP", "qty": "5"}])
    plan = B.reorder(items, stock, {}, {"sup": {"name": "Supplier"}})
    assert plan["by_supplier"]["sup"][0]["qty"] == "108.000"                 # 100 rounded up to 9 packs of 12
    assert [r["sku"] for r in plan["no_supplier"]] == ["SOAP"]
    assert B.reorder(items, stock, {"OIL": Decimal(30)}, {"sup": {}})["by_supplier"] == {}   # 30 + 30 coming is above 50


def test_a_micro_or_small_suppliers_bill_is_due_within_the_msmed_acts_days():
    day = date(2026, 12, 1)
    assert B.due_date("bill", {"msme": "micro", "agreed_days": 90}, day)[0] == date(2027, 1, 15)      # 45 at most, whatever was agreed
    due, why = B.due_date("bill", {"msme": "small"}, day)
    assert due == date(2026, 12, 16) and "no credit period was agreed" in why
    assert B.due_date("bill", {"msme": "medium", "credit_days": 60}, day)[0] == date(2027, 1, 30)
    assert B.due_date("invoice", {"credit_days": 15}, day)[0] == date(2026, 12, 16)


def test_a_payment_settles_the_oldest_first_and_keeps_the_rest_as_an_advance():
    a = {"id": "a", "number": "INV-1", "date": "2026-11-01", "due": "2026-11-16", "totals": {"total": "1000"}}
    b = {"id": "b", "number": "INV-2", "date": "2026-12-01", "due": "2026-12-16", "totals": {"total": "500"}}
    out, advance = B.allocate(Decimal(1700), [(b, Decimal(500)), (a, Decimal(1000))])
    assert [(x["number"], x["amount"]) for x in out] == [("INV-1", "1000.00"), ("INV-2", "500.00")] and advance == Decimal(200)
    assert B.open_amount(a, [{"allocations": out}]) == Decimal(0)
    note = {"against": "b", "status": "issued", "totals": {"total": "100"}}
    assert B.open_amount(b, [], [note]) == Decimal(400)


def test_a_supplier_bill_is_checked_against_the_order_and_the_goods():
    po = {"number": "PO-1", "lines": [{"sku": "OIL", "qty": "100", "rate": "140.00"}]}
    bill = [{"sku": "OIL", "qty": "100", "rate": "145.00"}, {"sku": "SOAP", "qty": "5", "rate": "20"}]
    problems = B.match_bill(bill, po, {"OIL": Decimal(96)})
    assert "OIL: billed 100, received 96" in problems and "OIL: billed at 145.00, ordered at 140.00" in problems
    assert "SOAP: on the bill but not on PO-1" in problems


def test_e_invoice_and_e_way_bill_flags():
    doc = {"kind": "invoice", "date": "2026-12-01", "supply": "inter", "lines": [{"kind": "goods"}], "totals": {"total": "60000"}}
    assert not B.einvoice_needed(ME, doc, LOCAL)
    assert B.einvoice_needed({**ME, "turnover": "5_to_10cr"}, doc, LOCAL) and not B.einvoice_needed({**ME, "turnover": "5_to_10cr"}, doc, WALKIN)
    assert B.einvoice_last_day({**ME, "turnover": "above_10cr"}, doc) == date(2026, 12, 31)
    assert "needs an e-way bill" in B.eway_note(doc)
    assert B.eway_note({**doc, "totals": {"total": "50000"}}) == ""
    assert "may need" in B.eway_note({**doc, "supply": "intra"})


def _issued(number, party, lines, day="2026-12-10", kind="invoice", status="issued", **extra):
    priced = B.price(ME, party, ITEMS, lines, kind, date.fromisoformat(day))
    return {"id": number, "kind": kind, "number": number, "status": status, "party": party["id"], "date": day, **priced, **extra}


def test_gstr1_splits_b2b_b2c_and_hsn_and_counts_cancelled_numbers():
    parties = {p["id"]: p for p in (LOCAL, OUTSIDE)}
    big_b2c = {"id": "far", "name": "Far Buyer", "state": "27"}
    parties["far"] = big_b2c
    docs = [_issued("INV-26-27-001", LOCAL, [{"sku": "OIL", "qty": 10}, {"sku": "SOAP", "qty": 2}]),
            _issued("INV-26-27-002", OUTSIDE, [{"sku": "OIL", "qty": 4}]),
            _issued("INV-26-27-003", WALKIN, [{"sku": "SOAP", "qty": 3}]),
            _issued("INV-26-27-004", big_b2c, [{"sku": "OIL", "qty": 1000}]),
            _issued("INV-26-27-005", LOCAL, [{"sku": "OIL", "qty": 1}], status="cancelled")]
    parties["cash"] = WALKIN
    r = B.gstr1(ME, docs, parties, "122026")
    assert r["problems"] == []
    j = r["json"]
    assert {e["ctin"] for e in j["b2b"]} == {LOCAL["gstin"], OUTSIDE["gstin"]}
    first = next(e for e in j["b2b"] if e["ctin"] == LOCAL["gstin"])["inv"][0]
    assert first["inum"] == "INV-26-27-001" and first["idt"] == "10-12-2026" and first["pos"] == "08" and len(first["itms"]) == 2
    assert j["b2cl"][0]["pos"] == "27"                                   # over the B2C large limit, to another state
    assert any(row["pos"] == "08" for row in j["b2cs"])
    assert "hsn_b2b" in j["hsn"] and "hsn_b2c" in j["hsn"]
    issue = j["doc_issue"]["doc_det"][0]["docs"][0]
    assert issue["totnum"] == 5 and issue["cancel"] == 1 and issue["net_issue"] == 4


def test_gstr3b_sets_off_input_tax_in_the_rule_88a_order():
    parties = {p["id"]: p for p in (LOCAL, OUTSIDE)}
    sale = _issued("INV-1", OUTSIDE, [{"sku": "OIL", "qty": 100}])          # IGST 825
    local_sale = _issued("INV-2", LOCAL, [{"sku": "OIL", "qty": 100}])      # CGST 412.50 + SGST 412.50
    bill = _issued("BILL-1", LOCAL, [{"sku": "OIL", "qty": 100, "rate": 140}], kind="bill", status="open")   # CGST + SGST 350 each
    r = B.gstr3b(ME, [sale, local_sale, bill], parties, "2026-12")
    assert r["outward_3_1_a"] == {"taxable": "33,000.00", "igst": "825.00", "cgst": "412.50", "sgst": "412.50"}
    assert r["input_tax_4_a_5"] == {"igst": "0.00", "cgst": "350.00", "sgst": "350.00"}
    assert r["cash_to_pay"] == {"igst": "825.00", "cgst": "62.50", "sgst": "62.50"}


def test_gstr3b_uses_all_the_igst_credit_left_on_cgst_and_sgst_before_any_cash():
    parties = {p["id"]: p for p in (LOCAL, OUTSIDE)}
    docs = [_issued("INV-1", OUTSIDE, [{"sku": "OIL", "qty": 100}]),                                        # IGST 825 to pay
            _issued("INV-2", LOCAL, [{"sku": "OIL", "qty": 400}]),                                          # CGST + SGST 1,650 each
            _issued("BILL-1", OUTSIDE, [{"sku": "OIL", "qty": 100, "rate": 200}], kind="bill", status="open"),  # IGST 1,000 credit
            _issued("BILL-2", LOCAL, [{"sku": "OIL", "qty": 400, "rate": 150}], kind="bill", status="open")]    # CGST + SGST 1,500 each
    r = B.gstr3b(ME, docs, parties, "2026-12")
    # 175 of IGST credit is left after the IGST: CGST and SGST are each 150 short of their own credit, so it covers one and part of the other.
    assert r["cash_to_pay"] == {"igst": "0.00", "cgst": "0.00", "sgst": "125.00"}
    assert r["credit_left"] == {"igst": "0.00", "cgst": "0.00", "sgst": "0.00"}


def test_every_tally_voucher_balances_and_debits_carry_a_minus():
    parties = {p["id"]: p for p in (LOCAL, OUTSIDE)}
    docs = [_issued("INV-1", LOCAL, [{"sku": "OIL", "qty": 3}, {"sku": "SOAP", "qty": 7, "rate": 29.99}]),
            _issued("CN-1", OUTSIDE, [{"sku": "OIL", "qty": 1}], kind="credit_note"),
            _issued("BILL-1", LOCAL, [{"sku": "OIL", "qty": 3, "rate": 140.33}], kind="bill", status="open", ref="RO/9")]
    pays = [{"id": "P1", "direction": "in", "party": "local", "amount": "768.00", "date": "2026-12-12", "mode": "upi"}]
    xml, ledgers = B.tally_vouchers({**ME, "tally_ledgers": {"bank": "HDFC Current"}}, docs, pays, parties)
    vouchers = re.findall(r"<VOUCHER .*?</VOUCHER>", xml)
    assert len(vouchers) == 4
    for v in vouchers:
        amounts = [Decimal(a) for a in re.findall(r"<AMOUNT>(-?[\d.]+)</AMOUNT>", v)]
        assert sum(amounts) == 0, v
        for flag, amount in re.findall(r"<ISDEEMEDPOSITIVE>(Yes|No)</ISDEEMEDPOSITIVE>(?:<ISPARTYLEDGER>Yes</ISPARTYLEDGER>)?<AMOUNT>(-?[\d.]+)", v):
            assert (flag == "Yes") == (Decimal(amount) < 0)
    sale = vouchers[0]
    assert "<DATE>20261210</DATE>" in sale and re.search(r"<LEDGERNAME>Local Shop</LEDGERNAME><ISDEEMEDPOSITIVE>Yes", sale)
    assert "HDFC Current" in ledgers and "Sales @ 5%" in ledgers and "Purchase @ 5%" in ledgers
    assert xml.startswith("<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST>")


def test_the_daily_review_puts_the_owners_money_and_deadlines_first():
    parties = {"local": LOCAL, "sup": {"id": "sup", "name": "Micro Supplier", "gstin": gstin("08AAACM4444D1Z"), "state": "08", "msme": "micro"}}
    items = {"OIL": {**ITEMS["OIL"], "reorder_level": "10", "supplier": "sup"}}
    late_bill = _issued("BILL-1", parties["sup"], [{"sku": "OIL", "qty": 10, "rate": 140}], kind="bill", status="open", day="2026-11-01",
                        due="2026-11-16")
    owed = _issued("INV-1", LOCAL, [{"sku": "OIL", "qty": 2}], day="2026-10-01", due="2026-10-16")
    moves = [{"sku": "OIL", "qty": "4", "batch": "B1", "expiry": "2026-12-20"}]
    r = B.review(ME | {"address": "x", "pin": "302001"}, items, parties, [late_bill, owed], [], moves, DAY)
    kinds = [n["kind"] for n in r["needs_owner"]]
    assert kinds[0] == "bill_due" and "MSMED" in r["needs_owner"][0]["text"]
    assert {"reorder", "expiring", "overdue"} <= set(kinds)
    assert r["money"]["customers_owe"] == "347.00" and r["money"]["you_owe_suppliers"] == "1,470.00"
