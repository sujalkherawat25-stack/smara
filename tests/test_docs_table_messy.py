"""Indian amounts, dates and file shapes in table_calc: the right total, or a refusal that names the cells. Never a quiet wrong one."""
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from smara import docs_table
from smara.docs_table import TableError, calculate, number

SUM = [{"column": "Amount", "op": "sum"}]


def run(folder: Path, spec):
    return calculate(folder, spec, lambda p, must=True: folder / p)[0]


def csv_file(folder: Path, *cells, header="Party,Amount", name="a.csv"):
    (folder / name).write_text(header + "\n" + "\n".join(f'P{i},"{c}"' for i, c in enumerate(cells)), encoding="utf-8")


def book(folder: Path, rows, name="a.xlsx", merge=()):
    wb = Workbook()
    for row in rows:
        wb.active.append(row)
    for ref in merge:
        wb.active.merge_cells(ref)
    wb.save(folder / name)
    return wb


@pytest.mark.parametrize("text, value", [
    ("1200 Dr", 1200), ("1,200.50 Dr.", "1200.50"), ("Rs. 500/-", 500), ("Rs.5,00,000/- only", 500000), ("₹ 1,23,456.50", "123456.50"),
    ("2.5 lakh", 250000), ("3 lacs", 300000), ("1.2 crore", 12000000), ("-₹500", -500), ("₹-500", -500), ("₹ (500)", -500), ("(₹500)", -500),
    ("\u2212500", -500), ("12%", "0.12"), ("1,23,456.50", "123456.50"),
    ("2 kg", None), ("800 Cr", None), ("FY26", None), ("14-12-2026", None), ("(500", None), ("P-12", None), ("", None), ("98765 43210", None)])
def test_a_figure_however_it_is_written(text, value):
    assert number(text) == (None if value is None else Decimal(str(value)))


def test_the_audits_five_amounts(tmp_path):
    csv_file(tmp_path, "1200 Dr", "Rs. 500/-", "2.5 lakh", "1000", "-₹500")
    assert run(tmp_path, {"path": "a.csv", "totals": SUM})["rows"] == [[252200]]


def test_dr_and_cr_in_one_column_net_off_and_say_so(tmp_path):
    csv_file(tmp_path, "1200 Dr", "800 Cr", "2 Cr")
    answer = run(tmp_path, {"path": "a.csv", "totals": SUM})
    assert answer["rows"] == [[398]] and "Cr as minus" in answer["about_the_file"][0]


def test_cr_is_crore_beside_lakh_credit_in_thousands_and_refused_when_unclear(tmp_path):
    csv_file(tmp_path, "1.2 Cr", "50 lakh")
    assert run(tmp_path, {"path": "a.csv", "totals": SUM})["rows"] == [[17000000]]
    csv_file(tmp_path, "45,000 Cr", "200 Cr")
    assert run(tmp_path, {"path": "a.csv", "totals": SUM})["rows"] == [[-45200]]
    csv_file(tmp_path, "1.2 Cr", "3 Cr")
    with pytest.raises(TableError, match="credit or crore"):
        run(tmp_path, {"path": "a.csv", "totals": SUM})


@pytest.mark.parametrize("spec", [
    {"totals": SUM}, {"group_by": ["Party"], "totals": [{"column": "Amount", "op": "max"}]},
    {"add_columns": [{"name": "Tax", "formula": "[Amount] * 0.18"}], "totals": [{"column": "Tax", "op": "sum"}]},
    {"where": [{"column": "Amount", "op": ">", "value": 100}]}])
def test_an_unreadable_cell_stops_the_figure_and_is_named(tmp_path, spec):
    csv_file(tmp_path, "500", "2 kg", "-", "nil")
    with pytest.raises(TableError, match="2 kg"):
        run(tmp_path, {"path": "a.csv", **spec})
    assert "2 kg" in run(tmp_path, {"path": "a.csv", **spec, "skip_unread": True})["cells_left_out"]


def test_an_unreadable_cell_that_was_filtered_out_does_not_matter(tmp_path):
    csv_file(tmp_path, "500", "2 kg")
    assert run(tmp_path, {"path": "a.csv", "where": [{"column": "Party", "value": "P0"}], "totals": SUM})["rows"] == [[500]]


def test_an_unreadable_cell_in_a_joined_file_stops_it(tmp_path):
    csv_file(tmp_path, "500")
    csv_file(tmp_path, "3 box", header="Party,Qty", name="b.csv")
    with pytest.raises(TableError, match="3 box"):
        run(tmp_path, {"path": "a.csv", "join": [{"path": "b.csv", "on": "Party", "take": [{"column": "Qty", "op": "sum"}]}]})


def test_title_lines_and_the_files_own_total_are_not_data(tmp_path):
    book(tmp_path, [["Shree Traders"], ["Sales register", "Nov 2026"], [], ["Date", "Party", "Bill", "Amount"], ["01-11-2026", "Ravi", 1, 100],
                    ["02-11-2026", "Total Gas", 2, 200], ["Grand Total", None, None, 300]])
    answer = run(tmp_path, {"path": "a.xlsx", "totals": SUM})
    assert answer["rows"] == [[300]] and answer["rows_read"] == 2 and "total line" in answer["about_the_file"][0]


def test_day_first_dates_filter_as_dates(tmp_path):
    (tmp_path / "a.csv").write_text("Date,Amount\n14-12-2026,1\n02/01/2027,2\n30 Nov 2026,4\n,8\n", encoding="utf-8")
    spec = {"path": "a.csv", "where": [{"column": "Date", "op": ">=", "value": "2026-12-01"}], "totals": SUM}
    assert run(tmp_path, spec)["rows"] == [[3]]
    (tmp_path / "a.csv").write_text("Date,Amount\n14-12-2026,1\n12/25/2026,2\n", encoding="utf-8")
    with pytest.raises(TableError, match="12/25/2026"):
        run(tmp_path, spec)


def test_a_name_merged_over_rows_belongs_to_each_but_a_figure_counts_once(tmp_path):
    book(tmp_path, [["Party", "Item", "Amount"], ["Ravi", "A", 10], [None, "B", 20], ["Shah", "C", 5], [None, "D", None]], merge=["A2:A3", "A4:A5", "C4:C5"])
    rows = run(tmp_path, {"path": "a.xlsx", "group_by": ["Party"], "totals": SUM})["rows"]
    assert sorted(rows) == [["Ravi", 30], ["Shah", 5]]


def test_formulas_with_no_saved_result_are_refused_not_zero(tmp_path):
    book(tmp_path, [["Party", "Amount"], ["Ravi", "=5*2"], ["Shah", "=3*2"]])
    with pytest.raises(TableError, match="open the file in Excel"):
        run(tmp_path, {"path": "a.xlsx", "totals": SUM})


def test_other_sheets_are_mentioned_and_utf16_csv_opens(tmp_path):
    wb = book(tmp_path, [["Party", "Amount"], ["Ravi", 5]])
    wb.create_sheet("Dec")
    wb.save(tmp_path / "a.xlsx")
    assert "Dec" in run(tmp_path, {"path": "a.xlsx", "totals": SUM})["about_the_file"][0]
    (tmp_path / "u.csv").write_text("Party,Amount\nरवि,7\n", encoding="utf-16")
    assert run(tmp_path, {"path": "u.csv", "totals": SUM})["rows"] == [[7]]


def test_the_cells_own_words_are_kept_when_saved():
    header, rows = ["A"], [{"A": docs_table.Cell.of("800 Cr", Decimal(-800))}]
    assert docs_table.plain(rows[0]["A"]) == "800 Cr"
