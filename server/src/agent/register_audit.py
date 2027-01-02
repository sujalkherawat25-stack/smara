"""Audit of a GST sales (or purchase) register in one call: the mistakes an accountant looks for, listed invoice by invoice.

  wrong tax head    a supply inside the shop's own state charged IGST, or a supply to another state charged CGST/SGST
  total mismatch    invoice value is not taxable value + the taxes
  entered twice     the same invoice line repeated exactly (invoice number, date, party and every amount)
  GSTIN             a B2B invoice with no GSTIN, or a GSTIN that fails the format and checksum test
  rate              tax does not match the GST rate on the row (or, with no rate column, is not a standard slab)

Credit notes (negative amounts) are checked like any other row and are not errors in themselves. Nothing in the file is changed. It
reads one sheet; the owner's own state is taken from the rows that carry CGST/SGST unless it is given.
"""
import re
from collections import Counter
from decimal import Decimal

from src.agent import ca_reports
from src.box.gstin import check_gstin_status
from src.agent import tables

LIST_CAP = 6
STATES = {"jammu and kashmir": "01", "himachal pradesh": "02", "punjab": "03", "chandigarh": "04", "uttarakhand": "05", "haryana": "06", "delhi": "07",
          "rajasthan": "08", "uttar pradesh": "09", "bihar": "10", "sikkim": "11", "arunachal pradesh": "12", "nagaland": "13", "manipur": "14",
          "mizoram": "15", "tripura": "16", "meghalaya": "17", "assam": "18", "west bengal": "19", "jharkhand": "20", "odisha": "21", "chhattisgarh": "22",
          "madhya pradesh": "23", "gujarat": "24", "daman and diu": "25", "dadra and nagar haveli": "26", "maharashtra": "27", "karnataka": "29", "goa": "30",
          "lakshadweep": "31", "kerala": "32", "tamil nadu": "33", "puducherry": "34", "andaman and nicobar islands": "35", "telangana": "36",
          "andhra pradesh": "37", "ladakh": "38"}
SLABS = (0, 0.1, 0.25, 1, 1.5, 3, 5, 6, 7.5, 12, 18, 28, 40)
F = tables.Field
NO_RATE = ("percent", "rate")
SCHEMA = tables.Schema(what="GST register", key=("invoice",), need_any=(("cgst", "sgst", "igst"),), fields=(
    F("invoice", "id", ("invoice", "invoice number", "bill", "bill number", "document number", "voucher number"), required=True, label="the invoice number"),
    F("date", "date", ("invoice date", "date", "bill date", "document date", "voucher date|0.9"), avoid=("due",), label="the invoice date"),
    F("party", "text", ("customer name", "customer", "party", "party name", "buyer", "name of customer", "receiver name", "particulars", "name",
                        "account", "supplier name|0.9", "supplier|0.9"), label="the customer"),
    F("gstin", "gstin", ("gstin", "customer gstin", "gst number", "party gstin", "gst identification number", "buyer gstin", "recipient gstin",
                         "gstin uin"), label="the customer GSTIN"),
    F("type", "flag", ("type", "supply type", "invoice type", "b2b b2c", "category", "gst treatment"), label="the B2B/B2C type"),
    F("place", "text", ("place of supply", "pos", "state", "place", "state of supply", "destination"), label="the place of supply"),
    F("taxable", "money", ("taxable", "taxable value", "taxable amount", "basic amount", "basic value", "basic", "assessable value", "sub total"),
      required=True, avoid=NO_RATE, label="the taxable value"),
    F("cgst", "money", ("cgst", "central tax", "central"), avoid=NO_RATE, label="CGST"),
    F("sgst", "money", ("sgst", "utgst", "state tax", "state ut tax"), avoid=NO_RATE, label="SGST"),
    F("igst", "money", ("igst", "integrated tax", "integrated"), avoid=NO_RATE, label="IGST"),
    F("total", "money", ("invoice value", "total", "invoice amount", "total amount", "gross total", "bill amount", "bill value", "net amount|0.9"),
      avoid=NO_RATE + ("tax", "taxable"), label="the invoice value"),
    F("rate", "rate", ("gst rate", "rate", "tax rate", "gst percent", "tax percent", "percent", "rate percent"), label="the GST rate"),
    F("hsn", "id", ("hsn", "hsn code", "hsn sac", "sac", "sac code", "hsn sac code"), label="the HSN/SAC code"),
    F("against", "id", ("original invoice number", "original invoice", "against invoice", "reference invoice"), label="the invoice a note is against"),
))


def _state_code(v) -> str:
    s = str(v or "").strip().lower()
    m = re.match(r"^(\d{2})\b", s)
    if m:
        return m.group(1)
    s = re.sub(r"[^a-z ]", " ", s.replace("&", " and "))
    s = re.sub(r"\s+", " ", s).strip()
    return STATES.get(s, "")


def parse_file(filename: str, data: bytes, columns: dict | None = None) -> dict:
    t = tables.read(filename, data, SCHEMA, columns)
    if t.blocking:
        return {**t.ask(), "error": " ".join(t.blocking)}
    out = []
    for x in t.rows:
        if re.match(r"^\s*(grand\s+)?total\b", x["invoice"], re.I):
            continue
        out.append({"row": x["_row"], "invoice": x["invoice"], "date": x["date"].isoformat() if x["date"] else "", "party": x["party"],
                    "gstin": x["gstin"], "type": x["type"].upper(), "place": _state_code(x["place"]), "place_text": x["place"],
                    "taxable": x["taxable"] or 0, "cgst": x["cgst"] or 0, "sgst": x["sgst"] or 0, "igst": x["igst"] or 0,
                    "total": (x["total"] or 0) if t.has("total") else None, "rate": x["rate"] if t.has("rate") else None,
                    "hsn": x["hsn"] if t.has("hsn") else "", "against": x["against"] if t.has("against") else ""})
    return {"rows": out, "cols": set(t.cols), "sheet": t.sheet, "filename": filename, "read": t.describe(), "brief": t.brief(), "notes": list(t.notes)}


def in_rupees(rows: list[dict]) -> list[dict]:
    """parse_file's rows with their amounts in rupees, as the GST return's rules (exporter.gstr1) take them; parse_file keeps paise."""
    return [{**r, **{k: None if r[k] is None else Decimal(r[k]) / 100 for k in ("taxable", "cgst", "sgst", "igst", "total")}} for r in rows]


def audit(rows: list[dict], cols: set, own_state: str = "") -> dict:
    own = _state_code(own_state)
    if not own:
        c = Counter(r["place"] for r in rows if r["place"] and (r["cgst"] or r["sgst"]))
        own = c.most_common(1)[0][0] if c else ""
    found: dict[str, list] = {k: [] for k in ("wrong_head", "total_mismatch", "entered_twice", "b2b_missing_gstin", "invalid_gstin", "rate_mismatch")}
    seen = set()
    rp = lambda p: round(p / 100, 2)
    for r in rows:
        tax = r["cgst"] + r["sgst"] + r["igst"]
        key = (re.sub(r"\s", "", r["invoice"].upper()), r["date"], tables.key(r["party"]), r["taxable"], r["cgst"], r["sgst"], r["igst"], r["total"])
        if key in seen:
            found["entered_twice"].append((r, "the same line again"))
            continue
        seen.add(key)
        if own and r["place"]:
            if r["place"] == own and r["igst"]:
                found["wrong_head"].append((r, f"supply inside {r['place_text'] or own} charged IGST {rp(r['igst'])}; it should be CGST + SGST"))
            elif r["place"] != own and (r["cgst"] or r["sgst"]):
                found["wrong_head"].append((r, f"supply to {r['place_text'] or r['place']} charged CGST/SGST {rp(r['cgst'] + r['sgst'])}; it should be IGST"))
        if r["total"] is not None and abs(r["total"] - (r["taxable"] + tax)) > 100:
            found["total_mismatch"].append((r, f"invoice value {rp(r['total'])} but taxable + tax = {rp(r['taxable'] + tax)}"))
        if "type" in cols and r["type"].startswith("B2B"):
            if not r["gstin"]:
                found["b2b_missing_gstin"].append((r, "B2B invoice with no customer GSTIN"))
            elif not check_gstin_status(r["gstin"]).get("valid"):
                found["invalid_gstin"].append((r, f"GSTIN {r['gstin']}: {check_gstin_status(r['gstin']).get('reason', 'invalid')}"))
        elif "type" not in cols and r["gstin"] and not check_gstin_status(r["gstin"]).get("valid"):
            found["invalid_gstin"].append((r, f"GSTIN {r['gstin']}: {check_gstin_status(r['gstin']).get('reason', 'invalid')}"))
        if r["taxable"]:
            if r["rate"] is not None:
                if abs(abs(tax) - abs(r["taxable"]) * r["rate"] / 100) > 100:
                    found["rate_mismatch"].append((r, f"tax {rp(tax)} on {rp(r['taxable'])} is {round(abs(tax) / abs(r['taxable']) * 100, 2)}%, the row says {r['rate']}%"))
            elif tax and min(abs(abs(tax) / abs(r["taxable"]) * 100 - s) for s in SLABS) > 0.2:
                found["rate_mismatch"].append((r, f"tax is {round(abs(tax) / abs(r['taxable']) * 100, 2)}% of the taxable value, not a standard GST rate"))
    counts = {k: len(v) for k, v in found.items()}
    doubt = [f"{TITLES[k]}: {n} of {len(rows)} rows. A check failing on most rows usually means a column was read wrongly, not that most invoices are wrong."
             for k, n in counts.items() if len(rows) >= 10 and n / len(rows) > 0.5]
    return {"own_state_code": own, "rows_checked": len(rows), "found": found, "counts": counts, "doubt": doubt}


TITLES = {"wrong_head": "Wrong tax head (IGST vs CGST+SGST)", "total_mismatch": "Invoice value does not match taxable + tax", "entered_twice": "Entered twice",
          "b2b_missing_gstin": "B2B invoice without a GSTIN", "invalid_gstin": "Invalid GSTIN", "rate_mismatch": "Tax does not match the rate"}


def summary_lines(a: dict) -> list[str]:
    c = a["counts"]
    total = sum(c.values())
    L = [f"Checked {a['rows_checked']} invoice rows: {total} problem entries." + (f" Own state taken as code {a['own_state_code']}." if a["own_state_code"] else " Own state could not be told, so the tax-head check was skipped.")]
    for k, title in TITLES.items():
        if c[k]:
            ex = ", ".join(r["invoice"] for r, _ in a["found"][k][:LIST_CAP])
            L.append(f"{title}: {c[k]} (e.g. {ex}{' ...' if c[k] > LIST_CAP else ''}).")
    if not total:
        L.append("No problems found by these checks.")
    L.append("Credit notes (negative amounts) are checked like other rows and are not treated as errors.")
    return L


def excel_sheets(a: dict) -> list:
    rows = [[TITLES[k], r["invoice"], r["date"], r["party"], d] for k, lst in a["found"].items() for r, d in lst]
    return [("Problems", ["Problem", "Invoice", "Date", "Customer", "Detail"], rows),
            ("Summary", ["Check", "Count"], [[TITLES[k], n] for k, n in a["counts"].items()] + [["Rows checked", a["rows_checked"]]])]


async def audit_gst_register(app, ctx, args: dict) -> dict:
    from src.agent import actions
    ref = args.get("file_ref")
    if not isinstance(ref, str) or not ref:
        return {"error": "give file_ref: the sales (or purchase) register as Excel or CSV"}
    data, _, name = await actions._fetch(app, ref, ctx)
    p = parse_file(name, data, args.get("columns") if isinstance(args.get("columns"), dict) else None)
    if "question" in p:
        return {**p, "how_to_answer": "after the owner answers, call audit_gst_register again with columns={field: column}"}
    a = audit(p["rows"], p["cols"], str(args.get("own_state") or ""))
    if a["doubt"] and not args.get("owner_confirmed"):
        return {"question": " ".join(a["doubt"]), "read": p["read"],
                "next": ("Do NOT report these figures. Tell the owner in one short message how the file was read (the columns used) and ask whether a "
                         "column is wrong. Call again with columns={...}, or with owner_confirmed=true if they say the file is right.")}
    res = {"summary_lines": summary_lines(a) + [f"Please note: {n}" for n in p["notes"][:3]], "counts": a["counts"], "rows_checked": a["rows_checked"],
           "own_state_code": a["own_state_code"], "file": name, "how_the_file_was_read": p["brief"],
           **{k: [{"invoice": r["invoice"], "detail": d} for r, d in v] for k, v in a["found"].items()}}
    if args.get("report", True):
        blocks = [{"type": "stats", "items": [{"label": TITLES[k][:22], "value": str(n), "tone": "bad" if n else "good"} for k, n in a["counts"].items()]}]
        rows = [[TITLES[k], r["invoice"], r["date"], r["party"][:26], d[:60]] for k, v in a["found"].items() for r, d in v][:60]
        if rows:
            blocks.append({"type": "table", "caption": "Problem entries", "columns": [{"label": c} for c in ("Problem", "Invoice", "Date", "Customer", "Detail")], "rows": rows})
        blocks.append({"type": "note", "text": "Prepared for the owner and the CA to review; nothing in the register was changed."})
        out = await ca_reports.deliver(app, ctx, title="GST register audit", subtitle=name, blocks=blocks, xl_name="Register_audit.xlsx", sheets=excel_sheets(a),
                                       caption="GST register audit: the problem entries only", send=bool(args.get("send", True)), resend=bool(args.get("resend")))
        res.update(ca_reports.sent_fields(out))
    res["next"] = ("Tell the owner the result in their language using summary_lines (the lists are final: quote them, never recheck them with code). "
                   + ("The PDF and an Excel with the problem entries only have already been sent. " if res.get("files_sent_to_owner") else "")
                   + "Say what each check means in one line and that nothing in their file was changed.")
    return ca_reports.compact(res, ("summary_lines", "next", "files_sent_to_owner", "files_not_sent", "counts", "rows_checked", "own_state_code"), cap=8)
