"""A restart (a new version, a crash) must not leave anyone without an answer. Two things can be cut off: a message that was taken in
but not yet handed to a run, and a run that was in the middle of its work. Both are taken up once at the next start."""
import asyncio
import dataclasses
import json
import logging
from contextlib import asynccontextmanager

from src import tenants
from src.ingest.payload import InboundMessage

log = logging.getLogger(__name__)
MESSAGE_FRESH, RUN_FRESH = "6 hours", "2 hours"       # older than this, a late answer would only confuse
NOTE = ("[system note] Smara restarted while you were working on this. The step you were on may already have happened, so before you set a "
        "reminder, send a file or message, or start something on the PC again, check that it is not already done. Then finish and answer. "
        "Do not mention this note.")
SORRY = ("Sorry, main isi beech restart ho gayi aur yeh poora nahi ho paya 😕 Please ek baar phir bhejiye.\n"
         "(I restarted in the middle of this and could not finish it. Please send it once more.)")
SORRY_APPROVED = ("Sorry, jo aapne abhi approve kiya tha, uske beech main restart ho gayi. Woh ho gaya ya nahi, mujhe pakka nahi pata, "
                  "isliye dobara nahi kiya. Please ek baar check kar lijiye.\n(I restarted while doing what you just approved. I can't tell "
                  "whether it went through, so I have not repeated it. Please check before asking again.)")


def pack(msg: InboundMessage) -> str:
    # Half an emoji or a zero byte in the text is something the database refuses, and the message must not be lost for it.
    return json.dumps(dataclasses.asdict(msg), ensure_ascii=False).encode("utf-8", "replace").decode("utf-8").replace("\\u0000", "")


def unpack(value: dict) -> InboundMessage:
    known = {f.name for f in dataclasses.fields(InboundMessage)}
    value = {k: tuple(v) if isinstance(v, list) else v for k, v in value.items() if k in known}
    return InboundMessage(**value)


@asynccontextmanager
async def until_handled(pool, wamid: str):
    """Around the handling of one message: forgotten when it is done or failed with an error of its own. A server that is being stopped
    cancels it instead, and then it stays for the next start."""
    try:
        yield
    except asyncio.CancelledError:
        raise
    except BaseException:
        await finished(pool, wamid)
        raise
    await finished(pool, wamid)


async def finished(pool, wamid: str) -> None:
    """The message has been handled (or its run holds it now): keep nothing of it here."""
    async with pool.connection() as conn:
        await conn.execute("UPDATE processed_messages SET payload = NULL WHERE wamid = %s AND payload IS NOT NULL", (wamid,))


async def stop_work(app) -> None:
    """The server is being stopped: runs under way stop where they are and stay marked as running, for `recover` to take up."""
    work = [task for task in getattr(app.state, "bg", ()) if not task.done()]
    for task in work:
        task.cancel()
    await asyncio.wait(work, timeout=5) if work else None


async def recover(app) -> dict:
    """Run once at start, before anything new is taken in."""
    from src import agent_loop
    async with app.state.pool.connection() as conn:
        # Taken and cleared in one step: a message that itself brings the server down is tried once more, not for ever.
        left = await (await conn.execute(
            f"""WITH old AS (SELECT wamid, payload, received_at FROM processed_messages WHERE payload IS NOT NULL FOR UPDATE)
                UPDATE processed_messages p SET payload = NULL FROM old WHERE p.wamid = old.wamid
                RETURNING p.wamid, old.payload, old.received_at, old.received_at > now() - interval '{MESSAGE_FRESH}' AS fresh""")).fetchall()
        runs = await (await conn.execute(
            f"""SELECT id, tenant_id, trust, channel, messages, pending, created_at, updated_at,
                       updated_at > now() - interval '{RUN_FRESH}' AS fresh
                  FROM agent_sessions WHERE status = 'RUNNING' AND trigger = 'owner_message' AND trust = 'TRUSTED'""")).fetchall()
    counts = {"messages": 0, "runs": 0, "told": 0, "old": 0}
    for row in runs:
        try:
            counts[await _take_up_run(app, agent_loop, row)] += 1
        except Exception:
            log.exception("could not take up run %s after the restart", row["id"])
    held = [(r["tenant_id"], r["updated_at"]) for r in runs]
    for row in sorted(left, key=lambda r: r["received_at"]):
        if not row["fresh"]:
            continue
        try:
            msg = unpack(row["payload"])
            owner = await tenants.by_owner_phone(app.state.pool, msg.sender)
            if owner and any(str(t) == str(owner.id) and at >= row["received_at"] for t, at in held):
                continue                      # its run had already started and has just been taken up above
            agent_loop._spawn(app, _again(app, owner, msg))
            counts["messages"] += 1
        except Exception:
            log.exception("could not take up a message after the restart")
    if any(counts.values()):
        log.warning("after the restart: %(messages)d messages and %(runs)d runs taken up again, %(told)d people told", counts)
    return counts


async def _again(app, owner, msg: InboundMessage) -> None:
    from src.ingest import dispatch
    dispatch.replaying(app).add(msg.wamid)            # it is already marked as seen: let it through this once
    try:
        if msg.channel == "telegram" and owner:
            from src.ingest.telegram import _owner
            await _owner(app, owner, msg)
        elif msg.channel == "app" and owner:
            from src.phone.api import _accept
            await _accept(app, str(owner.id), msg)
        elif msg.channel == "whatsapp":
            await dispatch.dispatch(app, msg)
    except Exception:
        log.exception("a message taken up after the restart failed")
    finally:
        dispatch.replaying(app).discard(msg.wamid)


def _already_taken_up(messages: list) -> bool:
    """True when this very request was cut off before. A restart earlier in the same chat, before the person's last message, is not that."""
    for m in reversed(messages):
        text = m.get("content")
        if m.get("role") != "user" or not isinstance(text, str):
            continue
        if text == NOTE:
            return True
        if not text.startswith(("[system note]", "[Earlier conversation omitted")):
            return False
    return False


async def _take_up_run(app, agent_loop, row) -> str:
    sid, messages = str(row["id"]), row["messages"] or []
    if not row["fresh"]:
        await agent_loop._save(app.state.pool, sid, messages, status="FAILED", pending=None)
        return "old"
    tried = _already_taken_up(messages)
    if row["pending"] or tried:                  # an approved step was under way, or this run was cut off twice: say so, never repeat it
        await agent_loop._save(app.state.pool, sid, messages, status="FAILED", pending=None)
        await agent_loop._finish(app, row, SORRY_APPROVED if row["pending"] else SORRY)
        return "told"
    await agent_loop._save(app.state.pool, sid, [*messages, {"role": "user", "content": NOTE}])
    agent_loop._spawn(app, agent_loop._run(app, sid))
    return "runs"
