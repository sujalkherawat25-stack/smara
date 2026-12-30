"""Business book routines the owner approved on their card (kind "books"), run in code on this PC: no model, no chat.

Each step is one of native_routines.STEP_TOOLS "books_*": the morning check, reorder drafts, payment-reminder drafts, the month's GST
files. They only read the book, save drafts and make files (native_books.call with routine=True, which refuses every tool that asks
the owner). The result goes to the owner's phone as a short report (crm_desk.report), kept and sent later when the PC is offline.
Called by the background worker's client-desk beat (native_goal_runtime.run_client_desk) about once a minute; safe to call often.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

from .books_core import BookError
from .native_routines import RoutineStore, latest_occurrence, missed_between

STEPS = ("books_review", "books_reorder", "books_dues", "books_gst", "books_routine_report")
STEPS_LABEL = {"books_review": "Check", "books_reorder": "Reorder", "books_dues": "Dues", "books_gst": "GST files"}


def _reports():
    from .native_books import root
    folder = root()
    folder.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(path=folder / "books-reports.sqlite3", clock=time.time)


def _on_team(employee: str) -> bool:
    from .odoo_routines import _on_team as on_team
    return on_team(employee)


def run_step(call, tool: str, workspace: str) -> str:
    """One step; returns the line for the owner's report. Raises BookError when the book refused."""
    if tool == "books_review":
        made = call("books_review", {}, workspace)
        needs = made["needs_owner"]
        if not needs:
            return "Check: nothing needs you today"
        return f"Check: {len(needs)} thing(s) need you - " + "; ".join(n["text"] for n in needs[:4]) + ("; ..." if len(needs) > 4 else "")
    if tool == "books_reorder":
        made = call("books_reorder", {}, workspace)
        waiting = len(made.get("drafts_already_waiting") or [])
        still = f"; {waiting} earlier draft purchase order(s) still wait for you" if waiting else ""
        if not made["count"] and not made["no_supplier"]:
            return ("Reorder: nothing new to order" + still) if waiting else "Reorder: nothing is at or below its reorder level"
        text = (f"Reorder: {made['count']} draft purchase order(s) ("
                + ", ".join(f"{d['party']} Rs {d['totals']['total']}" for d in made["drafts"][:5]) + f"), Rs {made['value_before_tax']} before tax, waiting for you")
        if made["no_supplier"]:
            text += f"; no supplier saved for {', '.join(r['name'] for r in made['no_supplier'][:5])}"
        return text + still
    if tool == "books_dues":
        made = call("books_dues", {}, workspace)
        if not made["count"]:
            return "Dues: no customer is overdue"
        return f"Dues: {made['count']} reminder draft(s), Rs {made['total_overdue']} overdue in all, saved in {made['file']} (nothing sent)"
    if tool == "books_gst":
        first = call("books_report", {"report": "gstr1"}, workspace)
        working = call("books_report", {"report": "gstr3b"}, workspace)
        if first.get("problems"):
            return f"GST {first.get('month', '')}: GSTR-1 file NOT made - " + "; ".join(first["problems"][:3])
        made = [p for p in (first.get("file"), working.get("file")) if p]
        cash = working.get("cash_to_pay", {})
        return (f"GST {first.get('month') or working.get('month', '')}: " + (", ".join(made) if made else "no sales") +
                f"; cash to pay IGST Rs {cash.get('igst', '0.00')}, CGST Rs {cash.get('cgst', '0.00')}, SGST Rs {cash.get('sgst', '0.00')} "
                "(check input tax against GSTR-2B; nothing filed)")
    return ""


def run_scheduled(routines: RoutineStore, routine: dict, now: float, call=None) -> dict | None:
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
    if call is None:
        from . import native_books

        def call(name, args, workspace):
            return native_books.call(name, args, workspace, routine=True)
    folders = routine["scope"].get("folders") or []
    workspace = folders[0] if folders else ""
    lines, tally = [], {"done": 0, "failed": 0}
    for step in routine["steps"]:
        tool = step["tool"]
        if tool not in STEPS or tool == "books_routine_report":        # the report goes after every run
            continue
        key = f"{tool}:{occurrence}"
        if routines.item_state(run["id"], key) in ("done", "failed"):
            continue
        try:
            line = run_step(call, tool, workspace)
            state = "done"
        except BookError as exc:
            line, state = f"{STEPS_LABEL.get(tool, tool)}: could not finish ({str(exc)[:200]})", "failed"
        except Exception as exc:  # noqa: BLE001 - a broken step is reported, never retried in a loop
            line, state = f"{STEPS_LABEL.get(tool, tool)}: could not finish ({type(exc).__name__})", "failed"
        routines.set_item(run["id"], key, state, line[:300])
        tally[state] += 1
        if line:
            lines.append(line)
    text = "\n".join([f"Business book routine \"{routine['name']}\":"]
                     + [f"• {line}" for line in lines]
                     + ["Nothing was issued, paid, sent or filed: drafts and files wait for you."]
                     + ([f"({skipped} missed run(s) while the PC was off were skipped)"] if skipped else []))
    finished = routines.finish_run(run["id"], text[:1000])
    from .crm_desk import report
    where = report(_reports(), f"books-routine:{routine['id']}:{occurrence}", text)
    routines.log("run_finished", routine["id"], routine["name"], detail=tally, outcome=text[:300])
    return {"run": finished["id"], "resumed": resumed, **tally, "skipped_occurrences": skipped, "report": text, "reported": where}


def tick(routines: RoutineStore | None = None, now: float | None = None, call=None) -> list[dict]:
    """One beat: every approved book routine that is due runs once. Nothing happens while there is none."""
    routines = routines or RoutineStore()
    active = routines.active("books")
    if not active:
        return []
    now = routines.clock() if now is None else now
    done = []
    for routine in active:
        if not _on_team(routine["employee"]):
            continue
        result = run_scheduled(routines, routine, now, call)
        if result:
            done.append(result)
    from .crm_desk import resend_kept_reports
    resend_kept_reports(_reports())
    return done
