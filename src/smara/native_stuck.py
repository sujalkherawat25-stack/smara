"""A job must never sit stuck with nobody knowing. The app shows what needs the owner; this also tells their phone, once for
each stop, about a job that has waited for them: an OK it asked for, more steps it needs, or a problem it could not get past.
Phone tasks are left out: they already report to the phone (native_hosted)."""
from __future__ import annotations

import re
import time

from .native_goals import INTERRUPTED, needs_more

ASKED_AFTER_S = 600     # an OK asked while the owner is at the PC is answered there
OLDEST_S = 86400        # an old stop is not news


def _why(goal) -> str:
    if goal["state"] == "awaiting_approval":
        return "it is waiting for your OK"
    if goal["state"] == "ready_for_review":
        return "your watch found something; it carries on once you have looked"
    if goal["state"] == "paused" and str(goal["detail"] or "").startswith(INTERRUPTED):
        return "it was cut off again when Smara restarted and is not finished"
    if goal["state"] == "paused":
        return "it is not finished and needs your OK to keep going"
    detail = str(goal["detail"] or "")
    if not detail or detail.startswith("Cycle interrupted"):     # the engine's own words mean nothing on a phone
        return "it hit a problem and stopped"
    if detail.startswith("Two cycles produced no new"):
        return "it was going round without getting further and needs a hint from you"
    # What it needs from the owner says more on a phone than what it did; folder paths are only noise there.
    need = str(goal["checkpoint"].get("next_step") or "") or detail
    need = " ".join(re.sub(r"[A-Za-z]:\\(?:[^\\\s]+\\)+", "", need).split())
    return "it is stuck. It needs: " + (need if len(need) <= 220 else need[:217] + "...")


def waiting(store, now: float) -> list[dict]:
    holding = store.watches_holding()
    with store.connect() as db:
        rows = db.execute("SELECT * FROM goals WHERE state IN ('awaiting_approval','blocked','paused','ready_for_review') AND updated>?", (now - OLDEST_S,)).fetchall()
        phone = store.meta(db, "hosted_tasks", {})
        found = []
        for row in rows:
            goal = store.decode(row)
            if goal["spec"].get("from_phone") or any(item in phone for item in store.lineage(goal["id"], db)):
                continue
            if goal["state"] in ("awaiting_approval", "ready_for_review") and now - goal["updated"] < ASKED_AFTER_S:
                continue
            if goal["state"] == "ready_for_review" and goal["id"] not in holding:
                continue
            detail = str(goal["detail"] or "")
            if goal["state"] == "paused" and (detail.startswith("Paused by user") or not (needs_more(goal) or detail.startswith(INTERRUPTED))):
                continue
            found.append(goal)
    return found


def tell(store, now: float | None = None) -> int:
    from .crm_desk import send_to_owner
    now = time.time() if now is None else now
    sent = 0
    for goal in waiting(store, now):
        mark = f"{goal['state']}:{int(goal['updated'])}"
        with store.connect() as db:
            if store.meta(db, "told:" + goal["id"]) == mark:
                continue
        task = " ".join(str(goal["spec"].get("objective", "")).split())
        task = task if len(task) <= 90 else task[:87] + "..."
        where = send_to_owner(f"stuck:{goal['id']}:{mark}", f"Smara on your PC needs you. Job: \"{task}\" - {_why(goal)}. Open Smara on your PC to answer.", now)
        if not where:
            break           # not signed in or offline: try again in a minute
        with store.connect() as db:
            store.set_meta(db, "told:" + goal["id"], mark)
        sent += 1
    return sent
