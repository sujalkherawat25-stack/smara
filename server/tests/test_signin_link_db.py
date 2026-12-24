"""The sign-in link: one person, one chat's browser, the first phone that opens it, for 15 minutes. What the person types goes
to the browser and nowhere else; Done saves the session for that site and tells the agent to carry on."""
import asyncio
from types import SimpleNamespace

import httpx
from fastapi import FastAPI
from test_agent_db import env, one  # noqa: F401

from src import tenants
from src.box import signin_link


class FakeServer:
    def __init__(self):
        self.store, self.steps, self.held, self.saved, self.forgot = object(), [], {}, [], []

    def alive(self, sid):
        return True

    def page(self, sid):
        return {"url": "https://www.swiggy.com/login"}

    def hold(self, sid, s):
        self.held[sid] = s

    def release(self, sid):
        self.held.pop(sid, None)

    async def step(self, sid, args, tenant_id=None, by_person=False, **kw):
        assert by_person
        self.steps.append(args)
        return {"jpeg": "AAAA"} if args["action"] == "person_shot" else {"ok": True}

    async def save_now(self, sid, signed_in=""):
        self.saved.append((sid, signed_in))
        return True


def setup(env, monkeypatch):
    server = FakeServer()
    env.app.state.signin_ready = asyncio.ensure_future(tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp"))
    env.app.state.browsers = SimpleNamespace(server=server, cleared=lambda sid, site: None)
    resumed = []

    async def resume(app, row, text):
        resumed.append(text)
    monkeypatch.setattr(signin_link, "_resume", resume)
    web = FastAPI()
    web.state = env.app.state
    web.include_router(signin_link.router)
    client = lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="https://signin.test")
    return server, resumed, client


async def test_the_person_signs_in_on_their_phone_and_the_agent_carries_on(env, monkeypatch):
    server, resumed, client = setup(env, monkeypatch)
    await env.app.state.signin_ready
    ctx = SimpleNamespace(trust="TRUSTED", id="chat-1", tenant_id=str(env.t.id))
    out = await signin_link.sign_in_link(env.app, ctx, {"why": "to order lunch"})
    assert out["sent"] and out["site"] == "swiggy.com" and "chat-1" not in server.held       # not locked until Open
    body = env.app.state.wa.sent[-1]["text"]["body"]
    assert "swiggy.com" in body and "/signin/" in body and "does not see or keep" in body
    token = body.split("/signin/")[1].split()[0]

    async with client() as phone, client() as other, client() as preview:
        assert (await preview.get(f"/signin/{token}")).status_code == 200          # a chat app's link preview: only looks
        assert (await preview.get(f"/signin/{token}/shot")).status_code == 410     # ... and sees nothing of the browser
        page = await phone.get(f"/signin/{token}")
        assert page.status_code == 200 and "Open" in page.text                     # the preview did not use the link up
        assert (await phone.post(f"/signin/{token}/open")).json()["ok"]            # the person's tap takes it
        assert server.steps[-1] == {"action": "person_view", "phone": True} and server.held["chat-1"] > 900
        assert (await other.get(f"/signin/{token}")).status_code == 410            # bound to the first phone
        assert (await other.post(f"/signin/{token}/open")).status_code == 410
        assert (await phone.get(f"/signin/{token}")).status_code == 200            # a reload on the same phone still works
        assert (await other.post(f"/signin/{token}/act", json={"do": "type", "text": "x"})).status_code == 410
        r = await phone.post(f"/signin/{token}/act", json={"do": "type", "text": "secret-Pass1"})
        assert r.status_code == 200 and "secret-Pass1" not in r.text
        assert {"action": "person_type", "text": "secret-Pass1"} in server.steps
        assert (await phone.get(f"/signin/{token}/shot")).headers["content-type"] == "image/jpeg"
        assert (await phone.post(f"/signin/{token}/done")).json()["saved"] is True
        await asyncio.gather(*list(env.app.state.bg))
        assert server.saved == [("chat-1", "swiggy.com")] and "chat-1" not in server.held
        assert resumed and "Signed in to swiggy.com" in resumed[0]
        assert (await phone.get(f"/signin/{token}")).status_code == 410            # works once
    row = await one(env.pool, "select outcome, device_hash from signin_links where tenant_id = %s", env.t.id)
    assert row["outcome"] == "done" and row["device_hash"]


async def test_cancel_clears_the_site_and_nothing_is_saved(env, monkeypatch):
    server, resumed, client = setup(env, monkeypatch)
    await env.app.state.signin_ready
    await signin_link.sign_in_link(env.app, SimpleNamespace(trust="TRUSTED", id="chat-2", tenant_id=str(env.t.id)), {})
    token = env.app.state.wa.sent[-1]["text"]["body"].split("/signin/")[1].split()[0]
    async with client() as phone:
        await phone.post(f"/signin/{token}/open")
        assert (await phone.post(f"/signin/{token}/cancel")).json()["ok"]
    await asyncio.gather(*list(env.app.state.bg))
    assert {"action": "forget_site", "site": "swiggy.com"} in server.steps and server.saved == []
    assert "chose not to sign in" in resumed[0]


async def test_another_website_cannot_press_the_links_buttons(env, monkeypatch):
    server, resumed, client = setup(env, monkeypatch)
    await env.app.state.signin_ready
    await signin_link.sign_in_link(env.app, SimpleNamespace(trust="TRUSTED", id="chat-3", tenant_id=str(env.t.id)), {})
    token = env.app.state.wa.sent[-1]["text"]["body"].split("/signin/")[1].split()[0]
    async with client() as phone:
        for evil in ("https://evil.example", "null", "javascript:alert(1)"):
            assert (await phone.post(f"/signin/{token}/open", headers={"Origin": evil})).status_code == 403
        assert "chat-3" not in server.held                                          # refused before the link was used
        assert (await phone.post(f"/signin/{token}/open", headers={"Origin": "https://signin.test"})).json()["ok"]
        assert (await phone.post(f"/signin/{token}/act", headers={"Origin": "https://evil.example"},
                                 json={"do": "type", "text": "x"})).status_code == 403
        assert (await phone.post(f"/signin/{token}/cancel")).json()["ok"]           # no Origin (older phones): allowed


async def test_the_site_name_is_shown_as_text(env, monkeypatch):
    server, resumed, client = setup(env, monkeypatch)
    await env.app.state.signin_ready
    await signin_link.sign_in_link(env.app, SimpleNamespace(trust="TRUSTED", id="chat-4", tenant_id=str(env.t.id)), {})
    token = env.app.state.wa.sent[-1]["text"]["body"].split("/signin/")[1].split()[0]
    async with env.pool.connection() as c:
        await c.execute("update signin_links set site = %s where chat_id = %s", ("<b>x</b>.com", "chat-4"))
    async with client() as phone:
        page = (await phone.get(f"/signin/{token}")).text
    assert "<b>x</b>" not in page and "&lt;b&gt;x&lt;/b&gt;.com" in page


async def test_only_the_persons_own_chat_can_send_a_link(env, monkeypatch):
    setup(env, monkeypatch)
    await env.app.state.signin_ready
    for trust in ("SYSTEM", "UNTRUSTED"):
        out = await signin_link.sign_in_link(env.app, SimpleNamespace(trust=trust, id="c", tenant_id=str(env.t.id)), {})
        assert "error" in out


async def test_a_new_site_replaces_the_open_link_before_the_browser_moves(env, monkeypatch):
    """13 Dec 2026: Google Calendar was asked for while a Luma link was open; the old link ended only afterwards, so the browser
    could not leave Luma and three more Luma links went out, even after "skip luma"."""
    server, _, client = setup(env, monkeypatch)
    await env.app.state.signin_ready
    page = {"url": "https://lu.ma/signin"}
    server.page = lambda sid: page
    events = []

    async def navigate(sid, args, tenant_id=None):
        if sid in server.held:                       # the real browser refuses the agent while the person holds it
            events.append("refused")
            return {"error": "The person is signing in on this browser now"}
        events.append(("navigate", args["url"]))
        page["url"] = args["url"]
        return {"ok": True}
    env.app.state.browsers.step = navigate
    ctx = SimpleNamespace(trust="TRUSTED", id="chat-9", tenant_id=str(env.t.id))
    await signin_link.sign_in_link(env.app, ctx, {"url": "https://lu.ma/signin"})
    token = env.app.state.wa.sent[-1]["text"]["body"].split("/signin/")[1].split()[0]
    async with client() as phone:
        await phone.post(f"/signin/{token}/open")    # the person opened the Luma link: the browser is held
    assert "chat-9" in server.held

    out = await signin_link.sign_in_link(env.app, ctx, {"url": "https://accounts.google.com/signin", "why": "Google Calendar"})
    assert out["sent"] and out["site"] == "google.com" and "refused" not in events
    assert "google.com" in env.app.state.wa.sent[-1]["text"]["body"] and "lu.ma" not in env.app.state.wa.sent[-1]["text"]["body"]
    rows = await one(env.pool, "select count(*) filter (where outcome = 'replaced') r, count(*) filter (where ended_at is null) o "
                               "from signin_links where tenant_id = %s", env.t.id)
    assert rows["r"] == 1 and rows["o"] == 1


async def test_without_url_a_new_link_is_not_sent_for_the_site_just_replaced(env, monkeypatch):
    server, _, _ = setup(env, monkeypatch)
    await env.app.state.signin_ready
    ctx = SimpleNamespace(trust="TRUSTED", id="chat-8", tenant_id=str(env.t.id))
    await signin_link.sign_in_link(env.app, ctx, {})                     # swiggy.com
    sent = len(env.app.state.wa.sent)
    out = await signin_link.sign_in_link(env.app, ctx, {"why": "Google Calendar"})
    assert "error" in out and "url" in out["error"] and len(env.app.state.wa.sent) == sent
