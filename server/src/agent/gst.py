"""GST purchase reconciliation in one call: the owner's purchase register against the GSTR-2B statement.

The agent used to do this with free-form code: dozens of steps to find the header row of each file, match the rows, and build a
report, taking 1 to 6 minutes and sometimes not finishing. `gst_reconcile` does it deterministically and returns the answer.

  match on   supplier GSTIN (or, when the books have none, the supplier's name) + invoice number with spaces, punctuation and
             leading zeros removed. Never on name alone for rows that have a GSTIN.
  matched    taxable value and total tax each within Rs 1.
  classes    matched, amount mismatch, in books but not in 2B (the ITC at risk), in 2B but not in books.
  never      auto-matches an invoice whose number differs: those are listed as possible matches for a person to confirm.
  also       the same invoice entered twice with the same figures is a double booking (counted once, the extra is listed); the
             GSTR-2B's own "ITC Availability" column is honoured; a narration that looks like blocked credit under section 17(5)
             (motor car repairs, gifts, food, club fees...) is listed for the CA, never claimed silently; and the ITC that can be
             claimed this month is worked out from what is left.

It reads files; it changes nothing and sends nothing. The PDF report is made with the normal document engine.
"""
import re
from collections import defaultdict

from src.agent.money import inr
from src.agent import tables
from src.ingest.sheet_mapper import _norm, read_named_tables

TOLERANCE = 100                 # paise: Rs 1 of rounding
LIST_CAP = 15                   # rows per class in the answer; the PDF carries up to 40
PDF_CAP = 40

F = tables.Field
NO_RATE = ("percent", "rate")
SCHEMA = tables.Schema(what="purchase register or GSTR-2B", key=("invoice",), need_any=(("taxable", "total", "igst", "cgst", "tax"),),
                       prefer_sheet=r"^b2b$", fields=(
    F("gstin", "gstin", ("gstin", "gst number", "gst identification number", "gst registration number", "supplier gstin", "gstin uin"),
      label="the supplier's GSTIN"),
    F("name", "text", ("name", "supplier", "supplier name", "party", "party name", "vendor", "vendor name", "trade name", "legal name",
                       "trade legal name", "particulars", "account", "ledger|0.9"), label="the supplier name"),
    F("invoice", "id", ("invoice", "invoice number", "bill", "bill number", "supplier invoice number", "supplier bill number", "document number",
                        "reference number|0.85", "reference|0.8", "voucher reference number"), required=True, label="the invoice number"),
    F("date", "date", ("invoice date", "bill date", "supplier invoice date", "document date", "date|0.85"),
      avoid=("due", "entry", "voucher", "posting", "irn", "filing", "period"), label="the invoice date"),
    F("taxable", "money", ("taxable", "taxable value", "taxable amount", "basic amount", "basic value", "assessable value", "sub total",
                           "value of supply|0.9"), avoid=NO_RATE, label="the taxable value"),
    F("igst", "money", ("igst", "integrated tax", "integrated"), avoid=NO_RATE, label="IGST"),
    F("cgst", "money", ("cgst", "central tax", "central"), avoid=NO_RATE, label="CGST"),
    F("sgst", "money", ("sgst", "utgst", "state tax", "state ut tax"), avoid=NO_RATE, label="SGST"),
    F("cess", "money", ("cess",), avoid=NO_RATE, label="cess"),
    F("tax", "money", ("tax amount", "gst amount", "total tax", "tax", "gst|0.8"), avoid=NO_RATE + ("taxable", "igst", "cgst", "sgst", "cess",
                                                                                                    "integrated", "central", "state"),
      label="the total tax"),
    F("total", "money", ("total", "invoice value", "invoice amount", "bill amount", "bill value", "gross total", "total amount", "total value",
                         "net amount|0.9", "grand total"), avoid=NO_RATE + ("tax", "taxable"), label="the invoice value"),
    F("narration", "text", ("narration", "remarks", "description", "notes", "nature of expense", "expense head", "ledger name", "item description",
                            "purpose", "nature", "item"), label="the narration"),
    F("itc", "flag", ("itc availability", "itc available", "eligible for itc", "itc eligibility", "itc eligible", "itc status", "itc"),
      label="ITC availability"),
    F("reason", "text", ("reason",), label="the reason"),
))

# Section 17(5) heads an accountant would look at again. This is a reading of the NARRATION only: some uses are allowed (a vehicle
# used to carry goods, food for a food business...), so these are listed for the CA to decide, not decided here.
BLOCKED_HEADS = (
    ("motor vehicle", r"(motor\s*car|\bcar\b|vehicle|two[- ]wheeler|scooter).{0,40}(repair|maintenance|servic|insurance|fuel|petrol|diesel|purchase)"
                      r"|(repair|maintenance|servic|insurance|fuel|petrol|diesel).{0,40}(motor\s*car|\bcar\b|vehicle)"),
    ("rent-a-cab", r"cab\s*hire|rent[- ]a[- ]cab|taxi|cab\s*service"),
    ("food, beverages, catering", r"canteen|food|beverage|catering|restaurant|meals?\b|snacks|lunch|dinner"),
    ("gifts, free samples", r"gift|hamper|free\s*samples?"),
    ("club, health or fitness", r"\bclub\b|membership|gym\b|fitness|health\s*club|beauty|salon|cosmetic|spa\b"),
    ("life or health insurance", r"life\s*insurance|health\s*insurance|mediclaim"),
    ("personal use", r"personal\s*(use|consumption)|for\s*(home|residence)|director'?s?\s*(home|residence|personal)"),
    ("employee travel benefit", r"home\s*travel|leave\s*travel|\bltc\b"),
    ("construction of immovable property", r"construction\s*of\s*(building|office|factory|plant)|civil\s*work"),
)


def blocked_head(narration: str) -> str:
    n = str(narration or "").lower()
    return next((name for name, pat in BLOCKED_HEADS if re.search(pat, n)), "")


def not_available(flag: str) -> bool:
    return str(flag or "").strip().lower() in ("no", "n", "not available", "ineligible", "not eligible", "na", "n/a")


def _inv_key(s) -> str:
    s = re.sub(r"[^A-Z0-9]", "", str(s or "").upper())
    return re.sub(r"(?<=[A-Z])0+(?=\d)|^0+(?=\d)", "", s)


def _gstin(s) -> str:
    g = re.sub(r"\s", "", str(s or "")).upper()
    return g if re.fullmatch(r"[0-9A-Z]{15}", g) else ""


def _name_key(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


SPLIT = ("igst", "cgst", "sgst", "cess")


def parse_file(filename: str, data: bytes, columns: dict | None = None) -> dict:
    """{rows, sheet, filename, skipped, read, notes} or, when the file cannot be read with confidence, the question to ask the owner
    ({question, error, understood_columns, columns_in_file, next}). Each row: supplier, gstin, invoice (as written), inv (its key), date,
    taxable, tax (paise)."""
    t = tables.read(filename, data, SCHEMA, columns)
    if t.blocking:
        return {**t.ask(), "error": " ".join(t.blocking)}
    split = [f for f in SPLIT if t.has(f)]
    derived = not split and not t.has("tax") and t.has("taxable", "total")
    if not split and not t.has("tax") and not derived:
        return {**t.ask(f"In {filename} I could not find the tax: no IGST, CGST or SGST column and no tax amount column."), "error": "no tax column"}
    rows = []
    for x in t.rows:
        if split:
            tax = sum(x[f] or 0 for f in split)
        elif t.has("tax"):
            tax = x["tax"] or 0
        else:
            tax = (x["total"] or 0) - (x["taxable"] or 0)
        taxable = x["taxable"] if x["taxable"] is not None else ((x["total"] or 0) - tax if x["total"] is not None else 0)
        rows.append({"supplier": x["name"], "gstin": _gstin(x["gstin"]), "invoice": x["invoice"], "inv": _inv_key(x["invoice"]),
                     "date": x["date"].isoformat() if x["date"] else "", "taxable": taxable, "tax": tax, "total": x["total"],
                     "narration": x["narration"], "itc": x["itc"], "reason": x["reason"], "row": x["_row"]})
    notes = list(t.notes)
    if derived:
        notes.append(f"{filename} has no tax columns, so the tax was taken as invoice value minus taxable value.")
    # Self-checks: a column read wrongly shows up as figures that cannot be right; ask rather than report them.
    with_total = [r for r in rows if r["total"] is not None and not derived]
    if len(with_total) >= 5 and tables.share(with_total, lambda r: abs(r["taxable"] + r["tax"] - r["total"]) <= max(TOLERANCE, abs(r["total"]) // 100)) < 0.5:
        bad = next(r for r in with_total if abs(r["taxable"] + r["tax"] - r["total"]) > max(TOLERANCE, abs(r["total"]) // 100))
        return {**t.ask(f"In {filename}, taxable value + tax does not add up to the invoice value on most rows (row {bad['row']}: "
                        f"{bad['taxable'] / 100:,.2f} + {bad['tax'] / 100:,.2f} is not {bad['total'] / 100:,.2f}), so I may have read a column wrongly. "
                        f"I read: {t.describe()}"), "error": "figures do not add up"}
    if len(rows) >= 5 and tables.share(rows, lambda r: r["taxable"] > 0 and r["tax"] == 0) >= 0.9:
        return {**t.ask(f"In {filename} the tax is zero on almost every row, which is unusual for a GST register; I may be reading the wrong tax "
                        f"columns. I read: {t.describe()}"), "error": "tax is zero everywhere"}
    return {"rows": rows, "sheet": t.sheet, "filename": filename, "skipped": sum(t.skipped.values()), "read": t.describe(), "brief": t.brief(), "notes": notes}


def _looks_like_2b(filename: str, parsed: dict, data: bytes) -> bool:
    if re.search(r"gstr|2b", filename, re.I) or _norm(parsed.get("sheet")) == "b2b":
        return True
    try:
        head = " ".join(str(c) for _, rows in read_named_tables(filename, data) for row in rows[:4] for c in row if c)
    except Exception:
        return False
    return bool(re.search(r"gstr[\s-]*2b", head, re.I))


def _supplier_id(row: dict, by_name: dict) -> str:
    return row["gstin"] or by_name.get(_name_key(row["supplier"])) or _name_key(row["supplier"])


def reconcile(books: list[dict], b2b: list[dict]) -> dict:
    """Pure matching of two parsed row lists. Amounts in paise in, rupees out."""
    by_name = {_name_key(r["supplier"]): r["gstin"] for r in b2b + books if r["gstin"] and r["supplier"]}

    def index(rows):
        out, lines, twice = {}, 0, []
        for r in rows:
            k = (_supplier_id(r, by_name), r["inv"])
            if k in out:
                o = out[k]
                if o["taxable"] == r["taxable"] and o["tax"] == r["tax"]:       # the same figures again: a double booking, counted once
                    twice.append(r)
                else:                                                            # other figures: another line of the same invoice, added up
                    lines += 1
                    out[k] = {**o, "taxable": o["taxable"] + r["taxable"], "tax": o["tax"] + r["tax"]}
            else:
                out[k] = r
        return out, lines, twice

    bk, bdup, btwice = index(books)
    tk, tdup, ttwice = index(b2b)
    matched, mismatch, missing, extra = [], [], [], []
    for k, b in bk.items():
        t = tk.get(k)
        if t is None:
            missing.append(b)
        elif abs(b["taxable"] - t["taxable"]) <= TOLERANCE and abs(b["tax"] - t["tax"]) <= TOLERANCE:
            matched.append((b, t))
        else:
            mismatch.append((b, t))
    extra = [t for k, t in tk.items() if k not in bk]

    possible, used = [], set()
    for b in missing:                                                # same supplier and tax, a different invoice number
        for j, t in enumerate(extra):
            if j not in used and _supplier_id(b, by_name) == _supplier_id(t, by_name) and abs(b["tax"] - t["tax"]) <= TOLERANCE:
                possible.append({"supplier": b["supplier"] or t["supplier"], "books_invoice": b["invoice"], "gstr2b_invoice": t["invoice"],
                                 "itc_rupees": b["tax"] / 100})
                used.add(j)
                break

    short = [(b, t, b["tax"] - t["tax"]) for b, t in mismatch if b["tax"] > t["tax"]]
    itc_missing = sum(b["tax"] for b in missing)
    itc_short = sum(d for _, _, d in short)
    chase = defaultdict(lambda: {"invoices": [], "itc": 0})
    for b in missing:
        c = chase[b["supplier"] or b["gstin"]]
        c["invoices"].append(f"{b['invoice']} (not in 2B)")
        c["itc"] += b["tax"]
    for b, t, d in short:
        c = chase[b["supplier"] or b["gstin"]]
        c["invoices"].append(f"{b['invoice']} (2B shows less)")
        c["itc"] += d
    rupees = lambda p: round(p / 100, 2)
    # What can be claimed this month: every invoice that is in both files, at the 2B figure (a value mismatch counts at the lower figure
    # the supplier reported), except the ones 2B itself marks as ITC not available and the ones that read like blocked credit.
    claim, blocked, unavailable, claim_n = 0, [], [], 0
    for b, t in matched + mismatch:
        if not_available(t.get("itc")):
            unavailable.append((b, t))
        elif blocked_head(b.get("narration")):
            blocked.append((b, t))
        else:
            claim += t["tax"]
            claim_n += 1
    # Self-checks on the result: these patterns come from a column or a file read wrongly far more often than from real books.
    doubt = []
    common = len(matched) + len(mismatch)
    if len(bk) >= 5 and len(tk) >= 5 and common == 0:
        doubt.append(f"Not one invoice number in the books ({len(bk)} invoices) was found in GSTR-2B ({len(tk)}): the invoice number or GSTIN "
                     "column may be the wrong one, or the files may be for different months.")
    elif common >= 5 and len(mismatch) / common > 0.5:
        b, t = mismatch[0]
        doubt.append(f"{len(mismatch)} of the {common} invoices found in both files differ in amount (e.g. {b['invoice']}: tax {b['tax'] / 100:,.2f} "
                     f"in the books, {t['tax'] / 100:,.2f} in GSTR-2B). A tax or taxable column may have been read wrongly.")
    return {
        "doubt": doubt,
        "counts": {"books_invoices": len(bk), "gstr2b_invoices": len(tk), "matched": len(matched), "amount_mismatch": len(mismatch),
                   "in_books_not_in_2b": len(missing), "in_2b_not_in_books": len(extra), "possible_matches": len(possible)},
        "counts_reconcile": len(bk) == len(matched) + len(mismatch) + len(missing) and len(tk) == len(matched) + len(mismatch) + len(extra),
        "itc_at_risk_rupees": rupees(itc_missing + itc_short),
        "itc_in_books_not_in_2b_rupees": rupees(itc_missing), "itc_short_in_2b_rupees": rupees(itc_short),
        "amount_mismatch": [{"supplier": b["supplier"] or t["supplier"], "invoice": b["invoice"], "itc_books_rupees": rupees(b["tax"]),
                             "itc_2b_rupees": rupees(t["tax"]), "difference_rupees": rupees(b["tax"] - t["tax"]),
                             "taxable_books_rupees": rupees(b["taxable"]), "taxable_2b_rupees": rupees(t["taxable"])} for b, t in mismatch],
        "in_books_not_in_2b": [{"supplier": b["supplier"], "invoice": b["invoice"], "date": b["date"], "itc_rupees": rupees(b["tax"])} for b in missing],
        "in_2b_not_in_books": [{"supplier": t["supplier"], "invoice": t["invoice"], "date": t["date"], "itc_rupees": rupees(t["tax"])} for t in extra],
        "possible_matches": possible,
        "chase_suppliers": sorted(({"supplier": k, "invoices": v["invoices"], "itc_rupees": rupees(v["itc"])} for k, v in chase.items()),
                                  key=lambda x: -x["itc_rupees"]),
        "duplicates_added_up": {"books": bdup, "gstr2b": tdup},
        "double_booked_in_books": [{"supplier": r["supplier"], "invoice": r["invoice"], "date": r["date"], "itc_rupees": rupees(r["tax"])} for r in btwice],
        "double_booked_note": "the same supplier invoice with the same figures entered again; counted once above, the extra entry should be reversed in the books" if btwice else "",
        "claimable_itc_rupees": rupees(claim), "claimable_invoices": claim_n,
        "claimable_basis": "the 2B tax of every invoice that is in both files (a value mismatch at the 2B figure), leaving out those 2B marks "
                           "ITC not available and those whose narration looks like blocked credit under section 17(5); a double booking counts once",
        "itc_blocked_17_5_to_review": [{"supplier": b["supplier"], "invoice": b["invoice"], "head": blocked_head(b["narration"]), "narration": b["narration"],
                                        "itc_rupees": rupees(t["tax"])} for b, t in blocked],
        "itc_blocked_17_5_rupees": rupees(sum(t["tax"] for _, t in blocked)),
        "itc_blocked_note": "judged from the narration only; some uses are allowed, so the CA decides" if blocked else "",
        "itc_not_available_per_2b": [{"supplier": t["supplier"], "invoice": t["invoice"], "reason": t.get("reason") or t.get("itc"), "itc_rupees": rupees(t["tax"])}
                                     for b, t in unavailable],
        "itc_not_available_rupees": rupees(sum(t["tax"] for _, t in unavailable)),
        "matched_invoices": [{"supplier": b["supplier"], "invoice": b["invoice"], "date": b["date"], "tax_rupees": rupees(b["tax"])} for b, t in matched],
    }


def report_blocks(res: dict) -> list[dict]:
    c = res["counts"]
    money = lambda cols: [{"label": x, "kind": "money", "align": "right"} if x.endswith("(Rs)") else {"label": x} for x in cols]
    blocks = [{"type": "stats", "items": [
        {"label": "In your books", "value": str(c["books_invoices"]), "hint": "invoices"},
        {"label": "In GSTR-2B", "value": str(c["gstr2b_invoices"]), "hint": "invoices"},
        {"label": "Matched", "value": str(c["matched"]), "tone": "good"},
        {"label": "ITC at risk", "value": inr(res["itc_at_risk_rupees"]), "tone": "bad" if res["itc_at_risk_rupees"] else "good"},
        {"label": "Claimable this month", "value": inr(res["claimable_itc_rupees"]), "tone": "good"}]}]
    if res["in_books_not_in_2b"]:
        blocks.append({"type": "table", "caption": "In your books but not in GSTR-2B (the supplier has not reported it): ITC at risk",
                       "columns": money(["Supplier", "Invoice", "Date", "ITC (Rs)"]),
                       "rows": [[r["supplier"], r["invoice"], r["date"], r["itc_rupees"]] for r in res["in_books_not_in_2b"][:PDF_CAP]]})
    if res["amount_mismatch"]:
        blocks.append({"type": "table", "caption": "Same invoice, different amounts",
                       "columns": money(["Supplier", "Invoice", "ITC in books (Rs)", "ITC in 2B (Rs)", "Difference (Rs)"]),
                       "rows": [[r["supplier"], r["invoice"], r["itc_books_rupees"], r["itc_2b_rupees"], r["difference_rupees"]]
                                for r in res["amount_mismatch"][:PDF_CAP]]})
    if res["in_2b_not_in_books"]:
        blocks.append({"type": "table", "caption": "In GSTR-2B but not in your books (not yet entered, a wrong GSTIN, or not yours)",
                       "columns": money(["Supplier", "Invoice", "Date", "ITC (Rs)"]),
                       "rows": [[r["supplier"], r["invoice"], r["date"], r["itc_rupees"]] for r in res["in_2b_not_in_books"][:PDF_CAP]]})
    if res["double_booked_in_books"]:
        blocks.append({"type": "table", "caption": "Entered twice in your books (counted once; the extra entry needs reversing)",
                       "columns": money(["Supplier", "Invoice", "Date", "ITC (Rs)"]),
                       "rows": [[r["supplier"], r["invoice"], r["date"], r["itc_rupees"]] for r in res["double_booked_in_books"][:PDF_CAP]]})
    if res["itc_blocked_17_5_to_review"]:
        blocks.append({"type": "table", "caption": "Looks like blocked credit under section 17(5): not counted as claimable; the CA decides",
                       "columns": money(["Supplier", "Invoice", "Head", "Narration", "ITC (Rs)"]),
                       "rows": [[r["supplier"], r["invoice"], r["head"], r["narration"][:40], r["itc_rupees"]] for r in res["itc_blocked_17_5_to_review"][:PDF_CAP]]})
    if res["itc_not_available_per_2b"]:
        blocks.append({"type": "table", "caption": "GSTR-2B itself says ITC is not available",
                       "columns": money(["Supplier", "Invoice", "Reason", "ITC (Rs)"]),
                       "rows": [[r["supplier"], r["invoice"], str(r["reason"])[:40], r["itc_rupees"]] for r in res["itc_not_available_per_2b"][:PDF_CAP]]})
    if res["possible_matches"]:
        blocks.append({"type": "table", "caption": "Possible matches with a different invoice number (please confirm)",
                       "columns": money(["Supplier", "In books", "In GSTR-2B", "ITC (Rs)"]),
                       "rows": [[r["supplier"], r["books_invoice"], r["gstr2b_invoice"], r["itc_rupees"]] for r in res["possible_matches"][:PDF_CAP]]})
    blocks.append({"type": "note", "text": "Rule: an invoice matches when the supplier GSTIN (or name, if the books have no GSTIN) and the invoice number agree, "
                                           "and the taxable value and the tax are each within Rs 1. Prepared for the owner and the CA to review; it is not advice on "
                                           "what to claim or reverse."})
    return blocks


from src.agent import ca_reports                      # noqa: E402  (the workbook maker, the PDF + Excel + send step and rs())
from src.agent.ca_reports import XL_CODE, rs  # noqa: E402,F401


def excel_sheets(full: dict) -> list:
    r = lambda k, cols: [[x.get(c) for c in cols] for x in full[k]]
    return [
        ("Summary", ["Item", "Value"], [["Invoices in books", full["counts"]["books_invoices"]], ["Invoices in GSTR-2B", full["counts"]["gstr2b_invoices"]],
                                         ["Matched", full["counts"]["matched"]], ["Amount mismatch", full["counts"]["amount_mismatch"]],
                                         ["In books, not in 2B", full["counts"]["in_books_not_in_2b"]], ["In 2B, not in books", full["counts"]["in_2b_not_in_books"]],
                                         ["ITC at risk (Rs)", full["itc_at_risk_rupees"]], ["Claimable ITC this month (Rs)", full["claimable_itc_rupees"]],
                                         ["Blocked 17(5), to review (Rs)", full["itc_blocked_17_5_rupees"]], ["2B says ITC not available (Rs)", full["itc_not_available_rupees"]],
                                         ["How claimable is worked out", full["claimable_basis"]]]),
        ("In books, not in 2B", ["Supplier", "Invoice", "Date", "ITC (Rs)"], r("in_books_not_in_2b", ["supplier", "invoice", "date", "itc_rupees"])),
        ("In 2B, not in books", ["Supplier", "Invoice", "Date", "ITC (Rs)"], r("in_2b_not_in_books", ["supplier", "invoice", "date", "itc_rupees"])),
        ("Amount mismatch", ["Supplier", "Invoice", "Taxable books", "Taxable 2B", "ITC books", "ITC 2B", "Difference"],
         r("amount_mismatch", ["supplier", "invoice", "taxable_books_rupees", "taxable_2b_rupees", "itc_books_rupees", "itc_2b_rupees", "difference_rupees"])),
        ("Blocked 17(5) to review", ["Supplier", "Invoice", "Head", "Narration", "ITC (Rs)"], r("itc_blocked_17_5_to_review", ["supplier", "invoice", "head", "narration", "itc_rupees"])),
        ("ITC not available (2B)", ["Supplier", "Invoice", "Reason", "ITC (Rs)"], r("itc_not_available_per_2b", ["supplier", "invoice", "reason", "itc_rupees"])),
        ("Entered twice", ["Supplier", "Invoice", "Date", "ITC (Rs)"], r("double_booked_in_books", ["supplier", "invoice", "date", "itc_rupees"])),
        ("Matched", ["Supplier", "Invoice", "Date", "Tax (Rs)"], r("matched_invoices", ["supplier", "invoice", "date", "tax_rupees"])),
    ]


async def gst_reconcile(app, ctx, args: dict) -> dict:
    from src.agent import actions, documents
    refs = [args.get("books_file_ref"), args.get("gstr2b_file_ref")]
    if not all(isinstance(r, str) and r for r in refs) or refs[0] == refs[1]:
        return {"error": "give books_file_ref (the purchase register) and gstr2b_file_ref (the GSTR-2B statement): two different files"}
    got = []
    for ref, cols in zip(refs, (args.get("books_columns"), args.get("gstr2b_columns"))):
        data, _, name = await actions._fetch(app, ref, ctx)
        got.append((name, data, parse_file(name, data, cols if isinstance(cols, dict) else None)))
    for name, _, p in got:
        if "question" in p:
            return {**p, "how_to_answer": "after the owner answers, call gst_reconcile again with books_columns / gstr2b_columns for the file concerned"}
    a2b, b2b_ = (_looks_like_2b(n, p, d) for n, d, p in got)
    books, gstr = (got[1], got[0]) if (a2b and not b2b_) else (got[0], got[1])      # the files may have been named the wrong way round
    res = reconcile(books[2]["rows"], gstr[2]["rows"])
    if res["doubt"] and not args.get("owner_confirmed"):
        return {"question": " ".join(res["doubt"]), "read": [books[2]["read"], gstr[2]["read"]],
                "next": ("Do NOT report these figures and do not compute them yourself. Tell the owner in one short message what looks wrong and "
                         "how each file was read (the columns used), and ask whether a column is wrong or the files do not belong together. If they "
                         "name a column, call again with books_columns / gstr2b_columns; if they say the files are right, call again with "
                         "owner_confirmed=true.")}
    res["files"] = {"books": books[0], "gstr2b": gstr[0]}
    res["skipped_rows"] = {"books": books[2]["skipped"], "gstr2b": gstr[2]["skipped"]}
    res["how_files_were_read"] = [books[2]["brief"], gstr[2]["brief"]]
    res["notes"] = books[2]["notes"] + gstr[2]["notes"]
    for k in ("amount_mismatch", "in_books_not_in_2b", "in_2b_not_in_books", "possible_matches", "chase_suppliers", "itc_blocked_17_5_to_review",
              "itc_not_available_per_2b", "double_booked_in_books", "matched_invoices"):
        if len(res[k]) > LIST_CAP:
            res[f"{k}_note"] = f"{len(res[k])} in all; the report has up to {PDF_CAP}"
    full = dict(res)
    res.pop("matched_invoices", None)                     # the owner does not need 350 matched rows in the chat; they are in the Excel
    res["summary_lines"] = summary_lines(full)
    if args.get("report", True):
        out = await ca_reports.deliver(app, ctx, title="GSTR-2B reconciliation", subtitle=f"{books[0]} against {gstr[0]}", blocks=report_blocks(full),
                                       xl_name="GSTR2B_reconciliation.xlsx", sheets=excel_sheets(full), caption="GSTR-2B reconciliation",
                                       send=bool(args.get("send", True)))
        res.update({"files_made": out["files"], "files_sent_to_owner": out["sent"], "files_not_sent": out["not_sent"], "_new_files": out["_new_files"],
                    "file_refs": out["file_refs"]})
    res["next"] = ("Tell the owner the answer in their language using summary_lines (the figures are final: quote them, never recompute them, "
                   "never redo this with code). " + ("The PDF and the full Excel have already been sent to them. " if res.get("files_sent_to_owner") else
                                                     "The files could not be sent; say so and offer to try again. ") +
                   "Offer to write a short message for each supplier to chase, which the owner copies and sends from their own WhatsApp. "
                   "You cannot message a supplier: do not offer to send it, to show an approval card, or to save the supplier in the ledger.")
    res.pop("doubt", None)
    return ca_reports.compact(res, ("summary_lines", "next", "files_sent_to_owner", "files_not_sent", "counts", "counts_reconcile", "claimable_itc_rupees",
                                    "claimable_basis", "itc_at_risk_rupees"))


def summary_lines(full: dict) -> list[str]:
    c = full["counts"]
    missing, short = full["itc_in_books_not_in_2b_rupees"], full["itc_short_in_2b_rupees"]
    # Only the total is ever called "ITC at risk": the model quotes these sentences, and the PDF and Excel show the total.
    made_of = (f" in all = {rs(missing)} on invoices missing from GSTR-2B + {rs(short)} that GSTR-2B shows less on invoices in both." if missing and short
               else ", all on invoices missing from GSTR-2B." if missing else ", all where GSTR-2B shows less than your books." if short else ".")
    lines = [f"Your books have {c['books_invoices']} invoices and GSTR-2B has {c['gstr2b_invoices']}; {c['matched']} match exactly.",
             f"ITC at risk: {rs(full['itc_at_risk_rupees'])}{made_of}",
             f"In your books but NOT in GSTR-2B: {c['in_books_not_in_2b']} invoices, ITC {rs(missing)} (the supplier has not reported them)."]
    if c["in_2b_not_in_books"]:
        extra = sum(x["itc_rupees"] for x in full["in_2b_not_in_books"])
        lines.append(f"In GSTR-2B but not in your books: {c['in_2b_not_in_books']} invoices, ITC {rs(extra)} (not yet entered, a wrong GSTIN, or not yours).")
    if c["amount_mismatch"]:
        lines.append(f"Same invoice, different amounts: {c['amount_mismatch']} invoices; the books claim {rs(full['itc_short_in_2b_rupees'])} more ITC than the supplier reported.")
    if full["double_booked_in_books"]:
        lines.append(f"Entered twice in your books: {len(full['double_booked_in_books'])} invoices (ITC {rs(sum(x['itc_rupees'] for x in full['double_booked_in_books']))}); the extra entries need reversing.")
    if full["itc_blocked_17_5_to_review"]:
        lines.append(f"Looks like blocked credit under section 17(5): {len(full['itc_blocked_17_5_to_review'])} invoices, {rs(full['itc_blocked_17_5_rupees'])} "
                     "(judged from the narration only; the CA decides).")
    if full["itc_not_available_per_2b"]:
        lines.append(f"GSTR-2B itself marks ITC not available: {len(full['itc_not_available_per_2b'])} invoices, {rs(full['itc_not_available_rupees'])}.")
    if c["possible_matches"]:
        lines.append(f"{c['possible_matches']} possible matches with a different invoice number need a person to confirm.")
    lines.append(f"ITC claimable this month: {rs(full['claimable_itc_rupees'])} on {full['claimable_invoices']} invoices (the 2B tax of invoices in both files, "
                 "leaving out the blocked and not-available ones).")
    lines += [f"Please note: {n}" for n in full.get("notes", [])[:3]]
    return lines


# ---- files that are not receivables --------------------------------------------------------------------------------------
_NOT_RECEIVABLES = (
    ("GSTR-2B statement", r"gstr[\s-]*2[ab]|gstin of supplier|itc available"),
    ("purchase register", r"purchase\s+(register|book|invoices?|bills?)"),
    ("supplier bills list (money the shop owes)", r"bills?\s+payable|accounts?\s+payable|sundry\s+creditors|creditors?\s+outstanding|payables?\s+(as\s+on|list|report|ageing)"),
)


def not_receivables(filename: str, data: bytes) -> dict | None:
    """A reply for the agent if this file is a purchase register, a GSTR-2B or a supplier bills list, which must never be imported as
    money customers owe; None for anything else. Looks at the file name and the first rows of every sheet."""
    try:
        head = " ".join(str(c) for _, rows in read_named_tables(filename, data) for row in rows[:6] for c in row if c)
    except Exception:
        return None
    text = f"{filename} {head}"
    for kind, pattern in _NOT_RECEIVABLES:
        if re.search(pattern, text, re.I):
            if kind.startswith("supplier"):
                nxt = ("Supplier bills are not entered from chat; they come from the Tally sync. Tell the owner that, and do not import or analyse this file as dues.")
            else:
                nxt = ("If the owner wants a GST reconciliation: make sure you have BOTH files (the purchase register and the GSTR-2B), asking for the "
                       "missing one in a single line, then call gst_reconcile with both. Do not write code to read them. Never import them.")
            return {"imported": False, "looks_like": kind, "error": f"This looks like a {kind}, not money your customers owe you, so it was not imported.",
                    "next": nxt}
    return None
