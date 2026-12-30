"""Smara for Android: its own sign-in, the same conversation as in the chat apps, cards, files, the PC page, push and deletion."""
import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from test_agent_db import ScriptLLM, env, one, owner, say  # noqa: F401

from src import tenants
from src.bridge import login, pc_tasks, tts
from src.bridge.device_api import router as device_router
from src.bridge.llm_proxy import router as llm_router
from src.ingest.dispatch import dispatch
from src.loop.owner_channel import pick_channel, send_document_to_owner, send_to_owner
from src.loop.whatsapp import text_message
from src.phone import auth, push
from src.phone.api import router as phone_router

_ids = iter(range(1, 10_000))
NOW = datetime.now(timezone.utc)


def api(env):
    app = FastAPI()
    app.state = env.app.state
    for r in (phone_router, device_router, llm_router, tts.router):
        app.include_router(r)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://phone.test")


async def chat(env, text="", button=None):
    await dispatch(env.app, owner(f"ph-{next(_ids)}", text, button=button))


async def sign_in(env, http, name="Pixel"):
    login._starts.clear()
    start = (await http.post("/app/v1/login/start", json={"name": name})).json()
    await chat(env, f"login {start['code']}")
    await chat(env, button="login_ok:1")
    got = (await http.post("/app/v1/login/poll", json={"secret": start["secret"]})).json()
    assert got["status"] == "approved", got
    return {"Authorization": f"Bearer {got['token']}"}


async def send(http, h, text, **more):
    r = await http.post("/app/v1/messages", headers=h, json={"id": f"msg-{next(_ids):08d}", "text": text, **more})
    assert r.status_code == 202, r.text
    return r.json()


async def page(http, h):
    r = await http.get("/app/v1/messages", headers=h)
    assert r.status_code == 200, r.text
    return r.json()["messages"]


# ---------------------------------------------------------------- sign-in

async def test_the_chat_confirms_the_phone_and_the_token_is_given_once(env):
    async with api(env) as http:
        login._starts.clear()
        start = (await http.post("/app/v1/login/start", json={"name": "Pixel"})).json()
        poll = lambda: http.post("/app/v1/login/poll", json={"secret": start["secret"]})
        assert (await poll()).json() == {"status": "pending"}
        await chat(env, f"login {start['code']}")
        asked = env.app.state.wa.sent[-1]["interactive"]["body"]["text"]
        assert 'Connect your phone "Pixel"' in asked and start["code"] in asked and "that phone" in asked
        assert (await poll()).json() == {"status": "asked"}
        await chat(env, button="login_ok:1")
        assert "Smara app" in env.app.state.wa.sent[-1]["text"]["body"]
        got = (await poll()).json()
        assert got["status"] == "approved" and got["token"].startswith("smp_") and set(got) == {"status", "token", "name"}
        assert (await poll()).json() == {"status": "expired"}
        row = await one(env.pool, "select token_hash from app_devices")
        assert got["token"] not in row["token_hash"]
        assert (await tenants.by_id(env.pool, env.t.id)).app_linked


async def test_a_no_gives_nothing(env):
    async with api(env) as http:
        login._starts.clear()
        start = (await http.post("/app/v1/login/start", json={"name": "Pixel"})).json()
        await chat(env, f"login {start['code']}")
        await chat(env, button="login_no:1")
        assert (await http.post("/app/v1/login/poll", json={"secret": start["secret"]})).json() == {"status": "denied"}
    assert (await one(env.pool, "select count(*) n from app_devices"))["n"] == 0


async def test_a_phones_and_a_pcs_secrets_and_tokens_do_not_mix(env):
    async with api(env) as http:
        login._starts.clear()
        phone = (await http.post("/app/v1/login/start", json={"name": "Pixel"})).json()
        pc = (await http.post("/bridge/login/start", json={"name": "PC"})).json()
        for s in (phone, pc):
            await chat(env, f"login {s['code']}")
            await chat(env, button="login_ok:1")
        assert (await http.post("/bridge/login/poll", json={"device_secret": phone["secret"]})).json() == {"status": "expired"}
        assert (await http.post("/app/v1/login/poll", json={"secret": pc["device_secret"]})).json() == {"status": "expired"}
        token = (await http.post("/app/v1/login/poll", json={"secret": phone["secret"]})).json()["token"]
        tokens = (await http.post("/bridge/login/poll", json={"device_secret": pc["device_secret"]})).json()
        h = {"Authorization": f"Bearer {token}"}
        assert (await http.get("/bridge/approvals", headers=h)).status_code == 401
        assert (await http.get("/bridge/overview", headers=h)).status_code == 401
        assert (await http.get("/bridge/llm/v1/models", headers=h)).status_code == 401          # no model access with a phone
        for t in (tokens["owner_token"], tokens["device_token"], "smp_nope", ""):
            assert (await http.get("/app/v1/me", headers={"Authorization": f"Bearer {t}"})).status_code == 401


async def test_every_route_needs_the_token(env):
    open_routes = {"/app/v1/login/start", "/app/v1/login/poll"}
    async with api(env) as http:
        for r in phone_router.routes:
            if r.path in open_routes:
                continue
            body = {"id": "abcdefgh", "text": "x", "button": "b", "reason": "wrong", "token": "", "confirm": "DELETE MY ACCOUNT"}
            path = r.path.replace("{message_id}", "1").replace("{pc_id}", "x").replace("{upload_id}", "a" * 20)
            for method in r.methods:
                got = await http.request(method, path, json=body if method == "POST" else None)
                assert got.status_code == 401, (method, path, got.status_code)


async def test_a_lost_phone_is_cut_off_from_the_chat_and_logout_is_for_one_phone(env):
    async with api(env) as http:
        a, b = await sign_in(env, http, "A"), await sign_in(env, http, "B")
        assert (await http.post("/app/v1/logout", headers=a)).status_code == 200
        assert (await http.get("/app/v1/me", headers=a)).status_code == 401
        assert (await http.get("/app/v1/me", headers=b)).status_code == 200
        await chat(env, "sign out phones")
        assert "signed out" in env.app.state.wa.sent[-1]["text"]["body"]
        assert (await http.get("/app/v1/me", headers=b)).status_code == 401
        assert not (await tenants.by_id(env.pool, env.t.id)).app_linked


async def test_a_sixth_phone_signs_out_the_one_not_used_for_longest(env):
    async with api(env) as http:
        first = await sign_in(env, http, "P0")
        async with env.pool.connection() as c:
            await c.execute("UPDATE app_devices SET last_seen_at = now() - interval '9 days'")
        others = [await sign_in(env, http, f"P{i}") for i in range(1, auth.MAX_PHONES + 1)]
        assert (await http.get("/app/v1/me", headers=first)).status_code == 401
        assert [(await http.get("/app/v1/me", headers=h)).status_code for h in others] == [200] * auth.MAX_PHONES


# ---------------------------------------------------------------- the conversation

async def test_a_message_is_answered_in_the_app_and_nowhere_else(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        sent = len(env.app.state.wa.sent)
        env.app.state.llm = ScriptLLM(say("Delhi is *2 hours* away 😊"))
        assert (await send(http, h, "How far is Delhi?"))["repeat"] is False
        rows = await page(http, h)
        assert [(m["from"], m["channel"], m["text"]) for m in rows[-2:]] == [
            ("owner", "app", "How far is Delhi?"), ("smara", "app", "Delhi is *2 hours* away 😊")]
        assert rows[-2]["client_id"].startswith("msg-") and rows[-1]["client_id"] is None
        assert len(env.app.state.wa.sent) == sent


async def test_a_message_sent_twice_is_read_once(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        env.app.state.llm = ScriptLLM(say("Hello!"))
        body = {"id": "same-id-0001", "text": "hello there"}
        assert (await http.post("/app/v1/messages", headers=h, json=body)).json() == {"ok": True, "repeat": False}
        assert (await http.post("/app/v1/messages", headers=h, json=body)).json() == {"ok": True, "repeat": True}
        assert sum(m["text"] == "hello there" for m in await page(http, h)) == 1


async def test_the_app_shows_the_whatsapp_conversation_too_but_never_someone_elses(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        env.app.state.llm = ScriptLLM(say("Noted on WhatsApp"))
        await chat(env, "remember the blue file")
        async with env.pool.connection() as c:
            await c.execute("INSERT INTO chat_messages (tenant_id, channel, role, content) VALUES (%s, 'telegram', 'owner', 'other secret')",
                            (env.other.id,))
        rows = await page(http, h)
        texts = [m["text"] for m in rows]
        assert "remember the blue file" in texts and "Noted on WhatsApp" in texts and "other secret" not in texts
        secret = await one(env.pool, "select id from chat_messages where content = 'other secret'")
        for path in ("file", ):
            assert (await http.get(f"/app/v1/messages/{secret['id']}/{path}", headers=h)).status_code == 404
        assert (await http.post(f"/app/v1/messages/{secret['id']}/report", headers=h, json={"reason": "wrong"})).status_code == 404
        assert (await http.post(f"/app/v1/messages/{secret['id']}/tap", headers=h, json={"button": "x"})).status_code == 404


async def test_older_pages(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        async with env.pool.connection() as c:
            await c.execute("DELETE FROM chat_messages")
            for i in range(60):
                await c.execute("INSERT INTO chat_messages (tenant_id, channel, role, content) VALUES (%s, 'app', 'owner', %s)", (env.t.id, f"m{i}"))
        got = (await http.get("/app/v1/messages", headers=h)).json()
        assert got["more"] and [m["text"] for m in got["messages"]] == [f"m{i}" for i in range(10, 60)]
        old = (await http.get(f"/app/v1/messages?before={got['messages'][0]['id']}", headers=h)).json()
        assert not old["more"] and [m["text"] for m in old["messages"]] == [f"m{i}" for i in range(10)]


async def test_updates_wait_for_the_next_line_and_say_when_smara_is_working(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        last = (await page(http, h))[-1]["id"]
        assert (await http.get(f"/app/v1/updates?after={last}&wait=0", headers=h)).json() == {"messages": [], "busy": False, "waiting": None}
        waiting = asyncio.create_task(http.get(f"/app/v1/updates?after={last}&wait=10", headers=h))
        await asyncio.sleep(0.3)
        tenant = await tenants.by_id(env.pool, env.t.id)
        await send_to_owner(env.app, tenant, text_message(tenant.owner_phone, "Good news"), kind="owner_text", reply_channel="app")
        got = (await asyncio.wait_for(waiting, 5)).json()
        assert [m["text"] for m in got["messages"]] == ["Good news"]
        async with env.pool.connection() as c:
            await c.execute("INSERT INTO agent_sessions (tenant_id, trust, trigger, channel, status, messages) "
                            "VALUES (%s, 'TRUSTED', 'owner_message', 'app', 'RUNNING', '[]')", (env.t.id,))
        assert (await http.get(f"/app/v1/updates?after={got['messages'][0]['id']}&wait=10", headers=h)).json()["busy"] is True


async def test_a_long_answer_arrives_whole_and_as_one_message(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        tenant = await tenants.by_id(env.pool, env.t.id)
        long = "\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(40)).strip()
        await send_to_owner(env.app, tenant, text_message(tenant.owner_phone, long), kind="owner_text", reply_channel="app")
        rows = await page(http, h)
        assert len(long) > 10_000 and len(rows[-1]["text"]) >= len(long) - 50 and "Paragraph 39" in rows[-1]["text"]


async def test_a_secret_typed_in_the_app_is_not_kept(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        env.app.state.llm = ScriptLLM(say("Please do not send passwords."))
        await send(http, h, "my password is Tiger@2026x")
        assert "Tiger@2026x" not in json.dumps(await page(http, h))


async def test_the_delete_phrase_counts_only_when_typed(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        await send(http, h, "DELETE MY ACCOUNT", voice=True)
        assert (await http.get("/app/v1/me", headers=h)).status_code == 200
        assert "send exactly: DELETE MY ACCOUNT" in (await page(http, h))[-1]["text"]         # only explained, nothing deleted


# ---------------------------------------------------------------- cards

CARD = {"messaging_product": "whatsapp", "to": "x", "type": "interactive", "interactive": {
    "type": "button", "body": {"text": "Your PC asks to: open the report"},
    "action": {"buttons": [{"type": "reply", "reply": {"id": "ag_ok:1", "title": "Allow"}}, {"type": "reply", "reply": {"id": "ag_no:1", "title": "Deny"}}]}}}


async def pc_question(env):
    """A real question from the person's PC; returns its id."""
    async with env.pool.connection() as c:
        task = await (await c.execute("INSERT INTO pc_tasks (tenant_id, task, status) VALUES (%s, %s, 'waiting') RETURNING id",
                                      (env.t.id, "Open the report\n\nWhat Smara already knows:\n- it is blue"))).fetchone()
        ask = await (await c.execute("INSERT INTO pc_task_asks (tenant_id, task_id, request_id, summary) VALUES (%s, %s, 'r1', 'open report.xlsx') "
                                     "RETURNING id", (env.t.id, task["id"]))).fetchone()
    return str(ask["id"])


def question(aid):
    card = json.loads(json.dumps(CARD))
    for b, i in zip(card["interactive"]["action"]["buttons"], (f"pc_ok:{aid}", f"pc_no:{aid}")):
        b["reply"]["id"] = i
    return card


async def test_a_card_sent_on_whatsapp_is_answered_in_the_app_once(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        aid = await pc_question(env)
        tenant = await tenants.by_id(env.pool, env.t.id)
        assert await send_to_owner(env.app, tenant, question(aid), kind="owner_text", reply_channel="whatsapp") == "whatsapp"
        card = (await page(http, h))[-1]
        assert [b["title"] for b in card["buttons"]] == ["Allow", "Deny"] and card["tapped"] is None
        url = f"/app/v1/messages/{card['id']}/tap"
        assert (await http.post(url, headers=h, json={"button": f"pc_ok:{env.oid}"})).status_code == 422       # not under this message
        assert (await http.post(url, headers=h, json={"button": f"pc_ok:{aid}"})).status_code == 202
        assert (await http.post(url, headers=h, json={"button": f"pc_no:{aid}"})).status_code == 409
        assert (await one(env.pool, "select answer from pc_task_asks"))["answer"] == "allow"
        rows = await page(http, h)
        assert "Allowed" in rows[-1]["text"] and next(m for m in rows if m["id"] == card["id"])["tapped"] == f"pc_ok:{aid}"


async def test_a_card_answered_on_whatsapp_shows_as_answered_in_the_app(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        aid = await pc_question(env)
        tenant = await tenants.by_id(env.pool, env.t.id)
        await send_to_owner(env.app, tenant, question(aid), kind="owner_text", reply_channel="app")
        await chat(env, button=f"pc_no:{aid}")
        assert [m["tapped"] for m in await page(http, h) if m["buttons"]][-1] == f"pc_no:{aid}"


async def test_the_choices_of_a_question_are_buttons_and_become_the_persons_own_words(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        tenant = await tenants.by_id(env.pool, env.t.id)
        await send_to_owner(env.app, tenant, {**text_message(tenant.owner_phone, "Which one?"), "_options": ["Morning", "Evening"]},
                            kind="owner_text", reply_channel="app")
        q = (await page(http, h))[-1]
        assert [b["title"] for b in q["buttons"]] == ["Morning", "Evening"]
        env.app.state.llm = ScriptLLM(say("Evening it is."))
        await http.post(f"/app/v1/messages/{q['id']}/tap", headers=h, json={"button": q["buttons"][1]["id"]})
        assert [m["text"] for m in await page(http, h)][-2:] == ["Evening", "Evening it is."]


# ---------------------------------------------------------------- which channel

def fake_account():
    return json.dumps({"project_id": "p", "client_email": "e@p", "private_key": "k"})


def test_where_something_smara_starts_goes():
    def pick(last, linked=True, pushes=True, tg=True, wrote=NOW, reply=None, template="", fcm=True):
        app = SimpleNamespace(state=SimpleNamespace(tg=object() if tg else None, settings=SimpleNamespace(
            fcm_service_account=fake_account() if fcm else "", wa_owner_template=template)))
        t = SimpleNamespace(telegram_chat_id=5 if tg else None, owner_last_channel=last, owner_last_inbound_at=wrote,
                            app_linked=linked, app_push=pushes)
        return pick_channel(app, t, NOW, reply)
    old = NOW - timedelta(days=3)
    assert pick("app", reply="app", pushes=False) == "app"                    # an answer always goes where they wrote
    assert pick("app", reply="app", linked=False) == "telegram"               # signed out meanwhile
    assert pick("app", reply="telegram") == "telegram" and pick("app", reply="whatsapp") == "whatsapp"
    assert pick("app") == "app"
    assert pick("app", pushes=False) == "telegram" and pick("app", fcm=False) == "telegram"      # cannot be woken: not late
    assert pick("app", pushes=False, tg=False) == "whatsapp"
    assert pick("app", pushes=False, tg=False, wrote=old) == "app"            # nothing else can carry it
    assert pick("app", pushes=False, tg=False, wrote=old, template="t") == "whatsapp"
    assert pick("whatsapp", tg=False, wrote=old) == "app"                     # WhatsApp is closed, the phone can be woken
    assert pick("whatsapp", wrote=old) == "telegram" and pick("whatsapp") == "whatsapp" and pick("telegram") == "telegram"


async def test_a_held_card_comes_when_they_write_in_the_app(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        from src.loop.outbound import record
        await record(env.pool, "held:1", tenant_id=env.t.id, kind="owner_note", to_phone=env.t.owner_phone, status="held",
                     payload=text_message(env.t.owner_phone, "From last night"))
        env.app.state.llm = ScriptLLM(say("Morning!"))
        await send(http, h, "good morning Smara")
        assert "From last night" in [m["text"] for m in await page(http, h)]


# ---------------------------------------------------------------- files, speech, reports

async def test_a_file_reaches_the_app_and_only_its_owner(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        tenant = await tenants.by_id(env.pool, env.t.id)
        assert await send_document_to_owner(env.app, tenant, b"%PDF-1.7 hello", "Bill.pdf", "application/pdf", "Your bill", "app") == "app"
        m = (await page(http, h))[-1]
        assert m["file"] == {"name": "Bill.pdf", "mime": "application/pdf", "bytes": 14} and m["text"] == "Your bill"
        await send_document_to_owner(env.app, tenant, b"%PDF-1.7 hello", "Old.pdf", "application/pdf", "From before", "whatsapp")
        old = (await page(http, h))[-1]
        assert old["file"] is None and old["text"] == "Sent a file: Old.pdf\nFrom before"
        got = await http.get(f"/app/v1/messages/{m['id']}/file", headers=h)
        assert got.content == b"%PDF-1.7 hello" and got.headers["x-content-type-options"] == "nosniff"
        text = (await page(http, h))[0]
        assert (await http.get(f"/app/v1/messages/{text['id']}/file", headers=h)).status_code == 410


async def put(http, h, data=b"\xff\xd8 a photo", uid=None):
    uid = uid or f"upload-{next(_ids):012d}"
    r = await http.post(f"/app/v1/files/{uid}", headers=h, content=data)
    return uid, r



async def test_files_and_words_sent_from_the_app_are_one_request(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        a, _ = await put(http, h, b"\xff\xd8 one")
        b, _ = await put(http, h, b"%PDF-1.7 two")
        env.app.state.llm = ScriptLLM(say("I have both."))
        body = {"id": "two-files-1", "text": "save these", "files": [
            {"id": a, "name": "photo.jpg", "mime": "image/jpeg"}, {"id": b, "name": "../Bill 12.pdf", "mime": "application/pdf"}]}
        assert (await http.post("/app/v1/messages", headers=h, json=body)).json() == {"ok": True, "repeat": False}
        assert (await http.post("/app/v1/messages", headers=h, json=body)).json() == {"ok": True, "repeat": True}
        mine, answer = (await page(http, h))[-2:]
        assert mine["text"] == "save these" and mine["client_id"] == "two-files-1" and answer["text"] == "I have both."
        assert [(f["name"], f["bytes"]) for f in mine["files"]] == [("photo.jpg", 6), ("../Bill 12.pdf", 12)] and mine["file"] is None
        run = await one(env.pool, "select files, messages::text m from agent_sessions order by created_at desc limit 1")
        assert len(run["files"]) == 2 and all(f.startswith("local:") and "/" not in f for f in run["files"]), run["files"]
        assert all(f"file_ref={f}" in run["m"] for f in run["files"]) and "save these" in run["m"]
        assert (await one(env.pool, "select count(*) n from owner_inbound_log where kind = 'file'"))["n"] == 2
        url = f"/app/v1/messages/{mine['id']}/file"
        assert (await http.get(url + "?n=1", headers=h)).content == b"%PDF-1.7 two"
        assert (await http.get(url + "?n=2", headers=h)).status_code == 404
        await send(http, h, "delete 1")
        await send(http, h, "yes delete 1")
        left = [(await http.get(f"{url}?n={i}", headers=h)).status_code for i in (0, 1)]
        assert left == [410, 200]                                 # deleted from the chat: gone in the app too


async def test_uploads_that_are_wrong_are_said_plainly(env, monkeypatch):
    from src.ingest import owner_files
    from src.phone import channel
    async with api(env) as http:
        h = await sign_in(env, http)
        missing = {"id": "no-such-file", "text": "", "files": [{"id": "z" * 20, "name": "a.jpg", "mime": "image/jpeg"}]}
        assert (await http.post("/app/v1/messages", headers=h, json=missing)).status_code == 409
        assert (await http.post("/app/v1/messages", headers=h, json={"id": "empty-one-1"})).status_code == 422
        assert (await put(http, h, b""))[1].status_code == 400
        monkeypatch.setattr(owner_files, "MAX_BYTES", 10)
        big = (await put(http, h, b"x" * 11))[1]
        assert big.status_code == 413 and "limit" in big.json()["detail"]
        monkeypatch.setattr(channel, "MAX_WAITING", 1)
        uid, first = await put(http, h, b"x")
        assert first.status_code == 200 and (await put(http, h, b"y", uid))[1].status_code == 200
        assert (await put(http, h, b"z"))[1].status_code == 429
        assert (await http.post("/app/v1/files/..%2F..%2Fx", headers=h, content=b"x")).status_code in (404, 422)
        monkeypatch.setattr(owner_files, "QUOTA_BYTES", 0)
        r = await http.post("/app/v1/messages", headers=h, json={"id": "full-space-1", "files": [{"id": uid, "name": "a.jpg", "mime": "image/jpeg"}]})
        assert r.status_code == 202 and "file space" in (await page(http, h))[-1]["text"]


async def test_one_persons_upload_is_not_anothers(env):
    from src.phone import channel
    async with api(env) as http:
        h = await sign_in(env, http)
        uid, _ = await put(http, h)
        base = env.app.state.settings.owner_files_dir
        assert channel.has_upload(base, str(env.t.id), uid) and not channel.has_upload(base, str(env.other.id), uid)


async def test_a_place_is_sent_as_a_place(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        env.app.state.llm = ScriptLLM(say("You are in Jaipur."))
        at = {"latitude": 26.9, "longitude": 75.8, "accuracy": 18.4, "address": "MI Road, Jaipur"}
        r = await http.post("/app/v1/messages", headers=h, json={"id": "place-0001", "text": "tea near me?", "place": at})
        assert r.status_code == 202
        mine = (await page(http, h))[-2]
        assert mine["text"] == "📍 MI Road, Jaipur\nhttps://maps.google.com/?q=26.9,75.8\ntea near me?"
        row = await one(env.pool, "select content from chat_messages where role = 'owner' order by id desc limit 1")
        assert row["content"].startswith("[Shared location] MI Road")
        uid, _ = await put(http, h)
        env.app.state.llm = ScriptLLM(say("Nice."))
        both = {"id": "place-0003", "text": "", "place": {"latitude": -1.5, "longitude": 2}, "files": [{"id": uid, "name": "a.jpg", "mime": "image/jpeg"}]}
        assert (await http.post("/app/v1/messages", headers=h, json=both)).status_code == 202
        assert (await page(http, h))[-2]["text"] == "📍 My location\nhttps://maps.google.com/?q=-1.5,2.0"
        bad = {"id": "place-0002", "place": {"latitude": 126.9, "longitude": 75.8}}
        assert (await http.post("/app/v1/messages", headers=h, json=bad)).status_code == 422


async def test_the_phone_can_speak_with_its_own_token(env, monkeypatch):
    async def speak(key, text, language, client=None, voice=tts.SMARA_VOICE, fmt="wav"):
        return "UklGRg=="
    monkeypatch.setattr(tts, "speak", speak)
    env.app.state.settings = replace(env.app.state.settings, sarvam_api_key="k")
    async with api(env) as http:
        h = await sign_in(env, http)
        assert (await http.post("/bridge/tts", headers=h, json={"text": "hello"})).status_code == 200
        await http.post("/app/v1/logout", headers=h)
        assert (await http.post("/bridge/tts", headers=h, json={"text": "hello"})).status_code == 401


async def test_an_answer_can_be_reported_but_not_ones_own_message(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        env.app.state.llm = ScriptLLM(say("The moon is cheese."))
        await send(http, h, "what is the moon")
        mine, smaras = (await page(http, h))[-2:]
        for reason in ("wrong", "harmful"):
            assert (await http.post(f"/app/v1/messages/{smaras['id']}/report", headers=h, json={"reason": reason})).status_code == 200
        assert (await http.post(f"/app/v1/messages/{mine['id']}/report", headers=h, json={"reason": "wrong"})).status_code == 422
        assert (await one(env.pool, "select count(*) n, min(reason) r from app_reports")) == {"n": 1, "r": "harmful"}


# ---------------------------------------------------------------- the PC page

async def test_the_pc_page_shows_stops_and_disconnects(env):
    async with api(env) as http:
        h = await sign_in(env, http)
        start = (await http.post("/bridge/login/start", json={"name": "Shop PC"})).json()
        await send(http, h, f"login {start['code']}")                     # a PC is connected from the app with the code it shows
        card = (await page(http, h))[-1]
        assert "Connect your PC" in card["text"]
        await http.post(f"/app/v1/messages/{card['id']}/tap", headers=h, json={"button": "login_ok:1"})
        pc = (await http.post("/bridge/login/poll", json={"device_secret": start["device_secret"]})).json()
        await pc_question(env)
        seen = (await http.get("/app/v1/pc", headers=h)).json()
        assert [(p["name"], p["online"]) for p in seen["pcs"]] == [("Shop PC", True)]
        assert [(t["task"], t["status"], t["asking"]) for t in seen["tasks"]] == [("Open the report", "waiting", "open report.xlsx")]
        assert (await http.post("/app/v1/pc/stop", headers=h)).json() == {"stopped": 1}
        assert await pc_tasks.open_tasks(env.pool, env.t.id) == []
        assert (await http.post(f"/app/v1/pc/{env.oid}/disconnect", headers=h)).status_code == 404
        assert (await http.post(f"/app/v1/pc/{seen['pcs'][0]['id']}/disconnect", headers=h)).status_code == 200
        assert (await http.get("/bridge/approvals", headers={"Authorization": f"Bearer {pc['owner_token']}"})).status_code == 401
        assert (await http.get("/app/v1/pc", headers=h)).json() == {"pcs": [], "tasks": []}


# ---------------------------------------------------------------- push

async def test_a_push_carries_no_words_and_a_dead_phone_is_forgotten(env, monkeypatch):
    env.app.state.settings = replace(env.app.state.settings, fcm_service_account=fake_account())
    monkeypatch.setattr(push, "_assertion", lambda acc, now: "signed")
    push._token.update(value="", until=0.0)
    calls, status = [], [200]

    def server(request):
        calls.append((request.url.host, request.content.decode()))
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return httpx.Response(status[0], json={})
    async with api(env) as http:
        h = await sign_in(env, http)
        fcm = httpx.AsyncClient(transport=httpx.MockTransport(server))
        assert await push.wake(env.app, env.t.id, fcm) == 0 and calls == []           # no phone to wake: Google hears nothing
        await http.post("/app/v1/push", headers=h, json={"token": "phone-address"})
        assert (await tenants.by_id(env.pool, env.t.id)).app_push
        assert await push.wake(env.app, env.t.id, fcm) == 1
        sent = json.loads(calls[-1][1])["message"]
        assert sent == {"token": "phone-address", "data": {"t": "new"}, "android": {"priority": "HIGH"}}
        status[0] = 404
        assert await push.wake(env.app, env.t.id, fcm) == 0
        assert not (await tenants.by_id(env.pool, env.t.id)).app_push


def test_a_real_key_signs_the_request():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    pem = rsa.generate_private_key(65537, 2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    assert push._assertion({"client_email": "e", "private_key": pem}, 1).count(".") == 2


@pytest.mark.parametrize("raw", ["", "not json", "{}", "e30="])
def test_without_a_usable_key_push_is_off(raw):
    assert push.account(SimpleNamespace(fcm_service_account=raw)) is None


# ---------------------------------------------------------------- deleting the account

async def test_deleting_the_account_needs_the_phrase_and_leaves_nothing(env):
    class Memory:
        async def delete_user(self, uid):
            pass
    env.app.state.continuum = Memory()
    async with api(env) as http:
        h = await sign_in(env, http)
        tenant = await tenants.by_id(env.pool, env.t.id)
        await send_document_to_owner(env.app, tenant, b"data", "a.pdf", "application/pdf", "", "app")
        from src.phone.channel import _folder
        folder = _folder(env.app.state.settings.owner_files_dir, env.t.id)
        assert any(folder.iterdir())
        assert (await http.post("/app/v1/account/delete", headers=h, json={"confirm": "delete my account"})).status_code == 422
        assert (await http.post("/app/v1/account/delete", headers=h, json={"confirm": "DELETE MY ACCOUNT"})).status_code == 200
        assert (await http.get("/app/v1/me", headers=h)).status_code == 401
        assert await tenants.by_id(env.pool, env.t.id) is None and not folder.exists()
        assert (await one(env.pool, "select count(*) n from processed_messages where wamid like 'app:%%'"))["n"] == 0
        assert await tenants.by_id(env.pool, env.other.id) is not None


async def test_each_phone_keeps_the_app_version_it_last_reported(env):
    """The app names its version in every call (User-Agent Smara-Android/x.y.z); the dashboard shows who runs which one."""
    async with api(env) as http:
        h = await sign_in(env, http, "Pixel")
        await http.get("/app/v1/me", headers=h)                                         # an app from before 0.3.0: no version
        assert (await one(env.pool, "SELECT app_version FROM app_devices"))["app_version"] is None
        await http.get("/app/v1/me", headers={**h, "User-Agent": "Smara-Android/0.3.0"})
        await http.get("/app/v1/me", headers={**h, "User-Agent": "okhttp/4.0"})          # anything else keeps what was known
        assert (await one(env.pool, "SELECT app_version FROM app_devices"))["app_version"] == "0.3.0"
    assert auth.app_version("Smara-Android/0.10.2 (Linux)") == "0.10.2"
    assert auth.app_version("Smara-Android/latest") is None and auth.app_version(None) is None
