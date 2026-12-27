"""Finished answers for accountants' work: the tools in gst.py, bank.py and ageing.py compute everything, make the PDF and a full Excel,
send both to the owner, and hand the model a few plain sentences to quote. A model that has to assemble the answer from raw figures
sometimes recomputes it in its own code and gets it wrong (seen: a correct reconciliation ignored, then redone with 17 invoices
missing instead of 14), so the figures arrive already worded and the files arrive already sent.
"""
import hashlib
import json
import logging
import re

from src import clock

# Runs in the sandbox: one sheet per entry of {"sheets": [[title, header, rows]]}; a name that begins with = + - @ is kept as text.
XL_CODE = """
import json
from openpyxl import Workbook
from openpyxl.styles import Font
d = json.load(open('in/_data.json', encoding='utf-8'))
wb = Workbook(); wb.remove(wb.active)
for title, header, rows in d['sheets']:
    ws = wb.create_sheet(title[:31]); ws.append(header)
    for r in rows:
        ws.append(r)
        for c in ws[ws.max_row]:
            if isinstance(c.value, str) and c.value[:1] in '=+-@':
                c.data_type = 's'
    for c in ws[1]:
        c.font = Font(bold=True)
    ws.freeze_panes = 'A2'
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(42, max(10, max(len(str(c.value or '')) for c in col[:300]) + 2))
wb.save('out/' + d['name'])
RESULT = {'name': d['name']}
"""


async def excel_file(app, name: str, sheets: list):
    """(file_ref, name) of a workbook made in the sandbox from [(title, header, rows)], or None (the PDF still goes out)."""
    try:
        out = await app.state.sandbox.run(XL_CODE, {"_data.json": json.dumps({"name": name, "sheets": sheets}, ensure_ascii=False, default=str).encode("utf-8")},
                                          timeout_s=120)
    except Exception:
        return None
    if out.get("job_id") and name in (out.get("outputs") or []):
        return f"sandbox:{out['job_id']}:{name}", name
    return None


SAME_REPORT_WITHIN_H = 24      # the same report asked for again within this many hours points to the files already sent


def fingerprint(title: str, subtitle: str, blocks: list, sheets: list) -> str:
    """What the report says (its title, every figure and row), not when it was made: the same inputs give the same fingerprint."""
    body = json.dumps([title, subtitle, blocks, sheets], sort_keys=True, default=str, ensure_ascii=False)
    return "report:" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:24]


# The report each file was made for, so a file made with send=false and sent later by send_file_to_owner is still known as that
# report. Seen live: gst_reconcile(send=false) made fresh copies of a report sent two minutes earlier, and send_file_to_owner sent
# them again because the new copies had new names in the sandbox.
_MADE_FOR: dict[str, str] = {}
_MADE_KEEP = 2000


def remember_made(file_ref: str, report_ref: str) -> None:
    _MADE_FOR[file_ref] = report_ref
    while len(_MADE_FOR) > _MADE_KEEP:
        _MADE_FOR.pop(next(iter(_MADE_FOR)))


def report_of(file_ref: str) -> str | None:
    return _MADE_FOR.get(file_ref)


_PDF_STAMPS = re.compile(rb"/(?:CreationDate|ModDate)\s*\([^)]*\)|/ID\s*\[[^\]]*\]|<xmp:\w*Date>[^<]*</xmp:\w*Date>")


def content_key(data: bytes, name: str) -> str:
    """What a file holds, without the moment it was made: an Excel/Word file's parts minus its properties (dates, author), a PDF
    minus its creation and modification stamps. The same content made twice gives the same key, whichever tool made it."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    h = hashlib.sha256()
    try:
        if ext in ("xlsx", "docx", "pptx"):
            import io
            import zipfile
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for part in sorted(z.namelist()):
                    if not part.startswith("docProps/"):
                        h.update(part.encode("utf-8") + b"\0" + z.read(part) + b"\0")
            return "content:" + h.hexdigest()[:24]
    except Exception:          # not really a zip: fall back to the bytes
        h = hashlib.sha256()
    h.update(_PDF_STAMPS.sub(b"", data) if ext == "pdf" else data)
    return "content:" + h.hexdigest()[:24]


async def sent_before(app, ctx, *keys: str | None) -> list[dict]:
    """The owner_document lines sent to this owner in the last SAME_REPORT_WITHIN_H hours that carry any of these keys: a report
    ('report:...'), one file of a report ('report:...#pdf'), a file ('sandbox:job:name') or a file's content ('content:...'). A sent
    line's ref holds all the keys of what was sent, separated by spaces."""
    patterns = [f"% {k} %" for k in keys if k]
    if not patterns or getattr(getattr(app, 'state', None), 'pool', None) is None:
        return []
    try:
        async with app.state.pool.connection() as conn:
            return await (await conn.execute(
                """SELECT created_at, content, ref FROM chat_messages WHERE tenant_id = %s AND kind = 'owner_document'
                   AND (' ' || ref || ' ') LIKE ANY(%s)
                   AND created_at > now() - make_interval(hours => %s) ORDER BY created_at""",
                (ctx.tenant_id, patterns, SAME_REPORT_WITHIN_H))).fetchall()
    except Exception:
        logging.getLogger(__name__).warning('could not look up earlier report sends', exc_info=True)
        return []


def sent_name(row: dict) -> str:
    """The file name of a sent line ('[sent file: X] caption' -> X)."""
    return re.sub(r"^\[sent file: ([^\]]+)\].*$", r"\1", str(row.get("content") or ""), flags=re.S)


def excel_of_earlier(rows: list[dict]) -> str | None:
    """The sandbox ref of the Excel among earlier sent lines, so its rows can still be read after an 'already sent'."""
    for row in rows:
        if m := re.search(r"(sandbox:[^\s:]+:\S+\.xlsx)\b", str(row.get("ref") or "")):
            return m.group(1)
    return None


def sent_fields(out: dict) -> dict:
    """The fields every report tool passes on to the model about its files."""
    return {"files_made": out["files"], "files_sent_to_owner": out["sent"], "files_not_sent": out["not_sent"],
            "_new_files": out["_new_files"], "file_refs": out["file_refs"],
            **({"already_sent": out["already_sent"]} if out.get("already_sent") else {}),
            **({"excel_with_every_row": out["excel"]} if out.get("excel") else {})}


async def deliver(app, ctx, *, title: str, subtitle: str, blocks: list, xl_name: str, sheets: list, caption: str, send: bool = True,
                  resend: bool = False) -> dict:
    """Make the PDF and the Excel and (unless send is False) send both to the owner. Returns what was made and what was sent:
    {"files": [...names], "sent": [...names], "not_sent": {name: reason}, "file_refs": {...}, "_new_files": [...]}.
    The same report (same figures) already sent in the last day is not made or sent again: "already_sent" says when, so the
    reply can point to it. Seen live: 'make the BRS as on 31 Oct' right after the BRS sent the owner the same two files twice."""
    from src.agent import documents, extras
    ref = fingerprint(title, subtitle, blocks, sheets)
    sheet_names = [str(s[0])[:31] for s in sheets]
    if send and not resend and (earlier := await sent_before(app, ctx, ref)):
        when = earlier[0]["created_at"].astimezone(clock.IST).strftime("%I:%M %p").lstrip("0")
        xl_ref = excel_of_earlier(earlier)
        return {"files": [], "file_refs": {}, "_new_files": [], "sent": [sent_name(e) for e in earlier], "not_sent": {},
                "already_sent": (f"These exact files (the same figures) were already sent to the owner at {when} today, so they were not "
                                 "sent again. Say they are the files sent at that time and answer from the figures; do not say you sent "
                                 "them now. Only if the owner asks to have them again, call again with resend=true."),
                **({"excel": {"file_ref": xl_ref, "sheets": sheet_names}} if xl_ref else {})}
    made: dict[str, str] = {}
    doc = await documents.make_document(app, ctx, {"kind": "custom", "title": title, "subtitle": subtitle, "blocks": blocks})
    if "file_ref" in doc:
        made[doc["filename"]] = doc["file_ref"]
    xl = await excel_file(app, xl_name, sheets)
    if xl:
        made[xl[1]] = xl[0]
    for file_ref in made.values():
        remember_made(file_ref, ref)
    out = {"files": list(made), "file_refs": made, "_new_files": list(made.values()), "sent": [], "not_sent": {},
           **({"excel": {"file_ref": xl[0], "sheets": sheet_names}} if xl else {})}
    if "file_ref" not in doc:
        out["not_sent"]["report.pdf"] = doc.get("error", "the PDF could not be made")
    if not xl:
        out["not_sent"][xl_name] = "the Excel could not be made"
    if send:
        for name, file_ref in made.items():
            r = await extras.send_file_to_owner(app, ctx, {"file_ref": file_ref, "caption": caption if name == xl_name else f"{caption} (PDF)",
                                                           "resend": resend},
                                                report_ref=ref)
            if r.get("sent") or r.get("queued_until_owner_reachable"):    # a held file goes the moment they reply
                out["sent"].append(name if r.get("sent") else f"{name} (goes out when they next write)")
            else:
                out["not_sent"][name] = r.get("error", "not sent")
    return out


def rs(x: float) -> str:
    """Indian digit grouping, two decimals: 7286766.86 -> 72,86,766.86."""
    neg, x = x < 0, abs(round(x, 2))
    whole, frac = f"{x:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return ("-" if neg else "") + "Rs " + (head + "," if head else "") + tail + "." + frac


RESULT_LIMIT = 5200      # tools.bounded() cuts a tool result at 6000 characters: whatever sits past that is never seen by the model


def every_row_note(excel: dict | None) -> str:
    """How to give the owner a whole list when the result shows only its first rows. Seen live: asked which invoices were missing from
    2B, the reply named 2 of the 14 and said 'the tool showed me the first two'."""
    if excel and excel.get("file_ref"):
        return ("Lists marked _shown are partial. Asked which ones or for the list, never pass those rows off as all: read every row "
                "with query_spreadsheet(file_ref='" + excel["file_ref"] + "', sheet=<one of " + json.dumps(excel.get("sheets") or [], ensure_ascii=False)
                + ">, queries=[{\"list\": true, \"limit\": 200}]) and give them all (a very long list: the count, the rows that matter "
                "most, and that the Excel has every row).")
    return ("Lists marked _shown are partial; the Excel has every row. Asked for the list, say how many there are in all and never "
            "pass the rows shown off as all of them.")


def compact(res: dict, first: tuple, cap: int = 5) -> dict:
    """The tool result in an order and size the model can use: the sentences to quote and the instruction first, then the headline figures,
    then only a few rows of each list (the Excel holds every row, and every_row says how to read them). Anything that would still not fit
    is cut from the lists, never from the front. Keys that start with _ (the files the session may open) are kept as they are."""
    lists = {k: v for k, v in res.items() if isinstance(v, list) and len(v) > 2 and not k.startswith("_") and k not in first}
    out = {k: res[k] for k in first if k in res}
    out["every_row"] = every_row_note(res.get("excel_with_every_row"))   # near the front, so it is never the part cut off
    for k, v in res.items():
        if k not in out and k != "excel_with_every_row":                  # the note carries its file_ref
            out[k] = v[:cap] if k in lists else v

    def mark():
        for k, v in lists.items():
            if len(out[k]) < len(v):
                out[f"{k}_shown"] = f"first {len(out[k])} of {len(v)}"
    mark()
    for size in (2, 1):
        for k in sorted((k for k in lists if len(out[k]) > size), key=lambda k: -len(json.dumps(out[k], default=str))):
            if len(json.dumps(out, default=str, ensure_ascii=False)) <= RESULT_LIMIT:
                break
            out[k] = out[k][:size]
            mark()
    if not any(len(out[k]) < len(v) for k, v in lists.items()):
        del out["every_row"]
    return out
