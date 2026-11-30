"""A file from the owner's PC to the owner's own chat.

When a PC task ends, the PC lists the files the owner asked to get: name, size and fingerprint, no contents. The chat shows
a card with the names and sizes. Only after the owner taps Send does the PC upload them, and this server accepts exactly the
approved bytes, once, within a day of the tap. The file passes through to the owner's chat and is not kept here. There is
no recipient to choose: it can only go to the owner of the shop the PC is signed in to."""
import asyncio
import hashlib
import json
import logging
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from src.bridge.pc_tasks import _device, _owner, _say, _task, worker_online
from src.loop.owner_channel import effective_reply, pick_channel, send_document_to_owner, send_to_owner, uses_link
from src.loop.whatsapp import text_message

log = logging.getLogger(__name__)
router = APIRouter(prefix="/bridge/tasks")

TYPES = {".pdf": "application/pdf",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
         ".csv": "text/csv", ".txt": "text/plain", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
MAX_BYTES = 25_000_000
MAX_FILES = 5
WHATSAPP_PHOTO_MAX = 5_000_000
OFFER_HOURS = 24
SENDING_STALE_S = 180       # an upload that stopped half way (a restart) may be tried again after this
REQUEST_PREFIX = "files:"


class Failed(BaseModel):
    reason: str = Field(default="", max_length=600)


def clean_name(name: str) -> str:
    """The bare file name, without anything that could disguise it on the card (new lines, hidden direction marks)."""
    text = "".join(c for c in str(name) if not unicodedata.category(c).startswith("C"))
    text = re.split(r"[\\/]", text)[-1].strip(" .")
    if len(text) <= 150:
        return text
    stem, dot, ext = text.rpartition(".")
    return stem[:150 - len(ext) - 1] + dot + ext if dot and len(ext) <= 8 else text[:150]


def _ext(name: str) -> str:
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


def size_text(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, round(n / 1024))} KB"


def checked(files: list) -> list[dict]:
    """The offered list as kept here, or [] if any entry is not acceptable (the PC refers to files by position)."""
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        return []
    out = []
    for f in files:
        if not isinstance(f, dict):
            return []
        name, size, digest = clean_name(f.get("name") or ""), f.get("size"), str(f.get("sha256") or "").lower()
        if (_ext(name) not in TYPES or type(size) is not int or not 0 < size <= MAX_BYTES
                or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            return []
        out.append({"name": name, "size": size, "sha256": digest, "state": "offered"})
    return out


def card_text(files: list[dict]) -> str:
    head = "Send this file from your PC to this chat?" if len(files) == 1 else f"Send these {len(files)} files from your PC to this chat?"
    return head + "\n\n" + "\n".join(f"• {f['name']} ({size_text(f['size'])})" for f in files)


async def offered(pool, task_id: str) -> bool:
    async with pool.connection() as conn:
        return await (await conn.execute(
            "SELECT 1 FROM pc_task_asks WHERE task_id::text = %s AND kind = 'files'", (task_id,))).fetchone() is not None


async def offer(app, tenant_id: str, task_id: str, files: list) -> bool:
    """Ask the owner whether to send these. True when the card is in their chat."""
    from src.config import pc_allowed
    kept = checked(files)
    if not kept or not pc_allowed(app.state.settings, tenant_id):
        return False
    tenant = await _owner(app, tenant_id)
    if tenant is None:
        return False
    text = card_text(kept)
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            """INSERT INTO pc_task_asks (tenant_id, task_id, request_id, kind, summary, files)
               VALUES (%s, %s, %s, 'files', %s, %s) ON CONFLICT (task_id, request_id) DO NOTHING RETURNING id""",
            (tenant_id, task_id, REQUEST_PREFIX + task_id, text, json.dumps(kept)))).fetchone()
    if row is None:
        return await offered(app.state.pool, task_id)
    aid = str(row["id"])
    await send_to_owner(app, tenant, {"messaging_product": "whatsapp", "to": tenant.owner_phone, "type": "interactive", "interactive": {
        "type": "button", "body": {"text": text[:1024]},
        "action": {"buttons": [{"type": "reply", "reply": {"id": f"pc_ok:{aid}", "title": "Send"}},
                               {"type": "reply", "reply": {"id": f"pc_no:{aid}", "title": "Don't send"}}]}}}, kind="owner_text")
    return True


async def answer(app, tenant_id: str, ask_id: str, allow: bool) -> str:
    """The owner tapped Send or Don't send."""
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            """UPDATE pc_task_asks SET answer = %s, answered_at = now()
                WHERE id::text = %s AND tenant_id = %s AND kind = 'files' AND answered_at IS NULL
                  AND created_at > now() - make_interval(hours => %s) RETURNING id""",
            ("allow" if allow else "deny", ask_id, tenant_id, OFFER_HOURS))).fetchone()
        if row is None:
            old = await (await conn.execute(
                "SELECT answered_at FROM pc_task_asks WHERE id::text = %s AND tenant_id = %s", (ask_id, tenant_id))).fetchone()
            if old is not None and old["answered_at"] is None:
                return "That offer is more than a day old, so nothing was sent. Ask me for the file again."
            return "That was already answered."
    if not allow:
        return "OK, nothing was sent. The file stays on your PC."
    if worker_online(app, tenant_id):
        return "OK, your PC is sending it. It will show up here."
    return "OK. Your PC is not online right now. If it comes back within a day, it will send the file then."


async def _approved(pool, tenant_id: str, task_id: str, conn=None, lock: bool = False) -> dict:
    sql = ("SELECT id, answer, answered_at, files FROM pc_task_asks WHERE task_id::text = %s AND tenant_id = %s AND kind = 'files'"
           + (" FOR UPDATE" if lock else ""))
    if conn is None:
        async with pool.connection() as fresh:
            row = await (await fresh.execute(sql, (task_id, tenant_id))).fetchone()
    else:
        row = await (await conn.execute(sql, (task_id, tenant_id))).fetchone()
    if row is None or row["answer"] != "allow":
        raise HTTPException(status_code=403, detail="the owner has not approved sending this")
    if row["answered_at"] < datetime.now(timezone.utc) - timedelta(hours=OFFER_HOURS):
        raise HTTPException(status_code=410, detail="that approval is more than a day old")
    return row


async def _mark(conn, ask_id, files: list, index: int, state: str) -> None:
    files[index] = {**files[index], "state": state, "at": time.time()}
    await conn.execute("UPDATE pc_task_asks SET files = %s WHERE id = %s", (json.dumps(files), ask_id))


async def _set_state(pool, ask_id, index: int, state: str) -> None:
    """Record what happened to a file already being handled. The approval was checked when the upload was accepted."""
    async with pool.connection() as conn:
        async with conn.transaction():
            row = await (await conn.execute("SELECT files FROM pc_task_asks WHERE id = %s FOR UPDATE", (ask_id,))).fetchone()
            if row is not None:
                await _mark(conn, ask_id, row["files"], index, state)


def _could_not(name: str, why: str) -> str:
    return f"I could not send “{name}” from your PC: {why}. The file is still on your PC."


async def _read(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail="the file is too large")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(status_code=413, detail="the file is too large")
    return bytes(data)


@router.post("/{task_id}/files/{index}")
async def upload(task_id: str, index: int, request: Request, authorization: str | None = Header(default=None)):
    """The PC uploads one approved file; it goes straight on to the owner's chat."""
    from src.config import pc_allowed
    dev = await _device(request, authorization)
    app, tid = request.app, str(dev["tenant_id"])
    pool = app.state.pool
    await _task(pool, tid, task_id)
    if not pc_allowed(app.state.settings, tid):
        raise HTTPException(status_code=403, detail="this account cannot use a PC")
    row = await _approved(pool, tid, task_id)
    if not 0 <= index < len(row["files"]):
        raise HTTPException(status_code=404, detail="no such file in this offer")
    data = await _read(request, row["files"][index]["size"])
    async with pool.connection() as conn:
        async with conn.transaction():
            row = await _approved(pool, tid, task_id, conn, lock=True)      # one upload at a time sends it
            item = row["files"][index]
            if item["state"] in ("sent", "failed"):
                return {"sent": item["state"] == "sent", "repeat": True}
            if item["state"] == "sending" and time.time() - item.get("at", 0) < SENDING_STALE_S:
                raise HTTPException(status_code=409, detail="this file is being sent")
            if len(data) != item["size"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise HTTPException(status_code=422, detail="these are not the bytes the owner approved")
            await _mark(conn, row["id"], row["files"], index, "sending")
    name, mime = item["name"], TYPES[_ext(item["name"])]
    tenant = await _owner(app, tid)
    if tenant is None:
        raise HTTPException(status_code=404, detail="this shop no longer exists")
    reply = effective_reply(None)
    if (mime.startswith("image/") and len(data) > WHATSAPP_PHOTO_MAX and not uses_link(app, tenant, reply)
            and pick_channel(app, tenant, datetime.now(timezone.utc), reply) != "telegram"):
        await _set_state(pool, row["id"], index, "failed")
        await _say(app, tid, _could_not(name, "WhatsApp takes photos only up to 5 MB"))
        return {"sent": False}
    try:
        via = await send_document_to_owner(app, tenant, data, name, mime, "From your PC")
    except asyncio.CancelledError:
        raise
    except Exception as err:
        log.warning("a file from the PC was not sent (%s)", type(err).__name__)
        await _set_state(pool, row["id"], index, "offered")        # the PC tries again
        raise HTTPException(status_code=502, detail="the chat app did not take the file") from None
    if via == "window_closed":
        await _set_state(pool, row["id"], index, "failed")
        await _say(app, tid, _could_not(name, "WhatsApp only lets me send it within 24 hours of your last message"))
        return {"sent": False}
    await _set_state(pool, row["id"], index, "sent")
    return {"sent": True}


@router.post("/{task_id}/files/{index}/failed")
async def failed(task_id: str, index: int, body: Failed, request: Request, authorization: str | None = Header(default=None)):
    """The PC could not send an approved file: the owner is told, so they are not left waiting. Said once per file."""
    dev = await _device(request, authorization)
    app, tid = request.app, str(dev["tenant_id"])
    await _task(app.state.pool, tid, task_id)
    async with app.state.pool.connection() as conn:
        async with conn.transaction():
            row = await (await conn.execute(
                """SELECT id, answer, files FROM pc_task_asks WHERE task_id::text = %s AND tenant_id = %s AND kind = 'files'
                      FOR UPDATE""", (task_id, tid))).fetchone()
            if row is None or row["answer"] != "allow" or not 0 <= index < len(row["files"]):
                return {"ok": True, "told": False}
            item = row["files"][index]
            if item["state"] in ("sent", "failed"):
                return {"ok": True, "told": False}
            if item["state"] == "sending" and time.time() - item.get("at", 0) < SENDING_STALE_S:
                raise HTTPException(status_code=503, detail="still sending; report again later")      # it may yet arrive
            await _mark(conn, row["id"], row["files"], index, "failed")
    why = " ".join(body.reason.split())[:300].rstrip(" .") or "your PC did not say why"
    await _say(app, tid, _could_not(item["name"], why))
    return {"ok": True, "told": True}
