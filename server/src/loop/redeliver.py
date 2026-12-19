"""A reply WhatsApp accepted and then refused still reaches the person.

13-14 Dec 2026: Meta refused every message for hours with 131042 ("Business eligibility payment issue"). Smara answered,
WhatsApp took the message and reported failure later, and the answers were lost: a refused reply was never sent again,
and nobody was told. Now:

  - The Smara team hears at once (ops chat) when WhatsApp refuses messages for an account-wide reason.
  - A person with Telegram linked gets the reply there straight away.
  - Otherwise the reply waits (its words are kept) and goes again: as soon as WhatsApp delivers anything again, and in any
    case when the person next writes. While WhatsApp keeps refusing, one waiting reply is tried every PROBE_EVERY, then
    less and less often (up to every PROBE_MAX).

14-15 Dec 2026: while the refusals went on, every probe made a fresh copy that counted as new, so nothing ever aged out:
the same reply was tried every 10 minutes for over a day (60+ tries for one person), and each try was written into the
chat history again. Now a copy keeps the time the reply was first meant to go (payload._resend.first_at): a reply stops
being tried 24 hours after that, and tries are never written into the history.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from src.ops_alert import ops_alert

log = logging.getLogger(__name__)
PROBE_EVERY_S = 10 * 60
PROBE_MAX_S = 2 * 60 * 60       # while WhatsApp keeps refusing, each probe waits twice as long as the last, up to this
# Codes that say nothing about this one message, only that WhatsApp is not sending for now: worth sending again.
ACCOUNT_CODES = {
    131042: "a payment problem on the WhatsApp Business account. Fix it in Meta Business Settings > Billing & payments "
            "(add or update the payment method for the WhatsApp Business account)",
    131031: "the WhatsApp Business account is locked or restricted. Check Meta Business Settings > WhatsApp accounts",
    131057: "the WhatsApp Business account is in maintenance mode",
    130429: "WhatsApp's sending rate limit was reached",
    131056: "too many messages were sent to one person in a short time",
    131016: "WhatsApp's service is unavailable for now",
    131000: "an unknown WhatsApp error",
    131026: None,          # not on WhatsApp: never retried (listed so it is clear it was considered)
}
RETRY_CODES = tuple(c for c, why in ACCOUNT_CODES.items() if why)


async def failed(app, row: dict, code: int | None, title: str) -> None:
    """A WhatsApp message to a person was refused after it was accepted."""
    if code in RETRY_CODES:
        await ops_alert(app, f"wa-refused-{code}",
                        f"Smara: WhatsApp is refusing messages to people ({code} {title}). Cause: {ACCOUNT_CODES[code]}. "
                        "Replies are kept and sent again automatically once WhatsApp delivers; people with Telegram linked get "
                        "them there now.")
    if not str(row.get("kind", "")).startswith("owner_") or not row.get("payload"):
        return
    from src import tenants
    tenant = await tenants.by_id(app.state.pool, str(row["tenant_id"]))
    tg = getattr(app.state, "tg", None)
    if tenant is None or tg is None or not tenant.telegram_chat_id:
        return
    from src.loop.owner_channel import wa_to_telegram
    payload = row["payload"]
    try:
        out = wa_to_telegram(payload, tenant.telegram_chat_id)
        out["text"] = "(WhatsApp could not deliver this, so it comes here.)\n\n" + out["text"]
        await tg.send(out)
    except Exception:
        log.warning("a refused WhatsApp reply could not go by Telegram either", exc_info=True)
        return
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE outbound_messages SET status = 'resent', updated_at = now() WHERE msg_id = %s", (row["msg_id"],))


async def retry_pass(app, now: datetime | None = None) -> int:
    """Send refused replies again. Everything once WhatsApp is delivering again; else one probe per PROBE_EVERY_S."""
    from src import tenants
    from src.loop.owner_channel import resend_undelivered, window_open
    now = now or datetime.now(timezone.utc)
    pool = app.state.pool
    async with pool.connection() as conn:
        waiting = await (await conn.execute(
            """SELECT msg_id, tenant_id, updated_at FROM outbound_messages
                WHERE status = 'failed' AND kind LIKE 'owner%%' AND payload IS NOT NULL AND error_code = ANY(%s)
                  AND COALESCE((payload->'_resend'->>'first_at')::timestamptz, created_at) > now() - interval '24 hours'
                ORDER BY COALESCE((payload->'_resend'->>'first_at')::timestamptz, created_at)""", (list(RETRY_CODES),))).fetchall()
        if not waiting:
            return 0
        last_fail = max(r["updated_at"] for r in waiting)
        works = await (await conn.execute(
            """SELECT 1 FROM outbound_messages WHERE kind LIKE 'owner%%' AND status IN ('delivered', 'read')
                  AND updated_at > %s LIMIT 1""", (last_fail,))).fetchone()
    state = app.state
    if not works:
        gap = getattr(state, "redeliver_probe_gap", PROBE_EVERY_S)
        if time.monotonic() - getattr(state, "redeliver_probe_at", -1e9) < gap:
            return 0
        state.redeliver_probe_at = time.monotonic()
        state.redeliver_probe_gap = min(gap * 2, PROBE_MAX_S) if getattr(state, "redeliver_probe_used", False) else gap
        state.redeliver_probe_used = True
    else:
        state.redeliver_probe_gap, state.redeliver_probe_used = PROBE_EVERY_S, False
    sent = 0
    for tid in dict.fromkeys(str(r["tenant_id"]) for r in waiting):
        t = await tenants.by_id(pool, tid)
        if t is None or not window_open(t, now):          # WhatsApp would refuse it anyway: it goes when they next write
            continue
        only = None if works else [next(r["msg_id"] for r in waiting if str(r["tenant_id"]) == tid)]
        sent += await resend_undelivered(app, t, channel="whatsapp", only=only, kinds=("owner_text", "owner_note"))   # replies and the reminders the person asked for
        if not works:
            break                                          # a probe is one message
    if sent:
        log.info("sent %d refused repl%s again (%s)", sent, "y" if sent == 1 else "ies", "WhatsApp delivers again" if works else "probe")
    return sent
