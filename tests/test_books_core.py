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


# 2 Jan 2027: a messy-month stress test found these; each test is one of its cases, on made-up data.

ZERO_ITEMS = {"SALT": {"sku": "SALT", "name": "Salt", "hsn": "25010010", "gst_rate": "0", "unit": "KGS", "kind": "goods", "zero": "nil"},
              "MILK": {"sku": "MILK", "name": "Fresh milk", "hsn": "04011000", "gst_rate": "0", "unit": "LTR", "kind": "goods", "zero": "exempt"},
              "FUEL": {"sku": "FUEL", "name": "Petrol", "hsn": "27101241", "gst_rate": "0", "unit": "LTR", "kind": "goods", "zero": "non_gst"},
              "HOURS": {"sku": "HOURS", "name": "Consulting (hours)", "hsn": "998314", "gst_rate": "18", "unit": "HRS", "kind": "service"},
              "JOB": {"sku": "JOB", "name": "Consulting (job)", "hsn": "998314", "gst_rate": "18", "unit": "NOS", "kind": "service"}}


def test_a_zero_rated_item_says_whether_it_is_nil_rated_exempt_or_non_gst():
    item, _ = B.item_record({"sku": "MILK", "name": "Milk", "gst_rate": 0, "zero": "Exempt"})
    assert item["zero"] == "exempt"
    assert B.item_record({"sku": "FUEL", "name": "Petrol", "gst_rate": 0, "zero": "non-GST"})[0]["zero"] == "non_gst"
    assert "zero" not in B.item_record({"sku": "OIL", "name": "Oil", "gst_rate": 5, "zero": "nil"})[0]      # only a 0% item has one
    with pytest.raises(B.BookError, match="nil, exempt or non_gst"):
        B.item_record({"sku": "X", "name": "X", "gst_rate": 0, "zero": "free"})


def test_gstr1_table_8_keeps_nil_exempt_and_non_gst_apart_and_table_12_has_one_row_per_service_code():
    items = {**ITEMS, **ZERO_ITEMS}
    doc = lambda number, party, lines: {"id": number, "kind": "invoice", "number": number, "status": "issued", "party": party["id"],  # noqa: E731
                                        "date": "2026-12-14", **B.price(ME, party, items, lines, "invoice", DAY)}
    docs = [doc("INV-26-27-001", WALKIN, [{"sku": "SALT", "qty": 100, "rate": 20}, {"sku": "MILK", "qty": 50, "rate": 60},
                                          {"sku": "FUEL", "qty": 20, "rate": 105}]),
            doc("INV-26-27-002", LOCAL, [{"sku": "HOURS", "qty": 10, "rate": 1000}, {"sku": "JOB", "qty": 1, "rate": 5000}])]
    r = B.gstr1(ME, docs, {"cash": WALKIN, "local": LOCAL}, "122026")
    assert r["json"]["nil"]["inv"] == [{"sply_ty": "INTRAB2C", "nil_amt": 2000.0, "expt_amt": 3000.0, "ngsup_amt": 2100.0}]
    services = [row for row in r["json"]["hsn"]["hsn_b2b"] if row["hsn_sc"] == "998314"]
    assert len(services) == 1 and services[0]["uqc"] == "NA" and services[0]["txval"] == 15000.0
    working = B.gstr3b(ME, docs, {"cash": WALKIN, "local": LOCAL}, "2026-12")
    assert (working["nil_rated_3_1_c"], working["non_gst_3_1_e"]) == ("5,000.00", "2,100.00")


def test_gstr1_is_not_made_while_a_buyers_gstin_fails_its_check():
    typo = {**LOCAL, "id": "typo", "gstin": LOCAL["gstin"][:-1] + ("0" if LOCAL["gstin"][-1] != "0" else "1")}
    r = B.gstr1(ME, [_issued("INV-26-27-001", typo, [{"sku": "OIL", "qty": 1}])], {"typo": typo}, "122026")
    assert any("INV-26-27-001" in p and "fails the GSTIN check" in p for p in r["problems"])


def test_gstr3b_takes_back_blocked_credit_and_puts_reverse_charge_tax_in_cash():
    parties = {p["id"]: p for p in (LOCAL, OUTSIDE)}
    fix = lambda number, **extra: _issued(number, LOCAL, [{"sku": "FIX", "qty": 10, "rate": 1000}], kind="bill", status="open", **extra)  # noqa: E731
    freight = fix("BILL-3", reverse_charge=True)                               # 10,000 at 18%: the business owes 900 + 900 itself
    freight["totals"] = B.owed_under_reverse_charge(freight["lines"])
    assert freight["totals"]["total"] == "10000.00"                           # the supplier is owed the value alone
    docs = [_issued("INV-1", LOCAL, [{"sku": "OIL", "qty": 1000}]),           # CGST + SGST 4,125 each
            fix("BILL-1"),                                                    # 900 + 900 credit
            fix("BILL-2", blocked_itc=True),                                  # 900 + 900 shown, then taken back (s.17(5))
            freight]
    r = B.gstr3b(ME, docs, parties, "2026-12")
    assert r["input_tax_4_a_5"] == {"igst": "0.00", "cgst": "1,800.00", "sgst": "1,800.00"}
    assert r["blocked_4_b_1"] == {"igst": "0.00", "cgst": "900.00", "sgst": "900.00"}
    assert r["reverse_charge_3_1_d"] == {"taxable": "10,000.00", "igst": "0.00", "cgst": "900.00", "sgst": "900.00"}
    assert r["input_tax_4_a_3"] == {"igst": "0.00", "cgst": "900.00", "sgst": "900.00"}
    # Tax on sales 4,125 less usable credit 1,800 (900 normal + 900 reverse charge), plus the 900 reverse charge paid in cash.
    assert r["cash_to_pay"] == {"igst": "0.00", "cgst": "3,225.00", "sgst": "3,225.00"}
    xml, ledgers = B.tally_vouchers(ME, [freight], [], parties)
    assert sum(Decimal(a) for a in re.findall(r"<AMOUNT>(-?[\d.]+)</AMOUNT>", xml)) == 0
    assert "CGST Payable (Reverse Charge)" in ledgers and "Input CGST" in ledgers


def test_table_13_splits_a_series_where_a_number_was_never_issued():
    rows = X.series_ranges(["INV-005", "INV-001", "INV-002", "INV-003", "INV-004", "INV-007", "INV-008"], ["INV-003"])
    assert [(r["from"], r["to"], r["totnum"], r["cancel"], r["net_issue"]) for r in rows] == [
        ("INV-001", "INV-005", 5, 1, 4), ("INV-007", "INV-008", 2, 0, 2)]
    assert X.series_ranges(["A/1", "A/2", "A/2"], [])[0]["totnum"] == 2          # a number read twice is one document


def test_the_3b_working_leaves_out_bills_missing_from_2b_and_takes_them_when_they_come():
    """2 Jan 2027 mock month: asked for the cash if only bills in GSTR-2B count, the employee redid the set-off by hand and got it wrong."""
    parties = {"far": {"name": "Far", "gstin": "27"}, "sup": {"name": "Sup", "gstin": "08"}}
    def doc(i, kind, party, igst, cgst, date="2026-12-10", **more):
        line = {"gst_rate": 18, "taxable": "1000", "igst": igst, "cgst": cgst, "sgst": cgst}
        return {"id": i, "number": i, "kind": kind, "party": party, "date": date, "status": "open", "place": B.own_state(ME), "lines": [line],
                "totals": {"igst": igst, "cgst": cgst, "sgst": cgst}, **more}
    docs = [doc("s", "invoice", "far", "8392.50", "862.50"), doc("steel", "bill", "far", "3240", "0"), doc("in", "bill", "sup", "0", "900"),
            doc("out", "bill", "sup", "0", "540"), doc("lunch", "bill", "sup", "0", "200", blocked_itc=True), doc("gta", "bill", "sup", "0", "375", reverse_charge=True)]
    cash = lambda r: [B.D(r["cash_to_pay"][k].replace(",", "")) for k in ("igst", "cgst", "sgst")]
    assert cash(B.gstr3b(ME, docs, parties, "2026-12")) == [B.D("3247.50"), B.D(375), B.D(375)]
    r = B.gstr3b(ME, docs, parties, "2026-12", not_in_2b={"out"})
    assert cash(r) == [B.D("4327.50"), B.D(375), B.D(375)] and r["left_out_not_in_2b"]["cgst"] == "540.00"
    assert B.gstr3b(ME, docs, parties, "2027-01")["credit_left"]["cgst"] == "0.00"
    assert B.gstr3b(ME, docs, parties, "2027-01", late_in_2b={"out"})["credit_left"]["cgst"] == "540.00"


def test_tally_gets_the_ledgers_first_no_doubles_and_blocked_tax_as_cost():
    """2 Jan 2027, a real TallyPrime 7.2: vouchers were refused until their ledgers existed, a second import doubled them, and a ledger
    file without IMPORTDUPS moved the owner's own ledger to another group."""
    from xml.etree import ElementTree
    parties = {"sup": {"name": "Shah & Sons", "gstin": "08AALCS9965S1ZX", "state": "08"}, "cust": {"name": "Ritu", "state": "27"}}
    line = {"gst_rate": 5, "taxable": "8000", "igst": "0", "cgst": "200", "sgst": "200"}
    bill = {"id": "D1", "number": "BILL-1", "ref": "SC-204", "kind": "bill", "party": "sup", "date": "2026-12-18", "status": "open", "lines": [line], "blocked_itc": True,
            "totals": {"taxable": "8000", "igst": "0", "cgst": "200", "sgst": "200", "round_off": "0", "total": "8400"}}
    sale = {**bill, "id": "D2", "number": "INV-1", "ref": "", "kind": "invoice", "party": "cust", "blocked_itc": False}
    xml, used = B.tally_vouchers(ME, [bill, sale], [], parties)
    vouchers = list(ElementTree.fromstring(xml).iter("VOUCHER"))
    entries = [{e.findtext("LEDGERNAME"): B.D(e.findtext("AMOUNT")) for e in v.iter("ALLLEDGERENTRIES.LIST")} for v in vouchers]
    assert entries[0] == {"Shah & Sons": B.D(8400), "Purchase @ 5%": B.D(-8400)} and sum(entries[1].values()) == 0
    ids = [v.get("REMOTEID") for v in vouchers]
    assert len(set(ids)) == 2 and ids == [v.get("REMOTEID") for v in ElementTree.fromstring(B.tally_vouchers(ME, [bill, sale], [], parties)[0]).iter("VOUCHER")]
    masters = ElementTree.fromstring(B.tally_ledgers(ME, [bill, sale], [], parties, used))
    groups = {x.get("NAME"): x.findtext("PARENT") for x in masters.iter("LEDGER")}
    assert set(groups) == set(used) and groups["Shah & Sons"] == "Sundry Creditors" and groups["Ritu"] == "Sundry Debtors"
    assert groups["Output CGST"] == "Duties & Taxes" and groups["Sales @ 5%"] == "Sales Accounts" and groups["Purchase @ 5%"] == "Purchase Accounts"
    assert masters.find(".//IMPORTDUPS").text == "@@DUPIGNORE"
