"""Smara Desktop updates, served by Smara itself.

Each release puts the signed Windows installer and a small manifest (latest.json) in DESKTOP_RELEASES_DIR (a named volume,
so releases of the server keep it). The app asks GET /desktop/update/windows/x86_64/<its version>; it gets 204 when it is
current, else the version, notes, download address and the installer's signature. The app checks that signature against
the public key built into it before installing, so a changed file on this server cannot be installed."""
import hashlib
import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse

router = APIRouter(prefix="/desktop")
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


@router.get("/update/{target}/{arch}/{current}")
async def update(target: str, arch: str, current: str, request: Request):
    app = request.app
    latest = manifest(app)
    have = _version(current)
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


INSTALL_SCRIPT = """# Smara Desktop for Windows: one-line install. Read it before you run it.
# It downloads the current installer from {base}, checks it against the fingerprint below, and opens the normal installer.
# It changes nothing else and sends nothing about you.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$version = '{version}'
$url = '{base}/desktop/windows'
$sha256 = '{sha}'
$file = Join-Path $env:TEMP ('Smara-Desktop-' + $version + '-setup.exe')
Write-Host ('Downloading Smara Desktop ' + $version + ' ...')
Invoke-WebRequest -Uri $url -OutFile $file -UseBasicParsing
$got = (Get-FileHash -Path $file -Algorithm SHA256).Hash.ToLower()
if ($got -ne $sha256) {{ Remove-Item $file -Force; throw 'The download did not match its fingerprint, so nothing was installed.' }}
Write-Host 'Download checked.'
if ($env:SMARA_INSTALL_CHECK_ONLY) {{ Remove-Item $file -Force; Write-Host 'Check only: nothing was installed.'; return }}
Write-Host 'Opening the installer. When it finishes, open Smara Desktop and press Sign in.'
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
    base = (getattr(request.app.state.settings, "public_base_url", "") or DEFAULT_BASE).rstrip("/")
    body = INSTALL_SCRIPT.format(base=base, version=latest["version"], sha=sha256_of(releases_dir(request.app) / latest["file"]))
    return PlainTextResponse(body, headers={"Cache-Control": "no-cache"})


@router.get("/windows")
async def latest_installer(request: Request):
    """The public download: always the current installer, so a page or a chat can link one address that never goes stale."""
    latest = manifest(request.app)
    if latest is None:
        raise HTTPException(status_code=404)
    return FileResponse(releases_dir(request.app) / latest["file"], media_type="application/octet-stream", filename=latest["file"],
                        headers={"Cache-Control": "no-cache"})


@router.get("/download/{name}")
async def download(name: str, request: Request):
    if not FILE.match(name):
        raise HTTPException(status_code=404)
    path = releases_dir(request.app) / name
    if not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type="application/octet-stream", filename=name)
