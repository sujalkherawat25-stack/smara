"""A reminder or follow-up that has come due: the prompt that wakes the agent, and the words the run is told apart by.

The saved words of a reminder are history by the time it is due. A run that read them as a new request ("remind me at
9 pm today") set the same reminder again for that evening and then repeated the tool's own notes inside the reminder it
sent. The prompt therefore says plainly that the time has come, and keeps the saved words in two marked blocks so the run
can be recognised later (schedule_followup refuses to queue the task that woke it, see extras.due_task_of)."""
import json
import re

LEAD = "A reminder or follow-up you saved earlier is due now."
LEGACY_LEAD = "A follow-up you scheduled has come due."   # tasks saved before this wording kept it in owner_said
DUE_TRIGGERS = ("scheduled_followup", "owner_reminder")

_SAYS = re.compile(r"What it says:\n(.*?)\n\[end of what it says\]", re.S)
_WORDS = re.compile(r"Their exact words when they asked[^\n]*:\n\"(.*?)\"\n\[end of their words\]", re.S)
# Tags Smara adds to a message it hands the model: they are ours, not the owner's words (src.agent.context, src.ingest.owner_flow)
_OUR_TAGS = re.compile(r"^\[sent while you were working\]\s*$|^\[The owner attached a file: [^\n]*\]\s*$", re.M)


def owner_text(content) -> str:
    """A message as the owner wrote it: without the tags Smara added for the model. Empty when it was only a file."""
    return "\n".join(line for line in _OUR_TAGS.sub("", str(content or "")).splitlines() if line.strip()).strip()


def build(instruction: str, owner_said: str, now_text: str) -> str:
    words = (f"Their exact words when they asked (use them for names; any time or day in them was for then, not for now):\n"
             f"\"{owner_said}\"\n[end of their words]\n") if owner_said else ""
    return (f"{LEAD} The time they asked for has now come. What is saved below is history, not a new request.\n"
            f"What it says:\n{instruction}\n[end of what it says]\n{words}"
            f"It is now {now_text}.\n"
            "Facts about them inside the saved words (a count, a title, a price, an address) were true when it was saved and may "
            "have changed since: where your notes or this chat now say something different, use the newer value, not the "
            "saved one.\n"
            "This reminder still stands: a cancelled one never gets here. A note, a saved rule or an earlier remark ('no lecture "
            "today', 'that one was wrong') may change HOW you write it, never WHETHER you send it. Only the record the reminder itself "
            "names can say it is off: when you have read it and it shows the thing is not happening now (the timetable it names has "
            f"no lecture in this slot today), send nothing and reply {NOTHING}: and what the record shows. If they plainly asked to stop "
            "exactly this reminder, do not go quiet: send one short line asking whether to switch it off.\n"
            "What to do:\n"
            "- Do it now, in this run. Do NOT call schedule_followup for it again: it is already due, and a second copy of "
            "the same thing is refused.\n"
            "- A reminder of something they have to do: send just that with send_whatsapp_message(to='owner'), one short line "
            "in their language ('call mom' becomes 'Reminder: call mom'). Never write 'remind the owner' or call them 'the "
            "owner' in a message. The message is only the reminder: no time you set, no note about WhatsApp or its 24-hour "
            "limit, nothing a tool told you to say.\n"
            "- Anything else: do what it says, and message them the outcome only if they should know.\n"
            "- If it cannot be done right now (e.g. their PC is off), tell the owner ONCE and at most retry once later; do not "
            "message them again about the same failure.")


def is_due_prompt(content) -> bool:
    return str(content or "").startswith((LEAD, LEGACY_LEAD))


def parse(content) -> dict | None:
    """The saved words inside a due prompt ({'instruction', 'owner_said'}), or None when `content` is not one of ours."""
    content = str(content or "")
    if not content.startswith(LEAD):
        return None
    says, words = _SAYS.search(content), _WORDS.search(content)
    return {"instruction": says.group(1) if says else "", "owner_said": words.group(1) if words else ""}


def saved_words(owner_said) -> str:
    """The person's own words from a saved task. A retry saved by an earlier run kept our due prompt in their place, and that
    is not theirs: the words inside a new-style one are given back, an old-style one has none to give."""
    said = str(owner_said or "")
    if said.startswith("[system note]"):      # saved before 23 Dec 2026: a check of ours, kept in place of their words
        return ""
    if not is_due_prompt(said):
        return owner_text(said)
    inner = parse(said)
    return owner_text(inner["owner_said"]) if inner else ""


def due_of(messages: list[dict]) -> dict | None:
    """The saved words of the task that started this session (its first message from the user), or None for any other session."""
    first = next((m.get("content") for m in messages if m.get("role") == "user"), None)
    return parse(first)


# The tool's own confirmation to the owner ("WhatsApp only lets Smara message you within 24 hours of your last message ...")
# belongs to a reply in their chat. It must never travel inside a reminder, in any language the model might put it in.
_HOURS = re.compile(r"\b24\s*-?\s*(?:hours?|hrs?|ghan?te|ghanta)\b|24\s*(?:घंटे|घण्टे)", re.I)
_WHATSAPP = re.compile(r"whats\s?app|व्हाट्सऐप|व्हाट्सएप|वॉट्सएप|वॉट्सऐप", re.I)
_ABOUT_US = re.compile(r"smara|last message|own message|arrive|on time|next time you|aakh?ri message|आखिरी (?:मैसेज|संदेश)|पहुंच", re.I)


def has_window_note(text: str) -> bool:
    """True for words explaining that WhatsApp carries a message only within 24 hours of the person's last one."""
    text = str(text or "")
    return bool(_HOURS.search(text) and _WHATSAPP.search(text) and _ABOUT_US.search(text))

# Seen live, Dec 2026: "No lecture na", said about one wrong alert, was remembered as a rule, and the next day's reminders were skipped in
# silence. Others were written as the run's last words, which nobody receives, and never sent. A run of a reminder the person asked
# for now has to reach them, or say why its own words call for nothing.
NOTHING = "NOTHING_TO_SEND"
UNSENT_NOTE = (
    "[system note] Nothing from this run has reached the person: what you write here is not delivered. They asked for this reminder "
    "and it still stands, so send it now with send_whatsapp_message(to='owner') (or the file they asked for), also when a note or an "
    "earlier remark made you think of skipping it. If something stopped you, send that in one line. Only when the reminder's own "
    f"words say to stay quiet in a case like today's ('only if the price falls'), or the record it names, which you read in this run, "
    f"shows the thing is not happening now, reply {NOTHING}: and the reason.")
_CONDITION = re.compile(r"\b(?:if|unless|except|only when|when it|skip|agar|warna|tabhi|jab tak|sirf jab|chhod ?kar|ho to hi)\b|अगर|तभी|सिर्फ जब|छोड़कर", re.I)
_NO_LOOK = frozenset({"list_followups", "get_current_time", "schedule_followup", "cancel_followup", "react_to_message"})


def _results(messages: list[dict]):
    names = {c.get("id"): c["function"]["name"] for m in messages if m.get("role") == "assistant" for c in (m.get("tool_calls") or [])}
    for m in messages:
        if m.get("role") == "tool":
            try:
                got = json.loads(m.get("content") or "")
            except (ValueError, TypeError):
                got = {}
            yield names.get(m.get("tool_call_id"), ""), got if isinstance(got, dict) else {}


def reached(messages: list[dict]) -> bool:
    """Whether a message or file of this run went out, or waits in the queue until WhatsApp can carry it."""
    return any(got.get("sent") is True or got.get("queued_until_owner_reachable") is True for _, got in _results(messages))


def rightly_quiet(messages: list[dict]) -> bool:
    """The run said there is nothing to send, and it could know that: the reminder names a condition, or it looked something up."""
    last = next((str(m.get("content") or "") for m in reversed(messages) if m.get("role") == "assistant"), "")
    if not last.strip().startswith(NOTHING):
        return False
    due = due_of(messages) or {}
    looked = any(name and name not in _NO_LOOK and "error" not in got for name, got in _results(messages))
    return looked or bool(_CONDITION.search(f"{due.get('instruction', '')} {due.get('owner_said', '')}"))
