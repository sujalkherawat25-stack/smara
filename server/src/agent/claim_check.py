"""One check of what a reply claims, for anyone and in any language: a quick model reads the reply against the receipts, what the
tools of this turn really did and returned.

Two things go wrong in a way the person pays for, whoever they are:
- something said to be done that nothing did: a reminder 'set', a file or message 'sent', a sale 'recorded', a task 'given to your PC';
- an exact figure stated as fact that nothing in the chat gave: an insurance premium, a fee, a tax or interest rate, a due date, a dose.
Phrase lists catch only the wordings someone thought of (an English "I've set a reminder" got past the Hinglish list), and the law-only
figure checks never looked at a made-up premium, though five of the people using Smara are insurance agents. This check covers any
wording and any subject. It runs on every reply but a short question (a quick model, about 2-3K tokens), and it fails open: no answer
in time, no note, and the reply goes out as it is.
"""
import asyncio
import json
import logging
import re

from src.agent import law_checks, statutes

log = logging.getLogger(__name__)

CHECK_TIMEOUT_S = 20
STATS = {"checked": 0, "found": 0, "skipped": 0}


def stats() -> dict:
    """Since this process started: replies the model looked at, how many it found something in, and how many it could not look at
    (the model failed or was too slow, so the reply went out unchecked). A high skipped share means replies go out unchecked."""
    return dict(STATS)


REPLY_CHARS, ASKED_CHARS, RESULT_CHARS, EARLIER_CHARS, SOURCE_CHARS = 6000, 1500, 600, 160, 8000
LAW_SET_ENTRIES = 3      # a reply on law gets the matching checked entries even when Smara read none: a slip needs no lookup to happen

_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
_DIGITS_ONLY = re.compile(r"(?<=\d),(?=\d)")
_UNIT_AFTER = re.compile(r"\s*(?:%|per\s*cent|lakh|lac\b|crore|cr\b|mg\b|ml\b)", re.I)
_UNIT_BEFORE = re.compile(r"(?:rs\.?|₹|inr)\s*$", re.I)


def _norm(n: str) -> str:
    """'3,06,450.37' and '306450.37' are one figure; '61,284.00' is '61284', '7.50' is '7.5'."""
    n = _DIGITS_ONLY.sub("", n).rstrip(".,")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n


def _owner_index(messages: list[dict]) -> int:
    return max((i for i, m in enumerate(messages) if m["role"] == "user"
                and not str(m.get("content") or "").startswith(("[system note]", "[Earlier conversation omitted"))), default=-1)


def figures_in(text: str) -> set[str]:
    """Every figure in the text, and each decimal also as a whole number: a reply may round Rs 3,06,450.37 to Rs 3,06,450."""
    out = set()
    for m in _NUMBER.finditer(text or ""):
        n = _norm(m.group(0))
        out.add(n)
        if "." in n:
            whole, frac = n.split(".", 1)
            out |= {whole, str(int(whole or 0) + (frac[0] >= "5"))}
    return out


def _readable(content: str) -> str:
    """Tool results are JSON with non-ASCII escaped: '₹79,900' arrives as '\\u20b979,900', which hides the figure."""
    try:
        return json.dumps(json.loads(content), ensure_ascii=False)
    except (ValueError, TypeError):
        return content


def unfound_figures(messages: list[dict], reply: str) -> list[str]:
    """Figures in the reply that appear nowhere in the chat: the instructions, the person's messages, any tool result, and Smara's
    replies before this turn (checked when they went out). Not the system notes, which quote the figures they doubt, and not this
    turn's own drafts. Years and one-digit counts are left out; a one-digit rate or amount ('5%', 'Rs 5 lakh', '2 mg') is not."""
    last = _owner_index(messages)
    seen: set[str] = set()
    for i, m in enumerate(messages):
        content = str(m.get("content") or "")
        if content.startswith("[system note]") or (m["role"] == "assistant" and i > last):
            continue
        seen |= figures_in(_readable(content) if m["role"] == "tool" else content)
    out = []
    for m in _NUMBER.finditer(reply or ""):
        n = _norm(m.group(0))
        if n in seen or n in out:
            continue
        unit = _UNIT_AFTER.match(reply, m.end()) or _UNIT_BEFORE.search(reply[max(0, m.start() - 6):m.start()])
        if (len(n.replace(".", "")) < 2 and not unit) or re.fullmatch(r"(?:19|20)\d\d", n):
            continue
        out.append(n)
    return out[:12]


def worth_checking(messages: list[dict], reply: str) -> bool:
    """Every reply is looked at except a short question, which claims nothing. No list of 'done' words decides it: such a list
    only knows the wordings someone thought of ('Posted! It's live' got past one)."""
    reply = (reply or "").strip()
    return bool(reply) and not (reply.endswith("?") and len(reply) < 200)


def _brief(content: str, limit: int) -> str:
    """A tool result, short: its plain fields first (sent, scheduled, error, question, names), lists cut to a few items."""
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return (content or "")[:limit]
    if isinstance(data, dict):
        plain = {k: v for k, v in data.items() if not isinstance(v, (dict, list))}
        rest = {k: (v[:3] if isinstance(v, list) else v) for k, v in data.items() if isinstance(v, (dict, list))}
        text = json.dumps({**plain, **rest}, ensure_ascii=False, default=str)
    else:
        text = json.dumps(data, ensure_ascii=False, default=str)
    return text[:limit]


def _calls(messages: list[dict]) -> list[tuple[str, str, str]]:
    """(tool, arguments, result) for every tool call in these messages, in order."""
    results = {m.get("tool_call_id"): str(m.get("content") or "") for m in messages if m["role"] == "tool"}
    return [(c["function"]["name"], c["function"].get("arguments") or "{}", results.get(c.get("id"), "(no result)"))
            for m in messages if m["role"] == "assistant" for c in (m.get("tool_calls") or [])]


def _failed(result: str) -> bool:
    head = result[:200]
    return '"error"' in head or '"sent": false' in head


SOURCE_TOOLS = frozenset({"law_lookup", "browser_step", "read_attachment", "load_skill"})


def evidence(messages: list[dict], reply: str) -> dict:
    """What the checking model reads: the ask, this turn's receipts, the actions that worked earlier in the chat, the figures that
    appear nowhere, the pages and law text read in the chat and, on law talk, the checked law set's entries on what the reply mentions
    (to compare with what the reply says about them), and the reply."""
    last = _owner_index(messages)
    turn, before = (messages[last + 1:], messages[:last]) if last >= 0 else (messages, [])
    receipts = [{"tool": name, "arguments": args[:200], "result": _brief(result, RESULT_CHARS)} for name, args, result in _calls(turn)][-15:]
    earlier = [{"tool": name, "result": _brief(result, EARLIER_CHARS)} for name, _, result in _calls(before)
               if not _failed(result) and name not in ("get_current_time", "react_to_message")][-15:]
    sources, room = [], SOURCE_CHARS          # this turn's reading first, then the latest before it: a swap can come a turn later
    for name, _, result in [*_calls(turn), *reversed(_calls(before))]:
        if name in SOURCE_TOOLS and not _failed(result) and room > 200:
            sources.append({"tool": name, "text": _readable(result)[:room]})
            room -= len(sources[-1]["text"])
    if law_checks.about_law_text(reply):      # talk about law, tax or accounts: the checked law set's entries on what it mentions
        for entry in statutes.find(reply)[:LAW_SET_ENTRIES]:
            if room > 200:
                sources.append({"tool": f"Smara's checked law set: {entry['title']}", "text": " | ".join(entry["lines"])[:room]})
                room -= len(sources[-1]["text"])
    return {"person_asked": str(messages[last]["content"])[:ASKED_CHARS] if last >= 0 else "",
            "receipts_this_turn": receipts, "worked_earlier_in_chat": earlier,
            "figures_not_found_in_chat": unfound_figures(messages, reply), "sources_read_in_chat": sources,
            "reply": (reply or "")[:REPLY_CHARS]}


SYSTEM = """You check a reply from Smara, an AI assistant, before it is sent to the person. You get what the person asked, the receipts (what Smara's tools really did and returned in this turn), the actions that worked earlier in this chat, figures from the reply found nowhere in the chat, pages or law text read in the chat, and the reply. The reply can be in any language.

Return JSON {"unbacked": [...], "unsourced": [...], "contradicted": [...]}, each item {"text": "<the reply's own words, short>", "why": "<one short line>"}.

unbacked: the reply says something was done, or surely will happen ("I'll remind you at 9"), and no receipt shows it done: a reminder or follow-up set, a file, message or email sent, a post published, an application made, a sale, payment, note or rule saved or recorded, something deleted or changed, a task given to their PC. A receipt with an error, "sent": false, or an approval or question still waiting does not back it. An action that worked earlier in this chat backs the reply only when the reply speaks of it as earlier. A rule saved this turn backs a promise to follow it when its trigger comes ("from now on, whenever you send a bill, I'll remind you 2 days before"). A task started this turn (a job handed to their PC with a task_id, a reminder scheduled) backs saying it was started and what will come when it finishes ("sent to your laptop; the PDF will come here", "a Send button will come here"), but not saying its result is already done or sent. Not claims: what Smara can do, offers, the person's own steps, a plan, and things said to be NOT done.

unsourced: only from figures_not_found_in_chat, the ones the reply states as fact for this person where a wrong value costs money, legal trouble or health: a price, premium, fee, salary, tax, interest or return rate, penalty, limit, due date, dose, balance. Leave out a figure worked out from figures the person or a receipt gave, one the reply itself marks as unchecked, approximate-to-verify or an example, well-known general facts, and figures of any other kind (specifications, sizes, measurements, counts, times, temperatures).

contradicted: what the reply says a source in sources_read_in_chat or a receipt states, where that source states it differently (a section number, a rate, a date, an amount, who it applies to, where something was sent). Quote both briefly in "why".

List only real problems; when unsure, leave it out. Empty lists when the reply is fine."""


async def check(llm, messages: list[dict], reply: str) -> dict:
    """The model's findings, {} when it found nothing, failed or took too long (the reply then goes out as it is)."""
    try:
        out = await asyncio.wait_for(llm.json(SYSTEM, json.dumps(evidence(messages, reply), ensure_ascii=False)), CHECK_TIMEOUT_S)
    except Exception as err:            # a check that cannot run must never hold up or lose the answer
        STATS["skipped"] += 1
        log.warning("claim check skipped: %s", type(err).__name__)
        return {}
    STATS["checked"] += 1
    found = {}
    for key in ("unbacked", "unsourced", "contradicted"):
        items = out.get(key) if isinstance(out, dict) else None
        items = [i for i in (items or []) if isinstance(i, dict) and str(i.get("text") or "").strip()][:8]
        if items:
            found[key] = [{"text": str(i["text"]).strip()[:200], "why": str(i.get("why") or "").strip()[:200]} for i in items]
    STATS["found"] += bool(found)
    return found


def _items(found: list[dict]) -> str:
    return "; ".join(f"\"{i['text']}\"" + (f" ({i['why']})" if i["why"] else "") for i in found)


def note(found: dict) -> str:
    """The system note for the model, '' when nothing was found."""
    if not found:
        return ""
    parts = ["[system note] Before this goes out:"]
    if found.get("unbacked"):
        parts.append(f"you say these were done, but nothing in this turn did them: {_items(found['unbacked'])}. Do them now with the "
                     "right tool, or say plainly that they were not done.")
    if found.get("unsourced"):
        parts.append(f"these figures come from nothing in this chat: {_items(found['unsourced'])}. A wrong one costs the person. Find "
                     "them (their file, or web_search and then open the official or seller's page), or leave them out, or say plainly "
                     "that they are not checked.")
    if found.get("contradicted"):
        parts.append(f"these differ from what the source says: {_items(found['contradicted'])}. Correct them from the source (a page, "
                     "file or law text in this chat; for Smara's checked law set, law_lookup shows the text).")
    return " ".join(parts) + " Then write your COMPLETE answer again, in the same language."


_HINGLISH = re.compile(r"\b(?:hai|hain|nahi|karo|karna|chahiye|hoga|aapko|kya|lekin|matlab|haan|ye|kar)\b", re.I)


def flagged_figures(messages: list[dict], reply: str, found: dict) -> list[dict]:
    """The unsourced findings with the figures in them that the chat really lacks, kept for the footer."""
    unfound = unfound_figures(messages, reply)
    out = []
    for i in found.get("unsourced", []):
        figures = [n for n in figures_in(i["text"]) if n in unfound]
        if figures:
            out.append({"text": i["text"], "figures": figures})
    return out


def footer(messages: list[dict], reply: str, flagged: list[dict], undone: list[dict]) -> str:
    """After the note, what is still unbacked is said in the message itself, in the reply's own words: figures flagged before that the
    reply still gives and nothing in the chat backs yet, and actions the second look still found not done."""
    unfound = unfound_figures(messages, reply)
    still = [i["text"] for i in flagged if any(n in unfound for n in i["figures"])]
    if not (still or undone):
        return ""
    hinglish = bool(_HINGLISH.search(reply or ""))
    lines = []
    if still:
        lines.append(("⚠️ Ye check nahi hua (is chat mein kisi page ya file se nahi aaya): " if hinglish else
                      "⚠️ Not checked (no page or file in this chat gives it): ") + "; ".join(still)
                     + (". Bharosa karne se pehle verify kar lijiye." if hinglish else ". Please verify before you rely on it."))
    if undone:
        lines.append(("⚠️ Ye abhi hua nahi hai: " if hinglish else "⚠️ Not done yet: ") + "; ".join(i["text"] for i in undone))
    return "\n\n" + "\n".join(lines)
