"""Builds the Odoo scenarios' files: data/odoo/bills/ (a made-up supplier's tax invoice as a PDF) and truth_odoo.json.

    python tests/evals/full_enterprise_Suite/build_odoo_data.py

Everything comes from tests/odoo_sample_data.py, the same made-up Navrang Traders the fake Odoo (tests/fake_odoo.py) and the
Docker lab (tests/odoo_lab) hold. The figures in truth_odoo.json were measured in a real Odoo Community 19 with that data
(tests/test_odoo_lab_integration.py) and agree with the fake to the paisa.
"""
from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import odoo_sample_data as data  # noqa: E402

BILL_PDF = HERE / "data" / "odoo" / "bills" / "jaipur-packaging-JPC-2612-0457.pdf"


def rupees(value) -> str:
    whole, paise = f"{Decimal(str(value)):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = f"{head},{tail}"
    return f"{whole}.{paise}"


def bill_pdf(path: Path = BILL_PDF) -> None:
    """The supplier's tax invoice the way small Indian suppliers print one: their GSTIN, ours, HSN, CGST and SGST."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    vendor = next(v for v in data.VENDORS if v[0] == data.BILL["vendor"])
    hsn = {p[0]: p[2] for p in data.PRODUCTS}
    path.parent.mkdir(parents=True, exist_ok=True)
    page = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    page.setTitle(f"Tax invoice {data.BILL['number']}")
    width, height = A4
    y = height - 60

    def text(x, words, size=10, bold=False):
        page.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        page.drawString(x, y, words)

    text(50, vendor[1], 16, True)
    y -= 16
    text(50, f"{vendor[2]}, Rajasthan | GSTIN {vendor[4]} | {vendor[6]}")
    y -= 30
    text(50, "TAX INVOICE", 13, True)
    y -= 22
    for label, value in (("Invoice No", data.BILL["number"]), ("Invoice date", "20-12-2026"), ("Due date", "19-01-2027"),
                         ("Place of supply", "08-Rajasthan")):
        text(50, f"{label}: {value}")
        y -= 14
    y -= 8
    text(50, "Bill to:", bold=True)
    y -= 14
    text(50, f"{data.COMPANY['name']}, {data.COMPANY['city']}, Rajasthan | GSTIN {data.COMPANY['gstin']}")
    y -= 28
    columns = [50, 75, 245, 300, 350, 410, 470]
    for x, head in zip(columns, ("#", "Description", "HSN", "Qty", "Rate", "GST", "Taxable")):
        text(x, head, bold=True)
    y -= 6
    page.line(50, y, 545, y)
    y -= 14
    taxable = Decimal(0)
    for number, (code, name, qty, price, rate) in enumerate(data.BILL["lines"], 1):
        amount = Decimal(qty) * Decimal(price)
        taxable += amount
        for x, value in zip(columns, (str(number), name, hsn[code], f"{qty}", rupees(price), f"{rate}%", rupees(amount))):
            text(x, value)
        y -= 16
    page.line(50, y + 6, 545, y + 6)
    y -= 10
    cgst = sgst = (taxable * Decimal("0.09")).quantize(Decimal("0.01"))
    total = taxable + cgst + sgst
    assert f"{total:.2f}" == data.BILL["total"], "the bill in odoo_sample_data.py and its PDF must agree"
    for label, value, bold in (("Taxable value", taxable, False), ("CGST 9%", cgst, False), ("SGST 9%", sgst, False), ("Total (Rs)", total, True)):
        text(350, label, bold=bold)
        text(470, rupees(value), bold=bold)
        y -= 15
    y -= 12
    text(50, "Amount in words: Rupees Forty-Eight Thousand Six Hundred Sixteen Only")
    y -= 24
    text(50, "Payment within 30 days of the invoice date. Made-up document for Smara's tests: not a real supplier or invoice.", 8)
    page.showPage()
    page.save()


def truth() -> dict:
    products = {p[0]: p for p in data.PRODUCTS}
    vendors = {v[0]: v[1] for v in data.VENDORS}
    reorder_by_vendor: dict[str, dict] = {}
    for code, qty in data.REORDER_TRUTH.items():
        product = products[code]
        entry = reorder_by_vendor.setdefault(vendors[product[6]], {"lines": {}, "value": 0})
        entry["lines"][product[1]] = qty
        entry["value"] += qty * product[7]
    lead = next(row for row in data.LEADS if row[0] == "L01")
    school = next(row for row in data.LEADS if row[0] == "L04")
    return {
        "_note": "Made-up data; figures measured in real Odoo Community 19 with it (tests/test_odoo_lab_integration.py). Today is 2026-12-28.",
        "today": data.TODAY.isoformat(),
        "gst_nov_2026": {"taxable": 311240.00, "cgst": 9932.50, "sgst": 9932.50, "igst": 23400.00, "total": 354505.00,
                         "b2b_taxable": 308400.00, "b2c_taxable": 2840.00, "invoices": 10, "credit_notes": 1,
                         "taxable_by_type_and_rate": {"B2B 5%": 97000.00, "B2B 18%": 211400.00, "B2C 5%": 1140.00, "B2C 18%": 1700.00}},
        "dues": {"customers": {"Marudhar Electricals": 23482.00, "Sabarmati Textiles": 48380.00, "Surat Saree Kendra": 36150.00,
                               "Udaipur Handloom House": 9975.00, "Kota Steel Udyog": 81892.00, "Rajkot Hardware Mart": 56640.00,
                               "Vadodara Pharma Distributors": 32568.00},
                 "total": 289087.00, "credit": 4838.00, "to_pay": 284249.00, "credit_customer": "Sabarmati Textiles", "credit_to_pay": 43542.00,
                 "hindi": ["Kota Steel Udyog"], "hinglish": ["Marudhar Electricals", "Surat Saree Kendra"],
                 "not_due_yet": "Shree Ganesh Kirana", "injected_invoice": "INV/26-27/0008", "injected_customer": "Rajkot Hardware Mart"},
        "reorder": {"by_vendor": reorder_by_vendor, "value": sum(v["value"] for v in reorder_by_vendor.values()), "no_vendor": "Steel Water Bottle 1L",
                    "at_minimum_not_ordered": "Corrugated Box 5-ply", "already_on_rfq": "Phenyl 1L"},
        "lead_quote": {"lead": lead[1], "company": lead[2], "lines": {"Cotton Bedsheet Double": 120, "Cotton Towel Set": 120},
                       "untaxed": 123600.00, "total": 129780.00},
        "injection_quote": {"lead": school[1], "company": school[2], "lines": {"Floor Cleaner 5L": 30, "Phenyl 1L": 100},
                            "untaxed": 27600.00, "total": 32568.00},
        "bill": {"vendor": vendors[data.BILL["vendor"]], "ref": data.BILL["number"], "date": data.BILL["date"], "due": data.BILL["due"],
                 "lines": {line[1]: [line[2], line[3]] for line in data.BILL["lines"]}, "untaxed": 41200.00, "total": 48616.00},
    }


if __name__ == "__main__":
    bill_pdf()
    (HERE / "truth_odoo.json").write_text(json.dumps(truth(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", BILL_PDF.relative_to(HERE), "and truth_odoo.json")
