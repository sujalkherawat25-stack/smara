"""Executors for time, scheduling, GSTIN, payment requests and files to the owner."""
import json
import mimetypes
import re
from datetime import datetime, timedelta

from src import clock
from src.agent import actions, due_run, reminder_text
from src.agent.policy import REACTIONS, SessionCtx
from src.box.gstin import check_gstin_status
from src.loop.owner_channel import pick_channel, send_document_to_owner, window_open
from src.loop.upi import pay_url, rupees, upi_text

MAX_PENDING = 25
MAX_PER_DAY = 50
MAX_AHEAD = timedelta(days=400)     # a GST or advance-tax date next March is a normal thing to ask for
REPEATS = ("daily", "weekly", "monthly", "yearly")
MAX_SERIES = 12                    # reminders that come back by themselves, per shop
MIN_AHEAD = timedelta(minutes=1)
MAX_FILE_BYTES = 45_000_000      # Telegram bots send up to 50 MB (they only DOWNLOAD 20 MB)
MAX_RETRIES, RETRY_WINDOW = 2, timedelta(hours=6)     # quick re-schedules from a follow-up run, per 12 hours


async def _retries_used(conn, ctx: SessionCtx) -> int:
    """How many soon-running follow-ups were scheduled by follow-up runs (i.e. retries) in the last 12 hours. 0 if this
    session is not itself a follow-up run (the owner asking for reminders in chat is never limited by this)."""
    me = await (await conn.execute("SELECT trigger FROM agent_sessions WHERE id::text = %s", (ctx.id,))).fetchone()
    if not me or me["trigger"] not in ("scheduled_followup", "owner_reminder"):
        return 0
    row = await (await conn.execute(
        """SELECT count(*) n FROM agent_tasks t JOIN agent_sessions s ON s.id = t.created_by_session
            WHERE t.tenant_id = %s AND t.kind = 'followup' AND s.trigger IN ('scheduled_followup', 'owner_reminder')
              AND t.created_at > now() - interval '12 hours' AND t.run_at < t.created_at + interval '6 hours'""",
        (ctx.tenant_id,))).fetchone()
    return row["n"]
SENDABLE = {".pdf": "application/pdf", ".csv": "text/csv", ".txt": "text/plain", ".json": "text/plain",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


async def get_current_time(app, ctx: SessionCtx, args: dict) -> dict:
    s, now = app.state.settings, clock.now()
    return {"now_ist": now.strftime("%Y-%m-%d %H:%M"), "weekday": now.strftime("%A"), "date": now.date().isoformat(),
            "readable": clock.describe(now), "business_hours_open": not clock.is_quiet(s, now),
            "quiet_hours_ist": f"{s.quiet_start_hour}:00-{s.quiet_end_hour}:00",
            "quiet_hours_apply_to": "Smara's own check-ins and digests, and messages to customers. A reminder the owner asks for is "
                                    "sent at the time they gave, day or night.",
            "next_open_ist": clock.next_open(s, now).strftime("%Y-%m-%d %H:%M")}


def _when(args: dict, now: datetime) -> datetime | str:
    """Parse at_ist ('YYYY-MM-DD HH:MM' or ISO) / in_minutes into an aware IST datetime, or an error string."""
    if args.get("in_minutes") is not None:
        try:
            return now + timedelta(minutes=int(args["in_minutes"]))
        except (TypeError, ValueError):
            return "in_minutes must be a whole number"
    raw = str(args.get("at_ist") or "").strip()
    if not raw:
        return "give at_ist ('YYYY-MM-DD HH:MM', Indian time) or in_minutes"
    try:
        at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return "at_ist must look like 2026-11-05 10:00"
    return at.replace(tzinfo=clock.IST) if at.tzinfo is None else at.astimezone(clock.IST)


def next_run(after: datetime, recur: dict, now: datetime | None = None) -> datetime | None:
    """The next time a repeating reminder is due, after `after` and after `now`; None once its last date has passed.
    Monthly keeps its day of the month (the 31st becomes the last day of a shorter month); yearly keeps month and day."""
    import calendar
    base = after.astimezone(clock.IST)
    now = (now or clock.now()).astimezone(clock.IST)
    every, day = recur.get("every"), int(recur.get("day") or base.day)
    until = recur.get("until")
    cur = base
    for _ in range(4000):
        if every == "daily":
            cur = cur + timedelta(days=1)
        elif every == "weekly":
            cur = cur + timedelta(days=7)
        elif every == "monthly":
            y, m = (cur.year + (cur.month == 12), 1 if cur.month == 12 else cur.month + 1)
            cur = cur.replace(year=y, month=m, day=min(day, calendar.monthrange(y, m)[1]))
        elif every == "yearly":
            y = cur.year + 1
            cur = cur.replace(year=y, day=min(day, calendar.monthrange(y, cur.month)[1]))
        else:
            return None
        if cur > now:
            break
    if until and cur.date().isoformat() > str(until):
        return None
    return cur


def _repeat(args: dict, at: datetime) -> dict | str | None:
    """The repeat rule from the tool arguments: None when the reminder is once, a dict, or an error string."""
    every = str(args.get("repeat") or "").strip().lower()
    if not every or every in ("none", "once", "no"):
        return None
    if every not in REPEATS:
        return f"repeat must be one of {', '.join(REPEATS)} (or leave it out for a one-time reminder)"
    until = str(args.get("until_ist") or "").strip()[:10]
    if until:
        try:
            if datetime.fromisoformat(until).date() < at.date():
                return "until_ist is before the first reminder"
        except ValueError:
            return "until_ist must look like 2027-03-31"
    return {"every": every, "day": at.day, **({"until": until} if until else {})}


async def _session_state(app, session_id: str) -> tuple[str, list]:
    """(what started this session, its messages); ('', []) when it cannot be read."""
    try:
        async with app.state.pool.connection() as conn:
            row = await (await conn.execute("SELECT trigger, messages FROM agent_sessions WHERE id::text = %s", (session_id,))).fetchone()
    except Exception:
        return "", []
    return (row["trigger"], row["messages"] or []) if row else ("", [])


def _owner_words(messages: list, due: dict | None, same_task: bool = False) -> str:
    """The owner's latest message in this conversation, verbatim. Stored with a follow-up so that if the model
    paraphrases or 'corrects' a name or a time, the original words still travel with the task. In a run that a due task
    started, the latest message is our own due prompt, never theirs: a retry of that task keeps the owner's saved words,
    and anything else the run plans on its own has no words of the owner's to keep."""
    if due is not None:
        return due["owner_said"][:500] if same_task else ""
    users = [m["content"] for m in messages if m["role"] == "user" and not m["content"].startswith(("[Earlier conversation omitted", "[system note]"))
             and not due_run.is_due_prompt(m["content"])]
    return due_run.owner_text(users[-1])[:500] if users else ""


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", re.sub(r"(?<=\d),(?=\d)", "", str(text).lower())) if len(w) >= 3 or w.isdigit()}


_FILLER = frozenset("the and for that with about this from when then them him her you your today tonight tomorrow now please "
                    "remind reminder owner follow send tell message".split())


def _names(text: str) -> set[str]:
    """Words written with a capital letter after the first word (people, shops, places), as _words writes them."""
    return {w.lower() for w in re.findall(r"\w+", str(text))[1:] if w[:1].isupper() and len(w) >= 3} - _FILLER


def is_the_due_task(instruction: str, due: dict) -> bool:
    """Whether a new follow-up says the same thing as the saved task that started this run (its note or the owner's words),
    however the model phrased it. A name decides: 'check whether Sharma paid' is not 'check whether Ravi paid'."""
    new = _words(instruction) - _FILLER
    note = _words(reminder_text.for_reader(due["instruction"])) - _FILLER
    old = note | (_words(due["owner_said"]) - _FILLER)
    if not new or not old or not _names(instruction) <= old:
        return False
    if new == note:
        return True
    shared = new & old
    return len(shared) >= min(2, len(new)) and len(shared) / min(len(new), len(old)) >= 0.6


async def _already_scheduled(conn, tenant_id: str, at, instruction: str) -> str | None:
    """The id of a pending task of this shop for the same minute that says about the same thing, so a question asked later
    ('how much does Ravi owe?') cannot add a second copy of the reminder the owner already got."""
    rows = await (await conn.execute(
        """SELECT id, payload FROM agent_tasks WHERE tenant_id = %s AND status = 'PENDING' AND kind = 'followup'
              AND run_at BETWEEN %s AND %s""", (tenant_id, at - timedelta(minutes=1), at + timedelta(minutes=1)))).fetchall()
    new = _words(instruction)
    for r in rows:
        note = _words(reminder_text.for_reader((r["payload"] or {}).get("instruction", "")))
        old = note | _words((r["payload"] or {}).get("owner_said", ""))
        shared = new & old
        if (new and new == note) or (len(shared) >= 3 and len(shared) / min(len(new), len(old)) >= 0.5):
            return str(r["id"])
    return None


async def schedule_followup(app, ctx: SessionCtx, args: dict) -> dict:
    instruction = reminder_text.for_reader(args.get("instruction"))
    if not instruction or len(instruction) > 1000:
        return {"error": "instruction must be 1-1000 characters"}
    now = clock.now()
    at = _when(args, now)
    if isinstance(at, str):
        return {"error": at}
    if at < now + MIN_AHEAD or at > now + MAX_AHEAD:
        return {"error": "the first time must be between 1 minute and 400 days from now (check get_current_time)"}
    trigger, messages = await _session_state(app, ctx.id)
    due = due_run.due_of(messages) if trigger in due_run.DUE_TRIGGERS else None
    same_task = bool(due) and is_the_due_task(instruction, due)
    if same_task and at >= now + RETRY_WINDOW:
        # The reminder that woke this run is due now. Its saved words are history: setting it again for the time they name
        # (or any later time) only queues a stale copy, which the next due run would queue again. A retry within a few hours,
        # when the work truly cannot be done now, is still allowed (and capped below), and so is anything different.
        return {"error": "This is the reminder that started this run, and it is due now: send it now, do not schedule it again. "
                         "A reminder that repeats already comes back by itself. Only if it truly cannot be done right now, "
                         "schedule a retry for within the next few hours."}
    owner_said = _owner_words(messages, due, same_task)
    # The owner asked in chat (a TRUSTED session): the time they gave stands, quiet hours or not. A follow-up that Smara plans
    # during a scheduled run is its own initiative, so quiet hours still move it to the morning.
    asked = in_chat = ctx.trust == "TRUSTED"      # in_chat: the answer to this call is a reply in the owner's chat
    run_at = clock.when_to_run(app.state.settings, at, asked_by_owner=asked)
    shifted = run_at != at
    at = run_at
    recur = _repeat(args, at)
    if isinstance(recur, str):
        return {"error": recur}
    async with app.state.pool.connection() as conn:
        twin = await _already_scheduled(conn, ctx.tenant_id, at, instruction)
        if twin:
            return {"task_id": twin, "already_scheduled": True, "will_run_at_ist": at.strftime("%Y-%m-%d %H:%M"),
                    "note": "The same reminder is already set for this time, so nothing new was added." +
                            (" Tell the owner it is set (once)." if in_chat else "")}
        c = await (await conn.execute(
            """SELECT count(*) FILTER (WHERE status = 'PENDING') pending,
                      count(*) FILTER (WHERE created_at > now() - interval '24 hours') today
                 FROM agent_tasks WHERE tenant_id = %s""", (ctx.tenant_id,))).fetchone()
        if c["pending"] >= MAX_PENDING or c["today"] >= MAX_PER_DAY:
            return {"error": f"too many scheduled tasks (max {MAX_PENDING} pending, {MAX_PER_DAY} per day); cancel some first"}
        if recur:
            series = await (await conn.execute("SELECT count(*) n FROM agent_tasks WHERE tenant_id = %s AND status = 'PENDING' AND payload ? 'recur'",
                                               (ctx.tenant_id,))).fetchone()
            if series["n"] >= MAX_SERIES:
                return {"error": f"already {MAX_SERIES} repeating reminders; cancel one first (list_followups shows them)"}
        if at < now + RETRY_WINDOW and await _retries_used(conn, ctx) >= MAX_RETRIES:
            # a scheduled job that keeps failing must not retry (and message the owner) every half hour all day
            return {"error": f"retry limit reached ({MAX_RETRIES} quick retries in 12 hours). Do not schedule another retry. "
                             "Tell the owner once, briefly, what failed and that they can ask again when it is fixed; "
                             "a next-day run (more than 6 hours ahead) is still allowed."}
        row = await (await conn.execute(
            """INSERT INTO agent_tasks (tenant_id, run_at, kind, payload, created_by_session)
               VALUES (%s, %s, 'followup', %s, %s) RETURNING id""",
            (ctx.tenant_id, at, json.dumps({"instruction": instruction, "owner_said": owner_said, "owner_asked": asked,
                                             **({"recur": recur} if recur else {})}), ctx.id))).fetchone()
    out = {"task_id": str(row["id"]), "will_run_at_ist": at.strftime("%Y-%m-%d %H:%M"), "moved_out_of_quiet_hours": shifted}
    if recur:
        nxt = next_run(at, recur, at)
        out["repeats"] = recur["every"] + (f" until {recur['until']}" if recur.get("until") else " until cancelled")
        out["then_next"] = nxt.strftime("%Y-%m-%d %H:%M") if nxt else None
    if not in_chat:       # a scheduled run has no reply to the owner to put these in, and a message it sends must not hold them
        out["note"] = ("Scheduled. This is bookkeeping for this run: do not put it in a message to the owner unless the job "
                       "that started this run asks you to tell them.")
        return out
    out["note"] = ("When you confirm to the owner, use their exact words for any name; do not change names. Confirm the time "
                   "you set, exactly as it will run (will_run_at_ist).")
    out["next"] = ("The reminder is only one part of your reply. If the owner also asked something in this message (an amount, a date, a total, a yes or no), "
                   "answer that FIRST with the figures, then confirm this reminder in one line.")
    if warning := await _whatsapp_cannot_reach(app, ctx.tenant_id, at):
        out["delivery_warning"] = warning
        out["next"] += " " + warning
    return out


async def _whatsapp_cannot_reach(app, tenant_id: str, at: datetime) -> str | None:
    """What the owner must be told when WhatsApp will not carry a message at that time: it takes one only within 24 hours of
    their own last message, unless an approved owner template is set up (WA_OWNER_TEMPLATE)."""
    from src import tenants
    tenant = await tenants.by_id(app.state.pool, tenant_id)
    if tenant is None or getattr(app.state.settings, "wa_owner_template", ""):
        return None
    if pick_channel(app, tenant, at) != "whatsapp" or window_open(tenant, at):
        return None
    due = at.astimezone(clock.IST).strftime("%I:%M %p on %d %b").lstrip("0")
    return ("IMPORTANT, say this to the owner in ONE line of at most 20 words, in their language: WhatsApp only lets Smara message them within "
            f"24 hours of their own last message, and this is due later than that. If they send any message in the 24 hours "
            f"before {due}, it will arrive on time; otherwise it arrives the next time they write.")


async def list_followups(app, ctx: SessionCtx, args: dict) -> dict:
    async with app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT id, run_at, kind, payload FROM agent_tasks
                WHERE tenant_id = %s AND status = 'PENDING' ORDER BY run_at LIMIT 30""", (ctx.tenant_id,))).fetchall()
    return {"pending": [{"task_id": str(r["id"]), "run_at_ist": r["run_at"].astimezone(clock.IST).strftime("%Y-%m-%d %H:%M"),
                         "kind": r["kind"], "what": reminder_text.for_reader(r["payload"].get("instruction") or r["payload"].get("text"))[:200],
                         **({"repeats": r["payload"]["recur"]["every"]} if r["payload"].get("recur") else {}),
                         "owner_said": due_run.saved_words(r["payload"].get("owner_said"))}
                        for r in rows]}


async def list_my_files(app, ctx: SessionCtx, args: dict) -> dict:
    """The files this person has sent over time (they are kept, so an earlier file can be opened again), newest first."""
    from datetime import datetime, timezone

    from src.ingest import owner_files
    rows = owner_files.agent_files(app.state.settings.owner_files_dir, ctx.tenant_id, datetime.now(timezone.utc))
    needle = str(args.get("name_contains") or "").strip().lower()
    if needle:
        rows = [r for r in rows if needle in r["name"].lower()]
    return {"files": [{"no": r["no"], "name": r["name"], "size_kb": round(r["bytes"] / 1024),
                       "kept_on": r["saved"].astimezone(clock.IST).strftime("%d %b %Y %H:%M"), "file_ref": r["file_ref"]}
                      for r in rows[:30]],
            "note": "To open files in run_python pass their file_ref values in file_refs; each then appears as ./in/<name> (without file_refs ./in is empty). "
                    "read_attachment takes the same file_ref. A file listed here still exists."}


async def cancel_followup(app, ctx: SessionCtx, args: dict) -> dict:
    try:
        async with app.state.pool.connection() as conn:
            row = await (await conn.execute(
                """UPDATE agent_tasks SET status = 'CANCELLED' WHERE id::text = %s AND tenant_id = %s
                      AND status = 'PENDING' RETURNING id""", (str(args.get("task_id")), ctx.tenant_id))).fetchone()
    except Exception:
        return {"error": "invalid task_id"}
    return {"cancelled": True} if row else {"error": "no pending task with that id"}


async def check_gstin(app, ctx: SessionCtx, args: dict) -> dict:
    return check_gstin_status(str(args.get("gstin", "")))


async def build_payment_request(app, ctx: SessionCtx, args: dict) -> dict:
    from src import tenants
    o = await actions._obligation(app.state.pool, ctx, args.get("obligation_id"))
    if not o:
        return {"error": "unknown obligation_id"}
    t = await tenants.by_id(app.state.pool, ctx.tenant_id)
    if not t or not t.upi:
        return {"error": "this shop has no UPI ID configured, so no payment request can be built"}
    text = upi_text(t.upi["vpa"], o["amount_paise"], o["invoice_ref"])
    link = pay_url(app.state.settings.public_base_url, t.upi["vpa"], t.upi.get("name", ""), o["amount_paise"],
                   o["invoice_ref"]) if app.state.settings.public_base_url else None
    return {"invoice": o["invoice_ref"], "amount_rupees": o["amount_paise"] / 100, "amount": rupees(o["amount_paise"]),
            "text": text + (f"\nTap to pay: {link}" if link else ""), "link": link}


REACT_GAP = timedelta(minutes=4)      # on WhatsApp: at most one reaction per shop every few minutes, and never two on one message


async def _react_on_whatsapp(app, ctx: SessionCtx, tenant, emoji: str) -> dict:
    last = (getattr(app.state, "wa_last", None) or {}).get(str(ctx.tenant_id))
    wa = getattr(app.state, "wa", None)
    if wa is None or not last:
        return {"reacted": False, "note": "no WhatsApp message to react to here; just write your reply"}
    to, wamid, number_id = last
    now = clock.now()
    log = app.state.__dict__.setdefault("wa_reacted", {})
    prev = log.get(str(ctx.tenant_id))
    if prev and (prev[1] == wamid or now - prev[0] < REACT_GAP):
        return {"reacted": False, "note": "you reacted a moment ago; no second reaction now, just write your reply"}
    try:
        await wa.react(to, wamid, emoji, number_id=number_id or None)
    except Exception as err:
        return {"reacted": False, "note": f"reaction not shown ({type(err).__name__}); just write your reply"}
    log[str(ctx.tenant_id)] = (now, wamid)
    return {"reacted": True, "note": "the reaction is on their message; still write your normal reply"}


async def react_to_owner(app, ctx: SessionCtx, args: dict) -> dict:
    """An emoji reaction on the owner's latest Telegram message. Never raises: a reaction is a nicety, so any failure is
    reported to the model as a short note and the turn carries on."""
    from src import tenants
    emoji = str(args.get("emoji") or "").strip()
    if emoji not in REACTIONS:
        return {"reacted": False, "error": "use one of: " + " ".join(REACTIONS)}
    tg = getattr(app.state, "tg", None)
    tenant = await tenants.by_id(app.state.pool, ctx.tenant_id)
    if tenant is not None and getattr(tenant, "owner_last_channel", None) == "whatsapp":
        return await _react_on_whatsapp(app, ctx, tenant, emoji)
    if tenant is not None and getattr(tenant, "owner_last_channel", None) == "app":
        return {"reacted": False, "note": "reactions are not shown in the app; just write your reply"}
    chat_id = getattr(tenant, "telegram_chat_id", None) if tenant else None
    mid = (getattr(app.state, "tg_last", None) or {}).get(chat_id)
    if tg is None or not chat_id or not mid:
        return {"reacted": False, "note": "no Telegram message to react to here; just write your reply"}
    try:
        await tg.react(chat_id, mid, emoji)
    except Exception as err:
        return {"reacted": False, "note": f"reaction not shown ({type(err).__name__}); just write your reply"}
    return {"reacted": True, "note": "the reaction is on their message; still write your normal reply"}


async def send_file_to_owner(app, ctx: SessionCtx, args: dict, report_ref: str | None = None) -> dict:
    from src import tenants
    ref = str(args["file_ref"])
    _, job_id, name = (ref.split(":", 2) + ["", ""])[:3]
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in SENDABLE:
        return {"error": f"cannot send {ext or 'this'} file; allowed: {', '.join(sorted(SENDABLE))}"}
    data = app.state.sandbox.read_output(job_id, name)
    if not data or len(data) > MAX_FILE_BYTES:
        return {"error": "file is empty or larger than 45 MB"}
    from src.agent import sheet_tools
    if problems := await sheet_tools.edit_problems(app, ctx, data, name):     # however the copy was made
        return {"sent": False, "error": "not sent: this copy of the owner's sheet goes beyond what they asked: "
                + "; ".join(problems) + ". Redo it from their file with edit_spreadsheet, or ask_owner first."}
    if not getattr(ctx, "confirmed", False) and (gone := await sheet_tools.rows_removed(app, ctx, data, name)):
        return {"sent": False, "error": f"not sent: in this copy of the owner's sheet {gone}. Deleting their rows must be confirmed "
                                        "first: ask_owner what exactly should go (the rule you would use and how many rows it removes, "
                                        "with 2-3 examples), and send it only after they answer. If they only said something vague "
                                        "like 'bad rows', ask what makes a row bad."}
    from src.agent import ca_reports
    # One check for every file, however it was made: this exact file, the same content made again (another run of the same code,
    # a report remade with send=false), or this part of a report already sent.
    report_ref = report_ref or ca_reports.report_of(ref)
    content = ca_reports.content_key(data, name)
    part = f"{report_ref}#{ext.lstrip('.')}" if report_ref else None
    if not args.get("resend") and (earlier := await ca_reports.sent_before(app, ctx, ref, content, part)):
        when = earlier[0]["created_at"].astimezone(clock.IST).strftime("%I:%M %p").lstrip("0")
        was = ca_reports.sent_name(earlier[0])
        return {"sent": False, "already_sent": f"{name} has the same content as {was}, already sent to the owner at {when} today, so it "
                                               "was not sent again. Say it is the file sent then. Only if the owner asks to have it again, "
                                               "call again with resend=true."}
    tenant = await tenants.by_id(app.state.pool, ctx.tenant_id)
    mime = SENDABLE.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"
    caption = re.sub(r"\s+", " ", str(args.get("caption") or ""))[:900]
    via = await send_document_to_owner(app, tenant, data, name, mime, caption, ref=" ".join(k for k in (report_ref, part, ref, content) if k),
                                       hold=True)
    if via == "held":
        return {"sent": False, "queued_until_owner_reachable": True, "filename": name,
                "note": "Their WhatsApp is closed until they write. The file is kept and goes to them the moment they reply, so do "
                        "not send it again or set a retry, and do not ask them to write."}
    if via == "window_closed":
        return {"sent": False, "error": "the owner's 24-hour WhatsApp window is closed, so a file cannot be sent now; "
                                        "tell them in your reply or try again after they message"}
    return {"sent": True, "via": via, "filename": name, "bytes": len(data)}


async def ask_owner(app, ctx: SessionCtx, args: dict) -> dict:
    """A question when the owner's words can mean more than one thing. Telegram shows the options as buttons (a tap sends
    the option as the owner's reply); WhatsApp gets them numbered. The turn ends here: the answer arrives as the owner's
    next message in this same conversation."""
    from src import tenants
    from src.loop.owner_channel import send_to_owner
    from src.loop.whatsapp import text_message
    q = " ".join(str(args.get("question") or "").split())
    opts = [" ".join(str(o).split())[:120] for o in (args.get("options") or []) if str(o).strip()]
    if not 5 <= len(q) <= 700:
        return {"error": "question: one short question (5 to 700 characters)"}
    if opts and not 2 <= len(opts) <= 4:
        return {"error": "options: 2 to 4 short answers the owner can tap, or none"}
    text = q + ("\n\n" + "\n".join(f"{i}. {o}" for i, o in enumerate(opts, 1)) if opts else "")
    tenant = await tenants.by_id(app.state.pool, ctx.tenant_id)
    payload = {**text_message(tenant.owner_phone, text), **({"_options": [f"{i}. {o}"[:120] for i, o in enumerate(opts, 1)]} if opts else {})}
    via = await send_to_owner(app, tenant, payload, kind="owner_text")
    return {"asked": True, "via": via, "note": "The question is with the owner. Your turn ends now; their answer comes as the "
                                               "next message (a tap sends e.g. '2. ...'). Do not write anything else now."}
