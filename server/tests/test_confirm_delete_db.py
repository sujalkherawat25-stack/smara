"""Every delete waits for the owner's tap: reminders, saved skills, closing invoices on import and delete-type buttons
on a website. The card shows what goes, read from the database, never from the model's words."""
import json
from uuid import uuid4

from test_agent_db import ScriptLLM, call, env, one, owner, say  # noqa: F401
from test_agent_v2_db import NIGHT, at

from src import clock
from src.agent import extras, skills
from src.agent.policy import SessionCtx, deletes, pre_tool_use, sensitive_step
from src.agent.tools import TOOL_NAMES
from src.ingest.dispatch import dispatch

SKILL = {"name": "weekly-gst-sheet", "description": "Use every Monday to build the weekly GST sheet for the CA.",
         "instructions": "1. Open the sales register. 2. Total each GST rate. 3. Send the Excel to the owner and say the totals."}


def test_delete_tools_always_need_the_owners_tap():
    t = SessionCtx("s", "t", "TRUSTED", files=("whatsapp:m:dues.xlsx",))
    v = lambda n, a: pre_tool_use(t, n, a, TOOL_NAMES)
    assert v("cancel_followup", {"task_id": "x"}).verdict == "approve"
    assert v("delete_skill", {"name": "x"}).verdict == "approve"
    imp = {"file_ref": "whatsapp:m:dues.xlsx", "mode": "import"}
    assert v("inspect_and_import_file", imp).verdict == "allow"                 # a plain import closes nothing
    assert v("inspect_and_import_file", {**imp, "close_missing": True}).verdict == "approve"
    assert v("inspect_and_import_file", {**imp, "mode": "inspect", "close_missing": True}).verdict == "allow"
    assert not deletes("schedule_followup", {}) and not deletes("save_skill", {})
    for trust in ("UNTRUSTED", "SYSTEM"):                                        # still no way in for a customer or a job
        assert pre_tool_use(SessionCtx("s", "t", trust, party_id="p"), "delete_skill", {"name": "x"}, TOOL_NAMES).verdict == "deny"


def test_delete_type_buttons_on_a_website_wait_for_the_owner():
    for words in ('button "Delete"', 'button "Remove"', 'button "Move to Trash"', 'menuitem "Move to bin"', 'button "Discard draft"',
                  'button "Clear all"', 'button "Clear browsing data"', 'button "Empty trash"', 'button "Uninstall"',
                  'button "Erase"', 'link "Deactivate account"', 'button "Delete file"'):
        assert sensitive_step({"action": "click", "selector": words}), words
    for words in ('button "Search"', 'link "Binders and files"', 'button "Add to cart"', 'link "Orders"'):
        assert not sensitive_step({"action": "click", "selector": words}), words
    # in Smara's own browser, where a plain page button runs on its own while a delete waits for the owner
    ctx = SessionCtx("s", "t", "TRUSTED", controls='[4] button "Delete"\n[5] button "Next"', url="https://x.example/")
    assert pre_tool_use(ctx, "browser_step", {"action": "click", "ref": 4}, TOOL_NAMES).verdict == "approve"
    assert pre_tool_use(ctx, "browser_step", {"action": "click", "ref": 5}, TOOL_NAMES).verdict == "allow"


async def test_cancelling_a_reminder_shows_it_and_waits_for_approve(env, monkeypatch):
    env.app.state.settings = NIGHT
    monkeypatch.setattr(clock, "now", lambda: at(11))
    ctx = SessionCtx(str(uuid4()), env.t.id, "TRUSTED")
    task = await extras.schedule_followup(env.app, ctx, {"instruction": "Remind the owner to file GSTR-1", "at_ist": "2026-11-04 15:30"})
    env.app.state.llm = ScriptLLM(call("cancel_followup", task_id=task["task_id"]),
                                  lambda m: say("Reminder hata diya." if json.loads(m[-1]["content"]).get("cancelled") else "Nahi hataya."))
    await dispatch(env.app, owner("d1", "GSTR wala reminder hata do"))
    card = env.app.state.wa.sent[-1]["interactive"]["body"]["text"]
    assert "Delete this reminder?" in card and "\"file GSTR-1\"" in card and "Remind the owner" not in card and "04 Nov 2026" in card
    assert (await one(env.pool, "select status from agent_tasks where id = %s", task["task_id"]))["status"] == "PENDING"   # not yet
    sid = (await one(env.pool, "select id from agent_sessions where status = 'WAITING_APPROVAL'"))["id"]
    await dispatch(env.app, owner("d2", button=f"ag_ok:{sid}"))
    assert (await one(env.pool, "select status from agent_tasks where id = %s", task["task_id"]))["status"] == "CANCELLED"
    assert env.app.state.wa.sent[-1]["text"]["body"] == "Reminder hata diya."


async def test_a_rejected_reminder_delete_keeps_the_reminder(env, monkeypatch):
    env.app.state.settings = NIGHT
    monkeypatch.setattr(clock, "now", lambda: at(11))
    ctx = SessionCtx(str(uuid4()), env.t.id, "TRUSTED")
    task = await extras.schedule_followup(env.app, ctx, {"instruction": "Call Ravi", "at_ist": "2026-11-04 15:30"})
    env.app.state.llm = ScriptLLM(call("cancel_followup", task_id=task["task_id"]), say("Theek hai, reminder rehne diya."))
    await dispatch(env.app, owner("r1", "Ravi wala reminder hata do"))
    sid = (await one(env.pool, "select id from agent_sessions where status = 'WAITING_APPROVAL'"))["id"]
    await dispatch(env.app, owner("r2", button=f"ag_no:{sid}"))
    assert (await one(env.pool, "select status from agent_tasks where id = %s", task["task_id"]))["status"] == "PENDING"


async def test_unknown_or_other_shops_reminder_gets_no_card(env, monkeypatch):
    env.app.state.settings = NIGHT
    monkeypatch.setattr(clock, "now", lambda: at(11))
    theirs = await extras.schedule_followup(env.app, SessionCtx(str(uuid4()), env.other.id, "TRUSTED"),
                                            {"instruction": "x", "at_ist": "2026-11-04 15:30"})
    llm = env.app.state.llm = ScriptLLM(call("cancel_followup", task_id=theirs["task_id"]), say("ok"))
    await dispatch(env.app, owner("u1", "reminder hata do"))
    assert "no pending reminder" in llm.last_tool_result()["error"]
    assert (await one(env.pool, "select status from agent_tasks where id = %s", theirs["task_id"]))["status"] == "PENDING"


async def test_deleting_a_skill_waits_for_approve(env):
    ctx = SessionCtx("s", env.t.id, "TRUSTED")
    await skills.save_skill(env.app, ctx, SKILL)
    delete = {"content": "", "tool_calls": [{"id": "c-del", "type": "function", "function": {     # call() takes `name` itself
        "name": "delete_skill", "arguments": json.dumps({"name": "weekly-gst-sheet"})}}]}
    env.app.state.llm = ScriptLLM(delete, say("Skill delete ho gayi."))
    await dispatch(env.app, owner("k1", "weekly gst wali skill delete karo"))
    card = env.app.state.wa.sent[-1]["interactive"]["body"]["text"]
    assert "Delete the saved skill “weekly-gst-sheet”?" in card and "weekly GST sheet" in card
    assert "weekly-gst-sheet" in await skills.own_skills(env.pool, env.t.id)
    sid = (await one(env.pool, "select id from agent_sessions where status = 'WAITING_APPROVAL'"))["id"]
    await dispatch(env.app, owner("k2", button=f"ag_ok:{sid}"))
    assert "weekly-gst-sheet" not in await skills.own_skills(env.pool, env.t.id)
