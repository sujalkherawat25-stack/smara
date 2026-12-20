"""Whole tasks from the owner's phone to their own PC.

The owner writes on WhatsApp or Telegram; when the job needs their laptop (its files, apps, logins or own browser) the
hosted agent calls run_on_pc. The task waits here until the Smara app's background worker on that PC (signed in with the
device token) picks it up, runs it with the desktop agent at full speed, and reports back. While it runs, every approval
the desktop agent needs comes to the owner's chat as an Allow / Deny card, and a one-time code (OTP) it needs is asked in
the chat and typed in on the PC. Reminders and scheduled jobs stay on the hosted side. Nothing here gives the server
access to the PC: the PC connects out and fetches only its own shop's tasks and answers. Files the owner asked to get are
offered with the result and uploaded only after they tap Send (src/bridge/pc_send.py). Files they sent in the chat go to the PC
with the task (src/bridge/pc_files.py)."""
import asyncio
import json
import logging
import re
import time

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from src import tenants
from src.bridge import device, pc_files
from src.loop.owner_channel import send_to_owner
from src.ingest.secrets_in_chat import without_codes
from src.loop.whatsapp import text_message

log = logging.getLogger(__name__)
router = APIRouter(prefix="/bridge/tasks")

EXPIRE_HOURS = 6          # a task the PC never picked up is dropped after this (the owner is told)
POLL_S = 20
OTP = re.compile(r"^\s*(\d{4,8})\s*$")
# "482913 is the otp", "otp 482 913", "code: 4829", "ye lo otp 4829": one number, the word for it, and little else
OTP_SAID = re.compile(r"\b(?:otp|code|verification)\b", re.I)
OTP_NUMBER = re.compile(r"(?<![\d.,])(\d{4,8}|\d{3}[ -]\d{3})(?![\d.,]*\d)")
NOT_OTP = re.compile(r"\b(?:pin\s?code|coupon|promo|discount|voucher|rs|rupees|qr|hsn|invoice|order)\b|₹", re.I)
HOLD_S = 180              # a code that arrives before the PC has asked is kept this long (in memory only) for its question
ASK_FRESH_MINUTES = 15    # an OTP question older than this no longer captures the owner's next number
ASK_EXPIRE_HOURS = 2      # a task waiting this long on an unanswered Allow/Deny stops (the owner is told), so it never hangs
OPEN = ("queued", "running", "waiting")
CANCEL = "cancel:"        # request_id of the answer that tells the PC to stop the whole task (older PCs ignore it safely)
# A short typed "stop" / "deny" / "cancel" (English and Hinglish) while a task is on the PC stops that task. Only the whole
# message counts, so "stop the reminder for Ravi" or "don't stop" never matches.
STOP_WORDS = re.compile(
    r"^\s*(?:(?:ok(?:ay)?|bro|please|pls|plz|no|nahi|nhi)[\s,]+)*(?:i\s+)?"
    r"(?:stop|cancel|deny|abort|halt|ruko|ruk\s*jao|rok\s*do|roko|band\s*karo|bas\s*karo|mat\s*karo|chhodo|chodo)"
    r"(?:[\s,]+(?:it|this|that|now|niw|nw|right\s+now|the\s+task|task|this\s+task|that\s+task|pc\s+task|the\s+pc\s+task|"
    r"on\s+(?:the\s+|my\s+)?(?:pc|laptop)|please|pls|plz|bro|abhi|isko|ise|use|everything|all|it\s+all))*\s*[.!]*\s*$", re.I)


def clip(text: str, n: int) -> str:
    """At most n characters, cut at a word and marked, so a quoted task never ends mid-word."""
    text = " ".join(str(text or "").split())
    if len(text) <= n:
        return text
    cut = text[:n - 1].rsplit(" ", 1)[0].rstrip(",.;:-")
    return (cut or text[:n - 1]) + "…"


class Started(BaseModel):
    goal_id: str = Field(max_length=128)


class Ask(BaseModel):
    request_id: str = Field(min_length=1, max_length=128)
    kind: str = Field(default="approval", pattern="^(approval|otp)$")
    summary: str = Field(min_length=1, max_length=1500)


class Result(BaseModel):
    state: str = Field(pattern="^(done|failed)$")
    summary: str = Field(default="", max_length=6000)
    files: list = Field(default_factory=list, max_length=20)     # names, sizes and fingerprints only; see pc_send
    needs_owner: bool = False      # it did what it could and the rest is the owner's (approve a draft, sign in, pay)


SHOPS = re.compile(r"\b(swiggy|instamart|zepto)\b", re.I)
NOTE = "note:"            # request_id of an answer that carries a follow-up the owner gave for a task already on the PC
EARLIER_HOURS = 3         # a PC task that ended this recently travels with the next one as context
CHANNELS = {"whatsapp": "WhatsApp", "telegram": "Telegram", "app": "the Smara phone app"}


def _lines(value, limit: int, each: int) -> list[str]:
    items = value if isinstance(value, list) else [value] if value else []
    out = [clip(v, each) for v in items if str(v or "").strip()]
    return out[:limit]


def brief(task: str, args: dict, said: str = "", channel: str = "", earlier: dict | None = None) -> str:
    """What the PC is given: the task first (the chat quotes its first line), then, in plain words, what the owner wrote,
    what is already known, the files, what to send back and the PC task just before it. The PC knows nothing of this chat,
    so a bare tool line ('fix the draft') left it guessing."""
    parts = [task]
    said = " ".join(str(said or "").split())
    if said and said.lower() not in task.lower():
        parts.append(f"What the owner wrote{' on ' + CHANNELS[channel] if channel in CHANNELS else ''}: \"{clip(said, 700)}\"")
    facts = _lines(args.get("facts"), 12, 300)
    if facts:
        parts.append("What Smara already knows:\n" + "\n".join(f"- {f}" for f in facts))
    if shops := sorted({w.capitalize() for w in SHOPS.findall(task + " " + said)} if SHOPS.search(task + " " + said) else set()):
        # 20 Dec 2026: a task that said "open Swiggy in Brave" drove the site by screen for ten minutes and never filled the cart,
        # on a PC where Swiggy was connected. How to reach the shop is the PC's to choose, best way first.
        parts.append(f"How to reach {' and '.join(shops)}: if it is a connected service in Smara on this PC, use its own tools for the address, "
                     "menu and cart, not a browser. Use a browser only if it is not connected or its tools fail.")
    files = _lines(args.get("files"), 10, 200)
    if files:
        parts.append("Files: " + "; ".join(files))
    if str(args.get("send_back") or "").strip():
        parts.append("What to send back: " + clip(args["send_back"], 500))
    if earlier:
        state = {"done": "finished", "failed": "did not finish", "cancelled": "was stopped by the owner",
                 "expired": "was dropped"}.get(earlier["status"], earlier["status"])
        result = f" What it reported: {clip(earlier['result'], 900)}" if str(earlier.get("result") or "").strip() else ""
        parts.append(f"The PC task before this one (context only; do not do it again unless this task says so): "
                     f"\"{clip(earlier['task'], 300)}\", which {state}.{result}")
    return "\n\n".join(parts)


async def _earlier(pool, tenant_id: str) -> dict | None:
    async with pool.connection() as conn:
        return await (await conn.execute(
            """SELECT task, status, result, updated_at FROM pc_tasks WHERE tenant_id = %s AND status NOT IN ('queued', 'running', 'waiting')
                  AND updated_at > now() - make_interval(hours => %s) ORDER BY updated_at DESC LIMIT 1""",
            (tenant_id, EARLIER_HOURS))).fetchone()


async def add_to_open(app, tenant_id: str, change: str, ctx=None, args: dict | None = None) -> dict | None:
    """A change or addition for the task already on the PC goes into that task, so two tasks never work on the same thing at
    once (17 Dec 2026: 'also add the website links' became a second task editing the same Gmail draft, and the draft came
    back with its text twice). A task the PC has not picked up yet just gets the words added. None when nothing is open or
    the PC's Smara is too old to take a follow-up: then it goes as a new task."""
    tasks = await open_tasks(app.state.pool, tenant_id)
    if not tasks:
        return None
    target = tasks[-1]
    change = without_codes(change)
    files = await pc_files.pick(app, ctx, args, target["chat_files"]) if ctx is not None else []
    added = pc_files.named(f"Added by the owner after sending: {change}", target["chat_files"] + files)
    async with app.state.pool.connection() as conn:
        if target["status"] == "queued":
            row = await (await conn.execute(
                """UPDATE pc_tasks SET task = task || %s, updated_at = now() WHERE id = %s AND status = 'queued' RETURNING id""",
                ("\n\n" + added, target["id"]))).fetchone()
            if row is not None:
                if files:
                    await pc_files.attach(conn, target["id"], files)
                return {"task_id": str(target["id"]), "added_to": "the task waiting for the PC"}
        if not _note_takers(app).get(str(tenant_id)) or files and not pc_files.takers(app).get(str(tenant_id)):
            return None
        if files:
            await pc_files.attach(conn, target["id"], files)
        import uuid
        await conn.execute(
            """INSERT INTO pc_task_asks (tenant_id, task_id, request_id, kind, summary, answer, answered_at)
               VALUES (%s, %s, %s, 'approval', %s, %s, now())""",
            (tenant_id, target["id"], f"{NOTE}{uuid.uuid4().hex}", clip(change, 200), added[:4000]))
        # Waiting for a code: these words are the owner's answer to that question, so it is no longer open.
        await conn.execute(
            """UPDATE pc_task_asks SET answered_at = now(), delivered_at = now()
                WHERE task_id = %s AND kind = 'otp' AND answered_at IS NULL""", (target["id"],))
        stuck = await (await conn.execute(
            """SELECT id, summary FROM pc_task_asks WHERE task_id = %s AND kind = 'approval' AND answered_at IS NULL
                ORDER BY created_at DESC LIMIT 1""", (target["id"],))).fetchone()
    out = {"task_id": str(target["id"]), "added_to": "the task running on the PC"}
    if stuck:         # the PC reads nothing until that card is answered: show it again, where the owner is now
        if (t := await _owner(app, tenant_id)) is not None:
            await send_to_owner(app, t, ask_card(t, stuck), kind="owner_text")
        out["waiting_on"] = clip(stuck["summary"], 300)
    return out


def ask_card(t, row) -> dict:
    aid = str(row["id"])
    return {"messaging_product": "whatsapp", "to": t.owner_phone, "type": "interactive", "interactive": {
        "type": "button", "body": {"text": ("Your PC asks to: " + row["summary"])[:1024]},
        "action": {"buttons": [{"type": "reply", "reply": {"id": f"pc_ok:{aid}", "title": "Allow"}},
                               {"type": "reply", "reply": {"id": f"pc_no:{aid}", "title": "Deny"}}]}}}


# ------------------------------------------------------------------ the hosted agent's side

async def queue(pool, tenant_id: str, task: str, files: list | None = None) -> dict:
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "INSERT INTO pc_tasks (tenant_id, task, chat_files) VALUES (%s, %s, %s) RETURNING id",
            (tenant_id, task, json.dumps(files or [])))).fetchone()
    return {"task_id": str(row["id"])}


async def run_on_pc(app, ctx, args: dict) -> dict:
    """Agent tool: send the whole task to the owner's own PC."""
    task = str(args.get("task") or "").strip()
    if not 3 <= len(task) <= 4000:
        return {"error": "describe the task for the PC in 3-4000 characters"}
    pool = app.state.pool
    from src.config import pc_allowed
    if not pc_allowed(app.state.settings, ctx.tenant_id):
        return {"error": "this account cannot use a PC yet; do the task here with your own tools"}
    if await device.paired_device(pool, ctx.tenant_id) is None:
        return {"error": "no PC is connected to this account. Tell the owner: open the Smara app on the laptop and press "
                         "Sign in (one tap in this chat). Then ask again."}
    try:
        added = await add_to_open(app, ctx.tenant_id, task, ctx, args) if args.get("follow_up") is True else None
        files = [] if added else await pc_files.pick(app, ctx, args)
    except pc_files.CannotSend as err:
        return {"error": str(err)}
    if added and added.get("waiting_on"):
        return {**added, "note": "The PC is STOPPED at a question and does nothing, not even read this change, until the owner taps "
                                 f"Allow or Deny on it: \"{added['waiting_on']}\". The card was just shown again. Tell them in one line "
                                 "that everything waits for that tap (Deny if they did that step themselves). Do not say the PC is "
                                 "working or give a time."}
    if added:
        return {**added, "note": f"Added to {added['added_to']}; no second task was started. Tell the owner in one line that "
                                 "their PC got the change and the result will come here."}
    async with pool.connection() as conn:
        busy = (await (await conn.execute(
            "SELECT count(*) n FROM pc_tasks WHERE tenant_id = %s AND status IN ('queued', 'running', 'waiting')",
            (ctx.tenant_id,))).fetchone())["n"]
    if busy >= 3:
        return {"error": "three PC tasks are already waiting or running; tell the owner to wait for those first"}
    if files and worker_online(app, ctx.tenant_id) and not pc_files.takers(app).get(str(ctx.tenant_id)):
        return {"error": "Smara for Windows on this PC is too old to receive files from the chat, so nothing was sent. Tell the owner to "
                         "update the Smara app on the PC (open it and press Update; from the Microsoft Store it updates there), then ask again."}
    owner = await _owner(app, ctx.tenant_id)
    words = brief(task, args, getattr(ctx, "owner_last", ""), (owner.owner_last_channel or "") if owner else "",
                  await _earlier(pool, ctx.tenant_id))
    words = without_codes(words)
    out = await queue(pool, ctx.tenant_id, pc_files.named(words, files), files)
    if files:
        out["files_from_chat"] = [f["name"] for f in files]
    # Online here means the PC's task worker is asking for work, not just that the device token was used: the browser
    # helper shares the token, so it kept the PC "online" while no worker was there to start the task.
    online = worker_online(app, ctx.tenant_id)
    return {**out, "pc_online": bool(online),
            "note": (("Sent to the owner's PC; it starts within seconds. Tell the owner in one line that their laptop is on it and "
                      "that approvals and the result will come here. Do not do the task yourself as well." if online else
                      f"The PC is not online right now. The task waits up to {EXPIRE_HOURS} hours and starts when the laptop is on "
                      "with Smara for Windows running. Tell the owner that, in one line.")
                     + FILE_NOTES["unknown" if not online else "yes" if _file_senders(app).get(str(ctx.tenant_id)) else "old"])}


async def _owner(app, tenant_id: str):
    return await tenants.by_id(app.state.pool, tenant_id)


async def _say(app, tenant_id: str, text: str) -> None:
    t = await _owner(app, tenant_id)
    if t is not None:
        await send_to_owner(app, t, text_message(t.owner_phone, text), kind="owner_text")


async def answer_button(app, tenant_id: str, ask_id: str, allow: bool) -> str:
    """The owner tapped Allow or Deny on a PC approval card, or Send or Don't send on a files card."""
    async with app.state.pool.connection() as conn:
        card = await (await conn.execute(
            "SELECT kind FROM pc_task_asks WHERE id::text = %s AND tenant_id = %s", (ask_id, tenant_id))).fetchone()
    if card is not None and card["kind"] == "files":
        from src.bridge import pc_send
        return await pc_send.answer(app, tenant_id, ask_id, allow)
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            """UPDATE pc_task_asks SET answer = %s, answered_at = now()
                WHERE id::text = %s AND tenant_id = %s AND kind = 'approval' AND answered_at IS NULL RETURNING id""",
            ("allow" if allow else "deny", ask_id, tenant_id))).fetchone()
    if row is None:
        return "That was already answered."
    return "Allowed. Your PC continues." if allow else "Denied. Your PC will not do that step."


async def capture_otp(app, tenant_id: str, text: str) -> str | None:
    """The owner's next message is the one-time code the PC asked for: it goes to the PC, never to the agent or the log."""
    code = code_in(text)
    if not code:
        return None
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            """UPDATE pc_task_asks SET answer = %s, answered_at = now()
                WHERE id = (SELECT id FROM pc_task_asks WHERE tenant_id = %s AND kind = 'otp' AND answered_at IS NULL
                              AND created_at > now() - make_interval(mins => %s) ORDER BY created_at DESC LIMIT 1)
            RETURNING id""", (code, tenant_id, ASK_FRESH_MINUTES))).fetchone()
    return "Code sent to your PC." if row else None


def code_in(text: str) -> str | None:
    """The one-time code in a short message that is only about the code, or None."""
    text = str(text or "")
    if (m := OTP.match(text)):
        return m.group(1)
    if not OTP_SAID.search(text) or NOT_OTP.search(text) or len(text.split()) > 12:
        return None
    found = OTP_NUMBER.findall(text)
    return re.sub(r"\D", "", found[0]) if len(found) == 1 else None


def _held(app) -> dict:
    if not hasattr(app.state, "pc_codes_early"):
        app.state.pc_codes_early = {}
    return app.state.pc_codes_early


async def hold_code(app, tenant_id: str, text: str) -> str | None:
    """The SMS can be faster than the PC's question. A message that says it is a code, while a task is working on the PC, is
    kept for that question for a few minutes instead of being lost. Only in memory; a bare number is not taken (it could be
    anything)."""
    if not re.search(r"\b(?:otp|verification)\b", text or "", re.I) or not (code := code_in(text)):
        return None
    if not any(t["status"] in ("running", "waiting") for t in await open_tasks(app.state.pool, tenant_id)):
        return None
    _held(app)[str(tenant_id)] = (code, time.monotonic())
    return ("Got the code. Your PC has not asked for it yet: it gets it the moment it does, in the next 3 minutes. If you used it "
            "yourself already, just tell me.")


def _take_held(app, tenant_id: str) -> str | None:
    code, at = _held(app).pop(str(tenant_id), (None, 0.0))
    return code if code and time.monotonic() - at < HOLD_S else None


async def open_tasks(pool, tenant_id: str) -> list[dict]:
    """Tasks on the owner's PC that have not ended, oldest first, each with the Allow/Deny it is waiting on (if any)."""
    async with pool.connection() as conn:
        return await (await conn.execute(
            """SELECT t.id, t.task, t.status, t.created_at, t.chat_files,
                      (SELECT a.summary FROM pc_task_asks a WHERE a.task_id = t.id AND a.answered_at IS NULL
                         AND a.kind IN ('approval', 'otp') ORDER BY a.created_at DESC LIMIT 1) AS asking,
                      (SELECT a.kind FROM pc_task_asks a WHERE a.task_id = t.id AND a.answered_at IS NULL
                         AND a.kind IN ('approval', 'otp') ORDER BY a.created_at DESC LIMIT 1) AS asking_kind,
                      (SELECT min(a.created_at) FROM pc_task_asks a WHERE a.task_id = t.id AND a.answered_at IS NULL
                         AND a.kind IN ('approval', 'otp')) AS asking_since
                 FROM pc_tasks t WHERE t.tenant_id = %s AND t.status IN ('queued', 'running', 'waiting')
                ORDER BY t.created_at""", (tenant_id,))).fetchall()


async def _stop(pool, tenant_id: str, task_ids: list, status: str, why: str) -> list[dict]:
    """End these tasks here and tell their PC: every open question is answered Deny, and a cancel answer asks a PC that
    knows it to stop the whole task now. A PC that does not know it gets Deny to each further step it asks (see ask), so it
    stops at the latest when its work allowance runs out. Its late result is not sent to the owner (see result)."""
    if not task_ids:
        return []
    async with pool.connection() as conn:
        async with conn.transaction():
            rows = await (await conn.execute(
                """UPDATE pc_tasks SET status = %s, result = %s, updated_at = now()
                    WHERE tenant_id = %s AND id = ANY(%s::uuid[]) AND status IN ('queued', 'running', 'waiting')
                RETURNING id, task""", (status, why, tenant_id, [str(t) for t in task_ids]))).fetchall()
            for r in rows:
                await conn.execute(
                    """UPDATE pc_task_asks SET answer = CASE WHEN kind = 'approval' THEN 'deny' ELSE NULL END, answered_at = now()
                        WHERE task_id = %s AND answered_at IS NULL AND kind IN ('approval', 'otp')""", (r["id"],))
                await conn.execute(
                    """INSERT INTO pc_task_asks (tenant_id, task_id, request_id, kind, summary, answer, answered_at)
                       VALUES (%s, %s, %s, 'approval', %s, 'deny', now()) ON CONFLICT (task_id, request_id) DO NOTHING""",
                    (tenant_id, r["id"], f"{CANCEL}{r['id']}", why[:200]))
    return rows


async def stop_open(app, tenant_id: str, why: str = "stopped from the chat") -> list[str]:
    """The owner asked to stop: every task on their PC that has not ended. Returns the tasks stopped."""
    tasks = await open_tasks(app.state.pool, tenant_id)
    stopped = await _stop(app.state.pool, tenant_id, [t["id"] for t in tasks], "cancelled", why)
    return [r["task"] for r in stopped]


def stop_reply(stopped: list[str]) -> str:
    if len(stopped) == 1:
        return f"Stopped on your PC: \"{clip(stopped[0], 120)}\". Nothing more will be done or asked for it."
    return (f"Stopped {len(stopped)} tasks on your PC:\n" + "\n".join(f"• {clip(t, 100)}" for t in stopped)
            + "\nNothing more will be done or asked for them.")


async def hosted_run_active(pool, tenant_id: str) -> bool:
    """Whether Smara is working on a reply in this chat right now (so a 'stop' is for that run too)."""
    async with pool.connection() as conn:
        return await (await conn.execute(
            """SELECT 1 FROM agent_sessions WHERE tenant_id = %s AND status = 'RUNNING'
                  AND updated_at > now() - interval '30 minutes' LIMIT 1""", (tenant_id,))).fetchone() is not None


async def typed_stop(app, tenant_id: str, text: str) -> tuple[str | None, bool]:
    """A typed 'stop' / 'deny' / 'cancel' while a task is on the owner's PC: that task stops at once. Returns the reply and
    whether the message must still go on to the agent (Smara is also working on a reply here, and the 'stop' is for that too).
    (None, True) when it is not such a message or nothing is on the PC."""
    if not STOP_WORDS.match(text or ""):
        return None, True
    stopped = await stop_open(app, tenant_id)
    if not stopped:
        return None, True
    reply = stop_reply(stopped)
    if await hosted_run_active(app.state.pool, tenant_id):
        await _say(app, tenant_id, reply)
        return None, True
    return reply, False


async def stop_pc_task(app, ctx, args: dict) -> dict:
    """Agent tool: stop the task(s) running on the owner's PC."""
    stopped = await stop_open(app, ctx.tenant_id)
    if not stopped:
        return {"stopped": [], "note": "Nothing is running on the owner's PC."}
    return {"stopped": [clip(t, 160) for t in stopped],
            "note": "Stopped. Their PC will do nothing more for it and asks nothing more. Say so in one line."}


async def open_tasks_note(pool, tenant_id: str) -> str:
    """For the agent's instructions: what is on the owner's PC right now, so it neither does the same work a second time
    nor loses track of a task the owner has to answer."""
    tasks = await open_tasks(pool, tenant_id)
    if not tasks:
        return await _ended_note(pool, tenant_id)
    lines = []
    for t in tasks:
        state = {"queued": "waiting for the PC to pick it up", "running": "running on the PC"}.get(t["status"], "running")
        if t["asking"]:
            state = (f"STOPPED since {clock_ago(t['asking_since'])}, waiting for the one-time code for: \"{clip(t['asking'], 160)}\"; they "
                     "reply here with the code" if t["asking_kind"] == "otp" else
                     f"STOPPED since {clock_ago(t['asking_since'])} until the owner taps Allow or Deny on: \"{clip(t['asking'], 160)}\"")
        lines.append(f"- \"{clip(t['task'], 200)}\" (sent {clock_ago(t['created_at'])}; {state})")
    return ("\nTasks on the owner's PC right now (Smara for Windows is doing them; approvals and the result come to this chat):\n"
            + "\n".join(lines) +
            "\nDo not do the same job here as well: the owner would get two results. If they ask about it, say it is on their PC. "
            "To change or add to a task that is on the PC, call run_on_pc with follow_up=true and only the change: it goes into "
            "that task instead of starting a second one on the same thing. "
            "If they want it stopped, or want you to do it here instead, call stop_pc_task first. A typed Allow is not an "
            "answer to the PC: tell them to tap Allow or Deny on the card. A STOPPED task does nothing until it is answered: when they "
            "ask about it or say 'done', say what it waits for, never that it is working or when it will finish. A one-time code "
            "for the PC is typed in THIS chat, never on the laptop; never write a code into a task.\n")


async def _ended_note(pool, tenant_id: str) -> str:
    """The PC task that ended last, when nothing runs now. Its result went to the chat by itself, so the running conversation does
    not hold it: 20 Dec 2026 the owner answered a finished job with "Okay so do it" and was told, twice, that it was still running."""
    last = await _earlier(pool, tenant_id)
    if last is None:
        return ""
    ended = {"done": "ended and reported back", "failed": "did not finish", "cancelled": "was stopped by the owner"}.get(last["status"], "was dropped")
    said = f" It reported: {clip(last['result'], 900)}" if str(last.get("result") or "").strip() else ""
    return (f"\nThe owner's PC: NOTHING is running there now. The last task, \"{clip(last['task'], 200)}\", {ended} "
            f"{clock_ago(last['updated_at'])}.{said}\nThis is newer than anything earlier in this conversation about it. Never say it is still "
            "running or on its way. If the owner now says to go on ('do it', 'yes', 'try again') and it was left unfinished, "
            "send it again with run_on_pc, with what it found and what is left; add what the owner decided.\n")


async def waiting_for(pool, tenant_id: str) -> dict | None:
    """The question the owner's PC is stopped at right now, for the phone app to keep in view: the chat line its buttons are
    under (None for a code, which is typed), and its words. 19 Dec 2026: one card scrolled away and the whole task stood still."""
    async with pool.connection() as conn:
        row = await (await conn.execute(
            """SELECT a.id, a.kind, a.summary FROM pc_task_asks a JOIN pc_tasks t ON t.id = a.task_id
                WHERE a.tenant_id = %s AND a.answered_at IS NULL AND a.kind IN ('approval', 'otp')
                  AND t.status IN ('queued', 'running', 'waiting') ORDER BY a.created_at LIMIT 1""", (tenant_id,))).fetchone()
        if row is None:
            return None
        line = None if row["kind"] == "otp" else await (await conn.execute(
            """SELECT id, buttons FROM chat_messages WHERE tenant_id = %s AND tapped IS NULL
                  AND buttons @> jsonb_build_array(jsonb_build_object('id', %s::text)) ORDER BY id DESC LIMIT 1""",
            (tenant_id, f"pc_ok:{row['id']}"))).fetchone()
    if row["kind"] != "otp" and line is None:
        return None
    return {"message": line["id"] if line else None, "buttons": line["buttons"] if line else [], "code": row["kind"] == "otp",
            "text": clip(row["summary"].removeprefix("do this on your PC:"), 300)}


def clock_ago(when) -> str:
    from datetime import datetime, timezone
    minutes = int((datetime.now(timezone.utc) - when).total_seconds() // 60)
    if minutes < 2:
        return "just now"
    if minutes < 120:
        return f"{minutes} minutes ago"
    return f"{minutes // 60} hours ago"


async def expire_unanswered(app, tenant_id: str) -> None:
    """A task waiting more than ASK_EXPIRE_HOURS on an Allow/Deny or a code the owner never gave stops, and the owner is told
    once, instead of it hanging (and holding its programs on the PC) for ever."""
    async with app.state.pool.connection() as conn:
        late = await (await conn.execute(
            """SELECT DISTINCT t.id FROM pc_tasks t JOIN pc_task_asks a ON a.task_id = t.id
                WHERE t.tenant_id = %s AND t.status = 'waiting' AND a.answered_at IS NULL AND a.kind IN ('approval', 'otp')
                  AND a.created_at < now() - make_interval(hours => %s)""", (tenant_id, ASK_EXPIRE_HOURS))).fetchall()
    stopped = await _stop(app.state.pool, tenant_id, [r["id"] for r in late], "expired",
                          f"no answer for {ASK_EXPIRE_HOURS} hours")
    for r in stopped:
        await _say(app, tenant_id, f"Your PC stopped \"{clip(r['task'], 120)}\": it waited {ASK_EXPIRE_HOURS} hours for your "
                                   "answer. Ask again when you can answer its questions.")


# ------------------------------------------------------------------ the PC's side (device token)

async def _device(request: Request, authorization: str | None) -> dict:
    token = (authorization or "").removeprefix("Bearer ").strip()
    dev = await device.device_for_token(request.app.state.pool, token) if token else None
    if dev is None:
        raise HTTPException(status_code=401, detail="unknown or revoked device")
    return dev


async def _claim(pool, tenant_id) -> dict | None:
    async with pool.connection() as conn:
        async with conn.transaction():
            gone = await (await conn.execute(
                """UPDATE pc_tasks SET status = 'expired', updated_at = now() WHERE tenant_id = %s AND status = 'queued'
                      AND created_at < now() - make_interval(hours => %s) RETURNING task""", (tenant_id, EXPIRE_HOURS))).fetchall()
            row = await (await conn.execute(
                """UPDATE pc_tasks SET status = 'running', started_at = now(), updated_at = now()
                    WHERE id = (SELECT id FROM pc_tasks WHERE tenant_id = %s AND status = 'queued' ORDER BY created_at
                                 LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id, task, created_at, chat_files""", (tenant_id,))).fetchone()
    return {"expired": [r["task"] for r in gone], "task": row}


WORKER_SEEN_S = 120      # a task worker asks every POLL_S seconds (long poll); after this long without a call it is gone


def _worker_polls(app) -> dict:
    if not hasattr(app.state, "pc_worker_polls"):
        app.state.pc_worker_polls = {}
    return app.state.pc_worker_polls


def worker_online(app, tenant_id: str) -> bool:
    """True when this shop's PC task worker asked for work recently (this server process; after a restart it is known
    again within one poll)."""
    seen = _worker_polls(app).get(str(tenant_id))
    return seen is not None and time.monotonic() - seen < WORKER_SEEN_S


def _note_takers(app) -> dict:
    """Which shops' PCs take a follow-up into a running task (they ask with notes=1)."""
    if not hasattr(app.state, "pc_note_takers"):
        app.state.pc_note_takers = {}
    return app.state.pc_note_takers


def _file_senders(app) -> dict:
    if not hasattr(app.state, "pc_file_senders"):
        app.state.pc_file_senders = {}
    return app.state.pc_file_senders


FILE_NOTES = {
    "yes": " If they asked to get a file, say that after the PC finds it a Send button will come here; never say you will send "
           "it yourself or that it is on its way.",
    "old": " This PC's Smara for Windows is too old to send a file to the chat. If they asked to get one, say the PC can find it "
           "but they need to update the Smara app to receive it here; never say it will be sent.",
    "unknown": " If they asked to get a file, say a Send button should come after the PC finds it, if Smara for Windows there is "
               "up to date; never say you will send it yourself or that it is on its way."}


@router.post("/next")
async def next_task(request: Request, authorization: str | None = Header(default=None), wait: int = POLL_S, files: int = 0,
                    notes: int = 0, inbox: int = 0):
    dev = await _device(request, authorization)
    app, tid = request.app, str(dev["tenant_id"])
    _worker_polls(app)[tid] = time.monotonic()
    _file_senders(app)[tid] = files == 1
    _note_takers(app)[tid] = notes == 1
    pc_files.takers(app)[tid] = inbox == 1
    try:
        await expire_unanswered(app, tid)
    except Exception:
        log.warning("could not end the unanswered PC tasks of %s", tid[:8])
    deadline = asyncio.get_running_loop().time() + max(0, min(wait, POLL_S))
    while True:
        got = await _claim(app.state.pool, tid)
        for task in got["expired"]:
            await _say(app, tid, f"Your PC was not on for {EXPIRE_HOURS} hours, so this task was dropped: \"{task[:200]}\". "
                                 "Ask again when the laptop is on.")
        if got["task"]:
            t = got["task"]
            words = t["task"] if inbox == 1 or not t["chat_files"] else f"{t['task']}\n\n{pc_files.TOO_OLD}"
            return {"task_id": str(t["id"]), "task": words, "created_at": t["created_at"].isoformat(),
                    **({"chat_files": pc_files.listed(t["chat_files"])} if inbox == 1 and t["chat_files"] else {})}
        if asyncio.get_running_loop().time() >= deadline:
            return {}
        await asyncio.sleep(1)


async def _task(pool, tid: str, task_id: str) -> dict:
    async with pool.connection() as conn:
        row = await (await conn.execute("SELECT * FROM pc_tasks WHERE id::text = %s AND tenant_id = %s", (task_id, tid))).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such task")
    return row


@router.post("/{task_id}/started")
async def started(task_id: str, body: Started, request: Request, authorization: str | None = Header(default=None)):
    dev = await _device(request, authorization)
    await _task(request.app.state.pool, str(dev["tenant_id"]), task_id)
    async with request.app.state.pool.connection() as conn:
        await conn.execute("UPDATE pc_tasks SET goal_id = %s, updated_at = now() WHERE id::text = %s", (body.goal_id, task_id))
    return {"ok": True}


@router.post("/{task_id}/ask")
async def ask(task_id: str, body: Ask, request: Request, authorization: str | None = Header(default=None)):
    dev = await _device(request, authorization)
    app, tid = request.app, str(dev["tenant_id"])
    task = await _task(app.state.pool, tid, task_id)
    if task["status"] not in OPEN:
        # The owner stopped it (or it ended): every further step is denied here, and nobody is asked in the chat.
        async with app.state.pool.connection() as conn:
            await conn.execute(
                """INSERT INTO pc_task_asks (tenant_id, task_id, request_id, kind, summary, answer, answered_at)
                   VALUES (%s, %s, %s, %s, %s, %s, now()) ON CONFLICT (task_id, request_id) DO NOTHING""",
                (tid, task_id, body.request_id, body.kind, body.summary, "deny" if body.kind == "approval" else None))
        return {"ok": True, "stopped": True}
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            """INSERT INTO pc_task_asks (tenant_id, task_id, request_id, kind, summary) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (task_id, request_id) DO NOTHING RETURNING id""",
            (tid, task_id, body.request_id, body.kind, body.summary))).fetchone()
        await conn.execute("UPDATE pc_tasks SET status = 'waiting', updated_at = now() WHERE id::text = %s", (task_id,))
    if row is None:
        return {"ok": True, "repeat": True}           # asked before: the owner already has the card
    t = await _owner(app, tid)
    if t is None:
        return {"ok": False}
    if body.kind == "otp" and (early := _take_held(app, tid)):
        async with app.state.pool.connection() as conn:
            await conn.execute("UPDATE pc_task_asks SET answer = %s, answered_at = now() WHERE id = %s AND answered_at IS NULL", (early, row["id"]))
        await _say(app, tid, "Your PC asked for the code and got the one you sent.")
    elif body.kind == "otp":
        await send_to_owner(app, t, text_message(t.owner_phone, f"Your PC needs a one-time code: {body.summary[:400]}\n"
                                                                "Reply here with just the code (it goes straight to your PC)."),
                            kind="owner_text")
    else:
        await send_to_owner(app, t, ask_card(t, {"id": row["id"], "summary": body.summary}), kind="owner_text")
    return {"ok": True}


@router.post("/answers")
async def answers(request: Request, authorization: str | None = Header(default=None)):
    """Answers the owner gave that this PC has not collected yet. A code is handed over once and then deleted."""
    dev = await _device(request, authorization)
    async with request.app.state.pool.connection() as conn:
        async with conn.transaction():
            rows = await (await conn.execute(
                """UPDATE pc_task_asks SET delivered_at = now(), answer = CASE WHEN kind = 'otp' THEN NULL ELSE answer END
                    WHERE tenant_id = %s AND answered_at IS NOT NULL AND delivered_at IS NULL
                RETURNING task_id, request_id, kind,
                          (SELECT a.answer FROM pc_task_asks a WHERE a.id = pc_task_asks.id) AS answer""",
                (dev["tenant_id"],))).fetchall()
            await conn.execute(
                """UPDATE pc_tasks SET status = 'running', updated_at = now() WHERE tenant_id = %s AND status = 'waiting'
                      AND NOT EXISTS (SELECT 1 FROM pc_task_asks a WHERE a.task_id = pc_tasks.id AND a.answered_at IS NULL)""",
                (dev["tenant_id"],))
    return {"answers": [{"task_id": str(r["task_id"]), "request_id": r["request_id"], "kind": r["kind"], "answer": r["answer"]}
                        for r in rows]}


@router.post("/{task_id}/result")
async def result(task_id: str, body: Result, request: Request, authorization: str | None = Header(default=None)):
    dev = await _device(request, authorization)
    app, tid = request.app, str(dev["tenant_id"])
    row = await _task(app.state.pool, tid, task_id)
    from src.bridge import pc_send
    if row["status"] in ("done", "failed", "expired", "cancelled"):
        return {"ok": True, "repeat": True, "files_offered": await pc_send.offered(app.state.pool, task_id)}
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE pc_tasks SET status = %s, result = %s, updated_at = now() WHERE id::text = %s",
                           (body.state, body.summary[:6000], task_id))
        await conn.execute("UPDATE pc_task_asks SET answered_at = now() WHERE task_id::text = %s AND answered_at IS NULL", (task_id,))
    head = ("Your PC did its part and needs you for the rest" if body.state == "done" and body.needs_owner
            else "Done on your PC" if body.state == "done" else "Your PC could not finish this")
    await _say(app, tid, f"{head}: \"{clip(row['task'], 120)}\"\n\n{body.summary[:3500] or '(no details)'}")
    asked = bool(body.files) and body.state == "done" and await pc_send.offer(app, tid, task_id, body.files)
    return {"ok": True, "files_offered": asked}
