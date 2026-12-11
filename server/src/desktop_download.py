"""Invite-only download of Smara Desktop (Windows).

The installer is not linked on any public page. A person Smara already knows (a shop in the database, reached from their own
WhatsApp or Telegram chat) writes "desktop" and gets a one-time link. The link opens a plain page with one button; the button
(a POST, so a chat app's link preview cannot use it up) streams the current installer from the releases folder that the app's own
updater also uses (src/desktop_updates.py).

A link: 24 hours, at most MAX_USES downloads (a broken download can be retried), only its hash is stored, at most
MAX_LINKS_PER_DAY per person. A link that is unknown, expired or used up gets one plain page that does not say which of those it is.
The log says only that a download happened or was refused: never an address, a name or a message.
"""
import hashlib
import html
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone

from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse

from src.desktop_updates import manifest, releases_dir

log = logging.getLogger(__name__)
router = APIRouter()
LINK_TTL = timedelta(hours=24)
MAX_USES = 3
MAX_LINKS_PER_DAY = 5
MAX_BAD_PER_MINUTE = 30                     # wrong links, all callers together: a wall against guessing (192-bit tokens anyway)
COMMANDS = frozenset({"desktop", "download desktop", "desktop download", "smara desktop", "download smara desktop",
                      "windows app", "download windows app", "desktop app", "get desktop"})
_bad: list[float] = []

NOT_READY = "The Windows app is not ready to download yet. Please ask again in a few days."
NOT_OPEN = ("Smara Desktop is only open to people who have been invited to the beta. It is not open to your account yet. "
            "Write to us and we will let you know when it is.")
UNSIGNED = ("Windows may show a blue warning (\"Windows protected your PC\") because the installer is not signed with a paid "
            "Windows certificate yet. If you downloaded it from the link above, click More info, then Run anyway.")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def is_command(cmd: str) -> bool:
    return cmd in COMMANDS


def _bad_ok() -> bool:
    now = time.monotonic()
    _bad[:] = [t for t in _bad if now - t < 60]
    return len(_bad) < MAX_BAD_PER_MINUTE


def _note_bad() -> None:
    _bad.append(time.monotonic())


async def new_link(pool, settings, tenant_id: str) -> str | None:
    """A fresh one-time link, or None when this person already asked MAX_LINKS_PER_DAY times today."""
    token = secrets.token_urlsafe(24)
    async with pool.connection() as conn:
        n = await (await conn.execute("SELECT count(*) AS n FROM desktop_download_links WHERE tenant_id = %s AND created_at > now() - interval '24 hours'",
                                      (tenant_id,))).fetchone()
        if n["n"] >= MAX_LINKS_PER_DAY:
            return None
        await conn.execute("DELETE FROM desktop_download_links WHERE expires_at < now() - interval '7 days'")
        await conn.execute("UPDATE desktop_download_links SET expires_at = now() WHERE tenant_id = %s AND expires_at > now()", (tenant_id,))
        await conn.execute("INSERT INTO desktop_download_links (token_hash, tenant_id, expires_at, max_uses) VALUES (%s, %s, %s, %s)",
                           (_hash(token), tenant_id, datetime.now(timezone.utc) + LINK_TTL, MAX_USES))
    return f"{settings.public_base_url.rstrip('/')}/desktop/get?t={token}"


async def reply_for(app, tenant_id: str) -> str:
    """What the chat answers to "desktop": the link plus the plain truth about the installer, or why there is none."""
    from src.config import pc_allowed
    s = app.state.settings
    if not pc_allowed(s, tenant_id):
        return NOT_OPEN
    if manifest(app) is None:
        return NOT_READY
    link = await new_link(app.state.pool, s, tenant_id)
    if link is None:
        return f"You already asked for {MAX_LINKS_PER_DAY} download links today. Please use the latest one, or ask again tomorrow."
    return ("Here is your one-time link to download Smara Desktop for Windows (it works for 24 hours, and for a few downloads):\n"
            f"{link}\n\n{UNSIGNED}\n\n"
            "After installing, open it and press Sign in. It shows a short code: send me \"login\" followed by that code from this "
            "chat, and answer YES when I ask. Nobody can sign in to your account without that. Do not share the link.")


PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta name="referrer" content="no-referrer"><title>Smara Desktop for Windows</title>
<style>:root{--bg:#f7f6f2;--ink:#1c1b19;--muted:#5f5a52;--accent:#0b6b4f}
@media (prefers-color-scheme:dark){:root{--bg:#151412;--ink:#eeeae4;--muted:#a49d92;--accent:#5cc79f}}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:560px;margin:0 auto;padding:28px 16px 60px}h1{font-size:24px;margin:0 0 6px}
button{padding:14px 20px;border:0;border-radius:10px;font-size:16px;font-weight:600;cursor:pointer;background:var(--accent);color:#fff}
.muted{color:var(--muted);font-size:14px}</style></head><body><main>__BODY__</main></body></html>"""


def _page(body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(PAGE.replace("__BODY__", body), status_code=status, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def _refused() -> HTMLResponse:
    return _page("<h1>This link does not work</h1><p>It has expired, was already used, or is not a Smara link. "
                 "Send \"desktop\" to Smara in WhatsApp or Telegram for a new one.</p>", 404)


async def _usable(pool, token: str) -> bool:
    async with pool.connection() as conn:
        row = await (await conn.execute("SELECT 1 FROM desktop_download_links WHERE token_hash = %s AND uses < max_uses AND expires_at > now()",
                                        (_hash(token),))).fetchone()
    return row is not None


@router.get("/desktop/get", response_class=HTMLResponse)
async def get_page(request: Request, t: str = ""):
    if not _bad_ok():
        return _page("<h1>Too many tries</h1><p>Please wait a minute.</p>", 429)
    if not (t and len(t) <= 100 and await _usable(request.app.state.pool, t)):
        _note_bad()
        log.info("desktop download page refused")
        return _refused()
    if manifest(request.app) is None:
        return _page(f"<h1>Smara Desktop</h1><p>{html.escape(NOT_READY)}</p>", 503)
    return _page("<h1>Smara Desktop for Windows</h1><p>Windows only. This link is for you alone: do not share it.</p>"
                 f"<p>{html.escape(UNSIGNED)}</p>"
                 f'<form method="post" action="get"><input type="hidden" name="t" value="{html.escape(t)}">'
                 "<button type=\"submit\">Download the installer</button></form>"
                 "<p class=\"muted\">After installing, press Sign in in the app and confirm the code from your own Smara chat.</p>")


@router.post("/desktop/get")
async def download(request: Request):
    body = (await request.body())[:2000]                       # a plain form post: no extra package needed to read it
    t = (parse_qs(body.decode("utf-8", "ignore")).get("t") or [""])[0][:100]
    if not _bad_ok():
        return _page("<h1>Too many tries</h1><p>Please wait a minute.</p>", 429)
    latest = manifest(request.app)
    if latest is None:
        return _page(f"<h1>Smara Desktop</h1><p>{html.escape(NOT_READY)}</p>", 503)
    async with request.app.state.pool.connection() as conn:         # one statement: the use is counted before the file is sent
        row = await (await conn.execute(
            """UPDATE desktop_download_links SET uses = uses + 1
                WHERE token_hash = %s AND uses < max_uses AND expires_at > now() RETURNING tenant_id""", (_hash(t),))).fetchone() if t else None
    if row is None:
        _note_bad()
        log.info("desktop download refused")
        return _refused()
    log.info("desktop download started")
    return FileResponse(releases_dir(request.app) / latest["file"], media_type="application/octet-stream", filename=latest["file"],
                        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
