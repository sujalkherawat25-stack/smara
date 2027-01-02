"""Smara's own business book: the rules and arithmetic of Odoo's Sales, Purchase, Inventory, Manufacturing and Invoicing, written
for an Indian shop, trader or small maker under GST. Smara's own code, not Odoo's (Odoo Community is LGPL-3; nothing is copied).

What Indian businesses use today for each and what this covers (checked 30 Dec 2026, docs/BOOKS.md has the table):
  quotation -> sales order -> delivery challan -> tax invoice -> payment / credit note      (Tally, Vyapar, myBillBook, Busy)
  reorder -> purchase order -> goods received (GRN) -> supplier bill checked against both -> payment   (Tally, Excel, phone)
  stock with batches and expiry (earliest expiry goes out first), reorder levels, average cost   (Tally, Marg, Busy)
  recipes (bill of materials) -> production, with what is short                                 (Tally BOM, Excel)
  GSTR-1 upload file, GSTR-3B working, e-invoice (IRP) JSON, e-way bill flags, Tally import XML  (GST portal, IRP, Tally)

Pure: no database, files, network or model. Every figure the owner sees comes from here, never from the model's own arithmetic.
Tax always comes from the item's own GST rate and the two states; the model never supplies a tax amount.

Rules, as checked 30 Dec 2026 (secondary sources where the official page could not be read; a CA confirms anything near a limit):
- GST rates since 22 Sep 2025 (56th GST Council): 0, 5, 18 and 40%, plus special rates (0.25, 1.5, 3...). 12% and 28% mostly ended.
- E-invoice (IRP) for B2B invoices and notes when the aggregate turnover (AATO) is above Rs 5 crore (from 1 Aug 2023); with AATO of
  Rs 10 crore and above, the IRP refuses a document older than 30 days (from 1 Apr 2025). E-invoice JSON schema version 1.1.
- E-way bill (Rule 138): goods worth over Rs 50,000 in one consignment, inter-state; intra-state limits differ by state.
- HSN on invoices (Notification 78/2020-CT): AATO up to Rs 5 crore, 4 digits on B2B (optional on B2C); above, 6 digits on all.
- MSMED Act 2006 s.15: a micro or small supplier is paid within the agreed days, at most 45; with no agreement, within 15 days.
- Tally voucher import: <TALLYREQUEST>Import Data</TALLYREQUEST>, REPORTNAME Vouchers, dates YYYYMMDD, a debit is
  ISDEEMEDPOSITIVE Yes with a negative AMOUNT. Not yet tried on a real TallyPrime: import into a test company first.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
from xml.sax.saxutils import escape

from . import export_core as X

CHECKED = "30 Dec 2026"
NEW_RATES_FROM = date(2025, 9, 22)
GST_RATES = tuple(Decimal(r) for r in ("0", "0.1", "0.25", "1", "1.5", "3", "5", "6", "7.5", "12", "18", "28", "40"))
OLD_RATES = (Decimal(12), Decimal(28))
EWAY_LIMIT = Decimal(50_000)
EINVOICE_BANDS = ("5_to_10cr", "above_10cr")          # AATO bands that need e-invoices
TURNOVER_BANDS = ("up_to_5cr",) + EINVOICE_BANDS
MSME_MAX_DAYS, MSME_NO_AGREEMENT_DAYS = 45, 15
EXPIRY_SOON_DAYS = 30

SALES = ("sales_order", "delivery", "invoice", "credit_note")
PURCHASES = ("purchase_order", "receipt", "bill")
KINDS = SALES + PURCHASES + ("production",)
PREFIX = {"invoice": "INV", "credit_note": "CN", "sales_order": "SO", "delivery": "DC", "purchase_order": "PO", "receipt": "GRN",
          "bill": "BILL", "production": "MO"}
LABEL = {"invoice": "tax invoice", "credit_note": "credit note", "sales_order": "sales order", "delivery": "delivery challan",
         "purchase_order": "purchase order", "receipt": "goods received note", "bill": "supplier bill", "production": "production"}

# GST unit quantity codes (UQC), from the words people write in a unit column.
UQC = {"nos": "NOS", "no": "NOS", "number": "NOS", "numbers": "NOS", "pcs": "PCS", "pc": "PCS", "piece": "PCS", "pieces": "PCS",
       "kg": "KGS", "kgs": "KGS", "kilo": "KGS", "kilogram": "KGS", "g": "GMS", "gm": "GMS", "gms": "GMS", "gram": "GMS",
       "grams": "GMS", "l": "LTR", "ltr": "LTR", "litre": "LTR", "liter": "LTR", "ml": "MLT", "m": "MTR", "mtr": "MTR",
       "meter": "MTR", "metre": "MTR", "box": "BOX", "boxes": "BOX", "pack": "PAC", "pkt": "PAC", "packet": "PAC", "pac": "PAC",
       "bag": "BAG", "bags": "BAG", "bottle": "BTL", "btl": "BTL", "can": "CAN", "carton": "CTN", "ctn": "CTN", "dozen": "DOZ",
       "doz": "DOZ", "roll": "ROL", "rol": "ROL", "set": "SET", "sets": "SET", "tonne": "TON", "ton": "TON", "quintal": "QTL",
       "qtl": "QTL", "pair": "PRS", "pairs": "PRS", "prs": "PRS", "unit": "UNT", "units": "UNT", "unt": "UNT", "sqm": "SQM",
       "sqft": "SQF", "sq ft": "SQF", "hour": "OTH", "hours": "OTH", "job": "OTH"}
UQC_CODES = set(UQC.values()) | {"OTH"}
STATES = {"jammu and kashmir": "01", "himachal pradesh": "02", "punjab": "03", "chandigarh": "04", "uttarakhand": "05",
          "haryana": "06", "delhi": "07", "rajasthan": "08", "uttar pradesh": "09", "bihar": "10", "sikkim": "11",
          "arunachal pradesh": "12", "nagaland": "13", "manipur": "14", "mizoram": "15", "tripura": "16", "meghalaya": "17",
          "assam": "18", "west bengal": "19", "jharkhand": "20", "odisha": "21", "chhattisgarh": "22", "madhya pradesh": "23",
          "gujarat": "24", "dadra and nagar haveli and daman and diu": "26", "maharashtra": "27", "karnataka": "29", "goa": "30",
          "lakshadweep": "31", "kerala": "32", "tamil nadu": "33", "puducherry": "34", "andaman and nicobar islands": "35",
          "telangana": "36", "andhra pradesh": "37", "ladakh": "38"}
STATE_NAMES = {code: name.title() for name, code in STATES.items()}
SKU = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._/-]{0,39}$")


class BookError(ValueError):
    """A refusal the agent can act on: what is wrong and what to do instead."""


def D(x, field: str = "value") -> Decimal:
    if isinstance(x, Decimal):
        return x
    if x in (None, ""):
        return Decimal(0)
    try:
        value = Decimal(str(x).replace(",", "").replace("₹", "").strip())
    except InvalidOperation:
        raise BookError(f"{field} must be a number, not {str(x)[:30]!r}") from None
    if not value.is_finite():
        raise BookError(f"{field} must be a number")
    return value


def q2(x) -> Decimal:
    return D(x).quantize(Decimal("0.01"), ROUND_HALF_UP)


def q3(x) -> Decimal:
    return D(x).quantize(Decimal("0.001"), ROUND_HALF_UP)


def rs(x) -> str:
    return X.rs(q2(x))


def qty_text(x) -> str:
    text = f"{q3(x):f}"
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


def day_of(value, field: str = "date", default: date | None = None) -> date:
    if value in (None, ""):
        if default is None:
            raise BookError(f"{field} is needed (YYYY-MM-DD)")
        return default
    found = X.parse_day(value)
    if found is None:
        raise BookError(f"{field} must be a date like 2026-12-30, not {str(value)[:20]!r}")
    return found


def fy_short(day: date) -> str:
    fy = X.fy_of(day)
    return f"{fy[2:4]}-{fy[5:7]}"


def state_code(value) -> str:
    """'08', 'Rajasthan', '08-Rajasthan' or a GSTIN -> '08'; '' when it is none of those."""
    text = str(value or "").strip()
    if re.fullmatch(r"\d{2}[A-Za-z0-9]{13}", text):
        return text[:2]
    m = re.match(r"^(\d{2})\b", text)
    if m and m.group(1) in STATE_NAMES:
        return m.group(1)
    name = re.sub(r"[^a-z ]+", " ", text.lower().replace("&", " and ")).strip()
    name = re.sub(r"\s+", " ", name)
    return STATES.get(name, "")


ZERO_KINDS = {"nil": "nil", "nilrated": "nil", "exempt": "exempt", "exempted": "exempt", "nongst": "non_gst", "nongstsupply": "non_gst"}


def uqc(value) -> str:
    text = re.sub(r"[^a-z ]", "", str(value or "").lower()).strip()
    if str(value or "").upper() in UQC_CODES:
        return str(value).upper()
    return UQC.get(text, "OTH" if text else "NOS")


# ---------------------------------------------------------------------------------------------------------------- masters

def item_record(args: dict, existing: dict | None = None) -> tuple[dict, list[str]]:
    """An item (product or service) as kept, from what was given over what was there. Returns (item, warnings); refuses what is wrong."""
    item = dict(existing or {})
    sku = str(args.get("sku") or item.get("sku") or "").strip()
    if not SKU.match(sku):
        raise BookError("sku is the item's own code (letters, digits, space . _ / -, up to 40), like 'RICE-25' or the code in Tally")
    item["sku"] = sku
    for key in ("name", "description"):
        if args.get(key) not in (None, ""):
            item[key] = " ".join(str(args[key]).split())[:120]
    if not item.get("name"):
        raise BookError("name is needed for a new item")
    warnings: list[str] = []
    if args.get("hsn") not in (None, ""):
        hsn = re.sub(r"\D", "", str(args["hsn"]))
        if len(hsn) not in (4, 6, 8):
            raise BookError(f"hsn must be 4, 6 or 8 digits (SAC for services starts with 99), not {args['hsn']!r}")
        item["hsn"] = hsn
    if args.get("gst_rate") not in (None, ""):
        rate = D(str(args["gst_rate"]).rstrip("%"), "gst_rate")
        if rate not in GST_RATES:
            raise BookError(f"gst_rate {rate}% is not a GST rate; today's are 0, 5, 18 and 40 (and special ones like 0.25 and 3)")
        if rate in OLD_RATES:
            warnings.append(f"{sku}: {rate}% mostly ended on 22 Sep 2025 (now 5, 18 or 40%). Check this item's rate with your CA.")
        item["gst_rate"] = str(rate)
    if "gst_rate" not in item:
        raise BookError(f"gst_rate is needed for {sku} (the item's GST rate in %, like 5 or 18)")
    if args.get("zero") not in (None, ""):
        zero = ZERO_KINDS.get(re.sub(r"[^a-z]", "", str(args["zero"]).lower()))
        if not zero:
            raise BookError("zero is nil, exempt or non_gst: what a 0% item is (salt is nil-rated, fresh milk exempt, petrol non-GST)")
        item["zero"] = zero
    if D(item["gst_rate"]) != 0:
        item.pop("zero", None)
    elif not item.get("zero"):
        warnings.append(f"{item['name']} ({sku}) is at 0% and counts as nil-rated in the GST return; if it is exempt (fresh milk) or non-GST "
                        "(petrol, diesel, liquor), say so (zero)")
    if args.get("unit") not in (None, ""):
        item["unit"] = uqc(args["unit"])
    item.setdefault("unit", "NOS")
    kind = str(args.get("kind") or item.get("kind") or ("service" if str(item.get("hsn", "")).startswith("99") else "goods"))
    if kind not in ("goods", "service"):
        raise BookError("kind is goods or service")
    item["kind"] = kind
    for key in ("sale_rate", "purchase_rate", "reorder_level", "reorder_qty", "pack_size", "mrp"):
        if args.get(key) not in (None, ""):
            value = D(args[key], key)
            if value < 0 or (key == "pack_size" and value == 0):
                raise BookError(f"{key} cannot be {'zero or ' if key == 'pack_size' else ''}below zero")
            item[key] = str(q3(value) if key in ("reorder_level", "reorder_qty", "pack_size") else q2(value))
    if args.get("supplier") not in (None, ""):
        item["supplier"] = str(args["supplier"]).strip()[:60]       # a party's id; the tools look it up
    if args.get("lead_days") not in (None, ""):
        item["lead_days"] = max(0, min(int(D(args["lead_days"], "lead_days")), 365))
    if args.get("batches") is not None:
        item["batches"] = bool(args["batches"])
    item.setdefault("batches", False)
    if kind == "service":
        item["batches"] = False
    if item.get("mrp") and item.get("sale_rate") and D(item["sale_rate"]) > D(item["mrp"]):
        warnings.append(f"{sku}: sale rate {rs(item['sale_rate'])} is above the MRP {rs(item['mrp'])}")
    item.setdefault("cost", item.get("purchase_rate") or "0")
    return item, warnings


def party_record(args: dict, existing: dict | None = None) -> tuple[dict, list[str]]:
    party = dict(existing or {})
    name = " ".join(str(args.get("name") or party.get("name") or "").split())[:120]
    if not name:
        raise BookError("name is needed (the customer's or supplier's name as on their GST registration)")
    party["name"] = name
    warnings: list[str] = []
    kind = str(args.get("kind") or party.get("kind") or "customer")
    if kind not in ("customer", "supplier", "both"):
        raise BookError("kind is customer, supplier or both")
    if party.get("kind") and party["kind"] != kind and "both" not in (kind, party["kind"]):
        kind = "both"
    party["kind"] = kind
    if args.get("gstin") not in (None, ""):
        gstin = re.sub(r"[^0-9A-Za-z]", "", str(args["gstin"])).upper()
        if gstin in ("URP", "NA", "NONE", "UNREGISTERED"):
            party.pop("gstin", None)
        elif not X.gstin_ok(gstin):
            raise BookError(f"GSTIN {gstin} fails the GSTIN check digit (a typo is likely); leave it out for an unregistered party")
        else:
            party["gstin"] = gstin
            party["state"] = gstin[:2]
    if args.get("state") not in (None, ""):
        code = state_code(args["state"])
        if not code:
            raise BookError(f"state {args['state']!r} is not an Indian state or its two-digit GST code")
        if party.get("gstin") and party["gstin"][:2] != code:
            warnings.append(f"{name}: the state given ({STATE_NAMES[code]}) is not the GSTIN's ({STATE_NAMES.get(party['gstin'][:2], '?')}); the GSTIN's is kept")
        else:
            party["state"] = code
    for key, size in (("address", 200), ("city", 60), ("phone", 20), ("email", 120), ("udyam", 30), ("contact", 80)):
        if args.get(key) not in (None, ""):
            party[key] = " ".join(str(args[key]).split())[:size]
    if args.get("pin") not in (None, ""):
        pin = re.sub(r"\D", "", str(args["pin"]))
        if not re.fullmatch(r"[1-9]\d{5}", pin):
            raise BookError("pin is the six-digit PIN code")
        party["pin"] = pin
    for key in ("credit_days", "agreed_days"):
        if args.get(key) not in (None, ""):
            party[key] = max(0, min(int(D(args[key], key)), 365))
    if args.get("credit_limit") not in (None, ""):
        party["credit_limit"] = str(q2(D(args["credit_limit"], "credit_limit")))
    if args.get("msme") is not None:
        msme = str(args["msme"] or "").lower()
        if msme not in ("", "micro", "small", "medium"):
            raise BookError("msme is micro, small, medium or empty (from the supplier's Udyam certificate)")
        party["msme"] = msme
    if args.get("language") not in (None, ""):
        party["language"] = "hi" if str(args["language"]).lower().startswith(("hi", "hin")) else "en"
    if party.get("msme") in ("micro", "small") and party.get("agreed_days", 0) > MSME_MAX_DAYS:
        warnings.append(f"{name} is a {party['msme']} enterprise: the MSMED Act caps the agreed days at {MSME_MAX_DAYS}, whatever was agreed")
    return party, warnings


def bom_record(args: dict, items: dict) -> dict:
    """A recipe: `makes` units of the item from these parts. Every part must be an item in the book; no part may be the item itself."""
    sku = str(args.get("sku") or "")
    if sku not in items:
        raise BookError(f"{sku!r} is not an item in the book: save the finished item first")
    parts = args.get("parts")
    if not isinstance(parts, list) or not parts:
        raise BookError("parts is a list of {sku, qty} for what goes into the item")
    clean, seen = [], set()
    for part in parts:
        p = str((part or {}).get("sku") or "")
        if p not in items:
            raise BookError(f"part {p!r} is not an item in the book: save it first")
        if p == sku:
            raise BookError("an item cannot be its own part")
        if p in seen:
            raise BookError(f"part {p} is listed twice")
        seen.add(p)
        qty = D(part.get("qty"), "qty")
        if qty <= 0:
            raise BookError(f"part {p}: qty must be above zero")
        clean.append({"sku": p, "qty": str(q3(qty))})
    makes = D(args.get("makes") or 1, "makes")
    if makes <= 0:
        raise BookError("makes must be above zero")
    return {"sku": sku, "makes": str(q3(makes)), "parts": clean}


# ---------------------------------------------------------------------------------------------------------------- pricing

def own_state(profile: dict) -> str:
    return str(profile.get("gstin") or "")[:2] or state_code(profile.get("state")) or ""


def place_of_supply(profile: dict, party: dict, kind: str) -> str:
    """Goods and most services: the buyer's state for a sale, the business's own state for a purchase."""
    if kind in SALES:
        return party.get("state") or own_state(profile)
    return own_state(profile)


def hsn_needed(profile: dict, b2b: bool) -> int:
    """Digits of HSN an invoice line needs (Notification 78/2020): 6 above Rs 5 crore AATO; 4 on B2B up to it; none on B2C up to it."""
    if profile.get("turnover") in EINVOICE_BANDS:
        return 6
    return 4 if b2b else 0


def price(profile: dict, party: dict, items: dict, lines: list, kind: str, day: date) -> dict:
    """Lines with their taxable value and GST worked out by code: rate from the line or the item, tax rate always from the item,
    CGST + SGST inside a state and IGST across states. Returns {lines, totals, supply, place, problems, warnings}."""
    if not isinstance(lines, list) or not lines:
        raise BookError("lines is a list of {sku, qty, rate?, discount_pct?}")
    if len(lines) > 200:
        raise BookError("at most 200 lines in one document")
    sale = kind in SALES
    own = own_state(profile)
    if not own:
        raise BookError("the business's GSTIN or state is not saved yet: books_setup first")
    place = place_of_supply(profile, party, kind)
    if not sale:
        place = own
        supplier_state = party.get("state") or own
        inter = supplier_state != own
    else:
        inter = place != own
    b2b = bool(party.get("gstin"))
    digits = hsn_needed(profile, b2b) if sale else 0
    out, problems, warnings = [], [], []
    for n, line in enumerate(lines, 1):
        if not isinstance(line, dict):
            raise BookError(f"line {n} must be an object with sku and qty")
        sku = str(line.get("sku") or "").strip()
        item = items.get(sku)
        if item is None:
            raise BookError(f"line {n}: {sku!r} is not an item in the book (books_find kind item, or books_save the item first)")
        qty = D(line.get("qty"), f"line {n} qty")
        if qty <= 0:
            raise BookError(f"line {n} ({sku}): qty must be above zero")
        if line.get("rate") not in (None, ""):
            rate = D(line["rate"], f"line {n} rate")
        else:
            rate = D(item.get("sale_rate" if sale else "purchase_rate") or 0)
            if not rate:
                problems.append(f"{sku}: no rate given and none saved for the item")
        if rate < 0:
            raise BookError(f"line {n} ({sku}): rate cannot be below zero")
        disc = D(line.get("discount_pct") or 0, f"line {n} discount_pct")
        if not 0 <= disc <= 100:
            raise BookError(f"line {n} ({sku}): discount_pct is 0 to 100")
        gst = D(item["gst_rate"])
        gross = q2(qty * rate)
        taxable = q2(qty * rate * (100 - disc) / 100)
        igst = q2(taxable * gst / 100) if inter else Decimal(0)
        cgst = Decimal(0) if inter else q2(taxable * gst / 200)
        sgst = cgst
        hsn = str(item.get("hsn") or "")
        if sale and digits and len(hsn) < digits:
            problems.append(f"{sku}: HSN {'is missing' if not hsn else hsn + ' is too short'}; this invoice needs at least {digits} digits")
        if day >= NEW_RATES_FROM and gst in OLD_RATES:
            warnings.append(f"{sku} is at {gst}%: 12% and 28% mostly ended on 22 Sep 2025. Check the item's rate before issuing.")
        if item.get("mrp") and sale and rate > D(item["mrp"]):
            problems.append(f"{sku}: rate {rs(rate)} is above the MRP {rs(item['mrp'])}")
        row = {"sku": sku, "name": item["name"], "hsn": hsn, "unit": item.get("unit", "NOS"), "kind": item.get("kind", "goods"),
               "qty": str(q3(qty)), "rate": str(q2(rate)), "discount_pct": str(q2(disc)), "gross": str(gross), "taxable": str(taxable),
               "gst_rate": str(gst), "cgst": str(cgst), "sgst": str(sgst), "igst": str(igst), "total": str(taxable + cgst + sgst + igst)}
        if gst == 0:
            row["zero"] = item.get("zero", "nil")
        for key in ("batch", "expiry"):
            if line.get(key) not in (None, ""):
                row[key] = str(line[key])[:30]
        out.append(row)
    return {"lines": out, "totals": totals(out, rounded=kind in ("invoice", "credit_note", "bill")), "supply": "inter" if inter else "intra",
            "place": place, "problems": sorted(set(problems)), "warnings": sorted(set(warnings))}


def totals(lines: list, rounded: bool = True) -> dict:
    t = {k: sum((D(line[k]) for line in lines), Decimal(0)) for k in ("taxable", "cgst", "sgst", "igst")}
    exact = t["taxable"] + t["cgst"] + t["sgst"] + t["igst"]
    grand = exact.quantize(Decimal(1), ROUND_HALF_UP) if rounded else exact
    return {**{k: str(q2(v)) for k, v in t.items()}, "tax": str(q2(t["cgst"] + t["sgst"] + t["igst"])),
            "round_off": str(q2(grand - exact)), "total": str(q2(grand))}


def owed_under_reverse_charge(lines: list) -> dict:
    """A reverse-charge bill's totals: the supplier charged no GST, so the bill is its value (the tax stays on the lines, the
    business's own to pay)."""
    return totals([{**line, "cgst": "0", "sgst": "0", "igst": "0"} for line in lines])


def by_rate(lines: list) -> dict:
    """{rate: {taxable, cgst, sgst, igst, qty}} for the GST files and Tally."""
    out: dict[Decimal, dict] = {}
    for line in lines:
        row = out.setdefault(D(line["gst_rate"]), {"taxable": Decimal(0), "cgst": Decimal(0), "sgst": Decimal(0), "igst": Decimal(0)})
        for k in ("taxable", "cgst", "sgst", "igst"):
            row[k] += D(line[k])
    return out


# ---------------------------------------------------------------------------------------------------------------- numbers

def number(kind: str, profile: dict, day: date, used: list[str]) -> str:
    prefix = (profile.get("invoice_prefix") or "INV") if kind == "invoice" else PREFIX[kind]
    made = X.next_number(prefix, X.fy_of(day), used)
    if len(made) > 16:
        raise BookError("the invoice prefix makes numbers over 16 characters; use a shorter invoice_prefix")
    return made


# ---------------------------------------------------------------------------------------------------------------- stock

def on_hand(moves: list[dict]) -> dict:
    """{sku: {batch_key: {qty, batch, expiry}}} from the stock moves; batch_key '' for stock kept without batches."""
    stock: dict[str, dict] = {}
    for m in moves:
        key = f"{m.get('batch') or ''}|{m.get('expiry') or ''}"
        row = stock.setdefault(m["sku"], {}).setdefault(key, {"qty": Decimal(0), "batch": m.get("batch") or "", "expiry": m.get("expiry") or ""})
        row["qty"] += D(m["qty"])
    return stock


def qty_of(stock: dict, sku: str) -> Decimal:
    return sum((b["qty"] for b in stock.get(sku, {}).values()), Decimal(0))


def pick(stock: dict, sku: str, qty: Decimal, day: date) -> list[dict]:
    """Which batches go out: earliest expiry first (FEFO), never an expired one. Refuses when there is not enough good stock."""
    good, expired = [], Decimal(0)
    for b in stock.get(sku, {}).values():
        if b["qty"] <= 0:
            continue
        exp = X.parse_day(b["expiry"]) if b["expiry"] else None
        if exp and exp < day:
            expired += b["qty"]
            continue
        good.append((exp or date.max, b["batch"], b))
    good.sort(key=lambda g: (g[0], g[1]))
    left, out = qty, []
    for exp, _, b in good:
        if left <= 0:
            break
        take = min(left, b["qty"])
        out.append({"batch": b["batch"], "expiry": b["expiry"], "qty": take})
        left -= take
    if left > 0:
        have = qty - left
        extra = f" ({qty_text(expired)} more is past its expiry)" if expired else ""
        raise BookError(f"{sku}: only {qty_text(have)} in stock{extra}, {qty_text(qty)} needed. Record the goods received "
                        "(books_receive), a production run, or a stock count (books_adjust) first.")
    return out


def average_cost(old_qty: Decimal, old_cost: Decimal, in_qty: Decimal, in_rate: Decimal) -> Decimal:
    if old_qty <= 0:
        return q2(in_rate)
    if old_qty + in_qty <= 0:
        return q2(old_cost)
    return q2((old_qty * old_cost + in_qty * in_rate) / (old_qty + in_qty))


def round_up_to(qty: Decimal, pack: Decimal) -> Decimal:
    if pack <= 0:
        return qty
    return (qty / pack).to_integral_value(ROUND_CEILING) * pack


def reorder(items: dict, stock: dict, incoming: dict, parties: dict) -> dict:
    """What to order and from whom, Odoo's min/max rule: when stock on hand plus what is already ordered is at or below the reorder
    level, order the reorder quantity (or enough to get back above the level), rounded up to the supplier's pack size."""
    by_supplier: dict[str, list] = {}
    no_supplier = []
    for sku, item in sorted(items.items()):
        level = D(item.get("reorder_level") or 0)
        if item.get("kind") == "service" or level <= 0:
            continue
        have, coming = qty_of(stock, sku), D(incoming.get(sku) or 0)
        if have + coming > level:
            continue
        want = max(D(item.get("reorder_qty") or level), level - (have + coming) + 1)
        qty = round_up_to(want, D(item.get("pack_size") or 0))
        row = {"sku": sku, "name": item["name"], "on_hand": qty_text(have), "on_order": qty_text(coming), "reorder_level": qty_text(level),
               "qty": str(q3(qty)), "rate": item.get("purchase_rate") or ""}
        supplier = item.get("supplier") or ""
        if supplier not in parties:
            no_supplier.append(row)
        else:
            by_supplier.setdefault(supplier, []).append(row)
    return {"by_supplier": by_supplier, "no_supplier": no_supplier}


def bom_needs(bom: dict, qty: Decimal) -> list[dict]:
    makes = D(bom["makes"])
    return [{"sku": p["sku"], "qty": q3(D(p["qty"]) * qty / makes)} for p in bom["parts"]]


def shortages(bom: dict, qty: Decimal, stock: dict, day: date) -> list[dict]:
    out = []
    for need in bom_needs(bom, qty):
        have = Decimal(0)
        for b in stock.get(need["sku"], {}).values():
            exp = X.parse_day(b["expiry"]) if b["expiry"] else None
            if b["qty"] > 0 and not (exp and exp < day):
                have += b["qty"]
        if have < need["qty"]:
            out.append({"sku": need["sku"], "needed": qty_text(need["qty"]), "in_stock": qty_text(have), "short": qty_text(need["qty"] - have)})
    return out


# ---------------------------------------------------------------------------------------------------------------- money owed

def open_amount(doc: dict, payments: list[dict], notes: list[dict] | None = None) -> Decimal:
    """What is still to be paid on an invoice or bill: its total less what payments settled and less its issued credit notes."""
    paid = sum((D(a["amount"]) for p in payments if p.get("status") != "cancelled" for a in p.get("allocations") or [] if a.get("doc") == doc["id"]),
               Decimal(0))
    credited = sum((D(n["totals"]["total"]) for n in notes or [] if n.get("against") == doc["id"] and n.get("status") == "issued"), Decimal(0))
    return q2(D(doc["totals"]["total"]) - paid - credited)


def due_date(kind: str, party: dict, day: date, given: date | None = None) -> tuple[date, str]:
    """When a bill or invoice falls due, and why. A micro or small supplier's bill: the MSMED Act's 45 days (15 with no agreement)."""
    if kind == "bill" and party.get("msme") in ("micro", "small"):
        agreed = party.get("agreed_days")
        days = min(int(agreed), MSME_MAX_DAYS) if agreed else MSME_NO_AGREEMENT_DAYS
        latest = day + timedelta(days=days)
        if given and given <= latest:
            return given, f"due date on the bill (within the MSMED Act's {days} days)"
        return latest, (f"MSMED Act s.15: a {party['msme']} supplier is paid within {days} days"
                        + ("" if agreed else " when no credit period was agreed in writing"))
    if given:
        return given, "due date given"
    days = int(party.get("credit_days") or 0)
    return day + timedelta(days=days), (f"{days} days' credit" if days else "due on the date")


def allocate(amount: Decimal, open_docs: list[tuple[dict, Decimal]]) -> tuple[list[dict], Decimal]:
    """Oldest first; returns (allocations, what is left over as an advance)."""
    left, out = amount, []
    for doc, owed in sorted(open_docs, key=lambda x: (x[0].get("due") or x[0]["date"], x[0]["date"], x[0].get("number") or "")):
        if left <= 0:
            break
        if owed <= 0:
            continue
        take = min(left, owed)
        out.append({"doc": doc["id"], "number": doc.get("number") or doc.get("ref") or doc["id"], "amount": str(q2(take))})
        left -= take
    return out, q2(left)


def ageing(rows: list[tuple[dict, Decimal]], day: date) -> dict:
    buckets = {"not_due": Decimal(0), "1_30": Decimal(0), "31_60": Decimal(0), "61_90": Decimal(0), "over_90": Decimal(0)}
    for doc, owed in rows:
        late = (day - X.parse_day(doc.get("due") or doc["date"])).days
        key = "not_due" if late <= 0 else "1_30" if late <= 30 else "31_60" if late <= 60 else "61_90" if late <= 90 else "over_90"
        buckets[key] += owed
    return {k: rs(v) for k, v in buckets.items()}


def match_bill(bill_lines: list[dict], po: dict | None, received: dict) -> list[str]:
    """The three-way check (order, goods received, bill): billed more than received, a rate above the order's, items not ordered."""
    problems = []
    ordered = {line["sku"]: line for line in (po or {}).get("lines") or []}
    for line in bill_lines:
        sku, qty, rate = line["sku"], D(line["qty"]), D(line["rate"])
        got = D(received.get(sku) or 0)
        if qty > got:
            problems.append(f"{sku}: billed {qty_text(qty)}, received {qty_text(got)}")
        if po is not None:
            if sku not in ordered:
                problems.append(f"{sku}: on the bill but not on {po.get('number') or 'the order'}")
            elif rate > D(ordered[sku]["rate"]):
                problems.append(f"{sku}: billed at {rs(rate)}, ordered at {rs(ordered[sku]['rate'])}")
    return problems


def reminder_text(profile: dict, party: dict, rows: list[tuple[dict, Decimal]], day: date) -> str:
    owed = sum((o for _, o in rows), Decimal(0))
    numbers = ", ".join(d.get("number") or d["id"] for d, _ in rows[:6]) + ("..." if len(rows) > 6 else "")
    oldest = min(X.parse_day(d.get("due") or d["date"]) for d, _ in rows)
    business = profile.get("trade_name") or profile.get("legal_name") or ""
    if party.get("language") == "hi":
        return (f"नमस्ते {party['name']} जी, बिल {numbers} का ₹{rs(owed)} बाकी है (सबसे पुराना {oldest:%d-%m-%Y} को देय था)। "
                f"कृपया सुविधा अनुसार भुगतान कर दें। अगर भुगतान हो चुका है तो कृपया इस संदेश को अनदेखा करें। धन्यवाद, {business}").strip(", ")
    return (f"Namaste {party['name']} ji, a gentle reminder that Rs {rs(owed)} is due on invoice(s) {numbers} "
            f"(the oldest was due on {oldest:%d %b %Y}). Please pay at your convenience, and ignore this if it is already paid. "
            f"Thank you, {business}").strip(", ")


# ---------------------------------------------------------------------------------------------------------------- GST

def einvoice_needed(profile: dict, doc: dict, party: dict) -> bool:
    return profile.get("turnover") in EINVOICE_BANDS and bool(party.get("gstin")) and doc["kind"] in ("invoice", "credit_note")


def einvoice_last_day(profile: dict, doc: dict) -> date | None:
    """The IRP refuses documents older than 30 days for AATO of Rs 10 crore and above (from 1 Apr 2025)."""
    if profile.get("turnover") != "above_10cr":
        return None
    return X.parse_day(doc["date"]) + timedelta(days=30)


def eway_note(doc: dict) -> str:
    """'' or what to do about an e-way bill for a document that moves goods."""
    if doc["kind"] not in ("invoice", "delivery") or not any(line.get("kind", "goods") == "goods" for line in doc["lines"]):
        return ""
    value = D(doc["totals"]["total"]) if doc.get("totals") else Decimal(0)
    if value <= EWAY_LIMIT:
        return ""
    if doc.get("supply") == "inter":
        return f"needs an e-way bill: goods worth Rs {rs(value)} going to another state (over Rs 50,000)"
    return f"may need an e-way bill: goods worth Rs {rs(value)} (over Rs 50,000; your state's own limit for moves inside it applies)"


def einvoice_json(profile: dict, party: dict, doc: dict) -> tuple[dict, list[str]]:
    """The IRP's e-invoice JSON (schema 1.1) for a B2B invoice or credit note, to upload on the IRP or through the owner's GSP."""
    problems = []
    seller_pin = re.sub(r"\D", "", str(profile.get("pin") or ""))
    if not X.gstin_ok(profile.get("gstin")):
        problems.append("the business's GSTIN is missing or wrong (books_setup)")
    for key, label in (("address", "address"), ("city", "city or town")):
        if not profile.get(key):
            problems.append(f"the business's {label} is missing (books_setup {key})")
    if len(seller_pin) != 6:
        problems.append("the business's PIN code is missing (books_setup pin)")
    if not party.get("gstin"):
        problems.append(f"{party.get('name')} has no GSTIN: an e-invoice is only for registered buyers")
    if not party.get("address") or not party.get("city"):
        problems.append(f"{party.get('name')}'s address and city are missing (books_save party)")
    if len(str(doc.get("number") or "")) > 16:
        problems.append("the document number is over 16 characters")
    inter = doc.get("supply") == "inter"
    items, n = [], 0
    for line in doc["lines"]:
        n += 1
        gross, taxable = D(line.get("gross") or line["taxable"]), D(line["taxable"])
        row = {"SlNo": str(n), "PrdDesc": line["name"][:300], "IsServc": "Y" if line.get("kind") == "service" else "N",
               "HsnCd": line.get("hsn") or "", "Qty": float(D(line["qty"])), "Unit": line.get("unit") or "NOS",
               "UnitPrice": float(q2(line["rate"])), "TotAmt": float(q2(gross)), "Discount": float(q2(gross - taxable)),
               "AssAmt": float(q2(taxable)), "GstRt": float(D(line["gst_rate"])), "IgstAmt": float(q2(line["igst"])),
               "CgstAmt": float(q2(line["cgst"])), "SgstAmt": float(q2(line["sgst"])), "TotItemVal": float(q2(line["total"]))}
        if len(row["HsnCd"]) not in (4, 6, 8):
            problems.append(f"{line['sku']}: HSN is missing or not 4, 6 or 8 digits")
        if row["IsServc"] == "Y":
            row.pop("Qty")
            row.pop("Unit")
        if line.get("batch"):
            row["BchDtls"] = {"Nm": line["batch"][:20], **({"ExpDt": X.parse_day(line["expiry"]).strftime("%d/%m/%Y")} if line.get("expiry") and X.parse_day(line["expiry"]) else {})}
        items.append(row)
    t = doc["totals"]
    body = {"Version": "1.1",
            "TranDtls": {"TaxSch": "GST", "SupTyp": "B2B", "RegRev": "N", "IgstOnIntra": "N"},
            "DocDtls": {"Typ": "CRN" if doc["kind"] == "credit_note" else "INV", "No": doc.get("number") or "",
                        "Dt": X.parse_day(doc["date"]).strftime("%d/%m/%Y")},
            "SellerDtls": {"Gstin": profile.get("gstin") or "", "LglNm": profile.get("legal_name") or "",
                           **({"TrdNm": profile["trade_name"]} if profile.get("trade_name") else {}),
                           "Addr1": str(profile.get("address") or "")[:100], "Loc": str(profile.get("city") or "")[:50],
                           "Pin": int(seller_pin) if len(seller_pin) == 6 else 0, "Stcd": own_state(profile)},
            "BuyerDtls": {"Gstin": party.get("gstin") or "", "LglNm": party.get("name") or "", "Pos": doc.get("place") or "",
                          "Addr1": str(party.get("address") or "")[:100], "Loc": str(party.get("city") or "")[:50],
                          **({"Pin": int(party["pin"])} if party.get("pin") else {}), "Stcd": (party.get("gstin") or "")[:2]},
            "ItemList": items,
            "ValDtls": {"AssVal": float(D(t["taxable"])), "CgstVal": float(D(t["cgst"])), "SgstVal": float(D(t["sgst"])),
                        "IgstVal": float(D(t["igst"])), "RndOffAmt": float(D(t["round_off"])), "TotInvVal": float(D(t["total"]))}}
    if doc["kind"] == "credit_note" and doc.get("against_number"):
        body["RefDtls"] = {"PrecDocDtls": [{"InvNo": doc["against_number"], "InvDt": X.parse_day(doc["against_date"]).strftime("%d/%m/%Y")}]}
    if not inter and D(t["igst"]):
        problems.append("IGST on a sale inside the state")
    return body, sorted(set(problems))


def gstr1(profile: dict, docs: list[dict], parties: dict, period: str) -> dict:
    """The GSTR-1 upload file ('Prepare offline' JSON) for one month from the book's issued invoices and credit notes: B2B with one
    item per GST rate, B2C large and small, notes, nil-rated, the HSN summary split B2B/B2C with quantities, and documents issued."""
    gstin = str(profile.get("gstin") or "").upper()
    problems: list[str] = []
    if not X.gstin_ok(gstin):
        problems.append("the business's GSTIN is missing or fails the GSTIN check")
    if not re.fullmatch(r"(0[1-9]|1[0-2])\d{4}", period or ""):
        raise BookError("month must be YYYY-MM")
    month = f"{period[2:]}-{period[:2]}"
    own = own_state(profile)
    mine = [d for d in docs if d["kind"] in ("invoice", "credit_note") and d.get("number") and str(d["date"])[:7] == month]
    issued = [d for d in mine if d["status"] != "cancelled"]
    out: dict = {"gstin": gstin, "fp": period}
    b2b: dict[str, list] = {}
    b2cl: dict[str, list] = {}
    b2cs: dict[tuple, dict] = {}
    cdnr: dict[str, list] = {}
    cdnur: list = []
    nil: dict[str, dict] = {}
    hsn: dict[tuple, dict] = {}
    by_id = {d["id"]: d for d in docs}

    def add_hsn(tab, line, sign):
        code = line.get("hsn") or ""
        if not code:
            problems.append(f"{line['sku']}: HSN is missing (table 12)")
        unit = "NA" if line.get("kind") == "service" else (line.get("unit") or "NOS")      # a service has no quantity: one row per SAC and rate
        key = (tab, code, D(line["gst_rate"]), unit)
        row = hsn.setdefault(key, {"hsn_sc": code or "0", "desc": line["name"][:30], "uqc": unit,
                                   "qty": Decimal(0), "rt": float(D(line["gst_rate"])), "txval": Decimal(0), "iamt": Decimal(0),
                                   "camt": Decimal(0), "samt": Decimal(0), "csamt": 0})
        if line.get("kind") != "service":
            row["qty"] += sign * D(line["qty"])
        for k, src in (("txval", "taxable"), ("iamt", "igst"), ("camt", "cgst"), ("samt", "sgst")):
            row[k] += sign * D(line[src])

    def itms(lines):
        rows = []
        for n, (rate, v) in enumerate(sorted(by_rate(lines).items()), 1):
            rows.append({"num": n, "itm_det": {"txval": float(q2(v["taxable"])), "rt": float(rate), "iamt": float(q2(v["igst"])),
                                               "camt": float(q2(v["cgst"])), "samt": float(q2(v["sgst"])), "csamt": 0}})
        return rows

    def nil_key(party, inter):
        return ("INTR" if inter else "INTRA") + ("B2B" if party.get("gstin") else "B2C")

    for d in issued:
        party = parties.get(d["party"], {})
        ctin = party.get("gstin") or ""
        if ctin and not X.gstin_ok(ctin):
            problems.append(f"{d['number']}: {party.get('name', 'the buyer')}'s GSTIN {ctin} fails the GSTIN check; correct the party first")
        inter = d.get("place") != own
        val = float(q2(d["totals"]["total"]))
        taxed = [line for line in d["lines"] if D(line["gst_rate"]) > 0]
        for line in d["lines"]:
            if D(line["gst_rate"]) == 0:
                row = nil.setdefault(nil_key(party, inter), {"nil": Decimal(0), "exempt": Decimal(0), "non_gst": Decimal(0)})
                row[line.get("zero", "nil")] += D(line["taxable"]) if d["kind"] == "invoice" else -D(line["taxable"])
            add_hsn("hsn_b2b" if ctin else "hsn_b2c", line, 1 if d["kind"] == "invoice" else -1)
        if not taxed:
            continue
        if d["kind"] == "invoice":
            if ctin:
                b2b.setdefault(ctin, []).append({"inum": d["number"], "idt": X._gstr_date(d["date"]), "val": val, "pos": d["place"],
                                                 "rchrg": "N", "inv_typ": "R", "itms": itms(taxed)})
            elif inter and D(d["totals"]["total"]) > X.B2CL_ABOVE:
                b2cl.setdefault(d["place"], []).append({"inum": d["number"], "idt": X._gstr_date(d["date"]), "val": val,
                                                        "itms": [{"num": i["num"], "itm_det": {k: i["itm_det"][k] for k in ("txval", "rt", "iamt", "csamt")}} for i in itms(taxed)]})
            else:
                for rate, v in by_rate(taxed).items():
                    k = ("INTER" if inter else "INTRA", d["place"], rate)
                    row = b2cs.setdefault(k, {"sply_ty": k[0], "pos": d["place"], "typ": "OE", "rt": float(rate), "txval": Decimal(0),
                                              "iamt": Decimal(0), "camt": Decimal(0), "samt": Decimal(0), "csamt": 0})
                    for kk, src in (("txval", "taxable"), ("iamt", "igst"), ("camt", "cgst"), ("samt", "sgst")):
                        row[kk] += v[src]
        else:
            original = by_id.get(d.get("against") or "", {})
            if ctin:
                cdnr.setdefault(ctin, []).append({"ntty": "C", "nt_num": d["number"], "nt_dt": X._gstr_date(d["date"]), "val": val,
                                                  "pos": d["place"], "rchrg": "N", "inv_typ": "R", "itms": itms(taxed)})
            elif inter and original and D(original["totals"]["total"]) > X.B2CL_ABOVE:
                cdnur.append({"ntty": "C", "nt_num": d["number"], "nt_dt": X._gstr_date(d["date"]), "val": val, "typ": "B2CL",
                              "pos": d["place"], "itms": [{"num": i["num"], "itm_det": {k: i["itm_det"][k] for k in ("txval", "rt", "iamt", "csamt")}} for i in itms(taxed)]})
            else:
                for rate, v in by_rate(taxed).items():
                    k = ("INTER" if inter else "INTRA", d["place"], rate)
                    row = b2cs.setdefault(k, {"sply_ty": k[0], "pos": d["place"], "typ": "OE", "rt": float(rate), "txval": Decimal(0),
                                              "iamt": Decimal(0), "camt": Decimal(0), "samt": Decimal(0), "csamt": 0})
                    for kk, src in (("txval", "taxable"), ("iamt", "igst"), ("camt", "cgst"), ("samt", "sgst")):
                        row[kk] -= v[src]
    if b2b:
        out["b2b"] = [{"ctin": k, "inv": v} for k, v in b2b.items()]
    if b2cl:
        out["b2cl"] = [{"pos": k, "inv": v} for k, v in b2cl.items()]
    if b2cs:
        out["b2cs"] = [{**r, **{k: float(q2(r[k])) for k in ("txval", "iamt", "camt", "samt")}} for r in b2cs.values()]
    if cdnr:
        out["cdnr"] = [{"ctin": k, "nt": v} for k, v in cdnr.items()]
    if cdnur:
        out["cdnur"] = cdnur
    if nil:
        out["nil"] = {"inv": [{"sply_ty": k, "nil_amt": float(q2(v["nil"])), "expt_amt": float(q2(v["exempt"])), "ngsup_amt": float(q2(v["non_gst"]))}
                              for k, v in sorted(nil.items())]}
    if hsn:
        out["hsn"] = {}
        for (tab, *_), row in hsn.items():
            out["hsn"].setdefault(tab, []).append({**row, **{k: float(q2(row[k])) for k in ("txval", "iamt", "camt", "samt")},
                                                   "qty": float(q3(row["qty"]))})
        for tab in out["hsn"]:
            for n, row in enumerate(out["hsn"][tab], 1):
                row["num"] = n
    invoices = [d["number"] for d in mine if d["kind"] == "invoice"]
    notes = [d["number"] for d in mine if d["kind"] == "credit_note"]
    cancelled = [d["number"] for d in mine if d["status"] == "cancelled"]
    det = []
    if invoices:
        det.append({"doc_num": 1, "docs": X.series_ranges([n for n in invoices if n not in cancelled], [n for n in invoices if n in cancelled])})
    if notes:
        det.append({"doc_num": 5, "docs": X.series_ranges([n for n in notes if n not in cancelled], [n for n in notes if n in cancelled])})
    if det:
        out["doc_issue"] = {"doc_det": det}
    sign = lambda d: 1 if d["kind"] == "invoice" else -1
    summary = {"invoices": sum(1 for d in issued if d["kind"] == "invoice"), "credit_notes": sum(1 for d in issued if d["kind"] == "credit_note"),
               "cancelled": len(cancelled),
               **{k: rs(sum((sign(d) * D(d["totals"][k]) for d in issued), Decimal(0))) for k in ("taxable", "cgst", "sgst", "igst")}}
    return {"json": out, "summary": summary, "problems": sorted(set(problems))}


def gstr3b(profile: dict, docs: list[dict], parties: dict, month: str, *, not_in_2b=(), late_in_2b=()) -> dict:
    """The month's GSTR-3B working: outward tax (3.1a), nil-rated and exempt (3.1c), tax on purchases under reverse charge (3.1d),
    non-GST supplies (3.1e), inter-state sales to unregistered buyers (3.2), input tax from supplier bills (4A3 reverse charge,
    4A5 the rest), what s.17(5) blocks (4B1), and the set-off in the order of Rule 88A, with the cash to pay. Tax under reverse charge
    is paid in cash, never from credit. not_in_2b: ids of the month's bills that are missing from its GSTR-2B, whose tax waits;
    late_in_2b: ids of earlier months' bills that are in this month's GSTR-2B. A working for the owner and their CA."""
    own = own_state(profile)
    taxes = ("igst", "cgst", "sgst")
    zero = lambda: {k: Decimal(0) for k in taxes}
    out = {"taxable": Decimal(0), **zero()}
    nil_exempt = non_gst = Decimal(0)
    inter_b2c: dict[str, dict] = {}
    rcm = {"taxable": Decimal(0), **zero()}
    itc, itc_rcm, blocked = zero(), zero(), zero()
    waits = zero()
    bills = 0
    for d in docs:
        late = d["kind"] == "bill" and d.get("id") in late_in_2b and str(d["date"])[:7] < month and not d.get("reverse_charge")
        if (str(d["date"])[:7] != month and not late) or d["status"] == "cancelled" or not d.get("number"):
            continue
        party = parties.get(d.get("party"), {})
        if d["kind"] in ("invoice", "credit_note"):
            s = 1 if d["kind"] == "invoice" else -1
            for line in d["lines"]:
                if D(line["gst_rate"]) == 0:
                    if line.get("zero") == "non_gst":
                        non_gst += s * D(line["taxable"])
                    else:
                        nil_exempt += s * D(line["taxable"])
                    continue
                for k in out:
                    out[k] += s * D(line["taxable" if k == "taxable" else k])
                if not party.get("gstin") and d.get("place") != own:
                    row = inter_b2c.setdefault(d["place"], {"taxable": Decimal(0), "igst": Decimal(0)})
                    row["taxable"] += s * D(line["taxable"])
                    row["igst"] += s * D(line["igst"])
        elif d["kind"] == "bill" and d.get("reverse_charge"):
            # The business pays this tax itself (the supplier charged none); once paid, it is input tax like any other.
            bills += 1
            tax = {k: sum((D(line[k]) for line in d["lines"]), Decimal(0)) for k in taxes}
            rcm["taxable"] += sum((D(line["taxable"]) for line in d["lines"]), Decimal(0))
            for k in taxes:
                rcm[k] += tax[k]
                itc_rcm[k] += tax[k]
                if d.get("blocked_itc"):
                    blocked[k] += tax[k]
        elif d["kind"] == "bill" and party.get("gstin") and d.get("id") in not_in_2b:
            for k in taxes:
                waits[k] += D(d["totals"][k])
        elif d["kind"] == "bill" and party.get("gstin"):
            bills += 1
            for k in taxes:
                itc[k] += D(d["totals"][k])
                if d.get("blocked_itc"):
                    blocked[k] += D(d["totals"][k])
    owe = {k: out[k] for k in taxes}
    credit = {k: itc[k] + itc_rcm[k] - blocked[k] for k in taxes}

    def use(src, dst, most=None):
        take = min(credit[src], owe[dst], credit[src] if most is None else max(Decimal(0), most))
        credit[src] -= take
        owe[dst] -= take
    use("igst", "igst")
    # Rule 88A: what is left of the IGST credit goes to CGST and SGST, in any order, before their own credit is used. It goes first
    # where their own credit falls short, so none of it lies unused while cash is paid.
    for k in ("cgst", "sgst"):
        use("igst", k, owe[k] - credit[k])
    for k in ("cgst", "sgst"):
        use("igst", k)
    for src, dst in (("cgst", "cgst"), ("cgst", "igst"), ("sgst", "sgst"), ("sgst", "igst")):
        use(src, dst)
    money = lambda row: {k: rs(v) for k, v in row.items()}
    return {"month": month, "outward_3_1_a": money(out), "nil_rated_3_1_c": rs(nil_exempt), "reverse_charge_3_1_d": money(rcm),
            "non_gst_3_1_e": rs(non_gst),
            "inter_state_unregistered_3_2": [{"state": STATE_NAMES.get(k, k), "taxable": rs(v["taxable"]), "igst": rs(v["igst"])}
                                             for k, v in sorted(inter_b2c.items())],
            "input_tax_4_a_3": money(itc_rcm), "input_tax_4_a_5": money(itc), "blocked_4_b_1": money(blocked),
            **({"left_out_not_in_2b": money(waits)} if not_in_2b else {}),
            "bills_with_input_tax": bills,
            "cash_to_pay": {k: rs(v + rcm[k]) for k, v in owe.items()}, "reverse_charge_in_cash": money({k: rcm[k] for k in taxes}),
            "credit_left": money(credit),
            "note": "Input tax counts only what shows in your GSTR-2B: check the bills against it before filing. Tax on bills marked "
                    "blocked (s.17(5)) is shown in 4(A) and taken back in 4(B)(1). Reverse-charge tax is paid in cash. Your CA files the return."}


# ---------------------------------------------------------------------------------------------------------------- Tally

TALLY_LEDGERS = {"sales": "Sales @ {rate}%", "purchase": "Purchase @ {rate}%", "output_cgst": "Output CGST", "output_sgst": "Output SGST",
                 "output_igst": "Output IGST", "input_cgst": "Input CGST", "input_sgst": "Input SGST", "input_igst": "Input IGST",
                 "round_off": "Round Off", "bank": "Bank", "cash": "Cash", "rcm_cgst": "CGST Payable (Reverse Charge)",
                 "rcm_sgst": "SGST Payable (Reverse Charge)", "rcm_igst": "IGST Payable (Reverse Charge)"}


def _entry(ledger: str, amount: Decimal, party: bool = False) -> str:
    """One ledger line. Tally's sign: a debit is ISDEEMEDPOSITIVE Yes with a negative AMOUNT; a credit is No with a positive one."""
    debit = amount < 0
    return (f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{escape(ledger)}</LEDGERNAME><ISDEEMEDPOSITIVE>{'Yes' if debit else 'No'}</ISDEEMEDPOSITIVE>"
            + ("<ISPARTYLEDGER>Yes</ISPARTYLEDGER>" if party else "") + f"<AMOUNT>{q2(amount):f}</AMOUNT></ALLLEDGERENTRIES.LIST>")


# The group each ledger sits under in Tally, and for the tax ledgers which tax it is.
TALLY_GROUPS = {"sales": "Sales Accounts", "purchase": "Purchase Accounts", "round_off": "Indirect Expenses", "bank": "Bank Accounts", "cash": "Cash-in-Hand"}
TALLY_TAX_HEADS = {"cgst": "CGST", "sgst": "SGST/UTGST", "igst": "IGST"}


def tally_ledgers(profile: dict, docs: list[dict], payments: list[dict], parties: dict, wanted: list[str]) -> str:
    """Tally import XML (Import > Masters) that creates the ledgers the month's vouchers use: TallyPrime refuses a voucher whose ledger
    does not exist (tried on TallyPrime 7.2, 2 Jan 2027). Each under its usual group, parties with their state and GSTIN. Cash is left
    out: every Tally company has it. IMPORTDUPS: a ledger the owner already has stays as it is (without it Tally moved one to our group)."""
    names = {**TALLY_LEDGERS, **{k: v for k, v in (profile.get("tally_ledgers") or {}).items() if k in TALLY_LEDGERS and v}}
    sells_to_us = {d["party"] for d in docs if d["kind"] == "bill"} | {p["party"] for p in payments if p.get("direction") != "in"}
    buys_from_us = {d["party"] for d in docs if d["kind"] in ("invoice", "credit_note")}
    by_name = {p.get("name"): (key, p) for key, p in parties.items()}
    out = []
    for name in wanted:
        more = ""
        if name in by_name:
            key, party = by_name[name]
            group = "Sundry Creditors" if key in sells_to_us and key not in buys_from_us else "Sundry Debtors"
            state = STATE_NAMES.get(party.get("state") or "", "")
            kind = "Regular" if party.get("gstin") else "Unregistered/Consumer"
            more = (f"<COUNTRYOFRESIDENCE>India</COUNTRYOFRESIDENCE><LEDSTATENAME>{escape(state)}</LEDSTATENAME>"
                    f"<PRIORSTATENAME>{escape(state)}</PRIORSTATENAME><GSTREGISTRATIONTYPE>{kind}</GSTREGISTRATIONTYPE>"
                    f"<LEDMAILINGDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM><MAILINGNAME>{escape(name)}</MAILINGNAME><STATE>{escape(state)}</STATE>"
                    "<COUNTRY>India</COUNTRY></LEDMAILINGDETAILS.LIST>"
                    f"<LEDGSTREGDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM><GSTREGISTRATIONTYPE>{kind}</GSTREGISTRATIONTYPE>"
                    f"<PLACEOFSUPPLY>{escape(state)}</PLACEOFSUPPLY><GSTIN>{escape(party.get('gstin') or '')}</GSTIN></LEDGSTREGDETAILS.LIST>")
        else:
            key = next((k for k, v in names.items() if re.fullmatch(re.escape(v).replace(re.escape("{rate}"), r"[\d.]+"), name)), "")
            if key == "cash" and name == TALLY_LEDGERS["cash"]:
                continue
            group = TALLY_GROUPS.get(key, "Duties & Taxes")
            if key.startswith(("input_", "output_")):
                more = f"<TAXTYPE>GST</TAXTYPE><GSTDUTYHEAD>{TALLY_TAX_HEADS[key.split('_')[1]]}</GSTDUTYHEAD>"
            elif key.startswith("rcm_"):
                more = "<TAXTYPE>Others</TAXTYPE>"
        out.append(f'<TALLYMESSAGE xmlns:UDF="TallyUDF"><LEDGER NAME="{escape(name, {chr(34): "&quot;"})}" ACTION="Create"><NAME.LIST><NAME>{escape(name)}</NAME></NAME.LIST>'
                   f"<PARENT>{escape(group)}</PARENT>{more}</LEDGER></TALLYMESSAGE>")
    company = f"<SVCURRENTCOMPANY>{escape(profile['tally_company'])}</SVCURRENTCOMPANY>" if profile.get("tally_company") else ""
    company = f"<STATICVARIABLES>{company}<IMPORTDUPS>@@DUPIGNORE</IMPORTDUPS></STATICVARIABLES>"
    return ("<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>All Masters</REPORTNAME>"
            f"{company}</REQUESTDESC><REQUESTDATA>{''.join(out)}</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>")


def tally_vouchers(profile: dict, docs: list[dict], payments: list[dict], parties: dict) -> tuple[str, list[str]]:
    """Tally import XML (Gateway of Tally > Import > Vouchers) for issued invoices, credit notes, supplier bills and payments. Each
    voucher balances to the paisa; the ledger names it uses are listed so the owner can match them to their own in Tally first. Each
    voucher has its own fixed id (REMOTEID), so importing it again updates it: without one TallyPrime entered every voucher twice."""
    def remote(ident):
        return f'REMOTEID="smara-{escape(own_state(profile))}{escape(str(profile.get("gstin") or "")[2:])}-{escape(str(ident))}" '
    names = {**TALLY_LEDGERS, **{k: v for k, v in (profile.get("tally_ledgers") or {}).items() if k in TALLY_LEDGERS and v}}
    used: set[str] = set()
    vouchers = []

    def ledger(key, rate=None):
        name = names[key].replace("{rate}", f"{D(rate):g}") if rate is not None else names[key]
        used.add(name)
        return name

    for d in docs:
        if d["status"] == "cancelled" or not d.get("number") or d["kind"] not in ("invoice", "credit_note", "bill"):
            continue
        party = parties.get(d["party"]) or ({"name": ledger("cash")} if d["party"] == "cash" else {})   # a counter sale: the Cash ledger
        used.add(party.get("name", ""))
        t = d["totals"]
        sale = d["kind"] in ("invoice", "credit_note")
        s = 1 if d["kind"] == "invoice" else -1     # +1: the party owes us (a debit); credit notes and supplier bills the other way
        lines = [_entry(party.get("name", ""), -s * D(t["total"]), party=True)]
        side = "output" if sale else "input"
        blocked = d["kind"] == "bill" and bool(d.get("blocked_itc"))       # tax that cannot be claimed (s.17(5)) is part of the cost
        for rate, v in sorted(by_rate(d["lines"]).items()):
            cost = sum((D(line[tax]) for line in d["lines"] if D(line["gst_rate"]) == D(rate) for tax in ("cgst", "sgst", "igst")), Decimal(0)) if blocked else Decimal(0)
            lines.append(_entry(ledger("sales" if sale else "purchase", rate), s * (v["taxable"] + cost)))
        for tax in ("cgst", "sgst", "igst"):
            if D(t[tax]) and not blocked:
                lines.append(_entry(ledger(f"{side}_{tax}"), s * D(t[tax])))
        if D(t["round_off"]):
            lines.append(_entry(ledger("round_off"), s * D(t["round_off"])))
        if d.get("reverse_charge"):
            for tax in ("cgst", "sgst", "igst"):
                due = sum((D(line[tax]) for line in d["lines"]), Decimal(0))
                if due:
                    lines += ([] if blocked else [_entry(ledger(f"input_{tax}"), s * due)]) + [_entry(ledger(f"rcm_{tax}"), -s * due)]
        vtype = {"invoice": "Sales", "credit_note": "Credit Note", "bill": "Purchase"}[d["kind"]]
        ref = f"<REFERENCE>{escape(d.get('ref') or '')}</REFERENCE>" if d.get("ref") else ""
        vouchers.append(f'<TALLYMESSAGE xmlns:UDF="TallyUDF"><VOUCHER {remote(d["id"])}VCHTYPE="{vtype}" ACTION="Create"><DATE>{X.parse_day(d["date"]):%Y%m%d}</DATE>'
                        f"<VOUCHERTYPENAME>{vtype}</VOUCHERTYPENAME><VOUCHERNUMBER>{escape(d['number'])}</VOUCHERNUMBER>{ref}"
                        f"<PARTYLEDGERNAME>{escape(party.get('name', ''))}</PARTYLEDGERNAME><PERSISTEDVIEW>Accounting Voucher View</PERSISTEDVIEW>"
                        f"<NARRATION>{escape('Smara ' + d['id'])}</NARRATION>{''.join(lines)}</VOUCHER></TALLYMESSAGE>")
    for p in payments:
        if p.get("status") == "cancelled" or p.get("counter"):      # a counter sale's cash is in its sales voucher already
            continue
        party = parties.get(p["party"], {})
        used.add(party.get("name", ""))
        amount = D(p["amount"])
        bank = ledger("cash" if str(p.get("mode") or "").lower() == "cash" else "bank")
        if p["direction"] == "in":
            vtype, lines = "Receipt", [_entry(party.get("name", ""), amount, party=True), _entry(bank, -amount)]
        else:
            vtype, lines = "Payment", [_entry(party.get("name", ""), -amount, party=True), _entry(bank, amount)]
        vouchers.append(f'<TALLYMESSAGE xmlns:UDF="TallyUDF"><VOUCHER {remote(p["id"])}VCHTYPE="{vtype}" ACTION="Create"><DATE>{X.parse_day(p["date"]):%Y%m%d}</DATE>'
                        f"<VOUCHERTYPENAME>{vtype}</VOUCHERTYPENAME><PARTYLEDGERNAME>{escape(party.get('name', ''))}</PARTYLEDGERNAME>"
                        f"<PERSISTEDVIEW>Accounting Voucher View</PERSISTEDVIEW><NARRATION>{escape('Smara ' + p['id'] + (' ' + p['ref'] if p.get('ref') else ''))}</NARRATION>"
                        f"{''.join(lines)}</VOUCHER></TALLYMESSAGE>")
    company = f"<STATICVARIABLES><SVCURRENTCOMPANY>{escape(profile['tally_company'])}</SVCURRENTCOMPANY></STATICVARIABLES>" if profile.get("tally_company") else ""
    xml = ("<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME>"
           f"{company}</REQUESTDESC><REQUESTDATA>{''.join(vouchers)}</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>")
    return xml, sorted(n for n in used if n)


# ---------------------------------------------------------------------------------------------------------------- the daily look

def review(profile: dict, items: dict, parties: dict, docs: list[dict], payments: list[dict], moves: list[dict], day: date) -> dict:
    """What needs the owner now, most urgent first, worked out in code: stock to reorder, batches expiring, customers overdue, bills to
    pay (micro and small suppliers first), orders late, goods received with no bill, bills that do not match, drafts waiting, and the
    GST paperwork (e-invoice, e-way bill). Each item has a kind, a line for the owner and what to do next."""
    stock = on_hand(moves)
    needs: list[dict] = []
    notes = [d for d in docs if d["kind"] == "credit_note"]
    missing = [label for key, label in (("gstin", "GSTIN"), ("legal_name", "legal name"), ("address", "address"), ("pin", "PIN code"))
               if not profile.get(key)]
    if missing:
        needs.append({"kind": "setup", "urgency": 1, "text": "Business details missing: " + ", ".join(missing), "next": "books_setup"})
    incoming = incoming_qty(docs)
    plan = reorder(items, stock, incoming, parties)
    count = sum(len(v) for v in plan["by_supplier"].values()) + len(plan["no_supplier"])
    if count:
        names = [r["name"] for v in plan["by_supplier"].values() for r in v][:5] + [r["name"] for r in plan["no_supplier"]][:3]
        needs.append({"kind": "reorder", "urgency": 2, "text": f"{count} item(s) at or below their reorder level: {', '.join(names)}",
                      "next": "books_reorder makes one draft purchase order per supplier"})
    for sku, batches in sorted(stock.items()):
        for b in batches.values():
            exp = X.parse_day(b["expiry"]) if b["expiry"] else None
            if b["qty"] <= 0 or exp is None:
                continue
            left = (exp - day).days
            if left < 0:
                needs.append({"kind": "expired", "urgency": 1, "text": f"{items.get(sku, {}).get('name', sku)} batch {b['batch'] or '-'}: "
                              f"{qty_text(b['qty'])} expired on {exp:%d %b %Y}", "next": "books_adjust to write it off (the owner's card)"})
            elif left <= EXPIRY_SOON_DAYS:
                needs.append({"kind": "expiring", "urgency": 2, "text": f"{items.get(sku, {}).get('name', sku)} batch {b['batch'] or '-'}: "
                              f"{qty_text(b['qty'])} expires on {exp:%d %b %Y} ({left} days)", "next": "sell it first or return it to the supplier"})
    overdue: dict[str, list] = {}
    for d in docs:
        if d["kind"] != "invoice" or d["status"] != "issued":
            continue
        owed = open_amount(d, payments, notes)
        if owed > 0 and X.parse_day(d.get("due") or d["date"]) < day:
            overdue.setdefault(d["party"], []).append((d, owed))
    for pid, rows in sorted(overdue.items(), key=lambda kv: -sum(o for _, o in kv[1])):
        oldest = max((day - X.parse_day(d.get("due") or d["date"])).days for d, _ in rows)
        needs.append({"kind": "overdue", "urgency": 2 if oldest > 30 else 3, "party": pid,
                      "text": f"{parties.get(pid, {}).get('name', pid)} owes Rs {rs(sum(o for _, o in rows))} on {len(rows)} invoice(s), up to {oldest} days late",
                      "next": "books_dues makes the reminder drafts"})
    for d in docs:
        if d["kind"] != "bill" or d["status"] != "open":
            continue
        owed = open_amount(d, payments)
        if owed <= 0:
            continue
        due = X.parse_day(d["due"])
        party = parties.get(d["party"], {})
        msme = party.get("msme") in ("micro", "small")
        left = (due - day).days
        if left <= 7:
            when = f"{-left} days overdue" if left < 0 else "due today" if left == 0 else f"due in {left} days"
            needs.append({"kind": "bill_due", "urgency": 1 if msme and left <= 0 else 2 if msme or left < 0 else 3, "party": d["party"],
                          "text": f"{party.get('name', '')} bill {d.get('ref') or d['number']}: Rs {rs(owed)} {when}"
                                  + (" (a micro/small supplier: the MSMED Act's limit; late payment carries interest at three times the bank rate)" if msme else ""),
                          "next": "the owner pays; then books_payment records it"})
    received = received_qty(docs)
    for d in docs:
        if d["kind"] == "purchase_order" and d["status"] == "confirmed" and d.get("expected"):
            late = (day - X.parse_day(d["expected"])).days
            pending = [line for line in d["lines"] if D(line["qty"]) > D(received.get(d["id"], {}).get(line["sku"], 0))]
            if late > 0 and pending:
                needs.append({"kind": "po_late", "urgency": 3, "party": d["party"],
                              "text": f"{d['number']} from {parties.get(d['party'], {}).get('name', '')}: {len(pending)} item(s) not received, {late} days past the expected date",
                              "next": "ask the supplier; books_receive when it comes"})
        if d["kind"] == "receipt" and d["status"] == "done" and (day - X.parse_day(d["date"])).days > 15 and not d.get("billed"):
            needs.append({"kind": "no_bill", "urgency": 4, "party": d["party"],
                          "text": f"{d['number']} (goods received {X.parse_day(d['date']):%d %b}) has no supplier bill yet",
                          "next": "ask the supplier for the bill; books_bill when it comes"})
        if d["kind"] == "bill" and d.get("mismatch") and d["status"] == "open":
            needs.append({"kind": "bill_mismatch", "urgency": 2, "party": d["party"],
                          "text": f"Bill {d.get('ref') or d['number']} does not match the order or the goods: {'; '.join(d['mismatch'][:3])}",
                          "next": "check with the supplier before paying"})
        if d["status"] == "draft" and (day - X.parse_day(d["date"])).days >= 3:
            needs.append({"kind": "draft_waiting", "urgency": 4, "text": f"Draft {LABEL[d['kind']]} {d['id']} for {parties.get(d.get('party'), {}).get('name', '')} "
                          f"(Rs {rs(d['totals']['total'])}) is waiting since {X.parse_day(d['date']):%d %b}", "next": "books_confirm or books_cancel"})
        if d["kind"] in ("invoice", "credit_note") and d["status"] == "issued":
            party = parties.get(d["party"], {})
            if einvoice_needed(profile, d, party) and not d.get("irn"):
                last = einvoice_last_day(profile, d)
                text = f"{d['number']} needs an e-invoice (IRN)"
                if last:
                    text += f"; the IRP refuses it after {last:%d %b %Y}" + (" - TOO LATE, ask your CA" if last < day else "")
                needs.append({"kind": "einvoice", "urgency": 1 if last and (last - day).days <= 5 else 2, "text": text,
                              "next": "books_report einvoice makes the IRP file; books_save einvoice records the IRN"})
            note = eway_note(d)
            if note and not d.get("ewb") and (day - X.parse_day(d["date"])).days <= 3:
                needs.append({"kind": "eway", "urgency": 2, "text": f"{d['number']} {note}", "next": "make it on the e-way bill portal; books_save ewaybill records it"})
    for d in docs:
        if d["kind"] == "sales_order" and d["status"] == "confirmed" and d.get("expected"):
            late = (day - X.parse_day(d["expected"])).days
            delivered = d.get("delivered") or {}
            if late >= 0 and any(D(line["qty"]) > D(delivered.get(line["sku"], 0)) for line in d["lines"]):
                needs.append({"kind": "so_due", "urgency": 2 if late > 0 else 3, "party": d["party"],
                              "text": f"{d['number']} for {parties.get(d['party'], {}).get('name', '')} was promised for {X.parse_day(d['expected']):%d %b} and is not fully delivered",
                              "next": "books_deliver, or tell the customer"})
    for sku, qty in sorted(((s, qty_of(stock, s)) for s in stock), key=lambda x: x[0]):
        if qty < 0:
            needs.append({"kind": "negative", "urgency": 1, "text": f"{items.get(sku, {}).get('name', sku)} shows {qty_text(qty)} in stock", "next": "count it and books_adjust"})
    needs.sort(key=lambda n: n["urgency"])
    receivable = [(d, open_amount(d, payments, notes)) for d in docs if d["kind"] == "invoice" and d["status"] == "issued"]
    payable = [(d, open_amount(d, payments)) for d in docs if d["kind"] == "bill" and d["status"] == "open"]
    receivable = [(d, o) for d, o in receivable if o > 0]
    payable = [(d, o) for d, o in payable if o > 0]
    value = sum((qty_of(stock, sku) * D(item.get("cost") or 0) for sku, item in items.items() if item.get("kind") != "service"), Decimal(0))
    return {"needs_owner": needs, "money": {"customers_owe": rs(sum((o for _, o in receivable), Decimal(0))), "customers_ageing": ageing(receivable, day),
                                            "you_owe_suppliers": rs(sum((o for _, o in payable), Decimal(0))), "stock_value_at_cost": rs(value)},
            "counts": {"items": len(items), "parties": len(parties), "open_invoices": len(receivable), "open_bills": len(payable),
                       "drafts": sum(1 for d in docs if d["status"] == "draft")}}


def incoming_qty(docs: list[dict]) -> dict:
    """{sku: qty} on purchase orders (drafts and confirmed) not yet received."""
    received = received_qty(docs)
    out: dict[str, Decimal] = {}
    for d in docs:
        if d["kind"] == "purchase_order" and d["status"] in ("draft", "confirmed"):
            for line in d["lines"]:
                left = D(line["qty"]) - D(received.get(d["id"], {}).get(line["sku"], 0))
                if left > 0:
                    out[line["sku"]] = out.get(line["sku"], Decimal(0)) + left
    return out


def received_qty(docs: list[dict]) -> dict:
    """{po_id: {sku: qty received}}"""
    out: dict[str, dict] = {}
    for d in docs:
        if d["kind"] == "receipt" and d["status"] == "done" and d.get("against"):
            row = out.setdefault(d["against"], {})
            for line in d["lines"]:
                row[line["sku"]] = row.get(line["sku"], Decimal(0)) + D(line["qty"])
    return out


def billed_qty(docs: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for d in docs:
        if d["kind"] == "bill" and d["status"] != "cancelled" and d.get("against"):
            row = out.setdefault(d["against"], {})
            for line in d["lines"]:
                row[line["sku"]] = row.get(line["sku"], Decimal(0)) + D(line["qty"])
    return out
