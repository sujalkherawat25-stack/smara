"""13-14 Dec 2026: WhatsApp accepted Smara's replies and then refused them all (131042, a billing problem), and the replies
were lost. Now the team is told, Telegram carries them where linked, and otherwise they go again once WhatsApp delivers."""
from test_agent_db import OWNER, env, one  # noqa: F401

from src import tenants
from src.ingest.payload import StatusUpdate
from src.loop import redeliver
from src.loop.outbound import apply_status
from src.loop.owner_channel import send_to_owner
from src.loop.whatsapp import text_message


async def _reply(env, text):
    t = await tenants.by_id(env.pool, str(env.t.id))
    await send_to_owner(env.app, t, text_message(OWNER, text), kind="owner_text", reply_channel="whatsapp")
    row = await one(env.pool, "select msg_id from outbound_messages where kind = 'owner_text' order by created_at desc limit 1")
    return row["msg_id"]


async def test_refused_replies_are_reported_and_sent_again_once_whatsapp_delivers(env, monkeypatch):
    alerts = []

    async def alert(app, key, text):
        alerts.append((key, text))
        return True
    monkeypatch.setattr(redeliver, "ops_alert", alert)
    await tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp")
    first, second = await _reply(env, "T-Hub: register for an event"), await _reply(env, "Zomato is blocked")
    for m in (first, second):
        await apply_status(env.app, StatusUpdate(m, "failed", OWNER, 131042, "Business eligibility payment issue"))
    assert alerts and alerts[0][0] == "wa-refused-131042" and "Billing" in alerts[0][1]

    env.app.state.wa.sent.clear()
    assert await redeliver.retry_pass(env.app) == 1                 # WhatsApp may still refuse: one probe, the oldest
    assert [m["text"]["body"] for m in env.app.state.wa.sent] == ["T-Hub: register for an event"]
    assert await redeliver.retry_pass(env.app) == 0                 # and not again within the probe time
    probe = await one(env.pool, "select msg_id from outbound_messages where kind = 'owner_text' order by created_at desc limit 1")
    await apply_status(env.app, StatusUpdate(probe["msg_id"], "delivered", OWNER))
    assert await redeliver.retry_pass(env.app) == 1                 # it was delivered: everything left goes now
    assert env.app.state.wa.sent[-1]["text"]["body"] == "Zomato is blocked"
    assert await redeliver.retry_pass(env.app) == 0
    left = await one(env.pool, "select count(*) n from outbound_messages where status = 'failed'")
    assert left["n"] == 0


async def test_with_telegram_linked_a_refused_reply_comes_there_at_once(env, monkeypatch):
    sent = []

    class TG:
        async def send(self, payload):
            sent.append(payload)

    async def alert(app, key, text):
        return True
    monkeypatch.setattr(redeliver, "ops_alert", alert)
    env.app.state.tg = TG()
    async with env.pool.connection() as c:
        await c.execute("update tenants set telegram_chat_id = 4242, owner_last_channel = 'whatsapp' where id = %s", (env.t.id,))
    await tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp")
    m = await _reply(env, "Your answer")
    await apply_status(env.app, StatusUpdate(m, "failed", OWNER, 131042, "Business eligibility payment issue"))
    assert sent and sent[0]["chat_id"] == 4242 and "Your answer" in sent[0]["text"] and "WhatsApp could not deliver" in sent[0]["text"]
    row = await one(env.pool, "select status from outbound_messages where msg_id = %s", m)
    assert row["status"] == "resent"


async def test_a_refused_reply_also_goes_when_the_person_next_writes(env):
    await tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp")
    m = await _reply(env, "The answer you missed")
    await apply_status(env.app, StatusUpdate(m, "failed", OWNER, 131047, "Re-engagement message"))
    from src.loop.owner_channel import resend_undelivered
    env.app.state.wa.sent.clear()
    t = await tenants.by_id(env.pool, str(env.t.id))
    assert await resend_undelivered(env.app, t, channel="whatsapp") == 1
    assert env.app.state.wa.sent[0]["text"]["body"].endswith("The answer you missed")


def test_only_account_wide_refusals_are_retried():
    assert 131042 in redeliver.RETRY_CODES and 131026 not in redeliver.RETRY_CODES


async def test_a_refused_reminder_goes_again_once_whatsapp_delivers(env, monkeypatch):
    """14 Dec 08:30: a reminder the person asked for was refused (131042). It must go again on its own, not only when they write."""
    async def alert(app, key, text):
        return True
    monkeypatch.setattr(redeliver, "ops_alert", alert)
    await tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp")
    t = await tenants.by_id(env.pool, str(env.t.id))
    await send_to_owner(env.app, t, text_message(OWNER, "Morning news"), kind="owner_note", requested=True, reply_channel="whatsapp")
    note = await one(env.pool, "select msg_id from outbound_messages where kind = 'owner_note' order by created_at desc limit 1")
    await apply_status(env.app, StatusUpdate(note["msg_id"], "failed", OWNER, 131042, "Business eligibility payment issue"))
    env.app.state.wa.sent.clear()
    assert await redeliver.retry_pass(env.app) == 1
    assert env.app.state.wa.sent[0]["text"]["body"].endswith("Morning news")
