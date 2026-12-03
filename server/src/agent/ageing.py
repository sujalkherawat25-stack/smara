"""Receivables or payables ageing from a list of open invoices, in one call.

Buckets by days from the invoice date (0-30, 31-60, 61-90, over 90) or, when asked, by days past the DUE date (not yet due, 1-30, 31-60,
61-90, over 90). Party-wise table, the biggest parties in the oldest bucket, a PDF and a full Excel. It reads the list and changes nothing.
Credit notes and advances (negative amounts) stay in the bucket of their own date and are named in the summary.
"""
import re
from collections import defaultdict
from datetime import date

from src import clock
from src.agent import ca_reports
from src.agent.ca_reports import rs
from src.agent import tables
from src.ingest.sheet_mapper import parse_date

F = tables.Field
SCHEMA = tables.Schema(what="list of open invoices", key=("party", "amount"), need_any=(("date", "due"),), fields=(
    F("party", "text", ("party", "party name", "customer", "customer name", "name", "ledger", "ledger name", "particulars", "supplier", "supplier name",
                        "vendor", "account", "account name", "debtor", "creditor", "buyer"), required=True, label="the party name"),
    F("invoice", "id", ("invoice", "invoice number", "bill", "bill number", "reference number", "voucher number", "document number", "reference"),
      label="the invoice number"),
    F("date", "date", ("invoice date", "bill date", "date", "document date", "voucher date", "posting date"), avoid=("due",), label="the invoice date"),
    F("due", "date", ("due date", "due on", "due", "payment due date", "due by"), label="the due date"),
    F("amount", "money", ("outstanding", "outstanding amount", "pending", "pending amount", "balance", "balance due", "amount due", "balance amount",
                          "open amount", "amount outstanding", "closing balance", "amount|0.9", "bill amount|0.8"),
      required=True, avoid=("overdue", "days", "percent", "rate"), label="the outstanding amount"),
))
BUCKETS = {"invoice_date": ["0-30", "31-60", "61-90", "90+"], "due_date": ["Not yet due", "1-30", "31-60", "61-90", "90+"]}


def parse_file(filename: str, data: bytes, columns: dict | None = None) -> dict:
    t = tables.read(filename, data, SCHEMA, columns)
    if t.blocking:
        return {**t.ask(), "error": " ".join(t.blocking)}
    # '9,999 Cr' among Dr amounts (or the other way round) is an advance or a credit balance: it counts against the party.
    marks = [x["amount_drcr"] for x in t.rows if x.get("amount_drcr")]
    minority = ""
    if marks and len(set(marks)) == 2:
        minority = min(set(marks), key=marks.count)
    out = []
    for x in t.rows:
        amt = x["amount"]
        if not amt:
            continue
        if minority and x.get("amount_drcr") == minority:
            amt = -abs(amt)
        out.append({"party": x["party"], "invoice": x["invoice"], "date": x["date"], "due": x["due"], "amount": amt})
    return {"rows": out, "sheet": t.sheet, "filename": filename, "skipped": sum(t.skipped.values()), "has_date": t.has("date"), "has_due": t.has("due"),
            "read": t.describe(), "brief": t.brief(), "notes": list(t.notes)}


def age(rows: list[dict], as_on: date, basis: str) -> dict:
    labels = BUCKETS[basis]
    bucket_of = lambda d: ("0-30" if d <= 30 else "31-60" if d <= 60 else "61-90" if d <= 90 else "90+") if basis == "invoice_date" else \
        ("Not yet due" if d <= 0 else "1-30" if d <= 30 else "31-60" if d <= 60 else "61-90" if d <= 90 else "90+")
    totals, parties, invs, credit, undated = defaultdict(int), defaultdict(lambda: defaultdict(int)), [], 0, 0
    for r in rows:
        d0 = r["date"] if basis == "invoice_date" else r["due"]
        if d0 is None:
            undated += 1
            continue
        b = bucket_of((as_on - d0).days)
        totals[b] += r["amount"]
        parties[r["party"]][b] += r["amount"]
        invs.append({**r, "days": (as_on - d0).days, "bucket": b})
        if r["amount"] < 0:
            credit += r["amount"]
    R = lambda p: round(p / 100, 2)
    table = sorted(({"party": p, **{b: R(v.get(b, 0)) for b in labels}, "total": R(sum(v.values()))} for p, v in parties.items()), key=lambda x: -x["total"])
    oldest = labels[-1]
    top_old = sorted(((p, v.get(oldest, 0)) for p, v in parties.items() if v.get(oldest, 0) > 0), key=lambda t: -t[1])
    return {"as_on": as_on.isoformat(), "basis": basis, "buckets": {b: R(totals.get(b, 0)) for b in labels}, "total_rupees": R(sum(totals.values())),
            "invoices_counted": len(invs), "invoices_without_a_date": undated, "parties": len(parties), "party_wise": table,
            f"top_parties_in_{oldest}": [{"party": p, "rupees": R(a)} for p, a in top_old[:5]], "credit_notes_and_advances_rupees": R(credit),
            "invoice_wise": [{"party": i["party"], "invoice": i["invoice"], "date": (i["date"].isoformat() if i["date"] else ""), "due": (i["due"].isoformat() if i["due"] else ""),
                              "days": i["days"], "bucket": i["bucket"], "rupees": R(i["amount"])} for i in sorted(invs, key=lambda i: -i["days"])]}


def summary_lines(x: dict) -> list[str]:
    way = "from the invoice date" if x["basis"] == "invoice_date" else "past the due date"
    oldest = list(x["buckets"])[-1]
    L = [f"Ageing as on {x['as_on']}, days {way}: total outstanding {rs(x['total_rupees'])} over {x['invoices_counted']} invoices and {x['parties']} parties.",
         "Buckets: " + "; ".join(f"{b} days {rs(v)}" if b[0].isdigit() else f"{b} {rs(v)}" for b, v in x["buckets"].items()) + "."]
    top = x[f"top_parties_in_{oldest}"]
    if top:
        L.append(f"Biggest in {oldest} days: " + "; ".join(f"{t['party']} {rs(t['rupees'])}" for t in top[:3]) + ".")
    if x["credit_notes_and_advances_rupees"]:
        L.append(f"Credit notes / advances of {rs(x['credit_notes_and_advances_rupees'])} are inside these buckets (shown as negatives).")
    if x["invoices_without_a_date"]:
        L.append(f"{x['invoices_without_a_date']} rows had no usable date and are NOT in the buckets.")
    L += [f"Please note: {n}" for n in x.get("notes", [])[:3]]
    return L


async def ageing_report(app, ctx, args: dict) -> dict:
    from src.agent import actions
    ref = args.get("file_ref")
    if not isinstance(ref, str) or not ref:
        return {"error": "give file_ref: the open invoices list (party, invoice date or due date, outstanding amount) as Excel or CSV"}
    as_on = parse_date(args["as_on"]) if args.get("as_on") else clock.today()
    if as_on is None:
        return {"error": "as_on must be a date like 2026-10-31"}
    data, _, name = await actions._fetch(app, ref, ctx)
    p = parse_file(name, data, args.get("columns") if isinstance(args.get("columns"), dict) else None)
    if "question" in p:
        return {**p, "how_to_answer": "after the owner answers, call ageing_report again with columns={field: column}"}
    basis = "due_date" if str(args.get("basis") or "").lower().startswith("due") else "invoice_date"
    if basis == "invoice_date" and not p["has_date"]:
        basis = "due_date"
    if basis == "due_date" and not p["has_due"]:
        return {"error": "this list has no due date column; ask the owner whether to age it from the invoice date instead"}
    full = age(p["rows"], as_on, basis)
    if full["invoices_without_a_date"] > 0.25 * max(len(p["rows"]), 1) and not args.get("owner_confirmed"):
        return {"question": f"{full['invoices_without_a_date']} of {len(p['rows'])} rows have no readable {'invoice' if basis == 'invoice_date' else 'due'} date, "
                            "so they cannot be put in a bucket.", "read": p["read"],
                "next": ("Do NOT report. Ask the owner whether another column has the dates (call again with columns={'date': ...} or {'due': ...}), "
                         "whether to age by the other date (basis), or to go ahead without those rows (owner_confirmed=true).")}
    full["file"] = name
    full["notes"] = p["notes"]
    res = {k: v for k, v in full.items() if k not in ("invoice_wise",)}
    res["party_wise"] = full["party_wise"][:15]
    if len(full["party_wise"]) > 15:
        res["party_wise_note"] = f"{len(full['party_wise'])} parties in all; the Excel has every one"
    res["summary_lines"] = summary_lines(full)
    labels = list(full["buckets"])
    money = lambda cols: [{"label": c, "kind": "money", "align": "right"} if c in labels or c == "Total (Rs)" else {"label": c} for c in cols]
    blocks = [{"type": "stats", "items": [{"label": "Outstanding", "value": rs(full["total_rupees"])}] + [{"label": f"{b}" + ("" if not b[0].isdigit() else " days"), "value": rs(v)} for b, v in full["buckets"].items()]},
              {"type": "table", "caption": f"Party-wise ageing as on {full['as_on']}", "columns": money(["Party"] + labels + ["Total (Rs)"]),
               "rows": [[t["party"]] + [t[b] for b in labels] + [t["total"]] for t in full["party_wise"][:40]]},
              {"type": "note", "text": f"Days counted {'from the invoice date' if basis == 'invoice_date' else 'past the due date'} up to {full['as_on']}. Prepared for the owner to review."}]
    sheets = [("Summary", ["Bucket", "Amount (Rs)"], [[b, v] for b, v in full["buckets"].items()] + [["Total", full["total_rupees"]]]),
              ("Party-wise", ["Party"] + labels + ["Total (Rs)"], [[t["party"]] + [t[b] for b in labels] + [t["total"]] for t in full["party_wise"]]),
              ("Invoice-wise", ["Party", "Invoice", "Invoice date", "Due date", "Days", "Bucket", "Amount (Rs)"],
               [[i["party"], i["invoice"], i["date"], i["due"], i["days"], i["bucket"], i["rupees"]] for i in full["invoice_wise"]])]
    if args.get("report", True):
        out = await ca_reports.deliver(app, ctx, title="Ageing report", subtitle=f"{name} as on {full['as_on']}", blocks=blocks, xl_name="Ageing_report.xlsx", sheets=sheets,
                                       caption="Ageing report", send=bool(args.get("send", True)))
        res.update({"files_made": out["files"], "files_sent_to_owner": out["sent"], "files_not_sent": out["not_sent"], "_new_files": out["_new_files"], "file_refs": out["file_refs"]})
    res["next"] = ("Tell the owner the result in their language using summary_lines (the figures are final: quote them, never recompute them or redo this with code). "
                   + ("The PDF and the full Excel have already been sent. " if res.get("files_sent_to_owner") else "")
                   + f"Say which way the days were counted ({'invoice date' if basis == 'invoice_date' else 'due date'}) and the as-on date used.")
    return ca_reports.compact(res, ("summary_lines", "next", "files_sent_to_owner", "files_not_sent", "as_on", "basis", "buckets", "total_rupees"))
