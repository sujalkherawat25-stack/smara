"""Text to speech for Smara for Windows, for a signed-in person who has no speech key of their own (voice mode, Read aloud).

    POST /bridge/tts      Authorization: Bearer sma_...   (the same Desktop token as /bridge/stt)
    body: {"text": "...", "language": "en-IN" | "hi-IN" | ..., "voice"?: a VOICES name, "format"?: "wav" | "mp3"}
      ->   {"audio": "<base64>", "mime": "audio/wav" | "audio/mpeg"}

Smara's own voice is Ishita, a woman's voice (the owner's choice, 29 Dec 2026); an app may ask for another of VOICES (each
employee on Smara Desktop has one). MP3 is about a third of the size of WAV, so it reaches the PC sooner; apps that do not ask
get WAV as before.

The words are spoken with Smara's own Sarvam key and nothing is stored but a count. Limits: MAX_CHARS per request (the app speaks
the start of a reply, about 320 characters), DAILY_CHARS per person per 24 hours (a plain "try again tomorrow" after that), two
requests at a time. Each request is counted in desktop_voice_speech so the cost can be seen. Text and audio are never logged,
and a provider's own error text never reaches the person."""
import base64
import logging

import httpx
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from src.phone.auth import voice_owner

log = logging.getLogger(__name__)
router = APIRouter(prefix="/bridge")

URL = "https://api.sarvam.ai/text-to-speech"
MAX_CHARS = 600
DAILY_CHARS = 30000
IN_FLIGHT = 2
MAX_AUDIO = 4 * 1024 * 1024
LANGUAGES = {"en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN", "mr-IN", "gu-IN", "pa-IN", "od-IN"}
SMARA_VOICE = "ishita"
# Sarvam bulbul:v3 voices whose pitch was measured as clearly a woman's (225-286 Hz) or a man's (103-160 Hz), 29 Dec 2026.
# Sarvam's own "rohan", "dev" and "gokul" fall in between, so they are left out.
VOICES = {"ishita", "priya", "neha", "shreya", "suhani", "kavya", "simran", "tanya", "shruti", "roopa", "pooja", "ritu", "kavitha",
          "rupali", "shubh", "ratan", "rahul", "aditya", "anand", "kabir", "advait", "amit", "aayan", "vijay", "sunny", "mani"}
FORMATS = {"wav": "audio/wav", "mp3": "audio/mpeg"}
_client: httpx.AsyncClient | None = None


def _shared() -> httpx.AsyncClient:
    """One kept connection to the speech service: a new one per sentence cost about 0.1 s of setting up each time."""
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False)
    return _client


def _audio_ok(raw: bytes, fmt: str) -> bool:
    if fmt == "mp3":
        return raw.startswith(b"ID3") or (len(raw) > 1 and raw[0] == 0xFF and raw[1] & 0xE0 == 0xE0)
    return raw.startswith(b"RIFF") and raw[8:12] == b"WAVE"


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"message": message}})


async def speak(key: str, text: str, language: str, client: httpx.AsyncClient | None = None, voice: str = SMARA_VOICE,
                fmt: str = "wav") -> str:
    """Sarvam's spoken audio for the text (WAV or MP3), as base64. Raises on any failure (the caller says it plainly)."""
    body = {"text": text, "target_language_code": language, "language_code": language, "model": "bulbul:v3",
            "speaker": voice if voice in VOICES else SMARA_VOICE, "speech_sample_rate": 22050, "output_audio_codec": fmt}
    reply = await (client or _shared()).post(URL, headers={"api-subscription-key": key}, json=body)
    reply.raise_for_status()
    audios = reply.json()["audios"]
    if not isinstance(audios, list) or len(audios) != 1 or not isinstance(audios[0], str):
        raise ValueError("no audio")
    raw = base64.b64decode(audios[0], validate=True)
    if len(raw) > MAX_AUDIO or not _audio_ok(raw, fmt):
        raise ValueError("not the audio asked for")
    return audios[0]


@router.post("/tts")
async def text_to_speech(request: Request, authorization: str | None = Header(default=None)):
    app = request.app
    token = (authorization or "").removeprefix("Bearer ").strip()
    owner = await voice_owner(app.state.pool, token) if token else None
    if owner is None:
        return _error(401, "Sign in to your Smara account in the Smara app to use voice.")
    key = getattr(app.state.settings, "sarvam_api_key", "")
    if not key:
        return _error(503, "Voice is not available right now.")
    try:
        body = await request.json()
        text = str(body["text"]).strip()
        language = str(body.get("language") or "en-IN")
        voice = str(body.get("voice") or SMARA_VOICE).lower()
        fmt = str(body.get("format") or "wav").lower()
    except (ValueError, KeyError, TypeError):
        return _error(400, "Send the words to say as text.")
    if not text:
        return _error(400, "Send the words to say as text.")
    if len(text) > MAX_CHARS:
        return _error(413, f"That is too long to say in one go ({MAX_CHARS} characters at most).")
    if language not in LANGUAGES:
        language = "en-IN"
    if voice not in VOICES:
        voice = SMARA_VOICE
    if fmt not in FORMATS:
        fmt = "wav"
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
        audio = await speak(key, text, language, voice=voice, fmt=fmt)
    except Exception as err:
        log.warning("desktop speech failed for %s: %s", tid[:8], type(err).__name__)       # the kind of error only: no text, no audio
        return _error(502, "Voice did not work this time. Please try again.")
    finally:
        busy[tid] -= 1
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE desktop_voice_speech SET ok = true WHERE id = %s", (row["id"],))
    return {"audio": audio, "mime": FORMATS[fmt]}
