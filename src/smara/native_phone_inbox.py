"""Files the owner sent in the chat, brought to this PC with the task that needs them.

The server lists them with the task (or with a follow-up) and this PC downloads exactly those into one folder made for that
task ("From your phone/<task>" in the phone tasks project), checks size and fingerprint, and tells the task where they are.
Without this a task about "the attached photos" searched the whole PC for pictures that only ever existed in the chat."""
from __future__ import annotations

import hashlib
import os
import re
import time
import unicodedata
from pathlib import Path

import httpx

INBOX = "From your phone"
MAX_FILES, MAX_BYTES, TRIES = 10, 25_000_000, 3
PROGRAMS = {".exe", ".msi", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".hta", ".jar", ".lnk", ".reg", ".msix", ".appx"}
RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)
NOT_HERE = ("If this task is about a file, photo or document the owner sent in the chat and it is not listed here as saved on this PC, it "
            "did not reach this PC. Do not search the PC, chat apps or Smara's own folders for it: say at once that it did not arrive.")


def folder(workspace: str, goal_id: str) -> Path:
    return Path(workspace).resolve() / INBOX / goal_id[:8]


def plain_name(value) -> str:
    """A bare file name that can only land inside the task's own folder."""
    name = re.split(r"[\\/]", str(value or ""))[-1]
    # Only what Windows forbids or what could disguise a name goes; Hindi vowel signs and their joiners stay.
    name = "".join(c for c in name if c in "\u200c\u200d" or not unicodedata.category(c).startswith("C"))
    name = re.sub(r'[<>:"|?*]', "_", name).strip(" .")[:120]
    return f"file-{name}" if RESERVED.match(name) else name or "file"


def fetch(get, task_id: str, files: list, target: Path, only_new: bool = False) -> list[Path]:
    """Download the listed files in order. ``get(path)`` returns the bytes. Raises ValueError when one cannot be had."""
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise ValueError("too many files")
    saved: list[Path] = []
    for index, item in enumerate(files):
        size, digest = item.get("size"), str(item.get("sha256") or "")
        if type(size) is not int or not 0 <= size <= MAX_BYTES:
            raise ValueError("a file is too large")
        target.mkdir(parents=True, exist_ok=True)
        if target.resolve(strict=True) != target:
            raise ValueError("the folder for them is a link to somewhere else")
        path = target / plain_name(item.get("name"))
        if path.is_file() and path.stat().st_size == size and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            if not only_new:
                saved.append(path)
            continue
        for attempt in range(1, TRIES + 1):
            try:
                data = get(f"/bridge/tasks/{task_id}/chat-files/{index}")
                if len(data) == size and hashlib.sha256(data).hexdigest() == digest:
                    break
                problem = "it arrived damaged"
            except httpx.HTTPStatusError as err:
                if err.response.status_code < 500:
                    raise ValueError(f"{path.name} is no longer in the chat's files") from None
                problem = "the server did not answer"
            except httpx.HTTPError:
                problem = "the connection failed"
            if attempt == TRIES:
                raise ValueError(f"{path.name} could not be downloaded: {problem}")
            time.sleep(attempt)
        part = path.with_name(path.name + ".part")
        part.write_bytes(data)
        os.replace(part, path)
        if path.suffix.lower() in PROGRAMS and os.name == "nt":       # as a browser does, so Windows warns before running it
            try:
                Path(f"{path}:Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3\n", encoding="ascii")
            except OSError:
                pass
        saved.append(path)
    return saved


def told(paths: list[Path]) -> str:
    if not paths:
        return ""
    lines = "\n".join(f"{n}. {p}" for n, p in enumerate(paths, 1))
    return (f"Files the owner sent in the chat for this, already saved on this PC, in the order they were sent:\n{lines}\n"
            "Use these copies. To rename one, make a copy with the new name and leave this one as it is.")
