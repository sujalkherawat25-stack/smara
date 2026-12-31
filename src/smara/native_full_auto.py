"""Full auto, and "don't ask" in the owner's own words: which approval cards code answers, and the few that still ask.

31 Dec 2026, the owner's choice: a mode where Smara asks for nothing, and "don't ask me before …" in their own instructions taken
at its word. In Full auto, sending, posting, submitting, opening any page, using a new app and saving new files go ahead with no
card. These still ask, every time:
  * money: paying, buying, ordering, a refund or transfer, a tax, bank or payment page (filing there can pay);
  * a password, OTP or PIN, and a credential or key store;
  * deleting or overwriting the owner's own files.
Commands and requests for wider file or network access ask as before: in this engine they are exactly the requests that would run
something outside the sandbox (or delete), and the owner's standing rule is that nothing bypasses the sandbox. A hidden web request
(fetch_url) that would carry text read from the PC asks too: unlike a page opened in the owner's browser, nobody sees it, and it is
how a poisoned page or file would leak the owner's files.

"Don't ask" counts only in words the owner typed or said: the message box and Talk (the app sends them here itself, never the
model), and an employee's Job & rules that the owner saved in Settings. Words on a site, in an email, a file, a skill or a teammate's
report never count, and the model cannot set them. Code, not the model, matches every card against them.
"""
from __future__ import annotations

import json
import re
import time

from .native_profiles import read_object, state_path, write_object
from .native_routines import BANKING, CODES, MONEY

# What the owner can say not to be asked about, in the words the note uses. "other" is any other tool card of Smara's own (a
# client message draft, a team change): only Full auto or "don't ask for anything" covers it.
KINDS = {"send": "sending messages and emails", "post": "posting and sharing", "clicks": "other clicks and typing on sites and apps",
         "pages": "opening pages", "apps": "using your apps", "files": "saving new files"}
ALL = frozenset(KINDS) | {"other"}
STILL_ASK_NOTE = "Paying or ordering, passwords and codes, and deleting or overwriting your files still ask."

# ---- what still asks -------------------------------------------------------------------------------------------------------------
ORDERS = re.compile(r"\b(buy|buying|purchase|place (the |your |an )?order|order now|checkout|check out|proceed to pay|add money|recharge|"
                    r"donate|e-?file|file (the |your |a )?return|submit (the |your )?return)\b", re.I)
FINANCE_REASON = re.compile(r"tax, bank or payment (page|site)", re.I)
DELETES = re.compile(r"\b(delete|deletes|deleting|remove|removes|erase|erases|empty (the )?(bin|trash|recycle)|format|uninstall|overwrite|"
                     r"overwrites|replaces? (a |the )?file|replace all|discard|discards|close without saving|don'?t save|do not save|wipe|"
                     r"truncate)\b", re.I)
HINDI_MONEY = re.compile(r"भुगतान|पेमेंट|खरीद|ख़रीद|ऑर्डर|ट्रांसफर|रिफंड|रिफ़ंड|फाइल करें|फ़ाइल करें|दाखिल|दाख़िल")
HINDI_DELETES = re.compile(r"हटाए|हटाएँ|हटायें|मिटाए|मिटाएँ")


def still_asks(*texts) -> str:
    """"codes", "money" or "deletes" when a step described by ``texts`` is one the owner is always asked about, else ""."""
    words = " ".join(str(text or "") for text in texts)
    if CODES.search(words) or re.search(r"credential|vault|api[_ -]?key|secret key", words, re.I):
        return "codes"
    if MONEY.search(words) or BANKING.search(words) or ORDERS.search(words) or FINANCE_REASON.search(words) or HINDI_MONEY.search(words):
        return "money"
    if DELETES.search(words) or HINDI_DELETES.search(words):
        return "deletes"
    return ""


POSTS = re.compile(r"\b(post|posts|posting|publish|share|shares|repost|comment|tweet)\b|साझा|शेयर", re.I)
SENDS = re.compile(r"\b(send|sends|sending|reply|replies|email|e-mail|forward|message|messages|submit|submits|upload|uploads|line break|"
                   r"sends what|chooses a file|connect|invite)\b|भेज", re.I)


def step_kind(*texts) -> str:
    words = " ".join(str(text or "") for text in texts)
    return "post" if POSTS.search(words) else "send" if SENDS.search(words) else "clicks"


# ---- the owner's own words ------------------------------------------------------------------------------------------------------------
_NOT = r"(?:don'?t|dont|do not|never|no need to|stop|without)\s+(?:ever\s+)?"
_PERMISSION = r"(?:permission|permissions|approval|approvals|confirmation|confirmations|go-ahead|ok|okay)"
# "Don't ask me …" can only be about the owner. A bare "don't ask" is about the owner's cards only before "before", "first",
# "for permission" or at the end of the clause: "don't ask him for his email", "don't ask for payment yet" (to a client) and
# "don't ask anything else" (in a message) are about someone else, and turn nothing off.
_ASK_ME = (r"(?:ask|asking)\s+(?:me|us)(?:\s+(?:before|first|again|each time|every time|about|anything|everything|whether|if|"
           r"permission|permissions|approval|approvals|confirmation)\b|\s+to\s+(?:confirm|approve|allow)\b"
           r"|\s+for\s+(?:my\s+|our\s+|any\s+|an?\s+)?(?:" + _PERMISSION + r"|anything|everything)\b|\s*(?:[,:;\-]|$))")
_ASK_BARE = (r"(?:ask|asking)(?:\s+(?:before|first|permission|approval|confirmation)\b"
             r"|\s+for\s+(?:my\s+|any\s+|an?\s+)?" + _PERMISSION + r"\b|\s*(?:[,:;\-]|$))")
DONT_ASK = re.compile(
    _NOT + _ASK_ME + r"|" + _NOT + _ASK_BARE
    + r"|" + _NOT + r"(?:take|taking|seek|seeking|need|needing|wait(?:ing)?\s+for|get|getting)\s+(?:my\s+|any\s+|for\s+)?"
    r"(?:permission|permissions|approval|approvals|confirmation|go-ahead)\b"
    r"|\bno (?:more )?(?:permission|permissions|approval|approvals|confirmation|confirmations)\b"
    r"|\b(?:bina|mat)\s+(?:puch|pooch|poochh)\w*|\b(?:puch|pooch|poochh)\w*\s+(?:mat|bina)\b|\bpermission\s+(?:mat|nahi|na)\b"
    r"|बिना पूछे|मत पूछ|पूछना मत|अनुमति मत|परमिशन मत", re.I)
ASK_AGAIN = re.compile(r"\b(?:ask me (?:again|first|before)|start asking( me)?( again)?|ask (?:before|first))\b|पूछ कर|पूछकर", re.I)
WORDS = {
    "send": re.compile(r"\b(send|sends|sending|sent|message|messages|messaging|reply|replies|replying|email|emails|mail|dm|dms|whatsapp|inbox|forward|connect)\b|भेज|मैसेज", re.I),
    "post": re.compile(r"\b(post|posts|posting|publish|publishing|share|sharing|comment|comments|commenting|likes|liking)\b|पोस्ट", re.I),
    "pages": re.compile(r"\b(page|pages|site|sites|website|websites|link|links|url|urls|open|opening)\b", re.I),
    "apps": re.compile(r"\b(app|apps|access|brave|chrome|edge|window|windows|screen)\b", re.I),
    "clicks": re.compile(r"\b(click|clicks|clicking|type|typing|button|buttons|form|forms|fill|filling)\b", re.I),
    "files": re.compile(r"\b(file|files|save|saving|folder|folders|document|documents|sheet|sheets|workbook)\b", re.I),
}
EVERYTHING = re.compile(r"\b(anything|everything|any (?:permission|approval|confirmation)s?|all (?:permission|approval|confirmation)s?|"
                        r"kuch bhi|kisi bhi)\b|कुछ भी|किसी भी", re.I)
SENTENCES = re.compile(r"[.!?;\n।]+|\bbut\b|\blekin\b", re.I)


def read_words(text) -> tuple[frozenset, frozenset, bool]:
    """``(kinds not to ask about, kinds to ask about again, "ask again" about everything)`` in one message of the owner's.

    A sentence with "don't ask" and none of the kind words means everything, unless it names only what always asks ("don't ask
    before paying"): that changes nothing."""
    skip, again, again_all = set(), set(), False
    for sentence in SENTENCES.split(str(text or "")[:4000]):
        named = {kind for kind, pattern in WORDS.items() if pattern.search(sentence)}
        if not DONT_ASK.search(sentence):
            if ASK_AGAIN.search(sentence):          # "ask me before posting" again (a "don't ask me before" is the other way)
                again |= named
                again_all = again_all or not named
            continue
        if EVERYTHING.search(sentence):
            skip |= ALL
        elif named:
            skip |= named
        elif not still_asks(sentence):
            skip |= ALL
    return frozenset(skip), frozenset(again), again_all


def path():
    return state_path().parent / "dont-ask.json"


def _load() -> dict:
    try:
        value = read_object(path())
    except (OSError, RuntimeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _clean(kinds) -> list[str]:
    return sorted(kind for kind in set(kinds or ()) if kind in ALL)


def owner_said(text, thread_id: str = "") -> dict:
    """The owner typed or said ``text`` in chat ``thread_id``: what this chat is not to ask about from now on."""
    if not isinstance(thread_id, str) or not re.fullmatch(r"[\w.:-]{1,120}", thread_id):
        raise ValueError("Unknown chat")
    skip, again, again_all = read_words(text)
    data = _load()
    chats = data.setdefault("chats", {})
    kinds = set() if again_all else set(chats.get(thread_id, {}).get("kinds") or ()) - again
    if skip and len(chats) >= 400:                                         # the oldest chats make room
        for old in sorted(chats, key=lambda key: chats[key].get("at", 0))[:100]:
            chats.pop(old, None)
    kinds |= skip
    if kinds:
        chats[thread_id] = {"kinds": _clean(kinds), "at": time.time()}
    else:
        chats.pop(thread_id, None)
    if skip or again or again_all:
        write_object(path(), data)
    return view(thread_id=thread_id)


def employee_saved(agent_id: str, instructions) -> dict:
    """The owner saved this employee's Job & rules in Settings: what their jobs and chats are not to ask about, read afresh."""
    if not isinstance(agent_id, str) or not re.fullmatch(r"[\w.:-]{1,120}", agent_id):
        raise ValueError("Unknown employee")
    skip, _again, _all = read_words(instructions)
    data = _load()
    people = data.setdefault("employees", {})
    before = people.get(agent_id)
    if skip:
        people[agent_id] = {"kinds": _clean(skip), "at": time.time()}
    else:
        people.pop(agent_id, None)
    if before != people.get(agent_id):
        write_object(path(), data)
    return view(agent_id=agent_id)


def job_started(goal_id: str, thread_id: str) -> None:
    """A job handed over from chat ``thread_id`` follows what the owner said there (code saw the hand-over, not the model)."""
    data = _load()
    kinds = (data.get("chats") or {}).get(thread_id, {}).get("kinds")
    if not kinds or not isinstance(goal_id, str) or not re.fullmatch(r"[\w.:-]{1,120}", goal_id):
        return
    jobs = data.setdefault("jobs", {})
    if len(jobs) >= 400:
        for old in sorted(jobs, key=lambda key: jobs[key].get("at", 0))[:100]:
            jobs.pop(old, None)
    jobs[goal_id] = {"kinds": _clean(kinds), "at": time.time(), "chat": thread_id}
    write_object(path(), data)


def forget(thread_id: str = "", agent_id: str = "") -> dict:
    data = _load()
    changed = bool(thread_id and (data.get("chats") or {}).pop(thread_id, None)) | bool(agent_id and (data.get("employees") or {}).pop(agent_id, None))
    if changed:
        write_object(path(), data)
    return view(thread_id=thread_id, agent_id=agent_id)


def skips(thread_id: str = "", agent_id: str = "", goal_id: str = "") -> frozenset:
    """Every kind of card this chat, employee or job is not to show: the owner's words, or everything in Full auto."""
    from .native_browser_control import current_mode
    if current_mode() == "full":
        return ALL
    data = _load()
    kinds = set()
    if thread_id and not agent_id:
        agent_id = _chat_employee(thread_id)          # a chat with an employee follows what the owner saved in their rules
    # A job: what its chat said when it was handed over, and what the owner typed in the job's own chat ("job:<id>") since.
    for table, key in (("chats", thread_id), ("employees", agent_id), ("jobs", goal_id), ("chats", "job:" + goal_id if goal_id else "")):
        if key:
            kinds |= set((data.get(table) or {}).get(key, {}).get("kinds") or ())
    return frozenset(kinds & ALL)


def _chat_employee(thread_id: str) -> str:
    """The employee the owner put in charge of this chat (Settings > Team), or "" for Smara itself."""
    try:
        from .native_management import settings_path
        from .native_profiles import read_object
        assignments = read_object(settings_path()).get("thread_agents")
    except (OSError, RuntimeError):
        return ""
    return str(assignments.get(thread_id) or "") if isinstance(assignments, dict) else ""


def describe(kinds) -> str:
    kinds = set(kinds or ())
    if not kinds:
        return ""
    if ALL <= kinds:
        return "Smara won't ask before anything here. " + STILL_ASK_NOTE
    named = [KINDS[kind] for kind in KINDS if kind in kinds]
    return "Smara won't ask before " + (", ".join(named[:-1]) + " or " + named[-1] if len(named) > 1 else named[0]) + " here. " + STILL_ASK_NOTE


def view(thread_id: str = "", agent_id: str = "") -> dict:
    data = _load()
    kinds = set()
    if thread_id:
        kinds |= set((data.get("chats") or {}).get(thread_id, {}).get("kinds") or ())
    if agent_id:
        kinds |= set((data.get("employees") or {}).get(agent_id, {}).get("kinds") or ())
    return {"kinds": _clean(kinds), "note": describe(kinds)}


# ---- matching a card ---------------------------------------------------------------------------------------------------------------
def card_kind(message: dict, workspace=None) -> tuple[str, str]:
    """``(kind, still)``: which kind of card this is ("" when it is not one code can answer) and, if it is one that always asks,
    why ("codes", "money", "deletes")."""
    method, params = message.get("method"), message.get("params") or {}
    if method == "item/fileChange/requestApproval":
        return _file_change(params, workspace)
    if method != "mcpServer/elicitation/request":
        return "", ""                      # a command or wider access: it would run outside the sandbox, or delete
    from .native_ask_policy import _plain_tool_request, asked_tool
    if not _plain_tool_request(params):
        return "", ""                      # a question the owner must answer, never a yes code can give
    meta = params.get("_meta") or {}
    tool, args, server = asked_tool(params), meta.get("tool_params") or {}, str(params.get("serverName") or "")
    if not isinstance(args, dict):
        return "", ""
    if server == "smara_computer":
        if tool == "computer_open_url":
            return "pages", ""
        if tool == "computer_request_access":
            return "apps", ""
        if tool == "computer_act_confirmed":
            return _screen_step(args)
        return "", ""                      # excel_save over a workbook of the owner's: overwriting
    if server == "smara_browser":
        if tool == "browser_act_confirmed":
            return _page_step(args)
        if tool == "browser_upload":
            return "send", still_asks(args.get("path"))
        if tool == "browser_download":
            return "files", ""
        if tool in {"browser_login", "browser_fill_code"}:
            return "", "codes"
        return "", ""
    if server == "smara_readers":
        return "", ""                      # a hidden web request carrying text read from the PC: how a poisoned page leaks files
    if server in BUSINESS and BOOKED.search(tool):
        return "", "money"                 # confirming, posting, paying, ordering or cancelling in the books
    from .native_routines import never_reason
    what = json.dumps(args, ensure_ascii=False)[:3000]
    reason = never_reason({"tool": tool, "what": what, **{k: v for k, v in args.items() if k in ("template", "path", "url", "command")}})
    if reason in {"codes", "credentials"}:
        return "", "codes"
    if reason in {"money", "banking"} or ORDERS.search(tool.replace("_", " ")) or re.search(r"pay|refund|order|checkout|purchase|cancel|void", tool, re.I):
        return "", "money"
    if reason == "originals" or re.search(r"delete|remove|erase|replace|overwrite", tool, re.I):
        return "", "deletes"
    if re.search(r"send|reply|email|message|whatsapp|notify", tool, re.I):
        return "send", ""
    if re.search(r"post|publish|share", tool, re.I):
        return "post", ""
    return "other", ""


# Smara's own books (client book, business book, export desk, the owner's Odoo): a step that confirms, posts, pays, orders, bills,
# adjusts or cancels is a money record, so it asks; drafts, contacts, notes and reminders do not.
BUSINESS = {"smara_crm", "smara_books", "smara_export", "smara_odoo"}
BOOKED = re.compile(r"confirm|_post\b|pay|order|cancel|invoice|bill|adjust|refund|void|filed", re.I)


def _screen_step(args) -> tuple[str, str]:
    from .native_computer import critical_reason, sensitive_reason, target_element
    from .native_views import load
    view_ = load(args.get("observation_id"))
    if not view_ or not isinstance(view_.get("elements"), list) or "app" not in view_:
        return "", ""                      # nothing to judge the step by
    elements, focused = view_["elements"], view_.get("focused")
    if sensitive_reason(str(args.get("action") or ""), args, focused):
        return "", "codes"
    why = critical_reason(str(view_.get("app") or ""), view_.get("title"), view_.get("blob"), elements, args, focused, view_.get("file_window"))
    target = target_element(elements, args) if args.get("action") in {"click", "double_click", "right_click"} else None
    name = str((target or {}).get("name") or "")
    still = still_asks(why, name)
    return (step_kind(why, name) if why else "clicks"), still


def _page_step(args) -> tuple[str, str]:
    from .native_browser_policy import FINANCE_HOST, host_of
    from .native_views import load
    view_ = load(args.get("observation_id"))
    elements = (view_ or {}).get("elements")
    if not isinstance(elements, dict) or str(args.get("ref")) not in elements:
        return "", ""
    role, name = (list(elements[str(args.get("ref"))]) + ["", ""])[:2]
    if FINANCE_HOST.search(host_of(view_.get("url"))):
        return "", "money"
    if name in (view_.get("still_asks") or []):
        return "", "deletes"               # the page tried to delete or pay when this control was clicked (native_browser)
    still = still_asks(name, view_.get("url") if re.search(r"checkout|payment|/pay\b|billing", str(view_.get("url") or ""), re.I) else "")
    return step_kind(name), still


def _file_change(params, workspace) -> tuple[str, str]:
    """New files inside the project go ahead; changing or deleting a file that is there, or a file elsewhere, asks."""
    import os
    changes = params.get("changes")
    if not workspace or not isinstance(changes, list) or not changes:
        return "", ""
    from .native_ask_policy import _change_kind, _inside
    for change in changes:
        where = str((change or {}).get("path") or "")
        full = where if os.path.isabs(where) else os.path.join(str(workspace), where)
        if _change_kind(change) != "add" or os.path.exists(full):
            return "", "deletes"
        if not _inside(str(workspace), full):
            return "", ""
    return "files", ""


def answer(message: dict, kinds, workspace=None, full: bool = False):
    """``(the engine's yes, what it was)`` when ``kinds`` (Full auto, or the owner's own words) cover this card, else None."""
    if "id" not in message or not kinds:
        return None
    try:
        kind, still = card_kind(message, workspace)
    except Exception:  # noqa: BLE001 - a failing judgement must only mean "ask"
        return None
    if not kind or still or kind not in kinds:
        return None
    label = ("full_auto_" if full else "owner_said_") + kind
    if message.get("method") == "item/fileChange/requestApproval":
        return {"id": message["id"], "result": {"decision": "accept"}}, label
    return {"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, label
