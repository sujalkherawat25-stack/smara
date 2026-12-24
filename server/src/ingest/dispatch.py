"""Route one inbound message to Thread A (Owner, trusted) or Thread B (Debtor, untrusted)."""
import asyncio
import logging

from src import tenants
from src.ingest import admin_wa
from src.ingest.debtor_flow import handle_debtor
from src import limits
from src.ingest.onboarding import _code_from, handle_stranger
from src.ingest.owner_flow import handle_owner
from src.loop import restart
from src.loop.owner_channel import send_to_owner
from src.loop.whatsapp import text_message
from src.ingest.payload import InboundMessage
from src.loop.owner_channel import resend_undelivered


log = logging.getLogger(__name__)


async def _mark_read(app, msg: InboundMessage) -> None:
    """The blue ticks and the typing dots for a WhatsApp message, in the background so the answer is not held up by it."""
    async def go() -> None:
        try:
            await app.state.wa.mark_read(msg.wamid, number_id=msg.number_id or None)
        except Exception as err:
            log.info("read mark not sent for %s: %s", msg.wamid[-6:], type(err).__name__)
    task = asyncio.create_task(go())
    bg = getattr(app.state, "bg", None)
    if bg is not None:
        bg.add(task)
        task.add_done_callback(bg.discard)


def replaying(app) -> set:
    """Message ids being taken up again after a restart (loop/restart.py): seen before, and still let through once."""
    if not hasattr(app.state, "replaying"):
        app.state.replaying = set()
    return app.state.replaying


async def _claim(app, msg: InboundMessage) -> bool:
    """True the first time a message id is seen (retries and replays are dropped). The message is kept until it has been handled
    (restart.finished), so one cut off by a restart is answered after it."""
    if msg.wamid in replaying(app):
        replaying(app).discard(msg.wamid)
        return True
    async with app.state.pool.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO processed_messages (wamid, payload) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING wamid", (msg.wamid, restart.pack(msg)))
        return await cur.fetchone() is not None


async def _is_stranger(pool, msg: InboundMessage) -> bool:
    """Not a shop owner. A customer of some shop stays in the customer flow, unless they are joining with a code."""
    async with pool.connection() as conn:
        sess = await (await conn.execute("SELECT 1 FROM onboarding_sessions WHERE phone = %s AND state <> 'DONE'", (msg.sender,))).fetchone()
        if sess:
            return True
        known = await (await conn.execute("SELECT 1 FROM parties WHERE whatsapp_phone = %s LIMIT 1", (msg.sender,))).fetchone()
    if not known:
        return True
    return _code_from(msg.text or "") is not None and bool(msg.text) and len((msg.text or "").split()) <= 3 and \
        (msg.text or "").strip().lower().startswith(("join", "code", "invite"))


async def dispatch(app, msg: InboundMessage) -> None:
    pool = app.state.pool
    if not await _claim(app, msg):
        return
    if msg.kind == "reaction":              # a 👍 on one of our messages: nobody asked anything, so it never starts a reply
        return await restart.finished(pool, msg.wamid)
    async with restart.until_handled(pool, msg.wamid):
        await _handle(app, msg)


async def _handle(app, msg: InboundMessage) -> None:
    pool = app.state.pool
    if msg.channel == "whatsapp":
        await _mark_read(app, msg)
    try:
        if await admin_wa.handle(app, msg):            # /invite, /waitlist ... from an admin number
            return
        owner = await tenants.by_owner_phone(pool, msg.sender)
        if owner:
            await tenants.touch_owner_inbound(pool, owner.id, msg.channel)   # remembers the channel; WhatsApp also opens the 24h window
            if msg.channel == "whatsapp" and not msg.button_id:              # the message the agent's react tool puts an emoji on
                if not hasattr(app.state, "wa_last"):
                    app.state.wa_last = {}
                app.state.wa_last[str(owner.id)] = (msg.sender, msg.wamid, msg.number_id)
            owner = await tenants.by_id(pool, owner.id)
            if (stop := await limits.admit(app, owner, msg)):
                await send_to_owner(app, owner, text_message(owner.owner_phone, stop), kind="owner_text",
                                    reply_channel=msg.channel, number_id=msg.number_id or None)
            else:
                await handle_owner(app, owner, msg)
            await resend_undelivered(app, owner, channel="whatsapp")
        elif msg.channel == "whatsapp" and await _is_stranger(pool, msg):
            await handle_stranger(app, msg)                 # a new owner (or someone to put on the waitlist): never dropped
        else:
            await handle_debtor(app, msg)
    except Exception:
        async with pool.connection() as conn:  # let a redelivery try again
            await conn.execute("DELETE FROM processed_messages WHERE wamid = %s", (msg.wamid,))
        raise
