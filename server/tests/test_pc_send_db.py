"""A file from the owner's PC reaches only the owner's chat, only after they tap Send, and only the approved bytes."""
import hashlib

import httpx
from fastapi import FastAPI
from test_agent_db import OWNER, env, one  # noqa: F401
from test_pc_tasks_db import ctx, pc, tap, texts

from src import agent_loop
from src.bridge import device, pc_send, pc_tasks
from src.config import Settings
from src.ingest.dispatch import dispatch

PDF = b"%PDF-1.4 made-up test document" * 40


def meta(name="Test Ticket.pdf", data=PDF):
    return {"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def api(env):
    app = FastAPI()
    app.state = env.app.state
    app.include_router(pc_tasks.router)
    app.include_router(pc_send.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bridge.test")


async def finished(env, http, files, state="done"):
    """A task that ran on the PC and reported, offering these files."""
    headers = await pc(env)
    await dispatch(env.app, tap("nothing:0"))                            # the owner has written, so WhatsApp's window is open
    await http.post("/bridge/tasks/next?wait=0&files=1", headers=headers)
    out = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "send me my test ticket"})
    tid = (await http.post("/bridge/tasks/next?wait=0&files=1", headers=headers)).json()["task_id"]
    assert tid == out["task_id"] and "never say you will send it yourself" in out["note"]
    reply = (await http.post(f"/bridge/tasks/{tid}/result", headers=headers,
                             json={"state": state, "summary": "Found it. Ready to send.", "files": files})).json()
    return headers, tid, reply


def cards(env):
    return [m["interactive"] for m in env.app.state.wa.sent if m.get("type") == "interactive" and "from your PC" in m["interactive"]["body"]["text"]]


async def tap_card(env, which=0):
    button = cards(env)[-1]["action"]["buttons"][which]["reply"]
    await dispatch(env.app, tap(button["id"]))
    return button["title"]


async def test_a_send_button_is_promised_only_when_the_pc_can_give_one(env):
    headers = await pc(env)
    async with api(env) as http:
        offline = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "send me my test ticket"})
        assert "should come" in offline["note"]
        await http.post("/bridge/tasks/next?wait=0", headers=headers)                       # an older Smara Desktop
        old = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "send me my other ticket"})
        assert "too old to send a file" in old["note"]
        await http.post("/bridge/tasks/next?wait=0&files=1", headers=headers)
        new = await pc_tasks.run_on_pc(env.app, ctx(env), {"task": "send me my third ticket"})
        assert "a Send button will come here" in new["note"]


async def test_the_file_goes_only_after_send_and_only_once(env):
    async with api(env) as http:
        headers, tid, reply = await finished(env, http, [meta()])
        assert reply == {"ok": True, "files_offered": True}
        card = cards(env)[-1]
        assert "Test Ticket.pdf" in card["body"]["text"] and "KB" in card["body"]["text"]
        assert [b["reply"]["title"] for b in card["action"]["buttons"]] == ["Send", "Don't send"]
        again = (await http.post(f"/bridge/tasks/{tid}/result", headers=headers, json={"state": "done", "summary": "x"})).json()
        assert again["repeat"] and again["files_offered"] and len(cards(env)) == 1

        early = await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)
        assert early.status_code == 403 and not env.app.state.wa.uploads            # not approved yet

        assert await tap_card(env) == "Send"
        assert "sending it" in texts(env)[-1] or "not online" in texts(env)[-1]
        answers = (await http.post("/bridge/tasks/answers", headers=headers)).json()["answers"]
        assert answers == [{"task_id": tid, "request_id": f"files:{tid}", "kind": "files", "answer": "allow"}]

        wrong = await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF.replace(b"test", b"TEST"), headers=headers)
        longer = await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF + b"x", headers=headers)
        missing = await http.post(f"/bridge/tasks/{tid}/files/1", content=PDF, headers=headers)
        assert (wrong.status_code, longer.status_code, missing.status_code) == (422, 413, 404) and not env.app.state.wa.uploads

        good = (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)).json()
        assert good == {"sent": True}
        assert env.app.state.wa.uploads == [("Test Ticket.pdf", "application/pdf", len(PDF))]
        sent = env.app.state.wa.sent[-1]
        assert sent["type"] == "document" and sent["to"] == OWNER and sent["document"]["filename"] == "Test Ticket.pdf"
        assert (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)).json() == {"sent": True, "repeat": True}
        assert len(env.app.state.wa.uploads) == 1
        assert (await one(env.pool, "select files->0->>'state' s from pc_task_asks where kind = 'files'"))["s"] == "sent"


async def test_dont_send_means_nothing_can_be_uploaded(env):
    async with api(env) as http:
        headers, tid, _ = await finished(env, http, [meta()])
        await tap_card(env, 1)
        assert "nothing was sent" in texts(env)[-1]
        r = await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)
        assert r.status_code == 403 and not env.app.state.wa.uploads
        await tap_card(env, 0)                                              # a later tap on Send changes nothing
        assert "already answered" in texts(env)[-1]
        assert (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)).status_code == 403


async def test_a_day_old_card_and_a_day_old_approval_send_nothing(env):
    async with api(env) as http:
        headers, tid, _ = await finished(env, http, [meta()])
        async with env.pool.connection() as conn:
            await conn.execute("UPDATE pc_task_asks SET created_at = now() - interval '25 hours' WHERE kind = 'files'")
        await tap_card(env)
        assert "more than a day old" in texts(env)[-1]
        async with env.pool.connection() as conn:
            await conn.execute("UPDATE pc_task_asks SET answer = 'allow', answered_at = now() - interval '25 hours' WHERE kind = 'files'")
        r = await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)
        assert r.status_code == 410 and not env.app.state.wa.uploads


async def test_another_shops_pc_can_neither_upload_nor_report(env):
    async with api(env) as http:
        headers, tid, _ = await finished(env, http, [meta()])
        await tap_card(env)
        code = await device.start_pairing(env.pool, env.other.id)
        other = {"Authorization": f"Bearer {(await device.complete_pairing(env.pool, code, 'Other PC'))['token']}"}
        assert (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=other)).status_code == 404
        assert (await http.post(f"/bridge/tasks/{tid}/files/0/failed", json={"reason": "x"}, headers=other)).status_code == 404
        assert (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF)).status_code == 401
        env.app.state.settings = Settings(**{**env.app.state.settings.__dict__, "pc_browser_tenants": ""})
        assert (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)).status_code == 403
        assert not env.app.state.wa.uploads


async def test_a_list_with_anything_unacceptable_asks_nothing_but_the_result_still_arrives(env):
    bad = [[meta("run.exe")], [meta("keys.json")], [{**meta(), "sha256": "zz"}], [{**meta(), "size": pc_send.MAX_BYTES + 1}],
           [{**meta(), "size": 0}], [meta()] * 6, [meta(), "x"], [{**meta(), "size": True}]]
    for files in bad:
        assert pc_send.checked(files) == [], files
    async with api(env) as http:
        _, _, reply = await finished(env, http, [meta("run.exe")])
        assert reply == {"ok": True, "files_offered": False} and not cards(env)
        assert "Found it" in texts(env)[-1]


async def test_a_failed_task_offers_nothing(env):
    async with api(env) as http:
        _, _, reply = await finished(env, http, [meta()], state="failed")
        assert not reply["files_offered"] and not cards(env)


def test_a_name_cannot_disguise_itself_on_the_card():
    assert pc_send.clean_name("a\n\nSend nothing else.pdf") == "aSend nothing else.pdf"
    assert pc_send.clean_name("invoice‮fdp.pdf") == "invoicefdp.pdf"          # a hidden right-to-left mark
    assert pc_send.clean_name("..\\..\\C:/x/report.pdf") == "report.pdf"
    long = pc_send.clean_name("x" * 300 + ".pdf")
    assert len(long) == 150 and long.endswith(".pdf")
    assert pc_send.size_text(405_922) == "396 KB" and pc_send.size_text(3 * 1024 * 1024) == "3.0 MB"


async def test_when_the_chat_app_refuses_the_pc_can_try_again(env):
    async with api(env) as http:
        headers, tid, _ = await finished(env, http, [meta()])
        await tap_card(env)
        real = env.app.state.wa.upload_media

        async def broken(*a, **kw):
            raise httpx.ConnectError("down")
        env.app.state.wa.upload_media = broken
        assert (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)).status_code == 502
        env.app.state.wa.upload_media = real
        assert (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)).json() == {"sent": True}
        assert len(env.app.state.wa.uploads) == 1


async def test_the_owner_hears_once_when_the_pc_could_not_send(env):
    async with api(env) as http:
        headers, tid, _ = await finished(env, http, [meta()])
        quiet = (await http.post(f"/bridge/tasks/{tid}/files/0/failed", json={"reason": "x"}, headers=headers)).json()
        assert not quiet["told"]                                           # nothing was approved, so nothing to report
        await tap_card(env)
        told = (await http.post(f"/bridge/tasks/{tid}/files/0/failed", headers=headers,
                                json={"reason": "the file was changed or removed on your PC after you were asked."})).json()
        assert told["told"] and "could not send “Test Ticket.pdf”" in texts(env)[-1] and "changed or removed" in texts(env)[-1]
        count = len(texts(env))
        assert not (await http.post(f"/bridge/tasks/{tid}/files/0/failed", json={"reason": "x"}, headers=headers)).json()["told"]
        assert len(texts(env)) == count
        late = (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)).json()
        assert late == {"sent": False, "repeat": True} and not env.app.state.wa.uploads


async def test_a_failure_report_waits_while_the_file_is_still_on_its_way(env):
    async with api(env) as http:
        headers, tid, _ = await finished(env, http, [meta()])
        await tap_card(env)
        real = env.app.state.wa.upload_media
        seen = {}

        async def slow(*a, **kw):                                # while WhatsApp takes the file, the PC reports a failure
            r = await http.post(f"/bridge/tasks/{tid}/files/0/failed", json={"reason": "timed out"}, headers=headers)
            seen["status"] = r.status_code
            async with env.pool.connection() as conn:            # and the approval passes a day old meanwhile
                await conn.execute("UPDATE pc_task_asks SET answered_at = now() - interval '25 hours' WHERE kind = 'files'")
            return await real(*a, **kw)
        env.app.state.wa.upload_media = slow
        assert (await http.post(f"/bridge/tasks/{tid}/files/0", content=PDF, headers=headers)).json() == {"sent": True}
        assert seen["status"] == 503 and not any("could not send" in (t or "") for t in texts(env))
        assert (await one(env.pool, "select files->0->>'state' s from pc_task_asks where kind = 'files'"))["s"] == "sent"


async def test_a_big_photo_on_whatsapp_is_explained_instead_of_failing_silently(env, monkeypatch):
    monkeypatch.setattr(pc_send, "WHATSAPP_PHOTO_MAX", 100)
    photo = b"\x89PNG made-up" * 20
    async with api(env) as http:
        headers, tid, _ = await finished(env, http, [meta("scan.png", photo)])
        await tap_card(env)
        assert (await http.post(f"/bridge/tasks/{tid}/files/0", content=photo, headers=headers)).json() == {"sent": False}
        assert "photos only up to 5 MB" in texts(env)[-1] and not env.app.state.wa.uploads


def _turn(reply_tool=None):
    messages = [{"role": "user", "content": "give me my ticket here"}]
    if reply_tool:
        messages += [{"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": reply_tool, "arguments": "{}"}}]},
                     {"role": "tool", "tool_call_id": "c1", "content": '{"task_id": "t1", "pc_online": true}'}]
    return messages


def test_saying_the_pc_is_being_asked_needs_a_real_task():
    said = ("The ticket is not in the Shared folder yet. I'm asking your PC to copy it to the Shared folder now; as soon as it "
            "lands there, I'll send it to you here.")
    assert "run_on_pc did not succeed" in agent_loop.unbacked_claim(_turn(), said)
    assert "run_on_pc did not succeed" in agent_loop.unbacked_claim(_turn("pc_files"), said)
    assert "run_on_pc did not succeed" in agent_loop.unbacked_claim(_turn(), "Main aapke laptop se abhi maang rahi hoon.")
    assert agent_loop.unbacked_claim(_turn("run_on_pc"), "I'm asking your PC for it. A Send button will come here.") == ""
    for fine in ("I asked your laptop earlier, and it has not answered.", "I am not asking your PC for anything.",
                 "Your PC is not connected, so I can't ask it now."):
        assert agent_loop.unbacked_claim(_turn(), fine) == "", fine
