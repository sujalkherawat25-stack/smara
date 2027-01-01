"""Tells hosted Smara what this PC does by itself, so the owner hears about it when the PC is off at a routine's time.

Sent: each active routine's name and next due time (team routines and the client desk / Odoo / books routines) and the names of
the active triggers. Nothing else: no steps, no clients, no files. Sent when the list changes and at least every RESEND_S, over
the PC's signed-in link (PUT /bridge/schedule); the server answers for the owner when the PC is not seen after a due time
(server/src/bridge/pc_schedule.py)."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import time

RESEND_S = 30 * 60
CHECK_S = 60
MAX_ITEMS = 60


def _next_due(trigger: dict, now: float) -> float | None:
    from .native_routines import latest_occurrence
    latest = latest_occurrence(trigger, now)
    if latest is None:
        return None
    every = trigger.get("every")
    if every == "day":
        return (latest + dt.timedelta(days=1)).timestamp()
    if every == "week":
        return (latest + dt.timedelta(days=7)).timestamp()
    if every == "month":
        year, month = (latest.year + 1, 1) if latest.month == 12 else (latest.year, latest.month + 1)
        try:
            return latest.replace(year=year, month=month).timestamp()
        except ValueError:                  # a day this month does not have: the routine's own clock skips it too
            return None
    return None


def items(store, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    out: list[dict] = []
    try:
        from .native_background import schedules
        for row in schedules(store):
            if row.get("enabled") and row.get("due"):
                out.append({"key": f"bg:{row['id']}"[:80], "name": str(row.get("name") or "Routine")[:100], "kind": "routine",
                            "due_at": float(row["due"])})
    except Exception:
        pass
    try:
        from .native_routines import RoutineStore
        for routine in RoutineStore().active():
            if routine.get("system"):
                continue
            due = _next_due(routine.get("trigger") or {}, now)
            if due:
                out.append({"key": f"rt:{routine['id']}"[:80], "name": str(routine.get("name") or "Routine")[:100], "kind": "routine",
                            "due_at": due})
    except Exception:
        pass
    try:
        from .native_triggers import TriggerStore, describe
        for trigger in TriggerStore().all():
            if trigger.get("state") == "active":
                out.append({"key": f"tr:{trigger['id']}"[:80], "name": describe(trigger)[:100], "kind": "trigger"})
    except Exception:
        pass
    return [{**i, "name": " ".join(i["name"].split()) or "Routine"} for i in out][:MAX_ITEMS]


class Sender:
    """Called from the hosted connector's loop. Cheap: reads the lists at most once a minute; sends only on a change or every
    RESEND_S. A failure is retried on the next look and never stops the connector."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.looked = 0.0
        self.sent_at = 0.0
        self.sent_hash = ""

    def maybe_send(self, connector, store) -> bool:
        now = self.clock()
        if now - self.looked < CHECK_S:
            return False
        self.looked = now
        listed = items(store, now)
        digest = hashlib.sha256(json.dumps(listed, sort_keys=True).encode()).hexdigest()
        if digest == self.sent_hash and now - self.sent_at < RESEND_S:
            return False
        try:
            reply = connector.http.put(connector.server + "/bridge/schedule", headers=connector.headers, json={"items": listed}, timeout=10)
        except Exception:
            return False
        if reply.status_code == 200:
            self.sent_hash, self.sent_at = digest, now
            return True
        if reply.status_code == 404:         # an older Hosted without this: try again in a while, not every minute
            self.sent_hash, self.sent_at = digest, now
        return False
