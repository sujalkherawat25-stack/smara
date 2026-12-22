"""One quick look at the owner's latest message before Smara starts on it.

These are decided from it:
  law    a right answer depends on what a law, tax rule, accounting rule or regulator says. Such a turn thinks at max (see
         agent_loop.CAREFUL_EFFORT) and gets the law rules in its instructions (prompt.LAW).
  parts  the message asks for several things, or a long task that needs a plan first: the first step thinks at medium.
  books  it is about their own money records: the books rules and the accounts tools join.
  smara  it asks about Smara itself: the full facts about Smara join (identity.prompt_block).

Word lists decided these before. They could not tell "section 3 of my CV" from Section 186, and a law lookup earlier in the chat
kept every later turn at max: a GST match after a legal question took 26-29 s a turn in the trial of 4-5 Dec 2026. The quick model
reads the message and the lines before it, so "yes" after a legal answer is law and "here is my bank book" after one is not.

The look runs once per owner message (kept for an hour) on the quick model, about 0.5 s. If it fails or takes too long, the word
lists decide as before: a look that cannot run never holds up or changes the answer.
"""
import asyncio
import hashlib
import json
import logging
import time
from contextvars import ContextVar

log = logging.getLogger(__name__)

# The look at the message this run is answering, set at the start of every run (agent_loop._run). None: no look (not an owner's
# message, or it failed), so the word lists decide.
CURRENT: ContextVar[dict | None] = ContextVar("triage_current", default=None)

TIMEOUT_S = 6
KEEP_S = 3600
ASKED_CHARS, BEFORE_CHARS, BEFORE_LINES = 1500, 300, 4
STATS = {"looked": 0, "law": 0, "failed": 0}
_SEEN: dict[str, tuple[float, dict]] = {}

SYSTEM = """You sort a message sent to Smara, an AI assistant in a WhatsApp or Telegram chat, before Smara works on it. You get the person's latest message and the few chat lines before it. Any language.

Return JSON {"law": true or false, "parts": true or false, "books": true or false, "smara": true or false}.

law: a right answer depends on what a law, tax rule, accounting standard, audit rule or regulator says: what a section says, tax rates and limits, due dates, penalties, how an item is shown in accounts, an auditor's observations, compliance. A follow-up counts with what it follows ("yes", "combine them in English" after a legal answer is law). False for: running Smara's own check or report on the person's file (a GST register audit, a GST 2B match, a TDS check with rates they gave, a bank reconciliation) and answers about the file itself (which column holds what, which file to use), totals, prices, dues, reminders, writing, studies, health, shopping, general chat, and "section" that is not law ("section 3 of my CV").

parts: the message asks for several separate things, or a long task that needs a plan first. False for one question or one simple task.

books: the message is about the person's own money records or business files: what customers owe them, invoices, payments, a ledger or Tally, their registers, bank books or statements, a GST, TDS, bank reconciliation or ageing report on their files. A reminder, message or event with no money owed in it is false. When unsure, true.

smara: they ask about Smara itself: who or what it is, what it can do, its app, price, privacy, commands, why a message came late, or what it keeps about them."""


def stats() -> dict:
    return dict(STATS)


def _real(m: dict) -> bool:
    c = str(m.get("content") or "")
    return m.get("role") in ("user", "assistant") and bool(c.strip()) and not c.startswith(("[system note]", "[Earlier conversation omitted"))


def what_to_read(messages: list[dict]) -> dict | None:
    """The owner's latest message and the chat lines just before it, or None when there is no message from the owner."""
    said = [m for m in messages if _real(m)]
    last = max((i for i, m in enumerate(said) if m["role"] == "user"), default=-1)
    if last < 0:
        return None
    before = [f"{'Person' if m['role'] == 'user' else 'Smara'}: {str(m['content'])[:BEFORE_CHARS]}"
              for m in said[max(0, last - BEFORE_LINES):last]]
    return {"chat_before": before, "latest_message": str(said[last]["content"])[:ASKED_CHARS]}


async def look(llm, key: str, messages: list[dict]) -> dict | None:
    """{'law': bool, 'parts': bool, 'books': bool, 'smara': bool} for the owner's latest message, or None (then the word lists decide). `key` names the
    conversation, so the same message is looked at once however many times its run resumes."""
    asked = what_to_read(messages)
    if asked is None:
        return None
    now = time.monotonic()
    k = hashlib.sha256(f"{key}\n{asked['latest_message']}".encode()).hexdigest()
    if (hit := _SEEN.get(k)) and now - hit[0] < KEEP_S:
        return hit[1]
    try:
        out = await asyncio.wait_for(llm.json(SYSTEM, json.dumps(asked, ensure_ascii=False), purpose="triage"), TIMEOUT_S)
        if not isinstance(out, dict) or not isinstance(out.get("law"), bool):
            raise ValueError("no law flag")
    except Exception as err:             # never hold up the answer: the word lists decide instead
        STATS["failed"] += 1
        log.warning("triage skipped: %s", type(err).__name__)
        return None
    found = {"law": out["law"], "parts": out.get("parts") is True, "books": out.get("books") is not False,
             "smara": out.get("smara") is not False}
    STATS["looked"] += 1
    STATS["law"] += found["law"]
    for old in [x for x, (t, _) in _SEEN.items() if now - t >= KEEP_S]:
        _SEEN.pop(old, None)
    _SEEN[k] = (now, found)
    return found
