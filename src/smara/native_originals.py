"""The owner's files stay as they are until the owner says otherwise.

While a command or a file edit runs, the engine holds every document that was already in the project so that it can only be read
(vendor/codex/codex-rs/mxc-sandbox/src/originals.rs). What Smara made itself is listed in `made.jsonl` here, with its size and time
of change, and stays open to it; once the owner changes such a file it is theirs again. This module keeps that list for the files
Smara's own tools make, and puts a new version in place of an original after the owner's yes (`file_replace`).

Commands cannot write this folder: it is among Smara's own (native_secret_paths).
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
from pathlib import Path

ENVIRONMENT = "SMARA_ORIGINALS_RECORD"
MAX_RECORD = 2 * 1024 * 1024


def folder() -> Path:
    from .native_profiles import state_path
    return state_path().parent / "originals"


def _key(path: Path) -> str:
    return str(path).removeprefix("\\\\?\\").lower()


def _now(path: Path) -> dict:
    info = path.stat()
    return {"path": _key(path), "size": info.st_size, "changed": info.st_mtime_ns // 100}


def _made() -> dict:
    made = {}
    with contextlib.suppress(OSError):
        for line in (folder() / "made.jsonl").read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError, KeyError, TypeError):
                entry = json.loads(line)
                made[entry["path"]] = entry
    return made


def prepare() -> Path:
    """The record folder, ready for the engine. A list that has grown long keeps only the files that are still as Smara left them."""
    home = folder()
    home.mkdir(parents=True, exist_ok=True)
    record = home / "made.jsonl"
    with contextlib.suppress(OSError):
        if record.stat().st_size > MAX_RECORD:
            lines = []
            for entry in _made().values():
                with contextlib.suppress(OSError):
                    if _now(Path(entry["path"])) == entry:
                        lines.append(json.dumps(entry, ensure_ascii=False))
            staged = home / "made.new"
            staged.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
            os.replace(staged, record)
    return home


def remember(*paths: Path) -> None:
    """Smara made these files, so its later commands may change them."""
    with contextlib.suppress(OSError):
        home = prepare()
        lines = [json.dumps(_now(path), ensure_ascii=False) + "\n" for path in paths if path.is_file()]
        with open(home / "made.jsonl", "a", encoding="utf-8") as record:
            record.write("".join(lines))


def observe(message: dict) -> None:
    """A renamed file is the owner's. The engine lists the new name as Smara's when it writes it, and what may really be the
    owner's document would then be open to later commands without a yes."""
    item = (message.get("params") or {}).get("item")
    if (message.get("method") != "item/completed" or not isinstance(item, dict) or item.get("type") != "fileChange"
            or item.get("status") != "completed"):
        return
    moved = [Path(to) for change in item.get("changes") or [] if (to := (change.get("kind") or {}).get("move_path"))]
    if moved:
        with contextlib.suppress(OSError):
            with open(prepare() / "made.jsonl", "a", encoding="utf-8") as record:
                # The last line for a path counts, and no file has this size and time: not Smara's.
                record.write("".join(json.dumps({"path": _key(path), "size": 0, "changed": 0}, ensure_ascii=False) + "\n" for path in moved))


def ours(path: Path) -> bool:
    try:
        return _made().get(_key(path)) == _now(path)
    except OSError:
        return False


def replace(root: Path, original: Path, new_version: Path) -> bool:
    """Put `new_version` in place of `original` after keeping a copy of how it was. True when the new version's own file was removed."""
    if original == new_version or original.suffix.lower() != new_version.suffix.lower():
        raise ValueError("Give two different files of the same type")
    from . import native_backups
    if not native_backups.keep_copy(root, original):
        raise ValueError("A copy of the present file could not be kept, so nothing was replaced")
    staged = original.with_name(f"~$smara-{os.getpid()}{original.suffix}")
    try:
        shutil.copyfile(new_version, staged)
        os.replace(staged, original)
    except PermissionError:
        raise ValueError("The file is open in another program. Ask the owner to close it, then try again") from None
    finally:
        with contextlib.suppress(OSError):
            staged.unlink()
    draft = ours(new_version)
    remember(original)
    if draft:
        with contextlib.suppress(OSError):
            new_version.unlink()
            return True
    return False
