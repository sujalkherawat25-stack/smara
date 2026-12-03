"""Universal .xlsx/.csv receivable mapper for Tally / Vyapar / hand-made sheets.

Pure parsing: bytes -> normalized rows. No DB, no network.
"""
import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from src.agent import tables

DEFAULT_CREDIT_DAYS = 30
MAX_INVOICES = 50_000   # one import is one transaction; past this the file is refused and the owner asked to split it

# canonical field -> header synonyms (lowercased, punctuation stripped)
SYNONYMS: dict[str, tuple[str, ...]] = {
    "party": ("party", "party name", "customer", "customer name", "particulars", "ledger",
              "ledger name", "debtor", "account name", "name", "party s name", "partys name", "particular",
              "customer s name", "पार्टी", "पार्टी का नाम", "ग्राहक", "नाम",
              "party ka naam", "customer ka naam", "naam", "grahak", "dukan", "dukaan", "shop name", "name of party",
              "name of customer", "a c name", "buyer", "sundry debtors", "debtors", "નામ", "પાર્ટી"),
    "phone": ("mobile", "mobile no", "mobile number", "phone", "phone no", "contact",
              "contact no", "whatsapp", "whatsapp no", "mobile phone", "ledger mobile", "phone number", "mob", "mob no",
              "मोबाइल", "फोन", "फ़ोन"),
    "invoice": ("invoice", "invoice no", "invoice number", "bill no", "bill number",
                "voucher no", "vch no", "ref no", "reference", "ref", "ref no", "bill ref", "बिल नं", "बिल नंबर", "inv no", "inv", "invoice ref", "bill", "bil no", "bill no s"),
    "amount": ("pending", "pending amount", "outstanding", "outstanding amount", "balance",
               "due amount", "closing balance", "amount due", "amount", "debit", "pending amt", "balance amount",
               "राशि", "बकाया", "baki", "baaki", "baki rashi", "baaki rashi", "bakaya", "bakaya rashi", "rashi", "raqam",
               "baki raqam", "o s", "os", "o s amount", "o s amt", "os amt", "net outstanding", "net balance", "balance due",
               "amount pending", "receivable", "closing", "pending rs", "bal", "बाकी", "बाकी राशि", "बाकी रक्कम", "બાકી", "બાકી રકમ",
               # a bill's total is the dues only when nothing says what is still pending
               "invoice value|0.8", "invoice amount|0.8", "bill value|0.8", "bill amount|0.8", "total|0.8", "total amount|0.8",
               "total amt|0.8", "net amount|0.8", "value|0.7"),
    "due": ("due date", "due on", "due", "payment due", "देय तिथि", "due dt"),
    "bill_date": ("date", "invoice date", "bill date", "voucher date"),
    "gstin": ("gstin", "gst no", "gst number", "gstin uin"),
}


@dataclass(frozen=True)
class SheetRow:
    party: str
    phone: str
    invoice_ref: str
    amount_paise: int
    due_date: date
    gstin: str | None = None


def _norm(h) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\wऀ-ॿ ]|_", " ", str(h or "").lower())).strip()


def decode_text(data: bytes) -> str:
    """Tally and Excel save CSVs as UTF-8 (with or without BOM), UTF-16 or Windows-1252; try them in that order."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def read_named_tables(filename: str, data: bytes) -> list[tuple[str, list[list]]]:
    """Every sheet of a workbook, or the single table of a text file, as (sheet name, rows)."""
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    if name.endswith(".xls"):
        try:
            import xlrd
        except ImportError:
            raise ValueError("old .xls files are not supported here; save the sheet as .xlsx or .csv and send it again") from None
        book = xlrd.open_workbook(file_contents=data)
        return [(sh.name, [[c.value if c.ctype != xlrd.XL_CELL_DATE else xlrd.xldate.xldate_as_datetime(c.value, book.datemode)
                            for c in sh.row(i)] for i in range(sh.nrows)]) for sh in book.sheets()]
    text = decode_text(data)
    sample = "\n".join(text.splitlines()[:20])
    delimiter = max(",;\t|", key=sample.count) if sample.strip() else ","
    return [("", [r for r in csv.reader(io.StringIO(text), delimiter=delimiter)])]


def read_tables(filename: str, data: bytes) -> list[list[list]]:
    return [rows for _, rows in read_named_tables(filename, data)]


def read_table(filename: str, data: bytes) -> list[list]:
    return read_tables(filename, data)[0]


def _schema() -> "tables.Schema":
    F = tables.Field
    kinds = {"party": "text", "phone": "id", "invoice": "id", "amount": "money", "due": "date", "bill_date": "date", "gstin": "gstin"}
    # what the customer owes is the bill total, never the value before tax or the tax alone; a vendor, supplier or creditor
    # is someone the shop pays, so a sheet of them is never a list of customer dues
    avoid = {"amount": ("overdue", "days", "percent", "taxable", "cgst", "sgst", "igst", "tds"),
             "party": ("vendor", "supplier", "creditor", "payee", "seller"), "bill_date": ("due",), "invoice": ("date", "value", "amount", "amt", "total")}
    return tables.Schema(what="list of dues", fields=tuple(F(k, kinds[k], v, required=k in ("party", "amount"), avoid=avoid.get(k, ()))
                                                           for k, v in SYNONYMS.items()))


RECEIVABLES = _schema()


def map_headers(header: list) -> dict[str, int]:
    """Columns for the receivables fields by meaning (case, punctuation, abbreviations and word order do not matter)."""
    return tables.assign(RECEIVABLES, header, []).cols


def parse_amount_paise(v) -> int | None:
    if v is None or v == "":
        return None
    s = re.sub(r"(?i)[₹,\s]|rs\.?|inr|\b(dr|cr)\b|/-|-$", "", str(v))
    try:
        paise = int((Decimal(s) * 100).to_integral_value())
    except InvalidOperation:
        return None
    return paise if paise > 0 else None


def parse_date(v) -> date | None:
    """Day-first dates as Indian sheets write them: 07-10-2026, 7/10/26, 07.10.2026, 7-Oct-2026, 07 Oct 26, 2026-10-07 and date cells."""
    return tables.when(v)


def parse_phone(v) -> str:
    digits = re.sub(r"\D", "", str(v or "").removesuffix(".0"))
    if len(digits) == 10:
        digits = "91" + digits
    return digits if 11 <= len(digits) <= 15 else ""


def _find_header(table: list[list]):
    """(last header row index, columns, header) of the best receivables header in the top rows (a two-row header counts), or None."""
    best = None
    for i, header, span in tables._candidates(table):
        m = tables.assign(RECEIVABLES, header, [r for r in table[i + span:i + span + 160] if any(c not in (None, "") for c in r)])
        if "party" in m.cols and "amount" in m.cols and (best is None or m.score > best[0]):
            best = (m.score, i + span - 1, m.cols, header)
    return best[1:] if best else None


TOTAL_WORDS = ("total", "grand total", "totals", "sub total", "subtotal", "sub-total")

# Money going both ways, in two columns: a bank book, cash book, party ledger or day book. Each line is a receipt or a payment
# that already happened, not a bill still owed, so it is never read as a list of dues (a dues list has one amount per bill).
_TWO_WAY = ((r"receipts?|received", r"payments?|paid"), (r"deposits?", r"withdrawals?"), (r"debit|dr", r"credit|cr"),
            (r"jama", r"naam|nave|udhar"), (r"money in|inflow", r"money out|outflow"))


def book_of_entries(header: list) -> tuple[str, str] | None:
    """The two column names when the header has money in and money out in separate columns, else None."""
    names = [str(h or "").strip() for h in header]
    for a, b in _TWO_WAY:
        one = [n for n in names if re.search(rf"(?i)\b({a})\b", _norm(n))]
        other = [n for n in names if re.search(rf"(?i)\b({b})\b", _norm(n)) and n not in one]
        if one and other:
            return one[0], other[0]
    return None


def _map_table(table: list[list], i: int, cols: dict[str, int], known: dict[str, str], label: str, header: list | None = None) -> tuple[list[SheetRow], list[str]]:
    """The rows under the header at table[i]. `label` ("" for a single-table file) says which sheet a skipped row is on."""
    rows: list[SheetRow] = []
    skipped: list[str] = []
    where = f"sheet {label!r} " if label else ""
    for n, r in enumerate(table[i + 1:], start=i + 2):
        get = lambda f: r[cols[f]] if f in cols and cols[f] < len(r) else None
        party = tables.text(get("party"))
        if party.lower() in TOTAL_WORDS or (header and tables._is_header_again(r, header, cols)):   # the sheet's own total line, a repeated header
            continue
        line = " ".join(tables.text(c) for c in r if c not in (None, ""))
        if not get("invoice") and tables._TOTAL.search(party) or re.search(r"(?i)^\W*page\s*\d|continued|computer\s+generated", line):
            continue
        raw_amount = get("amount")
        if party and re.search(r"(?i)[0-9)\s]cr\.?\s*$", str(raw_amount or "")):       # '9,999 Cr' on a debtors list: the customer is in credit
            skipped.append(f"{where}row {n} ({party}): credit balance (Cr), not owed to the shop")
            continue
        amount = parse_amount_paise(raw_amount)
        if not party or amount is None:
            is_total = any(str(c or "").strip().lower() in TOTAL_WORDS for c in r)
            if any(c not in (None, "") for c in r) and not is_total:
                skipped.append(f"{where}row {n}: no party/amount")
            continue
        phone = parse_phone(get("phone")) or parse_phone(known.get(party.lower()))
        due = parse_date(get("due"))
        if due is None and (billed := parse_date(get("bill_date"))):
            due = billed + timedelta(days=DEFAULT_CREDIT_DAYS)
        if due is None:                       # a customer without a number is still kept; it is just never messaged
            skipped.append(f"{where}row {n} ({party}): missing due date")
            continue
        ref = str(get("invoice") or "").strip() or f"{party[:12]}-{due.isoformat()}-{amount}"
        gstin = str(get("gstin") or "").strip().upper() or None
        rows.append(SheetRow(party, phone, ref, amount, due, gstin))
    return rows, skipped


def _one_ledger_row_per_invoice(rows: list[SheetRow]) -> tuple[list[SheetRow], list[str]]:
    """An invoice number is the ledger's key, so two different invoices sharing a number would overwrite each other.
    The same invoice listed twice (same number, customer, amount and due date) counts once; a different invoice that
    reuses a number (two branches that each start at 1001) is kept, with -2, -3 added to its number."""
    seen: dict[str, list[SheetRow]] = {}
    taken = {r.invoice_ref for r in rows}
    out: list[SheetRow] = []
    repeated = renumbered = 0
    example = ""
    for r in rows:
        same = seen.setdefault(r.invoice_ref, [])
        if not same:
            same.append(r)
            out.append(r)
            continue
        if any((tables.key(x.party), x.amount_paise, x.due_date) == (tables.key(r.party), r.amount_paise, r.due_date) for x in same):
            repeated += 1
            continue
        k = len(same) + 1
        while f"{r.invoice_ref}-{k}" in taken:
            k += 1
        new_ref = f"{r.invoice_ref}-{k}"
        taken.add(new_ref)
        same.append(r)
        out.append(SheetRow(r.party, r.phone, new_ref, r.amount_paise, r.due_date, r.gstin))
        renumbered += 1
        example = example or r.invoice_ref
    notes = []
    if repeated:
        notes.append(f"{repeated} repeated rows (same invoice number, customer, amount and due date) were counted once")
    if renumbered:
        notes.append(f"{renumbered} invoices reused a number already in the file (for example {example}); all were kept, "
                     "with -2, -3 added to the number, so please check them")
    return out, notes


def map_sheet_detail(filename: str, data: bytes, known_phones: dict[str, str] | None = None):
    """Returns (rows, skipped_reasons, sheets). Every sheet with a header row (a party/customer column and an amount/pending
    column, in the top 15 rows) is read; sheets[i] = {"sheet": name, "rows": how many invoices came from it}.
    known_phones (customer name lower-cased -> number) fills a missing mobile column from customers already on file."""
    try:
        named = read_named_tables(filename, data)
    except ValueError as e:
        return [], [str(e)], []
    except Exception:
        return [], ["the file could not be opened; it may be damaged or password protected"], []
    found = [(name, t, *h) for name, t in named if (h := _find_header(t))]
    books = [(name, pair) for name, _, _, _, header in found if (pair := book_of_entries(header))]
    found = [f for f in found if f[0] not in {name for name, _ in books}]
    if books and not found:
        return [], [f"{'Sheet ' + repr(name) if len(named) > 1 else 'This file'} is a book of entries, not a list of dues: money in "
                    f"({a!r}) and money out ({b!r}) are in separate columns, so each line is a receipt or payment that already "
                    "happened, not a bill still owed. Nothing from it was imported." for name, (a, b) in books], []
    if not found:
        tables = [t for _, t in named]
        seen = next((r for t in tables for r in t[:15] if sum(1 for c in r if c not in (None, "")) >= 2), None)
        hint = f" The columns I can see: {', '.join(str(c) for c in seen if c not in (None, ''))[:200]}." if seen else ""
        return [], ["could not find a header row with a party/customer column and an amount/pending column." + hint], []
    known = {k.strip().lower(): v for k, v in (known_phones or {}).items()}
    rows: list[SheetRow] = []
    skipped: list[str] = []
    sheets: list[dict] = []
    for name, table, i, cols, header in found:
        got, why = _map_table(table, i, cols, known, name if len(found) > 1 else "", header)
        rows += got
        skipped += why
        sheets.append({"sheet": name, "rows": len(got)})
    skipped += [f"sheet {name!r} is a book of entries (money in {a!r} and out {b!r}), not a list of dues, so it was not read"
                for name, (a, b) in books]
    read = {name for name, *_ in found} | {name for name, _ in books}
    for name, t in named:                      # a sheet with data that is not a receivables list is said out loud, never dropped quietly
        if name not in read and sum(1 for r in t if any(c not in (None, "") for c in r)) >= 3:
            skipped.append(f"sheet {name!r} has data but no party/customer and amount columns, so it was not read")
    rows, notes = _one_ledger_row_per_invoice(rows)
    if len(rows) > MAX_INVOICES:
        return [], [f"this file has {len(rows):,} invoices and the most I can import at once is {MAX_INVOICES:,}; "
                    "please split it (by year or branch, for example) and send the parts one at a time"], sheets
    return rows, skipped + notes, sheets


def map_sheet(filename: str, data: bytes, known_phones: dict[str, str] | None = None) -> tuple[list[SheetRow], list[str]]:
    """Returns (rows, skipped_reasons) for every sheet of the file; map_sheet_detail also says how many came from each."""
    rows, skipped, _ = map_sheet_detail(filename, data, known_phones)
    return rows, skipped
