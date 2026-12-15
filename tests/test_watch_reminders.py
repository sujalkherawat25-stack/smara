"""A quiet watch check ends at once and never blocks later checks; a one-time reminder runs once on its date.
Synthetic stores and a fake model session only."""
import datetime
import json
import time

import pytest

from smara import native_team
from smara.native_background import add, enable, enqueue_due, quiet_watch_leftover, watch_run
from smara.native_goals import GoalStore

from test_native_goals import checkpoint


def _watch(tmp_path, interval=86400):
    store = GoalStore(tmp_path / "goals.sqlite")
    identity = add(store, {"name": "Kiran: date reminder", "interval_seconds": interval, "max_runs": 12, "watch": True,
        "spec": {"workspace": str(tmp_path), "profile_id": "synthetic", "objective": "Check if today is 18 December; if so remind the owner",
                 "success_criteria": "Evidence", "max_requests": 4}})
    enable(store, identity, True)
    return store, identity


def _cycle(store, claimed, summary, decision="continue"):
    from smara.native_goal_runtime import execute_cycle
    from smara.native_provider import ChatEndpoint
    final = json.dumps(checkpoint(decision=decision, summary=summary))

    class Session:
        def __init__(self, *_args): pass
        def send(self, _message): pass
        def rpc(self, method, _params=None):
            turn = {"id": "turn-1", "items": [{"type": "agentMessage", "text": final}]}
            return {"initialize": {}, "thread/start": {"thread": {"id": "thread-1"}}, "thread/resume": {"thread": {"id": "thread-1", "turns": []}},
                    "turn/start": {"turn": {"id": "turn-1"}}, "thread/read": {"thread": {"turns": [turn]}}}[method]
        def wait_turn(self, _identity): return {"status": "completed"}
        def close(self): pass

    return execute_cycle(store, claimed, endpoint=ChatEndpoint("http://127.0.0.1:9/v1", "synthetic", ""), session_factory=Session)


def _set(store, goal_id, state, detail, summary="NOTHING_NEW"):
    with store.connect() as db:
        db.execute("UPDATE goals SET state=?,detail=?,checkpoint=?,lease=NULL WHERE id=?", (state, detail, json.dumps({"summary": summary}), goal_id))


def test_a_watch_check_that_finds_nothing_ends_after_one_round_even_if_it_says_continue(tmp_path):
    store, _ = _watch(tmp_path)
    first = enqueue_due(store, time.time() + 10)[0]
    assert watch_run(store, first)
    done = _cycle(store, store.claim(), "NOTHING_NEW", decision="continue")
    assert done["state"] == "completed" and done["detail"] == "Nothing new; closed automatically"


def test_a_watch_check_with_a_finding_is_kept_for_the_owner(tmp_path):
    store, _ = _watch(tmp_path)
    enqueue_due(store, time.time() + 10)
    done = _cycle(store, store.claim(), "Today is 18 December: draft follow-up for the supplier ready", decision="ready_for_review")
    assert done["state"] == "ready_for_review"


def test_an_ordinary_task_saying_nothing_new_is_not_closed(tmp_path):
    from test_native_goals import create
    store = GoalStore(tmp_path / "goals.sqlite")
    create(store, tmp_path, sandbox="read-only")
    goal = store.claim()
    assert not watch_run(store, goal["id"])
    assert _cycle(store, goal, "NOTHING_NEW", decision="continue")["state"] != "completed"


def test_a_quiet_check_that_ran_out_of_allowance_no_longer_kills_the_reminder(tmp_path):
    # The real case: the 8 Dec check looped until its allowance ran out, paused, and every later day waited behind it.
    store, _ = _watch(tmp_path)
    t = time.time() + 10
    first = enqueue_due(store, t)[0]
    _set(store, first, "paused", "Cumulative goal budget reached")
    second = enqueue_due(store, t + 86401)
    assert len(second) == 1 and store.get(first)["state"] == "completed"


@pytest.mark.parametrize("state,detail,summary", [
    ("paused", "Paused by user", "NOTHING_NEW"),                    # the owner held it
    ("paused", "Cumulative goal budget reached", "Found the mail"),  # it found something
    ("queued", "Goal queued in shared ledger", "NOTHING_NEW"),      # still working
])
def test_a_held_or_working_or_finding_check_still_waits(tmp_path, state, detail, summary):
    store, _ = _watch(tmp_path)
    t = time.time() + 10
    first = enqueue_due(store, t)[0]
    _set(store, first, state, detail, summary)
    assert enqueue_due(store, t + 86401) == [] and store.get(first)["state"] == state


def test_quiet_leftover_rules():
    row = lambda state, detail, summary="NOTHING_NEW": {"state": state, "detail": detail, "checkpoint": json.dumps({"summary": summary})}
    assert quiet_watch_leftover(row("ready_for_review", ""))
    assert quiet_watch_leftover(row("blocked", "Two cycles produced no new recorded progress"))
    assert not quiet_watch_leftover(row("paused", "Paused by user"))
    assert not quiet_watch_leftover(row("stopped", "Stopped by user"))
    assert not quiet_watch_leftover(row("paused", "Cumulative goal budget reached", "Mail from GST"))


def test_a_one_time_reminder_lands_on_its_date_and_time():
    now = datetime.datetime(2026, 12, 15, 10, 0).timestamp()
    first, _ = native_team._first_run("once", "10:30", now, on="2026-12-18")
    assert datetime.datetime.fromtimestamp(first) == datetime.datetime(2026, 12, 18, 10, 30)
    assert datetime.datetime.fromtimestamp(native_team._first_run("once", "", now, on="2026-12-18")[0]).hour == 9
    for on, at, match in [("", "09:00", "YYYY-MM-DD"), ("18-12-2026", "09:00", "YYYY-MM-DD"), ("2026-02-30", "09:00", "does not exist"),
                          ("2026-12-14", "09:00", "already passed"), ("2028-01-01", "09:00", "within the next year"), ("2026-12-18", "25:00", "HH:MM")]:
        with pytest.raises(ValueError, match=match):
            native_team._first_run("once", at, now, on=on)
