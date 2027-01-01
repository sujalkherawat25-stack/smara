"""table_calc: exact figures from the project's CSV/Excel files (no Python on a shop PC, no adding up in the model's head)."""
import csv
import json
from pathlib import Path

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
    assert "never add group figures yourself" in by_stage["note"] and "never add group" not in out["note"]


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


def test_join_by_key_with_totals_and_round_up_to_pack(tmp_path):
    (tmp_path / "stock.csv").write_text("SKU,Item,Stock,Level\nS1,Rice,4,10\nS2,Oil,12,10\nS3,Dal,10,10\n", encoding="utf-8")
    (tmp_path / "sales.csv").write_text("Date,SKU,Qty\n2026-12-01,S1,3\n2026-12-02,S1,4\n2026-12-03,S2,9\n", encoding="utf-8")
    (tmp_path / "suppliers.csv").write_text("Code,Supplier,Pack,Rate\nS1,Balaji,5,240\nS2,Jain,1,1150\nS3,Jain,10,\n", encoding="utf-8")
    out = nd.call("table_calc", {"path": "stock.csv",
                                 "join": [{"path": "sales.csv", "on": "SKU", "take": [{"column": "Qty", "op": "sum", "as": "Sold"}]},
                                          {"path": "suppliers.csv", "on": {"SKU": "Code"}, "take": ["Supplier", "Pack", "Rate"]}],
                                 "add_columns": [{"name": "Order", "formula": "CEILING([Sold] + [Level] - [Stock], [Pack])"},
                                                 {"name": "Amount", "formula": "[Order] * [Rate]"}],
                                 "columns": ["SKU", "Sold", "Order", "Amount"]}, tmp_path)
    assert out["rows"] == [["S1", 7, 15, 3600], ["S2", 9, 7, 8050], ["S3", 0, 0, None]]
    per_supplier = nd.call("table_calc", {"path": "stock.csv",
                                          "join": [{"path": "suppliers.csv", "on": {"SKU": "Code"}, "take": ["Supplier", "Rate"]}],
                                          "add_columns": [{"name": "Need", "formula": "MAX([Level] - [Stock], 0)"},
                                                          {"name": "Amount", "formula": "[Need] * [Rate]"}],
                                          "group_by": ["Supplier"], "totals": [{"column": "Amount", "op": "sum"}]}, tmp_path)
    assert dict(map(tuple, per_supplier["rows"])) == {"Balaji": 1440, "Jain": 0}
    missing = nd.call("table_calc", {"path": "sales.csv", "join": [{"path": "suppliers.csv", "on": {"SKU": "Code"}, "take": ["Rate"]}]}, tmp_path)
    assert "join_rows_without_a_match" not in missing
    nobody = nd.call("table_calc", {"path": "stock.csv", "join": [{"path": "sales.csv", "on": "SKU", "take": ["Date"]}]}, tmp_path)
    assert nobody["join_rows_without_a_match"] == {"sales.csv": 1}


def test_count_values_across_a_row_for_attendance(tmp_path):
    (tmp_path / "att.csv").write_text("Emp,Name,1,2,3,4,5,6\nE1,Ram,P,P,WO,PL,PL,PL\nE2,Sita,-,-,P,HD,A,P\n", encoding="utf-8")
    out = nd.call("table_calc", {"path": "att.csv", "add_columns": [
        {"name": "P", "count": {"value": ["P", "WO"]}}, {"name": "PL", "count": "PL"}, {"name": "HD", "count": {"value": "HD"}},
        {"name": "Paid", "formula": "P + MIN(PL, 2) + 0.5 * HD"}], "columns": ["Emp", "P", "PL", "HD", "Paid"]}, tmp_path)
    assert out["rows"] == [["E1", 3, 3, 0, 5], ["E2", 2, 0, 1, 2.5]]


def test_compare_two_columns_and_if(tmp_path):
    (tmp_path / "stock.csv").write_text("SKU,Stock on hand,Reorder level\nS1,4,10\nS2,10,10\nS3,11,10\n", encoding="utf-8")
    for value in ("[Reorder level]", "Reorder level", "reorder level"):
        out = nd.call("table_calc", {"path": "stock.csv", "where": [{"column": "Stock on hand", "op": "<=", "value": value}], "columns": ["SKU"]}, tmp_path)
        assert out["rows"] == [["S1"], ["S2"]], value
    flagged = nd.call("table_calc", {"path": "stock.csv", "add_columns": [
        {"name": "Low", "formula": "IF([Stock on hand] <= [Reorder level], 1, 0)"},
        {"name": "Short", "formula": "IF([Stock on hand] < [Reorder level], [Reorder level] - [Stock on hand], 0)"}], "columns": ["SKU", "Low", "Short"]}, tmp_path)
    assert flagged["rows"] == [["S1", 1, 6], ["S2", 1, 0], ["S3", 0, 0]]


def test_days_left_out_of_a_count_are_reported_and_nothing_is_saved(tmp_path):
    (tmp_path / "att.csv").write_text("Emp,Name,1,2,3,4,5\nE1,Ram,WO,P,P,A,P\nE2,Pooja,WO,P,P,P,HD\n", encoding="utf-8")
    ask = lambda **count: {"path": "att.csv", "save_as": "pay.xlsx", "add_columns": [{"name": "Days", "count": {"value": ["P", "WO"], **count}}], "columns": ["Emp", "Days"]}
    short = nd.call("table_calc", ask(columns=["3", "4", "5"]), tmp_path)
    assert "Days did not count 1, 2." in short["left_out"] and short["saved"].startswith("Not saved") and not (tmp_path / "pay.xlsx").exists()
    whole = nd.call("table_calc", ask(), tmp_path)
    assert whole["rows"] == [["E1", 4], ["E2", 4]] and "left_out" not in whole and (tmp_path / "pay.xlsx").is_file()
    meant = nd.call("table_calc", {**ask(columns=["1", "2"], partial=True), "save_as": "half.csv"}, tmp_path)
    assert "left_out" not in meant and meant["rows"] == [["E1", 2], ["E2", 2]] and (tmp_path / "half.csv").is_file()
    marks = nd.call("table_calc", {"path": "att.csv", "add_columns": [{"name": "HD", "count": {"value": "HD", "columns": ["3", "4", "5"]}}]}, tmp_path)
    assert "left_out" not in marks                       # the columns left out hold none of the marks asked for


def test_a_typed_figure_no_calculation_or_file_gave_is_named_even_after_other_calculations(tmp_path):
    """31 Dec 2026: two employees did a sum in their heads and saved it (8,09,370 for 8,22,495; -5,725 for -4,725). The old check had
    gone quiet because some other table_calc had run in the project."""
    rows = [["Ram", 28, 16800], ["Sita", 27, 13500], ["Anil", 27.5, 19250]]
    typed = nd.call("doc_make_xlsx", {"path": "a.xlsx", "sheets": [{"header": ["Name", "Days", "Pay"], "rows": rows}]}, tmp_path)
    assert "C2 = 16,800" in typed["check_first"] and "Days" not in typed["check_first"] and (tmp_path / "a.xlsx").is_file()
    names = nd.call("doc_make_xlsx", {"path": "b.xlsx", "sheets": [{"header": ["Name", "City"], "rows": [["Ram", "Jaipur"]] * 5}]}, tmp_path)
    assert "check_first" not in names
    (tmp_path / "s.csv").write_text("Party,Amount\nIndigo,99570\nIndigo,-4725\nKaveri,1200\n", encoding="utf-8")
    nd.call("table_calc", {"path": "s.csv", "totals": [{"column": "Amount", "op": "sum"}]}, tmp_path)
    still = nd.call("doc_make_xlsx", {"path": "c.xlsx", "sheets": [{"header": ["Name", "Days", "Pay"], "rows": rows}]}, tmp_path)
    assert "16,800" in still["check_first"]                            # some calculation ran, but not this one
    worked = nd.call("table_calc", {"path": "s.csv", "group_by": ["Party"], "totals": [{"column": "Amount", "op": "sum", "as": "Net"}]}, tmp_path)
    assert worked["rows"] == [["Indigo", 94845], ["Kaveri", 1200]]
    good = nd.call("doc_make_xlsx", {"path": "d.xlsx", "sheets": [{"header": ["Party", "Net", "Paid", "Owes"],
                                                                   "rows": [["Indigo", 94845, 99570, "=B2-C2"]]}]}, tmp_path)
    assert "check_first" not in good                                 # 94,845 was worked out, 99,570 is in the file, the rest a formula
    bad = nd.call("doc_make_xlsx", {"path": "e.xlsx", "sheets": [{"header": ["Party", "Net", "Paid", "Owes"],
                                                                  "rows": [["Indigo", 94845, 99570, -5725]]}]}, tmp_path)
    assert "D2 = -5,725" in bad["check_first"] and "94,845" not in bad["check_first"] and "formula" in bad["check_first"]


def test_a_typed_cell_that_breaks_its_columns_rule_is_named_with_the_right_value(tmp_path):
    """1 Jan 2027, rerun of the break test on 0.2.90: an employee saved a reconciliation where every row had Owes us = Invoiced -
    Received except one (-5,725 where the rule gives -4,725), and reported it although the typed-figure note named it."""
    head = ["Customer", "Invoiced net", "Received", "Owes us"]
    rows = [["Indigo", 94845, 99570, -5725], ["Marigold", 139020, 0, 139020], ["Kaveri", 241500, 252200, -10700],
            ["Narmada", 186375, 39900, 146475], ["Counter", 13125, 13125, 0], ["Total", "=SUM(B2:B6)", "=SUM(C2:C6)", "=SUM(D2:D6)"]]
    wrong = nd.call("doc_make_xlsx", {"path": "reco.xlsx", "sheets": [{"name": "Reco", "header": head, "rows": rows}]}, tmp_path)
    assert next(iter(wrong)) == "wrong_figures" and (tmp_path / "reco.xlsx").is_file()
    assert "Reco!D2 is -5,725" in wrong["wrong_figures"] and "D (Owes us) = B (Invoiced net) - C (Received)" in wrong["wrong_figures"]
    assert "which here is -4,725" in wrong["wrong_figures"] and wrong["next"].startswith("Fix")
    rows[0][3] = -4725
    assert "wrong_figures" not in nd.call("doc_make_xlsx", {"path": "ok.xlsx", "sheets": [{"header": head, "rows": rows}]}, tmp_path)
    lines = [["a", 10, 450, 4500], ["b", 3, 1200, 3600], ["c", 7, 99.5, 696.5], ["d", 12, 250, 3200]]
    bill = nd.call("doc_make_xlsx", {"path": "bill.xlsx", "sheets": [{"name": "Lines", "header": ["Item", "Qty", "Rate", "Amount"], "rows": lines}]}, tmp_path)
    assert "Lines!D5 is 3,200" in bill["wrong_figures"] and "B (Qty) x C (Rate)" in bill["wrong_figures"] and "3,000" in bill["wrong_figures"]
    months = [["x", 1200, 1500, 900], ["y", 800, 950, 1100], ["z", 400, 300, 700], ["w", 100, 200, 300]]
    assert "wrong_figures" not in nd.call("doc_make_xlsx", {"path": "m.xlsx", "sheets": [{"header": ["Name", "Jan", "Feb", "Mar"], "rows": months}]}, tmp_path)


def test_figures_worked_out_before_a_restart_are_still_known(tmp_path):
    """1 Jan 2027: after a restart every figure an employee had worked out the day before was named as typed, so the one real slip
    was lost in the list."""
    (tmp_path / "s.csv").write_text("Party,Amount\nIndigo,99570\nIndigo,-4725\nKaveri,1200\n", encoding="utf-8")
    nd.call("table_calc", {"path": "s.csv", "group_by": ["Party"], "totals": [{"column": "Amount", "op": "sum", "as": "Net"}]}, tmp_path)
    (tmp_path / "s.csv").unlink()
    nd._SEEN.clear()                                                   # what a restart of the tool server forgets
    made = nd.call("doc_make_xlsx", {"path": "n.xlsx", "sheets": [{"header": ["Party", "Net"], "rows": [["Indigo", 94845], ["X", 777777]]}]}, tmp_path)
    assert "94,845" not in made["check_first"] and "777,777" in made["check_first"]


def test_a_sum_that_already_takes_off_minus_rows_says_so(tmp_path):
    (tmp_path / "s.csv").write_text("Doc,Total\nINV1,1000\nINV2,500\nCN1,-200\n", encoding="utf-8")
    net = nd.call("table_calc", {"path": "s.csv", "totals": [{"column": "Total", "op": "sum", "as": "Net"}]}, tmp_path)
    assert net["rows"] == [[1300]] and any("1 row below zero" in note and "Do not subtract them again" in note for note in net["about_the_file"])
    plain = nd.call("table_calc", {"path": "s.csv", "where": [{"column": "Total", "op": ">", "value": 0}], "totals": [{"column": "Total", "op": "sum"}]}, tmp_path)
    assert not any("below zero" in note for note in plain.get("about_the_file", []))


def test_gstin_check_names_the_bad_ones_and_the_right_check_character(tmp_path):
    (tmp_path / "c.csv").write_text("Name,GSTIN\nGood,08AABCS7788E1ZY\nBroken,27AADCP8899F1Z0\nShort,08ABC\nNone,\n", encoding="utf-8")
    out = nd.call("table_calc", {"path": "c.csv", "add_columns": [{"name": "Check", "formula": "GSTIN_CHECK([GSTIN])"}], "columns": ["Name", "Check"]}, tmp_path)
    got = dict(out["rows"])
    assert got["Good"] == "valid" and got["None"] == "blank"
    assert got["Broken"] == "invalid: wrong check character: the 15th should be R, not 0"
    assert got["Short"].startswith("invalid: not a GSTIN")


def test_a_step_on_the_way_is_kept_out_of_the_owners_folder(tmp_path):
    (tmp_path / "s.csv").write_text("Item,Qty\nA,1\nB,2\n", encoding="utf-8")
    step = nd.call("table_calc", {"path": "s.csv", "save_as": "reports/step1.xlsx", "in_between": True}, tmp_path)
    assert step["saved"] == ".smara-work/step1.xlsx" and not (tmp_path / "reports").exists()
    assert nd.call("table_calc", {"path": step["saved"], "totals": [{"column": "Qty", "op": "sum"}]}, tmp_path)["rows"] == [[3]]
    # 1 Jan 2027: a step with no name was not saved, and a step done again under its name came out as "step1 (2).xlsx" while the
    # next call still read the old one.
    (tmp_path / "s.csv").write_text("Item,Qty\nA,5\nB,5\n", encoding="utf-8")
    again = nd.call("table_calc", {"path": "s.csv", "save_as": "step1.xlsx", "in_between": True}, tmp_path)
    assert again["saved"] == ".smara-work/step1.xlsx"
    assert nd.call("table_calc", {"path": again["saved"], "totals": [{"column": "Qty", "op": "sum"}]}, tmp_path)["rows"] == [[10]]
    nameless = nd.call("table_calc", {"path": "s.csv", "in_between": True}, tmp_path)
    assert nameless["saved"].startswith(".smara-work/") and (tmp_path / nameless["saved"]).is_file()
    (tmp_path / "mine.xlsx").write_bytes((tmp_path / again["saved"]).read_bytes())
    owners = nd.call("table_calc", {"path": "s.csv", "save_as": "mine.xlsx"}, tmp_path)
    assert owners["saved"] == "mine (2).xlsx"                           # the owner's own file is never replaced


def test_look_only_works_figures_out_but_saves_no_file(tmp_path, monkeypatch):
    # 1 Jan 2027: in Look only an employee saved Top3_Leads.xlsx through table_calc's save_as (the engine lets a reading tool run).
    from smara.native_browser_control import LookOnlyWait
    mode = ["plan"]
    monkeypatch.setattr(nd, "_LOOK_ONLY", nd._LazyLookOnly())
    monkeypatch.setattr(nd, "_look_only_wait", lambda: LookOnlyWait(lambda: mode[0], seconds=0))
    (tmp_path / "s.csv").write_text("Item,Qty\nA,1\nB,2\n", encoding="utf-8")
    out = nd.call("table_calc", {"path": "s.csv", "totals": [{"column": "Qty", "op": "sum"}], "save_as": "top.xlsx"}, tmp_path)
    assert out["rows"] == [[3]] and out["saved"] == nd.LOOK_ONLY_NOT_SAVED and not (tmp_path / "top.xlsx").exists()
    step = nd.call("table_calc", {"path": "s.csv", "in_between": True}, tmp_path)      # Smara's own step on the way, not the owner's folder
    assert step["saved"].startswith(".smara-work/")
    mode[0] = "normal"                                                                 # the owner pressed Switch to Auto
    assert nd.call("table_calc", {"path": "s.csv", "save_as": "top.xlsx"}, tmp_path)["saved"] == "top.xlsx"


def test_a_result_made_again_replaces_smaras_own_file_not_the_owners(tmp_path):
    # 1 Jan 2027: redoing Customer_Outstanding.xlsx left "(2)" and "(3)" copies in the owner's folder.
    (tmp_path / "s.csv").write_text("Item,Qty\nA,1\nB,2\n", encoding="utf-8")
    first = nd.call("table_calc", {"path": "s.csv", "save_as": "out.xlsx"}, tmp_path)["saved"]
    again = nd.call("table_calc", {"path": "s.csv", "save_as": "out.xlsx", "replace": True}, tmp_path)["saved"]
    assert first == again == "out.xlsx" and not (tmp_path / "out (2).xlsx").exists()
    (tmp_path / "mine.xlsx").write_bytes((tmp_path / "out.xlsx").read_bytes())      # the owner's own file
    assert nd.call("table_calc", {"path": "s.csv", "save_as": "mine.xlsx", "replace": True}, tmp_path)["saved"] == "mine (2).xlsx"


def test_a_grand_total_names_the_rows_it_counts(ws):
    """2 Jan 2027: the total came from the tool, the names beside it from the model's own reading, one of them wrong."""
    Path(ws, "dues.csv").write_text("Party,Bill No,Due Date,Pending INR\nNarmada Agro,MA/140,2026-11-04,60000\nAravali Traders,MA/160,2026-11-25,44100\n"
                                 "Haldighati Mart,MA/149,2026-11-11,19950\nKaveri Foods,MA/170,2026-12-30,147000\n", encoding="utf-8")
    out = nd.call("table_calc", {"path": "dues.csv", "where": [{"column": "Due Date", "op": "<", "value": "2026-11-16"}],
                    "totals": [{"column": "Pending INR", "op": "sum"}]}, ws)
    assert out["rows"] == [[79950]]
    assert out["counted_rows"] == {"column": "Party", "rows": ["Narmada Agro", "Haldighati Mart"]}
    grouped = nd.call("table_calc", {"path": "dues.csv", "group_by": ["Party"], "totals": [{"column": "Pending INR", "op": "sum"}]}, ws)
    assert "counted_rows" not in grouped                       # the groups already name themselves
    deals = nd.call("table_calc", {"path": "pipeline.xlsx", "where": [{"column": "Stage", "op": "=", "value": "Proposal sent"}], "totals": [{"column": "Value (Rs)", "op": "sum"}]}, ws)
    assert deals["counted_rows"]["column"] == "Customer"       # a name, not the Deal ID


def test_formulas_compare_text_and_broken_lists_say_what_is_wrong(ws):
    """2 Jan 2027: IF([Party] == 'Shree Balaji Stores', ...) was refused, and totals sent as broken JSON text read as AttributeError."""
    Path(ws, "dues.csv").write_text("Party,Pending INR\nShree Balaji Stores,70000\nNarmada Agro,60000\nRana Foods,27300\n", encoding="utf-8")
    out = nd.call("table_calc", {"path": "dues.csv", "add_columns": [
        {"name": "After", "formula": "IF([Party] == 'shree balaji  stores', [Pending INR] - 45000, IF(\"Narmada Agro\" == [Party], 0, [Pending INR]))"},
        {"name": "Others", "formula": "[Party] != 'Rana Foods'"}], "totals": [{"column": "After", "op": "sum"}, {"column": "Others", "op": "sum"}]}, ws)
    assert out["rows"] == [[25000 + 27300, 2]]
    excel = nd.call("table_calc", {"path": "dues.csv", "add_columns": [{"name": "Rana", "formula": "IF([Party] = 'Rana Foods', 1, 0)"}],
                                   "where": [{"column": "Rana", "op": "=", "value": 1}], "totals": [{"column": "Pending INR", "op": "sum"}]}, ws)
    assert excel["rows"] == [[27300]]                          # a single = compares, as in Excel
    for formula, says in [("[Party] > 'A'", "== or !="), ("'Rana' + 1", "compared with a column")]:
        with pytest.raises(nd.DocsError, match=says):
            nd.call("table_calc", {"path": "dues.csv", "add_columns": [{"name": "X", "formula": formula}], "totals": [{"column": "X", "op": "sum"}]}, ws)
    with pytest.raises(nd.DocsError, match="totals must be a list of objects"):
        nd.call("table_calc", {"path": "dues.csv", "totals": ['[{"column": "Pending INR"', 'op": "sum"}]']}, ws)


def test_doc_read_opens_csv_and_text_files(ws):
    """2 Jan 2027: every bill check began with doc_read refusing the open-orders .csv."""
    Path(ws, "orders.csv").write_bytes("PO No,Supplier,Rate INR\nPO-26-042,Gujarat Tin Packs,96\n".encode("utf-8-sig"))
    Path(ws, "notes.txt").write_bytes("Café order – 5 tins".encode("cp1252"))
    read = nd.call("doc_read", {"path": "orders.csv"}, ws)
    assert read["text"].splitlines() == ["PO No,Supplier,Rate INR", "PO-26-042,Gujarat Tin Packs,96"] and read["next_offset"] is None
    assert nd.call("doc_read", {"path": "notes.txt"}, ws)["text"] == "Café order – 5 tins"
