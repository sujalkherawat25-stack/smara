"""Copies of the owner's files, taken before Smara works on them.

Commands cannot write over the owner's documents (native_originals), but one that ran after an approval outside the sandbox, or a file
replaced on their word, can still turn out to be a mistake. So at the
start of every turn the documents there are copied to Smara's own folder, where commands cannot write (native_secret_paths). Only a
file that is new or changed since its last copy is copied. `file_versions` lists a file's copies and puts one back beside the file,
under a new name: getting a file back never writes over anything either.

Limits, so this stays small and quick: documents only (not pictures, video or code folders), files up to 25 MB, the newest 4,000 files,
five copies a file, 30 days, 1 GB in all. A turn never waits longer than WAIT_SECONDS; the copying goes on beside it.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path

KINDS = {".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".ods", ".docx", ".doc", ".odt", ".rtf", ".pdf", ".pptx", ".ppt", ".txt", ".md", ".json", ".xml"}
SKIP_DIRS = {"node_modules", "appdata", "__pycache__", "venv", "site-packages", "program files", "windows"}
BUILT = {"target", "dist", "build"}                       # skipped beside a code project only: "Target" is also where a shop keeps its sales targets
CODE_FILES = {"package.json", "cargo.toml", "pyproject.toml", "setup.py", "makefile"}
MAX_FILE, MAX_FILES, MAX_TOTAL = 25 * 1024 * 1024, 4000, 1024 ** 3
KEEP_COPIES, KEEP_SECONDS = 5, 30 * 86400
MAX_LOOKED_AT, WAIT_SECONDS = 60_000, 1.5
_LOCK = threading.Lock()


def folder() -> Path:
    from .native_profiles import state_path
    return state_path().parent / "file-backups"


def _home(workspace: Path) -> Path:
    key = os.path.normcase(str(Path(workspace).resolve()))
    return folder() / hashlib.sha256(key.encode()).hexdigest()[:20]


def _index(home: Path) -> dict:
    try:
        value = json.loads((home / "index.json").read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_index(home: Path, index: dict) -> None:
    staged = home / "index.json.new"
    staged.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    os.replace(staged, home / "index.json")


@contextlib.contextmanager
def _alone(home: Path):
    """One Smara process at a time in this folder (several chats can be open on one project): another one tidying up would remove copies
    that are not in its list yet. Yields False when the other one is still at it: it is copying the same files."""
    lock, held = home / "busy", False
    for _ in range(100):
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            held = True
            break
        except OSError:
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > 60:      # left by a process that was closed
                    lock.unlink()
                    continue
            time.sleep(.05)
    try:
        yield held
    finally:
        if held:
            with contextlib.suppress(OSError):
                lock.unlink()


def _documents(root: Path):
    """(path, stat) of the documents worth keeping, newest first."""
    from .native_ask_policy import SECRET_NAMES
    found, looked, waiting = [], 0, [root]
    while waiting and looked < MAX_LOOKED_AT:
        current = waiting.pop(0)                       # level by level: what lies near the top is what they work on
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        skip = SKIP_DIRS | BUILT if any(e.name.lower() in CODE_FILES for e in entries) else SKIP_DIRS
        for entry in entries:
            looked += 1
            name = entry.name.lower()
            try:
                if entry.is_symlink() or getattr(entry, "is_junction", bool)():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if name not in skip and not name.startswith((".", "$")):
                        waiting.append(Path(entry.path))
                elif os.path.splitext(name)[1] in KINDS and not name.startswith("~$") and not any(s in name for s in SECRET_NAMES):
                    info = entry.stat(follow_symlinks=False)
                    if 0 < info.st_size <= MAX_FILE and not getattr(info, "st_file_attributes", 0) & 0x401000:      # not a cloud file that would have to be downloaded
                        found.append((Path(entry.path), info))
            except OSError:
                continue
    found.sort(key=lambda item: -item[1].st_mtime_ns)
    return found[:MAX_FILES]


def _prune(home: Path, index: dict, now: float) -> None:
    for name in list(index):
        copies = index[name]
        # The newest copy stays as long as its file is unchanged, however old: it is the only one there is.
        index[name] = [c for i, c in enumerate(copies) if (i == len(copies) - 1 and c.get("here")) or now - c["taken"] < KEEP_SECONDS][-KEEP_COPIES:]
        if not index[name]:
            del index[name]
    every = sorted(((c["taken"], name, c) for name, copies in index.items() for c in copies), key=lambda x: x[0])
    total = sum(c["size"] for _, _, c in every)
    for _, name, copy in every:
        if total <= MAX_TOTAL:
            break
        total -= copy["size"]
        index[name].remove(copy)
        if not index[name]:
            del index[name]
    used = {c["file"] for copies in index.values() for c in copies}
    for path in home.iterdir():
        if path.suffix == ".copy" and path.name not in used:
            with contextlib.suppress(OSError):
                path.unlink()


def back_up(workspace) -> int:
    """Copy every document that has no copy of how it is now. Returns how many were copied."""
    root = Path(workspace).resolve()
    with _LOCK:
        home = _home(root)
        home.mkdir(parents=True, exist_ok=True)
        with _alone(home) as mine:
            return _copy_all(root, home) if mine else 0


def keep_copy(root: Path, path: Path) -> bool:
    """Make sure there is a copy of this one file as it is now, whatever its type or size."""
    root = Path(root).resolve()
    with _LOCK:
        home = _home(root)
        home.mkdir(parents=True, exist_ok=True)
        with _alone(home) as mine:
            info = path.stat()
            if mine:
                _copy_all(root, home, [(path, info)])
            copies = _index(home).get(path.relative_to(root).as_posix()) or [{}]
            return copies[-1].get("changed") == info.st_mtime_ns and copies[-1].get("size") == info.st_size


def _copy_all(root: Path, home: Path, only=None) -> int:
    index, copied, here = _index(home), 0, set()
    room = MAX_TOTAL
    for path, info in _documents(root) if only is None else only:
        name = path.relative_to(root).as_posix()
        here.add(name)
        room -= info.st_size
        if room < 0:
            break
        copies = index.setdefault(name, [])
        if copies and copies[-1]["size"] == info.st_size and copies[-1]["changed"] == info.st_mtime_ns:
            continue
        target = home / f"{hashlib.sha256(f'{name}|{info.st_mtime_ns}|{info.st_size}'.encode()).hexdigest()[:32]}.copy"
        staged = target.with_suffix(".new")
        try:
            shutil.copyfile(path, staged)
            os.replace(staged, target)
        except OSError:                            # open in another program, or gone: nothing to copy now
            with contextlib.suppress(OSError):
                staged.unlink()
            if not copies:
                del index[name]
            continue
        copies.append({"file": target.name, "size": info.st_size, "changed": info.st_mtime_ns, "taken": time.time()})
        copied += 1
        with contextlib.suppress(OSError):
            os.utime(home / "busy")
        if copied % 50 == 0:
            _save_index(home, index)               # a chat closed half-way keeps what was copied
    for name, copies in index.items():
        for copy in copies:
            copy["here"] = name in here or only is not None and copy.get("here", False)
    _prune(home, index, time.time())
    _save_index(home, index)
    return copied


def before_turn(workspace, wait: float = WAIT_SECONDS) -> None:
    """Back up beside the turn, waiting a moment so an ordinary folder is done before the first command can run. Never stops a turn."""
    def work():
        with contextlib.suppress(Exception):
            back_up(workspace)
    thread = threading.Thread(target=work, name="smara-file-backups", daemon=True)
    thread.start()
    thread.join(wait)


def _when(seconds: float) -> str:
    return time.strftime("%d %b %Y, %I:%M %p", time.localtime(seconds))


def versions(workspace, name: str) -> list[dict]:
    """The earlier copies of one file, newest first. A copy of how the file is now is not an earlier one, and would shift the numbers
    whenever the copying beside a turn gets to it."""
    home = _home(Path(workspace))

    def as_it_is_now(key, copy):
        with contextlib.suppress(OSError):
            info = (Path(workspace) / key).stat()
            return copy["changed"] == info.st_mtime_ns and copy["size"] == info.st_size
        return False

    wanted = str(name or "").replace("\\", "/").strip("/").lower()
    for key, copies in _index(home).items():
        if key.lower() == wanted:
            return [{"version": i + 1, "last_changed": _when(c["changed"] / 1e9), "copied": _when(c["taken"]), "bytes": c["size"], "_file": home / c["file"], "_name": key}
                    for i, c in enumerate(c for c in reversed(copies) if (home / c["file"]).is_file() and not as_it_is_now(key, c))]
    return []


def recent(workspace, limit: int = 40) -> list[str]:
    index = _index(_home(Path(workspace)))
    return sorted(index, key=lambda n: -index[n][-1]["taken"])[:limit]


def put_back(workspace, name: str, version: int) -> Path:
    """Save one copy beside where the file was, under a new name."""
    root = Path(workspace).resolve()
    found = next((v for v in versions(root, name) if v["version"] == version), None)
    if found is None:
        raise ValueError("There is no such copy of that file")
    original = root / found["_name"]
    target, count = original.with_name(f"{original.stem} (earlier copy){original.suffix}"), 1
    while target.exists():
        count += 1
        target = original.with_name(f"{original.stem} (earlier copy {count}){original.suffix}")
    if not target.parent.resolve().is_relative_to(root):
        raise ValueError("That folder is outside the project")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(found["_file"], target)
    return target
