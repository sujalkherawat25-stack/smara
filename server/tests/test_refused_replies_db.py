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


async def _refuse_latest(env):
    row = await one(env.pool, "select msg_id from outbound_messages where kind = 'owner_text' order by created_at desc limit 1")
    await apply_status(env.app, StatusUpdate(row["msg_id"], "failed", OWNER, 131042, "Business eligibility payment issue"))
    return row["msg_id"]


async def test_a_reply_refused_again_and_again_stops_a_day_after_it_was_first_meant_to_go(env, monkeypatch):
    """14-15 Dec 2026: every probe made a fresh copy that counted as new, so one reply was tried 60+ times and written into
    the chat history each time. A copy now keeps the first time, tries are not logged again, and it stops after 24 hours."""
    async def alert(app, key, text):
        return True
    monkeypatch.setattr(redeliver, "ops_alert", alert)
    await tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp")
    await _reply(env, "Your LIC news")
    await _refuse_latest(env)
    first = await one(env.pool, "select created_at from outbound_messages where kind = 'owner_text' order by created_at limit 1")
    logged = await one(env.pool, "select count(*) n from chat_messages where tenant_id = %s and role = 'smara'", env.t.id)

    for _ in range(3):                                            # WhatsApp keeps refusing every probe
        env.app.state.redeliver_probe_at = -1e9
        assert await redeliver.retry_pass(env.app) == 1
        await _refuse_latest(env)
    copy = await one(env.pool, "select payload from outbound_messages where kind = 'owner_text' order by created_at desc limit 1")
    assert copy["payload"]["_resend"]["tries"] == 3
    from datetime import datetime
    assert abs((datetime.fromisoformat(copy["payload"]["_resend"]["first_at"]) - first["created_at"]).total_seconds()) < 1
    after = await one(env.pool, "select count(*) n from chat_messages where tenant_id = %s and role = 'smara'", env.t.id)
    assert after["n"] == logged["n"]                              # no extra history line per try
    assert all("_resend" not in m for m in env.app.state.wa.sent)  # the bookkeeping never goes to WhatsApp

    async with env.pool.connection() as c:                        # a day has passed since it was first meant to go
        await c.execute("""update outbound_messages set payload = jsonb_set(payload, '{_resend,first_at}',
                           to_jsonb((now() - interval '25 hours')::text)) where payload ? '_resend'""")
    env.app.state.redeliver_probe_at = -1e9
    assert await redeliver.retry_pass(env.app) == 0


async def test_probes_get_further_apart_while_whatsapp_keeps_refusing(env, monkeypatch):
    async def alert(app, key, text):
        return True
    monkeypatch.setattr(redeliver, "ops_alert", alert)
    await tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp")
    await _reply(env, "Still waiting")
    await _refuse_latest(env)
    gaps = []
    for _ in range(6):
        env.app.state.redeliver_probe_at = -1e9
        await redeliver.retry_pass(env.app)
        await _refuse_latest(env)
        gaps.append(env.app.state.redeliver_probe_gap)
    assert gaps[0] == redeliver.PROBE_EVERY_S and gaps[1] == 2 * redeliver.PROBE_EVERY_S
    assert gaps[-1] == redeliver.PROBE_MAX_S and gaps == sorted(gaps)
