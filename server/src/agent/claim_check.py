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


REPLY_CHARS, ASKED_CHARS, SOURCE_CHARS = 6000, 1500, 8000
RESULT_CHARS, RESULT_TEXT, RESULT_ITEMS = 1500, 200, 8     # one of this turn's tool results, each text in it, items of a list
EARLIER_CHARS, EARLIER_TEXT = 400, 80       # what a tool that worked earlier in the chat did, and its longest short text
EARLIER_LOG_LINES, EARLIER_LOG_CHARS = 20, 200
_EARLIER_LOG_LINE = re.compile(r"^\[[^\]\n]{3,40}\] (?:Owner|You): .+$", re.M)     # chatlog.recent(), in the instructions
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


def _short(value, chars: int, items: int):
    """A value with every field kept: texts cut to chars, lists to their first items and how many more."""
    if isinstance(value, str):
        return value if len(value) <= chars else value[:chars] + "…"
    if isinstance(value, list):
        return [_short(v, chars, items) for v in value[:items]] + ([f"(+{len(value) - items} more)"] if len(value) > items else [])
    if isinstance(value, dict):
        return {k: _short(v, chars, items) for k, v in value.items()}
    return value


def _brief(content: str, limit: int, chars: int, items: int) -> str:
    """A tool result, short, with every field still in it and the shortest first: what a tool did (sent, the files sent, scheduled,
    an error) is never cut off behind the long summary of what it read. The figures are checked against the full results."""
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return (content or "")[:limit]
    if isinstance(data, dict):
        fields = [(k, _short(v, chars, items)) for k, v in data.items()]
        fields.sort(key=lambda kv: len(json.dumps(kv[1], ensure_ascii=False, default=str)))
        return json.dumps(dict(fields), ensure_ascii=False, default=str)[:limit]
    return json.dumps(_short(data, chars, items), ensure_ascii=False, default=str)[:limit]


def _done_part(value, chars: int):
    """The short facts of a value (flags, numbers, names, ids, times), or None: long texts are dropped whole, never cut."""
    if isinstance(value, str):
        return value if len(value) <= chars else None
    if isinstance(value, list):        # a list of short names (the files sent); a list with any long line is a summary: dropped
        if not value or any(isinstance(x, (dict, list)) or (isinstance(x, str) and len(x) > chars) for x in value):
            return None
        return value[:10]
    if isinstance(value, dict):
        return None
    return value


def _what_it_did(content: str) -> str:
    """What a tool that worked earlier did, for backing a reply that speaks of it: its short facts only (sent, the files sent, a
    task id, a time). What it read and summed up is left out, so a half-shown summary cannot be read as the figures."""
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return ""
    if not isinstance(data, dict):
        return ""
    kept = {k: v for k, v in ((k, _done_part(v, EARLIER_TEXT)) for k, v in data.items()) if v is not None}
    return json.dumps(kept, ensure_ascii=False, default=str)[:EARLIER_CHARS]


def earlier_chat(messages: list[dict]) -> list[str]:
    """The chat before this conversation, as the instructions show it to Smara ('[03 Dec 18:34 WhatsApp] You: [sent file: r.pdf]'):
    a new conversation knows what was sent earlier only from these lines."""
    system = str(messages[0].get("content") or "") if messages and messages[0].get("role") == "system" else ""
    return [line[:EARLIER_LOG_CHARS] for line in _EARLIER_LOG_LINE.findall(system)][-EARLIER_LOG_LINES:]


def _calls(messages: list[dict]) -> list[tuple[str, str, str]]:
    """(tool, arguments, result) for every tool call in these messages, in order."""
    results = {m.get("tool_call_id"): str(m.get("content") or "") for m in messages if m["role"] == "tool"}
    return [(c["function"]["name"], c["function"].get("arguments") or "{}", results.get(c.get("id"), "(no result)"))
            for m in messages if m["role"] == "assistant" for c in (m.get("tool_calls") or [])]


def _failed(result: str) -> bool:
    head = result[:200]
    return '"error"' in head or '"sent": false' in head


SOURCE_TOOLS = frozenset({"law_lookup", "browser_step", "browse", "read_attachment", "load_skill"})


def evidence(messages: list[dict], reply: str) -> dict:
    """What the checking model reads: the ask, this turn's receipts, the actions that worked earlier in the chat, the figures that
    appear nowhere, the pages and law text read in the chat and, on law talk, the checked law set's entries on what the reply mentions
    (to compare with what the reply says about them), and the reply."""
    last = _owner_index(messages)
    turn, before = (messages[last + 1:], messages[:last]) if last >= 0 else (messages, [])
    receipts = [{"tool": name, "arguments": args[:200], "result": _brief(result, RESULT_CHARS, RESULT_TEXT, RESULT_ITEMS)}
                for name, args, result in _calls(turn)][-15:]
    earlier = [{"tool": name, "did": _what_it_did(result)} for name, _, result in _calls(before)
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
            "receipts_this_turn": receipts, "worked_earlier_in_chat": earlier, "earlier_chat_log": earlier_chat(messages),
            "figures_not_found_in_chat": unfound_figures(messages, reply), "sources_read_in_chat": sources,
            "reply": (reply or "")[:REPLY_CHARS]}


SYSTEM = """You check a reply from Smara, an AI assistant, before it is sent to the person. You get what the person asked, the receipts (what Smara's tools really did and returned in this turn), the actions that worked earlier in this chat, figures from the reply found nowhere in the chat, pages or law text read in the chat, and the reply. The reply can be in any language.

earlier_chat_log is the chat before this conversation (Owner = the person, You = Smara); a "[sent file: name]" line there is a file Smara sent then. Files the person sends are kept by Smara by itself, so saying a file they sent is kept or saved needs no receipt. Neither does a line that only mentions something already there from before (a reminder that is already set, a booking they have, what their PC or a page reported), when they did not ask for it in this message.

Receipts are shortened (long texts and lists cut, every field kept); figures_not_found_in_chat was worked out from the full chat, so a figure missing from it IS in the chat. A figure cut from a shortened receipt is not a contradiction: flag one only where a receipt or source shows a different value for the same thing.

Return JSON {"unbacked": [...], "unsourced": [...], "contradicted": [...]}, each item {"text": "<the reply's own words, short>", "why": "<one short line>"}.

unbacked: the reply says something was done, or surely will happen ("I'll remind you at 9"), and no receipt shows it done: a reminder or follow-up set, a file, message or email sent, a post published, an application made, a sale, payment, note or rule saved or recorded, something deleted or changed, a task given to their PC. So is saying that something will stop or no longer come ('no more reminders from now', 'I have turned it off'): it needs a receipt that cancelled it or saved that rule. A receipt with an error, "sent": false, or an approval or question still waiting does not back it. An action that worked earlier in this chat (worked_earlier_in_chat, earlier_chat_log) backs the reply only when the reply speaks of it as earlier. A rule saved this turn backs a promise to follow it when its trigger comes ("from now on, whenever you send a bill, I'll remind you 2 days before"). A task started this turn (a job handed to their PC with a task_id, a reminder scheduled) backs saying it was started and what will come when it finishes ("sent to your laptop; the PDF will come here", "a Send button will come here"), but not saying its result is already done or sent. Not claims: what Smara can do, offers, the person's own steps, a plan, things said to be NOT done, how Smara read or worked something out (rows read, amounts written as text included, columns matched), and what a file or report Smara made contains: tools do that inside and receipts do not list every step.

unsourced: only from figures_not_found_in_chat, the ones the reply states as fact that the person may act on, where a wrong value costs money, legal trouble or health (a general rule counts: a tax rate or limit given while explaining is still stated as fact): a price, premium, fee, salary, tax, interest or return rate, penalty, limit, due date, dose, balance. Leave out a figure worked out from figures the person or a receipt gave, one the reply itself marks as unchecked or to be verified, or gives as an example ("about" or "approx" alone does not mark it), facts that never change (1 crore = 100 lakh, 12 months in a year; a tax rate, limit, cover or legal figure is never one of these: a budget or a rule change can move it), and figures of any other kind (specifications, sizes, measurements, counts, times, temperatures).

contradicted: what the reply says a source in sources_read_in_chat or a receipt states, where that source states it differently (a section number, a rate, a date, an amount, who it applies to, where something was sent). Only a value the source itself states, never one you work out from it; worked_earlier_in_chat and earlier_chat_log only show what was done, so never judge a figure by them. Quote both briefly in "why".

List only real problems; when unsure, leave it out. Empty lists when the reply is fine."""


async def check(llm, messages: list[dict], reply: str) -> dict:
    """The model's findings, {} when it found nothing, failed or took too long (the reply then goes out as it is)."""
    try:
        out = await asyncio.wait_for(llm.json(SYSTEM, json.dumps(evidence(messages, reply), ensure_ascii=False), purpose="claim_check"), CHECK_TIMEOUT_S)
    except Exception as err:            # a check that cannot run must never hold up or lose the answer
        STATS["skipped"] += 1
        log.warning("claim check skipped: %s", type(err).__name__)
        return {}
    STATS["checked"] += 1
    found = {}
    if isinstance(out, dict) and isinstance(out.get("unbacked"), list):      # the reminder list this chat read backs these
        out["unbacked"] = [i for i in out["unbacked"] if not (isinstance(i, dict) and on_the_list(str(i.get("text") or ""), messages))]
    for key in ("unbacked", "unsourced", "contradicted"):
        items = out.get(key) if isinstance(out, dict) else None
        items = [i for i in (items or []) if isinstance(i, dict) and str(i.get("text") or "").strip()][:8]
        if items:
            found[key] = [{"text": str(i["text"]).strip()[:200], "why": str(i.get("why") or "").strip()[:200]} for i in items]
    if found.get("unsourced"):          # held to its rule: only a figure the chat really lacks (the model sees results shortened)
        unfound = set(unfound_figures(messages, reply))
        found["unsourced"] = [i for i in found["unsourced"] if figures_in(i["text"]) & unfound]
        if not found["unsourced"]:
            del found["unsourced"]
    STATS["found"] += bool(found)
    return found


# Every note that sends a draft back ends with this. The person never saw the draft: in the trial of 5 Dec 2026 a rewrite opened with
# "Correction to one figure in my last message" about a draft that was never sent.
REWRITE = ("Then write your COMPLETE answer again, in the same language. The person has not seen this draft, so do not present the "
           "new answer as a correction of it, and never mention this note or the check.")


def _items(found: list[dict]) -> str:
    return "; ".join(f"\"{i['text']}\"" + (f" ({i['why']})" if i["why"] else "") for i in found)


def note(found: dict) -> str:
    """The system note for the model, '' when nothing was found."""
    if not found:
        return ""
    parts = ["[system note] Before this goes out:"]
    if found.get("unbacked"):
        parts.append(f"a check found no tool result showing these done: {_items(found['unbacked'])}. Look at this turn's tool "
                     "results first: if one shows it done, keep it and do NOT do it again. If none does, do it now with the right "
                     "tool, or say plainly that it was not done.")
    if found.get("unsourced"):
        parts.append(f"these figures come from nothing in this chat: {_items(found['unsourced'])}. A wrong one costs the person. Find "
                     "them (their file, or web_search and then open the official or seller's page), or leave them out, or say plainly "
                     "that they are not checked.")
    if found.get("contradicted"):
        parts.append(f"these differ from what the source says: {_items(found['contradicted'])}. Correct them from the source (a page, "
                     "file or law text in this chat; for Smara's checked law set, law_lookup shows the text).")
    return " ".join(parts + [REWRITE])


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


# Words that put an action in the past ("bhej di thi", "already sent", "this morning"): such a line speaks of an earlier send.
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_PAST = re.compile(r"\b(?:thi|tha|already|earlier|this morning|yesterday|last night|subah|pehle hi|had (?:been )?sent|was sent|"
                   r"were sent|went out|(?:from|on|since) \d{1,2} " + _MONTH + r")\b", re.I)
_SENT_LINE = re.compile(r"\] You: ")
# "Your reminder for it is set: 23 Dec, 5:30 PM", said while answering something else: a reminder from before, not a claim of this turn.
_STANDS = re.compile(r"\breminders?\b[^.!?\n]{0,60}\b(?:is|are|set|laga|lagi|there|hai)\b", re.I)
_SET_BEFORE = re.compile(r"\] You: .*(?:remind|⏰|yaad dila)", re.I)
_ASKS_REMINDER = re.compile(r"remind|yaad|alarm|याद|रिमाइंड", re.I)


_CLOCK = re.compile(r"(?<![\d:.])(\d{1,2})[:.](\d{2})(?!\d)")
LIST_SLACK_MIN = 10        # an alert "for the 2:00 lecture" is on the list at 1:55


def _minutes(text: str) -> list[int]:
    """Clock times in the text, as minutes on a 12-hour dial ('4:35 PM' and '16:35' are the same)."""
    return [(int(h) % 12) * 60 + int(m) for h, m in _CLOCK.findall(text or "") if int(h) < 24 and int(m) < 60]


def on_the_list(text: str, messages: list[dict]) -> bool:
    """Every time a flagged line names is on the reminder list Smara read in this chat (24 Dec 2026: "Not done yet: 2:00, 3:05"
    stood under alerts that were all set). Not when this message asks for a reminder at a time: that one has to be set now."""
    last = _owner_index(messages)
    asked = str(messages[last].get("content") or "") if last >= 0 else ""
    times = _minutes(text)
    if not times or (_ASKS_REMINDER.search(asked) and re.search(r"\d", asked)):
        return False
    pending: list[int] = []
    for name, _, result in _calls(messages):
        if name == "list_followups":
            try:
                pending = [t for p in json.loads(result)["pending"] for t in _minutes(str(p["run_at_ist"])[-5:])]
            except (ValueError, TypeError, KeyError):
                pending = []
        elif name == "cancel_followup":
            pending = []
    return all(any(min((t - p) % 720, (p - t) % 720) <= LIST_SLACK_MIN for p in pending) for t in times)


def said_done_earlier(text: str, messages: list[dict]) -> bool:
    """True when a flagged 'not done' line speaks of an earlier action and the earlier chat shows Smara did send things: the
    checking model sometimes misses a scheduled send (13 Dec: "Aaj ki news subah 8:30 par bhej di thi" got a "not done yet"
    warning under it, though the news had gone out at 8:32). Worse to warn wrongly in the person's own message than to stay quiet."""
    log_lines = earlier_chat(messages)
    if _PAST.search(text or "") and any(_SENT_LINE.search(line) for line in log_lines):
        return True
    last = _owner_index(messages)
    asked = str(messages[last].get("content") or "") if last >= 0 else ""
    return (bool(_STANDS.search(text or "")) and not _ASKS_REMINDER.search(asked)
            and any(_SET_BEFORE.search(line) for line in log_lines))


def footer(messages: list[dict], reply: str, flagged: list[dict], undone: list[dict]) -> str:
    """After the note, what is still unbacked is said in the message itself, in the reply's own words: figures flagged before that the
    reply still gives and nothing in the chat backs yet, and actions the second look still found not done."""
    unfound = unfound_figures(messages, reply)
    still = [i["text"] for i in flagged if any(n in unfound for n in i["figures"])]
    undone = [i for i in undone if not said_done_earlier(i["text"], messages)]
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
