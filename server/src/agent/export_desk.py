"""export_desk: the tool behind the export desk (rules and arithmetic in src/agent/exporter.py).

The person's details, invoices and payments live in export_profile / export_invoices / export_receipts. Invoices are numbered
here, in one series per financial year, inside a lock so two at once never get the same number. A payment is matched to its
invoice(s) by code; when more than one answer fits, the person picks. Every report figure comes from exporter.py."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from psycopg.types.json import Jsonb

from src import clock
from src.agent import exporter as X

ACTIONS = ("setup", "invoice", "receipt", "match", "review", "tax", "gstr1", "edf", "edf_filed", "list", "cancel_invoice")
WRITES = frozenset({"setup", "invoice", "receipt", "match", "edf_filed", "cancel_invoice"})
JSON_CODE = """
import json
d = json.load(open('in/_data.json', encoding='utf-8'))
open('out/' + d['name'], 'w', encoding='utf-8').write(json.dumps(d['json'], ensure_ascii=False, separators=(',', ':')))
"""


def _today() -> date:
    return clock.today()


async def _load(conn, tid: str) -> tuple[dict, list[dict], list[dict]]:
    p = await (await conn.execute("SELECT data FROM export_profile WHERE tenant_id = %s", (tid,))).fetchone()
    inv = await (await conn.execute("SELECT data, status FROM export_invoices WHERE tenant_id = %s ORDER BY data->>'date', number",
                                    (tid,))).fetchall()
    rec = await (await conn.execute("SELECT id::text AS id, data FROM export_receipts WHERE tenant_id = %s ORDER BY data->>'date', created_at",
                                    (tid,))).fetchall()
    return ((p or {}).get("data") or {}, [{**r["data"], "status": r["status"]} for r in inv], [{**r["data"], "id": r["id"]} for r in rec])


async def _save_profile(conn, tid: str, profile: dict) -> None:
    await conn.execute("""INSERT INTO export_profile (tenant_id, data) VALUES (%s, %s)
                          ON CONFLICT (tenant_id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()""", (tid, Jsonb(profile)))


async def _send_json(app, ctx, name: str, payload: dict, caption: str) -> dict:
    from src.agent import extras
    try:
        out = await app.state.sandbox.run(JSON_CODE, {"_data.json": json.dumps({"name": name, "json": payload}, ensure_ascii=False).encode("utf-8")},
                                          timeout_s=60)
    except Exception:
        return {"error": "the file could not be made"}
    if not (out.get("job_id") and name in (out.get("outputs") or [])):
        return {"error": "the file could not be made"}
    ref = f"sandbox:{out['job_id']}:{name}"
    sent = await extras.send_file_to_owner(app, ctx, {"file_ref": ref, "caption": caption})
    return {"file_ref": ref, **({"sent": True} if sent.get("sent") or sent.get("queued_until_owner_reachable") else {"error": sent.get("error", "not sent")})}


async def export_desk(app, ctx, args: dict) -> dict:
    action = str(args.get("action") or "review")
    if action not in ACTIONS:
        return {"error": f"action is one of {', '.join(ACTIONS)}"}
    tid = ctx.tenant_id
    today = _today()
    async with app.state.pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('export_desk:' || %s))", (tid,))
            profile, invoices, receipts = await _load(conn, tid)
            if action == "setup":
                return await _setup(conn, tid, profile, args, today)
            if action == "invoice":
                made = await _invoice(conn, tid, profile, invoices, args, today)
            elif action == "receipt":
                return await _receipt(conn, tid, ctx, invoices, receipts, args, today)
            elif action == "match":
                return await _match(conn, tid, invoices, receipts, args)
            elif action == "edf_filed":
                month = X.month_arg(args.get("month"), today)
                profile["edf_filed"] = sorted(set(profile.get("edf_filed") or []) | {month})
                await _save_profile(conn, tid, profile)
                return {"saved": True, "edf_filed": month}
            elif action == "cancel_invoice":
                number = str(args.get("number") or "")
                if not any(i["number"] == number for i in invoices):
                    return {"error": f"no invoice {number!r}; numbers: {[i['number'] for i in invoices][-10:]}"}
                if any(a.get("invoice") == number for r in receipts for a in r.get("allocations") or []):
                    return {"error": "a payment is matched to this invoice: it cannot be cancelled"}
                await conn.execute("UPDATE export_invoices SET status = 'cancelled' WHERE tenant_id = %s AND number = %s", (tid, number))
                return {"cancelled": number, "note": "The number stays used (Rule 46): it is shown as cancelled in GSTR-1 table 13."}
            else:
                made = None
    if action == "invoice":
        return await _deliver_invoice(app, ctx, profile, made) if "record" in made else made
    if action == "review":
        lines = X.open_lines(invoices, receipts)
        return {"needs_you": X.review(profile, invoices, receipts, today), "unpaid": X.unpaid_totals(lines), "invoices": len(lines),
                "payments": len(receipts), "setup_missing": X.missing_setup(profile, today), "checked_rules": f"{', '.join(X.SOURCES)}; as checked on {X.CHECKED}",
                "next": ("Tell the person only what needs them, most urgent first, in a few short lines (nothing when needs_you is empty "
                         "and this is a scheduled check). Quote the dates and amounts as given.")}
    if action == "tax":
        t = X.tax_estimate(profile, receipts, today, args.get("other_receipts") or 0)
        return {**t, "next": "Give the set-aside and safe-to-spend figures as they are, with the basis in one line; it is an estimate and their CA files."}
    if action == "list":
        return await _list(app, ctx, profile, invoices, receipts, args, today)
    if action == "edf":
        return await _edf(app, ctx, profile, invoices, args, today)
    if action == "gstr1":
        return await _gstr1(app, ctx, profile, invoices, args, today)
    return {"error": "unknown action"}


async def _setup(conn, tid: str, profile: dict, args: dict, today: date) -> dict:
    try:
        new, changed = X.apply_setup(profile, args, today)
    except ValueError as e:
        return {"error": str(e)}
    if not changed:
        return {"profile": {k: profile.get(k) for k in X.SETUP_FIELDS if profile.get(k)} | {"luts": profile.get("luts") or []},
                "missing": X.missing_setup(profile, today)}
    await _save_profile(conn, tid, new)
    missing = X.missing_setup(new, today)
    return {"saved": changed, "missing": missing, "next": X.setup_next(missing)}


async def _invoice(conn, tid: str, profile: dict, invoices: list[dict], args: dict, today: date) -> dict:
    day = X.parse_day(args.get("date")) or today
    asks = X.invoice_problems(profile, args)
    if asks:
        return {"cannot_make_yet": asks, "next": "Ask the person for these in ONE message, then call again. Never fill them in yourself."}
    fy = X.fy_of(day)
    number = X.next_number(profile.get("invoice_prefix") or "EXP", fy, [i["number"] for i in invoices])
    if day < today and any(i["date"] > day.isoformat() and i["fy"] == fy for i in invoices):
        return {"error": f"an invoice dated after {day:%d %b %Y} already exists in this series: back-dated invoices break the order Rule 46 "
                         "needs. Ask whether today's date is right."}
    rec = X.invoice_record(profile, args, number, day)
    if str(args.get("rate_source") or "").strip():
        rec["rate_source"] = str(args["rate_source"])[:120]
    await conn.execute("INSERT INTO export_invoices (tenant_id, number, data) VALUES (%s, %s, %s)", (tid, number, Jsonb(rec)))
    return {"record": rec}


async def _deliver_invoice(app, ctx, profile: dict, made: dict) -> dict:
    from src.agent import documents, extras
    rec = made["record"]
    doc = await documents.make_document(app, ctx, {"kind": "custom", "style": "invoice", "title": "Tax Invoice (Export of Services)",
                                                   "subtitle": f"{rec['number']} | {rec['client']}", "blocks": X.invoice_blocks(profile, rec)})
    out = {"invoice": {k: rec[k] for k in ("number", "date", "client", "currency", "amount", "rate", "inr_value", "under_lut", "realise_by")}}
    if "file_ref" not in doc:
        return {**out, "saved": True, "pdf_error": doc.get("error", "the PDF could not be made"),
                "next": "The invoice is saved and numbered; say the PDF failed and offer to try again (export_desk list shows it)."}
    sent = await extras.send_file_to_owner(app, ctx, {"file_ref": doc["file_ref"], "caption": f"Invoice {rec['number']} for {rec['client']}"})
    out["pdf_sent"] = bool(sent.get("sent") or sent.get("queued_until_owner_reachable"))
    out["_new_files"] = [doc["file_ref"]]
    warn = "" if rec["under_lut"] else (f" No LUT is recorded for FY {rec['fy']}: the invoice shows IGST at {rec['gst_rate']}%. If they have an "
                                        "LUT, save its ARN (setup) and make the invoice again after cancelling this one.")
    out["next"] = (f"Tell them invoice {rec['number']} is made (Rs {X.rs(rec['inr_value'])} at Rs {rec['rate']}), the PDF is with them to send "
                   f"to the client, and the payment is due under RBI rules by {date.fromisoformat(rec['realise_by']):%d %b %Y}." + warn)
    return out


async def _receipt(conn, tid: str, ctx, invoices: list[dict], receipts: list[dict], args: dict, today: date) -> dict:
    try:
        rec, asks = X.receipt_record(args, today)
    except ValueError as e:
        return {"error": str(e)}
    if asks:
        return {"cannot_record_yet": asks, "next": "Read them from the FIRA / bank message, or ask; never guess."}
    dedupe = rec.pop("dedupe")
    try:
        placed = X.place_receipt(rec, receipts, str(args.get("same_as") or ""), bool(args.get("separate")))
    except ValueError as e:
        return {"error": str(e)}
    if placed["kind"] == "fill":
        await conn.execute("UPDATE export_receipts SET data = %s WHERE id::text = %s AND tenant_id = %s",
                           (Jsonb(placed["data"]), placed["kept"]["id"], tid))
    if placed["kind"] != "new":
        return X.place_reply(placed, lambda r: r["id"][:8])
    if args.get("separate"):
        dedupe += "|" + rec["date"] + "|" + str(len(receipts))     # told apart by the person: kept as its own payment
    if ctx.trust != "TRUSTED":
        rec["unconfirmed"] = True            # found by a scheduled check: the person sees it marked until they confirm the match
    m = X.match(rec, invoices, receipts)
    rec["allocations"] = m["allocations"]
    if m.get("charges") and Decimal(m["charges"]) > 0:
        rec["charges"] = m["charges"]
    row = await (await conn.execute("""INSERT INTO export_receipts (tenant_id, data, dedupe) VALUES (%s, %s, %s)
                                       ON CONFLICT (tenant_id, dedupe) DO NOTHING RETURNING id::text AS id""",
                                    (tid, Jsonb(rec), dedupe))).fetchone()
    if row is None:
        return {"already_recorded": True, "note": "This payment (same FIRA / reference) is already in the desk; nothing was added."}
    return {"recorded": True, "id": row["id"][:8], **X.receipt_reply(rec, m)}


async def _match(conn, tid: str, invoices: list[dict], receipts: list[dict], args: dict) -> dict:
    rid = str(args.get("receipt_id") or "").strip().lower()
    r = next((x for x in receipts if rid and (x["id"].startswith(rid) or rid in (x.get("fira_no", "").lower(), x.get("bank_ref", "").lower()))), None)
    if r is None:
        return {"error": "receipt_id is the id (or FIRA number) of a recorded payment; export_desk list shows them"}
    numbers = [str(n) for n in (args.get("invoices") or [])]
    chosen = [i for i in invoices if i["number"] in numbers and i.get("status") != "cancelled"]
    if not chosen or len(chosen) != len(numbers):
        return {"error": f"unknown or cancelled invoice among {numbers}"}
    try:
        allocations, left = X.manual_allocations(r, chosen, [x for x in receipts if x["id"] != r["id"]])
    except ValueError as e:
        return {"error": str(e)}
    data = {k: v for k, v in r.items() if k not in ("id", "unconfirmed")}
    data["allocations"] = allocations
    await conn.execute("UPDATE export_receipts SET data = %s WHERE id::text = %s AND tenant_id = %s", (Jsonb(data), r["id"], tid))
    return {"matched": allocations, "left_over": str(left) if left > 0 else "0"}


async def _list(app, ctx, profile: dict, invoices: list[dict], receipts: list[dict], args: dict, today: date) -> dict:
    from src.agent import ca_reports
    pays = [{"id": r["id"][:8], "date": r["date"], "payer": r.get("payer", ""), "currency": r["currency"], "amount": r["amount"],
             "inr": r.get("inr_amount", ""), "fira": r.get("fira_no", ""), "for": ", ".join(a["invoice"] for a in r.get("allocations") or []) or "not matched",
             **({"check": "found by the scheduled check"} if r.get("unconfirmed") else {})} for r in receipts]
    out = {"invoices": X.open_lines(invoices, receipts)[-40:], "payments": pays[-40:]}
    if args.get("binder"):
        fy = str(args.get("fy") or X.fy_of(today))
        sheets = X.binder_sheets(profile, invoices, receipts, fy, today)
        inv_rows, pay_rows = sheets[0][2], sheets[1][2]
        received = X.tax_estimate(profile, receipts, today)["received_so_far"]
        blocks = [{"type": "stats", "items": [{"label": "Invoices", "value": str(len(inv_rows))}, {"label": "Payments", "value": str(len(pay_rows))},
                                               {"label": "Received Rs", "value": X.rs(received)}]},
                  {"type": "table", "columns": [{"label": h} for h in ("Number", "Date", "Client", "Currency", "Amount", "Value Rs", "Open")],
                   "rows": [[r[0], r[1], r[2], r[4], r[5], r[7], r[11]] for r in inv_rows][:60]},
                  {"type": "note", "text": f"Export invoices and foreign payments for FY {fy}, for the CA. Basis: {', '.join(X.SOURCES)}."}]
        sent = await ca_reports.deliver(app, ctx, title=f"Export desk, FY {fy}", subtitle=profile.get("legal_name", ""), blocks=blocks,
                                        xl_name=f"Export_desk_{fy}.xlsx", sheets=sheets, caption=f"Export desk FY {fy} (for the CA)")
        out.update(ca_reports.sent_fields(sent))
    return out


async def _edf(app, ctx, profile: dict, invoices: list[dict], args: dict, today: date) -> dict:
    from src.agent import ca_reports
    month = X.month_arg(args.get("month"), today)
    e = X.edf_rows(profile, invoices, month)
    if not e["rows"]:
        return {"month": month, "rows": 0, "note": "No export invoices in that month: no EDF is needed for it."}
    title = f"Export declaration (EDF) draft, services, {date.fromisoformat(month + '-01'):%B %Y}"
    blocks = [{"type": "keyvalues", "items": [{"label": "Exporter", "value": e["exporter"]["name"]}, {"label": "GSTIN", "value": e["exporter"]["gstin"]},
                                               {"label": "IEC", "value": e["exporter"]["iec"] or "-"}, {"label": "AD bank", "value": e["exporter"]["bank"] or "-"},
                                               {"label": "File with the bank by", "value": date.fromisoformat(e["due_by"]).strftime("%d %b %Y")}]},
              {"type": "table", "columns": [{"label": h} for h in e["header"]], "rows": e["rows"]},
              {"type": "note", "text": "Draft with the details the bank's EDF for services asks for. Your bank's own form decides the layout; "
                                       "copy these into it. Rules: FEMA (Export of Goods and Services) Regulations 2026."}]
    sent = await ca_reports.deliver(app, ctx, title=title, subtitle=e["exporter"]["name"], blocks=blocks, xl_name=f"EDF_{month}.xlsx",
                                    sheets=[("EDF", e["header"], e["rows"])], caption=f"EDF draft {month}")
    return {"month": month, "rows": len(e["rows"]), "due_by": e["due_by"], "missing": e["missing"], **ca_reports.sent_fields(sent),
            "next": "Say the draft is with them, the date to file it with their bank by, and ask for anything in missing. When they say it is "
                    "filed, call export_desk edf_filed for the month."}


async def _gstr1(app, ctx, profile: dict, invoices: list[dict], args: dict, today: date) -> dict:
    from src.agent import actions, ca_reports, register_audit
    month = X.month_arg(args.get("month"), today)
    period = month[5:7] + month[:4]
    sales = []
    if args.get("sales_file_ref"):
        data, _, name = await actions._fetch(app, str(args["sales_file_ref"]), ctx)
        parsed = register_audit.parse_file(name, data, args.get("columns") if isinstance(args.get("columns"), dict) else None)
        if "rows" not in parsed:
            return {**parsed, "next": "Ask the person about the sales register's columns, then call again with columns."}
        sales = register_audit.in_rupees(parsed["rows"])
    gstin = str(args.get("gstin") or profile.get("gstin") or "").upper().replace(" ", "")
    own = gstin == str(profile.get("gstin") or "")       # a CA making a client's file: the desk's own export invoices are not theirs
    r = X.gstr1(gstin, period, invoices if own else [], sales, hsn=str(args.get("hsn") or (profile.get("sac") if own else "") or ""), desc=str(args.get("hsn_description") or ""))
    if r["problems"]:
        return {"problems": r["problems"], "summary": r.get("summary"), "next": "Nothing was made: tell the person what must be fixed first."}
    if not any(k in r["json"] for k in ("exp", "b2b", "b2cl", "b2cs", "cdnr", "cdnur")):
        return {"summary": r["summary"], "note": f"No sales or exports in {r['summary']['period']}: a nil GSTR-1 is filed on the portal itself."}
    name = f"GSTR1_{r['json']['gstin']}_{period}.json"
    s = r["summary"]
    blocks = [{"type": "stats", "items": [{"label": "Exports under LUT (Rs)", "value": X.rs(s["totals"]["exports_under_lut"])},
                                           {"label": "B2B taxable (Rs)", "value": X.rs(s["totals"]["b2b_taxable"])},
                                           {"label": "B2C taxable (Rs)", "value": X.rs(s["totals"]["b2c_taxable"])}]},
              {"type": "keyvalues", "items": [{"label": k.replace("_", " "), "value": str(v)} for k, v in s["counts"].items()] +
                                             [{"label": k.upper(), "value": X.rs(s["totals"][k])} for k in ("igst", "cgst", "sgst")]},
              {"type": "note", "text": f"{name}: on the GST portal open GSTR-1 for {s['period']}, choose 'Prepare offline', upload this file, "
                                       "check the summary there against these figures and then file with your own login. Smara never files."}]
    rep = await ca_reports.deliver(app, ctx, title=f"GSTR-1 file, {s['period']}", subtitle=r["json"]["gstin"], blocks=blocks,
                                   xl_name=f"GSTR1_{period}.xlsx", sheets=[("Summary", ["Item", "Value"], [[k, v] for k, v in {**s["counts"], **s["totals"]}.items()])],
                                   caption=f"GSTR-1 {s['period']}")
    j = await _send_json(app, ctx, name, r["json"], f"GSTR-1 upload file {s['period']}")
    return {"summary": s, "json_file": name, "json_sent": bool(j.get("sent")), **ca_reports.sent_fields(rep),
            **({"_new_files": [j["file_ref"]]} if j.get("file_ref") else {}),
            "next": "Give the totals as they are and how to upload the file (in the PDF note). The person or their CA files with their own login."}
