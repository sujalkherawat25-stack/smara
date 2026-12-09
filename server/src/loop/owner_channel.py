"""The one path for every owner-bound message.

- Telegram if the owner linked it (free, no 24h window).
- WhatsApp otherwise. Outside the owner's 24h window a free-form card would be
  dropped by WhatsApp, so with WA_OWNER_TEMPLATE set we hold the card, send one
  approved "N items waiting" template, and re-send held cards when the owner replies.
Builders produce WhatsApp payloads; Telegram gets a translation of the same card.
"""
import asyncio
import logging
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx

from src import chatlog, clock
from src.loop.outbound import record
from src.ops_alert import ops_alert
from src.loop.whatsapp import document_message, owner_approval_card, template_message

log = logging.getLogger(__name__)
WINDOW = timedelta(hours=24)
# Things the owner did not ask for just now: held at night / when the WhatsApp window is closed.
# The channel the owner wrote on, for the agent run that is working now (set by agent_loop). Sends in that run
# answer there unless a caller names a channel.
CURRENT_REPLY_CHANNEL: ContextVar[str | None] = ContextVar("current_reply_channel", default=None)


def effective_reply(explicit: str | None) -> str | None:
    return explicit if explicit is not None else CURRENT_REPLY_CHANNEL.get()


CARD_KINDS = ("owner_reminder_card", "owner_claim_card", "owner_agent_card", "owner_note")


def window_open(tenant, now: datetime) -> bool:
    last = tenant.owner_last_inbound_at
    return bool(last) and now - last < WINDOW


def uses_link(app, tenant, reply_channel: str | None) -> bool:
    """The owner wrote on the shop's WhatsApp link (or it was their last channel): answer on that link, not the
    official number. Only when the link service is configured."""
    if getattr(app.state, "wa_link", None) is None:
        return False
    if reply_channel is not None:
        return reply_channel == "wa_link"
    return tenant.owner_last_channel == "wa_link"


def wa_link_text(payload: dict) -> str:
    """The link sends plain text. Buttons become their titles, so the owner can answer by typing one."""
    if payload.get("type") == "interactive":
        it = payload["interactive"]
        titles = [b["reply"]["title"] for b in it["action"]["buttons"]]
        return f"{it['body']['text']}\n\nReply with one of: {' / '.join(titles)}"[:4000]
    return str((payload.get("text") or {}).get("body", ""))[:4000]


async def _official_send(app, what: str, call):
    """Runs one official WhatsApp call. When Meta refuses it with 401 or 403 the number or token needs attention:
    the Smara team hears about it (at most once an hour), and the error still goes on to the agent run as before."""
    try:
        return await call()
    except httpx.HTTPStatusError as err:
        code = err.response.status_code
        if code in (401, 403):
            await ops_alert(app, f"wa-official-{code}",
                            f"Smara: the official WhatsApp number refused {what} (HTTP {code}). Check the access token "
                            "and the number registration. Owners with Telegram linked still get messages there.")
        raise


def link_on(app) -> bool:
    """The shop's WhatsApp link is switched on (WA_LINK_URL is set)."""
    return getattr(app.state, "wa_link", None) is not None


def pick_channel(app, tenant, now: datetime, reply_channel: str | None = None) -> str:
    """Where an owner-bound message goes. A reply stays on the channel the owner wrote on. Anything else
    (approvals, reminders, files the agent started) follows the owner's last-used channel. If WhatsApp is the
    preferred one but its 24h window is closed and Telegram is linked, Telegram carries it instead of holding it.
    A switched-off WhatsApp link is never picked: its messages go to Telegram when the owner has it linked."""
    tg_ok = bool(getattr(app.state, "tg", None) and tenant.telegram_chat_id)
    link_off = not link_on(app)
    if reply_channel:
        wants_telegram = reply_channel == "telegram" or (reply_channel == "wa_link" and link_off)
        return "telegram" if wants_telegram and tg_ok else "whatsapp"
    last = tenant.owner_last_channel or ("telegram" if tg_ok else "whatsapp")
    if last == "wa_link" and link_off:
        last = "telegram" if tg_ok else "whatsapp"
    if tg_ok and (last == "telegram" or not window_open(tenant, now)):
        return "telegram"
    return "whatsapp"


ANSWER_ID = "ans:"       # a tap on one of these comes back as the owner's typed answer (src/ingest/payload.py)


def answer_card(payload: dict) -> dict:
    """A question with answers to tap, for the official WhatsApp number: up to three short answers as buttons, more or longer
    ones as a list (WhatsApp allows 20 characters on a button, 24 on a list row and 72 under it). The question text keeps the
    numbered answers, so a cut one can still be read in full, and the owner can type instead."""
    options = payload.get("_options") or []
    body = str((payload.get("text") or {}).get("body", ""))
    if len(options) <= 3 and all(len(o) <= 20 for o in options):
        kind, action = "button", {"buttons": [{"type": "reply", "reply": {"id": f"{ANSWER_ID}{i}", "title": o}}
                                              for i, o in enumerate(options, 1)]}
    else:
        rows = [{"id": f"{ANSWER_ID}{i}", "title": o} if len(o) <= 24 else
                {"id": f"{ANSWER_ID}{i}", "title": o[:23].rstrip() + "…", "description": o[:72]} for i, o in enumerate(options[:10], 1)]
        kind, action = "list", {"button": "Tap to choose", "sections": [{"title": "Answers", "rows": rows}]}
    rest = {k: v for k, v in payload.items() if k != "text"}
    return {**rest, "type": "interactive", "interactive": {"type": kind, "body": {"text": body}, "action": action}}


def wa_to_telegram(payload: dict, chat_id: int) -> dict:
    """Telegram gets the same text as WhatsApp, with the marks turned into Telegram's HTML."""
    from src.loop.wa_format import wa_to_html
    if payload.get("type") == "interactive":
        it = payload["interactive"]
        rows = [[{"text": b["reply"]["title"], "callback_data": b["reply"]["id"]}] for b in it["action"]["buttons"]]
        return {"chat_id": chat_id, "text": wa_to_html(it["body"]["text"]), "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": rows}}
    return {"chat_id": chat_id, "text": wa_to_html((payload.get("text") or {}).get("body", "")), "parse_mode": "HTML"}


PART_GAP_S = 0.35        # between the parts of one long answer: keeps them in order and under Telegram's per-chat pace


def parts_of(payload: dict) -> list[dict]:
    """A long message as several chat-sized messages, in order. Text is cut at paragraph breaks; a card with buttons keeps
    its buttons on the last part, whose text fits the card limit. A short message (the usual case) is returned as it is."""
    from src.loop.wa_format import CARD_CHARS, PART_CHARS, split_text
    if payload.get("type") == "interactive":
        body = payload["interactive"]["body"]["text"]
        if len(body) <= CARD_CHARS:
            return [payload]
        head = split_text(body, PART_CHARS, max_parts=6)
        tail = split_text(head.pop(), CARD_CHARS, max_parts=6)
        texts = head + tail[:-1]
        card = {**payload, "interactive": {**payload["interactive"], "body": {"text": tail[-1]}}}
        return [{**payload, "type": "text", "text": {"body": t}, "interactive": None} for t in texts][:4] + [card]
    if payload.get("type") == "text":
        body = (payload.get("text") or {}).get("body", "")
        if len(body) <= PART_CHARS:
            return [payload]
        return [{**payload, "text": {**payload["text"], "body": t}} for t in split_text(body)]
    return [payload]


def _clean(part: dict) -> dict:
    return {k: v for k, v in part.items() if v is not None and not k.startswith("_")}


async def send_to_owner(app, tenant, payload: dict, *, kind: str, obligation_id=None, adjustment_id=None,
                        reply_channel: str | None = None, number_id: str | None = None,
                        agent_session_id=None, requested: bool = False) -> str:
    """Returns the channel used: 'telegram', 'whatsapp', 'wa_link' or 'held'. What was delivered is also kept in the
    conversation log (a held card is logged when it is finally sent). `requested`: the owner asked for this message (their
    own reminder), so quiet hours do not hold it; the WhatsApp 24-hour window still does."""
    channel = await _deliver(app, tenant, payload, kind=kind, obligation_id=obligation_id, adjustment_id=adjustment_id,
                             reply_channel=reply_channel, number_id=number_id, agent_session_id=agent_session_id,
                             requested=requested)
    if channel != "held" and getattr(app.state, "pool", None) is not None:
        await chatlog.record(app.state.pool, tenant.id, channel, "smara", chatlog.text_of(payload), kind=kind,
                             session_id=str(agent_session_id) if agent_session_id else chatlog.CURRENT_SESSION_ID.get())
    return channel


async def _deliver(app, tenant, payload: dict, *, kind: str, obligation_id=None, adjustment_id=None,
                   reply_channel: str | None = None, number_id: str | None = None, agent_session_id=None,
                   requested: bool = False) -> str:
    reply_channel = effective_reply(reply_channel)
    pool, s, now = app.state.pool, app.state.settings, datetime.now(timezone.utc)
    tg = getattr(app.state, "tg", None)
    if reply_channel is None and kind in CARD_KINDS and not requested and clock.is_quiet(s):
        # Quiet hours: nobody gets pinged at night for something they did not ask for. The card waits, and
        # flush_held() delivers it when the shop opens (or the owner writes first). A reminder the owner asked for is not held.
        await record(pool, f"held:{uuid4()}", tenant_id=tenant.id, kind=kind, to_phone=tenant.owner_phone,
                     status="held", obligation_id=obligation_id, adjustment_id=adjustment_id,
                     agent_session_id=agent_session_id, payload=payload if kind == "owner_note" else None)
        return "held"
    options = payload.get("_options")        # answers to tap for a question: Telegram's keyboard, WhatsApp's buttons or list
    parts = [_clean(p) for p in parts_of(payload)]
    if pick_channel(app, tenant, now, reply_channel) == "telegram":
        for i, part in enumerate(parts):
            if i:
                await asyncio.sleep(PART_GAP_S)
            out = wa_to_telegram(part, tenant.telegram_chat_id)
            if options and i == len(parts) - 1 and "reply_markup" not in out:
                out["reply_markup"] = {"keyboard": [[{"text": o}] for o in options], "one_time_keyboard": True,
                                       "resize_keyboard": True, "input_field_placeholder": "Tap one, or type your own answer"}
            await tg.send(out)
        return "telegram"
    if uses_link(app, tenant, reply_channel):
        from src.loop.wa_link import SidecarError, client as link_client
        try:
            for i, part in enumerate(parts):
                if i:
                    await asyncio.sleep(PART_GAP_S)
                msg_id = await link_client(app).send(str(tenant.id), tenant.owner_phone, wa_link_text(part))
                if msg_id:
                    await record(pool, msg_id, tenant_id=tenant.id, kind=kind, to_phone=tenant.owner_phone,
                                 obligation_id=obligation_id, adjustment_id=adjustment_id, agent_session_id=agent_session_id)
        except SidecarError:
            log.warning("owner message not sent on the WhatsApp link; falling back to the official number")
        else:
            return "wa_link"
    if reply_channel is None and s.wa_owner_template and not window_open(tenant, now) \
            and kind in (*CARD_KINDS, "owner_digest"):
        if kind in CARD_KINDS:
            await record(pool, f"held:{uuid4()}", tenant_id=tenant.id, kind=kind, to_phone=tenant.owner_phone,
                         status="held", obligation_id=obligation_id, adjustment_id=adjustment_id,
                         agent_session_id=agent_session_id, payload=payload if kind == "owner_note" else None)
        await nudge(app, tenant)
        return "held"
    if options and payload.get("type") == "text":     # the official number shows them as buttons or a list to tap
        parts = [_clean(p) for p in parts_of(answer_card(payload))]
    for i, part in enumerate(parts):   # owners hear from Smara's own number, never from their shop's
        if i:
            await asyncio.sleep(PART_GAP_S)
        out = {**part, "to": tenant.owner_phone}
        msg_id = await _official_send(app, "a message", lambda out=out: app.state.wa.send(out, number_id=number_id))
        if msg_id:       # WhatsApp can still refuse it later. A note keeps its words, so it can be sent again; cards are rebuilt
            await record(pool, msg_id, tenant_id=tenant.id, kind=kind, to_phone=tenant.owner_phone,
                         obligation_id=obligation_id, adjustment_id=adjustment_id, agent_session_id=agent_session_id,
                         payload=out if kind == "owner_note" else None)
    return "whatsapp"


async def send_document_to_owner(app, tenant, data: bytes, filename: str, mime: str, caption: str,
                                 reply_channel: str | None = None, ref: str | None = None) -> str:
    """Send a file to the owner: Telegram if linked, else WhatsApp (needs the 24h window).
    Returns 'telegram', 'wa_link', 'whatsapp' or 'window_closed'. A sent file is noted in the conversation log."""
    how = await _deliver_document(app, tenant, data, filename, mime, caption, reply_channel)
    if how != "window_closed" and getattr(app.state, "pool", None) is not None:
        await chatlog.record(app.state.pool, tenant.id, how, "smara", f"[sent file: {filename}] {caption}".strip(),
                             kind="owner_document", session_id=chatlog.CURRENT_SESSION_ID.get(), ref=ref)
    return how


async def _deliver_document(app, tenant, data: bytes, filename: str, mime: str, caption: str,
                            reply_channel: str | None = None) -> str:
    reply_channel = effective_reply(reply_channel)
    if uses_link(app, tenant, reply_channel):
        from src.loop.wa_link import SidecarError, client as link_client
        try:
            msg_id = await link_client(app).send_file(str(tenant.id), tenant.owner_phone, filename, mime, caption, data)
        except SidecarError:
            log.warning("file not sent on the WhatsApp link; trying the other channels")
        else:
            if msg_id:
                await record(app.state.pool, msg_id, tenant_id=tenant.id, kind="owner_document", to_phone=tenant.owner_phone)
            return "wa_link"
    if pick_channel(app, tenant, datetime.now(timezone.utc), reply_channel) == "telegram":
        await app.state.tg.send_document(tenant.telegram_chat_id, data, filename, caption)
        return "telegram"
    if not window_open(tenant, datetime.now(timezone.utc)):
        return "window_closed"
    media_id = await _official_send(app, "a file", lambda: app.state.wa.upload_media(data, mime, filename, number_id=None))
    msg_id = await _official_send(app, "a file", lambda: app.state.wa.send(
        document_message(tenant.owner_phone, media_id, filename, caption), number_id=None))
    if msg_id:
        await record(app.state.pool, msg_id, tenant_id=tenant.id, kind="owner_document", to_phone=tenant.owner_phone)
    return "whatsapp"


async def flush_held(app) -> int:
    """When the shop opens, deliver what waited overnight. On WhatsApp with a closed window that is one
    template nudge (the cards follow the moment the owner replies); on Telegram it is the cards themselves."""
    from src import tenants
    s = app.state.settings
    if clock.is_quiet(s):
        return 0
    async with app.state.pool.connection() as conn:
        ids = [str(r["tenant_id"]) for r in await (await conn.execute(
            "SELECT DISTINCT tenant_id FROM outbound_messages WHERE status = 'held'")).fetchall()]
    delivered = 0
    for tid in ids:
        t = await tenants.by_id(app.state.pool, tid)
        if t is None:
            continue
        via = pick_channel(app, t, datetime.now(timezone.utc))
        if via == "telegram":
            delivered += await resend_undelivered(app, t, channel="telegram")
        elif window_open(t, datetime.now(timezone.utc)):
            delivered += await resend_undelivered(app, t, channel="whatsapp")
        elif s.wa_owner_template:
            await nudge(app, t)
    return delivered


async def nudge(app, tenant) -> None:
    """One approved template per closed window: 'You have N items waiting, reply to see them.'"""
    if tenant.owner_nudged_at and (not tenant.owner_last_inbound_at or tenant.owner_nudged_at > tenant.owner_last_inbound_at):
        return
    async with app.state.pool.connection() as conn:
        cur = await conn.execute(
            """SELECT (SELECT count(*) FROM obligations WHERE tenant_id = %(t)s AND state = 'WAITING_OWNER_APPROVAL')
                    + (SELECT count(*) FROM proposed_adjustments a JOIN obligations o ON o.id = a.obligation_id
                        WHERE o.tenant_id = %(t)s AND a.status = 'PENDING') AS n""", {"t": tenant.id})
        n = (await cur.fetchone())["n"]
        await conn.execute("UPDATE tenants SET owner_nudged_at = now() WHERE id = %s", (tenant.id,))
    s = app.state.settings
    await app.state.wa.send(template_message(tenant.owner_phone, s.wa_owner_template, s.wa_reminder_lang, [str(max(n, 1))]),
                            number_id=None)


async def resend_undelivered(app, tenant, channel: str) -> int:
    """Owner is reachable again: re-send held or failed cards that still need a decision."""
    pool = app.state.pool
    async with pool.connection() as conn:
        cur = await conn.execute(
            """UPDATE outbound_messages SET status = 'resent', updated_at = now()
                WHERE tenant_id = %s AND status IN ('held', 'failed') AND kind = ANY(%s)
            RETURNING msg_id, kind, obligation_id, adjustment_id, agent_session_id, payload, error_code, created_at""",
            (tenant.id, list(CARD_KINDS)))
        rows = sorted(await cur.fetchall(), key=lambda r: r["created_at"])
    sent = 0
    for i, r in enumerate(rows):
        try:
            payload = await _rebuild(app, tenant, r)
            if payload:
                await send_to_owner(app, tenant, _marked_late(payload, r), kind=r["kind"], obligation_id=r["obligation_id"],
                                    adjustment_id=r["adjustment_id"], reply_channel=channel,
                                    agent_session_id=r["agent_session_id"])
                sent += 1
        except Exception as err:    # what was not sent is kept, never marked as sent
            log.warning("could not re-send what was waiting for account %s", tenant.id, exc_info=True)
            refused = isinstance(err, httpx.HTTPStatusError) and err.response.status_code in REFUSED_MESSAGE
            async with pool.connection() as conn:
                await conn.execute("UPDATE outbound_messages SET status = %s, updated_at = now() WHERE msg_id = ANY(%s)",
                                   ("failed" if refused else "held",
                                    [r["msg_id"]] if refused else [x["msg_id"] for x in rows[i:]]))
            if not refused:         # the channel is down: this and the rest are tried again by the next pass
                break
    return sent


# The channel refused this one message itself. It waits for their next message instead of being retried every minute,
# and does not hold up the ones behind it.
REFUSED_MESSAGE = (400, 404, 413, 422)


LATE_AFTER = timedelta(hours=1)


def _marked_late(payload: dict, r: dict) -> dict:
    """A note WhatsApp refused earlier says when it was meant to arrive, so a reminder is not read as being for now."""
    if r["kind"] != "owner_note" or not r["error_code"] or payload.get("type") != "text" \
            or datetime.now(timezone.utc) - r["created_at"] < LATE_AFTER:
        return payload
    when = r["created_at"].astimezone(clock.IST).strftime("%d %b, %I:%M %p IST")
    body = f"(Late: this was meant to reach you on {when}, but WhatsApp did not deliver it then.)\n\n{payload['text']['body']}"
    return {**payload, "text": {**payload["text"], "body": body}}


async def _rebuild(app, tenant, r: dict) -> dict | None:
    from src.loop.reminders import draft_reminder, reminder_card
    from src.loop.upi import rupees

    if r["kind"] == "owner_note":
        return r["payload"]
    async with app.state.pool.connection() as conn:
        if r["kind"] == "owner_agent_card":
            cur = await conn.execute("SELECT id, pending FROM agent_sessions WHERE id = %s AND status = 'WAITING_APPROVAL'",
                                     (r["agent_session_id"],))
            sess = await cur.fetchone()
            if not sess:
                return None
            btn = lambda k, t: {"type": "reply", "reply": {"id": f"{k}:{sess['id']}", "title": t}}
            held = sess["pending"]
            hand_off = held.get("name") == "hand_off_to_owner"
            yes, no = held.get("buttons") or (("Done, continue", "Cancel") if hand_off else ("Approve", "Reject"))
            site = held.get("site_choice", held.get("name") == "browser_step")
            return {"messaging_product": "whatsapp", "to": tenant.owner_phone, "type": "interactive", "interactive": {
                "type": "button", "body": {"text": held["card"][:1024]},
                "action": {"buttons": [btn("ag_ok", yes), *([btn("ag_site", "Approve + this site")] if site else []),
                                       btn("ag_no", no)]}}}
        if r["kind"] == "owner_reminder_card":
            cur = await conn.execute(
                """SELECT o.*, p.canonical_name FROM obligations o JOIN parties p ON p.id = o.party_id
                    WHERE o.id = %s AND o.state = 'WAITING_OWNER_APPROVAL'""", (r["obligation_id"],))
            o = await cur.fetchone()
            return reminder_card(tenant.owner_phone, o, draft_reminder(o, tenant.upi, app.state.settings.public_base_url), "",
                                 mode=app.state.settings.reminder_send_mode) if o else None
        cur = await conn.execute(
            """SELECT a.*, o.invoice_ref, p.canonical_name FROM proposed_adjustments a
                 JOIN obligations o ON o.id = a.obligation_id JOIN parties p ON p.id = o.party_id
                WHERE a.id = %s AND a.status = 'PENDING'""", (r["adjustment_id"],))
        a = await cur.fetchone()
    if not a:
        return None
    bits = ([f"new amount {rupees(a['proposed_amount_paise'])}"] if a["proposed_amount_paise"] else []) + \
           ([f"pay by {a['proposed_date']:%d %b}"] if a["proposed_date"] else [])
    return owner_approval_card(tenant.owner_phone, adjustment_id=str(a["id"]), party_name=a["canonical_name"],
                               invoice_ref=a["invoice_ref"], adjustment_type=a["adjustment_type"],
                               evidence=a["raw_evidence_text"], proposal=", ".join(bits))
