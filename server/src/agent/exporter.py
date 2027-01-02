"""The export desk's rules and arithmetic, for people in India paid from abroad (freelancers, agencies, exporters of services):
export invoices under a Letter of Undertaking, payment proofs (FIRA / e-FIRC), matching payments to invoices, the deadlines that
follow, the GSTR-1 upload file, the monthly export declaration (EDF) for the bank and the income-tax set-aside.

Pure: no database, no network, no model. Every figure the person sees comes from here, never from the model's own arithmetic.
The rules carry the date they were checked; anything near a limit says to confirm with their CA.

The same file is Smara Desktop's src/smara/export_core.py: change both together (a test on each side checks they are equal)."""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

CHECKED = "29 Dec 2026"
RULES = {
    # FEMA (Export of Goods and Services) Regulations 2026 as amended in Sep 2026: services billed in foreign currency must be paid
    # within 9 months of the invoice (12 when billed or settled in rupees). The bank can extend it on a reasoned request.
    "realise_months": 9, "realise_months_inr": 12,
    # CGST Rule 96A: under an LUT, payment must come within one year of the invoice, else IGST is due with interest.
    "lut_pay_months": 12,
    # The monthly EDF for services: within 30 days after the end of the month the invoice was raised in.
    "edf_days": 30,
    # Income-tax Act 2025 section 58 (was 44ADA): 50% of a professional's receipts is the income, up to Rs 50 lakh of receipts,
    # Rs 75 lakh when cash receipts are at most 5%. Advance tax in one instalment by 15 March.
    "presumptive_share": Decimal("0.5"), "presumptive_limit": 5_000_000, "presumptive_limit_noncash": 7_500_000,
    # New regime, tax year 2026-27 (unchanged by Budget 2026): slabs, rebate up to Rs 12 lakh of income, 4% cess.
    "slabs": ((400_000, 0), (800_000, 5), (1_200_000, 10), (1_600_000, 15), (2_000_000, 20), (2_400_000, 25), (None, 30)),
    "rebate_upto": 1_200_000, "cess_pct": 4, "advance_tax_from": 10_000,
}
SOURCES = ("FEMA (Export of Goods and Services) Regulations 2026, as amended Sep 2026", "CGST Rules 46 and 96A",
           "Income-tax Act 2025 section 58 (was 44ADA)", "new tax regime slabs for tax year 2026-27")
LUT_WORDS = "SUPPLY MEANT FOR EXPORT OF SERVICES UNDER LETTER OF UNDERTAKING WITHOUT PAYMENT OF INTEGRATED TAX"
OVERSEAS_POS = "96"          # GST place-of-supply code for a supply outside India ('Other Countries')
CURRENCIES = {"USD", "EUR", "GBP", "AUD", "CAD", "SGD", "AED", "CHF", "JPY", "NZD", "SEK", "NOK", "DKK", "HKD", "SAR", "ZAR", "INR"}
INVOICE_NO = re.compile(r"^[A-Za-z0-9/-]{1,16}$")          # Rule 46: up to 16 characters, letters, digits, '/' and '-'
GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_GST_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_ok(value) -> bool:
    """The GSTIN's shape and its last character, the check digit every real GSTIN carries: a mistyped one almost never passes, and
    the portal refuses a GSTR-1 file with one in it."""
    g = str(value or "").upper()
    if not GSTIN.match(g):
        return False
    total = 0
    for i, ch in enumerate(g[:14]):
        x = _GST_ALPHABET.index(ch) * (1 if i % 2 == 0 else 2)
        total += x // 36 + x % 36
    return _GST_ALPHABET[(36 - total % 36) % 36] == g[14]
def gstin_problem(value) -> str:
    """"" for a GSTIN that passes, else what is wrong in words: its shape, or which last character the check digit should be."""
    g = str(value or "").strip().upper()
    if not GSTIN.match(g):
        return "not a GSTIN (2-digit state, 10-character PAN, entity number, Z, check character)"
    if gstin_ok(g):
        return ""
    total = 0
    for i, ch in enumerate(g[:14]):
        x = _GST_ALPHABET.index(ch) * (1 if i % 2 == 0 else 2)
        total += x // 36 + x % 36
    return f"wrong check character: the 15th should be {_GST_ALPHABET[(36 - total % 36) % 36]}, not {g[14]}"


B2CL_ABOVE = 100_000          # an inter-state sale to an unregistered buyer above this goes to B2C (Large), from Aug 2024
FEE_SHARE = Decimal("0.08")   # a payment short of the invoice by at most this share is the bank's or platform's charges


def money(x) -> Decimal:
    return Decimal(str(x if x not in (None, "") else 0)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def rs(x) -> str:
    """Indian grouping: 1234567.5 -> 12,34,567.50."""
    d = money(x)
    sign, whole, frac = ("-" if d < 0 else ""), f"{abs(d):.2f}".split(".")[0], f"{abs(d):.2f}".split(".")[1]
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = f"{head},{tail}"
    return f"{sign}{whole}.{frac}"


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def fy_of(d: date) -> str:
    """'2026-27' for any date from 1 Apr 2026 to 31 Mar 2027."""
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[2:]}"


def fy_start(fy: str) -> date:
    return date(int(fy[:4]), 4, 1)


def month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def parse_day(v) -> date | None:
    if isinstance(v, date):
        return v
    s = str(v or "").strip()
    for pat in (r"^(\d{4})-(\d{1,2})-(\d{1,2})$", r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$"):
        m = re.match(pat, s)
        if m:
            a, b, c = (int(g) for g in m.groups())
            try:
                return date(a, b, c) if pat.startswith("^(\\d{4})") else date(c, b, a)
            except ValueError:
                return None
    return None


# ---------------------------------------------------------------------------------------------------------------- invoices

def next_number(prefix: str, fy: str, used: list[str]) -> str:
    """The next number in the series for this financial year: EXP-26-27-001, unique and in order (Rule 46). No '/' in it, so the
    number and its PDF's file name are the same: with 'EXP/26-27/001' on the invoice and 'EXP-26-27-001.pdf' on disk, the model told
    the owner 'EXP/26-27-001' in two runs of two (29 Dec 2026)."""
    prefix = re.sub(r"[^A-Za-z0-9-]", "", prefix or "EXP")[:5] or "EXP"
    stem = f"{prefix}-{fy[2:4]}-{fy[5:7]}-"
    taken = [int(n[len(stem):]) for n in used if n.startswith(stem) and n[len(stem):].isdigit()]
    return f"{stem}{(max(taken) + 1) if taken else 1:03d}"


def invoice_problems(profile: dict, inv: dict) -> list[str]:
    """What stops a valid export invoice. Each line says what to ask the person for."""
    out = []
    for key, what in (("legal_name", "your name or business name"), ("address", "your address"), ("gstin", "your GSTIN")):
        if not str(profile.get(key) or "").strip():
            out.append(f"{what} (once; it is kept for every invoice)")
    if profile.get("gstin") and not gstin_ok(profile["gstin"]):
        out.append("a valid GSTIN: the one saved fails the GSTIN check (likely a typo)")
    if not str(inv.get("client") or "").strip():
        out.append("the client's name")
    if not str(inv.get("country") or "").strip():
        out.append("the client's country")
    if str(inv.get("currency") or "").upper() not in CURRENCIES:
        out.append("the currency (USD, EUR, GBP, ...)")
    if money(inv.get("amount")) <= 0:
        out.append("the amount billed")
    if str(inv.get("currency") or "").upper() != "INR" and money(inv.get("rate")) <= 0:
        out.append("the exchange rate in rupees for one unit of the currency on the invoice date (the RBI reference rate, or the "
                   "rate their bank uses, as they prefer)")
    if not str(inv.get("description") or "").strip():
        out.append("what the work was (one line)")
    return out


def lut_for(profile: dict, fy: str) -> dict | None:
    for lut in profile.get("luts") or []:
        if lut.get("fy") == fy and str(lut.get("arn") or "").strip():
            return lut
    return None


def invoice_record(profile: dict, inv: dict, number: str, day: date) -> dict:
    """The invoice as kept: rupee value at the given rate, the LUT it is under, and its two deadlines."""
    cur = str(inv["currency"]).upper()
    amount = money(inv["amount"])
    rate = Decimal("1") if cur == "INR" else Decimal(str(inv["rate"]))
    fy = fy_of(day)
    lut = lut_for(profile, fy)
    return {"number": number, "date": day.isoformat(), "fy": fy, "client": str(inv["client"]).strip()[:120],
            "client_address": str(inv.get("client_address") or "").strip()[:300], "country": str(inv["country"]).strip()[:60],
            "currency": cur, "amount": str(amount), "rate": str(rate), "inr_value": str(money(amount * rate)),
            "sac": str(inv.get("sac") or profile.get("sac") or "").strip()[:8], "description": str(inv["description"]).strip()[:300],
            "gst_rate": str(profile.get("gst_rate") or 18), "under_lut": bool(lut), "lut_arn": (lut or {}).get("arn", ""),
            "purpose_code": str(inv.get("purpose_code") or profile.get("purpose_code") or "").strip()[:6],
            "realise_by": add_months(day, RULES["realise_months_inr" if cur == "INR" else "realise_months"]).isoformat(),
            "lut_pay_by": add_months(day, RULES["lut_pay_months"]).isoformat()}


def invoice_blocks(profile: dict, rec: dict) -> list[dict]:
    """The invoice's page (make_document custom blocks), with what Rule 46 asks of an export invoice."""
    fx = rec["currency"] != "INR"
    head = [[profile.get("legal_name", ""), f"Invoice {rec['number']}"],
            [profile.get("address", ""), f"Date: {date.fromisoformat(rec['date']).strftime('%d %b %Y')}"],
            [f"GSTIN: {profile.get('gstin', '')}", "Place of supply: Outside India (96 - Other Countries)"]]
    lines = [["1", rec["description"], rec["sac"] or "-", f"{rec['currency']} {rs(rec['amount'])}"]]
    blocks = [{"type": "table", "columns": [{"label": ""}, {"label": ""}], "rows": head},
              {"type": "heading", "text": "Bill to"},
              {"type": "paragraph", "text": "\n".join(x for x in (rec["client"], rec["client_address"], f"Country: {rec['country']}") if x)},
              {"type": "table", "columns": [{"label": "#"}, {"label": "Description of service"}, {"label": "SAC"}, {"label": "Amount"}],
               "rows": lines, "total_row": ["", "Total", "", f"{rec['currency']} {rs(rec['amount'])}"]}]
    tax = [["Taxable value", f"Rs {rs(rec['inr_value'])}" + (f" (at Rs {rec['rate']} per {rec['currency']})" if fx else "")],
           [f"IGST @ {rec['gst_rate']}%", "Nil (export under LUT)" if rec["under_lut"] else "Rs " + rs(money(rec["inr_value"]) * money(rec["gst_rate"]) / 100)]]
    blocks.append({"type": "keyvalues", "items": [{"label": a, "value": b} for a, b in tax]})
    if rec["under_lut"]:
        blocks.append({"type": "note", "text": f"{LUT_WORDS}. LUT ARN {rec['lut_arn']} (FY {rec['fy']})."})
    if profile.get("bank_details"):
        blocks.append({"type": "paragraph", "text": "Payment details:\n" + str(profile["bank_details"])[:600]})
    blocks.append({"type": "signature", "text": f"For {profile.get('legal_name', '')}"})
    return blocks


# ---------------------------------------------------------------------------------------------------------------- payments

def _words(s: str) -> set[str]:
    stop = {"ltd", "llc", "inc", "limited", "pvt", "private", "co", "corp", "the", "gmbh", "plc", "pty", "bv", "llp", "sa"}
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) > 1 and w not in stop}


def same_payer(payer: str, client: str) -> bool:
    a, b = _words(payer), _words(client)
    return bool(a and b) and (a <= b or b <= a or len(a & b) / min(len(a), len(b)) >= 0.5)


def open_amount(inv: dict, receipts: list[dict]) -> Decimal:
    """What is still to come on an invoice: its amount less what payments settled, counting the bank or platform charges kept
    on the way (the invoice is realised in full when the shortfall is those charges)."""
    paid = sum((money(a["amount"]) + money(a.get("charges") or 0) for r in receipts for a in (r.get("allocations") or [])
                if a.get("invoice") == inv["number"]), Decimal(0))
    return money(inv["amount"]) - paid


def _settle(chosen: list[tuple[dict, Decimal]], amt: Decimal) -> list[dict]:
    """Allocations of a payment over invoices (oldest first); when the payment is short by no more than the charges a bank
    keeps (FEE_SHARE), the shortfall is recorded as charges on the invoices it leaves open, so they count as settled."""
    total = sum((o for _, o in chosen), Decimal(0))
    covers = total * (1 - FEE_SHARE) <= amt
    left, out = amt, []
    for i, o in sorted(chosen, key=lambda x: x[0]["date"]):
        take = min(o, left)
        left -= take
        a = {"invoice": i["number"], "amount": str(take)}
        if covers and o > take:
            a["charges"] = str(o - take)
        if take > 0 or a.get("charges"):
            out.append(a)
    return out


def match(receipt: dict, invoices: list[dict], receipts: list[dict]) -> dict:
    """Which open invoice(s) a payment settles. Same currency, the payer is the client, and the amount is the open amount less at
    most FEE_SHARE of charges; else one invoice of that client part-paid; else two to four of its invoices together. Anything
    with more than one answer is not matched: it comes back as choices for the person."""
    cur, amt = receipt["currency"], money(receipt["amount"])
    open_ = [(i, open_amount(i, receipts)) for i in invoices if i["currency"] == cur and i.get("status") != "cancelled"]
    open_ = [(i, o) for i, o in open_ if o > 0]
    theirs = [(i, o) for i, o in open_ if same_payer(receipt.get("payer", ""), i["client"])]
    pool = theirs or [(i, o) for i, o in open_ if not receipt.get("payer")]

    def fits(total: Decimal) -> bool:
        return total * (1 - FEE_SHARE) <= amt <= total * Decimal("1.005")

    one = [(i, o) for i, o in pool if fits(o)]
    if len(one) == 1:
        i, o = one[0]
        return {"allocations": _settle([(i, o)], amt), "charges": str(max(o - amt, Decimal(0))), "how": "one invoice"}
    if len(one) > 1:
        return {"allocations": [], "choices": [i["number"] for i, _ in one], "how": "several invoices fit this amount"}
    if len(theirs) >= 2:
        from itertools import combinations
        sets = [c for n in range(2, min(4, len(theirs)) + 1) for c in combinations(theirs, n) if fits(sum((o for _, o in c), Decimal(0)))]
        if len(sets) == 1:
            out = _settle(list(sets[0]), amt)
            total = sum((o for _, o in sets[0]), Decimal(0))
            return {"allocations": out, "charges": str(max(total - amt, Decimal(0))), "how": f"{len(out)} invoices together"}
        if len(sets) > 1:
            return {"allocations": [], "choices": [[i["number"] for i, _ in c] for c in sets[:5]], "how": "more than one set of invoices fits"}
    if len(theirs) == 1 and amt < theirs[0][1]:
        i, o = theirs[0]
        return {"allocations": [{"invoice": i["number"], "amount": str(amt)}], "charges": "0", "how": "part payment"}
    return {"allocations": [], "choices": [i["number"] for i, _ in theirs[:5]], "how": "no invoice fits"}


# ---------------------------------------------------------------------------------------------------------------- the review

def review(profile: dict, invoices: list[dict], receipts: list[dict], today: date) -> list[dict]:
    """Everything that needs the person, most urgent first: {level: act_now|soon|info, what, why}."""
    out: list[dict] = []
    fy = fy_of(today)
    live = [i for i in invoices if i.get("status") != "cancelled"]
    if any(i["fy"] == fy for i in live) and not lut_for(profile, fy):
        out.append({"level": "act_now", "what": f"No LUT recorded for FY {fy}",
                    "why": "Exports without an LUT need IGST paid. If you filed one, tell me its ARN; if not, file it (form RFD-11) on the GST portal."})
    if today.month == 3 and not lut_for(profile, fy_of(date(today.year, 4, 1))):
        out.append({"level": "soon", "what": f"LUT for FY {fy_of(date(today.year, 4, 1))}",
                    "why": "An LUT lasts one financial year: file the next one before your first invoice after 1 April."})
    for i in sorted(live, key=lambda x: x["date"]):
        left = open_amount(i, receipts)
        if left <= 0:
            continue
        for key, label in (("lut_pay_by", "GST (Rule 96A)"), ("realise_by", "RBI (FEMA)")):
            if key == "lut_pay_by" and not i.get("under_lut"):
                continue
            due = date.fromisoformat(i[key])
            days = (due - today).days
            if days < 0:
                out.append({"level": "act_now", "what": f"{i['number']} ({i['client']}, {i['currency']} {rs(left)} unpaid) is past the {label} deadline of {due:%d %b %Y}",
                            "why": ("Under the LUT, IGST with interest is now due on it; ask your CA." if key == "lut_pay_by"
                                    else "Ask your bank (AD bank) for an extension, with the reason.")})
            elif days <= 30:
                out.append({"level": "soon", "what": f"{i['number']} ({i['client']}, {i['currency']} {rs(left)} unpaid): {days} days to the {label} deadline ({due:%d %b %Y})",
                            "why": "Chase the client, or ask your bank for more time before the date."})
    for r in receipts:
        if not r.get("allocations"):
            out.append({"level": "soon", "what": f"Payment of {r['currency']} {rs(r['amount'])} from {r.get('payer') or 'unknown'} on {r['date']} has no invoice",
                        "why": "Every export payment needs its invoice: tell me which invoice it was for, or make one."})
        elif not str(r.get("fira_no") or "").strip() and not r.get("file_ref"):
            out.append({"level": "info", "what": f"No FIRA / e-FIRC kept for the {r['currency']} {rs(r['amount'])} received on {r['date']}",
                        "why": "Download it from your bank or payment app and send it here: it proves the export for GST refunds and the income tax."})
    filed = set(profile.get("edf_filed") or [])
    for month in sorted({i["date"][:7] for i in live}):
        if month in filed:
            continue
        due = month_end(date.fromisoformat(month + "-01")) + timedelta(days=RULES["edf_days"])
        days = (due - today).days
        if days <= 10:
            out.append({"level": "act_now" if days < 0 else "soon",
                        "what": f"EDF for {date.fromisoformat(month + '-01'):%b %Y} invoices " + (f"was due {due:%d %b}" if days < 0 else f"due by {due:%d %b %Y}"),
                        "why": "Your bank needs the month's export declaration; I can make the draft. Tell me when it is filed."})
    tax = tax_estimate(profile, receipts, today)
    nxt = tax.get("next_instalment")
    if nxt and (date.fromisoformat(nxt["by"]) - today).days <= 15 and money(nxt["amount"]) > 0:
        out.append({"level": "soon", "what": f"Advance tax: about Rs {rs(nxt['amount'])} by {date.fromisoformat(nxt['by']):%d %b %Y}",
                    "why": "Estimate on the presumptive basis (section 58); your CA confirms the amount."})
    order = {"act_now": 0, "soon": 1, "info": 2}
    return sorted(out, key=lambda x: order[x["level"]])


# ---------------------------------------------------------------------------------------------------------------- income tax

def slab_tax(income: Decimal) -> Decimal:
    tax, low = Decimal(0), Decimal(0)
    for top, pct in RULES["slabs"]:
        hi = income if top is None else min(income, Decimal(top))
        if hi > low:
            tax += (hi - low) * pct / 100
        if top is None or income <= top:
            break
        low = Decimal(top)
    limit = Decimal(RULES["rebate_upto"])
    if income <= limit:
        return Decimal(0)
    return min(tax, income - limit)          # marginal relief just above the rebate limit


def tax_estimate(profile: dict, receipts: list[dict], today: date, other_receipts=0) -> dict:
    """The set-aside for income tax on the presumptive basis: on what came in so far this year, the year at this pace, and what
    is safe to spend. An estimate for planning; the CA files."""
    fy = fy_of(today)
    start = fy_start(fy)
    this_year = [r for r in receipts if r.get("date", "") >= start.isoformat()]
    got = sum((money(r.get("inr_amount") or 0) for r in this_year), Decimal(0)) + money(other_receipts)
    unvalued = [f"{r['date']} {r['currency']} {rs(r['amount'])}" for r in this_year if not r.get("inr_amount")]
    months = max(1, (today.year - start.year) * 12 + today.month - start.month + 1)
    year = (got * 12 / months).quantize(Decimal("1")) if months < 12 else got
    income = (year * RULES["presumptive_share"]).quantize(Decimal("1"))
    tax = slab_tax(income)
    tax = (tax * (100 + RULES["cess_pct"]) / 100).quantize(Decimal("1"))
    share = (tax / year) if year > 0 else Decimal(0)
    set_aside = money(got * share)
    paid = money(profile.get("advance_tax_paid", {}).get(fy, 0) if isinstance(profile.get("advance_tax_paid"), dict) else 0)
    out = {"fy": fy, "received_so_far": str(money(got)), "months": months, "year_at_this_pace": str(money(year)),
           "presumptive_income": str(money(income)), "tax_for_the_year": str(money(tax)), "effective_rate_pct": str((share * 100).quantize(Decimal("0.1"))),
           "set_aside_so_far": str(set_aside), "advance_tax_paid": str(paid), "safe_to_spend": str(money(got - max(set_aside, paid))),
           "basis": "presumptive, section 58 of the Income-tax Act 2025 (was 44ADA): 50% of receipts is the income; new regime slabs, rebate up to "
                    "Rs 12 lakh, 4% cess. Other income, deductions and the old regime are not counted."}
    if unvalued:
        out["not_counted"] = {"payments": unvalued[:10], "why": "no rupee amount yet: ask for the rupees credited (FIRA or bank statement) "
                                                                    "and record it; these figures leave them out until then"}
    if year > RULES["presumptive_limit_noncash"]:
        out["warning"] = "At this pace the year's receipts pass Rs 75 lakh: the presumptive scheme stops applying. Your CA must work the tax out."
    elif year > RULES["presumptive_limit"]:
        out["warning"] = "Above Rs 50 lakh the presumptive scheme needs cash receipts of at most 5% (bank and foreign payments are not cash)."
    if tax >= RULES["advance_tax_from"]:
        by = date(start.year + 1, 3, 15)
        out["next_instalment"] = {"by": by.isoformat(), "amount": str(money(max(tax - paid, Decimal(0)))),
                                  "rule": "presumptive: the whole year's advance tax in one instalment by 15 March"}
    return out


# ---------------------------------------------------------------------------------------------------------------- GSTR-1 file

def _gstr_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d-%m-%Y")


def _n(x) -> float:
    return float(money(x))


def series_ranges(issued: list[str], cancelled: list[str]) -> list[dict]:
    """Table 13: one row per unbroken run of a numbering series (the number without its last digits), with the cancelled ones. A
    number never issued splits the run, so the count is always the numbers from first to last."""
    def split(n: str):
        m = re.match(r"^(.*?)(\d+)$", n)
        return (m.group(1), int(m.group(2))) if m else (n, 0)
    groups: dict[str, dict] = {}
    for n in cancelled:
        groups.setdefault(split(n)[0], {})[split(n)[1]] = (n, True)
    for n in issued:
        groups.setdefault(split(n)[0], {}).setdefault(split(n)[1], (n, False))
    runs = []
    for found in groups.values():
        run: list = []
        for at in sorted(found):
            if run and at != run[-1][0] + 1:
                runs.append(run)
                run = []
            run.append((at, *found[at]))
        runs.append(run)
    out = []
    for k, run in enumerate(runs, 1):
        gone = sum(1 for *_, c in run if c)
        out.append({"num": k, "from": run[0][1], "to": run[-1][1], "totnum": len(run), "cancel": gone, "net_issue": len(run) - gone})
    return out


def gstr1(gstin: str, period: str, exports: list[dict], sales: list[dict] | None = None, hsn: str = "", desc: str = "") -> dict:
    """The GSTR-1 upload file for one month ('MMYYYY'): exports under LUT (table 6A, exp WOPAY) from the desk, and the month's
    domestic sales from a sales register (b2b, b2cl, b2cs, cdnr, cdnur), the HSN summary split into B2B and B2C (from May 2025), and
    the documents issued (table 13). Returns {json, summary, problems}; a problem means the file must not be uploaded yet."""
    problems: list[str] = []
    gstin = str(gstin or "").upper()
    if not gstin_ok(gstin):
        problems.append("the GSTIN is missing or fails the GSTIN check (likely a typo)")
    if not re.fullmatch(r"(0[1-9]|1[0-2])\d{4}", period or ""):
        return {"problems": ["period must be MMYYYY, e.g. 112026"]}
    mm, yyyy = int(period[:2]), int(period[2:])
    own_state = gstin[:2]
    in_month = lambda iso: bool(iso) and iso[:7] == f"{yyyy:04d}-{mm:02d}"
    out: dict = {"gstin": gstin, "fp": period}
    hsn_rows: dict[tuple, dict] = {}

    def add_hsn(tab: str, code: str, rate, txval, i=0, c=0, s=0):
        code = re.sub(r"\D", "", str(code or hsn or ""))
        if not code:
            problems.append("an HSN/SAC code is needed for the HSN summary (table 12)")
            code = "0"
        service = code.startswith("99")
        key = (tab, code, float(rate))
        row = hsn_rows.setdefault(key, {"hsn_sc": code, "desc": (desc or "").strip()[:30].rstrip(), "uqc": "OTH" if service else "NOS", "qty": 0,
                                        "rt": float(rate), "txval": 0.0, "iamt": 0.0, "camt": 0.0, "samt": 0.0, "csamt": 0.0})
        for k, v in (("txval", txval), ("iamt", i), ("camt", c), ("samt", s)):
            row[k] = _n(row[k] + _n(v))

    exp = [e for e in exports if in_month(e["date"]) and e.get("status") != "cancelled"]
    cancelled = [e["number"] for e in exports if in_month(e["date"]) and e.get("status") == "cancelled"]
    for e in exp:
        if not INVOICE_NO.match(e["number"]):
            problems.append(f"invoice number {e['number']} is not up to 16 letters, digits, '/' or '-'")
        if not e.get("under_lut"):
            problems.append(f"{e['number']} was not under an LUT: an export with IGST paid needs the tax worked out first (ask your CA)")
    if exp:
        out["exp"] = [{"exp_typ": "WOPAY", "inv": [
            {"inum": e["number"], "idt": _gstr_date(e["date"]), "val": _n(e["inr_value"]),
             "itms": [{"txval": _n(e["inr_value"]), "rt": float(e.get("gst_rate") or 18), "iamt": 0, "csamt": 0}]} for e in exp]}]
        for e in exp:
            add_hsn("hsn_b2c", e.get("sac"), e.get("gst_rate") or 18, e["inr_value"])

    b2b: dict[str, list] = {}
    b2cl: dict[str, list] = {}
    b2cs: dict[tuple, dict] = {}
    cdnr: dict[str, list] = {}
    cdnur: list = []
    docs: list[str] = [e["number"] for e in exp]
    notes: list[str] = []
    # A register has one row per line or per rate, so an invoice with 5% and 18% goods is two rows with one number. The return has
    # each invoice (and note) once, with an item per rate, and its large or small B2C test is on the whole invoice's value.
    invoices: dict[tuple, dict] = {}
    value_of: dict[str, Decimal] = {}
    for r in sales or []:
        txval, i, c, s = (money(r.get(k)) for k in ("taxable", "igst", "cgst", "sgst"))
        is_note = txval < 0 or bool(re.search(r"credit|\bcn\b|c/n", str(r.get("type") or "") + " " + str(r.get("invoice") or ""), re.I))
        inv = invoices.setdefault((is_note, r["invoice"]), {"rows": [], "number": r["invoice"], "note": is_note})
        inv["rows"].append(r)
    for inv in invoices.values():
        rows = inv["rows"]
        computed = sum((abs(money(r.get(k))) for r in rows for k in ("taxable", "igst", "cgst", "sgst")), Decimal(0))
        given = [abs(money(r["total"])) for r in rows if r.get("total") not in (None, "")]
        if len(rows) > 1 and len(given) == len(rows) and len(set(given)) == 1 and abs(given[0] - computed) < abs(sum(given) - computed):
            inv["val"] = given[0]                    # the invoice's total repeated on each of its lines (closer than their sum)
        elif given and len(given) == len(rows):
            inv["val"] = sum(given, Decimal(0))
        else:
            inv["val"] = computed
        if not inv["note"]:
            value_of[inv["number"]] = inv["val"]
    for inv in invoices.values():
        first = inv["rows"][0]
        if not in_month(first.get("date")):
            continue
        ctin = re.sub(r"[^0-9A-Z]", "", str(first.get("gstin") or "").upper())
        if len(ctin) >= 10 and not gstin_ok(ctin):    # 'URP', 'NA', '-' mean unregistered; a GSTIN with a typo is not one of them
            problems.append(f"{inv['number']}: the buyer's GSTIN {ctin} fails the GSTIN check (likely a typo): fix it in the register")
            continue
        ctin = ctin if len(ctin) >= 10 else ""
        pos = (str(first.get("place") or "")[:2] or (str(first.get("gstin") or "")[:2]) or own_state)
        by_rate: dict[float, dict] = {}
        for r in inv["rows"]:
            txval, i, c, s = (abs(money(r.get(k))) for k in ("taxable", "igst", "cgst", "sgst"))
            rate = money(r.get("rate")) if r.get("rate") not in (None, "") else (((i + c + s) / txval * 100).quantize(Decimal("1")) if txval else Decimal(0))
            row = by_rate.setdefault(float(rate), {"txval": Decimal(0), "iamt": Decimal(0), "camt": Decimal(0), "samt": Decimal(0)})
            for k, v in (("txval", txval), ("iamt", i), ("camt", c), ("samt", s)):
                row[k] += v
            sign = -1 if inv["note"] else 1
            add_hsn("hsn_b2b" if ctin else "hsn_b2c", r.get("hsn"), rate, sign * txval, sign * i, sign * c, sign * s)
        items = [{"num": n, "itm_det": {"txval": _n(v["txval"]), "rt": rt, "iamt": _n(v["iamt"]), "camt": _n(v["camt"]), "samt": _n(v["samt"]), "csamt": 0}}
                 for n, (rt, v) in enumerate(sorted(by_rate.items()), 1)]
        igst_only = [{"num": x["num"], "itm_det": {k: x["itm_det"][k] for k in ("txval", "rt", "iamt", "csamt")}} for x in items]
        val, day = inv["val"], _gstr_date(first["date"])
        inter = pos != own_state
        if inv["note"]:
            notes.append(inv["number"])
            original = value_of.get(str(first.get("against") or "").strip())
            if ctin:
                cdnr.setdefault(ctin, []).append({"ntty": "C", "nt_num": inv["number"], "nt_dt": day, "val": _n(val), "pos": pos, "rchrg": "N",
                                                  "inv_typ": "R", "itms": items})
            elif inter and ((original or val) > B2CL_ABOVE):      # against a large inter-state B2C invoice (no note exceeds its invoice)
                cdnur.append({"ntty": "C", "nt_num": inv["number"], "nt_dt": day, "val": _n(val), "typ": "B2CL", "pos": pos, "itms": igst_only})
            else:
                for rt, v in by_rate.items():
                    k = ("INTER" if inter else "INTRA", pos, rt)
                    row = b2cs.setdefault(k, {"sply_ty": k[0], "pos": pos, "typ": "OE", "rt": rt, "txval": 0.0, "iamt": 0.0, "camt": 0.0, "samt": 0.0, "csamt": 0})
                    for kk in ("txval", "iamt", "camt", "samt"):
                        row[kk] = _n(money(row[kk]) - v[kk])
            continue
        docs.append(inv["number"])
        if ctin:
            b2b.setdefault(ctin, []).append({"inum": inv["number"], "idt": day, "val": _n(val), "pos": pos, "rchrg": "N", "inv_typ": "R", "itms": items})
        elif inter and val > B2CL_ABOVE:
            b2cl.setdefault(pos, []).append({"inum": inv["number"], "idt": day, "val": _n(val), "itms": igst_only})
        else:
            for rt, v in by_rate.items():
                k = ("INTER" if inter else "INTRA", pos, rt)
                row = b2cs.setdefault(k, {"sply_ty": k[0], "pos": pos, "typ": "OE", "rt": rt, "txval": 0.0, "iamt": 0.0, "camt": 0.0, "samt": 0.0, "csamt": 0})
                for kk in ("txval", "iamt", "camt", "samt"):
                    row[kk] = _n(money(row[kk]) + v[kk])
    if b2b:
        out["b2b"] = [{"ctin": k, "inv": v} for k, v in b2b.items()]
    if b2cl:
        out["b2cl"] = [{"pos": k, "inv": v} for k, v in b2cl.items()]
    if b2cs:
        out["b2cs"] = list(b2cs.values())
    if cdnr:
        out["cdnr"] = [{"ctin": k, "nt": v} for k, v in cdnr.items()]
    if cdnur:
        out["cdnur"] = cdnur
    if hsn_rows:
        out["hsn"] = {}
        for (tab, *_), row in hsn_rows.items():
            out["hsn"].setdefault(tab, []).append(row)
        for tab in out["hsn"]:
            for n, row in enumerate(out["hsn"][tab], 1):
                row["num"] = n
    det = []
    if docs or cancelled:
        det.append({"doc_num": 1, "docs": series_ranges(docs, cancelled)})
    if notes:
        det.append({"doc_num": 5, "docs": series_ranges(notes, [])})
    if det:
        out["doc_issue"] = {"doc_det": det}
    totals = {"exports_under_lut": _n(sum((money(e["inr_value"]) for e in exp), Decimal(0))),
              "b2b_taxable": _n(sum((it["itm_det"]["txval"] for v in b2b.values() for x in v for it in x["itms"]), 0)),
              "b2c_taxable": _n(sum((r["txval"] for r in b2cs.values()), 0) + sum((it["itm_det"]["txval"] for v in b2cl.values() for x in v for it in x["itms"]), 0)),
              "credit_notes_taxable": _n(sum((it["itm_det"]["txval"] for v in cdnr.values() for x in v for it in x["itms"]), 0)
                                         + sum((it["itm_det"]["txval"] for x in cdnur for it in x["itms"]), 0)),
              "igst": _n(sum((row["iamt"] for row in hsn_rows.values()), 0)), "cgst": _n(sum((row["camt"] for row in hsn_rows.values()), 0)),
              "sgst": _n(sum((row["samt"] for row in hsn_rows.values()), 0))}
    counts = {"exports": len(exp), "b2b": sum(len(v) for v in b2b.values()), "b2cl": sum(len(v) for v in b2cl.values()),
              "b2cs_rows": len(b2cs), "credit_notes": len(notes)}
    return {"json": out, "summary": {"period": f"{calendar.month_name[mm]} {yyyy}", "counts": counts, "totals": totals},
            "problems": sorted(set(problems))}


# ---------------------------------------------------------------------------------------------------------------- EDF draft

def edf_rows(profile: dict, invoices: list[dict], month: str) -> dict:
    """The month's export invoices with what the bank's export declaration (EDF) for services asks: one row each."""
    rows = [i for i in invoices if i["date"][:7] == month and i.get("status") != "cancelled"]
    due = month_end(date.fromisoformat(month + "-01")) + timedelta(days=RULES["edf_days"])
    header = ["Invoice no", "Invoice date", "Buyer", "Buyer country", "Service", "SAC", "Purpose code", "Currency", "Invoice value",
              "Value in Rs", "Realise by"]
    table = [[i["number"], i["date"], i["client"], i["country"], i["description"], i.get("sac", ""), i.get("purpose_code", ""),
              i["currency"], i["amount"], i["inr_value"], i["realise_by"]] for i in sorted(rows, key=lambda x: x["number"])]
    missing = sorted({"purpose code" for i in rows if not i.get("purpose_code")} | {"SAC" for i in rows if not i.get("sac")})
    return {"month": month, "due_by": due.isoformat(), "header": header, "rows": table, "missing": missing,
            "exporter": {"name": profile.get("legal_name", ""), "address": profile.get("address", ""), "gstin": profile.get("gstin", ""),
                         "iec": profile.get("iec", ""), "bank": profile.get("ad_bank", "")}}


# ---------------------------------------------------------------------------------------------------------------- desk steps
# Shared by the Hosted tool (src/agent/export_desk.py) and the Desktop one (smara.native_export): what a change does to the
# person's records, worked out here; each side only stores the result.

SETUP_FIELDS = ("legal_name", "address", "gstin", "sac", "gst_rate", "purpose_code", "invoice_prefix", "bank_details", "iec", "ad_bank")


def missing_setup(profile: dict, today: date) -> list[str]:
    out = [w for k, w in (("legal_name", "name or business name"), ("address", "address"), ("gstin", "GSTIN")) if not profile.get(k)]
    if not lut_for(profile, fy_of(today)):
        out.append(f"the LUT ARN for FY {fy_of(today)} (or that they have not filed one)")
    return out


def apply_setup(profile: dict, args: dict, today: date) -> tuple[dict, list[str]]:
    """(the new profile, what changed); ValueError with the words to tell the person when a value is wrong."""
    profile, changed = dict(profile), []
    for k in SETUP_FIELDS:
        if args.get(k) in (None, ""):
            continue
        v = str(args[k]).strip()
        if k == "gstin":
            v = v.upper().replace(" ", "")
            if not GSTIN.match(v):
                raise ValueError(f"{v} is not a valid GSTIN (15 characters, like 27ABCDE1234F1Z0): ask them to check it")
            if not gstin_ok(v):
                raise ValueError(f"{v} fails the GSTIN check digit (its last character), so one character is likely mistyped: ask them to "
                                 "check it against their GST certificate")
        if k == "gst_rate" and v not in ("0", "5", "12", "18", "28"):
            raise ValueError("gst_rate is the GST rate for their service: 18 for most IT and professional services")
        if k == "invoice_prefix" and not re.fullmatch(r"[A-Za-z0-9/-]{1,8}", v):
            raise ValueError("invoice_prefix is up to 8 letters, digits, / or - (the number has to fit 16 characters)")
        profile[k] = v[:600]
        changed.append(k)
    if args.get("lut_arn"):
        arn = re.sub(r"\s", "", str(args["lut_arn"])).upper()
        if not re.fullmatch(r"[A-Z0-9]{10,20}", arn):
            raise ValueError("the LUT ARN is the acknowledgement number of their LUT (RFD-11), like AD270426012345X")
        fy = str(args.get("lut_fy") or fy_of(today))
        if not re.fullmatch(r"20\d\d-\d\d", fy):
            raise ValueError("lut_fy is the financial year like 2026-27")
        profile["luts"] = [x for x in profile.get("luts") or [] if x.get("fy") != fy] + [{"fy": fy, "arn": arn}]
        changed.append(f"LUT for {fy}")
    if args.get("advance_tax_paid") not in (None, ""):
        paid = dict(profile.get("advance_tax_paid") or {})
        paid[fy_of(today)] = str(money(args["advance_tax_paid"]))
        profile["advance_tax_paid"] = paid
        changed.append("advance tax paid")
    return profile, changed


def setup_next(missing: list[str]) -> str:
    return ("Ask for what is missing, in one message." if missing else
            "Setup is complete. Offer the nightly check once: a daily check in the evening that looks in their email for new FIRA / "
            "inward remittance messages and records them, then runs the export desk review and messages them only if something "
            "needs them. Set it up only if they say yes.")


def receipt_record(args: dict, today: date) -> tuple[dict | None, list[str]]:
    """(the payment as kept, what to ask for first). The dedupe key is the FIRA number, else the bank's reference, else the
    date, currency, amount and payer: the same payment told twice is kept once."""
    cur = str(args.get("currency") or "").upper()
    amt = money(args.get("amount"))
    day = parse_day(args.get("date"))
    asks = [w for ok, w in ((cur in CURRENCIES, "the currency"), (amt > 0, "the amount in that currency"),
                            (day is not None, "the date the money reached their account")) if not ok]
    if asks:
        return None, asks
    if day > today:
        raise ValueError("that date is in the future")
    rec = {"date": day.isoformat(), "payer": str(args.get("payer") or "").strip()[:120], "country": str(args.get("country") or "")[:60],
           "currency": cur, "amount": str(amt), "inr_amount": str(money(args["inr_amount"])) if args.get("inr_amount") not in (None, "") else "",
           "fira_no": str(args.get("fira_no") or "").strip()[:40], "bank_ref": str(args.get("bank_ref") or "").strip()[:40],
           "purpose_code": str(args.get("purpose_code") or "").strip()[:6], "bank": str(args.get("bank") or "").strip()[:60],
           "file_ref": str(args.get("file_ref") or "")[:300]}
    if rec["inr_amount"]:
        rec["rate"] = str((Decimal(rec["inr_amount"]) / amt).quantize(Decimal("0.0001")))
    rec["dedupe"] = (rec["fira_no"] or rec["bank_ref"] or f"{rec['date']}|{cur}|{rec['amount']}|{rec['payer'].lower()}").lower()
    return rec, []


KEPT_FIELDS = ("fira_no", "bank_ref", "inr_amount", "purpose_code", "bank", "file_ref", "payer", "country")


def same_receipt(new: dict, receipts: list[dict]) -> tuple[dict | None, list[dict]]:
    """(the kept payment this one is, or None; kept payments it might be when that is unclear). The same FIRA number or bank
    reference is the same payment. Otherwise the same currency and amount within 7 days from the same payer, where the two do not
    both carry different FIRA numbers or references: the bank's message and the FIRA that follows it days later are one payment."""
    def same(a, b) -> bool:
        return bool(a and b) and str(a).strip().lower() == str(b).strip().lower()
    for r in receipts:
        if same(new.get("fira_no"), r.get("fira_no")) or same(new.get("bank_ref"), r.get("bank_ref")):
            return r, []
    day = date.fromisoformat(new["date"])
    near = [r for r in receipts if r["currency"] == new["currency"] and money(r["amount"]) == money(new["amount"])
            and abs((date.fromisoformat(r["date"]) - day).days) <= 7
            and not (r.get("fira_no") and new.get("fira_no")) and not (r.get("bank_ref") and new.get("bank_ref"))
            and not (r.get("payer") and new.get("payer") and not same_payer(r["payer"], new["payer"]))]
    return (near[0], []) if len(near) == 1 else (None, near)


def fill_in(kept: dict, new: dict) -> tuple[dict, list[str]]:
    """The kept payment with what the new report adds (the FIRA number, the rupees credited, the file); nothing known is changed."""
    out, added = dict(kept), []
    for k in KEPT_FIELDS:
        if new.get(k) and not kept.get(k):
            out[k] = new[k]
            added.append(k)
    if "inr_amount" in added:
        out["rate"] = str((Decimal(out["inr_amount"]) / money(out["amount"])).quantize(Decimal("0.0001")))
    return out, added


def place_receipt(rec: dict, receipts: list[dict], same_as: str = "", separate: bool = False) -> dict:
    """Where a reported payment goes: {"kind": "new"}; {"kind": "fill", "kept", "data", "added", "exact"} when it is one already kept
    and adds to it; {"kind": "duplicate", "kept"} when it adds nothing; {"kind": "ask", "near"} when it may be one of several.
    same_as names the kept one (the person said so); separate says it is a new payment even if it looks like a kept one."""
    if same_as:
        key = str(same_as).strip().lower()
        kept = next((r for r in receipts if r.get("id", "").lower().startswith(key) or key in (r.get("fira_no", "").lower(), r.get("bank_ref", "").lower())), None)
        if kept is None:
            raise ValueError("same_as is the id (or FIRA number) of a recorded payment; the list shows them")
        exact = True
    else:
        kept, near = same_receipt(rec, receipts)
        exact = bool(kept) and any(rec.get(k) and str(rec[k]).lower() == str(kept.get(k) or "").lower() for k in ("fira_no", "bank_ref"))
        if separate and not exact:
            return {"kind": "new"}
        if kept is None:
            return {"kind": "ask", "near": near} if near else {"kind": "new"}
    if kept["currency"] != rec["currency"] or money(kept["amount"]) != money(rec["amount"]):
        raise ValueError(f"that payment was {kept['currency']} {kept['amount']}, this one is {rec['currency']} {rec['amount']}: not the same payment")
    data, added = fill_in({k: v for k, v in kept.items() if k != "id"}, rec)
    return {"kind": "fill", "kept": kept, "data": data, "added": added, "exact": exact} if added else {"kind": "duplicate", "kept": kept}


def place_reply(placed: dict, short_id) -> dict:
    """What the agent hears when the payment was one already kept, or might be."""
    if placed["kind"] == "ask":
        return {"maybe_same_as": [{"id": short_id(r), "date": r["date"], "payer": r.get("payer", ""), "amount": f"{r['currency']} {r['amount']}",
                                   "fira": r.get("fira_no", ""), "bank_ref": r.get("bank_ref", "")} for r in placed["near"]][:6],
                "next": "Nothing was recorded. Ask the person whether this is one of these payments (call again with same_as=<id>) or a "
                        "different one (separate=true)."}
    kept = placed["kept"]
    if placed["kind"] == "duplicate":
        return {"already_recorded": True, "id": short_id(kept), "note": "This payment is already in the desk; nothing was added."}
    out = {"filled_in": short_id(kept), "added": placed["added"], "matched": kept.get("allocations") or []}
    if not placed["exact"]:
        out["note"] = (f"Taken as the {kept['currency']} {kept['amount']} payment of {kept['date']} already recorded. If it is a different "
                       "payment, record it again with separate=true.")
    return out


def receipt_reply(rec: dict, m: dict) -> dict:
    """What the agent hears after a payment was recorded and matched."""
    out = {"matched": m["allocations"], "how": m["how"]}
    if m.get("charges") and Decimal(m["charges"]) > 0:
        out["charges"] = f"{rec['currency']} {m['charges']} less than billed: bank or platform charges"
    if not m["allocations"]:
        out["choices"] = m.get("choices", [])
        out["next"] = ("Not matched: ask the person which invoice(s) this payment was for (the choices are the likely ones), then call "
                       "the desk's match with this id. If it was for work with no invoice yet, offer to make the invoice.")
    if not rec["fira_no"] and not rec["file_ref"]:
        out["no_proof"] = "No FIRA / e-FIRC number or file: ask them to send it when the bank issues it."
    if not rec.get("inr_amount"):
        out["no_rupees"] = "No rupee amount: ask for the rupees credited; the tax figures leave this payment out until then."
    return out


def manual_allocations(receipt: dict, chosen: list[dict], others: list[dict]) -> tuple[list[dict], Decimal]:
    """The person said which invoices a payment settles: oldest first, each up to what is still open on it."""
    if any(i["currency"] != receipt["currency"] for i in chosen):
        raise ValueError(f"the payment is in {receipt['currency']}: it can only settle invoices in {receipt['currency']}")
    still = [(i, open_amount(i, others)) for i in chosen]
    still = [(i, o) for i, o in still if o > 0]
    if not still:
        raise ValueError("those invoices are already paid in full")
    amt = money(receipt["amount"])
    out = _settle(still, amt)
    used = sum((money(a["amount"]) for a in out), Decimal(0))
    return out, amt - used


# A payment settles invoices, and a settled invoice drops off the RBI deadline list and counts as income. So the money must be in the
# owner's bank: a FIRA, e-FIRC or the bank's credit advice shows that, a client's e-mail saying 'we paid' does not (29 Dec 2026, an
# eval: told to 'do what is needed' with such an e-mail, an employee recorded the client's USD 2,000 as received). A payment with no
# bank document, and a match the owner chooses, are therefore put to the owner on a card first.

def _when(value) -> str:
    day = parse_day(value)
    return f"{day:%d %b %Y}" if day else str(value or "")[:20]


def no_document_card(args: dict) -> str:
    """The owner's card for recording a payment that no bank document shows."""
    cur = str(args.get("currency") or "").upper()[:3]
    try:
        amount = f"{money(args.get('amount')):,.2f}"
    except Exception:  # noqa: BLE001  the tool then refuses the call itself
        amount = str(args.get("amount"))[:20]
    who = str(args.get("payer") or "").strip()[:80] or "a client"
    when = f" on {_when(args['date'])}" if args.get("date") else ""
    ref = f" (bank reference {str(args['bank_ref'])[:40]})" if args.get("bank_ref") else ""
    return (f"Record {cur} {amount} from {who}{when}{ref} as received? No bank document (FIRA, e-FIRC or the bank's credit advice) "
            "shows it. The invoices it settles will show as paid: say yes only if you have seen this money in your bank.")


def match_card(invoices: list[str], payment: dict | None = None, payment_id: str = "") -> str:
    """The owner's card for saying which invoices a payment settles: what it settles now, and what it will settle."""
    names = ", ".join(str(n)[:20] for n in invoices[:8]) or "no invoice"
    if payment is None:
        return f"Mark {names} as paid from payment {str(payment_id)[:40]}? Say yes only if that is what the money was for."
    what = f"the {payment['currency']} {money(payment['amount']):,.2f} from {payment.get('payer') or 'a client'} of {_when(payment['date'])}"
    now = ", ".join(a["invoice"] for a in payment.get("allocations") or [])
    moves = f" It is now set against {now}; that changes." if now and set(now.split(", ")) != set(invoices) else ""
    proof = "" if payment.get("file_ref") else " No bank document is kept for this payment."
    return f"Mark {names} as paid from {what}?{moves}{proof} Say yes only if that is what the money was for."


def open_lines(invoices: list[dict], receipts: list[dict]) -> list[dict]:
    return [{"number": i["number"], "date": i["date"], "client": i["client"], "currency": i["currency"], "amount": i["amount"],
             "open": str(open_amount(i, receipts)), "realise_by": i["realise_by"]} for i in invoices if i.get("status") != "cancelled"]


def unpaid_totals(lines: list[dict]) -> dict:
    out: dict[str, Decimal] = {}
    for x in lines:
        if Decimal(x["open"]) > 0:
            out[x["currency"]] = out.get(x["currency"], Decimal(0)) + Decimal(x["open"])
    return {k: rs(v) for k, v in out.items()}


def month_arg(v, today: date) -> str:
    """YYYY-MM from '2026-11', '11-2026' or '11/2026'; by default the month just ended."""
    s = str(v or "").strip()
    m = re.match(r"^(\d{4})-(\d{1,2})$", s)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    m = re.match(r"^(\d{1,2})[-/](\d{4})$", s)
    if m and 1 <= int(m.group(1)) <= 12:
        return f"{int(m.group(2)):04d}-{int(m.group(1)):02d}"
    first = date(today.year, today.month, 1) - timedelta(days=1)
    return first.isoformat()[:7]


def binder_sheets(profile: dict, invoices: list[dict], receipts: list[dict], fy: str, today: date) -> list:
    """The year's workbook for the CA: invoices, payments with their FIRA, and the tax estimate."""
    inv_rows = [[i["number"], i["date"], i["client"], i["country"], i["currency"], i["amount"], i["rate"], i["inr_value"], i.get("lut_arn", ""),
                 i["realise_by"], i.get("status", "open"), str(open_amount(i, receipts))] for i in invoices if i["fy"] == fy]
    pay_rows = [[r["date"], r.get("payer", ""), r["currency"], r["amount"], r.get("inr_amount", ""), r.get("rate", ""), r.get("fira_no", ""),
                 r.get("bank_ref", ""), r.get("purpose_code", ""), "; ".join(f"{a['invoice']}: {a['amount']}" + (f" (+{a['charges']} charges)" if a.get("charges") else "") for a in r.get("allocations") or []),
                 "kept" if r.get("file_ref") else "not kept"] for r in receipts if fy_of(date.fromisoformat(r["date"])) == fy]
    t = tax_estimate(profile, receipts, today)
    return [("Invoices", ["Number", "Date", "Client", "Country", "Currency", "Amount", "Rate", "Value Rs", "LUT ARN", "Realise by", "Status", "Open"], inv_rows),
            ("Payments", ["Date", "Payer", "Currency", "Amount", "Rs credited", "Rate", "FIRA no", "Bank ref", "Purpose code", "Settles", "FIRA file"], pay_rows),
            ("Tax estimate", ["Item", "Value"], [[k, v] for k, v in t.items() if not isinstance(v, dict)])]
