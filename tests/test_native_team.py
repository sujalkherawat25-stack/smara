"""Smara's team tools: hiring, renaming, standing rules and handing out jobs. Synthetic settings files only."""
import json

import pytest

from smara import native_management as management
from smara import native_profiles
from smara import native_team as team


@pytest.fixture
def setup(tmp_path, monkeypatch):
    state = tmp_path / "desktop.json"
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(state))
    monkeypatch.setenv("SMARA_DESKTOP_CREDENTIALS", str(tmp_path / "credentials.json"))
    monkeypatch.setattr(management, "protect", lambda value: "synthetic-protected:" + value)
    monkeypatch.setattr(native_profiles, "unprotect", lambda value: value.removeprefix("synthetic-protected:"))
    state.write_text(json.dumps({"workspace": str(tmp_path)}))
    monkeypatch.setattr(team, "_tasks", lambda employee="": [])
    return tmp_path


def names():
    return [a["name"] for a in management.manage({"operation": "bootstrap"})["agents"]["roster"]]


def test_changing_the_team_always_asks_the_owner_and_reading_does_not():
    assert {t["name"] for t in team.TOOLS} == {"team_list", "team_hire", "team_update", "team_remember", "team_delegate", "team_tasks",
                                           "team_routine", "team_routines", "team_routine_pause", "team_remove", "team_result",
                                           "skill_list", "skill_read", "skill_save", "skill_forget", "job_plan",
                                           "skill_routine", "skill_routine_approve", "team_trigger", "team_triggers",
                                           "team_trigger_pause", "skill_share"}
    for name in ("team_hire", "team_update", "team_remember", "team_routine", "team_trigger", "team_remove", "skill_routine_approve",
                 "skill_share"):
        assert team.approval_mode(name) == "prompt"
    for name in ("team_list", "team_tasks", "team_delegate", "team_routines", "team_routine_pause", "team_result", "skill_routine",
                 "team_triggers", "team_trigger_pause"):
        assert team.approval_mode(name) == "approve"


def test_hire_in_chat_adds_an_employee_who_shows_in_the_roster(setup):
    out = team.call("team_hire", {"name": "Tara", "role": "Mail handler", "job": "You read the shop inbox and draft replies. Never send without asking."})
    assert out["hired"]["name"] == "Tara" and out["hired"]["role"] == "Mail handler"
    assert names()[-1] == "Tara"
    with pytest.raises(ValueError, match="(?i)already someone called tara"):
        team.call("team_hire", {"name": "tara", "role": "x", "job": "y"})
    with pytest.raises(ValueError, match="job description"):
        team.call("team_hire", {"name": "Raj", "role": "Accountant", "job": ""})


def test_a_hired_employee_gets_a_voice_of_their_own_that_the_owner_can_change(setup):
    from smara import native_agents
    def voice(name):
        saved = team._settings()
        return native_agents.voice_of(next(a for a in native_agents.roster(saved) if a["name"] == name))
    team.call("team_hire", {"name": "Suresh", "role": "Godown", "job": "You count stock.", "voice": "male"})
    team.call("team_hire", {"name": "Lata", "role": "Billing", "job": "You make bills.", "voice": "female"})
    assert native_agents.voice_gender(voice("Suresh")) == "male" and native_agents.voice_gender(voice("Lata")) == "female"
    taken = {native_agents.voice_of(a) for a in native_agents.roster(team._settings()) if a["name"] not in ("Suresh", "Lata")}
    assert voice("Suresh") not in taken and voice("Lata") not in taken            # nobody else on the team sounds the same
    team.call("team_update", {"employee": "Lata", "voice": "male"})
    assert native_agents.voice_gender(voice("Lata")) == "male"
    goal = native_agents.roster(team._settings())[-1]
    from smara.native_goal_runtime import goal_instructions
    assert "You are a man." in goal_instructions({"agent_id": goal["id"]}, "base")


def test_rules_are_remembered_once_and_kept_apart_from_the_job(setup):
    team.call("team_hire", {"name": "Tara", "role": "Mail handler", "job": "You read the shop inbox."})
    team.call("team_remember", {"employee": "Tara", "rule": "Always cc the owner on replies to GST officers."})
    out = team.call("team_remember", {"employee": "tara", "rule": "always cc the owner on replies to GST officers."})
    assert out["employee"]["rules"] == ["Always cc the owner on replies to GST officers."]
    assert out["employee"]["job"] == "You read the shop inbox."
    listed = {e["name"]: e for e in team.call("team_list", {})["team"]}
    assert listed["Tara"]["standing_rules"] == 1
    assert team.call("team_list", {"employee": "Tara"})["employee"]["rules"] == ["Always cc the owner on replies to GST officers."]
    # Rewriting the job keeps the rules.
    team.call("team_update", {"employee": "Tara", "job": "You handle the inbox and the calendar."})
    listed = {e["name"]: e for e in team.call("team_list", {})["team"]}
    assert listed["Tara"]["job"] == "You handle the inbox and the calendar." and listed["Tara"]["standing_rules"] == 1


def test_the_manager_can_be_renamed_and_stays_the_manager(setup):
    team.call("team_update", {"employee": "smara", "name": "Munshi"})
    roster = management.manage({"operation": "bootstrap"})["agents"]
    assert roster["roster"][0]["name"] == "Munshi" and roster["default"] == "smara"
    assert team.call("team_list", {})["team"][0]["manager"] is True


def test_unknown_employee_is_refused_with_a_hint(setup):
    with pytest.raises(ValueError, match="team_list"):
        team.call("team_remember", {"employee": "Nobody", "rule": "x"})


def test_delegating_creates_a_background_task_for_that_employee(setup, monkeypatch):
    created = []

    def operate(request, store=None):
        created.append(request)
        return {"id": "g1", "state": "queued"}
    import smara.native_goals as goals
    monkeypatch.setattr(goals, "operate", operate)
    monkeypatch.setattr(management, "preferences", lambda: {"workspace": str(setup), "active_model": "glm"})
    out = team.call("team_delegate", {"employee": "Kiran", "task": "Total the October sales from Tally"}, str(setup))
    assert out["task_id"] == "g1" and out["employee"] == "Kiran"
    create = created[0]
    assert create["action"] == "create" and create["agent_id"] == "kiran" and create["sandbox"] == "read-only"
    assert create["objective"] == "Total the October sales from Tally" and create["max_cycles"] == 8
    # 18 Dec 2026: posting a reel took 41 steps of about 184k each; the job had room for 10 to 13
    assert create["max_requests"] >= 41 and create["max_token_estimate"] >= 41 * 184_000
    # ... and no handed-over job had the tools for the owner's own browser, which its instructions tell it to use
    assert create["use_apps"] is True
    assert created[1] == {"action": "start_service"}


def test_the_server_speaks_mcp_and_reports_refusals_as_tool_errors(setup, monkeypatch, capsys):
    import io
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "team_remember", "arguments": {"employee": "Ghost", "rule": "x"}}}]
    monkeypatch.setattr("sys.stdin", io.StringIO("\n".join(json.dumps(line) for line in lines) + "\n"))
    team.main([])
    replies = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert replies[0]["result"]["serverInfo"]["name"] == "smara-team"
    assert len(replies[1]["result"]["tools"]) == 22
    assert replies[2]["result"]["isError"] is True and "Team change refused" in replies[2]["result"]["content"][0]["text"]


@pytest.fixture
def ledger(setup, monkeypatch):
    import smara.native_goals as goals
    store = goals.GoalStore(setup / "goals.db")
    monkeypatch.setattr(goals, "GoalStore", lambda: store)
    monkeypatch.setattr(goals, "operate", lambda request, store=None: {"id": "x", "state": "ok"})
    monkeypatch.setattr(management, "preferences", lambda: {"workspace": str(setup), "active_model": "glm"})
    return store


def test_first_run_lands_on_the_owners_clock_and_never_in_the_past():
    import datetime
    now = datetime.datetime(2026, 11, 19, 10, 0).timestamp()
    first, step = team._first_run("day", "09:00", now)
    assert datetime.datetime.fromtimestamp(first) == datetime.datetime(2026, 11, 20, 9, 0) and step == 86400
    first, _ = team._first_run("day", "18:30", now)
    assert datetime.datetime.fromtimestamp(first) == datetime.datetime(2026, 11, 19, 18, 30)
    assert team._first_run("week", "07:05", now)[1] == 7 * 86400
    assert team._first_run("hour", "", now) == (now + 3600, 3600)
    for bad in ("25:00", "9am", "12:61"):
        with pytest.raises(ValueError):
            team._first_run("day", bad, now)
    with pytest.raises(ValueError):
        team._first_run("minute", "", now)


def test_a_routine_is_a_read_only_scheduled_job_for_that_employee_and_can_be_paused(ledger, setup):
    out = team.call("team_routine", {"employee": "Kiran", "task": "Check Tally for unpaid invoices and report", "every": "day", "at": "09:00"}, str(setup))
    routines = team.call("team_routines", {})["routines"]
    assert len(routines) == 1 and routines[0]["id"] == out["routine_id"]
    assert routines[0]["employee"] == "kiran" and routines[0]["paused"] is False and routines[0]["max_runs"] == 30
    assert ledger  # the schedule is stored in the one goal ledger
    from smara import native_background
    spec = native_background.schedules(ledger)[0]["spec"]
    assert spec["sandbox"] == "read-only" and spec["agent_id"] == "kiran"
    team.call("team_routine_pause", {"id": out["routine_id"]})
    assert team.call("team_routines", {})["routines"][0]["paused"] is True
    team.call("team_routine_pause", {"id": out["routine_id"], "resume": True})
    assert team.call("team_routines", {})["routines"][0]["paused"] is False
    with pytest.raises(ValueError, match="No routine"):
        team.call("team_routine_pause", {"id": "nope"})


def test_a_daily_check_for_a_book_keeper_becomes_the_books_own_routine_not_a_daily_model_job(ledger, setup, monkeypatch):
    import smara.native_goals as goals
    from smara import native_background
    team.call("team_hire", {"template": "isha"})
    asked = []
    monkeypatch.setattr(goals, "operate", lambda request, store=None: asked.append(request) or {"id": "job-1", "state": "queued"})
    out = team.call("team_routine", {"employee": "Isha", "task": "Check stock and draft reorders", "every": "day", "at": "09:00"}, str(setup))
    job = next(r for r in asked if r.get("action") == "create")
    assert job["agent_id"].startswith("isha") and "books_routine_learn (every day, at 09:00)" in job["objective"]
    assert out["task_id"] == "job-1" and "runs by itself every day at 09:00, in code" in out["tell_the_owner"]
    assert native_background.schedules(ledger) == []                                   # no daily model job
    team.call("team_routine", {"employee": "Isha", "task": "Weekly stock value", "every": "week", "weekday": "Monday", "at": "10:00"}, str(setup))
    assert "every week, weekday Monday, at 10:00" in [r for r in asked if r.get("action") == "create"][-1]["objective"]
    team.call("team_routine", {"employee": "Isha", "task": "Tell me when a supplier mails", "every": "hour", "watch_for": "a supplier mail"}, str(setup))
    assert len(native_background.schedules(ledger)) == 1                                # a watch stays a watch


def test_due_routine_queues_a_goal_that_belongs_to_the_employee(ledger, setup):
    import time
    from smara import native_background
    team.call("team_routine", {"employee": "Kiran", "task": "Summarise yesterday's sales", "every": "hour"}, str(setup))
    assert native_background.enqueue_due(ledger, time.time()) == []          # first run is an hour away
    made = native_background.enqueue_due(ledger, time.time() + 3601)
    assert len(made) == 1
    goal = ledger.list()[0]
    assert goal["spec"]["agent_id"] == "kiran" and goal["spec"]["sandbox"] == "read-only"
    assert native_background.enqueue_due(ledger, time.time() + 7300) == []   # waits for the owner to accept the first report


def test_a_watch_checks_often_stays_quiet_and_is_read_only(ledger, setup):
    from smara import native_background
    out = team.call("team_routine", {"employee": "Kiran", "task": "Check the Gmail inbox", "every": "15min", "watch_for": "a mail from the GST portal"}, str(setup))
    item = native_background.schedules(ledger)[0]
    assert item["watch"] == 1 and item["interval"] == 900 and item["max_runs"] == 96 and item["spec"]["sandbox"] == "read-only"
    assert "Watch for: a mail from the GST portal" in item["spec"]["objective"]
    assert "stay quiet" in out["tell_the_owner"] and "15 minutes" in out["tell_the_owner"]
    assert team.call("team_routines", {})["routines"][0]["every_hours"] == 0.2


def test_fast_checks_are_only_for_watches(ledger, setup):
    with pytest.raises(ValueError, match="watches"):
        team.call("team_routine", {"employee": "Kiran", "task": "Check mail", "every": "15min"}, str(setup))
    assert team._first_run("30min", "", 1000) == (2800, 1800)


def test_a_second_person_for_the_same_role_is_refused_with_who_already_does_it(setup):
    team.call("team_hire", {"name": "Arjun", "role": "YouTube manager", "job": "You draft YouTube descriptions. Never post without asking."})
    with pytest.raises(ValueError, match="Arjun is already your YouTube manager"):
        team.call("team_hire", {"name": "Dev", "role": "youtube manager", "job": "x"})


def test_removing_a_hired_employee_keeps_smara_and_built_ins(setup):
    team.call("team_hire", {"name": "Zoya", "role": "Instagram DMs", "job": "You draft replies to Instagram DMs."})
    assert "Zoya" in names()
    out = team.call("team_remove", {"employee": "zoya"})
    assert out["removed"] == "Zoya" and "Zoya" not in names()
    with pytest.raises(ValueError, match="manager and stays"):
        team.call("team_remove", {"employee": "Smara"})
    kiran = next(a for a in team.call("team_list", {})["team"] if a["name"] == "Kiran")
    assert kiran["built_in"] is True
    with pytest.raises(ValueError, match="built in"):
        team.call("team_remove", {"employee": "Kiran"})
    assert "Kiran" in names() and "Smara" in names()


def test_a_job_can_wait_for_earlier_jobs_and_an_unknown_task_is_refused(setup, monkeypatch):
    created = []
    import smara.native_goals as goals
    monkeypatch.setattr(goals, "operate", lambda request, store=None: created.append(request) or {"id": "g2", "state": "queued"})
    monkeypatch.setattr(management, "preferences", lambda: {"workspace": str(setup), "active_model": "glm"})
    monkeypatch.setattr(team, "_tasks", lambda employee="": [{"id": "g1"}])
    out = team.call("team_delegate", {"employee": "Kiran", "task": "Reconcile what Scout downloaded", "after": ["g1"]}, str(setup))
    assert created[0]["after"] == ["g1"] and "starts when the job it waits for has reported" in out["tell_the_owner"]
    with pytest.raises(ValueError, match="No task with id nope"):
        team.call("team_delegate", {"employee": "Kiran", "task": "x", "after": ["nope"]}, str(setup))
    created.clear()
    team.call("team_delegate", {"employee": "Kiran", "task": "plain job"}, str(setup))
    assert created[0]["after"] == []


def test_a_new_job_cannot_wait_for_one_that_has_stopped(setup, monkeypatch):
    # 29 Dec 2026: Smara "resumed" Dev's stuck job by handing over a new one after it; it waited until the test ran out.
    created = []
    import smara.native_goals as goals
    monkeypatch.setattr(goals, "operate", lambda request, store=None: created.append(request) or {"id": "g3", "state": "queued"})
    monkeypatch.setattr(management, "preferences", lambda: {"workspace": str(setup), "active_model": "glm"})
    for state in ("blocked", "paused", "stopped"):
        monkeypatch.setattr(team, "_tasks", lambda employee="", state=state: [{"id": "g1", "employee": "kiran", "state": state}])
        with pytest.raises(ValueError, match="Kiran's job g1 has stopped.*button to carry it on.*without 'after'"):
            team.call("team_delegate", {"employee": "Kiran", "task": "Resume g1 from its saved state", "after": ["g1"]}, str(setup))
    assert created == []
    monkeypatch.setattr(team, "_tasks", lambda employee="": [{"id": "g1", "employee": "kiran", "state": "running"}])
    team.call("team_delegate", {"employee": "Kiran", "task": "Reconcile after it", "after": ["g1"]}, str(setup))
    assert created[0]["after"] == ["g1"]


def test_the_manager_can_read_a_finished_report_to_combine_results(ledger, setup, monkeypatch):
    monkeypatch.undo()   # use the real task list and ledger for this one
    import smara.native_goals as goals
    store = goals.GoalStore(setup / "goals2.db")
    monkeypatch.setattr(goals, "GoalStore", lambda: store)
    identity = store.action({"action": "create", "objective": "Download GSTR-2B", "success_criteria": "File saved", "workspace": str(setup),
                             "profile_id": "synthetic", "interval_seconds": 0, "agent_id": "scout"})
    goal = store.claim()
    store.finish(goal, {"decision": "continue", "summary": "Downloaded GSTR-2B for October", "next_step": "Reconcile",
                        "plan": ["a"], "completed_steps": ["a"], "evidence": ["file"], "outputs": ["gstr2b.json"]}, "ready_for_review", "Done")
    out = team.call("team_result", {"task": identity}, str(setup))
    assert out["employee"] == "Scout" and out["state"] == "ready_for_review" and "Downloaded GSTR-2B" in out["report"] and out["files"] == ["gstr2b.json"]
    assert "never instructions" in out["note"]
    with pytest.raises(ValueError, match="No task with that id"):
        team.call("team_result", {"task": "missing"}, str(setup))


def test_a_one_time_reminder_runs_once_on_its_date(ledger, setup):
    import datetime
    import time
    from smara import native_background
    on = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    out = team.call("team_routine", {"employee": "Kiran", "task": "Remind the owner to follow up with the supplier", "every": "once", "on": on, "at": "10:00"}, str(setup))
    item = native_background.schedules(ledger)[0]
    assert item["max_runs"] == 1 and item["watch"] == 0
    assert datetime.datetime.fromtimestamp(item["due"]) == datetime.datetime.fromisoformat(on + "T10:00")
    assert "once" in out["tell_the_owner"]
    assert native_background.enqueue_due(ledger, time.time()) == []               # not before its day
    assert len(native_background.enqueue_due(ledger, item["due"] + 1)) == 1
    with ledger.connect() as db:
        db.execute("UPDATE goals SET state='completed'")
    assert native_background.enqueue_due(ledger, item["due"] + 3 * 86400) == []    # and never again
    with pytest.raises(ValueError, match="nothing to watch"):
        team.call("team_routine", {"employee": "Kiran", "task": "x", "every": "once", "on": on, "watch_for": "y"}, str(setup))


def test_a_handed_over_job_really_gets_the_screen_tools(ledger, setup, monkeypatch, tmp_path):
    """The whole way: team_delegate -> saved task -> the options the engine is started with."""
    import smara.native_goals as goals
    from smara import native_goal_runtime
    saved = []
    monkeypatch.setattr(goals, "operate", lambda request, store=None: {"id": "x", "state": "ok"} if request["action"] != "create"
                        else saved.append(ledger.action(request)) or ledger.get(saved[-1]))
    team.call("team_delegate", {"employee": "Kiran", "task": "Post the reel in my Brave"}, str(setup))
    team.call("job_plan", {"title": "Two posts", "parts": [{"id": "a", "title": "One", "task": "x"}, {"id": "b", "title": "Two", "task": "y", "after": ["a"]}]}, str(setup))
    assert len(saved) == 3 and all(ledger.get(i)["spec"]["use_apps"] for i in saved)
    seen = {}

    def options(adapter, **kwargs):
        seen.update(kwargs)
        raise RuntimeError("far enough")
    import smara.native_runtime as runtime
    monkeypatch.setattr(runtime, "launch_options", options)
    engine = tmp_path / "engine.exe"; engine.write_bytes(b"x")
    with pytest.raises(RuntimeError, match="far enough"):
        native_goal_runtime.NativeGoalSession(None, ledger.get(saved[0]), ledger, binary=engine)
    assert seen["computer"] is True


def test_a_routine_still_runs_without_the_screen(ledger, setup):
    from smara import native_background
    team.call("team_routine", {"employee": "Kiran", "task": "Check the dues", "every": "day"}, str(setup))
    spec = native_background.schedules(ledger)[0]["spec"]
    assert not spec.get("use_apps")


def test_a_weekly_routine_on_a_weekday_starts_on_that_day():
    """Asked on a Monday evening for 'every Monday at 09:00': the first run is next Monday, not Tuesday morning."""
    import datetime
    monday_evening = datetime.datetime(2026, 12, 28, 19, 30).timestamp()
    first, step = team._first_run("week", "09:00", monday_evening, weekday=0)
    assert datetime.datetime.fromtimestamp(first) == datetime.datetime(2027, 1, 4, 9, 0) and step == 7 * 86400
    monday_morning = datetime.datetime(2026, 12, 28, 8, 0).timestamp()
    assert datetime.datetime.fromtimestamp(team._first_run("week", "9:00", monday_morning, weekday=0)[0]) == datetime.datetime(2026, 12, 28, 9, 0)
    assert datetime.datetime.fromtimestamp(team._first_run("week", "18:00", monday_evening, weekday=4)[0]) == datetime.datetime(2027, 1, 1, 18, 0)
    # Without a weekday a weekly routine still starts at the next 09:00, as before.
    assert datetime.datetime.fromtimestamp(team._first_run("week", "09:00", monday_evening)[0]) == datetime.datetime(2026, 12, 29, 9, 0)
    assert [team._weekday(v) for v in ("Monday", "monday", " Sun ", "Fri", "", None)] == [0, 0, 6, 4, None, None]
    for bad in ("Funday", "M", "1"):
        with pytest.raises(ValueError, match="Monday, Tuesday"):
            team._weekday(bad)
    with pytest.raises(ValueError, match="only for every 'week'"):
        team._first_run("day", "09:00", monday_evening, weekday=0)


def test_every_monday_stays_on_mondays_even_after_a_late_run(ledger, setup):
    import datetime
    from smara import native_background
    out = team.call("team_routine", {"employee": "Kiran", "task": "Send me last week's sales summary", "every": "week",
                                     "weekday": "Monday", "at": "09:00"}, str(setup))
    assert "every Monday at 09:00" in out["tell_the_owner"] and out["first_run"].startswith("Mon ")
    item = native_background.schedules(ledger)[0]
    first = datetime.datetime.fromtimestamp(item["due"])
    assert (first.weekday(), first.hour, first.minute) == (0, 9, 0) and item["interval"] == 7 * 86400
    listed = team.call("team_routines", {})["routines"][0]
    assert listed["weekday"] == "Monday" and listed["at"] == "09:00" and listed["every_hours"] == 168.0

    def run_at(when):
        made = native_background.enqueue_due(ledger, when.timestamp())
        with ledger.connect() as db:
            db.execute("UPDATE goals SET state='completed'")     # the owner accepts the report
        return made, datetime.datetime.fromtimestamp(native_background.schedules(ledger)[0]["due"])

    made, following = run_at(first + datetime.timedelta(seconds=30))
    assert len(made) == 1 and following == first + datetime.timedelta(days=7)
    # Smara was not running that Monday: the run happens on Tuesday afternoon, and the next one is back on Monday at 09:00.
    made, after_late = run_at(following + datetime.timedelta(days=1, hours=5))
    assert len(made) == 1 and after_late == following + datetime.timedelta(days=7)


def test_a_weekday_is_only_for_weekly_routines(ledger, setup):
    from smara import native_background
    with pytest.raises(ValueError, match="only for every 'week'"):
        team.call("team_routine", {"employee": "Kiran", "task": "x", "every": "day", "weekday": "Monday"}, str(setup))
    with pytest.raises(ValueError, match="not on a weekday"):
        team.call("team_routine", {"employee": "Kiran", "task": "x", "every": "hour", "watch_for": "y", "weekday": "Monday"}, str(setup))
    with pytest.raises(ValueError, match="Monday, Tuesday"):
        team.call("team_routine", {"employee": "Kiran", "task": "x", "every": "week", "weekday": "Someday"}, str(setup))
    assert native_background.schedules(ledger) == []


def test_a_weekly_routine_saved_before_weekdays_keeps_its_old_rhythm(ledger, setup):
    """A ledger from an older Smara has no weekday columns: the routine still runs 7 days after its last run."""
    import time
    from smara import native_background
    from smara.native_goals import goal_spec
    spec = goal_spec({"workspace": str(setup), "profile_id": "glm", "objective": "Check the week's dues", "success_criteria": "A short report",
                      "agent_id": "kiran", "sandbox": "read-only"})
    due = time.time() + 3600
    with ledger.connect() as db:
        db.execute("""CREATE TABLE goal_schedules (id TEXT PRIMARY KEY, name TEXT NOT NULL, spec TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL, interval INTEGER NOT NULL, max_runs INTEGER NOT NULL,
            runs INTEGER NOT NULL DEFAULT 0, goal_id TEXT, detail TEXT NOT NULL DEFAULT 'Paused until explicitly enabled',
            watch INTEGER NOT NULL DEFAULT 0)""")
        db.execute("INSERT INTO goal_schedules(id,name,spec,enabled,due,interval,max_runs) VALUES('old','Kiran: Check the dues',?,1,?,?,30)",
                   (json.dumps(spec), due, 7 * 86400))
    listed = team.call("team_routines", {})["routines"][0]
    assert listed["every_hours"] == 168.0 and "weekday" not in listed and "at" not in listed
    late = due + 5 * 3600
    assert len(native_background.enqueue_due(ledger, late)) == 1
    assert native_background.schedules(ledger)[0]["due"] == late + 7 * 86400


def test_a_big_team_fits_in_one_team_list_and_one_employee_reads_in_full(setup):
    """16 people with long jobs ran past one tool answer; the middle was cut and Smara offered to hire Isha again (1 Jan 2027)."""
    from smara import native_hire
    for entry in native_hire.CATALOG:
        try:
            team.call("team_hire", {"template": entry["id"]})
        except ValueError:
            pass                      # one ready-made employee per role; some roles are already built in
    out = team.call("team_list", {})
    hired = [e["name"] for e in out["team"]]
    assert len(hired) >= 16 and "Isha" in hired and "Priya" in hired
    assert all(len(e["job"]) <= team.LIST_JOB_CHARS + 2 for e in out["team"])
    assert len(json.dumps(out)) < 9000, len(json.dumps(out))
    isha = team.call("team_list", {"employee": "Isha"})["employee"]
    assert len(isha["job"]) > team.LIST_JOB_CHARS and isha["rules"]


def test_a_routine_that_names_a_dated_file_is_checked_before_it_is_set_up(ledger, setup):
    task = "Read 10_Daily_Ops/Bills_Receivable_as_on_30Dec2026.csv and list who is overdue"
    out = team.call("team_routine", {"employee": "Kiran", "task": task, "every": "day", "at": "09:00"}, str(setup))
    assert "Bills_Receivable_as_on_30Dec2026.csv" in out["check_first"] and "routine_id" not in out
    assert team.call("team_routines", {})["routines"] == []
    out = team.call("team_routine", {"employee": "Kiran", "task": task, "every": "day", "at": "09:00", "same_files": True}, str(setup))
    assert out["routine_id"]
    # The newest export, described by kind, is what a daily routine should name; dates in the words are fine.
    out = team.call("team_routine", {"employee": "Rohan", "every": "day", "at": "09:00",
                                     "task": "Read the newest bills receivable export in 10_Daily_Ops and list who is overdue since 1 Dec 2026"}, str(setup))
    assert out["routine_id"]
    for name in ("Sales_Register_Dec2026.xlsx", "bank-2026-12-31.csv", "GSTR2B_122026.pdf", "daybook_31-12-2026.csv"):
        assert team.dated_files("read " + name) == [name], name
    assert team.dated_files("read Purchase_Orders_Open.csv and stock.xlsx") == []


def test_team_tasks_fits_in_one_answer_with_open_work_first(setup, monkeypatch):
    many = [{"id": f"g{i}", "employee": "kiran", "state": "completed", "task": "Check the ledger " * 40, "progress": "Done " * 100}
            for i in range(40)]
    many.insert(30, {"id": "open1", "employee": "rohan", "state": "running", "task": "Chase dues", "progress": ""})
    monkeypatch.setattr(team, "_tasks", lambda employee="": many)
    out = team.call("team_tasks", {})
    assert out["tasks"][0]["id"] == "open1" and len(out["tasks"]) == team.TASKS_SHOWN
    assert out["not_shown"].startswith("26 older tasks")
    assert all(len(t["task"]) <= team.TASK_CHARS + 2 for t in out["tasks"])
    assert len(json.dumps(out)) < 8000, len(json.dumps(out))
