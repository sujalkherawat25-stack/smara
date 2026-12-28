"""Follow-up plans: the chain of steps that carries a lead from first enquiry to a signed client without anyone remembering it.

A plan is a fixed list of steps (day after the one before, then a message or a task). A client has at most one running plan.
Messages go through the same door as every other one (crm_desk.decide): sent when an approved routine covers them, otherwise
asked. A plan waits on a step until that message has gone or the owner said no, and it stops by itself the moment the client
replies, the deal is won or lost, or the owner says so.
"""
from __future__ import annotations

import datetime as dt

from .crm_store import CrmStore, _id

# (days after the previous step, "send" or "task", template or the task's words, the finding it shows up as)
PLANS = {
    "new_enquiry": {"title": "New enquiry", "end": "No answer to the follow-ups: decide whether to keep this lead",
                    "steps": [(0, "send", "lead_welcome", "lead_new"), (2, "send", "lead_follow_up", "lead_step"),
                              (3, "task", "Call about their enquiry", "call"), (4, "send", "lead_last_call", "lead_step")]},
    "quote": {"title": "Quotation follow-up", "end": "No answer on the quotation: decide whether to keep this deal",
              "steps": [(2, "send", "quote_follow_up", "quote_follow"), (3, "task", "Call about the quotation", "call"),
                        (5, "send", "quote_follow_up", "quote_follow")]},
    "new_client": {"title": "New client", "end": "",
                   "steps": [(0, "send", "welcome_client", "client_welcome"), (1, "task", "Collect their details and documents", "task"),
                             (29, "task", "First month: check they are happy", "call")]},
}
PLAN_ITEMS = ("lead_new", "lead_step", "quote_follow", "client_welcome")


def auto(store: CrmStore) -> bool:
    """Whether plans start by themselves. On unless the owner switched it off; every message still needs a routine or a yes."""
    return bool(store.setting("auto_plans", True))


def running(store: CrmStore, client_id: str) -> dict | None:
    with store.connect() as db:
        row = db.execute("SELECT * FROM plan_runs WHERE client_id=? AND state='running' ORDER BY started DESC LIMIT 1", (client_id,)).fetchone()
    return dict(row) if row else None


def start(store: CrmStore, client_id: str, plan: str, delay_days: int = 0, ref: str = "") -> dict:
    """Starts a plan for one client. Starting the same plan again changes nothing; another plan takes the running one's place."""
    if plan not in PLANS:
        raise ValueError("Plans: " + ", ".join(PLANS))
    now = store.clock()
    first = store.today() + dt.timedelta(days=max(0, delay_days) + PLANS[plan]["steps"][0][0])
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        store._client_row(db, client_id)
        row = db.execute("SELECT * FROM plan_runs WHERE client_id=? AND state='running' ORDER BY started DESC LIMIT 1", (client_id,)).fetchone()
        if row and row["plan"] == plan and row["ref"] == ref:
            return {"run": row["id"], "plan": plan, "created": False, "next_on": row["next_on"]}
        db.execute("UPDATE plan_runs SET state='stopped', reason='replaced', updated=? WHERE client_id=? AND state='running'", (now, client_id))
        identity = _id("s")
        db.execute("INSERT INTO plan_runs(id,client_id,plan,step,next_on,ref,started,updated) VALUES(?,?,?,0,?,?,?,?)",
                   (identity, client_id, plan, first.isoformat(), ref, now, now))
    return {"run": identity, "plan": plan, "created": True, "next_on": first.isoformat()}


def stop(store: CrmStore, client_id: str, reason: str) -> int:
    with store.connect() as db:
        return db.execute("UPDATE plan_runs SET state='stopped', reason=?, updated=? WHERE client_id=? AND state='running'",
                          (reason[:120], store.clock(), client_id)).rowcount


def step_of(run: dict) -> tuple | None:
    steps = PLANS[run["plan"]]["steps"]
    return steps[run["step"]] if run["step"] < len(steps) else None


def advance(store: CrmStore, run_id: str, step: int) -> None:
    """The step is dealt with (sent, or the owner said no): the next one is that many days from today. A repeat changes nothing."""
    now = store.clock()
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM plan_runs WHERE id=? AND state='running' AND step=?", (run_id, step)).fetchone()
        if row is None:
            return
        steps = PLANS[row["plan"]]["steps"]
        following = step + 1
        if following < len(steps):
            when = store.today() + dt.timedelta(days=steps[following][0])
            db.execute("UPDATE plan_runs SET step=?, next_on=?, updated=? WHERE id=?", (following, when.isoformat(), now, run_id))
            return
        db.execute("UPDATE plan_runs SET step=?, state='done', updated=? WHERE id=?", (following, now, run_id))
    if PLANS[row["plan"]]["end"]:
        store.add_follow_up(row["client_id"], (store.today() + dt.timedelta(days=2)).isoformat(), PLANS[row["plan"]]["end"], "plan", kind="task")


def advance_ref(store: CrmStore, ref: str) -> None:
    """A message's `ref` ("plan_run:step") names the step it was for."""
    run_id, _, step = str(ref or "").partition(":")
    if run_id.startswith("s_") and step.isdigit():
        advance(store, run_id, int(step))


def due(store: CrmStore) -> list[dict]:
    """The message steps due today or earlier, as findings. Task steps are put on the day's list here and passed over."""
    today = store.today().isoformat()
    out = []
    for _round in range(4):                      # a task step leads straight to the next one when that is due today too
        with store.connect() as db:
            rows = db.execute("""SELECT p.*, c.name, c.kind AS client_kind FROM plan_runs p JOIN clients c ON c.id=p.client_id
                                 WHERE p.state='running' AND p.next_on<=? AND c.active=1 ORDER BY p.next_on, c.name""", (today,)).fetchall()
        tasks = [dict(r) for r in rows if (step_of(dict(r)) or (0, ""))[1] == "task"]
        if not tasks:
            break
        for run in tasks:
            _days, _type, words, kind = step_of(run)
            store.add_follow_up(run["client_id"], today, f"{words}", "plan", kind=kind)
            advance(store, run["id"], run["step"])
    for row in rows:
        run = dict(row)
        step = step_of(run)
        if step is None or step[1] != "send":
            continue
        _days, _type, template, item = step
        plan = PLANS[run["plan"]]
        out.append({"kind": item, "client": run["client_id"], "name": run["name"], "due": run["next_on"], "template": template,
                    "ref": f"{run['id']}:{run['step']}", "plan_run": run["id"], "quote": run["ref"],
                    "what": f"{plan['title']}: step {run['step'] + 1} of {len(plan['steps'])}"})
    return out
