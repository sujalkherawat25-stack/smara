"""A reminder that was set at night, held to the morning by quiet hours, and has now come due.

Seen live: the run read the person's saved words ("remind me at 9 pm today") as a new request, set the same reminder again for
that evening (quiet hours moved it to the next morning, with the whole due prompt as 'what the owner said'), and put the
tool's own note about WhatsApp's 24-hour limit inside the reminder it sent. Now the run may not queue the task that woke it,
its tool results hold no note meant for the owner's chat, and the reminder it sends is only the reminder.
Made-up data. Uses the test database, so it runs in CI."""
import json
from uuid import uuid4

from test_agent_db import ScriptLLM, call, env, one, say  # noqa: F401
from test_agent_v2_db import NIGHT, at

from src import clock
from src.agent import due_run, extras
from src.agent.policy import SessionCtx
from src.loop import tasks

SAID = "remind me at 9 pm today to call Ravi about the bill"
NOTE = "call Ravi about the bill"
REMINDER = "Reminder: call Ravi about the bill"
DUE_AT = at(8, day=5)       # set the evening before and held by quiet hours (before owners' reminders kept their time)


async def add_due(env, *, instruction=NOTE, said=SAID, asked=False, recur=None, run_at=None):
    payload = {"instruction": instruction, "owner_said": said, "owner_asked": asked, **({"recur": recur} if recur else {})}
    async with env.pool.connection() as c:
        await c.execute("insert into agent_tasks (tenant_id, run_at, kind, payload) values (%s, %s, 'followup', %s)",
                        (env.t.id, run_at or DUE_AT, json.dumps(payload)))


async def run_due(env, monkeypatch, *steps, now=None):
    env.app.state.settings = NIGHT
    now = now or DUE_AT
    monkeypatch.setattr(clock, "now", lambda: now)
    env.app.state.llm = ScriptLLM(*steps)
    assert await tasks.run_due(env.app, now) == 1
    return env.app.state.llm


async def pending(env):
    async with env.pool.connection() as c:
        return await (await c.execute("select run_at, payload from agent_tasks where status = 'PENDING' order by run_at")).fetchall()


def to_owner(env):
    return [m["text"]["body"] for m in env.app.state.wa.sent if m.get("type") == "text" and m["to"] == env.t.owner_phone]


def results(llm):
    """Every tool result the model saw, in order."""
    return [json.loads(m["content"]) for m in llm.seen[-1] if m["role"] == "tool"]


async def test_the_due_run_cannot_queue_the_reminder_that_woke_it_and_sends_it_once(env, monkeypatch):
    await add_due(env)
    llm = await run_due(env, monkeypatch,
                        call("schedule_followup", instruction="Remind the owner to call Ravi about the bill", at_ist="2026-11-05 21:00"),
                        call("send_whatsapp_message", to="owner", text=REMINDER),
                        say("Done: sent."))
    first = results(llm)[0]
    assert "due now" in first["error"] and "do not schedule it again" in first["error"]
    assert await pending(env) == []                                           # no stale second reminder is queued
    assert to_owner(env) == [REMINDER]                                        # sent once, now
    assert (await one(env.pool, "select status from agent_tasks"))["status"] == "DONE"
    prompt = next(m["content"] for m in llm.seen[0] if m["role"] == "user")    # what woke the run
    assert prompt.startswith(due_run.LEAD) and "history, not a new request" in prompt and "has now come" in prompt


async def test_it_is_refused_in_the_persons_own_words_and_in_other_words_alike(env, monkeypatch):
    await add_due(env)
    llm = await run_due(env, monkeypatch,
                        call("schedule_followup", instruction=SAID, at_ist="2026-11-05 21:00"),
                        call("schedule_followup", instruction="9 PM: call Ravi about the bill", in_minutes=24 * 60),
                        call("schedule_followup", instruction="Ravi ko bill ke baare mein call karna", at_ist="2026-11-06 09:00"),
                        call("send_whatsapp_message", to="owner", text=REMINDER), say("ok"))
    assert ["error" in r for r in results(llm)[:3]] == [True, True, True]
    assert await pending(env) == [] and to_owner(env) == [REMINDER]


async def test_a_real_retry_soon_stays_allowed_and_keeps_the_persons_own_words(env, monkeypatch):
    await add_due(env, instruction="send the PDF to my PC", said="aaj subah PC pe PDF bhejna")
    llm = await run_due(env, monkeypatch,
                        call("send_whatsapp_message", to="owner", text="Your PC is off, I will try again in 30 minutes."),
                        call("schedule_followup", instruction="send the PDF to my PC", in_minutes=30),
                        say("ok"))
    retry = results(llm)[-1]
    assert "task_id" in retry and "error" not in retry
    assert "delivery_warning" not in retry and "next" not in retry          # nothing here is meant for the owner's chat
    (row,) = await pending(env)
    assert row["run_at"] == at(8, 30, day=5)
    assert row["payload"]["owner_said"] == "aaj subah PC pe PDF bhejna"       # not the due prompt
    assert not due_run.is_due_prompt(row["payload"]["owner_said"])


async def test_something_different_from_a_due_run_stays_allowed(env, monkeypatch):
    await add_due(env, instruction="check whether Ravi paid INV-1", said="check tomorrow whether Ravi paid INV-1")
    llm = await run_due(env, monkeypatch,
                        call("schedule_followup", instruction="check whether Sharma paid INV-2", in_minutes=24 * 60),
                        say("ok"))
    assert "task_id" in results(llm)[0]
    (row,) = await pending(env)
    assert row["payload"]["instruction"] == "check whether Sharma paid INV-2"
    assert row["payload"]["owner_said"] == ""                                # not Ravi's words, and never our prompt


async def test_a_reminder_that_repeats_keeps_repeating_and_a_new_series_is_allowed(env, monkeypatch):
    dinner = {"every": "daily", "day": 4}
    await add_due(env, instruction="write the day's sales in the book", said="every day at 9 pm write the day's sales in the book",
                  asked=True, recur=dinner, run_at=at(21))
    llm = await run_due(env, monkeypatch,
                        call("schedule_followup", instruction="write the day's sales in the book", at_ist="2026-11-05 21:00", repeat="daily"),
                        call("schedule_followup", instruction="send the weekly stock summary to the CA", at_ist="2026-11-09 10:00", repeat="weekly"),
                        call("send_whatsapp_message", to="owner", text="Reminder: write the day's sales in the book"), say("ok"),
                        now=at(21))
    refused, new_series = results(llm)[:2]
    assert "error" in refused and "task_id" in new_series                       # the old series already comes back by itself
    rows = await pending(env)
    assert [(r["run_at"], r["payload"]["instruction"], r["payload"]["recur"]["every"]) for r in rows] == [
        (at(21, day=5), "write the day's sales in the book", "daily"),            # queued by the series itself, once
        (at(10, day=9), "send the weekly stock summary to the CA", "weekly")]


async def test_the_whatsapp_window_note_is_not_returned_to_a_due_run_and_cannot_travel_in_a_reminder(env, monkeypatch):
    async with env.pool.connection() as c:                                      # they last wrote a day before the 9 pm in question
        await c.execute("update tenants set owner_last_inbound_at = %s, owner_last_channel = 'whatsapp' where id = %s",
                        (at(7, day=4), env.t.id))
    monkeypatch.setattr(clock, "now", lambda: at(8, day=5))
    chat = await extras.schedule_followup(env.app, SessionCtx(str(uuid4()), env.t.id, "TRUSTED"),
                                          {"instruction": "remind me about the electricity bill", "in_minutes": 3 * 24 * 60})
    note = chat["delivery_warning"]                                             # in the owner's chat they do hear it
    assert "IMPORTANT" in note and chat["next"].endswith(note) and due_run.has_window_note(note)

    await add_due(env)
    llm = await run_due(env, monkeypatch,
                        call("schedule_followup", instruction="renew the shop licence", in_minutes=3 * 24 * 60),
                        call("send_whatsapp_message", to="owner", text=f"{REMINDER}\n\nNote: {note}"),
                        call("send_whatsapp_message", to="owner", text=REMINDER),
                        say("ok"))
    scheduled, blocked, sent = results(llm)
    assert "task_id" in scheduled and not {"delivery_warning", "next"} & scheduled.keys()
    assert "IMPORTANT" not in json.dumps(scheduled) and not due_run.has_window_note(json.dumps(scheduled))
    assert blocked["sent"] is False and "only the reminder" in blocked["error"]
    assert sent["sent"] is True
    assert to_owner(env) == [REMINDER]                                          # the one message they get is the reminder, nothing else


async def test_a_due_run_started_by_the_owner_asking_is_checked_the_same_way(env, monkeypatch):
    await add_due(env, asked=True, run_at=at(21))
    llm = await run_due(env, monkeypatch,
                        call("schedule_followup", instruction=SAID, at_ist="2026-11-05 21:00"),
                        call("send_whatsapp_message", to="owner", text=REMINDER), say("ok"), now=at(21))
    assert "error" in results(llm)[0] and await pending(env) == []
    assert (await one(env.pool, "select trigger from agent_sessions"))["trigger"] == "owner_reminder"
    assert to_owner(env) == [REMINDER]
