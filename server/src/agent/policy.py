"""PreToolUse: the single security boundary between the agent and the world.

Every tool call the model makes passes through `pre_tool_use` before it runs.
The model cannot reach a side effect any other way.

  T0 read      query ledger (read-only role + RLS), resolve memory, inspect file, browser navigate/read,
               run_python (isolated sandbox: no network, no ledger access, own files only)
  T1 internal  write evidence, import the owner's own file, message the owner, schedule/cancel the
               agent's own follow-ups, send the owner a file the sandbox produced
  T2 outward   message a counterparty, a browser step that sends       -> owner approval
               something out (looking around in a browser runs on its own: see server_looks_around)
  T3 money     propose a ledger adjustment                              -> owner approval

UNTRUSTED sessions (started by a counterparty's message) may only record
evidence and propose an adjustment for their own party; everything else is
blocked here, whatever the model was talked into.
"""
import re
from dataclasses import dataclass, field

UNTRUSTED_ALLOWED = frozenset({"write_continuum_evidence", "propose_ledger_adjustment"})
BROWSER_READ = frozenset({"navigate", "read", "text", "scroll", "back", "wait", "hover", "tabs", "tab"})
BROWSER_ACT = frozenset({"click", "fill", "press", "select", "close_tab"})


# The emoji Telegram allows as a reaction, cut down to the ones that suit a business chat.
REACTIONS = ("👍", "❤", "🔥", "👏", "🎉", "🙏", "👌", "💯", "🤝", "🫡", "🤔", "👀", "😁", "🤩", "⚡", "🏆", "✍", "😢")


@dataclass(frozen=True)
class SessionCtx:
    id: str
    tenant_id: str
    trust: str                      # TRUSTED | UNTRUSTED | SYSTEM
    party_id: str | None = None     # UNTRUSTED: the only party this session may touch
    files: tuple[str, ...] = ()     # file refs attached to the triggering event
    call_id: str = ""
    grants: tuple[str, ...] = ()    # sites the owner let this session act on without a tap per click
    host: str = ""                 # the site the browser is on right now
    page: str = ""                 # lower-case url + title of the current page
    last_fill: str = ""            # ref of the last box the agent typed into in this conversation
    last_fill_value: str = ""      # and what it typed there
    last_fill_box: str = ""        # what that box was ('searchbox "Search"'), as listed when it typed
    last_fill_url: str = ""        # the page it typed on
    url: str = ""                  # the page the browser is on right now
    controls: str = ""             # the numbered controls of the current page ('[12] button "Add to cart"' per line)
    owner_words: str = ""          # the owner's last few messages: what a file edit may touch is what they named
    owner_last: str = ""           # the owner's latest message on its own (run_on_pc quotes it to the PC)
    confirmed: bool = False        # the owner's latest message answers a question ask_owner put to them
    asked_by_owner: bool = False   # a reminder the owner asked for is running: its message to them is not held at night


@dataclass(frozen=True)
class Decision:
    verdict: str                    # allow | deny | approve
    tier: str = ""
    reason: str = ""
    card: str = ""                  # what the owner sees on the approval card


# Steps that spend, send, delete, book or publish always need the owner's tap, wherever the browser is.
# (Opening a menu, adding to a cart, filtering, searching or logging-in pages are NOT in this list: the agent just does them.)
OUTWARD_STEP = re.compile(
    r"\b(pay|payment|pay now|buy|buy now|purchase|checkout|check out|place order|place my order|confirm order|order now|"
    r"submit|delete|remove account|transfer|send|send money|book now|confirm booking|subscribe|cancel order|withdraw|donate|"
    r"upi|net ?banking|publish|post|sign ?up|register|enrol|enroll|rsvp|reserve|apply now|unsubscribe|"
    # anything that deletes or wipes: the owner confirms every one
    r"deleted?|remove|trash|bin|recycle|erase|discard|wipe|purge|uninstall|clear all|clear history|clear data|"
    r"clear (?:browsing|cache|cookies|chat)|empty (?:trash|bin|folder|cart)|deactivate|close account)\b", re.I)
# Boxes Smara never types into.
SECRET_FIELD = re.compile(r"pass(word|wd)|\botp\b|\bm?pin\b(?!.?code)|cvv|card.?number|\bupi.?pin\b|secret", re.I)
# Pages where any click or typing waits for the owner: signing in, paying, one-time codes.
SENSITIVE_PAGE = re.compile(r"login|log-in|signin|sign-in|sign in|checkout|payment|/pay|otp|password|captcha", re.I)


# Boxes that only look things up: a search box, and the fields of a search form (places, dates, travellers). What is
# typed there goes nowhere until a search runs. A message, comment or review box is never one of these.
SEARCH_BOX = re.compile(r"(?!.*\b(message|comment|review|reply|note|feedback|post)\b)(search|query|\bq\b|find|filter|lookup|khoj|"
                        r"where from|where to|leaving from|going to|departure from|destination|origin|\bcity\b|location|"
                        r"\bdepart|check.?in|check.?out|travell?ers?|passengers?|guests?|\"(from|to)\b)", re.I)
# A button that only looks things up with what was typed (a flight or product search form): it sends nothing to anyone.
SEARCH_BUTTON = re.compile(r'^(button|link|clickable|submit)? ?"\s*(search|search flights|search trains|search buses|search hotels|'
                           r'find|find flights|show results|show flights|check fares|check availability|go|apply|apply filters?|'
                           r'filter|done|khojen|khoje|dhoondhein)\s*"', re.I)


# A cookie banner's privacy-keeping answer: it shares nothing and agrees to nothing, so it never waits for the owner. 13 Dec: a
# scheduled run sent "May I press “Reject all Cookies”?" and stood still until the owner tapped Yes. "Accept" still asks.
COOKIE_REFUSE = re.compile(r'^(button|link|clickable)? ?"\s*(reject all|reject all cookies|reject cookies|reject|decline|'
                           r'decline all|decline cookies|deny|deny all|refuse all|only necessary|only necessary cookies|'
                           r'only essential cookies|necessary only|necessary cookies only|essential cookies only|'
                           r'use necessary cookies only|use essential cookies only|allow necessary only|continue without accepting)\s*"', re.I)


def control(controls: str, ref) -> str:
    """'button "Add to cart"' for a ref, from the page listing the agent acted on ('' if it is not there)."""
    m = re.search(r"^\s*\[" + re.escape(str(ref).strip().strip("[]")) + r"\] (.+)$", controls or "", re.M)
    return re.sub(r' value=".*$', "", m.group(1)) if m else ""


def target_words(args: dict, ctx) -> str:
    """What a step acts on, in words, for the rules below: the control's role and name (or a name the agent wrote)."""
    named = control(ctx.controls, args["ref"]) if args.get("ref") not in (None, "") else ""
    if not named and args.get("text"):
        named = f'clickable "{args["text"]}"'
    return named or str(args.get("selector") or "")


def submits_typed_text(args: dict, ctx) -> bool:
    """Pressing Enter right after typing into anything that is not a search box sends what was typed (a chat message,
    a comment, a form). That is outward, exactly like clicking Send."""
    if args.get("action") != "press" or str(args.get("value", "")).lower() not in ("enter", "return", "numpadenter"):
        return False
    return bool(ctx.last_fill) and not SEARCH_BOX.search(typed_box(ctx))


def typed_box(ctx) -> str:
    return ctx.last_fill_box or control(ctx.controls, ctx.last_fill) or ctx.last_fill


def typed_into_form(ctx) -> bool:
    """Something typed into a box that is not a search box is still on the page in front of the agent, so the next button
    may send it. Once the page has changed, it is gone."""
    if not ctx.last_fill or SEARCH_BOX.search(typed_box(ctx)):
        return False
    return not ctx.last_fill_url or ctx.last_fill_url == ctx.url


# Controls that only choose or move to something on the page: a list option, a tab, another box, a date in a calendar.
PICKS = ("option ", "radio ", "checkbox ", "tab ", "menuitemradio ", "listitem ", "gridcell ", "cell ", "treeitem ",
         "textbox ", "searchbox ", "combobox ", "spinbutton ")
DATE_CONTROL = re.compile(r"\b(date|calendar|check.?in|check.?out|depart|return|travel date|day)\b", re.I)


def picks_suggestion(args: dict, ctx) -> bool:
    """Clicking one of the suggestions a box offers for what was just typed (typing "Hyderabad", then "HYD Hyderabad
    Shamshabad Rajiv Gandhi" on a travel site, 13 Dec 2026), or opening a date box: it chooses, it sends nothing."""
    words = target_words(args, ctx)
    if not words or words.startswith("button ") and not DATE_CONTROL.search(words):
        return False
    typed = " ".join((ctx.last_fill_value or "").split()).lower()
    if typed and 2 <= len(typed) <= 60 and typed in words.lower():
        return True
    return bool(DATE_CONTROL.search(words)) and not words.startswith("link ")


def server_looks_around(args: dict, ctx) -> bool:
    """Smara's own server browser has none of the owner's sign-ins. Links, menus, filters, searching and filling boxes
    run without asking: nothing leaves until a button or Enter sends it. These still wait for the owner: anything worded as
    paying, buying, sending, deleting, booking or signing up; sending what was typed; and sign-in and payment pages (where
    only plain links are free). A scheduled job may only follow plain links."""
    if ctx.trust not in ("TRUSTED", "SYSTEM"):
        return False
    action = args.get("action")
    is_link = action == "click" and control(ctx.controls, args.get("ref", "")).startswith("link ")
    if action == "fill":      # the words typed are not a step: searching for "buy earphones" buys nothing
        if OUTWARD_STEP.search(target_words(args, ctx)) or SECRET_FIELD.search(f"{target_words(args, ctx)} {args.get('value', '')}"):
            return False
    elif sensitive_step(args, ctx) or submits_typed_text(args, ctx):
        return False
    if is_link or (action == "click" and COOKIE_REFUSE.match(target_words(args, ctx))):
        return True
    if ctx.trust != "TRUSTED" or SENSITIVE_PAGE.search(ctx.page):
        return False
    pushes = action == "click" or (action == "press" and str(args.get("value", "")).strip().lower() in ("", "space"))
    # Picking a suggestion, ticking a filter or switching a tab chooses something on the page; it sends nothing.
    looks_up = action == "click" and (bool(SEARCH_BUTTON.match(target_words(args, ctx))) or
                                      target_words(args, ctx).startswith(PICKS) or picks_suggestion(args, ctx))
    return not (pushes and typed_into_form(ctx) and not looks_up)


def sensitive_step(args: dict, ctx=None) -> bool:
    """True when this step must not run on its own even where the agent is otherwise free to act."""
    words = target_words(args, ctx) if ctx is not None else str(args.get("selector") or "")
    return bool(OUTWARD_STEP.search(f"{words} {args.get('value', '')}"))


def step_leave(args: dict, ctx) -> str:
    """How much a step that runs without the owner's tap may do, held to by the browser itself (box/click_guard.py):
      "look"  the step only chooses, types or searches: what it sends to do that is fine, a request that changes something is not
      "ask"   any other click: once the site knows the person or has details of theirs, what it cannot tell apart from a send waits
      "all"   refusing cookies, which is a send and never needs a tap"""
    words = target_words(args, ctx)
    if args.get("action") == "click" and COOKIE_REFUSE.match(words):
        return "all"
    looks = args.get("action") == "fill" or SEARCH_BUTTON.match(words) or words.startswith(PICKS) or picks_suggestion(args, ctx) \
        or (args.get("action") == "press" and SEARCH_BOX.search(typed_box(ctx))) or (ctx.host and ctx.host in ctx.grants)
    return "look" if looks else "ask"


def browser_leave(args: dict, ctx) -> dict:
    """The settings a browser step that was allowed without a tap is sent with."""
    return {"leave": step_leave(args, ctx), "search": args.get("action") == "fill" and bool(SEARCH_BOX.search(target_words(args, ctx)))}


def refs_in(name: str, args: dict) -> list:
    """The files a document tool would open: pdf_tool's files and picture, a format's logo or sample, a document's photos and logo."""
    if not isinstance(args, dict):
        return []
    if name == "pdf_tool":
        refs = args.get("file_refs") or ([args["file_ref"]] if args.get("file_ref") else [])
        refs = [refs] if isinstance(refs, str) else list(refs) if isinstance(refs, list) else [None]
        return refs + ([args["picture_ref"]] if args.get("picture_ref") else [])
    if name == "doc_format":
        return [args[k] for k in ("logo_ref", "sample_ref") if args.get(k)]
    if name == "make_document":
        look = args.get("look") if isinstance(args.get("look"), dict) else {}
        refs = [look["logo"]] if look.get("logo") else []
        for b in args.get("blocks") if isinstance(args.get("blocks"), list) else []:
            if isinstance(b, dict) and b.get("type") == "image":
                refs.append(b.get("file_ref") or b.get("src") or b.get("ref"))
        return refs
    return []


def can_open(ref, ctx) -> bool:
    """A file the agent may open: one attached to this conversation, or, in a conversation with the owner or in a reminder
    they asked for, one of the owner's own kept files (local:<token>:<name>; the store itself only ever opens a shop's own,
    not-deleted files). A reminder that says 'read my timetable' has to be able to: refused, it guessed the lectures."""
    if ref in ctx.files:
        return True
    return (ctx.trust == "TRUSTED" or ctx.asked_by_owner) and isinstance(ref, str) and ref.startswith("local:") and ref.count(":") >= 2


def deletes(name: str, args: dict) -> bool:
    """Tool calls that remove or close something of the owner's. Each one needs the owner's tap first."""
    if name in ("cancel_followup", "delete_skill"):
        return True
    if name == "export_desk" and args.get("action") == "cancel_invoice":
        return True
    if name == "google_calendar" and args.get("action") == "delete":
        return True
    return name == "inspect_and_import_file" and args.get("mode") == "import" and args.get("close_missing") is True


def tier_of(name: str, args: dict) -> str:
    if name in ("query_ledger_sql", "resolve_continuum_memory", "run_python", "get_current_time", "calculate", "estimate_costs", "check_gstin",
                "build_payment_request", "list_followups", "web_search", "browse", "law_lookup", "read_attachment", "make_document", "load_skill",
                "search_chat_history", "gst_reconcile", "bank_reconcile", "ageing_report", "audit_gst_register", "tds_check", "find_customer", "list_my_files", "react_to_message",
                "open_spreadsheet", "edit_spreadsheet", "query_spreadsheet", "edit_document", "pdf_tool"):
        return "T0"
    if name == "doc_format":
        return "T0" if args.get("action") == "list" else "T1"
    if name == "export_desk":
        if args.get("action") == "setup" and args.get("bank_details"):
            return "T2"          # where clients are told to pay: the owner sees the account on a card, whoever asked for the change
        if args.get("action") == "match" or (args.get("action") == "receipt" and not args.get("file_ref")):
            return "T2"          # marks invoices paid on someone's word, not the bank's document: the owner says yes (exporter.py)
        return "T1" if args.get("action") in ("setup", "invoice", "receipt", "match", "edf_filed", "cancel_invoice") else "T0"
    if name == "google_calendar":
        return "T0" if args.get("action") == "list" else "T1"
    if name == "gmail":
        return "T2" if args.get("action") == "send" else "T1"
    if name in ("swiggy_food", "swiggy_instamart"):          # looking and the cart are free; an order spends money: a tap
        return "T3" if args.get("action") == "place_order" else "T0"
    if name in ("schedule_followup", "cancel_followup", "send_file_to_owner", "set_customer_phone", "set_reply_style", "set_about_person", "set_proactive_messages", "run_on_pc", "stop_pc_task",
                "save_skill", "delete_skill", "ask_owner", "sign_in_link", "ask_for_code", "connect_account"):
        return "T1"
    if name == "inspect_and_import_file":
        return "T1" if args.get("mode") == "import" else "T0"
    if name == "write_continuum_evidence":
        return "T1"
    if name == "browser_step":
        return "T0" if args.get("action") in BROWSER_READ else "T2"
    if name == "send_whatsapp_message":
        return "T1" if args.get("to") == "owner" else "T2"
    if name in ("propose_ledger_adjustment", "record_sale", "record_payment"):
        return "T3"
    return "?"


# Government portals where a person signs in, gets an OTP or signs digitally and files returns. Smara never drives these: the
# owner or their CA does, and the agent prepares what they file. (Reading a public notification page is fine.)
FILING_HOSTS = ("services.gst.gov.in", "return.gst.gov.in", "einvoice1.gst.gov.in", "einvoice2.gst.gov.in", "ewaybillgst.gov.in",
                "eportal.incometax.gov.in", "tdscpc.gov.in", "unifiedportal-emp.epfindia.gov.in", "unifiedportal-mem.epfindia.gov.in",
                "mca.gov.in", "www.mca.gov.in")


def filing_portal(url) -> bool:
    from urllib.parse import urlparse
    try:
        u = urlparse(str(url or "").strip() if "//" in str(url or "") else "https://" + str(url or "").strip())
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if host in ("gst.gov.in", "www.gst.gov.in"):
        return True                      # the GST portal's front page is the login page: a browser on it only ever heads to the login
    return any(host == h or host.endswith("." + h) for h in FILING_HOSTS)


def pre_tool_use(ctx: SessionCtx, name: str, args: dict, known_tools: frozenset[str]) -> Decision:
    if name not in known_tools:
        return Decision("deny", reason=f"unknown tool {name!r}")
    if not isinstance(args, dict):
        return Decision("deny", reason="arguments must be a JSON object")
    tier = tier_of(name, args)
    if ctx.trust == "UNTRUSTED":
        if name not in UNTRUSTED_ALLOWED:
            return Decision("deny", tier, "this session was started by a counterparty and may only record "
                                          "evidence or propose an adjustment for the owner to review")
        if args.get("party_id", ctx.party_id) != ctx.party_id:
            return Decision("deny", tier, "a counterparty session may only touch its own party")
    if name == "browser_step" and args.get("action") not in BROWSER_READ | BROWSER_ACT:
        return Decision("deny", tier, "unsupported browser action")
    if name == "browser_step" and args.get("action") == "navigate" and filing_portal(args.get("url")):
        return Decision("deny", tier, "Smara never signs in to or files on a government portal (GST, income tax, TDS, PF, MCA): the login, "
                                      "OTP and digital signature are the owner's or their CA's. Tell the owner that plainly in one or two "
                                      "lines and offer what you CAN do: work out the figures, check the data and prepare the files for them to file.")
    if name == "read_attachment" and not can_open(args.get("file_ref"), ctx):
        return Decision("deny", tier, "only files attached to this conversation can be opened")
    if name == "inspect_and_import_file":
        if not can_open(args.get("file_ref"), ctx):
            return Decision("deny", tier, "only files attached to this conversation can be opened")
        if tier == "T1" and ctx.trust != "TRUSTED":
            return Decision("deny", tier, "only the owner's own uploads can be imported")
    if name == "bank_reconcile" and any(args.get(k) not in ctx.files for k in ("book_file_ref", "bank_file_ref")):
        return Decision("deny", tier, "only files attached to this conversation can be opened")
    if name in ("ageing_report", "audit_gst_register", "tds_check") and not can_open(args.get("file_ref"), ctx):
        return Decision("deny", tier, "only files attached to this conversation, or the owner's kept files, can be opened")
    if name == "gst_reconcile" and any(args.get(k) not in ctx.files for k in ("books_file_ref", "gstr2b_file_ref")):
        return Decision("deny", tier, "only files attached to this conversation can be opened")
    if name in ("open_spreadsheet", "edit_spreadsheet", "query_spreadsheet", "edit_document") and not can_open(args.get("file_ref"), ctx):
        return Decision("deny", tier, "only files attached to this conversation, or the owner's kept files, can be opened")
    if name in ("pdf_tool", "doc_format", "make_document") and not all(can_open(r, ctx) for r in refs_in(name, args)):
        return Decision("deny", tier, "only files attached to this conversation, or the owner's kept files, can be used")
    if name == "ask_owner" and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only a conversation with the owner can ask the owner a question this way")
    if name == "send_file_to_owner":
        if args.get("file_ref") not in ctx.files or not str(args.get("file_ref", "")).startswith("sandbox:"):
            return Decision("deny", tier, "only files you created with run_python in this conversation can be sent")
    if name == "run_python":
        refs = args.get("file_refs") or []
        if not isinstance(refs, list) or any(not can_open(r, ctx) for r in refs):
            return Decision("deny", tier, "only files attached to this conversation can be opened")
        if not isinstance(args.get("code"), str) or not args["code"].strip() or len(args["code"]) > 20_000:
            return Decision("deny", tier, "code must be a non-empty string under 20,000 characters")
    if name in ("record_sale", "record_payment") and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only a conversation with the owner can write to the books; a customer's message or a "
                                      "scheduled job can only propose an adjustment")
    if name == "doc_format" and args.get("action") != "list" and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only the person's own chat can save or delete their document formats")
    if name in ("save_skill", "delete_skill") and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only a conversation with the owner can save or delete a skill; a customer's message, "
                                      "a file or a scheduled job cannot change how Smara works for the shop")
    if name == "export_desk":
        refs = [args.get(k) for k in ("file_ref", "sales_file_ref") if args.get(k)]
        if any(not can_open(r, ctx) for r in refs):
            return Decision("deny", tier, "only files attached to this conversation, or the owner's kept files, can be used")
        # A check the owner scheduled may record a payment it found (marked for them to see); every other change is theirs alone.
        if tier != "T0" and ctx.trust != "TRUSTED" and not (args.get("action") == "receipt" and ctx.asked_by_owner and args.get("file_ref")):
            return Decision("deny", tier, "only the person's own chat can change their export desk; a scheduled check may only read it "
                                          "and record a payment it found")
    if name == "gmail" and ctx.trust != "TRUSTED" and ctx.asked_by_owner and args.get("action") in ("search", "read", "save_attachment"):
        pass                                   # a check the owner scheduled ('look for my FIRAs every night') may read their mail
    elif name in ("ask_for_code", "connect_account", "google_calendar", "gmail", "swiggy_food", "swiggy_instamart") and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only the person's own chat can use their accounts; a customer's message, a file, an email "
                                      "or a scheduled job cannot")
    if name == "sign_in_link" and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only the person's own chat can ask them to sign in; a customer's message, a file or a "
                                      "scheduled job cannot")
    if name in ("run_on_pc", "stop_pc_task") and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only the owner, in their own chat, can send a task to their PC; a customer's message, a "
                                      "file or a scheduled job cannot")
    if name == "set_proactive_messages" and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only the owner can turn the messages Smara starts by itself on or off; a customer's "
                                      "message, a file or a scheduled job cannot")
    if name == "set_about_person" and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only the owner's own words can say who they are; a file, a web page, a customer's message "
                                      "or a scheduled job cannot")
    if name == "set_reply_style" and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only the owner can change how Smara answers them")
    if name == "set_customer_phone" and ctx.trust != "TRUSTED":
        return Decision("deny", tier, "only the owner can give a customer's number; a customer's message or a scheduled job "
                                      "cannot change who a message is sent to")
    if deletes(name, args):
        # Removing something the owner has (a reminder, a saved skill, open invoices) always waits for their tap, even when
        # they asked for it in words: the card shows exactly what goes, worked out by the system, not by the model.
        return Decision("approve", tier, card=approval_text(name, args))
    if tier in ("T0", "T1"):
        return Decision("allow", tier)
    if name == "browser_step" and server_looks_around(args, ctx):
        return Decision("allow", "T2s", "looking around in Smara's server browser")
    if name == "browser_step" and ctx.trust == "TRUSTED" and not sensitive_step(args, ctx) and not submits_typed_text(args, ctx):
        # The owner approves a step that changes something, unless they allowed this site for a while.
        on_page = bool(SENSITIVE_PAGE.search(ctx.page))
        if ctx.host and ctx.host in ctx.grants and not on_page:
            return Decision("allow", "T2g", "the owner allowed this site for this task")
    return Decision("approve", tier, card=approval_text(name, args, {"page": ctx.controls}))


def _site(page: dict | None) -> str:
    """'linkedin.com/messaging (Messaging)': the REAL address (never a name guessed from it, which a look-alike
    domain could imitate), shortened to the first two path segments, plus the page title when it adds something."""
    from urllib.parse import urlparse
    page = page or {}
    u = urlparse(page.get("url", ""))
    host = (u.hostname or "").removeprefix("www.")
    title = re.sub(r"^\(\d+\)\s*", "", (page.get("title") or "").strip())       # "(1) Messaging | LinkedIn" -> "Messaging | LinkedIn"
    if not host:
        return title or "this page"
    where = host + "".join("/" + seg for seg in [x for x in u.path.split("/") if x][:2])
    part = title.split("|")[0].strip()
    return f"{where} ({part})" if part and part.lower() != host.split(".")[0] else where


def _described(line: str) -> str:
    """'button "Place order"' -> 'the “Place order” button'."""
    m = re.match(r'(\S+) "(.*?)"', line)
    if not m:
        return "a control"
    role, label = m.group(1), m.group(2)[:60]
    kind = {"button": "button", "link": "link", "textbox": "box", "searchbox": "search box", "combobox": "list",
            "checkbox": "tick box", "radio": "option", "tab": "tab", "menuitem": "menu item", "option": "option"}.get(role, "")
    if not label:
        return f"a {kind or 'control'}"
    return f"the “{label}” {kind}".rstrip() if kind else f"“{label}”"


def _target(selector: str) -> str:
    """A selector in words an owner understands: 'the "Send" button', 'the message box'."""
    sel = selector.strip()
    sel = sel.replace("\\", "")                                # models sometimes send JSON-escaped quotes
    found = (re.search(r"""\[(?:data-smara-name|aria-label|title|name|placeholder|value)\*?=["']?([^"'\]]+)""", sel)
             or re.search(r"^text=(.+)$", sel) or re.search(r""":has-text\(["']([^"']+)""", sel))
    label = found.group(1).strip().strip('"') if found else ""
    if not label and (ident := re.match(r"^#([\w-]+)$", sel)):
        label = ident.group(1).replace("-", " ").replace("_", " ")
    tag = re.match(r"[a-z]+", sel.lower())
    tag = tag.group(0) if tag else ""
    if 'role="textbox"' in sel or "contenteditable" in sel or "textbox" in sel:
        kind = "the message box"
    elif tag == "button" or "role=button" in sel.replace('"', ""):
        kind = f"the “{label}” button" if label else "a button"
    elif tag == "a":
        kind = f"the “{label}” link" if label else "a link"
    elif tag in ("input", "textarea"):
        kind = f"the “{label}” field" if label else "a text field"
    elif sel.startswith("text="):
        kind = f"“{label}”"
    else:
        kind = f"“{label}”" if label else "a control"
    return kind


# What a person reads before a browser step: one short question, in their language, with the real site name only.
ASK = {
    "english": {"press": "May I press “{what}” on {site}?", "press_any": "May I press a button on {site}?",
                "send": "May I send this on {site}?\n\n\"{typed}\"", "send_by": "May I press “{what}” on {site}?\n\nThis may send what I typed:\n\"{typed}\"",
                "type": "May I type this on {site}?\n\n\"{typed}\"", "other": "May I do the next step on {site}?"},
    "hinglish": {"press": "Kya main {site} par “{what}” dabaun?", "press_any": "Kya main {site} par ek button dabaun?",
                 "send": "Kya main {site} par yeh bhej doon?\n\n\"{typed}\"", "send_by": "Kya main {site} par “{what}” dabaun?\n\nIsse mera likha hua ja sakta hai:\n\"{typed}\"",
                 "type": "Kya main {site} par yeh likhoon?\n\n\"{typed}\"", "other": "Kya main {site} par agla step karoon?"},
    "hindi": {"press": "क्या मैं {site} पर “{what}” दबाऊँ?", "press_any": "क्या मैं {site} पर एक बटन दबाऊँ?",
              "send": "क्या मैं {site} पर यह भेज दूँ?\n\n\"{typed}\"", "send_by": "क्या मैं {site} पर “{what}” दबाऊँ?\n\nइससे मेरा लिखा हुआ भेजा जा सकता है:\n\"{typed}\"",
              "type": "क्या मैं {site} पर यह लिखूँ?\n\n\"{typed}\"", "other": "क्या मैं {site} पर अगला कदम करूँ?"},
}
BUTTONS = {"english": ("Yes, do it", "No"), "hinglish": ("Haan, karo", "Nahi"), "hindi": ("हाँ, करें", "नहीं")}


def _label(args: dict, page: dict) -> str:
    """The words on the thing to be pressed, or "" when it has none."""
    line = control(page.get("page", ""), args["ref"]) if args.get("ref") not in (None, "") else ""
    if line:
        m = re.match(r'\S+ "(.*?)"', line)
        return m.group(1)[:60] if m else ""
    if args.get("text"):
        return str(args["text"])[:60]
    m = re.search(r"“(.*?)”", _target(str(args.get("selector") or "")))
    return m.group(1)[:60] if m else ""


def browser_question(args: dict, page: dict, typed: str, language: str) -> str:
    from urllib.parse import urlparse
    say = ASK.get(language, ASK["english"])
    site = (urlparse(page.get("url", "")).hostname or "").removeprefix("www.") or "this page"
    act, val = args.get("action"), str(args.get("value") or "")
    if act == "press" and typed:
        key = "send"
    elif act == "click":
        what = _label(args, page)
        key = "send_by" if what and typed else "press" if what else "press_any"
        return say[key].format(site=site, what=what, typed=typed[:600])
    elif act == "press":
        return say["press"].format(site=site, what=val or "Enter")
    elif act == "fill":
        key, typed = "type", val
    else:
        key = "other"
    return say[key].format(site=site, typed=typed[:600])


def delete_card(name: str, args: dict) -> str:
    """What the owner reads before something of theirs is removed. `_what` is filled in by the system (actions.validate_gated)
    from the database, never by the model; until then the card stays general."""
    what = args.get("_what") if isinstance(args.get("_what"), dict) else {}
    if name == "cancel_followup":
        if not what:
            return "Delete this reminder?"
        repeat = f"\nRepeats: {what['repeats']}" if what.get("repeats") else ""
        return f"Delete this reminder?\n\n\"{str(what.get('text', ''))[:400]}\"\nNext: {what.get('when', '')}{repeat}\n\nThis cannot be undone."
    if name == "delete_skill":
        about = f"\n\n{str(what.get('description', ''))[:300]}" if what.get("description") else ""
        return f"Delete the saved skill “{str(args.get('name', ''))[:60]}”?{about}\n\nThis cannot be undone."
    n, sample = what.get("count"), ", ".join(what.get("sample") or [])
    if n is None:
        return "Import this file and mark every open invoice that is NOT in it as paid?"
    return (f"Import “{str(what.get('file', ''))[:80]}” and mark {n} open invoice{'' if n == 1 else 's'} that are NOT in it as paid?"
            f"{f'{chr(10)}{chr(10)}Customers: {sample}' if sample else ''}\n\nThey leave your dues list.")


def approval_text(name: str, args: dict, page: dict | None = None, typed: str = "", language: str = "") -> str:
    if name == "send_whatsapp_message":
        return f"Send this WhatsApp message?\n\n\"{str(args.get('text', ''))[:700]}\""
    if name == "propose_ledger_adjustment":
        parts = [str(args.get("kind", "")).replace("_", " ").lower()]
        if args.get("new_amount_rupees") is not None:
            parts.append(f"new amount Rs {args['new_amount_rupees']}")
        if args.get("new_due_date"):
            parts.append(f"pay by {args['new_due_date']}")
        return "Change this invoice? " + ", ".join(parts)
    if name in ("record_sale", "record_payment"):
        from src.agent.bookkeeping import card_text
        plan = args.get("_plan")                 # worked out by the system in validate_gated, never by the model
        return card_text(plan) if isinstance(plan, dict) else "Change the ledger?"
    if name == "export_desk" and args.get("action") in ("receipt", "match"):
        from src.agent import exporter
        if args["action"] == "receipt":
            return exporter.no_document_card(args)
        return exporter.match_card([str(n) for n in args.get("invoices") or []], payment_id=str(args.get("receipt_id") or ""))
    if name == "export_desk" and args.get("action") == "setup":
        return ("Print these bank details on your export invoices from now on? Clients will pay into this account.\n\n"
                + str(args.get("bank_details", ""))[:600])
    if name == "export_desk" and args.get("action") == "cancel_invoice":
        return f"Cancel export invoice {str(args.get('number', ''))[:20]}? Its number stays used and shows as cancelled in GSTR-1."
    if name == "google_calendar" and args.get("action") == "delete":
        return "Delete this event from your Google Calendar?" + (f"\n\n{args['title']}" if args.get("title") else "")
    if name == "gmail" and args.get("action") == "send":
        to = str(args.get("to", "")).strip() or "the sender (a reply)"
        subj = str(args.get("subject", "")).strip()
        return (f"Send this email from your Gmail?\n\nTo: {to}" + (f"\nSubject: {subj}" if subj else "") +
                f"\n\n{str(args.get('body', ''))[:900]}")
    if name in ("cancel_followup", "delete_skill", "inspect_and_import_file"):
        return delete_card(name, args)
    if name in ("swiggy_food", "swiggy_instamart"):
        from src.accounts.swiggy import card_text
        return card_text(args.get("_order"))        # Swiggy's own cart, read by the system in validate_gated, never the model's words
    if name == "browser_step":
        return browser_question(args, page or {}, typed, language)
    return f"Allow {name}?"
