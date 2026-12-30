"""Explicit Sarvam speech requests. No ambient recording or automatic sending."""
from __future__ import annotations

import argparse
import base64
import io
import json
from pathlib import Path
import wave

import httpx

API = "https://api.sarvam.ai"
MAX_AUDIO = 2 * 1024 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
LANGUAGES = {"en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN", "mr-IN", "gu-IN", "pa-IN", "od-IN"}
# Who speaks: Smara in a woman's voice, each employee in their own (native_agents.voice_of). The same list as the server's
# /bridge/tts: Sarvam bulbul:v3 voices measured as clearly a woman's or a man's, 29 Dec 2026.
SMARA_VOICE = "ishita"
FEMALE_VOICES = ("ishita", "priya", "neha", "shreya", "suhani", "kavya", "simran", "tanya", "shruti", "roopa", "pooja", "ritu", "kavitha", "rupali")
MALE_VOICES = ("shubh", "ratan", "rahul", "aditya", "anand", "kabir", "advait", "amit", "aayan", "vijay", "sunny", "mani")
VOICES = set(FEMALE_VOICES) | set(MALE_VOICES)
# MP3 is about a third of the size of WAV, so a spoken sentence reaches the window sooner.
FORMATS = {"wav": "audio/wav", "mp3": "audio/mpeg"}


def _audio_ok(raw, mime):
    if mime == "audio/mpeg":
        return raw.startswith(b"ID3") or (len(raw) > 1 and raw[0] == 0xFF and raw[1] & 0xE0 == 0xE0)
    return raw.startswith(b"RIFF") and raw[8:12] == b"WAVE"


class VoiceError(ValueError):
    """Fixed diagnostic, never raw provider text."""


def voice_key():
    from .native_documents import sarvam_key, DocumentError
    try:
        return sarvam_key("SMARA_VOICE_API_KEY")
    except DocumentError:
        raise VoiceError("Save a protected Sarvam key in Settings → Models before using voice. No audio was uploaded.") from None


NO_VOICE = "Sign in to Smara, or save a protected Sarvam key in Settings → Models, before using voice. No audio was uploaded."


def has_own_key():
    try:
        voice_key()
        return True
    except VoiceError:
        return False


def hosted_route():
    """(server, auth headers) when this PC is signed in to Smara, else None. The same owner token as Smara's model."""
    from .hosted_approvals import bridge_server, _saved
    from .native_profiles import unprotect
    saved = _saved()
    server = str(saved.get("server") or bridge_server() or "").rstrip("/")
    if not saved.get("token") or not server:
        return None
    try:
        return server, {"Authorization": "Bearer " + unprotect(saved["token"])}
    except Exception:
        return None


def hosted_transcribe(route, encoded, mime, http=None):
    """Turn a clip into text through the signed-in Smara account (no speech key on this PC). Only fixed messages come back."""
    server, headers = route
    try:
        if http is not None:
            reply = http.post(server + "/bridge/stt", headers=headers, json={"audio": encoded, "mime": mime})
        else:
            with httpx.Client(timeout=45, follow_redirects=False, trust_env=False) as own:
                reply = own.post(server + "/bridge/stt", headers=headers, json={"audio": encoded, "mime": mime})
    except httpx.HTTPError:
        raise VoiceError("Smara could not be reached. Check your internet connection. No automatic retry.") from None
    if reply.status_code == 401:
        raise VoiceError("Smara no longer accepts this PC. Sign in again from Settings.")
    if reply.status_code in (400, 413, 429):
        try:
            said = str(reply.json()["error"]["message"])[:200]
        except (ValueError, KeyError, TypeError):
            said = "Smara could not use that recording."
        raise VoiceError(said)
    if reply.status_code != 200:
        raise VoiceError("Voice did not work this time. Please try again.")
    try:
        value = reply.json()
        transcript = value["transcript"]
    except (ValueError, KeyError, TypeError):
        raise VoiceError("Smara returned no usable transcript") from None
    if not isinstance(transcript, str) or len(transcript) > 30000:
        raise VoiceError("Smara returned no usable transcript")
    return {"transcript": transcript, "language": value.get("language"), "model": "smara"}


def hosted_synthesize(route, text, language, http=None, voice=SMARA_VOICE, fmt="wav"):
    """Say a reply out loud through the signed-in Smara account (no speech key on this PC). Only fixed messages come back.
    A server from before voices and MP3 ignores both and answers with Smara's WAV, which plays the same."""
    server, headers = route
    body = {"text": text, "language": language, "voice": voice, "format": fmt}
    try:
        if http is not None:
            reply = http.post(server + "/bridge/tts", headers=headers, json=body)
        else:
            with httpx.Client(timeout=45, follow_redirects=False, trust_env=False) as own:
                reply = own.post(server + "/bridge/tts", headers=headers, json=body)
    except httpx.HTTPError:
        raise VoiceError("Smara could not be reached. Check your internet connection. No automatic retry.") from None
    if reply.status_code == 401:
        raise VoiceError("Smara no longer accepts this PC. Sign in again from Settings.")
    if reply.status_code in (400, 413, 429):
        try:
            said = str(reply.json()["error"]["message"])[:200]
        except (ValueError, KeyError, TypeError):
            said = "Smara could not say that."
        raise VoiceError(said)
    if reply.status_code != 200:
        raise VoiceError("Voice did not work this time. Please try again.")
    try:
        value = reply.json()
        audio = value["audio"]
        raw = base64.b64decode(audio, validate=True)
        mime = value.get("mime") if value.get("mime") in FORMATS.values() else "audio/wav"
    except (ValueError, KeyError, TypeError, AttributeError):
        raise VoiceError("Smara returned no playable audio") from None
    if len(raw) > MAX_AUDIO or not _audio_ok(raw, mime):
        raise VoiceError("Smara returned no playable audio")
    return {"audio": audio, "mime": mime, "model": "smara"}


def audio_bytes(encoded, mime):
    if not isinstance(encoded, str) or len(encoded) > ((MAX_AUDIO + 2) // 3) * 4:
        raise VoiceError("Audio exceeds the 2 MB upload limit. Record a shorter clip.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        raise VoiceError("Invalid audio encoding") from None
    mime = str(mime).split(";", 1)[0].lower()
    valid = raw.startswith(b"RIFF") and raw[8:12] == b"WAVE" if mime == "audio/wav" else raw.startswith(b"\x1aE\xdf\xa3") if mime == "audio/webm" else raw.startswith(b"OggS") if mime == "audio/ogg" else False
    if not raw or len(raw) > MAX_AUDIO or not valid:
        raise VoiceError("Choose a WAV, WebM or Ogg recording with matching audio bytes")
    if mime == "audio/wav":
        try:
            with wave.open(io.BytesIO(raw)) as recording:
                if recording.getnframes() / recording.getframerate() > 30:
                    raise VoiceError("Quick transcription supports clips up to 30 seconds")
        except (wave.Error, EOFError):
            raise VoiceError("Invalid WAV recording") from None
    return raw, mime


def request(http, path, **kwargs):
    try:
        with http.stream("POST", API + path, headers={"api-subscription-key": voice_key()}, **kwargs) as response:
            if response.status_code != 200:
                raise VoiceError(f"Sarvam speech request failed (HTTP {response.status_code}). No automatic retry; check the saved key or try again later.")
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > MAX_RESPONSE:
                    raise VoiceError("Speech response exceeds the 4 MB safety limit")
                data.extend(chunk)
            value = json.loads(data)
            if not isinstance(value, dict):
                raise ValueError
            return value
    except VoiceError:
        raise
    except (httpx.HTTPError, ValueError, TypeError):
        raise VoiceError("Speech provider or response is unavailable. No automatic retry.") from None


def warm(http):
    """Opens the kept helper's connection to the speech service in the background, once, so the first clip does not wait
    for that handshake. Nothing is sent but a plain look at the address; any failure is left for the first real request."""
    import threading
    if getattr(http, "_smara_warmed", False):
        return None
    http._smara_warmed = True
    route = None if has_own_key() else hosted_route()
    if route is None and not has_own_key():
        return None
    url = route[0] + "/health" if route else API

    def go():
        try:
            http.get(url, timeout=5)
        except Exception:
            pass
    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread


def operate(value, *, http=None):
    if not isinstance(value, dict):
        raise VoiceError("Invalid voice request")
    action = value.get("action")
    if action == "status":
        ready = has_own_key() or hosted_route() is not None
        if http is not None and ready:
            warm(http)
        return {"configured": ready, "stt_model": "saaras:v3", "tts_model": "bulbul:v3", "max_clip_seconds": 25,
            "detail": "Voice sends only the clip or text you explicitly choose, to Smara and its speech service (Sarvam)."}
    if action not in {"transcribe", "synthesize"}:
        raise VoiceError("Unsupported voice action")
    language = value.get("language", "en-IN")
    if language not in LANGUAGES and not (action == "transcribe" and language == "unknown"):
        raise VoiceError("Choose a supported speech language")
    voice = value.get("voice") if value.get("voice") in VOICES else SMARA_VOICE
    fmt = value.get("format") if value.get("format") in FORMATS else "wav"
    if action == "transcribe" and not has_own_key():       # a person's own saved key always wins; otherwise Smara's, once signed in
        route = hosted_route()
        if route is None:
            raise VoiceError(NO_VOICE)
        raw, mime = audio_bytes(value.get("audio"), value.get("mime"))
        return hosted_transcribe(route, base64.b64encode(raw).decode(), mime, http=http)
    if action == "synthesize" and not has_own_key():      # the same order for speaking a reply: own key, else the signed-in account
        route = hosted_route()
        if route is None:
            raise VoiceError(NO_VOICE)
        text = value.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 2500:
            raise VoiceError("Read-aloud requests support 1..2500 characters per chunk")
        return hosted_synthesize(route, text, language, http=http, voice=voice, fmt=fmt)
    owns = http is None
    http = http or httpx.Client(timeout=25, follow_redirects=False, trust_env=False)
    try:
        if action == "transcribe":
            raw, mime = audio_bytes(value.get("audio"), value.get("mime"))
            extension = {"audio/wav": "wav", "audio/webm": "webm", "audio/ogg": "ogg"}[mime]
            result = request(http, "/speech-to-text", files={"file": ("recording." + extension, raw, mime)},
                data={"model": "saaras:v3", "mode": "transcribe", "language_code": language})
            transcript = result.get("transcript")
            if not isinstance(transcript, str) or len(transcript) > 30000:
                raise VoiceError("Speech provider returned no usable transcript")
            return {"transcript": transcript, "language": result.get("language_code"), "model": "saaras:v3"}
        text = value.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 2500:
            raise VoiceError("Read-aloud requests support 1..2500 characters per chunk")
        result = request(http, "/text-to-speech", json={"text": text, "language_code": language,
            "model": "bulbul:v3", "speaker": voice, "speech_sample_rate": 22050, "output_audio_codec": fmt})
        audios = result.get("audios")
        if not isinstance(audios, list) or len(audios) != 1 or not isinstance(audios[0], str):
            raise VoiceError("Speech provider returned no playable audio")
        try:
            raw = base64.b64decode(audios[0], validate=True)
        except ValueError:
            raise VoiceError("Speech provider returned invalid audio") from None
        if len(raw) > MAX_AUDIO or not _audio_ok(raw, FORMATS[fmt]):
            raise VoiceError("Speech provider returned unsupported or oversized audio")
        return {"audio": audios[0], "mime": FORMATS[fmt], "model": "bulbul:v3"}
    finally:
        if owns:
            http.close()


IDLE_SECONDS = 600
MAX_REQUEST = 4_194_304


def answer(line, http):
    """One voice request from the window, as the one-off settings helper would answer it: {"result": ...} or {"error": ...}."""
    try:
        if len(line) > MAX_REQUEST:
            raise VoiceError("Voice request exceeds 4 MB; record a shorter clip")
        return {"result": operate(json.loads(line), http=http)}
    except ValueError as exc:                       # VoiceError and unreadable requests: fixed messages only
        return {"error": str(exc)}
    except Exception:                               # never raw OS or provider text, and the helper stays up for the next one
        return {"error": "Voice is unavailable on this PC right now. Try again."}


def serve(stdin, stdout, *, idle=IDLE_SECONDS):
    """The window keeps this one helper running for voice, instead of starting the packaged engine (about half a second)
    and a new connection to the speech service for every clip. One JSON request per line in, one reply per line out, in
    order. It ends when the window closes its input, or after `idle` seconds with no request."""
    import queue
    import threading
    lines = queue.Queue()

    def pump():
        try:
            for line in stdin:
                lines.put(line)
        finally:
            lines.put(None)
    threading.Thread(target=pump, daemon=True).start()
    with httpx.Client(timeout=45, follow_redirects=False, trust_env=False) as http:
        while True:
            try:
                line = lines.get(timeout=idle)
            except queue.Empty:
                return 0
            if line is None:
                return 0
            if not line.strip():
                continue
            stdout.write(json.dumps(answer(line, http), ensure_ascii=True) + "\n")
            stdout.flush()


def main(argv=None):
    from .native_runtime import configure_protocol_stdio
    import sys
    configure_protocol_stdio(sys.stdin, sys.stdout)
    parser = argparse.ArgumentParser(description="Explicit Sarvam voice input/output; audio or text is uploaded only by these commands")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    stt = commands.add_parser("transcribe")
    stt.add_argument("file", type=Path)
    stt.add_argument("--language", default="unknown")
    tts = commands.add_parser("speak")
    tts.add_argument("text")
    tts.add_argument("--language", default="en-IN")
    tts.add_argument("--out", type=Path, required=True)
    args = vars(parser.parse_args(argv))
    try:
        if args["action"] == "transcribe":
            path = args.pop("file")
            if path.stat().st_size > MAX_AUDIO:
                raise VoiceError("Audio exceeds the 2 MB upload limit")
            args["audio"] = base64.b64encode(path.read_bytes()).decode()
            args["mime"] = {".wav": "audio/wav", ".webm": "audio/webm", ".ogg": "audio/ogg"}.get(path.suffix.lower(), "")
        output = args.pop("out", None)
        if output and output.exists():
            raise VoiceError("Output exists; choose a new audio filename")
        if output and (not output.parent.is_dir() or output.suffix.lower() != ".wav"):
            raise VoiceError("Choose a new .wav file in an existing output folder")
        if args["action"] == "speak":
            args["action"] = "synthesize"
        result = operate(args)
        if output:
            with output.open("xb") as stream:
                stream.write(base64.b64decode(result.pop("audio")))
            result["output"] = str(output.resolve())
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (VoiceError, OSError) as exc:
        import sys
        print(str(exc) if isinstance(exc, VoiceError) else "Audio file is unavailable", file=sys.stderr)
        return 1
