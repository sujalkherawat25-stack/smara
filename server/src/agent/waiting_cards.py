"""Cards the owner has not tapped yet: a plain typed yes or no right under one answers it, and every run knows they are there.

13 Dec 2026, a real chat: the daily job hunt stopped on a card ("May I press 'Reject all Cookies' on inf.ethz.ch?"). The person
typed "Yes". That started a new conversation that knew nothing of the hunt: it pressed the button itself and asked "what should
I look for there?", while the hunt kept waiting for six more hours. 9 Dec: "don't need to ask me every time, just text there",
typed under a card, was answered as if it were about customers on WhatsApp."""
import re

from src.loop.reminders import APPROVAL_EXPIRES

YES = frozenset({"yes", "y", "yes please", "yess", "yea", "yeah", "yep", "ok", "okay", "okk", "ok do it", "do it", "go ahead",
                 "sure", "approve", "approved", "allow", "send", "send it", "haan", "haa", "ha", "han", "hn", "haan ji", "ji",
                 "ji haan", "haan karo", "kar do", "kardo", "karo", "bhej do", "bhejdo", "theek hai", "thik hai", "👍", "✅"})
NO = frozenset({"no", "n", "nope", "nah", "dont", "don't", "do not", "cancel", "stop", "reject", "deny", "nahi", "nahin", "nai",
                "na", "mat karo", "mat", "rehne do", "❌", "👎"})


def typed_answer(text: str) -> bool | None:
    """True for a plain yes, False for a plain no, None for anything else (a question, an instruction, more words)."""
    said = re.sub(r"[\s.!,]+$", "", " ".join(str(text or "").lower().replace("’", "'").split()))
    return True if said in YES else False if said in NO else None


async def card_just_asked(pool, tenant_id: str) -> str | None:
    """The run waiting on the card Smara sent last, when nothing was said in the chat between that card and the person's message
    that was just recorded (so a yes typed under it can only mean that card), and it is still waiting."""
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT role, kind, session_id, created_at FROM chat_messages WHERE tenant_id = %s
                ORDER BY created_at DESC, id DESC LIMIT 2""", (tenant_id,))).fetchall()
        if len(rows) < 2 or rows[0]["role"] != "owner" or rows[1]["kind"] != "owner_agent_card" or not rows[1]["session_id"]:
            return None
        row = await (await conn.execute(
            """SELECT id FROM agent_sessions WHERE id = %s AND tenant_id = %s AND status = 'WAITING_APPROVAL'
                  AND updated_at > now() - %s""", (rows[1]["session_id"], tenant_id, APPROVAL_EXPIRES))).fetchone()
    return str(row["id"]) if row else None


def _ago(minutes: int) -> str:
    return "just now" if minutes < 2 else f"{minutes} minutes ago" if minutes < 120 else f"{minutes // 60} hours ago"


async def note(pool, tenant_id: str) -> str:
    """For the instructions of a new run: the cards still waiting, so it neither does that step itself nor loses track of it."""
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT trigger, pending->>'card' AS card, (extract(epoch FROM now() - updated_at) / 60)::int AS mins
                 FROM agent_sessions WHERE tenant_id = %s AND status = 'WAITING_APPROVAL' AND updated_at > now() - %s
                  AND pending->>'card' IS NOT NULL ORDER BY updated_at DESC LIMIT 3""", (tenant_id, APPROVAL_EXPIRES))).fetchall()
    if not rows:
        return ""
    lines = [f"- \"{' '.join(str(r['card']).split())[:200]}\" (asked {_ago(r['mins'])}, "
             + ("in a job you ran by yourself on schedule)" if str(r["trigger"]).startswith("scheduled") else "earlier in the chat)")
             for r in rows]
    return ("\nCards waiting for the owner's tap right now (another run of yours stopped on each and goes on after the tap, "
            "with what it was doing):\n" + "\n".join(lines) +
            "\nDo not do that step yourself here: the waiting run does it after their tap. A plain yes or no typed right under "
            "a card answers it. Each outward step (sending, posting, submitting, paying) asks for their tap every time; that is "
            "how Smara works, so when they ask you to stop asking, say so in one line and that a tap or a typed yes is enough.\n")
