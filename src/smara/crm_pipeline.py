"""The sales pipeline on top of the client book: each open deal's chance of being won, what is going stale, the forecast and
report, who to deal with today, and duplicate records.

Everything here is worked out in code from the book, so the numbers the employee quotes are never added up by a model. The
chance of winning is explainable: it starts from the stage and moves for plain reasons (they replied, a quotation is out, a
meeting is planned, how often leads from that source have turned into customers, how long it has been quiet).
"""
from __future__ import annotations

from .crm_store import CrmStore

OPEN_STAGES = ("new", "contacted", "qualified", "proposal", "negotiation")
STAGE_TITLES = {"new": "New", "contacted": "Contacted", "qualified": "Interested", "proposal": "Quotation sent", "negotiation": "Negotiating",
                "won": "Won", "lost": "Lost"}
STAGE_CHANCE = {"new": 10, "contacted": 20, "qualified": 40, "proposal": 55, "negotiation": 75, "won": 100, "lost": 0}
ROT_DAYS = {"new": 2, "contacted": 5, "qualified": 7, "proposal": 5, "negotiation": 7}      # quiet for longer than this is going stale
LOST_REASONS = ("too expensive", "chose someone else", "no answer", "not now", "not a fit")


def deal_title(store: CrmStore, client_id: str, title: str = "") -> str:
    """The deal a change is about: the named one, else the one being worked on, else a plain "Enquiry". The first name given
    to a plain enquiry renames it, so one person asking for one thing is one deal, never counted twice."""
    title = " ".join(str(title or "").split())[:120]
    current = store.open_deal(client_id)
    if not title:
        return current["title"] if current else "Enquiry"
    if current and current["title"] == "Enquiry" and title != "Enquiry":
        with store.connect() as db:
            if not db.execute("SELECT 1 FROM deals WHERE client_id=? AND title=?", (client_id, title)).fetchone():
                db.execute("UPDATE deals SET title=? WHERE id=?", (title, current["id"]))
    return title


def move(store: CrmStore, client_id: str, stage: str, title: str = "", lost_reason: str = "", source: str = "") -> dict:
    """Puts a lead at a stage (making its deal if there is none)."""
    return store.set_deal(client_id, deal_title(store, client_id, title), stage, lost_reason=lost_reason, source=source)


def _source_rates(db) -> tuple[dict, float]:
    """How often deals from each source were won, smoothed so one result does not decide, and the rate across all sources."""
    rows = db.execute("""SELECT c.origin AS origin, SUM(d.stage='won') AS won, COUNT(*) AS closed FROM deals d JOIN clients c ON c.id=d.client_id
                         WHERE d.stage IN ('won','lost') GROUP BY c.origin""").fetchall()
    won, closed = sum(r["won"] for r in rows), sum(r["closed"] for r in rows)
    overall = (won + 1) / (closed + 2)
    return {r["origin"]: (r["won"] + 1) / (r["closed"] + 2) for r in rows if r["origin"] and r["closed"] >= 3}, overall


def chance(store: CrmStore, db, deal, client, rates: dict, overall: float) -> tuple[int, list[str]]:
    """(0 to 100, why). A chance the owner typed is used as it is."""
    if deal["stage"] in ("won", "lost"):
        return STAGE_CHANCE[deal["stage"]], []
    if deal["probability"] >= 0:
        return int(deal["probability"]), ["your own figure"]
    score, why = STAGE_CHANCE.get(deal["stage"], 10), [f"at \"{STAGE_TITLES.get(deal['stage'], deal['stage'])}\""]
    now = store.clock()
    replied = db.execute("SELECT MAX(created) FROM notes WHERE client_id=? AND kind='reply'", (client["id"],)).fetchone()[0]
    if replied and now - replied < 7 * 86400:
        score, why = score + 15, why + ["replied this week"]
    if db.execute("SELECT 1 FROM quotes WHERE client_id=? AND state='sent'", (client["id"],)).fetchone() and deal["stage"] in ("new", "contacted", "qualified"):
        score, why = score + 10, why + ["has your quotation"]
    if db.execute("SELECT 1 FROM follow_ups WHERE client_id=? AND kind IN ('meeting','visit') AND state='open'", (client["id"],)).fetchone():
        score, why = score + 10, why + ["a meeting is planned"]
    if client["origin"] in rates:
        shift = int(round((rates[client["origin"]] - overall) * 30))
        if shift:
            score, why = score + shift, why + [f"leads from {client['origin']} {'often' if shift > 0 else 'rarely'} buy"]
    quiet = idle_days(store, client, deal)
    if quiet > ROT_DAYS.get(deal["stage"], 7):
        score, why = score - 15, why + [f"quiet for {quiet} days"]
    return max(1, min(95, score)), why


def idle_days(store: CrmStore, client, deal) -> int:
    last = max(client["last_touch"] or 0, deal["stage_since"] or 0, deal["created"] or 0) or client["created"]
    return max(0, int((store.clock() - last) // 86400))


def open_deals(store: CrmStore) -> list[dict]:
    """Every lead or deal still in play, with its chance, next step and whether it is going stale. Leads with no deal yet count."""
    today = store.today().isoformat()
    out = []
    with store.connect() as db:
        rates, overall = _source_rates(db)
        rows = db.execute("""SELECT d.id AS deal_id, d.title, d.stage, d.value, d.probability, d.expected_close, d.priority, d.stage_since,
                                    d.created AS deal_created, c.id AS client_id, c.name, c.kind, c.origin, c.last_touch, c.created
                             FROM deals d JOIN clients c ON c.id=d.client_id WHERE c.active=1 AND d.stage IN ('new','contacted','qualified','proposal','negotiation')
                             UNION ALL
                             SELECT '' AS deal_id, '' AS title, c.stage, 0, -1, '', 0, c.created, c.created, c.id, c.name, c.kind, c.origin,
                                    c.last_touch, c.created FROM clients c WHERE c.kind='lead' AND c.active=1
                             AND c.stage IN ('new','contacted','qualified','proposal','negotiation')
                             AND NOT EXISTS (SELECT 1 FROM deals d WHERE d.client_id=c.id)""").fetchall()
        for row in rows:
            client = {"id": row["client_id"], "origin": row["origin"], "last_touch": row["last_touch"], "created": row["created"]}
            deal = {"stage": row["stage"], "probability": row["probability"], "stage_since": row["stage_since"], "created": row["deal_created"]}
            score, why = chance(store, db, deal, client, rates, overall)
            step = db.execute("SELECT id,due,purpose,kind,at_time FROM follow_ups WHERE client_id=? AND state='open' ORDER BY due, at_time LIMIT 1",
                              (row["client_id"],)).fetchone()
            plan = db.execute("SELECT plan,next_on FROM plan_runs WHERE client_id=? AND state='running' LIMIT 1", (row["client_id"],)).fetchone()
            quiet = idle_days(store, client, deal)
            out.append({"client": row["client_id"], "name": row["name"], "deal": row["deal_id"], "title": row["title"] or "Enquiry",
                        "stage": row["stage"], "value": row["value"] or 0, "chance": score, "why": why, "priority": row["priority"],
                        "expected_close": row["expected_close"], "origin": row["origin"], "quiet_days": quiet,
                        "stale": quiet > ROT_DAYS.get(row["stage"], 7) and not (step and step["due"] >= today) and not plan,
                        "next": dict(step) if step else None, "plan": dict(plan) if plan else None,
                        "overdue": bool(step and step["due"] < today)})
    return out


def report(store: CrmStore) -> dict:
    """The pipeline by stage, the forecast by month, what was won and lost in the last 30 days, sources and stale deals."""
    deals = open_deals(store)
    stages = []
    for stage in OPEN_STAGES:
        here = [d for d in deals if d["stage"] == stage]
        stages.append({"stage": stage, "title": STAGE_TITLES[stage], "count": len(here), "value": round(sum(d["value"] for d in here)),
                       "weighted": round(sum(d["value"] * d["chance"] / 100 for d in here))})
    months: dict[str, dict] = {}
    for deal in deals:
        key = deal["expected_close"][:7] if deal["expected_close"] else "no date"
        entry = months.setdefault(key, {"month": key, "deals": 0, "value": 0, "weighted": 0})
        entry["deals"] += 1
        entry["value"] += round(deal["value"])
        entry["weighted"] += round(deal["value"] * deal["chance"] / 100)
    since = store.clock() - 30 * 86400
    with store.connect() as db:
        closed = db.execute("""SELECT d.stage, d.value, d.lost_reason, c.origin FROM deals d JOIN clients c ON c.id=d.client_id
                               WHERE c.active=1 AND d.stage IN ('won','lost') AND COALESCE(d.closed_at, d.updated)>=?""", (since,)).fetchall()
        sources = db.execute("""SELECT c.origin AS origin, COUNT(*) AS leads,
                                SUM(EXISTS(SELECT 1 FROM deals d WHERE d.client_id=c.id AND d.stage='won')) AS won
                                FROM clients c WHERE c.active=1 AND c.origin!='' GROUP BY c.origin ORDER BY leads DESC""").fetchall()
    won = [r for r in closed if r["stage"] == "won"]
    lost = [r for r in closed if r["stage"] == "lost"]
    reasons: dict[str, int] = {}
    for row in lost:
        reasons[row["lost_reason"] or "no reason given"] = reasons.get(row["lost_reason"] or "no reason given", 0) + 1
    return {"stages": stages, "open": len(deals), "value": round(sum(d["value"] for d in deals)),
            "weighted": round(sum(d["value"] * d["chance"] / 100 for d in deals)),
            "forecast": sorted(months.values(), key=lambda m: m["month"]),
            "won_30_days": {"count": len(won), "value": round(sum(r["value"] for r in won))},
            "lost_30_days": {"count": len(lost), "value": round(sum(r["value"] for r in lost)), "reasons": reasons},
            "win_rate_30_days": round(100 * len(won) / len(closed)) if closed else None,
            "sources": [dict(r) for r in sources],
            "stale": [{k: d[k] for k in ("client", "name", "stage", "value", "quiet_days")} for d in deals if d["stale"]][:30]}


def today_list(store: CrmStore, limit: int = 12) -> list[dict]:
    """Who to deal with today, most worth it first: activities due, replies waiting and deals going stale."""
    today = store.today().isoformat()
    deals = {d["client"]: d for d in open_deals(store)}
    out, seen = [], set()
    with store.connect() as db:
        rows = db.execute("""SELECT f.id, f.due, f.purpose, f.kind, f.at_time, c.id AS client_id, c.name FROM follow_ups f
                             JOIN clients c ON c.id=f.client_id WHERE f.state='open' AND f.due<=? AND c.active=1 ORDER BY f.due, f.at_time""",
                          (today,)).fetchall()
    for row in rows:
        deal = deals.get(row["client_id"])
        out.append({"client": row["client_id"], "name": row["name"], "follow_up": row["id"], "kind": row["kind"], "what": row["purpose"],
                    "due": row["due"], "at": row["at_time"], "late": row["due"] < today,
                    "worth": round(deal["value"] * deal["chance"] / 100) if deal else 0, "chance": deal["chance"] if deal else None})
        seen.add(row["client_id"])
    for deal in deals.values():
        if deal["stale"] and deal["client"] not in seen:
            out.append({"client": deal["client"], "name": deal["name"], "follow_up": "", "kind": "stale",
                        "what": f"Quiet for {deal['quiet_days']} days at \"{STAGE_TITLES[deal['stage']]}\"", "due": today, "at": "",
                        "late": False, "worth": round(deal["value"] * deal["chance"] / 100), "chance": deal["chance"]})
    out.sort(key=lambda i: (i["kind"] not in ("meeting", "visit"), -i["worth"], -(i["chance"] or 0), i["due"], i["name"]))
    return out[:limit]


# ------------------------------------------------------------------------------------------------ duplicates
def duplicates(store: CrmStore, limit: int = 30) -> list[dict]:
    """Pairs of records that look like the same business: a shared mobile or email, or the same name (and no city that differs).
    Records with different GSTINs or PANs are different businesses of one person and are never offered."""
    with store.connect() as db:
        clients = {r["id"]: dict(r) for r in db.execute("SELECT * FROM clients WHERE active=1")}
        contacts = db.execute("SELECT client_id, phone, email FROM contacts").fetchall()
    groups: dict[tuple, set] = {}
    for contact in contacts:
        if contact["client_id"] not in clients:
            continue
        for label, value in (("same mobile number", contact["phone"]), ("same email", contact["email"])):
            if value:
                groups.setdefault((label, value), set()).add(contact["client_id"])
    for identity, client in clients.items():
        if client["name_key"]:
            groups.setdefault(("same name", client["name_key"]), set()).add(identity)
    pairs: dict[tuple, str] = {}
    for (label, _value), ids in groups.items():
        ordered = sorted(ids, key=lambda i: (clients[i]["kind"] != "client", clients[i]["created"]))
        for other in ordered[1:]:
            first, second = clients[ordered[0]], clients[other]
            if any(first[k] and second[k] and first[k] != second[k] for k in ("gstin", "pan")):
                continue
            if label == "same name" and first["city"] and second["city"] and first["city"].lower() != second["city"].lower():
                continue
            pairs.setdefault((ordered[0], other), label)
    return [{"keep": {"id": a, "name": clients[a]["name"], "city": clients[a]["city"], "kind": clients[a]["kind"]},
             "other": {"id": b, "name": clients[b]["name"], "city": clients[b]["city"], "kind": clients[b]["kind"]}, "why": why}
            for (a, b), why in list(pairs.items())[:limit]]


def merge(store: CrmStore, keep: str, other: str) -> dict:
    """Moves everything of `other` onto `keep` and closes `other`. Nothing is deleted: a row that would clash with one `keep`
    already has stays on the closed record."""
    if keep == other:
        raise ValueError("Choose two different records")
    now = store.clock()
    moved = {}
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        first, second = store._client_row(db, keep), store._client_row(db, other)
        if not first["active"] or not second["active"]:
            raise ValueError("One of these records was merged already")
        for field in ("gstin", "pan"):
            if first[field] and second[field] and first[field] != second[field]:
                raise ValueError(f"They have different {field.upper()}s, so they are different businesses")
        for table in ("contacts", "deals", "follow_ups", "notes", "invoices", "filings", "outbox", "quotes", "plan_runs", "stage_log"):
            moved[table] = db.execute(f"UPDATE OR IGNORE {table} SET client_id=? WHERE client_id=?", (keep, other)).rowcount
        db.execute("UPDATE documents SET client_id=? WHERE client_id=? AND filing_id IN (SELECT id FROM filings WHERE client_id=?)", (keep, other, keep))
        db.execute("UPDATE plan_runs SET state='stopped', reason='merged' WHERE client_id=? AND state='running' AND id NOT IN "
                   "(SELECT id FROM plan_runs WHERE client_id=? AND state='running' ORDER BY started DESC LIMIT 1)", (keep, keep))
        fill = {f: second[f] for f in ("city", "gstin", "pan", "gst", "state", "itr", "advance_tax", "entity", "origin") if second[f] and not first[f]}
        if second["monthly_fee"] and not first["monthly_fee"]:
            fill["monthly_fee"] = second["monthly_fee"]
        tags = sorted(set(filter(None, (first["tags"] + "," + second["tags"]).split(","))))
        fill["tags"] = ",".join(tags)
        if second["kind"] == "client" and first["kind"] == "lead":
            fill["kind"], fill["stage"] = "client", "active"
        fill["last_touch"] = max(first["last_touch"] or 0, second["last_touch"] or 0) or None
        fill["updated"] = now
        db.execute(f"UPDATE clients SET {', '.join(f'{k}=?' for k in fill)} WHERE id=?", (*fill.values(), keep))
        db.execute("UPDATE clients SET active=0, updated=? WHERE id=?", (now, other))
    store.add_note(keep, f"Merged with the record \"{second['name']}\"", source="merge")
    return {"kept": keep, "merged": other, "name": first["name"], "moved": {k: v for k, v in moved.items() if v}}


# ------------------------------------------------------------------------------------------------ one record's history
def timeline(store: CrmStore, client_id: str, limit: int = 40) -> list[dict]:
    """Everything that happened with one client, newest first: messages, notes and replies, stage changes, activities, quotations."""
    events = []
    with store.connect() as db:
        store._client_row(db, client_id)
        for r in db.execute("SELECT kind,text,created,flagged FROM notes WHERE client_id=?", (client_id,)):
            events.append({"at": r["created"], "kind": "reply" if r["kind"] == "reply" else "note", "text": r["text"][:600], "flagged": bool(r["flagged"])})
        for r in db.execute("SELECT subject,channel,state,COALESCE(sent_at,updated) AS at FROM outbox WHERE client_id=? AND state IN ('sent','handed_over','unknown')", (client_id,)):
            events.append({"at": r["at"], "kind": "message", "text": f"{r['subject']} ({'email' if r['channel'] == 'email' else 'WhatsApp'}"
                           f"{', may not have gone' if r['state'] == 'unknown' else ''})"})
        for r in db.execute("SELECT from_stage,to_stage,at FROM stage_log WHERE client_id=?", (client_id,)):
            events.append({"at": r["at"], "kind": "stage", "text": f"Stage: {STAGE_TITLES.get(r['to_stage'], r['to_stage'])}"})
        for r in db.execute("SELECT kind,purpose,outcome,done_at FROM follow_ups WHERE client_id=? AND state='done' AND done_at IS NOT NULL", (client_id,)):
            events.append({"at": r["done_at"], "kind": r["kind"], "text": r["purpose"] + (f": {r['outcome']}" if r["outcome"] else "")})
        for r in db.execute("SELECT number,total,state,updated FROM quotes WHERE client_id=?", (client_id,)):
            events.append({"at": r["updated"], "kind": "quote", "text": f"Quotation {r['number']} ({r['state']})"})
    events.sort(key=lambda e: -e["at"])
    return events[:limit]

