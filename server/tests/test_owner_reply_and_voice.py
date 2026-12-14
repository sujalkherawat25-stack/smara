"""Replies stay on the owner's channel, long tasks send a note, and voice
notes are converted to WAV before speech-to-text."""
import asyncio
import io
import shutil
import sys
import wave
from types import SimpleNamespace

import httpx
import pytest

from src.ingest import media
from src.ingest.media import MediaError
from src import agent_loop
from src.loop.owner_channel import CURRENT_REPLY_CHANNEL, effective_reply


def _wav(seconds: float = 0.1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))
    return buf.getvalue()


def test_an_explicit_channel_wins_and_otherwise_the_runs_channel_is_used():
    assert effective_reply("telegram") == "telegram"
    token = CURRENT_REPLY_CHANNEL.set("whatsapp")
    try:
        assert effective_reply(None) == "whatsapp"
        assert effective_reply("whatsapp") == "whatsapp"
    finally:
        CURRENT_REPLY_CHANNEL.reset(token)
    assert effective_reply(None) is None


async def test_a_long_task_sends_a_note_on_the_channel_the_owner_used(monkeypatch):
    monkeypatch.setattr(agent_loop, "PROGRESS_FIRST_S", 0)
    monkeypatch.setattr(agent_loop, "PROGRESS_EVERY_S", 0)
    monkeypatch.setattr(agent_loop, "PROGRESS_MAX", 2)
    calls = []

    async def fake_send(app, tenant, payload, **kw):
        calls.append((payload["text"]["body"], kw))
        return "whatsapp"

    monkeypatch.setattr(agent_loop, "send_to_owner", fake_send)
    tenant = SimpleNamespace(owner_phone="919000000001")
    await agent_loop._progress(None, {"channel": "whatsapp"}, tenant)
    assert len(calls) == 2
    assert all(kw["reply_channel"] == "whatsapp" and kw["kind"] == "owner_text" for _, kw in calls)
    assert calls[0][0].startswith("Still working on it")


async def test_voice_notes_are_sent_to_speech_as_wav(monkeypatch):
    async def fake_to_wav(audio: bytes) -> bytes:
        return b"WAVDATA-" + audio

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers.get("api-subscription-key")
        seen["body"] = request.content
        return httpx.Response(200, json={"transcript": "ek sau rupaye"})

    monkeypatch.setattr(media, "to_wav", fake_to_wav)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    text = await media.transcribe("k-test", b"OggS-opus", "audio/ogg", client=client, url="https://stt.test/x")
    assert text == "ek sau rupaye"
    assert seen["key"] == "k-test"
    assert b'filename="voice.wav"' in seen["body"] and b"audio/wav" in seen["body"]
    assert b"WAVDATA-OggS-opus" in seen["body"]


async def test_a_speech_refusal_raises_and_is_logged_without_the_key(monkeypatch, caplog):
    async def fake_to_wav(audio: bytes) -> bytes:
        return _wav()

    monkeypatch.setattr(media, "to_wav", fake_to_wav)
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(400, json={"error": {"message": "Failed to read the file"}})))
    with pytest.raises(httpx.HTTPStatusError):
        await media.transcribe("k-secret-value", b"x", client=client, url="https://stt.test/x")
    assert "k-secret-value" not in caplog.text


async def test_missing_ffmpeg_gives_a_clear_message_not_a_crash(monkeypatch):
    async def no_ffmpeg(*args, **kwargs):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(media.asyncio, "create_subprocess_exec", no_ffmpeg)
    with pytest.raises(MediaError) as err:
        await media.to_wav(b"OggS")
    assert "could not read that voice note" in str(err.value)


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("ffmpeg") is None,
                    reason="needs ffmpeg and a subprocess-capable event loop; the app image has both (Linux)")
async def test_to_wav_makes_a_real_wav_file():
    out = await media.to_wav(_wav(0.5))
    assert out[:4] == b"RIFF" and out[8:12] == b"WAVE"


async def _record(*args, **kwargs):
    return None

