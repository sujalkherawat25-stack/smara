"""The "ITC at risk" an owner is told must be the total the PDF and the Excel show: the bills missing from GSTR-2B plus what
GSTR-2B shows short on bills that are in both. A summary line gave the missing-bills figure alone under that name, and
real-model chats quoted it as the headline."""
from pathlib import Path

import pytest

from evals import ca_data as cd
from src.agent import gst, skills
from src.agent.ca_reports import rs
from src.agent.money import inr


def full_result() -> dict:
    f, _ = cd.gst_pair()
    books = gst.parse_file("purchase_register_oct.xlsx", f["purchase_register_oct.xlsx"])
    b2b = gst.parse_file("GSTR2B_102026.xlsx", f["GSTR2B_102026.xlsx"])
    return gst.reconcile(books["rows"], b2b["rows"])


def at_risk_lines(full: dict) -> list[str]:
    return [line for line in gst.summary_lines(full) if "at risk" in line.lower()]


def test_the_only_figure_called_itc_at_risk_is_the_total_the_report_shows():
    full = full_result()
    missing, short, total = (full[k] for k in ("itc_in_books_not_in_2b_rupees", "itc_short_in_2b_rupees", "itc_at_risk_rupees"))
    assert missing > 0 and short > 0 and round(missing + short, 2) == total      # the made-up books have both kinds
    (line,) = at_risk_lines(full)
    assert line.startswith(f"ITC at risk: {rs(total)} in all") and rs(missing) in line and rs(short) in line
    assert gst.summary_lines(full).index(line) == 1                             # said before any of its parts
    stat = next(i for i in gst.report_blocks(full)[0]["items"] if i["label"] == "ITC at risk")
    assert stat["value"] == inr(total)                                          # the PDF's headline box
    assert ["ITC at risk (Rs)", total] in gst.excel_sheets(full)[0][2]          # the Excel's Summary sheet


@pytest.mark.parametrize("missing, short, tail", [
    (450.0, 0.0, ", all on invoices missing from GSTR-2B."),
    (0.0, 450.0, ", all where GSTR-2B shows less than your books."),
    (0.0, 0.0, ".")])
def test_one_kind_of_risk_or_none(missing, short, tail):
    full = {**full_result(), "itc_in_books_not_in_2b_rupees": missing, "itc_short_in_2b_rupees": short, "itc_at_risk_rupees": missing + short}
    assert at_risk_lines(full) == [f"ITC at risk: {rs(missing + short)}{tail}"]


def test_the_skill_does_not_call_the_missing_bills_alone_the_itc_at_risk():
    body = skills._load(str(Path(__file__).resolve().parents[1] / "skills"))["gst-purchase-reconciliation"]["body"]
    assert "This is the ITC at risk." not in body and "The ITC at risk is the total of both" in body
    assert len(body) < skills.MAX_BODY, "a longer skill is cut off before the model reads its end"
