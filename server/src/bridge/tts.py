"""Text to speech for Smara for Windows, for a signed-in person who has no speech key of their own (voice mode, Read aloud).

    POST /bridge/tts      Authorization: Bearer sma_...   (the same Desktop token as /bridge/stt)
    body: {"text": "...", "language": "en-IN" | "hi-IN" | ...}   ->   {"audio": "<base64 WAV>", "mime": "audio/wav"}

The words are spoken with Smara's own Sarvam key and nothing is stored but a count. Limits: MAX_CHARS per request (the app speaks
the start of a reply, about 320 characters), DAILY_CHARS per person per 24 hours (a plain "try again tomorrow" after that), two
requests at a time. Each request is counted in desktop_voice_speech so the cost can be seen. Text and audio are never logged,
and a provider's own error text never reaches the person."""
import base64
import logging

import httpx
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from src.bridge import approvals

log = logging.getLogger(__name__)
router = APIRouter(prefix="/bridge")

URL = "https://api.sarvam.ai/text-to-speech"
MAX_CHARS = 600
DAILY_CHARS = 30000
IN_FLIGHT = 2
MAX_AUDIO = 4 * 1024 * 1024
LANGUAGES = {"en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN", "mr-IN", "gu-IN", "pa-IN", "od-IN"}


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"message": message}})


async def speak(key: str, text: str, language: str, client: httpx.AsyncClient | None = None) -> str:
    """Sarvam's spoken WAV for the text, as base64. Raises on any failure (the caller says it plainly)."""
    body = {"text": text, "target_language_code": language, "language_code": language, "model": "bulbul:v3", "speaker": "shubh",
            "speech_sample_rate": 22050, "output_audio_codec": "wav"}
    own = client is None
    client = client or httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False)
    try:
        reply = await client.post(URL, headers={"api-subscription-key": key}, json=body)
        reply.raise_for_status()
        audios = reply.json()["audios"]
    finally:
        if own:
            await client.aclose()
    if not isinstance(audios, list) or len(audios) != 1 or not isinstance(audios[0], str):
        raise ValueError("no audio")
    raw = base64.b64decode(audios[0], validate=True)
    if len(raw) > MAX_AUDIO or not raw.startswith(b"RIFF") or raw[8:12] != b"WAVE":
        raise ValueError("not a WAV")
    return audios[0]


@router.post("/tts")
async def text_to_speech(request: Request, authorization: str | None = Header(default=None)):
    app = request.app
    token = (authorization or "").removeprefix("Bearer ").strip()
    owner = await approvals.owner_for_token(app.state.pool, token) if token else None
    if owner is None:
        return _error(401, "Sign in to your Smara account in the Smara app to use voice.")
    key = getattr(app.state.settings, "sarvam_api_key", "")
    if not key:
        return _error(503, "Voice is not available right now.")
    try:
        body = await request.json()
        text = str(body["text"]).strip()
        language = str(body.get("language") or "en-IN")
    except (ValueError, KeyError, TypeError):
        return _error(400, "Send the words to say as text.")
    if not text:
        return _error(400, "Send the words to say as text.")
    if len(text) > MAX_CHARS:
        return _error(413, f"That is too long to say in one go ({MAX_CHARS} characters at most).")
    if language not in LANGUAGES:
        language = "en-IN"
    tid = str(owner["tenant_id"])
    busy = app.state.__dict__.setdefault("desktop_tts_busy", {})
    if busy.get(tid, 0) >= IN_FLIGHT:
        return _error(429, "Smara is already speaking two answers. Try again in a moment.")
    async with app.state.pool.connection() as conn:
        used = await (await conn.execute(
            "SELECT coalesce(sum(chars), 0) AS n FROM desktop_voice_speech WHERE tenant_id = %s AND created_at > now() - interval '24 hours'",
            (tid,))).fetchone()
        if used["n"] + len(text) > DAILY_CHARS:
            return _error(429, "You have used today's speaking allowance. Answers will show as text; voice is back tomorrow.")
        row = await (await conn.execute("INSERT INTO desktop_voice_speech (tenant_id, chars) VALUES (%s, %s) RETURNING id",
                                        (tid, len(text)))).fetchone()
    busy[tid] = busy.get(tid, 0) + 1
    try:
        audio = await speak(key, text, language)
    except Exception as err:
        log.warning("desktop speech failed for %s: %s", tid[:8], type(err).__name__)       # the kind of error only: no text, no audio
        return _error(502, "Voice did not work this time. Please try again.")
    finally:
        busy[tid] -= 1
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE desktop_voice_speech SET ok = true WHERE id = %s", (row["id"],))
    return {"audio": audio, "mime": "audio/wav"}
