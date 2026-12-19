"""Whole tasks from the owner's phone to their own PC: queue, pick-up, approvals and codes through the chat, result back."""
import httpx
from fastapi import FastAPI
from test_agent_db import OWNER, env, one  # noqa: F401

from src.agent import policy, tools
from src.agent.policy import SessionCtx
from src.bridge import device, pc_tasks
from src.bridge.pc_tasks import router
from src.config import Settings
from src.ingest.dispatch import dispatch
from src.ingest.payload import InboundMessage

_n = iter(range(1, 10_000))


def api(env):
    app = FastAPI()
    app.state = env.app.state
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bridge.test")


async def pc(env) -> dict:
    code = await device.start_pairing(env.pool, env.t.id)
    got = await device.complete_pairing(env.pool, code, "Laptop")
    return {"Authorization": f"Bearer {got['token']}"}


def ctx(env, trust="TRUSTED"):
    return SessionCtx("00000000-0000-0000-0000-000000000001", env.t.id, trust)


def texts(env):
    return [m.get("text", {}).get("body") or m.get("interactive", {}).get("body", {}).get("text") for m in env.app.state.wa.sent
            if m.get("to") == OWNER]


def say(text):
    return InboundMessage(wamid=f"pct{next(_n)}", sender=OWNER, kind="text", text=text)


def tap(button):
    return InboundMessage(wamid=f"pct{next(_n)}", sender=OWNER, kind="interactive", button_id=button)


async def test_only_the_owner_can_send_and_only_with_a_connected_pc(env):
    assert "run_on_pc" in tools.TOOL_NAMES
    for trust in ("UNTRUSTED", "SYSTEM"):
        assert policy.pre_tool_use(ctx(env, trust), "run_on_pc", {"task": "x"}, tools.TOOL_NAMES).verdict == "deny"
    assert "Sign in" in (await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "download my GST report"}))["error"]
    env.app.state.settings = Settings(**{**env.app.state.settings.__dict__, "pc_browser_tenants": ""})
    await pc(env)
    assert "cannot use a PC" in (await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "download my GST report"}))["error"]


async def test_the_pc_counts_as_online_only_while_its_task_worker_asks_for_work(env):
    headers = await pc(env)                                     # the device token is in use (the browser helper shares it)
    out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "list my Downloads folder"})
    assert out["task_id"] and not out["pc_online"] and "not online" in out["note"]
    async with api(env) as http:
        got = (await http.post("/bridge/tasks/next?wait=0", headers=headers)).json()   # the worker asks: it takes the task
    assert got["task_id"] == out["task_id"]
    assert (await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "list my Desktop folder"}))["pc_online"]
    pc_tasks._worker_polls(env.app)[str(env.t.id)] -= pc_tasks.WORKER_SEEN_S + 1    # the worker stopped asking
    assert not (await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "list my Music folder"}))["pc_online"]


async def test_a_task_goes_to_the_pc_asks_through_the_chat_and_reports_back(env):
    headers = await pc(env)
    async with api(env) as http:
        assert (await http.post("/bridge/tasks/next?wait=0", headers=headers)).json() == {}          # the worker is there
    out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "Download the October GST return PDF from the GST portal"})
    assert out["pc_online"] and out["task_id"]
    async with api(env) as http:
        got = (await http.post("/bridge/tasks/next?wait=0", headers=headers)).json()
        assert got["task_id"] == out["task_id"] and "GST" in got["task"]
        assert (await http.post("/bridge/tasks/next?wait=0", headers=headers)).json() == {}          # taken once
        tid = got["task_id"]
        await http.post(f"/bridge/tasks/{tid}/started", json={"goal_id": "g1"}, headers=headers)

        # an approval: a card with Allow / Deny on the phone; the tap goes back to the PC
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r1", "summary": "run: python fetch.py"}, headers=headers)
        card = env.app.state.wa.sent[-1]
        assert card["type"] == "interactive" and "python fetch.py" in card["interactive"]["body"]["text"]
        ask_id = card["interactive"]["action"]["buttons"][0]["reply"]["id"].split(":")[1]
        assert (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"] == []    # nothing yet
        await dispatch(env.app, tap(f"pc_ok:{ask_id}"))
        assert "Allowed" in texts(env)[-1]
        ans = (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"]
        assert ans == [{"task_id": tid, "request_id": "r1", "kind": "approval", "answer": "allow"}]
        assert (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"] == []    # handed over once

        # a one-time code: asked in the chat, the owner's reply goes to the PC (and is not logged or kept)
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r2", "kind": "otp", "summary": "GST portal login"},
                        headers=headers)
        assert "one-time code" in texts(env)[-1]
        await dispatch(env.app, say("482913"))
        assert texts(env)[-1] == "Code sent to your PC."
        ans = (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"]
        assert ans[0]["answer"] == "482913" and ans[0]["kind"] == "otp"
        assert (await one(env.pool, "select count(*) n from pc_task_asks where answer = '482913'"))["n"] == 0
        assert (await one(env.pool, "select count(*) n from chat_messages where content like '%%482913%%'"))["n"] == 0

        await http.post(f"/bridge/tasks/{tid}/result", json={"state": "done", "summary": "Saved GSTR3B_Oct.pdf"}, headers=headers)
        assert "Done on your PC" in texts(env)[-1] and "GSTR3B_Oct.pdf" in texts(env)[-1]
        assert (await one(env.pool, "select status from pc_tasks where id = %s", tid))["status"] == "done"


async def test_another_shops_pc_cannot_see_or_answer_this_shops_tasks(env):
    await pc(env)
    out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "organise my invoices folder"})
    code = await device.start_pairing(env.pool, env.other.id)
    other = {"Authorization": f"Bearer {(await device.complete_pairing(env.pool, code, 'Other PC'))['token']}"}
    async with api(env) as http:
        assert (await http.post("/bridge/tasks/next?wait=0", headers=other)).json() == {}
        r = await http.post(f"/bridge/tasks/{out['task_id']}/result", json={"state": "done", "summary": "x"}, headers=other)
        assert r.status_code == 404
        assert (await http.post("/bridge/tasks/next?wait=0")).status_code == 401


async def test_a_plain_number_is_a_normal_message_when_no_code_was_asked(env):
    from test_agent_db import ScriptLLM, say as llm_say
    env.app.state.llm = ScriptLLM(llm_say("ok"))
    await dispatch(env.app, say("482913"))
    assert texts(env)[-1] != "Code sent to your PC."


PC_ASK = ("Make a one page PDF summarizing the dues in dues.csv from downloads and save it to the phone task folder. "
          "Don't send the file to anyone.")


async def test_a_job_sent_to_the_pc_is_not_also_done_here(env):
    """The real case: "PDF" and "send" (in "don't send") made our own self-check order a second copy after the hand-off."""
    from test_agent_db import ScriptLLM, call, say as llm_say
    headers = await pc(env)
    llm = env.app.state.llm = ScriptLLM(call("run_on_pc", task="make the dues PDF on the laptop"),
                                        llm_say("Your laptop is on it. The result will come here."))
    await dispatch(env.app, say(PC_ASK))
    assert len(llm.seen) == 2                       # no self-check turned the reply back
    assert texts(env)[-1] == "Your laptop is on it. The result will come here."
    async with api(env) as http:
        task = (await http.post("/bridge/tasks/next?wait=0", headers=headers)).json()["task"]
        assert task.startswith("make the dues PDF on the laptop\n\nWhat the owner wrote")   # the PC also gets the owner's own words


async def test_doing_it_here_after_the_hand_off_is_turned_back(env):
    """Doing the job here is blocked once it is on the PC, and 'I have sent you the PDF' goes back for a rewrite: the claim check reads
    the hand-off receipt as backing 'started', not 'sent' (claim_check.SYSTEM). The check's model is faked here; its real-model cases
    are in evals/claims_across_people.py."""
    import json
    from test_agent_db import ScriptLLM, call, say as llm_say
    from src.agent import claim_check

    class Checked(ScriptLLM):
        async def json(self, system, user, **kw):
            if system != claim_check.SYSTEM or "sent you the PDF" not in json.loads(user)["reply"]:
                return {}
            return {"unbacked": [{"text": "I have sent you the PDF file", "why": "the job is on their PC; nothing was sent"}]}

    await pc(env)
    llm = env.app.state.llm = Checked(call("run_on_pc", task="make the dues PDF on the laptop"),
                                      call("run_python", code="print(1)"),
                                      llm_say("I have sent you the PDF file."), llm_say("Your laptop is still working on it."))
    await dispatch(env.app, say(PC_ASK))
    seen = [m["content"] for m in llm.seen[-1] if m["role"] in ("tool", "user")]
    assert any("on the owner's PC now" in c for c in seen)
    assert any(c.startswith("[system note]") and "I have sent you the PDF file" in c for c in seen)
    assert not any("send_file_to_owner" in c for c in seen)
    assert texts(env)[-1] == "Your laptop is still working on it."


def test_the_block_ends_with_the_owners_next_message_and_needs_a_real_hand_off():
    from src.agent_loop import handed_to_pc, owes_file
    asked = {"role": "user", "content": PC_ASK}
    made = {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "run_on_pc", "arguments": "{}"}}]}
    queued = {"role": "tool", "tool_call_id": "c1", "content": '{"task_id": "t1", "pc_online": true}'}
    refused = {"role": "tool", "tool_call_id": "c1", "content": '{"error": "no PC is connected to this account."}'}
    note = {"role": "user", "content": "[system note] anything"}
    assert handed_to_pc([asked, made, queued, note]) and not owes_file([asked, made, queued])
    assert not handed_to_pc([asked, made, refused]) and owes_file([asked, made, refused])      # no PC: still done here
    again = {"role": "user", "content": "send me a PDF of the same here too"}
    assert not handed_to_pc([asked, made, queued, again]) and owes_file([asked, made, queued, again])


async def _running_task(env, http, headers, text="Find cinema halls rated 4+ under Rs 1,000 on BookMyShow"):
    out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": text})
    got = (await http.post("/bridge/tasks/next?wait=0", headers=headers)).json()
    assert got["task_id"] == out["task_id"]
    await http.post(f"/bridge/tasks/{got['task_id']}/started", json={"goal_id": "g1"}, headers=headers)
    return got["task_id"]


async def test_a_typed_stop_reaches_the_pc_and_the_task_asks_nothing_more(env):
    """The real case: the owner typed "I deny it" and "Stop it now" while their PC worked; the PC never heard it, and the
    chat started doing the same job a second time."""
    headers = await pc(env)
    async with api(env) as http:
        tid = await _running_task(env, http, headers)
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "budget:g1:1", "summary": "keep working on this task"},
                        headers=headers)
        sent = len(env.app.state.wa.sent)
        await dispatch(env.app, say("I deny it"))                 # no agent run: the stop is answered here
        assert "Stopped on your PC" in texts(env)[-1] and "cinema halls" in texts(env)[-1]
        assert (await one(env.pool, "select status from pc_tasks where id = %s", tid))["status"] == "cancelled"
        ans = {a["request_id"]: a["answer"] for a in (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"]}
        assert ans == {"budget:g1:1": "deny", f"cancel:{tid}": "deny"}     # the open card is denied, and the PC is told to stop
        # a PC that does not know "cancel" keeps asking: each step is denied, and nobody is asked in the chat
        r = (await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r9", "summary": "click Book"}, headers=headers)).json()
        assert r.get("stopped")
        assert [a["answer"] for a in (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"]] == ["deny"]
        assert len(env.app.state.wa.sent) == sent + 1             # only the "Stopped" line went out
        await http.post(f"/bridge/tasks/{tid}/result", json={"state": "failed", "summary": "It stopped because..."}, headers=headers)
        assert len(env.app.state.wa.sent) == sent + 1             # its late report is not sent again
    assert (await pc_tasks.stop_pc_task(env.app, ctx(env), {}))["stopped"] == []


async def test_stop_words_only_count_while_something_is_on_the_pc(env):
    from test_agent_db import ScriptLLM, say as llm_say
    env.app.state.llm = ScriptLLM(llm_say("Okay, nothing is running."))
    await pc(env)
    await dispatch(env.app, say("stop"))                          # nothing on the PC: an ordinary message for the agent
    assert texts(env)[-1] == "Okay, nothing is running."


async def test_a_task_left_waiting_on_an_answer_ends_and_the_owner_is_told(env):
    """The real case: a "keep working?" card was never answered; the task stayed 'waiting' for a day."""
    headers = await pc(env)
    async with api(env) as http:
        tid = await _running_task(env, http, headers)
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "budget:g1:1", "summary": "keep working on this task"},
                        headers=headers)
        await http.post("/bridge/tasks/next?wait=0", headers=headers)
        assert (await one(env.pool, "select status from pc_tasks where id = %s", tid))["status"] == "waiting"   # not yet
        async with env.pool.connection() as conn:
            await conn.execute("UPDATE pc_task_asks SET created_at = now() - interval '3 hours' WHERE task_id = %s", (tid,))
        await http.post("/bridge/tasks/next?wait=0", headers=headers)
        assert (await one(env.pool, "select status from pc_tasks where id = %s", tid))["status"] == "expired"
        assert "waited 2 hours for your answer" in texts(env)[-1]
        ans = {a["request_id"] for a in (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"]}
        assert ans == {"budget:g1:1", f"cancel:{tid}"}
        n = len(env.app.state.wa.sent)
        await http.post("/bridge/tasks/next?wait=0", headers=headers)
        assert len(env.app.state.wa.sent) == n                    # told once


async def test_the_agent_is_told_what_is_on_the_pc(env):
    headers = await pc(env)
    assert await pc_tasks.open_tasks_note(env.pool, env.t.id) == ""
    async with api(env) as http:
        tid = await _running_task(env, http, headers)
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r1", "summary": "click Book tickets"}, headers=headers)
    note = await pc_tasks.open_tasks_note(env.pool, env.t.id)
    assert "cinema halls" in note and "click Book tickets" in note and "stop_pc_task" in note
    assert policy.pre_tool_use(ctx(env, "UNTRUSTED"), "stop_pc_task", {}, tools.TOOL_NAMES).verdict == "deny"


async def test_a_finished_task_is_never_said_to_be_running(env):
    """20 Dec 2026: "Okay so do it" after a finished pizza job was answered, twice, with "still running on your laptop"."""
    headers = await pc(env)
    async with api(env) as http:
        tid = await _running_task(env, http, headers)
        await http.post(f"/bridge/tasks/{tid}/result", json={"state": "done", "summary": "Found it for 269, NOT in the cart yet.",
                                                             "needs_owner": True}, headers=headers)
    note = await pc_tasks.open_tasks_note(env.pool, env.t.id)
    assert "NOTHING is running" in note and "NOT in the cart yet" in note and "run_on_pc" in note


def test_a_shop_job_goes_to_the_connected_shop_not_a_browser():
    text = pc_tasks.brief("Open Swiggy in the owner's browser and add a pizza", {}, said="add it on my Swiggy")
    assert "How to reach Swiggy:" in text and "not a browser" in text
    assert "How to reach" not in pc_tasks.brief("Find my October bill", {})


def test_the_pc_gets_a_plain_brief_with_what_the_owner_said_and_the_task_before():
    text = pc_tasks.brief("Draft an email to the supplier asking for the October bill. Do not send it.",
                          {"facts": ["Email to: bills@example.com", "Bill number 4411"], "files": ["Downloads/oct.pdf"],
                           "send_back": "the draft text, not sent"},
                          said="mail the supplier for the oct bill, dont send yet", channel="whatsapp",
                          earlier={"task": "Find the October bill", "status": "done", "result": "Found oct.pdf in Downloads"})
    first, *rest = text.split("\n\n")
    assert first.startswith("Draft an email")                         # the chat quotes the first line
    assert 'What the owner wrote on WhatsApp: "mail the supplier' in text
    assert "- Email to: bills@example.com" in text and "Files: Downloads/oct.pdf" in text
    assert "What to send back: the draft text, not sent" in text
    assert "context only" in text and "Found oct.pdf in Downloads" in text
    assert pc_tasks.brief("Organise my Downloads folder", {}) == "Organise my Downloads folder"


async def test_a_follow_up_goes_into_the_task_already_on_the_pc(env):
    headers = await pc(env)
    async with api(env) as http:
        await http.post("/bridge/tasks/next?wait=0&files=1&notes=1", headers=headers)
        first = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "Draft an email to the supplier; do not send"})
        # still waiting for the PC: the words are added to it, no second task
        out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "Also add the website link", "follow_up": True})
        assert out["task_id"] == first["task_id"] and "no second task" in out["note"]
        assert (await one(env.pool, "select count(*) n from pc_tasks where tenant_id = %s", env.t.id))["n"] == 1
        got = (await http.post("/bridge/tasks/next?wait=0&files=1&notes=1", headers=headers)).json()
        assert "Added by the owner after sending: Also add the website link" in got["task"]
        tid = got["task_id"]
        # running: it reaches the PC as a note with the next answers
        out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "Make the subject shorter", "follow_up": True})
        assert out["task_id"] == tid
        ans = (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"]
        assert len(ans) == 1 and ans[0]["request_id"].startswith("note:") and "Make the subject shorter" in ans[0]["answer"]
        assert (await one(env.pool, "select status from pc_tasks where id = %s", tid))["status"] == "running"
        # a PC too old to take notes gets a new task instead
        await http.post("/bridge/tasks/next?wait=0&files=1", headers=headers)
        out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "And cc my partner", "follow_up": True})
        assert out["task_id"] != tid
        await http.post(f"/bridge/tasks/{tid}/result", json={"state": "done", "needs_owner": True,
                                                            "summary": "The draft is ready in Gmail, not sent."}, headers=headers)
        assert texts(env)[-1].startswith("Your PC did its part and needs you for the rest")
