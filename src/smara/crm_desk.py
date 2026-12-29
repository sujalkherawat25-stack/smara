"""The client desk at work: what Smara's client-relations employee does on its own clock, in code.

Every day (and whenever something arrives) it:
  1. reads new rows from the owner's lead sheets and looks at new files in the watched folder (`watch`),
  2. works out every client's coming filings and the documents each needs (`CrmStore.plan_filings`),
  3. finds what needs doing: due follow-ups, filings due soon, missing documents, stale leads, overdue fees (`findings`),
  4. makes the right message for each, from fixed templates (`compose`),
  5. sends it when an approved routine covers it; otherwise only that message waits for the owner (`decide`),
  6. tells the owner in a short report through their Smara chat on WhatsApp or Telegram (`report`).

It also reads new enquiries and replies from Gmail when the owner switched that on (crm_inbox) and moves each lead along its
follow-up plan (crm_plans) within minutes, under the same routines and asking the same way.

No model is involved in any of this, so a client's email or document can only ever be data. The model is used when the owner
chats with the employee, and its writes go through the same typed store.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

from . import crm_inbox, crm_pipeline, crm_plans, crm_quotes, crm_templates
from .crm_store import LEAD_STAGES, OLD_PLACEHOLDER, CrmStore, day, phone10
from .native_routines import RoutineStore, latest_occurrence, missed_between

DESK_ROUTINE = "Daily client check"
QUIET = (21, 8)                             # automatic messages wait from 9 pm to 8 am
LIVE_ITEMS = crm_plans.PLAN_ITEMS           # acted on within minutes, not only at the daily check
WAITING_ON_REPLY = (*LIVE_ITEMS, "lead_stale", "follow_up_due")   # what a reply from them makes pointless
ONCE_ITEMS = (*LIVE_ITEMS, "follow_up_due", "meeting_soon")        # made once, not once a week
FAKE_SEND = "SMARA_CRM_FAKE_SEND"          # tests and evals only: messages are written to this file and go nowhere
REPORT_SINK = "SMARA_CRM_FAKE_REPORT"      # tests and evals only: the owner's reports are written here, not to the server
DOC_WORDS = {
    "Purchase bills": r"purchase|pur\b|inward|bills? received", "Sales invoices / sales register": r"sales|outward|invoice register|gstr-?1",
    "Bank statement": r"bank|statement|passbook", "Expense bills": r"expense|exp\b", "Form 16 / salary details": r"form ?16|salary",
    "Interest certificates": r"interest", "Investment proofs (80C, 80D)": r"80c|80d|lic|ppf|elss|investment|insurance",
    "Capital gains statements": r"capital|gains|cg statement", "TDS challans for the quarter": r"challan|281",
    "Audited financial statements": r"audited|financials|balance ?sheet|p ?& ?l", "Credit and debit notes": r"credit note|debit note|cn\b|dn\b",
}


# ------------------------------------------------------------------------------------------------ importing the owner's sheets
HEADERS = {
    "name": r"^(client|customer|party|company|business|firm|lead|account)?\s*(name)?$|^(client|customer|party|company|business|firm|lead)\b",
    "contact_name": r"contact\s*(person|name)?|proprietor|owner|partner|director|person",
    "phone": r"phone|mobile|mob|whats\s*app|contact\s*no|cell",
    "email": r"e-?mail|mail id",
    "city": r"city|town|location|place",
    "gstin": r"gstin|gst\s*(no|number|in)",
    "pan": r"^pan|pan\s*(no|number)",
    "gst": r"gst\s*(type|filing|return|frequency|scheme)|return\s*type|filing\s*frequency|qrmp",
    "state": r"^state",
    "tds": r"^tds|deductor",
    "itr": r"^itr|income\s*tax|return\s*form",
    "advance_tax": r"advance",
    "entity": r"constitution|entity|type of (business|entity)|legal",
    "tags": r"tags?|segment|group|category",
    "stage": r"stage|status",
    "language": r"language|lang",
    "monthly_fee": r"fee|retainer",
    "invoice": r"invoice\s*(no|number|#)|bill\s*(no|number)",
    "invoice_date": r"invoice\s*date|bill\s*date|^date",
    "amount": r"^amount|invoice\s*amount|bill\s*amount|fees?\s*billed",
    "paid": r"paid|received",
    "due": r"due\s*(date|on)|^due$",
    "deal": r"deal|opportunity|service|requirement|interest(ed)? in",
    "value": r"value|quote|quotation|expected",
    "origin": r"source|how (did )?(you|they) (hear|know)|referred by|came from",
}


def map_headers(header: list[str]) -> dict:
    """Which of the owner's columns means what, by its name (not its position). The first good match wins."""
    taken, out = set(), {}
    order = ["origin", "gstin", "pan", "email", "phone", "invoice", "invoice_date", "contact_name", "monthly_fee", "advance_tax", "gst", "tds", "itr",
             "entity", "tags", "stage", "language", "city", "state", "amount", "paid", "due", "deal", "value", "name"]
    for field in order:
        pattern = re.compile(HEADERS[field], re.I)
        for column in header:
            text = re.sub(r"[_.]+", " ", str(column)).strip()
            if column not in taken and pattern.search(text):
                out[field] = column
                taken.add(column)
                break
    return out


def import_file(store: CrmStore, path: Path, kind: str = "client", source: str = "import") -> dict:
    """Adds the rows of the owner's Excel or CSV file to the client book. Importing the same file again adds nothing new."""
    from .docs_table import read_rows
    notes: list[str] = []
    header, rows = read_rows(Path(path), notes=notes)
    columns = map_headers(header)
    if "name" not in columns:
        raise ValueError("No column with the client's name in " + Path(path).name)
    added = merged = 0
    conflicts, skipped, invoices = [], 0, 0
    for row in rows:
        values = {field: row.get(column) for field, column in columns.items()}
        if not str(values.get("name") or "").strip():
            skipped += 1
            continue
        data = {**{k: v for k, v in values.items() if k not in ("invoice", "invoice_date", "amount", "paid", "due", "deal", "value")}, "kind": kind}
        try:
            result = store.upsert_client(data, source=source, verified=True)
        except ValueError:
            skipped += 1
            continue
        added += result["created"]
        merged += not result["created"]
        conflicts += [{**c, "client": result["client"]} for c in result["conflicts"]]
        if values.get("invoice") and values.get("amount") not in (None, ""):
            try:
                store.upsert_invoice(result["client"], str(values["invoice"]), values.get("invoice_date") or values.get("due") or store.today().isoformat(),
                                     values["amount"], values.get("due") or "", values.get("paid") or 0, source=source)
                invoices += 1
            except ValueError:
                pass
        if values.get("deal") and kind == "lead":
            try:
                stage = str(values.get("stage") or "new").lower()
                store.set_deal(result["client"], str(values["deal"]), stage if stage in LEAD_STAGES else "new", values.get("value"), source=source)
            except ValueError:
                pass
    return {"file": Path(path).name, "rows": len(rows), "added": added, "already_known": merged, "skipped": skipped,
            "invoices": invoices, "conflicts": conflicts[:30], "conflict_count": len(conflicts), "columns": columns, "notes": notes}


# ------------------------------------------------------------------------------------------------ what needs doing
def findings(store: CrmStore) -> list[dict]:
    """Everything the daily check finds, oldest due first. Outward items carry `template` and `ref`."""
    firm, today = store.firm(), store.today()
    iso = today.isoformat()
    items: list[dict] = []
    with store.connect() as db:
        for row in db.execute("""SELECT f.*, f.kind AS activity, c.name, c.kind AS kind FROM follow_ups f JOIN clients c ON c.id=f.client_id
                                 WHERE f.state='open' AND f.due<=? AND c.active=1 ORDER BY f.due""", (iso,)):
            # a call, a visit or a task is for the owner; a plain follow-up on a lead with no plan running gets a message
            outward = row["kind"] == "lead" and row["activity"] == "follow_up"
            items.append({"kind": "follow_up_due", "client": row["client_id"], "name": row["name"], "due": row["due"], "what": row["purpose"],
                          "ref": row["id"], **({"template": "lead_follow_up"} if outward else {})})
        filings = db.execute("""SELECT f.*, c.name FROM filings f JOIN clients c ON c.id=f.client_id WHERE f.state='pending' AND c.active=1
                                AND f.due<=? ORDER BY f.due""", ((today + dt.timedelta(days=max(firm["docs_before_days"], firm["deadline_days"]))).isoformat(),)).fetchall()
        for row in filings:
            missing = [d["item"] for d in db.execute("SELECT item FROM documents WHERE filing_id=? AND state='pending'", (row["id"],))]
            days_left = (dt.date.fromisoformat(row["due"]) - today).days
            if days_left < 0:
                items.append({"kind": "deadline_missed", "client": row["client_id"], "name": row["name"], "due": row["due"],
                              "what": f"{row['form']} for {row['period']} was due {row['due']} and is not marked filed", "ref": row["id"]})
                continue
            if missing and days_left <= firm["docs_before_days"]:
                items.append({"kind": "docs_missing", "client": row["client_id"], "name": row["name"], "due": row["due"], "ref": row["id"],
                              "what": f"{row['form']} ({row['period']}) needs: {', '.join(missing)}", "template": "doc_request",
                              "form": row["form"], "period": row["period"], "missing": missing})
            elif days_left <= firm["deadline_days"]:
                items.append({"kind": "deadline_soon", "client": row["client_id"], "name": row["name"], "due": row["due"], "ref": row["id"],
                              "what": f"{row['form']} for {row['period']} is due {row['due']}; documents are in"})
        tomorrow = (today + dt.timedelta(days=1)).isoformat()
        for row in db.execute("""SELECT f.*, c.name FROM follow_ups f JOIN clients c ON c.id=f.client_id WHERE f.state='open' AND f.kind='meeting'
                                 AND f.due=? AND c.active=1""", (tomorrow,)):
            items.append({"kind": "meeting_soon", "client": row["client_id"], "name": row["name"], "due": row["due"], "ref": row["id"],
                          "what": f"meeting tomorrow{' at ' + row['at_time'] if row['at_time'] else ''}: {row['purpose']}", "template": "meeting_reminder"})
        stale_before = store.clock() - firm["stale_lead_days"] * 86400
        for row in db.execute("""SELECT c.* FROM clients c WHERE c.kind='lead' AND c.active=1 AND c.stage IN ('new','contacted','qualified','proposal','negotiation')
                                 AND COALESCE(c.last_touch, c.created) < ? AND NOT EXISTS (SELECT 1 FROM follow_ups f WHERE f.client_id=c.id
                                 AND f.state='open') AND NOT EXISTS (SELECT 1 FROM plan_runs p WHERE p.client_id=c.id AND p.state='running')""",
                              (stale_before,)):
            deal = db.execute("SELECT title FROM deals WHERE client_id=? AND stage NOT IN ('won','lost') ORDER BY updated DESC LIMIT 1", (row["id"],)).fetchone()
            last = row["last_touch"] or row["created"]
            items.append({"kind": "lead_stale", "client": row["id"], "name": row["name"], "due": iso, "ref": f"stale:{int(last)}",
                          "what": f"no touch for {int((store.clock() - last) // 86400)} days", "template": "lead_follow_up",
                          "topic": topic_of(deal["title"]) if deal else ""})
        for row in db.execute("""SELECT i.*, c.name FROM invoices i JOIN clients c ON c.id=i.client_id WHERE i.amount-i.paid>0.5 AND c.active=1
                                 AND i.due<=? ORDER BY i.due""", ((today - dt.timedelta(days=firm["fee_after_days"])).isoformat(),)):
            late = (today - dt.date.fromisoformat(row["due"])).days
            items.append({"kind": "fee_overdue", "client": row["client_id"], "name": row["name"], "due": row["due"], "ref": row["number"],
                          "what": f"invoice {row['number']}: {crm_templates.rupees(row['amount'] - row['paid'])} unpaid, {late} days late",
                          "template": "fee_reminder", "amount": round(row["amount"] - row["paid"], 2), "late": late,
                          "invoice": row["number"], "invoice_date": row["date"]})
    items += crm_plans.due(store)
    return sorted(items, key=lambda i: (i["due"], i["kind"], i["name"]))


def item_key(item: dict, firm: dict, today: dt.date) -> str:
    """The outbox key of an item's message: the same reminder is made once per window, never twice."""
    window = 100_000 if item["kind"] in ONCE_ITEMS else {"fee_overdue": firm["fee_every_days"], "docs_missing": 5, "lead_stale": 7}.get(item["kind"], 7)
    return f"{item['kind']}:{item['client']}:{item['ref']}:{today.toordinal() // max(1, window)}"


HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "shri", "smt", "ca", "adv", "er"}


def first_name(name: str) -> str:
    """The first name out of whatever a stranger typed as theirs: a single word of letters, else "Sir/Madam"."""
    for word in str(name or "").split():
        if word.rstrip(".").lower() in HONORIFICS:
            continue
        if 2 <= len(word) <= 20 and all(unicodedata.category(c)[0] in "LM" for c in word):
            return word
        break
    return "Sir/Madam"


def topic_of(title: str) -> str:
    """What a follow-up is about, in words that read well to the client: the deal's name, or "your enquiry" for an unnamed one."""
    return "your enquiry" if title == "Enquiry" else crm_templates.clean_free_text(title)


# ------------------------------------------------------------------------------------------------ making a message
def compose(store: CrmStore, template: str, client_id: str, item: dict | None = None, channel: str = "") -> dict | None:
    """The message this template means for this client today, or None when there is nothing to say (no overdue fee, no open deal).
    Fields come only from the client book; recipient is the client's saved address for the chosen channel."""
    client = store.client(client_id)
    contact = next((c for c in sorted(client["contacts"], key=lambda c: (-c["verified"], c["opted_out"])) if not c["opted_out"]), None)
    if contact is None:
        return None
    firm = store.firm()
    item = dict(item or {})
    today = store.today()
    if template == "fee_reminder" and "invoice" not in item:
        overdue = [o for o in store.outstanding() if o["client"] == client_id and o["overdue"]]
        if not overdue:
            return None
        first = overdue[0]
        item.update(invoice=first["invoice"], invoice_date=first["date"], amount=first["outstanding"], due=first["due"],
                    late=(today - dt.date.fromisoformat(first["due"])).days, ref=first["invoice"])
    if template in ("doc_request", "deadline_reminder") and "form" not in item:
        upcoming = [f for f in store.filings(client_id, days_ahead=30) if f["due"] >= today.isoformat() and (f["missing"] or template == "deadline_reminder")]
        if not upcoming:
            return None
        first = upcoming[0]
        item.update(form=first["form"], period=first["period"], due=first["due"], missing=first["missing"], ref=first["filing"])
    if template == "lead_follow_up" and not item.get("topic"):
        deal = next((d for d in client["deals"] if d["stage"] not in ("won", "lost")), None)
        item["topic"] = topic_of(deal["title"]) if deal else "our discussion"
    nice = lambda iso: dt.date.fromisoformat(iso).strftime("%d %b %Y")  # noqa: E731
    greeting = contact["name"] or client["name"]
    if contact.get("wrote_first") and not contact["verified"]:
        greeting = first_name(greeting)          # they chose that name: one plain word of it, never a sentence or a link
    fields = {"name": greeting, "firm": firm["name"]}
    attachment = ""
    if template in ("quote_send", "quote_follow_up"):
        quote_number = str(item.get("quote") or "")
        quote_record = crm_quotes.get(store, quote_number) if quote_number else crm_quotes.latest(store, client_id)
        if quote_record is None or quote_record["client_id"] != client_id or quote_record["state"] not in ("draft", "sent"):
            return None
        if template == "quote_follow_up" and quote_record["state"] != "sent":
            return None
        fields.update(number=quote_record["number"], total=crm_templates.rupees(quote_record["total"]), valid_until=nice(quote_record["valid_until"]),
                      lines=crm_quotes.lines_text(quote_record))
        item.update(amount=quote_record["total"], ref=quote_record["number"])
        attachment = crm_quotes.current_pdf(store, quote_record) if template == "quote_send" else ""
    elif template in ("meeting_invite", "meeting_reminder"):
        meeting = next((f for f in client["open_follow_ups"] if f["kind"] == "meeting" and f["due"] >= today.isoformat()
                        and (template == "meeting_invite" or f["id"] == item.get("ref", f["id"]))), None)
        if meeting is None:
            return None
        fields.update(date=nice(meeting["due"]), time=meeting["at_time"] or "a time we will confirm")
        item.update(ref=meeting["id"])
        if template == "meeting_invite" and meeting["at_time"]:
            attachment = str(_invite(store, meeting, client["name"]))
    if template in ("doc_request", "deadline_reminder"):
        due = dt.date.fromisoformat(item["due"])
        ask_by = max(today + dt.timedelta(days=1), due - dt.timedelta(days=3))
        fields.update(form=item["form"], period=item["period"], due=nice(item["due"]), ask_by=ask_by.strftime("%d %b"),
                      items="\n".join(f"- {need}" for need in item.get("missing") or []))
    elif template == "fee_reminder":
        fields.update(invoice=item["invoice"], invoice_date=nice(item["invoice_date"]), amount=crm_templates.rupees(item["amount"]),
                      due=nice(item["due"]), days=item.get("late", 0), pay_line=firm["pay_line"] or " ")
    elif template == "lead_follow_up":
        fields.update(topic=item.get("topic") or "our discussion")
    message = crm_templates.render(template, client["language"], fields)
    channel = channel or ("email" if contact["email"] else "whatsapp")
    recipient = contact["email"] if channel == "email" else contact["phone"]
    if not recipient:
        return None
    return {**message, "client": client, "contact": contact, "channel": channel, "recipient": recipient,
            "amount": float(item.get("amount") or 0), "ref": item.get("ref", ""), "attachment": attachment}


def _meeting_title(business: str, client_name: str) -> str:
    title = f"Meeting: {business} and {client_name}" if business else "Meeting"
    return re.sub(r"[\r\n,;\\]+", " ", title)[:120]


def _invite(store: CrmStore, meeting: dict, client_name: str) -> Path:
    """A calendar file for one meeting, attached to the invite email (times are the PC's local time)."""
    folder = store.path.parent / "invites"
    folder.mkdir(parents=True, exist_ok=True)
    begins = dt.datetime.fromisoformat(f"{meeting['due']}T{meeting['at_time']}:00")
    stamp = lambda moment: moment.strftime("%Y%m%dT%H%M%S")  # noqa: E731
    title = _meeting_title(store.firm()["name"], client_name)
    path = folder / f"meeting-{meeting['id']}.ics"
    path.write_text("\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Smara//Client desk//EN", "BEGIN:VEVENT",
                                 f"UID:{meeting['id']}@smara.local", f"DTSTAMP:{stamp(dt.datetime.fromtimestamp(store.clock()))}",
                                 f"DTSTART:{stamp(begins)}", f"DTEND:{stamp(begins + dt.timedelta(minutes=30))}", f"SUMMARY:{title}",
                                 "END:VEVENT", "END:VCALENDAR", ""]), encoding="utf-8", newline="")
    return path


# ------------------------------------------------------------------------------------------------ drafts from before
# Up to 0.2.77 a desk with no business name signed as "Your CA firm". What was drafted then and can still reach a client (a
# message waiting, a WhatsApp link not pressed yet, an open quotation) says the saved name instead, or none.
def _as_now(store: CrmStore, words: str) -> str:
    name = store.firm()["name"]
    return words.replace(OLD_PLACEHOLDER, name) if name else crm_templates.without_name(words, OLD_PLACEHOLDER)


def _redraft(store: CrmStore, message: dict) -> dict:
    """One stored message and its attached file, put right. The file goes first: if it cannot be changed, the words keep the
    old name too, so the next attempt to send finds it again and nothing goes meanwhile."""
    if OLD_PLACEHOLDER not in message["subject"] + message["text"]:
        return message
    attached = Path(message["attachment"]) if message["attachment"] else None
    if attached and message["template"] == "quote_send" and message["ref"]:
        crm_quotes.current_pdf(store, crm_quotes.get(store, message["ref"]))
    elif attached and attached.suffix == ".ics" and attached.is_file():
        client_name = store.client(message["client_id"])["name"]
        summary = "SUMMARY:" + _meeting_title(store.firm()["name"], client_name)
        invite = attached.read_bytes().decode("utf-8")
        attached.write_bytes(re.sub(r"SUMMARY:[^\r\n]*", lambda _m: summary, invite).encode("utf-8"))
    subject, text = _as_now(store, message["subject"]), _as_now(store, message["text"])
    detail = re.sub(r"\?text=[^\s)]+", lambda _m: "?text=" + quote(text), message["detail"])          # the WhatsApp link
    with store.connect() as db:
        db.execute("UPDATE outbox SET subject=?, text=?, detail=? WHERE id=?", (subject, text, detail, message["id"]))
    return store.message(message["id"])


def redraft_old(store: CrmStore, routines: RoutineStore) -> None:
    """Puts right everything drafted before that the owner can still see or send. Cheap when there is nothing to do."""
    with store.connect() as db:
        rows = [dict(r) for r in db.execute("""SELECT * FROM outbox WHERE state IN ('queued','approved','held','asked','handed_over')
                                               AND instr(subject || text, ?) > 0""", (OLD_PLACEHOLDER,))]
    for row in rows:
        try:
            _redraft(store, row)
        except (ValueError, OSError):
            pass                                            # a file is open elsewhere: tried again, and checked before any send
    for ask in routines.asks():
        what = ask["what"]
        if OLD_PLACEHOLDER in f"{what.get('subject')}{what.get('text')}":
            routines.restate(ask["id"], {**what, **{k: _as_now(store, what.get(k) or "") for k in ("subject", "text")}})
    crm_quotes.renew_old_pdfs(store)


# ------------------------------------------------------------------------------------------------ sending
def after_sent(store: CrmStore, item: dict, message: dict) -> None:
    """A message went: the client was touched today, a follow-up it answered is done, the lead moves along and its plan too."""
    with store.connect() as db:
        db.execute("UPDATE clients SET last_touch=?, updated=? WHERE id=?", (store.clock(), store.clock(), message["client_id"]))
        if item.get("kind") == "follow_up_due" and item.get("ref"):
            db.execute("UPDATE follow_ups SET state='done', done_at=? WHERE id=? AND state='open'", (store.clock(), item["ref"]))
    template = message.get("template") or ""
    _plan_step_done(store, message["client_id"], template)
    if template == "quote_send":
        number = str(message.get("ref") or "")
        if number:
            crm_quotes.mark_sent(store, number)
    elif template in ("lead_welcome", "lead_follow_up", "lead_last_call"):
        client = store.client(message["client_id"])
        if client["kind"] == "lead" and client["stage"] == "new":
            crm_pipeline.move(store, client["id"], "contacted")


def _plan_step_done(store: CrmStore, client_id: str, template: str) -> None:
    """The running plan was waiting for this message (sent, or turned down by the owner): it goes to its next step."""
    run = crm_plans.running(store, client_id)
    step = crm_plans.step_of(run) if run else None
    if step and step[1] == "send" and step[2] == template:
        crm_plans.advance(store, run["id"], run["step"])


ENQUIRY_CHASING = ("lead_new", "lead_step", "lead_stale", "follow_up_due")   # pointless once you deal with them yourself


def engaged(store: CrmStore, routines: RoutineStore, client_id: str, why: str) -> None:
    """The owner is dealing with them now (a meeting, a quotation): the first-enquiry steps and anything of them still waiting
    stop. A new client's welcome and a sent quotation's follow-up are still wanted."""
    run = crm_plans.running(store, client_id)
    if run and run["plan"] == "new_enquiry":
        crm_plans.stop(store, client_id, why)
    drop_waiting(store, routines, client_id, why, ENQUIRY_CHASING)


def wrote_yourself(store: CrmStore, routines: RoutineStore, client_id: str, template: str) -> None:
    """You sent a quotation or an invite yourself: the enquiry chasing is pointless now, and so is an older quotation's."""
    if template in ("quote_send", "meeting_invite"):
        drop_waiting(store, routines, client_id, "You wrote to them", ENQUIRY_CHASING + (("quote_follow",) if template == "quote_send" else ()))


def quote_answered(store: CrmStore, routines: RoutineStore, client_id: str, result: dict) -> None:
    """The client said yes or no: nothing about that quotation may still be waiting to go. Another one still being
    followed up on the same deal keeps its own."""
    if not (result.get("deal_still_open") and crm_plans.running(store, client_id)):
        drop_waiting(store, routines, client_id, "They answered the quotation")


def drop_waiting(store: CrmStore, routines: RoutineStore, client_id: str, why: str, kinds: tuple = WAITING_ON_REPLY) -> int:
    """Messages still waiting for the owner that no longer make sense (they replied, asked us to stop, or you took over).
    A dropped question is never put again, so a plan that was waiting on one goes to its next step instead of stalling."""
    run = crm_plans.running(store, client_id)
    step = crm_plans.step_of(run) if run else None
    waiting_on = f"{step[3]}:{client_id}:{run['id']}:{run['step']}:" if step and step[1] == "send" and step[3] in kinds else ""
    stalled = bool(waiting_on) and any(ask["item"].startswith(waiting_on) for ask in routines.asks())
    dropped = 0
    for kind in kinds:
        dropped += routines.replace_older(f"{kind}:{client_id}:%", "")
        with store.connect() as db:
            db.execute("UPDATE outbox SET state='skipped', detail=?, updated=? WHERE client_id=? AND kind=? AND state='asked'",
                       (why, store.clock(), client_id, kind))
    if stalled:
        crm_plans.advance(store, run["id"], run["step"])
    return dropped


ONCE_STATES = {"sent": "already went", "handed_over": "is already waiting for you on WhatsApp", "unknown": "may already have gone",
               "queued": "is already on its way", "sending": "is already on its way", "approved": "is already on its way",
               "asked": "is already waiting for your answer", "held": "is already waiting to go"}


def drop_asked(store: CrmStore, routines: RoutineStore, client_id: str, template: str, keep: str = "") -> int:
    """The owner just sent this message themself: the same one still waiting for their OK is not asked any more."""
    with store.connect() as db:
        rows = db.execute("SELECT id,key FROM outbox WHERE client_id=? AND template=? AND state='asked' AND id!=?", (client_id, template, keep)).fetchall()
        db.executemany("UPDATE outbox SET state='skipped', detail='You sent it yourself', updated=? WHERE id=?",
                       [(store.clock(), row["id"]) for row in rows])
    for row in rows:
        routines.replace_older(row["key"], "")
    return len(rows)


def chat_send(store: CrmStore, message: dict, template: str) -> tuple[str, dict | None]:
    """The key for a message the owner asks for in a chat or job, and the same message already there today, if any.
    The same words to the same address on the same day are one message whichever chat or job asks, so two chats (or a job
    handed out twice) never send it twice. Only one that failed or that the owner turned down may be asked for again."""
    words = f"{message['channel']}|{message['recipient']}|{message['subject']}|{message['text']}"
    key = f"chat:{message['client']['id']}:{template}:{hashlib.sha256(words.encode('utf-8')).hexdigest()[:16]}:{store.today().isoformat()}"
    earlier = store.message_by_key(key)
    while earlier and earlier["state"] not in ONCE_STATES:          # failed or declined: a new try gets its own key
        key = f"{key}:{earlier['id']}"
        earlier = store.message_by_key(key)
    return key, earlier


def once_note(earlier: dict, name: str) -> str:
    at = dt.datetime.fromtimestamp(float(earlier.get("sent_at") or earlier.get("created") or time.time())).strftime("%H:%M")
    return f"This exact message to {name} at {earlier['recipient']} {ONCE_STATES[earlier['state']]} today ({at}). It is not sent again."


def deliver(store: CrmStore, message_id: str) -> dict:
    """Sends one queued message once. Email goes through the owner's connected Gmail; WhatsApp becomes a tap-to-send link for
    the owner (Smara does not drive WhatsApp by itself). A send that may have happened is never repeated."""
    message = store.message(message_id)
    if message["state"] in ("sent", "handed_over", "unknown", "failed", "skipped"):
        return message
    if not store.set_message_state(message_id, "sending", only_from=("queued", "asked", "held", "approved")):
        return store.message(message_id)
    try:
        message = _redraft(store, store.message(message_id))          # whichever way it got here, no stand-in name goes out
    except (ValueError, OSError) as error:
        store.set_message_state(message_id, "failed", str(error)[:300], only_from=("sending",))
        return store.message(message_id)
    fake = os.environ.get(FAKE_SEND)
    if fake:
        with open(fake, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"id": message_id, "key": message["key"], "channel": message["channel"], "to": message["recipient"],
                                     "subject": message["subject"], "text": message["text"], "routine": message["routine_id"],
                                     "attachment": Path(message["attachment"]).name if message["attachment"] else "",
                                     "at": store.clock()}, ensure_ascii=False) + "\n")
        store.set_message_state(message_id, "sent", "Delivered to the test outbox", only_from=("sending",))
        return store.message(message_id)
    if message["channel"] == "whatsapp":
        link = f"https://wa.me/91{phone10(message['recipient'])}?text={quote(message['text'])}"
        also = f" (attach {message['attachment']} yourself)" if message["attachment"] else ""
        store.set_message_state(message_id, "handed_over", "Ready for you to send on WhatsApp: " + link + also, only_from=("sending",))
        return store.message(message_id)
    try:
        sent = _gmail_send(message)
    except ValueError as error:
        store.set_message_state(message_id, "failed", str(error)[:300], only_from=("sending",))
        return store.message(message_id)
    except Exception:  # noqa: BLE001 - the network may have taken it: never claim either way, never resend
        store.set_message_state(message_id, "unknown", "Sending was cut off; it may or may not have gone. Not sent again.", only_from=("sending",))
        return store.message(message_id)
    store.set_message_state(message_id, "sent" if sent else "failed", "Gmail accepted it" if sent else "Gmail refused it", only_from=("sending",))
    return store.message(message_id)


def _gmail_send(message: dict) -> bool:
    import base64
    from email.message import EmailMessage
    import httpx
    from . import native_mail_password
    from .native_outreach import API, access_token, account
    credentials = account()                       # "Connect Gmail before sending" when the owner has not connected it
    with httpx.Client(timeout=httpx.Timeout(15, connect=5), follow_redirects=False, trust_env=False) as client:
        token = "" if credentials.get("password") else access_token(credentials, client)
        mail = EmailMessage()
        mail["From"], mail["To"], mail["Subject"] = credentials["email"], message["recipient"], message["subject"]
        mail["Message-ID"] = f"<smara-crm-{message['id']}@smara.local>"
        mail.set_content(message["text"])
        file = Path(message["attachment"]) if message.get("attachment") else None
        if file:
            if not file.is_file() or file.stat().st_size > 5_000_000:
                raise ValueError("The file to attach is missing or too big")
            maintype, subtype = ("application", "pdf") if file.suffix.lower() == ".pdf" else ("text", "calendar")
            mail.add_attachment(file.read_bytes(), maintype=maintype, subtype=subtype, filename=file.name)
        if credentials.get("password"):
            return native_mail_password.send(credentials, mail)
        raw = base64.urlsafe_b64encode(mail.as_bytes()).decode()
        reply = client.post(API + "/messages/send", headers={"Authorization": "Bearer " + token}, json={"raw": raw})
    if reply.status_code == 200:
        return True
    if 400 <= reply.status_code < 500:
        return False
    raise RuntimeError("uncertain")


# ------------------------------------------------------------------------------------------------ deciding, item by item
def desk_routine(routines: RoutineStore, employee: str = "") -> dict | None:
    return next((r for r in routines.all() if r["system"] and (not employee or r["employee"] == employee)), None)


def ensure_desk(routines: RoutineStore, employee: str, employee_name: str, at: str = "09:00") -> dict:
    """The employee's own daily check, made when they are hired: internal steps only (plan filings, check the book, report to the
    owner), so it needs no card. Every message it finds to send still goes under a routine the owner approved, or is asked.
    Hiring again after letting them go finds the old check and turns it back on rather than making a second one."""
    desk = desk_routine(routines, employee)
    if desk is not None:
        return desk if desk["state"] == "active" else routines.set_state(desk["id"], "active")
    return routines.draft(name=DESK_ROUTINE, employee=employee, employee_name=employee_name, kind="crm",
                          trigger={"every": "day", "at": at},
                          steps=[{"tool": "crm_plan_filings"}, {"tool": "crm_sweep"}, {"tool": "crm_report"}],
                          scope={"tools": ["crm_plan_filings", "crm_sweep", "crm_report"]}, system=True, state="active")


def counts_for(store: CrmStore, routine_id: str, run_id: str) -> dict:
    start = dt.datetime.combine(store.today(), dt.time()).timestamp()
    with store.connect() as db:
        run = db.execute("SELECT COUNT(*) FROM outbox WHERE routine_id=? AND run_id=? AND state IN ('sent','handed_over','sending','unknown')", (routine_id, run_id)).fetchone()[0]
        today = db.execute("SELECT COUNT(*) FROM outbox WHERE routine_id=? AND state IN ('sent','handed_over','sending','unknown') AND updated>=?", (routine_id, start)).fetchone()[0]
    return {"sent_run": run, "sent_day": today}


def decide(store: CrmStore, routines: RoutineStore, message: dict, item: dict, run: dict, candidates: list[dict]) -> dict:
    """Queues one message and either sends it under the first routine that covers it, or asks the owner about this item only."""
    firm, today = store.firm(), store.today()
    key = item.get("key") or item_key(item, firm, today)
    queued = store.queue_message({"key": key, "kind": item["kind"], "client_id": message["client"]["id"], "contact_id": message["contact"]["id"],
                                  "channel": message["channel"], "recipient": message["recipient"], "subject": message["subject"],
                                  "text": message["text"], "template": message["template"], "fingerprint": message["fingerprint"],
                                  "amount": message["amount"], "run_id": run["id"], "state": "queued", "ref": message.get("ref", ""),
                                  "attachment": message.get("attachment", "")})
    waiting = queued.get("repeat") and queued["state"] == "asked"      # asked before and not answered: a routine approved since may take it
    if queued.get("repeat") and queued["state"] not in ("queued", "asked"):
        return {"outcome": "already", "message": queued["id"], "state": queued["state"]}
    action = {"tool": "crm_send", "kind": item["kind"], "template": message["template"], "fingerprint": message["fingerprint"],
              "channel": message["channel"], "client": message["client"], "contact": message["contact"], "recipient": message["recipient"],
              "amount": message["amount"], "replied": store.last_reply_after_last_message(message["client"]["id"])}
    reasons = []
    for routine in candidates:
        verdict, why = routines.covers(routine, action, counts_for(store, routine["id"], run["id"]))
        if verdict == "ok":
            store.set_message_state(queued["id"], "queued", f"Covered by your routine \"{routine['name']}\"", routine_id=routine["id"])
            with store.connect() as db:
                db.execute("UPDATE outbox SET run_id=? WHERE id=?", (run["id"], queued["id"]))
            sent = deliver(store, queued["id"])
            if waiting:
                routines.settle(key, f"Done by your routine \"{routine['name']}\"")
            if sent["state"] in ("sent", "handed_over"):
                after_sent(store, item, sent)
            routines.log("message_" + sent["state"], routine["id"], f"{message['client']['name']} <{message['recipient']}>",
                         detail={"subject": message["subject"], "channel": message["channel"], "kind": item["kind"]}, outcome=sent["detail"])
            return {"outcome": "done" if sent["state"] in ("sent", "handed_over") else sent["state"], "message": queued["id"],
                    "state": sent["state"], "routine": routine["id"]}
        reasons.append(why if verdict == "ask" else "never covered by a routine: " + why)
    if waiting:
        if reasons:
            routines.reword(key, reasons[0])        # the owner sees today's reason, not the one from the first day it asked
        return {"outcome": "already", "message": queued["id"], "state": "asked"}          # still waits for the owner; never asked twice
    why = reasons[0] if reasons else "no routine covers this yet"
    replace_older(store, routines, key)
    store.set_message_state(queued["id"], "asked", "Waits for your OK: " + why, only_from=("queued",))
    owner = run.get("routine_id") or ""
    asked = routines.ask(owner, run["id"], key, why, {"message": queued["id"], "client": message["client"]["name"], "to": message["recipient"],
                                                       "channel": message["channel"], "subject": message["subject"], "kind": item["kind"],
                                                       "template": message["template"], "amount": message["amount"], "text": message["text"][:1500]})
    return {"outcome": "asked", "message": queued["id"], "ask": asked["id"], "why": why}


def replace_older(store: CrmStore, routines: RoutineStore, key: str) -> int:
    """The same reminder from an earlier window (or an earlier run of the routine) that still waits for the owner is replaced by
    this one: the owner sees one question per bill, filing or lead, never a pile of old ones. Returns how many were replaced."""
    if key.startswith("routine:"):
        pattern = f"routine:{key.split(':')[1]}:%:{key.rsplit(':', 1)[1]}"
    elif key.count(":") >= 3:
        pattern = key.rsplit(":", 1)[0] + ":%"
    else:
        return 0
    with store.connect() as db:
        db.execute("UPDATE outbox SET state='skipped', detail='Replaced by a newer reminder', updated=? WHERE key LIKE ? AND key!=? AND state='asked'",
                   (store.clock(), pattern, key))
    return routines.replace_older(pattern, key)


# ------------------------------------------------------------------------------------------------ the daily check
def sweep(store: CrmStore, routines: RoutineStore, occurrence: str = "", employee: str = "", skipped: int = 0, to_phone: bool = True) -> dict:
    """One daily check: plan filings, find items, act on each (internal at once, outward under a routine or asked), report.
    Run once per occurrence; a second call for the same occurrence resumes it and sends nothing twice. `to_phone` False: the
    owner started it at the PC and reads the result there, so the report is not sent to their phone as well."""
    desk = desk_routine(routines, employee)
    if desk is None or desk["state"] != "active":
        return {"skipped": "the daily check is " + (desk["state"] if desk else "not set up")}
    occurrence = occurrence or dt.datetime.fromtimestamp(store.clock()).replace(second=0, microsecond=0).isoformat()
    run, resumed = routines.start_run(desk, occurrence, skipped)
    if run["state"] != "running":
        return {"skipped": "already done", "run": run["id"]}
    store.interrupted_sends()
    planned = store.plan_filings()
    expired = crm_quotes.expire(store)
    found = findings(store)
    tally = act(store, routines, desk, run, found)
    gone = routines.expire(desk["id"], {item["key"] for item in found})        # questions about things no longer due: not waiting any more
    if gone:
        with store.connect() as db:
            db.executemany("UPDATE outbox SET state='skipped', detail='No longer needed', updated=? WHERE key=? AND state='asked'",
                           [(store.clock(), key) for key in gone])
    text = report_text(store, routines, found, tally, planned, expired)
    finished = routines.finish_run(run["id"], text)
    if to_phone:
        report(store, f"crm-report:{occurrence}", text)
    routines.log("run_finished", desk["id"], DESK_ROUTINE, detail=tally, outcome=f"{tally['done']} done, {tally['asked']} wait for you")
    return {"run": finished["id"], "resumed": resumed, "found": len(found), **tally, "report": text}


def act(store: CrmStore, routines: RoutineStore, desk: dict, run: dict, found: list[dict]) -> dict:
    """Does each found item once: internal ones are noted, a message goes under a routine that covers it or waits for the owner."""
    firm, today = store.firm(), store.today()
    sweepers = [r for r in routines.active("sweep")]
    tally = {"done": 0, "asked": 0, "failed": 0, "already": 0, "noted": 0}
    written: set[tuple] = set()           # one message of a kind per client a run: the oldest bill or the nearest filing goes first
    for item in found:
        key = item_key(item, firm, today)
        item["key"] = key
        if routines.item_state(run["id"], key) in ("done", "asked", "failed", "noted"):
            tally["already"] += 1
            written.add((item["client"], item.get("template")))
            continue
        if item.get("template") and (item["client"], item["template"]) in written:
            routines.set_item(run["id"], key, "noted", "one message of this kind per client a day: " + item["what"])
            tally["noted"] += 1
            continue
        written.add((item["client"], item.get("template")))
        if not item.get("template"):
            routines.set_item(run["id"], key, "noted", item["what"])
            tally["noted"] += 1
            continue
        try:
            message = compose(store, item["template"], item["client"], item)
        except ValueError as error:
            routines.set_item(run["id"], key, "failed", str(error))
            tally["failed"] += 1
            if item.get("plan_run"):
                store.add_follow_up(item["client"], today.isoformat(), f"Could not write to them: {error}"[:200], "plan", kind="call")
                _plan_step_done(store, item["client"], item["template"])
            continue
        if message is None:
            routines.set_item(run["id"], key, "noted", "no address to write to: " + item["what"])
            tally["noted"] += 1
            if item.get("plan_run"):          # nothing can be sent for this step: do not wait on it for ever
                store.add_follow_up(item["client"], today.isoformat(), f"No way to write to them: {item['what']}", "plan", kind="call")
                _plan_step_done(store, item["client"], item["template"])
            continue
        candidates = [r for r in sweepers if r["trigger"].get("item") == item["kind"]]
        result = decide(store, routines, message, item, {**run, "routine_id": desk["id"]}, candidates)
        state = {"done": "done", "asked": "asked", "already": "done"}.get(result["outcome"], "failed")
        routines.set_item(run["id"], key, state, result.get("why", ""))
        tally[{"done": "done", "asked": "asked", "already": "already"}.get(result["outcome"], "failed")] += 1
    return tally


def quiet_now(store: CrmStore) -> bool:
    hour = dt.datetime.fromtimestamp(store.clock()).hour
    return hour >= QUIET[0] or hour < QUIET[1]


def live(store: CrmStore, routines: RoutineStore, employee: str = "") -> dict | None:
    """The plan steps due now, within minutes of an enquiry arriving (not in the night). None when there is nothing new."""
    desk = desk_routine(routines, employee)
    if desk is None or desk["state"] != "active" or quiet_now(store):
        return None
    firm, today = store.firm(), store.today()
    found = []
    for item in crm_plans.due(store):
        if store.message_by_key(item_key(item, firm, today)) is None:
            found.append(item)
    if not found:
        return None
    run = {"id": "live-" + dt.datetime.fromtimestamp(store.clock()).strftime("%Y%m%d-%H%M%S"), "routine_id": desk["id"]}
    tally = act(store, routines, desk, run, found)
    routines.log("live_pass", desk["id"], DESK_ROUTINE, detail=tally, outcome=f"{tally['done']} done, {tally['asked']} wait for you")
    return tally


def report_text(store: CrmStore, routines: RoutineStore, found: list[dict], tally: dict, planned: dict, expired: list | None = None) -> str:
    """The owner's short daily report: what is due, what was done under routines, what waits for them."""
    count = lambda kind: sum(1 for i in found if i["kind"] == kind)  # noqa: E731
    fees = sum(i.get("amount", 0) for i in found if i["kind"] == "fee_overdue")
    lines = [f"Client desk, {store.today().strftime('%d %b')}:"]
    if count("deadline_missed"):
        lines.append(f"• {count('deadline_missed')} filing(s) past due and not marked filed")
    soon = count("deadline_soon") + count("docs_missing")
    if soon:
        lines.append(f"• {soon} filing(s) due soon, {count('docs_missing')} still waiting for documents")
    if count("fee_overdue"):
        lines.append(f"• {count('fee_overdue')} fee(s) overdue, {crm_templates.rupees(fees)} in all")
    follows = count("lead_stale") + count("follow_up_due") + count("lead_step") + count("quote_follow")
    if follows:
        lines.append(f"• {follows} follow-up(s) due")
    if count("lead_new"):
        lines.append(f"• {count('lead_new')} new enquiry(ies) waiting for a first reply")
    if count("meeting_soon"):
        lines.append("• Meetings tomorrow: " + ", ".join(i["name"] for i in found if i["kind"] == "meeting_soon")[:200])
    if expired:
        lines.append(f"• Quotation(s) past their date without an answer: " + ", ".join(f"{q['name']} ({q['number']})" for q in expired)[:200])
    first = [i for i in crm_pipeline.today_list(store, 3)]
    if first:
        lines.append("• Deal with first: " + "; ".join(f"{i['name']} ({i['what']})" for i in first)[:300])
    sent = tally.get("done", 0)
    if sent:
        lines.append(f"• Done by your routines: {sent} message(s)")
    waiting = len(routines.asks())
    if waiting:
        lines.append(f"• {waiting} message(s) wait for your OK in Smara on your PC (Routines)")
    unknown = store.summary()["unknown_sends"]
    if unknown:
        lines.append(f"• {unknown} message(s) may not have gone (sending was cut off); check before sending again")
    if len(lines) == 1:
        lines.append("• Nothing needs you today.")
    if store.today().weekday() == 0:                 # Monday: where the pipeline stands
        pipe = crm_pipeline.report(store)
        if pipe["open"]:
            lines.append(f"Pipeline: {pipe['open']} open, {crm_templates.rupees(pipe['value'])} in all, {crm_templates.rupees(pipe['weighted'])} likely; "
                         f"won {pipe['won_30_days']['count']} and lost {pipe['lost_30_days']['count']} in 30 days")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ telling the owner
def report(store: CrmStore, key: str, text: str) -> str:
    """Sends the owner a report through their Smara chat (WhatsApp or Telegram), once per key. Kept on this PC as well, and
    sent later when the PC is not signed in or offline. Returns where it went: "phone", "test", "kept" or "already"."""
    folder = store.path.parent / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", key)[:80]
    saved = folder / f"{slug}.json"
    record = json.loads(saved.read_text(encoding="utf-8")) if saved.is_file() else {"key": key, "text": text, "delivered": ""}
    if record.get("delivered"):
        return "already"
    if record.get("next_try", 0) > time.time():
        return "kept"
    record["text"] = text
    where = send_to_owner(key, text, store.clock())
    if where:
        record["delivered"] = where
    else:
        record["tries"] = record.get("tries", 0) + 1
        record["next_try"] = time.time() + min(3600, 300 * record["tries"])      # the phone link is down: try again later, not every minute
    saved.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    return where or "kept"


def send_to_owner(key: str, text: str, at: float) -> str:
    """One short message to the owner's own chat through Smara: "phone", "test", "refused", or "" (try again later)."""
    sink = os.environ.get(REPORT_SINK)
    if sink:
        with open(sink, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"key": key, "text": text, "at": at}, ensure_ascii=False) + "\n")
        return "test"
    return _send_to_phone(key, text)


def _send_to_phone(key: str, text: str) -> str:
    from .native_hosted import credentials
    creds = credentials()
    if creds is None:
        return ""
    import httpx
    server, token = creds
    try:
        reply = httpx.post(server + "/bridge/reports", json={"key": key[:120], "text": text[:3500]},
                           headers={"Authorization": f"Bearer {token}"}, timeout=20, follow_redirects=False)
    except httpx.HTTPError:
        return ""
    if reply.status_code in (400, 422, 429):
        return "refused"                    # the server will not take this one (too many today, or malformed): not retried
    # Anything else (a server without /bridge/reports yet answers 404, a sign-in that lapsed 401, a busy server 5xx) is kept and
    # tried again later, at most hourly and for three days.
    return "phone" if reply.status_code == 200 else ""


def resend_kept_reports(store: CrmStore, limit: int = 5) -> int:
    """Reports kept while the PC was offline or signed out go now, oldest first, each once."""
    folder = store.path.parent / "reports"
    sent = 0
    for saved in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)[-limit:] if folder.is_dir() else []:
        record = json.loads(saved.read_text(encoding="utf-8"))
        if not record.get("delivered") and time.time() - saved.stat().st_mtime < 3 * 86400:
            sent += report(store, record["key"], record["text"]) not in ("kept", "already", "refused")
    return sent


# ------------------------------------------------------------------------------------------------ events: files and sheets
def watch(store: CrmStore, routines: RoutineStore) -> dict:
    """New files in the watched folder are matched to a client and a needed document; changed lead sheets are read again.
    Returns what changed, for the owner's report."""
    settings = store.setting("watch", {}) or {}
    placed, unplaced, leads = [], [], 0
    folder = Path(settings["folder"]) if settings.get("folder") else None
    if folder and folder.is_dir():
        clients = store.find(limit=500)
        for path in sorted(folder.rglob("*"))[:2000]:
            if not path.is_file() or path.name.startswith(("~$", ".")):
                continue
            stat = path.stat()
            if store.file_seen(str(path), stat.st_size, stat.st_mtime):
                continue
            outcome = place_file(store, path, clients)
            store.remember_file(str(path), stat.st_size, stat.st_mtime, outcome)
            (placed if outcome.startswith("placed") else unplaced).append(f"{path.name}: {outcome}")
    for sheet in settings.get("lead_sheets") or []:
        path = Path(sheet)
        if not path.is_file():
            continue
        stat = path.stat()
        if store.file_seen(str(path), stat.st_size, stat.st_mtime):
            continue
        try:
            result = import_file(store, path, kind="lead", source="lead sheet")
            leads += result["added"]
            _start_sheet_leads(store)
            outcome = f"read: {result['added']} new lead(s)"
        except (ValueError, OSError) as error:
            outcome = f"could not read: {error}"
        store.remember_file(str(path), stat.st_size, stat.st_mtime, outcome)
    return {"placed": placed, "unplaced": unplaced, "new_leads": leads}


def _start_sheet_leads(store: CrmStore) -> None:
    """New rows of a watched lead sheet get the enquiry plan (25 a day at most, so a long sheet does not flood the owner),
    or a plain "first contact" follow-up when plans are off."""
    with store.connect() as db:
        rows = [r["id"] for r in db.execute("""SELECT id FROM clients c WHERE c.kind='lead' AND c.stage='new' AND c.active=1 AND c.source='lead sheet'
                                               AND NOT EXISTS (SELECT 1 FROM follow_ups f WHERE f.client_id=c.id)
                                               AND NOT EXISTS (SELECT 1 FROM plan_runs p WHERE p.client_id=c.id) ORDER BY c.created, c.name""")]
    for index, client_id in enumerate(rows):
        if crm_plans.auto(store):
            crm_plans.start(store, client_id, "new_enquiry", delay_days=index // 25)
        else:
            store.add_follow_up(client_id, store.today().isoformat(), "First contact with this new lead", source="lead sheet")


def place_file(store: CrmStore, path: Path, clients: list[dict]) -> str:
    """Whose document a new file is (GSTIN, PAN or name in the file or folder name) and which needed document it is."""
    text = " ".join(part for part in path.parts[-3:]).replace("_", " ").replace("-", " ")
    upper = text.upper()
    who = next((c for c in clients if c["gstin"] and c["gstin"] in upper), None) or \
        next((c for c in clients if c["pan"] and c["pan"] in upper), None)
    if who is None:
        from .crm_store import name_key
        key = " " + name_key(text) + " "
        named = [c for c in clients if name_key(c["name"]) and f" {name_key(c['name'])} " in key]
        who = named[0] if len(named) == 1 else None
    if who is None:
        return "could not tell whose file this is"
    lowered = text.lower()
    need = next((label for label, pattern in DOC_WORDS.items() if re.search(pattern, lowered)), "")
    if not need:
        store.add_note(who["id"], f"File received: {path.name}", kind="document", source="watched folder")
        return f"placed with {who['name']} (could not tell which document)"
    marked = store.mark_document(who["id"], need, file=str(path))
    store.add_note(who["id"], f"File received: {path.name} ({need})", kind="document", source="watched folder")
    return f"placed with {who['name']} as {need}" + ("" if marked["count"] else " (no filing was waiting for it)")


# ------------------------------------------------------------------------------------------------ scheduled routines
def run_scheduled(store: CrmStore, routines: RoutineStore, routine: dict, now: float) -> dict | None:
    """Runs a scheduled routine once for its latest occurrence at or before now. Occurrences missed while the PC was off are
    skipped (said in the log), so a PC that slept for a week catches up once, not seven times."""
    latest = latest_occurrence(routine["trigger"], now)
    if latest is None:
        return None
    occurrence = latest.isoformat()
    if occurrence <= routine["last_occurrence"] and not any(r["routine_id"] == routine["id"] and r["occurrence"] == occurrence
                                                           for r in routines.unfinished_runs()):
        return None
    if routine["approved_at"] and latest.timestamp() < routine["approved_at"] - 60:
        return None                                   # never runs for a time before the owner approved it
    skipped = missed_between(routine["trigger"], routine["last_occurrence"], latest)
    if routine["system"]:
        return sweep(store, routines, occurrence, routine["employee"], skipped)
    run, resumed = routines.start_run(routine, occurrence, skipped)
    if run["state"] != "running":
        return None
    targets: list[dict] = []
    tally = {"done": 0, "asked": 0, "failed": 0, "already": 0}
    for step in routine["steps"]:
        if step["tool"] == "crm_plan_filings":
            store.plan_filings()
        elif step["tool"] == "crm_find":
            segment = step.get("segment") or {}
            targets = [c for c in store.find(kind=segment.get("kind", ""), tags=",".join(segment.get("tags") or []), gst=segment.get("gst", ""), limit=500)
                       if not segment.get("client_ids") or c["id"] in segment["client_ids"]]
        elif step["tool"] == "crm_import" and step.get("path"):
            verdict, why = routines.covers(routine, {"tool": "crm_import", "path": step["path"]}, {})
            if verdict == "ok":
                import_file(store, Path(step["path"]), kind=(routine["scope"].get("segment") or {}).get("kind", "client"), source="routine")
        elif step["tool"] == "crm_send":
            for client in targets:
                key = f"routine:{routine['id']}:{occurrence}:{client['id']}"
                if routines.item_state(run["id"], key) in ("done", "asked", "failed", "noted"):
                    tally["already"] += 1
                    continue
                message = compose(store, step["template"], client["id"], channel=step["channel"])
                if message is None:
                    routines.set_item(run["id"], key, "noted", "nothing to say to this client today")
                    continue
                result = decide(store, routines, message, {"kind": "routine", "client": client["id"], "key": key, "ref": occurrence},
                                {**run, "routine_id": routine["id"]}, [routine])
                state = {"done": "done", "asked": "asked", "already": "done"}.get(result["outcome"], "failed")
                routines.set_item(run["id"], key, state, result.get("why", ""))
                tally[{"done": "done", "asked": "asked", "already": "already"}.get(result["outcome"], "failed")] += 1
        elif step["tool"] == "crm_report":
            pass
    text = (f"Routine \"{routine['name']}\": {tally['done']} done, {tally['asked']} wait for your OK"
            + (f", {tally['failed']} failed" if tally["failed"] else "") + (f" ({skipped} missed run(s) while the PC was off were skipped)" if skipped else ""))
    finished = routines.finish_run(run["id"], text)
    if any(step["tool"] == "crm_report" for step in routine["steps"]) or tally["asked"]:
        report(store, f"routine:{routine['id']}:{occurrence}", text)
    routines.log("run_finished", routine["id"], routine["name"], detail=tally, outcome=text)
    return {"run": finished["id"], "resumed": resumed, **tally, "skipped_occurrences": skipped, "report": text}


EVENTS_EVERY = 3600        # files and leads that came in are told to the owner at most once an hour, together


def report_events(store: CrmStore, events: dict, now: float) -> str:
    """Collects what the folder watch and lead sheet brought in, and tells the owner at most once an hour, in one message
    (a busy day of scans would otherwise ping their phone every few minutes)."""
    pending = store.setting("events_pending", {"placed": 0, "leads": 0, "lines": []}) or {"placed": 0, "leads": 0, "lines": []}
    if events["placed"] or events["unplaced"] or events["new_leads"]:
        pending["placed"] += len(events["placed"])
        pending["leads"] += events["new_leads"]
        pending["lines"] = (pending["lines"] + [f"• {line}" for line in events["placed"] + events["unplaced"]])[-40:]
        store.set_setting("events_pending", pending)
    if not (pending["placed"] or pending["leads"] or pending["lines"]):
        return ""
    last = store.setting("events_reported_at", 0) or 0
    if now - last < EVENTS_EVERY:
        return "waiting"
    lines = [f"Client desk: {pending['placed']} file(s) placed, {pending['leads']} new lead(s)"] + pending["lines"][:12]
    if len(pending["lines"]) > 12:
        lines.append(f"… and {len(pending['lines']) - 12} more in Smara")
    where = report(store, f"crm-events:{int(now)}", "\n".join(lines))
    store.set_setting("events_pending", {"placed": 0, "leads": 0, "lines": []})
    store.set_setting("events_reported_at", now)
    return where


MAIL_NEWS_EVERY, MAIL_NEWS_A_DAY = 3600, 10      # the server takes 24 reports a day: mail must not crowd out the daily one


def report_mail(store: CrmStore, routines: RoutineStore, mail: dict, now: float) -> str:
    """Enquiries and replies matter soon: the first is told to the owner at once, later ones are gathered and told hourly."""
    news = store.setting("mail_news", {}) or {}
    for field, key in (("leads", "new_leads"), ("replies", "replies"), ("stopped", "opted_out")):
        news[field] = [*news.get(field, []), *[who["name"] for who in mail.get(key, [])]][-60:]
    store.set_setting("mail_news", news)
    return flush_mail_news(store, routines, now)


def flush_mail_news(store: CrmStore, routines: RoutineStore, now: float) -> str:
    news = store.setting("mail_news", {}) or {}
    leads, replies, stopped = ([crm_templates.clean_free_text(name, 60) or "someone" for name in news.get(k) or []]
                               for k in ("leads", "replies", "stopped"))
    today = dt.datetime.fromtimestamp(now).date().isoformat()
    count = news.get("count", 0) if news.get("day") == today else 0
    if not (leads or replies or stopped) or now - news.get("last", 0) < MAIL_NEWS_EVERY or count >= MAIL_NEWS_A_DAY:
        return ""
    lines = ["Client desk:"]
    lines += [f"• New enquiry: {name}" for name in leads[:6]]
    if len(leads) > 6:
        lines.append(f"• and {len(leads) - 6} more enquiries")
    lines += [f"• Reply from {name}" for name in replies[:6]]
    if len(replies) > 6:
        lines.append(f"• and {len(replies) - 6} more replies")
    lines += [f"• {name} asked not to be messaged" for name in stopped[:3]]
    waiting = len(routines.asks())
    if waiting:
        lines.append(f"• {waiting} message(s) wait for your OK in Smara on your PC")
    store.set_setting("mail_news", {"last": now, "day": today, "count": count + 1})
    return report(store, f"crm-mail:{int(now)}", "\n".join(lines))


def take_mail(store: CrmStore, routines: RoutineStore, force: bool = False) -> dict:
    """Reads new mail if the owner switched that on, and drops the questions that a reply has answered."""
    mail = crm_inbox.check(store, force=force)
    for who in mail["replies"] + mail["opted_out"]:
        drop_waiting(store, routines, who["client"], "They wrote back" if who in mail["replies"] else "They asked not to be messaged")
    return mail


def tick(store: CrmStore, routines: RoutineStore, now: float | None = None, employee: str = "") -> list[dict]:
    """One beat of the client desk: watch for new files and leads, run what is due. Called about once a minute by the
    background worker; safe to call as often as wanted. With `employee`, only that employee's routines run (an employee who
    was let go leaves theirs behind, unrun)."""
    now = store.clock() if now is None else now
    done = []
    store.interrupted_sends()          # a message a crash or restart left half-sent: "may have gone", never sent again by itself
    redraft_old(store, routines)
    events = watch(store, routines)
    if events["placed"] or events["unplaced"] or events["new_leads"]:
        done.append({"events": events})
    report_events(store, events, now)
    mail = take_mail(store, routines)
    acted = live(store, routines, employee)
    if acted and (acted["done"] or acted["asked"] or acted["failed"]):
        done.append({"live": acted})
    if mail["new_leads"] or mail["replies"] or mail["opted_out"]:
        done.append({"mail": mail})
        report_mail(store, routines, mail, now)
    else:
        flush_mail_news(store, routines, now)
    for routine in routines.active():
        if routine["trigger"]["every"] == "sweep" or (employee and routine["employee"] != employee) or routine["kind"] == "odoo":
            continue            # Odoo routines run in odoo_routines
        result = run_scheduled(store, routines, routine, now)
        if result:
            done.append(result)
    resend_kept_reports(store)
    return done


# ------------------------------------------------------------------------------------------------ learning a routine
def _went(entry: dict) -> bool:
    """A crm_send in the journal whose message really went (or was handed to the owner for WhatsApp)."""
    result = entry["result"]
    return entry["tool"] == "crm_send" and (result.get("state") in ("sent", "handed_over") or (result.get("state") == "already_sent" and bool(result.get("went"))))


def learning_source(store: CrmStore, session: str) -> str:
    """The chat or job to learn a routine from: this one if it sent messages, else the latest one that sent messages today.
    A manager often hands "send the reminders" and "make it a routine" to two jobs; the second must not send them all again just
    to have something to learn from. Only this PC's client desk writes this journal, and the owner still approves the card."""
    if any(_went(entry) for entry in store.journal_for(session)):
        return session
    since = dt.datetime.combine(store.today(), dt.time()).timestamp()
    with store.connect() as db:
        rows = db.execute("SELECT DISTINCT session FROM journal WHERE tool='crm_send' AND created>=? AND session<>? ORDER BY id DESC",
                          (since, str(session))).fetchall()
    return next((row["session"] for row in rows if any(_went(entry) for entry in store.journal_for(row["session"]))), session)


def learn_from_journal(store: CrmStore, routines: RoutineStore, session: str, *, name: str, employee: str, employee_name: str,
                       trigger: dict, limits: dict | None = None) -> dict:
    """A routine draft from what really ran in one chat or job (its journal), not from what anyone says it did."""
    steps, sends, segment = [], [], {}
    for entry in store.journal_for(session):
        tool, args, result = entry["tool"], entry["args"], entry["result"]
        if tool == "crm_find":
            segment = {k: v for k, v in {"kind": args.get("kind"), "tags": args.get("tags"), "gst": args.get("gst")}.items() if v}
            if not steps or steps[-1]["tool"] != "crm_find":
                steps.append({"tool": "crm_find", "segment": segment})
        elif tool == "crm_plan_filings" and not any(s["tool"] == "crm_plan_filings" for s in steps):
            steps.append({"tool": "crm_plan_filings"})
        elif _went(entry) and (result.get("template") or args.get("template")) not in crm_templates.ALWAYS_ASK:
            sends.append({"client": args.get("client"), "template": result.get("template") or args.get("template"),
                          "channel": result.get("channel") or args.get("channel") or "email", "fingerprint": result.get("fingerprint"),
                          "amount": result.get("amount", 0)})
    if not sends and any(_went(entry) for entry in store.journal_for(session)):
        raise ValueError("A quotation is a promise about price: it always asks you and cannot become a routine.")
    if not sends:
        raise ValueError("Nothing was sent today from this chat or another one, so there is nothing to repeat. Messages waiting in the "
                         "Client desk window do not count: send each one with crm_send (the owner confirms each on a card), then learn it.")
    templates = sorted({s["template"] for s in sends})
    channels = sorted({s["channel"] for s in sends})
    if len(templates) > 1:
        raise ValueError("This chat sent more than one kind of message; learn one routine per kind of message")
    if not any(s["tool"] == "crm_find" for s in steps):
        segment = {"client_ids": sorted({s["client"] for s in sends if s["client"]})}
        steps.insert(0, {"tool": "crm_find", "segment": segment})
    steps.append({"tool": "crm_send", "template": templates[0], "channel": channels[0]})
    steps.append({"tool": "crm_report"})
    count = len(sends)
    biggest = max((s.get("amount") or 0) for s in sends)
    room = max(count + 2, int(count * 1.5), 25 if trigger.get("item") == "lead_new" else 0)
    chosen = {"per_run": room, "per_day": room, **(limits or {})}
    if biggest and "amount_max" not in (limits or {}):
        chosen["amount_max"] = float(max(25000, -(-biggest * 2 // 5000) * 5000))
    scope = {"tools": sorted({s["tool"] for s in steps}), "templates": {templates[0]: crm_templates.fingerprint(templates[0])},
             "channels": channels, "segment": segment, "limits": chosen}
    if trigger.get("every") == "sweep":
        steps = [{"tool": "crm_sweep"}, {"tool": "crm_send", "template": templates[0], "channel": channels[0]}]
        scope["tools"] = ["crm_send", "crm_sweep"]
        scope["segment"] = {"kind": segment.get("kind", "client")} if not segment.get("client_ids") else segment
        item = trigger.get("item")
        if item in ("lead_new", "lead_step", "lead_stale"):                    # about leads to come, not only the ones written to now
            scope["segment"] = {"kind": "lead"}
        elif item in ("quote_follow", "client_welcome", "meeting_soon"):
            scope["segment"] = {}
        if item == "lead_new" and templates == ["lead_welcome"]:
            wrote = [next((c["wrote_first"] for c in store.client(s["client"])["contacts"]), 0) for s in sends if s["client"]]
            if any(wrote):
                scope["inbound"] = True
    return routines.draft(name=name, employee=employee, employee_name=employee_name, kind="sweep" if trigger.get("every") == "sweep" else "replay",
                          trigger=trigger, steps=steps, scope=scope, learned_from=f"chat:{session}")


def learn_from_ask(store: CrmStore, routines: RoutineStore, ask: dict, *, employee: str, employee_name: str, limits: dict | None = None) -> dict:
    """"Always do this": a routine draft for this kind of finding, from a message the owner just allowed."""
    what = ask["what"]
    kind = what.get("kind")
    if kind not in ("fee_overdue", "docs_missing", "lead_stale", "follow_up_due", "meeting_soon", *LIVE_ITEMS):
        raise ValueError("Only reminders from the daily check can become a routine this way")
    message = store.message(what["message"])
    client = store.client(message["client_id"])
    chosen = {"per_run": 25 if kind == "lead_new" else 10, "per_day": 25 if kind == "lead_new" else 10, **(limits or {})}
    if kind == "fee_overdue":
        chosen.setdefault("amount_max", float(max(25000, -(-message["amount"] * 3 // 5000) * 5000)))
    names = {"fee_overdue": "Fee reminders", "docs_missing": "Document requests", "lead_stale": "Lead follow-ups", "follow_up_due": "Lead follow-ups",
             "lead_new": "First reply to new enquiries", "lead_step": "Enquiry follow-ups", "quote_follow": "Quotation follow-ups",
             "client_welcome": "Welcome new clients", "meeting_soon": "Meeting reminders"}
    contact = next((c for c in client["contacts"] if c["id"] == message["contact_id"]), {})
    inbound = {"inbound": True} if kind == "lead_new" and contact.get("wrote_first") else {}
    group = {"kind": client["kind"]} if kind not in ("client_welcome", "meeting_soon", "quote_follow") else {}
    return routines.draft(name=names[kind], employee=employee, employee_name=employee_name, kind="sweep", trigger={"every": "sweep", "item": kind},
                          steps=[{"tool": "crm_sweep"}, {"tool": "crm_send", "template": message["template"], "channel": message["channel"]}],
                          scope={"tools": ["crm_send", "crm_sweep"], "templates": {message["template"]: crm_templates.fingerprint(message["template"])},
                                 "channels": [message["channel"]], "segment": group, "limits": chosen, **inbound},
                          learned_from=f"ask:{ask['id']}")


def answer_ask(store: CrmStore, routines: RoutineStore, ask_id: str, allow: bool) -> dict:
    """The owner's answer to one waiting message: allowed sends it now (and trusts that address from now on); denied drops it."""
    asked = routines.answer(ask_id, allow)
    if asked.get("repeat"):
        return {"ask": ask_id, "state": asked["state"], "repeat": True}
    message_id = asked["what"].get("message")
    if not message_id:
        return {"ask": ask_id, "state": asked["state"]}
    if not allow:
        store.set_message_state(message_id, "skipped", "You said no", only_from=("asked", "held", "queued"))
        refused = store.message(message_id)
        _plan_step_done(store, refused["client_id"], refused["template"])          # "no" to this step: the plan moves on
        return {"ask": ask_id, "state": "denied", "message": store.message(message_id)["state"]}
    message = store.message(message_id)
    with store.connect() as db:
        db.execute("UPDATE contacts SET verified=1, updated=? WHERE id=?", (store.clock(), message["contact_id"]))
    sent = deliver(store, message_id)
    if sent["state"] in ("sent", "handed_over"):
        parts = sent["key"].split(":")
        after_sent(store, {"kind": sent["kind"], "ref": parts[2] if sent["kind"] == "follow_up_due" and len(parts) > 2 else ""}, sent)
    routines.log("message_" + sent["state"], asked["routine_id"], f"<{sent['recipient']}>", detail={"subject": sent["subject"]},
                 outcome=sent["detail"], approval="owner")
    return {"ask": ask_id, "state": "allowed", "message": sent["state"], "detail": sent["detail"]}


def owner_today(store: CrmStore) -> dict:
    """For the page and the chat: the numbers, what waits, and what was sent lately."""
    return {"summary": store.summary(), "outstanding": store.outstanding()[:20], "filings": store.filings(days_ahead=14)[:40],
            "messages": [{k: m[k] for k in ("id", "kind", "recipient", "subject", "state", "detail", "channel", "routine_id")} for m in store.messages(limit=40)]}


def pipeline_view(store: CrmStore) -> dict:
    """The window's Today and Pipeline tabs."""
    deals = crm_pipeline.open_deals(store)
    deals.sort(key=lambda d: (-d["value"] * d["chance"], -d["chance"], d["name"]))
    report = crm_pipeline.report(store)
    inbox = crm_inbox.settings(store)
    return {"today": crm_pipeline.today_list(store, 20), "deals": deals[:200], "stages": report["stages"],
            "totals": {k: report[k] for k in ("open", "value", "weighted", "won_30_days", "lost_30_days", "win_rate_30_days")},
            "settings": {"read_email": inbox["on"], "inbox_error": inbox["error"], "auto_plans": crm_plans.auto(store)},
            "duplicates": crm_pipeline.duplicates(store, 8)}


def client_view(store: CrmStore, client_id: str) -> dict:
    client = store.client(client_id)
    client.pop("notes", None)
    client.pop("conflicts", None)
    deal = store.open_deal(client_id)
    score = next((d for d in crm_pipeline.open_deals(store) if d["client"] == client_id), None)
    return {**client, "deal": deal, "chance": score["chance"] if score else None, "why": score["why"] if score else [],
            "timeline": crm_pipeline.timeline(store, client_id)}


def preview(store: CrmStore, client_id: str, template: str) -> dict:
    """The exact message the owner is about to send from the window, and a check of its words."""
    message = compose(store, template, client_id)
    if message is None:
        raise ValueError("Nothing to send: no address, or nothing this message is about")
    earlier = chat_send(store, message, template)[1]
    words = f"{message['channel']}|{message['recipient']}|{message['subject']}|{message['text']}"
    return {"client": client_id, "template": template, "to": message["recipient"], "channel": message["channel"], "subject": message["subject"],
            "text": message["text"], "attachment": Path(message["attachment"]).name if message.get("attachment") else "",
            "check": hashlib.sha256(words.encode("utf-8")).hexdigest()[:20],
            "already": once_note(earlier, message["client"]["name"]) if earlier else ""}


def send_from_window(store: CrmStore, routines: RoutineStore, client_id: str, template: str, check: str) -> dict:
    """The owner read the message in the window and pressed Send: it goes only if the words are still the ones shown."""
    shown = preview(store, client_id, template)
    if shown["check"] != check:
        return {"state": "changed", "preview": shown}
    message = compose(store, template, client_id)
    key, earlier = chat_send(store, message, template)
    if earlier:
        return {"state": "already_sent", "detail": shown["already"]}
    queued = store.queue_message({"key": key, "kind": "chat", "client_id": client_id, "contact_id": message["contact"]["id"],
                                  "channel": message["channel"], "recipient": message["recipient"], "subject": message["subject"],
                                  "text": message["text"], "template": template, "fingerprint": message["fingerprint"],
                                  "amount": message["amount"], "state": "queued", "ref": message.get("ref", ""),
                                  "attachment": message.get("attachment", "")})
    with store.connect() as db:
        db.execute("UPDATE contacts SET verified=1 WHERE id=?", (message["contact"]["id"],))
    sent = deliver(store, queued["id"])
    if sent["state"] in ("sent", "handed_over"):
        after_sent(store, {}, sent)
        drop_asked(store, routines, client_id, template, sent["id"])
        wrote_yourself(store, routines, client_id, template)
    return {"state": sent["state"], "detail": sent["detail"]}


def pipeline_action(store: CrmStore, routines: RoutineStore, action: str, request: dict) -> dict | None:
    """The owner's own clicks on the pipeline and client pages. None when the action is not one of these."""
    from .native_crm import move_deal
    client_id = str(request.get("client") or "")
    if action == "client":
        return {"client": client_view(store, client_id)}
    if action == "clients":
        return {"clients": store.find(str(request.get("query") or ""), limit=60)}
    if action == "move":
        move_deal(store, client_id, request)
        if str(request.get("stage")) in ("won", "lost", "qualified", "negotiation"):
            drop_waiting(store, routines, client_id, "You moved them on")
        return {"client": client_view(store, client_id)}
    if action == "add_lead":
        name = str(request.get("name") or "").strip()
        if not name:
            raise ValueError("Give the lead a name")
        result = store.upsert_client({"kind": "lead", "name": name, "phone": request.get("phone"), "email": request.get("email"),
                                      "city": request.get("city"), "origin": request.get("source")}, source="window", verified=True)
        if result["created"]:
            crm_pipeline.move(store, result["client"], "new", source="window")
            if crm_plans.auto(store):
                crm_plans.start(store, result["client"], "new_enquiry")
        if str(request.get("note") or "").strip():
            store.add_note(result["client"], str(request["note"]), source="window")
        return {"client": client_view(store, result["client"]), "created": result["created"]}
    if action == "activity":
        store.add_follow_up(client_id, str(request.get("due") or ""), str(request.get("purpose") or ""), "window",
                            str(request.get("kind") or "follow_up"), str(request.get("time") or ""))
        if request.get("kind") in ("meeting", "visit"):
            engaged(store, routines, client_id, "A meeting is planned")
        return {"client": client_view(store, client_id)}
    if action == "done":
        store.close_follow_up(str(request.get("follow_up") or ""), str(request.get("outcome") or ""))
        return {"client": client_view(store, client_id)} if client_id else {"ok": True}
    if action == "note":
        store.add_note(client_id, str(request.get("text") or ""), source="window")
        return {"client": client_view(store, client_id)}
    if action == "stop_plan":
        crm_plans.stop(store, client_id, "you stopped it")
        drop_waiting(store, routines, client_id, "You stopped the follow-ups")
        return {"client": client_view(store, client_id)}
    if action == "quote":
        crm_quotes.create(store, client_id, request.get("items"), request.get("valid_days") or 15, str(request.get("note") or ""))
        engaged(store, routines, client_id, "You are making a quotation")
        return {"client": client_view(store, client_id)}
    if action == "quote_answer":
        result = crm_quotes.decide(store, str(request.get("number") or ""), bool(request.get("accepted")),
                                   str(request.get("lost_reason") or ""), bool(request.get("bill")))
        client_id = client_id or crm_quotes.get(store, result["number"])["client_id"]
        quote_answered(store, routines, client_id, result)
        return {"client": client_view(store, client_id)}
    if action == "preview":
        return {"preview": preview(store, client_id, str(request.get("template") or ""))}
    if action == "send":
        return send_from_window(store, routines, client_id, str(request.get("template") or ""), str(request.get("check") or ""))
    if action == "merge":
        return crm_pipeline.merge(store, str(request.get("keep") or ""), str(request.get("other") or ""))
    if action == "settings":
        if request.get("auto_plans") is not None:
            store.set_setting("auto_plans", bool(request["auto_plans"]))
        if request.get("read_email") is not None:
            if request["read_email"] and not os.environ.get(crm_inbox.FAKE_INBOX):
                from .native_outreach import account
                account()                                   # "Connect Gmail ..." before anything says it is on
            crm_inbox.configure(store, on=bool(request["read_email"]))
        return {"ok": True}
    return None


# ------------------------------------------------------------------------------------------------ the Routines page
def _routine_view(routine: dict, routines: RoutineStore) -> dict:
    runs = routines.runs(routine["id"], limit=5)
    return {**{k: routine[k] for k in ("id", "name", "employee", "kind", "state", "when", "card", "card_hash", "system", "trigger", "scope",
                                        "learned_from", "approved_at", "updated")},
            "runs": [{k: r[k] for k in ("occurrence", "state", "done", "asked", "failed", "summary", "skipped_occurrences")} for r in runs]}


def manage(request: dict) -> dict:
    """The window's Routines and client desk page. Every change here is the owner's own click in the app."""
    from .native_crm import hired
    action = str(request.get("action") or "view")
    store, routines = CrmStore(), RoutineStore()
    who = hired()
    identity = str(request.get("routine_id") or "")
    redraft_old(store, routines)
    done = pipeline_action(store, routines, action, request)
    if done is not None:
        return done
    if action == "view":
        return {"employee": who, "today": owner_today(store) if who else None, "pipeline": pipeline_view(store) if who else None,
                "routines": [_routine_view(r, routines) for r in routines.all(include_revoked=bool(request.get("all")))],
                "waiting": [{"id": a["id"], "routine_id": a["routine_id"], "why": a["reason"], **{k: a["what"].get(k) for k in ("client", "to", "subject", "text", "kind", "channel")}}
                            for a in routines.asks()][:60]}
    if action in ("pause", "resume", "stop"):
        changed = routines.set_state(identity, {"pause": "paused", "resume": "active", "stop": "revoked"}[action])
        return {"routine": _routine_view(changed, routines)}
    if action == "approve":
        return {"routine": _routine_view(routines.approve(identity, str(request.get("card_hash") or "")), routines)}
    if action == "edit":
        change = {k: request[k] for k in ("per_run", "per_day", "amount_max", "trigger") if k in request}
        return {"routine": _routine_view(routines.edit(identity, change, who["name"] if who else "Smara"), routines)}
    if action == "answer":
        ask_id = str(request.get("ask_id") or "")
        answered = answer_ask(store, routines, ask_id, bool(request.get("allow")))
        if request.get("allow") and request.get("always") and who and not answered.get("repeat"):
            ask = routines.get_ask(ask_id)
            draft = learn_from_ask(store, routines, ask, employee=who["id"], employee_name=who["name"])
            answered["routine"] = _routine_view(draft, routines)        # shown as its card; runs only after the owner approves it
        return answered
    if action == "check_now":
        if who is None:
            raise ValueError("Hire a client desk employee first")
        take_mail(store, routines, force=True)              # "Check now" includes the email that has just arrived
        live(store, routines, who["id"])
        stamp = dt.datetime.fromtimestamp(store.clock()).replace(microsecond=0).isoformat()
        return sweep(store, routines, occurrence=f"now:{stamp}", employee=who["id"], to_phone=False)
    raise ValueError("Unknown client desk action")
