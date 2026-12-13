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

    async def step(self, sid, args, tenant_id=None, by_person=False):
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


async def test_only_the_persons_own_chat_can_send_a_link(env, monkeypatch):
    setup(env, monkeypatch)
    await env.app.state.signin_ready
    for trust in ("SYSTEM", "UNTRUSTED"):
        out = await signin_link.sign_in_link(env.app, SimpleNamespace(trust=trust, id="c", tenant_id=str(env.t.id)), {})
        assert "error" in out
