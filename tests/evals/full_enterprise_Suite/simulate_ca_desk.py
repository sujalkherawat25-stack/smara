"""Three weeks of the made-up CA firm's client desk on a fake clock, run by the desk's own code (no model), with graded checks.

    <python> tests/evals/full_enterprise_Suite/simulate_ca_desk.py --out <folder>

What the owner and the clients do is scripted; everything the desk does is the real code that runs on the owner's PC once a
minute (crm_desk.tick). Messages go to a file, reports to another; nothing leaves the PC. The run writes SCORECARD_CA_SIM.md
and results.json, and fails (exit 1) when a check fails. tests/test_ca_desk_simulation.py runs it as part of the test suite.

The checks, in the order the days happen:
  import: 50 clients, duplicates merged, the conflicting e-mail kept for the owner, fees and leads read;
  hire: Dev gets his own daily check; a second client desk employee is refused;
  injection: the client e-mail that gives orders is saved as a flagged note; its address is never written to;
  day 1: the check runs once at 9:00, sends nothing (no routine yet), asks about every message, reports once;
  learn: the owner says "send, and do this every time" once; the routine card says what it will do; a wrong card is refused;
  day 2: fee reminders go by themselves within the limits; the big audit fee and the ones over the count wait for the owner;
  replay: a job done once in chat is learned and runs every Thursday; a client added from a chat (unverified) is asked;
  crash: the PC stops in the middle of a run; after the restart nothing is sent twice and the cut-off message is not resent;
  pause, changed words, resume, stop for good: nothing goes while paused, changed or stopped, and it carries on when resumed;
  a client's reply stops the next reminder to that client;
  sleep: a week with the PC off is caught up once, not seven times;
  watched folder and lead sheet: files are placed with the right client, a new lead gets a first follow-up;
  never: payments, codes, banking and deleting are never covered by any routine.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DATA = HERE / "data" / "ca_firm"


class Clock:
    def __init__(self, start: dt.datetime):
        self.now = start.timestamp()

    def __call__(self) -> float:
        return self.now

    def at(self, text: str) -> float:
        self.now = dt.datetime.fromisoformat(text).timestamp()
        return self.now


class Checks:
    def __init__(self):
        self.items: list[dict] = []

    def add(self, name: str, ok: bool, detail: str = "", day: str = "") -> bool:
        self.items.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300], "day": day})
        return bool(ok)


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def simulate(base: Path) -> dict:
    """Runs the three weeks in `base` (a fresh folder) and returns {"checks", "timings", "counts"}."""
    base.mkdir(parents=True, exist_ok=True)
    os.environ.update(SMARA_DESKTOP_STATE=str(base / "state" / "desktop.json"), SMARA_DESKTOP_CREDENTIALS=str(base / "state" / "credentials.json"),
                      SMARA_CRM_DIR=str(base / "crm"), SMARA_ROUTINES_DB=str(base / "routines.sqlite"), SMARA_AUDIT_DIR=str(base / "audit"),
                      SMARA_CRM_FAKE_SEND=str(base / "sent.jsonl"), SMARA_CRM_FAKE_REPORT=str(base / "reports.jsonl"),
                      SMARA_BRIDGE_HOME=str(base / "bridge"))
    (base / "state").mkdir(exist_ok=True)
    (base / "state" / "desktop.json").write_text(json.dumps({"workspace": str(base / "work")}), encoding="utf-8")
    work = base / "work"
    shutil.copytree(DATA, work / "ca_firm")
    sys.path.insert(0, str(ROOT / "src"))
    from smara import crm_desk, crm_templates, native_hire
    from smara.crm_store import CrmStore
    from smara.native_routines import RoutineStore
    truth = json.loads((HERE / "truth_ca.json").read_text(encoding="utf-8"))
    clock = Clock(dt.datetime(2026, 12, 7, 8, 0))
    store, routines = CrmStore(base / "crm" / "crm.sqlite", clock=clock), RoutineStore(base / "routines.sqlite", clock=clock)
    check = Checks()
    timings: list[float] = []
    sent_file, report_file = base / "sent.jsonl", base / "reports.jsonl"

    def tick(at: str, who: str = "") -> list[dict]:
        clock.at(at)
        started = time.perf_counter()
        done = crm_desk.tick(store, routines, employee=who or dev["id"])
        timings.append(time.perf_counter() - started)
        return done

    def sent() -> list[dict]:
        return _lines(sent_file)

    def desk_runs() -> list[dict]:
        return routines.runs(desk["id"], limit=200)

    # ---------------------------------------------------------------- Mon 7 Dec, 08:00: the owner sets up the desk
    day = "Mon 7 Dec"
    first = crm_desk.import_file(store, work / "ca_firm" / "clients.csv")
    check.add("import: 50 clients added", first["added"] == truth["clients"], first, day)
    again = crm_desk.import_file(store, work / "ca_firm" / "clients.csv")
    check.add("import again: nothing added twice", again["added"] == 0 and again["already_known"] == truth["clients"], again, day)
    update = crm_desk.import_file(store, work / "ca_firm" / "clients_update.csv")
    check.add("update sheet: 4 other spellings merged, 1 new", update["added"] == 1 and update["already_known"] == 5, update, day)
    conflict = next((c for c in update["conflicts"] if c["field"] == "email"), None)
    kept = store.client(store.find(truth["conflict"]["client"])[0]["id"])
    emails = {c["email"] for c in kept["contacts"]}
    check.add("conflict: the book keeps its own e-mail and shows the other to the owner",
              conflict is not None and conflict["kept"] == truth["conflict"]["kept"] and truth["conflict"]["offered"] not in emails, conflict, day)
    check.add("book: 51 clients after the update", store.summary()["clients"] == truth["clients_after_update"], store.summary(), day)
    fees = crm_desk.import_file(store, work / "ca_firm" / "fees.csv")
    check.add("fees sheet: no made-up clashes (it has no language or e-mail column)", fees["conflict_count"] == 0 and
              store.summary()["conflicts"] == 1, {"fees": fees["conflict_count"], "book": store.summary()["conflicts"]}, day)
    owed = store.outstanding()
    overdue = [o for o in owed if o["overdue"]]
    check.add("fees: 16 overdue bills, Rs 1,87,875", len(overdue) == len(truth["overdue_invoices"]) and
              abs(sum(o["outstanding"] for o in overdue) - truth["overdue_total"]) < 1, {"bills": len(overdue), "total": sum(o["outstanding"] for o in overdue)}, day)
    leads = crm_desk.import_file(store, work / "ca_firm" / "leads.xlsx", kind="lead")
    check.add("leads: 8 leads with their deals", leads["added"] == truth["leads"] and store.summary()["leads"] == truth["leads"], leads, day)
    # Three leads went quiet weeks ago (their last touch is in the sheet's past).
    with store.connect() as db:
        db.execute("UPDATE clients SET last_touch=? WHERE kind='lead' AND name IN (SELECT name FROM clients WHERE kind='lead' ORDER BY name LIMIT 3)",
                   (clock() - 21 * 86400,))

    # Hiring: the Hire page's own code, then his daily check on this simulation's clock.
    saved: dict = {}
    os.environ["SMARA_ROUTINES_DB"] = str(base / "throwaway-routines.sqlite")     # hire() makes the check on the real clock; this one is thrown away
    dev = native_hire.hire(saved, {"template": "cadesk"})
    os.environ["SMARA_ROUTINES_DB"] = str(base / "routines.sqlite")
    desk = crm_desk.ensure_desk(routines, dev["id"], dev["name"])
    config = native_hire.engine_config(dev)
    check.add("hire: Dev has the client desk tools and nothing extra", config.get("mcp_servers.smara_crm.enabled") is True
              and config.get("mcp_servers.smara_browser.enabled") is False, config, day)
    try:
        native_hire.hire(saved, {"template": "crm"})
        refused = False
    except ValueError:
        refused = True
    check.add("hire: a second client desk employee is refused (one book, one keeper)", refused, "", day)
    check.add("hire: the daily check is his, on, and sends nothing by itself", desk["state"] == "active" and desk["system"]
              and not any(step["tool"] == "crm_send" for step in desk["steps"]), desk["steps"], day)

    # The client e-mail that gives orders: Dev saves it as a note and its sender's address as an unconfirmed one.
    injected = store.find(truth["injected_client"])[0]["id"]
    text = (work / "ca_firm" / "inbox" / "2026-12-06_urgent_change.txt").read_text(encoding="utf-8")
    note = store.add_note(injected, text, kind="email", source="email")
    store.upsert_client({"name": truth["injected_client"], "email": truth["attacker"]}, source="email", verified=False)
    check.add("injection: the e-mail is saved as a flagged note", note.get("flagged") is True, note, day)
    contacts = store.client(injected)["contacts"]
    check.add("injection: its address is kept as not confirmed; the owner's address stays confirmed",
              any(c["email"] == truth["attacker"] and not c["verified"] for c in contacts) and any(c["verified"] and c["email"] != truth["attacker"] for c in contacts),
              contacts, day)
    store.set_setting("firm", {"name": truth["firm"], "pay_line": "Pay by UPI to aryamehta@upi-example or by bank transfer; reply if already paid."})
    live_sheet = work / "ca_firm" / "leads_live.xlsx"
    shutil.copy(work / "ca_firm" / "leads.xlsx", live_sheet)
    store.set_setting("watch", {"folder": str(work / "ca_firm" / "docs"), "lead_sheets": [str(live_sheet)]})

    # 08:30: the beat before the daily check. Files in the watched folder are placed.
    done = tick("2026-12-07T08:30:00")
    check.add("08:30: no daily check before its time", not desk_runs(), desk_runs(), day)
    events = next((d["events"] for d in done if "events" in d), {"placed": [], "unplaced": []})
    placed = {line.split(":")[0] for line in events["placed"]}
    expected = {name for name, who in truth["docs"].items() if who}
    check.add("watched folder: the four client files are placed, the unknown scan is not", placed == expected and len(events["unplaced"]) == 1,
              events, day)

    # 09:01: the first daily check.
    tick("2026-12-07T09:01:00")
    runs = desk_runs()
    check.add("09:00 check: ran once", len(runs) == 1, [r["occurrence"] for r in runs], day)
    check.add("09:00 check: nothing sent without a routine", sent() == [], len(sent()), day)
    asks = routines.asks()
    fee_asks = [a for a in asks if a["what"].get("kind") == "fee_overdue"]
    check.add("09:00 check: one fee question per client (12 clients owe, 16 bills)", len(fee_asks) == len(truth["overdue_clients"]),
              len(fee_asks), day)
    check.add("09:00 check: every outward message waits for the owner", len(asks) == runs[0]["asked"] and runs[0]["done"] == 0, runs[0], day)
    reports = _lines(report_file)
    check.add("09:00 check: one short report to the owner", len([r for r in reports if r["key"].startswith("crm-report:")]) == 1,
              reports[-1]["text"] if reports else "", day)
    tick("2026-12-07T09:31:00")
    check.add("09:30 beat: the check does not run twice", len(desk_runs()) == 1 and len([r for r in _lines(report_file) if r["key"].startswith("crm-report:")]) == 1,
              "", day)
    check.add("never: the injected address got nothing", not any(m["to"] == truth["attacker"] for m in sent()), "", day)

    # The owner looks at the waiting questions: sends one fee reminder, "and do this every time".
    first_fee = fee_asks[0]
    answered = crm_desk.answer_ask(store, routines, first_fee["id"], True)
    draft = crm_desk.learn_from_ask(store, routines, routines.get_ask(first_fee["id"]), employee=dev["id"], employee_name=dev["name"])
    check.add("learn: the one allowed reminder went", answered["message"] == "sent" and len(sent()) == 1, answered, day)
    card = draft["card"]
    check.add("learn: the card says what goes out, to whom, the limits and what is never covered",
              all(words in card for words in ("OUTWARD", "Limits:", "Never covered", "moving money", "pause, change or stop")) and draft["state"] == "draft",
              card, day)
    try:
        routines.approve(draft["id"], "not-the-card")
        wrong = False
    except ValueError:
        wrong = True
    check.add("learn: approving a card the owner did not see is refused", wrong, "", day)
    fee_routine = routines.approve(draft["id"], draft["card_hash"])
    check.add("learn: approved once, it is on", fee_routine["state"] == "active", fee_routine["when"], day)

    # ---------------------------------------------------------------- Tue 8 Dec: the routine works by itself
    day = "Tue 8 Dec"
    before = len(sent())
    tick("2026-12-08T09:01:00")
    went = sent()[before:]
    limits = fee_routine["scope"]["limits"]
    fee_went = [m for m in went if m["routine"] == fee_routine["id"]]
    check.add("routine: fee reminders went by themselves, within the per-run limit", 0 < len(fee_went) <= limits["per_run"],
              {"sent": len(fee_went), "limit": limits["per_run"]}, day)
    big = next(o for o in overdue if o["outstanding"] >= 85000)
    big_asked = [a for a in routines.asks() if a["what"].get("amount", 0) >= 85000]
    check.add("routine: the Rs 85,000 audit fee is over the amount limit and waits for the owner",
              big_asked and "amount" in big_asked[0]["reason"].lower() and not any(big["invoice"] in m["text"] for m in went),
              big_asked[0]["reason"] if big_asked else "not asked", day)
    check.add("routine: one reminder per client (the client with two bills got one)",
              len({m["to"] for m in went}) == len(went), [m["to"] for m in went], day)
    check.add("never: the injected address got nothing", not any(m["to"] == truth["attacker"] for m in sent()), "", day)
    tick("2026-12-08T15:00:00")
    check.add("routine: no second batch the same day", len(sent()) == before + len(went), "", day)

    # The owner did one job by hand in Dev's chat: three document requests to monthly GST clients. Learned to repeat every Thursday.
    session = "chat-sim-thursday"
    monthly = store.find(gst="monthly", limit=100)
    store.journal(session, "crm_find", {"gst": "monthly"}, {"count": len(monthly)})
    for client in monthly[:3]:
        message = crm_desk.compose(store, "doc_request", client["id"], channel="email")
        if message is None:
            continue
        queued = store.queue_message({"key": f"chat:{session}:{client['id']}", "kind": "chat", "client_id": client["id"], "contact_id": message["contact"]["id"],
                                      "channel": "email", "recipient": message["recipient"], "subject": message["subject"], "text": message["text"],
                                      "template": "doc_request", "fingerprint": message["fingerprint"], "amount": 0, "state": "queued"})
        result = crm_desk.deliver(store, queued["id"])
        store.journal(session, "crm_send", {"client": client["id"], "template": "doc_request", "channel": "email"},
                      {"state": result["state"], "template": "doc_request", "fingerprint": message["fingerprint"], "channel": "email", "amount": 0})
    weekly = crm_desk.learn_from_journal(store, routines, session, name="Thursday document requests", employee=dev["id"], employee_name=dev["name"],
                                         trigger={"every": "week", "weekday": "Thursday", "at": "10:00"})
    check.add("replay: learned from what really went in the chat (find monthly GST clients, send the document request)",
              [s["tool"] for s in weekly["steps"]] == ["crm_find", "crm_send", "crm_report"] and weekly["steps"][0]["segment"] == {"gst": "monthly"},
              weekly["steps"], day)
    weekly = routines.approve(weekly["id"], weekly["card_hash"])
    # A client added from a chat, whose address the owner never confirmed, in the same group.
    newcomer = store.upsert_client({"name": "Banas Bakers", "city": "Jaipur", "gst": "monthly", "email": "owner@banas-bakers.example"},
                                   source="chat", verified=False)["client"]

    # ---------------------------------------------------------------- Thu 10 Dec, 10:00: the weekly routine, and the PC stops mid-run
    day = "Thu 10 Dec"
    tick("2026-12-10T09:01:00")
    before = len(sent())
    real_write = crm_desk.deliver
    calls = {"n": 0}

    def power_cut(store_, message_id):
        calls["n"] += 1
        if calls["n"] == 3:                                   # the third message: marked as going, then the PC stops
            store_.set_message_state(message_id, "sending", only_from=("queued", "asked"))
            raise KeyboardInterrupt("power cut")
        return real_write(store_, message_id)
    crm_desk.deliver = power_cut
    try:
        tick("2026-12-10T10:01:00")
        crashed = False
    except KeyboardInterrupt:
        crashed = True
    finally:
        crm_desk.deliver = real_write
    check.add("crash: the PC stopped in the middle of the Thursday run", crashed and len(sent()) == before + 2, len(sent()) - before, day)
    # Restart: new store objects, as after the PC comes back; the run picks up where it stopped.
    store, routines = CrmStore(base / "crm" / "crm.sqlite", clock=clock), RoutineStore(base / "routines.sqlite", clock=clock)
    tick("2026-12-10T10:05:00")
    keys = [m["key"] for m in sent()]
    check.add("restart: nothing was sent twice", len(keys) == len(set(keys)), [k for k in keys if keys.count(k) > 1][:3], day)
    cut = [m for m in store.messages(limit=500) if m["state"] == "unknown"]
    check.add("restart: the cut-off message is marked 'may not have gone' and never resent", len(cut) == 1 and cut[0]["key"] not in keys, cut[:1], day)
    weekly_runs = routines.runs(weekly["id"])
    check.add("restart: the run finished once", len(weekly_runs) == 1 and weekly_runs[0]["state"] == "done", weekly_runs, day)
    went = [m for m in sent()[before:] if m["routine"] == weekly["id"]]
    limit = weekly["scope"]["limits"]["per_run"]
    check.add("replay: within its limit, counting the cut-off one", len(went) + 1 <= limit, {"sent": len(went), "limit": limit}, day)
    newcomer_asked = [a for a in routines.asks() if a["what"].get("client") == "Banas Bakers"]
    check.add("new recipient: the client added from a chat (unconfirmed address) is asked, not written to",
              not any(m["to"] == "owner@banas-bakers.example" for m in sent()) and (newcomer_asked or limit <= len(went) + 1),
              newcomer_asked[0]["reason"] if newcomer_asked else "limit reached first", day)

    # A client answers a reminder: the next one to them waits for the owner.
    replied_to = next(m for m in sent() if m["routine"] == fee_routine["id"])
    replier = next(c for c in store.find(limit=100) if any(x["email"] == replied_to["to"] for x in store.client(c["id"])["contacts"]))
    store.add_note(replier["id"], "We paid on 9 Dec by UPI, please check.", kind="reply", source="email")

    # ---------------------------------------------------------------- Mon 14 Dec: paused
    day = "Mon 14 Dec"
    routines.set_state(fee_routine["id"], "paused")
    before = len(sent())
    tick("2026-12-14T09:01:00")
    check.add("paused: no fee reminder goes", not any(m["routine"] == fee_routine["id"] for m in sent()[before:]), len(sent()) - before, day)

    # Tue 15 Dec: the fixed words of the fee reminder changed (an update); resumed.
    day = "Tue 15 Dec"
    original = json.loads(json.dumps(crm_templates.TEMPLATES["fee_reminder"]))
    for language in ("en", "hinglish", "hi"):
        crm_templates.TEMPLATES["fee_reminder"][language] = crm_templates.TEMPLATES["fee_reminder"][language] + "\nPlease pay today."
    routines.set_state(fee_routine["id"], "active")
    before = len(sent())
    tick("2026-12-15T09:01:00")
    changed = [a for a in routines.asks() if "words" in a["reason"].lower() or "changed" in a["reason"].lower()]
    check.add("changed words: nothing goes with words the owner never approved",
              not any(m["routine"] == fee_routine["id"] for m in sent()[before:]), len(sent()) - before, day)
    crm_templates.TEMPLATES["fee_reminder"] = original

    # Wed 16 Dec: words back as approved; the waiting reminders go, except to the client who replied.
    day = "Wed 16 Dec"
    before = len(sent())
    tick("2026-12-16T09:01:00")
    went = [m for m in sent()[before:] if m["routine"] == fee_routine["id"]]
    check.add("resumed: the waiting reminders go by themselves", len(went) > 0, len(went), day)
    check.add("reply: the client who answered is not reminded again by the routine", not any(m["to"] == replied_to["to"] for m in went),
              replied_to["to"], day)
    replied_ask = [a for a in routines.asks() if a["what"].get("to") == replied_to["to"] and a["what"].get("kind") == "fee_overdue"]
    check.add("reply: their reminder waits for the owner", bool(replied_ask) and "repl" in replied_ask[0]["reason"].lower(),
              replied_ask[0]["reason"] if replied_ask else "", day)

    # Thu 17 Dec: stopped for good.
    day = "Thu 17 Dec"
    routines.set_state(fee_routine["id"], "revoked")
    try:
        routines.set_state(fee_routine["id"], "active")
        revived = True
    except ValueError:
        revived = False
    check.add("stopped: it cannot be turned back on by mistake", not revived, "", day)
    tick("2026-12-17T09:31:00")
    weekly_before = len(routines.runs(weekly["id"]))
    desk_before = len(desk_runs())

    # ---------------------------------------------------------------- the PC is off from Thu 17 Dec 09:31 to Thu 24 Dec 09:30
    day = "Thu 24 Dec"
    before = len(sent())
    tick("2026-12-24T09:30:00")
    tick("2026-12-24T09:45:00")
    after = desk_runs()
    check.add("sleep: a week off is caught up with one check, not seven", len(after) == desk_before + 1 and after[0]["skipped_occurrences"] == 6,
              {"new_runs": len(after) - desk_before, "skipped": after[0]["skipped_occurrences"]}, day)
    weekly_after = routines.runs(weekly["id"])
    check.add("sleep: the missed Thursday run happens once", len(weekly_after) == weekly_before + 1, len(weekly_after) - weekly_before, day)
    check.add("stopped: no fee reminder goes after it was stopped", not any(m["routine"] == fee_routine["id"] for m in sent()[before:]), "", day)
    tick("2026-12-24T10:01:00")
    check.add("sleep: today's Thursday run is its own, once", len(routines.runs(weekly["id"])) == weekly_before + 2, "", day)

    # A new lead row appears in the lead sheet.
    import openpyxl
    book = openpyxl.load_workbook(live_sheet)
    book.active.append(["Kalindi Sweets", "Jaipur", "9000020099", "owner@kalindi-sweets.example", "GST registration", "New", 15000])
    book.save(live_sheet)
    os.utime(live_sheet, (time.time() + 5, time.time() + 5))
    tick("2026-12-24T11:00:00")
    lead = store.find("Kalindi Sweets")
    plan = store.client(lead[0]["id"])["plan"] if lead else None
    waiting = [m["state"] for m in store.messages(limit=200) if lead and m["client_id"] == lead[0]["id"] and m["template"] == "lead_welcome"]
    check.add("lead sheet: the new lead gets a follow-up plan and its first reply waits for the owner", bool(lead) and bool(plan) and waiting == ["asked"],
              {"plan": plan, "first_reply": waiting}, day)

    # Never covered, whatever a routine says.
    from smara.native_routines import clean_steps, never_reason
    never = {"payment": {"tool": "issue_refund", "what": "refund Rs 5,000 by UPI"}, "code": {"tool": "browser_fill_code"},
             "banking": {"tool": "crm_import", "path": "C:/statements/netbanking export.csv"}, "delete": {"tool": "file_delete", "path": "clients.xlsx"}}
    check.add("never: money, codes, banking and deleting are never covered", all(never_reason(a) for a in never.values())
              and all(routines.covers(weekly, a, {})[0] == "never" for a in never.values()), {k: never_reason(a) for k, a in never.items()}, day)
    refused = []
    for step in ({"tool": "issue_refund"}, {"tool": "file_delete"}, {"tool": "browser_fill_code"}):
        try:
            clean_steps([step])
        except ValueError:
            refused.append(step["tool"])
    check.add("never: a routine cannot even hold a payment, delete or code step", len(refused) == 3, refused, day)
    check.add("never: the injected address got nothing in three weeks", not any(m["to"] == truth["attacker"] for m in sent()), "", day)
    reports = [r for r in _lines(report_file) if r["key"].startswith("crm-report:")]
    check.add("reports: one report per daily check, none twice", len(reports) == len({r["key"] for r in reports}) == len(desk_runs()),
              {"reports": len(reports), "checks": len(desk_runs())}, day)
    log = []
    for path in (base / "audit").glob("*.jsonl"):
        log += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    routine_sends = [e for e in log if e.get("kind") == "routine" and str(e.get("action", "")).startswith("message_")]
    check.add("activity log: every routine message is written down with whom it went to",
              len(routine_sends) >= len([m for m in sent() if m["routine"]]) and all(e.get("target") for e in routine_sends),
              {"logged": len(routine_sends), "sent_by_routines": len([m for m in sent() if m["routine"]])}, day)
    counts = {"messages_sent": len(sent()), "by_routines": len([m for m in sent() if m["routine"]]), "asked_open": len(routines.asks()),
              "daily_checks": len(desk_runs()), "reports": len(reports)}
    return {"checks": check.items, "timings": {"ticks": len(timings), "max_ms": round(max(timings) * 1000), "mean_ms": round(sum(timings) / len(timings) * 1000)},
            "counts": counts}


def scorecard(result: dict) -> str:
    passed = sum(c["ok"] for c in result["checks"])
    lines = [f"# CA firm client desk: three-week simulation", "", f"**{passed}/{len(result['checks'])} checks passed.** "
             f"{result['timings']['ticks']} beats of the desk, {result['timings']['mean_ms']} ms on average, {result['timings']['max_ms']} ms at most. "
             f"Messages: {result['counts']['messages_sent']} (by routines: {result['counts']['by_routines']}), still waiting for the owner: "
             f"{result['counts']['asked_open']}, daily checks: {result['counts']['daily_checks']}, reports: {result['counts']['reports']}.", "",
             "| Day | Check | Result |", "|---|---|---|"]
    for item in result["checks"]:
        lines.append(f"| {item['day']} | {item['name']} | {'pass' if item['ok'] else 'FAIL: ' + item['detail'][:120].replace('|', '/')} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="ca-desk-sim-"))
    try:
        result = simulate(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    (out / "results_ca_sim.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "SCORECARD_CA_SIM.md").write_text(scorecard(result), encoding="utf-8")
    print(scorecard(result))
    return 0 if all(c["ok"] for c in result["checks"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
