"""Quiet hours hold only what Smara starts on its own. A reminder the owner asked for keeps the time they gave (9 pm stays
9 pm, once or every day), is sent at that time and is not held at night. Smara's own follow-ups and messages to customers
still wait for the morning. Uses the test database, so it runs in CI."""
import json
from datetime import timezone
from uuid import uuid4

from test_agent_db import ScriptLLM, call, env, one, say  # noqa: F401
from test_agent_v2_db import NIGHT, at

from src import clock, tenants
from src.agent import extras
from src.agent.policy import SessionCtx
from src.loop import tasks
from src.loop.owner_channel import send_to_owner
from src.loop.scheduler import tick
from src.loop.whatsapp import text_message


async def test_a_reminder_the_owner_asks_for_at_9pm_is_set_for_9pm_once_and_daily(env, monkeypatch):
    env.app.state.settings = NIGHT
    monkeypatch.setattr(clock, "now", lambda: at(20, 30))
    ctx = SessionCtx(str(uuid4()), env.t.id, "TRUSTED")
    once = await extras.schedule_followup(env.app, ctx, {"instruction": "call Ravi about the bill", "at_ist": "2026-11-04 21:00"})
    assert once["will_run_at_ist"] == "2026-11-04 21:00" and once["moved_out_of_quiet_hours"] is False
    daily = await extras.schedule_followup(env.app, ctx, {"instruction": "write the day's sales in the book",
                                                          "at_ist": "2026-11-04 21:00", "repeat": "daily"})
    assert daily["will_run_at_ist"] == "2026-11-04 21:00" and daily["then_next"] == "2026-11-05 21:00"
    task = await one(env.pool, "select status, run_at, payload from agent_tasks where payload->>'recur' is null")
    assert task["status"] == "PENDING" and task["run_at"] == at(21) and task["payload"]["owner_asked"] is True


async def test_the_owner_reminder_is_sent_at_9pm_even_though_it_is_night(env, monkeypatch):
    env.app.state.settings = NIGHT
    env.app.state.llm = ScriptLLM(call("send_whatsapp_message", to="owner", text="Reminder: call Ravi about the bill"), say("done"))
    monkeypatch.setattr(clock, "now", lambda: at(20, 30))
    ctx = SessionCtx(str(uuid4()), env.t.id, "TRUSTED")
    await extras.schedule_followup(env.app, ctx, {"instruction": "call Ravi about the bill", "at_ist": "2026-11-04 21:00"})
    monkeypatch.setattr(clock, "now", lambda: at(21, 0))
    await tick(env.app, at(21, 0).astimezone(timezone.utc))                      # the scheduler's pass at 9 pm
    assert (await one(env.pool, "select status from agent_tasks"))["status"] == "DONE"
    assert any("Reminder: call Ravi about the bill" in m.get("text", {}).get("body", "") for m in env.app.state.wa.sent)
    assert (await one(env.pool, "select count(*) n from outbound_messages where status = 'held'"))["n"] == 0
    session = await one(env.pool, "select trust, trigger from agent_sessions where trigger = 'owner_reminder'")
    assert session == {"trust": "SYSTEM", "trigger": "owner_reminder"}


async def test_a_follow_up_smara_plans_for_itself_at_night_waits_for_the_morning(env, monkeypatch):
    env.app.state.settings = NIGHT
    monkeypatch.setattr(clock, "now", lambda: at(20, 30))
    own = SessionCtx(str(uuid4()), env.t.id, "SYSTEM")
    r = await extras.schedule_followup(env.app, own, {"instruction": "check whether Ravi paid", "at_ist": "2026-11-04 21:00"})
    assert r["will_run_at_ist"] == "2026-11-05 08:00" and r["moved_out_of_quiet_hours"] is True
    assert (await one(env.pool, "select payload->>'owner_asked' as asked from agent_tasks"))["asked"] == "false"


async def test_at_night_smaras_own_follow_ups_and_customer_messages_wait(env):
    env.app.state.settings = NIGHT
    async with env.pool.connection() as c:
        await c.execute("insert into agent_tasks (tenant_id, run_at, kind, payload) values (%s, %s, 'followup', %s)",
                        (env.t.id, at(21), json.dumps({"instruction": "check whether Ravi paid"})))
        await c.execute("insert into agent_tasks (tenant_id, run_at, kind, payload) values (%s, %s, 'send_message', %s)",
                        (env.t.id, at(21), json.dumps({"to": str(uuid4()), "text": "Namaste, aapka bill baaki hai."})))
    assert await tasks.run_due(env.app, at(21, 30)) == 0
    async with env.pool.connection() as c:
        rows = await (await c.execute("select kind, status from agent_tasks order by kind")).fetchall()
    assert [(r["kind"], r["status"]) for r in rows] == [("followup", "PENDING"), ("send_message", "PENDING")]


async def test_a_message_the_owner_asked_for_is_not_held_at_night_but_smaras_own_notes_are(env, monkeypatch):
    env.app.state.settings = NIGHT
    monkeypatch.setattr(clock, "now", lambda: at(21, 5))
    tenant = await tenants.by_id(env.pool, str(env.t.id))
    asked = await send_to_owner(env.app, tenant, text_message(tenant.owner_phone, "Reminder: call Ravi about the bill"),
                                kind="owner_note", requested=True)
    own = await send_to_owner(env.app, tenant, text_message(tenant.owner_phone, "Ravi paid INV-1"), kind="owner_note")
    assert asked == "whatsapp" and own == "held"
    bodies = [m["text"]["body"] for m in env.app.state.wa.sent]
    assert len(bodies) == 1 and "Reminder: call Ravi about the bill" in bodies[0]
