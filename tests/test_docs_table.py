"""table_calc: exact figures from the project's CSV/Excel files (no Python on a shop PC, no adding up in the model's head)."""
import csv

import pytest

from smara import native_docs as nd
from smara.docs_table import number, phone10

openpyxl = pytest.importorskip("openpyxl")


@pytest.fixture
def ws(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Pipeline"
    sheet.append(["Deal ID", "Customer", "Value (Rs)", "Stage", "Last contact"])
    for row in [["D-1", "Gupta Kirana", 245500, "Proposal sent", "2026-12-01"], ["D-2", "Jain Traders", "₹ 2,37,000", "Contacted", "2026-12-19"],
                ["D-3", "Meena Mart", 225000.5, "Won", "2026-12-02"], ["D-4", "Saini Agencies", 1000, "Proposal sent", "2026-12-20"],
                ["D-5", "Khan Bakery", 0.1, "Lost", "2026-11-30"]]:
        sheet.append(row)
    book.save(tmp_path / "pipeline.xlsx")
    with (tmp_path / "leads.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([["Name", "Mobile", "City"], ["Ramesh", "+91-9000001001", "Jaipur"], ["Suresh", "9000001002", "Kota"],
                                      ["Ramesh ji", "09000001001", "Jaipur"], ["Anil", "", "Ajmer"]])
    book = openpyxl.Workbook()
    book.active.append(["Contact name", "Phone", "City"])
    book.active.append(["Ramesh K.", "+91 90000 01001", "Jaipur"])
    book.active.append(["Neha", "90000-01003", "Tonk"])
    book.save(tmp_path / "wa.xlsx")
    return str(tmp_path)


def test_numbers_and_phones_written_the_indian_way():
    assert number("₹ 2,37,000") == 237000 and number("Rs. 80") == 80 and number("12%") == number("0.12") and number("(500)") == -500
    assert number("NT-5102") is None and number("") is None
    assert phone10("+91 90000 01001") == phone10("09000001001") == phone10(9000001001.0) == "9000001001"
    assert phone10("12345") == ""


def test_group_totals_are_exact(ws):
    out = nd.call("table_calc", {"path": "pipeline.xlsx", "where": [{"column": "Stage", "op": "not in", "value": ["Won", "Lost"]}],
                                 "add_columns": [{"name": "Prob", "lookup": {"column": "Stage", "values": {"Proposal sent": 0.4, "Contacted": 0.2}}},
                                                 {"name": "Weighted", "formula": "[Value (Rs)] * Prob"}],
                                 "totals": [{"column": "Value", "op": "sum", "as": "Open"}, {"column": "Weighted", "op": "sum"}, {"op": "count"}]}, ws)
    assert out["rows"] == [[483500, 98200 + 47400 + 400, 3]]
    by_stage = nd.call("table_calc", {"path": "pipeline.xlsx", "group_by": ["Stage"], "totals": [{"column": "Value (Rs)", "op": "sum"}]}, ws)
    assert dict(map(tuple, by_stage["rows"]))["Won"] == 225000.5 and by_stage["column_totals"]["sum of Value (Rs)"] == 708500.6
    assert "Stage" not in by_stage["column_totals"]


def test_filter_dates_sort_and_top(ws):
    out = nd.call("table_calc", {"path": "pipeline.xlsx", "where": [{"column": "Stage", "op": "=", "value": "proposal sent"},
                                                                     {"column": "Last contact", "op": "<=", "value": "2026-12-14"}]}, ws)
    assert [r[0] for r in out["rows"]] == ["D-1"]
    top = nd.call("table_calc", {"path": "pipeline.xlsx", "sort": [{"column": "Value (Rs)", "desc": True}], "limit": 2, "columns": ["Deal ID"]}, ws)
    assert top["rows"] == [["D-1"], ["D-2"]]


def test_merge_and_dedupe_by_mobile_then_save(ws, tmp_path):
    out = nd.call("table_calc", {"path": "leads.csv", "combine": [{"path": "wa.xlsx", "rename": {"Contact name": "Name", "Phone": "Mobile"}}],
                                 "source_column": "Source", "dedupe": {"columns": ["Mobile"], "phone": True}, "save_as": "clean.xlsx"}, ws)
    assert out["rows_read"] == 6 and out["duplicates_removed"] == 2 and out["rows_without_key_kept"] == 1
    assert [r[1] for r in out["rows"]] == ["9000001001", "9000001002", "", "9000001003"]
    saved = openpyxl.load_workbook(tmp_path / out["saved"]).active
    assert saved.max_row == 5 and saved["B2"].value == "9000001001" and saved["D5"].value == "wa.xlsx"
    again = nd.call("table_calc", {"path": "leads.csv", "save_as": "clean.xlsx"}, ws)
    assert again["saved"] == "clean (2).xlsx"                     # never over an existing file


def test_mistakes_explain_themselves(ws):
    with pytest.raises(nd.DocsError, match="No column 'Amount'. Columns: Deal ID"):
        nd.call("table_calc", {"path": "pipeline.xlsx", "totals": [{"column": "Amount", "op": "sum"}]}, ws)
    with pytest.raises(nd.DocsError, match="inside the project"):
        nd.call("table_calc", {"path": "../outside.csv"}, ws)
    with pytest.raises(nd.DocsError, match="already in this table"):
        nd.call("table_calc", {"path": "leads.csv", "combine": [{"path": "leads.csv"}]}, ws)
    with pytest.raises(nd.DocsError, match="Unexpected arguments"):
        nd.call("table_calc", {"path": "pipeline.xlsx", "python": "print(1)"}, ws)
