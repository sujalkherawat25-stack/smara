"""One-time codes between the chat and the PC, and a task that is stopped at a question (the pizza of 19 Dec 2026)."""
import pytest
from test_agent_db import env, one  # noqa: F401
from test_pc_tasks_db import api, ctx, pc, say, texts

from src.bridge import pc_tasks
from src.ingest.dispatch import dispatch
from src.ingest.secrets_in_chat import hide, without_codes

NEXT = "/bridge/tasks/next?wait=0&files=1&notes=1"


async def running(env, http, headers, task="Order a pizza from the pizza site, show the price first"):
    await http.post(NEXT, headers=headers)
    await pc_tasks.run_on_pc(env.app, ctx(env), {"task": task})
    return (await http.post(NEXT, headers=headers)).json()


async def answers(http, headers):
    return (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"]


@pytest.mark.parametrize("text, code", [
    ("482913", "482913"), ("482913 is the otp", "482913"), ("otp 482 913", "482913"), ("OTP: 4829", "4829"), ("ye lo otp 482913", "482913"),
    ("the code is 482913.", "482913"), ("pin code 560103", None), ("coupon code 5521", None), ("spend 350 max", None), ("order 4 pizzas", None),
    ("otp 482913 or 111222", None), ("Done I have added the otp", None), ("otp aaya? budget rs 3500", None)])
def test_the_code_in_what_the_owner_writes(text, code):
    assert pc_tasks.code_in(text) == code


async def test_a_code_in_a_sentence_goes_to_the_pc(env):
    headers = await pc(env)
    async with api(env) as http:
        tid = (await running(env, http, headers))["task_id"]
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r1", "kind": "otp", "summary": "The pizza site sent an OTP"}, headers=headers)
        await dispatch(env.app, say("482913 is the otp"))
        assert texts(env)[-1] == "Code sent to your PC."
        assert (await answers(http, headers))[0]["answer"] == "482913"
    assert (await one(env.pool, "select count(*) n from chat_messages where content like '%%482913%%'"))["n"] == 0


async def test_a_code_that_comes_before_the_question_is_kept_for_it(env):
    headers = await pc(env)
    async with api(env) as http:
        tid = (await running(env, http, headers))["task_id"]
        await dispatch(env.app, say("482913 is the otp"))
        assert texts(env)[-1].startswith("Got the code")
        assert await answers(http, headers) == []
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r1", "kind": "otp", "summary": "OTP?"}, headers=headers)
        assert "got the one you sent" in texts(env)[-1]
        got = await answers(http, headers)
        assert got[0]["request_id"] == "r1" and got[0]["answer"] == "482913"
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r2", "kind": "otp", "summary": "OTP again?"}, headers=headers)
        assert "one-time code" in texts(env)[-1]                      # used once: the next question is asked


async def test_no_old_code_ever_travels_in_a_task(env):
    headers = await pc(env)
    async with api(env) as http:
        got = await running(env, http, headers, "Login to the pizza site (the owner may have already entered OTP 482913) and show the price")
        assert "482913" not in got["task"] and "old code removed" in got["task"]
        await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "use otp 482913", "follow_up": True})
        assert "482913" not in (await answers(http, headers))[0]["answer"]
    assert without_codes("Login with +91 9876543210, pin code 560103, max Rs 350") == "Login with +91 9876543210, pin code 560103, max Rs 350"
    assert hide("482913 is the otp") == ("[one-time code hidden] is the otp", ["one-time code"])


async def test_a_task_stopped_at_a_card_is_never_reported_as_working(env):
    """'Done' went to the PC as guidance, which it could not read: the card was still open, and the chat said 5-10 minutes."""
    headers = await pc(env)
    async with api(env) as http:
        tid = (await running(env, http, headers))["task_id"]
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r1", "summary": "Type the code into the box"}, headers=headers)
        note = await pc_tasks.open_tasks_note(env.pool, env.t.id)
        assert "STOPPED" in note and "Type the code into the box" in note
        before = len(env.app.state.wa.sent)
        out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "The owner entered the OTP, carry on", "follow_up": True})
        assert "STOPPED at a question" in out["note"] and "Type the code into the box" in out["note"]
        card = env.app.state.wa.sent[before]
        assert card["type"] == "interactive" and "Type the code into the box" in card["interactive"]["body"]["text"]


async def test_words_instead_of_a_code_close_the_code_question(env):
    headers = await pc(env)
    async with api(env) as http:
        tid = (await running(env, http, headers))["task_id"]
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r1", "kind": "otp", "summary": "OTP?"}, headers=headers)
        out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "The owner typed the OTP on the PC", "follow_up": True})
        assert "waiting_on" not in out
        got = await answers(http, headers)
        assert [a["request_id"][:5] for a in got] == ["note:"]
        assert (await one(env.pool, "select status from pc_tasks where id = %s", tid))["status"] == "running"


async def test_the_phone_app_keeps_the_waiting_question_in_view(env):
    from src.ingest.dispatch import dispatch as read
    from test_pc_tasks_db import tap
    headers = await pc(env)
    async with api(env) as http:
        tid = (await running(env, http, headers))["task_id"]
        assert await pc_tasks.waiting_for(env.pool, env.t.id) is None
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r1", "summary": "do this on your PC:\nPress Pay"}, headers=headers)
        shown = await pc_tasks.waiting_for(env.pool, env.t.id)
        assert shown["text"] == "Press Pay" and shown["message"] and not shown["code"]
        assert await pc_tasks.waiting_for(env.pool, env.other.id) is None
        await read(env.app, tap(shown["buttons"][0]["id"]))
        assert await pc_tasks.waiting_for(env.pool, env.t.id) is None
        await http.post(f"/bridge/tasks/{tid}/ask", json={"request_id": "r2", "kind": "otp", "summary": "OTP?"}, headers=headers)
        assert (await pc_tasks.waiting_for(env.pool, env.t.id))["code"]
        await pc_tasks.stop_open(env.app, env.t.id)
        assert await pc_tasks.waiting_for(env.pool, env.t.id) is None
