"""How the owner wants Smara to answer them: language, length and a short note of their own.

Kept in Postgres (owner_prefs), not in memory notes, so the choice is read on every run without a lookup that can time out.
The owner sets it with the 'style' command and its buttons, with 'style hindi' / 'style short' / 'style note ...', or by
asking in chat (the agent's set_reply_style tool, owner conversations only). It shapes the answers to the owner; it never
changes what needs their approval and never reaches a customer.
"""
import re

LANGUAGES = {
    "auto": "the language the owner wrote in (Hinglish if they mix Hindi and English)",
    "hinglish": "Hinglish: Hindi words written in English letters, with common English business words",
    "hindi": "Hindi in Devanagari script (keep names, numbers and amounts as they are)",
    "english": "simple Indian English",
    "gujarati": "Gujarati", "marathi": "Marathi", "bengali": "Bengali", "punjabi": "Punjabi", "tamil": "Tamil",
    "telugu": "Telugu", "kannada": "Kannada", "malayalam": "Malayalam", "odia": "Odia", "urdu": "Urdu",
}
LENGTHS = {
    "short": "short: 1 or 2 lines, under 200 characters. Details only when asked",
    "normal": "normal: usually 1 to 4 short lines, under 400 characters; longer only for a list, plan, draft or detail they asked for",
    "detailed": "detailed: a full explanation with the working, still in short bullets, no walls of text",
}
ALIASES = {"hinglish": "hinglish", "roman": "hinglish", "hindi": "hindi", "हिंदी": "hindi", "हिन्दी": "hindi",
           "english": "english", "angrezi": "english", "auto": "auto", "default": "auto",
           "short": "short", "chhota": "short", "chota": "short", "brief": "short", "concise": "short",
           "normal": "normal", "medium": "normal", "detailed": "detailed", "detail": "detailed", "long": "detailed",
           "lamba": "detailed", "full": "detailed", **{k: k for k in LANGUAGES}}
NOTE_MAX = 300
ABOUT_MAX = 240
DEFAULT = {"language": "auto", "length": "normal", "note": "", "role": "", "about": "", "role_confirmed": False,
           "brief_offered": False, "suggest": True, "suggest_at": 0, "skill_offer_at": None, "skill_offers": 0}
# Who the person is. The role is what other parts read (follow-ups, the brief, the numbers by role); `about` is one line in
# their own terms ("second year BCom, preparing for CA Foundation"). `offer` is the opt-in brief Smara can offer that role once:
# it is set up as a repeating scheduled task with schedule_followup, so it is only ever sent to someone who said yes.
ROLES = {
    "student": "studying (school, college or exam preparation)",
    "job": "has a job and works for someone",
    "business": "runs a business or shop",
    "ca": "chartered accountant or accounts professional with clients",
    "insurance_agent": "insurance or investment agent with clients",
    "doctor": "doctor or other health professional",
    "job_seeker": "looking for a job",
    "freelancer": "freelancer, creator or consultant",
    "homemaker": "runs a home",
    "exploring": "just trying Smara out",
    "other": "something else (say what in `about`)",
}
BRIEFS = {
    "student": "a short study plan for the day, built from what they are preparing for and the dates they gave",
    "job": "a short list of what is on for the day, from the work and reminders they told Smara about",
    "business": "the money owed to them and bills due, from their own records",
    "ca": "the due dates this week for their clients and what is pending, from what they told Smara",
    "insurance_agent": "renewals and premiums due for their clients, from the list they gave Smara",
    "doctor": "the day's appointments and follow-ups they told Smara about",
    "job_seeker": "new openings that fit what they are looking for, looked up fresh on the web, with links",
    "freelancer": "the day's deadlines and invoices still unpaid, from what they told Smara",
}
COMMANDS = ("style", "settings", "preferences", "prefs", "reply style", "jawab style")


async def get(pool, tenant_id: str) -> dict:
    async with pool.connection() as conn:
        row = await (await conn.execute(
            """SELECT language, length, note, role, about, role_confirmed, brief_offered, suggest, suggest_at, skill_offer_at,
                      skill_offers FROM owner_prefs WHERE tenant_id = %s""",
            (tenant_id,))).fetchone()
    return dict(row) if row else dict(DEFAULT)


async def put_person(pool, tenant_id: str, *, role: str | None = None, about: str | None = None,
                     confirmed: bool | None = None, brief_offered: bool | None = None) -> dict:
    """Save who the person is. A new role that differs from the saved one starts unconfirmed unless `confirmed` says so.
    Raises ValueError on a role that is not in ROLES."""
    cur = await get(pool, tenant_id)
    if role is not None:
        role = re.sub(r"[\s-]+", "_", str(role).strip().lower())
        role = {"insurance": "insurance_agent", "lic_agent": "insurance_agent", "agent": "insurance_agent", "jobseeker": "job_seeker",
                "accountant": "ca", "chartered_accountant": "ca", "employee": "job", "service": "job", "shopkeeper": "business",
                "owner": "business", "self_employed": "freelancer"}.get(role, role)
        if role not in ROLES:
            raise ValueError(f"role must be one of: {', '.join(ROLES)}")
        if role != cur["role"]:
            cur["role_confirmed"] = False
            cur["brief_offered"] = False
        cur["role"] = role
    if about is not None:
        cur["about"] = " ".join(str(about).split())[:ABOUT_MAX]
    if confirmed is not None:
        cur["role_confirmed"] = bool(confirmed)
    if brief_offered is not None:
        cur["brief_offered"] = bool(brief_offered)
    async with pool.connection() as conn:
        await conn.execute(
            """INSERT INTO owner_prefs (tenant_id, language, length, note, role, about, role_confirmed, brief_offered)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (tenant_id) DO UPDATE SET role = EXCLUDED.role, about = EXCLUDED.about,
                     role_confirmed = EXCLUDED.role_confirmed, brief_offered = EXCLUDED.brief_offered, updated_at = now()""",
            (tenant_id, cur["language"], cur["length"], cur["note"], cur["role"], cur["about"], cur["role_confirmed"],
             cur["brief_offered"]))
    return cur


def who_line(p: dict) -> str:
    """One line for the instructions of the agent and of the follow-up writer: who this person is, or "" when unknown."""
    if not p.get("role"):
        return ""
    line = f"{ROLES[p['role']]}" + (f" ({p['about']})" if p.get("about") else "")
    return f"{line}; " + ("they agreed this is right" if p.get("role_confirmed") else "a guess from what they asked, not confirmed yet")


async def put(pool, tenant_id: str, *, language: str | None = None, length: str | None = None,
              note: str | None = None) -> dict:
    """Change the given fields; the others keep their value. Raises ValueError on a value that is not allowed."""
    cur = await get(pool, tenant_id)
    if language is not None:
        language = ALIASES.get(str(language).strip().lower(), str(language).strip().lower())
        if language not in LANGUAGES:
            raise ValueError(f"language must be one of: {', '.join(LANGUAGES)}")
        cur["language"] = language
    if length is not None:
        length = ALIASES.get(str(length).strip().lower(), str(length).strip().lower())
        if length not in LENGTHS:
            raise ValueError("length must be short, normal or detailed")
        cur["length"] = length
    if note is not None:
        cur["note"] = " ".join(str(note).split())[:NOTE_MAX]
    async with pool.connection() as conn:
        await conn.execute(
            """INSERT INTO owner_prefs (tenant_id, language, length, note) VALUES (%s, %s, %s, %s)
               ON CONFLICT (tenant_id) DO UPDATE SET language = EXCLUDED.language, length = EXCLUDED.length,
                     note = EXCLUDED.note, updated_at = now()""",
            (tenant_id, cur["language"], cur["length"], cur["note"]))
    return cur


_HINGLISH = frozenset(
    "hai hain nahi nhi kya karo karna kardo kar mera meri mere aap aapka mujhe bhejo bhej dikhao dikha kitna kitne kitni aur bhi "
    "wala wali chahiye aaj kal abhi phir kuch bahut accha acha theek thik kaise kyun kaun kab yeh woh liye saare sab sabhi batao "
    "bata likho likh raha rahi rahe hoon haan nahin gaya diya liya hoga sakta sakti matlab lekin paisa baaki banao bana lagao "
    "laga yaad dilana dila hata gaye wapas thoda zyada paas agle pichhle hafte mahine ghante din ka ki ko ab se mein isko "
    "usko iska uska hume humein humara hamara tum tumhe apna apni apne yaar jaldi chalega bhejna dena lena karu karun "
    "karein kijiye dijiye batana bataiye likhiye bhejiye samjhao samjha samjhaiye chalo haa nai wale".split())
_ENGLISH = frozenset(
    "the a an to of for my i you me is are what how can please and in on with this that it do make send give show search find "
    "write tell from at we your our will would should".split())


def plain_english(text: str) -> bool:
    """True only when a message is clearly English: Latin letters, at least two everyday English words and none of the
    everyday Hindi ones. Lines Smara adds in square brackets (attached files, shared contacts) are not the owner's words."""
    said = re.sub(r"\[[^\]]*\]", " ", text or "")
    if any(ord(ch) > 0x24F and ch.isalpha() for ch in said):
        return False
    words = set(re.findall(r"[a-z]+", said.lower()))
    return len(words & _ENGLISH) >= 2 and not words & _HINGLISH


def written_in(text: str) -> str:
    """hindi, hinglish or "" (anything else), from the words themselves: for the fixed lines the server sends without the model."""
    said = re.sub(r"\[[^\]]*\]", " ", text or "")
    if sum("\u0900" <= ch <= "\u097f" for ch in said) > 3:
        return "hindi"
    words = re.findall(r"[a-z]+", said.lower())
    return "hinglish" if len({w for w in words if w in _HINGLISH and w not in ("the", "to", "do", "me", "main", "in", "ab", "se", "din")}) >= 2 else ""


# A message that is only one of these words is the person picking a language. It is saved here, by the server: left to the
# model, the choice was often not stored, and a later message in another language changed the language of the answers.
_CHOICES = {"hindi": "hindi", "हिंदी": "hindi", "हिन्दी": "hindi", "hinglish": "hinglish", "english": "english",
            "इंग्लिश": "english", "अंग्रेज़ी": "english", "अंग्रेजी": "english"}
CHOSEN = {
    "hindi": "ठीक है, अब से मैं आपसे हिंदी में बात करूँगी। बताइए, किस काम में मदद चाहिए?",
    "hinglish": "Theek hai, ab se main aapse Hinglish mein baat karungi. Bataiye, kis kaam mein madad chahiye?",
    "english": "Sure, I'll talk with you in English from now on. What do you need help with?",
}
# For someone new, the language answer goes straight on to the welcome's second question: what they do. Smara learns how to
# help this particular person (a student, someone with a job, a business owner, someone just exploring) from the answer.
ABOUT_YOU = {
    "hindi": "ठीक है, अब से मैं आपसे हिंदी में बात करूँगी। अब अपने बारे में थोड़ा बताइए: आप क्या करते हैं (पढ़ाई, नौकरी, "
             "बिज़नेस या कुछ और), और आजकल सबसे ज़्यादा समय किस काम में जाता है? फिर मैं बताऊँगी कि कहाँ मदद कर सकती हूँ।",
    "hinglish": "Theek hai, ab se main aapse Hinglish mein baat karungi. Ab thoda apne baare mein bataiye: aap kya karte hain "
                "(padhai, job, business ya kuch aur), aur aajkal sabse zyada time kis kaam mein jaata hai? Phir main "
                "bataungi ki kahan madad kar sakti hoon.",
    "english": "Sure, I'll talk with you in English from now on. Now tell me a little about yourself: what do you do (studies, "
               "a job, a business or something else), and what takes up most of your time these days? Then I'll show you "
               "where I can help.",
}
NEW_USER_MESSAGES = 3     # fewer owner messages than this before the choice: still in the first chat, so ask about them


def bare_choice(text: str) -> str | None:
    """The language picked, when the whole message is just its name (with any bold marks, quotes or full stop)."""
    return _CHOICES.get((text or "").strip(" \t\r\n.!।*_\"'“”‘’").lower())


async def choose(pool, tenant_id: str, text: str, ref: str) -> str | None:
    """Save the language and return the one-line answer, or None when the message is not a choice. A bare name counts
    only when Smara's last message offered the languages, or nothing has been said yet: in the middle of a task
    ('which language should I translate it into?' - 'Hindi') it is an answer for the assistant."""
    lang = bare_choice(text)
    if lang is None:
        return None
    async with pool.connection() as conn:
        last = await (await conn.execute(
            """SELECT content FROM chat_messages WHERE tenant_id = %s AND role = 'smara'
                ORDER BY created_at DESC, id DESC LIMIT 1""", (tenant_id,))).fetchone()
        if last is None:
            earlier = await (await conn.execute(
                "SELECT 1 FROM chat_messages WHERE tenant_id = %s AND role = 'owner' AND ref IS DISTINCT FROM %s LIMIT 1",
                (tenant_id, ref))).fetchone()
            if earlier:
                return None
        elif not all(word in last["content"].lower() for word in ("hinglish", "english")):
            return None
        before = await (await conn.execute(
            "SELECT count(*) AS n FROM chat_messages WHERE tenant_id = %s AND role = 'owner' AND ref IS DISTINCT FROM %s",
            (tenant_id, ref))).fetchone()
    await put(pool, tenant_id, language=lang)
    return ABOUT_YOU[lang] if before["n"] < NEW_USER_MESSAGES else CHOSEN[lang]


def wrong_language(lang: str, reply: str) -> str:
    """A note telling the model to write its reply again, or "". Only for a chosen English or Hindi, and only when the
    reply is clearly in the other one: told the rule, the model still sometimes copies the language of a message.
    Quoted text is left out: a message written for someone else may be in any language."""
    own = re.sub(r'"[^"]*"|“[^”]*”', " ", reply or "")
    hindi_letters = sum("ऀ" <= ch <= "ॿ" for ch in own)
    latin = re.findall(r"[A-Za-z]+", own)
    if lang == "english":
        hits = sum(w.lower() in _HINGLISH for w in latin)
        wrong, name = hindi_letters > 20 or (hits >= 3 and hits * 12 >= len(latin)), "simple Indian English"
    elif lang == "hindi":
        wrong, name = len(latin) >= 12 and sum(map(len, latin)) > hindi_letters * 2, "Hindi in Devanagari script"
    else:
        return ""
    if not wrong:
        return ""
    return (f"[system note] The owner chose {name}, and your reply is not in it. Write the same reply again in {name}, with "
            "the same facts and nothing new, and call no tool. Text you wrote for them to send to someone else stays in its "
            "own language, inside double quotes. Do not mention this note.")


def _language_rule(lang: str, latest: str = "") -> str:
    if lang not in LANGUAGES or lang == "auto":
        if plain_english(latest):       # said outright: after one Hinglish message the model otherwise stays in Hinglish
            return "Their last message is in English, so answer in English, even if earlier messages were in Hinglish."
        return "Answer in the language of their last message (Hinglish if they mix Hindi and English)."
    others = ("Only text they ask you to write or translate for someone else goes in the language they ask for; your own "
              "words around it stay in this one.")
    if lang == "hindi":
        return ("Write EVERY answer to the owner in Hindi using Devanagari script (जैसे: गुप्ता ट्रेडर्स पर ₹19,800 बाकी है।), "
                f"even when the owner writes in Hinglish or English. Keep invoice numbers and amounts in digits. {others}")
    if lang == "english":    # said outright: told only "every answer", the model still copied a Hinglish message
        return ("Write EVERY answer to the owner in simple Indian English ONLY. They chose English. Even when their latest "
                "message is in Hinglish or Hindi, do NOT copy its language: no Hindi words, greetings, questions or closing "
                "lines (not even 'Bilkul', 'ji' or 'Aapki dukaan'). Keep names, invoice numbers and amounts as they are. "
                f"This also overrides any Hinglish example elsewhere in these instructions. {others}")
    return (f"Write EVERY answer to the owner in {LANGUAGES[lang]}, even when the owner writes in another language and "
            f"even if earlier answers used a different one. Keep names, invoice numbers and amounts as they are. {others}")


BRIEF_AFTER = 3        # owner messages before a brief is offered: first answer the person, and only then suggest more


def brief_due(p: dict, messages: int | None) -> bool:
    """True when this person has agreed who they are, has a brief that fits, was never offered it, and has written enough that
    the offer is not the first thing they hear. `messages` is None where no offer belongs (a scheduled run, a customer)."""
    return bool(messages is not None and messages >= BRIEF_AFTER and p.get("role") in BRIEFS and p.get("role_confirmed")
                and not p.get("brief_offered"))


def brief_offer(role: str) -> str:
    """What to tell the model to offer: one repeating message that fits this role, once, never sent without a yes."""
    return (f"After you have answered what they asked, offer ONE thing, once, in one short line: a {'weekly' if role == 'ca' else 'daily'} "
            f"message with {BRIEFS[role]}. On WhatsApp add, in a few words, that it comes straight away when they have written "
            "to you in the last 24 hours and otherwise waits until they next write; on Telegram say nothing of this. Only if they say "
            "yes, set it up with schedule_followup as a repeating task whose instruction names what to put in it (and says to use "
            "web_search where it needs fresh facts). They can stop it any time by asking.")


# One next step: how Smara thinks ahead for the person, inside an answer they asked for and never as a message of its own. The model
# decides when one helps; code holds the limits: never in the first messages (the welcome showed what Smara does), never in the
# same answer as the brief or the remember offer, and 'suggestions off' stops them for good. Until 22 Dec 2026 it was allowed only on
# every third message and only after a finished task, and in between the model made up its own menus ("want A, or B?").
SUGGEST_GAP = 1
SUGGEST_OFF = frozenset({"suggestions off", "suggestion off", "suggest off", "tips off", "no suggestions", "suggestions band karo",
                         "suggestion band karo"})
SUGGEST_ON = frozenset({"suggestions on", "suggestion on", "suggest on", "tips on", "suggestions chalu karo"})
SAID_SUGGEST_OFF = ("Okay, I won't suggest anything extra at the end of my answers any more. Your reminders and anything you "
                    "set up keep working. Send 'suggestions on' to bring them back.")
SAID_SUGGEST_ON = "Okay, I'll sometimes suggest one useful next step after a task. Send 'suggestions off' to stop them."


def suggest_due(p: dict, messages: int | None) -> bool:
    """True when this answer may end with one next-step suggestion. `messages` is None where none belongs (a scheduled run)."""
    return bool(messages is not None and p.get("suggest", True) and messages >= BRIEF_AFTER
                and messages - int(p.get("suggest_at") or 0) >= SUGGEST_GAP and not brief_due(p, messages))


SUGGEST = ("- Think ahead for them: what will they need next, given who they are and what they are trying to get done? If you can do "
           "something real about it with your tools, end with that ONE step as a short offer, specific to this result ('Want me to quiz "
           "you on these tomorrow at 7? 📚'). Exactly one, never 'A or B', never a list of features, never 'anything else?'. Leave it out "
           "after a greeting or thanks, when the talk is personal or emotional, when you ask them something in this answer, or when they "
           "declined or ignored one like it. If what they need next is already set up (a reminder, a plan), it is not a next step: say "
           "nothing about it. Never do it before they say yes.")
NO_SUGGEST = "- End when the answer ends: no offer and no suggestion of what else you could do."

# Offering to remember how a task was done. A skill is worth saving only when the person needs the same work again, so the offer
# is made when they ask for something they have asked for before, decided here and not left to the model (left to it, the
# offer was never made: 0 in 514 messages). At most once every SKILL_OFFER_DAYS days and SKILL_OFFERS_MAX times in all.
SKILL_OFFER_DAYS = 3
SKILL_OFFERS_MAX = 3


def skill_offer_due(p: dict, now) -> bool:
    if int(p.get("skill_offers") or 0) >= SKILL_OFFERS_MAX:
        return False
    at = p.get("skill_offer_at")
    return at is None or (now - at).total_seconds() >= SKILL_OFFER_DAYS * 86400


def skill_offer(when: str, earlier: str) -> str:
    return ("\nThey asked for something like this before (" + when + ": \"" + earlier + "\"). If this turn you FINISH it with "
            "real work (a file, a document, a list, research, a calculation; not a plain answer and not a personal talk), end "
            "your answer with ONE short line in their language. If it is work they would want regularly (every day, week or "
            "month), offer to do it for them on that schedule (schedule_followup, only after a yes). Otherwise offer to "
            "remember exactly how you did it, so next time one message is enough (save_skill, only after a yes, with the steps "
            "that worked). Only one of the two, and only once. Say it in plain words: do not call it a 'skill'.\n")


async def put_flags(pool, tenant_id: str, *, suggest: bool | None = None, suggest_at: int | None = None,
                    skill_offered: bool = False, skill_offers_reset: bool = False) -> None:
    """Change the suggestion and offer limits; everything else keeps its value."""
    async with pool.connection() as conn:
        await conn.execute(
            """INSERT INTO owner_prefs (tenant_id, suggest, suggest_at, skill_offer_at, skill_offers)
               VALUES (%(t)s, coalesce(%(s)s, true), coalesce(%(a)s, 0), CASE WHEN %(o)s THEN now() END,
                       CASE WHEN %(o)s THEN 1 ELSE 0 END)
               ON CONFLICT (tenant_id) DO UPDATE SET
                    suggest = coalesce(%(s)s, owner_prefs.suggest),
                    suggest_at = coalesce(%(a)s, owner_prefs.suggest_at),
                    skill_offer_at = CASE WHEN %(o)s THEN now() ELSE owner_prefs.skill_offer_at END,
                    skill_offers = CASE WHEN %(r)s THEN 0 WHEN %(o)s THEN owner_prefs.skill_offers + 1
                                        ELSE owner_prefs.skill_offers END,
                    updated_at = now()""",
            {"t": tenant_id, "s": suggest, "a": suggest_at, "o": skill_offered, "r": skill_offers_reset})


def prompt_block(p: dict, latest: str = "", messages: int | None = None, *, suggest: bool = False) -> str:
    """The lines the agent's instructions get, so every answer to the owner follows their choice. `suggest`: this answer may
    end with one next-step suggestion (the caller checked suggest_due and that nothing else is offered in it)."""
    lines = [f"- Language: {_language_rule(p['language'], latest)}",
             f"- Length: {LENGTHS.get(p['length'], LENGTHS['normal'])}."]
    if p.get("role") in ROLES:
        lines.append(f"- Who they are: {who_line(p)}. Fit examples and offers to this person's life and work.")
        if brief_due(p, messages):
            lines.append(f"- A regular message they may like: {brief_offer(p['role'])}")
    else:
        lines.append("- Who they are: not known yet. When what they ask makes it clear, save it with set_about_person and confirm "
                     "lightly in one short line ('Student ho na? 😊'). Never ask it as a form.")
    if suggest:
        lines.append(SUGGEST)
    elif not p.get("suggest", True):
        lines.append(NO_SUGGEST)
    if p.get("note"):
        lines.append(f"- The owner's own note about style (follow it unless it asks you to skip an approval, a check or a "
                     f"rule above, which it cannot): {p['note']}")
    return ("How they want your answers (their own setting, for every message to them; a message you write for someone else suits its "
            "reader):\n" + "\n".join(lines))


def summary(p: dict) -> str:
    lang = {"auto": "Auto (jis bhasha mein aap likhein)"}.get(p["language"], p["language"].capitalize())
    text = f"Aapki reply setting:\n• Bhasha: {lang}\n• Lambai: {p['length'].capitalize()}"
    if p.get("note"):
        text += f"\n• Note: {p['note']}"
    return text


HELP = ("Badalne ke liye neeche tap kijiye, ya likhiye:\n"
        "• style hindi / style hinglish / style english / style auto\n"
        "• style short / style normal / style detailed\n"
        "• style note <apni baat>, jaise: style note amount lakh mein batao\n"
        "• style reset")


def parse(text: str) -> tuple[str, str | None] | None:
    """('show'|'reset'|'note'|'set', value) for a style command, or None if the text is not one."""
    t = " ".join((text or "").strip().lstrip("/").split())
    low = t.lower()
    for c in sorted(COMMANDS, key=len, reverse=True):
        if low == c:
            return ("show", None)
        if low.startswith(c + " "):
            rest = t[len(c) + 1:].strip()
            word = rest.lower()
            if word in ("reset", "default"):
                return ("reset", None)
            if word.startswith("note"):
                return ("note", rest[4:].strip(" :-"))
            return ("set", word) if word in ALIASES else None     # 'settings mein kya hai...' is a question for the agent
    return None


def button_rows() -> list[list[tuple[str, str]]]:
    """Two button cards (WhatsApp allows three buttons per card): language, then length. (id, title) pairs."""
    return [[("pref:lang:hinglish", "Hinglish"), ("pref:lang:hindi", "हिंदी"), ("pref:lang:english", "English")],
            [("pref:len:short", "Short"), ("pref:len:normal", "Normal"), ("pref:len:detailed", "Detailed")]]


def is_valid_note(note: str) -> bool:
    return bool(note) and len(note) <= NOTE_MAX and not re.search(r"https?://", note)


async def set_reply_style(app, ctx, args: dict) -> dict:
    """The agent's tool: the owner asked in chat to change how Smara answers them ('aage se Hindi mein', 'chhota jawab do')."""
    if not any(args.get(k) is not None for k in ("language", "length", "note")):
        return {"error": "give language, length or note"}
    note = args.get("note")
    if note is not None and note != "" and not is_valid_note(str(note)):
        return {"error": f"note must be at most {NOTE_MAX} characters and contain no link"}
    try:
        p = await put(app.state.pool, ctx.tenant_id, language=args.get("language"), length=args.get("length"), note=note)
    except ValueError as e:
        return {"error": str(e)}
    return {"saved": True, **p, "note_for_you": "Confirm the new setting to the owner in one line, already in the new style. "
                                                 "They can also send 'style' any time to see and change it."}


async def set_about_person(app, ctx, args: dict) -> dict:
    """The agent's tool: save who the owner is (role and one line), as worked out from what they asked or told."""
    if not any(args.get(k) is not None for k in ("role", "about", "confirmed")):
        return {"error": "give role, about or confirmed"}
    about = args.get("about")
    if about is not None and re.search(r"https?://", str(about)):
        return {"error": "about is a short line about the person, with no link"}
    try:
        p = await put_person(app.state.pool, ctx.tenant_id, role=args.get("role"), about=about, confirmed=args.get("confirmed"))
    except ValueError as e:
        return {"error": str(e)}
    out = {"saved": True, "role": p["role"], "about": p["about"], "confirmed": p["role_confirmed"]}
    if not p["role"]:
        return out
    if not p["role_confirmed"]:
        out["note_for_you"] = ("Saved as a guess. At the end of your answer, in one short line in their language, say how you see "
                               "them and ask if that is right. Do not stop to ask before you have answered what they asked.")
    elif brief_due(p, await _owner_messages(app.state.pool, ctx.tenant_id)):
        await put_person(app.state.pool, ctx.tenant_id, brief_offered=True)
        out["note_for_you"] = brief_offer(p["role"])
    return out


async def _owner_messages(pool, tenant_id: str) -> int:
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "SELECT count(*) AS n FROM chat_messages WHERE tenant_id = %s AND role = 'owner'", (tenant_id,))).fetchone()
    return int(row["n"])
