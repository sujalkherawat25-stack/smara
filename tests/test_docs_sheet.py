"""sheet_edit changes the asked cells of a workbook and nothing else in it."""
import re
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.table import Table

from smara import docs_sheet as ds
from smara import native_docs as nd

ITEMS = [("LED Bulb 9W", 100), ("LED Bulb 12W", 140), ("Ceiling Fan", 1850), ("Switch 6A", 45)]


@pytest.fixture()
def shop(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state" / "desktop.json"))
    root = tmp_path / "shop"
    root.mkdir()
    book = Workbook()
    sheet = book.active
    sheet.title = "Rates"
    sheet["A1"] = "Navrang Traders"
    sheet.merge_cells("A1:D1")
    for row in [["Item", "Rate", "GST %", "With GST"], *[[n, r, 18, f"=B{i}*(1+C{i}/100)"] for i, (n, r) in enumerate(ITEMS, 3)]]:
        sheet.append(row)
    sheet["A2"].font, sheet["A2"].fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="884400")
    for row in range(3, 7):
        sheet[f"B{row}"].number_format = '"₹"#,##0'
    sheet["A8"], sheet["D8"], sheet["E3"], sheet["E3"].number_format = "Total", "=SUM(D3:D6)", datetime(2026, 12, 1), "dd-mmm-yyyy"
    sheet.column_dimensions["A"].width = 27
    sheet.conditional_formatting.add("B3:B6", CellIsRule(operator="greaterThan", formula=["1000"], fill=PatternFill("solid", bgColor="FFCCCC")))
    chart = BarChart()
    chart.add_data(Reference(sheet, min_col=2, min_row=2, max_row=6), titles_from_data=True)
    sheet.add_chart(chart, "G2")
    other = book.create_sheet("Summary")
    other["A1"], other["B1"], other["B2"] = "Fan", "=Rates!D5", "=1+1"
    book.save(root / "prices.xlsx")
    return root


def parts(path):
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def edit(root, **spec):
    return nd.call("sheet_edit", {"path": "prices.xlsx", **spec}, str(root))


def test_a_rule_over_rows_changes_only_those_cells_and_keeps_the_rest_of_the_file(shop):
    before = parts(shop / "prices.xlsx")
    done = edit(shop, columns=[{"column": "Rate", "formula": "[Rate] * 1.1", "where": [{"column": "Item", "op": "contains", "value": "bulb"}]}])
    assert [(c["cell"], c["was"], c["now"]) for c in done["changes"]] == [("B3", 100, 110), ("B4", 140, 154)]
    assert done["path"] == "prices new.xlsx" and "file_replace" in done["next"] and parts(shop / "prices.xlsx") == before
    after = parts(shop / done["path"])
    assert set(after) == set(before)
    assert {n for n in before if after[n] != before[n]} == {"xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml", "xl/workbook.xml"} - ({"xl/worksheets/sheet2.xml"} if after["xl/worksheets/sheet2.xml"] == before["xl/worksheets/sheet2.xml"] else set())
    assert any("charts/chart1" in n for n in after)
    sheet = load_workbook(shop / done["path"])["Rates"]
    assert [sheet[f"B{r}"].value for r in range(3, 7)] == [110, 154, 1850, 45] and sheet["B3"].number_format == '"₹"#,##0'
    assert sheet["D3"].value == "=B3*(1+C3/100)" and sheet.column_dimensions["A"].width == 27 and sheet["A2"].fill.fgColor.rgb == "00884400"
    assert sheet.merged_cells.ranges and sheet.conditional_formatting


def saved_results(root, name="prices.xlsx"):
    """As Excel leaves it: every formula with its result."""
    book, texts = load_workbook(root / name), {"D3": 118, "D4": 165.2, "D5": 2183, "D6": 53.1, "D8": 2519.3}
    book.close()
    out = root / "excel.tmp"
    with zipfile.ZipFile(root / name) as source, zipfile.ZipFile(out, "w") as target:
        for item in source.namelist():
            data = source.read(item).decode("utf-8") if item.endswith(".xml") else source.read(item)
            if item.endswith("sheet1.xml"):
                for ref, value in texts.items():
                    data = re.sub(rf'(<c r="{ref}"[^>]*>.*?</f>)<v ?/>|(<c r="{ref}"[^>]*>.*?</f>)<v></v>', lambda m, value=value: (m[1] or m[2]) + f"<v>{value}</v>", data)
            if item.endswith("sheet2.xml"):
                data = re.sub(r'(<c r="B1"[^>]*>.*?</f>)(<v ?/>|<v></v>)', r"\1<v>2183</v>", data)
                data = re.sub(r'(<c r="B2"[^>]*>.*?</f>)(<v ?/>|<v></v>)', r"\1<v>2</v>", data)
            target.writestr(item, data)
    out.replace(root / name)
    values = load_workbook(root / name, data_only=True)
    assert values["Rates"]["D8"].value == 2519.3 and values["Summary"]["B1"].value == 2183


def test_no_old_result_is_left_beside_a_formula(shop):
    saved_results(shop)
    done = edit(shop, cells=[{"cell": "B5", "value": 2000}])
    values = load_workbook(shop / done["path"], data_only=True)
    assert values["Rates"]["D5"].value == 2360 and values["Rates"]["D8"].value == pytest.approx(2696.3)      # worked out again
    assert values["Rates"]["D3"].value == 118 and values["Summary"]["B2"].value == 2                          # not touched by the change
    assert values["Summary"]["B1"].value == "#N/A" and done["until_opened_in_excel"] == ["Summary!B1"]        # never the old 2183
    assert b'fullCalcOnLoad="1"' in parts(shop / done["path"])["xl/workbook.xml"]
    total = nd.call("table_calc", {"path": done["path"], "sheet": "Rates", "totals": [{"column": "With GST", "op": "sum"}]}, str(shop))
    assert total["rows"] == [[pytest.approx(2696.3)]]


def test_cells_of_every_kind(shop):
    done = edit(shop, cells=[{"cell": "A7", "value": "Tube <20W> & holder"}, {"cell": "B7", "value": 260}, {"cell": "C7", "value": "18"}, {"cell": "D7", "value": "=B7*(1+C7/100)"},
                             {"cell": "E3", "value": "2026-12-31"}, {"cell": "B6", "value": "50"}, {"cell": "a1", "value": "Navrang"}, {"cell": "C6", "value": None}])
    sheet = load_workbook(shop / done["path"])["Rates"]
    assert [sheet[c].value for c in ("A7", "B7", "D7", "B6", "A1", "C6")] == ["Tube <20W> & holder", 260, "=B7*(1+C7/100)", 50, "Navrang", None]
    assert sheet["E3"].value == datetime(2026, 12, 31) and sheet["B7"].number_format == '"₹"#,##0'
    assert load_workbook(shop / done["path"], data_only=True)["Rates"]["D8"].value == pytest.approx(118 + 165.2 + 2183 + 50)      # none had a saved result


def test_changing_the_first_of_formulas_copied_down_keeps_the_others(shop):
    path, out = shop / "prices.xlsx", shop / "shared.xlsx"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(out, "w") as target:
        for item in source.namelist():
            data = source.read(item)
            if item.endswith("sheet1.xml"):
                text = data.decode("utf-8").replace("<f>B3*(1+C3/100)</f>", '<f t="shared" ref="D3:D6" si="0">B3*(1+C3/100)</f>')
                for row in (4, 5, 6):
                    text = text.replace(f"<f>B{row}*(1+C{row}/100)</f>", '<f t="shared" si="0"/>')
                assert text.count('t="shared"') == 4
                data = text.encode("utf-8")
            target.writestr(item, data)
    done = nd.call("sheet_edit", {"path": "shared.xlsx", "cells": [{"cell": "D3", "value": 99}]}, str(shop))
    sheet = load_workbook(shop / done["path"])["Rates"]
    assert [sheet[f"D{r}"].value for r in range(3, 7)] == [99, "=B4*(1+C4/100)", "=B5*(1+C5/100)", "=B6*(1+C6/100)"]


@pytest.mark.parametrize("spec,why", [
    ({"cells": [{"cell": "B1", "value": 1}]}, "merged"), ({"cells": [{"cell": "Z", "value": 1}]}, "not a cell"), ({"cells": [{"cell": "B3", "value": 1, "sheet": "May"}]}, "No sheet"),
    ({"columns": [{"column": "With GST", "formula": "[Rate]"}]}, "formula"), ({"columns": [{"column": "Rate", "value": 5, "where": [{"column": "Item", "op": "=", "value": "Fridge"}]}]}, "No row"),
    ({}, "Nothing to change"), ({"cells": [{"cell": "B3", "value": "=WEBSERVICE(\"http://x\")"}]}, "not put in"), ({"cells": [{"cell": "B3", "value": "='[Other.xlsx]S'!A1"}]}, "not put in")])
def test_what_it_refuses_leaves_no_file_behind(shop, spec, why):
    before = sorted(p.name for p in shop.iterdir())
    with pytest.raises(nd.DocsError, match=why):
        edit(shop, **spec)
    assert sorted(p.name for p in shop.iterdir() if p.name != ".smara") == before


def test_a_protected_sheet_and_a_table_heading_are_the_owners(shop):
    book = load_workbook(shop / "prices.xlsx")
    book["Rates"].add_table(Table(displayName="T", ref="A2:D6"))
    book["Summary"].protection.sheet = True
    book.save(shop / "prices.xlsx")
    with pytest.raises(nd.DocsError, match="heading"):
        edit(shop, cells=[{"cell": "B2", "value": "Price"}])
    with pytest.raises(nd.DocsError, match="protected"):
        edit(shop, cells=[{"cell": "A1", "value": "x", "sheet": "summary"}])


def test_smaras_own_workbook_is_changed_in_place_and_a_changed_one_is_not(shop):
    made = nd.call("doc_make_xlsx", {"path": "mine.xlsx", "sheets": [{"name": "S", "header": ["Item", "Qty"], "rows": [["Fan", 1]]}]}, str(shop))["path"]
    done = nd.call("sheet_edit", {"path": made, "cells": [{"cell": "B2", "value": 5}]}, str(shop))
    assert done["path"] == made and load_workbook(shop / made).active["B2"].value == 5
    assert nd.call("sheet_edit", {"path": made, "cells": [{"cell": "B2", "value": 6}]}, str(shop))["path"] == made
    book = load_workbook(shop / made)
    book.active["B2"] = 7
    book.save(shop / made)
    assert nd.call("sheet_edit", {"path": made, "cells": [{"cell": "B2", "value": 8}]}, str(shop))["path"] == "mine new.xlsx"
    assert load_workbook(shop / made).active["B2"].value == 7


def test_a_long_running_balance_is_followed_to_the_end(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet["A1"], sheet["B1"] = 10, "=A1"
    for row in range(2, 3001):
        sheet[f"A{row}"], sheet[f"B{row}"] = 1, f"=B{row - 1}+A{row}"
    book.save(tmp_path / "b.xlsx")
    ds.edit(tmp_path / "b.xlsx", tmp_path / "c.xlsx", {"cells": [{"cell": "A1", "value": 100}]})
    assert load_workbook(tmp_path / "c.xlsx", data_only=True).active["B3000"].value == 100 + 2999


def test_what_excel_counts_differently_is_left_to_excel_not_guessed(tmp_path):
    book = Workbook()
    sheet = book.active
    for ref, value in {"A1": 10, "A2": datetime(2026, 12, 1), "A3": "#N/A", "B1": 4, "C1": "=SUM(A1:A2)", "C2": "=SUM(A1,A3)", "C3": "=AVERAGE(A1,B1,B9)", "C4": '=IF(A1>5,"yes","no")',
                       "C5": "=A1*10%", "C6": "=C4", "C7": "=B1*2"}.items():
        sheet[ref] = value
    book.save(tmp_path / "a.xlsx")
    ds.edit(tmp_path / "a.xlsx", tmp_path / "b.xlsx", {"cells": [{"cell": "A1", "value": 20}]})
    values = load_workbook(tmp_path / "b.xlsx", data_only=True).active
    assert [values[f"C{r}"].value for r in range(1, 8)] == ["#N/A", "#N/A", 12, "#N/A", "#N/A", "#N/A", 8]
