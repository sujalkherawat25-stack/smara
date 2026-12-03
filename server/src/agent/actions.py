"""File import (T0/T1) and gated actions (T2/T3).

Gated tools run in two halves. `open_gate` validates the concrete arguments
and puts the owner's Approve/Reject card up; the session then suspends.
`execute_approved` runs only after the owner tapped Approve, using the exact
arguments that were frozen in the session when the card was shown.
"""
import json
import mimetypes
import re
from datetime import date, datetime, timedelta, timezone

from src import clock
from src.agent import bookkeeping, gst, reminder_text
from src.agent.policy import BUTTONS, SECRET_FIELD, SessionCtx, target_words
from src.agent.tools import party_in_tenant
from src.bridge.coordinator import submit_debtor_claim
from src.ingest import owner_files
from src.ingest.importer import close_invoices, import_rows, open_refs
from src.ingest.media import MediaError, download_media, read_image
from src import tenants
from src.ingest.media import media_token
from src.ingest.sheet_mapper import SheetRow, map_sheet_detail
from src.loop import wa_link
from src.loop.outbound import record
from src.loop.owner_channel import send_to_owner
from src.loop.whatsapp import from_shop, reminder_params, owner_approval_card, template_message, text_message

WINDOW = timedelta(hours=24)


async def _fetch(app, file_ref: str, ctx: SessionCtx | None = None) -> tuple[bytes, str, str]:
    channel, media_id, filename = (file_ref.split(":", 2) + ["", ""])[:3]
    if channel == "sandbox":
        return app.state.sandbox.read_output(media_id, filename), "application/octet-stream", filename
    if channel == "local":                       # a file the owner sent, kept permanently in the shop's file space (ingest/owner_files.py)
        if ctx is None:
            raise MediaError("this file can only be read inside a conversation")
        data = owner_files.read(app.state.settings.owner_files_dir, ctx.tenant_id, media_id)
        return data, mimetypes.guess_type(filename)[0] or "application/octet-stream", filename
    if channel == "telegram":
        return await app.state.tg.download(media_id), "application/octet-stream", filename
    number_id = ""
    if ctx is not None:                          # a shop on its own number: its own token reads its media
        t = await tenants.by_id(app.state.pool, ctx.tenant_id)
        number_id = (t.wa_phone_number_id or "") if t else ""
    data, mime = await download_media(await media_token(app, number_id), media_id)
    return data, mime, filename


async def tally_rows(app, filename: str, data: bytes, known: dict) -> tuple[list[SheetRow], list[str]]:
    """A Tally Prime XML export's sales invoices. The file is read in the sandbox by the same helper the agent uses
    (it cleans Tally's bad characters), so the XML never gets parsed here."""
    name = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:80] or "daybook.xml"
    code = (f"import smara_helpers as mh\n"
            f"rows = mh.tally_receivables('in/{name}')\n"
            "RESULT = [{'party': r['party'], 'phone': r['phone'], 'invoice': r['invoice'],\n"
            "           'due': r['due_date'].isoformat() if r['due_date'] else None, 'rupees': float(r['amount'])} for r in rows]\n")
    res = await app.state.sandbox.run(code, {name: data})
    if res.get("error") or res.get("exit_code") not in (0, None) or not isinstance(res.get("result"), list):
        return [], [f"could not read the Tally file: {(res.get('error') or res.get('stderr') or 'no sales found')[:200]}"]
    rows, skipped = [], []
    for r in res["result"]:
        phone = re.sub(r"\D", "", str(r.get("phone") or "")) or known.get(r["party"], "")
        if not r.get("due") or not r.get("invoice") or not r.get("rupees"):
            skipped.append(f"{r.get('party')} {r.get('invoice')}: missing invoice, date or amount")
            continue
        rows.append(SheetRow(r["party"], phone, str(r["invoice"]), round(float(r["rupees"]) * 100), date.fromisoformat(r["due"])))
    return rows, skipped


async def inspect_and_import_file(app, ctx: SessionCtx, args: dict) -> dict:
    data, mime, filename = await _fetch(app, args["file_ref"], ctx)
    is_tally = filename.lower().endswith(".xml") and (b"TALLYMESSAGE" in data[:20000].upper() or b"ENVELOPE" in data[:20000].upper())
    if not is_tally and not filename.lower().endswith((".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".txt")):
        if mime.startswith("image/"):
            return {"kind": "image", "ocr": await read_image(app.state.llm, data, mime)}
        return {"error": f"{filename!r} cannot be loaded into the ledger directly (that needs .xlsx, .xls, .csv or a Tally Prime XML export). "
                         "It is still readable: use read_attachment for the text, or run_python to extract what is needed, and "
                         "offer to build a sheet from it."}
    if not is_tally and (refused := gst.not_receivables(filename, data)):      # purchases and supplier bills are not customer dues
        return refused
    async with app.state.pool.connection() as conn:           # customers already on file supply missing mobile numbers
        known = {r["canonical_name"]: r["whatsapp_phone"] for r in await (await conn.execute(
            "SELECT canonical_name, whatsapp_phone FROM parties WHERE tenant_id = %s", (ctx.tenant_id,))).fetchall()}
    sheets: list[dict] = []
    if is_tally:
        rows, skipped = await tally_rows(app, filename, data, known)
    else:
        rows, skipped, sheets = map_sheet_detail(filename, data, known)
    total = sum(r.amount_paise for r in rows)
    preview = {"rows_found": len(rows), "sheet_total_rupees": total / 100, "skipped": skipped[:10],
               **({"sheets_read": sheets} if len(sheets) > 1 else {}),
               "sample": [{"party": r.party, "invoice": r.invoice_ref, "rupees": r.amount_paise / 100,
                           "due": r.due_date.isoformat(), "phone": r.phone} for r in rows[:5]]}
    missing = []
    if rows:   # open invoices the file does not list: reported, never closed without the owner saying so
        listed = {r.invoice_ref for r in rows}
        missing = [o for o in await open_refs(app.state.pool, ctx.tenant_id, None) if o["invoice_ref"] not in listed]
        preview["open_in_smara_not_in_file"] = len(missing)
        preview["not_in_file_sample"] = sorted({o["canonical_name"] for o in missing})[:5]
    if not rows and not is_tally:
        preview["next"] = ("Nothing here looks like money customers owe, so nothing was imported. It is still the owner's sheet: "
                           "use open_spreadsheet to read it (columns, totals, rows) and edit_spreadsheet for any change they ask.")
    if args.get("mode") != "import" or not rows:
        return preview
    result = await import_rows(app.state.pool, ctx.tenant_id, rows, source="TALLY" if is_tally else "SHEET")
    if args.get("close_missing") is True and missing:
        result["closed_missing"] = await close_invoices(app.state.pool, missing)
    async with app.state.pool.connection() as conn:   # read back for the agent to verify
        cur = await conn.execute(
            "SELECT count(*) n, coalesce(sum(amount_paise), 0) s FROM obligations WHERE tenant_id = %s AND invoice_ref = ANY(%s)",
            (ctx.tenant_id, [r.invoice_ref for r in rows]))
        back = await cur.fetchone()
    return {**preview, **result, "ledger_rows_for_these_invoices": back["n"],
            "ledger_total_rupees_for_these_invoices": int(back["s"]) / 100, "totals_match": int(back["s"]) == total}


async def run_python(app, ctx: SessionCtx, args: dict) -> dict:
    inputs = {}
    for ref in args.get("file_refs") or []:
        data, _, filename = await _fetch(app, ref, ctx)
        inputs[filename or "file"] = data
    try:
        timeout = max(10, min(int(args.get("timeout_s") or 60), 300))   # a 500,000-row Excel needs a few minutes
    except (TypeError, ValueError):
        timeout = 60
    res = await app.state.sandbox.run(args["code"], inputs, timeout_s=timeout)
    refs = [f"sandbox:{res['job_id']}:{n}" for n in res.get("outputs") or []] if res.get("job_id") else []
    return {**{k: res.get(k) for k in ("exit_code", "timed_out", "seconds", "stdout", "stderr", "result", "error")
               if res.get(k) not in (None, "")},
            "output_file_refs": refs, "_new_files": refs}


async def _obligation(pool, ctx: SessionCtx, oid) -> dict | None:
    async with pool.connection() as conn:
        cur = await conn.execute(
            """SELECT o.*, p.canonical_name, p.whatsapp_phone, p.last_inbound_at FROM obligations o
                 JOIN parties p ON p.id = o.party_id WHERE o.id::text = %s AND o.tenant_id = %s""", (str(oid), ctx.tenant_id))
        return await cur.fetchone()


def _compute_amount(args: dict, owed: float) -> str | None:
    """The model states what the customer said; the arithmetic is ours. paid_rupees and discount_percent
    set new_amount_rupees (what is still owed) deterministically, overriding any figure the model computed."""
    try:
        if args.get("kind") == "PARTIAL_PAYMENT" and args.get("paid_rupees") is not None:
            paid = float(args["paid_rupees"])
            if not 0 < paid < owed:
                return f"paid_rupees must be above 0 and below the amount owed (Rs {owed:,.2f})"
            args["new_amount_rupees"] = round(owed - paid, 2)
        elif args.get("kind") == "DISCOUNT_CLAIM" and args.get("discount_percent") is not None:
            pct = float(args["discount_percent"])
            if not 0 < pct < 100:
                return "discount_percent must be between 0 and 100"
            args["new_amount_rupees"] = round(owed * (1 - pct / 100), 2)
    except (TypeError, ValueError):
        return "paid_rupees / discount_percent must be numbers"
    return None


async def validate_gated(app, ctx: SessionCtx, name: str, args: dict) -> str | None:
    """Concrete checks before any card is shown. Returns an error for the model, or None."""
    pool = app.state.pool
    if name == "send_whatsapp_message":
        p = await party_in_tenant(pool, ctx.tenant_id, args.get("to"))
        if not p:
            return ("to must be 'owner' or a party_id of this shop: the `id` column of the parties table (query_ledger_sql: "
                    "SELECT id, canonical_name FROM parties ...), not the customer's name or phone number. A supplier, or anyone else "
                    "who is not a saved customer, cannot be messaged: give the owner the text to send from their own WhatsApp. Do not "
                    "save them as a customer or record a sale to get an id.")
        if p.get("opted_out_at"):
            return (f"{p['canonical_name']} replied STOP on {p['opted_out_at']:%d %b} and must not be messaged on WhatsApp. "
                    "Tell the owner; they can call the customer themselves.")
        if not str(args.get("text", "")).strip() or len(str(args["text"])) > 1000:
            return "text must be 1-1000 characters"
        if args.get("obligation_id") and not await _obligation(pool, ctx, args["obligation_id"]):
            return "unknown obligation_id"
        from src import tenants
        t = await tenants.by_id(pool, ctx.tenant_id)
        args["text"] = from_shop(t, str(args["text"]))     # the owner approves exactly what the customer will see
    elif name == "propose_ledger_adjustment":
        o = await _obligation(pool, ctx, args.get("obligation_id"))
        if not o or o["state"] == "PAID":
            return "unknown or already paid obligation_id"
        if args.get("kind") not in ("DISCOUNT_CLAIM", "PARTIAL_PAYMENT", "PROMISE_DATE_CHANGE", "UTR_PROOF"):
            return "kind must be DISCOUNT_CLAIM, PARTIAL_PAYMENT, PROMISE_DATE_CHANGE or UTR_PROOF"
        err = _compute_amount(args, o["amount_paise"] / 100)
        if err:
            return err
        if args["kind"] in ("DISCOUNT_CLAIM", "PARTIAL_PAYMENT") and args.get("new_amount_rupees") is None:
            return "give paid_rupees (part-payment), discount_percent, or new_amount_rupees (the new total owed)"
        if ctx.trust == "UNTRUSTED" and str(o["party_id"]) != ctx.party_id:
            return "a counterparty may only propose changes to its own invoices"
        amt = args.get("new_amount_rupees")
        if amt is not None and not (0 < float(amt) * 100 < o["amount_paise"]):
            return "new_amount_rupees must be positive and below the amount owed"
        if args.get("new_due_date"):
            try:
                if date.fromisoformat(args["new_due_date"]) < clock.today():
                    return "new_due_date is in the past"
            except ValueError:
                return "new_due_date must be YYYY-MM-DD"
    elif name in ("record_sale", "record_payment"):
        plan, err = await (bookkeeping.plan_sale if name == "record_sale" else bookkeeping.plan_payment)(pool, ctx.tenant_id, args)
        if err:
            return err
        args["_plan"] = plan                     # overwrites anything the model sent: the card and the write use only this
    elif name == "cancel_followup":
        args.pop("_what", None)                  # only ever filled in here, from the database
        try:
            async with pool.connection() as conn:
                row = await (await conn.execute(
                    "SELECT run_at, payload FROM agent_tasks WHERE id::text = %s AND tenant_id = %s AND status = 'PENDING'",
                    (str(args.get("task_id")), ctx.tenant_id))).fetchone()
        except Exception:
            row = None
        if not row:
            return "no pending reminder with that task_id: call list_followups and use a task_id from it"
        p = row["payload"] or {}
        args["_what"] = {"text": reminder_text.for_reader(p.get("instruction") or p.get("text") or p.get("owner_said"))[:400],
                         "when": row["run_at"].astimezone(clock.IST).strftime("%d %b %Y, %I:%M %p"),
                         "repeats": (p.get("recur") or {}).get("every", "")}
    elif name == "delete_skill":
        args.pop("_what", None)
        async with pool.connection() as conn:
            row = await (await conn.execute("SELECT description FROM owner_skills WHERE tenant_id = %s AND name = %s",
                                            (ctx.tenant_id, str(args.get("name", "")).strip()))).fetchone()
        if not row:
            return "no saved skill with that name; the owner's skills are listed in your instructions"
        args["_what"] = {"description": row["description"]}
    elif name == "inspect_and_import_file":      # import that also closes the open invoices missing from the file
        args.pop("_what", None)
        preview = await inspect_and_import_file(app, ctx, {**args, "mode": "inspect"})
        if preview.get("error"):
            return preview["error"]
        n = int(preview.get("open_in_smara_not_in_file") or 0)
        if not n:
            return "no open invoice is missing from this file, so nothing would be closed: import it without close_missing"
        args["_what"] = {"count": n, "sample": list(preview.get("not_in_file_sample") or [])[:5],
                         "file": str(args.get("file_ref", "")).split(":", 2)[-1]}
    elif name == "browser_step" and not app.state.browsers.alive(ctx.id):
        return "no open page: call browser_step with action=navigate first"
    elif name == "browser_step" and args.get("action") == "fill" and SECRET_FIELD.search(
            f"{target_words(args, ctx)} {args.get('value', '')}"):
        return ("I never type passwords, OTPs, PINs or card details. Stop here and ask the owner to enter that "
                "step themselves, or use an official API instead")
    return None


async def open_gate(app, ctx: SessionCtx, tenant, name: str, args: dict, card: str, language: str = "") -> dict:
    """Show the owner the card; returns what must be stored as the session's pending call."""
    if name == "propose_ledger_adjustment":   # reuse the ledger's own PENDING row and Approve/Reject path
        o = await _obligation(app.state.pool, ctx, args["obligation_id"])
        amt = args.get("new_amount_rupees")
        adj_id, _ = await submit_debtor_claim(
            app.state.pool, tenant_id=ctx.tenant_id, party_id=str(o["party_id"]), obligation_id=str(o["id"]),
            wamid=f"agent-{ctx.id}-{ctx.call_id}", adjustment_type=args["kind"],
            evidence_text=str(args.get("evidence") or card)[:2000],
            proposed_amount_paise=round(float(amt) * 100) if amt is not None else None,
            proposed_date=date.fromisoformat(args["new_due_date"]) if args.get("new_due_date") else None)
        async with app.state.pool.connection() as conn:
            await conn.execute("UPDATE proposed_adjustments SET owner_notified_at = now() WHERE id = %s", (adj_id,))
        await send_to_owner(app, tenant, owner_approval_card(
            tenant.owner_phone, adjustment_id=adj_id, party_name=o["canonical_name"], invoice_ref=o["invoice_ref"],
            adjustment_type=args["kind"], evidence=str(args.get("evidence") or ""), proposal=card),
            kind="owner_claim_card", adjustment_id=adj_id)
        return {"adjustment_id": adj_id}
    who = ""
    if name == "send_whatsapp_message":
        p = await party_in_tenant(app.state.pool, ctx.tenant_id, args["to"])
        if app.state.settings.reminder_send_mode == "own" or not p["whatsapp_phone"]:
            # Smara does not message the customer: the approved text comes back to the owner to send themselves
            card = f"Message for {p['canonical_name']}, ready for you to send:\n\n\"{str(args.get('text', ''))[:700]}\""
            who = ("After you approve, I give you a WhatsApp link with this text and you send it from your own number. "
                   "I do not message them myself.\n\n")
        else:
            who = f"To: {p['canonical_name']} (+{p['whatsapp_phone']})\n"
    btn = lambda k, t: {"type": "reply", "reply": {"id": f"{k}:{ctx.id}", "title": t}}
    # "allow this site" only means something on the owner's own PC: a server browser step that still asks is one that sends
    site_choice = name == "browser_step" and ctx.on_device
    titles = BUTTONS.get(language, BUTTONS["english"]) if name == "browser_step" else \
        ("Done, continue", "Cancel") if name == "hand_off_to_owner" else ("Approve", "Reject")
    await send_to_owner(app, tenant, {
        "messaging_product": "whatsapp", "to": tenant.owner_phone, "type": "interactive", "interactive": {
            "type": "button", "body": {"text": (who + card)[:1024]},
            "action": {"buttons": [btn("ag_ok", titles[0]),
                                   *([btn("ag_site", "Approve + this site")] if site_choice else []),
                                   btn("ag_no", titles[1])]}}},
        kind="owner_agent_card", agent_session_id=ctx.id)
    return {"card": (who + card)[:1024], "buttons": list(titles), "site_choice": site_choice}


async def execute_approved(app, ctx: SessionCtx, tenant, name: str, args: dict) -> dict:
    if name == "browser_step":
        return await app.state.browsers.step(ctx.id, args, tenant_id=ctx.tenant_id)
    if name == "pc_files":
        from src.agent import pc
        return await pc.pc_files(app, ctx, args)
    if name == "hand_off_to_owner":
        page = await app.state.browsers.step(ctx.id, {"action": "read"}, tenant_id=ctx.tenant_id) if app.state.browsers.alive(ctx.id) else {}
        return {"owner_done": True, "note": "The owner says they finished their part. Check the page below and continue.", **page}
    if name == "cancel_followup":
        from src.agent import extras
        return await extras.cancel_followup(app, ctx, args)
    if name == "delete_skill":
        from src.agent import skills
        return await skills.delete_skill(app, ctx, args)
    if name == "inspect_and_import_file":
        return await inspect_and_import_file(app, ctx, args)
    if name in ("record_sale", "record_payment"):
        plan = args.get("_plan")
        if not isinstance(plan, dict):
            return {"error": "nothing was recorded: the request lost its details; ask the owner again"}
        try:
            return await (bookkeeping.apply_sale if name == "record_sale" else bookkeeping.apply_payment)(
                app.state.pool, ctx.tenant_id, plan)
        except bookkeeping.LedgerChanged as e:
            return {"error": f"nothing was recorded: {e}. Look at the ledger again and ask the owner."}
    if name != "send_whatsapp_message":
        return {"error": f"{name} cannot be executed here"}
    s = app.state.settings
    if clock.is_quiet(s):
        # The owner approved this exact text, but customers are not messaged at night: send it when the shop opens.
        at = clock.next_open(s)
        p = await party_in_tenant(app.state.pool, ctx.tenant_id, args["to"])
        async with app.state.pool.connection() as conn:
            await conn.execute(
                """INSERT INTO agent_tasks (tenant_id, run_at, kind, payload, created_by_session)
                   VALUES (%s, %s, 'send_message', %s, %s)""",
                (ctx.tenant_id, at, json.dumps({**args, "label": p["canonical_name"]}), ctx.id))
        return {"sent": False, "deferred": True, "will_send_at_ist": at.strftime("%Y-%m-%d %H:%M"),
                "note": "Approved. It is quiet hours, so it will be sent automatically when the shop opens."}
    return await deliver_message(app, ctx, tenant, args)


async def deliver_message(app, ctx: SessionCtx, tenant, args: dict) -> dict:
    """Send an owner-approved message to a customer: free text inside the 24h window, the approved template outside it."""
    pool, s, now = app.state.pool, app.state.settings, datetime.now(timezone.utc)
    p = await party_in_tenant(pool, ctx.tenant_id, args["to"])
    if p and p.get("opted_out_at"):              # they said STOP after the owner approved: never send
        return {"sent": False, "error": f"{p['canonical_name']} has opted out of WhatsApp messages (STOP)"}
    o = await _obligation(pool, ctx, args["obligation_id"]) if args.get("obligation_id") else None
    if p and (s.reminder_send_mode == "own" or not p["whatsapp_phone"]):   # no number: the owner copies the text
        # Own-WhatsApp mode: the owner sends the approved text from their own number. Smara messages the customer nothing.
        from src.loop.whatsapp import own_whatsapp_link
        link = own_whatsapp_link(p["whatsapp_phone"], str(args["text"]))
        if p["whatsapp_phone"]:
            await send_to_owner(app, tenant, text_message(tenant.owner_phone,
                                f"{p['canonical_name']} ko apne WhatsApp se bhejiye (message pehle se likha hai, bas Send dabaiye):\n{link}"),
                                kind="owner_text")
            note = "The owner was sent a WhatsApp link with this text; they send it from their own number."
        else:
            await send_to_owner(app, tenant, text_message(tenant.owner_phone,
                                f"{p['canonical_name']} ka WhatsApp number saved nahi hai. Ye message copy karke bhejiye:\n\n{args['text']}"),
                                kind="owner_text")
            note = "No WhatsApp number is saved for this customer; the owner was sent the text to copy."
        if o and o["state"] == "WAITING_OWNER_APPROVAL":
            await _transition(pool, o["id"], "WAITING_OWNER_APPROVAL", "DISPATCHED", now + timedelta(days=3), 1)
        return {"sent": False, "via": "owner_own_whatsapp", "own_link": True, "note": note}
    if await wa_link.uses_link(pool, ctx.tenant_id, app=app):   # the shop's own SIM: the approved text, once (no 24h window)
        try:
            msg_id = await wa_link.send_text(app, tenant, p["whatsapp_phone"], from_shop(tenant, str(args["text"])),
                                             purpose=wa_link.PROACTIVE, kind="debtor_reminder" if o else "customer_text",
                                             obligation_id=o["id"] if o else None)
        except wa_link.SendBlocked as e:
            return {"sent": False, "error": f"not sent: {e.reason}"}
        via = "text (the shop's own WhatsApp link)"
    else:
        in_window = p["last_inbound_at"] and now - p["last_inbound_at"] < WINDOW
        if in_window:
            payload, via = text_message(p["whatsapp_phone"], from_shop(tenant, str(args["text"]))), "text"
        elif o and s.wa_reminder_template:
            payload, via = template_message(p["whatsapp_phone"], s.wa_reminder_template, s.wa_reminder_lang,
                                            reminder_params(s, {**o, "canonical_name": p["canonical_name"]}, tenant)), \
                "approved template (outside 24h window)"
        else:
            return {"sent": False, "error": "the customer has not messaged in 24 hours; WhatsApp only allows an "
                                            "approved template, and none is configured for this case"}
        msg_id = await app.state.wa.send(payload, number_id=tenant.wa_phone_number_id)
    if msg_id:
        await record(pool, msg_id, tenant_id=ctx.tenant_id, kind="debtor_reminder" if o else "customer_text",
                     to_phone=p["whatsapp_phone"], obligation_id=o["id"] if o else None)
    if o and o["state"] == "WAITING_OWNER_APPROVAL":
        await _transition(pool, o["id"], "WAITING_OWNER_APPROVAL", "DISPATCHED", now + timedelta(days=3), 1)
    return {"sent": True, "via": via, "message_id": msg_id}


async def on_rejected(app, ctx: SessionCtx, name: str, args: dict) -> None:
    """Owner said no to a reminder for a due invoice: snooze it rather than re-asking every minute."""
    if name == "send_whatsapp_message" and args.get("obligation_id"):
        o = await _obligation(app.state.pool, ctx, args["obligation_id"])
        if o and o["state"] == "WAITING_OWNER_APPROVAL":
            await _transition(app.state.pool, o["id"], "WAITING_OWNER_APPROVAL", "SNOOZED",
                              datetime.now(timezone.utc) + timedelta(days=3), 0)


async def _transition(pool, oid, frm: str, to: str, followup, attempts: int) -> None:
    async with pool.connection() as conn:
        async with conn.transaction():
            cur = await conn.execute(
                """UPDATE obligations SET state = %s, next_followup_at = %s, attempt_count = attempt_count + %s
                    WHERE id = %s AND state = %s RETURNING id""", (to, followup, attempts, oid, frm))
            if await cur.fetchone():
                await conn.execute("INSERT INTO obligation_events (obligation_id, from_state, to_state, actor) "
                                   "VALUES (%s, %s, %s, 'OWNER')", (oid, frm, to))
