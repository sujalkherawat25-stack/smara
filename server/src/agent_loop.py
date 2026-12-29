"""Smara's agent loop: every event starts (or resumes) a multi-turn tool loop.

    event -> session(messages) -> LLM -> tool_calls -> PreToolUse -> execute | deny | gate
          ^                                                         |
          └──────────── tool results fed back (self-verification) ──┘

A gated call (T2/T3) freezes the session in Postgres with the exact call and
any calls after it, shows the owner a card, and stops. The owner's tap is
handled deterministically (never by the model) and resumes from that call.
"""
import asyncio
import json
import re
import time
from contextvars import ContextVar
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx
import logging
from datetime import date, datetime, timedelta, timezone

from src import chatlog, clock, health_watch, limits, prefs, proactive, tenants
from src.accounts import google as google_account
from src.accounts import swiggy as swiggy_account
from src.box import browser_codes, signin_link
from src.agent import actions, bookkeeping, calc, doc_formats, doc_tools, documents, export_desk, extras, ageing, bank, gst, law_checks, memory_pass, reader, register_audit, sheet_tools, skills, statutes, tds_check, tools, web
from src.agent import answers, browse, claim_check, context, due_run, estimate, prompt, triage
from src.agent.context import compact
from src.bridge import pc_tasks
from src.agent.policy import SENSITIVE_PAGE, SessionCtx, approval_text, browser_leave, control, pre_tool_use, sensitive_step, typed_into_form
from src.agent.prompt import build_system, latest_owner_text
from src.loop.llm import METER_FOR, RateLimited
from src.loop.owner_channel import CURRENT_REPLY_CHANNEL, send_to_owner
from src.loop.whatsapp import text_message

log = logging.getLogger(__name__)

PROGRESS_FIRST_S = 25      # a task that runs this long gets a note, so the owner does not think it is stuck
PROGRESS_EVERY_S = 90      # the gap after the first note; each later gap is half as long again, up to PROGRESS_GAP_MAX_S
PROGRESS_GAP_MAX_S = 300
PROGRESS_MAX = 6           # 25 s, then about 2, 4, 7, 12 and 17 minutes in; each note says what is being done, never the same twice
PROGRESS_NOTES = ("Still on it 👀", "Still on it, this one is taking a little longer ⏳")
# for someone who picked a language; everyone else gets the English notes above
PROGRESS_NOTES_IN = {
    "hindi": ("अभी इसी पर लगी हूँ 👀", "अभी इसी पर लगी हूँ, थोड़ा समय और लगेगा ⏳"),
    "hinglish": ("Abhi isi par lagi hoon 👀", "Abhi isi par lagi hoon, thoda time aur lagega ⏳"),
}
# What a long task is doing, for the progress notes: tool -> (doing it now, done). Tools not listed are quick or internal.
ACTIVITY = {
    "english": {
        "read_attachment": ("reading your file", "read your file"),
        "inspect_and_import_file": ("reading and importing your file", "read your file"),
        "open_spreadsheet": ("going through the sheet", "went through the sheet"),
        "query_spreadsheet": ("working out figures from the sheet", "worked out figures from the sheet"),
        "edit_spreadsheet": ("updating the sheet", "updated the sheet"),
        "edit_document": ("editing your file", "edited your file"),
        "pdf_tool": ("working on your PDF", "made the PDF"),
        "run_python": ("working on the data", "worked on the data"),
        "gst_reconcile": ("matching your books with GSTR-2B", "matched your books with GSTR-2B"),
        "bank_reconcile": ("matching the bank statement with your books", "matched the bank statement with your books"),
        "audit_gst_register": ("checking the GST register", "checked the GST register"),
        "tds_check": ("checking TDS", "checked TDS"),
        "ageing_report": ("making the ageing report", "made the ageing report"),
        "web_search": ("searching the web", "searched the web"),
        "law_lookup": ("looking up the law", "looked up the law"),
        "browser_step": ("working on the website", "worked on the website"),
        "browse": ("looking it up on the web", "looked it up on the web"),
        "make_document": ("making the document", "made the document"),
        "query_ledger_sql": ("checking your ledger", "checked your ledger"),
        "run_on_pc": ("working on your PC", "worked on your PC"),
        "stop_pc_task": ("stopping the task on your PC", "stopped the task on your PC"),
        "search_chat_history": ("looking through our earlier chats", "looked through our earlier chats"),
        "send_file_to_owner": ("sending you the file", "sent you a file"),
    },
    "hinglish": {
        "read_attachment": ("aapki file padh rahi hoon", "file padh li"),
        "inspect_and_import_file": ("aapki file padh kar import kar rahi hoon", "file padh li"),
        "open_spreadsheet": ("sheet dekh rahi hoon", "sheet dekh li"),
        "query_spreadsheet": ("sheet se hisaab nikaal rahi hoon", "sheet se hisaab nikaal liya"),
        "edit_spreadsheet": ("sheet update kar rahi hoon", "sheet update kar di"),
        "edit_document": ("aapki file edit kar rahi hoon", "file edit kar di"),
        "pdf_tool": ("aapki PDF par kaam kar rahi hoon", "PDF bana di"),
        "run_python": ("data par kaam kar rahi hoon", "data par kaam kar liya"),
        "gst_reconcile": ("books aur GSTR-2B mila rahi hoon", "books aur GSTR-2B mila liye"),
        "bank_reconcile": ("bank statement aur books mila rahi hoon", "bank statement aur books mila liye"),
        "audit_gst_register": ("GST register check kar rahi hoon", "GST register check kar liya"),
        "tds_check": ("TDS check kar rahi hoon", "TDS check kar liya"),
        "ageing_report": ("ageing report bana rahi hoon", "ageing report bana li"),
        "web_search": ("web par dhoondh rahi hoon", "web par dhoondh liya"),
        "law_lookup": ("kanoon dekh rahi hoon", "kanoon dekh liya"),
        "browser_step": ("website par kaam kar rahi hoon", "website par kaam kar liya"),
        "browse": ("web par dekh rahi hoon", "web par dekh liya"),
        "make_document": ("document bana rahi hoon", "document bana liya"),
        "query_ledger_sql": ("aapka khata dekh rahi hoon", "khata dekh liya"),
        "run_on_pc": ("aapke PC par kaam kar rahi hoon", "PC par kaam kar liya"),
        "stop_pc_task": ("PC ka kaam rok rahi hoon", "PC ka kaam rok diya"),
        "search_chat_history": ("purani baatcheet dekh rahi hoon", "purani baatcheet dekh li"),
        "send_file_to_owner": ("aapko file bhej rahi hoon", "file bhej di"),
    },
    "hindi": {
        "read_attachment": ("आपकी फ़ाइल पढ़ रही हूँ", "फ़ाइल पढ़ ली"),
        "inspect_and_import_file": ("आपकी फ़ाइल पढ़कर दर्ज कर रही हूँ", "फ़ाइल पढ़ ली"),
        "open_spreadsheet": ("शीट देख रही हूँ", "शीट देख ली"),
        "query_spreadsheet": ("शीट से हिसाब निकाल रही हूँ", "शीट से हिसाब निकाल लिया"),
        "edit_spreadsheet": ("शीट में बदलाव कर रही हूँ", "शीट में बदलाव कर दिया"),
        "edit_document": ("आपकी फाइल एडिट कर रही हूँ", "फाइल एडिट कर दी"),
        "pdf_tool": ("आपकी PDF पर काम कर रही हूँ", "PDF बना दी"),
        "run_python": ("डेटा पर काम कर रही हूँ", "डेटा पर काम कर लिया"),
        "gst_reconcile": ("आपकी बुक्स और GSTR-2B मिला रही हूँ", "बुक्स और GSTR-2B मिला लिए"),
        "bank_reconcile": ("बैंक स्टेटमेंट और बुक्स मिला रही हूँ", "बैंक स्टेटमेंट और बुक्स मिला लिए"),
        "audit_gst_register": ("GST रजिस्टर जाँच रही हूँ", "GST रजिस्टर जाँच लिया"),
        "tds_check": ("TDS जाँच रही हूँ", "TDS जाँच लिया"),
        "ageing_report": ("एजिंग रिपोर्ट बना रही हूँ", "एजिंग रिपोर्ट बना ली"),
        "web_search": ("वेब पर खोज रही हूँ", "वेब पर खोज लिया"),
        "law_lookup": ("क़ानून देख रही हूँ", "क़ानून देख लिया"),
        "browser_step": ("वेबसाइट पर काम कर रही हूँ", "वेबसाइट पर काम कर लिया"),
        "browse": ("वेब पर देख रही हूँ", "वेब पर देख लिया"),
        "make_document": ("डॉक्यूमेंट बना रही हूँ", "डॉक्यूमेंट बना लिया"),
        "query_ledger_sql": ("आपका खाता देख रही हूँ", "खाता देख लिया"),
        "run_on_pc": ("आपके PC पर काम कर रही हूँ", "PC पर काम कर लिया"),
        "stop_pc_task": ("PC का काम रोक रही हूँ", "PC का काम रोक दिया"),
        "search_chat_history": ("पुरानी बातचीत देख रही हूँ", "पुरानी बातचीत देख ली"),
        "send_file_to_owner": ("आपको फ़ाइल भेज रही हूँ", "फ़ाइल भेज दी"),
    },
}
PROGRESS_LINE = {     # (opening, with something finished: "last thing done, now this", what it is doing between tools)
    "english": ("Still on it 👀", "I {}, now {}", "putting it together"),
    "hinglish": ("Abhi isi par lagi hoon 👀", "{}, ab {}", "jawab bana rahi hoon"),
    "hindi": ("अभी इसी पर लगी हूँ 👀", "{}, अब {}", "जवाब बना रही हूँ"),
}
_SAME_WORK = {"web_search": "web", "browse": "web", "law_lookup": "web"}   # tools a progress note names as the same work
_ACTIVITY: dict[str, dict] = {}     # session id -> {"now": tool running or None, "done": tools finished}, for the progress notes
SEARCH_ENOUGH, SEARCH_PLENTY = 4, 7      # web searches for one request before the model is told to answer (never blocked)
TYPING_EVERY_S = 4.5        # Telegram shows 'typing…' for about 5 seconds per call
RATE_RETRY_S = 25         # the model is busy (rate limited): wait and try the same step again
RATE_RETRIES = 4
MAX_STEPS = 40          # model calls per turn (each owner message / resume gets a fresh budget)
STEP_GRACE = 20         # a turn still making progress at the budget gets this many more steps, again and again...
STEP_CEILING = 100      # ...up to this; a turn that is looping or failing stops at the budget with an honest status
BROWSER_RESULT_CHARS = 20000   # one page: what changed + every numbered control + some text
# Hard limits on one turn, whatever the steps: on 5 Dec 2026 one flight question used 2.47M tokens in a single turn, more than half
# of the owner's day, and Desktop (which shares that allowance) was refused. A turn that reaches one of these stops with an honest
# status, like the step budget. The daily allowance is checked again inside the turn every ALLOWANCE_EVERY tokens, not only when
# the message came in.
TURN_MAX_TOKENS = 1_200_000
TURN_MAX_S = 30 * 60
ALLOWANCE_EVERY = 200_000
TURN_USED: ContextVar[dict | None] = ContextVar("smara_turn_used", default=None)   # {"tokens": n} for the turn running here
CONTINUE_WITHIN = timedelta(minutes=30)
EXECUTORS = {"query_ledger_sql": tools.query_ledger_sql, "resolve_continuum_memory": tools.resolve_continuum_memory,
             "write_continuum_evidence": tools.write_continuum_evidence,
             "search_chat_history": tools.search_chat_history,
             "inspect_and_import_file": actions.inspect_and_import_file, "read_attachment": reader.read_attachment, "make_document": documents.make_document, "load_skill": skills.load_skill, "save_skill": skills.save_skill, "sign_in_link": signin_link.sign_in_link, "ask_for_code": browser_codes.ask_for_code, "connect_account": google_account.connect_account, "google_calendar": google_account.google_calendar, "gmail": google_account.gmail, "swiggy_food": swiggy_account.food, "swiggy_instamart": swiggy_account.instamart, "delete_skill": skills.delete_skill,"run_python": actions.run_python,
             "get_current_time": extras.get_current_time, "schedule_followup": extras.schedule_followup,
             "list_followups": extras.list_followups, "list_my_files": extras.list_my_files, "cancel_followup": extras.cancel_followup,
             "calculate": calc.calculate, "estimate_costs": estimate.estimate_costs, "check_gstin": extras.check_gstin, "build_payment_request": extras.build_payment_request,
             "send_file_to_owner": extras.send_file_to_owner, "react_to_message": extras.react_to_owner, "web_search": web.web_search,
             "set_customer_phone": bookkeeping.set_customer_phone,
             "find_customer": bookkeeping.find_customer, "set_reply_style": prefs.set_reply_style, "set_about_person": prefs.set_about_person, "set_proactive_messages": proactive.set_proactive_messages, "run_on_pc": pc_tasks.run_on_pc, "stop_pc_task": pc_tasks.stop_pc_task,
             "gst_reconcile": gst.gst_reconcile, "bank_reconcile": bank.bank_reconcile, "ageing_report": ageing.ageing_report,
             "audit_gst_register": register_audit.audit_gst_register, "tds_check": tds_check.tds_check,
             "open_spreadsheet": sheet_tools.open_spreadsheet,
             "edit_spreadsheet": sheet_tools.edit_spreadsheet, "query_spreadsheet": sheet_tools.query_spreadsheet,
             "edit_document": doc_tools.edit_document, "pdf_tool": doc_tools.pdf_tool, "doc_format": doc_formats.doc_format,
             "ask_owner": extras.ask_owner, "law_lookup": statutes.law_lookup, "export_desk": export_desk.export_desk}


def _spawn(app, coro) -> None:
    task = asyncio.create_task(coro)
    app.state.bg.add(task)
    task.add_done_callback(app.state.bg.discard)


def _live(app) -> Counter:
    """Runs working in this process right now, per session. An owner message joins only these. A RUNNING row left
    behind by a restart has no run behind it, so a message attached to it would never be read. A count, not a flag:
    a finishing run and the continuation that starts on the same session can overlap, and each must hold its own mark."""
    if not hasattr(app.state, "live_runs"):
        app.state.live_runs = Counter()
    return app.state.live_runs


def _mark(app, sid: str, on: bool) -> None:
    counts = _live(app)
    if on:
        counts[sid] += 1
    else:
        counts[sid] -= 1
        if counts[sid] <= 0:
            del counts[sid]


async def attach_to_running(app, tenant_id: str, content: str, files=()) -> bool:
    """An owner message while a run is working on a task joins that run: it is read at the run's next step, and no
    second run starts. False when no run is live for this shop; the caller then starts a session as a normal message."""
    live = list(_live(app))
    if not live:
        return False
    item = json.dumps([{"content": content, "files": list(files)}])
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            """UPDATE agent_sessions SET inbox = inbox || %s::jsonb
                WHERE id = (SELECT id FROM agent_sessions WHERE status = 'RUNNING' AND trust = 'TRUSTED'
                            AND tenant_id = %s AND id::text = ANY(%s::text[]) ORDER BY created_at DESC LIMIT 1)
                  AND status = 'RUNNING'
                RETURNING id""", (item, tenant_id, live))).fetchone()
    return row is not None


async def _drain(pool, sid: str) -> list[dict]:
    """Take and clear the owner messages waiting for a session. Their files become part of that session."""
    async with pool.connection() as conn:
        row = await (await conn.execute("SELECT inbox FROM agent_sessions WHERE id = %s FOR UPDATE", (sid,))).fetchone()
        items = (row or {}).get("inbox") or []
        if items:
            files = [f for it in items for f in it.get("files", [])]
            await conn.execute("UPDATE agent_sessions SET inbox = '[]'::jsonb, files = files || %s::text[] WHERE id = %s",
                               (files, sid))
    return items


async def _take_inbox(app, row, messages: list) -> None:
    """Put the owner messages that arrived during the last step into the conversation, where the model reads them next."""
    for it in await _drain(app.state.pool, str(row["id"])):
        messages.append({"role": "user", "content": f"[sent while you were working]\n{it['content']}"})
        row["files"] = [*row["files"], *it.get("files", [])]


async def _finish_unless_inbox(pool, sid: str, messages: list, steps: int) -> bool:
    """Mark the run DONE, unless an owner message arrived during the last step. Returns False then: the run goes on."""
    async with pool.connection() as conn:
        row = await (await conn.execute(
            """UPDATE agent_sessions SET status = 'DONE', messages = %s::jsonb, steps = %s, updated_at = now()
                WHERE id = %s AND jsonb_array_length(inbox) = 0 RETURNING id""",
            (json.dumps(messages, default=str), steps, sid))).fetchone()
    return row is not None


def active_grants(row) -> tuple[str, ...]:
    now = datetime.now(timezone.utc).isoformat()
    return tuple(g["host"] for g in (row.get("grants") or []) if g.get("until", "") > now)


def host_of(page: dict) -> str:
    return (urlparse((page or {}).get("url", "")).hostname or "").lower()


def page_text(page: dict) -> str:
    return f"{(page or {}).get('url', '')} {(page or {}).get('title', '')}".lower()


def helper_typed(content) -> dict | None:
    """What the web helper (browse) left typed on the page: {"ref", "value"}, from the start of its result, or None."""
    text = str(content or "")
    if not text.startswith('{"typed_into": '):
        return None
    m = re.search(r'"typed": \{"ref": "((?:[^"\\]|\\.)*)", "value": "((?:[^"\\]|\\.)*)"', text[:2000])
    if not m:
        return None
    try:
        return {"ref": json.loads(f'"{m.group(1)}"'), "value": json.loads(f'"{m.group(2)}"')}
    except ValueError:
        return None


def last_fill(messages: list[dict]) -> tuple[str, str]:
    """(ref, value) of the agent's most recent browser 'fill' in this conversation (its own, or the web helper's)."""
    for m in reversed(messages):
        if m.get("role") == "tool" and (typed := helper_typed(m.get("content"))):
            return typed["ref"], typed["value"]
        for c in reversed(m.get("tool_calls") or []):
            if c["function"]["name"] == "browser_step":
                try:
                    a = json.loads(c["function"].get("arguments") or "{}")
                except ValueError:
                    continue
                if a.get("action") == "fill":
                    return str(a.get("ref", a.get("selector", ""))), str(a.get("value", ""))
                if a.get("action") == "navigate":
                    return "", ""
            if c["function"]["name"] == "browse":         # a helper job that left nothing typed: it went to other pages
                return "", ""
    return "", ""


def fill_place(messages: list[dict]) -> tuple[str, str]:
    """(the box, the page's address) of the agent's most recent 'fill', as noted in that step's result."""
    for m in reversed(messages):
        if m.get("role") == "tool" and str(m.get("content") or "").startswith('{"typed_into": '):
            try:
                note, _ = json.JSONDecoder().raw_decode(m["content"], len('{"typed_into": '))
                return str(note["box"]), str(note["url"])
            except (ValueError, KeyError, TypeError):
                break
    return "", ""


def _note_fill(args: dict, ctx, result: dict, browsers) -> dict:
    """First in the result, so cutting a long page never removes it."""
    if args.get("action") != "fill" or result.get("error"):
        return result
    box = control(ctx.controls, args["ref"]) if args.get("ref") not in (None, "") else str(args.get("selector") or "")
    url = str((browsers.page(ctx.id) or {}).get("url", "")) if browsers else ""
    return {"typed_into": {"box": box[:120], "url": url}, **result}


def _ctx(row, call_id: str = "", browsers=None) -> SessionCtx:
    sid = str(row["id"])
    return SessionCtx(id=sid, tenant_id=str(row["tenant_id"]), trust=row["trust"],
                      party_id=str(row["party_id"]) if row["party_id"] else None, files=tuple(row["files"]), call_id=call_id,
                      grants=active_grants(row), host=host_of(browsers.page(sid)) if browsers else "",
                      page=page_text(browsers.page(sid)) if browsers else "",
                      controls=str((browsers.page(sid) or {}).get("page", "")) if browsers else "",
                      last_fill=last_fill(row.get("messages") or [])[0], last_fill_value=last_fill(row.get("messages") or [])[1],
                      last_fill_box=fill_place(row.get("messages") or [])[0], last_fill_url=fill_place(row.get("messages") or [])[1],
                      url=str((browsers.page(sid) or {}).get("url", "")) if browsers else "",
                      owner_words=owner_words(row.get("messages") or []), owner_last=owner_words(row.get("messages") or [], 1)[-1500:],
                      confirmed=answered_question(row.get("messages") or []),
                      asked_by_owner=row.get("trigger") == "owner_reminder")


def answered_question(messages: list[dict]) -> bool:
    """True when the owner's latest message is the answer to an ask_owner question (the first thing they said since it)."""
    def real(m):
        return m.get("role") == "user" and not str(m.get("content") or "").startswith(("[system note]", "[Earlier conversation omitted"))
    asked = [i for i, m in enumerate(messages) if m.get("role") == "assistant"
             and any(c.get("function", {}).get("name") == "ask_owner" for c in (m.get("tool_calls") or []))]
    if not asked:
        return False
    return sum(1 for m in messages[asked[-1] + 1:] if real(m)) == 1


def owner_words(messages: list[dict], last: int = 12) -> str:
    """The owner's own recent messages (not system notes), newest last."""
    said = [m.get("content") or "" for m in messages if m.get("role") == "user"]
    said = [t for t in said if not t.startswith(("[system note]", "[Earlier conversation omitted"))]
    return "\n".join(said[-last:])[-4000:]


async def _record_usage(pool, row, usage: dict | None, caller: str = "") -> None:
    """Best effort: metering must never break a conversation. Also counts toward the running turn's limit (TURN_USED)."""
    if not usage or not usage.get("total"):
        return
    if (turn := TURN_USED.get()) is not None:
        turn["tokens"] = turn.get("tokens", 0) + int(usage["total"])
    try:
        async with pool.connection() as conn:
            await conn.execute(
                """INSERT INTO llm_usage (tenant_id, session_id, model, prompt_tokens, completion_tokens, total_tokens,
                                          cached_tokens, finish_reason, effort, caller)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (row["tenant_id"], row["id"], usage["model"], usage["prompt"], usage["completion"], usage["total"],
                 int(usage.get("cached") or 0), str(usage.get("finish") or ""), str(usage.get("effort") or ""),
                 caller or str(usage.get("caller") or "")))
    except Exception:
        log.warning("could not record model usage", exc_info=True)


async def meter(pool, tenant_id: str, session_id: str | None, usage: dict) -> None:
    """LLM.meter: the JSON calls (triage, claim checks, reading bills) counted like every other call."""
    await _record_usage(pool, {"tenant_id": tenant_id, "id": session_id}, usage)


async def turn_limit(pool, settings, tenant, turn: dict, started: float) -> str:
    """Why this turn must stop now ('' while it may go on): its own token or time limit, or the account's daily allowance."""
    if turn["tokens"] >= TURN_MAX_TOKENS:
        return "tokens"
    if time.monotonic() - started >= TURN_MAX_S:
        return "time"
    if tenant is not None and not getattr(tenant, "limits_exempt", False) and turn["tokens"] >= turn.get("next_check", ALLOWANCE_EVERY):
        turn["next_check"] = turn["tokens"] + ALLOWANCE_EVERY
        try:
            used = (await limits.usage(pool, tenant.id))["tokens"]
            if used >= limits.allowance(settings, tenant)["tokens"]:
                return "allowance"
        except Exception:
            log.warning("could not check the allowance inside a turn", exc_info=True)
    return ""


STOP_NOTES = {
    "steps": "Step budget reached.",
    "tokens": "This request has used as much model time as one request may.",
    "time": "This request has been running for 30 minutes, the most one request may.",
    "allowance": "Today's usage allowance for this account is used up (it is shared with Smara for Windows).",
}


async def _save(pool, sid, messages, *, status=None, pending=..., steps=None) -> None:
    sets, vals = ["messages = %s", "updated_at = now()"], [json.dumps(messages, default=str)]
    for col, v in (("status", status), ("steps", steps)):
        if v is not None:
            sets.append(f"{col} = %s"), vals.append(v)
    if pending is not ...:
        sets.append("pending = %s"), vals.append(json.dumps(pending) if pending is not None else None)
    async with pool.connection() as conn:
        await conn.execute(f"UPDATE agent_sessions SET {', '.join(sets)} WHERE id = %s", (*vals, sid))


async def start_session(app, *, tenant, trust: str, trigger: str, content: str, party_id=None, files=(),
                        channel: str = "whatsapp", background: bool = True, fallback=None,
                        message_ref: str | None = None) -> str:
    pool, user = app.state.pool, {"role": "user", "content": content}
    row = None
    if trust == "TRUSTED":   # an owner's follow-up continues the recent conversation
        async with pool.connection() as conn:
            cur = await conn.execute(
                """UPDATE agent_sessions SET status = 'RUNNING', messages = messages || %s::jsonb, files = files || %s,
                          updated_at = now() WHERE id = (SELECT id FROM agent_sessions WHERE tenant_id = %s
                          AND trust = 'TRUSTED' AND status = 'DONE' AND channel = %s AND updated_at > now() - %s
                          ORDER BY updated_at DESC LIMIT 1) RETURNING id""",
                (json.dumps([user]), list(files), tenant.id, channel, CONTINUE_WITHIN))
            row = await cur.fetchone()
    if row is None:
        # Built BEFORE taking a connection: it queries the pool itself, and holding one while asking for
        # another deadlocks the small pool as soon as a few sessions start at once.
        system = {"role": "system", "content": await build_system(app, tenant, trust)}
        async with pool.connection() as conn:
            cur = await conn.execute(
                """INSERT INTO agent_sessions (tenant_id, trust, trigger, party_id, channel, files, messages)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (tenant.id, trust, trigger, party_id, channel, list(files), json.dumps([system, user])))
            row = await cur.fetchone()
    sid = str(row["id"])
    if message_ref:                     # the owner message that started this run: the run holds it, so the log must not repeat it
        await chatlog.attach(pool, tenant.id, message_ref, sid)
    _mark(app, sid, True)               # from now on an owner message joins this run (attach_to_running); run() unmarks
    started = False
    try:
        job = run(app, sid, fallback=fallback)
        started = True
        _spawn(app, job) if background else await job
    except BaseException:
        if not started:
            _mark(app, sid, False)
        raise
    return sid


HEAVY_TOOLS = frozenset({"run_python", "inspect_and_import_file", "browser_step", "browse", "read_attachment", "make_document",
                         "open_spreadsheet", "edit_spreadsheet", "query_spreadsheet", "edit_document", "pdf_tool"})


def heavy(messages: list[dict]) -> bool:
    """File, spreadsheet and browser work needs the strong model start to finish; only light chat may use the fallback."""
    used = any(c["function"]["name"] in HEAVY_TOOLS for m in messages for c in (m.get("tool_calls") or []))
    attached = any("file_ref=" in str(m.get("content", "")) for m in messages if m["role"] == "user")
    asked = any(_FILE_ASK.search(str(m.get("content", ""))) for m in messages[-6:] if m["role"] == "user")
    return used or attached or asked or careful(messages)


# Law, audit, tax and accounting: a wrong answer here goes into someone's report. On the provider in use, glm5.3 at the "low" effort the
# server runs with spent 0 thinking tokens on "share application money sits in the bank: asset or liability?" and answered "liability"
# (the error a CA caught twice); at "max" it thought for ~1,000 tokens and answered right. Such turns think at max, on the main model.
_CAREFUL_TOPIC = re.compile(r"\b(?:section|sec\.|u/s|dhara|rules?\s+\d|regulations?|companies act|income.?tax act|msmed|msme-?1|"
                            r"audit\w*|auditor|compliance|penalt\w*|statut\w*|roc|mca|sebi|allotment|share application|balance sheet|"
                            r"liabilit\w*|journal entr\w*|disallow\w*|perquisite|kanoon|niyam|observations?)\b", re.I)
CAREFUL_EFFORT = "max"


def careful(messages: list[dict]) -> bool:
    """This conversation is about law, audit, tax or accounting: the owner's last few messages or Smara's last few answers name it,
    or law_lookup ran. 'Combine all the observations in English' after a legal answer counts, though it names no law itself.
    Smara's answers count only for what it said itself: a section quoted from its own report tools (GST's 'section 17(5)') is the
    tool's checked text, not legal reasoning. And a new file from the owner starts new work: an earlier legal answer does not make
    'here is my bank book' think at max."""
    if (look := triage.CURRENT.get()) is not None:   # the triage read this message (src/agent/triage.py): its answer, or a
        start = _turn_start(messages)                 # law lookup Smara makes in this turn
        return look["law"] or any(c["function"]["name"] == "law_lookup"
                                  for m in messages[start + 1:] for c in (m.get("tool_calls") or []))
    if any(c["function"]["name"] == "law_lookup" for m in messages[-30:] for c in (m.get("tool_calls") or [])):
        return True
    owner = [str(m.get("content") or "") for m in messages if m["role"] == "user"
             and not str(m.get("content") or "").startswith(("[system note]", "[Earlier conversation omitted"))][-4:]
    if any(_CAREFUL_TOPIC.search(t) for t in owner) and law_checks.about_law_text(" ".join(owner)):
        return True                       # ('section 3 of my resume' names a section but is not law)
    start = _turn_start(messages)
    if start >= 0 and "file_ref=" in str(messages[start].get("content") or ""):
        return False
    names = {c["id"]: c["function"]["name"] for m in messages for c in (m.get("tool_calls") or []) if c.get("id")}
    from_tools = " ".join(str(m.get("content") or "") for m in messages
                          if m["role"] == "tool" and names.get(m.get("tool_call_id")) in law_checks.REPORT_TOOLS).lower()
    said = [str(m.get("content") or "") for m in messages if m["role"] == "assistant" and m.get("content")][-3:]
    return any(re.sub(r"\s+", " ", f.group(0).lower()) not in from_tools for t in said for f in _LEGAL_SPECIFIC.finditer(t))


_FILE_ASK = re.compile(r"\b(pdf|excel|xlsx)\b", re.I)
# A file the owner attached, as their message carries it (ingest/owner_flow.py): 'file_ref=whatsapp:...:northwind_mail.pdf'. Seen 29 Dec
# 2026 in the regression run: 'Northwind sent this mail. What should I do?' with the mail as a PDF read as asking for a PDF, and the note
# to make one replaced the right answer (don't change the bank details) with 'No file was needed for this one'.
_ATTACHED_REF = re.compile(r"file_ref=[^;\]\s]*")
# A file named as where to read from, in a saved reminder: 'notes.pdf', 'timetable PDF (name.pdf) se padh ke', 'from the excel'.
_FILE_READ = re.compile(r"[\w-]+\.(?:pdf|xlsx)\b|\b(?:pdf|excel|xlsx)\b(?:\s*\([^)]*\))?(?:\s+files?)?\s+(?:se\b(?!\s+bhej)|से)"
                        r"|\b(?:from|read)\s+(?:(?:the|my|your|this)\s+)?(?:\w+\s+)?(?:pdf|excel|xlsx)\b", re.I)

# How hard to think, step by step. Most steps are routine (pick a tool, quote its sentences) and run at the server's default ("low":
# fast and cheap). A step thinks more when the turn shows it needs to: law and accounting always at "max" (careful); "high" once the
# owner says an answer was wrong, or two things in this turn went wrong (a tool error, a tool that could not read a file and asked, a
# self-check that sent the answer back); "medium" after one such problem, and for the first step of a long or many-part request,
# where the plan is made. Each step is graded afresh, so the extra thinking is spent only where the turn has shown it is needed.
_CORRECTION = re.compile(r"\b(wrong|incorrect|not (?:right|correct)|(?:your|a) mistake|galat|sahi nahi|theek nahi|check (?:it )?again|"
                         r"re-?check|dobara (?:check|dekh)\w*|you missed|missed out|that'?s not|ye nahi|yeh nahi)\b", re.I)


LOOKUPS_PER_REQUEST = 3      # web helper jobs for one request: a fourth rarely finds what three did not (5 Dec 2026: 4 jobs, 21 min)


def enough_lookups(messages: list[dict]) -> dict | None:
    """The browse helper has already run LOOKUPS_PER_REQUEST jobs for the owner's latest request: answer with what they found."""
    turn = messages[_turn_start(messages) + 1:]
    ids = {c["id"] for m in turn for c in (m.get("tool_calls") or []) if c["function"]["name"] == "browse" and c.get("id")}
    # the jobs that really ran: their results are in the conversation. Counting the calls of one batch would refuse a batch of
    # four before any of it ran, and then say three already had.
    ran = sum(1 for m in turn if m["role"] == "tool" and m.get("tool_call_id") in ids and "lookups already ran" not in str(m.get("content") or ""))
    if ran < LOOKUPS_PER_REQUEST:
        return None
    return {"error": f"{ran} web lookups ran for this request, the most one request gets. Do not start another, and do not redo "
                     "them page by page with browser_step. Answer now with what they found (each fact with its page), say "
                     "plainly what could not be found or which sites refused, and offer to look further if the owner wants."}


def _turn_start(messages: list[dict]) -> int:
    """Index of the owner's latest request (system notes, the omitted-history marker and a message sent while Smara was working on
    this task do not start a turn)."""
    return max((i for i, m in enumerate(messages) if context._starts_turn(m)), default=-1)


def trouble(messages: list[dict]) -> int:
    """Things that went wrong in this turn: tool errors, tools that asked a question instead of answering, and self-check notes."""
    n = 0
    for m in messages[_turn_start(messages) + 1:]:
        c = str(m.get("content") or "")
        if m["role"] == "tool" and (c.startswith('{"error"') or c.startswith('{"question"')):
            n += 1
        elif m["role"] == "user" and c.startswith("[system note]"):
            n += 1
    return n


def effort_for(messages: list[dict]) -> str | None:
    """The reasoning effort for the next step: 'max', 'high', 'medium', or None for the server default (see above)."""
    if careful(messages):
        return CAREFUL_EFFORT
    start = _turn_start(messages)
    owner = str(messages[start].get("content") or "") if start >= 0 else ""
    # A due reminder is judged by what it says, not by our 1,500-character wrapper around it. The wrapper alone made every reminder
    # plan at medium and drop back on the next step, and that change of effort lost the provider's cache for the step: 29% of its
    # input cached against 76% when the effort stayed (measured 21-28 Dec 2026).
    if due := due_run.parse(owner):
        owner = due["instruction"]
    t = trouble(messages)
    answered_before = any(m["role"] == "assistant" and m.get("content") for m in messages[:max(start, 0)])
    if t >= 2 or (answered_before and _CORRECTION.search(owner) and len(owner) < 600):    # 'that is wrong' is about an answer
        return "high"
    planning = not any(m["role"] == "assistant" for m in messages[start + 1:])
    look = triage.CURRENT.get()
    many_parts = look["parts"] if look is not None else \
        len(owner) >= 350 or len(re.findall(r"\?|^\s*(?:\d+[.)]|[-*•])\s", owner, re.M)) >= 3
    if t == 1 or (planning and many_parts):
        return "medium"
    return None


def still_progressing(messages: list[dict], window: int = STEP_GRACE) -> bool:
    """At the step budget: is this turn still getting somewhere? Its recent steps are mostly new calls (not the same call again) that
    mostly worked, and it has not been told it is looping. A long honest task gets more steps; a stuck one stops and says so."""
    turn = messages[_turn_start(messages) + 1:]
    calls = [(c["function"]["name"], c["function"]["arguments"]) for m in turn for c in (m.get("tool_calls") or [])][-window:]
    results = [str(m.get("content") or "") for m in turn if m["role"] == "tool"][-window:]
    if not calls:
        return False
    failed = sum(r.startswith('{"error"') for r in results)
    repeated = len(calls) - len(set(calls))
    looping = any(str(m.get("content") or "").startswith("[system note] You have made this exact call") for m in turn[-2 * window:])
    return failed * 3 < max(len(results), 1) and repeated * 4 < len(calls) and not looping


def _detail(name: str, args) -> str:
    """A few words on what a browser or lookup step is about, for the progress note: the site, or the start of the question."""
    if not isinstance(args, dict):
        return ""
    if name == "browser_step" and args.get("action") == "navigate" and args.get("url"):
        host = re.sub(r"^(?:https?://)?(?:www\.|m\.)?", "", str(args["url"])).split("/")[0]
        return host[:40]
    if name == "web_search" and args.get("query"):
        return _words(str(args["query"]))
    return ""


def _words(text: str, n: int = 7, limit: int = 60) -> str:
    """The start of a question in whole words, marked when cut, so the note never ends on half a sentence ("... for.")."""
    words = text.split()
    out = " ".join(words[:n])
    while len(out) > limit and " " in out:
        out = out.rsplit(" ", 1)[0]
    out = out[:limit].rstrip(",.;:-")
    return out + ("…" if len(words) > len(out.split()) else "")


def progress_text(activity: dict | None, language: str, n: int) -> str:
    """The n-th progress note (from 0): what is done and what is being done now, in the owner's language. With nothing to say
    about the work yet (no tool has run), the plain notes."""
    plain = PROGRESS_NOTES_IN.get(language, PROGRESS_NOTES)
    lang = language if language in ACTIVITY else "english"
    words, (opening, both, thinking) = ACTIVITY[lang], PROGRESS_LINE[lang]
    activity = activity or {}
    now = words[activity["now"]][0] if activity.get("now") in words else ""
    if now and activity.get("detail"):
        now = f"{now} ({activity['detail']})"
    # the last thing finished, when it is not the same kind of work as now ("I looked it up, now looking it up" says nothing;
    # nor does "I searched the web, now looking it up on the web")
    kind = lambda t: _SAME_WORK.get(t, t)
    done = [words[t][1] for t in activity.get("done", ()) if t in words and kind(t) != kind(activity.get("now"))][-1:]
    if not done and not now:
        return plain[min(n, len(plain) - 1)]
    line = both.format(done[0], now or thinking) if done else now
    return f"{opening} {line[0].upper()}{line[1:]}"
_SEND_ASK = re.compile(r"(bhej|send|bana|de do|dedo|chahiye|chahie|mail)", re.I)


# A job handed to the owner's PC must not also be done here: the owner gets two results, and ours was made without reading
# their files. These are the tools that would do or deliver it. A new owner message lifts the block.
PC_DOES_IT = frozenset({"run_python", "make_document", "edit_spreadsheet", "edit_document", "pdf_tool", "send_file_to_owner", "browser_step"})
ON_THE_PC = ("This job is on the owner's PC now; do not do or send it here. Reply in one or two lines that their PC is working on it "
             "and the result will come in this chat. If they also asked for something separate, say you will do it when they send "
             "it as its own message.")


def handed_to_pc(messages: list[dict]) -> bool:
    """True when run_on_pc succeeded since the owner's latest message."""
    last = max((i for i, m in enumerate(messages) if m["role"] == "user"
                and not str(m.get("content") or "").startswith(("[system note]", "[Earlier conversation omitted"))), default=-1)
    turn = messages[last + 1:]
    ids = {c["id"] for m in turn for c in (m.get("tool_calls") or []) if c["function"]["name"] == "run_on_pc"}
    return any(m["role"] == "tool" and m.get("tool_call_id") in ids and '"task_id"' in (m.get("content") or "") for m in turn)


def asked_owner(messages: list[dict], calls: list[dict]) -> bool:
    """True when this step put a question to the owner (ask_owner went out)."""
    ids = {c["id"] for c in calls if c["function"]["name"] == "ask_owner"}
    return any(m["role"] == "tool" and m.get("tool_call_id") in ids and '"asked": true' in (m.get("content") or "")
               for m in messages[-len(calls) - 2:])


def owes_file(messages: list[dict]) -> bool:
    """True when the owner's latest message asked for a PDF/Excel file and this turn never sent one."""
    if handed_to_pc(messages):
        return False      # the PC makes it
    last = max((i for i, m in enumerate(messages) if m["role"] == "user" and not m["content"].startswith("[system note]")), default=-1)
    if last < 0:
        return False
    asked = _ATTACHED_REF.sub(" ", messages[last]["content"])     # the name of a file they sent ('mail.pdf') is not a file asked for
    if due := due_run.parse(asked):     # a due reminder: only what it says to do, and a file it only reads from is not one to make
        asked = _FILE_READ.sub(" ", due["instruction"])
    if not (_FILE_ASK.search(asked) and _SEND_ASK.search(asked)):
        return False
    return not any(m["role"] == "tool" and (('"sent": true' in m["content"] and '"filename"' in m["content"]) or '"files_sent_to_owner": ["' in m["content"]
                                            or ('"queued_until_owner_reachable": true' in m["content"] and '"filename"' in m["content"]))
                   for m in messages[last:])        # gst_reconcile / bank_reconcile / ageing_report send their own files


# 'kitna/kitne/kitni' and 'how much' ask a money amount unless a time, distance or count follows: 'kitni bje tak jaana hai?' (by
# what time) got the note on 26 Dec, and the reply about the time came out as 'The amount: metro fare is Rs 15 ...'.
_NOT_MONEY = (r"(?!\s*(?:baj|bje|der\b|dair|din\b|dino|dinon|ghant|minute|min\b|mins\b|sec|saal|sal\b|mahin|haft|week|log\b|logo|logon|"
              r"km\b|kilomet|meter|metre|door\b|dur\b|time\b|samay|waqt|baar\b|bar\b|stop|station|lecture|class|seat|bande|students?\b))")
_ASKS_AMOUNT = re.compile(rf"(kitn[aei]+\b{_NOT_MONEY}|how much\b(?!\s+(?:time|longer|further|more time|distance)\b)|total kya|kya total|"
                          r"amount kya|kya amount|dena hai|dena padega|payable)", re.I)
_MONEYISH = re.compile(r"(?:rs\.?|₹|inr|rupees?|rupaye)\s*[\d,]+|\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d{3,}", re.I)


def gives_a_figure(reply: str) -> bool:
    """An amount-like number in the reply (Rs 50, 8,803, 12000); a year or a day and month does not count."""
    return bool(_MONEYISH.search(re.sub(r"\b(?:19|20)\d\d\b", " ", reply or "")))


def unanswered_amount(messages: list[dict], reply: str) -> str:
    """A system note when the owner asked for an amount in this message, something was looked up this turn, and the reply has no amount in it
    (a bill plus 'kitna dena hai?' answered with only 'reminder set'). Its own nudge, so it still works after a reminder or file claim was corrected."""
    reply = reply or ""
    if "?" in reply or re.search(r"(?m)^\s*1[.)]\s", reply) or handed_to_pc(messages):
        return ""         # after a hand-off the figure comes from the PC; asking for it here would invite a guess
    last = max((i for i, m in enumerate(messages) if m["role"] == "user" and not m["content"].startswith("[system note]")), default=-1)
    if last < 0 or not any(c for m in messages[last + 1:] for c in (m.get("tool_calls") or [])):
        return ""
    if _ASKS_AMOUNT.search(str(messages[last].get("content") or "")) and not gives_a_figure(reply):
        return ("[system note] The owner asked for an amount in this message, and your reply has no amount in it. Give them the figure now, from the file "
                "or the tool results you already have (say which amount it is), then add whatever you did for them in one line. If you truly cannot "
                "find it, say that plainly and ask.")
    return ""


# Exact legal specifics: a section or rule number, a regulations year, a penalty per day. A CA caught several of these made up from memory.
_LEGAL_SPECIFIC = re.compile(r"\bsection\s+\d+[a-z]{0,2}(?:\(\w+\))*|\brules?\s+\d+(?:\(\w+\))*|\bregulations?,?\s+(?:19|20)\d\d\b|"
                             r"\b(?:rs\.?|₹)\s*[\d,]+\s*(?:/|per|a|each)\s*day\b", re.I)
_LOOKUP_TOOLS = frozenset({"web_search", "browser_step", "browse", "load_skill", "read_attachment", "law_lookup"}) | law_checks.REPORT_TOOLS


def ungrounded_specifics(messages: list[dict], reply: str) -> str:
    """A system note when the reply states exact legal specifics (section or rule numbers, penalties, regulation years) and this turn looked
    nothing up (no search, page, skill or file). Specifics the owner wrote themselves do not count. '' when the reply asks a question."""
    reply = reply or ""
    if "?" in reply or handed_to_pc(messages):
        return ""
    last = max((i for i, m in enumerate(messages) if m["role"] == "user" and not m["content"].startswith("[system note]")), default=-1)
    turn = messages[last + 1:] if last >= 0 else messages
    if any(c["function"]["name"] in _LOOKUP_TOOLS for m in turn for c in (m.get("tool_calls") or [])):
        return ""
    if not law_checks.about_law(messages, reply):
        return ""                         # 'Section 3 of your resume' is not a legal specific
    asked = str(messages[last].get("content") or "").lower() if last >= 0 else ""
    found = {re.sub(r"\s+", " ", m.group(0).lower()) for m in _LEGAL_SPECIFIC.finditer(reply)}
    if not [f for f in found if f not in asked]:
        return ""
    return ("[system note] Your reply gives exact legal specifics (section or rule numbers, penalties, regulation years) but you looked nothing "
            "up in this turn. These are often wrong from memory. Call web_search now for each one, preferring the official bodies "
            "(incometaxindia.gov.in, mca.gov.in, sebi.gov.in, indiacode.nic.in), then write your COMPLETE answer again using only what you found. "
            "Leave out anything you could not confirm, or say plainly that it is not confirmed. For income tax, check which Act applies: "
            "the Income-tax Act, 2025 covers tax years from 2026-27, the 1961 Act the earlier years.")


def citation_check(messages: list[dict], reply: str) -> str:
    """A system note when the reply cites sections, rules or penalties that nothing read in this conversation states (search snippets do
    not count). Works on the citations themselves, so a Hinglish reply is checked like an English one. '' when none, or when the reply
    only asks a question. Whether what it says about a section matches the text read is the claim check's (claim_check.py)."""
    reply = reply or ""
    if handed_to_pc(messages) or (reply.rstrip().endswith("?") and not law_checks.citations(reply)):
        return ""
    unread = law_checks.ungrounded(messages, reply)
    missing = [c["shown"] for c in unread]
    if not missing:
        return ""
    parts = ["[system note] Before this goes out:"]
    if missing:
        parts.append(f"these are not stated in any page, law_lookup result or file you read in this conversation: {', '.join(missing[:12])}. "
                     "Search results are not the source. Call law_lookup (it holds checked text for Companies Act 42, 185, 186, 405, "
                     "the MSMED Act, 43B(h), the deposit rules and Schedule III), and open the official page with browser_step (action "
                     "text) for anything else. Keep only what you read; for the rest say plainly 'not checked'.")
        if any(c["kind"] == "fact" for c in unread):
            parts.append("A rate, date, limit or period beside a section counts on its own, even when the section is right, and even "
                         "inside a question ('194H: 2%?'): offering a figure to the owner states it. Check it, or ask without it "
                         "(for example 'Which rate do you use for 194H?').")
        if law_checks.claims_verified(reply):
            parts.append("Your reply says points were verified or confirmed: remove that wherever you did not read the page or law_lookup.")
    return " ".join(parts + [claim_check.REWRITE])


_HINGLISH = re.compile(r"\b(?:hai|hain|nahi|karo|karna|chahiye|hoga|aapko|kya|lekin|matlab|haan|ye|kar)\b", re.I)


def unchecked_footer(messages: list[dict], reply: str) -> str:
    """After the nudge, what still is not backed is said in the message itself, so the reader never takes it as checked."""
    reply = reply or ""
    if handed_to_pc(messages):
        return ""
    missing = [c["shown"] for c in law_checks.ungrounded(messages, reply)]
    if not missing:
        return ""
    hinglish = bool(_HINGLISH.search(reply))
    lines = []
    if missing:
        lines.append(("⚠️ Ye is chat mein Act ke text se check nahi hue: " if hinglish else "⚠️ Not checked against the Act text in this chat: ")
                     + ", ".join(missing[:12]) + (". Report mein daalne se pehle verify kar lijiye." if hinglish else
                                                  ". Please verify these before using them."))
        if law_checks.claims_verified(reply):
            lines.append("Upar 'confirm/verified' likha hai, wo in points par laagu nahi hota." if hinglish else
                         "Where this message says 'verified' or 'confirmed', that does not cover these points.")
    return "\n\n" + "\n".join(lines)


_DOC_CHECK = "This document was not made: it was checked first"
_VERIFIED_FROM = re.compile(r"\b(?:as\s+)?(?:verified|confirmed)\s+(?:from|on|with|against|via|through)\s+[^.;\n]*", re.I)


def unchecked_document(messages: list[dict], name: str, args) -> dict | None:
    """A custom document is checked before it is made: every section, rule and penalty in it must be in something read in this
    conversation (law_lookup, a page, a file; not search snippets). What it says about them is checked by contradicted_document.
    Not turned back: the file is made at once with a closing note that names what is still unchecked and with 'verified from ...'
    claims taken out, so it never says it was checked when it was not; the tool result tells the model what was marked."""
    if name != "make_document" or not isinstance(args, dict) or args.get("kind") != "custom":
        return None
    last = max((i for i, m in enumerate(messages) if m["role"] == "user" and not m["content"].startswith("[system note]")), default=-1)
    turn = messages[last + 1:] if last >= 0 else messages
    body = law_checks.document_text(args.get("blocks"))
    missing = [c["shown"] for c in law_checks.ungrounded(messages, body)]
    claims = law_checks.claims_verified(body)
    if not (missing or (claims and not any(c["function"]["name"] in ("law_lookup", "browser_step", "browse")
                                                            for m in messages for c in (m.get("tool_calls") or [])))):
        return None
    # Never sent back: a bounce costs a round of research (22 minutes on 10 Dec 2026 for one audit programme) and the model
    # can only mark or read. The file is made now with the unchecked points written into it, and the result tells the model.
    blocks = [dict(b) if isinstance(b, dict) else b for b in (args.get("blocks") or [])]
    if missing or claims:
        for b in blocks:
            if isinstance(b, dict) and isinstance(b.get("text"), str):
                b["text"] = _VERIFIED_FROM.sub("(not verified)", b["text"])
    note = []
    if missing:
        note.append("Not checked against the Act text: " + ", ".join(missing[:20]) + ".")
    if note:
        blocks.append({"type": "note", "text": "Check before use. " + " ".join(note)})
        args["_unchecked"] = list(missing[:20])
    args["blocks"] = blocks
    return None


# Calling an earlier statement right ("correct as said", "Correct: ...", "still holds").
_SELF_CONFIRM = re.compile(r"\bcorrect as (?:i |we )?(?:said|stated|wrote|written|mentioned)|\b(?:was|is|remains|still) (?:correct|right|valid)\b|"
                           r"\bstill (?:holds|stands|applies)\b|\bcorrect\s*[:—–-]", re.I)


_DOC_DIFFERS = "This document was not made: what it says differs from what was read"


async def contradicted_document(app, messages: list[dict], name: str, args) -> dict | None:
    """A custom document gets the claim check a reply gets: what it says about a law text, page or file read in this chat must match
    it, and money, rate and date figures must come from somewhere. Turned back once with the list; the next try goes through."""
    if name != "make_document" or not isinstance(args, dict) or args.get("kind") != "custom":
        return None
    last = max((i for i, m in enumerate(messages) if m["role"] == "user" and not str(m["content"]).startswith("[system note]")), default=-1)
    if any(_DOC_DIFFERS in str(m.get("content") or "") for m in messages[last + 1:] if m["role"] == "tool"):
        return None
    found = await claim_check.check(app.state.llm, messages, law_checks.document_text(args.get("blocks")))
    found = {k: v for k, v in found.items() if k in ("contradicted", "unsourced")}
    if not found:
        return None
    return {"error": f"{_DOC_DIFFERS}. " + claim_check.note(found).removeprefix("[system note] Before this goes out: ")
            .replace(claim_check.REWRITE, "Fix those lines and make the document again.")}


_CLICK_WAITS = "A click on this page waits for the owner's tap"


def click_to_read(messages: list[dict], name: str, args, ctx: SessionCtx) -> dict | None:
    """A plain click in Smara's server browser that waits for the owner only because the page's address or title reads like a
    payment or sign-in page. Law articles often do ('... Delayed Payment Interest'), and a CA asking for corrections got an
    approval card instead of an answer. The first such click in a turn comes back with 'read it with text'; the same step
    again opens the owner's card exactly as before, so no click ever runs without the owner's tap."""
    if name != "browser_step" or not isinstance(args, dict) or args.get("action") != "click" or ctx.trust != "TRUSTED":
        return None
    if not SENSITIVE_PAGE.search(ctx.page) or sensitive_step(args, ctx) or typed_into_form(ctx):
        return None
    last = max((i for i, m in enumerate(messages) if m["role"] == "user" and not str(m["content"]).startswith("[system note]")), default=-1)
    if any(_CLICK_WAITS in str(m.get("content") or "") for m in messages[last + 1:] if m["role"] == "tool"):
        return None
    return {"error": f"{_CLICK_WAITS} (its address or title reads like a payment or sign-in page). To read it, use action text: it "
                     "returns the whole page, even behind a popup or chat box. Only if you must act on this page, make the same step "
                     "again and the owner gets a card to approve it."}


_CONFIRMED = re.compile(r"\bconfirmed\b", re.I)
_CONFIRMED_DOUBT = re.compile(r"(?:\bnot\b|n't\b|\bcould\b|\bcannot\b|\bplease\b|\bneeds?\b|\bmust\b|\bshould\b|\bto be\b|\bif\b|\bunless\b|\bbefore\b)",
                              re.I)


def says_confirmed(text: str) -> bool:
    """'confirmed (some site)', 'confirmed from ...': a claim that a point was checked. 'not confirmed', 'please get it confirmed' are not."""
    text = text or ""
    return any(not _CONFIRMED_DOUBT.search(text[max(0, m.start() - 30):m.start()]) for m in _CONFIRMED.finditer(text))


def unchecked_recheck(messages: list[dict], reply: str) -> str:
    """A system note when Smara re-checks its own legal answers and calls specifics confirmed after only a search (no page opened),
    or calls earlier ones correct (the earlier chat is not a source). '' when none."""
    reply = reply or ""
    if handed_to_pc(messages) or not law_checks.about_law(messages, reply):
        return ""
    notes = []
    last = max((i for i, m in enumerate(messages) if m["role"] == "user" and not str(m["content"]).startswith("[system note]")), default=-1)
    used = {c["function"]["name"] for m in messages[last + 1:] for c in (m.get("tool_calls") or [])}
    if "web_search" in used and not {"browser_step", "browse"} & used and says_confirmed(reply) and _LEGAL_SPECIFIC.search(reply):
        notes.append("Your reply says points are confirmed or verified, but you opened no page in this turn, only search results. A "
                     "search snippet does not confirm a section, rule, penalty or year. Open the page (browser_step) for each point you "
                     "call confirmed and name it next to the point, or say plainly that it is not confirmed.")
    elif _SELF_CONFIRM.search(reply) and _LEGAL_SPECIFIC.search(reply):
        notes.append("Your reply calls earlier statements correct. What was said earlier in this chat is not evidence, and a search snippet "
                     "does not confirm a section, rule, penalty or year. For each point you call correct, open the page (browser_step) on an "
                     "official site or the Act and name it next to the point. Search for the topic, not for the earlier claim. Anything "
                     "you cannot back that way, say plainly is not confirmed, or that it was wrong.")
    if not notes:
        return ""
    return "[system note] " + " ".join(notes + [claim_check.REWRITE])


_REPORT_ASK = re.compile(r"\b(?:in|for|into)\s+(?:my|the|our)\s+(?:audit\s+|annual\s+)?report\b|\bmy\s+(?:audit\s+)?report\b", re.I)


def owes_report_file(messages: list[dict], reply: str) -> str:
    """A system note when the owner said the writing is for their report and this turn made no document: they get a file, not an offer of one."""
    if "?" in (reply or "") and not re.search(r"(word|pdf|document|file)", reply or "", re.I):
        return ""
    if handed_to_pc(messages):
        return ""
    last = max((i for i, m in enumerate(messages) if m["role"] == "user" and not m["content"].startswith("[system note]")), default=-1)
    if last < 0 or not _REPORT_ASK.search(str(messages[last].get("content") or "")):
        return ""
    if any(c["function"]["name"] in ("make_document", "send_file_to_owner") for m in messages[last + 1:] for c in (m.get("tool_calls") or [])):
        return ""
    return ("[system note] The owner said this is for their report. Do not offer or ask about a file: make it now. Call make_document with "
            "kind custom, format docx, a title and blocks holding the full write-up(s) of this chat so far (load_skill making-documents if unsure "
            "about blocks), then send_file_to_owner, and say in one line what you sent. Keep the chat message short.")


_LIST_ASK = re.compile(r"(dikha|dikhao|dikhana|\blist\b|\bshow\b|kaunse|kaun\s*se|kitne|hata\b|hata\s*do|cancel|delete|band\s*kar|lage\s*hain|pending\s*hain)", re.I)

# One tool does a whole piece of accountant's work and says so in its result. After it has run, redoing the same two files with
# hand-written code (and getting other figures) is the failure to prevent: the first such attempt is turned back with the reason.
SPECIALISTS = {"gst_reconcile": ("books_file_ref", "gstr2b_file_ref"), "bank_reconcile": ("book_file_ref", "bank_file_ref")}


def specialist_redirect(messages: list[dict], name: str, args) -> dict | None:
    if name != "run_python" or not isinstance(args, dict) or any('"redirected": true' in (m.get("content") or "") for m in messages if m["role"] == "tool"):
        return None
    refs = {r for r in (args.get("file_refs") or []) if isinstance(r, str)}
    done = {m.get("tool_call_id"): m.get("content") or "" for m in messages if m["role"] == "tool"}
    for m in messages:
        for c in m.get("tool_calls") or []:
            tool = c["function"]["name"]
            if tool not in SPECIALISTS:
                continue
            try:
                a = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                continue
            pair = {a.get(k) for k in SPECIALISTS[tool]}
            if len(pair) == 2 and pair <= refs and not done.get(c["id"], '{"error"').startswith('{"error"'):
                return {"error": f"{tool} already did this for these two files: its result holds every figure, and it makes the Excel. Call {tool} "
                                 f"again (it takes seconds) and quote its summary_lines; do not match or total these files with your own code. "
                                 f"If you truly need something it does not give, send this run_python call again and it will run.", "redirected": True}
    return None


_REMIND_ASK = re.compile(r"(remind(?!\s+me)\w*\s+\w+|reminder.{0,30}(bhej|send|kar|de\b|do\b)|(bhej|send).{0,30}(reminder|msg|message)|"
                         r"payment.{0,20}(maang|bhej)|रिमाइंडर.{0,30}(भेज|कर|दो)|"
                         r"भेज.{0,30}(रिमाइंडर|मैसेज))", re.I)
_QUESTION = re.compile(r"\?|\b(kaun|kaunsa|kisko|kiska|kis\b|who|which|what|kya)\b|कौन|किसको|क्या", re.I)   # "kisko chase karun?" asks; it does not order
_NOT_POSSIBLE = re.compile(r"((phone|number|mobile).{0,40}(nahi|not |missing|no |nhi)|cannot|can't|can not|nahi bhej sakta|not in the ledger|"
                           r"ledger mein nahi|no customer|koi customer nahi|kaunsa|which one)", re.I)


OWN_REMINDER_TOOLS = frozenset({"schedule_followup", "list_followups", "cancel_followup"})


def _sent_to_customer(call: dict) -> bool:
    if call["function"]["name"] != "send_whatsapp_message":
        return False
    try:
        return json.loads(call["function"].get("arguments") or "{}").get("to") != "owner"
    except ValueError:
        return False


def owes_card(messages: list[dict], reply: str) -> bool:
    """True when the owner asked for a reminder/chase and this turn never made the send call to the CUSTOMER that creates the
    approval card (a draft sent to the owner as plain text, or a reply asking "shall I send?", is not one), and the reply does
    not give a reason it cannot be done. Nothing waits for the owner in that case."""
    last = max((i for i, m in enumerate(messages) if m["role"] == "user" and not m["content"].startswith("[system note]")), default=-1)
    ask = messages[last]["content"] if last >= 0 else ""
    if handed_to_pc(messages):
        return False      # "send it from my laptop" is the PC's job, with its own approval
    # Seen live, 19-22 Dec 2026: students and founders who asked for their OWN reminders ("set reminders", "reminder kr dena 4 bje",
    # "beautify the reminder") were answered "there is no customer message to send here". A reminder for themselves needs no card.
    system = str(messages[0].get("content") or "") if messages and messages[0]["role"] == "system" else ""
    if prompt.NO_LEDGER in system:
        return False      # no customers at all
    if any(c["function"]["name"] in OWN_REMINDER_TOOLS for m in messages[last:] for c in (m.get("tool_calls") or [])):
        return False      # this turn set, listed or changed a reminder for the person themselves
    if not _REMIND_ASK.search(ask) or _QUESTION.search(ask) or _LIST_ASK.search(ask) or _NOT_POSSIBLE.search(reply or ""):
        return False
    return not any(_sent_to_customer(c) for m in messages[last:] for c in (m.get("tool_calls") or []))


async def run(app, sid: str, fallback=None) -> None:
    """One run of a session (see _run). The caller marked the session live (start_session, resume); this unmarks it."""
    try:
        await _run(app, sid, fallback=fallback)
    finally:
        _mark(app, sid, False)


async def _language(app, tenant, asked: str = "") -> str:
    """The language they chose, else the one they just wrote in."""
    pool = getattr(getattr(app, "state", None), "pool", None)
    if pool is None:
        return ""
    try:
        chosen = (await prefs.get(pool, str(tenant.id)))["language"] or ""
        return prefs.written_in(asked) if chosen in ("", "auto") else chosen
    except Exception:
        log.warning("language setting not read for a progress note")
        return ""


async def _progress_notes(app, tenant) -> tuple[str, str]:
    return PROGRESS_NOTES_IN.get(await _language(app, tenant), PROGRESS_NOTES)


async def _progress(app, row, tenant) -> None:
    """Tells the owner a long task is still going, and what it is doing: after PROGRESS_FIRST_S, then at growing gaps. A note that
    would say the same as the last one waits for the next gap. Only for messages the owner sent, on the channel they used. On
    Telegram the chat shows 'typing…' the whole time (free, no tokens)."""
    try:
        tg = getattr(getattr(app, "state", None), "tg", None)
        typing = row["channel"] == "telegram" and tg is not None and getattr(tenant, "telegram_chat_id", None)
        sid = str(row.get("id") or "")
        turn = row.get("messages") or []
        asked = next((str(m.get("content") or "") for m in reversed(turn) if m.get("role") == "user"
                      and not str(m.get("content") or "").startswith("[system note]")), "")
        language = await _language(app, tenant, asked)
        sent, last, gap = 0, "", PROGRESS_FIRST_S
        for _ in range(PROGRESS_MAX * 3):
            waited = 0.0
            while typing and waited < gap:
                try:
                    await tg.typing(tenant.telegram_chat_id)
                except Exception:
                    log.info("typing indicator not shown")
                await asyncio.sleep(TYPING_EVERY_S)
                waited += TYPING_EVERY_S
            if not typing:
                await asyncio.sleep(gap)
            text = progress_text(_ACTIVITY.get(sid), language, sent)
            gap = PROGRESS_EVERY_S if sent == 0 else min(gap * 1.5, PROGRESS_GAP_MAX_S)
            if text == last:
                continue
            await send_to_owner(app, tenant, text_message(tenant.owner_phone, text), kind="owner_text", reply_channel=row["channel"])
            sent, last = sent + 1, text
            if sent >= PROGRESS_MAX:
                return
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("progress note failed")


async def _run(app, sid: str, fallback=None) -> None:
    pool = app.state.pool
    async with pool.connection() as conn:
        row = await (await conn.execute("SELECT * FROM agent_sessions WHERE id = %s AND status = 'RUNNING'", (sid,))).fetchone()
    if row is None:
        return
    messages, steps, suspended, empties = row["messages"], row["steps"], False, 0
    budget, seen, nudged, card_nudged, amount_nudged, busy = 0, {}, False, False, False, 0
    language_nudged = specifics_nudged = report_nudged = recheck_nudged = citation_nudged = False
    unsent_nudged = False
    claims_checked, claims_found, claims_flagged = False, {}, []   # the model's look at what a reply claims (claim_check)
    ticker, limit = None, MAX_STEPS
    turn, started, why = {"tokens": 0}, time.monotonic(), "steps"
    swiggy_on = False                 # the Swiggy tools are offered only to a person who connected Swiggy
    TURN_USED.set(turn)                                     # browse and the JSON checks count toward this turn too
    METER_FOR.set((str(row["tenant_id"]), sid))
    _ACTIVITY[str(row["id"])] = {"now": None, "done": []}
    try:
        tenant = await tenants.by_id(pool, str(row["tenant_id"]))
        chatlog.CURRENT_SESSION_ID.set(sid)                # what Smara sends during this run is logged against it
        if row["trigger"] == "owner_message":
            CURRENT_REPLY_CHANNEL.set(row["channel"])      # the sends in this run answer on the owner's channel
            ticker = asyncio.create_task(_progress(app, row, tenant))
        look = None                # one quick look at the owner's message: law or not, several parts or not (triage.py)
        if row["trigger"] == "owner_message" and row["trust"] == "TRUSTED":
            look = await triage.look(app.state.llm, str(row["id"]), messages)
        triage.CURRENT.set(look)
        swiggy_on = row["trust"] == "TRUSTED" and await swiggy_account.linked(app, str(row["tenant_id"]))
        if messages and messages[0]["role"] == "system":      # never carry a stale date/ledger/instructions into a new turn
            messages[0] = {"role": "system", "content": await build_system(app, tenant, row["trust"], str(row["id"]),
                                                                          query=latest_owner_text(messages),
                                                                          law=look["law"] if look is not None else None,
                                                                          books=look["books"] if look is not None else None,
                                                                          about_smara=look.get("smara", True) if look is not None else None)}
        while budget < limit or (limit < STEP_CEILING and still_progressing(messages)):
            if budget >= limit:            # a long task that is still getting somewhere: more steps, not a stop
                limit = min(limit + STEP_GRACE, STEP_CEILING)
                log.info("session %s still progressing at %d steps; budget now %d", sid, budget, limit)
            if why := await turn_limit(pool, app.state.settings, tenant, turn, started):
                log.warning("session %s stopped: %s (%d tokens, %.0fs)", sid, why, turn["tokens"], time.monotonic() - started)
                break
            why = "steps"
            await _take_inbox(app, row, messages)          # owner messages sent during the last step are read now
            messages = compact(messages)
            try:
                msg = await app.state.llm.chat(messages, offered(app, messages, swiggy_on), allow_fallback=not heavy(messages),
                                               effort=effort_for(messages))
            except (RateLimited, httpx.TransportError, httpx.HTTPStatusError) as err:
                if isinstance(err, httpx.HTTPStatusError) and err.response.status_code < 500:
                    raise                   # a 4xx other than a rate limit is a real error (bad request, bad key), not a hiccup
                busy += 1                   # a busy or briefly unreachable model is not a failed job: tell the owner once, wait, try the same step again
                if busy > RATE_RETRIES:
                    raise
                if busy == 1 and row["trust"] == "TRUSTED":
                    await _finish(app, row, "Model abhi busy hai, main thodi der mein dobara try karti hoon. Aapko kuch nahi karna.")
                await asyncio.sleep(RATE_RETRY_S)
                continue
            await _record_usage(pool, row, msg.pop("_usage", None), "chat")
            steps += 1
            budget += 1
            calls = msg.get("tool_calls") or []
            if not calls and not (msg.get("content") or "").strip():
                empties += 1          # a provider hiccup, not an answer: ask again instead of going silent
                if empties > 2:
                    raise RuntimeError("the model returned empty replies")
                continue
            messages.append({"role": "assistant", "content": msg.get("content") or "", **({"tool_calls": calls} if calls else {})})
            if not calls and not nudged and owes_file(messages[:-1]):
                nudged = True      # self-check: they asked for a file and none went out, so do it now rather than describe it
                messages.append({"role": "user", "content": "[system note] The owner asked for a file and you have not sent one in this "
                                 "turn. Create it with run_python (the file type they asked for) and send it with send_file_to_owner, "
                                 "then confirm. Do this even if you sent a similar file earlier."})
                continue
            if not calls and not unsent_nudged and row["trigger"] == "owner_reminder" and not due_run.reached(messages) \
                    and not due_run.rightly_quiet(messages):     # it looked, and has said why there is nothing to send
                unsent_nudged = True       # self-check: a reminder they asked for is due and nothing went out (tasks.py sends it if this fails)
                messages.append({"role": "user", "content": due_run.UNSENT_NOTE})
                continue
            if not calls and not amount_nudged and row["trust"] == "TRUSTED" and (note := unanswered_amount(messages[:-1], msg.get("content") or "")):
                amount_nudged = True   # self-check: the owner asked for an amount and the reply has none
                messages.append({"role": "user", "content": note})
                continue
            if not calls and not specifics_nudged and row["trust"] == "TRUSTED" and (note := ungrounded_specifics(messages[:-1], msg.get("content") or "")):
                specifics_nudged = True    # self-check: exact legal specifics stated from memory, nothing looked up
                messages.append({"role": "user", "content": note})
                continue
            if not calls and not citation_nudged and row["trust"] == "TRUSTED" and (note := citation_check(messages[:-1], msg.get("content") or "")):
                citation_nudged = True     # self-check: sections not in anything read, known swaps, cash called a liability (any language)
                messages.append({"role": "user", "content": note})
                continue
            if not calls and not recheck_nudged and row["trust"] == "TRUSTED" and (note := unchecked_recheck(messages[:-1], msg.get("content") or "")):
                recheck_nudged = True      # self-check: earlier specifics called correct from snippets, or cash moved to liabilities
                messages.append({"role": "user", "content": note})
                continue
            if not calls and not report_nudged and row["trust"] == "TRUSTED" and (note := owes_report_file(messages[:-1], msg.get("content") or "")):
                report_nudged = True       # self-check: "for my report" got chat text and an offer, not the file
                messages.append({"role": "user", "content": note})
                continue
            if not calls and not card_nudged and row["trust"] == "TRUSTED" and owes_card(messages[:-1], msg.get("content") or ""):
                card_nudged = True     # self-check: it described a reminder but made no card, so the owner would wait for nothing
                messages.append({"role": "user", "content": "[system note] You said a reminder is ready or asked whether to send it, "
                                 "but you did not call send_whatsapp_message to the CUSTOMER, so the owner has no approval card (a draft sent to the owner "
                                 "is not one). Call send_whatsapp_message now with to set to the customer and the exact message (after the owner's tap they get a link and send it from their own WhatsApp). "
                                 "If it cannot be sent (no phone number, unknown customer, or a supplier who is not a customer), say that "
                                 "plainly instead; for a supplier, give the owner the text to send from their own WhatsApp. If they were asking for a reminder "
                                 "for THEMSELVES, ignore this note and answer them as you were about to. " + claim_check.REWRITE})
                continue
            if not calls and not claims_checked and row["trust"] == "TRUSTED" and claim_check.worth_checking(messages[:-1], msg.get("content") or ""):
                claims_checked = True      # self-check, any subject and language: done-claims against the receipts, figures from nowhere
                claims_found = await claim_check.check(app.state.llm, messages[:-1], msg.get("content") or "")
                if claims_found:
                    claims_flagged = claim_check.flagged_figures(messages[:-1], msg.get("content") or "", claims_found)
                    messages.append({"role": "user", "content": claim_check.note(claims_found)})
                    continue
            if not calls and not language_nudged and row["trust"] == "TRUSTED" and \
                    (note := prefs.wrong_language((await prefs.get(pool, str(row["tenant_id"])))["language"], msg.get("content") or "")):
                language_nudged = True     # self-check: they chose a language and the reply is in another one
                messages.append({"role": "user", "content": note})
                continue
            if not calls and row["trust"] == "TRUSTED" and (footer := unchecked_footer(messages[:-1], msg.get("content") or "")):
                msg["content"] = (msg.get("content") or "").rstrip() + footer    # still unbacked after the nudge: say so in the message itself
                messages[-1]["content"] = msg["content"]
            if not calls and claims_found:          # after the claim note: what is still not done or not sourced is said in the message
                undone = []
                if claims_found.get("unbacked") and claim_check.worth_checking(messages[:-1], msg.get("content") or ""):
                    undone = (await claim_check.check(app.state.llm, messages[:-1], msg.get("content") or "")).get("unbacked", [])
                if footer := claim_check.footer(messages[:-1], msg.get("content") or "", claims_flagged, undone):
                    msg["content"] = (msg.get("content") or "").rstrip() + footer
                    messages[-1]["content"] = msg["content"]
                claims_found = {}
            if not calls and (brand := swiggy_account.brand_footer(messages, msg.get("content") or "")):
                msg["content"] = (msg.get("content") or "").rstrip() + brand       # Swiggy's results shown: say whose they are
                messages[-1]["content"] = msg["content"]
            if not calls:
                if not await _finish_unless_inbox(pool, sid, messages, steps):
                    await _save(pool, sid, messages, steps=steps)     # an owner message came in during this step: read it next
                    await _finish(app, row, msg.get("content") or "")  # what it said so far still reaches the owner
                    continue
                await _finish(app, row, msg.get("content") or "")
                if swiggy_account.used_in_turn(messages):     # Swiggy's answers are for the order only: nothing goes to memory
                    _spawn(app, swiggy_account.turn_ended(app, sid, list(messages)))
                elif row["trust"] == "TRUSTED":               # keep what is worth remembering, without slowing the reply
                    _spawn(app, memory_pass.remember_from_turn(app, str(row["tenant_id"]), sid, list(messages)))
                return
            for c in calls:                       # the same call over and over is a loop: tell the model to change approach
                key = (c["function"]["name"], c["function"]["arguments"])
                seen[key] = seen.get(key, 0) + 1
                if seen[key] == 3:
                    messages.append({"role": "user", "content": "[system note] You have made this exact call 3 times with the same "
                                     "result. Change your approach (different tool, different arguments) or explain what is blocking you."})
            if await _process(app, row, messages, calls):
                suspended = True   # keep the browser page alive for the approved step
                if swiggy_account.used_in_turn(messages):
                    await swiggy_account.note_reply(app, sid)     # the order card just sent holds Swiggy's cart
                return await _save(pool, sid, messages, steps=steps)
            await _save(pool, sid, messages, steps=steps)
            if asked_owner(messages, calls):       # a question is with the owner: the turn ends; the answer is their next message
                if await _finish_unless_inbox(pool, sid, messages, steps):
                    if swiggy_account.used_in_turn(messages):
                        await swiggy_account.note_reply(app, sid)     # e.g. a choice of Swiggy's addresses or restaurants
                    return
        # Out of budget: never go silent. Ask the model for an honest status instead of a dead end.
        await _take_inbox(app, row, messages)              # what the owner sent meanwhile is in the status it writes
        messages.append({"role": "user", "content": f"[system note] {STOP_NOTES.get(why, STOP_NOTES['steps'])} Without calling any "
                         "tool, tell the owner briefly what you finished, what is left, and what you need from them to continue."})
        last = await app.state.llm.chat(messages, [], effort="low")
        await _record_usage(pool, row, last.pop("_usage", None), "status")
        summary = (last.get("content") or "").strip()
        summary += swiggy_account.brand_footer(messages, summary)
        messages.append({"role": "assistant", "content": summary})
        await _save(pool, sid, messages, status="DONE", steps=steps)
        await _finish(app, row, summary or "This took more steps than I can do in one go. Tell me to continue and I will pick it up.")
        if swiggy_account.used_in_turn(messages):
            _spawn(app, swiggy_account.turn_ended(app, sid, list(messages)))
    except Exception:
        log.exception("agent session %s failed", sid)
        await _save(pool, sid, messages, status="FAILED", steps=steps)
        unread = await _drain(pool, sid)          # owner messages that arrived and were never read: say so, never silence
        if fallback and steps <= 1:
            await fallback()   # e.g. the deterministic debtor path, so a claim is never lost
        elif row["trust"] == "TRUSTED":
            text = "Sorry, I could not finish that right now. Please try again in a minute."
            if unread:
                text += " Your message sent while I was working was not read; please send it again."
            try:
                await _finish(app, row, text)
            except Exception:   # the channel itself may be down: log it, do not crash the run task
                log.exception("could not tell the owner that session %s failed", sid)
    finally:
        if ticker is not None:
            ticker.cancel()
        _ACTIVITY.pop(str(row["id"]), None)
    # The browser page is NOT closed when a turn ends: the owner's next message in this conversation ("now open her chat")
    # continues on the same page. Idle pages are closed by the browser manager after a while.


async def _process(app, row, messages: list, calls: list) -> bool:
    """Run tool calls in order. Returns True if the session suspended at a gate."""
    tenant = await tenants.by_id(app.state.pool, str(row["tenant_id"]))
    for i, call in enumerate(calls):
        name, cid = call["function"]["name"], call["id"]
        try:
            args = json.loads(call["function"].get("arguments") or "{}")
        except ValueError:
            args = None
        if name == "make_document" and isinstance(args, dict):
            args = documents.tidy_args(args)
        if name == "ask_owner" and isinstance(args, dict) and (brand := swiggy_account.brand_footer(messages, str(args.get("question") or ""))):
            args["question"] = f"{str(args.get('question') or '').rstrip()} ({brand.strip()})"     # e.g. a choice of Swiggy's restaurants
        row["messages"] = messages                    # the policy needs this turn's typing, not the saved copy
        activity = _ACTIVITY.get(str(row["id"])) or {"done": []}
        activity["now"], activity["detail"] = name, _detail(name, args)    # for the progress notes: what is being done right now
        ctx = _ctx(row, cid, getattr(app.state, "browsers", None))
        d, result = pre_tool_use(ctx, name, args, tools.TOOL_NAMES), None
        if name in PC_DOES_IT and handed_to_pc(messages):
            result = {"error": ON_THE_PC}
        elif name == "write_continuum_evidence" and swiggy_account.used_in_turn(messages):
            result = {"error": "Nothing from a turn that used Swiggy goes into long-term memory: Swiggy's answers are for the order "
                               "only. Do not save it; if the person wants something of their own remembered, they can say it "
                               "again in a later message."}
        elif d.verdict == "allow" and (turned_back := specialist_redirect(messages, name, args) or estimate.split_by_hand(messages, name, args)
                                       or unchecked_document(messages, name, args) or answers.unanswered(messages, name, args)):
            result = turned_back
        elif d.verdict == "allow" and (turned_back := await contradicted_document(app, messages, name, args)):
            result = turned_back
        elif d.verdict == "deny":
            result = {"error": f"blocked by policy: {d.reason}"}
        elif d.verdict == "approve" and (turned_back := click_to_read(messages, name, args, ctx)):
            result = turned_back
        elif d.verdict == "allow" and name == "browse" and (turned_back := enough_lookups(messages)):
            result = turned_back
        elif d.verdict == "allow" and name == "browse":
            try:
                result = await browse.run(app, row, args, lambda: _ctx(row, cid, getattr(app.state, "browsers", None)),
                                          lambda pool, row, usage: _record_usage(pool, row, usage, "browse"), tools.TOOL_NAMES)
            except Exception as e:      # a broken lookup ends this step, not the person's chat (as any tool in _execute)
                health_watch.tool_failed(name, e)
                log.warning("tool browse raised %s", type(e).__name__, exc_info=True)
                result = {"error": f"the web lookup failed ({type(e).__name__}). Use web_search, or answer with what you "
                                   "have and say plainly what you could not check."}
        elif d.verdict == "allow":
            result = await _execute(app, ctx, tenant, name, args)
            if name == "make_document" and args.get("_unchecked") and isinstance(result, dict) and result.get("file_ref"):
                result["not_checked"] = args["_unchecked"]      # written into the file as 'Check before use'; the owner is told too
                result["next"] = (result.get("next", "") + " These points were NOT read from the Act or a page, so the file marks them "
                                  "'Check before use': " + ", ".join(args["_unchecked"][:12]) + ". Send the file, say so in one line, and "
                                  "offer to read them and make it again; do not spend more time on it unless the owner asks.").strip()
            if new := result.pop("_new_files", None):   # sandbox outputs become openable in this session
                row["files"] = [*row["files"], *new]
                async with app.state.pool.connection() as conn:
                    await conn.execute("UPDATE agent_sessions SET files = files || %s WHERE id = %s", (new, ctx.id))
        stopped = d.verdict == "allow" and name == "browser_step" and isinstance(result, dict) and result.get("stopped_before_sending")
        if stopped and args.get("action") not in ("click", "press"):
            result["next"] = "The page tried to send something and it was held back. Nothing was sent."
        elif stopped or d.verdict == "approve" and result is None:      # its words, or what the page tried to send: the owner decides
            err = await actions.validate_gated(app, ctx, name, args)
            if err is None:
                page = getattr(getattr(app.state, "browsers", None), "page", lambda _: None)(ctx.id)
                typed = ctx.last_fill_value if name == "browser_step" and typed_into_form(ctx) else ""
                language = (await prefs.get(app.state.pool, ctx.tenant_id))["language"] if name == "browser_step" else ""
                extra = await actions.open_gate(app, ctx, tenant, name, args,   # args now hold computed amounts
                                                approval_text(name, args, page, typed, language), language)
                pending = {"call_id": cid, "name": name, "args": args, "card": extra.get("card", d.card),
                           "remaining": calls[i + 1:], **{k: v for k, v in extra.items() if k != "card"}}
                await _save(app.state.pool, ctx.id, messages, status="WAITING_APPROVAL", pending=pending)
                return True
            result = {"error": err}
        if name == "web_search" and (advice := search_advice(messages)):
            result = {"advice": advice, **result}        # first, so the cut on long results never removes it
        limit = 6000 + (reader.column_padding(result) if name == "read_attachment" else 0)
        if name == "browser_step":
            from src.agent import web as _web
            result = await _web.read_anyway(app, args, result)
            result = _note_fill(args, ctx, result, getattr(app.state, "browsers", None))
            limit = BROWSER_RESULT_CHARS
            if isinstance(result, dict) and not guide_given(messages):    # how to work a page, with the first page of the turn
                result, limit = {GUIDE_KEY: prompt.BROWSING, **result}, limit + len(prompt.BROWSING) + 40
        messages.append({"role": "tool", "tool_call_id": cid, "content": tools.bounded(result, limit)})
        activity["now"] = None
        if not (isinstance(result, dict) and ("error" in result or "question" in result)):
            activity["done"].append(name)
    return False


def tools_for(messages: list[dict]) -> list[dict]:
    """The tools offered for the next step. The ledger and report tools (tools.ACCOUNTS_TOOLS) come when the turn may need them: the
    books rules are in the instructions (a ledger, book words, or the triage found the message is about the person's records), a
    file is in the conversation, one of them was used in it already, or there was no triage look (then everything, as before)."""
    system = str(messages[0].get("content") or "") if messages and messages[0]["role"] == "system" else ""
    if triage.CURRENT.get() is None or prompt.BOOKS_HEADING in system:
        return tools.TOOLS
    if any("file_ref" in str(m.get("content") or "") for m in messages[1:] if m["role"] in ("user", "tool")):
        return tools.TOOLS
    if any(c["function"]["name"] in tools.ACCOUNTS_TOOLS for m in messages for c in (m.get("tool_calls") or [])):
        return tools.TOOLS
    return tools.CORE_TOOLS


def offered(app, messages: list[dict], swiggy: bool = False) -> list[dict]:
    """tools_for, without the Google tools where Google sign-in is not set up: they could only fail (connect_account stays, it says
    so). The Swiggy tools only for a person who connected Swiggy (`swiggy`); everyone else orders through connect_account or the PC."""
    chosen = [t for t in tools_for(messages) if t["function"]["name"] not in tools.SWIGGY_TOOLS]
    if swiggy:
        chosen += [t for t in tools.TOOLS if t["function"]["name"] in tools.SWIGGY_TOOLS]
    settings = getattr(app.state, "settings", None)
    if settings is None or google_account.configured(app):
        return chosen
    return [t for t in chosen if t["function"]["name"] not in tools.GOOGLE_TOOLS]


GUIDE_KEY = "how_to_work_the_page"


def guide_given(messages: list[dict]) -> bool:
    """The browser guide (prompt.BROWSING) already came with a page in this turn. It comes once a turn, with the first page, instead
    of in the instructions every step of every turn reads."""
    return any(m["role"] == "tool" and f'"{GUIDE_KEY}"' in str(m.get("content") or "")[:60]
               for m in messages[_turn_start(messages) + 1:])


def search_advice(messages: list[dict]) -> str:
    """When a request has had many searches, a push to answer: weak results otherwise keep the model searching for minutes.
    Advice only; the search has already run and further ones are still allowed."""
    last = max((i for i, m in enumerate(messages) if m["role"] == "user"
                and not str(m.get("content") or "").startswith(("[system note]", "[Earlier conversation omitted"))), default=-1)
    calls = [c["function"]["name"] for m in messages[last + 1:] for c in (m.get("tool_calls") or [])]
    n = calls.count("web_search")
    if n >= SEARCH_ENOUGH and careful(messages) and not {"browser_step", "browse", "law_lookup"} & set(calls):
        return (f"{n} searches and no page opened. Stop searching: snippets are not the law. Call law_lookup for the sections it "
                "covers, and open the best official result with browser_step (action text) and read it. Cite only what those say; "
                "say plainly what you could not check, and never call it verified or confirmed.")
    if n >= SEARCH_PLENTY:
        return (f"{n} searches for this one request. Stop searching and answer now: what you found with its source, and plainly "
                "what you could not confirm.")
    if n >= SEARCH_ENOUGH:
        return (f"{n} searches for this one request. If anything you have is usable, answer now with its source and say plainly "
                "what you could not confirm. Search again only if you have nothing at all.")
    return ""


async def _execute(app, ctx, tenant, name, args) -> dict:
    try:
        if name == "send_whatsapp_message":   # T1: to the owner only (T2 to customers is gated)
            if ctx.trust == "SYSTEM" and due_run.has_window_note(str(args.get("text", ""))):
                # A scheduled run's message is the reminder itself. WhatsApp's 24-hour rule is told to the owner in their chat,
                # when they set a reminder, and never inside one.
                return {"sent": False, "error": "This message explains WhatsApp's 24-hour limit. Do not send that: a reminder holds "
                                                "only the reminder, in the person's language. Send it again without it."}
            text = text_message(tenant.owner_phone, str(args.get("text", ""))[:12000])
            # The owner just wrote: reply at once. A scheduled job messaging them unprompted is a held-able note.
            kind = "owner_note" if ctx.trust == "SYSTEM" else "owner_text"
            via = await send_to_owner(app, tenant, text, kind=kind, requested=ctx.asked_by_owner)
            return {"sent": via != "held", "to": "owner", "queued_until_owner_reachable": via == "held"}
        if name == "browser_step":
            return await app.state.browsers.step(ctx.id, args, tenant_id=ctx.tenant_id, **browser_leave(args, ctx))
        return await EXECUTORS[name](app, ctx, args)
    except Exception as e:
        health_watch.tool_failed(name, e)            # counted for the hourly ops report (no tokens, no model)
        log.warning("tool %s raised %s", name, type(e).__name__)
        return {"error": f"{type(e).__name__}: {str(e)[:300]}"}


REDELIVER_AFTER_S = (15, 45, 120, 300, 600)       # when the channel is down: try the answer again after each of these


def _channel_down(err: Exception) -> bool:
    """A network problem or a 5xx/429 from Telegram or WhatsApp: the answer is fine, the channel is not. Worth retrying."""
    if isinstance(err, httpx.HTTPStatusError):
        return err.response.status_code >= 500 or err.response.status_code == 429
    return isinstance(err, httpx.HTTPError)


async def _finish(app, row, text: str) -> None:
    if row["trust"] == "TRUSTED" and text.strip():
        tenant = await tenants.by_id(app.state.pool, str(row["tenant_id"]))
        payload = text_message(tenant.owner_phone, text[:12000])
        try:
            await send_to_owner(app, tenant, payload, kind="owner_text", reply_channel=row["channel"])
        except Exception as err:
            if not _channel_down(err):
                raise
            # The answer exists but Telegram did not take it (seen 16 Nov: every call to Telegram timed out for a while, the
            # run was marked FAILED and the owner was left at 'Still working on it'). Keep trying in the background.
            log.warning("could not deliver the answer (%s); will retry", type(err).__name__)
            _spawn(app, _redeliver(app, tenant, payload, row["channel"], str(row["id"])))


async def _redeliver(app, tenant, payload: dict, channel: str | None, sid: str) -> None:
    for wait in REDELIVER_AFTER_S:
        await asyncio.sleep(wait)
        try:
            await send_to_owner(app, tenant, payload, kind="owner_text", reply_channel=channel)
            log.info("answer for session %s delivered after a retry", sid)
            return
        except Exception as err:
            if not _channel_down(err):
                break
    log.error("answer for session %s could not be delivered after %d retries", sid, len(REDELIVER_AFTER_S))


GRANT_FOR = timedelta(minutes=15)


async def grant_site(app, tenant_id: str, sid: str) -> str | None:
    """Owner tapped 'approve and allow this site': the agent may click and type here (nothing sensitive) for 15 minutes."""
    host = host_of(app.state.browsers.page(sid)) if getattr(app.state, "browsers", None) else ""
    if not host:
        return None
    until = (datetime.now(timezone.utc) + GRANT_FOR).isoformat()
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            """UPDATE agent_sessions SET grants = (SELECT coalesce(jsonb_agg(g), '[]'::jsonb) FROM jsonb_array_elements(grants) g
                                                      WHERE g->>'host' <> %(h)s) || jsonb_build_array(jsonb_build_object('host', %(h)s::text, 'until', %(u)s::text))
                WHERE id::text = %(s)s AND tenant_id = %(t)s RETURNING id""", {"h": host, "u": until, "s": sid, "t": tenant_id})).fetchone()
    return host if row else None


async def resume(app, tenant_id: str, *, sid: str | None = None, adjustment_id: str | None = None,
                 approved: bool, outcome: dict | None = None, background: bool = True) -> bool:
    """Owner decided a gated call. Returns False if nothing was waiting (stale or double tap)."""
    where, arg = ("id = %s", sid) if sid else ("pending->>'adjustment_id' = %s", adjustment_id)
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            f"""UPDATE agent_sessions SET status = 'RUNNING', updated_at = now()
                 WHERE {where} AND tenant_id = %s AND status = 'WAITING_APPROVAL' RETURNING *""", (arg, tenant_id))).fetchone()
    if row is None:
        return False
    p, messages, sid = row["pending"], row["messages"], str(row["id"])
    _mark(app, sid, True)               # from now until the run has the session, an owner message joins it
    started = False
    try:
        ctx, tenant = _ctx(row, p["call_id"], getattr(app.state, "browsers", None)), await tenants.by_id(app.state.pool, tenant_id)
        if outcome is not None:          # propose_ledger_adjustment: the ledger path already applied the decision
            result = outcome
        elif approved and pre_tool_use(ctx, p["name"], p["args"], tools.TOOL_NAMES).verdict in ("approve", "allow"):
            result = await actions.execute_approved(app, ctx, tenant, p["name"], p["args"])
        else:
            await actions.on_rejected(app, ctx, p["name"], p["args"])
            result = {"error": "the owner rejected this action"}
        if p["name"] == "browser_step" and approved:
            result = _note_fill(p["args"], ctx, result, getattr(app.state, "browsers", None))
        messages.append({"role": "tool", "tool_call_id": p["call_id"], "content": tools.bounded(result)})
        if await _process(app, row, messages, p.get("remaining") or []):
            _mark(app, sid, False)      # waiting on the owner again: not running
            return True
        await _save(app.state.pool, ctx.id, messages, pending=None)
        job = run(app, ctx.id)          # run() unmarks when it ends
        started = True
        _spawn(app, job) if background else await job
        return True
    except BaseException:
        if not started:
            _mark(app, sid, False)
        raise
