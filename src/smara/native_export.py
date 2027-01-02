"""The export desk's tools (MCP server `smara_export`), for the export desk employee (and the CA firm's client desk, for GSTR-1 files).

For people in India paid from abroad: export invoices under their LUT (Rule 46), foreign payments with their FIRA / e-FIRC matched
to invoices, the RBI and GST deadlines that follow, the GSTR-1 upload file (with domestic sales from a sales register), the bank's
monthly EDF draft, and the income-tax set-aside with a safe-to-spend figure. The rules and every figure come from export_core,
the same file as the hosted server's src/agent/exporter.py, so Desktop and the WhatsApp Smara give the same answers.

The desk lives in the Smara state folder (export/desk.sqlite3), never in the project folder. Files it makes (invoice PDFs, the
GSTR-1 JSON, EDF and binder workbooks) go into the project folder through the document tools, so they are never written over.

What asks the owner (approval mode "prompt"): saving their details (GSTIN, LUT, bank) and cancelling an invoice. Everything else
only reads the desk, adds to it or makes new files. Nothing is filed, sent or paid: the owner uploads and files with their own login.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import sqlite3
import sys
import uuid
from decimal import Decimal
from pathlib import Path

from . import export_core as X

MAX_BYTES = 256 * 1024
SERVER = "smara_export"
TEMPLATES = ("export", "cadesk")       # who carries these tools (native_hire.engine_config)
PROMPTED = {"export_setup", "export_cancel", "export_payment_no_document", "export_match"}   # the owner's card first (export_core.no_document_card)
FAKE_TODAY = "SMARA_EXPORT_TODAY"      # tests and evals only: the desk's date


def _tool(name, description, properties=None, required=None, title=""):
    return {"name": name, "title": title or name, "description": description,
            "inputSchema": {"type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False},
            "annotations": {}}


_S = {"type": "string"}
_N = {"type": "number"}
_MONTH = {"type": "string", "description": "YYYY-MM; by default the month just ended"}
_PAYMENT = {"date": _S, "payer": _S, "country": _S, "currency": _S, "amount": _N, "inr_amount": _N, "fira_no": _S, "bank_ref": _S,
            "purpose_code": _S, "bank": _S, "file": {"type": "string", "description": "The bank's document in the project folder"},
            "same_as": {"type": "string", "description": "A recorded payment's id when the owner says it is that one"},
            "separate": {"type": "boolean", "description": "The owner says it is a new payment though it looks like one recorded"}}
TOOLS = [
    _tool("export_setup", "The owner's details for export invoices: legal_name, address, gstin, sac (998314 for software, 998311 for "
          "consulting...), gst_rate (18 for most services), lut_arn with lut_fy (like 2026-27), invoice_prefix, purpose_code (P0802 software, "
          "P0806 consulting...), bank_details (printed on invoices), iec, ad_bank, advance_tax_paid this year. With nothing given it shows "
          "what is saved and what is missing.",
          {"legal_name": _S, "address": _S, "gstin": _S, "sac": _S, "gst_rate": _S, "lut_arn": _S, "lut_fy": _S, "invoice_prefix": _S,
           "purpose_code": _S, "bank_details": _S, "iec": _S, "ad_bank": _S, "advance_tax_paid": _N}, title="Export desk details"),
    _tool("export_invoice", "Make an export invoice: numbered in this year's series, with the LUT words and ARN Rule 46 needs, as a PDF in "
          "the project's 'Export invoices' folder. rate = rupees for one unit of the currency on the invoice date, as the OWNER gives it "
          "(never guess one); rate_source says where it came from. It tells you what is missing instead of making a wrong invoice.",
          {"client": _S, "client_address": _S, "country": _S, "currency": _S, "amount": _N, "rate": _N, "rate_source": _S,
           "description": _S, "sac": _S, "date": {"type": "string", "description": "YYYY-MM-DD; today by default"}},
          ["client", "currency", "amount"], title="Make an export invoice"),
    _tool("export_payment", "Record money received from abroad from the BANK's own document in the project folder (file): the FIRA / e-FIRC, "
          "the bank's credit advice or message, or a statement. It matches it to its invoice(s) (bank charges, several invoices in one "
          "payment and part payments are worked out). A payment told twice (the bank's message, then the FIRA days later) is kept once and "
          "filled in; when it cannot tell, it asks. A client's e-mail or message saying they paid is not the bank's document.",
          _PAYMENT, ["currency", "amount", "date", "file"], title="Record a foreign payment"),
    _tool("export_payment_no_document", "Record a payment the OWNER says reached their bank when there is no bank document for it. The "
          "owner sees it on a card first. A client saying they paid is not this: tell the owner to check their bank instead.",
          {k: v for k, v in _PAYMENT.items() if k != "file"}, ["currency", "amount", "date"], title="Record a payment without a bank document"),
    _tool("export_match", "Say which invoice(s) a recorded payment settles, as the owner says, when export_payment could not tell. The owner "
          "sees it on a card first.",
          {"payment_id": {"type": "string", "description": "The id export_payment or export_list gave, or the FIRA number"},
           "invoices": {"type": "array", "items": _S}}, ["payment_id", "invoices"], title="Match a payment"),
    _tool("export_review", "What needs the owner now, most urgent first: no LUT this year, payments due under RBI rules or the LUT's one-year "
          "limit, payments with no invoice, missing FIRAs, the EDF and advance tax dates. Also what is still unpaid per currency.",
          {}, title="Check the export desk"),
    _tool("export_tax", "This year's income-tax estimate on the presumptive scheme (section 58, was 44ADA): what to set aside so far, what "
          "is safe to spend, and the advance tax date. other_receipts = their receipts in India this year.",
          {"other_receipts": _N}, title="Tax set-aside"),
    _tool("export_gstr1", "Make the GSTR-1 upload file (JSON for the portal's 'Prepare offline' upload) for a month: the desk's export "
          "invoices plus domestic sales from a sales register in the project (B2B, B2C large and small, credit notes, HSN summary, "
          "documents issued). gstin = a client's GSTIN to make the client's file from their register only. columns maps fields "
          "(invoice, date, party, gstin, type, place, taxable, cgst, sgst, igst, total, rate, hsn) to the register's own headers when asked. "
          "hsn = the HSN/SAC code for rows with none in the register.",
          {"month": _MONTH, "sales_file": _S, "gstin": _S, "hsn": _S, "hsn_description": _S, "columns": {"type": "object"}}, title="GSTR-1 file"),
    _tool("export_edf", "The bank's monthly export declaration (EDF) for services, as an Excel draft with every export invoice of the month.",
          {"month": _MONTH}, title="EDF draft"),
    _tool("export_edf_filed", "Note that the owner filed a month's EDF with the bank.", {"month": _MONTH}, ["month"], title="EDF filed"),
    _tool("export_list", "The invoices with what is still open, and the payments with what they settled. binder=true also makes the year's "
          "Excel for the CA.", {"binder": {"type": "boolean"}, "fy": _S}, title="Export invoices and payments"),
    _tool("export_cancel", "Cancel an export invoice that has no payment against it. Its number stays used and shows as cancelled in GSTR-1.",
          {"number": _S}, ["number"], title="Cancel an export invoice"),
]


def approval_mode(name: str) -> str:
    return "prompt" if name in PROMPTED else "approve"


def root() -> Path:
    override = os.environ.get("SMARA_EXPORT_DIR")
    if override:
        return Path(override)
    from .native_profiles import state_path
    return state_path().parent / "export"


def today() -> dt.date:
    fake = os.environ.get(FAKE_TODAY)
    return dt.date.fromisoformat(fake) if fake else dt.date.today()


class Desk:
    """One person's export desk: their details, invoices and payments (the hosted server keeps the same three in Postgres)."""

    def __init__(self, folder: Path | None = None):
        folder = folder or root()
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "desk.sqlite3"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS profile (key TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS invoices (number TEXT PRIMARY KEY, data TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created REAL);
                CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY, data TEXT NOT NULL, dedupe TEXT NOT NULL UNIQUE, created REAL);
            """)

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=15000")
        try:
            yield db
        finally:
            db.close()

    @contextlib.contextmanager
    def change(self):
        """One write at a time (two chats numbering invoices at once get two numbers), all or nothing."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    @staticmethod
    def load(db) -> tuple[dict, list[dict], list[dict]]:
        row = db.execute("SELECT data FROM profile WHERE key='me'").fetchone()
        invoices = [{**json.loads(r["data"]), "status": r["status"]} for r in db.execute("SELECT data, status FROM invoices")]
        invoices.sort(key=lambda i: (i["date"], i["number"]))
        receipts = [{**json.loads(r["data"]), "id": r["id"]} for r in db.execute("SELECT id, data FROM receipts ORDER BY created")]
        receipts.sort(key=lambda r: r["date"])
        return (json.loads(row["data"]) if row else {}), invoices, receipts

    @staticmethod
    def save_profile(db, profile: dict) -> None:
        db.execute("INSERT INTO profile(key, data) VALUES('me', ?) ON CONFLICT(key) DO UPDATE SET data=excluded.data",
                   (json.dumps(profile, ensure_ascii=False),))


# ---------------------------------------------------------------------------------------------------------------- files

def _docs():
    from . import native_docs
    return native_docs


def _page_blocks(blocks: list[dict]) -> list[dict]:
    """export_core's page (the hosted make_document blocks) in the document tools' own blocks."""
    out = []
    for b in blocks:
        kind = b.get("type")
        if kind == "table":
            header = [str(c.get("label") or "") for c in b.get("columns") or []]
            rows = [list(r) for r in b.get("rows") or []]
            if not any(header) and rows:
                header, rows = rows[0], rows[1:]
            if isinstance(b.get("total_row"), list):
                out.append({"type": "table", "header": header, "rows": rows + [list(b["total_row"])], "total_row": True})
            else:
                out.append({"type": "table", "header": header, "rows": rows})
        elif kind in ("keyvalues", "stats"):
            out += [{"type": "paragraph", "text": f"{i.get('label')}: {i.get('value')}"} for i in b.get("items") or []]
        elif kind == "note":
            out.append({"type": "paragraph", "text": str(b.get("text") or ""), "bold": True})
        elif kind == "heading":
            out.append({"type": "heading", "text": str(b.get("text") or ""), "level": 2})
        elif kind in ("paragraph", "signature"):
            out += [{"type": kind, "text": line} for line in str(b.get("text") or "").split("\n") if line.strip()]
    return out


def _xlsx(workspace: str, path: str, sheets: list) -> str:
    made = _docs().call("doc_make_xlsx", {"path": path, "sheets": [{"name": n, "header": h, "rows": r} for n, h, r in sheets]}, workspace)
    return made["path"]


def _write_json(workspace: str, path: str, payload: dict) -> str:
    docs = _docs()
    base = docs._root(workspace)
    target = docs._new_path(base, path, ".json")
    target.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    docs._remember(base, target)
    return target.relative_to(base).as_posix()


# ---------------------------------------------------------------------------------------------------------------- the register

REGISTER = {
    "invoice": ("invoice number", "invoice no", "invoice", "bill number", "bill no", "document number", "voucher number", "voucher no"),
    "date": ("invoice date", "bill date", "document date", "voucher date", "date"),
    "party": ("customer name", "party name", "customer", "party", "buyer", "receiver name", "particulars", "name"),
    "gstin": ("customer gstin", "party gstin", "buyer gstin", "gstin uin", "gstin", "gst number", "gst no"),
    "type": ("supply type", "invoice type", "type", "category"),
    "place": ("place of supply", "pos", "state of supply", "state"),
    "taxable": ("taxable value", "taxable amount", "taxable", "basic amount", "basic value", "assessable value", "basic"),
    "cgst": ("cgst amount", "cgst", "central tax"),
    "sgst": ("sgst amount", "sgst", "utgst", "state tax"),
    "igst": ("igst amount", "igst", "integrated tax"),
    "total": ("invoice value", "invoice amount", "total amount", "bill amount", "total"),
    "rate": ("gst rate", "tax rate", "rate"),
    "hsn": ("hsn sac", "hsn code", "sac code", "hsn", "sac"),
    "against": ("original invoice number", "original invoice no", "original invoice", "against invoice", "reference invoice", "ref invoice", "against"),
}
MONEY_FIELDS = ("taxable", "cgst", "sgst", "igst", "total")


def _norm(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


AVOID = {"invoice": r"date|value|amount|type|total|original|against", "against": r"date|value|amount", "date": r"due", "party": r"gst|state|code|product|item", "place": r"tax",
         "taxable": r"rate|%|percent", "cgst": r"rate|%|percent", "sgst": r"rate|%|percent", "igst": r"rate|%|percent",
         "total": r"tax|rate|%|percent"}


def _find_columns(columns: list[str], given: dict | None) -> dict:
    """Which header holds each field: the owner's own mapping first, then exact names, then names that contain the words."""
    found, used = {}, set()
    for field, header in (given or {}).items():
        if field in REGISTER and header in columns:
            found[field] = header
            used.add(header)
    for exact in (True, False):
        for field, phrases in REGISTER.items():
            if field in found:
                continue
            for phrase in phrases:
                hit = next((c for c in columns if c not in used and (_norm(c) == phrase if exact else
                            re.search(rf"\b{re.escape(phrase)}\b", _norm(c)) and not re.search(AVOID.get(field, "^$"), _norm(c) + " " + c.lower()))), None)
                if hit:
                    found[field] = hit
                    used.add(hit)
                    break
    return found


def read_register(path: Path, given: dict | None = None) -> list[dict]:
    """A sales register's rows, each as export_core.gstr1 reads them. ValueError names what could not be found."""
    from .docs_table import _date, number, read_rows
    columns, rows = read_rows(path)
    cols = _find_columns(columns, given)
    missing = [f for f in ("invoice", "date", "taxable") if f not in cols]
    if missing or not any(f in cols for f in ("cgst", "sgst", "igst")):
        raise ValueError(f"Could not tell which column is {', '.join(missing) or 'the tax (CGST, SGST or IGST)'} in the register. "
                         f"Its columns: {', '.join(columns[:30])}. Ask the owner and call again with columns, like "
                         "{\"invoice\": \"Bill No\", \"taxable\": \"Basic\"}.")
    out = []
    for r in rows:
        inv = str(r.get(cols["invoice"]) or "").strip()
        if not inv or re.match(r"^(grand\s+)?total\b", inv, re.I):
            continue
        when = _date(r.get(cols["date"]))
        item = {"invoice": inv, "date": when.date().isoformat() if when else ""}
        for f in ("party", "gstin", "type", "place", "hsn", "against"):
            item[f] = str(r.get(cols[f]) or "").strip() if f in cols else ""
        item["place"] = _state(item["place"])
        for f in MONEY_FIELDS + ("rate",):
            v = number(r.get(cols[f])) if f in cols else None
            item[f] = str(v) if v is not None else ("0" if f in ("cgst", "sgst", "igst") else None)
        out.append(item)
    return out


STATES = {"jammu and kashmir": "01", "himachal pradesh": "02", "punjab": "03", "chandigarh": "04", "uttarakhand": "05", "haryana": "06",
          "delhi": "07", "rajasthan": "08", "uttar pradesh": "09", "bihar": "10", "sikkim": "11", "arunachal pradesh": "12", "nagaland": "13",
          "manipur": "14", "mizoram": "15", "tripura": "16", "meghalaya": "17", "assam": "18", "west bengal": "19", "jharkhand": "20",
          "odisha": "21", "chhattisgarh": "22", "madhya pradesh": "23", "gujarat": "24", "dadra and nagar haveli and daman and diu": "26",
          "maharashtra": "27", "karnataka": "29", "goa": "30", "lakshadweep": "31", "kerala": "32", "tamil nadu": "33", "puducherry": "34",
          "andaman and nicobar islands": "35", "telangana": "36", "andhra pradesh": "37", "ladakh": "38"}


def _state(value: str) -> str:
    m = re.match(r"^(\d{2})\b", value or "")
    if m:
        return m.group(1)
    return STATES.get(_norm(str(value).replace("&", " and ")), "")


# ---------------------------------------------------------------------------------------------------------------- the tools

def call(name: str, args: dict, workspace: str, desk: Desk | None = None) -> dict:
    if not isinstance(args, dict):
        raise ValueError("Invalid arguments")
    desk = desk or Desk()
    day = today()
    if name == "export_payment_no_document":
        name, args = "export_payment", {k: v for k, v in args.items() if k != "file"}    # the owner said yes on its card
    elif name == "export_payment" and not args.get("file"):
        raise ValueError("file is the bank's document (FIRA, e-FIRC or credit advice) in the project folder. With none, use "
                         "export_payment_no_document only when the OWNER says the money reached their bank; a client saying so is not that.")
    if name in ("export_setup", "export_invoice", "export_payment", "export_match", "export_edf_filed", "export_cancel"):
        if name == "export_payment" and args.get("file"):
            docs = _docs()
            base = docs._root(workspace)
            args = {**args, "file": docs._inside(base, str(args["file"]), True).relative_to(base).as_posix()}
        with desk.change() as db:
            profile, invoices, receipts = desk.load(db)
            out = _change(name, args, db, desk, profile, invoices, receipts, day)
        if name == "export_invoice" and "record" in out:
            return _invoice_pdf(workspace, profile, out["record"])
        return out
    with desk.connect() as db:
        profile, invoices, receipts = desk.load(db)
    if name == "export_review":
        lines = X.open_lines(invoices, receipts)
        return {"needs_owner": X.review(profile, invoices, receipts, day), "unpaid": X.unpaid_totals(lines), "invoices": len(lines),
                "payments": len(receipts), "setup_missing": X.missing_setup(profile, day),
                "checked_rules": f"{', '.join(X.SOURCES)}; as checked on {X.CHECKED}",
                "next": "Tell the owner only what needs them, most urgent first, in a few short lines, with the dates and amounts as given."}
    if name == "export_tax":
        return {**X.tax_estimate(profile, receipts, day, args.get("other_receipts") or 0),
                "next": "Give the set-aside and safe-to-spend figures as they are, with the basis in one line; it is an estimate and their CA files."}
    if name == "export_list":
        pays = [{"id": r["id"], "date": r["date"], "payer": r.get("payer", ""), "currency": r["currency"], "amount": r["amount"],
                 "fira": r.get("fira_no", ""), "for": ", ".join(a["invoice"] for a in r.get("allocations") or []) or "not matched"} for r in receipts]
        out = {"invoices": X.open_lines(invoices, receipts)[-60:], "payments": pays[-60:]}
        if args.get("binder"):
            fy = str(args.get("fy") or X.fy_of(day))
            out["binder"] = _xlsx(workspace, f"Export desk/Export desk FY {fy}", X.binder_sheets(profile, invoices, receipts, fy, day))
        return out
    if name == "export_edf":
        month = X.month_arg(args.get("month"), day)
        e = X.edf_rows(profile, invoices, month)
        if not e["rows"]:
            return {"month": month, "rows": 0, "note": "No export invoices in that month: no EDF is needed for it."}
        about = [["Exporter", e["exporter"]["name"]], ["GSTIN", e["exporter"]["gstin"]], ["IEC", e["exporter"]["iec"] or "-"],
                 ["AD bank", e["exporter"]["bank"] or "-"], ["File with the bank by", e["due_by"]],
                 ["Note", "Draft with the details the bank's EDF for services asks for; copy them into your bank's own form."]]
        path = _xlsx(workspace, f"Export desk/EDF {month}", [("EDF", e["header"], e["rows"]), ("Exporter", ["Item", "Value"], about)])
        return {"month": month, "rows": len(e["rows"]), "due_by": e["due_by"], "missing": e["missing"], "path": path,
                "next": "Tell the owner the draft's path, the date to file it with their bank by, and ask for anything in missing. When they "
                        "say it is filed, call export_edf_filed."}
    if name == "export_gstr1":
        return _gstr1(workspace, profile, invoices, args, day)
    raise ValueError("Unknown export desk tool")


def _change(name, args, db, desk, profile, invoices, receipts, day) -> dict:
    if name == "export_setup":
        new, changed = X.apply_setup(profile, args, day)
        if not changed:
            return {"profile": {k: profile.get(k) for k in X.SETUP_FIELDS if profile.get(k)}, "luts": profile.get("luts") or [],
                    "missing": X.missing_setup(profile, day)}
        desk.save_profile(db, new)
        missing = X.missing_setup(new, day)
        return {"saved": changed, "missing": missing, "next": X.setup_next(missing)}
    if name == "export_invoice":
        when = X.parse_day(args.get("date")) or day
        asks = X.invoice_problems(profile, args)
        if asks:
            return {"cannot_make_yet": asks, "next": "Ask the owner for these in ONE message, then call again. Never fill them in yourself."}
        fy = X.fy_of(when)
        if when < day and any(i["date"] > when.isoformat() and i["fy"] == fy for i in invoices):
            raise ValueError(f"An invoice dated after {when:%d %b %Y} already exists in this series: a back-dated invoice breaks the order "
                             "Rule 46 needs. Ask whether today's date is right.")
        number = X.next_number(profile.get("invoice_prefix") or "EXP", fy, [i["number"] for i in invoices])
        rec = X.invoice_record(profile, args, number, when)
        if str(args.get("rate_source") or "").strip():
            rec["rate_source"] = str(args["rate_source"])[:120]
        db.execute("INSERT INTO invoices(number, data, created) VALUES(?, ?, ?)", (number, json.dumps(rec, ensure_ascii=False), dt.datetime.now().timestamp()))
        return {"record": rec}
    if name == "export_payment":
        given = dict(args)
        if args.get("file"):
            given["file_ref"] = str(args["file"])
        rec, asks = X.receipt_record(given, day)
        if asks:
            return {"cannot_record_yet": asks, "next": "Read them from the FIRA / bank message, or ask; never guess."}
        dedupe = rec.pop("dedupe")
        placed = X.place_receipt(rec, receipts, str(args.get("same_as") or ""), bool(args.get("separate")))
        if placed["kind"] == "fill":
            db.execute("UPDATE receipts SET data=? WHERE id=?", (json.dumps(placed["data"], ensure_ascii=False), placed["kept"]["id"]))
        if placed["kind"] != "new":
            return X.place_reply(placed, lambda r: r["id"])
        if args.get("separate") or db.execute("SELECT 1 FROM receipts WHERE dedupe=?", (dedupe,)).fetchone():
            dedupe += "|" + uuid.uuid4().hex[:6]           # told apart by the owner: kept as its own payment
        m = X.match(rec, invoices, receipts)
        rec["allocations"] = m["allocations"]
        if m.get("charges") and Decimal(m["charges"]) > 0:
            rec["charges"] = m["charges"]
        identity = uuid.uuid4().hex[:8]
        db.execute("INSERT INTO receipts(id, data, dedupe, created) VALUES(?, ?, ?, ?)",
                   (identity, json.dumps(rec, ensure_ascii=False), dedupe, dt.datetime.now().timestamp()))
        return {"recorded": True, "id": identity, **X.receipt_reply(rec, m)}
    if name == "export_match":
        key = str(args.get("payment_id") or "").strip().lower()
        r = next((x for x in receipts if key and (x["id"] == key or key in (x.get("fira_no", "").lower(), x.get("bank_ref", "").lower()))), None)
        if r is None:
            raise ValueError("payment_id is the id (or FIRA number) of a recorded payment; export_list shows them")
        numbers = [str(n) for n in args.get("invoices") or []]
        chosen = [i for i in invoices if i["number"] in numbers and i.get("status") != "cancelled"]
        if not chosen or len(chosen) != len(numbers):
            raise ValueError(f"Unknown or cancelled invoice among {numbers}")
        allocations, left = X.manual_allocations(r, chosen, [x for x in receipts if x["id"] != r["id"]])
        data = {k: v for k, v in r.items() if k != "id"}
        data["allocations"] = allocations
        db.execute("UPDATE receipts SET data=? WHERE id=?", (json.dumps(data, ensure_ascii=False), r["id"]))
        return {"matched": allocations, "left_over": str(left) if left > 0 else "0"}
    if name == "export_edf_filed":
        month = X.month_arg(args.get("month"), day)
        desk.save_profile(db, {**profile, "edf_filed": sorted(set(profile.get("edf_filed") or []) | {month})})
        return {"saved": True, "edf_filed": month}
    if name == "export_cancel":
        number = str(args.get("number") or "")
        if not any(i["number"] == number for i in invoices):
            raise ValueError(f"No invoice {number!r}; the latest: {', '.join(i['number'] for i in invoices[-5:])}")
        if any(a.get("invoice") == number for r in receipts for a in r.get("allocations") or []):
            raise ValueError("A payment is matched to this invoice: it cannot be cancelled")
        db.execute("UPDATE invoices SET status='cancelled' WHERE number=?", (number,))
        return {"cancelled": number, "note": "The number stays used (Rule 46): it shows as cancelled in GSTR-1 table 13."}
    raise ValueError("Unknown export desk tool")


def _invoice_pdf(workspace: str, profile: dict, rec: dict) -> dict:
    summary = {k: rec[k] for k in ("number", "date", "client", "currency", "amount", "rate", "inr_value", "under_lut", "realise_by")}
    try:
        made = _docs().call("doc_make_pdf", {"path": "Export invoices/" + rec["number"].replace("/", "-"), "title": "Tax Invoice (Export of Services)",
                                             "subtitle": f"{rec['number']} | {rec['client']}", "style": "invoice",
                                             "blocks": _page_blocks(X.invoice_blocks(profile, rec))}, workspace)
    except Exception as error:  # noqa: BLE001 - the invoice is kept and numbered; only its PDF failed
        return {"invoice": summary, "saved": True, "pdf_error": str(error)[:300],
                "next": "The invoice is saved and numbered; say the PDF failed and offer to make it again from export_list."}
    warn = "" if rec["under_lut"] else (f" No LUT is saved for FY {rec['fy']}: the invoice shows IGST at {rec['gst_rate']}%. If they have an "
                                        "LUT, save its ARN with export_setup, cancel this invoice and make it again.")
    return {"invoice": summary, "path": made["path"],
            "next": (f"Tell the owner invoice {rec['number']} is made (Rs {X.rs(rec['inr_value'])} at Rs {rec['rate']}) at {made['path']}, ready "
                     f"to send to the client, and that the payment is due under RBI rules by {dt.date.fromisoformat(rec['realise_by']):%d %b %Y}." + warn)}


def _gstr1(workspace: str, profile: dict, invoices: list[dict], args: dict, day: dt.date) -> dict:
    month = X.month_arg(args.get("month"), day)
    period = month[5:7] + month[:4]
    sales = []
    if args.get("sales_file"):
        docs = _docs()
        sales = read_register(docs._inside(docs._root(workspace), str(args["sales_file"]), True),
                              args.get("columns") if isinstance(args.get("columns"), dict) else None)
    gstin = str(args.get("gstin") or profile.get("gstin") or "").upper().replace(" ", "")
    own = gstin == str(profile.get("gstin") or "")          # a client's file never carries the desk's own export invoices
    r = X.gstr1(gstin, period, invoices if own else [], sales, hsn=str(args.get("hsn") or (profile.get("sac") if own else "") or ""),
                desc=str(args.get("hsn_description") or ""))
    if r["problems"]:
        return {"problems": r["problems"], "summary": r.get("summary"), "next": "Nothing was made: tell the owner what must be fixed first."}
    if not any(k in r["json"] for k in ("exp", "b2b", "b2cl", "b2cs", "cdnr", "cdnur")):
        return {"summary": r["summary"], "note": f"No sales or exports in {r['summary']['period']}: a nil GSTR-1 is filed on the portal itself."}
    path = _write_json(workspace, f"GST/GSTR1_{r['json']['gstin']}_{period}", r["json"])
    return {"summary": r["summary"], "path": path,
            "next": ("Give the totals as they are and the file's path. To use it: on the GST portal open GSTR-1 for the month, choose "
                     "'Prepare offline', upload this file, check the portal's summary against these totals, then file with their own login. "
                     "Smara never files.")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default="")
    args = parser.parse_args(argv)
    for stream in (sys.stdin, sys.stdout):   # frozen Python can pick a Windows codepage; ₹ and Hindi text must survive
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    initialized = False
    for line in sys.stdin:
        identity = None
        try:
            if len(line) > MAX_BYTES:
                raise ValueError("Oversized request")
            request = json.loads(line)
            identity = request.get("id")
            if identity is None:
                continue
            if request.get("jsonrpc") != "2.0":
                raise ValueError("Invalid protocol")
            method = request.get("method")
            if method == "initialize":
                initialized = True
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "smara-export", "version": "1"}}
            elif method == "ping":
                result = {}
            elif not initialized:
                raise ValueError("Initialize first")
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = request.get("params") or {}
                try:
                    out = call(str(params.get("name")), params.get("arguments") or {}, args.workspace)
                    result = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, default=str)}], "isError": False}
                except Exception as error:  # noqa: BLE001 - one plain line back to the model, never a trace
                    message = str(error) if isinstance(error, ValueError) else type(error).__name__
                    result = {"content": [{"type": "text", "text": "Export desk refused: " + re.sub(r"\s+", " ", message)[:500]}], "isError": True}
            else:
                raise ValueError("Unknown method")
            reply = {"jsonrpc": "2.0", "id": identity, "result": result}
        except (ValueError, TypeError, KeyError):
            reply = {"jsonrpc": "2.0", "id": identity, "error": {"code": -32600, "message": "Invalid request"}}
        print(json.dumps(reply, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
