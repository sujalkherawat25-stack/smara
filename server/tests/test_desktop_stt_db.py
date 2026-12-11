"""Smara Desktop voice without a speech key of its own: the signed-in token is the key, with a daily cap and a cost record."""
import base64
from dataclasses import replace

import httpx
from fastapi import FastAPI
from test_agent_db import env, one  # noqa: F401
from test_desktop_approvals_db import owner_token

from src.bridge import stt
from src.bridge.device_api import router as device_router

WEBM = base64.b64encode(b"\x1aE\xdf\xa3" + b"audio-bytes" * 20).decode()
GOOD = {"audio": WEBM, "mime": "audio/webm;codecs=opus"}


def api(env):
    app = FastAPI()
    app.state = env.app.state
    app.include_router(device_router)
    app.include_router(stt.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bridge.test")


def fake(monkeypatch, said="namaste Smara", fail=None):
    calls = []

    async def transcribe(key, audio, mime, client=None, url=""):
        calls.append((key, len(audio), mime))
        if fail:
            raise fail
        return said
    monkeypatch.setattr(stt, "transcribe", transcribe)
    return calls


def with_key(env, key="test-speech-key"):
    env.app.state.settings = replace(env.app.state.settings, sarvam_api_key=key)


async def test_no_or_wrong_token_gets_no_voice(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env)
    async with api(env) as http:
        assert (await http.post("/bridge/stt", json=GOOD)).status_code == 401
        assert (await http.post("/bridge/stt", json=GOOD, headers={"Authorization": "Bearer sma_nope"})).status_code == 401
    assert calls == []


async def test_a_signed_in_person_gets_the_words_and_the_clip_is_counted_not_kept(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env)
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        r = await http.post("/bridge/stt", json=GOOD, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json() == {"transcript": "namaste Smara", "language": "unknown"}
    assert calls == [("test-speech-key", 4 + 11 * 20, "audio/webm")]
    row = await one(env.pool, "select audio_bytes, ok from desktop_voice_clips where tenant_id = %s", env.t.id)
    assert row["ok"] is True and row["audio_bytes"] == 224
    cols = await one(env.pool, "select count(*) n from information_schema.columns where table_name = 'desktop_voice_clips' and column_name in ('audio','transcript','text')")
    assert cols["n"] == 0


async def test_bad_recordings_are_refused_before_anything_is_sent(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env)
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        h = {"Authorization": f"Bearer {token}"}
        assert (await http.post("/bridge/stt", json={"audio": WEBM, "mime": "audio/mpeg"}, headers=h)).status_code == 400
        assert (await http.post("/bridge/stt", json={"audio": base64.b64encode(b"not audio at all").decode(), "mime": "audio/webm"}, headers=h)).status_code == 400
        assert (await http.post("/bridge/stt", json={"audio": "###", "mime": "audio/webm"}, headers=h)).status_code == 400
        big = base64.b64encode(b"\x1aE\xdf\xa3" + b"x" * (stt.MAX_AUDIO + 10)).decode()
        assert (await http.post("/bridge/stt", json={"audio": big, "mime": "audio/webm"}, headers=h)).status_code == 413
        huge = base64.b64encode(b"\x1aE\xdf\xa3" + b"x" * (stt.MAX_AUDIO * 2)).decode()          # far over: refused before it is even decoded
        assert (await http.post("/bridge/stt", json={"audio": huge, "mime": "audio/webm"}, headers=h)).status_code == 413
    assert calls == [] and (await one(env.pool, "select count(*) n from desktop_voice_clips"))["n"] == 0


async def test_the_daily_cap_says_try_again_tomorrow_and_sends_nothing(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env)
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        async with env.pool.connection() as conn:
            for _ in range(stt.DAILY_CLIPS):
                await conn.execute("insert into desktop_voice_clips (tenant_id, audio_bytes, ok) values (%s, 10, true)", (env.t.id,))
        r = await http.post("/bridge/stt", json=GOOD, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 429 and "tomorrow" in r.json()["error"]["message"]
        async with env.pool.connection() as conn:                    # yesterday's clips do not count
            await conn.execute("update desktop_voice_clips set created_at = now() - interval '25 hours'")
        assert (await http.post("/bridge/stt", json=GOOD, headers={"Authorization": f"Bearer {token}"})).status_code == 200
    assert len(calls) == 1


async def test_a_provider_failure_gives_a_plain_message_and_no_provider_text(env, monkeypatch):
    fake(monkeypatch, fail=RuntimeError("private provider detail")); with_key(env)
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        r = await http.post("/bridge/stt", json=GOOD, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 502 and "private" not in r.text
    assert (await one(env.pool, "select ok from desktop_voice_clips"))["ok"] is False


async def test_no_speech_key_on_the_server_means_voice_is_off(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env, "")
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        assert (await http.post("/bridge/stt", json=GOOD, headers={"Authorization": f"Bearer {token}"})).status_code == 503
    assert calls == []


async def test_a_clip_of_exactly_two_megabytes_is_allowed(env, monkeypatch):
    calls = fake(monkeypatch); with_key(env)
    just = base64.b64encode(b"\x1aE\xdf\xa3" + b"x" * (stt.MAX_AUDIO - 4)).decode()
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        assert (await http.post("/bridge/stt", json={"audio": just, "mime": "audio/webm"}, headers={"Authorization": f"Bearer {token}"})).status_code == 200
    assert len(calls) == 1
