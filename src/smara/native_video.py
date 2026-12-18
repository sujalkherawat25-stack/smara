"""Video tools for Smara: voice lines, preview frames and finished MP4 reels, built into Smara.

The agent writes a composition: one HTML page with scenes timed by data-from / data-to and normal CSS animations (the
same way a Remotion project is built, without Node). video_render opens it in the PC's own Edge or Chrome, moves the page
to each frame's exact time, captures it, and encodes H.264 video and AAC sound with the browser's built-in encoders
(WebCodecs); a small writer here packs them into an MP4. Music beds and sound effects are generated in the browser too,
voices come from Sarvam (the owner's saved key) or from the voices Windows already has. Nothing needs installing.

Safety: files are read and written only inside the project folder, never over an existing file, and never inside
Smara's state folders. The composition page has no internet: it can load only files from the project folder, so a
page cannot send anything anywhere. Voice lines go to Sarvam only through video_voice, which asks the owner first.
Nothing here posts or uploads a video; the owner shares it themselves.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import mimetypes
import os
import re
import sys
import time
import wave
from pathlib import Path
from urllib.parse import unquote, urlparse

from .native_docs import DocsError, INTERNAL, _inside, _new_path, _ours_and_untouched, _remember, _root, _tool
from . import video_mp4 as mp4
from .video_runtime import ENCODER_HTML, SEEK_JS, TEMPLATE_HTML

MAX_BYTES = 256 * 1024
ORIGIN = "https://smara-video.invalid"
MAX_SECONDS = 180
MAX_VIDEO_BYTES = 250 * 1024 * 1024
MAX_SOUND_FILE = 40 * 1024 * 1024
SOUNDS = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".webm"}
MOODS = ["warm", "nostalgic", "sad", "happy", "upbeat", "tense", "calm", "tanpura"]
EFFECTS = ["chime", "pop", "tick", "clock", "whoosh", "rise", "impact", "heartbeat", "rain", "applause", "typing", "buzz",
           "shutter", "bell", "ding"]
SARVAM_VOICES = {
    "female": ["simran_hi_latenight", "roopa_hi_companion", "shalini_hi_companion", "roopa_hi_narration", "shilpa_hi_narration",
               "simran_hi_narration", "tanya_hi_narration", "sanchita_hi_romantic", "ritu_hi_reels", "ishita_enhi_customer_expressive",
               "priya", "suhani"],
    "male": ["ratan_hi_latenight_warm", "shubh_hi_stories_dramatic", "shubh_hi_stories_mixed", "anand", "vijay", "ratan", "shubh"],
    "child": ["chhavi_hi_kids", "ritu_hi_kids"],
}
LANGUAGES = {"en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN", "mr-IN", "gu-IN", "pa-IN", "od-IN"}

_COMPOSITION = {"type": "string", "description": "The composition page inside the project, like video/reel.html"}
_SIZE = {"width": {"type": "integer", "description": "Width in pixels (default 1080)"},
         "height": {"type": "integer", "description": "Height in pixels (default 1920, a vertical reel)"}}
TOOLS = [
    _tool("video_new", "Start a video: writes a starter composition page (HTML) into the project with the timing rules, safe zones and ready "
          "styles (camera moves, fades, captions, film grain, vignette, sepia flashback, phone chat bubbles). Edit that page with your file "
          "tools to build the shots, then check frames with video_stills and make the MP4 with video_render.",
          {"path": {"type": "string", "description": "Like video/reel.html"}, "title": {"type": "string"}, **_SIZE}, ["path"]),
    _tool("video_voices", "List the voices video_voice can use on this PC: Sarvam voices (female, male, child; needs the owner's Sarvam key in "
          "Settings) and the Windows voices installed here (offline, plainer).", {}, readonly=True),
    _tool("video_voice", "Make spoken lines as WAV files in the project, one per line, and return each file's exact length in seconds so you can "
          "time the shots and captions to it. Uses Sarvam when the owner has saved a Sarvam key (natural Hindi and Indian-English voices; the "
          "text is sent to Sarvam and billed to the owner), otherwise a Windows voice on this PC. A line already made with the same text and "
          "voice is reused, not made again. Write numbers and English words the way they should sound.",
          {"lines": {"type": "array", "items": {"type": "object"}, "description": (
              "Up to 40 lines: {id: short name like 'l01-hook', text (up to 300 characters), voice?: a name from video_voices, "
              "language?: hi-IN|en-IN|..., pace?: 0.5-2 (1 is normal; 0.85-0.95 for emotional story lines), temperature?: 0.01-1 "
              "(higher is more expressive), pitch?: -0.75..0.75 (short-name Sarvam voices only)}")},
           "folder": {"type": "string", "description": "Where the WAV files go (default video/voices)"}}, ["lines"]),
    _tool("video_stills", "Preview a composition without making the video: captures frames at the times you give (or every few seconds) and "
          "returns one contact sheet picture with the times written on it. Use it after each change to check layout, words inside the safe "
          "zones, overlaps and Hindi text.",
          {"composition": _COMPOSITION, "times": {"type": "array", "items": {"type": "number"}, "description": "Seconds, up to 24"},
           "every": {"type": "number", "description": "Or one frame every this many seconds"},
           "duration": {"type": "number", "description": "Length of the video in seconds (needed with every)"},
           "path": {"type": "string", "description": "Where to save the sheet (default next to the composition, -stills.png)"}, **_SIZE},
          ["composition"]),
    _tool("video_render", "Make the finished MP4 (H.264 video with AAC sound, plays on phones, WhatsApp and Instagram) from a composition and "
          "a sound plan, on this PC. Loudness is levelled to -14 LUFS (the reel standard) with peaks under -1 dB. Takes about 3-6 seconds "
          "per second of video. Returns the length, size and loudness for your check.",
          {"composition": _COMPOSITION, "path": {"type": "string", "description": "Where the MP4 goes, like video/reel-v1.mp4"},
           "duration": {"type": "number", "description": "Seconds (0.5-180)"},
           "fps": {"type": "integer", "enum": [24, 25, 30], "description": "Frames per second (default 30)"},
           "audio": {"type": "array", "items": {"type": "object"}, "description": (
               "The sound plan, in any order: "
               "{file: 'video/voices/l01.wav', start: seconds, role: 'voice'|'music'|'sfx', volume?: 0-2, fade_in?, fade_out?, end?, offset?} "
               "for sound files in the project (voices from video_voice; music the owner gave you); "
               "{music: one of " + ", ".join(MOODS) + ", start?, end?, volume? (0.4-1), fade_in?, fade_out?} for a generated background bed; "
               "{sfx: one of " + ", ".join(EFFECTS) + ", start, volume?, length? (seconds, for clock/heartbeat/rain/applause/typing/rise/"
               "shutter)}; {silence: start, end} drops music and effects to nothing for a frozen moment (voices stay). "
               "Music ducks under voice lines by itself.")},
           "duck": {"type": "number", "description": "Music level while someone speaks, 0.1-1 (default 0.35)"},
           "replace": {"type": "boolean", "description": "Make it again over a video you made earlier (only if unchanged since)"}, **_SIZE},
          ["composition", "path", "duration"]),
]


def approval_mode(name: str) -> str:
    # A voice line sends the script text to Sarvam and is billed: the owner says yes first. Everything else stays on this PC.
    return "prompt" if name == "video_voice" else "approve"


class VideoError(DocsError):
    pass


# ------------------------------------------------------------------------------------------------ helpers
def _size(arguments: dict) -> tuple[int, int]:
    width, height = int(arguments.get("width") or 1080), int(arguments.get("height") or 1920)
    if not (240 <= width <= 1920 and 240 <= height <= 1920):
        raise VideoError("Width and height must be between 240 and 1920 pixels")
    return width - width % 2, height - height % 2


def _spec(arguments: dict, allowed: set[str]) -> dict:
    if not isinstance(arguments, dict):
        raise VideoError("Invalid arguments")
    extra = set(arguments) - allowed
    if extra:
        raise VideoError("Unexpected arguments: " + ", ".join(sorted(extra)))
    return arguments


def _composition(root: Path, value: str) -> Path:
    path = _inside(root, value, True)
    if path.suffix.lower() not in {".html", ".htm"}:
        raise VideoError("The composition must be an .html page in the project (make one with video_new)")
    return path


def _wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as clip:
        return round(clip.getnframes() / float(clip.getframerate()), 3)


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


# ------------------------------------------------------------------------------------------------ voices
def _sarvam_ready() -> bool:
    try:
        from .native_voice import voice_key
        voice_key()
        return True
    except Exception:
        return False


# Windows' own speech engine through PowerShell (System.Speech is on every Windows PC). The text, voice and file go in as
# environment values, never as part of the script, so a line of dialogue cannot become a command.
_PS_LIST = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo.Name + '|' + $_.VoiceInfo.Culture.Name }")
_PS_SPEAK = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
             "$names = $s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo }; "
             "$want = $env:SMARA_TTS_VOICE; $culture = $env:SMARA_TTS_CULTURE; "
             "$pick = $names | Where-Object { $want -and $_.Name -like ('*' + $want + '*') } | Select-Object -First 1; "
             "if (-not $pick) { $pick = $names | Where-Object { $_.Culture.Name -eq $culture } | Select-Object -First 1 }; "
             "if (-not $pick) { $pick = $names | Where-Object { $_.Culture.TwoLetterISOLanguageName -eq $culture.Substring(0,2) } | Select-Object -First 1 }; "
             "if ($pick) { $s.SelectVoice($pick.Name) }; $s.Rate = [int]$env:SMARA_TTS_RATE; "
             "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(48000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
             "[System.Speech.AudioFormat.AudioChannel]::Mono); $s.SetOutputToWaveFile($env:SMARA_TTS_OUT, $fmt); $s.Speak($env:SMARA_TTS_TEXT); "
             "$s.Dispose(); if ($pick) { $pick.Name } else { 'default' }")


def _powershell(script: str, extra: dict | None = None, timeout: int = 60) -> str:
    import subprocess
    environment = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", k, re.I)}
    environment.update(extra or {})
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=environment,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode != 0:
        raise VideoError("The Windows voice could not speak this line")
    return done.stdout.strip()


def _windows_voices() -> list[str]:
    if os.name != "nt":
        return []
    try:
        return [line.strip() for line in _powershell(_PS_LIST, timeout=30).splitlines() if "|" in line]
    except Exception:
        return []


def _sarvam_line(line: dict, http=None) -> bytes:
    from .native_voice import request, VoiceError
    import httpx
    speaker = line["voice"]
    body = {"text": line["text"], "language_code": line["language"], "speaker": speaker, "speech_sample_rate": 48000,
            "model": "bulbul:v4-flash" if "_" in speaker else "bulbul:v3", "pace": line["pace"], "temperature": line["temperature"]}
    if line.get("pitch") and body["model"] == "bulbul:v3":
        body["pitch"] = line["pitch"]
    owns = http is None
    http = http or httpx.Client(timeout=60, follow_redirects=False, trust_env=False)
    try:
        try:
            result = request(http, "/text-to-speech", json=body)
        except VoiceError as error:
            raise VideoError(str(error)) from None
    finally:
        if owns:
            http.close()
    audios = result.get("audios")
    if not isinstance(audios, list) or not audios or not isinstance(audios[0], str):
        raise VideoError("Sarvam returned no audio for line " + line["id"])
    raw = base64.b64decode(audios[0])
    if not raw.startswith(b"RIFF") or raw[8:12] != b"WAVE":
        raise VideoError("Sarvam returned audio that is not a WAV file")
    return raw


def _windows_line(line: dict, out: Path) -> str:
    if os.name != "nt":
        raise VideoError("No Sarvam key is saved and this PC has no Windows voices. Ask the owner to save a Sarvam key in Settings → Models.")
    installed = _windows_voices()
    if not any(v.split("|")[-1][:2] == line["language"][:2] for v in installed):
        raise VideoError(f"Line {line['id']}: this PC has no Windows voice for {line['language']} and no Sarvam key is saved. "
                         "Ask the owner to save a Sarvam key in Settings → Models (natural Hindi and Indian voices), then try again.")
    staged = out.with_suffix(".part")
    used = _powershell(_PS_SPEAK, {"SMARA_TTS_TEXT": line["text"], "SMARA_TTS_OUT": str(staged), "SMARA_TTS_VOICE": line["voice"],
                                   "SMARA_TTS_CULTURE": line["language"], "SMARA_TTS_RATE": str(max(-10, min(10, round((line["pace"] - 1) * 10))))})
    if not staged.is_file() or staged.stat().st_size < 100:
        staged.unlink(missing_ok=True)
        raise VideoError("The Windows voice made no sound for line " + line["id"])
    os.replace(staged, out)
    return used.splitlines()[-1] if used else "default"


def _clean_line(item, number: int) -> dict:
    if not isinstance(item, dict):
        raise VideoError("Each line is an object with at least text")
    text = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
    if not text or len(text) > 300:
        raise VideoError(f"Line {number}: give 1-300 characters of text (split longer speech into lines)")
    ident = re.sub(r"[^a-z0-9-]+", "-", str(item.get("id") or f"line-{number:02d}").lower()).strip("-")[:40] or f"line-{number:02d}"
    language = str(item.get("language") or ("hi-IN" if re.search(r"[ऀ-ॿ]", text) else "en-IN"))
    if language not in LANGUAGES:
        raise VideoError(f"Line {number}: language must be one of " + ", ".join(sorted(LANGUAGES)))
    pace = float(item.get("pace") or 1.0)
    temperature = float(item.get("temperature") if item.get("temperature") is not None else 0.6)
    pitch = float(item.get("pitch") or 0)
    if not (0.5 <= pace <= 2) or not (0.01 <= temperature <= 1) or not (-0.75 <= pitch <= 0.75):
        raise VideoError(f"Line {number}: pace 0.5-2, temperature 0.01-1, pitch -0.75..0.75")
    voice = re.sub(r"[^\w .()-]+", "", str(item.get("voice") or "")).strip()[:80]
    return {"id": ident, "text": text, "language": language, "pace": pace, "temperature": temperature, "pitch": pitch, "voice": voice}


def make_voices(root: Path, arguments: dict, http=None) -> dict:
    lines = arguments.get("lines")
    if not isinstance(lines, list) or not 1 <= len(lines) <= 40:
        raise VideoError("Give 1 to 40 lines")
    folder = _inside(root, str(arguments.get("folder") or "video/voices") + "/x.wav", False).parent
    folder.mkdir(parents=True, exist_ok=True)
    sarvam = _sarvam_ready()
    made, reused = [], 0
    for number, item in enumerate(lines, 1):
        line = _clean_line(item, number)
        if sarvam and not line["voice"]:
            line["voice"] = "simran_hi_latenight" if line["language"] == "hi-IN" else "roopa_hi_companion"
        sarvam_voice = sarvam and not line["voice"].lower().startswith("microsoft")
        engine = "sarvam" if sarvam_voice else "windows"
        key = hashlib.sha256(json.dumps({**line, "engine": engine}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:10]
        out = folder / f"{line['id']}-{key}.wav"
        voice_used = line["voice"]
        if out.is_file() and _ours_and_untouched(root, out):
            reused += 1
        else:
            if sarvam_voice:
                staged = out.with_suffix(".part")
                staged.write_bytes(_sarvam_line(line, http))
                os.replace(staged, out)
            else:
                voice_used = _windows_line(line, out)
            _remember(root, out)
        made.append({"id": line["id"], "file": _rel(root, out), "seconds": _wav_seconds(out.read_bytes()),
                     "voice": voice_used or "Windows default", "engine": engine})
    total = round(sum(item["seconds"] for item in made), 2)
    note = ("" if sarvam else "No Sarvam key is saved, so these are the PC's own Windows voices (plainer). For natural Hindi voices the owner "
            "saves a Sarvam key in Settings → Models.")
    return {"lines": made, "reused": reused, "spoken_seconds": total, **({"note": note} if note else {}),
            "next": "Time each shot and caption to these lengths (add 0.3-0.8 s of breath between lines), then use the files in video_render's audio."}


def list_voices() -> dict:
    return {"sarvam_key_saved": _sarvam_ready(), "sarvam": SARVAM_VOICES, "windows": _windows_voices(),
            "tips": "Emotional Hindi story: simran_hi_latenight (narrator), ratan_hi_latenight_warm (older man), chhavi_hi_kids / ritu_hi_kids "
                    "(children), roopa_hi_companion (brand sign-off). Ads with energy: ritu_hi_reels, ishita_enhi_customer_expressive. "
                    "Pace 0.85-0.95 for feeling, 1.0-1.1 for promos."}


# ------------------------------------------------------------------------------------------------ browser
class _Stage:
    """A headless Edge/Chrome with no internet: it serves only the project folder and the encoder page."""

    def __init__(self, root: Path, width: int, height: int):
        self.root, self.width, self.height = root, width, height

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        from .smara_bridge import find_browser
        executable = find_browser("auto")
        if not executable:
            raise VideoError("Making videos needs Microsoft Edge or Google Chrome on this PC, and none was found")
        self._runtime = sync_playwright().start()
        try:
            self.browser = self._runtime.chromium.launch(executable_path=executable, headless=True,
                                                         args=["--disable-dev-shm-usage", "--autoplay-policy=no-user-gesture-required",
                                                               "--hide-scrollbars", "--force-color-profile=srgb"])
        except Exception as exc:
            self._runtime.stop()
            raise VideoError("The PC's browser could not start for the video") from exc
        self.context = self.browser.new_context(viewport={"width": self.width, "height": self.height}, device_scale_factor=1,
                                                service_workers="block", accept_downloads=False, java_script_enabled=True)
        self.context.route("**/*", self._serve)
        return self

    def _serve(self, route):
        url = route.request.url
        if url.startswith(("data:", "blob:")):
            return route.continue_()
        if not url.startswith(ORIGIN + "/"):
            return route.abort()            # no internet, no file:// and no local network from a composition
        path = unquote(urlparse(url).path).lstrip("/")
        if path == "__smara__/encoder.html":
            return route.fulfill(status=200, content_type="text/html; charset=utf-8", body=ENCODER_HTML)
        try:
            target = _inside(self.root, path, True)
        except DocsError:
            return route.fulfill(status=404, body="not found")
        kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if kind.startswith("text/") or kind in {"application/javascript", "image/svg+xml"}:
            kind += "; charset=utf-8"
        return route.fulfill(status=200, content_type=kind, body=target.read_bytes())

    def page(self, composition: Path):
        page = self.context.new_page()
        page.set_default_timeout(60_000)
        page.add_init_script(SEEK_JS)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)[:200]))
        page.goto(ORIGIN + "/" + _rel(self.root, composition), wait_until="load")
        info = page.evaluate("() => window.__smaraReady()")
        if errors:
            raise VideoError("The composition page has a script error: " + errors[0])
        page.errors = errors
        return page, info

    def __exit__(self, *exc):
        try:
            self.browser.close()
        finally:
            self._runtime.stop()


def _capture(page, t: float, quality: int = 90) -> bytes:
    page.evaluate("t => window.__smaraSeek(t)", t)
    if page.errors:
        raise VideoError(f"The composition page has a script error at {t:.2f} s: " + page.errors[0])
    return page.screenshot(type="jpeg", quality=quality, animations="allow", caret="hide", scale="css")


# ------------------------------------------------------------------------------------------------ stills
def stills(root: Path, arguments: dict) -> dict:
    composition = _composition(root, arguments["composition"])
    width, height = _size(arguments)
    times = arguments.get("times")
    if not times:
        every, duration = float(arguments.get("every") or 0), float(arguments.get("duration") or 0)
        if every <= 0 or duration <= 0:
            raise VideoError("Give times, or every and duration")
        times = [round(every * i, 2) for i in range(int(duration / every) + 1)]
    if not isinstance(times, list) or not 1 <= len(times) <= 24:
        raise VideoError("Give 1 to 24 times (or a larger 'every')")
    times = [max(0.0, float(t)) for t in times]
    from PIL import Image, ImageDraw, ImageFont
    columns = min(6, len(times))
    rows = (len(times) + columns - 1) // columns
    cell_w = 300
    cell_h = round(cell_w * height / width)
    sheet = Image.new("RGB", (columns * cell_w + (columns + 1) * 8, rows * (cell_h + 40) + 8), (24, 24, 28))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except OSError:
        font = ImageFont.load_default()
    with _Stage(root, width, height) as stage:
        page, info = stage.page(composition)
        for index, t in enumerate(times):
            frame = Image.open(io.BytesIO(_capture(page, t))).convert("RGB").resize((cell_w, cell_h), Image.LANCZOS)
            x, y = 8 + (index % columns) * (cell_w + 8), 8 + (index // columns) * (cell_h + 40)
            sheet.paste(frame, (x, y))
            draw.text((x + 4, y + cell_h + 6), f"{t:.2f} s", fill=(240, 240, 240), font=font)
    target = arguments.get("path") or _rel(root, composition.with_name(composition.stem + "-stills.png"))
    out = _new_path(root, target, ".png", replace=True)
    sheet.save(out, optimize=True)
    _remember(root, out)
    result = {"sheet": _rel(root, out), "times": times, "scenes_found": info.get("scenes", 0)}
    picture = io.BytesIO()
    preview = sheet.copy()
    preview.thumbnail((1600, 1600))
    preview.save(picture, format="JPEG", quality=80)
    return {**result, "_image": base64.b64encode(picture.getvalue()).decode()}


# ------------------------------------------------------------------------------------------------ render
def _audio_plan(root: Path, plan) -> list[dict]:
    if plan in (None, []):
        return []
    if not isinstance(plan, list) or len(plan) > 200:
        raise VideoError("audio is a list of up to 200 items")
    tracks = []
    for number, item in enumerate(plan, 1):
        if not isinstance(item, dict):
            raise VideoError(f"Sound item {number} must be an object")
        common = {k: float(item[k]) for k in ("start", "end", "volume", "fade_in", "fade_out", "offset", "length") if item.get(k) is not None}
        if common.get("volume", 1) < 0 or common.get("volume", 1) > 2:
            raise VideoError(f"Sound item {number}: volume 0-2")
        if "file" in item:
            path = _inside(root, item["file"], True)
            if path.suffix.lower() not in SOUNDS or path.stat().st_size > MAX_SOUND_FILE:
                raise VideoError(f"Sound item {number}: use a WAV, MP3, M4A, OGG or FLAC file under 40 MB inside the project")
            role = item.get("role") or "voice"
            if role not in {"voice", "music", "sfx"}:
                raise VideoError(f"Sound item {number}: role is voice, music or sfx")
            tracks.append({"kind": "file", "name": _rel(root, path), "role": role, "data": base64.b64encode(path.read_bytes()).decode(), **common})
        elif "music" in item:
            if item["music"] not in MOODS:
                raise VideoError(f"Sound item {number}: music is one of " + ", ".join(MOODS))
            tracks.append({"kind": "music", "mood": item["music"], **common})
        elif "sfx" in item:
            if item["sfx"] not in EFFECTS:
                raise VideoError(f"Sound item {number}: sfx is one of " + ", ".join(EFFECTS))
            tracks.append({"kind": "sfx", "name": item["sfx"], **common})
        elif "silence" in item:
            tracks.append({"kind": "silence", "start": float(item["silence"]), "end": float(item.get("end") or float(item["silence"]) + 1)})
        else:
            raise VideoError(f"Sound item {number}: give file, music, sfx or silence")
    return tracks


def render(root: Path, arguments: dict, progress=None) -> dict:
    composition = _composition(root, arguments["composition"])
    width, height = _size(arguments)
    duration = float(arguments.get("duration") or 0)
    if not 0.5 <= duration <= MAX_SECONDS:
        raise VideoError(f"duration must be 0.5 to {MAX_SECONDS} seconds")
    fps = int(arguments.get("fps") or 30)
    if fps not in (24, 25, 30):
        raise VideoError("fps is 24, 25 or 30")
    duck = float(arguments.get("duck") if arguments.get("duck") is not None else 0.35)
    if not 0.1 <= duck <= 1:
        raise VideoError("duck is 0.1 to 1")
    tracks = _audio_plan(root, arguments.get("audio"))
    replace = bool(arguments.get("replace"))
    out = _new_path(root, arguments["path"], ".mp4", replace=replace)
    started = time.monotonic()
    frames = max(1, round(duration * fps))
    bitrate = int(min(12_000_000, max(2_500_000, width * height * fps * 0.13)))
    video_chunks, audio_chunks, sound = [], [], {}
    with _Stage(root, width, height) as stage:
        page, info = stage.page(composition)
        encoder = stage.context.new_page()
        encoder.goto(ORIGIN + "/__smara__/encoder.html", wait_until="load")
        codec = encoder.evaluate("a => window.startVideo(a[0], a[1], a[2], a[3])", [width, height, fps, bitrate])
        for index in range(frames):
            picture = base64.b64encode(_capture(page, index / fps)).decode()
            encoder.evaluate("a => window.addFrame(a[0], a[1])", [picture, index])
            if index % 45 == 44:
                video_chunks += encoder.evaluate("() => window.take('video', 100000)")
                if progress:
                    progress(index + 1, frames)
        finished = encoder.evaluate("() => window.finishVideo()")
        video_chunks += encoder.evaluate("() => window.take('video', 100000)")
        if tracks:
            sound = encoder.evaluate("s => window.makeAudio(s)", {"duration": frames / fps, "tracks": tracks, "duck": duck, "target_lufs": -14})
            while True:
                batch = encoder.evaluate("() => window.take('audio', 2000)")
                if not batch:
                    break
                audio_chunks += batch
    video = mp4.Track("video", mp4.VIDEO_TIMESCALE, base64.b64decode(finished["description"]), width=width, height=height)
    tick = mp4.VIDEO_TIMESCALE // fps
    shifts = [round(chunk[1] * mp4.VIDEO_TIMESCALE / 1_000_000) - number * tick for number, chunk in enumerate(video_chunks)]
    lowest = min(shifts) if shifts else 0
    for chunk, shift in zip(video_chunks, shifts):
        video.add(base64.b64decode(chunk[0]), tick, keyframe=chunk[3], offset=shift - lowest)
    tracks_out = [video]
    if audio_chunks:
        config = base64.b64decode(sound["description"]) if sound.get("description") else bytes([0x11, 0x90])
        audio = mp4.Track("audio", 48_000, config)
        for chunk in audio_chunks:
            audio.add(base64.b64decode(chunk[0]), round(chunk[2] * 48_000 / 1_000_000) if chunk[2] else 1024)
        tracks_out.append(audio)
    staged = out.with_name(out.stem + ".part.mp4")
    try:
        size = mp4.write(staged, tracks_out)
        if size > MAX_VIDEO_BYTES:
            raise VideoError("The video came out larger than 250 MB; make it shorter or smaller")
        os.replace(staged, out)
    finally:
        staged.unlink(missing_ok=True)
    _remember(root, out)
    result = {"path": _rel(root, out), "seconds": round(frames / fps, 2), "frames": frames, "fps": fps, "size": f"{width}x{height}",
              "megabytes": round(size / 1_048_576, 1), "codec": codec, "render_seconds": round(time.monotonic() - started, 1),
              "scenes_found": info.get("scenes", 0)}
    if tracks:
        result["sound"] = {"loudness_lufs": sound.get("lufs"), "loudness_before_levelling": sound.get("lufs_before"),
                           "peak_db": sound.get("peak_db"), "files_used": sound.get("files", [])}
    else:
        result["sound"] = "none (no audio plan given)"
    result["next"] = ("Check it: frames with video_stills at the key moments, the length against the script, loudness near -14 LUFS. "
                      "Then tell the owner the path. Never post or send it; the owner shares it.")
    return result


def new_composition(root: Path, arguments: dict) -> dict:
    width, height = _size(arguments)
    out = _new_path(root, arguments["path"], ".html")
    title = re.sub(r"[<>&\"]", "", str(arguments.get("title") or "Smara"))[:80]
    out.write_text(TEMPLATE_HTML.replace("__TITLE__", title).replace("__W__", str(width)).replace("__H__", str(height)), encoding="utf-8")
    _remember(root, out)
    return {"path": _rel(root, out), "size": f"{width}x{height}",
            "next": "Read it, then write your whole page with one apply_patch that has only '*** Add File' for this same path: it replaces "
                    "this starter. Do not delete the file first. Keep the timing rules at the top. Check with video_stills."}


def call(name: str, arguments: dict, workspace: str) -> dict:
    root = _root(workspace)
    if name == "video_new":
        return new_composition(root, _spec(arguments, {"path", "title", "width", "height"}))
    if name == "video_voices":
        return list_voices()
    if name == "video_voice":
        return make_voices(root, _spec(arguments, {"lines", "folder"}))
    if name == "video_stills":
        return stills(root, _spec(arguments, {"composition", "times", "every", "duration", "path", "width", "height"}))
    if name == "video_render":
        return render(root, _spec(arguments, {"composition", "path", "duration", "fps", "audio", "duck", "replace", "width", "height"}))
    raise VideoError("Unknown video tool")


def _content(out: dict) -> list[dict]:
    picture = out.pop("_image", None)
    parts = [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]
    if picture and os.environ.get("SMARA_MODEL_SEES_PICTURES") != "0":
        parts.append({"type": "image", "data": picture, "mimeType": "image/jpeg"})
    return parts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default="")
    args = parser.parse_args(argv)
    for stream in (sys.stdin, sys.stdout):   # frozen Python can pick a Windows codepage; Hindi text must survive
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    initialized = False
    for line in sys.stdin:
        identity = None
        try:
            if len(line) > 4 * MAX_BYTES:
                raise ValueError("Oversized request")
            request = json.loads(line)
            identity = request.get("id")
            if identity is None:
                continue
            if request.get("jsonrpc") != "2.0":
                raise ValueError("Invalid protocol")
            method = request.get("method")
            if method == "initialize":
                initialized = True
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "smara-video", "version": "1"}}
            elif method == "ping":
                result = {}
            elif not initialized:
                raise ValueError("Initialize first")
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = request.get("params") or {}
                try:
                    out = call(str(params.get("name")), params.get("arguments") or {}, args.workspace)
                    result = {"content": _content(out), "isError": False}
                except Exception as error:
                    message = str(error) if isinstance(error, (ValueError, KeyError)) else "Could not make the video (" + type(error).__name__ + ")"
                    if isinstance(error, KeyError):
                        message = "Missing " + str(error)
                    result = {"content": [{"type": "text", "text": "Video tool refused: " + re.sub(r"\s+", " ", message)[:500]}], "isError": True}
            else:
                raise ValueError("Unknown method")
            reply = {"jsonrpc": "2.0", "id": identity, "result": result}
        except (ValueError, TypeError, KeyError):
            reply = {"jsonrpc": "2.0", "id": identity, "error": {"code": -32600, "message": "Invalid request"}}
        print(json.dumps(reply, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
