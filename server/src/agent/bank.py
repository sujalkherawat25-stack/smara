"""Bank reconciliation statement (BRS) in one call: the cash/bank book against the bank statement.

  match      1. same reference (cheque / UTR / voucher number, spaces and leading zeros ignored), same direction, same amount
             2. same reference and direction but a different amount: a recording error (a transposition when the digits are the same)
             3. no reference to go by: same direction and amount within 10 days, listed as matched WITHOUT a reference
  left over  books only: payments not yet presented (deduct from the bank balance) and receipts in transit (add to it)
             bank only: charges, interest and direct credits the books do not have yet (the books must be corrected)
             the same entry twice in the books: reversed in the books
  proof      balance per books, corrected for what only the books can fix, equals the balance per bank, adjusted for what only the
             bank can fix. `reconciles` is that check; a person reads the lists, the tool never changes either file.

Both files may be Excel or CSV with title rows above the header. The opening balance is read from a line such as "Opening balance
... 5,00,000.00 Dr"; without one the closing balances cannot be worked out and the tool says what it needs.
"""
import re
from collections import defaultdict
from datetime import date, timedelta

from src.agent import ca_reports
from src.agent.ca_reports import rs
from src.agent import tables
from src.ingest.sheet_mapper import parse_amount_paise, parse_date

WINDOW = timedelta(days=10)
LIST_CAP = 15

F = tables.Field
_FLOW = ("balance", "percent", "rate")
_COMMON = (
    F("date", "date", ("date", "transaction date", "posting date", "voucher date", "book date", "value date|0.9", "entry date|0.9"),
      required=True, avoid=("cheque", "instrument", "due"), label="the date"),
    F("ref", "id", ("cheque number", "reference number", "voucher number", "voucher cheque number", "instrument number", "utr", "utr number",
                    "cheque", "reference", "transaction id|0.9", "transaction reference", "voucher|0.85", "bill number|0.8"), label="the cheque / reference number"),
    F("desc", "text", ("particulars", "narration", "description", "details", "remarks", "transaction remarks", "transaction details", "party",
                       "party name", "name", "account", "account name"), label="the narration"),
    F("balance", "money", ("balance", "closing balance", "running balance", "balance amount", "available balance"), label="the balance"),
    F("amount", "money", ("amount", "transaction amount"), avoid=_FLOW + ("debit", "credit", "withdrawal", "deposit", "receipt", "payment"),
      label="the amount"),
    F("drcr", "flag", ("debit credit", "credit debit", "transaction type", "type|0.8", "indicator"), label="the Dr/Cr column"),
)
_IN_OUT = {
    "books": (("receipt", "received", "debit", "deposit", "money in", "amount received", "inflow"),
              ("payment", "paid", "credit", "withdrawal", "money out", "amount paid", "outflow")),
    "bank": (("deposit", "credit", "receipt", "money in", "amount credited", "credit amount"),
             ("withdrawal", "debit", "payment", "money out", "amount debited", "debit amount")),
}
SCHEMAS = {role: tables.Schema(what="cash/bank book" if role == "books" else "bank statement", key=("date",), need_any=(("in", "out", "amount"),),
                               fields=_COMMON + (F("in", "money", ins, avoid=_FLOW, label="money in (receipts / deposits)"),
                                                 F("out", "money", outs, avoid=_FLOW, label="money out (payments / withdrawals)")))
           for role, (ins, outs) in _IN_OUT.items()}


def _ref_key(v) -> str:
    s = re.sub(r"[^A-Z0-9]", "", str(v or "").upper())
    return re.sub(r"^0+(?=\d)", "", s)


def _amount_after(text: str):
    """The amount in a line like 'Opening balance as on 01-10-2026: 5,00,000.00 Dr' (decimals first, so a date is not an amount); signed."""
    m = re.search(r"(\d[\d,]*\.\d{1,2})\s*(dr|cr)?\b", text, re.I) or re.search(r"(?:balance|b/f)[^\d]*(\d[\d,]{3,})\s*(dr|cr)?\b", text, re.I)
    if not m:
        return None
    v = parse_amount_paise(m.group(1))
    if v is None:
        return None
    return -v if (m.group(2) or "").lower() == "cr" else v


def _direction(x: dict, mode: str, role: str):
    """[(direction, paise)] for one row: two columns (in / out), one amount with a Dr/Cr column or suffix, or one signed amount."""
    if mode == "inout":
        return [(d, abs(x[d])) for d in ("in", "out") if x.get(d)]
    v = x.get("amount")
    if not v:
        return []
    ind = tables.drcr(x.get("drcr")) or x.get("amount_drcr", "")
    if ind:
        is_in = (ind == "dr") if role == "books" else (ind == "cr")
    else:
        is_in = v > 0
    return [("in" if is_in else "out", abs(v))]


def _follows(seq: list, sign: int = 1, reverse: bool = False):
    """The share of balances that equal the one before plus the money in and minus the money out since (None: too few to tell)."""
    prev, net, good, n = None, 0, 0, 0
    for inn, out, bal in (seq[::-1] if reverse else seq):
        net += sign * (inn - out)
        if bal is None:
            continue
        if prev is not None:
            n += 1
            good += abs(prev + net - bal) <= 100
        prev, net = bal, 0
    return good / n if n >= 8 else None


def parse_file(filename: str, data: bytes, role: str, columns: dict | None = None) -> dict:
    """{rows, opening (paise or None), closing (paise or None), sheet, read, notes} or the question to ask the owner. Each row: date, ref, key,
    desc, amount (paise, positive), dir in|out."""
    t = tables.read(filename, data, SCHEMAS[role], columns)
    if t.blocking:
        return {**t.ask(), "error": " ".join(t.blocking)}
    notes = list(t.notes)
    mode = "inout" if (t.has("in") or t.has("out")) else "drcr" if t.has("drcr") else "signed"
    if mode == "signed" and role == "books" and not any(x.get("amount_drcr") for x in t.rows):
        return {**t.ask(f"{filename} has one amount column ({t.column('amount')}) and nothing that says which entries are receipts and which "
                        "are payments."), "error": "no direction"}
    if mode == "signed":
        notes.append(f"{filename} has one amount column; negative amounts were taken as money out.")
    rows, seq, last_balance = [], [], None
    for x in t.rows:
        bal = x.get("balance")
        if bal is not None and role == "bank" and x.get("balance_drcr") == "dr":
            bal = -abs(bal)
        flows = _direction(x, mode, role)
        seq.append((sum(a for d, a in flows if d == "in"), sum(a for d, a in flows if d == "out"), bal))
        if bal is not None:
            last_balance = bal
        for d, amt in flows:
            rows.append({"date": x["date"], "ref": x["ref"], "key": _ref_key(x["ref"]), "desc": x["desc"], "amount": amt, "dir": d})
    # Self-check: a running balance must follow the money in and out. If it follows them only the other way round, the two columns
    # were read the wrong way round: follow the balance and say so. If it follows neither, something was read wrongly: ask.
    fwd, rev = _follows(seq), _follows(seq, 1, True)
    straight = max((v for v in (fwd, rev) if v is not None), default=None)
    swapped = max((v for v in (_follows(seq, -1), _follows(seq, -1, True)) if v is not None), default=None)
    dated = [x["date"] for x in t.rows]
    newest_first = (rev or 0) > (fwd or 0) if straight is not None else bool(dated) and dated[0] > dated[-1]
    if newest_first:                                                     # many banks list the latest entry first: the closing balance is at the top
        last_balance = next((b for _, _, b in seq if b is not None), None)
    if straight is not None and straight < 0.9:
        if swapped is not None and swapped >= 0.9:
            for r in rows:
                r["dir"] = "out" if r["dir"] == "in" else "in"
            notes.append(f"In {filename} the balance column shows money in and money out the other way round from the column names, "
                         "so I followed the balance.")
        else:
            return {**t.ask(f"In {filename} the running balance does not follow the amounts on most rows ({straight:.0%} do), so some rows may be "
                            f"missing or a column read wrongly. I read: {t.describe()}"), "error": "balance does not follow"}
    opening = None
    for r in t.above:
        line = " ".join(tables.text(c) for c in r if not tables.blank(c))
        if re.search(r"opening\s+bal|brought\s+forward|b/f", line, re.I):
            opening = _amount_after(line)
            if opening is None:
                nums = [tables.money(c) for c in r if isinstance(c, (int, float))]
                opening = nums[-1] if nums else None
            if opening is not None:
                break
    if opening is None:
        first = t.rows[0]["_row"] if t.rows else 0
        for kind, x in t.special:
            if kind == "opening" and (x["_row"] < first or re.search(r"(?i)opening", " ".join(str(v) for v in x.values()))):
                if t.has("in") or t.has("out"):
                    v = (x.get("in") or 0) - (x.get("out") or 0)
                    opening = v if v else x.get("balance")
                else:
                    opening = x.get("balance") if x.get("balance") is not None else x.get("amount")
                if opening is not None:
                    break
    if not t.has("ref"):
        notes.append(f"{filename} has no cheque or reference number column, so its entries can only be matched by amount and date.")
    return {"rows": rows, "opening": opening, "closing": last_balance, "sheet": t.sheet, "filename": filename, "read": t.describe(), "brief": t.brief(), "notes": notes}


def _transposed(a: int, b: int) -> bool:
    return a != b and sorted(str(a)) == sorted(str(b)) and abs(a - b) % 9 == 0


def reconcile(books: dict, bank: dict, as_on: date | None = None) -> dict:
    """Pure matching of two parsed files (see module doc). Amounts in paise in, rupees out."""
    B = [dict(r, i=i) for i, r in enumerate(books["rows"]) if not as_on or r["date"] <= as_on]
    S = [dict(r, i=i) for i, r in enumerate(bank["rows"]) if not as_on or r["date"] <= as_on]
    mb, ms, pairs = set(), set(), []

    def pair(b, s, kind):
        mb.add(b["i"]); ms.add(s["i"]); pairs.append((b, s, kind))
    by_key = defaultdict(list)
    for s in S:
        if s["key"]:
            by_key[(s["key"], s["dir"])].append(s)
    for b in B:                                                        # 1. reference, direction and amount
        if not b["key"]:
            continue
        for s in by_key.get((b["key"], b["dir"]), []):
            if s["i"] not in ms and s["amount"] == b["amount"]:
                pair(b, s, "ref")
                break
    mismatches = []
    for b in B:                                                        # 2. reference and direction, other amount
        if b["i"] in mb or not b["key"]:
            continue
        for s in by_key.get((b["key"], b["dir"]), []):
            if s["i"] not in ms:
                mb.add(b["i"]); ms.add(s["i"])
                mismatches.append({"books": b, "bank": s})
                break
    dups = []
    seen = {(b["key"], b["dir"], b["amount"]) for b, _, _ in pairs}
    for b in B:                                                        # the same entry again in the books
        if b["i"] not in mb and b["key"] and (b["key"], b["dir"], b["amount"]) in seen:
            mb.add(b["i"])
            dups.append(b)
    for b in B:                                                        # 3. nothing to go by but direction, amount and date
        if b["i"] in mb:
            continue
        for s in S:
            if s["i"] not in ms and s["dir"] == b["dir"] and s["amount"] == b["amount"] and abs(s["date"] - b["date"]) <= WINDOW \
                    and not (b["key"] and s["key"] and b["key"] != s["key"] and len(s["key"]) > 6 and len(b["key"]) > 6):
                pair(b, s, "no reference")
                break
    left_b = [b for b in B if b["i"] not in mb]
    left_s = [s for s in S if s["i"] not in ms]
    sums = lambda rows, d: sum(r["amount"] for r in rows if r["dir"] == d)
    uncleared, transit = [b for b in left_b if b["dir"] == "out"], [b for b in left_b if b["dir"] == "in"]
    bank_out, bank_in = [s for s in left_s if s["dir"] == "out"], [s for s in left_s if s["dir"] == "in"]
    flow = lambda rows: sum(r["amount"] if r["dir"] == "in" else -r["amount"] for r in rows)
    books_bal = (books["opening"] + flow(B)) if books["opening"] is not None else None
    bank_bal = bank["closing"] if (bank["closing"] is not None and not as_on) else ((bank["opening"] + flow(S)) if bank["opening"] is not None else bank["closing"])
    fix_mismatch = sum((m["bank"]["amount"] - m["books"]["amount"]) * (1 if m["books"]["dir"] == "in" else -1) for m in mismatches)
    fix_dups = sum(d["amount"] * (1 if d["dir"] == "out" else -1) for d in dups)
    books_fix = sums(bank_in, "in") - sums(bank_out, "out") + fix_mismatch + fix_dups
    bank_fix = sums(transit, "in") - sums(uncleared, "out")
    corrected = books_bal + books_fix if books_bal is not None else None
    adjusted = bank_bal + bank_fix if bank_bal is not None else None
    r = lambda p: round(p / 100, 2)
    row = lambda x: {"date": x["date"].isoformat(), "ref": x["ref"], "narration": x["desc"], "amount_rupees": r(x["amount"])}
    doubt = []
    if min(len(B), len(S)) >= 10 and len(pairs) < 0.3 * min(len(B), len(S)):
        doubt.append(f"Only {len(pairs)} of {len(B)} book entries matched the {len(S)} bank entries: the two files may be for different accounts or "
                     "periods, or a column may have been read wrongly.")
    return {
        "doubt": doubt,
        "counts": {"books_entries": len(B), "bank_entries": len(S), "matched": len(pairs), "matched_without_reference": sum(1 for p in pairs if p[2] != "ref"),
                   "not_presented_or_in_transit": len(left_b), "only_in_bank": len(left_s), "amount_differs": len(mismatches), "entered_twice": len(dups)},
        "balance_per_books_rupees": r(books_bal) if books_bal is not None else None,
        "balance_per_bank_rupees": r(bank_bal) if bank_bal is not None else None,
        "payments_not_yet_presented": [row(x) for x in uncleared], "payments_not_yet_presented_rupees": r(sums(uncleared, "out")),
        "receipts_in_transit": [row(x) for x in transit], "receipts_in_transit_rupees": r(sums(transit, "in")),
        "bank_debits_not_in_books": [row(x) for x in bank_out], "bank_debits_not_in_books_rupees": r(sums(bank_out, "out")),
        "bank_credits_not_in_books": [row(x) for x in bank_in], "bank_credits_not_in_books_rupees": r(sums(bank_in, "in")),
        "amount_recorded_differently": [{**{k: v for k, v in row(m["books"]).items() if k != "amount_rupees"}, "in_books_rupees": r(m["books"]["amount"]),
                                         "in_bank_rupees": r(m["bank"]["amount"]), "difference_rupees": r(m["bank"]["amount"] - m["books"]["amount"]),
                                         "direction": "receipt" if m["books"]["dir"] == "in" else "payment",
                                         "looks_like_transposed_digits": _transposed(m["books"]["amount"], m["bank"]["amount"])} for m in mismatches],
        "entered_twice_in_books": [row(x) for x in dups], "entered_twice_rupees": r(sum(d["amount"] for d in dups)),
        "matched_without_reference": [{**row(b), "bank_date": s["date"].isoformat()} for b, s, k in pairs if k != "ref"],
        "books_corrections_rupees": r(books_fix) if books_bal is not None else None,
        "corrected_balance_per_books_rupees": r(corrected) if corrected is not None else None,
        "adjusted_balance_per_bank_rupees": r(adjusted) if adjusted is not None else None,
        "reconciles": (corrected is not None and adjusted is not None and abs(corrected - adjusted) <= 1),
        "difference_rupees": r(corrected - adjusted) if corrected is not None and adjusted is not None else None,
        "needs": "" if books_bal is not None and bank_bal is not None else
                 "the opening balance of the " + ("cash book" if books_bal is None else "bank statement") + " (it was not in the file): ask the owner for it",
    }


def summary_lines(x: dict) -> list[str]:
    if x["needs"]:
        return [f"I matched the entries but cannot finish the statement without {x['needs']}.",
                f"Not yet presented: {len(x['payments_not_yet_presented'])} payments {rs(x['payments_not_yet_presented_rupees'])}; in transit: {len(x['receipts_in_transit'])} receipts {rs(x['receipts_in_transit_rupees'])}."]
    c = x["counts"]
    L = [f"Balance as per cash book: {rs(x['balance_per_books_rupees'])}. Balance as per bank statement: {rs(x['balance_per_bank_rupees'])}.",
         f"{c['matched']} entries match" + (f" ({c['matched_without_reference']} of them only by amount and date, no reference: please confirm)" if c["matched_without_reference"] else "") + "."]
    if x["payments_not_yet_presented"]:
        L.append(f"Payments in the books not yet presented to the bank (cheques issued): {len(x['payments_not_yet_presented'])}, {rs(x['payments_not_yet_presented_rupees'])} (deduct from the bank balance).")
    if x["receipts_in_transit"]:
        L.append(f"Receipts in the books not yet credited by the bank (deposits in transit): {len(x['receipts_in_transit'])}, {rs(x['receipts_in_transit_rupees'])} (add to the bank balance).")
    if x["bank_debits_not_in_books"]:
        L.append(f"Bank debits not in the books (charges etc.): {len(x['bank_debits_not_in_books'])}, {rs(x['bank_debits_not_in_books_rupees'])}: " +
                 "; ".join(f"{d['narration'] or d['ref']} {rs(d['amount_rupees'])}" for d in x["bank_debits_not_in_books"][:6]) + ".")
    if x["bank_credits_not_in_books"]:
        L.append(f"Bank credits not in the books (interest, direct credits): {len(x['bank_credits_not_in_books'])}, {rs(x['bank_credits_not_in_books_rupees'])}: " +
                 "; ".join(f"{d['narration'] or d['ref']} {rs(d['amount_rupees'])}" for d in x["bank_credits_not_in_books"][:6]) + ".")
    for m in x["amount_recorded_differently"]:
        L.append(f"Recorded differently: {m['direction']} ref {m['ref']} ({m['narration']}) is {rs(m['in_books_rupees'])} in the books but {rs(m['in_bank_rupees'])} in the bank"
                 + (" (two digits swapped)" if m["looks_like_transposed_digits"] else "") + ".")
    if x["entered_twice_in_books"]:
        L.append("Entered twice in the books: " + "; ".join(f"{d['narration']} ref {d['ref']} {rs(d['amount_rupees'])}" for d in x["entered_twice_in_books"]) + " (reverse one).")
    L.append(f"Corrected balance as per books: {rs(x['corrected_balance_per_books_rupees'])}. Adjusted balance as per bank: {rs(x['adjusted_balance_per_bank_rupees'])}. "
             + ("They agree: the statement reconciles." if x["reconciles"] else f"They differ by {rs(abs(x['difference_rupees']))}: something is still unexplained, look at the lists."))
    L += [f"Please note: {n}" for n in x.get("notes", [])[:3]]
    return L


def blocks(x: dict) -> list[dict]:
    money = lambda cols: [{"label": c, "kind": "money", "align": "right"} if c.endswith("(Rs)") else {"label": c} for c in cols]
    b = [{"type": "stats", "items": [{"label": "Per cash book", "value": rs(x["balance_per_books_rupees"] or 0)}, {"label": "Per bank", "value": rs(x["balance_per_bank_rupees"] or 0)},
                                     {"label": "Reconciled", "value": rs(x["adjusted_balance_per_bank_rupees"] or 0), "tone": "good" if x["reconciles"] else "bad"}]}]
    rows = [["Balance as per bank statement", x["balance_per_bank_rupees"]], ["Add: receipts in the books not yet credited", x["receipts_in_transit_rupees"]],
            ["Less: payments in the books not yet presented", -x["payments_not_yet_presented_rupees"]], ["Adjusted balance as per bank", x["adjusted_balance_per_bank_rupees"]],
            ["Balance as per cash book", x["balance_per_books_rupees"]], ["Add: bank credits not in the books", x["bank_credits_not_in_books_rupees"]],
            ["Less: bank debits not in the books", -x["bank_debits_not_in_books_rupees"]], ["Other corrections (recorded differently, entered twice)",
             round(x["books_corrections_rupees"] - x["bank_credits_not_in_books_rupees"] + x["bank_debits_not_in_books_rupees"], 2)],
            ["Corrected balance as per cash book", x["corrected_balance_per_books_rupees"]]]
    b.append({"type": "table", "caption": "Bank reconciliation statement", "columns": money(["Item", "Amount (Rs)"]), "rows": rows})
    for key, cap in (("payments_not_yet_presented", "Payments not yet presented"), ("receipts_in_transit", "Receipts in transit"),
                     ("bank_debits_not_in_books", "Bank debits not in the books"), ("bank_credits_not_in_books", "Bank credits not in the books"),
                     ("entered_twice_in_books", "Entered twice in the books")):
        if x[key]:
            b.append({"type": "table", "caption": cap, "columns": money(["Date", "Ref", "Narration", "Amount (Rs)"]),
                      "rows": [[d["date"], d["ref"], d["narration"][:40], d["amount_rupees"]] for d in x[key][:40]]})
    if x["amount_recorded_differently"]:
        b.append({"type": "table", "caption": "Recorded at a different amount", "columns": money(["Ref", "Narration", "In books (Rs)", "In bank (Rs)", "Difference (Rs)"]),
                  "rows": [[m["ref"], m["narration"][:30], m["in_books_rupees"], m["in_bank_rupees"], m["difference_rupees"]] for m in x["amount_recorded_differently"]]})
    b.append({"type": "note", "text": "Matched on reference, direction and amount; entries with no reference are matched on amount and date within 10 days and listed for confirmation. "
                                      "Prepared for the owner and the CA to review: nothing in either file was changed."})
    return b


def excel_sheets(x: dict) -> list:
    rows = lambda key: [[d["date"], d["ref"], d["narration"], d["amount_rupees"]] for d in x[key]]
    brs = [["Balance as per bank statement", x["balance_per_bank_rupees"]], ["Add: receipts in transit", x["receipts_in_transit_rupees"]],
           ["Less: payments not yet presented", -x["payments_not_yet_presented_rupees"]], ["Adjusted balance as per bank", x["adjusted_balance_per_bank_rupees"]],
           ["Balance as per cash book", x["balance_per_books_rupees"]], ["Add: bank credits not in books", x["bank_credits_not_in_books_rupees"]],
           ["Less: bank debits not in books", -x["bank_debits_not_in_books_rupees"]], ["Corrected balance as per cash book", x["corrected_balance_per_books_rupees"]],
           ["Reconciles", "Yes" if x["reconciles"] else f"No, differs by {x['difference_rupees']}"]]
    cols = ["Date", "Ref", "Narration", "Amount (Rs)"]
    return [("BRS", ["Item", "Amount (Rs)"], brs), ("Payments not presented", cols, rows("payments_not_yet_presented")), ("Receipts in transit", cols, rows("receipts_in_transit")),
            ("Bank debits not in books", cols, rows("bank_debits_not_in_books")), ("Bank credits not in books", cols, rows("bank_credits_not_in_books")),
            ("Recorded differently", ["Ref", "Narration", "Direction", "In books (Rs)", "In bank (Rs)", "Difference (Rs)"],
             [[m["ref"], m["narration"], m["direction"], m["in_books_rupees"], m["in_bank_rupees"], m["difference_rupees"]] for m in x["amount_recorded_differently"]]),
            ("Entered twice", cols, rows("entered_twice_in_books")), ("Matched without reference", cols + ["Bank date"],
             [[d["date"], d["ref"], d["narration"], d["amount_rupees"], d["bank_date"]] for d in x["matched_without_reference"]])]


async def bank_reconcile(app, ctx, args: dict) -> dict:
    from src.agent import actions
    refs = [args.get("book_file_ref"), args.get("bank_file_ref")]
    if not all(isinstance(r, str) and r for r in refs) or refs[0] == refs[1]:
        return {"error": "give book_file_ref (the cash/bank book from the books or Tally) and bank_file_ref (the bank statement): two different files"}
    as_on = None
    if args.get("as_on"):
        as_on = parse_date(args["as_on"])
        if as_on is None:
            return {"error": "as_on must be a date like 2026-10-31"}
    parsed = []
    for ref, role, cols in zip(refs, ("books", "bank"), (args.get("book_columns"), args.get("bank_columns"))):
        data, _, name = await actions._fetch(app, ref, ctx)
        p = parse_file(name, data, role, cols if isinstance(cols, dict) else None)
        if "question" in p:
            return {**p, "how_to_answer": "after the owner answers, call bank_reconcile again with book_columns / bank_columns for the file concerned"}
        parsed.append(p)
    res = reconcile(parsed[0], parsed[1], as_on)
    if res["doubt"] and not args.get("owner_confirmed"):
        return {"question": " ".join(res["doubt"]), "read": [parsed[0]["read"], parsed[1]["read"]],
                "next": ("Do NOT report these figures and do not compute them yourself. Tell the owner in one short message what looks wrong and how "
                         "each file was read, and ask whether they are the right files. If they name a column, call again with book_columns / "
                         "bank_columns; if they say the files are right, call again with owner_confirmed=true.")}
    res.pop("doubt")
    res["files"] = {"book": parsed[0]["filename"], "bank": parsed[1]["filename"]}
    res["how_files_were_read"] = [parsed[0]["brief"], parsed[1]["brief"]]
    res["notes"] = parsed[0]["notes"] + parsed[1]["notes"]
    res["summary_lines"] = summary_lines(res)
    full = dict(res)
    if not full["needs"] and args.get("report", True):
        out = await ca_reports.deliver(app, ctx, title="Bank reconciliation statement", subtitle=f"{parsed[0]['filename']} against {parsed[1]['filename']}", blocks=blocks(full),
                                       xl_name="Bank_reconciliation.xlsx", sheets=excel_sheets(full), caption="Bank reconciliation statement", send=bool(args.get("send", True)))
        res.update({"files_made": out["files"], "files_sent_to_owner": out["sent"], "files_not_sent": out["not_sent"], "_new_files": out["_new_files"], "file_refs": out["file_refs"]})
    res["next"] = ("Tell the owner the result in their language using summary_lines (the figures are final: quote them, never recompute them or redo this with code). "
                   + ("The statement (PDF) and the full Excel have already been sent. " if res.get("files_sent_to_owner") else "")
                   + ("Ask the owner for what 'needs' says, then call this again. " if full["needs"] else "")
                   + "The books must be corrected by the owner or their accountant for the bank-only items, the differing amount and the double entry: say so, do not do it.")
    return ca_reports.compact(res, ("summary_lines", "next", "files_sent_to_owner", "files_not_sent", "needs", "reconciles", "balance_per_books_rupees",
                                    "balance_per_bank_rupees", "corrected_balance_per_books_rupees", "adjusted_balance_per_bank_rupees", "counts"))
