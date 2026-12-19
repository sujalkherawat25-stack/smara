"""Smara for Windows updates, served by Smara itself.

Each release puts the signed Windows installer and a small manifest (latest.json) in DESKTOP_RELEASES_DIR (a named volume,
so releases of the server keep it). The app asks GET /desktop/update/windows/x86_64/<its version>; it gets 204 when it is
current, else the version, notes, download address and the installer's signature. The app checks that signature against
the public key built into it before installing, so a changed file on this server cannot be installed."""
import hashlib
import json
import logging
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse

router = APIRouter(prefix="/desktop")
logger = logging.getLogger(__name__)
FILE = re.compile(r"^[A-Za-z0-9 ._-]{1,120}\.exe$")
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
DEFAULT_BASE = "https://ai.syntarus.com/smara"


def releases_dir(app) -> Path:
    return Path(getattr(app.state.settings, "desktop_releases_dir", "") or "./data/desktop-releases")


def _version(text: str) -> tuple[int, ...] | None:
    return tuple(int(p) for p in text.split(".")) if VERSION.match(text or "") else None


def manifest(app) -> dict | None:
    try:
        data = json.loads((releases_dir(app) / "latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (_version(str(data.get("version"))) and FILE.match(str(data.get("file") or "")) and data.get("signature")):
        return None
    if not (releases_dir(app) / data["file"]).is_file():
        return None
    return data


async def _count(request: Request, kind: str, version: str) -> None:
    """Add one to today's count for this kind and version (for the operator dashboard). Never fails the request."""
    pool = getattr(request.app.state, "pool", None)
    if pool is None:
        return
    try:
        async with pool.connection() as conn:
            await conn.execute(
                """INSERT INTO desktop_feed_counts (day, kind, version, n) VALUES (current_date, %s, %s, 1)
                   ON CONFLICT (day, kind, version) DO UPDATE SET n = desktop_feed_counts.n + 1""", (kind, version))
    except Exception:
        logger.warning("[desktop] feed count failed", exc_info=True)


def _file_version(name: str) -> str:
    found = re.search(r"\d+\.\d+\.\d+", name or "")
    return found.group(0) if found else "unknown"


INSTALL_ID = re.compile(r"^[0-9a-f]{32}$")


@router.post("/checkin", status_code=204)
async def checkin(request: Request):
    """The app's anonymous daily "this install is open" (see the app's checkin.rs). Takes a random install id, the version
    and store/direct; keeps one row per install and one per install per day. Bad input is ignored without an error."""
    try:
        body = await request.json()
    except ValueError:
        return Response(status_code=204)
    if not isinstance(body, dict):
        return Response(status_code=204)
    install_id, version, channel = str(body.get("install_id") or "").lower(), str(body.get("version") or ""), body.get("channel")
    pool = getattr(request.app.state, "pool", None)
    if pool is None or not INSTALL_ID.match(install_id) or not VERSION.match(version) or channel not in ("store", "direct"):
        return Response(status_code=204)
    try:
        async with pool.connection() as conn:
            await conn.execute(
                """INSERT INTO desktop_installs (install_id, version, channel) VALUES (%s, %s, %s)
                   ON CONFLICT (install_id) DO UPDATE SET last_seen = current_date, version = EXCLUDED.version,
                                                          channel = EXCLUDED.channel""", (install_id, version, channel))
            await conn.execute(
                """INSERT INTO desktop_install_days (day, install_id, version, channel) VALUES (current_date, %s, %s, %s)
                   ON CONFLICT (day, install_id) DO NOTHING""", (install_id, version, channel))
    except Exception:
        logger.warning("[desktop] check-in failed", exc_info=True)
    return Response(status_code=204)


@router.get("/update/{target}/{arch}/{current}")
async def update(target: str, arch: str, current: str, request: Request):
    app = request.app
    latest = manifest(app)
    have = _version(current)
    if have is not None and have > (0, 0, 1):          # 0.0.1 is the server's own release check, not an app
        await _count(request, "update_check", current)
    if latest is None or have is None or target != "windows" or arch != "x86_64" or _version(latest["version"]) <= have:
        return Response(status_code=204)
    base = (getattr(app.state.settings, "public_base_url", "") or DEFAULT_BASE).rstrip("/")
    return {"version": latest["version"], "notes": str(latest.get("notes") or "")[:2000],
            "pub_date": latest.get("pub_date") or None,
            "url": f"{base}/desktop/download/{latest['file'].replace(' ', '%20')}", "signature": latest["signature"]}


_hashes: dict[str, tuple[int, int, str]] = {}


def sha256_of(path: Path) -> str:
    """The installer's SHA-256, worked out once per file (it is about 140 MB) and again only if the file changes."""
    st = path.stat()
    seen = _hashes.get(str(path))
    if seen and seen[:2] == (st.st_mtime_ns, st.st_size):
        return seen[2]
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    _hashes[str(path)] = (st.st_mtime_ns, st.st_size, digest.hexdigest())
    return digest.hexdigest()


INSTALL_SCRIPT = """# Smara for Windows: one-line install. Read it before you run it.
# It downloads the current installer from {base}, checks it against the fingerprint below, and opens the normal installer.
# It changes nothing else and sends nothing about you.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$version = '{version}'
$url = '{base}/desktop/windows'
$sha256 = '{sha}'
$file = Join-Path $env:TEMP ('Smara-' + $version + '-setup.exe')
Write-Host ('Downloading Smara for Windows ' + $version + ' ...')
Invoke-WebRequest -Uri $url -OutFile $file -UseBasicParsing
$got = (Get-FileHash -Path $file -Algorithm SHA256).Hash.ToLower()
if ($got -ne $sha256) {{ Remove-Item $file -Force; throw 'The download did not match its fingerprint, so nothing was installed.' }}
Write-Host 'Download checked.'
if ($env:SMARA_INSTALL_CHECK_ONLY) {{ Remove-Item $file -Force; Write-Host 'Check only: nothing was installed.'; return }}
Write-Host 'Opening the installer. When it finishes, open the Smara app and press Sign in.'
Start-Process -FilePath $file -Wait
Remove-Item $file -Force -ErrorAction SilentlyContinue
"""


@router.get("/install.ps1", response_class=PlainTextResponse)
async def install_script(request: Request):
    """The one-line install (irm <this address> | iex). A file fetched this way carries no 'downloaded from the internet' mark, so Windows
    shows no SmartScreen box; the script checks the installer's fingerprint itself before it opens it."""
    latest = manifest(request.app)
    if latest is None:
        raise HTTPException(status_code=404)
    await _count(request, "install_script", latest["version"])
    base = (getattr(request.app.state.settings, "public_base_url", "") or DEFAULT_BASE).rstrip("/")
    body = INSTALL_SCRIPT.format(base=base, version=latest["version"], sha=sha256_of(releases_dir(request.app) / latest["file"]))
    return PlainTextResponse(body, headers={"Cache-Control": "no-cache"})


@router.get("/windows")
async def latest_installer(request: Request):
    """The public download: always the current installer, so a page or a chat can link one address that never goes stale."""
    latest = manifest(request.app)
    if latest is None:
        raise HTTPException(status_code=404)
    await _count(request, "site_download", latest["version"])
    return FileResponse(releases_dir(request.app) / latest["file"], media_type="application/octet-stream", filename=latest["file"],
                        headers={"Cache-Control": "no-cache"})


@router.get("/download/{name}")
async def download(name: str, request: Request):
    if not FILE.match(name):
        raise HTTPException(status_code=404)
    path = releases_dir(request.app) / name
    if not path.is_file():
        raise HTTPException(status_code=404)
    await _count(request, "update_download", _file_version(name))
    return FileResponse(path, media_type="application/octet-stream", filename=name)
