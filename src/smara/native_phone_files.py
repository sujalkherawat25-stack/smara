"""Files from the owner's PC to their own chat.

A phone task puts a copy of each file the owner wants into one folder made for that task ("Send to phone/<task>" in the
phone tasks project). When the task is done Smara offers exactly those files: the chat shows their names and sizes with
Send / Don't send. Only after Send does this PC upload them, and only the very same bytes (the server checks size and
fingerprint too). The destination is always the owner's own chat: nothing here, and nothing a file or a web page says,
can choose another."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from .native_phone_cleanup import has_original

OUTBOX = "Send to phone"
# Documents, sheets, slides, text and pictures. Programs, archives, keys, databases and settings files never go.
TYPES = (".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".txt", ".png", ".jpg", ".jpeg")
MAX_BYTES = 25_000_000
MAX_FILES = 5
OFFER_HOURS = 24
TRIES = 5


def shared_folder() -> str:
    """The same folder the browser helper calls Smara Shared (smara_bridge.SHARED_DIR)."""
    return str(Path(os.environ.get("SMARA_SHARED_DIR", Path.home() / "Smara" / "Shared")))


def outbox(workspace: str, goal_id: str) -> Path:
    return Path(workspace).resolve() / OUTBOX / goal_id[:8]


def instruction(folder: Path) -> str:
    """What a phone task is told about getting files to the owner."""
    return (f"If the owner wants a file in their chat (to get, send, share or see it), including one you made for them, put "
            f"a copy of exactly that file in the folder \"{folder}\" (create it) and nothing else there; copy it straight there "
            "and make no other copy. When the task ends, "
            "Smara shows the owner each file's name and size and sends it only if they tap Send. You cannot send anything "
            "yourself: never say a file was sent or will arrive; say it is ready to send. In your reply just name the file and "
            "say where its original is; leave out this folder, sizes in bytes and fingerprints. When its name and place make clear "
            "which file it is, do not upload it to an outside service just to read it before offering it. Only PDF, Word, Excel, "
            f"PowerPoint, CSV, text, PNG and JPG files up to {MAX_BYTES // 1_000_000} MB can go, {MAX_FILES} at most. "
            f"Smara's shared folder on this PC is \"{shared_folder()}\"; never make another folder with that name.")


def _direct(folder: Path) -> bool:
    """The folder is really where it says it is (no link pointing somewhere else)."""
    try:
        return folder.is_dir() and folder.resolve(strict=True) == folder
    except OSError:
        return False


def read_if_same(path: Path, size: int, digest: str) -> bytes | None:
    """The file's bytes, only if it is still exactly the file the owner was shown."""
    try:
        if not _direct(path.parent) or path.is_symlink() or path.resolve().parent != path.parent or path.stat().st_size != size:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return data if len(data) == size and hashlib.sha256(data).hexdigest() == digest else None


def collect(folder: Path) -> tuple[list[dict], list[str]]:
    """The files that can be offered, and in plain words why any other was left out."""
    offers: list[dict] = []
    left: list[str] = []
    if not _direct(folder):
        return offers, left
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return offers, left
    for path in entries:
        name = path.name
        try:
            if path.is_symlink() or not path.is_file() or path.resolve().parent != folder:
                left.append(f"{name}: only ordinary files can be sent, not folders or links")
                continue
            size = path.stat().st_size
            if name.startswith(".") or path.suffix.lower() not in TYPES:
                left.append(f"{name}: this kind of file cannot be sent")
            elif not size:
                left.append(f"{name}: the file is empty")
            elif size > MAX_BYTES:
                left.append(f"{name}: it is over {MAX_BYTES // 1_000_000} MB")
            elif len(offers) >= MAX_FILES:
                left.append(f"{name}: only {MAX_FILES} files can be sent at a time")
            else:
                data = path.read_bytes()
                offers.append({"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        except OSError:
            left.append(f"{name}: it could not be read")
    return offers, left


def discard(folder: Path, home: Path | None = None) -> None:
    """Remove the task's copies once nothing more will be sent. A copy goes only when an identical original is still on
    the PC; a file that exists nowhere else (one the task made straight into the folder) stays."""
    if not _direct(folder) or folder.parent.name != OUTBOX:
        return
    home = home or Path.home()
    for path in list(folder.iterdir()):
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_size and has_original(path, folder.parent, home):
                path.unlink()
        except OSError:
            pass
    for empty in (folder, folder.parent):
        try:
            empty.rmdir()
        except OSError:
            break
