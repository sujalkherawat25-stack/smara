"""Seen live, 27 Dec 2026: a daily news PDF was made while the person's WhatsApp window was closed, refused, and lost. They replied
15 minutes later and got only a note asking them to write, and the PDF was made again hours later. Now the file is kept and goes
out the moment they reply. Made-up data. Uses the test database, so it runs in CI."""
from test_agent_db import env, one  # noqa: F401

from src import tenants
from src.config import Settings
from src.loop import owner_channel
from src.loop.owner_channel import resend_undelivered, send_document_to_owner

PDF = b"%PDF-1.7 made-up market news"


async def _closed(env):
    env.app.state.settings = Settings(wa_owner_template="owner_waiting")
    async with env.pool.connection() as c:
        await c.execute("update tenants set owner_last_inbound_at = now() - interval '30 hours', owner_last_channel = 'whatsapp' "
                        "where id = %s", (env.t.id,))
    return await tenants.by_id(env.pool, str(env.t.id))


async def test_a_file_for_a_closed_window_is_kept_and_sent_when_they_reply(env):
    t = await _closed(env)
    assert await send_document_to_owner(env.app, t, PDF, "Market_News.pdf", "application/pdf", "Today's news 📊", hold=True) == "held"
    wa = env.app.state.wa
    assert [m["type"] for m in wa.sent] == ["template"] and not wa.uploads            # one nudge, no file yet
    (what,) = wa.sent[0]["template"]["components"][0]["parameters"]
    assert "Market_News.pdf" in what["text"]
    assert (await one(env.pool, "select count(*) n from held_files"))["n"] == 1

    await tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp")               # they reply
    t = await tenants.by_id(env.pool, str(env.t.id))
    assert await resend_undelivered(env.app, t, channel="whatsapp") == 1
    assert wa.uploads == [("Market_News.pdf", "application/pdf", len(PDF))]
    assert wa.sent[-1]["type"] == "document" and wa.sent[-1]["document"]["caption"] == "Today's news 📊"
    assert (await one(env.pool, "select count(*) n from held_files"))["n"] == 0
    assert (await one(env.pool, "select status from outbound_messages where kind = 'owner_document' and msg_id like 'held:%%'"))["status"] == "resent"
    assert await resend_undelivered(env.app, t, channel="whatsapp") == 0                # once only


async def test_without_hold_or_a_template_a_closed_window_still_says_so(env):
    t = await _closed(env)
    assert await send_document_to_owner(env.app, t, PDF, "a.pdf", "application/pdf", "") == "window_closed"
    env.app.state.settings = Settings(wa_owner_template="")
    assert await send_document_to_owner(env.app, t, PDF, "a.pdf", "application/pdf", "", hold=True) == "window_closed"
    assert (await one(env.pool, "select count(*) n from held_files"))["n"] == 0 and not env.app.state.wa.sent


async def test_a_file_still_refused_stays_held_and_an_old_one_expires(env, monkeypatch):
    t = await _closed(env)
    await send_document_to_owner(env.app, t, PDF, "a.pdf", "application/pdf", "", hold=True)
    assert await resend_undelivered(env.app, t, channel="whatsapp") == 0               # still closed: kept for later
    assert (await one(env.pool, "select status from outbound_messages where kind = 'owner_document'"))["status"] == "held"
    assert (await one(env.pool, "select count(*) n from held_files"))["n"] == 1
    async with env.pool.connection() as c:
        await c.execute("update held_files set created_at = now() - interval '8 days'")
    monkeypatch.setattr(owner_channel, "nudge", lambda *a: _none())
    await send_document_to_owner(env.app, t, PDF, "b.pdf", "application/pdf", "", hold=True)
    assert [r["filename"] for r in await _all(env)] == ["b.pdf"]


async def _none():
    return None


async def _all(env):
    async with env.pool.connection() as c:
        return await (await c.execute("select filename from held_files")).fetchall()
