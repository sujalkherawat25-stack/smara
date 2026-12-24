"""What Smara for Android talks to. Every call but the two sign-in ones needs the phone's own token (src/phone/auth.py).

    POST /app/v1/login/start, /login/poll      sign in, confirmed in the person's own WhatsApp or Telegram
    GET  /app/v1/me                            whose account this is
    GET  /app/v1/messages?before=              the conversation from every channel, newest page first
    GET  /app/v1/updates?after=&busy=          waits until there is something new (or WAIT_S passes)
    POST /app/v1/files/{upload_id}             one photo or file, uploaded before the message that names it
    POST /app/v1/messages, /messages/{id}/tap  what the person said (with files or a place) or chose
    GET  /app/v1/messages/{id}/file?n=         a file Smara sent, or the nth file the person sent
    POST /app/v1/messages/{id}/report          "this answer is wrong or harmful"
    GET  /app/v1/pc, POST /pc/stop, POST /pc/{id}/disconnect
    POST /app/v1/push, /logout, /account/delete
Speech uses /bridge/stt and /bridge/tts with the same token.
"""
import asyncio
import logging
import re
from urllib.parse import quote

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from src import tenants
from src.bridge import login, pc_tasks
from src.ingest import owner_files
from src.ingest.media import MediaError
from src.ingest.payload import InboundMessage, shared_text
from src.phone import auth, channel, push

log = logging.getLogger(__name__)
router = APIRouter(prefix="/app/v1")
WAIT_S = 25
PAGE = 50
PC_ONLINE_S = 120
NOT_READ = "Something went wrong and I could not read that. Please send it again."


class Start(BaseModel):
    name: str = Field(default="Android phone", max_length=60)


class Poll(BaseModel):
    secret: str = Field(min_length=10, max_length=100)


UPLOAD_ID = r"^[A-Za-z0-9_-]{16,64}$"
MAX_FILES = 10


class Attachment(BaseModel):
    id: str = Field(pattern=UPLOAD_ID)
    name: str = Field(min_length=1, max_length=200)
    mime: str = Field(default="application/octet-stream", max_length=100, pattern=r"^[\w.+-]+/[\w.+-]+$")


class Place(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy: float | None = Field(default=None, ge=0, le=1_000_000)      # metres
    address: str = Field(default="", max_length=300)


class Say(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")     # made by the app: a message sent twice on a bad line is read once
    text: str = Field(default="", max_length=8000)
    voice: bool = False
    files: list[Attachment] = Field(default=[], max_length=MAX_FILES)
    place: Place | None = None


class Tap(BaseModel):
    button: str = Field(min_length=1, max_length=300)


class Report(BaseModel):
    reason: str = Field(pattern="^(wrong|harmful|other)$")


class PushToken(BaseModel):
    token: str = Field(default="", max_length=4096)


class Delete(BaseModel):
    confirm: str = Field(max_length=40)


async def _phone(request: Request, authorization: str | None) -> dict:
    phone = await auth.phone_for_token(request.app.state.pool, (authorization or "").removeprefix("Bearer ").strip(),
                                       auth.app_version(request.headers.get("user-agent")))
    if phone is None:
        raise HTTPException(status_code=401, detail="signed out")
    return {**phone, "tenant_id": str(phone["tenant_id"])}


# ------------------------------------------------------------------ signing in

@router.post("/login/start")
async def login_start(body: Start, request: Request):
    ip = request.client.host if request.client else "?"
    if not login.start_ok(ip):
        raise HTTPException(status_code=429, detail="too many sign-in attempts; wait a few minutes")
    started = await auth.start(request.app.state.pool, body.name)
    if started is None:
        raise HTTPException(status_code=503, detail="sign-in is busy; try again in a minute")
    code, links = started["code"], {}
    try:
        links["telegram"] = f"https://t.me/{await request.app.state.tg.username()}?start=login_{code}"
    except Exception:
        pass
    if number := getattr(request.app.state.settings, "wa_display_number", ""):
        links["whatsapp"] = f"https://wa.me/{number}?text={quote('login ' + code)}"
    return {"secret": started["secret"], "code": code, "message": f"login {code}", "links": links,
            "expires_in": started["expires_in"], "interval": login.POLL_S}


@router.post("/login/poll")
async def login_poll(body: Poll, request: Request):
    return await auth.poll(request.app.state.pool, body.secret)


@router.get("/me")
async def me(request: Request, authorization: str | None = Header(default=None)):
    phone = await _phone(request, authorization)
    settings = request.app.state.settings
    t = await tenants.by_id(request.app.state.pool, phone["tenant_id"])
    if t is None:
        raise HTTPException(status_code=401, detail="signed out")
    return {"name": t.name, "phone": phone["name"], "push": push.account(settings) is not None,
            "voice": bool(getattr(settings, "sarvam_api_key", ""))}


# ------------------------------------------------------------------ reading the conversation

_COLS = "id, channel, role, kind, content, ref, buttons, tapped, file, created_at"


_PLACE = re.compile(r"^\[Shared location\] (?:(.*?), )?(https://maps\.google\.com/\?q=[-\d.,]+\d)(?:, accurate to about \d+ m)?")
_SENT_FILE = re.compile(r"^\[sent file: ([^\]\n]*)\] ?")        # how the log writes a file down for Smara; people see the file itself


def _view(r: dict) -> dict:
    ref, f = r["ref"] or "", r["file"]
    sent = (f or {}).get("items") or []                 # files the person sent from the app, with the words they wrote
    if sent:
        f = None
    text = _SENT_FILE.sub("" if f else r"Sent a file: \1\n", r["content"], count=1).strip() if r["role"] == "smara" else r["content"]
    if sent:
        text = r["file"].get("caption") or ""
    if r["role"] == "owner":                            # a shared place as people like to see it; the log keeps it as it came
        text = _PLACE.sub(lambda m: f"📍 {m[1] or 'My location'}\n{m[2]}", text, count=1)
    return {"id": r["id"], "from": r["role"], "channel": r["channel"], "text": text, "at": r["created_at"].isoformat(),
            "client_id": ref.rsplit(":", 1)[-1] if r["role"] == "owner" and ref.startswith("app:") else None,
            "buttons": r["buttons"] or [], "tapped": r["tapped"],
            "file": {"name": f["name"], "mime": f["mime"], "bytes": f["bytes"]} if f else None,
            "files": [{"name": i["name"], "mime": i["mime"], "bytes": i["bytes"]} for i in sent]}


@router.get("/messages")
async def messages(request: Request, before: int = 0, authorization: str | None = Header(default=None)):
    phone = await _phone(request, authorization)
    pool = request.app.state.pool
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            f"""SELECT {_COLS} FROM chat_messages WHERE tenant_id = %s AND (%s = 0 OR id < %s)
                 ORDER BY id DESC LIMIT %s""", (phone["tenant_id"], before, before, PAGE + 1))).fetchall()
    return {"messages": [_view(r) for r in reversed(rows[:PAGE])], "more": len(rows) > PAGE,
            "busy": await pc_tasks.hosted_run_active(pool, phone["tenant_id"]),
            "waiting": await pc_tasks.waiting_for(pool, phone["tenant_id"])}


@router.get("/updates")
async def updates(request: Request, after: int = 0, busy: bool = False, wait: int = WAIT_S,
                  authorization: str | None = Header(default=None)):
    """Answers as soon as there is a new line, or Smara starts or stops working; after `wait` seconds it answers anyway."""
    phone = await _phone(request, authorization)
    pool, tid = request.app.state.pool, phone["tenant_id"]
    clock = asyncio.get_running_loop().time
    deadline = clock() + max(0, min(wait, WAIT_S))
    while True:
        now_busy = await pc_tasks.hosted_run_active(pool, tid)
        async with pool.connection() as conn:
            rows = await (await conn.execute(
                f"SELECT {_COLS} FROM chat_messages WHERE tenant_id = %s AND id > %s ORDER BY id LIMIT 200", (tid, after))).fetchall()
        if rows or now_busy != busy or clock() >= deadline or await request.is_disconnected():
            return {"messages": [_view(r) for r in rows], "busy": now_busy, "waiting": await pc_tasks.waiting_for(pool, tid)}
        await asyncio.sleep(0.7)


# ------------------------------------------------------------------ saying something

async def _read(app, tenant_id: str, msg: InboundMessage) -> None:
    """One thing the person said or tapped, on the same road as a WhatsApp or Telegram message."""
    from src import limits
    from src.ingest.owner_flow import handle_owner
    from src.loop import restart
    from src.loop.owner_channel import resend_undelivered, send_to_owner
    from src.loop.whatsapp import text_message
    tenant = await tenants.by_id(app.state.pool, tenant_id)
    if tenant is None:
        return
    try:
        if (stop := await limits.admit(app, tenant, msg)):
            await send_to_owner(app, tenant, text_message(tenant.owner_phone, stop), kind="owner_text", reply_channel="app")
        else:
            await handle_owner(app, tenant, msg)
    except Exception:
        log.exception("a message from the app failed")
        await send_to_owner(app, tenant, text_message(tenant.owner_phone, NOT_READ), kind="owner_text", reply_channel="app")
    await restart.finished(app.state.pool, msg.wamid)              # not reached when the server is being stopped: it is taken up at the next start
    if (tenant := await tenants.by_id(app.state.pool, tenant_id)) is not None:        # gone when they just deleted the account
        await resend_undelivered(app, tenant, channel="app")


async def _accept(app, tenant_id: str, msg: InboundMessage) -> bool:
    """Take it once, then work on it in the background: the phone is not kept waiting while Smara thinks."""
    from src.ingest.dispatch import _claim
    if not await _claim(app, msg):
        return False
    await tenants.touch_owner_inbound(app.state.pool, tenant_id, "app")
    if getattr(app.state, "agent_background", True):
        task = asyncio.create_task(_read(app, tenant_id, msg))
        app.state.bg.add(task)
        task.add_done_callback(app.state.bg.discard)
    else:
        await _read(app, tenant_id, msg)
    return True


async def _sender(request: Request, tenant_id: str) -> str:
    t = await tenants.by_id(request.app.state.pool, tenant_id)
    return t.owner_phone if t else ""


@router.post("/files/{upload_id}")
async def upload(upload_id: str, request: Request, authorization: str | None = Header(default=None)):
    """The bytes of one file. The same id again replaces it, so a broken upload is simply sent again."""
    phone = await _phone(request, authorization)
    if not re.fullmatch(UPLOAD_ID, upload_id):
        raise HTTPException(status_code=422, detail="not an upload id")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > owner_files.MAX_BYTES:
        raise HTTPException(status_code=413, detail=owner_files.too_large_text(int(declared)))
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > owner_files.MAX_BYTES:
            raise HTTPException(status_code=413, detail=owner_files.too_large_text(len(data)))
    if not data:
        raise HTTPException(status_code=400, detail="That file is empty.")
    base = request.app.state.settings.owner_files_dir
    if not await asyncio.to_thread(channel.put_upload, base, phone["tenant_id"], upload_id, bytes(data)):
        raise HTTPException(status_code=429, detail="Too many files are waiting to be sent. Please send a message first.")
    return {"ok": True}


async def _seen(pool, wamid: str) -> bool:
    async with pool.connection() as conn:
        return await (await conn.execute("SELECT 1 FROM processed_messages WHERE wamid = %s", (wamid,))).fetchone() is not None


@router.post("/messages", status_code=202)
async def say(body: Say, request: Request, authorization: str | None = Header(default=None)):
    phone = await _phone(request, authorization)
    tid, text, wamid = phone["tenant_id"], body.text.strip(), f"app:{phone['tenant_id']}:{body.id}"
    if body.place:
        text = "\n".join([shared_text({"type": "location", "location": body.place.model_dump()}), text]).strip()
    if not text and not body.files:
        raise HTTPException(status_code=422, detail="nothing to send")
    more = {"kind": "text", "text": text}
    if body.files:
        if await _seen(request.app.state.pool, wamid):              # sent again after a lost answer: its files are already used
            return {"ok": True, "repeat": True}
        base = request.app.state.settings.owner_files_dir
        if not all(channel.has_upload(base, tid, f.id) for f in body.files):
            raise HTTPException(status_code=409, detail="That file did not arrive. Please pick it again.")
        more = {"kind": "document", "caption": text, "uploads": tuple(f.model_dump() for f in body.files)}
    new = await _accept(request.app, tid, InboundMessage(wamid=wamid, sender=await _sender(request, tid), channel="app",
                                                         spoken=body.voice, **more))
    return {"ok": True, "repeat": not new}


async def _line(pool, tenant_id: str, message_id: int) -> dict:
    async with pool.connection() as conn:
        row = await (await conn.execute(f"SELECT {_COLS} FROM chat_messages WHERE id = %s AND tenant_id = %s",
                                        (message_id, tenant_id))).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such message")
    return row


@router.post("/messages/{message_id}/tap", status_code=202)
async def tap(message_id: int, body: Tap, request: Request, authorization: str | None = Header(default=None)):
    """Only a button that really is under that message of this person can be tapped, and only once."""
    phone = await _phone(request, authorization)
    tid, pool = phone["tenant_id"], request.app.state.pool
    row = await _line(pool, tid, message_id)
    if body.button not in [b["id"] for b in row["buttons"] or []]:
        raise HTTPException(status_code=422, detail="no such button")
    async with pool.connection() as conn:
        won = await (await conn.execute("UPDATE chat_messages SET tapped = %s WHERE id = %s AND tapped IS NULL RETURNING id",
                                        (body.button, message_id))).fetchone()
    if won is None:
        raise HTTPException(status_code=409, detail="already answered")
    await _accept(request.app, tid, InboundMessage(wamid=f"app:{tid}:tap-{message_id}", sender=await _sender(request, tid),
                                                   kind="interactive", button_id=body.button, channel="app"))
    return {"ok": True}


@router.get("/messages/{message_id}/file")
async def file(message_id: int, request: Request, n: int = 0, authorization: str | None = Header(default=None)):
    phone = await _phone(request, authorization)
    row = await _line(request.app.state.pool, phone["tenant_id"], message_id)
    kept = row["file"] or {}
    if sent := kept.get("items"):                       # from their own file space: gone there ('delete 3') is gone here
        if not 0 <= n < len(sent):
            raise HTTPException(status_code=404, detail="no such file")
        try:
            data = await asyncio.to_thread(owner_files.read, request.app.state.settings.owner_files_dir, phone["tenant_id"], sent[n]["token"])
        except MediaError:
            raise HTTPException(status_code=410, detail="You deleted this file, or it is no longer kept.") from None
    else:
        data = await asyncio.to_thread(channel.read_file, request.app, phone["tenant_id"], kept.get("token", ""))
    if data is None:
        raise HTTPException(status_code=410, detail="this file is no longer kept; ask Smara to send it again")
    return Response(data, media_type="application/octet-stream", headers={"X-Content-Type-Options": "nosniff"})


@router.post("/messages/{message_id}/report")
async def report(message_id: int, body: Report, request: Request, authorization: str | None = Header(default=None)):
    phone = await _phone(request, authorization)
    pool = request.app.state.pool
    row = await _line(pool, phone["tenant_id"], message_id)
    if row["role"] != "smara":
        raise HTTPException(status_code=422, detail="only Smara's own messages can be reported")
    async with pool.connection() as conn:
        await conn.execute("INSERT INTO app_reports (tenant_id, message_id, reason) VALUES (%s, %s, %s) "
                           "ON CONFLICT (tenant_id, message_id) DO UPDATE SET reason = EXCLUDED.reason",
                           (phone["tenant_id"], message_id, body.reason))
    from src.ops_alert import ops_alert
    await ops_alert(request.app, f"app-report-{message_id}", f"Smara app: an answer was reported as {body.reason} (message {message_id}).")
    return {"ok": True}


# ------------------------------------------------------------------ their PC

def _asked(task: str) -> str:
    """The job itself, without the context Smara adds for the PC below it."""
    return re.split(r"\n\s*\n", task.strip(), maxsplit=1)[0]


@router.get("/pc")
async def pc(request: Request, authorization: str | None = Header(default=None)):
    phone = await _phone(request, authorization)
    pool, tid = request.app.state.pool, phone["tenant_id"]
    async with pool.connection() as conn:
        pcs = await (await conn.execute(
            """SELECT id, name, last_seen_at, last_seen_at > now() - make_interval(secs => %s) AS online
                 FROM bridge_devices WHERE tenant_id = %s AND revoked_at IS NULL ORDER BY last_seen_at DESC NULLS LAST LIMIT 10""",
            (PC_ONLINE_S, tid))).fetchall()
    return {"pcs": [{"id": str(p["id"]), "name": p["name"], "online": bool(p["online"]),
                     "last_seen": p["last_seen_at"].isoformat() if p["last_seen_at"] else None} for p in pcs],
            "tasks": [{"task": pc_tasks.clip(_asked(t["task"]), 200), "status": t["status"], "asking": t["asking"],
                       "at": t["created_at"].isoformat()} for t in await pc_tasks.open_tasks(pool, tid)]}


@router.post("/pc/stop")
async def pc_stop(request: Request, authorization: str | None = Header(default=None)):
    phone = await _phone(request, authorization)
    return {"stopped": len(await pc_tasks.stop_open(request.app, phone["tenant_id"], "stopped from the phone app"))}


@router.post("/pc/{pc_id}/disconnect")
async def pc_disconnect(pc_id: str, request: Request, authorization: str | None = Header(default=None)):
    """That PC is signed out: its helper token, and the approvals token that was given with it under the same name."""
    phone = await _phone(request, authorization)
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute(
            "UPDATE bridge_devices SET revoked_at = now() WHERE id::text = %s AND tenant_id = %s AND revoked_at IS NULL RETURNING name",
            (pc_id, phone["tenant_id"]))).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="no such PC")
        await conn.execute("UPDATE owner_desktop_tokens SET revoked_at = now() WHERE tenant_id = %s AND name = %s AND revoked_at IS NULL",
                           (phone["tenant_id"], row["name"]))
    return {"ok": True}


# ------------------------------------------------------------------ the account

@router.post("/push")
async def push_token(body: PushToken, request: Request, authorization: str | None = Header(default=None)):
    phone = await _phone(request, authorization)
    await auth.set_push(request.app.state.pool, phone, body.token.strip() or None)
    return {"ok": True}


@router.post("/logout")
async def logout(request: Request, authorization: str | None = Header(default=None)):
    phone = await _phone(request, authorization)
    await auth.sign_out(request.app.state.pool, phone["tenant_id"], phone["id"])
    return {"ok": True}


@router.post("/account/delete")
async def delete_account(body: Delete, request: Request, authorization: str | None = Header(default=None)):
    """Everything Smara holds about this person, on the same exact words as in the chat (src/erasure.py)."""
    from src import erasure
    phone = await _phone(request, authorization)
    if not erasure.is_account_confirm(body.confirm):
        raise HTTPException(status_code=422, detail=f"type {erasure.ACCOUNT_PHRASE} to confirm")
    if await erasure.erase_account(request.app, phone["tenant_id"]) is not None:
        raise HTTPException(status_code=503, detail="Nothing was deleted: the memory service did not answer. Try again in a few minutes.")
    return {"ok": True}
