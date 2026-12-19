"""Files from the owner's chat to their own PC, with the task that needs them.

A file sent on WhatsApp or Telegram is kept in the shop's file space on this server and the agent knows it by a file_ref.
The PC knows nothing of that: a task saying "save the three attached photos" used to arrive as three references, and the PC
searched its whole disk for files that were never there (19 Dec 2026, about an hour and a half of work for nothing). Now
run_on_pc lists the files with the task, and the PC, which connects out as always, downloads exactly those, only while
that task is open."""
import asyncio
import hashlib
import json
import re

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import Response

from src.agent import policy
from src.ingest import owner_files
from src.ingest.media import MediaError

router = APIRouter(prefix="/bridge/tasks")

MAX_FILES = 10
MAX_TOTAL = 60 * 1024 * 1024
REF = re.compile(r"local:([A-Za-z0-9_-]{16,64}):([A-Za-z0-9._-]*)")
TOO_OLD = ("The owner sent files in the chat for this, but Smara on this PC is too old to receive them, so they are NOT on this PC: "
           "do not search for them. Do what can be done without them and say that Smara for Windows needs an update first.")


class CannotSend(ValueError):
    """Told to the agent in plain words; no task is started."""


def takers(app) -> dict:
    """Which shops' PCs fetch files from the chat (they ask for work with inbox=1)."""
    if not hasattr(app.state, "pc_file_takers"):
        app.state.pc_file_takers = {}
    return app.state.pc_file_takers


def _unique(name: str, taken: set[str]) -> str:
    """Phone photos are all called photo.jpg: the second becomes photo-2.jpg, so none replaces another."""
    stem, dot, ext = name.rpartition(".")
    stem, ext = (stem, dot + ext) if stem else (name, "")
    n, out = 1, name
    while out.lower() in taken:
        n += 1
        out = f"{stem}-{n}{ext}"
    taken.add(out.lower())
    return out


async def pick(app, ctx, args: dict, already: list | None = None) -> list[dict]:
    """The chat files this task needs: the ones the agent listed, and any whose reference is in the words of the task or of
    the owner's message. In the order the owner sent them."""
    listed = args.get("chat_files")
    listed = [str(v) for v in (listed if isinstance(listed, list) else [listed] if listed else []) if str(v or "").strip()]
    words = " ".join([str(args.get("task") or ""), *(str(v) for k in ("files", "facts") for v in _as_list(args.get(k))),
                      str(getattr(ctx, "owner_last", "") or ""), *listed])
    base, tokens = app.state.settings.owner_files_dir, []
    for ref in listed:
        if REF.search(ref):
            continue
        if not policy.can_open(ref, ctx):
            raise CannotSend(f"'{ref[:80]}' is not a file_ref from this chat; give the file_ref exactly as shown with the file, "
                             "or ask the owner to send the file again")
        from src.agent.actions import _fetch          # made here by the agent, or not kept yet: keep it, then it can travel
        try:
            data, _, name = await _fetch(app, ref, ctx)
            tokens.append(owner_files.save(base, ctx.tenant_id, name, data).split(":")[1])
        except (MediaError, owner_files.StorageFull, ValueError, OSError) as err:
            raise CannotSend(f"a file could not be prepared for the PC: {err}") from None
    tokens += [m.group(1) for m in REF.finditer(words)]
    had = {f["token"] for f in already or []}
    tokens = [t for t in dict.fromkeys(tokens) if t not in had]
    if not tokens:
        return []
    if len(tokens) + len(had) > MAX_FILES:
        raise CannotSend(f"at most {MAX_FILES} files can go to the PC with one task")
    from datetime import datetime, timezone
    known = {REF.match(f["file_ref"]).group(1): f for f in owner_files.agent_files(base, ctx.tenant_id, datetime.now(timezone.utc))
             if REF.match(f["file_ref"])}
    if any(t not in known for t in tokens):
        raise CannotSend("a file for this task is no longer kept here; ask the owner to send it again, then send the task")
    tokens.sort(key=lambda t: known[t]["no"])
    if sum(known[t]["bytes"] for t in tokens) + sum(f["size"] for f in already or []) > MAX_TOTAL:
        raise CannotSend(f"these files are over {MAX_TOTAL // (1024 * 1024)} MB together; send them in two tasks")
    taken, out = {f["name"].lower() for f in already or []}, []
    for token in tokens:
        data = await asyncio.to_thread(owner_files.read, base, ctx.tenant_id, token)
        out.append({"token": token, "name": _unique(known[token]["name"], taken), "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest()})
    return out


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value] if value else []


def named(text: str, files: list[dict]) -> str:
    """The task's words with each reference replaced by the name the file has on the PC. A reference means nothing there."""
    names = {f["token"]: f["name"] for f in files}
    return REF.sub(lambda m: names.get(m.group(1)) or m.group(2) or "a file", text)


def listed(files: list[dict]) -> list[dict]:
    return [{"name": f["name"], "size": f["size"], "sha256": f["sha256"]} for f in files]


async def _open_task(request: Request, authorization: str | None, task_id: str) -> tuple[dict, str]:
    from src.bridge.pc_tasks import OPEN, _device, _task
    dev = await _device(request, authorization)
    tid = str(dev["tenant_id"])
    task = await _task(request.app.state.pool, tid, task_id)
    if task["status"] not in OPEN:
        raise HTTPException(status_code=410, detail="that task is over")
    return task, tid


@router.get("/{task_id}/chat-files")
async def list_files(task_id: str, request: Request, authorization: str | None = Header(default=None)):
    task, _ = await _open_task(request, authorization, task_id)
    return {"files": listed(task["chat_files"])}


@router.get("/{task_id}/chat-files/{index}")
async def get_file(task_id: str, index: int, request: Request, authorization: str | None = Header(default=None)):
    task, tid = await _open_task(request, authorization, task_id)
    if not 0 <= index < len(task["chat_files"]):
        raise HTTPException(status_code=404, detail="no such file")
    try:
        data = await asyncio.to_thread(owner_files.read, request.app.state.settings.owner_files_dir, tid, task["chat_files"][index]["token"])
    except MediaError:
        raise HTTPException(status_code=410, detail="the owner deleted that file") from None
    return Response(data, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


async def attach(conn, task_id, files: list[dict]) -> None:
    await conn.execute("UPDATE pc_tasks SET chat_files = chat_files || %s::jsonb WHERE id = %s", (json.dumps(files), task_id))
