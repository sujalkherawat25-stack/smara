"""What Smara says in the app: kept in the conversation log (the app reads it from there), then the phone is woken."""
import asyncio
import contextlib
import secrets
import shutil
import time
from pathlib import Path

from src import chatlog
from src.phone import push

MAX_FILE_BYTES = 45 * 1024 * 1024
KEEP_FILES_S = 30 * 86400
MAX_WAITING = 12             # files uploaded for a message that is not sent yet
KEEP_WAITING_S = 86400


def can_wake(app, tenant) -> bool:
    """A phone is signed in and can be told at once that something is new (so a reminder is on time there)."""
    return bool(getattr(tenant, "app_linked", False) and getattr(tenant, "app_push", False)
                and push.account(getattr(app.state, "settings", None)))


def _wake_soon(app, tenant_id: str) -> None:
    task = asyncio.create_task(push.wake(app, tenant_id))
    bg = getattr(app.state, "bg", None)
    if bg is not None:
        bg.add(task)
        task.add_done_callback(bg.discard)


async def say(app, tenant, payload: dict, *, kind: str, session_id: str | None) -> None:
    """Unlike the log of the other channels this write IS the delivery: a failure is raised, so the caller tries again."""
    await chatlog.add(app.state.pool, tenant.id, "app", "smara", chatlog.text_of(payload), kind=kind, session_id=session_id,
                      buttons=chatlog.buttons_of(payload), limit=chatlog.MAX_APP)
    _wake_soon(app, tenant.id)


def _folder(base: str, tenant_id: str) -> Path:
    from src.ingest.owner_files import _TENANT
    if not _TENANT.fullmatch(str(tenant_id)):
        raise ValueError("not an account id")
    return Path(base) / "_app" / str(tenant_id)


def _keep(folder: Path, data: bytes) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        with contextlib.suppress(OSError):
            if time.time() - old.stat().st_mtime > KEEP_FILES_S:
                old.unlink()
    token = secrets.token_urlsafe(18)
    (folder / token).write_bytes(data)
    return token


async def send_file(app, tenant, data: bytes, filename: str, mime: str, caption: str, *, session_id: str | None, ref: str | None) -> None:
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("file over the limit")
    token = await asyncio.to_thread(_keep, _folder(app.state.settings.owner_files_dir, tenant.id), data)
    await chatlog.add(app.state.pool, tenant.id, "app", "smara", f"[sent file: {filename}] {caption}".strip(), kind="owner_document",
                      session_id=session_id, ref=ref, file={"token": token, "name": filename, "mime": mime, "bytes": len(data)})
    _wake_soon(app, tenant.id)


def read_file(app, tenant_id: str, token: str) -> bytes | None:
    from src.ingest.owner_files import _TOKEN
    if not _TOKEN.fullmatch(token or ""):
        return None
    try:
        return (_folder(app.state.settings.owner_files_dir, tenant_id) / token).read_bytes()
    except OSError:
        return None


# Files the person sends: uploaded one by one, then one message names them all, so Smara reads them together.

def _waiting(base: str, tenant_id: str, upload_id: str) -> Path:
    from src.ingest.owner_files import _TOKEN
    if not _TOKEN.fullmatch(upload_id or ""):
        raise ValueError("not an upload id")
    return _folder(base, tenant_id) / "up" / upload_id


def put_upload(base: str, tenant_id: str, upload_id: str, data: bytes) -> bool:
    """Keep one uploaded file until its message comes (a day at most). False when too many are waiting already."""
    path = _waiting(base, tenant_id, upload_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    for old in path.parent.iterdir():
        with contextlib.suppress(OSError):
            if time.time() - old.stat().st_mtime > KEEP_WAITING_S:
                old.unlink()
    if not path.exists() and sum(1 for _ in path.parent.iterdir()) >= MAX_WAITING:
        return False
    path.write_bytes(data)
    return True


def has_upload(base: str, tenant_id: str, upload_id: str) -> bool:
    return _waiting(base, tenant_id, upload_id).is_file()


def move_uploads(base: str, tenant_id: str, uploads) -> list[dict]:
    """Put the files of one message in the person's own file space: [{"ref", "name", "mime", "bytes"}].
    Raises StorageFull when there is no room (files already moved stay), StoredFileGone when one is not there any more."""
    from src.ingest import owner_files
    kept = []
    for u in uploads:
        path = _waiting(base, tenant_id, u["id"])
        try:
            data = path.read_bytes()
        except OSError:
            raise owner_files.StoredFileGone(owner_files.GONE) from None
        kept.append({"ref": owner_files.save(base, tenant_id, u["name"], data), "name": u["name"], "mime": u["mime"], "bytes": len(data)})
        path.unlink(missing_ok=True)
    return kept


def erase_files(base: str, tenant_id: str) -> None:
    shutil.rmtree(_folder(base, tenant_id), ignore_errors=True)
