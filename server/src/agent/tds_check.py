"""TDS check on a table of payments in one call: what should have been deducted, what was, where it is short and where it is too much.

The OWNER'S rules are the input (rates per section, the vendor-type rate where it differs, a per-payment threshold, the no-PAN rate):
the tool does the arithmetic and never decides a rate. Rules it applies, in this order, for each payment:
  1. the section has no rate given -> the row is listed as "no rate given", not guessed
  2. the payment is at or below the section's threshold -> no TDS (even without a PAN: the higher no-PAN rate applies only where TDS applies)
  3. otherwise the rate (by vendor type when given as a table); no PAN (blank, NA) -> the higher of that rate and the no-PAN rate
  4. whole rupees, half up
Short = deducted is more than Rs 1 below what was due; excess = more than Rs 1 above. It reads the file and changes nothing.
"""
import re
from decimal import ROUND_HALF_UP, Decimal

from src.agent import ca_reports
from src.agent.ca_reports import rs
from src.agent import tables

F = tables.Field
SCHEMA = tables.Schema(what="payments table", key=("section", "amount"), fields=(
    F("voucher", "id", ("voucher", "voucher number", "payment number", "reference number", "bill number", "invoice number", "document number"),
      label="the voucher number"),
    F("date", "date", ("date", "payment date", "date of payment", "date of payment credit", "voucher date", "bill date", "paid on", "date of credit"),
      avoid=("due",), label="the payment date"),
    F("vendor", "text", ("vendor", "vendor name", "party", "party name", "deductee", "deductee name", "name of deductee", "supplier", "supplier name",
                         "name", "account", "payee"), label="the vendor"),
    F("vendor_type", "text", ("vendor type", "deductee type", "type", "category", "status", "deductee status", "constitution", "entity type",
                              "party type"), label="the vendor type"),
    F("pan", "pan", ("pan", "pan number", "deductee pan", "vendor pan", "party pan"), label="the PAN"),
    F("section", "section", ("section", "tds section", "section code", "nature of payment", "tds nature", "under section"), required=True,
      label="the TDS section"),
    F("amount", "money", ("gross amount", "amount", "payment", "gross", "amount paid", "payment amount", "gross payment", "amount paid credited",
                          "amount credited", "bill amount", "paid amount", "taxable amount|0.9"), required=True,
      avoid=("tds", "tax", "deducted", "net", "rate", "percent"), label="the gross amount"),
    F("deducted", "money", ("tds", "tds deducted", "tds amount", "tax deducted", "deducted", "tds deducted amount"), required=True,
      avoid=("rate", "percent", "section"), label="the TDS deducted"),
))


def parse_file(filename: str, data: bytes, columns: dict | None = None, pan_ok: bool = False) -> dict:
    """{rows, cols, sheet, filename, read, notes} or the question to ask the owner. Without a PAN column every payment would be taxed at the
    no-PAN rate, so that is asked too, unless the owner has said every vendor has a PAN (pan_ok)."""
    t = tables.read(filename, data, SCHEMA, columns)
    if t.blocking:
        return {**t.ask(), "error": " ".join(t.blocking)}
    if not t.has("pan") and not pan_ok:
        return {**t.ask(f"I could not find a PAN column in {filename}. Without it every payment would be treated as having no PAN (the higher "
                        "rate). Which column has the PAN, or does every vendor have a PAN?"), "error": "no PAN column"}
    out = []
    for x in t.rows:
        if not x["amount"] or x["amount"] <= 0:
            continue
        out.append({"row": x["_row"], "voucher": x["voucher"], "date": x["date"].isoformat() if x["date"] else "", "vendor": x["vendor"],
                    "vendor_type": x["vendor_type"], "pan": x["pan"] if t.has("pan") else "ASSUMED", "section": x["section"], "amount": x["amount"],
                    "deducted": abs(x["deducted"] or 0)})
    notes = list(t.notes)
    if not t.has("pan"):
        notes.append(f"{filename} has no PAN column; as you said, every vendor was treated as having a PAN.")
    return {"rows": out, "cols": set(t.cols), "sheet": t.sheet, "filename": filename, "read": t.describe(), "brief": t.brief(), "notes": notes}


def _rate(rates: dict, section: str, vendor_type: str):
    """The rate for this section and vendor type. A table by vendor type may key a rate as the owner wrote it: 'Individual/HUF' or 'Individual, HUF'
    covers both, case does not matter, and 'others'/'default' catches the rest. None when nothing matches (the row is then listed, not guessed)."""
    r = rates.get(section)
    if not isinstance(r, dict):
        return r
    table = {}
    for key, value in r.items():
        for part in re.split(r"\s*(?:/|,|&|\bor\b|\band\b)\s*", str(key).strip().lower()):
            if part:
                table[part] = value
    vt = vendor_type.strip().lower()
    if vt in table:
        return table[vt]
    if len(vt) >= 3:
        for part, value in table.items():                 # 'Individuals' / 'Indiv.' for 'individual'
            if len(part) >= 3 and (vt.startswith(part) or part.startswith(vt)):
                return value
    return next((table[k] for k in ("others", "other", "default", "all", "rest") if k in table), None)


def why_no_rate(rates: dict, row: dict) -> str:
    r = rates.get(row["section"])
    if isinstance(r, dict):
        given = ", ".join(str(k) for k in r)
        return f"vendor type '{row['vendor_type'] or 'blank'}' is not in the {row['section']} rates you gave ({given})"
    return f"no rate was given for section {row['section']}"


def check(rows: list[dict], rates: dict, thresholds: dict, no_pan_rate: float) -> dict:
    rates = {str(k).strip().upper(): v for k, v in (rates or {}).items()}
    th = {str(k).strip().upper(): float(v) * 100 for k, v in (thresholds or {}).items()}          # rupees -> paise
    out, no_rate = [], []
    for r in rows:
        rate = _rate(rates, r["section"], r["vendor_type"])
        if rate is None:
            no_rate.append({**r, "why": why_no_rate(rates, r)})
            continue
        if r["section"] in th and r["amount"] <= th[r["section"]]:
            due, why = 0, f"at or below the {r['section']} threshold"
        else:
            has_pan = r["pan"].strip().upper() not in ("", "NA", "N/A", "NOT AVAILABLE", "NONE", "-", "NAN")
            pct = float(rate) if has_pan else max(float(rate), float(no_pan_rate))
            due = int((Decimal(r["amount"]) / 100 * Decimal(str(pct)) / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) * 100
            why = f"{pct:g}%" + ("" if has_pan else " (no PAN)")
        out.append({**r, "due": due, "why": why, "diff": due - r["deducted"]})
    short = [x for x in out if x["diff"] > 100]
    excess = [x for x in out if x["diff"] < -100]
    doubt = []
    if len(out) >= 10 and len(short) / len(out) >= 0.6:
        doubt.append(f"{len(short)} of {len(out)} payments come out short. That is far more than usual, so a column (TDS deducted, gross amount, "
                     "section or PAN) or a rate may be wrong.")
    return {"rows": out, "short": short, "excess": excess, "no_rate": no_rate, "doubt": doubt}


def _row(x):
    return {"voucher": x["voucher"], "vendor": x["vendor"], "section": x["section"], "gross_rupees": x["amount"] / 100, "due_rupees": x["due"] / 100,
            "deducted_rupees": x["deducted"] / 100, "difference_rupees": x["diff"] / 100, "basis": x["why"]}


def summary_lines(res: dict, rules: dict) -> list[str]:
    due, ded = sum(x["due"] for x in res["rows"]) / 100, sum(x["deducted"] for x in res["rows"]) / 100
    s, e = res["short"], res["excess"]
    L = [f"Checked {len(res['rows'])} payments with the rules you gave: {rules['summary']}.",
         f"TDS that should have been deducted: {rs(due)}. Deducted: {rs(ded)}.",
         f"Short deducted: {len(s)} payments, {rs(sum(x['diff'] for x in s) / 100)}." + (" Examples: " + "; ".join(f"{x['voucher']} {x['vendor']} {x['section']} short {rs(x['diff'] / 100)} ({x['why']})" for x in sorted(s, key=lambda x: -x["diff"])[:4]) + "." if s else ""),
         f"Deducted too much: {len(e)} payments, {rs(-sum(x['diff'] for x in e) / 100)}." + (" Examples: " + "; ".join(f"{x['voucher']} {x['vendor']} {x['section']} excess {rs(-x['diff'] / 100)}" for x in sorted(e, key=lambda x: x['diff'])[:4]) + "." if e else "")]
    if res["no_rate"]:
        reasons: dict[str, int] = {}
        for x in res["no_rate"]:
            reasons[x["why"]] = reasons.get(x["why"], 0) + 1
        L.append(f"{len(res['no_rate'])} payments have NO rate and are left OUT of the totals above, so they are incomplete: " + "; ".join(f"{n} where {why}" for why, n in reasons.items())
                 + ". Say this to the owner with the reason, and ask for the missing rate.")
    return L


async def tds_check(app, ctx, args: dict) -> dict:
    from src.agent import actions
    ref = args.get("file_ref")
    if not isinstance(ref, str) or not ref:
        return {"error": "give file_ref: the payments table (voucher, vendor, PAN, section, gross amount, TDS deducted) as Excel or CSV"}
    rates = args.get("rates")
    if not isinstance(rates, dict) or not rates:
        return {"error": "give rates: the owner's rate per section, e.g. {\"194C\": {\"Individual\": 1, \"Company\": 2}, \"194J\": 10}. If they did not say, ask them (or the CA): do not guess a rate."}
    th = args.get("thresholds") if isinstance(args.get("thresholds"), dict) else {}
    try:
        no_pan = float(args.get("no_pan_rate") if args.get("no_pan_rate") is not None else 20)
    except (TypeError, ValueError):
        return {"error": "no_pan_rate must be a number such as 20"}
    data, _, name = await actions._fetch(app, ref, ctx)
    cols = args.get("columns") if isinstance(args.get("columns"), dict) else None
    p = parse_file(name, data, cols, pan_ok=bool(args.get("every_vendor_has_pan")))
    if "question" in p:
        return {**p, "how_to_answer": "after the owner answers, call tds_check again with columns={field: column}, or every_vendor_has_pan=true "
                                      "if they say every vendor has a PAN"}
    res = check(p["rows"], rates, th, no_pan)
    if res["doubt"] and not args.get("owner_confirmed"):
        return {"question": " ".join(res["doubt"]), "read": p["read"], "rules_used_so_far": rates,
                "next": ("Do NOT report these figures. Tell the owner in one short message how the file was read and the rates used, and ask whether "
                         "a column or a rate is wrong. Call again with the corrected columns / rates, or with owner_confirmed=true if they say it is right.")}
    rules = {"summary": "; ".join(f"{k} {v if not isinstance(v, dict) else ', '.join(f'{a} {b}%' for a, b in v.items())}" + ("%" if not isinstance(v, dict) else "") for k, v in rates.items())
             + (f"; no TDS at or below {', '.join(f'{k} Rs {v:,.0f}' for k, v in th.items())}" if th else "; NO per-payment limit was given, so payments of every size are taxed")
             + f"; no PAN: {no_pan:g}% or the rate if higher"}
    out = {"summary_lines": summary_lines(res, rules) + [f"Please note: {n}" for n in p["notes"][:3]], "rules_used": rules["summary"],
           "how_the_file_was_read": p["brief"], "payments_checked": len(res["rows"]),
           "expected_tds_rupees": sum(x["due"] for x in res["rows"]) / 100, "deducted_tds_rupees": sum(x["deducted"] for x in res["rows"]) / 100,
           "short_count": len(res["short"]), "short_rupees": sum(x["diff"] for x in res["short"]) / 100,
           "excess_count": len(res["excess"]), "excess_rupees": -sum(x["diff"] for x in res["excess"]) / 100,
           "short": [_row(x) for x in sorted(res["short"], key=lambda x: -x["diff"])], "excess": [_row(x) for x in sorted(res["excess"], key=lambda x: x["diff"])],
           "no_rate_given_rows": len(res["no_rate"])}
    if args.get("report", True):
        cols = ["Voucher", "Vendor", "Section", "Gross (Rs)", "Due (Rs)", "Deducted (Rs)", "Difference (Rs)", "Basis"]
        tab = lambda xs: [[x["voucher"], x["vendor"], x["section"], x["amount"] / 100, x["due"] / 100, x["deducted"] / 100, x["diff"] / 100, x["why"]] for x in xs]
        sheets = [("Short deducted", cols, tab(sorted(res["short"], key=lambda x: -x["diff"]))), ("Deducted too much", cols, tab(sorted(res["excess"], key=lambda x: x["diff"]))),
                  ("All payments", cols, tab(res["rows"])), ("Rules used", ["Rule"], [[rules["summary"]]])]
        money = lambda cs: [{"label": c, "kind": "money", "align": "right"} if c.endswith("(Rs)") else {"label": c} for c in cs]
        blocks = [{"type": "stats", "items": [{"label": "Should have been", "value": rs(out["expected_tds_rupees"])}, {"label": "Deducted", "value": rs(out["deducted_tds_rupees"])},
                                              {"label": "Short", "value": f"{len(res['short'])} / {rs(out['short_rupees'])}", "tone": "bad" if res["short"] else "good"},
                                              {"label": "Too much", "value": f"{len(res['excess'])} / {rs(out['excess_rupees'])}", "tone": "bad" if res["excess"] else "good"}]},
                  {"type": "note", "text": "Rules applied: " + rules["summary"] + ". Prepared for the owner and the CA to review; nothing in the file was changed."}]
        if res["short"]:
            blocks.insert(1, {"type": "table", "caption": "Short deducted", "columns": money(cols), "rows": tab(sorted(res["short"], key=lambda x: -x["diff"]))[:40]})
        d = await ca_reports.deliver(app, ctx, title="TDS check", subtitle=name, blocks=blocks, xl_name="TDS_check.xlsx", sheets=sheets, caption="TDS check", send=bool(args.get("send", True)))
        out.update({"files_made": d["files"], "files_sent_to_owner": d["sent"], "files_not_sent": d["not_sent"], "_new_files": d["_new_files"], "file_refs": d["file_refs"]})
    out["next"] = ("Tell the owner the result in their language using summary_lines (the figures are final: quote them, never recompute them or redo this with code). "
                   + ("The PDF and the full Excel (short, excess and every payment) have already been sent. " if out.get("files_sent_to_owner") else "")
                   + "FIRST compare rules_used with what the owner said: every rate, any limit below which a payment has no TDS ('30,000 ya kam pe TDS nahi'), the no-PAN rate. "
                     "If something the owner said is missing or different there, call tds_check again with the corrected rules BEFORE you answer, and never tell the owner a rule "
                     "was applied that rules_used does not show. Then state the rules used and ask the CA to confirm them; a payment at or below a limit has no TDS even without a PAN.")
    return ca_reports.compact(out, ("summary_lines", "next", "files_sent_to_owner", "files_not_sent", "rules_used", "payments_checked", "expected_tds_rupees", "deducted_tds_rupees",
                                    "short_count", "short_rupees", "excess_count", "excess_rupees"), cap=6)
