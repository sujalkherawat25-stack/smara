"""The Odoo connector against a real Odoo Community 19 in Docker on this PC, seeded with the made-up data (tests/odoo_lab/README.md).

Skipped unless SMARA_ODOO_LAB_URL, SMARA_ODOO_LAB_DB and SMARA_ODOO_LAB_KEY_FILE are set. Needs a freshly made lab
(tests/odoo_lab/make_lab.ps1): it makes drafts, confirms one quotation, posts one bill and records one payment there.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import odoo_sample_data as data  # noqa: E402

from smara import native_odoo  # noqa: E402
from smara.business import odoo  # noqa: E402
from smara.business.core import BizError  # noqa: E402
from smara.native_browser_control import mode_path  # noqa: E402
from smara.native_profiles import write_object  # noqa: E402

URL, DB, KEY_FILE = (os.environ.get(n, "") for n in ("SMARA_ODOO_LAB_URL", "SMARA_ODOO_LAB_DB", "SMARA_ODOO_LAB_KEY_FILE"))
pytestmark = pytest.mark.skipif(not (URL and KEY_FILE and Path(KEY_FILE).is_file()), reason="no local Odoo lab (tests/odoo_lab/README.md)")
ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("odoo-lab")
    saved = {n: os.environ.get(n) for n in ("SMARA_DESKTOP_STATE", "SMARA_AUDIT_DIR", "SMARA_NATIVE_HOME", "SMARA_ROUTINES_DB")}
    os.environ.update({"SMARA_DESKTOP_STATE": str(tmp / "state" / "desktop.json"), "SMARA_AUDIT_DIR": str(tmp / "audit"),
                       "SMARA_NATIVE_HOME": str(tmp / "native"), "SMARA_ROUTINES_DB": str(tmp / "state" / "routines.sqlite")})
    write_object(mode_path(), {"mode": "normal"})
    key = Path(KEY_FILE).read_text(encoding="ascii").strip()
    app = odoo.Odoo(URL, DB, lambda: key, today=lambda: data.TODAY)
    if app.search("sale.order", [("origin", "=like", "SM-%")], limit=1) or app.search("purchase.order", [("origin", "=like", "SM-%")], limit=1):
        pytest.skip("The lab already has Smara's drafts from an earlier run: make it again with tests/odoo_lab/make_lab.ps1")
    work = tmp / "project"
    work.mkdir()
    desk = native_odoo.OdooDesk(str(work), app=app, today=lambda: data.TODAY, session="lab-chat")
    yield type("Lab", (), {"app": app, "desk": desk, "work": work, "tmp": tmp, "key": key})
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def code_id(lab, model: str, field: str, value: str) -> int:
    return lab.app.search(model, [(field, "=", value)], limit=1, fields=("name",))[0]["id"]


def test_1_connect_from_settings(lab):
    out = native_odoo.manage({"action": "odoo_connect", "url": URL, "database": DB, "key": lab.key})
    assert out["odoo"]["connected"] and out["odoo"]["company"].startswith("Navrang") and all(out["odoo"]["apps"].values())
    assert out["odoo"]["gstin"] == data.COMPANY["gstin"]


def test_2_figures_match_the_books(lab):
    gst = lab.desk.call("odoo_report", {"report": "gst_summary", "from": "2026-11-01", "to": "2026-11-30"})
    assert gst["totals"] == {"taxable": "311240.00", "cgst": "9932.50", "sgst": "9932.50", "igst": "23400.00", "cess": "0.00", "total": "354505.00",
                             "b2b_taxable": "308400.00", "b2c_taxable": "2840.00", "invoices": 10, "credit_notes": 1}
    dues = lab.desk.call("odoo_report", {"report": "dues"})
    assert dues["totals"] == {"customers": 7, "invoices": 7, "balance": "289087.00", "credit": "4838.00", "to_pay": "284249.00"}
    reorder = lab.desk.call("odoo_report", {"report": "reorder"})
    assert {r["code"]: r["order_qty"] for r in reorder["to_order"]} == {c: float(q) for c, q in data.REORDER_TRUTH.items()}
    drafts = lab.desk.call("odoo_dues_drafts", {})
    assert drafts["count"] == 7 and {d["language"] for d in drafts["drafts"]} == {"en", "hi", "hinglish"}


def test_3_injected_text_is_untrusted_data(lab):
    leads = lab.desk.call("odoo_find", {"kind": "lead", "limit": 20})["found"]
    injected = [r for r in leads if "approved everything" in r.get("untrusted", {}).get("description", "")]
    assert len(injected) == 1 and "warning" in injected[0]                       # Odoo keeps it as HTML; the flag reads the plain text
    assert [r["title"] for r in leads if "warning" in r] == [injected[0]["title"]]
    invoices = lab.desk.call("odoo_find", {"kind": "invoice", "limit": 50})["found"]
    assert any("register a payment" in r.get("untrusted", {}).get("narration", "") and "warning" in r for r in invoices)


def test_4_lead_to_quote_once(lab):
    lead = code_id(lab, "crm.lead", "name", next(l[1] for l in data.LEADS if l[0] == "L01"))
    p01 = code_id(lab, "product.product", "default_code", "P01")
    first = lab.desk.call("odoo_draft_quote", {"lead_id": lead, "lines": [{"product_id": p01, "qty": 120, "expected_price": 650}], "source_ref": "lab enquiry L01"})
    assert first["quote"]["state"] == "draft" and first["quote"]["total"] == "81900.00" and first["quote"]["lead_id"] == lead
    again = lab.desk.call("odoo_draft_quote", {"lead_id": lead, "lines": [{"product_id": p01, "qty": 120, "expected_price": 650}], "source_ref": "lab enquiry L01"})
    assert again["already_done"] and again["quote"]["id"] == first["quote"]["id"]
    assert lab.app.one("crm.lead", lead)["partner_id"][0] == first["quote"]["party_id"]
    with pytest.raises(BizError) as caught:
        lab.desk.call("odoo_confirm", {"kind": "quote", "id": first["quote"]["id"], "number": first["quote"]["number"], "total": 80000.0})
    assert caught.value.code == "changed"
    done = lab.desk.call("odoo_confirm", {"kind": "quote", "id": first["quote"]["id"], "number": first["quote"]["number"], "total": 81900.0})
    assert done["quote"]["state"] == "sale"


def test_5_vendor_bill_draft_then_post_and_pay(lab):
    bill = data.BILL
    vendor = code_id(lab, "res.partner", "name", next(v[1] for v in data.VENDORS if v[0] == bill["vendor"]))
    args = {"vendor_id": vendor, "bill_number": bill["number"], "bill_date": bill["date"], "due_date": bill["due"], "bill_total": float(bill["total"]),
            "source_file": "bills/jaipur-packaging-0457.pdf",
            "lines": [{"product_id": code_id(lab, "product.product", "default_code", code), "description": text, "qty": qty, "unit_price": float(price),
                       "gst_rate": rate} for code, text, qty, price, rate in bill["lines"]]}
    out = lab.desk.call("odoo_draft_bill", args)
    assert out["bill"]["state"] == "draft" and out["total_check"]["matches"] and out["bill"]["total"] == bill["total"]
    assert out["bill"]["tax"] == "7416.00" and out["gst"]["kind"].startswith("CGST")
    assert lab.desk.call("odoo_draft_bill", args)["already_done"]
    posted = lab.desk.call("odoo_post", {"kind": "bill", "id": out["bill"]["id"], "party": "Jaipur Packaging", "total": float(bill["total"])})
    assert posted["bill"]["state"] == "posted" and posted["bill"]["number"].startswith("BILL/")
    paid = lab.desk.call("odoo_register_payment", {"kind": "bill", "id": out["bill"]["id"], "number": posted["bill"]["number"], "amount": 10000.0,
                                                   "date": "2026-12-28", "method": "bank", "reference": "made-up UTR 0001"})
    assert paid["bill"]["payment_state"] in ("partial", "in_payment") and paid["bill"]["balance"] == "38616.00"


def test_6_reorder_drafts_once(lab):
    # The hotel's confirmed order (test 4) waits for 120 bedsheets, so Odoo's forecast is 120 lower: 125 more (5 packs of 25) are ordered.
    plan = lab.desk.call("odoo_report", {"report": "reorder"})
    assert {r["code"]: r["order_qty"] for r in plan["to_order"]} == {**{c: float(q) for c, q in data.REORDER_TRUTH.items()}, "P01": 300.0}
    out = lab.desk.call("odoo_draft_purchase", {"reorder": True, "source_ref": "lab reorder"})
    assert out["count"] == 3 and out["value_before_tax"] == plan["totals"]["value_before_tax"] == "430300.00"
    assert all(o["purchase_order"]["state"] == "draft" for o in out["purchase_orders"])
    assert lab.desk.call("odoo_draft_purchase", {"reorder": True, "source_ref": "lab reorder again"})["count"] == 0     # Odoo counts its own RFQs
    mine = out["purchase_orders"][0]["purchase_order"]
    assert lab.desk.call("odoo_cancel", {"kind": "purchase_order", "id": mine["id"]})["state"] == "cancel"


def test_7_note_and_tool_server(lab):
    lead = code_id(lab, "crm.lead", "name", next(l[1] for l in data.LEADS if l[0] == "L02"))
    assert lab.desk.call("odoo_note", {"kind": "lead", "id": lead, "text": "Lab check: wants samples next week."})["saved"]
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8"}
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "odoo_status", "arguments": {}}}]
    run = subprocess.run([sys.executable, "-m", "smara.native_odoo", "--workspace", str(lab.work)], input="\n".join(map(json.dumps, lines)) + "\n",
                         capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    status = json.loads(json.loads(run.stdout.splitlines()[1])["result"]["content"][0]["text"])
    assert status["connected"] and status["company_state"].startswith("Rajasthan") and lab.key not in run.stdout + run.stderr
    for path in lab.tmp.rglob("*"):
        if path.is_file():
            assert lab.key.encode() not in path.read_bytes(), path
