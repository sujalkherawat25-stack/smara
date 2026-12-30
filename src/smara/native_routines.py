"""Learn-once routines: a job the owner ran or approved once, saved with a written scope, then done again and again without asking.

A routine says exactly what it will do every time: its steps and tools, who it may message (a segment of the client book),
which message templates (by fingerprint), which folders and services, how many a run and a day, how large an amount, and
when it runs (a schedule, or whenever the daily check finds a kind of item). The owner approves the routine itself once, on
one card that shows all of that, outward steps included. After that, a run inside the scope asks nothing.

Anything new stops only that item and asks; the other items carry on. New is: a recipient outside the segment (or an address
the owner never gave), a step or tool the routine does not have, a folder outside its folders, an amount or count over the
limit, a template whose words changed, a client who replied since the last message, or an error. Some steps are never
covered by a routine and ask every time, as without one: moving money, deleting or overwriting the owner's originals,
credential or key stores, passwords, OTPs and PINs, and anything to do with banking (`never_reason`).

The owner can see, pause, edit or revoke each routine. A change that widens what it may do needs the card again; one that
narrows it (fewer messages, a pause) takes effect at once. Every run and every item is written to the activity log, with
what was done and to whom.

Runs are kept in a ledger so a routine runs once per occurrence: a restart in the middle picks up where it stopped without
sending anything twice (the outbox key), and a PC that was asleep catches up once, with the latest missed occurrence only.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS routines (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, employee TEXT NOT NULL, kind TEXT NOT NULL, trigger TEXT NOT NULL, steps TEXT NOT NULL,
  scope TEXT NOT NULL, card TEXT NOT NULL, card_hash TEXT NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
  approved_hash TEXT NOT NULL DEFAULT '', approved_at REAL, created REAL NOT NULL, updated REAL NOT NULL,
  learned_from TEXT NOT NULL DEFAULT '', last_occurrence TEXT NOT NULL DEFAULT '', system INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, routine_id TEXT NOT NULL, occurrence TEXT NOT NULL, state TEXT NOT NULL, started REAL NOT NULL,
  finished REAL, done INTEGER NOT NULL DEFAULT 0, asked INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0,
  skipped_occurrences INTEGER NOT NULL DEFAULT 0, summary TEXT NOT NULL DEFAULT '', UNIQUE(routine_id, occurrence));
CREATE TABLE IF NOT EXISTS run_items (
  run_id TEXT NOT NULL, item TEXT NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', updated REAL NOT NULL,
  PRIMARY KEY(run_id, item));
CREATE TABLE IF NOT EXISTS asks (
  id TEXT PRIMARY KEY, routine_id TEXT NOT NULL, run_id TEXT NOT NULL, item TEXT NOT NULL, reason TEXT NOT NULL, what TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'open', created REAL NOT NULL, answered REAL, UNIQUE(routine_id, item));
"""

STATES = ("draft", "active", "paused", "revoked")
EVERY = ("day", "week", "month", "sweep")
MAX_LIMIT = 200
# Kinds of step that no routine ever covers: each asks the owner every time.
NEVER_LABELS = {"money": "moving money (a payment, refund or transfer)", "originals": "deleting or overwriting your own files",
                "credentials": "a credential or key store", "codes": "a password, OTP or PIN", "banking": "banking",
                "price": "sending a quotation (a promise about price)"}
MONEY = re.compile(r"\b(pay|payment|payout|refund|transfer|remit|upi|neft|rtgs|imps|razorpay|paytm|phonepe|gpay|settle|disburse|withdraw)\w*", re.I)
BANKING = re.compile(r"\b(bank|netbanking|net banking|onlinesbi|hdfcbank|icicibank|axisbank|kotak|yesbank|pnb|canara|ifsc|account number|cheque)\b", re.I)
CODES = re.compile(r"\b(password|passwd|otp|one[- ]time|pin|cvv|passcode|2fa|verification code)\b", re.I)
DELETES = re.compile(r"\b(delete|remove|erase|overwrite|replace|rmdir|rm|del|unlink|truncate|wipe)\b", re.I)
# The steps a routine can be made of, and whether each is outward (reaches someone outside this PC).
STEP_TOOLS = {
    "crm_plan_filings": ("Work out every client's filings and the documents each needs", False),
    "crm_find": ("Find the clients it is for", False),
    "crm_sweep": ("Check the client book for due follow-ups, deadlines, missing documents, stale leads and overdue fees", False),
    "crm_import": ("Read new client and lead rows from your sheet", False),
    "crm_send": ("Send a message", True),
    "crm_report": ("Send you a short report", False),
    # Odoo (native_odoo, odoo_routines): reading and DRAFTS only. Confirming, posting, payments and cancelling are no step here.
    "odoo_reorder": ("Find products below their reorder level in your Odoo and save one DRAFT purchase order per vendor", False),
    "odoo_dues": ("Write payment reminder drafts for overdue invoices in your Odoo, saved as a file (nothing is sent)", False),
    "odoo_gst": ("Work out last month's GST summary from the posted invoices in your Odoo, saved as a file", False),
    "odoo_routine_report": ("Send you a short report", False),
    # Smara's business book (native_books, books_routines): reading, DRAFTS and files only. Issuing, payments, stock changes and
    # cancelling ask the owner every time and are no step here.
    "books_review": ("Check the business book: stock to reorder, expiring batches, overdue customers, bills due", False),
    "books_reorder": ("Make one DRAFT purchase order per supplier for items at or below their reorder level", False),
    "books_dues": ("Write payment reminder drafts for overdue customers, saved as a file (nothing is sent)", False),
    "books_gst": ("Make last month's GSTR-1 upload file and GSTR-3B working (nothing is filed)", False),
    "books_routine_report": ("Send you a short report", False),
}
SWEEP_ITEMS = {"fee_overdue": "a client's fee is overdue", "docs_missing": "documents for a coming filing are missing",
               "lead_stale": "a lead has had no follow-up", "follow_up_due": "a follow-up is due",
               "deadline_soon": "a filing is due soon", "lead_new": "a new enquiry is waiting for its first reply",
               "lead_step": "a lead's follow-up is due in its plan", "quote_follow": "a quotation has had no answer",
               "client_welcome": "a lead has become a client", "meeting_soon": "a meeting is tomorrow"}


def store_path() -> Path:
    override = os.environ.get("SMARA_ROUTINES_DB")
    if override:
        return Path(override)
    from .native_profiles import state_path
    return state_path().parent / "routines.sqlite"


def _hash(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:20]


def never_reason(action: dict) -> str:
    """The kind of step no routine covers ("" when it is not one): it asks the owner every time."""
    tool = str(action.get("tool") or "")
    if tool == "crm_send" and action.get("template") in ("quote_send",):
        return "price"
    words = " ".join(str(action.get(k) or "") for k in ("tool", "kind", "template", "url", "path", "command", "what"))
    if tool in ("crm_send",) and action.get("template") in ("fee_reminder",):
        words = words.replace("fee_reminder", "")       # asking for a fee is a message, not moving money; paying it would be
    if CODES.search(words) or tool in ("browser_fill_code", "browser_login"):
        return "codes"
    if MONEY.search(words):
        return "money"
    if BANKING.search(words):
        return "banking"
    if action.get("credential") or re.search(r"credential|vault|\.ssh|\.aws|api[_-]?key|token|secret", words, re.I):
        return "credentials"
    if tool in ("file_replace", "file_delete") or (action.get("path") and DELETES.search(words)):
        return "originals"
    return ""


# ---------------------------------------------------------------------------------------------------------- the card
def describe_trigger(trigger: dict) -> str:
    every = trigger.get("every")
    at = trigger.get("at") or "09:00"
    if every == "day":
        return f"every day at {at}"
    if every == "week":
        return f"every {trigger.get('weekday', 'Monday')} at {at}"
    if every == "month":
        return f"on day {trigger.get('day', 1)} of every month at {at}"
    if every == "sweep":
        return f"whenever the daily check finds that {SWEEP_ITEMS.get(trigger.get('item'), trigger.get('item'))}"
    return str(every)


def describe_segment(segment: dict) -> str:
    if segment.get("client_ids"):
        # A list of named clients, never "your clients and leads": the card must show exactly who (30 Dec 2026, a card for
        # four named clients read as if it covered the whole book).
        names = []
        try:
            from .crm_store import CrmStore
            store = CrmStore()
            names = [store.client(c)["name"] for c in segment["client_ids"] if store.exists(c)]
        except Exception:  # noqa: BLE001 - the count below still says how many
            pass
        count = len(segment["client_ids"])
        shown = ", ".join(names[:12]) + (f" and {len(names) - 12} more" if len(names) > 12 else "")
        return f"only these {count} in the client book: {shown}" if names else f"only {count} named client(s) in the client book"
    kind = {"client": "your clients", "lead": "your leads"}.get(segment.get("kind"), "your clients and leads")
    bits = []
    if segment.get("tags"):
        bits.append("tagged " + ", ".join(segment["tags"]))
    if segment.get("gst"):
        bits.append({"monthly": "filing GST monthly", "qrmp": "filing GST quarterly (QRMP)", "composition": "under composition"}.get(segment["gst"], segment["gst"]))
    return f"{kind} in the client book{(' ' + ' and '.join(bits)) if bits else ''}"


def make_card(routine: dict, employee_name: str) -> str:
    """The one card the owner approves: exactly what the routine will do every time, outward steps marked."""
    if routine["steps"] and all(step["tool"].startswith("odoo_") for step in routine["steps"]):
        return _odoo_card(routine, employee_name)
    if routine["steps"] and all(step["tool"].startswith("books_") for step in routine["steps"]):
        return _books_card(routine, employee_name)
    scope = routine["scope"]
    lines = [f"{employee_name} will do this by itself, without asking you each time:", "",
             f"When: {describe_trigger(routine['trigger'])}", "Steps:"]
    from . import crm_templates
    for index, step in enumerate(routine["steps"], 1):
        label, outward = STEP_TOOLS.get(step["tool"], (step["tool"], True))
        extra = ""
        if step["tool"] == "crm_send":
            template = crm_templates.TEMPLATES.get(step.get("template"), {})
            extra = f": \"{template.get('title', step.get('template'))}\" by {step.get('channel', 'email')}"
        elif step["tool"] == "crm_find" and step.get("segment"):
            extra = f": {describe_segment(step['segment'])}"
        lines.append(f"  {index}. {label}{extra}{'  (OUTWARD: reaches the client)' if outward else ''}")
    if any(step["tool"] == "crm_send" for step in routine["steps"]):
        lines.append(f"Who: {describe_segment(scope.get('segment') or {})}, at the address you gave (verified). Anyone else asks you first.")
        if scope.get("inbound"):
            lines.append("Also: people who email you or fill your website form for the first time, at the address they used. Only the fixed "
                         "first reply goes to them, greeting them by first name; nothing else they wrote is in it.")
        if scope.get("templates"):
            from . import crm_templates as t
            lines.append("Message: " + "; ".join(f"\"{t.TEMPLATES[k]['title']}\"" for k in scope["templates"] if k in t.TEMPLATES)
                         + " (the exact words are fixed; if they change, it asks again)")
    limits = scope.get("limits") or {}
    bits = []
    if limits.get("per_run"):
        bits.append(f"at most {limits['per_run']} messages a run")
    if limits.get("per_day"):
        bits.append(f"{limits['per_day']} a day")
    if limits.get("amount_max"):
        from .crm_templates import rupees
        bits.append(f"amounts up to {rupees(limits['amount_max'])}")
    if bits:
        lines.append("Limits: " + ", ".join(bits))
    if scope.get("folders"):
        lines.append("Folders: " + "; ".join(scope["folders"]))
    uses = ["your client book"]
    for channel in scope.get("channels") or []:
        uses.append({"email": "email from your Gmail", "whatsapp": "WhatsApp (ready for you to tap send)"}.get(channel, channel))
    if any(step["tool"] == "crm_report" for step in routine["steps"]) or routine["trigger"].get("every") != "sweep":
        uses.append("a short report to you on your Smara chat")
    lines.append("Uses: " + ", ".join(uses))
    lines += ["", "It stops and asks you only for that item when: a new recipient, a new step or folder, an amount or count over the limit, "
              "changed message words, a reply from the client, or an error. The other items carry on.",
              "Never covered (asks every time): " + ", ".join(NEVER_LABELS.values()) + ".",
              "You can pause, change or stop it any time in Routines."]
    return "\n".join(lines)


def _odoo_card(routine: dict, employee_name: str) -> str:
    lines = [f"{employee_name} will do this by itself, without asking you each time:", "", f"When: {describe_trigger(routine['trigger'])}", "Steps:"]
    lines += [f"  {index}. {STEP_TOOLS[step['tool']][0]}" for index, step in enumerate(routine["steps"], 1)]
    if routine["scope"].get("folders"):
        lines.append("Files: " + "; ".join(routine["scope"]["folders"]))
    lines += ["Uses: your Odoo (reading and drafts only), and a short report to you on your Smara chat", "",
              "It only reads and saves drafts in Odoo. Confirming an order, posting an invoice or bill, recording a payment, cancelling, "
              "deleting, and sending anything to a customer or vendor are never covered: each asks you every time.",
              "You can pause, change or stop it any time in Routines."]
    return "\n".join(lines)


def _books_card(routine: dict, employee_name: str) -> str:
    lines = [f"{employee_name} will do this by itself, without asking you each time:", "", f"When: {describe_trigger(routine['trigger'])}", "Steps:"]
    lines += [f"  {index}. {STEP_TOOLS[step['tool']][0]}" for index, step in enumerate(routine["steps"], 1)]
    if routine["scope"].get("folders"):
        lines.append("Files: " + "; ".join(routine["scope"]["folders"]))
    lines += ["Uses: your business book in Smara (reading, drafts and files only), and a short report to you on your Smara chat", "",
              "Issuing an invoice, confirming an order, recording a payment, changing stock, cancelling, and sending or filing anything "
              "are never covered: each asks you every time.",
              "You can pause, change or stop it any time in Routines."]
    return "\n".join(lines)


class RoutineStore:
    def __init__(self, path: Path | None = None, clock=time.time):
        self.path = Path(path) if path else store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=15000")
        try:
            with db:
                yield db
        finally:
            db.close()

    # -------------------------------------------------------------------------------------------- records
    def _row(self, db, identity: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM routines WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise ValueError("No such routine")
        return row

    @staticmethod
    def _view(row) -> dict:
        item = dict(row)
        for key in ("trigger", "steps", "scope"):
            item[key] = json.loads(item[key])
        item["system"] = bool(item["system"])
        item["when"] = describe_trigger(item["trigger"])
        return item

    def get(self, identity: str) -> dict:
        with self.connect() as db:
            return self._view(self._row(db, identity))

    def all(self, employee: str = "", include_revoked: bool = False) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM routines ORDER BY system DESC, created").fetchall()
        out = [self._view(r) for r in rows if (include_revoked or r["state"] != "revoked") and (not employee or r["employee"] == employee)]
        return out

    def active(self, kind: str = "") -> list[dict]:
        return [r for r in self.all() if r["state"] == "active" and (not kind or r["kind"] == kind)]

    def draft(self, *, name: str, employee: str, employee_name: str, kind: str, trigger: dict, steps: list, scope: dict,
              learned_from: str = "", system: bool = False, state: str = "draft") -> dict:
        """Saves a routine as a draft (or active, for the system's own internal check) with its card."""
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:80]
        if not name:
            raise ValueError("Give the routine a short name")
        routine = {"trigger": clean_trigger(trigger), "steps": clean_steps(steps), "scope": clean_scope(scope)}
        card = make_card(routine, employee_name)
        now = self.clock()
        identity = "r_" + uuid.uuid4().hex[:12]
        approved = _hash(routine["trigger"], routine["steps"], routine["scope"]) if state == "active" else ""
        replaced = []
        with self.connect() as db:
            if state == "draft" and not system:
                # Learning the same job again (same employee, same kind, same "when") replaces the older card that was never
                # approved, so the owner sees one card for it, not two. Nothing approved is touched.
                replaced = [r["id"] for r in db.execute("SELECT id FROM routines WHERE employee=? AND kind=? AND trigger=? AND state='draft'",
                                                        (employee, kind, json.dumps(routine["trigger"])))]
                db.executemany("UPDATE routines SET state='revoked', updated=? WHERE id=?", [(now, old_id) for old_id in replaced])
            db.execute("""INSERT INTO routines(id,name,employee,kind,trigger,steps,scope,card,card_hash,state,approved_hash,approved_at,created,
                          updated,learned_from,system) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (identity, name, employee, kind, json.dumps(routine["trigger"]), json.dumps(routine["steps"]),
                        json.dumps(routine["scope"]), card, _hash(card), state, approved, now if state == "active" else None, now, now,
                        learned_from[:120], int(system)))
        for old_id in replaced:
            self.log("routine_replaced", old_id, name, outcome=f"replaced by {identity}")
        self.log("routine_saved", identity, name, outcome=state)
        return self.get(identity)

    def approve(self, identity: str, card_hash: str) -> dict:
        """The owner's yes to the card they saw. Refused if the routine changed since that card was made."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, identity)
            if row["state"] == "revoked":
                raise ValueError("This routine was stopped for good; learn it again to use it")
            if card_hash != row["card_hash"]:
                raise ValueError("The routine changed after this card was shown; look at the new card")
            approved = _hash(json.loads(row["trigger"]), json.loads(row["steps"]), json.loads(row["scope"]))
            db.execute("UPDATE routines SET state='active', approved_hash=?, approved_at=?, updated=? WHERE id=?",
                       (approved, self.clock(), self.clock(), identity))
        self.log("routine_approved", identity, row["name"], approval="owner")
        return self.get(identity)

    def set_state(self, identity: str, state: str) -> dict:
        if state not in ("paused", "active", "revoked"):
            raise ValueError("Pause, resume or stop a routine")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, identity)
            if row["state"] == "revoked":
                raise ValueError("This routine was stopped for good")
            if state == "active" and not row["approved_hash"]:
                raise ValueError("Approve the routine's card first")
            if state == "active" and row["approved_hash"] != _hash(json.loads(row["trigger"]), json.loads(row["steps"]), json.loads(row["scope"])):
                raise ValueError("This routine changed since you approved it; approve its new card")
            db.execute("UPDATE routines SET state=?, updated=? WHERE id=?", (state, self.clock(), identity))
            if state == "revoked":
                db.execute("UPDATE asks SET state='denied', answered=? WHERE routine_id=? AND state='open'", (self.clock(), identity))
        self.log({"paused": "routine_paused", "active": "routine_resumed", "revoked": "routine_revoked"}[state], identity, row["name"], approval="owner")
        return self.get(identity)

    def edit(self, identity: str, change: dict, employee_name: str) -> dict:
        """Changes limits, schedule, segment or folders. Narrowing (lower limits) keeps the routine running; anything that widens
        what it may do (higher limits, a new segment, new folders, another time) needs the card approved again."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, identity)
            if row["state"] == "revoked":
                raise ValueError("This routine was stopped for good")
            routine = self._view(row)
            scope, trigger = dict(routine["scope"]), dict(routine["trigger"])
            limits = dict(scope.get("limits") or {})
            widens = False
            for key in ("per_run", "per_day", "amount_max"):
                if key in change:
                    value = change[key]
                    if value is not None and (not isinstance(value, (int, float)) or value < 0):
                        raise ValueError(f"{key} must be a number")
                    old = limits.get(key)
                    if value is None or (old is not None and value > old) or old is None:
                        widens = widens or value is None or old is None or value > old
                    limits[key] = value
            scope["limits"] = {k: v for k, v in limits.items() if v is not None}
            for key in ("segment", "folders"):
                if key in change:
                    scope[key] = change[key]
                    widens = True
            if "trigger" in change:
                trigger = clean_trigger({**trigger, **change["trigger"]})
                widens = True
            if not any(STEP_TOOLS.get(step["tool"], ("", True))[1] for step in routine["steps"]):
                widens = False             # nothing in it reaches anyone but the owner: a new time or limit needs no new card
            new = {"trigger": trigger, "steps": routine["steps"], "scope": clean_scope(scope)}
            card = make_card(new, employee_name)
            approved = row["approved_hash"]
            state = row["state"]
            if widens:
                state = "draft"
            elif state == "active":
                approved = _hash(new["trigger"], new["steps"], new["scope"])     # narrower: the earlier yes covers it
            db.execute("UPDATE routines SET trigger=?, scope=?, card=?, card_hash=?, state=?, approved_hash=?, version=version+1, updated=? WHERE id=?",
                       (json.dumps(new["trigger"]), json.dumps(new["scope"]), card, _hash(card), state, approved, self.clock(), identity))
        self.log("routine_changed", identity, row["name"], outcome="needs your OK again" if widens else "narrower, still running", approval="owner")
        return self.get(identity)

    # -------------------------------------------------------------------------------------------- the scope check
    def covers(self, routine: dict, action: dict, counts: dict) -> tuple[str, str]:
        """("ok", "") when the routine covers this step; ("ask", why) when it is new; ("never", why) when no routine may.

        `action`: tool, template, fingerprint, channel, client (a client book view), contact, recipient, amount, path, replied.
        `counts`: sent_run and sent_day, this routine's messages so far."""
        kind = never_reason(action)
        if kind:
            return "never", NEVER_LABELS[kind]
        if routine["state"] != "active":
            return "ask", "the routine is " + routine["state"]
        if routine["approved_hash"] != _hash(routine["trigger"], routine["steps"], routine["scope"]):
            return "ask", "the routine changed since you approved it"
        scope = routine["scope"]
        tool = action.get("tool")
        if tool not in (scope.get("tools") or []) or tool not in {s["tool"] for s in routine["steps"]}:
            return "ask", f"a new step ({tool})"
        if action.get("path"):
            folders = [os.path.normcase(os.path.abspath(f)) for f in scope.get("folders") or []]
            where = os.path.normcase(os.path.abspath(str(action["path"])))
            if not any(where == f or where.startswith(f.rstrip("\\/") + os.sep) for f in folders):
                return "ask", "a folder it was not given"
        if tool == "crm_send":
            templates = scope.get("templates") or {}
            if action.get("template") not in templates:
                return "ask", "a message it was not given"
            if templates[action["template"]] != action.get("fingerprint"):
                return "ask", "the message's words changed since you approved it"
            if action.get("channel") not in (scope.get("channels") or []):
                return "ask", f"a new way of sending ({action.get('channel')})"
            reason = recipient_problem(scope.get("segment") or {}, action,
                                       first_reply=bool(scope.get("inbound")) and action.get("template") == "lead_welcome")
            if reason:
                return "ask", reason
            if action.get("replied"):
                return "ask", "the client replied since the last message: " + str(action["replied"])[:120]
            limits = scope.get("limits") or {}
            if limits.get("amount_max") is not None and float(action.get("amount") or 0) > float(limits["amount_max"]):
                return "ask", "an amount over the limit"
            if limits.get("per_run") is not None and counts.get("sent_run", 0) >= limits["per_run"]:
                return "ask", "more messages than the limit for one run"
            if limits.get("per_day") is not None and counts.get("sent_day", 0) >= limits["per_day"]:
                return "ask", "more messages than the limit for one day"
        return "ok", ""

    # -------------------------------------------------------------------------------------------- runs
    def start_run(self, routine: dict, occurrence: str, skipped: int = 0) -> tuple[dict, bool]:
        """(the run, resumed). One run per occurrence: the same occurrence again resumes it instead of starting a second."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM runs WHERE routine_id=? AND occurrence=?", (routine["id"], occurrence)).fetchone()
            if row:
                return dict(row), True
            identity = "u_" + uuid.uuid4().hex[:12]
            db.execute("INSERT INTO runs(id,routine_id,occurrence,state,started,skipped_occurrences) VALUES(?,?,?,?,?,?)",
                       (identity, routine["id"], occurrence, "running", self.clock(), skipped))
            db.execute("UPDATE routines SET last_occurrence=? WHERE id=? AND last_occurrence<?", (occurrence, routine["id"], occurrence))
            run = dict(db.execute("SELECT * FROM runs WHERE id=?", (identity,)).fetchone())
        self.log("run_started", routine["id"], routine["name"], detail={"occurrence": occurrence, "missed_occurrences_skipped": skipped})
        return run, False

    def item_state(self, run_id: str, item: str) -> str:
        with self.connect() as db:
            row = db.execute("SELECT state FROM run_items WHERE run_id=? AND item=?", (run_id, item)).fetchone()
        return row["state"] if row else ""

    def set_item(self, run_id: str, item: str, state: str, detail: str = "") -> None:
        with self.connect() as db:
            db.execute("INSERT INTO run_items(run_id,item,state,detail,updated) VALUES(?,?,?,?,?) ON CONFLICT(run_id,item) DO UPDATE SET state=excluded.state, detail=excluded.detail, updated=excluded.updated",
                       (run_id, item, state, detail[:300], self.clock()))

    def finish_run(self, run_id: str, summary: str = "") -> dict:
        with self.connect() as db:
            counts = {r["state"]: r["n"] for r in db.execute("SELECT state, COUNT(*) n FROM run_items WHERE run_id=? GROUP BY state", (run_id,))}
            db.execute("UPDATE runs SET state='done', finished=?, done=?, asked=?, failed=?, summary=? WHERE id=? AND state='running'",
                       (self.clock(), counts.get("done", 0), counts.get("asked", 0) + counts.get("never", 0), counts.get("failed", 0), summary[:1000], run_id))
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row)

    def unfinished_runs(self) -> list[dict]:
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM runs WHERE state='running'")]

    def runs(self, routine_id: str = "", limit: int = 30) -> list[dict]:
        with self.connect() as db:
            if routine_id:
                rows = db.execute("SELECT * FROM runs WHERE routine_id=? ORDER BY started DESC LIMIT ?", (routine_id, limit)).fetchall()
            else:
                rows = db.execute("SELECT * FROM runs ORDER BY started DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # -------------------------------------------------------------------------------------------- asks
    def ask(self, routine_id: str, run_id: str, item: str, reason: str, what: dict) -> dict:
        """One item put to the owner. The same item asked again is the same ask (it is not asked twice)."""
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO asks(id,routine_id,run_id,item,reason,what,created) VALUES(?,?,?,?,?,?,?)",
                       ("a_" + uuid.uuid4().hex[:12], routine_id, run_id, item, reason[:300], json.dumps(what, ensure_ascii=False, default=str)[:4000], self.clock()))
            row = db.execute("SELECT * FROM asks WHERE routine_id=? AND item=?", (routine_id, item)).fetchone()
        return {**dict(row), "what": json.loads(row["what"])}

    def asks(self, state: str = "open") -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM asks WHERE state=? ORDER BY created", (state,)).fetchall()
        return [{**dict(r), "what": json.loads(r["what"])} for r in rows]

    def settle(self, item: str, note: str) -> int:
        """Items still waiting for the owner that a routine has since done: no longer waiting. Returns how many."""
        with self.connect() as db:
            return db.execute("UPDATE asks SET state='covered', answered=?, reason=? WHERE item=? AND state='open'",
                              (self.clock(), note[:300], item)).rowcount

    def replace_older(self, pattern: str, keep: str) -> int:
        with self.connect() as db:
            return db.execute("UPDATE asks SET state='replaced', answered=? WHERE item LIKE ? AND item!=? AND state='open'",
                              (self.clock(), pattern, keep)).rowcount

    def expire(self, routine_id: str, current: set) -> list[str]:
        """Closes this routine's open questions whose item the latest check no longer finds (paid, filed, past). Returns their items."""
        with self.connect() as db:
            rows = [r["item"] for r in db.execute("SELECT item FROM asks WHERE routine_id=? AND state='open'", (routine_id,)) if r["item"] not in current]
            db.executemany("UPDATE asks SET state='expired', answered=? WHERE routine_id=? AND item=? AND state='open'",
                           [(self.clock(), routine_id, item) for item in rows])
        return rows

    def reword(self, item: str, reason: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE asks SET reason=? WHERE item=? AND state='open'", (reason[:300], item))

    def restate(self, ask_id: str, what: dict) -> None:
        """The same open question with corrected words of the message it is about."""
        with self.connect() as db:
            db.execute("UPDATE asks SET what=? WHERE id=? AND state='open'", (json.dumps(what, ensure_ascii=False, default=str)[:4000], ask_id))

    def get_ask(self, ask_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM asks WHERE id=?", (ask_id,)).fetchone()
        if row is None:
            raise ValueError("No such question")
        return {**dict(row), "what": json.loads(row["what"])}

    def answer(self, ask_id: str, allow: bool) -> dict:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM asks WHERE id=?", (ask_id,)).fetchone()
            if row is None:
                raise ValueError("No such question")
            if row["state"] != "open":
                return {**dict(row), "what": json.loads(row["what"]), "repeat": True}
            db.execute("UPDATE asks SET state=?, answered=? WHERE id=?", ("allowed" if allow else "denied", self.clock(), ask_id))
            row = db.execute("SELECT * FROM asks WHERE id=?", (ask_id,)).fetchone()
        self.log("ask_answered", row["routine_id"], row["item"], outcome="allowed" if allow else "denied", approval="owner")
        return {**dict(row), "what": json.loads(row["what"])}

    # -------------------------------------------------------------------------------------------- activity log
    def log(self, action: str, routine_id: str, target: str, *, detail=None, outcome: str = "", approval: str = "routine") -> None:
        try:
            from . import agent_audit
            agent_audit.record("desktop", "routine", action, task=routine_id, target=str(target)[:300], detail=detail, outcome=outcome,
                               approval=approval)
        except Exception:  # noqa: BLE001 - the log must never stop a run; record() itself never raises
            pass


# ---------------------------------------------------------------------------------------------------------- cleaning
def clean_trigger(trigger: dict) -> dict:
    if not isinstance(trigger, dict) or trigger.get("every") not in EVERY:
        raise ValueError("Say when it runs: every day, week or month, or whenever the daily check finds something")
    out = {"every": trigger["every"]}
    if trigger["every"] == "sweep":
        if trigger.get("item") not in SWEEP_ITEMS:
            raise ValueError("Which finding of the daily check: " + ", ".join(SWEEP_ITEMS))
        out["item"] = trigger["item"]
        return out
    at = str(trigger.get("at") or "09:00").strip()
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", at)
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        raise ValueError("Give the time as HH:MM")
    out["at"] = f"{int(match[1]):02d}:{match[2]}"
    if trigger["every"] == "week":
        weekday = str(trigger.get("weekday") or "Monday").capitalize()
        if weekday not in WEEKDAYS:
            raise ValueError("Give a day of the week")
        out["weekday"] = weekday
    if trigger["every"] == "month":
        number = trigger.get("day", 1)
        if type(number) is not int or not 1 <= number <= 28:
            raise ValueError("Give a day of the month from 1 to 28")
        out["day"] = number
    return out


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def clean_steps(steps: list) -> list:
    if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
        raise ValueError("A routine has 1 to 12 steps")
    out = []
    for step in steps:
        if not isinstance(step, dict) or step.get("tool") not in STEP_TOOLS:
            raise ValueError("A routine can only use these steps: " + ", ".join(STEP_TOOLS))
        clean = {"tool": step["tool"]}
        if step["tool"] == "crm_send":
            from . import crm_templates
            if step.get("template") not in crm_templates.TEMPLATES:
                raise ValueError("Unknown message template")
            if step.get("channel") not in ("email", "whatsapp"):
                raise ValueError("Send by email or WhatsApp")
            clean.update(template=step["template"], channel=step["channel"])
        if step["tool"] == "crm_find":
            clean["segment"] = clean_segment(step.get("segment") or {})
        if step["tool"] == "crm_import" and step.get("path"):
            clean["path"] = str(step["path"])[:400]
        out.append(clean)
    return out


def clean_segment(segment: dict) -> dict:
    out = {}
    if segment.get("kind") in ("client", "lead"):
        out["kind"] = segment["kind"]
    tags = segment.get("tags") or []
    if isinstance(tags, str):
        tags = [t for t in tags.split(",")]
    tags = sorted({str(t).strip().lower() for t in tags if str(t).strip()})
    if tags:
        out["tags"] = tags[:8]
    if segment.get("gst") in ("monthly", "qrmp", "composition"):
        out["gst"] = segment["gst"]
    if segment.get("client_ids"):
        out["client_ids"] = sorted({str(c) for c in segment["client_ids"]})[:500]
    return out


def clean_scope(scope: dict) -> dict:
    limits = {}
    for key in ("per_run", "per_day"):
        value = (scope.get("limits") or {}).get(key)
        if value is not None:
            if type(value) is not int or not 0 <= value <= MAX_LIMIT:
                raise ValueError(f"Limits are whole numbers up to {MAX_LIMIT}")
            limits[key] = value
    if "per_run" in limits and "per_day" in limits:
        limits["per_run"] = min(limits["per_run"], limits["per_day"])      # one run never does more than a whole day allows
    if (scope.get("limits") or {}).get("amount_max") is not None:
        value = scope["limits"]["amount_max"]
        if not isinstance(value, (int, float)) or value < 0:
            raise ValueError("The amount limit must be a number")
        limits["amount_max"] = float(value)
    templates = scope.get("templates") or {}
    channels = sorted({c for c in scope.get("channels") or [] if c in ("email", "whatsapp")})
    folders = [str(f)[:400] for f in scope.get("folders") or []][:10]
    tools = sorted({t for t in scope.get("tools") or [] if t in STEP_TOOLS})
    out = {"tools": tools, "templates": dict(sorted(templates.items())), "channels": channels, "segment": clean_segment(scope.get("segment") or {}),
           "folders": folders, "limits": limits}
    if scope.get("inbound") is True and set(templates) == {"lead_welcome"}:        # only ever the fixed first reply
        out["inbound"] = True
    return out


def in_segment(segment: dict, client: dict) -> bool:
    if segment.get("client_ids") and client.get("id") not in segment["client_ids"]:
        return False
    if segment.get("kind") and client.get("kind") != segment["kind"]:
        return False
    if segment.get("gst") and client.get("gst") != segment["gst"]:
        return False
    tags = set(client.get("tags") or [])
    return all(tag in tags for tag in segment.get("tags") or [])


def recipient_problem(segment: dict, action: dict, first_reply: bool = False) -> str:
    client, contact = action.get("client") or {}, action.get("contact") or {}
    if not client or not in_segment(segment, client):
        return "a recipient outside the approved group"
    if not contact or not (contact.get("verified") or (first_reply and contact.get("wrote_first"))):
        return "an address you never gave (read from a message or document)"
    if contact.get("opted_out"):
        return "the client asked not to be messaged"
    if action.get("recipient") not in (contact.get("email"), contact.get("phone")):
        return "an address that is not the client's saved one"
    return ""


# ---------------------------------------------------------------------------------------------------------- the clock
def latest_occurrence(trigger: dict, now: float) -> dt.datetime | None:
    """The most recent time this schedule was due at or before `now` (local clock), or None for sweep-driven routines."""
    every = trigger.get("every")
    if every == "sweep":
        return None
    hour, minute = (int(x) for x in str(trigger.get("at") or "09:00").split(":"))
    local = dt.datetime.fromtimestamp(now)
    candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if every == "day":
        return candidate if candidate <= local else candidate - dt.timedelta(days=1)
    if every == "week":
        target = WEEKDAYS.index(trigger.get("weekday", "Monday"))
        candidate -= dt.timedelta(days=(candidate.weekday() - target) % 7)
        return candidate if candidate <= local else candidate - dt.timedelta(days=7)
    if every == "month":
        candidate = candidate.replace(day=int(trigger.get("day", 1)))
        if candidate > local:
            year, month = (candidate.year - 1, 12) if candidate.month == 1 else (candidate.year, candidate.month - 1)
            candidate = candidate.replace(year=year, month=month)
        return candidate
    return None


def missed_between(trigger: dict, last: str, latest: dt.datetime) -> int:
    """How many occurrences after `last` and before `latest` were missed (the PC was off or asleep). They are not run."""
    if not last:
        return 0
    try:
        previous = dt.datetime.fromisoformat(last)
    except ValueError:
        return 0
    step = {"day": dt.timedelta(days=1), "week": dt.timedelta(days=7)}.get(trigger.get("every"))
    if step:
        return max(0, int((latest - previous) / step) - 1)
    if trigger.get("every") == "month":
        return max(0, (latest.year - previous.year) * 12 + latest.month - previous.month - 1)
    return 0
