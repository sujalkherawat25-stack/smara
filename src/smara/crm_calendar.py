"""Standard Indian compliance due dates for a CA firm's clients, worked out by code from each client's profile.

The dates are the usual statutory ones (GST, TDS, income tax, ROC). The government often extends a date by notification, so
every date carries `basis` and the client book keeps owner-entered changes (`crm_store.CrmStore.set_due_override`), which win
over the rule. Nothing here is advice: it is a calendar the CA checks, built the same way every time.

A client profile (fields of a client record):
  gst:        "monthly" (GSTR-1 by the 11th, GSTR-3B by the 20th), "qrmp" (quarterly returns, monthly PMT-06),
              "composition" (CMP-08 quarterly, GSTR-4 yearly) or "" (not registered)
  state:      two-letter state code, used for the QRMP GSTR-3B date (22nd or 24th)
  tds:        true when the client deducts TDS (monthly deposit by the 7th, quarterly returns)
  itr:        "individual" (31 Jul), "audit" (tax audit 30 Sep, return 31 Oct), "tp" (30 Nov), "company" (31 Oct) or ""
  advance_tax: true for the four instalments (15 Jun, 15 Sep, 15 Dec, 15 Mar); "presumptive" pays once by 15 Mar
  entity:     "company" (AOC-4, MGT-7, DIR-3 KYC), "llp" (Form 11, Form 8), anything else has no ROC filings
"""
from __future__ import annotations

import datetime as dt

# States whose QRMP GSTR-3B falls on the 22nd; the rest file by the 24th (CBIC notification 76/2020 and later).
QRMP_22 = {"CG", "MP", "GJ", "MH", "KA", "GA", "KL", "TN", "TS", "TG", "AP", "DD", "DN", "PY", "AN", "LD"}

# The Income-tax Act, 2025 applies from the tax year that starts on 1 April 2026: quarterly TDS statements became Form 138 (salary)
# and Form 140 (other payments to residents), the tax audit report Form 26 (Income-tax Rules, 2026). Earlier years keep the old
# forms, also when they are filed or corrected later. The due dates did not change.
NEW_ACT_FROM = 2026
RENAMED = {"TDS return (24Q/26Q)": "TDS return (Form 138/140)", "Tax audit report (3CA/3CB-3CD)": "Tax audit report (Form 26)"}


def form_for(old_name: str, fy: int) -> str:
    """The form's name for financial (tax) year `fy` (its starting year)."""
    return RENAMED[old_name] if fy >= NEW_ACT_FROM else old_name


# What the firm needs from the client before each filing. Keys are the form families below.
CHECKLISTS = {
    "GSTR-1": ["Sales invoices / sales register", "Credit and debit notes"],
    "GSTR-3B": ["Purchase bills", "Expense bills", "Bank statement"],
    "PMT-06": ["Sales and purchase totals for the month"],
    "CMP-08": ["Sales register for the quarter"],
    "GSTR-4": ["Yearly sales and purchase summary"],
    "GSTR-9": ["Books of accounts for the year", "GST reconciliation"],
    "TDS-PAY": ["Salary and payment details with TDS deducted"],
    "TDS-RET": ["TDS challans for the quarter", "Deductee PANs and amounts"],
    "ITR": ["Bank statements for the year", "Interest certificates", "Investment proofs (80C, 80D)", "Form 16 / salary details",
            "Capital gains statements"],
    "TAX-AUDIT": ["Books of accounts", "Stock statement", "Fixed asset register"],
    "ADV-TAX": ["Income estimate for the year"],
    "AOC-4": ["Audited financial statements", "Board and auditor's reports"],
    "MGT-7": ["Shareholding list", "Director details"],
    "DIR-3-KYC": ["Each director's PAN, Aadhaar, mobile and email (verified by the director)"],
    "LLP-11": ["Partner contributions and details"],
    "LLP-8": ["LLP accounts for the year"],
}


def _date(year: int, month: int, day: int) -> dt.date:
    return dt.date(year, month, day)


def _next_month(year: int, month: int) -> tuple[int, int]:
    return (year + 1, 1) if month == 12 else (year, month + 1)


def _fy_of(day: dt.date) -> int:
    """The starting year of the financial year a date falls in: 2026-12-28 -> 2026 (FY 2026-27)."""
    return day.year if day.month >= 4 else day.year - 1


def _period_label(year: int, month: int) -> str:
    return dt.date(year, month, 1).strftime("%b %Y")


def obligations(profile: dict, start: dt.date, end: dt.date) -> list[dict]:
    """Every filing of this client due from `start` to `end` (both included), earliest first.

    Each item: form, family (the checklist key), period (what it covers), due (date), basis (where the date comes from)."""
    out: list[dict] = []

    def add(form: str, family: str, period: str, due: dt.date, basis: str = "standard due date") -> None:
        if start <= due <= end:
            out.append({"form": form, "family": family, "period": period, "due": due, "basis": basis})

    gst = str(profile.get("gst") or "").lower()
    state = str(profile.get("state") or "").upper()
    # Walk the months that could have a filing due in the window: from two months before start to the end.
    first = (start - dt.timedelta(days=75)).replace(day=1)
    cursor = first
    while cursor <= end:
        year, month = cursor.year, cursor.month
        ny, nm = _next_month(year, month)
        label = _period_label(year, month)
        quarter_end = month in (3, 6, 9, 12)
        if gst == "monthly":
            add("GSTR-1", "GSTR-1", label, _date(ny, nm, 11))
            add("GSTR-3B", "GSTR-3B", label, _date(ny, nm, 20))
        elif gst == "qrmp":
            if quarter_end:
                quarter = f"{_period_label(*(_back(year, month, 2)))} to {label}"
                add("GSTR-1 (quarterly)", "GSTR-1", quarter, _date(ny, nm, 13))
                add("GSTR-3B (quarterly)", "GSTR-3B", quarter, _date(ny, nm, 22 if state in QRMP_22 else 24))
            else:
                add("PMT-06", "PMT-06", label, _date(ny, nm, 25))
        elif gst == "composition" and quarter_end:
            add("CMP-08", "CMP-08", f"{_period_label(*(_back(year, month, 2)))} to {label}", _date(ny, nm, 18))
        if profile.get("tds"):
            add("TDS deposit", "TDS-PAY", label, _date(ny, 4, 30) if month == 3 else _date(ny, nm, 7))
        cursor = _date(ny, nm, 1)
    # Yearly and quarterly dates, for every financial year the window touches.
    for fy in range(_fy_of(start) - 1, _fy_of(end) + 1):
        fy_label = f"FY {fy}-{str(fy + 1)[-2:]}"
        if profile.get("tds"):
            for due, quarter in ((_date(fy, 7, 31), "Q1"), (_date(fy, 10, 31), "Q2"), (_date(fy + 1, 1, 31), "Q3"), (_date(fy + 1, 5, 31), "Q4")):
                add(form_for("TDS return (24Q/26Q)", fy), "TDS-RET", f"{quarter} {fy_label}", due)
        if gst in ("monthly", "qrmp"):
            add("GSTR-9 (annual)", "GSTR-9", f"FY {fy - 1}-{str(fy)[-2:]}", _date(fy, 12, 31))
        if gst == "composition":
            add("GSTR-4 (annual)", "GSTR-4", f"FY {fy - 1}-{str(fy)[-2:]}", _date(fy, 4, 30))
        advance = profile.get("advance_tax")
        if advance == "presumptive":
            add("Advance tax (100%)", "ADV-TAX", fy_label, _date(fy + 1, 3, 15))
        elif advance:
            for due, share in ((_date(fy, 6, 15), "15%"), (_date(fy, 9, 15), "45%"), (_date(fy, 12, 15), "75%"), (_date(fy + 1, 3, 15), "100%")):
                add(f"Advance tax ({share})", "ADV-TAX", fy_label, due)
        itr = str(profile.get("itr") or "").lower()
        previous = f"FY {fy - 1}-{str(fy)[-2:]}"
        if itr == "individual":
            add("ITR", "ITR", previous, _date(fy, 7, 31))
        elif itr in ("audit", "company"):
            if itr == "audit":
                add(form_for("Tax audit report (3CA/3CB-3CD)", fy - 1), "TAX-AUDIT", previous, _date(fy, 9, 30))
            add("ITR", "ITR", previous, _date(fy, 10, 31))
        elif itr == "tp":
            add("ITR (transfer pricing)", "ITR", previous, _date(fy, 11, 30))
        entity = str(profile.get("entity") or "").lower()
        if entity == "company":
            add("DIR-3 KYC", "DIR-3-KYC", previous, _date(fy, 9, 30))
            add("AOC-4", "AOC-4", previous, _date(fy, 10, 30), "30 days after an AGM held on 30 Sep")
            add("MGT-7", "MGT-7", previous, _date(fy, 11, 29), "60 days after an AGM held on 30 Sep")
        elif entity == "llp":
            add("LLP Form 11", "LLP-11", previous, _date(fy, 5, 30))
            add("LLP Form 8", "LLP-8", previous, _date(fy, 10, 30))
    unique = {(item["form"], item["period"]): item for item in out}
    return sorted(unique.values(), key=lambda item: (item["due"], item["form"]))


def _back(year: int, month: int, months: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) - months
    return index // 12, index % 12 + 1


def checklist(family: str) -> list[str]:
    return list(CHECKLISTS.get(family, []))
