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
from src.phone import channel as phone
from src.phone.channel import can_wake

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


def pick_channel(app, tenant, now: datetime, reply_channel: str | None = None) -> str:
    """Where an owner-bound message goes. A reply stays on the channel the owner wrote on. Anything else
    (approvals, reminders, files the agent started) follows the owner's last-used channel. If WhatsApp is the
    preferred one but its 24h window is closed and Telegram is linked, Telegram carries it instead of holding it.
    The Smara app (src/phone) gets every answer to what was written there. Something Smara starts goes there only when the
    phone can be woken: a reminder that waits until the app is opened would be late. It is also the last resort when nothing
    else can carry the message.
    """
    tg_ok = bool(getattr(app.state, "tg", None) and tenant.telegram_chat_id)
    app_ok = bool(getattr(tenant, "app_linked", False))
    if reply_channel == "app" and app_ok:
        return "app"
    if reply_channel and reply_channel != "app":
        wants_telegram = reply_channel == "telegram"
        return "telegram" if wants_telegram and tg_ok else "whatsapp"
    last = tenant.owner_last_channel or ("telegram" if tg_ok else "whatsapp")
    if app_ok and can_wake(app, tenant) and (last == "app" or (not tg_ok and not window_open(tenant, now))):
        return "app"
    if tg_ok and (last in ("telegram", "app") or not window_open(tenant, now)):
        return "telegram"
    if app_ok and not window_open(tenant, now) and not getattr(app.state.settings, "wa_owner_template", ""):
        return "app"
    return "whatsapp"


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


CHOICE_PREFIX = "opt:"


def choice_list(part: dict, options: list[str]) -> dict:
    """A question's answers as a WhatsApp list to tap. 12 Dec: three numbered options were answered "Yes", and Smara had to guess
    which one. A tap sends the option itself (its words ride in the row id), read back as the owner's own words."""
    from src.loop.wa_format import CARD_CHARS
    body = part["text"]["body"]
    if len(body) > CARD_CHARS:
        return part
    rows = [{"id": (CHOICE_PREFIX + o)[:200], "title": f"Option {o.split('.', 1)[0].strip()}"[:24] if o[:1].isdigit() else o[:24],
             "description": (o.split(".", 1)[1].strip() if o[:1].isdigit() and "." in o else o)[:72]} for o in options[:10]]
    return {"messaging_product": "whatsapp", "to": part.get("to"), "type": "interactive", "interactive": {
        "type": "list", "body": {"text": body}, "action": {"button": "Choose", "sections": [{"title": "Answers", "rows": rows}]}}}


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
                        agent_session_id=None, requested: bool = False, resend: dict | None = None) -> str:
    """Returns the channel used: 'telegram', 'whatsapp', 'app' or 'held'. What was delivered is also kept in the
    conversation log (a held card is logged when it is finally sent). `requested`: the owner asked for this message (their
    own reminder), so quiet hours do not hold it; the WhatsApp 24-hour window still does."""
    channel = await _deliver(app, tenant, payload, kind=kind, obligation_id=obligation_id, adjustment_id=adjustment_id,
                             reply_channel=reply_channel, number_id=number_id, agent_session_id=agent_session_id,
                             requested=requested, resend=resend)
    if channel not in ("held", "app") and resend is None and getattr(app.state, "pool", None) is not None:
        # A message sent again is already in the conversation log from the first time: it is not logged once per try.
        await chatlog.record(app.state.pool, tenant.id, channel, "smara", chatlog.text_of(payload), kind=kind,
                             session_id=str(agent_session_id) if agent_session_id else chatlog.CURRENT_SESSION_ID.get(),
                             buttons=chatlog.buttons_of(payload))
    return channel


async def _deliver(app, tenant, payload: dict, *, kind: str, obligation_id=None, adjustment_id=None,
                   reply_channel: str | None = None, number_id: str | None = None, agent_session_id=None,
                   requested: bool = False, resend: dict | None = None) -> str:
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
    options = payload.get("_options")        # answer buttons for a question (Telegram); WhatsApp gets them numbered in the text
    parts = [_clean(p) for p in parts_of(payload)]
    via = pick_channel(app, tenant, now, reply_channel)
    if via == "app":                         # one message, however long: the app has no size limit
        if resend is None:                  # a refused message sent again is already in the log, and so in the app
            await phone.say(app, tenant, payload, kind=kind,
                            session_id=str(agent_session_id) if agent_session_id else chatlog.CURRENT_SESSION_ID.get())
        return "app"
    if via == "telegram":
        for i, part in enumerate(parts):
            if i:
                await asyncio.sleep(PART_GAP_S)
            out = wa_to_telegram(part, tenant.telegram_chat_id)
            if options and i == len(parts) - 1 and "reply_markup" not in out:
                out["reply_markup"] = {"keyboard": [[{"text": o}] for o in options], "one_time_keyboard": True,
                                       "resize_keyboard": True, "input_field_placeholder": "Tap one, or type your own answer"}
            await tg.send(out)
        return "telegram"
    if reply_channel is None and s.wa_owner_template and not window_open(tenant, now) \
            and kind in (*CARD_KINDS, "owner_digest"):
        if kind in CARD_KINDS:
            await record(pool, f"held:{uuid4()}", tenant_id=tenant.id, kind=kind, to_phone=tenant.owner_phone,
                         status="held", obligation_id=obligation_id, adjustment_id=adjustment_id,
                         agent_session_id=agent_session_id, payload=payload if kind == "owner_note" else None)
        await nudge(app, tenant)
        return "held"
    if options and parts and parts[-1].get("type") == "text":   # WhatsApp: the choices as a tap list, not numbers to type back
        parts[-1] = choice_list(parts[-1], options)
    for i, part in enumerate(parts):   # owners hear from Smara's own number, never from their shop's
        if i:
            await asyncio.sleep(PART_GAP_S)
        out = {**part, "to": tenant.owner_phone}
        msg_id = await _official_send(app, "a message", lambda out=out: app.state.wa.send(out, number_id=number_id))
        if msg_id:       # WhatsApp can still refuse it later. A note keeps its words, so it can be sent again; cards are rebuilt
            await record(pool, msg_id, tenant_id=tenant.id, kind=kind, to_phone=tenant.owner_phone,
                         obligation_id=obligation_id, adjustment_id=adjustment_id, agent_session_id=agent_session_id,
                         payload=({**out, "_resend": resend} if resend else out)
                         if kind in ("owner_note", "owner_text") else None)   # kept so a refused reply can go again
    return "whatsapp"


HELD_FILE_DAYS = 7


async def send_document_to_owner(app, tenant, data: bytes, filename: str, mime: str, caption: str,
                                 reply_channel: str | None = None, ref: str | None = None, hold: bool = False) -> str:
    """Send a file to the owner: Telegram if linked, else WhatsApp (needs the 24h window).
    Returns 'telegram', 'whatsapp', 'app' or 'window_closed'. A sent file is noted in the conversation log.
    `hold`: when WhatsApp's window is closed, keep the file and send it the moment the owner replies ('held'), with the one
    template nudge, as a held note is. Seen live, 27 Dec 2026: a daily news PDF was made, refused for the closed window, and
    lost; the owner replied 15 minutes later and got only a note asking them to write."""
    how = await _deliver_document(app, tenant, data, filename, mime, caption, reply_channel, ref)
    if how == "window_closed" and hold and app.state.settings.wa_owner_template:
        msg_id = f"held:{uuid4()}"
        async with app.state.pool.connection() as conn:
            await conn.execute("DELETE FROM held_files WHERE created_at < now() - make_interval(days => %s)", (HELD_FILE_DAYS,))
            await conn.execute("INSERT INTO held_files (msg_id, tenant_id, data, filename, mime, caption, ref) "
                               "VALUES (%s, %s, %s, %s, %s, %s, %s)", (msg_id, tenant.id, data, filename, mime, caption, ref))
        await record(app.state.pool, msg_id, tenant_id=tenant.id, kind="owner_document", to_phone=tenant.owner_phone,
                     status="held", payload={"file": filename})
        await nudge(app, tenant)
        return "held"
    if how not in ("window_closed", "app") and getattr(app.state, "pool", None) is not None:
        await chatlog.record(app.state.pool, tenant.id, how, "smara", f"[sent file: {filename}] {caption}".strip(),
                             kind="owner_document", session_id=chatlog.CURRENT_SESSION_ID.get(), ref=ref)
    return how


async def _deliver_document(app, tenant, data: bytes, filename: str, mime: str, caption: str,
                            reply_channel: str | None = None, ref: str | None = None) -> str:
    reply_channel = effective_reply(reply_channel)
    via = pick_channel(app, tenant, datetime.now(timezone.utc), reply_channel)
    if via == "app":
        await phone.send_file(app, tenant, data, filename, mime, caption, session_id=chatlog.CURRENT_SESSION_ID.get(), ref=ref)
        return "app"
    if via == "telegram":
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
        if via in ("telegram", "app"):
            delivered += await resend_undelivered(app, t, channel=via)
        elif window_open(t, datetime.now(timezone.utc)):
            delivered += await resend_undelivered(app, t, channel="whatsapp")
        elif s.wa_owner_template:
            await nudge(app, t)
    return delivered


# What a held card is, in the words that fill the one approved template ("Update on something you asked Smara to do: {{1}}.")
_HELD_WORDS = {"owner_reminder_card": "a payment reminder waiting for your OK",
               "owner_claim_card": "a payment someone says they made, for you to check",
               "owner_agent_card": "a step waiting for your OK",
               "owner_note": "a message from Smara",
               "owner_document": "a file from Smara"}
TEMPLATE_TEXT_MAX = 120


def template_text(text: str, limit: int = TEMPLATE_TEXT_MAX) -> str:
    """One line WhatsApp accepts as a template value: no new lines or tabs, no long runs of spaces, kept short."""
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip(" ,.;:") + "…"


def _said(payload) -> str:
    if not isinstance(payload, dict):
        return ""
    if payload.get("file"):              # a held file is named by its file name
        return f"your file {payload['file']}"
    return (payload.get("text") or {}).get("body") or ((payload.get("interactive") or {}).get("body") or {}).get("text") or ""


async def waiting_summary(pool, tenant_id) -> str:
    """Names what is waiting, newest first: the words of a held note (a reminder the owner set reads as itself),
    else what kind of card it is, and how many more are behind it."""
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT kind, payload FROM outbound_messages WHERE tenant_id = %s AND status = 'held'
                ORDER BY created_at DESC LIMIT 20""", (tenant_id,))).fetchall()
        total = (await (await conn.execute(
            "SELECT count(*) AS n FROM outbound_messages WHERE tenant_id = %s AND status = 'held'", (tenant_id,))).fetchone())["n"]
    if not rows:
        return "an update waiting for you"
    first = rows[0]
    words = template_text(_said(first["payload"]), 90) or _HELD_WORDS.get(first["kind"], "an update waiting for you")
    return template_text(words + (f" (and {total - 1} more)" if total > 1 else ""))


async def nudge(app, tenant) -> None:
    """One approved template per closed window, naming what waits: "Update on something you asked Smara to do: <what>.
    Reply to this message to see it." The held messages follow the moment the owner replies."""
    if tenant.owner_nudged_at and (not tenant.owner_last_inbound_at or tenant.owner_nudged_at > tenant.owner_last_inbound_at):
        return
    what = await waiting_summary(app.state.pool, tenant.id)
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE tenants SET owner_nudged_at = now() WHERE id = %s", (tenant.id,))
    s = app.state.settings
    await app.state.wa.send(template_message(tenant.owner_phone, s.wa_owner_template, s.wa_reminder_lang, [what]),
                            number_id=None)


async def resend_undelivered(app, tenant, channel: str, only: list[str] | None = None, kinds: tuple = ()) -> int:
    """Owner is reachable again: re-send held or failed cards that still need a decision, and replies WhatsApp refused
    (their words are kept). `only`: just these messages (one probe while WhatsApp may still be refusing)."""
    pool = app.state.pool
    async with pool.connection() as conn:
        cur = await conn.execute(
            """UPDATE outbound_messages SET status = 'resent', updated_at = now()
                WHERE tenant_id = %s AND kind = ANY(%s) AND (%s::text[] IS NULL OR msg_id = ANY(%s::text[]))
                  AND (status = 'held' OR (status = 'failed' AND (kind <> 'owner_text' OR
                       (payload IS NOT NULL AND COALESCE((payload->'_resend'->>'first_at')::timestamptz, created_at) > now() - interval '48 hours'))))
            RETURNING msg_id, kind, obligation_id, adjustment_id, agent_session_id, payload, error_code, created_at""",
            (tenant.id, list(kinds or (*CARD_KINDS, "owner_text", "owner_document")), only, only))
        rows = sorted(await cur.fetchall(), key=lambda r: r["created_at"])
    sent = 0
    for i, r in enumerate(rows):
        try:
            if r["kind"] == "owner_document":
                sent += await _send_held_file(app, tenant, r["msg_id"], channel)
                continue
            payload = await _rebuild(app, tenant, r)
            if payload:
                first = first_sent(r)
                await send_to_owner(app, tenant, _marked_late(payload, {**r, "created_at": first}), kind=r["kind"],
                                    obligation_id=r["obligation_id"], adjustment_id=r["adjustment_id"], reply_channel=channel,
                                    agent_session_id=r["agent_session_id"],
                                    resend={"first_at": first.isoformat(), "tries": tries(r) + 1} if r["error_code"] else None)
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


async def _send_held_file(app, tenant, msg_id: str, channel: str) -> int:
    """A file kept while WhatsApp's window was closed goes out now, and is then removed. One that has expired is skipped."""
    async with app.state.pool.connection() as conn:
        f = await (await conn.execute("SELECT * FROM held_files WHERE msg_id = %s", (msg_id,))).fetchone()
    if not f:
        return 0
    how = await send_document_to_owner(app, tenant, bytes(f["data"]), f["filename"], f["mime"], f["caption"],
                                       reply_channel=channel, ref=f["ref"])
    if how == "window_closed":
        raise RuntimeError("the WhatsApp window is still closed")     # kept, and tried again with the rest
    async with app.state.pool.connection() as conn:
        await conn.execute("DELETE FROM held_files WHERE msg_id = %s", (msg_id,))
    return 1


# The channel refused this one message itself. It waits for their next message instead of being retried every minute,
# and does not hold up the ones behind it.
REFUSED_MESSAGE = (400, 404, 413, 422)


LATE_AFTER = timedelta(hours=1)


def first_sent(r: dict) -> datetime:
    """When a message was first meant to go: a copy sent again remembers it, so every later try is judged by that time."""
    meta = (r.get("payload") or {}).get("_resend") if isinstance(r.get("payload"), dict) else None
    try:
        return datetime.fromisoformat(meta["first_at"]) if meta and meta.get("first_at") else r["created_at"]
    except (TypeError, ValueError):
        return r["created_at"]


def tries(r: dict) -> int:
    meta = (r.get("payload") or {}).get("_resend") if isinstance(r.get("payload"), dict) else None
    return int(meta.get("tries") or 0) if meta else 0


def _marked_late(payload: dict, r: dict) -> dict:
    """A note WhatsApp refused earlier says when it was meant to arrive, so a reminder is not read as being for now."""
    if r["kind"] not in ("owner_note", "owner_text") or not r["error_code"] or payload.get("type") != "text" \
            or str(payload["text"].get("body", "")).startswith("(Late:") \
            or datetime.now(timezone.utc) - r["created_at"] < LATE_AFTER:
        return payload
    when = r["created_at"].astimezone(clock.IST).strftime("%d %b, %I:%M %p IST")
    body = f"(Late: this was meant to reach you on {when}, but WhatsApp did not deliver it then.)\n\n{payload['text']['body']}"
    return {**payload, "text": {**payload["text"], "body": body}}


async def _rebuild(app, tenant, r: dict) -> dict | None:
    from src.loop.reminders import draft_reminder, reminder_card
    from src.loop.upi import rupees

    if r["kind"] in ("owner_note", "owner_text"):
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
            yes, no = held.get("buttons") or ("Approve", "Reject")
            return {"messaging_product": "whatsapp", "to": tenant.owner_phone, "type": "interactive", "interactive": {
                "type": "button", "body": {"text": held["card"][:1024]},
                "action": {"buttons": [btn("ag_ok", yes), btn("ag_no", no)]}}}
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
