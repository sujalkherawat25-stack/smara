"""Reading the tables people actually send: one reader for every report tool.

A tool says what it needs as Fields (a meaning, the kind of value, whether it is required). The reader then
  1. finds the header: the row (or the pair of rows, for a two-row header such as the GST portal's) under which those fields are best
     found, on any sheet;
  2. maps columns to fields by meaning, not exact spelling: case, punctuation, Rs/INR/% marks do not matter, abbreviations are
     expanded (Amt, Dt, Vch, Chq, Inv, Sec, C.GST, O/S...), and a header is scored by how much of it a field's phrase covers;
  3. checks each mapping against the values under it (a date field must hold dates, a GSTIN field GSTINs, an amount field numbers),
     and finds a GSTIN, PAN, section or date column by its values when its name is unusual;
  4. keeps only data rows and counts what it dropped and why: blank rows, the header repeated on a new page, page lines, totals,
     carried / brought forward lines, notes, rows without the key field;
  5. says what it is unsure of: `blocking` (the tool must ask the owner, not report) and `notes` (said alongside the answer).

A tool can be called again with `columns` ({field: header text, or column letter}) once the owner has said which column is which.
Values: amounts in paise, signed (brackets and a trailing minus are negatives, Dr/Cr kept separately); dates day-first unless the
column itself shows month-first; text with spaces collapsed.
"""
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache

HEADER_SCAN = 40            # rows from the top of a sheet where the header may be
SAMPLE = 80                 # rows under a header looked at to judge what a column holds
MIN_SCORE = 0.6

# ---- words ----------------------------------------------------------------------------------------------------------------------
_ABBR = {
    "amt": "amount", "amnt": "amount", "amts": "amount", "amounts": "amount", "dt": "date", "dtd": "date", "dated": "date", "vch": "voucher", "vchr": "voucher",
    "vou": "voucher", "chq": "cheque", "cheq": "cheque", "check": "cheque", "chqno": "cheque number", "inv": "invoice", "invc": "invoice",
    "invno": "invoice number", "billno": "bill number", "vchno": "voucher number", "refno": "reference number", "txn": "transaction",
    "tran": "transaction", "trans": "transaction", "trn": "transaction", "txns": "transaction", "sec": "section", "pymt": "payment", "pmt": "payment",
    "paymt": "payment", "no": "number", "num": "number", "nos": "number", "nbr": "number", "qty": "quantity", "bal": "balance", "desc": "description",
    "descr": "description", "recd": "received", "rcvd": "received", "rcpt": "receipt", "pd": "paid", "ref": "reference", "cr": "credit", "dr": "debit",
    "wdl": "withdrawal", "withdrawl": "withdrawal", "dep": "deposit", "val": "value", "tot": "total", "ttl": "total", "subtotal": "sub total",
    "os": "outstanding", "pend": "pending", "ac": "account", "acct": "account", "partys": "party", "receipts": "receipt", "payments": "payment",
    "deposits": "deposit", "withdrawals": "withdrawal", "debits": "debit", "credits": "credit", "particular": "particulars", "remark": "remarks",
    "baki": "outstanding", "baaki": "outstanding", "bakaya": "outstanding", "rashi": "amount", "raqam": "amount", "naam": "name", "tarikh": "date",
    "grahak": "customer", "pct": "percent", "perc": "percent", "gstno": "gst number", "gstn": "gstin",
    "तारीख": "date", "दिनांक": "date", "नाम": "name", "पार्टी": "party", "बिल": "bill", "नं": "number", "नंबर": "number", "राशि": "amount",
    "रकम": "amount", "रक्कम": "amount", "कुल": "total", "बाकी": "outstanding", "बकाया": "outstanding", "विवरण": "description", "ग्राहक": "customer",
    "मोबाइल": "mobile", "फोन": "phone", "फ़ोन": "phone", "देय": "due", "तिथि": "date", "નામ": "name", "બાકી": "outstanding", "રકમ": "amount", "પાર્ટી": "party",
    "તારીખ": "date",
}
_JOIN = {("c", "gst"): "cgst", ("s", "gst"): "sgst", ("i", "gst"): "igst", ("ut", "gst"): "utgst", ("a", "c"): "account", ("o", "s"): "outstanding",
         ("कर", "योग्य"): "taxable", ("b", "f"): "bf", ("c", "f"): "cf", ("e", "o"): "eo"}
_STOP = {"rs", "inr", "rupees", "the", "of", "s", "ka", "ki", "ke", "का", "की", "के", "in_rs"}


def words(h) -> tuple[str, ...]:
    """A header as normalised words: 'C.GST Amt (Rs.)' -> ('cgst', 'amount'); 'Vch / Chq No.' -> ('voucher', 'cheque', 'number')."""
    return _words(str(h if h is not None else ""))


@lru_cache(maxsize=8192)
def _words(h: str) -> tuple[str, ...]:
    s = h.lower().replace("#", " number ").replace("%", " percent ").replace("&", " and ").replace("₹", " ")
    s = re.sub(r"[^0-9a-zऀ-ॿ઀-૿]+", " ", s)
    toks = s.split()
    joined, i = [], 0
    while i < len(toks):
        if tuple(toks[i:i + 2]) in _JOIN:
            joined.append(_JOIN[tuple(toks[i:i + 2])])
            i += 2
        else:
            joined.append(toks[i])
            i += 1
    out = []
    for t in joined:
        out.extend(_ABBR.get(t, t).split())
    return tuple(t for t in out if t not in _STOP)


# ---- values ---------------------------------------------------------------------------------------------------------------------
_GSTIN = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]")
_PAN = re.compile(r"[A-Z]{5}\d{4}[A-Z]")
_SECTION = re.compile(r"(19\d|20\d|39\d)[A-Z]{0,3}(\(\w+\))?")
_MONTHS = {m: i for i, ms in enumerate((("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
                                         ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"),
                                         ("nov", "november"), ("dec", "december")), 1) for m in ms}
_TIME = re.compile(r"[ T]\d{1,2}:\d{2}(:\d{2})?(\.\d+)?\s*(am|pm)?$", re.I)
_DATE_SHAPE = re.compile(r"^\d{1,4}[-/. ]+(\d{1,2}|[A-Za-z]{3,9})[-/., ]+'?\d{2,4}$|^[A-Za-z]{3,9}\.? \d{1,2},? \d{4}$")


def blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def text(v) -> str:
    """A cell as clean text: spaces collapsed; a whole number stored as 400433.0 reads as 400433."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, datetime):
        v = v.date()
    return re.sub(r"\s+", " ", str(v)).strip()


def key(v) -> str:
    """For comparing names: case, spaces and punctuation ignored."""
    return re.sub(r"[^0-9a-zऀ-ॿ઀-૿]", "", text(v).casefold())


def money(v) -> int | None:
    """An amount in paise, signed: 1,23,456.50 / Rs. 1,234 / ₹1,234 / (1,234.00) / 1,234.00- / 1,234 Dr. '-' and 'nil' are 0. None if not a number."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        try:
            return int((Decimal(str(v)) * 100).to_integral_value(ROUND_HALF_UP))
        except InvalidOperation:
            return None
    s = re.sub(r"(?i)₹|\brs\b\.?|\binr\b|/-|\s", "", str(v))
    if s.lower() in ("-", "--", "—", "nil", "0"):
        return 0
    s = re.sub(r"(?i)\.?(dr|cr)\.?$", "", s)
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    if s.endswith("-"):
        neg, s = True, s[:-1]
    if s.startswith("-"):
        neg, s = not neg, s[1:]
    s = s.replace(",", "")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", s):
        return None
    p = int((Decimal(s) * 100).to_integral_value(ROUND_HALF_UP))
    return -p if neg else p


def drcr(v) -> str:
    """'dr' or 'cr' from a cell such as 'Dr', 'D', 'Debit', '1,234.00 Cr'; '' otherwise."""
    s = text(v).lower().rstrip(".")
    if re.search(r"(^|[\d\s])(dr|d|debit|withdrawal)$", s) or s in ("dr", "d", "debit"):
        return "dr"
    if re.search(r"(^|[\d\s])(cr|c|credit|deposit)$", s) or s in ("cr", "c", "credit"):
        return "cr"
    return ""


def when(v, order: str = "dmy", serials: bool = False) -> date | None:
    """A date from a date cell, or text such as 07-10-2026, 7/10/26, 07.10.2026, 7-Oct-2026, 07 Oct 26, 2026-10-07, Oct 7, 2026.
    Day first unless order='mdy'. With serials=True an Excel day number (e.g. 46302) is read as a date too."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if serials and 30000 <= v <= 60000:
            return date(1899, 12, 30) + timedelta(days=int(v))
        return None
    s = _TIME.sub("", text(v)).strip()
    if not s or not _DATE_SHAPE.match(s):
        return None
    t = [x for x in re.split(r"[\s\-/.,']+", s) if x]
    if len(t) != 3:
        return None
    try:
        if t[0].isdigit() and len(t[0]) == 4:
            y, m, d = t[0], t[1], t[2]
        elif t[0].lower() in _MONTHS:
            m, d, y = t[0], t[1], t[2]
        elif order == "mdy" and t[1].isdigit():
            m, d, y = t[0], t[1], t[2]
        else:
            d, m, y = t[0], t[1], t[2]
        m = _MONTHS.get(m.lower()) if not m.isdigit() else int(m)
        y = int(y)
        y = y + (2000 if y < 70 else 1900) if y < 100 else y
        return date(y, m, int(d)) if m else None
    except (ValueError, TypeError):
        return None


def _date_order(values) -> str:
    """'mdy' when a column's numeric dates show a month-first order (a second part over 12 and never a first part over 12)."""
    first = second = False
    for v in values:
        if isinstance(v, str):
            t = [x for x in re.split(r"[\s\-/.]+", _TIME.sub("", v.strip())) if x]
            if len(t) == 3 and all(x.isdigit() for x in t) and len(t[0]) <= 2:
                first |= int(t[0]) > 12
                second |= int(t[1]) > 12
    return "mdy" if second and not first else "dmy"


# ---- what a column holds --------------------------------------------------------------------------------------------------------
@dataclass
class Profile:
    n: int = 0
    date: float = 0
    num: float = 0
    frac: float = 0          # numbers with paise (not whole numbers)
    gstin: float = 0
    pan: float = 0
    section: float = 0
    rate: float = 0
    flag: float = 0          # short words: yes/no, B2B, Dr/Cr


def profile(values: list) -> Profile:
    vals = [v for v in values if not blank(v)]
    p = Profile(n=len(vals))
    if not vals:
        return p
    c = Counter()
    for v in vals:
        s = text(v).upper().replace(" ", "")
        if when(v) is not None:
            c["date"] += 1
            continue
        m = money(v)
        if m is not None:
            c["num"] += 1
            if m % 100:
                c["frac"] += 1
            if 0 <= m <= 10000:
                c["rate"] += 1
        if _GSTIN.fullmatch(s):
            c["gstin"] += 1
        if _PAN.fullmatch(s):
            c["pan"] += 1
        if _SECTION.fullmatch(s):
            c["section"] += 1
        if m is None and len(s) <= 12 and not re.search(r"\d{3}", s):
            c["flag"] += 1
    for k in ("date", "num", "frac", "gstin", "pan", "section", "rate", "flag"):
        setattr(p, k, c[k] / len(vals))
    return p


def _fit(kind: str, p: Profile) -> float | None:
    """How the values under a column bear on a field of this kind: a bonus, 0 (no evidence) or None (cannot be this field)."""
    if p.n < 3:
        return 0
    if kind == "date":
        return 0.25 if p.date >= 0.6 else None if p.date < 0.2 else 0
    if kind == "money":
        return None if p.num < 0.3 or p.date >= 0.5 else 0.1 if p.num >= 0.7 else 0
    if kind == "gstin":
        return 0.3 if p.gstin >= 0.5 else None if p.gstin < 0.1 else 0
    if kind == "pan":
        return 0.3 if p.pan >= 0.5 else None if p.pan < 0.1 else 0
    if kind == "section":
        return 0.3 if p.section >= 0.6 else None if p.section < 0.1 else 0
    if kind == "rate":
        return None if p.num < 0.5 or p.rate < 0.8 else 0.1
    if kind == "id":
        return None if p.date >= 0.8 or (p.num >= 0.9 and p.frac >= 0.3) else 0
    if kind in ("text", "flag"):
        return None if p.date >= 0.8 or p.gstin >= 0.8 or p.pan >= 0.8 or (p.num >= 0.9 and kind == "text") else 0
    return 0


# ---- what a tool needs ----------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Field:
    name: str
    kind: str                       # text | id | date | money | gstin | pan | section | rate | flag
    phrases: tuple                  # 'invoice number', or 'value date|0.9' for a weaker phrase
    required: bool = False
    label: str = ""                 # what to call it when asking the owner
    avoid: tuple = ()               # words that rule a header out ('due' for an invoice date)

    @property
    def what(self) -> str:
        return self.label or self.name


@dataclass(frozen=True)
class Schema:
    fields: tuple
    key: tuple = ()                 # a row counts only when these fields have a value
    need_any: tuple = ()            # groups of fields of which at least one must be found, e.g. (("in", "out", "amount"),)
    prefer_sheet: str = ""          # a regex for the sheet to prefer when several have the table
    what: str = "table"             # what the file is, for messages ('purchase register')

    def get(self, name):
        return next(f for f in self.fields if f.name == name)

    def find(self, name) -> "Field | None":
        """The field a caller means, however it is named: 'invoice', 'invoice_number', 'Bill No' and 'invoice number' all find the
        invoice field. None when nothing fits well enough."""
        s = str(name or "").strip()
        exact = next((f for f in self.fields if f.name == s or f.name == s.lower()), None)
        if exact:
            return exact
        text_ = s.replace("_", " ")
        scored = [(max(name_score(f, text_), 1.0 if words(text_) == words(f.name.replace("_", " ")) else 0.0), f) for f in self.fields]
        score, f = max(scored, key=lambda x: x[0], default=(0.0, None))
        return f if score >= MIN_SCORE else None


def _phrase_score(hw: tuple, phrase: str) -> float:
    ph, _, weight = phrase.partition("|")
    pw = set(words(ph))
    hs = set(hw)
    if not pw or not pw <= hs:
        return 0
    return (0.6 + 0.4 * len(pw) / len(hs)) * (float(weight) if weight else 1)


class Cell(str):
    """One column of a two-row header, shown as 'group sub' ('Bill No.') and matched as either 'sub' or 'group sub', whichever fits a
    field better: 'Invoice details' over 'Invoice Date' is the invoice date, 'Bill' over 'No.' is the bill number."""
    alts: tuple = ()


def _cell(group, sub) -> "Cell":
    c = Cell(f"{text(group)} {text(sub)}")
    c.alts = (text(sub), str(c))
    return c


def name_score(f: Field, header) -> float:
    best = 0.0
    for h in getattr(header, "alts", None) or (header,):
        hw = words(h)
        if hw and not set(hw) & set(f.avoid):
            best = max([best] + [_phrase_score(hw, p) for p in f.phrases])
    return best


def _letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _col_of(spec, header: list) -> int | None:
    """A column the owner named: a letter ('D'), a number (4) or the header text."""
    s = text(spec)
    if re.fullmatch(r"[A-Za-z]{1,2}", s) and not any(words(h) == words(s) for h in header):
        n = 0
        for ch in s.upper():
            n = n * 26 + ord(ch) - 64
        return n - 1
    if s.isdigit():
        return int(s) - 1
    w = words(s)
    for i, h in enumerate(header):
        if w and any(words(a) == w for a in (getattr(h, "alts", None) or (h,))):
            return i
    for i, h in enumerate(header):
        if w and set(w) <= set(words(h)):
            return i
    return None


@dataclass
class Mapping:
    cols: dict                      # field -> column index
    scores: dict                    # field -> score
    by_values: set                  # fields found by their values, not their names
    close: dict                     # field -> another column that scored almost as well
    score: float
    complete: bool
    missing: list
    ignored: list = field(default_factory=list)      # the caller's column choices that could not be used, as sentences


def assign(schema: Schema, header: list, sample_rows: list, columns: dict | None = None) -> Mapping:
    """Columns for fields: owner's choices first, then the best name-and-value matches, then pattern fields found by value alone."""
    width = max([len(header)] + [len(r) for r in sample_rows[:SAMPLE]])
    header = list(header) + [None] * (width - len(header))
    profiles = [profile([r[j] if j < len(r) else None for r in sample_rows[:SAMPLE]]) for j in range(width)]
    cols, scores, by_values, close, ignored = {}, {}, set(), {}, []
    for fname, spec in (columns or {}).items():
        f = schema.find(fname)
        j = _col_of(spec, header)
        if f is None:
            ignored.append(f"'{fname}' is not something I read from this file (I read: {', '.join(x.name for x in schema.fields)})")
        elif j is None or not 0 <= j < width:
            ignored.append(f"there is no column '{spec}' for {f.what}")
        elif j in cols.values():
            ignored.append(f"column '{spec}' was given for two things")
        else:
            cols[f.name], scores[f.name] = j, 1.0
    cand = []
    for f in schema.fields:
        if f.name in cols:
            continue
        for j, h in enumerate(header):
            if j in cols.values():
                continue
            s = name_score(f, h)
            if s <= 0:
                continue
            bonus = _fit(f.kind, profiles[j])
            if bonus is None:
                continue
            cand.append((s + bonus, f.name, j))
    cand.sort(key=lambda c: (-c[0], c[2]))
    best_alt: dict = {}
    for s, fname, j in cand:
        if fname in cols:
            if fname not in best_alt and j not in cols.values() and s >= max(MIN_SCORE, scores[fname] - 0.05):
                best_alt[fname] = j
            continue
        if j in cols.values() or s < MIN_SCORE:
            continue
        cols[fname], scores[fname] = j, s
    close = {k: v for k, v in best_alt.items() if v not in cols.values()}
    for f in schema.fields:                                  # an unusual name: find a GSTIN / PAN / section / date column by its values
        if f.name in cols or f.kind not in ("gstin", "pan", "section", "date"):
            continue
        attr = f.kind
        best = max((j for j in range(width) if j not in cols.values() and profiles[j].n >= 3), default=None,
                   key=lambda j: getattr(profiles[j], attr))
        if best is not None and getattr(profiles[best], attr) >= 0.8 and (f.required or f.kind != "date"):
            cols[f.name], scores[f.name] = best, 0.62
            by_values.add(f.name)
    missing = [f.name for f in schema.fields if f.required and f.name not in cols]
    missing += ["/".join(g) for g in schema.need_any if not any(x in cols for x in g)]
    total = sum(scores[f.name] * (2 if f.required else 1) for f in schema.fields if f.name in scores)
    return Mapping(cols, scores, by_values, close, total, not missing, missing, ignored)


# ---- reading --------------------------------------------------------------------------------------------------------------------
_TOTAL = re.compile(r"^(grand\s*|sub[\s-]*|net\s*|page\s*)?totals?\b|\btotal\s*(c\s*/?\s*f|b\s*/?\s*f|carried|brought)|^(balance\s*)?(c|b)\s*/\s*f\b"
                    r"|\b(carried|brought)\s+(forward|fwd|over)\b|^page\s*\d+|\bcontinued\b|^\*+|computer\s+generated|^e\.?\s*&?\s*o\.?\s*e", re.I)
_OPENING = re.compile(r"^\s*(opening\s+bal(ance)?|balance\s+b\s*/?\s*f|b\s*/\s*f|brought\s+forward)\b", re.I)
_CLOSING = re.compile(r"^\s*(closing\s+bal(ance)?|balance\s+c\s*/?\s*f|c\s*/\s*f|carried\s+forward)\b", re.I)


@dataclass
class Table:
    filename: str
    schema: Schema
    sheet: str = ""
    header_row: int = 0              # 1-based row number of the (last) header row
    header: list = field(default_factory=list)
    mapping: Mapping | None = None
    rows: list = field(default_factory=list)          # dicts: field -> value, plus _row (1-based row in the sheet)
    above: list = field(default_factory=list)         # the rows above the header (titles, opening balance lines)
    special: list = field(default_factory=list)       # (kind 'opening'|'closing', row dict) lines with a balance
    skipped: Counter = field(default_factory=Counter)
    examples: dict = field(default_factory=dict)      # reason -> a few row numbers
    bad: dict = field(default_factory=dict)           # field -> [(row, raw value)] values that could not be read
    other_sheets: list = field(default_factory=list)
    blocking: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    error: str = ""
    sample: list = field(default_factory=list)        # the first few rows under the header, to show the owner what each column holds

    @property
    def cols(self) -> dict:
        return self.mapping.cols if self.mapping else {}

    def has(self, *names) -> bool:
        return all(n in self.cols for n in names)

    def column(self, name) -> str:
        j = self.cols.get(name)
        if j is None:
            return ""
        h = text(self.header[j]) if j < len(self.header) else ""
        return f"{h} (column {_letter(j)})" if h else f"column {_letter(j)}"

    def understood(self) -> dict:
        return {f.name: self.column(f.name) for f in self.schema.fields if f.name in self.cols}

    def columns_in_file(self) -> list[str]:
        """Every column with its name and two values from it, so the owner can point at one; a column with no name is listed too."""
        width = max([len(self.header)] + [len(r) for r in self.sample])
        out = []
        for j in range(width):
            h = text(self.header[j]) if j < len(self.header) else ""
            seen = [text(r[j])[:16] for r in self.sample if j < len(r) and not blank(r[j])][:2]
            if h or seen:
                out.append(f"{_letter(j)}: {h or '(no name)'}" + (f" (e.g. {', '.join(seen)})" if seen else ""))
        return out

    def brief(self) -> str:
        left = sum(self.skipped.values())
        return f"{self.filename}: {len(self.rows)} rows" + (f" from sheet '{self.sheet}'" if self.sheet else "") + f", header row {self.header_row}" + (
            f", {left} non-data rows left out" if left else "")

    def describe(self) -> str:
        """One line: where the table is, how many rows were read and left out, and which column was used for what."""
        where = f"sheet '{self.sheet}', " if self.sheet else ""
        got = ", ".join(f"{k}={text(self.header[j])[:24] or '?'} ({_letter(j)})" for k, j in self.cols.items() if j < len(self.header))
        left = ", ".join(f"{n} {r}" for r, n in self.skipped.most_common())
        return f"{self.filename}: {where}header row {self.header_row}, {len(self.rows)} rows" + (f" (left out: {left})" if left else "") + f"; {got}"

    def ask(self, problem: str = "") -> dict:
        """The reply a tool gives instead of a report when it is not sure: what it found, what it needs, how to go on."""
        problems = [problem] if problem else []
        problems += self.blocking
        return {"question": " ".join(problems) or self.error, "file": self.filename, "understood_columns": self.understood(),
                "columns_in_file": self.columns_in_file()[:40], "read": self.describe() if self.mapping else "",
                "next": ("Do NOT compute this yourself and do not guess. Ask the owner in one short message: say what you could not be sure of, "
                         "list the column names in the file if a column is the problem, and ask which column holds what. Then call this tool "
                         "again with columns={field: 'header text' or column letter} for the fields they named.")}


def _row_dict(schema: Schema, cols: dict, r: list, orders: dict) -> tuple[dict, dict]:
    out, bad = {}, {}
    for f in schema.fields:
        j = cols.get(f.name)
        raw = r[j] if j is not None and j < len(r) else None
        if f.kind == "money":
            v = money(raw)
            if v is None and not blank(raw):
                bad[f.name] = raw
            out[f.name] = v
            if f.name + "_drcr" not in out:
                out[f.name + "_drcr"] = drcr(raw) if isinstance(raw, str) else ""
        elif f.kind == "date":
            v = when(raw, orders.get(f.name, "dmy"), serials=True)
            if v is None and not blank(raw):
                bad[f.name] = raw
            out[f.name] = v
        elif f.kind in ("gstin", "pan"):
            out[f.name] = re.sub(r"\s", "", text(raw)).upper()
        elif f.kind == "section":
            out[f.name] = re.sub(r"\s", "", text(raw)).upper()
        elif f.kind == "rate":
            m = re.fullmatch(r"\s*(-?\d+(\.\d+)?)\s*%?\s*", text(raw))
            out[f.name] = float(m.group(1)) if m else None
            if m is None and not blank(raw):
                bad[f.name] = raw
        else:
            out[f.name] = text(raw)
    return out, bad


def _is_header_again(r: list, header: list, cols: dict) -> bool:
    hits = sum(1 for j in cols.values() if j < len(r) and j < len(header) and not blank(r[j]) and words(r[j]) == words(header[j]) and words(header[j]))
    return hits >= max(2, (len(cols) + 1) // 2)


def _candidates(rows: list) -> list[tuple[int, list, int]]:
    """(row index, header cells, rows it spans) for the top of a sheet: single rows, and pairs of rows read as one two-row header."""
    out = []
    for i, r in enumerate(rows[:HEADER_SCAN]):
        texts = [c for c in r if isinstance(c, str) and c.strip() and money(c) is None and when(c) is None]
        if len(texts) < 2:
            continue
        out.append((i, list(r), 1))
        if i + 1 < len(rows):
            r2 = rows[i + 1]
            t2 = [c for c in r2 if isinstance(c, str) and c.strip() and money(c) is None and when(c) is None]
            data2 = [c for c in r2 if not blank(c) and (money(c) is not None or when(c) is not None)]
            if t2 and len(data2) <= 1:
                width = max(len(r), len(r2))
                pad = lambda x: list(x) + [None] * (width - len(x))
                a, b = pad(r), pad(r2)
                cells, group = [], None
                for j in range(width):
                    if not blank(a[j]):
                        group = a[j] if not blank(b[j]) or (j + 1 < width and blank(a[j + 1]) and not blank(b[j + 1])) else None
                    if blank(b[j]):
                        cells.append(a[j])
                    elif group is not None:
                        cells.append(_cell(group, b[j]))
                    else:
                        cells.append(b[j])
                out.append((i, cells, 2))
    return out


def read(filename: str, data: bytes, schema: Schema, columns: dict | None = None) -> Table:
    """The best table in the file for this schema, its rows and what the reader is unsure of (see the module doc)."""
    from src.ingest.sheet_mapper import read_named_tables
    t = Table(filename=filename, schema=schema)
    try:
        sheets = read_named_tables(filename, data)
    except Exception as e:
        t.error = f"could not open {filename}: {str(e)[:160]}"
        t.blocking.append(t.error)
        return t
    best = None
    for sname, rows in sheets:
        for i, header, span in _candidates(rows):
            m = assign(schema, header, [r for r in rows[i + span:i + span + SAMPLE * 2] if any(not blank(c) for c in r)], columns)
            if not m.cols:
                continue
            prefer = bool(schema.prefer_sheet and re.search(schema.prefer_sheet, sname.strip(), re.I))
            rank = (m.complete, prefer, round(m.score, 3), -span)
            if best is None or rank > best[0]:
                best = (rank, sname, i, header, span, m, rows)
    if best is None:
        seen = next(((rows, k) for _, rows in sheets for k, r in enumerate(rows[:15]) if sum(1 for c in r if not blank(c)) >= 2), None)
        if seen:
            t.header = list(seen[0][seen[1]])
            t.sample = [r for r in seen[0][seen[1] + 1:seen[1] + 12] if any(not blank(c) for c in r)][:3]
        t.error = (f"{filename}: I could not find the {schema.what} columns I need ("
                   + ", ".join(f.what for f in schema.fields if f.required) + ").")
        t.blocking.append(t.error)
        return t
    _, sname, i, header, span, m, rows = best
    t.sheet, t.header_row, t.header, t.mapping = sname, i + span, header, m
    t.above = [r for r in rows[:i] if any(not blank(c) for c in r)]
    if m.ignored:          # the owner said which column is which and it could not be used: say so, never carry on without it
        t.blocking.append(f"In {filename} I could not use the columns given: " + "; ".join(m.ignored) + ".")
    if not m.complete:
        need = []
        for name in m.missing:
            parts = [schema.get(x).what for x in name.split("/")]
            need.append(" or ".join(parts))
        t.blocking.append(f"In {filename} I could not tell which column is " + "; which is ".join(need) + ".")
    data_rows = rows[i + span:]
    t.sample = [r for r in data_rows[:12] if any(not blank(c) for c in r)][:3]
    orders ={f.name: _date_order([r[m.cols[f.name]] for r in data_rows[:500] if m.cols[f.name] < len(r)])
              for f in schema.fields if f.kind == "date" and f.name in m.cols}
    keyf = [k for k in schema.key if k in m.cols]
    for n, r in enumerate(data_rows, start=i + span + 1):
        if not any(not blank(c) for c in r):
            continue
        if _is_header_again(r, header, m.cols):
            t.skipped["repeated header"] += 1
            t.examples.setdefault("repeated header", []).append(n)
            continue
        d, bad = _row_dict(schema, m.cols, r, orders)
        d["_row"] = n
        line = " ".join(text(c) for c in r if not blank(c))
        labels = [text(c) for c in r if isinstance(c, str) and c.strip() and money(c) is None and when(c) is None]
        has_key = all(not blank(d.get(k)) and k not in bad for k in keyf)
        if any(_OPENING.search(x) for x in labels):
            t.special.append(("opening", d))
            t.skipped["opening or brought-forward line"] += 1
            continue
        if any(_CLOSING.search(x) for x in labels) and not has_key:
            t.special.append(("closing", d))
            t.skipped["closing or carried-forward line"] += 1
            continue
        filled = sum(1 for j in m.cols.values() if j < len(r) and not blank(r[j]))
        thin = len(m.cols) >= 4 and filled <= 1                          # one cell on a row of a wide table: a heading or a note, not data
        if (any(_TOTAL.search(x) for x in labels) and (not has_key or filled < 3 or re.search(r"(?i)\btotal\b", text(d.get(keyf[0])) if keyf else ""))) or thin:
            reason = "page line" if re.search(r"(?i)^page\s*\d|continued", line) else "note line" if re.search(r"(?i)computer\s+generated|e\.?\s*&?\s*o\.?\s*e", line) else "total or carried-forward line"
            t.skipped[reason] += 1
            t.examples.setdefault(reason, []).append(n)
            continue
        if not has_key:
            lack = next((schema.get(k).what for k in keyf if blank(d.get(k)) or k in bad), "the key field")
            reason = f"no {lack}"
            t.skipped[reason] += 1
            t.examples.setdefault(reason, []).append(n)
            for k, raw in bad.items():
                t.bad.setdefault(k, []).append((n, raw))
            continue
        for k, raw in bad.items():
            t.bad.setdefault(k, []).append((n, raw))
        t.rows.append(d)
    for oname, orows in sheets:
        if oname != sname and sum(1 for r in orows if sum(1 for c in r if not blank(c)) >= 2) >= 5:
            t.other_sheets.append(oname)
    _judge(t)
    return t


def _judge(t: Table):
    """What the reader is unsure of, as sentences: blocking ones stop the report, notes go with it."""
    s, m = t.schema, t.mapping
    n = len(t.rows)
    if not n and not t.blocking:
        t.blocking.append(f"In {t.filename} I found the columns but no rows of data under them.")
    for fname, bad in t.bad.items():
        f = s.get(fname)
        share = len(bad) / max(n, 1)
        ex = "; ".join(f"row {r}: '{text(v)[:20]}'" for r, v in bad[:3])
        msg = f"{len(bad)} values in {t.column(fname)} could not be read as {'an amount' if f.kind == 'money' else 'a date' if f.kind == 'date' else f.what} ({ex})."
        if (f.kind in ("money", "date") or fname in s.key) and (len(bad) >= 3 or share >= 0.02):
            t.blocking.append(msg)
        elif bad:
            t.notes.append(msg)
    for fname in sorted(m.by_values):
        t.notes.append(f"I took {t.column(fname)} as {s.get(fname).what} from its values; its name did not say so.")
    for fname, j in m.close.items():
        f = s.get(fname)
        if f.required or f.kind == "money":
            alt = text(t.header[j]) if j < len(t.header) else _letter(j)
            t.notes.append(f"Two columns could be {f.what}: I used {t.column(fname)}, not '{alt}' (column {_letter(j)}).")
    no_key = sum(v for r, v in t.skipped.items() if r.startswith("no "))
    if no_key and no_key >= 5 and no_key / max(n + no_key, 1) >= 0.1:
        r = next(r for r in t.skipped if r.startswith("no "))
        t.notes.append(f"{no_key} rows with data were left out because they had {r} (e.g. rows {', '.join(str(x) for x in t.examples[r][:4])}).")
    if t.other_sheets:
        t.notes.append(f"Only sheet '{t.sheet}' was read; sheet(s) {', '.join(repr(x) for x in t.other_sheets[:4])} also have data.")


def share(rows: list, test) -> float:
    """The share of rows for which test(row) holds (0 when there are none)."""
    rows = list(rows)
    return sum(1 for r in rows if test(r)) / len(rows) if rows else 0.0
