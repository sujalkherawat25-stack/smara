"""Runs the agent's scheduled work: reminders the owner asked for, follow-ups Smara planned for itself, and approved sends
to customers that were deferred out of quiet hours. In quiet hours only the owner's own reminders run (run_due)."""
import logging
from datetime import datetime, timedelta

from src import clock, limits, tenants
from src.agent import due_run, reminder_text
from src.agent.policy import SessionCtx
from src.loop.owner_channel import send_to_owner
from src.loop.whatsapp import text_message

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
STALE_RUNNING = timedelta(minutes=15)
RETRY_AFTER = timedelta(minutes=10)


async def run_due(app, now: datetime) -> int:
    """Claim and run due tasks (overlap-safe); returns how many finished. In quiet hours the only tasks that run are the
    owner's own reminders (payload owner_asked): they keep the time they were given. Everything else waits for the morning."""
    quiet = clock.is_quiet(app.state.settings, now)
    async with app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            """UPDATE agent_tasks SET status = 'RUNNING', started_at = %(now)s, attempts = attempts + 1
                WHERE id IN (SELECT id FROM agent_tasks
                              WHERE run_at <= %(now)s AND (status = 'PENDING' OR (status = 'RUNNING' AND started_at < %(stale)s))
                                AND (NOT %(quiet)s OR (kind = 'followup' AND payload->>'owner_asked' = 'true'))
                              ORDER BY run_at LIMIT 5 FOR UPDATE SKIP LOCKED)
            RETURNING *""", {"now": now, "stale": now - STALE_RUNNING, "quiet": quiet})).fetchall()
    done = 0
    for t in rows:
        try:
            await _run_one(app, t)
        except Exception as e:
            log.exception("agent task %s failed", t["id"])
            final = t["attempts"] >= MAX_ATTEMPTS
            async with app.state.pool.connection() as conn:
                # A retry moves run_at; the time it was due is kept (due_at), so a daily reminder does not creep later each
                # day it fails (8:30 became 8:51 on 25 Dec 2026), and a same-time copy is still recognised as one.
                await conn.execute(
                    """UPDATE agent_tasks SET status = %s, last_error = %s, run_at = %s,
                              payload = CASE WHEN payload ? 'due_at' THEN payload
                                             ELSE payload || jsonb_build_object('due_at', run_at) END
                        WHERE id = %s""",
                    ("FAILED" if final else "PENDING", f"{type(e).__name__}: {e}"[:300], now + RETRY_AFTER, t["id"]))
            if final:
                await _chain(app, t, now)       # a failed run must not end a monthly reminder
                try:
                    await _say_it_failed(app, t)
                except Exception:
                    log.exception("could not tell the owner that task %s failed", t["id"])
            continue
        async with app.state.pool.connection() as conn:
            await conn.execute("UPDATE agent_tasks SET status = 'DONE' WHERE id = %s", (t["id"],))
        await _chain(app, t, now)
        done += 1
    return done


async def _chain(app, t: dict, now: datetime) -> None:
    """A repeating reminder (daily, weekly, monthly, yearly) schedules its own next time once it has run. Cancelling the pending
    one therefore ends the series."""
    import json
    from src.agent import extras
    rec = (t["payload"] or {}).get("recur")
    if not rec:
        return
    nxt = extras.next_run(due_time(t), rec, now)
    if nxt is None:
        return
    payload = {k: v for k, v in reminder_text.clean_payload(t["payload"]).items() if k != "due_at"}
    async with app.state.pool.connection() as conn:
        await conn.execute("INSERT INTO agent_tasks (tenant_id, run_at, kind, payload, created_by_session) VALUES (%s, %s, 'followup', %s, %s)",
                           (t["tenant_id"], nxt, json.dumps(payload), t["created_by_session"]))


def due_time(t: dict) -> datetime:
    """When a task was due: its run_at, or the time kept before retries moved run_at."""
    kept = (t["payload"] or {}).get("due_at")
    if kept:
        try:
            return datetime.fromisoformat(str(kept))
        except ValueError:
            pass
    return t["run_at"]


def _asked_for(payload: dict) -> str:
    """What the owner asked for, in their own words where they were kept (a retry set by an earlier run kept ours instead)."""
    said = due_run.saved_words(payload.get("owner_said"))
    if said:
        return said[:500]
    return reminder_text.for_reader(payload.get("instruction"))[:500]


async def _tell(app, tenant, text: str, *, requested: bool = False) -> None:
    await send_to_owner(app, tenant, text_message(tenant.owner_phone, text), kind="owner_note", requested=requested)


async def _say_it_failed(app, t: dict) -> None:
    """The last try failed too. Something the owner asked for is never just dropped: they get it in plain words (no model)."""
    tenant = await tenants.by_id(app.state.pool, str(t["tenant_id"]))
    if tenant is None:
        return
    if t["kind"] == "followup":
        await _tell(app, tenant, "I couldn't run something you scheduled. So that it isn't missed, this is what you asked for:\n"
                                 f"“{_asked_for(t['payload'])}”", requested=bool((t["payload"] or {}).get("owner_asked")))
    else:
        who = t["payload"].get("label") or "your customer"
        await _tell(app, tenant, f"I couldn't send the reminder you approved for {who}. Please send it yourself, or ask me again.")


async def _out_of_allowance(app, tenant) -> bool:
    if tenant.limits_exempt:
        return False
    used = (await limits.usage(app.state.pool, tenant.id))["tokens"]
    return used >= limits.allowance(app.state.settings, tenant)["tokens"]


async def _run_one(app, t: dict) -> None:
    from src.agent import actions
    from src.agent_loop import start_session
    tenant = await tenants.by_id(app.state.pool, str(t["tenant_id"]))
    if tenant is None:
        return
    payload = reminder_text.clean_payload(t["payload"])
    asked = bool(payload.get("owner_asked"))             # the owner asked for this reminder: it is not held at night
    if t["kind"] == "followup" and await _out_of_allowance(app, tenant):      # the reminder still arrives, without the model
        await _tell(app, tenant, f"Your reminder:\n“{_asked_for(payload)}”\n\n(Today's AI allowance is used up, so this is "
                                 "only what you asked for; I haven't checked or done anything else.)", requested=asked)
        return
    if t["kind"] == "followup":
        content = due_run.build(payload["instruction"], due_run.saved_words(payload.get("owner_said")), clock.describe())
        sid = await start_session(app, tenant=tenant, trust="SYSTEM", trigger="owner_reminder" if asked else "scheduled_followup",
                                  content=content, background=False)
        async with app.state.pool.connection() as conn:
            run = await (await conn.execute("SELECT status, messages FROM agent_sessions WHERE id = %s", (sid,))).fetchone()
        status, messages = run["status"], run["messages"] or []
        if status == "FAILED":                       # the model or a tool crashed: let the task retry
            raise RuntimeError("follow-up session failed")
        if asked and status == "DONE" and not due_run.reached(messages) and not due_run.rightly_quiet(messages):
            log.warning("reminder %s ended without a message; sending the saved words", t["id"])
            await _tell(app, tenant, f"⏰ Your reminder:\n“{reminder_text.for_reader(payload['instruction'])[:500]}”", requested=True)
        return
    who = payload.get("label") or "the customer"
    if not await claim_send(app.state.pool, t["id"]):
        # An earlier try of this task got as far as sending and then failed or was cut off. WhatsApp cannot tell a repeat from a
        # new message, so a customer message is never sent twice: the owner hears what is known instead.
        sent = await sent_since(app.state.pool, t)
        await _tell(app, tenant, f"The approved message to {who} was already sent." if sent else
                    f"The approved message to {who} may not have gone out (the first try was cut off), and I will not send it "
                    f"again in case it did. If they did not get it, send it from your own WhatsApp:\n\n{payload.get('text', '')}")
        return
    ctx = SessionCtx(id=str(t["created_by_session"] or t["id"]), tenant_id=str(t["tenant_id"]), trust="TRUSTED")
    result = await actions.deliver_message(app, ctx, tenant, payload)
    if result.get("own_link"):      # own-WhatsApp mode: deliver_message already sent the owner the link to tap
        return
    note = (f"Sent the reminder to {who} (approved earlier, delivered now that the shop is open)." if result.get("sent")
            else f"I could not send the approved reminder to {who}: {result.get('error', 'unknown reason')}.")
    try:                            # the customer has it now: a failed note to the owner must not send it again
        await send_to_owner(app, tenant, text_message(tenant.owner_phone, note), kind="owner_note")
    except Exception:
        log.exception("could not tell the owner that task %s was sent", t["id"])


async def claim_send(pool, task_id) -> bool:
    """Mark a deferred customer message as being sent, before it is sent. False when an earlier try already got that far."""
    async with pool.connection() as conn:
        row = await (await conn.execute(
            """UPDATE agent_tasks SET payload = payload || jsonb_build_object('send_started_at', now())
                WHERE id = %s AND NOT (payload ? 'send_started_at') RETURNING id""", (task_id,))).fetchone()
    return row is not None


async def sent_since(pool, t: dict) -> bool:
    """Whether WhatsApp accepted a message for this task's customer since its first try began."""
    async with pool.connection() as conn:
        row = await (await conn.execute(
            """SELECT 1 FROM agent_tasks a JOIN parties p ON p.id::text = a.payload->>'to' AND p.tenant_id = a.tenant_id
                 JOIN outbound_messages o ON o.tenant_id = a.tenant_id AND o.to_phone = p.whatsapp_phone
                WHERE a.id = %s AND o.created_at >= (a.payload->>'send_started_at')::timestamptz
                  AND o.status <> 'failed' LIMIT 1""", (t["id"],))).fetchone()
    return row is not None
