"""Odoo routines the owner approved on their card (kind "odoo"), run in code on this PC: no model, no chat.

Each step is one of native_routines.STEP_TOOLS "odoo_*": reorder drafts, payment-reminder drafts, the GST summary. They only read
Odoo and save drafts (native_odoo.OdooDesk.call with routine=True, which refuses every step that asks the owner). The result goes
to the owner's phone as a short report (crm_desk.report), kept and sent later when the PC is offline. Called by the background
worker's client-desk beat (native_goal_runtime.run_client_desk) about once a minute; safe to call as often as wanted.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

from .business.core import BizError
from .native_routines import RoutineStore, latest_occurrence, missed_between

STEPS = ("odoo_reorder", "odoo_dues", "odoo_gst", "odoo_routine_report")


def _reports():
    """What crm_desk.report needs: where to keep reports (next to the Odoo ledger) and a clock."""
    from .native_odoo import folder
    return SimpleNamespace(path=folder() / "odoo-journal.sqlite", clock=time.time)


def _on_team(employee: str) -> bool:
    """A routine of someone who was let go stays, unrun (as the client desk's do)."""
    if employee == "smara":
        return True
    try:
        from .native_agents import roster
        from .native_management import settings_path
        from .native_profiles import read_object
        return any(agent.get("id") == employee for agent in roster(read_object(settings_path())))
    except (OSError, ValueError, RuntimeError):
        return False


def run_step(desk, routine: dict, occurrence: str, tool: str) -> str:
    """One step; returns the line for the owner's report. Raises BizError when Odoo refused or could not be reached."""
    if tool == "odoo_reorder":
        made = desk.call("odoo_draft_purchase", {"reorder": True, "source_ref": f"routine:{routine['id']}:{occurrence}"}, routine=True)
        if not made["count"]:
            text = "Reorder: nothing is below its reorder level"
        else:
            numbers = ", ".join(order["purchase_order"]["number"] for order in made["purchase_orders"])
            text = f"Reorder: {made['count']} draft purchase order(s) in Odoo ({numbers}), Rs {made['value_before_tax']} before tax"
        if made["no_vendor"]:
            text += f"; no vendor in Odoo for {', '.join(made['no_vendor'][:5])}"
        return text
    if tool == "odoo_dues":
        made = desk.call("odoo_dues_drafts", {}, routine=True)
        if not made["count"]:
            return "Dues: no invoice is overdue"
        credit = f", Rs {made['total_to_pay']} after open credit notes" if made["open_credit"] != "0.00" else ""
        return f"Dues: {made['count']} payment reminder draft(s), Rs {made['total_overdue']} overdue in all{credit}, saved in {made['file']} (nothing sent)"
    if tool == "odoo_gst":
        made = desk.call("odoo_report", {"report": "gst_summary"}, routine=True)
        totals = made["totals"]
        return (f"GST {made['from']} to {made['to']}: taxable Rs {totals['taxable']}, CGST Rs {totals['cgst']}, SGST Rs {totals['sgst']}, "
                f"IGST Rs {totals['igst']} ({totals['invoices']} invoices, {totals['credit_notes']} credit notes), saved in {made['files'][0]}"
                + (" - NOT complete, too many invoices" if made.get("incomplete") else ""))
    return ""


def run_scheduled(routines: RoutineStore, routine: dict, now: float, make_desk=None) -> dict | None:
    """Runs one routine for its latest occurrence at or before now. Occurrences missed while the PC was off are skipped (and said)."""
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
    run, resumed = routines.start_run(routine, occurrence, skipped)
    if run["state"] != "running":
        return None
    lines, tally = [], {"done": 0, "failed": 0}
    try:
        from .native_odoo import OdooDesk
        folders = routine["scope"].get("folders") or []
        desk = (make_desk or OdooDesk)(folders[0] if folders else "", session=f"routine:{routine['id']}:{occurrence}")
    except BizError as exc:
        desk, lines = None, [f"Could not reach your Odoo: {exc.message}"]
        tally["failed"] += 1
    for step in routine["steps"] if desk is not None else []:
        tool = step["tool"]
        if tool not in STEPS or tool == "odoo_routine_report":        # the report goes after every run
            continue
        key = f"{tool}:{occurrence}"
        if routines.item_state(run["id"], key) in ("done", "failed"):
            continue
        try:
            line = run_step(desk, routine, occurrence, tool)
            state = "done"
        except BizError as exc:
            line, state = f"{STEPS_LABEL.get(tool, tool)}: could not finish ({exc.message})", "failed"
        except Exception as exc:  # noqa: BLE001 - a broken step is reported, never retried in a loop
            line, state = f"{STEPS_LABEL.get(tool, tool)}: could not finish ({type(exc).__name__})", "failed"
        routines.set_item(run["id"], key, state, line[:300])
        tally[state] += 1
        if line:
            lines.append(line)
    text = "\n".join([f"Odoo routine \"{routine['name']}\":"]
                     + [f"• {line}" for line in lines]
                     + ["Nothing was confirmed, posted, paid or sent."]
                     + ([f"({skipped} missed run(s) while the PC was off were skipped)"] if skipped else []))
    finished = routines.finish_run(run["id"], text[:1000])
    from .crm_desk import report
    where = report(_reports(), f"odoo-routine:{routine['id']}:{occurrence}", text)
    routines.log("run_finished", routine["id"], routine["name"], detail=tally, outcome=text[:300])
    return {"run": finished["id"], "resumed": resumed, **tally, "skipped_occurrences": skipped, "report": text, "reported": where}


STEPS_LABEL = {"odoo_reorder": "Reorder", "odoo_dues": "Dues", "odoo_gst": "GST summary"}


def tick(routines: RoutineStore | None = None, now: float | None = None, make_desk=None) -> list[dict]:
    """One beat: every approved Odoo routine that is due runs once. Nothing happens while no Odoo is connected."""
    from .native_odoo import connected
    if make_desk is None and not connected():
        return []
    routines = routines or RoutineStore()
    now = routines.clock() if now is None else now
    done = []
    for routine in routines.active("odoo"):
        if not _on_team(routine["employee"]):
            continue
        result = run_scheduled(routines, routine, now, make_desk)
        if result:
            done.append(result)
    from .crm_desk import resend_kept_reports
    resend_kept_reports(_reports())
    return done
