"""Smara Desktop answers out loud without a speech key of its own: the signed-in token is the key, with a daily cap and a count."""
import base64
import io
import wave
from dataclasses import replace

import httpx
from fastapi import FastAPI
from test_agent_db import env, one  # noqa: F401
from test_desktop_approvals_db import owner_token

from src.bridge import tts
from src.bridge.device_api import router as device_router


def wav() -> str:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(8000); audio.writeframes(b"\0\0" * 800)
    return base64.b64encode(stream.getvalue()).decode()


def api(env):
    app = FastAPI()
    app.state = env.app.state
    app.include_router(device_router)
    app.include_router(tts.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bridge.test")


def fake(monkeypatch, fail=None):
    calls = []

    async def speak(key, text, language, client=None):
        calls.append((key, text, language))
        if fail:
            raise fail
        return wav()
    monkeypatch.setattr(tts, "speak", speak)
    return calls


def with_key(env, key="test-speech-key"):
    env.app.state.settings = replace(env.app.state.settings, sarvam_api_key=key)


async def test_no_or_wrong_token_hears_nothing(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env)
    async with api(env) as http:
        assert (await http.post("/bridge/tts", json={"text": "hello"})).status_code == 401
        assert (await http.post("/bridge/tts", json={"text": "hello"}, headers={"Authorization": "Bearer sma_nope"})).status_code == 401
    assert calls == []


async def test_a_signed_in_person_hears_the_answer_and_only_a_count_is_kept(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env)
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        r = await http.post("/bridge/tts", json={"text": "Ho gaya!", "language": "hi-IN"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json()["mime"] == "audio/wav" and base64.b64decode(r.json()["audio"]).startswith(b"RIFF")
    assert calls == [("test-speech-key", "Ho gaya!", "hi-IN")]
    row = await one(env.pool, "select chars, ok from desktop_voice_speech where tenant_id = %s", env.t.id)
    assert row["ok"] is True and row["chars"] == 8
    cols = await one(env.pool, "select count(*) n from information_schema.columns where table_name = 'desktop_voice_speech' and column_name in ('audio','text')")
    assert cols["n"] == 0


async def test_empty_too_long_or_unknown_language_is_handled_before_anything_is_sent(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env)
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        h = {"Authorization": f"Bearer {token}"}
        assert (await http.post("/bridge/tts", json={"text": "  "}, headers=h)).status_code == 400
        assert (await http.post("/bridge/tts", json={"words": "hi"}, headers=h)).status_code == 400
        assert (await http.post("/bridge/tts", json={"text": "x" * (tts.MAX_CHARS + 1)}, headers=h)).status_code == 413
        assert calls == []
        assert (await http.post("/bridge/tts", json={"text": "hello", "language": "xx-YY"}, headers=h)).status_code == 200
    assert calls == [("test-speech-key", "hello", "en-IN")]          # an unknown language falls back to the Indian English voice


async def test_the_daily_allowance_says_tomorrow_and_sends_nothing(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env)
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        async with env.pool.connection() as conn:
            await conn.execute("insert into desktop_voice_speech (tenant_id, chars, ok) values (%s, %s, true)", (env.t.id, tts.DAILY_CHARS - 3))
        r = await http.post("/bridge/tts", json={"text": "hello"}, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 429 and "tomorrow" in r.json()["error"]["message"]
        async with env.pool.connection() as conn:                    # yesterday's speech does not count
            await conn.execute("update desktop_voice_speech set created_at = now() - interval '25 hours'")
        assert (await http.post("/bridge/tts", json={"text": "hello"}, headers={"Authorization": f"Bearer {token}"})).status_code == 200
    assert len(calls) == 1


async def test_a_provider_failure_is_plain_and_not_marked_ok(env, monkeypatch):
    fake(monkeypatch, fail=RuntimeError("private provider text")); with_key(env)
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        r = await http.post("/bridge/tts", json={"text": "hello"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 502 and "private" not in r.text
    assert (await one(env.pool, "select ok from desktop_voice_speech where tenant_id = %s", env.t.id))["ok"] is False


async def test_no_speech_key_on_the_server_says_voice_is_unavailable(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env, "")
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        r = await http.post("/bridge/tts", json={"text": "hello"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 503 and calls == []
