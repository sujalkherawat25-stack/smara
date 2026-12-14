"""Speech to text for Smara for Windows, for a signed-in person who has no speech key of their own.

    POST /bridge/stt      Authorization: Bearer sma_...   (the same Desktop token as /bridge/llm/v1)
    body: {"audio": "<base64>", "mime": "audio/webm" | "audio/ogg" | "audio/wav"}   ->   {"transcript": "...", "language": "unknown"}

The clip is turned into text with Smara's own speech key (the one WhatsApp and Telegram voice notes use) and is not stored.
Limits: 2 MB per clip, DAILY_CLIPS clips per person per 24 hours (a plain "try again tomorrow" after that), two clips at a time.
Each clip is counted in desktop_voice_clips so the cost can be seen. Audio and transcripts are never logged, and a provider's
own error text never reaches the person."""
import base64
import logging

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from src.bridge import approvals
from src.ingest.media import MediaError, transcribe

log = logging.getLogger(__name__)
router = APIRouter(prefix="/bridge")

MAX_AUDIO = 2 * 1024 * 1024
DAILY_CLIPS = 100
IN_FLIGHT = 2
MAGIC = {"audio/webm": lambda b: b.startswith(b"\x1aE\xdf\xa3"), "audio/ogg": lambda b: b.startswith(b"OggS"),
         "audio/wav": lambda b: b.startswith(b"RIFF") and b[8:12] == b"WAVE"}


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"message": message}})


@router.post("/stt")
async def speech_to_text(request: Request, authorization: str | None = Header(default=None)):
    app = request.app
    token = (authorization or "").removeprefix("Bearer ").strip()
    owner = await approvals.owner_for_token(app.state.pool, token) if token else None
    if owner is None:
        return _error(401, "Sign in to your Smara account in the Smara app to use voice.")
    key = getattr(app.state.settings, "sarvam_api_key", "")
    if not key:
        return _error(503, "Voice is not available right now.")
    raw_body = await request.body()
    if len(raw_body) > ((MAX_AUDIO + 2) // 3) * 4 + 1000:
        return _error(413, "That recording is too long. Record a shorter clip.")
    try:
        body = await request.json()
        mime = str(body["mime"]).split(";", 1)[0].lower()
        audio = base64.b64decode(body["audio"], validate=True)
    except (ValueError, KeyError, TypeError):
        return _error(400, "Send the recording as base64 with its type.")
    if len(audio) > MAX_AUDIO:                                   # too big is 413 whether the body or the decoded clip shows it
        return _error(413, "That recording is too long. Record a shorter clip.")
    if not audio or mime not in MAGIC or not MAGIC[mime](audio):
        return _error(400, "Send a WebM, Ogg or WAV recording up to 2 MB.")
    tid = str(owner["tenant_id"])
    busy = app.state.__dict__.setdefault("desktop_stt_busy", {})
    if busy.get(tid, 0) >= IN_FLIGHT:
        return _error(429, "Smara is already turning two recordings into text. Try again in a moment.")
    async with app.state.pool.connection() as conn:
        used = await (await conn.execute("SELECT count(*) AS n FROM desktop_voice_clips WHERE tenant_id = %s AND created_at > now() - interval '24 hours'",
                                         (tid,))).fetchone()
        if used["n"] >= DAILY_CLIPS:
            return _error(429, "You have used today's voice allowance. Please try again tomorrow, or type your message.")
        row = await (await conn.execute("INSERT INTO desktop_voice_clips (tenant_id, audio_bytes) VALUES (%s, %s) RETURNING id", (tid, len(audio)))).fetchone()
    busy[tid] = busy.get(tid, 0) + 1
    try:
        text = (await transcribe(key, audio, mime, url=getattr(app.state.settings, "sarvam_stt_url", "") or "")).strip()
    except MediaError:
        return _error(400, "Smara could not read that recording. Please record it again.")
    except Exception as err:
        log.warning("desktop voice failed for %s: %s", tid[:8], type(err).__name__)          # the kind of error only: no audio, no text
        return _error(502, "Voice did not work this time. Please try again.")
    finally:
        busy[tid] -= 1
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE desktop_voice_clips SET ok = true WHERE id = %s", (row["id"],))
    return {"transcript": text, "language": "unknown"}
