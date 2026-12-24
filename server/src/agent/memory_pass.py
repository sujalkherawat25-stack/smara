"""After the owner's turn: keep what is worth remembering for months.

The agent only writes memory when it decides to, and a small model often does not. This pass reads ONLY what the owner
typed in the turn (never customer text, file contents or web pages) and Smara's reply, asks the light model for durable
facts, and writes them to Continuum through the same outbox as every other write, so they are ordered and retried.
Writes nothing to Continuum when the agent already saved something itself this turn (see below). Best effort: it never
affects the conversation.

Each fact keeps the owner's own words next to the sentence (so a number or an address survives the model's paraphrase) and
says who pays whom. A fact about something that can change (a rule, a limit, an address, a habit) carries a topic; a new
value for the same topic replaces the old one in shop_facts (see facts.py), which is what the prompt shows as current.

The prompt lists as rules to follow only what is marked here: an instruction about Smara's work that is in the owner's
own typed words. Everything else it remembers is information. So when the agent saved something itself the pass still
runs, to keep the topic and the rule mark in shop_facts, but writes nothing more to Continuum.
"""
import hashlib
import logging
import re

from src import facts as shop_facts
from src.agent import task_facts
from src.agent.prompt import forget_standing
from src.bridge.continuum import scope_user
from src.bridge.outbox import enqueue_standalone

log = logging.getLogger(__name__)
MAX_FACTS = 5
STATS = {"runs": 0, "failed": 0, "empty": 0, "written": 0}


def stats() -> dict:
    """Since this process started: turns the pass looked at, how many the model call failed on (those facts are lost), how many
    it found nothing in, and how many facts it wrote. A high failed or empty share on money statements is worth a look."""
    return dict(STATS)
SAID_CHARS = 200
SYSTEM = (
    "You decide what a personal and work assistant should remember for months. You are given what the "
    "user wrote this turn, the assistant's reply, and the facts already on file. Output JSON "
    "{\"facts\": [{\"about\": \"shop\" or \"customer\", \"customer\": \"name exactly as the owner wrote it, or empty\", "
    "\"topic\": \"...\", \"fact\": \"...\", \"said\": \"...\", \"rule\": true or false}]}.\n"
    "Keep ONLY durable facts the owner stated: a customer's payment habits, promises, disputes or relationship; the owner's "
    "standing rules and preferences; business details (payment terms, GSTIN, bank or payment days, staff, working hours, addresses); "
    "and, for any person, where their own work and plans stand: what they are applying for, studying, building or job-hunting for, "
    "and the state of each (applied, submitted, waiting for a result on a date, merged, rejected, joined, deadline), with the "
    "dates and numbers they give. What the owner says is done or changed is the new current state even when the assistant's last "
    "answer said otherwise ('I applied to all three yesterday', 'it is merged now'): keep it, with the topic of the old state. "
    "A long text the owner pasted from elsewhere counts only for what it states about the owner's own situation.\n"
    "Money counts: keep what the owner says they owe someone, what someone owes them, a promised payment, a cheque that is "
    "coming, a settlement or a part payment or a payment already made: who, how much, by when, and in which direction. Keep it "
    "even when the assistant's reply repeats it, and even when it is a single amount.\n"
    "Do NOT keep: questions, requests to show or do something, greetings, invoices and amounts that come from a sheet or the "
    "ledger, anything only the assistant said, guesses. Never invent.\n"
    "fact: one self-contained sentence in English, about 25 words at most, naming the person or business. Keep WHO PAYS WHOM "
    "exactly: 'X ko ... dene hain' means the owner must pay X; 'X ne bola ... dega' means X will pay the owner.\n"
    "said: the owner's own words for it, copied exactly from what they wrote, 150 characters at most.\n"
    "rule: true ONLY when the owner is telling the assistant how to do its work from now on: to do or never do something, a "
    "time or limit it must keep to, a format or habit it must follow ('Friday se pehle reminder mat bhejna', 'hamesha PDF "
    "bhejo', 'never offer more than 5% discount'). false for information, even important information (an address, who does "
    "what, how a customer behaves, a promise, an amount), for what someone else asked for or said, and for anything meant "
    "for this one time only. If unsure, false. A rule always has a topic.\n"
    "A remark or complaint about one day or one message ('no lecture today', 'No lecture na', 'that alert was wrong', 'where is my "
    "reminder?') is NOT a rule and not a fact to keep: never turn it into 'do not send reminders'. A rule that stops something needs "
    "words that plainly ask to stop it from now on ('stop the lecture reminders', 'ab se mat bhejna').\n"
    "topic: for something that stays true until it changes (a reminder rule, a credit limit, a payment habit, an address, who "
    "does what) give a short snake_case label such as reminder_rule, credit_limit, payment_habit, godown_address, tally_operator. "
    "If the owner is changing or repeating something already on file, use EXACTLY the topic it has there and write fact as the "
    "new full value (for example 'changed to ...'). Leave topic empty for a one-off thing such as a promise or a dispute, which "
    "sits next to others instead of replacing them. The facts already on file are shown ONLY so you can reuse a topic: never "
    "skip a new fact because something similar is on file, and never assume the owner's message is already known. "
    "If nothing qualifies return {\"facts\": []}."
)


def _owner_text(messages: list[dict]) -> str:
    """Owner messages of the latest turn only."""
    last_user = max((i for i, m in enumerate(messages) if m["role"] == "user" and not str(m["content"]).startswith("[system note]")),
                    default=-1)
    if last_user < 0:
        return ""
    return str(messages[last_user]["content"])[:1500]


def _agent_already_saved(messages: list[dict]) -> bool:
    last_user = max((i for i, m in enumerate(messages) if m["role"] == "user" and not str(m["content"]).startswith("[system note]")),
                    default=-1)
    return any(c["function"]["name"] == "write_continuum_evidence"
               for m in messages[last_user + 1:] for c in (m.get("tool_calls") or []))


async def _party_id(pool, tenant_id: str, name: str) -> str | None:
    name = re.sub(r"\s+", " ", name).strip()
    if len(name) < 3:
        return None
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT id FROM parties WHERE tenant_id = %s AND (canonical_name ILIKE %s OR EXISTS
                 (SELECT 1 FROM unnest(aliases) a WHERE a ILIKE %s)) LIMIT 2""",
            (tenant_id, f"%{name}%", f"%{name}%"))).fetchall()
    return str(rows[0]["id"]) if len(rows) == 1 else None


async def _on_file(pool, tenant_id: str, about: str = "") -> str:
    try:
        rows = await shop_facts.topics(pool, tenant_id, about=about)
    except Exception:
        log.warning("memory pass could not read the facts on file", exc_info=True)
        return ""
    if not rows:
        return "Facts already on file: none."
    return "Facts already on file (topic | about | fact):\n" + "\n".join(
        f"{r['topic']} | {r['customer'] or 'shop'} | {r['text'][:160]}" for r in rows)


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def _set_as_rule(fact: dict, said: str, owner_said: str) -> bool:
    """The model calls it a rule AND the words it quotes really are the owner's, typed this turn."""
    quoted = _words(said)
    return fact.get("rule") is True and bool(quoted) and quoted in _words(owner_said)


async def remember_from_turn(app, tenant_id: str, session_id: str, messages: list[dict]) -> int:
    llm = getattr(app.state, "llm", None)
    ask = getattr(llm, "json", None)
    if not callable(ask) or not getattr(llm, "enabled", False):
        return 0
    saved = _agent_already_saved(messages)     # the note itself is in Continuum already: only shop_facts is left to do
    owner_said = _owner_text(messages)
    reply = next((str(m.get("content") or "") for m in reversed(messages) if m["role"] == "assistant" and not m.get("tool_calls")), "")
    if len(owner_said.strip()) < 12:
        return 0
    pool = app.state.pool
    STATS["runs"] += 1
    try:
        out = await ask(SYSTEM, f"Owner wrote:\n{owner_said}\n\nAssistant replied:\n{reply[:800]}\n\n{await _on_file(pool, tenant_id, owner_said)}")
        found = [f for f in (out.get("facts") or []) if isinstance(f, dict) and str(f.get("fact", "")).strip()][:MAX_FACTS]
    except Exception:
        STATS["failed"] += 1
        log.warning("memory pass lost this turn's facts: the model call failed", exc_info=True)
        return 0
    if not found:
        STATS["empty"] += 1
    written = 0
    for i, f in enumerate(found):
        text = re.sub(r"\s+", " ", str(f["fact"])).strip()[:300]
        said = re.sub(r"\s+", " ", str(f.get("said") or "")).strip()[:SAID_CHARS]
        topic = shop_facts.slug(f.get("topic") or "")
        about_customer = f.get("about") == "customer"
        customer = str(f.get("customer") or "").strip()
        pid = await _party_id(pool, tenant_id, customer) if about_customer else None
        scope = scope_user(tenant_id, pid or "shop")
        if about_customer and not pid and customer:
            text = f"About {customer[:60]}: {text}"        # not in the ledger: keep the name with the fact
            topic = f"{topic}_{shop_facts.slug(customer, 20)}" if topic else ""
        is_rule = _set_as_rule(f, said, owner_said)
        if is_rule and not topic:
            topic = f"rule_{hashlib.sha1(text.encode()).hexdigest()[:10]}"
        if saved and not topic:
            continue
        try:
            if topic:
                replaced: list = []
                if await shop_facts.upsert(pool, tenant_id, pid, topic, text, said, is_rule, replaced=replaced) == "updated":
                    await task_facts.refresh_tasks(app, tenant_id, replaced, text)
            if saved:
                written += 1
                continue
            await enqueue_standalone(pool, user_id=scope, source_id=f"mem_{session_id}_{i}"[:200],
                                     text=shop_facts.compose(text, said), trusted=True,
                                     metadata={"actor": "owner", "session": session_id, "via": "memory_pass", "topic": topic})
            written += 1
        except Exception:
            log.warning("memory pass could not queue a fact", exc_info=True)
    STATS["written"] += written
    if written:
        forget_standing(tenant_id)
    return written
