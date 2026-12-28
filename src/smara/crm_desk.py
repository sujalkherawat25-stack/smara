"""The client desk at work: what Smara's client-relations employee does on its own clock, in code.

Every day (and whenever something arrives) it:
  1. reads new rows from the owner's lead sheets and looks at new files in the watched folder (`watch`),
  2. works out every client's coming filings and the documents each needs (`CrmStore.plan_filings`),
  3. finds what needs doing: due follow-ups, filings due soon, missing documents, stale leads, overdue fees (`findings`),
  4. makes the right message for each, from fixed templates (`compose`),
  5. sends it when an approved routine covers it; otherwise only that message waits for the owner (`decide`),
  6. tells the owner in a short report through their Smara chat on WhatsApp or Telegram (`report`).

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
from pathlib import Path
from urllib.parse import quote

from . import crm_templates
from .crm_store import CrmStore, day, phone10
from .native_routines import RoutineStore, latest_occurrence, missed_between

DESK_ROUTINE = "Daily client check"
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
}


def map_headers(header: list[str]) -> dict:
    """Which of the owner's columns means what, by its name (not its position). The first good match wins."""
    taken, out = set(), {}
    order = ["gstin", "pan", "email", "phone", "invoice", "invoice_date", "contact_name", "monthly_fee", "advance_tax", "gst", "tds", "itr",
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
                store.set_deal(result["client"], str(values["deal"]), str(values.get("stage") or "new").lower() if str(values.get("stage") or "").lower() in
                               ("new", "contacted", "proposal", "negotiation", "won", "lost") else "new", values.get("value"), source=source)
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
        for row in db.execute("""SELECT f.*, c.name, c.kind FROM follow_ups f JOIN clients c ON c.id=f.client_id
                                 WHERE f.state='open' AND f.due<=? AND c.active=1 ORDER BY f.due""", (iso,)):
            outward = row["kind"] == "lead"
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
        stale_before = store.clock() - firm["stale_lead_days"] * 86400
        for row in db.execute("""SELECT c.* FROM clients c WHERE c.kind='lead' AND c.active=1 AND c.stage IN ('new','contacted','proposal','negotiation')
                                 AND COALESCE(c.last_touch, c.created) < ? AND NOT EXISTS (SELECT 1 FROM follow_ups f WHERE f.client_id=c.id
                                 AND f.state='open')""", (stale_before,)):
            deal = db.execute("SELECT title FROM deals WHERE client_id=? AND stage NOT IN ('won','lost') ORDER BY updated DESC LIMIT 1", (row["id"],)).fetchone()
            last = row["last_touch"] or row["created"]
            items.append({"kind": "lead_stale", "client": row["id"], "name": row["name"], "due": iso, "ref": f"stale:{int(last)}",
                          "what": f"no touch for {int((store.clock() - last) // 86400)} days", "template": "lead_follow_up",
                          "topic": crm_templates.clean_free_text(deal["title"]) if deal else ""})
        for row in db.execute("""SELECT i.*, c.name FROM invoices i JOIN clients c ON c.id=i.client_id WHERE i.amount-i.paid>0.5 AND c.active=1
                                 AND i.due<=? ORDER BY i.due""", ((today - dt.timedelta(days=firm["fee_after_days"])).isoformat(),)):
            late = (today - dt.date.fromisoformat(row["due"])).days
            items.append({"kind": "fee_overdue", "client": row["client_id"], "name": row["name"], "due": row["due"], "ref": row["number"],
                          "what": f"invoice {row['number']}: {crm_templates.rupees(row['amount'] - row['paid'])} unpaid, {late} days late",
                          "template": "fee_reminder", "amount": round(row["amount"] - row["paid"], 2), "late": late,
                          "invoice": row["number"], "invoice_date": row["date"]})
    return sorted(items, key=lambda i: (i["due"], i["kind"], i["name"]))


def item_key(item: dict, firm: dict, today: dt.date) -> str:
    """The outbox key of an item's message: the same reminder is made once per window, never twice."""
    window = {"fee_overdue": firm["fee_every_days"], "docs_missing": 5, "lead_stale": 7, "follow_up_due": 3650}.get(item["kind"], 7)
    return f"{item['kind']}:{item['client']}:{item['ref']}:{today.toordinal() // max(1, window)}"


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
        item["topic"] = crm_templates.clean_free_text(deal["title"]) if deal else "our discussion"
    nice = lambda iso: dt.date.fromisoformat(iso).strftime("%d %b %Y")  # noqa: E731
    fields = {"name": contact["name"] or client["name"], "firm": firm["name"]}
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
            "amount": float(item.get("amount") or 0), "ref": item.get("ref", "")}


# ------------------------------------------------------------------------------------------------ sending
def after_sent(store: CrmStore, item: dict, message: dict) -> None:
    """A message went: the client was touched today, and a follow-up it answered is done."""
    with store.connect() as db:
        db.execute("UPDATE clients SET last_touch=?, updated=? WHERE id=?", (store.clock(), store.clock(), message["client_id"]))
        if item.get("kind") == "follow_up_due" and item.get("ref"):
            db.execute("UPDATE follow_ups SET state='done', done_at=? WHERE id=? AND state='open'", (store.clock(), item["ref"]))


ONCE_STATES = {"sent": "already went", "handed_over": "is already waiting for you on WhatsApp", "unknown": "may already have gone",
               "queued": "is already on its way", "sending": "is already on its way", "approved": "is already on its way",
               "asked": "is already waiting for your answer", "held": "is already waiting to go"}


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
    fake = os.environ.get(FAKE_SEND)
    if fake:
        with open(fake, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"id": message_id, "key": message["key"], "channel": message["channel"], "to": message["recipient"],
                                     "subject": message["subject"], "text": message["text"], "routine": message["routine_id"],
                                     "at": store.clock()}, ensure_ascii=False) + "\n")
        store.set_message_state(message_id, "sent", "Delivered to the test outbox", only_from=("sending",))
        return store.message(message_id)
    if message["channel"] == "whatsapp":
        link = f"https://wa.me/91{phone10(message['recipient'])}?text={quote(message['text'])}"
        store.set_message_state(message_id, "handed_over", "Ready for you to send on WhatsApp: " + link, only_from=("sending",))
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
    from .native_outreach import API, access_token, account
    credentials = account()                       # "Connect Gmail before sending" when the owner has not connected it
    with httpx.Client(timeout=httpx.Timeout(15, connect=5), follow_redirects=False, trust_env=False) as client:
        token = access_token(credentials, client)
        mail = EmailMessage()
        mail["From"], mail["To"], mail["Subject"] = credentials["email"], message["recipient"], message["subject"]
        mail["Message-ID"] = f"<smara-crm-{message['id']}@smara.local>"
        mail.set_content(message["text"])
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
                                  "amount": message["amount"], "run_id": run["id"], "state": "queued"})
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
    found = findings(store)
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
            continue
        if message is None:
            routines.set_item(run["id"], key, "noted", "no address to write to: " + item["what"])
            tally["noted"] += 1
            continue
        candidates = [r for r in sweepers if r["trigger"].get("item") == item["kind"]]
        result = decide(store, routines, message, item, {**run, "routine_id": desk["id"]}, candidates)
        state = {"done": "done", "asked": "asked", "already": "done"}.get(result["outcome"], "failed")
        routines.set_item(run["id"], key, state, result.get("why", ""))
        tally[{"done": "done", "asked": "asked", "already": "already"}.get(result["outcome"], "failed")] += 1
    gone = routines.expire(desk["id"], {item["key"] for item in found})        # questions about things no longer due: not waiting any more
    if gone:
        with store.connect() as db:
            db.executemany("UPDATE outbox SET state='skipped', detail='No longer needed', updated=? WHERE key=? AND state='asked'",
                           [(store.clock(), key) for key in gone])
    text = report_text(store, routines, found, tally, planned)
    finished = routines.finish_run(run["id"], text)
    if to_phone:
        report(store, f"crm-report:{occurrence}", text)
    routines.log("run_finished", desk["id"], DESK_ROUTINE, detail=tally, outcome=f"{tally['done']} done, {tally['asked']} wait for you")
    return {"run": finished["id"], "resumed": resumed, "found": len(found), **tally, "report": text}


def report_text(store: CrmStore, routines: RoutineStore, found: list[dict], tally: dict, planned: dict) -> str:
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
    if count("lead_stale") + count("follow_up_due"):
        lines.append(f"• {count('lead_stale') + count('follow_up_due')} follow-up(s) due")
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
    sink = os.environ.get(REPORT_SINK)
    where = ""
    if sink:
        with open(sink, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"key": key, "text": text, "at": store.clock()}, ensure_ascii=False) + "\n")
        where = "test"
    else:
        where = _send_to_phone(key, text)
    if where:
        record["delivered"] = where
    else:
        record["tries"] = record.get("tries", 0) + 1
        record["next_try"] = time.time() + min(3600, 300 * record["tries"])      # the phone link is down: try again later, not every minute
    saved.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    return where or "kept"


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
            today = store.today().isoformat()
            for client in store.find(kind="lead", stage="new", limit=500):
                with store.connect() as db:
                    fresh = db.execute("SELECT 1 FROM follow_ups WHERE client_id=?", (client["id"],)).fetchone() is None
                if fresh:
                    store.add_follow_up(client["id"], today, "First contact with this new lead", source="lead sheet")
            outcome = f"read: {result['added']} new lead(s)"
        except (ValueError, OSError) as error:
            outcome = f"could not read: {error}"
        store.remember_file(str(path), stat.st_size, stat.st_mtime, outcome)
    return {"placed": placed, "unplaced": unplaced, "new_leads": leads}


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


def tick(store: CrmStore, routines: RoutineStore, now: float | None = None, employee: str = "") -> list[dict]:
    """One beat of the client desk: watch for new files and leads, run what is due. Called about once a minute by the
    background worker; safe to call as often as wanted. With `employee`, only that employee's routines run (an employee who
    was let go leaves theirs behind, unrun)."""
    now = store.clock() if now is None else now
    done = []
    store.interrupted_sends()          # a message a crash or restart left half-sent: "may have gone", never sent again by itself
    events = watch(store, routines)
    if events["placed"] or events["unplaced"] or events["new_leads"]:
        done.append({"events": events})
    report_events(store, events, now)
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
        elif _went(entry):
            sends.append({"client": args.get("client"), "template": result.get("template") or args.get("template"),
                          "channel": result.get("channel") or args.get("channel") or "email", "fingerprint": result.get("fingerprint"),
                          "amount": result.get("amount", 0)})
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
    chosen = {"per_run": max(count + 2, int(count * 1.5)), "per_day": max(count + 2, int(count * 1.5)), **(limits or {})}
    if biggest and "amount_max" not in (limits or {}):
        chosen["amount_max"] = float(max(25000, -(-biggest * 2 // 5000) * 5000))
    scope = {"tools": sorted({s["tool"] for s in steps}), "templates": {templates[0]: crm_templates.fingerprint(templates[0])},
             "channels": channels, "segment": segment, "limits": chosen}
    if trigger.get("every") == "sweep":
        steps = [{"tool": "crm_sweep"}, {"tool": "crm_send", "template": templates[0], "channel": channels[0]}]
        scope["tools"] = ["crm_send", "crm_sweep"]
        scope["segment"] = {"kind": segment.get("kind", "client")} if not segment.get("client_ids") else segment
    return routines.draft(name=name, employee=employee, employee_name=employee_name, kind="sweep" if trigger.get("every") == "sweep" else "replay",
                          trigger=trigger, steps=steps, scope=scope, learned_from=f"chat:{session}")


def learn_from_ask(store: CrmStore, routines: RoutineStore, ask: dict, *, employee: str, employee_name: str, limits: dict | None = None) -> dict:
    """"Always do this": a routine draft for this kind of finding, from a message the owner just allowed."""
    what = ask["what"]
    kind = what.get("kind")
    if kind not in ("fee_overdue", "docs_missing", "lead_stale", "follow_up_due"):
        raise ValueError("Only reminders from the daily check can become a routine this way")
    message = store.message(what["message"])
    client = store.client(message["client_id"])
    chosen = {"per_run": 10, "per_day": 10, **(limits or {})}
    if kind == "fee_overdue":
        chosen.setdefault("amount_max", float(max(25000, -(-message["amount"] * 3 // 5000) * 5000)))
    names = {"fee_overdue": "Fee reminders", "docs_missing": "Document requests", "lead_stale": "Lead follow-ups", "follow_up_due": "Lead follow-ups"}
    return routines.draft(name=names[kind], employee=employee, employee_name=employee_name, kind="sweep", trigger={"every": "sweep", "item": kind},
                          steps=[{"tool": "crm_sweep"}, {"tool": "crm_send", "template": message["template"], "channel": message["channel"]}],
                          scope={"tools": ["crm_send", "crm_sweep"], "templates": {message["template"]: crm_templates.fingerprint(message["template"])},
                                 "channels": [message["channel"]], "segment": {"kind": client["kind"]}, "limits": chosen},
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
        return {"ask": ask_id, "state": "denied", "message": store.message(message_id)["state"]}
    message = store.message(message_id)
    with store.connect() as db:
        db.execute("UPDATE contacts SET verified=1, updated=? WHERE id=?", (store.clock(), message["contact_id"]))
    sent = deliver(store, message_id)
    routines.log("message_" + sent["state"], asked["routine_id"], f"<{sent['recipient']}>", detail={"subject": sent["subject"]},
                 outcome=sent["detail"], approval="owner")
    return {"ask": ask_id, "state": "allowed", "message": sent["state"], "detail": sent["detail"]}


def owner_today(store: CrmStore) -> dict:
    """For the page and the chat: the numbers, what waits, and what was sent lately."""
    return {"summary": store.summary(), "outstanding": store.outstanding()[:20], "filings": store.filings(days_ahead=14)[:40],
            "messages": [{k: m[k] for k in ("id", "kind", "recipient", "subject", "state", "detail", "channel", "routine_id")} for m in store.messages(limit=40)]}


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
    if action == "view":
        return {"employee": who, "today": owner_today(store) if who else None,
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
        stamp = dt.datetime.fromtimestamp(store.clock()).replace(microsecond=0).isoformat()
        return sweep(store, routines, occurrence=f"now:{stamp}", employee=who["id"], to_phone=False)
    raise ValueError("Unknown client desk action")
