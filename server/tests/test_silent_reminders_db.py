"""A reminder the person asked for never ends in silence. Seen live on 24 Dec 2026: a remark about one wrong alert was remembered as
'no lecture reminders', the next day's reminders were skipped without a word and marked done, and others were written as the run's
last words, which nobody receives. Made-up data. Uses the test database, so it runs in CI."""
import json

import pytest
from test_agent_db import call, env, one, say  # noqa: F401
from test_due_reminder_db import add_due, pending, run_due, to_owner

from src.agent import claim_check, due_run

LECTURE = "2:00 PM lecture: Physics, Dr. Rao"
DAILY = {"every": "daily", "day": 5}


async def test_a_reminder_skipped_over_a_remembered_remark_is_sent_after_the_note(env, monkeypatch):
    await add_due(env, instruction=LECTURE, said="before every lecture", asked=True, recur=DAILY)
    llm = await run_due(env, monkeypatch, say("Skipping: they said 'no lecture' yesterday."),
                        call("send_whatsapp_message", to="owner", text="📚 2:00 PM: Physics, Dr. Rao"), say("ok"))
    assert to_owner(env) == ["📚 2:00 PM: Physics, Dr. Rao"]
    assert llm.seen[1][-1]["content"] == due_run.UNSENT_NOTE
    assert len(await pending(env)) == 1                       # the next day's one is set


@pytest.mark.parametrize("last", ["Skipping it again.", "Reminder: Physics at 2 💪", f"{due_run.NOTHING}: they said no lecture"])
async def test_one_that_is_still_not_sent_goes_out_in_the_saved_words(env, monkeypatch, last):
    await add_due(env, instruction=LECTURE, said="before every lecture", asked=True)
    await run_due(env, monkeypatch, say("Skipping."), say(last))
    (body,) = to_owner(env)
    assert LECTURE in body and "Skipping" not in body
    assert (await one(env.pool, "select status from agent_tasks"))["status"] == "DONE"


async def test_a_sent_reminder_is_sent_once_and_gets_no_note(env, monkeypatch):
    await add_due(env, instruction=LECTURE, said="", asked=True)
    llm = await run_due(env, monkeypatch, call("send_whatsapp_message", to="owner", text="Physics at 2"), say("sent"))
    assert to_owner(env) == ["Physics at 2"] and len(llm.seen) == 2


async def test_a_reminder_with_a_condition_may_stay_quiet(env, monkeypatch):
    await add_due(env, instruction="Tell me only if gold falls below 1,00,000", said="", asked=True)
    await run_due(env, monkeypatch, say("Not below."), say(f"{due_run.NOTHING}: gold is above it"))
    assert to_owner(env) == []


async def test_a_lecture_reminder_stays_quiet_when_the_timetable_it_read_has_no_lecture_today(env, monkeypatch):
    # Seen live, 26-27 Dec 2026: on a holiday and a Sunday every lecture slot sent "no lecture today", six notes a day
    await add_due(env, instruction="5 min baad 2:00 PM ki lecture — aaj ka subject batao (timetable PDF se)", said="", asked=True,
                  recur=DAILY)
    llm = await run_due(env, monkeypatch, call("search_chat_history", query="timetable"),
                        say(f"{due_run.NOTHING}: the timetable has no lecture on Sundays"))
    assert to_owner(env) == [] and len(llm.seen) == 2                 # no 'nothing went out' note: it looked and said why
    assert len(await pending(env)) == 1                               # tomorrow's one is still set
    assert due_run.NOTHING in due_run.build("x", "", "now")


async def test_smaras_own_follow_up_may_stay_quiet(env, monkeypatch):
    await add_due(env, instruction="check the import finished", said="", asked=False)
    await run_due(env, monkeypatch, say("It finished."))
    assert to_owner(env) == []


def test_a_message_waiting_for_whatsapp_counts_as_handled_and_our_notes_are_not_their_words():
    calls = [{"id": "1", "function": {"name": "send_whatsapp_message", "arguments": "{}"}}]
    def ran(result):
        return [{"role": "assistant", "content": "", "tool_calls": calls}, {"role": "tool", "tool_call_id": "1", "content": json.dumps(result)}]
    assert due_run.reached(ran({"sent": False, "queued_until_owner_reachable": True}))
    assert not due_run.reached(ran({"sent": False, "error": "window closed"}))
    assert due_run.saved_words("[system note] Before this goes out: a check found") == ""


def chat(asked, *listed, cancelled=False):
    out = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "", "tool_calls": [
        {"id": "1", "function": {"name": "list_followups", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "1", "content": json.dumps({"pending": [{"run_at_ist": f"2026-11-05 {t}"} for t in listed]})}]
    if cancelled:
        out += [{"role": "assistant", "content": "", "tool_calls": [{"id": "2", "function": {"name": "cancel_followup", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "2", "content": "{}"}]
    return out + [{"role": "user", "content": asked}]


class Flags:
    async def json(self, *a, **k):
        return {"unbacked": [{"text": "alerts at 2:00, 3:05 and 11:00 AM are set"}]}


async def test_reminders_that_are_on_the_list_get_no_not_done_warning():
    listed = ("13:55", "15:00", "11:00")
    assert await claim_check.check(Flags(), chat("Why didn't you send today?", *listed), "x") == {}
    assert await claim_check.check(Flags(), chat("Why?", "13:55", "11:00"), "x")                      # 3:05 is not there
    assert await claim_check.check(Flags(), chat("remind me at 2:00", *listed), "x")                  # a new one has to be set
    assert await claim_check.check(Flags(), chat("Why?", *listed, cancelled=True), "x")
