"""A job must never sit stopped with nobody told: it carries on by itself when it can, asks when it needs to, and reports
what it cannot get past. 29 Dec 2026: one PC's jobs had paused 34 times waiting for a tap, some blocked for over a week."""
import json
import time

from smara import crm_desk, native_background, native_stuck
from smara.native_goals import ALLOWANCE_DETAIL, AUTO_MORE, GoalStore
from test_native_goals import checkpoint, create


def spend(store, identity):
    """Uses up the job's allowance the way a long cycle does, and ends the cycle."""
    goal = store.claim(identity)
    store.finish(goal, checkpoint(decision="continue", summary="Half way"), "queued", "Half way", allowance=True)
    return store.get(identity)


def test_a_job_out_of_allowance_carries_on_by_itself_then_asks(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    job = create(store, tmp_path, objective="Find the cheapest train")
    for turn in range(AUTO_MORE):
        assert spend(store, job)["state"] == "paused"
        assert store.carry_on() == [job] and store.get(job)["state"] == "queued"
    last = spend(store, job)
    assert store.carry_on() == [] and store.get(job)["state"] == "paused" and last["needs_more"] and last["detail"] == ALLOWANCE_DETAIL


def test_old_pauses_owner_pauses_and_phone_tasks_are_left_alone(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    old = create(store, tmp_path, objective="Old search")
    spend(store, old)
    assert store.carry_on(now=time.time() + 3600) == []                 # paused long ago: it stays as the owner left it
    mine = create(store, tmp_path, objective="Mine")
    store.action({"action": "pause", "id": mine})
    phone = create(store, tmp_path, objective="From the phone")
    with store.connect() as db:
        store.set_meta(db, "hosted_tasks", {phone: "task-1"})
    spend(store, phone)
    moved = store.carry_on()
    assert mine not in moved and phone not in moved and store.get(phone)["state"] == "paused"


def test_a_job_cut_off_by_a_restart_carries_on_once_and_is_told_it_was(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    job = create(store, tmp_path, objective="Send the three reminders")
    stopped = create(store, tmp_path, objective="Stopped one")
    store.claim(job)
    store.action({"action": "stop", "id": stopped})
    store.recover()
    assert store.get(job)["state"] == "paused"
    assert store.resume_interrupted() == [job]
    after = store.get(job)
    assert after["state"] == "queued" and after["checkpoint"]["restarted"] is True and store.get(stopped)["state"] == "stopped"
    store.claim(job)
    store.recover()                                                     # cut off again: now the owner decides
    assert store.resume_interrupted() == [] and store.get(job)["state"] == "paused"


def test_a_repeat_is_not_held_by_an_unaccepted_or_stuck_run(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    native_background.initialize(store)
    spec = store.get(create(store, tmp_path, objective="Daily prices"))["spec"]
    now = time.time()
    with store.connect() as db:
        db.execute("INSERT INTO goal_schedules(id,name,spec,enabled,due,interval,max_runs,runs,goal_id,detail,watch) "
                   "VALUES('s1','Prices',?,1,?,86400,30,0,NULL,'',0)", (json.dumps(spec), now - 1))
    first = native_background.enqueue_due(store, now)
    assert len(first) == 1
    assert native_background.enqueue_due(store, now + 90000) == []      # still queued: the next one waits for it
    goal = store.claim(first[0])
    store.finish(goal, checkpoint(), "ready_for_review", "Done")
    second = native_background.enqueue_due(store, now + 90000)          # nobody pressed Accept: the repeat still runs
    assert len(second) == 1
    store.finish(store.claim(second[0]), checkpoint(decision="blocked"), "blocked", "Needs a sign in")
    assert len(native_background.enqueue_due(store, now + 190000)) == 1


def test_the_phone_hears_once_about_each_job_that_waits(tmp_path, monkeypatch):
    sink = tmp_path / "phone.jsonl"
    monkeypatch.setenv(crm_desk.REPORT_SINK, str(sink))
    store = GoalStore(tmp_path / "goals.sqlite")
    stuck = create(store, tmp_path, objective="Renew the licence on the portal")
    store.finish(store.claim(stuck), checkpoint(decision="blocked", next_step="Clear the CAPTCHA on the portal"), "blocked",
                 "The form could not be opened")
    paused = create(store, tmp_path, objective="Paused by me")
    store.action({"action": "pause", "id": paused})
    phone = create(store, tmp_path, objective="Phone one")
    with store.connect() as db:
        store.set_meta(db, "hosted_tasks", {phone: "task-1"})
    store.finish(store.claim(phone), checkpoint(decision="blocked"), "blocked", "Needs you")
    assert native_stuck.tell(store) == 1 and native_stuck.tell(store) == 0
    told = [json.loads(line) for line in sink.read_text(encoding="utf-8").splitlines()]
    assert len(told) == 1 and "Renew the licence" in told[0]["text"] and "CAPTCHA" in told[0]["text"]


def test_when_the_phone_cannot_be_reached_it_is_tried_again(tmp_path, monkeypatch):
    monkeypatch.delenv(crm_desk.REPORT_SINK, raising=False)
    answers = iter(["", "phone"])
    monkeypatch.setattr(crm_desk, "_send_to_phone", lambda key, text: next(answers))
    store = GoalStore(tmp_path / "goals.sqlite")
    stuck = create(store, tmp_path, objective="Upload the return")
    store.finish(store.claim(stuck), checkpoint(decision="blocked"), "blocked", "Needs the GSTIN")
    assert native_stuck.tell(store) == 0 and native_stuck.tell(store) == 1


def test_a_watch_finding_is_shown_and_told_and_the_owners_pause_is_never_undone(tmp_path, monkeypatch):
    sink = tmp_path / "phone.jsonl"
    monkeypatch.setenv(crm_desk.REPORT_SINK, str(sink))
    store = GoalStore(tmp_path / "goals.sqlite")
    native_background.initialize(store)
    found = create(store, tmp_path, objective="Watch the portal for a notice")
    with store.connect() as db:
        db.execute("INSERT INTO goal_schedules(id,name,spec,enabled,due,interval,max_runs,runs,goal_id,detail,watch) "
                   "VALUES('w1','Notices','{}',1,?,900,30,1,?,'',1)", (time.time() + 900, found))
    store.finish(store.claim(found), checkpoint(), "ready_for_review", "A notice arrived")
    assert store.watches_holding() == {found}
    assert native_stuck.tell(store, now=time.time()) == 0                       # they may be looking at it right now
    assert native_stuck.tell(store, now=time.time() + 700) == 1
    assert "watch found something" in sink.read_text(encoding="utf-8")
    mine = create(store, tmp_path, objective="At its limit and paused by me", max_requests=1)
    goal = store.claim(mine)
    store.reserve(goal, 1)
    store.action({"action": "pause", "id": mine})
    store.finish(goal, checkpoint(), "paused", "Supervisor stopped; resume explicitly")
    assert store.carry_on() == [] and store.resume_interrupted() == [] and store.get(mine)["detail"] == "Paused by user"
