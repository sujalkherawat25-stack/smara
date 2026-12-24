"""Change some cells of an Excel workbook and leave the rest of the file as it is.

Rebuilding a workbook from its values loses what the owner put into it: widths, colours, charts, other sheets. So only the
<c> elements that change are rewritten, inside the file's own XML; every other part is copied byte for byte.

A formula keeps the result Excel last worked out. After a change some of those are old, and an old figure looks right and is not.
Formulas that depend on a changed cell are worked out again here when they are simple; the others hold #N/A until the file is opened
in Excel, which works everything out again (fullCalcOnLoad).
"""
from __future__ import annotations

import bisect
import re
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from .docs_build import Grid, Unverifiable, clean_text, column_letter, column_number, is_number

MAX_CHANGES, MAX_UNPACKED = 20_000, 300 * 1024 * 1024
KINDS = {".xlsx", ".xlsm"}
_REF = re.compile(r"\$?([A-Za-z]{1,3})\$?([1-9]\d{0,6})")
_FAR = 1 << 24
_ERRORS = {"#N/A", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#NULL!", "#SPILL!", "#CALC!"}
_LEFT_TO_EXCEL = "='?'"         # a formula the calculator refuses


class SheetError(ValueError):
    pass


def place(ref) -> tuple[int, int]:
    """(row, column) of a cell name."""
    match = _REF.fullmatch(str(ref or "").strip())
    if not match or column_number(match[1]) > 16384 or int(match[2]) > 1048576:
        raise SheetError(f"{ref!r} is not a cell; use names like B2")
    return int(match[2]), column_number(match[1])


def _name(row: int, column: int) -> str:
    return f"{column_letter(column)}{row}"


def _box(ref: str) -> tuple[int, int, int, int]:
    """(top, left, bottom, right) of A1, A1:B9, A:A or 2:5."""
    ends = ref.replace("$", "").split(":")
    low = re.fullmatch(r"([A-Za-z]{0,3})(\d*)", ends[0])
    high = re.fullmatch(r"([A-Za-z]{0,3})(\d*)", ends[-1])
    if not low or not high or len(ends) > 2 or not (low[0] and high[0]) or len(ends) == 1 and not (low[1] and low[2]):
        raise SheetError(ref)
    rows = sorted((int(low[2] or 1), int(high[2] or _FAR)))
    columns = sorted((column_number(low[1]) if low[1] else 1, column_number(high[1]) if high[1] else _FAR))
    return rows[0], columns[0], rows[1], columns[1]


# ------------------------------------------------------------------------------------------------ what depends on what
class _Touched:
    """Changed cells, asked often whether any lies in a box."""

    def __init__(self):
        self.columns: dict[str, dict[int, list[int]]] = {}

    def add(self, sheet: str, row: int, column: int) -> None:
        rows = self.columns.setdefault(sheet, {}).setdefault(column, [])
        at = bisect.bisect_left(rows, row)
        if at == len(rows) or rows[at] != row:
            rows.insert(at, row)

    def meets(self, sheet: str, box) -> bool:
        top, left, bottom, right = box
        for column, rows in self.columns.get(sheet, {}).items():
            if left <= column <= right:
                at = bisect.bisect_left(rows, top)
                if at < len(rows) and rows[at] <= bottom:
                    return True
        return False


def _reads(formula: str, sheet: str, names: dict[str, str]):
    """The boxes a formula reads, as (sheet, box), or None when that cannot be told (names, tables, INDIRECT, OFFSET)."""
    from openpyxl.formula import Tokenizer
    boxes = []
    try:
        for token in Tokenizer(formula).items:
            if token.type == "FUNC" and token.subtype == "OPEN" and token.value.upper().rstrip("(") in {"INDIRECT", "OFFSET"}:
                return None
            if token.type != "OPERAND" or token.subtype != "RANGE":
                continue
            where, _, ref = token.value.rpartition("!")
            target = names.get(where.strip("'").replace("''", "'").lower()) if where else sheet
            if target is None:
                return None
            boxes.append((target, _box(ref)))
    except Exception:  # noqa: BLE001 - a formula that cannot be read is treated as one that may depend on the change
        return None
    return boxes


def _again(formulas: dict[str, dict], changed: dict[str, dict], unsaved: set) -> dict[str, list]:
    """Per sheet, the formula cells whose result may be different now or was never saved, in sheet order."""
    names = {name.lower(): name for name in formulas}
    touched = _Touched()
    for sheet, cells in changed.items():
        for row, column in cells:
            touched.add(sheet, row, column)
    for sheet, at in unsaved:
        touched.add(sheet, *at)
    waiting = [(sheet, at, _reads(text, sheet, names)) for sheet, cells in formulas.items() for at, text in sorted(cells.items()) if at not in changed.get(sheet, {}) and (sheet, at) not in unsaved]
    found: dict[str, list] = {}
    for sheet, cells in changed.items():               # a formula just put in has no result yet
        found[sheet] = [at for at, value in cells.items() if isinstance(value, str) and value.startswith("=")]
    for sheet, at in unsaved:
        found.setdefault(sheet, []).append(at)
    while waiting:
        left = []
        for item in waiting:
            sheet, at, boxes = item
            if boxes is None or any(touched.meets(where, box) for where, box in boxes):
                found.setdefault(sheet, []).append(at)
                touched.add(sheet, *at)
            else:
                left.append(item)
        if len(left) == len(waiting):
            break
        waiting = left[::-1]           # a chain that runs up the sheet is then followed in one go too
    return {sheet: sorted(cells) for sheet, cells in found.items() if cells}


# ------------------------------------------------------------------------------------------------ the file's own XML
class _SheetXml:
    def __init__(self, data: bytes):
        from lxml import etree
        self.etree = etree
        self.root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
        self.ns = "{" + etree.QName(self.root).namespace + "}"
        self.data = self.root.find(self.ns + "sheetData")
        if self.data is None:
            raise SheetError("That sheet has no cells to change (a chart sheet?)")
        self.rows, self.cells = {}, {}
        last = 0
        for row in self.data.iterchildren(self.ns + "row"):
            last = int(row.get("r") or last + 1)
            row.set("r", str(last))
            self.rows[last] = row
            column = 0
            for cell in row.iterchildren(self.ns + "c"):
                column = place(cell.get("r"))[1] if cell.get("r") else column + 1
                cell.set("r", _name(last, column))
                self.cells[last, column] = cell

    def formula(self, at):
        cell = self.cells.get(at)
        return None if cell is None else cell.find(self.ns + "f")

    def never_worked_out(self, at) -> bool:
        """No result beside the formula. An empty text is a result, and Excel marks it as one."""
        cell = self.cells.get(at)
        return cell is not None and cell.get("t") != "str" and not cell.findtext(self.ns + "v")

    def loosen(self, texts: dict) -> None:
        """Formulas copied down share one text, kept in the first cell. Give each its own, so changing the first breaks none."""
        for at, cell in self.cells.items():
            formula = cell.find(self.ns + "f")
            if formula is not None and formula.get("t") == "shared" and at in texts:
                formula.attrib.clear()
                formula.text = texts[at][1:]

    def _make(self, at):
        row_number, column = at
        row = self.rows.get(row_number)
        if row is None:
            row = self.etree.Element(self.ns + "row", r=str(row_number))
            after = [r for r in self.rows if r < row_number]
            self.data.insert(self.data.index(self.rows[max(after)]) + 1 if after else 0, row)
            self.rows[row_number] = row
        cell = self.etree.Element(self.ns + "c", r=_name(*at))
        before = [c for r, c in self.cells if r == row_number and c < column]
        row.insert(row.index(self.cells[row_number, max(before)]) + 1 if before else 0, cell)
        row.attrib.pop("spans", None)
        above = self.cells.get((row_number - 1, column))
        if above is not None and above.get("s"):       # a line added under a table looks like the line above it
            cell.set("s", above.get("s"))
        self.cells[at] = cell
        size = self.root.find(self.ns + "dimension")
        if size is not None:
            top, left, bottom, right = _box(size.get("ref") or "A1")
            size.set("ref", f"{_name(min(top, row_number), min(left, column))}:{_name(max(bottom, row_number), max(right, column))}")
        return cell

    def put(self, at, value) -> None:
        cell = self.cells.get(at)
        if cell is None:
            if value is None:
                return
            cell = self._make(at)
        for child in list(cell):
            cell.remove(child)
        for name in ("t", "cm", "vm"):
            cell.attrib.pop(name, None)
        if value is None:
            return
        if isinstance(value, bool):
            cell.set("t", "b")
            self._child(cell, "v", "1" if value else "0")
        elif is_number(value):
            self._child(cell, "v", _digits(value))
        elif value.startswith("="):
            self._child(cell, "f", value[1:])
        else:
            cell.set("t", "inlineStr")
            text = self._child(self._child(cell, "is"), "t", value)
            text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")

    def result(self, at, value) -> None:
        """The result kept beside a formula; None when it is not known."""
        cell = self.cells[at]
        old = cell.find(self.ns + "v")
        if old is not None:
            cell.remove(old)
        cell.attrib.pop("t", None)
        if value is None:
            cell.set("t", "e")
        self._child(cell, "v", "#N/A" if value is None else _digits(value))

    def _child(self, parent, name, text=None):
        child = self.etree.SubElement(parent, self.ns + name)
        child.text = text
        return child

    def bytes(self) -> bytes:
        return self.etree.tostring(self.root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _digits(value) -> str:
    value = round(float(value), 10)
    return str(int(value)) if value == int(value) and abs(value) < 1e15 else repr(value)


def _parts(archive: zipfile.ZipFile) -> tuple[str, dict[str, str]]:
    """The workbook part and each sheet's part, by sheet name."""
    from lxml import etree
    safe = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(archive.read("_rels/.rels"), safe)
    main = next(r.get("Target") for r in root if r.get("Type", "").endswith("/officeDocument")).lstrip("/")
    folder = PurePosixPath(main).parent
    links = {r.get("Id"): r.get("Target") for r in etree.fromstring(archive.read(f"{folder}/_rels/{PurePosixPath(main).name}.rels"), safe)}
    sheets = {}
    for sheet in etree.fromstring(archive.read(main), safe).iter("{*}sheet"):
        link = next((v for k, v in sheet.attrib.items() if k.endswith("}id")), None)
        target = links.get(link, "")
        sheets[sheet.get("name")] = target.lstrip("/") if target.startswith("/") else str(folder / target)
    return main, sheets


def _recalculate_on_opening(data: bytes) -> bytes:
    from lxml import etree
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    ns = "{" + etree.QName(root).namespace + "}"
    calc = root.find(ns + "calcPr")
    if calc is None:
        calc = etree.Element(ns + "calcPr")
        before = [root.find(ns + n) for n in ("definedNames", "externalReferences", "functionGroups", "sheets")]
        next(e for e in before if e is not None).addnext(calc)
    calc.set("fullCalcOnLoad", "1")
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _without(data: bytes, attribute: str) -> bytes:
    """A list of the file's parts without the calculation order, which Excel makes again and rejects when it is out of date."""
    from lxml import etree
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    for child in list(root):
        if (child.get(attribute) or "").endswith("calcChain.xml"):
            root.remove(child)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


# ------------------------------------------------------------------------------------------------ the change
def _wanted(value, cell):
    """The value as this cell keeps it: a date cell keeps dates, a number typed as text next to numbers is a number."""
    if value is None or isinstance(value, bool) or is_number(value):
        return value
    text = clean_text(value, 30_000)
    if text == "":
        return None
    if text.startswith("="):
        if len(text) < 2 or re.search(r"\b(WEBSERVICE|IMPORTDATA|IMPORTXML|DDE|CALL|REGISTER(\.ID)?)\s*\(|\||\[[^\]]*(\.xl|^\d|:\\)|\[\d+\]", text, re.I):
            raise SheetError("Formulas that read other files or the web are not put in")
        return text
    if getattr(cell, "is_date", False):
        for form in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                from openpyxl.utils.datetime import to_excel
                return to_excel(datetime.strptime(text, form))
            except ValueError:
                continue
    if is_number(getattr(cell, "value", None)) and re.fullmatch(r"-?\d{1,15}(\.\d+)?", text):
        return float(text)
    return text


def _cells(book, path: Path, spec: dict) -> dict[str, dict]:
    """{sheet: {(row, column): value}} for everything the request changes."""
    from .docs_table import TableError
    names = {name.lower(): name for name in book.sheetnames}

    def sheet_of(entry):
        wanted = str(entry.get("sheet") or spec.get("sheet") or book.sheetnames[0])
        if wanted.lower() not in names:
            raise SheetError(f"No sheet called {wanted!r}. Sheets: {', '.join(book.sheetnames)}")
        return names[wanted.lower()]
    out: dict[str, dict] = {}
    for entry in spec.get("cells") or []:
        if not isinstance(entry, dict) or "value" not in entry or isinstance(entry["value"], (list, dict)):
            raise SheetError("Each cell is {cell:'B2', value:110}; a value of null empties it")
        at = place(entry.get("cell"))
        out.setdefault(sheet_of(entry), {})[at] = entry["value"]
    for entry in spec.get("columns") or []:
        if not isinstance(entry, dict) or ("formula" in entry) == ("value" in entry):
            raise SheetError("Each column change is {column:'Rate', formula:'[Rate] * 1.1', where:[...]} or has a value instead of the formula")
        title = sheet_of(entry)
        try:
            found = _column_change(book[title], path, title, entry)
        except TableError as exc:
            others = [name for name in book.sheetnames if name != title]
            raise SheetError(f"Sheet {title!r}: {exc}" + (f". Other sheets: {', '.join(others)}" if others else "")) from None
        out.setdefault(title, {}).update(found)
    if not out:
        raise SheetError("Nothing to change: give cells or columns")
    if sum(map(len, out.values())) > MAX_CHANGES:
        raise SheetError(f"At most {MAX_CHANGES:,} cells at a time")
    return out


def _column_change(sheet, path: Path, title: str, entry: dict) -> dict:
    from . import docs_table as table
    places, unread = {}, table._Unread()
    columns, rows = table.read_rows(path, title, places=places)
    column = table._column(columns, entry.get("column"))
    numbered = {id(row): at for row, at in zip(rows, places["rows"])}
    chosen = table.filtered(rows, columns, entry.get("where") or [], unread)
    if unread.cells:
        raise SheetError("Nothing was changed: some cells in the condition cannot be read. " + unread.words())
    if not chosen:
        raise SheetError("No row fits that condition, so nothing was changed")
    formula = table._Formula(entry["formula"], columns) if "formula" in entry else None
    at_column, out = places["columns"][column], {}
    for row in chosen:
        at = (numbered[id(row)], at_column)
        value = entry.get("value") if formula is None else formula.value(row)
        if formula is not None and table.number(value) is None:
            raise SheetError(f"Nothing was changed: row {at[0]} has no number to work with ({_shown(row.get(column))!r})")
        if isinstance(sheet.cell(*at).value, str) and sheet.cell(*at).value.startswith("=") or not is_number(sheet.cell(*at).value) and _array(sheet.cell(*at).value):
            raise SheetError(f"{column} is worked out by a formula ({_name(*at)}). Change the column it is worked out from, or the cell by name")
        out[at] = value if formula is None else float(table.number(value))
    return out


def _array(value) -> bool:
    return type(value).__name__ in {"ArrayFormula", "DataTableFormula"}


def _shown(value):
    return getattr(value, "text", None) or value.isoformat(sep=" ") if isinstance(value, datetime) else \
        "a formula" if _array(value) else value if value is None or is_number(value) else str(value)[:120]


def _check(sheet, title: str, cells: dict) -> None:
    if sheet.protection.sheet:
        raise SheetError(f"The sheet {title!r} is protected. Ask the owner to unprotect it in Excel first")
    spans = [(str(r), _box(str(r))) for r in sheet.merged_cells.ranges]
    heads = [(t.displayName, _box(t.ref)) for t in sheet.tables.values() if t.headerRowCount != 0]
    blocks = [_box(c.value.ref) for row in sheet.iter_rows() for c in row if _array(c.value) and getattr(c.value, "ref", None)]
    inside = lambda at, box: box[0] <= at[0] <= box[2] and box[1] <= at[1] <= box[3]
    for at in cells:
        for ref, box in spans:
            if inside(at, box) and at != box[:2]:
                raise SheetError(f"{_name(*at)} is part of the merged cell {ref}; use {_name(*box[:2])}")
        if any(inside(at, (b[0], b[1], b[0], b[3])) for _, b in heads):
            raise SheetError(f"{_name(*at)} is a heading of an Excel table; the owner has to rename it in Excel")
        if any(inside(at, box) for box in blocks):
            raise SheetError(f"{_name(*at)} belongs to an array formula, which can only be changed in Excel")


def edit(path: Path, out: Path, spec: dict) -> dict:
    """Write `out`: the workbook at `path` with the asked cells changed. Says what each cell was and is."""
    from openpyxl import load_workbook
    if path.suffix.lower() not in KINDS:
        raise SheetError("sheet_edit changes .xlsx and .xlsm files" + ("; open this .xls in Excel and save it as .xlsx" if path.suffix.lower() == ".xls" else ""))
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED:
                raise SheetError("That workbook is too large")
            files = [(info, archive.read(info)) for info in archive.infolist()]
            main, members = _parts(archive)
        book = load_workbook(path, data_only=False, keep_vba=path.suffix.lower() == ".xlsm")
        kept = load_workbook(path, data_only=True)
    except SheetError:
        raise
    except Exception:  # noqa: BLE001 - openpyxl raises many kinds for a file it cannot read
        raise SheetError("That workbook could not be read; it may be damaged or have a password") from None
    if path.suffix.lower() == ".xlsm" and any(i.filename.endswith("vbaProjectSignature.bin") for i, _ in files):
        raise SheetError("That workbook's macros are signed; change it in Excel")
    asked = _cells(book, path, spec)
    changed: dict[str, dict] = {}
    for title, cells in asked.items():
        if title not in members or not hasattr(book[title], "merged_cells"):
            raise SheetError(f"{title!r} has no cells to change")
        _check(book[title], title, cells)
        changed[title] = {at: _wanted(value, book[title].cell(*at)) for at, value in cells.items()}
    report = [{"cell": _name(*at), **({"sheet": title} if len(book.sheetnames) > 1 else {}), "was": _shown(book[title].cell(*at).value), "now": _shown(value)}
              for title, cells in changed.items() for at, value in sorted(cells.items())]
    formulas, plain, unknown = {}, {}, set()
    for sheet in book.worksheets:
        formulas[sheet.title], plain[sheet.title] = {}, {}
        for row in sheet.iter_rows():
            for cell in row:
                at = (cell.row, cell.column)
                value = changed.get(sheet.title, {}).get(at, cell.value) if at in changed.get(sheet.title, {}) else cell.value
                if _array(value):
                    formulas[sheet.title][at] = "=" + str(getattr(value, "text", "") or "INDIRECT(A1)").lstrip("=")
                    unknown.add((sheet.title, at))
                elif isinstance(value, str) and value.startswith("=") and cell.data_type == "f" or at in changed.get(sheet.title, {}) and isinstance(value, str) and value.startswith("="):
                    formulas[sheet.title][at] = value
                elif value is not None:
                    plain[sheet.title][at] = value
    files_by_name = {info.filename: data for info, data in files}
    pages, unsaved = {}, set()

    def page_of(title):
        if title not in pages:
            pages[title] = _SheetXml(files_by_name[members[title]])
        return pages[title]
    for title, cells in formulas.items():
        for at in cells:
            if at not in changed.get(title, {}) and kept[title].cell(*at).value is None and page_of(title).never_worked_out(at):
                unsaved.add((title, at))
    again = _again(formulas, changed, unsaved)
    results, waiting, written = {}, [], {}
    for title in {*changed, *again}:
        page = page_of(title)
        if any((f := page.formula(at)) is not None and f.get("t") == "shared" for at in changed.get(title, {})):
            page.loosen({at: text for at, text in formulas[title].items() if at not in changed.get(title, {})})
        for at, value in changed.get(title, {}).items():
            page.put(at, value)
        todo = again.get(title, [])
        cells = {_name(*at): value for at, value in plain[title].items()}
        cells |= {_name(*at): value for at, value in changed.get(title, {}).items() if value is not None}
        cells |= {_name(*at): kept[title].cell(*at).value for at in formulas[title]}
        # Dates, yes/no and errors count in Excel in ways not copied here: a formula that reads one is left to Excel.
        cells = {ref: value if value is None or is_number(value) or isinstance(value, str) and value not in _ERRORS else _LEFT_TO_EXCEL for ref, value in cells.items()}
        cells |= {_name(*at): formulas[title][at] for at in todo}
        grid = Grid(cells)
        for at in todo:
            value = None
            if (title, at) not in unknown and "^" not in formulas[title][at]:
                try:
                    value = grid.value(_name(*at))
                    value = value if is_number(value) else None
                except (Unverifiable, OverflowError, ValueError, ZeroDivisionError, RecursionError):
                    value = None
            page.result(at, value)
            if value is None:
                waiting.append(f"{title}!{_name(*at)}")
            elif len(results) < 30:
                results[f"{title}!{_name(*at)}"] = round(value, 6)
        written[members[title]] = page.bytes()
    folder = PurePosixPath(main)
    written[main] = _recalculate_on_opening(files_by_name[main])
    for name, attribute in ((f"{folder.parent}/_rels/{folder.name}.rels", "Target"), ("[Content_Types].xml", "PartName")):
        if b"calcChain" in files_by_name[name]:
            written[name] = _without(files_by_name[name], attribute)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for info, data in files:
            if not info.filename.endswith("calcChain.xml"):
                archive.writestr(info.filename, written.get(info.filename, data))
    _read_back(out, changed)
    return {"changed_cells": len(report), "changes": report[:40], **({"recalculated": results} if results else {}),
            **({"until_opened_in_excel": waiting[:20], "note": "These formulas show #N/A until the file is opened in Excel, which works them out."} if waiting else {})}


def _read_back(out: Path, changed: dict[str, dict]) -> None:
    from openpyxl import load_workbook
    try:
        book = load_workbook(out, data_only=False)
        for title, cells in changed.items():
            for at, value in cells.items():
                cell = book[title].cell(*at)
                found = cell.value
                if is_number(value) and is_number(found):
                    same = abs(float(found) - float(value)) <= 1e-9 * max(1, abs(float(value)))
                else:
                    same = found == value or cell.is_date and is_number(value)
                if not same:
                    raise SheetError(f"{title}!{_name(*at)} did not come out right, so nothing was saved")
    except SheetError:
        raise
    except Exception:  # noqa: BLE001
        raise SheetError("The changed workbook could not be read back, so nothing was saved") from None
