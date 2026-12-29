"""New enquiries and replies from the owner's Gmail, read with the sign-in they already made. Off until the owner switches it
on, and then only mail that arrives afterwards.

For each new message, in code (no model reads it):
  * from someone in the book: their reply. It is saved on their record, their follow-up plan stops, and "answer them" goes on
    today's list. "Stop / unsubscribe" opts them out.
  * from the owner's website form (the sender the owner named): the Name / Email / Phone lines become a lead.
  * from a stranger asking about something: a lead, with the message saved.
  * anything automatic, promotional or not an enquiry: ignored, and nothing of it is kept.

What a message says is only ever saved as information. No words from it go into anything Smara sends.
"""
from __future__ import annotations

import base64
import datetime as dt
import email
import email.policy
import email.utils
import html
import json
import os
import re

from . import crm_pipeline, crm_plans, crm_templates
from .crm_store import CrmStore, email_of, name_key, phone10

FAKE_INBOX = "SMARA_CRM_FAKE_INBOX"          # tests and evals only: mail is read from this file, one JSON object a line
EVERY = 600                                  # seconds between checks
MAX_LEADS_A_CHECK = 30
MAX_MAIL_A_CHECK = 100
AUTOMATIC = re.compile(r"(no-?reply|do-?not-?reply|mailer-daemon|postmaster|notifications?@|newsletter|alerts?@|updates?@|billing@|support@.*(google|microsoft|amazon))", re.I)
ENQUIRY = re.compile(r"\b(enquir\w*|inquir\w*|interested|quotation|quote|pricing|price list|your (?:price|rates?|charges|fees?|services)|how much|demo|"
                     r"appointment|proposal|looking for|require(?:ment)?s?|need (?:help|a|an|your|some)|can you (?:help|share|send|do)|please (?:share|send) (?:details|price|rates?))\b", re.I)
STOP = re.compile(r"\b(unsubscribe|stop (?:mailing|emailing|messaging|sending)|do not (?:contact|email|message|mail)|remove me|don'?t (?:contact|email|message|mail) me|(?:mail|e-?mail|message|msg) mat (?:karo|kijiye|bhejo|bhejiye))\b", re.I)
QUOTED = re.compile(r"^\s*(>|On .{5,120} wrote:\s*$|-{2,}\s*(Original|Forwarded) Message|From: .+@)", re.I)
FORM_FIELDS = {"name": r"(?:full |your )?name", "email": r"(?:your )?e-?mail(?: id| address)?", "phone": r"(?:phone|mobile|contact|whats ?app)(?: no\.?| number)?",
               "message": r"(?:message|requirement|query|enquiry|comments?)", "city": r"(?:city|town)"}


def settings(store: CrmStore) -> dict:
    saved = store.setting("inbox", {}) or {}
    return {"on": bool(saved.get("on")), "since": float(saved.get("since") or 0), "form_from": list(saved.get("form_from") or []),
            "checked": float(saved.get("checked") or 0), "mark": float(saved.get("mark") or 0), "error": str(saved.get("error") or "")}


def configure(store: CrmStore, on=None, form_from=None) -> dict:
    """The owner's choice (an approved card or their own click). Switching it on starts from now: old mail is not read."""
    current = settings(store)
    if on is not None:
        if on and not current["on"]:
            current["since"], current["checked"], current["mark"], current["error"] = store.clock(), 0, 0, ""
        current["on"] = bool(on)
    if form_from is not None:
        current["form_from"] = sorted({email_of(a) for a in form_from if email_of(a)})[:5]
    store.set_setting("inbox", current)
    return current


def fresh_words(body: str) -> str:
    """The new part of a message: without the quoted thread under it."""
    lines = []
    for line in str(body or "").replace("\r", "").split("\n"):
        if QUOTED.match(line):
            break
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def form_fields(body: str) -> dict:
    """The Name: / Email: / Phone: lines of a website form's message."""
    found = {}
    for field, pattern in FORM_FIELDS.items():
        match = re.search(rf"^\s*\*?{pattern}\*?\s*[:\-–]\s*(.+?)\s*$", body, re.I | re.M)
        if match:
            found[field] = match[1].strip().strip("*").strip()[:300]
    return found


def _lead_name(store: CrmStore, name: str, address: str) -> str:
    """The sender's name, told apart from a record that already has that name (a stranger must not be folded into a client)."""
    clean = crm_templates.clean_free_text(str(name or "").strip().strip('"\''), 80) or address.split("@")[0].replace(".", " ").title()[:80]
    with store.connect() as db:
        taken = db.execute("SELECT 1 FROM clients WHERE name_key=? AND active=1", (name_key(clean),)).fetchone()
    return f"{clean} ({address})"[:120] if taken else clean


def _known(store: CrmStore, address: str) -> str:
    with store.connect() as db:
        row = db.execute("""SELECT c.id FROM contacts k JOIN clients c ON c.id=k.client_id WHERE k.email=? AND c.active=1
                            ORDER BY k.verified DESC, c.created LIMIT 1""", (address,)).fetchone()
    return row["id"] if row else ""


def _wrote_to_us(store: CrmStore, client_id: str, address: str) -> None:
    """They wrote from (or typed into the owner's form) this address: a routine may answer it with the welcome, if its card says so."""
    with store.connect() as db:
        db.execute("UPDATE contacts SET wrote_first=1 WHERE client_id=? AND email=?", (client_id, address))


def _add_lead(store: CrmStore, data: dict, note: str, out: dict) -> str:
    result = store.upsert_client({**data, "kind": "lead"}, source="email", verified=False)
    client_id = result["client"]
    store.add_note(client_id, note, kind="email", source="email")
    if result["created"]:
        crm_pipeline.move(store, client_id, "new", source="email")
        if crm_plans.auto(store):
            crm_plans.start(store, client_id, "new_enquiry")
        out["new_leads"].append({"client": client_id, "name": store.client(client_id)["name"]})
    return client_id


def read(store: CrmStore, mail: dict, own: str, form_from: list, out: dict) -> str:
    """One new message. Returns what was made of it."""
    display, address = email.utils.parseaddr(str(mail.get("from") or ""))
    address = email_of(address)
    headers = {str(k).lower(): str(v) for k, v in (mail.get("headers") or {}).items()}
    subject = re.sub(r"\s+", " ", str(mail.get("subject") or "")).strip()[:200]
    body = fresh_words(mail.get("body"))[:4000]
    if not address or (own and address == own):
        return "own or no sender"
    if address in form_from:
        fields = form_fields(body)
        wanted, phone = email_of(fields.get("email")), phone10(fields.get("phone"))
        if not fields.get("name") or not (wanted or phone):
            return "form message without a name and contact"
        client_id = _known(store, wanted) if wanted else ""
        if not client_id:
            data = {"name": _lead_name(store, fields["name"], wanted or phone), "email": wanted, "phone": phone, "city": fields.get("city", ""), "origin": "website"}
            client_id = _add_lead(store, data, f"Website enquiry: {fields.get('message') or subject}"[:1500], out)
        else:
            store.add_note(client_id, f"Website enquiry: {fields.get('message') or subject}"[:1500], kind="reply", source="email")
            out["replies"].append({"client": client_id, "name": store.client(client_id)["name"]})
        if wanted:
            _wrote_to_us(store, client_id, wanted)
        return "lead"
    client_id = _known(store, address)
    automatic = ("list-unsubscribe" in headers or headers.get("auto-submitted", "no").lower() != "no"
                 or headers.get("precedence", "").lower() in ("bulk", "list", "junk") or AUTOMATIC.search(address))
    if automatic:
        return "automatic"
    if client_id:
        store.add_note(client_id, f"{subject}\n{body}"[:1500], kind="reply", source="email")
        name = store.client(client_id)["name"]
        if STOP.search(f"{subject} {body[:300]}"):
            with store.connect() as db:
                db.execute("UPDATE contacts SET opted_out=1, updated=? WHERE client_id=? AND email=?", (store.clock(), client_id, address))
            crm_plans.stop(store, client_id, "they asked not to be messaged")
            out["opted_out"].append({"client": client_id, "name": name})
            return "opted out"
        crm_plans.stop(store, client_id, "they replied")
        client = store.client(client_id)
        if client["kind"] == "lead" and client["stage"] == "new":
            crm_pipeline.move(store, client_id, "contacted", source="email")
        store.add_follow_up(client_id, store.today().isoformat(), f"Answer their email: {subject or '(no subject)'}"[:200], "email", kind="task")
        out["replies"].append({"client": client_id, "name": name})
        return "reply"
    if not ENQUIRY.search(f"{subject} {body[:600]}"):
        return "not an enquiry"
    if len(out["new_leads"]) >= MAX_LEADS_A_CHECK:
        return "too many at once"
    client_id = _add_lead(store, {"name": _lead_name(store, display, address), "email": address, "origin": "email"}, f"{subject}\n{body}"[:1500], out)
    _wrote_to_us(store, client_id, address)
    return "lead"


def _fake(path: str, seen: set) -> tuple[str, list, bool]:
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return "", [], False
    mails = [json.loads(line) for line in lines if line.strip()]
    return "owner@firm.example", [m for m in mails if str(m.get("id")) not in seen], False


def _text_of(payload: dict) -> str:
    """The plain text of a Gmail message: its text part, else its HTML without tags."""
    plain, rich = [], []

    def walk(part, depth=0):
        data = (part.get("body") or {}).get("data")
        if data and not part.get("filename"):
            text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
            (plain if part.get("mimeType") == "text/plain" else rich if part.get("mimeType") == "text/html" else []).append(text)
        for child in (part.get("parts") or [])[:20] if depth < 6 else []:
            walk(child, depth + 1)

    walk(payload)
    return _readable(plain, rich)


def _readable(plain: list, rich: list) -> str:
    """The text parts of a message as one string: the plain text, else the HTML without its tags."""
    if plain:
        return "\n".join(plain)[:20000]
    page = re.sub(r"(?is)<(script|style).*?</\1>", " ", "\n".join(rich))
    page = re.sub(r"(?i)<(br|/p|/div|/tr|/li)[^>]*>", "\n", page)
    return html.unescape(re.sub(r"<[^>]+>", " ", page))[:20000]


def _gmail(after: float, seen: set) -> tuple[str, list, bool]:
    """(the owner's address, unread-by-the-desk messages oldest first, whether more are left for the next check)."""
    import httpx

    from .native_outreach import API, access_token, account
    credentials = account()                                   # "Connect Gmail ..." when the owner has not
    if credentials.get("password"):
        return _imap(credentials, after, seen)
    mails = []
    with httpx.Client(timeout=httpx.Timeout(20, connect=5), follow_redirects=False, trust_env=False) as client:
        headers = {"Authorization": "Bearer " + access_token(credentials, client)}
        params = {"q": f"in:inbox after:{int(after)} -category:promotions -category:social -from:me", "maxResults": 100}
        found = []
        for _page in range(6):                      # newest first: a night's mail can be more than one page
            listed = client.get(API + "/messages", headers=headers, params=params)
            listed.raise_for_status()
            body = listed.json()
            found += [str(entry.get("id") or "") for entry in body.get("messages", [])]
            if not body.get("nextPageToken"):
                break
            params["pageToken"] = body["nextPageToken"]
        unread = [identity for identity in reversed(found) if identity.isalnum() and identity not in seen]
        for identity in unread[:MAX_MAIL_A_CHECK]:
            full = client.get(f"{API}/messages/{identity}", headers=headers, params={"format": "full"})
            full.raise_for_status()
            payload = full.json().get("payload") or {}
            head = {str(h.get("name")): str(h.get("value")) for h in payload.get("headers") or []}
            lower = {k.lower(): v for k, v in head.items()}
            mails.append({"id": identity, "from": lower.get("from", ""), "subject": lower.get("subject", ""), "headers": head,
                          "body": _text_of(payload)})
    return str(credentials.get("email") or "").lower(), mails, len(unread) > MAX_MAIL_A_CHECK


PART_READ = 400_000                          # bytes of one message: the words come before the attachments
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _mail_of(identity: str, raw: bytes) -> dict:
    """One message as it came over IMAP, in the shape `read` takes. A part that cannot be decoded is left out."""
    message = email.message_from_bytes(raw, policy=email.policy.default)
    head = {}
    for name in message.keys():
        try:
            head[str(name)] = str(message[name])
        except Exception:  # noqa: BLE001 - a header the parser chokes on must not lose the whole message
            continue
    plain, rich = [], []
    for part in message.walk():
        try:
            kind = part.get_content_type()
            if part.is_multipart() or kind not in ("text/plain", "text/html") or part.get_filename():
                continue
            data = part.get_payload(decode=True) or b""
            try:
                text = data.decode(part.get_content_charset() or "utf-8", "replace")
            except LookupError:
                text = data.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - as above, for one part
            continue
        (plain if kind == "text/plain" else rich).append(text)
    lower = {k.lower(): v for k, v in head.items()}
    return {"id": identity, "from": lower.get("from", ""), "subject": lower.get("subject", ""), "headers": head,
            "body": _readable(plain, rich)}


def _imap(credentials: dict, after: float, seen: set) -> tuple[str, list, bool]:
    """`_gmail` for an app password: the same messages, over IMAP. The inbox is opened read-only, so nothing is marked."""
    from .native_mail_password import inbox_session

    own = str(credentials.get("email") or "").lower()
    day = dt.datetime.fromtimestamp(max(after - 86400, 0), dt.timezone.utc)       # SINCE counts whole days only
    since = f"{day.day:02d}-{MONTHS[day.month - 1]}-{day.year}"
    mails = []
    with inbox_session(credentials) as connection:
        if connection.select("INBOX", readonly=True)[0] != "OK":
            raise ValueError("Gmail could not be read")
        status, found = connection.uid("SEARCH", "SINCE", since, "X-GM-RAW",
                                       '"-category:promotions -category:social -from:me"')
        if status != "OK":
            raise ValueError("Gmail could not be read")
        numbers = [n.decode() for n in (found[0] or b"").split()]                  # oldest first
        unread = []
        for start in range(0, len(numbers), 200):
            status, lines = connection.uid("FETCH", ",".join(numbers[start:start + 200]), "(X-GM-MSGID INTERNALDATE)")
            if status != "OK":
                raise ValueError("Gmail could not be read")
            for line in lines:
                line = line[0] if isinstance(line, tuple) else line or b""
                uid, number = re.search(rb"\bUID (\d+)", line), re.search(rb"X-GM-MSGID (\d+)", line)
                arrived = re.search(rb'INTERNALDATE "([^"]+)"', line)
                if not (uid and number and arrived):
                    continue
                when = dt.datetime.strptime(arrived[1].decode().strip(), "%d-%b-%Y %H:%M:%S %z").timestamp()
                identity = format(int(number[1]), "x")       # the id the Gmail API gives this message
                if when > after and identity not in seen:
                    unread.append((int(uid[1]), identity))
        unread.sort()
        for uid, identity in unread[:MAX_MAIL_A_CHECK]:
            status, data = connection.uid("FETCH", str(uid), f"(BODY.PEEK[]<0.{PART_READ}>)")
            if status != "OK":
                raise ValueError("Gmail could not be read")
            raw = next((item[1] for item in data if isinstance(item, tuple)), None)
            if raw is not None:
                mails.append(_mail_of(identity, raw))
    return own, mails, len(unread) > MAX_MAIL_A_CHECK


def check(store: CrmStore, force: bool = False) -> dict:
    """Reads mail that arrived since intake was switched on and has not been read. At most every ten minutes unless forced."""
    out = {"checked": False, "new_leads": [], "replies": [], "opted_out": [], "other": 0, "error": ""}
    current = settings(store)
    if not current["on"]:
        return out
    if not force and store.clock() - current["checked"] < EVERY:
        return out
    after = max(current["since"], current["mark"] - 3600)     # an hour of overlap; what was read is skipped by its id
    with store.connect() as db:
        seen = {r["message_id"] for r in db.execute("SELECT message_id FROM mail_seen WHERE created>=?", (current["since"] - 86400,))}
    started = store.clock()
    try:
        fake = os.environ.get(FAKE_INBOX)
        own, mails, more = _fake(fake, seen) if fake else _gmail(after, seen)
    except Exception as error:  # noqa: BLE001 - offline, signed out or refused: said once on the page, tried again next time
        current.update(checked=store.clock(), error=(str(error) if isinstance(error, ValueError) else "Gmail could not be read")[:200])
        store.set_setting("inbox", current)
        out["error"] = current["error"]
        return out
    for mail in mails:
        try:
            outcome = read(store, mail, own, current["form_from"], out)
        except (ValueError, KeyError, TypeError):      # one message the book will not take must not stop all the later ones
            outcome = "could not be read"
        out["other"] += outcome not in ("lead", "reply", "opted out")
        with store.connect() as db:
            db.execute("INSERT OR IGNORE INTO mail_seen(message_id,outcome,created) VALUES(?,?,?)", (str(mail.get("id")), outcome, store.clock()))
    current.update(checked=store.clock(), error="", **({} if more else {"mark": started}))
    store.set_setting("inbox", current)
    out["checked"] = True
    return out
