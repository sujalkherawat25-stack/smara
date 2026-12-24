"""A bank statement PDF keeps its columns: which side an amount is on must survive the reading."""
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from smara.native_docs import _read_pdf

ROWS = [("01-11", "Opening balance", "", "", "10,000.00"), ("02-11", "Gupta Stores UPI", "", "5,000.00", "15,000.00"),
        ("03-11", "Rent Nov", "8,000.00", "", "7,000.00"), ("04-11", "Shah and Sons", "", "1,250.50", "8,250.50"), ("05-11", "Fuel", "300.00", "", "7,950.50")]
HEAD = ("Date", "Particulars", "Debit", "Credit", "Balance")


def statement(path, ruled):
    page = canvas.Canvas(str(path), pagesize=A4)
    page.drawString(50, 800, "HDFC Bank  Statement of account for Shree Traders")
    for i, row in enumerate([HEAD, *ROWS]):
        y = 760 - i * 18
        page.drawString(50, y, row[0])
        page.drawString(100, y, row[1])
        for x, text in zip((330, 420, 510), row[2:]):
            page.drawRightString(x, y, text)
        if ruled:
            page.line(45, y - 4, 520, y - 4)
    page.save()


def test_debit_and_credit_stay_apart(tmp_path):
    for ruled in (False, True):
        statement(tmp_path / "s.pdf", ruled)
        lines = _read_pdf(tmp_path / "s.pdf")[1].splitlines()
        assert " | ".join(HEAD) in lines
        for row in ROWS:
            assert " | ".join(row) in lines
        assert any("HDFC Bank" in line for line in lines)


def test_ordinary_writing_is_left_alone(tmp_path):
    page = canvas.Canvas(str(tmp_path / "l.pdf"), pagesize=A4)
    for i in range(12):
        page.drawString(50, 780 - i * 16, "Dear sir, please find the details of the goods sent on Monday by road.")
    page.save()
    text = _read_pdf(tmp_path / "l.pdf")[1]
    assert "|" not in text and "Dear sir, please find" in text
