"""Connect Google end to end with Google's side faked: the link goes to Google's consent screen, Google's answer stores the
token encrypted, the agent is told to carry on, and Calendar and Gmail calls use it. A link preview uses nothing up."""
import asyncio
import dataclasses
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from test_agent_db import env, one  # noqa: F401

from src import tenants, vault
from src.accounts import google


@pytest.fixture
def master(monkeypatch):
    monkeypatch.setenv("VAULT_MASTER_KEY", vault.new_master_key())
    monkeypatch.setenv("VAULT_MASTER_VERSION", "1")
    monkeypatch.delenv("VAULT_MASTER_KEY_FILE", raising=False)
    google._TOKENS.clear()


def fake_google(calls: list):
    def handler(req: httpx.Request):
        calls.append((req.method, req.url.host + req.url.path, req.content.decode() if req.content else ""))
        if req.url.path == "/token":
            form = parse_qs(req.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                assert form["code"] == ["good-code"] and form["code_verifier"][0]
                return httpx.Response(200, json={"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600,
                                                 "scope": " ".join(["openid", "email"] + google.ACCESS["calendar"])})
            return httpx.Response(200, json={"access_token": "at-2", "expires_in": 3600})
        if req.url.path == "/v1/userinfo":
            return httpx.Response(200, json={"email": "person@example.com"})
        if req.url.path.endswith("/calendars/primary/events") and req.method == "POST":
            body = json.loads(req.content)
            return httpx.Response(200, json={"id": "ev1", "summary": body["summary"], "start": body["start"], "end": body["end"]})
        return httpx.Response(404, json={})
    real = httpx.AsyncClient
    return SimpleNamespace(AsyncClient=lambda **kw: real(transport=httpx.MockTransport(handler)), Response=httpx.Response)


async def test_connect_google_once_then_calendar_works(env, monkeypatch, master):
    calls, resumed = [], []
    monkeypatch.setattr(google, "httpx", fake_google(calls))

    async def resume(app, row, text):
        resumed.append(text)
    import src.box.signin_link as sl
    monkeypatch.setattr(sl, "_resume", resume)
    env.app.state.settings = dataclasses.replace(env.app.state.settings, google_client_id="cid", google_client_secret="csecret",
                                                 public_base_url="https://smara.test/smara")
    env.app.state.bg = set()
    await tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp")
    ctx = SimpleNamespace(trust="TRUSTED", id="chat-1", tenant_id=str(env.t.id))

    out = await google.google_calendar(env.app, ctx, {"action": "create", "title": "T-Hub", "start": "2026-12-14T11:00"})
    assert out.get("needs") == "connect_account"                                   # not connected yet: told how
    out = await google.connect_account(env.app, ctx, {"provider": "google", "access": ["calendar"], "why": "add your event"})
    assert out["sent"]
    body = env.app.state.wa.sent[-1]["text"]["body"]
    assert "/account/connect/" in body and "never sees your password" in body
    token = body.split("/account/connect/")[1].split()[0]

    web = FastAPI()
    web.state = env.app.state
    web.include_router(google.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="https://smara.test") as phone:
        for _ in range(2):                                                         # a preview and the person: both go to Google
            r = await phone.get(f"/account/connect/{token}")
            assert r.status_code == 302 and r.headers["location"].startswith(google.AUTH_URL)
        q = parse_qs(urlparse(r.headers["location"]).query)
        assert q["state"] == [token] and q["access_type"] == ["offline"] and q["code_challenge_method"] == ["S256"]
        assert google.ACCESS["calendar"][0] in q["scope"][0] and q["redirect_uri"] == ["https://smara.test/smara/account/google/callback"]
        r = await phone.get(f"/account/google/callback?state={token}&code=good-code")
        assert r.status_code == 200 and "Connected" in r.text
        assert (await phone.get(f"/account/google/callback?state={token}&code=good-code")).status_code == 410     # once
    await asyncio.gather(*list(env.app.state.bg))
    assert resumed and "person@example.com" in resumed[0] and "calendar" in resumed[0]
    stored = json.loads(await vault.get_secret(env.pool, str(env.t.id), google.SECRET))
    assert stored["refresh_token"] == "rt-1" and stored["email"] == "person@example.com"
    raw = await one(env.pool, "select ciphertext from tenant_secrets where tenant_id = %s and name = %s", env.t.id, google.SECRET)
    assert b"rt-1" not in bytes(raw["ciphertext"])                               # encrypted, never plain in the database

    out = await google.google_calendar(env.app, ctx, {"action": "create", "title": "T-Hub", "start": "2026-12-14T11:00",
                                                      "remind_minutes": 30})
    assert out["created"]["title"] == "T-Hub" and out["created"]["start"] == "2026-12-14T11:00:00"
    sent = json.loads(next(c[2] for c in calls if c[1].endswith("/calendars/primary/events")))
    assert sent["start"]["timeZone"] == "Asia/Kolkata" and sent["reminders"]["overrides"][0]["minutes"] == 30
    again = await google.connect_account(env.app, ctx, {"provider": "google", "access": ["calendar"]})
    assert again.get("already_connected") == "person@example.com"                 # connect once


async def test_declining_on_googles_screen_tells_the_agent_and_keeps_nothing(env, monkeypatch, master):
    resumed = []

    async def resume(app, row, text):
        resumed.append(text)
    import src.box.signin_link as sl
    monkeypatch.setattr(sl, "_resume", resume)
    env.app.state.settings = dataclasses.replace(env.app.state.settings, google_client_id="cid", google_client_secret="csecret",
                                                 public_base_url="https://smara.test/smara")
    env.app.state.bg = set()
    await tenants.touch_owner_inbound(env.pool, env.t.id, "whatsapp")
    ctx = SimpleNamespace(trust="TRUSTED", id="chat-2", tenant_id=str(env.t.id))
    await google.connect_account(env.app, ctx, {"provider": "google", "access": ["gmail"]})
    token = env.app.state.wa.sent[-1]["text"]["body"].split("/account/connect/")[1].split()[0]
    web = FastAPI()
    web.state = env.app.state
    web.include_router(google.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="https://smara.test") as phone:
        r = await phone.get(f"/account/google/callback?state={token}&error=access_denied")
        assert "Not connected" in r.text
    await asyncio.gather(*list(env.app.state.bg))
    assert resumed and "did not connect" in resumed[0]
    assert await vault.get_secret(env.pool, str(env.t.id), google.SECRET) is None
