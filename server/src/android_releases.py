"""Smara for Android outside the Play Store: one download page, the current APK, and what the app asks to learn of a newer one.

Each release puts the signed APK and a small manifest (latest.json) in the "android" folder of DESKTOP_RELEASES_DIR (the same
named volume as the Windows installers, so releases of the server keep it). The manifest is written last, after the APK, so
nobody is offered a file that is still uploading. Android itself refuses an update signed with another key, so a changed file
on this server cannot replace the installed app."""
import html
import json
import logging
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse

from src.desktop_updates import DEFAULT_BASE, releases_dir, sha256_of
from src.ingest import site_pages
from src.phone.auth import app_version

router = APIRouter(prefix="/android")
logger = logging.getLogger(__name__)
FILE = re.compile(r"^Smara-\d+\.\d+\.\d+\.apk$")
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
SHA = re.compile(r"^[0-9a-f]{64}$")
APK = "application/vnd.android.package-archive"


def folder(app) -> Path:
    return releases_dir(app) / "android"


def manifest(app) -> dict | None:
    """The current release, or None when there is none or the manifest is not right (then nothing is offered)."""
    try:
        data = json.loads((folder(app) / "latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not VERSION.match(str(data.get("version") or "")) or not FILE.match(str(data.get("file") or "")):
        return None
    if not isinstance(data.get("code"), int) or data["code"] < 1 or not SHA.match(str(data.get("sha256") or "")):
        return None
    path = folder(app) / data["file"]
    if not path.is_file():
        return None
    if sha256_of(path) != data["sha256"]:                       # half-copied or changed: never offered
        logger.error("[android] %s does not match its manifest", data["file"])
        return None
    return data


def _base(request: Request) -> str:
    return (getattr(request.app.state.settings, "public_base_url", "") or DEFAULT_BASE).rstrip("/")


async def _count(request: Request, kind: str, version: str) -> None:
    pool = getattr(request.app.state, "pool", None)
    if pool is None:
        return
    try:
        async with pool.connection() as conn:
            await conn.execute(
                """INSERT INTO desktop_feed_counts (day, kind, version, n) VALUES (current_date, %s, %s, 1)
                   ON CONFLICT (day, kind, version) DO UPDATE SET n = desktop_feed_counts.n + 1""", (kind, version))
    except Exception:
        logger.warning("[android] count failed", exc_info=True)


@router.get("/latest")
async def latest(request: Request):
    """What the app asks when it opens: the newest version and where to get it. 204 when there is no release."""
    found = manifest(request.app)
    await _count(request, "android_open", app_version(request.headers.get("user-agent")) or "unknown")   # each time an app opens
    if found is None:
        return Response(status_code=204)
    base = _base(request)
    return {"version": found["version"], "code": found["code"], "notes": str(found.get("notes") or "")[:600],
            "page": f"{base}/android", "url": f"{base}/android/smara.apk", "sha256": found["sha256"]}


@router.get("/smara.apk")
async def apk(request: Request):
    """Always the current APK, so a post can link one address that never goes stale."""
    found = manifest(request.app)
    if found is None:
        raise HTTPException(status_code=404)
    await _count(request, "android_download", found["version"])
    return FileResponse(folder(request.app) / found["file"], media_type=APK, filename=found["file"],
                        headers={"Cache-Control": "no-cache"})


@router.get("", response_class=HTMLResponse)
async def page(request: Request):
    found = manifest(request.app)
    await _count(request, "android_page", found["version"] if found else "none")
    if found is None:
        body = '<p>The Android app is not out yet. Smara works on WhatsApp and Telegram meanwhile.</p>'
    else:
        size = (folder(request.app) / found["file"]).stat().st_size / 1_000_000
        fingerprint = found["sha256"]
        notes = html.escape(str(found.get("notes") or ""))
        body = f"""
<p class="lede">The same Smara you chat with on WhatsApp and Telegram, in its own app: chat, voice, photos, files, and your PC's work.
This is an early test version for Android 8 and newer.</p>
<p><a class="btn btn-primary" href="android/smara.apk" download>Download Smara {html.escape(found['version'])} for Android</a>
<span class="small">{size:.0f} MB</span></p>
{f'<p><strong>New in this version:</strong> {notes}</p>' if notes else ''}
<h2>Install it</h2>
<ol><li>Open this page on your Android phone and press Download.</li>
<li>Open the downloaded file. Android asks whether your browser may install apps: allow it for this once.</li>
<li>Android may warn that the app is not from the Play Store. That is expected for a test version: choose to install anyway.</li>
<li>Open Smara and press Sign in. It opens Telegram or WhatsApp with a short message written for you: send it, then tap Yes.</li></ol>
<h2>Who can use it</h2>
<p>Smara is by invite during early access. If you are new, signing in puts you on the waitlist, and Smara messages you when you
are in. Then press Sign in in the app again.</p>
<h2>Updates</h2>
<p>The app tells you when a newer version is out and brings you back to this page. Install it over the old one: your chat stays.</p>
<h2>Check the download</h2>
<p>SHA-256 fingerprint of this file:<br><code class="fingerprint">{fingerprint}</code></p>
<p>Questions or problems: press and hold an answer in the app to report it, or write to <a href="mailto:{site_pages.EMAIL}">{site_pages.EMAIL}</a>.</p>"""
    return site_pages.page(request, "Smara for Android", f'<article class="doc-page"><h1>Smara for Android</h1>{body}</article>')
