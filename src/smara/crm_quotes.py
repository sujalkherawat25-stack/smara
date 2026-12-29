"""Quotations: made from the items the owner gives, totals worked out in code, a PDF on this PC, sent only after a yes.

Accepting one marks the deal won, makes the lead a client, starts the new-client plan and, when the owner asks for it, records
the bill in the client book (a record; no money moves).
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from . import crm_pipeline, crm_plans, crm_templates
from .crm_store import CrmStore, _digest, _id, amount

MAX_ITEMS = 40
STATES = ("draft", "sent", "accepted", "declined", "expired")


def _items(items) -> list[dict]:
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError("Give the quotation's items: what, how many, at what rate")
    out = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each item has a description, a quantity and a rate")
        text = re.sub(r"\s+", " ", str(item.get("description") or "")).strip()[:120]
        quantity = amount(item.get("qty")) if item.get("qty") not in (None, "") else 1
        rate, tax = amount(item.get("rate")), amount(item.get("gst")) if item.get("gst") not in (None, "") else 0
        if not text or rate is None or rate < 0 or quantity is None or quantity <= 0 or tax is None or not 0 <= tax <= 40:
            raise ValueError("Each item needs a description, a quantity above zero, a rate and a GST percent from 0 to 40")
        out.append({"description": text, "qty": quantity, "rate": rate, "gst": tax, "amount": round(quantity * rate, 2)})
    return out


def view(row) -> dict:
    out = dict(row)
    out["items"] = json.loads(out["items"])
    out.pop("digest", None)
    return out


def get(store: CrmStore, number: str) -> dict:
    with store.connect() as db:
        row = db.execute("SELECT * FROM quotes WHERE number=?", (str(number or "").strip().upper(),)).fetchone()
    if row is None:
        raise ValueError("No quotation with that number")
    return view(row)


def latest(store: CrmStore, client_id: str, states: tuple = ("draft", "sent")) -> dict | None:
    with store.connect() as db:
        row = db.execute(f"SELECT * FROM quotes WHERE client_id=? AND state IN ({','.join('?' * len(states))}) ORDER BY created DESC, number DESC LIMIT 1",
                         (client_id, *states)).fetchone()
    return view(row) if row else None


def create(store: CrmStore, client_id: str, items, valid_days: int = 15, note: str = "", title: str = "") -> dict:
    """A draft quotation with its PDF. The same items for the same client on the same day are the same quotation."""
    lines = _items(items)
    subtotal = round(sum(line["amount"] for line in lines), 2)
    tax = round(sum(line["amount"] * line["gst"] / 100 for line in lines), 2)
    total = round(subtotal + tax, 2)
    today = store.today()
    until = (today + dt.timedelta(days=max(1, min(int(valid_days or 15), 180)))).isoformat()
    client = store.client(client_id)
    digest = _digest(client_id, lines, today.isoformat())
    named = crm_pipeline.deal_title(store, client_id, title)
    with store.connect() as db:
        deal = db.execute("SELECT * FROM deals WHERE client_id=? AND title=? AND stage NOT IN ('won','lost')", (client_id, named)).fetchone()
    if deal is None:                     # no deal yet, or a second thing they want
        crm_pipeline.move(store, client_id, "qualified", title=named)
        deal = store.open_deal(client_id)
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM quotes WHERE client_id=? AND digest=? AND state IN ('draft','sent')", (client_id, digest)).fetchone()
        if row:
            return {**view(row), "created_new": False}
        prefix = "Q-" + today.strftime("%y%m") + "-"
        last = db.execute("SELECT MAX(CAST(SUBSTR(number, ?) AS INTEGER)) FROM quotes WHERE number LIKE ?", (len(prefix) + 1, prefix + "%")).fetchone()[0]
        number = f"{prefix}{(last or 0) + 1:03d}"
        now = store.clock()
        db.execute("""INSERT INTO quotes(id,number,client_id,deal_id,date,valid_until,items,subtotal,tax,total,note,digest,created,updated)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (_id("q"), number, client_id, deal["id"], today.isoformat(), until, json.dumps(lines, ensure_ascii=False), subtotal, tax, total,
                    str(note or "").strip()[:500], digest, now, now))
    store.set_deal(client_id, deal["title"], deal["stage"], value=total)
    quote = get(store, number)
    path = _pdf(store, quote, client)
    with store.connect() as db:
        db.execute("UPDATE quotes SET file=? WHERE number=?", (str(path), number))
    return {**get(store, number), "created_new": True}


def _pdf(store: CrmStore, quote: dict, client: dict) -> Path:
    from .docs_build import build_pdf_report
    folder = store.path.parent / "quotes"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{quote['number']}.pdf"
    firm = store.firm()
    nice = lambda iso: dt.date.fromisoformat(iso).strftime("%d %b %Y")  # noqa: E731
    rows = [[line["description"], line["qty"], line["rate"], line["gst"], line["amount"]] for line in quote["items"]]
    blocks = [
        {"type": "paragraph", "text": f"To: {client['name']}" + (f", {client['city']}" if client.get("city") else "")},
        {"type": "paragraph", "text": f"Date: {nice(quote['date'])}    Valid until: {nice(quote['valid_until'])}"},
        {"type": "table", "header": ["Item", "Qty", "Rate", "GST %", "Amount"], "rows": rows, "formats": [None, "number", "inr", "number", "inr"]},
        {"type": "table", "header": ["", "Amount"], "rows": [["Subtotal", quote["subtotal"]], ["GST", quote["tax"]], ["Total", quote["total"]]],
         "formats": [None, "inr"], "total_row": True},
    ]
    if quote["note"]:
        blocks.append({"type": "paragraph", "text": quote["note"]})
    if firm["pay_line"]:
        blocks.append({"type": "paragraph", "text": firm["pay_line"]})
    build_pdf_report(path, {"letterhead": firm["name"], "title": f"Quotation {quote['number']}", "blocks": blocks, "page": "A4"}, lambda _p: None)
    store.set_setting("pdf_name:" + quote["number"], firm["name"])            # what this file is headed with
    return path


def current_pdf(store: CrmStore, quote: dict) -> str:
    """The quotation's PDF headed with the business name as it is saved now (no heading without one): made again when the file
    on disk says something else, or was made before this was noted."""
    if store.setting("pdf_name:" + quote["number"]) == store.firm()["name"] and Path(quote["file"]).is_file():
        return quote["file"]
    try:
        return str(_pdf(store, quote, store.client(quote["client_id"])))
    except OSError:
        raise ValueError(f"Close {quote['number']}.pdf and try again: it could not be updated") from None


def renew_old_pdfs(store: CrmStore) -> None:
    """Open quotations whose PDF was made before 0.2.78 may be headed "Your CA firm": each is made again, once."""
    with store.connect() as db:
        rows = db.execute("SELECT * FROM quotes WHERE state IN ('draft','sent') AND file!=''").fetchall()
    for row in rows:
        if store.setting("pdf_name:" + row["number"]) is None:
            try:
                current_pdf(store, view(row))
            except Exception:  # noqa: BLE001 - tidying must never stop the daily check or the window
                pass                                        # open in a viewer, say: the next look tries again


def lines_text(quote: dict) -> str:
    """The items as short lines for a message (a WhatsApp link cannot carry the PDF)."""
    return "\n".join(f"- {crm_templates.clean_free_text(line['description'], 80)}: {crm_templates.rupees(line['amount'])}" for line in quote["items"][:8])


def mark_sent(store: CrmStore, number: str) -> None:
    """It went to the client: the deal is at "quotation sent" and the follow-ups on it start."""
    quote = get(store, number)
    if quote["state"] != "draft":
        return
    with store.connect() as db:
        db.execute("UPDATE quotes SET state='sent', updated=? WHERE number=?", (store.clock(), quote["number"]))
    deal = store.open_deal(quote["client_id"])
    if deal and deal["stage"] in ("new", "contacted", "qualified"):
        store.set_deal(quote["client_id"], deal["title"], "proposal")
    if crm_plans.auto(store):
        crm_plans.start(store, quote["client_id"], "quote", ref=quote["number"])


def decide(store: CrmStore, number: str, accepted: bool, lost_reason: str = "", bill: bool = False) -> dict:
    """The client's answer, as the owner reports it."""
    quote = get(store, number)
    state = "accepted" if accepted else "declined"
    if quote["state"] == state:
        return {"number": quote["number"], "state": state, "repeat": True}
    if quote["state"] in ("accepted", "declined"):
        raise ValueError(f"Quotation {quote['number']} is already {quote['state']}")
    with store.connect() as db:
        db.execute("UPDATE quotes SET state=?, updated=? WHERE number=?", (state, store.clock(), quote["number"]))
        row = db.execute("SELECT title FROM deals WHERE id=?", (quote["deal_id"],)).fetchone()
        other = db.execute("SELECT 1 FROM quotes WHERE deal_id=? AND number!=? AND state IN ('draft','sent')",
                           (quote["deal_id"], quote["number"])).fetchone()
        if not accepted and other:            # one of several quotations turned down: the deal is still open
            db.execute("UPDATE plan_runs SET state='stopped', reason='quotation declined', updated=? WHERE ref=? AND state='running'",
                       (store.clock(), quote["number"]))
    if not accepted and other:
        return {"number": quote["number"], "state": state, "total": quote["total"], "deal_still_open": True}
    title = row["title"] if row else "Enquiry"
    crm_plans.stop(store, quote["client_id"], "quotation " + state)
    store.set_deal(quote["client_id"], title, "won" if accepted else "lost", value=quote["total"], lost_reason=lost_reason)
    out = {"number": quote["number"], "state": state, "total": quote["total"]}
    if accepted:
        if crm_plans.auto(store):
            crm_plans.start(store, quote["client_id"], "new_client")
        if bill:
            number_of_bill = "INV-" + quote["number"]
            store.upsert_invoice(quote["client_id"], number_of_bill, store.today().isoformat(), quote["total"], source="quotation")
            out["bill"] = number_of_bill
    return out


def expire(store: CrmStore) -> list[dict]:
    """Sent quotations past their date are marked so, once; the owner is told in the daily report."""
    today = store.today().isoformat()
    with store.connect() as db:
        rows = db.execute("""SELECT q.number, q.client_id, c.name, q.total FROM quotes q JOIN clients c ON c.id=q.client_id
                             WHERE q.state='sent' AND q.valid_until<?""", (today,)).fetchall()
        db.execute("UPDATE quotes SET state='expired', updated=? WHERE state='sent' AND valid_until<?", (store.clock(), today))
        db.executemany("UPDATE plan_runs SET state='stopped', reason='quotation expired', updated=? WHERE ref=? AND state='running'",
                       [(store.clock(), r["number"]) for r in rows])
    for r in rows:
        store.add_follow_up(r["client_id"], today, f"Quotation {r['number']} ran out without an answer", "quotation", kind="call")
    return [dict(r) for r in rows]
